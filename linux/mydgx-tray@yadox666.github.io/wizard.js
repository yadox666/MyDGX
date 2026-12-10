import Adw from 'gi://Adw';
import GLib from 'gi://GLib';
import Gio from 'gi://Gio';
import Gtk from 'gi://Gtk?version=4.0';

import * as Config from './lib/config.js';
import * as Jobs from './lib/jobs.js';
import * as LocalCopies from './lib/localcopies.js';
import * as Setup from './lib/setup.js';
import {_, activeLanguage, fmt} from './lib/i18n.js';
import {deviceImage} from './lib/widgets.js';

// Spark setup assistant and network import for Preferences, ported from SparkSetupWizard and
// NetworkDiscoveryView in MyDGXTray. The installation itself runs in jobrunner.js.

const STATE_ICONS = {
    pending: 'content-loading-symbolic',
    running: 'emblem-synchronizing-symbolic',
    done: 'emblem-ok-symbolic',
    skipped: 'go-next-symbolic',
    failed: 'dialog-error-symbolic',
};

function clone(value) {
    return JSON.parse(JSON.stringify(value));
}

function escape(text) {
    return GLib.markup_escape_text(String(text ?? ''), -1);
}

function homeRelative(path) {
    const home = GLib.get_home_dir();
    return path.startsWith(`${home}/`) ? `~/${path.slice(home.length + 1)}` : path;
}

function alertChoice(parent, heading, body, confirm, destructive = false) {
    return new Promise(resolve => {
        const dialog = new Adw.AlertDialog({heading, body});
        dialog.add_response('cancel', _('Cancelar'));
        dialog.add_response('ok', confirm);
        dialog.set_response_appearance('ok', destructive ? Adw.ResponseAppearance.DESTRUCTIVE : Adw.ResponseAppearance.SUGGESTED);
        dialog.connect('response', (_dialog, response) => resolve(response === 'ok'));
        dialog.present(parent);
    });
}

function launchURI(parent, uri) {
    new Gtk.UriLauncher({uri}).launch(parent, null, null);
}

function stepIcon(state) {
    return new Gtk.Image({icon_name: STATE_ICONS[state] ?? STATE_ICONS.pending,
        css_classes: state === 'done' ? ['success'] : (state === 'failed' ? ['error'] : ['dim-label'])});
}

export class SetupWizard {
    constructor({parent, extensionDir, config, language, toast}) {
        this._parent = parent;
        this._extensionDir = extensionDir;
        this._config = config;
        this._language = language;
        this._toast = toast;
        this._profileID = GLib.uuid_string_random().toUpperCase();
        this._candidates = [];
        this._selected = null;
        this._facts = null;
        this._existingProfile = null;
        this._existingKey = null;
        this._busy = false;
        this._stopJobWatch = null;
        this._build();
    }

    present() {
        this._dialog.present(this._parent);
        const job = Jobs.readJob();
        if (job?.kind === 'setup' && Jobs.isRunning(job)) {
            this._monitorJob(job);
            this._show('install');
        } else {
            this._show('find');
            this._search();
        }
    }

    // ---- layout -----------------------------------------------------------------------------

    _build() {
        this._dialog = new Adw.Dialog({
            title: _('Asistente de instalación Spark'),
            content_width: 660,
            content_height: 760,
        });
        const toolbar = new Adw.ToolbarView();
        const header = new Adw.HeaderBar();
        this._back = new Gtk.Button({icon_name: 'go-previous-symbolic', tooltip_text: _('Atrás')});
        this._back.connect('clicked', () => this._goBack());
        this._next = new Gtk.Button({label: _('Continuar'), css_classes: ['suggested-action']});
        this._next.connect('clicked', () => this._advance());
        header.pack_start(this._back);
        header.pack_end(this._next);
        this._steps = new Gtk.Label({css_classes: ['dim-label', 'caption']});
        header.title_widget = new Adw.WindowTitle({title: _('Asistente de instalación Spark')});
        toolbar.add_top_bar(header);
        this._banner = new Adw.Banner({revealed: false});
        toolbar.add_top_bar(this._banner);
        this._stack = new Gtk.Stack({transition_type: Gtk.StackTransitionType.SLIDE_LEFT_RIGHT});
        this._stack.add_named(this._buildFind(), 'find');
        this._stack.add_named(this._buildConnect(), 'connect');
        this._stack.add_named(this._buildInstall(), 'install');
        this._stack.add_named(this._buildDone(), 'done');
        const box = new Gtk.Box({orientation: Gtk.Orientation.VERTICAL});
        this._steps.margin_top = 6;
        box.append(this._steps);
        this._stack.vexpand = true;
        box.append(this._stack);
        toolbar.content = box;
        this._dialog.child = toolbar;
        this._dialog.connect('closed', () => {
            this._forgetSecrets();
            this._stopJobWatch?.();
            this._stopJobWatch = null;
            if (this._ticker)
                GLib.source_remove(this._ticker);
            this._ticker = 0;
        });
    }

    _error(message) {
        this._banner.title = message ?? '';
        this._banner.revealed = Boolean(message);
    }

    _show(step) {
        this._step = step;
        this._stack.visible_child_name = step;
        const names = {find: _('Buscar'), connect: _('Conectar'), install: _('Instalar'), done: _('Listo')};
        const order = ['find', 'connect', 'install', 'done'];
        this._steps.label = order.map(name => (name === step ? `<b>${escape(names[name])}</b>` : escape(names[name]))).join('  ›  ');
        this._steps.use_markup = true;
        this._error(null);
        this._syncButtons();
    }

    _syncButtons() {
        const step = this._step;
        this._back.visible = step === 'connect' || (step === 'install' && !this._installing());
        this._back.sensitive = !this._busy;
        this._next.visible = step !== 'install';
        this._next.sensitive = !this._busy && (step !== 'find' || Boolean(this._selected));
        this._next.label = {find: _('Continuar'), connect: _('Conectar'), done: _('Cerrar')}[step] ?? _('Continuar');
    }

