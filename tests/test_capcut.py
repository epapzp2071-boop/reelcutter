"""캡컷 초안 만들기 (pycapcut이 설치돼 있을 때만). 임시 폴더를 초안 폴더로 쓴다."""
import json
import shutil
import subprocess

import pytest

pytest.importorskip("pycapcut")
pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg 필요")

from core.capcut_export import CapCutError, export_capcut, text_params   # noqa: E402
from core.compose import Insert, Overlay                                    # noqa: E402
from core.export import ExportOptions                                       # noqa: E402
from core.style import SubtitleStyle                                        # noqa: E402


@pytest.fixture(scope="module")
def media(tmp_path_factory):
    d = tmp_path_factory.mktemp("캡컷 자료")

    def make(name, src, dur, size):
        p = d / name
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"{src}{':' if '=' in src else '='}size={size}:rate=30:duration={dur}",
                        "-f", "lavfi", "-i", f"sine=duration={dur}", "-c:v", "libx264", "-preset", "ultrafast",
                        "-c:a", "aac", "-shortest", str(p)], check=True)
        return p
    main = make("본편 영상.mp4", "testsrc2", 20, "1920x1080")
    intro = make("인트로.mp4", "color=c=red", 4, "1080x1920")
    img = d / "사진.png"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "color=c=blue:size=400x400",
                    "-frames:v", "1", str(img)], check=True)
    return main, intro, img


def tracks(draft):
    c = json.loads((draft / "draft_content.json").read_text(encoding="utf-8"))
    return c, {t["name"]: t["segments"] for t in c["tracks"]}


def test_draft_timeline(media, tmp_path):
    main, intro, img = media
    subs = [(1.0, 3.0, "첫 자막"), (5.0, 7.0, "둘째 자막"), (8.0, 9.0, "컷 안 자막")]
    r = export_capcut(main, 1.0, 12.0, [(7.5, 9.5)], subs, "테스트 릴스",
                      ExportOptions(speed=1.25, style=SubtitleStyle(box=True)),
                      inserts=[Insert(str(intro), at=4.0, length=2.0, src_in=1.0, audio=False)],
                      overlays=[Overlay(str(img), start=2.0, end=3.0)], draft_dir=tmp_path)
    c, t = tracks(r["path"])
    # 본편 11초 - 컷 2초 + 인트로 2초 = 11초, 1.25배속 → 8.8초
    assert c["duration"] == pytest.approx(8.8e6, abs=2) and c["canvas_config"]["height"] == 1920
    v = t["본편"]
    assert len(v) == 4 and all(s["speed"] == 1.25 for s in v)
    starts = [s["target_timerange"]["start"] for s in v]
    ends = [s["target_timerange"]["start"] + s["target_timerange"]["duration"] for s in v]
    assert starts[0] == 0 and starts[1:] == ends[:-1]              # 틈·겹침 없이 이어짐
    assert v[1]["source_timerange"] == {"start": 1_000_000, "duration": 2_000_000} and v[1]["volume"] == 0
    assert v[0]["clip"]["scale"]["x"] == pytest.approx(16 / 9 * 16 / 9, rel=1e-3)   # 가로 영상 → 9:16 꽉 채움
    assert len(t["덮기"]) == 1 and t["덮기"][0]["target_timerange"]["start"] == 800_000   # 본편 1초 / 1.25
    texts = t["자막"]
    assert len(texts) == 2                                        # 컷 안 자막은 빠짐
    assert texts[0]["target_timerange"]["start"] == 0 and texts[1]["target_timerange"]["start"] == 4_800_000   # (본편 4초 + 인트로 2초) / 1.25
    meta = json.loads((r["path"] / "draft_meta_info.json").read_text(encoding="utf-8"))
    assert meta["draft_name"] == "테스트 릴스" and meta["tm_duration"] == c["duration"]
    # 같은 이름이면 새 이름으로 (기존 초안 보호)
    assert export_capcut(main, 0, 5, [], [], "테스트 릴스", draft_dir=tmp_path)["name"] == "테스트 릴스 (2)"


def test_errors(media, tmp_path):
    main, _, _ = media
    with pytest.raises(CapCutError, match="초안 폴더"):
        export_capcut(main, 0, 5, [], [], "x", draft_dir=tmp_path / "없음")
    with pytest.raises(CapCutError, match="찾을 수 없습니다"):
        export_capcut(main, 0, 5, [], [], "x", inserts=[Insert("C:/없는/파일.mp4", at=1, length=1)], draft_dir=tmp_path)


def test_text_position():
    p = text_params(SubtitleStyle(position=20.0, size=72), 1080, 1920, lines=2)
    assert -1 < p["clip_settings"].transform_y < -0.4             # 화면 아래쪽
    assert "border" in p and "background" not in p


def test_draft_with_layers(media, tmp_path):
    """자막 레이어: 줄마다 고른 스타일은 '자막' 트랙에, 고정 문구는 레이어마다 따로 트랙 (강조 기호는 빼고)."""
    from core.export import line_key
    main = media[0]
    subs = [(1.0, 3.0, "첫 자막"), (5.0, 7.0, "둘째 자막")]
    big = {"id": "big", "kind": "subs", "style": SubtitleStyle(size=120, color="#FFE400").to_dict()}
    ttl = {"id": "ttl", "kind": "text", "text": "남자가 *연애하면*|살찌는 이유", "start": None, "end": None,
           "style": SubtitleStyle(position=75.0).to_dict()}
    r = export_capcut(main, 0.0, 8.0, [], subs, "레이어 릴스",
                      ExportOptions(layers=[big, ttl], line_layers={line_key(5.0): "big"}), draft_dir=tmp_path)
    c, t = tracks(r["path"])
    assert len(t["자막"]) == 2 and len(t["문구 ttl"]) == 1
    seg = t["문구 ttl"][0]
    assert seg["target_timerange"] == {"start": 0, "duration": 8_000_000}           # 영상 내내
    mats = {m["id"]: m for m in c["materials"]["texts"]}
    content = json.loads(mats[seg["material_id"]]["content"])["text"]
    assert content == "남자가 연애하면\n살찌는 이유"


def test_text_params_transform():
    p = text_params(SubtitleStyle(scale_x=150, angle=15, italic=True, align="right", opacity=0.5), 1080, 1920)
    cs, ts = p["clip_settings"], p["style"]
    assert (cs.rotation, cs.scale_x, cs.scale_y) == (15, 1.5, 1.0)
    assert ts.italic and ts.align == 2 and ts.alpha == 0.5
