"""Cliente mínimo do Ollama (IA local). Só biblioteca padrão: sem dependências extras."""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from typing import Callable

from app.tasks import CancelToken


class OllamaError(Exception):
    pass


class OllamaClient:
    def __init__(self, url: str = "http://127.0.0.1:11434", model: str = "qwen2.5:7b", timeout: float = 180.0) -> None:
        self.url = url.rstrip("/")
        self.model = model
        self.timeout = timeout

    def _req(self, path: str, payload: dict | None = None, timeout: float | None = None, stream: bool = False,
             token: CancelToken | None = None):
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        req = urllib.request.Request(self.url + path, data=data, headers={"Content-Type": "application/json"},
                                     method="POST" if payload is not None else "GET")
        try:
            resp = urllib.request.urlopen(req, timeout=timeout or self.timeout)
        except (urllib.error.URLError, OSError, ValueError) as exc:
            raise OllamaError(f"Ollama indisponível em {self.url}: {exc}") from exc
        if token:
            token.on_cancel(resp.close)
        if stream:
            return resp
        try:
            raw = resp.read()
            if token:
                token.check()
            data = json.loads(raw.decode("utf-8") or "{}")
            if not isinstance(data, dict):
                raise OllamaError("Ollama retornou uma resposta JSON que não é um objeto.")
            return data
        except (UnicodeDecodeError, json.JSONDecodeError, OSError, ValueError) as exc:
            if token and token.cancelled:
                token.check()
            raise OllamaError(f"Resposta inválida ou interrompida do Ollama: {exc}") from exc
        finally:
            resp.close()

    # ---------------------------------------------------------------- status
    def available(self) -> bool:
        try:
            self._req("/api/tags", timeout=1.5)
            return True
        except OllamaError:
            return False

    def installed_models(self) -> list[dict]:
        try:
            return self._req("/api/tags", timeout=4).get("models", [])
        except OllamaError:
            return []

    def has_model(self, name: str | None = None) -> bool:
        name = name or self.model
        base = name.split(":")[0]
        for m in self.installed_models():
            n = m.get("name", "")
            if n == name or (":" not in name and n.split(":")[0] == base):
                return True
        return False

    # ---------------------------------------------------------------- uso
    def generate_json(self, prompt: str, system: str = "", keep_alive: str = "3m", num_ctx: int = 4096,
                      token: CancelToken | None = None) -> dict | None:
        if token:
            token.check()
        payload = {"model": self.model, "prompt": prompt, "system": system, "stream": False, "format": "json",
                   "keep_alive": keep_alive, "options": {"temperature": 0.2, "num_ctx": num_ctx}}
        out = self._req("/api/generate", payload, token=token)
        response = out.get("response", "")
        if not isinstance(response, str):
            raise OllamaError("Ollama retornou o campo 'response' em formato inválido.")
        return extract_json(response)

    def unload(self) -> None:
        """Libera a VRAM (keep_alive=0) para o Whisper/exportação."""
        try:
            self._req("/api/generate", {"model": self.model, "prompt": "", "keep_alive": 0}, timeout=5)
        except OllamaError:
            pass

    def pull(self, name: str, on_progress: Callable[[float, str], None] | None = None, token: CancelToken | None = None) -> None:
        resp = self._req("/api/pull", {"name": name, "stream": True}, timeout=3600, stream=True, token=token)
        try:
            for raw in resp:
                if token:
                    token.check()
                try:
                    d = json.loads(raw.decode("utf-8"))
                except (UnicodeDecodeError, ValueError):
                    continue
                if not isinstance(d, dict):
                    continue
                if d.get("error"):
                    raise OllamaError(d["error"])
                if on_progress and d.get("total"):
                    on_progress(d.get("completed", 0) / d["total"], d.get("status", ""))
        except (OSError, ValueError) as exc:
            if token and token.cancelled:
                token.check()
            raise OllamaError(f"Download do modelo Ollama foi interrompido: {exc}") from exc
        finally:
            resp.close()


def extract_json(text: str) -> dict | None:
    """Pega o primeiro objeto JSON do texto (modelos às vezes cercam o JSON com comentários)."""
    text = (text or "").strip()
    if not text:
        return None
    try:
        v = json.loads(text)
        return v if isinstance(v, dict) else None
    except ValueError:
        pass
    m = re.search(r"\{.*\}", text, re.S)
    if m:
        try:
            v = json.loads(m.group(0))
            return v if isinstance(v, dict) else None
        except ValueError:
            return None
    return None