    _installing() {
        return Jobs.isRunning(this._job ?? null);
    }

    _goBack() {
        if (this._busy)
            return;
        this._show(this._step === 'install' ? 'connect' : 'find');
    }

    _advance() {
        if (this._step === 'find')
            this._continueToConnect();
        else if (this._step === 'connect')
            this._connect().catch(error => this._error(error.message));
        else if (this._step === 'done')
            this._dialog.close();
    }

    // ---- step 1 · find ----------------------------------------------------------------------

    _buildFind() {
        const page = new Adw.PreferencesPage();
        this._foundGroup = new Adw.PreferencesGroup({
            title: _('Spark en tu red'),
            description: Setup.hasAvahi()
                ? _('Se buscan equipos que anuncian SSH por mDNS (Avahi).')
                : _('Instala avahi-utils para buscar el Spark automáticamente, o escribe su dirección abajo.'),
        });
        this._spinner = new Gtk.Spinner({valign: Gtk.Align.CENTER});
        const again = new Gtk.Button({icon_name: 'view-refresh-symbolic', valign: Gtk.Align.CENTER,
            css_classes: ['flat'], tooltip_text: _('Buscar de nuevo')});
        again.connect('clicked', () => this._search());
        const suffix = new Gtk.Box({spacing: 6});
        suffix.append(this._spinner);
        suffix.append(again);
        this._foundGroup.header_suffix = suffix;
        this._foundRows = [];
        page.add(this._foundGroup);

        const manual = new Adw.PreferencesGroup({
            title: _('O escribe su dirección'),
            description: _('El nombre viene en la etiqueta del Spark. Si no sabes el puerto, déjalo en «auto».'),
        });
        this._address = new Adw.EntryRow({title: _('IP o nombre (192.168.1.50, spark-1a2b.local)')});
        this._port = new Adw.EntryRow({title: _('Puerto SSH (auto)')});
        const check = new Gtk.Button({label: _('Comprobar'), valign: Gtk.Align.CENTER});
        check.connect('clicked', () => this._checkManual(check));
        this._address.add_suffix(check);
        this._address.connect('entry-activated', () => this._checkManual(check));
        manual.add(this._address);
        manual.add(this._port);
        page.add(manual);

        const help = new Adw.PreferencesGroup();
        const expander = new Adw.ExpanderRow({title: _('¿Tu Spark es nuevo y aún no lo has encendido?')});
        const text = new Adw.ActionRow({
            subtitle: _('Primero completa el arranque oficial de NVIDIA: conecta pantalla y teclado (o usa el Wi-Fi temporal de la guía), crea tu usuario y contraseña, conéctalo a tu red y espera a que terminen las actualizaciones. Después vuelve aquí.'),
            subtitle_lines: 0,
        });
        expander.add_row(text);
        const guide = new Adw.ActionRow({title: _('Abrir la guía de NVIDIA'), activatable: true});
        guide.add_suffix(new Gtk.Image({icon_name: 'adw-external-link-symbolic'}));
        guide.connect('activated', () => launchURI(this._dialog.get_root(), Setup.NVIDIA_FIRST_BOOT_URL));
        expander.add_row(guide);
        const oem = new Adw.ActionRow({
            title: _('Preparar un USB OEMDATA…'),
            subtitle: _('Debe ser un USB FAT32 montado con el nombre exacto OEMDATA.'),
            activatable: true,
        });
        oem.add_suffix(new Gtk.Image({icon_name: 'media-removable-symbolic'}));
        oem.connect('activated', () => this._prepareOEMData());
        expander.add_row(oem);
        help.add(expander);
        page.add(help);
        return page;
    }

    async _search() {
        if (this._searching)
            return;
        this._searching = true;
        this._spinner.spinning = true;
        try {
            const devices = await Setup.discover({anyHost: true});
            for (const device of devices) {
                if (this._candidates.some(c => c.host === device.connectionHost))
                    continue;
                if (!device.portVerified)
                    continue;
                // A renamed Spark still shows up; other SSH machines only when they look like Ubuntu/Debian.
                if (!device.dgxName && !Setup.systemHint(device.banner))
                    continue;
                this._upsert({
                    id: `${device.connectionHost}:${device.port}`,
                    name: device.name,
                    host: device.connectionHost,
                    port: device.port,
                    systemHint: Setup.systemHint(device.banner),
                    guess: Setup.guessDevice(`${device.name} ${device.host}`),
                });
            }
        } catch (error) {
            this._error(error.message);
        }
        this._spinner.spinning = false;
        this._searching = false;
        if (!this._candidates.length && this._foundRows.length === 0) {
            const empty = new Adw.ActionRow({title: _('No se encontró ningún Spark todavía.'),
                subtitle: _('Comprueba que está encendido y en la misma red, o escribe su dirección.')});
            this._foundGroup.add(empty);
            this._foundRows.push(empty);
        }
    }

    _upsert(candidate) {
        const index = this._candidates.findIndex(c => c.id === candidate.id);
        if (index >= 0)
            this._candidates[index] = candidate;
        else
            this._candidates.push(candidate);
        if (!this._selected)
            this._selected = candidate;
        this._renderCandidates();
    }

    _renderCandidates() {
        for (const row of this._foundRows)
            this._foundGroup.remove(row);
        this._foundRows = [];
        let group = null;
        for (const candidate of this._candidates) {
            const row = new Adw.ActionRow({
                title: escape(`${candidate.guess.brand} ${candidate.guess.model}`),
                subtitle: escape([candidate.name, `${candidate.host}:${candidate.port}`, candidate.systemHint]
                    .filter(Boolean).join(' · ')),
            });
            const radio = new Gtk.CheckButton({active: this._selected?.id === candidate.id, valign: Gtk.Align.CENTER});
            if (group)
                radio.group = group;
            else
                group = radio;
            radio.connect('toggled', () => {
                if (radio.active) {
                    this._selected = candidate;
                    this._syncButtons();
                }
            });
            row.add_prefix(radio);
            row.add_prefix(deviceImage(this._extensionDir,
                {detectedDeviceModel: candidate.guess.model, detectedDeviceVariant: candidate.guess.variant, kind: 'lan'}, 40));
            row.activatable_widget = radio;
            this._foundGroup.add(row);
            this._foundRows.push(row);
        }
        this._syncButtons();
    }

