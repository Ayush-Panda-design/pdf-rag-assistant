import { useDeleteDraft, useDrafts } from "../../api/drafts";
import type { DraftSummary } from "../../api/types";
import { DeleteWithCheck } from "../../components/DeleteWithCheck";
import { Icon } from "../../components/Icon";
import { LoadingLines } from "../../components/Loading";
import { describeError } from "../../lib/errors";
import { when } from "../../lib/when";
import { useAuth } from "../auth/AuthContext";
import { PageHead } from "../layout/PageHead";
import { draftStatus } from "./draftStatus";

interface Props {
  onOpen: (id: string) => void;
  /** The pointer or the keyboard is on a draft, so it is likely to be opened next. */
  onPointAt: (id: string) => void;
  onNew: () => void;
}

function Row({ draft, onOpen, onPointAt }: { draft: DraftSummary } & Omit<Props, "onNew">) {
  const remove = useDeleteDraft();
  const { id, title, order, to_do } = draft;
  return (
    <li className="row">
      <button
        type="button"
        className="row-open"
        onPointerEnter={() => onPointAt(id)}
        onFocus={() => onPointAt(id)}
        onClick={() => onOpen(id)}
      >
        <Icon name="file" />
        <span className="row-name">
          {title}
          <span className="hint">{order ? `From ${order}` : "Made without a court order"}</span>
        </span>
        <span className="row-about">
          <span className={`badge ${to_do > 0 ? "badge-todo" : "badge-done"}`}>{draftStatus(draft)}</span>
        </span>
        <span className="row-when">Saved {when(draft.updated_at)}</span>
      </button>
      <DeleteWithCheck
        name={title}
        question="Delete this draft? This can't be undone."
        busy={remove.isPending}
        failed={remove.isError}
        onAsk={() => remove.reset()}
        onDelete={() => remove.mutate(id)}
      />
    </li>
  );
}

/** Every court document prepared so far, to go on with. New ones are asked for in the chat. */
export function DraftsPage({ onOpen, onPointAt, onNew }: Props) {
  const { isGuest } = useAuth();
  const { data, error, refetch } = useDrafts(!isGuest);
  return (
    <section className="library" aria-labelledby="drafts-title">
      <PageHead
        title="Drafts"
        id="drafts-title"
        about="The court documents you have prepared. Open one to check, change and download it."
      >
        <button type="button" className="button button-primary pill" onClick={onNew}>
          <Icon name="plus" />
          New document
        </button>
      </PageHead>
      {isGuest ? (
        <p className="hint">Log in to see your drafts here.</p>
      ) : data?.length ? (
        <ul className="rows" aria-label="Your drafts">
          {data.map((draft) => (
            <Row key={draft.id} draft={draft} onOpen={onOpen} onPointAt={onPointAt} />
          ))}
        </ul>
      ) : data ? (
        <div className="nothing">
          <h2>No drafts yet</h2>
          <p>
            Press <strong>New document</strong>, attach the court order or type the case details, and say what
            you need, for example &ldquo;prepare the show cause affidavit&rdquo;.
          </p>
        </div>
      ) : error ? (
        <div className="nothing" role="alert">
          <p>{describeError(error).message}</p>
          <button type="button" className="button pill" onClick={() => void refetch()}>
            Try again
          </button>
        </div>
      ) : (
        <LoadingLines label="Loading your drafts…" lines={3} />
      )}
    </section>
  );
}
