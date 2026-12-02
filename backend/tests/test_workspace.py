import asyncio
import json
from contextlib import asynccontextmanager

import httpx
import pytest
from google import genai
from google.genai import types
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from adk_agent.agent import APP_NAME
from app.config import Settings
from app.main import create_app
from langgraph_agent.roles import ResearchState
from tests.fixtures import FIXTURE_PASSWORD, FIXTURE_USERNAME, Providers


async def sign_in(client, app):
    app.state.auth.set_account(FIXTURE_USERNAME, FIXTURE_PASSWORD)
    response = await client.post("/api/auth/login", json={"username": FIXTURE_USERNAME, "password": FIXTURE_PASSWORD})
    assert response.status_code == 200, response.text


@asynccontextmanager
async def instance(path, providers, keys=True):
    settings = Settings(path, google_key="gemini-qa-secret" if keys else "", tavily_key="tavily-qa-secret" if keys else "")
    app = create_app(settings, gemini_fixture=providers.gemini, search_transport=providers.tavily)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            await sign_in(client, app)
            yield client, app


async def create(client, mode, question):
    conversation = (await client.post("/api/conversations", json={"mode": mode})).json()
    response = await client.post(f"/api/conversations/{conversation['id']}/runs", json={"question": question})
    assert response.status_code == 202, response.text
    return conversation["id"], response.json()


async def settle(client, identifier, expected):
    async with asyncio.timeout(10):
        while True:
            run = (await client.get(f"/api/runs/{identifier}")).json()
            if run["status"] != "running":
                assert run["status"] == expected, run
                return run
            await asyncio.sleep(0.01)


async def records(client, identifier):
    return (await client.get(f"/api/runs/{identifier}/events")).json()


@pytest.mark.asyncio
async def test_compare_clarifies_independently_and_resumes_after_restart(tmp_path):
    db = tmp_path / "workspace.sqlite3"
    providers = Providers()
    async with instance(db, providers) as (client, _):
        conversation, (adk, lg) = await create(client, "compare", "최근 기업 뉴스")
        assert adk["comparison_id"] == lg["comparison_id"] and adk["comparison_id"]
        assert adk["question"] == lg["question"]
        waiting = await asyncio.gather(settle(client, adk["id"], "waiting"), settle(client, lg["id"], "waiting"))
        assert providers.queries == []
        assert [call[1] for call in providers.calls] == ["clarifying_questions"] * 2
        assert providers.calls[0][2:] == providers.calls[1][2:]
        assert waiting[0]["questions"] == waiting[1]["questions"]
        assert waiting[0]["report"] is None
    await asyncio.sleep(0.1)
    async with instance(db, providers) as (client, _):
        refreshed = (await client.get(f"/api/conversations/{conversation}")).json()
        assert [run["status"] for run in refreshed["runs"]] == ["waiting", "waiting"]
        assert refreshed["runs"][0]["processing_ms"] == waiting[0]["processing_ms"]
        response = await client.post(f"/api/runs/{adk['id']}/answer", json={"answer": "지난 7일"})
        assert response.status_code == 202, response.text
        duplicate = await client.post(f"/api/runs/{adk['id']}/answer", json={"answer": "중복 응답"})
        assert duplicate.status_code == 409
        good = await settle(client, adk["id"], "completed")
        assert "지난 7일" in good["report"] and good["sources"][0]["url"] == "https://example.org/evidence"
        assert good["search_calls"] == 1 and good["usage"]["total"] == 40
        assert (await client.get(f"/api/runs/{lg['id']}")).json()["status"] == "waiting"
        assert (await client.post(f"/api/runs/{lg['id']}/answer", json={"answer": "검색 오류"})).status_code == 202
        failed = await settle(client, lg["id"], "failed")
        assert "한도" in failed["error"] and "secret" not in str(failed)
        assert failed["search_calls"] == 1 and failed["sources"] == [] and failed["report"] is None
        assert (await client.get(f"/api/runs/{adk['id']}")).json()["report"] == good["report"]
        lg_records = await records(client, lg["id"])
        assert any(item["type"] == "tool_failed" for item in lg_records)
        assert not any(item["type"] == "tool_completed" for item in lg_records)
        assert providers.queries == ["지난 7일", "검색 오류"]
        assert not any(call[1] == "final_report" and call[0] == "langgraph" for call in providers.calls)
        retry = await client.post(f"/api/runs/{lg['id']}/retry")
        assert retry.status_code == 202 and retry.json()["retry_of"] == lg["id"]
        await settle(client, retry.json()["id"], "waiting")
    async with instance(db, providers) as (client, _):
        refreshed = (await client.get(f"/api/conversations/{conversation}")).json()
        assert refreshed["runs"][0]["report"] == good["report"]
        assert refreshed["runs"][0]["sources"] == good["sources"]
        retry_id = retry.json()["id"]
        assert (await client.post(f"/api/runs/{retry_id}/answer", json={"answer": "지난 7일"})).status_code == 202
        resumed = await settle(client, retry_id, "completed")
        assert resumed["sources"] == good["sources"]
        assert resumed["report"] == good["report"]
        events = await records(client, retry_id)
        sequence = [(item["type"], item["node"]) for item in events]
        assert sequence.count(("stage_started", "questions")) == 1
        assert sequence.index(("stage_waiting", "planner_agent")) < sequence.index(("stage_started", "await_answer"))
        assert sequence.index(("stage_completed", "planner_agent")) < sequence.index(("stage_started", "research_agent"))
        assert sequence.index(("stage_completed", "research_agent")) < sequence.index(("stage_started", "writer"))


