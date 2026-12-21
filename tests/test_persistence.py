from pathlib import Path

from capivara_editor.core.contracts import MediaAsset, MediaKind
from capivara_editor.core.project import Clip, Project, Track, TrackKind
from capivara_editor.persistence.sqlite_store import ProjectStore


def test_project_round_trip(tmp_path) -> None:
    clip = Clip("asset-1", 1.25, 5.75, 3.0)
    track = Track("Gameplay", TrackKind.VIDEO, (clip,))
    project = Project("Teste", (track,), frame_rate_num=30000, frame_rate_den=1001)
    store = ProjectStore(tmp_path / "projects.sqlite3")
    store.save(project)
    loaded = store.load(project.project_id)
    assert loaded == project
    assert store.list_projects() == [(project.project_id, "Teste")]


def test_load_latest_returns_most_recent_saved_project(tmp_path) -> None:
    store = ProjectStore(tmp_path / "projects.sqlite3")
    older = Project("A")
    newer = Project("B")
    store.save(older)
    store.save(newer)
    assert store.load_latest() == newer


def test_media_asset_round_trip(tmp_path) -> None:
    store = ProjectStore(tmp_path / "projects.sqlite3")
    asset = MediaAsset("fingerprint", Path("C:/videos/gameplay.mp4"), MediaKind.VIDEO, 15.0, 1920, 1080, 60.0, True)
    store.save_asset(asset)
    assert store.list_assets() == (asset,)


def test_missing_project_is_explicit(tmp_path) -> None:
    store = ProjectStore(tmp_path / "projects.sqlite3")
    try:
        store.load("missing")
    except KeyError as exc:
        assert "nao encontrado" in str(exc)
    else:
        raise AssertionError("deveria falhar para projeto inexistente")
