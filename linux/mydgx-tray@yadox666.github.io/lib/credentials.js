import GLib from 'gi://GLib';
import Gio from 'gi://Gio';

import {CREDENTIALS_DIR, readTextFile} from './config.js';
import {_} from './i18n.js';

// API keys live in the GNOME keyring (libsecret). A 0600 file in ~/.MyDGX/credentials, the
// macOS layout, is still read so a copied config keeps working, and is the fallback when
// no keyring is available.
const ACCOUNT = /^[A-Za-z0-9._-]{1,128}$/;
const KEY_VALUE = /^[\x21-\x7E]{16,512}$/;

let secretModule;
let schema = null;

async function secret() {
    if (secretModule === undefined) {
        try {
            secretModule = (await import('gi://Secret?version=1')).default;
            schema = new secretModule.Schema('io.github.yadox666.MyDGX.ApiKey', secretModule.SchemaFlags.NONE, {
                account: secretModule.SchemaAttributeType.STRING,
            });
        } catch {
            secretModule = null;
        }
    }
    return secretModule;
}

function call(fn, finish, ...args) {
    return new Promise((resolve, reject) => {
        fn(...args, null, (_source, result) => {
            try {
                resolve(finish(result));
            } catch (error) {
                reject(error);
            }
        });
    });
}

function credentialPath(account) {
    return GLib.build_filenamev([CREDENTIALS_DIR, `${account}.api-key`]);
}

function readCredentialFile(account) {
    const path = credentialPath(account);
    const file = Gio.File.new_for_path(path);
    try {
        const info = file.query_info('standard::type,unix::mode', Gio.FileQueryInfoFlags.NOFOLLOW_SYMLINKS, null);
        if (info.get_file_type() !== Gio.FileType.REGULAR)
            return '';
        if ((info.get_attribute_uint32('unix::mode') & 0o077) !== 0)
            return '';
    } catch {
        return '';
    }
    return (readTextFile(path) ?? '').trim();
}

function checkAccount(account) {
    if (!ACCOUNT.test(account ?? ''))
        throw new Error(_('La cuenta de la clave API no es válida.'));
}

export async function readApiKey(account) {
    checkAccount(account);
    const Secret = await secret();
    if (Secret) {
        try {
            const value = await call(Secret.password_lookup, Secret.password_lookup_finish, schema, {account});
            if (value)
                return value.trim();
        } catch {
            // Locked or missing keyring: fall back to the file.
        }
    }
    return readCredentialFile(account);
}

export async function writeApiKey(account, value, label = 'MyDGX API key') {
    checkAccount(account);
    const key = (value ?? '').trim();
    if (!KEY_VALUE.test(key))
        throw new Error(_('La clave API debe tener entre 16 y 512 caracteres imprimibles, sin espacios.'));
    const Secret = await secret();
    if (Secret) {
        try {
            await call(Secret.password_store, Secret.password_store_finish,
                schema, {account}, Secret.COLLECTION_DEFAULT, label, key);
            return 'keyring';
        } catch {
            // No keyring service: store it like the macOS app does.
        }
    }
    GLib.mkdir_with_parents(CREDENTIALS_DIR, 0o700);
    const path = credentialPath(account);
    const file = Gio.File.new_for_path(path);
    if (file.query_exists(null)) {
        const info = file.query_info('standard::type', Gio.FileQueryInfoFlags.NOFOLLOW_SYMLINKS, null);
        if (info.get_file_type() !== Gio.FileType.REGULAR)
            throw new Error(_('El archivo de credenciales no es un archivo normal.'));
    }
    GLib.file_set_contents_full(path, new TextEncoder().encode(`${key}\n`),
        GLib.FileSetContentsFlags.CONSISTENT, 0o600);
    return 'file';
}

export async function deleteApiKey(account) {
    checkAccount(account);
    const Secret = await secret();
    if (Secret) {
        try {
            await call(Secret.password_clear, Secret.password_clear_finish, schema, {account});
        } catch {
            // Nothing stored in the keyring.
        }
    }
    const file = Gio.File.new_for_path(credentialPath(account));
    try {
        file.delete(null);
    } catch {
        // No credential file.
    }
}

export async function hasApiKey(account) {
    try {
        return (await readApiKey(account)).length > 0;
    } catch {
        return false;
    }
}
