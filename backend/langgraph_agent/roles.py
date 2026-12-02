from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from langgraph.types import interrupt
from pydantic import ValidationError

from app.engines.shared import BRIEF, QUESTIONS, QUERIES, SYNTHESIS, TASK_INPUT, WRITER, awaiting_answer
from app.services.search import RunError, collect_sources
from app.services.trace import Trace


class ResearchState(TypedDict, total=False):
    request: str
    history: list[dict]
    now: str
    clarifying_questions: dict
    answer: str | None
    research_brief: dict
    search_queries: dict
    sources: list[dict]
    research_results: str
    final_report: str


def step_metadata(step):
    return {"label": step.title, "description": step.description, "kind": "agent"}


class GeminiSteps:
    def __init__(self, client, model):
        self.client = client
        self.model = model

    async def run(self, name, step, state: ResearchState, trace: Trace):
        async with trace.stage(name):
            config = step.config()
            config.system_instruction = step.prompt(state)
            response = await self.client.aio.models.generate_content(
                model=self.model, contents=TASK_INPUT, config=config,
            )
            trace.record_usage(name, response.usage_metadata)
            reason = response.candidates[0].finish_reason if response.candidates else None
            if not response.text or reason not in (None, "STOP"):
                raise RunError(f"Gemini가 {step.title} 단계에서 유효한 답변을 반환하지 않았습니다.")
            text = trace.redact(response.text)
            try:
                result = step.schema.model_validate_json(text).model_dump() if step.schema else text
            except ValidationError:
                raise RunError(f"Gemini의 {step.title} 응답 형식을 확인할 수 없습니다.") from None
            return {step.output: result}


class PlannerAgent:
    name = "planner_agent"
    metadata = {"label": "플래너", "description": "조사 범위를 확인하고 계획을 확정하는 에이전트.", "kind": "group"}
    wait_node = "await_answer"

    def __init__(self, gemini: GeminiSteps):
        self.gemini = gemini
        workflow = StateGraph(ResearchState, context_schema=Trace)
        self.add_workflow(workflow)
        workflow.add_edge(START, "questions")
        workflow.add_edge("brief", END)
        self.graph = workflow.compile(name=self.name)

    def add_workflow(self, workflow):
        workflow.add_node("questions", self.questions, metadata=step_metadata(QUESTIONS))
        workflow.add_node(self.wait_node, self.wait_for_answer, metadata={
            "label": "확인 응답 대기", "description": "사용자 답변을 받아 체크포인트에서 재개합니다.", "kind": "gate",
        })
        workflow.add_node("brief", self.brief, metadata=step_metadata(BRIEF))
        workflow.add_conditional_edges("questions", self.route, {self.wait_node: self.wait_node, "brief": "brief"})
        workflow.add_edge(self.wait_node, "brief")

    def route(self, state: ResearchState) -> str:
        return self.wait_node if awaiting_answer(state) else "brief"

    async def questions(self, state: ResearchState, runtime: Runtime[Trace]):
        runtime.context.start(self.name)
        return await self.gemini.run("questions", QUESTIONS, state, runtime.context)

    async def wait_for_answer(self, state: ResearchState, runtime: Runtime[Trace]):
        # Only this node restarts when a user answers. Keep everything above interrupt side-effect free.
        response = interrupt(state["clarifying_questions"]["questions"])
        trace = runtime.context
        trace.start(self.name)
        trace.start(self.wait_node)
        trace.end(self.wait_node)
        return {"answer": response["answer"], "now": response["now"]}

    async def brief(self, state: ResearchState, runtime: Runtime[Trace]):
        result = await self.gemini.run("brief", BRIEF, state, runtime.context)
        runtime.context.end(self.name)
        return result


class ResearchAgent:
    name = "research_agent"
    metadata = {"label": "리서처", "description": "검색어 설계, Tavily 검색, 근거 정리를 맡는 에이전트.", "kind": "group"}

    def __init__(self, gemini: GeminiSteps, tool):
        self.gemini = gemini
        self.tool = tool
        workflow = StateGraph(ResearchState, context_schema=Trace)
        self.add_workflow(workflow)
        workflow.add_edge(START, "search_plan")
        workflow.add_edge("synthesize", END)
        self.graph = workflow.compile(name=self.name)

    def add_workflow(self, workflow):
        workflow.add_node("search_plan", self.plan, metadata=step_metadata(QUERIES))
        workflow.add_node("tavily_search", self.search, metadata={
            "label": "Tavily 검색", "description": "검색어를 Tavily에 요청하고 출처를 수집합니다.", "kind": "tool",
        })
        workflow.add_node("synthesize", self.synthesize, metadata=step_metadata(SYNTHESIS))
        workflow.add_edge("search_plan", "tavily_search")
        workflow.add_edge("tavily_search", "synthesize")

    async def plan(self, state: ResearchState, runtime: Runtime[Trace]):
        runtime.context.start(self.name)
        return await self.gemini.run("search_plan", QUERIES, state, runtime.context)

    async def search(self, state: ResearchState, runtime: Runtime[Trace]):
        trace = runtime.context
        async with trace.stage("tavily_search"):
            return {"sources": await collect_sources(self.tool, state["search_queries"]["queries"], trace, "tavily_search")}

    async def synthesize(self, state: ResearchState, runtime: Runtime[Trace]):
        result = await self.gemini.run("synthesize", SYNTHESIS, state, runtime.context)
        runtime.context.end(self.name)
        return result


class WriterAgent:
    name = "writer"
    metadata = {"label": "작가", "description": WRITER.description, "kind": "agent"}

    def __init__(self, gemini: GeminiSteps):
        self.gemini = gemini

    async def write(self, state: ResearchState, runtime: Runtime[Trace]):
        return await self.gemini.run(self.name, WRITER, state, runtime.context)
