"use client"

import * as React from "react"
import { useRouter, useSearchParams } from "next/navigation"
import { useSessionStore } from "@/store/useSessionStore"
import { ChatContainer } from "@/features/chat/components/ChatContainer"

function SessionSync() {
  const router = useRouter()
  const searchParams = useSearchParams()
  const sessionId = searchParams.get("session")
  const { sessionsLoaded, syncSessionFromUrl } = useSessionStore()

  React.useEffect(() => {
    if (!sessionsLoaded || !sessionId) return
    syncSessionFromUrl(sessionId, (fallbackId) => {
      router.replace(fallbackId ? `/?session=${fallbackId}` : "/")
    })
  }, [sessionId, sessionsLoaded, syncSessionFromUrl, router])

  return null
}

export default function Home() {
  return (
    <>
      <React.Suspense fallback={null}>
        <SessionSync />
      </React.Suspense>
      <ChatContainer />
    </>
  )
}
