"""캡컷 초안 → 다시 가져오기. 이 프로그램이 만든 초안을 캡컷에서 고친 것처럼 바꾼 뒤 읽어 본다."""
import json
import shutil
import subprocess

import pytest

pytest.importorskip("pycapcut")
pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg 필요")

from core.capcut_export import CapCutError, export_capcut                       # noqa: E402
from core.capcut_import import (cuts_of_keeps, import_draft, keep_markup, list_drafts,   # noqa: E402
                                replace_subtitles, snap_speed, text_position)
from core.compose import Ending, Insert, Overlay                               # noqa: E402
from core.export import ExportOptions                                          # noqa: E402
from core.style import SubtitleStyle                                           # noqa: E402


@pytest.fixture(scope="module")
def media(tmp_path_factory):
    d = tmp_path_factory.mktemp("가져오기 자료")

    def make(name, src, dur, size):
        p = d / name
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"{src}=size={size}:rate=30:duration={dur}",
                        "-f", "lavfi", "-i", f"sine=duration={dur}", "-c:v", "libx264", "-preset", "ultrafast",
                        "-c:a", "aac", "-shortest", str(p)], check=True)
        return p
    return make("본편.mp4", "testsrc2", 20, "1920x1080"), make("인트로.mp4", "testsrc", 4, "1080x1920")


def content(draft):
    return json.loads((draft / "draft_content.json").read_text(encoding="utf-8"))


def save(draft, c):
    (draft / "draft_content.json").write_text(json.dumps(c, ensure_ascii=False), encoding="utf-8")


def test_round_trip(media, tmp_path):
    """그대로 다시 가져오면 구간·컷·배속·끼워넣기·덮기·자막이 같다."""
    main, intro = media
    subs = [(1.0, 3.0, "첫 자막"), (5.0, 7.0, "둘째 자막"), (10.0, 11.5, "셋째 자막")]
    r = export_capcut(main, 1.0, 12.0, [(7.5, 9.5)], subs, "왕복",
                      ExportOptions(speed=1.25, style=SubtitleStyle(max_chars=20)),
                      inserts=[Insert(str(intro), at=4.0, length=2.0, src_in=1.0, audio=False)],
                      overlays=[Overlay(str(intro), start=2.0, end=3.0)], draft_dir=tmp_path)
    got = import_draft(r["path"], main)
    assert got["seg"] == (1.0, 12.0)
    assert got["keeps"] == [[1.0, 7.5], [9.5, 12.0]]
    assert got["speed"] == 1.25 and not got["speed_varies"] and not got["skipped"]
    assert len(got["inserts"]) == 1
    ins = got["inserts"][0]
    assert (ins.at, ins.length, ins.src_in, ins.audio) == (4.0, 2.0, 1.0, False)
    assert len(got["overlays"]) == 1
    ov = got["overlays"][0]
    assert ov.start == pytest.approx(2.0, abs=0.01) and ov.end == pytest.approx(3.0, abs=0.01)
    assert [x[2] for x in got["subs"]] == ["첫 자막", "둘째 자막", "셋째 자막"]
    for (a, b, _), (a2, b2, _) in zip(got["subs"], subs):
        assert a == pytest.approx(a2, abs=0.01) and b == pytest.approx(b2, abs=0.01)


def test_edited_in_capcut(media, tmp_path):
    """캡컷에서 조각을 지우고 자막을 고친 경우 + 프레임 맞춤으로 생긴 작은 겹침."""
    main, _ = media
    subs = [(1.0, 2.0, "하나"), (3.0, 4.0, "둘"), (5.0, 6.0, "셋")]
    r = export_capcut(main, 0.0, 9.0, [(2.5, 2.8), (4.5, 4.8)], subs, "고친 초안", ExportOptions(),
                      draft_dir=tmp_path)
    c = content(r["path"])
    v = next(t for t in c["tracks"] if t["name"] == "본편")
    assert len(v["segments"]) == 3
    # 가운데 조각 삭제 + 뒤 조각을 앞으로 당김
    gone = v["segments"].pop(1)
    v["segments"][1]["target_timerange"]["start"] = gone["target_timerange"]["start"]
    texts = {m["id"]: m for m in c["materials"]["texts"]}
    t = next(t for t in c["tracks"] if t["name"] == "자막")
    first = texts[t["segments"][0]["material_id"]]
    first["content"] = json.dumps({**json.loads(first["content"]), "text": "하나 고침"}, ensure_ascii=False)
    t["segments"].pop(1)                                             # '둘'은 지운 조각 안이라 지움
    t["segments"][1]["target_timerange"]["start"] -= gone["target_timerange"]["duration"]   # 자막도 같이 당김
    save(r["path"], c)
    got = import_draft(r["path"], main)
    assert got["keeps"] == [[0.0, 2.5], [4.8, 9.0]]
    assert cuts_of_keeps(got["keeps"], *got["seg"]) == [(2.5, 4.8)]
    assert [x[2] for x in got["subs"]] == ["하나 고침", "셋"]
    assert got["subs"][1][0] == pytest.approx(5.0, abs=0.05)
    assert not got["skipped"]


