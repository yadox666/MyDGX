// "Perfiles y memoria": start, stop and free memory without knowing what a GGUF is.
// Started from the panel menu with `gjs -m profiles.js`; GNOME Shell can't host regular windows.
// Ported from ProfilesManagerView.swift in MyDGXTray; the logic lives in lib/profiles.js.
import Adw from 'gi://Adw?version=1';
import GLib from 'gi://GLib';
import Gdk from 'gi://Gdk?version=4.0';
import Gio from 'gi://Gio';
import Gtk from 'gi://Gtk?version=4.0';
import Pango from 'gi://Pango';
import System from 'system';

import * as Config from './lib/config.js';
import {MyDGXClient} from './lib/api.js';
import {readApiKey} from './lib/credentials.js';
import {_, fmt, formatBytes, formatGB, setLanguage} from './lib/i18n.js';
import {quickModelLabel, isProfileReadOnly} from './lib/model.js';
import * as Logic from './lib/profiles.js';

const EXTENSION_DIR = GLib.path_get_dirname(GLib.filename_from_uri(import.meta.url)[0]);
const REFRESH_SECONDS = 6;
const MEDIA_REFRESH_SECONDS = 15;
const JOB_TIMEOUT_SECONDS = 30 * 60;

const COLORS = {
    model: ['#3584e4', '#9141ac', '#2190a4', '#613583', '#d56199', '#26a269'],
    images: '#ff7800',
    services: '#865e3c',
    system: '#77767b',
    cache: 'rgba(154,153,150,0.45)',
    free: 'rgba(154,153,150,0.12)',
};
const STATUS = {ok: '#26a269', info: '#3584e4', warn: '#c64600', error: '#e01b24'};

const CSS = `
.mydgx-tile { border-radius: 10px; min-width: 38px; min-height: 38px; color: white; }
.mydgx-tile-chat { background: #3584e4; }
.mydgx-tile-vision { background: #2190a4; }
.mydgx-tile-image { background: #d56199; }
.mydgx-tile-video { background: #9141ac; }
.mydgx-tile-voice { background: #e66100; }
.mydgx-tile-tools { background: #77767b; }
.mydgx-pill { border-radius: 999px; padding: 1px 9px; font-size: 0.85em; font-weight: 600;
    background: alpha(@accent_bg_color, 0.15); color: @accent_color; }
.mydgx-pill-dim { background: alpha(currentColor, 0.1); color: alpha(currentColor, 0.75); }
.mydgx-pill-warn { background: alpha(#e5a50a, 0.2); color: #c64600; }
.mydgx-pill-ok { background: alpha(#26a269, 0.18); color: #26a269; }
.mydgx-card { padding: 16px; }
.mydgx-starting { padding: 14px 16px; border-radius: 12px; background: alpha(@accent_bg_color, 0.12); }
.mydgx-big { font-size: 1.45em; font-weight: 700; }
.mydgx-chip { border-radius: 999px; padding: 3px 12px; }
.mydgx-chip:checked { background: @accent_bg_color; color: @accent_fg_color; }
.mydgx-size { font-feature-settings: "tnum"; }
`;

function escape(text) {
    return GLib.markup_escape_text(String(text ?? ''), -1);
}

function rgba(spec) {
    const color = new Gdk.RGBA();
    color.parse(spec);
    return color;
}

function statusMarkup(text, color) {
    return `<span foreground="${color}">●</span> ${escape(text)}`;
}

function label(text, params = {}) {
    return new Gtk.Label({label: text, xalign: 0, wrap: true, ...params});
}

function pill(text, style = '') {
    return new Gtk.Label({label: text, css_classes: ['mydgx-pill', ...(style ? [style] : [])], valign: Gtk.Align.CENTER});
}

function categoryTile(category) {
    const info = Logic.CATEGORIES.find(item => item.id === category) ?? Logic.CATEGORIES[1];
    const box = new Gtk.CenterBox({css_classes: ['mydgx-tile', `mydgx-tile-${info.id}`], valign: Gtk.Align.CENTER,
        halign: Gtk.Align.CENTER, hexpand: false});
    box.set_center_widget(new Gtk.Image({icon_name: info.icon, pixel_size: 18}));
    return box;
}

function section(title, icon, suffix = null) {
    const box = new Gtk.Box({orientation: Gtk.Orientation.VERTICAL, spacing: 10});
    const header = new Gtk.Box({spacing: 8});
    header.append(new Gtk.Image({icon_name: icon, pixel_size: 18}));
    header.append(new Gtk.Label({label: title, css_classes: ['title-3'], xalign: 0, hexpand: true}));
    if (suffix)
        header.append(suffix);
    box.append(header);
    return box;
}

function boxedList() {
    return new Gtk.ListBox({selection_mode: Gtk.SelectionMode.NONE, css_classes: ['boxed-list']});
}

function messageRow(text) {
    const row = new Adw.ActionRow({title: escape(text), activatable: false});
    row.add_css_class('dim-label');
    return row;
}

function profileSubtitle(profile, statusLine) {
    const labels = profile.model_labels ?? (profile.models ?? []).filter(m => m.enabled !== false).map(quickModelLabel);
    const parts = labels.length ? [escape(labels.join(' · '))] : [];
    parts.push(statusLine);
    return parts.join('\n');
}

