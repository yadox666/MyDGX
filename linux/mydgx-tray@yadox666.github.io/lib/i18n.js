import GLib from 'gi://GLib';

// Spanish is the source language, as in MyDGXTray. locale/en.json (built by scripts/build-po.py)
// holds the English text; any system language other than Spanish falls back to English.
export const LANGUAGES = ['system', 'es', 'en'];

let translate = text => text;
let english = null;
let catalogPath = null;
let choice = 'system';
let spark = null;

/** Fallback used only when locale/en.json is missing (gettext of the shell or of prefs). */
export function setGettext(fn) {
    translate = fn;
}

function loadCatalog() {
    if (english || !catalogPath)
        return english;
    try {
        const [ok, bytes] = GLib.file_get_contents(catalogPath);
        if (ok)
            english = new Map(Object.entries(JSON.parse(new TextDecoder().decode(bytes))));
    } catch {
        english = null;
    }
    return english;
}

/**
 * extensionDir: folder that contains locale/en.json; language: 'system', 'es' or 'en'.
 * sparkLanguage: the connected Spark's language ('es', 'en' or null), which 'system' follows;
 * undefined keeps the one already set.
 */
export function setLanguage(language, extensionDir = null, sparkLanguage = undefined) {
    if (extensionDir)
        catalogPath = GLib.build_filenamev([extensionDir, 'locale', 'en.json']);
    choice = LANGUAGES.includes(language) ? language : 'system';
    if (sparkLanguage !== undefined)
        spark = ['es', 'en'].includes(sparkLanguage) ? sparkLanguage : null;
}

export function sparkLanguage() {
    return spark;
}

export function systemLanguage() {
    const match = GLib.get_language_names().find(name => name.startsWith('es') || name.startsWith('en'));
    return match?.startsWith('es') ? 'es' : 'en';
}

/** Language the texts are shown in right now: 'es' or 'en'. Also passed to deploy.sh. */
export function activeLanguage() {
    return choice === 'system' ? spark ?? systemLanguage() : choice;
}

export function _(text) {
    if (activeLanguage() === 'es')
        return text;
    const catalog = loadCatalog();
    return catalog ? catalog.get(text) ?? text : translate(text);
}

// Only %s, %d and %% are supported, so translated templates stay simple.
export function fmt(template, ...args) {
    let index = 0;
    return template.replace(/%[sd%]/g, token => {
        if (token === '%%')
            return '%';
        const value = args[index++];
        return token === '%d' ? String(Math.round(Number(value) || 0)) : String(value ?? '');
    });
}

export function formatGB(megabytes) {
    return `${(Number(megabytes || 0) / 1024).toFixed(1)} GB`;
}

export function formatBytes(bytes) {
    return `${(Number(bytes || 0) / 1073741824).toFixed(1)} GB`;
}
