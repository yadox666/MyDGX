import {_, fmt, formatGB} from './i18n.js';
import {exceedsLLMLimit} from './model.js';

// Logic behind the "Perfiles y memoria" window (profiles.js), shared with MyDGXTray's
// ProfilesLogic.swift: categories, whether a stopped profile can start, and the memory bar.

export const CATEGORIES = [
    {id: 'all', title: () => _('Todos'), icon: 'view-grid-symbolic'},
    {id: 'chat', title: () => _('Chat'), icon: 'user-available-symbolic'},
    {id: 'vision', title: () => _('Visión'), icon: 'view-reveal-symbolic'},
    {id: 'image', title: () => _('Imagen'), icon: 'image-x-generic-symbolic'},
    {id: 'video', title: () => _('Vídeo'), icon: 'video-x-generic-symbolic'},
    {id: 'voice', title: () => _('Voz'), icon: 'audio-input-microphone-symbolic'},
    {id: 'tools', title: () => _('Búsqueda y privacidad'), icon: 'system-search-symbolic'},
];

const PRIMARY_ORDER = ['video', 'image', 'vision', 'chat', 'voice', 'tools'];

export function categoryForTask(task) {
    switch (task) {
    case 'vision': return 'vision';
    case 'image-generation': return 'image';
    case 'video-generation': return 'video';
    case 'asr':
    case 'tts': return 'voice';
    case 'embeddings':
    case 'reranking':
    case 'redaction': return 'tools';
    default: return 'chat';
    }
}

/** Every category a profile serves; a chat profile with an image model shows under both. */
export function categoriesOf(profile) {
    const tasks = (profile.models ?? []).filter(model => model.enabled !== false).map(model => model.task ?? 'chat');
    return new Set((tasks.length ? tasks : [profile.task ?? 'chat']).map(categoryForTask));
}

/** The category used for the profile's icon: the most specific thing it does. */
export function primaryCategory(profile) {
    const found = categoriesOf(profile);
    return PRIMARY_ORDER.find(id => found.has(id)) ?? 'chat';
}

export function matchesCategory(profile, category) {
    return category === 'all' || categoriesOf(profile).has(category);
}

/**
 * {kind: 'ready', needsDownload} | {kind: 'slotsFull', used, limit} |
 * {kind: 'needsRoom', hint, oneClick} | {kind: 'blocked'}
 */
export function availability(profile, runtime) {
    const plan = profile.runtime_plan;
    if (!plan || plan.fits !== false)
        return {kind: 'ready', needsDownload: profile.downloaded === false};
    if (exceedsLLMLimit(plan)) {
        const limit = plan.max_llm_slots ?? runtime?.max_llm_slots ?? 2;
        return {kind: 'slotsFull', used: runtime?.llm_slots ?? limit, limit};
    }
    const hint = plan.unload_hint;
    if (hint && !(plan.alias_conflicts ?? []).length && !(plan.port_conflicts ?? []).length)
        return {kind: 'needsRoom', hint, oneClick: hint.kind === 'profile' || hint.id === 'comfyui'};
    return {kind: 'blocked'};
}

/** Startable profiles first, then the ones that need a step from the user. */
export function sortRank(state) {
    switch (state.kind) {
    case 'ready': return state.needsDownload ? 1 : 0;
    case 'needsRoom': return state.oneClick ? 2 : 3;
    case 'slotsFull': return 4;
    default: return 5;
    }
}

/** Plain-language reason a profile can't start, without MiB or preflight jargon. */
export function blockedReason(profile) {
    const plan = profile.runtime_plan;
    if (!plan)
        return _('No disponible ahora');
    const ports = plan.port_conflicts ?? [];
    if (ports.length)
        return fmt(_('Otro perfil en marcha usa su mismo puerto (%s). Detén ese perfil primero.'), ports[0]);
    if ((plan.alias_conflicts ?? []).length)
        return _('Otro perfil en marcha ya publica un modelo con el mismo nombre. Detén ese perfil primero.');
    const own = profile.memory_plan?.required_mb;
    if (own && own > plan.capacity_mb)
        return _('Es demasiado grande para la memoria de este equipo.');
    const short = Math.max(plan.required_mb - plan.capacity_mb,
        plan.incremental_mb + plan.reserve_mb - plan.available_mb);
    if (short > 0)
        return fmt(_('No cabe con lo que está en marcha: faltan ≈ %s. Detén algún perfil o pulsa «Parar todos los modelos».'), formatGB(short));
    return _('No disponible ahora');
}

export const MAX_MODEL_SEGMENTS = 6;
/** Idle engines (Ollama with nothing loaded, an empty vLLM) count as services, not as models. */
export const MIN_MODEL_BYTES = 256 * 1048576;
const MODEL_KINDS = new Set(['llama-server', 'vllm', 'sglang', 'trtllm', 'cuda', 'ollama']);

/** Slices of the unified-memory bar: [{id, label, bytes, kind, index}], adding up to the total. */
export function memorySegments(memory) {
    let models = [];
    let images = 0;
    let services = 0;
    for (const runtime of memory.runtimes ?? []) {
        const bytes = Number(runtime.bytes) || 0;
        if (bytes <= 0)
            continue;
        if (runtime.kind === 'comfyui')
            images += bytes;
        else if (MODEL_KINDS.has(runtime.kind) && bytes >= MIN_MODEL_BYTES)
            models.push({label: runtime.kind === 'ollama' ? 'Ollama' : runtime.name || runtime.kind, bytes});
        else
            services += bytes;
    }
    models.sort((a, b) => b.bytes - a.bytes);
    if (models.length > MAX_MODEL_SEGMENTS) {
        const rest = models.slice(MAX_MODEL_SEGMENTS - 1).reduce((sum, item) => sum + item.bytes, 0);
        models = [...models.slice(0, MAX_MODEL_SEGMENTS - 1), {label: _('Otros modelos'), bytes: rest}];
    }
    const result = models.map((item, index) => ({id: `model-${index}`, kind: 'model', index, ...item}));
    if (images > 0)
        result.push({id: 'images', kind: 'images', label: _('Imagen y vídeo (ComfyUI)'), bytes: images});
    if (services > 0)
        result.push({id: 'services', kind: 'services', label: _('Servicios de MyDGX'), bytes: services});
    const system = (Number(memory.system_bytes) || 0) + (Number(memory.driver_bytes) || 0);
    if (system > 0)
        result.push({id: 'system', kind: 'system', label: _('Sistema'), bytes: system});
    const cache = Number(memory.cache_bytes) || 0;
    if (cache > 0)
        result.push({id: 'cache', kind: 'cache', label: _('Caché (se libera sola)'), bytes: cache});
    const used = result.reduce((sum, item) => sum + item.bytes, 0);
    const free = Math.max(0, (Number(memory.total) || 0) - used);
    if (free > 0)
        result.push({id: 'free', kind: 'free', label: _('Libre'), bytes: free});
    return result;
}
