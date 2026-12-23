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
        canRetry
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
