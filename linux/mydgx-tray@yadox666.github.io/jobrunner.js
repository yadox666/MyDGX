// Runs one backup, deployment or assistant installation outside GNOME Shell and Preferences.
// Started by lib/jobs.js with `gjs -m jobrunner.js`; the request (and the sudo password, when
// the installation needs it) arrives as one JSON line on stdin and is never written to disk.
import GLib from 'gi://GLib';
import Gio from 'gi://Gio';
import System from 'system';

import * as Config from './lib/config.js';
import * as Jobs from './lib/jobs.js';
import * as Setup from './lib/setup.js';
import * as Ssh from './lib/ssh.js';
import {_, activeLanguage, fmt, setLanguage} from './lib/i18n.js';
import {execute, findProgram, shellQuote, stream} from './lib/process.js';

const RSYNC_EXCLUDES = [
    '.env', '.venv/', 'frontend/node_modules/', '.tmp-pycache/', '__pycache__/', '*.pyc', 'data/', 'logs/',
    'macos/MyDGXTray/.build/', 'macos/MyDGXTray/dist/', 'linux/dist/',
];

const status = {
    kind: '',
    profileID: '',
    alias: '',
    pid: 0,
    state: 'running',
    progress: 0,
    phase: '',
    detail: '',
    error: null,
    /** 'hostKeyChanged' or 'keyRejected' when SSH itself failed: the menu offers the same fix as the tunnel. */
    sshFailure: null,
    log: '',
    result: null,
    phaseIndex: 0,
    startedAt: Math.floor(Date.now() / 1000),
    finishedAt: null,
};
let saveTimer = 0;
let child = null;
let cancelled = false;

function writeStatus() {
    if (saveTimer) {
        GLib.source_remove(saveTimer);
        saveTimer = 0;
    }
    try {
        Config.writePrivateFile(Jobs.JOB_PATH, `${JSON.stringify(status)}\n`);
    } catch (error) {
        printerr(`MyDGX job: ${error.message}`);
    }
}

function update(fields, immediate = false) {
    Object.assign(status, fields);
    if (typeof status.detail === 'string')
        status.detail = status.detail.slice(0, 300);
    if (immediate)
        writeStatus();
    else if (!saveTimer)
        saveTimer = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 300, () => {
            saveTimer = 0;
            writeStatus();
            return GLib.SOURCE_REMOVE;
        });
}

function ownPid(request) {
    try {
        return new Gio.Credentials().get_unix_pid();
    } catch {
        return Number(request.pid) || 0;
    }
}

function readRequest() {
    const [ok, bytes] = GLib.file_get_contents('/dev/stdin');
    if (!ok)
        throw new Error('no request');
    return JSON.parse(new TextDecoder().decode(bytes));
}

function openLog(name) {
    Config.ensureSupportLayout();
    const path = GLib.build_filenamev([Config.LOGS_DIR, name]);
    const file = Gio.File.new_for_path(path);
    const out = file.replace(null, false, Gio.FileCreateFlags.PRIVATE, null);
    status.log = path;
    return out;
}

function logLine(out, text) {
    try {
        out.write_all(new TextEncoder().encode(`${text}\n`), null);
    } catch {
        // Logging is best effort.
    }
}

/** Keeps the session from idling into suspend during a long remote job, as macOS does. */
function inhibited(argv, reason) {
    const inhibit = findProgram('gnome-session-inhibit');
    return inhibit ? [inhibit, '--inhibit', 'idle:suspend', '--reason', reason, ...argv] : argv;
}

async function run(argv, options) {
    if (cancelled)
        return -1;
    const job = stream(argv, options);
    child = job.proc;
    const code = await job.done;
    child = null;
    return cancelled ? -1 : code;
}

function logTail(path) {
    const text = Config.readTextFile(path) ?? '';
    return text.slice(-65536);
}

