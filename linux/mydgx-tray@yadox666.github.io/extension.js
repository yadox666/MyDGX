import Clutter from 'gi://Clutter';
import GObject from 'gi://GObject';
import Gio from 'gi://Gio';
import St from 'gi://St';

import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as MessageTray from 'resource:///org/gnome/shell/ui/messageTray.js';
import * as PanelMenu from 'resource:///org/gnome/shell/ui/panelMenu.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';
import * as ShellConfig from 'resource:///org/gnome/shell/misc/config.js';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

import * as Config from './lib/config.js';
import * as Dialogs from './lib/dialogs.js';
import * as Doctor from './lib/doctor.js';
import * as Jobs from './lib/jobs.js';
import * as Updater from './lib/updater.js';
import {_, fmt, formatBytes, formatGB, setGettext, setLanguage} from './lib/i18n.js';
import {
    CODING_AGENTS, TrayModel, isProfileReadOnly, profileAvailabilitySuffix, profilePlanFailure,
    profileSize, quickModelLabel,
} from './lib/model.js';

const SHELL_MAJOR = Number.parseInt(ShellConfig.PACKAGE_VERSION, 10);
const BAR_WIDTH = 300;

function verticalBox(params) {
    const box = new St.BoxLayout(params);
    if (SHELL_MAJOR >= 48)
        box.orientation = Clutter.Orientation.VERTICAL;
    else
        box.vertical = true;
    return box;
}

function run(promise) {
    Promise.resolve(promise).catch(error => console.error(`MyDGX: ${error?.message ?? error}`));
}

const HeaderItem = GObject.registerClass(
class MyDGXHeaderItem extends PopupMenu.PopupBaseMenuItem {
    _init() {
        super._init({reactive: false, can_focus: false, style_class: 'mydgx-header'});
        const box = verticalBox({x_expand: true, style_class: 'mydgx-header-box'});
        this._title = new St.Label({style_class: 'mydgx-header-title'});
        this._memory = new St.Label({style_class: 'mydgx-header-memory'});
        this._bar = new St.Widget({
            style_class: 'mydgx-bar',
            layout_manager: new Clutter.BinLayout(),
            width: BAR_WIDTH,
        });
        this._fill = new St.Widget({style_class: 'mydgx-bar-fill', x_align: Clutter.ActorAlign.START, y_expand: true});
        this._bar.add_child(this._fill);
        this._error = new St.Label({style_class: 'mydgx-header-error', visible: false});
        this._error.clutter_text.line_wrap = true;
        box.add_child(this._title);
        box.add_child(this._memory);
        box.add_child(this._bar);
        box.add_child(this._error);
        this.add_child(box);
    }

    update(model) {
        const status = model.overview ? model.statusMessage : `(${model.statusMessage})`;
        this._title.text = `${model.connection.alias} · ${status}`;
        const metrics = model.overview?.metrics;
        if (metrics) {
            this._memory.text = fmt(_('RAM libre: %s / %s'), formatBytes(model.freeMemoryBytes),
                formatBytes(metrics.memory_total));
            const used = Math.max(0, Math.min(100, Number(metrics.memory_percent ?? 0)));
            const scale = St.ThemeContext.get_for_stage(global.stage).scale_factor;
            this._fill.width = Math.round(BAR_WIDTH * scale * used / 100);
            this._fill.style_class = `mydgx-bar-fill${used >= 90 ? ' mydgx-bar-critical' : (used >= 75 ? ' mydgx-bar-warning' : '')}`;
            this._bar.visible = true;
        } else {
            this._memory.text = _('RAM libre: —');
            this._bar.visible = false;
        }
        this._error.text = model.lastError ?? '';
        this._error.visible = Boolean(model.lastError);
    }
});

