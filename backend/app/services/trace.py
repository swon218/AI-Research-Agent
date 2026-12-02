from contextlib import asynccontextmanager
from time import monotonic


class Trace:
    def __init__(self, store, settings, run):
        self.store = store
        self.settings = settings
        self.run = run
        self.start_time = monotonic()
        self.stages = {}

    def elapsed(self):
        return self.run["processing_ms"] + round((monotonic() - self.start_time) * 1000)

    def redact(self, data):
        return self.settings.redact(data)

    def emit(self, kind, node, data=None):
        self.store.emit(self.run, kind, node, self.redact(data or {}), self.elapsed())

    def start(self, node):
        self.stages[node] = monotonic()
        self.emit("stage_started", node)

    def end(self, node, event="stage_completed"):
        elapsed = round((monotonic() - self.stages.pop(node)) * 1000)
        self.emit(event, node, {"duration_ms": elapsed})

    @asynccontextmanager
    async def stage(self, node):
        self.start(node)
        try:
            yield
        except Exception:
            self.end(node, "stage_failed")
            raise
        else:
            self.end(node)

    def record_usage(self, node, usage):
        if usage is None:
            return
        data = {}
        for label, field in (("input", "prompt_token_count"), ("output", "candidates_token_count"),
                             ("total", "total_token_count")):
            count = getattr(usage, field, None)
            if count is not None:
                data[label] = count
        if data:
            self.emit("model_usage", node, data)
