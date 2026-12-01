import { useEffect, useMemo, useState } from "react";
import { api } from "../api.js";
import { BarChart, LineChart, StatStrip } from "../components/SimpleCharts.jsx";
import {
  formatCount,
  formatMonthShort,
  interactionPhrase,
  monthBounds,
  monthKey,
  numericMetric,
  postInteractions,
  postIso,
  postPlatform,
  reachPhrase,
  weekBuckets,
} from "../postMetrics.js";

export default function StartPage({ client, onOpenPosts, onMonth }) {
  const [posts, setPosts] = useState(null);
  const [error, setError] = useState("");
  const [month, setMonth] = useState("");

  useEffect(() => {
    let cancelled = false;
    setPosts(null);
    setError("");
    api(`/api/clients/${client.id}/posts`)
      .then((payload) => {
        if (cancelled) return;
        const rows = payload?.posts || [];
        setPosts(rows);
        const months = [...new Set(rows.map((post) => monthKey(postIso(post))).filter(Boolean))].sort();
        setMonth(months.at(-1) || "");
        onMonth?.(months.at(-1) || "");
      })
      .catch(() => {
        if (!cancelled) setError("De cijfers konden niet worden geladen.");
      });
    return () => {
      cancelled = true;
    };
  }, [client.id]);

  const months = useMemo(() => {
    if (!posts) return [];
    return [...new Set(posts.map((post) => monthKey(postIso(post))).filter(Boolean))].sort();
  }, [posts]);

  const bounds = monthBounds(month);
  const inPeriod = (posts || []).filter((post) => {
    const iso = postIso(post);
    const platform = postPlatform(post).toLowerCase();
    return iso && bounds.from && iso >= bounds.from && iso <= bounds.to && !platform.includes("linkedin");
  });

  const reachValues = inPeriod.map((post) => numericMetric(post, "reach")).filter((value) => value != null);
  const interactionValues = inPeriod.map(postInteractions).filter((value) => value != null);
  const interactionSum = interactionValues.reduce((sum, value) => sum + value, 0);
  const channels = [...new Set(inPeriod.map(postPlatform).filter(Boolean))];
  const knownWeeks = weekBuckets(inPeriod, bounds.from, bounds.to).filter((week) => week.reach != null);
  const coverage = reachValues.length < inPeriod.length
    ? `Cijfers van ${reachValues.length} van ${inPeriod.length} posts`
    : "";

  function openChannel(row) {
    onOpenPosts?.({ platform: row.label, from: bounds.from, to: bounds.to, q: "" });
  }

  function openWeek(point) {
    onOpenPosts?.({ platform: "", from: point.from, to: point.to, q: "" });
  }

  return (
    <div className="stack">
      {error ? <p className="banner error">{error}</p> : null}
      {!posts && !error ? <p className="muted">Cijfers van {client.name} laden…</p> : null}
      {posts ? (
        <>
          <div className="filter-chips" aria-label="Periode">
            {months.length ? (
              months.slice(-4).map((key) => (
                <button
                  key={key}
                  type="button"
                  className={key === month ? "chip is-on" : "chip"}
                  onClick={() => {
                    setMonth(key);
                    onMonth?.(key);
                  }}
                >
                  {formatMonthShort(key)}
                </button>
              ))
            ) : (
              <span className="hint">Nog geen posts voor {client.name}.</span>
            )}
          </div>
          <StatStrip
            items={[
              { label: "Posts", value: formatCount(inPeriod.length) },
              { label: "Bereik", value: reachPhrase(reachValues) },
              { label: "Interacties", value: interactionPhrase(interactionValues) },
              {
                label: "Gemiddelde interacties per post",
                value: interactionValues.length ? interactionPhrase([interactionSum / interactionValues.length]) : "– interacties",
              },
            ]}
          />
          {coverage ? <p className="hint">{coverage}</p> : null}
          <div className="chart-grid">
            {knownWeeks.length >= 2 ? (
              <LineChart
                title="Bereik per week"
                hint="Totaal bereikte accounts per week, opgeteld per post."
                points={knownWeeks.map((week) => ({ ...week, value: week.reach }))}
                onPick={openWeek}
              />
            ) : knownWeeks.length === 1 ? (
              <section className="card chart-card">
                <h3>Bereik per week</h3>
                <p>
                  <strong>{knownWeeks[0].label}</strong>
                  <span className="hint"> {reachPhrase([knownWeeks[0].reach])}</span>
                </p>
              </section>
            ) : (
              <section className="card chart-card">
                <h3>Bereik per week</h3>
                <p className="hint">Nog geen bereikcijfers</p>
              </section>
            )}
            {channels.length > 1 ? (
            <BarChart
              title="Bereik per kanaal"
              hint="Totaal bereikte accounts, opgeteld per post. Klik een kanaal om die posts te openen."
              rows={channels.map((label) => {
                const rows = inPeriod.filter((post) => postPlatform(post) === label);
                const known = rows.map((post) => numericMetric(post, "reach")).filter((value) => value != null);
                return { label, value: known.length ? known.reduce((a, b) => a + b, 0) : null };
              })}
              onPick={openChannel}
            />
            ) : null}
          </div>
        </>
      ) : null}
    </div>
  );
}
