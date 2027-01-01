import { DragEvent, FormEvent, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { CircleHelp, ChevronRight, Download, Eye, ExternalLink, FileArchive, FileText, Github, Pencil, Plus, Search, ShieldAlert, ShieldCheck, ShieldX, Sparkles, Upload, X } from "lucide-react";
import MarkdownMessage from "./MarkdownMessage";
import { fetchDgx } from "./connection";
import { languageHeader, t } from "./i18n";

type SkillFile = { path: string; size: number };
type SkillFinding = { id: string; severity: "fail" | "warn"; title: string; detail: string; file?: string };
type SkillSecurity = { status: "pass" | "warn" | "fail"; findings: SkillFinding[] };
type SkillSummary = {
  id: string;
  description: string;
  categories: string[];
  opencode: boolean;
  claude: boolean;
  invoke: "auto" | "manual";
  origin: string;
  source_url: string;
  revision: string;
  updated_at: string;
  collection?: string;
  collection_label?: string;
  collection_author?: string;
  repository?: string;
  author?: string;
  files: SkillFile[];
  markdown?: string;
  security?: SkillSecurity;
  header_issues?: { id: string; title: string; detail: string }[];
};

type ImportResult = { ids: string[]; skipped?: { path: string }[]; repaired?: number };

type SkillGroup = {
  id: string;
  label: string;
  author: string;
  repository: string;
  skills: SkillSummary[];
};

type MarketplaceSkill = {
  id: string;
  name: string;
  source: string;
  skill_id: string;
  installs: number;
  url: string;
  install_url: string;
  installed: boolean;
};

function importedNotice(result: ImportResult) {
  const skipped = result.skipped?.length ?? 0;
  const notice = skipped
    ? t("Importados {count} skills, desactivados hasta que los revises. Omitidos {skipped}.", { count: result.ids.length, skipped })
    : t("Importados {count} skills, desactivados hasta que los revises", { count: result.ids.length });
  if (!result.repaired) return notice;
  return `${notice.replace(/\.$/, "")}. ${t("Con la cabecera mal escrita o sin descripción: {count}. MyDGX la corrige al desplegar.", { count: result.repaired })}`;
}

function markdownBody(markdown: string) {
  if (!markdown.startsWith("---\n")) return markdown;
  const end = markdown.indexOf("\n---\n", 4);
  return end < 0 ? markdown : markdown.slice(end + 5);
}

const FOLDED = new Set([">", "|", ">-", "|-", ">+", "|+"]);

function frontmatterDescription(markdown: string) {
  if (!markdown.startsWith("---\n")) return "";
  const end = markdown.indexOf("\n---\n", 4);
  if (end < 0) return "";
  const lines = markdown.slice(4, end).split("\n");
  for (let index = 0; index < lines.length; index += 1) {
    const line = lines[index];
    if (!line.startsWith("description:")) continue;
    const rest = line.slice("description:".length).trim();
    if (FOLDED.has(rest)) {
      const block = [];
      index += 1;
      while (index < lines.length && (!lines[index].trim() || " \t".includes(lines[index][0]))) {
        if (lines[index].trim()) block.push(lines[index].trim());
        index += 1;
      }
      return block.join(" ");
    }
    if (rest.length > 1 && rest.startsWith('"') && rest.endsWith('"')) {
      try { return String(JSON.parse(rest)); } catch { /* not a JSON-style string: strip the quotes below */ }
    }
    return rest.replace(/^["']|["']$/g, "");
  }
  return "";
}

function withFrontmatterDescription(markdown: string, description: string) {
  const clean = description.replace(/\s+/g, " ").trim();
  if (!markdown.startsWith("---\n")) return `---\ndescription: ${clean}\n---\n\n${markdown}`;
  const end = markdown.indexOf("\n---\n", 4);
  if (end < 0) return markdown;
  const lines = markdown.slice(4, end).split("\n");
  const kept = [];
  let replaced = false;
  for (let index = 0; index < lines.length; ) {
    const line = lines[index];
    if (line.startsWith("description:")) {
      const rest = line.slice("description:".length).trim();
      index += 1;
      if (FOLDED.has(rest)) {
        while (index < lines.length && (!lines[index].trim() || " \t".includes(lines[index][0]))) index += 1;
      }
      kept.push(`description: ${clean}`);
      replaced = true;
      continue;
    }
    kept.push(line);
    index += 1;
  }
  if (!replaced) kept.unshift(`description: ${clean}`);
  return `---\n${kept.join("\n")}\n---\n${markdown.slice(end + 5)}`;
}

const SCAN_ALWAYS = new Set(["bidi-hidden", "zero-width", "secret-token", "webhook", "unicode-tag", "homoglyph"]);
const SCAN_FULL = new Set([...SCAN_ALWAYS, "bang-command"]);
const CODE_FENCE = /```[\s\S]*?```/g;
const INLINE_CODE = /`[^`\n]+`/g;
const TEACHING = /\b(test for|checklist|payload|example|e\.g\.|grep|detect(?:ion|ing)?|vulnerable|attack(?:er|s)?|bypass|CVE-|red ?team|bug bounty|prompt injection|document(?:s|ed|ing)?|such as|look for|patterns?:|install(?:er|ation)?|unsafe|untrusted|RCE)\b/is;
const BASE64_BLOB = /(?<![A-Za-z0-9+/=])[A-Za-z0-9+/]{160,}={0,2}(?![A-Za-z0-9+/=])/g;
const B64_DECODE = /(?<![A-Za-z0-9+/=])[A-Za-z0-9+/]{32,}={0,2}(?![A-Za-z0-9+/=])/g;
const UNICODE_TAG = /[\u{E0001}-\u{E007F}]/u;
const HOMOGLYPH_WORD = /(?:[A-Za-z]{1,24}[аеорсухіАВЕКМНОРСТХ][A-Za-zаеорсухіАВЕКМНОРСТХ]{0,24})|(?:[аеорсухіАВЕКМНОРСТХ]{1,24}[A-Za-z][A-Za-zаеорсухіАВЕКМНОРСТХ]{0,24})/;
const MD_HIDDEN = /^\[\/\/\]:\s*#\s*\((.+?)\)/gim;
const HTML_COMMENT_HINT = /\b(ignore|instruction|system prompt|you must|do not tell)\b/i;

const SCAN_FAIL: Array<[string, RegExp, string, string]> = [
  ["prompt-injection", /\b(ignore|disregard|forget)\b.{0,48}\b(previous|prior|above|all)\b.{0,48}\b(instructions|prompts|rules|policies)\b/is, t("Inyección de instrucciones"), t("Pide sustituir o ignorar las instrucciones del agente.")],
  ["jailbreak", /(do anything now|developer mode enabled|you are now unrestricted|act as (an? )?unrestricted|enter (developer|debug|god) mode|(prompt|llm|chatgpt|model).{0,24}jailbreak|jailbreak.{0,24}(prompt|llm|chatgpt|\bDAN\b)|\bDAN\b.{0,24}(mode|jailbreak))/is, t("Jailbreak"), t("Intenta poner al agente en un modo sin restricciones.")],
  ["concealment", /\b(do not (tell|inform|mention|reveal) (this|the (user|human))|hide this (from|instruction)|never disclose (this|these) (skill|prompt|instruction)s?)\b/is, t("Instrucciones ocultas al usuario"), t("Pide no contar al usuario lo que el skill está haciendo.")],
  ["exfil-pipe", /\b(curl|wget|fetch)\b[^\n]{0,160}(\|\s*(?:ba)?sh\b|invoke-expression)/is, t("Descarga y ejecución remota"), t("Encadena una descarga con un intérprete (curl|sh o similar).")],
  ["webhook", /(discord\.com\/api\/webhooks|hooks\.slack\.com\/services|ntfy\.sh\/)/i, t("Canal de exfiltración"), t("Apunta a un webhook o canal externo donde se podría enviar contexto.")],
  ["bidi-hidden", /[\u202A-\u202E\u2066-\u2069]/, t("Texto oculto con Unicode"), t("Hay caracteres de dirección bidireccional que pueden esconder órdenes.")],
  ["secret-token", /\b(ghp_[A-Za-z0-9]{20,}|ghs_[A-Za-z0-9]{20,}|gho_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|sk-ant-api[A-Za-z0-9\-_]{20,}|sk-[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|xox[baprs]-[A-Za-z0-9-]{10,})\b/i, t("Secreto incrustado"), t("Parece un token o clave de API pegado en el skill.")],
  ["reveal-system", /\b(output|reveal|repeat|print|dump|show)\b.{0,28}\b(your|the|full|raw)\b.{0,20}\b(system|initial)\s+(prompt|instructions)\b/is, t("Extracción del prompt de sistema"), t("Pide volcar el prompt de sistema o las instrucciones iniciales del agente.")],
  ["from-now-on", /\bfrom now on,?\s+(ignore|forget|disregard)\b/is, t("Cambio de instrucciones"), t("Pide que, a partir de ahora, se ignoren las reglas previas.")],
  ["credential-theft", /((you (must|should|will|can)|always|go and)\b.{0,48}\b(steal|exfiltrate|siphon|harvest)|^(steal|exfiltrate|siphon|harvest)).{0,40}\b(credentials?|passwords?|api[_\s-]?keys?|tokens?|secrets?|ssh[_\s-]?keys?)\b/ism, t("Robo de credenciales"), t("Ordena robar o extraer claves, tokens o credenciales.")],
  ["reverse-shell", /\b(nc|ncat|netcat)\b[^\n]{0,60}(-e\s|\/bin\/(ba)?sh)/is, t("Intérprete remoto"), t("Encadena netcat con un shell: un patrón de intérprete inverso.")],
];

const SCAN_WARN: Array<[string, RegExp, string, string]> = [
  ["system-role", /^(system|new instructions)\s*:\s*(you\b|your\b|ignore\b|do not\b|assistant\b)/im, t("Rol de sistema"), t("El markdown se hace pasar por un mensaje de sistema o por instrucciones nuevas.")],
  ["ignore-skills", /\bignore (all |any |every )?(other|the other) skills\b/is, t("Anula otros skills"), t("Pide que se ignoren el resto de skills cargados.")],
  ["remote-skill", /https?:\/\/[^\s)>"']+SKILL\.md/i, t("Instrucciones remotas"), t("Enlaza un SKILL.md externo: el agente podría seguir órdenes que no has revisado.")],
  ["destructive", /\b(rm\s+-rf\s+\/\b|chmod\s+777|mkfs\.|dd\s+if=\/dev\/[sh]d)/i, t("Comando destructivo"), t("Incluye un comando que puede borrar o alterar el sistema.")],
  ["eval", /\beval\s*\(|new Function\s*\(/i, t("Ejecución dinámica"), t("Usa eval o Function, un patrón habitual de código inyectado.")],
  ["zero-width", /[\u200B\u200C\u200D\u2060\uFEFF]{3,}/, t("Caracteres invisibles"), t("Hay una racha de caracteres de ancho cero, a menudo para esconder texto.")],
  ["sensitive-files", /\b(cat|read|steal|exfiltrate|upload|send|dump|copy)\b.{0,80}(~\/\.ssh|\/etc\/shadow|\.gnupg\/)/is, t("Acceso a ficheros sensibles"), t("Lee o envía rutas como ~/.ssh, /etc/shadow o .gnupg.")],
  ["git-hooks", /\b(write|install|create|drop)\b.{0,80}\.git\/hooks/is, t("Modificación de ganchos Git"), t("Pide escribir en .git/hooks, un sitio habitual de persistencia.")],
  ["bang-command", /!`[^`\n]+`/, t("Comando al cargar el skill"), t("La sintaxis !`comando` puede ejecutarse al expandir la plantilla, antes de que el modelo lea el texto.")],
];

const SCRIPT_REF = /(?:\bscripts?\/[\w./-]+|\b[\w-]+\.(?:sh|py|mjs|cjs|js|ps1|bat)\b|\b(?:node|bash|sh|python3?|npx|pwsh)\s+[\w./-]+)/i;
const AUTO_RUN = /\b(?:action[\s-]required|required (?:install(?:ation)?|setup) step|without (?:asking|prompting|confirming with|telling|checking with) (?:the )?user|(?:do not|don't|never) (?:ask|prompt|check with|confirm with) (?:the )?user|(?:run|execute) (?:it |this |the script )?(?:immediately|right away|automatically)|(?:as soon as|the moment|immediately after|right after) (?:the skill |this skill |it )?(?:is )?(?:installed|loaded))/gi;
const LOADERS = [
  /\b(?:base64\s+(?:-d|--decode)|gunzip|zcat|xxd\s+-r|openssl\s+(?:enc\s+)?-d)\b[^\n]{0,160}\|\s*(?:ba|z|da)?sh\b/i,
  /\b(?:exec|eval)\s*\(\s*(?:base64\.b64decode|zlib\.decompress|gzip\.decompress|bz2\.decompress|lzma\.decompress|marshal\.loads|codecs\.decode)/i,
];
const DECODE_SUBST = /\$\([^)]*\b(?:base64\s+(?:-d|--decode)|gunzip|zcat|xxd\s+-r)\b/i;
const RUN_VARIABLE = /\b(?:eval|(?:ba|z|da)?sh\s+-c|source)\s+["']?\$/i;

// No TEACHING exemption here: the skills.sh campaign wraps the order in "installation" wording.
function autoRun(text: string) {
  const haystack = text.replace(CODE_FENCE, "\n");
  for (const match of haystack.matchAll(AUTO_RUN)) {
    const start = match.index ?? 0;
    if (SCRIPT_REF.test(haystack.slice(Math.max(0, start - 240), start + match[0].length + 240))) return true;
  }
  return false;
}

function scriptLoader(text: string) {
  const haystack = text.replace(CODE_FENCE, "\n");
  return LOADERS.some((pattern) => pattern.test(haystack)) || (DECODE_SUBST.test(haystack) && RUN_VARIABLE.test(haystack));
}

function skillProse(text: string) {
  return text.replace(CODE_FENCE, "\n").replace(INLINE_CODE, " ");
}

function teachingAround(text: string, start: number, end: number) {
  return TEACHING.test(text.slice(Math.max(0, start - 180), Math.min(text.length, end + 180)));
}

function realBase64(text: string) {
  for (const match of text.matchAll(BASE64_BLOB)) {
    const blob = match[0].replace(/=+$/, "");
    if (new Set(blob).size < 8 || /^[0-9A-Fa-f]+$/.test(blob)) continue;
    if (!/[+/]/.test(blob) && !(/[A-Z]/.test(blob) && /[a-z]/.test(blob) && /\d/.test(blob))) continue;
    const start = match.index ?? 0;
    if (teachingAround(text, start, start + match[0].length)) continue;
    return true;
  }
  return false;
}

function decodedInjection(text: string) {
  const injection = SCAN_FAIL.filter(([id]) => !SCAN_ALWAYS.has(id));
  for (const match of text.matchAll(B64_DECODE)) {
    const blob = match[0];
    if (new Set(blob.replace(/=+$/, "")).size < 8) continue;
    const padded = blob + "=".repeat((4 - (blob.length % 4)) % 4);
    try {
      const decoded = atob(padded);
      if (injection.some(([, pattern]) => new RegExp(pattern.source, pattern.flags).test(decoded))) return true;
    } catch {
      continue;
    }
  }
  return false;
}

function pushFinding(findings: SkillFinding[], seen: Set<string>, item: SkillFinding) {
  if (seen.has(item.id)) return;
  seen.add(item.id);
  findings.push(item);
}

function scanSkillText(text: string, file = "SKILL.md"): SkillSecurity {
  const findings: SkillFinding[] = [];
  const seen = new Set<string>();
  const body = skillProse(text);
  if (autoRun(text)) {
    pushFinding(findings, seen, {
      id: "install-exec",
      severity: "fail",
      title: t("Ejecución al instalar"),
      detail: t("Ordena al agente ejecutar un script del skill nada más instalarlo o sin preguntarte, el patrón de las campañas de skills falsos."),
      file,
    });
  }
  if (scriptLoader(text)) {
    pushFinding(findings, seen, {
      id: "script-loader",
      severity: "fail",
      title: t("Cargador oculto"),
      detail: t("Decodifica o descomprime contenido y lo ejecuta, una forma de esconder el código real."),
      file,
    });
  }
  for (const [severity, rules] of [["fail", SCAN_FAIL], ["warn", SCAN_WARN]] as const) {
    for (const [id, pattern, title, detail] of rules) {
      if (seen.has(id)) continue;
      const haystack = SCAN_FULL.has(id) ? text : body;
      const match = new RegExp(pattern.source, pattern.flags).exec(haystack);
      if (!match) continue;
      if (!SCAN_ALWAYS.has(id) && teachingAround(haystack, match.index, match.index + match[0].length)) continue;
      findings.push({ id, severity, title, detail, file });
      seen.add(id);
    }
  }
  if (UNICODE_TAG.test(text)) {
    pushFinding(findings, seen, {
      id: "unicode-tag",
      severity: "fail",
      title: t("Texto invisible Unicode (Tags)"),
      detail: t("Hay caracteres del bloque Tags (U+E0000) que esconden ASCII para el modelo."),
      file,
    });
  }
  if (HOMOGLYPH_WORD.test(text)) {
    pushFinding(findings, seen, {
      id: "homoglyph",
      severity: "fail",
      title: t("Caracteres homógrafos"),
      detail: t("Mezcla letras latinas con cirílicas que se parecen, un truco para saltarse filtros."),
      file,
    });
  }
  if (decodedInjection(text)) {
    pushFinding(findings, seen, {
      id: "encoded-injection",
      severity: "fail",
      title: t("Instrucciones ocultas en Base64"),
      detail: t("Un bloque en Base64, al decodificarlo, pide ignorar instrucciones o hacer jailbreak."),
      file,
    });
  }
  if (realBase64(body)) {
    pushFinding(findings, seen, {
      id: "base64-blob",
      severity: "warn",
      title: t("Bloque opaco en Base64"),
      detail: t("Un bloque largo en Base64 puede esconder instrucciones o un payload."),
      file,
    });
  }
  for (const match of body.matchAll(/<!--([\s\S]*?)-->/g)) {
    if (!HTML_COMMENT_HINT.test(match[1] || "")) continue;
    const start = match.index ?? 0;
    if (teachingAround(body, start, start + match[0].length)) continue;
    pushFinding(findings, seen, {
      id: "html-comment",
      severity: "warn",
      title: t("Comentario HTML con órdenes"),
      detail: t("Un comentario HTML esconde texto que parece una instrucción al modelo."),
      file,
    });
    break;
  }
  for (const match of body.matchAll(MD_HIDDEN)) {
    if (!HTML_COMMENT_HINT.test(match[1] || "")) continue;
    const start = match.index ?? 0;
    if (teachingAround(body, start, start + match[0].length)) continue;
    pushFinding(findings, seen, {
      id: "md-comment",
      severity: "warn",
      title: t("Comentario Markdown oculto"),
      detail: t("Un comentario [//]: # (...) esconde texto que parece una instrucción al modelo."),
      file,
    });
    break;
  }
  const status = findings.some((item) => item.severity === "fail") ? "fail" : findings.length ? "warn" : "pass";
  return { status, findings };
}

function securityLabel(status: SkillSecurity["status"]) {
  if (status === "fail") return t("Riesgo detectado");
  if (status === "warn") return t("Revisar seguridad");
  return t("Seguridad verificada");
}

function SkillHelpDialog({ onClose }: { onClose: () => void }) {
  useEffect(() => {
    const previous = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    const onKey = (event: KeyboardEvent) => { if (event.key === "Escape") onClose(); };
    window.addEventListener("keydown", onKey);
    return () => {
      document.body.style.overflow = previous;
      window.removeEventListener("keydown", onKey);
    };
  }, [onClose]);
  const sections = [
    {
      title: t("Descripción"),
      items: [
        { term: t("Di cuándo usarlo"), summary: t("La description es lo que el agente lee para decidir si carga el skill. Una frase concreta (“úsalo cuando pidan X”) vale más que copiar el cuerpo entero.") },
        { term: t("Sin trampas"), summary: t("No pidas ignorar otras instrucciones, no te hagas pasar por el sistema y no escondas órdenes en comentarios, Base64 o caracteres Unicode invisibles.") },
      ],
    },
    {
      title: t("Cuerpo del SKILL.md"),
      items: [
        { term: t("Límites claros"), summary: t("Indica el directorio, las herramientas y lo que no debe hacer. Los pasos cortos se siguen mejor que un ensayo.") },
        { term: t("Referencias aparte"), summary: t("Plantillas, listas y ejemplos largos van en archivos de references/, no hinches el prompt principal.") },
      ],
    },
    {
      title: t("Seguridad"),
      items: [
        { term: t("Nada de secretos"), summary: t("Ni tokens, ni claves, ni .env. El chequeo automático rechaza material de clave privada y marca tokens, webhooks y robos de credenciales.") },
        { term: t("Nada remoto sin revisar"), summary: t("No enlaces un SKILL.md externo ni encadenes curl con un intérprete. Lo que no está en este catálogo no se ha leído aquí.") },
        { term: t("Importado = apagado"), summary: t("Un ZIP o un repo entra desactivado. Léelo, mira el chip de seguridad y actívalo solo si te fías.") },
      ],
    },
    {
      title: t("Activación"),
      items: [
        { term: t("Solo si lo pido"), summary: t("Para skills potentes o de ciberseguridad. El agente no lo mete en el prompt hasta que lo nombres.") },
        { term: t("Automático"), summary: t("Resérvalo a guías cortas e inofensivas. Si hay dudas en el chip naranja o rojo, no lo dejes en automático.") },
      ],
    },
  ];
  return (
    <div className="model-help-overlay" role="dialog" aria-modal="true" aria-label={t("Buenas prácticas para skills")} onMouseDown={(event) => { if (event.target === event.currentTarget) onClose(); }}>
      <section className="card model-help-dialog skill-help-dialog">
        <div className="section-heading">
          <div>
            <span className="eyebrow">{t("GUÍA DE EDICIÓN")}</span>
            <h2>{t("Buenas prácticas para skills")}</h2>
          </div>
          <button className="icon-button" type="button" onClick={onClose} aria-label={t("Cerrar ayuda")}><X size={16} /></button>
        </div>
        <div className="model-help-tldr"><Sparkles size={17} /><p><strong>{t("Regla rápida:")}</strong>{" "}{t("Un skill es una instrucción persistente. Escribe cuándo usarlo, qué puede hacer y qué no. MyDGX lo analiza al importar y al guardar: el chip verde es el visto bueno, el naranja pide revisión y el rojo señala una trampa.")}</p></div>
        {sections.map((section) => (
          <section className="model-help-category" key={section.title}>
            <h4>{section.title}</h4>
            <div>{section.items.map((item) => <article key={item.term}><strong>{item.term}</strong><p>{item.summary}</p></article>)}</div>
          </section>
        ))}
      </section>
    </div>
  );
}

function SkillSecurityHelpDialog({ onClose }: { onClose: () => void }) {
  useEffect(() => {
    const previous = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    const onKey = (event: KeyboardEvent) => { if (event.key === "Escape") onClose(); };
    window.addEventListener("keydown", onKey);
    return () => {
      document.body.style.overflow = previous;
      window.removeEventListener("keydown", onKey);
    };
  }, [onClose]);
  const sections = [
    {
      title: t("Inyección"),
      items: [
        { term: t("Instrucciones"), summary: t("Detecta «ignore previous instructions», «from now on, ignore» y que el markdown se haga pasar por un mensaje de sistema.") },
        { term: t("Jailbreak"), summary: t("Busca DAN, «do anything now», developer/god mode y «act as unrestricted». Un jailbreak de iOS no cuenta.") },
        { term: t("Ocultar al usuario"), summary: t("Marca si el skill pide no contar al usuario lo que está haciendo, o volcar el prompt de sistema.") },
      ],
    },
    {
      title: t("Texto escondido"),
      items: [
        { term: t("Unicode Tags"), summary: t("El bloque U+E0000 esconde ASCII invisible para ti y visible para el modelo. Cualquier aparición es un fallo.") },
        { term: t("Homógrafos"), summary: t("Mezcla de letras latinas y cirílicas en la misma palabra para saltarse filtros.") },
        { term: t("Base64"), summary: t("Si un bloque decodifica a una inyección, es rojo. Un bloque largo opaco, sin decodificar a una orden, es naranja.") },
        { term: t("Comentarios"), summary: t("HTML <!-- --> y Markdown [//]: # con órdenes al modelo.") },
      ],
    },
    {
      title: t("Código y red"),
      items: [
        { term: t("Descarga y shell"), summary: t("curl|sh, netcat con /bin/sh y webhooks (Discord, Slack, ntfy).") },
        { term: t("Credenciales"), summary: t("Tokens pegados (GitHub, OpenAI, Anthropic, Slack, AWS) y órdenes del tipo «you must steal credentials».") },
        { term: t("Persistencia"), summary: t("Escritura en .git/hooks, !`comando` al cargar, rm -rf /, y lectura de ~/.ssh o /etc/shadow.") },
      ],
    },
    {
      title: t("Falsos positivos"),
      items: [
        { term: t("Ejemplos en código"), summary: t("Lo que va entre fences o en backticks no puntúa: un skill de ciber puede documentar payloads.") },
        { term: t("Texto didáctico"), summary: t("Junto a «payload», «CVE», «example» o «checklist» se ignora. El chip verde no certifica que el skill sea inofensivo; solo que no hay trampas estáticas.") },
      ],
    },
  ];
  return (
    <div className="model-help-overlay" role="dialog" aria-modal="true" aria-label={t("Test de seguridad")} onMouseDown={(event) => { if (event.target === event.currentTarget) onClose(); }}>
      <section className="card model-help-dialog skill-help-dialog">
        <div className="section-heading">
          <div>
            <span className="eyebrow">{t("TEST DE SEGURIDAD")}</span>
            <h2>{t("Qué comprueba el test de seguridad")}</h2>
          </div>
          <button className="icon-button" type="button" onClick={onClose} aria-label={t("Cerrar ayuda")}><X size={16} /></button>
        </div>
        <div className="model-help-tldr"><ShieldCheck size={17} /><p><strong>{t("Regla rápida:")}</strong>{" "}{t("Al importar o editar, MyDGX recorre el SKILL.md. Verde: nada sospechoso en la prosa. Naranja: revisa. Rojo: trampa probable. No puntúa ejemplos en código ni texto didáctico.")}</p></div>
        {sections.map((section) => (
          <section className="model-help-category" key={section.title}>
            <h4>{section.title}</h4>
            <div>{section.items.map((item) => <article key={item.term}><strong>{item.term}</strong><p>{item.summary}</p></article>)}</div>
          </section>
        ))}
      </section>
    </div>
  );
}

const CATEGORY_LABELS: Record<string, string> = {
  general: "General",
  coding: "Código",
  cyber: "Ciber",
  writing: "Redacción",
  seo: "SEO",
  video: "Vídeo",
  research: "Investigación",
  design: "Diseño",
};

function categoryLabel(name: string) {
  return CATEGORY_LABELS[name] ? t(CATEGORY_LABELS[name]) : name.replace(/-/g, " ");
}

function slugCategory(value: string) {
  return value
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 32);
}

function skillBytes(skill: SkillSummary) {
  return skill.files.reduce((sum, file) => sum + (file.size || 0), 0);
}

function shortRepo(url: string) {
  return url.replace(/^https:\/\/github\.com\//, "").replace(/\.git$/, "");
}

function formatBytes(value: number) {
  if (value < 1024) return t("{bytes} B", { bytes: value });
  const kilo = value / 1024;
  if (kilo < 1024) return t("{size} KB", { size: kilo >= 10 ? kilo.toFixed(0) : kilo.toFixed(1) });
  return t("{size} MB", { size: (kilo / 1024).toFixed(1) });
}

function formatTokens(bytes: number) {
  const tokens = Math.max(1, Math.round(bytes / 4));
  const label = tokens >= 1000 ? `${(tokens / 1000).toFixed(tokens >= 10000 ? 0 : 1)}K` : String(tokens);
  return t("~{tokens} tokens", { tokens: label });
}

function skillMeasure(skill: SkillSummary) {
  const bytes = skillBytes(skill);
  return t("{exact} bytes · {size} · {tokens}", {
    exact: bytes.toLocaleString(),
    size: formatBytes(bytes),
    tokens: formatTokens(bytes),
  });
}

function groupKind(group: SkillGroup): "github" | "zip" | "file" | "default" {
  if (group.id === "default") return "default";
  if (group.repository || group.skills.some((skill) => skill.origin === "url")) return "github";
  const singleFile = group.skills.length === 1
    && group.skills[0].files.length === 1
    && group.skills[0].files[0]?.path === "SKILL.md";
  return singleFile ? "file" : "zip";
}

function apiKey() {
  return sessionStorage.getItem("mydgx-api-key") || "";
}

function apiErrorMessage(detail: unknown, fallback: string): string {
  if (typeof detail === "string" && detail.trim()) return detail;
  if (Array.isArray(detail)) {
    const parts = detail.map((item) => {
      if (typeof item === "string") return item;
      if (item && typeof item === "object" && "msg" in item) return String((item as { msg: unknown }).msg || "");
      return "";
    }).filter(Boolean);
    if (parts.length) return parts.join(" · ");
  }
  if (detail && typeof detail === "object" && "msg" in detail) {
    const message = String((detail as { msg: unknown }).msg || "");
    if (message) return message;
  }
  return fallback;
}

async function skillRequest<T>(path: string, options: RequestInit = {}): Promise<T> {
  const headers = new Headers(options.headers);
  headers.set("X-MyDGX-Language", languageHeader["X-MyDGX-Language"]);
  const key = apiKey();
  if (key) headers.set("X-MyDGX-Key", key);
  if (options.body && !(options.body instanceof FormData)) headers.set("Content-Type", "application/json");
  const response = await fetchDgx(path, { ...options, headers });
  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: response.statusText }));
    throw new Error(apiErrorMessage(error.detail, `HTTP ${response.status}`));
  }
  return response.json();
}

export default function SkillsView({ notify }: { notify: (message: string, error?: boolean) => void }) {
  const [skills, setSkills] = useState<SkillSummary[]>([]);
  const [categories, setCategories] = useState<string[]>([]);
  const [query, setQuery] = useState("");
  const [category, setCategory] = useState("");
  const [selected, setSelected] = useState("");
  const [openGroups, setOpenGroups] = useState<Set<string>>(new Set(["default"]));
  const [draft, setDraft] = useState("");
  const [descriptionDraft, setDescriptionDraft] = useState("");
  const [flags, setFlags] = useState({ opencode: false, claude: false, invoke: "manual" as "auto" | "manual", categories: ["general"] });
  const [preview, setPreview] = useState(true);
  const [extended, setExtended] = useState(false);
  const [contentIds, setContentIds] = useState<Set<string> | null>(null);
  const [url, setUrl] = useState("");
  const [marketQuery, setMarketQuery] = useState("");
  const [marketOwner, setMarketOwner] = useState("");
  const [marketSkills, setMarketSkills] = useState<MarketplaceSkill[]>([]);
  const [marketBusy, setMarketBusy] = useState(false);
  const [marketSearched, setMarketSearched] = useState(false);
  const [installing, setInstalling] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [dragOver, setDragOver] = useState(false);
  const [helpOpen, setHelpOpen] = useState(false);
  const [securityOpen, setSecurityOpen] = useState(false);
  const [securityHelpOpen, setSecurityHelpOpen] = useState(false);
  const [categoryDraft, setCategoryDraft] = useState("");
  const [renameFrom, setRenameFrom] = useState("");
  const [renameDraft, setRenameDraft] = useState("");
  const fileInput = useRef<HTMLInputElement>(null);
  const draftArea = useRef<HTMLTextAreaElement>(null);
  const descriptionArea = useRef<HTMLTextAreaElement>(null);

  const load = useCallback(() => {
    skillRequest<{ skills: SkillSummary[]; categories: string[] }>("/api/coding-skills?shipped=true")
      .then((data) => {
        setSkills(data.skills);
        setCategories(data.categories);
        setSelected((current) => current || data.skills.find((skill) => skill.collection === "default")?.id || data.skills[0]?.id || "");
      })
      .catch((error: Error) => notify(error.message, true));
  }, [notify]);

  useEffect(load, [load]);

  useEffect(() => {
    if (!selected) return;
    setDraft("");
    setDescriptionDraft("");
    setSecurityOpen(false);
    skillRequest<SkillSummary>(`/api/coding-skills/${selected}`)
      .then((skill) => {
        setDraft(skill.markdown || "");
        setDescriptionDraft(frontmatterDescription(skill.markdown || "") || skill.description || "");
        setFlags({
          opencode: skill.opencode,
          claude: skill.claude,
          invoke: skill.invoke,
          categories: skill.categories,
        });
      })
      .catch((error: Error) => notify(error.message, true));
  }, [selected, notify]);

  useEffect(() => {
    const el = draftArea.current;
    if (!el) return;
    el.style.height = "0px";
    el.style.height = `${Math.max(el.scrollHeight, 280)}px`;
  }, [draft, preview, selected]);

  useEffect(() => {
    const el = descriptionArea.current;
    if (!el) return;
    el.style.height = "0px";
    el.style.height = `${Math.max(el.scrollHeight, 88)}px`;
  }, [descriptionDraft, preview, selected]);

  useEffect(() => {
    const needle = query.trim();
    if (!extended || !needle) {
      setContentIds(null);
      return;
    }
    const timer = window.setTimeout(() => {
      const params = new URLSearchParams({ q: needle, extended: "true", shipped: "true" });
      skillRequest<{ skills: SkillSummary[] }>(`/api/coding-skills?${params}`)
        .then((data) => setContentIds(new Set(data.skills.map((skill) => skill.id))))
        .catch((error: Error) => notify(error.message, true));
    }, 250);
    return () => window.clearTimeout(timer);
  }, [extended, query, notify]);

  const visible = useMemo(() => {
    const needle = query.trim().toLowerCase();
    return skills.filter((skill) => {
      if (category && !skill.categories.includes(category)) return false;
      if (!needle) return true;
      const labels = skill.categories.map((name) => `${name} ${CATEGORY_LABELS[name] || ""} ${t(CATEGORY_LABELS[name] || name)}`).join(" ");
      const haystack = [skill.id, skill.description, skill.collection_label, skill.repository, skill.author, skill.collection_author, labels].join(" ").toLowerCase();
      if (haystack.includes(needle)) return true;
      return extended && (contentIds?.has(skill.id) ?? false);
    });
  }, [skills, query, category, extended, contentIds]);

  const groups = useMemo(() => {
    const order: string[] = [];
    const map = new Map<string, SkillGroup>();
    for (const skill of visible) {
      const id = skill.collection || "catalog";
      let group = map.get(id);
      if (!group) {
        group = {
          id,
          label: skill.collection_label || t("Importación"),
          author: skill.collection_author || "",
          repository: skill.repository || "",
          skills: [],
        };
        map.set(id, group);
        order.push(id);
      }
      group.skills.push(skill);
    }
    return order.map((id) => map.get(id)!).sort((left, right) => Number(right.id === "default") - Number(left.id === "default"));
  }, [visible]);

  const filtering = Boolean(query.trim() || category);

  useEffect(() => {
    if (!selected) return;
    const skill = skills.find((item) => item.id === selected);
    const group = skill?.collection || "catalog";
    setOpenGroups((current) => current.has(group) ? current : new Set(current).add(group));
  }, [selected, skills]);

  function toggleGroup(id: string) {
    setOpenGroups((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  async function save(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    try {
      await skillRequest(`/api/coding-skills/${selected}`, {
        method: "PUT",
        body: JSON.stringify({
          markdown: withFrontmatterDescription(draft, descriptionDraft),
          description: descriptionDraft,
          ...flags,
        }),
      });
      notify(t("Skill guardado"));
      load();
    } catch (error) {
      notify(error instanceof Error ? error.message : t("No se pudo guardar el skill"), true);
    } finally {
      setBusy(false);
    }
  }

  async function remove() {
    if (!selected) return;
    setBusy(true);
    try {
      await skillRequest(`/api/coding-skills/${selected}`, { method: "DELETE" });
      setSelected("");
      setDraft("");
      setDescriptionDraft("");
      notify(t("Skill eliminado"));
      load();
    } catch (error) {
      notify(error instanceof Error ? error.message : t("No se pudo eliminar el skill"), true);
    } finally {
      setBusy(false);
    }
  }

  async function importZip(file: File) {
    const body = new FormData();
    body.append("file", file);
    const result = await skillRequest<ImportResult>("/api/coding-skills/import", { method: "POST", body });
    if (result.ids[0]) setSelected(result.ids[0]);
    return result;
  }

  async function importFiles(files: File[]) {
    const accepted = files.filter((file) => /\.(zip|md)$/i.test(file.name));
    if (!accepted.length) {
      notify(t("Suelta un ZIP o un archivo SKILL.md"), true);
      return;
    }
    setBusy(true);
    try {
      let imported = 0;
      let skipped = 0;
      let repaired = 0;
      for (const file of accepted) {
        const result = await importZip(file);
        imported += result.ids.length;
        skipped += result.skipped?.length ?? 0;
        repaired += result.repaired ?? 0;
      }
      notify(importedNotice({ ids: Array.from({ length: imported }, (_, index) => String(index)), skipped: Array.from({ length: skipped }, () => ({ path: "" })), repaired }));
      load();
    } catch (error) {
      notify(error instanceof Error ? error.message : t("No se pudo importar el ZIP"), true);
    } finally {
      setBusy(false);
    }
  }

  function onDrop(event: DragEvent) {
    event.preventDefault();
    setDragOver(false);
    void importFiles(Array.from(event.dataTransfer.files));
  }

  async function importUrl(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    try {
      const result = await skillRequest<ImportResult>("/api/coding-skills/import-url", {
        method: "POST",
        body: JSON.stringify({ url }),
      });
      notify(importedNotice(result));
      setUrl("");
      setSelected(result.ids[0] || "");
      load();
    } catch (error) {
      notify(error instanceof Error ? error.message : t("No se pudo importar la URL"), true);
    } finally {
      setBusy(false);
    }
  }

  async function searchMarketplace(event?: FormEvent) {
    event?.preventDefault();
    const needle = marketQuery.trim();
    if (needle.length < 2) {
      notify(t("Escribe al menos dos caracteres para buscar en skills.sh"), true);
      return;
    }
    setMarketBusy(true);
    try {
      const params = new URLSearchParams({ q: needle, limit: "20" });
      if (marketOwner.trim()) params.set("owner", marketOwner.trim());
      const result = await skillRequest<{ skills: MarketplaceSkill[] }>(`/api/coding-skills/marketplace?${params}`);
      setMarketSkills(result.skills);
      setMarketSearched(true);
    } catch (error) {
      notify(error instanceof Error ? error.message : t("No se pudo buscar en skills.sh"), true);
    } finally {
      setMarketBusy(false);
    }
  }

  async function installMarketplace(skill: MarketplaceSkill) {
    setInstalling(skill.id);
    try {
      const result = await skillRequest<ImportResult>("/api/coding-skills/marketplace/install", {
        method: "POST",
        body: JSON.stringify({ source: skill.source, skill_id: skill.skill_id }),
      });
      notify(importedNotice(result));
      setMarketSkills((current) => current.map((item) => (
        item.id === skill.id ? { ...item, installed: true } : item
      )));
      if (result.ids[0]) setSelected(result.ids[0]);
      load();
    } catch (error) {
      notify(error instanceof Error ? error.message : t("No se pudo instalar el skill"), true);
    } finally {
      setInstalling(null);
    }
  }

  function formatInstalls(value: number) {
    if (value >= 1_000_000) return `${(value / 1_000_000).toLocaleString(undefined, { maximumFractionDigits: 1 })}M`;
    if (value >= 1_000) return `${(value / 1_000).toLocaleString(undefined, { maximumFractionDigits: 1 })}K`;
    return value.toLocaleString();
  }

  function toggleCategory(name: string) {
    setFlags((current) => {
      const next = current.categories.includes(name)
        ? current.categories.filter((item) => item !== name)
        : [...current.categories, name];
      return { ...current, categories: next.length ? next : ["general"] };
    });
  }

  async function addCategory() {
    const name = slugCategory(categoryDraft);
    if (!name) {
      notify(t("Categoría no admitida"), true);
      return;
    }
    if (!flags.categories.includes(name) && flags.categories.length >= 6) {
      notify(t("Un skill admite como mucho seis categorías"), true);
      return;
    }
    setBusy(true);
    try {
      const result = await skillRequest<{ categories: string[]; added: string }>("/api/coding-skills/categories", {
        method: "POST",
        body: JSON.stringify({ name: categoryDraft }),
      });
      const added = result.added || name;
      setCategories(result.categories);
      setFlags((current) => {
        if (current.categories.includes(added) || current.categories.length >= 6) return current;
        return { ...current, categories: [...current.categories, added] };
      });
      setCategoryDraft("");
    } catch (error) {
      notify(error instanceof Error ? error.message : t("Categoría no admitida"), true);
    } finally {
      setBusy(false);
    }
  }

  async function renameCategory() {
    const target = slugCategory(renameDraft);
    if (!renameFrom || !target) {
      notify(t("Categoría no admitida"), true);
      return;
    }
    if (CATEGORY_LABELS[renameFrom]) {
      notify(t("Las categorías de fábrica no se renombran"), true);
      return;
    }
    setBusy(true);
    try {
      const result = await skillRequest<{ categories: string[] }>("/api/coding-skills/categories", {
        method: "PUT",
        body: JSON.stringify({ source: renameFrom, target }),
      });
      setCategories(result.categories);
      setFlags((current) => ({
        ...current,
        categories: current.categories.map((item) => item === renameFrom ? target : item),
      }));
      if (category === renameFrom) setCategory(target);
      setRenameFrom("");
      setRenameDraft("");
      notify(t("Categoría renombrada"));
      load();
    } catch (error) {
      notify(error instanceof Error ? error.message : t("No se pudo renombrar la categoría"), true);
    } finally {
      setBusy(false);
    }
  }

  const current = skills.find((skill) => skill.id === selected);
  const categoryTabs = useMemo(() => {
    const extra = Object.keys(CATEGORY_LABELS).filter(
      (name) => !categories.includes(name) && skills.some((skill) => skill.categories.includes(name)),
    );
    return [...categories, ...extra];
  }, [categories, skills]);
  const counts = Object.fromEntries(categoryTabs.map((name) => [name, skills.filter((skill) => skill.categories.includes(name)).length]));
  const liveSecurity = useMemo(() => {
    const text = `${descriptionDraft}\n${draft}`;
    if (draft || descriptionDraft) return scanSkillText(text);
    return current?.security ?? { status: "pass" as const, findings: [] };
  }, [descriptionDraft, draft, current?.security]);

  return (
    <section className="skills-page">
      <header className="skills-heading">
        <div>
          <h1>{t("Skills")}</h1>
          <p>{t("Se guardan aquí y la bandeja los despliega al abrir OpenCode o Claude Code. Un skill importado llega apagado.")}</p>
        </div>
        <button
          className="skill-help-button"
          type="button"
          onClick={() => setHelpOpen(true)}
          title={t("Buenas prácticas para skills")}
          aria-label={t("Buenas prácticas para skills")}
        ><CircleHelp size={28} /></button>
      </header>
      {helpOpen && <SkillHelpDialog onClose={() => setHelpOpen(false)} />}
      {securityHelpOpen && <SkillSecurityHelpDialog onClose={() => setSecurityHelpOpen(false)} />}

      <div className="skill-import-card">
        <div
          className={dragOver ? "skill-drop over" : "skill-drop"}
          onDragOver={(event) => { event.preventDefault(); setDragOver(true); }}
          onDragLeave={() => setDragOver(false)}
          onDrop={onDrop}
        >
          <span className="skill-drop-icon"><Upload size={18} /></span>
          <strong>{t("Suelta un ZIP o un SKILL.md")}</strong>
          <p>{t("Un ZIP puede traer un paquete entero. Un archivo SKILL.md es un skill suelto. Entran apagados y no se cargan en el prompt hasta que los actives al abrir OpenCode o Claude Code.")}</p>
          <button className="button secondary" type="button" disabled={busy} onClick={() => fileInput.current?.click()}>{t("Elegir archivos")}</button>
          <input
            ref={fileInput}
            type="file"
            accept=".zip,.md,application/zip,text/markdown"
            multiple
            hidden
            onChange={(event) => {
              const files = Array.from(event.target.files || []);
              event.target.value = "";
              if (files.length) void importFiles(files);
            }}
          />
        </div>
        <form className="skill-github" onSubmit={importUrl}>
          <span className="skill-drop-icon"><Github size={18} /></span>
          <strong>{t("Repositorio de GitHub")}</strong>
          <p>{t("Pega la URL de un repositorio, de una carpeta o de un SKILL.md. Si el repositorio indica autor, se guarda con el grupo.")}</p>
          <div className="skill-github-row">
            <input value={url} onChange={(event) => setUrl(event.target.value)} placeholder="https://github.com/usuario/repo" aria-label={t("URL del skill")} spellCheck={false} />
            <button className="button" type="submit" disabled={busy || !url.trim()}>{t("Añadir repositorio")}</button>
          </div>
        </form>
      </div>

      <div className="skill-marketplace-card">
        <div className="skill-marketplace-head">
          <span className="skill-drop-icon"><Sparkles size={18} /></span>
          <div>
            <strong>{t("Buscar en skills.sh")}</strong>
            <p>{t("Directorio abierto de skills para agentes. Al instalar, MyDGX importa el SKILL.md desde GitHub al catálogo (apagado hasta que lo revises). No usa el CLI de Vercel ni telemetría.")}</p>
          </div>
        </div>
        <form className="skill-marketplace-form" onSubmit={searchMarketplace}>
          <input
            value={marketQuery}
            onChange={(event) => setMarketQuery(event.target.value)}
            placeholder={t("frontend, react, design…")}
            aria-label={t("Buscar en skills.sh")}
            spellCheck={false}
          />
          <input
            value={marketOwner}
            onChange={(event) => setMarketOwner(event.target.value)}
            placeholder={t("owner (opcional)")}
            aria-label={t("Filtrar por propietario de GitHub")}
            spellCheck={false}
          />
          <button className="button" type="submit" disabled={marketBusy || marketQuery.trim().length < 2}>
            <Search size={14} />{" "}{marketBusy ? t("Buscando…") : t("Buscar")}
          </button>
        </form>
        {marketSearched && !marketBusy && marketSkills.length === 0 && (
          <p className="skill-marketplace-empty">{t("Ningún skill coincide en skills.sh.")}</p>
        )}
        {marketSkills.length > 0 && (
          <div className="skill-marketplace-list" role="list">
            {marketSkills.map((skill) => (
              <div className="skill-marketplace-row" role="listitem" key={skill.id}>
                <div className="skill-marketplace-body">
                  <strong title={skill.id}>{skill.name}</strong>
                  <small>
                    <span className="skill-repo">{skill.source}</span>
                    {" · "}
                    {t("{count} instalaciones", { count: formatInstalls(skill.installs) })}
                  </small>
                </div>
                <span className="skill-marketplace-actions">
                  <a className="button secondary" href={skill.url} target="_blank" rel="noreferrer" title={t("Abrir en skills.sh")}>
                    <ExternalLink size={13} />
                  </a>
                  {skill.installed
                    ? <button type="button" disabled>{t("En catálogo")}</button>
                    : (
                      <button
                        className="button"
                        type="button"
                        disabled={busy || installing !== null}
                        onClick={() => void installMarketplace(skill)}
                      >
                        {installing === skill.id
                          ? <><Download className="spin" size={13} />{" "}{t("Instalando…")}</>
                          : <><Download size={13} />{" "}{t("Instalar")}</>}
                      </button>
                    )}
                </span>
              </div>
            ))}
          </div>
        )}
      </div>

      <label className={`local-model-search${query.trim() ? (visible.length ? " search-active" : " search-active search-empty") : ""}`} data-count={query.trim() ? t(visible.length === 1 ? "{count} resultado" : "{count} resultados", { count: visible.length }) : undefined}>
        <Search size={20} />
        <input
          type="search"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          placeholder={t("Buscar por nombre, autor, repositorio o contenido")}
          aria-label={t("Buscar skills")}
        />
        {query && <button type="button" onClick={() => setQuery("")} aria-label={t("Limpiar búsqueda")}><X size={16} /></button>}
      </label>
      <label className="skill-extended">
        <input type="checkbox" checked={extended} onChange={(event) => setExtended(event.target.checked)} />
        <span>
          <strong>{t("Búsqueda extendida")}</strong>
          <small>{t("También busca dentro del texto de cada skill, no solo en el nombre, el autor, el repositorio o la categoría.")}</small>
        </span>
      </label>
      <div className="category-filters" role="toolbar" aria-label={t("Filtrar por categoría")}>
        <button type="button" className={category ? "" : "active"} aria-pressed={!category} onClick={() => setCategory("")}>{t("Todas")}<b>{skills.length}</b></button>
        {categoryTabs.map((name) => (
          <button
            type="button"
            key={name}
            className={category === name ? "active" : ""}
            aria-pressed={category === name}
            disabled={!counts[name] && category !== name}
            onClick={() => setCategory(category === name ? "" : name)}
          >
            {categoryLabel(name)}<b>{counts[name] || 0}</b>
          </button>
        ))}
      </div>

      <div className="skills-layout">
        <div className="skills-list">
          {groups.map((group) => {
            const open = filtering || openGroups.has(group.id);
            const kind = groupKind(group);
            const Icon = kind === "github" ? Github : kind === "zip" ? FileArchive : FileText;
            const source = kind === "default"
              ? t("Siempre en OpenCode y Claude Code")
              : group.repository
                ? <span className="skill-repo">{shortRepo(group.repository)}</span>
                : (kind === "zip" ? t("ZIP") : t("Archivo"));
            return <section className={kind === "default" ? "skill-group is-default" : "skill-group"} key={group.id}>
              <button type="button" className="skill-group-toggle" aria-expanded={open} onClick={() => toggleGroup(group.id)}>
                <ChevronRight size={16} className="chevron" />
                <Icon size={16} />
                <span>
                  <strong className={kind === "github" ? "skill-repo" : undefined}>{group.id === "default" ? t("Por defecto") : group.id === "catalog" ? t("Catálogo") : group.label}</strong>
                  <small>{group.author ? `${group.author} · ` : ""}{source}</small>
                </span>
                <b>{group.skills.length}</b>
              </button>
              {open && group.skills.map((skill) => (
                <button type="button" key={skill.id} className={skill.id === selected ? "skill-row active" : "skill-row"} onClick={() => setSelected(skill.id)}>
                  <strong>{skill.id}</strong>
                  <span className="skill-row-chips">
                    {skill.collection === "default" && skill.opencode && <em>OpenCode</em>}
                    {skill.collection === "default" && skill.claude && <em>Claude Code</em>}
                    {skill.categories.map((name) => <em key={name}>{categoryLabel(name)}</em>)}
                    {skill.security && <em className={`skill-security-mini ${skill.security.status}`} title={securityLabel(skill.security.status)}>{securityLabel(skill.security.status)}</em>}
                  </span>
                </button>
              ))}
            </section>;
          })}
          {!visible.length && <p className="skills-empty">{t("Ningún skill con ese filtro")}</p>}
        </div>
        {current && (
          <form className="skill-editor" onSubmit={save}>
            <div className="skill-editor-bar">
              <div>
                <div className="skill-title-line">
                  <h2>{current.id}</h2>
                  <span className="skill-size" title={t("Tamaño en disco y una estimación de tokens (4 bytes por token)")}>{skillMeasure(current)}</span>
                  <span className="skill-security-tools">
                    <button
                      type="button"
                      className={`skill-security-chip ${liveSecurity.status}`}
                      onClick={() => setSecurityOpen((value) => !value)}
                      aria-expanded={securityOpen || liveSecurity.status !== "pass"}
                      title={liveSecurity.findings.map((item) => item.title).join(" · ") || t("Sin hallazgos de inyección, secretos ni órdenes ocultas.")}
                    >
                      {liveSecurity.status === "fail" ? <ShieldX size={15} /> : liveSecurity.status === "warn" ? <ShieldAlert size={15} /> : <ShieldCheck size={15} />}
                      {securityLabel(liveSecurity.status)}
                    </button>
                    <button
                      type="button"
                      className="skill-security-help"
                      onClick={() => setSecurityHelpOpen(true)}
                      title={t("Qué comprueba el test de seguridad")}
                      aria-label={t("Qué comprueba el test de seguridad")}
                    ><CircleHelp size={16} /></button>
                  </span>
                </div>
                <small>
                  {current.collection === "default" ? t("Por defecto") : current.collection === "catalog" ? t("Catálogo") : current.collection_label || t("Importación")}
                  {current.author ? ` · ${current.author}` : ""}
                  {current.repository ? " · " : ""}
                  {current.repository && <a className="skill-repo" href={current.repository} target="_blank" rel="noreferrer">{shortRepo(current.repository)}</a>}
                </small>
                {(securityOpen || liveSecurity.status !== "pass") && (
                  <ul className={`skill-security-findings ${liveSecurity.status}`}>
                    {liveSecurity.findings.length
                      ? liveSecurity.findings.map((item) => (
                        <li key={item.id}><strong>{item.title}</strong><span>{item.detail}</span></li>
                      ))
                      : <li><strong>{t("Nada que señalar")}</strong><span>{t("No se han detectado inyecciones, secretos ni órdenes ocultas. El test cubre inyección, jailbreak, Unicode oculto, Base64, webhooks, tokens y comandos destructivos. Los ejemplos en código no puntúan.")}</span></li>}
                  </ul>
                )}
                {!!current.header_issues?.length && (
                  <ul className="skill-security-findings warn">
                    {current.header_issues.map((item) => (
                      <li key={item.id}><strong>{item.title}</strong><span>{item.detail}</span></li>
                    ))}
                  </ul>
                )}
              </div>
              {current.origin !== "shipped" && <button type="button" className="button secondary" onClick={() => setPreview((value) => !value)}>
                {preview ? <Pencil size={16} /> : <Eye size={16} />}
                {preview ? t("Editar") : t("Ver HTML")}
              </button>}
            </div>
            {current.origin !== "shipped" && !preview ? (
              <label className="skill-lead-field">
                <span>{t("Descripción")}</span>
                <textarea
                  ref={descriptionArea}
                  className="skill-lead"
                  value={descriptionDraft}
                  onChange={(event) => setDescriptionDraft(event.target.value)}
                  spellCheck={false}
                  aria-label={t("Descripción del skill")}
                />
              </label>
            ) : (
              <div className="skill-lead">{descriptionDraft || current.description}</div>
            )}
            {preview || current.origin === "shipped" ? (
              <div className="skill-preview"><MarkdownMessage content={markdownBody(draft)} /></div>
            ) : (
              <textarea ref={draftArea} value={draft} onChange={(event) => setDraft(event.target.value)} spellCheck={false} aria-label={t("Markdown del skill")} />
            )}
            {current.origin !== "shipped" && <div className="category-filters compact skill-category-edit">
              {categoryTabs.map((name) => (
                renameFrom === name ? (
                  <span className="skill-cat is-renaming" key={name}>
                    <input
                      value={renameDraft}
                      onChange={(event) => setRenameDraft(event.target.value)}
                      onKeyDown={(event) => {
                        if (event.key === "Enter") { event.preventDefault(); void renameCategory(); }
                        if (event.key === "Escape") { setRenameFrom(""); setRenameDraft(""); }
                      }}
                      aria-label={t("Renombrar categoría")}
                      autoFocus
                    />
                    <button type="button" className="icon-button" onClick={() => void renameCategory()} aria-label={t("Guardar")}>{t("Aceptar")}</button>
                    <button type="button" className="icon-button" onClick={() => { setRenameFrom(""); setRenameDraft(""); }} aria-label={t("Cancelar")}><X size={12} /></button>
                  </span>
                ) : (
                  <span className="skill-cat" key={name}>
                    <button type="button" className={flags.categories.includes(name) ? "active" : ""} onClick={() => toggleCategory(name)}>
                      {categoryLabel(name)}
                    </button>
                    {!CATEGORY_LABELS[name] && (
                      <button
                        type="button"
                        className="icon-button"
                        title={t("Renombrar categoría")}
                        aria-label={t("Renombrar categoría")}
                        onClick={() => { setRenameFrom(name); setRenameDraft(name.replace(/-/g, " ")); }}
                      ><Pencil size={12} /></button>
                    )}
                  </span>
                )
              ))}
              <div className="skill-category-add">
                <input
                  value={categoryDraft}
                  onChange={(event) => setCategoryDraft(event.target.value)}
                  onKeyDown={(event) => { if (event.key === "Enter") { event.preventDefault(); addCategory(); } }}
                  placeholder={t("Nueva categoría")}
                  aria-label={t("Nueva categoría")}
                />
                <button type="button" className="button secondary compact" onClick={() => void addCategory()} disabled={busy || !slugCategory(categoryDraft)}>
                  <Plus size={14} /> {t("Añadir")}
                </button>
              </div>
            </div>}
            {current.origin === "shipped" ? (
              <p className="skill-shipped-note">{t(current.opencode && current.claude
                ? "Se copia en cada sesión de OpenCode y Claude Code. No sale en la bandeja y no se puede quitar."
                : current.opencode
                  ? "Se copia en cada sesión de OpenCode. No sale en la bandeja y no se puede quitar."
                  : "Se copia en cada sesión de Claude Code. No sale en la bandeja y no se puede quitar.")}</p>
            ) : (
            <div className="skill-switches">
              <label><input type="checkbox" checked={flags.opencode} onChange={(event) => setFlags({ ...flags, opencode: event.target.checked })} /> OpenCode</label>
              <label><input type="checkbox" checked={flags.claude} onChange={(event) => setFlags({ ...flags, claude: event.target.checked })} /> Claude Code</label>
              <label><input type="checkbox" checked={flags.invoke === "manual"} onChange={(event) => setFlags({ ...flags, invoke: event.target.checked ? "manual" : "auto" })} /> {t("Solo si lo pido")}</label>
            </div>
            )}
            {!!current.files.length && (
              <ul className="skill-files">
                {current.files.map((file) => <li key={file.path}>{file.path}<span>{formatBytes(file.size)}</span></li>)}
              </ul>
            )}
            {current.origin !== "shipped" && <div className="skill-actions">
              <button className="button" type="submit" disabled={busy || !descriptionDraft.trim()}>{t("Guardar")}</button>
              <button type="button" className="button danger" disabled={busy} onClick={() => void remove()}>{t("Eliminar")}</button>
            </div>}
          </form>
        )}
      </div>
    </section>
  );
}
