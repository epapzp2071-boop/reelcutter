"""한글 경로 원본 → 9:16 + 자막 mp4. ffmpeg로 합성 영상을 만들어 실제로 내보낸다."""
import shutil
import subprocess

import pytest

from core.compose import Insert, Overlay
from core.export import ExportOptions, export_clip, preview_options
from core.ffmpeg_utils import media_info
from core.subtitles import read_srt

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg 필요")


@pytest.fixture(scope="module")
def src(tmp_path_factory):
    d = tmp_path_factory.mktemp("원본 영상")
    p = d / "테스트 원본.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30:duration=12",
                    "-f", "lavfi", "-i", "sine=frequency=440:duration=12", "-c:v", "libx264", "-preset", "ultrafast",
                    "-c:a", "aac", "-shortest", str(p)], check=True)
    return p


SUBS = [(1.0, 3.0, "안녕하세요 여러분 오늘은 첫 손님 이야기를 해볼게요"), (4.5, 6.5, "컷 뒤 자막"), (8.0, 9.5, "끝")]
CUTS = [(3.2, 4.2), (7.0, 7.5)]


@pytest.mark.parametrize("fill", ["crop", "blur"])
def test_export_9x16_with_subs(src, tmp_path, fill):
    out = tmp_path / "결과 폴더" / f"릴스_{fill}.mp4"
    o = ExportOptions(fill=fill, preset="ultrafast")
    seen = []
    res = export_clip(src, 2.0, 10.0, CUTS, SUBS, out, o, progress=seen.append)
    info = media_info(out)
    assert (info["width"], info["height"]) == (1080, 1920)
    assert info["has_audio"] and abs(info["fps"] - 30) < 0.01
    assert abs(info["duration"] - 6.5) < 0.1            # 8초 - 컷 1.5초
    assert res["duration"] == 6.5 and seen[-1] == 1.0
    subs = read_srt(res["srt"])
    assert subs[0].start == 0.0                          # 구간 시작 = 0
    assert all("\n" not in s.text or len(s.text.split("\n")) <= 2 for s in subs)


def test_preview_and_original(src, tmp_path):
    res = export_clip(src, 0, 5, [], SUBS, tmp_path / "p.mp4", preview_options())
    assert (media_info(res["mp4"])["width"], media_info(res["mp4"])["height"]) == (540, 960)
    res = export_clip(src, 0, 5, [], [], tmp_path / "o.mp4", ExportOptions(aspect="original", preset="ultrafast"))
    assert (media_info(res["mp4"])["width"], media_info(res["mp4"])["height"]) == (1280, 720)


def _make(path, src, dur, size="640x360", audio=True):
    sep = ":" if "=" in src else "="              # "color=c=red" → 옵션 이어붙이기
    cmd = ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"{src}{sep}size={size}:rate=30:duration={dur}"]
    if audio:
        cmd += ["-f", "lavfi", "-i", f"sine=frequency=880:duration={dur}", "-c:a", "aac"]
    subprocess.run(cmd + ["-c:v", "libx264", "-preset", "ultrafast", "-shortest", str(path)], check=True)
    return path


def test_insert_and_overlay(src, tmp_path):
    d = tmp_path / "추가 자료"
    d.mkdir()
    ins_v = _make(d / "끼워넣기 영상.mp4", "color=c=red", 3, audio=True)
    ins_mute = _make(d / "무음 영상.mp4", "color=c=green", 2, size="720x1280", audio=False)
    img = d / "사진.png"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "color=c=blue:size=400x400",
                    "-frames:v", "1", str(img)], check=True)
    broll = _make(d / "B롤.mp4", "testsrc", 5, audio=False)
    inserts = [Insert(str(ins_v), at=4.5, length=2.0, src_in=0.5), Insert(str(img), at=2.0, length=1.5),
               Insert(str(ins_mute), at=10.0, length=2.0, audio=True)]
    overlays = [Overlay(str(broll), start=8.0, end=9.5, src_in=1.0), Overlay(str(img), start=5.0, end=6.0)]
    out = tmp_path / "합성.mp4"
    res = export_clip(src, 2.0, 10.0, CUTS, SUBS, out, ExportOptions(preset="ultrafast"),
                      inserts=inserts, overlays=overlays)
    info = media_info(out)
    assert abs(info["duration"] - (6.5 + 5.5)) < 0.15 and res["duration"] == pytest.approx(12.0)
    assert (info["width"], info["height"]) == (1080, 1920) and info["has_audio"]
    assert abs(info["fps"] - 30) < 0.01
    # 사진(1.5초)이 맨 앞 → 첫 자막은 1.5초 뒤로 밀림
    subs = read_srt(res["srt"])
    assert subs[0].start == pytest.approx(1.5)


