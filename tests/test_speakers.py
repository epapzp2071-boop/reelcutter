"""화자별 자막 색: 줄마다 화자 → 글자색만 다른 레이어, 목소리 높이로 두 사람 나누기."""
import numpy as np

from core.compose import Plan
from core.export import ExportOptions, clip_events, layer_list, line_key, line_layer_id, speaker_layer
from core.speakers import SR, default_speakers, pitch_track, split_two
from core.style import SubtitleStyle, build_ass_layers

SPK = [{"id": "a", "name": "화자 1", "color": "#FFFFFF"}, {"id": "b", "name": "화자 2", "color": "#FFE400"}]


def test_speaker_layers_and_events():
    o = ExportOptions(style=SubtitleStyle(color="#FFFFFF", size=90), speakers=SPK,
                      line_speakers={line_key(3.0): "b"})
    layers = {L["id"]: L for L in layer_list(o)}
    assert speaker_layer("a") not in layers                       # 기본 색과 같은 화자는 따로 안 만듦
    yellow = layers[speaker_layer("b")]
    assert yellow["style"].color == "#FFE400" and yellow["style"].size == 90 and yellow["kind"] == "subs"
    subs = [(0.0, 2.0, "첫 사람"), (3.0, 5.0, "둘째 사람"), (6.0, 7.0, "다시 첫 사람")]
    ev = clip_events(subs, Plan(0.0, 8.0, []), o)
    assert [(t, lid) for _, _, t, lid in ev] == [("첫 사람", "main"), ("둘째 사람", speaker_layer("b")),
                                                ("다시 첫 사람", "main")]
    ass = build_ass_layers(ev, layer_list(o))
    assert "&H0000E4FF" in ass.upper()                              # 노랑 (ASS는 BGR)


def test_layer_beats_speaker():
    big = {"id": "big", "kind": "subs", "style": SubtitleStyle(size=130).to_dict()}
    o = ExportOptions(layers=[big], line_layers={line_key(1.0): "big"}, speakers=SPK,
                      line_speakers={line_key(1.0): "b", line_key(4.0): "b"})
    assert line_layer_id(o, 1.0) == "big"                         # 자막 레이어를 고른 줄은 그 레이어
    assert line_layer_id(o, 4.0) == speaker_layer("b")
    assert line_layer_id(ExportOptions(), 4.0) == "main"           # 화자를 안 쓰면 기본


def test_split_two():
    pitches = [120, 125, 118, None, 220, 230, 122, 119]
    groups, gap = split_two(pitches)
    assert groups == [0, 0, 0, None, 1, 1, 0, 0] and gap > 8      # 줄이 많은 쪽 = 0
    same, gap2 = split_two([200, 205, 198, 202])
    assert gap2 < 2                                               # 한 사람 → 차이 작음


def _voice(f0, sec=1.0):
    t = np.arange(int(SR * sec)) / SR
    return sum(np.sin(2 * np.pi * f0 * k * t) / k for k in range(1, 6)).astype(np.float32) * 0.2


def test_pitch_track():
    assert abs(np.median(pitch_track(_voice(120))) - 120) < 4
    assert abs(np.median(pitch_track(_voice(230))) - 230) < 8
    assert len(pitch_track(np.random.default_rng(0).normal(0, 0.01, SR).astype(np.float32))) < 20   # 잡음은 거의 안 잡힘


def test_default_speakers():
    assert [x["color"] for x in default_speakers("#FFFFFF")] == ["#FFFFFF", "#FFE400"]
    assert default_speakers("#FFE400")[1]["color"] != "#FFE400"   # 기본 색이 노랑이면 둘째는 다른 색
