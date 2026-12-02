from contextlib import aclosing
from contextvars import ContextVar

from google.adk.agents import BaseAgent, LlmAgent, SequentialAgent
from google.adk.cli.agent_graph import get_agent_graph
from google.adk.events import Event, EventActions
from google.adk.models.google_llm import Gemini
from google.adk.runners import Runner
from google.adk.sessions import DatabaseSessionService
from google.genai import types
from pydantic import PrivateAttr
from sqlalchemy import URL

from app.engines.shared import BRIEF, QUESTIONS, QUERIES, SYNTHESIS, TASK_INPUT, WRITER, awaiting_answer, run_time
from app.services.search import RunError, collect_sources
from app.services.trace import Trace

APP_NAME = "research_compare"
trace_context: ContextVar[Trace] = ContextVar("adk_research_trace")


class SharedGemini(Gemini):
    """Use the same explicitly configured Gemini client as LangGraph."""

    _client = PrivateAttr()

    @property
    def api_client(self):
        return self._client


def start_agent(callback_context):
    trace_context.get().start(callback_context.agent_name)


def end_agent(callback_context):
    trace_context.get().end(callback_context.agent_name)


def finish_sequence(callback_context):
    status_event = "stage_waiting" if awaiting_answer(callback_context.state) else "stage_completed"
    trace_context.get().end(callback_context.agent_name, status_event)


class GuardedSequence(SequentialAgent):
    skip_while_waiting: frozenset[str]
    skip_on_resume: frozenset[str] = frozenset()

    async def _run_async_impl(self, ctx):
        for agent in self.sub_agents:
            state = ctx.session.state
            if awaiting_answer(state) and agent.name in self.skip_while_waiting:
                continue
            if state.get("answer") and agent.name in self.skip_on_resume:
                continue
            async with aclosing(agent.run_async(ctx)) as events:
                async for event in events:
                    yield event


class ClarificationGate(BaseAgent):
    async def _run_async_impl(self, ctx):
        trace = trace_context.get()
        trace.start(self.name)
        waiting = awaiting_answer(ctx.session.state)
        trace.end(self.name, "stage_waiting" if waiting else "stage_completed")
        yield Event(author=self.name, invocation_id=ctx.invocation_id, branch=ctx.branch)


class SearchAgent(BaseAgent):
    _tool = PrivateAttr()

    async def _run_async_impl(self, ctx):
        trace = trace_context.get()
        async with trace.stage(self.name):
            queries = ctx.session.state["search_queries"]["queries"]
            sources = await collect_sources(self._tool, queries, trace, self.name)
            yield Event(
                author=self.name, invocation_id=ctx.invocation_id, branch=ctx.branch,
                actions=EventActions(state_delta={"sources": sources}),
            )


def make_model_agent(name, step, model):
    config = step.config()
    config.response_schema = None

    def before_model(callback_context, llm_request):
        # Both engines send this exact user message with a session-derived system instruction.
        llm_request.contents = [types.Content(role="user", parts=[types.Part(text=TASK_INPUT)])]
        llm_request.config.system_instruction = step.prompt(callback_context.state)

    def after_model(callback_context, llm_response):
        trace = trace_context.get()
        trace.record_usage(name, llm_response.usage_metadata)
        if llm_response.error_code:
            raise RunError(f"Gemini가 {step.title} 단계에서 유효한 답변을 반환하지 않았습니다.")
        if llm_response.content:
            for part in llm_response.content.parts or []:
                if part.text:
                    part.text = trace.redact(part.text)
        return llm_response

    def finish_model(callback_context):
        if not callback_context.state.get(step.output):
            raise RunError(f"Gemini가 {step.title} 단계의 결과를 반환하지 않았습니다.")
        end_agent(callback_context)

    return LlmAgent(
        name=name, description=step.description, model=model,
        instruction=lambda context: step.prompt(context.state),
        output_schema=step.schema, output_key=step.output, generate_content_config=config,
        include_contents="none", disallow_transfer_to_parent=True, disallow_transfer_to_peers=True,
        before_agent_callback=start_agent, after_agent_callback=finish_model,
        before_model_callback=before_model, after_model_callback=after_model,
    )


