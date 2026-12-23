import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import App from "./App";
import type { AuthUser, ChatHistory, DocumentView, DraftSummary } from "./api/types";
import { AuthContext } from "./features/auth/AuthContext";
import {
  apiError,
  BOOK,
  chatResponse,
  CITATION,
  fakeChats,
  fakeDrafts,
  fakeTopics,
  installFakeApi as installApi,
  READY_DOC,
  renderWithClient,
} from "./test/utils";
import type { RecordedCall, Reply } from "./test/utils";

/** The whole app also asks for usage and starter topics; the fake backend answers those. */
const installFakeApi = (handler: (call: RecordedCall) => Reply) => installApi(handler, true);

vi.mock("./config", async (importOriginal) => {
  const original = await importOriginal<typeof import("./config")>();
  return { config: { ...original.config, pollIntervalMs: 20 } };
});

const DRAFT: DraftSummary = {
  id: "draft-1",
  order: "order.pdf",
  template: "speaking_order",
  title: "Speaking order",
  to_do: 2,
  created_at: "2026-02-01T00:00:00Z",
  updated_at: "2026-02-01T00:00:00Z",
  exported_at: null,
};

function selectDocument(id = READY_DOC.id) {
  localStorage.setItem("pdfrag.selectedDocument", id);
}

/** A fake backend with one document, answering chat with whatever `chat` returns. */
function backend(
  chat: (call: RecordedCall) => Reply,
  document: DocumentView = READY_DOC,
  saved: ChatHistory = { conversation_id: null, items: [] },
) {
  return installFakeApi((call) => {
    if (call.method === "GET" && call.path === "/documents") return { json: [document] };
    if (call.method === "GET" && call.path.startsWith("/chat/history")) return { json: saved };
    if (call.method === "GET" && call.path === `/documents/${document.id}`) return { json: document };
    if (call.method === "POST" && call.path === "/chat") return chat(call);
    throw new Error(`unexpected request: ${call.method} ${call.path}`);
  });
}

const message = () => screen.getByRole("textbox", { name: "Your message" });
const home = () => screen.getByRole("heading", { name: "What do you need today?" });

async function ask(user: ReturnType<typeof userEvent.setup>, text: string) {
  await user.type(await screen.findByRole("textbox", { name: "Your message" }), `${text}{Enter}`);
}

describe("with no document selected", () => {
  it("invites the user to upload one", async () => {
    installFakeApi(() => ({ json: [] }));
    renderWithClient(<App />);
    expect(home()).toBeInTheDocument();
    expect(await screen.findByText("No documents yet.")).toBeInTheDocument();
  });

  it("forgets a remembered document that no longer exists", async () => {
    selectDocument("gone");
    installFakeApi((call) =>
      call.path === "/documents" ? { json: [] } : apiError(404, "NOT_FOUND"),
    );
    renderWithClient(<App />);
    await waitFor(() => expect(localStorage.getItem("pdfrag.selectedDocument")).toBeNull());
  });
});