function diagnostic(profile, path) {
    const text = logTail(path);
    const lower = text.toLowerCase();
    if (text.includes('REMOTE HOST IDENTIFICATION HAS CHANGED')) {
        if (profile.kind === 'axforge')
            return _('AxForge cambió la clave SSH de esta instancia. Reinicia MyDGXTray para fijar la clave de la sesión actual y vuelve a desplegar.');
        status.sshFailure = 'hostKeyChanged';
        return _('La identidad SSH del equipo cambió. Usa «Revisar la nueva identidad…» en el menú para comparar la huella y confiar en ella.');
    }
    if (lower.includes('permission denied')) {
        if (lower.includes('permission denied (publickey'))
            status.sshFailure = 'keyRejected';
        return _('SSH rechazó la autenticación. Comprueba el usuario, la clave privada y sus permisos.');
    }
    if (text.includes('sudo:'))
        return _('El equipo remoto necesita permisos sudo no interactivos para los comandos de instalación autorizados.');
    if (lower.includes('no space left'))
        return _('El equipo remoto no tiene espacio suficiente para completar el despliegue.');
    if (lower.includes('connection refused'))
        return _('El puerto SSH remoto rechazó la conexión.');
    return null;
}

async function reachable(profile) {
    if (!Ssh.hasSSH(profile))
        throw new Error(_('Completa host, usuario y puerto SSH del perfil.'));
    Ssh.validateIdentity(profile);
    const endpoint = await Ssh.selectEndpoint(profile);
    if (!endpoint)
        throw new Error(_('El equipo no responde por SSH.'));
    return endpoint;
}

// ---- deploy -------------------------------------------------------------------------------------

function remoteProgress(text) {
    const lower = text.toLowerCase();
    if (['instalando mydgx', 'mydgx preparado', 'installing mydgx', 'mydgx ready'].some(m => lower.includes(m)))
        return [0.55, _('Preparando MyDGX')];
    if (lower.includes('open webui preparado') || lower.includes('open webui ready'))
        return [0.74, _('Preparando Open WebUI')];
    if (['systemd', 'supervisor local', 'local supervisor'].some(m => lower.includes(m)))
        return [0.84, _('Reiniciando servicios')];
    if (lower.includes('comprobando preparación') || lower.includes('checking mydgx readiness'))
        return [0.93, _('Comprobando el sistema')];
    if (lower.includes('versiones desplegadas') || lower.includes('deployed versions'))
        return [0.98, _('Verificando versiones')];
    return [Math.max(0.40, status.progress), status.phase || _('Preparando equipo remoto')];
}

