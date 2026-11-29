import Adw from 'gi://Adw';
import GLib from 'gi://GLib';
import Gio from 'gi://Gio';
import Gtk from 'gi://Gtk?version=4.0';

import {ExtensionPreferences} from 'resource:///org/gnome/Shell/Extensions/js/extensions/prefs.js';

import * as Config from './lib/config.js';
import {deleteApiKey, hasApiKey, writeApiKey} from './lib/credentials.js';
import {_, fmt, setGettext} from './lib/i18n.js';
import * as Ssh from './lib/ssh.js';

Gio._promisify(Gtk.FileDialog.prototype, 'open', 'open_finish');
Gio._promisify(Gtk.FileDialog.prototype, 'select_folder', 'select_folder_finish');

function clone(value) {
    return JSON.parse(JSON.stringify(value));
}

function entryRow(title, text = '') {
    const row = new Adw.EntryRow({title});
    row.text = text ?? '';
    return row;
}

function spinRow(title, value, min, max) {
    const row = Adw.SpinRow.new_with_range(min, max, 1);
    row.title = title;
    row.value = value;
    return row;
}

function bumpCredentialsRevision() {
    const settings = Config.loadSettings();
    settings.credentialsRevision = Date.now();
    Config.saveSettings(settings);
}

function describe(connection) {
    const ssh = connection.ssh;
    if (!ssh.host)
        return _('Sin SSH configurado');
    const lan = `${ssh.user}@${ssh.host}:${ssh.port}`;
    const pub = ssh.publicHost ? ` · ${_('Internet')}: ${ssh.publicHost}:${ssh.publicPort}` : '';
    return `${lan}${pub}`;
}

export default class MyDGXPreferences extends ExtensionPreferences {
    fillPreferencesWindow(window) {
        setGettext(text => this.gettext(text));
        window.set_default_size(760, 820);
        window.search_enabled = false;
        this._window = window;
        try {
            this._config = Config.loadConfig();
        } catch (error) {
            this._config = null;
            this._loadError = error.message;
        }
        this._settings = Config.loadSettings();
        window.add(this._buildDevicesPage());
        window.add(this._buildGeneralPage());
    }

    _toast(message) {
        this._window.add_toast(new Adw.Toast({title: message, timeout: 5}));
    }

    _save(config) {
        Config.saveConfig(config);
        this._config = config;
        this._refreshDevices();
    }

    // ---- devices ------------------------------------------------------------------------------

    _buildDevicesPage() {
        const page = new Adw.PreferencesPage({title: _('Equipos'), icon_name: 'network-server-symbolic'});
        this._devicesGroup = new Adw.PreferencesGroup({
            title: _('Equipos'),
            description: _('Mismo formato que MyDGXTray en macOS (~/.MyDGX/config). Puedes copiar ese archivo y la clave SSH desde el Mac.'),
        });
        const add = new Gtk.Button({
            icon_name: 'list-add-symbolic',
            valign: Gtk.Align.CENTER,
            tooltip_text: _('Añadir equipo'),
            css_classes: ['flat'],
        });
        add.connect('clicked', () => this._editConnection(null));
        this._devicesGroup.header_suffix = add;
        page.add(this._devicesGroup);
        this._deviceRows = [];
        this._refreshDevices();
        return page;
    }

