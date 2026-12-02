"""(선택) 캡컷 프로젝트(초안) 만들기 — pycapcut 사용 (pip install pycapcut).
영상을 미리 합치지 않고 타임라인 그대로 옮겨서 캡컷에서 계속 고칠 수 있게 한다.
  트랙 '본편'   : 원본 조각(무음·직접 컷 적용) + 끼워넣기, 배속 적용
  트랙 '덮기'   : 화면 덮기(B롤), 소리 없음
  트랙 '자막'   : 자막 한 줄 = 텍스트 하나 (줄마다 고른 레이어 스타일을 비슷하게 옮김, 폰트는 캡컷 기본)
  트랙 '문구 …' : 고정 문구 레이어마다 하나 (썸네일 제목을 영상 내내 위에 두기 등)
  트랙 '엔딩 목소리': 엔딩 멘트 녹음 (엔딩 동안 본편 소리는 줄임)
실패해도 mp4/SRT 내보내기에는 영향이 없다 (원칙 3). 생성된 초안은 Windows용 캡컷에서 연다.
pycapcut(https://github.com/GuanYixuan/pyCapCut)은 저장소에 라이선스 표기가 없어 코드를 복사하지 않고 설치해서만 쓴다."""
import os
from pathlib import Path

from core import ffmpeg_utils
from core.compose import Ending, Insert, Overlay, Plan, is_image
from core.style import px_border_to_cc, px_to_cc
from core.export import ExportOptions, clip_events, layer_list, output_size, source_look, to_sdr
from core.style import plain_markup

SEC = 1_000_000                       # 캡컷 시간 단위: 마이크로초 (원칙 5)


class CapCutError(RuntimeError):
    pass


def default_draft_dir() -> Path | None:
    """캡컷 초안 폴더. 환경변수 CAPCUT_DRAFT_DIR가 있으면 그것, 없으면 Windows 기본 위치."""
    env = os.environ.get("CAPCUT_DRAFT_DIR")
    if env:
        return Path(env)
    p = Path(os.environ.get("LOCALAPPDATA", "")) / "CapCut" / "User Data" / "Projects" / "com.lveditor.draft"
    return p if p.is_dir() else None


def _cc():
    try:
        import pycapcut
        return pycapcut
    except ImportError:
        raise CapCutError("캡컷 프로젝트 기능에는 pycapcut이 필요합니다. 터미널에서 `pip install pycapcut`을 실행하세요.")


def _us(t: float) -> int:
    return int(round(t * SEC))


def _display_size(info: dict):
    w, h = info.get("width") or 1080, info.get("height") or 1920
    return (h, w) if abs(info.get("rotation") or 0) % 180 == 90 else (w, h)


def _cover_scale(info: dict, W: int, H: int) -> float:
    """캡컷은 소재를 화면 안에 '맞춤'으로 놓는다 → 화면을 꽉 채우려면 이 배율로 키운다."""
    w, h = _display_size(info)
    contain, cover = min(W / w, H / h), max(W / w, H / h)
    return cover / contain


def _pan(info: dict, W: int, H: int, scale: float, o) -> tuple[float, float]:
    """확대한 원본의 위치 → 캡컷 이동값 (단위: 화면 너비·높이의 절반, 위가 +).
    캡컷은 소재를 화면 안에 '맞춤'으로 놓은 뒤 scale만큼 키운다 → 넘치는 만큼 안에서 pan_x·pan_y 비율로 옮긴다."""
    w, h = _display_size(info)
    k = min(W / w, H / h) * scale                       # 화면 픽셀 / 원본 픽셀
    over_x, over_y = max(0.0, w * k - W), max(0.0, h * k - H)
    px, py = float(o.pan_x or 0) / 100, float(o.pan_y or 0) / 100
    return round(-px * over_x / W, 4), round(py * over_y / H, 4)


def _rgb(hex_color: str):
    h = hex_color.lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))


