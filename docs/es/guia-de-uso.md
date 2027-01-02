# Guía de uso

Recorrido por cada sección del dashboard, los conceptos que maneja y la API que
hay detrás. La referencia completa de endpoints está en [API](api.md).

## Conceptos clave

| Concepto | Qué es |
|---|---|
| **Modelo** | Pesos descargados en la caché de Hugging Face (`HF_HOME`) o en Ollama. Descargar no implica cargar en memoria. |
| **Perfil** | Receta de inferencia: uno o varios modelos con su motor (llama.cpp, Ollama, vLLM, SGLang, TensorRT-LLM, ComfyUI, Whisper...), puerto, contexto y parámetros. Puede haber **hasta cuatro perfiles o modelos Quick cargados** a la vez si caben en memoria. |
| **Perfil predeterminado** | Perfil que MyDGX vuelve a cargar al arrancar (`ENABLE_PROFILE_AUTOSTART`). Se fija con *Solo predeterminado*. |
| **App del perfil** | Aplicación propia (por ejemplo `~/rag-ai`) que arranca y se para con el perfil mediante su `start.sh`. |
| **Perfil Default** | Perfil de solo lectura con los modelos marcados como *Default* en *Modelos* (por ejemplo un modelo de embeddings que siempre debe estar disponible). Arranca siempre al iniciar MyDGX y no cuenta para el límite de dos perfiles. |
| **Perfil Quick** | Perfil de solo lectura que se crea al pulsar *Encender* en un modelo de *Modelos*. Se carga al momento si cabe y se vacía con *Apagar*. Se conserva si solo se reinicia MyDGX (por ejemplo con un `deploy` normal), pero se vacía al reiniciar el equipo o con `deploy --repair`. No cuenta para el límite de dos perfiles. |
| **Gateway** | Endpoint OpenAI/Anthropic único (`http://127.0.0.1:4000/v1`) que enruta por alias de modelo a los perfiles cargados. |
| **Motor** | Runtime que sirve modelos. Algunos son servicios del sistema (Ollama, ComfyUI, Whisper, SearXNG) y otros los lanza MyDGX por perfil (llama-server). |
| **Modo memoria** | Pausa temporal de servicios opcionales para dejar sitio a un modelo grande, con restauración posterior. |
| **Trabajo** | Operación larga (descarga, verificación, arranque, benchmark, actualización) con progreso, cancelación y resultado. |
| **Skill** | Instrucciones para OpenCode o Claude Code (`SKILL.md`). Los de **Por defecto** (`opencode`, `claude-code`, `default-skills`) se copian siempre y no se eligen en la bandeja. |

La memoria del GB10 es unificada (CPU y GPU comparten los 128 GB). Por eso MyDGX
calcula cuánta memoria necesita cada perfil antes de cargarlo y bloquea las
combinaciones que no caben.

## Resumen

- Telemetría en tiempo real: GPU, CPU, memoria unificada, temperatura, consumo,
  red y disco, con histórico configurable.
- **Mapa de memoria**: qué ocupa la memoria (perfiles, Ollama, servicios,
  sistema y caché de páginas) y cuánto queda libre de verdad. También muestra
  los servidores vLLM, SGLang y TensorRT-LLM arrancados fuera de MyDGX, con el
  modelo que sirven, y cualquier otro proceso con contexto CUDA que liste
  `nvidia-smi`. Para vLLM y SGLang, el detalle añade el uso del KV cache y las
  peticiones en curso y en cola, leídos de su `/metrics`.
- Si un perfil no cabe solo por falta de memoria libre, su tarjeta indica qué
  detener para que quepa: el perfil o servicio más pequeño que libera lo
  suficiente por sí solo.
- Consumo de inferencia por modelo en la última hora.
- Actividad reciente de trabajos y descargas.

En el panel lateral, la tarjeta del equipo muestra el modelo de DGX, el estado de
CUDA, las descargas en curso con su porcentaje y los **perfiles cargados**. Un
clic sobre ellos abre *Perfiles*.

API: `GET /api/overview`, `GET /api/metrics/history`, `GET /api/metrics/models`.

## Chat

El chat se abre como ventana flotante abajo a la derecha con el botón del
robot de la cabecera, a la izquierda de las notificaciones. Se cierra con la
X, con Escape o con el mismo botón, y conserva la conversación al reabrirlo.

Dos modos:

- **Chat** con cualquier modelo de Ollama o de un perfil cargado
  (`POST /api/chat`).
- **MyDGX Copilot**, el asistente operativo. Responde con datos reales del
  equipo, busca en esta documentación, recomienda modelos y propone acciones que
  solo se ejecutan si las confirmas. Ver [Asistente MyDGX](asistente-mydgx.md).

En Open WebUI, `/build-prompt` abre un formulario para redactar un prompt. El
preset **Constructor de prompts** (o **Prompt builder**) usa el primer modelo de
chat cargado, busca borradores en la biblioteca local y devuelve un prompt
copiable. Los comandos `/summarize-text`, `/code-review`, `/image-prompt` y
`/video-prompt` cubren tareas frecuentes. Los dos últimos traen desplegables de
estilo, encuadre, luz, hora y cámara; lo que dejes en «sin preferencia» lo decide
el modelo. Activa las herramientas de MyDGX en el
chat si el modelo debe consultar la biblioteca. La búsqueda en prompts.chat
permanece apagada salvo que pongas `MYDGX_PROMPTS_CHAT_REMOTE=true`. Para
ampliar la biblioteca local con el CSV CC0 de prompts.chat:
`python -m backend.prompt_library --refresh`.

## Modelos

- **Recomendados**: modelos de Hugging Face filtrados por tarea, tamaño,
  alineamiento, runtime, formato y modalidad. Puntuación combinada de
  compatibilidad con el equipo, rendimiento estimado o medido y Score comunidad HF.
- **Instalados**: modelos de Ollama y Hugging Face, con tamaño, origen y si están
  cargados en memoria.
