import { useEffect, useRef, useState } from "react";

import { useLogout, useUsage } from "../../api/auth";
import type { UsageItem } from "../../api/types";
import { formatWait } from "../../lib/errors";
import { useAuth } from "./AuthContext";

function initials(name: string, email: string): string {
  const words = (name || email).trim().split(/\s+/).filter(Boolean);
  const first = words[0] ?? "?";
  const last = words[words.length - 1] ?? first;
  return (words.length > 1 ? first.charAt(0) + last.charAt(0) : first.slice(0, 2)).toUpperCase();
}

function Meter({ label, item }: { label: string; item: UsageItem }) {
  const percent = Math.min(100, Math.round((item.used / item.limit) * 100));
  const full = item.used >= item.limit;
  return (
    <div className="meter">
      <div className="meter-row">
        <span>{label}</span>
        <span className={full ? "meter-full" : undefined}>
          {item.used} / {item.limit}
        </span>
      </div>
      <div
        className="meter-bar"
        role="progressbar"
        aria-label={label}
        aria-valuemin={0}
        aria-valuemax={item.limit}
        aria-valuenow={Math.min(item.used, item.limit)}
      >
        <div className={`meter-fill${full ? " is-full" : ""}`} style={{ width: `${percent}%` }} />
      </div>
      {full && item.resets_in_seconds > 0 && (
        <span className="hint">Frees up in {formatWait(item.resets_in_seconds)}</span>
      )}
    </div>
  );
}

/** The person's avatar at the bottom of the sidebar, with usage and sign-out like ChatGPT. */
export function UserMenu({ onShowTour }: { onShowTour?: () => void }) {
  const { user } = useAuth();
  const [open, setOpen] = useState(false);
  const holder = useRef<HTMLDivElement>(null);
  const usage = useUsage(open);
  const logout = useLogout(false);
  const logoutAll = useLogout(true);

  useEffect(() => {
    if (!open) return;
    const onPointer = (event: MouseEvent) => {
      if (holder.current && !holder.current.contains(event.target as Node)) setOpen(false);
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", onPointer);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onPointer);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  if (!user) return null;
  const busy = logout.isPending || logoutAll.isPending;

  return (
    <div className="user-menu" ref={holder}>
      {open && (
        <div className="user-popover" role="menu" aria-label="Account">
          <div className="user-popover-head">
            <strong>{user.name}</strong>
            <span className="hint">{user.email}</span>
          </div>
          <div className="usage" aria-live="polite">
            {usage.data ? (
              <>
                <Meter label="Messages today" item={usage.data.chat_per_day} />
                <Meter label="Documents" item={usage.data.documents} />
              </>
            ) : (
              <span className="hint">{usage.isError ? "Usage is unavailable." : "Loading usage…"}</span>
            )}
          </div>
          {onShowTour && (
            <button
              type="button"
              role="menuitem"
              className="user-item"
              onClick={() => {
                setOpen(false);
                onShowTour();
              }}
            >
              How it works
            </button>
          )}
          <button
            type="button"
            role="menuitem"
            className="user-item"
            disabled={busy}
            onClick={() => logout.mutate()}
          >
            Log out
          </button>
          <button
            type="button"
            role="menuitem"
            className="user-item"
            disabled={busy}
            onClick={() => logoutAll.mutate()}
          >
            Log out of all devices
          </button>
        </div>
      )}
      <button
        type="button"
        className="user-button"
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={() => setOpen((value) => !value)}
      >
        {user.picture_url ? (
          <img className="avatar" src={user.picture_url} alt="" referrerPolicy="no-referrer" />
        ) : (
          <span className="avatar avatar-initials" aria-hidden="true">
            {initials(user.name, user.email)}
          </span>
        )}
        <span className="user-name">{user.name}</span>
      </button>
    </div>
  );
}
