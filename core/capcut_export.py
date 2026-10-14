"""(선택) 캡컷 프로젝트(초안) 만들기 — pycapcut 사용 (pip install pycapcut).
영상을 미리 합치지 않고 타임라인 그대로 옮겨서 캡컷에서 계속 고칠 수 있게 한다.
  트랙 '본편'   : 원본 조각(무음·직접 컷 적용) + 끼워넣기, 배속 적용
  트랙 '덮기'   : 화면 덮기(B롤), 소리 없음
  트랙 '자막'   : 자막 한 줄 = 텍스트 하나 (스타일은 비슷하게 옮김, 폰트는 캡컷 기본)
실패해도 mp4/SRT 내보내기에는 영향이 없다 (원칙 3). 생성된 초안은 Windows용 캡컷에서 연다.
pycapcut(https://github.com/GuanYixuan/pyCapCut)은 저장소에 라이선스 표기가 없어 코드를 복사하지 않고 설치해서만 쓴다."""
import os
from pathlib import Path

from core import ffmpeg_utils
from core.compose import Insert, Overlay, Plan, is_image
from core.export import ExportOptions, clip_subs, output_size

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


def _rgb(hex_color: str):
    h = hex_color.lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))


def text_params(style, W: int, H: int, lines: int = 1) -> dict:
    """우리 자막 스타일(세로 1920px 기준) → 캡컷 텍스트 설정(근사값)."""
    cc = _cc()
    px = style.size * H / 1920
    size = round(style.size / 12, 1)                   # 캡컷 글자 크기 단위 근사 (72px → 6.0)
    center = style.position / 100 * H + lines * px * 1.25 / 2   # 자막 아랫면 위치 + 글자 높이 절반
    params = dict(
        style=cc.TextStyle(size=size, bold=style.bold, color=_rgb(style.color), align=1),
        clip_settings=cc.ClipSettings(transform_y=round(-1 + 2 * center / H, 4)),
    )
    if style.box:
        params["background"] = cc.TextBackground(color=style.box_color, alpha=style.box_opacity)
    elif style.outline > 0:
        params["border"] = cc.TextBorder(color=_rgb(style.outline_color), width=min(100.0, style.outline * 10))
    return params


def _unique_name(folder: Path, name: str) -> str:
    base, n = name, 2
    while (folder / name).exists():
        name = f"{base} ({n})"
        n += 1
    return name


def export_capcut(src: Path, seg_s: float, seg_e: float, cuts, subs, draft_name: str,
                  o: ExportOptions | None = None, inserts: list[Insert] = (), overlays: list[Overlay] = (),
                  draft_dir: Path | None = None) -> dict:
    """캡컷 초안을 만든다. 반환: {"path", "name", "video", "overlay", "text"} (각 트랙 조각 수)."""
    cc = _cc()
    o = o or ExportOptions()
    draft_dir = Path(draft_dir) if draft_dir else default_draft_dir()
    if not draft_dir or not draft_dir.is_dir():
        raise CapCutError("캡컷 초안 폴더를 찾지 못했습니다. 캡컷 설정 → 초안 위치를 확인해 경로를 지정하세요.")
    for f in [str(src)] + [x.file for x in inserts] + [x.file for x in overlays]:
        if not Path(f).is_file():
            raise CapCutError(f"파일을 찾을 수 없습니다: {f}")

    info = ffmpeg_utils.media_info(Path(src))
    W, H = output_size(ExportOptions(aspect=o.aspect), info.get("width"), info.get("height"))
    plan = Plan(seg_s, min(seg_e, info["duration"] or seg_e), cuts, inserts, o.speed)
    if not plan.pieces:
        raise CapCutError("남길 구간이 없습니다 (구간 전체가 컷).")
    sp = plan.speed

    name = _unique_name(draft_dir, draft_name)
    try:
        script = cc.DraftFolder(str(draft_dir)).create_draft(name, W, H, fps=30)
        script.add_track(cc.TrackType.video, "본편")
        script.add_track(cc.TrackType.video, "덮기", relative_index=1)
        script.add_track(cc.TrackType.text, "자막")

        materials, infos = {}, {}

        def material(path: str):
            if path not in materials:
                materials[path] = cc.VideoMaterial(path)
                infos[path] = ffmpeg_utils.media_info(Path(path)) if not is_image(path) else _image_info(path)
            return materials[path]

        counts = {"video": 0, "overlay": 0, "text": 0}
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
            scale = 1.0 if (o.aspect == "9:16" and o.fill == "blur") else _cover_scale(infos[path], W, H)
            seg = cc.VideoSegment(mat, cc.Timerange(cursor, tgt_us), source_timerange=cc.Timerange(_us(src_in), src_us),
                                  speed=sp, volume=volume, clip_settings=cc.ClipSettings(scale_x=scale, scale_y=scale))
            if o.aspect == "9:16" and o.fill == "blur":
                seg.add_background_filling("blur", 0.375)
            script.add_segment(seg, "본편")
            cursor = seg.end
            counts["video"] += 1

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

        last_end = 0
        for s, e, text in clip_subs(subs or [], plan, o):      # 이미 배속 적용된 최종 시간
            start = max(_us(s), last_end)
            dur = _us(e) - start
            if dur <= 0:
                continue
            seg = cc.TextSegment(text, cc.Timerange(start, dur),
                                 **text_params(o.style, W, H, text.count("\n") + 1))
            script.add_segment(seg, "자막")
            last_end = start + dur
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
