import { useEffect, useRef, useState } from "react";

import { useDocumentPage, useDocuments } from "../../api/documents";
import { Icon } from "../../components/Icon";
import { LoadingLines } from "../../components/Loading";
import { describeError } from "../../lib/errors";

interface PageRef {
  /** The document the page is in; unknown for a rule book named only by its title. */
  documentId?: string | null;
  book?: string | null;
  page: number;
  /** The passage to mark on the page. */
  excerpt?: string;
}

/** The page's text cut into before, the passage, and after; the passage is empty if it is not there
 * word for word. */
export function markPassage(text: string, excerpt = ""): [string, string, string] {
  const words = excerpt.trim().split(/\s+/).filter(Boolean);
  // A passage can begin on the page before or run on to the next one.
  for (const part of [words, words.slice(0, 12), words.slice(-12)]) {
    if (part.length < 4) continue;
    const pattern = part.map((word) => word.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("\\s+");
    const found = new RegExp(pattern).exec(text);
    if (found) {
      const end = found.index + found[0].length;
      return [text.slice(0, found.index), found[0], text.slice(end)];
    }
  }
  return [text, "", ""];
}

function PageDialog({ documentId, book, page: first, excerpt, onClose }: PageRef & { onClose: () => void }) {
  const [page, setPage] = useState(first);
  const documents = useDocuments();
  const found = documents.data?.find((d) => (documentId ? d.id === documentId : d.built_in && d.filename === book));
  const title = found?.filename ?? book ?? "the document";
  const query = useDocumentPage(documentId ?? found?.id ?? null, page);
  const missing = !documentId && documents.isSuccess && !found;
  const dialog = useRef<HTMLDialogElement>(null);
  const mark = useRef<HTMLElement>(null);

  useEffect(() => {
    // Older browsers and the test page have no modal dialogs: it then simply opens.
    if (dialog.current?.showModal) dialog.current.showModal();
    else dialog.current?.setAttribute("open", "");
  }, []);
  useEffect(() => {
    // In braces: newer browsers return a promise here, and React would take it for a clean-up.
    mark.current?.scrollIntoView?.({ block: "center" });
  }, [query.data]);

  const [before, passage, after] = markPassage(query.data?.text ?? "", page === first ? excerpt : "");
  const last = query.data?.page_count ?? page;
  return (
    <dialog ref={dialog} className="page-viewer" aria-label={`Page ${page} of ${title}`} onClose={onClose}>
      <header>
        <div>
          <h2>Page {page}</h2>
          <p className="hint">{title}</p>
        </div>
        <button type="button" className="icon-button" aria-label="Close the page" onClick={onClose}>
          <Icon name="close" />
        </button>
      </header>
      <div className="page-text">
        {query.isError || missing ? (
          <p>{missing ? "This page can't be opened any more." : describeError(query.error).message}</p>
        ) : !query.data ? (
          <LoadingLines label="Opening the page…" lines={6} />
        ) : (
          <p>
            {before}
            {passage && <mark ref={mark}>{passage}</mark>}
            {after}
          </p>
        )}
      </div>
      <footer>
        <button type="button" className="button pill" disabled={page <= 1} onClick={() => setPage(page - 1)}>
          Previous page
        </button>
        <span className="hint">Text read from the page. For exact figures, check the printed page.</span>
        <button type="button" className="button pill" disabled={page >= last} onClick={() => setPage(page + 1)}>
          Next page
        </button>
      </footer>
    </dialog>
  );
}

/** Opens the whole page a rule or a sentence was taken from, with the passage marked. */
export function OpenPageButton({ documentId, book, page, excerpt }: PageRef) {
  const [open, setOpen] = useState(false);
  if (!documentId && !book) return null; // a reply saved before pages could be opened
  return (
    <>
      <button type="button" className="button pill open-page" onClick={() => setOpen(true)}>
        Open page {page}
      </button>
      {open && (
        <PageDialog
          documentId={documentId}
          book={book}
          page={page}
          excerpt={excerpt}
          onClose={() => setOpen(false)}
        />
      )}
    </>
  );
}
