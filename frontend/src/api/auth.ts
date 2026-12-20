import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { ApiError, postJson, request } from "./client";
import type { AuthConfig, AuthUser, Usage } from "./types";

export const authKeys = {
  config: ["auth", "config"] as const,
  me: ["auth", "me"] as const,
  usage: ["auth", "usage"] as const,
};

export function useAuthConfig() {
  return useQuery({
    queryKey: authKeys.config,
    queryFn: () => request<AuthConfig>("/auth/config"),
    staleTime: Infinity,
  });
}

/** The signed-in person, or null when nobody is signed in. */
export function useMe(enabled: boolean) {
  return useQuery({
    queryKey: authKeys.me,
    enabled,
    staleTime: 60_000,
    queryFn: async (): Promise<AuthUser | null> => {
      try {
        return await request<AuthUser>("/auth/me");
      } catch (error) {
        if (error instanceof ApiError && error.code === "UNAUTHENTICATED") return null;
        throw error;
      }
    },
  });
}

/** Everything a successful sign-in or sign-up does the same way. */
function useStartSession<T>(call: (input: T) => Promise<AuthUser>) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: call,
    onSuccess: (user) => {
      queryClient.removeQueries({ predicate: (q) => q.queryKey[0] !== "auth" });
      queryClient.setQueryData(authKeys.me, user);
    },
  });
}

export function useLogin() {
  return useStartSession((body: { email: string; password: string }) =>
    postJson<AuthUser>("/auth/login", body),
  );
}

export function useSignup() {
  return useStartSession((body: { email: string; password: string; name: string }) =>
    postJson<AuthUser>("/auth/signup", body),
  );
}

export function useGoogleLogin() {
  return useStartSession((credential: string) => postJson<AuthUser>("/auth/google", { credential }));
}

/** Signs out here, or on every device, and forgets everything this browser knew about the person. */
export function useLogout(everywhere = false) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => request<void>(everywhere ? "/auth/logout-all" : "/auth/logout", { method: "POST" }),
    onSettled: () => {
      try {
        localStorage.removeItem("pdfrag.selectedDocument");
      } catch {
        // Storage unavailable; nothing was kept there.
      }
      queryClient.removeQueries({ predicate: (q) => q.queryKey[0] !== "auth" });
      queryClient.setQueryData(authKeys.me, null);
    },
  });
}

export function useUsage(enabled: boolean) {
  return useQuery({
    queryKey: authKeys.usage,
    enabled,
    queryFn: () => request<Usage>("/auth/usage"),
    staleTime: 0,
  });
}
