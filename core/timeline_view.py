"""프리미어식 타임라인 화면용 데이터와 편집 규칙 (Streamlit 없이, 테스트 가능).
- 미리보기 프록시: 릴스 구간 앞뒤로 여유(PROXY_MARGIN)를 둔 원본을 저해상도로 (컷·자막·배속 없이, 화면 크기·밝기는 적용)
  → 브라우저 플레이어가 컷을 건너뛰며 재생하고, 자막은 HTML로 겹쳐 그려 렌더링 없이 바로 확인한다.
- 모든 시간은 원본 기준 (원칙 1). 타임라인에서 끈 조각 가장자리는 '남길 구간(keeps)'으로 저장한다."""
import hashlib
import json
from dataclasses import replace
from pathlib import Path
from urllib.parse import quote

from core import spans
from core.compose import Plan
from core.style import EFFECTS, FONT_DIR
from core.export import (ExportOptions, clean_override, export_clip, layer_list, line_layer_id, line_key,
                         preview_options)

PROXY_MARGIN = 10.0        # 구간 앞뒤 여유 (초) — 타임라인에서 시작·끝을 이만큼 늘일 수 있다
PROXY_W, PROXY_H = 360, 640
WAVE_STEP = 0.05           # 파형 한 칸 (초)
MIN_KEEP = 0.05


def proxy_range(seg_s: float, seg_e: float, duration: float) -> tuple[float, float]:
    return round(max(0.0, seg_s - PROXY_MARGIN), 3), round(min(duration or seg_e, seg_e + PROXY_MARGIN), 3)


def proxy_options(o: ExportOptions) -> ExportOptions:
    """프록시는 화면 구성(비율·채우기·확대·위치·HDR·밝기)만 최종과 같게, 자막·배속·레이어는 빼고."""
    p = preview_options(o)
    w, h = (PROXY_W, PROXY_H) if o.aspect == "9:16" else (640, 360)
    return replace(p, width=w, height=h, burn_subs=False, speed=1.0, layers=[], speakers=[], line_layers={},
                   line_speakers={}, main_effect="none", crf=32)


def proxy_sig(src: str, o: ExportOptions) -> str:
    """프록시 화면 설정의 지문 (구간 제외)."""
    p = proxy_options(o)
    sig = [str(src), p.aspect, p.fill, p.hdr_tonemap, p.zoom, p.pan_x, p.pan_y, p.brightness, p.contrast,
           p.saturation, p.width, p.height]
    return hashlib.md5(json.dumps(sig).encode()).hexdigest()[:10]


def proxy_name(sig: str, a: float, b: float) -> str:
    return f"{sig}_{a:.2f}_{b:.2f}.mp4"


def find_proxy(folder: Path, sig: str, seg_s: float, seg_e: float, need: float = 2.0):
    """같은 화면 설정으로 이미 만든 프록시 중 [seg_s - need, seg_e + need]를 덮는 것 → (경로, (a, b)). 없으면 None.
    구간을 조금 늘이거나 줄일 때마다 프록시를 다시 만들지 않게."""
    best = None
    for f in Path(folder).glob(f"{sig}_*.mp4"):
        try:
            a, b = (float(x) for x in f.stem.split("_")[1:3])
        except ValueError:
            continue
        if f.stat().st_size > 0 and a <= max(0.0, seg_s - need) + 1e-6 and b >= seg_e + need - 1e-6:
            if best is None or b - a < best[1][1] - best[1][0]:
                best = (f, (a, b))
    return best


def make_proxy(src: Path, a: float, b: float, o: ExportOptions, out: Path, progress=None) -> Path:
    """원본 [a, b]를 프록시 mp4로 (이미 있으면 그대로). 컷 없이 이어서 → 플레이어 시간 = 원본 - a."""
    out = Path(out)
    if out.exists() and out.stat().st_size > 0:
        return out
    export_clip(Path(src), a, b, [], [], out, proxy_options(o), progress=progress)
    srt = out.with_suffix(".srt")
    if srt.exists():
        srt.unlink()
    return out


def prune_proxies(folder: Path, keep: int = 12):
    files = sorted(Path(folder).glob("*.mp4"), key=lambda f: f.stat().st_mtime, reverse=True)
    for f in files[keep:]:
        try:
            f.unlink()
        except OSError:
            pass


def waveform(curve, a: float, b: float, hop: float = 0.01, step: float = WAVE_STEP) -> list[int]:
    """[a, b] 구간 음량(dB)을 step초마다 최댓값으로 줄인 목록 (정수 dB)."""
    if curve is None or not len(curve):
        return []
    n = max(1, int(round(step / hop)))
    i0, i1 = max(0, int(a / hop)), min(len(curve), int(b / hop))
    part = curve[i0:i1]
    m = len(part) // n * n
    if m <= 0:
        return []
    return [int(round(float(v))) for v in part[:m].reshape(-1, n).max(axis=1)]


