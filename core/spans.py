"""자막 한 줄 안의 글자 일부만 꾸미기 (프리미어에서 글자를 드래그해 색·글꼴을 바꾸는 것).
저장: clip["line_spans"] = {line_key: [{"t": 꾸민 글자, "n": 그 글자가 줄에서 몇 번째로 나오는지(0부터), "style": {...}}]}
  — 글자 위치 대신 글자 자체로 찾아서, 문구를 조금 고쳐도 그 글자가 남아 있으면 그대로 꾸며진다 (없어지면 그냥 무시).
처리: 자막을 화면 단위로 나누기 전에 글자 앞뒤에 표시 문자(유니코드 개인 영역)를 넣고, ASS를 만들 때 그 자리를 꾸밈 태그로 바꾼다.
SRT·캡컷에는 표시를 지우고 글자만 넣는다."""
import re

from core.style import SubtitleStyle, ass_color

OPEN, CLOSE, BASE = "", "", 0xE100
MARKS = re.compile("[-]")
FIELDS = ("color", "font_name", "font_file", "size", "bold", "italic", "underline", "outline", "outline_color")


def strip(text: str) -> str:
    return MARKS.sub("", str(text))


def vis_len(text: str) -> int:
    """표시 문자를 뺀 글자 수 (줄 나누기·시간 나누기용)."""
    return len(strip(text))


def clean_style(style: dict | None) -> dict:
    return {k: v for k, v in (style or {}).items() if k in FIELDS and v is not None}


def span_index(line_spans: dict | None):
    """→ (꾸밈 목록 [style], {line_key: [(글자, n, 번호)]}). 같은 입력이면 같은 번호."""
    table, per_key = [], {}
    for k in sorted(line_spans or {}):
        for sp in line_spans[k] or []:
            st = clean_style(sp.get("style"))
            t = str(sp.get("t") or "")
            if not t.strip() or not st:
                continue
            per_key.setdefault(k, []).append((t, int(sp.get("n") or 0), len(table)))
            table.append(st)
    return table, per_key


def find(text: str, t: str, n: int) -> int:
    """text에서 t가 n번째(0부터) 나오는 자리. n번째가 없으면 마지막 것, 아예 없으면 -1."""
    pos, found = -1, []
    while True:
        pos = text.find(t, pos + 1)
        if pos < 0:
            break
        found.append(pos)
    if not found:
        return -1
    return found[min(n, len(found) - 1)]


def mark(text: str, items) -> str:
    """items [(글자, n, 번호)] 자리에 표시를 넣는다. 겹치는 꾸밈은 앞의 것만."""
    ranges = []
    for t, n, idx in items or []:
        a = find(text, t, n)
        if a < 0:
            continue
        b = a + len(t)
        if any(a < y and b > x for x, y, _ in ranges):
            continue
        ranges.append((a, b, idx))
    for a, b, idx in sorted(ranges, reverse=True):
        text = text[:a] + OPEN + chr(BASE + idx) + text[a:b] + CLOSE + text[b:]
    return text


def _bgr(hex_rgb: str) -> str:
    """#RRGGBB → &HBBGGRR& (ASS 글자 안 색 태그)."""
    return "&H" + ass_color(hex_rgb)[4:] + "&"


def _tags(st: dict, k: float) -> str:
    out = []
    if "font_name" in st:
        out.append("\\fn" + str(st["font_name"]))
    if "size" in st:
        out.append(f"\\fs{float(st['size']) * k:.1f}")
    if "color" in st:
        out.append("\\1c" + _bgr(st["color"]))
    if "outline_color" in st:
        out.append("\\3c" + _bgr(st["outline_color"]))
    if "outline" in st:
        out.append(f"\\bord{float(st['outline']) * k:.1f}")
    if "bold" in st:
        out.append(f"\\b{1 if st['bold'] else 0}")
    if "italic" in st:
        out.append(f"\\i{1 if st['italic'] else 0}")
    if "underline" in st:
        out.append(f"\\u{1 if st['underline'] else 0}")
    return "".join(out)


def to_ass(text: str, table: list, base: SubtitleStyle, k: float) -> str:
    """ass_text로 바꾼 문구 안의 표시 → 꾸밈 태그. 꾸밈이 끝나면 바꾼 칸만 원래 스타일 값으로 되돌린다
    (\\r을 쓰면 효과 애니메이션까지 풀려서)."""
    out, cur, i = [], None, 0
    while i < len(text):
        c = text[i]
        if c == OPEN and i + 1 < len(text):
            idx = ord(text[i + 1]) - BASE
            cur = table[idx] if 0 <= idx < len(table) else None
            if cur:
                out.append("{" + _tags(cur, k) + "}")
            i += 2
            continue
        if c == CLOSE:
            if cur:
                back = {f: getattr(base, f) for f in cur if f != "font_file" and hasattr(base, f)}
                if base.box:                                # 박스 스타일은 테두리 값이 박스 여백이라 건드리지 않는다
                    back.pop("outline", None)
                out.append("{" + _tags(back, k) + "}")
            cur = None
            i += 1
            continue
        if not MARKS.match(c):
            out.append(c)
        i += 1
    return "".join(out)
