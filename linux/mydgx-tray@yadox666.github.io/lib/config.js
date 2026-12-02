import GLib from 'gi://GLib';
import Gio from 'gi://Gio';

import {_} from './i18n.js';

// Same layout and file format as MyDGXTray on macOS, so ~/.MyDGX/config can be copied between both.
export const SUPPORT_DIR = GLib.build_filenamev([GLib.get_home_dir(), '.MyDGX']);
export const CONFIG_PATH = GLib.build_filenamev([SUPPORT_DIR, 'config']);
export const KNOWN_HOSTS = GLib.build_filenamev([SUPPORT_DIR, 'known_hosts']);
export const CREDENTIALS_DIR = GLib.build_filenamev([SUPPORT_DIR, 'credentials']);
export const RUN_DIR = GLib.build_filenamev([SUPPORT_DIR, 'run']);
export const LOGS_DIR = GLib.build_filenamev([SUPPORT_DIR, 'logs']);
export const BIN_DIR = GLib.build_filenamev([SUPPORT_DIR, 'bin']);
export const KEYS_DIR = GLib.build_filenamev([SUPPORT_DIR, 'keys']);
export const BACKUPS_DIR = GLib.build_filenamev([SUPPORT_DIR, 'backups']);
export const SOURCE_DIR = GLib.build_filenamev([SUPPORT_DIR, 'source']);
export const SETTINGS_PATH = GLib.build_filenamev([SUPPORT_DIR, 'gnome-extension.json']);

export const MANAGED_PROFILE_IDS = new Set(['mydgx-default', 'mydgx-quick']);

// Same values as ConnectionKind in MyDGXTray.
export const KINDS = ['local', 'lan', 'axforge', 'remote'];

export function kindLabel(kind) {
    switch (kind) {
    case 'local': return _('Local');
    case 'axforge': return 'AxForge';
    case 'remote': return _('Remoto');
    default: return _('Red local');
    }
}

/** The empty first-run profile, which the setup assistant replaces. */
export function isUnconfigured(connection) {
    return connection.kind !== 'axforge' && !connection.ssh?.host;
}

/**
 * Rented AxForge machines get a new host key on every rental, so their keys live in a
 * per-profile file that is discarded when the session starts and when the machine powers off.
 */
export function sessionKnownHosts(id) {
    const safe = String(id).replace(/[^A-Za-z0-9_-]/g, '_').slice(0, 48);
    return GLib.build_filenamev([RUN_DIR, `known-hosts-${safe}`]);
}

export function knownHostsFor(connection) {
    return connection.kind === 'axforge' ? sessionKnownHosts(connection.id) : KNOWN_HOSTS;
}

export function forgetSessionHostKeys(connection) {
    if (connection.kind !== 'axforge')
        return;
    try {
        Gio.File.new_for_path(sessionKnownHosts(connection.id)).delete(null);
    } catch {
        // Not there yet.
    }
}

const SAFE_HOST = /^[A-Za-z0-9._:-]+$/;
const SAFE_USER = /^[A-Za-z0-9._-]+$/;
const SAFE_ACCOUNT = /^[A-Za-z0-9._-]{1,128}$/;
const SAFE_ALIAS = /^[A-Za-z0-9ÁÉÍÓÚÜÑáéíóúüñ ._-]{2,60}$/u;
const SAFE_REMOTE_DIRECTORY = /^(?!\/)(?!.*\.\.)[A-Za-z0-9._/-]+$/;

const encoder = new TextEncoder();
const decoder = new TextDecoder();

export function ensureSupportLayout() {
    for (const dir of [SUPPORT_DIR, CREDENTIALS_DIR, RUN_DIR, LOGS_DIR, BIN_DIR, KEYS_DIR, BACKUPS_DIR])
        GLib.mkdir_with_parents(dir, 0o700);
}

export function expandHome(path) {
    if (!path)
        return '';
    if (path === '~')
        return GLib.get_home_dir();
    if (path.startsWith('~/'))
        return GLib.build_filenamev([GLib.get_home_dir(), path.slice(2)]);
    return path;
}

