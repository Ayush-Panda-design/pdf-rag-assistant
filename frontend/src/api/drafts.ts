import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { authKeys } from "./auth";
import { download, patchJson, postJson, request } from "./client";
import type {
  DraftMessageReply,
  DraftMessageRequest,
  DraftSummary,
  DraftTemplate,
  DraftView,
  UpdateDraftRequest,
} from "./types";

export const draftKeys = {
  forDocument: (documentId: string) => ["documents", documentId, "drafts"] as const,
  one: (id: string) => ["drafts", id] as const,
  templates: ["draft-templates"] as const,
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

/** The department's formats. They change only with a new release of the app. */
export function useDraftTemplates() {
  return useQuery({
    queryKey: draftKeys.templates,
    queryFn: () => request<DraftTemplate[]>("/drafts/templates"),
    staleTime: Infinity,
  });
}

/** Puts the same facts into another format, without reading the order again. */
export function useChangeFormat(id: string) {
  const store = useStore();
  return useMutation({
    mutationFn: (body: { revision: number; template: string }) =>
      postJson<DraftView>(`/drafts/${id}/format`, body),
    onSuccess: store,
  });
}

export function useUpdateDraft(id: string) {
  const store = useStore();
  return useMutation({
    mutationFn: (body: UpdateDraftRequest) => patchJson<DraftView>(`/drafts/${id}`, body),
    onSuccess: store,
  });
}

/** Changes the draft as the officer asks in their own words. Counts as one message of the day. */
export function useAskDraft(id: string) {
  const store = useStore();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: DraftMessageRequest) =>
      postJson<DraftMessageReply>(`/drafts/${id}/messages`, body),
    onSuccess: (reply) => store(reply.draft),
    // It was changed elsewhere, or the answer was lost on the way: show the draft as it is now.
    onError: () => void queryClient.invalidateQueries({ queryKey: draftKeys.one(id) }),
    onSettled: () => void queryClient.invalidateQueries({ queryKey: authKeys.usage }),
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
export function downloadDraft(id: string): Promise<void> {
  return download(`/drafts/${id}/document.docx`, "Draft.docx");
}
