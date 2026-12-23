import type { DocumentView } from "../../api/types";

/** Explains why chatting is unavailable while a document is processing or failed. */
export function DocumentBanner({ document }: { document: DocumentView }) {
  if (document.built_in && document.status === "processing") {
    return (
      <p role="status" className="banner banner-info">
        <span>
          <strong>{document.filename}</strong> is being set up on the server. This happens once and
          takes a minute or two. You can ask questions as soon as it's ready.
        </span>
      </p>
    );
  }
  if (document.status === "processing" && document.progress?.paused) {
    return (
      <p role="status" className="banner banner-info">
        <span>
          Reading <strong>{document.filename}</strong> is paused at {document.progress.percent}%
          because the AI service's daily limit is used up. It carries on by itself when the limit
          resets, so there's no need to upload it again.
        </span>
      </p>
    );
  }
  if (document.status === "processing") {
    return (
      <p role="status" className="banner banner-info banner-reading">
        <span className="read-doc" aria-hidden="true">
          <i />
          <i />
          <i />
        </span>
        <span>
          Reading <strong>{document.filename}</strong>
          {document.progress ? ` (${document.progress.percent}% done)` : ""}. You can ask questions as soon as it's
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
