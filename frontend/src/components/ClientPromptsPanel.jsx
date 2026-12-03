import { useCallback, useEffect, useState } from "react";
import { api } from "../api.js";

export const FEEDBACK_PROMPT_KEY = "feedback_post_instruction";

const SYSTEM_USE = {
  performance_analysis: "Wordt gebruikt als systeeminstructie bij feedback op een post.",
  general_instructions: "Wordt gebruikt als systeeminstructie bij feedback op een post.",
  quality_standard: "Wordt gebruikt als systeeminstructie bij feedback op een post.",
  post_analysis: "Vervangt de drie systeeminstructies hierboven wanneer deze override is opgeslagen.",
  trend_report: "Wordt gebruikt bij het algemene trendrapport.",
  client_report: "Wordt gebruikt bij het klantrapport.",
};

function dutchSaveError(exc) {
  const raw = String(exc?.message || exc || "").trim();
  if (!raw || /failed to fetch|networkerror|load failed/i.test(raw)) return "Opslaan lukte niet";
  return raw;
}

function blocksFromAnswers(answers) {
  const list = Array.isArray(answers.client_feedback_prompts) ? answers.client_feedback_prompts : [];
  const cleaned = list.map((item) => String(item || ""));
  if (cleaned.length) return cleaned;
  const single = String(answers[FEEDBACK_PROMPT_KEY] || "");
  return single ? [single] : [""];
}

export default function ClientPromptsPanel({ client, canEdit = true, onError }) {
  const [blocks, setBlocks] = useState([""]);
  const [systemPrompts, setSystemPrompts] = useState([]);
  const [loading, setLoading] = useState(false);
  const [ready, setReady] = useState(false);
  const [saveStatus, setSaveStatus] = useState("idle");
  const clientId = client?.id;

  const load = useCallback(async () => {
    if (!clientId) return;
    setLoading(true);
    setReady(false);
    setSaveStatus("idle");
    try {
      const [strategy, prompts] = await Promise.all([
        api(`/api/clients/${clientId}/strategy`),
        api("/api/prompt-settings"),
      ]);
      setBlocks(blocksFromAnswers(strategy.start_answers || {}));
      setSystemPrompts(prompts.prompts || []);
      setReady(true);
    } catch (exc) {
      onError?.(dutchSaveError(exc));
    } finally {
      setLoading(false);
    }
  }, [clientId, onError]);

  useEffect(() => {
    setBlocks([""]);
    setSystemPrompts([]);
    load();
  }, [clientId, load]);

  const clientText = blocks.map((item) => item.trim()).filter(Boolean).join("\n\n");
  const override = systemPrompts.find((item) => item.prompt_key === "post_analysis" && item.source === "dashboard_override");
  const systemText = override
    ? override.body_text
    : systemPrompts
        .filter((item) => ["performance_analysis", "general_instructions", "quality_standard"].includes(item.prompt_key))
        .map((item) => `=== ${item.label} ===\n${item.body_text || ""}`)
        .join("\n\n");
  const preview = `${systemText}\n\nKlantinstructie voor feedback op posts:\n${clientText || "(geen klantinstructie)"}`;

  async function save() {
    if (!clientId || !canEdit || !ready) return;
    setSaveStatus("saving");
    try {
      const current = await api(`/api/clients/${clientId}/strategy`);
      const start = { ...(current.start_answers || {}) };
      start.client_feedback_prompts = blocks;
      start[FEEDBACK_PROMPT_KEY] = clientText;
      await api(`/api/clients/${clientId}/strategy`, {
        method: "PUT",
        body: { start_answers: start },
      });
      setSaveStatus("saved");
    } catch (exc) {
      setSaveStatus("error");
      onError?.(dutchSaveError(exc));
    }
  }

  if (!client) {
    return <p className="banner">Kies links een klant om de prompts te bekijken.</p>;
  }

  return (
    <section className="stack" aria-label="Prompts van deze klant">
      <h3 style={{ margin: 0 }}>Prompts voor {client.name}</h3>
      <p className="hint">
        De systeeminstructies zijn gelijk voor elke klant. De klantinstructie hieronder geldt alleen voor {client.name}
        en wordt bij de volgende postfeedback vóór de analyse gezet.
      </p>
      <article className="card stack">
        <h3>Klantinstructie</h3>
        {blocks.map((block, index) => (
          <label key={index}>
            Instructie {index + 1}
            <textarea
              rows={8}
              value={block}
              disabled={!canEdit || loading || !ready}
              onChange={(event) => {
                const next = [...blocks];
                next[index] = event.target.value;
                setBlocks(next);
                setSaveStatus("idle");
              }}
            />
            {canEdit ? (
              <button
                className="secondary"
                type="button"
                onClick={() => setBlocks(blocks.filter((_, item) => item !== index).concat(blocks.length === 1 ? [""] : []))}
              >
                Verwijderen
              </button>
            ) : null}
          </label>
        ))}
        {canEdit ? (
          <div className="row-actions">
            <button className="secondary" type="button" onClick={() => setBlocks([...blocks, ""])}>
              Tekst toevoegen
            </button>
            <button className="primary" type="button" disabled={!ready || saveStatus === "saving"} onClick={save}>
              {saveStatus === "saving" ? "Bezig…" : "Opslaan"}
            </button>
            {saveStatus === "saved" ? <span className="hint">Opgeslagen</span> : null}
          </div>
        ) : null}
      </article>
      <article className="card stack">
        <h3>Systeeminstructies</h3>
        {systemPrompts.map((prompt) => (
          <label key={prompt.prompt_key}>
            {prompt.label}
            <span className="hint">{SYSTEM_USE[prompt.prompt_key] || prompt.description}</span>
            <textarea rows={8} readOnly value={prompt.body_text || ""} />
          </label>
        ))}
      </article>
      <details className="card stack">
        <summary>Volledige prompt die de volgende postfeedback gebruikt</summary>
        <textarea rows={14} readOnly value={preview} />
      </details>
    </section>
  );
}
