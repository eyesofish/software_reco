import { authenticatedFetch } from '~/services/auth'
import {
  ChatStreamEvent,
  Clarification,
  ConversationCreateRequest,
  ConversationCreateResponse,
  ImageAttachment,
  Message,
  RecommendTaskConfirmRequest,
  RecommendTaskCreateRequest,
  RecommendTaskStateResponse,
  RetrievedImage,
  RoutingMode
} from '~/entities/messages'

function trimUrl (value : string) {
  return value.trim().replace(/\/+$/, '')
}

export function resolveApiBase (modelUrl : string) : string {
  const trimmed = trimUrl(modelUrl)

  if (/\/api\/chat(?:\/(?:confirm(?:\/stream)?|stream))?$/i.test(trimmed)) {
    return trimmed.replace(/\/api\/chat(?:\/(?:confirm(?:\/stream)?|stream))?$/i, '')
  }

  if (/\/api\/v1\/recommend(?:\/(?:confirm(?:\/stream)?|stream))?$/i.test(trimmed)) {
    return trimmed.replace(/\/api\/v1\/recommend(?:\/(?:confirm(?:\/stream)?|stream))?$/i, '')
  }

  return trimmed
}

function resolveConversationsUrl (modelUrl : string) {
  return `${resolveApiBase(modelUrl)}/api/v1/conversations`
}

function resolveRecommendUrl (modelUrl : string) {
  return `${resolveApiBase(modelUrl)}/api/v1/recommend`
}

function resolveChatStreamUrl (modelUrl : string) {
  return `${resolveApiBase(modelUrl)}/api/chat/stream`
}

function resolveChatConfirmStreamUrl (modelUrl : string) {
  return `${resolveApiBase(modelUrl)}/api/chat/confirm/stream`
}

function resolveRecommendStreamUrl (modelUrl : string) {
  return `${resolveApiBase(modelUrl)}/api/v1/recommend/stream`
}

function resolveConfirmUrlByTask (
  modelUrl : string,
  taskId : string,
  action : 'confirm' | 'edit'
) {
  const encodedTaskId = encodeURIComponent(taskId)
  const encodedAction = encodeURIComponent(action)
  return `${resolveApiBase(modelUrl)}/api/v1/recommend/confirm?taskId=${encodedTaskId}&action=${encodedAction}`
}

function resolveConfirmStreamUrlByTask (
  modelUrl : string,
  taskId : string,
  action : 'confirm' | 'edit'
) {
  const encodedTaskId = encodeURIComponent(taskId)
  const encodedAction = encodeURIComponent(action)
  return `${resolveApiBase(modelUrl)}/api/v1/recommend/confirm/stream?taskId=${encodedTaskId}&action=${encodedAction}`
}

export class HttpRequestError extends Error {
  constructor (readonly status : number, body : string, readonly code ?: string) {
    super(`HTTP ${status}: ${body}`)
  }
}

async function requestJson<T> (
  url : string,
  init : RequestInit = {}
) : Promise<T> {
  const response = await authenticatedFetch(url, {
    ...init,
    headers: {
      'Content-Type': 'application/json',
      ...(init.headers || {})
    }
  })

  if (!response.ok) {
    const rawBody = await response.text()
    const bodyPreview = rawBody.slice(0, 300)
    let code : string|undefined
    try { code = JSON.parse(rawBody)?.code } catch { /* Gateways may send plain text. */ }
    throw new HttpRequestError(response.status, bodyPreview, code)
  }

  return await response.json() as T
}

export async function createConversationRequester (
  modelUrl : string,
  payload : ConversationCreateRequest = {},
  signal ?: AbortSignal
) : Promise<ConversationCreateResponse> {
  return await requestJson<ConversationCreateResponse>(resolveConversationsUrl(modelUrl), {
    method: 'POST',
    body: JSON.stringify(payload),
    signal
  })
}

export async function createRecommendTaskRequester (
  modelUrl : string,
  payload : RecommendTaskCreateRequest,
  signal ?: AbortSignal
) : Promise<RecommendTaskStateResponse> {
  return await requestJson<RecommendTaskStateResponse>(resolveRecommendUrl(modelUrl), {
    method: 'POST',
    body: JSON.stringify(payload),
    signal
  })
}

