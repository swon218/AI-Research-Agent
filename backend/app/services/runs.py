import asyncio
import logging

from fastapi import HTTPException
from google.genai.errors import APIError
from pydantic import ValidationError

from app.services.search import RunError
from app.services.trace import Trace

logger = logging.getLogger(__name__)


def safe_error(error):
    if isinstance(error, RunError):
        return str(error)
    if isinstance(error, TimeoutError):
        return "실행 시간이 제한을 넘었습니다. 조사 범위를 좁혀 다시 시도해 주세요."
    if isinstance(error, ValidationError):
        return "Gemini 응답 형식이 올바르지 않습니다. 다시 시도하거나 모델 설정을 확인해 주세요."
    if isinstance(error, APIError):
        mapping = {
            400: "Gemini가 요청을 처리하지 못했습니다. GOOGLE_API_KEY와 GOOGLE_MODEL 설정을 확인해 주세요.",
            401: "Gemini 인증에 실패했습니다. GOOGLE_API_KEY를 확인해 주세요.",
            403: "Gemini 접근이 거부되었습니다. 키와 모델 권한을 확인해 주세요.",
            404: "Gemini 모델을 찾을 수 없습니다. GOOGLE_MODEL을 확인해 주세요.",
            429: "Gemini 요청 한도에 도달했습니다. 잠시 후 다시 시도해 주세요.",
        }
        return mapping.get(error.code, f"Gemini 호출에서 오류가 발생했습니다 (HTTP {int(error.code)}).")
    return "실행을 완료하지 못했습니다. 잠시 후 다시 시도해 주세요."


class RunManager:
    def __init__(self, settings, store, engines):
        self.settings = settings
        self.store = store
        self.engines = engines
        self.tasks = {}
        self.deletion_lock = asyncio.Lock()

    def ensure_configured(self):
        if missing := self.settings.missing:
            raise HTTPException(503, "backend/.env에 다음 값을 설정하고 백엔드를 다시 시작해 주세요. " + ", ".join(missing))

    def schedule(self, run, *, resume=False):
        task = asyncio.create_task(self.execute(run, resume))
        self.tasks[run["id"]] = task

        def remove_task(completed):
            if self.tasks.get(run["id"]) is completed:
                del self.tasks[run["id"]]

        task.add_done_callback(remove_task)

    async def close(self):
        tasks = tuple(self.tasks.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def delete_conversation(self, identifier):
        run_ids = self.store.delete_conversation(identifier)
        tasks = [self.tasks[run_id] for run_id in run_ids if run_id in self.tasks]
        for task in tasks:
            if not task.cancelling():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await self.cleanup_deleted_runs()

    async def cleanup_deleted_runs(self):
        async with self.deletion_lock:
            for run in self.store.pending_run_deletions():
                # A concurrent request can enqueue a run while cancellation is still unwinding.
                task = self.tasks.get(run["id"])
                if task is not None and not task.done():
                    continue
                try:
                    await self.engines[run["engine"]].delete_run(run)
                except Exception as error:
                    logger.warning("Run cleanup %s (%s) will be retried: %s", run["id"], run["engine"], type(error).__name__)
                else:
                    self.store.finish_run_deletion(run["id"])

    async def execute(self, run, resume):
        trace = Trace(self.store, self.settings, run)
        trace.emit("run_resumed" if resume else "run_started", None, {"model": run["model"]})
        try:
            remaining = self.settings.timeout - run["processing_ms"] / 1000
            if remaining <= 0:
                raise TimeoutError
            async with asyncio.timeout(remaining):
                history = [] if resume else self.store.history(run)
                outcome = await self.engines[run["engine"]].execute(run, history, trace, resume)
            if outcome.get("questions"):
                self.store.finish(run, "waiting", "clarification_required",
                                  {"questions": trace.redact(outcome["questions"])}, trace.elapsed(), outcome["node"])
            elif isinstance(outcome.get("report"), str) and outcome["report"].strip():
                self.store.finish(run, "completed", "run_completed", {"report": trace.redact(outcome["report"])},
                                  trace.elapsed())
            else:
                raise RunError("최종 보고서가 비어 있습니다. 다시 시도해 주세요.")
        except asyncio.CancelledError:
            if not self.store.conversation_exists(run["conversation_id"]):
                raise
            for node in reversed(list(trace.stages)):
                trace.end(node, "stage_interrupted")
            self.store.finish(run, "interrupted", "run_interrupted", {"error": "서버가 종료되어 실행이 중단되었습니다."},
                              trace.elapsed())
            raise
        except Exception as error:
            for node in reversed(list(trace.stages)):
                trace.end(node, "stage_failed")
            logger.warning("Run %s (%s) ended with %s", run["id"], run["engine"], type(error).__name__)
            self.store.finish(run, "failed", "run_failed", {"error": trace.redact(safe_error(error))}, trace.elapsed())
