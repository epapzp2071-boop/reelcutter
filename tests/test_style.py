import shutil
from pathlib import Path

import pytest

from core.project import Project
from core.style import SubtitleStyle, ass_color, ass_time, build_ass, play_res, read_font_faces
from core.subtitles import Sub, split_for_reels, to_prompt_text


def test_ass_color_and_time():
    assert ass_color("#FFD400") == "&H0000D4FF"
    assert ass_color("#000000", 0.6) == "&H66000000"
    assert ass_time(3661.239) == "1:01:01.24"


def test_build_ass_style_and_events():
    st = SubtitleStyle(font_name="NanumGothic", size=80, position=25, margin_x=10, bold=False)
    a = build_ass([(0.0, 1.5, "첫 줄\n둘째 {줄}")], st, 1080, 1920)
    assert "PlayResX: 1080" in a and "PlayResY: 1920" in a
    style = next(l for l in a.splitlines() if l.startswith("Style:")).split(",")
    assert style[1] == "NanumGothic" and style[2] == "80.0" and style[7] == "0"
    assert style[-4:-1] == ["108", "108", "480"]                 # 좌우 10%, 아래 25%
    assert "Dialogue: 0,0:00:00.00,0:00:01.50,Default,,0,0,0,,첫 줄\\N둘째 ｛줄｝" in a


def test_build_ass_box():
    a = build_ass([], SubtitleStyle(box=True, box_color="#FFD400", box_opacity=1.0), 1080, 1920)
    style = next(l for l in a.splitlines() if l.startswith("Style:")).split(",")
    assert style[15] == "3" and style[5] == "&H0000D4FF"           # BorderStyle 3, 박스 색 = OutlineColour


def test_play_res():
    assert play_res("9:16", 1920, 1080) == (1080, 1920)
    assert play_res("original", 1920, 1080) == (3413, 1920)


def test_style_from_dict_ignores_unknown():
    assert SubtitleStyle.from_dict({"size": 90, "모름": 1}).size == 90


def test_manual_breaks():
    out = split_for_reels([Sub(0, 4, "사장님,|이 커피 너무 써요.||그날 밤 잠을 못 잤어요")], 16, 2)
    assert [s.text for s in out] == ["사장님,\n이 커피 너무 써요.", "그날 밤 잠을 못 잤어요"]
    assert out[0].start == 0 and out[-1].end == 4 and out[0].end == out[1].start
    assert to_prompt_text([Sub(0, 1, "가|나||다")]) == "[1] 00:00:00.000-00:00:01.000 가 나 다"


def test_project_subtitles_edit():
    pj = Project(source_video="x.mp4", name="t")
    srt = [Sub(0, 1, "a"), Sub(1, 2, "b")]
    pj.subtitle_edits = {"1": "B"}                                  # 예전 형식도 반영
    assert pj.subtitles(srt) == [(0, 1, "a"), (1, 2, "B")]
    pj.set_subtitles([(1.0, 2.0, "B"), (0.0, 1.0, "  "), (3.0, 2.5, "bad"), (0.5, 0.9, "new")])
    assert pj.subtitles(srt) == [(0.5, 0.9, "new"), (1.0, 2.0, "B")]


@pytest.mark.skipif(not Path(r"C:\Windows\Fonts\malgun.ttf").exists(), reason="Windows 맑은 고딕 필요")
def test_read_font_faces():
    f = read_font_faces(Path(r"C:\Windows\Fonts\malgun.ttf"))[0]
    assert f["name"] == "Malgun Gothic" and f["hangul"] and "맑은 고딕" in f["label"]


@pytest.mark.skipif(not shutil.which("ffmpeg") or not Path(r"C:\Windows\Fonts\malgun.ttf").exists(),
                    reason="ffmpeg + Windows 필요")
def test_render_style_frame_with_font_file(tmp_path):
    import subprocess

    from core.export import ExportOptions, render_style_frame
    src = tmp_path / "한글 원본.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "color=c=gray:size=640x360:rate=30:duration=3",
                    "-c:v", "libx264", "-preset", "ultrafast", str(src)], check=True)
    st = SubtitleStyle(font_name="Malgun Gothic", font_file=r"C:\Windows\Fonts\malgun.ttf", box=True)
    out = render_style_frame(src, 1.0, "스타일|미리보기", tmp_path / "결과" / "f.png", ExportOptions(style=st))
    assert out.exists() and out.stat().st_size > 1000


def test_transform_fields_in_ass():
    st = SubtitleStyle(scale_x=130, scale_y=80, spacing=6, angle=10, italic=True, underline=True, align="left",
                       opacity=0.5)
    line = next(x for x in build_ass([], st, 1080, 1920).splitlines() if x.startswith("Style:"))
    f = line.split(",")
    assert f[8:16] == ["-1", "-1", "0", "130", "80", "6.0", "-10", "1"]        # 기울임·밑줄·늘이기·자간·회전(시계 +)
    assert f[18] == "1"                                                        # 왼쪽 아래 정렬
    assert f[3].startswith("&H80")                                             # 글자 반투명
    plain = next(x for x in build_ass([], SubtitleStyle(), 1080, 1920).splitlines() if x.startswith("Style:"))
    assert ",100,100,0.0,0,1," in plain                                        # 기본값은 변형 없음


def test_effect_returns_to_stretched_size():
    from core.style import effect_tag
    assert effect_tag("pop", SubtitleStyle(scale_x=150)) == r"{\fscx105\fscy70\t(0,160,\fscx150\fscy100)}"
    assert effect_tag("zoom").startswith(r"{\fscx140\fscy140\t(0,220,\fscx100\fscy100)")


def test_style_wiped():
    """입력칸이 한꺼번에 빈 값(최솟값)이 된 스타일은 저장하지 않는다 (11-19 '1119' 작업에서 실제로 생긴 값)."""
    from core.style import style_wiped
    good = SubtitleStyle(font_name="Pretendard Bold", size=90, outline=7.0, position=40.0, max_chars=16).to_dict()
    wiped = {**good, "font_name": "HYGothic-Extra", "size": 30, "bold": False, "color": "#000000", "outline": 0.0,
             "position": 0.0, "margin_x": 0.0, "max_chars": 6, "max_lines": 1}
    assert style_wiped(wiped, good)
    assert not style_wiped({**good, "size": 60}, good)                       # 보통 수정
    assert not style_wiped({**good, "color": "#000000", "outline": 0.0}, good)   # 검은 글씨는 고를 수 있다
    assert not style_wiped(wiped, wiped) and not style_wiped(wiped, {})      # 이미 그런 값이거나 처음이면 막지 않음
