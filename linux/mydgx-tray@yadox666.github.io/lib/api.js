import GLib from 'gi://GLib';
import Gio from 'gi://Gio';
import Soup from 'gi://Soup?version=3.0';

import {baseURL, expandHome} from './config.js';
import {_, fmt} from './i18n.js';

Gio._promisify(Soup.Session.prototype, 'send_and_read_async', 'send_and_read_finish');

const IDENTIFIER = /^[A-Za-z0-9_-]+$/;
const USER_AGENT = 'MyDGXTray-GNOME';
const decoder = new TextDecoder();
const encoder = new TextEncoder();

export class ApiError extends Error {
    constructor(message, {status = 0, timeout = false, transient = false, tls = false} = {}) {
        super(message);
        this.status = status;
        this.timeout = timeout;
        this.transient = transient || timeout;
        this.tls = tls;
    }
}

function isTimeout(error) {
    return error instanceof GLib.Error && error.matches(Gio.IOErrorEnum, Gio.IOErrorEnum.TIMED_OUT);
}

function matchesIOError(error, name) {
    const code = Gio.IOErrorEnum[name];
    return code !== undefined && error.matches(Gio.IOErrorEnum, code);
}

function isTransient(error) {
    if (!(error instanceof GLib.Error))
        return false;
    return isTimeout(error)
        || matchesIOError(error, 'CONNECTION_CLOSED')
        || matchesIOError(error, 'BROKEN_PIPE')
        || matchesIOError(error, 'CONNECTION_REFUSED')
        || matchesIOError(error, 'HOST_UNREACHABLE')
        || matchesIOError(error, 'NETWORK_UNREACHABLE');
}

function isTLSFailure(error) {
    return error instanceof GLib.Error && error.domain === Gio.TlsError.quark();
}

function checkIdentifier(value) {
    if (!IDENTIFIER.test(value ?? ''))
        throw new ApiError(_('El identificador del perfil no es válido.'));
    return value;
}

function detailMessage(text, status) {
    try {
        const detail = JSON.parse(text)?.detail;
        if (typeof detail === 'string' && detail)
            return detail;
    } catch {
        // Not JSON.
    }
    return fmt(_('MyDGX devolvió HTTP %d.'), status);
}

export class MyDGXClient {
    constructor(connection, apiKey, {timeoutSeconds = 15} = {}) {
        this._base = baseURL(connection);
        this._apiKey = apiKey;
        this._timeoutSeconds = timeoutSeconds;
        this._session = new Soup.Session({timeout: timeoutSeconds, user_agent: USER_AGENT});
        // Switching image or video off waits for ComfyUI to stop and unload.
        this._slowSession = new Soup.Session({timeout: Math.max(90, timeoutSeconds), user_agent: USER_AGENT});
        // Plain http (through the SSH tunnel) has no TLS to pin, so a stale CA path must not block it.
        const ca = this._base.startsWith('https:') ? expandHome(connection.caCertificatePath ?? '') : '';
        if (ca) {
            try {
                this._session.tls_database = Gio.TlsFileDatabase.new(ca);
                this._slowSession.tls_database = this._session.tls_database;
            } catch {
                throw new ApiError(_('El certificado CA configurado no es válido.'), {tls: true});
            }
        }
    }

    abort() {
        this._session.abort();
        this._slowSession.abort();
    }

    async _request(method, path, body = null, session = this._session) {
        const message = Soup.Message.new(method, `${this._base}${path}`);
        if (!message)
            throw new ApiError(_('La URL de MyDGX no es válida.'));
        message.request_headers.append('Accept', 'application/json');
        if (this._apiKey)
            message.request_headers.append('X-MyDGX-Key', this._apiKey);
        if (body !== null) {
            message.set_request_body_from_bytes('application/json',
                new GLib.Bytes(encoder.encode(JSON.stringify(body))));
        }
        let bytes;
        try {
            bytes = await session.send_and_read_async(message, GLib.PRIORITY_DEFAULT, null);
        } catch (error) {
            throw new ApiError(error.message, {
                timeout: isTimeout(error),
                transient: isTransient(error),
                tls: isTLSFailure(error),
            });
        }
        const text = decoder.decode(bytes.get_data() ?? new Uint8Array());
        const status = message.get_status();
        if (status < 200 || status > 299)
            throw new ApiError(detailMessage(text, status), {status});
        try {
            return text ? JSON.parse(text) : {};
        } catch {
            throw new ApiError(_('MyDGX devolvió una respuesta no válida.'));
        }
    }

    overview() {
        return this._request('GET', '/api/overview');
    }

    profiles() {
        return this._request('GET', '/api/profiles');
    }

