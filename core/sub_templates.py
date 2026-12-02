"""자막 템플릿: 인트로 / 메인 / 포인트 세 가지 자막 모양을 한 번에.
  인트로 → 영상 내내 화면 위쪽에 떠 있는 고정 문구 레이어
  메인   → 기본 자막 스타일
  포인트 → 자막 줄마다 고르는 '자막 스타일 레이어'

템플릿 내용(세트·글꼴·받을 곳)은 코드에 넣지 않고 작업 폴더의 subtitle_templates.json에서 읽는다 (git에 올리지 않음 —
남이 만든 템플릿 자료를 공개 저장소에 다시 배포하지 않게). 파일이 없으면 템플릿 기능만 숨는다.
값은 캡컷 화면에 보이는 숫자 그대로 적고(크기·획 두께·배경·그림자), 쓸 때 우리 스타일(px)로 바꾼다 (core.style.cc_to_px).

파일 형식 (JSON):
  {"title": 화면에 보일 이름,
   "positions": {"intro": %, "main": %, "point": %},        화면 아래에서 글자 아랫면까지
   "fonts": {템플릿 글꼴 이름: 글꼴 안 이름},
   "substitute": {구할 수 없는 글꼴: 대신 쓸 글꼴 안 이름}, "original_names": {그 글꼴: 설치했을 때의 글꼴 안 이름},
   "fallback": {직접 받아야 하는 글꼴: 받기 전까지 대신 쓸 글꼴 안 이름},
   "no_install": [설치 없이 캡컷에서 되는 세트 id],
   "templates": {id: {"name", "desc", "intro"|"main"|"point": {"font", "size", "color", "stroke", "box", "box_alpha", "shadow",
                                                              선택: "stroke_color", "position", "bold", "effect",
                                                              배경: "box_h", "box_w", "box_round" (캡컷 숫자), "box_mode"}}},
   "downloads": {저장 파일 이름: 받을 주소 (zip 안 파일은 주소#안의 경로)},   core.fontpack
   "manual": {글꼴 안 이름: [표시 이름, 받는 곳]}}                         직접 받아야 하는 글꼴"""
import json
import math
from pathlib import Path

from core import paths
from core.style import SubtitleStyle, cc_border_to_px, cc_to_px, line_ratio, px_border_to_cc, px_to_cc

FILE_NAME = "subtitle_templates.json"
ROLES = {"intro": "인트로", "main": "메인", "point": "포인트"}
DEFAULT_POSITION = {"intro": 72.0, "main": 52.0, "point": 36.0}


def template_file() -> Path | None:
    """작업 폴더(클라우드면 다른 PC와 공유) → 프로그램 폴더의 workspace/ 순서로 찾는다."""
    for d in (paths.workspace(), paths.default_workspace()):
        p = Path(d) / FILE_NAME
        if p.is_file():
            return p
    return None


def load(path: Path | None = None) -> dict:
    """템플릿 묶음. 없거나 깨졌으면 {} (템플릿 기능 숨김)."""
    p = Path(path) if path else template_file()
    if not p:
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) and data.get("templates") else {}


def font_name(pack: dict, label: str) -> str:
    return (pack.get("fonts") or {}).get(label) or (pack.get("substitute") or {}).get(label) or label


def resolve_font(pack: dict, label: str, fonts: dict) -> str:
    """템플릿 글꼴 이름 → 이 PC에서 쓸 글꼴 안 이름. fonts가 비어 있으면(목록 모름) 원래 이름 그대로."""
    sub, orig, fb = pack.get("substitute") or {}, pack.get("original_names") or {}, pack.get("fallback") or {}
    if label in sub and orig.get(label) in fonts:                       # 원래 글꼴을 직접 설치했으면 그것
        return orig[label]
    name = font_name(pack, label)
    if fonts and name not in fonts and label in fb:                     # 직접 받을 글꼴이 아직 없으면 잠깐 대신
        return fb[label]
    return name


def substituted(pack: dict, tid: str, fonts: dict | None = None) -> list[tuple[str, str]]:
    """이 템플릿에서 대신 쓰는 글꼴 [(원래 글꼴, 대신 쓰는 글꼴)]."""
    out = []
    for r in ROLES:
        label = pack["templates"][tid][r]["font"]
        name = resolve_font(pack, label, fonts or {})
        if name != font_name(pack, label) or label in (pack.get("substitute") or {}):
            if (label, name) not in out:
                out.append((label, name))
    return out


def manual_missing(pack: dict, tid: str, fonts: dict) -> list[tuple[str, str]]:
    """이 템플릿에 필요한데 직접 받아야 하고 아직 없는 글꼴 [(표시 이름, 받는 곳)]."""
    manual = pack.get("manual") or {}
    need = {font_name(pack, pack["templates"][tid][r]["font"]) for r in ROLES}
    return [tuple(manual[n]) for n in manual if n in need and n not in fonts]


