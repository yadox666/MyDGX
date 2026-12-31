"""Speciality, training data and tool calling of every model with a reviewed card.

Each value comes from the public card of the model, its base model or its dataset, or from the
author's repository or paper. When the author does not publish the training data, the text says so
instead of guessing. Keys are Hugging Face repositories, `ollama:<name>`, `huggingface:<name>` for
local services, and `comfyui:<catalog id>` for the image and video models.
"""

from __future__ import annotations

from typing import Any

Text = tuple[str, str]  # (es, en)


def _profile(speciality: Text, training: Text, tools: bool | None = False, tools_note: Text | None = None) -> dict[str, Any]:
    """`tools` is None when nobody states it. The note explains a yes, a no or an unknown that needs it."""
    return {"specialization": speciality, "training": training, "tools": tools, "tools_note": tools_note}


NOT_PUBLISHED: Text = ("No constan en la ficha del autor", "Not stated in the author's card")
RESTRICTED: Text = (
    "Sin datos públicos: la ficha del autor tiene el acceso restringido", "No public data: the author's card has restricted access",
)
DRAFT_TOOLS: Text = ("es un borrador que acelera a otro modelo", "it is a draft that speeds up another model")
NO_TEMPLATE: Text = ("la plantilla de esta copia no las incluye", "this copy's template does not include them")

QWEN: Text = (
    "Preentrenamiento y postentrenamiento de Qwen; no publica el corpus", "Pre-training and post-training by Qwen; the corpus is not published",
)
QWEN3: Text = (
    "Serie Qwen3: 36 billones de tokens en 119 idiomas (código, ciencia, razonamiento, libros y datos sintéticos)",
    "Qwen3 series: 36 trillion tokens in 119 languages (code, STEM, reasoning, books and synthetic data)",
)
GEMMA4: Text = (
    "Web en más de 140 idiomas, código, matemáticas, imágenes y audio, hasta enero de 2025",
    "Web pages in over 140 languages, code, mathematics, images and audio, up to January 2025",
)
LLAMA3: Text = (
    "unos 15 billones de tokens públicos hasta diciembre de 2023 y más de 25 millones de ejemplos sintéticos",
    "about 15 trillion public tokens up to December 2023 and over 25 million synthetic examples",
)
GLM: Text = ("Corpus multimodal de 30 billones de tokens; no detalla su contenido", "30-trillion-token multimodal corpus; its contents are not detailed")
BUGHUNTER: Text = (
    "14.914 ejemplos sacados de 1.690 documentos de seguridad ofensiva y defensiva, más 72 conversaciones cortas; QLoRA",
    "14,914 examples from 1,690 offensive and defensive security documents, plus 72 short conversations; QLoRA",
)
NEMOTRON: Text = (
    "Más de 20 billones de tokens de texto, imagen y vídeo, recogidos entre 2013 y diciembre de 2025; después, ajuste supervisado, refuerzo y destilación",
    "Over 20 trillion tokens of text, images and video, collected from 2013 to December 2025; then supervised tuning, reinforcement learning and distillation",
)
WHISPER: Text = (
    "5 millones de horas de audio: 1 millón con etiquetado débil y 4 millones transcritas por Whisper large-v2",
    "5 million hours of audio: 1 million weakly labelled and 4 million transcribed by Whisper large-v2",
)
QWEN_TTS: Text = ("Más de 5 millones de horas de voz en 10 idiomas", "Over 5 million hours of speech in 10 languages")
WAN21: Text = ("Miles de millones de imágenes y vídeos; no detalla las fuentes", "Billions of images and videos; the sources are not detailed")
WAN22: Text = (
    "Un 65,6 % más de imágenes y un 83,2 % más de vídeos que Wan 2.1, con datos estéticos etiquetados",
    "65.6% more images and 83.2% more videos than Wan 2.1, with labelled aesthetic data",
)
CHATR: Text = (
    "LoRA de rango 128 sobre Qwen-Image-2.1; el autor no publica el conjunto de imágenes",
    "Rank-128 LoRA on Qwen-Image-2.1; the author does not publish the image dataset",
)
MOSS_LORA: Text = ("130 imágenes, 1.750 pasos de LoRA", "130 images, 1,750 LoRA steps")
EROS: Text = (
    "Sin entrenamiento propio: fusiona LoRA de la comunidad y el ajuste Sulphur sobre MiniMax-H3",
    "No training of its own: it merges community LoRAs and the Sulphur tune into MiniMax-H3",
)
SCHNELL: Text = ("Texto a imagen en 1-4 pasos; no escribe bien texto", "Text to image in 1-4 steps; poor at rendering text")
QWEN_IMAGE: Text = (
    "Generar y editar imágenes, con transparencia y hasta 10 referencias", "Generating and editing images, with transparency and up to 10 references",
)
QWEN_IMAGE_ADULT: Text = ("Generar y editar imágenes sin filtro de contenido", "Generating and editing images without a content filter")
Z_IMAGE: Text = ("Imagen fotorrealista en 8 pasos y texto en inglés y chino", "Photorealistic images in 8 steps, with English and Chinese text")
Z_IMAGE_DATA: Text = (
    "314.000 horas de GPU H800 con datos propios seleccionados, que no publica; versión destilada con refuerzo",
    "314,000 H800 GPU hours on its own curated data, not published; distilled version with reinforcement learning",
)
MOSS: Text = ("Carteles, infografías e imágenes con mucho texto", "Posters, infographics and text-heavy images")
KLEIN: Text = ("Generar, editar y componer con hasta 10 imágenes de referencia", "Generating, editing and layout with up to 10 reference images")
LTX: Text = ("Texto o imagen a vídeo con audio sincronizado", "Text or image to video with synchronised audio")
H3: Text = ("Vídeo con audio estéreo a partir de texto, imagen o referencias", "Video with stereo audio from text, images or references")

