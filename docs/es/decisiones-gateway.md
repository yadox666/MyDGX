# Decisiones de diseño del gateway

Esta página recoge las reglas del gateway de modelos en `127.0.0.1:4000` que no
se deducen solo del código. Cambiar cualquiera de ellas es una decisión de
seguridad, no una refactorización. Cómo se conectan los clientes está en
[Clientes del gateway](gateway-clientes.md).

## 1. El gateway solo reenvía alias publicados

Una petición llega a un backend solo cuando su campo `model` nombra un alias que
publica un perfil cargado, el asistente administrado, ComfyUI o los servicios
residentes de Whisper y TTS. Cualquier otro nombre recibe `404 model_not_found` y
no se reenvía nada. `GET /v1/models` se construye con los registros de MyDGX
sobre lo que está cargado, nunca preguntando a un runtime qué tiene.

El motivo es Ollama: carga bajo demanda cualquier modelo instalado. Si el gateway
reenviara nombres desconocidos, o devolviera la lista de modelos del propio
Ollama, cualquier cliente podría hacer que el Spark cargara un modelo que no cabe
junto al perfil activo y lo sacara de memoria. Por eso el gateway expone una
superficie estrictamente más estrecha que los runtimes que tiene detrás: el
subconjunto que se cargó a propósito.

**Cualquier cambio que reenvíe un nombre no reconocido, o que haga de proxy de la
lista de modelos de un runtime en una ruta de inferencia, reabre ese riesgo.** Los
`RoutingContainmentTests` de `backend/test_gateway_ops.py` protegen esta regla en
todos los endpoints con nombre de modelo.

El paso directo `/upstream/{alias}/...`, solo para administración, es la
excepción deliberada: llega al servidor propio de un modelo publicado para
depurar y exige la clave del gateway incluso desde localhost cuando hay una
configurada.

Los alias son únicos sin distinguir mayúsculas. Una petición a `Qwen` llega al
alias `qwen`, y las respuestas y las métricas usan la grafía publicada. Si dos fuentes publican el mismo alias, sirve la primera y la
otra queda oculta. El conflicto se escribe una vez en el log del gateway y
aparece en `alias_conflicts` de `GET /running`; renombra uno de los alias para
publicar los dos.

## 2. Los backends solo escuchan en loopback

Los perfiles llama.cpp, Ollama, LiteLLM, Whisper y TTS escuchan en `127.0.0.1`,
así que el gateway es la única entrada desde la red. La restricción sigue lo que
un cliente puede provocar, no en qué runtime se confía: un runtime que carga
modelos bajo demanda nunca debe ser accesible sin pasar por la regla 1.

## 3. Autenticación en el gateway y en el panel

En localhost no hace falta clave. Para escuchar en la red, el gateway exige
`GATEWAY_API_KEY` y el panel exige `MYDGX_DASHBOARD_PASSWORD` o `MYDGX_API_KEY`.
Ambos se protegen a la vez porque una clave solo en la inferencia no serviría de
nada si cualquiera en la red pudiera cargar o detener perfiles con la API de
gestión.

El gateway comprueba la clave del cliente y después construye una petición nueva
para el backend. El `Authorization`, el `x-api-key` y las cookies del cliente
nunca se reenvían.

## 4. La clave de enrutado incluye la tarea

Cada alias tiene una tarea (`chat`, `embeddings`, `image-generation`, `asr`,
`tts`, `video-generation`, `reranking`, `redaction`) y cada endpoint solo acepta
algunas. Una petición al endpoint equivocado se rechaza con
`400 capability_not_supported` antes de reenviar nada: algunos runtimes aceptan
una petición de chat contra un modelo de imagen y nunca responden. El error
nombra en `message` el endpoint que sirve el modelo y los enumera todos en
`supported_endpoints`:

```json
{
  "error": {
    "message": "El modelo 'embedder' no admite este endpoint; usa /v1/embeddings",
    "code": "capability_not_supported",
    "supported_endpoints": ["/v1/embeddings"]
  }
}
```

`/v1/models` sigue listando todos los alias con su `task`: el gateway no sabe qué
tipo de cliente pregunta, así que ocultar modelos por tarea los escondería
precisamente al cliente que los quiere.

## 5. La salud se comprueba solo para el modelo pedido

Una petición con nombre solo sondea el backend que va a usar; el resultado se
guarda 5 segundos si está sano y 2 si no. Un backend que deja de responder no
retrasa las peticiones a otros modelos. `GET /v1/models`, `/running` y
`/metrics` siguen sondeando todas las rutas. Las rutas de Anthropic Messages y
Responses también, porque la configuración de LiteLLM se construye con todos los
modelos de chat sanos.