interface ChatStreamRequestMessage {
  role : Message['role'],
  content : string
}

export interface ChatStreamRequest {
  model ?: string,
  messages : ChatStreamRequestMessage[],
  stream ?: boolean,
  conversation_id ?: string,
  session_id ?: string,
  images ?: ImageAttachment[],
  routing_mode ?: RoutingMode,
  current_conversation_id ?: string,
  thread_id ?: string
}

export interface ChatConfirmStreamRequest {
  model ?: string,
  task_id ?: string,
  conversation_id ?: string,
  session_id ?: string,
  action ?: 'confirm' | 'edit',
  sub_questions ?: string[],
  comment ?: string
}

function isRecord (value : unknown) : value is Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
}

function asTrimmedText (value : unknown) : string|undefined {
  if (value == null) return undefined
  const normalized = String(value).trim()
  return normalized ? normalized : undefined
}

function asRawText (value : unknown, fallback = '') : string {
  if (value == null) return fallback
  return typeof value === 'string' ? value : String(value)
}

function normalizeStringArray (raw : unknown) : string[] {
  if (raw == null) return []
  if (Array.isArray(raw)) {
    return raw
      .map((item) => asTrimmedText(item))
      .filter((item): item is string => Boolean(item))
  }
  const text = asTrimmedText(raw)
  return text ? [text] : []
}