def _color_at(path, t):
    r = subprocess.run(["ffmpeg", "-v", "error", "-ss", str(t), "-i", str(path), "-frames:v", "1",
                        "-vf", "crop=8:8:300:200,scale=1:1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                       capture_output=True, check=True)
    return tuple(r.stdout[:3])


def test_insert_content_order(tmp_path):
    main = _make(tmp_path / "본편.mp4", "color=c=white", 6)
    red = _make(tmp_path / "빨강.mp4", "color=c=red", 2)
    blue = _make(tmp_path / "파랑.mp4", "color=c=blue", 4, audio=False)
    out = tmp_path / "순서.mp4"
    export_clip(main, 0, 6, [], [], out, ExportOptions(preset="ultrafast"),
                inserts=[Insert(str(red), at=2.0, length=1.0)], overlays=[Overlay(str(blue), start=4.0, end=5.0)])
    white, r, b = _color_at(out, 1.0), _color_at(out, 2.5), _color_at(out, 5.5)
    assert min(white) > 200                       # 본편
    assert r[0] > 200 and r[1] < 60               # 끼워넣은 빨강 (2~3초)
    assert b[2] > 200 and b[0] < 60               # 덮은 파랑 (본편 4~5 → 릴스 5~6초)
    assert min(_color_at(out, 6.5)) > 200         # 덮기 끝나면 다시 본편


def test_atempo_chain():
    from core.export import atempo_chain
    assert atempo_chain(1.5) == "atempo=1.5"
    assert atempo_chain(3.0) == "atempo=2.0,atempo=1.5"
    assert atempo_chain(0.25) == "atempo=0.5,atempo=0.5"


def test_speed_export(src, tmp_path):
    out = tmp_path / "배속.mp4"
    res = export_clip(src, 2.0, 10.0, CUTS, SUBS, out, ExportOptions(preset="ultrafast", speed=1.5))
    info = media_info(out)
    assert res["duration"] == pytest.approx(6.5 / 1.5, abs=0.01)
    assert abs(info["duration"] - 6.5 / 1.5) < 0.1 and abs(info["fps"] - 30) < 0.01
    subs = read_srt(res["srt"])
    assert subs[-1].end <= 6.5 / 1.5 + 0.01                     # 자막도 배속만큼 당겨짐


def _probe_color(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                        "stream=color_transfer,color_primaries,color_space", "-of", "csv=p=0", str(path)],
                       capture_output=True, text=True, check=True)
    return r.stdout.strip()


def test_hdr_source_is_tonemapped_to_sdr(tmp_path):
    hdr = tmp_path / "휴대폰 HDR.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30:duration=2",
                    "-f", "lavfi", "-i", "sine=duration=2", "-c:v", "libx265", "-preset", "ultrafast",
                    "-x265-params", "log-level=error:colorprim=bt2020:transfer=arib-std-b67:colormatrix=bt2020nc",
                    "-pix_fmt", "yuv420p10le",
                    "-color_trc", "arib-std-b67", "-color_primaries", "bt2020", "-colorspace", "bt2020nc",
                    "-c:a", "aac", "-shortest", str(hdr)], check=True)
    assert media_info(hdr)["color_transfer"] == "arib-std-b67"
    out = export_clip(hdr, 0, 2, [], [(0.2, 1.5, "에이치디알")], tmp_path / "sdr.mp4",
                      ExportOptions(preset="ultrafast"),
                      inserts=[Insert(str(hdr), at=1.0, length=0.5)])["mp4"]
    assert _probe_color(out) == "bt709,bt709,bt709"
    from core.export import render_style_frame
    assert render_style_frame(hdr, 1.0, "미리보기", tmp_path / "f.png").exists()
