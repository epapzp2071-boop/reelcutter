"""자막 한 줄 편집(나누기·줄바꿈·합치기·추가·삭제)과 자막 듣기 소리 조각."""
import shutil
import subprocess

import pytest

from core import sub_edit
from core.export import audio_clip
from core.ffmpeg_utils import media_info

SUBS = [(1.0, 5.0, "오늘은 첫 손님 이야기를 해볼게요"), (6.0, 8.0, "그날 비가 왔어요"), (12.0, 14.0, "끝")]


def test_split_by_char_ratio():
    out, second = sub_edit.split(SUBS, 0, 2)          # "오늘은 첫" / "손님 이야기를 해볼게요"
    a, b = out[0], out[1]
    assert a[2] == "오늘은 첫" and b[2] == "손님 이야기를 해볼게요" and second == b
    assert a[0] == 1.0 and b[1] == 5.0 and a[1] == b[0]
    assert a[1] == pytest.approx(1.0 + 4.0 * 4 / 14, abs=1e-3)   # 글자 수 4 : 10
    assert len(out) == 4 and out[2:] == SUBS[1:]
    # 한 어절짜리는 나누지 않는다
    assert sub_edit.split(SUBS, 2, 1)[0] == SUBS


def test_line_break_and_markers():
    out, cur = sub_edit.line_break(SUBS, 1, 2)
    assert cur == (6.0, 8.0, "그날 비가 | 왔어요") and len(out) == 3
    # 이미 줄바꿈 기호가 있는 자리에서 나누면 기호는 버린다
    out, _ = sub_edit.split([(0.0, 2.0, "가 나 | 다 라")], 0, 2)
    assert [x[2] for x in out] == ["가 나", "다 라"]


def test_merge_insert_update_delete():
    out, cur = sub_edit.merge_next(SUBS, 0)
    assert cur == (1.0, 8.0, "오늘은 첫 손님 이야기를 해볼게요 그날 비가 왔어요") and len(out) == 2
    assert sub_edit.merge_next(SUBS, 2)[0] == SUBS              # 마지막은 합칠 다음이 없음
    out, new = sub_edit.insert_after(SUBS, 1)                   # 8초부터, 다음 자막(12초) 전까지 최대 2초
    assert new == (8.0, 10.0, "새 자막") and out[2] == new
    out, new = sub_edit.insert_after(SUBS, 0, length=2.0)       # 틈이 1초뿐 → 다음 자막 시작까지
    assert new == (5.0, 6.0, "새 자막")
    out, new = sub_edit.insert_after([], None, at=3.0)
    assert out == [(3.0, 5.0, "새 자막")]
    out, cur = sub_edit.update(SUBS, 1, end=9.5, text="고친 문구")
    assert cur == (6.0, 9.5, "고친 문구")
    out, focus = sub_edit.delete(SUBS, 1)
    assert out == [SUBS[0], SUBS[2]] and focus == SUBS[2]
    assert sub_edit.delete(SUBS, 2)[1] == SUBS[1] and sub_edit.delete([SUBS[0]], 0)[1] is None


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg 필요")
def test_audio_clip(tmp_path):
    src = tmp_path / "원본 영상.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=320x240:rate=30:duration=6",
                    "-f", "lavfi", "-i", "sine=duration=6", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac",
                    "-shortest", str(src)], check=True)
    out = audio_clip(src, 2.0, 3.5, tmp_path / "sub_audio", pad=0.25)
    info = media_info(out)
    assert info["has_audio"] and info["width"] is None and abs(info["duration"] - 2.0) < 0.1
    assert audio_clip(src, 2.0, 3.5, tmp_path / "sub_audio", pad=0.25) == out      # 같은 구간은 다시 씀
    assert audio_clip(src, 0.1, 1.0, tmp_path / "sub_audio", pad=0.3).name.split("_")[-1].startswith("0.00")
