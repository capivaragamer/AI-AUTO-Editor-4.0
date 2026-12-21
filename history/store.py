"""HISTÓRICO PERSISTENTE de partes usadas em vídeos EXPORTADOS (SQLite).

- Só a exportação conta como "usado": editar e experimentar não grava nada.
- O vídeo é identificado pela impressão digital do CONTEÚDO (não pelo caminho): renomear/mover o arquivo não perde o histórico.
- Fica em arquivo próprio (history/usage.db), separado do cache: limpar o cache NÃO apaga o histórico.
"""
from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from app import paths
from history import intervals as iv

log = logging.getLogger("aae.history")

SCHEMA = """
CREATE TABLE IF NOT EXISTS sources(
    fingerprint TEXT PRIMARY KEY, last_path TEXT, name TEXT, duration REAL, first_seen REAL);
CREATE TABLE IF NOT EXISTS exports(
    id INTEGER PRIMARY KEY AUTOINCREMENT, project_id TEXT, project_name TEXT, montage_id TEXT,
    exported_at REAL, output_path TEXT, duration REAL, settings TEXT);
CREATE TABLE IF NOT EXISTS segments(
    id INTEGER PRIMARY KEY AUTOINCREMENT, export_id INTEGER NOT NULL REFERENCES exports(id) ON DELETE CASCADE,
    fingerprint TEXT NOT NULL, src_start REAL NOT NULL, src_end REAL NOT NULL, moment_id TEXT,
    timeline_start REAL, reused INTEGER DEFAULT 0);
CREATE INDEX IF NOT EXISTS idx_seg_fp ON segments(fingerprint, src_start, src_end);
"""


@dataclass
class UsedSegment:
    fingerprint: str
    start: float
    end: float
    moment_id: str = ""
    timeline_start: float = 0.0
    name: str = ""
    path: str = ""
    media_duration: float = 0.0


@dataclass
class ExportRecord:
    id: int
    project_name: str
    montage_id: str
    exported_at: float
    output_path: str
    duration: float
    segments: int = 0
    settings: dict = field(default_factory=dict)


