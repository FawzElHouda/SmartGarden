"""Small, dependency-free client for a local Ollama chat model."""

from __future__ import annotations

import json
import os
from pathlib import Path
from urllib import error, request


class OllamaError(RuntimeError):
    """Raised when Ollama cannot return a valid structured response."""


def _enabled(value: str | None, default: bool = True) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def load_llm_env(path: Path) -> None:
    """Load GARDEN_LLM_* settings without overriding shell environment values."""
    if not path.is_file():
        return
    for raw_line in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip("\"'")
        if key.startswith("GARDEN_LLM_") and key:
            os.environ.setdefault(key, value)


class OllamaClient:
    """Call Ollama's local /api/chat endpoint and require JSON output."""

    def __init__(self) -> None:
        self.enabled = _enabled(os.environ.get("GARDEN_LLM_ENABLED"))
        self.base_url = os.environ.get("GARDEN_LLM_URL", "http://127.0.0.1:11434").rstrip("/")
        self.model = os.environ.get("GARDEN_LLM_MODEL", "llama3.2:1b").strip() or "llama3.2:1b"
        self.timeout_seconds = self._timeout(os.environ.get("GARDEN_LLM_TIMEOUT_SECONDS", "30"))

    @staticmethod
    def _timeout(value: str) -> float:
        try:
            timeout = float(value)
        except ValueError:
            return 30.0
        return min(180.0, max(2.0, timeout))

    def status(self) -> dict:
        return {
            "enabled": self.enabled,
            "provider": "Ollama local",
            "model": self.model,
            "url": self.base_url,
            "timeout_seconds": self.timeout_seconds,
        }

    def generate_json(self, system_prompt: str, user_data: dict, schema: dict) -> dict:
        if not self.enabled:
            raise OllamaError("LLM désactivé dans llm.env.")

        body = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": json.dumps(user_data, ensure_ascii=False)},
            ],
            "format": schema,
            "stream": False,
            "keep_alive": "5m",
            "options": {"temperature": 0, "num_predict": 96},
        }
        encoded = json.dumps(body, ensure_ascii=False).encode("utf-8")
        try:
            req = request.Request(
                f"{self.base_url}/api/chat",
                data=encoded,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
        except ValueError as exc:
            raise OllamaError(f"URL Ollama invalide : {self.base_url}") from exc
        try:
            with request.urlopen(req, timeout=self.timeout_seconds) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except error.HTTPError as exc:
            detail = exc.read(500).decode("utf-8", errors="replace").strip()
            raise OllamaError(f"Ollama HTTP {exc.code}: {detail or exc.reason}") from exc
        except (error.URLError, TimeoutError, OSError) as exc:
            detail = getattr(exc, "reason", exc)
            raise OllamaError(f"Ollama inaccessible sur {self.base_url} : {detail}") from exc
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise OllamaError("Ollama a renvoyé une réponse JSON invalide.") from exc

        try:
            content = payload["message"]["content"]
            result = json.loads(content)
        except (KeyError, TypeError, json.JSONDecodeError) as exc:
            raise OllamaError("Ollama n’a pas renvoyé la décision JSON demandée.") from exc
        if not isinstance(result, dict):
            raise OllamaError("La réponse JSON du modèle doit être un objet.")
        return result
