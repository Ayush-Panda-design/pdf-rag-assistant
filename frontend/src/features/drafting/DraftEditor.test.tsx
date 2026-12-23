import { fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { DraftField, DraftView } from "../../api/types";
import { apiError, installFakeApi, renderWithClient } from "../../test/utils";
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
        indent_first: false, edit: null,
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

  describe("changing a paragraph on the page", () => {
    const line = (number: number | null, text: string, key: string | null): DraftView["preview"][number] => ({
      type: "paragraph", align: "justify", style: "body", number, rows: [], indent_first: false,
      runs: [{ text, bold: false, underline: false, italic: false }],
      edit: key ? { key, text } : null,
    });
    const preview = [
      line(null, "IN THE HIGH COURT", null),
      line(1, "That, I have joined.", "joined"),
      line(2, "That, I have studied it.", "studied"),
      line(null, "All concerned may be informed accordingly.", "inform"),
    ];

    it("opens it in its place and saves the new wording", async () => {
      const after = [preview[0]!, preview[1]!, line(2, "That, I have read it.", "studied")];
      const calls = installFakeApi((call) =>
        call.method === "PATCH"
          ? { json: draft({ preview: after, revision: 4 }) }
          : { json: draft({ preview, can_export: true, issues: [] }) },
      );
      renderWithClient(<DraftEditor id="draft-1" onBack={() => {}} />);
      fireEvent.click(await screen.findByLabelText(/I have read the whole draft/));
      expect(screen.getAllByRole("button", { name: /^Edit (?:the )?paragraph/ })).toHaveLength(3);
      fireEvent.click(screen.getByRole("button", { name: "Edit paragraph 2" }));
      const box = screen.getByLabelText("Edit this paragraph");
      expect(box).toHaveValue("That, I have studied it.");
      expect(box).toHaveFocus();
      expect(screen.getByRole("button", { name: "Save paragraph" })).toBeDisabled();
      // The Word file would not have what is being typed.
      expect(screen.getByRole("button", { name: "Download Word file" })).toBeDisabled();
      fireEvent.change(box, { target: { value: "That, I have read it." } });
      fireEvent.click(screen.getByRole("button", { name: "Save paragraph" }));
      await waitFor(() => expect(screen.queryByLabelText("Edit this paragraph")).not.toBeInTheDocument());
      expect(screen.getByText("That, I have read it.")).toBeInTheDocument();
      expect(calls.find((c) => c.method === "PATCH")?.body).toEqual({
        revision: 3,
        paragraphs: [{ action: "replace", key: "studied", text: "That, I have read it." }],
      });
      expect(screen.getByLabelText(/I have read the whole draft/)).not.toBeChecked();
    });

    it("adds one below, removes one, and leaves all as it was on Cancel", async () => {
      const calls = installFakeApi(() => ({ json: draft({ preview }) }));
      renderWithClient(<DraftEditor id="draft-1" onBack={() => {}} />);
      const pencil = { name: /Edit the paragraph .All concerned may be informed/ };
      fireEvent.click(await screen.findByRole("button", pencil));
      fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
      fireEvent.click(screen.getByRole("button", pencil));
      fireEvent.click(screen.getByRole("button", { name: "Add a paragraph below" }));
      expect(screen.getByText("All concerned may be informed accordingly.")).toBeInTheDocument();
      fireEvent.change(screen.getByLabelText("New paragraph"), { target: { value: "By order." } });
      fireEvent.click(screen.getByRole("button", { name: "Save paragraph" }));
      await waitFor(() => expect(screen.queryByLabelText("New paragraph")).not.toBeInTheDocument());
      fireEvent.click(screen.getByRole("button", { name: "Edit paragraph 1" }));
      fireEvent.click(screen.getByRole("button", { name: "Remove this paragraph" }));
      expect(calls.filter((c) => c.method === "PATCH")).toHaveLength(1); // one slip removes nothing
      fireEvent.click(screen.getByRole("button", { name: "Yes, remove it" }));
      await waitFor(() => expect(calls.filter((c) => c.method === "PATCH")).toHaveLength(2));
      expect(calls.filter((c) => c.method === "PATCH").map((c) => c.body)).toEqual([
        { revision: 3, paragraphs: [{ action: "add", key: "inform", text: "By order." }] },
        { revision: 3, paragraphs: [{ action: "remove", key: "joined", text: "" }] },
      ]);
    });

    it("keeps what was typed and says why when it is refused", async () => {
      installFakeApi((call) =>
        call.method === "PATCH"
          ? apiError(422, "PARAGRAPH_REFUSED", "Fill in [Designation] first.")
          : { json: draft({ preview }) },
      );
      renderWithClient(<DraftEditor id="draft-1" onBack={() => {}} />);
      fireEvent.click(await screen.findByRole("button", { name: "Edit paragraph 1" }));
      fireEvent.change(screen.getByLabelText("Edit this paragraph"), { target: { value: "Mine" } });
      fireEvent.click(screen.getByRole("button", { name: "Save paragraph" }));
      expect(await screen.findByRole("alert")).toHaveTextContent("Fill in [Designation] first.");
      expect(screen.getByLabelText("Edit this paragraph")).toHaveValue("Mine");
    });

    it("waits until details typed beside it are saved, so that neither is lost", async () => {
      installFakeApi((call) => ({ json: draft({ preview, revision: call.method === "PATCH" ? 4 : 3 }) }));
      renderWithClient(<DraftEditor id="draft-1" onBack={() => {}} />);
      fireEvent.click(await screen.findByRole("button", { name: "Edit paragraph 1" }));
      fireEvent.change(screen.getByLabelText("Edit this paragraph"), { target: { value: "Mine" } });
      fireEvent.change(screen.getByLabelText("W.A. number"), { target: { value: "2001" } });
      expect(screen.getByRole("button", { name: "Save paragraph" })).toBeDisabled();
      expect(screen.getByText("Save your other changes first.")).toBeInTheDocument();
      fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
      await waitFor(() => expect(screen.getByRole("button", { name: "Save paragraph" })).toBeEnabled());
      expect(screen.getByLabelText("Edit this paragraph")).toHaveValue("Mine");
    });
  });

  describe("asking for a change beside the page", () => {
    const line = (number: number, text: string, key: string): DraftView["preview"][number] => ({
      type: "paragraph", align: "justify", style: "body", number, rows: [], indent_first: false,
      runs: [{ text, bold: false, underline: false, italic: false }],
      edit: { key, text },
    });
    const preview = [line(1, "That, I have joined.", "joined"), line(2, "That, I have studied it.", "studied")];
    const send = (text: string) => {
      fireEvent.change(screen.getByLabelText("Your message"), { target: { value: text } });
      fireEvent.click(screen.getByRole("button", { name: "Send" }));
    };

    it("changes the page in its place, marks what is new and says what was done", async () => {
      const after = draft({
        revision: 4,
        can_export: true,
        issues: [],
        preview: [preview[0]!, line(2, "That, I have read it.", "studied")],
        edits: [{ key: "studied", action: "replace", heading: "", text: "That, I have read it.",
                  was: "That, I have studied it.", confirmed: false }],
      });
      const calls = installFakeApi((call) =>
        call.method === "POST"
          ? { json: { answer: "I have changed paragraph 2.", draft: after } }
          : { json: draft({ preview, can_export: true, issues: [] }) },
      );
      const answer = fetch;
      let reply = () => {};
      const written = new Promise<void>((resolve) => (reply = resolve));
      vi.stubGlobal("fetch", async (url: string, init?: RequestInit) => {
        if (init?.method === "POST") await written;
        return answer(url, init);
      });
      renderWithClient(<DraftEditor id="draft-1" onBack={() => {}} />);
      fireEvent.click(await screen.findByLabelText(/I have read the whole draft/));
      send("make paragraph 2 shorter");
      expect(await screen.findByText("Changing the draft…")).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Download Word file" })).toBeDisabled();
      reply();
      expect(await screen.findByText("I have changed paragraph 2.")).toBeInTheDocument();
      const post = calls.find((c) => c.method === "POST");
      expect(post?.path).toBe("/drafts/draft-1/messages");
      expect(post?.body).toEqual({ revision: 3, message: "make paragraph 2 shorter" });
      const page = screen.getByLabelText("Preview of the document");
      expect(page.querySelectorAll(".pv-new")).toHaveLength(1);
      expect(page.querySelector(".pv-new")).toHaveTextContent("That, I have read it.");
      expect(screen.getByLabelText("Your message")).toHaveValue("");
      expect(screen.getByLabelText(/I have read the whole draft/)).not.toBeChecked();
      expect(screen.getByRole("button", { name: "Check and confirm the changes" })).toBeEnabled();
    });

    it("leads to a changed detail to confirm, and does not mark what only got a new number", async () => {
      const rule = (n: number, text: string) => ({ ...line(1, `(${n}) ${text}`, text), number: null });
      const reasons = (value: string) => [
        field({ name: "reasons", label: "Reasons", kind: "longtext", value, status: "check" }),
      ];
      installFakeApi((call) =>
        call.method === "POST"
          ? { json: { answer: "I have added it.", draft: draft({ revision: 4, fields: reasons("Heard. Rule 3"),
                preview: [rule(4, "Heard."), rule(5, "Rule 3")] }) } }
          : { json: draft({ fields: reasons("Rule 3"), preview: [rule(4, "Rule 3")] }) },
      );
      renderWithClient(<DraftEditor id="draft-1" onBack={() => {}} />);
      await screen.findByText("(4) Rule 3");
      expect(screen.queryByRole("button", { name: "Check and confirm the changes" })).not.toBeInTheDocument();
      send("say the petitioner was heard");
      expect(await screen.findByRole("button", { name: "Check and confirm the changes" })).toBeEnabled();
      const marked = [...document.querySelectorAll(".pv-new")].map((p) => p.textContent);
      expect(marked).toEqual(["(4) Heard."]);
    });

    it("keeps the message and the page when it cannot be sent", async () => {
      let reads = 0;
      installFakeApi((call) => {
        if (call.method === "POST") return apiError(503, "LLM_BUSY");
        if (call.path === "/drafts/draft-1") reads += 1;
        return reads > 1 ? apiError(503, "DB_UNAVAILABLE") : { json: draft({ preview }) };
      });
      renderWithClient(<DraftEditor id="draft-1" onBack={() => {}} />);
      await screen.findByText("That, I have joined.");
      send("remove paragraph 1");
      expect(await screen.findByRole("alert")).toHaveTextContent("The assistant is busy right now");
      expect(screen.getByLabelText("Your message")).toHaveValue("remove paragraph 1");
      await waitFor(() => expect(reads).toBe(2));
      expect(screen.getByText("That, I have joined.")).toBeInTheDocument();
    });

    it("shows the latest draft when it was changed somewhere else", async () => {
      let changed = false;
      installFakeApi((call) => {
        if (call.method === "POST") {
          changed = true;
          return apiError(409, "DRAFT_CHANGED");
        }
        return { json: changed ? draft({ revision: 5, preview: [preview[1]!] }) : draft({ preview }) };
      });
      renderWithClient(<DraftEditor id="draft-1" onBack={() => {}} />);
      await screen.findByText("That, I have joined.");
      send("remove paragraph 2");
      expect(await screen.findByRole("alert")).toHaveTextContent("changed somewhere else");
      await waitFor(() => expect(screen.queryByText("That, I have joined.")).not.toBeInTheDocument());
    });

    it("waits until what was typed on the page is saved", async () => {
      installFakeApi(() => ({ json: draft({ preview }) }));
      renderWithClient(<DraftEditor id="draft-1" onBack={() => {}} />);
      fireEvent.change(await screen.findByLabelText("W.A. number"), { target: { value: "2001" } });
      expect(screen.getByLabelText("Your message")).toBeDisabled();
      expect(screen.getByPlaceholderText("Save your other changes first")).toBeInTheDocument();
    });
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
