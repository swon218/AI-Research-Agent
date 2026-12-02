import { lazy, Suspense, useLayoutEffect, useRef, useState, type FormEvent, type UIEvent } from 'react'
import { AlarmClock, ExternalLink, FileText, GitBranch, ListFilter, MessageCircle, RotateCcw, Search, SendHorizontal } from 'lucide-react'
import { api, dateTime, duration, engines, errorText, statuses, type Engine, type Run, type RunEvent } from './api'
import { Empty, EventLog, MarkdownReport, Notice, Sources } from './Content'

const GraphView = lazy(() => import('./GraphView'))
const tabs = [
  { id: 'chat', label: '채팅', icon: MessageCircle },
  { id: 'graph', label: 'Graph', icon: GitBranch },
  { id: 'events', label: '실행 기록', icon: ListFilter },
  { id: 'sources', label: '출처', icon: ExternalLink },
  { id: 'report', label: '보고서', icon: FileText },
] as const

export function EngineMark({ engine }: { engine: Engine }) {
  return <span aria-hidden="true" className={`engine-mark theme-${engine}`}>
    {engine === 'adk' ? <span className="adk-mark">A</span> : <GitBranch size={20} strokeWidth={2.3} />}
  </span>
}

export function Composer({ placeholder, action, onSubmit, disabled = false, example, compact = false }: {
  placeholder: string; action: string; onSubmit: (value: string) => Promise<void>; disabled?: boolean;
  example?: { label: string; value: string }; compact?: boolean
}) {
  const [value, setValue] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  async function submit(event: FormEvent) {
    event.preventDefault()
    if (busy || disabled || !value.trim()) return
    setBusy(true)
    setError('')
    try {
      await onSubmit(value.trim())
      setValue('')
    } catch (reason) {
      setError(errorText(reason))
    } finally {
      setBusy(false)
    }
  }
  return <form onSubmit={submit} className={`composer ${compact ? 'compact' : ''}`}>
    <textarea aria-label={placeholder} placeholder={placeholder} value={value} maxLength={6000}
      disabled={busy} onChange={event => setValue(event.target.value)} rows={compact ? 2 : 3} />
    <div className="composer-actions">
      {example ? <button className="example" type="button" onClick={() => setValue(example.value)}><Search size={14} />{example.label}</button> : <span />}
      <button className="primary" type="submit" disabled={disabled || busy || !value.trim()}>
        <SendHorizontal size={16} />{busy ? '요청 중' : action}
      </button>
    </div>
    {error && <Notice>{error}</Notice>}
  </form>
}

function Clarify({ run, onUpdate }: { run: Run; onUpdate: (run: Run) => void }) {
  const [selections, setSelections] = useState<Record<number, string>>({})
  const [comment, setComment] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const questions = run.questions ?? []
  const active = run.status === 'waiting'
  const hasAnswer = Boolean(comment.trim() || Object.keys(selections).length)

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (!active || busy || !hasAnswer) return
    setBusy(true)
    setError('')
    try {
      const choices = questions.flatMap((question, index) => selections[index] ?
        [`${index + 1}. ${question.question} → ${selections[index]}`] : [])
      const answer = [...choices, comment.trim()].filter(Boolean).join('\n').slice(0, 6000)
      onUpdate(await api.answer(run.id, answer))
    } catch (reason) {
      setError(errorText(reason))
    } finally {
      setBusy(false)
    }
  }
  return <form onSubmit={submit} className="clarification">
    <div className="clarification-title"><MessageCircle size={17} /><strong>조사 범위 확인</strong></div>
    {questions.map((question, index) => <div key={index} className="question-options">
      <p>{question.question}</p>
      <div>
        {question.options.map((option, optionIndex) => <button type="button" className="option" key={optionIndex}
          aria-pressed={active ? selections[index] === option.text : undefined} disabled={!active || busy}
          onClick={() => setSelections(previous => ({ ...previous, [index]: option.text }))}>{option.text}</button>)}
      </div>
    </div>)}
    {active && <>
      <textarea aria-label={`${engines[run.engine].name} 확인 답변`} placeholder="선택지 또는 직접 작성한 답변을 보내세요."
        value={comment} onChange={event => setComment(event.target.value)} rows={2} maxLength={5500} />
      <button className="primary" type="submit" disabled={busy || !hasAnswer}><SendHorizontal size={15} />답변 보내기</button>
      {error && <Notice>{error}</Notice>}
    </>}
  </form>
}

