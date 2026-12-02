"""자막 꾸밈: 테이프 느낌 자막바(찌글찌글한 띠)와 '아래에서 올라오기' 효과.
둘 다 ASS(libass)만으로 그린다 — 띠는 글자 너비를 재서 도형(\\p1)으로, 올라오기는 낱말마다 \\move + \\clip(가림막)으로.
글자 뒤 띠와 올라오기 움직임을 자막 엔진(ASS 도형·이동·가림)으로 직접 그린다.

좌표는 자막 스타일과 같은 기준: 화면 아래에서 position%, 가운데/왼쪽/오른쪽 정렬, 줄 높이 = 글자 크기 × 세로 늘이기."""
import random
import re
import zlib
from functools import lru_cache
from pathlib import Path

from core.style import REF_H, SubtitleStyle, ass_bgr, ass_time, box_pad, drawn_box, effect_tag

TAPE_STEP = 0.2            # 띠 가장자리를 다시 그리는 간격(초) — 찌글찌글 움직임
TAPE_SHAPES = 5            # 번갈아 쓰는 모양 수
RISE_WORD = 0.26           # 낱말 하나가 올라오는 시간(초)
RISE_GAP = 0.12            # 다음 낱말이 출발하는 간격(초, 자막이 짧으면 줄어듦)


# ── 글자 너비 재기 (libass와 같은 크기 규칙) ──────────────────────────

@lru_cache(maxsize=32)
def font_metrics(font_file: str | None, font_name: str = "") -> dict | None:
    """폰트 파일의 글자 폭 표: {"units": 글자 크기 1에 해당하는 단위 수, "adv": {코드: 폭}, "avg": 평균 폭}.
    libass는 글자 크기를 '윗선+아랫선(OS/2 win)' 높이에 맞추므로 units = usWinAscent + usWinDescent."""
    if not font_file or not Path(font_file).is_file():
        return None
    try:
        import logging

        from fontTools.ttLib import TTCollection, TTFont
        logging.getLogger("fontTools").setLevel(logging.ERROR)
        path = str(font_file)
        if Path(path).suffix.lower() in (".ttc", ".otc"):
            fonts = TTCollection(path, lazy=True).fonts
            font = next((f for f in fonts if font_name and font_name in (f["name"].getDebugName(4), f["name"].getDebugName(1))),
                        fonts[0])
        else:
            font = TTFont(path, lazy=True, fontNumber=0)
        os2, hhea = font["OS/2"], font["hhea"]
        units = (os2.usWinAscent + os2.usWinDescent) or (hhea.ascent - hhea.descent) or font["head"].unitsPerEm
        cmap, hmtx = font.getBestCmap() or {}, font["hmtx"].metrics
        adv = {cp: hmtx[g][0] for cp, g in cmap.items() if g in hmtx}
        return {"units": units, "adv": adv, "avg": sum(adv.values()) / max(1, len(adv))} if adv else None
    except Exception:
        return None


def text_width(text: str, st: SubtitleStyle, k: float = 1.0) -> float:
    """한 줄의 너비(px, 화면 좌표). 폰트 파일이 없으면 한글 = 글자 크기의 0.86배 등으로 어림한다."""
    size = st.size * k
    m = font_metrics(st.font_file, st.font_name)
    if m:
        w = sum(m["adv"].get(ord(c), m["avg"]) for c in text) * size / m["units"]
    else:
        w = sum((0.30 if c == " " else 0.86 if ord(c) > 0x2E7F else 0.50) * size for c in text)
    return w * st.scale_x / 100 + st.spacing * k * len(text) + (size * 0.012 * len(text) if st.bold else 0)


def strip_tags(text: str) -> str:
    return re.sub(r"\{[^}]*\}", "", text)


def layout(lines: list[str], st: SubtitleStyle, play_w: int, play_h: int) -> dict:
    """자막 덩어리의 자리: 기준점 (x, y) = 아랫면, 줄 높이 lh, 줄마다 {"w", "cx", "top", "bottom"} (위 줄부터)."""
    k = play_h / REF_H
    margin_lr, margin_v = round(play_w * st.margin_x / 100), round(play_h * st.position / 100)
    an = {"left": 1, "right": 3}.get(st.align, 2)
    x = {1: margin_lr, 3: play_w - margin_lr}.get(an, play_w / 2)
    y = play_h - margin_v
    lh = st.size * k * st.scale_y / 100
    rows = []
    for i, ln in enumerate(lines):
        w = text_width(strip_tags(ln), st, k)
        bottom = y - (len(lines) - 1 - i) * lh
        cx = {1: x + w / 2, 3: x - w / 2}.get(an, x)
        rows.append({"w": w, "cx": cx, "top": bottom - lh, "bottom": bottom})
    return {"x": x, "y": y, "an": an, "lh": lh, "k": k, "rows": rows}


