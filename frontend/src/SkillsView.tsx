import { FormEvent, useCallback, useEffect, useMemo, useState } from "react";
import { Eye, Pencil, Search, X } from "lucide-react";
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
  files: SkillFile[];
  markdown?: string;
};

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
};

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
  const [draft, setDraft] = useState("");
  const [flags, setFlags] = useState({ opencode: false, claude: false, invoke: "manual" as "auto" | "manual", categories: ["general"] });
  const [preview, setPreview] = useState(true);
  const [url, setUrl] = useState("");
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    skillRequest<{ skills: SkillSummary[]; categories: string[] }>("/api/coding-skills")
      .then((data) => {
        setSkills(data.skills);
        setCategories(data.categories);
        setSelected((current) => current || data.skills[0]?.id || "");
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

  const visible = useMemo(() => {
    const needle = query.trim().toLowerCase();
    return skills.filter((skill) => {
      if (category && !skill.categories.includes(category)) return false;
      if (!needle) return true;
      return `${skill.id} ${skill.description}`.toLowerCase().includes(needle);
    });
  }, [skills, query, category]);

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
    setBusy(true);
    try {
      const result = await skillRequest<{ ids: string[] }>("/api/coding-skills/import", { method: "POST", body });
      notify(t("Importados {count} skills, desactivados hasta que los revises", { count: result.ids.length }));
      setSelected(result.ids[0] || "");
      load();
    } catch (error) {
      notify(error instanceof Error ? error.message : t("No se pudo importar el ZIP"), true);
    } finally {
      setBusy(false);
    }
  }

  async function importUrl(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    try {
      const result = await skillRequest<{ ids: string[] }>("/api/coding-skills/import-url", {
        method: "POST",
        body: JSON.stringify({ url }),
      });
      notify(t("Importados {count} skills, desactivados hasta que los revises", { count: result.ids.length }));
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
      const categories = current.categories.includes(name)
        ? current.categories.filter((item) => item !== name)
        : [...current.categories, name];
      return { ...current, categories: categories.length ? categories : ["general"] };
    });
  }

  const current = skills.find((skill) => skill.id === selected);

  return (
    <section className="skills-page">
      <header className="skills-heading">
        <div>
          <h1>{t("Skills")}</h1>
          <p>{t("Se guardan aquí y la bandeja los despliega al abrir OpenCode o Claude Code. Un skill importado llega apagado.")}</p>
        </div>
      </header>
      <div className="skills-import">
        <label className="button secondary skill-file">
          {t("Importar ZIP")}
          <input type="file" accept=".zip,application/zip" hidden disabled={busy} onChange={(event) => {
            const file = event.target.files?.[0];
            event.target.value = "";
            if (file) void importZip(file);
          }} />
        </label>
        <form onSubmit={importUrl}>
          <input value={url} onChange={(event) => setUrl(event.target.value)} placeholder={t("https://github.com/usuario/repo")} aria-label={t("URL del skill")} />
          <button className="button secondary" type="submit" disabled={busy || !url.trim()}>{t("Importar URL")}</button>
        </form>
      </div>
      <div className="skills-layout">
        <div className="skills-list">
          <label className="local-model-search">
            <Search size={20} />
            <input value={query} onChange={(event) => setQuery(event.target.value)} placeholder={t("Buscar skills")} aria-label={t("Buscar skills")} />
            <button type="button" hidden={!query} onClick={() => setQuery("")} aria-label={t("Limpiar búsqueda")}><X size={16} /></button>
          </label>
          <div className="category-filters compact">
            <button type="button" className={category ? "" : "active"} onClick={() => setCategory("")}>{t("Todas")}</button>
            {categories.map((name) => (
              <button type="button" key={name} className={category === name ? "active" : ""} onClick={() => setCategory(name)}>
                {t(CATEGORY_LABELS[name] || name)}
              </button>
            ))}
          </div>
          {visible.map((skill) => (
            <button type="button" key={skill.id} className={skill.id === selected ? "skill-row active" : "skill-row"} onClick={() => setSelected(skill.id)}>
              <strong>{skill.id}</strong>
              <span>{skill.description}</span>
            </button>
          ))}
          {!visible.length && <p className="skills-empty">{t("Ningún skill con ese filtro")}</p>}
        </div>
        {current && (
          <form className="skill-editor" onSubmit={save}>
            <div className="skill-editor-bar">
              <div>
                <h2>{current.id}</h2>
                <small>{current.origin === "catalog" ? t("Catálogo") : current.origin === "url" ? current.source_url : t("ZIP importado")}</small>
              </div>
              <button type="button" className="button secondary" onClick={() => setPreview((value) => !value)}>
                {preview ? <Pencil size={16} /> : <Eye size={16} />}
                {preview ? t("Editar") : t("Ver HTML")}
              </button>
            </div>
            {preview ? (
              <div className="skill-preview"><MarkdownMessage content={markdownBody(draft)} /></div>
            ) : (
              <textarea value={draft} onChange={(event) => setDraft(event.target.value)} spellCheck={false} aria-label={t("Markdown del skill")} />
            )}
            <div className="category-filters compact">
              {categories.map((name) => (
                <button type="button" key={name} className={flags.categories.includes(name) ? "active" : ""} onClick={() => toggleCategory(name)}>
                  {t(CATEGORY_LABELS[name] || name)}
                </button>
              ))}
            </div>
            <div className="skill-switches">
              <label><input type="checkbox" checked={flags.opencode} onChange={(event) => setFlags({ ...flags, opencode: event.target.checked })} /> OpenCode</label>
              <label><input type="checkbox" checked={flags.claude} onChange={(event) => setFlags({ ...flags, claude: event.target.checked })} /> Claude Code</label>
              <label><input type="checkbox" checked={flags.invoke === "manual"} onChange={(event) => setFlags({ ...flags, invoke: event.target.checked ? "manual" : "auto" })} /> {t("Solo si lo pido")}</label>
            </div>
            {!!current.files.length && (
              <ul className="skill-files">
                {current.files.map((file) => <li key={file.path}>{file.path}</li>)}
              </ul>
            )}
            <div className="skill-actions">
              <button className="button" type="submit" disabled={busy}>{t("Guardar")}</button>
              <button type="button" className="button danger" disabled={busy} onClick={() => void remove()}>{t("Eliminar")}</button>
            </div>
          </form>
        )}
      </div>
    </section>
  );
}
