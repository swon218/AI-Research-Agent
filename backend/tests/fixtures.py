import asyncio
import json
from types import SimpleNamespace

import httpx
from google.genai import types

from app.engines import shared


FIXTURE_USERNAME = "fixture-owner"
FIXTURE_PASSWORD = "fixture-only-research-password"


class Providers:
    def __init__(self, *, slow=0):
        self.gemini = SimpleNamespace(vertexai=False, aio=SimpleNamespace(models=self))
        self.tavily = httpx.MockTransport(self.search)
        self.queries = []
        self.calls = []
        self.slow = slow

    async def generate_content(self, *, model, contents, config):
        system = config.system_instruction
        if isinstance(system, types.Content):
            system = "\n".join(part.text for part in system.parts)
        if isinstance(system, list):
            system = "\n".join(item if isinstance(item, str) else item.text for item in system)
        instruction, payload = system.split("입력 자료(JSON): ", 1)
        data = json.loads(payload)
        step = next(step for step in (shared.QUESTIONS, shared.BRIEF, shared.QUERIES, shared.SYNTHESIS, shared.WRITER)
                    if instruction.startswith(step.instruction))
        engine = "adk" if isinstance(contents, list) else "langgraph"
        self.calls.append((engine, step.output, data, model))
        await asyncio.sleep(self.slow)
        if step == shared.QUESTIONS:
            clarify = "최근" in data["request"]
            question = {
                "question": "어떤 기간을 조사할까요?",
                "options": [{"id": "a", "text": "7일"}, {"id": "b", "text": "30일"}],
                "rationale": "기간에 따라 출처가 달라집니다.",
            }
            output = {"questions": [question] if clarify else []}
        elif step == shared.BRIEF:
            output = {"title": "조사 보고서", "objective": data.get("answer") or data["request"], "scope": "서울 기준",
                      "key_questions": ["무엇이 바뀌었는가?"], "constraints": [], "expected_output": "보고서"}
        elif step == shared.QUERIES:
            output = {"queries": [data["research_brief"]["objective"]]}
        elif step == shared.SYNTHESIS:
            output = "예시 자료에서 확인한 결과입니다."
        else:
            purpose = data["research_brief"]["objective"]
            output = (f"# 조사 보고서\n\n{purpose}\n\n| 구분 | 내용 |\n| --- | --- |\n| 근거 | 예시 자료 |\n\n"
                      "[예시 출처](https://example.org/evidence)\n\n"
                      "<script>window.fixtureUnsafe = true</script>\n\n![외부 이미지](https://example.org/beacon.png)")
        raw = json.dumps(output, ensure_ascii=False) if isinstance(output, dict) else output
        return types.GenerateContentResponse(
            candidates=[types.Candidate(content=types.Content(role="model", parts=[types.Part(text=raw)]),
                                        finish_reason=types.FinishReason.STOP)],
            usage_metadata=types.GenerateContentResponseUsageMetadata(
                prompt_token_count=5, candidates_token_count=3, total_token_count=8,
            ),
        )

    async def search(self, request):
        payload = json.loads(request.content)
        assert request.headers["Authorization"].startswith("Bearer ")
        assert payload["max_results"] == 5 and payload["search_depth"] == "advanced"
        self.queries.append(payload["query"])
        await asyncio.sleep(self.slow)
        if "오류" in payload["query"]:
            return httpx.Response(429, json={"message": "internal tavily-qa-secret"})
        if "빈 자료" in payload["query"]:
            return httpx.Response(200, json={"results": []})
        return httpx.Response(200, json={"results": [
            {"url": "https://example.org/evidence", "title": "예시 출처", "content": "확인된 공개 자료입니다."},
            {"url": "javascript:alert(1)", "title": "위험한 URL", "content": ""},
        ]})
