import GLib from 'gi://GLib';
import Gio from 'gi://Gio';

import * as Config from './config.js';
import {_, fmt} from './i18n.js';
import {execute, findProgram, shellQuote} from './process.js';
import {identityArguments} from './ssh.js';

// Non-UI steps of the Spark setup assistant, ported from SparkSetup.swift in MyDGXTray.

export const DEFAULT_SSH_PORTS = [22, 65022, 2222];
export const NVIDIA_FIRST_BOOT_URL = 'https://docs.nvidia.com/dgx/dgx-spark/first-boot.html';
export const OEMDATA_GUIDE_URL = 'https://docs.nvidia.com/dgx/dgx-spark/enterprise-custom-install.html';

const DGX_HINTS = ['dgx', 'spark', 'nvidia', 'gb10', 'gx10', 'ascent', 'pgx', 'zgx', 'promax', 'pro-max', 'fcm1253'];
const PUBLIC_KEY = /^(ssh-|ecdsa-|sk-)/;

export class SetupError extends Error {}

export const Errors = {
    hostUnreachable: () => new SetupError(_('No se pudo contactar con el Spark por SSH. Comprueba que está encendido, que el puerto es correcto y que la dirección (local o remota) es alcanzable desde este equipo.')),
    authorizeTimedOut: () => new SetupError(_('La autorización por SSH agotó el tiempo de espera. Si el Spark está en otra red o detrás de un firewall, comprueba el reenvío del puerto y vuelve a intentar.')),
    hostKeyChanged: () => new SetupError(_('La identidad del equipo no coincide con la guardada y no se ha sustituido. Si es un alquiler nuevo o lo has reinstalado, vuelve a conectar y confirma la huella nueva.')),
    wrongPassword: () => new SetupError(_('Usuario o contraseña incorrectos.')),
    passwordRequired: () => new SetupError(_('Escribe la contraseña del Spark para autorizar este equipo la primera vez.')),
    passwordLoginDisabled: () => new SetupError(_('Este SSH no acepta contraseña, solo una clave que ya esté autorizada. Revisa el usuario o elige «Ya tengo una clave SSH».')),
    authorizeFailed: detail => new SetupError(detail),
    keyRejected: () => new SetupError(_('El Spark no aceptó la clave SSH. Escribe la contraseña para instalar una nueva.')),
    wrongSudoPassword: () => new SetupError(_('La contraseña no permite administrar el Spark (sudo). Revisa la contraseña.')),
    sshFailed: () => new SetupError(_('No se pudo completar la conexión SSH.')),
    notPrivateKey: () => new SetupError(_('Ese archivo no es una clave SSH privada. Elige, por ejemplo, ~/.ssh/id_ed25519.')),
    publicKeyChosen: () => new SetupError(_('Has elegido la clave pública (.pub). Elige el archivo sin extensión, que es la clave privada.')),
    passphraseRequired: () => new SetupError(_('Tu clave está protegida con una frase de paso. Escríbela para desbloquearla en el agente SSH de la sesión.')),
    wrongPassphrase: () => new SetupError(_('La frase de paso de la clave no es correcta.')),
    ownKeyNotAuthorized: () => new SetupError(_('El Spark aún no acepta tu clave. Escribe la contraseña del Spark para autorizarla.')),
    missingKeyPair: () => new SetupError(_('No se encuentra la clave pública de este perfil.')),
    keyGenerationFailed: () => new SetupError(_('No se pudo crear la clave SSH.')),
};

function program(name) {
    return findProgram(name, `/usr/bin/${name}`);
}

// ---- device names -------------------------------------------------------------------------------

export function guessDevice(evidence) {
    const value = String(evidence ?? '').toLowerCase();
    if (value.includes('asus') || value.includes('gx10') || value.includes('ascent'))
        return {brand: 'ASUS', model: 'Ascent GX10', variant: 'asus'};
    if (value.includes('lenovo') || value.includes('pgx'))
        return {brand: 'Lenovo', model: 'ThinkStation PGX', variant: 'lenovo'};
    if (value.includes('zgx') || /\bhp\b/.test(value))
        return {brand: 'HP', model: 'ZGX Nano', variant: 'hp'};
    if (value.includes('dell') || value.includes('pro max') || value.includes('promax') || value.includes('fcm1253'))
        return {brand: 'Dell', model: 'Pro Max GB10', variant: 'dell'};
    if (value.includes('msi') || value.includes('edgexpert'))
        return {brand: 'MSI', model: 'EdgeXpert', variant: 'other'};
    if (value.includes('gigabyte') || value.includes('atom'))
        return {brand: 'Gigabyte', model: 'AI TOP ATOM', variant: 'other'};
    return {brand: 'NVIDIA', model: 'DGX Spark', variant: 'nvidia'};
}

export function prettyVendor(vendor) {
    const value = vendor.toLowerCase();
    if (value.includes('asus'))
        return 'ASUS';
    if (value.includes('lenovo'))
        return 'Lenovo';
    if (value.includes('hp') || value.includes('hewlett'))
        return 'HP';
    if (value.includes('nvidia'))
        return 'NVIDIA';
    if (value.includes('dell'))
        return 'Dell';
    if (value.includes('micro-star') || value.includes('msi'))
        return 'MSI';
    if (value.includes('gigabyte'))
        return 'Gigabyte';
    return vendor;
}

/** Turns DMI names like "NVIDIA_DGX_Spark" into "DGX Spark"; null for OEM placeholders. */
export function prettyProduct(product, brand) {
    const words = product.replaceAll('_', ' ').split(/\s+/).filter(Boolean);
    while (words.length && (words[0].toLowerCase() === brand.toLowerCase() || words[0].toLowerCase() === 'nvidia'))
        words.shift();
    const name = words.join(' ');
    const placeholders = ['', 'default string', 'system product name', 'to be filled by o.e.m.', 'not specified'];
    return placeholders.includes(name.toLowerCase()) ? null : name;
}

export function factsDevice(facts) {
    const guess = guessDevice(`${facts.vendor} ${facts.product} ${facts.hostname}`);
    const brand = facts.vendor ? prettyVendor(facts.vendor) : guess.brand;
    const model = prettyProduct(facts.product, brand) ?? (guess.brand === brand ? guess.model : 'DGX Spark');
    return {brand, model, variant: guess.variant};
}

// Optional tools a first install can skip; each maps to a MYDGX_INSTALL_* switch of deploy.sh.
export function optionalComponents() {
    return [
        {id: 'openwebui', title: 'Open WebUI', detail: _('Chat web para todo el equipo')},
        {id: 'searxng', title: 'SearXNG', detail: _('Búsqueda web privada en el chat'), needsOpenWebUI: true},
        {id: 'docling', title: 'Docling OCR', detail: _('OCR de PDF escaneados e imágenes'), needsOpenWebUI: true},
        {id: 'comfyui', title: 'ComfyUI', detail: _('Imagen y vídeo con FLUX.1 y Wan 2.1')},
        {id: 'whisper', title: 'Whisper', detail: _('Transcripción de voz a texto')},
        {id: 'tts', title: _('Voz (TTS)'), detail: _('Síntesis de voz en la GPU')},
        {id: 'hashcat', title: 'Hashcat', detail: _('Auditoría de contraseñas en GPU')},
    ];
}

