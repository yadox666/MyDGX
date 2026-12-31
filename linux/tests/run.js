// Runs the extension's non-UI modules under gjs against a fake MyDGX API.
// Usage: make test   (sets a throwaway HOME so ~/.MyDGX is never touched)
// No top-level await here: it would block the job queue while the GLib main loop below runs.
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Soup from 'gi://Soup?version=3.0';
import System from 'system';

import * as Config from '../mydgx-tray@yadox666.github.io/lib/config.js';
import * as Credentials from '../mydgx-tray@yadox666.github.io/lib/credentials.js';
import * as Doctor from '../mydgx-tray@yadox666.github.io/lib/doctor.js';
import * as Api from '../mydgx-tray@yadox666.github.io/lib/api.js';
import * as LocalCopies from '../mydgx-tray@yadox666.github.io/lib/localcopies.js';
import * as Model from '../mydgx-tray@yadox666.github.io/lib/model.js';
import * as Proc from '../mydgx-tray@yadox666.github.io/lib/process.js';
import * as Profiles from '../mydgx-tray@yadox666.github.io/lib/profiles.js';
import * as Ssh from '../mydgx-tray@yadox666.github.io/lib/ssh.js';
import * as I18n from '../mydgx-tray@yadox666.github.io/lib/i18n.js';
import * as Jobs from '../mydgx-tray@yadox666.github.io/lib/jobs.js';
import * as Setup from '../mydgx-tray@yadox666.github.io/lib/setup.js';
import * as Updater from '../mydgx-tray@yadox666.github.io/lib/updater.js';
import {fmt, formatGB} from '../mydgx-tray@yadox666.github.io/lib/i18n.js';

if (!GLib.get_home_dir().includes('mydgx-test'))
    throw new Error('Run with HOME pointing to a temporary mydgx-test directory (make test).');

let failures = 0;
let passed = 0;
function check(name, condition, detail = '') {
    if (condition) {
        passed++;
    } else {
        failures++;
        printerr(`FAIL ${name} ${detail}`);
    }
}

// ---- fake MyDGX API ---------------------------------------------------------------------------

const API_KEY = 'test-key-0123456789abcdef0123456789abcdef';
const state = {
    profiles: [
        {id: 'p-chat', name: 'Chat', engine: 'llama.cpp', model_ref: 'org/Chat-GGUF', active: 1,
            memory_plan: {required_mb: 20480}, runtime_plan: {fits: true}},
        {id: 'p-big', name: 'Big', engine: 'llama.cpp', model_ref: 'org/Big', active: 0,
            memory_plan: {required_mb: 900000},
            runtime_plan: {fits: false, required_mb: 900000, capacity_mb: 110000, incremental_mb: 1, reserve_mb: 1,
                available_mb: 100000, alias_conflicts: [], port_conflicts: [], llm_slots: 1, max_llm_slots: 2}},
        {id: 'mydgx-quick', name: 'Quick', engine: 'ollama', model_ref: '', active: 0, read_only: true,
            models: [{name: 'q', engine: 'ollama', model_ref: 'library/qwen3-GGUF'}]},
    ],
    running: ['mydgx-quick'],
    jobPolls: 0,
    stopped: [],
    quickStopped: [],
    seenKeys: new Set(),
};

function respond(msg, status, body) {
    msg.set_status(status, null);
    msg.set_response('application/json', Soup.MemoryUse.COPY, new TextEncoder().encode(JSON.stringify(body)));
}

const server = new Soup.Server({});
server.add_handler(null, (_server, msg, path) => {
    const method = msg.get_method();
    if (path === '/api/health') {
        respond(msg, 200, {status: 'ok'});
        return;
    }
    const key = msg.get_request_headers().get_one('X-MyDGX-Key');
    state.seenKeys.add(key);
    if (key !== API_KEY) {
        respond(msg, 401, {detail: 'Clave API no válida'});
        return;
    }
    if (path === '/api/overview') {
        respond(msg, 200, {
            metrics: {memory_percent: 42.4, memory_used: 50 * 2 ** 30, memory_total: 120 * 2 ** 30,
                memory_available: 70 * 2 ** 30, gpu_utilization: 12.6, cpu_percent: 71.2, disk_percent: null},
            host: {hostname: 'spark-test', device_model: 'DGX Spark'},
            services: {},
            web_apps: [{name: 'demo', alias: 'Demo', port: 7860, state: 'running', reachable: true}],
            dashboard_password_claimed: false,
        });
    } else if (path === '/api/profiles') {
        respond(msg, 200, {
            profiles: state.profiles,
            runtime: {running: state.running.length > 0, profile_ids: state.running, running_models: state.running.length},
        });
    } else if (path === '/api/jobs') {
        respond(msg, 200, []);
    } else if (path === '/api/comfyui/power/video' && method === 'PUT') {
        state.power ??= {};
        state.power.video = JSON.parse(new TextDecoder().decode(msg.get_request_body().flatten().get_data())).enabled;
        msg.pause();
        GLib.timeout_add(GLib.PRIORITY_DEFAULT, 2500, () => {
            respond(msg, 200, {kind: 'video', enabled: state.power.video, released: true});
            msg.unpause();
            return GLib.SOURCE_REMOVE;
        });
    } else if (path === '/api/profiles/p-chat/runtime-plan') {
        respond(msg, 200, {profile_ids: ['p-chat'], unique_models: 1, shared_models: 0, required_mb: 20480,
            incremental_mb: 20480, reserve_mb: 8192, capacity_mb: 110000, available_mb: 90000,
            alias_conflicts: [], port_conflicts: [], llm_slots: 1, max_llm_slots: 2, fits: true});
    } else if (path === '/api/profiles/p-chat/start' && method === 'POST') {
        state.jobPolls = 0;
        respond(msg, 200, {job_id: 'job-1'});
    } else if (path === '/api/jobs/job-1') {
        state.jobPolls++;
        const steps = [
            {status: 'queued', progress: 0, message: 'En cola'},
            {status: 'running', progress: 40, message: 'Descargando modelo'},
            {status: 'running', progress: 90, message: 'Arrancando llama.cpp'},
            {status: 'completed', progress: 100, message: 'Perfil listo'},
        ];
        const step = steps[Math.min(state.jobPolls - 1, steps.length - 1)];
        if (step.status === 'completed' && !state.running.includes('p-chat'))
            state.running.push('p-chat');
        respond(msg, 200, {id: 'job-1', kind: 'profile.prepare-start', target: 'p-chat', ...step});
    } else if (path === '/api/profiles/p-chat/stop' && method === 'POST') {
        state.stopped.push('p-chat');
        state.running = state.running.filter(id => id !== 'p-chat');
        respond(msg, 200, {stopped: true});
    } else if (path === '/api/models/quick/stop' && method === 'POST') {
        state.quickStopped.push(JSON.parse(new TextDecoder().decode(msg.get_request_body().flatten().get_data())));
        respond(msg, 200, {});
    } else if (path === '/slow') {
        msg.pause();
        GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, 3, () => {
            respond(msg, 200, {});
            msg.unpause();
            return GLib.SOURCE_REMOVE;
        });
    } else {
        respond(msg, 404, {detail: 'No encontrado'});
    }
});
server.listen_local(0, Soup.ServerListenOptions.IPV4_ONLY);
const PORT = server.get_uris()[0].get_port();