async function deploy(request) {
    const profile = request.profile;
    update({phase: _('Preparando despliegue'), detail: _('Validando el perfil y el proyecto local.'), progress: 0.02}, true);
    const endpoint = await reachable(profile);
    const rsync = findProgram('rsync');
    if (!rsync)
        throw new Error(_('Falta rsync en este equipo: instálalo con sudo apt install rsync.'));
    const source = await Jobs.deploymentSource(profile, request.extensionDir, {
        preferStaged: Boolean(request.preferStaged),
    });
    const log = openLog(`deploy-${profile.id}.log`);
    try {
        const sshCommand = [Ssh.sshBinary(), ...Ssh.baseArguments(profile, endpoint)].map(shellQuote).join(' ');
        const destination = `${Ssh.remoteTarget(profile, endpoint)}:${profile.deployment.remoteDirectory}/`;
        update({progress: 0.06, phase: _('Sincronizando proyecto'), detail: _('Calculando los archivos que deben copiarse.')}, true);
        const synced = await run([
            rsync, '-az', '--delete', '--progress', ...RSYNC_EXCLUDES.map(item => `--exclude=${item}`),
            '-e', sshCommand, source.endsWith('/') ? source : `${source}/`, destination,
        ], {
            logStream: log,
            onLine: line => {
                const match = line.match(/([0-9]{1,3})%/);
                const percent = match ? Math.min(100, Number(match[1])) : null;
                update({
                    progress: 0.06 + (percent ?? 0) / 100 * 0.30,
                    phase: _('Sincronizando proyecto'),
                    detail: percent === null ? line.trim() : fmt(_('Transferencia: %d%'), percent),
                });
            },
        });
        if (synced !== 0)
            throw new Error(diagnostic(profile, status.log) ?? fmt(_('rsync terminó con el código %d.'), synced));
        update({progress: 0.38, phase: _('Proyecto sincronizado'), detail: _('Iniciando la preparación remota de MyDGX.')}, true);
        const t = profile.tunnel;
        const stagedStamp = Jobs.stagedSourceStamp();
        const bundleStamp = !(profile.deployment.sourcePath ?? '').trim()
            ? ((request.bundleStamp ?? '').trim() || stagedStamp || Jobs.bundledSourceStamp(request.extensionDir) || '')
            : '';
        const bundleVersion = Jobs.versionFromStamp(bundleStamp)
            || Jobs.bundledSourceVersion(request.extensionDir)
            || '';
        const remote = `cd ${shellQuote(profile.deployment.remoteDirectory)} && chmod +x scripts/deploy-from-tray.sh && ` +
            `MYDGX_LANGUAGE=${activeLanguage()} ` +
            `MYDGX_OPENWEBUI_PUBLIC_URL=${shellQuote(`http://127.0.0.1:${t.localOpenWebUIPort}`)} ` +
            `MYDGX_COMFYUI_PUBLIC_URL=${shellQuote(`http://127.0.0.1:${t.localComfyUIPort}`)} ` +
            (bundleVersion
                ? `MYDGX_BUNDLE_VERSION=${shellQuote(bundleVersion)} MYDGX_BUNDLE_STAMP=${shellQuote(bundleStamp || bundleVersion)} `
                : '') +
            './scripts/deploy-from-tray.sh';
        const prepared = await run(inhibited([
            Ssh.sshBinary(), ...Ssh.baseArguments(profile, endpoint), Ssh.remoteTarget(profile, endpoint), remote,
        ], _('Desplegando MyDGX')), {
            logStream: log,
            onLine: line => {
                const [progress, phase] = remoteProgress(line.trim());
                update({progress, phase, detail: line.trim()});
            },
        });
        if (prepared !== 0)
            throw new Error(diagnostic(profile, status.log) ?? fmt(_('El despliegue remoto terminó con el código %d.'), prepared));
    } finally {
        log.close(null);
    }
    if (!(profile.deployment.sourcePath ?? '').trim()) {
        const stamp = (request.bundleStamp ?? '').trim()
            || Jobs.stagedSourceStamp()
            || Jobs.bundledSourceStamp(request.extensionDir);
        Jobs.recordBundledDeploy(profile.id, request.extensionDir, stamp);
    }
    update({progress: 1, phase: _('Despliegue completado'), detail: _('MyDGX se sincronizó, preparó y reinició correctamente.')});
}

// ---- backup -------------------------------------------------------------------------------------

