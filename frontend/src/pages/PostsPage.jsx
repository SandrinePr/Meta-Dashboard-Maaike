import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, API_URL } from "../api.js";
import { postIso, toIsoDate } from "../postMetrics.js";
import PostAnalysisPanel from "../components/PostAnalysisPanel.jsx";
import ResultCard from "../components/ResultCard.jsx";

/** Normalize Publicatiedatum cells (ISO or DD-MM-YYYY) to YYYY-MM-DD for filters/sort. */
function fitNote(element) {
  if (!element) return;
  element.style.height = "auto";
  element.style.height = `${element.scrollHeight}px`;
}

function PostThumb({ src, onOpen }) {
  const [failed, setFailed] = useState(false);
  if (!src || failed) {
    return <span className="post-thumb post-thumb-missing">Voorbeeld niet beschikbaar</span>;
  }
  return (
    <button className="thumb-button" type="button" onClick={onOpen || undefined} disabled={!onOpen}>
      <img className="post-thumb" src={src} alt="" onError={() => setFailed(true)} />
    </button>
  );
}

function NoteFields({ clientId, post }) {
  const feedback = post.latest_feedback || {};
  const cells = post.cells || {};
  const insightRef = useRef(null);
  const actionRef = useRef(null);
  const [insight, setInsight] = useState(feedback.insight_text || cells.Insight || "");
  const [action, setAction] = useState(feedback.action_text || cells.Actie || "");
  const [mark, setMark] = useState("");
  useEffect(() => {
    setInsight(feedback.insight_text || cells.Insight || "");
    setAction(feedback.action_text || cells.Actie || "");
  }, [feedback.insight_text, feedback.action_text, cells.Insight, cells.Actie]);
  useEffect(() => {
    fitNote(insightRef.current);
    fitNote(actionRef.current);
  }, [insight, action]);
  async function save() {
    if (!insight.trim() && !action.trim()) return;
    await api(`/api/clients/${clientId}/posts/${post.id}/analysis/insight`, {
      method: "PATCH",
      body: { insight_text: insight, action_text: action, provider: "Handmatig", model: "manual" },
    });
    setMark("✓");
  }
  return (
    <>
      <td>
        <textarea ref={insightRef} className="cell-note" rows={2} value={insight} placeholder="Waarom gebeurt dit" onChange={(event) => setInsight(event.target.value)} onBlur={save} />
      </td>
      <td>
        <textarea ref={actionRef} className="cell-note" rows={2} value={action} placeholder="Wat doen we de volgende keer anders" onChange={(event) => setAction(event.target.value)} onBlur={save} />
        {mark ? <span className="hint"> {mark}</span> : null}
      </td>
    </>
  );
}

function PostFeedback({ clientId, post }) {
  const [text, setText] = useState("");
  useEffect(() => {
    if (!post) return undefined;
    let cancelled = false;
    setText("");
    api(`/api/clients/${clientId}/posts/${post.id}/analysis-panel`)
      .then((payload) => {
        if (cancelled) return;
        const draft = payload?.draft || {};
        const stored = String(
          draft.insight_text ||
            payload?.excel_or_prior?.insight_text ||
            post.log_insight ||
            "",
        ).trim();
        setText(stored);
      })
      .catch(() => {
        if (!cancelled) setText(String(post?.log_insight || "").trim());
      });
    return () => {
      cancelled = true;
    };
  }, [clientId, post]);
  if (!post) return null;
  return (
    <div className="card stack" style={{ marginTop: "0.75rem" }}>
      <strong>Feedback bij deze post</strong>
      <p style={{ margin: 0 }}>{text || "Nog geen feedback"}</p>
      <div className="stat-line">
        {STAT_COLUMNS.map(([key, label]) => (
          <span key={key}>{label}: {metricText(metricValue(post, key))}</span>
        ))}
        <span>Totale interacties: {interactionTotal(post)}</span>
      </div>
    </div>
  );
}

function dutchUnsetLabel(label) {
  if (!label || label === "not set" || label === "not available") return "Nog niet ingevuld";
  return label;
}

function usableLabel(value) {
  const text = String(value || "").trim();
  if (!text || text === "not set" || /^n\.?v\.?t\.?$/i.test(text)) return "";
  return text;
}

function ratingClass(rating) {
  const color = rating?.color;
  if (color === "green") return "rating-goed";
  if (color === "orange") return "rating-gemiddeld";
  if (color === "red") return "rating-slecht";
  return "";
}

function metaTypeLabel(kind) {
  const raw = String(kind || "").toLowerCase();
  if (raw.includes("reel")) return "reel";
  if (raw.includes("carousel") || raw.includes("album")) return "carrousel";
  if (raw.includes("story")) return "story";
  if (raw === "image" || raw === "photo") return "afbeelding";
  if (raw === "video") return "video";
  return "";
}

function metricValue(post, name) {
  const metric = post?.metrics?.[name];
  if (metric && typeof metric === "object" && Object.prototype.hasOwnProperty.call(metric, "value")) {
    return metric.value;
  }
  return post?.[name];
}

function metricText(value) {
  if (value === 0 || value === "0") return "0";
  if (value == null || value === "" || value === "not available") return "—";
  return String(value);
}

const STAT_COLUMNS = [
  ["views", "Weergaven"],
  ["reach", "Bereik"],
  ["likes", "Likes"],
  ["comments", "Reacties"],
  ["shares", "Gedeeld"],
  ["saves", "Opgeslagen"],
  ["clicks", "Klikken"],
];

function interactionTotal(post) {
  const values = ["likes", "comments", "shares", "saves"]
    .map((name) => metricValue(post, name))
    .map((value) => (value == null || value === "" || value === "not available" ? null : Number(value)))
    .filter((value) => Number.isFinite(value));
  return values.length ? String(values.reduce((sum, value) => sum + value, 0)) : "—";
}

function loadVisibleStats() {
  try {
    const saved = JSON.parse(window.localStorage.getItem("hamster-post-stat-columns") || "null");
    if (!Array.isArray(saved)) return STAT_COLUMNS.map(([key]) => key);
    return STAT_COLUMNS.map(([key]) => key).filter((key) => saved.includes(key));
  } catch {
    return STAT_COLUMNS.map(([key]) => key);
  }
}

