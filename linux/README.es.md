# MyDGX Tray para GNOME (Debian 13)

<p align="right"><a href="README.md">English version</a></p>

Extensión de GNOME Shell con la misma funcionalidad y aspecto que
[MyDGXTray de macOS](../macos/MyDGXTray/README.md): estado en la barra superior, túnel SSH,
perfiles de modelos, accesos a Dashboard, Open WebUI, ComfyUI y web apps, agentes de código,
apagado y reinicio del DGX.

Compatible con GNOME Shell 46, 47 y 48 (Debian 13 trae GNOME 48). Textos en español, con traducción
al inglés según el idioma de la sesión.

![MyDGX Tray en GNOME Shell: menú con el submenú «Arrancar otro perfil» abierto](../docs/images/mydgx-gnome.png)

El [README principal](../README.es.md#mydgx-tray-tu-spark-desde-la-barra-de-menús) explica cada
bloque del menú; es el mismo en macOS y en GNOME.

## Instalación

```bash
sudo apt install openssh-client gir1.2-secret-1 gnome-shell-extension-prefs gettext
cd linux
./install.sh
```

`install.sh` copia la extensión a `~/.local/share/gnome-shell/extensions/mydgx-tray@yadox666.github.io`
y la activa. En Wayland, GNOME Shell solo detecta extensiones nuevas al iniciar sesión: si el script lo
indica, cierra sesión, vuelve a entrar y ejecuta:

```bash
gnome-extensions enable mydgx-tray@yadox666.github.io
```

Desinstalar (conserva `~/.MyDGX` y la clave del llavero):

```bash
./install.sh --uninstall
```

## Configuración

Abre las preferencias desde el menú (**Preferencias…**) o con:

```bash
gnome-extensions prefs mydgx-tray@yadox666.github.io
```

La extensión usa el mismo `~/.MyDGX/config` que la app de macOS, así que puedes copiarlo tal cual:

```bash
mkdir -p ~/.MyDGX && chmod 700 ~/.MyDGX
scp mac:~/.MyDGX/config ~/.MyDGX/config && chmod 600 ~/.MyDGX/config
```

Si el config apunta a una clave SSH (`ssh.identityFile`), cópiala también al mismo camino con permisos
`600`. Las claves SSH con permisos abiertos se rechazan.

- **Clave API de MyDGX:** se guarda en el llavero de GNOME (libsecret). Si la conexión SSH funciona, la
  extensión la importa sola desde el `.env` del DGX; también puedes pegarla en Preferencias o usar
  **Importar por SSH**. Sin llavero disponible, se guarda en `~/.MyDGX/credentials/<cuenta>.api-key`
  con permisos `600`, el mismo formato que en macOS.
- **known_hosts:** se usa `~/.MyDGX/known_hosts`, separado del tuyo. La primera conexión acepta la huella
  del host (`accept-new`) y las siguientes la verifican.
- **Terminal:** para «Abrir Terminal SSH» y los agentes de código se prueba `kgx`, `gnome-terminal`,
  `ptyxis`, `x-terminal-emulator` y `xterm`. Puedes fijar otro comando en Preferencias › General.
- **Apagar y reiniciar** necesitan en el DGX una regla sudoers limitada a esos dos comandos, por ejemplo
  `/etc/sudoers.d/mydgx-power` (edítala con `sudo visudo -f /etc/sudoers.d/mydgx-power`):

  ```
  nvidia ALL=(root) NOPASSWD: /usr/sbin/shutdown -h now, /usr/sbin/shutdown -r now
  ```

El túnel SSH sigue activo cuando la extensión se desactiva (GNOME desactiva las extensiones al bloquear la
pantalla). Para cerrarlo, usa **Apagar equipo › Detener conexión y túnel** en el
menú.

## Diferencias con macOS

No están en la extensión: el asistente de primera configuración, desplegar o actualizar MyDGX en el DGX,
copias de seguridad, AxForge, la actualización automática de la app, «Abrir al iniciar sesión» (la
extensión arranca con la sesión) y «Salir».

## Desarrollo y pruebas

```bash
make check        # sintaxis JS y JSON, regenera po/en.po
make test         # 50 pruebas con gjs contra una API falsa (HOME temporal, sin tocar ~/.MyDGX)
make prefs-test   # construye la ventana de preferencias y sus diálogos
make pack         # zip instalable en dist/
```

Contra un DGX real (HOME temporal en `/tmp`, se borra al terminar):

```bash
MYDGX_LIVE_HOST=192.168.1.200 MYDGX_LIVE_USER=nvidia MYDGX_LIVE_PORT=65022 \
MYDGX_LIVE_IDENTITY=~/.ssh/mi_clave make live-test
```

`MYDGX_LIVE_PUBLIC_HOST`, `MYDGX_LIVE_PUBLIC_PORT` y `MYDGX_LIVE_KNOWN_HOSTS` son opcionales.

Prueba visual en un GNOME Shell sin pantalla (en un Linux con `gnome-shell` instalado; no toca tu
sesión). Abre el menú, despliega «Arrancar otro perfil» y guarda capturas en el directorio indicado:

```bash
SMOKE_MONITOR=1600x1200 bash tests/shell-smoke.sh /tmp/mydgx-smoke [ruta/al/.env/de/MyDGX]
```

Con el `.env` se usa su `MYDGX_API_KEY` para hablar con la API en `127.0.0.1:8088`; la copia vive en un
directorio temporal que se borra al terminar. Usa `SMOKE_LANG=en_US.UTF-8` para ver la interfaz en
inglés.
