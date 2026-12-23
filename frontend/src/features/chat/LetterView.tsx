import { Fragment } from "react";

import type { ChatResponse, LetterSegment, LetterTag } from "../../api/types";
import { CitationList, pageLabel } from "./CitationList";
import { CopyButton } from "./CopyButton";
import { DownloadLetterButton } from "./DownloadLetterButton";

const TAG_LABEL: Record<LetterTag, string> = {
  DOC: "From the document",
  USER: "Your details",
  FORMAL: "Standard wording",
};

/** Mirrors the server: a space between segments, except at a line break or before punctuation. */
const NO_SPACE_BEFORE = ".,;:!?)%\u201d\u2019";
const NO_SPACE_AFTER = "(\u201c\u2018";

export function separator(previous: string, next: string): string {
  if (!previous || !next) return "";
  if (/[\n ]$/.test(previous) || /^[\n ]/.test(next)) return "";
  const first = next.charAt(0);
  const last = previous.charAt(previous.length - 1);
  return NO_SPACE_BEFORE.includes(first) || NO_SPACE_AFTER.includes(last) ? "" : " ";
}

function titleFor(segment: LetterSegment): string {
  const first = segment.citations[0];
  return segment.tag === "DOC" && first
    ? `${TAG_LABEL.DOC}, ${pageLabel(first)}`
    : TAG_LABEL[segment.tag];
}

export function LetterView({ response }: { response: ChatResponse }) {
  const segments = response.letter ?? [];

  return (
    <div className="letter">
      {response.issues.length > 0 && (
        <aside className="letter-issues" aria-label="Before you send this">
          <p className="bubble-label">Before you send this</p>
          <ul>
            {response.issues.map((issue) => (
              <li key={issue}>{issue}</li>
            ))}
          </ul>
        </aside>
      )}
      {segments.length > 0 && (
      <ul className="legend" aria-label="What the colours mean">
        {(Object.keys(TAG_LABEL) as LetterTag[]).map((tag) => (
          <li key={tag} className={`legend-item seg-${tag.toLowerCase()}`}>
            {TAG_LABEL[tag]}
          </li>
        ))}
      </ul>
      )}
      <div className="letter-body" data-testid="letter-body">
        {/* A letter saved before its parts were kept: the text is shown without colours. */}
        {segments.length === 0 && response.answer}
        {segments.map((segment, index) => (
          <Fragment key={index}>
            {index > 0 && separator(segments[index - 1]?.text ?? "", segment.text)}
            <span className={`seg seg-${segment.tag.toLowerCase()}`} title={titleFor(segment)}>
              {segment.text}
            </span>
          </Fragment>
        ))}
      </div>
      <DownloadLetterButton messageId={response.message_id} />
      <CopyButton text={response.answer} label="Copy letter" />
      <CitationList citations={response.citations} />
    </div>
  );
}
