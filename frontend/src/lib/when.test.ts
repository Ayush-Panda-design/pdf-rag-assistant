import { describe, expect, it } from "vitest";

import { when } from "./when";

describe("when", () => {
  const now = new Date(2026, 2, 12, 9, 0);
  const at = (...date: [number, number, number, number, number]) => when(new Date(...date).toISOString(), now);

  it("says it the way people do", () => {
    expect(at(2026, 2, 12, 0, 5)).toMatch(/^today, /);
    expect(at(2026, 2, 11, 23, 55)).toMatch(/^yesterday, /);
    expect(at(2026, 2, 10, 12, 0)).not.toMatch(/2026|day/);
    expect(at(2025, 11, 31, 12, 0)).toMatch(/2025/);
  });
});
