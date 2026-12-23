import "@testing-library/jest-dom/vitest";

import { cleanup } from "@testing-library/react";
import { afterEach, vi } from "vitest";

import { fakeChats, fakeTopics } from "./utils";

afterEach(() => {
  cleanup();
  fakeTopics.length = 0;
  fakeChats.length = 0;
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  localStorage.clear();
});

// jsdom does not implement scrolling.
Element.prototype.scrollIntoView = vi.fn();
