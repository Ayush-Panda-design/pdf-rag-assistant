import { useEffect, useRef, useState } from "react";

import { config } from "../../config";

// The small part of Google Identity Services that is used here.
interface GoogleId {
  initialize(options: {
    client_id: string;
    callback: (response: { credential?: string }) => void;
    ux_mode?: "popup" | "redirect";
    auto_select?: boolean;
    cancel_on_tap_outside?: boolean;
  }): void;
  renderButton(element: HTMLElement, options: Record<string, unknown>): void;
}

declare global {
  interface Window {
    google?: { accounts: { id: GoogleId } };
  }
}

let scriptPromise: Promise<void> | null = null;

function loadGoogleScript(): Promise<void> {
  if (window.google?.accounts?.id) return Promise.resolve();
  scriptPromise ??= new Promise<void>((resolve, reject) => {
    const script = document.createElement("script");
    script.src = config.googleScriptUrl;
    script.async = true;
    script.onload = () => resolve();
    script.onerror = () => {
      scriptPromise = null; // allow another try later
      reject(new Error("Google script failed to load"));
    };
    document.head.appendChild(script);
  });
  return scriptPromise;
}

interface Props {
  clientId: string;
  onCredential: (credential: string) => void;
  disabled?: boolean;
}

/** Google's own "Continue with Google" button. Google hands back a signed credential. */
export function GoogleButton({ clientId, onCredential, disabled = false }: Props) {
  const holder = useRef<HTMLDivElement>(null);
  const callback = useRef(onCredential);
  callback.current = onCredential;
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let cancelled = false;
    loadGoogleScript()
      .then(() => {
        const google = window.google?.accounts.id;
        if (cancelled || !google || !holder.current) return;
        google.initialize({
          client_id: clientId,
          callback: (response) => {
            if (response.credential) callback.current(response.credential);
          },
          auto_select: false,
          cancel_on_tap_outside: true,
        });
        holder.current.replaceChildren();
        google.renderButton(holder.current, {
          type: "standard",
          theme: "outline",
          size: "large",
          text: "continue_with",
          shape: "pill",
          logo_alignment: "left",
          width: Math.min(holder.current.clientWidth || 360, 400),
        });
      })
      .catch(() => {
        if (!cancelled) setFailed(true);
      });
    return () => {
      cancelled = true;
    };
  }, [clientId]);

  if (failed) {
    return (
      <p className="auth-note" role="status">
        Couldn't load Google sign-in. Check your connection or use your email instead.
      </p>
    );
  }
  return (
    <div
      ref={holder}
      className={`google-slot${disabled ? " is-disabled" : ""}`}
      aria-label="Continue with Google"
    />
  );
}
