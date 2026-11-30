// Builds the preferences window outside GNOME Shell (prefs.js is copied by `make prefs-test`
// with the shell's prefs module replaced by a stub). Dialogs are built but never shown.
import Adw from 'gi://Adw';
import GLib from 'gi://GLib';
import System from 'system';

const copy = GLib.getenv('MYDGX_PREFS_COPY');
const {default: Preferences} = await import(`file://${copy}/prefs.js`);
const Config = await import(`file://${copy}/lib/config.js`);

Adw.init();
const presented = [];
Adw.Dialog.prototype.present = function () {
    presented.push(this);
};

let failures = 0;
const check = (name, ok, detail = '') => {
    printerr(`${ok ? 'ok  ' : 'FAIL'} ${name}${detail ? ` · ${detail}` : ''}`);
    if (!ok)
        failures++;
};

const connection = Config.defaultConnection();
connection.alias = 'Spark Prefs';
connection.ssh = {...connection.ssh, host: '192.168.1.50', user: 'nvidia'};
const second = Config.defaultConnection();
second.alias = 'Spark Remote';
Config.saveConfig({version: 2, activeConnectionID: connection.id, connections: [connection, second]});

try {
    const prefs = new Preferences({'version-name': 'test'});
    const window = new Adw.PreferencesWindow();
    prefs.fillPreferencesWindow(window);
    check('window built', prefs._deviceRows.length === 2, `${prefs._deviceRows.length} rows`);
    prefs._editConnection(null);
    check('add dialog built', presented.length === 1 && presented[0] instanceof Adw.Dialog);
    prefs._editConnection(prefs._config.connections[0]);
    check('edit dialog built', presented.length === 2);
    prefs._confirmDelete(prefs._config.connections[1]);
    check('delete confirmation built', presented.length === 3 && presented[2] instanceof Adw.AlertDialog);
    check('general page has language and updates', prefs._generalPage instanceof Adw.PreferencesPage);

    const {NetworkImportDialog, SetupWizard} = await import(`file://${copy}/wizard.js`);
    const wizard = new SetupWizard({
        parent: window, extensionDir: copy, config: () => prefs._config, language: () => 'system', toast: () => {},
    });
    wizard.present();
    check('wizard opens on find', wizard._stack.visible_child_name === 'find');
    wizard._upsert({id: '192.168.1.60:22', name: 'spark-1a2b', host: '192.168.1.60', port: 22, systemHint: null,
        guess: {brand: 'NVIDIA', model: 'DGX Spark', variant: 'nvidia'}});
    wizard._continueToConnect();
    check('wizard connect step', wizard._stack.visible_child_name === 'connect' && wizard._alias.text === 'NVIDIA DGX Spark');
    wizard._facts = {vendor: 'ASUSTeK COMPUTER INC.', product: 'Ascent GX10', operatingSystem: 'Ubuntu 24.04.3 LTS',
        dgxRelease: 'DGX OS 7.2.3', hostname: 'gx10', architecture: 'aarch64', gpu: 'NVIDIA GB10',
        sudoWithoutPassword: false, mydgxInstalled: false, mydgxRunning: false};
    wizard._prepareInstall();
    wizard._show('install');
    check('wizard asks for sudo', wizard._sudo.visible && wizard._summaryRow.title.includes('ASUS'));
    const profile = wizard._finalProfile();
    check('wizard profile', profile.detectedDeviceModel === 'ASUS Ascent GX10' && profile.tunnel.enabled &&
        profile.ssh.identityFile.endsWith(profile.id));
    wizard._monitorJob({kind: 'setup', state: 'running', progress: 0.4, phaseIndex: 3, phase: 'llama', alias: 'x',
        profileID: profile.id, startedAt: Math.floor(Date.now() / 1000)});
    check('wizard shows progress', wizard._progressGroup.visible && wizard._bar.fraction > 0.39);
    wizard._renderJob({kind: 'setup', state: 'done', progress: 1, phaseIndex: 7, alias: 'Spark Prefs', profileID: connection.id});
    check('wizard done step', wizard._stack.visible_child_name === 'done');
    new NetworkImportDialog({parent: window, config: () => prefs._config, onImport: () => {}, toast: () => {}});
    check('network import dialog built', true);
    window.destroy();
} catch (error) {
    failures++;
    printerr(`ERROR ${error}\n${error.stack}`);
}
System.exit(failures ? 1 : 0);
