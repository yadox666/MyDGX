import GLib from 'gi://GLib';
import Gio from 'gi://Gio';

import {_, fmt} from './i18n.js';
import {KEYS_DIR, SUPPORT_DIR, expandHome, ensureSupportLayout} from './config.js';

// Keys and certificates picked from a USB stick or a shared folder are copied into ~/.MyDGX,
// so the profile keeps working once the stick is gone and ssh accepts the file permissions.
// Same rules as LocalCopies.swift in MyDGXTray.

export const CERTIFICATES_DIR = GLib.build_filenamev([SUPPORT_DIR, 'certificates']);

function resolved(path) {
    const file = Gio.File.new_for_path(expandHome(path));
    try {
        const info = file.query_info('standard::symlink-target,standard::is-symlink',
            Gio.FileQueryInfoFlags.NONE, null);
        if (info.get_is_symlink())
            return Gio.File.new_for_path(GLib.canonicalize_filename(info.get_symlink_target(),
                file.get_parent()?.get_path() ?? '/'));
    } catch {
        // Missing file: the read below reports it.
    }
    return file;
}

function isInside(file, directory) {
    return file.get_path().startsWith(`${GLib.canonicalize_filename(directory, null)}/`);
}

function isPrivate(file) {
    try {
        const info = file.query_info('unix::mode', Gio.FileQueryInfoFlags.NONE, null);
        return (info.get_attribute_uint32('unix::mode') & 0o077) === 0;
    } catch {
        return false;
    }
}

function read(file, path) {
    try {
        const [ok, bytes] = GLib.file_get_contents(file.get_path());
        if (ok)
            return bytes;
    } catch {
        // Reported below.
    }
    throw new Error(fmt(_('No se puede leer %s. Conecta el disco donde está o elige otra copia.'), path));
}

function safeName(id) {
    return id.replace(/[^A-Za-z0-9_-]/g, '_').slice(0, 64);
}

function write(path, bytes, mode) {
    GLib.file_set_contents_full(path, bytes, GLib.FileSetContentsFlags.CONSISTENT, mode);
}

/** A private key already inside the home folder with 0600 stays where it is; any other is copied. */
export function copyPrivateKey(path, id) {
    const source = resolved(path);
    const bytes = read(source, path);
    const text = new TextDecoder().decode(bytes).trim();
    if (!text.startsWith('-----BEGIN') || !text.includes('PRIVATE KEY-----'))
        throw new Error(_('Elige el archivo de la clave privada, no el .pub.'));
    if (isInside(source, KEYS_DIR) || (isInside(source, GLib.get_home_dir()) && isPrivate(source)))
        return path;
    ensureSupportLayout();
    const target = GLib.build_filenamev([KEYS_DIR, safeName(id)]);
    write(target, bytes, 0o600);
    const publicSource = Gio.File.new_for_path(`${source.get_path()}.pub`);
    try {
        const [ok, publicBytes] = GLib.file_get_contents(publicSource.get_path());
        if (ok)
            write(`${target}.pub`, publicBytes, 0o644);
    } catch {
        try {
            Gio.File.new_for_path(`${target}.pub`).delete(null);
        } catch {
            // No stale public key.
        }
    }
    return target;
}

/** Rejects private keys and anything that is not a certificate, and keeps a 0600 copy in ~/.MyDGX/certificates. */
export function copyCertificate(path, id) {
    const source = resolved(path);
    const bytes = read(source, path);
    if (bytes.length > 256 * 1024)
        throw new Error(_('El certificado CA debe ser un certificado PEM.'));
    if (new TextDecoder().decode(bytes).includes('PRIVATE KEY'))
        throw new Error(_('Ese archivo es una clave privada SSH, no un certificado. Elígelo en SSH › Clave privada y deja vacío el certificado CA.'));
    try {
        Gio.TlsCertificate.new_from_file(source.get_path());
    } catch {
        throw new Error(_('El certificado CA debe ser un certificado PEM.'));
    }
    if (isInside(source, CERTIFICATES_DIR))
        return path;
    GLib.mkdir_with_parents(CERTIFICATES_DIR, 0o700);
    const target = GLib.build_filenamev([CERTIFICATES_DIR, `${safeName(id)}.pem`]);
    write(target, bytes, 0o600);
    return target;
}
