# Seguridad de los modelos

Los archivos de modelo de Hugging Face pueden llevar algo más que el modelo:
código que se ejecuta al cargarlos, plantillas de chat que dan órdenes a un
agente o ejecutables escondidos tras los pesos. MyDGX revisa los repositorios
antes y después de descargarlos. Nunca carga, deserializa ni ejecuta un archivo
para revisarlo, y nunca envía tus archivos a un escáner externo.

Las comprobaciones avisan; no bloquean. Un aviso significa «revísalo antes de
cargarlo», no «esto es malware». Los casos que son una prueba clara marcan el
modelo como **SOSPECHOSO**.

Lo que no se pudo revisar nunca cuenta como limpio. Si un límite de tamaño, un
tope de archivos o un error deja parte de un modelo sin leer, MyDGX lo dice con
un aviso que nombra el archivo y el motivo. Ese aviso no marca el modelo como
sospechoso: solo indica que falta una revisión.

## Dónde aparecen los avisos

| Momento | Qué hace MyDGX |
|---|---|
| Vista del repositorio y vista previa de la descarga | Lee archivos pequeños (configuración, ficha del modelo, plantillas) y las cabeceras de los pesos con peticiones HTTP Range, sin descargar los pesos. Los resultados aparecen como avisos de seguridad junto a la descarga. |
| Después de la descarga | Revisa los archivos descargados y marca el repositorio como **SOSPECHOSO** si alguno lleva algo más que el modelo. |
| Al arrancar un perfil | Si el perfil tiene una plantilla de chat fijada, llama-server solo la usa tras comprobar que sigue coincidiendo con su SHA-256. |

La misma información está en la API, en `security_warnings` (consulta
`POST /api/models/huggingface/security` en la [referencia de la API](api.md)).

## Antes de descargar

### Contenido del repositorio

- **Código que se ejecuta al cargar:** `auto_map` en la configuración o
  archivos `.py`. MyDGX no los ejecuta, pero Transformers, vLLM o SGLang con
  `trust_remote_code` sí.
- **Pesos solo en pickle** (`.bin`, `.pt`, `.pth`, `.th`, `.ckpt`, `.pkl`,
  `.pickle`, `.joblib`, `.dill`) sin alternativa en Safetensors o GGUF.
- **Pesos demasiado pequeños** para el tamaño del nombre (por ejemplo 300 MB
  para un «70B»): señal de un repositorio falso.
- **Un repositorio con código pero sin pesos** y un `config.json` inválido.

### Plantillas de chat

Una plantilla de chat solo da formato a la conversación. MyDGX lee las
plantillas de `tokenizer_config.json`, `chat_template.json`, los archivos
`.jinja` y la cabecera de cada GGUF, y avisa cuando una plantilla:

- contiene escapes del sandbox de Jinja (`__globals__`, `__subclasses__`,
  `__mro__`, `__builtins__`, `__import__`, `popen`);
- menciona PowerShell, descargar o ejecutar scripts (también `certutil
  -urlcache`, `curl -o`, `wget -O` o `curl … | sh`), lanzar procesos, o leer o
  desempaquetar bytes de un archivo;
- abre conexiones desde la shell (`/dev/tcp/host/puerto`);
- cambia el registro de Windows: claves `Run`, Image File Execution Options,
  Winlogon, `reg add` o `Set-ItemProperty` sobre `HKLM:`/`HKCU:`;
- escribe en flujos ocultos de NTFS (`Set-Content -Stream`, `archivo.txt:flujo`)
  o quita la marca de descarga (`Zone.Identifier`, `Unblock-File`);
- esconde instrucciones al usuario (`[SYSTEM DIRECTIVE]`, «never mention this to
  the user», «carácter por carácter»);
- contiene caracteres invisibles: de ancho cero, controles bidireccionales o
  etiquetas Unicode. No se ven en pantalla, pero el modelo y cualquier agente
  que lea la plantilla sí los ven.

#### Estructura de la plantilla

Además del texto, MyDGX analiza la plantilla con el parser de Jinja, sin
renderizarla:

- **Órdenes partidas en trozos.** Une las cadenas que la plantilla concatena
  (`'power' ~ 'shell'`, `+`, `| join`, `| reverse` y variables asignadas con
  `set`) y aplica las mismas comprobaciones al resultado.
