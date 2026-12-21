import pytest

from capivara_editor.timeline.scale import TimelineScale


def test_timeline_pixel_time_conversion() -> None:
    scale = TimelineScale(100, origin_seconds=2)
    assert scale.time_to_x(5) == 300
    assert scale.x_to_time(300) == 5


def test_snap_to_fractional_frame_rate() -> None:
    scale = TimelineScale(100, frame_rate_num=30000, frame_rate_den=1001)
    snapped = scale.snap_to_frame(1.0)
    assert snapped == pytest.approx(30 * 1001 / 30000)


def test_invalid_scale_is_rejected() -> None:
    with pytest.raises(ValueError):
        TimelineScale(0)