function sizeLabel(profile) {
    const mb = profile.memory_plan?.required_mb;
    if (!mb)
        return null;
    const widget = new Gtk.Label({label: `≈ ${formatGB(mb)}`, css_classes: ['dim-label', 'mydgx-size'],
        valign: Gtk.Align.CENTER});
    widget.set_tooltip_text(_('Memoria aproximada que usa este perfil.'));
    return widget;
}

class ProfilesWindow {
    constructor(app) {
        this._app = app;
        this._overview = null;
        this._profiles = [];
        this._runtime = null;
        this._reports = {};
        this._reportsLoaded = false;
        this._expanded = new Set();
        this._category = 'all';
        this._search = '';
        this._busy = false;
        this._starting = null;
        this._error = null;
        this._timers = [];
        this._client = null;
        this._connection = null;
        this._build();
    }

    present() {
        this._window.present();
    }

    // ---- layout -----------------------------------------------------------------------------

    _build() {
        this._window = new Adw.ApplicationWindow({
            application: this._app,
            title: _('Perfiles y memoria'),
            default_width: 800,
            default_height: 780,
            width_request: 560,
            height_request: 480,
        });
        this._window.connect('close-request', () => {
            for (const id of this._timers)
                GLib.source_remove(id);
            this._timers = [];
            this._client?.abort();
            return false;
        });

        const toolbar = new Adw.ToolbarView();
        const header = new Adw.HeaderBar();
        this._title = new Adw.WindowTitle({title: _('Perfiles y memoria'), subtitle: ''});
        header.set_title_widget(this._title);
        this._refreshButton = new Gtk.Button({icon_name: 'view-refresh-symbolic', tooltip_text: _('Actualizar')});
        this._refreshButton.connect('clicked', () => this._refresh(true));
        header.pack_start(this._refreshButton);
        const dashboard = new Gtk.Button({label: _('Dashboard'), tooltip_text: _('Abrir Dashboard')});
        dashboard.connect('clicked', () => {
            if (this._connection)
                new Gtk.UriLauncher({uri: Config.dashboardURL(this._connection)}).launch(this._window, null, null);
        });
        header.pack_end(dashboard);
        toolbar.add_top_bar(header);

        this._banner = new Adw.Banner({button_label: _('Ocultar'), revealed: false});
        this._banner.connect('button-clicked', () => {
            this._error = null;
            this._banner.revealed = false;
        });
        toolbar.add_top_bar(this._banner);

        this._toasts = new Adw.ToastOverlay();
        const scroller = new Gtk.ScrolledWindow({hscrollbar_policy: Gtk.PolicyType.NEVER, vexpand: true});
        const clamp = new Adw.Clamp({maximum_size: 920, tightening_threshold: 700});
        this._content = new Gtk.Box({orientation: Gtk.Orientation.VERTICAL, spacing: 22,
            margin_top: 18, margin_bottom: 24, margin_start: 18, margin_end: 18});
        clamp.set_child(this._content);
        scroller.set_child(clamp);
        this._toasts.set_child(scroller);
        toolbar.set_content(this._toasts);
        this._window.set_content(toolbar);

        this._startingBox = this._buildStarting();
        this._memoryBox = this._buildMemory();
        this._runningBox = section(_('En marcha'), 'media-playback-start-symbolic', this._slotsPill = pill(''));
        this._slotsPill.set_tooltip_text(_('Perfiles y modelos rápidos que pueden estar cargados a la vez.'));
        this._runningList = boxedList();
        this._runningBox.append(this._runningList);
        this._availableBox = this._buildAvailable();
        this._mediaBox = this._buildMedia();
        this._offline = new Adw.StatusPage({
            icon_name: 'network-offline-symbolic',
            title: _('Sin conexión con el equipo'),
            description: _('Cuando MyDGX vuelva a responder verás aquí los perfiles y la memoria.'),
            visible: false,
        });
        const retry = new Gtk.Button({label: _('Reintentar'), halign: Gtk.Align.CENTER, css_classes: ['pill', 'suggested-action']});
        retry.connect('clicked', () => this._refresh(true));
        this._offline.set_child(retry);
        for (const widget of [this._offline, this._startingBox, this._memoryBox, this._runningBox, this._availableBox, this._mediaBox])
            this._content.append(widget);
    }

    _buildStarting() {
        const box = new Gtk.Box({orientation: Gtk.Orientation.VERTICAL, spacing: 6, css_classes: ['mydgx-starting'], visible: false});
        const top = new Gtk.Box({spacing: 10});
        top.append(new Gtk.Spinner({spinning: true}));
        this._startingTitle = label('', {css_classes: ['heading'], hexpand: true});
        top.append(this._startingTitle);
        box.append(top);
        this._startingMessage = label('', {css_classes: ['dim-label']});
        box.append(this._startingMessage);
        this._startingProgress = new Gtk.ProgressBar({visible: false});
        box.append(this._startingProgress);
        box.append(label(_('Puedes cerrar esta ventana: el arranque sigue y te avisaremos al terminar.'),
            {css_classes: ['caption', 'dim-label']}));
        return box;
    }

