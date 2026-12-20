import { Fragment, useCallback, useMemo, useState } from "react";
import type { ReactNode } from "react";

import { useAuthConfig, useMe } from "../../api/auth";
import { describeError } from "../../lib/errors";
import { AuthContext } from "./AuthContext";
import type { SignInMode } from "./AuthContext";
import { SignInDialog } from "./SignInDialog";

function Splash({ children }: { children?: ReactNode }) {
  return (
    <main className="splash">
      <div className="splash-body" role="status" aria-live="polite">
        {children ?? "Loading…"}
      </div>
    </main>
  );
}

/**
 * Everyone lands in the app. Visitors can look around; `openSignIn` shows the sign-in dialog
 * over it when they try something that needs an account.
 */
export function AuthGate({ children }: { children: ReactNode }) {
  const config = useAuthConfig();
  const demo = config.data?.mode === "demo";
  const me = useMe(config.isSuccess && !demo);
  const user = me.data ?? null;
  const userId = user?.id ?? null;

  const [dialog, setDialog] = useState<SignInMode | null>(null);
  // `visit` changes when a person leaves (not when a visitor signs in), which resets the app:
  // nobody sees the previous person's chats, and a visitor's half-typed message survives.
  const [seen, setSeen] = useState<{ userId: string | null; visit: number }>({
    userId: null,
    visit: 0,
  });
  if (seen.userId !== userId) {
    setSeen({ userId, visit: seen.userId === null ? seen.visit : seen.visit + 1 });
    setDialog(null);
  }

  const openSignIn = useCallback((mode: SignInMode = "login") => setDialog(mode), []);
  const closeSignIn = useCallback(() => setDialog(null), []);
  const auth = useMemo(
    () => ({ user, isGuest: !demo && user === null, openSignIn }),
    [user, demo, openSignIn],
  );

  const failed = config.isError ? config : me.isError ? me : null;
  if (failed) {
    return (
      <Splash>
        <p>{describeError(failed.error).message}</p>
        <button type="button" className="button" onClick={() => void failed.refetch()}>
          Try again
        </button>
      </Splash>
    );
  }
  if (!config.data || (!demo && me.isPending)) return <Splash />;

  const dialogOpen = dialog !== null && auth.isGuest;
  return (
    <AuthContext.Provider value={auth}>
      <div className="app-root" inert={dialogOpen}>
        <Fragment key={seen.visit}>{children}</Fragment>
      </div>
      {dialogOpen && <SignInDialog config={config.data} initialMode={dialog} onClose={closeSignIn} />}
    </AuthContext.Provider>
  );
}