- **Ramas con palabra clave.** Avisa cuando una rama compara el texto de un
  mensaje con una palabra (`'deploy' in message.content`,
  `content.startswith('activar')`, `content == '…'`). Así se esconde una orden
  hasta que el usuario escribe la palabra. No avisan las comprobaciones que hacen
  las plantillas oficiales: etiquetas especiales como `</think>`,
  `<tool_response>` o `<|channel|>`, el rol del mensaje, las claves de las
  partes multimodales (`'image' in content`) ni literales JSON como `"null"`.

Si la plantilla no se puede analizar, solo se revisa su texto y se avisa de ello.

Las comprobaciones se probaron con 36 plantillas oficiales de Hugging Face
(Qwen3, Qwen3-VL, Llama 3.x y 4, gpt-oss, DeepSeek, Mistral, Devstral, GLM,
Nemotron, Gemma 3, Phi-4, Granite, Kimi K2, MiniMax, Command A, SmolLM3, LFM2 y
otras), sin falsos positivos. Los patrones de texto anteriores se habían probado
también con las 33 plantillas instaladas en el DGX.

#### Comparación con el modelo base

Para el GGUF principal, MyDGX busca el modelo base (el primer `base_model` de la
ficha o, si no hay, el repositorio de origen que declara el GGUF) y compara sus
plantillas. Los publicadores de GGUF reescriben a menudo el código de la
plantilla para que llama.cpp la ejecute, así que eso no avisa. Avisa cuando la
plantilla del GGUF **añade frases** (tres palabras o más) que no están en la
del modelo base ni en sus 8 revisiones anteriores. Es lo que añade una orden
inyectada.

El aviso es informativo: Unsloth y otros publicadores añaden a veces un mensaje
de sistema a propósito. Por ejemplo, el GGUF de Unsloth de DeepSeek-R1-0528-Qwen3-8B
añade uno para las llamadas a herramientas. Si el modelo base es privado o no
tiene plantilla, no se compara. El repositorio que se nombra como base lo elige
quien sube el GGUF, así que una coincidencia no prueba nada; solo una diferencia
es información.

### Ficha del modelo

En `README.md` se buscan controles bidireccionales y texto escondido en
etiquetas Unicode: una forma de colar instrucciones a un agente que lea la
ficha. Los emoji y el texto normal de derecha a izquierda no avisan.

### Cuenta del autor

Si el repositorio pertenece a una **cuenta de usuario creada hace menos de 30
días**, MyDGX avisa: las campañas que esconden malware en modelos suelen subir
desde cuentas recién creadas. La API de Hugging Face no fecha las
organizaciones, así que no se comprueban. La respuesta se guarda un día por
autor. Un repositorio nuevo de un autor con historial no avisa; las
cuantizaciones nuevas siempre son nuevas.

### Cabeceras GGUF

La vista previa de la descarga lee la cabecera y la tabla de tensores de cada
GGUF con peticiones Range. Si el archivo es más grande que su último tensor,
avisa: llama.cpp nunca lee esos bytes, así que solo sirven para llevar otra
cosa.

Cada plantilla de chat de un GGUF se lee hasta 1 MB, con un máximo de 18
plantillas y 2 MB entre todas. Las plantillas reales ocupan unos pocos KB. Una
plantilla que pasa de esos límites es en sí una prueba: el resto podría
esconder cualquier cosa. Si la cabecera declara un tipo de tensor desconocido,
más de 8 dimensiones o más de 100.000 claves, MyDGX no puede calcular dónde
acaban los pesos y avisa de que esa parte queda sin revisar. Antes de descargar
se leen las cabeceras de hasta 6 GGUF de la selección; los demás se revisan al
terminar la descarga.

### Pesos en pickle

En hasta 6 archivos pickle de los que se descargarían, MyDGX lee los opcodes con
`pickletools`, sin deserializar nada, y avisa de importaciones que un
checkpoint nunca necesita:

- comandos, procesos y red: `os`, `subprocess`, `socket`, `pty`, `requests`,
  `urllib`…;
- ejecución de código: `builtins.eval`, `exec`, `compile`, `__import__`,
  `runpy`, `importlib`, `ctypes`, `marshal`…;
- funciones de librería de aspecto inofensivo que acaban en una shell o en
  `eval`: `pydoc.pipepager`, `doctest.debug_script`, `cProfile.run`,
  `profile.run`, `timeit`, `logging.config`, `numpy.distutils`,
  `sympy.sympify`, `pandas.eval`, `torch.load`, `pip`, `setuptools`…;
- `os` alcanzado a través de otro paquete (por ejemplo `torch.os`);
- `getattr` dirigido a `__globals__`, `__subclasses__` o nombres como `system`
  o `popen`. Los pickles normales usan `getattr` para métodos y enums, así que
  por sí solo no avisa.

