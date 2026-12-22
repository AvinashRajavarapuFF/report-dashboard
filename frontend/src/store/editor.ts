// Working copy of the open dashboard. Every edit is an immer produce with patches:
// structural sharing keeps memoization cheap, and inverse patches give undo/redo.
import { type Draft, type Patch, applyPatches, enablePatches, produceWithPatches } from "immer";
import { create } from "zustand";
import type {
  Cell,
  DashboardDetail,
  Metric,
  NarrativeBasis,
  ReportSpec,
  ValidationErr,
  Widget,
} from "../api/types";

enablePatches();

export type SaveState = "saved" | "dirty" | "saving" | "error" | "conflict" | "invalid";

interface Entry {
  redo: Patch[];
  undo: Patch[];
  key?: string;
  at: number;
}

const MAX_HISTORY = 200;
const COALESCE_MS = 600;

export interface EditorState {
  id: string | null;
  version: number;
  spec: ReportSpec | null;
  title: string;
  basis: NarrativeBasis | null;
  past: Entry[];
  future: Entry[];
  /** Increments on every local change; autosave compares it to the last saved seq. */
  seq: number;
  savedSeq: number;
  /** Increments only when the spec changes (title/basis-only saves do not resend the spec). */
  specSeq: number;
  savedSpecSeq: number;
  pendingTitle: boolean;
  pendingBasis: boolean;
  saveState: SaveState;
  saveError: string | null;
  errors: ValidationErr[];
  conflictVersion: number | null;
  advanced: boolean;

  load(d: DashboardDetail): void;
  edit(recipe: (draft: Draft<ReportSpec>) => void, coalesceKey?: string): void;
  undo(): void;
  redo(): void;
  setCell(dsId: string, row: number, colId: string, value: Cell): void;
  setParam(id: string, value: number): void;
  setWidget(id: string, partial: Partial<Widget>): void;
  setMetric(id: string, partial: Partial<Metric>): void;
  setColumnFormula(dsId: string, colId: string, formula: string): void;
  addRow(dsId: string): void;
  deleteRow(dsId: string, row: number): void;
  setTitle(title: string): void;
  setBasis(basis: NarrativeBasis): void;
  setAdvanced(on: boolean): void;
  /** Server produced a new spec (narrative refresh / restore): replace without an undo entry. */
  replaceFromServer(spec: ReportSpec, version: number, basis?: NarrativeBasis | null): void;

  markSaving(): void;
  markSaved(version: number, sentSeq: number, sentSpecSeq: number, sentTitle: boolean, sentBasis: boolean): void;
  markConflict(currentVersion: number): void;
  markInvalid(errors: ValidationErr[]): void;
  markError(message: string): void;
  keepMine(): void;
}

const initial = {
  id: null,
  version: 0,
  spec: null,
  title: "",
  basis: null,
  past: [],
  future: [],
  seq: 0,
  savedSeq: 0,
  specSeq: 0,
  savedSpecSeq: 0,
  pendingTitle: false,
  pendingBasis: false,
  saveState: "saved" as SaveState,
  saveError: null,
  errors: [],
  conflictVersion: null,
};

