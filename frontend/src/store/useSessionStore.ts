"use client"

import { create } from "zustand"
import { ChatSession, Citation, DocumentScope, Message } from "@/types"
import { chatApi } from "@/services/api"
import { toast } from "sonner"

interface SessionState {
  sessions: ChatSession[];
  activeSessionId: string | null;
  messagesBySession: Record<string, Message[]>;
  isLoading: boolean;
  isLoadingMessages: boolean;
  isStreaming: boolean;
  sessionsLoaded: boolean;
  isCreatingSession: boolean;
  abortController: AbortController | null;

  // Actions
  setActiveSessionId: (id: string | null) => void;
  loadSessions: () => Promise<void>;
  syncSessionFromUrl: (urlSessionId: string | null, onInvalidUrl: (fallbackId: string | null) => void) => Promise<void>;
  loadMessages: (sessionId: string) => Promise<void>;
  createSession: (title?: string, documentFilter?: string | null) => Promise<string>;
  deleteSession: (id: string) => Promise<void>;
  updateSession: (id: string, updates: Partial<ChatSession>) => Promise<void>;
  sendMessage: (
    sessionId: string,
    text: string,
    documentFilter?: string | null,
    hasRetried?: boolean,
    documentScope?: DocumentScope,
    documentIds?: string[]
  ) => Promise<void>;
  abortStream: () => void;
  addMessage: (sessionId: string, message: Message) => void;
}

