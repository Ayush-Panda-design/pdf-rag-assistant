import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { config } from "../config";
import { authKeys } from "./auth";
import { ApiError, postJson, request } from "./client";
import type { DraftSummary, DraftView, UpdateDraftRequest } from "./types";

export const draftKeys = {
  forDocument: (documentId: string) => ["documents", documentId, "drafts"] as const,
  one: (id: string) => ["drafts", id] as const,
};

export function useDrafts(documentId: string) {
  return useQuery({
    queryKey: draftKeys.forDocument(documentId),
    queryFn: () => request<DraftSummary[]>(`/documents/${documentId}/drafts`),
  });
}

export function useDraft(id: string | null) {
  return useQuery({
    queryKey: draftKeys.one(id ?? ""),
    enabled: id !== null,
    queryFn: () => request<DraftView>(`/drafts/${id}`),
  });
}

function useStore() {
  const queryClient = useQueryClient();
  return (draft: DraftView) => {
    queryClient.setQueryData(draftKeys.one(draft.id), draft);
    void queryClient.invalidateQueries({ queryKey: draftKeys.forDocument(draft.document_id) });
  };
}

/** Reads the order with the AI (one message from the day's allowance) and starts a draft. */
export function useCreateDraft() {
  const store = useStore();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (documentId: string) =>
      postJson<DraftView>("/drafts", { document_id: documentId, template: "show_cause_wa_pending" }),
    onSuccess: (draft) => {
      store(draft);
      void queryClient.invalidateQueries({ queryKey: authKeys.usage });
    },
  });
}

export function useUpdateDraft(id: string) {
  const store = useStore();
  return useMutation({
    mutationFn: (body: UpdateDraftRequest) =>
      request<DraftView>(`/drafts/${id}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      }),
    onSuccess: store,
  });
}

export function useRereadDraft(id: string) {
  const store = useStore();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (revision: number) => postJson<DraftView>(`/drafts/${id}/reread`, { revision }),
    onSuccess: (draft) => {
      store(draft);
      void queryClient.invalidateQueries({ queryKey: authKeys.usage });
    },
  });
}

export function useDeleteDraft(documentId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => request<void>(`/drafts/${id}`, { method: "DELETE" }),
    onSuccess: () =>
      void queryClient.invalidateQueries({ queryKey: draftKeys.forDocument(documentId) }),
  });
}

/** Downloads the Word file. The server refuses (409) while anything still blocks it. */
export async function downloadDraft(id: string): Promise<void> {
  let response: Response;
  try {
    response = await fetch(`${config.apiBaseUrl}/api/v1/drafts/${id}/document.docx`, {
      credentials: "include",
    });
  } catch {
    throw new ApiError(0, "NETWORK_ERROR", "Could not reach the server.");
  }
  if (!response.ok) {
    let code = "INTERNAL_ERROR";
    let message = `The download failed (${response.status}).`;
    try {
      const body = (await response.json()) as { error?: { code?: string; message?: string } };
      code = body.error?.code ?? code;
      message = body.error?.message ?? message;
    } catch {
      // not JSON
    }
    throw new ApiError(response.status, code, message);
  }
  const disposition = response.headers.get("Content-Disposition") ?? "";
  const match = /filename\*=UTF-8''([^;]+)/.exec(disposition);
  const name = match?.[1] ? decodeURIComponent(match[1]) : "Show cause affidavit.docx";
  const url = URL.createObjectURL(await response.blob());
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  document.body.append(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 10_000);
}