    _refreshDevices() {
        for (const row of this._deviceRows)
            this._devicesGroup.remove(row);
        this._deviceRows = [];
        if (!this._config) {
            const row = new Adw.ActionRow({
                title: _('No se pudo leer ~/.MyDGX/config'),
                subtitle: GLib.markup_escape_text(this._loadError ?? '', -1),
            });
            this._devicesGroup.add(row);
            this._deviceRows.push(row);
            return;
        }
        let group = null;
        for (const connection of this._config.connections) {
            const row = new Adw.ActionRow({
                title: GLib.markup_escape_text(connection.alias, -1),
                subtitle: GLib.markup_escape_text(describe(connection), -1),
            });
            const radio = new Gtk.CheckButton({
                active: connection.id === this._config.activeConnectionID,
                valign: Gtk.Align.CENTER,
                tooltip_text: _('Equipo activo'),
            });
            if (group)
                radio.group = group;
            else
                group = radio;
            radio.connect('toggled', () => {
                if (!radio.active || connection.id === this._config.activeConnectionID)
                    return;
                const config = clone(this._config);
                config.activeConnectionID = connection.id;
                try {
                    this._save(config);
                } catch (error) {
                    this._toast(error.message);
                }
            });
            row.add_prefix(radio);
            row.activatable_widget = radio;

            const edit = new Gtk.Button({
                icon_name: 'document-edit-symbolic',
                valign: Gtk.Align.CENTER,
                tooltip_text: _('Editar'),
                css_classes: ['flat'],
            });
            edit.connect('clicked', () => this._editConnection(connection));
            row.add_suffix(edit);

            const remove = new Gtk.Button({
                icon_name: 'user-trash-symbolic',
                valign: Gtk.Align.CENTER,
                tooltip_text: _('Eliminar'),
                css_classes: ['flat'],
                sensitive: this._config.connections.length > 1,
            });
            remove.connect('clicked', () => this._confirmDelete(connection));
            row.add_suffix(remove);

            this._devicesGroup.add(row);
            this._deviceRows.push(row);
        }
    }

    _confirmDelete(connection) {
        const dialog = new Adw.AlertDialog({
            heading: fmt(_('¿Eliminar %s?'), connection.alias),
            body: _('Se quitará de la lista de equipos. La clave API guardada y la clave SSH no se borran.'),
        });
        dialog.add_response('cancel', _('Cancelar'));
        dialog.add_response('delete', _('Eliminar'));
        dialog.set_response_appearance('delete', Adw.ResponseAppearance.DESTRUCTIVE);
        dialog.connect('response', (_dialog, response) => {
            if (response !== 'delete')
                return;
            const config = clone(this._config);
            config.connections = config.connections.filter(c => c.id !== connection.id);
            if (config.activeConnectionID === connection.id)
                config.activeConnectionID = config.connections[0].id;
            try {
                this._save(config);
            } catch (error) {
                this._toast(error.message);
            }
        });
        dialog.present(this._window);
    }

    async _pickFile(row, folder) {
        const dialog = new Gtk.FileDialog({modal: true});
        const current = Config.expandHome(row.text);
        if (current)
            dialog.initial_folder = Gio.File.new_for_path(folder ? current : GLib.path_get_dirname(current));
        try {
            const file = folder
                ? await dialog.select_folder(this._window, null)
                : await dialog.open(this._window, null);
            if (file) {
                const path = file.get_path();
                const home = GLib.get_home_dir();
                row.text = path.startsWith(`${home}/`) ? `~/${path.slice(home.length + 1)}` : path;
            }
        } catch {
            // Cancelled.
        }
    }

    _browseButton(row, folder) {
        const button = new Gtk.Button({
            icon_name: folder ? 'folder-open-symbolic' : 'document-open-symbolic',
            valign: Gtk.Align.CENTER,
            css_classes: ['flat'],
            tooltip_text: _('Elegir…'),
        });
        button.connect('clicked', () => this._pickFile(row, folder));
        row.add_suffix(button);
    }

