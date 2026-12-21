from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Protocol

from capivara_editor.core.contracts import MediaAsset, MediaKind
from capivara_editor.media.probe import MediaProbe


class Probe(Protocol):
    def inspect(self, path: Path): ...


class MediaLibrary:
    """Imports local media, computes a content identity and rejects duplicate files."""

    VIDEO_SUFFIXES = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".m4v"}
    AUDIO_SUFFIXES = {".mp3", ".wav", ".flac", ".aac", ".m4a", ".ogg", ".opus"}

    def __init__(self, probe: Probe | None = None) -> None:
        self._probe = probe or MediaProbe()
        self._assets: dict[str, MediaAsset] = {}

    @staticmethod
    def _fingerprint(path: Path) -> str:
        digest = hashlib.blake2b(digest_size=20)
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()

    def import_file(self, path: Path) -> tuple[MediaAsset, bool]:
        resolved = Path(path).expanduser().resolve()
        suffix = resolved.suffix.lower()
        if suffix not in self.VIDEO_SUFFIXES | self.AUDIO_SUFFIXES:
            raise ValueError(f"formato ainda nao suportado: {suffix or '(sem extensao)'}")
        info = self._probe.inspect(resolved)
        if suffix in self.VIDEO_SUFFIXES and not info.has_video:
            raise ValueError("arquivo de video nao contem stream de video")
        if suffix in self.AUDIO_SUFFIXES and not info.has_audio:
            raise ValueError("arquivo de audio nao contem stream de audio")
        asset_id = self._fingerprint(resolved)
        existing = self._assets.get(asset_id)
        if existing is not None:
            return existing, False
        kind = MediaKind.VIDEO if suffix in self.VIDEO_SUFFIXES else MediaKind.AUDIO
        asset = MediaAsset(
            asset_id=asset_id, path=resolved, kind=kind,
            duration_seconds=info.duration_seconds,
            width=info.width, height=info.height, fps=info.fps,
            has_audio=info.has_audio,
        )
        self._assets[asset_id] = asset
        return asset, True

    def get(self, asset_id: str) -> MediaAsset:
        return self._assets[asset_id]

    def all(self) -> tuple[MediaAsset, ...]:
        return tuple(sorted(self._assets.values(), key=lambda asset: asset.path.name.casefold()))
