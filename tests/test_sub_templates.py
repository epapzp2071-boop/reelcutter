"""자막 템플릿: 캡컷 숫자 → 우리 스타일, 다시 넣을 때 레이어 이어받기, 캡컷 크기 변환 왕복.
템플릿 내용은 작업 폴더 파일에서 읽으므로 여기서는 만든 예시 묶음으로 확인한다."""
import json

from core import fontpack
from core import sub_templates as T
from core.capcut_export import text_params
from core.style import SubtitleStyle, cc_border_to_px, cc_to_px, line_ratio, px_border_to_cc, px_to_cc

PACK = {
    "title": "예시 템플릿",
    "positions": {"intro": 70, "main": 50, "point": 30},
    "fonts": {"고딕 B": "Sample Gothic Bold", "손글씨": "Sample Hand", "명조": "Sample Serif"},
    "substitute": {"없는 글꼴": "Sample Gothic Bold"},
    "original_names": {"없는 글꼴": "Missing Font"},
    "fallback": {"손글씨": "Sample Serif"},
    "manual": {"Sample Hand": ["샘플 손글씨", "https://example.com/hand"]},
    "downloads": {"SampleGothic-Bold.ttf": "https://example.com/a.ttf"},
    "templates": {
        "A": {"name": "박스", "desc": "설명",
              "intro": {"font": "없는 글꼴", "size": 30, "color": "#00FFFF", "stroke": 11},
              "main": {"font": "고딕 B", "size": 12, "color": "#000000", "box": "#00FFFF"},
              "point": {"font": "명조", "size": 15, "color": "#000000", "box": "#FFFF00", "box_alpha": 0.8}},
        "B": {"name": "그림자",
              "intro": {"font": "고딕 B", "size": 20, "color": "#FFFFFF", "shadow": 20},
              "main": {"font": "손글씨", "size": 11, "color": "#FFFFFF", "stroke": 10},
              "point": {"font": "명조", "size": 15, "color": "#FF00FF", "stroke": 9}},
    },
}


def test_cc_size_round_trip():
    assert line_ratio(None) == 1.35
    px = cc_to_px(15, None)
    assert round(px, 1) == round(15 * 6.4 * 1.35, 1) and round(px_to_cc(px, None), 3) == 15
    assert round(px_border_to_cc(cc_border_to_px(11, 30), 30), 3) == 11
    p = text_params(SubtitleStyle(size=int(round(cc_to_px(12, None))), outline=cc_border_to_px(10, 12)), 1080, 1920)
    assert p["style"].size == 12.0 and round(p["border"].width * 500) == 10   # 캡컷으로 보내면 템플릿 숫자 그대로


def test_load_from_file(tmp_path):
    f = tmp_path / T.FILE_NAME
    assert T.load(f) == {}                                         # 없으면 템플릿 기능 숨김
    f.write_text("{깨진", encoding="utf-8")
    assert T.load(f) == {}
    f.write_text(json.dumps(PACK, ensure_ascii=False), encoding="utf-8")
    assert T.load(f)["templates"]["A"]["name"] == "박스"
    assert fontpack.missing(tmp_path, pack=PACK) == ["SampleGothic-Bold.ttf"]
    assert fontpack.fonts_to_get({}) == {}


def test_all_templates_build():
    for tid, t in PACK["templates"].items():
        for role in T.ROLES:
            st = SubtitleStyle.from_dict(T.role_style(PACK, t[role], role, {}))
            assert 30 <= st.size <= 260 and not st.bold and st.position == PACK["positions"][role]
            assert st.box == bool(t[role].get("box")) and (st.outline > 0) == bool(t[role].get("stroke"))
            assert 4 <= st.max_chars <= 30


def test_fonts_resolve():
    d = T.role_style(PACK, PACK["templates"]["A"]["point"], "point", {"Sample Serif": {"file": None}},
                     base={"max_lines": 1})
    assert d["font_name"] == "Sample Serif" and d["box_color"] == "#FFFF00" and d["box_opacity"] == 0.8
    assert d["max_lines"] == 1                                     # 나머지는 원래 스타일 그대로
    assert T.resolve_font(PACK, "없는 글꼴", {}) == "Sample Gothic Bold"              # 구할 수 없으면 대신
    assert T.resolve_font(PACK, "없는 글꼴", {"Missing Font": {}}) == "Missing Font"   # 설치했으면 원래 글꼴
    have = {"Sample Serif": {"file": None}}
    assert T.resolve_font(PACK, "손글씨", have) == "Sample Serif"                    # 직접 받을 글꼴이 없으면 잠깐 대신
    assert T.resolve_font(PACK, "손글씨", {**have, "Sample Hand": {}}) == "Sample Hand"
    assert ("손글씨", "Sample Serif") in T.substituted(PACK, "B", have)
    assert T.manual_missing(PACK, "B", have) == [("샘플 손글씨", "https://example.com/hand")]
    assert T.manual_missing(PACK, "A", have) == []


def test_template_layers_keep_ids_and_text():
    main, intro, point = T.template_layers(PACK, "A", {}, {}, [], "썸네일 제목")
    assert intro["kind"] == "text" and point["kind"] == "subs" and intro["text"] == "썸네일 제목"
    assert main["font_name"] == "Sample Gothic Bold" and main["box_color"] == "#00FFFF"
    intro["id"], point["id"], intro["text"] = "i1", "p1", "내가 고친 *인트로*"
    _, intro2, point2 = T.template_layers(PACK, "B", {}, {}, [intro, point, {"id": "x", "kind": "subs"}], "다른 제목")
    assert (intro2["id"], point2["id"]) == ("i1", "p1") and intro2["text"] == "내가 고친 *인트로*"
    assert point2["style"]["color"] == "#FF00FF" and intro2["template"] == "B"


def test_fit_intro_long_title():
    _, intro, _ = T.template_layers(PACK, "A", {}, {}, [], "지금 기억 그대로 군대 다시 간다면 어떨까")
    full = T.role_style(PACK, PACK["templates"]["A"]["intro"], "intro", {})
    assert intro["style"]["size"] < full["size"]                   # 긴 제목은 두 줄 안에 들어가게 줄인다
    assert intro["style"]["size"] >= full["size"] * 0.5 - 1