const BACKUP_SCRIPT = String.raw`set -euo pipefail
remote_dir="$1"
[[ "$remote_dir" =~ ^[A-Za-z0-9._/-]+$ && "$remote_dir" != /* && "$remote_dir" != *".."* ]] || exit 2
app_root="$HOME/$remote_dir"
python="$app_root/.venv/bin/python"
[[ -x "$python" && -f "$app_root/backend/main.py" ]] || {
  echo "MyDGX no está instalado en el directorio configurado." >&2
  exit 1
}
snapshot="$(mktemp -d)"
trap 'rm -rf -- "$snapshot"' EXIT
mkdir -p "$snapshot/open-webui"
cd "$app_root"
"$python" - "$snapshot/mydgx.db" "$snapshot/manifest.json" <<'PY'
import datetime
import json
import pathlib
import socket
import sqlite3
import sys

from backend.main import settings

source = pathlib.Path(settings.database_path).expanduser()
if not source.is_absolute():
    source = pathlib.Path.cwd() / source
if not source.is_file():
    raise SystemExit(f"No existe la base de datos MyDGX: {source}")
with sqlite3.connect(f"file:{source}?mode=ro", uri=True) as src:
    with sqlite3.connect(sys.argv[1]) as dst:
        src.backup(dst)
        if dst.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise SystemExit("La copia de MyDGX no superó PRAGMA quick_check.")
pathlib.Path(sys.argv[2]).write_text(json.dumps({
    "format": 1,
    "created_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
    "host": socket.gethostname(),
    "contents": ["mydgx.db", "open-webui/"],
    "excluded": [".env", "SSH keys", "model files", "caches"],
}, indent=2) + "\n", encoding="utf-8")
PY
webui_data="$HOME/.local/share/mydgx/open-webui/data"
if [[ -d "$webui_data" ]]; then
  cp -a "$webui_data/." "$snapshot/open-webui/"
  find "$snapshot/open-webui" -type l -delete
  if [[ -f "$webui_data/webui.db" ]]; then
    rm -f "$snapshot/open-webui/webui.db" \
      "$snapshot/open-webui/webui.db-wal" "$snapshot/open-webui/webui.db-shm"
    "$python" - "$webui_data/webui.db" "$snapshot/open-webui/webui.db" <<'PY'
import pathlib
import sqlite3
import sys

source = pathlib.Path(sys.argv[1])
with sqlite3.connect(f"file:{source}?mode=ro", uri=True) as src:
    with sqlite3.connect(sys.argv[2]) as dst:
        src.backup(dst)
        if dst.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise SystemExit("La copia de Open WebUI no superó PRAGMA quick_check.")
PY
  fi
fi
chmod 0600 "$snapshot/mydgx.db" "$snapshot/manifest.json"
tar -C "$snapshot" -czf - .
`;

function timestamp() {
    const now = GLib.DateTime.new_now_local();
    return `${now.format('%Y%m%d-%H%M%S')}-${String(Math.floor(now.get_microsecond() / 1000)).padStart(3, '0')}`;
}

function secureTree(path) {
    const file = Gio.File.new_for_path(path);
    const info = file.query_info('standard::type', Gio.FileQueryInfoFlags.NOFOLLOW_SYMLINKS, null);
    if (info.get_file_type() === Gio.FileType.SYMBOLIC_LINK) {
        file.delete(null);
        return;
    }
    if (info.get_file_type() !== Gio.FileType.DIRECTORY) {
        GLib.chmod(path, 0o600);
        return;
    }
    GLib.chmod(path, 0o700);
    const children = file.enumerate_children('standard::name', Gio.FileQueryInfoFlags.NOFOLLOW_SYMLINKS, null);
    let child;
    while ((child = children.next_file(null)) !== null)
        secureTree(GLib.build_filenamev([path, child.get_name()]));
}