function normalizeRetrievedImages (raw : unknown) : RetrievedImage[] {
  if (!Array.isArray(raw)) return []

  const normalized : RetrievedImage[] = []
  for (const item of raw) {
    if (!isRecord(item)) continue
    const docId = asTrimmedText(item.doc_id ?? item.docId)
    const url = asTrimmedText(item.url)
    if (!docId || !url || (!url.startsWith('/') && !/^https?:\/\//i.test(url))) {
      continue
    }
    const rawScore = Number(item.score)
    normalized.push({
      doc_id: docId,
      filename: asTrimmedText(item.filename) || docId,
      media_type: asTrimmedText(item.media_type ?? item.mediaType) || '',
      url,
      caption: asRawText(item.caption, ''),
      score: Number.isFinite(rawScore) ? rawScore : 0
    })
  }
  return normalized
}

const STREAM_EVENT_TYPES = [
  'meta',
  'node',
  'token',
  'state',
  'awaiting_confirmation',
  'routing_clarification',
  'awaiting_input',
  'route_decision',
  'final',
  'error'
] as const

export function normalizeClarification (raw : unknown, kind : Clarification['kind']) : Clarification {
  const value = isRecord(raw) ? raw : {}
  const options = Array.isArray(value.options) ? value.options : []
  return {
    clarification_id: asTrimmedText(value.clarification_id) || '',
    kind,
    prompt: asTrimmedText(value.prompt) || 'Please provide more information to continue.',
    options: options.filter(isRecord).flatMap((option) => {
      if (option.kind !== 'existing' && option.kind !== 'new') return []
      const conversationId = asTrimmedText(option.conversation_id)
      if (option.kind === 'existing' && !conversationId) return []
      return [{
        kind: option.kind as 'existing' | 'new',
        conversation_id: conversationId,
        title: asTrimmedText(option.title) || (option.kind === 'new' ? 'New conversation' : 'Current conversation')
      }]
    })
  }
}

function isStreamEventType (value : string) : value is ChatStreamEvent['type'] {
  return (STREAM_EVENT_TYPES as readonly string[]).includes(value)
}

function normalizeEventType (
  payload : Record<string, unknown>,
  eventName : string
) : ChatStreamEvent['type'] {
  const rawType = (asTrimmedText(payload.type) || asTrimmedText(eventName) || 'state').toLowerCase()
  return isStreamEventType(rawType) ? rawType : 'state'
}

function normalizeStreamEvent (
  payload : Record<string, unknown>,
  eventName : string
) : ChatStreamEvent {
  const type = normalizeEventType(payload, eventName)

  const taskId = asTrimmedText(payload.task_id ?? payload.taskId)
  const conversationId = asTrimmedText(payload.conversation_id ?? payload.conversationId)
  const sessionId = asTrimmedText(payload.session_id ?? payload.sessionId)

  if (type === 'routing_clarification') {
    return { type, clarification: normalizeClarification(payload.clarification ?? payload, 'routing') }
  }

  if (type === 'awaiting_input') {
    return {
      type, task_id: taskId, conversation_id: conversationId, session_id: sessionId,
      wait_id: asTrimmedText(payload.wait_id), cancel_pending: payload.cancel_pending === true,
      pending_input: normalizeClarification(payload.pending_input ?? payload.clarification ?? payload, 'execution')
    }
  }

  if (type === 'route_decision') {
    return {
      type, task_id: taskId, conversation_id: conversationId, session_id: sessionId,
      next_step: asTrimmedText(payload.next_step ?? payload.step) || '',
      stage: asTrimmedText(payload.stage) || ''
    }
  }

  if (type === 'meta') {
    return {
      type,
      task_id: taskId,
      conversation_id: conversationId,
      session_id: sessionId,
      replayed: payload.replayed === true,
      status: asTrimmedText(payload.status) || 'GENERATING'
    }
  }

  if (type === 'node') {
    return {
      type,
      task_id: taskId,
      conversation_id: conversationId,
      session_id: sessionId,
      node: asTrimmedText(payload.node) || 'unknown',
      status: asTrimmedText(payload.status) || 'end',
      payload_keys: normalizeStringArray(payload.payload_keys ?? payload.payloadKeys)
    }
  }

  if (type === 'token') {
    return {
      type,
      task_id: taskId,
      conversation_id: conversationId,
      session_id: sessionId,
      delta: asRawText(payload.delta ?? payload.message, ''),
      node: asTrimmedText(payload.node) || ''
    }
  }

  if (type === 'awaiting_confirmation') {
    return {
      type,
      wait_id: asTrimmedText(payload.wait_id), cancel_pending: payload.cancel_pending === true,
      task_id: taskId,
      conversation_id: conversationId,
      session_id: sessionId,
      sub_questions: normalizeStringArray(
        payload.sub_questions
        ?? payload.pending_sub_questions
        ?? payload.subQuestions
        ?? payload.pendingSubQuestions
      )
    }
  }

  if (type === 'final') {
    return {
      type,
      task_id: taskId,
      conversation_id: conversationId,
      session_id: sessionId,
      status: asTrimmedText(payload.status) || 'success',
      final_answer: asRawText(payload.final_answer ?? payload.finalResult ?? payload.message, ''),
      retrieved_doc_ids: normalizeStringArray(payload.retrieved_doc_ids ?? payload.retrievedDocIds),
      retrieved_images: normalizeRetrievedImages(payload.retrieved_images ?? payload.retrievedImages)
    }
  }

  if (type === 'error') {
    return {
      type,
      task_id: taskId,
      conversation_id: conversationId,
      session_id: sessionId,
      message: asRawText(payload.message, 'stream failed'),
      stop_reason: asTrimmedText(payload.stop_reason) || undefined,
      run_id: asTrimmedText(payload.run_id) || undefined,
      elapsed_ms: typeof payload.elapsed_ms === 'number' ? payload.elapsed_ms : undefined
    }
  }

  return {
    type: 'state',
    task_id: taskId,
    conversation_id: conversationId,
    session_id: sessionId,
    payload: isRecord(payload.payload) ? payload.payload : payload
  }
}

function parseSseFrame (frame : string) : ChatStreamEvent|undefined {
  const trimmed = frame.trim()
  if (!trimmed) return undefined

  let eventName = 'message'
  const dataLines : string[] = []

  for (const line of trimmed.split('\n')) {
    if (line.startsWith(':')) continue
    if (line.startsWith('event:')) {
      eventName = line.slice(6).trim() || eventName
      continue
    }
    if (line.startsWith('data:')) {
      dataLines.push(line.slice(5).trimStart())
    }
  }

  const dataText = dataLines.join('\n').trim()
  if (!dataText) return undefined

  try {
    const parsed = JSON.parse(dataText)
    if (isRecord(parsed)) {
      return normalizeStreamEvent(parsed, eventName)
    }
    return normalizeStreamEvent({ value: parsed }, eventName)
  }
  catch {
    if (eventName.trim().toLowerCase() === 'error') {
      return normalizeStreamEvent(
        {
          type: 'error',
          message: dataText
        },
        eventName
      )
    }
    return undefined
  }
}

async function streamSseRequester (
  url : string,
  payload : unknown,
  onEvent : (event : ChatStreamEvent) => void,
  signal ?: AbortSignal,
  requestId ?: string
) : Promise<void> {
  const response = await authenticatedFetch(url, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      Accept: 'text/event-stream',
      ...(requestId ? { 'X-Request-Id': requestId } : {})
    },
    body: JSON.stringify(payload),
    signal
  })

  if (!response.ok) {
    const rawBody = await response.text()
    const bodyPreview = rawBody.slice(0, 300)
    throw new Error(`HTTP ${response.status}: ${bodyPreview}`)
  }

  if (!response.body) {
    throw new Error('Streaming response body is empty')
  }

  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''

  while (true) {
    const { done, value } = await reader.read()
    if (done) break
    buffer += decoder.decode(value, { stream: true })
    buffer = buffer.replace(/\r/g, '')

    let boundary = buffer.indexOf('\n\n')
    while (boundary >= 0) {
      const frame = buffer.slice(0, boundary)
      buffer = buffer.slice(boundary + 2)
      const parsed = parseSseFrame(frame)
      if (parsed) {
        onEvent(parsed)
      }
      boundary = buffer.indexOf('\n\n')
    }
  }

  const tail = decoder.decode()
  if (tail) {
    buffer += tail
  }
  buffer = buffer.replace(/\r/g, '')
  const parsedTail = parseSseFrame(buffer)
  if (parsedTail) {
    onEvent(parsedTail)
  }
}