function newIdentifier() {
    return GLib.uuid_string_random().toUpperCase();
}

export function defaultTunnel() {
    return {
        enabled: false,
        localAPIPort: 18088,
        remoteAPIHost: '127.0.0.1',
        remoteAPIPort: 8088,
        localOpenWebUIPort: 13000,
        remoteOpenWebUIHost: '127.0.0.1',
        remoteOpenWebUIPort: 3000,
        localComfyUIPort: 18188,
        remoteComfyUIHost: '127.0.0.1',
        remoteComfyUIPort: 8188,
        localGatewayPort: 14000,
        remoteGatewayHost: '127.0.0.1',
        remoteGatewayPort: 4000,
        localDGXDashboardPort: 11000,
        remoteDGXDashboardHost: '127.0.0.1',
        remoteDGXDashboardPort: 11000,
    };
}

export function defaultConnection() {
    return {
        id: newIdentifier(),
        alias: _('Mi DGX'),
        kind: 'lan',
        scheme: 'http',
        apiHost: '127.0.0.1',
        apiPort: 8088,
        dashboardPath: '/',
        apiKeyAccount: newIdentifier(),
        caCertificatePath: '',
        refreshIntervalSeconds: 5,
        ssh: {host: '', user: '', port: 22, publicHost: '', publicPort: 65022, identityFile: ''},
        tunnel: {...defaultTunnel(), enabled: true},
        deployment: {sourcePath: '', remoteDirectory: 'MyDGX-Dashboard'},
    };
}

// Unknown keys (detectedDeviceModel, fields added by newer macOS builds) are kept on save.
export function normalizeConnection(raw) {
    const base = defaultConnection();
    const value = raw && typeof raw === 'object' ? raw : {};
    return {
        ...base,
        ...value,
        kind: KINDS.includes(value.kind) ? value.kind : base.kind,
        tunnel: {...defaultTunnel(), ...(value.tunnel ?? {})},
        ssh: {...base.ssh, ...(value.ssh ?? {})},
        deployment: {...base.deployment, ...(value.deployment ?? {})},
    };
}

function isPort(value) {
    return Number.isInteger(value) && value >= 1 && value <= 65535;
}

function isHttpURL(value) {
    try {
        const uri = GLib.Uri.parse(value, GLib.UriFlags.NONE);
        return ['http', 'https'].includes(uri.get_scheme()) && Boolean(uri.get_host());
    } catch {
        return false;
    }
}

export function validateConnection(c) {
    if (!SAFE_ALIAS.test(c.alias ?? ''))
        throw new Error(_('El alias del equipo no es válido.'));
    if (!['http', 'https'].includes(c.scheme) || !SAFE_HOST.test(c.apiHost ?? '') ||
        !SAFE_ACCOUNT.test(c.apiKeyAccount ?? '') || !isPort(c.apiPort) ||
        !Number.isInteger(c.refreshIntervalSeconds) || c.refreshIntervalSeconds < 1 ||
        c.refreshIntervalSeconds > 3600)
        throw new Error(_('El servidor debe usar http o https y tener una dirección válida.'));
    const openWebUI = (c.openWebUIURL ?? '').trim();
    if (openWebUI && !isHttpURL(openWebUI))
        throw new Error(_('La URL de Open WebUI debe ser una dirección http o https válida.'));
    const ssh = c.ssh;
    if ((ssh.host && !SAFE_HOST.test(ssh.host)) || (ssh.publicHost && !SAFE_HOST.test(ssh.publicHost)) ||
        (ssh.user && !SAFE_USER.test(ssh.user)) || !isPort(ssh.port) || !isPort(ssh.publicPort))
        throw new Error(_('La configuración SSH contiene valores no válidos.'));
    const t = c.tunnel;
    const ports = [
        t.localAPIPort, t.remoteAPIPort, t.localOpenWebUIPort, t.remoteOpenWebUIPort,
        t.localComfyUIPort, t.remoteComfyUIPort, t.localGatewayPort, t.remoteGatewayPort,
        t.localDGXDashboardPort, t.remoteDGXDashboardPort,
    ];
    const localPorts = new Set([
        t.localAPIPort, t.localOpenWebUIPort, t.localComfyUIPort, t.localGatewayPort, t.localDGXDashboardPort,
    ]);
    const hosts = [t.remoteAPIHost, t.remoteOpenWebUIHost, t.remoteComfyUIHost, t.remoteGatewayHost,
        t.remoteDGXDashboardHost];
    if (!ports.every(isPort) || localPorts.size !== 5 || !hosts.every(h => SAFE_HOST.test(h ?? '')))
        throw new Error(_('La configuración del túnel contiene puertos no válidos.'));
    if (!SAFE_REMOTE_DIRECTORY.test(c.deployment.remoteDirectory ?? ''))
        throw new Error(_('El directorio remoto de despliegue no es válido.'));
}

