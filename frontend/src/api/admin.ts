import { useQuery } from "@tanstack/react-query";

import { request } from "./client";
import type {
  AdminAuditEntry,
  AdminConversation,
  AdminDocumentText,
  AdminUserDetail,
  AdminUsers,
} from "./types";

const base = (userId: string) => `/admin/users/${userId}`;

export function useAdminUsers() {
  return useQuery({
    queryKey: ["admin", "users"] as const,
    queryFn: () => request<AdminUsers>("/admin/users"),
    retry: false,
  });
}

/** Each of these opens someone's data, and the server writes that to the audit log. */
export function useAdminUser(userId: string) {
  return useQuery({
    queryKey: ["admin", "user", userId] as const,
    queryFn: () => request<AdminUserDetail>(base(userId)),
    retry: false,
    staleTime: 0,
  });
}

export function useAdminConversation(userId: string, conversationId: string) {
  return useQuery({
    queryKey: ["admin", "conversation", conversationId] as const,
    queryFn: () =>
      request<AdminConversation>(
        `${base(userId)}/conversations/${conversationId}`,
      ),
    retry: false,
  });
}

export function useAdminDocument(userId: string, documentId: string) {
  return useQuery({
    queryKey: ["admin", "document", documentId] as const,
    queryFn: () =>
      request<AdminDocumentText>(`${base(userId)}/documents/${documentId}`),
    retry: false,
  });
}

export function useAdminAudit() {
  return useQuery({
    queryKey: ["admin", "audit"] as const,
    queryFn: () => request<AdminAuditEntry[]>("/admin/audit"),
    retry: false,
    staleTime: 0,
  });
}
