import { useEffect, useMemo, useState } from "react";
import { api, API_URL } from "../api.js";
import {
  formatCount,
  formatMonthShort,
  monthBounds,
  numericMetric,
  postIso,
  postKind,
  postPlatform,
  weekBuckets,
} from "../postMetrics.js";

function isoDate(date) {
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
}

function rollingSpan(now = new Date()) {
  const end = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  const start = new Date(end);
  start.setMonth(start.getMonth() - 1);
  const days = Math.round((end.getTime() - start.getTime()) / 86400000);
  return { from: isoDate(start), to: isoDate(end), days };
}

function recentCalendarMonths(now = new Date(), count = 4) {
  const keys = [];
  for (let offset = count - 1; offset >= 0; offset -= 1) {
    const date = new Date(now.getFullYear(), now.getMonth() - offset, 1);
    keys.push(`${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}`);
  }
  return keys;
}

function formatNl(iso) {
  const match = String(iso || "").match(/^(\d{4})-(\d{2})-(\d{2})/);
  if (!match) return iso;
  const months = ["jan", "feb", "mrt", "apr", "mei", "jun", "jul", "aug", "sep", "okt", "nov", "dec"];
  return `${Number(match[3])} ${months[Number(match[2]) - 1]}`;
}

function isReel(post) {
  return /reel|video/i.test(postKind(post));
}

function captionOf(post) {
  return String(post.caption || post.cells?.Tekst || "").replace(/\s+/g, " ").trim();
}

/** Weighted engagement. Missing parts stay missing; views of 0 cannot be ranked. Capped at 100. */
export function interactionPercent(post) {
  const views = numericMetric(post, "views");
  const likes = numericMetric(post, "likes");
  const comments = numericMetric(post, "comments");
  const shares = numericMetric(post, "shares");
  const saves = numericMetric(post, "saves");
  if (views == null || views <= 0) return null;
  if ([likes, comments, shares, saves].some((value) => value == null)) return null;
  const raw = ((likes + 3 * (comments + shares + saves)) / views) * 100;
  return Math.min(100, raw);
}

function formatPercent(value) {
  return `${value.toLocaleString("nl-NL", { minimumFractionDigits: 1, maximumFractionDigits: 1 })}%`;
}

const FORMULA =
  "Interactiepercentage = ((likes + 3 × (reacties + shares + bewaringen)) ÷ weergaven) × 100, maximaal 100%. 2% is gemiddeld, 5% is goed, 10% of meer is uitmuntend.";

function WeekChart({ weeks, onPick }) {
  const width = 640;
  const height = 190;
  const padX = 28;
  const padY = 28;
  const max = Math.max(1, ...weeks.map((week) => week.reach || 0));
  const step = weeks.length > 1 ? (width - padX * 2) / (weeks.length - 1) : 0;
  const points = weeks.map((week, index) => ({
    ...week,
    x: padX + index * step,
    y: height - padY - (week.reach / max) * (height - padY * 2),
  }));
  const line = points.map((point) => `${point.x},${point.y}`).join(" ");
  return (
    <svg viewBox={`0 0 ${width} ${height}`} role="img" aria-label="Bereik per week">
      <polyline fill="none" stroke="#b87844" strokeWidth="3" points={line} />
      {points.map((point) => (
        <g key={point.from} style={{ cursor: "pointer" }} onClick={() => onPick(point)}>
          <circle cx={point.x} cy={point.y} r="5" fill="#b87844">
            <title>{`${point.label}: ${formatCount(point.reach)} bereik`}</title>
          </circle>
          <text x={point.x} y={point.y - 10} textAnchor="middle" fontSize="13" fontWeight="700" fill="currentColor">
            {formatCount(point.reach)}
          </text>
          <text x={point.x} y={height - 6} textAnchor="middle" fontSize="11" fill="currentColor" opacity="0.65">
            {point.label}
          </text>
        </g>
      ))}
    </svg>
  );
}

