"""자막 스타일(폰트·색·위치)과 ASS 자막 파일 만들기, 설치된 폰트 목록.
크기·두께는 모두 '세로 1920px 화면 기준 px'로 저장한다 (출력 해상도가 달라도 libass가 비율대로 맞춤)."""
import json
import os
from dataclasses import asdict, dataclass, fields
from pathlib import Path

REF_H = 1920                       # 스타일 기준 화면 높이


@dataclass
class SubtitleStyle:
    font_name: str = "Malgun Gothic"   # ASS Fontname (폰트 파일 안의 이름)
    font_file: str | None = None       # 폰트 파일 경로. 있으면 작업 폴더에 복사해 fontsdir로 넘긴다
    size: int = 72
    bold: bool = True
    color: str = "#FFFFFF"
    outline: float = 4.0
    outline_color: str = "#000000"
    shadow: float = 0.0
    box: bool = False                  # 반투명 배경 박스
    box_color: str = "#000000"
    box_opacity: float = 0.6
    box_shape: str = "rect"            # 배경 모양: rect(네모 박스) | tape(테이프 느낌 — 가장자리가 찌글찌글한 띠, core.subfx)
    # 박스 조절 (캡컷 배경과 같은 숫자): 높이·너비 = 글자 둘레 여백 (14 = 기본), 둥글기 0(네모) ~ 100(양끝이 반원)
    box_height: float = 14.0
    box_width: float = 14.0
    box_round: float = 0.0
    box_mode: str = "line"             # line(줄마다) | block(여러 줄을 한 박스로) | full(화면 가로 가득)
    position: float = 20.0             # 화면 아래에서 자막 아랫면까지 (% of 높이)
    margin_x: float = 6.0              # 좌우 여백 (% of 너비)
    max_chars: int = 16                # 한 줄 최대 글자 수
    max_lines: int = 2
    # 편집 프로그램식 글자 변형 (기본값 = 변형 없음)
    scale_x: float = 100.0             # 가로 늘이기 (%)
    scale_y: float = 100.0             # 세로 늘이기 (%)
    spacing: float = 0.0               # 자간 (px, 세로 1920 기준)
    angle: float = 0.0                 # 회전 (도, 시계 방향 +)
    italic: bool = False
    underline: bool = False
    align: str = "center"              # 가로 정렬: left | center | right
    opacity: float = 1.0               # 글자(테두리 포함) 불투명도
    shadow_opacity: float = 0.5        # 그림자 진하기 (0~1)

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict | None) -> "SubtitleStyle":
        names = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in (d or {}).items() if k in names})


WIPED = {"size": 30, "position": 0.0, "max_lines": 1, "color": "#000000", "outline": 0.0, "margin_x": 0.0, "bold": False}


def style_wiped(new: dict, old: dict | None) -> bool:
    """입력칸이 한꺼번에 '빈 값'(슬라이더 맨 왼쪽·검정·끔)이 된 스타일인지.
    Streamlit은 다시 그리는 도중에 또 다시 그리면 아래쪽 입력칸 값을 놓칠 수 있고, 그러면 칸들이 최솟값으로 새로 만들어진다
    (11-19 '1119' 작업에서 크기 30·위치 0·검정·한 줄 6자로 저장된 오류). 사람이 일부러 이렇게 맞출 일은 없다."""
    hits = sum(str(new.get(f)).upper() == str(v).upper() if isinstance(v, str) else new.get(f) == v for f, v in WIPED.items())
    was = sum(str((old or {}).get(f)).upper() == str(v).upper() if isinstance(v, str) else (old or {}).get(f) == v
              for f, v in WIPED.items())
    return bool(old) and hits >= 6 and was < 4


# ── ASS 만들기 ───────────────────────────────────────────────────

def ass_color(hex_rgb: str, opacity: float = 1.0) -> str:
    """#RRGGBB → &HAABBGGRR (AA: 00 불투명 ~ FF 투명)."""
    h = hex_rgb.lstrip("#")
    r, g, b = h[0:2], h[2:4], h[4:6]
    a = round((1 - max(0.0, min(1.0, opacity))) * 255)
    return f"&H{a:02X}{b}{g}{r}".upper()