def text_params(style, W: int, H: int, lines: int = 1) -> dict:
    """우리 자막 스타일(세로 1920px 기준) → 캡컷 텍스트 설정(근사값)."""
    cc = _cc()
    px = style.size * H / 1920
    size = round(px_to_cc(style.size, style.font_file), 1)   # 캡컷 글자 크기 (글꼴 윗선~아랫선 비율 반영, core.style)
    center = style.position / 100 * H + lines * px * 1.25 / 2   # 자막 아랫면 위치 + 글자 높이 절반
    params = dict(
        style=cc.TextStyle(size=size, bold=style.bold, italic=style.italic, underline=style.underline,
                           color=_rgb(style.color), alpha=style.opacity,
                           align={"left": 0, "right": 2}.get(style.align, 1),
                           letter_spacing=round(style.spacing / 2)),         # 자간 단위 근사
        clip_settings=cc.ClipSettings(transform_y=round(-1 + 2 * center / H, 4), rotation=style.angle,
                                      scale_x=style.scale_x / 100, scale_y=style.scale_y / 100),
    )
    if style.box:
        params["background"] = cc.TextBackground(color=style.box_color, alpha=style.box_opacity,
                                                 round_radius=max(0.0, min(1.0, style.box_round / 100)),
                                                 height=max(0.0, min(1.0, style.box_height / 100)),
                                                 width=max(0.0, min(1.0, style.box_width / 100)))
    elif style.outline > 0:
        params["border"] = cc.TextBorder(color=_rgb(style.outline_color), width=min(100.0, round(px_border_to_cc(style.outline, size), 1)))
    return params


def _unique_name(folder: Path, name: str) -> str:
    base, n = name, 2
    while (folder / name).exists():
        name = f"{base} ({n})"
        n += 1
    return name


