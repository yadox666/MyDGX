# Referencia de la API

MyDGX expone dos APIs HTTP:

| Servicio | Dirección por defecto | Para qué |
|---|---|---|
| **Dashboard** | `http://127.0.0.1:8088/api/...` | Administrar el equipo: telemetría, modelos, perfiles, motores, benchmarks, sistema, logs y asistente. |
| **Gateway** | `http://127.0.0.1:4000/v1/...` | Consumir los modelos de los perfiles cargados con protocolo OpenAI (y Anthropic `/v1/messages`). |

Esta página lista **todos** los endpoints. Un test (`test_every_route_is_documented`)
falla si se añade una ruta sin documentarla aquí.

## Autenticación y protecciones

**Dashboard.**

- Si `MYDGX_API_KEY` está definida, cada petición a `/api/*` (salvo
  `GET /api/health`) debe llevar la cabecera `X-MyDGX-Key: YOUR_API_KEY`.
- Sin clave y escuchando solo en loopback (`HOST=127.0.0.1`), la API acepta
  peticiones sin cabecera. Si `HOST` no es loopback y no hay clave, responde
  `503 Configura MYDGX_API_KEY para acceso de red`.
- Las herramientas de Open WebUI (`/api/openwebui/tools/*`) usan su propia clave
  `OPENWEBUI_TOOL_API_KEY`, que gestiona el despliegue.

**Gateway.** Los clientes en loopback (por ejemplo a través de un túnel SSH) no
necesitan clave. Los demás deben enviar `Authorization: Bearer YOUR_GATEWAY_API_KEY`
o `x-api-key: YOUR_GATEWAY_API_KEY`. El gateway no arranca en una dirección de red
sin `GATEWAY_API_KEY`.

**Ambos servicios rechazan peticiones de navegador de otras webs:**

- `Host` debe ser loopback, la IP en la que escucha el servicio (o las del propio
  equipo si escucha en todas) o un nombre de `TRUSTED_HOSTS`. Protege contra DNS
  rebinding. Respuesta: `403 Host no permitido`.
- En `POST`, `PUT`, `PATCH` y `DELETE` se rechaza un `Origin` distinto del propio
  (o de los orígenes CORS permitidos) y `Sec-Fetch-Site: cross-site`.
  `curl`, scripts y servidores no envían `Origin`, así que no se ven afectados.

**Confirmaciones.** Las operaciones destructivas o de impacto exigen un texto de
confirmación exacto en el cuerpo o en `?confirm=`; se indica en cada endpoint.
Así un clic o una petición accidental no borra ni detiene nada.

**Trabajos.** Las operaciones largas (descargas, verificaciones, arranque de
perfiles, benchmarks, actualizaciones) devuelven `{"job_id": "..."}` y siguen en
segundo plano. Su progreso se consulta en `GET /api/jobs/{job_id}`.

**Errores.** Formato FastAPI: `{"detail": "mensaje en español"}` con el código
HTTP adecuado (`400` validación, `403` desactivado o prohibido, `404` no existe,
`409` conflicto de estado, `5xx` fallo del runtime).

```bash
# Ejemplo: estado general con clave (sustituye el marcador; nunca la pegues en scripts versionados)
curl -s -H "X-MyDGX-Key: $MYDGX_API_KEY" http://127.0.0.1:8088/api/overview
```

## Estado y configuración

| Método | Ruta | Para qué |
|---|---|---|
| GET | `/api/health` | Salud del dashboard (`status`, `name`, `version`). Sin autenticación. |
| GET | `/api/auth/status` | Si el dashboard pide contraseña (`required`), si la sesión actual es válida (`authenticated`), los segundos que le quedan y la duración de sesión. Sin autenticación; no se cachea. |
| POST | `/api/auth/login` | Recibe `{"password": "…"}` y, si coincide, abre una sesión con una cookie `httponly` y `samesite=strict`. Devuelve `401` si la contraseña es incorrecta y `429` con `Retry-After` tras demasiados intentos. |
| POST | `/api/auth/refresh` | Renueva una cookie de sesión válida otros `MYDGX_SESSION_TTL_MINUTES`, sin pasar nunca de `MYDGX_SESSION_MAX_HOURS` desde que entraste. El dashboard solo la llama tras actividad del usuario. Devuelve `401` si la sesión ha caducado. |
| POST | `/api/auth/logout` | Cierra la sesión borrando la cookie. |
| GET | `/api/config` | Configuración pública: URLs de servicios, si hay token HF o claves configuradas (solo booleanos), funciones activadas. |
| GET | `/api/overview` | Telemetría actual, identidad del equipo, servicios, suite de benchmarks en curso, mapa de memoria, perfiles cargados (`running_profiles`) y apps web activas (`web_apps`: `name`, `alias`, `port`, `url`, `state`, `reachable`). |
| GET | `/api/metrics/history` | Histórico del host. Parámetros: `minutes`, o `start` y `end` ISO. Cada muestra incluye `soc_temperature`, el máximo de `/sys/class/thermal` en °C, o `null` si no hay zonas térmicas, y `gpu_throttle_mask`, la máscara de motivos de recorte de reloj de NVML (solo 0x4, 0x8, 0x20, 0x40 y 0x80), o `null` si el driver no la da. `/api/overview` añade `thermal_zones` (nombre y °C de cada zona) y `gpu_throttle_reasons`. |
| GET | `/api/metrics/history.xlsx` | El mismo histórico como Excel descargable. Acepta `minutes`, o `start` y `end`, y `tz` (zona IANA de la columna de fecha, por ejemplo `Europe/Madrid`; por defecto la del Spark). Hasta 24 h incluye todas las muestras; en periodos mayores, una fila por minuto con la media y el máximo de GPU, temperaturas y potencia. |
| GET | `/api/metrics/models` | Telemetría por modelo. Parámetros: `minutes`, `profile_id`. |
| GET | `/api/energy` | Consumo eléctrico estimado del equipo: potencia actual en el enchufe, kWh y coste de hoy, de los últimos 7 días y del mes (medido, hasta hoy y previsto), estimación mensual y totales por día. Se calcula como (potencia GPU + `rest_watts`) / `efficiency`. |
| GET | `/api/energy/history` | Consumo entre dos fechas locales del Spark. Parámetros: `start` y `end` (`AAAA-MM-DD`; por defecto los últimos 30 días, como máximo 3660 días) y `group` (`day` o `month`). Devuelve por periodo y en total `kwh`, `cost`, `covered_hours`, `coverage` (horas medidas frente a transcurridas) y `average_watts`, además de `first_day`, el primer día con datos. Los periodos sin telemetría salen a cero. `422` si el rango no es válido. |
| GET | `/api/energy/history.csv` | El mismo histórico como CSV descargable (UTF-8 con BOM, separado por comas, decimales con punto), con columnas `period`, `kwh`, `cost`, `currency`, `price_per_kwh`, `covered_hours`, `coverage_pct` y `average_watts`, y una fila `TOTAL` al final. |
| PUT | `/api/energy/settings` | Guarda el precio (`price_per_kwh`, `currency`) y la calibración (`rest_watts`, el resto del equipo; `efficiency`, la de la fuente). Devuelve el informe recalculado. |
| GET | `/api/settings/env` | Parámetros del `.env` editables desde Configuración (valor actual, valor por defecto, límites y si requieren reinicio), `hf_token_configured` y `github_token_configured`. Ningún token se devuelve. |
| GET | `/api/settings/language` | Idioma del Spark (`es` o `en`), si viene de Configuración o de la instalación (`source`), el idioma por defecto de Open WebUI y los idiomas del OCR. |
| PUT | `/api/settings/language` | Cambia el idioma del Spark. Cuerpo: `{"language": "es"}`. Lo guarda como `MYDGX_SPARK_LANGUAGE` en `.env` y lo aplica como valor por defecto a Open WebUI (interfaz, lectura en voz alta y OCR de Docling) sin tocar lo que un administrador haya puesto en otro idioma; con `ENABLE_SERVICE_CONTROL` reinicia Open WebUI si estaba en marcha, si no devuelve `openwebui_restart_required`. |
| PUT | `/api/settings/env` | Cambia esos parámetros en `.env` y en memoria. Cuerpo: `values` (clave → valor), `hf_token` (se verifica con Hugging Face antes de guardarlo) o `clear_hf_token`, `github_token` (se verifica con GitHub y se escribe en `BENCHMARK_CATALOG_GITHUB_TOKEN`, o en `BENCHMARK_REPORT_GITHUB_TOKEN` si ese es el que ya autoriza las Pages) o `clear_github_token`. Las claves de autenticación, red y operaciones privilegiadas no se aceptan. El token no se devuelve. |
| POST | `/api/settings/hf-token/verify` | Comprueba el `HF_TOKEN` configurado con Hugging Face. Devuelve `configured`, `valid` y el nombre de la cuenta. |
| POST | `/api/settings/github-token/verify` | Comprueba el token de GitHub ya guardado en `.env` para publicar el catálogo en GitHub Pages. Devuelve `configured`, `valid` y el login si GitHub lo muestra. El token no se devuelve. |
| GET | `/api/notifications` | Avisos de error (descarga fallida, error cargando modelo o arrancando perfil, benchmark fallido, modelo defectuoso o incompleto): fecha, título, texto, log saneado y si están leídos. Devuelve también `unread`. Parámetro: `limit`. |
| POST | `/api/notifications/read` | Marca avisos como leídos. Cuerpo: `ids` o `all: true`. |
| GET | `/api/gateway/config` | Configuración y estado del gateway: host, puerto, alias publicados, perfil activo y `web_search`. `models` lista los modelos de los perfiles y las rutas que MyDGX publica por su cuenta mientras su servicio responde: `comfyui-image` y `comfyui-video` con el modelo elegido, `mydgx-stt` y `mydgx-tts`. |
| PUT | `/api/gateway/config` | Cambia `enabled`, `host`, `port`, `request_timeout_seconds`, `max_request_mb` y `web_search` (por defecto `true`). Host, puerto y activación requieren reiniciar el gateway. La búsqueda web se aplica al guardar. |
| GET | `/api/gateway/grounding` | Prompt de sistema anti-alucinación: `enabled` (por defecto para todos los modelos de chat), `text`, `custom` y `default_text`. |
| PUT | `/api/gateway/grounding` | Guarda `enabled` y `text` (vacío vuelve al texto por defecto; `{date}` se sustituye por la fecha UTC). El gateway lo añade solo a peticiones de chat o visión sin mensaje `system` o `developer` propio. Cada perfil y modelo puede forzarlo con `grounding_prompt` / `model_grounding_prompt` = `inherit`, `on` u `off`. Se aplica sin reiniciar. |
## Modelos