export function toggleComponent(selected, id, enabled) {
    const next = new Set(selected);
    const component = optionalComponents().find(item => item.id === id);
    if (!component)
        return next;
    if (enabled) {
        next.add(id);
        if (component.needsOpenWebUI)
            next.add('openwebui');
    } else {
        next.delete(id);
        if (id === 'openwebui')
            optionalComponents().filter(item => item.needsOpenWebUI).forEach(item => next.delete(item.id));
    }
    return next;
}

export function componentEnvironment(selected) {
    const chosen = new Set(selected);
    const env = {};
    for (const {id} of optionalComponents())
        env[`MYDGX_INSTALL_${id.toUpperCase()}`] = chosen.has(id) ? '1' : '0';
    if (!chosen.has('comfyui'))
        env.MYDGX_INSTALL_COMFYUI_MODELS = '0';
    return env;
}

export function systemDescription(facts) {
    if (facts.dgxRelease)
        return facts.operatingSystem ? `${facts.dgxRelease} · ${facts.operatingSystem}` : facts.dgxRelease;
    return facts.operatingSystem || 'Linux';
}

/** Operating system advertised by the SSH banner, before logging in. */
export function systemHint(banner) {
    if (!banner)
        return null;
    const lowered = banner.toLowerCase();
    if (!lowered.includes('ubuntu'))
        return lowered.includes('debian') ? 'Debian' : null;
    if (lowered.includes('openssh_9.6'))
        return 'Ubuntu 24.04 · DGX OS 7';
    if (lowered.includes('openssh_8.9'))
        return 'Ubuntu 22.04 · DGX OS 6';
    return 'Ubuntu';
}

// ---- step 1 · find the Spark --------------------------------------------------------------------

function readBanner(host, port, timeoutSeconds = 3) {
    return new Promise(resolve => {
        const cancellable = new Gio.Cancellable();
        let finished = false;
        const finish = value => {
            if (finished)
                return;
            finished = true;
            GLib.source_remove(timer);
            cancellable.cancel();
            resolve(value);
        };
        const timer = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, timeoutSeconds, () => {
            finished = true;
            cancellable.cancel();
            resolve(null);
            return GLib.SOURCE_REMOVE;
        });
        const client = new Gio.SocketClient({timeout: timeoutSeconds});
        client.connect_to_host_async(host, port, cancellable, (c, result) => {
            let connection;
            try {
                connection = c.connect_to_host_finish(result);
            } catch {
                finish(null);
                return;
            }
            connection.get_input_stream().read_bytes_async(256, GLib.PRIORITY_DEFAULT, cancellable, (s, r) => {
                let text = '';
                try {
                    text = new TextDecoder().decode(s.read_bytes_finish(r).toArray());
                } catch {
                    // Timeout or reset.
                }
                connection.close_async(GLib.PRIORITY_DEFAULT, null, null);
                const line = text.split(/\r?\n/)[0] ?? '';
                finish(line.startsWith('SSH-') ? line : null);
            });
        });
    });
}

/** Tries the given ports (or the usual Spark SSH ports); returns {host, port, banner} or null. */
export async function probe(host, ports = null) {
    const candidates = ports ?? DEFAULT_SSH_PORTS;
    const banners = await Promise.all(candidates.map(port => readBanner(host, port)));
    const index = banners.findIndex(Boolean);
    return index < 0 ? null : {host, port: candidates[index], banner: banners[index]};
}

/** Parses "host", "host:port" or a separate port field; returns {host, ports} or throws. */
export function parseAddress(address, portText = '') {
    let host = address.trim();
    let ports = null;
    const port = Number.parseInt(portText.trim(), 10);
    if (Number.isInteger(port) && port > 0 && port <= 65535) {
        ports = [port];
    } else if ((host.match(/:/g) ?? []).length === 1) {
        const [name, value] = host.split(':');
        const parsed = Number.parseInt(value, 10);
        if (Number.isInteger(parsed) && parsed > 0 && parsed <= 65535) {
            host = name;
            ports = [parsed];
        }
    }
    if (!/^[A-Za-z0-9._:-]+$/.test(host))
        throw new SetupError(_('Escribe una IP (192.168.1.50) o un nombre (spark-1a2b.local).'));
    return {host, ports};
}

export function looksLikeDGX(name, hostname) {
    const value = `${name} ${hostname}`.toLowerCase();
    return DGX_HINTS.some(hint => value.includes(hint));
}

function avahiUnescape(text) {
    return text.replace(/\\(\d{3})/g, (_m, code) => String.fromCharCode(Number(code))).replace(/\\(.)/g, '$1');
}

export function hasAvahi() {
    return findProgram('avahi-browse') !== null;
}

/**
 * Same services MyDGXTray browses with Bonjour, through Avahi. Returns
 * [{id, name, host, ipAddress, port, portVerified, dgxName}] for names that look like a DGX, or for
 * every SSH host with `anyHost` (a renamed Spark).
 */
export async function discover({anyHost = false} = {}) {
    const avahi = findProgram('avahi-browse');
    if (!avahi)
        return [];
    const lists = await Promise.all(['_ssh._tcp', '_sftp-ssh._tcp', '_workstation._tcp'].map(type =>
        execute([avahi, '-rpt', type], {timeoutSeconds: 10}).catch(() => ({stdout: ''}))));
    const found = new Map();
    for (const {stdout} of lists) {
        for (const line of stdout.split('\n')) {
            const parts = line.split(';');
            if (parts[0] !== '=' || parts.length < 9)
                continue;
            const name = avahiUnescape(parts[3]);
            const type = parts[4];
            const hostname = parts[6].replace(/\.$/, '');
            const address = parts[7];
            if (!anyHost && !looksLikeDGX(name, hostname))
                continue;
            const isV4 = parts[2] === 'IPv4';
            const advertised = type.includes('ssh') && Number(parts[8]) > 0 ? Number(parts[8]) : 22;
            const previous = found.get(hostname);
            if (previous && (!isV4 || previous.isV4) && !(type.includes('ssh') && !previous.fromSSH))
                continue;
            found.set(hostname, {name, hostname, address, isV4, advertised, fromSSH: type.includes('ssh')});
        }
    }
    const devices = [];
    for (const entry of found.values()) {
        const target = entry.address || entry.hostname;
        const [advertisedProbe, alternateProbe] = await Promise.all([
            probe(target, [entry.advertised]),
            probe(target, DEFAULT_SSH_PORTS.filter(port => port !== entry.advertised)),
        ]);
        const port = advertisedProbe ? entry.advertised : (alternateProbe?.port ?? entry.advertised);
        devices.push({
            dgxName: looksLikeDGX(entry.name, entry.hostname),
            id: `${entry.hostname}:${port}`,
            name: entry.name,
            host: entry.hostname,
            ipAddress: entry.address || null,
            connectionHost: target,
            port,
            portVerified: Boolean(advertisedProbe || alternateProbe),
            banner: (advertisedProbe ?? alternateProbe)?.banner ?? null,
        });
    }
    return devices.sort((a, b) => a.name.localeCompare(b.name));
}