export function validateConfig(config) {
    if (!config.connections?.length)
        throw new Error(_('Debe existir al menos un perfil de conexión.'));
    if (!config.connections.some(c => c.id === config.activeConnectionID))
        throw new Error(_('El perfil activo no existe.'));
    const aliases = new Set();
    const ids = new Set();
    for (const connection of config.connections) {
        validateConnection(connection);
        const alias = connection.alias.toLowerCase();
        if (aliases.has(alias) || ids.has(connection.id))
            throw new Error(_('Los alias e identificadores de los perfiles deben ser únicos.'));
        aliases.add(alias);
        ids.add(connection.id);
    }
    return config;
}

export function defaultConfig() {
    const connection = defaultConnection();
    return {version: 2, activeConnectionID: connection.id, connections: [connection]};
}

function sortKeys(value) {
    if (Array.isArray(value))
        return value.map(sortKeys);
    if (value && typeof value === 'object') {
        const sorted = {};
        for (const key of Object.keys(value).sort())
            sorted[key] = sortKeys(value[key]);
        return sorted;
    }
    return value;
}

export function serializeConfig(config) {
    return `${JSON.stringify(sortKeys(config), null, 2)}\n`;
}

export function readTextFile(path) {
    try {
        const [ok, bytes] = GLib.file_get_contents(path);
        return ok ? decoder.decode(bytes) : null;
    } catch {
        return null;
    }
}

export function writePrivateFile(path, text) {
    GLib.mkdir_with_parents(GLib.path_get_dirname(path), 0o700);
    GLib.file_set_contents_full(path, encoder.encode(text), GLib.FileSetContentsFlags.CONSISTENT, 0o600);
}

// Single-host configs from early macOS builds had the server keys at the top level.
function migrateLegacy(object) {
    const connection = defaultConnection();
    connection.alias = _('Equipo actual');
    connection.kind = 'remote';
    connection.scheme = object.scheme ?? 'http';
    connection.apiHost = object.host ?? '127.0.0.1';
    connection.apiPort = object.port ?? 8088;
    connection.dashboardPath = object.dashboardPath ?? '/';
    if (object.openWebUIURL)
        connection.openWebUIURL = object.openWebUIURL;
    connection.apiKeyAccount = object.apiKeyAccount ?? connection.id;
    connection.caCertificatePath = object.caCertificatePath ?? '';
    connection.refreshIntervalSeconds = object.refreshIntervalSeconds ?? 5;
    connection.ssh = {...connection.ssh, ...(object.ssh ?? {})};
    connection.tunnel = defaultTunnel();
    return {version: 2, activeConnectionID: connection.id, connections: [connection]};
}

export function parseConfig(text) {
    const object = JSON.parse(text);
    if (!Array.isArray(object.connections) || object.connections.length === 0)
        return validateConfig(migrateLegacy(object));
    const connections = object.connections.map(normalizeConnection);
    return validateConfig({
        version: object.version ?? 2,
        activeConnectionID: object.activeConnectionID ?? connections[0].id,
        connections,
    });
}

