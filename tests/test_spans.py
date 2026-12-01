"""자막 한 줄 안의 글자 일부만 꾸미기: 표시 넣기·지우기, ASS 태그, 줄 나누기·SRT에는 영향 없음."""
from core import spans
from core.compose import Plan
from core.export import ExportOptions, clip_events, clip_subs, layer_list, line_key
from core.style import SubtitleStyle, build_ass_layers
from core.subtitles import split_for_reels

K = line_key(1.0)
LS = {K: [{"t": "진짜", "n": 1, "style": {"color": "#FF0000", "size": 120, "bold": True, "junk": 1}}]}


def test_mark_find_strip():
    table, per_key = spans.span_index(LS)
    assert table == [{"color": "#FF0000", "size": 120, "bold": True}]
    m = spans.mark("진짜 이건 진짜 대박", per_key[K])
    assert spans.strip(m) == "진짜 이건 진짜 대박" and spans.vis_len(m) == len("진짜 이건 진짜 대박")
    assert m.index(spans.OPEN) == 6                                # 두 번째 '진짜'
    assert spans.mark("다른 문구", per_key[K]) == "다른 문구"          # 글자가 없어지면 무시
    assert spans.find("가나가나", "가", 5) == 2 and spans.find("abc", "z", 0) == -1


def test_ass_tags_and_restore():
    table, per_key = spans.span_index(LS)
    m = spans.mark("진짜 이건 진짜 대박", per_key[K])
    ass = spans.to_ass(m, table, SubtitleStyle(color="#FFFFFF", size=80, bold=False), 1.0)
    assert ass == "진짜 이건 {\\fs120.0\\1c&H0000FF&\\b1}진짜{\\fs80.0\\1c&HFFFFFF&\\b0} 대박"


def test_pipeline_marks_only_where_needed():
    o = ExportOptions(style=SubtitleStyle(max_chars=8, max_lines=2), line_spans=LS)
    plan = Plan(0.0, 10.0, [])
    rows = [(1.0, 3.0, "진짜 이건 진짜 대박")]
    marked = clip_events(rows, plan, o, marks=True)
    plain = clip_events(rows, plan, o)
    assert any(spans.OPEN in t for _, _, t, _ in marked) and not any(spans.OPEN in t for _, _, t, _ in plain)
    assert [spans.strip(t) for _, _, t, _ in marked] == [t for _, _, t, _ in plain]   # 줄 나누기는 똑같이
    assert not any(spans.OPEN in t for _, _, t in clip_subs(rows, plan, o))           # SRT·캡컷용은 글자만
    ass = build_ass_layers(marked, layer_list(o), spans=spans.span_index(o.line_spans)[0])
    assert "\\1c&H0000FF&" in ass and spans.OPEN not in ass


def test_split_ignores_marks():
    m = spans.OPEN + chr(spans.BASE) + "가나다라" + spans.CLOSE + " 마바사아"
    out = split_for_reels([(0.0, 2.0, m)], max_chars=9, max_lines=1)
    assert len(out) == 1 and spans.strip(out[0].text) == "가나다라 마바사아"