    _buildMemory() {
        const box = section(_('Memoria'), 'computer-symbolic');
        const card = new Gtk.Box({orientation: Gtk.Orientation.VERTICAL, spacing: 12, css_classes: ['card', 'mydgx-card']});
        const headline = new Gtk.Box({spacing: 8});
        this._memoryHeadline = label('', {css_classes: ['mydgx-big'], wrap: false});
        this._memoryTotal = label('', {css_classes: ['dim-label'], valign: Gtk.Align.BASELINE_FILL});
        headline.append(this._memoryHeadline);
        headline.append(this._memoryTotal);
        card.append(headline);

        this._segments = [];
        this._memoryBar = new Gtk.DrawingArea({content_height: 24, hexpand: true, has_tooltip: true});
        this._memoryBar.set_draw_func((_area, cr, width, height) => this._drawMemory(cr, width, height));
        this._memoryBar.connect('query-tooltip', (_area, x, _y, _keyboard, tooltip) => {
            const segment = this._segmentAt(x);
            if (!segment)
                return false;
            tooltip.set_text(`${segment.label}: ${formatBytes(segment.bytes)}`);
            return true;
        });
        card.append(this._memoryBar);

        this._legend = new Gtk.FlowBox({selection_mode: Gtk.SelectionMode.NONE, column_spacing: 18, row_spacing: 4,
            max_children_per_line: 3, min_children_per_line: 1, homogeneous: true});
        card.append(this._legend);
        card.append(label(_('«Disponible» incluye la caché: el sistema la devuelve sola cuando un modelo necesita sitio.'),
            {css_classes: ['caption', 'dim-label']}));
        card.append(new Gtk.Separator());

        const actions = new Gtk.Box({spacing: 10});
        this._stopAllButton = new Gtk.Button({label: _('Parar todos los modelos…'),
            tooltip_text: _('Libera memoria sin tocar el modelo del chat ni el perfil Default.')});
        this._stopAllButton.connect('clicked', () => this._confirmStopAll());
        this._releaseButton = new Gtk.Button({label: _('Vaciar imagen y vídeo…'),
            tooltip_text: _('Descarga de la memoria los modelos de imagen y vídeo hasta la próxima generación.')});
        this._releaseButton.connect('clicked', () => this._confirmReleaseComfyUI());
        this._comfyServiceButton = new Gtk.Button({visible: false});
        this._comfyServiceButton.connect('clicked', () => this._toggleComfyUIService());
        actions.append(this._stopAllButton);
        actions.append(this._releaseButton);
        actions.append(this._comfyServiceButton);
        card.append(actions);
        box.append(card);
        return box;
    }

    _buildAvailable() {
        const box = section(_('Disponibles'), 'view-list-symbolic');
        const search = new Gtk.SearchEntry({placeholder_text: _('Buscar por nombre o modelo'), hexpand: true});
        search.connect('search-changed', () => {
            this._search = search.text.trim().toLowerCase();
            this._renderAvailable();
        });
        box.append(search);
        this._chips = new Gtk.Box({spacing: 6});
        box.append(new Gtk.ScrolledWindow({child: this._chips, vscrollbar_policy: Gtk.PolicyType.NEVER,
            hscrollbar_policy: Gtk.PolicyType.EXTERNAL}));
        this._availableList = boxedList();
        box.append(this._availableList);
        return box;
    }

    _buildMedia() {
        const box = section(_('Imagen y vídeo'), 'applications-graphics-symbolic');
        box.append(label(_('Modelos que el chat (Open WebUI) usa para crear imágenes y vídeos. Se cargan en memoria al generar y puedes vaciarlos cuando necesites sitio.'),
            {css_classes: ['dim-label']}));
        this._mediaLists = {};
        this._powerSwitches = {};
        this._powerLabels = {};
        this._powerPending = null;
        for (const kind of ['image', 'video']) {
            const heading = new Gtk.Box({spacing: 8, margin_top: 6});
            heading.append(new Gtk.Image({icon_name: kind === 'image' ? 'image-x-generic-symbolic' : 'video-x-generic-symbolic'}));
            heading.append(new Gtk.Label({label: kind === 'image' ? _('Imagen') : _('Vídeo'), css_classes: ['heading'], xalign: 0, hexpand: true}));
            this._powerLabels[kind] = new Gtk.Label({css_classes: ['caption', 'dim-label']});
            heading.append(this._powerLabels[kind]);
            const power = new Gtk.Switch({
                valign: Gtk.Align.CENTER, visible: false,
                tooltip_text: _('Al apagarlo se detiene lo que esté generando, se libera su memoria y no se vuelve a cargar hasta que lo enciendas.'),
            });
            power.update_property([Gtk.AccessibleProperty.LABEL], [kind === 'image' ? _('Imagen') : _('Vídeo')]);
            power.connect('notify::active', () => {
                // Rendering also moves the switch; only a change against the report comes from the user.
                if (this._powerPending || !this._reports[kind] || power.active === !this._reports[kind].paused)
                    return;
                this._setMediaPower(kind, power.active).catch(logError);
            });
            this._powerSwitches[kind] = power;
            heading.append(power);
            box.append(heading);
            const list = boxedList();
            this._mediaLists[kind] = list;
            box.append(list);
        }
        box.append(label(_('Cambiar la selección vacía la memoria de imagen y vídeo; el modelo nuevo se carga solo.'),
            {css_classes: ['caption', 'dim-label']}));
        return box;
    }

    // ---- data -------------------------------------------------------------------------------

