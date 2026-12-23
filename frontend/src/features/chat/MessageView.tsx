import type { ChatResponse } from "../../api/types";
import { Avatar, Icon } from "../../components/Icon";
import { AnswerText } from "./AnswerText";
import { CitationList } from "./CitationList";
import { CopyButton } from "./CopyButton";
import { LetterView } from "./LetterView";
import type { ChatItem } from "./useChatSessions";

interface ContentProps {
  response: ChatResponse;
  /** Only the newest reply's options can still be picked. */
  canChoose: boolean;
  onChoose: (option: string) => void;
  onOpenDraft?: (draftId: string) => void;
  onLetterSaved?: (response: ChatResponse) => void;
}

interface OptionsProps extends Pick<ContentProps, "canChoose" | "onChoose"> {
  label: string;
  options: string[];
}

function Options({ label, options, canChoose, onChoose }: OptionsProps) {
  return (
    <ul className="options" aria-label={label}>
      {options.map((option) => (
        <li key={option}>
          <button
            type="button"
            className="chip"
            disabled={!canChoose}
            onClick={() => onChoose(option)}
          >
            {option}
          </button>
        </li>
      ))}
    </ul>
  );
}

function AssistantContent({ response, canChoose, onChoose, onOpenDraft, onLetterSaved }: ContentProps) {
  switch (response.kind) {
    case "answer":
      return (
        <>
          <AnswerText response={response} />
          <CitationList citations={response.citations} numbered={response.claims.length > 0} />
          {response.options.length > 0 && (
            <Options
              label="What you can do next"
              options={response.options}
              canChoose={canChoose}
              onChoose={onChoose}
            />
          )}
          <CopyButton text={response.answer} label="Copy" />
        </>
      );
    case "insufficient_context":
      return (
        <>
          <p className="prose">{response.answer}</p>
          <CitationList citations={response.citations} />
        </>
      );
    case "letter_rejected":
      return (
        <>
          <p className="bubble-label">Letter not finished</p>
          <p className="prose">{response.answer}</p>
        </>
      );
    case "clarification":
      return (
        <>
          <p className="bubble-label">Which one do you mean?</p>
          <p className="prose">{response.answer}</p>
          <Options
            label="Choose one"
            options={response.options}
            canChoose={canChoose}
            onChoose={onChoose}
          />
        </>
      );
    case "chat":
      return (
        <>
          <p className="prose">{response.answer}</p>
          {response.options.length > 0 && (
            <Options
              label="You could ask about"
              options={response.options}
              canChoose={canChoose}
              onChoose={onChoose}
            />
          )}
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
          <CitationList citations={response.citations} />
        </>
      );
    }
    case "draft_ready": {
      const { draft } = response;
      return (
        <>
          <p className="bubble-label">Document prepared</p>
          <p className="prose">{response.answer}</p>
          {response.questions.length > 0 && (
            <ul className="questions">
              {response.questions.map((question) => (
                <li key={question}>{question}</li>
              ))}
            </ul>
          )}
          {draft && onOpenDraft && (
            <button
              type="button"
              className="button button-primary pill"
              onClick={() => onOpenDraft(draft.id)}
            >
              Open, check and download
            </button>
          )}
          {response.rule_question && (
            <section className="rule-question" aria-label="A rule to decide">
              <p className="bubble-label">Does this rule apply?</p>
              <p className="prose">{response.rule_question}</p>
              <CitationList citations={response.citations} />
              <Options
                label="Use this rule?"
                options={response.options}
                canChoose={canChoose}
                onChoose={onChoose}
              />
              <p className="hint">You can also answer in your own words.</p>
            </section>
          )}
        </>
      );
    }
    case "letter_ready":
      return <LetterView response={response} onSaved={onLetterSaved} />;
  }
}

interface Props {
  item: ChatItem;
  onRetry: (itemId: string) => void;
  onChoose: (option: string) => void;
  onOpenDraft?: (draftId: string) => void;
  onLetterSaved?: (itemId: string, response: ChatResponse) => void;
  /** No reply is on its way, so options can be picked and a failed message sent again. */
  canReply: boolean;
  isLatest: boolean;
  /** Arrived while the chat was open, so it is animated in. */
  isNew: boolean;
}

export function MessageView({
  item,
  onRetry,
  onChoose,
  onOpenDraft,
  onLetterSaved,
  canReply,
  isLatest,
  isNew,
}: Props) {
  const fresh = isNew ? " turn-new" : "";
  if (item.role === "user") {
    return (
      <div className={`turn turn-user${fresh}`}>
        <div className="bubble bubble-user">
          {item.order && (
            <p className="attached-order">
              <Icon name="file" />
              {item.order.filename}
            </p>
          )}
          <p className="prose">{item.text}</p>
        </div>
      </div>
    );
  }
  if (item.role === "error") {
    return (
      <div className={`turn turn-assistant${fresh}`}>
        <Avatar />
        <div className="bubble bubble-error" role="alert">
          <p>{item.error.message}</p>
          {item.error.requestId && <p className="hint">Reference: {item.error.requestId}</p>}
          {item.error.retryable && (
            <button
              type="button"
              className="button"
              disabled={!canReply}
              onClick={() => onRetry(item.id)}
            >
              Try again
            </button>
          )}
        </div>
      </div>
    );
  }
  const { response } = item;
  return (
    <div className={`turn turn-assistant${fresh}`}>
      <Avatar />
      <div className={`bubble bubble-assistant bubble-${response.kind}`}>
        {response.interpreted_as && (
          <p className="hint interpreted">Understood as: {response.interpreted_as}</p>
        )}
        <AssistantContent
          response={response}
          canChoose={isLatest && canReply}
          onChoose={onChoose}
          onOpenDraft={onOpenDraft}
          onLetterSaved={onLetterSaved && ((saved) => onLetterSaved(item.id, saved))}
        />
      </div>
    </div>
  );
}