    async _checkManual(button) {
        let parsed;
        try {
            parsed = Setup.parseAddress(this._address.text, this._port.text);
        } catch (error) {
            this._error(error.message);
            return;
        }
        this._error(null);
        button.sensitive = false;
        try {
            const found = await Setup.probe(parsed.host, parsed.ports);
            if (!found) {
                this._error(fmt(_('No hay respuesta SSH en %s. Comprueba que el Spark está encendido y en tu red.'), parsed.host));
                return;
            }
            const candidate = {
                id: `${parsed.host}:${found.port}`,
                name: parsed.host,
                host: parsed.host,
                port: found.port,
                systemHint: Setup.systemHint(found.banner),
                guess: Setup.guessDevice(parsed.host),
            };
            this._selected = candidate;
            this._upsert(candidate);
        } finally {
            button.sensitive = true;
        }
    }

    async _prepareOEMData() {
        const dialog = new Gtk.FileDialog({title: _('Selecciona el volumen OEMDATA'), modal: true});
        let folder;
        try {
            folder = await dialog.select_folder(this._dialog.get_root(), null);
        } catch {
            return;
        }
        try {
            Setup.writeOEMDataSeed(folder.get_path());
            await alertChoice(this._dialog, _('USB OEMDATA preparado'),
                _('Conecta el USB al Spark antes del primer arranque. Conserva el asistente oficial de NVIDIA y no crea usuarios ni contraseñas.'),
                _('Abrir la guía de NVIDIA')).then(open => {
                if (open)
                    launchURI(this._dialog.get_root(), Setup.OEMDATA_GUIDE_URL);
            });
        } catch (error) {
            this._error(error.message);
        }
    }

    _continueToConnect() {
        if (!this._selected)
            return;
        const suggested = this._suggestedAlias(this._selected);
        if (!this._alias.text || this._candidates.some(c => this._suggestedAlias(c) === this._alias.text))
            this._alias.text = suggested;
        this._refreshTargetBanner();
        this._show('connect');
    }

    _refreshTargetBanner() {
        if (!this._targetRow || !this._selected)
            return;
        const selected = this._selected;
        const alias = this._alias?.text?.trim() || selected.name;
        const user = this._user?.text?.trim() || _('usuario');
        const lines = [
            `${user}@${selected.host}:${selected.port}`,
        ];
        if (this._facts?.hostname)
            lines.push(`${this._facts.hostname} · ${Setup.factsDevice(this._facts).brand} ${Setup.factsDevice(this._facts).model}`);
        else if (selected.name)
            lines.push(selected.name);
        if (this._existingProfile)
            lines.push(fmt(_('Se actualizará el perfil «%s», no se creará otro.'), this._existingProfile.alias));
        this._targetRow.title = escape(alias);
        this._targetRow.subtitle = escape(lines.join('\n'));
    }

    _suggestedAlias(candidate) {
        return Setup.uniqueAlias(`${candidate.guess.brand} ${candidate.guess.model}`, this._config().connections, this._profileID);
    }

    // ---- step 2 · connect -------------------------------------------------------------------

    _buildConnect() {
        const page = new Adw.PreferencesPage();
        this._targetGroup = new Adw.PreferencesGroup({title: _('Destino')});
        this._targetRow = new Adw.ActionRow({subtitle_lines: 4});
        this._targetGroup.add(this._targetRow);
        page.add(this._targetGroup);
        const account = new Adw.PreferencesGroup({
            title: _('Cuenta del Spark'),
            description: _('El usuario y la contraseña que creaste al encender el Spark por primera vez. La contraseña solo se usa para autorizar la clave SSH y no se guarda.'),
        });
        this._user = new Adw.EntryRow({title: _('Usuario')});
        this._password = new Adw.PasswordEntryRow({title: _('Contraseña')});
        this._alias = new Adw.EntryRow({title: _('Nombre del equipo en MyDGX')});
        for (const row of [this._user, this._password, this._alias])
            row.connect('notify::text', () => this._refreshTargetBanner());
        account.add(this._user);
        account.add(this._password);
        account.add(this._alias);
        page.add(account);

        const keys = new Adw.PreferencesGroup({title: _('Clave SSH')});
        this._useKey = new Adw.SwitchRow({
            title: _('Ya tengo una clave'),
            subtitle: _('Si no, se crea una clave ed25519 nueva para este equipo en ~/.MyDGX/keys.'),
        });
        this._createdKeyPath = new Adw.ActionRow({
            title: _('Clave'),
            subtitle: '',
            visible: false,
        });
        this._keyPath = new Adw.ActionRow({title: _('Clave privada SSH'), subtitle: _('Ninguna elegida'), visible: false});
        const choose = new Gtk.Button({label: _('Elegir…'), valign: Gtk.Align.CENTER});
        choose.connect('clicked', () => this._chooseKey());
        this._keyPath.add_suffix(choose);
        this._passphrase = new Adw.PasswordEntryRow({title: _('Frase de paso de la clave'), visible: false});
        this._createdKeyFile = '';
        this._useKey.connect('notify::active', () => {
            this._keyPath.visible = this._useKey.active;
            this._passphrase.visible = this._useKey.active && this._needsPassphrase();
            this._createdKeyPath.visible = !this._useKey.active && Boolean(this._createdKeyFile);
        });
        keys.add(this._useKey);
        keys.add(this._createdKeyPath);
        keys.add(this._keyPath);
        keys.add(this._passphrase);
        page.add(keys);

        this._checklistGroup = new Adw.PreferencesGroup({title: _('Progreso')});
        this._checklistRows = [];
        page.add(this._checklistGroup);
        return page;
    }

