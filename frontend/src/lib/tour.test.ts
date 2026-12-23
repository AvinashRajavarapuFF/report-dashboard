import { describe, expect, it } from "vitest";
import { TOURS, markSeen, placeCard, seen } from "./tour";

function memory() {
  const m = new Map<string, string>();
  return { getItem: (k: string) => m.get(k) ?? null, setItem: (k: string, v: string) => void m.set(k, v) };
}

describe("tour seen state", () => {
  it("is unseen at first and seen after Done", () => {
    const kv = memory();
    expect(seen("home", kv)).toBe(false);
    markSeen(["home"], kv);
    expect(seen("home", kv)).toBe(true);
    expect(seen("opr", kv)).toBe(false);
  });

  it("Skip marks every tour seen", () => {
    const kv = memory();
    markSeen(TOURS, kv);
    expect(TOURS.every((t) => seen(t, kv))).toBe(true);
  });

  it("shows the tour when storage is blocked", () => {
    expect(seen("home", null)).toBe(false);
    expect(() => markSeen(["home"], null)).not.toThrow();
  });
});

describe("placeCard", () => {
  const view = { width: 1200, height: 800 };
  const card = { width: 320, height: 150 };

  it("centres the card when there is no target", () => {
    expect(placeCard(null, card, view)).toEqual({ left: 440, top: 325 });
  });

  it("puts the card below the target when it fits", () => {
    const p = placeCard({ left: 100, top: 50, width: 200, height: 40 }, card, view);
    expect(p).toEqual({ left: 40, top: 102 });
  });

  it("puts the card above a target near the bottom", () => {
    const p = placeCard({ left: 1100, top: 700, width: 80, height: 40 }, card, view);
    expect(p.top).toBe(700 - 12 - 150);
    expect(p.left).toBe(1200 - 320 - 12); // kept inside the right edge
  });

  it("stays on screen for a target taller than the window", () => {
    const p = placeCard({ left: 0, top: 0, width: 1200, height: 2000 }, card, view);
    expect(p.top).toBeGreaterThanOrEqual(12);
    expect(p.top + card.height).toBeLessThanOrEqual(800 - 12);
  });
});
