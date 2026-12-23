import { MutationCache, QueryCache, QueryClient } from "@tanstack/react-query";

import { ApiError } from "./api/client";
import { authKeys } from "./api/auth";
import { KEPT } from "./lib/useKept";

/**
 * Retry transient failures (network, 5xx) a couple of times; never retry a 4xx.
 * Any request answered "please sign in" (an expired session, for example) sends the person
 * back to the sign-in screen instead of showing a confusing error.
 */
export function createQueryClient(): QueryClient {
  const client: QueryClient = new QueryClient({
    queryCache: new QueryCache({ onError: (error) => onFailure(client, error) }),
    mutationCache: new MutationCache({ onError: (error) => onFailure(client, error) }),
    defaultOptions: {
      queries: {
        retry: (failureCount, error) => {
          const clientError = error instanceof ApiError && error.status >= 400 && error.status < 500;
          return !clientError && failureCount < 2;
        },
      },
    },
  });
  client.setQueryDefaults([KEPT], { gcTime: Infinity });
  return client;
}

function onFailure(client: QueryClient, error: unknown): void {
  if (error instanceof ApiError && error.code === "UNAUTHENTICATED") {
    client.setQueryData(authKeys.me, null);
  }
}
