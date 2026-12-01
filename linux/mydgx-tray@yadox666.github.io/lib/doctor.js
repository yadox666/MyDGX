import GLib from 'gi://GLib';
import Gio from 'gi://Gio';

import * as Setup from './setup.js';
import {_, fmt} from './i18n.js';
import {execute, findProgram} from './process.js';
import {tcpReachable} from './ssh.js';

/** Why an ssh client failed, read from its stderr or log. */
export const Failure = {
    HOST_KEY_CHANGED: 'hostKeyChanged',
    KEY_REJECTED: 'keyRejected',
    IDENTITY_MISSING: 'identityMissing',
    LOCAL_PORT_BUSY: 'localPortBusy',
    HOST_NOT_RESOLVED: 'hostNotResolved',
    REFUSED: 'refused',
    TIMED_OUT: 'timedOut',
    UNKNOWN: 'unknown',
};

/** Returns {kind, port?}. */
export function classifyFailure(text) {
    const value = (text ?? '').toLowerCase();
    if (value.includes('identification has changed') || value.includes('host key verification failed') ||
        (value.includes('host key for') && value.includes('has changed')))
        return {kind: Failure.HOST_KEY_CHANGED};
    const busy = value.match(/bind \[?[0-9a-f.:]*\]?:(\d+): address already in use/) ??
        value.match(/cannot listen to port: (\d+)/);
    if (busy)
        return {kind: Failure.LOCAL_PORT_BUSY, port: Number(busy[1])};
    if (value.includes('permission denied') || value.includes('too many authentication failures'))
        return {kind: Failure.KEY_REJECTED};
    if (value.includes('no such identity') || (value.includes('identity file') && value.includes('not accessible')))
        return {kind: Failure.IDENTITY_MISSING};
    if (value.includes('could not resolve hostname') || value.includes('name or service not known') ||
        value.includes('temporary failure in name resolution'))
        return {kind: Failure.HOST_NOT_RESOLVED};
    if (value.includes('connection refused'))
        return {kind: Failure.REFUSED};
    if (value.includes('timed out') || value.includes('no route to host') || value.includes('network is unreachable'))
        return {kind: Failure.TIMED_OUT};
    return {kind: Failure.UNKNOWN};
}

/**
 * A connection problem the user can fix from the menu:
 * {kind, host?, port?, trusted?, offered?, keys?, path?}.
 */
export const Issue = {
    HOST_KEY_CHANGED: 'hostKeyChanged',
    KEY_REJECTED: 'keyRejected',
    IDENTITY_MISSING: 'identityMissing',
    NOT_FOUND: 'notFound',
    CERTIFICATE: 'certificateMismatch',
};

/** Retrying cannot fix it: automatic reconnects wait until the user acts. */
export function issueNeedsUser(issue) {
    return [Issue.HOST_KEY_CHANGED, Issue.KEY_REJECTED, Issue.IDENTITY_MISSING].includes(issue?.kind);
}

export function issueTitle(issue) {
    switch (issue.kind) {
    case Issue.HOST_KEY_CHANGED: return _('La identidad SSH del Spark cambió');
    case Issue.KEY_REJECTED: return _('El Spark ya no acepta la clave de este equipo');
    case Issue.IDENTITY_MISSING: return _('Falta la clave SSH de este perfil');
    case Issue.NOT_FOUND: return _('No se encuentra el Spark');
    default: return _('El certificado HTTPS de MyDGX cambió');
    }
}

export function issueDetail(issue) {
    switch (issue.kind) {
    case Issue.HOST_KEY_CHANGED:
        return fmt(_('%s responde con otra clave de host. Es normal tras reinstalar el sistema; si no lo has hecho, comprueba la huella antes de confiar.'), issue.host);
    case Issue.KEY_REJECTED:
        return fmt(_('%s rechaza la clave SSH (¿sistema reinstalado o authorized_keys modificado?). Puedes volver a autorizarla con la contraseña del Spark.'), issue.host);
    case Issue.IDENTITY_MISSING:
        return fmt(_('No existe %s. El asistente puede crear una clave nueva y autorizarla.'), issue.path);
    case Issue.NOT_FOUND:
        return fmt(_('%s no responde y no se ha encontrado el Spark con su misma identidad en la red. Comprueba que esté encendido y en la misma red, o búscalo con el asistente.'), issue.host);
    default:
        return _('MyDGX presenta un certificado que no firma la CA guardada en el perfil, o ese archivo de CA ya no existe. El túnel SSH no necesita certificado.');
    }
}

export function issueAction(issue) {
    switch (issue.kind) {
    case Issue.HOST_KEY_CHANGED: return _('Revisar la nueva identidad…');
    case Issue.KEY_REJECTED: return _('Volver a autorizar este equipo…');
    case Issue.CERTIFICATE: return _('Usar túnel SSH');
    default: return _('Asistente de instalación Spark…');
    }
}

const HOSTNAME_LABEL = /^[A-Za-z0-9-]{1,63}$/;