export function loadConfig() {
    ensureSupportLayout();
    const text = readTextFile(CONFIG_PATH);
    if (text === null) {
        const config = defaultConfig();
        saveConfig(config);
        return config;
    }
    return parseConfig(text);
}

export function saveConfig(config) {
    validateConfig(config);
    writePrivateFile(CONFIG_PATH, serializeConfig(config));
}

export function activeConnection(config) {
    const connections = config?.connections ?? [];
    return connections.find(c => c.id === config.activeConnectionID) ?? connections[0] ?? null;
}

// `disabled` is stored only when true, as the macOS tray does.
export function isEnabled(c) {
    return c?.disabled !== true;
}

/** A disabled device stays saved but is never picked; if it was active, the first enabled one takes over. */
export function setConnectionEnabled(config, id, enabled) {
    const connection = config.connections.find(c => c.id === id);
    if (!connection)
        throw new Error(_('El perfil activo no existe.'));
    if (enabled)
        delete connection.disabled;
    else
        connection.disabled = true;
    const next = config.connections.find(isEnabled);
    if (!enabled && config.activeConnectionID === id && next)
        config.activeConnectionID = next.id;
    return config;
}

export function effectiveAPIHost(c) {
    return c.tunnel.enabled ? '127.0.0.1' : c.apiHost;
}

export function effectiveAPIPort(c) {
    return c.tunnel.enabled ? c.tunnel.localAPIPort : c.apiPort;
}

function hostForURL(host) {
    return host.includes(':') && !host.startsWith('[') ? `[${host}]` : host;
}

export function baseURL(c) {
    return `${c.scheme}://${hostForURL(effectiveAPIHost(c))}:${effectiveAPIPort(c)}`;
}

export function dashboardURL(c) {
    const path = c.dashboardPath || '/';
    return baseURL(c) + (path.startsWith('/') ? path : `/${path}`);
}

export function openWebUIURL(c) {
    const custom = (c.openWebUIURL ?? '').trim();
    if (custom)
        return custom;
    return c.tunnel.enabled
        ? `http://127.0.0.1:${c.tunnel.localOpenWebUIPort}/`
        : `http://${hostForURL(c.apiHost)}:3000/`;
}

export function comfyUIURL(c) {
    return c.tunnel.enabled
        ? `http://127.0.0.1:${c.tunnel.localComfyUIPort}/`
        : `http://${hostForURL(c.apiHost)}:8188/`;
}

export function isDeploySource(path) {
    const dir = expandHome(path);
    if (!dir || dir === '/')
        return false;
    return GLib.file_test(GLib.build_filenamev([dir, 'start.sh']), GLib.FileTest.IS_EXECUTABLE);
}

export function defaultSettings() {
    return {terminalCommand: '', showPanelLabel: true, language: 'system', checkUpdates: true};
}

export function loadSettings() {
    const text = readTextFile(SETTINGS_PATH);
    if (!text)
        return defaultSettings();
    try {
        return {...defaultSettings(), ...JSON.parse(text)};
    } catch {
        return defaultSettings();
    }
}

export function saveSettings(settings) {
    writePrivateFile(SETTINGS_PATH, `${JSON.stringify(settings, null, 2)}\n`);
}

const PREFS_REQUEST_PATH = GLib.build_filenamev([RUN_DIR, 'prefs-request']);

/** The menu asks Preferences to open the assistant ('wizard') or the General page ('general'). */
export function requestPrefsPage(page) {
    writePrivateFile(PREFS_REQUEST_PATH, `${page}\n`);
}

export function takePrefsRequest() {
    const value = (readTextFile(PREFS_REQUEST_PATH) ?? '').trim();
    try {
        Gio.File.new_for_path(PREFS_REQUEST_PATH).delete(null);
    } catch {
        // Nothing requested.
    }
    return ['wizard', 'general'].includes(value) ? value : null;
}

export function fileExists(path) {
    return Gio.File.new_for_path(path).query_exists(null);
}
