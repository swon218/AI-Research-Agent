import asyncio
from urllib.parse import urlsplit

import httpx

from app.schemas import MAX_SEARCH_CALLS, SEARCH_RESULTS


class RunError(Exception):
    """An error message from the application which is safe to show to the user."""


def source_url(url: str) -> bool:
    try:
        parsed = urlsplit(url)
        return parsed.scheme in ("http", "https") and bool(parsed.hostname) and not parsed.username and not parsed.password
    except ValueError:
        return False


class TavilySearch:
    def __init__(self, client: httpx.AsyncClient, key: str):
        self.client = client
        self.key = key

    async def web_search(self, query: str) -> list[dict]:
        try:
            response = await self.client.post(
                "https://api.tavily.com/search",
                headers={"Authorization": f"Bearer {self.key}"},
                json={"query": query, "search_depth": "advanced", "max_results": SEARCH_RESULTS,
                      "auto_parameters": False, "include_answer": False, "include_raw_content": False},
            )
            response.raise_for_status()
            results = response.json()["results"]
            if not isinstance(results, list):
                raise ValueError
        except httpx.HTTPStatusError as error:
            code = error.response.status_code
            messages = {
                401: "Tavily 인증에 실패했습니다. TAVILY_API_KEY를 확인해 주세요.",
                403: "Tavily 접근이 거부되었습니다. 키 권한을 확인해 주세요.",
                429: "Tavily 요청 한도에 도달했습니다. 잠시 후 다시 시도해 주세요.",
                432: "Tavily 검색 크레딧이 부족합니다.",
            }
            raise RunError(messages.get(code, f"Tavily 검색 요청에 실패했습니다 (HTTP {code}).")) from None
        except (httpx.RequestError, KeyError, TypeError, ValueError):
            raise RunError("Tavily 검색 응답을 받지 못했거나 응답 형식이 올바르지 않습니다.") from None
        return [
            {"title": str(item.get("title") or item["url"])[:260], "url": item["url"],
             "snippet": str(item.get("content") or "")[:1000]}
            for item in results[:SEARCH_RESULTS]
            if isinstance(item, dict) and isinstance(item.get("url"), str)
            and len(item["url"]) <= 2048 and source_url(item["url"])
        ]


async def collect_sources(tool: TavilySearch, queries: list[str], trace, node: str) -> list[dict]:
    if not 1 <= len(queries) <= MAX_SEARCH_CALLS:
        raise RunError("검색어 수가 허용 범위를 벗어났습니다.")
    sources = {}
    for query in dict.fromkeys(queries):
        query = trace.redact(query)
        trace.emit("tool_started", node, {"query": query, "tool": "tavily_search"})
        try:
            results = trace.redact(await tool.web_search(query))
        except RunError as error:
            trace.emit("tool_failed", node, {"query": query, "error": str(error)})
            raise
        except Exception:
            trace.emit("tool_failed", node, {"query": query, "error": "검색 호출을 완료하지 못했습니다."})
            raise
        except asyncio.CancelledError:
            trace.emit("tool_failed", node, {"query": query, "error": "검색 호출이 중단되었습니다."})
            raise
        for source in results:
            sources.setdefault(source["url"], source)
        trace.emit("tool_completed", node, {
            "query": query, "result_count": len(results),
            "urls": [item["url"] for item in results], "sources": list(sources.values()),
        })
    return list(sources.values())
