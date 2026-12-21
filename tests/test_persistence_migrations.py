import sqlite3

from capivara_editor.persistence.sqlite_store import ProjectStore


def test_store_migrates_existing_media_table_without_audio_flag(tmp_path) -> None:
    database = tmp_path / "legacy.sqlite3"
    with sqlite3.connect(database) as connection:
        connection.execute(
            "CREATE TABLE media_assets (asset_id TEXT PRIMARY KEY, path TEXT NOT NULL, "
            "kind TEXT NOT NULL, duration REAL, width INTEGER, height INTEGER, fps REAL)"
        )
        connection.execute(
            "INSERT INTO media_assets VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("legacy", "C:/old/gameplay.mp4", "video", 12.0, 1920, 1080, 60.0),
        )
    store = ProjectStore(database)
    asset = store.list_assets()[0]
    assert asset.asset_id == "legacy"
    assert asset.has_audio is False

from capivara_editor.core.project import Project, Track, TrackKind


def test_store_keeps_loading_projects_saved_with_schema_v2(tmp_path) -> None:
    database = tmp_path / "schema-v2.sqlite3"
    store = ProjectStore(database)
    project = Project("Projeto legado", (Track("Video", TrackKind.VIDEO),))
    store.save(project)
    with sqlite3.connect(database) as connection:
        connection.execute(
            "UPDATE projects SET schema_version=2 WHERE project_id=?",
            (project.project_id,),
        )
    reopened = ProjectStore(database)
    assert reopened.load(project.project_id) == project
