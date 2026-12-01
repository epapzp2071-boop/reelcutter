"""구간 자르기 + 무음·직접 컷 + 끼워넣기 + 화면 덮기 + 9:16 + 자막. 한 번의 ffmpeg 재인코딩으로 끝낸다 (-c copy 금지).
자막은 스타일을 담은 ASS 파일을 작업 폴더에 영문 이름으로 만들어 상대 경로로 넘긴다 (Windows 경로 이스케이프 회피)."""
import hashlib
import json
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field, fields, replace
from pathlib import Path

from core import ffmpeg_utils, spans
from core.compose import Ending, Insert, Overlay, Plan, is_image
from core.style import SubtitleStyle, build_ass_layers, play_res, title_markup
from core.subtitles import split_for_reels, write_srt
from core.timeline import segment_subs

SUB_FILE = "clip.ass"
FONT_DIR = "fonts"
AUDIO_FMT = "aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo"


@dataclass
class ExportOptions:
    aspect: str = "9:16"           # "9:16" | "original"
    fill: str = "crop"             # 9:16일 때 "crop"(가운데 크롭) | "blur"(위아래 흐림 배경)
    width: int = 1080
    height: int = 1920
    fps: float | None = 30         # None이면 원본 fps 유지
    burn_subs: bool = True
    style: SubtitleStyle = field(default_factory=SubtitleStyle)
    crf: int = 20
    preset: str = "medium"
    hdr_tonemap: str = "mobius"    # HDR(휴대폰 HLG 등) 원본을 일반 화면용으로 바꾸는 방식: "mobius"(자연스럽게) | "hable"(차분하게)
    speed: float = 1.0             # 배속 (영상 전체). 소리는 음높이 유지(atempo)
    # 자막 레이어 (릴스마다 clip["layers"]): kind "subs"(자막 줄에 고를 수 있는 스타일) | "text"(고정 문구)
    layers: list = field(default_factory=list)
    line_layers: dict = field(default_factory=dict)   # {line_key(원본 시작): 레이어 id} — 없으면 기본 자막
    main_effect: str = "none"      # 기본 자막 효과 (core.style.EFFECTS)
    # 화자별 자막 색 (릴스마다 clip["speakers"]): [{"id", "name", "color"}] — 비어 있으면 안 씀
    # 화면 크기·위치 (원본 영상에만): 확대 % (100 = 그대로), 위치 -100 ~ +100 (남는 만큼에서 왼쪽·위 ~ 오른쪽·아래)
    zoom: float = 100.0
    pan_x: float = 0.0
    pan_y: float = 0.0
    # 밝기·색 보정 (-50 ~ +50, 0 = 그대로). 원본 영상에만 적용 (끼워넣기·덮기 파일은 그대로), 자막은 영향 없음
    brightness: float = 0.0        # 중간 밝기(감마) — 검은 곳·흰 곳은 덜 바뀌어 뿌옇게 뜨지 않는다
    contrast: float = 0.0
    saturation: float = 0.0
    speakers: list = field(default_factory=list)
    line_speakers: dict = field(default_factory=dict)  # {line_key(원본 시작): 화자 id} — 없으면 첫 화자
    # 자막 줄마다 바꾼 모양 (프리미어의 '캡션 스타일 덮어쓰기'): {line_key: {스타일 일부…, "effect": 효과}} — 트랙 스타일 위에 덮는다
    line_styles: dict = field(default_factory=dict)
    # 자막 줄 안의 글자 일부만 꾸미기: {line_key: [{"t", "n", "style"}]} (core.spans)
    line_spans: dict = field(default_factory=dict)


def to_sdr(info: dict, o: ExportOptions) -> str:
    """HDR 원본이면 SDR(BT.709)로 톤 매핑하는 필터들 (끝에 쉼표). 아니면 "".
    톤 매핑 없이 8비트로만 줄이면 HLG 값을 그대로 SDR로 보여줘 허옇게 뜨거나, HDR 표시가 남아 너무 밝게 나온다."""
    if not ffmpeg_utils.is_hdr(info):
        return ""
    trc = info["color_transfer"]
    npl = 203 if trc == "arib-std-b67" else 100          # HLG 기준 백색 203nit, PQ는 100nit 기준
    tm = "mobius:param=0.3" if o.hdr_tonemap == "mobius" else "hable"
    return (f"zscale=tin={trc}:min={info.get('color_space') or 'bt2020nc'}:pin={info.get('color_primaries') or 'bt2020'}"
            f":rin=tv:t=linear:npl={npl},format=gbrpf32le,zscale=p=bt709,"
            f"tonemap=tonemap={tm}:desat=0,zscale=t=bt709:m=bt709:r=tv,")


SDR_TAGS = ["-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv"]


