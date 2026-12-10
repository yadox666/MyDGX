import GLib from 'gi://GLib';
import Gio from 'gi://Gio';

import {RUN_DIR, expandHome, knownHostsFor, readTextFile} from './config.js';
import {_} from './i18n.js';
import {findProgram, runCommand, shellQuote} from './process.js';

export const SSH_COMMAND_TIMEOUT = 30;
/** Idle wait (≤300 s) + settle (90 s) + shutdown slack for GB10-safe reboot. */
export const SSH_POWER_COMMAND_TIMEOUT = 480;

export function sshBinary() {
    return findProgram('ssh', '/usr/bin/ssh');
}

export function isLocalNetworkHost(value) {
    const host = value.toLowerCase().replace(/^\[|\]$/g, '');
    const parts = host.split('.');
    if (parts.length === 4 && parts.every(p => /^\d{1,3}$/.test(p) && Number(p) <= 255)) {
        const [a, b] = parts.map(Number);
        return a === 10 || a === 127 || (a === 192 && b === 168) || (a === 169 && b === 254) ||
            (a === 172 && b >= 16 && b <= 31);
    }
    if (host.includes(':'))
        return host === '::1' || host.startsWith('fc') || host.startsWith('fd') ||
            ['fe8', 'fe9', 'fea', 'feb'].some(prefix => host.startsWith(prefix));
    if (host === 'localhost' || !host.includes('.'))
        return true;
    return ['.local', '.lan', '.home', '.internal', '.home.arpa'].some(suffix => host.endsWith(suffix));
}

/** endpoint: {host, port, isPublic}; LAN is decided by the address, not by which endpoint answered. */
export function endpointIsLocal(endpoint) {
    return Boolean(endpoint) && !endpoint.isPublic && isLocalNetworkHost(endpoint.host);
}

export function tcpReachable(host, port, timeoutSeconds = 2) {
    if (!host || !port)
        return Promise.resolve(false);
    return new Promise(resolve => {
        const client = new Gio.SocketClient({timeout: timeoutSeconds});
        client.connect_to_host_async(host, port, null, (c, result) => {
            try {
                const connection = c.connect_to_host_finish(result);
                connection.close(null);
                resolve(true);
            } catch {
                resolve(false);
            }
        });
    });
}

export async function selectEndpoint(connection) {
    const ssh = connection.ssh;
    if (ssh.host && await tcpReachable(ssh.host, ssh.port))
        return {host: ssh.host, port: ssh.port, isPublic: !isLocalNetworkHost(ssh.host)};
    if (ssh.publicHost && await tcpReachable(ssh.publicHost, ssh.publicPort))
        return {host: ssh.publicHost, port: ssh.publicPort, isPublic: true};
    return null;
}

/** True unless the file is a readable private key without passphrase; unknown formats count as encrypted. */
export function privateKeyIsEncrypted(path) {
    const text = readTextFile(expandHome(path)) ?? '';
    if (!text.includes('PRIVATE KEY-----') || text.includes('ENCRYPTED'))
        return true;
    const body = text.match(/-----BEGIN OPENSSH PRIVATE KEY-----([\s\S]*?)-----END OPENSSH PRIVATE KEY-----/);
    if (!body)
        return false;
    try {
        const bytes = GLib.base64_decode(body[1].replace(/\s+/g, ''));
        const magic = 'openssh-key-v1\0';
        if (new TextDecoder().decode(bytes.slice(0, magic.length)) !== magic)
            return true;
        const length = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength).getUint32(magic.length);
        const start = magic.length + 4;
        return new TextDecoder().decode(bytes.slice(start, start + length)) !== 'none';
    } catch {
        return true;
    }
}

/**
 * -i for the profile's key. A key without passphrase skips the session agent: GNOME's
 * gcr-ssh-agent loads the same key from ~/.ssh at login and may refuse to sign with it
 * ("agent refused operation"), and ssh never falls back to the file. Encrypted keys need
 * the agent the assistant unlocked them in.
 */
export function identityArguments(path) {
    const expanded = expandHome(path);
    const args = ['-o', 'IdentitiesOnly=yes'];
    if (!privateKeyIsEncrypted(expanded))
        args.push('-o', 'IdentityAgent=none');
    args.push('-i', expanded);
    return args;
}

