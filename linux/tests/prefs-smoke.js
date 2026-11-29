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
    window.destroy();
} catch (error) {
    failures++;
    printerr(`ERROR ${error}\n${error.stack}`);
}
System.exit(failures ? 1 : 0);
