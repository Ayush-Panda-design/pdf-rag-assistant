import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { DraftField, DraftView } from "../../api/types";
import { apiError, installFakeApi, renderWithClient } from "../../test/utils";
import type { RecordedCall, Reply } from "../../test/utils";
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

const RELIEF = field({
  name: "relief_sought",
  label: "Relief sought",
  kind: "longtext",
  value: "for a direction to sanction pension",
  status: "check",
  page: 1,
});
const APPEAL = field({ name: "wa_number", label: "W.A. number", group: "The writ appeal" });

const TO_CHECK: DraftView["issues"][number] = {
  code: "unconfirmed",
  severity: "blocking",
  fields: ["relief_sought"],
  message: "Check Relief sought against page 1 of the order.",
};
const TO_FILL: DraftView["issues"][number] = {
  code: "missing",
  severity: "blocking",
  fields: ["wa_number"],
  message: "Fill in W.A. number.",
};

type Block = DraftView["preview"][number];

/** A paragraph of the page; with a key it can be changed there. */
function line(number: number | null, text: string, key: string | null): Block {
  return {
    type: "paragraph",
    align: "justify",
    style: "body",
    number,
    rows: [],
    indent_first: false,
    runs: [{ text, bold: false, underline: false, italic: false }],
    edit: key ? { key, text } : null,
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
      RELIEF,
      APPEAL,
    ],
    directions: [{ text: "6. The Writ Petition stands disposed of.", page: 2, status: "found" }],
    issues: [TO_CHECK, TO_FILL],
    can_export: false,
    preview: [line(null, "W.A. No. [W.A. number]/2024", null)],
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

/** Nothing is left to settle. */
const finished = (overrides: Partial<DraftView> = {}) => draft({ can_export: true, issues: [], ...overrides });

const TEMPLATES = [
  { id: "show_cause_wa_pending", title: "Affidavit", when: "The appeal is pending." },
  { id: "speaking_order", title: "Speaking order", when: "The court asked for a decision." },
];

/** A fake backend with this draft; what changes it is answered by `change`. */
function backend(first: DraftView, change: (call: RecordedCall) => Reply = () => ({ json: first })) {
  return installFakeApi((call) => {
    if (call.path === "/documents") return { json: [] };
    if (call.path === "/drafts/templates") return { json: TEMPLATES };
    return call.method === "GET" ? { json: first } : change(call);
  });
}

const open = () => renderWithClient(<DraftEditor id="draft-1" onBack={() => {}} />);
const changes = (calls: RecordedCall[]) => calls.filter((c) => c.method !== "GET").map((c) => c.body);
const press = (name: string | RegExp) => fireEvent.click(screen.getByRole("button", { name }));
const tab = (name: RegExp) => fireEvent.click(screen.getByRole("tab", { name }));
const page = () => screen.getByRole("region", { name: "The document" });
const point = (text: string) =>
  within(screen.getByRole("list", { name: "Points to settle" })).getByText(text).closest(".point");
const READ = /I have read the whole document/;

/** Types a value and leaves the field, which is all it takes to save it. */
function fill(label: string, value: string) {
  const box = screen.getByLabelText(label);
  fireEvent.change(box, { target: { value } });
  fireEvent.blur(box);
}

/** A screen where the page and the list fit side by side. */
beforeEach(() => {
  vi.stubGlobal("matchMedia", () => ({
    matches: true,
    addEventListener: () => {},
    removeEventListener: () => {},
  }));
});

describe("what is left to do", () => {
  it("is all in one list, which ticks off what is settled and saves by itself", async () => {
    const replies = [
      draft({ revision: 4, issues: [TO_CHECK], fields: [RELIEF, { ...APPEAL, value: "2001", status: "entered" }] }),
      finished({ revision: 5, fields: [{ ...RELIEF, status: "entered" }, { ...APPEAL, value: "2001", status: "entered" }] }),
    ];
    const calls = backend(draft(), () => ({ json: replies.shift() }));
    open();
    expect(await screen.findByRole("heading", { name: "2 points need you" })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: /^To do ?2$/ })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByText("Compare with page 1")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Download Word file" })).toBeDisabled();

    // Two quick answers in a row: the second one starts from the result of the first.
    fill("W.A. number", "2001");
    press("This is right");
    expect(await screen.findByRole("heading", { name: "Everything is filled in" })).toBeInTheDocument();
    expect(changes(calls)).toEqual([
      { revision: 3, fields: { wa_number: "2001" }, save_profile: false },
      { revision: 4, confirm: ["relief_sought"] },
    ]);
    // What is done stays in its place, with a tick.
    expect(point("Relief sought")).toHaveClass("is-done");
    expect(point("W.A. number")).toHaveClass("is-done");
    expect(screen.getByText(/2 of 2 done/)).toBeInTheDocument();
    expect(screen.getByText("Saved")).toBeInTheDocument();
  });

  it("keeps what was typed and says why when it is refused", async () => {
    const calls = backend(draft(), () => apiError(422, "DETAIL_REFUSED", "W.A. number: write only the number."));
    open();
    await screen.findByLabelText("W.A. number");
    fill("W.A. number", "abc");
    expect(await screen.findByRole("alert")).toHaveTextContent("W.A. number: write only the number.");
    expect(screen.getByLabelText("W.A. number")).toHaveValue("abc");
    expect(screen.getByText("Not saved")).toBeInTheDocument();
    expect(point("W.A. number")).not.toHaveClass("is-done");
    fireEvent.blur(screen.getByLabelText("W.A. number")); // the same words are not sent again
    expect(changes(calls)).toHaveLength(1);
  });

  it("says what is not saved yet, and has the browser ask before the page is closed", async () => {
    const closing = () => {
      const event = new Event("beforeunload", { cancelable: true });
      window.dispatchEvent(event);
      return event.defaultPrevented ? "asks" : "closes";
    };
    let now = draft();
    backend(now, () => {
      now = draft({ revision: 4, fields: [...now.fields.slice(0, 2), { ...APPEAL, value: "2001", status: "entered" }] });
      return { json: now };
    });
    open();
    const box = await screen.findByLabelText("W.A. number");
    expect(screen.getByText("Saved")).toBeInTheDocument();
    expect(closing()).toBe("closes");
    fireEvent.change(box, { target: { value: "2001" } });
    expect(screen.getByText("Not saved yet")).toBeInTheDocument();
    expect(closing()).toBe("asks");
    fireEvent.blur(box);
    expect(await screen.findByText("Saved")).toBeInTheDocument();
    expect(closing()).toBe("closes");
  });

  it("saves what was typed when the page goes away under the officer's hands", async () => {
    const calls = backend(draft());
    const { unmount } = open();
    fireEvent.change(await screen.findByLabelText("W.A. number"), { target: { value: "2001" } });
    unmount();
    await waitFor(() => expect(changes(calls)).toHaveLength(1));
    expect(changes(calls)[0]).toMatchObject({ fields: { wa_number: "2001" } });
  });

  it("saves a corrected value instead of confirming the old one", async () => {
    const calls = backend(draft());
    open();
    fireEvent.change(await screen.findByLabelText("Relief sought"), { target: { value: "for arrears" } });
    press("This is right");
    await waitFor(() => expect(changes(calls)).toHaveLength(1));
    expect(changes(calls)[0]).toMatchObject({ fields: { relief_sought: "for arrears" } });
  });

  it("asks about a rule that may not fit, with its page", async () => {
    const calls = backend(
      draft({
        rules: [{ ...RULE, origin: "doubt", question: "Was the college under Direct Payment?" }],
        issues: [
          { code: "rule_in_doubt", severity: "blocking", fields: ["rules"], message: "Decide about Rule 5(1)." },
          { code: "no_orders_since", severity: "info", fields: [], message: "Check that no order was issued since." },
        ],
      }),
    );
    open();
    expect(await screen.findByText("Was the college under Direct Payment?")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "1 point needs you" })).toBeInTheDocument();
    expect(screen.getByText("Check that no order was issued since.")).toBeInTheDocument();
    press("No, leave it out");
    await waitFor(() => expect(changes(calls)).toEqual([{ revision: 3, rule_answers: { [RULE.key]: false } }]));
  });

  it("shows details that contradict each other together", async () => {
    const message = "The appeal cannot be older than the order.";
    const calls = backend(
      draft({ issues: [{ code: "dates", severity: "blocking", fields: ["wp_number", "wa_number"], message }] }),
    );
    open();
    expect(await screen.findByText(message)).toBeInTheDocument();
    expect(screen.getByLabelText("W.P.(C) number")).toHaveValue("12345");
    fill("W.A. number", "2001");
    await waitFor(() => expect(changes(calls)).toHaveLength(1));
  });

  it("asks for a detail only when an earlier answer makes it needed", async () => {
    const fields = [
      field({ name: "interim_order", label: "Is there a stay?", kind: "choice", options: ["yes", "no"] }),
      field({ name: "interim_order_date", label: "Date of the stay", kind: "date",
              only_if_field: "interim_order", only_if_values: ["yes"] }),
    ];
    const missing = (name: string) => ({ ...TO_FILL, fields: [name] });
    backend(draft({ fields, issues: [missing("interim_order")] }), () => ({
      json: draft({
        revision: 4,
        fields: [{ ...fields[0]!, value: "yes", status: "entered" }, fields[1]!],
        issues: [missing("interim_order_date")],
      }),
    }));
    open();
    const stay = await screen.findByLabelText("Is there a stay?");
    expect(screen.queryByLabelText("Date of the stay")).not.toBeInTheDocument();
    fireEvent.change(stay, { target: { value: "yes" } });
    expect(await screen.findByLabelText("Date of the stay")).toBeInTheDocument();
  });

  it("lets the officer download only after reading the whole document", async () => {
    backend(finished(), () => ({ json: finished({ revision: 4 }) }));
    open();
    const download = await screen.findByRole("button", { name: "Download Word file" });
    expect(download).toBeDisabled();
    fireEvent.click(screen.getByLabelText(READ));
    expect(download).toBeEnabled();
    // Read is what is on the page now. After a change it has to be read again.
    tab(/^Details/);
    fill("W.A. number", "2001");
    tab(/^To do/);
    await waitFor(() => expect(screen.getByLabelText(READ)).not.toBeChecked());
  });

  it("is where the download button leads until all is done", async () => {
    backend(draft());
    open();
    await screen.findByLabelText("Relief sought");
    tab(/^Rules/);
    press("Download");
    expect(screen.getByLabelText("Relief sought")).toHaveFocus();
  });
});

