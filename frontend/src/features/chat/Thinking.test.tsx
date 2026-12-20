import { act, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { Thinking } from "./Thinking";

afterEach(() => vi.useRealTimers());

describe("Thinking", () => {
  it("moves from searching to writing, and explains a long wait", () => {
    vi.useFakeTimers();
    render(<Thinking />);
    const status = screen.getByRole("status");
    expect(status).toHaveTextContent("Searching your document…");
    act(() => vi.advanceTimersByTime(2500));
    expect(status).toHaveTextContent("Writing a reply from your document…");
    act(() => vi.advanceTimersByTime(12000));
    expect(status).toHaveTextContent(/Still writing/);
  });
});