PROFILES: dict[str, dict[str, Any]] = {
    # --- Cybersecurity ---
    "AlicanKiraz0/Cybersecurity-BaronLLM_Offensive_Security_LLM_Q6_K_GGUF": _profile(
        ("Seguridad ofensiva: análisis de CVE, ejercicios de red team y cadenas ATT&CK", "Offensive security: CVE analysis, red-team exercises and ATT&CK chains"),
        (
            "Bases de vulnerabilidades (NVD/CVE, VulnDB), análisis de exploits de Project Zero, PortSwigger y NCC Group, informes de red team y cadenas ATT&CK sintéticas; no publica la cantidad",
            "Vulnerability databases (NVD/CVE, VulnDB), exploit write-ups by Project Zero, PortSwigger and NCC Group, red-team reports and synthetic ATT&CK chains; the amount is not published",
        ),
        True,
    ),
    "AlicanKiraz0/Qwen3-14B-BaronLLM-v2-Q4_0-GGUF": _profile(
        ("Seguridad ofensiva y simulación de adversarios", "Offensive security and adversary simulation"),
        (
            "53.202 ejemplos de más de 200 áreas: nube y DevSecOps, inteligencia de amenazas, respuesta a incidentes, seguridad de IA y redes",
            "53,202 examples from over 200 areas: cloud and DevSecOps, threat intelligence, incident response, AI security and networks",
        ),
        None, ("no consta en la ficha de esta copia; el Qwen3-14B original sí las admite", "not stated for this copy; the original Qwen3-14B supports it"),
    ),
    "azminawwar/huihui-ai_Huihui-Qwen3.5-0.8B-abliterated_Ultimate-Offensive-Red-Team": _profile(
        ("Pruebas de red team en equipos muy pequeños", "Red-team experiments on very small machines"), NOT_PUBLISHED, True,
    ),
    "Blackfrost-AI/Cyber-Frost-35B-DFlash2": _profile(
        ("Acelerar Cyber-Frost-35B; no responde por sí solo", "Speeding up Cyber-Frost-35B; it does not answer on its own"),
        (
            "23.991 respuestas del propio Cyber-Frost-35B (55 millones de tokens): ingeniería inversa, ciberseguridad, código, ciencia y herramientas",
            "23,991 responses by Cyber-Frost-35B itself (55 million tokens): reverse engineering, cybersecurity, code, STEM and tools",
        ),
        False, DRAFT_TOOLS,
    ),
    "Blackfrost-AI/Cyber-Frost-35B-NVFP4": _profile(
        ("Ciberseguridad ofensiva y defensiva, ingeniería inversa y código", "Offensive and defensive cybersecurity, reverse engineering and code"),
        ("2.736 ejemplos (7,87 millones de tokens); LoRA sobre Qwen4-35B-A3B", "2,736 examples (7.87 million tokens); LoRA on Qwen4-35B-A3B"),
        True,
    ),
    "freakyskittle/Zero-Cool-Mini-GGUF": _profile(
        (
            "Red team autorizado, investigación de vulnerabilidades, reglas YARA y Sigma, y código seguro",
            "Authorised red teaming, vulnerability research, YARA and Sigma rules, and secure code",
        ),
        ("Corpus privado de Blackfrost sobre seguridad, código e ingeniería de ML; no lo publica", "Blackfrost's private corpus on security, code and ML engineering; not published"),
        True,
    ),
    "IMPERUM/Imperum-CybersecurityLLM-v1.0-GGUF": _profile(
        ("Defensa y SOC: detección, investigación de incidentes y análisis de malware", "Defence and SOC: detection, incident investigation and malware analysis"),
        (
            "SOC/SIEM, ingeniería de detección, DFIR, malware, inteligencia de amenazas, nube, Kubernetes, OT/ICS, GRC y ofensiva autorizada; LoRA r=16. No publica el número de ejemplos",
            "SOC/SIEM, detection engineering, DFIR, malware, threat intelligence, cloud, Kubernetes, OT/ICS, GRC and authorised offence; LoRA r=16. The number of examples is not published",
        ),
        True,
    ),
    "mmp2055/Qwen3.5-35B-A3B-uncensored-bughunter-v8": _profile(
        ("Bug bounty, pentest web, análisis de tráfico, DFIR y forense de memoria", "Bug bounty, web pentesting, traffic analysis, DFIR and memory forensics"), BUGHUNTER, True,
    ),
    "mmp2055/Qwen3.8-27B-Uncensored-bughunter-v7": _profile(
        ("Bug bounty, pentest web, análisis de tráfico, DFIR y forense de memoria", "Bug bounty, web pentesting, traffic analysis, DFIR and memory forensics"), BUGHUNTER, True,
    ),
    "mradermacher/Bimo-7B-CyberAgent-GGUF": _profile(
        ("Agente de seguridad defensiva: triaje de vulnerabilidades y revisión de código y de redes", "Defensive security agent: vulnerability triage, and code and network review"),
        (
            "53.201 pares de ciberseguridad, trayectorias de agente de SWE-Bench y llamadas a funciones Hermes; QLoRA en cuatro fases",
            "53,201 cybersecurity pairs, SWE-Bench agent trajectories and Hermes function calls; QLoRA in four stages",
        ),
        True, ("formato Hermes; la plantilla del GGUF no las declara", "Hermes format; the GGUF template does not declare them"),
    ),
    "orcarouter/OrcaCyber-Nano-1.0": _profile(
        ("Análisis y reproducción de vulnerabilidades, red team e investigación ofensiva", "Vulnerability analysis and reproduction, red teaming and offensive research"),
        ("Postentrenado para ciberseguridad sobre Qwen3.8-27B; no publica los datos", "Post-trained for cybersecurity on Qwen3.8-27B; the data is not published"),
        True,
    ),
    "peculiar-ragdoll/Cyber-Tiel-Coder-35B-A3B-GGUF": _profile(
        ("Programar como agente y seguridad ofensiva y defensiva", "Agentic coding, and offensive and defensive security"),
        (
            "Sin entrenamiento propio: usa el de Ornith 1.5, que genera sus propias tareas de código. Solo la cuantización se calibró con 50 MB: 40 % seguridad (exploit-db, HackTricks, nuclei-templates), 27 % código y 18 % uso de herramientas",
            "No training of its own: it uses that of Ornith 1.5, which generates its own coding tasks. Only the quantization was calibrated, on 50 MB: 40% security (exploit-db, HackTricks, nuclei-templates), 27% code and 18% tool use",
        ),
        True,
    ),
    "philbert440/Qwen3.8-27B-Uncensored-Cyber-GGUF": _profile(
        ("Responder preguntas de ciberseguridad ofensiva sin rechazos", "Answering offensive-security questions without refusals"),
        (
            "Sin entrenamiento adicional: es Qwen3.8-27B con los rechazos retirados de los pesos, comparando peticiones de ciberseguridad aceptadas y rechazadas",
            "No additional training: it is Qwen3.8-27B with refusals removed from the weights, by comparing accepted and refused cybersecurity prompts",
        ),
        True,
    ),
    "terrorswift/REDCELL-26B-A4B-OSINT-Cyber-APEX-GGUF": _profile(
        ("OSINT, inteligencia de amenazas y periodismo de investigación", "OSINT, threat intelligence and investigative journalism"),
        (
            "Unos 6.500 ejemplos propios en 33 subcategorías de OSINT e inteligencia de amenazas; LoRA de 16 bits, 2 épocas",
            "About 6,500 custom examples in 33 OSINT and threat-intelligence subcategories; 16-bit LoRA, 2 epochs",
        ),
        True,
    ),
    "Trendyol/Trendyol-Cybersecurity-LLM-v2-70B-Q4_K_M": _profile(
        ("Ciberseguridad defensiva", "Defensive cybersecurity"),
        (
            "Tres conjuntos públicos de ciberseguridad defensiva: Trendyol (53.202 ejemplos), Fenrir v2 (99.870) y Heimdall v1.1 (21.258), sobre Llama 3.3 70B",
            "Three public defensive-cybersecurity datasets: Trendyol (53,202 examples), Fenrir v2 (99,870) and Heimdall v1.1 (21,258), on Llama 3.3 70B",
        ),
        None, ("no consta en la ficha de esta copia; el Llama 3.3 original sí las admite", "not stated for this copy; the original Llama 3.3 supports it"),
    ),
    # --- Code ---
    "banyohavlusu23/Qwen4-35B-A3B-Fable-5-Coding-Distilled-GGUF": _profile(
        ("Programar y depurar como agente", "Agentic coding and debugging"),
        ("2.380 trayectorias de programación y depuración de Fable 5 (12.490 filas); LoRA, 1 época", "2,380 Fable 5 coding and debugging trajectories (12,490 rows); LoRA, 1 epoch"),
        True,
    ),
    "bartowski/huihui-ai_Qwen3-Coder-Next-abliterated-GGUF": _profile(
        ("Agentes de código, tareas largas y recuperación de errores de ejecución", "Coding agents, long tasks and recovery from execution errors"),
        ("El de Qwen3-Coder-Next, cuyo corpus no publica Qwen; la abliteración no añade datos", "That of Qwen3-Coder-Next, whose corpus Qwen does not publish; abliteration adds no data"),
        True,
    ),
    "ISTA-DASLab/DeepSeek-V4.1-Flash-1017-GSQ-RCO-Coder-GGUF": _profile(
        ("Código, agentes, contexto largo y visión, con la mitad de los expertos del original", "Code, agents, long context and vision, with half the experts of the original"),
        ("Sin entrenamiento adicional: es una compresión de DeepSeek-V4.1-Flash, cuyo corpus no consta en su ficha", "No additional training: it compresses DeepSeek-V4.1-Flash, whose card does not state the corpus"),
        True,
    ),
    "unsloth/Kimi-Dev-72B-GGUF": _profile(
        ("Resolver incidencias en repositorios de software", "Resolving issues in software repositories"),
        (
            "Refuerzo a gran escala sobre Qwen2.5-72B: corrige repositorios reales y solo puntúa si pasan todas las pruebas",
            "Large-scale reinforcement learning on Qwen2.5-72B: it patches real repositories and is rewarded only if every test passes",
        ),
        True,
    ),
    # --- General chat, reasoning and writing ---
    "bartowski/cognitivecomputations_Dolphin-Mistral-24B-Venice-Edition-GGUF": _profile(
        ("Chat general sin censura, dirigido por el prompt de sistema", "Uncensored general chat, steered by the system prompt"),
        ("Ajuste de Mistral Small 24B 2501; no publica el conjunto", "Fine-tune of Mistral Small 24B 2501; the dataset is not published"), False, NO_TEMPLATE,
    ),
    "bartowski/DeepSeek-R1-Distill-Qwen-32B-abliterated-GGUF": _profile(
        ("Razonamiento paso a paso y matemáticas, sin rechazos", "Step-by-step reasoning and mathematics, without refusals"),
        ("Respuestas razonadas generadas por DeepSeek-R1, sobre Qwen2.5-32B; la abliteración no añade datos", "Reasoning data generated by DeepSeek-R1, on Qwen2.5-32B; abliteration adds no data"),
        False, NO_TEMPLATE,
    ),
    "bartowski/moonshotai_Kimi-Linear-48B-A3B-Instruct-GGUF": _profile(
        ("Chat general con contextos muy largos", "General chat with very long contexts"),
        ("5,7 billones de tokens; no detalla las fuentes", "5.7 trillion tokens; the sources are not detailed"), True,
    ),
    "bartowski/SicariusSicariiStuff_Assistant_Pepe_70B-GGUF": _profile(
        ("Chat informal con humor de foro y tareas generales", "Informal chat with forum humour, and general tasks"),
        ("Incluye UBW Tapestries, 1.000 conversaciones de 4chan de 2018 a 2024, sobre Llama 3.1 70B", "Includes UBW Tapestries, 1,000 4chan conversations from 2018 to 2024, on Llama 3.1 70B"),
        False, NO_TEMPLATE,
    ),
    "Blackfrost-AI/Qwen3.8-27B-ABLITERATED-GGUF": _profile(
        ("Chat general, código y visión con menos rechazos", "General chat, code and vision with fewer refusals"),
        ("Sin entrenamiento adicional: es Qwen3.8-27B con los rechazos reducidos en los pesos", "No additional training: it is Qwen3.8-27B with refusals reduced in the weights"), True,
    ),
    "BoldingBuilds/orcarouter_GLM-5.3-Flash-Uncensored-GGUF": _profile(
        ("Estudiar los rechazos y red team, con chat general y visión", "Refusal research and red teaming, with general chat and vision"),
        (f"{GLM[0]}. Quitar los rechazos no añade datos", f"{GLM[1]}. Removing refusals adds no data"), True,
    ),
    "DavidAU/Qwen3.8-40B-Ultimate-Heretic-Uncensored-Turbo-Brilliance-50x-AGI-NEO-GGUF": _profile(
        ("Escritura creativa y razonamiento sin censura", "Uncensored creative writing and reasoning"),
        ("Conjuntos DECKARD del autor y razonamientos de Claude Opus, sobre Qwen3.8-27B ampliado a 40B; no publica las cantidades", "The author's DECKARD datasets and Claude Opus reasoning, on Qwen3.8-27B expanded to 40B; the amounts are not published"),
        True,
    ),
    "dealignai/Qwen4-35B-A3B-UNCENSORED-GGUF": _profile(
        ("Chat general, código y agentes sin censura", "Uncensored general chat, code and agents"),
        ("Sin entrenamiento adicional: es Qwen4-35B-A3B sin rechazos; la cuantización se calibró con 1 millón de tokens de código y agentes", "No additional training: it is Qwen4-35B-A3B without refusals; the quantization was calibrated on 1 million tokens of code and agent traces"),
        True,
    ),
    "Doctor-Shotgun/MS3.2-24B-Magnum-Diamond-GGUF": _profile(
        ("Escritura creativa y rol", "Creative writing and roleplay"),
        ("La mezcla de datos de Magnum v5, del grupo Anthracite, sobre Mistral Small 3.2 24B; no publica la cantidad", "The Magnum v5 data mix, by the Anthracite group, on Mistral Small 3.2 24B; the amount is not published"),
        False, NO_TEMPLATE,
    ),
    "gghfez/gpt-oss-120b-Derestricted.MXFP4_MOE-gguf": _profile(
        ("Razonamiento, código y agentes con menos rechazos", "Reasoning, code and agents with fewer refusals"),
        ("El de gpt-oss: billones de tokens de texto, sobre todo ciencia, código y conocimiento general; la abliteración no añade datos", "That of gpt-oss: trillions of text tokens, mostly STEM, code and general knowledge; abliteration adds no data"),
        True,
    ),
    "ggml-org/Inkling-2-Mini-GGUF": _profile(
        ("Asistente general con imágenes, código y herramientas", "General assistant with images, code and tools"),
        ("Texto, imágenes y vídeo de fuentes públicas, de terceros y sintéticas; no publica la cantidad", "Text, images and video from public, third-party and synthetic sources; the amount is not published"),
        True,
    ),
    "igorls/gemma-4-12B-it-heretic-GGUF": _profile(
        ("Chat general y escritura sin censura", "Uncensored general chat and writing"),
        (f"El de Gemma 4: {GEMMA4[0][0].lower()}{GEMMA4[0][1:]}. Heretic no añade datos", f"That of Gemma 4: {GEMMA4[1][0].lower()}{GEMMA4[1][1:]}. Heretic adds no data"), True,
    ),
    "llmfan46/gemma-4-31B-it-uncensored-heretic-GGUF": _profile(
        ("Chat general con visión, sin censura", "Uncensored general chat with vision"),
        (f"El de Gemma 4: {GEMMA4[0][0].lower()}{GEMMA4[0][1:]}. Heretic no añade datos", f"That of Gemma 4: {GEMMA4[1][0].lower()}{GEMMA4[1][1:]}. Heretic adds no data"), True,
    ),
    "mradermacher/DeepSeek-V4-Pro-Qwen3.5-9B-UNCENSORED-heretic-GGUF": _profile(
        ("Matemáticas, ciencia y razonamiento", "Mathematics, STEM and reasoning"),
        ("Unos 250.000 ejemplos de matemáticas y ciencia generados por DeepSeek-V4-Pro; sin datos específicos de código", "About 250,000 mathematics and STEM examples generated by DeepSeek-V4-Pro; no coding-specific data"),
        True,
    ),
    "mradermacher/QwQ-R1-abliterated-TIES-Qwen2.5-32B-GGUF": _profile(
        ("Razonamiento sin rechazos", "Reasoning without refusals"),
        ("Sin entrenamiento propio: fusiona modelos de razonamiento derivados de QwQ, DeepSeek-R1 y Sky-T1", "No training of its own: it merges reasoning models derived from QwQ, DeepSeek-R1 and Sky-T1"), True,
    ),
    "nvidia/NVIDIA-Nemotron-3.5-Super-VL-120B-A12B-NVFP4": _profile(
        ("Razonamiento, código, agentes, documentos y vídeo", "Reasoning, code, agents, documents and video"), NEMOTRON, True,
    ),
    "nvidia/NVIDIA-Nemotron-3.5-Super-VL-120B-A12B-NVFP4-LiLiCorr": _profile(
        ("Acelerar Nemotron 3.5 Super VL; no responde por sí solo", "Speeding up Nemotron 3.5 Super VL; it does not answer on its own"),
        ("58.200 millones de tokens con respuestas generadas por el propio Nemotron 3.5 Super", "58.2 billion tokens with answers generated by Nemotron 3.5 Super itself"),
        False, DRAFT_TOOLS,
    ),
    "orcarouter/Mistral-Large-4-1T-A52B-GGUF": _profile(
        ("Acelerar Mistral Large 4; no responde por sí solo", "Speeding up Mistral Large 4; it does not answer on its own"), NOT_PUBLISHED, False, DRAFT_TOOLS,
    ),
    "orcarouter/Qwen4-35B-A3B-abliterated-GGUF": _profile(
        ("Chat general, código y agentes sin rechazos", "General chat, code and agents without refusals"),
        ("El de Qwen4-35B-A3B, cuyo corpus no publica Qwen; la abliteración no añade datos", "That of Qwen4-35B-A3B, whose corpus Qwen does not publish; abliteration adds no data"), True,
    ),
    "Qwen/Qwen3-4B-Instruct-2507": _profile(
        ("Respuestas rápidas, asistentes de voz y tareas ligeras", "Quick answers, voice assistants and light tasks"), QWEN3, True,
    ),
    "Qwen/Qwen3-8B-AWQ": _profile(("Chat general con razonamiento opcional", "General chat with optional reasoning"), QWEN3, True),
    "SC117/Qwen3.8-Flash-Next-GSQ-RCO-abliterated-GGUF": _profile(
        ("Chat general, código y visión sin rechazos", "General chat, code and vision without refusals"),
        ("Sin entrenamiento adicional: es Qwen3.8-Flash-Next comprimido y abliterado; Qwen no publica el corpus", "No additional training: it is Qwen3.8-Flash-Next, compressed and abliterated; Qwen does not publish the corpus"), True,
    ),
    "unsloth/GLM-5.3-Flash-GGUF": _profile(("Chat general, código, agentes y visión", "General chat, code, agents and vision"), GLM, True),
    "unsloth/Qwen3.8-27B-GGUF": _profile(("Código, trabajo profesional, investigación y agentes", "Code, professional work, research and agents"), QWEN, True),
    "unsloth/Qwen3.8-Flash-Next-GGUF": _profile(("Código y agentes de larga duración, con visión", "Code and long-running agents, with vision"), QWEN, True),
    # --- Medicine, translation, prompts and privacy ---
    "ggml-org/medgemma-2-26B-A4B-it-GGUF": _profile(
        ("Texto e imagen médica, historias clínicas y cálculos clínicos", "Medical text and images, health records and clinical calculations"),
        ("Datos médicos públicos y con licencia, anonimizados, sobre Gemma 4", "Public and licensed de-identified medical data, on Gemma 4"), True,
    ),
    "IndexTeam/Index-Translate-9B-GGUF": _profile(
        ("Traducción entre 150 idiomas, con terminología y formato", "Translation across 150 languages, with terminology and formatting"),
        ("167.770 millones de tokens multilingües sobre Qwen3.5, y después ajuste, refuerzo y destilación para traducir", "167.77 billion multilingual tokens on Qwen3.5, then tuning, reinforcement learning and distillation for translation"),
        True, ("la plantilla las admite, pero está ajustado para traducir", "the template supports it, but the model is tuned for translation"),
    ),
    "mozophe/Qwen-Image-2.1-PE-MTP-GGUF": _profile(
        ("Reescribir peticiones de imagen como prompts detallados", "Rewriting image requests as detailed prompts"),
        ("Ajuste de Qwen3.5 9B para reescribir prompts; Qwen no publica los datos", "Fine-tune of Qwen3.5 9B for prompt rewriting; Qwen does not publish the data"),
        True, ("la plantilla las admite, pero solo está ajustado para reescribir prompts", "the template supports it, but the model is only tuned for prompt rewriting"),
    ),
    "openai/privacy-filter": _profile(
        ("Detectar y ocultar datos personales en 8 categorías", "Finding and masking personal data in 8 categories"),
        ("Datos públicos y sintéticos con datos personales etiquetados; no publica la cantidad", "Public and synthetic data with labelled personal information; the amount is not published"),
    ),
    # --- Search ---
    "BAAI/bge-m3": _profile(
        ("Búsqueda semántica multilingüe y documentos largos", "Multilingual semantic search and long documents"),
        ("1.200 millones de pares de texto en 194 idiomas, más datos etiquetados y sintéticos", "1.2 billion text pairs in 194 languages, plus labelled and synthetic data"),
    ),
    "BAAI/bge-reranker-v2-m3": _profile(
        ("Ordenar resultados de búsqueda en varios idiomas", "Ranking search results in several languages"),
        ("Datos multilingües de la serie v2: bge-m3-data, Quora y FEVER", "Multilingual data of the v2 series: bge-m3-data, Quora and FEVER"),
    ),
    "sentence-transformers/all-MiniLM-L6-v2": _profile(
        ("Búsqueda semántica y agrupación de frases en inglés", "Semantic search and clustering of English sentences"),
        ("1.170 millones de pares de frases: Reddit, S2ORC, Stack Exchange, MS MARCO y otros", "1.17 billion sentence pairs: Reddit, S2ORC, Stack Exchange, MS MARCO and others"),
    ),
    # --- Audio ---
    "charactr/vocos-mel-24khz": _profile(
        ("Reconstruir audio a 24 kHz como última etapa de otra voz", "Rebuilding 24 kHz audio as the last stage of another voice model"), ("LibriTTS, 1 millón de iteraciones", "LibriTTS, 1 million iterations"),
    ),
    "dropbox-dash/faster-whisper-large-v3-turbo": _profile(("Transcripción rápida en muchos idiomas", "Fast transcription in many languages"), WHISPER),
    "openai/whisper-large-v3-turbo": _profile(("Transcripción rápida en muchos idiomas", "Fast transcription in many languages"), WHISPER),
    "fishaudio/s2-pro": _profile(
        ("Voz expresiva con control de emoción y prosodia", "Expressive speech with emotion and prosody control"), ("Más de 10 millones de horas de audio en más de 80 idiomas", "Over 10 million hours of audio in over 80 languages"),
    ),
    "FunAudioLLM/Fun-CosyVoice3-0.5B-2512": _profile(
        ("Clonar voces en 9 idiomas y 18 dialectos chinos", "Voice cloning in 9 languages and 18 Chinese dialects"), ("Hasta 1 millón de horas de voz en 9 idiomas y 18 dialectos chinos", "Up to 1 million hours of speech in 9 languages and 18 Chinese dialects"),
    ),
    "k2-fsa/OmniVoice": _profile(
        ("Clonar voces en más de 600 idiomas", "Voice cloning in over 600 languages"), ("581.000 horas de voz de fuentes abiertas, entre ellas Emilia", "581,000 hours of speech from open sources, Emilia among them"),
    ),
    "pyannote/speaker-diarization-community-1": _profile(("Saber quién habla y cuándo", "Telling who speaks and when"), RESTRICTED),
    "Qwen/Qwen3-TTS-12Hz-0.6B-Base": _profile(("Clonar voces con 3 segundos de audio, versión ligera", "Voice cloning from 3 seconds of audio, light version"), QWEN_TTS),
    "Qwen/Qwen3-TTS-12Hz-1.7B-Base": _profile(("Clonar voces con 3 segundos de audio, con más calidad", "Voice cloning from 3 seconds of audio, higher quality"), QWEN_TTS),
    "ResembleAI/chatterbox": _profile(
        ("Clonar voces en 23 idiomas, con control de intensidad", "Voice cloning in 23 languages, with intensity control"), ("500.000 horas de audio depurado", "500,000 hours of cleaned audio"),
    ),
    "SWivid/F5-TTS": _profile(
        ("Clonar voces a partir de un audio corto", "Voice cloning from a short clip"), ("Unas 100.000 horas de voz del conjunto público Emilia", "About 100,000 hours of speech from the public Emilia dataset"),
    ),
    # --- Image ---
    "axiomofmind/Moss-image-nsfw-uncensored-lora": _profile(("Retrato fotográfico adulto", "Adult photographic portraits"), MOSS_LORA),
    "black-forest-labs/flux-3-image-klein-comfy": _profile(KLEIN, RESTRICTED),
    "chatrlabs/Qwen-Image-2.1-Uncensored-Omni-LoRA-v0.1": _profile(QWEN_IMAGE_ADULT, CHATR),
    "chatrlabs/Qwen-Image-2.1-Uncensored-Omni-Quantized": _profile(QWEN_IMAGE_ADULT, CHATR),
    "Comfy-Org/Flux-1-Schnell": _profile(SCHNELL, RESTRICTED),
    "Comfy-Org/MOSS-Image": _profile(MOSS, NOT_PUBLISHED),
    "Comfy-Org/Qwen-Image-2.1": _profile(QWEN_IMAGE, NOT_PUBLISHED),
    "Comfy-Org/Z-Image-Turbo": _profile(Z_IMAGE, Z_IMAGE_DATA),
    "MicksHF/Qwen-Image-2.1-Anime-Fusal": _profile(
        ("Ilustración y anime", "Illustration and anime"),
        ("LoRA con ilustraciones, alrededor del 30 % para adultos; no publica la cantidad", "LoRA on illustrations, about 30% of them adult; the amount is not published"),
    ),
    # --- Video ---
    "Comfy-Org/MiniMax-H3": _profile(H3, NOT_PUBLISHED),
    "Comfy-Org/Wan_2.1_ComfyUI_repackaged": _profile(("Texto o imagen a vídeo, sin audio", "Text or image to video, without audio"), WAN21),
    "Comfy-Org/Wan_2.2_ComfyUI_Repackaged": _profile(("Movimiento complejo y estética de cine", "Complex motion and cinematic look"), WAN22),
    "Lightricks/LTX-2.5": _profile(LTX, RESTRICTED),
    "linjian257/qwen3vl_32b_minimax_h3_int8_convrot_uncensored-by-linjian257": _profile(
        ("Codificar el texto para MiniMax-H3; no genera vídeo por sí solo", "Encoding text for MiniMax-H3; it does not generate video on its own"), NOT_PUBLISHED,
    ),
    "TenStrip/10Eros-Max": _profile(("Vídeo para adultos a partir de texto o imagen", "Adult video from text or images"), EROS),
    "TMElyralab/MuseTalk-1.5": _profile(
        ("Sincronizar labios en tiempo real para avatares y doblaje", "Real-time lip sync for avatars and dubbing"), ("El conjunto público HDTF y datos privados de los autores", "The public HDTF dataset and the authors' private data"),
    ),
    # --- Models outside Hugging Face ---
    "ollama:nemotron-3.5-super:120b-a12b": _profile(("Razonamiento, código y agentes", "Reasoning, code and agents"), NEMOTRON, True),
    "ollama:deepseek-coder:6.7b": _profile(
        ("Completar y escribir código", "Completing and writing code"), ("2 billones de tokens: 87 % código y 13 % texto en inglés y chino", "2 trillion tokens: 87% code and 13% English and Chinese text"),
        False, ("Ollama no las declara para este modelo", "Ollama does not declare it for this model"),
    ),
    "ollama:llama3.2:3b": _profile(
        ("Chat ligero y tareas sencillas", "Light chat and simple tasks"),
        ("Hasta 9 billones de tokens públicos, hasta diciembre de 2023, con destilación de Llama 3.1 8B y 70B", "Up to 9 trillion public tokens, up to December 2023, with distillation from Llama 3.1 8B and 70B"), True,
    ),
    "comfyui:flux1-schnell-fp8.safetensors": _profile(SCHNELL, RESTRICTED),
    "comfyui:wan2.1_t2v_1.3B_bf16.safetensors": _profile(("Clips cortos en equipos con poca memoria", "Short clips on machines with little memory"), WAN21),
    "huggingface:whisper": _profile(("Transcripción en muchos idiomas", "Transcription in many languages"), WHISPER),
    # --- Image and video catalog ---
    "comfyui:z-image-turbo": _profile(Z_IMAGE, Z_IMAGE_DATA),
    "comfyui:qwen-image-turbo": _profile(QWEN_IMAGE, NOT_PUBLISHED),
    "comfyui:qwen-image-uncensored": _profile(QWEN_IMAGE_ADULT, CHATR),
    "comfyui:moss-image": _profile(MOSS, NOT_PUBLISHED),
    "comfyui:moss-image-uncensored": _profile(("Retrato fotográfico adulto", "Adult photographic portraits"), MOSS_LORA),
    "comfyui:ideogram-4.6": _profile(("Tipografía, carteles y maquetas", "Typography, posters and layouts"), RESTRICTED),
    "comfyui:ideogram-4.6-skin-texture": _profile(
        ("Retratos con textura de piel realista", "Portraits with realistic skin texture"),
        ("LoRA con imágenes generadas por Google Nano Banana 3; no publica la cantidad", "LoRA on images generated by Google Nano Banana 3; the amount is not published"),
    ),
    "comfyui:flux3-klein": _profile(KLEIN, RESTRICTED),
    "comfyui:flux1-schnell": _profile(SCHNELL, RESTRICTED),
    "comfyui:ltx-2.5": _profile(LTX, RESTRICTED),
    "comfyui:minimax-h3-10eros": _profile(("Vídeo para adultos a partir de texto o imagen", "Adult video from text or images"), EROS),
    "comfyui:minimax-h3-10eros-ref2va": _profile(("Vídeo para adultos con un personaje y un lugar de referencia", "Adult video with a reference character and place"), EROS),
    "comfyui:minimax-h3-extreme-realism": _profile(("Vídeo realista para adultos", "Realistic adult video"), NOT_PUBLISHED),
    "comfyui:minimax-h3-natural-facial-motion": _profile(("Mirada, parpadeo y microexpresiones naturales", "Natural gaze, blinking and micro-expressions"), RESTRICTED),
    "comfyui:wan2.2-t2v-a14b": _profile(("Movimiento complejo y estética de cine", "Complex motion and cinematic look"), WAN22),
    "comfyui:wan2.1-1.3b": _profile(("Clips cortos en equipos con poca memoria", "Short clips on machines with little memory"), WAN21),
}

# Every Meta MMS voice is trained the same way; only the language changes.
MMS_PROFILE = _profile(
    ("Voz de un solo idioma, útil en lenguas minoritarias", "Single-language voice, useful for minority languages"),
    ("Grabaciones del Nuevo Testamento leído en ese idioma", "Recordings of the New Testament read in that language"),
)