// ---- tests ------------------------------------------------------------------------------------

function testConfig() {
    const legacy = Config.parseConfig(JSON.stringify({host: '10.0.0.5', port: 8088, ssh: {host: '10.0.0.5', user: 'nvidia'}}));
    check('legacy migrates to one connection', legacy.connections.length === 1 && legacy.connections[0].apiHost === '10.0.0.5');

    const connection = Config.defaultConnection();
    connection.alias = 'Spark Lab';
    connection.ssh = {...connection.ssh, host: '192.168.1.200', user: 'nvidia', publicHost: 'example.duckdns.org', publicPort: 65022};
    connection.detectedDeviceModel = 'DGX Spark';
    const config = {version: 2, activeConnectionID: connection.id, connections: [connection]};
    Config.saveConfig(config);
    const reloaded = Config.loadConfig();
    check('config round-trips', JSON.stringify(reloaded) === JSON.stringify(Config.parseConfig(Config.serializeConfig(config))));
    check('unknown keys are kept', reloaded.connections[0].detectedDeviceModel === 'DGX Spark');
    const mode = GLib.file_test(Config.CONFIG_PATH, GLib.FileTest.EXISTS) &&
        Gio_mode(Config.CONFIG_PATH);
    check('config file is 0600', mode === 0o600, `mode=${mode?.toString(8)}`);

    check('tunnel base URL', Config.baseURL(connection) === 'http://127.0.0.1:18088');
    check('open webui via tunnel', Config.openWebUIURL(connection) === 'http://127.0.0.1:13000/');

    const bad = Config.defaultConnection();
    bad.alias = 'x';
    let threw = false;
    try {
        Config.validateConnection(bad);
    } catch {
        threw = true;
    }
    check('short alias is rejected', threw);

    const dup = Config.defaultConnection();
    dup.tunnel.localGatewayPort = dup.tunnel.localAPIPort;
    threw = false;
    try {
        Config.validateConnection(dup);
    } catch {
        threw = true;
    }
    check('duplicate local ports are rejected', threw);

    const evil = Config.defaultConnection();
    evil.ssh.host = 'host;rm -rf';
    threw = false;
    try {
        Config.validateConnection(evil);
    } catch {
        threw = true;
    }
    check('unsafe SSH host is rejected', threw);

    const rented = Config.defaultConnection();
    rented.alias = 'AxForge';
    const devices = {version: 2, activeConnectionID: rented.id, connections: [connection, rented]};
    Config.setConnectionEnabled(devices, rented.id, false);
    check('disabling keeps the device', devices.connections.length === 2 && !Config.isEnabled(rented));
    check('an enabled device takes over as active', devices.activeConnectionID === connection.id);
    const reread = Config.parseConfig(Config.serializeConfig(devices));
    check('disabled flag survives a save', !Config.isEnabled(reread.connections[1]) && Config.isEnabled(reread.connections[0]));
    Config.setConnectionEnabled(devices, rented.id, true);
    check('re-enabling removes the key', !('disabled' in rented));
}

function testDisabledDevices() {
    const model = new Model.TrayModel({notify() {}, launchURI() {}, clipboard: {set() {}, clearIf() {}}});
    const spark = Config.defaultConnection();
    spark.alias = 'Spark LAN';
    spark.ssh = {...spark.ssh, host: '192.168.1.200', user: 'nvidia'};
    const rented = Config.defaultConnection();
    rented.alias = 'AxForge';
    rented.ssh = {...rented.ssh, host: '203.0.113.7', user: 'dev'};
    rented.tunnel = {...rented.tunnel, localAPIPort: 28088, localOpenWebUIPort: 23000, localGatewayPort: 24000};
    rented.disabled = true;
    model._saveConfig({version: 2, activeConnectionID: spark.id, connections: [spark, rented]});
    model._selectedEndpoints = new Map([[rented.id, {host: '203.0.113.7', port: 22, isPublic: true}]]);
    check('a disabled device does not replace the selected one',
        model.config.activeConnectionID === spark.id && !Config.isEnabled(model.config.connections[1]));

    delete model.config.connections[1].disabled;
    model._saveConfig(model.config);
    check('another online device does not replace the selected one',
        model.config.activeConnectionID === spark.id);
    model.connectionIssue = {kind: 'keyRejected', host: '203.0.113.7'};
    model._selectedEndpoints.set(spark.id, {host: '192.168.1.200', port: 65022, isPublic: false});
    check('the selected device stays selected when both routes exist',
        model.config.activeConnectionID === spark.id && model.connectionIssue?.kind === 'keyRejected');

    // Reboot/shutdown wait must not grey out other devices in "Cambiar equipo".
    model.powerWaitProfileID = rented.id;
    model.operationInProgress = false;
    check('power wait does not block device switch', !model.blocksDeviceSwitch);
    model.powerWaitProfileID = null;
    model.operationInProgress = true;
    check('plain operation still blocks device switch', model.blocksDeviceSwitch);
    model.operationInProgress = false;
    model.config.activeConnectionID = rented.id;
    model._saveConfig(model.config);
    model.powerWaitProfileID = rented.id;
    model.activateConnection(spark.id);
    check('switching during power wait cancels it', model.powerWaitProfileID === null &&
        model.config.activeConnectionID === spark.id, model.statusMessage);

    model.destroy();
}

function Gio_mode(path) {
    if (!GLib.file_test(path, GLib.FileTest.IS_REGULAR))
        return null;
    const info = Gio.File.new_for_path(path).query_info('unix::mode', Gio.FileQueryInfoFlags.NONE, null);
    return info.get_attribute_uint32('unix::mode') & 0o7777;
}