// ---- step 2 · SSH access ------------------------------------------------------------------------

function knownHostName(host, port) {
    return port === 22 ? host : `[${host}]:${port}`;
}

async function fingerprintLines(keys) {
    const result = await execute([program('ssh-keygen'), '-lf', '-'], {input: `${keys}\n`, timeoutSeconds: 10});
    return result.stdout.split('\n').filter(Boolean);
}

function fingerprintSet(lines) {
    return new Set(lines.map(line => line.split(' ')[1]).filter(value => value?.startsWith('SHA256:')));
}

export function setupLog(message) {
    try {
        Config.ensureSupportLayout();
        const path = GLib.build_filenamev([Config.LOGS_DIR, 'setup.log']);
        const stamp = new Date().toISOString();
        const line = `${stamp} ${String(message).split('\n').join(' ')}\n`;
        const file = Gio.File.new_for_path(path);
        const stream = file.append_to(Gio.FileCreateFlags.PRIVATE, null);
        stream.write_all(new TextEncoder().encode(line), null);
        stream.close(null);
    } catch {
        // Logging must not break setup.
    }
}

function hostKeyLines(text) {
    return text.split('\n').filter(line => line.trim() && !line.startsWith('#')).join('\n');
}

async function parsedHostKeys(keys) {
    if (!keys)
        throw Errors.hostUnreachable();
    const lines = await fingerprintLines(keys);
    const preferred = lines.find(line => line.includes('ED25519')) ?? lines[0] ?? '';
    const fingerprint = preferred.split(' ')[1] ?? '';
    if (!fingerprint.startsWith('SHA256:'))
        throw Errors.hostUnreachable();
    return {keys: `${keys}\n`, fingerprint, allFingerprints: fingerprintSet(lines)};
}

/** Fetches the Spark's host keys. A stalled banner is killed; a previously trusted key is reused. */
export async function scanHostKeys(host, port) {
    setupLog(`identity scan ${host}:${port} start`);
    let lastError = '';
    for (let attempt = 1; attempt <= 3; attempt++) {
        const scan = await execute([
            program('ssh-keyscan'), '-T', '4', '-t', 'ed25519', '-p', String(port), host,
        ], {timeoutSeconds: 8});
        try {
            const parsed = await parsedHostKeys(hostKeyLines(scan.stdout));
            setupLog(`identity scan ok attempt=${attempt} ${parsed.fingerprint}`);
            return parsed;
        } catch {
            lastError = (scan.stderr || '').trim();
            setupLog(`identity scan empty attempt=${attempt} status=${scan.status} ${lastError.slice(0, 180)}`);
            if (attempt < 3)
                await sleep(600);
        }
    }
    const name = knownHostName(host, port);
    if (GLib.file_test(Config.KNOWN_HOSTS, GLib.FileTest.EXISTS)) {
        const found = await execute([program('ssh-keygen'), '-F', name, '-f', Config.KNOWN_HOSTS], {timeoutSeconds: 8});
        if (found.status === 0) {
            try {
                const cached = await parsedHostKeys(hostKeyLines(found.stdout));
                setupLog(`identity scan timed out; using previously trusted key ${cached.fingerprint}`);
                return cached;
            } catch {
                // fall through
            }
        }
    }
    setupLog(`identity scan failed ${lastError.slice(0, 180)}`);
    throw Errors.hostUnreachable();
}

/** Fingerprints that the store (~/.MyDGX/known_hosts by default) already trusts for host:port. */
export async function knownFingerprints(host, port, store = Config.KNOWN_HOSTS) {
    if (!GLib.file_test(store, GLib.FileTest.EXISTS))
        return new Set();
    const found = await execute([program('ssh-keygen'), '-F', knownHostName(host, port), '-f', store], {timeoutSeconds: 10});
    if (found.status !== 0)
        return new Set();
    const keys = found.stdout.split('\n').filter(line => line && !line.startsWith('#')).join('\n');
    return fingerprintSet(await fingerprintLines(keys));
}

export async function trustHostKeys(keys, host, port, store = Config.KNOWN_HOSTS) {
    Config.ensureSupportLayout();
    if (GLib.file_test(store, GLib.FileTest.EXISTS)) {
        const existing = await execute([program('ssh-keygen'), '-F', knownHostName(host, port), '-f', store], {timeoutSeconds: 10});
        if (existing.status === 0)
            return;
    }
    const stream = Gio.File.new_for_path(store).append_to(Gio.FileCreateFlags.PRIVATE, null);
    stream.write_all(new TextEncoder().encode(keys), null);
    stream.close(null);
    GLib.chmod(store, 0o600);
}

/** Replaces the stored keys for host:port after the user confirmed a changed fingerprint. */
export async function replaceHostKeys(keys, host, port, store = Config.KNOWN_HOSTS) {
    if (GLib.file_test(store, GLib.FileTest.EXISTS)) {
        await execute([program('ssh-keygen'), '-R', knownHostName(host, port), '-f', store], {timeoutSeconds: 10});
        try {
            Gio.File.new_for_path(`${store}.old`).delete(null);
        } catch {
            // ssh-keygen did not leave a backup.
        }
    }
    await trustHostKeys(keys, host, port, store);
}

/** Rejects public keys and non-key files; reads the file only, so loose permissions do not matter. */
export function checkPrivateKeyText(path) {
    const expanded = Config.expandHome(path);
    let text;
    try {
        const info = Gio.File.new_for_path(expanded).query_info('standard::size', Gio.FileQueryInfoFlags.NONE, null);
        if (info.get_size() >= 64 * 1024)
            throw new Error();
        text = (Config.readTextFile(expanded) ?? '').trim();
    } catch {
        throw Errors.notPrivateKey();
    }
    if (expanded.endsWith('.pub') || PUBLIC_KEY.test(text))
        throw Errors.publicKeyChosen();
    if (!text.startsWith('-----BEGIN') || !text.includes('PRIVATE KEY-----'))
        throw Errors.notPrivateKey();
}

export async function inspectPrivateKey(path) {
    checkPrivateKeyText(path);
    const expanded = Config.expandHome(path);
    const listed = await execute([program('ssh-keygen'), '-l', '-f', expanded], {timeoutSeconds: 10});
    const fingerprint = [...fingerprintSet([listed.stdout])][0];
    if (listed.status !== 0 || !fingerprint)
        throw Errors.notPrivateKey();
    const unlocked = await execute([program('ssh-keygen'), '-y', '-P', '', '-f', expanded], {timeoutSeconds: 10});
    return {fingerprint, encrypted: unlocked.status !== 0};
}

export async function agentHasKey(fingerprint) {
    try {
        const listed = await execute([program('ssh-add'), '-l'], {timeoutSeconds: 10});
        return listed.stdout.includes(fingerprint);
    } catch {
        return false;
    }
}

/**
 * SSH_ASKPASS helper: the secret reaches ssh through a FIFO in a 0700 directory, written by a
 * small shell that received it on stdin, so it is never stored on disk nor visible in argv.
 */