def export_capcut(src: Path, seg_s: float, seg_e: float, cuts, subs, draft_name: str,
                  o: ExportOptions | None = None, inserts: list[Insert] = (), overlays: list[Overlay] = (),
                  draft_dir: Path | None = None, ending: Ending | None = None) -> dict:
    """캡컷 초안을 만든다. 반환: {"path", "name", "video", "overlay", "text"} (각 트랙 조각 수)."""
    cc = _cc()
    o = o or ExportOptions()
    draft_dir = Path(draft_dir) if draft_dir else default_draft_dir()
    if not draft_dir or not draft_dir.is_dir():
        raise CapCutError("캡컷 초안 폴더를 찾지 못했습니다. 캡컷 설정 → 초안 위치를 확인해 경로를 지정하세요.")
    ending = ending if ending and ending.active else None
    for f in [str(src)] + [x.file for x in inserts] + [x.file for x in overlays] + (ending.files() if ending else []):
        if not Path(f).is_file():
            raise CapCutError(f"파일을 찾을 수 없습니다: {f}")

    info = ffmpeg_utils.media_info(Path(src))
    W, H = output_size(ExportOptions(aspect=o.aspect), info.get("width"), info.get("height"))
    plan = Plan(seg_s, min(seg_e, info["duration"] or seg_e), cuts, inserts, o.speed)
    if not plan.pieces:
        raise CapCutError("남길 구간이 없습니다 (구간 전체가 컷).")
    sp = plan.speed
    e0, e1 = ending.window(plan.view_length) if ending else (plan.view_length, plan.view_length)
    e0_us = _us(e0)

    name = _unique_name(draft_dir, draft_name)
    try:
        script = cc.DraftFolder(str(draft_dir)).create_draft(name, W, H, fps=30)
        script.add_track(cc.TrackType.video, "본편")
        script.add_track(cc.TrackType.video, "덮기", relative_index=1)
        script.add_track(cc.TrackType.text, "자막")
        if ending and ending.voice:
            script.add_track(cc.TrackType.audio, "엔딩 목소리")

        materials, infos = {}, {}

        def material(path: str):
            if path not in materials:
                materials[path] = cc.VideoMaterial(path)
                infos[path] = ffmpeg_utils.media_info(Path(path)) if not is_image(path) else _image_info(path)
            return materials[path]

        counts = {"video": 0, "overlay": 0, "text": 0, "voice": 0}

        def add_video(mat, info_, start, tdur, sstart, sdur, speed, vol):
            scale = 1.0 if (o.aspect == "9:16" and o.fill == "blur") else _cover_scale(info_, W, H)
            tx = ty = 0.0
            if mat is materials.get(str(src)):            # 원본 영상: 확대·위치 (끼워넣기·엔딩 파일은 그대로)
                scale *= max(1.0, float(o.zoom or 100) / 100)
                tx, ty = _pan(info_, W, H, scale, o)
            seg = cc.VideoSegment(mat, cc.Timerange(start, tdur), source_timerange=cc.Timerange(sstart, sdur),
                                  speed=speed, volume=vol,
                                  clip_settings=cc.ClipSettings(scale_x=scale, scale_y=scale, transform_x=tx, transform_y=ty))
            if o.aspect == "9:16" and o.fill == "blur":
                seg.add_background_filling("blur", 0.375)
            script.add_segment(seg, "본편")
            counts["video"] += 1
            return seg.end
        cursor = 0                                          # 정수 µs로 이어 붙여 겹침·틈 방지
        for p in plan.pieces:
            if p.kind == "main":
                path, src_in, length, volume = str(src), p.a, p.length, 1.0
            else:
                ins = plan.inserts[p.index]
                path, src_in, length = ins.file, (0.0 if is_image(ins.file) else ins.src_in), ins.length
                volume = 1.0 if ins.audio else 0.0
            mat = material(path)
            src_us = _us(length)
            tgt_us = int(round(src_us / sp))
            src0 = _us(src_in)
            # 엔딩을 마지막 부분 위에 얹으면, 엔딩 시작에서 조각을 나눠 뒤쪽 소리만 줄인다
            chunks = [(cursor, tgt_us, src0, src_us, volume)]
            if ending and ending.mode == "over" and cursor < e0_us < cursor + tgt_us:
                t1 = e0_us - cursor
                s1 = int(round(t1 * sp))
                chunks = [(cursor, t1, src0, s1, volume),
                          (e0_us, tgt_us - t1, src0 + s1, src_us - s1, volume * ending.bg_volume)]
            elif ending and ending.mode == "over" and cursor >= e0_us:
                chunks = [(cursor, tgt_us, src0, src_us, volume * ending.bg_volume)]
            for start, tdur, sstart, sdur, vol in chunks:
                if tdur <= 0 or sdur <= 0:
                    continue
                cursor = add_video(mat, infos[path], start, tdur, sstart, sdur, sp, vol)

        if ending and ending.fast:                        # 원본 장면 빨리감기 엔딩
            L, k = _us(e1 - e0), max(1.0, float(ending.ff_speed))
            cursor = add_video(material(str(src)), infos[str(src)], cursor, L, _us(ending.src_in), int(round(L * k)), k,
                               ending.bg_volume)
        elif ending and ending.mode == "append":          # 엔딩 화면 (배속 없음)
            L = _us(e1 - e0)
            pic, path, s_in, vol = ending.picture, str(src), _us(plan.seg_e), ending.bg_volume
            if pic == "continue" and plan.seg_e + (e1 - e0) > (info["duration"] or 0) - 0.05:
                pic = "freeze"                            # 원본이 모자라면 마지막 장면 정지로
            if pic == "file":
                path, s_in = ending.file, (0 if is_image(ending.file) else _us(ending.src_in))
                if not is_image(path):
                    L_src = min(L, _us(ffmpeg_utils.media_info(Path(path))["duration"]) - s_in)
                    if L_src < L:
                        raise CapCutError("엔딩 영상 파일이 엔딩 길이보다 짧습니다. 길이를 줄이거나 시작점을 앞당기세요.")
            elif pic == "freeze":
                path, s_in, vol = str(draft_dir / name / "ending_frame.png"), 0, 0.0
                last = (plan.keeps[-1][1] if plan.keeps else plan.seg_e) - 0.1
                ffmpeg_utils.run([ffmpeg_utils.ffmpeg_exe(), "-y", "-v", "error", "-ss", f"{max(0.0, last):.3f}",
                                  "-i", str(src), *(["-vf", source_look(info, o).rstrip(",")] if source_look(info, o) else []),
                                  "-frames:v", "1", path])
            cursor = add_video(material(path), infos[path], cursor, L, s_in, L, 1.0, vol)

        if ending and ending.voice:
            vinfo = ffmpeg_utils.media_info(Path(ending.voice))
            dur = min(_us(e1 - e0), _us(vinfo["duration"]))
            if dur > 0:
                script.add_segment(cc.AudioSegment(cc.AudioMaterial(ending.voice), cc.Timerange(e0_us, dur),
                                                   volume=ending.voice_volume), "엔딩 목소리")
                counts["voice"] = 1

        last_end = 0
        for ov in overlays:
            for s, e, src_off in plan.overlay_segments(ov):
                mat = material(ov.file)
                start = max(_us(plan.view(s)), last_end)
                src_us = _us(e - s)
                tgt_us = int(round(src_us / sp))
                scale = _cover_scale(infos[ov.file], W, H)
                seg = cc.VideoSegment(mat, cc.Timerange(start, tgt_us),
                                      source_timerange=cc.Timerange(_us(0.0 if is_image(ov.file) else src_off), src_us),
                                      speed=sp, volume=0.0, clip_settings=cc.ClipSettings(scale_x=scale, scale_y=scale))
                script.add_segment(seg, "덮기")
                last_end = seg.end
                counts["overlay"] += 1

        layers = {L["id"]: L for L in layer_list(o)}
        last_end: dict[str, int] = {}
        for s, e, text, lid in clip_events(subs or [], plan, o, ending):   # 이미 배속·엔딩 적용된 최종 시간
            L = layers.get(lid, layers["main"])
            track = "자막" if L["kind"] == "subs" else f"문구 {lid}"     # 고정 문구는 레이어마다 따로 (겹쳐도 됨)
            if track not in last_end:
                if track != "자막":
                    script.add_track(cc.TrackType.text, track, relative_index=len(last_end) + 1)
                last_end[track] = 0
            if L["kind"] == "text":
                text = plain_markup(text)
            start = max(_us(s), last_end[track])
            dur = _us(e) - start
            if dur <= 0:
                continue
            seg = cc.TextSegment(text, cc.Timerange(start, dur),
                                 **text_params(L["style"], W, H, text.count("\n") + 1))
            script.add_segment(seg, track)
            last_end[track] = start + dur
            counts["text"] += 1

        script.save()
        _fill_meta(draft_dir, name, cursor)
    except CapCutError:
        raise
    except Exception as e:                                 # pycapcut·캡컷 형식 변화 등 — 다른 기능에는 영향 없음
        raise CapCutError(f"캡컷 프로젝트를 만들지 못했습니다: {type(e).__name__}: {e}")
    return {"path": draft_dir / name, "name": name, **counts}


def _fill_meta(draft_dir: Path, name: str, duration_us: int):
    """pycapcut은 draft_meta_info.json의 이름·경로·시각을 비워 둔다 → 캡컷이 만든 초안과 같은 형식으로 채운다
    (비어 있으면 캡컷 목록에 안 보이거나 이름 없이 보일 수 있음)."""
    import json
    import time
    meta_path = draft_dir / name / "draft_meta_info.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    now = int(time.time() * SEC)
    meta.update({
        "draft_name": name,
        "draft_fold_path": (draft_dir / name).as_posix(),
        "draft_root_path": str(draft_dir),
        "tm_draft_create": now,
        "tm_draft_modified": now,
        "tm_duration": duration_us,
    })
    meta_path.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")


def _image_info(path: str) -> dict:
    i = ffmpeg_utils.media_info(Path(path))
    return {**i, "duration": 0.0}