export async function streamRecommendRequester (
  modelUrl : string,
  payload : RecommendTaskCreateRequest,
  onEvent : (event : ChatStreamEvent) => void,
  signal ?: AbortSignal
) : Promise<void> {
  return await streamSseRequester(resolveRecommendStreamUrl(modelUrl), payload, onEvent, signal)
}

export async function streamChatRequester (
  modelUrl : string,
  payload : ChatStreamRequest,
  onEvent : (event : ChatStreamEvent) => void,
  signal ?: AbortSignal,
  requestId ?: string
) : Promise<void> {
  let runningReplay : string|undefined
  await streamSseRequester(resolveChatStreamUrl(modelUrl), payload, event => {
    if (event.type === 'meta' && event.replayed) runningReplay = event.task_id
    onEvent(event)
  }, signal, requestId)
  if (!runningReplay) return

  while (true) {
    const task = await getTaskRequester(modelUrl, runningReplay, signal)
    const event = settledTaskEvent(task)
    if (event) {
      onEvent(event)
      return
    }
    await waitForTaskPoll(signal)
  }
}

function settledTaskEvent (task : RecommendTaskStateResponse) : ChatStreamEvent|undefined {
  const ids = { task_id: task.task_id ?? task.taskId, conversation_id: task.conversation_id ?? task.conversationId }
  switch (task.status) {
    case 'GENERATING': case 'CONFIRMED': return undefined
    case 'PENDING_INPUT':
      return { ...ids, type: 'awaiting_input', wait_id: task.wait_id, cancel_pending: task.cancel_pending, pending_input: normalizeClarification(task.pending_input ?? task.pendingInput, 'execution') }
    case 'PENDING_CONFIRM':
      return { ...ids, type: 'awaiting_confirmation', wait_id: task.wait_id, cancel_pending: task.cancel_pending, sub_questions: normalizeStringArray(task.sub_questions ?? task.subQuestions) }
    case 'DONE': case 'INCOMPLETE':
      return normalizeStreamEvent({ ...task.result_metadata, ...ids, type: 'final', status: task.status === 'DONE' ? 'success' : 'incomplete',
        final_answer: task.final_result ?? task.finalResult ?? '' }, 'final')
    default:
      return { ...ids, type: 'error', message: `Chat task ended with status ${task.status} (${ids.task_id})` }
  }
}