    _needsPassphrase() {
        return Boolean(this._existingKey?.info?.encrypted && !this._existingKey.unlocked);
    }

    async _chooseKey() {
        const dialog = new Gtk.FileDialog({title: _('Elige tu clave SSH privada'), modal: true,
            initial_folder: Gio.File.new_for_path(GLib.build_filenamev([GLib.get_home_dir(), '.ssh']))});
        let file;
        try {
            file = await dialog.open(this._dialog.get_root(), null);
        } catch {
            return;
        }
        const chosen = file.get_path();
        this._existingKey = {path: chosen, info: null, unlocked: false, error: null, copied: false};
        this._keyPath.subtitle = escape(homeRelative(chosen));
        try {
            Setup.checkPrivateKeyText(chosen);
            const path = LocalCopies.copyPrivateKey(chosen, this._profileID);
            const info = await Setup.inspectPrivateKey(path);
            const unlocked = info.encrypted ? await Setup.agentHasKey(info.fingerprint) : false;
            this._existingKey = {path, info, unlocked, error: null, copied: Config.expandHome(path) !== chosen};
            this._keyPath.subtitle = escape(this._existingKey.copied
                ? `${homeRelative(Config.expandHome(path))} · ${_('Copiada a ~/.MyDGX/keys con permisos 0600. Ya puedes retirar el USB.')}`
                : homeRelative(Config.expandHome(path)));
        } catch (error) {
            this._existingKey.error = error.message;
            this._error(error.message);
        }
        this._passphrase.visible = this._useKey.active && this._needsPassphrase();
    }

    _renderChecklist(items) {
        for (const row of this._checklistRows)
            this._checklistGroup.remove(row);
        this._checklistRows = items.map(item => {
            const row = new Adw.ActionRow({title: escape(item.title)});
            row.add_prefix(stepIcon(item.state));
            this._checklistGroup.add(row);
            return row;
        });
    }

    _buildProfile(candidate) {
        const profile = Config.defaultConnection();
        profile.id = this._profileID;
        profile.alias = Setup.sanitizedAlias(this._alias.text.trim() || this._suggestedAlias(candidate));
        profile.kind = 'lan';
        profile.apiHost = candidate.host;
        profile.apiPort = 8088;
        profile.ssh = {...profile.ssh, host: candidate.host, port: candidate.port, user: this._user.text.trim()};
        profile.ssh.identityFile = this._useKey.active && this._existingKey?.path
            ? this._existingKey.path
            : (this._identityFile || `~/.MyDGX/keys/${this._profileID}`);
        profile.tunnel.enabled = true;
        const active = Config.activeConnection(this._config());
        profile.deployment.sourcePath = active?.deployment.sourcePath ?? '';
        return profile;
    }

    _finalProfile() {
        let profile = this._buildProfile(this._selected);
        if (this._existingProfile)
            profile = Setup.mergeProfile(this._existingProfile, profile);
        if (this._facts) {
            const device = Setup.factsDevice(this._facts);
            profile.detectedDeviceModel = `${device.brand} ${device.model}`;
            profile.detectedDeviceVariant = device.variant;
        }
        return profile;
    }

