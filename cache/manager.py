"""Armazenamento de cache do aplicativo.

O código-fonte deste pacote é intencionalmente versionado. Os arquivos gerados
ficam em AIAE_HOME/cache (fora da pasta do projeto) e podem ser removidos sem
afetar projetos, histórico, mídia original ou pesos dos modelos.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
import time
from pathlib import Path

from app import paths

KINDS = ("thumbs", "waveforms", "proxies", "analysis", "previews", "pcm", "strips", "text", "tmp")


class CacheManager:
    """Gerencia arquivos temporários e derivados, com diretório isolado por usuário.

    Args:
        root: diretório explícito para testes/uso avançado. No aplicativo normal,
              usa paths.cache_dir().
        max_gb: limite aproximado do cache persistente; temporários nunca são
                removidos enquanto estiverem sendo usados.
    """

    def __init__(self, root: str | Path | None = None, max_gb: float = 30.0) -> None:
        self.root = Path(root).expanduser() if root is not None else paths.cache_dir()
        self.max_gb = max(0.0, float(max_gb))
        self.root.mkdir(parents=True, exist_ok=True)
        self._tmp_root = self.dir("tmp")

    def dir(self, name: str) -> Path:
        """Retorna uma subpasta do cache; rejeita caminhos absolutos e '..'."""
        raw = str(name).replace("\\", "/").strip("/")
        parts = Path(raw).parts
        if not raw or Path(raw).is_absolute() or any(p in ("..", "") for p in parts):
            raise ValueError("Nome de pasta de cache inválido.")
        out = self.root.joinpath(*parts)
        out.mkdir(parents=True, exist_ok=True)
        return out

    @staticmethod
    def _key(value: str) -> str:
        value = str(value or "").strip()
        if not value:
            raise ValueError("Chave de cache vazia.")
        # Mantém fingerprints hex legíveis; normaliza qualquer identificador
        # externo para evitar separadores de caminho e colisões por traversal.
        if all(c.isalnum() or c in "-_." for c in value) and value not in (".", ".."):
            return value
        return hashlib.sha256(value.encode("utf-8", "surrogatepass")).hexdigest()

    def analysis(self, fingerprint: str) -> Path:
        return self.dir("analysis") / (self._key(fingerprint) + ".npz")

    def peaks(self, fingerprint: str) -> Path:
        return self.dir("waveforms") / (self._key(fingerprint) + ".npz")

    def pcm(self, fingerprint: str, sample_rate: int = 48000) -> Path:
        return self.dir("pcm") / f"{self._key(fingerprint)}_{int(sample_rate)}.s16le"

    def proxy(self, fingerprint: str, height: int = 540) -> Path:
        return self.dir("proxies") / f"{self._key(fingerprint)}_{int(height)}p.mp4"

    def thumb(self, fingerprint: str) -> Path:
        return self.dir("thumbs") / (self._key(fingerprint) + ".jpg")

    def strip_dir(self, fingerprint: str) -> Path:
        return self.dir("strips") / self._key(fingerprint)

    def text_image(self, key: str) -> Path:
        return self.dir("text") / (self._key(key) + ".png")

    def preview_audio(self, project_id: str) -> Path:
        return self.dir("previews") / f"{self._key(project_id)}_mix_initial.wav"

    @staticmethod
    def _folder_size(folder: Path) -> int:
        total = 0
        if not folder.exists():
            return total
        for item in folder.rglob("*"):
            try:
                if item.is_file():
                    total += item.stat().st_size
            except OSError:
                pass
        return total

    def sizes(self) -> dict[str, int]:
        return {kind: self._folder_size(self.root / kind) for kind in KINDS}

    def clear(self, kind: str | None = None) -> int:
        """Apaga somente caches derivados. Temporários recentes são preservados para não interromper tarefas."""
        targets = KINDS if kind is None else (kind,)
        if any(k not in KINDS for k in targets):
            raise ValueError(f"Tipo de cache inválido: {kind}")
        freed = 0
        for name in targets:
            folder = self.root / name
            if name == "tmp":
                # Apenas sobras antigas: um render/análise ativo pode estar usando outra pasta.
                before = self._folder_size(folder)
                self.cleanup_tmp(older_than_s=24 * 3600)
                freed += max(0, before - self._folder_size(folder))
                continue
            freed += self._folder_size(folder)
            if folder.exists():
                shutil.rmtree(folder, ignore_errors=True)
            folder.mkdir(parents=True, exist_ok=True)
        return freed

    def tmp_dir(self) -> Path:
        """Cria uma pasta exclusiva para uma tarefa; quem a criou deve removê-la."""
        self._tmp_root.mkdir(parents=True, exist_ok=True)
        return Path(tempfile.mkdtemp(prefix="aae_", dir=self._tmp_root))

    def cleanup_tmp(self, older_than_s: float = 24 * 3600) -> int:
        """Remove apenas temporários abandonados; nunca toca no cache persistente."""
        root = self._tmp_root
        if not root.exists():
            return 0
        now = time.time()
        removed = 0
        for item in root.iterdir():
            try:
                if now - item.stat().st_mtime < max(0.0, older_than_s):
                    continue
                if item.is_dir():
                    shutil.rmtree(item, ignore_errors=True)
                else:
                    item.unlink(missing_ok=True)
                removed += 1
            except OSError:
                continue
        return removed

    def size_bytes(self) -> int:
        total = 0
        if not self.root.exists():
            return total
        for p in self.root.rglob("*"):
            try:
                if p.is_file():
                    total += p.stat().st_size
            except OSError:
                pass
        return total

    def cleanup(self) -> int:
        """Aplica limite LRU ao cache persistente, preservando a pasta tmp ativa."""
        if self.max_gb <= 0:
            return 0
        limit = int(self.max_gb * (1024 ** 3))
        files: list[tuple[float, int, Path]] = []
        total = 0
        for p in self.root.rglob("*"):
            try:
                if not p.is_file() or self._tmp_root in p.parents:
                    continue
                st = p.stat()
                total += st.st_size
                files.append((st.st_atime, st.st_size, p))
            except OSError:
                continue
        if total <= limit:
            return 0
        removed = 0
        for _, size, p in sorted(files):
            if total <= limit:
                break
            try:
                p.unlink(missing_ok=True)
                total -= size
                removed += 1
            except OSError:
                continue
        return removed