function waitForTaskPoll (signal ?: AbortSignal) {
  return new Promise<void>((resolve, reject) => {
    const abort = () => {
      clearTimeout(timer)
      reject(new DOMException('Chat was closed', 'AbortError'))
    }
    const timer = setTimeout(() => {
      signal?.removeEventListener('abort', abort)
      resolve()
    }, 1000)
    if (signal?.aborted) abort()
    else signal?.addEventListener('abort', abort, { once: true })
  })
}

export async function streamChatConfirmRequester (
  modelUrl : string,
  payload : ChatConfirmStreamRequest,
  onEvent : (event : ChatStreamEvent) => void,
  signal ?: AbortSignal
) : Promise<void> {
  return await streamSseRequester(resolveChatConfirmStreamUrl(modelUrl), payload, onEvent, signal)
}

export async function streamConfirmRequester (
  modelUrl : string,
  taskId : string,
  action : 'confirm' | 'edit' = 'confirm',
  payload : RecommendTaskConfirmRequest = {},
  onEvent : (event : ChatStreamEvent) => void,
  signal ?: AbortSignal
) : Promise<void> {
  return await streamSseRequester(resolveConfirmStreamUrlByTask(modelUrl, taskId, action), payload, onEvent, signal)
}

export async function confirmTaskRequester (
  modelUrl : string,
  taskId : string,
  action : 'confirm' | 'edit' = 'confirm',
  payload : RecommendTaskConfirmRequest = {},
  signal ?: AbortSignal
) : Promise<RecommendTaskStateResponse> {
  return await requestJson<RecommendTaskStateResponse>(resolveConfirmUrlByTask(modelUrl, taskId, action), {
    method: 'POST',
    body: JSON.stringify(payload),
    signal
  })
}

export async function streamClarifyRequester (
  modelUrl : string,
  payload : { task_id : string, clarification_id : string, answer : string },
  onEvent : (event : ChatStreamEvent) => void,
  signal ?: AbortSignal
) : Promise<void> {
  return await streamSseRequester(`${resolveApiBase(modelUrl)}/api/v1/recommend/clarify/stream`, payload, onEvent, signal)
}

async function requestTaskState (url : string, init : RequestInit) {
  const controller = new AbortController()
  const abort = () => controller.abort()
  if (init.signal?.aborted) abort()
  else init.signal?.addEventListener('abort', abort, { once: true })
  // A hung browser-to-Spring request must eventually yield to the next status read.
  const timeout = setTimeout(abort, 10_000)
  try {
    return await requestJson<RecommendTaskStateResponse>(url, { ...init, signal: controller.signal })
  } finally {
    clearTimeout(timeout)
    init.signal?.removeEventListener('abort', abort)
    controller.abort()
  }
}

export function getTaskRequester (modelUrl : string, taskId : string, signal ?: AbortSignal) {
  return requestTaskState(`${resolveApiBase(modelUrl)}/api/v1/tasks/${encodeURIComponent(taskId)}`, { signal })
}

export async function cancelWaitingTaskRequester (modelUrl : string, taskId : string, waitId : string) : Promise<RecommendTaskStateResponse> {
  return await requestTaskState(
    `${resolveApiBase(modelUrl)}/api/v1/recommend/tasks/${encodeURIComponent(taskId)}/cancel`,
    { method: 'POST', body: JSON.stringify({ wait_id: waitId }) }
  )
}

export async function listConversationTasksRequester (modelUrl : string, conversationId : string, signal ?: AbortSignal) {
  return await requestJson<RecommendTaskStateResponse[]>(
    `${resolveApiBase(modelUrl)}/api/v1/conversations/${encodeURIComponent(conversationId)}/tasks`,
    { signal }
  )
}
