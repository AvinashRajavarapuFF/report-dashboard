// The header's Tour button asks the current page to start its tour.
import { create } from "zustand";
import type { TourName } from "../lib/tour";

interface TourRequest {
  requested: TourName | null;
  request: (name: TourName) => void;
  clear: () => void;
}

export const useTourRequest = create<TourRequest>((set) => ({
  requested: null,
  request: (name) => set({ requested: name }),
  clear: () => set({ requested: null }),
}));
