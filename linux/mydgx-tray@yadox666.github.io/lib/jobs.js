import GLib from 'gi://GLib';
import Gio from 'gi://Gio';

import * as Config from './config.js';
import {_} from './i18n.js';
import {execute, findProgram} from './process.js';

// Backups, deployments and the assistant's installation run in jobrunner.js, a separate gjs
// process, so they survive closing Preferences and the screen lock (which disables the
// extension). The runner reports through this file; secrets only travel over its stdin.
export const JOB_PATH = GLib.build_filenamev([Config.RUN_DIR, 'job.json']);
export const KINDS = ['backup', 'deploy', 'setup'];

function pidAlive(pid) {
    if (!Number.isInteger(pid) || pid <= 0)
        return false;
    if (!GLib.file_test('/proc/self', GLib.FileTest.EXISTS))
        return true;
    return GLib.file_test(`/proc/${pid}`, GLib.FileTest.EXISTS);
}

/** Current or last job, or null. A runner that died without reporting counts as failed. */
export function readJob() {
    const text = Config.readTextFile(JOB_PATH);
    if (!text)
        return null;
    let job;
    try {
        job = JSON.parse(text);
    } catch {
        return null;
    }
    if (!job || !KINDS.includes(job.kind))
        return null;
    if (job.state === 'running' && !pidAlive(job.pid)) {
        job.state = 'failed';
        job.error = job.error ?? _('La operación se interrumpió antes de terminar. Revisa el registro.');
    }
    return job;
}

export function isRunning(job = readJob()) {
    return job?.state === 'running';
}

export function title(kind) {
    switch (kind) {
    case 'backup': return _('Copia de Seguridad DGX');
    case 'setup': return _('Instalar MyDGX en el Spark');
    default: return _('Despliegue');
    }
}

/**
 * request: {kind, profile, ...}; secret (sudo password) and access ({password, apiKey} chosen
 * for the dashboard on a first install) are optional and go only to stdin.
 * extensionDir lets the runner find its modules, locale/en.json and the bundled source.
 */
export function startJob(extensionDir, request, secret = '', access = null) {
    if (!KINDS.includes(request.kind))
        throw new Error('unknown job');
    if (isRunning())
        throw new Error(_('Ya hay una operación en curso. Espera a que termine.'));
    Config.ensureSupportLayout();
    const gjs = findProgram('gjs', '/usr/bin/gjs');
    const runner = GLib.build_filenamev([extensionDir, 'jobrunner.js']);
    const launcher = new Gio.SubprocessLauncher({
        flags: Gio.SubprocessFlags.STDIN_PIPE | Gio.SubprocessFlags.STDOUT_SILENCE |
            Gio.SubprocessFlags.STDERR_SILENCE,
    });
    launcher.set_cwd(GLib.get_home_dir());
    const proc = launcher.spawnv([gjs, '-m', runner]);
    const pid = Number(proc.get_identifier()) || 0;
    const payload = `${JSON.stringify({...request, extensionDir, secret, access, pid})}\n`;
    const stdin = proc.get_stdin_pipe();
    stdin.write_all(new TextEncoder().encode(payload), null);
    stdin.close(null);
    proc.wait_async(null, (p, result) => {
        try {
            p.wait_finish(result);
        } catch {
            // Reaped either way.
        }
    });
}

export async function cancelJob() {
    const job = readJob();
    if (isRunning(job))
        await execute(['kill', '-TERM', String(job.pid)], {timeoutSeconds: 5});
}

/** Calls onChange(job) whenever the runner rewrites the status file. Returns a cancel function. */
export function watchJob(onChange) {
    Config.ensureSupportLayout();
    const monitor = Gio.File.new_for_path(Config.RUN_DIR).monitor_directory(Gio.FileMonitorFlags.WATCH_MOVES, null);
    let pending = 0;
    let last = JSON.stringify(readJob());
    const emit = () => {
        const job = readJob();
        const snapshot = JSON.stringify(job);
        if (snapshot === last)
            return;
        last = snapshot;
        onChange(job);
    };
    monitor.connect('changed', (_monitor, file, other) => {
        const names = [file?.get_basename(), other?.get_basename()];
        if (!names.includes('job.json') || pending)
            return;
        pending = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 150, () => {
            pending = 0;
            emit();
            return GLib.SOURCE_REMOVE;
        });
    });
    // A runner killed with SIGKILL never writes again; readJob() then reports it as failed.
    const poll = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, 5, () => {
        emit();
        return GLib.SOURCE_CONTINUE;
    });
    return () => {
        if (pending)
            GLib.source_remove(pending);
        GLib.source_remove(poll);
        monitor.cancel();
    };
}