async function withAskpass(secret, action) {
    Config.ensureSupportLayout();
    const dir = GLib.build_filenamev([Config.RUN_DIR, `askpass-${GLib.uuid_string_random()}`]);
    GLib.mkdir_with_parents(dir, 0o700);
    const fifo = GLib.build_filenamev([dir, 'secret']);
    const script = GLib.build_filenamev([dir, 'askpass']);
    let writer = null;
    try {
        const made = await execute(['mkfifo', '-m', '600', fifo], {timeoutSeconds: 5});
        if (made.status !== 0)
            throw Errors.sshFailed();
        Config.writePrivateFile(script, `#!/bin/sh\nexec cat ${shellQuote(fifo)}\n`);
        GLib.chmod(script, 0o700);
        writer = Gio.Subprocess.new(['/bin/sh', '-c',
            'IFS= read -r secret; for attempt in 1 2; do printf "%s\\n" "$secret" > "$1" || exit 0; done', 'mydgx-askpass', fifo],
        Gio.SubprocessFlags.STDIN_PIPE);
        const stdin = writer.get_stdin_pipe();
        stdin.write_all(new TextEncoder().encode(`${secret}\n`), null);
        stdin.close(null);
        return await action({
            SSH_ASKPASS: script,
            SSH_ASKPASS_REQUIRE: 'force',
            DISPLAY: GLib.getenv('DISPLAY') || ':0',
        });
    } finally {
        writer?.force_exit();
        await execute(['rm', '-rf', '--', dir], {timeoutSeconds: 5}).catch(() => {});
    }
}

/** Unlocks a passphrase-protected key into the session's ssh-agent. */
export async function addKeyToAgent(path, passphrase) {
    const result = await withAskpass(passphrase, env =>
        execute([program('ssh-add'), Config.expandHome(path)], {env, timeoutSeconds: 20}));
    if (result.status !== 0)
        throw Errors.wrongPassphrase();
}

/** Public half of a private key: its .pub, the key itself if unencrypted, or ssh-agent. */
export async function publicKey(path, info) {
    const expanded = Config.expandHome(path);
    const pub = (Config.readTextFile(`${expanded}.pub`) ?? '').trim();
    if (PUBLIC_KEY.test(pub))
        return pub;
    if (!info.encrypted) {
        const derived = await execute([program('ssh-keygen'), '-y', '-P', '', '-f', expanded], {timeoutSeconds: 10});
        if (derived.status === 0)
            return derived.stdout.trim();
    }
    const listed = await execute([program('ssh-add'), '-L'], {timeoutSeconds: 10});
    for (const line of listed.stdout.split('\n').filter(Boolean)) {
        if ((await fingerprintLines(line))[0]?.includes(info.fingerprint))
            return line;
    }
    throw Errors.missingKeyPair();
}

/** Creates ~/.MyDGX/keys/<id> (ed25519, no passphrase, 0600) unless that pair already exists. */
export async function generateKeyPair(profileID, alias) {
    Config.ensureSupportLayout();
    const privateKey = GLib.build_filenamev([Config.KEYS_DIR, profileID]);
    const hasPrivate = GLib.file_test(privateKey, GLib.FileTest.EXISTS);
    const hasPublic = GLib.file_test(`${privateKey}.pub`, GLib.FileTest.EXISTS);
    if (!hasPrivate || !hasPublic) {
        if (hasPrivate || hasPublic)
            throw Errors.keyGenerationFailed();
        const made = await execute([program('ssh-keygen'), '-q', '-t', 'ed25519', '-a', '64', '-N', '',
            '-C', `MyDGX ${alias}`, '-f', privateKey], {timeoutSeconds: 30});
        if (made.status !== 0)
            throw Errors.keyGenerationFailed();
    }
    GLib.chmod(privateKey, 0o600);
    GLib.chmod(`${privateKey}.pub`, 0o644);
    return privateKey;
}

function sshOptions(profile, {connectTimeout = 10} = {}) {
    return [
        '-o', `ConnectTimeout=${connectTimeout}`,
        '-o', `UserKnownHostsFile=${Config.knownHostsFor(profile)}`,
        '-o', 'StrictHostKeyChecking=yes',
        '-p', String(profile.ssh.port),
    ];
}

export function isTransientSSHFailure(error, stderr = '') {
    const message = String(error?.message || error || '');
    if (message.includes('agotó el tiempo') || message.includes('timed out') ||
        message.includes('No se pudo contactar') || message.includes('Couldn’t reach') ||
        message.includes('No se pudo completar'))
        return true;
    const value = String(stderr).toLowerCase();
    return ['timed out', 'connection reset', 'broken pipe', 'connection closed']
        .some(text => value.includes(text));
}

export function classify(stderr, passwordLogin) {
    const value = stderr.toLowerCase();
    if (value.includes('identification has changed') || value.includes('host key verification failed'))
        return Errors.hostKeyChanged();
    if (value.includes('permission denied')) {
        // OpenSSH lists offered methods in "(publickey,password)". "Please try again"
        // is a wrong-password prompt and must not be treated as password-login disabled.
        const methods = value.match(/permission denied \(([^)]*)\)/);
        if (passwordLogin && methods &&
            !methods[1].includes('password') && !methods[1].includes('keyboard-interactive'))
            return Errors.passwordLoginDisabled();
        return passwordLogin ? Errors.wrongPassword() : Errors.keyRejected();
    }
    if (value.includes('operation timed out') || value.includes('connection timed out') ||
        (passwordLogin && !value.trim()))
        return passwordLogin ? Errors.authorizeTimedOut() : Errors.hostUnreachable();
    if (['timed out', 'refused', 'no route', 'could not resolve', 'network is unreachable', 'connection reset']
        .some(text => value.includes(text)))
        return Errors.hostUnreachable();
    return Errors.sshFailed();
}

/** Remote shell that installs one public key; key is base64 so SSH stdin stays free for askpass. */
export function authorizePublicKeyCommand(publicKey) {
    const value = String(publicKey || '').trim();
    if (!PUBLIC_KEY.test(value) || value.includes('\n'))
        throw Errors.missingKeyPair();
    const encoded = GLib.base64_encode(new TextEncoder().encode(value));
    return 'umask 077; mkdir -p "$HOME/.ssh"; touch "$HOME/.ssh/authorized_keys"; ' +
        `key="$(printf '%s' ${shellQuote(encoded)} | base64 -d)"; ` +
        'grep -qxF "$key" "$HOME/.ssh/authorized_keys" ' +
        '|| printf \'%s\\n\' "$key" >> "$HOME/.ssh/authorized_keys"; ' +
        'chmod 700 "$HOME/.ssh"; chmod 600 "$HOME/.ssh/authorized_keys"';
}

function sleep(ms) {
    return new Promise(resolve => GLib.timeout_add(GLib.PRIORITY_DEFAULT, ms, () => {
        resolve();
        return GLib.SOURCE_REMOVE;
    }));
}

