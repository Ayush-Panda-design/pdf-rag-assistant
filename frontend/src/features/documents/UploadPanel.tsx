import { useId, useRef, useState } from "react";
import type { ChangeEvent, DragEvent } from "react";

import { useUploadDocument } from "../../api/documents";
import type { UploadResponse } from "../../api/types";
import { config } from "../../config";
import { describeError } from "../../lib/errors";
import { validatePdf } from "../../lib/files";

interface Props {
  onUploaded: (document: UploadResponse) => void;
}

export function UploadPanel({ onUploaded }: Props) {
  const inputId = useId();
  const input = useRef<HTMLInputElement>(null);
  const upload = useUploadDocument();
  const [problem, setProblem] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [dragging, setDragging] = useState(false);

  function submit(file: File | undefined) {
    if (!file) return;
    setNotice(null);
    const invalid = validatePdf(file, config.maxUploadMb);
    if (invalid) {
      setProblem(invalid);
      return;
    }
    setProblem(null);
    upload.mutate(file, {
      onSuccess: (document) => {
        if (document.duplicate) setNotice("You've already uploaded this file, so it was reopened.");
        onUploaded(document);
      },
      onError: (error) => setProblem(describeError(error).message),
    });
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
    <section aria-labelledby={`${inputId}-title`}>
      <h2 id={`${inputId}-title`} className="section-title">
        Document
      </h2>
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
          onClick={() => input.current?.click()}
          disabled={upload.isPending}
        >
          {upload.isPending ? "Uploading…" : "Upload a PDF"}
        </button>
        <p className="hint">or drop a file here (up to {config.maxUploadMb} MB)</p>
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
