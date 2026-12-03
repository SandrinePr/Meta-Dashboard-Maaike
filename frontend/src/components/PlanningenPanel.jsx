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

  return (
    <section className="card stack" aria-label="Planningen">
      <h3 style={{ marginTop: 0 }}>Planningen</h3>
      <article className="card stack" style={{ margin: 0 }}>
        <div className="row-actions wrap" style={{ justifyContent: "space-between" }}>
          <strong>{sunday?.label || "Elke zondag ophalen"}</strong>
          <span>{editing ? (
            <input type="time" value={timeDraft} onChange={(event) => setTimeDraft(event.target.value)} />
          ) : (
            sunday?.time || "09:00"
          )} · volgende wekker {formatWhen(sunday?.next_run) || "zondag 09:00"}</span>
        </div>
        <p className="hint" style={{ margin: 0 }}>{sunday?.execution_note}</p>
        <p className="hint" style={{ margin: 0 }}>{sunday?.message || "Nog nooit opgehaald"}{sunday?.scheduler_enabled ? " · automatische planning aan" : " · automatische planning uit"}</p>
        {(sunday?.items?.clients || []).map((item) => (
          <p key={`c-${item.id}`} className="hint" style={{ margin: 0 }}>
            {item.name}: {statusLabel(item)}
            {` · laatst gelukt ${formatWhen(item.last_success_at) || "—"}`}
            {item.status === "failed" ? " · laatste poging mislukt" : ""}
            {item.due ? ` · volgende ${formatWhen(item.next) || "de volgende ronde"}` : ""}
            {item.error ? ` · ${item.error}` : ""}
          </p>
        ))}
        {(sunday?.items?.competitors || []).map((item) => (
          <p key={`k-${item.client_id}-${item.username}`} className="hint" style={{ margin: 0 }}>
            @{item.username}: {statusLabel(item)}
            {` · laatst gelukt ${formatWhen(item.last_success_at) || "—"}`}
            {item.status === "failed" ? " · laatste poging mislukt" : ""}
            {` · volgende ${formatWhen(item.next) || "binnen 7 dagen"}`}
            {item.error ? ` · ${item.error}` : ""}
          </p>
        ))}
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
          <button className="secondary" type="button" onClick={async () => {
            const result = await api("/api/planning/sunday-fetch", { method: "PUT", body: { paused: !sunday?.paused } });
            setSunday(result);
          }}>{sunday?.paused ? "Hervatten" : "Pauzeren"}</button>
        </div>
        <div className="row-actions wrap">
          <input value={extraLabel} placeholder="Eigen planning" onChange={(event) => setExtraLabel(event.target.value)} />
          <button className="secondary" type="button" onClick={async () => {
            if (!extraLabel.trim()) return;
            const result = await api("/api/planning/sunday-fetch", { method: "PUT", body: { label: extraLabel, weekday: 6, time: "09:00" } });
            setSunday(result);
            setExtraLabel("");
          }}>Zelf een planning toevoegen</button>
        </div>
        {(sunday?.extras || []).map((item) => (
          <p key={item.id} className="hint" style={{ margin: 0 }}>{item.label} · {item.time_local}</p>
        ))}
      </article>
      <p className="hint">
        Drie planningen voor {client?.name || "deze klant"}. Klap een onderdeel open. De volgorde
        blijft bewaard na verversen.
      </p>
      {error ? <p className="banner error">{error}</p> : null}
      {order.map((id) => {
        const card = cards[id];
        if (!card) return null;
        return (
          <article key={id} className="card stack" style={{ margin: 0 }}>
            <div className="row-actions wrap" style={{ justifyContent: "space-between" }}>
              <button type="button" className="linkish" onClick={() => setOpen((current) => ({ ...current, [id]: !current[id] }))}>
                {open[id] ? "Verberg" : "Toon"} {card.title}
              </button>
              <span className="row-actions">
                <button type="button" className="secondary" onClick={() => move(id, -1)}>Omhoog</button>
                <button type="button" className="secondary" onClick={() => move(id, 1)}>Omlaag</button>
              </span>
            </div>
            {open[id] ? (
              <ul className="plain-list">
                <li>Wanneer: {card.when}</li>
                <li>Verantwoordelijke: {card.who}</li>
                <li>Automatisch of handmatig: {card.mode}</li>
              </ul>
            ) : (
              <p className="hint" style={{ margin: 0 }}>{card.when} · {card.mode}</p>
            )}
          </article>
        );
      })}
    </section>
  );
}
