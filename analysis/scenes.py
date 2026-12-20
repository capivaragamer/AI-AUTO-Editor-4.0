"""PySceneDetect AdaptiveDetector para cortes de cena em gameplay."""
from __future__ import annotations

from pathlib import Path


def available() -> tuple[bool, str]:
    try:
        from scenedetect import SceneManager, open_video  # noqa: F401
        from scenedetect.detectors import AdaptiveDetector  # noqa: F401
        return True, "PySceneDetect disponível."
    except Exception as exc:  # noqa: BLE001
        return False, f"PySceneDetect não instalado: {exc}"


def detect_scene_cuts(path: str | Path, adaptive_threshold: float = 3.0,
                      min_scene_len: int = 12, frame_skip: int = 1) -> list[float]:
    """Retorna os tempos de início das cenas após a primeira, em segundos."""
    ok, reason = available()
    if not ok:
        raise RuntimeError(reason)
    from scenedetect import SceneManager, open_video
    from scenedetect.detectors import AdaptiveDetector
    video = open_video(str(path))
    manager = SceneManager()
    manager.add_detector(AdaptiveDetector(adaptive_threshold=adaptive_threshold,
                                          min_scene_len=max(1, int(min_scene_len))))
    try:
        manager.detect_scenes(video=video, show_progress=False, frame_skip=max(0, int(frame_skip)))
        scenes = manager.get_scene_list(start_in_scene=True)
        return [float(scene[0].get_seconds()) for scene in scenes[1:]]
    finally:
        video.release()