    async _connect() {
        if (!this._selected || this._busy)
            return;
        const user = this._user.text.trim();
        if (!/^[A-Za-z0-9._-]+$/.test(user))
            throw new Error(_('Escribe el usuario que creaste al encender el Spark por primera vez.'));
        const ownKey = this._useKey.active;
        if (ownKey && !this._existingKey?.path)
            throw new Error(_('Elige el archivo de tu clave SSH privada.'));
        if (ownKey && this._existingKey.error)
            throw new Error(this._existingKey.error);
        this._busy = true;
        this._syncButtons();
        this._error(null);
        this._facts = null;
        const items = [
            {id: 'identity', title: _('Comprobar la identidad del Spark'), state: 'pending'},
            {id: 'key', title: ownKey ? _('Usar tu clave SSH') : _('Crear una clave segura para este equipo'), state: 'pending'},
            {id: 'authorize', title: _('Autorizar este equipo en el Spark'), state: 'pending'},
            {id: 'login', title: _('Entrar sin contraseña'), state: 'pending'},
            {id: 'inspect', title: _('Detectar equipo y sistema operativo'), state: 'pending'},
            {id: 'sudo', title: _('Comprobar permisos de administrador'), state: 'pending'},
        ];
        const mark = (id, state) => {
            items.find(item => item.id === id).state = state;
            this._renderChecklist(items);
        };
        let current = 'identity';
        const session = new Setup.SharedSession();
        let sessionOpen = false;
        try {
            const profile = this._buildProfile(this._selected);
            const password = this._password.text;
            Setup.setupLog(`connect start host=${profile.ssh.host} port=${profile.ssh.port} user=${profile.ssh.user}`);
            mark('identity', 'running');
            const scan = await Setup.scanHostKeys(profile.ssh.host, profile.ssh.port);
            const stored = await Setup.knownFingerprints(profile.ssh.host, profile.ssh.port);
            if (stored.size && ![...stored].some(value => scan.allFingerprints.has(value))) {
                const replace = await alertChoice(this._dialog,
                    fmt(_('La huella SSH de %s ha cambiado'), `${profile.ssh.host}:${profile.ssh.port}`),
                    fmt(_('Es normal en un alquiler nuevo (AxForge) o en un equipo reinstalado. Si no es tu caso, cancela: alguien podría estar interceptando la conexión.\n\nGuardada: %s\nActual: %s\n\nCompara la actual con la que muestra la consola del proveedor o del equipo antes de sustituirla.'),
                        [...stored].sort().join(', '), scan.fingerprint),
                    _('Sustituir huella'), true);
                if (!replace)
                    throw Setup.Errors.hostKeyChanged();
                await Setup.replaceHostKeys(scan.keys, profile.ssh.host, profile.ssh.port);
            } else {
                await Setup.trustHostKeys(scan.keys, profile.ssh.host, profile.ssh.port);
            }
            mark('identity', 'done');

            current = 'key';
            mark('key', 'running');
            let info = null;
            if (ownKey) {
                info = await Setup.inspectPrivateKey(profile.ssh.identityFile);
                if (info.encrypted && !await Setup.agentHasKey(info.fingerprint)) {
                    if (!this._passphrase.text)
                        throw Setup.Errors.passphraseRequired();
                    await Setup.addKeyToAgent(profile.ssh.identityFile, this._passphrase.text);
                }
                this._existingKey.unlocked = info.encrypted;
                this._passphrase.text = '';
                this._passphrase.visible = false;
            } else {
                profile.ssh.identityFile = homeRelative(await Setup.generateKeyPair(this._profileID, profile.alias));
                this._createdKeyFile = GLib.path_get_basename(Config.expandHome(profile.ssh.identityFile));
                this._createdKeyPath.subtitle = escape(this._createdKeyFile);
                this._createdKeyPath.tooltip_text = Config.expandHome(profile.ssh.identityFile);
                this._createdKeyPath.visible = !this._useKey.active;
                Setup.setupLog(`authorize new key ${profile.ssh.identityFile}`);
            }
            mark('key', 'done');

            current = 'authorize';
            mark('authorize', 'running');
            Setup.setupLog(`authorize start ${profile.ssh.user}@${profile.ssh.host}:${profile.ssh.port} existing=${ownKey}`);
            try {
                await session.open(profile);
                sessionOpen = true;
                Setup.setupLog('authorize skipped, key already accepted');
                mark('authorize', 'skipped');
            } catch (error) {
                const rejected = [Setup.Errors.keyRejected().message, Setup.Errors.sshFailed().message]
                    .includes(error?.message);
                if (!rejected)
                    throw error;
                if (!password)
                    throw ownKey ? Setup.Errors.ownKeyNotAuthorized() : Setup.Errors.passwordRequired();
                const publicKey = info
                    ? await Setup.publicKey(profile.ssh.identityFile, info)
                    : (Config.readTextFile(`${Config.expandHome(profile.ssh.identityFile)}.pub`) ?? '').trim();
                try {
                    await Setup.installPublicKey(profile, password, publicKey);
                } catch (installError) {
                    if (installError?.message !== Setup.Errors.passwordLoginDisabled().message)
                        throw installError;
                    const donors = this._config().connections.filter(c =>
                        c.ssh?.host === profile.ssh.host && c.ssh?.port === profile.ssh.port &&
                        c.ssh?.identityFile && c.id !== profile.id);
                    Setup.setupLog(`authorize password refused, donors=${donors.map(c => c.ssh.user).join(',')}`);
                    await Setup.installPublicKeyThroughExistingLogin(profile, publicKey, donors);
                }
                await session.open(profile);
                sessionOpen = true;
                mark('authorize', 'done');
            }

            current = 'login';
            mark('login', 'running');
            await Setup.verifyKeyAccess(profile, {attempts: 1, session});
            mark('login', 'done');

            current = 'inspect';
            mark('inspect', 'running');
            const facts = await Setup.inspect(profile, {session});
            this._facts = facts;
            const guessed = this._suggestedAlias(this._selected);
            const previous = this._existingProfile;
            this._existingProfile = await Setup.matchingProfile(this._config().connections, {
                host: profile.ssh.host, port: profile.ssh.port, hostname: facts.hostname,
                fingerprints: scan.allFingerprints, exceptID: this._profileID,
            });
            const untouched = [guessed, '', previous?.alias].includes(this._alias.text);
            if (this._existingProfile && untouched) {
                this._alias.text = this._existingProfile.alias;
            } else if (untouched) {
                const device = Setup.factsDevice(facts);
                this._alias.text = Setup.uniqueAlias(`${device.brand} ${device.model}`, this._config().connections, this._profileID);
            }
            this._selected.identityFile = profile.ssh.identityFile;
            this._identityFile = profile.ssh.identityFile;
            this._refreshTargetBanner();
            mark('inspect', 'done');

            current = 'sudo';
            mark('sudo', 'running');
            if (facts.sudoWithoutPassword)
                mark('sudo', 'done');
            else if (!password)
                mark('sudo', 'skipped');
            else if (await Setup.checkSudo(profile, password, {session}))
                mark('sudo', 'done');
            else
                throw Setup.Errors.wrongSudoPassword();
            if (sessionOpen) {
                await session.close();
                sessionOpen = false;
            }
            const ready = this._finalProfile();
            Setup.stageSetupProfile(ready, {makeActive: !this._existingProfile});
            this._busy = false;
            this._prepareInstall();
            this._show('install');
        } catch (error) {
            if (sessionOpen)
                await session.close().catch(() => {});
            mark(current, 'failed');
            this._busy = false;
            this._syncButtons();
            Setup.setupLog(`connect failed step=${current} ${error?.message ?? error}`);
            throw error;
        }
    }

    // ---- step 3 · install -------------------------------------------------------------------