@pytest.mark.parametrize("mode", ["adk", "langgraph"])
async def test_clear_questions_use_real_graph_and_observed_trace(tmp_path, mode):
    providers = Providers()
    async with instance(tmp_path / "one.sqlite3", providers) as (client, app):
        conversation, (run,) = await create(client, mode, "공개 연구 결과 조사")
        finished = await settle(client, run["id"], "completed")
        structure = (await client.get(f"/api/graphs/{mode}")).json()
        nodes = {item["id"] for item in structure["nodes"]}
        engine = app.state.manager.engines[mode]
        if mode == "adk":
            assert nodes == {engine.root.name, *(node.name for node in engine.root.sub_agents),
                             *(child.name for node in engine.root.sub_agents for child in node.sub_agents)}
            assert "digraph" in structure["dot"] and any(edge["kind"] == "hierarchy" for edge in structure["edges"])
        else:
            actual = engine.graph.get_graph()
            assert set(actual.nodes) == {"__start__", "planner_agent", "research_agent", "writer", "__end__"}
            assert {item["id"] for item in structure["nodes"] if not item["parent"]} == set(actual.nodes)
            child_graphs = dict(engine.graph.get_subgraphs())
            assert set(child_graphs) == {"planner_agent", "research_agent"}
            visible_edges = {(e.source, e.target, e.conditional) for e in actual.edges}
            hierarchy = set()
            for role, subgraph in child_graphs.items():
                child = subgraph.get_graph()
                visible = set(child.nodes) - {START, END}
                assert {item["id"] for item in structure["nodes"] if item["parent"] == role} == visible
                hierarchy.update((role, node) for node in visible)
                visible_edges.update((edge.source, edge.target, edge.conditional) for edge in child.edges
                                     if edge.source in visible and edge.target in visible)
            assert {(e["source"], e["target"]) for e in structure["edges"] if e["kind"] == "hierarchy"} == hierarchy
            assert {(e["source"], e["target"], e["kind"] == "conditional") for e in structure["edges"]
                    if e["kind"] != "hierarchy"} == visible_edges
        events = await records(client, run["id"])
        assert events[0]["type"] == "run_started" and events[-1]["type"] == "run_completed"
        assert {item["node"] for item in events if item["node"]} <= nodes
        assert all(item["conversation_id"] == conversation and item["engine"] == mode for item in events)
        names = [item["type"] for item in events]
        assert names.index("tool_started") < names.index("tool_completed") < names.index("run_completed")
        assert names.count("tool_started") == finished["search_calls"]
        follow = await client.post(f"/api/conversations/{conversation}/runs", json={"question": "빈 자료"})
        result = await settle(client, follow.json()[0]["id"], "completed")
        assert result["sources"] == []
        assert next(call[2]["history"] for call in reversed(providers.calls) if call[1] == "clarifying_questions")