- Acciones por modelo:
  - descargar un snapshot o solo los archivos necesarios;
  - verificar la integridad con SHA-256;
  - borrar, escribiendo el nombre para confirmar;
  - marcar como favorito;
  - **Encender**: carga el modelo al momento en el perfil **Quick** si cabe en
    memoria y se puede levantar (los de Hugging Face deben ser GGUF). El contexto
    es el punto medio entre el mínimo de los agentes de código (32K en modelos de
    chat, 8K en visión) y el máximo que recomienda el autor (`--ctx-size` en la
    ficha) o, si no lo indica, el contexto nativo del GGUF. Nunca supera el nativo.
    Por ejemplo, un modelo de 262K arranca con 144K. Si la ficha usa un `-c`
    menor que ese mínimo (suele ser un ejemplo), arranca con el mínimo. En los
    GGUF que no están encendidos, un slider a la izquierda de *Encender* permite
    elegir otro contexto entre ese mínimo y el contexto nativo del GGUF; muestra
    la memoria que ocuparía y desactiva el botón si con ese contexto no cabe.
    El muestreo (`--temp`,
    `--top-p`, `--top-k`, `--min-p`, penalizaciones) y la caché KV (`-ctk`/`-ctv`)
    se toman del primer comando `llama-server` de ejemplo de la ficha; si el autor
    no indica `--repeat-penalty`, se usa 1.0. Sin comando en la ficha se usa el
    muestreo que trae el GGUF (`general.sampling.*`) y, si tampoco lo hay, los
    valores por defecto de MyDGX. Lo mismo aplica al añadir el modelo a
    *Default*. La memoria necesaria, que decide si el botón está activo, se
    calcula con ese contexto y esa caché KV a partir de la cabecera del GGUF
    (capas de atención, cabezas KV y estado SSM en modelos híbridos), más los
    pesos y el `mmproj`. Los modelos
    encendidos quedan arriba de la lista con la etiqueta *Quick* y el botón
    **Apagar**, que los baja de memoria. Si el modelo ya lo carga otro perfil, el
    botón muestra el nombre de ese perfil. Si no cabe junto a lo que ya está
    cargado, el botón aparece desactivado como **No cabe ahora** y, al pasar el
    ratón, explica cuánta memoria falta o qué alias o puerto choca. Lo mismo ocurre
    con el botón de arrancar de cada perfil. Ambos se recalculan en cuanto cambia
    lo que está levantado. En el menú izquierdo, *Perfiles* y *Modelos* muestran
    con un número cuántos hay levantados;
  - **Liberar** un modelo de Ollama cargado por el propio Ollama (`keep_alive`), o
    un modelo de Hugging Face que tenga cargado ComfyUI (por ejemplo Qwen-Image).
    En ComfyUI se liberan todos sus modelos a la vez y se vuelven a cargar en la
    siguiente generación;
  - pulsar el botón rojo **Parar modelos** (en la barra superior, junto a *Modo
    noche*; solo aparece si hay modelos activos y su tooltip explica el efecto)
    para recuperar memoria de golpe: apaga todos los perfiles cargados,
    incluido Quick, y descarga los modelos de Ollama. Se mantienen el modelo del
    chat (y su perfil), el perfil Default y lo que usan ComfyUI, TTS y Whisper.
    Pide confirmación antes;
  - marcar la casilla **Default** para añadirlo al perfil Default, que arranca
    en cada inicio. Si Default ya está cargado, el cambio se aplica al momento.
    Usa los mismos parámetros que *Encender*. El contexto es el que marque el
    slider en ese momento; si no lo has movido, el mismo que usaría *Encender*.
    Para cambiar el contexto de un modelo que ya está en Default, desmárcalo,
    mueve el slider y vuelve a marcarlo;
  - **Ajustes de arranque** (icono de deslizadores en los GGUF): muestra cada
    valor con el que se encendería el modelo y su origen (ficha del autor,
    cabecera GGUF, drafter detectado o valor por defecto). Permite fijar a mano:
    - la cuantización principal y el `mmproj` («Sin visión» lo desactiva);
    - el contexto por defecto y el máximo del slider;
    - el drafter, o desactivar la especulativa, y los tokens por borrador;
    - el muestreo y la caché KV.

    Un campo vacío usa el automático y **Restablecer automático** borra todos
    los ajustes manuales. Se aplica la próxima vez que se encienda; si el modelo
    está en Default, también se actualiza allí. Los modelos con ajustes manuales
    llevan la etiqueta *Manual*.
- **Decodificación especulativa**: un drafter es un modelo pequeño que propone
  tokens y el principal los valida, así que genera más rápido con la misma
  calidad. MyDGX reconoce un drafter por:
  - su nombre o carpeta (`mtp-`, `MTP/`, `dspark-`, `dflash-`, `eagle3-`, `draft-`);
  - la arquitectura de su cabecera (`dflash`, `eagle3`…);
  - tener muchos menos tensores que el modelo principal.

  Los drafters nunca se eligen como modelo principal. MyDGX usa el drafter que
  indica la ficha (`--spec-type`, `--spec-draft-model`) si está descargado. Si
  no, prefiere DSpark, DFlash, EAGLE-3 y, por último, el MTP integrado en el
  GGUF (`nextn_predict_layers`). Los modelos con especulativa llevan su etiqueta
  (por ejemplo *DSpark* o *MTP*). Con el `mmproj` activo solo se usa el MTP:
  llama.cpp sigue proponiendo tokens con MTP mientras acepta imágenes, pero los
  demás tipos de drafter no se han probado con visión. Si el modelo no arranca con el drafter,
  MyDGX lo vuelve a lanzar sin él y lo anota en los logs.
- **Comprobación previa a la descarga**: antes de bajar un GGUF, MyDGX lee por
  HTTP Range la cabecera de cada archivo seleccionado, sin descargar los pesos.
  Muestra qué es cada archivo (principal, proyector o drafter), su
  arquitectura y si el llama.cpp instalado la reconoce. También indica el
  contexto nativo, la cuantización y la memoria estimada con 32K. Avisa de:
  - shards incompletos;
  - una selección sin modelo principal;
  - un drafter que no es MTP junto a un `mmproj`;
  - memoria insuficiente.

  Si el repositorio trae un drafter que no está seleccionado, ofrece **Añadir
  drafter y descargar**. La descarga recomendada ya lo incluye cuando el modelo
  no lleva visión.
- **Verificación tras la descarga**: al terminar una descarga de Hugging Face,
  el GGUF principal entra en la cola de **Benchmarks** automáticos. Se lanza
  con la misma configuración que *Encender* (drafter y ajustes manuales
  incluidos). Así se comprueba que arranca y responde, y la ficha del benchmark
  compara el pico de memoria real con la estimada y muestra la tasa de
  aceptación del drafter.
