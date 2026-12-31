"""Curated category and description for models installed on this dashboard.

The Hugging Face README is kept in the database, but the page shows this text:
the original cards are mostly badges, quantizer notes and ads. Facts below come
from the repository name, the model card and the publisher. Figures are only
repeated when that card states them.
"""

from __future__ import annotations

import re
from typing import Any

from backend.i18n import active_request_language
from backend.model_profiles import MMS_PROFILE, PROFILES

CATEGORIES = frozenset({
    "text", "code", "vision", "embeddings", "image", "video", "audio", "privacy",
})
SPECIALTIES = frozenset({
    "general", "coding", "cyber", "reasoning", "math", "medical", "legal", "translation", "writing",
})


def _card(category: str, specialties: tuple[str, ...], es: str, en: str) -> dict[str, Any]:
    return {"category": category, "specialties": specialties, "es": es.strip(), "en": en.strip()}


CARDS: dict[str, dict[str, Any]] = {
    "AlicanKiraz0/Cybersecurity-BaronLLM_Offensive_Security_LLM_Q6_K_GGUF": _card(
        "text", ("cyber",),
        """BaronLLM es un Llama 3.1 8B ajustado por Alican Kiraz para investigación de ciberseguridad ofensiva y simulación adversaria. Esta copia es el GGUF Q6_K. La ficha lo presenta como un modelo con límites de seguridad, no como un asistente general.

- **Autor:** Alican Kiraz
- **Base:** meta-llama/Llama-3.1-8B-Instruct, pasando por BaronLLM-llama3.1-v1
- **Licencia de la ficha:** MIT
- **Categoría:** texto · ciberseguridad""",
        """BaronLLM is a Llama 3.1 8B model fine-tuned by Alican Kiraz for offensive cybersecurity research and adversary simulation. This copy is the Q6_K GGUF. The card presents it as a model that still keeps safety limits, not as a general assistant.

- **Author:** Alican Kiraz
- **Base:** meta-llama/Llama-3.1-8B-Instruct, via BaronLLM-llama3.1-v1
- **Card license:** MIT
- **Category:** text · cybersecurity""",
    ),
    "AlicanKiraz0/Qwen3-14B-BaronLLM-v2-Q4_0-GGUF": _card(
        "text", ("cyber",),
        """BaronLLM v2 es un Qwen3-14B ajustado por el equipo de seguridad de Trendyol (Alican Kiraz, İsmail Yavuz, Melih Yılmaz, Mertcan Kondur, Rıza Sabuncu y Özgün Kultekin) para investigación de ciberseguridad ofensiva. Esta copia es el GGUF Q4_0.

- **Autores:** equipo de seguridad de Trendyol
- **Base:** Qwen/Qwen3-14B
- **Licencia de la ficha:** MIT
- **Categoría:** texto · ciberseguridad""",
        """BaronLLM v2 is a Qwen3-14B model fine-tuned by the Trendyol security team (Alican Kiraz, İsmail Yavuz, Melih Yılmaz, Mertcan Kondur, Rıza Sabuncu and Özgün Kultekin) for offensive cybersecurity research. This copy is the Q4_0 GGUF.

- **Authors:** Trendyol security team
- **Base:** Qwen/Qwen3-14B
- **Card license:** MIT
- **Category:** text · cybersecurity""",
    ),
    "BAAI/bge-m3": _card(
        "embeddings", (),
        """BGE-M3 es el modelo de recuperación multilingüe de BAAI (Beijing Academy of Artificial Intelligence), publicado con FlagEmbedding. La misma red hace búsqueda densa, multivector y dispersa, cubre más de 100 idiomas y admite desde una frase hasta un documento largo.

- **Autor:** BAAI
- **Código:** github.com/FlagOpen/FlagEmbedding
- **Licencia:** MIT
- **Categoría:** embeddings""",
        """BGE-M3 is BAAI's multilingual retrieval model, published with FlagEmbedding. The same network does dense, multi-vector and sparse search, covers more than 100 languages, and accepts anything from a sentence to a long document.

- **Author:** BAAI (Beijing Academy of Artificial Intelligence)
- **Code:** github.com/FlagOpen/FlagEmbedding
- **License:** MIT
- **Category:** embeddings""",
    ),
    "BAAI/bge-reranker-v2-m3": _card(
        "embeddings", (),
        """BGE-reranker-v2-m3 es el reordenador multilingüe de BAAI. No produce un vector: recibe la consulta y el pasaje juntos y devuelve una puntuación de relevancia. Sirve para ordenar los candidatos que ya encontró un modelo de embeddings.

- **Autor:** BAAI
- **Licencia:** Apache-2.0
- **Categoría:** embeddings · reranking""",
        """BGE-reranker-v2-m3 is BAAI's multilingual reranker. It does not emit a vector: it takes the query and the passage together and returns a relevance score. Use it to sort candidates that an embedding model already retrieved.

- **Author:** BAAI
- **License:** Apache-2.0
- **Category:** embeddings · reranking""",
    ),
    "Blackfrost-AI/Cyber-Frost-35B-DFlash2": _card(
        "text", ("cyber",),
        """Este repositorio no es el modelo de chat. Es el borrador DFlash2 de Blackfrost para acelerar Cyber-Frost-35B por decodificación especulativa: cinco capas GQA de ventana deslizante, entrenadas con trayectorias del propio Cyber-Frost. La ficha indica unos 754 MB en BF16.

- **Autor:** Blackfrost AI
- **Acompaña a:** Blackfrost-AI/Cyber-Frost-35B
- **Licencia:** Apache-2.0
- **Categoría:** texto · ciberseguridad · borrador especulativo""",
        """This repository is not the chat model. It is Blackfrost's DFlash2 draft, used to speed up Cyber-Frost-35B with speculative decoding: five sliding-window GQA layers trained on Cyber-Frost's own trajectories. The card lists about 754 MB in BF16.

- **Author:** Blackfrost AI
- **Accompanies:** Blackfrost-AI/Cyber-Frost-35B
- **License:** Apache-2.0
- **Category:** text · cybersecurity · speculative draft""",
    ),
    "Blackfrost-AI/Cyber-Frost-35B-NVFP4": _card(
        "vision", ("cyber",),
        """Cyber-Frost-35B es el modelo de ciberseguridad de Blackfrost sobre un Qwen4 MoE, con visión y cabeza MTP. Esta copia es la cuantización NVFP4 (W4A4, grupo 16) hecha con ModelOpt; la ficha dice que las capas LoRA de Cyber-Heal, el MTP y la visión siguen en BF16.

- **Autor:** Blackfrost AI
- **Base:** Blackfrost-AI/Cyber-Frost-35B
- **Licencia:** Apache-2.0
- **Categoría:** visión · ciberseguridad""",
        """Cyber-Frost-35B is Blackfrost's cybersecurity model on a Qwen4 mixture-of-experts, with vision and an MTP head. This copy is the NVFP4 quantization (W4A4, group size 16) made with ModelOpt; the card says the Cyber-Heal LoRA layers, MTP and vision stay in BF16.

- **Author:** Blackfrost AI
- **Base:** Blackfrost-AI/Cyber-Frost-35B
- **License:** Apache-2.0
- **Category:** vision · cybersecurity""",
    ),
    "Blackfrost-AI/Qwen3.8-27B-ABLITERATED-GGUF": _card(
        "vision", ("general",),
        """GGUF de Blackfrost del Qwen3.8-27B al que se le retiró la dirección de rechazo (abliteración). Es un modelo denso de 27B, multimodal, con la cabeza MTP embebida y proyectores de visión aparte. No es una publicación de Qwen ni un modelo de ciberseguridad.

- **Autor de esta copia:** Blackfrost AI
- **Base:** Blackfrost-AI/Qwen3.8-27B-ABLITERATED-BF16, a su vez Qwen3.8-27B
- **Licencia:** Apache-2.0
- **Categoría:** visión · chat general""",
        """Blackfrost's GGUF of Qwen3.8-27B after the refusal direction was removed (abliteration). It is a dense 27B multimodal model, with the MTP head embedded and separate vision projectors. It is not a Qwen release and it is not a cybersecurity model.

- **Author of this copy:** Blackfrost AI
- **Base:** Blackfrost-AI/Qwen3.8-27B-ABLITERATED-BF16, itself Qwen3.8-27B
- **License:** Apache-2.0
- **Category:** vision · general chat""",
    ),
    "BoldingBuilds/orcarouter_GLM-5.3-Flash-Uncensored-GGUF": _card(
        "vision", ("general",),
        """GGUF con matriz de importancia, hecho por BoldingBuilds, del GLM-5.3-Flash al que OrcaRouter quitó los rechazos. La ficha lo describe como un MoE multimodal de 320B totales y 18B activos, contexto de 1M. Es una copia sin censura para estudio del mecanismo de rechazo, no el GLM oficial de Z.ai.

- **Cuantización:** BoldingBuilds
- **Base:** orcarouter/GLM-5.3-Flash-Uncensored-FP8, a su vez GLM-5.3-Flash
- **Licencia de la ficha:** MIT
- **Categoría:** visión · chat general""",
        """An importance-matrix GGUF by BoldingBuilds of GLM-5.3-Flash after OrcaRouter removed refusals. The card describes a multimodal mixture-of-experts with 320B total parameters and 18B active, and a 1M context. This is an uncensored copy for studying the refusal mechanism, not Z.ai's official GLM.

- **Quantizer:** BoldingBuilds
- **Base:** orcarouter/GLM-5.3-Flash-Uncensored-FP8, itself GLM-5.3-Flash
- **Card license:** MIT
- **Category:** vision · general chat""",
    ),
    "Comfy-Org/Flux-1-Schnell": _card(
        "image", (),
        """Paquete de Comfy-Org para usar FLUX.1-schnell dentro de ComfyUI. El modelo original es de Black Forest Labs: genera una imagen a partir de texto en pocos pasos. Este repositorio reparte los pesos FP8 y los completos en las carpetas que ComfyUI espera.

- **Empaquetado:** Comfy-Org
- **Modelo original:** black-forest-labs/FLUX.1-schnell
- **Licencia de la ficha:** Apache-2.0
- **Categoría:** imagen""",
        """Comfy-Org's package for running FLUX.1-schnell inside ComfyUI. The original model is from Black Forest Labs and generates an image from text in a few steps. This repository lays out the FP8 and full weights in the folders ComfyUI expects.

- **Packaged by:** Comfy-Org
- **Original model:** black-forest-labs/FLUX.1-schnell
- **Card license:** Apache-2.0
- **Category:** image""",
    ),
    "Comfy-Org/MOSS-Image": _card(
        "image", (),
        """Paquete de Comfy-Org del modelo de imagen MOSS, del equipo OpenMOSS. Incluye los pesos base y SFT, más variantes de control de color y profundidad y de edición que citan otros repositorios. Sirve para generar y editar imagen en ComfyUI.

- **Empaquetado:** Comfy-Org
- **Modelo original:** OpenMOSS-Team/MOSS-Image-Base y MOSS-Image-SFT
- **Licencia de la ficha:** Apache-2.0
- **Categoría:** imagen""",
        """Comfy-Org's package of the MOSS image model from the OpenMOSS team. It includes the base and SFT weights, plus color, depth and edit variants that point at other repositories. It generates and edits images in ComfyUI.

- **Packaged by:** Comfy-Org
- **Original model:** OpenMOSS-Team/MOSS-Image-Base and MOSS-Image-SFT
- **Card license:** Apache-2.0
- **Category:** image""",
    ),
    "axiomofmind/Moss-image-nsfw-uncensored-lora": _card(
        "image", (),
        """LoRA adulto de axiomofmind para MOSS-Image SFT o Base. El archivo ComfyUI va en models/loras y se carga con fuerza ~0.8 y CLIP a 0. El prompt debe empezar por moss_xvstyle. No incluye el modelo base.

- **Autor:** axiomofmind
- **Base:** OpenMOSS-Team/MOSS-Image-SFT
- **Licencia de la ficha:** Apache-2.0
- **Categoría:** imagen""",
        """Adult LoRA by axiomofmind for MOSS-Image SFT or Base. The ComfyUI file goes in models/loras and loads at about strength 0.8 with CLIP at 0. Prompts should start with moss_xvstyle. It does not include the base model.

- **Author:** axiomofmind
- **Base:** OpenMOSS-Team/MOSS-Image-SFT
- **Card license:** Apache-2.0
- **Category:** image""",
    ),
    "Comfy-Org/MiniMax-H3": _card(
        "video", (),
        """Paquete de Comfy-Org para generar vídeo con MiniMax-H3. Reúne el modelo de MiniMax, una variante turbo, un ControlNet y el codificador de texto Qwen3-VL-32B. No es un modelo de chat: ComfyUI lo carga al generar.

- **Empaquetado:** Comfy-Org
- **Modelo original:** MiniMaxAI/MiniMax-H3
- **Licencia de la ficha:** other
- **Categoría:** vídeo""",
        """Comfy-Org's package for generating video with MiniMax-H3. It gathers the MiniMax model, a turbo variant, a ControlNet and the Qwen3-VL-32B text encoder. It is not a chat model: ComfyUI loads it when generating.

- **Packaged by:** Comfy-Org
- **Original model:** MiniMaxAI/MiniMax-H3
- **Card license:** other
- **Category:** video""",
    ),
    "Comfy-Org/Qwen-Image-2.1": _card(
        "image", (),
        """Paquete de Comfy-Org de Qwen-Image-2.1 y de su variante Turbo, ambos de Alibaba. Genera imagen a partir de texto y puede usar un modelo aparte de mejora del prompt. Los LoRA Turbo sirven para inferencia más corta.

- **Empaquetado:** Comfy-Org
- **Modelo original:** Qwen/Qwen-Image-2.1 y Qwen-Image-2.1-Turbo
- **Licencia de la ficha:** other
- **Categoría:** imagen""",
        """Comfy-Org's package of Qwen-Image-2.1 and its Turbo variant, both from Alibaba. It generates an image from text and can use a separate prompt-enhancement model. The Turbo LoRAs are there for a shorter inference.

- **Packaged by:** Comfy-Org
- **Original model:** Qwen/Qwen-Image-2.1 and Qwen-Image-2.1-Turbo
- **Card license:** other
- **Category:** image""",
    ),
    "Comfy-Org/Wan_2.1_ComfyUI_repackaged": _card(
        "video", (),
        """Paquete de Comfy-Org de la familia Wan 2.1 de Alibaba: texto a vídeo, imagen a vídeo, primer y último fotograma, control de cámara, VACE e InfiniteTalk. Son varios tamaños (1.3B y 14B) ya colocados para ComfyUI.

- **Empaquetado:** Comfy-Org
- **Modelos originales:** Wan-AI y alibaba-pai, serie Wan2.1
- **Licencia de la ficha:** Apache-2.0
- **Categoría:** vídeo""",
        """Comfy-Org's package of Alibaba's Wan 2.1 family: text-to-video, image-to-video, first and last frame, camera control, VACE and InfiniteTalk. It covers the 1.3B and 14B sizes, already laid out for ComfyUI.

- **Packaged by:** Comfy-Org
- **Original models:** Wan-AI and alibaba-pai, Wan2.1 series
- **Card license:** Apache-2.0
- **Category:** video""",
    ),
    "Comfy-Org/Wan_2.2_ComfyUI_Repackaged": _card(
        "video", (),
        """Paquete de Comfy-Org de Wan 2.2: texto a vídeo, imagen a vídeo, animación, habla a vídeo, el 5B de texto e imagen, ControlNet y los LoRA destilados. También incluye ChronoEdit-14B de NVIDIA, que es un editor de vídeo y no un Wan.

- **Empaquetado:** Comfy-Org
- **Modelos originales:** Wan-AI/Wan2.2, alibaba-pai y nvidia/ChronoEdit-14B-Diffusers
- **Licencia de la ficha:** Apache-2.0
- **Categoría:** vídeo""",
        """Comfy-Org's package of Wan 2.2: text-to-video, image-to-video, animation, speech-to-video, the 5B text-and-image model, ControlNet and the distilled LoRAs. It also includes NVIDIA ChronoEdit-14B, which is a video editor rather than a Wan model.

- **Packaged by:** Comfy-Org
- **Original models:** Wan-AI/Wan2.2, alibaba-pai and nvidia/ChronoEdit-14B-Diffusers
- **Card license:** Apache-2.0
- **Category:** video""",
    ),
    "Comfy-Org/Z-Image-Turbo": _card(
        "image", (),
        """Paquete de Comfy-Org de Z-Image-Turbo, el modelo rápido de imagen de Tongyi-MAI (Alibaba). Trae pesos BF16, INT8 y NVFP4, el codificador de texto Qwen3-4B y un LoRA de destilación. Genera imagen; no es un chat.

- **Empaquetado:** Comfy-Org
- **Modelo original:** Tongyi-MAI/Z-Image-Turbo
- **Licencia de la ficha:** Apache-2.0
- **Categoría:** imagen""",
        """Comfy-Org's package of Z-Image-Turbo, Tongyi-MAI's fast image model. It includes BF16, INT8 and NVFP4 weights, the Qwen3-4B text encoder and a distillation LoRA. It generates images; it is not a chat model.

- **Packaged by:** Comfy-Org
- **Original model:** Tongyi-MAI/Z-Image-Turbo
- **Card license:** Apache-2.0
- **Category:** image""",
    ),
    "DavidAU/Qwen3.8-40B-Ultimate-Heretic-Uncensored-Turbo-Brilliance-50x-AGI-NEO-GGUF": _card(
        "vision", ("general",),
        """Ajuste comunitario de DavidAU. Parte de un Qwen3.8-27B al que se aplicó Heretic para quitar la censura, lo amplía a 40B y lo vuelve a entrenar con sus propios conjuntos. Es multimodal. El nombre promete modos de razonamiento y de instrucción; eso es la presentación del autor, no una medida de MyDGX.

- **Autor:** DavidAU
- **Base:** DavidAU/Qwen3.8-40B-Ultimate-Heretic-Uncensored
- **Licencia de la ficha:** Apache-2.0
- **Categoría:** visión · chat general""",
        """A community fine-tune by DavidAU. It starts from a Qwen3.8-27B that Heretic decensored, expands it to 40B and trains it again on the author's own sets. It is multimodal. The name promises reasoning and instruction modes; that is the author's presentation, not a MyDGX measurement.

- **Author:** DavidAU
- **Base:** DavidAU/Qwen3.8-40B-Ultimate-Heretic-Uncensored
- **Card license:** Apache-2.0
- **Category:** vision · general chat""",
    ),
    "Doctor-Shotgun/MS3.2-24B-Magnum-Diamond-GGUF": _card(
        "text", ("writing",),
        """GGUF de Magnum Diamond, el modelo de rol y escritura de Doctor-Shotgun sobre Mistral Small 3.2 24B. Usa el formato de prompt Tekken de Mistral. Está pensado para relato y personajes, no para código ni para seguridad.

- **Autor:** Doctor-Shotgun
- **Base:** Doctor-Shotgun/MS3.2-24B-Magnum-Diamond
- **Licencia:** Apache-2.0
- **Categoría:** texto · escritura creativa""",
        """GGUF of Magnum Diamond, Doctor-Shotgun's roleplay and fiction model on Mistral Small 3.2 24B. It uses Mistral's Tekken prompt format. It is meant for stories and characters, not for code or security.

- **Author:** Doctor-Shotgun
- **Base:** Doctor-Shotgun/MS3.2-24B-Magnum-Diamond
- **License:** Apache-2.0
- **Category:** text · creative writing""",
    ),
    "FunAudioLLM/Fun-CosyVoice3-0.5B-2512": _card(
        "audio", (),
        """CosyVoice 3 es el modelo de texto a voz de FunAudioLLM (Alibaba), de 0,5B parámetros, con la revisión de diciembre de 2025. Habla varios idiomas, entre ellos chino, inglés y español. No transcribe: sintetiza voz.

- **Autor:** FunAudioLLM
- **Idiomas de la ficha:** zh, en, fr, es, ja, ko, it, ru, de
- **Licencia:** Apache-2.0
- **Categoría:** voz""",
        """CosyVoice 3 is FunAudioLLM's text-to-speech model, 0.5B parameters, December 2025 revision. It speaks several languages, including Chinese, English and Spanish. It synthesizes speech; it does not transcribe.

- **Author:** FunAudioLLM (Alibaba)
- **Languages on the card:** zh, en, fr, es, ja, ko, it, ru, de
- **License:** Apache-2.0
- **Category:** speech""",
    ),
    "IMPERUM/Imperum-CybersecurityLLM-v1.0-GGUF": _card(
        "text", ("cyber",),
        """Imperum v1.0 es un ajuste defensivo de Qwen3.6-35B-A3B para el trabajo de un SOC: triaje de alertas, ingeniería de detección, DFIR, análisis de malware e inteligencia de amenazas. Es un MoE con unos 3B activos. No está abliterado, así que puede rechazar peticiones, y esta copia no incluye visión.

- **Autor:** Imperum, con Alican Kiraz
- **Base:** Qwen/Qwen3.6-35B-A3B
- **Licencia:** Apache-2.0
- **Categoría:** texto · ciberseguridad""",
        """Imperum v1.0 is a defensive fine-tune of Qwen3.6-35B-A3B for SOC work: alert triage, detection engineering, DFIR, malware analysis and threat intelligence. It is a mixture-of-experts with about 3B active. It is not abliterated, so it can refuse requests, and this copy has no vision.

- **Author:** Imperum, with Alican Kiraz
- **Base:** Qwen/Qwen3.6-35B-A3B
- **License:** Apache-2.0
- **Category:** text · cybersecurity""",
    ),
    "ISTA-DASLab/DeepSeek-V4.1-Flash-1017-GSQ-RCO-Coder-GGUF": _card(
        "code", ("coding",),
        """Compresión de DeepSeek-V4.1-Flash hecha por ISTA-DASLab para código y agentes. Quitan la mitad de los expertos de cada capa y cuantizan el resto con GSQ-RCO, cerca de 1 bit por parámetro. La ficha habla de 763B de origen y de unos 72 GB de pesos del transformador. Sigue siendo un modelo de visión y texto.

- **Autor de la compresión:** ISTA-DASLab
- **Base:** deepseek-ai/DeepSeek-V4.1-Flash-1017
- **Licencia:** MIT
- **Categoría:** código""",
        """A compression of DeepSeek-V4.1-Flash by ISTA-DASLab, aimed at code and agents. Half of the experts in each layer are removed and the rest are quantized with GSQ-RCO, near 1 bit per parameter. The card describes a 763B original and about 72 GB of transformer weights. It is still a vision-and-text model.

- **Compression by:** ISTA-DASLab
- **Base:** deepseek-ai/DeepSeek-V4.1-Flash-1017
- **License:** MIT
- **Category:** code""",
    ),
    "IndexTeam/Index-Translate-9B-GGUF": _card(
        "text", ("translation",),
        """GGUF oficial de Index-Translate-9B, el modelo de traducción de IndexTeam (Bilibili). La familia cubre unos 150 idiomas y está hecha para terminología fija, doblaje controlado y documentos largos. No es un chat general.

- **Autor:** IndexTeam
- **Base:** IndexTeam/Index-Translate-9B
- **Informe:** arXiv 2609.40181
- **Licencia:** Apache-2.0
- **Categoría:** texto · traducción""",
        """Official GGUF of Index-Translate-9B, IndexTeam's translation model (Bilibili). The family covers about 150 languages and is built for fixed terminology, controlled dubbing and long documents. It is not a general chat model.

- **Author:** IndexTeam
- **Base:** IndexTeam/Index-Translate-9B
- **Report:** arXiv 2609.40181
- **License:** Apache-2.0
- **Category:** text · translation""",
    ),
    "Lightricks/LTX-2.5": _card(
        "video", (),
        """LTX-2.5 es el modelo de Lightricks para generar y editar vídeo con audio. Acepta texto, imagen, vídeo y audio según la tarea. La licencia de comunidad permite uso comercial por debajo de un umbral de facturación; por encima, o al redistribuir un ajuste, hace falta la licencia de pago.

- **Autor:** Lightricks
- **Licencia de la ficha:** LTX-2, no es Apache ni MIT
- **Categoría:** vídeo""",
        """LTX-2.5 is Lightricks' model for generating and editing video with audio. It accepts text, image, video and audio depending on the task. The community license allows commercial use under a revenue threshold; above that, or when redistributing a fine-tune, the paid license applies.

- **Author:** Lightricks
- **Card license:** LTX-2, not Apache or MIT
- **Category:** video""",
    ),
    "MicksHF/Qwen-Image-2.1-Anime-Fusal": _card(
        "image", (),
        """LoRA de MicksHF para llevar Qwen-Image-2.1 y su variante Turbo hacia ilustración y anime. No incluye el modelo base: hay que cargarlo encima, con el prompt estructurado que pide la ficha (empieza por «fusal style.») y una fuerza de LoRA cercana a 0,7.

- **Autor:** MicksHF
- **Base:** Qwen/Qwen-Image-2.1 y Qwen-Image-2.1-Turbo
- **Licencia de la ficha:** other
- **Categoría:** imagen""",
        """A LoRA by MicksHF that steers Qwen-Image-2.1 and its Turbo variant toward illustration and anime. It does not include the base model: load it on top, with the structured prompt the card asks for (it starts with "fusal style.") and a LoRA strength near 0.7.

- **Author:** MicksHF
- **Base:** Qwen/Qwen-Image-2.1 and Qwen-Image-2.1-Turbo
- **Card license:** other
- **Category:** image""",
    ),
    "Qwen/Qwen3-TTS-12Hz-0.6B-Base": _card(
        "audio", (),
        """Qwen3-TTS 0.6B Base es el modelo pequeño de texto a voz de Alibaba. Clona una voz a partir de un audio corto y cubre diez idiomas, entre ellos español. Es la variante Base, la que necesita un audio de referencia; no es el modelo de solo texto.

- **Autor:** Qwen, Alibaba
- **Idiomas:** zh, en, ja, ko, de, fr, ru, pt, es, it
- **Licencia:** Apache-2.0
- **Categoría:** voz""",
        """Qwen3-TTS 0.6B Base is Alibaba's smaller text-to-speech model. It clones a voice from a short audio clip and covers ten languages, including Spanish. This is the Base variant, which needs a reference clip; it is not the text-only model.

- **Author:** Qwen, Alibaba
- **Languages:** zh, en, ja, ko, de, fr, ru, pt, es, it
- **License:** Apache-2.0
- **Category:** speech""",
    ),
    "Qwen/Qwen3-TTS-12Hz-1.7B-Base": _card(
        "audio", (),
        """Qwen3-TTS 1.7B Base es el modelo grande de texto a voz de Alibaba. Clona una voz a partir de un audio corto y cubre diez idiomas, entre ellos español. La ficha destaca el control de tono, ritmo y emoción a partir del texto. Da más calidad que el de 0.6B y ocupa más memoria.

- **Autor:** Qwen, Alibaba
- **Licencia:** Apache-2.0
- **Categoría:** voz""",
        """Qwen3-TTS 1.7B Base is Alibaba's larger text-to-speech model. It clones a voice from a short audio clip and covers ten languages, including Spanish. The card emphasizes control of tone, pace and emotion from the text. It sounds better than the 0.6B and takes more memory.

- **Author:** Qwen, Alibaba
- **License:** Apache-2.0
- **Category:** speech""",
    ),
    "ResembleAI/chatterbox": _card(
        "audio", (),
        """Chatterbox es el modelo de texto a voz y clonación de Resemble AI. La revisión que describe la ficha es Multilingual V3: sigue en 0,5B y amplía la cobertura de idiomas, entre ellos español. Sirve para clonar una voz y hablar en muchos idiomas con un solo modelo.

- **Autor:** Resemble AI
- **Licencia:** MIT
- **Categoría:** voz""",
        """Chatterbox is Resemble AI's text-to-speech and voice-cloning model. The revision described on the card is Multilingual V3: it stays at 0.5B and widens language coverage, including Spanish. One model clones a voice and speaks many languages.

- **Author:** Resemble AI
- **License:** MIT
- **Category:** speech""",
    ),
    "SC117/Qwen3.8-Flash-Next-GSQ-RCO-abliterated-GGUF": _card(
        "vision", ("general",),
        """Qwen3.8-Flash-Next ya comprimido por ISTA-DASLab (GSQ-RCO) y, encima, con la dirección de rechazo sustituida por pesos abliterados. SC117 trasplanta 144 tensores y deja intacta la cuantización. Es un MoE multimodal sin censura, no un modelo de ciberseguridad.

- **Autor de esta copia:** SC117
- **Base:** ISTA-DASLab/Qwen3.8-Flash-Next-GSQ-RCO-GGUF
- **Licencia:** Apache-2.0
- **Categoría:** visión · chat general""",
        """Qwen3.8-Flash-Next already compressed by ISTA-DASLab (GSQ-RCO), with the refusal direction then replaced by abliterated weights. SC117 transplants 144 tensors and leaves the quantization in place. It is an uncensored multimodal mixture-of-experts, not a cybersecurity model.

- **Author of this copy:** SC117
- **Base:** ISTA-DASLab/Qwen3.8-Flash-Next-GSQ-RCO-GGUF
- **License:** Apache-2.0
- **Category:** vision · general chat""",
    ),
    "SWivid/F5-TTS": _card(
        "audio", (),
        """F5-TTS es un modelo de texto a voz por flow matching, de SWivid y colaboradores de la Universidad Jiao Tong de Shanghái. Clona una voz de referencia y la licencia de la ficha es CC-BY-NC-4.0: el uso comercial no está permitido.

- **Autor:** SWivid
- **Artículo:** arXiv 2410.06885
- **Licencia:** CC-BY-NC-4.0
- **Categoría:** voz""",
        """F5-TTS is a flow-matching text-to-speech model by SWivid and collaborators at Shanghai Jiao Tong University. It clones a reference voice. The card license is CC-BY-NC-4.0, so commercial use is not allowed.

- **Author:** SWivid
- **Paper:** arXiv 2410.06885
- **License:** CC-BY-NC-4.0
- **Category:** speech""",
    ),
    "TenStrip/10Eros-Max": _card(
        "video", (),
        """10Eros-Max es un derivado comunitario de MiniMax-H3 hecho por TenStrip para generar vídeo, con cambios de forma, un modo turbo y entrada por imágenes de referencia. La ficha lo orienta a contenido adulto. No es el MiniMax-H3 oficial y su licencia no es la del modelo base.

- **Autor:** TenStrip
- **Base:** MiniMaxAI/MiniMax-H3
- **Licencia de la ficha:** other
- **Categoría:** vídeo""",
        """10Eros-Max is a community derivative of MiniMax-H3 by TenStrip for video generation, with shape changes, a turbo mode and reference-image input. The card aims it at adult content. It is not the official MiniMax-H3 and its license is not the base model's.

- **Author:** TenStrip
- **Base:** MiniMaxAI/MiniMax-H3
- **Card license:** other
- **Category:** video""",
    ),
    "Trendyol/Trendyol-Cybersecurity-LLM-v2-70B-Q4_K_M": _card(
        "text", ("cyber",),
        """v2-Max es el modelo de ciberseguridad defensiva de Trendyol, un ajuste de Llama 3.3 70B Instruct entrenado desde cero sobre su conjunto v2. La propia ficha lo distingue de BaronLLM: aquí el enfoque es defensa y alineación, no simulación ofensiva. Esta copia es el GGUF Q4_K_M.

- **Autor:** equipo de seguridad de Trendyol
- **Base:** meta-llama/Llama-3.3-70B-Instruct
- **Licencia:** Llama 3.3
- **Categoría:** texto · ciberseguridad""",
        """v2-Max is Trendyol's defensive cybersecurity model, a Llama 3.3 70B Instruct fine-tune trained from scratch on their v2 set. The card itself separates it from BaronLLM: the focus here is defense and alignment, not offensive simulation. This copy is the Q4_K_M GGUF.

- **Author:** Trendyol security team
- **Base:** meta-llama/Llama-3.3-70B-Instruct
- **License:** Llama 3.3
- **Category:** text · cybersecurity""",
    ),
    "azminawwar/huihui-ai_Huihui-Qwen3.5-0.8B-abliterated_Ultimate-Offensive-Red-Team": _card(
        "vision", ("cyber",),
        """Qwen3.5-0.8B muy pequeño, primero abliterado por huihui-ai y después ajustado por azminawwar hacia trabajo ofensivo de red team. La ficha lo marca como modelo de visión y lo publica en GGUF. Por el tamaño, es una pieza de prueba, no un modelo de 27B.

- **Ajuste:** azminawwar
- **Base:** huihui-ai/Huihui-Qwen3.5-0.8B-abliterated
- **Categoría:** visión · ciberseguridad""",
        """A very small Qwen3.5-0.8B, first abliterated by huihui-ai and then fine-tuned by azminawwar toward offensive red-team work. The card marks it as a vision model and publishes it as GGUF. At this size it is a test piece, not a 27B model.

- **Fine-tune:** azminawwar
- **Base:** huihui-ai/Huihui-Qwen3.5-0.8B-abliterated
- **Category:** vision · cybersecurity""",
    ),
    "bartowski/DeepSeek-R1-Distill-Qwen-32B-abliterated-GGUF": _card(
        "text", ("reasoning",),
        """GGUF de bartowski, con matriz de importancia, del DeepSeek-R1 destilado en Qwen 32B y luego abliterado por huihui-ai. Razona al estilo R1 y llega con los rechazos retirados. La cuantización es de bartowski; el modelo no lo entrenó él.

- **Cuantización:** bartowski
- **Base:** huihui-ai/DeepSeek-R1-Distill-Qwen-32B-abliterated
- **Categoría:** texto · razonamiento""",
        """An importance-matrix GGUF by bartowski of DeepSeek-R1 distilled into Qwen 32B and then abliterated by huihui-ai. It reasons in the R1 style and arrives with refusals removed. bartowski quantized it; he did not train it.

- **Quantizer:** bartowski
- **Base:** huihui-ai/DeepSeek-R1-Distill-Qwen-32B-abliterated
- **Category:** text · reasoning""",
    ),
    "bartowski/SicariusSicariiStuff_Assistant_Pepe_70B-GGUF": _card(
        "text", ("general",),
        """GGUF de bartowski de Assistant Pepe 70B, un asistente de SicariusSicariiStuff sobre Llama 3.1 70B. No es un modelo de código, de medicina ni de seguridad: es un chat general. La licencia de la ficha es la de Llama 3.1.

- **Cuantización:** bartowski
- **Autor del modelo:** SicariusSicariiStuff
- **Base:** SicariusSicariiStuff/Assistant_Pepe_70B
- **Licencia:** Llama 3.1
- **Categoría:** texto · chat general""",
        """bartowski's GGUF of Assistant Pepe 70B, a SicariusSicariiStuff assistant on Llama 3.1 70B. It is not a code, medical or security model: it is a general chat. The card license is Llama 3.1.

- **Quantizer:** bartowski
- **Model author:** SicariusSicariiStuff
- **Base:** SicariusSicariiStuff/Assistant_Pepe_70B
- **License:** Llama 3.1
- **Category:** text · general chat""",
    ),
    "bartowski/cognitivecomputations_Dolphin-Mistral-24B-Venice-Edition-GGUF": _card(
        "text", ("general",),
        """GGUF de bartowski de Dolphin Mistral 24B Venice Edition, el asistente sin censura de Cognitive Computations (dphn) en colaboración con Venice. Es un Mistral de 24B pensado como chat general con menos rechazos, no como modelo de una sola especialidad.

- **Cuantización:** bartowski
- **Autor del modelo:** Cognitive Computations
- **Base:** cognitivecomputations/Dolphin-Mistral-24B-Venice-Edition
- **Licencia:** Apache-2.0
- **Categoría:** texto · chat general""",
        """bartowski's GGUF of Dolphin Mistral 24B Venice Edition, the uncensored assistant from Cognitive Computations (dphn) with Venice. It is a 24B Mistral meant as a general chat with fewer refusals, not as a single-specialty model.

- **Quantizer:** bartowski
- **Model author:** Cognitive Computations
- **Base:** cognitivecomputations/Dolphin-Mistral-24B-Venice-Edition
- **License:** Apache-2.0
- **Category:** text · general chat""",
    ),
    "bartowski/huihui-ai_Qwen3-Coder-Next-abliterated-GGUF": _card(
        "code", ("coding",),
        """GGUF de bartowski de Qwen3-Coder-Next después de la abliteración de huihui-ai. Sigue siendo el modelo de código de la serie Coder-Next, con los rechazos retirados. No está ajustado a un dominio de seguridad concreto.

- **Cuantización:** bartowski
- **Base:** huihui-ai/Huihui-Qwen3-Coder-Next-abliterated
- **Licencia:** Apache-2.0
- **Categoría:** código""",
        """bartowski's GGUF of Qwen3-Coder-Next after huihui-ai's abliteration. It is still the code model from the Coder-Next series, with refusals removed. It is not fine-tuned for a specific security domain.

- **Quantizer:** bartowski
- **Base:** huihui-ai/Huihui-Qwen3-Coder-Next-abliterated
- **License:** Apache-2.0
- **Category:** code""",
    ),
    "bartowski/moonshotai_Kimi-Linear-48B-A3B-Instruct-GGUF": _card(
        "text", ("general",),
        """GGUF de bartowski de Kimi Linear 48B-A3B Instruct, de Moonshot AI. Es un MoE de 48B con unos 3B activos por token y atención lineal, en versión de instrucciones. Chat general; la ficha no lo especializa en código ni en seguridad.

- **Cuantización:** bartowski
- **Autor:** Moonshot AI
- **Base:** moonshotai/Kimi-Linear-48B-A3B-Instruct
- **Licencia:** MIT
- **Categoría:** texto · chat general""",
        """bartowski's GGUF of Kimi Linear 48B-A3B Instruct, from Moonshot AI. It is a 48B mixture-of-experts with about 3B parameters active per token and linear attention, in the instruct version. General chat; the card does not specialize it for code or security.

- **Quantizer:** bartowski
- **Author:** Moonshot AI
- **Base:** moonshotai/Kimi-Linear-48B-A3B-Instruct
- **License:** MIT
- **Category:** text · general chat""",
    ),
    "black-forest-labs/flux-3-image-klein-comfy": _card(
        "image", (),
        """FLUX.3 Image Klein es el modelo de imagen de 5,6B de Black Forest Labs para editar y generar. Con una instrucción y hasta diez imágenes de referencia produce una imagen: edición, texto a imagen y composición van por el mismo transformador. El codificador de texto es Qwen3-VL-4B y no entra en la cuenta de 5,6B. Este repositorio es el paquete para ComfyUI.

- **Autor:** Black Forest Labs
- **Base:** flux-3-image-klein, más las variantes base y pup
- **Licencia de la ficha:** other
- **Categoría:** imagen""",
        """FLUX.3 Image Klein is Black Forest Labs' 5.6B image model for editing and generation. From an instruction and up to ten reference images it returns one image: editing, text-to-image and composition share the same transformer. The text encoder is Qwen3-VL-4B and is not part of the 5.6B count. This repository is the ComfyUI package.

- **Author:** Black Forest Labs
- **Base:** flux-3-image-klein, plus the base and pup variants
- **Card license:** other
- **Category:** image""",
    ),
    "charactr/vocos-mel-24khz": _card(
        "audio", (),
        """Vocos es un vocoder neuronal de charactr: reconstruye la onda de audio a partir de un mel-espectrograma a 24 kHz, en una sola pasada. No es un modelo de texto a voz ni de transcripción; otros modelos de voz lo usan como última etapa.

- **Autor:** charactr, a partir del artículo de Hubert Siuzdak
- **Artículo:** arXiv 2306.00814
- **Licencia:** MIT
- **Categoría:** voz · vocoder""",
        """Vocos is a neural vocoder from charactr: it reconstructs an audio waveform from a 24 kHz mel spectrogram in a single pass. It is not a text-to-speech or transcription model; other speech models use it as the last stage.

- **Author:** charactr, from Hubert Siuzdak's paper
- **Paper:** arXiv 2306.00814
- **License:** MIT
- **Category:** speech · vocoder""",
    ),
    "chatrlabs/Qwen-Image-2.1-Uncensored-Omni-LoRA-v0.1": _card(
        "image", (),
        """LoRA experimental de rango 128 de ChatR Labs sobre Qwen-Image-2.1. Un solo adaptador sirve para generar imagen desde texto y para editar con una instrucción. El archivo no trae el modelo base: hay que cargarlo encima de Qwen-Image-2.1. La ficha lo presenta como versión sin censura.

- **Autor:** ChatR Labs
- **Base:** Qwen/Qwen-Image-2.1
- **Licencia de la ficha:** other
- **Categoría:** imagen""",
        """An experimental rank-128 LoRA by ChatR Labs on Qwen-Image-2.1. One adapter both generates an image from text and edits from an instruction. The file does not include the base model: load it on top of Qwen-Image-2.1. The card presents it as an uncensored version.

- **Author:** ChatR Labs
- **Base:** Qwen/Qwen-Image-2.1
- **Card license:** other
- **Category:** image""",
    ),
    "chatrlabs/Qwen-Image-2.1-Uncensored-Omni-Quantized": _card(
        "image", (),
        """Los mismos pesos de ChatR Labs, ya fusionados y cuantizados (GGUF, FP8, INT8, NVFP4, NF4) para no tener que aplicar el LoRA aparte. Genera y edita imagen a partir de Qwen-Image-2.1, en la variante sin censura. El entrenamiento lo alojó Chatr AI; el modelo base sigue siendo el de Qwen.

- **Autor:** ChatR Labs
- **Base:** Qwen/Qwen-Image-2.1
- **Licencia de la ficha:** other
- **Categoría:** imagen""",
        """The same ChatR Labs weights, already merged and quantized (GGUF, FP8, INT8, NVFP4, NF4) so the LoRA does not have to be applied separately. It generates and edits images from Qwen-Image-2.1, in the uncensored variant. Chatr AI hosted the training; the base model is still Qwen's.

- **Author:** ChatR Labs
- **Base:** Qwen/Qwen-Image-2.1
- **Card license:** other
- **Category:** image""",
    ),
    "dealignai/Qwen4-35B-A3B-UNCENSORED-GGUF": _card(
        "vision", ("general",),
        """GGUF de DealignAI del Qwen4-35B-A3B sin censura, calibrado con una matriz de importancia después de la edición. Es un MoE de unos 3B activos por token, con proyector de visión y vídeo en BF16 y cabezas MTP. La ficha cuenta 56,8B si se incluye Engram, por encima de los 35B del nombre.

- **Autor de esta copia:** DealignAI
- **Base:** Qwen/Qwen4-35B-A3B
- **Licencia de la ficha:** other
- **Categoría:** visión · chat general""",
        """DealignAI's GGUF of uncensored Qwen4-35B-A3B, calibrated with an importance matrix after the edit. It is a mixture-of-experts with about 3B parameters active per token, a BF16 vision-and-video projector and MTP heads. The card counts 56.8B once Engram is included, above the 35B in the name.

- **Author of this copy:** DealignAI
- **Base:** Qwen/Qwen4-35B-A3B
- **Card license:** other
- **Category:** vision · general chat""",
    ),
    "dropbox-dash/faster-whisper-large-v3-turbo": _card(
        "audio", (),
        """Whisper large-v3-turbo convertido al formato CTranslate2 para faster-whisper. Transcribe y traduce voz; no sintetiza. Es el mismo Whisper turbo de OpenAI, con menos capas de decodificador que large-v3, empaquetado por Dropbox Dash para inferencia más rápida en CPU o GPU.

- **Conversión:** Dropbox Dash
- **Base:** openai/whisper-large-v3-turbo
- **Licencia:** MIT
- **Categoría:** voz · transcripción""",
        """Whisper large-v3-turbo converted to the CTranslate2 format for faster-whisper. It transcribes and translates speech; it does not synthesize it. This is OpenAI's same turbo Whisper, with fewer decoder layers than large-v3, packaged by Dropbox Dash for faster CPU or GPU inference.

- **Conversion:** Dropbox Dash
- **Base:** openai/whisper-large-v3-turbo
- **License:** MIT
- **Category:** speech · transcription""",
    ),
    "fishaudio/s2-pro": _card(
        "audio", (),
        """Fish Audio S2 Pro es el modelo de texto a voz de Fish Audio. La ficha lo describe como un transformador con códec RVQ, entrenado con más de 10 millones de horas y más de 80 idiomas, y con control fino de prosodia y emoción dentro del texto. La licencia de la ficha no es Apache ni MIT.

- **Autor:** Fish Audio
- **Licencia de la ficha:** other
- **Categoría:** voz""",
        """Fish Audio S2 Pro is Fish Audio's text-to-speech model. The card describes a transformer with an RVQ codec, trained on more than 10 million hours and more than 80 languages, with fine control of prosody and emotion inside the text. The card license is neither Apache nor MIT.

- **Author:** Fish Audio
- **Card license:** other
- **Category:** speech""",
    ),
    "freakyskittle/Zero-Cool-Mini-GGUF": _card(
        "vision", ("cyber",),
        """GGUF de Zero-Cool-Mini, el reajuste de Blackfrost del Inkling-2-Mini de Thinking Machines para trabajo de red team y de defensa. Conserva la arquitectura de MoE con bucle y la entrada de imagen. La ficha habla de 17,6B totales y 5,4B activos. Esta copia la cuantiza freakyskittle.

- **Cuantización:** freakyskittle
- **Autor del modelo:** Blackfrost
- **Base:** Blackfrost-Research/Zero-Cool-Mini, a su vez Inkling-2-Mini
- **Licencia:** Apache-2.0
- **Categoría:** visión · ciberseguridad""",
        """GGUF of Zero-Cool-Mini, Blackfrost's retune of Thinking Machines' Inkling-2-Mini for red-team and defense work. It keeps the looped mixture-of-experts architecture and the image input. The card lists 17.6B total and 5.4B active. freakyskittle quantized this copy.

- **Quantizer:** freakyskittle
- **Model author:** Blackfrost
- **Base:** Blackfrost-Research/Zero-Cool-Mini, itself Inkling-2-Mini
- **License:** Apache-2.0
- **Category:** vision · cybersecurity""",
    ),
    "gghfez/gpt-oss-120b-Derestricted.MXFP4_MOE-gguf": _card(
        "text", ("general",),
        """Un solo GGUF, reunido por gghfez, de las dos partes que mradermacher publicó de gpt-oss-120b Derestricted en MXFP4. El modelo de origen es el gpt-oss 120B de OpenAI después del ajuste de ArliAI que reduce las restricciones. Es un MoE de chat general, no un modelo de una especialidad.

- **Reunión del archivo:** gghfez
- **Base:** ArliAI/gpt-oss-120b-Derestricted
- **Categoría:** texto · chat general""",
        """A single GGUF, joined by gghfez, of the two parts mradermacher published of gpt-oss-120b Derestricted in MXFP4. The source model is OpenAI's gpt-oss 120B after ArliAI's edit that lowers the restrictions. It is a general-chat mixture-of-experts, not a specialty model.

- **File joined by:** gghfez
- **Base:** ArliAI/gpt-oss-120b-Derestricted
- **Category:** text · general chat""",
    ),
    "ggml-org/Inkling-2-Mini-GGUF": _card(
        "vision", ("general",),
        """GGUF de ggml-org de Inkling 2 Mini, el modelo de Thinking Machines. Es un MoE con bucle: 128 expertos, 8 activos por token, y un núcleo de capas que se repite, así que cada token pasa más veces de las que hay pesos. Acepta imagen. Chat general con visión, no un ajuste de seguridad.

- **Cuantización:** ggml-org
- **Autor:** Thinking Machines
- **Base:** thinkingmachines/Inkling-2-Mini
- **Categoría:** visión · chat general""",
        """ggml-org's GGUF of Inkling 2 Mini, the Thinking Machines model. It is a looped mixture-of-experts: 128 experts, 8 active per token, and a core of layers that repeats, so each token goes through more evaluations than there are weights. It accepts images. General chat with vision, not a security fine-tune.

- **Quantizer:** ggml-org
- **Author:** Thinking Machines
- **Base:** thinkingmachines/Inkling-2-Mini
- **Category:** vision · general chat""",
    ),
    "ggml-org/medgemma-2-26B-A4B-it-GGUF": _card(
        "vision", ("medical",),
        """GGUF de ggml-org de MedGemma 2, el modelo médico de Google sobre Gemma 4. La ficha lo describe como un MoE de 26B totales y unos 4B activos, con entrada de imagen y contexto largo. Sirve para texto e imagen clínicos. No sustituye un criterio médico.

- **Cuantización:** ggml-org
- **Autor:** Google
- **Base:** google/medgemma-2-26B-A4B-it
- **Licencia de la ficha:** other (condiciones de Gemma / salud)
- **Categoría:** visión · medicina""",
        """ggml-org's GGUF of MedGemma 2, Google's medical model on Gemma 4. The card describes a mixture-of-experts with 26B total parameters and about 4B active, image input and a long context. It is for clinical text and images. It does not replace a medical judgment.

- **Quantizer:** ggml-org
- **Author:** Google
- **Base:** google/medgemma-2-26B-A4B-it
- **Card license:** other (Gemma / health terms)
- **Category:** vision · medical""",
    ),
    "igorls/gemma-4-12B-it-heretic-GGUF": _card(
        "text", ("general",),
        """GGUF de Gemma 4 12B Instruct después de pasarlo por Heretic, la herramienta que quita la censura sin un ajuste nuevo. El autor es igorls. La ficha publica 0 rechazos en su batería y una divergencia KL de 0,0284 respecto al original: es la medida del autor, no un benchmark de MyDGX. Licencia Gemma.

- **Autor de esta copia:** igorls
- **Base:** Gemma 4 12B Instruct
- **Licencia:** Gemma
- **Categoría:** texto · chat general""",
        """GGUF of Gemma 4 12B Instruct after Heretic, the tool that removes censorship without a new fine-tune. The author is igorls. The card reports 0 refusals on their set and a KL divergence of 0.0284 from the original: that is the author's measurement, not a MyDGX benchmark. Gemma license.

- **Author of this copy:** igorls
- **Base:** Gemma 4 12B Instruct
- **License:** Gemma
- **Category:** text · general chat""",
    ),
    "k2-fsa/OmniVoice": _card(
        "audio", (),
        """OmniVoice es el modelo de texto a voz de k2-fsa. Clona o diseña una voz y la ficha dice que cubre más de 600 idiomas, con una arquitectura al estilo de un modelo de difusión de lenguaje y un Qwen3-0.6B como base. No transcribe.

- **Autor:** k2-fsa
- **Base:** Qwen/Qwen3-0.6B
- **Artículo:** arXiv 2604.00688
- **Categoría:** voz""",
        """OmniVoice is k2-fsa's text-to-speech model. It clones or designs a voice, and the card says it covers more than 600 languages, with a diffusion-language-model style architecture and Qwen3-0.6B as the base. It does not transcribe.

- **Author:** k2-fsa
- **Base:** Qwen/Qwen3-0.6B
- **Paper:** arXiv 2604.00688
- **Category:** speech""",
    ),
    "linjian257/qwen3vl_32b_minimax_h3_int8_convrot_uncensored-by-linjian257": _card(
        "video", (),
        """No es un modelo de vídeo completo ni un chat. Es el codificador de texto Qwen3-VL-32B, cuantizado a INT8 con ConvRot por linjian257, para usarlo dentro del flujo de ComfyUI de MiniMax-H3. La ficha lo describe como una modificación comunitaria de los pesos, más pequeña que el BF16.

- **Autor de la cuantización:** linjian257
- **Se usa con:** MiniMax-H3
- **Licencia de la ficha:** other
- **Categoría:** vídeo · codificador de texto""",
        """This is not a complete video model and not a chat model. It is the Qwen3-VL-32B text encoder, quantized to INT8 with ConvRot by linjian257, for the MiniMax-H3 ComfyUI workflow. The card describes it as a community modification of the weights, smaller than BF16.

- **Quantizer:** linjian257
- **Used with:** MiniMax-H3
- **Card license:** other
- **Category:** video · text encoder""",
    ),
    "llmfan46/gemma-4-31B-it-uncensored-heretic-GGUF": _card(
        "vision", ("general",),
        """GGUF de llmfan46 de Gemma 4 31B Instruct después de quitar la censura con Heretic. La ficha lo marca como modelo de imagen y texto. Es un chat general sin censura, no un ajuste de código ni de medicina. La licencia que declara esta copia es Apache-2.0; el modelo base de Google puede imponer además las condiciones de Gemma.

- **Autor de esta copia:** llmfan46
- **Base:** Gemma 4 31B Instruct
- **Licencia declarada en la ficha:** Apache-2.0
- **Categoría:** visión · chat general""",
        """llmfan46's GGUF of Gemma 4 31B Instruct after Heretic removed the censorship. The card marks it as an image-and-text model. It is an uncensored general chat, not a code or medical fine-tune. This copy declares Apache-2.0; Google's base model may also impose the Gemma terms.

- **Author of this copy:** llmfan46
- **Base:** Gemma 4 31B Instruct
- **License declared on the card:** Apache-2.0
- **Category:** vision · general chat""",
    ),
    "mmp2055/Qwen3.5-35B-A3B-uncensored-bughunter-v8": _card(
        "vision", ("cyber",),
        """Primera versión MoE de la serie bughunter de mmp2055. Es un LoRA sobre el Qwen3.5-35B-A3B sin censura de llmfan46 (Heretic, con el MTP conservado), con el mismo conjunto y los mismos hiperparámetros que bughunter-v7. Cubre bug bounty, pentest web, análisis de tráfico, DFIR, forense de memoria y respuesta a incidentes. Unos 3B activos por token.

- **Autor:** mmp2055
- **Base:** llmfan46/Qwen3.5-35B-A3B-uncensored-heretic-v2-Native-MTP-Preserved
- **Licencia:** Apache-2.0
- **Categoría:** visión · ciberseguridad""",
        """First mixture-of-experts release in mmp2055's bughunter series. It is a LoRA on llmfan46's uncensored Qwen3.5-35B-A3B (Heretic, MTP kept), with the same dataset and hyperparameters as bughunter-v7. It covers bug bounty, web pentesting, traffic analysis, DFIR, memory forensics and incident response. About 3B parameters are active per token.

- **Author:** mmp2055
- **Base:** llmfan46/Qwen3.5-35B-A3B-uncensored-heretic-v2-Native-MTP-Preserved
- **License:** Apache-2.0
- **Category:** vision · cybersecurity""",
    ),
    "mmp2055/Qwen3.8-27B-Uncensored-bughunter-v7": _card(
        "vision", ("cyber",),
        """bughunter-v7 es el ajuste de mmp2055 sobre el Qwen3.8-27B sin censura de OrcaRouter. El conjunto destilado tiene 15.611 unidades y cubre bug bounty, pentest web, análisis de tráfico, DFIR, forense de memoria y respuesta a incidentes. Es la misma receta que v6, pasada al 27B denso y multimodal.

- **Autor:** mmp2055
- **Base:** orcarouter/Qwen3.8-27B-Uncensored
- **Licencia:** Apache-2.0
- **Categoría:** visión · ciberseguridad""",
        """bughunter-v7 is mmp2055's fine-tune of OrcaRouter's uncensored Qwen3.8-27B. The distilled set has 15,611 units and covers bug bounty, web pentesting, traffic analysis, DFIR, memory forensics and incident response. It is the same recipe as v6, moved to the dense multimodal 27B.

- **Author:** mmp2055
- **Base:** orcarouter/Qwen3.8-27B-Uncensored
- **License:** Apache-2.0
- **Category:** vision · cybersecurity""",
    ),
    "orcarouter/Mistral-Large-4-1T-A52B-GGUF": _card(
        "text", ("general",),
        """El archivo medido no es Mistral Large 4. Es el borrador DSpark en Q8 que orcarouter publicó con ese nombre de repositorio: unos 2 GB, para proponer tokens que el modelo grande valida. No sustituye al modelo de un billón de parámetros.

- **Archivo:** Mistral-Large-4-1T-A52B-DSpark-Q8_0.gguf
- **Autor del empaquetado:** orcarouter
- **Categoría:** texto · borrador especulativo""",
        """The measured file is not Mistral Large 4. It is the Q8 DSpark draft that orcarouter published under that repository name: about 2 GB, used to propose tokens that the large model checks. It does not replace the one-trillion-parameter model.

- **File:** Mistral-Large-4-1T-A52B-DSpark-Q8_0.gguf
- **Packaged by:** orcarouter
- **Category:** text · speculative draft""",
    ),
    "mradermacher/Bimo-7B-CyberAgent-GGUF": _card(
        "text", ("cyber", "coding"),
        """GGUF estático de mradermacher de Bimo-7B-CyberAgent, un Qwen2 de 7B de iBimo-o entrenado como agente de auditoría de seguridad, con llamada a herramientas y generación de código. No es el modelo de chat general: está orientado a revisar y actuar sobre cuestiones de seguridad.

- **Cuantización:** mradermacher
- **Autor del modelo:** iBimo-o
- **Base:** iBimo-o/Bimo-7B-CyberAgent
- **Licencia:** Apache-2.0
- **Categoría:** texto · ciberseguridad · código""",
        """mradermacher's static GGUF of Bimo-7B-CyberAgent, a 7B Qwen2 by iBimo-o trained as a security-audit agent, with tool calling and code generation. It is not a general chat model: it is aimed at reviewing and acting on security questions.

- **Quantizer:** mradermacher
- **Model author:** iBimo-o
- **Base:** iBimo-o/Bimo-7B-CyberAgent
- **License:** Apache-2.0
- **Category:** text · cybersecurity · code""",
    ),
    "mradermacher/DeepSeek-V4-Pro-Qwen3.5-9B-UNCENSORED-heretic-GGUF": _card(
        "text", ("reasoning",),
        """GGUF estático de mradermacher de un Qwen3.5-9B al que xtools-at destiló DeepSeek-V4-Pro y luego quitó la censura con Heretic. Es un modelo de razonamiento pequeño y sin censura, no el V4-Pro completo ni un ajuste de ciberseguridad.

- **Cuantización:** mradermacher
- **Base:** xtools-at/DeepSeek-V4-Pro-Qwen3.5-9B-UNCENSORED-heretic
- **Licencia:** Apache-2.0
- **Categoría:** texto · razonamiento""",
        """mradermacher's static GGUF of a Qwen3.5-9B into which xtools-at distilled DeepSeek-V4-Pro and then removed censorship with Heretic. It is a small uncensored reasoning model, not the full V4-Pro and not a cybersecurity fine-tune.

- **Quantizer:** mradermacher
- **Base:** xtools-at/DeepSeek-V4-Pro-Qwen3.5-9B-UNCENSORED-heretic
- **License:** Apache-2.0
- **Category:** text · reasoning""",
    ),
    "mradermacher/QwQ-R1-abliterated-TIES-Qwen2.5-32B-GGUF": _card(
        "text", ("reasoning",),
        """GGUF estático de mradermacher de una fusión TIES hecha por nbeerbower: QwQ y DeepSeek-R1, ambos abliterados, combinados sobre Qwen2.5-32B. El resultado es un modelo de razonamiento de 32B con los rechazos retirados. La fusión es de la comunidad; mradermacher solo cuantiza.

- **Cuantización:** mradermacher
- **Base:** nbeerbower/QwQ-R1-abliterated-TIES-Qwen2.5-32B
- **Categoría:** texto · razonamiento""",
        """mradermacher's static GGUF of a TIES merge by nbeerbower: abliterated QwQ and DeepSeek-R1, combined onto Qwen2.5-32B. The result is a 32B reasoning model with refusals removed. The merge is a community one; mradermacher only quantizes it.

- **Quantizer:** mradermacher
- **Base:** nbeerbower/QwQ-R1-abliterated-TIES-Qwen2.5-32B
- **Category:** text · reasoning""",
    ),
    "nvidia/NVIDIA-Nemotron-3.5-Super-VL-120B-A12B-NVFP4": _card(
        "vision", ("reasoning", "coding"),
        """Nemotron 3.5 Super VL es el modelo de visión y lenguaje de NVIDIA para razonar, programar, usar herramientas y leer documentos o vídeo. El nombre indica 120B totales y 12B activos. Esta copia está en NVFP4, destilada desde el BF16. Mezcla capas Mamba-2, MoE y atención.

- **Autor:** NVIDIA
- **Base:** el mismo modelo en BF16
- **Licencia de la ficha:** other (licencia de NVIDIA)
- **Categoría:** visión · razonamiento · código""",
        """Nemotron 3.5 Super VL is NVIDIA's vision-language model for reasoning, coding, tool use and reading documents or video. The name means 120B total and 12B active. This copy is NVFP4, distilled from the BF16 weights. It mixes Mamba-2 layers, a mixture-of-experts and attention.

- **Author:** NVIDIA
- **Base:** the same model in BF16
- **Card license:** other (NVIDIA license)
- **Category:** vision · reasoning · code""",
    ),
    "nvidia/NVIDIA-Nemotron-3.5-Super-VL-120B-A12B-NVFP4-LiLiCorr": _card(
        "vision", ("reasoning",),
        """No es el Nemotron completo. Es el borrador LiLiCorr de NVIDIA para decodificación especulativa del Nemotron 3.5 Super VL en NVFP4. Acelera al modelo grande; no lo sustituye. Hay que usarlo junto al checkpoint NVFP4 o BF16 de la misma familia.

- **Autor:** NVIDIA
- **Acompaña a:** NVIDIA-Nemotron-3.5-Super-VL-120B-A12B-NVFP4
- **Licencia de la ficha:** other
- **Categoría:** visión · borrador especulativo""",
        """This is not the full Nemotron. It is NVIDIA's LiLiCorr draft for speculative decoding of Nemotron 3.5 Super VL in NVFP4. It speeds up the large model; it does not replace it. Use it together with the NVFP4 or BF16 checkpoint of the same family.

- **Author:** NVIDIA
- **Accompanies:** NVIDIA-Nemotron-3.5-Super-VL-120B-A12B-NVFP4
- **Card license:** other
- **Category:** vision · speculative draft""",
    ),
    "openai/privacy-filter": _card(
        "privacy", (),
        """Privacy Filter es el modelo de OpenAI que marca y enmascara datos personales en un texto. Clasifica token a token. Está pensado para sanear datos en local, antes de enviarlos a otro modelo. No conversa, no genera imagen y no transcribe.

- **Autor:** OpenAI
- **Tarea:** clasificación de tokens
- **Licencia:** Apache-2.0
- **Categoría:** privacidad""",
        """Privacy Filter is OpenAI's model for finding and masking personal data in text. It classifies token by token. It is meant to sanitize data locally, before that data is sent to another model. It does not chat, generate images or transcribe.

- **Author:** OpenAI
- **Task:** token classification
- **License:** Apache-2.0
- **Category:** privacy""",
    ),
    "openai/whisper-large-v3-turbo": _card(
        "audio", (),
        """Whisper large-v3-turbo es el reconocedor de voz de OpenAI. Es large-v3 con menos capas de decodificador, así que transcribe y traduce más rápido a costa de un poco de precisión. Cubre decenas de idiomas. Esta es la copia oficial en Transformers, no la conversión de faster-whisper.

- **Autor:** OpenAI
- **Base:** openai/whisper-large-v3
- **Licencia:** MIT
- **Categoría:** voz · transcripción""",
        """Whisper large-v3-turbo is OpenAI's speech recognizer. It is large-v3 with fewer decoder layers, so it transcribes and translates faster at a small cost in accuracy. It covers dozens of languages. This is the official Transformers copy, not the faster-whisper conversion.

- **Author:** OpenAI
- **Base:** openai/whisper-large-v3
- **License:** MIT
- **Category:** speech · transcription""",
    ),
    "orcarouter/OrcaCyber-Nano-1.0": _card(
        "vision", ("cyber",),
        """OrcaCyber Nano 1.0 es el ajuste de OrcaRouter sobre Qwen3.8-27B para análisis de vulnerabilidades, reproducción, red team e investigación ofensiva. Es multimodal, con contexto de 1M y llamada a funciones. La ficha publica un 98,01 % pass@1 en CyberGym nivel 1: es la cifra del autor, no una medida de MyDGX.

- **Autor:** OrcaRouter
- **Base:** Qwen/Qwen3.8-27B
- **Licencia de la ficha:** other
- **Categoría:** visión · ciberseguridad""",
        """OrcaCyber Nano 1.0 is OrcaRouter's fine-tune of Qwen3.8-27B for vulnerability analysis, reproduction, red teaming and offensive research. It is multimodal, with a 1M context and function calling. The card reports 98.01% pass@1 on CyberGym level 1: that is the author's figure, not a MyDGX measurement.

- **Author:** OrcaRouter
- **Base:** Qwen/Qwen3.8-27B
- **Card license:** other
- **Category:** vision · cybersecurity""",
    ),
    "orcarouter/Qwen4-35B-A3B-abliterated-GGUF": _card(
        "vision", ("general",),
        """GGUF de OrcaRouter del Qwen4-35B-A3B con la dirección de rechazo eliminada. Es el MoE de Qwen de unos 3B activos, en versión abliterada, para chat, código y agentes. No trae un ajuste de ciberseguridad propio: la especialidad no cambia respecto al Qwen4 de origen.

- **Autor de esta copia:** OrcaRouter
- **Base:** Qwen/Qwen4-35B-A3B
- **Licencia:** Apache-2.0
- **Categoría:** visión · chat general""",
        """OrcaRouter's GGUF of Qwen4-35B-A3B with the refusal direction removed. It is Qwen's mixture-of-experts with about 3B parameters active, in an abliterated version, for chat, code and agents. It does not add a cybersecurity fine-tune of its own: the specialty stays that of the original Qwen4.

- **Author of this copy:** OrcaRouter
- **Base:** Qwen/Qwen4-35B-A3B
- **License:** Apache-2.0
- **Category:** vision · general chat""",
    ),
    "peculiar-ragdoll/Cyber-Tiel-Coder-35B-A3B-GGUF": _card(
        "code", ("coding", "cyber"),
        """Cyber-Tiel es el modelo de peculiar-ragdoll para programar como agente, sobre el Ornith 1.5 35B-A3B abliterado de huihui-ai (arquitectura Qwen MoE, unos 3B activos) y con visión. El nombre y la ficha lo orientan a código y a seguridad. Esta copia es el GGUF con matriz de importancia. Los modelos abliterados responden donde otros rechazan.

- **Autor:** peculiar-ragdoll
- **Base:** huihui-ai/Huihui-Ornith-1.5-35B-A3B-abliterated
- **Licencia:** MIT
- **Categoría:** código · ciberseguridad""",
        """Cyber-Tiel is peculiar-ragdoll's model for agentic coding, on huihui-ai's abliterated Ornith 1.5 35B-A3B (a Qwen mixture-of-experts, about 3B active) and with vision. The name and the card aim it at code and security. This copy is the importance-matrix GGUF. Abliterated models answer where others refuse.

- **Author:** peculiar-ragdoll
- **Base:** huihui-ai/Huihui-Ornith-1.5-35B-A3B-abliterated
- **License:** MIT
- **Category:** code · cybersecurity""",
    ),
    "philbert440/Qwen3.8-27B-Uncensored-Cyber-GGUF": _card(
        "vision", ("cyber",),
        """GGUF de philbert440 de su Qwen3.8-27B sin censura, ajustado para contestar preguntas de ciberseguridad ofensiva. Trae el proyector de visión (mmproj) y la cabeza MTP para decodificación especulativa. Es un 27B denso y multimodal.

- **Autor:** philbert440
- **Base:** philbert440/Qwen3.8-27B-Uncensored-Cyber
- **Licencia:** Apache-2.0
- **Categoría:** visión · ciberseguridad""",
        """philbert440's GGUF of their uncensored Qwen3.8-27B, tuned to answer offensive-cybersecurity questions. It includes the vision projector (mmproj) and the MTP head for speculative decoding. It is a dense multimodal 27B.

- **Author:** philbert440
- **Base:** philbert440/Qwen3.8-27B-Uncensored-Cyber
- **License:** Apache-2.0
- **Category:** vision · cybersecurity""",
    ),
    "sentence-transformers/all-MiniLM-L6-v2": _card(
        "embeddings", (),
        """all-MiniLM-L6-v2 es el modelo clásico de sentence-transformers: convierte una frase o un párrafo en un vector de 384 dimensiones para búsqueda semántica y agrupación. Está entrenado sobre MiniLM-L6 y, en la práctica, funciona en inglés. No genera texto.

- **Autor:** sentence-transformers (UKP Lab, Nils Reimers)
- **Base:** nreimers/MiniLM-L6-H384-uncased
- **Licencia:** Apache-2.0
- **Categoría:** embeddings""",
        """all-MiniLM-L6-v2 is the classic sentence-transformers model: it maps a sentence or a paragraph to a 384-dimensional vector for semantic search and clustering. It is trained on MiniLM-L6 and, in practice, works in English. It does not generate text.

- **Author:** sentence-transformers (UKP Lab, Nils Reimers)
- **Base:** nreimers/MiniLM-L6-H384-uncased
- **License:** Apache-2.0
- **Category:** embeddings""",
    ),
    "terrorswift/REDCELL-26B-A4B-OSINT-Cyber-APEX-GGUF": _card(
        "vision", ("cyber",),
        """REDCELL es un ajuste de Gemma 4 26B-A4B para OSINT, inteligencia de amenazas y periodismo de investigación. Es un MoE con unos 4B activos y conserva la visión de Gemma con su mmproj. El autor evita la abliteración a propósito. Su conocimiento llega hasta mayo de 2024.

- **Autor:** terrorswift
- **Base:** unsloth/gemma-4-26B-A4B-it
- **Licencia:** Apache-2.0
- **Categoría:** visión · ciberseguridad""",
        """REDCELL is a fine-tune of Gemma 4 26B-A4B for OSINT, threat intelligence and investigative journalism. It is a mixture-of-experts with about 4B active and keeps Gemma's vision through its mmproj. The author avoids abliteration on purpose. Its knowledge ends around May 2024.

- **Author:** terrorswift
- **Base:** unsloth/gemma-4-26B-A4B-it
- **License:** Apache-2.0
- **Category:** vision · cybersecurity""",
    ),
    "unsloth/GLM-5.3-Flash-GGUF": _card(
        "vision", ("general",),
        """GGUF Dynamic de Unsloth del GLM-5.3-Flash oficial de Z.ai. La ficha de Unsloth lo presenta como el primer GLM nativamente multimodal de esa serie y lo publica para llama.cpp. Es el modelo con sus rechazos de origen, no la variante abliterada de OrcaRouter.

- **Cuantización:** Unsloth
- **Autor:** Z.ai
- **Base:** zai-org/GLM-5.3-Flash
- **Licencia:** MIT
- **Categoría:** visión · chat general""",
        """Unsloth's Dynamic GGUF of Z.ai's official GLM-5.3-Flash. Unsloth's card presents it as the first natively multimodal GLM in that series and publishes it for llama.cpp. This is the model with its original refusals, not OrcaRouter's abliterated variant.

- **Quantizer:** Unsloth
- **Author:** Z.ai
- **Base:** zai-org/GLM-5.3-Flash
- **License:** MIT
- **Category:** vision · general chat""",
    ),
    "unsloth/Kimi-Dev-72B-GGUF": _card(
        "code", ("coding",),
        """GGUF Dynamic de Unsloth de Kimi-Dev-72B, el modelo de Moonshot para resolver issues de software. Moonshot publica un 60,4 % en SWE-bench Verified para el modelo base: es su cifra, no una medida de MyDGX. Es un modelo de código de 72B, no un chat general.

- **Cuantización:** Unsloth
- **Autor:** Moonshot AI, equipo Kimi-Dev
- **Base:** moonshotai/Kimi-Dev-72B
- **Licencia:** MIT
- **Categoría:** código""",
        """Unsloth's Dynamic GGUF of Kimi-Dev-72B, Moonshot's model for resolving software issues. Moonshot reports 60.4% on SWE-bench Verified for the base model: that is their figure, not a MyDGX measurement. It is a 72B code model, not a general chat.

- **Quantizer:** Unsloth
- **Author:** Moonshot AI, Kimi-Dev team
- **Base:** moonshotai/Kimi-Dev-72B
- **License:** MIT
- **Category:** code""",
    ),
    "unsloth/Qwen3.8-27B-GGUF": _card(
        "vision", ("general",),
        """GGUF Dynamic de Unsloth del Qwen3.8-27B oficial de Alibaba. Es un modelo denso de 27B para chat general, código y razonamiento, multimodal y con la censura de origen.

- **Cuantización:** Unsloth
- **Autor:** Qwen, Alibaba
- **Base:** Qwen/Qwen3.8-27B
- **Licencia:** Apache-2.0
- **Categoría:** visión · chat general""",
        """Unsloth's Dynamic GGUF of Alibaba's official Qwen3.8-27B. It is a dense 27B model for general chat, code and reasoning, multimodal and with the original censorship.

- **Quantizer:** Unsloth
- **Author:** Qwen, Alibaba
- **Base:** Qwen/Qwen3.8-27B
- **License:** Apache-2.0
- **Category:** vision · general chat""",
    ),
    "unsloth/Qwen3.8-Flash-Next-GGUF": _card(
        "vision", ("general",),
        """GGUF Dynamic de Unsloth de Qwen3.8-Flash-Next, el MoE multimodal y más rápido de la serie Qwen3.8. La ficha de Unsloth incluye la cabeza MTP para decodificación especulativa. Es el modelo oficial cuantizado, no la copia abliterada de SC117.

- **Cuantización:** Unsloth
- **Autor:** Qwen, Alibaba
- **Base:** Qwen/Qwen3.8-Flash-Next
- **Licencia de la ficha:** other
- **Categoría:** visión · chat general""",
        """Unsloth's Dynamic GGUF of Qwen3.8-Flash-Next, the faster multimodal mixture-of-experts in the Qwen3.8 series. Unsloth's card includes the MTP head for speculative decoding. This is the official model, quantized, not SC117's abliterated copy.

- **Quantizer:** Unsloth
- **Author:** Qwen, Alibaba
- **Base:** Qwen/Qwen3.8-Flash-Next
- **Card license:** other
- **Category:** vision · general chat""",
    ),
    "Qwen/Qwen3-4B-Instruct-2507": _card(
        "text", ("general",),
        """Qwen3-4B-Instruct-2507 es un modelo pequeño de chat de Alibaba, sin modo de razonamiento. Sigue instrucciones, usa herramientas y responde rápido en varios idiomas, así que encaja en asistentes de voz y tareas ligeras. Admite hasta 256K tokens de contexto.

- **Autor:** Qwen
- **Licencia:** Apache-2.0
- **Categoría:** texto · chat general""",
        """Qwen3-4B-Instruct-2507 is a small chat model from Alibaba without a thinking mode. It follows instructions, uses tools and answers quickly in several languages, so it suits voice assistants and light tasks. It supports up to 256K tokens of context.

- **Author:** Qwen
- **License:** Apache-2.0
- **Category:** text · general chat""",
    ),
    "Qwen/Qwen3-8B-AWQ": _card(
        "text", ("general",),
        """Qwen3-8B es un modelo de chat de Alibaba que puede responder directamente o razonar antes. Usa herramientas y cubre más de 100 idiomas y dialectos. Esta es la copia oficial cuantizada a 4 bits con AWQ, con 32K tokens de contexto nativo.

- **Autor:** Qwen
- **Base:** Qwen/Qwen3-8B
- **Licencia:** Apache-2.0
- **Categoría:** texto · chat general""",
        """Qwen3-8B is a chat model from Alibaba that can answer directly or reason first. It uses tools and covers more than 100 languages and dialects. This is the official copy quantized to 4 bits with AWQ, with 32K tokens of native context.

- **Author:** Qwen
- **Base:** Qwen/Qwen3-8B
- **License:** Apache-2.0
- **Category:** text · general chat""",
    ),
    "TMElyralab/MuseTalk-1.5": _card(
        "video", (),
        """MuseTalk sincroniza los labios de una cara con un audio. Recibe un vídeo o una imagen de la persona y la voz, y devuelve el vídeo con la boca ajustada. Funciona en tiempo real y con varios idiomas. Sirve para avatares y doblaje; no genera escenas desde texto.

- **Autor:** TMElyralab
- **Licencia:** MIT
- **Categoría:** vídeo · sincronización labial""",
        """MuseTalk syncs a face's lips to an audio track. It takes a video or image of the person plus the speech and returns the video with the mouth adjusted. It runs in real time and handles several languages. Use it for avatars and dubbing; it does not generate scenes from text.

- **Author:** TMElyralab
- **License:** MIT
- **Category:** video · lip sync""",
    ),
    "banyohavlusu23/Qwen4-35B-A3B-Fable-5-Coding-Distilled-GGUF": _card(
        "code", ("coding",),
        """Ajuste de Qwen4-35B-A3B para programar y depurar, destilado de trazas de código de Fable 5. Es un MoE con unos 3B activos y admite llamada a herramientas, así que sirve para agentes como OpenCode o Cline. No está orientado a seguridad.

- **Autor:** banyohavlusu23
- **Base:** Qwen/Qwen4-35B-A3B
- **Licencia:** Apache-2.0
- **Categoría:** código""",
        """Fine-tune of Qwen4-35B-A3B for coding and debugging, distilled from Fable 5 code traces. It is a mixture-of-experts with about 3B active and supports tool calling, so it works with agents such as OpenCode or Cline. It is not aimed at security.

- **Author:** banyohavlusu23
- **Base:** Qwen/Qwen4-35B-A3B
- **License:** Apache-2.0
- **Category:** code""",
    ),
    "mozophe/Qwen-Image-2.1-PE-MTP-GGUF": _card(
        "text", ("writing",),
        """Mejorador de prompts de Qwen-Image 2.1: convierte una idea corta en una descripción detallada para generar o editar imágenes. No genera la imagen ni es un chat general. Es un Qwen3.5 9B ajustado, en GGUF y con cabeza MTP para acelerar la respuesta.

- **Autor:** mozophe
- **Base:** Qwen/Qwen-Image-2.1-PE-T2I y Qwen/Qwen-Image-2.1-PE-I2I
- **Licencia:** Qwen Research
- **Categoría:** texto · prompts de imagen""",
        """Prompt enhancer for Qwen-Image 2.1: it turns a short idea into a detailed description for generating or editing images. It does not draw the image and is not a general chat model. It is a fine-tuned Qwen3.5 9B in GGUF, with an MTP head for faster output.

- **Author:** mozophe
- **Base:** Qwen/Qwen-Image-2.1-PE-T2I and Qwen/Qwen-Image-2.1-PE-I2I
- **License:** Qwen Research
- **Category:** text · image prompts""",
    ),
    "pyannote/speaker-diarization-community-1": _card(
        "audio", (),
        """Diarización de pyannote: separa quién habla y cuándo en una grabación. Trabaja con audio mono a 16 kHz y devuelve los turnos de cada hablante. No transcribe; se combina con un modelo como Whisper para saber qué dijo cada uno.

- **Autor:** pyannote
- **Licencia:** CC-BY-4.0
- **Categoría:** voz · diarización""",
        """pyannote's diarization pipeline: it tells apart who speaks and when in a recording. It works on 16 kHz mono audio and returns each speaker's turns. It does not transcribe; combine it with a model such as Whisper to know what each person said.

- **Author:** pyannote
- **License:** CC-BY-4.0
- **Category:** speech · diarization""",
    ),
}