def _alpha(opacity: float) -> str:
    return f"{round((1 - max(0.0, min(1.0, opacity))) * 255):02X}"


# ── 테이프 느낌 자막바 ───────────────────────────────────────────

def tape_drawing(w: float, h: float, seed: int) -> str:
    """가운데가 (0,0)인 찌글찌글한 띠 도형 (ASS 그리기 명령). 위아래는 물결, 양 끝은 삐뚤게 뜯긴 모양."""
    rnd = random.Random(seed)
    amp = h * 0.055
    n = max(6, round(w / (h * 0.22)))

    def wave(count):
        raw = [rnd.uniform(-1, 1) for _ in range(count + 1)]
        return [(raw[max(0, i - 1)] + 2 * raw[i] + raw[min(count, i + 1)]) / 4 * 2 for i in range(count + 1)]   # 부드럽게
    top, bot = wave(n), wave(n)
    xs = [-w / 2 + w * i / n for i in range(n + 1)]
    pts = [(xs[i] + (rnd.uniform(-1, 1) * amp if i in (0, n) else 0), -h / 2 + top[i] * amp) for i in range(n + 1)]
    pts.append((w / 2 + rnd.uniform(-1, 1) * amp * 1.4, rnd.uniform(-0.2, 0.2) * h))        # 오른쪽 끝 뜯긴 자국
    pts += [(xs[i] + (rnd.uniform(-1, 1) * amp if i in (0, n) else 0), h / 2 + bot[i] * amp) for i in range(n, -1, -1)]
    pts.append((-w / 2 + rnd.uniform(-1, 1) * amp * 1.4, rnd.uniform(-0.2, 0.2) * h))       # 왼쪽 끝
    # libass는 도형을 (0,0)부터 잰다 → 음수 좌표가 없게 옮긴다 (\an5로 놓으면 가운데가 맞는다)
    ox, oy = w / 2 + amp * 1.6, h / 2 + amp * 2.2          # 물결은 최대 amp×2, 끝 자국은 amp×1.4까지 나간다
    return "m " + " l ".join(f"{px + ox:.0f} {py + oy:.0f}" for px, py in pts)


def _bar_effect(effect: str | None, first: bool, last: bool) -> str:
    """띠에 붙이는 효과 태그 — 글자 효과와 같은 박자로 (처음 조각에 들어오기, 마지막 조각에 사라지기)."""
    out = ""
    fin = {"fade": 250, "zoom": 150, "blur": 120, "rise": 120}.get(effect or "", 0) if first else 0
    fout = {"fade": 200, "blur": 150}.get(effect or "", 0) if last else 0
    if fin or fout:
        out += f"\\fad({fin},{fout})"
    if first and effect == "pop":
        out += "\\fscx70\\fscy70\\t(0,160,\\fscx100\\fscy100)"
    if first and effect == "zoom":
        out += "\\fscx140\\fscy140\\t(0,220,\\fscx100\\fscy100)"
    return out


def tape_events(s: float, e: float, lines: list[str], st: SubtitleStyle, name: str, z: int, geo: dict,
                effect: str | None = None, wiggle: bool = True) -> list[str]:
    """줄마다 띠 하나. wiggle이면 TAPE_STEP마다 모양을 바꿔 가장자리가 찌글찌글 움직인다."""
    k, lh = geo["k"], geo["lh"]
    pad_x, pad_y = st.size * k * 0.42 * st.box_width / 14, st.size * k * 0.10 * st.box_height / 14
    color, alpha = ass_bgr(st.box_color), _alpha(st.box_opacity * st.opacity)
    rot = f"\\frz{-st.angle:g}\\org({geo['x']:.0f},{geo['y']:.0f})" if st.angle else "\\frz0"
    cuts = [s]
    if wiggle:
        t = s + max(0.3, TAPE_STEP)                    # 첫 조각은 들어오는 효과가 끝날 만큼
        while t < e - 0.05:
            cuts.append(t)
            t += TAPE_STEP
    cuts.append(e)
    out = []
    for i, row in enumerate(geo["rows"]):
        if not strip_tags(lines[i]).strip():
            continue
        w, h = row["w"] + 2 * pad_x, lh + 2 * pad_y
        cx, cy = row["cx"], (row["top"] + row["bottom"]) / 2
        base = zlib.crc32(f"{strip_tags(lines[i])}|{i}".encode("utf-8"))
        for j, (a, b) in enumerate(zip(cuts, cuts[1:])):
            fx = _bar_effect(effect, j == 0, j == len(cuts) - 2)
            shape = tape_drawing(w, h, base + j % TAPE_SHAPES)
            out.append(f"Dialogue: {z},{ass_time(a)},{ass_time(b)},{name},,0,0,0,,"
                       f"{{\\an5\\pos({cx:.0f},{cy:.0f}){rot}\\fscx100\\fscy100\\fsp0\\bord0\\shad0\\blur0"
                       f"\\1c&H{color}&\\1a&H{alpha}&{fx}\\p1}}{shape}{{\\p0}}")
    return out


