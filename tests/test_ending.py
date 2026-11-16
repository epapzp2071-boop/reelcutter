"""엔딩 멘트(뒤에 붙이기 / 마지막 부분 위에) + 썸네일."""
import re
import shutil
import subprocess

import pytest

from core.compose import Ending, Overlay, Plan
from core.export import ExportOptions, clip_subs, export_clip
from core.ffmpeg_utils import media_info
from core.style import SubtitleStyle
from core.subtitles import read_srt
from core.thumbnail import Thumbnail, render_thumbnail, title_markup

needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg 필요")
SUBS = [(1.0, 3.0, "첫 자막"), (6.0, 7.5, "마지막 자막")]


def test_ending_window():
    assert Ending().window(10.0) == (10.0, 10.0)                       # 꺼짐
    assert Ending(enabled=True, length=4).window(10.0) == (10.0, 14.0)
    assert Ending(enabled=True, length=4, mode="over").window(10.0) == (6.0, 10.0)
    assert Ending(enabled=True, length=20, mode="over").window(10.0) == (0.0, 10.0)
    e = Ending.from_dict({"enabled": True, "voice": "a.wav", "모르는값": 1})
    assert e.voice == "a.wav" and Ending.from_dict(e.to_dict()) == e


def test_ending_subs_timing():
    plan = Plan(0.0, 8.0, [], [], 2.0)                                   # 2배속 → 4초
    o = ExportOptions(speed=2.0)
    end = Ending(enabled=True, length=3.0, subs=[[0.0, 1.5, "구독 부탁드려요"], [1.5, 9.0, "다음 편에서 만나요"], [1, 1, ""]])
    ev = clip_subs(SUBS, plan, o, end)
    assert ev[0] == (0.5, 1.5, "첫 자막") and ev[1] == (3.0, 3.75, "마지막 자막")
    assert ev[2] == (4.0, 5.5, "구독 부탁드려요")
    assert ev[3] == (5.5, 7.0, "다음 편에서 만나요")                    # 엔딩 끝에서 잘림
    # 마지막 부분 위에: 엔딩 자막이 있으면 그 동안 본편 자막은 내린다
    over = Ending(enabled=True, length=1.0, mode="over", subs=[[0.0, 1.0, "엔딩"]])
    ev = clip_subs(SUBS, plan, o, over)
    assert ev == [(0.5, 1.5, "첫 자막"), (3.0, 4.0, "엔딩")]


@pytest.fixture(scope="module")
def media(tmp_path_factory):
    d = tmp_path_factory.mktemp("엔딩 자료")
    src = d / "원본 영상.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30:duration=12",
                    "-f", "lavfi", "-i", "sine=frequency=440:duration=12", "-c:v", "libx264", "-preset", "ultrafast",
                    "-c:a", "aac", "-shortest", str(src)], check=True)
    voice = d / "내 목소리.wav"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=1000:duration=2",
                    str(voice)], check=True)
    img = d / "엔딩 사진.png"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "color=c=blue:size=800x800",
                    "-frames:v", "1", str(img)], check=True)
    return src, voice, img