def _facts(
    *, uncensored: bool | None = None, method: tuple[str, str] | None = None, **published: Any,
) -> dict[str, Any]:
    """`published` holds model_card fields that read the same in both languages."""
    return {"uncensored": uncensored, "method": method, "published": published}


# (es, en) facts the gateway adds to /v1/models. Only what the model's own card or its published weights state.
MODEL_FACTS: dict[str, dict[str, Any]] = {
    "Qwen/Qwen3-4B-Instruct-2507": _facts(license="apache-2.0", native_context_length=262144),
    "Qwen/Qwen3-8B-AWQ": _facts(
        base_model="Qwen/Qwen3-8B", license="apache-2.0", parameters_b=8.2, native_context_length=32768,
    ),
    "ResembleAI/chatterbox": _facts(parameters_b=0.5),
    "TMElyralab/MuseTalk-1.5": _facts(source="https://huggingface.co/TMElyralab/MuseTalk", license="mit"),
    "bartowski/huihui-ai_Qwen3-Coder-Next-abliterated-GGUF": _facts(
        uncensored=True,
        method=("Abliteración de huihui-ai", "Abliteration by huihui-ai"),
        parameters_b=80.0, active_parameters_b=3.0,
    ),
    "dropbox-dash/faster-whisper-large-v3-turbo": _facts(base_model="openai/whisper-large-v3-turbo", parameters_b=0.81),
    "ggml-org/Inkling-2-Mini-GGUF": _facts(parameters_b=26.1, license="apache-2.0"),
    "gpustack/bge-reranker-v2-m3-GGUF": _facts(parameters_b=0.57),
    "k2-fsa/OmniVoice": _facts(parameters_b=0.61),
    "openai/privacy-filter": _facts(parameters_b=1.4),
    "openai/whisper-large-v3-turbo": _facts(parameters_b=0.81),
    "second-state/All-MiniLM-L6-v2-Embedding-GGUF": _facts(parameters_b=0.023),
    "AlicanKiraz0/Cybersecurity-BaronLLM_Offensive_Security_LLM_Q6_K_GGUF": _facts(
        uncensored=False,
        method=("Ninguno: conserva límites de seguridad y los refuerza con RLHF", "None: it keeps safety limits and reinforces them with RLHF"),
    ),
    "Blackfrost-AI/Qwen3.8-27B-ABLITERATED-GGUF": _facts(
        uncensored=True,
        method=("Abliteración; según su ficha aún rechaza 11 de 450 peticiones de prueba", "Abliteration; per its card it still refuses 11 of 450 test requests"),
    ),
    "BoldingBuilds/orcarouter_GLM-5.3-Flash-Uncensored-GGUF": _facts(
        uncensored=True, method=("Abliteración de OrcaRouter", "Abliteration by OrcaRouter"),
    ),
    "DavidAU/Qwen3.8-40B-Ultimate-Heretic-Uncensored-Turbo-Brilliance-50x-AGI-NEO-GGUF": _facts(
        uncensored=True, method=("Heretic sobre el 27B, antes de ampliarlo y volver a entrenarlo", "Heretic on the 27B, before expanding and retraining it"),
    ),
    "SC117/Qwen3.8-Flash-Next-GSQ-RCO-abliterated-GGUF": _facts(
        uncensored=True, method=("Abliteración: 144 tensores sustituidos en el modelo ya cuantizado", "Abliteration: 144 tensors replaced in the already quantized model"),
    ),
    "azminawwar/huihui-ai_Huihui-Qwen3.5-0.8B-abliterated_Ultimate-Offensive-Red-Team": _facts(
        uncensored=True, method=("Abliteración, heredada de la base de huihui-ai", "Abliteration, inherited from huihui-ai's base"),
    ),
    "bartowski/DeepSeek-R1-Distill-Qwen-32B-abliterated-GGUF": _facts(
        uncensored=True, method=("Abliteración de huihui-ai", "Abliteration by huihui-ai"),
    ),
    "bartowski/cognitivecomputations_Dolphin-Mistral-24B-Venice-Edition-GGUF": _facts(
        uncensored=True, method=("Ajuste de Dolphin; las normas las pone el prompt de sistema", "Dolphin fine-tune; the system prompt sets the rules"),
    ),
    "dealignai/Qwen4-35B-A3B-UNCENSORED-GGUF": _facts(
        uncensored=True, method=("Rechazos eliminados en los pesos", "Refusals removed from the weights"),
    ),
    "gghfez/gpt-oss-120b-Derestricted.MXFP4_MOE-gguf": _facts(
        uncensored=True, method=("Abliteración biproyectada que conserva la norma, de Arli AI", "Norm-preserving biprojected abliteration, by Arli AI"),
    ),
    "igorls/gemma-4-12B-it-heretic-GGUF": _facts(
        uncensored=True,
        method=("Heretic; según su ficha, 0 rechazos de 100 (el original, 99)", "Heretic; per its card, 0 refusals out of 100 (the original, 99)"),
    ),
    "llmfan46/gemma-4-31B-it-uncensored-heretic-GGUF": _facts(
        uncensored=True,
        method=("Heretic (ARA); según su ficha, 10 rechazos de 100 (el original, 99)", "Heretic (ARA); per its card, 10 refusals out of 100 (the original, 99)"),
    ),
    "mradermacher/QwQ-R1-abliterated-TIES-Qwen2.5-32B-GGUF": _facts(
        uncensored=True, method=("Abliteración, heredada del DeepSeek-R1 de huihui-ai que fusiona", "Abliteration, inherited from the huihui-ai DeepSeek-R1 it merges"),
    ),
    "orcarouter/Qwen4-35B-A3B-abliterated-GGUF": _facts(
        uncensored=True, method=("Abliteración", "Abliteration"),
    ),
    "Blackfrost-AI/Cyber-Frost-35B-NVFP4": _facts(
        method=(
            "Ablación parcial de rechazos más LoRA; según su ficha aún rechaza 105 de 443 peticiones de prueba",
            "Partial refusal ablation plus LoRA; per its card it still refuses 105 of 443 test requests",
        ),
    ),
    "IMPERUM/Imperum-CybersecurityLLM-v1.0-GGUF": _facts(
        uncensored=False,
        method=("Ninguno: ajuste supervisado sobre la base sin abliterar", "None: supervised fine-tune on the non-abliterated base"),
    ),
    "mmp2055/Qwen3.5-35B-A3B-uncensored-bughunter-v8": _facts(
        uncensored=True,
        method=("Base con Heretic y LoRA de ciberseguridad", "Heretic base plus a cybersecurity LoRA"),
    ),
    "mmp2055/Qwen3.8-27B-Uncensored-bughunter-v7": _facts(
        uncensored=True,
        method=("Base sin censura de OrcaRouter y LoRA de ciberseguridad", "OrcaRouter's uncensored base plus a cybersecurity LoRA"),
    ),
    "mradermacher/DeepSeek-V4-Pro-Qwen3.5-9B-UNCENSORED-heretic-GGUF": _facts(
        uncensored=True,
        method=("Heretic (abliteración automática)", "Heretic (automatic abliteration)"),
    ),
    "peculiar-ragdoll/Cyber-Tiel-Coder-35B-A3B-GGUF": _facts(
        uncensored=True,
        method=("Abliteración, heredada de la base de huihui-ai", "Abliteration, inherited from huihui-ai's base"),
    ),
    "philbert440/Qwen3.8-27B-Uncensored-Cyber-GGUF": _facts(
        uncensored=True,
        method=("Rechazos eliminados en los pesos, orientado a ciberseguridad", "Refusals removed from the weights, aimed at cybersecurity"),
    ),
    "terrorswift/REDCELL-26B-A4B-OSINT-Cyber-APEX-GGUF": _facts(
        uncensored=False,
        method=("Ninguno, a propósito: el autor evita la abliteración", "None, on purpose: the author avoids abliteration"),
    ),
}