def atempo_chain(speed: float) -> str:
    """atempo는 한 번에 0.5~2.0배만 되므로 나눠서 잇는다."""
    parts, s = [], speed
    while s > 2.0:
        parts.append("atempo=2.0")
        s /= 2.0
    while s < 0.5:
        parts.append("atempo=0.5")
        s /= 0.5
    parts.append(f"atempo={s:.6g}")
    return ",".join(parts)


def grade_filter(o: ExportOptions) -> str:
    """밝기·대비·채도 보정 필터 (끝에 쉼표). 보정이 없으면 ""."""
    b, c, s = float(o.brightness or 0), float(o.contrast or 0), float(o.saturation or 0)
    if not (b or c or s):
        return ""
    return (f"format=yuv420p,eq=gamma={2 ** (b / 50):.4f}:contrast={1 + c / 100:.3f}"
            f":saturation={max(0.0, 1 + s / 100):.3f},")


def source_look(info: dict, o: ExportOptions) -> str:
    """원본 영상에 거는 색: HDR→SDR 변환 + 밝기·색 보정 (끝에 쉼표)."""
    return to_sdr(info, o) + grade_filter(o)


def preview_options(base: ExportOptions | None = None) -> ExportOptions:
    """편집 화면용 저해상도 프록시."""
    return replace(base or ExportOptions(), width=540, height=960, fps=30, crf=30, preset="ultrafast")


def output_size(o: ExportOptions, src_w: int | None, src_h: int | None):
    if o.aspect == "9:16" or not (src_w and src_h):
        return o.width, o.height
    h = min(o.height, src_h) // 2 * 2
    return round(src_w * h / src_h / 2) * 2, h


def line_key(start: float) -> str:
    """자막 줄 → 레이어 지정(line_layers)의 키: 원본 기준 시작 시간."""
    return f"{float(start):.2f}"


def speaker_layer(speaker_id: str) -> str:
    """화자 색 레이어 id (기본 자막 + 그 화자 글자색)."""
    return f"main~{speaker_id}"


def _base_layer_id(o: ExportOptions, k: str) -> str:
    """자막 줄(키)의 트랙 스타일: 고른 자막 레이어 > 화자 색 > 기본 자막."""
    lid = (o.line_layers or {}).get(k)
    if lid and lid != "main":
        return lid
    if o.speakers:
        sid = (o.line_speakers or {}).get(k) or o.speakers[0]["id"]
        return speaker_layer(sid)
    return "main"


STYLE_FIELDS = {f.name for f in fields(SubtitleStyle)}


def clean_override(ov: dict | None) -> dict:
    """줄마다 바꾼 모양에서 쓸 수 있는 값만 (스타일 칸 + 효과)."""
    return {k: v for k, v in (ov or {}).items() if k in STYLE_FIELDS or k == "effect"}


