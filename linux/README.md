# MyDGX Tray for GNOME

<p align="right"><a href="README.es.md">Versión en español</a></p>

A GNOME Shell extension with the same features and look as
[MyDGXTray for macOS](../macos/MyDGXTray/README.md): status in the top bar, SSH tunnel, model
profiles, shortcuts to the Dashboard, Open WebUI, ComfyUI and web apps, coding agents, and DGX
shutdown and reboot.

Works with GNOME Shell 46 to 51 (Ubuntu 24.04 and 26.04, Debian 13, Fedora 43 to 45). It needs GNOME: on other desktops, install MyDGX from the terminal ([main README](../README.md#deployment-on-dgx-os-or-ubuntu)). The interface is in Spanish or
English: Settings › General › Language follows the session language by default (English for any
language other than Spanish).

![MyDGX Tray in GNOME Shell: menu with the "Start another profile" submenu open](../docs/images/mydgx-gnome.png)

The [main README](../README.md#mydgx-tray-your-spark-from-the-menu-bar) explains each block of the
menu; it is the same on macOS and GNOME.

Opening OpenCode or Claude Code shows a picker of catalog skills grouped by
repository. Default skills always load and stay off that list. A project alias
creates `~/opencode/projects/<alias>` or `~/claude-code/projects/<alias>`.

## Installation

```bash
git clone https://github.com/yadox666/MyDGX.git
cd MyDGX/linux
./install.sh
```

Run it as your own user, not with `sudo`. `install.sh` installs the missing packages with `apt` or
`dnf` (asking for your sudo password once): `gjs`, the SSH client, libsecret, `gettext`, `rsync` to
deploy MyDGX on the DGX, Avahi to discover it on the network, `python3`, `git` and
`gnome-session-bin` (`gnome-session-inhibit` keeps the computer awake during long deployments). Use
`--no-deps` to skip that step.

A copy of the folder without `.git` (or without `git` installed) works too: the script then packs the
MyDGX source from the parent folder, following `.gitignore` and never including `.env` files.

If the extension is already installed, `install.sh` compares it with this checkout and only copies it
when something changed (another version or other files). `./install.sh --check` only reports the
status and exits with 1 when an update is needed; `--force` reinstalls anyway.

`install.sh` copies the extension to `~/.local/share/gnome-shell/extensions/mydgx-tray@yadox666.github.io`
and enables it. After an update, log out and back in (on X11, `Alt`+`F2`, `r`) to load the new code. On Wayland, GNOME Shell only detects new extensions at login: if the script says so,
log out and back in. MyDGX then appears in the top bar (the script already left it enabled); open
**Spark Setup Assistant…** from its menu. If it doesn't appear, run:

```bash
gnome-extensions enable mydgx-tray@yadox666.github.io
```

To uninstall (keeps `~/.MyDGX` and the key in the keyring):

```bash
./install.sh --uninstall
```

## Configuration

Open the preferences from the menu (**Settings…**) or with:

```bash
gnome-extensions prefs mydgx-tray@yadox666.github.io
```

The extension uses the same `~/.MyDGX/config` as the macOS app, so you can copy it as is:

```bash
mkdir -p ~/.MyDGX && chmod 700 ~/.MyDGX
scp mac:~/.MyDGX/config ~/.MyDGX/config && chmod 600 ~/.MyDGX/config
```

If the config points to an SSH key (`ssh.identityFile`), copy it to the same path too, with mode
`600`. If a key you own has open permissions, the extension sets it to `600`; other keys with open
permissions are rejected.

- **MyDGX API key:** stored in the GNOME keyring (libsecret). When SSH works, the extension imports it
  on its own from the DGX `.env`; you can also paste it in Settings or use **Import over SSH**. Without a keyring, it is stored in `~/.MyDGX/credentials/<account>.api-key`
  with mode `600`, the same format as on macOS.
- **known_hosts:** `~/.MyDGX/known_hosts` is used, separate from yours. The first connection accepts
  the host fingerprint (`accept-new`) and later ones verify it.
- **Terminal:** "Open SSH Terminal" and the coding agents try `kgx`, `gnome-terminal`, `ptyxis`,
  `x-terminal-emulator` and `xterm`. You can set another command in Settings › General.
- **Shutdown and reboot** need a sudoers rule on the DGX limited to those two commands, for example
  `/etc/sudoers.d/mydgx-power` (edit it with `sudo visudo -f /etc/sudoers.d/mydgx-power`):

  ```
  nvidia ALL=(root) NOPASSWD: /usr/sbin/shutdown -h now, /usr/sbin/shutdown -r now
  ```

The SSH tunnel stays up when the extension is disabled (GNOME disables extensions when the screen
locks). To close it, use **Shut down device › Stop connection and tunnel** in the
menu.

## Setup assistant, deployment and backups

Like the macOS app, Settings has:

- **Spark Setup Assistant** (also in the menu while there is no configured device): discovers the DGX
  on the network (Avahi), checks its fingerprint, creates or imports an SSH key, authorizes it with the
  user's password, inspects the device and installs MyDGX. It can also prepare an OEMDATA USB drive for
  the NVIDIA first boot.
- **Find DGX devices on the local network** (button above the device list): imports every DGX that already accepts your keys as a profile.
- **Profile types** (local, LAN, AxForge, remote). AxForge profiles keep their host keys only for the
  session: they are forgotten when the extension starts and when the device powers off.
- **Save and deploy** with the MyDGX source bundled in the extension (or your local checkout), and
  **Update from GitHub (main)** in a terminal.
- **DGX backup** to `~/.MyDGX/backups/<profile>/<date>`, readable only by you.
- **Updates**: checks the `tray-v*` GitHub Releases, verifies the `.sha256` and installs the new
  version, which takes effect at the next login.

Deployments, backups and installations run in a separate process (`jobrunner.js`): they keep going if
you close Settings or GNOME disables the extension when the screen locks, and the menu shows their
progress. The sudo password is passed through a pipe and is never written to disk.

## If the Spark changes

The extension recovers on its own, or tells you what to click, when the Spark changes:

- **New IP or name** (DHCP, renamed host, another SSH port): when the saved address stops answering,
  it tries ports 22, 65022 and 2222, the Spark's `<hostname>.local` name and the SSH hosts Avahi
  announces. It only accepts the machine that presents the host key you already trusted; then it
  saves the new address in the profile and notifies you.
- **Reinstalled system (new host key):** never accepted silently. The menu shows **Review the new
  identity…** with the saved and new fingerprints and the command to check it on the Spark itself.
  It replaces that `~/.MyDGX/known_hosts` entry only after you confirm.
- **This computer's key is no longer authorized:** **Authorize this computer again…** asks for the
  Spark's password once and adds the public key back.
- **Local port taken** by another program: the tunnel moves to a free port and saves it in the profile.
- **HTTPS certificate no longer matches the profile's CA:** **Use SSH tunnel** switches the profile to
  the tunnel, which needs no certificate.
- **Spark not found:** the menu offers to search the network and, if it does not show up, opens the
  setup assistant, which updates the existing profile instead of adding a duplicate.

## Differences from macOS

Not included: "Open at login" (the extension starts with the session) and "Quit". Updates are only
applied at the next login, because GNOME Shell cannot reload an extension on Wayland.

## Development and tests

```bash
make check        # JS and JSON syntax, regenerates po/en.po
make test         # gjs tests against a fake API (temporary HOME, ~/.MyDGX untouched)
make prefs-test   # builds the preferences window, its dialogs and the setup assistant
make pack         # installable zip in dist/
make release      # dist/MyDGXTray-<version>-gnome.zip + .sha256 for the tray-v<version> release
```

`make release` requires a clean tree (or `MYDGX_ALLOW_DIRTY=1`) because it bundles `git archive HEAD`
as the MyDGX source. Upload both files to the same GitHub Release as the macOS zip.

Against a real DGX (temporary HOME under `/tmp`, removed at the end):

```bash
MYDGX_LIVE_HOST=192.168.1.200 MYDGX_LIVE_USER=nvidia MYDGX_LIVE_PORT=65022 \
MYDGX_LIVE_IDENTITY=~/.ssh/my_key make live-test
```

`MYDGX_LIVE_PUBLIC_HOST`, `MYDGX_LIVE_PUBLIC_PORT` and `MYDGX_LIVE_KNOWN_HOSTS` are optional.

The recovery scenarios (Spark at an unknown address, changed host key, busy local port) also need the
Spark's hostname and a `known_hosts` that already trusts it:

```bash
MYDGX_LIVE_HOST=192.168.1.200 MYDGX_LIVE_USER=nvidia MYDGX_LIVE_PORT=65022 \
MYDGX_LIVE_IDENTITY=~/.ssh/my_key MYDGX_LIVE_HOSTNAME=spark-1a2b \
MYDGX_LIVE_KNOWN_HOSTS=~/.MyDGX/known_hosts make live-recovery-test
```

Visual test in a headless GNOME Shell (on Linux with `gnome-shell` installed; your session is not
touched). It opens the menu, expands "Start another profile" and saves screenshots to the given
directory:

```bash
SMOKE_MONITOR=1600x1200 bash tests/shell-smoke.sh /tmp/mydgx-smoke [path/to/MyDGX/.env]
```

With the `.env`, its `MYDGX_API_KEY` is used to reach the API on `127.0.0.1:8088`; the copy lives in
a temporary directory that is removed at the end. Use `SMOKE_LANG=en_US.UTF-8` for the English
interface.
