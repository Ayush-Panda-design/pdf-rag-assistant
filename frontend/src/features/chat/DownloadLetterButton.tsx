import { useState } from "react";

import { downloadLetter } from "../../api/chat";
import { Icon } from "../../components/Icon";
import { describeError } from "../../lib/errors";

export function DownloadLetterButton({ messageId }: { messageId: string }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function save() {
    setError(null);
    setBusy(true);
    try {
      await downloadLetter(messageId);
    } catch (failure) {
      setError(describeError(failure).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="copy-row">
      <button type="button" className="copy" disabled={busy} onClick={() => void save()}>
        <Icon name="download" />
        {busy ? "Preparing…" : "Download Word file"}
      </button>
      {error && (
        <span role="alert" className="hint">
          {error}
        </span>
      )}
    </div>
  );
}