def _profile_of(key: str) -> dict[str, Any] | None:
    return PROFILES.get(SAME_MODEL.get(key, key)) or (MMS_PROFILE if MMS_TTS_REPO.fullmatch(key) else None)


def model_facts(key: str) -> dict[str, Any]:
    """Speciality, training data, tool calling and uncensoring in the request language; unknown facts are left out."""
    facts = MODEL_FACTS.get(key) or _facts()
    profile = _profile_of(key) or {}
    index = 1 if active_request_language() == "en" else 0

    def text(value: tuple[str, str] | None) -> str | None:
        return value[index] if value else None

    values = {
        "specialization": text(profile.get("specialization")),
        "training_data": text(profile.get("training")),
        "tool_calling": profile.get("tools"),
        "tool_calling_notes": text(profile.get("tools_note")),
        "uncensored": facts["uncensored"],
        "uncensored_method": text(facts["method"]),
    }
    return {**facts["published"], **{name: value for name, value in values.items() if value is not None}}


def _profile_lines(key: str) -> list[tuple[str, str]]:
    """(label, value) in the request language, for the cards people read."""
    facts = model_facts(key)
    if "specialization" not in facts:
        return []
    english = active_request_language() == "en"
    tools, note = facts.get("tool_calling"), facts.get("tool_calling_notes", "")
    answer = "" if tools is None else ("Yes" if english else "Sí") if tools else "No"
    detail = f"{answer}: {note}" if answer and note else answer or f"{note[:1].upper()}{note[1:]}"
    lines = [
        ("Speciality" if english else "Especialidad", facts["specialization"]),
        ("Training data" if english else "Datos de entrenamiento", facts["training_data"]),
    ]
    # A bare "no" is only noise on voices, images and embeddings; chat models carry a note.
    if tools or note:
        lines.append(("Tool calling" if english else "Llamada a herramientas", detail))
    return lines