function testHelpers() {
    check('fmt', fmt('%s · %d%% · %s', 'a', 41.6, 'b') === 'a · 42% · b');
    check('formatGB', formatGB(20480) === '20.0 GB');
    check('LAN address', Ssh.isLocalNetworkHost('192.168.1.200'));
    check('public address', !Ssh.isLocalNetworkHost('mydgx.duckdns.org'));
    check('.local is LAN', Ssh.isLocalNetworkHost('spark.local'));
    check('172.32 is not LAN', !Ssh.isLocalNetworkHost('172.32.0.1'));
    const c = Config.defaultConnection();
    c.ssh = {...c.ssh, host: '192.168.1.200', user: 'nvidia', identityFile: '~/.ssh/id_test'};
    const args = Ssh.baseArguments(c, {host: 'example.org', port: 65022, isPublic: true});
    check('ssh args use BatchMode and known_hosts', args.includes('BatchMode=yes') &&
        args.includes(`UserKnownHostsFile=${Config.KNOWN_HOSTS}`) && args.includes('65022'));
    check('ssh target uses endpoint', Ssh.remoteTarget(c, {host: 'example.org'}) === 'nvidia@example.org');
    check('control socket name is safe', /tunnel-[A-Za-z0-9_-]+\.sock$/.test(Ssh.controlSocket({id: 'a/b c'})));

    const big = state.profiles[1];
    check('suffix for oversized profile', Model.profileAvailabilitySuffix(big).includes('>'));
    check('plan failure text', Model.profilePlanFailure(big.runtime_plan).includes('GB'));
    check('LLM limit', Model.exceedsLLMLimit({llm_slots: 3, max_llm_slots: 2}));
    check('quick label', Model.quickModelLabel({model_ref: 'library/qwen3-GGUF'}) === 'qwen3');
}

async function testProcess() {
    const started = GLib.get_monotonic_time();
    const result = await Proc.runCommand(['sleep', '10'], {timeoutSeconds: 1});
    const seconds = (GLib.get_monotonic_time() - started) / 1e6;
    check('hung command is killed by the timeout', result.status !== 0 && seconds < 3, `status=${result.status} t=${seconds}`);
    const echo = await Proc.runCommand(['printf', 'hola'], {captureStdout: true});
    check('stdout capture', echo.status === 0 && echo.stdout === 'hola');
    check('shell quoting', Proc.shellQuote("it's") === "'it'\\''s'");
}

async function testCredentials() {
    const account = 'test-account';
    const where = await Credentials.writeApiKey(account, API_KEY);
    check('key stored', ['keyring', 'file'].includes(where), where);
    check('key read back', await Credentials.readApiKey(account) === API_KEY);
    let threw = false;
    try {
        await Credentials.writeApiKey(account, 'short');
    } catch {
        threw = true;
    }
    check('weak key rejected', threw);
    await Credentials.deleteApiKey(account);
    check('key deleted', await Credentials.readApiKey(account) === '');
}

async function testClient() {
    const c = Config.defaultConnection();
    c.tunnel.enabled = false;
    c.apiPort = PORT;
    const client = new Api.MyDGXClient(c, API_KEY);
    const overview = await client.overview();
    check('overview over HTTP', overview.host.hostname === 'spark-test');
    check('API key header sent', state.seenKeys.has(API_KEY));
    // The switch waits for ComfyUI to unload, longer than the other calls of the same client.
    const impatient = new Api.MyDGXClient(c, API_KEY, {timeoutSeconds: 1});
    await impatient.overview();
    await impatient.setComfyUIPower('video', false);
    check('video main switch turned off by a slow server', JSON.stringify(state.power) === '{"video":false}', JSON.stringify(state.power));
    await impatient.setComfyUIPower('video', true);
    check('video main switch turned on', state.power.video === true);
    let badKind = null;
    try {
        client.setComfyUIPower('audio', false);
    } catch (e) {
        badKind = e;
    }
    check('unknown kind has no main switch', badKind instanceof Api.ApiError && Object.keys(state.power).length === 1);
    let error = null;
    try {
        await new Api.MyDGXClient(c, 'wrong-key-wrong-key-wrong').overview();
    } catch (e) {
        error = e;
    }
    check('HTTP error carries detail', error?.status === 401 && error.message === 'Clave API no válida', error?.message);
    error = null;
    try {
        await client.runtimePlan('../etc');
    } catch (e) {
        error = e;
    }
    check('profile id is validated', error !== null && !error.status);
    check('reachable probe', await Api.httpReachable(`http://127.0.0.1:${PORT}/api/health`));
    check('closed port is unreachable', !(await Api.httpReachable('http://127.0.0.1:9/')));
    error = null;
    const started = GLib.get_monotonic_time();
    try {
        await Api.getJSON(`http://127.0.0.1:${PORT}/slow`, 1);
    } catch (e) {
        error = e;
    }
    check('slow endpoint times out', error !== null && (GLib.get_monotonic_time() - started) / 1e6 < 2.5);
}

