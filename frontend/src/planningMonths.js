const MONTHS = [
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

/** Months that already have imported cards. A page only becomes a month when its name is exactly that month. */
export function planningMonthOptions(items) {
  const counts = new Map();
  for (const item of items || []) {
    const year = Number(item?.period_year);
    const month = Number(item?.period_month);
    if (!year || month < 1 || month > 12) continue;
    const key = `${year}-${String(month).padStart(2, "0")}`;
    const current = counts.get(key) || { key, year, month, count: 0 };
    current.count += 1;
    counts.set(key, current);
  }
  return [...counts.values()]
    .sort((a, b) => (a.year - b.year) || (a.month - b.month))
    .map((item) => ({
      ...item,
      label: `${MONTHS[item.month - 1]} ${item.year}`,
    }));
}