/** Installs the public key with the account password, appending it once to authorized_keys. */
export async function installPublicKey(profile, password, key = null) {
    const value = (key ?? Config.readTextFile(`${Config.expandHome(profile.ssh.identityFile)}.pub`) ?? '').trim();
    const remote = authorizePublicKeyCommand(value);
    // Short attempts: ConnectTimeout does not always cover banner exchange hangs.
    const attempts = 4;
    const connectTimeout = 12;
    let lastError = Errors.sshFailed();
    for (let attempt = 1; attempt <= attempts; attempt++) {
        const result = await withAskpass(password, env => execute([
            program('ssh'), ...sshOptions(profile, {connectTimeout}),
            '-o', 'ConnectionAttempts=1',
            '-o', 'PubkeyAuthentication=no',
            '-o', 'PreferredAuthentications=keyboard-interactive,password',
            '-o', 'NumberOfPasswordPrompts=1',
            `${profile.ssh.user}@${profile.ssh.host}`, remote,
        ], {env, timeoutSeconds: 18}));
        if (result.status === 0)
            return;
        lastError = classify(result.stderr, true);
        const fatal = [Errors.wrongPassword().message, Errors.passwordLoginDisabled().message,
            Errors.hostKeyChanged().message, Errors.wrongSudoPassword().message];
        if (fatal.includes(lastError.message))
            throw lastError;
        if (attempt < attempts && isTransientSSHFailure(lastError, result.stderr)) {
            await sleep(attempt * 800);
            continue;
        }
        throw lastError;
    }
    throw lastError;
}

function runRemote(profile, command, {
    input = null, timeoutSeconds = 14, connectTimeout = 10, session = null,
} = {}) {
    const identity = Config.expandHome(profile.ssh.identityFile);
    if (!GLib.file_test(identity, GLib.FileTest.EXISTS))
        throw Errors.missingKeyPair();
    const options = [...sshOptions(profile, {connectTimeout})];
    if (session?.isOpen)
        options.push(...session.multiplexOptions());
    return execute([
        program('ssh'), ...options,
        '-o', 'BatchMode=yes',
        '-o', 'ConnectionAttempts=1',
        ...identityArguments(identity),
        `${profile.ssh.user}@${profile.ssh.host}`, command,
    ], {input, timeoutSeconds});
}

/** One authenticated SSH held open so later wizard steps reuse it (WAN NATs drop bursts of sessions). */
export class SharedSession {
    constructor() {
        const token = String(GLib.uuid_string_random()).slice(0, 6);
        this.socketPath = GLib.build_filenamev([Config.RUN_DIR, `cm-${token}`]);
        this._started = false;
        this._destination = '';
    }

    get isOpen() {
        return this._started;
    }

    multiplexOptions() {
        return ['-o', 'ControlMaster=no', '-o', `ControlPath=${this.socketPath}`];
    }

    async open(profile) {
        Config.ensureSupportLayout();
        const identity = Config.expandHome(profile.ssh.identityFile);
        if (!GLib.file_test(identity, GLib.FileTest.EXISTS))
            throw Errors.missingKeyPair();
        try {
            Gio.File.new_for_path(this.socketPath).delete(null);
        } catch {
            // Not there yet.
        }
        const target = `${profile.ssh.user}@${profile.ssh.host}`;
        setupLog(`ssh session opening ${target}:${profile.ssh.port}`);
        const result = await execute([
            program('ssh'), ...sshOptions(profile, {connectTimeout: 15}),
            '-o', 'BatchMode=yes',
            '-o', 'ConnectionAttempts=1',
            '-o', 'ControlMaster=yes',
            '-o', `ControlPath=${this.socketPath}`,
            '-o', 'ControlPersist=90',
            '-fN',
            ...identityArguments(identity),
            target,
        ], {timeoutSeconds: 20});
        if (result.status !== 0) {
            const detail = (result.stderr || '').trim();
            setupLog(`ssh session open failed status=${result.status} ${detail.slice(0, 240)}`);
            try {
                Gio.File.new_for_path(this.socketPath).delete(null);
            } catch {
                // Ignore.
            }
            throw classify(result.stderr, false);
        }
        this._started = true;
        this._destination = target;
        setupLog(`ssh session ready ${this.socketPath}`);
    }

    async close() {
        const wasOpen = this._started;
        const target = this._destination;
        this._started = false;
        if (!wasOpen) {
            try {
                Gio.File.new_for_path(this.socketPath).delete(null);
            } catch {
                // Ignore.
            }
            return;
        }
        await execute([
            program('ssh'), '-o', `ControlPath=${this.socketPath}`, '-O', 'exit', target,
        ], {timeoutSeconds: 5}).catch(() => null);
        try {
            Gio.File.new_for_path(this.socketPath).delete(null);
        } catch {
            // Ignore.
        }
        setupLog('ssh session closed');
    }
}

/** Password SSH is off. Install the new key with a login that already works on this host. */
export async function installPublicKeyThroughExistingLogin(profile, publicKey, donors) {
    const value = String(publicKey || '').trim();
    if (!PUBLIC_KEY.test(value) || value.includes('\n'))
        throw Errors.missingKeyPair();
    const sameUser = authorizePublicKeyCommand(value);
    const tried = [];
    for (const donor of donors) {
        const identity = Config.expandHome(donor.ssh.identityFile);
        if (!GLib.file_test(identity, GLib.FileTest.EXISTS))
            continue;
        const door = cloneProfile(donor);
        door.ssh.host = profile.ssh.host;
        door.ssh.port = profile.ssh.port;
        const label = `${door.ssh.user}@${door.ssh.host}`;
        tried.push(label);
        const probe = await runRemote(door, 'echo ok', {timeoutSeconds: 12, connectTimeout: 8});
        setupLog(`authorize donor ${label} status=${probe.status} ${(probe.stderr || '').slice(0, 120)}`);
        if (probe.status !== 0 || !(probe.stdout || '').includes('ok'))
            continue;
        if (door.ssh.user === profile.ssh.user) {
            const installed = await runRemote(door, sameUser, {timeoutSeconds: 12, connectTimeout: 8});
            setupLog(`authorize donor install status=${installed.status}`);
            if (installed.status === 0)
                return;
            continue;
        }
        const encoded = GLib.base64_encode(new TextEncoder().encode(value));
        const account = shellQuote(profile.ssh.user);
        const script = [
            `home=$(getent passwd ${account} | cut -d: -f6)`,
            'if [ -z "$home" ]; then echo NOUSER; exit 2; fi',
            'if ! sudo -n true 2>/dev/null; then echo NOSUDO; exit 3; fi',
            `key=$(printf '%s' ${shellQuote(encoded)} | base64 -d)`,
            `sudo -n install -d -m 700 -o ${account} -g ${account} "$home/.ssh"`,
            'tmp=$(mktemp)',
            'printf \'%s\\n\' "$key" > "$tmp"',
            'sudo -n cp "$home/.ssh/authorized_keys" "$tmp.cur" 2>/dev/null || : > "$tmp.cur"',
            'if ! grep -qxF "$key" "$tmp.cur"; then cat "$tmp" >> "$tmp.cur"; fi',
            'sudo -n cp "$tmp.cur" "$home/.ssh/authorized_keys"',
            `sudo -n chown ${account}:${account} "$home/.ssh/authorized_keys"`,
            'sudo -n chmod 600 "$home/.ssh/authorized_keys"',
            'rm -f "$tmp" "$tmp.cur"',
            'echo INSTALLED',
        ].join('\n');
        const installed = await runRemote(door, script, {timeoutSeconds: 15, connectTimeout: 8});
        const output = (installed.stdout || '').trim();
        setupLog(`authorize donor sudo status=${installed.status} out=${output.slice(0, 80)}`);
        if (output.includes('NOUSER')) {
            throw Errors.authorizeFailed(fmt(
                _('El usuario %s no existe en %s. La cuenta que sí entra con clave es %s.'),
                profile.ssh.user, profile.ssh.host, door.ssh.user));
        }
        if (output.includes('INSTALLED'))
            return;
    }
    const list = tried.length ? tried.join(', ') : _('ninguna');
    throw Errors.authorizeFailed(fmt(
        _('%s@%s no acepta contraseña, solo clave pública. No pude instalar la clave nueva con los accesos ya guardados (%s).'),
        profile.ssh.user, profile.ssh.host, list));
}