async function backup(request) {
    const profile = request.profile;
    update({phase: _('Creando copia…'), detail: _('Conectando por SSH.'), progress: 0.05}, true);
    const endpoint = await reachable(profile);
    Config.ensureSupportLayout();
    const safeAlias = profile.alias.split(/[^\p{L}\p{N}]+/u).filter(Boolean).join('-');
    const profileDir = GLib.build_filenamev([Config.BACKUPS_DIR, safeAlias || profile.id]);
    GLib.mkdir_with_parents(profileDir, 0o700);
    const stamp = timestamp();
    const destination = GLib.build_filenamev([profileDir, stamp]);
    const staging = GLib.build_filenamev([profileDir, `.${stamp}-${GLib.uuid_string_random()}`]);
    const archive = GLib.build_filenamev([Config.BACKUPS_DIR, `.backup-${GLib.uuid_string_random()}.tar.gz`]);
    GLib.mkdir_with_parents(staging, 0o700);
    const log = openLog(`backup-${profile.id}.log`);
    try {
        update({progress: 0.15, detail: _('Copiando MyDGX y Open WebUI desde el equipo.')}, true);
        const launcher = new Gio.SubprocessLauncher({flags: Gio.SubprocessFlags.STDIN_PIPE});
        Config.writePrivateFile(archive, '');
        launcher.set_stdout_file_path(archive);
        launcher.set_stderr_file_path(status.log);
        child = launcher.spawnv([
            Ssh.sshBinary(), ...Ssh.baseArguments(profile, endpoint), Ssh.remoteTarget(profile, endpoint),
            `bash -s -- ${shellQuote(profile.deployment.remoteDirectory)}`,
        ]);
        await new Promise((resolve, reject) => {
            child.communicate_utf8_async(BACKUP_SCRIPT, null, (p, result) => {
                try {
                    p.communicate_utf8_finish(result);
                    resolve();
                } catch (error) {
                    reject(error);
                }
            });
        });
        const code = child.get_if_exited() ? child.get_exit_status() : -1;
        child = null;
        if (cancelled)
            return;
        if (code !== 0)
            throw new Error(diagnostic(profile, status.log) ??
                fmt(_('La copia de seguridad falló en el equipo remoto (código %d).'), code));
        update({progress: 0.8, detail: _('Extrayendo y protegiendo la copia.')}, true);
        const extracted = await execute(['tar', '-xzf', archive, '-C', staging], {timeoutSeconds: 600});
        if (extracted.status !== 0 || !GLib.file_test(GLib.build_filenamev([staging, 'mydgx.db']), GLib.FileTest.IS_REGULAR))
            throw new Error(_('La copia recibida no es válida.'));
        secureTree(staging);
        Gio.File.new_for_path(staging).move(Gio.File.new_for_path(destination), Gio.FileCopyFlags.NONE, null, null);
    } finally {
        log.close(null);
        await execute(['rm', '-rf', '--', archive, staging], {timeoutSeconds: 120});
    }
    update({progress: 1, phase: fmt(_('Copia guardada · %s'), stamp), detail: destination, result: destination});
}

// ---- assistant installation ---------------------------------------------------------------------

function saveSetupProfile(profile) {
    // Completing setup always activates the profile (same as macOS completeSetup).
    Setup.stageSetupProfile(profile, {makeActive: true});
}

