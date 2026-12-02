import type { ReactNode } from 'react'
import { AlertCircle, Braces, ExternalLink, Files, Search, Waypoints } from 'lucide-react'
import Markdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { clockTime, duration, eventNames, safeUrl, type RunEvent, type Source } from './api'

export function MarkdownReport({ content }: { content: string }) {
  return <div className="markdown">
    <Markdown skipHtml remarkPlugins={[remarkGfm]} urlTransform={safeUrl} components={{
      a: ({ href, children }) => href ? <a href={href} target="_blank" rel="noopener noreferrer">{children}</a> : <span>{children}</span>,
      img: ({ alt }) => alt ? <span>{alt}</span> : null,
      table: ({ children }) => <div className="table-scroll"><table>{children}</table></div>,
    }}>{content}</Markdown>
  </div>
}

export function Empty({ title, children, icon = 'files' }: {
  title: string; children?: ReactNode; icon?: 'files' | 'graph' | 'search'
}) {
  const Icon = icon === 'graph' ? Waypoints : icon === 'search' ? Search : Files
  return <div className="empty">
    <span className="empty-icon"><Icon size={22} /></span>
    <strong>{title}</strong>
    {children && <p>{children}</p>}
  </div>
}

export function Notice({ children }: { children: ReactNode }) {
  return <div className="notice" role="alert"><AlertCircle size={17} /><span>{children}</span></div>
}

export function Sources({ sources, searched }: { sources: Source[]; searched: boolean }) {
  if (sources.length === 0) return <Empty icon="search" title={searched ? '수집된 출처가 없습니다' : '아직 수집된 출처가 없습니다'}>
    {searched ? '실행 기록에서 검색 결과와 오류를 확인할 수 있습니다.' : 'Tavily가 반환한 출처가 여기에 표시됩니다.'}
  </Empty>
  return <ul className="sources">
    {sources.map(source => {
      const url = safeUrl(source.url)
      return <li key={source.url}>
        {url ? <a href={url} target="_blank" rel="noopener noreferrer">{source.title}<ExternalLink size={14} /></a> : <strong>{source.title}</strong>}
        {url && <div className="source-host">{new URL(url).hostname}</div>}
        {source.snippet && <p>{source.snippet}</p>}
      </li>
    })}
  </ul>
}

export function EventLog({ events, names = {} }: { events: RunEvent[]; names?: Record<string, string> }) {
  if (!events.length) return <Empty icon="graph" title="아직 실행 기록이 없습니다">실행이 시작되면 단계와 도구 호출 기록이 쌓입니다.</Empty>
  return <ol className="event-list">
    {[...events].reverse().map(event => {
      const { duration_ms, query, result_count, error } = event.data
      return <li key={event.id}>
        <div className={`event-mark ${event.type.includes('failed') || event.type.includes('interrupted') ? 'event-error' : ''}`} />
        <details>
          <summary>
            <span><strong>{eventNames[event.type] || event.type}</strong>{event.node && <small>{names[event.node] || event.node}</small>}</span>
            <span className="event-time">{clockTime.format(new Date(event.created_at))}<Braces size={14} aria-label="상세 기록" /></span>
          </summary>
          {typeof duration_ms === 'number' && <p>처리 시간 {duration(duration_ms)}</p>}
          {typeof query === 'string' && <p>검색어 · {query}{typeof result_count === 'number' && ` · ${result_count}개`}</p>}
          {typeof error === 'string' && <p>{error}</p>}
          <pre>{JSON.stringify(event, null, 2)}</pre>
        </details>
      </li>
    })}
  </ol>
}
