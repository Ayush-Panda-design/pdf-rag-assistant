import { fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { DraftField, DraftView } from "../../api/types";
import { installFakeApi, renderWithClient } from "../../test/utils";
import { DraftEditor } from "./DraftEditor";

function field(overrides: Partial<DraftField>): DraftField {
  return {
    name: "wp_number",
    label: "W.P.(C) number",
    group: "The writ petition and order",
    kind: "number",
    required: true,
    options: [],
    help: "",
    profile: false,
    value: null,
    status: null,
    page: null,
    quote: null,
    ...overrides,
  };
}

function draft(overrides: Partial<DraftView> = {}): DraftView {
  return {
    id: "draft-1",
    document_id: "doc-1",
    template: "show_cause_wa_pending",
    title: "Show-cause affidavit: contempt case, writ appeal pending",
    revision: 3,
    fields: [
      field({ value: "12345", status: "found", page: 1, quote: "W.P.(C) No. 12345 of 2023" }),
      field({ name: "relief_sought", label: "Relief sought", kind: "longtext",
              value: "for a direction to sanction pension", status: "check", page: 1 }),
      field({ name: "wa_number", label: "W.A. number", group: "The writ appeal" }),
    ],
    directions: [{ text: "6. The Writ Petition stands disposed of.", page: 2, status: "found" }],
    issues: [
      { code: "unconfirmed", severity: "blocking", fields: ["relief_sought"],
        message: "Check Relief sought against page 1 of the order." },
      { code: "missing", severity: "blocking", fields: ["wa_number"],
        message: "Fill in W.A. number." },
    ],
    can_export: false,
    preview: [
      { type: "paragraph", align: "center", style: "heading", number: null, rows: [],
        indent_first: false,
        runs: [{ text: "W.A. No. [W.A. number]/2024", bold: true, underline: false, italic: false }] },
    ],
    pages_read: 2,
    pages_total: 2,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
    exported_at: null,
    ...overrides,
  };
}

afterEach(() => vi.unstubAllGlobals());

describe("DraftEditor", () => {
  it("shows where each value came from and what still blocks the download", async () => {
    installFakeApi(() => ({ json: draft() }));
    renderWithClient(<DraftEditor id="draft-1" onBack={() => {}} />);
    expect(await screen.findByText("From page 1 of the order")).toBeInTheDocument();
    expect(screen.getByText("Check against page 1 of the order")).toBeInTheDocument();
    expect(screen.getByText("2 things to fix before downloading")).toBeInTheDocument();
    expect(screen.getByText("[W.A. number]")).toHaveClass("pv-gap");
    expect(screen.getByRole("button", { name: "Download Word file" })).toBeDisabled();
  });

  it("sends the officer's corrections and confirmations with the revision", async () => {
    const calls = installFakeApi((call) =>
      call.method === "PATCH" ? { json: draft({ revision: 4 }) } : { json: draft() },
    );
    renderWithClient(<DraftEditor id="draft-1" onBack={() => {}} />);
    fireEvent.change(await screen.findByLabelText("W.A. number"), { target: { value: "2001" } });
    fireEvent.click(screen.getByLabelText("I have checked it against the order"));
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(calls.some((c) => c.method === "PATCH")).toBe(true));
    const patch = calls.find((c) => c.method === "PATCH");
    expect(patch?.path).toBe("/drafts/draft-1");
    expect(patch?.body).toEqual({
      revision: 3,
      fields: { wa_number: "2001" },
      confirm: ["relief_sought"],
      save_profile: false,
    });
  });

  it("lets the officer download only after reading the whole draft", async () => {
    installFakeApi(() => ({ json: draft({ can_export: true, issues: [] }) }));
    renderWithClient(<DraftEditor id="draft-1" onBack={() => {}} />);
    const download = await screen.findByRole("button", { name: "Download Word file" });
    expect(download).toBeDisabled();
    fireEvent.click(screen.getByLabelText(/I have read the whole draft/));
    expect(download).toBeEnabled();
    expect(screen.getByText("Nothing blocks the download")).toBeInTheDocument();
  });
});
