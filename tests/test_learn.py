"""내 편집 학습: 제작 기록·원래 자막과 최종을 비교해 배우고, 새 후보·자막에 적용."""
import json
import time

from core import learn

NOW = time.time()


def _project(ws, name, highlights, history, srt_rows=None, final_rows=None):
    d = ws / name
    d.mkdir(parents=True)
    pj = {"highlights": highlights}
    if srt_rows is not None:
        srt = d / "a.srt"
        srt.write_text("x", encoding="utf-8")
        pj["subtitles_srt"] = str(srt)
        pj["subtitles_edited"] = final_rows
    (d / "project.json").write_text(json.dumps(pj, ensure_ascii=False), encoding="utf-8")
    (d / "history.json").write_text(json.dumps(history, ensure_ascii=False), encoding="utf-8")
    return srt_rows


def _rec(cid, s, e, speed, thr, days=1, dur=30.0, auto=False):
    return {"clip_id": cid, "seg": [s, e], "created": NOW - days * 86400, "kind": "mp4", "duration": dur, "auto": auto,
            "clip": {"speed": speed, "tempo": {"preset": "custom", "threshold_db": thr, "min_silence": 0.1,
                                               "padding": 0.0, "sub_gaps": True, "gap_min": 0.05, "gap_pad": 0.01,
                                               "cut_removed": True, "protect_db": 14.0, "protect_subs": True}}}


def test_learn_and_apply(tmp_path):
    hl = [{"id": f"h{i}", "title": f"제목{i}", "hook": f"첫마디{i}", "start": i * 100.0, "end": i * 100 + 60.0,
           "ai_start": i * 100.0 + 2, "ai_end": i * 100 + 55.0} for i in range(1, 6)]
    orig = [(100.0, 102.0, "'안녕' 응 반가워"), (103.0, 105.0, "응 그래서 아밬 했어"), (106.0, 108.0, "아밬 진짜 아밬")]
    final = [(100.0, 102.0, "안녕 반가워"), (103.0, 105.0, "그래서 아빠 했어"), (106.0, 108.0, "아빠 진짜 아빠")]
    srts = {}
    srts["p1"] = _project(tmp_path, "p1", hl, [_rec("h1", 100, 160, 1.3, 10), _rec("h2", 200, 260, 1.3, 12),
                                               _rec("h3", 300, 360, 1.0, 8, days=400),
                                               _rec("h4", 400, 460, 1.3, 11, auto=True)], orig, final)
    _project(tmp_path, "p2", [{"id": "h1", "title": "다른"}], [_rec("h1", 0, 50, 1.3, 9)])
    prof = learn.learn(tmp_path, now=NOW, read_srt=lambda p: orig)
    assert prof["exports"] == 4 and prof["speed"] == 1.3                    # auto 기록은 빼고, 오래된 1.0은 가볍게
    assert prof["tempo"]["threshold_db"] in (9.0, 10.0) and prof["tempo"]["sub_gaps"] is True
    assert prof["subs"]["strip_quotes"] is False                            # 따옴표 1곳 — 3곳 미만이면 안 배움
    assert prof["subs"]["fixes"] == {"아밬": "아빠"} and "응" in prof["subs"]["fillers"]
    assert prof["shift"]["start"] == -2.0 and prof["shift"]["end"] == 5.0   # AI 경계보다 2초 앞에서, 5초 뒤까지
    assert any(p["title"] == "제목1" for p in prof["picked"]) and any(p["title"] == "제목5" for p in prof["skipped"])
    assert "제목1" in learn.guide_text(prof)

    new = learn.apply_to_candidates([{"id": "h9", "start": 50.0, "end": 100.0}], prof, duration=102.0)[0]
    assert (new["ai_start"], new["ai_end"]) == (50.0, 100.0) and (new["start"], new["end"]) == (48.0, 102.0)
    assert new["speed"] == 1.3 and new["tempo"]["preset"] == "learned"

    rows, changes = learn.clean_subs([(1.0, 2.0, "응 아밬 왔어 응"), (9.0, 10.0, "응 밖")], prof, 0.0, 5.0)
    assert rows[0][2] == "아빠 왔어" and rows[1][2] == "응 밖" and len(changes) == 1   # 구간 밖은 그대로

    learn.save(learn.learn(tmp_path, read_srt=lambda p: orig), tmp_path)   # 지금 시각으로 배워야 '새 기록 없음'
    assert learn.load(tmp_path)["speed"] == 1.3 and not learn.stale(tmp_path)


def test_little_data_learns_little(tmp_path):
    _project(tmp_path, "p", [{"id": "h1", "title": "t"}], [_rec("h1", 0, 40, 1.3, 10)])
    prof = learn.learn(tmp_path, now=NOW, read_srt=lambda p: [])
    assert "tempo" not in prof and "speed" not in prof and "shift" not in prof
    assert learn.apply_to_candidates([{"start": 1.0, "end": 30.0}], prof)[0] == {"start": 1.0, "end": 30.0,
                                                                                    "ai_start": 1.0, "ai_end": 30.0}
    assert learn.learn(tmp_path / "없음")["exports"] == 0


def test_sub_diffs_quotes():
    d = learn.sub_diffs(["'가' '나' '다' 라"], ["가 나 다 라"])
    assert d["quotes"] == [3, 3]