    _buildInstall() {
        const page = new Adw.PreferencesPage();
        this._summaryGroup = new Adw.PreferencesGroup();
        this._summaryRow = new Adw.ActionRow({subtitle_lines: 3});
        this._summaryGroup.add(this._summaryRow);
        page.add(this._summaryGroup);

        this._components = new Set(Setup.optionalComponents().map(item => item.id));
        this._componentsGroup = new Adw.PreferencesGroup({
            title: _('Herramientas que se instalan'),
            description: _('SearXNG y Docling necesitan Open WebUI. Lo que no marques puedes instalarlo después desde MyDGX, en Sistema → Componentes.'),
            visible: false,
        });
        this._componentChecks = new Map();
        for (const component of Setup.optionalComponents()) {
            const check = new Gtk.CheckButton({active: true, valign: Gtk.Align.CENTER});
            const row = new Adw.ActionRow({title: escape(component.title), subtitle: escape(component.detail),
                activatable_widget: check});
            row.add_prefix(check);
            check.connect('toggled', () => {
                if (this._syncingComponents)
                    return;
                this._components = Setup.toggleComponent(this._components, component.id, check.active);
                this._syncComponentChecks();
            });
            this._componentChecks.set(component.id, check);
            this._componentsGroup.add(row);
        }
        page.add(this._componentsGroup);

        this._accessGroup = new Adw.PreferencesGroup({title: _('Acceso al panel MyDGX'), visible: false});
        this._dashboardPassword = new Adw.PasswordEntryRow({title: _('Contraseña del panel')});
        this._dashboardPasswordRepeat = new Adw.PasswordEntryRow({title: _('Repite la contraseña del panel')});
        this._apiKey = new Adw.PasswordEntryRow({title: _('Clave API (opcional)')});
        this._apiKeyRepeat = new Adw.PasswordEntryRow({title: _('Repite la clave API')});
        for (const row of [this._dashboardPassword, this._dashboardPasswordRepeat, this._apiKey, this._apiKeyRepeat])
            this._accessGroup.add(row);
        page.add(this._accessGroup);

        this._sparkLanguageGroup = new Adw.PreferencesGroup({
            title: _('Idioma del Spark'),
            description: _('Idioma por defecto del panel, esta extensión, Open WebUI, el OCR de documentos y la lectura en voz alta. Cada usuario puede elegir otro, y se cambia en Configuración del panel.'),
            visible: false,
        });
        this._sparkLanguage = new Adw.ComboRow({
            title: _('Idioma'),
            model: Gtk.StringList.new(['Español', 'English']),
            selected: activeLanguage() === 'es' ? 0 : 1,
        });
        this._sparkLanguageGroup.add(this._sparkLanguage);
        page.add(this._sparkLanguageGroup);

        this._actionGroup = new Adw.PreferencesGroup();
        this._sudo = new Adw.PasswordEntryRow({
            title: _('Contraseña de administrador (sudo)'),
            visible: false,
        });
        this._actionGroup.add(this._sudo);
        this._installRow = new Adw.ActionRow({subtitle_lines: 3});
        this._installButton = new Gtk.Button({label: _('Instalar MyDGX'), valign: Gtk.Align.CENTER,
            css_classes: ['suggested-action']});
        this._reinstallButton = new Gtk.Button({label: _('Reinstalar'), valign: Gtk.Align.CENTER, visible: false});
        this._installButton.connect('clicked', () => this._install(false));
        this._reinstallButton.connect('clicked', () => this._install(true));
        this._installRow.add_suffix(this._reinstallButton);
        this._installRow.add_suffix(this._installButton);
        this._actionGroup.add(this._installRow);
        page.add(this._actionGroup);

        this._progressGroup = new Adw.PreferencesGroup({title: _('Instalación'), visible: false});
        this._bar = new Gtk.ProgressBar({show_text: true, margin_top: 6, margin_bottom: 6});
        this._progressGroup.add(this._bar);
        this._activity = new Adw.ActionRow({subtitle_lines: 3});
        this._logButton = new Gtk.Button({icon_name: 'text-x-generic-symbolic', valign: Gtk.Align.CENTER,
            css_classes: ['flat'], tooltip_text: _('Abrir registro')});
        this._logButton.connect('clicked', () => {
            if (this._job?.log)
                new Gtk.FileLauncher({file: Gio.File.new_for_path(this._job.log)}).launch(this._dialog.get_root(), null, null);
        });
        this._cancelButton = new Gtk.Button({label: _('Cancelar'), valign: Gtk.Align.CENTER, css_classes: ['destructive-action']});
        this._cancelButton.connect('clicked', () => Jobs.cancelJob().catch(() => {}));
        this._activity.add_suffix(this._logButton);
        this._activity.add_suffix(this._cancelButton);
        this._progressGroup.add(this._activity);
        this._phaseRows = Jobs.setupPhases().map(phase => {
            const row = new Adw.ActionRow({title: escape(phase.title)});
            row._icon = stepIcon('pending');
            row.add_prefix(row._icon);
            this._progressGroup.add(row);
            return row;
        });
        page.add(this._progressGroup);
        return page;
    }

    _prepareInstall() {
        const facts = this._facts;
        const device = Setup.factsDevice(facts);
        this._summaryRow.title = escape(`${device.brand} ${device.model}`);
        this._summaryRow.subtitle = escape([Setup.systemDescription(facts), facts.gpu, facts.hostname].filter(Boolean).join(' · '));
        if (this._summaryIcon)
            this._summaryRow.remove(this._summaryIcon);
        this._summaryIcon = deviceImage(this._extensionDir,
            {detectedDeviceModel: `${device.brand} ${device.model}`, detectedDeviceVariant: device.variant, kind: 'lan'}, 64);
        this._summaryRow.add_prefix(this._summaryIcon);
        const ready = facts.mydgxInstalled && facts.mydgxRunning;
        this._installRow.title = ready ? _('MyDGX ya está instalado y funcionando') : _('Instalar MyDGX');
        this._installRow.subtitle = ready
            ? _('El perfil ya está en Preferencias. MyDGX ya funciona en este Spark. Pulsa Conectar para empezar a usarlo, o Reinstalar para actualizarlo con la versión de esta app.')
            : _('El perfil ya está guardado en Preferencias. Ahora se instala el panel MyDGX en el equipo de arriba. La primera vez tarda entre 20 y 40 minutos. Puedes seguir usando el escritorio; no apagues el Spark.');
        this._installButton.label = ready ? _('Conectar este equipo') : _('Instalar MyDGX');
        this._reinstallButton.visible = ready;
        this._refreshTargetBanner();
        // Only a first install picks components: on a reinstall deploy.sh removes the unchecked ones.
        this._componentsGroup.visible = !facts.mydgxInstalled;
        this._sudo.visible = !facts.sudoWithoutPassword && !this._password.text;
        this._syncAccessGroup();
        this._sparkLanguageGroup.visible = !facts.languageSet && !ready;
        this._progressGroup.visible = false;
        this._actionGroup.visible = true;
    }

