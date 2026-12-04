import { useEffect, useMemo, useState } from "react";
import { api, apiUrl } from "../api.js";
import NewAnalysisWizard from "../components/NewAnalysisWizard.jsx";

function money(range) {
  if (!range) return "onbekend";
  if (range.low == null && range.high == null) return "onbekend";
  return `USD ${range.low} – ${range.high} (schatting)`;
}

const STATUS_LABEL = {
  draft: "concept",
  prepared: "voorbereid",
  running: "bezig",
  completed: "voltooid",
  failed: "mislukt",
  mock_completed: "simulatie voltooid",
};

function reportTypeLabel(type) {
  if (type === "client") return "Klantrapport";
  if (type === "trend") return "Algemeen trendrapport";
  return type || "Rapport";
}

const MONTHS_NL = [
  "",
  "januari",
  "februari",
  "maart",
  "april",
  "mei",
  "juni",
  "juli",
  "augustus",
  "september",
  "oktober",
  "november",
  "december",
];

function monthLabelNl(year, month) {
  if (year && month >= 1 && month <= 12) return `${MONTHS_NL[month]} ${year}`;
  return "—";
}

function isTestReport(report) {
  const title = String(report?.title || "").toLowerCase();
  const origin = String(report?.origin || "").toLowerCase();
  const year = Number(report?.period_year || 0);
  return (
    Boolean(report?.is_mock) ||
    year >= 2030 ||
    /\bqa\b|testrapport|testreport/.test(title) ||
    origin.includes("qa") ||
    origin.includes("test")
  );
}

function isTechnicalTitle(title) {
  const t = String(title || "").trim().toLowerCase();
  if (!t) return true;
  return (
    t.startsWith("client report") ||
    t.startsWith("created in") ||
    t.startsWith("qa real") ||
    t.startsWith("social trends – planning") ||
    t.includes("json-syntaxherstel")
  );
}

function displayReportTitle(r, clientName = "Klant") {
  const raw = String(r?.title || "").trim();
  if (raw && !isTechnicalTitle(raw)) return raw;
  if (r?.report_type === "trend") {
    return `Algemeen trendrapport – ${monthLabelNl(r.period_year, r.period_month)}`;
  }
  return `${clientName} – Maandrapport ${monthLabelNl(r?.period_year, r?.period_month)}`;
}

function reportStatusDisplay(r) {
  return resolveReportBadge(r).label;
}

function PencilIcon() {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" aria-hidden="true" focusable="false">
      <path
        fill="currentColor"
        d="M3 17.25V21h3.75L17.81 9.94l-3.75-3.75L3 17.25zm17.71-10.04a1.003 1.003 0 0 0 0-1.42l-2.54-2.54a1.003 1.003 0 0 0-1.42 0l-1.83 1.83 3.96 3.96 1.83-1.83z"
      />
    </svg>
  );
}

function resolveReportBadge(r, presentation = null) {
  if (r?.is_approved || presentation?.status?.approved) {
    return { code: "approved", label: "Goedgekeurd" };
  }
  if (r?.status === "failed") {
    return { code: "generation_failed", label: "Mislukt" };
  }
  if (r?.status === "prepared" || !r?.executed_at) {
    return { code: "prepared", label: "Voorbereid" };
  }
  const partial = Boolean(
    r?.is_partial || presentation?.status?.partial || presentation?.status?.code === "partial_concept"
  );
  if (partial) {
    return { code: "partial_concept", label: "Concept (aanvullende bron mist)" };
  }
  if (r?.review_status === "approved") {
    return { code: "approved", label: "Goedgekeurd" };
  }
  if (
    r?.review_status === "awaiting_review" ||
    r?.review_status === "in_review" ||
    r?.review_status === "final_draft" ||
    r?.can_review ||
    r?.status === "completed" ||
    r?.status === "mock_completed"
  ) {
    return {
      code: "awaiting_review",
      label: "Klaar voor controle",
    };
  }
  return { code: r?.status || "onbekend", label: STATUS_LABEL[r?.status] || r?.status || "—" };
}

