import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { apiError, BOOK, installFakeApi, READY_DOC, renderWithClient } from "../../test/utils";
import { DocumentList } from "./DocumentList";

function show(overrides: { onDeleted?: (id: string) => void } = {}) {
  const onDeleted = overrides.onDeleted ?? vi.fn();
  renderWithClient(<DocumentList selectedId="doc-1" onSelect={vi.fn()} onDeleted={onDeleted} />);
  return onDeleted;
}

describe("DocumentList delete", () => {
  it("asks first, then deletes the document and reports it", async () => {
    let documents = [READY_DOC];
    const calls = installFakeApi((call) => {
      if (call.method === "DELETE") {
        documents = [];
        return { status: 204, json: null };
      }
      return { json: documents };
    });
    const onDeleted = show();
    const user = userEvent.setup();

    await user.click(await screen.findByRole("button", { name: "Delete policy.pdf" }));
    expect(screen.getByText(/can't be undone/)).toBeInTheDocument();
    expect(calls.some((call) => call.method === "DELETE")).toBe(false);

    await user.click(screen.getByRole("button", { name: "Yes, delete" }));

    await waitFor(() => expect(onDeleted).toHaveBeenCalledWith("doc-1"));
    expect(calls).toContainEqual(expect.objectContaining({ method: "DELETE", path: "/documents/doc-1" }));
    expect(await screen.findByText("No documents yet.")).toBeInTheDocument();
  });

  it("offers no delete for a book that comes with the app", async () => {
    installFakeApi(() => ({ json: [BOOK, READY_DOC] }));
    show();
    expect(await screen.findByText("Built in, for everyone")).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: /^Delete/ })).toHaveLength(1);
  });

  it("keeps the document when the user cancels", async () => {
    const calls = installFakeApi(() => ({ json: [READY_DOC] }));
    const onDeleted = show();
    const user = userEvent.setup();

    await user.click(await screen.findByRole("button", { name: "Delete policy.pdf" }));
    await user.click(screen.getByRole("button", { name: "Cancel" }));

    expect(screen.getByRole("button", { name: "Delete policy.pdf" })).toBeInTheDocument();
    expect(onDeleted).not.toHaveBeenCalled();
    expect(calls.every((call) => call.method === "GET")).toBe(true);
  });

  it("says so when the delete fails and keeps the document", async () => {
    installFakeApi((call) =>
      call.method === "DELETE" ? apiError(500, "INTERNAL_ERROR") : { json: [READY_DOC] },
    );
    const onDeleted = show();
    const user = userEvent.setup();

    await user.click(await screen.findByRole("button", { name: "Delete policy.pdf" }));
    await user.click(screen.getByRole("button", { name: "Yes, delete" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Couldn't delete it");
    expect(onDeleted).not.toHaveBeenCalled();
  });
});
