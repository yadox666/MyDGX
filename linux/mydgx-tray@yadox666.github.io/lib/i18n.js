// The shell and the preferences window use different gettext entry points, so each
// one installs its own before the shared modules translate anything.
let translate = text => text;

export function setGettext(fn) {
    translate = fn;
}

export function _(text) {
    return translate(text);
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