class UsageHistory:
    def __init__(self, db_path: str | Path | None = None) -> None:
        self.path = Path(db_path) if db_path else paths.history_dir() / "usage.db"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(str(self.path), check_same_thread=False, timeout=15)
        self._db.execute("PRAGMA foreign_keys=ON")
        self._db.execute("PRAGMA busy_timeout=15000")
        try:
            self._db.execute("PRAGMA journal_mode=WAL")
        except sqlite3.DatabaseError:
            log.exception("SQLite não conseguiu ativar WAL; mantendo journal mode atual")
        # Histórico é pequeno, mas é a fonte de verdade para evitar repetir trechos exportados.
        self._db.execute("PRAGMA synchronous=FULL")
        self._db.executescript(SCHEMA)
        self._db.commit()

    def close(self) -> None:
        with self._lock:
            self._db.close()

    # ------------------------------------------------------------------ gravar
    def record_export(self, project_id: str, project_name: str, montage_id: str, output_path: str,
                      segments: list[UsedSegment], settings: dict | None = None, duration: float = 0.0) -> int:
        """Registra os intervalos REAIS que foram para o arquivo exportado. Devolve o id da exportação."""
        with self._lock, self._db:
            cur = self._db.execute(
                "INSERT INTO exports(project_id,project_name,montage_id,exported_at,output_path,duration,settings) VALUES(?,?,?,?,?,?,?)",
                (project_id, project_name, montage_id, time.time(), output_path, duration, json.dumps(settings or {})))
            eid = cur.lastrowid
            for s in segments:
                prev = self._used_merged_locked(s.fingerprint)
                reused = int(iv.is_reused((s.start, s.end), prev, tolerance=0.0, ratio=0.5))
                self._db.execute("INSERT OR IGNORE INTO sources(fingerprint,last_path,name,duration,first_seen) VALUES(?,?,?,?,?)",
                                 (s.fingerprint, s.path, s.name, s.media_duration, time.time()))
                self._db.execute("UPDATE sources SET last_path=?, name=?, duration=CASE WHEN ?>0 THEN ? ELSE duration END WHERE fingerprint=?",
                                 (s.path, s.name, s.media_duration, s.media_duration, s.fingerprint))
                self._db.execute(
                    "INSERT INTO segments(export_id,fingerprint,src_start,src_end,moment_id,timeline_start,reused) VALUES(?,?,?,?,?,?,?)",
                    (eid, s.fingerprint, float(s.start), float(s.end), s.moment_id, float(s.timeline_start), reused))
            return int(eid)

    # ------------------------------------------------------------------ consultar
    def _used_merged_locked(self, fingerprint: str) -> list[iv.Interval]:
        rows = self._db.execute("SELECT src_start, src_end FROM segments WHERE fingerprint=?", (fingerprint,)).fetchall()
        return iv.merge(rows)

    def used_intervals(self, fingerprint: str) -> list[iv.Interval]:
        """Intervalos usados (já unidos) deste vídeo-fonte."""
        with self._lock:
            return self._used_merged_locked(fingerprint)

    def is_used(self, fingerprint: str, start: float, end: float, tolerance: float = 1.0, ratio: float = 0.2) -> bool:
        return iv.is_reused((start, end), self.used_intervals(fingerprint), tolerance, ratio)

    def availability(self, fingerprint: str, duration: float, tolerance: float = 1.0) -> dict:
        """Quanto do vídeo ainda é inédito: usado, livre e as partes livres."""
        used = self.used_intervals(fingerprint)
        free = iv.free_parts((0.0, max(duration, 0.0)), used, tolerance)
        used_s = iv.total_length(iv.merge(used))
        return {"used_seconds": used_s, "free_seconds": iv.total_length(free), "free_parts": free,
                "used_parts": used, "used_ratio": (used_s / duration) if duration > 0 else 0.0}

    def list_exports(self, limit: int = 200) -> list[ExportRecord]:
        with self._lock:
            rows = self._db.execute(
                "SELECT e.id,e.project_name,e.montage_id,e.exported_at,e.output_path,e.duration,e.settings,"
                "(SELECT COUNT(*) FROM segments s WHERE s.export_id=e.id) FROM exports e ORDER BY e.exported_at DESC LIMIT ?",
                (limit,)).fetchall()
        return [ExportRecord(r[0], r[1], r[2], r[3], r[4], r[5], r[7], json.loads(r[6] or "{}")) for r in rows]

    def export_segments(self, export_id: int) -> list[dict]:
        with self._lock:
            rows = self._db.execute(
                "SELECT s.fingerprint, s.src_start, s.src_end, s.moment_id, s.timeline_start, s.reused, src.name "
                "FROM segments s LEFT JOIN sources src ON src.fingerprint=s.fingerprint WHERE s.export_id=? ORDER BY s.timeline_start",
                (export_id,)).fetchall()
        return [{"fingerprint": r[0], "start": r[1], "end": r[2], "moment_id": r[3], "timeline_start": r[4],
                 "reused": bool(r[5]), "name": r[6] or ""} for r in rows]

    def sources(self) -> list[dict]:
        with self._lock:
            rows = self._db.execute(
                "SELECT fingerprint,last_path,name,duration,(SELECT COUNT(*) FROM segments s WHERE s.fingerprint=src.fingerprint) "
                "FROM sources src ORDER BY name").fetchall()
        return [{"fingerprint": r[0], "path": r[1], "name": r[2], "duration": r[3], "segments": r[4]} for r in rows]

    # ------------------------------------------------------------------ apagar (libera as partes)
    def delete_export(self, export_id: int) -> None:
        with self._lock, self._db:
            self._db.execute("DELETE FROM segments WHERE export_id=?", (export_id,))
            self._db.execute("DELETE FROM exports WHERE id=?", (export_id,))

    def clear(self, fingerprint: str | None = None) -> None:
        with self._lock, self._db:
            if fingerprint:
                self._db.execute("DELETE FROM segments WHERE fingerprint=?", (fingerprint,))
            else:
                self._db.execute("DELETE FROM segments")
                self._db.execute("DELETE FROM exports")
            self._db.execute("DELETE FROM exports WHERE id NOT IN (SELECT DISTINCT export_id FROM segments)")
