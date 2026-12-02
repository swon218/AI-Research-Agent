"""Compile the three LangGraph research agents into one sequential workflow."""

from functools import cached_property

from langgraph.graph import END, START, StateGraph
from langgraph.types import Command

from app.engines.shared import run_time
from app.services.search import RunError
from app.services.trace import Trace
from langgraph_agent.roles import GeminiSteps, PlannerAgent, ResearchAgent, ResearchState, WriterAgent


class LangGraphEngine:
    def __init__(self, settings, client, tool, checkpointer):
        gemini = GeminiSteps(client, settings.model)
        self.planner = PlannerAgent(gemini)
        self.researcher = ResearchAgent(gemini, tool)
        self.writer = WriterAgent(gemini)
        self.checkpointer = checkpointer

        workflow = StateGraph(ResearchState, context_schema=Trace)
        workflow.add_node(self.planner.name, self.planner.graph, metadata=self.planner.metadata)
        workflow.add_node(self.researcher.name, self.researcher.graph, metadata=self.researcher.metadata)
        workflow.add_node(self.writer.name, self.writer.write, metadata=self.writer.metadata)
        workflow.add_edge(START, self.planner.name)
        workflow.add_edge(self.planner.name, self.researcher.name)
        workflow.add_edge(self.researcher.name, self.writer.name)
        workflow.add_edge(self.writer.name, END)
        self.graph = workflow.compile(checkpointer=checkpointer, name="research_workflow")

    @staticmethod
    def thread_id(run):
        return f'langgraph:{run["conversation_id"]}:{run["id"]}'

    async def delete_run(self, run):
        await self.checkpointer.adelete_thread(self.thread_id(run))

    @cached_property
    def legacy_graph(self):
        # A persisted interrupt from the previous flat workflow must resume on its original node.
        workflow = StateGraph(ResearchState, context_schema=Trace)
        self.planner.add_workflow(workflow)
        self.researcher.add_workflow(workflow)
        workflow.add_node(self.writer.name, self.writer.write)
        workflow.add_edge(START, "questions")
        workflow.add_edge("brief", "search_plan")
        workflow.add_edge("synthesize", self.writer.name)
        workflow.add_edge(self.writer.name, END)
        return workflow.compile(checkpointer=self.checkpointer)

    async def structure(self):
        nodes, edges = [], []
        endpoints = {
            START: {"label": "실행 시작", "description": "상태 그래프 진입점", "kind": "endpoint"},
            END: {"label": "실행 종료", "description": "상태 그래프 종료점", "kind": "endpoint"},
        }

        def add_graph(compiled, parent=None):
            graph = compiled.get_graph()
            visible = set(graph.nodes) - ({START, END} if parent else set())
            for key, node in graph.nodes.items():
                if key in visible:
                    nodes.append({"id": key, "parent": parent, **(endpoints.get(key) or node.metadata)})
                    if parent:
                        edges.append({"source": parent, "target": key, "kind": "hierarchy"})
            for edge in graph.edges:
                if edge.source in visible and edge.target in visible:
                    label = "확인 필요" if edge.target == self.planner.wait_node else "범위 명확"
                    edges.append({
                        "source": edge.source, "target": edge.target,
                        "kind": "conditional" if edge.conditional else "sequence",
                        "label": label if edge.conditional else "",
                    })

        add_graph(self.graph)
        for role, graph in self.graph.get_subgraphs():
            add_graph(graph, role)
        return {
            "engine": "langgraph", "source": "CompiledStateGraph.get_graph() · 역할별 하위 그래프",
            "nodes": nodes, "edges": edges,
        }

    async def execute(self, run, history, trace, resume):
        config = {"configurable": {"thread_id": self.thread_id(run)}}
        now = run_time(run, resume)
        graph = self.graph
        if resume:
            if not (await graph.aget_state(config)).next:
                if (await self.legacy_graph.aget_state(config)).next != (self.planner.wait_node,):
                    raise RunError("이 실행의 확인 응답 체크포인트를 찾을 수 없습니다. 다시 시도해 주세요.")
                graph = self.legacy_graph
            data = Command(resume={"answer": run["answer"], "now": now})
        else:
            data = {"request": run["question"], "history": history, "answer": None, "now": now}
            trace.start(START)
            trace.end(START)
        result = await graph.ainvoke(data, config, context=trace, durability="sync")
        if pending := result.get("__interrupt__"):
            trace.end(self.planner.name, "stage_waiting")
            return {"questions": pending[0].value, "node": self.planner.wait_node}
        trace.start(END)
        trace.end(END)
        return {"report": result.get("final_report")}
