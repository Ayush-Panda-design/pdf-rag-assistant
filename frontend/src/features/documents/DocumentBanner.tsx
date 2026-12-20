import type { DocumentView } from "../../api/types";

/** Explains why chatting is unavailable while a document is processing or failed. */
export function DocumentBanner({ document }: { document: DocumentView }) {
  if (document.status === "processing") {
    return (
      <p role="status" className="banner banner-info banner-reading">
        <span className="read-doc" aria-hidden="true">
          <i />
          <i />
          <i />
        </span>
        <span>
          Reading <strong>{document.filename}</strong>. You can ask questions as soon as it's
          ready.
        </span>
        <span className="read-bar" aria-hidden="true" />
      </p>
    );
  }
  if (document.status === "failed") {
    return (
      <p role="alert" className="banner banner-error">
        <strong>{document.filename}</strong> couldn't be processed
        {document.error ? `: ${document.error}` : "."} Try uploading it again.
      </p>
    );
  }
  return null;
}