export const useEditor = create<EditorState>()((set, get) => {
  const dirtyState = (s: EditorState, specChanged = true) => ({
    seq: s.seq + 1,
    specSeq: specChanged ? s.specSeq + 1 : s.specSeq,
    saveState: "dirty" as SaveState,
    errors: [],
  });

  return {
    ...initial,
    advanced: false,

    load(d) {
      set({
        ...initial,
        id: d.id,
        version: d.version,
        spec: d.spec,
        title: d.title,
        basis: d.narrative_basis,
      });
    },

    edit(recipe, coalesceKey) {
      const s = get();
      if (!s.spec) return;
      const [next, redo, undo] = produceWithPatches(s.spec, recipe);
      if (!redo.length) return;
      const now = Date.now();
      const last = s.past[s.past.length - 1];
      let past: Entry[];
      if (coalesceKey && last && last.key === coalesceKey && now - last.at < COALESCE_MS) {
        // one undo step for a burst of edits to the same thing (slider drag, typing)
        past = [...s.past.slice(0, -1), { redo: [...last.redo, ...redo], undo: [...undo, ...last.undo], key: coalesceKey, at: now }];
      } else {
        past = [...s.past, { redo, undo, key: coalesceKey, at: now }].slice(-MAX_HISTORY);
      }
      set({ spec: next, past, future: [], ...dirtyState(s) });
    },

    undo() {
      const s = get();
      const e = s.past[s.past.length - 1];
      if (!e || !s.spec) return;
      set({
        spec: applyPatches(s.spec, e.undo),
        past: s.past.slice(0, -1),
        future: [...s.future, { ...e, key: undefined }],
        ...dirtyState(s),
      });
    },

    redo() {
      const s = get();
      const e = s.future[s.future.length - 1];
      if (!e || !s.spec) return;
      set({
        spec: applyPatches(s.spec, e.redo),
        future: s.future.slice(0, -1),
        past: [...s.past, { ...e, key: undefined }],
        ...dirtyState(s),
      });
    },

    setCell(dsId, row, colId, value) {
      get().edit((d) => {
        const ds = d.datasets.find((x) => x.id === dsId);
        const j = ds?.columns.findIndex((c) => c.id === colId) ?? -1;
        if (ds && j >= 0 && ds.rows[row]) ds.rows[row][j] = value;
      });
    },

    setParam(id, value) {
      get().edit((d) => {
        const p = d.parameters.find((x) => x.id === id);
        if (p) p.value = value;
      }, `param:${id}`);
    },

    setWidget(id, partial) {
      get().edit((d) => {
        for (const s of d.sections) {
          const w = s.widgets.find((x) => x.id === id);
          if (w) Object.assign(w, partial);
        }
      }, `widget:${id}:${Object.keys(partial).join(",")}`);
    },

    setMetric(id, partial) {
      get().edit((d) => {
        const m = d.metrics.find((x) => x.id === id);
        if (m) Object.assign(m, partial);
      }, `metric:${id}:${Object.keys(partial).join(",")}`);
    },

    setColumnFormula(dsId, colId, formula) {
      get().edit((d) => {
        const c = d.datasets.find((x) => x.id === dsId)?.columns.find((x) => x.id === colId);
        if (c) c.formula = formula;
      }, `colformula:${dsId}.${colId}`);
    },

    addRow(dsId) {
      get().edit((d) => {
        const ds = d.datasets.find((x) => x.id === dsId);
        if (ds) ds.rows.push(ds.columns.map(() => null));
      });
    },

    deleteRow(dsId, row) {
      get().edit((d) => {
        const ds = d.datasets.find((x) => x.id === dsId);
        if (ds) ds.rows.splice(row, 1);
      });
    },

    setTitle(title) {
      const s = get();
      set({ title, pendingTitle: true, ...dirtyState(s) });
      s.edit((d) => void (d.title = title), "title");
    },

    setBasis(basis) {
      const s = get();
      set({ basis, pendingBasis: true, ...dirtyState(s, false) });
    },

    setAdvanced(on) {
      set({ advanced: on });
    },

    replaceFromServer(spec, version, basis) {
      const s = get();
      set({
        spec,
        version,
        basis: basis === undefined ? s.basis : basis,
        past: [],
        future: [],
        seq: s.seq + 1,
        savedSeq: s.seq + 1,
        specSeq: s.specSeq + 1,
        savedSpecSeq: s.specSeq + 1,
        saveState: "saved",
        errors: [],
        conflictVersion: null,
      });
    },

    markSaving() {
      set({ saveState: "saving", saveError: null });
    },

    markSaved(version, sentSeq, sentSpecSeq, sentTitle, sentBasis) {
      const s = get();
      const clean = s.seq === sentSeq;
      set({
        version,
        savedSeq: sentSeq,
        savedSpecSeq: sentSpecSeq,
        pendingTitle: sentTitle && clean ? false : s.pendingTitle,
        pendingBasis: sentBasis && clean ? false : s.pendingBasis,
        saveState: clean ? "saved" : "dirty",
        errors: [],
        conflictVersion: null,
      });
    },

    markConflict(currentVersion) {
      set({ saveState: "conflict", conflictVersion: currentVersion });
    },

    markInvalid(errors) {
      set({ saveState: "invalid", errors });
    },

    markError(message) {
      set({ saveState: "error", saveError: message });
    },

    keepMine() {
      const s = get();
      if (s.conflictVersion === null) return;
      // re-send local state on top of the server's version
      set({ version: s.conflictVersion, conflictVersion: null, ...dirtyState(s), pendingTitle: true });
    },
  };
});

export const isDirty = (s: EditorState) => s.seq !== s.savedSeq || s.pendingTitle || s.pendingBasis;