describe("a book built into the app", () => {
  const withBook = (documents: DocumentView[]) =>
    installFakeApi((call) => {
      if (call.path === "/documents") return { json: documents };
      if (call.path.startsWith("/chat/history")) return { json: { conversation_id: null, items: [] } };
      const found = documents.find((d) => call.path === `/documents/${d.id}`);
      if (found) return { json: found };
      if (call.path === "/chat") return { json: chatResponse() };
      throw new Error(`unexpected request: ${call.method} ${call.path}`);
    });

  it("answers a message from the new-chat page, with nothing to choose first", async () => {
    const calls = withBook([BOOK]);
    renderWithClient(<App />);
    expect(await screen.findByText(/only from The Example Manual \(555 pages\)/)).toBeInTheDocument();
    await ask(userEvent.setup(), "When may I appeal?");
    expect(await screen.findByRole("heading", { name: "The Example Manual" })).toBeInTheDocument();
    expect(await screen.findByText("Twenty days.")).toBeInTheDocument();
    expect(message()).toHaveValue("");
    expect(calls.find((c) => c.path === "/chat")?.body).toMatchObject({
      document_id: BOOK.id,
      message: "When may I appeal?",
      conversation_id: null,
    });
  });

  it("offers the three things to do, each ready to go on from", async () => {
    withBook([BOOK]);
    renderWithClient(<App />);
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: /^Find a rule/ }));
    expect(message()).toHaveValue("What leave can a teacher of an aided college take for maternity?");
    await waitFor(() => expect(message()).toHaveFocus());
    await user.click(screen.getByRole("button", { name: /^Write a letter ?Write/ }));
    expect(message()).toHaveValue("Write a show cause notice to a teacher who has been absent for 30 days");
    const chooser = vi.spyOn(screen.getByLabelText("Choose the court order (PDF)"), "click");
    await user.click(screen.getByRole("button", { name: /^Answer a court order/ }));
    expect(chooser).toHaveBeenCalledTimes(1);
  });

  it("keeps the message until the book has been read", async () => {
    withBook([{ ...BOOK, status: "processing", page_count: null }]);
    renderWithClient(<App />);
    expect(await screen.findByText(/The Example Manual is being prepared/)).toBeInTheDocument();
    await ask(userEvent.setup(), "When may I appeal?");
    expect(message()).toHaveValue("When may I appeal?");
    expect(screen.getByRole("button", { name: "Send" })).toBeDisabled();
  });

  it("is listed apart from the person's own documents", async () => {
    withBook([BOOK, READY_DOC]);
    renderWithClient(<App />);
    const books = await screen.findByRole("navigation", { name: "Rulebooks" });
    expect(within(books).getByRole("button", { name: "The Example Manual" })).toBeInTheDocument();
    const own = screen.getByRole("navigation", { name: "Your documents" });
    expect(within(own).getByRole("button", { name: "policy.pdf" })).toBeInTheDocument();
    expect(within(own).queryByRole("button", { name: "The Example Manual" })).not.toBeInTheDocument();
    const earlier = screen.getByRole("region", { name: "Continue" });
    expect(within(earlier).getByRole("button", { name: /policy\.pdf/ })).toBeInTheDocument();
    expect(within(earlier).queryByText("The Example Manual")).not.toBeInTheDocument();
  });
});

describe("uploading", () => {
  it("opens the new document and unlocks chat once it is processed", async () => {
    let polls = 0;
    installFakeApi((call) => {
      const processing = { ...READY_DOC, status: "processing" as const, page_count: null };
      if (call.method === "POST" && call.path === "/documents") {
        return { status: 202, json: { ...processing, duplicate: false } };
      }
      if (call.path === "/documents") return { json: [] };
      if (call.path.startsWith("/chat/history")) return { json: { conversation_id: null, items: [] } };
      polls += 1;
      return { json: polls < 3 ? processing : READY_DOC };
    });
    renderWithClient(<App />);

    await userEvent
      .setup()
      .upload(
        screen.getByLabelText("Choose a PDF file"),
        new File(["%PDF-1.7"], "policy.pdf", { type: "application/pdf" }),
      );

    expect(await screen.findByRole("heading", { name: "policy.pdf" })).toBeInTheDocument();
    expect(await screen.findByText(/Reading/)).toBeInTheDocument();
    expect(message()).toBeDisabled();

    await waitFor(() => expect(message()).toBeEnabled());
    expect(screen.queryByText(/Reading/)).not.toBeInTheDocument();
  });

  it("explains a document that failed to process", async () => {
    selectDocument();
    backend(() => ({ json: {} }), {
      ...READY_DOC,
      status: "failed",
      error: "No text could be extracted.",
    });
    renderWithClient(<App />);
    expect(await screen.findByRole("alert")).toHaveTextContent("No text could be extracted.");
    expect(message()).toBeDisabled();
  });
});

