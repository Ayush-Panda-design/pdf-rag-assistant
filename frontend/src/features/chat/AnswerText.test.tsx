import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { CITATION, chatResponse } from "../../test/utils";
import { AnswerText } from "./AnswerText";

const SECOND = { ...CITATION, source_id: "S2", chunk_id: "chunk-2", page_start: 4, page_end: 4 };

describe("AnswerText", () => {
  it("numbers each sentence by the sources it cites", () => {
    const response = chatResponse({
      answer: "Leave is twenty days. Notice is two weeks.",
      citations: [CITATION, SECOND],
      claims: [
        { kind: "fact", text: "Leave is twenty days.", source_ids: ["S1"] },
        { kind: "fact", text: "Notice is two weeks.", source_ids: ["S2", "S1"] },
      ],
    });
    render(<AnswerText response={response} />);
    expect(screen.getByLabelText("Source 1, p. 1")).toHaveTextContent("1");
    expect(screen.getByLabelText("Source 2, p. 4; Source 1, p. 1")).toHaveTextContent("2,1");
  });

  it("says when part of the answer was left out", () => {
    const response = chatResponse({
      claims: [{ kind: "fact", text: "Leave is twenty days.", source_ids: ["S1"] }],
      dropped_claims: 1,
    });
    render(<AnswerText response={response} />);
    expect(screen.getByText(/Part of the answer was left out/)).toBeInTheDocument();
  });

  it("falls back to the plain answer for replies saved before claims existed", () => {
    render(<AnswerText response={chatResponse({ answer: "Twenty days.", claims: [] })} />);
    expect(screen.getByText("Twenty days.")).toBeInTheDocument();
    expect(screen.queryByText(/left out/)).not.toBeInTheDocument();
  });
});