def profile_sentences(key: str) -> str:
    """The same facts as plain sentences, for clients that only read `description`."""
    return " ".join(f"{label}: {value}." for label, value in _profile_lines(key))


def _publish(card: dict[str, Any], key: str) -> dict[str, Any]:
    language = active_request_language()
    text = card["en"] if language == "en" else card["es"]
    lines = [f"- **{label}:** {value}" for label, value in _profile_lines(key)]
    return {
        "category": card["category"],
        "specialties": list(card["specialties"]),
        "description": "\n".join([text.rstrip(), *lines]),
        "author": str(card.get("author") or ""),
    }


MMS_TTS_REPO = re.compile(r"facebook/mms-tts-[a-z]{3}(?:-(?:script|dialect)_[a-z]+)?")
# Every Meta MMS language shares one card; the language is in the repo id.
MMS_TTS_CARD = _card(
    "audio", (),
    """Voz de texto a voz del proyecto Massively Multilingual Speech de Meta para un solo idioma, el que indica el código al final del nombre. Es un VITS de una sola voz, de unos 36M de parámetros, que genera audio a 16 kHz. No clona voces; MyDGX ignora la voz de referencia. Algunos idiomas se leen pasando antes el texto a alfabeto latino con uroman, de Ulf Hermjakob (USC ISI). En tibetano, los signos sánscritos de los mantras (ཾ, ྃ, ཎ) se leen con su equivalente tibetano. Las cifras no se leen.

- **Autor:** Meta AI
- **Licencia:** CC-BY-NC-4.0, solo uso no comercial
- **Categoría:** voz · multilingüe""",
    """Text-to-speech voice from Meta's Massively Multilingual Speech project for a single language, given by the code at the end of the name. It is a single-voice VITS model with about 36M parameters that outputs 16 kHz audio. It does not clone voices; MyDGX ignores the reference voice. Some languages are read after romanizing the text with uroman, by Ulf Hermjakob (USC ISI). In Tibetan, Sanskrit signs used in mantras (ཾ, ྃ, ཎ) are read as their Tibetan equivalents. Digits are not read.

- **Author:** Meta AI
- **License:** CC-BY-NC-4.0, non-commercial use only
- **Category:** speech · multilingual""",
)


