import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { planningMonthOptions } from "./planningMonths.js";

describe("planningMonthOptions", () => {
  it("lists every month that has cards, including november", () => {
    const options = planningMonthOptions([
      { period_year: 2026, period_month: 10 },
      { period_year: 2026, period_month: 10 },
      { period_year: 2026, period_month: 9 },
      { period_year: 2026, period_month: 11 },
      { period_year: 2026, period_month: 11 },
      { period_year: null, period_month: null, page_name: "los" },
    ]);
    assert.deepEqual(
      options.map((item) => item.label),
      ["september 2026", "oktober 2026", "november 2026"],
    );
    assert.equal(options[2].count, 2);
  });
});