function TopCard({ post, place }) {
  const rate = interactionPercent(post);
  const [imageFailed, setImageFailed] = useState(false);
  const stats = [
    ["likes", "Likes", "♥"],
    ["comments", "Reacties", "💬"],
    ["shares", "Shares", "↗"],
    ["saves", "Bewaringen", "▣"],
    ["views", "Weergaven", "◉"],
  ];
  const cover = post.cover_url && !imageFailed ? `${API_URL}${post.cover_url}` : "";
  return (
    <article className="overview-top-card">
      <div className="overview-media">
        {cover ? (
          <img src={cover} alt="" onError={() => setImageFailed(true)} />
        ) : (
          <span>Voorbeeld niet beschikbaar</span>
        )}
        <b>#{place}</b>
      </div>
      <div className="overview-card-body">
        <strong>{rate == null ? "—" : formatPercent(rate)}</strong>
        <p>{captionOf(post) || "Geen caption"}</p>
        <div className="overview-stats">
          {stats.map(([key, label, icon]) => {
            const value = numericMetric(post, key);
            return (
              <span key={key} title={value == null ? `${label}: niet beschikbaar` : label}>
                <span aria-hidden="true">{icon}</span>
                <span className="sr-only">{label}</span>
                {value == null ? "—" : formatCount(value)}
              </span>
            );
          })}
        </div>
        {post.permalink ? (
          <a href={post.permalink} target="_blank" rel="noreferrer">Post bekijken</a>
        ) : null}
      </div>
    </article>
  );
}

