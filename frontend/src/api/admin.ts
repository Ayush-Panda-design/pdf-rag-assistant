import { useQuery } from "@tanstack/react-query";

import { request } from "./client";
import type { AdminUsers } from "./types";

export function useAdminUsers(enabled: boolean) {
  return useQuery({
    enabled,
    queryKey: ["admin", "users"] as const,
    queryFn: () => request<AdminUsers>("/admin/users"),
    retry: false,
  });
}
