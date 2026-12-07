import { DragEvent, FormEvent, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ChevronRight, Eye, FileArchive, FileText, Github, Pencil, Search, Upload, X } from "lucide-react";
import MarkdownMessage from "./MarkdownMessage";
import { fetchDgx } from "./connection";
import { languageHeader, t } from "./i18n";

type SkillFile = { path: string; size: number };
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
};

type SkillGroup = {
  id: string;
  label: string;
  author: string;
  repository: string;
  skills: SkillSummary[];
};

function importedNotice(result: { ids: string[]; skipped?: { path: string }[] }) {
  const skipped = result.skipped?.length ?? 0;
  return skipped
    ? t("Importados {count} skills, desactivados hasta que los revises. Omitidos {skipped}.", { count: result.ids.length, skipped })
    : t("Importados {count} skills, desactivados hasta que los revises", { count: result.ids.length });
}

function markdownBody(markdown: string) {
  if (!markdown.startsWith("---\n")) return markdown;
  const end = markdown.indexOf("\n---\n", 4);
  return end < 0 ? markdown : markdown.slice(end + 5);
}

const CATEGORY_LABELS: Record<string, string> = {
  general: "General",
  coding: "Código",
  cyber: "Ciber",
  writing: "Redacción",
  video: "Vídeo",
  research: "Investigación",
  design: "Diseño",
};

function skillBytes(skill: SkillSummary) {
  return skill.files.reduce((sum, file) => sum + (file.size || 0), 0);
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

async function skillRequest<T>(path: string, options: RequestInit = {}): Promise<T> {
  const headers = new Headers(options.headers);
  headers.set("X-MyDGX-Language", languageHeader["X-MyDGX-Language"]);
  const key = apiKey();
  if (key) headers.set("X-MyDGX-Key", key);
  if (options.body && !(options.body instanceof FormData)) headers.set("Content-Type", "application/json");
  const response = await fetchDgx(path, { ...options, headers });
  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: response.statusText }));
    throw new Error(error.detail || `HTTP ${response.status}`);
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
  const [flags, setFlags] = useState({ opencode: false, claude: false, invoke: "manual" as "auto" | "manual", categories: ["general"] });
  const [preview, setPreview] = useState(true);
  const [extended, setExtended] = useState(false);
  const [contentIds, setContentIds] = useState<Set<string> | null>(null);
  const [url, setUrl] = useState("");
  const [busy, setBusy] = useState(false);
  const [dragOver, setDragOver] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);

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
    skillRequest<SkillSummary>(`/api/coding-skills/${selected}`)
      .then((skill) => {
        setDraft(skill.markdown || "");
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
        body: JSON.stringify({ markdown: draft, ...flags }),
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
    const result = await skillRequest<{ ids: string[]; skipped?: { path: string }[] }>("/api/coding-skills/import", { method: "POST", body });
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
      for (const file of accepted) {
        const result = await importZip(file);
        imported += result.ids.length;
        skipped += result.skipped?.length ?? 0;
      }
      notify(importedNotice({ ids: Array.from({ length: imported }, (_, index) => String(index)), skipped: Array.from({ length: skipped }, () => ({ path: "" })) }));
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
      const result = await skillRequest<{ ids: string[]; skipped?: { path: string }[] }>("/api/coding-skills/import-url", {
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

  function toggleCategory(name: string) {
    setFlags((current) => {
      const next = current.categories.includes(name)
        ? current.categories.filter((item) => item !== name)
        : [...current.categories, name];
      return { ...current, categories: next.length ? next : ["general"] };
    });
  }

  const current = skills.find((skill) => skill.id === selected);
  const counts = Object.fromEntries(categories.map((name) => [name, skills.filter((skill) => skill.categories.includes(name)).length]));

  return (
    <section className="skills-page">
      <header className="skills-heading">
        <div>
          <h1>{t("Skills")}</h1>
          <p>{t("Se guardan aquí y la bandeja los despliega al abrir OpenCode o Claude Code. Un skill importado llega apagado.")}</p>
        </div>
      </header>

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
        {categories.map((name) => (
          <button
            type="button"
            key={name}
            className={category === name ? "active" : ""}
            aria-pressed={category === name}
            disabled={!counts[name] && category !== name}
            onClick={() => setCategory(category === name ? "" : name)}
          >
            {t(CATEGORY_LABELS[name] || name)}<b>{counts[name] || 0}</b>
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
              : group.repository || (kind === "zip" ? t("ZIP") : t("Archivo"));
            return <section className={kind === "default" ? "skill-group is-default" : "skill-group"} key={group.id}>
              <button type="button" className="skill-group-toggle" aria-expanded={open} onClick={() => toggleGroup(group.id)}>
                <ChevronRight size={16} className="chevron" />
                <Icon size={16} />
                <span>
                  <strong>{group.id === "default" ? t("Por defecto") : group.id === "catalog" ? t("Catálogo") : group.label}</strong>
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
                    {skill.categories.map((name) => <em key={name}>{t(CATEGORY_LABELS[name] || name)}</em>)}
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
                </div>
                <small>
                  {current.collection === "default" ? t("Por defecto") : current.collection === "catalog" ? t("Catálogo") : current.collection_label || t("Importación")}
                  {current.author ? ` · ${current.author}` : ""}
                  {current.repository ? " · " : ""}
                  {current.repository && <a href={current.repository} target="_blank" rel="noreferrer">{current.repository.replace(/^https:\/\/github\.com\//, "")}</a>}
                </small>
              </div>
              {current.origin !== "shipped" && <button type="button" className="button secondary" onClick={() => setPreview((value) => !value)}>
                {preview ? <Pencil size={16} /> : <Eye size={16} />}
                {preview ? t("Editar") : t("Ver HTML")}
              </button>}
            </div>
            <div className="skill-lead">{current.description}</div>
            {preview || current.origin === "shipped" ? (
              <div className="skill-preview"><MarkdownMessage content={markdownBody(draft)} /></div>
            ) : (
              <textarea value={draft} onChange={(event) => setDraft(event.target.value)} spellCheck={false} aria-label={t("Markdown del skill")} />
            )}
            {current.origin !== "shipped" && <div className="category-filters compact">
              {categories.map((name) => (
                <button type="button" key={name} className={flags.categories.includes(name) ? "active" : ""} onClick={() => toggleCategory(name)}>
                  {t(CATEGORY_LABELS[name] || name)}
                </button>
              ))}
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
              <button className="button" type="submit" disabled={busy}>{t("Guardar")}</button>
              <button type="button" className="button danger" disabled={busy} onClick={() => void remove()}>{t("Eliminar")}</button>
            </div>}
          </form>
        )}
      </div>
    </section>
  );
}