def sanitize_keeps(keeps, lo: float, hi: float) -> list[list[float]]:
    """타임라인에서 받은 남길 구간을 정리: 범위 안으로, 순서대로, 겹치면 합치고, 너무 짧은 것은 버린다.
    맞닿은 조각(가위로 자른 자리)은 따로 둔다."""
    out = []
    for a, b in sorted((float(x[0]), float(x[1])) for x in keeps or []):
        a, b = max(lo, a), min(hi, b)
        if b - a < MIN_KEEP:
            continue
        if out and a < out[-1][1] - 1e-6:              # 겹침 → 합침
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [[round(a, 3), round(b, 3)] for a, b in out]


def payload(*, seg, prange, plan: Plan, o: ExportOptions, subs, events, clip: dict, speakers: list, sub_layers: list,
            curve, speech_db: float, video_url: str | None, keeps_explicit: bool, undo_label: str | None,
            ending_len: float = 0.0, keeps=None, font_list=None) -> dict:
    """타임라인 컴포넌트에 넘길 데이터 (JSON). subs: 전체 자막 [(s, e, text)] (원본 기준, 정렬).
    keeps: 직접 다듬은 남길 구간(맞닿은 조각도 따로) — 없으면 plan.keeps (컷으로 계산, 맞닿으면 하나로 합쳐짐)."""
    a, b = prange
    styles = {}
    for L in layer_list(o):
        stl = L["style"].to_dict()
        styles[L["id"]] = {**stl, "raw": bool(L.get("raw")), "highlight": L.get("highlight", "#FFE400"), "kind": L["kind"],
                           "effect": L.get("effect") or "none"}
    fonts = {}                                          # 앱이 받은 글꼴 → 미리보기 화면이 직접 불러올 주소
    for st_ in styles.values():
        ff = st_.get("font_file")
        if ff and Path(ff).parent.resolve() == FONT_DIR.resolve():
            fonts[st_["font_name"]] = f"/app/static/fonts/{quote(Path(ff).name)}"
    sp_ids = {s["id"]: s for s in speakers or []}
    sub_rows = []
    for i, (s, e, t) in enumerate(subs):
        if e <= a or s >= b:
            continue
        k = line_key(s)
        sub_rows.append({"i": i, "s": round(float(s), 3), "e": round(float(e), 3), "text": t,
                         "speaker": (clip.get("line_speakers") or {}).get(k) if sp_ids else None,
                         "layer": (clip.get("line_layers") or {}).get(k),
                         "ov": clean_override((clip.get("line_styles") or {}).get(k)) or None,
                         "spans": [{"t": x.get("t"), "n": x.get("n", 0), "style": spans.clean_style(x.get("style"))}
                                   for x in (clip.get("line_spans") or {}).get(k) or []],
                         "look": line_layer_id(o, s)})
    texts = [{"id": L["id"], "name": L.get("name") or "고정 문구", "start": L.get("start"), "end": L.get("end"),
              "on": L.get("enabled", True)} for L in clip.get("layers") or [] if L.get("kind") == "text"]
    return {
        "seg": [round(seg[0], 3), round(seg[1], 3)], "range": [a, b], "speed": plan.speed,
        "keeps": [[round(float(x), 3), round(float(y), 3)] for x, y in (keeps if keeps else plan.keeps)],
        "explicit": keeps_explicit,
        "pieces": [{"kind": p.kind, "a": round(p.a, 3), "b": round(p.b, 3), "out": p.out_start,
                    "len": round(p.length, 3)} for p in plan.pieces],
        "view_len": round(plan.view_length, 3), "ending": round(ending_len, 3),
        "events": [[round(s, 3), round(e, 3), t, lid] for s, e, t, lid in events],
        "styles": styles, "subs": sub_rows, "texts": texts,
        "speakers": [{"id": s["id"], "name": s.get("name", ""), "color": s.get("color", "#FFFFFF")} for s in speakers or []],
        "sub_layers": [{"id": L["id"], "name": L.get("name") or "레이어"} for L in sub_layers or []],
        "overlays": [{"s": ov.get("start"), "e": ov.get("end"), "name": Path(ov.get("file", "")).name}
                     for ov in clip.get("overlays") or []],
        "inserts": [{"at": x.get("at"), "len": x.get("length"), "name": Path(x.get("file", "")).name}
                    for x in clip.get("inserts") or []],
        "wave": waveform(curve, a, b), "wave_step": WAVE_STEP, "speech_db": round(float(speech_db), 1),
        "aspect": o.aspect, "video": video_url, "undo": undo_label, "fonts": fonts,
        "font_list": [{"name": f["name"], "label": f.get("label") or f["name"]} for f in font_list or []],
        "effects": EFFECTS,
        "span_styles": spans.span_index(o.line_spans)[0],
    }