function formatReportDate(value) {
  if (!value) return "—";
  const raw = String(value).replace("Z", "+00:00");
  const dt = new Date(raw);
  if (Number.isNaN(dt.getTime())) return String(value).slice(0, 16);
  return dt.toLocaleString("nl-NL", {
    year: "numeric",
    month: "short",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function periodLabel(r) {
  if (!r) return "—";
  return monthLabelNl(r.period_year, r.period_month);
}

function groupSavedReports(reports) {
  const map = new Map();
  for (const r of reports || []) {
    const key = `${r.report_type}:${r.period_year}-${String(r.period_month).padStart(2, "0")}`;
    if (!map.has(key)) map.set(key, []);
    map.get(key).push(r);
  }
  return Array.from(map.entries())
    .map(([key, items]) => {
      const sorted = [...items].sort((a, b) => b.version - a.version || b.id - a.id);
      return {
        key,
        report_type: sorted[0].report_type,
        period: periodLabel(sorted[0]),
        latest: sorted[0],
        older: sorted.slice(1),
      };
    })
    .sort((a, b) => {
      const da = a.latest.updated_at || a.latest.executed_at || a.latest.prepared_at || "";
      const db = b.latest.updated_at || b.latest.executed_at || b.latest.prepared_at || "";
      return String(db).localeCompare(String(da)) || b.latest.id - a.latest.id;
    });
}

async function downloadReportPdf(clientId, reportId, { setBusy, setError, setNotice, preview = false }) {
  setBusy(true);
  setError("");
  try {
    const response = await fetch(apiUrl(`/api/clients/${clientId}/reports/${reportId}/pdf`), {
      method: "GET",
      credentials: "include",
    });
    if (!response.ok) {
      let detailMsg = "PDF downloaden is mislukt.";
      try {
        const payload = await response.json();
        if (payload?.detail) detailMsg = payload.detail;
      } catch {
        /* ignore */
      }
      throw new Error(detailMsg);
    }
    const blob = await response.blob();
    const disposition = response.headers.get("Content-Disposition") || "";
    const match = /filename="([^"]+)"/i.exec(disposition);
    const filename = match?.[1] || `klantrapport-${reportId}.pdf`;
    const url = URL.createObjectURL(blob);
    if (preview) {
      window.open(url, "_blank", "noopener");
      setNotice(`PDF geopend voor rapport #${reportId}.`);
      return;
    }
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = filename;
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
    URL.revokeObjectURL(url);
    setNotice(`PDF gedownload voor rapport #${reportId}.`);
  } catch (exc) {
    setError(exc.message || "PDF downloaden is mislukt.");
  } finally {
    setBusy(false);
  }
}

const MOCK_SCENARIOS = [
  { value: "success_with_sources", label: "Volledig testscenario" },
  { value: "sources_missing", label: "Onvoldoende bronnen" },
  { value: "search_not_configured", label: "Zoekdienst niet ingesteld" },
  { value: "insufficient_budget", label: "Budgetlimiet bereikt" },
  { value: "generation_failed", label: "Generatie mislukt" },
];

function ReportHome({ client, reports, canEdit, onOpenReport, onDownload, onOpenSetup, onReload }) {
  const now = new Date();
  const [mode, setMode] = useState("client");
  const [cursor, setCursor] = useState(null);
  const [schedule, setSchedule] = useState(null);
  const [updatePdf, setUpdatePdf] = useState(false);
  const [actionNote, setActionNote] = useState("");
  const [inspect, setInspect] = useState(null);
  const [sourcesOpen, setSourcesOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  function shift(delta) {
    const date = new Date(cursor.year, cursor.month - 1 + delta, 1);
    setCursor({ year: date.getFullYear(), month: date.getMonth() + 1 });
    setSourcesOpen(false);
  }

  useEffect(() => {
    api("/api/report-schedule")
      .then(setSchedule)
      .catch(() => setSchedule(null));
  }, [client.id]);

  useEffect(() => {
    if (cursor || !reports) return;
    const latest = (reports || [])
      .filter((item) => item.report_type === "client" && !isTestReport(item))
      .sort((a, b) => (b.period_year - a.period_year) || (b.period_month - a.period_month) || (b.id - a.id))[0];
    if (latest) {
      setCursor({ year: Number(latest.period_year), month: Number(latest.period_month) });
    } else {
      setCursor({ year: now.getFullYear(), month: now.getMonth() + 1 });
    }
  }, [reports, cursor]);

  useEffect(() => {
    if (!cursor) return undefined;
    let cancelled = false;
    setError("");
    const qs = new URLSearchParams({
      period_year: String(cursor.year),
      period_month: String(cursor.month),
    });
    api(`/api/clients/${client.id}/reports/client/inspect?${qs}`)
      .then((payload) => {
        if (!cancelled) setInspect(payload);
      })
      .catch((exc) => {
        if (!cancelled) setError(exc.message || "De rapportstatus kon niet worden geladen.");
      });
    return () => {
      cancelled = true;
    };
  }, [client.id, cursor]);

  const monthTitle = cursor
    ? `${MONTHS_NL[cursor.month]} ${cursor.year}`.replace(/^./, (ch) => ch.toUpperCase())
    : "";
  const clientPeriod = inspect?.period?.label_nl || "";
  const type = mode === "trend" ? "trend" : "client";
  const reportName = mode === "trend"
    ? `Algemeen trendrapport – ${monthTitle}`
    : `${client.name} – Klantrapport ${monthTitle}`;
  const period = mode === "trend" ? monthTitle : clientPeriod;
  const visibleReports = (reports || []).filter((item) => !isTestReport(item));
  const current = visibleReports
    .filter(
      (item) =>
        item.report_type === type &&
        cursor &&
        Number(item.period_year) === cursor.year &&
        Number(item.period_month) === cursor.month,
    )
    .sort((a, b) => b.id - a.id)[0];
  const linkedTrend = current?.linked_trend_report_id
    ? (reports || []).find((item) => item.id === current.linked_trend_report_id)
    : null;
  const badge = current ? resolveReportBadge(current) : null;
  const missing = mode === "client"
    ? (inspect?.sources_overview?.sources || []).filter((src) => src.required && !src.ready)
    : [];
  const firstMissing = missing[0];
  const missingKey = firstMissing?.id || firstMissing?.key || "";

  let status = "Klaar om te starten";
  let action = mode === "trend" ? "Maak trendrapport" : "Maak klantrapport";
  let kind = "start";
  if (badge?.code === "approved" || current?.is_approved) {
    status = "Goedgekeurd";
    action = "Download PDF";
    kind = "approved";
  } else if (current) {
    status = "Concept";
    action = "Bewerk rapport";
    kind = "edit";
  } else if (mode === "client" && firstMissing) {
    status = missingKey === "trend"
      ? `Het trendrapport van ${MONTHS_NL[cursor.month]} ontbreekt`
      : `${firstMissing.label || "Verplichte bron"} ontbreekt`;
    action = missingKey === "trend" ? "Maak trendrapport" : firstMissing.cta_label || "Naar klant";
    kind = "missing";
  }

  async function act() {
    if (kind === "approved") {
      onDownload(current.id);
      return;
    }
    if (kind === "edit") {
      onOpenReport(current.id);
      return;
    }
    if (kind === "missing" && missingKey === "trend") {
      setMode("trend");
      return;
    }
    if (kind === "missing") {
      onOpenSetup?.();
      return;
    }
    setBusy(true);
    setError("");
    try {
      if (mode === "trend") {
        const sim = await api("/api/report-planning/monthly-trend/simulate", {
          method: "POST",
          body: { year: cursor.year, month: cursor.month, simulate_without_paid_ai: true },
        });
        if (sim.report_id) onOpenReport(sim.report_id);
      } else {
        const prep = await api(`/api/clients/${client.id}/reports/client/prepare`, {
          method: "POST",
          body: {
            period_year: cursor.year,
            period_month: cursor.month,
            title: `${client.name} – ${monthTitle}`,
          },
        });
        const id = prep?.report?.id || prep?.report_id;
        await api(`/api/clients/${client.id}/reports/${id}/mock`, {
          method: "POST",
          body: { scenario: "success_with_sources" },
        });
        onOpenReport(id);
      }
    } catch (exc) {
      setError(exc.message || "Het rapport kon niet worden gestart.");
    } finally {
      setBusy(false);
    }
  }

  const [pdfUrl, setPdfUrl] = useState("");
  const [chat, setChat] = useState([]);
  const [draft, setDraft] = useState("");
  const [chatBusy, setChatBusy] = useState(false);

  useEffect(() => {
    if (!current?.id) {
      setChat([]);
      return undefined;
    }
    let cancelled = false;
    api(`/api/clients/${client.id}/reports/${current.id}/chat`)
      .then((payload) => {
        if (!cancelled) setChat(payload.messages || []);
      })
      .catch(() => {
        if (!cancelled) setChat([]);
      });
    return () => {
      cancelled = true;
    };
  }, [client.id, current?.id]);

  useEffect(() => {
    if (!current?.id) {
      setPdfUrl("");
      return undefined;
    }
    let cancelled = false;
    let objectUrl = "";
    fetch(apiUrl(`/api/clients/${client.id}/reports/${current.id}/pdf`), { credentials: "include" })
      .then((response) => {
        if (!response.ok) throw new Error("Het rapport kon niet worden getoond.");
        return response.blob();
      })
      .then((blob) => {
        if (cancelled) return;
        objectUrl = URL.createObjectURL(blob);
        setPdfUrl(objectUrl);
      })
      .catch((exc) => {
        if (!cancelled) setError(exc.message || "Het rapport kon niet worden getoond.");
      });
    return () => {
      cancelled = true;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [client.id, current?.id]);

  async function sendChat(event) {
    event.preventDefault();
    const text = draft.trim();
    if (!text || !current?.id) return;
    setDraft("");
    setChat((items) => [...items, { role: "user", text }]);
    setChatBusy(true);
    try {
      const payload = await api(`/api/clients/${client.id}/reports/${current.id}/chat`, {
        method: "POST",
        body: { message: text, update_pdf: updatePdf },
      });
      setChat(payload.messages || []);
      setActionNote(payload.reply || "");
      if (payload.new_report_id) onReload?.();
    } catch (exc) {
      setChat((items) => [...items, { role: "assistant", text: exc.message || "Het antwoord lukte niet." }]);
    } finally {
      setChatBusy(false);
    }
  }

  async function regenerate() {
    if (!current?.id) return;
    setBusy(true);
    setError("");
    try {
      const payload = await api(`/api/clients/${client.id}/reports/${current.id}/regenerate`, { method: "POST" });
      setActionNote(payload.message || "Nieuwe versie opgeslagen.");
      await onReload?.();
    } catch (exc) {
      setError(exc.message || "Opnieuw genereren lukte niet.");
    } finally {
      setBusy(false);
    }
  }

  if (!cursor) {
    return <p className="hint">Rapport laden…</p>;
  }

  return (
    <div className="fit-page report-home">
      <div className="banner">
        <p>{schedule?.client?.message || "Planning van het klantrapport laden…"}</p>
        <p>{schedule?.trend?.message || "Planning van het trendrapport laden…"}</p>
      </div>
      <div className="row-actions">
        <button className="secondary" type="button" disabled={!current?.id || busy} onClick={regenerate}>
          Opnieuw genereren
        </button>
      </div>
      {actionNote ? <p className="banner">{actionNote}</p> : null}
      <div className="filter-chips" role="tablist" aria-label="Rapportsoort">
        <button type="button" className={mode === "client" ? "chip is-on" : "chip"} onClick={() => setMode("client")}>
          Klantrapport
        </button>
        <button type="button" className={mode === "trend" ? "chip is-on" : "chip"} onClick={() => setMode("trend")}>
          Algemeen trendrapport
        </button>
      </div>
      <div className="month-switch">
        <button type="button" className="secondary" onClick={() => shift(-1)} aria-label="Vorige maand">‹</button>
        <strong>{monthTitle}</strong>
        <button type="button" className="secondary" onClick={() => shift(1)} aria-label="Volgende maand">›</button>
      </div>
      {error ? <p className="banner error">{error}</p> : null}
      <div className="report-view">
        <div className="report-pdf">
          {pdfUrl ? (
            <iframe title="Rapport" src={pdfUrl} />
          ) : (
            <p className="hint">Geen opgeslagen rapport voor {monthTitle}.</p>
          )}
        </div>
        <form className="report-chat card" onSubmit={sendChat}>
          <strong>Chat</strong>
          <div className="report-chat-log">
            {chat.length ? chat.map((item, index) => (
              <p key={index} className={item.role === "user" ? "report-chat-user" : "report-chat-assistant"}>{item.text}</p>
            )) : <p className="hint">Stel een vraag over dit rapport.</p>}
          </div>
          <textarea value={draft} onChange={(event) => setDraft(event.target.value)} rows={3} placeholder="Feedback op dit rapport" disabled={!current?.id || chatBusy} />
          <label className="report-pdf-toggle">
            <input type="checkbox" checked={updatePdf} onChange={(event) => setUpdatePdf(event.target.checked)} />
            Huidige PDF ook aanpassen
          </label>
          <button className="primary" type="submit" disabled={!current?.id || chatBusy || !draft.trim()}>
            {chatBusy ? "Bezig…" : "Versturen"}
          </button>
        </form>
      </div>
    </div>
  );
}

export default function ReportsPage({
  client,
  role = "viewer",
  canEdit = false,
  canTechAdmin = false,
  onOpenStrategy,
  onOpenFigmaPlanning,
  onOpenSocialPosts,
  onOpenSettings,
}) {
  const [data, setData] = useState(null);
  const [selectedId, setSelectedId] = useState(null);
  const [detail, setDetail] = useState(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [showBuilder, setShowBuilder] = useState(false);
  const [builderMode, setBuilderMode] = useState("client");
  const [expandedGroups, setExpandedGroups] = useState({});
  const [maxBudget, setMaxBudget] = useState("0.15");
  const [sourceTitle, setSourceTitle] = useState("");
  const [sourceUrl, setSourceUrl] = useState("");
  const [sourcePublished, setSourcePublished] = useState("");
  const [sourceFragment, setSourceFragment] = useState("");
  const [mockScenario, setMockScenario] = useState("success_with_sources");
  const [preview, setPreview] = useState(null);
  const [trendPlan, setTrendPlan] = useState(null);

  useEffect(() => {
    let cancelled = false;
    api("/api/report-planning/monthly-trend")
      .then((payload) => {
        if (!cancelled) setTrendPlan(payload);
      })
      .catch(() => {
        if (!cancelled) setTrendPlan(null);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const storageKey = `maaike-open-report-${client.id}`;

  async function reloadList() {
    const payload = await api(`/api/clients/${client.id}/reports`);
    setData(payload);
    return payload;
  }

  async function openReport(id, { silent = false } = {}) {
    if (!silent) {
      setNotice("");
      setError("");
    }
    const payload = await api(`/api/clients/${client.id}/reports/${id}`);
    setSelectedId(id);
    setDetail(payload);
    setPreview(null);
    try {
      window.sessionStorage.setItem(storageKey, String(id));
    } catch {
      /* ignore */
    }
    return payload;
  }

  function closeOpenReport() {
    setDetail(null);
    setSelectedId(null);
    setPreview(null);
    try {
      window.sessionStorage.removeItem(storageKey);
    } catch {
      /* ignore */
    }
  }

  useEffect(() => {
    setError("");
    setNotice("");
    setDetail(null);
    setSelectedId(null);
    setPreview(null);
    setShowBuilder(false);
    reloadList()
      .then(async (payload) => {
        let savedId = null;
        try {
          savedId = Number(window.sessionStorage.getItem(storageKey) || 0) || null;
        } catch {
          savedId = null;
        }
        if (savedId && (payload?.reports || []).some((r) => r.id === savedId)) {
          await openReport(savedId, { silent: true }).catch(() => {
            closeOpenReport();
          });
        }
      })
      .catch((exc) => setError(exc.message));
  }, [client.id]);

  const allReports = data?.reports || [];
  const clientReports = useMemo(
    () => allReports.filter((r) => r.report_type === "client" && !isTestReport(r)),
    [allReports]
  );
  const trendReports = useMemo(
    () => allReports.filter((r) => r.report_type === "trend" && !isTestReport(r)),
    [allReports]
  );

  const awaitingReviewCount = useMemo(
    () =>
      clientReports.filter(
        (r) =>
          !r.is_approved &&
          (r.status === "completed" || r.status === "mock_completed" || r.can_review)
      ).length,
    [clientReports]
  );

  const clientGroups = useMemo(() => groupSavedReports(clientReports), [clientReports]);
  const trendGroups = useMemo(() => groupSavedReports(trendReports), [trendReports]);

  if (!data) {
    return error ? <p className="banner error">{error}</p> : <p className="muted">Rapporten laden…</p>;
  }

  function renderReportRow(r, { nested = false } = {}) {
    const badge = resolveReportBadge(r);
    const canPdf = r.report_type === "client";
    const title = displayReportTitle(r, client.name);
    return (
      <div
        className={`report-list-row${nested ? " is-nested" : ""}${selectedId === r.id ? " is-selected" : ""}`}
        key={r.id}
      >
        <div className="report-list-main">
          <span className="report-list-title">{title}</span>
          <div className="report-list-meta">
            <span className="report-list-type">{reportTypeLabel(r.report_type)}</span>
            <span className="report-list-period">{periodLabel(r)}</span>
            <span className={`report-status-badge is-${badge.code}`}>{badge.label}</span>
            {r.is_mock ? (
              <span className="report-status-badge is-mock">Testresultaat, geen echt rapport</span>
            ) : null}
            {r.status === "completed" && r.body_present === false ? (
              <span className="report-status-badge is-generation_failed">Geen rapporttekst opgeslagen</span>
            ) : null}
          </div>
          <div className="hint" style={{ marginTop: "0.25rem" }}>
            Opgeslagen op {formatReportDate(r.executed_at || r.prepared_at || r.updated_at)} · versie{" "}
            {r.version}
          </div>
        </div>
        <div className="report-list-actions">
          <button
            className="primary"
            type="button"
            disabled={busy}
            onClick={() => openReport(r.id).catch((exc) => setError(exc.message))}
          >
            Rapport openen
          </button>
          {canPdf ? (
            <button
              className="secondary"
              type="button"
              disabled={busy}
              onClick={() => downloadReportPdf(client.id, r.id, { setBusy, setError, setNotice })}
            >
              PDF downloaden
            </button>
          ) : null}
        </div>
      </div>
    );
  }

  return (
    <div className="stack reports-page fit-page">
      {error ? <p className="banner error">{error}</p> : null}
      {notice ? <p className="banner">{notice}</p> : null}

      {detail?.report ? (
        <ReportDetail
          clientId={client.id}
          detail={detail}
          busy={busy}
          setBusy={setBusy}
          setDetail={setDetail}
          setError={setError}
          setNotice={setNotice}
          reloadList={reloadList}
          sourceTitle={sourceTitle}
          setSourceTitle={setSourceTitle}
          sourceUrl={sourceUrl}
          setSourceUrl={setSourceUrl}
          sourcePublished={sourcePublished}
          setSourcePublished={setSourcePublished}
          sourceFragment={sourceFragment}
          setSourceFragment={setSourceFragment}
          mockScenario={mockScenario}
          setMockScenario={setMockScenario}
          maxBudget={maxBudget}
          preview={preview}
          setPreview={setPreview}
          onOpenSettings={canTechAdmin ? onOpenSettings : undefined}
          onClose={closeOpenReport}
        />
      ) : null}

      {selectedId && !detail?.report ? <p className="muted">Rapport openen…</p> : null}

      {!detail && !selectedId ? (
        <>
          <ReportHome
            client={client}
            reports={allReports}
            canEdit={canEdit}
            onOpenReport={(id) => openReport(id)}
            onDownload={(id) => downloadReportPdf(client.id, id, { setBusy, setError, setNotice })}
            onOpenSetup={onOpenStrategy}
            onReload={reloadList}
          />
          {false && (
          <div className="reports-archive">
            <div className="search-form-header">
              <div>
                <h3 style={{ margin: 0 }}>Volgende stap</h3>
                <p className="hint" style={{ margin: "0.25rem 0 0" }}>
                  Maak het klantrapport of open een eerder rapport.
                </p>
              </div>
              <div className="row-actions wrap">
                {canEdit ? (
                  <button
                    className="secondary"
                    type="button"
                    onClick={() => setShowBuilder((v) => !v)}
                  >
                    {showBuilder ? "Sluit rapportmaker" : "Maak klantrapport"}
                  </button>
                ) : null}
                {canTechAdmin && onOpenSettings ? (
                  <button
                    className="secondary"
                    type="button"
                    onClick={() => onOpenSettings("planning")}
                  >
                    Beheerinstellingen
                  </button>
                ) : null}
              </div>
            </div>

            {awaitingReviewCount > 0 ? (
              <p className="banner" style={{ margin: 0 }}>
                {awaitingReviewCount === 1
                  ? "Er staat 1 rapport klaar om goed te keuren."
                  : `Er staan ${awaitingReviewCount} rapporten klaar om goed te keuren.`}
              </p>
            ) : null}

          {showBuilder ? (
            <NewAnalysisWizard
              key={`wizard-${client.id}`}
              client={client}
              canAct={canEdit}
              initialMode={builderMode}
              isCollapsible={clientGroups.length > 0 || trendGroups.length > 0}
              onClose={() => setShowBuilder(false)}
              onOpenStrategy={onOpenStrategy}
              onOpenFigmaPlanning={onOpenFigmaPlanning}
              onOpenSocialPosts={onOpenSocialPosts}
              onOpenSettings={canTechAdmin ? onOpenSettings : undefined}
              onCreated={async (reportId, meta) => {
                await reloadList();
                if (reportId) {
                  await openReport(reportId);
                  setNotice(
                    meta?.mode === "trend"
                      ? "Algemeen trendrapport is opgeslagen in het dashboard en direct geopend."
                      : "Klantrapport is opgeslagen in het dashboard en direct geopend."
                  );
                }
              }}
            />
          ) : null}
          {!canEdit ? (
            <p className="hint">
              Rapporten maken is nog niet beschikbaar voor deze weergave.
            </p>
          ) : null}

          {/* Opgeslagen klantrapporten */}
          <section className="card stack">
            <div className="search-form-header">
              <div>
                <h3 style={{ margin: 0 }}>Opgeslagen klantrapporten ({client.name})</h3>
                <p className="hint" style={{ margin: "0.2rem 0 0" }}>
                  Blijven bewaard in het dashboard, ook na verversen of opnieuw inloggen.
                </p>
              </div>
              {canEdit && !showBuilder ? (
                <button
                  className="primary"
                  type="button"
                  onClick={() => {
                    setBuilderMode("client");
                    setShowBuilder(true);
                  }}
                >
                  Klantrapport maken
                </button>
              ) : null}
            </div>

            {!clientGroups.length ? (
              <p className="hint" style={{ margin: 0 }}>
                Nog geen opgeslagen klantrapporten voor {client.name}.
              </p>
            ) : (
              <div className="report-list stack">
                {clientGroups.map((group) => (
                  <div className="report-list-group" key={group.key}>
                    {renderReportRow(group.latest)}
                    {group.older.length ? (
                      <div className="report-list-older">
                        <button
                          className="linkish"
                          type="button"
                          onClick={() =>
                            setExpandedGroups((prev) => ({
                              ...prev,
                              [group.key]: !prev[group.key],
                            }))
                          }
                        >
                          {expandedGroups[group.key]
                            ? "Verberg eerdere versies"
                            : `Eerdere versies (${group.older.length})`}
                        </button>
                        {expandedGroups[group.key]
                          ? group.older.map((r) => renderReportRow(r, { nested: true }))
                          : null}
                      </div>
                    ) : null}
                  </div>
                ))}
              </div>
            )}
          </section>

          {/* Opgeslagen algemene trendrapporten */}
          <section className="card stack">
            <div className="search-form-header">
              <div>
                <h3 style={{ margin: 0 }}>Opgeslagen algemene trendrapporten (alle klanten)</h3>
                <p className="hint" style={{ margin: "0.2rem 0 0" }}>
                  Zelfstandig maandelijks overzicht per socialmediakanaal. Wordt automatisch
                  gekoppeld aan elk klantrapport van dezelfde maand.
                </p>
              </div>
              {canEdit && !showBuilder ? (
                <button
                  className="secondary"
                  type="button"
                  onClick={() => {
                    setBuilderMode("trend");
                    setShowBuilder(true);
                  }}
                >
                  Trendrapport maken
                </button>
              ) : null}
            </div>

            {!trendGroups.length ? (
              <p className="hint" style={{ margin: 0 }}>
                Nog geen algemene trendrapporten opgeslagen.
              </p>
            ) : (
              <div className="report-list stack">
                {trendGroups.map((group) => (
                  <div className="report-list-group" key={group.key}>
                    {renderReportRow(group.latest)}
                    {group.older.length ? (
                      <div className="report-list-older">
                        <button
                          className="linkish"
                          type="button"
                          onClick={() =>
                            setExpandedGroups((prev) => ({
                              ...prev,
                              [group.key]: !prev[group.key],
                            }))
                          }
                        >
                          {expandedGroups[group.key]
                            ? "Verberg eerdere versies"
                            : `Eerdere versies (${group.older.length})`}
                        </button>
                        {expandedGroups[group.key]
                          ? group.older.map((r) => renderReportRow(r, { nested: true }))
                          : null}
                      </div>
                    ) : null}
                  </div>
                ))}
              </div>
            )}
          </section>
          </div>
          )}
        </>
      ) : null}
    </div>
  );
}

function fmtNum(value) {
  if (value == null || value === "") return "—";
  return typeof value === "number" ? value.toLocaleString("en-US") : String(value);
}

function DeltaCell({ delta }) {
  if (!delta) return <span className="hint">—</span>;
  const abs = delta.absolute;
  const label = delta.direction_label || "—";
  let pctText = "no %";
  if (delta.pct_available && delta.pct != null) {
    pctText = `${delta.pct > 0 ? "+" : ""}${delta.pct}%`;
  } else if (delta.pct_note) {
    pctText = delta.pct_note;
  }
  return (
    <span>
      {abs == null ? "—" : `${abs > 0 ? "+" : ""}${fmtNum(abs)}`} · {label}
      <br />
      <span className="hint">{pctText}</span>
    </span>
  );
}

function MetricTotalsTable({ metrics, title }) {
  if (!metrics) return null;
  const totals = metrics.totals || {};
  const averages = metrics.averages || {};
  const available = metrics.available_counts || {};
  const missing = metrics.missing_counts || {};
  const keys = ["reach", "views", "likes", "comments", "shares", "saves", "clicks"];
  return (
    <div className="stack">
      <h4>{title}</h4>
      <p className="hint">
        Posts: {fmtNum(metrics.post_count)} · totals and averages are separate · missing
        values do not count as 0
      </p>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Meetwaarde</th>
              <th>Totaal (bekend)</th>
              <th>Gemiddelde (bekend)</th>
              <th>Bekend</th>
              <th>Ontbreekt</th>
            </tr>
          </thead>
          <tbody>
            {keys.map((key) => {
              const tot = totals[key];
              const sum = tot && typeof tot === "object" ? tot.sum : tot;
              const avg =
                averages[key] != null
                  ? averages[key]
                  : tot && typeof tot === "object"
                    ? tot.average_over_known
                    : null;
              const known =
                available[key] != null
                  ? available[key]
                  : tot && typeof tot === "object"
                    ? tot.known_count
                    : null;
              const miss =
                missing[key] != null
                  ? missing[key]
                  : tot && typeof tot === "object"
                    ? tot.missing_count
                    : null;
              return (
                <tr key={key}>
                  <td>{key}</td>
                  <td>{fmtNum(sum)}</td>
                  <td>{fmtNum(avg)}</td>
                  <td>{fmtNum(known)}</td>
                  <td>{fmtNum(miss)}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function GroupTable({ title, groups, compareRows, unclassified }) {
  return (
    <div className="stack">
      <h4>{title}</h4>
      {unclassified?.count ? (
        <p className="banner error">
          Nog niet ingedeeld: {unclassified.count} post(s)
          {unclassified.posts?.length ? (
            <span className="hint">
              {" "}
              — e.g. #
              {unclassified.posts
                .slice(0, 5)
                .map((p) => p.post_id)
                .join(", #")}
            </span>
          ) : null}
        </p>
      ) : (
        <p className="hint">Alle berichten in deze groep zijn ingedeeld.</p>
      )}
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Naam</th>
              <th>Berichten</th>
              <th>Totaal bereik</th>
              <th>Gem. bereik</th>
              <th>Bereik bekend / ontbreekt</th>
              <th>vs vorige (som bereik)</th>
            </tr>
          </thead>
          <tbody>
            {(groups || []).map((g) => {
              const cmp = (compareRows || []).find((r) => r.name === g.name);
              return (
                <tr key={g.name} className={g.is_unclassified ? "is-warning" : undefined}>
                  <td>
                    {g.name}
                    {g.is_unclassified ? " · niet ingedeeld" : ""}
                  </td>
                  <td>{g.post_count}</td>
                  <td>{fmtNum(g.reach_sum ?? g.totals?.reach)}</td>
                  <td>{fmtNum(g.reach_avg ?? g.averages?.reach)}</td>
                  <td>
                    {fmtNum(g.known_reach_posts ?? g.available_counts?.reach)} /{" "}
                    {fmtNum(g.missing_counts?.reach)}
                  </td>
                  <td>
                    <DeltaCell delta={cmp?.delta} />
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function AnalysisCoverageCard({ coverage }) {
  if (!coverage) return null;
  const analysis = coverage.analysis_period || {};
  const comparison = coverage.comparison_period || {};
  const sync = coverage.meta_sync || {};
  const stories = coverage.stories || {};
  const platforms = Object.entries(coverage.posts_by_platform || {});
  const prevPlatforms = Object.entries(coverage.comparison_by_platform || {});

  return (
    <section className="card stack" aria-label="Data coverage before execute">
      <h4>Voor uitvoeren — databeschikbaarheid</h4>
      <p className="hint">{coverage.execute_note}</p>
      <ul className="plain-list">
        <li>
          Analyseperiode:{" "}
          <strong>{analysis.label || `${analysis.start || "—"} → ${analysis.end || "—"}`}</strong>
        </li>
        <li>
          Vergelijkingsperiode:{" "}
          <strong>
            {comparison.label || `${comparison.start || "—"} → ${comparison.end || "—"}`}
          </strong>
        </li>
        <li>
          Berichten in analyse: <strong>{coverage.posts_in_analysis ?? 0}</strong>
          {platforms.length
            ? ` (${platforms.map(([name, count]) => `${name} ${count}`).join(" · ")})`
            : ""}
        </li>
        <li>
          Berichten in vergelijking: <strong>{coverage.posts_in_comparison ?? 0}</strong>
          {prevPlatforms.length
            ? ` (${prevPlatforms.map(([name, count]) => `${name} ${count}`).join(" · ")})`
            : ""}
        </li>
        <li>
          Stories:{" "}
          {stories.present
            ? `${stories.count} available`
            : stories.missing_reason || "missing for this period"}
        </li>
      </ul>
      {(coverage.missing_layers || []).length ? (
        <>
          <h5 style={{ margin: 0 }}>Ontbrekend / onvolledig voor deze run</h5>
          <ul className="plain-list">
            {coverage.missing_layers.map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ul>
        </>
      ) : null}
      <p className={sync.coverage_uncertain ? "banner warn-soft" : "banner"}>
        <strong>Dekking Meta-ophaling:</strong>{" "}
        {sync.coverage_proven_complete
          ? "Als compleet gemarkeerd."
          : "Nog niet bewezen compleet voor dit analysevenster."}{" "}
        {sync.coverage_note}
      </p>
      {sync.last_at ? (
        <p className="hint">
          Laatste Meta-ophaling: {sync.last_status || "—"} · {sync.last_at}
          {sync.last_fetch_instagram != null || sync.last_fetch_facebook != null
            ? ` · IG ${sync.last_fetch_instagram ?? "—"} / FB ${sync.last_fetch_facebook ?? "—"}`
            : ""}
        </p>
      ) : (
        <p className="hint">Er is nog geen Meta-ophaling geregistreerd.</p>
      )}
      <p className="hint">{coverage.linkedin_note}</p>
      <p className="hint">
        <strong>Als de dekking onzeker is:</strong> {sync.action}
      </p>
      <p className="hint">
        Where Maaike can check: {(coverage.where_maaike_can_verify || []).join(" · ")}
      </p>
    </section>
  );
}

function ClientReportInspectView({ data }) {
  const period = data.period || {};
  const comparison = data.comparison || {};
  const metrics = data.metrics || {};
  const prompt = data.prompt_input || {};
  const strategy = prompt.strategy || {};
  const legend = prompt.format_legend || {};

  return (
    <div className="stack" style={{ marginTop: "0.75rem" }}>
      <p className="banner">{data.ai_analysis_banner}</p>

      <AnalysisCoverageCard coverage={data.data_coverage} />

      <h4>Perioden</h4>
      <ul className="plain-list">
        <li>
          Primair: <strong>{period.label || `${period.start} to ${period.end}`}</strong> (
          {period.length_days} days
          {period.mode === "calendar_month"
            ? ` · report month ${period.year}-${String(period.month).padStart(2, "0")}`
            : " · eigen periode"}
          )
        </li>
        <li>
          Vergelijking: <strong>{period.compare_label || `${period.previous_start} to ${period.previous_end}`}</strong>{" "}
          ({period.compare_length_days} days ·{" "}
          {period.compare_mode === "previous_equal_length"
            ? `default: previous ${period.compare_length_days || period.length_days || "?"} days (not the previous calendar month)`
            : "manual"}
          {period.lengths_equal ? "" : " · note: lengths differ"})
        </li>
      </ul>

      <MetricTotalsTable metrics={metrics} title="Berichten — totalen & gemiddelden (huidige periode)" />
      {metrics.by_platform && Object.keys(metrics.by_platform).length ? (
        <p className="banner">
          Platforms in this report:{" "}
          {Object.entries(metrics.by_platform)
            .map(([name, count]) => `${name} ${count}`)
            .join(" · ")}
          . My Social Feeds only includes Instagram/Facebook; LinkedIn is counted here if it is in
          the period.
        </p>
      ) : null}

      <h4>Verschil t.o.v. vergelijkingsperiode ({comparison.metric || "reach"})</h4>
      <p className="hint">{comparison.note}</p>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Meetwaarde</th>
              <th>Nu</th>
              <th>Vorige</th>
              <th>Verschil</th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <td>Aantal berichten</td>
              <td>{fmtNum(comparison.current_post_count)}</td>
              <td>{fmtNum(comparison.previous_post_count)}</td>
              <td>
                <DeltaCell delta={comparison.deltas?.post_count} />
              </td>
            </tr>
            <tr>
              <td>Sum {comparison.metric || "reach"}</td>
              <td>{fmtNum(comparison.current?.sum)}</td>
              <td>{fmtNum(comparison.previous?.sum)}</td>
              <td>
                <DeltaCell delta={comparison.deltas?.sum} />
              </td>
            </tr>
            <tr>
              <td>Average {comparison.metric || "reach"} (known)</td>
              <td>{fmtNum(comparison.current?.average_over_known)}</td>
              <td>{fmtNum(comparison.previous?.average_over_known)}</td>
              <td>
                <DeltaCell delta={comparison.deltas?.average_over_known} />
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <GroupTable
        title="Formats"
        groups={metrics.by_format}
        compareRows={comparison.by_format}
        unclassified={metrics.unclassified?.format}
      />
      <GroupTable
        title="Contentpijlers"
        groups={metrics.by_pillar}
        compareRows={comparison.by_pillar}
        unclassified={metrics.unclassified?.pillar}
      />
      <GroupTable
        title="Hooks"
        groups={metrics.by_hook}
        compareRows={comparison.by_hook}
        unclassified={metrics.unclassified?.hook}
      />

      {(metrics.caveats || []).length ? (
        <ul className="plain-list">
          {metrics.caveats.map((c) => (
            <li key={c} className="hint">
              {c}
            </li>
          ))}
        </ul>
      ) : null}

      {(data.missing || []).length ? (
        <>
          <h4>Ontbreekt / aandacht</h4>
          <ul className="plain-list">
            {data.missing.map((m) => (
              <li key={m}>{m}</li>
            ))}
          </ul>
        </>
      ) : null}

      <h4>Review view — input for Maaike&apos;s prompt</h4>
      <p className="hint">{prompt.note}</p>
      <div className="table-wrap">
        <table>
          <tbody>
            <tr>
              <th>Strategie aanwezig</th>
              <td>
                {(strategy.start_answers && Object.keys(strategy.start_answers).length) ||
                (strategy.strategy_fields && Object.keys(strategy.strategy_fields).length)
                  ? `yes · ${Object.keys(strategy.start_answers || {}).length} start answers · ${
                      (strategy.targets || []).length
                    } targets`
                  : "grotendeels leeg"}
              </td>
            </tr>
            <tr>
              <th>Formatlegenda</th>
              <td>
                {(legend.formats || []).length} formats · {(legend.pillars || []).length} pillars ·{" "}
                {(legend.hooks || []).length} hooks
              </td>
            </tr>
            <tr>
              <th>Berichtgegevens</th>
              <td>{fmtNum(prompt.post_data?.count)} posts in period (details in aggregation above)</td>
            </tr>
            <tr>
              <th>Perioden</th>
              <td>
                {period.label} vs {period.compare_label}
              </td>
            </tr>
            <tr>
              <th>Trendrapport</th>
              <td>
                {data.linked_trend
                  ? `#${data.linked_trend.id} v${data.linked_trend.version} · ${
                      STATUS_LABEL[data.linked_trend.status] || data.linked_trend.status
                    }${
                      data.linked_trend.is_mock
                        ? " · MOCK-voorbeeld"
                        : data.linked_trend.status === "prepared" && !data.linked_trend.body_present
                          ? " · nog geen bronnen/run (lege voorbereiding)"
                          : ""
                    }`
                  : "niet gekoppeld"}
              </td>
            </tr>
            <tr>
              <th>AI-analyse</th>
              <td>
                {(() => {
                  const attached =
                    prompt.attached_ai_analysis_ids ||
                    prompt.post_data?.attached_ai_analyses?.analysis_ids ||
                    data.available?.completed_analysis_ids ||
                    [];
                  if (prompt.ai_analysis_executed || attached.length) {
                    return `attached · ids ${attached.length ? attached.join(", ") : "yes"}`;
                  }
                  if (prompt.ai_analysis_status && prompt.ai_analysis_status !== "not_executed") {
                    return prompt.ai_analysis_status;
                  }
                  return "geen voltooide berichtanalyses gekoppeld";
                })()}
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      {(legend.formats || []).length ? (
        <details>
          <summary className="hint">Formatlegenda tonen</summary>
          <ul className="plain-list">
            {legend.formats.map((f) => (
              <li key={f.id}>
                {f.name}
                {f.explanation ? ` — ${f.explanation}` : ""}
              </li>
            ))}
          </ul>
        </details>
      ) : null}
      {strategy.start_answers && Object.keys(strategy.start_answers).length ? (
        <details>
          <summary className="hint">Startantwoorden strategie tonen</summary>
          <pre className="hint" style={{ whiteSpace: "pre-wrap" }}>
            {JSON.stringify(strategy.start_answers, null, 2)}
          </pre>
        </details>
      ) : null}
    </div>
  );
}

function monthLabelEn(year, month) {
  if (year && month && month >= 1 && month <= 12) return `${MONTHS_NL[month]} ${year}`;
  return null;
}

function statusLineEn(review, presentation, badge) {
  if (review?.is_approved || presentation?.status?.approved) {
    return "Goedgekeurd";
  }
  if (presentation?.status?.code === "prepared" || badge?.code === "prepared") {
    return "Voorbereid — nog geen concept";
  }
  if (badge?.code === "failed" || badge?.code === "generation_failed") {
    return "Mislukt — niet goedkeurbaar";
  }
  if (presentation?.status?.partial || badge?.code === "partial_concept") {
    return "Concept — klaar voor controle";
  }
  return "Concept — klaar voor controle";
}

function ReportSectionEditor({
  section,
  reviewItem,
  canEdit,
  busy,
  editorName,
  onSaved,
  onError,
  onBusy,
  onDirtyChange,
  clientId,
  reportId,
  allItems,
}) {
  const initialFeedback = reviewItem?.feedback || section.feedback || "";
  const initialText =
    (reviewItem?.edited_text && String(reviewItem.edited_text).trim()) ||
    section.text ||
    section.ai_text ||
    "";
  const [open, setOpen] = useState(false);
  const [feedback, setFeedback] = useState(initialFeedback);
  const [editText, setEditText] = useState(initialText);
  const dirty = open && (feedback !== initialFeedback || editText !== initialText);

  useEffect(() => {
    onDirtyChange?.(section.review_key, dirty);
    return () => onDirtyChange?.(section.review_key, false);
  }, [dirty, section.review_key]);

  useEffect(() => {
    if (!open) {
      setFeedback(reviewItem?.feedback || section.feedback || "");
      setEditText(
        (reviewItem?.edited_text && String(reviewItem.edited_text).trim()) ||
          section.text ||
          section.ai_text ||
          ""
      );
    }
  }, [
    open,
    section.review_key,
    reviewItem?.feedback,
    reviewItem?.edited_text,
    section.text,
    section.ai_text,
    section.feedback,
  ]);

  function closeEditor() {
    if (dirty) {
      const ok = window.confirm("Niet-opgeslagen wijzigingen voor dit onderdeel verwerpen?");
      if (!ok) return;
    }
    setOpen(false);
  }

  function save() {
    const key = section.review_key;
    const nextItems = (allItems || []).map((item) => {
      if (item.key !== key) return item;
      return {
        ...item,
        feedback,
        edited_text: editText,
        edited_by: editorName || item.edited_by || "",
        human_text: item.human_text || "",
        decision: item.decision || "",
      };
    });
    const hasKey = nextItems.some((item) => item.key === key);
    const payloadItems = hasKey
      ? nextItems
      : [
          ...nextItems,
          {
            key,
            label: section.label_nl || section.label_en || key,
            ai_text: section.ai_text || "",
            feedback,
            edited_text: editText,
            edited_by: editorName || "",
            decision: key === "addition.staff" ? "add" : "",
            human_text: "",
          },
        ];

    onBusy(true);
    onError("");
    api(`/api/clients/${clientId}/reports/${reportId}/review`, {
      method: "POST",
      body: {
        reviewer_name: editorName || "",
        edited_by: editorName || "",
        item_feedback: payloadItems,
        compose_final_from_items: true,
      },
    })
      .then((payload) => {
        onSaved(payload, `Opgeslagen — “${section.label_nl || section.label_en}”.`);
        setOpen(false);
      })
      .catch((exc) => onError(exc.message))
      .finally(() => onBusy(false));
  }

  const listItems = section.is_edited ? [] : section.items_display || section.items || [];
  const displayText = listItems.length
    ? null
    : section.text_display || section.text || "";

  return (
    <article className="report-doc-section" data-review-key={section.review_key}>
      <header className="report-doc-section-head">
        <h4>{section.label_nl || section.label_en}</h4>
        {canEdit ? (
          <button
            type="button"
            className="report-edit-btn"
            disabled={busy}
            onClick={() => (open ? closeEditor() : setOpen(true))}
            aria-label="Bewerken"
            aria-expanded={open}
            title="Bewerken"
          >
            <PencilIcon />
            <span className="report-edit-btn-label">Bewerken</span>
          </button>
        ) : null}
      </header>

      {listItems.length ? (
        <ul className="plain-list report-doc-body">
          {listItems.map((entry) => (
            <li key={entry}>{entry}</li>
          ))}
        </ul>
      ) : (
        <p className="report-doc-body" style={{ whiteSpace: "pre-wrap" }}>
          {displayText || "—"}
        </p>
      )}

      {section.is_edited && section.edited_by ? (
        <p className="report-edited-by">Bewerkt door {section.edited_by}</p>
      ) : null}

      {open ? (
        <div className="report-inline-editor stack">
          {dirty ? <p className="hint report-unsaved">Niet-opgeslagen wijzigingen</p> : null}
          <label>
            Interne opmerking (optioneel)
            <textarea
              rows={3}
              value={feedback}
              onChange={(e) => setFeedback(e.target.value)}
              placeholder="Interne notitie voor collega's (komt niet in de klant-PDF)"
            />
          </label>
          <label>
            Rapporttekst
            <textarea
              rows={8}
              value={editText}
              onChange={(e) => setEditText(e.target.value)}
              placeholder="Pas hier de rapporttekst aan"
            />
          </label>
          <div className="row-actions wrap">
            <button className="primary" type="button" disabled={busy} onClick={save}>
              Opslaan
            </button>
            <button className="secondary" type="button" disabled={busy} onClick={closeEditor}>
              Annuleren
            </button>
          </div>
        </div>
      ) : null}
    </article>
  );
}

function ReportPanelFigures({ presentation, onClose }) {
  const rows = presentation?.key_metrics || [];
  return (
    <aside className="report-side-panel stack" aria-label="Alle cijfers">
      <div className="report-side-panel-head">
        <h3>Alle cijfers</h3>
        <button type="button" className="secondary" onClick={onClose}>
          Terug naar rapport
        </button>
      </div>
      {rows.length ? (
        <table className="report-metrics-table">
          <tbody>
            {rows.map((row) => (
              <tr key={row.label}>
                <th scope="row">{row.label}</th>
                <td>{row.value}</td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <p className="hint">Geen aanvullende cijfers beschikbaar.</p>
      )}
    </aside>
  );
}

function ReportPanelNotes({
  presentation,
  review,
  canReview,
  busy,
  editorName,
  clientId,
  reportId,
  setBusy,
  setError,
  setDetail,
  setNotice,
  reloadList,
  onClose,
}) {
  const attention = presentation?.review_attention_points || [];
  const missing = [
    ...(presentation?.missing_data || []),
    ...(presentation?.missing_sources || []),
  ];
  const acks = review.warning_acknowledgements || [];
  const ackMap = Object.fromEntries(
    (acks || []).filter((a) => a && a.key).map((a) => [a.key, a])
  );

  function sectionLabelFor(point) {
    const loc = String(point.location_nl || point.location || "");
    return loc || "Report";
  }

  function saveAcks(nextAcks, message) {
    setBusy(true);
    setError("");
    api(`/api/clients/${clientId}/reports/${reportId}/review`, {
      method: "POST",
      body: {
        reviewer_name: editorName || review.reviewer_name || "",
        item_feedback: review.item_feedback || [],
        warning_acknowledgements: nextAcks,
        compose_final_from_items: true,
      },
    })
      .then(async (payload) => {
        setDetail(payload);
        await reloadList();
        setNotice(message);
      })
      .catch((exc) => setError(exc.message))
      .finally(() => setBusy(false));
  }

  function handlePoint(point, status) {
    const key = `${point.kind}|${point.location || ""}|${String(point.note || "").slice(0, 120)}`;
    let note = "";
    if (status === "accepted") {
      note = window.prompt("Korte toelichting: waarom keur je dit aandachtspunt goed?") || "";
      note = note.trim();
      if (!note) {
        setError("Vul een korte toelichting in bij het accepteren van een aandachtspunt.");
        return;
      }
    }
    const entry = {
      key,
      status,
      note,
      kind: point.kind,
      location: point.location || "",
      at: new Date().toISOString(),
      by: editorName || review.reviewer_name || "",
    };
    const next = [...(acks || []).filter((a) => a.key !== key), entry];
    saveAcks(
      next,
      status === "accepted" ? "Aandachtspunt geaccepteerd met toelichting." : "Aandachtspunt gemarkeerd als verwerkt."
    );
  }

  const editedItems = (review.item_feedback || []).filter(
    (item) =>
      String(item.edited_text || "").trim() &&
      String(item.edited_text || "").trim() !== String(item.ai_text || "").trim()
  );

  return (
    <aside className="report-side-panel stack" aria-label="Notities en aandachtspunten">
      <div className="report-side-panel-head">
        <h3>Notities &amp; aandachtspunten</h3>
        <button type="button" className="secondary" onClick={onClose}>
          Terug naar rapport
        </button>
      </div>
      <p className="hint">
        Ontbrekende optionele gegevens en inhoudelijke controlepunten staan hier verzameld, zodat de
        rapporttekst zelf rustig leesbaar blijft.
      </p>

      {missing.length ? (
        <section className="stack">
          <h4>Ontbrekende of aanvullende gegevens</h4>
          <ul className="plain-list">
            {missing.map((m) => (
              <li key={m}>{m}</li>
            ))}
          </ul>
        </section>
      ) : null}

      <section className="stack">
        <h4>Controlepunten op de inhoud</h4>
        {attention.length ? (
          attention.map((point) => {
            const key = `${point.kind}|${point.location || ""}|${String(point.note || "").slice(0, 120)}`;
            const ack = ackMap[key];
            return (
              <div className="report-note-item" key={key}>
                <p className="report-note-section">{sectionLabelFor(point)}</p>
                <p>
                  <strong>{point.kind_nl || point.label_nl || point.kind}</strong>
                  {point.note ? ` — ${point.note}` : ""}
                </p>
                {ack ? (
                  <p className="hint">
                    {ack.status === "accepted" ? "Geaccepteerd" : "Verwerkt"}
                    {ack.by ? ` door ${ack.by}` : ""}
                    {ack.note ? `: ${ack.note}` : ""}
                  </p>
                ) : canReview && !review.is_approved ? (
                  <div className="row-actions wrap">
                    <button
                      type="button"
                      className="secondary"
                      disabled={busy}
                      onClick={() => handlePoint(point, "addressed")}
                    >
                      Markeer als verwerkt
                    </button>
                    <button
                      type="button"
                      className="secondary"
                      disabled={busy}
                      onClick={() => handlePoint(point, "accepted")}
                    >
                      Accepteer met toelichting
                    </button>
                  </div>
                ) : (
                  <p className="hint">Openstaand</p>
                )}
              </div>
            );
          })
        ) : (
          <p className="hint">Geen openstaande controlepunten op dit concept.</p>
        )}
      </section>

      <section className="stack">
        <h4>Originele tekst &amp; wijzigingen</h4>
        {(review.item_feedback || [])
          .filter((item) => item.key !== "action_plan.human_approval")
          .map((item) => {
            const changed =
              String(item.edited_text || "").trim() &&
              String(item.edited_text || "").trim() !== String(item.ai_text || "").trim();
            if (!item.ai_text && !changed && !String(item.feedback || "").trim()) return null;
            return (
              <div className="report-note-item" key={item.key}>
                <p className="report-note-section">{item.label}</p>
                {String(item.feedback || "").trim() ? (
                  <p className="hint">Notitie: {item.feedback}</p>
                ) : null}
                {changed ? (
                  <>
                    <p className="hint">Huidige tekst</p>
                    <p className="report-doc-body">{item.edited_text}</p>
                    <p className="hint">Origineel concept</p>
                    <p className="report-doc-body">{item.ai_text || "—"}</p>
                  </>
                ) : item.ai_text ? (
                  <>
                    <p className="hint">Origineel concept (ongewijzigd)</p>
                    <p className="report-doc-body">{item.ai_text}</p>
                  </>
                ) : null}
              </div>
            );
          })}
        {!editedItems.length ? (
          <p className="hint">Nog geen tekstwijzigingen opgeslagen.</p>
        ) : null}
      </section>

      {(review.previous_approved || []).length ? (
        <section className="stack">
          <h4>Eerdere goedkeuringen</h4>
          <ul className="plain-list">
            {(review.previous_approved || []).map((prev, idx) => (
              <li key={`${prev.approved_at}-${idx}`}>
                {prev.reviewer_name || "—"} · {prev.approved_at || "—"}
                {prev.superseded_at ? ` · vervangen op ${prev.superseded_at}` : ""}
              </li>
            ))}
          </ul>
        </section>
      ) : null}
    </aside>
  );
}

function ReportPanelAdmin({
  report,
  review,
  presentation,
  snap,
  estimate,
  busy,
  setBusy,
  setError,
  setDetail,
  setNotice,
  reloadList,
  mockScenario,
  setMockScenario,
  maxBudget,
  preview,
  setPreview,
  sourceTitle,
  setSourceTitle,
  sourceUrl,
  setSourceUrl,
  sourcePublished,
  setSourcePublished,
  sourceFragment,
  setSourceFragment,
  clientId,
  onClose,
}) {
  const done =
    ["completed", "mock_completed", "running", "failed"].includes(report.status) && report.executed_at;
  const isClient = report.report_type === "client";

  return (
    <aside className="report-side-panel stack" aria-label="Technische details">
      <div className="report-side-panel-head">
        <h3>Technische details</h3>
        <button type="button" className="secondary" onClick={onClose}>
          Terug naar rapport
        </button>
      </div>
      <p className="hint">Technische controles en dumps. Dit opent geen AI-aanroep.</p>
      {review.execution_key ? (
        <p className="hint">
          Uitvoersleutel: <code>{review.execution_key}</code>
        </p>
      ) : null}

      <div className="row-actions wrap">
        <button
          className="secondary"
          type="button"
          disabled={busy}
          onClick={() => {
            setBusy(true);
            setError("");
            const q =
              maxBudget === "" ? "" : `?max_budget_usd=${encodeURIComponent(maxBudget)}`;
            api(`/api/clients/${clientId}/reports/${report.id}/execution-preview${q}`)
              .then((payload) => {
                setPreview(payload);
                setNotice("Uitvoervoorvertoning geladen (geen betaalde aanroep).");
              })
              .catch((exc) => setError(exc.message))
              .finally(() => setBusy(false));
          }}
        >
          Uitvoervoorvertoning tonen
        </button>
      </div>

      {preview ? (
        <div className="stack">
          <h4>Uitvoervoorvertoning (geen betaalde aanroep)</h4>
          <AnalysisCoverageCard coverage={preview.data_coverage} />
          <ul className="plain-list">
            <li>Betaalde aanroep: {String(preview.paid_call)}</li>
            <li>
              Budget gate: {preview.within_budget ? "within" : "over"} (max{" "}
              {preview.max_budget_usd != null ? `USD ${preview.max_budget_usd}` : "—"})
            </li>
            <li>
              Prompttekens: {preview.prompt_package?.system_chars ?? preview.data_to_provider?.system_instruction_chars ?? "—"}
            </li>
            <li>
              Bronnen gelezen:{" "}
              {(preview.sources_read || []).filter((s) => s.counted_as_read_source).length}/
              {(preview.sources_read || []).length}
            </li>
            <li>Zoeken aan: {String(preview.enable_google_search)}</li>
          </ul>
          {preview.prompt_package?.missing_source_layers?.length ? (
            <p className="hint">
              Ontbrekende bronlagen: {preview.prompt_package.missing_source_layers.join(", ")}
            </p>
          ) : null}
          <details>
            <summary>Volledige voorvertoning-JSON</summary>
            <pre className="hint" style={{ whiteSpace: "pre-wrap" }}>
              {JSON.stringify(preview, null, 2)}
            </pre>
          </details>
        </div>
      ) : null}

      <h4>Kostenschatting</h4>
      <ul className="plain-list">
        <li>
          Provider/model: {estimate.provider || "—"} / {estimate.exact_model || report.model || "—"}
        </li>
        <li>Tokenschatting: {money(estimate.estimated_cost_usd)}</li>
        <li>
          Gecombineerd hoog:{" "}
          {estimate.combined_high_usd != null ? `USD ${estimate.combined_high_usd}` : "onbekend"}
        </li>
      </ul>

      {report.report_type === "trend" && report.status === "prepared" && snap.research_mode !== "internet" ? (
        <div className="stack">
          <h4>Bron toevoegen</h4>
          <label>
            Title
            <input value={sourceTitle} onChange={(e) => setSourceTitle(e.target.value)} />
          </label>
          <label>
            URL
            <input value={sourceUrl} onChange={(e) => setSourceUrl(e.target.value)} />
          </label>
          <label>
            Publicatiedatum
            <input
              value={sourcePublished}
              onChange={(e) => setSourcePublished(e.target.value)}
              placeholder="YYYY-MM-DD"
            />
          </label>
          <label>
            Fragment
            <textarea rows={3} value={sourceFragment} onChange={(e) => setSourceFragment(e.target.value)} />
          </label>
          <button
            className="secondary"
            type="button"
            disabled={busy}
            onClick={() => {
              setBusy(true);
              setError("");
              api(`/api/clients/${clientId}/reports/${report.id}/sources`, {
                method: "POST",
                body: {
                  fetch_content: true,
                  sources: [
                    {
                      title: sourceTitle,
                      url: sourceUrl,
                      published_at: sourcePublished,
                      excerpt: sourceFragment,
                    },
                  ],
                },
              })
                .then(async (payload) => {
                  setDetail(payload);
                  await reloadList();
                  setSourceTitle("");
                  setSourceUrl("");
                  setSourcePublished("");
                  setSourceFragment("");
                  const summary = payload?.report?.input_snapshot?.source_read_summary;
                  setNotice(
                    summary
                      ? `Bron opgeslagen via HTTP-ophaling (geen AI). Gelezen ${summary.read}/${summary.total}.`
                      : "Bron opgeslagen via HTTP-ophaling (geen AI)."
                  );
                })
                .catch((exc) => setError(exc.message))
                .finally(() => setBusy(false));
            }}
          >
            Opslaan + bron ophalen (geen AI)
          </button>
        </div>
      ) : null}

      {isClient ? (
        <ClientReportInspectView
          data={{
            ai_analysis_banner:
              presentation?.ai_analysis_banner?.label_en ||
              snap.ai_analysis_banner ||
              "Er zijn nog geen voltooide bericht-AI-analyses gekoppeld voor deze periode.",
            period: snap.period,
            metrics: snap.metrics,
            comparison: snap.comparison,
            missing: snap.missing,
            available: snap.available,
            linked_trend: snap.linked_trend,
            prompt_input: snap.prompt_input || {
              strategy: {
                start_answers: Object.fromEntries(
                  (snap.strategy_summary?.start_answer_keys || []).map((k) => [k, "(saved)"])
                ),
                targets: snap.strategy_summary?.targets || [],
              },
              format_legend: { formats: [], pillars: [], hooks: [] },
              post_data: { count: snap.metrics?.post_count },
              note: "Prompt input from saved snapshot.",
            },
          }}
        />
      ) : null}

      <h4>Raw result JSON</h4>
      <pre className="hint" style={{ whiteSpace: "pre-wrap" }}>
        {JSON.stringify(report.body || {}, null, 2)}
      </pre>
    </aside>
  );
}

function ReportDetail({
  clientId,
  detail,
  busy,
  setBusy,
  setDetail,
  setError,
  setNotice,
  reloadList,
  sourceTitle,
  setSourceTitle,
  sourceUrl,
  setSourceUrl,
  sourcePublished,
  setSourcePublished,
  sourceFragment,
  setSourceFragment,
  mockScenario,
  setMockScenario,
  maxBudget,
  preview,
  setPreview,
  onOpenSettings,
  onClose,
}) {
  const report = detail.report;
  const review = detail.review || {};
  const presentation = detail.presentation || null;
  const snap = report.input_snapshot || {};
  const estimate = report.estimate || {};
  const isClient = report.report_type === "client";
  const badge = resolveReportBadge(
    {
      ...report,
      is_approved: review.is_approved || report.is_approved,
      review_status: review.review_status || report.review_status,
      review_status_label: review.review_status_label || report.review_status_label,
      can_review: review.can_review,
      is_partial: presentation?.status?.partial || report.is_partial,
    },
    presentation
  );

  const [editorName, setEditorName] = useState(review.reviewer_name || "");
  const [panel, setPanel] = useState(null);
  const [dirtyKeys, setDirtyKeys] = useState({});
  const [editTitle, setEditTitle] = useState(
    displayReportTitle(report, presentation?.client_name || "Klant")
  );

  useEffect(() => {
    setEditorName(review.reviewer_name || "");
    setPanel(null);
    setDirtyKeys({});
    setEditTitle(displayReportTitle(report, presentation?.client_name || "Klant"));
  }, [report.id, report.title, review.reviewer_name, review.record?.updated_at, presentation?.client_name]);

  const attention = presentation?.review_attention_points || [];
  const reviewPointCount = attention.length;
  const canReview = Boolean(review.can_review);
  const sections = presentation?.document_sections || [];
  const analysisSections = sections.filter((s) => s.group === "analysis");
  const chapterSections = sections.filter(
    (s) => s.group === "chapters" || s.group === "trend_chapters"
  );
  const actionSections = sections.filter((s) => s.group === "action_plan");
  const additionSections = sections.filter((s) => s.group === "addition");
  const itemsByKey = Object.fromEntries(
    (review.item_feedback || []).map((item) => [item.key, item])
  );
  const staffItem = itemsByKey["addition.staff"];
  const showStaffSlot =
    canReview && !additionSections.length && staffItem && !String(staffItem.edited_text || "").trim();

  const headline = presentation?.headline_metrics || [];
  const statusShort = statusLineEn(review, presentation, badge);
  const month =
    monthLabelEn(presentation?.period_year || report.period_year, presentation?.period_month || report.period_month) ||
    presentation?.period_label ||
    `${report.period_year}-${String(report.period_month).padStart(2, "0")}`;

  const ackMap = Object.fromEntries(
    (review.warning_acknowledgements || [])
      .filter((a) => a && a.key && ["addressed", "accepted"].includes(a.status))
      .map((a) => [a.key, a])
  );
  const openWarningCount = attention.filter((point) => {
    const key = `${point.kind}|${point.location || ""}|${String(point.note || "").slice(0, 120)}`;
    return !ackMap[key];
  }).length;

  const anyDirty = Object.values(dirtyKeys).some(Boolean);

  function onDirtyChange(key, dirty) {
    setDirtyKeys((prev) => {
      if (!!prev[key] === !!dirty) return prev;
      return { ...prev, [key]: dirty };
    });
  }

  function onSectionSaved(payload, message) {
    setDetail(payload);
    reloadList();
    setNotice(message);
  }

  function tryClose() {
    if (anyDirty) {
      const ok = window.confirm("Je hebt nog niet-opgeslagen wijzigingen. Toch sluiten?");
      if (!ok) return;
    }
    onClose();
  }

  function approveReport() {
    if (!canReview || review.is_approved) return;
    if (anyDirty) {
      setError("Sla openstaande wijzigingen eerst op of annuleer ze voordat je goedkeurt.");
      return;
    }
    if (openWarningCount > 0) {
      setPanel("notes");
      setError(
        `Er ${openWarningCount === 1 ? "staat nog 1 controlepunt" : `staan nog ${openWarningCount} controlepunten`} open. Verwerk of accepteer ze eerst onder Notities & aandachtspunten.`
      );
      return;
    }
    const name = "HAMSTER";
    const ok = window.confirm(
      `Rapport #${report.id} goedkeuren?\n\nHiermee zet je de status op Goedgekeurd.`
    );
    if (!ok) return;
    setBusy(true);
    setError("");
    api(`/api/clients/${clientId}/reports/${report.id}/review`, {
      method: "POST",
      body: {
        reviewer_name: name,
        item_feedback: review.item_feedback || [],
        warning_acknowledgements: review.warning_acknowledgements || [],
        compose_final_from_items: true,
        approve: true,
      },
    })
      .then(async (payload) => {
        setDetail(payload);
        await reloadList();
        setNotice(`Rapport #${report.id} is goedgekeurd.`);
      })
      .catch((exc) => setError(exc.message))
      .finally(() => setBusy(false));
  }

  const sectionProps = {
    canEdit: canReview,
    busy,
    editorName,
    clientId,
    reportId: report.id,
    allItems: review.item_feedback || [],
    onBusy: setBusy,
    onError: setError,
    onSaved: onSectionSaved,
    onDirtyChange,
  };

  const channelCards = presentation?.channel_cards || [];
  const periodNl =
    presentation?.period_label_nl ||
    snap?.period?.label_nl ||
    presentation?.period_label ||
    "";
  const compareNl =
    presentation?.compare_label_nl ||
    snap?.period?.compare_label_nl ||
    presentation?.compare_label ||
    "";
  const formatPatternNl =
    presentation?.format_pattern_period_nl ||
    snap?.format_pattern_window?.label_nl ||
    "";
  const formatPatternNoteNl =
    presentation?.format_pattern_note_nl ||
    snap?.format_pattern_window?.used_period_note_nl ||
    "";
  const linkedTrend = presentation?.linked_trend || snap?.linked_trend || null;

  return (
    <section className="card stack report-readable report-detail report-document report-document-v2">
      <header className="report-hero report-hero-calm">
        <div className="report-hero-top">
          <div>
            <p className="hint" style={{ margin: "0 0 0.35rem" }}>
              {reportTypeLabel(report.report_type)} · rapportmaand {periodLabel(report)}
            </p>
            <div className="report-title-edit">
              <label>
                {isClient ? "Klantrapportnaam" : "Trendrapportnaam"}
                <input
                  value={editTitle}
                  onChange={(e) => setEditTitle(e.target.value)}
                  disabled={busy}
                  placeholder={
                    isClient
                      ? "Bijv. Red Rock – Maandrapport november 2026"
                      : "Bijv. Algemeen trendrapport – november 2026"
                  }
                />
              </label>
              <div className="row-actions wrap">
                <button
                  className="secondary"
                  type="button"
                  disabled={busy || !editTitle.trim() || editTitle.trim() === report.title}
                  onClick={() => {
                    setBusy(true);
                    setError("");
                    api(`/api/clients/${clientId}/reports/${report.id}/title`, {
                      method: "PATCH",
                      body: { title: editTitle.trim() },
                    })
                      .then(async (payload) => {
                        setDetail(payload);
                        await reloadList();
                        setNotice("Rapportnaam opgeslagen.");
                      })
                      .catch((exc) => setError(exc.message))
                      .finally(() => setBusy(false));
                  }}
                >
                  Naam opslaan
                </button>
              </div>
            </div>
            <p className="report-hero-meta">
              <strong>
                {isClient ? presentation?.client_name || "Klant" : "Alle klanten (algemeen)"}
              </strong>
              <span aria-hidden="true"> · </span>
              {month}
              <span aria-hidden="true"> · </span>
              <span className={`report-status-badge is-${badge.code}`}>{statusShort}</span>
            </p>
            <p className="hint report-hero-actions-hint">
              {badge.code === "generation_failed" || report.status === "failed" ? (
                <>Deze run is mislukt. Start een nieuw rapport vanaf het overzicht.</>
              ) : badge.code === "prepared" || !report.executed_at ? (
                <>Dit rapport is voorbereid maar nog niet opgebouwd.</>
              ) : (
                <>
                  Je kunt elk onderdeel aanpassen via <strong>Bewerken</strong> →{" "}
                  <strong>Opslaan</strong>. Tevreden? Klik op <strong>Goedkeuren</strong>
                  {isClient ? (
                    <>
                      {" "}
                      en download daarna de <strong>PDF</strong>
                    </>
                  ) : null}
                  .
                </>
              )}
            </p>
          </div>
          <div className="report-hero-actions">
            {canReview && !review.is_approved ? (
              <button className="primary" type="button" disabled={busy} onClick={approveReport}>
                Goedkeuren
              </button>
            ) : null}
            {isClient ? (
              <>
              <button
                className={canReview && !review.is_approved ? "secondary" : "primary"}
                type="button"
                disabled={busy}
                onClick={() =>
                  downloadReportPdf(clientId, report.id, { setBusy, setError, setNotice })
                }
              >
                PDF downloaden
              </button>
              <button
                className="secondary"
                type="button"
                disabled={busy}
                onClick={() =>
                  downloadReportPdf(clientId, report.id, { setBusy, setError, setNotice, preview: true })
                }
              >
                Bekijk PDF
              </button>
              </>
            ) : null}
            <button className="secondary" type="button" onClick={tryClose}>
              Terug naar alle rapporten
            </button>
          </div>
        </div>
        <div className="report-hero-links row-actions wrap">
          {isClient ? (
            <button type="button" className="linkish" onClick={() => setPanel("figures")}>
              Alle cijfers
            </button>
          ) : null}
          <button type="button" className="linkish" onClick={() => setPanel("notes")}>
            Notities &amp; aandachtspunten
            {openWarningCount > 0 ? ` (${openWarningCount} open)` : ""}
          </button>
          {onOpenSettings ? (
            <button
              type="button"
              className="linkish"
              onClick={() => onOpenSettings("ai")}
            >
              Technische uitleg (Beheerinstellingen)
            </button>
          ) : null}
        </div>
      </header>

      {/* Gebruikte perioden & trendkoppeling voor klantrapport */}
      {isClient ? (
        <section
          style={{
            background: "#1a2533",
            border: "1px solid rgba(242, 240, 236, 0.14)",
            borderRadius: "10px",
            padding: "0.85rem 1rem",
          }}
        >
          <h4 style={{ margin: "0 0 0.5rem" }}>Gebruikte gegevens in dit klantrapport</h4>
          <div
            style={{
              display: "grid",
              gridTemplateColumns: "repeat(auto-fit, minmax(210px, 1fr))",
              gap: "0.75rem",
            }}
          >
            <div>
              <span className="hint" style={{ display: "block" }}>
                Analyseperiode
              </span>
              <strong>{periodNl || "—"}</strong>
            </div>
            <div>
              <span className="hint" style={{ display: "block" }}>
                Vergelijkingsperiode
              </span>
              <strong>{compareNl || "—"}</strong>
            </div>
            <div>
              <span className="hint" style={{ display: "block" }}>
                Formats &amp; terugkerende patronen
              </span>
              <strong>{formatPatternNl || "—"}</strong>
              {formatPatternNoteNl ? (
                <span className="hint" style={{ display: "block", marginTop: "0.15rem" }}>
                  {formatPatternNoteNl}
                </span>
              ) : null}
            </div>
            <div>
              <span className="hint" style={{ display: "block" }}>
                Meegenomen algemeen trendrapport
              </span>
              <strong>{linkedTrend?.title || "—"}</strong>
            </div>
          </div>
        </section>
      ) : null}

      {report.status === "failed" ? (
        <div className="banner error stack">
          <strong>Rapport opbouwen is mislukt</strong>
          <p>
            {report.body?.generation_failure?.friendly_reason ||
              report.error_text ||
              "Er kon geen concepttekst worden gemaakt."}
          </p>
        </div>
      ) : null}

      {anyDirty ? (
        <p className="banner warn-soft">Je hebt niet-opgeslagen wijzigingen in een onderdeel.</p>
      ) : null}

      {panel === "figures" ? (
        <ReportPanelFigures presentation={presentation} onClose={() => setPanel(null)} />
      ) : null}
      {panel === "notes" ? (
        <ReportPanelNotes
          presentation={presentation}
          review={review}
          canReview={canReview}
          busy={busy}
          editorName={editorName}
          clientId={clientId}
          reportId={report.id}
          setBusy={setBusy}
          setError={setError}
          setDetail={setDetail}
          setNotice={setNotice}
          reloadList={reloadList}
          onClose={() => setPanel(null)}
        />
      ) : null}
      {panel === "admin" ? (
        <ReportPanelAdmin
          report={report}
          review={review}
          presentation={presentation}
          snap={snap}
          estimate={estimate}
          busy={busy}
          setBusy={setBusy}
          setError={setError}
          setDetail={setDetail}
          setNotice={setNotice}
          reloadList={reloadList}
          mockScenario={mockScenario}
          setMockScenario={setMockScenario}
          maxBudget={maxBudget}
          preview={preview}
          setPreview={setPreview}
          sourceTitle={sourceTitle}
          setSourceTitle={setSourceTitle}
          sourceUrl={sourceUrl}
          setSourceUrl={setSourceUrl}
          sourcePublished={sourcePublished}
          setSourcePublished={setSourcePublished}
          sourceFragment={sourceFragment}
          setSourceFragment={setSourceFragment}
          clientId={clientId}
          onClose={() => setPanel(null)}
        />
      ) : null}

      {panel ? null : (
        <div className="report-doc">
          {!presentation?.has_readable_content && !sections.length && !channelCards.length ? (
            <p className="banner">
              {report.status === "prepared" || !report.executed_at
                ? "Dit rapport is alleen voorbereid — er staat nog geen concepttekst in."
                : report.status === "failed"
                  ? "Het opbouwen van dit rapport is mislukt."
                  : report.error_text || "Geen leesbare concepttekst beschikbaar."}
            </p>
          ) : null}

          {headline.length ? (
            <div className="report-headline-metrics">
              {headline.map((row) => (
                <div className="report-headline-metric" key={row.key || row.label}>
                  <p className="report-metric-label">{row.label}</p>
                  <p className="report-metric-value">{row.value}</p>
                </div>
              ))}
            </div>
          ) : null}

          {presentation?.show_summary && presentation?.summary ? (
            <section className="report-doc-block">
              <h3>Samenvatting</h3>
              <p className="report-doc-body">{presentation.summary}</p>
            </section>
          ) : null}

          {/* Zelfstandig Algemeen trendrapport: overzicht per socialmediakanaal */}
          {!isClient && channelCards.length ? (
            <section className="report-doc-block stack">
              <h3>Trends per socialmediakanaal</h3>
              <div
                style={{
                  display: "grid",
                  gridTemplateColumns: "repeat(auto-fit, minmax(260px, 1fr))",
                  gap: "0.85rem",
                }}
              >
                {channelCards.map((card) => (
                  <div
                    key={card.key}
                    style={{
                      border: "1px solid rgba(242, 240, 236, 0.14)",
                      borderRadius: "10px",
                      padding: "0.85rem 1rem",
                      background: "#1a2533",
                    }}
                  >
                    <h4 style={{ margin: "0 0 0.45rem" }}>{card.label}</h4>
                    {card.text ? (
                      <p style={{ margin: "0 0 0.45rem", lineHeight: 1.5, fontSize: "0.94rem" }}>
                        {card.text}
                      </p>
                    ) : null}
                    {card.trends?.length ? (
                      <ul className="plain-list" style={{ marginBottom: "0.5rem" }}>
                        {card.trends.map((t) => (
                          <li key={t}>{t}</li>
                        ))}
                      </ul>
                    ) : null}
                    {card.formats?.length ? (
                      <p className="hint" style={{ margin: "0.25rem 0" }}>
                        <strong>Kansrijke formats:</strong> {card.formats.join(", ")}
                      </p>
                    ) : null}
                    {card.algoritme_en_bereik ? (
                      <p className="hint" style={{ margin: "0.25rem 0 0" }}>
                        <strong>Bereik &amp; algoritme:</strong> {card.algoritme_en_bereik}
                      </p>
                    ) : null}
                  </div>
                ))}
              </div>
            </section>
          ) : null}

          {analysisSections.length ? (
            <section className="report-doc-block">
              <h3>{isClient ? "Analyse" : "Toelichting per kanaal"}</h3>
              {analysisSections.map((section) => (
                <ReportSectionEditor
                  key={section.review_key}
                  section={section}
                  reviewItem={itemsByKey[section.review_key]}
                  {...sectionProps}
                />
              ))}
            </section>
          ) : null}

          {chapterSections.length ? (
            <section className="report-doc-block">
              <h3>{isClient ? "Aanvullende hoofdstukken" : "Brede ontwikkelingen & formats"}</h3>
              {chapterSections.map((section) => (
                <ReportSectionEditor
                  key={section.review_key}
                  section={section}
                  reviewItem={itemsByKey[section.review_key]}
                  {...sectionProps}
                />
              ))}
            </section>
          ) : null}

          {actionSections.length ? (
            <section className="report-doc-block">
              <h3>{isClient ? "Actieplan" : "Conclusie"}</h3>
              {actionSections.map((section) => (
                <ReportSectionEditor
                  key={section.review_key}
                  section={section}
                  reviewItem={itemsByKey[section.review_key]}
                  {...sectionProps}
                />
              ))}
            </section>
          ) : null}

          {additionSections.map((section) => (
            <ReportSectionEditor
              key={section.review_key}
              section={section}
              reviewItem={itemsByKey[section.review_key]}
              {...sectionProps}
            />
          ))}

          {showStaffSlot ? (
            <ReportSectionEditor
              section={{
                review_key: "addition.staff",
                label_en: "Eigen aanvulling",
                label_nl: "Eigen aanvulling",
                text: "",
                ai_text: "",
                is_edited: false,
                warnings: [],
              }}
              reviewItem={staffItem}
              {...sectionProps}
            />
          ) : null}

          <div className="report-approve-bar stack">
            {canReview ? (
              <>
                {review.is_approved ? (
                  <p className="banner">
                    Goedgekeurd. Als je hierna een onderdeel aanpast, gaat het rapport terug naar
                    concept en blijft de eerdere goedkeuring bewaard in de historie.
                  </p>
                ) : (
                  <>
                    {openWarningCount > 0 ? (
                      <p className="hint">
                        Er {openWarningCount === 1 ? "staat nog 1 aandachtspunt" : `staan nog ${openWarningCount} aandachtspunten`} open —
                        bekijk ze onder{" "}
                        <button type="button" className="linkish" onClick={() => setPanel("notes")}>
                          Notities &amp; aandachtspunten
                        </button>{" "}
                        vóór het goedkeuren.
                      </p>
                    ) : null}
                    <button className="primary" type="button" disabled={busy} onClick={approveReport}>
                      Goedkeuren
                    </button>
                  </>
                )}
              </>
            ) : (
              <p className="banner warn-soft">
                {report.status === "prepared" || !report.executed_at
                  ? "Voorbereid rapport zonder concepttekst — kan nog niet worden goedgekeurd."
                  : report.status === "failed"
                    ? "Opbouw mislukt — dit rapport kan niet worden goedgekeurd."
                    : "Dit rapport kan niet worden goedgekeurd."}
              </p>
            )}
          </div>
        </div>
      )}
    </section>
  );
}
