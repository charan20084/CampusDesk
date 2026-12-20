import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent, type KeyboardEvent } from 'react'
import { useSearchParams } from 'react-router-dom'
import {
  AlertCircle,
  BookOpen,
  Bot,
  Loader2,
  MessageSquarePlus,
  RefreshCw,
  Send,
  User as UserIcon,
} from 'lucide-react'
import { DashboardLayout } from '../layouts/DashboardLayout'
import { TicketDraftCard } from '../components/TicketDraftCard'
import { chatService } from '../services/chatService'
import { ApiError } from '../services/apiClient'
import type {
  CategorySummary,
  ChatMessage,
  Conversation,
  DepartmentSummary,
  TicketDraft,
} from '../types/chat'

const SUGGESTED_QUESTIONS = [
  'What are the Campus Central Library operating hours on weekdays?',
  'Where can I book a quiet group study room?',
  'What is the hostel curfew policy for residents?',
]

const POLL_INTERVAL_MS = 2000
const POLL_TIMEOUT_MS = 60000

function formatTime(iso: string): string {
  return new Date(iso).toLocaleTimeString(undefined, {
    hour: '2-digit',
    minute: '2-digit',
  })
}

function formatStatusLabel(status: Conversation['status']): string {
  switch (status) {
    case 'AWAITING_CLARIFICATION':
      return 'Needs clarification'
    case 'ESCALATED_TO_TICKET':
      return 'Escalated'
    case 'ARCHIVED':
      return 'Archived'
    default:
      return 'Active'
  }
}

