"""프리미어식 타임라인: 남길 구간 정리, 프록시 찾기, 컴포넌트 데이터, 가위(자막 나누기)."""
import numpy as np

from core import clipstate
from core.compose import Plan
from core.export import ExportOptions
from core.sub_edit import split_at_time
from core.timeline_view import (find_proxy, payload, proxy_name, proxy_range, proxy_sig, sanitize_keeps,
                                waveform)


def test_sanitize_keeps():
    assert sanitize_keeps([[5, 8], [1, 3], [2.5, 4]], 0, 10) == [[1.0, 4.0], [5.0, 8.0]]   # 정렬 + 겹치면 합침
    assert sanitize_keeps([[1, 3], [3, 5]], 0, 10) == [[1.0, 3.0], [3.0, 5.0]]             # 가위로 자른 자리는 따로
    assert sanitize_keeps([[-2, 1], [9, 12], [4, 4.01]], 0, 10) == [[0.0, 1.0], [9.0, 10.0]]   # 범위 안으로, 너무 짧은 건 버림


def test_proxy_range_and_find(tmp_path):
    assert proxy_range(5.0, 30.0, 100.0) == (0.0, 40.0) and proxy_range(50, 95, 100) == (40.0, 100.0)
    o = ExportOptions(zoom=120)
    sig = proxy_sig("a.mp4", o)
    assert sig != proxy_sig("a.mp4", ExportOptions()) and sig == proxy_sig("a.mp4", ExportOptions(zoom=120, speed=1.3))
    (tmp_path / proxy_name(sig, 10, 60)).write_bytes(b"x")
    (tmp_path / proxy_name(sig, 0, 200)).write_bytes(b"x")
    f, r = find_proxy(tmp_path, sig, 20, 50)
    assert r == (10.0, 60.0)                                       # 덮는 것 중 가장 짧은 것
    assert find_proxy(tmp_path, sig, 20, 59.5)[1] == (0.0, 200.0)  # 끝 여유(2초)가 모자라면 더 긴 것
    assert find_proxy(tmp_path, proxy_sig("b.mp4", o), 20, 50) is None


def test_waveform():
    curve = np.array([-60.0] * 100 + [-20.0] * 100)                 # 10ms 단위 2초
    w = waveform(curve, 0.0, 2.0, step=0.5)
    assert w == [-60, -60, -20, -20]


def test_payload_keeps_and_subs():
    plan = Plan(10.0, 20.0, [(12.0, 13.0)], speed=1.25)
    subs = [(1.0, 2.0, "범위 밖"), (11.0, 12.5, "첫"), (14.0, 15.0, "둘")]
    clip = {"line_speakers": {"14.00": "b"}, "speakers": [{"id": "a"}, {"id": "b"}]}
    d = payload(seg=(10, 20), prange=(5.5, 30), plan=plan, o=ExportOptions(speed=1.25), subs=subs, events=[],
                clip=clip, speakers=[{"id": "a", "name": "A"}, {"id": "b", "name": "B"}], sub_layers=[], curve=None,
                speech_db=-30, video_url="/app/static/proxy/x.mp4", keeps_explicit=False, undo_label=None)
    assert d["keeps"] == [[10.0, 12.0], [13.0, 20.0]] and d["range"] == [5.5, 30] and d["speed"] == 1.25
    assert [s["text"] for s in d["subs"]] == ["첫", "둘"] and d["subs"][1]["speaker"] == "b" and d["subs"][0]["i"] == 1
    assert d["view_len"] == round(9.0 / 1.25, 3)
    # 직접 다듬은 조각은 맞닿아도 따로 (plan.keeps는 하나로 합쳐 버린다)
    d2 = payload(seg=(10, 20), prange=(5, 30), plan=Plan(10, 20, []), o=ExportOptions(), subs=[], events=[], clip={},
                 speakers=[], sub_layers=[], curve=None, speech_db=-30, video_url=None, keeps_explicit=True,
                 undo_label="x", keeps=[[10, 15], [15, 20]])
    assert d2["keeps"] == [[10.0, 15.0], [15.0, 20.0]] and d2["explicit"] and d2["undo"] == "x"


def test_split_at_time():
    new, second = split_at_time([(0.0, 4.0, "하나 둘 셋 넷")], 0, 1.0)
    assert new == [(0.0, 1.0, "하나"), (1.0, 4.0, "둘 셋 넷")] and second == (1.0, 4.0, "둘 셋 넷")
    assert split_at_time([(0.0, 4.0, "하나")], 0, 2.0)[0] == [(0.0, 2.0, "하나"), (2.0, 4.0, "하나")]   # 낱말 하나면 같은 글
    assert split_at_time([(0.0, 4.0, "가 나")], 0, 0.01)[0][0][1] == 0.1                               # 너무 앞이면 최소 길이


def test_cut_label_timeline():
    clip = {}
    clipstate.use_capcut_keeps(clip, [[1, 2]], source="timeline")
    assert clipstate.cut_label(clip) == "직접 다듬은 컷"
    clipstate.use_capcut_keeps(clip, [[1, 2]])
    assert clipstate.cut_label(clip) == "캡컷에서 가져온 컷"
    clipstate.use_tempo(clip)
    assert "keeps_source" not in clip and clipstate.cut_label(clip) == "템포 컷"