/** Same phases, weights and deploy.sh markers as the macOS assistant, in both log languages. */
export function setupPhases() {
    return [
        {
            id: 'connect', title: _('Conectar con el Spark'), weight: 2, expectedSeconds: 15,
            markers: ['SSH disponible', 'SSH available'],
        },
        {
            id: 'copy', title: _('Copiar MyDGX'), weight: 4, expectedSeconds: 40,
            markers: ['Sincronizando MyDGX', 'Syncing MyDGX'],
        },
        {
            id: 'system', title: _('Preparar el sistema'), weight: 14, expectedSeconds: 240,
            markers: ['Modo completo', 'Full mode', 'dependencias base', 'base dependencies', 'Node.js', 'CUDA Toolkit',
                'Comprobando integridad', 'llama.cpp integrity', 'módulos DKMS', 'Reparando configuración'],
        },
        {id: 'llama', title: _('Compilar el motor de IA'), weight: 34, expectedSeconds: 900, markers: ['Recompilando llama.cpp']},
        {
            id: 'services', title: _('Instalar apps y servicios'), weight: 36, expectedSeconds: 900,
            markers: ['Instalando Hashcat', 'Installing Hashcat', 'Instalando Ollama', 'Installing Ollama', 'Docker y NVIDIA',
                'Docker and NVIDIA', 'Instalando MyDGX', 'Installing MyDGX', 'Whisper', 'runtime TTS', 'TTS runtime',
                'ComfyUI', 'Open WebUI', 'SearXNG', 'Docling', 'servicios systemd', 'systemd services'],
        },
        {
            id: 'start', title: _('Arrancar MyDGX'), weight: 5, expectedSeconds: 90,
            markers: ['Comprobando preparación', 'MyDGX readiness', 'Descargando modelo local', 'Downloading local chatbot'],
        },
        {
            id: 'verify', title: _('Comprobar la instalación'), weight: 2, expectedSeconds: 20,
            markers: ['Versiones desplegadas', 'Deployed versions', 'Resumen final', 'Final deploy summary'],
        },
        {id: 'link', title: _('Conectar este equipo'), weight: 3, expectedSeconds: 30, markers: []},
    ];
}

// ---- deployment source ------------------------------------------------------------------------

function bundlePaths(extensionDir) {
    const dir = GLib.build_filenamev([extensionDir ?? '', 'source']);
    return {
        archive: GLib.build_filenamev([dir, 'MyDGX-Dashboard.tar.gz']),
        version: GLib.build_filenamev([dir, 'VERSION']),
    };
}

/** Version of the MyDGX code packed with the extension, or null (installed from a checkout). */
export function bundledSourceVersion(extensionDir) {
    const {archive, version} = bundlePaths(extensionDir);
    if (!GLib.file_test(archive, GLib.FileTest.IS_REGULAR))
        return null;
    return (Config.readTextFile(version) ?? '').trim() || '?';
}

export function sourceDescription(connection, extensionDir) {
    const configured = (connection.deployment.sourcePath ?? '').trim();
    if (configured)
        return configured;
    const version = bundledSourceVersion(extensionDir);
    return version ? `MyDGX ${version}` : _('Proyecto local');
}

export function canDeploy(connection, extensionDir) {
    const configured = (connection.deployment.sourcePath ?? '').trim();
    return configured ? Config.isDeploySource(configured) : bundledSourceVersion(extensionDir) !== null;
}

/** Stamp of the MyDGX bundled in this tray build (`VERSION` from stage-assets). */
export function bundledSourceStamp(extensionDir) {
    return bundledSourceVersion(extensionDir);
}

/** Stamp written when a GitHub release (or bundle) was staged into ~/.MyDGX/source. */
export function stagedSourceStamp() {
    const path = GLib.build_filenamev([Config.SOURCE_DIR, '.mydgx-bundle-version']);
    return (Config.readTextFile(path) ?? '').trim();
}

/** Leading semver from a stamp like `0.4.12 (abc)` or `0.4.12+abc`. */
export function versionFromStamp(stamp) {
    const match = String(stamp ?? '').trim().match(/^(\d+(?:\.\d+){1,3})/);
    return match ? match[1] : '';
}

/**
 * Profiles without a custom Proyecto local can update MyDGX from GitHub Releases
 * (or the tray bundle) with one click.
 */
export function canUpdateSpark(connection, extensionDir) {
    if ((connection.deployment.sourcePath ?? '').trim())
        return false;
    if (!(connection.ssh?.host ?? '').trim())
        return false;
    return canDeploy(connection, extensionDir) || Config.isDeploySource(Config.SOURCE_DIR);
}

/**
 * True when the Spark should receive a newer MyDGX: local bundle pending, staged
 * release pending, or a cached GitHub tray-v* newer than lastDeployed.
 */
