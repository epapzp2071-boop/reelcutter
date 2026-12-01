"""자막 줄마다 바꾼 모양 (프리미어의 캡션 스타일 덮어쓰기): 트랙 스타일 위에 그 줄만 덮는다."""
from core import sub_templates as T
from core.compose import Plan
from core.export import ExportOptions, clip_events, layer_list, line_key, line_layer_id, override_id
from core.style import SubtitleStyle, build_ass_layers


def _opts(**kw):
    return ExportOptions(style=SubtitleStyle(color="#FFFFFF", size=80), **kw)


def test_override_makes_its_own_layer():
    k = line_key(2.0)
    o = _opts(line_styles={k: {"color": "#FF0000", "size": 120, "effect": "pop", "nope": 1}})
    lid = line_layer_id(o, 2.0)
    assert lid == override_id("main", {"color": "#FF0000", "size": 120, "effect": "pop"}) and lid.startswith("main~s")
    assert line_layer_id(o, 5.0) == "main"                         # 다른 줄은 트랙 스타일 그대로
    L = next(x for x in layer_list(o) if x["id"] == lid)
    assert L["style"].color == "#FF0000" and L["style"].size == 120 and L["effect"] == "pop"
    assert L["style"].font_name == o.style.font_name               # 안 바꾼 칸은 트랙 스타일에서
    plan = Plan(0.0, 10.0, [])
    ev = clip_events([(2.0, 3.0, "빨강"), (5.0, 6.0, "그대로")], plan, o)
    assert {(t, l) for _, _, t, l in ev} == {("빨강", lid), ("그대로", "main")}
    ass = build_ass_layers(ev, layer_list(o))
    assert "\\fscx70" in ass                                       # 그 줄만 톡 튀어나오기 효과


def test_override_on_top_of_layer_and_same_look_shares_layer():
    big = {"id": "big", "kind": "subs", "style": SubtitleStyle(size=120, color="#FFE400").to_dict(), "effect": "fade"}
    ov = {"color": "#00FF00"}
    o = _opts(layers=[big], line_layers={line_key(1.0): "big", line_key(4.0): "big"},
              line_styles={line_key(1.0): ov, line_key(4.0): dict(ov)})
    a, b = line_layer_id(o, 1.0), line_layer_id(o, 4.0)
    assert a == b == override_id("big", ov)                        # 같은 모양이면 레이어 하나
    L = next(x for x in layer_list(o) if x["id"] == a)
    assert L["style"].size == 120 and L["style"].color == "#00FF00" and L["effect"] == "fade"
    assert sum(1 for x in layer_list(o) if x["id"] == a) == 1
    # 레이어를 숨기면 기본 자막 위에 덮는다
    o2 = _opts(layers=[{**big, "enabled": False}], line_layers={line_key(1.0): "big"}, line_styles={line_key(1.0): ov})
    assert line_layer_id(o2, 1.0) == override_id("main", ov)
    assert any(x["id"] == override_id("main", ov) for x in layer_list(o2))


def test_template_round_trip_and_merge(tmp_path):
    st = SubtitleStyle(font_name="X", size=100, color="#123456", outline=4.0, outline_color="#FFFFFF", shadow=3,
                       shadow_opacity=0.4, position=40.0, bold=True).to_dict()
    r = T.role_from_style(st, "pop")
    assert r["color"] == "#123456" and r["stroke_color"] == "#FFFFFF" and r["bold"] and r["effect"] == "pop"
    back = T.role_style({}, r, "main", {})
    assert abs(back["size"] - 100) <= 1 and abs(back["outline"] - 4.0) < 0.2 and back["position"] == 40.0
    assert back["outline_color"] == "#FFFFFF" and back["bold"]
    entry = T.from_current("내 것", st, [], "none")
    assert entry["name"] == "내 것" and entry["point"]["color"] == "#FFE400" and entry["intro"]["size"] > entry["main"]["size"]
    pack, tid = T.add({}, entry)
    p = T.save(pack, tmp_path / T.FILE_NAME)
    assert T.load(p)["templates"][tid]["name"] == "내 것"
    merged, n = T.merge(T.load(p), {"templates": {tid: entry, "bad": {"name": "x"}}, "fonts": {"a": "b"}})
    assert n == 1 and len(merged["templates"]) == 2 and merged["fonts"] == {"a": "b"}   # 같은 번호는 새 번호로, 깨진 건 버림
    assert T.remove(merged, tid)["templates"].keys() == {k for k in merged["templates"] if k != tid}
    try:
        T.merge({}, {"no": 1})
        assert False
    except ValueError:
        pass
