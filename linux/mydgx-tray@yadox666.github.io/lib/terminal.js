import GLib from 'gi://GLib';

import * as Config from './config.js';
import {_} from './i18n.js';
import {findProgram, spawnDetached} from './process.js';

const TERMINALS = [
    ['kgx', ['--']],
    ['gnome-terminal', ['--']],
    ['ptyxis', ['--']],
    ['x-terminal-emulator', ['-e']],
    ['xterm', ['-e']],
];

export function terminalArgv(script, settings = Config.loadSettings()) {
    const custom = (settings.terminalCommand ?? '').trim();
    if (custom) {
        const [, argv] = GLib.shell_parse_argv(custom);
        return [...argv, script];
    }
    for (const [name, prefix] of TERMINALS) {
        const path = findProgram(name);
        if (path)
            return [path, ...prefix, script];
    }
    throw new Error(_('No se encontró ningún terminal. Indica uno en Preferencias.'));
}

/** Writes a 0700 script to ~/.MyDGX/bin and opens it in the user's terminal. */
export function launchScript(name, body, settings = Config.loadSettings()) {
    Config.ensureSupportLayout();
    const path = GLib.build_filenamev([Config.BIN_DIR, name]);
    Config.writePrivateFile(path, `#!/bin/bash\n${body}\n`);
    GLib.chmod(path, 0o700);
    spawnDetached(terminalArgv(path, settings));
    return path;
}
