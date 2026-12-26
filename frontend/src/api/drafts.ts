import { queryOptions, useIsMutating, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback } from "react";

import { authKeys } from "./auth";
import { ApiError, download, patchJson, postJson, request } from "./client";
import type {
  DraftMessageReply,
  DraftMessageRequest,
  DraftSummary,
  DraftTemplate,
  DraftView,
  UpdateDraftRequest,
} from "./types";

export const draftKeys = {
  list: ["draft-list"] as const,
  one: (id: string) => ["drafts", id] as const,
  templates: ["draft-templates"] as const,
  /** Marks everything that changes one draft. */
  changes: (id: string) => ["draft-change", id] as const,
};

/** Every draft of this person, the one saved last first. */
export function useDrafts(enabled = true) {
  return useQuery({
    enabled,
    queryKey: draftKeys.list,
    queryFn: () => request<DraftSummary[]>("/drafts"),
  });
}

export function draftQuery(id: string) {
  return queryOptions({
    queryKey: draftKeys.one(id),
    queryFn: () => request<DraftView>(`/drafts/${id}`),
  });
}

export function useDraft(id: string) {
  return useQuery(draftQuery(id));
}

/** Starts reading a draft that is about to be opened. */
export function useReadDraftAhead(): (id: string) => void {
  const queryClient = useQueryClient();
  return useCallback(
    (id) => void queryClient.prefetchQuery({ ...draftQuery(id), staleTime: 30_000 }),
    [queryClient],
  );
}

/** The department's formats. They change only with a new release of the app. */
export function useDraftTemplates() {
  return useQuery({
    queryKey: draftKeys.templates,
    queryFn: () => request<DraftTemplate[]>("/drafts/templates"),
    staleTime: Infinity,
  });
}

/**
 * One kind of change to a draft. All changes of a draft wait in one line: each starts from the
 * answer to the one before, so a few quick clicks in a row never collide with one another.
 */
function useDraftChange<Input, Reply>(
  id: string,
  send: (input: Input, now: DraftView) => Promise<Reply>,
  draftIn: (reply: Reply) => DraftView,
) {
  const queryClient = useQueryClient();
  const queryKey = draftKeys.one(id);
  return useMutation({
    mutationKey: draftKeys.changes(id),
    scope: { id: `draft-${id}` },
    mutationFn: async (input: Input) => {
      // A read still on its way would put the draft back to how it was before this change.
      await queryClient.cancelQueries({ queryKey });
      return send(input, await queryClient.ensureQueryData(draftQuery(id)));
    },
    onSuccess: (reply) => {
      queryClient.setQueryData(queryKey, draftIn(reply));
      void queryClient.invalidateQueries({ queryKey: draftKeys.list });
    },
    onError: async (error) => {
      // Refused as it stands: the draft is as it was. After anything else, show what is saved now.
      if (error instanceof ApiError && error.status === 422) return;
      const latest = queryClient.invalidateQueries({ queryKey });
      if (error instanceof ApiError && error.code === "DRAFT_CHANGED") await latest;
    },
  });
}

/** Whether a change of this draft is being saved. */
export function useDraftSaving(id: string): boolean {
  return useIsMutating({ mutationKey: draftKeys.changes(id) }) > 0;
}

export type DraftChange = Omit<UpdateDraftRequest, "revision">;

export function useUpdateDraft(id: string) {
  return useDraftChange(
    id,
    (change: DraftChange, now) =>
      patchJson<DraftView>(`/drafts/${id}`, { revision: now.revision, ...change }),
    (draft) => draft,
  );
}

/** Puts the same facts into another format, without reading the order again. */
export function useChangeFormat(id: string) {
  return useDraftChange(
    id,
    (template: string, now) =>
      postJson<DraftView>(`/drafts/${id}/format`, { revision: now.revision, template }),
    (draft) => draft,
  );
}

/** After something that counts as one of the day's messages. */
function useCountAgain() {
  const queryClient = useQueryClient();
  return { onSettled: () => void queryClient.invalidateQueries({ queryKey: authKeys.usage }) };
}

/** For the minutes after a release in which the server is still the one before it. */
const NO_SOURCES = { claims: [], citations: [], dropped_claims: 0, interpreted_as: null };

/** Changes the draft as the officer asks in their own words, or answers their question. `was` is the
 * draft before it. */
export function useAskDraft(id: string) {
  const ask = useDraftChange(
    id,
    async (asked: Omit<DraftMessageRequest, "revision">, was) => {
      const body = { revision: was.revision, ...asked };
      const reply = await postJson<DraftMessageReply>(`/drafts/${id}/messages`, body);
      return { was, ...NO_SOURCES, ...reply };
    },
    (reply) => reply.draft,
  );
  const count = useCountAgain();
  return { isPending: ask.isPending, send: (asked: Omit<DraftMessageRequest, "revision">) => ask.mutateAsync(asked, count) };
}

/** Reads the order again; what the officer entered stays. */
export function useRereadDraft(id: string) {
  const reread = useDraftChange(
    id,
    (_: void, now) => postJson<DraftView>(`/drafts/${id}/reread`, { revision: now.revision }),
    (draft) => draft,
  );
  const count = useCountAgain();
  return { ...reread, mutate: () => reread.mutate(undefined, count) };
}

export function useDeleteDraft() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => request<void>(`/drafts/${id}`, { method: "DELETE" }),
    onSuccess: (_result, id) => {
      queryClient.removeQueries({ queryKey: draftKeys.one(id) });
      return queryClient.invalidateQueries({ queryKey: draftKeys.list });
    },
  });
}

/** Downloads the Word file, with every change that is still being saved. The server refuses (409)
 * while anything blocks it. */
export function useDownloadDraft(id: string) {
  const queryClient = useQueryClient();
  return useMutation({
    scope: { id: `draft-${id}` },
    mutationFn: () => download(`/drafts/${id}/document.docx`, "Draft.docx"),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: draftKeys.list }),
  });
}
