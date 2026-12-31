import GLib from 'gi://GLib';
import Gio from 'gi://Gio';

import * as Config from './config.js';
import {MyDGXClient, abortProbes, getJSON, httpReachable} from './api.js';
import {readApiKey, writeApiKey} from './credentials.js';
import * as Doctor from './doctor.js';
import * as Jobs from './jobs.js';
import * as Setup from './setup.js';
import * as Ssh from './ssh.js';
import {launchScript} from './terminal.js';
import * as Updater from './updater.js';
import {_, fmt, formatGB} from './i18n.js';
import {killAll, shellQuote, sleep, spawnDetached, waitForExit, wakeAll} from './process.js';

const State = {
    CONNECTED: 'connected',
    DISCONNECTED: 'disconnected',
    UNDEPLOYED: 'undeployed',
    POWERED_OFF: 'poweredOff',
    SATURATED: 'saturated',
    UNRESPONSIVE: 'unresponsive',
};

const Phase = {
    QUEUED: 'queued',
    CHECKING: 'checking',
    DOWNLOADING: 'downloading',
    INSTALLING: 'installing',
    LOADING: 'loading',
    MODEL_LOADED: 'modelLoaded',
    PROFILE_LOADED: 'profileLoaded',
    FAILED: 'failed',
};

/** Mirrors the launchers' MYDGX_AGENT_MIN_CONTEXT: prompt and tools take ~16k tokens. */
export const CODING_AGENT_MIN_CONTEXT = 32768;
export const CODING_AGENTS = [
    {id: 'claude', title: 'Claude Code'},
    {id: 'opencode', title: 'OpenCode'},
];

const API_KEY_CACHE_SECONDS = 60;
const KEY_IMPORT_RETRY_SECONDS = 60;

export function userProfileCount(ids) {
    return (ids ?? []).filter(id => !Config.MANAGED_PROFILE_IDS.has(id)).length;
}

export function quickModelLabel(model) {
    const ref = model.model_ref ?? '';
    const last = ref.split('/').pop() ?? ref;
    const trimmed = last.replace(/[-_.]gguf$/i, '');
    return trimmed || model.name || ref;
}

export function exceedsLLMLimit(plan) {
    if (Number.isInteger(plan.llm_slots) && Number.isInteger(plan.max_llm_slots))
        return plan.llm_slots > plan.max_llm_slots;
    return userProfileCount(plan.profile_ids) > 2;
}

export function profileSize(profile) {
    const mb = profile.memory_plan?.required_mb;
    return Number.isFinite(mb) ? formatGB(mb) : '—';
}

export function isProfileReadOnly(profile) {
    return profile.read_only ?? Config.MANAGED_PROFILE_IDS.has(profile.id);
}

export function profileAvailabilitySuffix(profile) {
    const plan = profile.runtime_plan;
    if (!plan || plan.fits !== false)
        return '';
    const aliases = plan.alias_conflicts ?? [];
    const ports = plan.port_conflicts ?? [];
    if (exceedsLLMLimit(plan))
        return ` · ${fmt(_('límite de %d perfiles o Quick'), plan.max_llm_slots ?? 2)}`;
    if (aliases.length && ports.length)
        return ` · ${_('alias y puerto en uso')}`;
    if (aliases.length)
        return ` · ${_('alias en uso')}`;
    if (ports.length)
        return ` · ${fmt(_('puerto %s ocupado'), ports[0])}`;
    if (plan.required_mb > plan.capacity_mb)
        return ` · ${fmt(_('total %s > %s'), formatGB(plan.required_mb), formatGB(plan.capacity_mb))}`;
    if (plan.incremental_mb + plan.reserve_mb > plan.available_mb)
        return ` · ${fmt(_('necesita %s + %s reserva'), formatGB(plan.incremental_mb), formatGB(plan.reserve_mb))}`;
    return ` · ${_('no disponible')}`;
}

export function profilePlanFailure(plan) {
    const aliases = plan.alias_conflicts ?? [];
    const ports = plan.port_conflicts ?? [];
    if (exceedsLLMLimit(plan))
        return fmt(_('Ya hay %d perfiles o modelos Quick cargados; detén uno antes.'), plan.max_llm_slots ?? 2);
    if (aliases.length && ports.length)
        return fmt(_('Alias incompatibles: %s; puertos ocupados: %s.'), aliases.join(', '), ports.join(', '));
    if (aliases.length)
        return fmt(_('Alias incompatibles: %s.'), aliases.join(', '));
    if (ports.length)
        return fmt(_('Puertos ocupados: %s.'), ports.join(', '));
    if (plan.required_mb > plan.capacity_mb) {
        return fmt(_('Los perfiles requieren %s en total y la capacidad segura es %s.'),
            formatGB(plan.required_mb), formatGB(plan.capacity_mb));
    }
    if (plan.incremental_mb + plan.reserve_mb > plan.available_mb) {
        return fmt(_('Se necesitan %s adicionales más %s de reserva; hay %s libres.'),
            formatGB(plan.incremental_mb), formatGB(plan.reserve_mb), formatGB(plan.available_mb));
    }
    return _('La combinación no supera el preflight de memoria y compatibilidad.');
}

function normalizeRuntime(runtime) {
    const value = runtime ?? {};
    const running = Boolean(value.running);
    const ids = Array.isArray(value.profile_ids)
        ? value.profile_ids
        : (value.profile_id ? [value.profile_id] : []);
    return {
        running,
        profile_ids: ids,
        running_models: Number.isInteger(value.running_models) ? value.running_models : (running ? 1 : 0),
    };
}

function isSuiteActive(suite) {
    return ['queued', 'running', 'restoring'].includes(suite?.status);
}

function webAppLocalURL(app) {
    return app.port >= 1024 && app.port <= 65535 ? `http://127.0.0.1:${app.port}/` : null;
}

function cloneConfig(config) {
    return JSON.parse(JSON.stringify(config));
}

// Ports the tray moved off a busy one, per profile: {id: {localAPIPort: {original, replacement}}}.
const MOVED_PORTS_PATH = GLib.build_filenamev([Config.RUN_DIR, 'moved-ports.json']);

function readMovedPorts() {
    try {
        const value = JSON.parse(Config.readTextFile(MOVED_PORTS_PATH) ?? '{}');
        return value && typeof value === 'object' && !Array.isArray(value) ? value : {};
    } catch {
        return {};
    }
}

function writeMovedPorts(moved) {
    try {
        Config.writePrivateFile(MOVED_PORTS_PATH, `${JSON.stringify(moved, null, 2)}\n`);
    } catch {
        // Only costs the automatic restore.
    }
}

function errorMessage(error) {
    return error?.message || String(error);
}

export class TrayModel {
    constructor({notify, launchURI, clipboard, version = '0', extensionDir = null, applyLanguage = null}) {
        this._notifyFn = notify;
        this._version = version;
        this._extensionDir = extensionDir;
        this._applyLanguage = applyLanguage;
        this.job = null;
        this.updateRelease = null;
        this._stopJobWatch = null;
        this._updateTimer = 0;
        this._launchURI = launchURI;
        this._clipboard = clipboard;
        this._listeners = new Set();

        this.config = Config.defaultConfig();
        this.settings = Config.defaultSettings();
        this.overview = null;
        this.profiles = [];
        this.runtime = null;
        this.connectionAvailability = new Map();
        this.tunnelRunning = false;
        this.tunnelStateKnown = false;
        this.apiReachable = false;
        this.managedTunnelRunning = false;
        this.operationInProgress = false;
        /** Profile id waiting through reboot/shutdown confirmation; does not lock "Cambiar equipo". */
        this.powerWaitProfileID = null;
        this.profileJobInProgress = false;
        this.machineActivity = null;
        this.machineActivityIsError = false;
        this.pendingProfileName = null;
        this.codingAgentBlockReason = _('Comprobando modelos del gateway…');
        this.statusMessage = _('No conectado');
        this.lastError = null;
        this.poweredOff = false;
        this.undeployed = false;
        /** A connection problem the user can fix from the menu (see lib/doctor.js). */
        this.connectionIssue = null;
        this._lastLocateAt = new Map();

        this._configText = null;
        this._isRefreshing = false;
        this._lastConnectionState = null;
        this._lastNotifiedConnectionState = null;
        this._degradedSince = 0;
        this._consecutiveDegradedPolls = 0;
        this._expectSlowAPI = false;
        this._lastConnectionRestoreNotifyAt = 0;
        this._connectionRestoreNotifyCooldownMs = 120000;
        this._lastProfileJobPhase = null;
        this._observedProfileJobID = null;
        this._selectedEndpoints = new Map();
        this._activeTunnelEndpoints = new Map();
        this._nextAutoReconnectAt = 0;
        this._nextTunnelHealAt = 0;
        this._manualSelectionUntil = 0;
        this._lastKeyImportAt = 0;
        this._apiKeys = new Map();
        this._client = null;
        this._clientKey = null;
        this._monitors = [];
        this._reloadId = 0;
        this._emitId = 0;
        this._waitId = 0;
        this._waitResolve = null;
        this._refreshRequested = false;
        this._clipboardTimer = 0;
        // "Detener conexión y túnel" holds until the user starts it or switches device.
        this._userStopped = false;
        this._destroyed = false;
    }

    // ---- lifecycle ----------------------------------------------------------------------------

    start() {
        try {
            Config.ensureSupportLayout();
            this.config = Config.loadConfig();
            this._configText = Config.serializeConfig(this.config);
        } catch (error) {
            this.config = Config.defaultConfig();
            this.lastError = errorMessage(error);
        }
        this.settings = Config.loadSettings();
        this._applyLanguage?.(this.settings.language, this.settings.sparkLanguage ?? null);
        for (const connection of this.config.connections)
            Config.forgetSessionHostKeys(connection);
        this._watchFiles();
        this._watchJobs();
        this._scheduleUpdateCheck(20);
        this._loop().catch(error => console.error(`MyDGX: ${errorMessage(error)}`));
    }

    // ---- background jobs and updates ----------------------------------------------------------

    _watchJobs() {
        this.job = Jobs.readJob();
        try {
            this._stopJobWatch = Jobs.watchJob(job => this._jobChanged(job));
        } catch (error) {
            console.warn(`MyDGX: cannot watch jobs: ${errorMessage(error)}`);
        }
    }

    _jobChanged(job) {
        const previous = this.job;
        this.job = job;
        const finished = previous?.state === 'running' && job && job.state !== 'running' &&
            job.startedAt === previous.startedAt;
        if (finished)
            this._jobFinished(job);
        this._changed();
    }

    /** A deploy that failed on SSH identity or access gets the same one-click fix as the tunnel. */
    async _offerJobFix(job) {
        const connection = this.connection;
        if (!job.sshFailure || job.profileID !== connection.id || connection.kind === 'axforge')
            return;
        const endpoint = this._selectedEndpoints.get(connection.id);
        const host = endpoint?.host ?? connection.ssh.host;
        if (job.sshFailure === 'keyRejected')
            this.connectionIssue = {kind: Doctor.Issue.KEY_REJECTED, host};
        else if (job.sshFailure === 'hostKeyChanged')
            await this._flagHostKeyChange(host, endpoint?.port ?? connection.ssh.port);
        this._changed();
    }

    _jobFinished(job) {
        if (job.state === 'cancelled')
            return;
        if (job.state === 'failed') {
            const title = job.kind === 'backup' ? _('Falló la copia de seguridad')
                : (job.kind === 'setup' ? _('La instalación se detuvo') : _('Error de despliegue'));
            this.lastError = job.error;
            this._notify(title, job.error ?? fmt(_('Revisa Preferencias para ver el diagnóstico de %s.'), job.alias));
            this._offerJobFix(job);
            return;
        }
        if (job.kind === 'backup') {
            this.statusMessage = job.phase;
            this._notify(_('Copia de seguridad completada'), job.result ?? job.phase);
            return;
        }
        if (job.kind === 'setup') {
            this._notify(_('MyDGX instalado'), fmt(_('MyDGX está preparado en %s.'), job.alias));
            this._userStopped = false;
            this.requestRefresh();
            return;
        }
        this._notify(_('Despliegue completado'), fmt(_('MyDGX está preparado en %s.'), job.alias));
        const connection = this.connection;
        if (job.profileID === connection.id && connection.tunnel.enabled && !this.tunnelRunning)
            this.startConnection().catch(error => console.error(`MyDGX: ${errorMessage(error)}`));
        else
            this.requestRefresh();
    }