const RULE: DraftView["rules"][number] = {
  book: "The Example Manual",
  law: "Example Retirement Rules, 1981",
  provision: "Rule 5(1)",
  states: "full pension needs thirty years of service",
  page: 443,
  excerpt: "5. (1) Full pension is payable after thirty years.",
  origin: "claim",
  question: "",
  key: "Rule 5(1), page 443",
};

describe("the other parts of a draft", () => {
  it("shows every detail with where it comes from, and the words of the order", async () => {
    const calls = backend(draft({ fields: [...draft().fields, field({ name: "office", label: "Office", kind: "text", profile: true })] }));
    open();
    await screen.findByLabelText("Relief sought");
    tab(/^Details/);
    expect(screen.getByLabelText("W.P.(C) number")).toHaveAccessibleDescription("From the order,");
    expect(screen.queryByText("W.P.(C) No. 12345 of 2023")).not.toBeInTheDocument();
    press("page 1");
    expect(screen.getByText("W.P.(C) No. 12345 of 2023")).toBeInTheDocument();
    // Details of the office are kept for the next document, unless the officer says no.
    fireEvent.click(screen.getByLabelText("Remember these details for my next document"));
    fill("Office", "Directorate");
    await waitFor(() => expect(changes(calls)).toHaveLength(1));
    expect(changes(calls)[0]).toEqual({ revision: 3, fields: { office: "Directorate" }, save_profile: false });
  });

  it("corrects the words quoted from the court's order", async () => {
    const calls = backend(draft());
    open();
    await screen.findByLabelText("Relief sought");
    tab(/^Details/);
    press("Edit the quoted paragraphs");
    fireEvent.change(screen.getByLabelText("Quoted paragraph 1"), { target: { value: "6. Disposed of." } });
    press("Save the quotation");
    await waitFor(() => expect(changes(calls)).toEqual([{ revision: 3, directions: ["6. Disposed of."] }]));
    await waitFor(() => expect(screen.queryByLabelText("Quoted paragraph 1")).not.toBeInTheDocument());
  });

  it("keeps a quotation that is being corrected while something else is looked at", async () => {
    backend(draft());
    open();
    await screen.findByLabelText("Relief sought");
    tab(/^Details/);
    press("Edit the quoted paragraphs");
    fireEvent.change(screen.getByLabelText("Quoted paragraph 1"), { target: { value: "6. Disposed" } });
    expect(screen.getByText("Not saved yet")).toBeInTheDocument();
    tab(/^Rules/);
    tab(/^Details/);
    expect(screen.getByLabelText("Quoted paragraph 1")).toHaveValue("6. Disposed");
    press("Cancel");
    expect(screen.getByText("Saved")).toBeInTheDocument();
  });

  it("shows the manual's rules with their law, page and passage", async () => {
    backend(draft({ rules: [RULE] }));
    open();
    await screen.findByLabelText("Relief sought");
    tab(/^Rules/);
    expect(screen.getByRole("heading", { name: "Rule 5(1), Example Retirement Rules, 1981" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Open page 443" })).toBeInTheDocument();
    expect(screen.getByText("It provides that full pension needs thirty years of service.")).toBeInTheDocument();
    press("Read the passage");
    expect(screen.getByText(RULE.excerpt)).toBeInTheDocument();
  });

  it("lists changed paragraphs, undoes one and confirms the rest", async () => {
    const edits: DraftView["edits"] = [
      { key: "studied", action: "remove", heading: "", text: "", was: "That, I have studied it.", confirmed: false },
      { key: "added-1", action: "add", heading: "DELAY", text: "The claim was late.", was: "", confirmed: false },
    ];
    const issues = [{ ...TO_CHECK, fields: ["edits"], message: "Check the changed paragraphs." }];
    const calls = backend(draft({ edits, issues }), () => ({ json: draft({ revision: 4, edits: [edits[1]!], issues }) }));
    open();
    expect(await screen.findByText("DELAY: The claim was late.")).toBeInTheDocument();
    tab(/^Changes ?2$/);
    const [first] = screen.getAllByRole("button", { name: "Undo" });
    fireEvent.click(first!);
    expect(await screen.findByRole("tab", { name: /^Changes ?1$/ })).toBeInTheDocument();
    tab(/^To do/);
    press("These changes are right");
    await waitFor(() =>
      expect(changes(calls)).toEqual([
        { revision: 3, undo_edits: ["studied"] },
        { revision: 4, confirm: ["edits"] },
      ]),
    );
  });

  it("moves between the tabs with the arrow keys", async () => {
    backend(draft());
    open();
    const first = await screen.findByRole("tab", { name: /^To do ?2$/ });
    first.focus();
    fireEvent.keyDown(first, { key: "ArrowRight" });
    expect(screen.getByRole("tab", { name: "Details" })).toHaveFocus();
    expect(screen.getByRole("tabpanel")).toHaveAccessibleName("Details");
    fireEvent.keyDown(screen.getByRole("tab", { name: "Details" }), { key: "End" });
    expect(screen.getByRole("tab", { name: "Changes" })).toHaveAttribute("aria-selected", "true");
  });

  it("changes to another format, each explained by when to use it", async () => {
    const calls = backend(draft(), () => ({ json: draft({ template: "speaking_order", title: "Speaking order", revision: 4 }) }));
    open();
    fireEvent.click(await screen.findByRole("button", { name: "Change format" }));
    expect(screen.getByRole("menuitemradio", { name: /^Affidavit/ })).toBeChecked();
    fireEvent.click(screen.getByRole("menuitemradio", { name: /The court asked for a decision/ }));
    expect(await screen.findByRole("heading", { name: "Speaking order" })).toBeInTheDocument();
    expect(calls.find((c) => c.method === "POST")).toMatchObject({
      path: "/drafts/draft-1/format",
      body: { revision: 3, template: "speaking_order" },
    });
  });

  it("puts the page behind a tab where there is little room", async () => {
    vi.stubGlobal("matchMedia", undefined);
    backend(draft());
    open();
    expect(await screen.findByRole("tab", { name: "Document" })).toHaveAttribute("aria-selected", "true");
    expect(page()).toBeInTheDocument();
    expect(screen.queryByLabelText("W.A. number")).not.toBeInTheDocument();
    press("[W.A. number]");
    expect(screen.queryByRole("region", { name: "The document" })).not.toBeInTheDocument();
    expect(screen.getByLabelText("W.A. number")).toHaveFocus();
  });

  it("says so when it cannot be opened, and tries again", async () => {
    let failing = true;
    installFakeApi((call) => {
      if (call.path === "/documents") return { json: [] };
      if (call.path === "/drafts/templates") return { json: [] };
      return failing ? apiError(404, "NOT_FOUND") : { json: draft() };
    });
    open();
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    failing = false;
    press("Try again");
    expect(await screen.findByLabelText("W.A. number")).toBeInTheDocument();
  });
});

describe("the page itself", () => {
  const preview = [
    line(null, "IN THE HIGH COURT", null),
    line(1, "That, I have joined.", "joined"),
    line(2, "That, I have studied it.", "studied"),
    line(null, "All concerned may be informed accordingly.", "inform"),
  ];

  it("leads from a gap to the detail that fills it, and marks it there", async () => {
    backend(draft());
    open();
    await screen.findByLabelText("W.A. number");
    tab(/^Rules/);
    press("[W.A. number]");
    expect(screen.getByLabelText("W.A. number")).toHaveFocus();
    expect(page().querySelector(".pv-look")).toHaveTextContent("W.A. No. [W.A. number]/2024");
  });

  it("opens a paragraph in its place and saves the new wording", async () => {
    const after = [preview[0]!, preview[1]!, line(2, "That, I have read it.", "studied")];
    const calls = backend(finished({ preview }), () => ({ json: finished({ preview: after, revision: 4 }) }));
    open();
    fireEvent.click(await screen.findByLabelText(READ));
    expect(screen.getAllByRole("button", { name: /^Edit (?:the )?paragraph/ })).toHaveLength(3);
    fireEvent.click(screen.getByText("That, I have studied it.")); // the paragraph itself, not only the pencil
    const box = screen.getByLabelText("Edit this paragraph");
    expect(box).toHaveValue("That, I have studied it.");
    expect(box).toHaveFocus();
    expect(screen.getByRole("button", { name: "Save paragraph" })).toBeDisabled();
    fireEvent.change(box, { target: { value: "That, I have read it." } });
    // The Word file would not have what is being typed, so the button leads back to it.
    box.blur();
    press("Download Word file");
    await waitFor(() => expect(box).toHaveFocus());
    expect(changes(calls)).toEqual([]);

    press("Save paragraph");
    await waitFor(() => expect(screen.queryByLabelText("Edit this paragraph")).not.toBeInTheDocument());
    expect(screen.getByText("That, I have read it.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Edit paragraph 2" })).toHaveFocus();
    expect(changes(calls)).toEqual([
      { revision: 3, paragraphs: [{ action: "replace", key: "studied", text: "That, I have read it." }] },
    ]);
    expect(screen.getByLabelText(READ)).not.toBeChecked();
  });

  it("adds a paragraph below, removes one, and leaves all as it was on Cancel", async () => {
    const calls = backend(draft({ preview }));
    open();
    const pencil = /Edit the paragraph .All concerned may be informed/;
    await screen.findByRole("button", { name: pencil });
    press(pencil);
    press("Cancel");
    press(pencil);
    press("Add a paragraph below");
    expect(screen.getByText("All concerned may be informed accordingly.")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("New paragraph"), { target: { value: "By order." } });
    press("Save paragraph");
    await waitFor(() => expect(screen.queryByLabelText("New paragraph")).not.toBeInTheDocument());
    press("Edit paragraph 1");
    press("Remove this paragraph");
    expect(changes(calls)).toHaveLength(1); // one slip removes nothing
    press("Yes, remove it");
    await waitFor(() => expect(changes(calls)).toHaveLength(2));
    expect(changes(calls)).toEqual([
      { revision: 3, paragraphs: [{ action: "add", key: "inform", text: "By order." }] },
      { revision: 3, paragraphs: [{ action: "remove", key: "joined", text: "" }] },
    ]);
  });

  it("keeps what was typed and says why when it is refused", async () => {
    backend(draft({ preview }), () => apiError(422, "PARAGRAPH_REFUSED", "Fill in [Designation] first."));
    open();
    await screen.findByText("That, I have joined.");
    press("Edit paragraph 1");
    fireEvent.change(screen.getByLabelText("Edit this paragraph"), { target: { value: "Mine" } });
    press("Save paragraph");
    expect(await screen.findByRole("alert")).toHaveTextContent("Fill in [Designation] first.");
    expect(screen.getByLabelText("Edit this paragraph")).toHaveValue("Mine");
  });

  it("keeps an open paragraph while a detail is saved, and when the editor is left", async () => {
    const calls = backend(draft({ preview }), () => ({ json: draft({ preview, revision: 4 }) }));
    const client = new QueryClient();
    const editor = (
      <QueryClientProvider client={client}>
        <DraftEditor id="draft-1" onBack={() => {}} />
      </QueryClientProvider>
    );
    const first = render(editor);
    await screen.findByText("That, I have joined.");
    press("Edit paragraph 1");
    fireEvent.change(screen.getByLabelText("Edit this paragraph"), { target: { value: "Mine" } });
    fill("W.A. number", "2001");
    await waitFor(() => expect(changes(calls)).toHaveLength(1));
    expect(await screen.findByText("Not saved yet")).toBeInTheDocument(); // the paragraph
    expect(screen.getByLabelText("Edit this paragraph")).toHaveValue("Mine");
    first.unmount();
    render(editor);
    expect(await screen.findByLabelText("Edit this paragraph")).toHaveValue("Mine");
  });
});

describe("asking for a change", () => {
  const preview = [line(1, "That, I have joined.", "joined"), line(2, "That, I have studied it.", "studied")];
  const send = (text: string) => {
    fireEvent.change(screen.getByLabelText("Your message"), { target: { value: text } });
    press("Send");
  };

  it("changes the page in its place, marks what is new and says what was done", async () => {
    const after = finished({
      revision: 4,
      preview: [preview[0]!, line(2, "That, I have read it.", "studied")],
      edits: [{ key: "studied", action: "replace", heading: "", text: "That, I have read it.",
                was: "That, I have studied it.", confirmed: false }],
    });
    const calls = backend(finished({ preview }), () => ({
      json: { answer: "I have changed paragraph 2.", draft: after },
    }));
    const answer = fetch;
    let reply = () => {};
    const written = new Promise<void>((resolve) => (reply = resolve));
    vi.stubGlobal("fetch", async (url: string, init?: RequestInit) => {
      if (init?.method === "POST") await written;
      return answer(url, init);
    });
    open();
    fireEvent.click(await screen.findByLabelText(READ));
    send("make paragraph 2 shorter");
    expect(await screen.findByText("Working on it…")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Edit paragraph 1" })).toBeDisabled();
    reply();
    expect(await screen.findByText("I have changed paragraph 2.")).toBeInTheDocument();
    expect(calls.find((c) => c.method === "POST")).toMatchObject({
      path: "/drafts/draft-1/messages",
      body: { revision: 3, message: "make paragraph 2 shorter", earlier: [] },
    });
    expect(page().querySelectorAll(".pv-new")).toHaveLength(1);
    expect(page().querySelector(".pv-new")).toHaveTextContent("That, I have read it.");
    expect(screen.getByLabelText("Your message")).toHaveValue("");
    expect(screen.getByLabelText(READ)).not.toBeChecked();
    expect(screen.getByRole("button", { name: "Check and confirm the changes" })).toBeEnabled();
  });

  it("leads to a changed detail to confirm, and does not mark what only got a new number", async () => {
    const reason = (n: number, text: string) => line(null, `(${n}) ${text}`, text);
    const reasons = (value: string) => ({
      fields: [field({ name: "reasons", label: "Reasons", kind: "longtext", value, status: "check" })],
      issues: [{ ...TO_CHECK, fields: ["reasons"] }],
    });
    backend(draft({ ...reasons("Rule 3"), preview: [reason(4, "Rule 3")] }), () => ({
      json: {
        answer: "I have added it.",
        draft: draft({ ...reasons("Heard. Rule 3"), revision: 4, preview: [reason(4, "Heard."), reason(5, "Rule 3")] }),
      },
    }));
    open();
    await screen.findByText("(4) Rule 3");
    tab(/^Rules/);
    send("say the petitioner was heard");
    fireEvent.click(await screen.findByRole("button", { name: "Check and confirm the changes" }));
    expect(screen.getByLabelText("Reasons")).toHaveFocus();
    expect([...page().querySelectorAll(".pv-new")].map((p) => p.textContent)).toEqual(["(4) Heard."]);
  });

  it("answers a question with its pages, and sends it along with the next one", async () => {
    const answer = {
      answer: "Rule 4 fixes thirty days.",
      claims: [{ kind: "fact", text: "Rule 4 fixes thirty days.", source_ids: ["S1"] }],
      citations: [
        { source_id: "S1", chunk_id: "c1", page_start: 41, page_end: 41, section: "Rule 4", excerpt: "within thirty days",
          book: "Example Rules, 1990", document_id: "book-1" },
      ],
      dropped_claims: 0,
      interpreted_as: null,
    };
    const calls = backend(finished({ preview }), () => ({ json: { ...answer, draft: finished({ preview }) } }));
    open();
    fireEvent.click(await screen.findByLabelText(READ));
    send("what is the time limit?");
    const replies = screen.getByRole("log", { name: "Replies" });
    expect(await within(replies).findByLabelText("Source 1, p. 41")).toBeInTheDocument();
    expect(within(replies).getByRole("button", { name: "Open page 41" })).toBeInTheDocument();
    // The document is as it was: nothing is marked, and it need not be read again.
    expect(page().querySelectorAll(".pv-new")).toHaveLength(0);
    expect(screen.getByLabelText(READ)).toBeChecked();

    send("and for a lecturer?");
    await waitFor(() => expect(within(replies).getAllByText("Sources")).toHaveLength(2));
    expect(changes(calls)[1]).toMatchObject({
      message: "and for a lecturer?",
      earlier: [{ asked: "what is the time limit?", answer: "Rule 4 fixes thirty days." }],
    });
    press("Close the replies");
    expect(replies).toBeEmptyDOMElement();
  });

  it("keeps the message and the page when it cannot be sent", async () => {
    let reads = 0;
    installFakeApi((call) => {
      if (call.method === "POST") return apiError(503, "LLM_BUSY");
      if (call.path !== "/drafts/draft-1") return { json: [] };
      reads += 1;
      return reads > 1 ? apiError(503, "DB_UNAVAILABLE") : { json: draft({ preview }) };
    });
    open();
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
      if (call.path !== "/drafts/draft-1") return { json: [] };
      return { json: changed ? draft({ revision: 5, preview: [preview[1]!] }) : draft({ preview }) };
    });
    open();
    await screen.findByText("That, I have joined.");
    send("remove paragraph 2");
    expect(await screen.findByRole("alert")).toHaveTextContent("changed somewhere else");
    expect(screen.queryByText("That, I have joined.")).not.toBeInTheDocument();
  });

  it("waits until an open paragraph is saved, which it would overwrite", async () => {
    backend(draft({ preview }));
    open();
    await screen.findByText("That, I have joined.");
    press("Edit paragraph 1");
    expect(screen.getByPlaceholderText("Save or cancel the paragraph first")).toBeDisabled();
  });
});