def build_pipeline(model_id, client, tool):
    model = SharedGemini(model=model_id)
    model._client = client
    gate = ClarificationGate(name="clarification_gate", description="필요한 경우 확인 답변을 기다립니다.")
    questions = make_model_agent("questions_generator", QUESTIONS, model)
    brief = make_model_agent("brief_generator", BRIEF, model)
    planner = GuardedSequence(
        name="planner_agent", description="범위를 확인하고 조사 계획을 확정합니다.",
        sub_agents=[questions, gate, brief], skip_while_waiting={"brief_generator"},
        skip_on_resume={"questions_generator"}, before_agent_callback=start_agent, after_agent_callback=finish_sequence,
    )
    search = SearchAgent(name="tavily_search", description="설계된 검색어를 Tavily에 요청합니다.")
    search._tool = tool
    research = SequentialAgent(
        name="research_agent", description="검색어 설계, Tavily 검색, 근거 정리를 차례로 실행합니다.",
        sub_agents=[make_model_agent("search_planner", QUERIES, model), search,
                    make_model_agent("research_summarizer", SYNTHESIS, model)],
        before_agent_callback=start_agent, after_agent_callback=end_agent,
    )
    writer = make_model_agent("writer_agent", WRITER, model)
    return GuardedSequence(
        name="deep_research_pipeline", description="플래너, 리서처, 작가를 연결하는 ADK 워크플로입니다.",
        sub_agents=[planner, research, writer], skip_while_waiting={"research_agent", "writer_agent"},
        before_agent_callback=start_agent, after_agent_callback=finish_sequence,
    )


LABELS = {
    "deep_research_pipeline": "ADK 워크플로", "planner_agent": "플래너", "questions_generator": QUESTIONS.title,
    "clarification_gate": "확인 응답 대기", "brief_generator": BRIEF.title, "research_agent": "리서처",
    "search_planner": QUERIES.title, "tavily_search": "Tavily 검색", "research_summarizer": SYNTHESIS.title,
    "writer_agent": "작가",
}


class AdkEngine:
    def __init__(self, settings, client, tool):
        path = settings.database.with_name(settings.database.name + ".adk.sqlite3")
        self.sessions = DatabaseSessionService(str(URL.create("sqlite+aiosqlite", database=path.as_posix())))
        self.root = build_pipeline(settings.model, client, tool)
        self.runner = Runner(app_name=APP_NAME, agent=self.root, session_service=self.sessions)

    async def close(self):
        await self.runner.close()
        await self.sessions.close()

    @staticmethod
    def session_ids(run):
        return {"user_id": f'adk-{run["conversation_id"]}', "session_id": f'adk-{run["id"]}'}

    async def delete_run(self, run):
        await self.sessions.delete_session(app_name=APP_NAME, **self.session_ids(run))

    async def structure(self):
        dot = await get_agent_graph(self.root, [], image=False)
        nodes, edges = [], []

        def visit(agent, parent=None):
            nodes.append({
                "id": agent.name, "label": LABELS.get(agent.name, agent.name), "description": agent.description,
                "kind": "group" if agent.sub_agents else "tool" if isinstance(agent, SearchAgent) else
                "gate" if isinstance(agent, ClarificationGate) else "agent",
                "parent": parent,
            })
            if isinstance(agent, SequentialAgent):
                for before, after in zip(agent.sub_agents, agent.sub_agents[1:]):
                    conditional = isinstance(agent, GuardedSequence) and after.name in agent.skip_while_waiting
                    edges.append({"source": before.name, "target": after.name,
                                  "kind": "conditional" if conditional else "sequence",
                                  "label": "응답 확인" if conditional else ""})
            for child in agent.sub_agents:
                edges.append({"source": agent.name, "target": child.name, "kind": "hierarchy"})
                visit(child, agent.name)

        visit(self.root)
        return {"engine": "adk", "source": "ADK agent tree / get_agent_graph (DOT)", "nodes": nodes,
                "edges": edges, "dot": dot.source}

    async def execute(self, run, history, trace, resume):
        session_ids = self.session_ids(run)
        if not resume:
            await self.sessions.create_session(
                app_name=APP_NAME, **session_ids,
                state={"request": run["question"], "history": history, "answer": None},
            )
        token = trace_context.set(trace)
        try:
            async with aclosing(self.runner.run_async(
                **session_ids,
                new_message=types.Content(role="user", parts=[types.Part(text=run["answer"] if resume else run["question"])]),
                state_delta={"answer": run["answer"], "now": run_time(run, resume)},
            )) as events:
                async for event in events:
                    if event.error_code:
                        raise RunError("Gemini가 유효한 ADK 응답을 반환하지 않았습니다.")
            session = await self.sessions.get_session(app_name=APP_NAME, **session_ids)
            if awaiting_answer(session.state):
                return {"questions": session.state["clarifying_questions"]["questions"], "node": "clarification_gate"}
            return {"report": session.state.get("final_report")}
        finally:
            trace_context.reset(token)
