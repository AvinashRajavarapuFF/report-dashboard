// First-run tours: which ones the user has seen (localStorage) and where the tip card goes next to its target.

export const TOURS = ["home", "opr"] as const;
export type TourName = (typeof TOURS)[number];

const key = (name: TourName) => `tour:v1:${name}`;

type KV = Pick<Storage, "getItem" | "setItem">;

function store(): KV | null {
  try {
    return window.localStorage;
  } catch {
    return null; // storage blocked: show the tour each time rather than fail
  }
}

export function seen(name: TourName, kv: KV | null = store()): boolean {
  return kv?.getItem(key(name)) === "done";
}

/** Next/Done marks this tour seen; Skip marks every tour seen (the user does not want tips). */
export function markSeen(names: readonly TourName[], kv: KV | null = store()): void {
  for (const n of names) kv?.setItem(key(n), "done");
}

export interface Box {
  left: number;
  top: number;
  width: number;
  height: number;
}

/** Card position: below the target if it fits, else above, else centred; always inside the viewport. */
export function placeCard(
  target: Box | null,
  card: { width: number; height: number },
  view: { width: number; height: number },
  gap = 12,
): { left: number; top: number } {
  const margin = 12;
  const clampX = (x: number) => Math.max(margin, Math.min(x, view.width - card.width - margin));
  const clampY = (y: number) => Math.max(margin, Math.min(y, view.height - card.height - margin));
  if (!target) return { left: clampX((view.width - card.width) / 2), top: clampY((view.height - card.height) / 2) };
  const left = clampX(target.left + target.width / 2 - card.width / 2);
  const below = target.top + target.height + gap;
  if (below + card.height <= view.height - margin) return { left, top: below };
  const above = target.top - gap - card.height;
  if (above >= margin) return { left, top: above };
  return { left, top: clampY(target.top + target.height / 2 - card.height / 2) };
}
