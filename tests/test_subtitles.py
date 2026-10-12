import pytest

from core.subtitles import Sub, compose_srt, parse_srt, read_srt, split_for_reels, to_prompt_text
from core.timeline import segment_subs

SAMPLE = """1
00:00:01,000 --> 00:00:03,500
안녕하세요 여러분

2
00:00:03,200 --> 00:00:05,000
오늘은 첫 손님 이야기를 해볼게요

3
00:00:06,000 --> 00:00:07,000


4
00:00:08,000 --> 00:00:09,000
끝
"""


@pytest.mark.parametrize("enc", ["utf-8-sig", "utf-8", "cp949"])
def test_read_encodings(tmp_path, enc):
    p = tmp_path / f"자막_{enc}.srt"
    p.write_bytes(SAMPLE.replace("\n", "\r\n").encode(enc))
    subs = read_srt(p)
    assert [s.text for s in subs] == ["안녕하세요 여러분", "오늘은 첫 손님 이야기를 해볼게요", "끝"]
    assert subs[0].end == 3.2          # 다음 자막과 겹침 → 끝을 당김


def test_roundtrip():
    subs = parse_srt(SAMPLE)
    again = parse_srt(compose_srt(subs))
    assert again == subs


def test_prompt_text():
    subs = [Sub(125.4, 129.1, "첫 문장")]
    assert to_prompt_text(subs) == "[1] 00:02:05.400-00:02:09.100 첫 문장"


def test_split_short_stays():
    out = split_for_reels([Sub(0, 2, "짧은 자막")])
    assert out == [Sub(0, 2, "짧은 자막")]


def test_split_two_lines():
    out = split_for_reels([Sub(0, 2, "오늘은 첫 손님 이야기를 해볼게요")])
    assert len(out) == 1
    assert all(len(l) <= 16 for l in out[0].text.split("\n"))
    assert out[0].text.count("\n") == 1


def test_split_long_by_char_ratio():
    text = "가나다라마바사아 자차카타파하가나 다라마바사아자차 카타파하가나다라 마바사"
    out = split_for_reels([Sub(10, 20, text)], max_chars=8, max_lines=2)
    assert len(out) == 3
    assert out[0].start == 10 and out[-1].end == 20
    for a, b in zip(out, out[1:]):
        assert a.end == b.start
    for s in out:
        assert s.text.count("\n") <= 1 and all(len(l) <= 8 for l in s.text.split("\n"))
    # 앞 두 조각은 16자씩, 마지막은 3자 → 시간 비율 16:16:3
    assert out[0].end == pytest.approx(10 + 10 * 16 / 35, abs=0.001)


def test_long_word_hard_break():
    out = split_for_reels([Sub(0, 1, "가" * 20)], max_chars=16)
    assert out[0].text.split("\n") == ["가" * 16, "가" * 4]


def test_subs_with_cuts():
    subs = [s.as_tuple() for s in parse_srt(SAMPLE)]
    res = segment_subs(subs, 0, 10, [(3.2, 3.8)])
    assert res[0] == (1.0, 3.2, "안녕하세요 여러분")
    assert res[1] == (3.2, 4.4, "오늘은 첫 손님 이야기를 해볼게요")
