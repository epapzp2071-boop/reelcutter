"""밝기·색 보정: 필터 문자열, 자동 밝기 계산, 내보내기 그래프에서 원본에만 걸리는지."""
import shutil
import subprocess

import pytest

from core.compose import Ending, Insert, Plan
from core.export import ExportOptions, auto_brightness, build_graph, grade_filter, source_look

needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg 필요")


def test_grade_filter():
    assert grade_filter(ExportOptions()) == ""                                # 보정 없으면 필터도 없음
    f = grade_filter(ExportOptions(brightness=50, contrast=-20, saturation=30))
    assert f == "format=yuv420p,eq=gamma=2.0000:contrast=0.800:saturation=1.300,"
    assert "gamma=0.5000" in grade_filter(ExportOptions(brightness=-50))
    hdr = {"color_transfer": "arib-std-b67", "color_space": "bt2020nc", "color_primaries": "bt2020"}
    look = source_look(hdr, ExportOptions(brightness=10))
    assert look.index("tonemap") < look.index("eq=")                          # HDR 변환 다음에 보정


def test_auto_brightness():
    assert auto_brightness(125) == 0
    v = auto_brightness(86)                                                   # 어두운 사본 (실제 측정값)
    assert 25 <= v <= 35
    assert auto_brightness(200) < 0 and auto_brightness(1) == 50 and auto_brightness(255) == -50   # 끝은 범위 안으로


def test_graph_grades_source_only():
    info = {"width": 1920, "height": 1080, "fps": 30, "has_audio": True, "duration": 100}
    o = ExportOptions(brightness=20)
    plan = Plan(0, 10, [], [Insert(file="ins.mp4", at=5, length=2)])
    end = Ending(enabled=True, length=2, picture="fast", src_in=20, ff_speed=4)
    _, g = build_graph(plan, o, info, [{"width": 1080, "height": 1920}], [], None, None, ending=end, src_file="a.mp4")
    assert g.count("eq=gamma=") == 2                                         # 본편 + 원본 빨리감기 엔딩 (끼워넣기는 그대로)


@needs_ffmpeg
def test_brightness_changes_output(tmp_path):
    from core.export import measure_brightness
    src = tmp_path / "회색.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "color=c=0x404040:size=320x240:rate=30:duration=2",
                    "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(src)], check=True)
    y = measure_brightness(src, [0.5, 1.5])
    assert 55 < y < 75
    v = auto_brightness(y)
    out = tmp_path / "밝게.png"
    from core import ffmpeg_utils
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", "1", "-i", str(src), "-frames:v", "1",
                    "-vf", source_look(ffmpeg_utils.media_info(src), ExportOptions(brightness=v)) + "null", str(out)], check=True)
    r = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(out), "-vf", "format=yuv420p,signalstats,metadata=print", "-f", "null", "-"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    import re
    assert abs(float(re.search(r"YAVG=([\d.]+)", r.stderr).group(1)) - 125) < 12              # 자동 밝기로 목표 근처