async def test_resume_existing_flat_graph_checkpoint(tmp_path):
    path = tmp_path / "workspace.sqlite3"
    providers = Providers()
    questions = [{"question": "언제부터 볼까요?", "options": [
        {"id": "a", "text": "7일"}, {"id": "b", "text": "30일"},
    ], "rationale": "기간을 정합니다."}]

    async with instance(path, providers) as (_, app):
        manager = app.state.manager
        engine = manager.engines["langgraph"]
        conversation = manager.store.create("langgraph")
        run = manager.store.start(conversation["id"], "최근 공개 자료", None, manager.settings.model)[0]
        config = {"configurable": {"thread_id": f'langgraph:{conversation["id"]}:{run["id"]}'}}
        old = StateGraph(ResearchState)

        def questions_node(state):
            return {"clarifying_questions": {"questions": questions}}

        def wait_node(state):
            interrupt(state["clarifying_questions"]["questions"])
            return {}

        old.add_node("questions", questions_node)
        old.add_node("await_answer", wait_node)
        old.add_edge(START, "questions")
        old.add_edge("questions", "await_answer")
        old.add_edge("await_answer", END)
        result = await old.compile(checkpointer=engine.checkpointer).ainvoke({
            "request": run["question"], "history": [], "answer": None, "now": run["created_at"],
        }, config, durability="sync")
        assert result["__interrupt__"][0].value == questions
        manager.store.finish(run, "waiting", "clarification_required", {"questions": questions}, 21, "await_answer")

    async with instance(path, providers) as (client, _):
        assert (await client.post(f"/api/runs/{run['id']}/answer", json={"answer": "지난 30일"})).status_code == 202
        completed = await settle(client, run["id"], "completed")
        assert "지난 30일" in completed["report"]
        assert providers.queries == ["지난 30일"]
        assert not any(call[1] == "clarifying_questions" for call in providers.calls)


async def test_missing_keys_and_recovery(tmp_path):
    path = tmp_path / "workspace.sqlite3"
    providers = Providers()
    async with instance(path, providers, keys=False) as (client, app):
        health = (await client.get("/api/health")).json()
        assert health["status"] == "ok" and health["missing"] == ["GOOGLE_API_KEY", "TAVILY_API_KEY"]
        conversation = (await client.post("/api/conversations", json={"mode": "adk"})).json()
        response = await client.post(f"/api/conversations/{conversation['id']}/runs", json={"question": "테스트"})
        assert response.status_code == 503
        # Simulates the DB left by an abrupt stop after accepting a run.
        run = app.state.manager.store.start(conversation["id"], "테스트", None, health["model"])[0]
    async with instance(path, providers) as (client, _):
        result = await settle(client, run["id"], "interrupted")
        assert result["report"] is None
        assert [event["type"] for event in await records(client, run["id"])] == ["run_interrupted"]


async def test_both_engines_serialize_same_request_through_gemini_sdk(tmp_path):
    requests = []

    def model_endpoint(request):
        assert request.headers["x-goog-api-key"] == "gemini-qa-secret"
        assert request.url.path.endswith("/models/gemini-3.5-flash-lite:generateContent")
        requests.append(json.loads(request.content))
        questions = {"questions": [{
            "question": "어떤 기간을 조사할까요?",
            "options": [{"id": "a", "text": "7일"}, {"id": "b", "text": "30일"}],
            "rationale": "기간을 확인합니다.",
        }]}
        return httpx.Response(200, json={
            "candidates": [{"content": {"role": "model", "parts": [{"text": json.dumps(questions)}]},
                            "finishReason": "STOP"}],
            "usageMetadata": {"promptTokenCount": 5, "candidatesTokenCount": 3, "totalTokenCount": 8},
        })

    providers = Providers()
    settings = Settings(tmp_path / "sdk.sqlite3", google_key="gemini-qa-secret", tavily_key="tavily-qa-secret")
    async with httpx.AsyncClient(transport=httpx.MockTransport(model_endpoint)) as network:
        gemini = genai.Client(api_key=settings.google_key, vertexai=False,
                              http_options=types.HttpOptions(httpx_async_client=network))
        try:
            app = create_app(settings, gemini_fixture=gemini, search_transport=providers.tavily)
            async with app.router.lifespan_context(app):
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                    await sign_in(client, app)
                    _, runs = await create(client, "compare", "최근 공개 자료 조사")
                    for run in runs:
                        await settle(client, run["id"], "waiting")
        finally:
            await gemini.aio.aclose()
            gemini.close()
    assert len(requests) == 2 and providers.queries == []
    first, second = requests
    assert first["contents"] == second["contents"]
    assert first["systemInstruction"]["parts"] == second["systemInstruction"]["parts"]
    for field in ("temperature", "maxOutputTokens", "responseMimeType"):
        assert first["generationConfig"][field] == second["generationConfig"][field]


