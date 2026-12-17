# Referencias de personaje y continuidad de vídeo en Open WebUI

Guía práctica para crear una ficha de personaje, usarla en imágenes y extender un plano con los modelos visuales de MyDGX.

Si aún no tienes los modelos, abre **Modelos opcionales** en el perfil de imagen o vídeo de MyDGX y sigue los [pasos de instalación](configuracion.md#continuar-una-escena-en-open-webui). Los workflows vienen con MyDGX y los pesos se descargan solo cuando los pides.

## Elige el flujo según lo que quieras controlar

- **Mantener una cara o retocar una imagen por turnos:** Qwen-Image 2.1 Uncensored Omni. Adjunta hasta tres fotos para empezar o sigue editando la última imagen del chat sin volver a adjuntarla.
- **Sacar una referencia de personaje de un vídeo:** el mismo Qwen-Image Omni, con un MP4 o WebM adjunto. Open WebUI toma el primer fotograma decodificable y Qwen devuelve una imagen.
- **Empezar un vídeo desde una imagen concreta:** LTX-2.5 Distilled para probar el movimiento; MiniMax H3 · 10Eros-Max v1.0 como alternativa. Adjunta el fotograma que quieres animar, no la ficha entera.
- **Crear un plano nuevo a partir de varias fotos de personaje:** MiniMax H3 · **Continuar escena**, en un chat nuevo y sin adjuntar vídeo. Las fotos guían la identidad y el vestuario, no fijan el primer fotograma.
- **Extender un plano que ya existe:** MiniMax H3 · **Continuar escena**, con el clip anterior en el chat o con un vídeo adjunto. Usa las fotos de la ficha si necesitas reforzar la identidad.
- **Cambiar de lugar, plano o ángulo deliberadamente:** empieza en un chat nuevo con las mismas fotos y sin el vídeo anterior. Si necesitas una composición precisa, crea primero el nuevo fotograma y anímalo. El modo de continuación intentaría conservar el plano anterior.

## 1. Crea la ficha de personaje

Una **ficha de referencia de personaje** (*character reference sheet* o *model sheet*) reúne imágenes coherentes de la misma persona. Si incluye varias vistas alrededor del personaje, también se conoce como *turnaround*. Para MyDGX basta empezar con **un frontal, un tres cuartos y un cuerpo entero**.

### Ficha de cuatro vistas en un mensaje

1. Selecciona **Qwen-Image 2.1 Uncensored Omni** (1–3 fotos), **Ideogram 4.6** o **Ideogram 4.6 · Skin Texture** (1 foto). Skin Texture añade textura de piel a la ficha; si notas que el rostro cambia, repítela con Ideogram 4.6 normal.
2. Adjunta las fotos al mismo mensaje. En Omni, pon primero la foto principal y usa las otras para mostrar la misma persona desde otros ángulos. La ficha no toma fotos de turnos anteriores.
3. Envía `--ficha-personaje`, `--reference-sheet` o `--character-sheet`. Si quieres especificar apariencia, vestuario o expresión, añade `personaje: …` o `character: …`. Ejemplo: `--ficha-personaje personaje: La misma persona con la misma ropa y una sonrisa leve.`

MyDGX pide una sola imagen de **1536 × 864 (16:9)** con frontal, perfil hacia la izquierda, tres cuartos hacia la derecha y espalda. Usa fondo gris continuo y pies visibles. La ficha usa su propio prompt aunque el prompter esté activo; si escribes `--prompter` junto al comando de ficha, se ignora. No cambia la resolución guardada del modelo. Revisa el parecido y recorta las vistas aprobadas como imágenes separadas. Para animar, adjunta **una sola vista**, no la ficha completa.

### Ficha de seis paneles con primeros planos

Con los mismos modelos y fotos, envía `--ficha-personaje-6b` o `--reference-sheet-6b`. También admite `personaje: …`. MyDGX pide una imagen cuadrada de **1280 × 1280** dividida en seis paneles con fondo gris y separaciones blancas finas. Arriba van de cuerpo entero el frontal, el perfil hacia la izquierda y la espalda. Abajo van los primeros planos de esos tres ángulos, de la cabeza a medio pecho. Úsala cuando necesites ver bien la cara, el pelo o el peinado por detrás. No incluye la vista de tres cuartos; si la necesitas, usa la ficha de cuatro vistas.

### Alternativa: generar las vistas por separado

Guarda cada toma como archivo independiente, preferiblemente en PNG, JPEG o WebP. Usa un fondo neutro y luz suave. Mantén los rasgos, el pelo, las proporciones y el vestuario entre tomas. Evita collages, filtros de belleza, sombras que oculten la cara y grandes angulares. Para el plano entero, describe la ropa, el calzado y las proporciones que el retrato frontal no muestra.

Si ya tienes un frontal de referencia, empieza en el segundo prompt. Si no, genera el primero con **Z-Image-Turbo** para iterar rápido o con **Qwen-Image Omni**. Para las otras dos tomas, selecciona **Qwen-Image Omni** y adjunta **el mismo retrato frontal en cada mensaje**.

### Prompts listos para copiar

**Retrato frontal — imagen base, sin adjunto**

> Retrato fotográfico de referencia de [descripción de la persona adulta: forma del rostro, piel, ojos, pelo y rasgos distintivos], con [vestuario]. Encuadre de cabeza y hombros, cara de frente, mirada a cámara y expresión neutra. Pelo apartado del rostro para que se vean bien los rasgos. Luz de estudio suave y uniforme, fondo gris liso y textura natural de la piel. Una sola persona, sin texto ni retoque de belleza.

**Retrato en tres cuartos — adjunta el frontal**

> Crea una fotografía de la misma persona de la imagen adjunta. Gira la cabeza unos 45 grados hacia la izquierda, manteniendo ambos ojos visibles. Conserva la forma del rostro, la nariz, los labios, la mandíbula, la línea del pelo y los rasgos distintivos. Mantén el peinado, la ropa, la expresión, la luz y el fondo. Cambia únicamente el ángulo de la cabeza.

**Cuerpo entero — vuelve a adjuntar el frontal**

> Fotografía de cuerpo entero de la misma persona de la imagen adjunta, de pie y de frente, con postura relajada y brazos ligeramente separados del cuerpo. Encuadra desde la cabeza hasta los zapatos, sin recortes. Mantén el rostro y el peinado de la referencia. Proporciones: [altura aparente y complexión]. Vestuario completo: [parte superior, parte inferior, calzado y accesorios]. Luz suave y uniforme, fondo gris liso, cámara a la altura de la cintura y sin distorsión de gran angular.

Compara la mandíbula, la nariz y la línea del pelo antes de guardar la ficha. Si una toma cambia esos rasgos, regénérala desde el frontal. Guarda las fotos aprobadas como referencias maestras; **no las vayas sustituyendo por fotogramas de clips sucesivos**, porque los cambios de identidad pueden acumularse.

## 2. Usa la ficha en Open WebUI

### Selecciona el modelo en el sitio correcto

Abre un chat en **Open WebUI** y usa el selector de modelos de la parte superior. Busca **MiniMax H3 · Continuar escena** o `minimax-h3-continue`. En MyDGX → **Perfiles**, activa **MiniMax H3 · 10Eros-Max Ref2VA**, que es el modelo base. La opción **Continuar escena** dentro de Ref2VA tiene su propio engranaje para ajustar la salida. Si el modelo no aparece en Open WebUI, recarga la página y comprueba los [requisitos del perfil y del codificador oficial](configuracion.md#continuar-una-escena-en-open-webui).

Elige el nombre concreto del modelo si quieres repetir un flujo. Los alias genéricos `comfyui-image` y `comfyui-video` siguen el perfil principal seleccionado en MyDGX y pueden apuntar a otro modelo más adelante.

El selector de Open WebUI muestra los modelos de imagen y vídeo marcados **En uso** en MyDGX → **Perfiles**. **Continuar escena** aparece cuando su perfil base, **Ref2VA**, está en uso y el encoder oficial está instalado. Los alias genéricos se ocultan si ya existe la opción con nombre propio. Si acabas de cambiar los perfiles, refresca la lista. Los modelos ocultos siguen disponibles para los chats que ya los usan y para los clientes del gateway.

Al arrancar un perfil nuevo, MyDGX puede lanzar sus benchmarks automáticos. Mientras miden, ComfyUI, la voz y Whisper se detienen y en el selector solo quedan los modelos de texto. Espera a que terminen (MyDGX → **Benchmarks**) y recarga Open WebUI. No elijas el perfil del prompter como modelo de chat: es un modelo de texto, así que responde con un prompt reescrito y no genera ninguna imagen.

### Inicia el plano

- **Desde la ficha:** en un chat nuevo con **Continuar escena**, adjunta hasta tres fotos del personaje y describe el primer plano. No adjuntes un vídeo si quieres que el modelo componga el inicio desde cero.
- **Desde un fotograma diseñado:** adjunta esa imagen a **LTX-2.5 Distilled** o a un perfil H3 de imagen a vídeo. Pide la acción posterior a la pose de la foto. Una vez generado el clip, puedes cambiar a **Continuar escena** en el mismo chat y adjuntar la ficha si quieres reforzar la identidad.
- **Desde un clip existente:** en **Continuar escena**, adjunta un **MP4 o WebM** con el botón de archivos de Open WebUI; máximo **64 MiB** por defecto y al menos alrededor de **un segundo**. Puedes adjuntar también las fotos de identidad. Describe qué pasa después del final del clip. El vídeo adjunto tiene prioridad sobre el vídeo anterior del chat. No se descargan vídeos a partir de enlaces.

**Ejemplo de apertura desde la ficha**

> Un plano medio continuo de la persona de las referencias, con la misma chaqueta. Camina despacio por una calle mojada de noche. La cámara la sigue desde atrás a velocidad constante. Luz cálida de farolas, lluvia suave y sonido ambiente de la calle. Sin cortes.

### Crea una imagen de referencia desde un vídeo

Selecciona **Qwen-Image 2.1 Uncensored Omni** y adjunta un solo **MP4 o WebM** de hasta **64 MiB**, sin foto adicional. Pide la imagen que quieres, por ejemplo: «Crea un retrato frontal de la persona del vídeo. Conserva el rostro, el pelo y los rasgos distintivos. Fondo neutro y luz suave».

Open WebUI extrae en el DGX el **primer fotograma decodificable** y lo envía a Qwen como si hubieras adjuntado una foto. No usa la mitad del clip, no analiza el vídeo entero y no busca una cara. Si el vídeo abre en negro o la persona no se ve bien, recorta el inicio o adjunta directamente el fotograma que prefieras. Qwen puede variar el parecido al cambiar la pose o el encuadre. Guarda el retrato que apruebes y, para generar las otras vistas de la ficha, adjunta ese retrato, no el vídeo original. Esto no cambia cómo **Continuar escena** usa el final del clip.

### Retoca la última imagen con Qwen Omni

1. Selecciona **Qwen-Image 2.1 Uncensored Omni**. Empieza desde texto o adjunta **1–3 fotos**. Pon primero la imagen principal: su proporción orienta el lienzo. Indica qué tomar de las otras fotos.
2. Para retocar el resultado, sigue en la misma rama y escribe sin adjuntar nada: `--raw Cambia solo el color de la chaqueta a azul oscuro. Mantén la cara, la luz y el fondo`. Qwen usa su **última imagen de esa rama** como base, incluso si Open WebUI la guardó como archivo. No vuelve a mezclar las fotos iniciales. Si la imagen guardada no se puede abrir, el gateway detiene el render y te pide volver a adjuntarla.
3. Si una edición no te convence, regenera ese turno o adjunta la imagen aprobada para sustituir la base. Para empezar desde cero, abre un chat nuevo. Si el historial se recorta o la imagen anterior no se reutiliza, vuelve a adjuntarla.

Son ediciones guiadas por texto, no por una máscara: el modelo puede cambiar algún detalle fuera de lo pedido. Para volver a las referencias maestras, adjúntalas otra vez.

### Continúa el plano

Espera a que aparezca el vídeo y escribe el siguiente paso en **la misma conversación y en la rama que contiene el clip elegido**. No vuelvas a adjuntar las fotos ni el clip si quieres seguir usando los mismos. Si cambias una foto, adjunta el **conjunto completo** que debe quedar vigente: el último grupo de fotos sustituye al anterior.

> She slows down and looks back over her right shoulder without stopping. Keep the same coat, lighting, framing and camera movement. One continuous shot, no cuts.

MyDGX extrae los últimos **22 fotogramas a 24 fps** (unos **0,9 segundos**) y el audio de ese tramo, si existe. Ese fragmento guía el movimiento y el estado visual inicial. Con los valores originales, cada respuesta devuelve **5,17 segundos nuevos**. El vídeo no repite el tramo de guía ni se une automáticamente a los clips anteriores. Si quieres un vídeo único, descarga los segmentos aprobados y móntalos en ese orden.

### Qué conserva el chat y qué no

- **Open WebUI conserva el historial**, pero cada modelo solo usa lo que recibe y admite. Los modelos de chat de texto o visión pueden usar mensajes anteriores dentro de su contexto; eso no significa que puedan ver un vídeo que se reproduce en la interfaz.
- **Continuar escena usa la instrucción actual**, el último grupo de fotos disponible y el último clip compatible de esa rama, salvo que adjuntes otro. No vuelve a leer los prompts antiguos para recuperar detalles. Repite los detalles importantes que no se ven en las fotos ni en el final del clip.
- **Qwen Omni usa las fotos nuevas o su última imagen de la rama**, por separado. No usa los vídeos o las imágenes de otros modelos como historial automático.
- **Los perfiles de vídeo que animan un fotograma inicial** (LTX-2.5, MiniMax H3 de imagen a vídeo) usan la foto que adjuntes. Si no adjuntas ninguna, parten de lo último visual de la rama. Si es un vídeo, empiezan en su **último fotograma**, de modo que «continúa» sigue donde acabó el clip. Si es una imagen dibujada o una foto que adjuntaste antes, parten de esa imagen. La respuesta indica qué ha usado. Escribe `--texto` al principio del mensaje para generar solo desde el texto. Solo pasa un fotograma: el movimiento, el audio y las fotos de identidad no se conservan. Para eso usa **Continuar escena**.
- **Los otros perfiles de imagen de ComfyUI** suelen usar la instrucción y los adjuntos compatibles del mensaje actual. No heredan automáticamente la continuidad al seleccionar otro modelo.
- Si Open WebUI resume o recorta un chat largo, las referencias pueden dejar de llegar al modelo aunque aún se vean en pantalla. **Vuelve a adjuntar las fotos o el vídeo** si notas que ya no los usa. Para empezar otro plano conservando al personaje pero no el estado del anterior, abre un chat nuevo y adjunta solo la ficha.

### Encadena imágenes y vídeo con `--script`

En un **chat nuevo y no temporal** de Open WebUI, selecciona cualquier modelo de la conexión local MyDGX. Adjunta hasta **tres fotos** PNG, JPEG o WebP al mismo mensaje que empieza por `--script`. Pega, por ejemplo:

```text
--script Calle lluviosa

--prompt1 Crea un plano medio del personaje con un abrigo rojo bajo una farola.
--prompt2 Cambia solo el abrigo a azul oscuro. Mantén el rostro, el encuadre y la luz.
--prompt3 Empieza desde esta imagen. El personaje camina despacio hacia la cámara.
--prompt4 Continúa el mismo plano. El personaje se detiene y mira a la izquierda.
```

El gateway valida el guion completo y, si todo está listo, lo ejecuta en segundo plano. No tienes que cambiar de modelo ni añadir sintaxis a las fotos: **Qwen-Image Omni** crea la primera imagen con las referencias y edita su resultado en el paso 2, **MiniMax H3 10Eros** anima esa imagen en el paso 3, y **H3 · Continuar escena** usa el final de ese clip y las fotos originales en el paso 4. Los perfiles correspondientes y el encoder de Continuar escena deben estar instalados. Se aplican los ajustes de generación de cada perfil; el guion no pasa por la mejora automática de prompts.

- **Preparar un borrador:** envía solo `--script Título` con las fotos, añade después `--prompt1`, `--prompt2`, etc. (también `--prompt 1`) y envía `--script run`. Hay un proyecto actual por chat, con hasta ocho pasos consecutivos.
- **Aclarar un paso:** si no se puede inferir la intención, reenvía ese número con `image`, `video` o `continue` antes de la descripción. `video` después de una imagen anima esa imagen; `continue` requiere que el paso anterior sea de vídeo.
- **Revisar:** `--script status` muestra el progreso; `--script show 2` abre el resultado del paso 2 en el chat. Los clips se generan por separado; no se montan automáticamente.
- **Iterar o reanudar:** `--script run 2` ejecuta hasta el paso 2 inclusive. `--script cancel` detiene la cola después del render en curso. `--script retry` retoma un fallo desde el primer paso pendiente. Reenviar un prompt con cambios conserva los resultados anteriores a ese paso e invalida ese resultado y los siguientes; luego usa `--script run`.

El proyecto y sus archivos se guardan en el DGX y se consultan desde el mismo chat; no dependen de que Open WebUI mantenga todo el historial en el contexto. Este flujo es útil si ya sabes qué quieres encadenar. Si necesitas aprobar cada imagen o corregir el parecido antes de animarla, ejecuta por tramos y usa `--script show N` entre ellos.

## 3. Escribe y mejora los prompts

Para una **edición con foto**, escribe **qué cambia y qué no**. Ejemplo: «Cambia únicamente el ángulo a tres cuartos. Conserva cara, pelo, ropa y luz». No repitas una descripción facial que contradiga la imagen.

Para **animar una foto**, describe la acción después del primer fotograma. Ejemplo: «Mantén el encuadre. La persona parpadea, gira ligeramente la cabeza y sonríe. Cámara fija, sin cortes». Pide una acción sencilla que quepa en unos cinco segundos.

Para **continuar un vídeo**, empieza por el movimiento nuevo y añade solo lo que deba mantenerse: personaje, ropa, dirección del movimiento, cámara, fondo, luz o sonido. Evita volver a describir la pose inicial o pedir una transición a otro lugar dentro del mismo plano. Los perfiles H3 tienen ejemplos en inglés; si una indicación en español no se interpreta bien, prueba una versión corta en inglés.

**Enhance prompt** es opcional; no controla el uso de fotos o vídeos:

- **Actívalo** cuando tienes una idea breve y quieres que el filtro la convierta en una instrucción más concreta de acción, cámara o luz.
- **Desactívalo** cuando ya tienes un prompt preciso, haces una comparación entre modelos, o detectas que el filtro añade cambios que no pediste. Puedes hacerlo en **Configuración → Gateway** de MyDGX o desconectar el filtro del chat desde el menú **+** de Open WebUI.
- **Para un solo mensaje:** `--raw` evita la mejora. `--enhance`, `--prompter` y `--mejora` la fuerzan desde el gateway, aunque la función esté desactivada en Open WebUI o esté apagada la mejora automática en el gateway. Van al principio del prompt. Con la función activa verás «Enhancing prompt…» y el prompt reescrito encima del resultado. Si no lo está, el gateway escribe «Mejorando el prompt…» en cuanto empieza y añade el prompt reescrito encima de la imagen o el vídeo. Si falla el formato, el gateway vuelve a pedir la mejora con un formato más simple; si no recibe un prompt utilizable, no inicia el render.
- **Qué modelo escribe el prompt:** MyDGX elige entre los modelos de texto que ya están cargados; no arranca ninguno. Para **Qwen-Image Omni y Turbo**, si tienes cargado el prompt enhancer oficial de Qwen-Image 2.1 (por ejemplo, el perfil `prompter` con `qwen3.5_9b_qwen_image_2.1_pe_t2i_heretic`), se usa ese primero. Escribe descripciones fotográficas largas y razona antes de contestar, así que puede tardar de 30 s a un minuto más. Solo escribe para Qwen-Image: el vídeo, los demás modelos de imagen y `--traduce` siguen usando el resto de modelos de texto. El perfil de texto a imagen se usa cuando generas desde texto y también escribe las ediciones de Omni con foto mientras no tengas cargada la variante `i2i`, que está entrenada para editar y pasa delante en cuanto la cargas. Los pasos para instalarlo están en la [configuración del prompter](configuracion.md#gateway).
- **Fotos y prompter:** si adjuntas fotos, el modelo que escribe solo las ve cuando su perfil está cargado como **visión**, con su mmproj. Un modelo de texto sin visión, como el Qwen3.8-27B de RAGKit, sabe que hay una referencia, pero no la ve; en ese caso describe con palabras lo que debe cambiar y lo que debe conservarse. Las fotos no salen del DGX.
- **Si el prompter rechaza la petición:** MyDGX la reintenta con el mismo texto en otro modelo de texto local cargado y, al final, con el asistente local (`llama3.2:3b` por defecto, en Ollama). Si todos la rechazan, verás «El modelo del prompter rechazó la solicitud. No se generó contenido.» y no se inicia el render. Los modelos con la censura de origen, como Qwen3.8-27B, y el asistente pueden rechazar prompts adultos. Para esos prompts, carga un modelo de texto sin censura en Perfiles (para Qwen-Image, el prompt enhancer *heretic*) o usa `--raw`. No hay reintento si fijas un modelo concreto del prompter o si el proveedor bloquea la petición.
- **Para traducir sin generar:** escribe `--translate` o `--traduce` seguido del texto. El prompter detecta español o inglés y traduce al otro idioma en el mismo chat.
- **Para ver los comandos y elegir modelo:** envía `-ayuda` o `--help`. La guía explica los adjuntos y la continuidad de cada workflow sin llamar al modelo.
- Compara con un cambio cada vez: mismo modelo, misma referencia y misma acción, primero con mejora y después sin ella. Si el texto mejorado altera la cara, el vestuario o el encuadre, vuelve al prompt corto.

En un chat nuevo, **Sugerencias** muestra ejemplos de MyDGX para el modelo seleccionado. Selecciona uno para editarlo y adjunta los archivos que indica antes de enviar.

## 4. Modelos visuales: para qué sirve cada uno

Estas recomendaciones se refieren a los **workflows de MyDGX**. Otras versiones de los mismos modelos pueden aceptar entradas diferentes.

### Imagen

- **Qwen-Image 2.1 Uncensored Omni:** primera opción para **editar conservando identidad**. Adjunta hasta tres fotos o un vídeo del que se extraerá un fotograma. Sin adjuntos, retoca su última imagen en la misma rama o genera desde texto si aún no hay imagen.
- **Ideogram 4.6:** para **carteles, portadas y packaging**, o para editar una composición adjunta. Una imagen por mensaje; escribe el texto que debe aparecer entre comillas y comprueba el resultado.
- **Ideogram 4.6 · Skin Texture:** para **retratos con textura natural de piel**, desde texto o editando una foto adjunta. Con foto, el adaptador va más suave (0,5 en lugar de 0,65) para conservar el parecido. También admite `--reference-sheet`. Si la cara se aleja de la referencia, compara con Ideogram 4.6 normal.
- **Z-Image-Turbo:** para **probar caras, composiciones y titulares cortos rápidamente**, desde texto. No uses este perfil para pasar una foto de referencia.
- **Qwen-Image 2.1 Turbo:** para **imágenes nuevas desde texto con más detalle**. El perfil Turbo no admite adjuntos de imagen; para editar, elige Omni.
- **FLUX 3 Image Klein:** para **explorar estilos, iluminación y dirección artística** desde texto. El flujo de MyDGX no lo usa como editor con foto de referencia.
- **MOSS-Image SFT:** para **maquetas con mucho texto, pizarras e infografías**. Indica el contenido y la jerarquía de cada bloque; revisa la ortografía en el resultado. Genera desde texto.
- **MOSS-Image NSFW Uncensored:** variante para **retrato fotográfico adulto desde texto**. Puede servir para crear una imagen base, no para reutilizar una cara adjunta.
- **FLUX.1 Schnell FP8:** para **bocetos rápidos de composición** desde texto. No es la opción para tipografía precisa ni para editar una referencia en este chat.

Para instalar **Skin Texture**, ve a **Perfiles → Imagen → Modelos opcionales**, pulsa **Descargar** y luego **Usar**. Aparece con su propio nombre sin cambiar el modelo principal si ya hay uno instalado. Si tienes Ideogram 4.6, se reutilizan la base INT8, el codificador y el VAE; solo se descarga el [adaptador público](https://huggingface.co/rdg0409/ideogram-4.6-dev-skin-texture-lora) de 212 MB. En una instalación nueva necesitas acceso a la [base no comercial](https://huggingface.co/ideogram-ai/Ideogram-4.6-dev-Comfy).

**Desde texto**, describe el encuadre y la luz, por ejemplo `--raw Close-up portrait of an adult by a window, natural freckles, soft side light, relaxed expression`. MyDGX añade `skntxtr`; el perfil usa fuerza **0,65**, **12 pasos** y no aplica el Magic Prompt interno de Ideogram.

**Con una foto**, adjunta una sola imagen y escribe qué cambia y qué se conserva, por ejemplo `--raw Keep the face, hair and lighting. Add natural pores and fine skin texture`. Se usa el editor de Ideogram 4.6 con el adaptador a **0,5**, también con `skntxtr` y sin Magic Prompt. El autor entrenó el adaptador solo para generar desde texto, así que revisa el parecido; si la cara cambia, compara con Ideogram 4.6 normal y la misma foto. No reutiliza automáticamente imágenes anteriores del chat: adjunta la foto en cada edición. `--raw` también evita el prompter de MyDGX para ese turno. Para aislar el efecto del LoRA en ComfyUI, compara la fuerza **0** y **0,65** en el mismo grafo, con la misma semilla, prompt y resolución; comparar directamente con Ideogram normal también cambia el Magic Prompt.

### Vídeo

- **LTX-2.5 Distilled:** primera opción para **animar una foto y probar movimiento con audio**. Una imagen inicial; pide una acción y, si hace falta, un movimiento de cámara.
- **MiniMax H3 · 10Eros-Max v1.0:** alternativa H3 turbo para **texto a vídeo o animar una imagen inicial**. Describe escena, acción, cámara y sonido. No es un flujo de ficha con tres fotos.
- **MiniMax H3 · 10Eros-Max Ref2VA:** para **componer un plano nuevo con dos funciones distintas**: primera foto, persona y vestuario (`<Picture 1>`); segunda foto, lugar (`<Picture 2>`). No acepta un MP4. Con fotos usa el codificador oficial de MiniMax H3, el mismo de **Continuar escena**, porque el codificador sin censura falla al leer imágenes; sin fotos sigue usando el codificador sin censura. Si el oficial no está instalado, MyDGX te pide instalarlo desde la ficha de Ref2VA. Con fotos, los prompts explícitos pueden seguirse con menos fidelidad que desde texto.
- **MiniMax H3 · Extreme Realism LoRA:** para probar **un acabado más realista en un plano concreto**, desde texto o una imagen inicial. Reserva este flujo más lento para encuadres ya decididos; no acepta un vídeo de referencia.
- **MiniMax H3 · Natural Facial Motion:** para **primeros planos, diálogo, parpadeos y cambios de mirada**. Escribe el plano desde cero o adjunta una sola imagen inicial. No necesita palabras de activación, no admite vídeo de referencia ni retoma el último clip del chat.
- **MiniMax H3 · Continuar escena:** para **mantener un plano entre clips o partir de un vídeo existente**. Hasta tres fotos de identidad; un vídeo adjunto como origen si lo necesitas. No es el flujo para fijar simultáneamente un primer y un último fotograma.
- **Wan 2.1 T2V 1.3B:** para **bocetos de movimiento desde texto**, sin referencias ni audio. **Wan 2.2 T2V A14B** también es de texto a vídeo en el catálogo, con un perfil más pesado y sin audio; selecciónalo solo si está instalado y aparece en Open WebUI.

Para instalar **Natural Facial Motion**, solicita acceso en el [repositorio del autor](https://huggingface.co/SOLRICKS/Natural-Facial-Motion-MiniMax-H3). La aprobación es manual: no basta con aceptar las condiciones, y hasta que el autor apruebe la solicitud la descarga falla con «Repositorio restringido». Una vez aprobado, usa el token de lectura de esa cuenta en la configuración de Hugging Face de MyDGX. Ve a **Perfiles → Vídeo → Modelos opcionales → Natural Facial Motion → Descargar** y pulsa **Usar** cuando termine. Aparecerá con su propio nombre en Open WebUI sin sustituir el modelo principal si ya hay uno instalado. La descarga verifica el SHA‑256 del adaptador v1; si ya tienes la base FL2VA, el codificador y los VAE de Extreme Realism, solo baja el adaptador (596 MB). No se carga el LoRA de Extreme Realism ni se aplica este adaptador al checkpoint 10Eros Turbo. Consulta las condiciones de acceso del autor y la [licencia de H3](https://huggingface.co/MiniMaxAI/MiniMax-H3/blob/main/LICENSE).

Para una comparación práctica, usa la misma imagen, el mismo prompt con `--raw` y la misma resolución y duración en Natural Facial Motion y Extreme Realism. Fíjate en si el parpadeo, la mirada y las cejas acompañan la acción sin cambiar el rostro. Los perfiles usan LoRA distintos; esta prueba compara resultados de usuario, no aísla el efecto del adaptador frente a la base sin LoRA.

## 5. Tamaño de imagen y duración máxima por clip

Estos son los tamaños y duraciones **originales** de los workflows de MyDGX en Open WebUI. Para cambiarlos, ve a **Perfiles → modelo de imagen o vídeo → ⚙ Configuración de generación**. Elige la resolución y, para vídeo, la duración. Los valores se guardan por modelo y se aplican al siguiente render, sin reiniciar ni editar el chat. **Restaurar valores originales** devuelve el comportamiento anterior. Pedir «4K» o «10 segundos» en el prompt no cambia el archivo.

- **Imagen:** elige un lienzo cuadrado de **768, 1024 o 1536 px** por lado, o **1344 × 768** horizontal y **768 × 1344** vertical. En Qwen Omni e Ideogram, con una foto adjunta se conserva aproximadamente su proporción; la resolución elegida sirve como objetivo de área, no como recorte.
- **Vídeo:** cada modelo ofrece ajustes para su propio workflow. En **H3** puedes elegir **7,29 s a 960 × 544** o **1280 × 736 a 5,17 s**. La resolución alta y la duración larga no se combinan. Los flujos de imagen a vídeo que detectan una foto vertical intercambian el ancho y el alto. Para iterar rápido, conserva los valores originales o reduce un ajuste; los presets altos pueden tardar varios minutos en un DGX Spark.
- **Continuar escena** tiene su propio engranaje. Sus ajustes no modifican el Ref2VA normal. Usa el tamaño elegido también para preparar el tramo de referencia; para evitar un cambio de encuadre, mantén la misma resolución a lo largo de un plano.

Los tamaños siguientes no son máximos teóricos. Otros workflows de ComfyUI pueden ofrecer valores diferentes.

### Imagen: tamaño de salida y fotos adjuntas

- **1024 × 1024 px desde texto:** Z-Image-Turbo, Qwen-Image 2.1 Turbo, Qwen-Image 2.1 Uncensored Omni, Ideogram 4.6 y Skin Texture, FLUX 3 Image Klein, FLUX.1 Schnell FP8 y las dos variantes MOSS-Image (SFT y NSFW Uncensored).
- **Qwen-Image 2.1 Uncensored Omni con foto:** genera alrededor de **1 megapíxel**; conserva aproximadamente la proporción de la primera foto, dentro del rango de 1:4 a 4:1, y ajusta cada lado a múltiplos de 32 px. Ejemplos: **1024 × 1024** para una foto cuadrada, **1376 × 768** para 16:9 y **768 × 1376** para 9:16. Acepta hasta tres fotos que comparten un máximo de **64 MiB** por defecto, o un solo vídeo del que se extrae el primer fotograma, no ambos.
- **Ideogram 4.6 y Skin Texture con foto:** conserva aproximadamente el ancho y alto de la referencia y ajusta los lados a múltiplos de 32 px. No reduce la salida a 1024 × 1024 ni fija un máximo propio de píxeles en el workflow. Una foto muy grande cuesta más memoria y puede fallar; para editar, empieza con una referencia de **alrededor de 1 megapíxel**.
- **Adjuntos de imagen:** usa **PNG, JPEG o WebP**. El límite de MyDGX es **64 MiB por archivo** por defecto; en **Continuar escena**, los **64 MiB se reparten entre las hasta tres fotos**. Open WebUI o el proxy pueden imponer un límite menor. El peso permitido no garantiza que una imagen enorme se pueda procesar.

### Vídeo: resolución y duración por generación

La duración indicada es la del archivo de vídeo (fotogramas ÷ fps), no el tiempo que tarda el DGX en renderizarlo. Estos son los valores originales y las ampliaciones de cada perfil:

- **MiniMax H3 · 10Eros-Max v1.0, 10Eros-Max Ref2VA, Extreme Realism LoRA y Natural Facial Motion:** **960 × 544 px**, **124 fotogramas a 24 fps = 5,17 s**, con audio. En el flujo con imagen, si el alto de la referencia principal supera el ancho en más del 10 %, MyDGX usa un lienzo vertical de **544 × 960 px**.
- **MiniMax H3 · Continuar escena:** **960 × 544 px** horizontales, **124 fotogramas a 24 fps = 5,17 s nuevos** por respuesta, con audio. El solape que guía la transición no se repite en el archivo. Verificado en los archivos de prueba original y de continuación.
- **LTX-2.5 Distilled:** **1280 × 704 px**, **121 fotogramas a 24 fps = 5,04 s** con audio. Con una foto inicial vertical, **704 × 1280 px**. En Perfiles puedes subir a **6,04 s** o a **1536 × 832 px**, por separado.
- **Wan 2.1 T2V 1.3B:** **832 × 480 px**, **33 fotogramas a 24 fps = 1,38 s**, sin audio ni foto adjunta. Puedes subir a **3,38 s** o a **960 × 544 px**, por separado.
- **Wan 2.2 T2V A14B** (si está instalado): **1280 × 704 px**, **81 fotogramas a 16 fps = 5,06 s**, sin audio ni foto adjunta. Puedes subir a **6,06 s** o bajar a **960 × 544 px** para una prueba más ligera.

### Vídeo adjunto: límites distintos de la salida

- **Qwen Omni y H3 Continuar escena** admiten **un MP4 o WebM de hasta 64 MiB** por turno con los valores por defecto. No hay un máximo fijo de segundos para el archivo de entrada: importa el peso, la resolución decodificable y el tramo que usa el workflow.
- **Qwen Omni** solo usa el primer fotograma decodificable. Admite hasta **16 777 216 píxeles** de entrada por fotograma y reduce el fotograma extraído a un máximo de **1024 px por lado**, manteniendo la proporción y sin ampliar los vídeos pequeños.
- **H3 Continuar escena** necesita un vídeo de **aproximadamente un segundo o más**, con duración registrada. El decodificador limita la entrada a **4 194 304 píxeles por fotograma**: **1080p** es una opción segura de tamaño; **4K UHD** supera el límite. Solo se usan los últimos **22 fotogramas a 24 fps**, ajustados a la resolución elegida en Perfiles (**960 × 544 px** de forma predeterminada).

Para obtener, por ejemplo, **unos 15 segundos** en H3, genera un clip inicial y **dos continuaciones**, y une los tres segmentos aprobados en un editor. No salen como un único vídeo desde el chat.

## 6. Cuándo usar continuidad y cómo revisar el resultado

- **Úsala** si el personaje sigue en el mismo entorno y quieres prolongar el gesto, la trayectoria o el movimiento de cámara. Mantén una ficha fija y aprueba cada segmento antes de encadenarlo.
- **No la uses como sustituto de un corte** si quieres otra localización, una cámara completamente distinta o una elipsis. Para eso suele ser mejor un plano nuevo y el montaje posterior.
- **Revisa el empalme**: compara el final del clip anterior y el inicio del nuevo. Mira dirección y velocidad del movimiento, cara, pelo, accesorios, fondo, luz y encuadre. Si falla, repite el tramo desde el último clip aprobado, no desde el clip que ya perdió la identidad.
- **Revisa el audio por separado**. El final del clip puede guiar el sonido, pero cada segmento genera su propio audio. No cuentes con que complete una frase, mantenga la misma voz o prolongue la música sin cortes. Para una pista continua, móntala aparte.
- **Si falla el archivo de origen**, reexporta a un MP4 o WebM con duración registrada y al menos un segundo de vídeo. Si la que falla es la identidad, recupera el frontal y las otras fotos maestras antes de seguir encadenando.