export function baseArguments(connection, endpoint) {
    const args = [
        '-o', 'BatchMode=yes',
        '-o', 'ConnectTimeout=15',
        '-o', `UserKnownHostsFile=${knownHostsFor(connection)}`,
        '-o', 'StrictHostKeyChecking=accept-new',
        '-p', String(endpoint?.port ?? connection.ssh.port),
    ];
    if (connection.ssh.identityFile)
        args.push(...identityArguments(connection.ssh.identityFile));
    return args;
}

export function remoteTarget(connection, endpoint) {
    return `${connection.ssh.user}@${endpoint?.host ?? connection.ssh.host}`;
}

export function hasSSH(connection) {
    return Boolean(connection.ssh.host) && Boolean(connection.ssh.user);
}

/** The private key must exist and not be readable by other users, as ssh itself requires. */
export function validateIdentity(connection) {
    if (!connection.ssh.identityFile)
        return;
    const path = expandHome(connection.ssh.identityFile);
    const file = Gio.File.new_for_path(path);
    try {
        const info = file.query_info('unix::mode,unix::uid', Gio.FileQueryInfoFlags.NONE, null);
        const mode = info.get_attribute_uint32('unix::mode');
        if ((mode & 0o077) === 0)
            return;
        // Restricting the user's own key (a copy, an unzip) is what ssh asks for anyway.
        if (info.get_attribute_uint32('unix::uid') === new Gio.Credentials().get_unix_user() &&
            GLib.chmod(path, 0o600) === 0)
            return;
    } catch {
        // Missing file: same error.
    }
    throw new Error(_('La clave SSH no existe o sus permisos permiten acceso a otros usuarios; usa chmod 600.'));
}

export function controlSocket(connection) {
    const safe = connection.id.replace(/[^A-Za-z0-9_-]/g, '_').slice(0, 48);
    return GLib.build_filenamev([RUN_DIR, `tunnel-${safe}.sock`]);
}

export async function runRemote(connection, endpoint, remoteArguments, {
    captureStdout = false,
    timeoutSeconds = SSH_COMMAND_TIMEOUT,
} = {}) {
    validateIdentity(connection);
    const argv = [
        sshBinary(),
        ...baseArguments(connection, endpoint),
        '-o', 'ServerAliveInterval=5',
        '-o', 'ServerAliveCountMax=2',
        remoteTarget(connection, endpoint),
        ...remoteArguments,
    ];
    return runCommand(argv, {timeoutSeconds, captureStdout});
}

export async function runControl(connection, endpoint, command, extra = []) {
    try {
        const {status} = await runCommand([
            sshBinary(),
            ...baseArguments(connection, endpoint),
            '-S', controlSocket(connection),
            '-O', command,
            ...extra,
            remoteTarget(connection, endpoint),
        ], {timeoutSeconds: 15});
        return status;
    } catch {
        return -1;
    }
}

/**
 * Reads one variable from the DGX's MyDGX .env without printing anything else. The value
 * only travels over the SSH channel and is checked against `pattern` before use.
 */
export async function fetchRemoteEnvValue(connection, endpoint, name, pattern, marker = '') {
    const envPath = `${connection.deployment.remoteDirectory}/.env`;
    const script = [
        `python3 - ${shellQuote(envPath)} ${shellQuote(name)} ${shellQuote(marker)} <<'PY'`,
        'import pathlib',
        'import sys',
        'path = pathlib.Path(sys.argv[1]).expanduser()',
        'if sys.argv[3] and (path.parent / sys.argv[3]).exists():',
        '    sys.exit(3)',
        'for line in path.read_text(encoding="utf-8").splitlines():',
        '    if line.startswith(sys.argv[2] + "="):',
        '        print(line.split("=", 1)[1].strip().strip("\'\\""), end="")',
        '        break',
        'PY',
    ].join('\n');
    const {status, stdout} = await runRemote(connection, endpoint, [script], {captureStdout: true});
    if (status !== 0)
        return null;
    const value = stdout.trim();
    return pattern.test(value) ? value : null;
}

export function fetchDashboardAPIKey(connection, endpoint) {
    return fetchRemoteEnvValue(connection, endpoint, 'MYDGX_API_KEY', /^[A-Za-z0-9_-]{32,256}$/);
}

export function fetchDashboardPassword(connection, endpoint) {
    return fetchRemoteEnvValue(connection, endpoint, 'MYDGX_DASHBOARD_PASSWORD', /^[\x21-\x7E]{1,256}$/,
        'data/.dashboard-password-claimed');
}