describe("the new-chat page", () => {
  it("asks for a PDF while there is nothing to answer from", async () => {
    installFakeApi(() => ({ json: [] }));
    renderWithClient(<App />);

    expect(await screen.findByText("Add a PDF to begin. Answers come only from it.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Find a rule/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Continue" })).not.toBeInTheDocument();
    await ask(userEvent.setup(), "How many days?");
    expect(screen.getByText("Add a PDF first, then send. Your message is kept.")).toBeInTheDocument();
    expect(message()).toHaveValue("How many days?");
  });

  it("goes on with earlier chats, drafts and documents, the newest first", async () => {
    fakeDrafts.push(DRAFT);
    fakeChats.push({ id: "conv-9", title: "Maternity leave", last_message_at: "2026-03-01T00:00:00Z" });
    installFakeApi((call) => {
      if (call.path === "/documents") return { json: [BOOK, READY_DOC] };
      if (call.path === `/documents/${BOOK.id}`) return { json: BOOK };
      if (call.path.startsWith("/chat/history")) {
        const items = [{ role: "user", text: "Is it paid?", order: null, response: null }];
        return { json: { conversation_id: "conv-9", items } };
      }
      throw new Error(`unexpected request: ${call.method} ${call.path}`);
    });
    renderWithClient(<App />);

    const earlier = await screen.findByRole("region", { name: "Continue" });
    await within(earlier).findByText("Maternity leave");
    const names = within(earlier).getAllByRole("button").map((row) => row.textContent);
    expect(names).toEqual([
      expect.stringMatching(/^Maternity leaveChat/),
      expect.stringMatching(/^Speaking order2 to do/),
      expect.stringMatching(/^policy\.pdf3 pages/),
    ]);
    await userEvent.setup().click(within(earlier).getByText("Maternity leave"));
    expect(await screen.findByText("Is it paid?")).toBeInTheDocument();
  });

  it("shows how many messages are left today", async () => {
    installFakeApi(() => ({ json: [] }));
    renderWithClient(<App />);

    expect(await screen.findByText("96 of 100 messages left today")).toBeInTheDocument();
  });
});

describe("starter questions", () => {
  it("offers the document's own topics and asks about the one picked", async () => {
    selectDocument();
    fakeTopics.push("Annual Leave", "Sick Leave");
    const calls = backend(() => ({ json: chatResponse() }));
    renderWithClient(<App />);

    await userEvent.setup().click(await screen.findByRole("button", { name: "Sick Leave" }));

    expect(await screen.findByText("Twenty days.")).toBeInTheDocument();
    expect(calls.find((c) => c.path === "/chat")?.body).toMatchObject({ message: "Sick Leave" });
  });
});

