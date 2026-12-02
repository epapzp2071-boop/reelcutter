"""배경 박스 조절: 여백(높이·너비)·둥글기·범위. 기본값이면 예전 ASS 박스 그대로, 바꾸면 도형으로 그린다."""
from core import sub_templates as T
from core.capcut_export import text_params
from core.style import SubtitleStyle, box_pad, build_ass_layers, drawn_box
from core.subfx import box_rects, layout, round_rect


def _ass(st):
    return build_ass_layers([(0, 2, "첫 줄\n두 번째 줄이 길다", "main")],
                            [{"id": "main", "kind": "subs", "style": st, "effect": "none", "raw": False, "z": 0}])


def test_default_box_keeps_ass_box():
    st = SubtitleStyle(box=True)
    assert not drawn_box(st) and ",3," in _ass(st).split("Style: Default")[1].split("\n")[0]   # BorderStyle 3
    assert "\\p1" not in _ass(st)
    assert not drawn_box(SubtitleStyle(box=False, box_round=50))


def test_adjusted_box_is_drawn():
    st = SubtitleStyle(box=True, box_round=50, box_width=28)
    assert drawn_box(st)
    ass = _ass(st)
    assert ass.count("\\p1") == 2 and " b " in ass                 # 줄마다 둥근 박스 두 개
    px, py = box_pad(st)
    assert round(px / py, 2) == 2.0
    block = _ass(SubtitleStyle(box=True, box_mode="block"))
    assert block.count("\\p1") == 1


def test_box_rects_modes():
    lines = ["짧다", "이 줄은 더 길다"]
    for mode, n in (("line", 2), ("block", 1), ("full", 1)):
        st = SubtitleStyle(box=True, box_mode=mode)
        rects = box_rects(lines, st, layout(lines, st, 1080, 1920), 1080)
        assert len(rects) == n
    st = SubtitleStyle(box=True, box_mode="full")
    x, _, w, _ = box_rects(lines, st, layout(lines, st, 1080, 1920), 1080)[0]
    assert x == 0 and w == 1080
    assert round_rect(100, 40, 0).startswith("m 0 0 l 100 0") and " b " in round_rect(100, 40, 20)


def test_capcut_and_template_carry_box():
    st = SubtitleStyle(box=True, box_round=40, box_height=0, box_width=20)
    bg = text_params(st, 1080, 1920)["background"]
    assert (round(bg.round_radius, 2), round(bg.height, 2), round(bg.width, 2)) == (0.4, 0.0, 0.2)
    r = T.role_from_style(st.to_dict())
    assert (r["box_h"], r["box_w"], r["box_round"]) == (0.0, 20.0, 40.0)
    back = T.role_style({}, r, "point", {})
    assert (back["box_height"], back["box_width"], back["box_round"]) == (0.0, 20.0, 40.0)
