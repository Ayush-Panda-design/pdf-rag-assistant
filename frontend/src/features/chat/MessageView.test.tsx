import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { chatResponse } from "../../test/utils";
import { MessageView } from "./MessageView";

describe("a prepared court document", () => {
  it("says which format was used and opens the draft", () => {
    const onOpenDraft = vi.fn();
    const response = chatResponse({
      kind: "draft_ready",
      answer: "I have prepared this: Speaking order.",
      questions: ["Whether the petitioner has retired"],
      citations: [],
      draft: { id: "draft-7", template: "speaking_order", title: "Speaking order", document_id: null },
    });
    render(
      <MessageView
        item={{ id: "m1", role: "assistant", response }}
        onRetry={() => {}}
        onChoose={() => {}}
        onOpenDraft={onOpenDraft}
        canReply
        isLatest
        isNew={false}
      />,
    );
    expect(screen.getByText("I have prepared this: Speaking order.")).toBeInTheDocument();
    expect(screen.getByText("Whether the petitioner has retired")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Open, check and download" }));
    expect(onOpenDraft).toHaveBeenCalledWith("draft-7");
  });
});

describe("an answer about a court order", () => {
  it("offers the next step only while it is the newest reply", () => {
    const next = "Prepare the document this order needs";
    const onChoose = vi.fn();
    const answer = (isLatest: boolean) => (
      <MessageView
        item={{ id: "m1", role: "assistant", response: chatResponse({ options: [next] }) }}
        onRetry={() => {}}
        onChoose={onChoose}
        canReply
        isLatest={isLatest}
        isNew={false}
      />
    );
    const { rerender } = render(answer(true));
    expect(screen.getByRole("list", { name: "What you can do next" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: next }));
    expect(onChoose).toHaveBeenCalledWith(next);
    rerender(answer(false));
    expect(screen.getByRole("button", { name: next })).toBeDisabled();
  });
});
