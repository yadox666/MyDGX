# Cyber Harness: manual de combinaciones de perfiles

Cuántos perfiles de modelo tienes cargados en el Spark cambia cómo se comporta
el **cyber harness**: qué rol de agente corre en qué modelo, cuánto trabajo va
en paralelo y si una carga que no es de ciberseguridad (por ejemplo, un stack
RAG) puede compartir el equipo. Este manual explica las combinaciones de 3, 2 y
1 perfiles y el efecto de cada una en el harness.

## Las piezas

### Los tres niveles cyber

| Nivel | Modelo | Contexto | Memoria | Para qué sirve |
|-------|--------|----------|---------|----------------|
| **big** | Cyber‑Tiel 35B (Q6) + filtro de privacidad | 262K | ~54 GB | El modelo principal de razonamiento. Planificación, orquestación, análisis a fondo y diseño de PoC. También es el nivel **predeterminado y de respaldo** de todos los roles. |
| **medium** | BugHunter v8 (35B‑A3B, Q4) | 131K | ~25 GB | Ejecutor rápido. Mucho trabajo de «ejecutar y comprobar». |
| **small** | DeepSeek 9B | 131K | ~14 GB | Tareas ligeras y baratas. Reconocimiento e informes. |

Cada perfil ocupa **una plaza de carga**. El límite es de **4 plazas** y la
memoria utilizable es de **~120,5 GB** (124,6 GB en total menos una reserva de
4 GB). La protección real es la comprobación de que cada perfil cabe en
memoria; el límite de plazas solo es un techo.

### Cómo asigna el harness los roles a los niveles

| Rol del agente | Nivel asignado |
|----------------|----------------|
| Planificación / descomposición / control principal | **big** (predeterminado) |
| Razonamiento a fondo / diseño de PoC / razonamiento de pentest | **big** (predeterminado) |
| Worker (ejecutar y comprobar) | **medium** |
| Repetición de pruebas de hallazgos | **medium** |
| OSINT / reconocimiento | **small** |
| Redacción de informes | **small** |

### La regla de respaldo (importante)

Si el nivel asignado a un agente **no está cargado**, el harness no falla:
**pasa al nivel predeterminado (big)**. En la práctica, la llamada devuelve
«model not loaded», el harness la redirige a big y se abre un circuit breaker
para ese nivel durante un breve periodo de espera (~5 min). Así, las llamadas
siguientes van directamente a big en lugar de reintentar un modelo que no
responde. Cuando el nivel vuelve a cargarse, se reincorpora automáticamente en
cuanto vence el breaker.

**Consecuencia:** el harness sigue funcionando con *los niveles que haya*
cargados, siempre que **big sea uno de ellos**. big es el mínimo. Si big no está
cargado, los roles de planificación y orquestación no tienen adónde pasar y el
harness no puede llevar un caso.

---

## 3 perfiles activos: todos los niveles

**Combinación:** big + medium + small (~93 GB, 3 de 4 plazas, ~27 GB libres).
No queda sitio para un perfil RAG ni para otro que no sea cyber.

**Úsala cuando:** estés trabajando un caso y quieras el máximo rendimiento, con
todo el Spark dedicado a ciberseguridad.

**Efecto en el harness:**
- Cada rol corre en su modelo ideal.
- El worker se descarga en medium, y el reconocimiento y los informes en small,
  así que corren **en paralelo con** big en vez de esperar detrás de él.
- big queda libre para la planificación y el razonamiento difícil.
- Es el modo más rápido de principio a fin para una investigación en curso.

**Contrapartida:** no puede haber cargado a la vez un RAG ni otra carga que no
sea cyber.

---

## 2 perfiles activos: niveles parciales

Con dos plazas eliges qué especialización mantener. Los roles restantes pasan a
big.

### big + medium
~79 GB. Planificación y razonamiento en big; el worker y la repetición de
pruebas en medium. El OSINT y la redacción de informes **pasan a big**.
**Úsala cuando:** haya mucha ejecución (mucho «ejecutar y comprobar») y poco
reconocimiento o informes. Mantienes un worker rápido sin pagar por el modelo
small.

### big + small
~68 GB. Planificación y razonamiento en big; reconocimiento e informes en small.
El worker y la repetición de pruebas **pasan a big**.
**Úsala cuando:** estés en fases con mucho OSINT, reconocimiento o informes, y
quieras reconocimiento e informes baratos y en paralelo, con poco volumen de
worker para que quepa en big.

### big + un perfil que no es cyber (p. ej. RAG)
~106 GB para big más un stack RAG de ~52 GB. Todos los roles cyber **se
concentran en big** por el respaldo (medium y small no están cargados).
**Úsala cuando:** necesites una carga de documentos o RAG cargada a la vez que el
harness. El harness sigue funcionando por completo, pero como configuración de
**un solo modelo**: todo corre en Cyber‑Tiel, sin descargar trabajo en otros
modelos, así que va más lento con mucha carga.

### medium + small (sin big): evítala
Los roles de planificación y orquestación usan big por defecto, que no está
cargado, y no tienen adónde pasar. El harness no puede orquestar un caso. Solo
sirve para llamadas directas a la API de esos dos modelos, no para usar el
harness.

---

## 1 perfil activo: un solo modelo

### Solo big
~54 GB, con ~66 GB libres (suficiente para cargar después un perfil que no sea
cyber). **Todo el harness corre en Cyber‑Tiel**: cada rol asignado pasa a big.
Todo funciona; no hay descarga de trabajo en otros modelos, así que las fases
pesadas van en serie en un solo modelo.
**Úsala cuando:** hagas trabajo a fondo y concentrado, tengas poca memoria o
quieras la configuración de un solo modelo más simple y potente. También es el
modo de respaldo seguro siempre que un perfil que no es cyber comparta el
equipo.

### Solo medium / solo small: no sirven para el harness
big no está cargado, así que la orquestación no tiene respaldo y el harness no
puede llevar un caso. Sirven como endpoint de modelo normal (llamadas directas
al gateway), pero no para el flujo del harness.

---

## Referencia rápida

| Combinación | ~Memoria | Plazas | Resultado en el harness |
|-------------|----------|--------|-------------------------|
| big + medium + small | 93 GB | 3 | Todos los niveles, máximo rendimiento en paralelo, sin RAG |
| big + medium | 79 GB | 2 | Worker rápido; reconocimiento e informes en big |
| big + small | 68 GB | 2 | Reconocimiento e informes baratos; worker en big |
| big + RAG | 106 GB | 2 | Harness completo, un solo modelo, RAG cargado |
| Solo big | 54 GB | 1 | Harness completo, un solo modelo, lo más simple |
| medium/small sin big | — | 1–2 | **No funciona**: no hay modelo de orquestación |

**Reglas prácticas**
- **Mantén siempre big cargado** si quieres que el harness orqueste un caso.
- Añade **medium** para trabajo con mucha ejecución, **small** para trabajo con
  mucho reconocimiento o informes y **los dos** cuando quieras todo en paralelo
  y el Spark esté dedicado a ciberseguridad.
- Un perfil que no es cyber (RAG, etc.) solo puede compartir el equipo con
  **big solo**: nunca con los niveles extra, y nunca con los tres niveles cyber
  a la vez (supera la memoria disponible).
- Cuando cargues un nivel que faltaba, dale ~un minuto: tiene que vencer el
  periodo de espera de su breaker antes de que el harness vuelva a enviarle
  trabajo.
