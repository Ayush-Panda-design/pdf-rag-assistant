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
    only_if_field: null,
    only_if_values: [],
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
    edits: [],
    rules: [],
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

  it("shows the manual's rules on the claim with their law, page and passage", async () => {
    const rule = {
      book: "The Example Manual",
      law: "Example Retirement Rules, 1981",
      provision: "Rule 5(1)",
      states: "full pension needs thirty years of service",
      page: 443,
      excerpt: "5. (1) Full pension is payable after thirty years.",
      origin: "claim" as const,
      question: "",
      key: "Rule 5(1), page 443",
    };
    installFakeApi(() => ({ json: draft({ rules: [rule] }) }));
    renderWithClient(<DraftEditor id="draft-1" onBack={() => {}} />);
    expect(await screen.findByText("Rule 5(1), Example Retirement Rules, 1981")).toBeInTheDocument();
    expect(screen.getByText("p. 443")).toBeInTheDocument();
    expect(screen.getByText("It provides that full pension needs thirty years of service.")).toBeInTheDocument();
    expect(screen.getByText(rule.excerpt)).toBeInTheDocument();
  });

  it("lists changed paragraphs, undoes one and confirms the rest", async () => {
    const edits: DraftView["edits"] = [
      { key: "studied", action: "remove", heading: "", text: "", was: "That, I have studied it.", confirmed: false },
      { key: "added-1", action: "add", heading: "DELAY", text: "The claim was late.", was: "", confirmed: false },
    ];
    const calls = installFakeApi(() => ({ json: draft({ edits }) }));
    renderWithClient(<DraftEditor id="draft-1" onBack={() => {}} />);
    expect(await screen.findByText("DELAY: The claim was late.")).toBeInTheDocument();
    const [first] = screen.getAllByRole("button", { name: "Undo" });
    fireEvent.click(first!);
    await waitFor(() => expect(calls.some((c) => c.method === "PATCH")).toBe(true));
    expect(calls.find((c) => c.method === "PATCH")?.body).toEqual({ revision: 3, undo_edits: ["studied"] });
    await waitFor(() => expect(screen.getAllByRole("button", { name: "Undo" })[0]).toBeEnabled());
    fireEvent.click(screen.getByLabelText("I have read these changes and they are right"));
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(calls.filter((c) => c.method === "PATCH")).toHaveLength(2));
    expect(calls.filter((c) => c.method === "PATCH")[1]?.body).toMatchObject({ confirm: ["edits"] });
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

  it("asks for a detail only when an earlier answer makes it needed", async () => {
    const fields = [
      field({ name: "interim_order", label: "Is there a stay?", kind: "choice",
              options: ["yes", "no"], value: "no", status: "entered" }),
      field({ name: "interim_order_date", label: "Date of the stay", kind: "date",
              only_if_field: "interim_order", only_if_values: ["yes"] }),
    ];
    installFakeApi(() => ({ json: draft({ fields }) }));
    renderWithClient(<DraftEditor id="draft-1" onBack={() => {}} />);
    const stay = await screen.findByLabelText("Is there a stay?");
    expect(screen.queryByLabelText("Date of the stay")).not.toBeInTheDocument();
    fireEvent.change(stay, { target: { value: "yes" } });
    expect(screen.getByLabelText("Date of the stay")).toBeInTheDocument();
  });

  it("shows which format was used and lets the officer correct it", async () => {
    const templates = [
      { id: "show_cause_wa_pending", title: "Affidavit", when: "The appeal is pending." },
      { id: "speaking_order", title: "Speaking order", when: "The court asked for a decision." },
    ];
    const calls = installFakeApi((call) => {
      if (call.path === "/drafts/templates") return { json: templates };
      if (call.method === "POST") return { json: draft({ template: "speaking_order", revision: 4 }) };
      return { json: draft() };
    });
    renderWithClient(<DraftEditor id="draft-1" onBack={() => {}} />);
    const format = await screen.findByLabelText("Format");
    expect(format).toHaveValue("show_cause_wa_pending");
    fireEvent.change(format, { target: { value: "speaking_order" } });
    await waitFor(() => expect(format).toHaveValue("speaking_order"));
    const post = calls.find((c) => c.method === "POST");
    expect(post?.path).toBe("/drafts/draft-1/format");
    expect(post?.body).toEqual({ revision: 3, template: "speaking_order" });

    // Unsaved typing would be lost by the change, so it must be saved first.
    fireEvent.change(screen.getByLabelText("W.A. number"), { target: { value: "2001" } });
    expect(format).toBeDisabled();
  });
});