    _editConnection(existing) {
        const isNew = existing === null;
        const original = isNew ? Config.defaultConnection() : clone(existing);
        if (isNew) {
            const used = new Set(this._config?.connections.map(c => c.alias.toLowerCase()) ?? []);
            let index = 1;
            while (used.has(original.alias.toLowerCase()))
                original.alias = `${_('Mi DGX')} ${++index}`;
            original.ssh.identityFile = '~/.ssh/id_ed25519';
        }

        const dialog = new Adw.Dialog({
            title: isNew ? _('Añadir equipo') : fmt(_('Editar %s'), original.alias),
            content_width: 640,
            content_height: 780,
        });
        const toolbar = new Adw.ToolbarView();
        const header = new Adw.HeaderBar({show_end_title_buttons: false, show_start_title_buttons: false});
        const cancel = new Gtk.Button({label: _('Cancelar')});
        const save = new Gtk.Button({label: _('Guardar'), css_classes: ['suggested-action']});
        header.pack_start(cancel);
        header.pack_end(save);
        toolbar.add_top_bar(header);
        const page = new Adw.PreferencesPage();
        toolbar.content = page;
        dialog.child = toolbar;

        const general = new Adw.PreferencesGroup({title: _('General')});
        const alias = entryRow(_('Alias'), original.alias);
        const refresh = spinRow(_('Intervalo de actualización (s)'), original.refreshIntervalSeconds, 1, 3600);
        general.add(alias);
        general.add(refresh);
        page.add(general);

        const ssh = new Adw.PreferencesGroup({
            title: 'SSH',
            description: _('Primero se prueba el host de la red local y, si no responde, el de internet.'),
        });
        const host = entryRow(_('Host en la red local'), original.ssh.host);
        const port = spinRow(_('Puerto SSH en la red local'), original.ssh.port, 1, 65535);
        const user = entryRow(_('Usuario'), original.ssh.user);
        const publicHost = entryRow(_('Host público (opcional)'), original.ssh.publicHost);
        const publicPort = spinRow(_('Puerto SSH público'), original.ssh.publicPort, 1, 65535);
        const identity = entryRow(_('Clave privada SSH'), original.ssh.identityFile);
        this._browseButton(identity, false);
        for (const row of [host, port, user, publicHost, publicPort, identity])
            ssh.add(row);
        page.add(ssh);

        const tunnelGroup = new Adw.PreferencesGroup({
            title: _('Túnel SSH'),
            description: _('Redirige a este equipo la API, Open WebUI, ComfyUI, el gateway y el DGX Dashboard.'),
        });
        const tunnelEnabled = new Adw.SwitchRow({title: _('Usar túnel SSH'), active: original.tunnel.enabled});
        const t = original.tunnel;
        const localAPI = spinRow(_('Puerto local de la API'), t.localAPIPort, 1, 65535);
        const localWebUI = spinRow(_('Puerto local de Open WebUI'), t.localOpenWebUIPort, 1, 65535);
        const localComfy = spinRow(_('Puerto local de ComfyUI'), t.localComfyUIPort, 1, 65535);
        const localGateway = spinRow(_('Puerto local del gateway'), t.localGatewayPort, 1, 65535);
        const localDGX = spinRow(_('Puerto local del DGX Dashboard'), t.localDGXDashboardPort, 1, 65535);
        for (const row of [tunnelEnabled, localAPI, localWebUI, localComfy, localGateway, localDGX])
            tunnelGroup.add(row);
        page.add(tunnelGroup);

        const direct = new Adw.PreferencesGroup({
            title: _('Acceso directo sin túnel'),
            description: _('Solo se usa con el túnel desactivado.'),
        });
        const scheme = new Adw.ComboRow({title: _('Protocolo'), model: Gtk.StringList.new(['http', 'https'])});
        scheme.selected = original.scheme === 'https' ? 1 : 0;
        const apiHost = entryRow(_('Host de la API'), original.apiHost);
        const apiPort = spinRow(_('Puerto de la API'), original.apiPort, 1, 65535);
        const webUI = entryRow(_('URL de Open WebUI (opcional)'), original.openWebUIURL ?? '');
        const ca = entryRow(_('Certificado CA (opcional)'), original.caCertificatePath);
        this._browseButton(ca, false);
        for (const row of [scheme, apiHost, apiPort, webUI, ca])
            direct.add(row);
        page.add(direct);

        const keyGroup = new Adw.PreferencesGroup({
            title: _('Clave API de MyDGX'),
            description: _('Se guarda en el llavero de GNOME. Si falta, la extensión la importa por SSH desde el .env del DGX.'),
        });
        const keyStatus = new Adw.ActionRow({title: _('Estado'), subtitle: _('Comprobando…')});
        const keyEntry = new Adw.PasswordEntryRow({title: _('Nueva clave (vacío = sin cambios)')});
        const importButton = new Gtk.Button({label: _('Importar por SSH'), valign: Gtk.Align.CENTER});
        const deleteButton = new Gtk.Button({
            label: _('Borrar'),
            valign: Gtk.Align.CENTER,
            css_classes: ['destructive-action'],
        });
        keyStatus.add_suffix(importButton);
        keyStatus.add_suffix(deleteButton);
        keyGroup.add(keyStatus);
        keyGroup.add(keyEntry);
        page.add(keyGroup);

        const project = new Adw.PreferencesGroup({
            title: _('Proyecto'),
            description: _('Proyecto local: clon de MyDGX con start.sh, necesario para Claude Code y OpenCode.'),
        });
        const source = entryRow(_('Proyecto local'), original.deployment.sourcePath);
        this._browseButton(source, true);
        const remoteDir = entryRow(_('Directorio remoto'), original.deployment.remoteDirectory);
        project.add(source);
        project.add(remoteDir);
        page.add(project);

        const collect = () => {
            const c = clone(original);
            c.alias = alias.text.trim();
            c.refreshIntervalSeconds = Math.round(refresh.value);
            c.ssh = {
                ...c.ssh,
                host: host.text.trim(),
                port: Math.round(port.value),
                user: user.text.trim(),
                publicHost: publicHost.text.trim(),
                publicPort: Math.round(publicPort.value),
                identityFile: identity.text.trim(),
            };
            c.tunnel = {
                ...c.tunnel,
                enabled: tunnelEnabled.active,
                localAPIPort: Math.round(localAPI.value),
                localOpenWebUIPort: Math.round(localWebUI.value),
                localComfyUIPort: Math.round(localComfy.value),
                localGatewayPort: Math.round(localGateway.value),
                localDGXDashboardPort: Math.round(localDGX.value),
            };
            c.scheme = scheme.selected === 1 ? 'https' : 'http';
            c.apiHost = apiHost.text.trim() || '127.0.0.1';
            c.apiPort = Math.round(apiPort.value);
            const url = webUI.text.trim();
            if (url)
                c.openWebUIURL = url;
            else
                delete c.openWebUIURL;
            c.caCertificatePath = ca.text.trim();
            c.deployment = {...c.deployment, sourcePath: source.text.trim(), remoteDirectory: remoteDir.text.trim()};
            if (c.kind === 'local' && c.tunnel.enabled)
                c.kind = Ssh.isLocalNetworkHost(c.ssh.host || '127.0.0.1') ? 'lan' : 'remote';
            return c;
        };

        const updateKeyStatus = async () => {
            const stored = await hasApiKey(original.apiKeyAccount);
            keyStatus.subtitle = stored ? _('Guardada') : _('No configurada');
            deleteButton.sensitive = stored;
        };
        updateKeyStatus().catch(() => {});

        importButton.connect('clicked', async () => {
            importButton.sensitive = false;
            keyStatus.subtitle = _('Importando por SSH…');
            try {
                const c = collect();
                Config.validateConnection(c);
                if (!Ssh.hasSSH(c))
                    throw new Error(_('Completa host, usuario y puerto SSH del perfil.'));
                Ssh.validateIdentity(c);
                const endpoint = await Ssh.selectEndpoint(c);
                if (!endpoint)
                    throw new Error(_('El equipo no responde por SSH.'));
                const key = await Ssh.fetchDashboardAPIKey(c, endpoint);
                if (!key)
                    throw new Error(_('No se encontró MYDGX_API_KEY en el .env del DGX.'));
                await writeApiKey(c.apiKeyAccount, key, `MyDGX API key · ${c.alias}`);
                bumpCredentialsRevision();
                this._toast(_('Clave API importada y guardada.'));
            } catch (error) {
                this._toast(error.message);
            }
            importButton.sensitive = true;
            await updateKeyStatus();
        });

        deleteButton.connect('clicked', async () => {
            try {
                await deleteApiKey(original.apiKeyAccount);
                bumpCredentialsRevision();
                this._toast(_('Clave API borrada.'));
            } catch (error) {
                this._toast(error.message);
            }
            await updateKeyStatus();
        });

        cancel.connect('clicked', () => dialog.close());
        save.connect('clicked', async () => {
            try {
                const c = collect();
                Config.validateConnection(c);
                const config = this._config ? clone(this._config) : Config.defaultConfig();
                if (isNew) {
                    if (!this._config)
                        config.connections = [];
                    config.connections.push(c);
                    if (config.connections.length === 1)
                        config.activeConnectionID = c.id;
                } else {
                    config.connections = config.connections.map(item => (item.id === c.id ? c : item));
                }
                Config.validateConfig(config);
                const newKey = keyEntry.text.trim();
                if (newKey) {
                    await writeApiKey(c.apiKeyAccount, newKey, `MyDGX API key · ${c.alias}`);
                    bumpCredentialsRevision();
                }
                this._save(config);
                dialog.close();
                this._toast(fmt(_('%s guardado.'), c.alias));
            } catch (error) {
                this._toast(error.message);
            }
        });

        dialog.present(this._window);
    }

