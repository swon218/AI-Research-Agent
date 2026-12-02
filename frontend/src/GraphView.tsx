import { useEffect, useMemo, useState } from 'react'
import dagre from '@dagrejs/dagre'
import {
  Background, BaseEdge, Controls, MarkerType, Position, ReactFlow, type Edge, type EdgeProps, type Node,
  type XYPosition,
} from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import { api, errorText, statuses, type Engine, type GraphDefinition, type RunEvent, type Status } from './api'
import { Empty, EventLog, Notice } from './Content'

const nodeWidth = 132
const nodeHeight = 45
const rowGap = 44
const margin = 14

// Preserve the ADK layout by assigning the equivalent IDs a shared position.
const adkSlots: { ids: string[]; x: number; row: number }[] = [
  { ids: ['deep_research_pipeline', '__start__'], x: 208, row: 0 },
  { ids: ['planner_agent'], x: 101, row: 1 },
  { ids: ['questions_generator', 'questions'], x: 14, row: 2 },
  { ids: ['research_agent'], x: 241.5, row: 2 },
  { ids: ['clarification_gate', 'await_answer'], x: 57.5, row: 3 },
  { ids: ['writer_agent', 'writer'], x: 285, row: 3 },
  { ids: ['search_planner', 'search_plan'], x: 439, row: 3 },
  { ids: ['brief_generator', 'brief'], x: 101, row: 4 },
  { ids: ['__end__'], x: 285, row: 4 },
  { ids: ['tavily_search'], x: 482.5, row: 4 },
  { ids: ['research_summarizer', 'synthesize'], x: 526, row: 5 },
]
const comparisonPositions = new Map(adkSlots.flatMap(({ ids, x, row }) =>
  ids.map(id => [id, { x, y: margin + row * (nodeHeight + rowGap) }] as const),
))
const stageStatus: Record<string, Status> = {
  stage_started: 'running', stage_completed: 'completed', stage_waiting: 'waiting',
  stage_failed: 'failed', stage_interrupted: 'interrupted', clarification_required: 'waiting',
}
const roleLabels = { group: '워크플로', tool: '검색 도구', gate: '사용자 확인', agent: '에이전트', endpoint: '그래프 경계' }

const definitions: Partial<Record<Engine, GraphDefinition>> = {}

function getNodeStates(events: RunEvent[]) {
  const state: Record<string, Status> = {}
  const visited = new Set<string>()
  for (const event of events) {
    if (event.node && stageStatus[event.type]) {
      state[event.node] = stageStatus[event.type]
      visited.add(event.node)
    }
    if (event.type === 'run_interrupted') {
      for (const node in state) if (state[node] === 'running') state[node] = 'interrupted'
    }
  }
  return { state, visited }
}

function layout(graph: GraphDefinition) {
  const reference = graph.nodes.map(node => comparisonPositions.get(node.id))
  if (reference.every((position): position is XYPosition => position !== undefined)) {
    return { positions: reference, aligned: true }
  }

  // Fall back to automatic layout when the backend adds an unfamiliar node.
  const engine = new dagre.graphlib.Graph().setDefaultEdgeLabel(() => ({}))
  engine.setGraph({ rankdir: 'TB', ranksep: rowGap, nodesep: 22, marginx: margin, marginy: margin })
  for (const node of graph.nodes) engine.setNode(node.id, { width: nodeWidth, height: nodeHeight })
  for (const edge of graph.edges) engine.setEdge(edge.source, edge.target, { weight: edge.kind === 'hierarchy' ? 0.3 : 2 })
  dagre.layout(engine)
  const positions = graph.nodes.map(node => {
    const { x, y } = engine.node(node.id)
    return { x: x - nodeWidth / 2, y: y - nodeHeight / 2 }
  })
  return { positions, aligned: false }
}

function ClarificationBypass({ id, sourceX, sourceY, targetX, targetY, label, style, markerEnd }: EdgeProps) {
  // Route the direct branch around the confirmation wait node in the shared layout.
  const detourX = sourceX - 51
  const returnY = targetY - rowGap / 2
  const path = `M ${sourceX},${sourceY} V ${sourceY + rowGap / 2} H ${detourX} V ${returnY} H ${targetX} V ${targetY}`
  return <BaseEdge id={id} path={path} label={label} labelX={(detourX + targetX) / 2}
    labelY={returnY} style={style} markerEnd={markerEnd} />
}

const edgeTypes = { clarificationBypass: ClarificationBypass }