    async start() {
        this._render();
        await this._connect();
        await this._refresh(true);
        this._timers.push(GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, REFRESH_SECONDS, () => {
            if (!this._busy)
                this._refresh(false).catch(logError);
            return GLib.SOURCE_CONTINUE;
        }));
        this._timers.push(GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, MEDIA_REFRESH_SECONDS, () => {
            this._loadReports().catch(logError);
            return GLib.SOURCE_CONTINUE;
        }));
    }

    async _connect() {
        const config = Config.loadConfig();
        this._connection = Config.activeConnection(config);
        if (!this._connection)
            throw new Error(_('No hay ningún equipo configurado.'));
        const apiKey = await readApiKey(this._connection.apiKeyAccount);
        this._client = new MyDGXClient(this._connection, apiKey, {timeoutSeconds: 30});
        this._title.subtitle = this._connection.alias ?? '';
    }

    async _refresh(withReports) {
        if (!this._client)
            return;
        this._refreshButton.sensitive = false;
        try {
            const [overview, profiles] = await Promise.all([this._client.overview(), this._client.profiles()]);
            this._overview = overview;
            this._profiles = profiles.profiles ?? [];
            this._runtime = profiles.runtime ?? null;
            const settings = Config.loadSettings();
            setLanguage(settings.language, EXTENSION_DIR, overview.language ?? null);
            const instance = overview.host?.instance;
            this._title.subtitle = instance?.display_name ?? instance?.alias ?? this._connection.alias ?? '';
            if (withReports)
                await this._loadReports();
        } catch (error) {
            this._overview = null;
            this._offline.description = `${_('Cuando MyDGX vuelva a responder verás aquí los perfiles y la memoria.')}\n\n${error.message}`;
        } finally {
            this._refreshButton.sensitive = true;
        }
        this._render();
    }

    async _loadReports() {
        if (!this._client || !this._overview)
            return;
        try {
            const status = await this._client.memoryMode();
            this._comfyService = (status.services ?? []).find(service => service.id === 'comfyui') ?? null;
        } catch {
            // Keeps the last state; the backend may be restarting.
        }
        for (const kind of ['image', 'video']) {
            try {
                this._reports[kind] = await this._client.comfyUIModels(kind);
            } catch {
                // Keeps the last report; ComfyUI may be restarting.
            }
        }
        this._reportsLoaded = true;
        this._renderMedia();
    }

    // ---- rendering --------------------------------------------------------------------------

    _render() {
        const online = Boolean(this._overview);
        this._offline.visible = !online;
        for (const widget of [this._memoryBox, this._runningBox, this._availableBox, this._mediaBox])
            widget.visible = online;
        this._banner.title = this._error ? escape(this._error) : '';
        this._banner.revealed = Boolean(this._error);
        this._renderStarting();
        if (!online)
            return;
        this._renderMemory();
        this._renderRunning();
        this._renderChips();
        this._renderAvailable();
        this._renderMedia();
    }

    _renderStarting() {
        const starting = this._starting;
        this._startingBox.visible = Boolean(starting);
        if (!starting)
            return;
        this._startingTitle.label = fmt(_('Arrancando %s'), starting.name);
        this._startingMessage.label = starting.message || _('Preparando perfil…');
        const progress = Number(starting.progress);
        this._startingProgress.visible = Number.isFinite(progress) && progress > 0;
        this._startingProgress.fraction = Math.max(0, Math.min(1, progress / 100));
    }

    _renderMemory() {
        const memory = this._overview.memory;
        const metrics = this._overview.metrics ?? {};
        if (memory?.total) {
            this._segments = Logic.memorySegments(memory);
            this._memoryBytes = memory.total;
            this._memoryHeadline.label = fmt(_('%s disponibles'), formatBytes(memory.available));
            this._memoryTotal.label = fmt(_('de %s'), formatBytes(memory.total));
        } else {
            const total = Number(metrics.memory_total) || 0;
            const used = Number(metrics.memory_used) || 0;
            this._segments = total ? [{id: 'used', kind: 'system', label: _('Sistema'), bytes: used},
                {id: 'free', kind: 'free', label: _('Libre'), bytes: Math.max(0, total - used)}] : [];
            this._memoryBytes = total;
            this._memoryHeadline.label = fmt(_('%d%% en uso'), Number(metrics.memory_percent) || 0);
            this._memoryTotal.label = '';
        }
        this._memoryBar.queue_draw();
        this._legend.remove_all();
        for (const segment of this._segments) {
            const item = new Gtk.Box({spacing: 6});
            const dot = new Gtk.DrawingArea({content_width: 10, content_height: 10, valign: Gtk.Align.CENTER});
            dot.set_draw_func((_area, cr, width, height) => {
                const color = rgba(this._segmentColor(segment));
                cr.arc(width / 2, height / 2, Math.min(width, height) / 2, 0, 2 * Math.PI);
                cr.setSourceRGBA(color.red, color.green, color.blue, Math.max(color.alpha, segment.kind === 'free' ? 0.5 : 0));
                cr.fill();
                cr.$dispose();
            });
            item.append(dot);
            item.append(new Gtk.Label({label: segment.label, ellipsize: Pango.EllipsizeMode.END, xalign: 0, css_classes: ['caption'],
                tooltip_text: segment.label, max_width_chars: 26}));
            item.append(new Gtk.Label({label: formatBytes(segment.bytes), css_classes: ['caption', 'dim-label', 'mydgx-size']}));
            this._legend.append(item);
        }
        const comfy = this._comfyService;
        const comfyStopped = Boolean(comfy?.stopped_by_memory_mode);
        this._stopAllButton.sensitive = this._canAct;
        this._releaseButton.sensitive = this._canAct && !comfyStopped
            && Object.values(this._reports).some(report => report?.releasable);
        this._comfyServiceButton.visible = Boolean(comfy?.installed && (comfyStopped || comfy.active));
        this._comfyServiceButton.label = comfyStopped ? _('Reanudar ComfyUI') : _('Detener ComfyUI…');
        this._comfyServiceButton.tooltip_text = comfyStopped
            ? _('Vuelve a arrancar ComfyUI: la imagen y el vídeo del chat vuelven a funcionar.')
            : _('Para ComfyUI del todo y libera toda su memoria hasta que lo reanudes.');
        this._comfyServiceButton.sensitive = this._canAct;
    }

    _segmentColor(segment) {
        if (segment.kind === 'model')
            return COLORS.model[segment.index % COLORS.model.length];
        return COLORS[segment.kind] ?? COLORS.system;
    }

    _drawMemory(cr, width, height) {
        const total = Math.max(1, this._memoryBytes || 1);
        const radius = 6;
        cr.newSubPath();
        cr.arc(width - radius, radius, radius, -Math.PI / 2, 0);
        cr.arc(width - radius, height - radius, radius, 0, Math.PI / 2);
        cr.arc(radius, height - radius, radius, Math.PI / 2, Math.PI);
        cr.arc(radius, radius, radius, Math.PI, 3 * Math.PI / 2);
        cr.closePath();
        cr.clip();
        let x = 0;
        this._segmentBounds = [];
        for (const segment of this._segments) {
            const w = Math.max(2, width * segment.bytes / total);
            const color = rgba(this._segmentColor(segment));
            cr.setSourceRGBA(color.red, color.green, color.blue, color.alpha);
            cr.rectangle(x, 0, Math.max(1, w - 1), height);
            cr.fill();
            this._segmentBounds.push([x, x + w, segment]);
            x += w;
        }
        cr.$dispose();
    }

    _segmentAt(x) {
        return (this._segmentBounds ?? []).find(([start, end]) => x >= start && x < end)?.[2] ?? null;
    }

    get _canAct() {
        return !this._busy && !this._starting && !['queued', 'running', 'restoring'].includes(this._overview?.benchmark_suite?.status);
    }

    _isRunning(profile) {
        return (this._runtime?.profile_ids ?? []).includes(profile.id);
    }

    _renderRunning() {
        const used = this._runtime?.llm_slots ?? 0;
        const limit = this._runtime?.max_llm_slots ?? 2;
        this._slotsPill.label = fmt(_('%d de %d huecos'), used, limit);
        this._slotsPill.css_classes = ['mydgx-pill', used >= limit ? 'mydgx-pill-warn' : 'mydgx-pill-dim'];
        this._runningList.remove_all();
        const running = this._profiles.filter(p => this._isRunning(p) && p.id !== 'mydgx-quick');
        const quick = this._profiles.find(p => p.id === 'mydgx-quick' && this._isRunning(p))?.models ?? [];
        if (!running.length && !quick.length)
            this._runningList.append(messageRow(_('No hay ningún perfil en marcha. Arranca uno de la lista «Disponibles».')));
        for (const profile of running) {
            const row = new Adw.ActionRow({
                title: escape(profile.name),
                subtitle: profileSubtitle(profile, statusMarkup(_('Funcionando'), STATUS.ok)),
                subtitle_lines: 2,
            });
            row.add_prefix(categoryTile(Logic.primaryCategory(profile)));
            if (profile.active === 1 && !isProfileReadOnly(profile))
                row.add_suffix(pill(_('Arranca con el equipo')));
            if (isProfileReadOnly(profile))
                row.add_suffix(pill(_('Del sistema'), 'mydgx-pill-dim'));
            const size = sizeLabel(profile);
            if (size)
                row.add_suffix(size);
            const stop = new Gtk.Button({label: _('Detener'), valign: Gtk.Align.CENTER, css_classes: ['destructive-action'],
                sensitive: this._canAct});
            stop.connect('clicked', () => this._confirmStop(profile));
            row.add_suffix(stop);
            this._runningList.append(row);
        }
        for (const model of quick) {
            const row = new Adw.ActionRow({title: escape(quickModelLabel(model)),
                subtitle: escape(_('Modelo rápido, encendido desde la página Modelos'))});
            row.add_prefix(categoryTile('chat'));
            const off = new Gtk.Button({label: _('Apagar'), valign: Gtk.Align.CENTER, css_classes: ['destructive-action'],
                sensitive: this._canAct});
            off.connect('clicked', () => this._confirmStopQuick(model));
            row.add_suffix(off);
            this._runningList.append(row);
        }
    }

    get _stopped() {
        return this._profiles.filter(p => p.id !== 'mydgx-quick' && !this._isRunning(p));
    }

    _renderChips() {
        const present = new Set();
        for (const profile of this._stopped)
            Logic.categoriesOf(profile).forEach(id => present.add(id));
        const visible = Logic.CATEGORIES.filter(c => c.id === 'all' || present.has(c.id));
        if (!visible.some(c => c.id === this._category))
            this._category = 'all';
        const key = visible.map(c => c.id).join(',');
        if (key === this._chipsKey)
            return;
        this._chipsKey = key;
        for (let child = this._chips.get_first_child(); child; child = this._chips.get_first_child())
            this._chips.remove(child);
        let group = null;
        for (const category of visible) {
            const content = new Adw.ButtonContent({label: category.title(), icon_name: category.icon});
            const chip = new Gtk.ToggleButton({child: content, css_classes: ['mydgx-chip'], active: category.id === this._category});
            if (group)
                chip.set_group(group);
            group ??= chip;
            chip.connect('toggled', () => {
                if (chip.active) {
                    this._category = category.id;
                    this._renderAvailable();
                }
            });
            this._chips.append(chip);
        }
    }

    _renderAvailable() {
        this._availableList.remove_all();
        const stopped = this._stopped;
        const query = this._search;
        const matching = stopped.filter(profile => Logic.matchesCategory(profile, this._category) &&
            (!query || profile.name.toLowerCase().includes(query) ||
                (profile.model_labels ?? []).some(text => text.toLowerCase().includes(query))))
            .map(profile => ({profile, state: Logic.availability(profile, this._runtime)}))
            .sort((a, b) => Logic.sortRank(a.state) - Logic.sortRank(b.state) ||
                a.profile.name.localeCompare(b.profile.name, undefined, {numeric: true}));
        if (!stopped.length)
            this._availableList.append(messageRow(_('Todos tus perfiles están en marcha.')));
        else if (!matching.length)
            this._availableList.append(messageRow(_('Ningún perfil coincide con la búsqueda.')));
        for (const {profile, state} of matching) {
            const row = new Adw.ActionRow({
                title: escape(profile.name),
                subtitle: profileSubtitle(profile, this._statusLine(profile, state)),
                subtitle_lines: 3,
            });
            row.add_prefix(categoryTile(Logic.primaryCategory(profile)));
            if (profile.active === 1 && !isProfileReadOnly(profile))
                row.add_suffix(pill(_('Arranca con el equipo')));
            const size = sizeLabel(profile);
            if (size)
                row.add_suffix(size);
            row.add_suffix(this._startButton(profile, state));
            this._availableList.append(row);
        }
    }

    _statusLine(profile, state) {
        switch (state.kind) {
        case 'ready':
            return state.needsDownload
                ? statusMarkup(_('Se descargará al arrancar (puede tardar)'), STATUS.info)
                : statusMarkup(_('Listo para arrancar'), STATUS.ok);
        case 'slotsFull':
            return statusMarkup(fmt(_('Ya hay %d de %d en marcha: detén uno primero'), state.used, state.limit), STATUS.warn);
        case 'needsRoom':
            return statusMarkup(fmt(_('Falta memoria: cabe si detienes %s (≈ %s)'), state.hint.name,
                formatGB(state.hint.freed_mb)), STATUS.warn);
        default:
            return statusMarkup(Logic.blockedReason(profile), STATUS.error);
        }
    }

    _startButton(profile, state) {
        if (state.kind === 'ready') {
            const button = new Gtk.Button({label: _('Arrancar'), valign: Gtk.Align.CENTER, css_classes: ['suggested-action'],
                sensitive: this._canAct});
            button.connect('clicked', () => this._confirmStart(profile, state.needsDownload));
            return button;
        }
        if (state.kind === 'needsRoom' && state.oneClick) {
            const button = new Gtk.Button({label: _('Hacer sitio y arrancar…'), valign: Gtk.Align.CENTER,
                css_classes: ['suggested-action'], sensitive: this._canAct});
            button.connect('clicked', () => this._confirmMakeRoom(profile, state.hint));
            return button;
        }
        return new Gtk.Button({label: _('Arrancar'), valign: Gtk.Align.CENTER, sensitive: false});
    }

    _renderMedia() {
        if (!this._mediaLists)
            return;
        for (const kind of ['image', 'video']) {
            const list = this._mediaLists[kind];
            list.remove_all();
            const report = this._reports[kind];
            const pending = this._powerPending?.kind === kind ? this._powerPending : null;
            const power = this._powerSwitches[kind];
            power.visible = Boolean(report?.enabled);
            power.sensitive = !this._busy;
            if (report)
                power.active = pending ? pending.enabled : !report.paused;
            this._powerLabels[kind].label = pending
                ? (pending.enabled ? _('Encendiendo…') : _('Liberando memoria…')) : '';
            if (!report) {
                list.append(messageRow(this._reportsLoaded ? _('No disponible') : _('Cargando…')));
                continue;
            }
            if (this._comfyService?.stopped_by_memory_mode)
                list.append(messageRow(_('ComfyUI está detenido para liberar memoria. Pulsa «Reanudar ComfyUI» en Memoria para volver a generar.')));
            if (report.enabled && report.paused) {
                list.append(messageRow(_('Apagado: no ocupa memoria y el chat no puede generar hasta que lo enciendas.')));
                continue;
            }
            const selectedIDs = new Set(report.selected_ids ?? []);
            const installed = (report.models ?? []).filter(model => model.installed);
            const isSelected = model => selectedIDs.has(model.id) || model.in_use;
            const selectedCount = installed.filter(isSelected).length;
            if (!report.enabled)
                list.append(messageRow(_('ComfyUI no está instalado. Puedes instalarlo desde el Dashboard.')));
            else if (!installed.length)
                list.append(messageRow(_('Todavía no hay modelos descargados. Descárgalos desde el Dashboard.')));
            const expanded = this._expanded.has(kind);
            const shown = expanded ? installed : installed.filter(model => isSelected(model) || model.loaded);
            for (const model of shown) {
                const selected = isSelected(model);
                const details = [];
                if (model.size_gb)
                    details.push(`≈ ${Number(model.size_gb).toFixed(1)} GB`);
                if (model.loaded)
                    details.push(`<span foreground="${STATUS.ok}">● ${escape(_('En memoria'))}</span>`);
                const row = new Adw.SwitchRow({
                    title: escape(model.name),
                    subtitle: details.join(' · '),
                    active: selected,
                    sensitive: this._canAct && !(selected && selectedCount <= 1),
                    tooltip_text: selected && selectedCount <= 1
                        ? _('Debe quedar al menos un modelo en el chat.')
                        : _('Muestra u oculta este modelo en el selector de Open WebUI.'),
                });
                row.connect('notify::active', () => {
                    if (row.active === selected)
                        return;
                    // Rebuilding the list inside the row's own signal would destroy it mid-emission.
                    const enabled = row.active;
                    GLib.idle_add(GLib.PRIORITY_DEFAULT, () => {
                        this._setMediaModel(kind, model, enabled).catch(logError);
                        return GLib.SOURCE_REMOVE;
                    });
                });
                list.append(row);
            }
            if (installed.length > shown.length || expanded) {
                const more = new Adw.ActionRow({title: escape(expanded
                    ? _('Mostrar solo los que están en el chat')
                    : fmt(_('Mostrar los %d modelos descargados'), installed.length)), activatable: true});
                more.add_suffix(new Gtk.Image({icon_name: expanded ? 'go-up-symbolic' : 'go-down-symbolic'}));
                more.connect('activated', () => GLib.idle_add(GLib.PRIORITY_DEFAULT, () => {
                    if (expanded)
                        this._expanded.delete(kind);
                    else
                        this._expanded.add(kind);
                    this._renderMedia();
                    return GLib.SOURCE_REMOVE;
                }));
                list.append(more);
            }
            const missing = (report.models ?? []).length - installed.length;
            if (report.enabled && missing > 0) {
                const row = new Adw.ActionRow({title: escape(fmt(_('%d modelo(s) más para descargar en el Dashboard'), missing)),
                    activatable: true});
                row.add_css_class('dim-label');
                row.add_suffix(new Gtk.Image({icon_name: 'go-next-symbolic'}));
                row.connect('activated', () =>
                    new Gtk.UriLauncher({uri: Config.dashboardURL(this._connection)}).launch(this._window, null, null));
                list.append(row);
            }
        }
    }

    // ---- actions ----------------------------------------------------------------------------

    _toast(text) {
        this._toasts.add_toast(new Adw.Toast({title: escape(text), timeout: 4}));
    }

    _fail(error) {
        this._error = error?.message ?? String(error);
        this._render();
    }

    async _run(operation) {
        if (this._busy)
            return;
        this._busy = true;
        this._render();
        try {
            await operation();
            this._error = null;
        } catch (error) {
            this._error = error?.message ?? String(error);
        } finally {
            this._busy = false;
        }
        await this._refresh(true);
    }

    _confirm(heading, body, confirm, destructive = false) {
        return new Promise(resolve => {
            const dialog = new Adw.AlertDialog({heading, body});
            dialog.add_response('cancel', _('Cancelar'));
            dialog.add_response('ok', confirm);
            dialog.set_default_response('ok');
            dialog.set_close_response('cancel');
            dialog.set_response_appearance('ok', destructive ? Adw.ResponseAppearance.DESTRUCTIVE : Adw.ResponseAppearance.SUGGESTED);
            dialog.connect('response', (_dialog, response) => resolve(response === 'ok'));
            dialog.present(this._window);
        });
    }

    async _confirmStart(profile, needsDownload) {
        const extra = profile.runtime_plan?.incremental_mb ?? profile.memory_plan?.required_mb;
        const parts = [extra
            ? fmt(_('Usará unos %s más de memoria. Lo que ya está en marcha seguirá funcionando.'), formatGB(extra))
            : _('Lo que ya está en marcha seguirá funcionando.')];
        if (needsDownload)
            parts.push(_('Antes hay que descargar sus modelos; puede tardar bastante según tu conexión.'));
        if (!isProfileReadOnly(profile))
            parts.push(_('También arrancará solo la próxima vez que se encienda el equipo.'));
        if (await this._confirm(fmt(_('¿Arrancar %s?'), profile.name), parts.join('\n\n'), _('Arrancar')))
            await this._startProfile(profile);
    }

    async _confirmMakeRoom(profile, hint) {
        if (!await this._confirm(
            fmt(_('¿Detener %s para arrancar %s?'), hint.name, profile.name),
            fmt(_('%s dejará de estar disponible y se liberarán unos %s. Después arrancará %s.'), hint.name,
                formatGB(hint.freed_mb), profile.name),
            _('Detener y arrancar'), true))
            return;
        this._starting = {name: profile.name, message: fmt(_('Haciendo sitio: deteniendo %s…'), hint.name), progress: 0};
        this._render();
        try {
            if (hint.kind === 'profile')
                await this._client.stopProfile(hint.id);
            else if (hint.id === 'comfyui')
                await this._client.releaseComfyUI();
            else
                throw new Error(fmt(_('No se puede liberar %s desde aquí.'), hint.name));
            // The kernel reports the freed pages a moment after the process exits.
            await new Promise(resolve => GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, 2, () => {
                resolve();
                return GLib.SOURCE_REMOVE;
            }));
        } catch (error) {
            this._starting = null;
            this._fail(error);
            return;
        }
        this._starting = null;
        await this._startProfile(profile);
    }

    async _startProfile(profile) {
        this._starting = {name: profile.name, message: _('Preparando perfil…'), progress: 0};
        this._error = null;
        this._render();
        try {
            const plan = await this._client.runtimePlan(profile.id);
            if (plan.fits === false)
                throw new Error(Logic.blockedReason({...profile, runtime_plan: plan}));
            const jobID = await this._client.start(profile.id);
            const deadline = GLib.get_monotonic_time() + JOB_TIMEOUT_SECONDS * 1e6;
            let failures = 0;
            while (GLib.get_monotonic_time() < deadline) {
                await new Promise(resolve => GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, 1, () => {
                    resolve();
                    return GLib.SOURCE_REMOVE;
                }));
                let job;
                try {
                    job = await this._client.job(jobID);
                    failures = 0;
                } catch (error) {
                    if (++failures >= 10)
                        throw error;
                    continue;
                }
                this._starting = {name: profile.name, message: job.message, progress: job.progress};
                this._renderStarting();
                if (job.status === 'completed') {
                    this._toast(fmt(_('Perfil cargado: %s'), profile.name));
                    return;
                }
                if (['failed', 'cancelled'].includes(job.status))
                    throw new Error(job.message || _('Error al cargar el perfil'));
            }
            throw new Error(_('La carga del perfil superó el tiempo de espera.'));
        } catch (error) {
            this._error = error?.message ?? String(error);
        } finally {
            this._starting = null;
            await this._refresh(true);
        }
    }

    async _confirmStop(profile) {
        if (!await this._confirm(fmt(_('¿Detener %s?'), profile.name),
            _('Dejará de estar disponible en el chat y liberará su memoria. Podrás volver a arrancarlo cuando quieras.'),
            _('Detener'), true))
            return;
        await this._run(async () => {
            await this._client.stopProfile(profile.id);
            this._toast(fmt(_('Perfil detenido: %s'), profile.name));
        });
    }

    async _confirmStopQuick(model) {
        const name = quickModelLabel(model);
        if (!await this._confirm(fmt(_('¿Apagar %s?'), name), _('Se quitará del perfil Quick y liberará su memoria.'),
            _('Apagar'), true))
            return;
        await this._run(async () => {
            await this._client.stopQuickModel(model);
            this._toast(fmt(_('Modelo apagado: %s'), name));
        });
    }

    async _confirmStopAll() {
        if (!await this._confirm(_('¿Parar todos los modelos?'),
            _('Se detendrán los perfiles y modelos en marcha para liberar memoria. El modelo del chat y el perfil Default se mantienen, y los servicios (Open WebUI, ComfyUI…) siguen funcionando.'),
            _('Parar modelos'), true))
            return;
        await this._run(async () => {
            const result = await this._client.stopAllModels();
            const stopped = (result.stopped_profiles ?? []).length + (result.released_ollama ?? []).length;
            this._toast(stopped ? fmt(_('Memoria liberada: %d modelo(s) parados'), stopped) : _('No había modelos que parar'));
        });
    }

    async _confirmReleaseComfyUI() {
        if (!await this._confirm(_('¿Vaciar la memoria de imagen y vídeo?'),
            _('ComfyUI sacará sus modelos de la memoria. La próxima imagen o vídeo tardará un poco más en empezar.'),
            _('Vaciar')))
            return;
        await this._run(async () => {
            await this._client.releaseComfyUI();
            this._toast(_('Memoria de imagen y vídeo liberada'));
        });
    }

    async _toggleComfyUIService() {
        const comfy = this._comfyService;
        if (!comfy)
            return;
        const resume = Boolean(comfy.stopped_by_memory_mode);
        if (!resume && !await this._confirm(_('¿Detener ComfyUI?'),
            fmt(_('Se liberarán unos %s. La imagen y el vídeo del chat no funcionarán hasta que pulses «Reanudar ComfyUI». Sigue detenido aunque MyDGX se reinicie.'),
                formatBytes(comfy.bytes ?? 0)),
            _('Detener'), true))
            return;
        await this._run(async () => {
            await this._client.setComfyUIService(resume);
            this._toast(resume ? _('ComfyUI reanudado') : _('ComfyUI detenido: su memoria está libre'));
        });
    }

    async _setMediaPower(kind, enabled) {
        if (this._busy)
            return;
        this._powerPending = {kind, enabled};
        const messages = kind === 'image'
            ? [_('Imagen encendida'), _('Imagen apagada: su memoria se está liberando')]
            : [_('Vídeo encendido'), _('Vídeo apagado: su memoria se está liberando')];
        await this._run(async () => {
            try {
                await this._client.setComfyUIPower(kind, enabled);
                this._reports[kind] = {...this._reports[kind], paused: !enabled};
                this._toast(enabled ? messages[0] : messages[1]);
            } finally {
                this._powerPending = null;
            }
        });
    }

    async _setMediaModel(kind, model, enabled) {
        await this._run(async () => {
            await this._client.setComfyUIModel(kind, model.id, enabled);
            this._toast(fmt(enabled ? _('%s disponible en el chat') : _('%s retirado del chat'), model.name));
        });
    }
}

const app = new Adw.Application({
    application_id: 'io.github.yadox666.MyDGX.Profiles',
    flags: Gio.ApplicationFlags.DEFAULT_FLAGS,
});
let profilesWindow = null;
app.connect('startup', () => {
    const provider = new Gtk.CssProvider();
    provider.load_from_string(CSS);
    Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), provider,
        Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION);
    setLanguage(Config.loadSettings().language, EXTENSION_DIR);
});
app.connect('activate', () => {
    if (profilesWindow) {
        profilesWindow.present();
        return;
    }
    profilesWindow = new ProfilesWindow(app);
    profilesWindow.present();
    profilesWindow.start().catch(error => {
        profilesWindow._error = error?.message ?? String(error);
        profilesWindow._render();
    });
});
System.exit(app.run([System.programInvocationName]));
