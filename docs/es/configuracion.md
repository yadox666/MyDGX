# Configuración

MyDGX se configura con variables de entorno leídas del archivo `.env` en la raíz
del proyecto. Copia `.env.example` a `.env` y edita solo el archivo local. En el
DGX, el despliegue crea `.env` y nunca lo sobrescribe ni lo copia desde el Mac.

Los secretos (`*_API_KEY`, `*_TOKEN`) solo se leen en el servidor. Nunca se
devuelven al navegador, no se escriben en logs ni en SQLite, y no deben
aparecer en el código ni en Git. En los ejemplos se usan marcadores como
`YOUR_API_KEY`.

Un test (`test_every_setting_is_documented`) falla si se añade una variable sin
documentarla aquí.

### Cambiar parámetros desde Configuración

La tarjeta **Servidor · .env** de Configuración reescribe en `.env` solo estas
claves y las aplica al momento, salvo las marcadas con reinicio:
`ENABLE_SYSTEM_UPDATES`, `ENABLE_FIRMWARE_UPDATES`, `ENABLE_SERVICE_CONTROL`, `HF_TOKEN`, `HF_DOWNLOAD_WORKERS`, `MODEL_IMPORT_MAX_GB`, `BENCHMARK_ENABLED`,
`BENCHMARK_AUTO_NEW_MODELS`, `BENCHMARK_REPETITIONS`, `BENCHMARK_QUIET_SECONDS`,
`ASSISTANT_ENABLED`, `ASSISTANT_MODEL`, `ENABLE_PROFILE_AUTOSTART` (reinicio),
`DEFAULT_PROFILE_ID` (reinicio), `PROFILE_START_TIMEOUT_SECONDS`,
`MYDGX_SESSION_TTL_MINUTES`, `MYDGX_SESSION_MAX_HOURS`, `METRICS_RETENTION_HOURS`
y `LOG_RETENTION_DAYS`.

El token de Hugging Face se comprueba con Hugging Face antes de guardarlo y
nunca se vuelve a mostrar. El archivo queda con permisos `600` y se conservan
sus comentarios. Las claves de autenticación, de red y de operaciones
privilegiadas (`HOST`, `PORT`, `MYDGX_*_KEY`, `MYDGX_DASHBOARD_PASSWORD`,
`GATEWAY_API_KEY`…) solo se cambian a mano en `.env`.

`ENABLE_SYSTEM_UPDATES`, `ENABLE_FIRMWARE_UPDATES` y `ENABLE_SERVICE_CONTROL`
aparecen en el grupo **Mantenimiento del sistema**. Desactivarlas es inmediato;
activarlas exige escribir `ACTIVAR ACTUALIZACIONES`, `ACTIVAR FIRMWARE` o
`ACTIVAR SERVICIOS`, queda en la auditoría y genera un aviso en Notificaciones.

### Límite de reloj del GB10

En un GB10 detectado, Configuración muestra el interruptor **Límite de reloj
del GB10**. Tras una confirmación pone un techo a la GPU y limita los núcleos
de rendimiento (Cortex-X925) a 3000 MHz al momento, y un servicio de arranque
vuelve a aplicar los mismos límites en el próximo arranque. Los núcleos de
eficiencia (Cortex-A725, 2808 MHz como máximo) no se tocan: por debajo de esa
frecuencia el planificador pasa los hilos ocupados a esos núcleos y se pierde
velocidad. Quitarlo, también tras una confirmación, devuelve los relojes de
fábrica y borra ese servicio. No reinicia y no cambia el kernel. El programa se
copia al instalar los servicios systemd; hasta esa instalación, el interruptor
no cambia nada.

El techo de la GPU tiene dos opciones:

