// Runs the extension's non-UI modules under gjs against a fake MyDGX API.
// Usage: make test   (sets a throwaway HOME so ~/.MyDGX is never touched)
// No top-level await here: it would block the job queue while the GLib main loop below runs.
import GLib from 'gi://GLib';
import Soup from 'gi://Soup?version=3.0';
import System from 'system';

import * as Config from '../mydgx-tray@yadox666.github.io/lib/config.js';
import * as Credentials from '../mydgx-tray@yadox666.github.io/lib/credentials.js';
import * as Api from '../mydgx-tray@yadox666.github.io/lib/api.js';
import * as Model from '../mydgx-tray@yadox666.github.io/lib/model.js';
import * as Proc from '../mydgx-tray@yadox666.github.io/lib/process.js';
import * as Ssh from '../mydgx-tray@yadox666.github.io/lib/ssh.js';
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
                memory_available: 70 * 2 ** 30, gpu_utilization: 12.6},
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
}

function Gio_mode(path) {
    const [ok, stat] = [true, GLib.file_test(path, GLib.FileTest.IS_REGULAR)];
    if (!ok || !stat)
        return null;
    const out = GLib.spawn_command_line_sync(`stat -f %Lp ${path}`);
    let text = new TextDecoder().decode(out[1]).trim();
    if (!text) {
        const linux = GLib.spawn_command_line_sync(`stat -c %a ${path}`);
        text = new TextDecoder().decode(linux[1]).trim();
    }
    return parseInt(text, 8);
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
    check('panel label', model.panelLabel === 'GPU 13% · RAM 42%', model.panelLabel);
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

const loop = new GLib.MainLoop(null, false);
(async () => {
    for (const [name, test] of [['config', testConfig], ['helpers', testHelpers], ['process', testProcess],
        ['credentials', testCredentials], ['client', testClient], ['model', testModel]]) {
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