- Descarga de Ollama por nombre exacto (`qwen3:32b`, `gpt-oss:120b`...).
- **Importar ZIP**: para modelos GGUF que ya tienes en tu ordenador (versiones
  propias, modelos que no están en Hugging Face o equipos sin internet). La
  pestaña explica cada paso:
  1. Reúne en una carpeta el `.gguf` (todas las partes si viene en
     `-00001-of-0000N`). Opcionalmente añade el `mmproj-….gguf` para visión, un
     drafter (`mtp-`, `dspark-`, `eagle3-`…), un `README.md` y un `LICENSE`.
     Safetensors y otros archivos se ignoran.
  2. Opcional: añade un `mydgx.json` con `name`, `description`, `license`,
     `base_model`, `tags`, `task` (`chat` o `vision`) y `settings`. Los
     `settings` son los mismos campos que el editor de ajustes del modelo
     (`context_size`, `temperature`, `model_filename`, `spec_type`…). La pestaña
     ofrece una plantilla para descargar.
  3. Comprime la carpeta. Vale con Finder o con `zip -0 -r ../mi-modelo.zip .`
     (sin recomprimir el GGUF), pero sin contraseña ni enlaces simbólicos.
  4. Arrástralo a la pestaña. Con **Probar al terminar**, MyDGX arranca el
     modelo como *Encender* y le pasa un benchmark corto.

  El progreso muestra los cinco pasos: subir, comprobar, extraer, analizar y
  probar. Al final aparece un veredicto con el Score, la velocidad, el tiempo
  hasta la primera palabra, la memoria pico del equipo frente a la estimada del
  modelo y las respuestas válidas, además de
  la tabla de archivos y los avisos. El modelo queda en **Instalados** como
  `imported/<nombre>`. Si la prueba falla, sigue instalado y se puede ajustar.
  Si hay otro benchmark en marcha, la prueba se encola en **Benchmarks**.
- Un modelo cargado por un perfil no se puede borrar: detén antes ese perfil o
  apágalo.

Quick y Default aparecen en el mapa de memoria unificada, en la tarjeta del
equipo del panel lateral y en la app de la barra de menús como cualquier perfil
cargado. Si solo se reinicia MyDGX (un `deploy` sin `--repair`), Quick vuelve con sus
modelos. Tras reiniciar el DGX o un `deploy --repair`, Quick queda vacío. Default
vuelve a arrancar siempre.

API: `POST /api/models/quick/start`, `POST /api/models/quick/stop`,
`PUT /api/models/persistence` (Default).

Las descargas pasan a ser trabajos con progreso. Puedes cancelarlas, y MyDGX
rechaza las que no caben en memoria física. Con `HF_TOKEN` en el `.env` del
servidor se pueden descargar repositorios privados o con acceso restringido. El
token nunca llega al navegador.

## Benchmarks

Miden velocidad de prefill y decode, latencia, memoria, consumo, temperatura,
estabilidad y calidad. Opciones:

- medir un modelo concreto;
- lanzar una suite con varios candidatos;
- dejar que MyDGX mida automáticamente los modelos nuevos
  (`BENCHMARK_AUTO_NEW_MODELS`).

La suite restaura después el estado previo: perfiles, servicios y modelos de
Ollama. Los resultados se pueden exportar e importar como paquetes verificables.
Los resultados medidos alimentan las recomendaciones de *Modelos*. Metodología en
[Benchmarks](benchmarks.md).

## Perfiles

Cada tarjeta muestra modelos, motor, alias publicados, memoria estimada, estado
de descarga, plan de memoria y, si tiene, la app asociada.

- **Crear o editar**: elige motor, modelo (o un repositorio recomendado, que
  rellena GGUF, contexto y parámetros), alias, puerto, contexto y parámetros de
  muestreo.
  - Al escribir el repositorio de un modelo ya descargado (o el nombre en
    Ollama), o con **Parámetros del modelo**, se rellenan los mismos valores que
    usaría *Encender* para ese modelo: GGUF, `mmproj`, tarea, contexto,
    muestreo, caché KV e identificador. Cada modelo del perfil tiene los suyos;
    un modelo nuevo no copia los del principal.
  - El **puerto** es *Automático* por defecto: al guardar, MyDGX elige uno libre
    entre 18080 y 19999 que no use ningún otro perfil, app web ni servicio, y lo
    conserva mientras siga libre. Con *Manual* se usa el número indicado.
  - Algunos ajustes de Qwen4 se publican sin la tabla engram
    (`per_layer_token_embd`) para ahorrar unos 22 GB, y llama.cpp no arranca sin
    ella. Indica en **Tabla engram (--ple)** el archivo y, si está en otro
    repositorio, ese repositorio. Vale la segunda parte
    (`-00002-of-00002.gguf`) de una build de Unsloth del mismo modelo base. Se
    descarga con el perfil, se pasa con `--ple` y no cuenta como memoria
    residente, porque llama.cpp la lee del disco con mmap.
  - Puedes añadir hasta 12 modelos adicionales: embeddings, reranking, visión,
    audio, imagen...
  - *Reducir contexto automáticamente tras OOM* reduce el contexto si no cabe en memoria,
    sin bajar del mínimo indicado.
- **Arrancar**: descarga lo que falte y carga todos los modelos del perfil. El
  plan comprueba puertos, alias y la memoria libre en ese momento. Si otros motores
  la ocupan, el mensaje los nombra; libérala en *Motores* o detén otro perfil.
- **Detener**: para el perfil o todos, y sus apps.
- **Solo predeterminado**: lo marca como predeterminado para el próximo arranque de MyDGX, sin arrancarlo.
- **Default y Quick** llevan la etiqueta *Solo lectura*: se pueden arrancar o
  detener, pero no editar, activar ni borrar; se gestionan desde
  *Modelos*. Default no cuenta para el límite de cuatro cargados; cada modelo de
  chat o visión encendido en Quick ocupa una de esas cuatro plazas.
- **Desde la bandeja** (macOS y GNOME), *Perfiles y memoria…* abre una ventana
  con lo mismo en lenguaje sencillo: el mapa de memoria, lo que está en marcha
  con su botón *Detener*, y los perfiles disponibles ordenados por si se pueden
  arrancar ya. Puedes buscarlos y filtrarlos por chat, visión, imagen, vídeo,
  voz o búsqueda. Si un perfil no cabe y MyDGX sabe qué liberar, *Hacer sitio y
  arrancar* detiene ese perfil (o vacía ComfyUI) y luego lo arranca. Desde la
  misma ventana puedes *Parar todos los modelos*, *Vaciar imagen y vídeo*, y
  elegir qué modelos de imagen y vídeo aparecen en el chat.

### Perfiles de imagen y vídeo

Arriba de la lista, en *Imagen y vídeo*, están el **Perfil de imagen** y el
**Perfil de vídeo**. Son perfiles estáticos de ComfyUI: no se editan ni se
borran y no cuentan para el límite de cuatro cargados. Cada uno lista sus
modelos con su tamaño, tiempo por imagen o clip y licencia:

- **Usar** elige el predeterminado que responde como `comfyui-image` o
  `comfyui-video` en el gateway, Open WebUI y el Laboratorio IA. La elección se
  guarda en la base de datos y se mantiene tras reiniciar o apagar el DGX; al
  arrancar ComfyUI, MyDGX lo precarga si cabe en memoria.