async function setup(request) {
    const profile = request.profile;
    const phases = Jobs.setupPhases();
    let phaseIndex = 0;
    let phaseStarted = Date.now();
    let fraction = 0;
    const total = phases.reduce((sum, phase) => sum + phase.weight, 0);
    const publish = (detail = null, immediate = false) => {
        const completed = phases.slice(0, phaseIndex).reduce((sum, phase) => sum + phase.weight, 0);
        update({
            phaseIndex,
            phase: phases[phaseIndex].title,
            progress: Math.min(0.99, (completed + phases[phaseIndex].weight * fraction) / total),
            ...(detail === null ? {} : {detail}),
        }, immediate);
    };
    const begin = index => {
        phaseIndex = index;
        phaseStarted = Date.now();
        fraction = 0;
    };

    if (request.linkOnly) {
        begin(phases.length - 1);
    } else {
        publish(_('Preparando la instalación…'), true);
        const source = await Jobs.deploymentSource(profile, request.extensionDir);
        Ssh.validateIdentity(profile);
        const log = openLog(`setup-${GLib.DateTime.new_now_local().format('%Y%m%d-%H%M%S')}.log`);
        const ticker = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, 1, () => {
            const phase = phases[phaseIndex];
            if (phase.id !== 'llama' || fraction === 0) {
                const elapsed = (Date.now() - phaseStarted) / 1000;
                fraction = Math.max(fraction, 0.9 * (1 - Math.exp(-elapsed / phase.expectedSeconds)));
            }
            publish();
            return GLib.SOURCE_CONTINUE;
        });
        const secret = request.secret ?? '';
        const argv = [
            '/bin/bash', `${source}/start.sh`, 'deploy', `${profile.ssh.user}@${profile.ssh.host}`,
            '-p', String(profile.ssh.port), '-i', Config.expandHome(profile.ssh.identityFile), '--repair',
        ];
        const stdinLines = [];
        if (secret) {
            argv.push('--sudo-password-stdin');
            stdinLines.push(secret);
        }
        const access = request.access ?? {};
        if (access.password || access.apiKey) {
            argv.push('--setup-secrets-stdin');
            stdinLines.push(access.password ?? '', access.apiKey ?? '');
        }
        let code;
        try {
            code = await run(inhibited(argv, _('Instalando MyDGX en el Spark')), {
                cwd: source,
                input: stdinLines.length ? stdinLines.map(line => `${line}\n`).join('') : null,
                env: {
                    MYDGX_KNOWN_HOSTS: Config.knownHostsFor(profile),
                    MYDGX_LANGUAGE: activeLanguage(),
                    ...(['es', 'en'].includes(request.sparkLanguage) ? {MYDGX_SPARK_LANGUAGE: request.sparkLanguage} : {}),
                    ...(Array.isArray(request.components) ? Setup.componentEnvironment(request.components) : {}),
                },
                logStream: log,
                onLine: raw => {
                    const line = raw.trim();
                    const percent = line.match(/^\[\s*(\d{1,3})%\]/);
                    if (percent && phases[phaseIndex].id === 'llama') {
                        fraction = Math.max(fraction, Math.min(0.98, Number(percent[1]) / 100));
                        publish(fmt(_('Compilando llama.cpp para la GPU GB10 · %d%'), Number(percent[1])));
                        return;
                    }
                    const message = line.startsWith('==> ') ? line.slice(4) : line;
                    let found = -1;
                    phases.forEach((phase, index) => {
                        if (phase.markers.some(marker => message.includes(marker)))
                            found = index;
                    });
                    if (found > phaseIndex && found < phases.length - 1)
                        begin(found);
                    publish(line.startsWith('==> ') || line.startsWith('ERROR') ? message.slice(0, 140) : null);
                },
            });
        } finally {
            GLib.source_remove(ticker);
            log.close(null);
        }
        if (cancelled)
            return;
        if (code !== 0)
            throw new Error(fmt(_('La instalación se detuvo en «%s». Pulsa Reintentar: lo ya instalado se conserva. El registro tiene los detalles.'),
                phases[phaseIndex].title));
        begin(phases.length - 1);
    }
    publish(_('Guardando el perfil y abriendo el túnel seguro…'), true);
    saveSetupProfile(profile);
    update({progress: 1, phaseIndex: phases.length - 1, detail: _('MyDGX está instalado. La extensión se conecta en unos segundos.')});
}

// ---- main ---------------------------------------------------------------------------------------

function onTerminate() {
    cancelled = true;
    child?.send_signal(15);
    update({state: 'cancelled', error: _('Operación cancelada.'), finishedAt: Math.floor(Date.now() / 1000)}, true);
    return GLib.SOURCE_REMOVE;
}

async function main() {
    const request = readRequest();
    setLanguage(request.language ?? 'system', request.extensionDir, Config.loadSettings().sparkLanguage ?? null);
    const profile = Config.normalizeConnection(request.profile);
    request.profile = profile;
    update({kind: request.kind, profileID: profile.id, alias: profile.alias, pid: ownPid(request)}, true);
    if (request.kind === 'backup')
        await backup(request);
    else if (request.kind === 'setup')
        await setup(request);
    else
        await deploy(request);
}

const loop = new GLib.MainLoop(null, false);
let exitCode = 0;
try {
    GLib.unix_signal_add(GLib.PRIORITY_HIGH, 15, onTerminate);
} catch {
    // Without the handler, cancelling still kills the runner; readJob() reports it.
}
main().then(() => {
    if (!cancelled)
        update({state: 'done', error: null, finishedAt: Math.floor(Date.now() / 1000)}, true);
}).catch(error => {
    exitCode = 1;
    if (!cancelled)
        update({state: 'failed', error: error?.message ?? String(error), finishedAt: Math.floor(Date.now() / 1000)}, true);
}).finally(() => loop.quit());
loop.run();
System.exit(exitCode);
