"""화면 크기·위치: 원본 확대·이동 (ffmpeg 크롭식, 캡컷 이동값)."""
import shutil
import subprocess

import pytest

from core.compose import Insert, Plan
from core.export import ExportOptions, _layout, build_graph, frame_crop

needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg 필요")


def test_frame_crop():
    assert frame_crop(ExportOptions(), False) == ""                        # 원본 비율·흐림 배경에서 그대로면 없음
    assert frame_crop(ExportOptions(), True).startswith("crop=w='min(iw,ih*9/16)/1'")
    c = frame_crop(ExportOptions(zoom=150, pan_x=100, pan_y=-50), True)
    assert "/1.5'" in c and "x='(iw-ow)/2*(1+1)'" in c and "y='(ih-oh)/2*(1+-0.5)'" in c
    assert "/1'" in frame_crop(ExportOptions(zoom=50), True)                # 100% 아래로는 줄이지 않음
    assert "(1+1)" in frame_crop(ExportOptions(zoom=120, pan_x=300), False)  # 위치는 -100~100 안으로


def test_layout_only_main_is_zoomed():
    o = ExportOptions(zoom=130)
    assert "/1.3" in _layout("[a]", "[b]", o, 1080, 1920, "m", main=True)[0]
    assert all("/1.3" not in x for x in _layout("[a]", "[b]", o, 1080, 1920, "i", main=False))   # 끼워넣기 파일은 그대로
    blur = _layout("[a]", "[b]", ExportOptions(zoom=130, fill="blur"), 1080, 1920, "m", main=True)
    assert "iw/1.3" in blur[0] and "boxblur" in "".join(blur)             # 흐림 배경도 확대한 화면으로
    info = {"width": 1920, "height": 1080, "fps": 30, "has_audio": False}
    _, g = build_graph(Plan(0, 10, [], [Insert(file="x.mp4", at=5, length=1)]), o, info, [{"width": 1080, "height": 1920}],
                       [], None, None)
    assert g.count("/1.3") == 2                                           # 본편 크롭(w·h) 한 곳에만


@needs_ffmpeg
def test_zoom_shows_center(tmp_path):
    """가운데 흰 네모만 있는 화면을 200% 확대하면 화면이 거의 흰색이 된다."""
    import re
    from core.export import export_clip
    src = tmp_path / "네모.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "color=c=black:size=1080x1920:rate=30:duration=1",
                    "-vf", "drawbox=x=270:y=480:w=540:h=960:color=white:t=fill", "-c:v", "libx264", "-preset", "ultrafast",
                    "-pix_fmt", "yuv420p", str(src)], check=True)

    def avg(o, name):
        res = export_clip(src, 0, 1, [], [], tmp_path / name, replace_o(o))
        r = subprocess.run(["ffmpeg", "-hide_banner", "-ss", "0.5", "-i", str(res["mp4"]), "-frames:v", "1",
                            "-vf", "signalstats,metadata=print", "-f", "null", "-"], capture_output=True, text=True,
                           encoding="utf-8", errors="replace")
        return float(re.search(r"YAVG=([\d.]+)", r.stderr).group(1))

    def replace_o(o):
        from dataclasses import replace
        return replace(o, preset="ultrafast", width=270, height=480)
    assert avg(ExportOptions(), "그대로.mp4") < 100                         # 흰 네모는 화면의 1/4
    assert avg(ExportOptions(zoom=200), "확대.mp4") > 220                   # 200% → 네모가 화면을 채움
    assert avg(ExportOptions(zoom=200, pan_x=-100, pan_y=-100), "왼쪽위.mp4") < 120   # 왼쪽 위로 옮기면 검은 곳이 보임


def test_capcut_pan():
    from core.capcut_export import _pan
    info = {"width": 1080, "height": 1920, "rotation": 0}
    assert _pan(info, 1080, 1920, 1.0, ExportOptions(pan_x=100)) == (0.0, 0.0)        # 넘치는 곳이 없으면 못 옮김
    tx, ty = _pan(info, 1080, 1920, 2.0, ExportOptions(pan_x=100, pan_y=100))
    assert (tx, ty) == (-1.0, 1.0)                                       # 오른쪽 아래를 보려면 화면은 왼쪽 위로