async function testModel() {
    const notifications = [];
    const opened = [];
    const model = new Model.TrayModel({
        notify: (title, body) => notifications.push([title, body]),
        launchURI: uri => opened.push(uri),
        clipboard: {set() {}, clearIf() {}},
    });
    const connection = Config.defaultConnection();
    connection.alias = 'Spark Test';
    connection.tunnel.enabled = false;
    connection.apiPort = PORT;
    connection.apiKeyAccount = 'model-test';
    model.config = {version: 2, activeConnectionID: connection.id, connections: [connection]};
    Config.saveConfig(model.config);
    await Credentials.writeApiKey('model-test', API_KEY);

    await model.refresh();
    check('model connects', model.overview?.host?.hostname === 'spark-test', model.lastError ?? '');
    check('status message', model.statusMessage.includes('spark-test'), model.statusMessage);
    check('panel label', model.panelLabel === 'GPU 13% · CPU 71% · RAM 42% · DISK —', model.panelLabel);
    check('panel colour levels', model.panelMetrics.map(({level}) => level).join() === 'normal,high,normal,unknown',
        JSON.stringify(model.panelMetrics));
    check('status level ok', model.statusLevel === 'ok');
    check('quick profile is not a user profile', model.runningUserProfileCount === 0);
    check('device model cached in config', Config.loadConfig().connections[0].detectedDeviceModel === 'DGX Spark');

    await model.activateAndStart(state.profiles[0]);
    check('profile started', model.isProfileRunning(state.profiles[0]), model.lastError ?? '');
    check('pending cleared', model.pendingProfileName === null);
    const titles = notifications.map(([title]) => title);
    check('phase notifications', ['Perfil en cola', 'Descargando modelo', 'Cargando modelo', 'Perfil cargado']
        .every(t => titles.includes(t)), JSON.stringify(titles));

    await model.stopProfile(state.profiles[0]);
    check('profile stopped', state.stopped.includes('p-chat') && !model.isProfileRunning(state.profiles[0]));

    const quick = state.profiles[2].models[0];
    await model.stopQuickModel(quick);
    check('quick stop body', state.quickStopped[0]?.source === 'ollama' &&
        state.quickStopped[0]?.model_id === 'library/qwen3-GGUF', JSON.stringify(state.quickStopped));

    model.openDashboard();
    check('dashboard URL', opened.at(-1) === `http://127.0.0.1:${PORT}/`, opened.at(-1));

    await Credentials.deleteApiKey('model-test');
    model._apiKeys.clear();
    await model.refresh();
    check('missing key -> auth required', model.statusMessage === 'Autenticación requerida' && model.apiReachable,
        model.statusMessage);

    const offline = Config.defaultConnection();
    offline.alias = 'Offline';
    offline.tunnel.enabled = false;
    offline.apiPort = 9;
    model.config = {version: 2, activeConnectionID: offline.id, connections: [offline]};
    model._resetConnectionState();
    await model.refresh();
    check('closed API -> not connected', model.statusMessage === 'No conectado' && !model.canUseAPI, model.statusMessage);
    model.destroy();
}

function testLocalCopies() {
    const home = GLib.get_home_dir();
    const usb = GLib.build_filenamev([home, '..', `usb-${GLib.uuid_string_random()}`]);
    GLib.mkdir_with_parents(usb, 0o755);
    const key = GLib.build_filenamev([usb, 'id']);
    const ca = GLib.build_filenamev([usb, 'ca.pem']);
    GLib.spawn_command_line_sync(`ssh-keygen -q -t ed25519 -N "" -C test -f ${key}`);
    GLib.spawn_command_line_sync(`chmod 644 ${key}`);
    GLib.spawn_command_line_sync(
        `openssl req -x509 -newkey rsa:2048 -nodes -keyout /dev/null -out ${ca} -days 1 -subj /CN=test`);
    const fails = (fn, needle) => {
        try {
            fn();
            return false;
        } catch (error) {
            return error.message.includes(needle);
        }
    };

    const copied = LocalCopies.copyPrivateKey(key, 'P1');
    check('USB key is copied into ~/.MyDGX/keys', copied === GLib.build_filenamev([Config.KEYS_DIR, 'P1']), copied);
    check('copied key is 0600', Gio_mode(copied) === 0o600, Gio_mode(copied)?.toString(8));
    check('public key is copied too', GLib.file_test(`${copied}.pub`, GLib.FileTest.EXISTS));

    const homeKey = GLib.build_filenamev([home, 'own-key']);
    GLib.spawn_command_line_sync(`cp ${key} ${homeKey}`);
    GLib.spawn_command_line_sync(`chmod 600 ${homeKey}`);
    check('private key in home stays in place', LocalCopies.copyPrivateKey('~/own-key', 'P2') === '~/own-key');
    check('public key is rejected as private key', fails(() => LocalCopies.copyPrivateKey(`${key}.pub`, 'P3'), '.pub'));
    check('missing key reports the path', fails(() => LocalCopies.copyPrivateKey('/media/NO NAME/gone', 'P4'), '/media/NO NAME/gone'));

    check('private key is rejected as CA', fails(() => LocalCopies.copyCertificate(key, 'P1'), 'SSH'));
    check('non-certificate is rejected as CA', fails(() => LocalCopies.copyCertificate(`${key}.pub`, 'P1'), 'PEM'));
    const cert = LocalCopies.copyCertificate(ca, 'P1');
    check('CA is copied into ~/.MyDGX/certificates', cert === GLib.build_filenamev([LocalCopies.CERTIFICATES_DIR, 'P1.pem']), cert);

    const tunneled = Config.defaultConnection();
    tunneled.tunnel.enabled = true;
    tunneled.caCertificatePath = key;
    let threw = false;
    try {
        new Api.MyDGXClient(tunneled, null).abort();
    } catch {
        threw = true;
    }
    check('stale CA path does not block plain http', !threw);
    GLib.spawn_command_line_sync(`rm -rf ${usb}`);
}

function testLanguage() {
    const extensionDir = GLib.build_filenamev([GLib.get_current_dir(), 'mydgx-tray@yadox666.github.io']);
    I18n.setLanguage('en', extensionDir);
    check('english catalog', I18n._('Conectar') === 'Connect', I18n._('Conectar'));
    check('active language en', I18n.activeLanguage() === 'en');
    I18n.setLanguage('es');
    check('spanish source text', I18n._('Conectar') === 'Conectar');
    I18n.setLanguage('system');
    check('system language resolves', ['es', 'en'].includes(I18n.activeLanguage()));
    I18n.setLanguage('system', null, 'es');
    check('automatic follows the spark language', I18n.activeLanguage() === 'es' && I18n.sparkLanguage() === 'es');
    I18n.setLanguage('en');
    check('a chosen language wins over the spark', I18n.activeLanguage() === 'en' && I18n.sparkLanguage() === 'es');
    I18n.setLanguage('system', null, null);
    check('without a spark language automatic uses the system', I18n.activeLanguage() === I18n.systemLanguage());
    I18n.setLanguage('es');
}

