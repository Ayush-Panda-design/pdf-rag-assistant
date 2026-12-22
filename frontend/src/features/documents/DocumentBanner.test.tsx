import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { READY_DOC } from "../../test/utils";
import { DocumentBanner } from "./DocumentBanner";
import { readingStatus } from "./readingStatus";

const reading = { ...READY_DOC, status: "processing" as const, page_count: null };

describe("a document being read", () => {
  it("shows how far a long one is", () => {
    const document = { ...reading, progress: { percent: 40, paused: false } };
    render(<DocumentBanner document={document} />);
    expect(screen.getByRole("status")).toHaveTextContent("(40% done). You can ask questions");
    expect(readingStatus(document)).toBe("Reading… 40%");
  });

  it("says when it is paused, and that nothing needs doing", () => {
    const document = { ...reading, progress: { percent: 21, paused: true } };
    render(<DocumentBanner document={document} />);
    expect(screen.getByRole("status")).toHaveTextContent("paused at 21%");
    expect(screen.getByRole("status")).toHaveTextContent("carries on by itself");
    expect(readingStatus(document)).toBe("Paused at 21%");
  });

  it("shows no number for a short one", () => {
    render(<DocumentBanner document={{ ...reading, progress: null }} />);
    expect(screen.getByRole("status")).not.toHaveTextContent("%");
  });
});