# ── 조절한 네모 박스 (여백·둥근 모서리·한 박스·가로 가득) ─────────────────

def round_rect(w: float, h: float, r: float) -> str:
    """(0,0)~(w,h) 둥근 네모 (ASS 그리기 명령). r = 모서리 반지름."""
    r = max(0.0, min(r, w / 2, h / 2))
    if r < 0.5:
        return f"m 0 0 l {w:.0f} 0 l {w:.0f} {h:.0f} l 0 {h:.0f}"
    c = r * 0.4477                                          # 4분의 1 원을 베지어 곡선으로 (1 - 0.5523)
    return (f"m {r:.1f} 0 l {w - r:.1f} 0 b {w - c:.1f} 0 {w:.1f} {c:.1f} {w:.1f} {r:.1f} "
            f"l {w:.1f} {h - r:.1f} b {w:.1f} {h - c:.1f} {w - c:.1f} {h:.1f} {w - r:.1f} {h:.1f} "
            f"l {r:.1f} {h:.1f} b {c:.1f} {h:.1f} 0 {h - c:.1f} 0 {h - r:.1f} "
            f"l 0 {r:.1f} b 0 {c:.1f} {c:.1f} 0 {r:.1f} 0")


def box_rects(lines: list[str], st: SubtitleStyle, geo: dict, play_w: int) -> list[tuple[float, float, float, float]]:
    """박스 자리 [(왼쪽, 위, 너비, 높이)] — 줄마다 / 여러 줄을 한 박스로 / 화면 가로 가득."""
    pad_x, pad_y = box_pad(st, geo["k"])
    rows = [r for r, ln in zip(geo["rows"], lines) if strip_tags(ln).strip()]
    if not rows:
        return []
    if st.box_mode == "line":
        return [(r["cx"] - r["w"] / 2 - pad_x, r["top"] - pad_y, r["w"] + 2 * pad_x, r["bottom"] - r["top"] + 2 * pad_y)
                for r in rows]
    top, bottom = rows[0]["top"] - pad_y, rows[-1]["bottom"] + pad_y
    if st.box_mode == "full":
        return [(0.0, top, float(play_w), bottom - top)]
    left = min(r["cx"] - r["w"] / 2 for r in rows) - pad_x
    right = max(r["cx"] + r["w"] / 2 for r in rows) + pad_x
    return [(left, top, right - left, bottom - top)]


def box_events(s: float, e: float, lines: list[str], st: SubtitleStyle, name: str, z: int, geo: dict, play_w: int,
               effect: str | None = None) -> list[str]:
    color, alpha = ass_bgr(st.box_color), _alpha(st.box_opacity * st.opacity)
    rot = f"\\frz{-st.angle:g}\\org({geo['x']:.0f},{geo['y']:.0f})" if st.angle else "\\frz0"
    fx = _bar_effect(effect, True, True)
    out = []
    for x, y, w, h in box_rects(lines, st, geo, play_w):
        r = st.box_round / 100 * min(w, h) / 2
        if fx and ("fscx" in fx):                       # 크기 효과는 박스 가운데를 기준으로
            pos = f"\\an5\\pos({x + w / 2:.0f},{y + h / 2:.0f})"
            shape = round_rect(w, h, r)
        else:
            pos = f"\\an7\\pos({x:.0f},{y:.0f})"
            shape = round_rect(w, h, r)
        out.append(f"Dialogue: {z},{ass_time(s)},{ass_time(e)},{name},,0,0,0,,"
                   f"{{{pos}{rot}\\fscx100\\fscy100\\fsp0\\bord0\\shad0\\blur0"
                   f"\\1c&H{color}&\\1a&H{alpha}&{fx}\\p1}}{shape}{{\\p0}}")
    return out


# ── 아래에서 올라오기 ────────────────────────────────────────────

