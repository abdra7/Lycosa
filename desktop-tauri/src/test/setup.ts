import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterEach } from "vitest";

import { forgetUnsent } from "../components/message/unsent";


// jsdom has no ResizeObserver; the graph view only needs it to exist
class NoopResizeObserver {
  observe() {}
  unobserve() {}
  disconnect() {}
}
(globalThis as unknown as { ResizeObserver: unknown }).ResizeObserver ??= NoopResizeObserver;

// the window as it opens at first (tauri.conf.json), for what depends on its width
window.innerWidth = 1320;
window.innerHeight = 860;
window.matchMedia ??= ((query: string) => {
  const least = Number(/min-width: (\d+)px/.exec(query)?.[1] ?? Infinity);
  return { matches: window.innerWidth >= least, media: query, addEventListener: () => {}, removeEventListener: () => {} };
}) as unknown as typeof window.matchMedia;

afterEach(() => {
  cleanup();
  localStorage.clear();
  forgetUnsent();
});
