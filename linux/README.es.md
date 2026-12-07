# MyDGX Tray para GNOME

<p align="right"><a href="README.md">English version</a></p>

Extensión de GNOME Shell con la misma funcionalidad y aspecto que
[MyDGXTray de macOS](../macos/MyDGXTray/README.md): estado en la barra superior, túnel SSH,
perfiles de modelos, accesos a Dashboard, Open WebUI, ComfyUI y web apps, agentes de código,
apagado y reinicio del DGX.

Compatible con GNOME Shell 46 a 51 (Ubuntu 24.04 y 26.04, Debian 13, Fedora 43 a 45). Necesita GNOME: en otros escritorios, instala MyDGX desde la terminal ([README principal](../README.es.md#despliegue-en-dgx-os-o-ubuntu)). Interfaz en español o en inglés:
Preferencias › General › Idioma sigue por defecto el idioma de la sesión (inglés para cualquier idioma
que no sea el español).

![MyDGX Tray en GNOME Shell: menú con el submenú «Arrancar otro perfil» abierto](../docs/images/mydgx-gnome.png)

El [README principal](../README.es.md#mydgx-tray-tu-spark-desde-la-barra-de-menús) explica cada
bloque del menú; es el mismo en macOS y en GNOME.

Al abrir OpenCode o Claude Code, un diálogo lista los skills del catálogo
agrupados por repositorio. Los skills por defecto se cargan siempre y no salen
en esa lista. Un alias de proyecto crea `~/opencode/projects/<alias>` o
`~/claude-code/projects/<alias>`.

## Instalación

```bash
git clone https://github.com/yadox666/MyDGX.git
cd MyDGX/linux
./install.sh
```

Ejecútalo con tu usuario, sin `sudo`. `install.sh` instala con `apt` o `dnf` los paquetes que falten
(pide la contraseña de sudo una vez): `gjs`, el cliente SSH, libsecret, `gettext`, `rsync` para
desplegar MyDGX en el DGX, Avahi para descubrirlo en la red, `python3`, `git` y `gnome-session-bin`
(`gnome-session-inhibit` evita que el equipo se suspenda durante despliegues largos). Con `--no-deps`
se salta ese paso.

También funciona con una copia de la carpeta sin `.git` (o sin `git` instalado): el script empaqueta
entonces el código de MyDGX de la carpeta superior, siguiendo `.gitignore` y sin incluir nunca ficheros
`.env`.

Si la extensión ya está instalada, `install.sh` la compara con esta copia y solo la sustituye si algo
cambió (otra versión u otros ficheros). `./install.sh --check` solo informa del estado y sale con 1 si
hace falta actualizar; `--force` la reinstala igualmente.

`install.sh` copia la extensión a `~/.local/share/gnome-shell/extensions/mydgx-tray@yadox666.github.io`
y la activa. Tras una actualización, cierra sesión y vuelve a entrar (en X11, `Alt`+`F2`, `r`) para
cargar el código nuevo. En Wayland, GNOME Shell solo detecta extensiones nuevas al iniciar sesión: si el script lo
indica, cierra sesión y vuelve a entrar. MyDGX aparece entonces en la barra superior (el script ya la
dejó activada); abre **Asistente de instalación Spark…** desde su menú. Si no aparece, ejecuta:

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
`600`. Si una clave tuya tiene permisos abiertos, la extensión la deja en `600`; las demás claves con
permisos abiertos se rechazan.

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

## Asistente, despliegue y copias de seguridad

Como en la app de macOS, Preferencias incluye:

- **Asistente de instalación Spark** (también en el menú mientras no haya ningún equipo configurado):
  descubre el DGX en la red (Avahi), comprueba su huella, crea o importa una clave SSH, la autoriza con
  la contraseña del usuario, inspecciona el equipo e instala MyDGX. También prepara un USB OEMDATA
  para el primer arranque de NVIDIA.
- **Buscar DGX en la red local** (botón de la lista de equipos): importa como perfiles los DGX que ya aceptan tus claves.
- **Tipos de perfil** (local, LAN, AxForge, remoto). Los perfiles AxForge guardan sus huellas solo
  durante la sesión: se olvidan al arrancar la extensión y al apagar el equipo.
- **Guardar y desplegar** con el código de MyDGX incluido en la extensión (o tu copia local), y
  **Actualizar desde GitHub (main)** en un terminal.
- **Copia de seguridad del DGX** en `~/.MyDGX/backups/<perfil>/<fecha>`, legible solo por ti.
- **Actualizaciones**: consulta las releases `tray-v*` de GitHub, verifica el `.sha256` e instala la
  versión nueva, que se aplica al iniciar sesión de nuevo.

Los despliegues, copias e instalaciones corren en un proceso aparte (`jobrunner.js`): siguen aunque
cierres Preferencias o GNOME desactive la extensión al bloquear la pantalla, y el menú muestra su
progreso. La contraseña de sudo viaja por una tubería y nunca se escribe en disco.

## Si el Spark cambia

La extensión se recupera sola, o te dice qué pulsar, cuando el Spark cambia:

- **Nueva IP o nuevo nombre** (DHCP, cambio de hostname, otro puerto SSH): si la dirección guardada no
  responde, prueba los puertos 22, 65022 y 2222, su nombre `<hostname>.local` y los equipos SSH que
  anuncia Avahi. Solo acepta el equipo que presenta la misma clave de host que ya confiabas; entonces
  guarda la dirección nueva en el perfil y te avisa.
- **Sistema reinstalado (otra clave de host):** nunca la acepta en silencio. El menú muestra **Revisar
  la nueva identidad…** con la huella guardada, la nueva y el comando para comprobarla en el propio
  Spark. Solo sustituye esa entrada de `~/.MyDGX/known_hosts` si confirmas.
- **La clave de este equipo ya no está autorizada:** **Volver a autorizar este equipo…** pide la
  contraseña del Spark una vez y vuelve a añadir la clave pública.
- **Puerto local ocupado** por otro programa: el túnel pasa a un puerto libre y lo guarda en el perfil.
- **Certificado HTTPS que ya no coincide con la CA del perfil:** **Usar túnel SSH** cambia el perfil al
  túnel, que no necesita certificado.
- **No se encuentra el Spark:** el menú ofrece buscarlo en la red y, si no aparece, abre el asistente,
  que actualiza el perfil existente en lugar de duplicarlo.

## Diferencias con macOS

No están: «Abrir al iniciar sesión» (la extensión arranca con la sesión) y «Salir». Las
actualizaciones se aplican al volver a iniciar sesión, porque GNOME Shell no puede recargar una
extensión en Wayland.

## Desarrollo y pruebas

```bash
make check        # sintaxis JS y JSON, regenera po/en.po
make test         # pruebas con gjs contra una API falsa (HOME temporal, sin tocar ~/.MyDGX)
make prefs-test   # construye la ventana de preferencias, sus diálogos y el asistente
make pack         # zip instalable en dist/
make release      # dist/MyDGXTray-<versión>-gnome.zip + .sha256 para la release tray-v<versión>
```

`make release` exige un árbol limpio (o `MYDGX_ALLOW_DIRTY=1`) porque incluye `git archive HEAD` como
código de MyDGX. Sube ambos ficheros a la misma release de GitHub que el zip de macOS.

Contra un DGX real (HOME temporal en `/tmp`, se borra al terminar):

```bash
MYDGX_LIVE_HOST=192.168.1.200 MYDGX_LIVE_USER=nvidia MYDGX_LIVE_PORT=65022 \
MYDGX_LIVE_IDENTITY=~/.ssh/mi_clave make live-test
```

`MYDGX_LIVE_PUBLIC_HOST`, `MYDGX_LIVE_PUBLIC_PORT` y `MYDGX_LIVE_KNOWN_HOSTS` son opcionales.

Los escenarios de recuperación (Spark en una dirección desconocida, clave de host cambiada, puerto local
ocupado) necesitan además el hostname del Spark y un `known_hosts` que ya confíe en él:

```bash
MYDGX_LIVE_HOST=192.168.1.200 MYDGX_LIVE_USER=nvidia MYDGX_LIVE_PORT=65022 \
MYDGX_LIVE_IDENTITY=~/.ssh/mi_clave MYDGX_LIVE_HOSTNAME=spark-1a2b \
MYDGX_LIVE_KNOWN_HOSTS=~/.MyDGX/known_hosts make live-recovery-test
```

Prueba visual en un GNOME Shell sin pantalla (en un Linux con `gnome-shell` instalado; no toca tu
sesión). Abre el menú, despliega «Arrancar otro perfil» y guarda capturas en el directorio indicado:

```bash
SMOKE_MONITOR=1600x1200 bash tests/shell-smoke.sh /tmp/mydgx-smoke [ruta/al/.env/de/MyDGX]
```

Con el `.env` se usa su `MYDGX_API_KEY` para hablar con la API en `127.0.0.1:8088`; la copia vive en un
directorio temporal que se borra al terminar. Usa `SMOKE_LANG=en_US.UTF-8` para ver la interfaz en
inglés.