function testProfilesLogic() {
    const plan = (extra = {}) => ({profile_ids: [], required_mb: 1, incremental_mb: 20000, reserve_mb: 4000,
        available_mb: 10000, capacity_mb: 110000, alias_conflicts: [], port_conflicts: [], llm_slots: 2,
        max_llm_slots: 4, fits: false, ...extra});
    const mixed = {models: [{task: 'chat'}, {task: 'image-generation'}]};
    check('image wins the icon over chat', Profiles.primaryCategory(mixed) === 'image');
    check('listed under every task', Profiles.matchesCategory(mixed, 'chat') && Profiles.matchesCategory(mixed, 'image'));
    const voice = {models: [{task: 'asr'}, {task: 'video-generation', enabled: false}]};
    check('disabled models do not categorise', Profiles.primaryCategory(voice) === 'voice' && !Profiles.matchesCategory(voice, 'video'));
    check('not downloaded still startable', Profiles.availability({downloaded: false}, null).needsDownload === true);
    const full = Profiles.availability({runtime_plan: plan({llm_slots: 5})}, {llm_slots: 4, max_llm_slots: 4});
    check('slot limit reported', full.kind === 'slotsFull' && full.used === 4 && full.limit === 4);
    const room = Profiles.availability({runtime_plan: plan({unload_hint: {kind: 'profile', id: 'x', name: 'X', freed_mb: 30000}})}, null);
    check('stopping a profile makes room in one click', room.kind === 'needsRoom' && room.oneClick);
    const ollama = Profiles.availability({runtime_plan: plan({unload_hint: {kind: 'runtime', id: 'ollama', name: 'Ollama', freed_mb: 1}})}, null);
    check('only profiles and ComfyUI are freed from the window', ollama.kind === 'needsRoom' && !ollama.oneClick);
    check('no hint means blocked', Profiles.availability({runtime_plan: plan()}, null).kind === 'blocked');
    check('port conflict explained', Profiles.blockedReason({runtime_plan: plan({port_conflicts: [18080]})}).includes('18080'));
    check('shortfall explained', Profiles.blockedReason({runtime_plan: plan()}).includes('13.7 GB'));
    check('startable first', Profiles.sortRank({kind: 'ready', needsDownload: false}) < Profiles.sortRank({kind: 'blocked'}));

    const gib = 1073741824;
    const runtimes = Array.from({length: 8}, (_unused, i) => ({kind: 'llama-server', name: `m${i + 1}`, bytes: (i + 1) * gib}));
    runtimes.push({kind: 'comfyui', name: 'ComfyUI', bytes: 5 * gib}, {kind: 'open-webui', name: 'Open WebUI', bytes: gib - 1048576},
        {kind: 'ollama', name: 'Ollama', bytes: 1048576});
    const memory = {total: 100 * gib, runtimes, cache_bytes: 10 * gib, system_bytes: 4 * gib, driver_bytes: gib};
    const segments = Profiles.memorySegments(memory);
    check('small models folded', segments.filter(s => s.kind === 'model').length === Profiles.MAX_MODEL_SEGMENTS);
    check('largest model first', segments[0].label === 'm8');
    check('idle engine counted as service', segments.find(s => s.kind === 'services')?.bytes === gib && !segments.some(s => s.label === 'Ollama'));
    check('slices add up to the total', segments.reduce((sum, s) => sum + s.bytes, 0) === memory.total);
}

function testKinds() {
    const axforge = Config.normalizeConnection({...Config.defaultConnection(), kind: 'axforge'});
    check('axforge kind kept', axforge.kind === 'axforge');
    check('unknown kind becomes lan', Config.normalizeConnection({kind: 'moon'}).kind === 'lan');
    const args = Ssh.baseArguments(axforge, null);
    check('axforge session known_hosts', args.includes(`UserKnownHostsFile=${Config.sessionKnownHosts(axforge.id)}`));
    Config.ensureSupportLayout();
    Config.writePrivateFile(Config.sessionKnownHosts(axforge.id), 'x\n');
    Config.forgetSessionHostKeys(axforge);
    check('session keys forgotten', !Config.fileExists(Config.sessionKnownHosts(axforge.id)));
    check('placeholder is unconfigured', Config.isUnconfigured(Config.defaultConnection()));
    check('axforge never unconfigured', !Config.isUnconfigured(axforge));
    Config.requestPrefsPage('wizard');
    check('prefs request taken once', Config.takePrefsRequest() === 'wizard' && Config.takePrefsRequest() === null);
}

