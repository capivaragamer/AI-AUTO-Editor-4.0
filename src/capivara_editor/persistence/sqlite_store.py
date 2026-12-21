from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

from capivara_editor.core.contracts import MediaAsset, MediaKind
from capivara_editor.core.project import Clip, Project, Track, TrackKind


class ProjectStore:
    """SQLite store for projects and imported local media; writes are transactional."""

    SCHEMA_VERSION = 3

    def __init__(self, database: Path) -> None:
        self.database = Path(database)
        self.database.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute(
                "CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
            )
            connection.execute(
                "CREATE TABLE IF NOT EXISTS projects (project_id TEXT PRIMARY KEY, name TEXT NOT NULL, payload TEXT NOT NULL, schema_version INTEGER NOT NULL, saved_at REAL NOT NULL DEFAULT 0)"
            )
            columns = {row[1] for row in connection.execute("PRAGMA table_info(projects)")}
            if "saved_at" not in columns:
                connection.execute("ALTER TABLE projects ADD COLUMN saved_at REAL NOT NULL DEFAULT 0")
            connection.execute(
                "CREATE TABLE IF NOT EXISTS media_assets (asset_id TEXT PRIMARY KEY, path TEXT NOT NULL, kind TEXT NOT NULL, duration REAL, width INTEGER, height INTEGER, fps REAL, has_audio INTEGER NOT NULL DEFAULT 0)"
            )
            asset_columns = {row[1] for row in connection.execute("PRAGMA table_info(media_assets)")}
            if "has_audio" not in asset_columns:
                connection.execute("ALTER TABLE media_assets ADD COLUMN has_audio INTEGER NOT NULL DEFAULT 0")
            connection.execute(
                "INSERT OR REPLACE INTO metadata(key, value) VALUES('schema_version', ?)",
                (str(self.SCHEMA_VERSION),),
            )

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database, timeout=15)
        connection.execute("PRAGMA foreign_keys=ON")
        return connection

    @staticmethod
    def _encode(project: Project) -> str:
        return json.dumps({
            "project_id": project.project_id,
            "name": project.name,
            "version": project.version,
            "frame_rate_num": project.frame_rate_num,
            "frame_rate_den": project.frame_rate_den,
            "tracks": [{
                "track_id": track.track_id, "name": track.name, "kind": track.kind.value,
                "muted": track.muted, "locked": track.locked,
                "clips": [{
                    "clip_id": clip.clip_id, "asset_id": clip.asset_id,
                    "source_in": clip.source_in, "source_out": clip.source_out,
                    "timeline_start": clip.timeline_start, "speed": clip.speed,
                    "muted": clip.muted,
                } for clip in track.clips],
            } for track in project.tracks],
        }, ensure_ascii=False, separators=(",", ":"))

    @staticmethod
    def _decode(payload: str) -> Project:
        data = json.loads(payload)
        tracks = tuple(
            Track(
                name=item["name"], kind=TrackKind(item["kind"]),
                track_id=item["track_id"], muted=item["muted"],
                locked=item["locked"], clips=tuple(Clip(**clip) for clip in item["clips"]),
            )
            for item in data["tracks"]
        )
        return Project(
            project_id=data["project_id"], name=data["name"], version=data["version"],
            frame_rate_num=data["frame_rate_num"], frame_rate_den=data["frame_rate_den"],
            tracks=tracks,
        )

    def save(self, project: Project) -> None:
        payload = self._encode(project)
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "INSERT INTO projects(project_id, name, payload, schema_version, saved_at) VALUES(?, ?, ?, ?, ?) "
                "ON CONFLICT(project_id) DO UPDATE SET name=excluded.name, payload=excluded.payload, "
                "schema_version=excluded.schema_version, saved_at=excluded.saved_at",
                (project.project_id, project.name, payload, self.SCHEMA_VERSION, time.time()),
            )

    def load(self, project_id: str) -> Project:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT payload, schema_version FROM projects WHERE project_id=?", (project_id,)
            ).fetchone()
        if row is None:
            raise KeyError(f"projeto nao encontrado: {project_id}")
        payload, schema_version = row
        if schema_version not in {1, 2, self.SCHEMA_VERSION}:
            raise RuntimeError(f"schema de projeto incompativel: {schema_version}")
        return self._decode(payload)

    def load_latest(self) -> Project | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT project_id FROM projects ORDER BY saved_at DESC, rowid DESC LIMIT 1"
            ).fetchone()
        return self.load(row[0]) if row else None

    def save_asset(self, asset: MediaAsset) -> None:
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "INSERT INTO media_assets(asset_id, path, kind, duration, width, height, fps, has_audio) "
                "VALUES(?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(asset_id) DO UPDATE SET "
                "path=excluded.path, kind=excluded.kind, duration=excluded.duration, "
                "width=excluded.width, height=excluded.height, fps=excluded.fps, has_audio=excluded.has_audio",
                (asset.asset_id, str(asset.path), asset.kind.value, asset.duration_seconds,
                 asset.width, asset.height, asset.fps, int(asset.has_audio)),
            )

    def list_assets(self) -> tuple[MediaAsset, ...]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT asset_id, path, kind, duration, width, height, fps, has_audio "
                "FROM media_assets ORDER BY path COLLATE NOCASE"
            ).fetchall()
        return tuple(
            MediaAsset(
                asset_id=row[0], path=Path(row[1]), kind=MediaKind(row[2]),
                duration_seconds=row[3], width=row[4], height=row[5], fps=row[6],
                has_audio=bool(row[7]),
            )
            for row in rows
        )

    def list_projects(self) -> list[tuple[str, str]]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT project_id, name FROM projects ORDER BY saved_at DESC, name COLLATE NOCASE"
            ).fetchall()
        return [(str(project_id), str(name)) for project_id, name in rows]