/** Addresses where a moved Spark may answer now: other usual SSH ports, its mDNS name, then Avahi hosts. */
export function candidates(connection, discovered = []) {
    const ssh = connection.ssh;
    const hosts = [ssh.host];
    const name = (connection.lastKnownHostname ?? '').trim();
    if (HOSTNAME_LABEL.test(name))
        hosts.push(`${name}.local`);
    const list = [];
    for (const host of hosts.filter(Boolean)) {
        for (const port of [ssh.port, ...Setup.DEFAULT_SSH_PORTS])
            list.push({host, port});
    }
    list.push(...discovered);
    const seen = new Set();
    return list.filter(c => {
        const key = `${c.host}|${c.port}`;
        if ((c.host === ssh.host && c.port === ssh.port) || seen.has(key))
            return false;
        seen.add(key);
        return true;
    });
}

/** Fingerprints known_hosts trusts for any address saved in the profile. */
export async function trustedFingerprints(connection) {
    const ssh = connection.ssh;
    const sets = await Promise.all([
        Setup.knownFingerprints(ssh.host, ssh.port),
        ssh.publicHost ? Setup.knownFingerprints(ssh.publicHost, ssh.publicPort) : new Set(),
        HOSTNAME_LABEL.test(connection.lastKnownHostname ?? '')
            ? Setup.knownFingerprints(`${connection.lastKnownHostname}.local`, ssh.port) : new Set(),
    ]);
    return new Set(sets.flatMap(set => [...set]));
}

/**
 * Finds the Spark by its SSH host key; null unless a candidate presents a key known_hosts already
 * trusts for this profile, so another machine on the old address never matches.
 */
export async function locate(connection, {includeAvahi = true} = {}) {
    if (connection.kind === 'axforge' || !connection.ssh.host)
        return null;
    const trusted = await trustedFingerprints(connection);
    if (trusted.size === 0)
        return null;
    let discovered = [];
    if (includeAvahi) {
        const devices = await Setup.discover({anyHost: true}).catch(() => []);
        discovered = devices.flatMap(d => [{host: d.connectionHost, port: d.port},
            ...(d.host !== d.connectionHost ? [{host: d.host, port: d.port}] : [])]);
    }
    const list = candidates(connection, discovered);
    const results = await Promise.all(list.map(async candidate => {
        if (!(await tcpReachable(candidate.host, candidate.port)))
            return null;
        try {
            const scan = await Setup.scanHostKeys(candidate.host, candidate.port);
            return [...scan.allFingerprints].some(f => trusted.has(f))
                ? {host: candidate.host, port: candidate.port, keys: scan.keys} : null;
        } catch {
            return null;
        }
    }));
    return results.find(Boolean) ?? null;
}

export function localPorts(tunnel) {
    return [tunnel.localAPIPort, tunnel.localOpenWebUIPort, tunnel.localComfyUIPort,
        tunnel.localGatewayPort, tunnel.localDGXDashboardPort, tunnel.localPhasynPort];
}

/** Moves whichever local forward uses `busy` to `replacement`; false when none uses it. */
export function replaceLocalPort(tunnel, busy, replacement) {
    for (const key of ['localAPIPort', 'localOpenWebUIPort', 'localComfyUIPort', 'localGatewayPort', 'localDGXDashboardPort',
        'localPhasynPort']) {
        if (tunnel[key] === busy) {
            tunnel[key] = replacement;
            return true;
        }
    }
    return false;
}

export function loopbackPortIsFree(port) {
    let socket = null;
    try {
        socket = Gio.Socket.new(Gio.SocketFamily.IPV4, Gio.SocketType.STREAM, Gio.SocketProtocol.TCP);
        socket.bind(Gio.InetSocketAddress.new_from_string('127.0.0.1', port), false);
        return true;
    } catch {
        return false;
    } finally {
        socket?.close();
    }
}

export function freeLocalPort(after, taken = new Set()) {
    for (let port = after + 1; port <= 65535 && port < after + 2000; port++) {
        if (!taken.has(port) && loopbackPortIsFree(port))
            return port;
    }
    return null;
}

/** Process listening on 127.0.0.1:port (from `ss`, own processes only), or null. */
export async function localPortListener(port) {
    const ss = findProgram('ss');
    if (!ss)
        return null;
    try {
        const {stdout} = await execute([ss, '-Hltnp', `sport = :${port}`], {timeoutSeconds: 5});
        return stdout.match(/users:\(\("([^"]+)"/)?.[1] ?? (stdout.trim() ? '' : null);
    } catch {
        return null;
    }
}

/** The last bytes of a file, enough to classify the latest ssh failure. */
export function logTail(path, bytes = 8192) {
    try {
        const [ok, contents] = GLib.file_get_contents(path);
        return ok ? new TextDecoder().decode(contents.subarray(Math.max(0, contents.length - bytes))) : '';
    } catch {
        return '';
    }
}
