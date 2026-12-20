import type { ReactNode } from "react";

import { useAuthConfig, useMe } from "../../api/auth";
import { describeError } from "../../lib/errors";
import { AuthContext } from "./AuthContext";
import { SignInPage } from "./SignInPage";

function Splash({ children }: { children?: ReactNode }) {
  return (
    <main className="auth-page">
      <div className="auth-splash" role="status" aria-live="polite">
        {children ?? "Loading…"}
      </div>
    </main>
  );
}

/** Shows the app to signed-in people and the sign-in screen to everyone else. */
export function AuthGate({ children }: { children: ReactNode }) {
  const config = useAuthConfig();
  const demo = config.data?.mode === "demo";
  const me = useMe(config.isSuccess && !demo);

  if (config.isError) {
    return (
      <Splash>
        <p>{describeError(config.error).message}</p>
        <button type="button" className="button" onClick={() => void config.refetch()}>
          Try again
        </button>
      </Splash>
    );
  }
  if (!config.data) return <Splash />;
  if (demo) return <>{children}</>;
  if (me.isError) {
    return (
      <Splash>
        <p>{describeError(me.error).message}</p>
        <button type="button" className="button" onClick={() => void me.refetch()}>
          Try again
        </button>
      </Splash>
    );
  }
  if (me.isPending) return <Splash />;
  if (!me.data) return <SignInPage config={config.data} />;
  return <AuthContext.Provider value={me.data}>{children}</AuthContext.Provider>;
}
