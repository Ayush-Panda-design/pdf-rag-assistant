import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import App from "../../App";
import type { ChatHistory } from "../../api/types";
import { BOOK, chatResponse, CITATION, fakeChats, installFakeApi, READY_DOC, renderWithClient } from "../../test/utils";
import type { RecordedCall } from "../../test/utils";
import { markPassage } from "../documents/PageViewer";

vi.mock("../../config", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../config")>();
  return { config: { ...original.config, pollIntervalMs: 20 } };
});

const ORDER = { ...READY_DOC, id: "order-1", filename: "order.pdf" };
const RULE = { ...CITATION, book: BOOK.filename, document_id: null, page_start: 3, page_end: 3, excerpt: "Full pension is payable after thirty years." };

function manual(reply = chatResponse(), saved: Record<string, ChatHistory> = {}): RecordedCall[] {
  localStorage.setItem("pdfrag.selectedDocument", BOOK.id);
  return installFakeApi((call) => {
    if (call.method === "POST" && call.path === "/documents") return { json: ORDER };
    if (call.method === "POST" && call.path === "/chat") return { json: reply };
    if (call.path === "/documents") return { json: [BOOK] };
    if (call.path === `/documents/${BOOK.id}`) return { json: BOOK };
    if (call.path === `/documents/${ORDER.id}`) return { json: ORDER };
    if (call.path === `/documents/${BOOK.id}/pages/3`) {
      return { json: { page: 3, page_count: 555, text: `5. (1) ${RULE.excerpt} (2) Otherwise less.` } };
    }
    if (call.path.startsWith("/chat/history")) {
      const id = new URLSearchParams(call.path.split("?")[1]).get("conversation_id") ?? "latest";
      return { json: saved[id] ?? { conversation_id: null, items: [] } };
    }
    throw new Error(`unexpected request: ${call.method} ${call.path}`);
  }, true);
}

const sent = (calls: RecordedCall[]) => calls.filter((c) => c.path === "/chat").map((c) => c.body);

describe("attaching a court order in the manual's chat", () => {
  it("uploads it, sends it with the message and shows it there", async () => {
    const calls = manual();
    renderWithClient(<App />);
    const user = userEvent.setup();
    const file = new File(["%PDF-1.7"], "order.pdf", { type: "application/pdf" });
    await user.upload(await screen.findByLabelText("Choose the court order (PDF)"), file);
    const send = screen.getByRole("button", { name: "Send" });
    await waitFor(() => expect(send).toBeEnabled());
    await user.click(send);
    await screen.findByText("Twenty days.");
    expect(sent(calls)).toEqual([
      expect.objectContaining({ order_id: "order-1", message: "Prepare the document this order needs" }),
    ]);
    expect(screen.getByText("order.pdf")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Remove order.pdf" })).not.toBeInTheDocument();
  });

  it("says in plain words when the file cannot be used", async () => {
    manual();
    renderWithClient(<App />);
    const file = new File(["x"], "order.docx", { type: "application/msword" });
    await userEvent
      .setup({ applyAccept: false })
      .upload(await screen.findByLabelText("Choose the court order (PDF)"), file);
    expect(await screen.findByRole("alert")).toHaveTextContent(/PDF/);
  });
});

describe("a rule that may not fit", () => {
  it("is asked about with its page, and answered with one click", async () => {
    const calls = manual(
      chatResponse({
        kind: "draft_ready",
        answer: "I have prepared this: Speaking order.",
        rule_question: "Was the college under the Direct Payment system?",
        options: ["Yes, use Rule 5(1), page 3", "No, leave out Rule 5(1), page 3"],
        citations: [RULE],
        draft: { id: "d1", template: "speaking_order", title: "Speaking order", document_id: null },
      }),
    );
    renderWithClient(<App />);
    const user = userEvent.setup();
    await user.type(await screen.findByRole("textbox", { name: "Your message" }), "Write the order{Enter}");
    expect(await screen.findByText("Was the college under the Direct Payment system?")).toBeInTheDocument();

    // As in newer browsers, where scrolling returns a promise: closing the page must still work.
    const scroll = vi.fn(() => Promise.resolve());
    Element.prototype.scrollIntoView = scroll as unknown as Element["scrollIntoView"];
    await user.click(screen.getByRole("button", { name: "Open page 3" }));
    const page = await screen.findByRole("dialog", { name: `Page 3 of ${BOOK.filename}` });
    await waitFor(() => expect(page.querySelector("mark")).toHaveTextContent(RULE.excerpt));
    await user.click(screen.getByRole("button", { name: "Close the page" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(scroll).toHaveBeenCalled();

    await user.click(screen.getByRole("button", { name: "Yes, use Rule 5(1), page 3" }));
    await waitFor(() => expect(sent(calls)).toHaveLength(2));
    expect(sent(calls)[1]).toMatchObject({ message: "Yes, use Rule 5(1), page 3" });
  });

  it("marks the passage even when it runs over from another page", () => {
    const words = "one two three four five six seven eight nine ten eleven twelve thirteen";
    expect(markPassage(`${words.replace(/ /g, "\n")} end`, words)[1]).not.toBe("");
    expect(markPassage("eight nine ten eleven twelve thirteen after", words)[1]).toBe("");
    expect(markPassage("nothing alike", words)).toEqual(["nothing alike", "", ""]);
  });
});

describe("several chats about the manual", () => {
  it("lists earlier chats and opens one in place of the current", async () => {
    const at = "2026-12-20T10:00:00Z";
    fakeChats.push(
      { id: "c-2", title: "Maternity leave letter", last_message_at: at },
      { id: "c-1", title: "Pension case of 2023", last_message_at: at },
    );
    const chat = (id: string, text: string): ChatHistory => ({
      conversation_id: id,
      items: [{ role: "user", text, order: null, response: null }],
    });
    const calls = manual(chatResponse({ conversation_id: "c-1" }), {
      latest: chat("c-2", "Maternity leave letter"),
      "c-1": chat("c-1", "Pension case of 2023"),
    });
    renderWithClient(<App />);
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Your chats" }));
    expect(screen.getByRole("menuitem", { name: /Maternity/ })).toHaveAttribute("aria-current", "true");
    await user.click(screen.getByRole("menuitem", { name: /Pension case/ }));
    expect(await screen.findByText("Pension case of 2023")).toBeInTheDocument();
    expect(screen.queryByText("Maternity leave letter")).not.toBeInTheDocument();
    await user.type(screen.getByRole("textbox", { name: "Your message" }), "Go on{Enter}");
    await screen.findByText("Twenty days.");
    expect(sent(calls)[0]).toMatchObject({ conversation_id: "c-1" });
  });

  it("starts a new one with a message from the new-chat page", async () => {
    const saved: ChatHistory = {
      conversation_id: "c-1",
      items: [{ role: "user", text: "An old question", order: null, response: null }],
    };
    const calls = manual(chatResponse(), { latest: saved });
    renderWithClient(<App />);
    const user = userEvent.setup();
    expect(await screen.findByText("An old question")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "New chat" }));
    await screen.findByRole("heading", { name: "What do you need today?" });
    await user.type(screen.getByRole("textbox", { name: "Your message" }), "A new question{Enter}");
    expect(await screen.findByText("Twenty days.")).toBeInTheDocument();
    expect(screen.queryByText("An old question")).not.toBeInTheDocument();
    expect(sent(calls)).toEqual([
      expect.objectContaining({ document_id: BOOK.id, conversation_id: null, message: "A new question" }),
    ]);
  });
});