function cloneProfile(profile) {
    return JSON.parse(JSON.stringify(profile));
}

export async function verifyKeyAccess(profile, {attempts = 1, session = null} = {}) {
    const total = Math.max(1, attempts);
    let lastError = Errors.sshFailed();
    for (let attempt = 1; attempt <= total; attempt++) {
        const result = await runRemote(profile, 'true', {timeoutSeconds: 14, connectTimeout: 10, session});
        if (result.status === 0)
            return;
        lastError = classify(result.stderr, false);
        if (attempt < total && isTransientSSHFailure(lastError, result.stderr)) {
            await sleep(700);
            continue;
        }
        throw lastError;
    }
    throw lastError;
}

/** Reads brand, model, operating system and MyDGX state once logged in. */
export async function inspect(profile, {session = null} = {}) {
    const directory = shellQuote(profile.deployment.remoteDirectory);
    const script = [
        'field() { sed -n "s/^$1=//p" "$2" 2>/dev/null | head -n1 | tr -d \'"\'; }',
        'printf \'vendor=%s\\n\' "$(cat /sys/devices/virtual/dmi/id/sys_vendor 2>/dev/null)"',
        'printf \'product=%s\\n\' "$(cat /sys/devices/virtual/dmi/id/product_name 2>/dev/null)"',
        'printf \'os=%s\\n\' "$(field PRETTY_NAME /etc/os-release)"',
        'dgx="$(field DGX_PRETTY_NAME /etc/dgx-release)"',
        '[ -n "$dgx" ] || { [ -r /etc/dgx-release ] && dgx="DGX OS"; }',
        'version="$(field DGX_OTA_VERSION /etc/dgx-release)"',
        '[ -n "$version" ] || version="$(field DGX_SWBUILD_VERSION /etc/dgx-release)"',
        'printf \'dgx=%s\\n\' "${dgx}${version:+ $version}"',
        'printf \'hostname=%s\\n\' "$(hostname 2>/dev/null)"',
        'printf \'arch=%s\\n\' "$(uname -m)"',
        'printf \'gpu=%s\\n\' "$(timeout -k 1 2 nvidia-smi --query-gpu=name --format=csv,noheader 2>/dev/null | head -n1 || true)"',
        'if timeout -k 1 2 sudo -n true 2>/dev/null; then echo sudo=1; else echo sudo=0; fi',
        `[ -x "$HOME"/${directory}/start.sh ] && echo mydgx=1 || echo mydgx=0`,
        'timeout -k 1 2 systemctl is-active --quiet mydgx 2>/dev/null && echo service=1 || echo service=0',
        `configured() { grep -Eq "^$1=['\\"]?[^'\\"[:space:]]" "$HOME"/${directory}/.env 2>/dev/null; }`,
        'configured MYDGX_DASHBOARD_PASSWORD && echo password=1 || echo password=0',
        'configured MYDGX_API_KEY && echo api_key=1 || echo api_key=0',
        `grep -Eq "^MYDGX_SPARK_LANGUAGE=['\\"]?(es|en)['\\"]?$" "$HOME"/${directory}/.env 2>/dev/null && echo language=1 || echo language=0`,
    ].join('\n');
    setupLog(`inspect start user=${profile.ssh.user} host=${profile.ssh.host} port=${profile.ssh.port}`);
    let last = null;
    const attempts = session?.isOpen ? 1 : 2;
    for (let attempt = 1; attempt <= attempts; attempt++) {
        last = await runRemote(profile, script, {timeoutSeconds: 20, connectTimeout: 8, session});
        if (last.status === 0) {
            setupLog(`inspect ok attempt=${attempt}`);
            return parseFacts(last.stdout);
        }
        const detail = (last.stderr || '').trim();
        setupLog(`inspect fail attempt=${attempt} status=${last.status} ${detail.slice(0, 200)}`);
        if (attempt < attempts && isTransientSSHFailure(classify(last.stderr, false), last.stderr)) {
            await sleep(attempt * 800);
            continue;
        }
        throw classify(last.stderr, false);
    }
    throw classify(last?.stderr || '', false);
}

export function parseFacts(text) {
    const facts = {
        vendor: '', product: '', operatingSystem: '', dgxRelease: '', hostname: '', architecture: '', gpu: '',
        sudoWithoutPassword: false, mydgxInstalled: false, mydgxRunning: false,
        dashboardPasswordSet: false, apiKeySet: false, languageSet: false,
    };
    const names = {vendor: 'vendor', product: 'product', os: 'operatingSystem', dgx: 'dgxRelease',
        hostname: 'hostname', arch: 'architecture', gpu: 'gpu'};
    for (const line of text.split('\n')) {
        const index = line.indexOf('=');
        if (index < 0)
            continue;
        const key = line.slice(0, index);
        const value = line.slice(index + 1).trim().slice(0, 160);
        if (names[key])
            facts[names[key]] = value;
        else if (key === 'sudo')
            facts.sudoWithoutPassword = value === '1';
        else if (key === 'mydgx')
            facts.mydgxInstalled = value === '1';
        else if (key === 'service')
            facts.mydgxRunning = value === '1';
        else if (key === 'password')
            facts.dashboardPasswordSet = value === '1';
        else if (key === 'api_key')
            facts.apiKeySet = value === '1';
        else if (key === 'language')
            facts.languageSet = value === '1';
    }
    return facts;
}