    _syncAccessGroup() {
        const facts = this._facts;
        this._dashboardPassword.visible = this._dashboardPasswordRepeat.visible = !facts.dashboardPasswordSet;
        this._apiKey.visible = this._apiKeyRepeat.visible = !facts.apiKeySet;
        this._accessGroup.visible = !facts.dashboardPasswordSet || !facts.apiKeySet;
        this._accessGroup.description = [
            !facts.dashboardPasswordSet ? _('El panel pedirá esta contraseña al entrar: entre 12 y 128 caracteres, sin espacios, comillas, \\, $ ni `.') : '',
            !facts.apiKeySet ? _('La clave API protege la API del panel; déjala vacía para generar una segura o escribe la tuya (32 a 256 letras, números, - o _).') : '',
        ].filter(Boolean).join(' ');
    }

    _dashboardAccess() {
        return {
            password: this._dashboardPassword.text,
            passwordRepeat: this._dashboardPasswordRepeat.text,
            apiKey: this._apiKey.text,
            apiKeyRepeat: this._apiKeyRepeat.text,
        };
    }

    _syncComponentChecks() {
        this._syncingComponents = true;
        for (const component of Setup.optionalComponents()) {
            const check = this._componentChecks.get(component.id);
            check.active = this._components.has(component.id);
            check.sensitive = !component.needsOpenWebUI || this._components.has('openwebui');
        }
        this._syncingComponents = false;
    }

    _install(reinstall) {
        const facts = this._facts;
        const linkOnly = !reinstall && facts.mydgxInstalled && facts.mydgxRunning;
        const needsSecret = !linkOnly && !facts.sudoWithoutPassword;
        const secret = this._password.text || this._sudo.text;
        if (needsSecret && !secret) {
            this._error(Setup.Errors.wrongSudoPassword().message);
            return;
        }
        const chosen = this._dashboardAccess();
        const accessProblem = linkOnly ? null : Setup.dashboardAccessProblem(facts, chosen);
        if (accessProblem) {
            this._error(accessProblem);
            return;
        }
        const access = linkOnly ? null : {
            password: facts.dashboardPasswordSet ? '' : chosen.password,
            apiKey: facts.apiKeySet ? '' : chosen.apiKey,
        };
        const profile = this._finalProfile();
        try {
            Config.validateConnection(profile);
            const components = facts.mydgxInstalled ? {} : {components: [...this._components]};
            const sparkLanguage = linkOnly || facts.languageSet ? {} : {sparkLanguage: this._sparkLanguage.selected === 0 ? 'es' : 'en'};
            Jobs.startJob(this._extensionDir, {kind: 'setup', profile, linkOnly, language: this._language(), ...components, ...sparkLanguage},
                needsSecret ? secret : '', access?.password || access?.apiKey ? access : null);
        } catch (error) {
            this._error(error.message);
            return;
        }
        this._forgetSecrets();
        this._monitorJob({kind: 'setup', state: 'running', progress: 0, phaseIndex: linkOnly ? 7 : 0,
            alias: profile.alias, profileID: profile.id, startedAt: Math.floor(Date.now() / 1000)});
    }