export function AssistantPage() {
  const [searchParams, setSearchParams] = useSearchParams()
  const activeIdFromUrl = searchParams.get('c')

  const [conversations, setConversations] = useState<Conversation[]>([])
  const [activeConversationId, setActiveConversationId] = useState<string | null>(activeIdFromUrl)
  const [messages, setMessages] = useState<ChatMessage[]>([])
  const [drafts, setDrafts] = useState<TicketDraft[]>([])
  const [departments, setDepartments] = useState<DepartmentSummary[]>([])
  const [categories, setCategories] = useState<CategorySummary[]>([])

  const [loadingConversations, setLoadingConversations] = useState(true)
  const [loadingMessages, setLoadingMessages] = useState(false)
  const [creatingConversation, setCreatingConversation] = useState(false)
  const [sending, setSending] = useState(false)
  const [input, setInput] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [lastFailedMessage, setLastFailedMessage] = useState<string | null>(null)
  const [pollTimedOut, setPollTimedOut] = useState(false)

  const messagesEndRef = useRef<HTMLDivElement | null>(null)
  const pollStartedAtRef = useRef<number | null>(null)
  const isSubmittingRef = useRef(false)

  const activeConversation = useMemo(
    () => conversations.find((c) => c.id === activeConversationId) ?? null,
    [conversations, activeConversationId],
  )

  const hasProcessingMessage = useMemo(
    () =>
      messages.some(
        (m) =>
          m.sender_type === 'USER' &&
          (m.processing_status === 'PENDING' || m.processing_status === 'PROCESSING'),
      ),
    [messages],
  )

  const selectConversation = useCallback(
    (id: string | null) => {
      setActiveConversationId(id)
      setError(null)
      setLastFailedMessage(null)
      setPollTimedOut(false)
      pollStartedAtRef.current = null
      if (id) {
        setSearchParams({ c: id }, { replace: true })
      } else {
        setSearchParams({}, { replace: true })
      }
    },
    [setSearchParams],
  )

  const loadConversations = useCallback(async () => {
    try {
      const list = await chatService.listConversations()
      setConversations(list)
      return list
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Unable to load conversations.')
      return []
    }
  }, [])

  const loadConversationDetails = useCallback(async (conversationId: string, silent = false) => {
    if (!silent) setLoadingMessages(true)
    try {
      const [msgs, convDrafts] = await Promise.all([
        chatService.listMessages(conversationId),
        chatService.listDrafts(conversationId),
      ])
      setMessages(msgs)
      setDrafts(convDrafts)
      return msgs
    } catch (err) {
      if (!silent) {
        setError(err instanceof ApiError ? err.message : 'Unable to load conversation messages.')
      }
      return null
    } finally {
      if (!silent) setLoadingMessages(false)
    }
  }, [])

  // Initial load: conversations + optional department/category lookup for ticket draft labels
  useEffect(() => {
    let mounted = true
    void (async () => {
      setLoadingConversations(true)
      const [list] = await Promise.all([
        loadConversations(),
        chatService
          .listDepartments()
          .then((d) => mounted && setDepartments(d))
          .catch(() => undefined),
        chatService
          .listCategories()
          .then((c) => mounted && setCategories(c))
          .catch(() => undefined),
      ])
      if (!mounted) return
      setLoadingConversations(false)
      if (activeIdFromUrl && list.some((c) => c.id === activeIdFromUrl)) {
        setActiveConversationId(activeIdFromUrl)
      } else if (!activeIdFromUrl && list.length > 0) {
        selectConversation(list[0].id)
      }
    })()
    return () => {
      mounted = false
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // Load messages whenever active conversation changes
  useEffect(() => {
    if (!activeConversationId) {
      setMessages([])
      setDrafts([])
      return
    }
    void loadConversationDetails(activeConversationId)
  }, [activeConversationId, loadConversationDetails])

  // Auto-scroll on new messages or processing state changes
  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages.length, drafts.length, hasProcessingMessage])

  // Poll while any user message is PENDING or PROCESSING (202 Accepted async workflow)
  useEffect(() => {
    if (!activeConversationId || !hasProcessingMessage || pollTimedOut) {
      if (!hasProcessingMessage) {
        pollStartedAtRef.current = null
      }
      return
    }

    if (pollStartedAtRef.current === null) {
      pollStartedAtRef.current = Date.now()
    }

    const timer = window.setInterval(() => {
      const started = pollStartedAtRef.current ?? Date.now()
      if (Date.now() - started >= POLL_TIMEOUT_MS) {
        setPollTimedOut(true)
        window.clearInterval(timer)
        return
      }
      void (async () => {
        const latest = await loadConversationDetails(activeConversationId, true)
        if (latest) {
          const stillProcessing = latest.some(
            (m) =>
              m.sender_type === 'USER' &&
              (m.processing_status === 'PENDING' || m.processing_status === 'PROCESSING'),
          )
          if (!stillProcessing) {
            pollStartedAtRef.current = null
            void loadConversations()
          }
        }
      })()
    }, POLL_INTERVAL_MS)

    return () => window.clearInterval(timer)
  }, [activeConversationId, hasProcessingMessage, pollTimedOut, loadConversationDetails, loadConversations])

  const handleNewConversation = async () => {
    if (creatingConversation) return
    setCreatingConversation(true)
    setError(null)
    try {
      const conv = await chatService.createConversation('New Helpdesk Chat')
      setConversations((prev) => [conv, ...prev])
      selectConversation(conv.id)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Unable to start a new conversation.')
    } finally {
      setCreatingConversation(false)
    }
  }

  const submitMessage = async (rawText: string) => {
    const content = rawText.trim()
    if (!content || isSubmittingRef.current || hasProcessingMessage) return

    isSubmittingRef.current = true
    setSending(true)
    setError(null)
    setLastFailedMessage(null)
    setPollTimedOut(false)
    pollStartedAtRef.current = null

    try {
      let convId = activeConversationId
      if (!convId) {
        const title = content.slice(0, 60)
        const conv = await chatService.createConversation(title)
        setConversations((prev) => [conv, ...prev])
        selectConversation(conv.id)
        convId = conv.id
      }

      // Backend returns 202 Accepted (message queued asynchronously — not the final AI reply)
      await chatService.sendMessage(convId, content)
      setInput('')
      await loadConversationDetails(convId, true)
      void loadConversations()
    } catch (err) {
      setLastFailedMessage(content)
      setError(err instanceof ApiError ? err.message : 'Failed to send your message. Please retry.')
    } finally {
      setSending(false)
      isSubmittingRef.current = false
    }
  }

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault()
    void submitMessage(input)
  }

  const handleKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault()
      void submitMessage(input)
    }
  }

  const handleManualRefresh = async () => {
    if (!activeConversationId) return
    setPollTimedOut(false)
    pollStartedAtRef.current = Date.now()
    await Promise.all([loadConversationDetails(activeConversationId), loadConversations()])
  }

  const handleConfirmDraft = async (draftId: string) => {
    if (!activeConversationId) return
    const updated = await chatService.confirmDraft(activeConversationId, draftId, {})
    setDrafts((prev) => prev.map((d) => (d.id === updated.id ? updated : d)))
    void loadConversations()
  }

  const handleDismissDraft = async (draftId: string) => {
    if (!activeConversationId) return
    const updated = await chatService.dismissDraft(activeConversationId, draftId)
    setDrafts((prev) => prev.map((d) => (d.id === updated.id ? updated : d)))
    void loadConversations()
  }

  const isClosed =
    activeConversation?.status === 'ARCHIVED' ||
    activeConversation?.status === 'ESCALATED_TO_TICKET'

  return (
    <DashboardLayout>
      <div className="flex h-[calc(100vh-8rem)] min-h-[520px] overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm">
        {/* Conversation list sidebar */}
        <aside className="hidden w-64 shrink-0 flex-col border-r border-slate-200 bg-slate-50/70 md:flex">
          <div className="border-b border-slate-200 p-3">
            <button
              type="button"
              onClick={handleNewConversation}
              disabled={creatingConversation}
              className="flex w-full items-center justify-center gap-2 rounded-lg bg-indigo-600 px-3 py-2 text-sm font-medium text-white transition-colors hover:bg-indigo-700 disabled:opacity-60"
            >
              {creatingConversation ? (
                <Loader2 className="h-4 w-4 animate-spin" />
              ) : (
                <MessageSquarePlus className="h-4 w-4" />
              )}
              New Chat
            </button>
          </div>

          <div className="flex-1 overflow-y-auto p-2">
            {loadingConversations ? (
              <div className="flex items-center justify-center py-8 text-slate-400">
                <Loader2 className="h-5 w-5 animate-spin" />
              </div>
            ) : conversations.length === 0 ? (
              <p className="px-3 py-6 text-center text-xs text-slate-500">
                No conversations yet. Start a chat to ask a campus question.
              </p>
            ) : (
              <ul className="space-y-1">
                {conversations.map((conv) => {
                  const isActive = conv.id === activeConversationId
                  return (
                    <li key={conv.id}>
                      <button
                        type="button"
                        onClick={() => selectConversation(conv.id)}
                        className={`w-full rounded-lg px-3 py-2.5 text-left transition-colors ${
                          isActive
                            ? 'bg-indigo-50 text-indigo-900 ring-1 ring-inset ring-indigo-200'
                            : 'text-slate-700 hover:bg-slate-100'
                        }`}
                      >
                        <p className="truncate text-sm font-medium">
                          {conv.title || 'Helpdesk Chat'}
                        </p>
                        <p className="mt-0.5 text-[11px] text-slate-500">
                          {formatStatusLabel(conv.status)}
                        </p>
                      </button>
                    </li>
                  )
                })}
              </ul>
            )}
          </div>
        </aside>

        {/* Main chat panel */}
        <section className="flex min-w-0 flex-1 flex-col">
          {/* Header */}
          <div className="flex items-center justify-between gap-2 border-b border-slate-200 px-4 py-3">
            <div className="min-w-0">
              <h2 className="truncate text-sm font-semibold text-slate-900">
                {activeConversation?.title || 'AI Helpdesk Assistant'}
              </h2>
              <p className="text-xs text-slate-500">
                {activeConversation
                  ? formatStatusLabel(activeConversation.status)
                  : 'Ask campus policy, library, hostel, or service questions'}
              </p>
            </div>
            <div className="flex items-center gap-1.5">
              <button
                type="button"
                onClick={handleNewConversation}
                disabled={creatingConversation}
                aria-label="New conversation"
                className="rounded-lg border border-slate-200 p-2 text-slate-600 hover:bg-slate-50 md:hidden"
              >
                <MessageSquarePlus className="h-4 w-4" />
              </button>
              {activeConversationId && (
                <button
                  type="button"
                  onClick={handleManualRefresh}
                  aria-label="Refresh conversation"
                  className="rounded-lg border border-slate-200 p-2 text-slate-600 hover:bg-slate-50"
                  title="Refresh messages"
                >
                  <RefreshCw className="h-4 w-4" />
                </button>
              )}
            </div>
          </div>

          {/* Mobile conversation switcher */}
          {conversations.length > 0 && (
            <div className="border-b border-slate-200 bg-slate-50 px-4 py-2 md:hidden">
              <label htmlFor="mobile-conv-select" className="sr-only">
                Select conversation
              </label>
              <select
                id="mobile-conv-select"
                value={activeConversationId ?? ''}
                onChange={(e) => selectConversation(e.target.value || null)}
                className="w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm text-slate-800"
              >
                {conversations.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.title || 'Helpdesk Chat'} ({formatStatusLabel(c.status)})
                  </option>
                ))}
              </select>
            </div>
          )}

          {/* Messages area */}
          <div className="flex-1 overflow-y-auto px-4 py-5 sm:px-6">
            {loadingMessages ? (
              <div className="flex h-full items-center justify-center text-slate-400">
                <Loader2 className="h-6 w-6 animate-spin" />
              </div>
            ) : messages.length === 0 ? (
              <div className="mx-auto flex h-full max-w-lg flex-col items-center justify-center text-center">
                <div className="mb-4 flex h-12 w-12 items-center justify-center rounded-xl bg-indigo-50 text-indigo-600">
                  <Bot className="h-6 w-6" />
                </div>
                <h3 className="text-base font-semibold text-slate-900">
                  How can CampusDesk help you today?
                </h3>
                <p className="mt-1.5 text-sm text-slate-600">
                  Ask about approved campus policies, schedules, or services. Complex requests can be
                  turned into a support ticket with your confirmation.
                </p>
                <div className="mt-5 flex w-full flex-col gap-2">
                  {SUGGESTED_QUESTIONS.map((q) => (
                    <button
                      key={q}
                      type="button"
                      onClick={() => void submitMessage(q)}
                      disabled={sending || isClosed}
                      className="rounded-lg border border-slate-200 bg-slate-50 px-3.5 py-2.5 text-left text-sm text-slate-700 transition-colors hover:border-indigo-200 hover:bg-indigo-50 hover:text-indigo-900 disabled:opacity-60"
                    >
                      {q}
                    </button>
                  ))}
                </div>
              </div>
            ) : (
              <div className="space-y-4">
                {messages.map((msg) => {
                  const isUser = msg.sender_type === 'USER'
                  const isFailed = msg.processing_status === 'FAILED'
                  return (
                    <div
                      key={msg.id}
                      className={`flex gap-3 ${isUser ? 'justify-end' : 'justify-start'}`}
                    >
                      {!isUser && (
                        <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-indigo-100 text-indigo-700">
                          <Bot className="h-4 w-4" />
                        </div>
                      )}
                      <div className={`max-w-[85%] sm:max-w-[75%] ${isUser ? 'order-1' : ''}`}>
                        <div
                          className={`rounded-2xl px-4 py-2.5 text-sm leading-relaxed ${
                            isUser
                              ? 'bg-indigo-600 text-white'
                              : 'border border-slate-200 bg-slate-50 text-slate-900'
                          }`}
                        >
                          <p className="whitespace-pre-wrap">{msg.content}</p>
                        </div>

                        {/* Citations when present */}
                        {!isUser && msg.source_references && msg.source_references.length > 0 && (
                          <div className="mt-2 flex flex-wrap gap-1.5">
                            {msg.source_references.map((ref, idx) => (
                              <span
                                key={`${ref.chunk_id ?? ref.document_id ?? idx}`}
                                className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-white px-2 py-0.5 text-[11px] text-slate-600"
                              >
                                <BookOpen className="h-3 w-3 text-indigo-500" />
                                {ref.title || 'Approved Document'}
                              </span>
                            ))}
                          </div>
                        )}

                        {isFailed && (
                          <div
                            role="alert"
                            className="mt-1.5 flex items-center gap-1.5 text-xs text-red-700"
                          >
                            <AlertCircle className="h-3.5 w-3.5 shrink-0" />
                            <span>
                              {msg.error_message || 'Message processing failed. Please try again.'}
                            </span>
                          </div>
                        )}

                        <p
                          className={`mt-1 text-[11px] text-slate-400 ${
                            isUser ? 'text-right' : 'text-left'
                          }`}
                        >
                          {formatTime(msg.created_at)}
                        </p>
                      </div>
                      {isUser && (
                        <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-slate-200 text-slate-700">
                          <UserIcon className="h-4 w-4" />
                        </div>
                      )}
                    </div>
                  )
                })}

                {/* Ticket drafts */}
                {drafts.map((draft) => (
                  <TicketDraftCard
                    key={draft.id}
                    draft={draft}
                    departments={departments}
                    categories={categories}
                    onConfirm={handleConfirmDraft}
                    onDismiss={handleDismissDraft}
                  />
                ))}

                {/* Async processing indicator */}
                {hasProcessingMessage && !pollTimedOut && (
                  <div className="flex items-center gap-3">
                    <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-indigo-100 text-indigo-700">
                      <Loader2 className="h-4 w-4 animate-spin" />
                    </div>
                    <div className="rounded-2xl border border-slate-200 bg-slate-50 px-4 py-2.5 text-sm text-slate-600">
                      Processing your request…
                    </div>
                  </div>
                )}

                {pollTimedOut && (
                  <div
                    role="status"
                    className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-200 bg-amber-50 px-3.5 py-2.5 text-xs text-amber-800"
                  >
                    <span>Still waiting for the AI response. It may take a bit longer.</span>
                    <button
                      type="button"
                      onClick={handleManualRefresh}
                      className="font-semibold underline hover:text-amber-900"
                    >
                      Refresh now
                    </button>
                  </div>
                )}

                <div ref={messagesEndRef} />
              </div>
            )}
          </div>

          {/* Error banner with retry */}
          {error && (
            <div
              role="alert"
              className="mx-4 mb-2 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-red-200 bg-red-50 px-3.5 py-2 text-xs text-red-700 sm:mx-6"
            >
              <span className="flex items-center gap-1.5">
                <AlertCircle className="h-3.5 w-3.5 shrink-0" />
                {error}
              </span>
              {lastFailedMessage && (
                <button
                  type="button"
                  onClick={() => void submitMessage(lastFailedMessage)}
                  className="font-semibold underline hover:text-red-900"
                >
                  Retry
                </button>
              )}
            </div>
          )}

          {/* Clarification banner */}
          {activeConversation?.status === 'AWAITING_CLARIFICATION' && !hasProcessingMessage && (
            <div className="mx-4 mb-2 rounded-lg border border-indigo-200 bg-indigo-50 px-3.5 py-2 text-xs text-indigo-800 sm:mx-6">
              The assistant needs a bit more detail to continue. Reply below to clarify your
              request.
            </div>
          )}

          {/* Composer */}
          <form onSubmit={handleSubmit} className="border-t border-slate-200 p-3 sm:px-6 sm:py-4">
            <div className="flex items-end gap-2">
              <label htmlFor="chat-input" className="sr-only">
                Message CampusDesk AI Assistant
              </label>
              <textarea
                id="chat-input"
                rows={1}
                value={input}
                disabled={sending || isClosed}
                onChange={(e) => setInput(e.target.value)}
                onKeyDown={handleKeyDown}
                placeholder={
                  isClosed
                    ? 'This conversation is closed.'
                    : hasProcessingMessage
                      ? 'Waiting for the assistant response…'
                      : 'Ask a campus question… (Enter to send, Shift+Enter for new line)'
                }
                className="max-h-32 min-h-[42px] flex-1 resize-none rounded-lg border border-slate-300 bg-white px-3.5 py-2.5 text-sm text-slate-900 placeholder:text-slate-400 focus:border-indigo-600 focus:outline-none focus:ring-2 focus:ring-indigo-600/20 disabled:bg-slate-100"
              />
              <button
                type="submit"
                disabled={sending || hasProcessingMessage || isClosed || !input.trim()}
                aria-label="Send message"
                className="flex h-[42px] items-center justify-center gap-1.5 rounded-lg bg-indigo-600 px-4 text-sm font-semibold text-white transition-colors hover:bg-indigo-700 disabled:cursor-not-allowed disabled:opacity-50"
              >
                {sending ? (
                  <Loader2 className="h-4 w-4 animate-spin" />
                ) : (
                  <Send className="h-4 w-4" />
                )}
                <span className="hidden sm:inline">Send</span>
              </button>
            </div>
          </form>
        </section>
      </div>
    </DashboardLayout>
  )
}
