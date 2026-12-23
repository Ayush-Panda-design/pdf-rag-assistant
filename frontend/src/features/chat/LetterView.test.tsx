import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { chatResponse, CITATION } from "../../test/utils";
import { LetterView, separator } from "./LetterView";

const LETTER = chatResponse({
  kind: "letter_ready",
  answer: "Dear Sir,\nLeave needs two weeks notice. I am Asha.\nYours faithfully,",
  letter: [
    { tag: "FORMAL", text: "Dear Sir,\n", citations: [] },
    { tag: "DOC", text: "Leave needs two weeks notice.", citations: [CITATION] },
    { tag: "USER", text: "I am Asha.", citations: [] },
    { tag: "FORMAL", text: "\nYours faithfully,", citations: [] },
  ],
});

describe("separator", () => {
  it("adds a space between segments unless a line break is already there", () => {
    expect(separator("Hello.", "World.")).toBe(" ");
    expect(separator("Dear Sir,\n", "Text")).toBe("");
    expect(separator("Text", "\nRegards")).toBe("");
  });

  it("adds no space before closing punctuation or after an opening bracket", () => {
    expect(separator("the 5th semester", ".")).toBe("");
    expect(separator("parsing", ", and")).toBe("");
    expect(separator("(", "note")).toBe("");
    expect(separator("Text", "(note)")).toBe(" ");
  });
});

describe("LetterView", () => {
  it("shows what to check before sending, above the letter", () => {
    const warned = chatResponse({
      ...LETTER,
      issues: ["Only confirmed employees may ask, and you said you are on probation."],
    });
    render(<LetterView response={warned} />);
    const note = screen.getByRole("complementary", { name: "Before you send this" });
    expect(note).toHaveTextContent("you said you are on probation");
    expect(note.compareDocumentPosition(screen.getByTestId("letter-body"))).toBe(
      Node.DOCUMENT_POSITION_FOLLOWING,
    );
  });

  it("shows no note when nothing is wrong", () => {
    render(<LetterView response={LETTER} />);
    expect(screen.queryByRole("complementary")).not.toBeInTheDocument();
  });

  it("marks each segment by where it came from", () => {
    render(<LetterView response={LETTER} />);
    expect(screen.getByText("Leave needs two weeks notice.")).toHaveClass("seg-doc");
    expect(screen.getByText("I am Asha.")).toHaveClass("seg-user");
    expect(screen.getByText("Dear Sir,")).toHaveClass("seg-formal");
  });

  it("explains the markings and gives hover detail for document text", () => {
    render(<LetterView response={LETTER} />);
    const legend = screen.getByRole("list", { name: "What the colours mean" });
    expect(legend).toHaveTextContent("From the document");
    expect(legend).toHaveTextContent("Your details");
    expect(legend).toHaveTextContent("Standard wording");
    expect(screen.getByText("Leave needs two weeks notice.")).toHaveAttribute(
      "title",
      "From the document, p. 1",
    );
  });

  it("lists the sources behind the document statements", () => {
    render(<LetterView response={LETTER} />);
    expect(screen.getByText("Sources")).toBeInTheDocument();
    expect(screen.getByText("Annual Leave")).toBeInTheDocument();
  });

  describe("download", () => {
    afterEach(() => vi.restoreAllMocks());

    it("saves the letter as a Word file under the name the server gives", async () => {
      const fetched = vi.spyOn(globalThis, "fetch").mockResolvedValue(
        new Response("docx", {
          headers: { "Content-Disposition": "attachment; filename*=UTF-8''Letter%20-%20Leave.docx" },
        }),
      );
      URL.createObjectURL = vi.fn(() => "blob:letter");
      URL.revokeObjectURL = vi.fn();
      const names: string[] = [];
      vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
        names.push(this.download);
      });
      render(<LetterView response={LETTER} />);
      await userEvent.setup().click(screen.getByRole("button", { name: "Download Word file" }));
      await vi.waitFor(() => expect(names).toEqual(["Letter - Leave.docx"]));
      expect(String(fetched.mock.calls[0]?.[0])).toMatch(
        new RegExp(`/chat/messages/${LETTER.message_id}/letter\\.docx$`),
      );
    });

    it("says so when the download fails", async () => {
      vi.spyOn(globalThis, "fetch").mockRejectedValue(new TypeError("offline"));
      render(<LetterView response={LETTER} />);
      await userEvent.setup().click(screen.getByRole("button", { name: "Download Word file" }));
      expect(await screen.findByRole("alert")).toHaveTextContent("Couldn't reach the server");
      expect(screen.getByRole("button", { name: "Download Word file" })).toBeEnabled();
    });
  });

  it("copies the whole letter", async () => {
    const user = userEvent.setup();
    render(<LetterView response={LETTER} />);
    await user.click(screen.getByRole("button", { name: "Copy letter" }));
    expect(await navigator.clipboard.readText()).toBe(LETTER.answer);
    expect(await screen.findByText("Copied to clipboard")).toBeInTheDocument();
  });
});