function testSetup() {
    check('guess asus', Setup.guessDevice('gx10-1a2b').brand === 'ASUS');
    check('guess hp word', Setup.guessDevice('HP Z').brand === 'HP' && Setup.guessDevice('chpx').brand === 'NVIDIA');
    check('pretty product', Setup.prettyProduct('NVIDIA_DGX_Spark', 'NVIDIA') === 'DGX Spark');
    check('placeholder product', Setup.prettyProduct('Default string', 'ASUS') === null);
    const facts = Setup.parseFacts('vendor=ASUSTeK COMPUTER INC.\nproduct=Ascent GX10\nos=Ubuntu 24.04\ndgx=DGX OS 7.2\nsudo=0\nmydgx=1\nservice=1\n');
    const device = Setup.factsDevice(facts);
    check('facts device', device.brand === 'ASUS' && device.model === 'Ascent GX10', JSON.stringify(device));
    check('facts flags', !facts.sudoWithoutPassword && facts.mydgxInstalled && facts.mydgxRunning);
    check('system description', Setup.systemDescription(facts) === 'DGX OS 7.2 · Ubuntu 24.04');
    check('access unknown means missing', !facts.dashboardPasswordSet && !facts.apiKeySet);
    const configured = Setup.parseFacts('password=1\napi_key=1\n');
    check('access facts', configured.dashboardPasswordSet && configured.apiKeySet);
    check('spark language unknown means missing', !facts.languageSet && Setup.parseFacts('language=1\n').languageSet);
    const fresh = {dashboardPasswordSet: false, apiKeySet: false};
    const typed = (password, passwordRepeat = password, apiKey = '', apiKeyRepeat = apiKey) => ({password, passwordRepeat, apiKey, apiKeyRepeat});
    check('password required on first install', Setup.dashboardAccessProblem(fresh, typed('')) !== null);
    check('password repeated', Setup.dashboardAccessProblem(fresh, typed('Correct-horse-1', 'Correct-horse-2')) !== null);
    check('password rules', ['short-123', 'has space 12345', 'dollar$aaaaaaaa', 'tick`aaaaaaaaaa', 'ñandú-12345678']
        .every(value => Setup.dashboardAccessProblem(fresh, typed(value)) !== null));
    check('api key optional', Setup.dashboardAccessProblem(fresh, typed('Correct-horse-1')) === null);
    check('api key rules', Setup.dashboardAccessProblem(fresh, typed('Correct-horse-1', 'Correct-horse-1', 'short')) !== null);
    check('api key repeated', Setup.dashboardAccessProblem(fresh, typed('Correct-horse-1', 'Correct-horse-1', 'a'.repeat(40), 'b'.repeat(40))) !== null);
    check('api key accepted', Setup.dashboardAccessProblem(fresh, typed('Correct-horse-1', 'Correct-horse-1', 'aZ0_-'.repeat(8))) === null);
    check('existing access not asked', Setup.dashboardAccessProblem(configured, typed('')) === null);
    const all = Setup.optionalComponents().map(item => item.id);
    let chosen = Setup.toggleComponent(new Set(all), 'openwebui', false);
    check('no open webui drops searxng and docling', !chosen.has('searxng') && !chosen.has('docling') && chosen.has('whisper'));
    chosen = Setup.toggleComponent(chosen, 'docling', true);
    check('docling brings open webui back', chosen.has('docling') && chosen.has('openwebui') && !chosen.has('searxng'));
    const env = Setup.componentEnvironment(Setup.toggleComponent(chosen, 'comfyui', false));
    check('component env', env.MYDGX_INSTALL_COMFYUI === '0' && env.MYDGX_INSTALL_COMFYUI_MODELS === '0' &&
        env.MYDGX_INSTALL_SEARXNG === '0' && env.MYDGX_INSTALL_TTS === '1' && Object.keys(env).length === 8, JSON.stringify(env));
    check('unknown component ignored', Setup.componentEnvironment(['openwebui', 'rm -rf']).MYDGX_INSTALL_OPENWEBUI === '1' &&
        !Object.keys(Setup.componentEnvironment(['rm -rf'])).some(key => key.includes('RM')));
    check('banner hint', Setup.systemHint('SSH-2.0-OpenSSH_9.6p1 Ubuntu-3ubuntu13') === 'Ubuntu 24.04 · DGX OS 7');
    const parsed = Setup.parseAddress('spark.local:65022');
    check('address with port', parsed.host === 'spark.local' && parsed.ports[0] === 65022);
    check('address port field', Setup.parseAddress('10.0.0.5', '2222').ports[0] === 2222);
    let threw = false;
    try {
        Setup.parseAddress('bad host;rm');
    } catch {
        threw = true;
    }
    check('address rejected', threw);
    const existing = Config.defaultConnection();
    existing.alias = 'Spark';
    check('unique alias', Setup.uniqueAlias('Spark', [existing]) === 'Spark 2');
    existing.ssh.host = '192.168.1.10';
    existing.apiHost = '192.168.1.10';
    const verified = Config.defaultConnection();
    verified.alias = 'New';
    verified.ssh = {...verified.ssh, host: '192.168.1.20', port: 22, user: 'nvidia', identityFile: '~/.MyDGX/keys/x'};
    verified.apiHost = '192.168.1.20';
    const merged = Setup.mergeProfile(existing, verified);
    check('merge keeps id and moves IP', merged.id === existing.id && merged.ssh.host === '192.168.1.20' &&
        merged.apiHost === '192.168.1.20' && merged.ssh.user === 'nvidia');
    const usb = GLib.build_filenamev([GLib.get_home_dir(), 'media', 'OEMDATA']);
    GLib.mkdir_with_parents(usb, 0o755);
    Setup.writeOEMDataSeed(usb);
    check('oemdata seed', (Config.readTextFile(`${usb}/user-data`) ?? '').startsWith('#cloud-config') &&
        (Config.readTextFile(`${usb}/meta-data`) ?? '').startsWith('instance-id: mydgx-'));
    threw = false;
    try {
        Setup.writeOEMDataSeed(GLib.get_home_dir());
    } catch {
        threw = true;
    }
    check('oemdata needs the label', threw);
    const key = GLib.build_filenamev([GLib.get_home_dir(), 'id_test.pub']);
    Config.writePrivateFile(key, 'ssh-ed25519 AAAA test\n');
    threw = null;
    try {
        Setup.checkPrivateKeyText(key);
    } catch (error) {
        threw = error;
    }
    check('public key rejected', threw?.message === Setup.Errors.publicKeyChosen().message);
    const authorizeCmd = Setup.authorizePublicKeyCommand('ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIFakeKeyMaterialForTest mydgx-test');
    check('authorize embeds base64 key', authorizeCmd.includes('base64 -d') && authorizeCmd.includes('authorized_keys') &&
        !authorizeCmd.includes('key="$(cat)"'));
    check('authorize rejects multiline key', (() => {
        try {
            Setup.authorizePublicKeyCommand('ssh-ed25519 AAAA\nsmuggled');
            return false;
        } catch {
            return true;
        }
    })());
    check('classify wrong password', Setup.classify('Permission denied, please try again.', true).message ===
        Setup.Errors.wrongPassword().message);
    check('classify password disabled', Setup.classify('Permission denied (publickey).', true).message ===
        Setup.Errors.passwordLoginDisabled().message);
    check('classify authorize timeout', Setup.classify('ssh: connect to host 10.0.0.1 port 65022: Operation timed out', true).message ===
        Setup.Errors.authorizeTimedOut().message);
    check('classify host unreachable', Setup.classify('ssh: connect to host 10.0.0.1 port 22: Connection refused', false).message ===
        Setup.Errors.hostUnreachable().message);
    check('transient timeout', Setup.isTransientSSHFailure(Setup.Errors.authorizeTimedOut(), 'Operation timed out'));
    check('non-transient wrong password', !Setup.isTransientSSHFailure(Setup.Errors.wrongPassword(), 'Permission denied'));
    check('password login disabled wording', Setup.Errors.passwordLoginDisabled().message.includes('solo una clave'));
    const stagedKeep = Config.defaultConnection();
    stagedKeep.id = 'keep-active';
    stagedKeep.alias = 'Actual';
    stagedKeep.ssh.host = '192.168.1.1';
    stagedKeep.apiHost = '192.168.1.1';
    const stagedNew = Config.defaultConnection();
    stagedNew.id = 'new-profile';
    stagedNew.alias = 'Nuevo';
    stagedNew.ssh.host = '192.168.1.2';
    stagedNew.apiHost = '192.168.1.2';
    Config.saveConfig({version: 2, activeConnectionID: stagedKeep.id, connections: [stagedKeep]});
    const staged = Setup.stageSetupProfile(stagedNew, {makeActive: false});
    check('stage keeps active device', staged.activeConnectionID === stagedKeep.id &&
        staged.connections.some(c => c.id === stagedNew.id));
    const activated = Setup.stageSetupProfile(stagedNew, {makeActive: true});
    check('stage can activate', activated.activeConnectionID === stagedNew.id);
    const session = new Setup.SharedSession();
    check('shared session starts closed', session.isOpen === false &&
        session.multiplexOptions().some(v => String(v).includes(session.socketPath)));
    check('authorizeFailed carries detail', Setup.Errors.authorizeFailed('detalle-x').message === 'detalle-x');
    const device2 = {name: 'spark-9f', connectionHost: '192.168.1.77', host: 'spark-9f.local', port: 22};
    const imported = Setup.importedProfile(device2, {activeConnectionID: existing.id, connections: [existing]});
    check('imported profile', imported.ssh.host === '192.168.1.77' && imported.tunnel.enabled &&
        imported.tunnel.localAPIPort === 28088, JSON.stringify(imported.tunnel));
}

