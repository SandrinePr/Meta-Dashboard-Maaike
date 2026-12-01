import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../api.js";

/** Field the local post-feedback request reads for this client. */
export const FEEDBACK_PROMPT_KEY = "feedback_post_instruction";

function dutchSaveError(exc) {
  const raw = String(exc?.message || exc || "").trim();
  if (!raw || /failed to fetch|networkerror|load failed/i.test(raw)) return "Opslaan lukte niet";
  return raw;
}

/**
 * Editable feedback prompt for the selected client.
 * Stored in the same strategy start_answers field the feedback request uses.
 */
export default function ClientPromptsPanel({ client, canEdit = true, onError }) {
  const [value, setValue] = useState("");
  const [loading, setLoading] = useState(false);
  const [ready, setReady] = useState(false);
  const [saveStatus, setSaveStatus] = useState("idle");
  const storedRef = useRef("");
  const clientId = client?.id;

  const load = useCallback(async () => {
    if (!clientId) return;
    setLoading(true);
    setReady(false);
    setSaveStatus("idle");
    try {
      const payload = await api(`/api/clients/${clientId}/strategy`);
      const saved = String((payload.start_answers || {})[FEEDBACK_PROMPT_KEY] || "");
      storedRef.current = saved;
      setValue(saved);
      setReady(true);
    } catch (exc) {
      onError?.(dutchSaveError(exc));
    } finally {
      setLoading(false);
    }
  }, [clientId, onError]);

  useEffect(() => {
    setValue("");
    storedRef.current = "";
    load();
  }, [clientId, load]);

  async function save() {
    if (!clientId || !canEdit || !ready) return;
    setSaveStatus("saving");
    try {
      const current = await api(`/api/clients/${clientId}/strategy`);
      const start = { ...(current.start_answers || {}) };
      start[FEEDBACK_PROMPT_KEY] = value;
      const payload = await api(`/api/clients/${clientId}/strategy`, {
        method: "PUT",
        body: { start_answers: start },
      });
      const saved = String((payload.start_answers || {})[FEEDBACK_PROMPT_KEY] || "");
      storedRef.current = saved;
      setValue(saved);
      setSaveStatus("saved");
    } catch (exc) {
      setSaveStatus("error");
      onError?.(dutchSaveError(exc));
    }
  }

  if (!client) {
    return <p className="banner">Kies links een klant om de prompt te bekijken of aan te passen.</p>;
  }

  return (
    <section className="card stack" id="settings-client-prompts" aria-label="Prompt voor feedback op posts">
      <h3 style={{ margin: 0 }}>{client.name}</h3>
      <label>
        Prompt voor feedback op posts
        <textarea
          rows={8}
          value={value}
          disabled={!canEdit || loading || !ready}
          onChange={(e) => {
            setValue(e.target.value);
            setSaveStatus("idle");
          }}
          placeholder={loading ? "Prompt laden…" : "Typ hier de prompt voor feedback op posts."}
        />
      </label>
      {canEdit ? (
        <div className="row-actions">
          <button className="primary" type="button" disabled={!ready || saveStatus === "saving"} onClick={save}>
            {saveStatus === "saving" ? "Bezig…" : "Prompt opslaan"}
          </button>
          {saveStatus === "saved" ? <span className="hint">Opgeslagen</span> : null}
          {saveStatus === "error" ? <span className="hint">Opslaan lukte niet</span> : null}
        </div>
      ) : (
        <p className="hint">Je mag deze prompt niet bewerken met je huidige rol.</p>
      )}
    </section>
  );
}
