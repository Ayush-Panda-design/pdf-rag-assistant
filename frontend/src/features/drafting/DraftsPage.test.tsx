import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import type { DraftSummary } from "../../api/types";
import { apiError, installFakeApi, renderWithClient } from "../../test/utils";
import { AuthContext } from "../auth/AuthContext";
import { DraftsPage } from "./DraftsPage";

const DRAFT: DraftSummary = {
  id: "draft-1",
  template: "speaking_order",
  title: "Speaking order",
  order: "order.pdf",
  to_do: 3,
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
  exported_at: null,
};

function show() {
  const props = { onOpen: vi.fn(), onPointAt: vi.fn(), onNew: vi.fn() };
  renderWithClient(<DraftsPage {...props} />);
  return props;
}

const rows = async () => within(await screen.findByRole("list", { name: "Your drafts" })).getAllByRole("listitem");

describe("DraftsPage", () => {
  it("shows what each draft was made from and what is left to do, and opens one", async () => {
    installFakeApi(() => ({
      json: [
        DRAFT,
        { ...DRAFT, id: "draft-2", title: "Affidavit", order: null, to_do: 0 },
        { ...DRAFT, id: "draft-3", to_do: 0, exported_at: "2026-01-02T00:00:00Z" },
      ],
    }));
    const { onOpen, onPointAt } = show();
    const [first, second, third] = await rows();
    expect(first).toHaveTextContent("From order.pdf");
    expect(first).toHaveTextContent("3 to do");
    expect(second).toHaveTextContent("Made without a court order");
    expect(second).toHaveTextContent("Ready to download");
    expect(third).toHaveTextContent("Downloaded");
    const row = within(second!).getByRole("button", { name: /^Affidavit/ });
    fireEvent.pointerEnter(row); // read ahead, so that it opens at once
    expect(onPointAt).toHaveBeenCalledWith("draft-2");
    fireEvent.click(row);
    expect(onOpen).toHaveBeenCalledWith("draft-2");
  });

  it("asks before deleting, and says so when it could not be deleted", async () => {
    let drafts = [DRAFT];
    let failing = true;
    const calls = installFakeApi((call) => {
      if (call.method === "GET") return { json: drafts };
      if (failing) return apiError(500, "INTERNAL_ERROR");
      drafts = [];
      return { status: 204, json: null };
    });
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Delete Speaking order" }));
    expect(screen.getByText("Delete this draft? This can't be undone.")).toBeInTheDocument();
    expect(calls.every((call) => call.method === "GET")).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Yes, delete" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Couldn't delete it");
    failing = false;
    fireEvent.click(screen.getByRole("button", { name: "Yes, delete" }));
    expect(await screen.findByRole("heading", { name: "No drafts yet" })).toBeInTheDocument();
    expect(calls).toContainEqual(expect.objectContaining({ method: "DELETE", path: "/drafts/draft-1" }));
  });

  it("tells how to make the first one, and offers to try again after an error", async () => {
    let failing = true;
    installFakeApi(() => (failing ? apiError(503, "DB_UNAVAILABLE") : { json: [] }));
    const { onNew } = show();
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    failing = false;
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("heading", { name: "No drafts yet" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "New document" }));
    await waitFor(() => expect(onNew).toHaveBeenCalled());
  });

  it("makes no request for a visitor", () => {
    const calls = installFakeApi(() => ({ json: [] }));
    renderWithClient(
      <AuthContext.Provider value={{ user: null, isGuest: true, openSignIn: vi.fn() }}>
        <DraftsPage onOpen={vi.fn()} onPointAt={vi.fn()} onNew={vi.fn()} />
      </AuthContext.Provider>,
    );
    expect(screen.getByText("Log in to see your drafts here.")).toBeInTheDocument();
    expect(calls).toHaveLength(0);
  });
});