export default function PostsPage({
  client,
  canEdit = false,
  onFetchPosts,
  fetchingPosts = false,
  fetchError = "",
  fetchNotice = "",
  focusPostId,
  focusSeq = 0,
  onClearFocus,
  initialDateFrom = "",
  initialDateTo = "",
  initialPlatform = "",
  initialQuery = "",
  initialContentSoort = "",
  reloadToken = 0,
  missingFilterSignal = 0,
  onOpenConnect,
  onPostsChanged,
  periodHint = "",
  showImportExportButton = true,
}) {
  const [overview, setOverview] = useState(null);
  const [error, setError] = useState("");
  const [adminError, setAdminError] = useState("");
  const [notice, setNotice] = useState("");
  const [importing, setImporting] = useState(false);
  const [preview, setPreview] = useState(null);
  const [showAdd, setShowAdd] = useState(false);
  const [previewImage, setPreviewImage] = useState("");
  const [formulaOpen, setFormulaOpen] = useState(false);
  const [visibleStats, setVisibleStats] = useState(loadVisibleStats);
  const [importExportOpen, setImportExportOpen] = useState(false);
  const [draftQuery, setDraftQuery] = useState(initialQuery || "");
  const [filtersOpen] = useState(true);
  const [filters, setFilters] = useState({
    q: initialQuery || "",
    platform: initialPlatform || "",
    content_soort: initialContentSoort || "",
    format: "",
    pillar: "",
    date_from: initialDateFrom || "",
    date_to: initialDateTo || "",
    missing: "",
  });
  const [sortKey, setSortKey] = useState("date_desc");
  const [contentMatchIds, setContentMatchIds] = useState(null);
  const [contentMatchNote, setContentMatchNote] = useState("");
  const [expandedPostId, setExpandedPostId] = useState(focusPostId ? Number(focusPostId) : null);
  const [feedbackPostId, setFeedbackPostId] = useState(null);

  const reload = useCallback(
    async (guard = () => true) => {
      const targetId = client.id;
      const payload = await api(`/api/clients/${targetId}/posts`);
      if (!guard()) return null;
      if (payload?.client_id != null && Number(payload.client_id) !== Number(targetId)) {
        return null;
      }
      setOverview(payload);
      return payload;
    },
    [client.id],
  );

  useEffect(() => {
    let active = true;
    setOverview(null);
    setNotice("");
    setError("");
    setAdminError("");
    setPreview(null);
    setImportExportOpen(false);
    setDraftQuery(initialQuery || "");
    setContentMatchIds(null);
    setContentMatchNote("");
    setFilters({
      q: initialQuery || "",
      platform: initialPlatform || "",
      content_soort: initialContentSoort || "",
      format: "",
      pillar: "",
      date_from: initialDateFrom || "",
      date_to: initialDateTo || "",
      missing: "",
    });
    reload(() => active).catch((exc) => {
      if (!active) return;
      setError("De berichten van deze klant konden niet worden geladen.");
      setAdminError(exc.message || "");
    });
    return () => {
      active = false;
    };
  }, [client.id, reload]);

  useEffect(() => {
    if (!reloadToken) return undefined;
    let active = true;
    reload(() => active).catch((exc) => {
      if (!active) return;
      setError("Het verversen van de berichtenlijst is niet gelukt.");
      setAdminError(exc.message || "");
    });
    return () => {
      active = false;
    };
  }, [reloadToken, reload]);

  useEffect(() => {
    setFilters((current) => ({
      ...current,
      date_from: initialDateFrom || "",
      date_to: initialDateTo || "",
    }));
  }, [initialDateFrom, initialDateTo]);

  useEffect(() => {
    if (!missingFilterSignal) return;
    setFilters((current) => ({
      ...current,
      missing: "any",
    }));
  }, [missingFilterSignal]);

  useEffect(() => {
    if (!focusPostId || !overview) return;
    setExpandedPostId(Number(focusPostId));
    const row = document.getElementById(`log-post-${focusPostId}`);
    if (row) {
      row.scrollIntoView({ behavior: "smooth", block: "center" });
      row.classList.add("is-focused");
    }
    onClearFocus?.();
  }, [focusPostId, focusSeq, overview]);

  const totalPosts = (overview?.posts || []).length;

  const platformAvailability = useMemo(() => {
    if (!overview?.posts?.length) return [];
    const counts = new Map();
    const seen = new Set();
    for (const post of overview.posts) {
      const id = post.id ?? post.post_id;
      if (id != null) {
        if (seen.has(id)) continue;
        seen.add(id);
      }
      const label =
        String(post.cells?.Platform || post.platform_label || post.platform || "Overig").trim() ||
        "Overig";
      counts.set(label, (counts.get(label) || 0) + 1);
    }
    const preferred = ["Facebook", "Instagram", "LinkedIn", "LinkedIn - Zakelijk"];
    return [...counts.entries()].sort((a, b) => {
      const ia = preferred.indexOf(a[0]);
      const ib = preferred.indexOf(b[0]);
      if (ia !== -1 || ib !== -1) {
        if (ia === -1) return 1;
        if (ib === -1) return -1;
        return ia - ib;
      }
      return a[0].localeCompare(b[0]);
    });
  }, [overview]);

  const filtersActive = Boolean(
    String(filters.q || "").trim() ||
      filters.platform ||
      filters.content_soort ||
      filters.format ||
      filters.pillar ||
      filters.missing ||
      filters.date_from ||
      filters.date_to ||
      contentMatchIds != null,
  );

  const filteredPosts = useMemo(() => {
    if (!overview) return [];
    const q = String(filters.q || "").trim().toLowerCase();
    const matchSet = contentMatchIds ? new Set(contentMatchIds) : null;
    const posts = Array.isArray(overview.posts) ? overview.posts : [];
    const rows = posts.filter((post) => {
      const cells = post.cells || {};
      if (matchSet && !matchSet.has(post.id) && !matchSet.has(post.post_id)) return false;
      if (q) {
        const hay = [
          JSON.stringify(cells),
          post.hook,
          post.insight,
          post.action,
          post.permalink,
          post.platform_label,
        ]
          .filter(Boolean)
          .join(" ")
          .toLowerCase();
        if (!hay.includes(q)) return false;
      }
      const platformText = String(cells.Platform || post.platform_label || post.platform || "");
      if (filters.platform && !platformText.toLowerCase().includes(filters.platform.toLowerCase())) {
        return false;
      }
      if (
        filters.content_soort &&
        !String(cells.Contentsoort || "").toLowerCase().includes(filters.content_soort.toLowerCase())
      ) {
        return false;
      }
      if (
        filters.format &&
        !String(cells.Contentformat || "").toLowerCase().includes(filters.format.toLowerCase())
      ) {
        return false;
      }
      if (
        filters.pillar &&
        !String(cells.Contentpijler || "").toLowerCase().includes(filters.pillar.toLowerCase())
      ) {
        return false;
      }
      const missing = post.missing_classification || {
        format: post.format_id == null,
        pillar: post.pillar_id == null,
        hook: !String(post.hook || cells.Hook || "").trim(),
      };
      const hasMissing = Boolean(missing.any ?? (missing.format || missing.pillar || missing.hook));
      if (filters.missing === "any" && !hasMissing) return false;
      if (filters.missing === "format" && !missing.format) return false;
      if (filters.missing === "pillar" && !missing.pillar) return false;
      if (filters.missing === "hook" && !missing.hook) return false;
      const iso = postIso(post) || toIsoDate(cells.Publicatiedatum);
      if (filters.date_from && iso && iso < filters.date_from) return false;
      if (filters.date_to && iso && iso > filters.date_to) return false;
      return true;
    });
    const sorted = [...rows];
    sorted.sort((a, b) => {
      const ca = a.cells || {};
      const cb = b.cells || {};
      const da = toIsoDate(ca.Publicatiedatum);
      const db = toIsoDate(cb.Publicatiedatum);
      if (sortKey === "date_asc") return da.localeCompare(db) || a.post_id - b.post_id;
      if (sortKey === "platform") {
        return String(ca.Platform || "").localeCompare(String(cb.Platform || "")) || db.localeCompare(da);
      }
      if (sortKey === "format") {
        return (
          String(ca.Contentformat || "").localeCompare(String(cb.Contentformat || "")) ||
          db.localeCompare(da)
        );
      }
      return db.localeCompare(da) || b.post_id - a.post_id;
    });
    return sorted;
  }, [overview, filters, sortKey, contentMatchIds]);

  function clearAllFilters() {
    setDraftQuery("");
    setContentMatchIds(null);
    setContentMatchNote("");
    setFilters({
      q: "",
      platform: "",
      content_soort: "",
      format: "",
      pillar: "",
      date_from: "",
      date_to: "",
      missing: "",
    });
  }

  function exportUrl(ext) {
    const params = new URLSearchParams();
    Object.entries(filters).forEach(([key, value]) => {
      if (value) params.set(key, value);
    });
    const q = params.toString();
    return `${API_URL}/api/clients/${client.id}/logs/export.${ext}${q ? `?${q}` : ""}`;
  }

  async function runPreview(file) {
    setImporting(true);
    setError("");
    setAdminError("");
    try {
      const body = new FormData();
      if (file) body.append("file", file);
      const payload = await api(`/api/clients/${client.id}/excel/preview`, {
        method: "POST",
        body,
        raw: true,
      });
      setPreview(payload);
      setNotice(
        `Voorbeeld klaar: ${payload.counts?.add || 0} nieuw, ${payload.counts?.link || 0} aan te vullen, ${payload.counts?.conflict || 0} verschil, ${payload.counts?.skip || 0} overslaan.`,
      );
    } catch (exc) {
      setError("Het lezen van het Excel-bestand is niet gelukt.");
      setAdminError(exc.message || "");
    } finally {
      setImporting(false);
    }
  }

  async function runImport(file) {
    setImporting(true);
    setError("");
    setAdminError("");
    try {
      const body = new FormData();
      if (file) body.append("file", file);
      const payload = await api(`/api/clients/${client.id}/excel/import`, {
        method: "POST",
        body,
        raw: true,
      });
      setPreview(null);
      await reload();
      await onPostsChanged?.();
      setNotice(
        `Excel verwerkt: ${payload.applied?.added || 0} toegevoegd, ${payload.applied?.linked || 0} aangevuld, ${payload.applied?.conflicts || 0} verschillen ongewijzigd gelaten.`,
      );
    } catch (exc) {
      setError("Het inlezen van het Excel-bestand is niet gelukt.");
      setAdminError(exc.message || "");
    } finally {
      setImporting(false);
    }
  }

  if (!overview) {
    return error ? (
      <div className="stack">
        <p className="banner error">{error}</p>
      </div>
    ) : (
      <p className="muted">Berichten van {client.name} laden…</p>
    );
  }

  const channelState = overview.channel_status?.state || (overview.fetch_available ? "ready_to_view" : "connect_required");
  const unsetText = dutchUnsetLabel(overview.unset_label);

  return (
    <div className="stack posts-page">
      {/* Uitleg bij Alle berichten voor Jet of Mo (punt 18) */}
      <section className="card stack" style={{ gap: "0.65rem" }}>
        <div
          className="row-actions wrap"
          style={{ justifyContent: "space-between", alignItems: "flex-start" }}
        >
          <div className="stack" style={{ gap: "0.3rem", maxWidth: "46rem" }}>
            <p className="hint" style={{ margin: 0 }}>
              {filteredPosts.length}
              {filtersActive ? ` van ${totalPosts}` : ""} posts
            </p>
          </div>
          <div className="row-actions wrap">
          </div>
        </div>

        {onFetchPosts ? (
          <div className="row-actions wrap" style={{ alignItems: "center" }}>
            <button className="primary" type="button" disabled={fetchingPosts} onClick={onFetchPosts}>
              {fetchingPosts ? "Posts synchroniseren…" : "Posts synchroniseren"}
            </button>
            {fetchError ? <p className="banner error" style={{ margin: 0 }}>{fetchError}</p> : null}
            {fetchNotice ? <p className="hint" style={{ margin: 0 }}>{fetchNotice}</p> : null}
          </div>
        ) : null}
      </section>

      {showImportExportButton && importExportOpen ? (
        <section className="card stack">
          <div className="search-form-header">
            <h3>Excel inlezen of downloaden</h3>
          </div>
          <p className="hint">
            Lees een bestaand Excel-overzicht in voor {client.name}, of download de huidige selectie
            als Excel- of CSV-bestand.
          </p>
          <div className="row-actions wrap">
            <label className="secondary file-btn">
              Excel-bestand kiezen
              <input
                type="file"
                accept=".xlsx,.xlsm"
                hidden
                onChange={(event) => {
                  const file = event.target.files?.[0] || null;
                  runPreview(file);
                  event.target.value = "";
                }}
              />
            </label>
            <a className="secondary" href={exportUrl("xlsx")}>
              Excel downloaden
            </a>
            <a className="secondary" href={exportUrl("csv")}>
              CSV downloaden
            </a>
          </div>
        </section>
      ) : null}

      {preview ? (
        <div className="card stack">
          <p>
            Voorbeeld voor <strong>{preview.file_name}</strong> ({preview.sheet}): {preview.row_count}{" "}
            rijen gecontroleerd.
          </p>
          <p className="hint">
            Twijfelgevallen worden niet overschreven. Opnieuw inlezen maakt geen dubbele berichten aan.
          </p>
          <div className="row-actions">
            <button
              className="primary"
              type="button"
              disabled={importing}
              onClick={() => runImport(null)}
            >
              {importing ? "Bezig met verwerken…" : "Veilige aanvullingen opslaan"}
            </button>
            <button className="secondary" type="button" onClick={() => setPreview(null)}>
              Annuleren
            </button>
          </div>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Rij</th>
                  <th>Actie</th>
                  <th>Kanaal</th>
                  <th>Link</th>
                  <th>Velden</th>
                  <th>Aandachtspunten</th>
                </tr>
              </thead>
              <tbody>
                {(preview.rows || []).slice(0, 40).map((row) => (
                  <tr key={row.excel_row}>
                    <td>{row.excel_row}</td>
                    <td>{row.action}</td>
                    <td>{row.platform_label}</td>
                    <td className="cell-clip">{row.permalink || "—"}</td>
                    <td>{(row.fields_to_fill || []).join(", ")}</td>
                    <td>{[...(row.conflicts || []), ...(row.issues || [])].join("; ")}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      ) : null}

      {/* Zoeken en filteren alleen tonen zodra er berichten voor deze klant bestaan */}
      {totalPosts > 0 ? (
        <section className="card stack">
          <div
            className="row-actions wrap"
            style={{ justifyContent: "space-between", alignItems: "center" }}
          >
            <div className="filter-chips" aria-label="Kanaal">
              {[
                ["", "Alle"],
                ...platformAvailability.map(([label]) => [label, label]),
              ].map(([value, label]) => (
                <button
                  key={label}
                  type="button"
                  className={filters.platform.toLowerCase() === value.toLowerCase() ? "chip is-on" : "chip"}
                  onClick={() => setFilters({ ...filters, platform: value })}
                >
                  {label}
                </button>
              ))}
            </div>
            <div className="posts-filter-tools">
              {filtersActive ? (
                <button className="secondary" type="button" onClick={clearAllFilters}>
                  Alle filters wissen (toon alle {totalPosts} berichten)
                </button>
              ) : null}
              <button
                className="secondary posts-formula"
                type="button"
                title="Formule aanpassen"
                aria-label="Formule aanpassen"
                onClick={() => setFormulaOpen((open) => !open)}
              >
                ✎
              </button>
              {overview.rating_settings?.active ? (
                <span className="formula-set" title="Formule ingesteld" aria-label="Formule ingesteld">✓</span>
              ) : null}
            </div>
          </div>
          {filtersOpen ? (
          <>
          <form
            className="filters-row"
            onSubmit={(event) => {
              event.preventDefault();
              setFilters({ ...filters, q: draftQuery.trim() });
            }}
          >
            <label style={{ flex: "1 1 16rem" }}>
              Zoekwoord
              <input
                value={draftQuery}
                onChange={(e) => setDraftQuery(e.target.value)}
                placeholder="Zoek op berichttekst, hook, inzicht of link…"
              />
            </label>
            <div className="row-actions" style={{ alignItems: "end" }}>
              <button className="primary" type="submit">
                Zoeken
              </button>
              {filters.q || draftQuery ? (
                <button
                  className="secondary"
                  type="button"
                  onClick={() => {
                    setDraftQuery("");
                    setFilters({ ...filters, q: "" });
                  }}
                >
                  Zoekwoord wissen
                </button>
              ) : null}
            </div>
          </form>
          <div className="posts-stat-toggles" aria-label="Zichtbare cijfers">
            {STAT_COLUMNS.map(([key, label]) => (
              <label key={key} className="posts-stat-toggle">
                <input
                  type="checkbox"
                  checked={visibleStats.includes(key)}
                  onChange={() => {
                    const next = visibleStats.includes(key)
                      ? visibleStats.filter((item) => item !== key)
                      : [...visibleStats, key];
                    setVisibleStats(next);
                    window.localStorage.setItem("hamster-post-stat-columns", JSON.stringify(next));
                  }}
                />
                {label}
              </label>
            ))}
          </div>
          <div className="filters-row">
            <label>
              Vanaf datum
              <input
                type="date"
                value={filters.date_from}
                onChange={(e) => setFilters({ ...filters, date_from: e.target.value })}
              />
            </label>
            <label>
              Tot en met datum
              <input
                type="date"
                value={filters.date_to}
                onChange={(e) => setFilters({ ...filters, date_to: e.target.value })}
              />
            </label>
            <label>
              Volgorde
              <select value={sortKey} onChange={(e) => setSortKey(e.target.value)}>
                <option value="date_desc">Nieuwste eerst</option>
                <option value="date_asc">Oudste eerst</option>
                <option value="platform">Kanaal (A–Z)</option>
                <option value="format">Contentformat (A–Z)</option>
              </select>
            </label>
          </div>
          <details>
            <summary className="hint" style={{ cursor: "pointer" }}>
              Uitgebreid zoeken in reacties, tags en hashtags
            </summary>
            <ContentMatchSearch
              client={client}
              onMatch={(ids, note) => {
                setContentMatchIds(ids);
                setContentMatchNote(note || "");
              }}
              onClear={() => {
                setContentMatchIds(null);
                setContentMatchNote("");
              }}
              active={contentMatchIds != null}
            />
          </details>
          </>
          ) : (
            <p className="hint">Filters zijn ingeklapt. Tik op ‘Toon filters’ om te zoeken.</p>
          )}
        </section>
      ) : null}

      {error ? (
        <div className="stack">
          <p className="banner error">{error}</p>
        </div>
      ) : null}
      {formulaOpen ? (
        <section className="card">
          <RatingSettingsPanel
            client={client}
            summary={overview.rating_settings}
            startOpen
            onSaved={reload}
            onError={setError}
          />
        </section>
      ) : null}
      {notice ? <p className="banner">{notice}</p> : null}
      {previewImage ? (
        <div className="modal-backdrop" role="presentation" onClick={() => setPreviewImage("")}>
          <div className="modal-card" role="dialog" onClick={(event) => event.stopPropagation()}>
            <img src={previewImage} alt="" style={{ width: "100%" }} />
            <button className="secondary" type="button" onClick={() => setPreviewImage("")}>Sluiten</button>
          </div>
        </div>
      ) : null}

      {/* Lege staten in helder Nederlands (punt 16, 17 & 18) */}
      {totalPosts === 0 ? (
        <section className="card stack" style={{ gap: "0.6rem" }}>
          {channelState === "connect_required" ? (
            <>
              <strong>Nog geen posts voor {client.name}</strong>
              <p style={{ margin: 0 }}>Koppel eerst Facebook en Instagram, of voeg zelf een post toe.</p>
              <div className="row-actions wrap">
                {onOpenConnect ? (
                  <button className="primary" type="button" onClick={onOpenConnect}>
                    Accounts koppelen
                  </button>
                ) : null}
                <button className="secondary" type="button" onClick={() => setShowAdd(true)}>
                  Post toevoegen
                </button>
              </div>
            </>
          ) : (
            <>
              <strong>Nog geen posts voor {client.name}</strong>
              {overview?.access?.reconnect_required ? (
                <>
                  <p style={{ margin: 0 }}>
                    {overview.access.own_posts
                      ? "Eigen posts kunnen worden opgehaald."
                      : "De koppeling is niet compleet. Eigen posts, statistieken en concurrenten blijven dicht tot je opnieuw koppelt. Bereik en interacties zijn leeg, niet nul."}
                  </p>
                  {onOpenConnect ? (
                    <button className="primary" type="button" onClick={onOpenConnect}>
                      Opnieuw koppelen
                    </button>
                  ) : null}
                </>
              ) : (
                <p style={{ margin: 0 }}>
                  De accounts zijn gekoppeld, maar er staan nog geen berichten in HAMSTER. Gebruik
                  “Posts ophalen” om de eerste berichten binnen te halen. Tot die tijd zijn bereik en
                  interacties leeg, niet nul.
                </p>
              )}
            </>
          )}
        </section>
      ) : filteredPosts.length > 0 ? (
        <>
        <div className="table-wrap posts-table-scroll">
          <table style={{ "--hook-ch": `${Math.max(28, Math.ceil(filteredPosts.reduce((max, post) => Math.max(max, String(post.hook || post.cells?.Hook || "").trim().length), 0) / 3) + 8)}ch` }}>
            <thead>
              <tr>
                <th>Kanaal</th>
                <th>Post</th>
                <th>Format</th>
                <th>Pijler</th>
                <th className="col-hook">Hook</th>
                <th>Score</th>
                <th>Beoordeling</th>
                {STAT_COLUMNS.filter(([key]) => visibleStats.includes(key)).map(([key, label]) => (
                  <th key={key} className="num">{label}</th>
                ))}
                <th className="num">Totale interacties</th>
                <th className="col-note">Insight<span>Waarom gebeurt dit</span></th>
                <th className="col-note">Actie<span>Wat doen we de volgende keer anders</span></th>
              </tr>
            </thead>
            <tbody>
              {filteredPosts.map((post) => {
                const cells = post.cells || {};
                const caption = post.caption || cells.Tekst || post.permalink || "—";
                const hook = String(post.hook || cells.Hook || "").trim();
                return (
                  <tr key={post.id}>
                    <td className="post-when">
                      <strong>{post.platform_label || cells.Platform || post.platform || "—"}</strong>
                      <span>{post.published_label || cells.Publicatiedatum || "—"}</span>
                    </td>
                    <td>
                      <div className="post-cell">
                        <PostThumb
                          src={post.cover_url ? `${API_URL}${post.cover_url}` : ""}
                          onOpen={post.cover_url ? () => setPreviewImage(`${API_URL}${post.cover_url}`) : null}
                        />
                        <div className="post-copy">
                          <p className="post-caption">{caption}</p>
                          {post.permalink ? (
                            <a className="post-open" href={post.permalink} target="_blank" rel="noreferrer" title="Post bekijken" aria-label="Post bekijken">↗</a>
                          ) : null}
                        </div>
                      </div>
                    </td>
                    <td>{usableLabel(post.format_name) || usableLabel(cells.Contentformat) || metaTypeLabel(post.content_kind) || "—"}</td>
                    <td>{usableLabel(post.pillar_name) || usableLabel(cells.Contentpijler) || "—"}</td>
                    <td className="col-hook">
                      {hook ? <p className="hook-text" title={hook}>{hook}</p> : "—"}
                    </td>
                    <td>{post.formula_rating?.score_known ? post.formula_rating.score : "—"}</td>
                    <td className={ratingClass(post.formula_rating)}>{post.formula_rating?.label || ""}</td>
                    {STAT_COLUMNS.filter(([key]) => visibleStats.includes(key)).map(([key]) => (
                      <td key={key} className="num">{metricText(metricValue(post, key))}</td>
                    ))}
                    <td className="num">{interactionTotal(post)}</td>
                    <NoteFields clientId={client.id} post={post} />
                  </tr>
                );
              })}
            </tbody>
          </table>
          </div>
          <div className="cards">
            {filteredPosts.map((post) => {
              const cells = post.cells || {};
              const caption = post.caption || cells.Tekst || post.permalink || "—";
              return (
                <article className="card post-card" key={`card-${post.id}`}>
                  <strong>{post.published_label || cells.Publicatiedatum || "—"} · {post.platform_label || cells.Platform || post.platform || "—"}</strong>
                  <p>{caption}</p>
                  {STAT_COLUMNS.filter(([key]) => visibleStats.includes(key)).map(([key, label]) => (
                    <p key={key}>{label}: {metricText(metricValue(post, key))}</p>
                  ))}
                  <p>Totale interacties: {interactionTotal(post)}</p>
                  <p className={ratingClass(post.formula_rating)}>{post.formula_rating?.label || ""}</p>
                </article>
              );
            })}
          </div>
          {feedbackPostId ? (
            <PostFeedback
              clientId={client.id}
              post={filteredPosts.find((post) => post.id === feedbackPostId)}
              canEdit={canEdit}
            />
          ) : null}
        </>
      ) : (
        <section className="card stack" style={{ gap: "0.6rem" }}>
          <strong>Geen posts bij deze zoekopdracht</strong>
          <p style={{ margin: 0 }}>
            Er zijn {totalPosts} posts. Wis de filters om ze weer te zien.
          </p>
          <div>
            <button className="primary" type="button" onClick={clearAllFilters}>
              Alle filters wissen en alle {totalPosts} berichten tonen
            </button>
          </div>
        </section>
      )}

      {showAdd ? (
        <AddPostModal
          clientId={client.id}
          onClose={() => setShowAdd(false)}
          onCreated={async () => {
            setShowAdd(false);
            await reload();
            await onPostsChanged?.();
            setNotice("Bericht is handmatig toegevoegd.");
          }}
          onError={(msg) => setError(msg == null ? "" : msg)}
        />
      ) : null}
    </div>
  );
}

const MATCH_TYPE_LABELS = {
  comment: "Reacties",
  tag: "Vermeldingen (@)",
  hashtag: "Hashtags (#)",
  caption: "Berichttekst",
};

function ContentMatchSearch({ client, onMatch, onClear, active }) {
  const [query, setQuery] = useState("");
  const [instagram, setInstagram] = useState(true);
  const [facebook, setFacebook] = useState(true);
  const [types, setTypes] = useState({
    comment: true,
    tag: true,
    hashtag: true,
    caption: true,
  });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function runSearch(event) {
    event?.preventDefault?.();
    const q = query.trim();
    if (q.length < 3) {
      setError("Vul minimaal 3 tekens in om te zoeken.");
      return;
    }
    const platforms = [
      ...(instagram ? ["instagram"] : []),
      ...(facebook ? ["facebook"] : []),
    ];
    const typeList = Object.entries(types)
      .filter(([, on]) => on)
      .map(([key]) => key);
    if (!platforms.length || !typeList.length) {
      setError("Kies minimaal één kanaal en één onderdeel om in te zoeken.");
      return;
    }
    setBusy(true);
    setError("");
    try {
      const search = new URLSearchParams();
      search.set("q", q);
      search.set("platforms", platforms.join(","));
      search.set("types", typeList.join(","));
      search.set("offset", "0");
      const payload = await api(`/api/clients/${client.id}/filter-posts?${search}`);
      const ids = [];
      for (const item of payload.results || []) {
        const id = item.post_id || item.id;
        if (id != null && !ids.includes(id)) ids.push(id);
      }
      onMatch?.(ids, `gevonden via zoeken op “${q}” (${ids.length} berichten)`);
    } catch {
      setError("Het zoeken in reacties en hashtags is niet gelukt.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="stack" style={{ marginTop: "0.75rem" }}>
      <p className="hint" style={{ margin: 0 }}>
        Zoek gericht in Instagram- en Facebook-reacties, tags (@), hashtags (#) en berichtteksten.
      </p>
      <form className="filters-row" onSubmit={runSearch}>
        <label style={{ flex: "1 1 16rem" }}>
          Zoek in reacties, tags of hashtags
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Minimaal 3 tekens…"
          />
        </label>
        <div className="filter-chips" style={{ alignSelf: "end" }}>
          <button
            type="button"
            className={instagram ? "chip is-on" : "chip"}
            onClick={() => setInstagram((v) => !v)}
          >
            Instagram
          </button>
          <button
            type="button"
            className={facebook ? "chip is-on" : "chip"}
            onClick={() => setFacebook((v) => !v)}
          >
            Facebook
          </button>
          {Object.entries(types).map(([key, on]) => (
            <button
              key={key}
              type="button"
              className={on ? "chip is-on" : "chip"}
              onClick={() => setTypes((current) => ({ ...current, [key]: !current[key] }))}
            >
              {MATCH_TYPE_LABELS[key] || key}
            </button>
          ))}
        </div>
        <div className="row-actions" style={{ alignItems: "end" }}>
          <button className="secondary" type="submit" disabled={busy}>
            {busy ? "Zoeken…" : "Lijst filteren"}
          </button>
          {active ? (
            <button
              className="secondary"
              type="button"
              onClick={() => {
                setQuery("");
                setError("");
                onClear?.();
              }}
            >
              Filter wissen
            </button>
          ) : null}
        </div>
      </form>
      {error ? <p className="banner error">{error}</p> : null}
    </div>
  );
}

export function ActivityPanel({ client }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const [filters, setFilters] = useState({
    activity_type: "",
    status: "",
    errors_only: false,
  });

  useEffect(() => {
    let active = true;
    const params = new URLSearchParams();
    if (filters.activity_type) params.set("activity_type", filters.activity_type);
    if (filters.status) params.set("status", filters.status);
    if (filters.errors_only) params.set("errors_only", "true");
    const q = params.toString();
    api(`/api/clients/${client.id}/activity${q ? `?${q}` : ""}`)
      .then((res) => {
        if (active) setData(res);
      })
      .catch((exc) => {
        if (active) setError(exc.message || "");
      });
    return () => {
      active = false;
    };
  }, [client.id, filters]);

  const exportHref = (() => {
    const params = new URLSearchParams();
    if (filters.activity_type) params.set("activity_type", filters.activity_type);
    if (filters.status) params.set("status", filters.status);
    if (filters.errors_only) params.set("errors_only", "true");
    const q = params.toString();
    return `${API_URL}/api/clients/${client.id}/activity/export.csv${q ? `?${q}` : ""}`;
  })();

  return (
    <section className="stack" style={{ gap: "0.65rem" }}>
      <h4 style={{ margin: 0 }}>Technisch activiteitenlogboek ({client.name})</h4>
      <div className="filters-row">
        <label>
          Onderdeel
          <select
            value={filters.activity_type}
            onChange={(e) => setFilters({ ...filters, activity_type: e.target.value })}
          >
            <option value="">Alle onderdelen</option>
            {(data?.activity_types || ["meta_sync", "excel_import", "ai", "report", "data_import"]).map(
              (t) => (
                <option key={t} value={t}>
                  {t}
                </option>
              ),
            )}
          </select>
        </label>
        <label>
          Status
          <select
            value={filters.status}
            onChange={(e) => setFilters({ ...filters, status: e.target.value })}
          >
            <option value="">Alle statussen</option>
            <option value="ok">Gelukt (ok)</option>
            <option value="pending">Bezig (pending)</option>
            <option value="error">Fout (error)</option>
            <option value="info">Melding (info)</option>
          </select>
        </label>
        <label className="row-actions">
          <input
            type="checkbox"
            checked={filters.errors_only}
            onChange={(e) => setFilters({ ...filters, errors_only: e.target.checked })}
          />
          Alleen foutmeldingen
        </label>
        <a className="secondary" href={exportHref}>
          Logboek downloaden (CSV)
        </a>
      </div>
      {error ? <p className="banner error">{error}</p> : null}
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Datum en tijd</th>
              <th>Klant</th>
              <th>Onderdeel</th>
              <th>Stand</th>
              <th>Technische details</th>
            </tr>
          </thead>
          <tbody>
            {(data?.events || []).map((ev) => (
              <ActivityEventRows key={ev.id} ev={ev} />
            ))}
          </tbody>
        </table>
      </div>
      {!data?.events?.length ? (
        <p className="hint">Nog geen technische logregels gevonden voor deze selectie.</p>
      ) : null}
    </section>
  );
}

function ActivityEventRows({ ev }) {
  const [open, setOpen] = useState(false);
  const label = ev.display_label || ev.status || "—";
  const bucket = ev.status_bucket || "info";
  const showErrorRow = ev.is_error || bucket === "error";
  const attempts = ev.attempts || [];
  const earlier = attempts.filter((a) => !a.is_latest);
  const summary = ev.plain_summary || (showErrorRow ? ev.details : "") || "—";

  return (
    <>
      <tr className={showErrorRow ? "row-error" : undefined}>
        <td>{ev.occurred_at_label || ev.occurred_at || "—"}</td>
        <td>{ev.client_name}</td>
        <td>
          {ev.activity_type}
          {ev.title ? ` · ${ev.title}` : ""}
          {ev.is_report_series && ev.latest_report_id ? ` · #${ev.latest_report_id}` : null}
        </td>
        <td>
          <span className={`status-pill status-${bucket}`}>{label}</span>
        </td>
        <td>
          <div className="stack" style={{ gap: "0.35rem" }}>
            <span className={showErrorRow ? undefined : "cell-clip"}>
              {ev.display_status === "ready" && ev.has_earlier_failures
                ? "Laatste poging gelukt. Eerdere pogingen staan onder Pogingen bekijken."
                : summary}
            </span>
            {earlier.length ? (
              <button
                type="button"
                className="secondary"
                style={{ alignSelf: "flex-start" }}
                onClick={() => setOpen((v) => !v)}
              >
                {open ? "Pogingen verbergen" : `Pogingen bekijken (${earlier.length})`}
              </button>
            ) : null}
          </div>
        </td>
      </tr>
      {open
        ? earlier.map((attempt) => (
            <tr
              key={attempt.id}
              className={attempt.is_error ? "row-error activity-attempt-row" : "activity-attempt-row"}
            >
              <td>{attempt.occurred_at_label || attempt.occurred_at || "—"}</td>
              <td>{ev.client_name}</td>
              <td>
                poging · #{attempt.report_id}
                {attempt.title ? ` · ${attempt.title}` : ""}
              </td>
              <td>
                <span className={`status-pill status-${attempt.status_bucket || "info"}`}>
                  {attempt.display_label || attempt.status}
                </span>
              </td>
              <td>
                <div className="stack" style={{ gap: "0.25rem" }}>
                  {attempt.plain_summary ? <span>{attempt.plain_summary}</span> : null}
                  <span className="hint" style={{ whiteSpace: "pre-wrap" }}>
                    {attempt.details || attempt.status || "—"}
                  </span>
                </div>
              </td>
            </tr>
          ))
        : null}
    </>
  );
}

function AddPostModal({ clientId, onClose, onCreated, onError }) {
  const [platformLabel, setPlatformLabel] = useState("LinkedIn");
  const [permalink, setPermalink] = useState("");
  const [publishedAt, setPublishedAt] = useState("");
  const [hook, setHook] = useState("");
  const [busy, setBusy] = useState(false);
  return (
    <div className="modal-backdrop">
      <div className="modal card stack">
        <h3>Bericht handmatig toevoegen</h3>
        <p className="hint">
          Handig voor bijvoorbeeld een LinkedIn-bericht of los bericht zonder directe koppeling.
        </p>
        <label>
          Kanaal
          <input value={platformLabel} onChange={(e) => setPlatformLabel(e.target.value)} />
        </label>
        <label>
          Link naar het bericht
          <input
            value={permalink}
            onChange={(e) => setPermalink(e.target.value)}
            placeholder="https://…"
          />
        </label>
        <label>
          Publicatiedatum
          <input type="date" value={publishedAt} onChange={(e) => setPublishedAt(e.target.value)} />
        </label>
        <label>
          Hook (optioneel)
          <input value={hook} onChange={(e) => setHook(e.target.value)} />
        </label>
        <div className="row-actions">
          <button
            className="primary"
            type="button"
            disabled={busy}
            onClick={async () => {
              setBusy(true);
              onError("");
              try {
                await api(`/api/clients/${clientId}/posts/manual`, {
                  method: "POST",
                  body: {
                    platform_label: platformLabel,
                    platform_key: platformLabel
                      .toLowerCase()
                      .replace(/\s+/g, "_")
                      .replace(/-+/g, "_"),
                    permalink,
                    published_at: publishedAt || undefined,
                    hook,
                  },
                });
                await onCreated();
              } catch (exc) {
                onError(exc.message || "Het bericht kon niet worden opgeslagen.");
              } finally {
                setBusy(false);
              }
            }}
          >
            {busy ? "Opslaan…" : "Bericht opslaan"}
          </button>
          <button className="secondary" type="button" onClick={onClose}>
            Annuleren
          </button>
        </div>
      </div>
    </div>
  );
}

function useDraft(post) {
  const [formatId, setFormatId] = useState(post.format_id == null ? "" : String(post.format_id));
  const [pillarId, setPillarId] = useState(post.pillar_id == null ? "" : String(post.pillar_id));
  const [hook, setHook] = useState(post.cells?.Hook || post.hook || "");
  const [figmaUrl, setFigmaUrl] = useState(post.figma_url || post.cells?.Figma || "");
  useEffect(() => {
    setFormatId(post.format_id == null ? "" : String(post.format_id));
    setPillarId(post.pillar_id == null ? "" : String(post.pillar_id));
    setHook(post.cells?.Hook || post.hook || "");
    setFigmaUrl(post.figma_url || post.cells?.Figma || "");
  }, [
    post.id,
    post.format_id,
    post.pillar_id,
    post.hook,
    post.figma_url,
    post.cells?.Hook,
    post.cells?.Figma,
  ]);
  return { formatId, setFormatId, pillarId, setPillarId, hook, setHook, figmaUrl, setFigmaUrl };
}

async function saveDraft(clientId, post, draft, onSaved, onError) {
  onError("");
  try {
    await api(`/api/clients/${clientId}/posts/${post.id}`, {
      method: "PATCH",
      body: {
        format_id: draft.formatId === "" ? null : Number(draft.formatId),
        pillar_id: draft.pillarId === "" ? null : Number(draft.pillarId),
        hook: draft.hook,
        figma_url: draft.figmaUrl ?? "",
      },
    });
    await onSaved();
  } catch {
    onError("Het opslaan van de indeling is niet gelukt.");
  }
}

function LogPostCard({
  clientId,
  post,
  query = "",
  formats,
  pillars,
  hooks,
  unsetLabel,
  focused = false,
  onSaved,
  onError,
}) {
  const draft = useDraft(post);
  const [open, setOpen] = useState(Boolean(focused));
  const feedback = post.latest_feedback;

  useEffect(() => {
    if (focused) setOpen(true);
  }, [focused]);

  const missingLabels = [];
  if (post.format_id == null) missingLabels.push("Contentformat");
  if (post.pillar_id == null) missingLabels.push("Contentpijler");
  if (!String(post.hook || post.cells?.Hook || "").trim()) missingLabels.push("Hook");

  const formatDisplay =
    post.cells?.Contentformat && post.cells.Contentformat !== "not set"
      ? post.cells.Contentformat
      : unsetLabel;
  const pillarDisplay =
    post.cells?.Contentpijler && post.cells.Contentpijler !== "not set"
      ? post.cells.Contentpijler
      : unsetLabel;

  const cardPost = {
    ...post,
    dom_id: `log-post-${post.id}`,
    caption: post.caption || post.cells?.Tekst || "",
    account: post.account || post.cells?.Account || "",
    published_label: post.published_label || post.cells?.Publicatiedatum || "",
    platform_label: post.platform_label || post.cells?.Platform || post.platform,
    content_kind_label: post.content_kind_label || post.cells?.Contentsoort || "",
    log_rating: feedback?.rating_text || post.log_rating || "",
    log_insight: feedback?.insight_text || post.log_insight || "",
    log_action: feedback?.action_text || post.log_action || "",
  };

  return (
    <ResultCard
      post={cardPost}
      query={query}
      focused={focused || open}
      detailsOpen={open}
      detailsLabel="Bericht nakijken"
      detailsOpenLabel="Sluiten"
      onOpenDetails={() => setOpen((value) => !value)}
    >
      <div className="logs-card-meta">
        <span>
          <strong>Format:</strong> {formatDisplay}
        </span>
        <span>
          <strong>Pijler:</strong> {pillarDisplay}
        </span>
        <span>
          <strong>Hook:</strong> {post.hook || post.cells?.Hook || unsetLabel}
        </span>
        {missingLabels.length > 0 ? (
          <span
            className="badge"
            style={{
              background: "rgba(245, 158, 11, 0.22)",
              border: "1px solid rgba(251, 191, 36, 0.45)",
              color: "#fde68a",
            }}
          >
            Nog na te kijken: {missingLabels.join(", ")}
          </span>
        ) : (
          <span className="badge badge-active">Gecontroleerd</span>
        )}
      </div>
      {open ? (
        <div className="logs-card-editor stack">
          <div className="logs-edit-grid">
            <label>
              Contentformat
              <Editor
                column="Contentformat"
                draft={draft}
                formats={formats}
                pillars={pillars}
                hooks={hooks}
                unsetLabel={unsetLabel}
                listId={`hook-list-${post.id}`}
              />
            </label>
            <label>
              Contentpijler
              <Editor
                column="Contentpijler"
                draft={draft}
                formats={formats}
                pillars={pillars}
                hooks={hooks}
                unsetLabel={unsetLabel}
                listId={`hook-list-${post.id}`}
              />
            </label>
            <label>
              Hook
              <Editor
                column="Hook"
                draft={draft}
                formats={formats}
                pillars={pillars}
                hooks={hooks}
                unsetLabel={unsetLabel}
                listId={`hook-list-${post.id}`}
              />
            </label>
            <label>
              Figma-link (optioneel)
              <input
                value={draft.figmaUrl}
                onChange={(e) => draft.setFigmaUrl(e.target.value)}
                placeholder="https://www.figma.com/…"
              />
            </label>
          </div>
          <div className="row-actions wrap">
            <button
              className="primary"
              type="button"
              onClick={() => saveDraft(clientId, post, draft, onSaved, onError)}
            >
              Indeling opslaan
            </button>
          </div>
          <MediaUploadPanel
            clientId={clientId}
            postId={post.id}
            onError={onError}
            onSaved={onSaved}
          />
          <PostAnalysisPanel
            clientId={clientId}
            postId={post.id}
            onError={onError}
            onSaved={onSaved}
          />
        </div>
      ) : null}
    </ResultCard>
  );
}

function MediaUploadPanel({ clientId, postId, onError, onSaved }) {
  const [assets, setAssets] = useState([]);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");

  function reload() {
    return api(`/api/clients/${clientId}/posts/${postId}/media`)
      .then((payload) => setAssets(payload.assets || []))
      .catch(() => {});
  }

  useEffect(() => {
    reload();
  }, [clientId, postId]);

  return (
    <div className="stack" style={{ marginTop: "0.75rem" }}>
      <p className="hint" style={{ margin: 0 }}>
        Extra beeld of video bij dit bericht toevoegen (bijvoorbeeld voor een carrousel).
      </p>
      <div className="row-actions wrap">
        <label className="secondary file-btn">
          Afbeelding of video kiezen
          <input
            type="file"
            accept="image/*,video/*,.jpg,.jpeg,.png,.webp,.gif,.mp4,.mov,.m4v,.webm"
            multiple
            hidden
            onChange={(event) => {
              const list = event.target.files;
              if (!list?.length) return;
              const body = new FormData();
              Array.from(list).forEach((file) => body.append("files", file));
              setBusy(true);
              setNotice("");
              api(`/api/clients/${clientId}/posts/${postId}/media`, {
                method: "POST",
                body,
                raw: true,
              })
                .then(async (payload) => {
                  setAssets(payload.assets || []);
                  setNotice(`${(payload.saved || []).length} bestand(en) toegevoegd.`);
                  await onSaved?.();
                })
                .catch(() => onError?.("Het uploaden van het bestand is niet gelukt."))
                .finally(() => {
                  setBusy(false);
                  event.target.value = "";
                });
            }}
          />
        </label>
      </div>
      {busy ? <p className="muted">Bezig met uploaden…</p> : null}
      {notice ? <p className="hint">{notice}</p> : null}
      {assets.length ? (
        <ol className="plain-list">
          {assets.map((asset, index) => (
            <li key={asset.id}>
              {asset.position}. {asset.original_name}{" "}
              <span className="row-actions">
                <button
                  className="secondary"
                  type="button"
                  disabled={index === 0 || busy}
                  onClick={() => {
                    const ids = assets.map((a) => a.id);
                    const next = [...ids];
                    [next[index - 1], next[index]] = [next[index], next[index - 1]];
                    setBusy(true);
                    api(`/api/clients/${clientId}/posts/${postId}/media/reorder`, {
                      method: "POST",
                      body: { ordered_ids: next },
                    })
                      .then((payload) => setAssets(payload.assets || []))
                      .catch(() => onError?.("Volgorde aanpassen is niet gelukt."))
                      .finally(() => setBusy(false));
                  }}
                >
                  Omhoog
                </button>
                <button
                  className="secondary"
                  type="button"
                  disabled={index >= assets.length - 1 || busy}
                  onClick={() => {
                    const ids = assets.map((a) => a.id);
                    const next = [...ids];
                    [next[index + 1], next[index]] = [next[index], next[index + 1]];
                    setBusy(true);
                    api(`/api/clients/${clientId}/posts/${postId}/media/reorder`, {
                      method: "POST",
                      body: { ordered_ids: next },
                    })
                      .then((payload) => setAssets(payload.assets || []))
                      .catch(() => onError?.("Volgorde aanpassen is niet gelukt."))
                      .finally(() => setBusy(false));
                  }}
                >
                  Omlaag
                </button>
              </span>
            </li>
          ))}
        </ol>
      ) : null}
    </div>
  );
}

function Editor({ column, draft, formats, pillars, hooks = [], unsetLabel, listId }) {
  if (column === "Hook") {
    return (
      <div className="stack" style={{ gap: "0.35rem" }}>
        {hooks.length ? (
          <select
            value=""
            onChange={(event) => {
              const chosen = event.target.value;
              if (chosen) draft.setHook(chosen);
            }}
          >
            <option value="">Kies een hook uit de legenda…</option>
            {hooks.map((item) => (
              <option key={item.id} value={item.name}>
                {item.name}
              </option>
            ))}
          </select>
        ) : null}
        <input
          list={listId}
          value={draft.hook}
          onChange={(event) => draft.setHook(event.target.value)}
          placeholder="Typ de openingszin of hook"
        />
        <datalist id={listId}>
          {hooks.map((item) => (
            <option key={item.id} value={item.name} />
          ))}
        </datalist>
      </div>
    );
  }
  const items = column === "Contentformat" ? formats : pillars;
  const value = column === "Contentformat" ? draft.formatId : draft.pillarId;
  const setValue = column === "Contentformat" ? draft.setFormatId : draft.setPillarId;
  return (
    <select value={value} onChange={(event) => setValue(event.target.value)}>
      <option value="">{unsetLabel}</option>
      {items.map((item) => (
        <option key={item.id} value={String(item.id)} title={item.explanation || ""}>
          {item.name}
        </option>
      ))}
    </select>
  );
}

export function RatingSettingsPanel({ client, summary, onSaved, onError, startOpen = false }) {
  const [open, setOpen] = useState(startOpen);
  const [settings, setSettings] = useState(null);
  const [busy, setBusy] = useState(false);

  async function load() {
    const payload = await api(`/api/clients/${client.id}/rating-settings`);
    setSettings(payload);
  }

  useEffect(() => {
    if (!open) return;
    load().catch((exc) => onError(exc.message));
  }, [open, client.id]);

  if (!open) {
    return (
      <div className="row-actions" style={{ justifyContent: "space-between" }}>
        <div>
          <strong>Automatische beoordelingsformule</strong>
          <p className="hint" style={{ margin: "0.2rem 0 0" }}>
            {summary?.active
              ? `Actief: ${summary.profile_name || "formule"}${summary.is_provisional ? " (voorlopig)" : ""}`
              : "Staat uit — wordt pas actief nadat beheer een formule en drempelwaarden instelt."}
          </p>
        </div>
        <button className="secondary" type="button" onClick={() => setOpen(true)}>
          Formule beheren
        </button>
      </div>
    );
  }

  if (!settings) return <p className="muted">Formule-instellingen laden…</p>;

  const weights = settings.weights || {};

  async function save(body) {
    setBusy(true);
    onError("");
    try {
      const payload = await api(`/api/clients/${client.id}/rating-settings`, {
        method: "PUT",
        body,
      });
      setSettings(payload);
      await onSaved();
    } catch (exc) {
      onError(exc.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="stack">
      <div className="row-actions" style={{ justifyContent: "space-between" }}>
        <h4 style={{ margin: 0 }}>Beoordelingsformule per klant</h4>
        <button className="secondary" type="button" onClick={() => setOpen(false)}>
          Inklappen
        </button>
      </div>
      <p className="hint">{settings.comparison_disclaimer}</p>
      {(settings.activation_blockers || []).length ? (
        <p className="banner">
          Nog nodig vóór activeren: {(settings.activation_blockers || []).join(" ")}
        </p>
      ) : (
        <p className="banner">Drempelwaarden en formule zijn compleet en kunnen geactiveerd worden.</p>
      )}
      <div className="row-actions wrap">
        {(settings.catalog || []).map((item) => (
          <button
            key={item.key}
            className="secondary"
            type="button"
            disabled={busy}
            onClick={() => save({ load_template: item.key, formula_key: item.key })}
          >
            Sjabloon laden: {item.name}
          </button>
        ))}
      </div>
      <label>
        Naam formule
        <input
          value={settings.profile_name || ""}
          onChange={(e) => setSettings({ ...settings, profile_name: e.target.value })}
        />
      </label>
      {settings.formula_key === "redrock_excel" ? (
        <div className="filters-row">
          {[
            ["instagram_views", "Instagram weergaven-norm"],
            ["linkedin_views", "LinkedIn weergaven-norm"],
            ["linkedin_clicks", "LinkedIn klikken-norm"],
            ["good_ratio", "Goed vanaf (deel van de mediaan)"],
            ["average_ratio", "Slecht onder (deel van de mediaan)"],
          ].map(([key, label]) => (
            <label key={key}>
              {label}
              <input
                type="number"
                step="0.01"
                value={settings.redrock?.[key] ?? ""}
                onChange={(event) =>
                  setSettings({
                    ...settings,
                    redrock: { ...settings.redrock, [key]: event.target.value },
                  })
                }
              />
            </label>
          ))}
        </div>
      ) : null}
      <label>
        Delen door
        <select
          value={settings.denominator_metric || "reach"}
          onChange={(e) => setSettings({ ...settings, denominator_metric: e.target.value })}
        >
          <option value="reach">Bereik</option>
          <option value="views">Weergaven</option>
        </select>
      </label>
      <div className="filters-row">
        {[
          ["likes", "Weging likes"],
          ["comments", "Weging reacties"],
          ["shares", "Weging gedeeld"],
          ["saves", "Weging opgeslagen"],
        ].map(([metric, label]) => (
          <label key={metric}>
            {label}
            <input
              type="number"
              step="0.1"
              value={weights[metric] ?? 0}
              onChange={(e) =>
                setSettings({
                  ...settings,
                  weights: { ...weights, [metric]: e.target.value },
                })
              }
            />
          </label>
        ))}
        <label>
          Goed vanaf (≥)
          <input
            type="number"
            step="0.1"
            value={settings.good_min ?? ""}
            onChange={(e) => setSettings({ ...settings, good_min: e.target.value })}
          />
        </label>
        <label>
          Gemiddeld vanaf (≥)
          <input
            type="number"
            step="0.1"
            value={settings.average_min ?? ""}
            onChange={(e) => setSettings({ ...settings, average_min: e.target.value })}
          />
        </label>
      </div>
      <div className="row-actions">
        <button
          className="primary"
          type="button"
          disabled={busy}
          onClick={() =>
            save({
              profile_name: settings.profile_name,
              formula_key: settings.formula_key,
              is_provisional: settings.formula_key !== "redrock_excel",
              weights: settings.weights,
              denominator_metric: settings.denominator_metric,
              good_min: settings.good_min,
              average_min: settings.average_min,
              min_age_hours: settings.min_age_hours,
              notes: settings.notes,
              redrock: settings.redrock,
              active: false,
            })
          }
        >
          Opslaan (blijft uit)
        </button>
        <button
          className="primary"
          type="button"
          disabled={busy || !settings.ready_to_activate}
          onClick={() =>
            save({
              profile_name: settings.profile_name,
              formula_key: settings.formula_key,
              is_provisional: settings.formula_key !== "redrock_excel",
              weights: settings.weights,
              denominator_metric: settings.denominator_metric,
              good_min: settings.good_min,
              average_min: settings.average_min,
              min_age_hours: settings.min_age_hours,
              notes: settings.notes,
              redrock: settings.redrock,
              active: true,
            })
          }
        >
          Opslaan &amp; aanzetten
        </button>
        <button
          className="secondary"
          type="button"
          disabled={busy || !settings.active}
          onClick={() => save({ active: false })}
        >
          Uitzetten
        </button>
      </div>
    </section>
  );
}