function testUpdater() {
    check('compare versions', Updater.compareVersions('0.4.10', '0.4.9') > 0 && Updater.compareVersions('1.0', '1.0.0') === 0);
    const asset = (name, url) => ({name, browser_download_url: url});
    const releases = [
        {tag_name: 'tray-v0.5.0', html_url: 'https://github.com/x/r/0.5.0', draft: false, prerelease: false,
            assets: [asset('MyDGXTray-0.5.0-gnome.zip', 'https://x/0.5.0.zip'), asset('MyDGXTray-0.5.0-gnome.zip.sha256', 'https://x/0.5.0.sha')]},
        {tag_name: 'tray-v0.6.0', html_url: 'https://github.com/x/r/0.6.0', draft: false, prerelease: false,
            assets: [asset('MyDGXTray-0.6.0-macos-universal.zip', 'https://x/mac.zip')]},
        {tag_name: 'tray-v0.7.0', html_url: 'https://github.com/x/r/0.7.0', draft: false, prerelease: true,
            assets: [asset('MyDGXTray-0.7.0-gnome.zip', 'https://x/0.7.zip'), asset('MyDGXTray-0.7.0-gnome.zip.sha256', 'https://x/0.7.sha')]},
        {tag_name: 'tray-v0.8.0', html_url: 'http://github.com/x/r/0.8.0', draft: false, prerelease: false,
            assets: [asset('MyDGXTray-0.8.0-gnome.zip', 'http://x/0.8.zip'), asset('MyDGXTray-0.8.0-gnome.zip.sha256', 'http://x/0.8.sha')]},
    ];
    const newest = Updater.newestRelease(releases);
    check('newest gnome release', newest?.version === '0.5.0', JSON.stringify(newest));
}

async function waitForJob(seconds) {
    for (let i = 0; i < seconds * 5; i++) {
        const job = Jobs.readJob();
        if (job && job.state !== 'running')
            return job;
        await Proc.sleep(200);
    }
    return Jobs.readJob();
}

async function testJobs() {
    const extensionDir = GLib.build_filenamev([GLib.get_current_dir(), 'mydgx-tray@yadox666.github.io']);
    Config.writePrivateFile(Jobs.JOB_PATH, JSON.stringify({kind: 'deploy', state: 'running', pid: 999999999, alias: 'x'}));
    const stale = Jobs.readJob();
    check('dead runner reported as failed', stale.state === 'failed' || !GLib.file_test('/proc/self', GLib.FileTest.EXISTS));

    const fake = GLib.build_filenamev([GLib.get_home_dir(), 'fake-ext']);
    const tree = GLib.build_filenamev([GLib.get_home_dir(), 'fake-tree']);
    GLib.mkdir_with_parents(`${fake}/source`, 0o700);
    GLib.mkdir_with_parents(tree, 0o700);
    Config.writePrivateFile(`${tree}/start.sh`, '#!/bin/bash\n');
    GLib.chmod(`${tree}/start.sh`, 0o755);
    await Proc.execute(['tar', '-czf', `${fake}/source/MyDGX-Dashboard.tar.gz`, '-C', tree, '.']);
    Config.writePrivateFile(`${fake}/source/VERSION`, '9.9.9 (abc)\n');
    const profile = Config.defaultConnection();
    check('bundled version', Jobs.bundledSourceVersion(fake) === '9.9.9 (abc)');
    check('can deploy bundled', Jobs.canDeploy(profile, fake) && !Jobs.canDeploy(profile, tree));
    check('bundled stamp', Jobs.bundledSourceStamp(fake) === '9.9.9 (abc)');
    check('spark update not pending without host', !Jobs.sparkUpdatePending(profile, fake));
    profile.ssh = {...profile.ssh, host: '10.0.0.2', user: 'nvidia'};
    check('spark update pending for bundled', Jobs.sparkUpdatePending(profile, fake));
    const withSource = Config.normalizeConnection({
        ...profile,
        deployment: {...profile.deployment, sourcePath: tree},
    });
    check('spark update not pending with local source', !Jobs.sparkUpdatePending(withSource, fake));
    Config.saveConfig({version: 2, connections: [profile], activeConnectionID: profile.id});
    Jobs.recordBundledDeploy(profile.id, fake);
    const recorded = Config.loadConfig().connections.find(item => item.id === profile.id);
    check('record bundled deploy stamp', recorded?.deployment?.lastDeployedBundleStamp === '9.9.9 (abc)');
    check('spark update cleared after record', !Jobs.sparkUpdatePending(recorded, fake));
    const source = await Jobs.deploymentSource(profile, fake);
    check('bundled source unpacked', source === Config.SOURCE_DIR && Config.isDeploySource(source));
    check('setup phases', Jobs.setupPhases().length === 8);

    const unreachable = Config.defaultConnection();
    unreachable.alias = 'Nowhere';
    unreachable.ssh = {...unreachable.ssh, host: '127.0.0.1', port: 1, user: 'nvidia', identityFile: ''};
    Config.writePrivateFile(Jobs.JOB_PATH, '');
    Jobs.startJob(extensionDir, {kind: 'backup', profile: unreachable, language: 'es'});
    const job = await waitForJob(20);
    check('runner reports failure', job?.state === 'failed' && job.kind === 'backup' && job.alias === 'Nowhere',
        JSON.stringify(job));
    check('runner error message', (job?.error ?? '').includes('SSH'), job?.error);
}

