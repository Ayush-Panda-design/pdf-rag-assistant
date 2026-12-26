import type { ChatResponse, Claim } from "../../api/types";
import { pageLabel } from "./CitationList";

// A claim that starts a list item goes on its own line.
const LIST_ITEM = /^(?:[-*\u2022]|\d{1,2}[.)]|\(?[a-z]\))\s/;

/** An answer in the chat, or one given beside an open draft. */
type Answer = Pick<ChatResponse, "answer" | "claims" | "citations" | "dropped_claims">;

function Refs({ claim, response }: { claim: Claim; response: Answer }) {
  const refs = claim.source_ids
    .map((id) => response.citations.findIndex((c) => c.source_id === id))
    .filter((index) => index >= 0);
  if (refs.length === 0) return null;
  const label = refs
    .map((index) => {
      const citation = response.citations[index];
      return citation ? `Source ${index + 1}, ${pageLabel(citation)}` : "";
    })
    .join("; ");
  return (
    <sup className="cite-refs" aria-label={label} title={label}>
      {refs.map((index) => index + 1).join(",")}
    </sup>
  );
}

/** The answer sentence by sentence, each followed by the numbers of the sources it cites. */
export function AnswerText({ response }: { response: Answer }) {
  if (response.claims.length === 0) return <p className="prose">{response.answer}</p>;
  return (
    <>
      <p className="prose">
        {response.claims.map((claim, index) => {
          const isItem = LIST_ITEM.test(claim.text);
          const look = claim.kind === "not_stated" ? "claim-gap" : isItem ? "claim-item" : undefined;
          return (
            <span key={index} className={look}>
              {index > 0 && !isItem && " "}
              {claim.text}
              <Refs claim={claim} response={response} />
            </span>
          );
        })}
      </p>
      {response.dropped_claims > 0 && (
        <p className="hint">
          Part of the answer was left out because it did not point to a passage in the document.
        </p>
      )}
    </>
  );
}
