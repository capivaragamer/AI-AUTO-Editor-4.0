from __future__ import annotations

import hashlib
import os
import threading
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable


class ModelDownloadError(RuntimeError):
    pass


class ModelDownloadCancelled(ModelDownloadError):
    pass


@dataclass(frozen=True, slots=True)
class ModelArtifact:
    model_id: str
    relative_path: str
    url: str
    sha256: str | None = None
    expected_size: int | None = None
    minimum_vram_mb: int = 0

    def __post_init__(self) -> None:
        path = Path(self.relative_path)
        if not self.model_id.strip() or path.is_absolute() or ".." in path.parts:
            raise ValueError("identificador/caminho de modelo invalido")
        if not self.url.startswith(("https://", "http://", "file://")):
            raise ValueError("URL de modelo invalida")
        if self.sha256 is not None and (
            len(self.sha256) != 64 or any(c not in "0123456789abcdefABCDEF" for c in self.sha256)
        ):
            raise ValueError("SHA-256 invalido")
        if self.expected_size is not None and self.expected_size <= 0:
            raise ValueError("expected_size deve ser positivo")


class ModelStore:
    """Downloads model artifacts to local storage with optional size/hash verification."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root).expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def path_for(self, artifact: ModelArtifact) -> Path:
        path = (self.root / artifact.relative_path).resolve()
        if self.root not in path.parents:
            raise ModelDownloadError("caminho do modelo saiu da pasta de modelos")
        return path

    @staticmethod
    def _sha256(path: Path) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()

    def is_installed(self, artifact: ModelArtifact) -> bool:
        path = self.path_for(artifact)
        if not path.is_file():
            return False
        if artifact.expected_size is not None and path.stat().st_size != artifact.expected_size:
            return False
        return artifact.sha256 is None or self._sha256(path) == artifact.sha256.lower()

    def download(
        self,
        artifact: ModelArtifact,
        cancel_event: threading.Event | None = None,
        on_progress: Callable[[int, int | None], None] | None = None,
    ) -> Path:
        destination = self.path_for(artifact)
        if self.is_installed(artifact):
            return destination
        destination.parent.mkdir(parents=True, exist_ok=True)
        partial = destination.with_name(destination.name + ".download")
        partial.unlink(missing_ok=True)
        request = urllib.request.Request(
            artifact.url, headers={"User-Agent": "Capivara-Auto-Editor/5.0"},
        )
        digest = hashlib.sha256()
        downloaded = 0
        try:
            with urllib.request.urlopen(request, timeout=60) as response, partial.open("wb") as output:
                header_size = response.headers.get("Content-Length")
                total = int(header_size) if header_size and header_size.isdigit() else artifact.expected_size
                while True:
                    if cancel_event is not None and cancel_event.is_set():
                        raise ModelDownloadCancelled("download do modelo cancelado")
                    chunk = response.read(1024 * 1024)
                    if not chunk:
                        break
                    output.write(chunk)
                    digest.update(chunk)
                    downloaded += len(chunk)
                    if on_progress:
                        on_progress(downloaded, total)
                output.flush()
                os.fsync(output.fileno())
            if downloaded <= 0:
                raise ModelDownloadError("download retornou arquivo vazio")
            if artifact.expected_size is not None and downloaded != artifact.expected_size:
                raise ModelDownloadError(
                    f"tamanho incorreto: {downloaded} bytes; esperado {artifact.expected_size}"
                )
            actual_hash = digest.hexdigest()
            if artifact.sha256 is not None and actual_hash != artifact.sha256.lower():
                raise ModelDownloadError(
                    f"SHA-256 incorreto para {artifact.model_id}: {actual_hash}"
                )
            os.replace(partial, destination)
            return destination
        except ModelDownloadCancelled:
            partial.unlink(missing_ok=True)
            raise
        except Exception as exc:
            partial.unlink(missing_ok=True)
            if isinstance(exc, ModelDownloadError):
                raise
            raise ModelDownloadError(f"falha ao baixar {artifact.model_id}: {exc}") from exc


BEATS_AS2M_CPT1 = ModelArtifact(
    model_id="beats-audioset-as2m-cpt1",
    relative_path="audio/BEATs_iter3_plus_AS2M_finetuned_on_AS2M_cpt1.pt",
    url="https://1drv.ms/u/s!AqeByhGUtINrgcpoZecQbiXeaUjN8A?e=DasbeC&download=1",
    sha256="7f9362028ac6e5c049e8dc314d87e90e4f82a15a8e472deb56af55d7f9b34d6a",
    expected_size=363145291,
    minimum_vram_mb=1800,
)