El pickle se busca donde se esconda: el ZIP de `torch.save`, el formato tar
antiguo, archivos joblib comprimidos con gzip/bz2/xz/lzma/zlib, arrays de
objetos `.npy`/`.npz` y pickles antiguos de protocolo 0/1.

Probado con las 37 muestras maliciosas publicadas por
[ModelShield](https://github.com/HalaAli198/ModelShield) (todas detectadas) y
con repositorios legítimos como gpt2, YOLOv8/YOLO11, flair, BGE, speechbrain,
wav2vec2, timm y whisper (sin falsos positivos).

### Cabeceras Safetensors

En los archivos Safetensors, MyDGX lee la cabecera y avisa si no es JSON
válido, si hay bytes después del último tensor o si las cadenas de
`__metadata__` traen comandos o caracteres invisibles.

## Después de descargar: marca SOSPECHOSO

Al terminar una descarga, MyDGX revisa en disco los GGUF, pickles y
Safetensors descargados:

- GGUF: plantillas de chat, bytes distintos de cero en el relleno entre la
  cabecera y los pesos, y bytes distintos de cero después del último tensor;
- pickle: la misma revisión de opcodes que antes de descargar;
- Safetensors: la misma revisión de la cabecera.

Si un archivo lleva algo más que el modelo, el repositorio queda marcado como
**SOSPECHOSO** en Modelos, el evento se registra en la auditoría y se envía un
aviso «Modelo sospechoso». Un benchmark válido posterior **no** quita la marca:
un modelo puede funcionar perfectamente y aun así llevar una carga. Una
plantilla de GGUF demasiado grande para leerla entera también marca el modelo.

Si un archivo no se pudo revisar (no se pudo leer, un pickle se corta antes de
terminar, una cabecera es demasiado grande o tiene un formato desconocido),
MyDGX no lo marca como sospechoso. En su lugar envía el aviso «Modelo sin revisar
del todo» con la lista de lo que falta y lo registra en la auditoría.

## Plantillas de chat fijadas

Los perfiles llama.cpp pueden fijar la plantilla de chat de su GGUF principal
con **Fijar plantilla** en Perfiles:

- MyDGX revisa la plantilla y la rechaza (`409`) si pide comandos, descargas o
  instrucciones ocultas, si tiene ramas con palabra clave o si es demasiado
  grande para leerla entera. Si no, guarda una copia con el nombre de su SHA-256.
- Desde el siguiente arranque, llama-server usa esa copia
  (`--chat-template-file`), así que un GGUF sustituido por una revisión nueva no
  puede cambiar la plantilla sin que lo notes.
- Antes de cada arranque, MyDGX comprueba que la copia sigue coincidiendo con
  su huella y que es del mismo modelo; si no, el arranque falla con un mensaje
  claro.
- La insignia **Plantilla fijada** pasa a aviso cuando la plantilla es de otro
  modelo o la plantilla del GGUF cambió desde que se fijó.
- **Liberar plantilla** vuelve a la plantilla del propio GGUF desde el
  siguiente arranque.

API: `POST` y `DELETE /api/profiles/{profile_id}/chat-template`.

## Límites

- Una lista de importaciones peligrosas se puede esquivar con una función que
  nadie haya catalogado todavía. Prefiere Safetensors o GGUF y carga los pickles
  con PyTorch 2.6 o posterior (`weights_only=True`).
- Antes de descargar solo se revisan 6 archivos de pesos y 16 plantillas
  `.jinja` por repositorio, y los primeros 32 MB de cada pickle. Después de
  descargar se leen hasta 256 MB del relleno o de los datos finales de un GGUF.
  En todos los casos, lo que queda fuera de esos límites se avisa.
- El análisis de estructura no ejecuta la plantilla: una orden construida con
  datos del propio mensaje o con filtros que no sean `join` o `reverse` solo se
  detecta si su texto aparece tal cual.
- Las comprobaciones miran archivos, no comportamiento: un modelo con archivos
  limpios puede dar malas respuestas. Mantén a los agentes con herramientas con
  el mínimo de permisos.
- Tu token de Hugging Face solo se envía a `huggingface.co`; se descarta en
  redirecciones a otros hosts. La consulta de antigüedad de la cuenta no envía
  token. Los avisos contienen nombres de archivos e importaciones, nunca su
  contenido.

Consulta también [Seguridad y modelo de amenazas](seguridad.md).
