import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import App from "./App";
import type { DocumentView } from "./api/types";
import {
  apiError,
  chatResponse,
  CITATION,
  installFakeApi,
  READY_DOC,
  renderWithClient,
} from "./test/utils";
import type { RecordedCall, Reply } from "./test/utils";

vi.mock("./config", async (importOriginal) => {
  const original = await importOriginal<typeof import("./config")>();
  return { config: { ...original.config, pollIntervalMs: 20 } };
});

function selectDocument(id = READY_DOC.id) {
  localStorage.setItem("pdfrag.selectedDocument", id);
}

/** A fake backend with one document, answering chat with whatever `chat` returns. */
function backend(chat: (call: RecordedCall) => Reply, document: DocumentView = READY_DOC) {
  return installFakeApi((call) => {
    if (call.method === "GET" && call.path === "/documents") return { json: [document] };
    if (call.method === "GET" && call.path === `/documents/${document.id}`) return { json: document };
    if (call.method === "POST" && call.path === "/chat") return chat(call);
    throw new Error(`unexpected request: ${call.method} ${call.path}`);
  });
}

const message = () => screen.getByRole("textbox", { name: "Your message" });

async function ask(user: ReturnType<typeof userEvent.setup>, text: string) {
  await user.type(await screen.findByRole("textbox", { name: "Your message" }), `${text}{Enter}`);
}

describe("with no document selected", () => {
  it("invites the user to upload one", async () => {
    installFakeApi(() => ({ json: [] }));
    renderWithClient(<App />);
    expect(screen.getByRole("heading", { name: "Chat with your PDF" })).toBeInTheDocument();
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

describe("uploading", () => {
  it("opens the new document and unlocks chat once it is processed", async () => {
    let polls = 0;
    installFakeApi((call) => {
      const processing = { ...READY_DOC, status: "processing" as const, page_count: null };
      if (call.method === "POST" && call.path === "/documents") {
        return { status: 202, json: { ...processing, duplicate: false } };
      }
      if (call.path === "/documents") return { json: [] };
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
        answer: "I can't find this in the uploaded document, so I can't answer it.",
        citations: [],
      }),
    }));
    renderWithClient(<App />);
    await ask(userEvent.setup(), "Who won the World Cup?");

    expect(await screen.findByText("Not found in the document")).toBeInTheDocument();
    expect(screen.getByText(/can't find this in the uploaded document/)).toBeInTheDocument();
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
    expect(screen.queryByText("Not found in the document")).not.toBeInTheDocument();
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
    expect(alert).toHaveTextContent("The AI service is busy right now");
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

    expect(await screen.findByRole("alert")).toHaveTextContent("different AI model");
    expect(screen.queryByRole("button", { name: "Try again" })).not.toBeInTheDocument();
  });

  it("reports an unreachable server", async () => {
    selectDocument();
    let chatCalls = 0;
    installFakeApi((call) => {
      if (call.path === "/documents") return { json: [READY_DOC] };
      if (call.path === "/documents/doc-1") return { json: READY_DOC };
      chatCalls += 1;
      throw new TypeError("Failed to fetch");
    });
    renderWithClient(<App />);
    await ask(userEvent.setup(), "Hello");

    expect(await screen.findByRole("alert")).toHaveTextContent("Couldn't reach the server");
    expect(chatCalls).toBe(1);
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