export function isValidDashboardPassword(value) {
    return value.length >= 12 && value.length <= 128 && /^[\x21-\x7e]+$/.test(value) && !/["'\\$`]/.test(value);
}

export function isValidApiKey(value) {
    return /^[A-Za-z0-9_-]{32,256}$/.test(value);
}

/**
 * deploy.sh keeps whatever the Spark already has, so only missing values are checked.
 * Returns null when ready, otherwise the message to show.
 */
export function dashboardAccessProblem(facts, {password, passwordRepeat, apiKey, apiKeyRepeat}) {
    if (!facts.dashboardPasswordSet) {
        if (!isValidDashboardPassword(password))
            return _('La contraseña del panel debe tener entre 12 y 128 caracteres visibles, sin espacios, comillas, \\, $ ni `.');
        if (password !== passwordRepeat)
            return _('Las contraseñas del panel no coinciden.');
    }
    if (!facts.apiKeySet && (apiKey || apiKeyRepeat)) {
        if (!isValidApiKey(apiKey))
            return _('La clave API debe tener entre 32 y 256 caracteres: letras, números, - o _. Déjala vacía para generarla.');
        if (apiKey !== apiKeyRepeat)
            return _('Las claves API no coinciden.');
    }
    return null;
}

/** Checks the administrator password before a long installation starts. */
export async function checkSudo(profile, password, {session = null} = {}) {
    const result = await runRemote(profile, "sudo -k; sudo -S -p '' -v 2>/dev/null && echo ok",
        {input: `${password}\n`, timeoutSeconds: 25, session});
    return result.stdout.includes('ok');
}

/**
 * Writes the assistant profile into Preferences before installation, without forcing
 * the active device when another Spark is already in use (makeActive=false).
 */
export function stageSetupProfile(profile, {makeActive = false} = {}) {
    let config;
    try {
        config = Config.loadConfig();
    } catch {
        config = Config.defaultConfig();
    }
    config.connections = config.connections.filter(c => !(Config.isUnconfigured(c) && c.id !== profile.id));
    const index = config.connections.findIndex(c => c.id === profile.id);
    if (index >= 0)
        config.connections[index] = profile;
    else
        config.connections.push(profile);
    if (makeActive)
        config.activeConnectionID = profile.id;
    else if (!config.connections.some(c => c.id === config.activeConnectionID))
        config.activeConnectionID = profile.id;
    Config.saveConfig(config);
    setupLog(`profile staged id=${profile.id} alias=${profile.alias} ${profile.ssh.user}@${profile.ssh.host}:${profile.ssh.port} active=${makeActive}`);
    return config;
}

// ---- profiles -----------------------------------------------------------------------------------

export function sanitizedAlias(value) {
    const allowed = [...value].filter(ch => /[\p{L}\p{N} ._-]/u.test(ch)).join('').trim().slice(0, 60);
    return allowed.length >= 2 ? allowed : 'DGX Spark';
}

export function uniqueAlias(base, connections, exceptID = null) {
    const clean = sanitizedAlias(base);
    const taken = new Set(connections.filter(c => c.id !== exceptID).map(c => c.alias.toLowerCase()));
    if (!taken.has(clean.toLowerCase()))
        return clean;
    for (let number = 2; number < 100; number++) {
        if (!taken.has(`${clean} ${number}`.toLowerCase()))
            return `${clean} ${number}`;
    }
    return `${clean} ${String(exceptID ?? GLib.uuid_string_random()).slice(0, 4)}`;
}

function normalizedHost(value) {
    let host = String(value ?? '').toLowerCase().replace(/^[. ]+|[. ]+$/g, '');
    if (host.endsWith('.local'))
        host = host.slice(0, -'.local'.length);
    return ['localhost', '127.0.0.1', '::1'].includes(host) ? '' : host;
}

export function isIPAddress(value) {
    return /^\d{1,3}(\.\d{1,3}){3}$/.test(value) || (value.includes(':') && /^[0-9a-fA-F:]+$/.test(value));
}

/** Same SSH host key, same hostname or same host:port as a saved profile means the same Spark. */
export async function matchingProfile(connections, {host, port, hostname, fingerprints, exceptID}) {
    const names = new Set([host, hostname].map(normalizedHost).filter(Boolean));
    const profiles = connections.filter(c => c.id !== exceptID && c.kind !== 'axforge' && c.ssh.host);
    for (const profile of profiles) {
        const endpoints = [[profile.ssh.host, profile.ssh.port], [profile.ssh.publicHost, profile.ssh.publicPort]]
            .filter(([name]) => name);
        for (const [knownHost, knownPort] of endpoints) {
            const known = await knownFingerprints(knownHost, knownPort);
            if ([...known].some(value => fingerprints.has(value)))
                return profile;
        }
    }
    return profiles.find(profile => {
        if (profile.ssh.host.toLowerCase() === host.toLowerCase() && profile.ssh.port === port)
            return true;
        return [profile.ssh.host, profile.apiHost].map(normalizedHost)
            .some(name => name && !isIPAddress(name) && names.has(name));
    }) ?? null;
}

/** Keeps the saved profile's settings and takes the SSH access the assistant just verified. */
export function mergeProfile(existing, verified) {
    const merged = JSON.parse(JSON.stringify(existing));
    merged.alias = verified.alias;
    merged.ssh.user = verified.ssh.user;
    merged.ssh.identityFile = verified.ssh.identityFile;
    if (!merged.ssh.host || (isIPAddress(merged.ssh.host) && merged.ssh.host !== verified.ssh.host)) {
        if (merged.apiHost === merged.ssh.host || !merged.apiHost)
            merged.apiHost = verified.apiHost;
        merged.ssh.host = verified.ssh.host;
        merged.ssh.port = verified.ssh.port;
    }
    return merged;
}

// ---- OEMDATA ------------------------------------------------------------------------------------

/** Writes the cloud-init seed that keeps NVIDIA's official first boot (no users, no credentials). */
export function writeOEMDataSeed(volume) {
    const dir = Gio.File.new_for_path(volume);
    let info;
    try {
        info = dir.query_info('standard::type,access::can-write', Gio.FileQueryInfoFlags.NOFOLLOW_SYMLINKS, null);
    } catch {
        info = null;
    }
    if (!info || info.get_file_type() !== Gio.FileType.DIRECTORY || !info.get_attribute_boolean('access::can-write') ||
        GLib.path_get_basename(volume).toUpperCase() !== 'OEMDATA')
        throw new SetupError(_('Selecciona un volumen montado, escribible y etiquetado exactamente OEMDATA.'));
    const files = {
        'meta-data': `instance-id: mydgx-${GLib.uuid_string_random().toLowerCase()}\n`,
        'user-data': [
            '#cloud-config',
            '# MyDGX conserva el OOBE oficial y no crea usuarios ni credenciales.',
            'growpart:',
            "  mode: 'off'",
            'no_ssh_fingerprints: true',
            'resize_rootfs: false',
            'preserve_hostname: true',
            'users: []',
            '',
        ].join('\n'),
    };
    for (const [name, contents] of Object.entries(files)) {
        const target = dir.get_child(name);
        if (target.query_exists(null)) {
            const existing = target.query_info('standard::type', Gio.FileQueryInfoFlags.NOFOLLOW_SYMLINKS, null);
            if (existing.get_file_type() !== Gio.FileType.REGULAR)
                throw new SetupError(fmt(_('No se sobrescribirá %s porque no es un archivo regular seguro.'), name));
        }
        target.replace_contents(new TextEncoder().encode(contents), null, false, Gio.FileCreateFlags.NONE, null);
        GLib.chmod(target.get_path(), 0o644);
    }
}

// ---- automatic import ---------------------------------------------------------------------------

function securePrivateKey(path) {
    try {
        const info = Gio.File.new_for_path(path).query_info('standard::type,unix::mode', Gio.FileQueryInfoFlags.NONE, null);
        return info.get_file_type() === Gio.FileType.REGULAR && (info.get_attribute_uint32('unix::mode') & 0o077) === 0;
    } catch {
        return false;
    }
}

/** Private keys this user already has: the profiles' keys, then ~/.ssh and ~/.MyDGX/keys. */
export function candidateIdentities(config) {
    const paths = config.connections.map(c => c.ssh.identityFile).filter(Boolean);
    for (const dir of [GLib.build_filenamev([GLib.get_home_dir(), '.ssh']), Config.KEYS_DIR]) {
        try {
            const children = Gio.File.new_for_path(dir).enumerate_children('standard::name', Gio.FileQueryInfoFlags.NONE, null);
            let info;
            while ((info = children.next_file(null)) !== null) {
                const name = info.get_name();
                if (name.endsWith('.pub'))
                    paths.push(GLib.build_filenamev([dir, name.slice(0, -4)]));
            }
        } catch {
            // Missing folder.
        }
    }
    const home = `${GLib.get_home_dir()}/`;
    const seen = new Set();
    const result = [];
    for (const value of paths) {
        const expanded = Config.expandHome(value);
        if (seen.has(expanded) || !securePrivateKey(expanded))
            continue;
        seen.add(expanded);
        result.push(expanded.startsWith(home) ? `~/${expanded.slice(home.length)}` : expanded);
    }
    return result;
}

function allocatePorts(connections) {
    const used = new Set(connections.flatMap(c => [c.tunnel.localAPIPort, c.tunnel.localOpenWebUIPort,
        c.tunnel.localComfyUIPort, c.tunnel.localGatewayPort, c.tunnel.localDGXDashboardPort]));
    for (let offset = 0; offset <= 40000; offset += 10000) {
        const ports = {api: 18088 + offset, openWebUI: 13000 + offset, comfyUI: 18188 + offset,
            gateway: 14000 + offset, dashboard: 11000 + offset};
        if (Object.values(ports).every(port => port <= 65535 && !used.has(port)))
            return ports;
    }
    return {api: 65087, openWebUI: 65088, comfyUI: 65089, gateway: 65090, dashboard: 65091};
}

async function resolvedAddresses(host) {
    const values = new Set([String(host).toLowerCase().replace(/\.$/, '')]);
    try {
        const resolver = Gio.Resolver.get_default();
        const addresses = await new Promise((resolve, reject) => {
            resolver.lookup_by_name_async(host, null, (r, result) => {
                try {
                    resolve(r.lookup_by_name_finish(result));
                } catch (error) {
                    reject(error);
                }
            });
        });
        for (const address of addresses)
            values.add(address.to_string().toLowerCase());
    } catch {
        // Unresolvable: only the literal name is compared.
    }
    return values;
}

/** Profile the importer would add for a discovered device, before verifying any key. */
export function importedProfile(device, config) {
    const profile = Config.defaultConnection();
    const cleaned = device.name.replace(/[^\p{L}\p{N} ._-]/gu, ' ').split(/\s+/).filter(Boolean).join(' ');
    const shortHost = device.connectionHost.split('.')[0] || device.connectionHost;
    profile.alias = uniqueAlias((cleaned || `DGX ${shortHost}`).slice(0, 52), config.connections);
    profile.kind = 'lan';
    profile.apiHost = device.connectionHost;
    profile.ssh = {...profile.ssh, host: device.connectionHost, user: 'nvidia', port: device.port};
    const ports = allocatePorts(config.connections);
    profile.tunnel = {...profile.tunnel, enabled: true, localAPIPort: ports.api, localOpenWebUIPort: ports.openWebUI,
        localComfyUIPort: ports.comfyUI, localGatewayPort: ports.gateway, localDGXDashboardPort: ports.dashboard};
    profile.deployment = {...profile.deployment,
        sourcePath: Config.activeConnection(config)?.deployment.sourcePath ?? ''};
    return profile;
}

/**
 * Adds every discovered DGX that accepts one of this user's keys, as MyDGXTray's importer does.
 * progress({deviceID, stage, detail}) reports each step. Host keys are trusted on first use.
 */
export async function importDevices(devices, original, progress = () => {}) {
    const config = JSON.parse(JSON.stringify(original));
    const added = [];
    const existing = [];
    const unverified = [];
    const identities = candidateIdentities(config);
    for (const device of devices) {
        progress({deviceID: device.id, stage: 'verifying', detail: _('Comprobando identidad y claves SSH…')});
        const discovered = new Set([...await resolvedAddresses(device.connectionHost), ...await resolvedAddresses(device.host)]);
        let match = -1;
        for (const [index, c] of config.connections.entries()) {
            for (const name of [c.ssh.host, c.apiHost].filter(Boolean)) {
                const addresses = await resolvedAddresses(name);
                if ([...addresses].some(address => discovered.has(address)))
                    match = index;
            }
            if (match >= 0)
                break;
        }
        if (match >= 0) {
            const oldPort = config.connections[match].ssh.port;
            if (device.portVerified)
                config.connections[match].ssh.port = device.port;
            existing.push(device.name);
            let detail = _('Ya está configurado · puerto anunciado sin verificar');
            if (device.portVerified)
                detail = oldPort === device.port
                    ? fmt(_('Ya está configurado · SSH %s'), device.port)
                    : fmt(_('Ya configurado · SSH actualizado %s → %s'), oldPort, device.port);
            progress({deviceID: device.id, stage: 'existing', detail});
            continue;
        }
        const profile = importedProfile(device, config);
        try {
            const scan = await scanHostKeys(profile.ssh.host, profile.ssh.port);
            await trustHostKeys(scan.keys, profile.ssh.host, profile.ssh.port);
        } catch {
            // verifyKeyAccess below reports the device as unverified.
        }
        let verified = null;
        for (const identity of identities) {
            profile.ssh.identityFile = identity;
            try {
                await verifyKeyAccess(profile);
                verified = identity;
                break;
            } catch {
                // Next key.
            }
        }
        if (!verified) {
            unverified.push(device.name);
            progress({deviceID: device.id, stage: 'unverified', detail: _('No acepta ninguna clave SSH local')});
            continue;
        }
        progress({deviceID: device.id, stage: 'identifying', detail: _('Clave verificada; identificando hardware…')});
        try {
            const facts = await inspect(profile);
            const found = factsDevice(facts);
            profile.detectedDeviceModel = `${found.brand} ${found.model}`;
            profile.detectedDeviceVariant = found.variant;
        } catch {
            // Model stays pending until the API reports it.
        }
        config.connections.push(profile);
        added.push(profile.alias);
        progress({deviceID: device.id, stage: 'added',
            detail: profile.detectedDeviceModel ? fmt(_('Añadido · %s'), profile.detectedDeviceModel) : _('Añadido')});
    }
    config.connections = config.connections.filter(c => !(Config.isUnconfigured(c) && added.length));
    if (!config.connections.some(c => c.id === config.activeConnectionID))
        config.activeConnectionID = config.connections[0]?.id;
    return {config, added, existing, unverified};
}
