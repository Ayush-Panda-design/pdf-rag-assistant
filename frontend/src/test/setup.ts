import "@testing-library/jest-dom/vitest";

import { cleanup } from "@testing-library/react";
import { afterEach, vi } from "vitest";

import { fakeChats, fakeDrafts, fakeTopics } from "./utils";

afterEach(() => {
  cleanup();
  fakeTopics.length = 0;
  fakeChats.length = 0;
  fakeDrafts.length = 0;
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  localStorage.clear();
  window.history.replaceState(null, "");
});

// jsdom does not implement scrolling.
Element.prototype.scrollIntoView = vi.fn();