export default function StartPage({ client, onOpenPosts, onMonth }) {
  const [posts, setPosts] = useState(null);
  const [error, setError] = useState("");
  const [periodKey, setPeriodKey] = useState("rolling");

  useEffect(() => {
    let cancelled = false;
    setPosts(null);
    setError("");
    setPeriodKey("rolling");
    api(`/api/clients/${client.id}/posts`)
      .then((payload) => {
        if (!cancelled) setPosts(payload?.posts || []);
      })
      .catch(() => {
        if (!cancelled) setError("De cijfers konden niet worden geladen.");
      });
    return () => {
      cancelled = true;
    };
  }, [client.id]);

  const calendarMonths = useMemo(() => recentCalendarMonths(), []);
  const rolling = rollingSpan();
  const bounds = periodKey === "rolling" ? rolling : monthBounds(periodKey);
  const inPeriod = (posts || []).filter((post) => {
    const iso = postIso(post);
    return iso && bounds.from && iso >= bounds.from && iso <= bounds.to;
  });
  const latestIso = (posts || []).map((post) => postIso(post)).filter(Boolean).sort().at(-1) || "";

  const reachValues = inPeriod.map((post) => numericMetric(post, "reach")).filter((value) => value != null);
  const interactionParts = inPeriod.map((post) => {
    const parts = ["likes", "comments", "shares", "saves"].map((name) => numericMetric(post, name));
    if (parts.every((value) => value == null)) return null;
    return parts.reduce((sum, value) => sum + (value || 0), 0);
  }).filter((value) => value != null);
  const interactionSum = interactionParts.reduce((sum, value) => sum + value, 0);

  function sumOf(name) {
    const values = inPeriod.map((post) => numericMetric(post, name)).filter((value) => value != null);
    return values.length ? formatCount(values.reduce((sum, value) => sum + value, 0)) : "—";
  }

  const channelRows = [...new Set(inPeriod.map(postPlatform).filter(Boolean))]
    .map((label) => {
      const known = inPeriod
        .filter((post) => postPlatform(post) === label)
        .map((post) => numericMetric(post, "reach"))
        .filter((value) => value != null);
      return { label, value: known.length ? known.reduce((sum, value) => sum + value, 0) : null };
    })
    .filter((row) => row.value != null);
  const maxChannel = Math.max(1, ...channelRows.map((row) => row.value));
  const weeks = weekBuckets(inPeriod, bounds.from, bounds.to).filter((week) => week.reach != null);
  const postCount = inPeriod.filter((post) => !isReel(post)).length;
  const reelCount = inPeriod.filter(isReel).length;

  function ranked(reel) {
    return inPeriod
      .filter((post) => isReel(post) === reel)
      .map((post) => ({ post, rate: interactionPercent(post) }))
      .filter((item) => item.rate != null)
      .sort((a, b) => b.rate - a.rate)
      .slice(0, 3)
      .map((item) => item.post);
  }

  const tiles = [
    ["Weergaven", sumOf("views")],
    ["Likes", sumOf("likes")],
    ["Reacties", sumOf("comments")],
    ["Shares", sumOf("shares")],
    ["Saves", sumOf("saves")],
    ["Klikken", sumOf("clicks")],
  ];

  return (
    <div className="overview-board">
      {error ? <p className="banner error">{error}</p> : null}
      {!posts && !error ? <p className="muted">Cijfers laden…</p> : null}
      {posts ? (
        <>
          <div className="overview-head">
            <div className="filter-chips" aria-label="Periode">
              <button type="button" className={periodKey === "rolling" ? "chip is-on" : "chip"} onClick={() => setPeriodKey("rolling")}>
                Afgelopen {rolling.days} dagen
              </button>
              {calendarMonths.map((key) => (
                <button
                  key={key}
                  type="button"
                  className={periodKey === key ? "chip is-on" : "chip"}
                  onClick={() => {
                    setPeriodKey(key);
                    onMonth?.(key);
                  }}
                >
                  {formatMonthShort(key)}
                </button>
              ))}
            </div>
            <strong>{formatNl(bounds.from)} – {formatNl(bounds.to)}</strong>
          </div>
          {!inPeriod.length && latestIso ? (
            <p className="hint">Geen eigen posts in deze dagen. De laatste post is {formatNl(latestIso)}.</p>
          ) : null}
          <div className="overview-primary">
            <div><span>Posts</span><strong>{formatCount(inPeriod.length)}</strong></div>
            <div><span>Bereik</span><strong>{reachValues.length ? formatCount(reachValues.reduce((a, b) => a + b, 0)) : "—"}</strong></div>
            <div><span>Interacties</span><strong>{interactionParts.length ? formatCount(interactionSum) : "—"}</strong></div>
            <div><span>Gem. interacties</span><strong>{interactionParts.length ? formatCount(Math.round(interactionSum / interactionParts.length)) : "—"}</strong></div>
          </div>
          <div className="overview-secondary">
            {tiles.map(([label, value]) => (
              <div key={label}><span>{label}</span><strong>{value}</strong></div>
            ))}
          </div>
          <div className="overview-charts">
            <section className="card overview-chart">
              <h3>Bereik per week</h3>
              {weeks.length ? (
                <WeekChart weeks={weeks} onPick={(week) => onOpenPosts?.({ platform: "", from: week.from, to: week.to, q: "" })} />
              ) : (
                <p className="hint">Geen bereik in deze periode.</p>
              )}
            </section>
            <div className="overview-side">
              <section className="card overview-chart">
                <h3>Bereik per kanaal</h3>
                {channelRows.length ? channelRows.map((row) => (
                  <button key={row.label} type="button" className="overview-bar" onClick={() => onOpenPosts?.({ platform: row.label, from: bounds.from, to: bounds.to, q: "" })}>
                    <span>{row.label}</span>
                    <span className="overview-track"><span style={{ width: `${(row.value / maxChannel) * 100}%` }} /></span>
                    <strong>{formatCount(row.value)}</strong>
                  </button>
                )) : <p className="hint">Geen bereik in deze periode.</p>}
              </section>
              {postCount || reelCount ? (
                <section className="card overview-chart">
                  <h3>Contentsoorten</h3>
                  {postCount ? <p>Posts en carrousels <strong>{formatCount(postCount)}</strong></p> : null}
                  {reelCount ? <p>Reels en video&apos;s <strong>{formatCount(reelCount)}</strong></p> : null}
                </section>
              ) : null}
            </div>
          </div>
          {[{ title: "Top 3 posts", rows: ranked(false) }, { title: "Top 3 reels", rows: ranked(true) }].map((group) => (
            group.rows.length ? (
              <section key={group.title} className="overview-rank">
                <h3>
                  {group.title}
                  <span>Op interactiepercentage</span>
                  <button type="button" className="overview-info" title={FORMULA} aria-label={FORMULA}>i</button>
                </h3>
                <div>
                  {group.rows.map((post, index) => (
                    <TopCard key={post.id} post={post} place={index + 1} />
                  ))}
                </div>
              </section>
            ) : null
          ))}
        </>
      ) : null}
    </div>
  );
}
