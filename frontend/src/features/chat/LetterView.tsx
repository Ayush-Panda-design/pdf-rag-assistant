import { Fragment, useState } from "react";

import type { ChatResponse, LetterSegment, LetterTag } from "../../api/types";
import { Icon } from "../../components/Icon";
import { CitationList, pageLabel } from "./CitationList";
import { CopyButton } from "./CopyButton";
import { DownloadLetterButton } from "./DownloadLetterButton";
import { LetterEditor } from "./LetterEditor";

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

interface Props {
  response: ChatResponse;
  /** Given the letter as saved, after the officer has changed it. */
  onSaved?: (response: ChatResponse) => void;
}

export function LetterView({ response, onSaved }: Props) {
  // "closed": the editor was open before, so the letter is not brought in as a new one again.
  const [editor, setEditor] = useState<"unused" | "open" | "closed">("unused");
  const [saved, setSaved] = useState(false);
  const segments = response.letter ?? [];

  return (
    <div className={`letter${editor === "unused" ? "" : " letter-reopened"}`}>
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
      {editor === "open" && onSaved ? (
        <LetterEditor
          response={response}
          onClose={() => setEditor("closed")}
          onSaved={(changed) => {
            setEditor("closed");
            setSaved(true);
            onSaved(changed);
          }}
        />
      ) : (
        <>
          {segments.length > 0 && (
            <ul className="legend" aria-label="What the colours mean">
              {(Object.keys(TAG_LABEL) as LetterTag[]).map((tag) => (
                <li key={tag} className={`legend-item seg-${tag.toLowerCase()}`}>
                  {tag === "USER" && response.letter_original
                    ? "Your details and changes"
                    : TAG_LABEL[tag]}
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
          {onSaved && (
            <div className="copy-row">
              <button
                type="button"
                className="copy"
                autoFocus={editor === "closed"}
                onClick={() => {
                  setSaved(false);
                  setEditor("open");
                }}
              >
                <Icon name="pen" />
                Edit letter
              </button>
              <span role="status" className="hint">
                {saved && "Your changes are saved."}
              </span>
            </div>
          )}
          <DownloadLetterButton messageId={response.message_id} />
          <CopyButton text={response.answer} label="Copy letter" />
        </>
      )}
      <CitationList citations={response.citations} />
    </div>
  );
}