export default function GraphView({ engine, events }: { engine: Engine; events: RunEvent[] }) {
  const [graph, setGraph] = useState(definitions[engine])
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)
  const [selected, setSelected] = useState<string>()
  useEffect(() => {
    if (definitions[engine]) return
    let active = true
    api.graph(engine).then(result => {
      definitions[engine] = result
      if (active) setGraph(result)
    }).catch(reason => { if (active) setError(errorText(reason)) })
    return () => { active = false }
  }, [engine, attempt])

  const placement = useMemo(() => graph && layout(graph), [graph])
  const { state, visited } = getNodeStates(events)
  if (error) return <div className="pane-inner">
    <Notice>{error}</Notice>
    <button type="button" className="secondary" onClick={() => { setError(''); setAttempt(value => value + 1) }}>다시 불러오기</button>
  </div>
  if (!graph || !placement) return <Empty icon="graph" title="Graph를 불러오는 중입니다" />

  const nodes: Node[] = graph.nodes.map((node, index) => ({
    id: node.id, data: { label: node.label }, position: placement.positions[index],
    sourcePosition: Position.Bottom, targetPosition: Position.Top,
    className: `workflow-node node-${state[node.id] || 'idle'} ${node.kind === 'group' ? 'workflow-group' : ''}`,
    style: { width: nodeWidth, minHeight: nodeHeight },
    selected: node.id === selected, ariaLabel: `${node.label}, ${state[node.id] ? statuses[state[node.id]] : '대기'}`,
  }))
  const edges: Edge[] = graph.edges.map(edge => {
    const hierarchy = edge.kind === 'hierarchy'
    const bypass = engine === 'langgraph' && edge.source === 'questions' && edge.target === 'brief'
    const skippedDirect = bypass && visited.has('await_answer')
    const traversed = !hierarchy && visited.has(edge.source) && visited.has(edge.target) && !skippedDirect
    const stroke = traversed ? 'var(--engine-color)' : '#a1aec6'
    return {
      id: `${edge.kind}-${edge.source}-${edge.target}`, source: edge.source, target: edge.target, label: edge.label,
      type: bypass && placement.aligned ? 'clarificationBypass' : 'smoothstep',
      markerEnd: hierarchy ? undefined : { type: MarkerType.ArrowClosed, color: stroke },
      style: { stroke, strokeWidth: traversed ? 2.4 : 1.3, strokeDasharray: hierarchy ? '3 4' : undefined },
    }
  })
  const current = graph.nodes.find(node => node.id === selected)
  const names = Object.fromEntries(graph.nodes.map(node => [node.id, node.label]))
  return <div className="graph-pane">
    <div className="graph-legend">
      <span><i className="legend-line" /> 실행 순서</span>
      {graph.edges.some(edge => edge.kind === 'hierarchy') && <span><i className="legend-line dotted" /> 계층 관계</span>}
      <span><i className="legend-line observed" /> 관찰한 경로</span>
    </div>
    <div className="graph-canvas">
      <ReactFlow nodes={nodes} edges={edges} edgeTypes={edgeTypes} nodesDraggable={false} nodesConnectable={false}
        fitView fitViewOptions={{ padding: 0.18, maxZoom: 1 }} minZoom={0.24} maxZoom={2}
        onNodeClick={(_, node) => setSelected(node.id)}
        onNodesChange={changes => {
          const selection = changes.find(change => change.type === 'select' && change.selected)
          if (selection?.type === 'select') setSelected(selection.id)
        }}
        onPaneClick={() => setSelected(undefined)}
        ariaLabelConfig={{ 'controls.ariaLabel': 'Graph 조작', 'controls.zoomIn.ariaLabel': '확대',
          'controls.zoomOut.ariaLabel': '축소', 'controls.fitView.ariaLabel': '화면에 맞추기' }}>
        <Background gap={16} color="#dce2ee" />
        <Controls showInteractive={false} position="bottom-left" />
      </ReactFlow>
    </div>
    {current && <section className="graph-detail">
      <div className="detail-heading"><h4>{current.label}</h4>
        <span>{roleLabels[current.kind]} · {state[current.id] ? statuses[state[current.id]] : '대기'}</span></div>
      <p>{current.description}</p>
      {events.some(event => event.node === current.id) ?
        <EventLog names={names} events={events.filter(event => event.node === current.id)} /> :
        <p className="muted">이 노드에서 관찰된 실행 기록이 없습니다.</p>}
    </section>}
    <div className="graph-meta">
      <span>{graph.source}</span>
      {graph.dot && <details><summary>원본 DOT</summary><pre>{graph.dot}</pre></details>}
    </div>
  </div>
}
