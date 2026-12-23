import { ChatSession, Citation, DocumentFile, DocumentScope, Message, SearchMatch, Statistics } from "@/types"
import { apiClient } from "./apiClient"

export interface StreamEventCallbacks {
  onMetadata?: (data: {
    retrieval_confidence: string;
    sources: Citation[];
    retrieval_time: number;
    session_id?: string | null;
  }) => void;
  onDelta?: (content: string) => void;
  onDone?: (data: {
    answer: string;
    validated: boolean;
    replaced: boolean;
    retrieval_confidence: string;
    sources: Citation[];
    response_time: number;
    ttft?: number;
    prompt_tokens?: number;
    completion_tokens?: number;
    session_id?: string | null;
  }) => void;
  onError?: (data: { status_code?: number; message: string }) => void;
}

interface AnswerResponse {
  success: boolean;
  question: string;
  answer: string;
  retrieval_confidence: string;
  sources: {
    document_name: string;
    page_number: number;
    chunk_id: number;
    similarity_score: number;
  }[];
  response_time: number;
  session_id: string;
}

interface StorageResponse {
  success: boolean;
  filename: string;
  document_id: string;
  collection_name: string;
  stored_chunks: number;
  vector_dimension: number;
  storage_time: number;
}

export const chatApi = {
  getSessions: async (): Promise<ChatSession[]> => {
    const response = await apiClient.get<ChatSession[]>("/api/chat/sessions")
    return response.data
  },
  
  createSession: async (title?: string, documentFilter?: string | null): Promise<ChatSession> => {
    const response = await apiClient.post<ChatSession>("/api/chat/session", {
      title: title || null,
      document_filter: documentFilter === "all" ? null : (documentFilter || null),
    })
    return response.data
  },

  deleteSession: async (id: string): Promise<void> => {
    await apiClient.delete(`/api/chat/session/${id}`)
  },

  getMessages: async (sessionId: string): Promise<Message[]> => {
    const response = await apiClient.get<{ success: boolean; history: Message[] }>(`/api/chat/session/${sessionId}`)
    return response.data.history
  },

  sendMessage: async (sessionId: string, text: string, documentFilter?: string | null): Promise<Message> => {
    const response = await apiClient.post<AnswerResponse>("/api/chat", {
      question: text,
      session_id: sessionId,
      document_id: documentFilter === "all" ? null : (documentFilter || null),
    })
    const data = response.data
    return {
      message_id: `msg-${Date.now()}-${Math.random().toString(36).substring(2, 6)}`,
      session_id: data.session_id || sessionId,
      role: "assistant",
      content: data.answer,
      timestamp: new Date().toISOString(),
      citations: data.sources || [],
      response_time: data.response_time,
    }
  },

  updateSession: async (id: string, updates: Partial<ChatSession>): Promise<ChatSession> => {
    const response = await apiClient.patch<ChatSession>(`/api/chat/session/${id}`, {
      title: updates.title,
      favorite: updates.favorite,
      pinned: updates.pinned,
      archived: updates.archived,
    })
    return response.data
  },

  streamMessage: async (
    sessionId: string,
    text: string,
    documentFilter: string | null | undefined,
    callbacks: StreamEventCallbacks,
    signal?: AbortSignal,
    documentScope?: DocumentScope,
    documentIds?: string[]
  ): Promise<void> => {
    const baseUrl = process.env.NEXT_PUBLIC_API_URL || ""
    const ids = (documentIds && documentIds.length > 0)
      ? documentIds
      : (documentFilter && documentFilter !== "all" ? [documentFilter] : [])
    const scope: DocumentScope = documentScope || (ids.length > 1 ? "selected" : ids.length === 1 ? "single" : "all")

    const response = await fetch(`${baseUrl}/api/chat/stream`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
      },
      body: JSON.stringify({
        question: text,
        session_id: sessionId,
        document_scope: scope,
        document_ids: scope === "all" || scope === "none" ? [] : ids,
        document_id: scope === "single" && ids.length === 1 ? ids[0] : null,
      }),
      signal,
    })

    if (!response.ok) {
      let errMessage = `Request failed with status ${response.status}`
      try {
        const errJson = await response.json()
        if (errJson?.message) {
          errMessage = errJson.message
        }
      } catch {
        // Ignore JSON parse failure
      }
      const err = new Error(errMessage) as Error & { status?: number }
      err.status = response.status
      throw err
    }

    if (!response.body) {
      throw new Error("Streaming is not supported by the browser or response body is empty.")
    }

    const reader = response.body.getReader()
    const decoder = new TextDecoder("utf-8")
    let buffer = ""

    while (true) {
      const { value, done } = await reader.read()
      if (done) break

      buffer += decoder.decode(value, { stream: true })
      const lines = buffer.split("\n\n")
      buffer = lines.pop() || ""

      for (const block of lines) {
        const trimmed = block.trim()
        if (!trimmed.startsWith("data:")) continue
        const jsonStr = trimmed.slice(5).trim()
        if (!jsonStr) continue

        try {
          const event = JSON.parse(jsonStr)
          if (event.type === "metadata") {
            callbacks.onMetadata?.(event)
          } else if (event.type === "delta" && typeof event.content === "string") {
            callbacks.onDelta?.(event.content)
          } else if (event.type === "done") {
            callbacks.onDone?.(event)
          } else if (event.type === "error") {
            callbacks.onError?.(event)
          }
        } catch (parseErr) {
          console.error("Failed to parse SSE event:", parseErr)
        }
      }
    }
  }
}

export const documentApi = {
  getDocuments: async (): Promise<DocumentFile[]> => {
    const response = await apiClient.get<{ documents: DocumentFile[] }>("/api/documents")
    return response.data.documents
  },

  uploadDocument: async (file: File): Promise<StorageResponse> => {
    const formData = new FormData()
    formData.append("file", file)
    const response = await apiClient.post<StorageResponse>("/api/upload", formData, {
      headers: {
        "Content-Type": "multipart/form-data",
      },
    })
    return response.data
  },

  deleteDocument: async (id: string): Promise<void> => {
    await apiClient.delete(`/api/documents/${id}`)
  }
}

export const searchApi = {
  search: async (query: string, sessionId?: string | null): Promise<SearchMatch[]> => {
    const response = await apiClient.get<{ success: boolean; query: string; matches: SearchMatch[] }>("/api/chat/search", {
      params: {
        query,
        session_id: sessionId || undefined,
      },
    })
    return response.data.matches || []
  }
}

export const statisticsApi = {
  getStatistics: async (): Promise<Statistics> => {
    const response = await apiClient.get<Statistics>("/api/statistics")
    return response.data
  }
}
