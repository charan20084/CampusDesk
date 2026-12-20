import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent, type KeyboardEvent } from 'react'
import { useSearchParams } from 'react-router-dom'
import {
  AlertCircle,
  ArrowRight,
  BookOpen,
  GraduationCap,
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

  useEffect(() => {
    if (!activeConversationId) {
      setMessages([])
      setDrafts([])
      return
    }
    void loadConversationDetails(activeConversationId)
  }, [activeConversationId, loadConversationDetails])

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages.length, drafts.length, hasProcessingMessage])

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
      <div className="cd-card flex h-[calc(100vh-8rem)] min-h-[540px] overflow-hidden rounded-xl">
        {/* Conversation list sidebar */}
        <aside className="hidden w-72 shrink-0 flex-col border-r border-cd-border bg-cd-surface-muted/45 md:flex">
          <div className="border-b border-cd-border p-3.5">
            <button
              type="button"
              onClick={handleNewConversation}
              disabled={creatingConversation}
              className="flex h-9 w-full items-center justify-center gap-2 rounded-lg bg-cd-accent px-3 text-sm font-medium text-white transition-colors hover:bg-cd-accent-hover disabled:opacity-60"
            >
              {creatingConversation ? (
                <Loader2 className="h-4 w-4 animate-spin" />
              ) : (
                <MessageSquarePlus className="h-4 w-4" />
              )}
              New Chat
            </button>
          </div>

          <div className="flex-1 overflow-y-auto p-2.5">
            {loadingConversations ? (
              <div className="flex items-center justify-center py-8 text-cd-text-muted">
                <Loader2 className="h-5 w-5 animate-spin" />
              </div>
            ) : conversations.length === 0 ? (
              <p className="px-3 py-6 text-center text-xs text-cd-text-muted">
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
                        className={`w-full rounded-lg border px-3 py-2.5 text-left transition-colors ${
                          isActive
                            ? 'border-cd-interactive/40 border-l-2 border-l-cd-accent bg-cd-surface-elevated text-cd-text'
                            : 'border-transparent text-cd-text-secondary hover:bg-cd-surface-muted'
                        }`}
                      >
                        <p className="truncate text-sm font-medium">
                          {conv.title || 'Helpdesk Chat'}
                        </p>
                        <p className="mt-0.5 text-[11px] text-cd-text-muted">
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
        <section className="flex min-w-0 flex-1 flex-col bg-cd-surface">
          {/* Header */}
          <div className="flex items-center justify-between gap-3 border-b border-cd-border bg-cd-surface-elevated/60 px-4 py-3.5 sm:px-6">
            <div className="min-w-0">
              <h2 className="truncate text-sm font-semibold tracking-tight text-cd-text">
                {activeConversation?.title || 'AI Helpdesk Assistant'}
              </h2>
              <p className="mt-0.5 text-xs text-cd-text-muted">
                {activeConversation
                  ? formatStatusLabel(activeConversation.status)
                  : 'Ask campus policy, library, hostel, or service questions'}
              </p>
            </div>
            <div className="flex shrink-0 items-center gap-1.5">
              <button
                type="button"
                onClick={handleNewConversation}
                disabled={creatingConversation}
                aria-label="New conversation"
                className="flex h-9 w-9 items-center justify-center rounded-lg border border-cd-border bg-cd-surface-elevated text-cd-text-secondary hover:bg-cd-surface-muted md:hidden"
              >
                <MessageSquarePlus className="h-4 w-4" />
              </button>
              {activeConversationId && (
                <button
                  type="button"
                  onClick={handleManualRefresh}
                  aria-label="Refresh conversation"
                  className="flex h-9 w-9 items-center justify-center rounded-lg border border-cd-border bg-cd-surface-elevated text-cd-text-secondary hover:bg-cd-surface-muted"
                  title="Refresh messages"
                >
                  <RefreshCw className="h-4 w-4" />
                </button>
              )}
            </div>
          </div>

          {/* Mobile conversation switcher */}
          {conversations.length > 0 && (
            <div className="border-b border-cd-border bg-cd-surface-elevated px-4 py-2 md:hidden">
              <label htmlFor="mobile-conv-select" className="sr-only">
                Select conversation
              </label>
              <select
                id="mobile-conv-select"
                value={activeConversationId ?? ''}
                onChange={(e) => selectConversation(e.target.value || null)}
                className="h-9 w-full rounded-lg border border-cd-border bg-cd-surface px-2.5 text-sm text-cd-text"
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
          <div className="flex-1 overflow-y-auto px-4 py-6 sm:px-6">
            {loadingMessages ? (
              <div className="flex h-full items-center justify-center text-cd-text-muted">
                <Loader2 className="h-6 w-6 animate-spin" />
              </div>
            ) : messages.length === 0 ? (
              <div className="mx-auto flex h-full max-w-lg flex-col justify-center">
                <div className="mb-3 flex items-center gap-2.5">
                  <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-[#0F3D3E] text-[#EADCC8] ring-1 ring-cd-border">
                    <GraduationCap className="h-4 w-4" />
                  </div>
                  <h3 className="text-base font-semibold tracking-tight text-cd-text">
                    How can CampusDesk help you today?
                  </h3>
                </div>
                <p className="text-sm leading-relaxed text-cd-text-secondary">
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
                      className="group flex items-center justify-between gap-3 rounded-lg border border-cd-border bg-cd-surface-elevated px-4 py-2.5 text-left text-sm text-cd-text-secondary transition-colors hover:border-cd-interactive hover:bg-cd-interactive-soft hover:text-cd-text disabled:opacity-60"
                    >
                      <span>{q}</span>
                      <ArrowRight className="h-3.5 w-3.5 shrink-0 text-cd-text-muted transition-transform group-hover:translate-x-0.5 group-hover:text-cd-interactive" />
                    </button>
                  ))}
                </div>
              </div>
            ) : (
              <div className="mx-auto max-w-3xl space-y-5">
                {messages.map((msg) => {
                  const isUser = msg.sender_type === 'USER'
                  const isFailed = msg.processing_status === 'FAILED'
                  return (
                    <div
                      key={msg.id}
                      className={`flex gap-3 ${isUser ? 'justify-end' : 'justify-start'}`}
                    >
                      {!isUser && (
                        <div className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-cd-border bg-cd-brand-soft text-cd-interactive">
                          <GraduationCap className="h-4 w-4" />
                        </div>
                      )}
                      <div className="max-w-[88%] sm:max-w-[78%]">
                        <div
                          className={`mb-1 flex items-center gap-2 text-[11px] text-cd-text-muted ${
                            isUser ? 'justify-end' : 'justify-start'
                          }`}
                        >
                          <span className="font-medium text-cd-text-secondary">
                            {isUser ? 'You' : 'CampusDesk Assistant'}
                          </span>
                          <span className="cd-tabular">{formatTime(msg.created_at)}</span>
                        </div>

                        <div
                          className={`rounded-xl px-4 py-3 text-sm leading-relaxed ${
                            isUser
                              ? 'bg-cd-accent text-white'
                              : 'border border-cd-border bg-cd-surface-elevated text-cd-text'
                          }`}
                        >
                          <p className="whitespace-pre-wrap">{msg.content}</p>
                        </div>

                        {!isUser && msg.source_references && msg.source_references.length > 0 && (
                          <div className="mt-2 flex flex-wrap gap-1.5">
                            {msg.source_references.map((ref, idx) => (
                              <span
                                key={`${ref.chunk_id ?? ref.document_id ?? idx}`}
                                className="inline-flex items-center gap-1.5 rounded-md border border-cd-border bg-cd-surface-elevated px-2.5 py-1 text-[11px] font-medium text-cd-text-secondary"
                              >
                                <BookOpen className="h-3 w-3 text-cd-interactive" />
                                {ref.title || 'Approved Document'}
                              </span>
                            ))}
                          </div>
                        )}

                        {isFailed && (
                          <div
                            role="alert"
                            className="mt-1.5 flex items-center gap-1.5 text-xs text-cd-danger-text"
                          >
                            <AlertCircle className="h-3.5 w-3.5 shrink-0" />
                            <span>
                              {msg.error_message || 'Message processing failed. Please try again.'}
                            </span>
                          </div>
                        )}
                      </div>
                      {isUser && (
                        <div className="mt-5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-cd-border bg-cd-surface-muted text-cd-text-secondary">
                          <UserIcon className="h-4 w-4" />
                        </div>
                      )}
                    </div>
                  )
                })}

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

                {hasProcessingMessage && !pollTimedOut && (
                  <div className="flex items-center gap-3">
                    <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-cd-border bg-cd-brand-soft text-cd-interactive">
                      <Loader2 className="h-4 w-4 animate-spin" />
                    </div>
                    <div className="rounded-xl border border-cd-border bg-cd-surface-elevated px-4 py-2.5 text-sm text-cd-text-secondary">
                      Processing your request…
                    </div>
                  </div>
                )}

                {pollTimedOut && (
                  <div
                    role="status"
                    className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-cd-warning-border bg-cd-warning-bg px-3.5 py-2.5 text-xs text-cd-warning-text"
                  >
                    <span>Still waiting for the AI response. It may take a bit longer.</span>
                    <button
                      type="button"
                      onClick={handleManualRefresh}
                      className="font-semibold underline hover:text-cd-warning-text"
                    >
                      Refresh now
                    </button>
                  </div>
                )}

                <div ref={messagesEndRef} />
              </div>
            )}
          </div>

          {error && (
            <div
              role="alert"
              className="mx-4 mb-2 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-cd-danger-border bg-cd-danger-bg px-3.5 py-2 text-xs text-cd-danger-text sm:mx-6"
            >
              <span className="flex items-center gap-1.5">
                <AlertCircle className="h-3.5 w-3.5 shrink-0" />
                {error}
              </span>
              {lastFailedMessage && (
                <button
                  type="button"
                  onClick={() => void submitMessage(lastFailedMessage)}
                  className="font-semibold underline hover:text-cd-danger-text"
                >
                  Retry
                </button>
              )}
            </div>
          )}

          {activeConversation?.status === 'AWAITING_CLARIFICATION' && !hasProcessingMessage && (
            <div className="mx-4 mb-2 rounded-lg border border-cd-interactive/40 bg-cd-interactive-soft px-3.5 py-2 text-xs text-cd-text sm:mx-6">
              The assistant needs a bit more detail to continue. Reply below to clarify your
              request.
            </div>
          )}

          <form
            onSubmit={handleSubmit}
            className="border-t border-cd-border bg-cd-surface-elevated/50 p-3 sm:px-6 sm:py-4"
          >
            <div className="mx-auto flex max-w-3xl items-end gap-2">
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
                className="max-h-32 min-h-[42px] flex-1 resize-none rounded-lg border border-cd-border bg-cd-surface-elevated px-3.5 py-2.5 text-sm text-cd-text placeholder:text-cd-text-muted/75 focus:border-cd-focus focus:outline-none focus:ring-2 focus:ring-cd-focus/25 disabled:bg-cd-surface-muted"
              />
              <button
                type="submit"
                disabled={sending || hasProcessingMessage || isClosed || !input.trim()}
                aria-label="Send message"
                className="flex h-[42px] items-center justify-center gap-1.5 rounded-lg bg-cd-accent px-4 text-sm font-semibold text-white transition-colors hover:bg-cd-accent-hover disabled:cursor-not-allowed disabled:opacity-50"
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
