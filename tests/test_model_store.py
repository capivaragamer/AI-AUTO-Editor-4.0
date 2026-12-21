import hashlib
import threading
from pathlib import Path

import pytest

from capivara_editor.analysis.model_store import (
    ModelArtifact, ModelDownloadCancelled, ModelDownloadError, ModelStore,
)


def test_model_store_downloads_and_verifies_local_artifact(tmp_path: Path) -> None:
    source = tmp_path / "source.bin"
    payload = b"model-weights" * 1024
    source.write_bytes(payload)
    artifact = ModelArtifact(
        "test-model", "audio/test.bin", source.as_uri(),
        sha256=hashlib.sha256(payload).hexdigest(), expected_size=len(payload),
    )
    store = ModelStore(tmp_path / "models")
    progress = []
    installed = store.download(artifact, on_progress=lambda done, total: progress.append((done, total)))
    assert installed.read_bytes() == payload
    assert store.is_installed(artifact)
    assert progress[-1] == (len(payload), len(payload))


def test_model_store_rejects_hash_mismatch_and_keeps_no_partial_file(tmp_path: Path) -> None:
    source = tmp_path / "bad.bin"
    source.write_bytes(b"incorrect")
    artifact = ModelArtifact("bad-model", "bad.bin", source.as_uri(), sha256="0" * 64)
    store = ModelStore(tmp_path / "models")
    with pytest.raises(ModelDownloadError, match="SHA-256 incorreto"):
        store.download(artifact)
    assert not (tmp_path / "models" / "bad.bin").exists()
    assert not (tmp_path / "models" / "bad.bin.download").exists()


def test_model_store_cleans_partial_download_when_cancelled(tmp_path: Path) -> None:
    source = tmp_path / "large.bin"
    source.write_bytes(b"x" * 4096)
    artifact = ModelArtifact("cancelled", "large.bin", source.as_uri())
    cancel = threading.Event()
    cancel.set()
    store = ModelStore(tmp_path / "models")
    with pytest.raises(ModelDownloadCancelled):
        store.download(artifact, cancel_event=cancel)
    assert not (tmp_path / "models" / "large.bin.download").exists()


def test_model_artifact_rejects_path_traversal() -> None:
    with pytest.raises(ValueError, match="caminho"):
        ModelArtifact("bad", "../escape.pt", "https://example.invalid/model.pt")
