"""Cliente mínimo do Ollama (IA local). Só biblioteca padrão: sem dependências extras."""
from __future__ import annotations

import base64
import json
import re
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable

from app.tasks import CancelToken


class OllamaError(Exception):
    pass


class OllamaClient:
    def __init__(self, url: str = "http://127.0.0.1:11434", model: str = "qwen2.5:7b", timeout: float = 180.0) -> None:
        self.url = url.rstrip("/")
        self.model = model
        self.timeout = timeout

    def _req(self, path: str, payload: dict | None = None, timeout: float | None = None, stream: bool = False):
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        req = urllib.request.Request(self.url + path, data=data, headers={"Content-Type": "application/json"},
                                     method="POST" if payload is not None else "GET")
        try:
            resp = urllib.request.urlopen(req, timeout=timeout or self.timeout)
        except (urllib.error.URLError, OSError, ValueError) as exc:
            raise OllamaError(f"Ollama indisponível em {self.url}: {exc}") from exc
        return resp if stream else json.loads(resp.read().decode("utf-8") or "{}")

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
                     images: list[str] | None = None) -> dict | None:
        """Gera JSON localmente; images recebe imagens em base64 para modelos visão-linguagem."""
        payload = {"model": self.model, "prompt": prompt, "system": system, "stream": False, "format": "json",
                   "keep_alive": keep_alive, "options": {"temperature": 0.2, "num_ctx": num_ctx}}
        if images:
            payload["images"] = images
        out = self._req("/api/generate", payload)
        return extract_json(out.get("response", ""))

    def generate_json_with_images(self, prompt: str, image_paths: list[str | Path], system: str = "",
                                  keep_alive: str = "3m", num_ctx: int = 4096) -> dict | None:
        """Envia imagens locais ao endpoint Ollama sem rede externa nem dependência adicional."""
        encoded: list[str] = []
        for path in image_paths:
            p = Path(path)
            if not p.is_file():
                raise OllamaError(f"Imagem para análise não encontrada: {p}")
            encoded.append(base64.b64encode(p.read_bytes()).decode("ascii"))
        return self.generate_json(prompt, system, keep_alive, num_ctx, images=encoded)

    def unload(self) -> None:
        """Libera a VRAM apenas se este modelo já estiver carregado no Ollama."""
        try:
            running = self._req("/api/ps", timeout=2).get("models", [])
            names = [str(item.get("name", item.get("model", ""))) for item in running]
            if not any(name == self.model or name.startswith(self.model + ":") or self.model in name for name in names):
                return
            self._req("/api/generate", {"model": self.model, "prompt": "", "keep_alive": 0}, timeout=5)
        except OllamaError:
            pass

    def pull(self, name: str, on_progress: Callable[[float, str], None] | None = None, token: CancelToken | None = None) -> None:
        resp = self._req("/api/pull", {"name": name, "stream": True}, timeout=3600, stream=True)
        try:
            for raw in resp:
                if token:
                    token.check()
                try:
                    d = json.loads(raw.decode("utf-8"))
                except ValueError:
                    continue
                if d.get("error"):
                    raise OllamaError(d["error"])
                if on_progress and d.get("total"):
                    on_progress(d.get("completed", 0) / d["total"], d.get("status", ""))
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
