# MyDGX Tray for GNOME (Debian 13)

<p align="right"><a href="README.es.md">Versión en español</a></p>

A GNOME Shell extension with the same features and look as
[MyDGXTray for macOS](../macos/MyDGXTray/README.md): status in the top bar, SSH tunnel, model
profiles, shortcuts to the Dashboard, Open WebUI, ComfyUI and web apps, coding agents, and DGX
shutdown and reboot.

Works with GNOME Shell 46, 47 and 48 (Debian 13 ships GNOME 48). The interface is in Spanish and
switches to English when the session language is English.

![MyDGX Tray in GNOME Shell: menu with the "Start another profile" submenu open](../docs/images/mydgx-gnome.png)

The [main README](../README.md#mydgx-tray-your-spark-from-the-menu-bar) explains each block of the
menu; it is the same on macOS and GNOME.

## Installation

```bash
sudo apt install openssh-client gir1.2-secret-1 gnome-shell-extension-prefs gettext
cd linux
./install.sh
```

`install.sh` copies the extension to `~/.local/share/gnome-shell/extensions/mydgx-tray@yadox666.github.io`
and enables it. On Wayland, GNOME Shell only detects new extensions at login: if the script says so,
log out, log back in and run:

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
`600`. SSH keys with open permissions are rejected.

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

## Differences from macOS

Not included in the extension: the first-run setup assistant, deploying or updating MyDGX on the DGX,
backups, AxForge, automatic app updates, "Open at login" (the extension starts with the session) and
"Quit".

## Development and tests

```bash
make check        # JS and JSON syntax, regenerates po/en.po
make test         # 50 gjs tests against a fake API (temporary HOME, ~/.MyDGX untouched)
make prefs-test   # builds the preferences window and its dialogs
make pack         # installable zip in dist/
```

Against a real DGX (temporary HOME under `/tmp`, removed at the end):

```bash
MYDGX_LIVE_HOST=192.168.1.200 MYDGX_LIVE_USER=nvidia MYDGX_LIVE_PORT=65022 \
MYDGX_LIVE_IDENTITY=~/.ssh/my_key make live-test
```

`MYDGX_LIVE_PUBLIC_HOST`, `MYDGX_LIVE_PUBLIC_PORT` and `MYDGX_LIVE_KNOWN_HOSTS` are optional.

Visual test in a headless GNOME Shell (on Linux with `gnome-shell` installed; your session is not
touched). It opens the menu, expands "Start another profile" and saves screenshots to the given
directory:

```bash
SMOKE_MONITOR=1600x1200 bash tests/shell-smoke.sh /tmp/mydgx-smoke [path/to/MyDGX/.env]
```

With the `.env`, its `MYDGX_API_KEY` is used to reach the API on `127.0.0.1:8088`; the copy lives in
a temporary directory that is removed at the end. Use `SMOKE_LANG=en_US.UTF-8` for the English
interface.
