import { useId, useRef, useState } from "react";
import type { ChangeEvent, DragEvent } from "react";

import { useUploadDocument } from "../../api/documents";
import type { UploadResponse } from "../../api/types";
import { Icon } from "../../components/Icon";
import { config } from "../../config";
import { describeError } from "../../lib/errors";
import { validatePdf } from "../../lib/files";
import { useAuth } from "../auth/AuthContext";

interface Props {
  onUploaded: (document: UploadResponse) => void;
  /** When set, uploading is not allowed yet (a visitor): this runs instead. */
  onBlocked?: () => void;
  /** Offer a small bundled PDF, so a visitor can try the app without a file of their own. */
  withSample?: boolean;
}

const SAMPLE_URL = "/sample-member-guide.pdf";

function waitingNotice(ahead: number): string {
  const others = ahead === 1 ? "1 other document" : `${ahead} other documents`;
  return `Uploaded. ${others} will be read first, so this may take a little longer.`;
}

export function UploadPanel({ onUploaded, onBlocked, withSample = false }: Props) {
  const inputId = useId();
  const input = useRef<HTMLInputElement>(null);
  const upload = useUploadDocument();
  // The server sends each person's own limit (administrators upload large rulebooks).
  const maxUploadMb = useAuth().user?.max_upload_mb ?? config.maxUploadMb;
  const [problem, setProblem] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [dragging, setDragging] = useState(false);

  function submit(file: File | undefined) {
    if (!file) return;
    if (onBlocked) {
      onBlocked();
      return;
    }
    setNotice(null);
    const invalid = validatePdf(file, maxUploadMb);
    if (invalid) {
      setProblem(invalid);
      return;
    }
    setProblem(null);
    upload.mutate(file, {
      onSuccess: (document) => {
        if (document.duplicate) setNotice("You've already uploaded this file, so it was reopened.");
        else if (document.queued_ahead) setNotice(waitingNotice(document.queued_ahead));
        onUploaded(document);
      },
      onError: (error) => setProblem(describeError(error).message),
    });
  }

  async function trySample() {
    if (onBlocked) {
      onBlocked();
      return;
    }
    try {
      const response = await fetch(SAMPLE_URL);
      if (!response.ok) throw new Error("sample missing");
      const blob = await response.blob();
      submit(new File([blob], "sample-member-guide.pdf", { type: "application/pdf" }));
    } catch {
      setProblem("Couldn't load the sample. Please try again.");
    }
  }

  function onChange(event: ChangeEvent<HTMLInputElement>) {
    submit(event.target.files?.[0]);
    event.target.value = ""; // allow choosing the same file again
  }

  function onDrop(event: DragEvent<HTMLDivElement>) {
    event.preventDefault();
    setDragging(false);
    submit(event.dataTransfer.files[0]);
  }

  return (
    <section className="upload" aria-label="Upload a document">
      <div
        className={`dropzone${dragging ? " dropzone-active" : ""}`}
        onDragOver={(event) => {
          event.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={onDrop}
      >
        <input
          ref={input}
          id={inputId}
          type="file"
          aria-label="Choose a PDF file"
          accept="application/pdf,.pdf"
          className="visually-hidden"
          onChange={onChange}
          disabled={upload.isPending}
        />
        <button
          type="button"
          className="button button-primary"
          onClick={() => (onBlocked ? onBlocked() : input.current?.click())}
          disabled={upload.isPending}
        >
          <Icon name="file" />
          {upload.isPending ? "Uploading…" : "Upload a PDF"}
        </button>
        {withSample && (
          <button
            type="button"
            className="button pill"
            onClick={() => void trySample()}
            disabled={upload.isPending}
          >
            Try a sample
          </button>
        )}
        <p className="hint">or drop a file here (up to {maxUploadMb} MB)</p>
      </div>
      {problem && (
        <p role="alert" className="message message-error">
          {problem}
        </p>
      )}
      {notice && (
        <p role="status" className="message message-info">
          {notice}
        </p>
      )}
    </section>
  );
}
