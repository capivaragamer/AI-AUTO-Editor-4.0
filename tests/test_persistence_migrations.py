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