    get jobRunning() {
        return this.job?.state === 'running';
    }

    _scheduleUpdateCheck(seconds) {
        if (this._updateTimer)
            GLib.source_remove(this._updateTimer);
        this._updateTimer = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, seconds, () => {
            this._updateTimer = 0;
            this._checkForUpdates().finally(() => {
                if (!this._destroyed)
                    this._scheduleUpdateCheck(24 * 3600);
            });
            return GLib.SOURCE_REMOVE;
        });
    }

    async _checkForUpdates() {
        if (this.settings.checkUpdates === false)
            return;
        try {
            const {release, available} = await Updater.check(this._version);
            this.updateRelease = available ? release : null;
            Updater.writeState({release: this.updateRelease, current: this._version});
            this._changed();
        } catch {
            // Offline: try again tomorrow.
        }
    }

    /** True while every profile is the empty first-run placeholder: the menu offers the assistant. */
    get needsSetup() {
        return !this.apiReachable && this.config.connections.every(Config.isUnconfigured);
    }

    destroy() {
        this._destroyed = true;
        this._stopJobWatch?.();
        this._stopJobWatch = null;
        if (this._updateTimer)
            GLib.source_remove(this._updateTimer);
        this._updateTimer = 0;
        for (const monitor of this._monitors)
            monitor.cancel();
        this._monitors = [];
        for (const id of [this._reloadId, this._emitId, this._waitId, this._clipboardTimer]) {
            if (id)
                GLib.source_remove(id);
        }
        this._reloadId = this._emitId = this._waitId = this._clipboardTimer = 0;
        this._waitResolve?.();
        this._waitResolve = null;
        wakeAll();
        killAll();
        abortProbes();
        this._client?.abort();
        this._client = null;
        this._listeners.clear();
        // The tunnel's ssh runs detached (ControlPersist), so locking the screen, which
        // disables extensions, does not cut Open WebUI or ComfyUI sessions.
    }

    connectChanged(callback) {
        this._listeners.add(callback);
        return callback;
    }

    disconnectChanged(callback) {
        this._listeners.delete(callback);
    }

    _changed() {
        if (this._destroyed || this._emitId)
            return;
        this._emitId = GLib.idle_add(GLib.PRIORITY_DEFAULT_IDLE, () => {
            this._emitId = 0;
            for (const callback of this._listeners)
                callback();
            return GLib.SOURCE_REMOVE;
        });
    }

    _notify(title, body) {
        if (!this._destroyed)
            this._notifyFn?.(title, body);
    }

    _notifyConnectionRestored(title, body) {
        const now = Date.now();
        if (now - this._lastConnectionRestoreNotifyAt < this._connectionRestoreNotifyCooldownMs)
            return;
        this._lastConnectionRestoreNotifyAt = now;
        this._notify(title, body);
    }

    _setActivity(text, isError = false) {
        this.machineActivity = text;
        this.machineActivityIsError = isError;
    }

    // ---- derived state ------------------------------------------------------------------------

    get connection() {
        return Config.activeConnection(this.config);
    }

    get connections() {
        return this.config.connections;
    }

    get runningProfiles() {
        const ids = new Set(this.runtime?.profile_ids ?? []);
        return this.profiles.filter(profile => ids.has(profile.id));
    }

    get runningUserProfileCount() {
        return userProfileCount(this.runningProfiles.map(profile => profile.id));
    }

    /** Profiles and Quick models that may run at once (backends without slots allowed two). */
    get llmSlotLimit() {
        return this.runtime?.max_llm_slots ?? 2;
    }

    get llmSlotsUsed() {
        return this.runtime?.llm_slots ?? this.runningUserProfileCount;
    }

    get benchmarkSuite() {
        const suite = this.overview?.benchmark_suite;
        return isSuiteActive(suite) ? suite : null;
    }

    get webApps() {
        return this.overview?.web_apps ?? [];
    }

    isProfileRunning(profile) {
        return (this.runtime?.profile_ids ?? []).includes(profile.id);
    }

    get canUseAPI() {
        return this.overview !== null;
    }

    get canOpenDashboard() {
        return this.apiReachable;
    }

    get canCopyDashboardPassword() {
        return this.canOpenDashboard && this.overview?.dashboard_password_claimed !== true;
    }

    get canManageProfiles() {
        return this.canUseAPI && !this.operationInProgress && !this.profileJobInProgress && !this.benchmarkSuite;
    }

    get canUseSSH() {
        return Ssh.hasSSH(this.connection) && (this.canUseAPI || this.undeployed);
    }

    get canShutdown() {
        return this.canUseSSH && !this.operationInProgress && !this.powerWaitProfileID;
    }

    /** Device picker stays usable while a remote reboot/shutdown wait is in progress. */
    get blocksDeviceSwitch() {
        return this.operationInProgress && !this.powerWaitProfileID;
    }

    get canToggleConnection() {
        if (this.operationInProgress || !this.tunnelStateKnown)
            return false;
        if (this.tunnelRunning)
            return this.managedTunnelRunning;
        return !this.poweredOff && this.overview === null;
    }

    get canUseCodingAgents() {
        return this.canUseAPI && Jobs.canDeploy(this.connection, this._extensionDir);
    }

    /** GPU, CPU, RAM and disk columns of the panel; null while there is only text to show. */
    get panelMetrics() {
        const metrics = this.overview?.metrics;
        if (this.benchmarkSuite || !metrics)
            return null;
        return [
            ['GPU', metrics.gpu_utilization], ['CPU', metrics.cpu_percent],
            ['RAM', metrics.memory_percent], ['DISK', metrics.disk_percent],
        ].map(([label, value]) => {
            if (!Number.isFinite(value))
                return {label, text: '—', level: 'unknown'};
            const percent = Math.max(0, Math.min(100, value));
            // Same thresholds as TrayMetrics.swift.
            const level = percent >= 90 ? 'critical' : percent >= 60 ? 'high' : 'normal';
            return {label, text: `${Math.round(percent)}%`, level};
        });
    }

    get panelLabel() {
        const suite = this.benchmarkSuite;
        if (suite)
            return fmt(_('Benchmarks %d%%'), Math.round(suite.progress ?? 0));
        return this.panelMetrics?.map(({label, text}) => `${label} ${text}`).join(' · ') ?? 'MyDGX';
    }

    /** ok, busy, error or off: the colour of the dot next to the panel icon. */
    get statusLevel() {
        if (this.operationInProgress || this.jobRunning || this.pendingProfileName || this.benchmarkSuite)
            return 'busy';
        if (this.overview)
            return 'ok';
        if (this.poweredOff || this.undeployed ||
            [State.SATURATED, State.UNRESPONSIVE].includes(this._lastConnectionState))
            return 'error';
        return 'off';
    }

    get freeMemoryBytes() {
        const m = this.overview?.metrics;
        if (!m)
            return null;
        return m.memory_available ?? Math.max(0, (m.memory_total ?? 0) - (m.memory_used ?? 0));
    }

    // ---- polling ------------------------------------------------------------------------------

    async _loop() {
        await this._guard(() => this._connectOnLaunch());
        while (!this._destroyed) {
            await this._guard(() => this.refresh());
            await this._guard(() => this._refreshConnectionAvailability());
            await this._guard(() => this._followSelectedRoute());
            await this._guard(() => this._recoverConnectionIfNeeded());
            if (this._refreshRequested) {
                this._refreshRequested = false;
                continue;
            }
            await this._wait(Math.max(1, this.connection.refreshIntervalSeconds));
        }
    }

    async _guard(step) {
        if (this._destroyed)
            return;
        try {
            await step();
        } catch (error) {
            this.lastError = errorMessage(error);
        }
        this._changed();
    }

    _wait(seconds) {
        return new Promise(resolve => {
            this._waitResolve = resolve;
            this._waitId = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, seconds, () => {
                this._waitId = 0;
                this._waitResolve = null;
                resolve();
                return GLib.SOURCE_REMOVE;
            });
        });
    }

    requestRefresh() {
        this._nextAutoReconnectAt = 0;
        this._nextTunnelHealAt = 0;
        if (this._waitId) {
            GLib.source_remove(this._waitId);
            this._waitId = 0;
            const resolve = this._waitResolve;
            this._waitResolve = null;
            resolve?.();
        } else {
            this._refreshRequested = true;
        }
    }

    // ---- configuration ------------------------------------------------------------------------

    _watchFiles() {
        for (const path of [Config.CONFIG_PATH, Config.SETTINGS_PATH]) {
            try {
                const monitor = Gio.File.new_for_path(path).monitor_file(Gio.FileMonitorFlags.WATCH_MOVES, null);
                monitor.connect('changed', () => this._scheduleReload());
                this._monitors.push(monitor);
            } catch (error) {
                console.warn(`MyDGX: cannot watch ${path}: ${errorMessage(error)}`);
            }
        }
    }

    _scheduleReload() {
        if (this._reloadId)
            GLib.source_remove(this._reloadId);
        this._reloadId = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 400, () => {
            this._reloadId = 0;
            this._reloadFromDisk().catch(error => {
                this.lastError = errorMessage(error);
                this._changed();
            });
            return GLib.SOURCE_REMOVE;
        });
    }

    async _reloadFromDisk() {
        const previousRevision = this.settings.credentialsRevision;
        this.settings = Config.loadSettings();
        this._applyLanguage?.(this.settings.language, this.settings.sparkLanguage ?? null);
        if (this.settings.credentialsRevision !== previousRevision)
            this._apiKeys.clear();
        const text = Config.readTextFile(Config.CONFIG_PATH);
        if (text === null || text === this._configText) {
            this.requestRefresh();
            this._changed();
            return;
        }
        let parsed;
        try {
            parsed = Config.parseConfig(text);
        } catch (error) {
            this.lastError = errorMessage(error);
            this._changed();
            return;
        }
        const previous = this.connection;
        this.config = parsed;
        this._configText = text;
        this._apiKeys.clear();
        const current = this.connection;
        const routeChanged = previous.id !== current.id ||
            JSON.stringify([previous.ssh, previous.tunnel, previous.apiHost, previous.apiPort, previous.scheme]) !==
            JSON.stringify([current.ssh, current.tunnel, current.apiHost, current.apiPort, current.scheme]);
        if (routeChanged) {
            if (this.managedTunnelRunning)
                await this._discardStaleTunnel(previous);
            this._resetConnectionState();
            this._manualSelectionUntil = Date.now() + 120000;
            this._userStopped = false;
        }
        this.requestRefresh();
        this._changed();
    }

    _saveConfig(config) {
        Config.saveConfig(config);
        this.config = config;
        this._configText = Config.serializeConfig(config);
    }

    _resetConnectionState() {
        this.connectionIssue = null;
        this.overview = null;
        this.profiles = [];
        this.runtime = null;
        this.apiReachable = false;
        this.poweredOff = false;
        this.undeployed = false;
        this._lastConnectionState = null;
        this._lastNotifiedConnectionState = null;
        this._degradedSince = 0;
        this._consecutiveDegradedPolls = 0;
        this._expectSlowAPI = false;
        this.tunnelStateKnown = false;
        this._client?.abort();
        this._client = null;
    }

    /** Keeps the Spark's own name so a profile saved with an IP can still find it as <name>.local. */
    _rememberHostname(hostname) {
        const label = (hostname ?? '').trim().split('.')[0];
        const current = this.connection;
        if (!/^[A-Za-z][A-Za-z0-9-]{0,62}$/.test(label) || current.kind === 'axforge' ||
            current.lastKnownHostname === label)
            return;
        const config = cloneConfig(this.config);
        config.connections.find(c => c.id === current.id).lastKnownHostname = label;
        try {
            this._saveConfig(config);
        } catch {
            // Only a hint for rediscovery.
        }
    }

    /** 'Automático' follows the Spark language; a language chosen in Preferences stays. */
    _rememberSparkLanguage(language) {
        if (!['es', 'en'].includes(language) || language === this.settings.sparkLanguage)
            return;
        this.settings = {...Config.loadSettings(), sparkLanguage: language};
        try {
            Config.saveSettings(this.settings);
        } catch (error) {
            this.lastError = errorMessage(error);
        }
        this._applyLanguage?.(this.settings.language, language);
    }

    _cacheDetectedDevice(host) {
        this._rememberHostname(host?.hostname);
        const model = (host?.device_model ?? '').trim();
        if (!model)
            return;
        const variant = (host?.device_variant ?? '').trim() || undefined;
        const current = this.connection;
        if (current.detectedDeviceModel === model && current.detectedDeviceVariant === variant)
            return;
        const config = cloneConfig(this.config);
        const target = config.connections.find(c => c.id === current.id);
        target.detectedDeviceModel = model;
        if (variant)
            target.detectedDeviceVariant = variant;
        else
            delete target.detectedDeviceVariant;
        try {
            this._saveConfig(config);
        } catch {
            // Cosmetic data only.
        }
    }

    // ---- API ----------------------------------------------------------------------------------

    async _apiKey(connection) {
        const cached = this._apiKeys.get(connection.apiKeyAccount);
        if (cached && GLib.get_monotonic_time() - cached.at < API_KEY_CACHE_SECONDS * 1e6)
            return cached.value;
        let value = '';
        try {
            value = await readApiKey(connection.apiKeyAccount);
        } catch {
            value = '';
        }
        this._apiKeys.set(connection.apiKeyAccount, {value, at: GLib.get_monotonic_time()});
        return value;
    }

    async _clientFor(connection) {
        const key = await this._apiKey(connection);
        const timeoutSeconds = this._expectSlowAPI ? 30 : 15;
        const identity = JSON.stringify([Config.baseURL(connection), key, connection.caCertificatePath, timeoutSeconds]);
        if (!this._client || this._clientKey !== identity) {
            this._client?.abort();
            this._client = new MyDGXClient(connection, key, {timeoutSeconds});
            this._clientKey = identity;
        }
        return this._client;
    }

    async refresh() {
        if (this._isRefreshing || this._destroyed)
            return;
        this._isRefreshing = true;
        try {
            await this._refresh();
        } finally {
            this._isRefreshing = false;
            this._changed();
        }
    }

    async _refresh() {
        const connection = this.connection;
        const tunnel = await this._detectTunnel();
        this.tunnelRunning = tunnel.available || tunnel.managed;
        this.managedTunnelRunning = tunnel.managed;
        this.tunnelStateKnown = true;
        let client = null;
        try {
            client = await this._clientFor(connection);
            const [overview, profileResponse] = await Promise.all([client.overview(), client.profiles()]);
            if (this._destroyed || connection.id !== this.connection.id)
                return;
            this.apiReachable = true;
            this.poweredOff = false;
            this.undeployed = false;
            this.overview = overview;
            this._rememberSparkLanguage(overview.language);
            this._cacheDetectedDevice(overview.host);
            this.profiles = profileResponse.profiles ?? [];
            this.runtime = normalizeRuntime(profileResponse.runtime);
            let heavyJob = false;
            if (!this.operationInProgress) {
                let jobs = [];
                try {
                    jobs = await client.jobs();
                } catch {
                    jobs = [];
                }
                this._updateObservedProfileJob(jobs, this.profiles);
                heavyJob = jobs.some(job =>
                    ['queued', 'running', 'cancelling'].includes(job.status) &&
                    ([
                        'component.install', 'comfyui.download', 'profile.download',
                        'system.update', 'system.repair', 'system.llama_update', 'system.reboot', 'system.desktop_ui',
                    ].includes(job.kind) || String(job.kind || '').startsWith('huggingface.')));
            }
            if (!this.pendingProfileName && this.runtime.running && this.machineActivityIsError) {
                const loaded = this.profiles.find(profile => profile.active === 1);
                if (loaded) {
                    this._setActivity(fmt(_('Perfil cargado: %s'), loaded.name));
                    this._lastProfileJobPhase = null;
                    this._notifyProfilePhase(Phase.PROFILE_LOADED, loaded);
                }
            }
            const suite = overview.benchmark_suite;
            if (isSuiteActive(suite)) {
                this._expectSlowAPI = true;
                this.statusMessage = suite.status === 'restoring'
                    ? _('Restaurando estado · Benchmarks')
                    : fmt(_('Ejecutando benchmarks · %d%%'), Math.round(suite.progress ?? 0));
                this._setActivity(`${_('Suite de benchmarks')} · ${suite.message ?? ''}`);
            } else if (heavyJob) {
                this._expectSlowAPI = true;
                const route = this._activeTunnelEndpoints.get(connection.id)?.isPublic ? _('Internet') : _('LAN');
                const identity = overview.host?.instance?.display_name
                    || overview.host?.instance?.alias
                    || overview.host?.hostname
                    || connection.alias;
                this.statusMessage = fmt(_('Conectado a %s · %s'), identity, route);
                if (this.machineActivity?.startsWith(_('Suite de benchmarks')))
                    this._setActivity(null);
            } else {
                this._expectSlowAPI = false;
                const route = this._activeTunnelEndpoints.get(connection.id)?.isPublic ? _('Internet') : _('LAN');
                const identity = overview.host?.instance?.display_name
                    || overview.host?.instance?.alias
                    || overview.host?.hostname
                    || connection.alias;
                this.statusMessage = fmt(_('Conectado a %s · %s'), identity, route);
                if (this.machineActivity?.startsWith(_('Suite de benchmarks')))
                    this._setActivity(null);
            }
            this.lastError = null;
            this.connectionIssue = null;
            // Same threshold as the Spark's memory watchdog; it still answers, with its last snapshot if needed.
            if ((overview.metrics?.memory_psi_full_avg10 ?? 0) >= 40) {
                this._expectSlowAPI = true;
                this.statusMessage = _('Spark saturado (memoria)');
                this.lastError = _('El Spark se está quedando sin memoria y MyDGX contesta con retraso. Para un modelo o cancela el trabajo de ComfyUI.');
                this._notifyConnectionState(State.SATURATED);
            } else {
                this._notifyConnectionState(State.CONNECTED);
            }
            await this._ensureWebAppForwards(overview.web_apps ?? []);
            await this._updateCodingAgentReadiness();
        } catch (error) {
            if (this._destroyed || connection.id !== this.connection.id)
                return;
            await this._handleRefreshFailure(connection, client, tunnel, error);
        }
    }

    async _handleRefreshFailure(connection, client, tunnel, error) {
        const forgetSnapshot = () => {
            this.overview = null;
            this.profiles = [];
            this.runtime = null;
        };
        this.codingAgentBlockReason = _('MyDGX no está conectado.');
        if (error?.tls && connection.scheme === 'https' && !connection.tunnel.enabled) {
            forgetSnapshot();
            this.apiReachable = false;
            this.connectionIssue = {kind: Doctor.Issue.CERTIFICATE};
            this.statusMessage = _('Certificado no válido');
            this.lastError = Doctor.issueDetail(this.connectionIssue);
            this._notifyConnectionState(State.DISCONNECTED);
            return;
        }
        // GPU-heavy work often drops or stalls the API while SSH still answers; treat that as busy, not offline.
        // First try healing a ControlMaster whose local ports still listen but no longer forward.
        if ((error?.timeout || error?.transient) && !(await this._sshIsUnavailable())) {
            if (await this._healStalledTunnelIfNeeded(connection)) {
                // Next poll cycle re-reads overview over the rebuilt forwards.
                this.statusMessage = _('Túnel reconstruido · reconectando…');
                this._changed();
                return;
            }
            // Keep the last overview: the menu still shows the latest GPU and RAM instead of "—".
            this.apiReachable = false;
            this._expectSlowAPI = true;
            if (await this._remoteMemoryIsSaturated()) {
                this.statusMessage = _('Spark saturado (memoria)');
                this.lastError = _('El Spark responde por SSH, pero se está quedando sin memoria y MyDGX tarda demasiado en contestar. Para un modelo o cancela el trabajo de ComfyUI.');
                this._notifyConnectionState(State.SATURATED);
            } else {
                this.statusMessage = _('MyDGX tarda en responder');
                this.lastError = _('El Spark responde por SSH, pero la API de MyDGX no contestó a tiempo.');
                this._notifyConnectionState(State.UNRESPONSIVE);
            }
            return;
        }
        forgetSnapshot();
        let healthAvailable = false;
        if (client) {
            try {
                await client.health();
                healthAvailable = true;
            } catch {
                healthAvailable = false;
            }
        }
        this.apiReachable = healthAvailable;
        if (healthAvailable) {
            this.poweredOff = false;
            this.undeployed = false;
            if (await this._importAPIKey(connection))
                return;
            this.statusMessage = _('Autenticación requerida');
            this.lastError = _('MyDGX está disponible, pero falta la clave API. Añádela en Preferencias o deja que la extensión la importe por SSH.');
            this._notifyConnectionState(State.CONNECTED);
            return;
        }
        let poweredOff = false;
        if (Ssh.hasSSH(connection) && [State.CONNECTED, State.POWERED_OFF, State.SATURATED,
            State.UNRESPONSIVE, null].includes(this._lastConnectionState))
            poweredOff = await this._sshIsUnavailable();
        const undeployed = !poweredOff && connection.tunnel.enabled && tunnel.managed;
        this.poweredOff = poweredOff;
        this.undeployed = undeployed;
        this.statusMessage = poweredOff ? _('Apagado') : (undeployed ? _('Undeployed') : _('No conectado'));
        this.lastError = errorMessage(error);
        this._notifyConnectionState(poweredOff ? State.POWERED_OFF
            : (undeployed ? State.UNDEPLOYED : State.DISCONNECTED));
    }

    async _importAPIKey(connection) {
        if (!Ssh.hasSSH(connection))
            return false;
        const now = GLib.get_monotonic_time();
        if (now - this._lastKeyImportAt < KEY_IMPORT_RETRY_SECONDS * 1e6)
            return false;
        this._lastKeyImportAt = now;
        try {
            const endpoint = await this._selectSSHEndpoint(connection);
            if (!endpoint)
                return false;
            const key = await Ssh.fetchDashboardAPIKey(connection, endpoint);
            if (!key)
                return false;
            await writeApiKey(connection.apiKeyAccount, key, `MyDGX API key · ${connection.alias}`);
            this._apiKeys.delete(connection.apiKeyAccount);
            this.statusMessage = _('Clave API importada · conectando…');
            this.lastError = null;
            this.requestRefresh();
            return true;
        } catch {
            return false;
        }
    }

    // ---- reachability and route selection -----------------------------------------------------

    async _selectSSHEndpoint(connection) {
        const endpoint = await Ssh.selectEndpoint(connection);
        if (endpoint)
            this._selectedEndpoints.set(connection.id, endpoint);
        else
            this._selectedEndpoints.delete(connection.id);
        return endpoint;
    }

    async _runSSH(remoteArguments, options = {}) {
        const connection = options.connection ?? this.connection;
        if (!Ssh.hasSSH(connection))
            throw new Error(_('Completa host, usuario y puerto SSH del perfil.'));
        const endpoint = await this._selectSSHEndpoint(connection);
        if (!endpoint)
            return {status: -1, stdout: ''};
        return Ssh.runRemote(connection, endpoint, remoteArguments, options);
    }

    async _sshStatus(remoteArguments, options = {}) {
        try {
            return (await this._runSSH(remoteArguments, options)).status;
        } catch {
            return -1;
        }
    }

    async _sshIsUnavailable() {
        for (let attempt = 0; attempt < 2; attempt++) {
            if (await this._sshStatus(['true']) === 0)
                return false;
            // The port answers but login fails (new host key, rejected key): on, not powered off.
            if (this._selectedEndpoints.has(this.connection.id))
                return false;
            if (attempt === 0)
                await sleep(3000);
        }
        return true;
    }

    /** Exit status 0 means "full avg10" in /proc/pressure/memory reached 40 %, the backend's alert threshold. */
    async _remoteMemoryIsSaturated() {
        const script = "awk '/^full/ { split($2, value, \"=\"); pressure = value[2] + 0 } END { exit !(pressure >= 40) }' /proc/pressure/memory";
        return await this._sshStatus([script]) === 0;
    }

    async _refreshConnectionAvailability() {
        const results = await Promise.all(this.config.connections.filter(Config.isEnabled)
            .map(async c => [c.id, await Ssh.selectEndpoint(c)]));
        const latest = new Map();
        this._selectedEndpoints = new Map();
        for (const [id, endpoint] of results) {
            latest.set(id, endpoint !== null);
            if (endpoint)
                this._selectedEndpoints.set(id, endpoint);
        }
        if (this.overview)
            latest.set(this.config.activeConnectionID, true);
        else if (this.poweredOff)
            latest.set(this.config.activeConnectionID, false);
        this.connectionAvailability = latest;
    }

    _usable(connection) {
        return Config.isEnabled(connection) && connection.tunnel.enabled && Ssh.hasSSH(connection);
    }

    async _connectOnLaunch() {
        this.statusMessage = _('Conectando…');
        this._changed();
        await this._refreshConnectionAvailability();
        const connection = this.connection;
        if (!this._usable(connection))
            return;
        this.operationInProgress = true;
        this.statusMessage = _('Conectando…');
        this._changed();
        try {
            await this._startTunnel(connection);
        } catch (error) {
            this.lastError = errorMessage(error);
            this.statusMessage = _('No conectado');
        } finally {
            this.operationInProgress = false;
        }
    }

    _selectedRouteShouldReplaceTunnel(connection) {
        const selected = this._selectedEndpoints.get(connection.id);
        if (!selected)
            return false;
        const active = this._activeTunnelEndpoints.get(connection.id);
        if (!active)
            return true;
        return selected.host !== active.host || selected.port !== active.port;
    }

    async _recoverConnectionIfNeeded() {
        const connection = this.connection;
        // Unresponsive/saturated usually means MyDGX is busy — but a ControlMaster can keep
        // listening locally while its forwards are dead (common when HF fills a rented WAN).
        // A dead LAN route is different: the same device may already be answering on WAN.
        if ([State.UNRESPONSIVE, State.SATURATED].includes(this._lastConnectionState)) {
            if (!this._selectedRouteShouldReplaceTunnel(connection)) {
                if (await this._healStalledTunnelIfNeeded(connection))
                    await this.refresh();
                return;
            }
        }
        // A reboot/shutdown wait owns this profile; do not steal it with reconnect loops.
        if (this.powerWaitProfileID === connection.id)
            return;
        if (this._userStopped || this.apiReachable || this.overview || this.operationInProgress ||
            this.powerWaitProfileID || Date.now() < this._nextAutoReconnectAt)
            return;
        // The device the user selected stays selected. Reconnect tries its LAN, then its WAN.
        if (Doctor.issueNeedsUser(this.connectionIssue) || !this._usable(connection))
            return;
        this._nextAutoReconnectAt = Date.now() + 15000;
        if (!this._selectedEndpoints.has(connection.id) && this.connectionAvailability.get(connection.id) !== true) {
            this.statusMessage = _('Esperando red para reconectar…');
            return;
        }
        this.operationInProgress = true;
        this.statusMessage = _('Red disponible · reconectando…');
        this._changed();
        try {
            await this._discardStaleTunnel(connection);
            await this._startTunnel(connection);
            this._nextAutoReconnectAt = 0;
        this._nextTunnelHealAt = 0;
            this.operationInProgress = false;
            await this.refresh();
            this._notifyConnectionRestored(_('Conexión restaurada'),
                fmt(_('MyDGX se reconectó automáticamente a %s.'), connection.alias));
        } catch (error) {
            this.lastError = errorMessage(error);
            this.statusMessage = _('Reintentando conexión…');
        } finally {
            this.operationInProgress = false;
        }
    }

    /** The probe prefers LAN and falls back to WAN. Move the open tunnel when that choice changes. */
    async _followSelectedRoute() {
        const connection = this.connection;
        const selected = this._selectedEndpoints.get(connection.id);
        const active = this._activeTunnelEndpoints.get(connection.id);
        if (!connection.tunnel.enabled || this.operationInProgress ||
            !(this.managedTunnelRunning || this.tunnelRunning) || !selected || !active ||
            (selected.host === active.host && selected.port === active.port))
            return;
        this.operationInProgress = true;
        this.statusMessage = selected.isPublic
            ? _('LAN no disponible · cambiando a internet…')
            : _('LAN disponible · cambiando ruta…');
        this._changed();
        try {
            await this._discardStaleTunnel(connection);
            await this._startTunnel(connection);
            this.operationInProgress = false;
            await this.refresh();
        } catch (error) {
            this.lastError = errorMessage(error);
            this.statusMessage = selected.isPublic
                ? _('No se pudo cambiar a internet')
                : _('No se pudo cambiar a LAN');
        } finally {
            this.operationInProgress = false;
        }
    }

    // ---- tunnel -------------------------------------------------------------------------------

    _forwards(connection) {
        const t = connection.tunnel;
        return [
            [`http://127.0.0.1:${t.localAPIPort}/api/health`, `${t.localAPIPort}:${t.remoteAPIHost}:${t.remoteAPIPort}`],
            [`http://127.0.0.1:${t.localOpenWebUIPort}/`, `${t.localOpenWebUIPort}:${t.remoteOpenWebUIHost}:${t.remoteOpenWebUIPort}`],
            [`http://127.0.0.1:${t.localComfyUIPort}/system_stats`, `${t.localComfyUIPort}:${t.remoteComfyUIHost}:${t.remoteComfyUIPort}`],
            [`http://127.0.0.1:${t.localGatewayPort}/health`, `${t.localGatewayPort}:${t.remoteGatewayHost}:${t.remoteGatewayPort}`],
            [`http://127.0.0.1:${t.localDGXDashboardPort}/`, `${t.localDGXDashboardPort}:${t.remoteDGXDashboardHost}:${t.remoteDGXDashboardPort}`],
        ];
    }

    _controlMasterRunning(connection) {
        return Ssh.runControl(connection, this._selectedEndpoints.get(connection.id), 'check')
            .then(status => status === 0);
    }

    /** ControlPersist masters often keep accepting on 127.0.0.1 while multiplexed
     *  forwards are wedged (HF downloads saturating a rented WAN). Rebuild once. */
    async _healStalledTunnelIfNeeded(connection) {
        if (!connection.tunnel?.enabled || this.operationInProgress || Date.now() < this._nextTunnelHealAt)
            return false;
        const health = `http://127.0.0.1:${connection.tunnel.localAPIPort}/api/health`;
        const master = this.tunnelRunning || this.managedTunnelRunning || await this._controlMasterRunning(connection);
        if (!master)
            return false;
        if (await httpReachable(health))
            return false;
        this._nextTunnelHealAt = Date.now() + 20000;
        this.statusMessage = _('Túnel estancado · reconstruyendo…');
        this._changed();
        await this._discardStaleTunnel(connection);
        try {
            await this._startTunnel(connection);
            return await httpReachable(health);
        } catch (error) {
            this.lastError = errorMessage(error);
            return false;
        }
    }

    async _detectTunnel() {
        const connection = this.connection;
        if (!connection.tunnel.enabled)
            return {available: false, managed: false};
        const probes = this._forwards(connection).slice(0, 4).map(([url]) => httpReachable(url));
        const [api, openWebUI, comfyUI, gateway, managed] = await Promise.all([
            ...probes, this._controlMasterRunning(connection),
        ]);
        return {available: api && openWebUI && comfyUI && gateway, managed};
    }

    _tunnelFailed() {
        return new Error(_('El túnel SSH no pudo iniciarse. Revisa el log del perfil en ~/.MyDGX/logs.'));
    }

    async _startTunnel(connection, extraForwards = [], healing = true) {
        if (!Ssh.hasSSH(connection))
            throw new Error(_('Completa host, usuario y puerto SSH del perfil.'));
        let endpoint = await this._selectSSHEndpoint(connection);
        if (!endpoint) {
            const moved = healing ? await this._relocate(connection) : null;
            endpoint = moved ? await this._selectSSHEndpoint(moved) : null;
            if (!endpoint) {
                if (connection.kind !== 'axforge')
                    this.connectionIssue = {kind: Doctor.Issue.NOT_FOUND, host: connection.ssh.host};
                throw new Error(fmt(_('%s no responde por SSH y no se ha encontrado el Spark en otra dirección. Comprueba que esté encendido y en la misma red.'), connection.ssh.host));
            }
            connection = moved;
        }
        try {
            Ssh.validateIdentity(connection);
        } catch (error) {
            this.connectionIssue = {kind: Doctor.Issue.IDENTITY_MISSING, path: connection.ssh.identityFile};
            throw error;
        }
        Config.ensureSupportLayout();

        if (await this._controlMasterRunning(connection)) {
            const forwards = [...this._forwards(connection), ...extraForwards];
            for (const [url, spec] of forwards) {
                if (!(await httpReachable(url)) &&
                    await Ssh.runControl(connection, endpoint, 'forward', ['-L', spec]) !== 0) {
                    const port = Number(spec.split(':')[0]);
                    const moved = healing && !Doctor.loopbackPortIsFree(port)
                        ? await this._moveBusyLocalPort(port, connection) : null;
                    if (moved) {
                        await this._startTunnel(moved, extraForwards, false);
                        return;
                    }
                    throw this._tunnelFailed();
                }
            }
            this._markTunnelActive(connection, endpoint);
            return;
        }

        // A master whose socket no longer answers (an earlier session, a deleted socket) still holds
        // the ports; left alone, they would look taken by another app.
        await this._stopOrphanedTunnels(connection);
        connection = await this._restoreMovedPorts(connection);

        // ssh only warns when 127.0.0.1:port is taken (it still binds ::1), so the tunnel would look up
        // while the tray talks to the other app: move such ports before starting.
        for (const port of Doctor.localPorts(connection.tunnel)) {
            if (Doctor.loopbackPortIsFree(port) || await this._reclaimTunnelPort(port, connection))
                continue;
            const owner = await Doctor.localPortListener(port);
            if (owner === 'ssh')
                continue;
            const moved = await this._moveBusyLocalPort(port, connection, owner);
            if (moved)
                connection = moved;
        }
        const forwards = [...this._forwards(connection), ...extraForwards];

        const socket = Ssh.controlSocket(connection);
        try {
            Gio.File.new_for_path(socket).delete(null);
        } catch {
            // No stale socket.
        }
        const args = [
            ...Ssh.baseArguments(connection, endpoint),
            '-M', '-S', socket, '-N',
            '-o', 'ControlPersist=yes',
            '-o', 'ExitOnForwardFailure=yes',
            '-o', 'ServerAliveInterval=30',
            '-o', 'ServerAliveCountMax=3',
        ];
        let forwarded = 0;
        for (const [url, spec] of forwards) {
            if (!(await httpReachable(url))) {
                args.push('-L', spec);
                forwarded++;
            }
        }
        if (forwarded === 0) {
            this.managedTunnelRunning = false;
            this.tunnelRunning = true;
            this.statusMessage = fmt(_('Túneles externos disponibles · %s'), connection.alias);
            return;
        }
        const log = GLib.build_filenamev([Config.LOGS_DIR, `tunnel-${connection.id}.log`]);
        const proc = spawnDetached([Ssh.sshBinary(), ...args, Ssh.remoteTarget(connection, endpoint)],
            {stdoutPath: log});
        // With ControlPersist, ssh forks into the background once the forwards are up.
        const status = await waitForExit(proc, 30);
        if (status === null)
            proc.force_exit();
        if (status !== 0) {
            // set_stdout_file_path truncates, so the log holds only this attempt.
            await this._recoverFromTunnelFailure(Doctor.logTail(log), connection, endpoint,
                extraForwards, healing);
            return;
        }
        for (let attempt = 0; attempt < 20; attempt++) {
            if (await this._controlMasterRunning(connection)) {
                this._markTunnelActive(connection, endpoint);
                return;
            }
            await sleep(500);
        }
        throw this._tunnelFailed();
    }

    /** Turns a failed ssh tunnel into an automatic fix (moved Spark, busy local port) or a menu action. */
    async _recoverFromTunnelFailure(output, connection, endpoint, extraForwards, healing) {
        const failure = Doctor.classifyFailure(output);
        const host = endpoint?.host ?? connection.ssh.host;
        const port = endpoint?.port ?? connection.ssh.port;
        switch (failure.kind) {
        case Doctor.Failure.LOCAL_PORT_BUSY: {
            const moved = healing ? await this._moveBusyLocalPort(failure.port, connection) : null;
            if (moved) {
                await this._startTunnel(moved, extraForwards, false);
                return;
            }
            throw new Error(fmt(_('Otra aplicación usa el puerto %d de este equipo y no hay un puerto libre cercano para el túnel.'), failure.port));
        }
        case Doctor.Failure.HOST_KEY_CHANGED: {
            if (connection.kind === 'axforge')
                throw this._tunnelFailed();
            // Another machine may have taken the Spark's address: look for the trusted key elsewhere first.
            const moved = healing ? await this._relocate(connection, true) : null;
            if (moved) {
                await this._startTunnel(moved, extraForwards, false);
                return;
            }
            await this._flagHostKeyChange(host, port);
            throw new Error(fmt(_('%s presenta otra identidad SSH. Revísala desde el menú antes de volver a conectar.'), host));
        }
        case Doctor.Failure.KEY_REJECTED:
            this.connectionIssue = {kind: Doctor.Issue.KEY_REJECTED, host};
            throw new Error(fmt(_('%s rechaza la clave SSH de este equipo. Vuelve a autorizarla desde el menú.'), host));
        case Doctor.Failure.IDENTITY_MISSING:
            this.connectionIssue = {kind: Doctor.Issue.IDENTITY_MISSING, path: connection.ssh.identityFile};
            throw new Error(Doctor.issueDetail(this.connectionIssue));
        case Doctor.Failure.HOST_NOT_RESOLVED:
        case Doctor.Failure.REFUSED:
        case Doctor.Failure.TIMED_OUT: {
            const moved = healing ? await this._relocate(connection, true) : null;
            if (moved) {
                await this._startTunnel(moved, extraForwards, false);
                return;
            }
            if (connection.kind !== 'axforge')
                this.connectionIssue = {kind: Doctor.Issue.NOT_FOUND, host};
            throw new Error(fmt(_('%s no responde por SSH y no se ha encontrado el Spark en otra dirección. Comprueba que esté encendido y en la misma red.'), host));
        }
        default: {
            const detail = output.trim().split('\n').pop();
            throw detail ? new Error(fmt(_('El túnel SSH no pudo iniciarse: %s'), detail)) : this._tunnelFailed();
        }
        }
    }

    async _flagHostKeyChange(host, port) {
        const trusted = await Setup.knownFingerprints(host, port);
        try {
            const scan = await Setup.scanHostKeys(host, port);
            if (!trusted.has(scan.fingerprint)) {
                this.connectionIssue = {kind: Doctor.Issue.HOST_KEY_CHANGED, host, port,
                    trusted: [...trusted].sort(), offered: scan.fingerprint, keys: scan.keys};
            }
        } catch {
            // Unreachable now: the next attempt reports it.
        }
    }

    /** Finds the Spark at a new address by its trusted host key and saves that address in the profile. */
    async _relocate(connection, force = false) {
        if (connection.kind === 'axforge')
            return null;
        const last = this._lastLocateAt.get(connection.id) ?? 0;
        if (!force && Date.now() - last < 90000)
            return null;
        this._lastLocateAt.set(connection.id, Date.now());
        this.statusMessage = fmt(_('Buscando %s en la red…'), connection.alias);
        this._changed();
        const located = await Doctor.locate(connection);
        if (!located)
            return null;
        try {
            // The keys match a fingerprint already trusted for this profile, so they are safe to store
            // under the new address, replacing whatever an earlier machine left there.
            await Setup.replaceHostKeys(located.keys, located.host, located.port);
            const config = cloneConfig(this.config);
            const target = config.connections.find(c => c.id === connection.id);
            if (!target)
                return null;
            const previous = `${target.ssh.host}:${target.ssh.port}`;
            target.ssh.host = located.host;
            target.ssh.port = located.port;
            this._saveConfig(config);
            this.connectionIssue = null;
            this._notify(fmt(_('%s encontrado en otra dirección'), connection.alias),
                fmt(_('Su identidad SSH coincide. MyDGX usa ahora %s:%d en lugar de %s.'), located.host, located.port, previous));
            return this.config.connections.find(c => c.id === connection.id) ?? null;
        } catch (error) {
            this.lastError = errorMessage(error);
            return null;
        }
    }

    /** Stops this profile's tunnel processes that its control socket no longer reaches. */
    async _stopOrphanedTunnels(connection) {
        const socket = Ssh.controlSocket(connection);
        const orphans = Doctor.tunnelProcesses().filter(p => p.socket === socket);
        if (!orphans.length)
            return;
        const live = await Doctor.controlMasterPid(socket);
        for (const {pid} of orphans.filter(p => p.pid !== live)) {
            this._appendTunnelLog(connection, `stopping orphaned tunnel ssh (pid ${pid}) that ${socket} no longer reaches`);
            await Doctor.terminate(pid);
        }
        for (let attempt = 0; attempt < 10; attempt++) {
            if (Doctor.localPorts(connection.tunnel).every(port => Doctor.loopbackPortIsFree(port)))
                return;
            await sleep(300);
        }
    }

    /** Frees `port` when it is held by a tunnel of this extension that no control socket reaches. */
    async _reclaimTunnelPort(port, connection) {
        const owner = await Doctor.localPortOwner(port);
        const socket = owner?.pid ? Doctor.tunnelControlSocket(Doctor.processCommandLine(owner.pid)) : null;
        if (!socket || await Doctor.controlMasterPid(socket) === owner.pid)
            return false;
        this._appendTunnelLog(connection, `port ${port}: stopping orphaned tunnel ssh (pid ${owner.pid}, ${socket})`);
        await Doctor.terminate(owner.pid);
        for (let attempt = 0; attempt < 10; attempt++) {
            if (Doctor.loopbackPortIsFree(port))
                return true;
            await sleep(300);
        }
        return false;
    }

    /** Puts back the ports _moveBusyLocalPort changed once their original port is free again. */
    async _restoreMovedPorts(connection) {
        const moved = readMovedPorts();
        const entries = moved[connection.id];
        if (!entries)
            return connection;
        const config = cloneConfig(this.config);
        const target = config.connections.find(c => c.id === connection.id);
        if (!target) {
            delete moved[connection.id];
            writeMovedPorts(moved);
            return connection;
        }
        const restored = [];
        for (const [key, {original, replacement}] of Object.entries(entries)) {
            // The user chose another port since: theirs wins.
            if (target.tunnel[key] !== replacement) {
                delete entries[key];
                continue;
            }
            const taken = new Set(config.connections.flatMap(c => Doctor.localPorts(c.tunnel)));
            if (taken.has(original))
                continue;
            if (!Doctor.loopbackPortIsFree(original) && !await this._reclaimTunnelPort(original, connection))
                continue;
            target.tunnel[key] = original;
            restored.push(`${replacement} → ${original}`);
            delete entries[key];
        }
        if (!Object.keys(entries).length)
            delete moved[connection.id];
        writeMovedPorts(moved);
        if (!restored.length)
            return connection;
        try {
            this._saveConfig(config);
        } catch {
            return connection;
        }
        this._appendTunnelLog(connection, `restored local ports ${restored.join(', ')}`);
        this._notify(_('Puertos locales recuperados'),
            fmt(_('El túnel vuelve a usar sus puertos originales: %s.'), restored.join(', ')));
        return this.config.connections.find(c => c.id === connection.id) ?? connection;
    }

    /** Moves a local forward off a port another app took and saves the new port in the profile. */
    async _moveBusyLocalPort(busy, connection, owner = null) {
        if (await this._reclaimTunnelPort(busy, connection))
            return this.config.connections.find(c => c.id === connection.id) ?? null;
        const config = cloneConfig(this.config);
        const target = config.connections.find(c => c.id === connection.id);
        if (!target)
            return null;
        const taken = new Set(config.connections.flatMap(c => Doctor.localPorts(c.tunnel)));
        const replacement = Doctor.freeLocalPort(busy, taken);
        const key = Doctor.localPortKey(target.tunnel, busy);
        if (!replacement || !Doctor.replaceLocalPort(target.tunnel, busy, replacement))
            return null;
        try {
            this._saveConfig(config);
        } catch {
            return null;
        }
        const moved = readMovedPorts();
        const entries = moved[connection.id] ??= {};
        entries[key] = {original: entries[key]?.original ?? busy, replacement};
        writeMovedPorts(moved);
        const who = owner || (await Doctor.localPortListener(busy)) || _('otra aplicación');
        this._notify(_('Puerto local cambiado'),
            fmt(_('%s usa el puerto %d de este equipo; el túnel usa ahora el %d.'), who, busy, replacement));
        return this.config.connections.find(c => c.id === connection.id) ?? null;
    }

    /** Trusts the host keys shown to the user in the confirmation dialog, then reconnects. */
    async trustNewHostKey() {
        const issue = this.connectionIssue;
        if (issue?.kind !== Doctor.Issue.HOST_KEY_CHANGED)
            return;
        try {
            await Setup.replaceHostKeys(issue.keys, issue.host, issue.port);
            this.connectionIssue = null;
            this.startConnection();
        } catch (error) {
            this.lastError = errorMessage(error);
            this._changed();
        }
    }

    /** Installs this computer's public key again with the Spark password, then reconnects. */
    async reauthorize(password) {
        if (this.connectionIssue?.kind !== Doctor.Issue.KEY_REJECTED || !password)
            return;
        const connection = this.connection;
        const endpoint = this._selectedEndpoints.get(connection.id);
        const target = {...connection, ssh: {...connection.ssh,
            host: endpoint?.host ?? connection.ssh.host, port: endpoint?.port ?? connection.ssh.port}};
        this.operationInProgress = true;
        this.statusMessage = _('Autorizando la clave de este equipo…');
        this._changed();
        try {
            const identity = Config.expandHome(connection.ssh.identityFile);
            const info = await Setup.inspectPrivateKey(identity);
            const key = await Setup.publicKey(identity, info);
            await Setup.installPublicKey(target, password, key);
            this.connectionIssue = null;
            this.operationInProgress = false;
            this.startConnection();
        } catch (error) {
            this.lastError = errorMessage(error);
            this.statusMessage = _('No se pudo autorizar la clave');
            this.operationInProgress = false;
            this._changed();
        }
    }

    /** Searches the network for the Spark's identity; false when the user needs the assistant. */
    async searchForSpark() {
        if (this.operationInProgress)
            return true;
        this.operationInProgress = true;
        let moved = null;
        try {
            moved = await this._relocate(this.connection, true);
        } finally {
            this.operationInProgress = false;
        }
        if (moved) {
            this.startConnection();
            return true;
        }
        this.statusMessage = fmt(_('No se encontró %s'), this.connection.alias);
        this._changed();
        return false;
    }

    /** Switches an https profile whose certificate fails to the SSH tunnel. */
    useSSHTunnel() {
        const connection = this.connection;
        if (!Ssh.hasSSH(connection))
            return false;
        const config = cloneConfig(this.config);
        const target = config.connections.find(c => c.id === connection.id);
        target.tunnel.enabled = true;
        target.scheme = 'http';
        try {
            this._saveConfig(config);
        } catch (error) {
            this.lastError = errorMessage(error);
            return false;
        }
        this.connectionIssue = null;
        this.startConnection();
        return true;
    }

    _markTunnelActive(connection, endpoint) {
        this.managedTunnelRunning = true;
        this.tunnelRunning = true;
        this.tunnelStateKnown = true;
        this._activeTunnelEndpoints.set(connection.id, endpoint);
        this.statusMessage = fmt(_('Túnel activo · %s'), connection.alias);
    }

    async _discardStaleTunnel(connection) {
        await Ssh.runControl(connection, this._selectedEndpoints.get(connection.id), 'exit');
        await this._stopOrphanedTunnels(connection);
        try {
            Gio.File.new_for_path(Ssh.controlSocket(connection)).delete(null);
        } catch {
            // Already gone.
        }
        this._activeTunnelEndpoints.delete(connection.id);
        this.tunnelRunning = false;
        this.managedTunnelRunning = false;
    }

    _appendTunnelLog(connection, message) {
        try {
            const file = Gio.File.new_for_path(GLib.build_filenamev([Config.LOGS_DIR, `tunnel-${connection.id}.log`]));
            const stream = file.append_to(Gio.FileCreateFlags.PRIVATE, null);
            stream.write_all(new TextEncoder().encode(`${new Date().toISOString()} ${message}\n`), null);
            stream.close(null);
        } catch {
            // Logging is best effort.
        }
    }

    /** Keeps a forward open for each running web app so its links also work over the tunnel. */
    async _ensureWebAppForwards(apps) {
        const connection = this.connection;
        if (!connection.tunnel.enabled || !this.managedTunnelRunning)
            return;
        for (const app of apps) {
            const url = webAppLocalURL(app);
            if (app.state !== 'running' || !url || await httpReachable(url))
                continue;
            const status = await Ssh.runControl(connection, this._selectedEndpoints.get(connection.id), 'forward',
                ['-L', `127.0.0.1:${app.port}:127.0.0.1:${app.port}`]);
            if (status !== 0)
                this._appendTunnelLog(connection, `web app ${app.name}: forward of port ${app.port} failed (ssh ${status})`);
        }
    }

    async _runOperation(operation) {
        if (this.operationInProgress)
            return false;
        this.operationInProgress = true;
        this._changed();
        try {
            await operation();
            return true;
        } catch (error) {
            this.lastError = errorMessage(error);
            return false;
        } finally {
            this.operationInProgress = false;
            this._changed();
        }
    }

    startConnection() {
        this._userStopped = false;
        return this._runOperation(async () => {
            const connection = this.connection;
            try {
                if (connection.tunnel.enabled)
                    await this._startTunnel(connection);
            } catch (error) {
                this.statusMessage = _('Conexión fallida');
                throw error;
            }
            this.operationInProgress = false;
            await this.refresh();
        });
    }

    stopManagedTunnel() {
        if (!this.managedTunnelRunning)
            return Promise.resolve(false);
        return this._runOperation(async () => {
            const connection = this.connection;
            const status = await Ssh.runControl(connection, this._selectedEndpoints.get(connection.id), 'exit');
            await this._stopOrphanedTunnels(connection);
            try {
                Gio.File.new_for_path(Ssh.controlSocket(connection)).delete(null);
            } catch {
                // Already gone.
            }
            this._activeTunnelEndpoints.delete(connection.id);
            this.managedTunnelRunning = false;
            this.tunnelRunning = false;
            this.tunnelStateKnown = true;
            this.statusMessage = status === 0
                ? fmt(_('Túnel detenido · %s'), connection.alias)
                : _('Túnel detenido');
            this._userStopped = true;
            this._notifyConnectionState(State.DISCONNECTED);
        });
    }

    async activateConnection(id) {
        if (this.blocksDeviceSwitch || id === this.config.activeConnectionID)
            return;
        if (!Config.isEnabled(this.config.connections.find(c => c.id === id))) {
            this.lastError = _('Ese equipo está desactivado. Actívalo en Preferencias para usarlo.');
            this._changed();
            return;
        }
        // Switching devices abandons reboot/shutdown confirmation on the previous one.
        if (this.powerWaitProfileID && this.powerWaitProfileID !== id) {
            this.powerWaitProfileID = null;
            this.statusMessage = _('Espera de reinicio cancelada');
        }
        const previous = this.connection;
        if (this.managedTunnelRunning) {
            this.operationInProgress = true;
            try {
                await this._discardStaleTunnel(previous);
            } finally {
                this.operationInProgress = false;
            }
        }
        const config = cloneConfig(this.config);
        if (!config.connections.some(c => c.id === id))
            return;
        config.activeConnectionID = id;
        try {
            this._saveConfig(config);
        } catch (error) {
            this.lastError = errorMessage(error);
            this._changed();
            return;
        }
        this._manualSelectionUntil = Date.now() + 120000;
        this._userStopped = false;
        this._resetConnectionState();
        this.statusMessage = _('Actualizando…');
        this.requestRefresh();
        this._changed();
    }

    // ---- opening things -----------------------------------------------------------------------

    _open(url) {
        try {
            this._launchURI(url);
            this.lastError = null;
        } catch (error) {
            this.lastError = errorMessage(error);
        }
        this._changed();
    }

    openDashboard() {
        this._open(Config.dashboardURL(this.connection));
    }

    async _openThroughTunnel(url, probeURL, unavailableStatus, extraForwards = []) {
        const connection = this.connection;
        if (!connection.tunnel.enabled) {
            this._open(url);
            return true;
        }
        this._userStopped = false;
        return this._runOperation(async () => {
            try {
                await this._startTunnel(connection, extraForwards);
                for (let attempt = 0; attempt < 20; attempt++) {
                    if (await httpReachable(probeURL)) {
                        this._open(url);
                        return;
                    }
                    await sleep(250);
                }
                throw this._tunnelFailed();
            } catch (error) {
                this.statusMessage = unavailableStatus;
                throw error;
            }
        });
    }

    openOpenWebUI() {
        const url = Config.openWebUIURL(this.connection);
        return this._openThroughTunnel(url, url, _('Open WebUI no disponible'));
    }

    openComfyUI() {
        const url = Config.comfyUIURL(this.connection);
        return this._openThroughTunnel(url, `${url}system_stats`, _('ComfyUI no disponible'));
    }

    async openWebApp(app) {
        if (app.reachable === false) {
            this._reportWebAppProblem(app, fmt(_('%s no responde en el puerto %s del DGX. Revisa en Perfiles que el puerto web coincida con el que usa la app.'), app.alias, app.port));
            return;
        }
        const connection = this.connection;
        if (!connection.tunnel.enabled) {
            this._open(`http://${connection.apiHost}:${app.port}/`);
            return;
        }
        const url = webAppLocalURL(app);
        if (!url) {
            this._reportWebAppProblem(app, fmt(_('%s no tiene un puerto web válido'), app.alias));
            return;
        }
        if (await httpReachable(url)) {
            this._open(url);
            return;
        }
        if (this.operationInProgress) {
            this._reportWebAppProblem(app, fmt(_('Espera a que termine la operación en curso para abrir %s'), app.alias));
            return;
        }
        const opened = await this._openThroughTunnel(url, url, fmt(_('%s no disponible'), app.alias),
            [[url, `127.0.0.1:${app.port}:127.0.0.1:${app.port}`]]);
        if (!opened)
            this._reportWebAppProblem(app, fmt(_('%s no responde en el puerto %s. Comprueba que su start.sh use MYDGX_APP_PORT y que el puerto local esté libre en este equipo.'), app.alias, app.port));
    }

    _reportWebAppProblem(app, message) {
        this.lastError = message;
        this.statusMessage = fmt(_('%s no disponible'), app.alias);
        this._notify(this.statusMessage, message);
        this._changed();
    }

    async copyDashboardPassword() {
        if (!this.canCopyDashboardPassword)
            return;
        const connection = this.connection;
        let password = null;
        try {
            const endpoint = await this._selectSSHEndpoint(connection);
            if (endpoint)
                password = await Ssh.fetchDashboardPassword(connection, endpoint);
        } catch {
            password = null;
        }
        if (!password) {
            this.lastError = _('No se puede copiar la contraseña del dashboard: solo está disponible hasta el primer inicio de sesión, o no se pudo leer por SSH.');
            this._notify(_('Copiar contraseña del dashboard'), this.lastError);
            this._changed();
            return;
        }
        this._clipboard.set(password);
        this.lastError = null;
        this.statusMessage = _('Contraseña del dashboard copiada · se borra en 60 s');
        this._notify(_('Contraseña copiada'), _('Contraseña del dashboard copiada · se borra en 60 s'));
        this._changed();
        if (this._clipboardTimer)
            GLib.source_remove(this._clipboardTimer);
        this._clipboardTimer = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, 60, () => {
            this._clipboardTimer = 0;
            this._clipboard.clearIf(password);
            return GLib.SOURCE_REMOVE;
        });
    }

    _launchScript(name, body) {
        launchScript(name, body, this.settings);
    }

    openSSH() {
        try {
            const connection = this.connection;
            if (!Ssh.hasSSH(connection))
                throw new Error(_('Completa host, usuario y puerto SSH del perfil.'));
            Ssh.validateIdentity(connection);
            const endpoint = this._selectedEndpoints.get(connection.id);
            const command = [Ssh.sshBinary(), ...Ssh.baseArguments(connection, endpoint),
                Ssh.remoteTarget(connection, endpoint)].map(shellQuote).join(' ');
            this._launchScript(`ssh-${connection.id}.sh`, `exec ${command}`);
            this.lastError = null;
        } catch (error) {
            this.lastError = errorMessage(error);
        }
        this._changed();
    }

    async _codingAgentReadinessProblem() {
        const port = this.connection.tunnel.localGatewayPort;
        let list;
        try {
            list = await getJSON(`http://127.0.0.1:${port}/v1/models`, 4);
        } catch (error) {
            return error?.status
                ? _('El gateway no publica modelos: no hay ningún perfil cargado.')
                : _('El gateway de MyDGX no responde por el túnel.');
        }
        const text = (list.data ?? []).filter(m => ['chat', 'vision'].includes(m.task ?? 'chat'));
        if (!text.length)
            return _('No hay ningún modelo de texto cargado. Carga un perfil con un modelo de chat.');
        const roomy = text.filter(m => (m.context_length ?? 0) >= CODING_AGENT_MIN_CONTEXT);
        if (!roomy.length) {
            const loaded = text.map(m => `${m.id} (${Math.floor((m.context_length ?? 0) / 1024)}k)`).join(', ');
            return fmt(_('Ningún modelo de texto llega a %dk de contexto (cargados: %s). Sube el contexto del perfil o carga otro modelo.'),
                CODING_AGENT_MIN_CONTEXT / 1024, loaded);
        }
        if (!roomy.some(m => m.capabilities?.tools ?? true))
            return _('Los modelos con contexto suficiente no admiten tool calling (llama.cpp sin --jinja).');
        return '';
    }

    async _updateCodingAgentReadiness() {
        const problem = await this._codingAgentReadinessProblem();
        this.codingAgentBlockReason = problem || null;
    }

    /** Downloads the enabled skills from the dashboard. A failed download keeps the last complete copy. */
    async _codingSkillsDirectory(agent, ids = null) {
        const root = GLib.build_filenamev([GLib.get_user_cache_dir(), 'mydgx-tray', 'skills', agent]);
        const cached = this._cachedCodingSkills(root);
        try {
            const bundle = await (await this._clientFor(this.connection)).codingSkillBundle(agent, ids ?? []);
            if (!/^[0-9a-f]{64}$/.test(bundle.revision ?? ''))
                throw new Error('revision');
            const destination = GLib.build_filenamev([root, bundle.revision]);
            if (!GLib.file_test(destination, GLib.FileTest.IS_DIR))
                this._writeCodingSkills(bundle, destination);
            GLib.mkdir_with_parents(root, 0o700);
            GLib.file_set_contents_full(
                GLib.build_filenamev([root, 'current']),
                new TextEncoder().encode(bundle.revision),
                GLib.FileSetContentsFlags.CONSISTENT,
                0o600);
            return {path: destination, notice: null};
        } catch {
            if (cached)
                return {path: cached, notice: _('Skills del panel no disponibles; se usa la última copia descargada.')};
            return {path: null, notice: _('Skills del panel no disponibles; esta sesión usa los del proyecto local.')};
        }
    }

    _cachedCodingSkills(root) {
        try {
            const [ok, bytes] = GLib.file_get_contents(GLib.build_filenamev([root, 'current']));
            const revision = ok ? new TextDecoder().decode(bytes).trim() : '';
            const cached = GLib.build_filenamev([root, revision]);
            return /^[0-9a-f]{64}$/.test(revision) && GLib.file_test(cached, GLib.FileTest.IS_DIR) ? cached : null;
        } catch {
            return null;
        }
    }

    _writeCodingSkills(bundle, destination) {
        const staging = `${destination}.partial`;
        GLib.spawn_command_line_sync(`rm -rf -- ${shellQuote(staging)}`);
        GLib.mkdir_with_parents(staging, 0o700);
        for (const skill of bundle.skills ?? []) {
            if (!/^[a-z0-9][a-z0-9-]{0,62}$/.test(skill.id ?? ''))
                throw new Error('skill');
            for (const file of skill.files ?? []) {
                const parts = String(file.path ?? '').split('/');
                if (!parts.length || parts.some(part => !part || part === '.' || part === '..'))
                    throw new Error('path');
                const raw = GLib.base64_decode(file.content_base64 ?? '');
                const digest = GLib.compute_checksum_for_bytes(GLib.ChecksumType.SHA256, new GLib.Bytes(raw));
                if (digest !== file.sha256)
                    throw new Error('sha256');
                const path = GLib.build_filenamev([staging, skill.id, ...parts]);
                GLib.mkdir_with_parents(GLib.path_get_dirname(path), 0o700);
                GLib.file_set_contents_full(path, raw, GLib.FileSetContentsFlags.CONSISTENT, 0o600);
            }
        }
        const staged = Gio.File.new_for_path(staging);
        staged.move(Gio.File.new_for_path(destination), Gio.FileCopyFlags.NOFOLLOW_SYMLINKS, null, null);
    }

    async codingSkillCatalog() {
        try {
            const response = await (await this._clientFor(this.connection)).codingSkills();
            return Array.isArray(response?.skills) ? response.skills : [];
        } catch {
            this.statusMessage = _('No se pudo leer el catálogo de skills. La sesión llevará solo los skills por defecto.');
            return [];
        }
    }

    _projectDirectory(agent, alias) {
        const slug = String(alias || '').toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 48);
        if (!slug)
            return null;
        const folder = agent === 'claude' ? 'claude-code' : 'opencode';
        const directory = GLib.build_filenamev([GLib.get_home_dir(), folder, 'projects', slug]);
        if (GLib.mkdir_with_parents(directory, 0o700) !== 0) {
            this.lastError = _('No se pudo crear el directorio del proyecto.');
            return null;
        }
        return directory;
    }

    async openCodingAgent(agent, request) {
        const problem = await this._codingAgentReadinessProblem();
        this.codingAgentBlockReason = problem || null;
        if (problem) {
            this.lastError = fmt(_('%s no se puede abrir: %s'), agent.title, problem);
            this._notify(agent.title, this.lastError);
            this._changed();
            return;
        }
        try {
            const source = await Jobs.deploymentSource(this.connection, this._extensionDir);
            const skills = await this._codingSkillsDirectory(agent.id, request.ids ?? []);
            if (skills.notice)
                this.statusMessage = skills.notice;
            const mode = request.active ? ' --active' : '';
            const skillsLine = skills.path ? `export MYDGX_SKILLS_DIR=${shellQuote(skills.path)}\n` : '';
            const project = this._projectDirectory(agent.id, request.alias);
            const homeName = agent.id === 'claude' ? 'MYDGX_CLAUDE_HOME' : 'MYDGX_OPENCODE_HOME';
            const projectLine = project ? `export ${homeName}=${shellQuote(project)}\n` : '';
            this._launchScript(`${agent.id}.sh`,
                `export COLORTERM=truecolor\n${projectLine}${skillsLine}cd ${shellQuote(source)} && exec ./start.sh ${agent.id}${mode}`);
            this.lastError = null;
        } catch (error) {
            this.lastError = errorMessage(error);
        }
        this._changed();
    }

    // ---- power --------------------------------------------------------------------------------

    _clearRemoteState() {
        this.overview = null;
        this.profiles = [];
        this.runtime = null;
    }

    /** Keep in sync with scripts/gb10-safe-reboot.sh (base64 so argv needs no quoting). */
    _gb10SafeRebootRemoteCommand() {
        const script = `#!/usr/bin/env bash
set -euo pipefail
export PATH="/usr/sbin:/usr/bin:/sbin:/bin"
IDLE_UTIL=5
IDLE_POWER=35
BUSY_UTIL=10
BUSY_POWER=40
WARM_TEMP=48
MAX_WAIT_IDLE=300
POST_IDLE_COOLDOWN=90
sample() {
  if ! command -v nvidia-smi >/dev/null 2>&1; then
    printf '0 0 0\\n'
    return 0
  fi
  nvidia-smi \\
    --query-gpu=utilization.gpu,temperature.gpu,power.draw \\
    --format=csv,noheader,nounits 2>/dev/null \\
    | head -n1 \\
    | tr -d ' ' \\
    | awk -F, '{ printf "%d %d %.1f\\n", ($1+0), ($2+0), ($3+0) }'
}
read -r util temp power <<<"$(sample)"
need_cooldown=0
if (( util >= BUSY_UTIL )) || awk -v p="$power" -v lim="$BUSY_POWER" 'BEGIN { exit !(p >= lim) }'; then
  need_cooldown=1
elif (( temp >= WARM_TEMP )); then
  need_cooldown=1
fi
if (( need_cooldown == 1 )); then
  printf 'MYDGX_COOLDOWN wait_idle util=%s temp=%s power=%s\\n' "$util" "$temp" "$power"
  deadline=$((SECONDS + MAX_WAIT_IDLE))
  while (( SECONDS < deadline )); do
    read -r util temp power <<<"$(sample)"
    if (( util <= IDLE_UTIL )) && awk -v p="$power" -v lim="$IDLE_POWER" 'BEGIN { exit !(p <= lim) }'; then
      break
    fi
    sleep 5
  done
  printf 'MYDGX_COOLDOWN settle %ss (util=%s temp=%s power=%s)\\n' \\
    "$POST_IDLE_COOLDOWN" "$util" "$temp" "$power"
  sleep "$POST_IDLE_COOLDOWN"
else
  printf 'MYDGX_COOLDOWN skip util=%s temp=%s power=%s\\n' "$util" "$temp" "$power"
fi
exec sudo -n /usr/sbin/shutdown -r now
`;
        const encoded = GLib.base64_encode(new TextEncoder().encode(script));
        return `echo ${encoded} | base64 -d | bash`;
    }

    async shutdown() {
        if (this.operationInProgress || this.powerWaitProfileID)
            return false;
        const profile = this.connection;
        const profileID = profile.id;
        const alias = profile.alias;
        // Keep "Cambiar equipo" usable: other online devices must stay selectable.
        this.powerWaitProfileID = profileID;
        this._changed();
        try {
            try {
                const {status} = await this._runSSH(['sudo', '-n', '/usr/sbin/shutdown', '-h', 'now'], {
                    connection: profile,
                });
                if (this.powerWaitProfileID !== profileID)
                    return false;
                if (status !== 0)
                    throw new Error(fmt(_('La operación SSH falló (código %d). Comprueba la clave y la regla sudoers limitada.'), status));
            } catch (error) {
                if (this.powerWaitProfileID !== profileID)
                    return false;
                this.statusMessage = _('Error al apagar');
                this._notify(_('Error al apagar'), fmt(_('No se pudo confirmar la orden para %s.'), alias));
                this.lastError = errorMessage(error);
                return false;
            }
            this.statusMessage = _('Apagando…');
            this._notify(_('Apagado solicitado'), fmt(_('Esperando confirmación de %s.'), alias));
            this._changed();
            for (let i = 0; i < 40 && !this._destroyed; i++) {
                if (this.powerWaitProfileID !== profileID)
                    return false;
                await sleep(3000);
                if (this.powerWaitProfileID !== profileID)
                    return false;
                if (await this._sshStatus(['true'], {connection: profile}) !== 0) {
                    if (this.connection.id === profileID) {
                        this._clearRemoteState();
                        this.poweredOff = true;
                        this.statusMessage = _('Apagado');
                        this.lastError = null;
                        this._notifyConnectionState(State.DISCONNECTED);
                    }
                    this._notify(_('Equipo apagado'), fmt(_('%s dejó de responder por SSH.'), alias));
                    return true;
                }
            }
            if (this.powerWaitProfileID !== profileID)
                return false;
            this.statusMessage = _('Apagado no confirmado');
            this._notify(_('Apagado no confirmado'), fmt(_('%s continúa respondiendo por SSH.'), alias));
            return false;
        } finally {
            if (this.powerWaitProfileID === profileID)
                this.powerWaitProfileID = null;
            this._changed();
        }
    }

    async reboot() {
        if (this.operationInProgress || this.powerWaitProfileID)
            return false;
        const profile = this.connection;
        const profileID = profile.id;
        const alias = profile.alias;
        let cameBack = false;
        let cancelled = false;
        // Do not hold operationInProgress across cool-down + wait: that greys out every
        // other device in "Cambiar equipo", including a local DGX that is already online.
        this.powerWaitProfileID = profileID;
        this._changed();
        try {
            try {
                this.statusMessage = _('Enfriando GPU antes de reiniciar…');
                this._notify(
                    _('Reinicio solicitado'),
                    fmt(_('Si la GPU está caliente, %s espera el enfriamiento y luego reinicia.'), alias));
                this._changed();
                const {status} = await this._runSSH([this._gb10SafeRebootRemoteCommand()], {
                    connection: profile,
                    timeoutSeconds: Ssh.SSH_POWER_COMMAND_TIMEOUT,
                });
                if (this.powerWaitProfileID !== profileID) {
                    cancelled = true;
                    return false;
                }
                if (status !== 0)
                    throw new Error(fmt(_('La operación SSH falló (código %d). Comprueba la clave y la regla sudoers limitada.'), status));
            } catch (error) {
                if (this.powerWaitProfileID !== profileID) {
                    cancelled = true;
                    return false;
                }
                this.statusMessage = _('Error al reiniciar');
                this._notify(_('Error al reiniciar'), fmt(_('No se pudo confirmar la orden para %s.'), alias));
                this.lastError = errorMessage(error);
                return false;
            }
            this.statusMessage = _('Reiniciando…');
            this._notify(_('Reinicio en curso'), fmt(_('Esperando a que %s vuelva a responder.'), alias));
            this._changed();
            let wentDown = false;
            for (let i = 0; i < 40 && !this._destroyed; i++) {
                if (this.powerWaitProfileID !== profileID) {
                    cancelled = true;
                    return false;
                }
                await sleep(3000);
                if (this.powerWaitProfileID !== profileID) {
                    cancelled = true;
                    return false;
                }
                if (await this._sshStatus(['true'], {connection: profile}) !== 0) {
                    wentDown = true;
                    break;
                }
            }
            if (this.powerWaitProfileID !== profileID) {
                cancelled = true;
                return false;
            }
            if (!wentDown) {
                this.statusMessage = _('Reinicio no confirmado');
                this._notify(_('Reinicio no confirmado'), fmt(_('%s continúa respondiendo por SSH.'), alias));
                return false;
            }
            if (this.connection.id === profileID) {
                this._clearRemoteState();
                this._notifyConnectionState(State.DISCONNECTED);
            }
            this._changed();
            for (let i = 0; i < 60 && !this._destroyed; i++) {
                if (this.powerWaitProfileID !== profileID) {
                    cancelled = true;
                    return false;
                }
                await sleep(5000);
                if (this.powerWaitProfileID !== profileID) {
                    cancelled = true;
                    return false;
                }
                if (await this._sshStatus(['true'], {connection: profile}) === 0) {
                    this.statusMessage = _('Reiniciado');
                    this.lastError = null;
                    this._notify(_('Equipo reiniciado'), fmt(_('%s vuelve a responder por SSH.'), alias));
                    cameBack = this.connection.id === profileID;
                    break;
                }
            }
            if (cancelled || this.powerWaitProfileID !== profileID) {
                cancelled = true;
                return false;
            }
            if (!cameBack) {
                this.statusMessage = _('Sin respuesta tras reiniciar');
                this._notify(_('Sin respuesta tras reiniciar'),
                    fmt(_('%s no ha vuelto a responder por SSH en 5 minutos.'), alias));
            }
        } finally {
            if (this.powerWaitProfileID === profileID)
                this.powerWaitProfileID = null;
            this._changed();
        }
        if (cameBack && !cancelled) {
            const connection = this.connection;
            await this._discardStaleTunnel(connection);
            await this.startConnection();
        }
        return cameBack && !cancelled;
    }

    // ---- profiles -----------------------------------------------------------------------------

    async profileRuntimePlan(profile) {
        return (await this._clientFor(this.connection)).runtimePlan(profile.id);
    }

    async activateAndStart(profile) {
        if (this.operationInProgress)
            return;
        this.operationInProgress = true;
        this._lastProfileJobPhase = null;
        this.pendingProfileName = profile.name;
        this._changed();
        try {
            const client = await this._clientFor(this.connection);
            const plan = await client.runtimePlan(profile.id);
            if (!plan.fits)
                throw new Error(fmt(_('No se puede arrancar el perfil: %s'), profilePlanFailure(plan)));
            const jobID = await client.start(profile.id);
            const deadline = Date.now() + 30 * 60 * 1000;
            let failures = 0;
            while (Date.now() < deadline && !this._destroyed) {
                let job;
                try {
                    job = await client.job(jobID);
                    failures = 0;
                } catch (error) {
                    failures++;
                    this._setActivity(fmt(_('Recuperando seguimiento · intento %d/10'), failures));
                    this._changed();
                    if (failures >= 10)
                        throw error;
                    await sleep(2000);
                    continue;
                }
                this._updateProfileJob(job, profile);
                this._changed();
                if (job.status === 'completed') {
                    this.lastError = null;
                    this.operationInProgress = false;
                    await this.refresh();
                    this.pendingProfileName = null;
                    return;
                }
                if (['failed', 'cancelled'].includes(job.status))
                    throw new Error(fmt(_('No se pudo cargar el perfil: %s'), job.message ?? ''));
                await sleep(1000);
            }
            if (this._destroyed)
                return;
            const state = await client.profiles().catch(() => null);
            const runtime = normalizeRuntime(state?.runtime);
            if (runtime.running && runtime.profile_ids.includes(profile.id)) {
                this.profiles = state.profiles ?? [];
                this.runtime = runtime;
                this._setActivity(fmt(_('Perfil cargado: %s'), profile.name));
                this.pendingProfileName = null;
                this.lastError = null;
                this._notifyProfilePhase(Phase.PROFILE_LOADED, profile);
                return;
            }
            throw new Error(_('La carga del perfil no terminó en 30 minutos.'));
        } catch (error) {
            this._setActivity(fmt(_('Error al cargar %s'), profile.name), true);
            this.pendingProfileName = null;
            this.lastError = errorMessage(error);
            this._notifyProfilePhase(Phase.FAILED, profile);
        } finally {
            this.operationInProgress = false;
            this._changed();
        }
    }

    stopQuickModel(model) {
        return this._runOperation(async () => {
            await (await this._clientFor(this.connection)).stopQuickModel(model);
            this._setActivity(fmt(_('Modelo apagado: %s'), quickModelLabel(model)));
            this.lastError = null;
            this.operationInProgress = false;
            await this.refresh();
        });
    }

    stopProfile(profile) {
        return this._runOperation(async () => {
            await (await this._clientFor(this.connection)).stopProfile(profile.id);
            this._setActivity(fmt(_('Perfil detenido: %s'), profile.name));
            this._notify(_('Perfil detenido'), fmt(_('%s se detuvo en %s.'), profile.name, this.connection.alias));
            this.lastError = null;
            this.operationInProgress = false;
            await this.refresh();
        });
    }

    _updateObservedProfileJob(jobs, profiles) {
        const active = new Set(['queued', 'running', 'cancelling']);
        const job = jobs.find(j => j.kind === 'profile.prepare-start' && active.has(j.status));
        if (job) {
            if (this._observedProfileJobID !== job.id)
                this._lastProfileJobPhase = null;
            this._observedProfileJobID = job.id;
            this.profileJobInProgress = true;
            const profile = profiles.find(p => p.id === job.target);
            if (profile) {
                this.pendingProfileName = profile.name;
                this._updateProfileJob(job, profile);
            } else {
                this.pendingProfileName = job.target;
                this._setActivity(fmt(_('Preparando perfil · %d%%'), Math.round(job.progress ?? 0)));
            }
            return;
        }
        this.profileJobInProgress = false;
        if (!this._observedProfileJobID)
            return;
        const finished = jobs.find(j => j.id === this._observedProfileJobID);
        const profile = finished && profiles.find(p => p.id === finished.target);
        if (finished && profile) {
            this._updateProfileJob(finished, profile);
            if (['failed', 'cancelled'].includes(finished.status))
                this.lastError = fmt(_('No se pudo cargar el perfil: %s'), finished.message ?? '');
        }
        this.pendingProfileName = null;
        this._observedProfileJobID = null;
    }

    _updateProfileJob(job, profile) {
        const message = (job.message ?? '').toLowerCase();
        const progress = Number(job.progress ?? 0);
        let phase;
        let label;
        if (job.status === 'completed') {
            phase = Phase.PROFILE_LOADED;
            label = _('Perfil cargado');
        } else if (['failed', 'cancelled'].includes(job.status)) {
            phase = Phase.FAILED;
            label = _('Error al cargar el perfil');
        } else if (job.status === 'queued') {
            phase = Phase.QUEUED;
            label = _('Perfil en cola');
        } else if (progress >= 96 || message.includes('modelos cargados')) {
            phase = Phase.MODEL_LOADED;
            label = _('Modelo cargado');
        } else if (progress >= 82 || message.includes('arrancando')) {
            phase = Phase.LOADING;
            label = _('Cargando modelo');
        } else if (progress >= 76 || message.includes('comprobando archivos')) {
            phase = Phase.INSTALLING;
            label = _('Instalando modelo');
        } else if (message.includes('descargando') || message.includes('preparando')) {
            phase = Phase.DOWNLOADING;
            label = _('Descargando modelo');
        } else {
            phase = Phase.CHECKING;
            label = _('Comprobando modelos');
        }
        this._setActivity(phase === Phase.PROFILE_LOADED
            ? `${label}: ${profile.name}`
            : `${label} · ${Math.round(progress)}%`, phase === Phase.FAILED);
        this._notifyProfilePhase(phase, profile);
    }

    _notifyProfilePhase(phase, profile) {
        if (this._lastProfileJobPhase === phase)
            return;
        this._lastProfileJobPhase = phase;
        const titles = {
            [Phase.QUEUED]: _('Perfil en cola'),
            [Phase.CHECKING]: _('Comprobando modelos'),
            [Phase.DOWNLOADING]: _('Descargando modelo'),
            [Phase.INSTALLING]: _('Instalando modelo'),
            [Phase.LOADING]: _('Cargando modelo'),
            [Phase.MODEL_LOADED]: _('Modelo cargado'),
            [Phase.PROFILE_LOADED]: _('Perfil cargado'),
            [Phase.FAILED]: _('Error al cargar perfil'),
        };
        const alias = this.connection.alias;
        this._notify(titles[phase], phase === Phase.PROFILE_LOADED
            ? fmt(_('%s está listo en %s.'), profile.name, alias)
            : fmt(_('%s en %s.'), profile.name, alias));
    }

    _notifyConnectionState(state) {
        const previous = this._lastConnectionState;
        const alias = this.connection.alias;
        if (previous === state) {
            if (state !== State.CONNECTED) {
                this._consecutiveDegradedPolls += 1;
                this._announceDegradedIfSustained(state, alias);
            }
            return;
        }
        this._lastConnectionState = state;
        if (state === State.POWERED_OFF)
            Config.forgetSessionHostKeys(this.connection);
        if (previous === null) {
            this._degradedSince = 0;
            this._consecutiveDegradedPolls = 0;
            if (state === State.UNDEPLOYED) {
                this._lastNotifiedConnectionState = state;
                this._notify(_('MyDGX no desplegado'),
                    fmt(_('El túnel con %s funciona, pero la API MyDGX no responde.'), alias));
            } else if (state === State.POWERED_OFF) {
                this._lastNotifiedConnectionState = state;
                this._notify(_('Equipo apagado'), fmt(_('%s no responde por API ni SSH.'), alias));
            }
            return;
        }
        if (state === State.CONNECTED) {
            const shouldAnnounce = this._lastNotifiedConnectionState
                && this._lastNotifiedConnectionState !== State.CONNECTED;
            this._degradedSince = 0;
            this._consecutiveDegradedPolls = 0;
            if (!shouldAnnounce)
                return;
            this._lastNotifiedConnectionState = State.CONNECTED;
            this._notifyConnectionRestored(_('Conexión restablecida'),
                fmt(_('MyDGX vuelve a responder en %s.'), alias));
            return;
        }
        // Status text already shows the problem; wait out brief GPU/API stalls before notifying.
        this._degradedSince = GLib.get_monotonic_time();
        this._consecutiveDegradedPolls = 1;
        this._announceDegradedIfSustained(state, alias);
    }

    _announceDegradedIfSustained(state, alias) {
        if (this._lastNotifiedConnectionState === state)
            return;
        const minPolls = this._expectSlowAPI ? 8 : 3;
        const minSeconds = this._expectSlowAPI ? 120 : 45;
        const sustained = this._consecutiveDegradedPolls >= minPolls
            || (GLib.get_monotonic_time() - this._degradedSince) >= minSeconds * 1e6;
        if (!sustained)
            return;
        this._lastNotifiedConnectionState = state;
        const messages = {
            [State.DISCONNECTED]: [_('Equipo desconectado'), _('Se perdió o detuvo la conexión con %s.')],
            [State.UNDEPLOYED]: [_('MyDGX no desplegado'), _('El túnel con %s funciona, pero la API MyDGX no responde.')],
            [State.POWERED_OFF]: [_('Equipo apagado'), _('%s ha dejado de responder por API y SSH.')],
            [State.SATURATED]: [_('Spark saturado'), _('%s se está quedando sin memoria; para un modelo o cancela el trabajo de ComfyUI.')],
            [State.UNRESPONSIVE]: [_('MyDGX tarda en responder'), _('%s responde por SSH, pero la API de MyDGX no contesta a tiempo.')],
        };
        const [title, body] = messages[state] ?? [];
        if (title)
            this._notify(title, fmt(body, alias));
    }
}