def role_style(pack: dict, t: dict, role: str, fonts: dict, base: dict | None = None) -> dict:
    """템플릿 한 줄 → 우리 스타일 dict. fonts: {글꼴 이름: {"file": 경로}} (설치·받은 글꼴 목록).
    base: 바꾸지 않을 나머지 설정(한 줄 글자 수 등)을 가져올 스타일."""
    name = resolve_font(pack, t["font"], fonts)
    ff = (fonts.get(name) or {}).get("file")
    px = cc_to_px(t["size"], ff)
    em = t["size"] * 6.4
    pos = {**DEFAULT_POSITION, **(pack.get("positions") or {})}
    shadow, stroke, box = t.get("shadow"), t.get("stroke"), t.get("box")
    d = {**SubtitleStyle().to_dict(), **(base or {})}
    d.update(font_name=name, font_file=ff, size=int(min(260, round(px))), bold=bool(t.get("bold", False)),
             italic=False, underline=False,
             color=t["color"], opacity=1.0, position=float(t.get("position", pos[role])), align="center",
             scale_x=100.0, scale_y=100.0, spacing=0.0, angle=0.0,
             box=bool(box), box_color=box or "#000000", box_opacity=float(t.get("box_alpha", 1.0)) if box else 0.6,
             box_shape="rect", outline_color=t.get("stroke_color") or "#000000",
             box_height=float(t.get("box_h", 14.0)), box_width=float(t.get("box_w", 14.0)),
             box_round=float(t.get("box_round", 0.0)), box_mode=t.get("box_mode") or "line",
             outline=round(cc_border_to_px(stroke, t["size"]), 1) if stroke else 0.0,
             shadow=round(max(1.0, em * 0.05), 1) if shadow else 0.0,
             shadow_opacity=round(min(1.0, shadow / 100 * 2.5), 2) if shadow else 0.5)
    # 한 줄 글자 수: 좌우 여백을 뺀 화면 폭에 글자(한글 1em)가 몇 개 들어가는지
    usable = 1080 * (1 - 2 * d.get("margin_x", 6.0) / 100)
    d["max_chars"] = max(4, min(30, int(usable // (em * 1.02))))
    if role == "intro":
        d.update(max_lines=3, margin_x=6.0)
    return d


def template_layers(pack: dict, tid: str, fonts: dict, base: dict, old_layers: list[dict], intro_text: str):
    """템플릿 → (메인 스타일, 인트로 레이어, 포인트 레이어). 전에 넣은 템플릿 레이어가 있으면 id·문구를 그대로 이어받는다
    (자막 줄에 고른 포인트 레이어가 풀리지 않게)."""
    t = pack["templates"][tid]
    main = role_style(pack, t["main"], "main", fonts, base)
    old = {L.get("template_role"): L for L in old_layers if L.get("template")}
    intro_old, point_old = old.get("intro") or {}, old.get("point") or {}
    intro = {"id": intro_old.get("id"), "kind": "text", "name": f"인트로 ({tid})",
             "text": intro_old.get("text") or intro_text or "여기에 *인트로*를 쓰세요",
             "highlight": intro_old.get("highlight", "#FFE400"), "start": intro_old.get("start"),
             "end": intro_old.get("end"), "effect": t["intro"].get("effect") or intro_old.get("effect", "none"),
             "enabled": True,
             "style": role_style(pack, t["intro"], "intro", fonts, base), "template": tid, "template_role": "intro"}
    point = {"id": point_old.get("id"), "kind": "subs", "name": f"포인트 ({tid})",
             "effect": t["point"].get("effect") or point_old.get("effect", "none"),
             "enabled": True, "style": role_style(pack, t["point"], "point", fonts, base), "template": tid,
             "template_role": "point"}
    fit_intro(intro["style"], intro["text"])
    return main, intro, point


def fit_intro(style: dict, text: str, lines: int = 2, floor: float = 0.5):
    """인트로 문구가 화면 폭에 lines줄 안에 들어가게 글자를 줄인다 (템플릿 크기는 짧은 문구 기준이라
    긴 제목은 4~5줄이 돼 화면 위로 잘린다). 템플릿 크기의 floor배보다 작게는 줄이지 않는다."""
    rows = [r.replace("*", "").strip() for r in str(text).split("|")]
    n = max(len(r) for r in rows) if len(rows) > 1 else math.ceil(len(rows[0]) / lines)
    usable = 1080 * (1 - 2 * style.get("margin_x", 6.0) / 100)
    em = style["size"] / line_ratio(style.get("font_file"))           # 지금 글자 한 칸(px)
    k = max(floor, min(1.0, usable / (max(n, 1) * em * 1.02)))
    if k < 1.0:
        style["size"] = int(round(style["size"] * k))
        style["outline"] = round(style.get("outline", 0.0) * k, 1)
        style["shadow"] = round(style.get("shadow", 0.0) * k, 1)
    style["max_chars"] = max(4, min(30, int(usable // (style["size"] / line_ratio(style.get("font_file")) * 1.02))))
    return style


# ── 템플릿 만들기·가져오기·지우기 (작업 폴더의 템플릿 파일에 저장) ─────────────────

def save(pack: dict, path: Path | None = None) -> Path:
    p = Path(path) if path else (template_file() or Path(paths.workspace()) / FILE_NAME)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(pack, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(p)
    return p


def role_from_style(style: dict, effect: str | None = None) -> dict:
    """우리 스타일 → 템플릿 한 줄 (캡컷 숫자). role_style의 반대."""
    st = SubtitleStyle.from_dict(style)
    cc = round(px_to_cc(st.size, st.font_file), 1)
    r = {"font": st.font_name, "size": cc, "color": st.color.upper(), "position": round(st.position, 1)}
    if st.box:
        r.update(box=st.box_color.upper(), box_alpha=round(st.box_opacity, 2))
        for f, key, d in (("box_height", "box_h", 14.0), ("box_width", "box_w", 14.0), ("box_round", "box_round", 0.0)):
            if getattr(st, f) != d:
                r[key] = round(getattr(st, f), 1)
        if st.box_mode != "line":
            r["box_mode"] = st.box_mode
    elif st.outline > 0:
        r.update(stroke=round(px_border_to_cc(st.outline, cc), 1), stroke_color=st.outline_color.upper())
    if st.shadow > 0:
        r["shadow"] = round(min(100.0, st.shadow_opacity * 100 / 2.5))
    if st.bold:
        r["bold"] = True
    if effect and effect != "none":
        r["effect"] = effect
    return r


def from_current(name: str, main_style: dict, layers: list[dict], main_effect: str = "none") -> dict:
    """지금 릴스의 모양 → 템플릿 하나. 인트로 = 템플릿 인트로 레이어 또는 첫 고정 문구, 포인트 = 템플릿 포인트 레이어 또는
    첫 자막 스타일 레이어. 없으면 메인을 바탕으로 크게(인트로)·노랗게(포인트)."""
    def pick(role, kind):
        return next((L for L in layers if L.get("template_role") == role), None)             or next((L for L in layers if L.get("kind") == kind and L.get("enabled", True)), None)
    intro, point = pick("intro", "text"), pick("point", "subs")
    main = role_from_style(main_style, main_effect)
    return {"name": name.strip() or "내 템플릿", "desc": "",
            "intro": role_from_style(intro["style"], intro.get("effect")) if intro else
            {**main, "size": round(main["size"] * 2, 1), "position": DEFAULT_POSITION["intro"]},
            "main": main,
            "point": role_from_style(point["style"], point.get("effect")) if point else
            {**main, "size": round(main["size"] * 1.25, 1), "color": "#FFE400", "position": DEFAULT_POSITION["point"]}}


def next_id(pack: dict) -> str:
    used = set((pack.get("templates") or {}))
    n = len(used) + 1
    while f"{n:02d}" in used:
        n += 1
    return f"{n:02d}"


def add(pack: dict, entry: dict) -> tuple[dict, str]:
    pack = {**pack, "templates": dict(pack.get("templates") or {})}
    tid = next_id(pack)
    pack["templates"][tid] = entry
    return pack, tid


def remove(pack: dict, tid: str) -> dict:
    pack = {**pack, "templates": {k: v for k, v in (pack.get("templates") or {}).items() if k != tid}}
    return pack


MAP_KEYS = ("fonts", "substitute", "original_names", "fallback", "downloads", "manual", "positions")


def merge(pack: dict, incoming: dict) -> tuple[dict, int]:
    """다른 템플릿 파일을 지금 묶음에 더한다 (같은 id면 새 번호로, 글꼴 표 등은 없는 것만 더함). 반환 (새 묶음, 더한 수)."""
    if not isinstance(incoming, dict) or not isinstance(incoming.get("templates"), dict):
        raise ValueError("자막 템플릿 파일이 아닙니다 (templates 칸이 없음).")
    out = {k: (dict(v) if isinstance(v, dict) else v) for k, v in (pack or {}).items()}
    out.setdefault("title", incoming.get("title") or "자막 템플릿")
    for k in MAP_KEYS:
        if isinstance(incoming.get(k), dict):
            out[k] = {**incoming[k], **(out.get(k) or {})}
    out["no_install"] = list(out.get("no_install") or [])
    out["templates"] = dict(out.get("templates") or {})
    n = 0
    for tid, t in incoming["templates"].items():
        if not all(isinstance(t.get(r), dict) and t[r].get("font") and t[r].get("size") for r in ROLES):
            continue
        new_id = tid if tid not in out["templates"] else next_id(out)
        out["templates"][new_id] = t
        if tid in (incoming.get("no_install") or []):
            out["no_install"].append(new_id)
        n += 1
    return out, n
