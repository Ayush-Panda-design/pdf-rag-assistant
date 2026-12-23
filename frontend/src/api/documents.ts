import { queryOptions, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { config } from "../config";
import { authKeys } from "./auth";
import { request } from "./client";
import type { DocumentPage, DocumentView, UploadResponse } from "./types";

export const documentKeys = {
  all: ["documents"] as const,
  one: (id: string) => ["documents", id] as const,
};

export function useDocuments(enabled = true) {
  return useQuery({
    enabled,
    queryKey: documentKeys.all,
    queryFn: () => request<DocumentView[]>("/documents"),
    // Keep the list's status badges honest while anything is still being processed.
    refetchInterval: (query) =>
      query.state.data?.some((document) => document.status === "processing")
        ? config.pollIntervalMs
        : false,
  });
}

export function documentQuery(id: string) {
  return queryOptions({
    queryKey: documentKeys.one(id),
    queryFn: () => request<DocumentView>(`/documents/${id}`),
  });
}

/** Polls while the document is being processed, and stops once it is ready or failed. */
export function useDocument(id: string | null) {
  const queryClient = useQueryClient();
  return useQuery({
    ...documentQuery(id ?? ""),
    enabled: id !== null,
    // The list already holds it: the page opens with that while the latest is fetched.
    placeholderData: () =>
      queryClient.getQueryData<DocumentView[]>(documentKeys.all)?.find((document) => document.id === id),
    refetchInterval: (query) =>
      query.state.data?.status === "processing" ? config.pollIntervalMs : false,
  });
}

/** Section headings from the document, offered as starter questions. Empty if it has none. */
export function useTopics(id: string, enabled: boolean) {
  return useQuery({
    queryKey: [...documentKeys.one(id), "topics"],
    enabled,
    staleTime: Infinity,
    queryFn: () => request<{ topics: string[] }>(`/documents/${id}/topics`),
  });
}

/** One whole page, to compare a rule or a fact with where it was found. */
export function useDocumentPage(id: string | null, page: number) {
  return useQuery({
    queryKey: [...documentKeys.one(id ?? "none"), "pages", page],
    enabled: id !== null,
    staleTime: Infinity,
    queryFn: () => request<DocumentPage>(`/documents/${id}/pages/${page}`),
  });
}

export function useUploadDocument() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (file: File) => {
      const form = new FormData();
      form.append("file", file);
      return request<UploadResponse>("/documents", { method: "POST", body: form });
    },
    onSuccess: (document) => {
      queryClient.setQueryData(documentKeys.one(document.id), document);
      void queryClient.invalidateQueries({ queryKey: documentKeys.all });
      void queryClient.invalidateQueries({ queryKey: authKeys.usage });
    },
  });
}

export function useDeleteDocument() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => request<void>(`/documents/${id}`, { method: "DELETE" }),
    onSuccess: (_result, id) => {
      queryClient.removeQueries({ queryKey: documentKeys.one(id) });
      void queryClient.invalidateQueries({ queryKey: documentKeys.all });
      void queryClient.invalidateQueries({ queryKey: authKeys.usage });
    },
  });
}