const ProgressItem = GObject.registerClass(
class MyDGXProgressItem extends PopupMenu.PopupBaseMenuItem {
    _init(percent) {
        super._init({reactive: false, can_focus: false, style_class: 'mydgx-progress-item'});
        const bar = new St.Widget({style_class: 'mydgx-bar', layout_manager: new Clutter.BinLayout(), width: BAR_WIDTH});
        const scale = St.ThemeContext.get_for_stage(global.stage).scale_factor;
        const fill = new St.Widget({
            style_class: 'mydgx-bar-fill mydgx-bar-benchmark',
            x_align: Clutter.ActorAlign.START,
            y_expand: true,
            width: Math.round(BAR_WIDTH * scale * Math.max(0, Math.min(100, percent)) / 100),
        });
        bar.add_child(fill);
        this.add_child(bar);
    }
});

const MyDGXIndicator = GObject.registerClass(
class MyDGXIndicator extends PanelMenu.Button {
    _init(extension, model, gicon) {
        super._init(0.5, 'MyDGX', false);
        this._extension = extension;
        this._model = model;
        this._nvidiaGicon = gicon;
        this._avatarKey = '';

        const box = new St.BoxLayout({style_class: 'panel-status-menu-box mydgx-panel'});
        this._iconBin = new St.Widget({layout_manager: new Clutter.BinLayout(), y_align: Clutter.ActorAlign.CENTER});
        this._icon = new St.Icon({gicon, style_class: 'system-status-icon mydgx-panel-icon'});
        this._iconBin.add_child(this._icon);
        this._dot = new St.Widget({
            style_class: 'mydgx-dot mydgx-dot-off',
            x_align: Clutter.ActorAlign.END,
            y_align: Clutter.ActorAlign.END,
        });
        this._iconBin.add_child(this._dot);
        this._label = new St.Label({text: 'MyDGX', y_align: Clutter.ActorAlign.CENTER, style_class: 'mydgx-panel-label'});
        box.add_child(this._iconBin);
        box.add_child(this._label);
        this.add_child(box);

        this._header = null;
        this._dirty = true;
        this.menu.connect('open-state-changed', (_menu, open) => {
            if (!open && this._dirty)
                this._rebuild();
        });
        this._onChanged = model.connectChanged(() => this._sync());
        this._sync();
    }

    destroy() {
        this._model.disconnectChanged(this._onChanged);
        super.destroy();
    }

    _avatarGicon(avatarId) {
        if (!avatarId)
            return null;
        try {
            const file = this._extension.dir.get_child('icons').get_child('avatars').get_child(`${avatarId}.svg`);
            if (!file.query_exists(null))
                return null;
            return Gio.FileIcon.new(file);
        } catch {
            return null;
        }
    }

    _applyAvatarIcon() {
        const instance = this._model.overview?.host?.instance;
        const connected = Boolean(this._model.overview);
        const avatarId = connected ? (instance?.avatar || '') : '';
        const key = connected ? avatarId || 'default' : 'nvidia';
        if (key === this._avatarKey)
            return;
        this._avatarKey = key;
        this._icon.gicon = this._avatarGicon(avatarId) || this._nvidiaGicon;
    }

    _sync() {
        const model = this._model;
        this._applyAvatarIcon();
        this._label.text = model.panelLabel;
        this._label.visible = model.settings.showPanelLabel !== false;
        this._dot.style_class = `mydgx-dot mydgx-dot-${model.statusLevel}`;
        const identity = model.overview?.host?.instance?.display_name
            || model.overview?.host?.instance?.alias
            || model.overview?.host?.hostname
            || 'MyDGX';
        this.accessible_name = `${identity}, ${model.panelLabel}`;
        // Rebuilding an open menu moves items under the pointer: refresh the header only.
        if (this.menu.isOpen) {
            this._header?.update(model);
            this._dirty = true;
        } else {
            this._rebuild();
        }
    }

    _info(menu, text, styleClass = '') {
        const item = new PopupMenu.PopupMenuItem(text, {
            reactive: false,
            can_focus: false,
            style_class: `mydgx-info ${styleClass}`.trim(),
        });
        menu.addMenuItem(item);
        return item;
    }

    _action(menu, text, iconName, callback, sensitive = true) {
        const item = new PopupMenu.PopupImageMenuItem(text, iconName);
        item.connect('activate', () => run(callback()));
        item.setSensitive(sensitive);
        menu.addMenuItem(item);
        return item;
    }

    _submenu(text, iconName, sensitive = true) {
        const item = new PopupMenu.PopupSubMenuMenuItem(text, true);
        item.icon.icon_name = iconName;
        item.setSensitive(sensitive);
        this.menu.addMenuItem(item);
        return item;
    }

    _separator() {
        this.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
    }

    _rebuild() {
        const model = this._model;
        const connection = model.connection;
        this.menu.removeAll();
        this._dirty = false;

        this._header = new HeaderItem();
        this._header.update(model);
        this.menu.addMenuItem(this._header);

        if (model.needsSetup) {
            this._separator();
            this._action(this.menu, _('Asistente de instalación Spark…'), 'tools-check-spelling-symbolic',
                () => this._openPreferences('wizard'));
        }

        const issue = model.connectionIssue;
        if (issue && !model.needsSetup) {
            this._separator();
            this._info(this.menu, Doctor.issueTitle(issue), 'mydgx-header-error');
            this._action(this.menu, Doctor.issueAction(issue), 'preferences-system-symbolic',
                () => this._resolveIssue(issue), !model.operationInProgress);
        }

        const job = model.job;
        if (job?.state === 'running') {
            this._separator();
            this._action(this.menu, `${Jobs.title(job.kind)} · ${job.alias}`, 'emblem-synchronizing-symbolic',
                () => this._openPreferences(job.kind === 'setup' ? 'wizard' : null));
            this.menu.addMenuItem(new ProgressItem(Math.round((job.progress ?? 0) * 100)));
            this._info(this.menu, `${job.phase ?? ''} · ${Math.round((job.progress ?? 0) * 100)}%`);
        }

        const suite = model.benchmarkSuite;
        if (suite) {
            this._separator();
            this._action(this.menu, suite.status === 'restoring'
                ? _('Restaurando estado anterior')
                : _('Ejecutando benchmarks'), 'emblem-synchronizing-symbolic', () => {}, false);
            this.menu.addMenuItem(new ProgressItem(Number(suite.progress ?? 0)));
            this._info(this.menu, `${fmt(_('%d/%d modelos'), suite.completed_models ?? 0, suite.total_models ?? 0)} · ${Math.round(suite.progress ?? 0)}%`);
            if (suite.message)
                this._info(this.menu, suite.message);
            this._info(this.menu, _('Los modelos y perfiles anteriores se restaurarán al terminar.'), 'mydgx-dim');
            this._separator();
        }

        if (model.connections.length > 1) {
            const devices = this._submenu(_('Cambiar equipo'), 'network-server-symbolic', !model.blocksDeviceSwitch);
            for (const c of model.connections) {
                const availability = model.connectionAvailability.get(c.id);
                const active = c.id === model.config.activeConnectionID;
                const enabled = Config.isEnabled(c);
                let state = availability ? _('Online') : _('Offline');
                let icon = availability ? 'emblem-ok-symbolic' : 'window-close-symbolic';
                if (!enabled) {
                    state = _('Desactivado');
                    icon = 'media-playback-pause-symbolic';
                } else if (availability === undefined) {
                    state = _('Comprobando');
                    icon = 'content-loading-symbolic';
                }
                this._action(devices.menu, `${active ? '✓ ' : ''}${c.alias} · ${state}`, icon,
                    () => model.activateConnection(c.id), enabled);
            }
        }

        if (!model.tunnelRunning) {
            this._action(this.menu,
                connection.tunnel.enabled ? _('Iniciar conexión y túnel') : _('Conectar'),
                'network-wired-symbolic', () => model.startConnection(), model.canToggleConnection);
        }

        const canDisconnect = model.tunnelRunning && model.canToggleConnection;
        const power = this._submenu(_('Apagar equipo'), 'system-shutdown-symbolic',
            model.canShutdown || canDisconnect);
        if (model.tunnelRunning) {
            this._action(power.menu, _('Detener conexión y túnel'), 'network-offline-symbolic',
                () => model.stopManagedTunnel(), canDisconnect);
            power.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
        }
        this._action(power.menu, _('Apagar…'), 'system-shutdown-symbolic', () => this._confirmShutdown(),
            model.canShutdown);
        this._action(power.menu, _('Reiniciar…'), 'system-reboot-symbolic', () => this._confirmReboot(),
            model.canShutdown);

        this._separator();
        this._buildProfiles();
        this._separator();
        this._buildLinks();
        this._separator();

        this._action(this.menu, _('Actualizar ahora'), 'view-refresh-symbolic', () => model.requestRefresh());
        if (model.updateRelease) {
            this._action(this.menu, fmt(_('Actualización del tray: %s…'), model.updateRelease.version),
                'software-update-available-symbolic', () => this._openPreferences('general'));
        }
        if (Jobs.canUpdateSpark(model.connection, this._extension.dir.get_path())) {
            const githubVersion = model.updateRelease?.version
                || Updater.readState()?.release?.version
                || null;
            const labelVersion = githubVersion
                || Jobs.versionFromStamp(Jobs.stagedSourceStamp())
                || Jobs.bundledSourceVersion(this._extension.dir.get_path())
                || '';
            this._action(this.menu,
                labelVersion ? fmt(_('Actualizar MyDGX a %s…'), labelVersion) : _('Actualizar MyDGX…'),
                'folder-download-symbolic', () => this._confirmUpdateSpark(),
                !model.operationInProgress && !model.jobRunning);
        }
        this._action(this.menu, _('Preferencias…'), 'preferences-system-symbolic',
            () => this._openPreferences(null));
    }

    async _confirmUpdateSpark() {
        const model = this._model;
        const profile = model.connection;
        const ext = this._extension.dir.get_path();
        if (!(await Dialogs.confirm({
            title: fmt(_('¿Actualizar MyDGX en %s?'), profile.alias),
            body: _('Se descargará la última release tray-v* de GitHub, se verificará el SHA-256 y se desplegará en el Spark sin abrir Terminal. Se conservan .env, datos, modelos y credenciales.'),
            confirmLabel: _('Actualizar MyDGX'),
        })))
            return;
        this._model.statusMessage = _('Consultando GitHub…');
        this._sync();
        try {
            const trayVersion = this._extension.metadata['version-name'] ?? '0';
            const checked = await Updater.check(trayVersion);
            const release = checked.release;
            if (!release)
                throw new Error(_('No hay una release tray-v* verificable en GitHub.'));
            Updater.writeState({release, current: trayVersion});
            const deployed = Jobs.versionFromStamp(profile.deployment.lastDeployedBundleStamp);
            if (deployed && Updater.compareVersions(release.version, deployed) <= 0
                && !Jobs.sparkUpdatePending(profile, ext, null)) {
                this._model.statusMessage = fmt(_('MyDGX ya está en %s.'), release.version);
                this._sync();
                await Dialogs.alert({
                    title: _('MyDGX al día'),
                    body: fmt(_('El Spark ya tiene MyDGX %s (última release publicada).'), release.version),
                });
                return;
            }
            this._model.statusMessage = fmt(_('Descargando y verificando MyDGX %s…'), release.version);
            this._sync();
            const staged = await Updater.stageMyDGX(release, trayVersion, () => {});
            Jobs.startJob(ext, {
                kind: 'deploy',
                alias: profile.alias,
                profile,
                language: model.settings?.language,
                preferStaged: true,
                bundleStamp: staged.stamp,
            });
            this._model.statusMessage = _('Actualización de MyDGX iniciada; consulta el progreso en Despliegue.');
            this._sync();
        } catch (error) {
            this._model.statusMessage = _('No se pudo actualizar MyDGX');
            this._model.lastError = error.message;
            this._sync();
            await Dialogs.alert({title: _('No se pudo actualizar MyDGX'), body: error.message});
        }
    }

    _openPreferences(page) {
        if (page) {
            try {
                Config.requestPrefsPage(page);
            } catch {
                // Preferences opens on its first page.
            }
        }
        this._extension.openPreferences();
    }

    _buildProfiles() {
        const model = this._model;
        this._info(this.menu, `${fmt(_('Perfiles cargados: %d/2'), model.runningUserProfileCount)} · ${fmt(_('%d modelo(s)'), model.runtime?.running_models ?? 0)}`);

        for (const profile of model.runningProfiles.filter(p => p.id === 'mydgx-quick')) {
            for (const quick of profile.models ?? []) {
                const label = quickModelLabel(quick);
                this._info(this.menu, fmt(_('%s · encendido desde Modelos'), label));
                this._action(this.menu, fmt(_('Apagar %s'), label), 'system-shutdown-symbolic',
                    () => this._confirmStopQuickModel(quick), model.canManageProfiles);
            }
        }

        for (const profile of model.runningProfiles.filter(p => p.id !== 'mydgx-quick')) {
            const isDefault = profile.active === 1 ? ` · ${_('predeterminado')}` : '';
            this._info(this.menu, `${profile.name}${isDefault} · ${profileSize(profile)}`, 'mydgx-strong');
            if (isProfileReadOnly(profile) && profile.model_labels?.length)
                this._info(this.menu, `   ${profile.model_labels.join(' · ')}`, 'mydgx-dim');
            this._action(this.menu, fmt(_('Detener %s'), profile.name), 'media-playback-stop-symbolic',
                () => this._confirmStopProfile(profile), model.canManageProfiles);
        }

        if (model.pendingProfileName) {
            this._info(this.menu, `${model.pendingProfileName} · ${model.machineActivity ?? _('Preparando perfil…')}`, 'mydgx-busy');
        } else if (model.machineActivity && model.machineActivityIsError) {
            this._info(this.menu, model.machineActivity, 'mydgx-error');
        } else if (model.runningProfiles.length === 0) {
            this._info(this.menu, model.machineActivity ?? _('Ningún perfil cargado'), 'mydgx-dim');
        }

        const startable = model.profiles.filter(p => p.id !== 'mydgx-quick');
        const start = this._submenu(_('Arrancar otro perfil'), 'view-list-symbolic',
            startable.length > 0 && model.canManageProfiles);
        for (const profile of startable) {
            const running = model.isProfileRunning(profile);
            const suffix = profileAvailabilitySuffix(profile);
            let text;
            let icon;
            if (running) {
                text = fmt(_('%s · cargado · %s'), profile.name, profileSize(profile)) + suffix;
                icon = profile.active === 1 ? 'emblem-ok-symbolic' : 'media-record-symbolic';
            } else if (profile.active === 1) {
                text = fmt(_('%s · predeterminado · %s'), profile.name, profileSize(profile)) + suffix;
                icon = 'object-select-symbolic';
            } else {
                text = `${profile.name} · ${profileSize(profile)}${suffix}`;
                icon = 'media-playback-start-symbolic';
            }
            const sensitive = model.canManageProfiles && !running &&
                !(!isProfileReadOnly(profile) && model.runningUserProfileCount >= 2) &&
                profile.runtime_plan?.fits !== false;
            this._action(start.menu, text, icon, () => this._preflightAndConfirmProfile(profile), sensitive);
        }
    }

    _buildLinks() {
        const model = this._model;
        this._action(this.menu, _('Abrir Dashboard'), 'web-browser-symbolic',
            () => model.openDashboard(), model.canOpenDashboard);
        if (model.overview?.dashboard_password_claimed !== true) {
            this._action(this.menu, _('Copiar contraseña del dashboard'), 'dialog-password-symbolic',
                () => model.copyDashboardPassword(), model.canCopyDashboardPassword);
        }
        this._action(this.menu, _('Abrir Open WebUI'), 'user-available-symbolic',
            () => model.openOpenWebUI(), model.canUseAPI);
        this._action(this.menu, _('Abrir ComfyUI'), 'applications-graphics-symbolic',
            () => model.openComfyUI(), model.canUseAPI);
        for (const app of model.webApps) {
            const validPort = app.port >= 1024 && app.port <= 65535;
            this._action(this.menu, fmt(_('Abrir %s'), app.alias), 'web-browser-symbolic',
                () => model.openWebApp(app), model.canUseAPI && app.state === 'running' && validPort);
        }
        this._action(this.menu, _('Abrir Terminal SSH'), 'utilities-terminal-symbolic',
            () => model.openSSH(), model.canUseSSH);

        const blocked = model.codingAgentBlockReason;
        const agents = this._submenu(blocked ? _('Agentes de código · sin modelo adecuado') : _('Agentes de código'),
            'applications-engineering-symbolic', model.canUseCodingAgents);
        if (blocked) {
            const reason = this._info(agents.menu, blocked, 'mydgx-dim mydgx-wrap');
            reason.label.clutter_text.line_wrap = true;
            agents.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
        }
        for (const agent of CODING_AGENTS) {
            this._action(agents.menu, agent.title, 'applications-engineering-symbolic',
                () => run(this._startCodingAgent(agent)), !blocked);
        }
    }

    async _startCodingAgent(agent) {
        const skills = await this._model.codingSkillCatalog();
        const choice = await Dialogs.pickCodingSession({agent, skills});
        if (choice)
            await this._model.openCodingAgent(agent, choice);
    }

    async _confirmStopProfile(profile) {
        if (await Dialogs.confirm({
            title: fmt(_('¿Detener %s?'), profile.name),
            body: _('Se descargarán sus modelos y se parará su app si tiene una. No volverá a arrancar en el próximo inicio.'),
            confirmLabel: _('Detener perfil'),
        }))
            await this._model.stopProfile(profile);
    }

    async _confirmStopQuickModel(quick) {
        const label = quickModelLabel(quick);
        if (await Dialogs.confirm({
            title: fmt(_('¿Apagar %s?'), label),
            body: _('Se quitará del perfil Quick y liberará su memoria.'),
            confirmLabel: _('Apagar modelo'),
        }))
            await this._model.stopQuickModel(quick);
    }

    async _resolveIssue(issue) {
        const model = this._model;
        switch (issue.kind) {
        case Doctor.Issue.HOST_KEY_CHANGED: {
            const saved = issue.trusted?.length ? issue.trusted.join('\n') : '—';
            if (await Dialogs.confirm({
                title: Doctor.issueTitle(issue),
                body: `${Doctor.issueDetail(issue)}\n\n${fmt(_('Huella guardada:\n%s\n\nHuella nueva:\n%s\n\nPara comprobarla, ejecuta en el propio Spark (pantalla o consola):\nssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub'), saved, issue.offered)}`,
                confirmLabel: _('Confiar en la nueva identidad'),
            }))
                await model.trustNewHostKey();
            break;
        }
        case Doctor.Issue.KEY_REJECTED: {
            const password = await Dialogs.promptPassword({
                title: Doctor.issueTitle(issue),
                body: `${Doctor.issueDetail(issue)}\n\n${fmt(_('Contraseña de %s en %s:'), model.connection.ssh.user, issue.host)}`,
                confirmLabel: _('Autorizar'),
            });
            if (password)
                await model.reauthorize(password);
            break;
        }
        case Doctor.Issue.NOT_FOUND:
            if (!(await model.searchForSpark()))
                this._openPreferences('wizard');
            break;
        case Doctor.Issue.CERTIFICATE:
            if (!model.useSSHTunnel())
                this._openPreferences(null);
            break;
        default:
            this._openPreferences('wizard');
        }
    }

    async _confirmShutdown() {
        if (await Dialogs.confirm({
            title: fmt(_('¿Apagar %s?'), this._model.connection.alias),
            body: _('Se detendrán los modelos y servicios del equipo. La aplicación comprobará después que el apagado se haya completado. ¿Está seguro de que desea continuar?'),
            confirmLabel: _('Apagar equipo'),
        }))
            await this._model.shutdown();
    }

    async _confirmReboot() {
        if (await Dialogs.confirm({
            title: fmt(_('¿Reiniciar %s?'), this._model.connection.alias),
            body: _('Se detendrán los modelos y servicios del equipo y se reiniciará. Si la GPU está caliente o bajo carga, primero espera el enfriamiento (hasta unos minutos) para reducir el riesgo de latch en GB10. Luego la aplicación esperará a que vuelva a responder y reconectará el túnel. ¿Está seguro de que desea continuar?'),
            confirmLabel: _('Reiniciar equipo'),
        }))
            await this._model.reboot();
    }

    async _preflightAndConfirmProfile(profile) {
        const model = this._model;
        let plan;
        try {
            plan = await model.profileRuntimePlan(profile);
        } catch (error) {
            await this._showProfileError(error.message);
            return;
        }
        if (!plan.fits) {
            await this._showProfileError(profilePlanFailure(plan));
            return;
        }
        const current = model.runningProfiles.length;
        const currentMessage = current === 0
            ? _('No hay perfiles cargados.')
            : fmt(_('Los %d perfil(es) cargados seguirán funcionando.'), current);
        const defaultMessage = isProfileReadOnly(profile)
            ? ''
            : _('Este perfil será el predeterminado para el próximo arranque. ');
        const body = fmt(_('%s\n\nMemoria adicional: %s\nMemoria total prevista: %s de %s\nReserva del sistema: %s\nModelos compartidos: %d\n\n%sLa aplicación mostrará y supervisará la descarga y la carga, que pueden tardar más de 15 minutos. ¿Está seguro de que desea continuar?'),
            currentMessage, formatGB(plan.incremental_mb), formatGB(plan.required_mb), formatGB(plan.capacity_mb),
            formatGB(plan.reserve_mb), plan.shared_models ?? 0, defaultMessage);
        if (await Dialogs.confirm({
            title: fmt(_('¿Arrancar %s?'), profile.name),
            body,
            confirmLabel: _('Arrancar perfil'),
        }))
            await model.activateAndStart(profile);
    }

    async _showProfileError(message) {
        this._model.lastError = message;
        this._sync();
        await Dialogs.alert({title: _('No se puede arrancar el perfil'), body: message});
    }
});