async def test_delete_comparison_conversation_removes_both_engines_and_keeps_other_history(tmp_path):
    path = tmp_path / "workspace.sqlite3"
    providers = Providers()
    async with instance(path, providers) as (client, app):
        kept = (await client.post("/api/conversations", json={"mode": "adk"})).json()
        conversation, (adk, lg) = await create(client, "compare", "최근 기술 자료")
        for run in (adk, lg):
            await settle(client, run["id"], "waiting")
        assert (await client.post(f"/api/runs/{adk['id']}/answer", json={"answer": "지난 7일"})).status_code == 202
        await settle(client, adk["id"], "completed")
        manager = app.state.manager
        adk_engine = manager.engines["adk"]
        langgraph = manager.engines["langgraph"]
        session = {"app_name": APP_NAME, **adk_engine.session_ids(adk)}
        thread = {"configurable": {"thread_id": langgraph.thread_id(lg)}}
        assert await adk_engine.sessions.get_session(**session)
        assert await langgraph.checkpointer.aget_tuple(thread)

        assert (await client.delete(f"/api/conversations/{conversation}")).status_code == 204
        assert (await client.delete(f"/api/conversations/{conversation}")).status_code == 204
        assert (await client.get(f"/api/conversations/{conversation}")).status_code == 404
        assert (await client.post(f"/api/runs/{lg['id']}/answer", json={"answer": "지난 7일"})).status_code == 404
        for run in (adk, lg):
            assert (await client.get(f"/api/runs/{run['id']}")).status_code == 404
            assert (await client.get(f"/api/runs/{run['id']}/events")).status_code == 404
        assert manager.store.events(column="conversation_id", identifier=conversation) == []
        assert manager.store.pending_run_deletions() == []
        assert await adk_engine.sessions.get_session(**session) is None
        assert [checkpoint async for checkpoint in langgraph.checkpointer.alist(thread)] == []

    async with instance(path, providers) as (client, _):
        assert [item["id"] for item in (await client.get("/api/conversations")).json()] == [kept["id"]]


async def test_delete_running_conversation_cancels_tavily_request(tmp_path):
    started = asyncio.Event()
    cancelled = asyncio.Event()

    async def search(_):
        started.set()
        try:
            await asyncio.Future()
        finally:
            cancelled.set()

    providers = Providers()
    providers.tavily = httpx.MockTransport(search)
    async with instance(tmp_path / "active.sqlite3", providers) as (client, app):
        conversation, (run,) = await create(client, "langgraph", "공개 연구 결과 조사")
        await asyncio.wait_for(started.wait(), timeout=8)
        assert (await client.delete(f"/api/conversations/{conversation}")).status_code == 204
        assert cancelled.is_set()
        manager = app.state.manager
        graph = manager.engines["langgraph"]
        thread = {"configurable": {"thread_id": graph.thread_id(run)}}
        assert run["id"] not in manager.tasks
        assert await graph.checkpointer.aget_tuple(thread) is None
        assert manager.store.events(column="conversation_id", identifier=conversation) == []


async def test_engine_cleanup_retries_on_restart(tmp_path, monkeypatch):
    path = tmp_path / "workspace.sqlite3"
    providers = Providers()

    async def engine_unavailable(_):
        raise RuntimeError("simulated storage failure")

    async with instance(path, providers) as (client, app):
        conversation, (run,) = await create(client, "langgraph", "최근 공개 자료")
        await settle(client, run["id"], "waiting")
        manager = app.state.manager
        graph = manager.engines["langgraph"]
        thread = {"configurable": {"thread_id": graph.thread_id(run)}}
        monkeypatch.setattr(graph, "delete_run", engine_unavailable)
        assert (await client.delete(f"/api/conversations/{conversation}")).status_code == 204
        assert (await client.get(f"/api/conversations/{conversation}")).status_code == 404
        assert [entry["id"] for entry in manager.store.pending_run_deletions()] == [run["id"]]
        assert await graph.checkpointer.aget_tuple(thread)

    async with instance(path, providers) as (_, app):
        manager = app.state.manager
        assert manager.store.pending_run_deletions() == []
        assert await manager.engines["langgraph"].checkpointer.aget_tuple(thread) is None