    // ---- general ------------------------------------------------------------------------------

    _buildGeneralPage() {
        const page = new Adw.PreferencesPage({title: _('General'), icon_name: 'preferences-system-symbolic'});

        const appearance = new Adw.PreferencesGroup({title: _('Barra superior')});
        const label = new Adw.SwitchRow({
            title: _('Mostrar GPU y RAM junto al icono'),
            active: this._settings.showPanelLabel !== false,
        });
        label.connect('notify::active', () => {
            this._settings = {...Config.loadSettings(), showPanelLabel: label.active};
            Config.saveSettings(this._settings);
        });
        appearance.add(label);
        page.add(appearance);

        const terminal = new Adw.PreferencesGroup({
            title: _('Terminal'),
            description: _('Para la terminal SSH y los agentes de código. Vacío: se detecta GNOME Console, GNOME Terminal, Ptyxis o x-terminal-emulator. El script a ejecutar se añade al final del comando.'),
        });
        const command = new Adw.EntryRow({title: _('Comando del terminal (p. ej. gnome-terminal --)'), show_apply_button: true});
        command.text = this._settings.terminalCommand ?? '';
        command.connect('apply', () => {
            const value = command.text.trim();
            if (value) {
                try {
                    GLib.shell_parse_argv(value);
                } catch (error) {
                    this._toast(error.message);
                    return;
                }
            }
            this._settings = {...Config.loadSettings(), terminalCommand: value};
            Config.saveSettings(this._settings);
            this._toast(_('Terminal guardado.'));
        });
        terminal.add(command);
        page.add(terminal);

        const files = new Adw.PreferencesGroup({
            title: _('Archivos'),
            description: _('Configuración: ~/.MyDGX/config · Hosts SSH conocidos: ~/.MyDGX/known_hosts · Logs del túnel: ~/.MyDGX/logs'),
        });
        const open = new Adw.ActionRow({title: _('Abrir la carpeta ~/.MyDGX'), activatable: true});
        open.add_suffix(new Gtk.Image({icon_name: 'folder-open-symbolic'}));
        open.connect('activated', () => {
            Config.ensureSupportLayout();
            new Gtk.FileLauncher({file: Gio.File.new_for_path(Config.SUPPORT_DIR)}).launch(this._window, null, null);
        });
        files.add(open);
        page.add(files);

        const about = new Adw.PreferencesGroup({title: _('Acerca de')});
        about.add(new Adw.ActionRow({
            title: 'MyDGX Tray',
            subtitle: fmt(_('Versión %s · extensión de GNOME Shell'), this.metadata['version-name'] ?? ''),
        }));
        page.add(about);
        return page;
    }
}