- Cada workflow **instalado** también se publica con su propio alias
  (`comfyui-image:…` / `comfyui-video:…`), así puedes usar Ref2VA, LTX, Qwen y
  el resto en el chat sin cambiar el predeterminado. La ficha muestra el alias
  y, si aplica, *Referencia* (dos fotos) o *Imagen→vídeo*.
- **Descargar** baja los archivos fijados de un modelo del catálogo.
- **Liberar memoria** descarga de ComfyUI todos sus modelos.
- **Añadir modelo o LoRA** abre el diálogo para traer un modelo de Hugging Face. También
  se abre desde *Modelos*, en la ficha de un repositorio de imagen o vídeo
  (**Añadir a perfil de imagen o vídeo**) o con el botón de lista de un modelo
  de imagen o vídeo ya descargado. Se elige:
  - un archivo safetensors único del repositorio con SHA-256 publicado; los
    modelos en varios archivos o en formato diffusers no se admiten;
  - la **familia base**: Z-Image, Qwen-Image, MOSS-Image, FLUX 3, LTX-2.5 o
    MiniMax H3. MyDGX la sugiere a partir de `base_model` y las etiquetas del
    repositorio. Se usa el workflow, el codificador de texto y el VAE de esa
    familia, y solo cambia el modelo de difusión. Si la familia no es la del
    modelo original, ComfyUI fallará al cargarlo. Wan 2.2 no sirve de base
    porque usa dos modelos de difusión;
  - el nombre, si es sin censura y, en las familias con programador de pasos,
    los pasos: los turbo usan pocos y un modelo sin destilar suele necesitar
    20-30.

  El archivo se descarga fijado a su revisión y SHA-256 en la caché de Hugging
  Face, aparece en *Modelos* y se enlaza en ComfyUI. Los modelos añadidos llevan
  la etiqueta *Añadido* y se pueden quitar con la papelera si no están en uso:
  se borra su enlace en ComfyUI y la copia sigue en *Modelos*. Ollama no genera
  imágenes ni vídeo en Linux, así que estos modelos solo llegan desde Hugging
  Face.
- **Añadir modelo o LoRA** también instala LoRA. En **Tipo** elige *LoRA*, el
  **modelo base** sobre el que se aplica y la **fuerza** (1 es la normal; bájala
  si deforma la imagen). Sirven como base los modelos del catálogo con un único
  modelo de difusión, incluidos los que ya llevan un LoRA propio: en ese caso se
  aplican los dos. El LoRA debe estar hecho para esa familia; si no, no tendrá
  efecto o dará malos resultados. Cada LoRA aparece como un modelo más del
  perfil, con su alias y las etiquetas *Añadido* y *LoRA*.
- Los modelos y LoRA que añades son tuyos: se guardan solo en la base de datos de
  tu DGX, no forman parte del repositorio de MyDGX y se conservan al actualizar.

### Recetas