export default class MyDGXExtension extends Extension {
    enable() {
        setGettext(text => this.gettext(text));
        this._gicon = Gio.FileIcon.new(this.dir.get_child('icons').get_child('nvidia.png'));
        this._source = null;
        this._model = new TrayModel({
            version: this.metadata['version-name'] ?? '0',
            extensionDir: this.path,
            applyLanguage: (language, sparkLanguage) => setLanguage(language, this.path, sparkLanguage),
            notify: (title, body) => this._notify(title, body),
            launchURI: uri => Gio.AppInfo.launch_default_for_uri(uri, global.create_app_launch_context(0, -1)),
            clipboard: {
                set: text => St.Clipboard.get_default().set_text(St.ClipboardType.CLIPBOARD, text),
                clearIf: text => St.Clipboard.get_default().get_text(St.ClipboardType.CLIPBOARD, (_clipboard, current) => {
                    if (current === text)
                        St.Clipboard.get_default().set_text(St.ClipboardType.CLIPBOARD, '');
                }),
            },
        });
        this._indicator = new MyDGXIndicator(this, this._model, this._gicon);
        Main.panel.addToStatusArea(this.uuid, this._indicator);
        this._model.start();
    }

    disable() {
        Dialogs.closeAll();
        this._model?.destroy();
        this._model = null;
        this._indicator?.destroy();
        this._indicator = null;
        this._source?.destroy();
        this._source = null;
        this._gicon = null;
    }

    _notify(title, body) {
        try {
            if (!this._source) {
                this._source = new MessageTray.Source({title: 'MyDGX', icon: this._gicon});
                this._source.connect('destroy', () => {
                    this._source = null;
                });
                Main.messageTray.add(this._source);
            }
            this._source.addNotification(new MessageTray.Notification({source: this._source, title, body}));
        } catch {
            Main.notify(title, body);
        }
    }
}
