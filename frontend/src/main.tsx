import { StrictMode, useCallback, useEffect, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import {
  AppWindow, ChevronDown, CircleHelp, FlaskConical, GitBranch, History, Layers2, LogOut, Menu, Plus, SlidersHorizontal, Trash2, X,
} from 'lucide-react'
import { api, dateTime, engines, errorText, modes, sessionExpiredEvent, type Conversation, type ConversationSummary,
  type Engine, type Health, type LiveUpdate, type Mode, type Run, type RunEvent, type SessionUser } from './api'
import { Composer, EnginePanel } from './EnginePanel'
import { Notice } from './Content'
import { ConversationDeleteDialog } from './ConversationDeleteDialog'
import { LoginCard, LoginScreen } from './LoginScreen'
import './styles.css'

const sample = {
  label: '기업 뉴스 예시',
  value: '최근 삼성전자의 주요 기업 뉴스와 발표 내용을 공개 출처를 근거로 정리해 주세요.',
}

const modeItems = [
  { id: 'adk', icon: AppWindow }, { id: 'langgraph', icon: GitBranch }, { id: 'compare', icon: Layers2 },
] as const

function Workspace({ user, onSessionEnd }: { user: SessionUser; onSessionEnd: () => void }) {
  const [mode, setMode] = useState<Mode>('compare')
  const [selectedId, setSelectedId] = useState(() => new URLSearchParams(location.search).get('conversation'))
  const [conversation, setConversation] = useState<Conversation | null>(null)
  const [history, setHistory] = useState<ConversationSummary[]>([])
  const [events, setEvents] = useState<RunEvent[]>([])
  const [health, setHealth] = useState<Health | null>(null)
  const [healthError, setHealthError] = useState('')
  const [loadError, setLoadError] = useState('')
  const [streamState, setStreamState] = useState<'connecting' | 'connected' | 'reconnecting'>('connecting')
  const [sidebar, setSidebar] = useState(false)
  const [loadAttempt, setLoadAttempt] = useState(0)
  const [draftKey, setDraftKey] = useState(0)
  const [deleteTarget, setDeleteTarget] = useState<ConversationSummary>()
  const [loggingOut, setLoggingOut] = useState(false)
  const [logoutError, setLogoutError] = useState('')
  const navigation = useRef(0)
  const deletedIds = useRef(new Set<string>())

  const checkHealth = useCallback(() => {
    api.health().then(result => {
      setHealth(result)
      setHealthError('')
      api.conversations().then(items => setHistory(items.filter(item => !deletedIds.current.has(item.id)))).catch(() => {})
    }).catch(reason => { setHealth(null); setHealthError(errorText(reason)) })
  }, [])

  useEffect(checkHealth, [checkHealth])
  useEffect(() => {
    if (!healthError) return
    const timer = window.setInterval(checkHealth, 2500)
    return () => window.clearInterval(timer)
  }, [checkHealth, healthError])

  const mergeHistory = useCallback((item: ConversationSummary) => {
    if (deletedIds.current.has(item.id)) return
    const brief = { id: item.id, title: item.title, mode: item.mode, created_at: item.created_at, updated_at: item.updated_at }
    setHistory(previous => [brief, ...previous.filter(value => value.id !== item.id)]
      .sort((a, b) => b.updated_at.localeCompare(a.updated_at)))
  }, [])

  const forgetHistory = useCallback((id: string) => {
    deletedIds.current.add(id)
    setHistory(previous => previous.filter(item => item.id !== id))
  }, [])

  const reset = useCallback((next: Mode) => {
    navigation.current += 1
    setDraftKey(key => key + 1)
    setMode(next)
    setSelectedId(null)
    setConversation(null)
    setEvents([])
    setLoadError('')
    setSidebar(false)
  }, [])

  useEffect(() => {
    const url = new URL(location.href)
    if (selectedId) url.searchParams.set('conversation', selectedId)
    else url.searchParams.delete('conversation')
    window.history.replaceState(null, '', url)
    if (!selectedId) return
    const revision = navigation.current
    let active = true
    let stream: EventSource | undefined
    setLoadError('')
    setStreamState('connecting')
    api.conversation(selectedId).then(result => {
      if (!active || deletedIds.current.has(selectedId)) return
      setMode(result.mode)
      setConversation(result)
      stream = api.stream(selectedId)
      stream.onopen = () => { if (active) setStreamState('connected') }
      stream.onerror = () => {
        if (!active) return
        setStreamState('reconnecting')
        api.session().then(({ user }) => { if (active && !user) onSessionEnd() }).catch(() => {})
      }
      stream.addEventListener('auth_required', () => {
        if (!active) return
        stream?.close()
        onSessionEnd()
      })
      stream.addEventListener('conversation_deleted', () => {
        if (!active) return
        stream?.close()
        forgetHistory(selectedId)
        if (revision === navigation.current) reset(result.mode)
      })
      stream.addEventListener('update', event => {
        if (!active || deletedIds.current.has(selectedId)) return
        const body: LiveUpdate = JSON.parse((event as MessageEvent<string>).data)
        setConversation(body.conversation)
        mergeHistory(body.conversation)
        setEvents(previous => {
          const seen = new Set(previous.map(item => item.id))
          return [...previous, ...body.events.filter(item => !seen.has(item.id))].sort((a, b) => a.id - b.id)
        })
      })
    }).catch(reason => { if (active) setLoadError(errorText(reason)) })
    return () => { active = false; stream?.close() }
  }, [selectedId, loadAttempt, mergeHistory, forgetHistory, reset, onSessionEnd])

  async function logout() {
    if (loggingOut) return
    setLoggingOut(true)
    setLogoutError('')
    try {
      await api.logout()
      onSessionEnd()
    } catch (reason) {
      setLogoutError(errorText(reason))
      setLoggingOut(false)
    }
  }

  function selectMode(next: Mode) {
    if (next !== mode) reset(next)
  }

  async function deleteConversation(item: ConversationSummary) {
    const revision = navigation.current
    await api.deleteConversation(item.id)
    forgetHistory(item.id)
    if (item.id === selectedId && revision === navigation.current) reset(mode)
  }

  function open(item: ConversationSummary) {
    if (item.id !== selectedId) {
      navigation.current += 1
      setConversation(null)
      setEvents([])
      setMode(item.mode)
      setSelectedId(item.id)
    }
    setSidebar(false)
  }

  function syncRun(run: Run) {
    setConversation(previous => {
      if (!previous || previous.id !== run.conversation_id) return previous
      const existing = previous.runs.find(item => item.id === run.id)
      if (existing && existing.status !== 'waiting' && run.status === 'running') return previous
      return { ...previous, runs: existing ?
        previous.runs.map(item => item.id === run.id ? run : item) : [...previous.runs, run] }
    })
  }

  async function start(question: string, engine?: Engine) {
    const startedIn = navigation.current
    const current = conversation ?? await api.create(mode)
    const runs = await api.start(current.id, question, engine)
    if (startedIn !== navigation.current) {
      mergeHistory(await api.conversation(current.id))
      return
    }
    if (!conversation) {
      setEvents([])
      setConversation({ ...current, runs })
      setSelectedId(current.id)
    } else {
      runs.forEach(syncRun)
    }
  }

  const comparing = mode === 'compare'
  const visibleEngines: Engine[] = comparing ? ['adk', 'langgraph'] : [mode]
  const enginePanels = visibleEngines.map(engine => ({
    engine, runs: conversation?.runs.filter(run => run.engine === engine) ?? [],
  }))
  const alignGraphRunSelector = comparing && enginePanels.some(panel => panel.runs.length > 1)
  const firstQuestion = conversation?.runs[0]?.question
  const showComposer = !comparing || !firstQuestion
  const active = conversation?.runs.some(run => run.status === 'running' || run.status === 'waiting')
  const loading = !!selectedId && !conversation && !loadError
  const settingsMissing = health && !health.ready

  return <div className="shell">
    {sidebar && <button className="sidebar-overlay" aria-label="대화 목록 닫기" onClick={() => setSidebar(false)} />}
    <aside className={`sidebar ${sidebar ? 'sidebar-open' : ''}`}>
      <div className="brand">
        <div className="brand-mark"><FlaskConical size={22} /></div>
        <div><strong>Research Lab</strong><span>리서치 워크스페이스</span></div>
        <button type="button" className="icon-button close-nav" aria-label="대화 목록 닫기" onClick={() => setSidebar(false)}><X size={20} /></button>
      </div>
      <button type="button" className="new-chat" onClick={() => reset(mode)}><Plus size={19} />새 대화</button>
      <div className="history-heading"><History size={15} /><h2>대화 기록</h2></div>
      <nav className="history" aria-label="저장된 대화">
        {history.map(item => <div key={item.id} className={`history-item ${selectedId === item.id ? 'selected' : ''}`}>
          <button type="button" className="history-open" title={item.title}
            aria-current={selectedId === item.id ? 'page' : undefined} onClick={() => open(item)}>
            <strong>{item.title}</strong>
            <span>{modes[item.mode]} · {dateTime.format(new Date(item.updated_at))}</span>
          </button>
          <button type="button" className="history-delete" title="대화 삭제"
            aria-label={`${item.title} 대화 삭제`} onClick={() => setDeleteTarget(item)}><Trash2 size={16} /></button>
        </div>)}
        {!history.length && <p>저장된 대화가 없습니다.</p>}
      </nav>
      <div className="sidebar-footer">
        <details>
          <summary><CircleHelp size={16} />비교 기준<ChevronDown size={14} /></summary>
          <p>두 엔진에 동일한 Gemini 모델과 검색 조건을 적용합니다. 라이브 검색 결과와 사용자 답변에 따라 실행 경로와 시간이 달라질 수 있습니다.</p>
        </details>
      </div>
    </aside>
    <div className="main-region">
      <header className="app-bar">
        <div className="app-bar-context">
          <button type="button" className="icon-button open-nav" aria-label="대화 목록 열기" onClick={() => setSidebar(true)}><Menu size={21} /></button>
          <span>워크스페이스</span><span className="slash">/</span><strong>리서치 에이전트</strong>
        </div>
        <div className="session-actions">
          <div className="connection">
            <span className={`connection-dot ${health?.ready ? 'ready' : ''}`} />
            <span>{health?.fixture ? '테스트 fixture' : health?.ready ? 'API 설정됨' : healthError ? '연결 끊김' : settingsMissing ? '키 설정 필요' : '연결 확인 중'}</span>
          </div>
          <span className="session-name" title={user.username}>{user.username}</span>
          <button type="button" className="icon-button logout" aria-label="로그아웃"
            title="로그아웃" disabled={loggingOut} onClick={logout}><LogOut size={16} /><span>로그아웃</span></button>
        </div>
      </header>
      <main>
        <div className="workspace">
          <header className="workspace-heading">
            <div>
              <h1>리서치 에이전트</h1>
              <p>{comparing ? '같은 질문으로 두 에이전트의 조사 과정과 결과를 비교하세요.' :
                `${engines[mode].name}으로 공개 자료를 조사하고 보고서를 작성하세요.`}</p>
            </div>
            <div className="mode-switch" aria-label="실행 모드">
              {modeItems.map(item => <button type="button" key={item.id} aria-pressed={mode === item.id}
                onClick={() => selectMode(item.id)}><item.icon size={16} />{modes[item.id]}</button>)}
            </div>
          </header>

          {healthError && <div className="inline-error"><Notice>{healthError}</Notice>
            <button type="button" className="secondary" onClick={checkHealth}>연결 확인</button></div>}
          {logoutError && <Notice>{logoutError}</Notice>}
          {settingsMissing && <div className="inline-error"><Notice>backend/.env에 {health.missing.join(', ')} 값을 설정하고 백엔드를 다시 시작해 주세요.</Notice>
            <button type="button" className="secondary" onClick={checkHealth}>설정 확인</button></div>}
          {loadError && <div className="inline-error"><Notice>{loadError}</Notice>
            <button type="button" className="secondary" onClick={() => setLoadAttempt(old => old + 1)}>다시 불러오기</button></div>}
          {selectedId && streamState === 'reconnecting' && <Notice>실행 기록 스트림에 다시 연결하고 있습니다.</Notice>}

          {!loading && !loadError && (showComposer ? <section className="question-card">
            <div className="question-heading">
              <h2>{firstQuestion ? '후속 질문' : '무엇을 조사할까요?'}</h2>
              {comparing && <span className="shared-tag"><Layers2 size={14} />공통 질문</span>}
            </div>
            <Composer key={`${selectedId || 'new'}-${mode}-${draftKey}`}
              placeholder={firstQuestion ? '앞선 조사에 이어서 질문을 입력하세요.' : '조사할 주제와 원하는 범위를 입력하세요.'}
              action={comparing ? '비교 실행' : '조사 실행'} onSubmit={start}
              disabled={!health?.ready || Boolean(active)} example={!firstQuestion ? sample : undefined} />
          </section> : <section className="submitted-question">
            <span className="shared-tag"><Layers2 size={14} />공통 질문</span>
            <p>{firstQuestion}</p>
          </section>)}

          <div className="section-heading">
            <h2>{comparing ? '에이전트 비교' : '에이전트 실행'}</h2>
            <div className="environment-meta"><SlidersHorizontal size={14} /><span>{health?.model || 'Gemini'}</span><i />Tavily<i />서울 시간</div>
          </div>
          <div className={`panels ${comparing ? 'comparison' : ''}`} aria-busy={loading}>
            {enginePanels.map(({ engine, runs }) => <EnginePanel key={`${selectedId || 'new'}-${engine}`} engine={engine}
              runs={runs} alignGraphRunSelector={alignGraphRunSelector}
              events={events} comparing={comparing} canFollow={health?.ready ?? false}
              onFollow={question => start(question, engine)} onUpdate={syncRun} />)}
          </div>
          <footer className="workspace-footer"><span>처리 시간은 사용자 답변 대기 시간을 제외합니다.</span>
            <span>서울 기준 · UTC+09:00</span></footer>
        </div>
      </main>
    </div>
    {deleteTarget && <ConversationDeleteDialog item={deleteTarget}
      onClose={() => setDeleteTarget(undefined)} onDelete={deleteConversation} />}
  </div>
}

function App() {
  const [user, setUser] = useState<SessionUser | null>()
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)
  const endSession = useCallback(() => setUser(null), [])

  useEffect(() => {
    let active = true
    api.session().then(session => {
      if (active) setUser(session.user)
    }).catch(reason => { if (active) setError(errorText(reason)) })
    window.addEventListener(sessionExpiredEvent, endSession)
    return () => {
      active = false
      window.removeEventListener(sessionExpiredEvent, endSession)
    }
  }, [attempt, endSession])

  if (user === undefined) return <LoginCard>
    {error ? <>
      <Notice>{error}</Notice>
      <button type="button" className="secondary" onClick={() => { setError(''); setAttempt(value => value + 1) }}>다시 연결</button>
    </> : <p role="status" className="sign-in-description">로그인 상태를 확인하는 중입니다.</p>}
  </LoginCard>
  return user ? <Workspace user={user} onSessionEnd={endSession} /> : <LoginScreen onLogin={setUser} />
}

createRoot(document.getElementById('root')!).render(<StrictMode><App /></StrictMode>)
