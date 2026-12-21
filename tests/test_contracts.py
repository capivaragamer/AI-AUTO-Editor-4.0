from pathlib import Path

import pytest

from capivara_editor.core.contracts import MediaAsset, MediaKind


def test_media_asset_accepts_valid_video() -> None:
    asset = MediaAsset("asset-1", Path("gameplay.mp4"), MediaKind.VIDEO, 12.5, 1920, 1080, 60.0)
    assert asset.kind is MediaKind.VIDEO
    assert asset.duration_seconds == 12.5


def test_media_asset_rejects_negative_duration() -> None:
    with pytest.raises(ValueError, match="nao pode ser negativo"):
        MediaAsset("asset-1", Path("gameplay.mp4"), MediaKind.VIDEO, -1)


def test_media_asset_rejects_empty_id() -> None:
    with pytest.raises(ValueError, match="nao pode ser vazio"):
        MediaAsset(" ", Path("gameplay.mp4"), MediaKind.VIDEO)
