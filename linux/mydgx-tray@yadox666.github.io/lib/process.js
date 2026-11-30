import GLib from 'gi://GLib';
import Gio from 'gi://Gio';

const running = new Set();

/**
 * Runs a command without a shell. stdin is /dev/null and stderr is discarded.
 * After `timeoutSeconds` the process is killed: a hung ssh must never block the polling loop.
 */
export function runCommand(argv, {timeoutSeconds = 30, captureStdout = false} = {}) {
    return new Promise((resolve, reject) => {
        const flags = Gio.SubprocessFlags.STDERR_SILENCE |
            (captureStdout ? Gio.SubprocessFlags.STDOUT_PIPE : Gio.SubprocessFlags.STDOUT_SILENCE);
        let proc;
        try {
            proc = Gio.Subprocess.new(argv, flags);
        } catch (error) {
            reject(error);
            return;
        }
        running.add(proc);
        let timer = 0;
        if (timeoutSeconds > 0) {
            timer = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, timeoutSeconds, () => {
                timer = 0;
                proc.force_exit();
                return GLib.SOURCE_REMOVE;
            });
        }
        proc.communicate_utf8_async(null, null, (p, result) => {
            if (timer)
                GLib.source_remove(timer);
            running.delete(p);
            try {
                const [, stdout] = p.communicate_utf8_finish(result);
                const status = p.get_if_exited() ? p.get_exit_status() : -1;
                resolve({status, stdout: stdout ?? ''});
            } catch (error) {
                reject(error);
            }
        });
    });
}

function launcherFor(flags, {env = null, cwd = null} = {}) {
    const launcher = new Gio.SubprocessLauncher({flags});
    for (const [name, value] of Object.entries(env ?? {}))
        launcher.setenv(name, value, true);
    if (cwd)
        launcher.set_cwd(cwd);
    return launcher;
}

/**
 * Like runCommand, but keeps stderr (ssh reports why it failed there) and can feed stdin,
 * so a password goes through a pipe and never through argv or a file.
 */
export function execute(argv, {input = null, env = null, cwd = null, timeoutSeconds = 30} = {}) {
    return new Promise((resolve, reject) => {
        const flags = Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_PIPE |
            (input === null ? Gio.SubprocessFlags.NONE : Gio.SubprocessFlags.STDIN_PIPE);
        let proc;
        try {
            proc = launcherFor(flags, {env, cwd}).spawnv(argv);
        } catch (error) {
            reject(error);
            return;
        }
        running.add(proc);
        let timer = 0;
        if (timeoutSeconds > 0) {
            timer = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, timeoutSeconds, () => {
                timer = 0;
                proc.force_exit();
                return GLib.SOURCE_REMOVE;
            });
        }
        proc.communicate_utf8_async(input, null, (p, result) => {
            if (timer)
                GLib.source_remove(timer);
            running.delete(p);
            try {
                const [, stdout, stderr] = p.communicate_utf8_finish(result);
                const status = p.get_if_exited() ? p.get_exit_status() : -1;
                resolve({status, stdout: stdout ?? '', stderr: stderr ?? ''});
            } catch (error) {
                reject(error);
            }
        });
    });
}

/**
 * Runs a long command and hands every output line to onLine (rsync redraws its progress
 * with \r, so both separators count). Output is also appended to logStream when given.
 * Returns {proc, done}; done resolves to the exit status.
 */
export function stream(argv, {input = null, env = null, cwd = null, logStream = null, onLine = null} = {}) {
    const flags = Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_MERGE |
        (input === null ? Gio.SubprocessFlags.NONE : Gio.SubprocessFlags.STDIN_PIPE);
    const proc = launcherFor(flags, {env, cwd}).spawnv(argv);
    running.add(proc);
    if (input !== null) {
        const stdin = proc.get_stdin_pipe();
        stdin.write_bytes_async(new GLib.Bytes(new TextEncoder().encode(input)), GLib.PRIORITY_DEFAULT, null,
            (s, result) => {
                try {
                    s.write_bytes_finish(result);
                } catch {
                    // The process exited before reading it; its status reports the failure.
                }
                s.close_async(GLib.PRIORITY_DEFAULT, null, null);
            });
    }
    const decoder = new TextDecoder();
    const stdout = proc.get_stdout_pipe();
    let pending = '';
    const done = new Promise(resolve => {
        const finish = () => {
            if (pending.trim())
                onLine?.(pending);
            proc.wait_async(null, (p, result) => {
                try {
                    p.wait_finish(result);
                } catch {
                    // Status below.
                }
                running.delete(p);
                resolve(p.get_if_exited() ? p.get_exit_status() : -1);
            });
        };
        const read = () => {
            stdout.read_bytes_async(16384, GLib.PRIORITY_DEFAULT, null, (s, result) => {
                let bytes;
                try {
                    bytes = s.read_bytes_finish(result);
                } catch {
                    finish();
                    return;
                }
                if (bytes.get_size() === 0) {
                    finish();
                    return;
                }
                if (logStream) {
                    try {
                        logStream.write_bytes(bytes, null);
                    } catch {
                        // A full disk must not stop the deployment.
                    }
                }
                pending += decoder.decode(bytes.toArray(), {stream: true});
                const parts = pending.split(/\r\n|\r|\n/);
                pending = parts.pop();
                for (const line of parts) {
                    if (line.trim())
                        onLine?.(line);
                }
                read();
            });
        };
        read();
    });
    return {proc, done};
}

/** Starts a process the caller does not wait for (terminals, the tunnel's ssh). */
export function spawnDetached(argv, {stdoutPath = null} = {}) {
    const launcher = new Gio.SubprocessLauncher({
        flags: stdoutPath ? Gio.SubprocessFlags.STDERR_MERGE : Gio.SubprocessFlags.NONE,
    });
    if (stdoutPath)
        launcher.set_stdout_file_path(stdoutPath);
    const proc = launcher.spawnv(argv);
    proc.wait_async(null, (p, result) => {
        try {
            p.wait_finish(result);
        } catch {
            // Reaped either way.
        }
    });
    return proc;
}

/** Waits until a spawned process exits, or returns null after the timeout. */
export function waitForExit(proc, timeoutSeconds) {
    return new Promise(resolve => {
        let done = false;
        const timer = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, timeoutSeconds, () => {
            if (!done) {
                done = true;
                resolve(null);
            }
            return GLib.SOURCE_REMOVE;
        });
        proc.wait_async(null, (p, result) => {
            try {
                p.wait_finish(result);
            } catch {
                // Status below.
            }
            if (done)
                return;
            done = true;
            GLib.source_remove(timer);
            resolve(p.get_if_exited() ? p.get_exit_status() : -1);
        });
    });
}

export function killAll() {
    for (const proc of running)
        proc.force_exit();
    running.clear();
}

export function findProgram(name, fallback = null) {
    return GLib.find_program_in_path(name) ?? fallback;
}

export function shellQuote(value) {
    return `'${String(value).replaceAll("'", "'\\''")}'`;
}

const sleepers = new Map();

export function sleep(milliseconds) {
    return new Promise(resolve => {
        const id = GLib.timeout_add(GLib.PRIORITY_DEFAULT, milliseconds, () => {
            sleepers.delete(id);
            resolve();
            return GLib.SOURCE_REMOVE;
        });
        sleepers.set(id, resolve);
    });
}

/** Ends every pending sleep at once; callers check whether they were stopped. */
export function wakeAll() {
    for (const [id, resolve] of sleepers) {
        GLib.source_remove(id);
        resolve();
    }
    sleepers.clear();
}
