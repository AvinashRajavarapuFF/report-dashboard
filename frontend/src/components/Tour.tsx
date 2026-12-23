// Teaching overlay: dims the page, highlights one element per step, and explains it in a short card.
// Skip closes it for good (all tours); Next goes on; Done on the last step.
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { type Box, type TourName, TOURS, markSeen, placeCard } from "../lib/tour";

export interface TourStep {
  /** Where the element is on screen now; null or missing = a centred card with no highlight. */
  rect?: () => Box | null;
  title?: string;
  text: string;
}

/** Box of an element of this page, found by selector. */
export function rectOf(selector: string): () => Box | null {
  return () => {
    const el = document.querySelector(selector);
    if (!el) return null;
    const r = el.getBoundingClientRect();
    return r.width && r.height ? { left: r.left, top: r.top, width: r.width, height: r.height } : null;
  };
}

/** Box of an element inside a same-origin iframe, in this page's coordinates. */
export function rectInFrame(frame: () => HTMLIFrameElement | null, find: (doc: Document) => Element | null) {
  return (): Box | null => {
    const f = frame();
    const doc = f?.contentDocument;
    const el = doc ? find(doc) : null;
    if (!f || !el) return null;
    const o = f.getBoundingClientRect();
    const r = el.getBoundingClientRect();
    return r.width && r.height ? { left: o.left + r.left, top: o.top + r.top, width: r.width, height: r.height } : null;
  };
}

const PAD = 6;
const CARD_W = 320;

export function Tour({ name, steps, onClose }: { name: TourName; steps: TourStep[]; onClose: () => void }) {
  // Steps whose element is not on the page (e.g. no PDF link) are left out.
  const [live] = useState(() => steps.filter((s) => !s.rect || s.rect() !== null));
  const [i, setI] = useState(0);
  const [box, setBox] = useState<Box | null>(null);
  const [cardH, setCardH] = useState(160);
  const cardRef = useRef<HTMLDivElement>(null);
  const nextRef = useRef<HTMLButtonElement>(null);
  const step = live[i];
  const last = i === live.length - 1;

  const measure = useCallback(() => setBox(step?.rect ? step.rect() : null), [step]);

  useLayoutEffect(() => {
    measure();
    nextRef.current?.focus();
  }, [measure]);

  useLayoutEffect(() => {
    if (cardRef.current) setCardH(cardRef.current.offsetHeight);
  }, [i, box]);

  useEffect(() => {
    window.addEventListener("resize", measure);
    window.addEventListener("scroll", measure, true);
    return () => {
      window.removeEventListener("resize", measure);
      window.removeEventListener("scroll", measure, true);
    };
  }, [measure]);

  const finish = useCallback(
    (skipped: boolean) => {
      markSeen(skipped ? TOURS : [name]);
      onClose();
    },
    [name, onClose],
  );
  const next = useCallback(() => (last ? finish(false) : setI((n) => n + 1)), [last, finish]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") finish(true);
      else if (e.key === "ArrowRight") next();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [finish, next]);

  if (!step) return null;
  const hole = box && {
    left: box.left - PAD,
    top: box.top - PAD,
    width: box.width + PAD * 2,
    height: box.height + PAD * 2,
  };
  const pos = placeCard(hole, { width: CARD_W, height: cardH }, { width: window.innerWidth, height: window.innerHeight });

  return (
    <div className="fixed inset-0 z-50" role="dialog" aria-modal="true" aria-labelledby="tour-text">
      {/* catches clicks so the page underneath is not used by mistake */}
      <div className="absolute inset-0" style={{ background: hole ? "transparent" : "rgba(0,0,0,0.55)" }} />
      {hole && (
        <div
          aria-hidden
          className="pointer-events-none absolute rounded-[10px] transition-all duration-200"
          style={{ ...hole, boxShadow: "0 0 0 9999px rgba(0,0,0,0.55)", outline: "2px solid #338ced" }}
        />
      )}
      <div
        ref={cardRef}
        className="card absolute p-4 shadow-xl"
        style={{ left: pos.left, top: pos.top, width: CARD_W }}
      >
        {step.title && <h2 className="mb-1 text-base font-semibold">{step.title}</h2>}
        <p id="tour-text" className="text-sm leading-relaxed">
          {step.text}
        </p>
        <div className="mt-4 flex items-center gap-2">
          <span className="muted mr-auto text-xs" aria-live="polite">
            {i + 1} of {live.length}
          </span>
          <button className="btn" onClick={() => finish(true)}>
            Skip
          </button>
          <button ref={nextRef} className="btn btn-primary" onClick={next}>
            {last ? "Done" : "Next"}
          </button>
        </div>
      </div>
    </div>
  );
}
