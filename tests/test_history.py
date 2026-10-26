"""제작 기록(history.json)과 캐시 정리. 임시 폴더를 workspace로 쓴다."""
import json
import os
import time

from core import cache, history


def make_project(ws, name="영상 A", highlights=(), custom=None, ending_voice=None):
    d = ws / name
    d.mkdir(parents=True)
    data = {"source_video": f"C:/영상/{name}.mp4", "highlights": list(highlights), "custom_clip": custom or {},
            "subtitle_style": {"size": 80}}
    if ending_voice:
        data["highlights"][0]["ending"] = {"enabled": True, "voice": str(d / "voice" / ending_voice)}
    (d / "project.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return d


def test_record_replace_remove(tmp_path):
    d = make_project(tmp_path)
    out = d / "exports" / "제목_1-30.mp4"
    clip = {"id": "h1", "title": "제목", "start": 1, "end": 30, "speed": 1.25}
    e1 = history.record(d, kind="mp4", clip_id="h1", clip=clip, seg_s=1, seg_e=30, title="제목_1-30",
                        options={"opt_aspect": "9:16"}, style={"size": 80}, mp4=out, duration=20.0)
    assert e1["mp4"] == "exports/제목_1-30.mp4"                     # 프로젝트 폴더 기준 상대 경로
    assert history.resolve(e1["mp4"], d) == d / "exports" / "제목_1-30.mp4"
    clip["speed"] = 2.0                                              # 기록은 그때 설정의 복사본
    assert history.load(d)[0]["clip"]["speed"] == 1.25
    # 같은 파일을 다시 내보내면 기록 하나로 (최신 설정)
    e2 = history.record(d, kind="mp4", clip_id="h1", clip=clip, seg_s=1, seg_e=30, title="제목_1-30",
                        options={}, style={}, mp4=out)
    history.record(d, kind="capcut", clip_id="h1", clip=clip, seg_s=1, seg_e=30, title="제목_1-30",
                   options={}, style={}, draft="제목_1-30")
    items = history.load(d)
    assert [x["kind"] for x in items] == ["capcut", "mp4"] and items[1]["id"] == e2["id"]
    assert items[1]["clip"]["speed"] == 2.0
    assert history.remove(d, e2["id"]) and len(history.load(d)) == 1


def test_all_entries_and_backfill(tmp_path):
    h = {"id": "h1", "title": "첫 손님", "start": 10.2, "end": 40.0}
    a = make_project(tmp_path, "영상 A", [h], custom={"start": 0, "end": 15})
    b = make_project(tmp_path, "영상 B")
    (a / "exports").mkdir()
    for i, name in enumerate(["첫 손님_10-40.mp4", "구간_0-15.mp4", "모르는 파일.mp4"]):
        (a / "exports" / name).write_bytes(b"x")
        old = time.time() - 1000 + i                                 # 예전에 내보낸 파일
        os.utime(a / "exports" / name, (old, old))
    (a / "exports" / "첫 손님_10-40_썸네일.jpg").write_bytes(b"x")
    assert history.backfill(a) == 3 and history.backfill(a) == 0      # 두 번 해도 중복 없음
    history.record(b, kind="mp4", clip_id="h9", clip={}, seg_s=0, seg_e=1, title="B", options={}, style={},
                   mp4=b / "exports" / "B.mp4")
    entries = history.all_entries(tmp_path)
    assert entries[0][0] == b and len(entries) == 4                  # 최신순, 모든 프로젝트
    by_title = {e["title"]: e for _, e in entries}
    assert by_title["첫 손님_10-40"]["clip_id"] == "h1" and by_title["첫 손님_10-40"]["thumbnail"]
    assert by_title["구간_0-15"]["clip_id"] == history.CUSTOM
    assert by_title["모르는 파일"]["clip_id"] == "" and by_title["모르는 파일"]["auto"]
    assert history.clip_title({"title": "a/b"}, 1.4, 9.6) == "a_b_1-10"


def test_backfill_subfolders_renamed_and_moved(tmp_path):
    clips = [{"id": "h1", "title": "나쁜 아이는 없다", "start": 397.2, "end": 467.6},
             {"id": "h2", "title": "같은 제목", "start": 100.0, "end": 130.0},
             {"id": "h3", "title": "같은 제목", "start": 500.0, "end": 540.0}]
    d = make_project(tmp_path, highlights=clips)
    sub = d / "exports" / "주제별 폴더"
    sub.mkdir(parents=True)
    for name in ["나쁜 아이는 없다, 그런데_395-460.mp4", "같은 제목_498-541.mp4"]:   # 제목이 바뀜 / 구간을 조정함
        (sub / name).write_bytes(b"x")
    assert history.backfill(d) == 2
    by = {e["title"]: e for e in history.load(d)}
    assert by["나쁜 아이는 없다, 그런데_395-460"]["clip_id"] == "h1"           # 구간이 겹치는 후보
    assert by["같은 제목_498-541"]["clip_id"] == "h3" and by["같은 제목_498-541"]["seg"] == [498.0, 541.0]
    # 기록한 뒤 사용자가 파일을 하위 폴더로 옮겨도 찾고, 다시 기록에 넣지 않는다
    e = history.record(d, kind="mp4", clip_id="h2", clip=clips[1], seg_s=100, seg_e=130, title="같은 제목_100-130",
                       options={}, style={}, mp4=d / "exports" / "같은 제목_100-130.mp4")
    (sub / "같은 제목_100-130.mp4").write_bytes(b"x")
    assert history.find_file(e["mp4"], d) == sub / "같은 제목_100-130.mp4"
    assert history.backfill(d) == 0


def test_cache_usage_and_clear(tmp_path):
    d = make_project(tmp_path, highlights=[{"id": "h1"}], ending_voice="녹음_aaa.wav")
    for folder, n in [("preview", 2), ("style_preview", 3), ("thumb_preview", 1), ("exports", 2)]:
        (d / folder).mkdir()
        for i in range(n):
            (d / folder / f"{i}.bin").write_bytes(b"x" * 100)
    (d / "voice").mkdir()
    (d / "voice" / "녹음_aaa.wav").write_bytes(b"v")                 # 엔딩에 쓰는 녹음
    (d / "voice" / "녹음_bbb.wav").write_bytes(b"v")                 # 안 쓰는 녹음
    (d / "loudness.npy").write_bytes(b"n")
    u = cache.usage(tmp_path)
    assert u["preview"] == (2, 200) and u["style_preview"] == (3, 300) and u["voice_unused"][0] == 1
    assert u["exports"] == (2, 200)
    n, freed = cache.clear(["preview", "style_preview", "thumb_preview", "voice_unused"], tmp_path)
    assert (n, freed) == (7, 601)
    assert (d / "voice" / "녹음_aaa.wav").exists() and not (d / "voice" / "녹음_bbb.wav").exists()
    assert len(list((d / "exports").iterdir())) == 2 and (d / "project.json").exists()
    assert (d / "loudness.npy").exists()                              # 고르지 않은 종류는 그대로
    assert cache.human(1536) == "1.5 KB"


def test_reel_name_and_output_path(tmp_path):
    d = make_project(tmp_path)
    clip = {"id": "h7", "title": "수능 끝나면", "thumbnail": {"text": "게임을 *끊는* 진짜 이유|알고 계셨나요?"}}
    assert history.reel_name(clip, 1090, 1127) == "게임을 끊는 진짜 이유 알고 계셨나요_"   # ? 는 파일 이름에 못 씀
    assert history.reel_name({"title": "수능 끝나면"}, 1090.2, 1127.4) == "수능 끝나면_1090-1127"   # 제목 없으면 예전 방식
    p1 = history.output_path(d, "제목", "h7", 1090, 1127)
    assert p1 == d / "exports" / "제목" / "제목.mp4"
    # 썸네일만 먼저 저장해 둔 폴더는 그 릴스 것
    p1.parent.mkdir(parents=True)
    thumb = history.thumbnail_path(p1)
    thumb.write_bytes(b"x")
    assert thumb.name == "제목_썸네일.jpg"
    assert history.output_path(d, "제목", "h7", 1090, 1127, own_files=[str(thumb)]) == p1
    assert history.output_path(d, "제목", "h7", 1090, 1127).name == "제목 (2).mp4"      # 남의 썸네일이면 비켜감
    p1.write_bytes(b"x")
    history.record(d, kind="mp4", clip_id="h7", clip=clip, seg_s=1090, seg_e=1127, title="제목",
                   options={}, style={}, mp4=p1)
    # 같은 릴스(구간 조금 조정)를 다시 내보내면 같은 파일, 같은 후보의 다른 구간·다른 후보는 (2)
    assert history.output_path(d, "제목", "h7", 1091, 1128) == p1
    p2 = history.output_path(d, "제목", "h7", 1247, 1289)
    assert p2 == d / "exports" / "제목 (2)" / "제목 (2).mp4"
    assert history.output_path(d, "제목", "h1", 1090, 1127) == p2


def test_custom_export_dir(tmp_path, monkeypatch):
    """내보내기 폴더를 정하면 그 아래 릴스 이름 폴더로, 기록은 절대 경로로 남고 다시 찾을 수 있다."""
    from core import paths
    d = make_project(tmp_path / "ws")
    out_root = tmp_path / "자동 올리기"
    monkeypatch.setenv(paths.EXPORT_KEY, str(out_root))
    p = history.output_path(d, "제목", "h1", 10, 40)
    assert p == out_root / "제목" / "제목.mp4"
    p.parent.mkdir(parents=True)
    p.write_bytes(b"m")
    history.record(d, kind="mp4", clip_id="h1", clip={"id": "h1"}, seg_s=10, seg_e=40, title="제목",
                   options={}, style={}, mp4=p)
    e = history.load(d)[0]
    assert history.find_file(e["mp4"], d) == p
    assert history.output_path(d, "제목", "h1", 10, 40) == p                 # 같은 릴스 다시 내보내기 → 같은 자리
    assert history.output_path(d, "제목", "h2", 50, 90).name == "제목 (2).mp4"  # 다른 릴스는 비켜감
    monkeypatch.delenv(paths.EXPORT_KEY)
    assert history.output_path(d, "새 제목", "h3", 0, 9) == d / "exports" / "새 제목" / "새 제목.mp4"   # 기본으로
