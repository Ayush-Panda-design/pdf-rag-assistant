import { useState } from "react";
import type { RefObject } from "react";

import type { UploadResponse } from "../../api/types";
import { HeroArt } from "../../components/Illustrations";
import { config } from "../../config";
import { useAuth } from "../auth/AuthContext";
import { UploadPanel } from "../documents/UploadPanel";
import { Composer } from "./Composer";

interface Props {
  draft: string;
  setDraft: (text: string) => void;
  onUploaded: (document: UploadResponse) => void;
  inputRef: RefObject<HTMLTextAreaElement | null>;
}

/** A new chat with no document yet. Whatever is typed here is kept for the chat that follows. */
export function Home({ draft, setDraft, onUploaded, inputRef }: Props) {
  const { isGuest, openSignIn } = useAuth();
  const [needsDocument, setNeedsDocument] = useState(false);

  return (
    <section className="home" aria-label="New chat">
      <div className="home-body">
        <HeroArt />
        <p className="home-tagline">Evidrion · Every answer, backed by evidence</p>
        <h1>Chat with your PDF</h1>
        <p className="home-lead">
          Ask questions or draft letters. Every answer comes only from your document.
        </p>
        <UploadPanel onUploaded={onUploaded} onBlocked={isGuest ? () => openSignIn() : undefined} />
        {needsDocument && (
          <p role="status" className="message message-info">
            Upload a PDF or pick one from your documents first. Your message is kept.
          </p>
        )}
      </div>
      <Composer
        value={draft}
        onChange={setDraft}
        onSubmit={() => (isGuest ? openSignIn() : setNeedsDocument(true))}
        disabled={false}
        placeholder="Ask me anything about your PDF…"
        maxChars={config.maxMessageChars}
        inputRef={inputRef}
      />
    </section>
  );
}