describe("asking questions", () => {
  it("shows the answer with its sources", async () => {
    selectDocument();
    const calls = backend(() => ({ json: chatResponse() }));
    renderWithClient(<App />);
    const user = userEvent.setup();

    await ask(user, "How many days of annual leave?");

    expect(await screen.findByText("Twenty days.")).toBeInTheDocument();
    expect(screen.getByText("How many days of annual leave?")).toBeInTheDocument();
    const chatCall = calls.find((c) => c.path === "/chat");
    expect(chatCall?.body).toEqual({
      document_id: "doc-1",
      message: "How many days of annual leave?",
      conversation_id: null,
      // The server needs the user's time zone to know what "today" is for them.
      timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
    });

    await user.click(screen.getByText("Annual Leave"));
    expect(screen.getByText(CITATION.excerpt)).toBeVisible();
  });

  it("keeps the conversation going with the server's conversation id", async () => {
    selectDocument();
    const calls = backend(() => ({ json: chatResponse() }));
    renderWithClient(<App />);
    const user = userEvent.setup();

    await ask(user, "First question");
    await screen.findByText("Twenty days.");
    await ask(user, "Second question");
    await waitFor(() => expect(calls.filter((c) => c.path === "/chat")).toHaveLength(2));

    expect(calls.filter((c) => c.path === "/chat")[1]?.body).toMatchObject({
      conversation_id: "conv-1",
    });
  });

  it("says plainly when the document doesn't cover the question", async () => {
    selectDocument();
    backend(() => ({
      json: chatResponse({
        kind: "insufficient_context",
        answer: "I looked through this document and didn't find anything on that.",
        citations: [],
      }),
    }));
    renderWithClient(<App />);
    await ask(userEvent.setup(), "Who won the World Cup?");

    expect(await screen.findByText(/didn't find anything on that/)).toBeInTheDocument();
    expect(screen.queryByText("Sources")).not.toBeInTheDocument();
  });

  it("offers example prompts that fill the message box", async () => {
    selectDocument();
    backend(() => ({ json: chatResponse() }));
    renderWithClient(<App />);
    await userEvent.setup().click(
      await screen.findByRole("button", { name: "Write a letter based on this document" }),
    );
    expect(message()).toHaveValue("Write a letter based on this document");
  });
});

describe("writing a letter", () => {
  const needsInfo = chatResponse({
    kind: "letter_needs_info",
    answer: "To write this letter I need a few details:\n- Your full name?\n- Which dates?",
    questions: ["Your full name?", "Which dates?"],
    citations: [],
  });
  const ready = chatResponse({
    kind: "letter_ready",
    answer: "Dear Sir,\nLeave needs notice. I am Asha.",
    letter: [
      { tag: "FORMAL", text: "Dear Sir,\n", citations: [] },
      { tag: "DOC", text: "Leave needs notice.", citations: [CITATION] },
      { tag: "USER", text: "I am Asha.", citations: [] },
    ],
  });

  it("does not blame the document when a draft fails the checks", async () => {
    selectDocument();
    backend(() => ({
      json: chatResponse({ kind: "letter_rejected", answer: "I wrote a draft.", citations: [] }),
    }));
    renderWithClient(<App />);
    await ask(userEvent.setup(), "Write a letter");
    expect(await screen.findByText("Letter not finished")).toBeInTheDocument();
    expect(screen.queryByText(/didn't find anything/)).not.toBeInTheDocument();
  });

  it("asks for missing details, then shows the finished letter", async () => {
    selectDocument();
    const replies = [needsInfo, ready];
    const calls = backend(() => ({ json: replies.shift() }));
    renderWithClient(<App />);
    const user = userEvent.setup();

    await ask(user, "Write a leave letter");
    expect(await screen.findByText("To write this letter I need a few details:")).toBeInTheDocument();
    expect(screen.getByText("Your full name?")).toBeInTheDocument();
    expect(message()).toHaveAttribute("placeholder", "Type the details asked for above…");

    await ask(user, "I am Asha, 3 to 7 March");
    const body = await screen.findByTestId("letter-body");
    expect(within(body).getByText("Leave needs notice.")).toHaveClass("seg-doc");
    expect(within(body).getByText("I am Asha.")).toHaveClass("seg-user");
    expect(screen.getByRole("button", { name: "Copy letter" })).toBeInTheDocument();

    const chatCalls = calls.filter((c) => c.path === "/chat");
    expect(chatCalls[1]?.body).toMatchObject({ conversation_id: "conv-1" });
  });
});

describe("when something goes wrong", () => {
  it("shows a friendly message and lets the user retry without retyping", async () => {
    selectDocument();
    let attempt = 0;
    const calls = backend(() => {
      attempt += 1;
      return attempt === 1 ? apiError(503, "LLM_BUSY") : { json: chatResponse() };
    });
    renderWithClient(<App />);
    const user = userEvent.setup();

    await ask(user, "How many days?");
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("The assistant is busy right now");
    expect(alert).toHaveTextContent("req-123");

    await user.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Twenty days.")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.getAllByText("How many days?")).toHaveLength(1);
    expect(calls.filter((c) => c.path === "/chat")).toHaveLength(2);
  });

  it("does not offer retry for an error that retrying cannot fix", async () => {
    selectDocument();
    backend(() => apiError(409, "EMBEDDING_MISMATCH"));
    renderWithClient(<App />);
    await ask(userEvent.setup(), "Anything");

    expect(await screen.findByRole("alert")).toHaveTextContent("needs to be added again");
    expect(screen.queryByRole("button", { name: "Try again" })).not.toBeInTheDocument();
  });

  it("reports an unreachable server", async () => {
    selectDocument();
    let chatCalls = 0;
    installFakeApi((call) => {
      if (call.path === "/documents") return { json: [READY_DOC] };
      if (call.path === "/documents/doc-1") return { json: READY_DOC };
      if (call.path.startsWith("/chat/history")) return { json: { conversation_id: null, items: [] } };
      chatCalls += 1;
      throw new TypeError("Failed to fetch");
    });
    renderWithClient(<App />);
    await ask(userEvent.setup(), "Hello");

    // One resend with the same Idempotency-Key, a second later, before giving up.
    expect(await screen.findByRole("alert", {}, { timeout: 3000 })).toHaveTextContent(
      "Couldn't connect",
    );
    expect(chatCalls).toBe(2);
  });
});

describe("clarifying questions", () => {
  const ask_ = chatResponse({
    kind: "clarification",
    answer: "Which subject do you mean?",
    options: ["Operating Systems", "Machine Learning"],
    citations: [],
  });
  const answered = chatResponse({
    answer: "Five modules.",
    interpreted_as: "What is the syllabus of Operating Systems (OS)?",
  });

  it("offers the options as buttons and sends the chosen one as the next message", async () => {
    selectDocument();
    const replies = [ask_, answered];
    const calls = backend(() => ({ json: replies.shift() }));
    renderWithClient(<App />);
    const user = userEvent.setup();

    await ask(user, "os");
    expect(await screen.findByText("Which subject do you mean?")).toBeInTheDocument();
    expect(message()).toHaveAttribute(
      "placeholder",
      "Pick an option above, or type your own answer…",
    );

    await user.click(screen.getByRole("button", { name: "Operating Systems" }));

    expect(await screen.findByText("Five modules.")).toBeInTheDocument();
    const chatCalls = calls.filter((c) => c.path === "/chat");
    expect(chatCalls[1]?.body).toMatchObject({
      message: "Operating Systems",
      conversation_id: "conv-1",
    });
    expect(screen.getByText(/Understood as: What is the syllabus of Operating Systems/)).toBeVisible();
    // The question has been answered, so its options can no longer be picked.
    expect(screen.getByRole("button", { name: "Machine Learning" })).toBeDisabled();
  });

  it("does not show an 'understood as' line when the question was not rephrased", async () => {
    selectDocument();
    backend(() => ({ json: chatResponse() }));
    renderWithClient(<App />);
    await ask(userEvent.setup(), "How many days?");
    await screen.findByText("Twenty days.");
    expect(screen.queryByText(/Understood as/)).not.toBeInTheDocument();
  });
});

describe("small talk", () => {
  it("shows a plain reply whose topics can be clicked", async () => {
    selectDocument();
    const replies = [
      chatResponse({
        kind: "chat",
        answer: "Hello! Ask me anything.",
        options: ["Parking"],
        citations: [],
      }),
      chatResponse(),
    ];
    const calls = backend(() => ({ json: replies.shift() }));
    renderWithClient(<App />);
    const user = userEvent.setup();

    await ask(user, "hi");
    expect(await screen.findByText("Hello! Ask me anything.")).toBeInTheDocument();
    expect(screen.queryByText("Which one do you mean?")).not.toBeInTheDocument();
    expect(screen.queryByText(/didn't find anything/)).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Parking" }));
    expect(await screen.findByText("Twenty days.")).toBeInTheDocument();
    expect(calls.filter((c) => c.path === "/chat")[1]?.body).toMatchObject({ message: "Parking" });
  });
});

describe("a visitor who has not signed in", () => {
  function renderAsGuest() {
    const openSignIn = vi.fn();
    const calls = installFakeApi(() => apiError(401, "UNAUTHENTICATED"));
    renderWithClient(
      <AuthContext.Provider value={{ user: null, isGuest: true, openSignIn }}>
        <App />
      </AuthContext.Provider>,
    );
    return { openSignIn, calls };
  }

  it("lands in the chat without any request for documents", () => {
    selectDocument();
    const { openSignIn, calls } = renderAsGuest();
    expect(home()).toBeInTheDocument();
    expect(message()).toBeEnabled();
    expect(openSignIn).not.toHaveBeenCalled();
    expect(calls).toHaveLength(0);
  });

  it("is asked to sign in on sending, and keeps the message", async () => {
    const { openSignIn, calls } = renderAsGuest();
    await ask(userEvent.setup(), "What is the notice period?");
    expect(openSignIn).toHaveBeenCalledTimes(1);
    expect(message()).toHaveValue("What is the notice period?");
    expect(calls).toHaveLength(0);
  });

  it("is asked to sign in before uploading", async () => {
    const { openSignIn, calls } = renderAsGuest();
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Upload a PDF" }));
    expect(openSignIn).toHaveBeenCalledTimes(1);
    await user.upload(
      screen.getByLabelText("Choose a PDF file"),
      new File(["%PDF-1.7"], "policy.pdf", { type: "application/pdf" }),
    );
    expect(openSignIn).toHaveBeenCalledTimes(2);
    expect(calls).toHaveLength(0);
  });
});

describe("the sidebar", () => {
  it("opens a document's chat with the message typed before choosing it", async () => {
    backend(() => ({ json: chatResponse() }));
    renderWithClient(<App />);
    const user = userEvent.setup();

    await ask(user, "How many days?");
    expect(screen.getByText(/Your message is kept/)).toBeInTheDocument();
    await user.click(await screen.findByRole("button", { name: "policy.pdf" }));

    expect(await screen.findByRole("heading", { name: "policy.pdf" })).toBeInTheDocument();
    expect(message()).toHaveValue("How many days?");
  });

  it("shows the documents page and returns to a new chat", async () => {
    selectDocument();
    backend(() => ({ json: chatResponse() }));
    renderWithClient(<App />);
    const user = userEvent.setup();

    await user.click(await screen.findByRole("button", { name: /^Documents/ }));
    expect(screen.getByRole("heading", { name: "Documents" })).toBeInTheDocument();
    expect(await screen.findByRole("button", { name: "Delete policy.pdf" })).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "New chat" }));
    expect(home()).toBeInTheDocument();
  });

  it("keeps an unsent message and the chat behind the other pages", async () => {
    selectDocument();
    const calls = backend(() => ({ json: chatResponse() }));
    renderWithClient(<App />);
    const user = userEvent.setup();
    await user.type(await screen.findByRole("textbox", { name: "Your message" }), "Half a sen");
    await user.click(screen.getByRole("button", { name: /^Documents/ }));
    expect(screen.queryByRole("textbox", { name: "Your message" })).not.toBeInTheDocument();
    await user.click(within(screen.getByRole("navigation", { name: "Your documents" })).getByRole("button"));
    expect(message()).toHaveValue("Half a sen");
    expect(calls.filter((c) => c.path.startsWith("/chat/history"))).toHaveLength(1);
  });

  it("starts a letter in the message box", async () => {
    selectDocument();
    backend(() => ({ json: chatResponse() }));
    renderWithClient(<App />);
    await screen.findByRole("heading", { name: "policy.pdf" });
    await userEvent.setup().click(screen.getByRole("button", { name: "Write a letter" }));
    expect(message()).toHaveValue("Write a letter ");
  });

  it("can be closed and opened again", async () => {
    installFakeApi(() => ({ json: [] }));
    renderWithClient(<App />);
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Close sidebar" }));
    expect(screen.queryByRole("button", { name: "New chat" })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Open sidebar" }));
    expect(screen.getByRole("button", { name: "New chat" })).toBeInTheDocument();
  });

  it("starts a conversation over with no link to the old one", async () => {
    selectDocument();
    const calls = backend(() => ({ json: chatResponse() }));
    renderWithClient(<App />);
    const user = userEvent.setup();
    await ask(user, "First question");
    await screen.findByText("Twenty days.");

    await user.click(screen.getByRole("button", { name: "Start a new chat" }));
    expect(screen.queryByText("Twenty days.")).not.toBeInTheDocument();
    await ask(user, "Second question");
    await screen.findByText("Twenty days.");

    expect(calls.filter((c) => c.path === "/chat")[1]?.body).toMatchObject({
      conversation_id: null,
    });
  });
});

describe("the browser's own buttons", () => {
  const back = () => {
    window.history.back();
  };

  it("go back and forward inside the app", async () => {
    selectDocument();
    backend(() => ({ json: chatResponse() }));
    renderWithClient(<App />);
    const user = userEvent.setup();
    await screen.findByRole("heading", { name: "policy.pdf" });
    await user.click(screen.getByRole("button", { name: /^Documents/ }));
    await user.click(screen.getByRole("button", { name: /^Documents/ })); // twice is still one step
    await user.click(screen.getByRole("button", { name: "New chat" }));
    expect(home()).toBeInTheDocument();
    back();
    expect(await screen.findByRole("heading", { name: "Documents" })).toBeInTheDocument();
    back();
    expect(await screen.findByRole("heading", { name: "policy.pdf" })).toBeInTheDocument();
    window.history.forward();
    expect(await screen.findByRole("heading", { name: "Documents" })).toBeInTheDocument();
  });

  it("find the same page after a reload, but not that of another person", async () => {
    backend(() => ({ json: chatResponse() }));
    const first = renderWithClient(<App />);
    await userEvent.setup().click(screen.getByRole("button", { name: /^Documents/ }));
    first.unmount();

    const again = renderWithClient(<App />);
    expect(screen.getByRole("heading", { name: "Documents" })).toBeInTheDocument();
    again.unmount();

    const user = { id: "someone-else", name: "Asha", email: "a@example.org", is_admin: false };
    renderWithClient(
      <AuthContext.Provider
        value={{ user: user as unknown as AuthUser, isGuest: false, openSignIn: vi.fn() }}
      >
        <App />
      </AuthContext.Provider>,
    );
    expect(home()).toBeInTheDocument();
  });
});

describe("motion", () => {
  it("shows that it is searching, and animates only messages that arrive while watching", async () => {
    selectDocument();
    let answer: () => void = () => undefined;
    const held = new Promise<void>((resolve) => (answer = resolve));
    const calls = backend(() => ({ json: chatResponse() }));
    const reply = globalThis.fetch;
    vi.stubGlobal("fetch", async (...args: Parameters<typeof fetch>) => {
      if (String(args[0]).endsWith("/chat")) await held;
      return reply(...args);
    });
    renderWithClient(<App />);
    const user = userEvent.setup();

    await ask(user, "How many days?");
    expect(await screen.findByText("Searching your document…")).toBeInTheDocument();
    answer();
    const text = await screen.findByText("Twenty days.");
    expect(text.closest(".turn")).toHaveClass("turn-new");
    const scrolled = vi.mocked(Element.prototype.scrollIntoView);
    expect(scrolled.mock.lastCall).toEqual([{ block: "start" }]);
    expect(scrolled.mock.instances.at(-1)).toBe(text.closest(".turn"));
    expect(screen.queryByText("Searching your document…")).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "New chat" }));
    await user.click(await screen.findByRole("button", { name: "policy.pdf" }));
    expect((await screen.findByText("Twenty days.")).closest(".turn")).not.toHaveClass("turn-new");
    expect(calls.filter((call) => call.path === "/chat")).toHaveLength(1);
  });
});

describe("saved chats", () => {
  const saved: ChatHistory = {
    conversation_id: "conv-9",
    items: [
      { role: "user", text: "How many days?", order: null, response: null },
      {
        role: "assistant",
        text: "Twenty days.",
        order: null,
        response: chatResponse({ conversation_id: "conv-9", message_id: "msg-9" }),
      },
      { role: "user", text: "Write a letter", order: null, response: null },
      {
        role: "assistant",
        text: "Dear Sir",
        order: null,
        response: chatResponse({
          kind: "letter_ready",
          answer: "Dear Sir, thank you.",
          citations: [],
          letter: [
            { tag: "FORMAL", text: "Dear Sir,", citations: [] },
            { tag: "USER", text: "thank you.", citations: [] },
          ],
          conversation_id: "conv-9",
          message_id: "msg-10",
        }),
      },
    ],
  };

  it("come back when the document is opened again, and are carried on from", async () => {
    selectDocument();
    const calls = backend(() => ({ json: chatResponse({ conversation_id: "conv-9" }) }), READY_DOC, saved);
    renderWithClient(<App />);
    const user = userEvent.setup();

    expect(await screen.findByText("How many days?")).toBeInTheDocument();
    expect(screen.getByText("Twenty days.")).toBeInTheDocument();
    expect(screen.getByTestId("letter-body")).toHaveTextContent("Dear Sir, thank you.");
    expect(screen.queryByText("Ask about this document")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Start a new chat" })).toBeInTheDocument();

    await ask(user, "And the notice period?");
    await screen.findAllByText("Twenty days.");
    expect(calls.find((c) => c.path === "/chat")?.body).toMatchObject({ conversation_id: "conv-9" });
    expect(calls.filter((c) => c.path.startsWith("/chat/history"))).toHaveLength(1);
  });

  it("are not animated again and are loaded once per document", async () => {
    selectDocument();
    const calls = backend(() => ({ json: chatResponse() }), READY_DOC, saved);
    renderWithClient(<App />);
    const user = userEvent.setup();

    expect((await screen.findByText("Twenty days.")).closest(".turn")).not.toHaveClass("turn-new");
    await user.click(screen.getByRole("button", { name: "New chat" }));
    await user.click(await screen.findByRole("button", { name: "policy.pdf" }));
    expect(await screen.findByText("Twenty days.")).toBeInTheDocument();
    expect(calls.filter((c) => c.path.startsWith("/chat/history"))).toHaveLength(1);
  });

  it("start empty when nothing was saved", async () => {
    selectDocument();
    backend(() => ({ json: chatResponse() }));
    renderWithClient(<App />);
    expect(await screen.findByText("Ask about this document")).toBeInTheDocument();
  });

  it("show a letter saved without its colours as plain text", async () => {
    selectDocument();
    const old: ChatHistory = {
      conversation_id: "conv-1",
      items: [
        {
          role: "assistant",
          text: "Dear Sir",
          order: null,
          response: chatResponse({ kind: "letter_ready", answer: "Dear Sir, old letter.", citations: [], letter: null }),
        },
      ],
    };
    backend(() => ({ json: chatResponse() }), READY_DOC, old);
    renderWithClient(<App />);
    expect(await screen.findByTestId("letter-body")).toHaveTextContent("Dear Sir, old letter.");
    expect(screen.queryByRole("list", { name: "What the colours mean" })).not.toBeInTheDocument();
  });

  it("can be asked for again when they could not be loaded", async () => {
    selectDocument();
    let failing = true;
    installFakeApi((call) => {
      if (call.path === "/documents") return { json: [READY_DOC] };
      if (call.path === `/documents/${READY_DOC.id}`) return { json: READY_DOC };
      if (call.path.startsWith("/chat/history")) {
        return failing ? apiError(503, "DB_UNAVAILABLE") : { json: saved };
      }
      throw new Error(call.path);
    });
    renderWithClient(<App />);
    const retry = await screen.findByRole("button", { name: "Try again" });
    expect(screen.queryByRole("textbox", { name: "Your message" })).not.toBeInTheDocument();
    failing = false;
    await userEvent.setup().click(retry);
    expect(await screen.findByText("How many days?")).toBeInTheDocument();
  });
});
