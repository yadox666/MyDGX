// End-to-end check against a real DGX: SSH endpoint selection, tunnel, API key import over
// SSH, API refresh and tunnel shutdown. Nothing secret is printed.
//   make live-test MYDGX_LIVE_HOST=192.168.1.200 MYDGX_LIVE_USER=nvidia MYDGX_LIVE_IDENTITY=/path/to/key
import GLib from 'gi://GLib';
import System from 'system';

import * as Config from '../mydgx-tray@yadox666.github.io/lib/config.js';
import * as Model from '../mydgx-tray@yadox666.github.io/lib/model.js';
import * as Ssh from '../mydgx-tray@yadox666.github.io/lib/ssh.js';

const env = name => GLib.getenv(name) ?? '';
if (!GLib.get_home_dir().includes('mydgx-test'))
    throw new Error('Run through make live-test (temporary HOME).');
for (const name of ['MYDGX_LIVE_HOST', 'MYDGX_LIVE_USER', 'MYDGX_LIVE_IDENTITY']) {
    if (!env(name))
        throw new Error(`${name} is required`);
}

const connection = Config.defaultConnection();
connection.alias = 'Live test';
connection.ssh = {
    host: env('MYDGX_LIVE_HOST'),
    user: env('MYDGX_LIVE_USER'),
    port: Number(env('MYDGX_LIVE_PORT') || 22),
    publicHost: env('MYDGX_LIVE_PUBLIC_HOST'),
    publicPort: Number(env('MYDGX_LIVE_PUBLIC_PORT') || 65022),
    identityFile: env('MYDGX_LIVE_IDENTITY'),
};
// Away from the ports a desktop tray may already be forwarding.
Object.assign(connection.tunnel, {
    enabled: true,
    localAPIPort: 38088,
    localOpenWebUIPort: 33000,
    localComfyUIPort: 38188,
    localGatewayPort: 34000,
    localDGXDashboardPort: 31000,
});
const config = {version: 2, activeConnectionID: connection.id, connections: [connection]};
Config.saveConfig(config);

const notifications = [];
const model = new Model.TrayModel({
    notify: title => notifications.push(title),
    launchURI: () => {},
    clipboard: {set() {}, clearIf() {}},
});
model.config = config;

let failures = 0;
const check = (name, ok, detail = '') => {
    printerr(`${ok ? 'ok  ' : 'FAIL'} ${name}${detail ? ` · ${detail}` : ''}`);
    if (!ok)
        failures++;
};

const loop = new GLib.MainLoop(null, false);
(async () => {
    const endpoint = await Ssh.selectEndpoint(connection);
    check('SSH endpoint', endpoint !== null, endpoint ? `${endpoint.isPublic ? 'public' : 'LAN'} :${endpoint.port}` : '');

    await model._connectOnLaunch();
    check('tunnel started', model.managedTunnelRunning, model.lastError ?? model.statusMessage);
    if (!model.managedTunnelRunning) {
        const log = Config.readTextFile(GLib.build_filenamev([Config.LOGS_DIR, `tunnel-${connection.id}.log`]));
        printerr(`     tunnel log: ${(log ?? '(empty)').trim().split('\n').slice(-5).join(' / ')}`);
    }
    check('control socket exists', GLib.file_test(Ssh.controlSocket(connection), GLib.FileTest.EXISTS));

    // First refresh has no key: the model imports it over SSH, then connects.
    for (let attempt = 0; attempt < 3 && !model.overview; attempt++)
        await model.refresh();
    check('API connected', model.overview !== null, model.statusMessage);
    check('status message', model.statusMessage.startsWith('Conectado a'), model.statusMessage);
    check('panel label', /^GPU .* · CPU .* · RAM \d+% · DISK /.test(model.panelLabel) || model.panelLabel.startsWith('Benchmarks'),
        model.panelLabel);
    check('profiles listed', model.profiles.length > 0, `${model.profiles.length} profiles, ` +
        `${model.runningProfiles.length} running`);
    printerr(`     coding agents: ${model.codingAgentBlockReason ?? 'ready'}`);
    printerr(`     web apps: ${model.webApps.map(a => `${a.alias}:${a.state}`).join(', ') || 'none'}`);

    const saturated = await model._remoteMemoryIsSaturated();
    check('memory pressure probe ran', typeof saturated === 'boolean', `saturated=${saturated}`);
    check('ssh reachable probe', !(await model._sshIsUnavailable()));

    await model.stopManagedTunnel();
    check('tunnel stopped', !model.managedTunnelRunning &&
        !GLib.file_test(Ssh.controlSocket(connection), GLib.FileTest.EXISTS), model.statusMessage);
    printerr(`     notifications: ${notifications.join(' | ')}`);
})().catch(error => {
    failures++;
    printerr(`ERROR ${error}\n${error.stack}`);
}).finally(() => {
    model.destroy();
    loop.quit();
});
loop.run();
System.exit(failures ? 1 : 0);
