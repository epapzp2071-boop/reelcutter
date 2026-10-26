"""자막 레이어: 줄마다 다른 스타일·효과, 영상 내내(또는 정한 시간) 위에 두는 고정 문구."""
import shutil
import subprocess

import pytest

from core.compose import Plan
from core.export import ExportOptions, clip_events, clip_subs, export_clip, layer_list, line_key
from core.style import SubtitleStyle, build_ass_layers
from core.subtitles import read_srt

SUBS = [(1.0, 3.0, "첫 번째 자막입니다"), (4.0, 6.0, "두 번째는 강조 레이어로 아주 길게 써 봅니다")]
BIG = {"id": "big", "kind": "subs", "name": "강조", "effect": "pop",
       "style": SubtitleStyle(size=120, color="#FFE400", position=40.0, max_chars=6, max_lines=3).to_dict()}
TITLE = {"id": "ttl", "kind": "text", "name": "제목", "text": "남자가 *연애하면*|살찌는 이유", "highlight": "#FF0000",
         "effect": "fade", "start": None, "end": None, "style": SubtitleStyle(size=110, position=75.0).to_dict()}


def opts(**kw):
    return ExportOptions(layers=[BIG, TITLE], line_layers={line_key(4.0): "big"}, **kw)


def test_events_per_layer_and_fixed_text():
    plan = Plan(0.0, 8.0, [], [])
    ev = clip_events(SUBS, plan, opts())
    main = [e for e in ev if e[3] == "main"]
    big = [e for e in ev if e[3] == "big"]
    ttl = [e for e in ev if e[3] == "ttl"]
    assert [e[2] for e in main] == ["첫 번째 자막입니다"]
    assert big and all(len(line) <= 8 for e in big for line in e[2].split("\n"))   # 강조 레이어의 줄 길이로 나눔
    assert ttl == [(0.0, 8.0, TITLE["text"], "ttl")]                                # 영상 내내
    assert all(e[3] != "ttl" for e in [(*x, None) for x in clip_subs(SUBS, plan, opts())])   # SRT용엔 문구 없음
    assert len(clip_subs(SUBS, plan, opts())) == len(main) + len(big)


def test_fixed_text_time_range_and_speed():
    plan = Plan(0.0, 8.0, [], [])
    t = {**TITLE, "start": 1.0, "end": 99.0}
    ev = clip_events(SUBS, plan, ExportOptions(layers=[t], speed=2.0))
    assert [e for e in ev if e[3] == "ttl"] == [(1.0, 4.0, t["text"], "ttl")]          # 끝은 영상 길이(8/2)까지
    off = {**TITLE, "enabled": False}
    assert not [e for e in clip_events(SUBS, plan, ExportOptions(layers=[off])) if e[3] == "ttl"]


def test_unknown_or_deleted_layer_falls_back_to_main():
    plan = Plan(0.0, 8.0, [], [])
    ev = clip_events(SUBS, plan, ExportOptions(line_layers={line_key(4.0): "없는레이어"}))
    assert {e[3] for e in ev} == {"main"}


def test_ass_has_style_per_layer_effects_and_order():
    o = opts()
    a = build_ass_layers([(0.0, 1.0, "가", "main"), (0.0, 1.0, "나", "big"), (0.0, 1.0, "{\\c&H0000FF&}다", "ttl")],
                         layer_list(o), 1080, 1920)
    assert "Style: Default," in a and "Style: L1," in a and "Style: L2," in a
    assert "Dialogue: 0,0:00:00.00,0:00:01.00,Default,,0,0,0,,가" in a
    assert "Dialogue: 1,0:00:00.00,0:00:01.00,L1,,0,0,0,,{\\fscx70\\fscy70\\t(0,160,\\fscx100\\fscy100)}나" in a
    assert "Dialogue: 21,0:00:00.00,0:00:01.00,L2,,0,0,0,,{\\fad(250,200)}{\\c&H0000FF&}다" in a   # 문구는 맨 위


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg 필요")
def test_export_with_layers(tmp_path):
    src = tmp_path / "원본.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30:duration=8",
                    "-f", "lavfi", "-i", "sine=frequency=440:duration=8", "-c:v", "libx264", "-preset", "ultrafast",
                    "-c:a", "aac", "-shortest", str(src)], check=True)
    res = export_clip(src, 0.0, 8.0, [], SUBS, tmp_path / "out" / "레이어.mp4",
                      opts(preset="ultrafast", width=540, height=960))
    assert res["mp4"].exists() and res["duration"] == 8.0
    srt = read_srt(res["srt"])
    assert srt and all("연애하면" not in s.text for s in srt)                          # SRT에 고정 문구 없음
