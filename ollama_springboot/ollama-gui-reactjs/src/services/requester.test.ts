import { streamChatRequester, streamRecommendRequester, streamClarifyRequester } from './requester'
import { TextDecoder, TextEncoder } from 'util'
import { setSession } from './auth'

beforeEach(() => setSession({ access_token: 'test-token', token_type: 'Bearer', expires_in: 1800, user: { id: 'user-a', username: 'alice' } }))
afterEach(() => setSession(null))

test('a running replay follows the existing task and sends the request key only on the original POST', async () => {
  global.TextDecoder = TextDecoder as typeof global.TextDecoder
  const frame = new TextEncoder().encode('event: meta\ndata: {"type":"meta","task_id":"existing","conversation_id":"old","status":"GENERATING","replayed":true}\n\n')
  global.fetch = jest.fn()
    .mockResolvedValueOnce({ ok: true, body: { getReader: () => ({
      read: jest.fn().mockResolvedValueOnce({ done: false, value: frame }).mockResolvedValueOnce({ done: true })
    }) } })
    .mockResolvedValueOnce({ ok: true, json: async () => ({
      task_id: 'existing', conversation_id: 'old', status: 'DONE', final_result: 'Stored answer',
      result_metadata: { retrieved_doc_ids: ['doc-a'], retrieved_images: [{ doc_id: 'doc-a', url: '/api/v1/assets/doc-a' }] }
    }) })
  const emit = jest.fn()
  await streamChatRequester('http://localhost:8080', { messages: [{ role: 'user', content: 'Hello' }] }, emit, undefined,
    '0cec1817-867d-4186-82b8-d114351d891f')
  const calls = (fetch as jest.Mock).mock.calls
  expect(calls).toHaveLength(2)
  expect(calls[0][1].headers.get('X-Request-Id')).toBe('0cec1817-867d-4186-82b8-d114351d891f')
  expect(calls[1][0]).toBe('http://localhost:8080/api/v1/tasks/existing')
  expect(emit).toHaveBeenLastCalledWith(expect.objectContaining({
    type: 'final', final_answer: 'Stored answer', task_id: 'existing', retrieved_doc_ids: ['doc-a'],
    retrieved_images: [expect.objectContaining({ doc_id: 'doc-a', url: '/api/v1/assets/doc-a' })]
  }))
})

describe('recommendation stream failures', () => {
  it('preserves run stop metadata from SSE error events', async () => {
    global.TextDecoder = TextDecoder as typeof global.TextDecoder
    const eventPayload = {
      type: 'error',
      message: 'Request stopped: timeout.',
      stop_reason: 'timeout',
      run_id: 'run-123',
      elapsed_ms: 1000
    }
    const frame = new TextEncoder().encode(
      `event: error\ndata: ${JSON.stringify(eventPayload)}\n\n`
    )
    global.fetch = jest.fn().mockResolvedValue({
      ok: true,
      body: {
        getReader: () => ({
          read: jest.fn()
            .mockResolvedValueOnce({ done: false, value: frame })
            .mockResolvedValueOnce({ done: true, value: undefined })
        })
      }
    } as unknown as Response)
    const events: unknown[] = []

    await streamRecommendRequester(
      'http://localhost:8080',
      { query: 'recommend' },
      (event) => events.push(event)
    )

    expect(events[0]).toMatchObject({
      type: 'error',
      message: 'Request stopped: timeout.',
      stop_reason: 'timeout',
      run_id: 'run-123',
      elapsed_ms: 1000
    })
  })
})

test('preserves terminal routing clarification without manufacturing a task', async () => {
  global.TextDecoder = TextDecoder as typeof global.TextDecoder
  const frame = new TextEncoder().encode(`event: routing_clarification\ndata: ${JSON.stringify({
    clarification: {
      clarification_id: 'route-1', prompt: 'Which conversation?',
      options: [{ kind: 'existing', conversation_id: 'a', title: 'Redis' }, { kind: 'new', title: 'New' }]
    }
  })}\n\n`)
  global.fetch = jest.fn().mockResolvedValue({ ok: true, body: { getReader: () => ({
    read: jest.fn().mockResolvedValueOnce({ done: false, value: frame }).mockResolvedValueOnce({ done: true })
  }) } })
  const events : unknown[] = []
  await streamRecommendRequester('http://localhost:8080', { query: 'continue', routing_mode: 'auto' }, (event) => events.push(event))
  expect(events[0]).toMatchObject({ type: 'routing_clarification', clarification: { clarification_id: 'route-1', options: [{ conversation_id: 'a' }, { kind: 'new' }] } })
  expect(events[0]).not.toHaveProperty('task_id')
})

test('posts the current clarification and decodes acceptance followed by a second question', async () => {
  global.TextDecoder = TextDecoder as typeof global.TextDecoder
  const controller = new AbortController()
  const ids = { task_id: 'task-1', conversation_id: 'a', session_id: 'a' }
  const pending = { clarification_id: 'input-2', prompt: '使用哪个版本？' }
  const bytes = new TextEncoder().encode([
    ':keep-alive',
    `event:meta\r\ndata:${JSON.stringify({ ...ids, status: 'GENERATING' })}`,
    `event:awaiting_input\r\ndata:${JSON.stringify({ ...ids, pending_input: pending })}`,
    ''
  ].join('\r\n\r\n'))
  const split = bytes.findIndex(byte => byte >= 0x80) + 1
  const read = jest.fn()
    .mockResolvedValueOnce({ done: false, value: bytes.subarray(0, split) })
    .mockResolvedValueOnce({ done: false, value: bytes.subarray(split) })
    .mockResolvedValueOnce({ done: true })
  global.fetch = jest.fn().mockResolvedValue({ ok: true, body: { getReader: () => ({ read }) } })
  const payload = { task_id: 'task-1', clarification_id: 'input-1', answer: 'Linux' }
  const emit = jest.fn()

  await streamClarifyRequester('http://localhost:8080/api/chat', payload, event => {
    emit(event)
    if (event.type === 'awaiting_input') controller.abort()
  }, controller.signal)

  expect(fetch).toHaveBeenCalledTimes(1)
  const [url, request] = (fetch as jest.Mock).mock.calls[0]
  expect(url).toBe('http://localhost:8080/api/v1/recommend/clarify/stream')
  expect(request.method).toBe('POST')
  expect(JSON.parse(request.body)).toEqual(payload)
  expect(request.headers.get('Accept')).toBe('text/event-stream')
  expect(request.headers.get('Authorization')).toBe('Bearer test-token')
  expect(request.signal.aborted).toBe(true)
  expect(emit.mock.calls.map(([event]) => event)).toMatchObject([
    { type: 'meta', ...ids, status: 'GENERATING' },
    { type: 'awaiting_input', ...ids, pending_input: { ...pending, kind: 'execution' } }
  ])
})