def override_id(base: str, ov: dict) -> str:
    """트랙 스타일 + 줄마다 바꾼 모양 → 따로 만든 레이어 id (같은 모양이면 같은 id)."""
    h = hashlib.md5(json.dumps(clean_override(ov), sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:8]
    return f"{base}~s{h}"


def _track_ids(o: ExportOptions) -> set:
    ids = {"main"}
    ids |= {speaker_layer(sp["id"]) for sp in o.speakers or []
            if sp.get("color") and sp["color"].upper() != o.style.color.upper()}
    ids |= {L["id"] for L in o.layers or [] if L.get("enabled", True) and L.get("kind", "subs") == "subs"}
    return ids


def line_layer_id(o: ExportOptions, start: float, _ids: set | None = None) -> str:
    """자막 줄(원본 시작 시간)에 쓸 레이어 id: 고른 자막 레이어 > 화자 색 > 기본 자막. 이 줄만 바꾼 모양이 있으면
    그 위에 덮은 따로 만든 레이어."""
    k = line_key(start)
    base = _base_layer_id(o, k)
    ov = clean_override((o.line_styles or {}).get(k))
    if not ov:
        return base
    ids = _ids if _ids is not None else _track_ids(o)
    return override_id(base if base in ids else "main", ov)


def layer_list(o: ExportOptions) -> list[dict]:
    """ASS·캡컷에 쓰는 레이어 목록. 맨 앞은 기본 자막(id "main"), 고정 문구는 자막 위(z가 큼)."""
    out = [{"id": "main", "kind": "subs", "style": o.style, "effect": o.main_effect, "raw": False, "z": 0}]
    for sp in o.speakers or []:                          # 화자별 색: 기본 자막과 같은 모양, 글자색만 다름
        if sp.get("color") and sp["color"].upper() != o.style.color.upper():
            out.append({**out[0], "id": speaker_layer(sp["id"]), "style": replace(o.style, color=sp["color"])})
    for i, L in enumerate(o.layers or []):
        if not L.get("enabled", True):
            continue
        text = L.get("kind") == "text"
        out.append({"id": L["id"], "kind": L.get("kind", "subs"), "style": SubtitleStyle.from_dict(L.get("style")),
                    "effect": L.get("effect", "none"), "raw": text, "z": (20 if text else 1) + i,
                    "text": L.get("text", ""), "highlight": L.get("highlight", "#FFE400"),
                    "start": L.get("start"), "end": L.get("end")})
    by_id = {L["id"]: L for L in out}
    for k, ov in (o.line_styles or {}).items():           # 줄마다 바꾼 모양 → 트랙 스타일을 덮은 레이어
        ov = clean_override(ov)
        if not ov:
            continue
        base = _base_layer_id(o, k)
        base = base if base in by_id and by_id[base]["kind"] == "subs" else "main"
        oid = override_id(base, ov)
        if oid in by_id:
            continue
        B = by_id[base]
        st = SubtitleStyle.from_dict({**B["style"].to_dict(), **{f: v for f, v in ov.items() if f != "effect"}})
        L = {**B, "id": oid, "style": st, "effect": ov.get("effect", B["effect"])}
        out.append(L)
        by_id[oid] = L
    return out


def clip_events(subs, plan: Plan, o: ExportOptions, ending: Ending | None = None, marks: bool = False):
    """구간 자막 + 고정 문구: [(s, e, text, layer_id)] 최종 영상 시간(배속·엔딩 적용 후).
    자막 줄마다 지정한 레이어(o.line_layers)의 스타일로 줄을 나눈다. 고정 문구 text는 강조 표시(*·|)가 남은 원문."""
    layers = layer_list(o)
    styles = {L["id"]: L["style"] for L in layers}
    sub_ids = {L["id"] for L in layers if L["kind"] == "subs"}
    groups: dict[str, list] = {}
    ids = _track_ids(o)
    per_key = spans.span_index(o.line_spans)[1] if marks and o.line_spans else {}
    for row in subs:
        lid = line_layer_id(o, row[0], ids)
        row = tuple(row[:3])
        items = per_key.get(line_key(row[0]))
        if items:                                        # 글자 일부 꾸밈 표시 (ASS·타임라인 화면용, marks=True일 때만)
            row = (row[0], row[1], spans.mark(row[2], items))
        groups.setdefault(lid if lid in sub_ids else "main", []).append(row)
    sp = o.speed or 1.0                                  # 배속이면 최종 영상 시간 = 릴스 시간 / 배속
    events = []
    for lid, rows in groups.items():
        st = styles[lid]
        main = split_for_reels(segment_subs(rows, plan.seg_s, plan.seg_e, plan.cuts), st.max_chars, st.max_lines)
        for a, b, t in plan.map_events([s.as_tuple() for s in main]):
            events.append((round(a / sp, 3), round(b / sp, 3), t, lid) if sp != 1.0 else (a, b, t, lid))
    total = plan.length / sp
    if ending and ending.active:
        e0, e1 = ending.window(total)
        total = e1
        rows = [(float(a), float(b), str(t)) for a, b, t in ending.subs if str(t or "").strip() and float(b) > float(a)]
        if ending.mode == "over" and rows:               # 엔딩 자막이 있으면 그동안 본편 자막은 내린다
            events = [(a, round(min(b, e0), 3), t, lid) for a, b, t, lid in events if a < e0 - 0.2]
        for x in split_for_reels(rows, o.style.max_chars, o.style.max_lines):
            a, b = round(e0 + x.start, 3), round(min(e1, e0 + x.end), 3)
            if b - a >= 0.2:
                events.append((a, b, x.text, "main"))
    for L in layers:                                     # 고정 문구: 비워 두면 처음부터 / 끝까지
        if L["kind"] != "text" or not L["text"].strip():
            continue
        a = max(0.0, float(L["start"] or 0.0))
        b = min(total, float(L["end"])) if L["end"] not in (None, "") else total
        if b - a >= 0.1:
            events.append((round(a, 3), round(b, 3), L["text"], L["id"]))
    return sorted(events, key=lambda x: (x[0], x[1], x[3]))


def clip_subs(subs, plan: Plan, o: ExportOptions, ending: Ending | None = None):
    """말 자막만 [(s, e, text)] (고정 문구 제외) — SRT·캡컷 자막·화면의 자막 표용."""
    text_ids = {L["id"] for L in layer_list(o) if L["kind"] == "text"}
    return [(a, b, t) for a, b, t, lid in clip_events(subs, plan, o, ending) if lid not in text_ids]


def frame_crop(o: ExportOptions, nine16: bool) -> str:
    """원본에서 잘라 쓸 부분 (확대·위치). nine16이면 9:16 크롭까지 한 번에. 끝에 쉼표. 그대로면 ""."""
    z = max(1.0, float(o.zoom or 100) / 100)
    px = max(-1.0, min(1.0, float(o.pan_x or 0) / 100))
    py = max(-1.0, min(1.0, float(o.pan_y or 0) / 100))
    if nine16:
        w, h = f"min(iw,ih*9/16)/{z:g}", f"min(ih,iw*16/9)/{z:g}"
    elif z == 1 and not (px or py):
        return ""
    else:
        w, h = f"iw/{z:g}", f"ih/{z:g}"
    return f"crop=w='{w}':h='{h}':x='(iw-ow)/2*(1+{px:g})':y='(ih-oh)/2*(1+{py:g})',"


def _layout(src: str, dst: str, o: ExportOptions, W: int, H: int, tag: str, main: bool) -> list[str]:
    """화면 맞추기. 9:16은 크롭/흐림 배경, 원본 비율은 본편=그대로, 추가 영상=가운데 맞춤 + 검은 여백.
    main(원본 영상)이면 확대·위치(frame_crop)를 먼저 건다."""
    if main and o.aspect == "9:16" and o.fill != "blur":
        return [f"{src}{frame_crop(o, True)}scale={W}:{H},setsar=1{dst}"]
    if main and frame_crop(o, False):
        src2 = f"[{tag}zc]"
        out = [f"{src}{frame_crop(o, False).rstrip(',')}{src2}"]
        return out + _layout(src2, dst, replace(o, zoom=100.0, pan_x=0.0, pan_y=0.0), W, H, tag, main)
    if o.aspect == "9:16" and o.fill == "blur":
        return [f"{src}split[{tag}bg][{tag}fg]",
                f"[{tag}bg]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},boxblur=20:2[{tag}bgb]",
                f"[{tag}fg]scale={W}:{H}:force_original_aspect_ratio=decrease[{tag}fgs]",
                f"[{tag}bgb][{tag}fgs]overlay=(W-w)/2:(H-h)/2,setsar=1{dst}"]
    if o.aspect == "9:16":
        return [f"{src}crop='min(iw,ih*9/16)':'min(ih,iw*16/9)',scale={W}:{H},setsar=1{dst}"]
    if main:
        return [f"{src}scale={W}:{H},setsar=1{dst}"]
    return [f"{src}scale={W}:{H}:force_original_aspect_ratio=decrease,"
            f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2,setsar=1{dst}"]


def build_graph(plan: Plan, o: ExportOptions, info: dict, ins_info: list[dict], overlays: list[Overlay],
                subs_file: str | None, fonts_dir: str | None, ov_info: list[dict] | None = None,
                ending: Ending | None = None, src_file: str | None = None, end_info: dict | None = None):
    """filter_complex 문자열과 입력 목록. 입력 0 = 원본(-ss seg_s), 그다음 끼워넣기들, 덮기들, 엔딩 화면, 목소리.
    반환: (inputs: [[ffmpeg 입력 인자...]], graph: str)"""
    W, H = output_size(o, info.get("width"), info.get("height"))
    fps = o.fps or round(info.get("fps") or 30, 3)
    ov_info = ov_info or [{} for _ in overlays]

    def norm_for(i: dict) -> str:                       # 화면 크기 맞춘 뒤: (HDR→SDR) + fps + 8비트
        return f"{to_sdr(i, o)}fps={fps:g},format=yuv420p"
    norm = f"{source_look(info, o)}fps={fps:g},format=yuv420p"     # 원본만 밝기·색 보정
    inputs, parts = [], []
    mains = [p for p in plan.pieces if p.kind == "main"]

    # 본편: 화면 맞춤 → 조각 수만큼 나눠서 trim
    n = len(mains)
    if n:
        parts += _layout("[0:v]", "[m_lay]", o, W, H, "m", main=True)
        parts.append(f"[m_lay]{norm},split={n}" + "".join(f"[mv{j}]" for j in range(n)) if n > 1
                     else f"[m_lay]{norm}[mv0]")
        if info.get("has_audio"):
            parts.append(f"[0:a]{AUDIO_FMT},asplit={n}" + "".join(f"[ma{j}]" for j in range(n)) if n > 1
                         else f"[0:a]{AUDIO_FMT}[ma0]")

    seq, j = [], 0
    for k, p in enumerate(plan.pieces):
        if p.kind == "main":
            a, b = p.a - plan.seg_s, p.b - plan.seg_s
            parts.append(f"[mv{j}]trim=start={a:.3f}:end={b:.3f},setpts=PTS-STARTPTS[pv{k}]")
            if info.get("has_audio"):
                parts.append(f"[ma{j}]atrim=start={a:.3f}:end={b:.3f},asetpts=PTS-STARTPTS[pa{k}]")
            else:
                parts.append(f"anullsrc=r=48000:cl=stereo,atrim=end={p.length:.3f}[pa{k}]")
            j += 1
        else:
            ins: Insert = plan.inserts[p.index]
            ii = len(inputs) + 1
            if is_image(ins.file):
                inputs.append(["-loop", "1", "-framerate", f"{fps:g}", "-t", f"{ins.length:.3f}", "-i", ins.file])
            else:
                inputs.append(["-ss", f"{ins.src_in:.3f}", "-t", f"{ins.length:.3f}", "-i", ins.file])
            parts.append(f"[{ii}:v]setpts=PTS-STARTPTS[iv{k}]")
            parts += _layout(f"[iv{k}]", f"[il{k}]", o, W, H, f"i{k}", main=False)
            # 길이를 정확히 맞춘다 (짧으면 마지막 화면 유지)
            parts.append(f"[il{k}]{norm_for(ins_info[p.index])},tpad=stop_mode=clone:stop_duration={ins.length:.3f},"
                         f"trim=end={ins.length:.3f},setpts=PTS-STARTPTS[pv{k}]")
            if ins.audio and ins_info[p.index].get("has_audio"):
                parts.append(f"[{ii}:a]{AUDIO_FMT},asetpts=PTS-STARTPTS,apad,atrim=end={ins.length:.3f}[pa{k}]")
            else:
                parts.append(f"anullsrc=r=48000:cl=stereo,atrim=end={ins.length:.3f}[pa{k}]")
        seq.append(f"[pv{k}][pa{k}]")
    parts.append("".join(seq) + f"concat=n={len(seq)}:v=1:a=1[cv][ca]")

    # 화면 덮기
    base = "[cv]"
    for oi, ov in enumerate(overlays):
        segs = plan.overlay_segments(ov)
        if not segs:
            continue
        ii = len(inputs) + 1
        if is_image(ov.file):
            inputs.append(["-loop", "1", "-framerate", f"{fps:g}", "-t", f"{plan.length + 1:.3f}", "-i", ov.file])
        else:
            inputs.append(["-i", ov.file])
        parts.append(f"[{ii}:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1,"
                     f"{norm_for(ov_info[oi])}"
                     + (f",split={len(segs)}" + "".join(f"[o{oi}_{q}]" for q in range(len(segs)))
                        if len(segs) > 1 else f"[o{oi}_0]"))
        for q, (s, e, src) in enumerate(segs):
            if is_image(ov.file):
                parts.append(f"[o{oi}_{q}]trim=end={e - s:.3f},setpts=PTS-STARTPTS+{s:.3f}/TB[os{oi}_{q}]")
            else:
                parts.append(f"[o{oi}_{q}]trim=start={src:.3f}:end={src + e - s:.3f},"
                             f"setpts=PTS-STARTPTS+{s:.3f}/TB[os{oi}_{q}]")
            nxt = f"[b{oi}_{q}]"
            parts.append(f"{base}[os{oi}_{q}]overlay=0:0:eof_action=pass:enable='between(t,{s:.3f},{e:.3f})'{nxt}")
            base = nxt

    if abs(o.speed - 1.0) > 1e-6:                       # 배속: 화면은 시간축 압축 후 fps 다시 맞춤, 소리는 음높이 유지
        parts.append(base + f"setpts=PTS/{o.speed:.6g},fps={fps:g}[vsp]")
        parts.append(f"[ca]{atempo_chain(o.speed)}[asp]")
    else:
        parts += [base + "null[vsp]", "[ca]anull[asp]"]
    vcur, acur = "[vsp]", "[asp]"

    if ending and ending.active:                        # 엔딩 멘트 (배속 없음)
        e0, e1 = ending.window(plan.length / (o.speed or 1.0))
        L = e1 - e0
        bg = max(0.0, float(ending.bg_volume))
        if ending.mode == "append":
            ii = len(inputs) + 1
            pic, ei = ending.picture, end_info or {}
            if pic == "file" and is_image(ending.file):
                inputs.append(["-loop", "1", "-framerate", f"{fps:g}", "-t", f"{L:.3f}", "-i", ending.file])
            elif pic == "file":
                inputs.append(["-ss", f"{ending.src_in:.3f}", "-t", f"{L:.3f}", "-i", ending.file])
            elif pic == "freeze":                       # 마지막 본편 장면 한 장
                last = (plan.keeps[-1][1] if plan.keeps else plan.seg_e) - 0.1
                inputs.append(["-ss", f"{max(0.0, last):.3f}", "-t", "0.5", "-i", src_file])
                ei = info
            elif pic == "fast":                         # 원본 장면 빨리감기 (L × 배속 초를 L초에)
                k = max(1.0, float(ending.ff_speed))
                inputs.append(["-ss", f"{ending.src_in:.3f}", "-t", f"{L * k + 0.1:.3f}", "-i", src_file])
                ei = info
            else:                                       # 원본 이어서
                inputs.append(["-ss", f"{plan.seg_e:.3f}", "-t", f"{L:.3f}", "-i", src_file])
                ei = info
            first = "trim=end_frame=1," if pic == "freeze" else ""
            fast = f"/{max(1.0, float(ending.ff_speed)):.6g}" if pic == "fast" else ""
            parts.append(f"[{ii}:v]{first}setpts=(PTS-STARTPTS){fast}[env]")
            parts += _layout("[env]", "[enl]", o, W, H, "e", main=pic != "file")
            parts.append(f"[enl]{norm if ei is info else norm_for(ei)},tpad=stop_mode=clone:stop_duration={L:.3f},"
                         f"trim=end={L:.3f},setpts=PTS-STARTPTS[ev]")
            if pic != "freeze" and ei.get("has_audio") and bg > 0 and not (pic == "file" and is_image(ending.file)):
                tempo_ = f"{atempo_chain(max(1.0, float(ending.ff_speed)))}," if pic == "fast" else ""
                parts.append(f"[{ii}:a]{AUDIO_FMT},asetpts=PTS-STARTPTS,{tempo_}volume={bg:.3f},apad,atrim=end={L:.3f}[ea]")
            else:
                parts.append(f"anullsrc=r=48000:cl=stereo,atrim=end={L:.3f}[ea]")
            parts.append(f"{vcur}{acur}[ev][ea]concat=n=2:v=1:a=1[vend][aend]")
            vcur, acur = "[vend]", "[aend]"
        elif bg < 0.999:                                # 마지막 부분 위에: 그동안 영상 소리만 줄인다
            parts.append(f"{acur}volume={bg:.3f}:enable='between(t,{e0:.3f},{e1:.3f})'[aduck]")
            acur = "[aduck]"
        if ending.voice:
            ii = len(inputs) + 1
            inputs.append(["-i", ending.voice])
            ms = int(round(e0 * 1000))
            parts.append(f"[{ii}:a]{AUDIO_FMT},asetpts=PTS-STARTPTS,volume={ending.voice_volume:.3f},"
                         f"atrim=end={L:.3f},adelay={ms}|{ms}[vo]")
            parts.append(f"{acur}[vo]amix=inputs=2:duration=first:normalize=0[amix]")
            acur = "[amix]"

    if subs_file:                                       # 자막은 배속·엔딩 적용 뒤 시간으로 만든다 (clip_subs)
        parts.append(f"{vcur}subtitles={subs_file}" + (f":fontsdir={fonts_dir}" if fonts_dir else "") + "[vout]")
    else:
        parts.append(f"{vcur}null[vout]")
    parts.append(f"{acur}anull[aout]")
    return inputs, ";".join(parts)


def _prepare_subs(work: Path, events, o: ExportOptions, info: dict):
    """작업 폴더에 clip.ass (+ 레이어들이 쓰는 폰트 파일 복사). events: [(s, e, text)] 또는 [(s, e, text, layer_id)].
    반환: (subs_file, fonts_dir)."""
    if not (o.burn_subs and events):
        return None, None
    pw, ph = play_res(o.aspect, info.get("width"), info.get("height"))
    layers = layer_list(o)
    by_id = {L["id"]: L for L in layers}
    rows = []
    for ev in events:
        L = by_id.get(ev[3] if len(ev) > 3 else "main", by_id["main"])
        text = title_markup(ev[2], L["style"], L["highlight"]) if L["raw"] else ev[2]   # 고정 문구: *강조*·| 줄바꿈
        rows.append((ev[0], ev[1], text, L["id"]))
    table = spans.span_index(o.line_spans)[0]
    (work / SUB_FILE).write_text(build_ass_layers(rows, layers, pw, ph, spans=table), encoding="utf-8")
    fonts = list(dict.fromkeys([L["style"].font_file for L in layers] + [x.get("font_file") for x in table]))
    fonts = [f for f in fonts if f and Path(f).is_file()]
    if not fonts:
        return SUB_FILE, None
    (work / FONT_DIR).mkdir(exist_ok=True)
    for i, ff in enumerate(fonts):                       # libass는 파일 이름이 아니라 폰트 안의 이름으로 찾는다
        shutil.copyfile(ff, work / FONT_DIR / (f"font{i}" + Path(ff).suffix.lower()))
    return SUB_FILE, FONT_DIR


def measure_brightness(src: Path, times, o: ExportOptions | None = None, ffmpeg: str | None = None) -> float | None:
    """원본 몇 장면의 평균 밝기 (0~255, HDR이면 변환한 뒤, 보정은 빼고). 읽지 못하면 None."""
    import re
    o = replace(o or ExportOptions(), brightness=0.0, contrast=0.0, saturation=0.0)
    info = ffmpeg_utils.media_info(Path(src))
    vals = []
    for t in times:
        r = subprocess.run([ffmpeg or ffmpeg_utils.ffmpeg_exe(), "-hide_banner", "-ss", f"{max(0.0, t):.3f}", "-i", str(src),
                            "-frames:v", "1", "-vf", f"{to_sdr(info, o)}scale=-2:360,format=yuv420p,signalstats,metadata=print",
                            "-f", "null", "-"], capture_output=True, text=True, encoding="utf-8", errors="replace")
        m = re.search(r"lavfi\.signalstats\.YAVG=([\d.]+)", r.stderr)
        if m:
            vals.append(float(m.group(1)))
    return sum(vals) / len(vals) if vals else None


AUTO_TARGET = 125.0            # 자동 밝기 목표 (휴대폰 HDR 원본을 변환했을 때 실내 장면 평균이 대략 120~140)


def auto_brightness(yavg: float, target: float = AUTO_TARGET) -> float:
    """평균 밝기 → 목표에 맞추는 '밝기' 값 (-50~50). eq 감마: 출력 = 입력^(1/감마), 감마 = 2^(값/50)."""
    import math
    x, y = min(0.98, max(0.02, yavg / 255)), min(0.98, max(0.02, target / 255))
    gamma = math.log(x) / math.log(y)
    return round(max(-50.0, min(50.0, 50 * math.log2(gamma))))


def media_info_any(path) -> dict:
    """영상·사진 모두. 사진은 duration 0, has_audio False."""
    if is_image(path):
        info = ffmpeg_utils.media_info(Path(path))
        return {**info, "duration": 0.0, "has_audio": False}
    return ffmpeg_utils.media_info(Path(path))


def export_clip(src: Path, seg_s: float, seg_e: float, cuts, subs, out_mp4: Path,
                o: ExportOptions | None = None, progress=None, ffmpeg: str | None = None,
                inserts: list[Insert] = (), overlays: list[Overlay] = (), ending: Ending | None = None) -> dict:
    """구간 [seg_s, seg_e](원본 기준)을 컷·끼워넣기·덮기 적용해 out_mp4로. 같은 이름의 .srt(릴스 시간)도 쓴다.
    progress(0~1) 콜백. 반환: {"mp4", "srt", "duration"}."""
    o = o or ExportOptions()
    src, out_mp4 = Path(src), Path(out_mp4)
    info = ffmpeg_utils.media_info(src)
    seg_e = min(seg_e, info["duration"] or seg_e)
    ending = ending if ending and ending.active else None
    for f in [x.file for x in inserts] + [x.file for x in overlays] + (ending.files() if ending else []):
        if not Path(f).is_file():
            raise ffmpeg_utils.FFmpegError(f"추가한 파일을 찾을 수 없습니다: {f}")
    ins_info = [media_info_any(x.file) for x in inserts]
    ov_info = [media_info_any(x.file) for x in overlays]
    end_info = media_info_any(ending.file) if ending and ending.picture == "file" and ending.mode == "append" else None
    if ending and ending.fast and ending.fast_range()[1] > (info["duration"] or 0) + 0.05:
        raise ffmpeg_utils.FFmpegError(f"빨리감기 엔딩에 쓸 원본이 모자랍니다 (원본 {ending.fast_range()[0]:.1f}초부터 "
                                       f"{ending.length * ending.ff_speed:.1f}초 필요, 원본 길이 {info['duration']:.1f}초). "
                                       "시작점을 앞당기거나 배속·길이를 줄이세요.")
    plan = Plan(seg_s, seg_e, cuts, inserts)
    if not plan.pieces:
        raise ffmpeg_utils.FFmpegError("남길 구간이 없습니다 (구간 전체가 컷).")
    total = plan.length / (o.speed or 1.0)
    if ending:
        total = ending.window(total)[1]

    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    events = clip_events(subs or [], plan, o, ending, marks=True)
    text_ids = {L["id"] for L in layer_list(o) if L["kind"] == "text"}
    out_srt = write_srt([(a, b, spans.strip(t)) for a, b, t, lid in events if lid not in text_ids],   # SRT는 말 자막만
                        out_mp4.with_suffix(".srt"))

    with tempfile.TemporaryDirectory(prefix="reelcutter_") as work:
        work = Path(work)
        subs_file, fonts_dir = _prepare_subs(work, events, o, info)
        tmp_out = work / "out.mp4"           # 실패 시 반쯤 쓴 파일이 남지 않게 임시로 만든 뒤 옮김
        extra, fc = build_graph(plan, o, info, ins_info, list(overlays), subs_file, fonts_dir, ov_info,
                                ending, str(src), end_info)
        cmd = [ffmpeg or ffmpeg_utils.ffmpeg_exe(), "-y", "-hide_banner", "-nostats", "-progress", "pipe:1",
               "-ss", f"{seg_s:.3f}", "-t", f"{seg_e - seg_s:.3f}", "-i", str(src)]
        for args in extra:
            cmd += [str(a) for a in args]
        cmd += ["-filter_complex", fc, "-map", "[vout]", "-map", "[aout]", "-c:a", "aac", "-b:a", "192k",
                "-c:v", "libx264", "-preset", o.preset, "-crf", str(o.crf), "-pix_fmt", "yuv420p",
                *SDR_TAGS,                                                   # 결과는 항상 일반(SDR) BT.709로 표시
                "-fps_mode", "cfr", "-r", f"{o.fps or round(info.get('fps') or 30, 3):g}",   # 이어 붙여도 일정한 fps
                "-t", f"{total:.3f}", "-movflags", "+faststart", str(tmp_out)]
        _run_with_progress(cmd, work, total, progress)
        shutil.move(str(tmp_out), str(out_mp4))
    return {"mp4": out_mp4, "srt": out_srt, "duration": round(total, 3)}


def audio_clip(src: Path, start: float, end: float, cache_dir: Path, pad: float = 0.3,
               ffmpeg: str | None = None) -> Path:
    """자막 확인용: 원본 [start - pad, end + pad] 소리만 잘라 작은 m4a로 (컷 적용 전 원래 소리).
    같은 구간은 cache_dir에 남겨 다시 쓴다."""
    a, b = max(0.0, start - pad), end + pad
    out = Path(cache_dir) / f"{Path(src).stem[:20]}_{a:.2f}-{b:.2f}.m4a"
    if out.exists():
        return out
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name("tmp_" + out.name)
    ffmpeg_utils.run([ffmpeg or ffmpeg_utils.ffmpeg_exe(), "-y", "-hide_banner", "-ss", f"{a:.3f}", "-t", f"{b - a:.3f}",
                      "-i", str(src), "-vn", "-ac", "1", "-c:a", "aac", "-b:a", "96k", str(tmp)])
    tmp.replace(out)
    return out


def render_style_frame(src: Path, t: float, text: str, out_png: Path, o: ExportOptions | None = None,
                       ffmpeg: str | None = None, layer_id: str = "main", with_texts: bool = True) -> Path:
    """스타일 확인용: 원본 t초 장면 한 장에 text(layer_id 레이어 스타일, 줄나눔 적용)를 입혀 PNG로.
    with_texts면 고정 문구 레이어도 함께 (최종 화면 구성 확인). 영상 인코딩 없이 빠르다.
    효과(나타나기 등)는 빼고 다 나타난 뒤 모습을 그린다 (그림 한 장은 효과의 첫 순간이 되므로)."""
    o = o or ExportOptions()
    o = replace(o, burn_subs=True, main_effect="none", layers=[{**L, "effect": "none"} for L in o.layers or []])
    src, out_png = Path(src), Path(out_png)
    info = ffmpeg_utils.media_info(src)
    t = max(0.0, min(t, max(0.0, (info["duration"] or t) - 0.1)))
    layers = layer_list(o)
    L = next((x for x in layers if x["id"] == layer_id), layers[0])
    events = []
    if L["kind"] == "subs":
        lines = split_for_reels([(0.0, 10.0, text)], L["style"].max_chars, L["style"].max_lines)
        events += [(0.0, 10.0, lines[0].text, L["id"])] if lines else []
    events += [(0.0, 10.0, x["text"], x["id"]) for x in layers
               if x["kind"] == "text" and x["text"].strip() and (with_texts or x["id"] == layer_id)]
    W, H = output_size(o, info.get("width"), info.get("height"))
    out_png.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="reelcutter_") as work:
        work = Path(work)
        subs_file, fonts_dir = _prepare_subs(work, events, o, info)
        parts = _layout("[0:v]", "[lay]", o, W, H, "m", main=True)
        sub = f"subtitles={subs_file}" + (f":fontsdir={fonts_dir}" if fonts_dir else "") if subs_file else "null"
        parts.append(f"[lay]{source_look(info, o)}{sub}[vout]")          # 미리보기도 최종 영상과 같은 색
        ffmpeg_utils.run([ffmpeg or ffmpeg_utils.ffmpeg_exe(), "-y", "-hide_banner", "-ss", f"{t:.3f}",
                          "-i", str(src), "-filter_complex", ";".join(parts), "-map", "[vout]", "-frames:v", "1",
                          str(work / "frame.png")], cwd=work)
        shutil.move(str(work / "frame.png"), str(out_png))
    return out_png


def _run_with_progress(cmd, cwd: Path, total: float, progress):
    err_path = cwd / "ffmpeg_stderr.txt"
    with open(err_path, "w", encoding="utf-8", errors="replace") as err:
        proc = subprocess.Popen(cmd, cwd=str(cwd), stdout=subprocess.PIPE, stderr=err,
                                text=True, encoding="utf-8", errors="replace")
        for line in proc.stdout:
            if progress and line.startswith("out_time_us=") and total > 0:
                try:
                    progress(min(1.0, int(line.split("=")[1]) / 1e6 / total))
                except ValueError:
                    pass
        proc.wait()
    if proc.returncode != 0:
        raise ffmpeg_utils.FFmpegError("내보내기 실패:\n" + ffmpeg_utils.tail(
            err_path.read_text(encoding="utf-8", errors="replace")))
    if progress:
        progress(1.0)