async function testDoctor() {
    const kind = text => Doctor.classifyFailure(text).kind;
    check('doctor host key', kind('@ WARNING: REMOTE HOST IDENTIFICATION HAS CHANGED! @\nHost key verification failed.') === Doctor.Failure.HOST_KEY_CHANGED);
    check('doctor rejected key', kind('nvidia@10.0.0.2: Permission denied (publickey).') === Doctor.Failure.KEY_REJECTED);
    const busy = Doctor.classifyFailure('bind [127.0.0.1]:18088: Address already in use\nCould not request local forwarding.');
    check('doctor busy port', busy.kind === Doctor.Failure.LOCAL_PORT_BUSY && busy.port === 18088, JSON.stringify(busy));
    check('doctor busy listener', Doctor.classifyFailure('cannot listen to port: 13000').port === 13000);
    check('doctor unresolved', kind('ssh: Could not resolve hostname spark.local: Name or service not known') === Doctor.Failure.HOST_NOT_RESOLVED);
    check('doctor refused', kind('ssh: connect to host 10.0.0.9 port 22: Connection refused') === Doctor.Failure.REFUSED);
    check('doctor timeout', kind('ssh: connect to host 10.0.0.9 port 22: Connection timed out') === Doctor.Failure.TIMED_OUT);
    check('doctor unknown', kind('something else') === Doctor.Failure.UNKNOWN);

    const c = Config.defaultConnection();
    c.ssh = {...c.ssh, host: '192.168.1.200', port: 22, user: 'nvidia'};
    c.lastKnownHostname = 'spark-2757';
    const list = Doctor.candidates(c, [{host: '192.168.1.77', port: 22}]);
    const has = (host, port) => list.some(x => x.host === host && x.port === port);
    check('doctor skips saved address', !has('192.168.1.200', 22));
    check('doctor other ports', has('192.168.1.200', 65022) && has('192.168.1.200', 2222));
    check('doctor mdns name', has('spark-2757.local', 22));
    check('doctor avahi last', list.at(-1)?.host === '192.168.1.77');
    check('doctor no duplicates', new Set(list.map(x => `${x.host}|${x.port}`)).size === list.length);
    c.lastKnownHostname = 'bad;name';
    check('doctor unsafe hostname', !Doctor.candidates(c).some(x => x.host.includes(';')));

    const tunnel = Config.defaultTunnel();
    check('doctor moves busy forward', Doctor.replaceLocalPort(tunnel, tunnel.localAPIPort, 18089) && tunnel.localAPIPort === 18089);
    check('doctor ignores unknown port', !Doctor.replaceLocalPort(tunnel, 9, 10));
    check('doctor port key', Doctor.localPortKey(tunnel, 18089) === 'localAPIPort' && Doctor.localPortKey(tunnel, 9) === null);
    const sock = `${Config.RUN_DIR}/tunnel-mydgx-default.sock`;
    check('doctor tunnel socket (mux title)', Doctor.tunnelControlSocket(`ssh: ${sock} [mux]`) === sock);
    check('doctor tunnel socket (argv)',
        Doctor.tunnelControlSocket(`/usr/bin/ssh -p 22 -M -S ${sock} -N -L 18088:127.0.0.1:8088 nvidia@spark`) === sock);
    check('doctor foreign ssh ignored', Doctor.tunnelControlSocket('ssh: /tmp/other.sock [mux]') === null &&
        Doctor.tunnelControlSocket(`bash -c ssh ${sock}`) === null &&
        Doctor.tunnelControlSocket(`ssh: ${Config.RUN_DIR}/tunnel-../x.sock [mux]`) === null);
    const free = Doctor.freeLocalPort(40000, new Set([40001, 40002]));
    check('doctor free port', free > 40002, String(free));
    check('doctor issue waits for user', Doctor.issueNeedsUser({kind: Doctor.Issue.KEY_REJECTED}) &&
        !Doctor.issueNeedsUser({kind: Doctor.Issue.NOT_FOUND}));

    const stranger = Config.defaultConnection();
    stranger.ssh = {...stranger.ssh, host: '127.0.0.1', port: 1, user: 'nvidia'};
    check('doctor needs a trusted key', await Doctor.locate(stranger, {includeAvahi: false}) === null);

    const key = GLib.build_filenamev([GLib.get_home_dir(), 'loose-key']);
    GLib.file_set_contents(key, 'x');
    GLib.chmod(key, 0o644);
    const withKey = Config.defaultConnection();
    withKey.ssh = {...withKey.ssh, identityFile: key};
    let tightened = true;
    try {
        Ssh.validateIdentity(withKey);
    } catch {
        tightened = false;
    }
    const mode = Gio.File.new_for_path(key).query_info('unix::mode', Gio.FileQueryInfoFlags.NONE, null)
        .get_attribute_uint32('unix::mode') & 0o777;
    check('own loose key tightened to 600', tightened && mode === 0o600, mode.toString(8));

    const plain = GLib.build_filenamev([GLib.get_home_dir(), 'plain-key']);
    const locked = GLib.build_filenamev([GLib.get_home_dir(), 'locked-key']);
    GLib.spawn_command_line_sync(`ssh-keygen -q -t ed25519 -N '' -f ${plain}`);
    GLib.spawn_command_line_sync(`ssh-keygen -q -t ed25519 -N secret-phrase -f ${locked}`);
    check('key without passphrase skips the agent', !Ssh.privateKeyIsEncrypted(plain) &&
        Ssh.identityArguments(plain).includes('IdentityAgent=none'));
    check('encrypted key keeps the agent', Ssh.privateKeyIsEncrypted(locked) &&
        !Ssh.identityArguments(locked).includes('IdentityAgent=none'));
    check('unreadable key keeps the agent', Ssh.privateKeyIsEncrypted(`${plain}-missing`));
}

const loop = new GLib.MainLoop(null, false);
(async () => {
    for (const [name, test] of [['config', testConfig], ['disabled devices', testDisabledDevices], ['helpers', testHelpers], ['process', testProcess],
        ['credentials', testCredentials], ['client', testClient], ['localcopies', testLocalCopies],
        ['model', testModel], ['profiles', testProfilesLogic], ['language', testLanguage], ['kinds', testKinds], ['setup', testSetup],
        ['updater', testUpdater], ['jobs', testJobs], ['doctor', testDoctor]]) {
        printerr(`# ${name}`);
        await test();
    }
})().catch(error => {
    failures++;
    printerr(`ERROR ${error}\n${error.stack}`);
}).finally(() => {
    printerr(`${passed} passed, ${failures} failed`);
    loop.quit();
});
loop.run();
server.disconnect();
if (failures)
    System.exit(1);