export function sparkUpdatePending(connection, extensionDir, githubVersion = null) {
    if (!canUpdateSpark(connection, extensionDir) && !canDeploy(connection, extensionDir))
        return false;
    if ((connection.deployment.sourcePath ?? '').trim())
        return false;
    if (!(connection.ssh?.host ?? '').trim())
        return false;
    const deployed = connection.deployment.lastDeployedBundleStamp ?? '';
    const deployedVersion = versionFromStamp(deployed);
    if (githubVersion && (!deployedVersion || compareSemver(githubVersion, deployedVersion) > 0))
        return true;
    const staged = stagedSourceStamp();
    if (staged && staged !== deployed)
        return true;
    const stamp = bundledSourceStamp(extensionDir);
    if (stamp && stamp !== deployed)
        return true;
    return false;
}

function compareSemver(left, right) {
    const a = String(left).split('.').map(part => Number.parseInt(part, 10) || 0);
    const b = String(right).split('.').map(part => Number.parseInt(part, 10) || 0);
    for (let index = 0; index < Math.max(a.length, b.length); index++) {
        const difference = (a[index] ?? 0) - (b[index] ?? 0);
        if (difference !== 0)
            return Math.sign(difference);
    }
    return 0;
}

/** Persist that a silent deploy finished for this connection. */
export function recordBundledDeploy(connectionId, extensionDir, stampOverride = null) {
    const stamp = (stampOverride ?? '').trim() || stagedSourceStamp() || bundledSourceStamp(extensionDir);
    if (!stamp)
        return;
    const config = Config.loadConfig();
    const index = config.connections.findIndex(item => item.id === connectionId);
    if (index < 0)
        return;
    const current = config.connections[index];
    if ((current.deployment?.lastDeployedBundleStamp ?? '') === stamp)
        return;
    config.connections[index] = Config.normalizeConnection({
        ...current,
        deployment: {...current.deployment, lastDeployedBundleStamp: stamp},
    });
    Config.saveConfig(config);
}

/** Local git clone used by "Actualizar desde GitHub"; null for the bundled source. */
export function gitHubUpdateSource(connection) {
    const path = Config.expandHome((connection.deployment.sourcePath ?? '').trim());
    if (!path || !Config.isDeploySource(path) || !GLib.file_test(`${path}/.git`, GLib.FileTest.EXISTS))
        return null;
    return path;
}

/**
 * Configured checkout, staged GitHub release in ~/.MyDGX/source, or the tray-bundled
 * code unpacked once per version.
 */
export async function deploymentSource(connection, extensionDir, {preferStaged = false} = {}) {
    const configured = (connection.deployment.sourcePath ?? '').trim();
    if (configured) {
        if (!Config.isDeploySource(configured))
            throw new Error(_('Selecciona en Proyecto local una carpeta de MyDGX que contenga start.sh.'));
        return Config.expandHome(configured);
    }
    const staged = stagedSourceStamp();
    if ((preferStaged || staged) && staged && Config.isDeploySource(Config.SOURCE_DIR))
        return Config.SOURCE_DIR;
    const version = bundledSourceVersion(extensionDir);
    if (version === null)
        throw new Error(_('Esta extensión no incluye el proyecto MyDGX. Reinstálala con el paquete que embebe start.sh, o indica Proyecto local en Preferencias.'));
    const stamp = GLib.build_filenamev([Config.SOURCE_DIR, '.mydgx-bundle-version']);
    if (Config.isDeploySource(Config.SOURCE_DIR) && (Config.readTextFile(stamp) ?? '').trim() === version)
        return Config.SOURCE_DIR;
    Config.ensureSupportLayout();
    const staging = GLib.build_filenamev([Config.SUPPORT_DIR, `.source-${GLib.uuid_string_random()}`]);
    GLib.mkdir_with_parents(staging, 0o700);
    try {
        const {archive} = bundlePaths(extensionDir);
        const unpacked = await execute(['tar', '-xzf', archive, '-C', staging], {timeoutSeconds: 120});
        if (unpacked.status !== 0 || !Config.isDeploySource(staging))
            throw new Error(_('No se pudo preparar el código de MyDGX incluido.'));
        Config.writePrivateFile(GLib.build_filenamev([staging, '.mydgx-bundle-version']), `${version}\n`);
        await execute(['rm', '-rf', '--', Config.SOURCE_DIR], {timeoutSeconds: 60});
        Gio.File.new_for_path(staging).move(Gio.File.new_for_path(Config.SOURCE_DIR), Gio.FileCopyFlags.NONE, null, null);
        GLib.chmod(Config.SOURCE_DIR, 0o700);
    } finally {
        await execute(['rm', '-rf', '--', staging], {timeoutSeconds: 60});
    }
    return Config.SOURCE_DIR;
}
