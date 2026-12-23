import { useRef, useState } from "react";

import { useDocument, useUploadDocument } from "../../api/documents";
import type { AttachedOrder } from "../../api/types";
import { config } from "../../config";
import { describeError } from "../../lib/errors";
import { validatePdf } from "../../lib/files";
import { useAuth } from "../auth/AuthContext";
import type { AttachProps } from "./Composer";

/** The court order picked for the next message: uploaded at once, sent when it has been read. */
export function useAttachedOrder(): {
  props: AttachProps;
  order: AttachedOrder | null;
  clear: () => void;
  /** Opens the file chooser. */
  choose: () => void;
} {
  const input = useRef<HTMLInputElement>(null);
  const upload = useUploadDocument();
  const maxUploadMb = useAuth().user?.max_upload_mb ?? config.maxUploadMb;
  const [file, setFile] = useState<string | null>(null);
  const [id, setId] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const uploaded = useDocument(id).data;

  const failed = uploaded?.status === "failed";
  const ready = file !== null && uploaded?.status === "ready";

  function clear() {
    setFile(null);
    setId(null);
    setProblem(null);
  }

  function onChoose(chosen: File) {
    clear();
    const invalid = validatePdf(chosen, maxUploadMb);
    if (invalid) {
      setProblem(invalid);
      return;
    }
    setFile(chosen.name);
    upload.mutate(chosen, {
      onSuccess: (document) => setId(document.id),
      onError: (error) => {
        setFile(null);
        setProblem(describeError(error).message);
      },
    });
  }

  return {
    clear,
    choose: () => input.current?.click(),
    order: ready && uploaded ? { id: uploaded.id, filename: uploaded.filename } : null,
    props: {
      input,
      filename: failed ? null : file,
      reading: file !== null && !ready && !failed,
      problem: failed ? "This order couldn't be read. Please attach it again, or type its details here." : problem,
      onChoose,
      onRemove: clear,
    },
  };
}
