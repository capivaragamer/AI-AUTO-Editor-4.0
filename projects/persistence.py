"""Salvar/abrir projetos (.aae = JSON). Gravação atômica, backups com rotação e recuperação de arquivo danificado.

Nunca tocamos nos arquivos de mídia originais: o projeto guarda só caminhos e decisões de edição.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path

from app import paths
from app.errors import ProjectError
from app.version import APP_ID, PROJECT_EXT, PROJECT_SCHEMA
from editor.model import Project

log = logging.getLogger("aae.projects")


def safe_name(name: str) -> str:
    s = re.sub(r'[\\/:*?"<>|]+', "_", name).strip(" .") or "Projeto"
    return s[:80]


def default_project_path(project: Project) -> Path:
    return paths.projects_dir() / f"{safe_name(project.name)}-{project.id[-6:]}{PROJECT_EXT}"


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def _serialize(data: dict) -> str:
    return json.dumps({"app": APP_ID, "schema": PROJECT_SCHEMA, "saved": time.time(), "project": data},
                      ensure_ascii=False, separators=(",", ":"))


def _migrate(doc: dict) -> dict:
    """Valida a versão antes de materializar o modelo; nunca descarta campos de um projeto mais novo."""
    schema = doc.get("schema", 1)
    if not isinstance(schema, int) or schema < 1:
        raise ValueError("versão do esquema do projeto inválida")
    if schema > PROJECT_SCHEMA:
        raise ValueError(f"este projeto usa o esquema {schema}, mas esta versão do aplicativo suporta até {PROJECT_SCHEMA}. Atualize o AI AUTO EDITOR antes de salvar.")
    if schema < PROJECT_SCHEMA:
        log.warning("abrindo projeto de esquema antigo (%s); campos novos receberão os valores padrão", schema)
    proj = doc.get("project")
    if not isinstance(proj, dict):
        raise ValueError("arquivo sem a seção 'project'")
    return proj


def _read_project_file(path: Path) -> Project:
    doc = json.loads(path.read_text(encoding="utf-8"))
    if doc.get("app") != APP_ID:
        raise ValueError("não é um projeto do AI AUTO EDITOR")
    return Project.from_dict(_migrate(doc))


class ProjectIO:
    """Leitura/gravação de projetos. `save_async` serializa na thread chamadora (segura) e grava em segundo plano."""

    def __init__(self, backup_root: Path | None = None, keep_backups: int = 12) -> None:
        self.backup_root = Path(backup_root) if backup_root else paths.backups_dir()
        self.keep = keep_backups
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="aae-save")
        self._lock = threading.Lock()
        self._last_backup: dict[str, float] = {}

    # ---------------------------------------------------------------- salvar
    def save(self, project: Project, path: str | Path | None = None, backup: bool = True) -> Path:
        target = Path(path or project.path or default_project_path(project))
        text = _serialize(project.to_dict())
        rev = project.revision
        self._write(project.id, target, text, backup)
        project.path = str(target)
        if rev == project.revision:
            project.mark_saved()
        return target

    def save_async(self, project: Project, backup: bool = False) -> Future:
        """Serializa AGORA (rápido, na thread da interface) e grava no disco em segundo plano."""
        target = Path(project.path or default_project_path(project))
        project.path = str(target)
        text = _serialize(project.to_dict())
        rev, pid = project.revision, project.id

        def job() -> Path:
            self._write(pid, target, text, backup)
            return target

        fut = self._pool.submit(job)

        def done(f: Future) -> None:
            if not f.exception() and rev == project.revision:
                project.saved_revision = rev

        fut.add_done_callback(done)
        return fut

    def _write(self, project_id: str, target: Path, text: str, backup: bool) -> None:
        with self._lock:
            if backup:
                self._rotate_backup(project_id, target)
            _atomic_write(target, text)

    def _rotate_backup(self, project_id: str, target: Path) -> None:
        if not target.exists():
            return
        now = time.time()
        if now - self._last_backup.get(project_id, 0) < 3:         # evita backups em rajada
            return
        try:
            _read_project_file(target)                                # só faz backup de arquivo íntegro
        except Exception:
            return
        d = self.backup_root / project_id
        d.mkdir(parents=True, exist_ok=True)
        try:                                                           # de onde vieram os backups (para recuperar um arquivo ilegível)
            (d / "origem.json").write_text(json.dumps({"path": str(target.resolve())}), encoding="utf-8")
        except OSError:
            pass
        dst = d / (time.strftime("%Y%m%d-%H%M%S") + PROJECT_EXT)
        n = 1
        while dst.exists():
            dst = d / (time.strftime("%Y%m%d-%H%M%S") + f"-{n}" + PROJECT_EXT)
            n += 1
        shutil.copy2(target, dst)
        self._last_backup[project_id] = now
        files = sorted(d.glob("*" + PROJECT_EXT))
        for old in files[:-self.keep]:
            try:
                old.unlink()
            except OSError:
                pass

    def backup_now(self, project: Project) -> None:
        if project.path:
            self._last_backup.pop(project.id, None)
            with self._lock:
                self._rotate_backup(project.id, Path(project.path))

    def list_backups(self, project: Project) -> list[Path]:
        d = self.backup_root / project.id
        return sorted(d.glob("*" + PROJECT_EXT), reverse=True) if d.exists() else []

    def wait(self) -> None:
        self._pool.submit(lambda: None).result(timeout=30)

    # ---------------------------------------------------------------- abrir
    def load(self, path: str | Path) -> tuple[Project, str]:
        """Abre um projeto. Devolve (projeto, aviso). Se o arquivo estiver danificado, recupera do backup mais recente."""
        path = Path(path)
        if not path.exists():
            raise ProjectError(f"O arquivo do projeto não foi encontrado:\n{path}")
        try:
            p = _read_project_file(path)
            p.path = str(path)
            return p, ""
        except Exception as exc:  # noqa: BLE001
            log.error("Projeto danificado %s: %s", path, exc)
        # tentativa 1: arquivo temporário de uma gravação interrompida
        tmp = path.with_name(path.name + ".tmp")
        candidates: list[Path] = [tmp] if tmp.exists() else []
        # tentativa 2: backups deste projeto (achados pelo caminho de origem ou pelo id lido do texto)
        want = str(path.resolve())
        try:
            raw = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            raw = ""
        m = re.search(r'"id":"(p[0-9a-f]{10})"', raw)
        dirs = []
        for d in self.backup_root.glob("*"):
            if not d.is_dir():
                continue
            try:
                origin = json.loads((d / "origem.json").read_text(encoding="utf-8")).get("path")
            except (OSError, ValueError):
                origin = None
            if origin == want or (m and d.name == m.group(1)):
                dirs.append(d)
        for d in dirs:
            candidates += sorted(d.glob("*" + PROJECT_EXT), reverse=True)
        for cand in candidates:
            try:
                p = _read_project_file(cand)
            except Exception:
                continue
            bad = path.with_name(path.stem + ".corrompido" + path.suffix)
            try:
                shutil.copy2(path, bad)
            except OSError:
                bad = None
            p.path = str(path)
            when = time.strftime("%d/%m/%Y %H:%M", time.localtime(cand.stat().st_mtime))
            warn = (f"O arquivo do projeto estava danificado. Recuperei a versão de {when}"
                    + (f" (o arquivo danificado foi guardado como {bad.name})." if bad else "."))
            return p, warn
        raise ProjectError("Não consegui abrir este projeto e não encontrei backup utilizável.", str(path))

    def shutdown(self) -> None:
        self._pool.shutdown(wait=True)


class RecentProjects:
    def __init__(self, file: Path | None = None, limit: int = 20) -> None:
        self.file = Path(file) if file else paths.data_home() / "recent.json"
        self.limit = limit

    def _read(self) -> list[dict]:
        try:
            return json.loads(self.file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []

    def items(self, prune: bool = True) -> list[dict]:
        items = self._read()
        if prune:
            items = [i for i in items if Path(i.get("path", "")).exists()]
        return items

    def touch(self, project: Project) -> None:
        if not project.path:
            return
        items = [i for i in self._read() if i.get("path") != project.path]
        items.insert(0, {"path": project.path, "name": project.name, "opened": time.time(),
                         "duration": project.end_time(), "clips": len(project.clips)})
        try:
            _atomic_write(self.file, json.dumps(items[: self.limit], ensure_ascii=False))
        except OSError:
            pass

    def remove(self, path: str) -> None:
        items = [i for i in self._read() if i.get("path") != path]
        try:
            _atomic_write(self.file, json.dumps(items, ensure_ascii=False))
        except OSError:
            pass