    _monitorJob(initial) {
        this._job = initial;
        this._actionGroup.visible = false;
        this._componentsGroup.visible = false;
        this._accessGroup.visible = false;
        this._progressGroup.visible = true;
        this._renderJob(initial);
        this._stopJobWatch?.();
        this._stopJobWatch = Jobs.watchJob(job => {
            if (job?.kind === 'setup')
                this._renderJob(job);
        });
        if (!this._ticker)
            this._ticker = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, 1, () => {
                this._renderElapsed();
                return GLib.SOURCE_CONTINUE;
            });
        this._syncButtons();
    }

    _renderElapsed() {
        if (!this._job?.startedAt || this._job.state !== 'running')
            return;
        const seconds = Math.max(0, Math.floor(Date.now() / 1000) - this._job.startedAt);
        this._activity.title = escape(`${this._job.phase || _('Preparando la instalación…')} · ${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`);
    }

    _renderJob(job) {
        this._job = job;
        const index = job.phaseIndex ?? 0;
        this._phaseRows.forEach((row, i) => {
            row.remove(row._icon);
            let state = i < index ? 'done' : (i === index ? 'running' : 'pending');
            if (job.state === 'done')
                state = 'done';
            else if (job.state === 'failed' && i === index)
                state = 'failed';
            row._icon = stepIcon(state);
            row.add_prefix(row._icon);
        });
        this._bar.fraction = Math.max(0, Math.min(1, job.progress ?? 0));
        this._bar.text = `${Math.round((job.progress ?? 0) * 100)}%`;
        this._activity.subtitle = escape(job.error ?? job.detail ?? '');
        this._cancelButton.visible = job.state === 'running';
        this._logButton.visible = Boolean(job.log);
        this._renderElapsed();
        if (job.state === 'done') {
            this._activity.title = escape(_('Instalación completada'));
            this._finish(job);
        } else if (job.state === 'failed' || job.state === 'cancelled') {
            this._activity.title = escape(job.state === 'failed' ? _('La instalación se detuvo') : _('Operación cancelada.'));
            this._error(job.error);
            if (this._facts) {
                this._actionGroup.visible = true;
                this._componentsGroup.visible = !this._facts.mydgxInstalled;
                this._syncAccessGroup();
                this._installButton.label = _('Reintentar');
            }
        }
        this._syncButtons();
    }

    _finish(job) {
        this._stopJobWatch?.();
        this._stopJobWatch = null;
        let profile = null;
        try {
            profile = Config.loadConfig().connections.find(c => c.id === job.profileID) ?? null;
        } catch {
            profile = null;
        }
        this._doneProfile = profile;
        this._doneTitle.label = fmt(_('MyDGX está listo en %s'), job.alias ?? '');
        this._doneDashboard.visible = Boolean(profile);
        this._show('done');
    }

    // ---- step 4 · done ----------------------------------------------------------------------

    _buildDone() {
        const box = new Gtk.Box({orientation: Gtk.Orientation.VERTICAL, spacing: 12, valign: Gtk.Align.CENTER,
            halign: Gtk.Align.CENTER, margin_top: 24, margin_bottom: 24});
        box.append(new Gtk.Image({icon_name: 'emblem-ok-symbolic', pixel_size: 72, css_classes: ['success']}));
        this._doneTitle = new Gtk.Label({css_classes: ['title-2'], wrap: true, justify: Gtk.Justification.CENTER});
        box.append(this._doneTitle);
        box.append(new Gtk.Label({
            label: _('El perfil se ha guardado como equipo activo. MyDGX Tray abre el túnel seguro y se conecta en unos segundos.'),
            wrap: true, justify: Gtk.Justification.CENTER, css_classes: ['dim-label'], max_width_chars: 60,
        }));
        this._doneDashboard = new Gtk.Button({label: _('Abrir Dashboard'), halign: Gtk.Align.CENTER,
            css_classes: ['pill', 'suggested-action']});
        this._doneDashboard.connect('clicked', () => {
            if (this._doneProfile)
                launchURI(this._dialog.get_root(), Config.dashboardURL(this._doneProfile));
        });
        box.append(this._doneDashboard);
        return box;
    }

    _forgetSecrets() {
        for (const row of [this._password, this._sudo, this._passphrase,
            this._dashboardPassword, this._dashboardPasswordRepeat, this._apiKey, this._apiKeyRepeat]) {
            if (row)
                row.text = '';
        }
    }
}

// ---- network import ---------------------------------------------------------------------------

export class NetworkImportDialog {
    constructor({parent, config, onImport, toast}) {
        this._parent = parent;
        this._config = config;
        this._onImport = onImport;
        this._toast = toast;
        this._dialog = new Adw.Dialog({title: _('Buscar DGX en la red local'), content_width: 560, content_height: 560});
        const toolbar = new Adw.ToolbarView();
        const header = new Adw.HeaderBar();
        this._again = new Gtk.Button({icon_name: 'view-refresh-symbolic', tooltip_text: _('Buscar de nuevo')});
        this._again.connect('clicked', () => this._run());
        header.pack_start(this._again);
        toolbar.add_top_bar(header);
        const page = new Adw.PreferencesPage();
        this._group = new Adw.PreferencesGroup({
            description: _('Añade los DGX que anuncian SSH en la red y aceptan alguna de tus claves (~/.ssh o ~/.MyDGX/keys). Los que ya están configurados solo actualizan el puerto SSH.'),
        });
        this._spinner = new Gtk.Spinner({valign: Gtk.Align.CENTER});
        this._group.header_suffix = this._spinner;
        page.add(this._group);
        this._summary = new Adw.PreferencesGroup();
        page.add(this._summary);
        toolbar.content = page;
        this._dialog.child = toolbar;
        this._rows = new Map();
    }

    present() {
        this._dialog.present(this._parent);
        this._run();
    }

    _clear() {
        for (const row of this._rows.values())
            this._group.remove(row);
        this._rows.clear();
        if (this._summaryRow)
            this._summary.remove(this._summaryRow);
        this._summaryRow = null;
    }

    async _run() {
        if (this._running)
            return;
        this._running = true;
        this._again.sensitive = false;
        this._spinner.spinning = true;
        this._clear();
        try {
            if (!Setup.hasAvahi())
                throw new Error(_('Instala avahi-utils para buscar el Spark automáticamente, o escribe su dirección abajo.'));
            const devices = await Setup.discover();
            if (!devices.length)
                throw new Error(_('No se encontró ningún Spark todavía.'));
            for (const device of devices) {
                const row = new Adw.ActionRow({
                    title: escape(device.name),
                    subtitle: escape(`${device.connectionHost}:${device.port}`),
                    subtitle_lines: 2,
                });
                row._icon = stepIcon('pending');
                row.add_prefix(row._icon);
                this._group.add(row);
                this._rows.set(device.id, row);
            }
            const result = await Setup.importDevices(devices, this._config(), ({deviceID, stage, detail}) => {
                const row = this._rows.get(deviceID);
                if (!row)
                    return;
                const device = devices.find(d => d.id === deviceID);
                row.subtitle = escape(`${device.connectionHost}:${device.port} · ${detail}`);
                row.remove(row._icon);
                const state = {added: 'done', existing: 'skipped', unverified: 'failed'}[stage] ?? 'running';
                row._icon = stepIcon(state);
                row.add_prefix(row._icon);
            });
            if (result.added.length || result.existing.length)
                this._onImport(result.config);
            this._summaryRow = new Adw.ActionRow({
                title: fmt(_('%d añadidos · %d ya configurados · %d sin clave válida'),
                    result.added.length, result.existing.length, result.unverified.length),
            });
            this._summary.add(this._summaryRow);
        } catch (error) {
            this._summaryRow = new Adw.ActionRow({title: escape(error.message), subtitle_lines: 3});
            this._summary.add(this._summaryRow);
        }
        this._spinner.spinning = false;
        this._again.sensitive = true;
        this._running = false;
    }
}