function RunMessage({ run, latest, onUpdate, onReport }: {
  run: Run; latest: boolean; onUpdate: (run: Run) => void; onReport: () => void
}) {
  const [retrying, setRetrying] = useState(false)
  const [error, setError] = useState('')
  async function retry() {
    setRetrying(true)
    setError('')
    try { onUpdate(await api.retry(run.id)) }
    catch (reason) { setError(errorText(reason)) }
    finally { setRetrying(false) }
  }
  return <article className="messages">
    <div className="message-user">
      <small>{run.retry_of ? '재시도 · ' : ''}내 질문 · {dateTime.format(new Date(run.created_at))}</small>
      <p>{run.question}</p>
    </div>
    {run.questions?.length ? <Clarify run={run} onUpdate={onUpdate} /> : null}
    {run.answer && <div className="message-user"><small>내 확인 답변</small><p>{run.answer}</p></div>}
    {run.status === 'running' && <div className="message-progress"><span className="spinner" />조사를 진행하고 있습니다.</div>}
    {run.error && <Notice>{run.error}</Notice>}
    {error && <Notice>{error}</Notice>}
    {latest && (run.status === 'failed' || run.status === 'interrupted') &&
      <button type="button" className="secondary" disabled={retrying} onClick={retry}><RotateCcw size={15} />처음부터 다시 시도</button>}
    {run.report && <div className="report-in-chat">
      <div><FileText size={18} /><strong>조사 보고서가 저장되었습니다</strong></div>
      <button type="button" className="secondary" onClick={onReport}>보고서 열기</button>
    </div>}
  </article>
}

