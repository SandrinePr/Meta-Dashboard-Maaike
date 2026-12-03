import { useEffect, useState } from "react";
import { api } from "../api.js";

const STORAGE_KEY = "hamster-planning-order";
const DEFAULT_ORDER = ["posts", "competitors", "trend"];

function formatWhen(value) {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  const parts = new Intl.DateTimeFormat("nl-NL", {
    timeZone: "Europe/Amsterdam",
    day: "numeric",
    month: "long",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  }).formatToParts(date);
  const pick = (type) => parts.find((part) => part.type === type)?.value || "";
  return `${pick("day")} ${pick("month")} ${pick("year")} om ${pick("hour")}:${pick("minute")}`;
}

function statusLabel(item) {
  if (item.skipped) return "Overgeslagen";
  const raw = String(item.status || "").toLowerCase();
  if (raw === "failed" || raw === "error") return "Mislukt";
  if (raw === "done" || raw === "success") return "Afgerond";
  if (!item.last_success_at) return "Nog niet gesynchroniseerd";
  if (raw === "wacht op wekker") return "Wacht op de volgende ronde";
  return "Bijgewerkt";
}

function loadOrder() {
  try {
    const raw = JSON.parse(window.localStorage.getItem(STORAGE_KEY) || "[]");
    if (!Array.isArray(raw)) return [...DEFAULT_ORDER];
    const known = raw.filter((id) => DEFAULT_ORDER.includes(id));
    for (const id of DEFAULT_ORDER) {
      if (!known.includes(id)) known.push(id);
    }
    return known;
  } catch {
    return [...DEFAULT_ORDER];
  }
}

/**
 * The three existing schedules: post check, competitor check, monthly trend.
 * Order is stored in this browser.
 */
