import { Fragment, useEffect, useRef, useState } from "react";

import type { ChatResponse, LetterSegment, LetterTag } from "../../api/types";
import { CitationList, pageLabel } from "./CitationList";

const TAG_LABEL: Record<LetterTag, string> = {
  DOC: "From the document",
  USER: "Your details",
  FORMAL: "Standard wording",
};

/** Mirrors the server: segments join with a space unless a line break is already there. */
export function separator(previous: string, next: string): string {
  return previous.endsWith("\n") || next.startsWith("\n") ? "" : " ";
}

function titleFor(segment: LetterSegment): string {
  const first = segment.citations[0];
  return segment.tag === "DOC" && first
    ? `${TAG_LABEL.DOC}, ${pageLabel(first)}`
    : TAG_LABEL[segment.tag];
}

export function LetterView({ response }: { response: ChatResponse }) {
  const segments = response.letter ?? [];
  const [copy, setCopy] = useState<"idle" | "copied" | "failed">("idle");
  const timer = useRef<number | undefined>(undefined);

  useEffect(() => () => window.clearTimeout(timer.current), []);

  async function copyLetter() {
    try {
      await navigator.clipboard.writeText(response.answer);
      setCopy("copied");
    } catch {
      setCopy("failed");
    }
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => setCopy("idle"), 2000);
  }

  return (
    <div className="letter">
      <ul className="legend" aria-label="What the colours mean">
        {(Object.keys(TAG_LABEL) as LetterTag[]).map((tag) => (
          <li key={tag} className={`legend-item seg-${tag.toLowerCase()}`}>
            {TAG_LABEL[tag]}
          </li>
        ))}
      </ul>
      <div className="letter-body" data-testid="letter-body">
        {segments.map((segment, index) => (
          <Fragment key={index}>
            {index > 0 && separator(segments[index - 1]?.text ?? "", segment.text)}
            <span className={`seg seg-${segment.tag.toLowerCase()}`} title={titleFor(segment)}>
              {segment.text}
            </span>
          </Fragment>
        ))}
      </div>
      <div className="letter-actions">
        <button type="button" className="button" onClick={() => void copyLetter()}>
          Copy letter
        </button>
        <span role="status" className="hint">
          {copy === "copied" && "Copied to clipboard"}
          {copy === "failed" && "Couldn't copy. Select the text and copy it instead."}
        </span>
      </div>
      <CitationList citations={response.citations} />
    </div>
  );
}