def test_fixed_text_and_ending(media, tmp_path):
    main, _ = media
    ttl = {"id": "ttl", "kind": "text", "text": "신입이 *절대* 하면 안 되는 질문", "start": None, "end": None,
           "style": SubtitleStyle(position=75.0).to_dict()}
    end = Ending(enabled=True, mode="append", length=2.0, picture="continue",
                 subs=[[0.0, 1.5, "구독해 주세요"]])
    r = export_capcut(main, 0.0, 6.0, [], [(1.0, 2.0, "말")], "문구", ExportOptions(layers=[ttl]),
                      draft_dir=tmp_path, ending=end)
    got = import_draft(r["path"], main, end)
    assert got["seg"] == (0.0, 6.0) and got["keeps"] == [[0.0, 6.0]]        # 엔딩 화면은 빼고
    assert [x[2] for x in got["subs"]] == ["말"]                             # 엔딩 자막은 빼고
    assert len(got["texts"]) == 1 and got["texts"][0]["track"] == "문구 ttl" and got["texts"][0]["whole"]


def test_frame_overlap(media, tmp_path):
    """캡컷이 배속 조각을 프레임에 맞추며 원본 시간이 살짝 겹치면 이어진 조각으로 본다 (순서 바뀜 경고 없음)."""
    main, _ = media
    r = export_capcut(main, 0.0, 6.0, [(2.5, 2.8)], [], "겹침", ExportOptions(speed=1.3), draft_dir=tmp_path)
    c = content(r["path"])
    v = next(t for t in c["tracks"] if t["name"] == "본편")["segments"]
    v[1]["source_timerange"]["start"] = 2_470_000
    save(r["path"], c)
    got = import_draft(r["path"], main)
    assert not got["skipped"] and len(got["keeps"]) == 1 and got["speed"] == 1.3


def test_wrong_source_and_listing(media, tmp_path):
    main, intro = media
    r = export_capcut(main, 0.0, 3.0, [], [], "다른 원본", draft_dir=tmp_path)
    with pytest.raises(CapCutError, match="원본 영상"):
        import_draft(r["path"], intro)
    assert [d["name"] for d in list_drafts(tmp_path)] == ["다른 원본"]
    with pytest.raises(CapCutError, match="draft_content"):
        import_draft(tmp_path / "없음", main)


def test_helpers():
    assert keep_markup("신입이 *절대* 하면 안 되는 질문", "신입이 절대 하면 \n안 되는 질문") == "신입이 *절대* 하면|안 되는 질문"
    assert keep_markup("남자가 *연애*", "남자가 연애") == "남자가 *연애*"
    assert keep_markup("원래 문구", "바뀐 문구") is None
    assert snap_speed(1.306) == 1.3 and snap_speed(1.0) == 1.0
    from core.capcut_export import text_params
    p = text_params(SubtitleStyle(position=20.0, size=72), 1080, 1920)
    y, cc = p["clip_settings"].transform_y, p["style"].size
    assert text_position(y, cc, 100) == (20.0, 72)                 # 캡컷으로 보낸 위치·크기를 그대로 되찾는다
    allsubs = [(0.0, 1.0, "앞"), (10.0, 11.0, "안"), (12.0, 13.0, "안2"), (30.0, 31.0, "뒤")]
    new, old = replace_subtitles(allsubs, [(10.5, 11.5, "새")], 9.0, 20.0)
    assert [x[2] for x in new] == ["앞", "새", "뒤"] and len(old) == 2


def test_edge_line_not_doubled():
    """구간 끝에 걸친 옛 줄(가운데가 구간 밖)이 가져온 마지막 줄과 같은 말이면 두 번 나오지 않는다."""
    current = [(10.0, 12.0, "미리미리"), (12.0, 16.0, "배출을 해야 된다"), (17.0, 18.0, "다음 이야기")]
    new = [(10.0, 12.0, "미리미리"), (12.0, 13.9, "배출을 해야 된다")]
    out, old = replace_subtitles(current, new, 9.0, 13.9)
    assert [x[2] for x in out] == ["미리미리", "배출을 해야 된다", "다음 이야기"]
    assert out[1][:2] == (12.0, 16.0)                    # 구간 밖 부분까지 그 줄로
    # 다른 말이 구간 끝에 걸쳐 있으면 구간 밖 부분만 남긴다
    out2, _ = replace_subtitles([(12.0, 16.0, "전혀 다른 문장입니다")], [(12.0, 13.9, "새 말")], 9.0, 13.9)
    assert out2 == [(12.0, 13.9, "새 말"), (13.9, 16.0, "전혀 다른 문장입니다")]
