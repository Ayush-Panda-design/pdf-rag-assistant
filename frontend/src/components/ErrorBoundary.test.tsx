import { render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";

import { ErrorBoundary } from "./ErrorBoundary";

it("offers a way back instead of a blank page", () => {
  vi.spyOn(console, "error").mockImplementation(() => undefined);
  const Broken = () => {
    throw new Error("destroy is not a function");
  };
  render(
    <ErrorBoundary>
      <Broken />
    </ErrorBoundary>,
  );
  expect(screen.getByRole("alert")).toHaveTextContent("Your chats and drafts are saved");
  expect(screen.getByRole("button", { name: "Open again" })).toBeInTheDocument();
  expect(screen.queryByText(/destroy/)).not.toBeInTheDocument();
});