def ass_time(t: float) -> str:
    cs = int(round(max(0.0, t) * 100))
    h, cs = divmod(cs, 360000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def ass_text(text: str) -> str:
    return text.replace("\\", "＼").replace("{", "｛").replace("}", "｝").replace("\n", "\\N")


def play_res(aspect: str, src_w: int | None, src_h: int | None):
    if aspect == "9:16" or not (src_w and src_h):
        return 1080, REF_H
    return round(REF_H * src_w / src_h), REF_H


EFFECTS = {"none": "없음", "fade": "서서히 나타나기", "pop": "톡 튀어나오기", "zoom": "크게 들어오기",
           "blur": "흐릿하게 나타나기", "rise": "아래에서 올라오기 (낱말마다)"}
BOX_SHAPES = {"rect": "네모 박스", "tape": "테이프 (찌글찌글한 띠)"}
BOX_MODES = {"line": "줄마다", "block": "여러 줄을 한 박스로", "full": "화면 가로 가득"}
BOX_DEFAULTS = {"box_height": 14.0, "box_width": 14.0, "box_round": 0.0, "box_mode": "line"}


def drawn_box(st: "SubtitleStyle") -> bool:
    """배경 박스를 도형으로 직접 그려야 하는지 (core.subfx). 기본 네모 박스는 ASS 박스(BorderStyle 3)로 충분하지만,
    테이프·여백 조절·둥근 모서리·한 박스·가로 가득은 ASS 박스로 못 그린다."""
    if not st.box:
        return False
    return st.box_shape == "tape" or any(getattr(st, f) != v for f, v in BOX_DEFAULTS.items())


def box_pad(st: "SubtitleStyle", k: float = 1.0) -> tuple[float, float]:
    """박스 여백 (좌우, 위아래) px. 높이·너비 14 = 지금까지의 네모 박스 여백 (글자 크기 × 0.18)."""
    base = st.size * k * 0.18
    return base * st.box_width / 14, base * st.box_height / 14
ALIGNS = {"left": "왼쪽", "center": "가운데", "right": "오른쪽"}


def effect_tag(effect: str | None, st: SubtitleStyle | None = None) -> str:
    """자막 한 줄에 붙이는 ASS 효과 태그. 크기 변화는 스타일의 가로·세로 늘이기 값으로 돌아온다."""
    sx, sy = (st.scale_x, st.scale_y) if st else (100.0, 100.0)
    end = f"\\fscx{sx:g}\\fscy{sy:g}"
    if effect == "fade":
        return r"{\fad(250,200)}"
    if effect == "pop":
        return "{" + f"\\fscx{sx * 0.7:g}\\fscy{sy * 0.7:g}\\t(0,160,{end})" + "}"
    if effect == "zoom":
        return "{" + f"\\fscx{sx * 1.4:g}\\fscy{sy * 1.4:g}\\t(0,220,{end})\\fad(150,0)" + "}"
    if effect == "blur":
        return r"{\blur10\fad(120,150)\t(0,300,\blur0)}"
    return ""


def _style_line(name: str, st: SubtitleStyle, play_w: int, play_h: int) -> str:
    k = play_h / REF_H
    if drawn_box(st):
        # 테이프 띠·조절한 박스는 도형으로 따로 그린다 (core.subfx) → 글자는 테두리·그림자 없이 박스 위에
        border, outline, shadow = 1, 0.0, 0
        outline_c = back_c = ass_color(st.outline_color, 0.0)
    elif st.box:
        # BorderStyle 3: 테두리 대신 불투명 박스. 박스 색은 OutlineColour, 여백은 Outline 값
        border, outline, shadow = 3, max(4.0, st.size * 0.18) * k, 0
        outline_c = back_c = ass_color(st.box_color, st.box_opacity * st.opacity)
    else:
        border, outline, shadow = 1, st.outline * k, st.shadow * k
        outline_c, back_c = ass_color(st.outline_color, st.opacity), ass_color("#000000", st.shadow_opacity * st.opacity)
    margin_lr = round(play_w * st.margin_x / 100)
    margin_v = round(play_h * st.position / 100)
    align = {"left": 1, "right": 3}.get(st.align, 2)   # 아래 기준 왼쪽·가운데·오른쪽
    text_c = ass_color(st.color, st.opacity)
    return (f"Style: {name},{st.font_name},{st.size * k:.1f},{text_c},{text_c},"
            f"{outline_c},{back_c},{-1 if st.bold else 0},{-1 if st.italic else 0},{-1 if st.underline else 0},0,"
            f"{st.scale_x:g},{st.scale_y:g},{st.spacing * k:.1f},{(-st.angle or 0.0):g},"   # ASS 회전은 시계 반대 방향 +
            f"{border},{outline:.1f},{shadow:.1f},{align},"
            f"{margin_lr},{margin_lr},{margin_v},1")


def _ass_head(style_lines: list[str], play_w: int, play_h: int) -> list[str]:
    return [
        "[Script Info]", "ScriptType: v4.00+", f"PlayResX: {play_w}", f"PlayResY: {play_h}",
        "WrapStyle: 0", "ScaledBorderAndShadow: yes", "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, "
        "Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, "
        "MarginL, MarginR, MarginV, Encoding",
        *style_lines,
        "", "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]


def build_ass(events, style: SubtitleStyle, play_w: int = 1080, play_h: int = REF_H, raw: bool = False) -> str:
    """events: [(start, end, text)] (text 안 줄바꿈은 \\n). raw=True면 text가 이미 ASS 문법(색 바꿈 태그 등)."""
    head = _ass_head([_style_line("Default", style, play_w, play_h)], play_w, play_h)
    body = [f"Dialogue: 0,{ass_time(s)},{ass_time(e)},Default,,0,0,0,,{t if raw else ass_text(t)}" for s, e, t in events]
    return "\n".join(head + body) + "\n"


def build_ass_layers(events, layers: list[dict], play_w: int = 1080, play_h: int = REF_H, spans: list | None = None) -> str:
    """여러 자막 레이어. layers: [{"id", "style": SubtitleStyle, "effect", "raw", "z"}] (id "main" = 기본 자막).
    events: [(start, end, text, layer_id)]. raw 레이어의 text는 이미 ASS 문법(강조색 태그 등)."""
    names = {L["id"]: ("Default" if L["id"] == "main" else f"L{i}") for i, L in enumerate(layers)}
    by_id = {L["id"]: L for L in layers}
    head = _ass_head([_style_line(names[L["id"]], L["style"], play_w, play_h) for L in layers], play_w, play_h)
    body = []
    from core import spans as sp                         # 글자 일부 꾸밈 (spans가 이 모듈을 쓰므로 여기서 불러온다)
    from core import subfx                               # 테이프 띠·올라오기 (subfx가 이 모듈을 쓰므로 여기서 불러온다)
    for s, e, t, lid in events:
        L = by_id.get(lid) or by_id["main"]
        text = t if L.get("raw") else ass_text(t)
        if not L.get("raw") and sp.MARKS.search(text):
            # 테이프 띠·올라오기는 낱말 너비를 직접 재므로 꾸밈 없이 글자만
            text = sp.strip(text) if subfx.needs_fx(L) or not spans else sp.to_ass(text, spans, L["style"], play_h / REF_H)
        if subfx.needs_fx(L):
            body += subfx.layer_events(s, e, text, L, names[L["id"]], play_w, play_h)
            continue
        body.append(f"Dialogue: {L.get('z', 0)},{ass_time(s)},{ass_time(e)},{names[L['id']]},,0,0,0,,"
                    f"{effect_tag(L.get('effect'), L['style'])}{text}")
    return "\n".join(head + body) + "\n"


MARK = "*"


def ass_bgr(hex_rgb: str) -> str:
    h = hex_rgb.lstrip("#")
    return (h[4:6] + h[2:4] + h[0:2]).upper()


def title_markup(text: str, style: SubtitleStyle, highlight: str) -> str:
    """제목 → 줄나눔 + ASS 강조색 태그. `*`로 감싼 부분만 highlight 색 (줄이 바뀌어도 이어짐)."""
    from core.subtitles import split_for_reels
    screens = split_for_reels([(0.0, 10.0, text.replace("||", "|"))], style.max_chars, 99)
    wrapped = "\n".join(s.text for s in screens)
    on = "{\\c&H" + ass_bgr(highlight) + "&}"
    off = "{\\c&H" + ass_bgr(style.color) + "&}"
    out, inside = [], False
    for i, part in enumerate(wrapped.split(MARK)):
        if i:
            inside = not inside
            out.append(on if inside else off)
        out.append(ass_text(part))
    return "".join(out)


def plain_markup(text: str) -> str:
    """강조 기호(*)·줄바꿈 기호(|)를 뺀 글자 (캡컷 텍스트용, 줄바꿈은 \\n)."""
    return text.replace(MARK, "").replace("||", "\n").replace("|", "\n")


# ── 폰트 목록 ────────────────────────────────────────────────────

FONT_EXT = (".ttf", ".otf", ".ttc", ".otc")


def _name(tbl, name_id, lang):
    for rec in tbl.names:
        if rec.nameID == name_id and rec.platformID == 3 and rec.langID == lang:
            try:
                return rec.toUnicode().strip()
            except UnicodeDecodeError:
                return None
    return None


def read_font_faces(path: Path) -> list[dict]:
    """폰트 파일 안의 글꼴들: [{"name": ASS용 이름, "label": 화면 표시 이름, "hangul": bool}]."""
    import logging

    from fontTools.ttLib import TTCollection, TTFont
    logging.getLogger("fontTools").setLevel(logging.ERROR)    # 일부 폰트의 사소한 형식 경고 숨김
    path = Path(path)
    try:
        fonts = TTCollection(str(path), lazy=True).fonts if path.suffix.lower() in (".ttc", ".otc") \
            else [TTFont(str(path), lazy=True, fontNumber=0)]
    except Exception:
        return []
    out = []
    for f in fonts:
        try:
            tbl = f["name"]
            en = _name(tbl, 4, 0x409) or _name(tbl, 1, 0x409) or tbl.getDebugName(4) or tbl.getDebugName(1)
            ko = _name(tbl, 4, 0x412) or _name(tbl, 1, 0x412)
            cmap = f.getBestCmap() or {}
            if en:
                out.append({"name": en, "label": f"{ko} ({en})" if ko and ko != en else en,
                            "hangul": 0xAC00 in cmap and 0xD7A3 in cmap})
        except Exception:
            continue
    return out


FONT_DIR = Path(__file__).resolve().parents[1] / "static" / "fonts"   # 앱이 받은 글꼴 (core.fontpack)


def font_files() -> list[Path]:
    """레지스트리(모든 사용자 + 현재 사용자)에 등록된 폰트 파일 + 앱이 받은 글꼴(static/fonts)."""
    extra = sorted(p for p in FONT_DIR.glob("*") if p.suffix.lower() in FONT_EXT) if FONT_DIR.is_dir() else []
    if os.name != "nt":
        return extra
    import winreg
    win_fonts = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    out = []
    for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        try:
            key = winreg.OpenKey(root, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts")
        except OSError:
            continue
        with key:
            i = 0
            while True:
                try:
                    _, value, _ = winreg.EnumValue(key, i)
                except OSError:
                    break
                i += 1
                p = Path(value) if os.path.isabs(str(value)) else win_fonts / str(value)
                if p.suffix.lower() in FONT_EXT and p.is_file():
                    out.append(p)
    return sorted(set(out)) + extra


def list_fonts(cache_file: Path, hangul_only: bool = True) -> list[dict]:
    """[{"name", "label", "file"}] 표시 이름순. 결과는 cache_file에 저장해 다음부터 빠르게."""
    cache_file = Path(cache_file)
    try:
        cache = json.loads(cache_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cache = {}
    new_cache, changed = {}, False
    for p in font_files():
        key, mtime = str(p), p.stat().st_mtime
        c = cache.get(key)
        if not c or c.get("mtime") != mtime:
            c, changed = {"mtime": mtime, "faces": read_font_faces(p)}, True
        new_cache[key] = c
    if changed or len(new_cache) != len(cache):
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        cache_file.write_text(json.dumps(new_cache, ensure_ascii=False), encoding="utf-8")
    out, seen = [], set()
    for path, c in new_cache.items():
        for f in c["faces"]:
            if (hangul_only and not f["hangul"]) or f["name"] in seen:
                continue
            seen.add(f["name"])
            out.append({"name": f["name"], "label": f["label"], "file": path})
    return sorted(out, key=lambda f: f["label"].lower())


# ── 캡컷 글자 크기 ↔ 우리 크기(px) ─────────────────────────────────
# 캡컷 '크기' 1 = 세로 1920 화면에서 글자 한 칸(em) 약 6.4px. 11-29 캡컷 초안 표지에서 실제로 잰 값
# (크기 7.5 × 배율 1.06 → 본고딕 글자 폭 51px). 우리 크기(ASS Fontsize)는 libass가 글꼴의 윗선~아랫선(OS/2 win)
# 높이로 맞추므로 글꼴마다 em 대비 비율이 다르다 → 글꼴 파일을 읽어 맞춘다.
CC_EM = 6.4
CC_BORDER = 0.0042        # 캡컷 획 두께(화면 숫자) 1 = em의 0.42% (같은 표지에서 잼)
_RATIO: dict = {}


def line_ratio(font_file) -> float:
    """글꼴의 (윗선 + 아랫선) / em. 파일이 없으면 1.35 (맑은 고딕 근처)."""
    key = str(font_file or "")
    if key not in _RATIO:
        r = 1.35
        try:
            from fontTools.ttLib import TTCollection, TTFont
            f = (TTCollection(key, lazy=True).fonts[0] if key.lower().endswith((".ttc", ".otc"))
                 else TTFont(key, lazy=True, fontNumber=0))
            os2, upm = f["OS/2"], f["head"].unitsPerEm
            if os2.usWinAscent + os2.usWinDescent > 0:
                r = (os2.usWinAscent + os2.usWinDescent) / upm
        except Exception:
            pass
        _RATIO[key] = r
    return _RATIO[key]


def cc_to_px(cc_size: float, font_file=None) -> float:
    """캡컷 글자 크기 → 우리 크기(px, 세로 1920 기준)."""
    return cc_size * CC_EM * line_ratio(font_file)


def px_to_cc(px: float, font_file=None) -> float:
    return px / (CC_EM * line_ratio(font_file))


def cc_border_to_px(width: float, cc_size: float) -> float:
    """캡컷 획 두께(화면 숫자 0~100) → 우리 테두리 두께(px)."""
    return width * CC_BORDER * cc_size * CC_EM


def px_border_to_cc(outline: float, cc_size: float) -> float:
    return outline / (CC_BORDER * cc_size * CC_EM) if cc_size > 0 else 0.0