export function EnginePanel({ engine, runs, events, comparing, alignGraphRunSelector, canFollow, onFollow, onUpdate }: {
  engine: Engine; runs: Run[]; events: RunEvent[]; comparing: boolean; canFollow: boolean;
  alignGraphRunSelector: boolean;
  onFollow: (value: string) => Promise<void>; onUpdate: (run: Run) => void
}) {
  const [tab, setTab] = useState<(typeof tabs)[number]['id']>('chat')
  const [runId, setRunId] = useState<string>()
  const chatScroll = useRef<HTMLDivElement>(null)
  const lastChatPane = useRef<HTMLDivElement | null>(null)
  const chatPosition = useRef<{ top: number; followLatest: boolean; runId?: string }>({ top: 0, followLatest: true })
  const latest = runs.at(-1)
  const run = (tab === 'chat' ? undefined : runs.find(item => item.id === runId)) ?? latest
  const records = events.filter(event => event.run_id === run?.id)
  const active = latest?.status === 'running' || latest?.status === 'waiting'
  const meta = engines[engine]
  const showRunSelector = tab !== 'chat' && (runs.length > 1 || (tab === 'graph' && alignGraphRunSelector))

  useLayoutEffect(() => {
    const pane = chatScroll.current
    if (!pane) {
      lastChatPane.current = null
      return
    }
    const position = chatPosition.current
    if (position.runId !== latest?.id) {
      position.runId = latest?.id
      position.followLatest = true
    }
    if (position.followLatest) pane.scrollTop = pane.scrollHeight
    else if (lastChatPane.current !== pane) pane.scrollTop = position.top
    lastChatPane.current = pane
  }, [tab, latest?.id, latest?.status, latest?.answer])

  function rememberChatPosition(event: UIEvent<HTMLDivElement>) {
    const pane = event.currentTarget
    chatPosition.current.top = pane.scrollTop
    chatPosition.current.followLatest = pane.scrollHeight - pane.clientHeight - pane.scrollTop <= 40
  }

  return <section className={`engine-panel theme-${engine}`} aria-label={meta.name}>
    <div className="engine-heading">
      <EngineMark engine={engine} />
      <div><h2>{meta.name}</h2><p>{meta.detail}</p></div>
      <span className={`status ${run?.status || 'idle'}`}><i />{run ? statuses[run.status] : '준비'}</span>
    </div>
    <div className="panel-tabs" aria-label={`${meta.name} 보기`}>
      {tabs.map(item => <button key={item.id} type="button" aria-pressed={tab === item.id}
        className={tab === item.id ? 'active' : ''} onClick={() => setTab(item.id)}>
        <item.icon size={15} /><span>{item.label}</span>
      </button>)}
    </div>
    <dl className="metrics">
      <div title="사용자 답변 대기 시간을 제외합니다"><dt><AlarmClock size={14} />처리 시간</dt><dd>{run ? duration(run.processing_ms) : '—'}</dd></div>
      <div><dt>검색 호출</dt><dd>{run ? `${run.search_calls}회` : '—'}</dd></div>
      <div><dt>고유 출처</dt><dd>{run ? `${run.sources.length}개` : '—'}</dd></div>
      <div title="Gemini가 반환한 총 토큰 수"><dt>토큰</dt><dd>{run?.usage?.total?.toLocaleString('ko-KR') ?? (run ? '미제공' : '—')}</dd></div>
    </dl>
    {showRunSelector && <label className="run-select">
      <span>조회할 실행</span>
      <select value={runId || ''} disabled={runs.length < 2} onChange={event => setRunId(event.target.value || undefined)}>
        <option value="">최신 실행</option>
        {runs.map((item, index) => <option key={item.id} value={item.id}>{index + 1} · {item.question.slice(0, 36)}</option>)}
      </select>
    </label>}
    <div key={tab === 'report' ? `report-${run?.id ?? ''}` : tab} className={`panel-content view-${tab}`}
      ref={tab === 'chat' ? chatScroll : undefined} onScroll={tab === 'chat' ? rememberChatPosition : undefined}
      tabIndex={0} role="region" aria-label={`${meta.name} ${tabs.find(item => item.id === tab)?.label} 내용`}>
      {tab === 'chat' && (runs.length ? <div className="pane-inner">
        {runs.map(item => <RunMessage key={item.id} run={item} latest={item.id === latest?.id} onUpdate={onUpdate}
          onReport={() => { setRunId(item.id); setTab('report') }} />)}
      </div> : <Empty title="조사를 시작해 보세요" icon="search">
        질문을 보내면 이 패널에서 조사 과정과 결과를 볼 수 있습니다.
      </Empty>)}
      {tab === 'graph' && <Suspense fallback={<Empty icon="graph" title="Graph를 불러오는 중입니다" />}>
        <GraphView engine={engine} events={records} />
      </Suspense>}
      {tab === 'events' && <EventLog events={records} />}
      {tab === 'sources' && <Sources sources={run?.sources || []} searched={Boolean(run?.search_calls)} />}
      {tab === 'report' && (run?.report ? <div className="pane-inner">
        {!run.sources.length && <Notice>이 실행에서 수집된 출처가 없습니다.</Notice>}
        <MarkdownReport content={run.report} />
      </div> :
        <Empty title="아직 보고서가 없습니다">작가 단계가 끝나면 이곳에서 보고서를 읽을 수 있습니다.</Empty>)}
    </div>
    {tab === 'chat' && comparing && latest && <div className="panel-composer">
      <Composer compact placeholder={`${meta.name}에 보낼 후속 질문`} action="질문 보내기"
        disabled={!canFollow || active} onSubmit={onFollow} />
    </div>}
  </section>
}
