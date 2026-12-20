import { createContext, useContext } from "react";

import type { AuthUser } from "../../api/types";

export type SignInMode = "login" | "signup";

export interface Auth {
  user: AuthUser | null;
  /** True for a visitor who may look around but must sign in to upload or ask. */
  isGuest: boolean;
  openSignIn: (mode?: SignInMode) => void;
}

/** The default is demo mode: full access with no account. Tests of the app itself use it too. */
export const AuthContext = createContext<Auth>({
  user: null,
  isGuest: false,
  openSignIn: () => undefined,
});

export function useAuth(): Auth {
  return useContext(AuthContext);
}
