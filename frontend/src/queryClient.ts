import { QueryClient } from "@tanstack/react-query";

import { ApiError } from "./api/client";

/** Retry transient failures (network, 5xx) a couple of times; never retry a 4xx. */
export function createQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: {
        retry: (failureCount, error) => {
          const clientError = error instanceof ApiError && error.status >= 400 && error.status < 500;
          return !clientError && failureCount < 2;
        },
      },
    },
  });
}