def rise_events(s: float, e: float, lines: list[str], st: SubtitleStyle, name: str, z: int, geo: dict,
                play_w: int, by_word: bool = True) -> list[str]:
    """낱말이 하나씩 줄 아래 가림막 뒤에서 올라온다. lines는 ASS 글자(줄바꿈 없이 줄 단위).
    by_word=False(배경 박스·강조색이 든 문구)면 덩어리 전체가 한 번에 올라온다."""
    x, y, an, lh = geo["x"], geo["y"], geo["an"], geo["lh"]
    ol = st.outline * geo["k"] + 2
    dur = e - s
    head = f"Dialogue: {z},{ass_time(s)},"
    joined = "\\N".join(lines)
    if not by_word:
        top = geo["rows"][0]["top"] - lh * 0.5
        dy = (y - geo["rows"][0]["top"]) * 1.1
        t2 = int(min(RISE_WORD + 0.06, max(0.1, dur * 0.6)) * 1000)
        return [f"{head}{ass_time(e)},{name},,0,0,0,,{{\\an{an}\\move({x:.0f},{y + dy:.0f},{x:.0f},{y:.0f},0,{t2})"
                f"\\clip(0,{top:.0f},{play_w},{y + lh * 0.25:.0f})\\fad(100,0)}}{joined}"]
    words = [(i, w) for i, ln in enumerate(lines) for w in ln.split(" ") if w]
    if not words:
        return []
    n = len(words)
    word_t = min(RISE_WORD, max(0.08, dur * 0.5))
    gap = min(RISE_GAP, max(0.02, (dur * 0.6 - word_t) / max(1, n - 1))) if n > 1 else 0.0
    done = (n - 1) * gap + word_t                       # 모든 낱말이 자리 잡는 시각 (자막 시작 기준)
    settle = done + 0.02 < dur - 0.05                   # 다 올라온 뒤에는 보통 자막 한 줄로 바꾼다 (테두리 겹침 방지)
    end = ass_time(s + done + 0.02) if settle else ass_time(e)
    a = _alpha(st.opacity)
    show = f"{{\\1a&H{a}&\\3a&H{a}&\\4a&H{_alpha(0.5 * st.opacity)}&}}"
    hide = "{\\alpha&HFF&}"
    out = []
    for j, (li, _) in enumerate(words):
        row = geo["rows"][li]
        t1 = int(j * gap * 1000)
        parts, idx = [], 0
        for i, ln in enumerate(lines):                  # 같은 문장을 그대로 두고 이 낱말만 보이게 → 자리가 정확히 같다
            seg = []
            for w in ln.split(" "):
                if w and idx == j:
                    seg.append(show + w + hide)
                else:
                    seg.append(w)
                idx += 1 if w else 0
            parts.append(" ".join(seg))
        out.append(f"{head}{end},{name},,0,0,0,,{{\\an{an}\\move({x:.0f},{y + lh * 1.15:.0f},{x:.0f},{y:.0f},{t1},"
                   f"{t1 + int(word_t * 1000)})\\clip(0,{row['top'] - lh * 0.4:.0f},{play_w},{row['bottom'] + ol:.0f})"
                   f"{hide[1:-1]}}}" + "\\N".join(parts))
    if settle:
        out.append(f"Dialogue: {z},{end},{ass_time(e)},{name},,0,0,0,,{joined}")
    return out


# ── 레이어 한 줄 → ASS 이벤트들 ─────────────────────────────────────

def needs_fx(L: dict) -> bool:
    return L.get("effect") == "rise" or drawn_box(L["style"])


def layer_events(s: float, e: float, text: str, L: dict, name: str, play_w: int, play_h: int) -> list[str]:
    """테이프 띠·올라오기가 있는 레이어의 자막 한 개. text: raw 레이어면 ASS 글자(\\N 줄바꿈), 아니면 ass_text를 거친 글자."""
    st, z, effect = L["style"], L.get("z", 0), L.get("effect")
    lines = text.split("\\N")
    geo = layout(lines, st, play_w, play_h)
    tape = st.box and st.box_shape == "tape"
    out = tape_events(s, e, lines, st, name, z, geo, effect) if tape else \
        box_events(s, e, lines, st, name, z, geo, play_w, effect) if drawn_box(st) else []
    if effect == "rise":
        by_word = not L.get("raw") and not (st.box and not tape) and not st.angle
        out += rise_events(s, e, lines, st, name, z, geo, play_w, by_word)
    else:
        out.append(f"Dialogue: {z},{ass_time(s)},{ass_time(e)},{name},,0,0,0,,{effect_tag(effect, st)}{text}")
    return out
