// Recovery scenarios against a real DGX, in a throwaway HOME: the Spark moved to an address the
// profile does not know, its host key no longer matches known_hosts, and another program holds a
// local tunnel port. Nothing secret is printed.
//   make live-recovery-test MYDGX_LIVE_HOST=192.168.1.200 MYDGX_LIVE_PORT=65022 MYDGX_LIVE_USER=nvidia \
//     MYDGX_LIVE_IDENTITY=/path/to/key MYDGX_LIVE_KNOWN_HOSTS=~/.MyDGX/known_hosts MYDGX_LIVE_HOSTNAME=spark-2757
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import System from 'system';

import * as Config from '../mydgx-tray@yadox666.github.io/lib/config.js';
import * as Doctor from '../mydgx-tray@yadox666.github.io/lib/doctor.js';
import * as Model from '../mydgx-tray@yadox666.github.io/lib/model.js';
import {execute, sleep} from '../mydgx-tray@yadox666.github.io/lib/process.js';
import {httpReachable} from '../mydgx-tray@yadox666.github.io/lib/api.js';

const env = name => GLib.getenv(name) ?? '';
if (!GLib.get_home_dir().includes('mydgx-test'))
    throw new Error('Run through make live-recovery-test (temporary HOME).');
for (const name of ['MYDGX_LIVE_HOST', 'MYDGX_LIVE_USER', 'MYDGX_LIVE_IDENTITY', 'MYDGX_LIVE_HOSTNAME']) {
    if (!env(name))
        throw new Error(`${name} is required`);
}
if (!GLib.file_test(Config.KNOWN_HOSTS, GLib.FileTest.EXISTS))
    throw new Error('MYDGX_LIVE_KNOWN_HOSTS must trust the DGX: the scenarios start from a known key.');

const HOST = env('MYDGX_LIVE_HOST');
const PORT = Number(env('MYDGX_LIVE_PORT') || 22);
// TEST-NET-1: never assigned, so nothing answers there.
const GONE = env('MYDGX_LIVE_GONE_HOST') || '192.0.2.10';
const knownName = (host, port) => (port === 22 ? host : `[${host}]:${port}`);
const realKnownHosts = Config.readTextFile(Config.KNOWN_HOSTS);

let failures = 0;
const check = (name, ok, detail = '') => {
    printerr(`${ok ? 'ok  ' : 'FAIL'} ${name}${detail ? ` · ${detail}` : ''}`);
    if (!ok)
        failures++;
};

function profile(host, tunnelBase) {
    const connection = Config.defaultConnection();
    connection.alias = 'Recovery test';
    connection.ssh = {host, user: env('MYDGX_LIVE_USER'), port: PORT, publicHost: '', publicPort: 65022,
        identityFile: env('MYDGX_LIVE_IDENTITY')};
    connection.lastKnownHostname = env('MYDGX_LIVE_HOSTNAME');
    Object.assign(connection.tunnel, {
        enabled: true,
        localAPIPort: tunnelBase + 88,
        localOpenWebUIPort: tunnelBase + 30,
        localComfyUIPort: tunnelBase + 81,
        localGatewayPort: tunnelBase + 40,
        localDGXDashboardPort: tunnelBase + 10,
    });
    return connection;
}

function newModel(connection, notifications) {
    const config = {version: 2, activeConnectionID: connection.id, connections: [connection]};
    Config.saveConfig(config);
    const model = new Model.TrayModel({
        notify: title => notifications.push(title),
        launchURI: () => {},
        clipboard: {set() {}, clearIf() {}},
    });
    model.config = config;
    return model;
}

async function waitFor(predicate, seconds) {
    for (let i = 0; i < seconds * 2 && !predicate(); i++)
        await sleep(500);
    return predicate();
}

async function movedSpark() {
    printerr('# the Spark answers at a new address');
    // Trust the DGX's real key under the old, now dead, address only.
    const lines = (realKnownHosts ?? '').split('\n').filter(l => l.startsWith(`${knownName(HOST, PORT)} `));
    Config.writePrivateFile(Config.KNOWN_HOSTS,
        `${lines.map(l => l.replace(knownName(HOST, PORT), knownName(GONE, PORT))).join('\n')}\n`);
    const notifications = [];
    const model = newModel(profile(GONE, 39000), notifications);
    try {
        await model._startTunnel(model.connection);
    } catch (error) {
        printerr(`     ${error.message}`);
    }
    const saved = model.connection.ssh;
    check('found again by host key', saved.host !== GONE, `${saved.host}:${saved.port}`);
    check('tunnel up at the new address', model.managedTunnelRunning);
    check('user told', notifications.some(n => n.includes('otra dirección')), notifications.join(' | '));
    await model.stopManagedTunnel();
    model.destroy();
}

async function changedHostKey() {
    printerr('# known_hosts holds another key for the Spark (reinstalled system)');
    const dir = GLib.build_filenamev([GLib.get_home_dir(), 'fake-key']);
    GLib.mkdir_with_parents(dir, 0o700);
    await execute(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', `${dir}/host`], {timeoutSeconds: 15});
    const fake = Config.readTextFile(`${dir}/host.pub`).trim().split(' ').slice(0, 2).join(' ');
    Config.writePrivateFile(Config.KNOWN_HOSTS, `${knownName(HOST, PORT)} ${fake}\n`);
    const model = newModel(profile(HOST, 39100), []);
    let message = '';
    try {
        await model._startTunnel(model.connection);
    } catch (error) {
        message = error.message;
    }
    const issue = model.connectionIssue;
    check('changed key reported, not trusted', issue?.kind === Doctor.Issue.HOST_KEY_CHANGED && !model.managedTunnelRunning, message);
    check('new fingerprint offered for review', issue?.offered?.startsWith('SHA256:') && issue.trusted.length === 1,
        `${issue?.trusted?.[0]?.slice(0, 16)}… → ${issue?.offered?.slice(0, 16)}…`);
    check('auto reconnect waits for the user', Doctor.issueNeedsUser(issue));
    await model.trustNewHostKey();
    check('reconnects after the user trusts it', await waitFor(() => model.managedTunnelRunning, 30),
        model.lastError ?? model.statusMessage);
    await model.stopManagedTunnel();
    model.destroy();
}

async function busyLocalPort() {
    printerr('# another program holds the local API port');
    Config.writePrivateFile(Config.KNOWN_HOSTS, realKnownHosts ?? '');
    const connection = profile(HOST, 39200);
    const busy = connection.tunnel.localAPIPort;
    const holder = new Gio.SocketListener();
    holder.add_address(Gio.InetSocketAddress.new_from_string('127.0.0.1', busy), Gio.SocketType.STREAM,
        Gio.SocketProtocol.TCP, null);
    const notifications = [];
    const model = newModel(connection, notifications);
    try {
        await model._startTunnel(model.connection);
    } catch (error) {
        printerr(`     ${error.message}`);
    }
    const moved = model.connection.tunnel.localAPIPort;
    check('API forward moved off the busy port', moved !== busy, `${busy} → ${moved}`);
    check('API answers on the new port', await httpReachable(`http://127.0.0.1:${moved}/api/health`));
    check('user told', notifications.includes('Puerto local cambiado'), notifications.join(' | '));
    holder.close();
    await model.stopManagedTunnel();
    model.destroy();
}

const loop = new GLib.MainLoop(null, false);
(async () => {
    await movedSpark();
    await changedHostKey();
    await busyLocalPort();
})().catch(error => {
    failures++;
    printerr(`ERROR ${error}\n${error.stack}`);
}).finally(() => loop.quit());
loop.run();
System.exit(failures ? 1 : 0);
