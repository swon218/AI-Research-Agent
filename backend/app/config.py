import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import dotenv_values

BACKEND = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class Settings:
    database: Path
    model: str = "gemini-3.5-flash-lite"
    google_key: str = ""
    tavily_key: str = ""
    origins: tuple[str, ...] = ("http://localhost:5173", "http://127.0.0.1:5173")
    timeout: float = 180
    auth_cookie_secure: bool = False

    @classmethod
    def load(cls):
        env = dotenv_values(BACKEND / ".env", interpolate=False) | dict(os.environ)
        defaults = cls(BACKEND / "data/workspace.sqlite3")

        def value(key: str, default="") -> str:
            return (env.get(key) or default).strip()

        return cls(
            database=(BACKEND / value("DATABASE_PATH", "data/workspace.sqlite3")).resolve(),
            model=value("GOOGLE_MODEL", defaults.model),
            google_key=value("GOOGLE_API_KEY"),
            tavily_key=value("TAVILY_API_KEY"),
            origins=tuple(origin.strip().rstrip("/") for origin in
                          value("ALLOWED_ORIGINS", ",".join(defaults.origins)).split(",") if origin.strip()),
            timeout=max(10, min(900, float(value("RUN_TIMEOUT_SECONDS", str(defaults.timeout))))),
            auth_cookie_secure=value("AUTH_COOKIE_SECURE", "false").lower() in ("1", "true"),
        )

    @property
    def missing(self) -> list[str]:
        return [
            name for name, key in (("GOOGLE_API_KEY", self.google_key), ("TAVILY_API_KEY", self.tavily_key))
            if not key
        ]

    def redact(self, data):
        if isinstance(data, str):
            for key in (self.google_key, self.tavily_key):
                if key:
                    data = data.replace(key, "[비공개]")
            return data
        if isinstance(data, list):
            return [self.redact(item) for item in data]
        if isinstance(data, dict):
            return {name: self.redact(item) for name, item in data.items()}
        return data
