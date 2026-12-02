export type Engine = 'adk' | 'langgraph'
export type Mode = Engine | 'compare'
export type Status = 'running' | 'waiting' | 'completed' | 'failed' | 'interrupted'

export interface Question {
  question: string
  options: { id: string; text: string }[]
  rationale: string
}
export interface Source {
  title: string
  url: string
  snippet: string
}
export interface Run {
  id: string
  conversation_id: string
  comparison_id: string | null
  retry_of: string | null
  engine: Engine
  status: Status
  question: string
  answer: string | null
  questions: Question[] | null
  report: string | null
  sources: Source[]
  search_calls: number
  processing_ms: number
  usage: { input?: number; output?: number; total?: number } | null
  error: string | null
  model: string
  created_at: string
  updated_at: string
}
export interface ConversationSummary {
  id: string
  title: string
  mode: Mode
  created_at: string
  updated_at: string
}
export interface Conversation extends ConversationSummary { runs: Run[] }
export interface RunEvent {
  id: number
  run_id: string
  engine: Engine
  type: string
  node: string | null
  data: Record<string, unknown>
  created_at: string
}
export interface GraphNode {
  id: string
  label: string
  description: string
  kind: 'group' | 'agent' | 'gate' | 'tool' | 'endpoint'
  parent?: string | null
}
export interface GraphDefinition {
  nodes: GraphNode[]
  edges: { source: string; target: string; kind: 'hierarchy' | 'sequence' | 'conditional'; label?: string }[]
  source: string
  dot?: string
}
export interface Health { status: string; ready: boolean; missing: string[]; model: string; timezone: string; fixture: boolean }
export interface LiveUpdate { events: RunEvent[]; conversation: Conversation }
export interface SessionUser { username: string }

export const sessionExpiredEvent = 'research-lab:session-expired'

const base = (import.meta.env.VITE_API_BASE_URL || '').replace(/\/+$/, '')
const apiRoot = `${base}/api`

async function request<T>(path: string, method = 'GET', body?: object): Promise<T> {
  let response: Response
  try {
    response = await fetch(apiRoot + path, {
      method,
      credentials: 'include',
      headers: body ? { 'Content-Type': 'application/json' } : undefined,
      body: body ? JSON.stringify(body) : undefined,
    })
  } catch {
    throw new Error('백엔드에 연결할 수 없습니다. 서버 실행 상태를 확인해 주세요.')
  }
  if (!response.ok) {
    if (response.status === 401 && !path.startsWith('/auth/')) {
      window.dispatchEvent(new Event(sessionExpiredEvent))
    }
    const error = await response.json().catch(() => null)
    throw new Error(typeof error?.detail === 'string' ? error.detail :
      response.status >= 500 ? '백엔드에 연결할 수 없습니다. 서버 실행 상태를 확인해 주세요.' :
        `요청을 처리하지 못했습니다 (HTTP ${response.status}).`)
  }
  if (response.status === 204) return undefined as T
  return response.json()
}

export const api = {
  session: () => request<{ user: SessionUser | null }>('/auth/session'),
  login: (username: string, password: string) => request<{ user: SessionUser }>('/auth/login', 'POST', { username, password }),
  logout: () => request<void>('/auth/logout', 'POST'),
  health: () => request<Health>('/health'),
  conversations: () => request<ConversationSummary[]>('/conversations'),
  conversation: (id: string) => request<Conversation>(`/conversations/${id}`),
  deleteConversation: (id: string) => request<void>(`/conversations/${id}`, 'DELETE'),
  create: (mode: Mode) => request<Conversation>('/conversations', 'POST', { mode }),
  start: (id: string, question: string, engine?: Engine) =>
    request<Run[]>(`/conversations/${id}/runs`, 'POST', { question, engine }),
  answer: (id: string, answer: string) => request<Run>(`/runs/${id}/answer`, 'POST', { answer }),
  retry: (id: string) => request<Run>(`/runs/${id}/retry`, 'POST'),
  graph: (engine: Engine) => request<GraphDefinition>(`/graphs/${engine}`),
  stream: (id: string) => new EventSource(`${apiRoot}/conversations/${id}/events`, { withCredentials: true }),
}

export const engines: Record<Engine, { name: string; detail: string }> = {
  adk: { name: 'Google ADK', detail: 'Agent Development Kit' },
  langgraph: { name: 'LangGraph', detail: 'StateGraph' },
}
export const modes: Record<Mode, string> = { adk: 'ADK', langgraph: 'LangGraph', compare: '비교' }
export const statuses: Record<Status, string> = {
  running: '실행 중', waiting: '답변 대기', completed: '완료', failed: '오류', interrupted: '중단',
}
export const eventNames: Record<string, string> = {
  run_started: '실행 시작', run_resumed: '조사 재개', stage_started: '단계 시작',
  stage_completed: '단계 완료', stage_waiting: '응답 대기', stage_failed: '단계 오류',
  stage_interrupted: '단계 중단', model_usage: '모델 사용량', clarification_required: '확인 질문',
  clarification_answered: '사용자 답변', tool_started: '검색 요청', tool_completed: '검색 완료',
  tool_failed: '검색 오류', run_completed: '보고서 저장', run_failed: '실행 오류', run_interrupted: '실행 중단',
}

export const dateTime = new Intl.DateTimeFormat('ko-KR', { timeZone: 'Asia/Seoul', month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' })
export const clockTime = new Intl.DateTimeFormat('ko-KR', { timeZone: 'Asia/Seoul', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false })
export const duration = (ms: number) => ms < 1000 ? `${ms.toLocaleString('ko-KR')} ms` : `${(ms / 1000).toFixed(1)}초`
export const errorText = (error: unknown) => error instanceof Error ? error.message : '요청을 완료하지 못했습니다.'

export function safeUrl(value: string) {
  try {
    const url = new URL(value)
    return ['http:', 'https:'].includes(url.protocol) && !url.username && !url.password ? url.href : ''
  } catch {
    return ''
  }
}
