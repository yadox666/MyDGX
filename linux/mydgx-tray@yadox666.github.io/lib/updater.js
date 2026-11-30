import GLib from 'gi://GLib';
import Soup from 'gi://Soup?version=3.0';

import * as Config from './config.js';
import {_, fmt} from './i18n.js';
import {execute, findProgram} from './process.js';

// Same releases as MyDGXTray (tags tray-v*); each one carries MyDGXTray-<v>-gnome.zip and its .sha256.
export const REPOSITORY = 'yadox666/MyDGX';
export const UUID = 'mydgx-tray@yadox666.github.io';
const VERSION = /^\d+(\.\d+){1,3}$/;

export function compareVersions(left, right) {
    const a = String(left).split('.').map(part => Number.parseInt(part, 10) || 0);
    const b = String(right).split('.').map(part => Number.parseInt(part, 10) || 0);
    for (let index = 0; index < Math.max(a.length, b.length); index++) {
        const difference = (a[index] ?? 0) - (b[index] ?? 0);
        if (difference !== 0)
            return Math.sign(difference);
    }
    return 0;
}

export function archiveName(version) {
    return `MyDGXTray-${version}-gnome.zip`;
}

/** Newest usable release in a GitHub /releases response, or null. */
export function newestRelease(releases) {
    let best = null;
    for (const release of Array.isArray(releases) ? releases : []) {
        if (release.draft || release.prerelease || !String(release.tag_name ?? '').startsWith('tray-v'))
            continue;
        const version = release.tag_name.slice('tray-v'.length);
        if (!VERSION.test(version))
            continue;
        const name = archiveName(version);
        const archive = release.assets?.find(asset => asset.name === name);
        const checksum = release.assets?.find(asset => asset.name === `${name}.sha256`);
        const urls = [archive?.browser_download_url, checksum?.browser_download_url, release.html_url];
        if (!urls.every(url => typeof url === 'string' && url.startsWith('https://')))
            continue;
        const candidate = {version, tag: release.tag_name, pageURL: release.html_url, archiveName: name,
            archiveURL: archive.browser_download_url, checksumURL: checksum.browser_download_url};
        if (!best || compareVersions(candidate.version, best.version) > 0)
            best = candidate;
    }
    return best;
}

function session(currentVersion) {
    return new Soup.Session({user_agent: `MyDGXTray-GNOME/${currentVersion}`, timeout: 30});
}

function fetchBytes(httpSession, url, accept = null) {
    const message = Soup.Message.new('GET', url);
    if (accept)
        message.request_headers.append('Accept', accept);
    return new Promise((resolve, reject) => {
        httpSession.send_and_read_async(message, GLib.PRIORITY_DEFAULT, null, (s, result) => {
            try {
                const bytes = s.send_and_read_finish(result);
                if (message.get_status() !== 200)
                    throw new Error(_('No se pudo consultar GitHub. Comprueba la conexión a Internet.'));
                resolve(bytes);
            } catch (error) {
                reject(error);
            }
        });
    });
}

/** Returns {release, available}; release is null when GitHub has no GNOME package yet. */
export async function check(currentVersion) {
    const bytes = await fetchBytes(session(currentVersion),
        `https://api.github.com/repos/${REPOSITORY}/releases?per_page=30`, 'application/vnd.github+json');
    const release = newestRelease(JSON.parse(new TextDecoder().decode(bytes.toArray())));
    return {release, available: Boolean(release) && compareVersions(release.version, currentVersion) > 0};
}

async function zipMetadata(path) {
    const python = findProgram('python3');
    if (!python)
        throw new Error(_('Falta python3 para comprobar el paquete descargado.'));
    const result = await execute([python, '-c',
        'import json,sys,zipfile\nwith zipfile.ZipFile(sys.argv[1]) as z:\n' +
        '    names=z.namelist()\n' +
        '    assert all(not n.startswith("/") and ".." not in n.split("/") for n in names)\n' +
        '    print(json.dumps(json.loads(z.read("metadata.json"))))', path], {timeoutSeconds: 30});
    if (result.status !== 0)
        throw new Error(_('El paquete descargado no es una extensión MyDGX Tray válida.'));
    return JSON.parse(result.stdout);
}

/**
 * Downloads the release, checks its SHA-256 and metadata, and installs it with gnome-extensions.
 * GNOME Shell loads the new code at the next login (Wayland cannot reload extensions).
 */
export async function install(release, currentVersion, onProgress = () => {}) {
    const tool = findProgram('gnome-extensions');
    if (!tool)
        throw new Error(_('Falta gnome-extensions (paquete gnome-shell) para instalar la actualización.'));
    Config.ensureSupportLayout();
    const work = GLib.build_filenamev([Config.RUN_DIR, `update-${GLib.uuid_string_random()}`]);
    GLib.mkdir_with_parents(work, 0o700);
    try {
        const httpSession = session(currentVersion);
        onProgress(0.05);
        const checksumText = new TextDecoder().decode((await fetchBytes(httpSession, release.checksumURL)).toArray());
        const expected = checksumText.trim().split(/\s+/)[0];
        if (checksumText.length > 4096 || !/^[0-9a-f]{64}$/.test(expected))
            throw new Error(_('La release no tiene un checksum SHA-256 válido.'));
        onProgress(0.15);
        const archive = await fetchBytes(httpSession, release.archiveURL);
        onProgress(0.8);
        const digest = GLib.compute_checksum_for_bytes(GLib.ChecksumType.SHA256, archive);
        if (digest !== expected)
            throw new Error(_('La descarga no coincide con su checksum SHA-256; se ha descartado.'));
        const path = GLib.build_filenamev([work, release.archiveName]);
        GLib.file_set_contents_full(path, archive.toArray(), GLib.FileSetContentsFlags.CONSISTENT, 0o600);
        const metadata = await zipMetadata(path);
        if (metadata.uuid !== UUID || metadata['version-name'] !== release.version)
            throw new Error(_('El paquete descargado no es una extensión MyDGX Tray válida.'));
        onProgress(0.9);
        const installed = await execute([tool, 'install', '--force', path], {timeoutSeconds: 120});
        if (installed.status !== 0)
            throw new Error(fmt(_('gnome-extensions no pudo instalar la actualización: %s'), installed.stderr.trim()));
        onProgress(1);
    } finally {
        await execute(['rm', '-rf', '--', work], {timeoutSeconds: 30}).catch(() => {});
    }
}

/** Remembers the last answer so the menu can offer the update without asking GitHub again. */
export const STATE_PATH = GLib.build_filenamev([Config.RUN_DIR, 'update.json']);

export function readState() {
    try {
        return JSON.parse(Config.readTextFile(STATE_PATH) ?? 'null');
    } catch {
        return null;
    }
}

export function writeState(state) {
    try {
        Config.writePrivateFile(STATE_PATH, `${JSON.stringify({...state, checkedAt: Math.floor(Date.now() / 1000)})}\n`);
    } catch {
        // Cosmetic.
    }
}

