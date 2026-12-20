import { createContext, useContext } from "react";

import type { AuthUser } from "../../api/types";

/** The signed-in person. It is null in demo mode and in tests, where nobody signs in. */
export const AuthContext = createContext<AuthUser | null>(null);

export function useCurrentUser(): AuthUser | null {
  return useContext(AuthContext);
}