- **Equilibrado, 2200 MHz.** Es la opción predeterminada y la que ya había.
- **Eficiente, 1800 MHz.** La generación de tokens depende del ancho de banda de
  memoria, no del reloj. En las medidas del
  [foro de NVIDIA](https://forums.developer.nvidia.com/t/lets-optimize-dgx-spark/387929),
  bajar de 2200 a unos 1800 MHz gasta cerca de un 8 % menos energía por token y
  genera un 2 % más lento. La prefill sí escala con el reloj, así que se nota en
  prompts largos.

Cambiar de opción con el límite activo pide confirmación y lo vuelve a aplicar
al momento.

### Memoria reservada para la pantalla por el firmware

El firmware aparta parte de la memoria unificada para la pantalla: 2 GB por
defecto. Desde el firmware OTA2610 es configurable, y **Auto** reserva solo
512 MiB si no hay monitor conectado al arrancar. Salud lee la variable UEFI
`NvidiaDispFrmStatus`, que el firmware vuelve a publicar en cada arranque, y
muestra el tamaño reservado en Memoria. Si pasa de 512 MiB, un hallazgo
informativo dice cuántos MiB recuperarías y cómo: elegir Auto en la UEFI, en
Advanced > Advanced Menu > Display Reserved Memory, o arrancar sin monitor si
Auto ya está elegido. Si la variable no existe, lo más probable es que el
firmware sea anterior a OTA2610. MyDGX solo lee la variable; nunca escribe
ajustes del firmware.

### Punto caliente del SoC y afinidad de CPU

`nvidia-smi` solo da la temperatura de la GPU. En algunos DGX Spark, las zonas
`acpitz` del SoC llegan a 95-97 °C y el equipo se apaga sin dejar logs mientras
la GPU marca 60-70 °C. MyDGX lee el máximo de `/sys/class/thermal` en cada
muestra y lo muestra como **Punto caliente del SoC** en el panel, en Telemetría
y en Salud. Salud avisa a partir de 88 °C y marca crítico a partir de 93 °C.

Si sube, mejora la ventilación y aplica antes el límite de reloj del GB10: baja
los Cortex-X925 a 3000 MHz y suele bastar. Si no basta, el
editor de perfiles ofrece la opción experimental **Afinidad de CPU del motor**,
que fija llama.cpp y Privacy Filter a los núcleos Cortex-A725. MyDGX detecta
esos núcleos en cada equipo, por el `midr_el1` de cada CPU o, si falta, por su
frecuencia máxima. No afecta a vLLM, a Ollama ni a los endpoints externos,
porque MyDGX no arranca esos procesos. Se aplica al arrancar cada modelo.

El coste es real: todo el motor corre en núcleos más lentos. En el foro de
NVIDIA, vLLM fue un 43 % más lento con todo el proceso fijado; fijar solo su
hilo `EngineCore` no tuvo coste, pero MyDGX no fija hilos sueltos. Mide con un
benchmark antes y después. Es un parche: si una unidad se calienta mucho más
rápido que otra igual con la misma carga, lo probable es la pasta térmica o el
contacto del disipador, y conviene pedir revisión o RMA.

## Servidor y acceso

| Variable | Por defecto | Descripción |
|---|---|---|
| `APP_NAME` | `MyDGX` | Nombre mostrado. |
| `HOST` | `127.0.0.1` | Dirección del dashboard. Con una dirección de red configura contraseña o clave API. |
| `PORT` | `8088` | Puerto del dashboard. |
| `MYDGX_API_KEY` | vacío | **Secreto.** Clave para `/api/*`, cabecera `X-MyDGX-Key`. |
| `MYDGX_DASHBOARD_PASSWORD` | vacío | **Secreto.** Si se define, activa el login web y una cookie de sesión `HttpOnly`. |
| `MYDGX_SESSION_TTL_MINUTES` | `60` | Cierre de la sesión web por inactividad. El dashboard la renueva mientras haces clic, escribes, desplazas o mueves el ratón; el sondeo automático en segundo plano no cuenta. Se limita entre 1 minuto y 24 horas. |
| `MYDGX_SESSION_MAX_HOURS` | `12` | Duración máxima de la sesión desde que entras, aunque sigas trabajando. Se limita entre 1 hora y 7 días, y nunca es menor que el cierre por inactividad. |
| `DUCKDNS_DOMAIN` | vacío | Subdominio DuckDNS o nombre completo terminado en `.duckdns.org`. Admite varios separados por comas. |
| `DUCKDNS_TOKEN` | vacío | **Secreto.** Token de DuckDNS; se usa únicamente en el DGX. |
| `TRUSTED_HOSTS` | vacío | Nombres extra aceptados en la cabecera `Host` (por ejemplo `spark.lan`), separados por comas. Loopback y la dirección de escucha ya se aceptan. |
| `DATABASE_PATH` | `./data/mydgx.db` | Base de datos SQLite. |
| `DEVICE_VARIANT_OVERRIDE` | vacío | Fuerza la identidad del equipo: `nvidia`, `asus`, `hp`, `lenovo`, `dell` o `generic`. |

Para instalar el actualizador horario de DuckDNS, configura ambos valores
directamente en el `.env` del DGX y ejecuta desde una terminal:

```bash
./start.sh deploy --duckdns --repair --interactive
```

El token no se copia desde el Mac ni aparece en los logs. El temporizador se
ejecuta al arrancar y después aproximadamente cada hora.

## Telemetría y logs

| Variable | Por defecto | Descripción |
|---|---|---|
| `METRICS_INTERVAL_SECONDS` | `5` | Intervalo de muestreo. |
| `METRICS_RETENTION_HOURS` | `168` | Horas de histórico de métricas. |
| `LOG_RETENTION_DAYS` | `30` | Días de logs técnicos. |

## Servicios locales

| Variable | Por defecto | Descripción |
|---|---|---|
| `OLLAMA_URL` | `http://127.0.0.1:11434` | Ollama. |
| `OPENWEBUI_URL` | `http://127.0.0.1:3000` | Open WebUI (uso interno). |
| `OPENWEBUI_PUBLIC_URL` | vacío | URL de Open WebUI que abre el navegador, por ejemplo a través del túnel. |
| `OPENWEBUI_TOOL_API_KEY` | vacío | **Secreto.** Clave con la que Open WebUI llama a `/api/openwebui/tools/*`. La genera el despliegue. |
| `DGX_DASHBOARD_URL` | `http://127.0.0.1:11000` | Dashboard oficial de NVIDIA. |
| `VLLM_URL` | `http://127.0.0.1:8000` | vLLM externo. |
| `SGLANG_URL` | `http://127.0.0.1:30000` | SGLang externo. |
| `TRTLLM_URL` | `http://127.0.0.1:8001` | TensorRT-LLM externo. |
| `LMSTUDIO_URL` | `http://127.0.0.1:1234` | LM Studio (servidor compatible con OpenAI). |
| `COMFYUI_URL` | `http://127.0.0.1:8188` | ComfyUI. |
| `COMFYUI_PUBLIC_URL` | vacío | URL de ComfyUI para el navegador. |
| `WHISPER_URL` | `http://127.0.0.1:9000` | Servicio de transcripción. |
| `TTS_URL` | `http://127.0.0.1:9010` | Servicio de síntesis de voz. |
| `RIVA_URL` | `http://127.0.0.1:8002` | NVIDIA Riva. |
| `MULTIMODAL_MAX_UPLOAD_MB` | `64` | Tamaño máximo de archivo en el Laboratorio IA. |

## Hugging Face

| Variable | Por defecto | Descripción |
|---|---|---|
| `HF_HOME` | `~/.cache/huggingface` | Caché de modelos. |
| `HF_TOKEN` | vacío | **Secreto.** Para repositorios privados o con acceso restringido y mayor cuota. |
| `HF_DOWNLOAD_WORKERS` | `4` | Descargas paralelas de archivos. |
| `MODEL_IMPORT_MAX_GB` | `512` | Tamaño máximo de un ZIP en **Modelos → Importar ZIP**. Además, el ZIP y su extracción deben caber en el disco con 2 GiB de margen. |

## llama.cpp

| Variable | Por defecto | Descripción |
|---|---|---|
| `LLAMA_CPP_SERVER_PATH` | `llama-server` | Ejecutable principal. |
| `LLAMA_CPP_B10679_PATH` | vacío | Build b10679 anterior, usada por los modelos que la requieren. Al actualizar a v1.0.0 se conserva en `/usr/local/lib/mydgx/llama-b10679/llama-server`. |
| `LLAMA_CPP_B11429_PATH` | vacío | Build fijada b11429 (Cyber Harness), usada por los modelos que la requieren. |

## Perfiles y apps

| Variable | Por defecto | Descripción |
|---|---|---|
| `ENABLE_PROFILE_AUTOSTART` | `true` | Recarga el perfil predeterminado al arrancar MyDGX. |
| `DEFAULT_PROFILE_ID` | vacío | Perfil predeterminado inicial (normalmente se elige con *Solo predeterminado*). |
| `PROFILE_BIND_HOST` | `127.0.0.1` | Dirección en la que escuchan los runtimes de perfil. |
| `PROFILE_START_TIMEOUT_SECONDS` | `180` | Espera máxima a que un modelo responda al arrancar. |
| `PROFILE_RESTORE_RETRY_SECONDS` | `300` | Reintento de restauración del perfil predeterminado tras un fallo. |
| `PROFILE_APPS_ROOT` | home del usuario | Directorio cuyos subdirectorios con `start.sh` pueden ser apps de perfil. |
| `PROFILE_APPS` | vacío | Lista blanca opcional de apps (`rag-ai,otra`). Vacío: todas las válidas. |
| `MYDGX_RECIPES_URL` | `recipes/recipes.json` de `yadox666/mydgx-benchmarks` | Catálogo de *Buscar recetas*. Solo se acepta `https://raw.githubusercontent.com/…`; si falla y existe `config/recipes.json`, se usa esa copia. |

## Gateway

| Variable | Por defecto | Descripción |
|---|---|---|
| `GATEWAY_ENABLED` | `true` | Arranca el gateway con MyDGX. |
| `GATEWAY_HOST` | `127.0.0.1` | Dirección del gateway. Recomendado: solo localhost y túnel SSH. |
| `GATEWAY_PORT` | `4000` | Puerto del gateway. |
| `GATEWAY_API_KEY` | vacío | **Secreto.** Obligatoria si el gateway escucha en la red. |
| `GATEWAY_REQUEST_TIMEOUT_SECONDS` | `600` | Timeout de inferencia. |
| `GATEWAY_MAX_REQUEST_MB` | `32` | Tamaño máximo de petición. |
| `GATEWAY_LITELLM_PORT` | `4001` | Puerto interno del adaptador LiteLLM (Responses y Anthropic). |
| `GATEWAY_CORS_ORIGINS` | vacío | Orígenes de navegador permitidos, separados por comas. |

La búsqueda web del gateway no tiene variable de entorno. Está activada por
defecto y se cambia en **Configuración → Gateway**. OpenCode la usa en el
siguiente arranque.

Host, puerto, timeout y tamaño también se cambian desde *Configuración*. Lo
guardado en la interfaz tiene prioridad sobre `.env`.

Los mensajes de error del gateway (`error.message`) salen en inglés salvo que el
cliente pida español con `X-MyDGX-Language: es` o `Accept-Language: es`. Nunca
se traduce la salida de los modelos.

## Idioma

El Spark tiene un idioma, `es` o `en`. Es el idioma **por defecto**, no
obligatorio: cada usuario puede elegir otro en el panel, en las bandejas o en
Open WebUI.

| Variable | Por defecto | Descripción |
|---|---|---|
| `MYDGX_SPARK_LANGUAGE` | el de la instalación | Idioma del Spark. La primera instalación lo pregunta (`deploy.sh`, MyDGXTray y la extensión de GNOME; la misma variable en el entorno de `deploy.sh` lo indica sin preguntar) y después se cambia en **Configuración → Idioma del DGX**. Un despliegue posterior no lo cambia. Sin valor, se usa el `MYDGX_LANGUAGE` de `/etc/mydgx/components.env` y, si no, inglés. Es independiente de `MYDGX_LANGUAGE`, que solo elige el idioma de los mensajes de los scripts. |

Qué sigue al idioma del Spark:

| Componente | Efecto |
|---|---|
| Panel web | En *Automático*, se muestra en el idioma del Spark. |
| MyDGXTray y la extensión de GNOME | En *Automático*, usan el idioma del último Spark conectado. MyDGXTray lo aplica al volver a abrirse; la extensión, al momento. |
| Open WebUI | Idioma por defecto de la interfaz (`DEFAULT_LOCALE`, se aplica al reiniciar Open WebUI) y de la lectura en voz alta. |
| OCR de Docling | `es`: EasyOCR en español e inglés; `en`: solo inglés. |
| Voz (TTS) | Idioma de la lectura cuando la petición no indica otro. |
| Dictado (Whisper) | Sin cambios: detecta el idioma en cada grabación, para no obligar a todos a dictar en el mismo. |

Si un administrador puso en Open WebUI otro idioma de interfaz, de lectura o de
OCR, MyDGX lo respeta.

| Dónde | Cómo se elige |
|---|---|
| Interfaz web | Idioma del Spark (*Automático*) o el del navegador si aún no lo conoce; se fija para ese navegador con el botón ES/EN de la cabecera o en *Configuración*. |
| API del dashboard (`/api/`) | Cabecera `X-MyDGX-Language` o `Accept-Language`; por defecto, español. |
| Gateway (`/v1/`) | Igual, pero por defecto inglés. |
| `start.sh`, `deploy.sh`, `serverize` | `MYDGX_LANGUAGE=es` o `en`; si no está, `LC_ALL`, `LC_MESSAGES`, `LANG` o `LANGUAGE`; con `C`/`POSIX`, el idioma de macOS; si no, inglés. `deploy.sh` lo pasa al DGX. |

Los logs internos (*Logs* y `logs/`) se guardan siempre en español.

## Dimensionado del DGX Spark

| Variable | Por defecto | Descripción |
|---|---|---|
| `SPARK_CLUSTER_SIZE` | `1` | Número de Spark enlazados (1 a 4), para calcular memoria y ancho de banda. |
| `SPARK_MEMORY_BANDWIDTH_GBPS` | `273` | Ancho de banda por Spark, usado para estimar tokens por segundo. |

## Operaciones privilegiadas

| Variable | Por defecto | Descripción |
|---|---|---|
| `ENABLE_SYSTEM_UPDATES` | `false` | Permite aplicar actualizaciones APT y la reparación del sistema. Editable desde Configuración con confirmación. |
| `ENABLE_FIRMWARE_UPDATES` | `false` | Permite instalar firmware con fwupd. Editable desde Configuración con confirmación. |
| `ENABLE_SERVICE_CONTROL` | `false` | Permite arrancar, parar y reiniciar servicios de la lista. Editable desde Configuración con confirmación. |
| `MANAGED_SERVICES` | `mydgx,mydgx-gateway,mydgx-searxng,mydgx-comfyui,mydgx-whisper,ollama,docker,open-webui` | Lista cerrada de servicios controlables. |

## Asistente

| Variable | Por defecto | Descripción |
|---|---|---|
| `ASSISTANT_ENABLED` | `true` | Activa MyDGX Copilot. |
| `ASSISTANT_MODEL` | `llama3.2:3b` | Modelo preferido (Ollama o alias de un perfil cargado). |
| `ASSISTANT_FALLBACK_TO_AVAILABLE` | `true` | Usa otro modelo local con herramientas si el preferido no está. |
| `ASSISTANT_MIN_FALLBACK_PARAMETERS_B` | `3.0` | Tamaño mínimo, en miles de millones de parámetros, del modelo de reserva. |
| `ASSISTANT_MAX_TOOL_ROUNDS` | `6` | Rondas máximas de herramientas por respuesta. |
| `ASSISTANT_ACTION_TTL_SECONDS` | `300` | Caducidad de las acciones propuestas sin confirmar. |

## Benchmarks

| Variable | Por defecto | Descripción |
|---|---|---|
| `BENCHMARK_ENABLED` | `true` | Activa los benchmarks. |
| `BENCHMARK_AUTO_NEW_MODELS` | `true` | Mide automáticamente los modelos nuevos cuando el equipo está libre. |
| `BENCHMARK_REPETITIONS` | `3` | Repeticiones por prueba. |
| `BENCHMARK_TELEMETRY_INTERVAL_SECONDS` | `1.0` | Muestreo de telemetría durante la medición. |
| `BENCHMARK_QUIET_SECONDS` | `120` | Tiempo sin actividad requerido antes de medir automáticamente. |
| `BENCHMARK_QUEUE_POLL_SECONDS` | `20` | Frecuencia de revisión de la cola. |
| `BENCHMARK_QUEUE_MAX_AGE_HOURS` | `24` | Antigüedad máxima de una entrada en cola. |
| `BENCHMARK_RELEASE_IDLE_OLLAMA` | `true` | Descarga modelos de Ollama inactivos antes de medir. |
| `BENCHMARK_REPORT_GITHUB_REPO` | vacío | Repositorio `owner/nombre` donde **Publicar en GitHub** sube el informe de benchmarks. Vacío desactiva la publicación. |
| `BENCHMARK_REPORT_GITHUB_BRANCH` | `main` | Rama donde se escribe el informe. |
| `BENCHMARK_REPORT_GITHUB_PATH` | `benchmarks` | Carpeta del repositorio para los informes (`mydgx-benchmarks-AAAA-MM-DD.md`). |
| `BENCHMARK_REPORT_GITHUB_TOKEN` | vacío | Token *fine-grained* con permiso **Contents: read and write** solo sobre ese repositorio. También autoriza la publicación del catálogo en GitHub Pages si `BENCHMARK_CATALOG_GITHUB_TOKEN` está vacío. Se cambia en Configuración; el valor no se muestra ni se registra. |
| `BENCHMARK_CATALOG_GITHUB_TOKEN` | vacío | Token para publicar el catálogo en el repositorio de GitHub Pages. Si está vacío se usa `BENCHMARK_REPORT_GITHUB_TOKEN`. Se guarda desde Configuración → Token de GitHub. |

## Variables del despliegue

Las lee `start.sh deploy` en el Mac, no el backend:

| Variable | Descripción |
|---|---|
| `OPENWEBUI_VERSION` | Versión de Open WebUI (fijada por defecto). |
| `SEARXNG_IMAGE` | Imagen de SearXNG, fijada por digest. |
| `COMFYUI_REF` | Commit de ComfyUI. Su PyTorch, torchvision, torchaudio y el índice CUDA 13.0 del que salen están fijados en `config/components.env` (`MYDGX_PIN_COMFYUI_TORCH*`). |
| `MYDGX_INSTALL_OPENWEBUI`, `_SEARXNG`, `_DOCLING`, `_COMFYUI`, `_WHISPER`, `_TTS`, `_HASHCAT`, `_TENSORFOLD` | `0` omite ese componente (el asistente de instalación los fija según sus casillas). Las versiones fijadas están en `config/components.env`. |
| `MYDGX_KNOWN_HOSTS` | Archivo de claves SSH de confianza (por defecto `~/.MyDGX/known_hosts`). |
| `MYDGX_SSH_HOST_FINGERPRINT` | Huella esperada del DGX (`SHA256:...`) para despliegues no interactivos. |
| `MYDGX_SSH_ACCEPT_NEW` | `1` acepta una clave nueva sin confirmar. Solo para equipos efímeros. |
| `MYDGX_HASHCAT_SHA256` | SHA-256 esperado si se cambia la versión de hashcat. |
| `MYDGX_TENSORFOLD_SHA256` | SHA-256 esperado si se cambia la versión o la plataforma de TensorFold. |
| `MYDGX_CLAUDE_INSTALLER_SHA256` | SHA-256 del instalador nativo de Claude Code. |

Ver [Seguridad](seguridad.md) para el detalle de verificación.