    health() {
        return this._request('GET', '/api/health');
    }

    runtimePlan(profileID) {
        return this._request('GET', `/api/profiles/${checkIdentifier(profileID)}/runtime-plan`);
    }

    async start(profileID) {
        const response = await this._request('POST', `/api/profiles/${checkIdentifier(profileID)}/start`, {});
        return checkIdentifier(response.job_id);
    }

    job(jobID) {
        return this._request('GET', `/api/jobs/${checkIdentifier(jobID)}`);
    }

    async jobs() {
        const response = await this._request('GET', '/api/jobs');
        return Array.isArray(response) ? response : (response.jobs ?? []);
    }

    stopProfile(profileID) {
        return this._request('POST', `/api/profiles/${checkIdentifier(profileID)}/stop`, {});
    }

    codingSkills() {
        return this._request('GET', '/api/coding-skills');
    }

    codingSkillBundle(agent, ids = []) {
        const selected = ids.filter(id => /^[a-z0-9][a-z0-9-]{0,62}$/.test(id)).join(',');
        return this._request('GET', `/api/coding-skills/bundle?agent=${checkIdentifier(agent)}&ids=${encodeURIComponent(selected)}`);
    }

    stopQuickModel(model) {
        return this._request('POST', '/api/models/quick/stop', {
            source: model.engine === 'ollama' ? 'ollama' : 'huggingface',
            model_id: model.model_ref,
        });
    }

    /** Frees inference memory; the chat model, the Default profile and the services keep running. */
    stopAllModels() {
        return this._request('POST', '/api/models/stop-all', {});
    }

    releaseComfyUI() {
        return this._request('POST', '/api/models/comfyui/release', {});
    }

    memoryMode() {
        return this._request('GET', '/api/memory-mode');
    }

    /** Stops ComfyUI as a whole (memory mode) or starts it again. The backend keeps it stopped across restarts. */
    setComfyUIService(running) {
        const action = running ? 'start' : 'stop';
        return this._request('POST', '/api/memory-mode/services/comfyui', {action, confirm: `${action} comfyui`});
    }

    /** Main image/video switch: off stops that kind, frees its memory and keeps it free until it is on again. */
    setComfyUIPower(kind, enabled) {
        return this._request('PUT', `/api/comfyui/power/${checkComfyUIKind(kind)}`, {enabled: Boolean(enabled)}, this._slowSession);
    }

    comfyUIModels(kind) {
        return this._request('GET', `/api/comfyui/${checkComfyUIKind(kind)}-models`);
    }

    setComfyUIModel(kind, id, enabled) {
        if (!CHOICE.test(id ?? ''))
            throw new ApiError(_('El identificador del perfil no es válido.'));
        return this._request('PUT', `/api/comfyui/${checkComfyUIKind(kind)}-model`, {id, enabled: Boolean(enabled)});
    }
}

const CHOICE = /^[A-Za-z0-9._-]{1,80}$/;

function checkComfyUIKind(kind) {
    if (kind !== 'image' && kind !== 'video')
        throw new ApiError(_('El identificador del perfil no es válido.'));
    return kind;
}

const probeSessions = new Map();

function probeSession(timeoutSeconds) {
    if (!probeSessions.has(timeoutSeconds))
        probeSessions.set(timeoutSeconds, new Soup.Session({timeout: timeoutSeconds, user_agent: USER_AGENT}));
    return probeSessions.get(timeoutSeconds);
}

/** Any HTTP answer counts: the forward is alive even when the service returns an error. */
export async function httpReachable(url, timeoutSeconds = 1) {
    const message = Soup.Message.new('GET', url);
    if (!message)
        return false;
    try {
        await probeSession(timeoutSeconds).send_and_read_async(message, GLib.PRIORITY_DEFAULT, null);
        return message.get_status() > 0;
    } catch {
        return false;
    }
}

export async function getJSON(url, timeoutSeconds = 4) {
    const session = new Soup.Session({timeout: timeoutSeconds, user_agent: USER_AGENT});
    const message = Soup.Message.new('GET', url);
    if (!message)
        throw new ApiError(_('La URL de MyDGX no es válida.'));
    message.request_headers.append('Accept', 'application/json');
    const bytes = await session.send_and_read_async(message, GLib.PRIORITY_DEFAULT, null);
    const status = message.get_status();
    if (status !== 200)
        throw new ApiError(fmt(_('MyDGX devolvió HTTP %d.'), status), {status});
    return JSON.parse(decoder.decode(bytes.get_data() ?? new Uint8Array()));
}

export function abortProbes() {
    for (const session of probeSessions.values())
        session.abort();
    probeSessions.clear();
}
