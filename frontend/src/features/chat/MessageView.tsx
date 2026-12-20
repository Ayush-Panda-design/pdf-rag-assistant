import type { ChatResponse } from "../../api/types";
import { CitationList } from "./CitationList";
import { LetterView } from "./LetterView";
import type { ChatItem } from "./useChatSessions";

function AssistantContent({ response }: { response: ChatResponse }) {
  switch (response.kind) {
    case "answer":
      return (
        <>
          <p className="prose">{response.answer}</p>
          <CitationList citations={response.citations} />
        </>
      );
    case "insufficient_context":
      return (
        <>
          <p className="bubble-label">Not found in the document</p>
          <p className="prose">{response.answer}</p>
        </>
      );
    case "letter_needs_info": {
      const intro = response.answer.split("\n")[0] ?? "";
      return (
        <>
          <p className="prose">{intro}</p>
          <ul className="questions">
            {response.questions.map((question) => (
              <li key={question}>{question}</li>
            ))}
          </ul>
        </>
      );
    }
    case "letter_ready":
      return <LetterView response={response} />;
  }
}

interface Props {
  item: ChatItem;
  onRetry: (text: string, itemId: string) => void;
  canRetry: boolean;
}

export function MessageView({ item, onRetry, canRetry }: Props) {
  if (item.role === "user") {
    return (
      <div className="turn turn-user">
        <p className="bubble bubble-user prose">{item.text}</p>
      </div>
    );
  }
  if (item.role === "error") {
    return (
      <div className="turn turn-assistant">
        <div className="bubble bubble-error" role="alert">
          <p>{item.error.message}</p>
          {item.error.requestId && <p className="hint">Reference: {item.error.requestId}</p>}
          {item.error.retryable && (
            <button
              type="button"
              className="button"
              disabled={!canRetry}
              onClick={() => onRetry(item.retryText, item.id)}
            >
              Try again
            </button>
          )}
        </div>
      </div>
    );
  }
  return (
    <div className="turn turn-assistant">
      <div className={`bubble bubble-assistant bubble-${item.response.kind}`}>
        <AssistantContent response={item.response} />
      </div>
    </div>
  );
}
