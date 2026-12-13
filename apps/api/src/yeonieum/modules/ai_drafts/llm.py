"""Local Ollama client for Gemma 4. Ollama listens on 127.0.0.1 only; nothing leaves the PC."""

import json
import os
import time

import httpx

DEFAULT_URL = "http://127.0.0.1:11434"
DEFAULT_MODEL = "gemma4:e4b"


class GenerationError(RuntimeError):
    """A user-facing reason the worker could not produce a draft."""


class Canceled(Exception):
    pass


class OllamaClient:
    def __init__(self, base_url=None, model=None):
        self.base_url = (base_url or os.environ.get("YEONIEUM_OLLAMA_URL") or DEFAULT_URL).rstrip("/")
        self.model = model or os.environ.get("YEONIEUM_AI_MODEL") or DEFAULT_MODEL

    def status(self):
        try:
            response = httpx.get(f"{self.base_url}/api/tags", timeout=2)
            response.raise_for_status()
            names = {item.get("name", "") for item in response.json().get("models", [])}
        except (httpx.HTTPError, ValueError):
            return {"available": False, "model_ready": False}
        wanted = self.model if ":" in self.model else f"{self.model}:latest"
        return {"available": True, "model_ready": wanted in names}

    def generate(self, system, prompt, on_text, should_stop):
        payload = {
            "model": self.model,
            "stream": True,
            "keep_alive": "10m",
            "options": {"temperature": 0.3, "num_ctx": 16384},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
        }
        text, reported = [], 0.0
        timeout = httpx.Timeout(connect=3, read=300, write=10, pool=3)
        try:
            with httpx.stream("POST", f"{self.base_url}/api/chat", json=payload, timeout=timeout) as response:
                if response.status_code == 404:
                    raise GenerationError(
                        f"모델 {self.model}이 설치되어 있지 않습니다. PC에서 `ollama pull {self.model}`을 실행해 주세요."
                    )
                response.raise_for_status()
                for line in response.iter_lines():
                    if not line:
                        continue
                    part = json.loads(line)
                    if part.get("error"):
                        raise GenerationError(f"AI 모델 오류: {part['error'][:200]}")
                    text.append(part.get("message", {}).get("content", ""))
                    if time.monotonic() - reported > 0.5:
                        reported = time.monotonic()
                        if should_stop():
                            raise Canceled
                        on_text("".join(text))
                    if part.get("done"):
                        break
        except httpx.ConnectError as error:
            raise GenerationError(
                "AI 작업기(Ollama)에 연결하지 못했습니다. PC에서 Ollama가 실행 중인지 확인해 주세요."
            ) from error
        except httpx.TimeoutException as error:
            raise GenerationError(
                "AI 응답이 너무 오래 걸려 중단했습니다. 입력을 줄여 다시 시도해 주세요."
            ) from error
        except (httpx.HTTPError, ValueError) as error:
            raise GenerationError("AI 작업기 응답을 처리하지 못했습니다.") from error
        return "".join(text)