def loudness(path, start, dur):
    r = subprocess.run(["ffmpeg", "-hide_banner", "-ss", str(start), "-t", str(dur), "-i", str(path),
                        "-af", "volumedetect", "-f", "null", "-"], capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    m = re.search(r"mean_volume: (-?[\d.]+) dB", r.stderr)
    return float(m.group(1)) if m else -999.0


@needs_ffmpeg
@pytest.mark.parametrize("picture", ["continue", "freeze", "file"])
def test_export_append_ending(media, tmp_path, picture):
    src, voice, img = media
    end = Ending(enabled=True, length=3.0, picture=picture, file=str(img), bg_volume=0.0, voice=str(voice),
                 subs=[[0.0, 2.0, "구독과 좋아요"]])
    o = ExportOptions(preset="ultrafast", speed=1.25, width=540, height=960)
    res = export_clip(src, 1.0, 6.0, [], SUBS, tmp_path / f"엔딩_{picture}.mp4", o, ending=end,
                      overlays=[Overlay(str(img), 2.0, 3.0)])          # 덮기와 같이 써도 원본 경로가 섞이지 않게
    info = media_info(res["mp4"])
    assert res["duration"] == pytest.approx(4.0 + 3.0) and abs(info["duration"] - 7.0) < 0.1   # 5초/1.25 + 엔딩 3초
    subs = read_srt(res["srt"])
    assert (subs[-1].start, subs[-1].text) == (4.0, "구독과 좋아요")
    assert loudness(res["mp4"], 4.2, 1.5) > -30                         # 목소리
    assert loudness(res["mp4"], 6.3, 0.6) < -60                         # 목소리 끝난 뒤: 영상 소리 0


@needs_ffmpeg
def test_export_over_ending(media, tmp_path):
    src, voice, _ = media
    end = Ending(enabled=True, length=2.0, mode="over", bg_volume=0.0, voice="")
    res = export_clip(src, 0.0, 6.0, [], [], tmp_path / "over.mp4",
                      ExportOptions(preset="ultrafast", width=540, height=960), ending=end)
    assert res["duration"] == 6.0
    assert loudness(res["mp4"], 1.0, 2.0) > -30                         # 본편 소리 그대로
    assert loudness(res["mp4"], 4.3, 1.5) < -60                         # 마지막 2초는 소리 내림


def test_title_markup():
    m = title_markup("이것만 *알면 끝*", SubtitleStyle(color="#FFFFFF", max_chars=20), "#FF0000")
    assert m == "이것만 {\\c&H0000FF&}알면 끝{\\c&HFFFFFF&}"


@needs_ffmpeg
def test_render_thumbnail(media, tmp_path):
    src, _, img = media
    out = render_thumbnail(tmp_path / "썸네일.jpg", Thumbnail(text="제목 *강조*|둘째 줄"), src=src, src_t=2.0)
    assert (media_info(out)["width"], media_info(out)["height"]) == (1080, 1920)
    out2 = render_thumbnail(tmp_path / "사진 썸네일.png", Thumbnail(text="", source="image", image=str(img), darken=0))
    assert media_info(out2)["height"] == 1920


@needs_ffmpeg
def test_capcut_ending(media, tmp_path):
    pytest.importorskip("pycapcut")
    import json
    from core.capcut_export import export_capcut
    src, voice, _ = media
    end = Ending(enabled=True, length=3.0, picture="freeze", bg_volume=0.3, voice=str(voice), subs=[[0, 1, "끝인사"]])
    r = export_capcut(src, 1.0, 6.0, [], SUBS, "엔딩 테스트", ExportOptions(speed=1.25), draft_dir=tmp_path, ending=end)
    c = json.loads((r["path"] / "draft_content.json").read_text(encoding="utf-8"))
    t = {x["name"]: x["segments"] for x in c["tracks"]}
    assert c["duration"] == 7_000_000 and r["voice"] == 1
    last = t["본편"][-1]
    assert last["target_timerange"] == {"start": 4_000_000, "duration": 3_000_000} and last["speed"] == 1.0
    assert t["엔딩 목소리"][0]["target_timerange"] == {"start": 4_000_000, "duration": 2_000_000}
    assert t["자막"][-1]["target_timerange"]["start"] == 4_000_000
    # 마지막 부분 위에: 엔딩 시작에서 조각이 나뉘고 뒤쪽 소리만 줄어든다
    over = Ending(enabled=True, length=1.0, mode="over", bg_volume=0.25)
    r = export_capcut(src, 1.0, 6.0, [], [], "엔딩 위에", ExportOptions(), draft_dir=tmp_path, ending=over)
    c = json.loads((r["path"] / "draft_content.json").read_text(encoding="utf-8"))
    v = next(x["segments"] for x in c["tracks"] if x["name"] == "본편")
    assert [s["volume"] for s in v] == [1.0, 0.25] and v[1]["target_timerange"]["start"] == 4_000_000


@needs_ffmpeg
def test_export_fast_ending(media, tmp_path):
    """⏩ 원본 빨리감기 엔딩: 원본 6~10초(4초)를 2초에 (2배... 여기선 4초÷2초 = 2배가 아니라 ff_speed 배)."""
    src, _, _ = media
    end = Ending(enabled=True, length=1.0, picture="fast", src_in=6.0, ff_speed=4.0, bg_volume=0.5)
    res = export_clip(src, 1.0, 5.0, [], SUBS, tmp_path / "빨리감기.mp4",
                      ExportOptions(preset="ultrafast", width=540, height=960), ending=end)
    assert res["duration"] == pytest.approx(5.0) and abs(media_info(res["mp4"])["duration"] - 5.0) < 0.1   # 4초 + 엔딩 1초
    assert loudness(res["mp4"], 4.2, 0.6) > -40                         # 빨라진 원본 소리 (50%)
    with pytest.raises(Exception, match="모자랍니다"):                   # 원본(12초)을 넘으면 알려 줌
        export_clip(src, 1.0, 5.0, [], [], tmp_path / "x.mp4", ExportOptions(preset="ultrafast"),
                    ending=Ending(enabled=True, length=2.0, picture="fast", src_in=6.0, ff_speed=8.0))


def test_fast_ending_graph():
    from core.compose import Plan
    from core.export import build_graph
    end = Ending(enabled=True, length=2.0, picture="fast", src_in=30.0, ff_speed=8.0, bg_volume=0.3)
    info = {"width": 1920, "height": 1080, "fps": 30, "has_audio": True, "duration": 100}
    inputs, g = build_graph(Plan(0, 10, []), ExportOptions(), info, [], [], None, None, ending=end, src_file="a.mp4")
    assert inputs[-1][:4] == ["-ss", "30.000", "-t", "16.100"]       # 원본 16초를 읽어
    assert "setpts=(PTS-STARTPTS)/8" in g and "atempo=2.0,atempo=2.0,atempo=2" in g   # 8배로


@needs_ffmpeg
def test_capcut_fast_ending(media, tmp_path):
    pytest.importorskip("pycapcut")
    import json
    from core.capcut_export import export_capcut
    src, _, _ = media
    end = Ending(enabled=True, length=1.0, picture="fast", src_in=6.0, ff_speed=4.0, bg_volume=0.3)
    r = export_capcut(src, 1.0, 5.0, [], [], "빨리감기 엔딩", ExportOptions(), draft_dir=tmp_path, ending=end)
    c = json.loads((r["path"] / "draft_content.json").read_text(encoding="utf-8"))
    last = next(x["segments"] for x in c["tracks"] if x["name"] == "본편")[-1]
    assert last["target_timerange"] == {"start": 4_000_000, "duration": 1_000_000}
    assert last["source_timerange"] == {"start": 6_000_000, "duration": 4_000_000} and last["speed"] == 4.0
