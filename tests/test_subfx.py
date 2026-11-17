"""자막 꾸밈 (core.subfx): 테이프 느낌 자막바, 아래에서 올라오기."""
import re

from core import subfx
from core.style import EFFECTS, SubtitleStyle, build_ass_layers


def layer(style, effect="none", raw=False, z=0):
    return {"id": "main", "kind": "subs", "style": style, "effect": effect, "raw": raw, "z": z}


def dialogues(ass):
    return [ln for ln in ass.splitlines() if ln.startswith("Dialogue:")]


def test_plain_layers_unchanged():
    """띠·올라오기를 안 쓰면 예전과 똑같이 자막 한 개 = 이벤트 한 줄."""
    ass = build_ass_layers([(0.0, 2.0, "보통 자막", "main")], [layer(SubtitleStyle(), "fade")])
    d = dialogues(ass)
    assert len(d) == 1 and d[0].endswith(r"{\fad(250,200)}보통 자막") and "\\p1" not in ass
    assert not subfx.needs_fx(layer(SubtitleStyle(box=True)))          # 네모 박스는 예전 방식 그대로


def test_text_width_and_layout():
    st = SubtitleStyle(size=100, bold=False, position=20.0)          # 폰트 파일 없음 → 어림값
    assert subfx.text_width("가나다", st) == 3 * 86                    # 한글 한 자 = 크기의 0.86배
    assert subfx.text_width("가나다", SubtitleStyle(size=100, bold=False, scale_x=150)) == 3 * 86 * 1.5
    geo = subfx.layout(["윗줄", "아랫줄입니다"], st, 1080, 1920)
    assert (geo["x"], geo["y"], geo["an"], geo["lh"]) == (540, 1920 - 384, 2, 100)
    top, bottom = geo["rows"]
    assert bottom["bottom"] == geo["y"] and top["bottom"] == geo["y"] - 100 and bottom["w"] > top["w"]
    left = subfx.layout(["가나"], SubtitleStyle(size=100, bold=False, align="left", margin_x=10.0), 1080, 1920)
    assert left["x"] == 108 and left["rows"][0]["cx"] == 108 + 86      # 왼쪽 정렬: 여백에서 시작


def test_tape_bar():
    st = SubtitleStyle(size=90, color="#442D00", box=True, box_shape="tape", box_color="#D2AA63", box_opacity=1.0)
    ass = build_ass_layers([(0.0, 1.0, "윗줄\n아랫줄", "main")], [layer(st)])
    assert "Style: Default" in ass and ",1,0.0,0.0,2," in ass          # 글자는 테두리·그림자 없이 (띠는 도형으로)
    d = dialogues(ass)
    bars = [x for x in d if "\\p1" in x]
    text = [x for x in d if "\\p1" not in x]
    assert len(text) == 1 and text[0].endswith("윗줄\\N아랫줄") and d.index(text[0]) == len(d) - 1   # 글자가 띠 위에
    assert len(bars) == 2 * 5                                         # 줄마다 띠, 1초 = 0.3초 + 0.2초씩 다시 그림 (찌글찌글)
    assert all("\\1c&H63AAD2&" in b and "\\1a&H00&" in b and "\\an5" in b for b in bars)
    shapes = {b.split("\\p1}")[1] for b in bars[:5]}
    assert len(shapes) > 1                                            # 조각마다 가장자리 모양이 다르다
    nums = [float(v) for b in bars for v in re.findall(r"-?\d+", b.split("\\p1}")[1].split("{")[0])]
    assert min(nums) >= 0                                             # 도형 좌표는 음수가 없어야 자리가 맞는다
    # 같은 글자·같은 시각이면 언제나 같은 모양 (미리보기와 내보내기가 같게)
    assert ass == build_ass_layers([(0.0, 1.0, "윗줄\n아랫줄", "main")], [layer(st)])


def test_rise_by_word():
    assert "rise" in EFFECTS
    st = SubtitleStyle(size=100, outline=6)
    ass = build_ass_layers([(1.0, 4.0, "하나 둘\n셋", "main")], [layer(st, "rise")])
    d = dialogues(ass)
    rising, settled = d[:-1], d[-1]
    assert len(rising) == 3 and all("\\move(" in x and "\\clip(" in x for x in rising)     # 낱말마다 하나씩
    starts = [int(re.search(r"\\move\([^)]*,(\d+),\d+\)", x).group(1)) for x in rising]
    assert starts == sorted(starts) and starts[0] == 0 and starts[1] > 0                  # 차례로 출발
    # 문장은 그대로 두고 그 낱말만 보이게 → 자리가 보통 자막과 같다
    plain = [re.sub(r"\{[^}]*\}", "", x.split(",,", 2)[-1].split(",,")[-1]) for x in rising]
    assert all(p.endswith("하나 둘\\N셋") for p in plain)
    clips = [re.search(r"\\clip\(0,(-?\d+),1080,(-?\d+)\)", x).groups() for x in rising]
    assert clips[0] == clips[1] != clips[2]                                              # 가림막은 줄마다
    assert settled.endswith(",,하나 둘\\N셋") and "\\move" not in settled                  # 다 올라오면 보통 자막으로
    assert settled.split(",")[1] == rising[0].split(",")[2]                               # 끊김 없이 이어짐


def test_rise_whole_block_for_box_and_raw():
    box = build_ass_layers([(0.0, 2.0, "하나 둘", "main")], [layer(SubtitleStyle(box=True), "rise")])
    assert len(dialogues(box)) == 1 and "\\move(" in box                                  # 네모 박스는 덩어리째
    raw = build_ass_layers([(0.0, 2.0, r"앞 {\c&H0000FF&}강조", "main")], [layer(SubtitleStyle(), "rise", raw=True)])
    assert len(dialogues(raw)) == 1 and r"{\c&H0000FF&}강조" in raw                        # 강조색이 든 문구도


def test_tape_with_rise_and_short_cue():
    st = SubtitleStyle(box=True, box_shape="tape")
    ass = build_ass_layers([(0.0, 0.2, "아주 짧은 자막", "main")], [layer(st, "rise")])
    d = dialogues(ass)
    assert any("\\p1" in x and "\\fad(120,0)" in x for x in d)                            # 띠는 살짝 나타남
    assert all("\\move(" in x for x in d if "\\p1" not in x)                              # 너무 짧으면 올라온 채로 끝
