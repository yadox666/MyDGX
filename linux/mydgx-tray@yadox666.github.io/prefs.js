import Adw from 'gi://Adw';
import GLib from 'gi://GLib';
import Gio from 'gi://Gio';
import Gtk from 'gi://Gtk?version=4.0';

import {ExtensionPreferences} from 'resource:///org/gnome/Shell/Extensions/js/extensions/prefs.js';

import * as Config from './lib/config.js';
import {deleteApiKey, hasApiKey, writeApiKey} from './lib/credentials.js';
import * as DevicePhoto from './lib/devicephoto.js';
import * as Jobs from './lib/jobs.js';
import * as LocalCopies from './lib/localcopies.js';
import {_, activeLanguage, fmt, setGettext, setLanguage, sparkLanguage, systemLanguage} from './lib/i18n.js';
import {shellQuote} from './lib/process.js';
import * as Ssh from './lib/ssh.js';
import {launchScript} from './lib/terminal.js';
import * as Updater from './lib/updater.js';
import {JobProgress, deviceImage} from './lib/widgets.js';
import {NetworkImportDialog, SetupWizard} from './wizard.js';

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
        this._settings = Config.loadSettings();
        setLanguage(this._settings.language, this.path, this._settings.sparkLanguage ?? null);
        this._shownLanguage = activeLanguage();
        window.set_default_size(760, 820);
        window.search_enabled = false;
        this._window = window;
        try {
            this._config = Config.loadConfig();
        } catch (error) {
            this._config = null;
            this._loadError = error.message;
        }
        window.add(this._buildDevicesPage());
        this._generalPage = this._buildGeneralPage();
        window.add(this._generalPage);
        // The setup assistant stages the profile after connect and completes it from the job.
        this._configMonitor = Gio.File.new_for_path(Config.CONFIG_PATH).monitor_file(Gio.FileMonitorFlags.WATCH_MOVES, null);
        this._configMonitor.connect('changed', () => this._reloadConfig());
        window.connect('close-request', () => {
            this._configMonitor?.cancel();
            return false;
        });
        const request = Config.takePrefsRequest();
        if (request === 'general')
            window.visible_page = this._generalPage;
        else if (request === 'wizard' || (this._config && this._config.connections.every(Config.isUnconfigured)))
            GLib.idle_add(GLib.PRIORITY_DEFAULT_IDLE, () => {
                this._openWizard();
                return GLib.SOURCE_REMOVE;
            });
    }

    _reloadConfig() {
        if (this._reloadId)
            return;
        this._reloadId = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 300, () => {
            this._reloadId = 0;
            try {
                const text = Config.readTextFile(Config.CONFIG_PATH);
                if (text !== null && text !== Config.serializeConfig(this._config ?? {})) {
                    this._config = Config.parseConfig(text);
                    this._refreshDevices();
                }
            } catch {
                // A half-written file; the next change event reloads it.
            }
            return GLib.SOURCE_REMOVE;
        });
    }

    _openWizard() {
        new SetupWizard({
            parent: this._window,
            extensionDir: this.path,
            config: () => this._config ?? Config.defaultConfig(),
            language: () => this._settings.language,
            toast: message => this._toast(message),
        }).present();
    }

    _openNetworkImport() {
        new NetworkImportDialog({
            parent: this._window,
            config: () => this._config ?? Config.defaultConfig(),
            onImport: config => {
                this._save(config);
            },
            toast: message => this._toast(message),
        }).present();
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
        const wizard = new Gtk.Button({
            icon_name: 'tools-check-spelling-symbolic',
            valign: Gtk.Align.CENTER,
            tooltip_text: _('Asistente de instalación Spark: añadir e instalar otro Spark'),
            css_classes: ['flat'],
        });
        wizard.connect('clicked', () => this._openWizard());
        const search = new Gtk.Button({
            icon_name: 'system-search-symbolic',
            valign: Gtk.Align.CENTER,
            tooltip_text: _('Buscar DGX en la red local'),
            css_classes: ['flat'],
        });
        search.connect('clicked', () => this._openNetworkImport());
        const buttons = new Gtk.Box({spacing: 4});
        buttons.append(wizard);
        buttons.append(search);
        buttons.append(add);
        this._devicesGroup.header_suffix = buttons;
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
                subtitle: GLib.markup_escape_text(
                    `${Config.kindLabel(connection.kind)} · ${DevicePhoto.displayName(connection)}\n${describe(connection)}`, -1),
                subtitle_lines: 2,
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
            const enabled = Config.isEnabled(connection);
            radio.sensitive = enabled;
            if (!enabled)
                row.add_css_class('dim-label');
            row.add_prefix(radio);
            row.add_prefix(deviceImage(this.path, connection, 40));
            row.activatable_widget = radio;

            const lastEnabled = enabled &&
                !this._config.connections.some(c => c.id !== connection.id && Config.isEnabled(c));
            const toggle = new Gtk.Switch({
                active: enabled,
                sensitive: !lastEnabled,
                valign: Gtk.Align.CENTER,
                tooltip_text: _('Si lo desactivas, se conserva, pero MyDGXTray no lo comprueba ni cambia a él por su cuenta.'),
            });
            toggle.connect('notify::active', () => {
                if (toggle.active === Config.isEnabled(connection))
                    return;
                const config = Config.setConnectionEnabled(clone(this._config), connection.id, toggle.active);
                try {
                    this._save(config);
                } catch (error) {
                    this._toast(error.message);
                }
            });
            row.add_suffix(toggle);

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
            });
            remove.connect('clicked', () => this._confirmDelete(connection));
            row.add_suffix(remove);

            this._devicesGroup.add(row);
            this._deviceRows.push(row);
        }
    }

    _confirmDelete(connection) {
        const isLast = this._config.connections.length === 1;
        let body = _('Se quitará de la lista de equipos. La clave API guardada y la clave SSH no se borran.');
        if (isLast)
            body += `\n\n${_('Es el único perfil: se sustituirá por uno vacío que puedes volver a configurar.')}`;
        const dialog = new Adw.AlertDialog({
            heading: fmt(_('¿Eliminar %s?'), connection.alias),
            body,
        });
        dialog.add_response('cancel', _('Cancelar'));
        dialog.add_response('delete', _('Eliminar'));
        dialog.set_response_appearance('delete', Adw.ResponseAppearance.DESTRUCTIVE);
        dialog.connect('response', (_dialog, response) => {
            if (response !== 'delete')
                return;
            const config = clone(this._config);
            config.connections = config.connections.filter(c => c.id !== connection.id);
            if (config.connections.length === 0)
                config.connections = [Config.defaultConnection()];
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

        const photo = new Adw.PreferencesGroup();
        const photoBox = new Gtk.Box({orientation: Gtk.Orientation.VERTICAL, spacing: 6, halign: Gtk.Align.CENTER});
        photoBox.append(deviceImage(this.path, original, 110));
        photoBox.append(new Gtk.Label({label: DevicePhoto.displayName(original), css_classes: ['heading']}));
        if (original.detectedDeviceModel)
            photoBox.append(new Gtk.Label({label: _('Equipo detectado'), css_classes: ['caption', 'success']}));
        photo.add(photoBox);
        page.add(photo);

        const general = new Adw.PreferencesGroup({title: _('General')});
        const alias = entryRow(_('Alias'), original.alias);
        const kind = new Adw.ComboRow({
            title: _('Tipo'),
            subtitle: _('AxForge: máquina alquilada; su huella SSH se olvida al iniciar sesión y al apagarse.'),
            model: Gtk.StringList.new(Config.KINDS.map(Config.kindLabel)),
        });
        kind.selected = Math.max(0, Config.KINDS.indexOf(original.kind));
        const refresh = spinRow(_('Intervalo de actualización (s)'), original.refreshIntervalSeconds, 1, 3600);
        general.add(alias);
        general.add(kind);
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

        const bundled = Jobs.bundledSourceVersion(this.path);
        const project = new Adw.PreferencesGroup({
            title: _('Despliegue'),
            description: _('Proyecto local: clon de MyDGX con start.sh, necesario para Claude Code y OpenCode.'),
        });
        const source = entryRow(bundled
            ? fmt(_('Proyecto local (vacío: versión %s incluida)'), bundled)
            : _('Proyecto local'), original.deployment.sourcePath);
        this._browseButton(source, true);
        const remoteDir = entryRow(_('Directorio remoto'), original.deployment.remoteDirectory);
        project.add(source);
        project.add(remoteDir);
        const actionRow = (title, subtitle, label) => {
            const row = new Adw.ActionRow({title, subtitle});
            const button = new Gtk.Button({label, valign: Gtk.Align.CENTER});
            row.add_suffix(button);
            project.add(row);
            button._row = row;
            return button;
        };
        const firstDeploy = actionRow(_('Primer despliegue completo…'),
            _('Prepara un Spark nuevo en Terminal; sudo solicitará la contraseña directamente'), _('Abrir'));
        const deploy = actionRow(_('Guardar y desplegar…'),
            _('Sincroniza el proyecto, prepara MyDGX y reinicia sus servicios. Sigue aunque cierres Preferencias.'),
            _('Desplegar'));
        deploy.add_css_class('suggested-action');
        const updateSpark = actionRow(_('Actualizar MyDGX…'),
            _('Descarga la última release de GitHub, verifica SHA-256 y despliega en el Spark sin Terminal'),
            _('Actualizar MyDGX'));
        updateSpark.add_css_class('suggested-action');
        const gitHub = actionRow(_('Actualizar desde GitHub (main)…'),
            _('Despliega en Terminal el último commit de origin/main, con copia de seguridad y vuelta atrás'), _('Abrir'));
        const deployProgress = new JobProgress(['deploy'], original.id);
        project.add(deployProgress.row);
        page.add(project);

        const backupGroup = new Adw.PreferencesGroup({
            title: _('Copia de seguridad'),
            description: _('Guarda MyDGX y los datos de Open WebUI en ~/.MyDGX/backups.'),
        });
        const backup = new Gtk.Button({label: _('Copia de Seguridad DGX'), valign: Gtk.Align.CENTER});
        const backupRow = new Adw.ActionRow({title: _('Copia de Seguridad DGX')});
        backupRow.add_suffix(backup);
        const openBackups = new Gtk.Button({icon_name: 'folder-open-symbolic', valign: Gtk.Align.CENTER,
            css_classes: ['flat'], tooltip_text: _('Abrir la carpeta de copias')});
        openBackups.connect('clicked', () => {
            Config.ensureSupportLayout();
            new Gtk.FileLauncher({file: Gio.File.new_for_path(Config.BACKUPS_DIR)}).launch(this._window, null, null);
        });
        backupRow.add_suffix(openBackups);
        backupGroup.add(backupRow);
        const backupProgress = new JobProgress(['backup'], original.id);
        backupGroup.add(backupProgress.row);
        page.add(backupGroup);

        const syncActions = job => {
            const busy = Jobs.isRunning(job);
            const c = (() => {
                try {
                    return collect();
                } catch {
                    return original;
                }
            })();
            const hasHost = Boolean(c.ssh.host);
            deploy.sensitive = !busy && hasHost && Jobs.canDeploy(c, this.path);
            firstDeploy.sensitive = !busy && hasHost && Jobs.canDeploy(c, this.path);
            const canUpdate = Jobs.canUpdateSpark(c, this.path);
            updateSpark._row.visible = canUpdate;
            updateSpark.sensitive = !busy && canUpdate;
            gitHub.sensitive = !busy && hasHost && Jobs.gitHubUpdateSource(c) !== null;
            backup.sensitive = !busy && hasHost;
        };
        deployProgress.onChange(syncActions);
        backupProgress.onChange(syncActions);
        for (const row of [host, source])
            row.connect('changed', () => syncActions(Jobs.readJob()));
        dialog.connect('closed', () => {
            deployProgress.destroy();
            backupProgress.destroy();
        });

        const collect = () => {
            const c = clone(original);
            c.alias = alias.text.trim();
            c.kind = Config.KINDS[kind.selected] ?? 'lan';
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

        let saved = !isNew;
        // Saves the profile without closing the dialog (deploy and backup act on the saved profile).
        const persist = async () => {
            const c = collect();
            // Only changed paths, so a profile whose stick is unplugged can still be edited.
            if (c.ssh.identityFile && c.ssh.identityFile !== original.ssh.identityFile)
                c.ssh.identityFile = LocalCopies.copyPrivateKey(c.ssh.identityFile, c.id);
            if (c.caCertificatePath && c.caCertificatePath !== original.caCertificatePath)
                c.caCertificatePath = LocalCopies.copyCertificate(c.caCertificatePath, c.id);
            identity.text = c.ssh.identityFile;
            ca.text = c.caCertificatePath;
            Config.validateConnection(c);
            const config = this._config ? clone(this._config) : Config.defaultConfig();
            if (!saved) {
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
                keyEntry.text = '';
            }
            this._save(config);
            saved = true;
            Object.assign(original, clone(c));
            return c;
        };

        cancel.connect('clicked', () => dialog.close());
        save.connect('clicked', async () => {
            try {
                const c = await persist();
                dialog.close();
                this._toast(fmt(_('%s guardado.'), c.alias));
            } catch (error) {
                this._toast(error.message);
            }
        });

        deploy.connect('clicked', () => {
            let c;
            try {
                c = collect();
                Config.validateConnection(c);
            } catch (error) {
                this._toast(error.message);
                return;
            }
            this._confirm({
                heading: fmt(_('¿Desplegar MyDGX en %s?'), c.alias),
                body: fmt(_('Se sincronizará %s con %s, excluyendo secretos, datos y dependencias locales. Después se preparará y reiniciará MyDGX.'),
                    Jobs.sourceDescription(c, this.path), c.deployment.remoteDirectory),
                confirm: _('Guardar y desplegar'),
            }, async () => {
                try {
                    const profile = await persist();
                    Jobs.startJob(this.path, {kind: 'deploy', profile, language: this._settings.language});
                    this._toast(_('Despliegue iniciado; consulta el progreso en esta sección.'));
                } catch (error) {
                    this._toast(error.message);
                }
            });
        });

        backup.connect('clicked', async () => {
            try {
                const profile = await persist();
                Jobs.startJob(this.path, {kind: 'backup', profile, language: this._settings.language});
            } catch (error) {
                this._toast(error.message);
            }
        });

        firstDeploy.connect('clicked', async () => {
            try {
                const profile = await persist();
                const sourceDir = await Jobs.deploymentSource(profile, this.path);
                this._terminalDeployment(profile, sourceDir, ['--repair', '--interactive'],
                    `mydgx-first-deploy-${profile.id}.sh`,
                    _('Primer despliegue terminado. MyDGX Tray importará la clave API y conectará automáticamente.'));
                this._toast(_('Primer despliegue abierto en Terminal'));
            } catch (error) {
                this._toast(error.message);
            }
        });

        updateSpark.connect('clicked', () => {
            let c;
            try {
                c = collect();
            } catch (error) {
                this._toast(error.message);
                return;
            }
            this._confirm({
                heading: fmt(_('¿Actualizar MyDGX en %s?'), c.alias),
                body: _('Se descargará la última release tray-v* de GitHub, se verificará el SHA-256 y se desplegará en el Spark sin abrir Terminal. Se conservan .env, datos, modelos y credenciales.'),
                confirm: _('Actualizar MyDGX'),
            }, async () => {
                try {
                    const profile = await persist();
                    await this._updateMyDGXFromGitHub(profile);
                } catch (error) {
                    this._toast(error.message);
                }
            });
        });

        gitHub.connect('clicked', () => {
            let c;
            try {
                c = collect();
            } catch (error) {
                this._toast(error.message);
                return;
            }
            this._confirm({
                heading: fmt(_('¿Actualizar %s desde GitHub?'), c.alias),
                body: _('Se desplegará el último commit de main en origin, no los cambios locales sin publicar. Se hace copia de seguridad, se reinician los servicios y, si algo falla, se restaura la versión anterior.'),
                confirm: _('Guardar y actualizar'),
            }, async () => {
                try {
                    const profile = await persist();
                    const sourceDir = Jobs.gitHubUpdateSource(profile);
                    if (!sourceDir)
                        throw new Error(_('Indica en Proyecto local un clon git de MyDGX'));
                    this._terminalDeployment(profile, sourceDir, ['--github', 'main', '--interactive'],
                        `mydgx-github-deploy-${profile.id}.sh`, _('Actualización desde GitHub terminada.'));
                    this._toast(_('Actualización abierta en Terminal.'));
                } catch (error) {
                    this._toast(error.message);
                }
            });
        });

        syncActions(Jobs.readJob());
        dialog.present(this._window);
    }

    _confirm({heading, body, confirm}, onConfirm) {
        const dialog = new Adw.AlertDialog({heading, body});
        dialog.add_response('cancel', _('Cancelar'));
        dialog.add_response('ok', confirm);
        dialog.set_response_appearance('ok', Adw.ResponseAppearance.SUGGESTED);
        dialog.connect('response', (_dialog, response) => {
            if (response === 'ok')
                onConfirm();
        });
        dialog.present(this._window);
    }

    _buildUpdatesGroup() {
        const current = this.metadata['version-name'] ?? '0';
        const group = new Adw.PreferencesGroup({
            title: _('Actualizaciones'),
            description: fmt(_('Las versiones se descargan de GitHub (%s) y se verifican con SHA-256.'), Updater.REPOSITORY),
        });
        const auto = new Adw.SwitchRow({
            title: _('Buscar actualizaciones automáticamente'),
            active: this._settings.checkUpdates !== false,
        });
        auto.connect('notify::active', () => {
            this._settings = {...Config.loadSettings(), checkUpdates: auto.active};
            Config.saveSettings(this._settings);
        });
        const row = new Adw.ActionRow({title: fmt(_('Versión %s'), current), subtitle_lines: 3});
        const notes = new Gtk.Button({label: _('Novedades'), valign: Gtk.Align.CENTER, css_classes: ['flat'], visible: false});
        const button = new Gtk.Button({label: _('Buscar actualizaciones'), valign: Gtk.Align.CENTER});
        const progress = new Gtk.ProgressBar({valign: Gtk.Align.CENTER, width_request: 120, visible: false});
        row.add_suffix(progress);
        row.add_suffix(notes);
        row.add_suffix(button);
        group.add(auto);
        group.add(row);

        let release = null;
        const show = (found, message) => {
            release = found;
            notes.visible = Boolean(found);
            button.label = found ? fmt(_('Descargar e instalar %s'), found.version) : _('Buscar actualizaciones');
            if (found)
                button.add_css_class('suggested-action');
            else
                button.remove_css_class('suggested-action');
            row.subtitle = GLib.markup_escape_text(message, -1);
        };
        const saved = Updater.readState();
        if (saved?.release && saved.current === current && Updater.compareVersions(saved.release.version, current) > 0)
            show(saved.release, fmt(_('Hay una versión nueva: %s. GNOME Shell la cargará al volver a iniciar sesión; la configuración no cambia.'), saved.release.version));

        notes.connect('clicked', () => {
            if (release)
                new Gtk.UriLauncher({uri: release.pageURL}).launch(this._window, null, null);
        });
        button.connect('clicked', async () => {
            button.sensitive = false;
            try {
                if (!release) {
                    row.subtitle = _('Buscando actualizaciones…');
                    const result = await Updater.check(current);
                    Updater.writeState({release: result.available ? result.release : null, current});
                    if (result.available)
                        show(result.release, fmt(_('Hay una versión nueva: %s. GNOME Shell la cargará al volver a iniciar sesión; la configuración no cambia.'), result.release.version));
                    else
                        show(null, _('MyDGX Tray está al día.'));
                } else {
                    progress.visible = true;
                    row.subtitle = _('Descargando…');
                    await Updater.install(release, current, fraction => {
                        progress.fraction = fraction;
                        if (fraction >= 0.8)
                            row.subtitle = _('Verificando e instalando…');
                    });
                    Updater.writeState({release: null, current: release.version});
                    show(null, fmt(_('MyDGX Tray %s instalado. Cierra la sesión y vuelve a entrar para cargarlo.'), release.version));
                }
            } catch (error) {
                row.subtitle = GLib.markup_escape_text(error.message, -1);
            }
            progress.visible = false;
            button.sensitive = true;
        });

        const sparkRow = new Adw.ActionRow({
            title: _('Actualizar MyDGX en el Spark'),
            subtitle: _('Descarga la última release de GitHub, verifica SHA-256 y despliega sin Terminal'),
        });
        const sparkButton = new Gtk.Button({
            label: _('Actualizar MyDGX…'),
            valign: Gtk.Align.CENTER,
            css_classes: ['suggested-action'],
        });
        sparkRow.add_suffix(sparkButton);
        group.add(sparkRow);
        const refreshSparkCta = () => {
            const config = Config.loadConfig();
            const active = Config.activeConnection(config);
            const canUpdate = active && Jobs.canUpdateSpark(active, this.path);
            sparkRow.visible = Boolean(canUpdate);
            sparkButton.sensitive = Boolean(canUpdate) && !Jobs.isRunning();
        };
        sparkButton.connect('clicked', () => {
            const config = Config.loadConfig();
            const profile = Config.activeConnection(config);
            if (!profile || !Jobs.canUpdateSpark(profile, this.path))
                return;
            this._confirm({
                heading: fmt(_('¿Actualizar MyDGX en %s?'), profile.alias),
                body: _('Se descargará la última release tray-v* de GitHub, se verificará el SHA-256 y se desplegará en el Spark sin abrir Terminal. Se conservan .env, datos, modelos y credenciales.'),
                confirm: _('Actualizar MyDGX'),
            }, async () => {
                try {
                    await this._updateMyDGXFromGitHub(profile);
                    refreshSparkCta();
                } catch (error) {
                    this._toast(error.message);
                }
            });
        });
        refreshSparkCta();
        return group;
    }

    async _updateMyDGXFromGitHub(profile) {
        const trayVersion = this.metadata['version-name'] ?? '0';
        this._toast(_('Consultando GitHub…'));
        const checked = await Updater.check(trayVersion);
        const release = checked.release;
        if (!release)
            throw new Error(_('No hay una release tray-v* verificable en GitHub.'));
        Updater.writeState({release, current: trayVersion});
        const deployed = Jobs.versionFromStamp(profile.deployment.lastDeployedBundleStamp);
        if (deployed && Updater.compareVersions(release.version, deployed) <= 0
            && !Jobs.sparkUpdatePending(profile, this.path, null)) {
            this._toast(fmt(_('MyDGX ya está en %s.'), release.version));
            return;
        }
        this._toast(fmt(_('Descargando y verificando MyDGX %s…'), release.version));
        const staged = await Updater.stageMyDGX(release, trayVersion);
        Jobs.startJob(this.path, {
            kind: 'deploy',
            profile,
            language: this._settings.language,
            preferStaged: true,
            bundleStamp: staged.stamp,
        });
        this._toast(_('Actualización de MyDGX iniciada; consulta el progreso en Despliegue.'));
    }

    /** Same launcher as MyDGXTray: start.sh deploy in a terminal, waiting for a key at the end. */
    _terminalDeployment(profile, sourceDir, args, name, completion) {
        if (!Ssh.hasSSH(profile))
            throw new Error(_('Completa host, usuario y puerto SSH del perfil.'));
        Ssh.validateIdentity(profile);
        const command = [`${sourceDir}/start.sh`, 'deploy', `${profile.ssh.user}@${profile.ssh.host}`,
            '-p', String(profile.ssh.port), '-i', Config.expandHome(profile.ssh.identityFile), ...args]
            .map(shellQuote).join(' ');
        launchScript(name, [
            'set -euo pipefail',
            `export MYDGX_LANGUAGE=${activeLanguage()}`,
            `export MYDGX_KNOWN_HOSTS=${shellQuote(Config.knownHostsFor(profile))}`,
            `cd ${shellQuote(sourceDir)}`,
            command,
            'echo',
            `echo ${shellQuote(completion)}`,
            `read -r -n 1 -p ${shellQuote(_('Pulsa una tecla para cerrar…'))}`,
            'echo',
        ].join('\n'), this._settings);
    }

    // ---- general ------------------------------------------------------------------------------

    _buildGeneralPage() {
        const page = new Adw.PreferencesPage({title: _('General'), icon_name: 'preferences-system-symbolic'});

        const appearance = new Adw.PreferencesGroup({title: _('Barra superior')});
        const label = new Adw.SwitchRow({
            title: _('Mostrar GPU, CPU, RAM y disco junto al icono'),
            active: this._settings.showPanelLabel !== false,
        });
        label.connect('notify::active', () => {
            this._settings = {...Config.loadSettings(), showPanelLabel: label.active};
            Config.saveSettings(this._settings);
        });
        appearance.add(label);

        const languageNames = {es: 'Español', en: 'English'};
        const language = new Adw.ComboRow({
            title: _('Idioma'),
            model: Gtk.StringList.new([
                sparkLanguage()
                    ? fmt(_('Automático (idioma del DGX: %s)'), languageNames[sparkLanguage()])
                    : fmt(_('Idioma del sistema (%s)'), languageNames[systemLanguage()]),
                languageNames.es,
                languageNames.en,
            ]),
        });
        const languages = ['system', 'es', 'en'];
        language.selected = Math.max(0, languages.indexOf(this._settings.language ?? 'system'));
        language.connect('notify::selected', () => {
            this._settings = {...Config.loadSettings(), language: languages[language.selected]};
            Config.saveSettings(this._settings);
            setLanguage(this._settings.language);
            language.subtitle = activeLanguage() === this._shownLanguage
                ? ''
                : _('El menú cambia de idioma al momento; Preferencias, al volver a abrirla.');
        });
        appearance.add(language);
        page.add(appearance);

        page.add(this._buildUpdatesGroup());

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