Una receta es un perfil medido en un DGX Spark. El catálogo público está en
[mydgx-benchmarks](https://yadox666.github.io/mydgx-benchmarks/#recipes)
(`recipes/recipes.json`). MyDGX ya no publica esa lista. En la página se
muestra con un badge azul *RECIPE*.

- **Buscar recetas** está en dos sitios: como pestaña en *Modelos*, junto a
  *Explorar Hugging Face*, y como botón junto a *Nuevo perfil*. Ambos leen el
  catálogo actual de GitHub, y *Actualizar desde GitHub* lo vuelve a leer en
  el momento.
  Si no hay conexión, muestran la copia incluida en tu versión de MyDGX, si esa copia existe.
- Cada receta tiene categorías con los mismos badges que los modelos: Texto,
  Código, Visión, Embeddings, Imagen, Vídeo y Voz / audio. Los badges de
  arriba filtran la lista por categoría. Las tarjetas de *Perfiles* muestran
  también las categorías de los modelos que contienen, y los mismos badges, a
  la derecha del buscador de perfiles, filtran la lista.
- Cada receta muestra su descripción, sus modelos (cuantización, contexto,
  KV, MTP y si es uncensored) y la memoria medida con todo cargado.
- *Ver detalles* enseña la receta completa en JSON y *Descargar JSON* la
  guarda en tu equipo.
- *Instalar* añade la receta tal cual, con su nombre, y puede poner en cola la
  descarga de los modelos que falten, drafters MTP incluidos. Cada receta se
  instala una sola vez.
- En la pestaña de *Modelos*, *Instalar con modelos* instala la receta y pone
  en cola todos sus modelos de una vez. Si a una receta instalada le faltan
  modelos, la tarjeta lo indica y ofrece *Descargar N modelo(s)*.
- *Duplicar como perfil* crea un perfil normal con el nombre que elijas, que
  puedes editar a tu gusto.

Una receta instalada se edita como cualquier perfil: puedes cambiar sus
parámetros, añadirle modelos o elegir la app que arranca con ella (por ejemplo,
Cyber Harness). Al guardar, la tarjeta muestra *Receta · vN · editada* y la receta
deja de actualizarse sola, para no perder tus cambios. Puede conservar su
nombre `RECIPE · …`, pero los demás nombres que empiezan por `RECIPE` quedan
reservados para las recetas. Si prefieres un perfil sin vínculo con la receta,
usa *Duplicar*.

Cada receta tiene un número de versión (`v1`, `v2`…) y una nota de cambios.
Si publicamos una versión nueva, la tarjeta del perfil y *Buscar recetas*
ofrecen *Actualizar a vN*. La actualización conserva el favorito y el
predeterminado, no vuelve a descargar los modelos que ya tienes y exige apagar
antes el perfil. Si se publica una versión anterior para retirar una con
errores, *Buscar recetas* permite volver a ella. Al arrancar, MyDGX actualiza
las recetas que no estén cargadas ni editadas cuando la copia local trae una
versión más nueva. En una receta editada, *Actualizar a vN* pide confirmación:
sustituye tus cambios de modelos y parámetros, y conserva la app de arranque si
la receta no define otra.

Cuando el catálogo retira una receta (lista `retired`), MyDGX borra al arrancar
su perfil si no está cargado ni editado; los modelos descargados se conservan.
Una receta retirada que hayas editado se queda como perfil normal.

La URL del catálogo se cambia con `MYDGX_RECIPES_URL` y solo se acepta
`raw.githubusercontent.com`. Por defecto apunta a
`yadox666/mydgx-benchmarks`. Si GitHub no responde, MyDGX usa
`config/recipes.json` cuando ese archivo está en la instalación.

#### Recetas de imagen y vídeo

*RECIPE · Image · High Quality* reúne todos los modelos de imagen en un solo
perfil. Al cargarlo, el gateway y el Laboratorio ofrecen `flux3-klein` (FLUX 3
Image Klein, el más versátil) y `qwen-image-turbo` (Qwen-Image 2.1 Turbo, mejor
con texto dentro de la imagen). Se elige el modelo con el campo `model` de
`POST /v1/images/generations`. ComfyUI ejecuta un workflow cada vez, así que
las peticiones a los dos modelos se atienden por turnos.

Cada modelo de ComfyUI de una receta usa el motor y el protocolo `comfyui` y
lleva un bloque `comfyui`:

- `workflow`: un workflow en formato API de ComfyUI, en `config/comfyui`.
  MyDGX escribe el prompt, la semilla, el tamaño y los pasos en los nodos
  titulados `MyDGX Prompt`, `MyDGX Seed`, `MyDGX Size` y `MyDGX Steps`. Solo el
  nodo del prompt es obligatorio; omite `MyDGX Steps` si el modelo tiene una
  secuencia de pasos fija.
- `files`: cada archivo con su `repo` de Hugging Face, `revision`, `filename`,
  la carpeta de ComfyUI en `folder` (`diffusion_models`, `text_encoders`,
  `vae`, `loras`…) y su `sha256`.

*Instalar con modelos* o encender el perfil descarga los archivos en
`ComfyUI/models/<carpeta>`, comprueba cada hash y no deja arrancar mientras
falte alguno. Los repositorios con acceso restringido necesitan `HF_TOKEN` y
haber aceptado las condiciones del modelo en Hugging Face. El benchmark de
imagen ejecuta el workflow de la receta con sus propios pasos. Los modelos
FLUX.1 Schnell y Wan integrados siguen igual.

#### Receta de Privacy Filter

*RECIPE · Privacy · OpenAI Privacy Filter* oculta datos personales en texto:
nombres, direcciones, emails, teléfonos, URLs, fechas, números de cuenta y
secretos. Usa el motor `privacy-filter` y la tarea `redaction`.

La primera vez, *Instalar con modelos* descarga el checkpoint
`openai/privacy-filter` en una revisión fija, comprueba el SHA-256 de cada
archivo y prepara un entorno Python con PyTorch CUDA en
`~/.local/share/mydgx/privacy-filter`. Ese paso tarda unos minutos y deja su
registro en `logs/privacy-filter-install.log`. Al encender el perfil, MyDGX
ejecuta el servicio en `http://127.0.0.1:8190`. Funciona sin conexión, con los
pesos y el tokenizador ya en disco, y sin secretos de MyDGX en su entorno. El watchdog lo relanza igual que a un modelo
llama.cpp. No ocupa ninguno de los cuatro huecos de modelo, así que funciona junto
a cuatro perfiles. En *Modelos*, la tarjeta de `openai/privacy-filter` no usa
*Encender* (que es solo para llama.cpp): muestra *Encender perfil* y arranca la
receta.

El primer arranque puede tardar varios minutos, porque Triton compila los
kernels MoE para la GB10; MyDGX le da hasta 10 minutos. El `ptxas` que trae
Triton no reconoce `sm_121a`, así que MyDGX le pasa el del CUDA 13 del sistema
(`/usr/local/cuda/bin/ptxas`, o el de `CUDA_HOME`) cuando lo tiene. Sin él, el
servicio usa los kernels de PyTorch, más lentos.

Se llama a través del gateway con la clave habitual:

```bash
curl http://DGX:4000/v1/redact \
  -H "Authorization: Bearer $GATEWAY_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"model": "privacy-filter", "input": "Llama a Alicia López al 612 345 678"}'
```

`input` admite un texto o una lista de hasta 64. Cada resultado trae
`redacted_text`, con un marcador distinto por valor (`<PRIVATE_PERSON_1>`,
`<AWS_KEY_1>`, `<CARD_1>`), y `spans` con la
etiqueta y la posición de cada dato. El texto original de cada dato solo se
devuelve con `"include_text": true`. Ni el servicio ni el gateway registran el
texto. El modelo está entrenado sobre todo en inglés: reduce la exposición de
datos, pero no garantiza el anonimato y puede pasar por alto algunos, como
secretos con formatos poco habituales.

### App del perfil

Una app es un directorio con un `start.sh` que acepta `start`, `stop`, `restart`
y `status`, este último con código de salida `0` si está en marcha. MyDGX la
arranca cuando el perfil está listo y la para al detenerlo. Si dos perfiles
cargados usan la misma app, solo se para cuando se detiene el último.

Reiniciar o desplegar MyDGX no para las apps. Con *linger* activo para el
usuario de MyDGX (el despliegue lo activa con `loginctl enable-linger`),
`start.sh start` corre como unidad `mydgx-app-<nombre>.service` del systemd del
usuario, fuera de `mydgx.service`. Al volver, MyDGX la adopta si
`start.sh status` devuelve `0`, así que un modelo que tarda minutos en cargar
sigue en memoria. Sin *linger*, la app se arranca como antes y se reinicia con
MyDGX.

Si la app es la que sirve los endpoints externos del perfil (por ejemplo,
tts-lab con perfiles de protocolo `tts-lab`) y esos endpoints aún no responden,
MyDGX ejecuta antes `start.sh start` y espera hasta 60 s a que respondan. Así el
perfil también se restaura solo tras reiniciar el DGX.

Para añadir una app:

1. Copia la app al DGX como subdirectorio directo de `PROFILE_APPS_ROOT`
   (por defecto el home del usuario de MyDGX), por ejemplo `/home/nvidia/rag-ai`.
2. Su `start.sh` debe pertenecer al usuario de MyDGX y no ser escribible por
   grupo ni por otros: `chmod 755 start.sh`. No se aceptan enlaces simbólicos.
3. Crea su `.env` directamente en el DGX. El despliegue nunca copia archivos
   `.env`.
4. Opcional: limita las apps permitidas con `PROFILE_APPS=rag-ai,otra`.
5. En *Perfiles → Editar*, el desplegable **App del perfil** lista las apps
   válidas. Elige una y guarda.

La app recibe en su entorno `MYDGX_GATEWAY_URL` para usar los modelos del perfil
y **no** recibe los secretos de MyDGX (`HF_TOKEN`, claves API). Su salida se
guarda en `logs/apps/<nombre>.log`. La tarjeta del perfil muestra el estado de la
app y botones para consultar el estado o reiniciarla.

#### App web: alias y puerto

Si la app es web, en el editor del perfil, junto a **App del perfil**, indica:

- **Alias de la app web**: nombre del acceso directo (por defecto, el nombre del
  directorio).
- **Puerto web en 127.0.0.1**: puerto entre 1024 y 65535. Déjalo vacío para quitar
  el acceso web.

El alias y el puerto pertenecen a la app, no al perfil: si dos perfiles usan la
misma app, comparten su configuración. MyDGX rechaza puertos ya ocupados por
MyDGX, el gateway, los servicios configurados, los modelos de cualquier perfil,
los túneles por defecto de la app de la barra de menús, los rangos de Default
(20000-29999) y Quick (30000-39999) u otra app.

`start.sh` recibe además `MYDGX_APP_NAME`, `MYDGX_APP_HOST=127.0.0.1`,
`MYDGX_APP_PORT`, `MYDGX_APP_ALIAS` y `MYDGX_APP_URL`, y **debe escuchar en ese
puerto de localhost**, por ejemplo:

```bash
uvicorn app:app --host "${MYDGX_APP_HOST:-127.0.0.1}" --port "${MYDGX_APP_PORT:-8501}"
```

Si cambias el puerto con la app en marcha, reiníciala para que lo use.

Mientras la app está en marcha:

- **Resumen** muestra un botón con su alias y su puerto junto a *DGX Dashboard*,
  *Open WebUI* y *ComfyUI*. Aparece atenuado si la app aún arranca o no responde
  en su puerto.
- La tarjeta del perfil muestra **Abrir**.
- La app de la barra de menús añade **Abrir <alias> · :<puerto>** en el menú.
  Con túnel SSH, reenvía el mismo número de puerto del Mac (`127.0.0.1:<puerto>`)
  al DGX y lo mantiene abierto, así que el botón de *Resumen* también funciona
  desde el navegador del Mac. El puerto debe estar libre en el Mac.

Para arrancar, detener o reiniciar una app a mano, con o sin perfil cargado, ve a
**Motores → Apps de perfil**. Cada botón ejecuta `start.sh start`, `stop` o
`restart`, y el estado sale de `start.sh status`. Detener pide confirmación.

API: `/api/profiles*`, `GET /api/profile-apps`, `POST /api/profile-apps/{name}/{action}`,
`PUT /api/profile-apps/{name}/web`; las apps web activas están en
`GET /api/overview` (`web_apps`).

## Skills

Catálogo de instrucciones para OpenCode y Claude Code. Cada skill es una carpeta
con `SKILL.md`. Se edita en markdown y se ve convertido a HTML.

- Las categorías sirven para encontrarlos. Los interruptores eligen en qué
  herramienta están al arrancar desde la bandeja.
- **Solo si lo pido** evita que el modelo lo cargue por su cuenta. Los skills
  importados nacen así, y apagados.
- **Importar ZIP** usa un archivo ya descargado. **Importar URL** acepta un
  repositorio de GitHub, un ZIP https o un `SKILL.md`. No se guardan claves.
  Un ZIP puede traer muchos skills, fichas de agente con nombre y descripción,
  o un `DESIGN.md`. La categoría sale de la carpeta y del nombre, y se puede
  cambiar después. Cada importación queda agrupada, con el repositorio y el
  autor cuando el paquete los indica. La búsqueda mira nombre, autor,
  repositorio y categoría; la búsqueda extendida mira también el contenido.
- Al abrir OpenCode o Claude Code, la bandeja enseña los skills de esa
  herramienta agrupados por distribución, autor y categoría. Los marcados se
  copian solo en esa sesión. `default-skills` va en las dos. `opencode` solo
  va a OpenCode y `claude-code` solo a Claude Code. Ninguno se elige.
  En Skills aparecen los primeros, en el grupo Por defecto, con fondo gris.
  En esa página no se editan ni se borran. El listado de la página usa
  `GET /api/coding-skills?shipped=true`; la bandeja no pide esos tres.
- Un alias de proyecto crea `~/opencode/projects/<alias>` o
  `~/claude-code/projects/<alias>` y la sesión arranca ahí. El mismo alias
  reabre ese directorio.
- Si la cabecera de un skill tiene YAML no válido o no trae descripción, su ficha
  lo avisa. MyDGX la corrige en la copia que recibe el agente; el original no cambia.
- La bandeja pide `GET /api/coding-skills/bundle` y escribe el conjunto elegido
  antes de abrir el terminal. Si el panel no responde, reutiliza la última copia.

## Almacenamiento

- Capacidad y uso por partición.
- Distribución real por tipo de dato: modelos de Hugging Face, Ollama, ComfyUI,
  datos de MyDGX y sistema.
- Unidades NVMe con salud SMART: desgaste, temperatura y errores.

## Motores

- Estado de cada runtime: llama.cpp (con las builds disponibles), Ollama, vLLM,
  SGLang, TensorRT-LLM, ComfyUI, Whisper y SearXNG.
- **Activar o desactivar** ComfyUI, Whisper y SearXNG de forma persistente
  (`POST /api/engines/{engine_id}/action`). No se puede desactivar un motor que
  usa un perfil cargado.
- **Modo memoria**:
  - pausa temporalmente servicios opcionales (ComfyUI, Whisper, TTS, Open WebUI,
    SearXNG), descarga los modelos de Ollama y vacía la caché de páginas para
    liberar memoria;
  - opcionalmente detiene también los perfiles;
  - detener **Gateway API** pide confirmación: suele hacer falta para usar los
    modelos por API; si lo paras, los clientes dejan de llegar hasta que lo
    arranques otra vez. El mismo aviso sale si lo marcas en *Liberar
    seleccionados*;
  - *Restaurar* vuelve a arrancar exactamente lo que se paró;
  - no actúa mientras hay una suite de benchmarks o un perfil arrancando.

Que un motor aparezca *activo* significa que su servicio responde. Whisper y
ComfyUI cargan sus modelos bajo demanda en la primera petición, así que pueden
estar activos sin ocupar apenas memoria.

Esa carga bajo demanda no pasa por el control de memoria de los perfiles: un
workflow de ComfyUI puede agotar la memoria aunque cada modelo cupiera al
cargarse. MyDGX vigila la presión de memoria del kernel
(`/proc/pressure/memory`). Si durante 30 s el sistema pasa al menos el 40 % del
tiempo esperando memoria, crea la notificación *Memoria saturada* con los
procesos que más ocupan y un botón **Parar modelos**. El aviso se repite como
mucho cada 15 minutos. En ese estado MyDGX Tray muestra *Spark saturado
(memoria)* en lugar de *No conectado*, porque el equipo sigue respondiendo por
SSH.

## Laboratorio IA

Pruebas interactivas de imagen, audio (ASR y TTS), vídeo, visión, embeddings y
reranking con los modelos disponibles. Los resultados se guardan como artefactos
descargables. Las mismas capacidades se exponen a Open WebUI como servidor de
herramientas. Ver [Laboratorio IA](laboratorio-ia.md).

## Configuración

- Tema día/noche y tamaño de letra.
- **Clave de acceso MyDGX**: se guarda solo en `sessionStorage` del navegador y se
  envía como `X-MyDGX-Key`.
- Estado de las integraciones: token de Hugging Face, actualizaciones y control de
  servicios.
- **Gateway**: activación, escucha (localhost recomendado), puerto, timeout,
  tamaño máximo de petición, búsqueda web (SearXNG, activada por defecto) y
  modelos publicados. La búsqueda se aplica al guardar. Los cambios de host,
  puerto o activación requieren reiniciar MyDGX.

## Sistema

La pestaña **Health Center** evalúa de forma continua temperatura, memoria
disponible, Linux PSI, swap, disco, reloj/potencia GPU y fallos de modelos. Al
abrirla añade servicios, compatibilidad de PyTorch con CUDA/SM121, NVIDIA
Docker/CDI, errores de reserva del KV cache de vLLM y eventos NVIDIA Xid, OOM y
térmicos del journal del kernel del arranque actual. Con un perfil Privacy
Filter instalado, también avisa si no hay un `ptxas` de CUDA con `sm_121a` o si
el último arranque tuvo que dejar los kernels de Triton por los de PyTorch.

Bajo los hallazgos, **Comprobaciones** agrupa por GPU, memoria,
almacenamiento, kernel, runtimes, servicios e inferencia el valor observado de
cada regla junto a su umbral, así que un sistema sano también muestra lo que se
ha medido. La memoria avisa con MemAvailable por debajo del 10 %, PSI some ≥10 %,
PSI full ≥1 % o más de 8 GiB de swap. Pasa a crítico con menos de 4 GiB
disponibles o PSI full ≥5 %. Así, un modelo grande cargado en los 128 GB
compartidos no se marca como problema.

La detección de baja potencia exige al menos tres muestras consecutivas de los
últimos cinco minutos con utilización alta, potencia baja y reloj ≤800 MHz. Los
Xid de hardware, driver o firmware son críticos; los normalmente causados por
una aplicación son advertencias. Los OOM del host se distinguen de límites de
memoria de un contenedor. Los fallos de arranque de modelos cuentan durante 24
horas.

Cada hallazgo muestra severidad, confianza, evidencia, fuente y una acción
recomendada. Si un colector obligatorio falla, el encabezado indica
*Diagnóstico parcial* y la fila de cobertura señala cuál; los hallazgos que
dependen de él se conservan en lugar de darse por resueltos. El panel se
reevalúa cada minuto mientras está abierto; el sondeo de PyTorch se reutiliza
durante diez minutos salvo al pulsar *Volver a evaluar*.
La insignia de la cabecera, junto a las notificaciones, resume el estado: verde
si todo está sano, naranja con advertencias y roja con problemas críticos. Al
pulsarla se abre el Health Center. Una evaluación completa se repite en segundo
plano cada cinco minutos aunque el panel esté cerrado.
Los hallazgos importantes llegan además a *Notificaciones* como un único aviso
resumido. Los críticos se notifican al momento; las advertencias, si siguen
activas dos minutos. Cada hallazgo vuelve a avisar solo si empeora o si
reaparece pasadas seis horas. La memoria saturada, los fallos al cargar modelos y
un llama.cpp demasiado antiguo no se duplican, porque ya tienen su propia
notificación. El aviso incluye un botón para abrir el Health Center (o Sistema,
si hay que actualizar llama.cpp).
Las apariciones, cambios de severidad y resoluciones se registran en *Logs*; las
resoluciones permanecen visibles siete días. Una lectura que el equipo no puede
obtener se muestra como desconocida, nunca como cero. Leer el journal depende de
los permisos del usuario que ejecuta MyDGX.

**Informe redactado** descarga JSON sin logs crudos, hostname, identificadores
de red ni credenciales. Contiene plataforma no identificativa, estado de los
colectores y solo las líneas coincidentes ya redactadas. Revísalo igualmente
antes de compartirlo.

Las reglas DGX específicas están inspiradas en
[spark-doctor](https://github.com/joeynyc/spark-doctor) (MIT), adaptadas al
muestreo continuo y a los perfiles de MyDGX.

La pestaña **Plataforma** mantiene:

- Identidad del equipo (NVIDIA, ASUS, HP, Lenovo, Dell o genérico).
- *Readiness*: requisitos obligatorios, avisos con instrucciones de corrección y
  opcionales.
- Plataforma y sistema operativo.
- Integridad de kernel, DKMS, paquetes NVIDIA y llama.cpp. Comprobar y reparar
  sigue en esta pestaña y requiere `ENABLE_SYSTEM_UPDATES=true` y la
  confirmación `REPARAR MYDGX`.
- **Motor llama.cpp**: si Health Center detecta que el binario no reconoce un
  GGUF reciente (tokenizador o arquitectura desconocidos), avisa y propone
  actualizar. La actualización es manual desde esta tarjeta (progreso incluido);
  no marca el modelo como defectuoso. Requiere `ENABLE_SYSTEM_UPDATES=true` y la
  confirmación `ACTUALIZAR LLAMA`.
- **vLLM gestionado**: en Perfiles, motor `vllm` + runtime *Gestionado (Docker)*.
  MyDGX arranca un contenedor con la receta (`config/vllm-recipes.json`: Cyber-Frost
  NVFP4, Cyber-Frost NVFP4 + DFlash2, Qwen4 NVFP4, Nemotron NVFP4…), lo publica en
  el gateway y atribuye CPU/GPU/RAM al perfil. Detener el perfil detiene el
  contenedor. Los pesos se pueden instalar antes desde **Modelos → Hugging Face**
  (snapshot safetensors; en Cyber-Frost también se encola el companion DFlash2) o
  dejar que el contenedor los baje al arrancar. Sigue siendo posible usar un
  endpoint externo si ya tienes vLLM en marcha.
- Servicios administrados. Arrancar, parar o reiniciar requiere
  `ENABLE_SERVICE_CONTROL=true` y confirmación.

La pestaña **Componentes**, después de Health Center, instala o actualiza lo que
esta versión de MyDGX trae fijado: Open WebUI, SearXNG, Docling, ComfyUI,
Whisper, TTS, Hashcat, TensorFold, tool-eval-bench, FAITH y **Skills de ejemplo**. Esa última
copia `opencode`, `claude-code` y `default-skills` tal cual a
`~/opencode/.opencode/skills` y `~/claude-code/.claude/skills`. No los añade al
catálogo ni a la bandeja. Sustituye una copia anterior de esas carpetas y pide
la frase `INSTALAR EXAMPLE-SKILLS`.

La pestaña **Actualizaciones**, después de Componentes, reúne:

- Paquetes APT, con cinco tarjetas (total, seguridad, kernel, NVIDIA/CUDA,
  contenedores). Instalarlos requiere `ENABLE_SYSTEM_UPDATES=true` y la
  confirmación `ACTUALIZAR MYDGX`.
- Firmware: lo pendiente en fwupd (EC, UEFI, SSD…) y el estado de la ConnectX-7
  en su propia caja. MyDGX lo revisa cada 6 horas y avisa en Notificaciones
  cuando aparece una versión nueva. Instalar exige `ENABLE_FIRMWARE_UPDATES=true`,
  confirmación y que no haya trabajos en curso; MyDGX no reinicia el equipo por
  su cuenta. La ConnectX-7 la actualiza el servicio de NVIDIA al arrancar, solo
  con un cable QSFP conectado. El estado OTA de NVIDIA se consulta en DGX
  Dashboard.
- **Versiones instaladas** (driver, CUDA, kernel y runtimes): caja cerrada con
  chevron, el texto «Cerrada. Pulsa para ver driver, CUDA, kernel y el resto.» y
  el recuento a la derecha. Recargar el navegador deja esta pestaña si estabas
  en ella.

### Copia de seguridad

La pestaña *Copia de seguridad* de *Sistema* crea un archivo
`mydgx-backup-AAAAMMDDTHHMMSSZ.tar.gz` y lo descarga en el navegador. Contiene
una copia coherente de la base de datos (perfiles, recetas instaladas,
benchmarks, métricas, notificaciones y auditoría), la carpeta `config`, los
archivos de estado `data/*.json` y los datos de Open WebUI (usuarios, chats y
adjuntos, sin su caché), junto con un `manifest.json` que lista su contenido.

#### Vault de modelos (volumen extraíble)

Además del `.tar.gz` de configuración, la misma pestaña ofrece un **vault de
modelos**: monta un disco grande (USB/Thunderbolt/NAS en `/media`, `/mnt` o
`/run/media`), elige repositorios Hugging Face instalados y confirma con
`COPIAR MODELOS`. MyDGX escribe `{montaje}/mydgx-model-vault/` con:

- `huggingface/hub/models--…` (layout de caché HF, una carpeta por modelo, con los ficheros que en disco son enlaces al almacén común, la carpeta `dflash2/` si viene dentro y el repo aparte del drafter o del `mmproj` si está instalado)
- `configs/` (perfiles relacionados, ajustes, especialidades, pins y recetas vLLM)
- `manifest.json` y `README.txt`

Restaurar vuelve a dejar esos modelos y su configuración como en la copia: perfiles, ajustes, especialidades y pins de los repos restaurados. Si la copia se interrumpe, la caché que ya había no se borra.

En otro Spark: monta el mismo volumen y confirma `RESTAURAR MODELOS`. No copia
secretos ni `.env`. La operación corre como trabajo (`model.vault.export` /
`model.vault.import`) y exige espacio libre suficiente.

Por defecto no incluye secretos: deja fuera `.env` y cualquier archivo `*.env`
(los `*.env.example` sí entran). Si marcas *Incluir secretos cifrados* y eliges
una frase de paso de al menos 12 caracteres, la copia añade `secrets.enc` con el
`.env` de MyDGX, los `*.env` de `config` y los de los motores de
`~/.local/share/mydgx` (Open WebUI, ComfyUI…), cifrados con AES-256-GCM y una
clave derivada con scrypt. MyDGX no guarda la frase de paso: sin ella, los
secretos no se pueden recuperar. Nunca entran `litellm.generated.json`, los
modelos, los entornos de los motores ni los logs. Las copias quedan también en
`data/backups` del DGX, con permisos `0600`, hasta que las borres desde la
lista. Antes de crearla, MyDGX comprueba que haya al menos el doble del tamaño
de la base de datos libre en disco.

#### Recuperar MyDGX desde una copia

Tras un desastre, una reinstalación o en un DGX nuevo, clona o despliega
MyDGX, copia el archivo al equipo y, desde la carpeta de MyDGX y con su usuario
(no como root):

```bash
./start.sh --recover mydgx-backup-AAAAMMDDTHHMMSSZ.tar.gz --check   # valida, no cambia nada
./start.sh --recover mydgx-backup-AAAAMMDDTHHMMSSZ.tar.gz
```

Si falta el entorno de Python, `--recover` ejecuta antes `setup`. La
recuperación:

1. Valida la copia sin tocar el sistema: solo admite rutas bajo `mydgx/`, sin
   enlaces ni `..`, exige un manifiesto `mydgx-backup-v1` y comprueba la base de
   datos con `PRAGMA integrity_check`.
2. Muestra un resumen (fecha, equipo de origen, perfiles, benchmarks, archivos
   y secretos) y, si hay secretos, pide la frase de paso y la verifica.
3. Pide que escribas `RESTAURAR` (`RESTORE` con el shell en inglés). Sin
   terminal, se confirma con `--confirm RESTORE-MYDGX-BACKUP` y la frase de
   paso con `--passphrase-file RUTA`.
4. Para MyDGX y sus servicios, y guarda el estado actual en `data/backups`
   como otra copia marcada *Antes de restaurar* (con los secretos cifrados con
   la misma frase de paso). Para deshacer, recupera esa copia.
5. Sustituye la base de datos (borrando su `-wal` y `-shm`), los
   `data/*.json`, los datos de Open WebUI y los secretos. De `config` solo
   añade los archivos que falten: los que trae MyDGX conservan la versión
   instalada para que una copia antigua no revierta recetas ni workflows.
6. Arranca MyDGX, espera a que responda y lista lo pendiente: motores que
   había en el origen y no están instalados (con su `scripts/install-*.sh`),
   perfiles cuyo modelo no está en disco y, si faltan, los servicios systemd.

Opciones: `--skip-secrets` restaura sin los secretos y deja el `.env` actual;
`--no-start` no arranca MyDGX al terminar.

## Logs

Diagnóstico persistente. Arriba, cinco cifras: notificaciones, eventos de las
últimas 24 h, warnings, errores y retención. Debajo, **Notificaciones** (título
fuera de la caja) y, separado, **Logs**, filtrable por nivel, categoría y texto,
con paginación. Los secretos y cabeceras de autorización se redactan antes de
guardarse. La auditoría (`GET /api/audit`) registra cada acción con su resultado.