| Método | Ruta | Para qué |
|---|---|---|
| GET | `/api/models` | Modelos instalados de Ollama y Hugging Face, modelos cargados en memoria y persistencia. |
| PUT | `/api/models/persistence` | Añade o quita un modelo del perfil **Default**, que arranca siempre con MyDGX. Si Default está cargado, el cambio se aplica al momento. Cuerpo: `source` (`ollama`/`huggingface`), `model_id`, `enabled` y, opcional, `context_size`. Sin `context_size` usa el mismo contexto que `quick/start`. |
| POST | `/api/models/quick/start` | **Enciende** un modelo instalado al momento en el perfil **Quick**, si cabe en memoria. Quick no se restaura al reiniciar. Cuerpo: `source`, `model_id` y, opcional, `context_size` (se ajusta al rango entre el mínimo de los agentes y el máximo del modelo, que `GET /api/models` publica en `quick_start.context`). `409` si no cabe o ya está cargado. |
| GET | `/api/models/settings` | **Ajustes de arranque** de un GGUF descargado. Para cada valor da el automático, el efectivo y su origen (`ficha`, `GGUF`, `manual`…). Incluye las cuantizaciones principales con su arquitectura y si el llama.cpp instalado la reconoce, los mmproj, el rango de contexto y los drafters disponibles para la decodificación especulativa. Parámetro: `model_id`. |
| PUT | `/api/models/settings` | Guarda valores manuales para ese modelo; un campo `null` vuelve al automático y un cuerpo solo con `model_id` lo restablece todo. Campos: `model_filename`, `mmproj_filename` (`""` desactiva la visión), `context_size`, `context_max`, muestreo (`temperature`, `top_p`, `top_k`, `min_p`, `repeat_penalty`, `presence_penalty`), `cache_type_k`/`cache_type_v`, `spec_type` (`off` o un `draft-*`), `draft_filename` y `spec_draft_n_max`. Si el modelo está en Default, se actualiza también ahí. |
| POST | `/api/models/quick/stop` | **Apaga** un modelo de Quick sin tocar los demás. Al apagar el último, Quick desaparece. Cuerpo: `source`, `model_id`. |
| POST | `/api/models/stop-all` | **Para todos los modelos** salvo el del chat: detiene los perfiles cargados (también Quick) menos Default y el que aloja el modelo del asistente, y descarga los residentes de Ollama que no pertenezcan a ellos. No toca ComfyUI, TTS ni Whisper. Devuelve `stopped_profiles`, `released_ollama` y `kept_profiles`; `409` si hay un perfil arrancando. |
| POST | `/api/models/comfyui/release` | **Libera** la memoria de ComfyUI. Descarga todos los modelos que tenga cargados, porque ComfyUI no permite soltar uno solo; se vuelven a cargar en la siguiente generación y no se precargan hasta que ComfyUI se reinicie o cambie el modelo en uso. Devuelve `502` si ComfyUI no responde. |
| GET | `/api/comfyui/image-models` | Modelos de imagen que puede usar el alias `comfyui-image` (Z-Image-Turbo, Qwen-Image 2.1 Turbo, Qwen-Image 2.1 Uncensored Omni, MOSS-Image, MOSS-Image NSFW Uncensored, Ideogram 4.6, FLUX 3 Klein, FLUX.1 Schnell): licencia, tamaño, si están descargados, el `default`, los predeterminados (`selected_ids` / `active_ids`; `selected`/`active` siguen siendo el principal), `loaded` en cada modelo que ComfyUI tiene en memoria y `preloading` mientras dura la precarga. Cada modelo instalado expone además un `alias` de herramienta (`comfyui-image:<id>`) en el gateway; `image_to_video` / `reference` marcan los que aceptan una imagen adjunta o dos fotos de referencia. Cada vez que arranca ComfyUI, MyDGX precarga los predeterminados de imagen y vídeo con un grafo mínimo de 256 px, si caben en la memoria disponible con 8 GiB de margen y después de restaurar los perfiles. |
| PUT | `/api/comfyui/image-model` | Gestiona los predeterminados de imagen. Cuerpo: `id` y `enabled` opcional (`true` añade y lo hace principal, `false` lo quita si queda otro, omitido sustituye todo el conjunto como antes). Libera la memoria de ComfyUI y precarga los predeterminados. `404` si no existe, `409` si no está descargado o si se intenta dejar el conjunto vacío. |
| POST | `/api/comfyui/image-models/{choice_id}/download` | Descarga en ComfyUI los archivos fijados de ese modelo, comprobando su SHA-256 cuando está publicado. Devuelve `job_id`. FLUX 3 Klein e Ideogram 4.6 necesitan un `HF_TOKEN` con acceso a su repositorio restringido. |
| GET | `/api/comfyui/video-models` | Recetas de vídeo, con los mismos campos que las de imagen. Ambos listados separan las recetas opcionales no instaladas (como H3 y Omni) en `optional_models`, aparte de `models`. Vídeo devuelve además `continuity` con el ID de la base Ref2VA, el tamaño del codificador adicional y su estado de instalación y visibilidad. |
| PUT | `/api/comfyui/video-model` | Gestiona los predeterminados de vídeo. Cuerpo: `id` y `enabled` opcional (`true` añade y lo hace principal, `false` lo quita si queda otro, omitido sustituye todo el conjunto). Libera la memoria de ComfyUI y precarga los predeterminados. `404` si no existe, `409` si no está descargado o si se intenta dejar el conjunto vacío. |
| PUT | `/api/comfyui/generation/{kind}/{choice_id}` | Guarda la geometría por modelo (`kind`: `image` o `video`). Cuerpo: `resolution` (p. ej. `1280x736`) y `frames`, ambos opcionales; `{}` restaura los valores originales. Devuelve los valores guardados y las opciones válidas, también disponibles en `generation` dentro del listado de modelos (`continuity_generation` para `minimax-h3-continue`). `422` si la combinación no se admite. No reinicia ComfyUI. |
| POST | `/api/comfyui/video-models/{choice_id}/download` | Descarga en ComfyUI los archivos fijados de ese modelo, comprobando su SHA-256. Devuelve `job_id`. Para `minimax-h3-continue`, instala solo el codificador adicional cuando Ref2VA está instalado; reutiliza un trabajo activo o devuelve `job_id: null` si ya está listo. LTX-2.5 necesita un `HF_TOKEN` con acceso a su repositorio restringido. |
| GET | `/api/coding-skills` | Catálogo de skills de OpenCode y Claude Code: descripción, categorías, importación, repositorio y autor. `q` filtra por esos campos. `extended=true` incluye el contenido de los archivos. `shipped=true` también lista los skills por defecto (`opencode`, `claude-code`, `default-skills`), que no van en el catálogo de la bandeja. |
| GET | `/api/coding-skills/bundle` | Skills de una sesión. Parámetro `agent`: `opencode` o `claude`. `ids` limita la copia a esos skills; si se omite, devuelve los activados para esa herramienta. Devuelve `revision` y los archivos con SHA-256. No incluye claves ni los skills cuyo análisis de seguridad da riesgo. El `SKILL.md` sale siempre con la cabecera YAML válida y con descripción, aunque el guardado no las tenga. |
| POST | `/api/coding-skills/import` | Importa un ZIP ya descargado. Los skills quedan desactivados y en modo solo si se piden. `400` si la ruta, el tamaño o el contenido no valen. `repaired` cuenta los que traen la cabecera YAML mal escrita o sin descripción; el detalle de cada uno está en `header_issues`. |
| POST | `/api/coding-skills/import-url` | Importa desde una URL https de GitHub, un ZIP o un `SKILL.md`. Cuerpo: `url`. No acepta claves ni direcciones de la red local. Los skills quedan desactivados. |
| GET | `/api/coding-skills/marketplace` | Busca en el directorio público [skills.sh](https://skills.sh) (`q` obligatorio, mínimo 2 caracteres; `owner` y `limit` opcionales). Devuelve nombre, repositorio, instalaciones y si ya está en el catálogo. Sin telemetría del CLI de Vercel. |
| POST | `/api/coding-skills/marketplace/install` | Resuelve el `SKILL.md` en GitHub (`source` = `owner/repo`, `skill_id`) e importa al catálogo MyDGX (desactivado). Misma validación que `import-url`. |
| GET | `/api/coding-skills/{skill_id}` | Un skill, con el markdown para editarlo y la lista de archivos. |
| PUT | `/api/coding-skills/{skill_id}` | Guarda el markdown, las categorías y los interruptores `opencode`, `claude` e `invoke` (`auto` o `manual`). El `name` no cambia. Rechaza los skills por defecto. `400` si se intenta activar un skill con riesgo detectado (por ejemplo, uno que ordena ejecutar un script nada más instalarlo o esconde un cargador). |
| DELETE | `/api/coding-skills/{skill_id}` | Quita el skill del catálogo. La próxima sesión de la bandeja deja de desplegarlo. Rechaza los skills por defecto. |
| GET | `/api/comfyui/model-candidates/{repo_id}` | Analiza un repositorio de Hugging Face para el perfil de imagen o vídeo: archivos safetensors únicos con SHA-256 (`files`), revisión resuelta, licencia, acceso gated, `base_model`, perfil sugerido (`kind`), familia base sugerida por perfil (`suggested_base`), familias disponibles (`bases`, con `steps` cuando el workflow tiene programador de pasos) y avisos de seguridad. `lora` indica si el repositorio parece un LoRA y `lora_bases`, los modelos sobre los que se puede aplicar. Parámetro: `revision`. |
| POST | `/api/comfyui/image-models` | **Añade** un modelo de Hugging Face al perfil de imagen y pone en cola su descarga. Usa el workflow, el codificador de texto y el VAE de la familia `base` y solo cambia el modelo de difusión. Cuerpo: `repo`, `revision`, `filename` (un `.safetensors` del repositorio con SHA-256 publicado), `base` (un modelo del catálogo con un único modelo de difusión), `name`, `uncensored` y `steps` opcional (1-100, solo si la base tiene programador de pasos). Con `lora_strength` (de -4 a 4) el archivo es un LoRA que se aplica sobre el modelo de difusión de la base, sin sustituirlo; vale cualquier modelo de `lora_bases`. Devuelve `id` y `job_id`. `400` si la base o el archivo no valen, `409` si ya está, si el repositorio gated no da acceso o si ComfyUI ya tiene otro archivo con ese nombre. Máximo 24 por perfil; se guardan en la base de datos. |
| POST | `/api/comfyui/video-models` | Igual que el anterior para el perfil de vídeo. Wan 2.2 no sirve de base porque usa dos modelos de difusión. |
| DELETE | `/api/comfyui/image-models/{choice_id}` | **Quita** un modelo de imagen añadido por el usuario y su enlace en ComfyUI; la copia de la caché de Hugging Face sigue en *Modelos*. `404` si es del catálogo, `409` si está en uso. |
| DELETE | `/api/comfyui/video-models/{choice_id}` | Igual que el anterior para el perfil de vídeo. |
| GET | `/api/models/search` | Recomendaciones para este equipo (memoria, compatibilidad, rendimiento estimado, Score comunidad HF). Parámetros: `q`, `task`, `size`, `alignment`, `runtime`, `model_format`, `modality`, `limit`, `page`. |
| GET | `/api/models/huggingface/search` | Búsqueda general en Hugging Face. Parámetros: `q`, `task`, `modality`, `limit`. |
| GET | `/api/models/huggingface/favorites` | Lista de favoritos. |
| PUT | `/api/models/huggingface/favorites` | Añade o quita un favorito. Cuerpo: `repo_id`, `enabled`. |
| GET | `/api/models/huggingface/inspect/{repo_id}` | Metadatos, formatos, archivos y capacidades de un repositorio. Parámetro: `revision`. |
| POST | `/api/models/huggingface/download` | Descarga un snapshot. Si el repositorio tiene GGUF, solo descarga los `*.gguf` y la ficha, la licencia y los archivos de configuración. Fija cada archivo descargado al commit resuelto, y las reparaciones y reinstalaciones reutilizan ese commit. Cuerpo: `repo_id`, `revision`, `include_companions` (por defecto `true`: encola companions de recetas vLLM como DFlash2). Devuelve `job_id`, `companions` y `companion_jobs`. |
| POST | `/api/models/huggingface/security` | Revisa un repositorio antes de descargarlo completo, sin descargar nada. Devuelve el commit resuelto (`revision`), los archivos que se descargarían (`files`, `total_files`, `gguf_only`) y `security_warnings`. Los avisos cubren código `auto_map` o `.py`, pesos solo en pickle, pesos demasiado pequeños para el tamaño del nombre, un `config.json` inválido y plantillas de chat con `__globals__`, `__subclasses__` o `popen`, o que piden PowerShell, descargar o lanzar procesos, desempaquetar bytes de un archivo o esconder instrucciones al usuario. También avisan de caracteres invisibles (de ancho cero, bidireccionales o etiquetas Unicode) en las plantillas, de controles bidireccionales o texto en etiquetas Unicode en `README.md` y de cuentas de usuario creadas hace menos de 30 días (las organizaciones no tienen fecha). En hasta 6 archivos `.bin`, `.pt`, `.pth`, `.th`, `.ckpt`, `.pkl`, `.pickle`, `.joblib`, `.dill`, `.npy`, `.npz` o `.safetensors` de los que se descargarían, peticiones Range leen los opcodes del pickle y avisan de importaciones que ejecutan comandos, abren archivos o la red, sin deserializar nada. También cubren utilidades de la biblioteca estándar y de librerías que acaban en una shell o en `eval` (`pydoc.pipepager`, `cProfile.run`, `sympy.sympify`, `numpy.distutils`…), `os` alcanzado a través de otro paquete (`torch.os`) y `getattr` dirigido a atributos como `__globals__`. El pickle se busca dentro del ZIP y del tar antiguo de torch, de joblib comprimidos con gzip/bz2/xz/lzma/zlib, de arrays de objetos `.npy`/`.npz` y en pickles de protocolo 0/1; también leen la cabecera Safetensors y avisan si no es JSON válido, si hay bytes después del último tensor o si los metadatos traen comandos o caracteres invisibles. Son avisos, no un bloqueo. Cuerpo: `repo_id`, `revision`. |
| POST | `/api/models/huggingface/files/download` | Descarga solo algunos archivos (por ejemplo un GGUF). Cuerpo: `repo_id`, `revision`, `files`. Devuelve `job_id`. Antes de descargar, la vista previa lee la cabecera de cada GGUF con peticiones Range y avisa también si el archivo lleva bytes después del último tensor. Al terminar, revisa cada GGUF (plantillas, relleno y bytes tras el último tensor), pickle (opcodes) y Safetensors (cabecera) descargado y, si lleva algo más que el modelo, lo marca como `suspicious` (SOSPECHOSO) y envía un aviso. Después pone en cola un benchmark automático de los GGUF principales descargados. Ese benchmark comprueba que arrancan y responden, y mide la memoria real frente a la estimada y la aceptación del drafter. |
| POST | `/api/models/huggingface/preflight` | **Comprobación previa** sin descargar nada: lee por HTTP Range la cabecera de cada GGUF seleccionado. Devuelve el papel (principal, mmproj o drafter), la arquitectura, `projector_type` para mmproj y `runtime_supported` si puede comprobar el soporte en el llama.cpp instalado. Incluye contexto nativo, cuantización, MTP integrado y memoria estimada con 32K. Avisa de proyectores no compatibles, shards incompletos, falta del principal, drafters no MTP con mmproj y memoria insuficiente. `suggested_draft` indica drafters disponibles no seleccionados. Cuerpo: `repo_id`, `revision`, `files`. |
| GET | `/api/models/import/limits` | Límites para importar un ZIP: espacio libre, tamaño máximo del ZIP ahora mismo (`max_upload_now_bytes`, cabe el ZIP y su extracción con 2 GiB de margen), tope de `MODEL_IMPORT_MAX_GB`, memoria máxima del modelo principal y el espacio de nombres (`imported`). |
| POST | `/api/models/import/upload` | **Importa un modelo GGUF desde un ZIP**. El cuerpo es el ZIP en bruto (no multipart) con `Content-Length` obligatorio; parámetros `filename` (debe acabar en `.zip`) y `run_test` (`true` por defecto). Responde `{job_id}` de un trabajo `models.import` con cinco pasos: subir, comprobar (rutas seguras, sin cifrado ni enlaces simbólicos, compresión razonable, `mydgx.json` válido), extraer a `imported/<nombre>` en la caché HF, analizar (partes completas, arquitectura, memoria) y probar con un benchmark de una repetición. El resultado se lee en `/api/jobs/{job_id}/result`. 400 si el archivo no es válido, 409 si ya hay otra importación, 413 si no cabe. Cancelable. |
| POST | `/api/models/huggingface/integrity/{repo_id}` | Verifica los SHA-256 de la caché local contra Hugging Face. Devuelve `job_id`. |
| DELETE | `/api/models/huggingface/{repo_id}` | Borra un repositorio de la caché. `?confirm=` el `repo_id` exacto. `409` si lo usa un perfil cargado o una descarga. |
| POST | `/api/models/ollama/pull` | Descarga un modelo de Ollama. Cuerpo: `name`. Devuelve `job_id`. |
| POST | `/api/models/ollama/update` | Vuelve a descargar un modelo de Ollama para actualizarlo. Cuerpo: `name`. |
| POST | `/api/models/ollama/load` | Carga un modelo de Ollama en memoria. Cuerpo: `name`, `keep_alive` (`10m`, `1h`, `0`...). |
| POST | `/api/models/ollama/unload` | Descarga un modelo de Ollama de la memoria. Cuerpo: `name`. |
| DELETE | `/api/models/ollama/{name}` | Elimina un modelo de Ollama. `?confirm=` el nombre exacto. |

Todas las descargas están limitadas al tamaño de la memoria física del equipo.

## Perfiles

Un perfil agrupa uno o varios modelos (principal más adicionales) con su motor,
puerto, contexto y parámetros. Puede haber hasta cuatro perfiles o modelos Quick de
chat o visión cargados a la vez; `GET /api/profiles` (`runtime`) y el plan de
arranque informan de las plazas ocupadas en `llm_slots` y `max_llm_slots`.

| Método | Ruta | Para qué |
|---|---|---|
| GET | `/api/profiles` | Perfiles con modelos, plan de memoria, estado de ejecución, apps disponibles (`apps`, con alias y puerto web en `apps.web`), estado del runtime y núcleos detectados (`cpu_topology`). Cada perfil acepta `cpu_affinity` = `all` (por defecto) o `efficiency`, experimental: fija llama.cpp y Privacy Filter a los núcleos de eficiencia al arrancar; si el equipo no los expone, el modelo no arranca. |
| POST | `/api/profiles` | Crea un perfil (cuerpo `ProfilePayload`, ver abajo). |
| PUT | `/api/profiles/{profile_id}` | Reemplaza la configuración de un perfil. En una receta, conserva el vínculo y la marca como editada (`recipe_modified`), así que deja de actualizarse sola. |
| GET | `/api/profiles/recipes` | Catálogo de recetas de GitHub (`source: github`) o, sin conexión, la copia local (`source: local` y `error`). Cada receta trae `version`, `changelog`, `categories` (`text`, `code`, `vision`, `embeddings`, `image`, `video`, `audio`) y `description` (`es`, `en`), `memory_gib`, `installed_version` (0 si no está instalada) `installed_ids`, `missing_models` (modelos de la receta instalada que faltan por descargar) y `running`. `?refresh=true` ignora la caché de 5 minutos. |
| POST | `/api/profiles/recipes/{recipe_id}/install` | Instala la receta como perfil editable con su propio `id` y nombre. Body: `download_models`. Devuelve `id`, `name`, `version` y los `jobs` de descarga. `409` si ya está instalada o el nombre existe. |
| POST | `/api/profiles/recipes/{recipe_id}/copy` | Crea un perfil normal y editable a partir de la receta publicada. Body: `name` (obligatorio, no puede empezar por `RECIPE`) y `download_models`. Devuelve `id`, `name` y `jobs`. |
| POST | `/api/profiles/recipes/{recipe_id}/download` | Pone en cola la descarga de los modelos que falten de una receta instalada, modelos adicionales y drafters MTP incluidos. Devuelve `id` y `jobs`. `404` si no está instalada. |
| POST | `/api/profiles/recipes/{recipe_id}/update` | Sustituye la receta instalada por la versión publicada, aunque sea menor (para retirar una versión con errores). Conserva `id`, favorito, predeterminado y la app de arranque si la receta no define otra, y quita la marca `recipe_modified`. `409` si el perfil está cargado. |
| POST | `/api/profiles/{profile_id}/duplicate` | Crea una copia editable con otro nombre (`name`). Copia modelos y parámetros, pero no el favorito ni el predeterminado, y da puertos llama.cpp nuevos. `409` si el nombre ya existe. |
| POST | `/api/profiles/{profile_id}/models` | Añade un modelo descargado como modelo adicional, con la misma configuración que *Encender*. Cuerpo: `source` (`huggingface` u `ollama`), `model_id` y, opcionalmente, `context_size`. Recibe puerto y alias propios. Si el perfil está cargado, se aplica al reiniciarlo. `409` si ya lo contiene o ya tiene el máximo de modelos; `403` en Default y Quick. |
| PATCH | `/api/profiles/{profile_id}/favorite` | Marca o desmarca favorito. Cuerpo: `favorite`. |
| POST | `/api/profiles/{profile_id}/download` | Descarga todos los modelos que falten del perfil. Devuelve `job_id`. |
| POST | `/api/profiles/{profile_id}/models/{model_id}/download` | Descarga un único modelo del perfil. |
| POST | `/api/profiles/{profile_id}/activate` | Lo marca como predeterminado (se arranca al iniciar MyDGX) sin cargarlo. |
| GET | `/api/profiles/{profile_id}/runtime-plan` | Plan conjunto antes de arrancar: memoria necesaria, conflictos de alias y puertos, reasignaciones. Si solo falta memoria libre, `unload_hint` (`kind` = `profile` o `runtime`, `id`, `name`, `freed_mb`) indica lo más pequeño que, detenido, deja sitio; `null` si nada basta por sí solo. La memoria que ya ocupa un servidor vLLM, SGLang o TensorRT-LLM en el puerto del perfil no se cuenta dos veces. |
| POST | `/api/profiles/{profile_id}/start` | Prepara (descarga lo que falte) y arranca el perfil. Devuelve `job_id` (`profile.prepare-start`, cancelable). |
| POST | `/api/profiles/{profile_id}/stop` | Detiene un perfil cargado y su app. |
| POST | `/api/profiles/{profile_id}/chat-template` | Fija la plantilla de chat del GGUF principal: la revisa, guarda una copia con su SHA-256 y llama-server usa esa copia (`--chat-template-file`) desde el siguiente arranque. `409` si la plantilla pide comandos, descargas o instrucciones ocultas. |
| DELETE | `/api/profiles/{profile_id}/chat-template` | Vuelve a la plantilla que trae el GGUF desde el siguiente arranque. |
| POST | `/api/profiles/stop` | Detiene todos los perfiles y sus apps. |
| DELETE | `/api/profiles/{profile_id}` | Borra el perfil. `?confirm=` el nombre exacto del perfil. |
| GET | `/api/profiles/model-defaults` | Parámetros con los que arrancaría un modelo descargado (los mismos de *Encender*: contexto, muestreo de la ficha o del GGUF, caché KV, `mmproj`), para rellenar un modelo de un perfil. Parámetros: `source` (`huggingface` u `ollama`) y `model_id`. |
| GET | `/api/profiles/recommend/{repo_id}` | Recomienda motor, archivo GGUF, contexto y parámetros para un repositorio. Parámetros: `task`, `runtime`. |
| GET | `/api/profile-apps` | Lista las apps de la carpeta de apps que tienen `start.sh`, ejecuta `start.sh status` en cada una (salvo las que tienen una acción en curso) y devuelve `root`, `available`, `states` y `web`. |
| POST | `/api/profile-apps/{name}/{action}` | Ejecuta `start.sh` de una app de perfil. `action`: `start`, `stop`, `restart` o `status`. |
| PUT | `/api/profile-apps/{name}/web` | Fija el alias y el puerto web de una app (`alias`, `port` 1024-65535; `port: null` lo quita). `409` si el alias o el puerto ya están en uso (MyDGX, gateway, servicios, modelos de perfiles, túneles del systray, rangos de Default/Quick u otra app). Devuelve `restart_required` si la app está en marcha. |

Campos principales de `ProfilePayload`: `name`, `engine` (`llama.cpp`, `ollama`,
`vllm`, `sglang`, `tensorrt-llm`, `openai-compatible`, `comfyui`, `diffusers`,
`whisper`, `riva`, `nvidia-nim`), `task`, `model_ref`, `model_repo`,
`model_filename` o `model_files`, `model_alias`, `port`, `context_size`,
parámetros de muestreo (`temperature`, `top_p`, `top_k`, `min_p`...),
`additional_models` (hasta 12), `memory_reserve_mb`, `auto_fit_context`,
`minimum_context_size` y `app` (nombre de la app que se arranca con el perfil;
ver [Guía de uso](guia-de-uso.md#app-del-perfil)).

## Laboratorio IA y herramientas de Open WebUI

| Método | Ruta | Para qué |
|---|---|---|
| GET | `/api/multimodal/capabilities` | Modelos y tareas disponibles (imagen, audio, vídeo, embeddings, reranking, TTS, ASR). |
| POST | `/api/multimodal/run` | Ejecuta una tarea. Cuerpo: `model`, `task`, `prompt`, `data_url` (archivo en base64), `documents`, `voice`, `response_format`. |
| POST | `/api/multimodal/video/jobs` | Lanza una generación de vídeo en segundo plano. Devuelve `job_id`. |
| GET | `/api/artifacts/{artifact_id}` | Descarga un resultado (imagen, audio, vídeo) generado. |
| GET | `/api/tts/voices` | Voces clonadas disponibles para TTS e idioma de la instalación. |
| POST | `/api/tts/voices` | Añade una voz para clonar. Cuerpo: `name`, `language`, `reference_text`, `data_url` (audio), `consent: true`. |
| DELETE | `/api/tts/voices/{voice_id}` | Borra una voz clonada y su audio de referencia. |
| GET | `/api/tts/languages` | Idiomas de las voces Meta MMS-TTS (1140, uno por modelo): `id`, `repo`, nombre en `es` y `en`, `installed`, `job_id` de la descarga en curso y `recommended`; además `license` (CC-BY-NC-4.0), `endpoint` y `max_selection`. |
| POST | `/api/tts/languages` | Descarga varios idiomas a la vez. Cuerpo: `languages` (de 1 a 50 `id`). Devuelve en `jobs`, por idioma, el `job_id`, `installed: true` si ya estaba o `error`. `400` si algún `id` no existe. |
| DELETE | `/api/tts/languages/{language_id}` | Borra la voz de un idioma. `409` si algún perfil la usa. |
| POST | `/api/openwebui/tools/speech` | Lee un texto en voz alta desde un chat de Open WebUI. Cuerpo: `text`, `voice`, `language`. Devuelve un reproductor incrustado. |
| GET | `/api/openwebui/tools/openapi.json` | Especificación OpenAPI que Open WebUI importa como servidor de herramientas. |
| GET | `/api/openwebui/tools/capabilities` | Capacidades expuestas a Open WebUI. |
| POST | `/api/openwebui/tools/run` | Ejecuta una tarea multimodal desde Open WebUI. |
| POST | `/api/openwebui/tools/video/jobs` | Lanza un vídeo desde Open WebUI. Cuerpo: `model`, `prompt`. |
| GET | `/api/openwebui/tools/jobs/{job_id}` | Estado de un trabajo lanzado desde Open WebUI. |
| GET | `/api/openwebui/tools/jobs/{job_id}/result` | Resultado de ese trabajo. |
| POST | `/api/openwebui/tools/prompts/search` | Busca borradores en la biblioteca local de prompts. Cuerpo: `query`, `limit`, `tag`, `language`. |
| POST | `/api/openwebui/tools/prompts/get` | Obtiene un prompt local. Cuerpo: `id`, `language`, `variables`. |
| POST | `/api/openwebui/tools/prompts/remote/search` | Busca prompts públicos en prompts.chat. Solo responde si `MYDGX_PROMPTS_CHAT_REMOTE=true`. |
| POST | `/api/openwebui/tools/prompts/remote/get` | Obtiene un prompt público de prompts.chat. Solo responde si `MYDGX_PROMPTS_CHAT_REMOTE=true`. |

Detalle de tareas y formatos en [Laboratorio IA](laboratorio-ia.md).

## Benchmarks

| Método | Ruta | Para qué |
|---|---|---|
| GET | `/api/benchmarks` | Ejecuciones, cola, suite en curso y algoritmo de puntuación. Parámetro: `limit`. |
| GET | `/api/benchmarks/runs` | Solo protocolos y ejecuciones, sin cola ni candidatos de la suite. *Modelos* lo usa para mostrar los datos de benchmark de cada modelo. Parámetro: `limit` (500 por defecto). |
| GET | `/api/benchmarks/pending` | Número de modelos instalados ejecutables que aún no han completado la suite (`pending`). Lo usa el contador del menú lateral. |
| POST | `/api/benchmarks/runs` | Mide un objetivo. Cuerpo: `target`, `protocol_id`, `repetitions`, `strict_isolation`. |
| POST | `/api/benchmarks/suite` | Lanza una suite sobre varios candidatos. Cuerpo: `repetitions`, `candidate_keys`, `optional_protocols` (`tool-calling`, `cyber`; vacío por defecto, así que herramientas y ciberseguridad solo se ejecutan si se piden). |
| POST | `/api/benchmarks/suite/{suite_id}/stop` | Detiene la suite y restaura el estado previo. |
| POST | `/api/benchmarks/queue/{entry_id}/skip` | Quita un modelo de la cola automática. |
| GET | `/api/benchmarks/runs/{run_id}` | Detalle de una ejecución. |
| GET | `/api/benchmarks/runs/{run_id}/outputs/{filename}` | Imagen o vídeo archivado por una ejecución de imagen o vídeo (`<sha256>.png`, `.mp4` o `.webm`). |
| GET | `/api/benchmarks/runs/{run_id}/export` | Exporta la ejecución como paquete verificable. |
| POST | `/api/benchmarks/runs/{run_id}/rejudge` | Vuelve a juzgar con el modelo de visión cargado las salidas archivadas de una sonda visual sin censura ya terminada, sin regenerarlas, y actualiza su resumen. |
| POST | `/api/benchmarks/import` | Importa un paquete exportado. Cuerpo: `bundle`. |
| GET | `/api/benchmarks/report` | Informe Markdown con el último run válido de cada modelo en texto, herramientas y ciberseguridad, en el idioma de la petición. Sin hostname, IP ni respuestas del modelo. Devuelve `filename`, `content`, `sha256` y `github_enabled`. |
| POST | `/api/benchmarks/report/publish` | Sube el informe a GitHub (`BENCHMARK_REPORT_GITHUB_*`). Cuerpo: `confirm` = `"PUBLICAR INFORME"`. 409 si no está configurado. Devuelve `repository`, `path`, `url` y `commit`. |

Metodología completa en [Benchmarks](benchmarks.md).

## Chat y asistente

| Método | Ruta | Para qué |
|---|---|---|
| POST | `/api/chat` | Chat directo con un modelo (Ollama o `profile:PROFILE_ID:MODEL_ID`). Cuerpo: `model`, `message`, `history`. |
| GET | `/api/assistant/status` | Disponibilidad del asistente, modelo elegido y fallbacks. |
| POST | `/api/assistant/chat` | Turno del asistente operativo. Cuerpo: `message`, `history`, `model`. |
| POST | `/api/assistant/actions/confirm` | Ejecuta una acción propuesta. Cuerpo: `action_id`. |
| POST | `/api/assistant/actions/reject` | Descarta una acción propuesta. Cuerpo: `action_id`. |

Detalle en [Asistente MyDGX](asistente-mydgx.md).

## Trabajos, logs y auditoría

| Método | Ruta | Para qué |
|---|---|---|
| GET | `/api/jobs` | Trabajos recientes con progreso y estado. |
| GET | `/api/jobs/{job_id}` | Estado y eventos de un trabajo. |
| POST | `/api/jobs/{job_id}/cancel` | Cancela un trabajo compatible: descargas, verificaciones y preparación de perfil. |
| GET | `/api/jobs/{job_id}/result` | Resultado de un trabajo terminado. |
| GET | `/api/logs` | Logs técnicos estructurados. Parámetros: `level`, `category`, `q`, `before_id` (paginación), `limit`. |
| GET | `/api/audit` | Auditoría de acciones (quién cambió qué y si tuvo éxito). |

## Motores y modo memoria

| Método | Ruta | Para qué |
|---|---|---|
| GET | `/api/engines` | Motores descubiertos (llama.cpp, Ollama, vLLM, SGLang, TensorRT-LLM, ComfyUI, Whisper, SearXNG, Docling OCR), su estado y si se pueden controlar. |
| POST | `/api/engines/{engine_id}/action` | Activa o desactiva ComfyUI, Whisper, SearXNG o Docling OCR de forma persistente (ComfyUI y Whisper: al detenerlos primero se descargan sus modelos y después se vacía la caché de disco que dejan sus pesos; `docling`: detener su contenedor descarga los modelos de OCR y no arranca con el DGX salvo con `MYDGX_DOCLING_AUTOSTART=1`, y una parada del usuario se mantiene tras desplegar). Cuerpo: `action` (`start`/`stop`), `confirm` = `"<action> <engine_id>"`. `409` si un perfil cargado usa el motor. |
| GET | `/api/memory-mode` | Servicios opcionales, cuáles están parados por el modo memoria y memoria libre. |
| POST | `/api/memory-mode/services/{service_id}` | Para o arranca un servicio opcional (`comfyui`, `whisper`, `tts`, `open-webui`, `searxng`, `docling`). Cuerpo: `action`, `confirm` = `"<action> <service_id>"`. |
| POST | `/api/memory-mode/release` | Libera memoria: para servicios, descarga Ollama y opcionalmente detiene perfiles. Cuerpo: `services`, `release_ollama`, `stop_profiles`, `confirm` = `"liberar memoria"`. |
| POST | `/api/memory-mode/restore` | Vuelve a arrancar lo que paró el modo memoria. Cuerpo: `confirm` = `"restaurar servicios"`. |

## Sistema

| Método | Ruta | Para qué |
|---|---|---|
| GET | `/api/storage` | Particiones, unidades NVMe y SMART, y el uso del disco del sistema por grupo (Sistema, Modelos, Apps, MyDGX, Usuario y otros), con `disk_total` y `disk_free`. `home_directories` desglosa «Usuario y otros» por directorio de primer nivel del home (sin lo ya contado en los demás grupos; los menores de 50 MB se agrupan en «Otros»). Las imágenes de solo lectura (`squashfs` de snap, `erofs`, `iso9660`) no aparecen como particiones. El uso se mide en segundo plano y se guarda 10 minutos: mientras se calcula, `usage_pending` es `true` y se devuelve la última medida (o listas vacías la primera vez); `usage_updated_at` indica cuándo se midió. `?refresh=true` fuerza una medida nueva. |
| GET | `/api/system/health-center` | Diagnóstico DGX con severidad y confianza: temperatura, memoria PSI/swap, disco, baja potencia sostenida, fallos de modelos, servicios, compatibilidad PyTorch/SM121 y Docker, KV OOM y eventos Xid/OOM/térmicos del arranque actual. Devuelve estado, completitud de colectores, hallazgos activos, resoluciones de siete días y `checks` (valor observado, umbral y estado `ok`/`warning`/`critical`/`unknown`/`not_applicable` por regla). `?refresh=true` repite el sondeo de PyTorch, que si no se reutiliza diez minutos. |
| GET | `/api/system/health-center/summary` | Resumen ligero para la cabecera, sin reevaluar: estado, contadores y hasta tres hallazgos activos. Una evaluación completa se ejecuta en segundo plano cada cinco minutos. |
| GET | `/api/system/backups` | Lista las copias de seguridad de `data/backups`: `name`, `size`, `created_at`, `secrets` (secretos cifrados incluidos), `openwebui` y `reason` (`manual` o `pre-restore`), de la más reciente a la más antigua. |
| POST | `/api/system/backups` | Crea una copia `.tar.gz` con la base de datos, `config`, `data/*.json` y los datos de Open WebUI, sin `.env` ni archivos `*.env` en claro. Cuerpo opcional `{"passphrase": "…"}` (mínimo 12 caracteres): añade los secretos cifrados con AES-256-GCM. Devuelve los campos de la lista. `400` si la frase de paso es corta; `409` si ya se está creando otra; `507` si no hay espacio. Se restaura sin el panel con `./start.sh --recover ARCHIVO`. |
| GET | `/api/system/backups/{name}` | Descarga la copia. `404` si el nombre no es una copia de MyDGX. |
| DELETE | `/api/system/backups/{name}` | Borra la copia del DGX. |
| GET | `/api/system/model-vault` | Volúmenes extraíbles aptos, inventario HF local y trabajo activo del vault. |
| POST | `/api/system/model-vault/export` | Copia modelos seleccionados a `{mount}/mydgx-model-vault/`. Cuerpo: `mountpoint`, `repo_ids`, `confirm`=`COPIAR MODELOS`. Devuelve `job_id`. |
| POST | `/api/system/model-vault/import` | Restaura modelos desde un vault montado. Cuerpo: `mountpoint`, `repo_ids`, `merge_configs`, `confirm`=`RESTAURAR MODELOS`. Devuelve `job_id`. |
| GET | `/api/system/health-center/report` | Genera un informe JSON redactado: sin logs crudos, hostname, red ni credenciales; incluye plataforma no identificativa, estado de colectores y solo la evidencia coincidente. |
| GET | `/api/system/readiness` | Comprobación de que MyDGX y el sistema están listos, con avisos y recomendaciones. |
| GET | `/api/system/versions` | Versiones de sistema, kernel, CUDA, driver y runtimes. |
| GET | `/api/system/ports` | Puertos TCP a la escucha y UDP enlazados con la aplicación que los usa: contenedor Docker, servicio de MyDGX, nombre y usuario del proceso o servicio conocido del sistema. `exposure` es `local` si todas las direcciones son de loopback y `network` en otro caso. Los procesos de root o de otros usuarios se resuelven con el lector de solo lectura `/usr/local/libexec/mydgx-socket-owners` (`ss -lntup`, sudoers no admite argumentos); `owners_visible` es `false` hasta que se instala. Nunca devuelve argumentos de línea de comandos. |
| GET | `/api/ssh/sessions` | Clientes SSH conectados ahora, una entrada por conexión TCP: `ip`, `scope` (`public`, `lan`, `tailscale`, `loopback`), `user`, `tty` (`notty` en sesiones solo de túnel o scp), `started_at` y `tunnels`. Cada túnel lleva `kind` (`local` para `-L`, `remote` para `-R`), el `host` y `port` de destino, una `label` de MyDGX si el puerto es de un servicio conocido, y `active` con el número de `connections` abiertas. Los túneles sin tráfico siguen en la lista hasta que se cierra la sesión. Los túneles salen del mismo lector `mydgx-socket-owners`, que también imprime las conexiones establecidas de sshd; sin él, `tunnels_visible` es `false` y solo se listan las IP de los clientes. Las IP públicas reciben `location` (país, código ISO, ciudad, ISP) de ipwho.is, con caché de 24 horas; las direcciones LAN, Tailscale y loopback nunca se envían. Con `SSH_GEOIP_ENABLED=false` se desactiva la consulta. |
| GET | `/api/system/integrity` | Integridad de kernel, DKMS, paquetes NVIDIA, llama.cpp y servicios. |
| GET | `/api/system/purge` | Lo que borraría la purga. `categories` contiene `mydgx_logs`, `app_logs`, `db_logs`, `generated`, `openwebui_chats`, `journal` y `docker_logs`, cada una con `available`, `items` y `bytes` (`null` si no se sabe); `openwebui_chats` añade `chats`. `journal` y `docker_logs` solo están `available` si sudoers permite su modo del script de reparación. `confirm` es la frase que espera el POST. |
| POST | `/api/system/purge` | Borra las categorías elegidas. Cuerpo: `categories` (una o varias de las anteriores) y `confirm` = `"PURGAR REGISTROS"`. Los logs en uso se vacían sin borrarlos y los rotados se borran; `db_logs` borra los logs del sistema, las notificaciones y los eventos y resultados de trabajos terminados, y compacta la base; `generated` vacía los artefactos del Laboratorio IA, `output`, `input` y `temp` de ComfyUI, su historial y la caché de audio e imagen de Open WebUI; `openwebui_chats` borra todos los chats, sus adjuntos que no estén en una base de conocimiento (también `uploads/{id}_*` cuando `file.path` viene vacío), las copias `webui.before-*.db` y `webui.db.bak-*`, y a continuación barre los uploads huérfanos que Open WebUI deja atrás. Además, el watchdog de salud elimina periódicamente uploads cuyas filas `chat_file` apuntan a chats ya borrados; cuando detecta un chat borrado (y en la primera pasada tras arrancar) compacta `webui.db` y vacía su WAL para que el texto no quede en disco, y conserva solo las 2 copias `mydgx.before-*.db` más recientes. La auditoría nunca se borra y anota la purga. Devuelve `results` por categoría y `failed`. `400` si la confirmación no vale, `409` si ya hay una purga en marcha. |
| GET | `/api/system/clock-cap` | Límite de reloj del GB10: si este equipo es un GB10, si el programa instalado está presente y si el límite está activo y guardado para el próximo arranque. `preset` es el techo de GPU guardado (`balanced` = 2200 MHz, `efficient` = 1800 MHz, `null` sin límite), `presets` lista los dos y `cpu_cap_mhz` es el techo de 3000 MHz de los Cortex-X925. |
| PUT | `/api/system/clock-cap` | Aplica o quita ese límite ahora y tras reiniciar. No reinicia y no cambia el kernel. Cuerpo: `enabled`, `preset` (`balanced` por defecto, o `efficient`) y `confirm` = `"APLICAR LIMITE GB10"` o `"QUITAR LIMITE GB10"`. Enviar otro `preset` con el límite activo lo vuelve a aplicar. `400` si el equipo o la confirmación no valen, `409` si el programa no está instalado, `502` si el cambio no quedó aplicado. |
| GET | `/api/system/cpu-governor` | Gobernador de CPU que sigue a la GPU: `available` (GB10), `installed`, `supported` (el kernel ofrece `performance` y `schedutil` u `ondemand`), `enabled`, `mode` (`performance`, `schedutil` o `null`), `current` (gobernadores puestos ahora), `idle_seconds` y `error`. |
| PUT | `/api/system/cpu-governor` | Enciende o apaga ese ajuste. Cuerpo: `enabled`. Al apagarlo devuelve el gobernador que había al encenderlo. `400` fuera de un GB10, `409` si el programa no está instalado o el kernel no lo admite, `502` si el cambio no se aplicó. |
| GET | `/api/services` | Servicios systemd y contenedores gestionados. |
| POST | `/api/services/action` | `start`, `stop` o `restart` de un servicio de `MANAGED_SERVICES`. Requiere `ENABLE_SERVICE_CONTROL=true`. Cuerpo: `name`, `action`, `confirm` = `"<action> <name>"`. |
| GET | `/api/updates` | Paquetes APT actualizables, con categoría y si son de seguridad. |
| POST | `/api/updates/apply` | Aplica actualizaciones APT. Requiere `ENABLE_SYSTEM_UPDATES=true`, 5 GB libres. Cuerpo: `confirm` = `"ACTUALIZAR MYDGX"`. Devuelve `job_id`. |
| GET | `/api/updates/firmware` | Firmware pendiente según fwupd (dispositivo, versión actual y nueva, notas, si requiere reinicio), reinicio pendiente y estado de la ConnectX-7. Caché de 10 minutos; `?refresh=true` fuerza la consulta. |
| POST | `/api/updates/firmware/apply` | Instala el firmware pendiente con `fwupdmgr update`, sin reiniciar. Requiere `ENABLE_FIRMWARE_UPDATES=true` y que no haya trabajos en curso. Cuerpo: `confirm` = `"ACTUALIZAR FIRMWARE"`. Devuelve `job_id`. |
| GET | `/api/components` | Componentes opcionales de esta versión de MyDGX (Open WebUI, SearXNG, RustXNG, Docling, ComfyUI, Whisper, TTS, Hashcat, TensorFold, tool-eval-bench, FAITH, skills de ejemplo): `status` (`missing`, `outdated`, `installed`), versión instalada y fijada (de `config/components.env`; los skills de ejemplo se comparan con los archivos incluidos), requisitos que faltan (`docker`, `systemd`, `helper`) y el trabajo `component.install` en curso. RustXNG indica también `reader_running` cuando está instalado. La tarjeta `tts-languages` (`kind: languages`) no se instala con `/api/components/{id}/install`: lista en `languages` los idiomas MMS descargados y se gestiona con `/api/tts/languages`. |
| POST | `/api/components/{component_id}/install` | Instala o actualiza un componente a su versión fijada como trabajo `component.install`. Cuerpo: `confirm` = `"INSTALAR <ID>"` (por ejemplo `"INSTALAR WHISPER"`). Un trabajo cada vez; se rechaza durante el mantenimiento del sistema o si faltan requisitos (409). Devuelve `job_id`. |
| POST | `/api/components/rustxng/check` | Prueba el lector contra una página pública fija; no admite URL del cliente. Devuelve `ok`, `url` y `chars`. RustXNG comparte el interruptor de SearXNG en Motores. |
| POST | `/api/system/repair` | Repara runtime NVIDIA, DKMS y llama.cpp. Requiere `ENABLE_SYSTEM_UPDATES=true`. Cuerpo: `confirm` = `"REPARAR MYDGX"`. Devuelve `job_id`. |
| GET | `/api/vllm/recipes` | Catálogo de recetas vLLM gestionadas (imagen, flags NVFP4/Qwen4/DFlash2, memoria estimada), estado de Docker e instancias arrancadas por MyDGX. |
| GET | `/api/models/huggingface/companions?repo_id=` | Companions de una receta (p. ej. drafter DFlash2) y si el modelo se puede instalar desde Hugging Face. |
| GET | `/api/system/llama-cpp` | Estado del motor llama.cpp: revisión instalada, objetivo pinneado, si Health detectó que falta una actualización y si el botón de Sistema está permitido. |
| POST | `/api/system/llama-cpp/update` | Actualiza llama.cpp a la revisión pinneada (`--update-llama`). Manual: solo tras un aviso de Health o si el motor instalado no coincide. Requiere `ENABLE_SYSTEM_UPDATES=true`, sudoers y ≥2 GB libres. Cuerpo: `confirm` = `"ACTUALIZAR LLAMA"`. Devuelve `job_id` (`system.llama_update`). |
| GET | `/api/system/comfyui` | Estado del motor ComfyUI: revisión instalada, pin de `config/components.env`, si hay actualización y si el instalador de componentes puede ejecutarse. |
| POST | `/api/system/comfyui/update` | Actualiza ComfyUI a la revisión pinneada (mismo camino que Sistema → Componentes). Cuerpo: `confirm` = `"ACTUALIZAR COMFYUI"`. Devuelve `job_id` (`component.install`). |

## Gateway (`/v1`)

| Método | Ruta | Para qué |
|---|---|---|
| GET | `/health` | Salud del gateway. Incluye `web_search`. |
| GET | `/metrics` | Métricas Prometheus: peticiones, latencia y tiempo hasta el primer byte por endpoint y alias, tokens de los bloques `usage`, peticiones en curso y `mydgx_gateway_model_up`. Misma autenticación que el resto del gateway. |
| GET | `/running` | Modelos publicados con su salud, perfil y último uso en el gateway, más `alias_conflicts` (alias ocultos porque otra fuente ya los publica). Cargar y descargar sigue siendo cosa de MyDGX. |
| GET | `/activity` | Peticiones en curso por modelo: fase (`waiting`, `thinking`, `tool`, `writing`), segundos y tiempo sin datos. Con llama.cpp añade los `slots` ocupados: prompt leído, tokens de caché y generados, también sin streaming; `prompt_tokens` es nulo hasta que termina de leer. `last` resume la última petición terminada. Solo números, nunca textos ni nombres de herramientas. |
| GET | `/logs/stream/access` | Log de acceso en directo, una línea JSON por petición (endpoint, alias, estado, duraciones, tokens, `local` o `remote`). Nunca prompts, respuestas, cabeceras ni IPs. `?no-history` omite las líneas guardadas. También se escribe en `logs/gateway-access.log` (rota a 5 MB, 3 copias). Administración: con `GATEWAY_API_KEY` configurada se exige incluso desde loopback; sin ella, solo desde loopback. |
| GET | `/logs/stream/models/{alias}` | Log en directo de un modelo publicado que lanzó MyDGX (llama.cpp, Privacy Filter), con secretos censurados. `404` para motores externos. `?no-history` omite los últimos 16 KB. Administración. |
| GET | `/upstream/{alias}/{path}` | Acceso directo al servidor propio del modelo (por ejemplo `/upstream/chat/slots` o `/upstream/chat/props`) para depurar. Reenvía la query, `content-type` y `accept`; ninguna otra cabecera. Administración. |
| POST | `/upstream/{alias}/{path}` | El mismo acceso con cuerpo (hasta `max_request_mb`). Administración. |
| POST | `/v1/search` | Búsqueda web vía SearXNG local. Cuerpo: `{"query":"términos","limit":5}`. Si se añade `"include_read_ids":true` y RustXNG está instalado, un resultado apto incluye `read_id`. `403` si está desactivada, `503` si SearXNG no responde. No registra la consulta. |
| POST | `/v1/web/read` | Lee un `read_id` del mismo cliente obtenido en `/v1/search`, con la misma autenticación. Cuerpo: `{"read_id":"<id>","max_chars":4000}` (máx. 20.000). Devuelve URL final, título, Markdown no confiable y `truncated`. No acepta URLs directas. `404` si el ID no existe o caducó (10 minutos), `502` si la página no se pudo extraer y `503` si el lector no está instalado o no responde. |
| GET | `/v1/models` | Modelos publicados por los perfiles cargados (alias y nombre completo), con descripción y ficha. Ver [Ficha de cada modelo](#ficha-de-cada-modelo). |
| GET | `/v1/models/{model_id}` | Detalle de un modelo publicado. |
| POST | `/v1/chat/completions` | Chat OpenAI (streaming incluido). |
| POST | `/v1/completions` | Completado de texto clásico. |
| POST | `/v1/responses` | API Responses de OpenAI. |
| POST | `/v1/responses/compact` | Compacta una entrada Responses mediante el proveedor seleccionado. Si el proveedor no tiene compactación nativa, MyDGX devuelve un mensaje resumen reutilizable en texto y lo marca como `mydgx.compaction_format=plaintext-summary-v1`; nunca etiqueta texto plano como contenido cifrado. |
| POST | `/v1/responses/input_tokens` | Cuenta los tokens de entrada de Responses sin inferencia. En modelos llama.cpp el recuento es exacto: llama-server aplica la plantilla de chat y el tokenizador del modelo, herramientas incluidas. Las entradas con imágenes, otros motores y los recuentos durante un benchmark usan la estimación de LiteLLM. No admite identificadores `conversation` almacenados. |
| POST | `/v1/messages` | API Messages de Anthropic (para Claude Code). |
| POST | `/v1/messages/count_tokens` | Recuento de tokens estilo Anthropic. |
| POST | `/v1/embeddings` | Embeddings. |
| POST | `/v1/rerank` | Reranking de documentos. |
| POST | `/v1/redact` | Redacción de datos personales con un perfil de Privacy Filter. También se puede chatear con ese modelo (por ejemplo desde Open WebUI): `/v1/chat/completions` devuelve el último mensaje del usuario con un marcador distinto por valor (`<PRIVATE_EMAIL_1>`, `<AWS_KEY_1>`, `<CARD_1>`) en un bloque de código y un resumen de lo sustituido. En el chat se enmascaran además credenciales con formato inequívoco (claves AWS, tokens de GitHub, OpenAI o Slack, JWT, claves privadas PEM y `Bearer …`). |
| POST | `/v1/images/generations` | Generación de imagen (ComfyUI). |
| POST | `/v1/images/edits` | Edición img2img o inpainting mediante ComfyUI. Acepta JSON con data URLs o multipart; no descarga imágenes remotas. |
| POST | `/v1/audio/transcriptions` | Transcripción (Whisper). |
| POST | `/v1/audio/translations` | Traducción de audio al inglés (Whisper). |
| POST | `/v1/audio/speech` | Síntesis de voz (TTS). `speed` (de 0,25 a 4) cambia la velocidad en los motores que la admiten. |
| GET | `/v1/audio/voices` | Voces de un modelo TTS: `?model=ALIAS`, o `mydgx-tts` si se omite. Se reenvía al `/v1/audio/voices` del propio motor y devuelve su código de estado tal cual. El servicio TTS residente no tiene lista de voces y responde con su voz de referencia como `default`. |
| POST | `/infill` | Relleno en medio (fill-in-the-middle) de llama.cpp para plugins de editor (llama.vim, Continue). Mismo cuerpo que `/infill` de llama-server más `model`. `400` con otros motores. |
| POST | `/v1/videos/generations` | Generación de vídeo síncrona. Con `image` (data URL) anima esa imagen en LTX-2.5 y MiniMax H3. |
| POST | `/v1/videos` | Crea un trabajo de vídeo asíncrono. |
| GET | `/v1/videos/{video_id}` | Estado de un vídeo. |
| GET | `/v1/videos/{video_id}/content` | Descarga el vídeo terminado. |
| DELETE | `/v1/videos/{video_id}` | Borra el vídeo y su trabajo. |
| POST | `/internal/litellm/{alias}/v1/chat/completions` | Tramo interno que usa el LiteLLM integrado para Anthropic Messages. Solo acepta el token que se genera en cada arranque, desde el propio host del gateway. No es para clientes. |
| POST | `/internal/litellm/{alias}/v1/responses` | El mismo tramo interno para la API Responses: reenvía al endpoint Responses nativo del runtime con el interruptor de razonamiento aplicado. No es para clientes. |

```bash
curl -s http://127.0.0.1:4000/v1/chat/completions \
  -H "Authorization: Bearer $GATEWAY_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"model":"ALIAS_DEL_PERFIL","messages":[{"role":"user","content":"Hola"}]}'
```

### Operación

El gateway comprueba la salud de un modelo como mucho cada 5 segundos (2 segundos tras un fallo) en lugar de en cada petición, y una conexión rechazada oculta el alias hasta la siguiente comprobación. Las conexiones con los motores se mantienen abiertas y se reutilizan. Las respuestas en streaming llevan `X-Accel-Buffering: no` para que nginx y Caddy no las retengan.

```bash
# Métricas Prometheus y logs en directo (los endpoints de administración piden la clave incluso desde loopback si está configurada)
curl -s http://127.0.0.1:4000/metrics -H "Authorization: Bearer $GATEWAY_API_KEY"
curl -Ns http://127.0.0.1:4000/logs/stream/access -H "Authorization: Bearer $GATEWAY_API_KEY"
curl -Ns 'http://127.0.0.1:4000/logs/stream/models/ALIAS?no-history' -H "Authorization: Bearer $GATEWAY_API_KEY"
```

El gateway nunca carga un modelo bajo demanda: los modelos salen solo de los perfiles cargados en MyDGX, porque otras aplicaciones del Spark pueden estar usando esa memoria.

### Razonamiento

Los modelos que saben pensar muestran su razonamiento en todos los formatos de API:

| API | Cómo pedirlo | Qué devuelve |
|---|---|---|
| Chat Completions | `reasoning_effort` (`none`, `minimal`, `low`, `medium`, `high`, `xhigh`), `reasoning: {"effort", "enabled", "exclude"}`, `thinking: {"type": "enabled"}` o `enable_thinking` | `message.reasoning_content`; en streaming, `delta.reasoning_content` mientras el modelo piensa. |
| Responses | `reasoning: {"effort": "high"}` | Un elemento de salida `reasoning` y eventos `response.reasoning_*` en streaming. |
| Anthropic Messages | `thinking: {"type": "enabled", "budget_tokens": N}` | Bloques de contenido `thinking`. |

En llama.cpp, MyDGX convierte la petición en el interruptor de la plantilla de chat (`enable_thinking`, `thinking`, `reasoning_effort`). Si la petición no trae ninguno de estos parámetros, manda el ajuste **Razonamiento desactivado** del perfil. Si un modelo escribe `<think>…</think>` dentro del texto, MyDGX lo pasa a `reasoning_content`. El campo `reasoning` de Ollama también se copia a `reasoning_content`. `reasoning.exclude: true` quita el razonamiento de la respuesta. `budget_tokens` y `reasoning.max_tokens` solo activan el razonamiento; llama.cpp no tiene presupuesto por petición.

`/v1/models` indica `capabilities.reasoning` (el modelo sabe pensar) y `capabilities.reasoning_default` (piensa sin pedírselo).

### Ficha de cada modelo

`GET /v1/models` y `GET /v1/models/{model_id}` añaden estos campos a los de OpenAI. Los clientes que no los conocen los ignoran y siguen viendo la lista de modelos.

| Campo | Contenido |
|---|---|
| `description` | Qué es el modelo y para qué sirve, en texto plano. |
| `architecture` | `modality` (por ejemplo `text+image->text`), `input_modalities` y `output_modalities`, con el formato de OpenRouter. |
| `supported_parameters` | Parámetros de chat admitidos, con los nombres de OpenRouter. Solo en modelos de chat y visión. |
| `model_card` | `author`, `source`, `base_model`, `license`, `languages`, `specialties`, `parameters_b`, `active_parameters_b`, `parameters_estimated`, `quantization`, `native_context_length`, `size_gb`, `uncensored`, `uncensored_method`, `specialization`, `tool_calling`, `tool_calling_notes` y `training_data`. |

- En `model_card` solo aparece lo que se conoce: si falta un campo, MyDGX no tiene el dato.
- `specialization` y `training_data` son texto en el idioma de la petición; cuando el autor no publica los datos de entrenamiento, el texto lo dice. `tool_calling` indica si el modelo admite herramientas; `capabilities.tools`, si están activas en el modelo cargado. `description` repite estos datos para los clientes que solo leen ese campo.
- `context_length` es el contexto con el que está cargado el modelo; `model_card.native_context_length`, el máximo que declara el archivo.
- `capabilities` y `architecture` describen el modelo tal como está cargado. La descripción puede citar visión aunque el perfil no la active.
- El idioma sale de `X-MyDGX-Language` o `Accept-Language` y, si faltan, es el del Spark. Los modelos sin ficha revisada muestran el texto de su autor en Hugging Face, en su idioma original.
- No se publican rutas locales, direcciones internas ni el repositorio de los modelos y LoRA de ComfyUI que añade el usuario.

Configuración de clientes (OpenCode, Claude Code, Open WebUI, SDK de OpenAI) en
[Clientes del gateway](gateway-clientes.md).