export const useSessionStore = create<SessionState>((set, get) => ({
  sessions: [],
  activeSessionId: null,
  messagesBySession: {},
  isLoading: false,
  isLoadingMessages: false,
  isStreaming: false,
  sessionsLoaded: false,
  isCreatingSession: false,
  abortController: null,

  setActiveSessionId: (id) => set({ activeSessionId: id }),

  abortStream: () => {
    const controller = get().abortController
    if (controller) {
      controller.abort()
      set({ abortController: null, isLoadingMessages: false, isStreaming: false })
    }
  },

  loadSessions: async () => {
    set({ isLoading: true })
    try {
      const sessions = await chatApi.getSessions()
      const currentActive = get().activeSessionId
      const activeIsValid = Boolean(currentActive && sessions.some((s) => s.session_id === currentActive))

      let nextActive: string | null = currentActive
      if (!activeIsValid) {
        nextActive = sessions.length > 0 ? sessions[0].session_id : null
      }

      set({ sessions, activeSessionId: nextActive, isLoading: false, sessionsLoaded: true })
    } catch (error) {
      set({ isLoading: false, sessionsLoaded: true })
      console.warn("Failed to load sessions:", error)
      toast.error("Failed to load chat sessions from server")
    }
  },

  syncSessionFromUrl: async (urlSessionId, onInvalidUrl) => {
    if (!urlSessionId || !get().sessionsLoaded) return

    const { sessions, activeSessionId } = get()
    const existsLocally = sessions.some((s) => s.session_id === urlSessionId)
    if (existsLocally) {
      if (activeSessionId !== urlSessionId) {
        set({ activeSessionId: urlSessionId })
      }
      return
    }

    // Verify directly against backend in case sessions list is stale
    try {
      await chatApi.getMessages(urlSessionId)
      set({ activeSessionId: urlSessionId })
      await get().loadSessions()
    } catch {
      const fallbackId = sessions.length > 0 ? sessions[0].session_id : null
      set({ activeSessionId: fallbackId })
      toast.info("That chat session was not found. Restored your workspace.")
      onInvalidUrl(fallbackId)
    }
  },

  loadMessages: async (sessionId: string) => {
    set({ isLoadingMessages: true })
    try {
      const msgs = await chatApi.getMessages(sessionId)
      set((state) => ({
        messagesBySession: {
          ...state.messagesBySession,
          [sessionId]: msgs,
        },
        isLoadingMessages: false,
      }))
    } catch (error) {
      set({ isLoadingMessages: false })
      const status = (error as { response?: { status?: number } })?.response?.status
      if (status === 404) {
        const remaining = get().sessions.filter((s) => s.session_id !== sessionId)
        const fallbackId = remaining.length > 0 ? remaining[0].session_id : null
        set({ sessions: remaining, activeSessionId: fallbackId })
        if (typeof window !== "undefined") {
          window.history.replaceState(null, "", fallbackId ? `/?session=${fallbackId}` : "/")
        }
        return
      }
      console.warn(`Failed to load messages for session ${sessionId}:`, error)
      toast.error("Failed to load message history")
    }
  },

  createSession: async (title, documentFilter) => {
    if (get().isCreatingSession) {
      const existing = get().activeSessionId
      if (existing) return existing
    }
    set({ isLoading: true, isCreatingSession: true })
    try {
      const newSession = await chatApi.createSession(title, documentFilter)
      set((state) => ({
        sessions: [newSession, ...state.sessions],
        activeSessionId: newSession.session_id,
        messagesBySession: {
          ...state.messagesBySession,
          [newSession.session_id]: [],
        },
        isLoading: false,
        isCreatingSession: false,
      }))
      toast.success("New chat session created")
      return newSession.session_id
    } catch (error) {
      set({ isLoading: false, isCreatingSession: false })
      console.warn("Failed to create session:", error)
      toast.error("Failed to create new session")
      throw error
    }
  },

  deleteSession: async (id) => {
    try {
      await chatApi.deleteSession(id)
      set((state) => {
        const updated = state.sessions.filter((s) => s.session_id !== id)
        const currentActive = state.activeSessionId
        let nextActive = currentActive
        if (currentActive === id) {
          nextActive = updated.length > 0 ? updated[0].session_id : null
        }

        const newMessagesBySession = { ...state.messagesBySession }
        delete newMessagesBySession[id]

        return {
          sessions: updated,
          activeSessionId: nextActive,
          messagesBySession: newMessagesBySession,
        }
      })
      toast.success("Session deleted successfully")
    } catch (error) {
      console.warn(`Failed to delete session ${id}:`, error)
      toast.error("Failed to delete chat session")
    }
  },

  updateSession: async (id, updates) => {
    try {
      const updated = await chatApi.updateSession(id, updates)
      set((state) => ({
        sessions: state.sessions.map((s) => (s.session_id === id ? updated : s)),
      }))
    } catch (error) {
      console.warn(`Failed to update session ${id}:`, error)
      toast.error("Failed to update session settings")
    }
  },

  sendMessage: async (sessionId, text, documentFilter, hasRetried = false, documentScope, documentIds) => {
    let targetSessionId = sessionId

    // Ensure a valid backend session exists before streaming
    if (!targetSessionId || (!hasRetried && get().sessionsLoaded && !get().sessions.some((s) => s.session_id === targetSessionId))) {
      try {
        targetSessionId = await get().createSession("New Chat", documentFilter)
        if (typeof window !== "undefined") {
          window.history.replaceState(null, "", `/?session=${targetSessionId}`)
        }
      } catch {
        return
      }
    }

    const userMsg: Message = {
      message_id: `user-${Date.now()}`,
      session_id: targetSessionId,
      role: "user",
      content: text,
      timestamp: new Date().toISOString(),
    }

    const assistantMsgId = `assistant-${Date.now()}`
    const controller = new AbortController()

    if (!hasRetried) {
      get().addMessage(targetSessionId, userMsg)
    }
    set({ isLoadingMessages: true, isStreaming: false, abortController: controller })

    let assistantAdded = false
    let provisionalCitations: Citation[] = []
    let streamError: string | null = null

    const updateAssistantMessage = (updater: (msg: Message) => Message) => {
      set((state) => {
        const list = state.messagesBySession[targetSessionId] || []
        return {
          messagesBySession: {
            ...state.messagesBySession,
            [targetSessionId]: list.map((m) => (m.message_id === assistantMsgId ? updater(m) : m)),
          },
        }
      })
    }

    try {
      await chatApi.streamMessage(
        targetSessionId,
        text,
        documentFilter,
        {
          onMetadata: (meta) => {
            provisionalCitations = meta.sources || []
          },
          onDelta: (deltaContent) => {
            if (!assistantAdded) {
              assistantAdded = true
              const provisionalMsg: Message = {
                message_id: assistantMsgId,
                session_id: targetSessionId,
                role: "assistant",
                content: deltaContent,
                timestamp: new Date().toISOString(),
                citations: provisionalCitations,
                isStreaming: true,
              }
              get().addMessage(targetSessionId, provisionalMsg)
              set({ isStreaming: true })
            } else {
              updateAssistantMessage((m) => ({
                ...m,
                content: m.content + deltaContent,
              }))
            }
          },
          onDone: (doneData) => {
            if (!assistantAdded) {
              assistantAdded = true
              get().addMessage(targetSessionId, {
                message_id: assistantMsgId,
                session_id: targetSessionId,
                role: "assistant",
                content: doneData.answer,
                timestamp: new Date().toISOString(),
                citations: doneData.sources || provisionalCitations,
                response_time: doneData.response_time,
                prompt_tokens: doneData.prompt_tokens,
                completion_tokens: doneData.completion_tokens,
                isStreaming: false,
              })
            } else {
              updateAssistantMessage((m) => ({
                ...m,
                content: doneData.replaced ? doneData.answer : m.content,
                citations: doneData.sources || m.citations,
                response_time: doneData.response_time,
                prompt_tokens: doneData.prompt_tokens,
                completion_tokens: doneData.completion_tokens,
                isStreaming: false,
              }))
            }
          },
          onError: (errData) => {
            streamError = errData.message || "Streaming error occurred"
          },
        },
        controller.signal,
        documentScope,
        documentIds
      )

      if (streamError) {
        toast.error(streamError)
        if (assistantAdded) {
          updateAssistantMessage((m) => ({
            ...m,
            content: `${m.content}\n\n❌ **Error**: ${streamError}`,
            isStreaming: false,
          }))
        } else {
          get().addMessage(targetSessionId, {
            message_id: `error-${Date.now()}`,
            session_id: targetSessionId,
            role: "assistant",
            content: `❌ **Error**: ${streamError}`,
            timestamp: new Date().toISOString(),
          })
        }
        return
      }

      const sessions = await chatApi.getSessions()
      set({ sessions })
    } catch (error) {
      if ((error as Error)?.name === "AbortError") {
        if (assistantAdded) {
          updateAssistantMessage((m) => ({ ...m, isStreaming: false }))
        }
        toast.info("Response generation stopped")
        return
      }

      const errStatus = (error as Error & { status?: number })?.status
      if (errStatus === 404 && !hasRetried) {
        // Recover once from a stale session ID by creating a fresh backend session
        try {
          const freshId = await get().createSession("New Chat", documentFilter)
          if (typeof window !== "undefined") {
            window.history.replaceState(null, "", `/?session=${freshId}`)
          }
          get().addMessage(freshId, { ...userMsg, session_id: freshId })
          await get().sendMessage(freshId, text, documentFilter, true, documentScope, documentIds)
          return
        } catch {
          // Fall through to error display
        }
      }

      const errMsg = error instanceof Error ? error.message : "Failed to get AI response"
      console.warn("Stream message error:", errMsg)
      toast.error(errMsg)

      if (assistantAdded) {
        updateAssistantMessage((m) => ({
          ...m,
          content: `${m.content}\n\n❌ **Error**: ${errMsg}`,
          isStreaming: false,
        }))
      } else {
        get().addMessage(targetSessionId, {
          message_id: `error-${Date.now()}`,
          session_id: targetSessionId,
          role: "assistant",
          content: `❌ **Error**: ${errMsg}.`,
          timestamp: new Date().toISOString(),
        })
      }
    } finally {
      set({ isLoadingMessages: false, isStreaming: false, abortController: null })
    }
  },

  addMessage: (sessionId, message) =>
    set((state) => {
      const currentMsgs = state.messagesBySession[sessionId] || []
      return {
        messagesBySession: {
          ...state.messagesBySession,
          [sessionId]: [...currentMsgs, message],
        },
      }
    }),
}))