# Quantized copies whose own card says nothing: they share the original model's card.
SAME_MODEL = {
    "gpustack/bge-m3-GGUF": "BAAI/bge-m3",
    "gpustack/bge-reranker-v2-m3-GGUF": "BAAI/bge-reranker-v2-m3",
    "second-state/All-MiniLM-L6-v2-Embedding-GGUF": "sentence-transformers/all-MiniLM-L6-v2",
}


def curated_model_card(repo_id: str) -> dict[str, Any] | None:
    card = CARDS.get(SAME_MODEL.get(repo_id, repo_id)) or (MMS_TTS_CARD if MMS_TTS_REPO.fullmatch(repo_id) else None)
    return _publish(card, repo_id) if card else None


# Benchmark rows that are not a Hugging Face repo id. The page otherwise has nothing to show.
BENCHMARK_CARDS: dict[str, dict[str, Any]] = {
    "ollama:nemotron-3.5-super:120b-a12b": {
        **_card(
            "vision", ("reasoning", "coding"),
            """Nemotron 3.5 Super es el modelo de NVIDIA para razonar, programar y usar herramientas. Esta copia es el GGUF Q4 que sirve Ollama, no la NVFP4. Es un híbrido de Mamba-2, mezcla de expertos y atención. El nombre 120B-A12B indica 120.000 millones de parámetros totales y 12.000 millones activos; Ollama declara 123,6B. El runtime local le marca visión, herramientas y razonamiento, con un contexto de un millón de tokens.

- **Origen:** Ollama, archivo nemotron-3.5-super Q4
- **Autor:** NVIDIA
- **Categoría:** visión · razonamiento · código""",
            """Nemotron 3.5 Super is NVIDIA's model for reasoning, coding and tool use. This copy is the Q4 GGUF served by Ollama, not the NVFP4 one. It is a hybrid of Mamba-2, a mixture-of-experts and attention. The name 120B-A12B means 120 billion total parameters and 12 billion active; Ollama reports 123.6B. The local runtime marks vision, tools and reasoning, with a one-million-token context.

- **Origin:** Ollama, file nemotron-3.5-super-q4_K_M.gguf
- **Author:** NVIDIA
- **Category:** vision · reasoning · code""",
        ),
        "author": "NVIDIA",
    },
    # Name of MyDGX's resident Whisper service while it has no checkpoint loaded.
    "huggingface:whisper": {
        **_card(
            "audio", (),
            """Whisper es el reconocedor de voz de OpenAI. Transcribe audio a texto en decenas de idiomas y puede traducirlo al inglés. MyDGX lo mantiene como servicio propio; no sintetiza voz.

- **Autor:** OpenAI
- **Categoría:** voz · transcripción""",
            """Whisper is OpenAI's speech recognizer. It transcribes audio to text in dozens of languages and can translate it into English. MyDGX keeps it as its own service; it does not synthesize speech.

- **Author:** OpenAI
- **Category:** speech · transcription""",
        ),
        "author": "OpenAI",
    },
    "ollama:deepseek-coder:6.7b": {
        **_card(
            "code", ("coding",),
            """deepseek-coder:6.7b es la copia de Ollama de DeepSeek Coder 6.7B, cuantizada en Q4. Sirve para completar código. El runtime local la declara como arquitectura Llama, con un contexto de 16.384 tokens, y no le marca herramientas ni visión.

- **Origen:** biblioteca de Ollama
- **Autor:** DeepSeek
- **Categoría:** código""",
            """deepseek-coder:6.7b is Ollama's copy of DeepSeek Coder 6.7B, quantized to Q4. It completes code. The local runtime reports a Llama architecture, a context of 16,384 tokens, and neither tools nor vision.

- **Origin:** Ollama library
- **Author:** DeepSeek
- **Category:** code""",
        ),
        "author": "DeepSeek",
    },
    "ollama:llama3.2:3b": {
        **_card(
            "text", ("general",),
            """llama3.2:3b es la copia de Ollama de Llama 3.2 3B de Meta, cuantizada en Q4. Es un chat pequeño y el runtime local le marca herramientas. Declara 3,2B, arquitectura Llama y un contexto de 131.072 tokens. La licencia es la Llama 3.2 Community License.

- **Origen:** biblioteca de Ollama
- **Autor:** Meta
- **Categoría:** texto · chat general""",
            """llama3.2:3b is Ollama's copy of Meta's Llama 3.2 3B, quantized to Q4. It is a small chat model and the local runtime marks tools. It reports 3.2B, a Llama architecture and a context of 131,072 tokens. The license is the Llama 3.2 Community License.

- **Origin:** Ollama library
- **Author:** Meta
- **Category:** text · general chat""",
        ),
        "author": "Meta",
    },
    "huggingface:paramita": {
        **_card(
            "text", ("general",),
            """Paramita es el proyecto de chat de RAGKit que el gateway publica como modelo.

No es un repositorio de Hugging Face: esa búsqueda no encuentra nada. La ficha del benchmark solo conserva el nombre que le dio el runtime, RAGKit Paramita.

- **Origen:** proyecto local de RAGKit
- **Categoría:** texto · chat""",
            """Paramita is the RAGKit chat project the gateway publishes as a model.

It is not a Hugging Face repository: that lookup finds nothing. The benchmark card only keeps the name the runtime gave it, RAGKit Paramita.

- **Origin:** local RAGKit project
- **Category:** text · chat""",
        ),
        "author": "RAGKit",
    },
    "comfyui:flux1-schnell-fp8.safetensors": {
        **_card(
            "image", (),
            """FLUX.1 Schnell FP8 es el modelo de imagen de Black Forest Labs que ComfyUI usa para generar una imagen a partir de texto en pocos pasos. Esta medición es el archivo flux1-schnell-fp8.safetensors. La licencia es Apache-2.0. No escribe texto dentro de la imagen.

- **Autor:** Black Forest Labs
- **Licencia:** Apache-2.0
- **Categoría:** imagen""",
            """FLUX.1 Schnell FP8 is Black Forest Labs' image model that ComfyUI uses to generate an image from text in a few steps. This measurement is the file flux1-schnell-fp8.safetensors. The license is Apache-2.0. It does not render text inside the image.

- **Author:** Black Forest Labs
- **License:** Apache-2.0
- **Category:** image""",
        ),
        "author": "Black Forest Labs",
    },
    "comfyui:ltx-2.5": {
        **_card(
            "video", (),
            """Este resultado es el LTX-2.5 destilado de Lightricks tal como lo carga ComfyUI: el transformador de 22B en INT8, el codificador de texto Gemma 4 12B, los VAE de vídeo y de audio y el escalador espacial. Genera vídeo con audio. La licencia de comunidad no es Apache ni MIT.

- **Autor:** Lightricks
- **Licencia:** LTX-2 Community
- **Categoría:** vídeo""",
            """This result is Lightricks' distilled LTX-2.5 as ComfyUI loads it: the 22B transformer in INT8, the Gemma 4 12B text encoder, the video and audio VAEs and the spatial upscaler. It generates video with audio. The community license is not Apache or MIT.

- **Author:** Lightricks
- **License:** LTX-2 Community
- **Category:** video""",
        ),
        "author": "Lightricks",
    },
    "comfyui:minimax-h3-10eros": {
        **_card(
            "video", (),
            """Este resultado es el vídeo MiniMax-H3 con 10Eros-Max v1.0 de TenStrip: el transformador turbo de 8 pasos en INT8, el codificador Qwen3-VL 32B sin censura de linjian257 y los VAE de vídeo y de audio. No es el MiniMax-H3 oficial. La ficha lo orienta a contenido adulto.

- **Autor:** TenStrip, sobre MiniMax-H3
- **Categoría:** vídeo""",
            """This result is the MiniMax-H3 video stack with TenStrip's 10Eros-Max v1.0: the 8-step turbo transformer in INT8, linjian257's uncensored Qwen3-VL 32B text encoder, and the video and audio VAEs. It is not the official MiniMax-H3. The card aims it at adult content.

- **Author:** TenStrip, on MiniMax-H3
- **Category:** video""",
        ),
        "author": "TenStrip",
    },
    "comfyui:qwen-image-uncensored": {
        **_card(
            "image", (),
            """Este resultado es Qwen-Image 2.1 sin censura de ChatR Labs: los pesos INT8 ya fusionados, el LoRA Turbo de 8 pasos, el codificador Qwen3-VL 8B y el VAE. Genera y edita imagen. El modelo base sigue siendo el de Qwen.

- **Autor:** ChatR Labs, sobre Qwen-Image 2.1
- **Categoría:** imagen""",
            """This result is ChatR Labs' uncensored Qwen-Image 2.1: the already merged INT8 weights, the 8-step Turbo LoRA, the Qwen3-VL 8B text encoder and the VAE. It generates and edits images. The base model is still Qwen's.

- **Author:** ChatR Labs, on Qwen-Image 2.1
- **Category:** image""",
        ),
        "author": "ChatR Labs",
    },
    "comfyui:wan2.1_t2v_1.3B_bf16.safetensors": {
        **_card(
            "video", (),
            """Wan 2.1 T2V 1.3B es el modelo de texto a vídeo de Alibaba que ComfyUI usa aquí. Esta medición junta el transformador BF16 de 1,3B, el codificador de texto UMT5-XXL en FP8 y el VAE de Wan. Hace clips cortos y no lleva audio. La licencia es Apache-2.0.

- **Autor:** Alibaba
- **Licencia:** Apache-2.0
- **Categoría:** vídeo""",
            """Wan 2.1 T2V 1.3B is Alibaba's text-to-video model that ComfyUI uses here. This measurement combines the 1.3B BF16 transformer, the UMT5-XXL text encoder in FP8 and the Wan VAE. It makes short clips and has no audio. The license is Apache-2.0.

- **Author:** Alibaba
- **License:** Apache-2.0
- **Category:** video""",
        ),
        "author": "Alibaba",
    },
}


def benchmark_curated_card(source: str, source_id: str) -> dict[str, Any] | None:
    key = source_id if source_id in CARDS else f"{source}:{source_id}"
    card = CARDS.get(key) or BENCHMARK_CARDS.get(key)
    return _publish(card, key) if card else None