export default function PlanningenPanel({ client }) {
  const [order, setOrder] = useState(loadOrder);
  const [open, setOpen] = useState({ posts: true, competitors: false, trend: false });
  const [posts, setPosts] = useState(null);
  const [competitors, setCompetitors] = useState(null);
  const [trend, setTrend] = useState(null);
  const [sunday, setSunday] = useState(null);
  const [editing, setEditing] = useState(false);
  const [timeDraft, setTimeDraft] = useState("09:00");
  const [extraLabel, setExtraLabel] = useState("");
  const [showForm, setShowForm] = useState(false);
  const [form, setForm] = useState({ name: "", kind: "handmatig", day: "6", time: "09:00", who: "" });
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(order));
  }, [order]);

  useEffect(() => {
    if (!client?.id) return undefined;
    let cancelled = false;
    setError("");
    Promise.all([
      api("/api/planning/sunday-fetch").catch(() => null),
      api(`/api/clients/${client.id}/logs/weekly-plan`).catch(() => null),
      api(`/api/clients/${client.id}/comparison/schedule`).catch(() => null),
      api("/api/report-planning/monthly-trend").catch(() => null),
    ]).then(([sundayPlan, postPlan, compPlan, trendPlan]) => {
      if (cancelled) return;
      setSunday(sundayPlan);
      if (sundayPlan?.time) setTimeDraft(sundayPlan.time);
      setPosts(postPlan?.weekly_plan || postPlan || null);
      setCompetitors(compPlan?.weekly_plan || compPlan || null);
      setTrend(trendPlan);
    }).catch(() => {
      if (!cancelled) setError("Planningen laden is niet gelukt.");
    });
    return () => {
      cancelled = true;
    };
  }, [client?.id]);

  function move(id, direction) {
    setOrder((current) => {
      const next = [...current];
      const index = next.indexOf(id);
      const target = index + direction;
      if (index < 0 || target < 0 || target >= next.length) return current;
      const [item] = next.splice(index, 1);
      next.splice(target, 0, item);
      return next;
    });
  }

  const cards = {
    posts: {
      title: "Berichtencontrole",
      when: posts?.enabled
        ? `${posts.weekday_label || "Vaste dag"} om ${posts.time || "—"}`
        : "Nog geen vaste dag",
      who: posts?.responsible_name || "Nog geen verantwoordelijke",
      mode: "Handmatig afronden. HAMSTER plant het moment, jij rondt de controle af.",
    },
    competitors: {
      title: "Concurrentencontrole",
      when: competitors?.enabled
        ? `${competitors.weekday_label || competitors.next_label || "Vaste dag"} om ${competitors.time || "—"}`
        : "Nog geen vaste dag",
      who: competitors?.responsible_name || "Nog geen verantwoordelijke",
      mode: "Ophalen kan automatisch buiten werktijd. De controle zelf doe je handmatig.",
    },
    trend: {
      title: "Algemeen trendrapport",
      when: trend?.next_run?.label_nl || "1e van de maand om 06:00 (Nederlandse tijd)",
      who: "HAMSTER (geen persoon)",
      mode: trend?.production_schedule_active
        ? "Automatisch, productie staat aan."
        : "Alleen simulatie. Productie staat uit, er wordt nog geen echt rapport aangemaakt.",
    },
  };

  const clientItem = (sunday?.items?.clients || []).find((item) => item.name === client?.name);
  const nextRun = formatWhen(sunday?.next_run) || "zondag om 09:00";
  const days = ["maandag", "dinsdag", "woensdag", "donderdag", "vrijdag", "zaterdag", "zondag"];

  return (
    <section className="stack" aria-label="Planningen">
      <article className="card stack">
        <h3 style={{ marginTop: 0 }}>Automatisch ophalen</h3>
        <p>Klantberichten, statistieken en concurrenten. Elke week. Verwachte uitvoering: {nextRun}. Het kan iets later starten.</p>
        <p>Laatst opgehaald: {formatWhen(sunday?.last_sync?.at) || "nog niet"} · Status: {sunday?.paused ? "Gepauzeerd" : sunday?.scheduler_enabled ? "Actief" : "Uit"}</p>
        <p>{clientItem ? `${client?.name}: ${statusLabel(clientItem)}. Laatst gelukt: ${formatWhen(clientItem.last_success_at) || "—"}.` : null}</p>
        <div className="row-actions wrap">
          <button className="primary" type="button" disabled={busy === "run"} onClick={async () => {
            setBusy("run");
            try {
              const result = await api("/api/planning/sunday-fetch/run", { method: "POST", body: { force: true } });
              setSunday(result);
            } catch (exc) {
              setError(exc.message || "Ophalen is niet gelukt.");
            } finally {
              setBusy("");
            }
          }}>{busy === "run" ? "Bezig…" : "Nu ophalen"}</button>
          <button className="secondary" type="button" onClick={async () => {
            if (!editing) {
              setEditing(true);
              return;
            }
            const result = await api("/api/planning/sunday-fetch", { method: "PUT", body: { time: timeDraft } });
            setSunday(result);
            setEditing(false);
          }}>{editing ? "Bewaar tijd" : "Wijzigen"}</button>
          {editing ? <input type="time" value={timeDraft} onChange={(event) => setTimeDraft(event.target.value)} /> : null}
          <button className="secondary" type="button" onClick={async () => {
            const result = await api("/api/planning/sunday-fetch", { method: "PUT", body: { paused: !sunday?.paused } });
            setSunday(result);
          }}>{sunday?.paused ? "Hervatten" : "Pauzeren"}</button>
        </div>
        <details>
          <summary>Technische details</summary>
          <p className="hint">{sunday?.execution_note}</p>
          <p className="hint">{sunday?.message}</p>
          {(sunday?.items?.clients || []).map((item) => (
            <p key={item.id} className="hint">{item.name}: {statusLabel(item)} · laatst gelukt {formatWhen(item.last_success_at) || "—"}{item.error ? ` · ${item.error}` : ""}</p>
          ))}
          {(sunday?.items?.competitors || []).map((item) => (
            <p key={`${item.client_id}-${item.username}`} className="hint">@{item.username}: {statusLabel(item)} · laatst gelukt {formatWhen(item.last_success_at) || "—"}</p>
          ))}
        </details>
      </article>
      <article className="card stack">
        <div className="row-actions wrap" style={{ justifyContent: "space-between" }}>
          <h3 style={{ margin: 0 }}>Mijn planningen</h3>
          <button className="primary" type="button" onClick={() => setShowForm((open) => !open)}>+ Planning toevoegen</button>
        </div>
        {showForm ? (
          <form className="stack" onSubmit={async (event) => {
            event.preventDefault();
            if (!form.name.trim()) return;
            if (form.kind === "automatisch") {
              const result = await api("/api/planning/sunday-fetch", {
                method: "PUT",
                body: { label: form.name, weekday: Number(form.day), time: form.time },
              });
              setSunday(result);
            } else if (client?.id) {
              await api(`/api/clients/${client.id}/logs/weekly-plan`, {
                method: "PUT",
                body: { enabled: true, weekday: Number(form.day), time: form.time, note: form.name, responsible_name: form.who },
              });
              const plan = await api(`/api/clients/${client.id}/logs/weekly-plan`);
              setPosts(plan.weekly_plan || plan);
            }
            setForm({ name: "", kind: "handmatig", day: "6", time: "09:00", who: "" });
            setShowForm(false);
          }}>
            <label>Taaknaam<input value={form.name} onChange={(event) => setForm({ ...form, name: event.target.value })} /></label>
            <label>Type
              <select value={form.kind} onChange={(event) => setForm({ ...form, kind: event.target.value })}>
                <option value="handmatig">Handmatige controle</option>
                <option value="automatisch">Automatisch ophalen</option>
              </select>
            </label>
            <label>Dag
              <select value={form.day} onChange={(event) => setForm({ ...form, day: event.target.value })}>
                {days.map((name, index) => <option key={name} value={String(index)}>{name}</option>)}
              </select>
            </label>
            <label>Tijdstip<input type="time" value={form.time} onChange={(event) => setForm({ ...form, time: event.target.value })} /></label>
            {form.kind === "handmatig" ? (
              <label>Verantwoordelijke<input value={form.who} onChange={(event) => setForm({ ...form, who: event.target.value })} /></label>
            ) : <p className="hint">Verwachte uitvoering op de eerstvolgende wekker na dit tijdstip.</p>}
            <button className="primary" type="submit">Opslaan</button>
          </form>
        ) : null}
        <p>{cards.posts.title}: {cards.posts.when}. {cards.posts.who}. Handmatige controle.</p>
        <p>{cards.competitors.title}: {cards.competitors.when}. {cards.competitors.who}. Automatisch ophalen, handmatig controleren.</p>
        {(sunday?.extras || []).map((item) => (
          <p key={item.id}>{item.label} · {days[Number(item.weekday)] || "dag"} · {item.time_local} · Automatisch ophalen</p>
        ))}
        {trend?.production_schedule_active ? <p>Trendrapport: {cards.trend.when}. Automatische taak.</p> : <p className="hint">Het trendrapport is nog geen actieve automatische taak.</p>}
      </article>
      {error ? <p className="banner error">{error}</p> : null}
    </section>
  );
}
