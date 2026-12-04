import { useEffect, useState } from "react";
import { api, API_URL } from "../api.js";
import { BarChart } from "../components/SimpleCharts.jsx";
import { formatCount, interactionPhrase, monthBounds, numericMetric, postInteractions, postIso, postKind, postPlatform, reachPhrase } from "../postMetrics.js";

const DUTCH_MONTHS = [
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

function formatMonthNl(year, month) {
  if (!year || !month) return "";
  const m = DUTCH_MONTHS[Number(month) - 1] || String(month);
  return `${m} ${year}`;
}

export default function PerformancePage({
  client,
  onOpenLogs,
  onOpenFeed,
  onOpenPost,
  onOpenCompetitors,
  onOpenConnect,
  onSynced,
  onOpenFiltered,
  selection: controlledSelection,
  onSelectionChange,
}) {
  const [instagram, setInstagram] = useState(true);
  const [facebook, setFacebook] = useState(true);
  const [monthsSpan, setMonthsSpan] = useState(1);
  const [internalSelection, setInternalSelection] = useState("");
  const [payload, setPayload] = useState(null);
  const [error, setError] = useState("");
  const [adminError, setAdminError] = useState("");
  const [notice, setNotice] = useState("");
  const [refreshing, setRefreshing] = useState(false);
  const [allPosts, setAllPosts] = useState([]);

  const selection =
    controlledSelection !== undefined && controlledSelection !== null
      ? controlledSelection
      : internalSelection;

  function setSelection(next) {
    if (onSelectionChange) onSelectionChange(next);
    else setInternalSelection(next);
  }

  const openPost = onOpenPost || onOpenLogs || onOpenFeed;

  const platforms = [
    ...(instagram ? ["instagram"] : []),
    ...(facebook ? ["facebook"] : []),
  ];
  const platformsKey = platforms.join(",");

  useEffect(() => {
    setPayload(null);
    setError("");
    setAdminError("");
    setNotice("");
    if (controlledSelection === undefined) setInternalSelection("");
  }, [client.id]);

  useEffect(() => {
    let cancelled = false;
    const targetClientId = client.id;
    setError("");
    setAdminError("");
    setPayload(null);

    if (!platforms.length) {
      setPayload({
        client_id: targetClientId,
        months: [],
        sections: [],
        empty_message: "Kies minimaal één kanaal (Instagram of Facebook) om resultaten te bekijken.",
        post_count: 0,
      });
      return undefined;
    }

    const params = new URLSearchParams();
    params.set("platforms", platformsKey);
    params.set("months_span", String(monthsSpan));
    if (selection) {
      params.set("year", selection.split("-")[0]);
      params.set("month", selection.split("-")[1]);
    }

    api(`/api/clients/${targetClientId}/performance?${params}`)
      .then((data) => {
        if (cancelled) return;
        if (data?.client_id != null && Number(data.client_id) !== Number(targetClientId)) {
          return;
        }
        setPayload(data);
        if (!selection && data.selected) {
          const next = `${data.selected.year}-${String(data.selected.month).padStart(2, "0")}`;
          setSelection(next);
        }
      })
      .catch((exc) => {
        if (cancelled) return;
        setError("De resultaten konden niet worden geladen.");
        setAdminError(exc.message || "");
      });

    return () => {
      cancelled = true;
    };
  }, [client.id, selection, platformsKey, monthsSpan]);

  useEffect(() => {
    let cancelled = false;
    api(`/api/clients/${client.id}/posts`)
      .then((data) => {
        if (!cancelled) setAllPosts(data?.posts || []);
      })
      .catch(() => {
        if (!cancelled) setAllPosts([]);
      });
    return () => {
      cancelled = true;
    };
  }, [client.id, payload]);

  async function refreshFigures() {
    const targetClientId = client.id;
    setRefreshing(true);
    setError("");
    setAdminError("");
    setNotice("");
    try {
      await api(`/api/clients/${targetClientId}/posts/fetch`, { method: "POST", body: {} });
      setNotice("Cijfers zijn bijgewerkt vanuit Facebook en Instagram.");
      await onSynced?.();
      const params = new URLSearchParams({
        platforms: platformsKey,
        months_span: String(monthsSpan),
      });
      if (selection) {
        params.set("year", selection.split("-")[0]);
        params.set("month", selection.split("-")[1]);
      }
      const nextPayload = await api(`/api/clients/${targetClientId}/performance?${params}`);
      if (nextPayload?.client_id == null || Number(nextPayload.client_id) === Number(targetClientId)) {
        setPayload(nextPayload);
      }
    } catch (exc) {
      setError("Het bijwerken van de cijfers is nu niet gelukt.");
      setAdminError(exc.message || "");
    } finally {
      setRefreshing(false);
    }
  }

  return (
    <div className="stack">
      {error ? (
        <div className="stack">
          <p className="banner error">{error}</p>
          {adminError ? (
            <details>
              <summary className="hint" style={{ cursor: "pointer" }}>
                Technische foutdetails              </summary>
              <pre className="hint" style={{ whiteSpace: "pre-wrap" }}>
                {adminError}
              </pre>
            </details>
          ) : null}
        </div>
      ) : null}

      {!payload && !error ? <p className="muted">Resultaten van {client.name} laden…</p> : null}

      {payload && payload.empty_message && !payload.months?.length ? (
        <div className="card stack" style={{ gap: "0.6rem" }}>
          <strong>Nog geen resultaten om te tonen voor {client.name}</strong>
          <p style={{ margin: 0 }}>
            {!platforms.length
              ? payload.empty_message
              : client.connected
                ? `Er zijn nog geen Instagram- of Facebook-berichten opgehaald voor ${client.name}. Gebruik de knop bovenaan om eerst berichten op te halen.`
                : `Facebook en Instagram zijn nog niet gekoppeld voor ${client.name}, en er staan nog geen berichten klaar.`}
          </p>
          {!client.connected && onOpenConnect ? (
            <div className="row-actions">
              <button className="primary" type="button" onClick={onOpenConnect}>
                Accounts koppelen
              </button>
            </div>
          ) : null}
        </div>
      ) : null}

      {payload && payload.months?.length ? (
        <>
          <div className="filters">
            <label>
              Eindmaand
              <select value={selection} onChange={(event) => setSelection(event.target.value)}>
                {(payload.months || []).map((item) => {
                  const nlLabel = formatMonthNl(item.year, item.month) || item.label;
                  return (
                    <option
                      key={`${item.year}-${item.month}`}
                      value={`${item.year}-${String(item.month).padStart(2, "0")}`}
                    >
                      {item.count > 0
                        ? `${nlLabel} (${item.count} ${item.count === 1 ? "bericht" : "berichten"})`
                        : `${nlLabel} (geen berichten)`}
                    </option>
                  );
                })}
              </select>
            </label>
            <label>
              Periode
              <select
                value={String(monthsSpan)}
                onChange={(e) => setMonthsSpan(Number(e.target.value))}
              >
                {(payload.span_options || [1, 2, 3, 4, 5, 6]).map((n) => (
                  <option key={n} value={n}>
                    {n === 1 ? "1 maand" : `${n} maanden`}
                  </option>
                ))}
              </select>
            </label>
            <div>
              <span className="sidebar-title">Kanalen</span>
              <div className="filter-chips">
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
              </div>
            </div>
            <div className="row-actions" style={{ alignItems: "end" }}>
              <button
                className="secondary"
                type="button"
                disabled={!payload.refresh_available || refreshing}
                onClick={refreshFigures}
              >
                {refreshing ? "Cijfers bijwerken…" : "Cijfers vernieuwen"}
              </button>
            </div>
          </div>

          {payload.post_count === 0 ? (
            <p className="banner">
              Geen posts in{" "}
              <strong>
                {payload.selected
                  ? formatMonthNl(payload.selected.year, payload.selected.month)
                  : "deze periode"}
              </strong>
              . Kies een andere maand.
            </p>
          ) : (
            <p className="hint">{payload.post_count} posts in deze periode.</p>
          )}

          {notice ? <p className="banner">{notice}</p> : null}

          {(payload.sections || []).length || allPosts.length ? (
            <ResultsCharts
              posts={allPosts}
              selection={selection || (payload.selected ? `${payload.selected.year}-${String(payload.selected.month).padStart(2, "0")}` : "")}
              monthsSpan={monthsSpan}
              instagram={instagram}
              facebook={facebook}
              onOpenPost={openPost}
              onOpenFiltered={onOpenFiltered}
            />
          ) : null}
        </>
      ) : null}
    </div>
  );
}

function spanBounds(yyyyMm, span) {
  const end = monthBounds(yyyyMm);
  if (!end.from || span <= 1) return end;
  const [y, m] = yyyyMm.split("-").map(Number);
  const start = new Date(y, m - span, 1);
  const from = `${start.getFullYear()}-${String(start.getMonth() + 1).padStart(2, "0")}-01`;
  return { from, to: end.to };
}

function averageOf(rows) {
  const values = rows.map(postInteractions).filter((value) => value != null);
  if (!values.length) return null;
  return values.reduce((sum, value) => sum + value, 0) / values.length;
}

function channelAllowed(label, instagram, facebook) {
  const name = label.toLowerCase();
  if (name.includes("instagram")) return instagram;
  if (name.includes("facebook")) return facebook;
  return true;
}

function ResultsCharts({ posts, selection, monthsSpan, instagram, facebook, onOpenPost, onOpenFiltered }) {
  const bounds = spanBounds(selection, monthsSpan);
  const inPeriod = (posts || []).filter((post) => {
    const iso = postIso(post);
    const label = postPlatform(post);
    if (!iso || !bounds.from || iso < bounds.from || iso > bounds.to) return false;
    return channelAllowed(label, instagram, facebook);
  });
  const channels = [...new Set(inPeriod.map(postPlatform).filter(Boolean))];
  const kinds = [...new Set(inPeriod.map(postKind).filter(Boolean))];
  const [rankOn, setRankOn] = useState("interactions");
  const scoreOf = (post) => (rankOn === "reach" ? numericMetric(post, "reach") : postInteractions(post));
  const kindGroups = kinds
    .map((kind) => ({
      kind,
      posts: inPeriod
        .filter((post) => postKind(post) === kind && scoreOf(post) != null)
        .sort((a, b) => scoreOf(b) - scoreOf(a))
        .slice(0, 3),
    }))
    .filter((group) => group.posts.length);

  const reachValues = inPeriod.map((post) => numericMetric(post, "reach")).filter((value) => value != null);
  const interactionValues = inPeriod.map(postInteractions).filter((value) => value != null);
  const platformName = channels.length === 1 ? channels[0] : "posts";
  const countLabel = inPeriod.length === 1 ? `1 ${platformName}-post` : `${inPeriod.length} posts`;

  function openChannel(row) {
    onOpenFiltered?.({ platform: row.label, from: bounds.from, to: bounds.to, q: "" });
  }

  function openKind(row) {
    onOpenFiltered?.({ platform: "", contentSoort: row.kind || row.label, from: bounds.from, to: bounds.to, q: "" });
  }

  if (inPeriod.length <= 1) {
    const post = inPeriod[0];
    return (
      <div className="stack">
        <section className="card stack">
          <strong>{countLabel}</strong>
          <p style={{ margin: 0 }}>{reachPhrase(reachValues)}</p>
          <p style={{ margin: 0 }}>{interactionPhrase(interactionValues)}</p>
          {post ? (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Post</th>
                    <th>Kanaal</th>
                    <th>Interacties</th>
                    <th>Bereik</th>
                    <th></th>
                  </tr>
                </thead>
                <tbody>
                  <tr>
                    <td className="cell-clip">{post.caption || post.cells?.Tekst || post.permalink || "—"}</td>
                    <td>{postPlatform(post) || "–"}</td>
                    <td>{interactionPhrase(postInteractions(post) == null ? [] : [postInteractions(post)])}</td>
                    <td>{reachPhrase(numericMetric(post, "reach") == null ? [] : [numericMetric(post, "reach")])}</td>
                    <td>
                      <button className="secondary" type="button" onClick={() => onOpenPost?.(post.id, post)}>
                        Bekijk post
                      </button>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
          ) : (
            <p className="hint">Geen posts in deze periode.</p>
          )}
        </section>
      </div>
    );
  }

  const showChannels = channels.length > 1;
  const showKinds = kinds.length > 1;

  return (
    <div className="stack">
      {false && (showChannels || showKinds) ? (
      <div className="chart-grid">
        {showChannels ? (
        <BarChart
          title="Kanalen"
          hint="Gemiddelde interacties per post. Klik een balk voor die posts."
          rows={channels.map((label) => ({
            label,
            value: averageOf(inPeriod.filter((post) => postPlatform(post) === label)),
          }))}
          onPick={openChannel}
        />
        ) : null}
        {showKinds ? (
        <BarChart
          title="Soorten posts"
          hint="Gemiddelde interacties per post. Klik een balk voor die posts."
          rows={kinds.map((label) => ({
            label: /^image$/i.test(label) ? "Afbeelding" : /^video$/i.test(label) ? "Video" : label,
            kind: label,
            value: averageOf(inPeriod.filter((post) => postKind(post) === label)),
          }))}
          onPick={openKind}
        />
        ) : null}
      </div>
      ) : null}
      {false ? <section className="card stack">
        <div className="row-actions" style={{ justifyContent: "space-between" }}>
          <h3 style={{ margin: 0 }}>Best presterende posts</h3>
          <label>
            Rangschikking
            <select value={rankOn} onChange={(event) => setRankOn(event.target.value)}>
              <option value="interactions">Interacties</option>
              <option value="reach">Bereik</option>
            </select>
          </label>
        </div>
        {kindGroups.map((group) => (
          <div key={group.kind} className="stack">
            <strong>Top {group.posts.length} · {group.kind}</strong>
            <p className="hint">Gesorteerd op {rankOn === "reach" ? "bereik" : "interacties"}.</p>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th></th>
                    <th>Post</th>
                    <th>Interacties</th>
                    <th>Bereik</th>
                    <th></th>
                  </tr>
                </thead>
                <tbody>
                  {group.posts.map((post) => (
                    <tr key={post.id}>
                      <td>{post.cover_url ? <img className="post-thumb" src={`${API_URL}${post.cover_url}`} alt="" /> : "—"}</td>
                      <td className="cell-clip">{post.caption || post.cells?.Tekst || "—"}</td>
                      <td>{interactionPhrase(postInteractions(post) == null ? [] : [postInteractions(post)])}</td>
                      <td>{reachPhrase(numericMetric(post, "reach") == null ? [] : [numericMetric(post, "reach")])}</td>
                      <td>{post.permalink ? <a href={post.permalink} target="_blank" rel="noreferrer">Post bekijken</a> : "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        ))}
      </section> : null}
    </div>
  );
}
