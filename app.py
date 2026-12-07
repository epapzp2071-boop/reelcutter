"""ReelCutter 화면 (Streamlit). 처리 로직은 모두 core/에 있고, 여기서는 화면만 다룬다.
실행: streamlit run app.py"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import uuid
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas  # noqa: F401  plotly는 이미 메모리에 있는 pandas를 그대로 빌려 쓴다 → 다른 스레드가 불러오는 중이면
#                              반쯤 불러온 pandas를 잡아 AttributeError가 난다. 시작할 때 미리 다 불러 둔다.
import plotly.graph_objects as go
import streamlit as st
import streamlit.components.v1 as components
from dotenv import load_dotenv

from core import cache, clipstate, ffmpeg_utils, highlights, history, paths, speakers, sub_edit, sync, tempo, waveform
from core.clipstate import CutMode
from core.export import (AUTO_TARGET, ExportOptions, audio_clip, auto_brightness, clean_override, export_clip,
                         measure_brightness, preview_options, render_style_frame)
from core.ffmpeg_utils import FFmpegError
from core.llm import PROVIDERS, LLMError, get_provider
from core.project import Project, list_projects
from core.project import (delete_layer_preset, delete_style_preset, load_default_style, load_layer_presets,
                          load_style_presets, same_file, save_layer_preset,
                          save_default_style, save_style_preset)
from core.style import ALIGNS, BOX_DEFAULTS, BOX_MODES, BOX_SHAPES, EFFECTS, SubtitleStyle, style_wiped, list_fonts, read_font_faces
from core.subtitles import Sub, SubtitleError, fmt_time, read_srt, split_for_reels
from core.capcut_export import CapCutError, default_draft_dir, export_capcut
from core import fontpack, learn, spans, sub_templates
from core.capcut_import import cuts_of_keeps, import_draft, keep_markup, list_drafts, replace_subtitles, text_position
from core.compose import Ending, Insert, Overlay, Plan, from_dicts, is_image
from core.export import clip_events, clip_subs, layer_list, line_key, line_layer_id, media_info_any
from core.thumbnail import Thumbnail, render_thumbnail
from core.timeline import merge_cuts
from core import timeline_view as tlv

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")

st.set_page_config(page_title="ReelCutter", page_icon="✂️", layout="wide")
S = st.session_state
# 마(말 없는 틈) 제거는 맨 앞 단계가 아니라 편집 화면에서 자막 다음에 릴스마다 정한다 (⚡ 템포)
PAGES = ["① 릴스 추천", "② 편집·내보내기", "③ 제작 기록 · 정리"]
P_REC, P_EDIT, P_HIST = PAGES


def stale_modules() -> list[str]:
    """실행 중에 core/ 코드 파일이 바뀌었는데 메모리에는 예전 코드가 남아 있는 모듈.
    (예전 코드로 내보내면 고친 문제가 그대로 나온다 → 다시 켜도록 알린다)"""
    now, out = time.time(), []
    for name, m in list(sys.modules.items()):
        f = getattr(m, "__file__", None)
        if not f or not (name == "core" or name.startswith("core.")):
            continue
        if not hasattr(m, "_rc_loaded"):
            m._rc_loaded = now
        try:
            if Path(f).stat().st_mtime > m._rc_loaded:
                out.append(name)
        except OSError:
            pass
    return out


if stale_modules():
    st.warning("⚠️ 프로그램 코드가 업데이트되었습니다. 실행 창(검은 창)을 닫고 **run.bat으로 다시 켜야** 고친 내용이 적용됩니다. "
               "이대로 내보내면 예전 방식으로 만들어질 수 있습니다.")


# ── 공통 도우미 ───────────────────────────────────────────────────

def pick_file(kind: str) -> str | None:
    """Windows 파일 선택 창. tkinter는 별도 프로세스에서 띄운다 (Streamlit 스레드와 충돌 방지)."""
    types = {"video": [("영상", "*.mp4 *.mov *.mkv *.avi *.m4v *.webm"), ("모든 파일", "*.*")],
             "srt": [("자막", "*.srt"), ("모든 파일", "*.*")],
             "font": [("폰트", "*.ttf *.otf *.ttc"), ("모든 파일", "*.*")],
             "media": [("영상·사진", "*.mp4 *.mov *.mkv *.avi *.m4v *.webm *.jpg *.jpeg *.png *.webp *.bmp"),
                       ("모든 파일", "*.*")],
             "audio": [("소리", "*.wav *.mp3 *.m4a *.aac *.ogg *.flac *.webm"), ("모든 파일", "*.*")],
             "image": [("사진", "*.jpg *.jpeg *.png *.webp *.bmp"), ("모든 파일", "*.*")]}[kind]
    code = ("import tkinter as tk, tkinter.filedialog as fd, sys, json;"
            "r=tk.Tk(); r.withdraw(); r.attributes('-topmost', True);"
            f"p=fd.askopenfilename(filetypes={types!r});"
            "sys.stdout.buffer.write(p.encode('utf-8'))")
    r = subprocess.run([sys.executable, "-c", code], capture_output=True)
    p = r.stdout.decode("utf-8").strip()
    return p or None


def fmt_dur(t: float) -> str:
    m, s = divmod(round(t, 1), 60)                  # 먼저 반올림 (59.96초가 '60.0초'로 보이지 않게)
    return f"{int(m)}분 {s:04.1f}초" if m else f"{s:.1f}초"


def keep_pick(key: str, options: list, default):
    """고르기 칸의 값이 목록에 없으면 마지막으로 고른 값(없으면 default)으로.
    Streamlit은 고른 항목을 '보이는 글자'로 기억해서, 항목 글자(시간 등)가 바뀌면 옛 글자가 남아 첫 항목으로 돌아가 버린다.
    그때 마지막으로 고른 값({key}__last)을 지킨다."""
    if S.get(key) not in options:
        last = S.get(f"{key}__last")
        S[key] = last if last in options else default


# ── 한 번만 보여주는 알림 ─────────────────────────────────────
# 콜백에서 S.<자리>_msg = (종류, 글) 또는 flash(자리, 종류, 글)로 남기고, 화면에서 show_flash(자리)로 한 번 보여준다.
FLASH_KIND = {"ok": "success", "info": "info", "warn": "warning", "error": "error"}


def flash(slot: str, kind: str, msg: str):
    S[f"{slot}_msg"] = (kind, msg)


def show_flash(slot: str, where=None, default: str = "ok"):
    """남겨 둔 알림을 한 번 보여주고 지운다. 글만 남긴 예전 방식(str)은 default 종류로."""
    v = S.pop(f"{slot}_msg", None)
    if not v:
        return
    kind, msg = v if isinstance(v, tuple) else (default, v)
    getattr(where or st, FLASH_KIND.get(kind, "info"))(msg)


# ── 되돌리기 (한 줄로 쌓는다) ───────────────────────────────────
# 예전에는 기능마다 따로 보관해서(캡컷 가져오기·자막 시간 맞추기·말버릇 지우기) 순서를 바꿔 되돌리면 나중 작업이 조용히 사라졌다.
# 이제 큰 작업 전에 push_undo로 자막·릴스 설정 전체를 쌓고, 맨 위(가장 최근 작업)부터만 되돌린다.
UNDO_MAX = 10


def _undo_state(p) -> dict:
    return {"subtitles_edited": p.subtitles_edited, "subtitle_edits": p.subtitle_edits,
            "highlights": p.highlights, "custom_clip": p.custom_clip, "subtitle_style": p.subtitle_style}


def _fingerprint(p) -> str:
    return hashlib.md5(json.dumps(_undo_state(p), ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def push_undo(label: str, sel: str):
    """되돌릴 수 있는 작업을 하기 직전에 부른다."""
    p = project()
    stack = S.setdefault("undo_stack", [])
    stack.append({"label": label, "sel": sel, "project": p.dir.name, "after": None,
                  "state": json.loads(json.dumps(_undo_state(p), ensure_ascii=False))})
    del stack[:-UNDO_MAX]


def undo_done():
    """작업을 마친 뒤 부른다 — 그 뒤에 다른 것을 고쳤는지 알아볼 수 있게 지금 모습을 기억해 둔다."""
    stack = S.get("undo_stack") or []
    if stack:
        stack[-1]["after"] = _fingerprint(project())


def undo_top() -> dict | None:
    stack = S.get("undo_stack") or []
    p = project()
    return stack[-1] if stack and p and stack[-1]["project"] == p.dir.name else None


def undo_last():
    """가장 최근 작업 하나를 되돌린다 (버튼 콜백)."""
    u = undo_top()
    if not u:
        return
    S.undo_stack.pop()
    p, st_ = project(), u["state"]
    p.subtitles_edited, p.subtitle_edits = st_["subtitles_edited"], st_["subtitle_edits"]
    p.highlights[:] = st_["highlights"]
    p.custom_clip.clear()
    p.custom_clip.update(st_["custom_clip"])
    if "subtitle_style" in st_ and st_["subtitle_style"] != p.subtitle_style:   # 트랙 스타일에 반영·템플릿 넣기
        p.subtitle_style = st_["subtitle_style"]
        S.sty_restore = True
    _reset_clip_widgets(u["sel"], get_clip(u["sel"]))
    S.sub_ver = S.get("sub_ver", 0) + 1
    flash("undo", "ok", f"되돌렸습니다: {u['label']}")


def undo_button(where, key: str):
    """가장 최근 작업을 되돌리는 버튼 (있을 때만). 그 뒤에 다른 것을 고쳤으면 함께 되돌아간다고 알려 준다."""
    u = undo_top()
    if not u:
        return
    where.button(f"↩️ 되돌리기: {u['label']}", key=key, on_click=undo_last,
                 help="가장 최근에 한 큰 작업부터 차례로 되돌립니다 (최대 10번).")
    if u.get("after") and u["after"] != _fingerprint(project()):
        where.caption("⚠️ 이 작업 뒤에 고친 내용도 함께 되돌아갑니다.")


def short_time(t: float) -> str:
    return fmt_time(t)[:-2] if t >= 3600 else fmt_time(t)[3:-2]


def project() -> Project | None:
    return S.get("project")


def save():
    if project():
        project().save()


def active_subs() -> list[tuple]:
    """자막 편집이 반영된 (s, e, text) 목록 (원본 기준)."""
    return project().subtitles(S.get("subs", [])) if project() else []


def open_project(item: dict):
    """작업 목록에서 열기 (원본 경로는 이 PC 기준으로 다시 찾은 것)."""
    S.video_path, S.srt_path = str(item["found"]), ""
    load_project()


def workspace_missing_msg() -> str:
    app_ = paths.cloud_app()
    return (f"작업 저장 위치 `{paths.workspace()}`를 지금 열 수 없습니다. "
            + (f"**{app_[0]}** 프로그램이 꺼져 있거나 로그인이 풀린 것 같습니다. " if app_ else
               "클라우드 프로그램(구글 드라이브 등)이 꺼져 있거나, 드라이브가 연결되지 않은 것 같습니다. ")
            + "켜고 폴더가 보이면 다시 불러오세요. (그 전에 불러오면 예전 작업 대신 빈 작업이 만들어질 수 있어 막아 두었습니다.)")


def load_project():
    """불러오기 버튼 콜백 (위젯이 그려지기 전에 실행되므로 입력칸 값을 바꿀 수 있다)."""
    vp = Path(S.video_path.strip().strip('"'))
    if not vp.is_file():
        S.load_msg = ("error", "영상 파일을 찾을 수 없습니다.")
        return
    if not paths.workspace_ready():                     # 클라우드 작업 폴더가 꺼져 있음 → 예전 작업을 못 읽고 빈 작업이 생긴다
        S.load_msg = ("error", workspace_missing_msg())
        return
    try:
        with st.spinner("영상 정보와 음량 곡선을 계산하는 중… (처음 한 번만)"):
            pj = Project.for_video(vp)
            info = ffmpeg_utils.media_info(vp)
            pj.duration = info["duration"]
            curve = waveform.load_or_compute(vp, pj.cache_dir)
        srt_in = S.srt_path.strip().strip('"')
        if srt_in:
            sp = Path(srt_in)
            if pj.subtitles_srt and not same_file(sp, pj.subtitles_srt):   # 다른 SRT → 이전 자막 편집은 버림
                pj.subtitle_edits, pj.subtitles_edited = {}, None
            pj.subtitles_srt = str(sp)
        elif pj.subtitles_srt and Path(pj.subtitles_srt).is_file():   # 이전에 쓰던 자막 이어받기
            S.srt_path = pj.subtitles_srt
        fix_font_path(pj)
        subs = load_srt_safe(pj)
    except (FFmpegError, SubtitleError, OSError) as e:
        S.load_msg = ("error", str(e))
        return
    for k in ("hl_error", "selected_hl", "preview", "last_export", "sty_loaded"):
        S.pop(k, None)
    other = pj.other_editor()                           # 저장하기 전에 확인 (저장하면 이 PC로 바뀜)
    try:
        pj.save()
    except OSError as e:                                 # 저장 위치가 그새 사라짐 (클라우드 꺼짐 등)
        S.load_msg = ("error", workspace_missing_msg() if not paths.workspace_ready()
                      else f"작업을 저장하지 못했습니다: {e}")
        return
    S.project, S.info, S.curve, S.subs = pj, info, curve, subs
    msg = f"불러옴: {vp.name} ({fmt_dur(info['duration'])}, 자막 {len(subs)}줄)"
    if pj.moved_from or pj.relocated:
        msg += f"\n\n다른 위치·다른 PC의 작업을 이어받았습니다. 파일 경로 {pj.relocated}개를 이 PC 위치로 고쳤습니다."
    if other:
        msg += (f"\n\n⚠️ 방금 전(15분 안)에 다른 컴퓨터({other})에서 이 작업을 저장했습니다. 두 컴퓨터에서 동시에 고치면 "
                "한쪽 내용이 사라질 수 있으니, 다른 컴퓨터의 프로그램을 끄고 클라우드 동기화가 끝난 뒤 작업하세요.")
    S.load_msg = ("ok", msg)


def load_srt_safe(pj: Project) -> list:
    """SRT가 있으면 읽고, 없으면 빈 목록 (편집해 둔 자막이 있으면 그걸로 작업 가능)."""
    if pj.subtitles_srt and Path(pj.subtitles_srt).is_file():
        return read_srt(Path(pj.subtitles_srt))
    return []


def fix_font_path(pj: Project):
    """다른 PC에서 폰트 파일 경로가 없으면, 이 PC에 설치된 같은 이름의 폰트 파일로 바꾼다.
    없으면 파일 지정을 지우고 이름으로 찾게 한다 (그 폰트가 없으면 기본 폰트로 그려짐)."""
    fix_style_font(pj.subtitle_style)


def fix_style_font(st_: dict):
    """스타일의 폰트 파일이 이 PC에 없으면 같은 이름의 설치된 폰트로 바꾼다 (fix_font_path 참고)."""
    ff = st_.get("font_file")
    if not ff or Path(ff).is_file():
        return
    with st.spinner("이 PC의 폰트 목록을 읽는 중… (처음 한 번만)"):
        fonts = list_fonts(paths.cache_root() / "fonts_cache.json", hangul_only=False)
    match = next((f for f in fonts if f["name"] == st_.get("font_name")), None)
    st_["font_file"] = match["file"] if match else None
    if not match:
        S.font_warning = f"이 PC에 '{st_.get('font_name')}' 폰트가 없어 기본 폰트로 표시됩니다. 같은 폰트를 설치하거나 다른 폰트를 고르세요."


def pick_folder() -> str | None:
    code = ("import tkinter as tk, tkinter.filedialog as fd, sys;"
            "r=tk.Tk(); r.withdraw(); r.attributes('-topmost', True);"
            "p=fd.askdirectory(); sys.stdout.buffer.write(p.encode('utf-8'))")
    r = subprocess.run([sys.executable, "-c", code], capture_output=True)
    return r.stdout.decode("utf-8").strip() or None


def set_export_dir(folder: str | None):
    """내보내기 폴더를 이 PC의 .env에 저장 (None이면 기본 = 작업 폴더의 exports/)."""
    if folder:
        try:
            sync.check_writable(Path(folder))
        except OSError as e:
            S.export_dir_msg = str(e)
            return
    paths.save_env(paths.EXPORT_KEY, str(Path(folder)) if folder else None)


def pick_export_dir():
    p = pick_folder()
    if p:
        set_export_dir(p)


def relink_one(old: str, label: str):
    kind = "srt" if label == "자막 SRT" else "font" if label == "자막 폰트" else "media"
    p = pick_file(kind)
    if p:
        project().replace_path(old, str(Path(p)))
        after_relink()


def relink_folder():
    p = pick_folder()
    if p:
        n = project().find_in_folder(Path(p))
        S.relink_msg = f"{n}개 파일을 찾아 연결했습니다." if n else "그 폴더에서 같은 이름의 파일을 찾지 못했습니다."
        after_relink()


def after_relink():
    pj = project()
    pj.save()
    S.subs = load_srt_safe(pj)
    if pj.subtitles_srt and Path(pj.subtitles_srt).is_file():
        S.srt_path = pj.subtitles_srt
    S.pop("preview", None)


def missing_files_panel():
    """찾을 수 없는 파일(다른 PC·폴더 이동) 안내와 다시 연결."""
    if S.get("font_warning"):
        st.warning(S.pop("font_warning"))
    missing = project().missing_files()
    if not missing:
        show_flash("relink")
        return
    with st.container(border=True):
        st.warning(f"찾을 수 없는 파일이 {len(missing)}개 있습니다. 다른 컴퓨터나 폴더로 옮겼다면 새 위치를 알려 주세요. "
                   "그 전까지 해당 파일을 쓰는 릴스는 내보낼 수 없습니다.")
        show_flash("relink", default="info")
        st.button("📁 폴더를 골라 한 번에 찾기 (하위 폴더 포함, 같은 파일 이름)", on_click=relink_folder)
        for i, (label, path) in enumerate(missing):
            c1, c2 = st.columns([5, 1], vertical_alignment="center")
            c1.write(f"**{label}** — `{path}`")
            c2.button("새 위치 지정…", key=f"relink_{i}", on_click=relink_one, args=(path, label), width="stretch")


def show_ffmpeg_error(e: Exception):
    st.error("ffmpeg 오류")
    st.code(str(e), language=None)


# ── 시작 점검 ─────────────────────────────────────────────────────

try:
    ffmpeg_utils.ffmpeg_exe()
    ffmpeg_utils.ffprobe_exe()
except FFmpegError as e:
    st.error(str(e))
    st.stop()


# ── ③ 제작 기록 · 정리 (영상을 불러오지 않아도 볼 수 있음) ─────────────

OPT_DEFAULTS = {"opt_aspect": "9:16", "opt_fill": "crop", "opt_fps": "30", "opt_burn": True, "opt_hdr": "mobius"}
CLIP_WIDGET_PREFIXES = ("s_", "e_", "end_", "th_", "speed_", "sub_editor_", "sty_sample_", "capcut_name_", "ly_", "spk_")
SPEEDS = [0.5, 0.75, 1.0, 1.1, 1.2, 1.25, 1.3, 1.4, 1.5, 1.75, 2.0]


def sync_clip_widgets(sel: str, clip: dict):
    """릴스 설정(clip)을 코드에서 바꾼 뒤, 화면 입력칸을 그 값에 맞춘다.
    입력칸 키를 지우기만 하면 브라우저가 기억하던 옛 값을 다시 보내 새 설정을 덮어쓴다 (빨리감기 엔딩이 꺼진 채 저장되던 오류).
    그래서 값이 저장되는 입력칸(구간·배속·엔딩)은 값을 직접 넣고, 나머지(버전 번호가 붙는 칸)는 지워서 새로 그린다."""
    for k in [k for k in S if isinstance(k, str) and k.startswith(CLIP_WIDGET_PREFIXES)]:
        del S[k]
    if not clip:
        return
    S[f"s_{sel}"], S[f"e_{sel}"] = float(clip.get("start", 0.0)), float(clip.get("end", 0.0))
    sp = float(clip.get("speed", 1.0))
    S[f"speed_{id(clip)}"] = sp if sp in SPEEDS else 1.0
    end = Ending.from_dict(clip.get("ending"))
    S.update({f"end_{sel}_on": end.enabled, f"end_{sel}_mode": end.mode, f"end_{sel}_pic": end.picture,
              f"end_{sel}_len": float(end.length), f"end_{sel}_bg": int(round(end.bg_volume * 100)),
              f"end_{sel}_ffsp": float(min(16.0, max(2.0, end.ff_speed)))})
    if end.picture == "fast":
        S[f"end_{sel}_ffin"] = float(end.src_in)
    S[f"spk_on_{sel}"] = clipstate.speakers_on(clip)
    S.tempo_ver = S.get("tempo_ver", 0) + 1
    S.pop("preview", None)


def _project_json(d: Path) -> dict:
    try:
        return json.loads((d / "project.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _current_clip(data: dict, clip_id: str) -> dict | None:
    if clip_id == history.CUSTOM:
        return data.get("custom_clip") or None
    return next((h for h in data.get("highlights", []) if h.get("id") == clip_id), None)


def open_from_history(project_dir: str, entry: dict, restore: bool):
    """기록의 릴스를 ② 편집 화면에서 연다. restore=True면 기록 당시 설정(릴스 설정·자막 스타일·영상 옵션)으로 되돌린다.
    버튼 콜백 (위젯이 그려지기 전이라 입력칸·선택 값을 바꿀 수 있다)."""
    d = Path(project_dir)
    if not (project() and project().dir.resolve() == d.resolve()):
        src = _project_json(d).get("source_video", "")
        typed = Path(S.get("video_path", "").strip().strip('"'))   # 왼쪽에서 골라 둔 영상 (불러오기 전이어도)
        # 다른 PC면 클라우드 폴더 기준, 골라 둔 영상의 폴더, 다른 작업의 원본 폴더에서 같은 이름·크기로 다시 찾는다
        item = next((x for x in list_projects([typed.parent] if typed.is_file() else [])
                     if x["name"] == d.name), None)
        found = item and item["found"]
        if not found:                                   # 골라 둔 경로를 옛 PC 경로로 덮어쓰지 않는다
            S.hist_msg = ("error", f"이 PC에서 원본 영상 '{Path(src).name}'을 찾지 못했습니다 (저장된 위치: {src}).\n\n"
                                   "왼쪽 **원본 영상 찾아보기**로 같은 영상을 고르고 **불러오기**를 누른 뒤 다시 누르세요.")
            return
        S.video_path, S.srt_path = str(found), ""
        load_project()
        if not (project() and project().dir.resolve() == d.resolve()):
            S.hist_msg = ("error", f"원본 영상을 열 수 없습니다: {found}\n\n같은 이름의 다른 영상(크기가 다름)일 수 있습니다. "
                                   "왼쪽에서 원래 영상을 직접 불러온 뒤 다시 누르세요.")
            return
    p, cid = project(), entry["clip_id"]
    if restore:
        snap = json.loads(json.dumps(entry["clip"]))
        if cid == history.CUSTOM:
            p.custom_clip = snap
        else:
            snap["id"] = cid
            idx = next((i for i, h in enumerate(p.highlights) if h.get("id") == cid), None)
            if idx is None:
                p.highlights.append(snap)
            else:
                p.highlights[idx] = snap
        if entry.get("style"):
            p.subtitle_style = json.loads(json.dumps(entry["style"]))
            for k in [k for k in S if isinstance(k, str) and k.startswith("sty_")]:
                del S[k]                                 # 스타일 화면이 저장된 값(되살린 스타일)으로 다시 채운다
        for k, v in (entry.get("options") or {}).items():
            if k in OPT_DEFAULTS:
                S[k] = v
        if isinstance((entry.get("options") or {}).get("frame"), dict):
            p.frame = dict(entry["options"]["frame"])
        if isinstance((entry.get("options") or {}).get("grade"), dict):
            p.grade = dict(entry["options"]["grade"])
        p.save()
    elif _current_clip({"highlights": p.highlights, "custom_clip": p.custom_clip}, cid) is None:
        S.hist_msg = ("error", "이 릴스는 지금 프로젝트에 없습니다 (추천을 다시 받아 바뀌었을 수 있음). "
                               "'기록 당시 설정으로 열기'를 누르세요.")
        return
    # 그 영상을 만든 구간으로 연다 (내보낼 때 시작·끝을 조정하고 후보에 저장하지 않았을 수 있음).
    # 예전 파일에서 찾은 기록은 파일 이름의 초 단위 숫자라 1초 이내 차이는 저장된 값을 쓴다.
    c = _current_clip({"highlights": p.highlights, "custom_clip": p.custom_clip}, cid) or {}
    sync_clip_widgets(cid, c)                            # 예전 입력칸 값이 남아 되살린 설정을 덮지 않게
    s0, e0 = entry["seg"]
    tol = 1.0 if entry.get("auto") else 0.001
    if e0 > s0 and (abs(c.get("start", -1) - s0) >= tol or abs(c.get("end", -1) - e0) >= tol):
        S[f"s_{cid}"], S[f"e_{cid}"] = float(s0), float(e0)
    S.pop("preview", None)
    S.selected_hl = cid
    S.page = P_EDIT


def delete_record(project_dir: str, entry_id: str):
    history.remove(Path(project_dir), entry_id)
    S.hist_msg = ("ok", "기록을 지웠습니다 (영상 파일은 그대로 있습니다).")


def clip_summary(clip: dict) -> str:
    return " · ".join(clipstate.summary(clip))


def history_list():
    if not S.get("hist_backfilled"):                    # 기록 기능 이전에 내보낸 영상도 목록에 넣는다 (한 번만)
        ws = paths.workspace()
        for d in [x for x in ws.iterdir() if (x / "project.json").is_file()] if ws.is_dir() else []:
            history.backfill(d)
        S.hist_backfilled = True
    show_flash("hist")
    entries = history.all_entries()
    if not entries:
        st.info("아직 내보낸 릴스가 없습니다. ② 편집·내보내기에서 mp4를 내보내거나 캡컷 프로젝트를 만들면 여기에 남습니다.")
        return
    datas = {d: _project_json(d) for d in {d for d, _ in entries}}
    names = sorted({Path(datas[d].get("source_video", d.name)).name for d in datas})
    f1, f2 = st.columns([1, 2])
    pick = f1.selectbox("원본 영상", ["전체"] + names)
    q = f2.text_input("제목 검색", placeholder="예: 운동장")
    shown = [(d, e) for d, e in entries
             if (pick == "전체" or Path(datas[d].get("source_video", d.name)).name == pick)
             and q.strip().lower() in e.get("title", "").lower()]
    st.caption(f"{len(shown)}개 · 최신순. **편집 열기** = 지금 저장된 설정으로, **기록 당시 설정으로 열기** = 이 영상을 만들 때 설정으로 되돌려서 엽니다.")
    for d, e in shown[:50]:
        mp4 = history.find_file(e.get("mp4"), d)          # 하위 폴더로 옮겼어도 찾는다
        thumb = history.find_file(e.get("thumbnail"), d)
        cur = _current_clip(datas[d], e.get("clip_id", ""))
        with st.container(border=True):
            c0, c1, c2 = st.columns([1, 5, 3], vertical_alignment="center")
            if thumb and thumb.exists():
                c0.image(str(thumb), width=70)
            else:
                c0.markdown("### " + ("🎬" if e["kind"] == "mp4" else "✂️"))
            when = time.strftime("%Y-%m-%d %H:%M", time.localtime(e.get("created", 0)))
            kind = "mp4" if e["kind"] == "mp4" else f"캡컷 초안 '{e.get('draft')}'"
            c1.markdown(f"**{e['title']}**  \n{when} · {kind}"
                        + (f" · {e['duration']:.1f}초" if e.get("duration") else "")
                        + f" · 원본 `{Path(datas[d].get('source_video', '?')).name}`"
                        + (f" {short_time(e['seg'][0])}~{short_time(e['seg'][1])}" if e["seg"][1] > e["seg"][0] else ""))
            notes = [x for x in [clip_summary(e.get("clip") or {})] if x]
            if e.get("auto"):
                notes.append("기록 기능 이전에 만든 파일 (설정은 그 뒤 저장된 값)")
            if cur is not None and e.get("clip") and cur != e["clip"]:
                notes.append("⚠️ 만든 뒤 설정이 바뀜")
            if e["kind"] == "mp4" and not (mp4 and mp4.exists()):
                notes.append("❌ 영상 파일 없음")
            if notes:
                c1.caption(" · ".join(notes))
            can_open = bool(e.get("clip_id")) and bool(e.get("clip"))
            b1, b2 = c2.columns(2)
            b1.button("편집 열기", key=f"h_open_{e['id']}", width="stretch", disabled=not can_open or cur is None,
                      on_click=open_from_history, args=(str(d), e, False))
            b2.button("기록 당시 설정으로 열기", key=f"h_restore_{e['id']}", width="stretch", disabled=not can_open,
                      on_click=open_from_history, args=(str(d), e, True),
                      help="끼워넣기·덮기·배속·엔딩·썸네일·자막 스타일·영상 옵션을 이 영상을 만들 때로 되돌립니다. "
                           "컷과 자막 문구는 프로젝트 공통이라 지금 값을 씁니다.")
            b3, b4, b5 = c2.columns(3)
            if mp4 and mp4.exists():
                if b3.button("▶ 재생", key=f"h_play_{e['id']}", width="stretch"):
                    S.hist_play = None if S.get("hist_play") == e["id"] else e["id"]
                if b4.button("폴더", key=f"h_dir_{e['id']}", width="stretch"):
                    os.startfile(mp4.parent)
            b5.button("기록 삭제", key=f"h_del_{e['id']}", width="stretch", on_click=delete_record, args=(str(d), e["id"]))
            if S.get("hist_play") == e["id"] and mp4 and mp4.exists():
                st.video(str(mp4), width=320)
    if len(shown) > 50:
        st.caption(f"최근 50개만 보여줍니다 (전체 {len(shown)}개). 검색으로 좁혀 보세요.")


def cache_panel():
    st.caption("다시 만들 수 있는 파일만 지웁니다. **내보낸 영상·SRT·썸네일, 작업 기록(project.json), 제작 기록, "
               "엔딩에 쓰는 녹음은 지우지 않습니다.**")
    with st.spinner("용량 계산 중…"):
        u = cache.usage()
    total = 0
    for k in cache.KINDS:
        n, size = u[k.key]
        total += size
        st.checkbox(f"{k.label} — {n}개, {cache.human(size)}", value=k.default and n > 0, key=f"cache_{k.key}",
                    help=k.help, disabled=n == 0)
    n, size = u["exports"]
    st.caption(f"참고: 내보낸 결과물(exports) {n}개, {cache.human(size)} — 여기서는 지우지 않습니다. "
               "필요 없는 영상은 '③ 제작 기록'의 폴더 버튼으로 열어 직접 지우세요.")
    picked = [k.key for k in cache.KINDS if S.get(f"cache_{k.key}") and u[k.key][0]]
    size = sum(u[k][1] for k in picked)
    if st.button(f"선택한 캐시 지우기 ({cache.human(size)})", type="primary", disabled=not picked):
        cnt, freed = cache.clear(picked)
        S.pop("preview", None)
        S.cache_msg = f"{cnt}개, {cache.human(freed)}를 지웠습니다."
        st.rerun()
    show_flash("cache")


def _set_workspace(ws):
    paths.save_env(paths.WORKSPACE_KEY, str(ws) if ws else None)
    for k in ("project", "info", "curve", "subs", "selected_hl", "preview", "sty_loaded", "hist_backfilled"):
        S.pop(k, None)                                  # 새 위치의 작업을 다시 불러오게


def cloud_panel():
    """작업물을 클라우드 동기화 폴더로 옮기기 / 다른 PC에서 같은 폴더 연결하기."""
    cur = paths.workspace()
    st.markdown(f"**지금 작업 저장 위치**: `{cur}`" + (" (☁️ 클라우드)" if paths.is_custom_workspace() else " (이 PC의 프로그램 폴더)"))
    st.caption("원드라이브·구글 드라이브·드롭박스처럼 **PC에 동기화 폴더가 생기는 클라우드**를 씁니다. 작업물(후보·자막 편집·제작 기록·"
               "내보낸 영상·녹음)을 그 폴더에 두면 다른 PC에서 같은 폴더를 연결해 이어서 작업할 수 있습니다. "
               "미리보기 같은 캐시는 PC마다 따로 만들어 클라우드 용량을 쓰지 않습니다.")
    found = sync.detect_cloud_folders()
    opts = [str(p) for _, p in found]
    labels = {str(p): f"{n} — {p}" for n, p in found}
    if opts:
        S.setdefault("cloud_folder", opts[0])
        bcols = st.columns(len(found) + 1)
        for i, (n, fp) in enumerate(found):
            bcols[i].button(f"{n}", key=f"cloud_pick_{i}", width="stretch", help=str(fp),
                            type="primary" if S.get("cloud_folder") == str(fp) else "secondary",
                            on_click=lambda v=str(fp): S.update(cloud_folder=v))
    c1, c2 = st.columns([3, 1], vertical_alignment="bottom")
    c2.button("다른 폴더 선택…", width="stretch", on_click=lambda: S.update(cloud_folder=pick_folder() or S.get("cloud_folder", "")))
    folder = c1.text_input("클라우드 폴더", key="cloud_folder", placeholder="예: C:\\Users\\나\\OneDrive",
                           help="찾은 클라우드: " + (", ".join(labels.values()) if labels else "없음 — 직접 고르세요"))
    if not folder.strip():
        st.info("이 PC에서 클라우드 동기화 폴더를 찾지 못했습니다. 원드라이브(윈도우에 기본 포함)나 구글 드라이브 데스크톱을 설치·로그인한 뒤 "
                "그 폴더를 고르세요.")
        return
    dst = sync.sync_workspace(Path(folder.strip().strip('"')))
    st.markdown(f"클라우드 작업 위치: `{dst}`")
    there = [d.name for d in dst.iterdir() if (d / "project.json").is_file()] if dst.is_dir() else []

    t1, t2 = st.tabs(["⬆️ 이 PC의 작업을 클라우드로 옮기기", "🔗 이미 클라우드에 있는 작업 연결 (다른 PC)"])
    with t1:
        if dst.resolve() == cur.resolve():
            st.success("이미 이 클라우드 위치를 쓰고 있습니다.")
        else:
            media_mode = st.radio(
                "함께 옮길 자료", ["no_video", "all", "none"], key="cloud_media", horizontal=True,
                format_func={"no_video": "원본 영상만 빼고 자막·끼워넣기·폰트 등 (권장)", "all": "원본 영상까지 모두",
                             "none": "작업물만"}.get,
                help=f"자료는 '{dst.parent / sync.MEDIA_DIR}' 아래에 프로젝트별로 복사합니다. 원본 영상은 용량이 커서(작업마다 수 GB) "
                     "빼는 것을 권장합니다 — 다른 PC에서는 같은 원본 영상을 '원본 영상 찾아보기'로 고르면 이어집니다.")
            with_media, include_source = media_mode != "none", media_mode == "all"
            all_names = [d.name for d in sorted(cur.iterdir()) if (d / "project.json").is_file()] if cur.is_dir() else []
            names = st.multiselect("옮길 작업", all_names, default=all_names, key="cloud_names",
                                   help="원본 영상은 용량이 커서, 지금 작업 중인 것만 골라 옮기는 것도 좋습니다. "
                                        "고르지 않은 작업은 이 PC의 원래 위치에 남습니다(위치를 바꾸면 목록에서 안 보임).")
            pl = sync.plan(cur, dst, with_media, names, include_source)
            rows = [{"작업": r["name"], "상태": "복사" if r["status"] == "copy" else "이미 클라우드에 있음(건너뜀)",
                     "작업물": cache.human(r["work"]), "자료": cache.human(r["media"]) if with_media else "-"}
                    for r in pl["projects"]]
            if rows:
                st.dataframe(rows, hide_index=True, width="stretch")
            total = pl["work_bytes"] + pl["media_bytes"]
            free = sync.free_space(dst)
            st.caption(f"복사할 양: **{cache.human(total)}** · 클라우드 폴더 드라이브 남은 공간: {cache.human(free)}. "
                       f"원래 작업 폴더(`{cur}`)는 지우지 않고 그대로 둡니다. "
                       "클라우드 요금제 용량도 확인하세요(원드라이브 무료 5GB, Microsoft 365 1TB).")
            short = total > free - 1024 ** 3
            if short:
                st.error("이 드라이브에 공간이 부족합니다. 옮길 작업을 줄이거나 '원본 영상도 함께 복사'를 끄세요 "
                         "(원본은 외장 드라이브 등으로 따로 옮겨도 파일 이름·크기가 같으면 자동으로 찾습니다).")
            if st.button(f"클라우드로 복사하고 이 위치로 바꾸기 ({cache.human(total)})", type="primary",
                         disabled=short or not names):
                bar = st.progress(0.0, "복사 중…")
                try:
                    rep = sync.copy_workspace(cur, dst, with_media, names=names, include_source=include_source,
                                              progress=lambda d_, t_, n_: bar.progress(min(1.0, d_ / t_), f"복사 중… {n_}"))
                except OSError as e:
                    bar.empty()
                    st.error(f"복사하지 못했습니다: {e}\n\n작업 저장 위치는 바뀌지 않았습니다.")
                    return
                bar.empty()
                old_cache = paths.cache_root()
                _set_workspace(dst)
                for name in rep["copied"]:                  # 음량 분석은 이 PC 새 캐시 위치로 (다시 계산하지 않게)
                    f = old_cache / name / "loudness.npy"
                    if f.exists() and not (paths.cache_root() / name / "loudness.npy").exists():
                        (paths.cache_root() / name).mkdir(parents=True, exist_ok=True)
                        shutil.copy2(f, paths.cache_root() / name / "loudness.npy")
                S.cloud_msg = (f"복사 완료: 작업 {len(rep['copied'])}개" + (f", 자료 {rep['media']}개" if with_media else "")
                               + (f" (이미 있던 {len(rep['skipped'])}개는 건너뜀)" if rep["skipped"] else "")
                               + ". 이제부터 작업은 클라우드에 저장됩니다. 클라우드 앱에서 업로드가 끝날 때까지 기다린 뒤 다른 PC에서 여세요.")
                st.rerun()
    with t2:
        if there:
            st.write(f"클라우드에 있는 작업 {len(there)}개: " + ", ".join(there[:10]) + (" …" if len(there) > 10 else ""))
        else:
            st.caption("아직 이 클라우드 위치에 작업이 없습니다. 다른 PC에서 먼저 '클라우드로 옮기기'를 하고, 동기화가 끝난 뒤 여기서 연결하세요.")
        st.button("이 클라우드 위치 연결", type="primary", disabled=dst.resolve() == cur.resolve(),
                  on_click=lambda: (_set_workspace(dst), S.update(cloud_msg="연결했습니다. 왼쪽 '📂 작업 목록에서 열기'에서 작업을 고르세요.")))
    show_flash("cloud")
    if paths.is_custom_workspace():
        with st.expander("이 PC의 원래 위치로 되돌리기"):
            st.caption(f"`{paths.default_workspace()}` 를 다시 씁니다. 클라우드의 작업은 지워지지 않습니다.")
            st.button("원래 위치로 되돌리기", on_click=lambda: _set_workspace(None))
    with st.expander("주의할 점"):
        st.markdown("- **한 번에 한 PC에서만** 작업하세요. 다른 PC로 옮길 때는 프로그램을 끄고, 클라우드 앱에서 동기화가 끝난 것(✓)을 확인하세요. "
                    "다른 PC에서 15분 안에 저장한 작업을 열면 경고가 뜹니다.\n"
                    "- 원드라이브의 '필요할 때 다운로드'로 원본 영상이 온라인 전용이면 처음 열 때 내려받느라 느릴 수 있습니다. "
                    "자주 쓰는 원본 폴더는 오른쪽 클릭 → **'항상 이 디바이스에 유지'**를 권장합니다.\n"
                    "- 원본을 복사하지 않았다면 다른 PC에서도 같은 원본 영상을 클라우드 폴더 안에 두세요. 파일 이름·크기가 같으면 자동으로 찾습니다.\n"
                    "- 자막 폰트는 클라우드로 옮겨지지 않습니다. 다른 PC에도 같은 폰트를 설치하세요.")


def learned() -> dict:
    """내 편집 학습 결과 (core.learn). 제작 기록이 새로 생겼으면 다시 배운다 (몇 초)."""
    try:
        return learn.refresh()
    except Exception:                                   # 학습이 실패해도 편집은 그대로
        return {}


def learn_panel():
    """처음 자동으로 만든 것과 최종으로 내보낸 것을 비교해 배운 것 — 다음부터 처음부터 그렇게 만든다."""
    st.caption("지금까지 내보낸 릴스(제작 기록)와 원래 자막(SRT)을 비교해, 매번 손으로 고친 것을 배웁니다. "
               "새로 받는 후보에는 배운 배속·템포가 처음부터 들어가고, AI 추천에는 실제로 만든 릴스를 참고 자료로 보냅니다. "
               "자막은 ⚡ 템포 칸의 '🧠 배운 대로 자막 다듬기'로 한 번에 고칩니다. 새로 내보낼 때마다 저절로 다시 배웁니다.")
    if not paths.workspace_ready():
        st.warning("작업 저장 위치를 열 수 없어 배울 수 없습니다.")
        return
    if st.button("🔄 지금 다시 배우기"):
        with st.spinner("제작 기록과 자막을 비교하는 중…"):
            try:
                learn.save(learn.learn())
            except OSError as e:
                st.error(f"배운 내용을 저장하지 못했습니다: {e}")
    prof = learned()
    if not prof or not prof.get("exports"):
        st.info("아직 배울 기록이 없습니다. 릴스를 몇 편 내보내면 배웁니다.")
        return
    for line in learn.summary(prof):
        st.markdown("- " + line)
    with st.expander("AI 추천에 함께 보내는 참고 자료"):
        st.code(learn.guide_text(prof) or "(없음)", language=None, wrap_lines=True)
    st.caption(f"배운 내용: `{learn.profile_path()}` (git에 올리지 않음, 클라우드 작업 폴더면 다른 PC와 공유)")


def page_history():
    st.header("③ 제작 기록 · 정리")
    t1, t4, t2, t3 = st.tabs(["🎬 제작 기록", "🧠 내 편집 학습", "🧹 캐시 정리", "☁️ 클라우드 연동"])
    with t1:
        history_list()
    with t4:
        learn_panel()
    with t2:
        cache_panel()
    with t3:
        cloud_panel()


# ── 사이드바: 파일 선택 ───────────────────────────────────────────

with st.sidebar:
    st.title("✂️ ReelCutter")
    for key, kind, label in [("video_path", "video", "원본 영상"), ("srt_path", "srt", "자막 SRT (선택)")]:
        S.setdefault(key, "")
        if st.button(f"{label} 찾아보기…", key=f"pick_{key}", width="stretch"):
            p = pick_file(kind)
            if p:
                S[key] = str(Path(p))
        st.text_input(label + " 경로", key=key)

    if not paths.workspace_ready():
        st.error(workspace_missing_msg())
        app_ = paths.cloud_app()
        c1 = c2 = st                                   # 사이드바가 좁아 위아래로
        if app_ and c1.button(f"☁️ {app_[0]} 켜기", width="stretch",
                              help="켠 뒤 드라이브가 보일 때까지 10~30초쯤 걸립니다. 그다음 '다시 확인'을 누르세요."):
            try:
                subprocess.Popen([str(app_[1])], shell=str(app_[1]).lower().endswith(".bat"),
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                S.load_msg = ("ok", f"{app_[0]}를 켰습니다. 드라이브가 보이면 '다시 확인'을 누르세요.")
            except OSError as e:
                S.load_msg = ("error", f"{app_[0]}를 켜지 못했습니다: {e}. 시작 메뉴에서 직접 켜 주세요.")
        if c2.button("🔄 다시 확인", width="stretch"):
            S.pop("load_msg", None)
            st.rerun()
    st.button("불러오기", type="primary", width="stretch", on_click=load_project,
              disabled=not paths.workspace_ready())
    projects = list_projects()
    if projects:
        with st.expander(f"📂 작업 목록에서 열기 ({len(projects)}개)", expanded=not project()):
            names = {x["name"]: x for x in projects}
            if S.get("proj_pick") is not None and S.proj_pick not in names:   # 보이는 글자('원본 없음')가 바뀌면 옛 글자가 남음
                S.proj_pick = next((n for n in names if S.proj_pick in (n, n + "  (원본 없음)")), list(names)[0])
            pick = st.selectbox("작업", list(names), key="proj_pick", label_visibility="collapsed",
                                format_func=lambda n: n + ("" if names[n]["found"] else "  (원본 없음)"))
            st.button("이 작업 열기", width="stretch", on_click=open_project, args=(names[pick],),
                      disabled=not names[pick]["found"])
            if not names[pick]["found"]:
                st.caption(f"이 PC에서 원본 영상 '{Path(names[pick]['source']).name}'을 찾지 못했습니다. 위의 "
                           "**원본 영상 찾아보기**로 같은 영상을 고르고 **불러오기**를 누르면 이 작업이 이어집니다.")
    st.caption(("☁️ 작업 저장: " if paths.is_custom_workspace() else "작업 저장: ") + f"`{paths.workspace()}`")
    if S.get("load_msg"):
        kind, msg = S.load_msg
        (st.success if kind == "ok" else st.error)(msg)

    if project():
        st.caption(f"작업 폴더: `{project().dir}`")
        if st.button("작업 폴더 열기", width="stretch"):
            os.startfile(project().dir)

    st.divider()
    if S.get("page") not in PAGES:                      # 예전 단계 이름이 남아 있으면 첫 단계로
        S.page = PAGES[0]
    st.radio("단계", PAGES, key="page")

if S.page == P_HIST:
    page_history()
    st.stop()

if not project():
    st.info("왼쪽에서 원본 영상(과 브루 SRT)을 고르고 **불러오기**를 누르세요.")
    st.stop()

pj: Project = project()
curve = S.curve
duration = pj.duration
missing_files_panel()


# ── 템포(마 제거): 릴스마다 ─────────────────────────────────────────

TEMPO_ORDER = ["natural", "fast", "faster", "custom"]
TEMPO_LABELS = {**{k: v["label"] for k, v in tempo.PRESETS.items()}, "custom": "직접 조절", "learned": "🧠 내 스타일"}


def learned_tempo():
    """배운 템포 (내보낸 릴스들에서). 없으면 None."""
    d = learn.tempo_dict(learn.load())
    return tempo.Tempo.from_dict(d) if d else None


def get_clip(sel: str) -> dict:
    return next((h for h in pj.highlights if h.get("id") == sel), pj.custom_clip)


def clip_cut_mode(clip: dict) -> CutMode:
    """이 릴스를 무엇으로 자르는지 (캡컷 조각 / 템포 / 예전 전체 컷) — 판단은 core.clipstate 한곳에서."""
    return clipstate.cut_mode(clip, bool(project().cuts))


def clip_tempo(clip: dict):
    """이 릴스의 템포 설정. None = 예전 방식(① 무음 컷 단계에서 정한 전체 컷 pj.cuts를 그대로 씀).
    캡컷 조각을 쓰는 동안에도 '템포 컷으로' 돌아갈 때 쓸 설정을 돌려준다."""
    if clip.get("tempo"):
        return tempo.Tempo.from_dict(clip["tempo"])
    if clipstate.cut_mode({**clip, "keeps": None}, bool(project().cuts)) is CutMode.LEGACY:
        return None
    return learned_tempo() or tempo.Tempo.from_preset(tempo.DEFAULT_PRESET)


def srt_subs() -> list[tuple]:
    """원래 자막(SRT, 고치기 전) — 자막에서 지운 말을 찾을 때 쓴다. 자막을 고친 적이 없으면 빈 목록."""
    if project() is None or project().subtitles_edited is None:
        return []
    return [(x.start, x.end, x.text) for x in S.get("subs", [])]


def clip_cuts(clip: dict, seg_s: float, seg_e: float):
    """(이 릴스에 적용할 컷 전체, 그중 자동으로 자른 마) — 모두 원본 기준.
    캡컷에서 가져온 릴스면 캡컷에서 남긴 조각(clip["keeps"]) 밖을 모두 자른다."""
    mode = clip_cut_mode(clip)
    if mode is CutMode.CAPCUT:
        auto = cuts_of_keeps(clip["keeps"], seg_s, seg_e)
    elif mode is CutMode.LEGACY:
        auto = [tuple(c) for c in pj.cuts]
    else:
        auto = tempo.reel_cuts(curve, active_subs(), seg_s, seg_e, clip_tempo(clip), orig_subs=srt_subs())
    return merge_cuts(list(auto) + [tuple(c) for c in pj.manual_cuts]), list(auto)


def _tempo_changed(sel: str, t):
    clipstate.use_tempo(get_clip(sel), t.to_dict())     # 템포를 다시 정하면 캡컷에서 가져온 컷 대신 템포로 자른다
    save()
    S.pop("preview", None)
    S.tempo_ver = S.get("tempo_ver", 0) + 1            # 슬라이더를 새 값으로 다시 그림


def _retime_subs(sel: str, seg_s: float, seg_e: float):
    """🎯 자막 시간을 말소리에 맞추기 (이 구간). 줄마다 고른 레이어(시작 시간으로 찾음)도 새 시간으로 옮긴다."""
    p = project()
    cur = sorted(active_subs(), key=lambda x: (x[0], x[1]))
    new, n = tempo.retime_subs(S.curve, srt_subs(), cur, seg_s, seg_e)
    if not n:
        S.retime_msg = ("info", "이미 말소리에 맞춰져 있습니다 (바꿀 줄 없음).")
        return
    push_undo("자막 시간을 말소리에 맞추기", sel)
    moved = {line_key(a[0]): line_key(round(b[0], 3)) for a, b in zip(cur, new) if line_key(a[0]) != line_key(b[0])}
    for c in p.highlights + [p.custom_clip]:
        for name in LINE_MAPS:
            if c.get(name):
                c[name] = {moved.get(k, k): v for k, v in c[name].items()}
    p.set_subtitles(new)
    _reset_after_subs()
    undo_done()
    S.retime_msg = ("ok", f"자막 {n}줄의 시간을 말소리에 맞췄습니다. 미리보기로 확인하세요.")


def _strip_fillers(sel: str, seg_s: float, seg_e: float):
    """🧹 말버릇 지우기: 구간 자막에서 늘인 말·뜻 없는 소리를 뺀다 (템포가 그 소리도 자름)."""
    p = project()
    cur = active_subs()
    new, n = tempo.strip_fillers(cur, seg_s, seg_e)
    if not n:
        S.retime_msg = ("info", "이 구간 자막에 지울 말버릇이 없습니다 (이미 지웠거나 자막에 '..' 표시가 없음).")
        return
    push_undo("말버릇 지우기", sel)
    p.set_subtitles(new)
    _carry_line_maps(cur, active_subs())
    _reset_after_subs()
    S.sub_ver = S.get("sub_ver", 0) + 1
    undo_done()
    clip = get_clip(sel)
    mode, t = clip_cut_mode(clip), clip_tempo(clip)
    note = "" if (mode is CutMode.TEMPO and t.cut_removed) else \
        " (템포 컷을 쓸 때 잘립니다 — 지금은 " + ("'자막에서 지운 말은 소리도 자르기'가 꺼져 있음" if mode is CutMode.TEMPO
                                             else clipstate.cut_label(clip) + "을 쓰는 중") + ")"
    S.retime_msg = ("ok", f"말버릇 {n}개를 자막에서 뺐습니다. 그 말소리도 템포에서 잘립니다{note}.")


def _learned_clean(sel: str, seg_s: float, seg_e: float):
    """🧠 배운 대로 자막 다듬기: 따옴표 빼기·자주 지운 말버릇·반복해서 고친 낱말 (core.learn)."""
    cur = active_subs()
    new, changes = learn.clean_subs(cur, learned(), seg_s, seg_e)
    if not changes:
        S.retime_msg = ("info", "이 구간 자막에 배운 대로 고칠 곳이 없습니다.")
        return
    push_undo("배운 대로 자막 다듬기", sel)
    project().set_subtitles(new)
    _carry_line_maps(cur, active_subs())
    _reset_after_subs()
    S.sub_ver = S.get("sub_ver", 0) + 1
    undo_done()
    ex = " · ".join(f"「{a}」→「{b}」" for _, a, b in changes[:3])
    S.retime_msg = ("ok", f"자막 {len(changes)}줄을 배운 대로 다듬었습니다: {ex}" + (" …" if len(changes) > 3 else "")
                    + " (마음에 안 들면 ↩️ 되돌리기)")


def _reset_after_subs():
    save()
    for k in [k for k in S if isinstance(k, str) and k.startswith(("sub_editor_", "sty_sample_"))]:
        del S[k]
    S.pop("preview", None)


def _drop_keeps(sel: str):
    push_undo("템포 컷으로 바꾸기", sel)
    clipstate.use_tempo(get_clip(sel))
    undo_done()
    save()
    S.pop("preview", None)


def _tempo_preset(sel: str, key: str):
    name = S.get(key)
    if name == "learned" and learned_tempo():
        _tempo_changed(sel, learned_tempo())
    elif name and name not in ("custom", "learned"):
        _tempo_changed(sel, tempo.Tempo.from_preset(name))


def _tempo_custom(sel: str, keys: dict):
    vals = {f: S.get(k) for f, k in keys.items()}
    _tempo_changed(sel, tempo.Tempo(preset="custom", **vals))


def _cut_trace(fig, cuts, ymin, color, name):
    xs, ys = [], []
    for a, b in cuts:
        xs += [a, a, b, b, None]
        ys += [ymin, 0, 0, ymin, None]
    if xs:
        fig.add_trace(go.Scatter(x=xs, y=ys, fill="toself", mode="none", fillcolor=color, name=name, hoverinfo="skip"))


def tempo_panel(clip: dict, sel: str, seg_s: float, seg_e: float):
    """⚡ 템포: 자막을 다 고친 뒤 마지막에 마(말 없는 틈)를 얼마나 자를지 정한다. 이 릴스에만 적용."""
    st.subheader("⚡ 템포 — 마(말 없는 틈) 제거")
    st.caption("자막을 다 고친 뒤 마지막에 정하세요. 소리가 작은 부분에 더해 **자막과 자막 사이 빈 틈**을 자막 시간으로 "
               "잘라 촘촘하고 빠르게 만듭니다. 이 릴스에만 적용됩니다.")
    t = clip_tempo(clip)
    ver = S.get("tempo_ver", 0)
    if clip_cut_mode(clip) is CutMode.CAPCUT:
        k1, k2 = st.columns([4, 1], vertical_alignment="center")
        k1.info(f"✂️ **{clipstate.cut_label(clip)}**을 쓰고 있습니다 (그때 남긴 조각만 씀 — 타임라인에서 계속 다듬을 수 있음). 아래에서 세기를 고르거나 "
                "오른쪽 버튼을 누르면 이 프로그램의 템포 컷으로 돌아갑니다.")
        k2.button("템포 컷으로", key=f"drop_keeps_{sel}", on_click=_drop_keeps, args=(sel,), width="stretch")
    r1, r2 = st.columns([3, 2], vertical_alignment="center")
    r1.button("🎯 자막 시간을 말소리에 맞추기", key=f"retime_{sel}", on_click=_retime_subs, args=(sel, seg_s, seg_e),
              help="이 구간 자막의 시작을 실제 말이 시작하는 곳으로, 한 줄을 나눈 곳은 말 사이 틈으로 옮깁니다. "
                   "자막에서 지운 앞말(예: '그래요')은 건너뜁니다. 자막 싱크가 안 맞을 때 누르세요.")
    undo_button(r2, f"undo_tempo_{sel}")
    f1, f2 = st.columns([3, 2], vertical_alignment="center")
    sp = (learned().get("subs") or {})
    if sp.get("strip_quotes") or sp.get("fillers") or sp.get("fixes"):
        f2.button("🧠 배운 대로 자막 다듬기", key=f"learned_clean_{sel}", on_click=_learned_clean,
                  args=(sel, seg_s, seg_e), width="stretch",
                  help="지금까지 자막을 고친 방식대로: "
                       + ", ".join(x for x in ["따옴표 빼기" if sp.get("strip_quotes") else "",
                                               ("말버릇 " + "·".join(sp.get("fillers") or [])) if sp.get("fillers") else "",
                                               f"자주 고친 낱말 {len(sp.get('fixes') or {})}개" if sp.get("fixes") else ""] if x))
    f1.button("🧹 말버릇 지우기 (이제.. · 그.. · 어 · 음)", key=f"filler_{sel}", on_click=_strip_fillers,
              args=(sel, seg_s, seg_e),
              help="이 구간 자막에서 길게 늘인 말('이제..', '그..' 처럼 자막에 ..이 붙은 말)과 '어', '음' 같은 소리를 뺍니다. "
                   "자막에서 빠진 말은 템포의 '자막에서 지운 말은 소리도 자르기'로 소리도 함께 잘립니다.")
    show_flash("retime")
    if t is None:
        st.info("이 릴스는 예전 방식(전체 영상에 같은 기준으로 자른 무음 컷)을 쓰고 있습니다. "
                "아래에서 세기를 고르면 이 릴스만의 템포로 바뀝니다.")
    pk = f"tempo_preset_{sel}_{ver}"
    order = (["learned"] if learned_tempo() else []) + TEMPO_ORDER
    st.segmented_control("세기", order, default=None if t is None or t.preset not in order else t.preset, key=pk,
                         format_func=TEMPO_LABELS.get, on_change=_tempo_preset, args=(sel, pk),
                         help="🧠 내 스타일 = 지금까지 내보낸 릴스에서 배운 템포 (③ 제작 기록 → 🧠 내 편집 학습)")
    cur = t or tempo.Tempo.from_preset("natural")
    with st.expander("직접 조절", expanded=t is not None and t.preset == "custom"):
        keys = {f: f"tempo_{f}_{sel}_{ver}" for f in ("threshold_db", "min_silence", "padding", "sub_gaps",
                                                      "gap_min", "gap_pad", "protect_subs", "cut_removed",
                                                      "protect_db")}
        cb = dict(on_change=_tempo_custom, args=(sel, keys))
        c1, c2 = st.columns(2)
        c1.markdown("**소리 크기 기준**")
        c1.slider("무음 기준 (평소 말소리 대비 dB)", -40.0, 15.0, float(cur.threshold_db), 1.0,
                  key=keys["threshold_db"], format="%+.0f dB", **cb,
                  help="그래프의 점선보다 작은 소리를 무음으로 봅니다. 음수 = 말소리보다 조용한 곳만 자름. "
                       "주변 잡음(에어컨·바람·음악)이 커서 잘 안 잘리면 올리세요 — 0 이상(양수)도 됩니다. "
                       "너무 올리면 작게 말한 부분까지 잘리니 미리보기로 확인하세요.")
        c1.slider("최소 무음 길이 (초)", 0.1, 2.0, float(cur.min_silence), 0.05, key=keys["min_silence"], **cb)
        c1.slider("무음 앞뒤 여유 (초)", 0.0, 0.3, float(cur.padding), 0.01, key=keys["padding"], **cb)
        c2.markdown("**자막 사이 빈 틈**")
        c2.toggle("자막에서 지운 말은 소리도 자르기", bool(cur.cut_removed), key=keys["cut_removed"], **cb,
                  help="자막을 고칠 때 지운 말(예: '그래요', '이제..', 반복한 말 — 줄 앞·가운데·뒤 모두)은 소리에서 그 말이 있던 곳을 "
                       "말 사이 틈으로 찾아 함께 자릅니다. 위치를 확실히 못 찾으면 자르지 않습니다.")
        c2.toggle("자막의 말소리는 자르지 않기", bool(cur.protect_subs), key=keys["protect_subs"], **cb,
                  help="자막 줄마다 그 줄의 목소리 크기를 기준으로 말소리를 찾아 남기고, 말 사이 마만 자릅니다. "
                       "무음 기준을 올려도 작게 말하는 사람의 말·자막이 사라지지 않습니다. 끄면 무음 기준만으로 자릅니다.")
        c2.slider("말소리로 볼 범위 (그 줄 목소리 대비 dB)", 6.0, 30.0, float(cur.protect_db), 1.0,
                  key=keys["protect_db"], **cb, disabled=not cur.protect_subs,
                  help="그 줄에서 가장 큰 목소리보다 이만큼 작은 소리까지 말로 보고 남깁니다. "
                       "줄이면 말끝·숨소리·늘어지는 소리까지 더 자르고(마가 더 줄어듦), 늘리면 작은 말소리까지 지킵니다.")
        c2.toggle("자막 사이 틈도 자르기", bool(cur.sub_gaps), key=keys["sub_gaps"], **cb)
        c2.slider("자막 앞뒤 여유 (초)", 0.0, 0.3, float(cur.gap_pad), 0.01, key=keys["gap_pad"], **cb,
                  help="말머리·말끝이 잘리면 늘리세요.")
        c2.slider("이보다 짧은 틈은 남김 (초)", 0.05, 1.0, float(cur.gap_min), 0.05, key=keys["gap_min"], **cb)

    cuts, auto = clip_cuts(clip, seg_s, seg_e)

    def inside(cs):
        return sum(min(b, seg_e) - max(a, seg_s) for a, b in merge_cuts(tuple(c) for c in cs) if b > seg_s and a < seg_e)
    seg_len = seg_e - seg_s
    cut_auto, cut_all = inside(auto), inside(cuts)
    n_auto = sum(1 for a, b in merge_cuts(tuple(c) for c in auto) if b > seg_s and a < seg_e)
    st.markdown(f"구간 {seg_len:.1f}초 → 마 제거 **{cut_auto:.1f}초**({n_auto}곳)"
                + (f" + 직접 삭제 {cut_all - cut_auto:.1f}초" if cut_all - cut_auto > 0.05 else "")
                + f" → **{seg_len - cut_all:.1f}초** ({cut_all / seg_len * 100 if seg_len else 0:.0f}% 짧아짐, 배속 전)")
    if seg_len and cut_all / seg_len > 0.6:
        st.warning("⚠️ 구간의 절반 넘게 잘립니다. 무음 기준이 너무 높으면 말소리까지 무음으로 봅니다 — "
                   "'직접 조절'에서 무음 기준을 낮추거나(그래프 점선이 말소리 아래로 오게) 세기를 낮추세요.")

    # 이 구간 파형 + 잘리는 곳
    a, b = int(seg_s / waveform.HOP), int(seg_e / waveform.HOP) + 1
    part = curve[a:b]
    if len(part):
        step = max(1, len(part) // 1500)
        db = part[: len(part) // step * step].reshape(-1, step).max(axis=1) if step > 1 else part
        ts = seg_s + np.arange(len(db)) * step * waveform.HOP
        ymin = max(-80.0, float(db.min()))
        fig = go.Figure()
        manual = [c for c in pj.manual_cuts if c[1] > seg_s and c[0] < seg_e]
        _cut_trace(fig, [c for c in auto if c[1] > seg_s and c[0] < seg_e], ymin, "rgba(230,40,40,0.35)", "마 제거")
        _cut_trace(fig, manual, ymin, "rgba(245,158,11,0.35)", "직접 삭제")
        fig.add_trace(go.Scatter(x=ts, y=db, mode="lines", line=dict(width=1, color="#3b82f6"), name="음량"))
        subs_in = [x for x in active_subs() if x[1] > seg_s and x[0] < seg_e]
        if subs_in:
            fig.add_trace(go.Scatter(x=[v for x in subs_in for v in (x[0], x[1], None)],
                                     y=[-3, -3, None] * len(subs_in), mode="lines", name="자막",
                                     line=dict(width=6, color="rgba(34,160,107,0.8)"),
                                     hovertext=[x[2] for x in subs_in for _ in range(3)], hoverinfo="text"))
        speech = waveform.speech_level(curve)
        thr_db = (t.threshold_db if t is not None else (pj.silence_params or {}).get("threshold_db", -25.0))
        if t is not None or (pj.silence_params or {}).get("relative", True):
            thr_db = speech + thr_db                    # 말소리 대비 → 실제 dB
        fig.add_hline(y=thr_db, line_dash="dash", line_color="#888",
                      annotation_text=f"무음 기준 {thr_db:.0f} dB (말소리 {speech:.0f} dB)", annotation_position="top left")
        ymin = min(ymin, thr_db - 3)
        fig.update_layout(height=220, margin=dict(l=10, r=10, t=10, b=10), xaxis_title="원본 시간(초)",
                          yaxis=dict(range=[ymin, max(0.0, thr_db + 3)], title="dB"), legend=dict(orientation="h", y=1.15))
        st.plotly_chart(fig, width="stretch", config={"displayModeBar": False})
    st.caption("빨간 띠 = 잘리는 마, 초록 막대 = 자막. 결과는 아래 **미리보기 만들기**로 확인하세요. "
               "⚠️ 자막이 없는 말(웃음·감탄사 등)은 '자막 사이 틈'으로 함께 잘릴 수 있습니다 — 그럴 땐 그 틈 자르기를 끄거나 "
               "'자연스럽게'를 고르세요.")


# ── ① 릴스 추천 ───────────────────────────────────────────────────

def render_cards():
    hls = pj.highlights
    if not hls:
        return
    st.subheader(f"후보 {len(hls)}개")
    st.caption("⚠️ 자막에는 웃음·말투·표정 정보가 없으므로 추천은 참고용입니다. 최종 판단은 직접 확인하세요. "
               "최근에 추가된 후보가 먼저 보입니다.")
    order = sorted(range(len(hls)), key=lambda i: (-hls[i].get("round", 1), i))
    cols = st.columns(2)
    for n, i in enumerate(order):
        h = hls[i]
        with cols[n % 2].container(border=True):
            rnd = h.get("round", 1)
            st.markdown(f"#### {h['title']}" + (f"  :blue-badge[🆕 {rnd}차 추천]" if rnd > 1 else ""))
            st.markdown(f"⏱ **{short_time(h['start'])} ~ {short_time(h['end'])}** ({h['end'] - h['start']:.1f}초)"
                        f"  ·  ⭐ **{h['score']:.1f}**")
            st.markdown(f"> {h['hook']}")
            st.markdown(f"**흐름**: {h['story']}")
            st.caption(f"추천 이유: {h['reason']}")
            b1, b2 = st.columns([3, 1])
            b1.button("편집 열기 →", key=f"open_{h['id']}", on_click=open_editor, args=(h["id"],))
            with b2.popover("🗑 삭제"):
                st.caption("목록에서 지웁니다. 내보낸 릴스는 ③ 제작 기록에서 되살릴 수 있습니다.")
                st.button("이 후보 삭제", key=f"del_{h['id']}", type="primary", on_click=delete_candidate, args=(h["id"],))


def open_editor(hid):
    S.selected_hl = hid
    S.page = P_EDIT
    S.pop("preview", None)


def delete_candidate(hid):
    pj.highlights = [h for h in pj.highlights if h.get("id") != hid]
    save()
    if S.get("selected_hl") == hid:
        S.pop("selected_hl", None)


def apply_result(items, add: bool):
    """add=True: 지금 후보는 그대로 두고 새 후보만 뒤에 붙인다 (겹치는 것은 버림)."""
    S.pop("hl_error", None)
    items = learn.apply_to_candidates(items, learned(), project().duration if project() else None)
    if add and pj.highlights:
        pj.highlights, added, dropped = highlights.merge_new(pj.highlights, items)
        S.hl_msg = (("ok", f"새 후보 {added}개를 추가했습니다 (지금 {len(pj.highlights)}개)."
                     + (f" 기존 후보와 겹치는 {dropped}개는 뺐습니다." if dropped else "")) if added else
                    ("warn", "기존 후보와 겹치지 않는 새 후보가 없습니다. 원하는 주제를 적거나 길이 범위를 바꿔 다시 시도해 보세요."))
    else:
        pj.highlights = [{**x, "round": 1} for x in items]
        S.hl_msg = ("ok", f"후보 {len(items)}개를 받았습니다.") if items else \
            ("warn", "조건(길이·겹침)을 통과한 후보가 없습니다. 길이 범위를 넓혀 다시 시도해 보세요.")
    save()


def page_highlights():
    st.header("① 릴스 후보 추천")
    subs = [Sub(*x) for x in active_subs()]
    if not subs:
        st.warning("자막(SRT)이 없습니다. 왼쪽에서 브루 SRT를 지정하고 다시 불러오세요.")
        return

    default = os.getenv("LLM_PROVIDER", "claude_cli")
    S.setdefault("provider", default if default in PROVIDERS else "claude_cli")
    c1, c2, c3 = st.columns([2, 1, 1])
    c1.radio("AI 연결 방식", list(PROVIDERS), format_func=PROVIDERS.get, key="provider", horizontal=True)
    min_len = c2.number_input("최소 길이(초)", 5, 180, 15)
    max_len = c3.number_input("최대 길이(초)", 10, 300, 60)
    if min_len >= max_len:
        st.error("최소 길이가 최대 길이보다 작아야 합니다.")
        return
    add, ready = True, True
    if pj.highlights:
        mode = st.radio("추천 방식", ["add", "replace"], horizontal=True, key="hl_mode",
                        format_func={"add": f"지금 후보 {len(pj.highlights)}개는 그대로 두고, 다른 주제로 더 받기",
                                     "replace": "후보를 모두 지우고 처음부터 다시"}.get)
        add = mode == "add"
        if not add:
            st.warning("지금 후보와 그 편집 내용(썸네일·엔딩·끼워넣기 등)이 목록에서 사라집니다. "
                       "내보낸 릴스는 ③ 제작 기록의 '기록 당시 설정으로 열기'로 되살릴 수 있습니다.")
            ready = st.checkbox("확인했습니다. 모두 지우고 새로 받겠습니다.", key="hl_confirm")
    focus = st.text_input("원하는 주제·키워드 (선택)", key="hl_focus", placeholder="예: 육아, 게임, 학교 이야기",
                          help="적으면 그 주제와 관련된 구간을 우선해서 고릅니다.")
    existing = pj.highlights if add and pj.highlights else None
    show_flash("hl")

    if S.provider == "claude_cli":
        p = get_provider("claude_cli", model=os.getenv("CLAUDE_MODEL") or None)
        if p.available():
            st.success(f"claude 설치됨 · `{p.exe_display()}`")
            if p.cmd_warning():
                st.warning(p.cmd_warning())
        else:
            st.error("claude 미설치 — 공식 설치 프로그램으로 설치하고 터미널에서 `claude`를 실행해 구독 계정으로 "
                     "로그인하세요. 지금은 복사·붙여넣기 방식을 쓸 수 있습니다.")
        label = "다른 주제로 더 추천 받기" if existing else "추천 받기"
        if st.button(label, type="primary", disabled=not (p.available() and ready)):
            bar = st.progress(0.0, "Claude Code에 요청 중… (첫 호출은 수십 초 걸릴 수 있습니다)")
            try:
                items = highlights.recommend(
                    p, subs, duration, min_len, max_len,
                    progress=lambda n, m: bar.progress((n - 1) / m, f"요청 중… ({n}/{m} 조각)"),
                    existing=existing, focus=focus, guide=learn.guide_text(learned()))
                bar.empty()
                apply_result(items, add)
                st.rerun()
            except LLMError as e:
                bar.empty()
                S.hl_error = str(e)
        if S.get("hl_error"):
            st.error("AI 호출에 실패했습니다.")
            st.code(S.hl_error[-1500:], language=None)
            st.button("복사·붙여넣기로 계속하기", on_click=lambda: S.update(provider="manual", hl_error=None))
    else:
        prompts = highlights.manual_prompts(subs, min_len, max_len, existing=existing, focus=focus,
                                            guide=learn.guide_text(learned()))
        st.markdown("**①** 아래 프롬프트를 복사(상자 오른쪽 위 아이콘) → **②** [claude.ai 열기](https://claude.ai/new) 에 "
                    "붙여넣고 전송 → **③** 받은 답을 그대로 아래 칸에 붙여넣기 → **④** 불러오기")
        pasted = []
        for i, text in enumerate(prompts, 1):
            label = f"프롬프트 {i}/{len(prompts)} ({len(text):,}자)"
            with st.expander(label, expanded=len(prompts) == 1 and len(text) < 20_000):
                st.code(text, language=None, wrap_lines=True)
            pasted.append(st.text_area(f"답 붙여넣기 {i}/{len(prompts)}", height=160, key=f"paste_{i}_{len(prompts)}"))
        if st.button("불러오기", type="primary", disabled=not ready):
            if not all(x.strip() for x in pasted):
                st.error("모든 칸에 답을 붙여넣어 주세요.")
            else:
                try:
                    apply_result(highlights.from_manual(pasted, subs, duration, min_len, max_len), add)
                    st.rerun()
                except LLMError as e:
                    st.error(str(e))
    render_cards()


# ── ② 편집·내보내기 ───────────────────────────────────────────────

STYLE_KEYS = [f.name for f in __import__("dataclasses").fields(SubtitleStyle)]


@st.cache_data(show_spinner=False)
def cached_fonts(hangul_only: bool):
    return list_fonts(paths.cache_root() / "fonts_cache.json", hangul_only)


def set_style_state(style: dict):
    """스타일 위젯 값(sty_*)을 style로 맞춘다. 위젯이 그려지기 전(콜백·첫 로드)에만 부른다."""
    s, d = SubtitleStyle.from_dict(style), SubtitleStyle()
    for k in STYLE_KEYS:
        v = getattr(s, k)
        S[f"sty_{k}"] = float(v) if isinstance(getattr(d, k), float) else v   # 슬라이더 형식(실수/정수) 맞춤
    S.sty_loaded = True


def load_default_style_state():
    style = load_default_style()
    fix_style_font(style)
    set_style_state(style)


def apply_style_preset():
    name = S.get("style_preset_pick")
    style = load_style_presets().get(name)
    if style is None:
        return
    style = dict(style)
    fix_style_font(style)
    set_style_state(style)
    S.style_msg = ("ok", f"'{name}' 스타일을 불러왔습니다.")


def store_style_preset():
    name = S.get("style_preset_name", "").strip()
    try:
        save_style_preset(name, current_style().to_dict())
    except (ValueError, OSError) as e:
        S.style_msg = ("error", str(e))
        return
    S.style_preset_pick, S.style_preset_name = name, ""
    S.style_msg = ("ok", f"'{name}' 이름으로 저장했습니다.")


def remove_style_preset():
    name = S.get("style_preset_pick")
    delete_style_preset(name)
    S.pop("style_preset_pick", None)
    S.style_msg = ("ok", f"'{name}' 스타일을 지웠습니다.")


def pick_font_file():
    p = pick_file("font")
    if not p:
        return
    faces = read_font_faces(Path(p))
    if not faces:
        S.style_msg = ("error", "폰트 파일을 읽지 못했습니다.")
        return
    S.setdefault("custom_fonts", {})[faces[0]["name"]] = {"label": faces[0]["label"] + " · 파일", "file": p}
    S.sty_font_name, S.sty_font_file = faces[0]["name"], p
    S.style_msg = ("ok", f"폰트 파일을 불러왔습니다: {faces[0]['label']}")


TRANSFORM_DEFAULTS = {"scale_x": 100.0, "scale_y": 100.0, "spacing": 0.0, "angle": 0.0, "italic": False,
                      "underline": False, "align": "center", "opacity": 1.0}


def _reset_transform(key):
    for f, v in TRANSFORM_DEFAULTS.items():
        S[key(f)] = v


def _tape_style(key):
    """테이프 느낌 자막바 한 번에: 황토색 띠(불투명) + 진한 갈색 글자, 테두리 없음. key(필드) → 위젯 키."""
    old = str(S.get(key("color"), "")).upper()
    S.update({key("box"): True, key("box_shape"): "tape", key("box_color"): "#D2AA63", key("box_opacity"): 1.0,
              key("color"): "#442D00", key("bold"): True})
    if key("color") == "sty_color" and project():        # 기본 자막: 첫 화자가 자막 색을 그대로 따르고 있었으면 같이 바꾼다
        sel = S.get("selected_hl")
        sps = get_clip(sel).get("speakers") or []
        if sps and str(sps[0].get("color", "")).upper() == old:
            sps[0]["color"] = "#442D00"
            S[f"spk_color_{sel}_{sps[0]['id']}"] = "#442D00"
            save()
    S.pop("preview", None)


def box_controls(container, key):
    """배경 박스 조절 (캡컷 배경과 같은 숫자): 위아래·좌우 여백, 모서리 둥글기, 박스 범위. key(필드) → 위젯 키."""
    # 값(S[key(f)])은 입력칸 상태가 아니라 그냥 저장값으로 두고, 입력칸은 지금 값이 들어간 이름(key~값)으로 매번 새로 그린다.
    # 입력칸 상태에 기대면 다시 그리는 도중 브라우저가 칸을 놓쳤을 때 최솟값(0)으로 새로 만들어져 그 값이 저장된다
    # (12-02 박스 높이·너비가 열어 보기만 했는데 0으로 저장된 오류 — 밝기·화면 슬라이더와 같은 문제, _look_sliders 참고).
    cur = {f: S.get(key(f), v) for f, v in BOX_DEFAULTS.items()}
    changed = sum(cur[f] != v for f, v in BOX_DEFAULTS.items())
    with container.popover("📦 박스 조절" + (f" ({changed}개 바뀜)" if changed else " (여백·둥글기·범위)")):
        st.caption("숫자는 캡컷 배경과 같습니다 (높이·너비 14 = 기본 여백). 캡컷 프로젝트에도 그대로 들어갑니다."
                   + ("" if S.get(key("box")) else " **배경 박스를 켜야 보입니다.**"))
        for f, label in (("box_height", "높이 (위아래 여백)"), ("box_width", "너비 (좌우 여백)"),
                         ("box_round", "둥글기 (0 = 네모, 100 = 양끝 반원)")):
            v = float(cur[f])
            new = st.slider(label, 0.0, 100.0, value=v, step=1.0, key=f"{key(f)}~{v:g}")
            if new != v:
                S[key(f)] = float(new)
        mode = cur["box_mode"] if cur["box_mode"] in BOX_MODES else "line"
        new = st.radio("박스 범위", list(BOX_MODES), index=list(BOX_MODES).index(mode), format_func=BOX_MODES.get,
                       key=f"{key('box_mode')}~{mode}", horizontal=True,
                       help="줄마다 = 줄 길이에 맞춘 박스, 여러 줄을 한 박스로 = 자막 덩어리 하나에 박스 하나, "
                            "화면 가로 가득 = 화면 왼쪽 끝부터 오른쪽 끝까지 띠")
        if new != mode:
            S[key("box_mode")] = new
        if changed:
            st.button("박스 기본값으로", key=key("box_reset"),
                      on_click=lambda: S.update({key(f): v for f, v in BOX_DEFAULTS.items()}))


def transform_controls(container, key):
    """편집 프로그램식 글자 변형 (늘이기·회전·자간·기울임·밑줄·정렬·투명도). key(필드) → 위젯 키."""
    changed = sum(S.get(key(f), v) != v for f, v in TRANSFORM_DEFAULTS.items())
    with container.popover("✨ 글자 변형" + (f" ({changed}개 바뀜)" if changed else " (늘이기·회전·자간…)")):
        c1, c2 = st.columns(2)
        c1.slider("가로 늘이기 (%)", 50.0, 200.0, step=1.0, key=key("scale_x"), help="100 = 원래 폭. 크면 납작하고 넓게")
        c2.slider("세로 늘이기 (%)", 50.0, 200.0, step=1.0, key=key("scale_y"), help="100 = 원래 높이. 크면 길쭉하게")
        c1.slider("회전 (도)", -180.0, 180.0, step=1.0, key=key("angle"), help="+ = 시계 방향. 자막 아래 가운데를 축으로 돕니다")
        c2.slider("자간 (px)", -10.0, 40.0, step=0.5, key=key("spacing"), help="글자 사이 간격")
        c1.radio("가로 정렬", list(ALIGNS), format_func=ALIGNS.get, key=key("align"), horizontal=True,
                 help="왼쪽·오른쪽은 '좌우 여백'만큼 떨어진 자리에 붙습니다")
        c2.slider("글자 불투명도", 0.1, 1.0, step=0.05, key=key("opacity"))
        c1.checkbox("기울임", key=key("italic"))
        c2.checkbox("밑줄", key=key("underline"))
        st.button("변형 되돌리기", key=key("reset"), on_click=_reset_transform, args=(key,), disabled=not changed)


def style_panel(aspect, fill, seg_s, seg_e, in_seg) -> SubtitleStyle:
    """자막 스타일 설정 + 한 장면 미리보기. 바뀔 때마다 project.json에 저장."""
    # 다른 단계(페이지)에 다녀오면 Streamlit이 그려지지 않은 위젯 값(sty_*)을 지운다 → 저장된 스타일로 다시 채운다
    if S.pop("sty_restore", False) or not S.get("sty_loaded")             or any(f"sty_{k}" not in S for k in STYLE_KEYS if k != "font_file"):
        set_style_state(pj.subtitle_style)
    st.subheader("자막 스타일")
    left, right = st.columns([2, 1])
    with left:
        a, b = st.columns(2)
        hangul_only = a.toggle("한글 폰트만", True)
        with st.spinner("설치된 폰트를 읽는 중… (처음 한 번만, 수십 초)"):
            fonts = cached_fonts(hangul_only)
        fmap = {f["name"]: f for f in fonts} | S.get("custom_fonts", {})
        if S.sty_font_name not in fmap:                       # 목록에 없는 현재 폰트(기본값·파일 지정)도 고를 수 있게
            fmap[S.sty_font_name] = {"label": S.sty_font_name, "file": S.sty_font_file}
        a.selectbox("폰트", list(fmap), format_func=lambda n: fmap[n]["label"], key="sty_font_name")
        S.sty_font_file = fmap[S.sty_font_name].get("file")
        a.button("폰트 파일 직접 선택…", on_click=pick_font_file)
        a.slider("글자 크기 (px)", 30, 160, key="sty_size", help="세로 1920px 화면 기준")
        a.checkbox("굵게", key="sty_bold")
        c1, c2 = a.columns(2)
        c1.color_picker("글자색", key="sty_color")
        c2.color_picker("테두리색", key="sty_outline_color", disabled=S.sty_box)
        a.slider("테두리 두께", 0.0, 15.0, step=0.5, key="sty_outline", disabled=S.sty_box)
        a.slider("그림자", 0.0, 10.0, step=0.5, key="sty_shadow", disabled=S.sty_box)

        b.checkbox("배경 박스", key="sty_box", help="글자 뒤에 반투명 상자를 깝니다 (테두리 대신)")
        d1, d2 = b.columns(2)
        d1.color_picker("박스 색", key="sty_box_color", disabled=not S.sty_box)
        d2.slider("박스 불투명도", 0.0, 1.0, step=0.05, key="sty_box_opacity", disabled=not S.sty_box)
        b.radio("배경 모양", list(BOX_SHAPES), format_func=BOX_SHAPES.get, key="sty_box_shape", horizontal=True,
                disabled=not S.sty_box, help="테이프 = 가장자리가 찌글찌글 움직이는 띠 (줄마다 글자 너비에 맞춰 그림)")
        box_controls(b, lambda f: f"sty_{f}")
        b.button("🎞 테이프 자막바로 (황토색 띠 + 진한 갈색 글자)", key="sty_tape_btn", on_click=_tape_style,
                 args=(lambda f: f"sty_{f}",))
        b.slider("세로 위치 (화면 아래에서 %)", 0.0, 85.0, step=1.0, key="sty_position",
                 help="릴스 하단 버튼·설명에 가리지 않으려면 15~25%를 권장합니다. 50 근처면 화면 가운데.")
        b.slider("좌우 여백 (%)", 0.0, 25.0, step=1.0, key="sty_margin_x")
        b.slider("한 줄 최대 글자 수", 6, 30, key="sty_max_chars")
        b.slider("최대 줄 수", 1, 3, key="sty_max_lines")
        transform_controls(b, lambda f: f"sty_{f}")
        e1, e2, e3 = st.columns(3)
        e1.button("기본값으로 저장", width="stretch", help="새 프로젝트에도 이 스타일을 씁니다",
                  on_click=lambda: (save_default_style(current_style().to_dict()),
                                    S.update(style_msg=("ok", "기본 스타일로 저장했습니다."))))
        e2.button("기본값 불러오기", width="stretch", on_click=load_default_style_state,
                  disabled=not load_default_style())
        e3.button("처음 설정으로", width="stretch", on_click=lambda: set_style_state({}),
                  help="프로그램 기본 스타일(맑은 고딕 72)로 되돌립니다")
        presets = load_style_presets()
        with st.expander(f"💾 저장한 스타일 ({len(presets)}개)", expanded=bool(presets)):
            p1, p2, p3 = st.columns([3, 1, 1], vertical_alignment="bottom")
            p1.selectbox("저장한 스타일", list(presets) or ["(없음)"], key="style_preset_pick",
                         disabled=not presets)
            p2.button("불러오기", width="stretch", disabled=not presets, on_click=apply_style_preset)
            p3.button("삭제", width="stretch", disabled=not presets, on_click=remove_style_preset)
            q1, q2 = st.columns([3, 2], vertical_alignment="bottom")
            q1.text_input("이름", key="style_preset_name", placeholder="예: 메이플 흰 글씨",
                          help="같은 이름이 있으면 덮어씁니다. 작업 폴더(클라우드면 다른 PC와 공유)에 저장됩니다.")
            q2.button("지금 스타일 저장", width="stretch", on_click=store_style_preset)
        show_flash("style")

    style = current_style()
    if style.to_dict() != pj.subtitle_style:
        if style_wiped(style.to_dict(), pj.subtitle_style):
            # 입력칸이 한꺼번에 비어(빠르게 여러 번 다시 그려질 때 Streamlit이 값을 놓침) 최솟값이 된 것 → 저장하지 않고 되살린다
            S.sty_restore = True
            flash("style", "warn", "자막 스타일 입력칸이 순간 비어 저장된 스타일로 되돌렸습니다 (바뀐 것 없음).")
            st.rerun()
        pj.subtitle_style = style.to_dict()
        save()

    with right:
        first = in_seg[0] if in_seg else None
        sample = st.text_input("미리보기 문구", first[2] if first else "자막 미리보기 문구입니다",
                               key=f"sty_sample_{seg_s}_{seg_e}", help="`|` 줄바꿈")
        t = (first[0] + first[1]) / 2 if first else seg_s + 0.5
        o = ExportOptions(aspect=aspect, fill=fill, style=style, width=540, height=960,   # 작게 보여주므로 절반 해상도
                          hdr_tonemap=S.get("opt_hdr", "mobius"), **(pj.grade or {}), **(pj.frame or {}))
        key = hashlib.md5(json.dumps([pj.source_video, t, sample, aspect, fill, style.to_dict(), o.hdr_tonemap, pj.grade,
                                      pj.frame],
                                     ensure_ascii=False).encode()).hexdigest()[:12]
        png = pj.cache_dir / "style_preview" / f"{key}.png"
        if not png.exists():
            try:
                render_style_frame(Path(pj.source_video), t, sample, png, o)
            except FFmpegError as e:
                show_ffmpeg_error(e)
        if png.exists():
            st.image(str(png), caption="스타일 미리보기 (한 장면)", width=260)
    return style


def current_style() -> SubtitleStyle:
    return SubtitleStyle.from_dict({k: S.get(f"sty_{k}") for k in STYLE_KEYS if f"sty_{k}" in S})


def revert_range(seg_s, seg_e):
    """구간과 겹치는 자막을 원본 SRT로 되돌린다."""
    keep = [x for x in active_subs() if not (x[1] > seg_s and x[0] < seg_e)]
    orig = [(s.start, s.end, s.text) for s in S.get("subs", []) if s.end > seg_s and s.start < seg_e]
    pj.set_subtitles(keep + orig)
    save()
    S.sub_ver = S.get("sub_ver", 0) + 1


def _seg_index(allsubs, seg_s, seg_e):
    return [i for i, x in enumerate(allsubs) if x[1] > seg_s and x[0] < seg_e]


def _sub_apply(sel, seg_s, seg_e, op, target, *args):
    """편집 콜백. target = 화면을 그릴 때 고르고 있던 자막 (s, e, text).
    문구·시간 칸은 다른 자막을 누르는 순간 저장되는데, 그때는 선택이 이미 새 자막으로 바뀐 뒤다.
    그래서 '지금 선택'이 아니라 target을 찾아 고치고, 선택은 사용자가 새로 누른 자막에 그대로 둔다."""
    allsubs = active_subs()
    pick = f"sub_pick_{sel}"
    idx = _seg_index(allsubs, seg_s, seg_e)
    now = allsubs[idx[_pick_index(pick, len(idx))]] if idx else None   # 지금 고른 자막
    i = next((k for k, x in enumerate(allsubs) if tuple(x) == tuple(target)), None) if target else None
    if op == "add_first":
        new_all, focus = sub_edit.insert_after(allsubs, None, at=args[0])
    elif i is None:
        return
    elif op == "text":
        text = S.get(args[0], "").strip()
        new_all, focus = sub_edit.delete(allsubs, i) if not text else sub_edit.update(allsubs, i, text=text)
    elif op == "time":
        s, e = S.get(args[0]), S.get(args[1])
        if s is None or e is None or e - s < 0.05:
            S.sub_msg = "끝 시간이 시작보다 뒤여야 합니다."
            return
        new_all, focus = sub_edit.update(allsubs, i, start=s, end=e)
        _move_line_layer(allsubs[i][0], s)              # 이 줄의 레이어 지정도 새 시작 시간으로
    else:
        fn = {"split": sub_edit.split, "line": sub_edit.line_break, "merge": sub_edit.merge_next,
              "add": sub_edit.insert_after, "delete": sub_edit.delete}[op]
        new_all, focus = fn(allsubs, i, *[S.get(a, a) if isinstance(a, str) else a for a in args])
    pj.set_subtitles(new_all)
    _carry_line_maps(allsubs, active_subs())
    save()
    S.sub_ver = S.get("sub_ver", 0) + 1
    S.pop("preview", None)
    if op in ("text", "time") and now is not None and tuple(now) != tuple(target):
        focus = now                                     # 다른 자막으로 옮겨 가며 저장된 경우: 새로 고른 자막 유지
    if focus is not None:                               # 선택을 바뀐 자막으로 (정렬 후 위치)
        seg = [x for x in active_subs() if x[1] > seg_s and x[0] < seg_e]
        k = min(range(len(seg)), key=lambda q: (seg[q][2] != focus[2], abs(seg[q][0] - focus[0])), default=0)
        S[f"sub_pick_{sel}"] = k
        if op == "add":
            S.sub_focus_text = True                     # 새 자막은 문구 칸을 바로 고치게 안내


def _pick_index(pick: str, n: int) -> int:
    """고른 자막 번호 (0 ~ n-1). Streamlit radio는 선택을 '보이는 글자'로 기억해서, 그 자막의 시간·문구가 바뀌면
    (자막 편집·템포·배속) 번호 대신 옛 글자(str)가 남는다 → 마지막으로 고른 번호를 쓴다."""
    v = S.get(pick, 0)
    if not isinstance(v, int):
        v = S.get(f"{pick}_last", 0)
    return max(0, min(n - 1, v))


def _sub_nav(sel, n, delta):
    k = f"sub_pick_{sel}"
    S[k] = max(0, min(n - 1, _pick_index(k, n) + delta))
    if S.get("sub_autoplay", True):
        S.sub_play_req = S.get("sub_play_req", 0) + 1


def _sub_play():
    S.sub_play_req = S.get("sub_play_req", 0) + 1


def _sub_picked():
    if S.get("sub_autoplay", True):
        S.sub_play_req = S.get("sub_play_req", 0) + 1


def subtitle_frames(s: float, e: float, text: str, opts: ExportOptions) -> list[tuple]:
    """자막 하나가 영상에서 보이는 모습: 화면 나눔(글자 수·줄 수·||)대로 나눈 조각마다 그 시점 장면 한 장.
    인코딩 없이 그림 한 장씩(약 0.5초), 같은 내용은 style_preview 폴더에 남겨 다시 쓴다.
    그 줄에 고른 레이어의 모양으로, 고정 문구 레이어도 함께 그린다."""
    o = replace(opts, width=540, height=960)
    want = line_layer_id(o, s)
    layer = next((L for L in layer_list(o) if L["id"] == want and L["kind"] == "subs"), None)
    lid, style = (layer["id"], layer["style"]) if layer else ("main", o.style)
    table, per_key = spans.span_index(o.line_spans)
    items = per_key.get(line_key(s))
    if items:                                            # 글자 일부 꾸밈도 그림에 그대로
        text = spans.mark(text, items)
    out = []
    for c in split_for_reels([(s, e, text)], style.max_chars, style.max_lines):
        t = round((c.start + c.end) / 2, 2)
        key = hashlib.md5(json.dumps([pj.source_video, t, c.text, o.aspect, o.fill, o.hdr_tonemap, o.style.to_dict(),
                                      lid, o.layers, o.main_effect, layer["style"].to_dict() if layer else None,
                                      o.brightness, o.contrast, o.saturation, o.zoom, o.pan_x, o.pan_y,
                                      table if items else None],
                                     ensure_ascii=False).encode()).hexdigest()[:12]
        png = pj.cache_dir / "style_preview" / f"{key}.png"
        if not png.exists():
            render_style_frame(Path(pj.source_video), t, c.text, png, o, layer_id=lid)
        out.append((type(c)(c.start, c.end, spans.strip(c.text)), png))
    return out


# ── 화자별 자막 색 ──────────────────────────────────────────────

SPK_MARK = "①②③④"


def _spk_toggle(sel: str):
    # 다시 켜면 이름·색·줄 지정 그대로 (core.clipstate)
    clipstate.set_speakers(_clip_of(sel), bool(S.get(f"spk_on_{sel}")), speakers.default_speakers(current_style().color))
    S.pop("preview", None)
    save()


def _spk_edit(sel: str, sid: str, field: str, key: str):
    sp = next((x for x in _clip_of(sel).get("speakers") or [] if x["id"] == sid), None)
    if sp is not None and S.get(key):
        sp[field] = S[key]
        S.pop("preview", None)
        save()


def _spk_add(sel: str):
    sps = _clip_of(sel).setdefault("speakers", [])
    used = {x["id"] for x in sps}
    sid = next(c for c in "abcd" if c not in used)
    color = next((c for c in speakers.PALETTE if c not in {x["color"].upper() for x in sps}), "#FFFFFF")
    sps.append({"id": sid, "name": f"화자 {len(sps) + 1}", "color": color})
    save()


def _spk_del(sel: str, sid: str):
    clip = _clip_of(sel)
    clip["speakers"] = [x for x in clip.get("speakers") or [] if x["id"] != sid]
    clip["line_speakers"] = {k: v for k, v in (clip.get("line_speakers") or {}).items() if v != sid}
    S.pop("preview", None)
    save()


def _spk_line(sel: str, start: float, key: str):
    m = _clip_of(sel).setdefault("line_speakers", {})
    m[line_key(start)] = S[key]
    S.pop("preview", None)
    save()


def _spk_guess(sel: str, seg_s: float, seg_e: float):
    clip = _clip_of(sel)
    sps = clip.get("speakers") or []
    lines = [x for x in active_subs() if seg_s <= (x[0] + x[1]) / 2 <= seg_e]
    if len(sps) < 2 or not lines:
        return
    try:
        r = speakers.guess(Path(pj.source_video), lines, lines[0][0], lines[-1][1])
    except FFmpegError as e:
        S.spk_msg = ("error", f"소리를 읽지 못했습니다: {e}")
        return
    push_undo("목소리로 화자 나누기", sel)
    m = clip.setdefault("line_speakers", {})
    n = [0, 0]
    for ln, g in zip(lines, r["groups"]):
        if g is not None:
            m[line_key(ln[0])] = sps[g]["id"]
            n[g] += 1
    S.pop("preview", None)
    save()
    S.sub_ver = S.get("sub_ver", 0) + 1                 # 줄마다 고르는 칸을 새 값으로
    undo_done()
    msg = (f"목소리 높이로 나눴습니다: {sps[0]['name']} {n[0]}줄, {sps[1]['name']} {n[1]}줄 "
           f"(두 목소리 차이 {r['gap']}반음). 틀린 줄은 줄마다 고치세요.")
    S.spk_msg = ("ok" if r["sure"] else "warn",
                 msg if r["sure"] else msg + " ⚠️ 두 목소리 높이가 비슷해서 많이 틀릴 수 있습니다.")


def speaker_panel(sel: str, seg_s: float, seg_e: float):
    clip = _clip_of(sel)
    sps = clip.get("speakers") or []
    with st.expander("🗣️ 화자별 자막 색" + (f" — {len(sps)}명" if sps else ""), expanded=bool(sps)):
        st.caption("대화하는 사람마다 자막 글자색을 다르게 합니다. 기본 자막 모양 그대로 글자색만 바뀌고, "
                   "다른 자막 레이어를 고른 줄은 그 레이어 모양이 우선입니다. 이 릴스에만 적용됩니다.")
        S.setdefault(f"spk_on_{sel}", bool(sps))
        st.toggle("화자별로 자막 색 다르게", key=f"spk_on_{sel}", on_change=_spk_toggle, args=(sel,))
        if not sps:
            return
        for i, sp in enumerate(sps):
            c1, c2, c3 = st.columns([3, 1, 1], vertical_alignment="bottom")
            nk, ck = f"spk_name_{sel}_{sp['id']}", f"spk_color_{sel}_{sp['id']}"
            c1.text_input(f"{SPK_MARK[i]} 이름", sp["name"], key=nk, on_change=_spk_edit, args=(sel, sp["id"], "name", nk))
            c2.color_picker("글자색", sp["color"], key=ck, on_change=_spk_edit, args=(sel, sp["id"], "color", ck))
            if i >= 2 or (i == 1 and len(sps) > 2):
                c3.button("🗑", key=f"spk_del_{sel}_{sp['id']}", on_click=_spk_del, args=(sel, sp["id"]),
                          help="이 화자를 지웁니다 (그 줄들은 첫 화자로).")
        b1, b2 = st.columns(2)
        b1.button("🎧 목소리로 자동 나누기 (추측)", key=f"spk_guess_{sel}", on_click=_spk_guess, args=(sel, seg_s, seg_e),
                  width="stretch", type="primary",
                  help="자막 줄마다 목소리 높이를 재서 앞의 두 화자로 나눕니다 (줄이 많은 쪽 = 첫 화자). "
                       "남녀처럼 목소리 높이가 다르면 잘 맞고, 비슷하면 틀릴 수 있어 줄마다 확인하세요.")
        b2.button("➕ 화자 추가", key=f"spk_add_{sel}", on_click=_spk_add, args=(sel,), disabled=len(sps) >= 4,
                  width="stretch")
        show_flash("spk")


def subtitle_editor(sel, seg_s, seg_e, plan: Plan, opts: ExportOptions):
    """자막 한 줄씩 듣고 고치기: 왼쪽 목록에서 고르고, 오른쪽에서 듣기·문구·시간·나누기·합치기·추가·삭제."""
    allsubs = active_subs()
    idx = _seg_index(allsubs, seg_s, seg_e)
    seg = [allsubs[i] for i in idx]
    st.subheader(f"자막 편집 ({len(seg)}줄)")
    speaker_panel(sel, seg_s, seg_e)
    ver = S.get("sub_ver", 0)
    if not seg:
        st.info("이 구간에 자막이 없습니다.")
        st.button("➕ 구간 맨 앞에 자막 추가", on_click=_sub_apply, args=(sel, seg_s, seg_e, "add_first", None, seg_s))
    else:
        pick = f"sub_pick_{sel}"
        if S.get(pick, 0) != _pick_index(pick, len(seg)):
            S[pick] = _pick_index(pick, len(seg))
        rclip = _clip_of(sel)
        sub_layers = {L["id"]: L.get("name") or "레이어" for L in _sub_layers(rclip)}
        line_layers = rclip.get("line_layers") or {}
        sps = rclip.get("speakers") or []
        spk_ids = [x["id"] for x in sps]
        line_spk = rclip.get("line_speakers") or {}

        def mark(j):
            k = line_key(seg[j][0])
            who = (SPK_MARK[spk_ids.index(line_spk[k])] if line_spk.get(k) in spk_ids else SPK_MARK[0]) + " " if sps else ""
            return who + ("◆ " if line_layers.get(k) in sub_layers else "") \
                + ("✎ " if clean_override((rclip.get("line_styles") or {}).get(k))
                   or (rclip.get("line_spans") or {}).get(k) else "")
        left, right, look = st.columns([2, 3, 1.5])
        with left:
            st.caption("자막을 누르면 오른쪽에서 듣고 고칠 수 있습니다. 시간은 **릴스 기준**."
                       + (" ◆ = 기본이 아닌 레이어" if sub_layers else "")
                       + (" ✎ = 이 자막만 모양·글자 꾸밈을 바꿈 (위 타임라인에서 자막을 골라 🎨)"
                          if rclip.get("line_styles") or rclip.get("line_spans") else ""))
            with st.container(height=420):
                st.radio("자막", list(range(len(seg))), key=pick, label_visibility="collapsed", on_change=_sub_picked,
                         format_func=lambda j: mark(j) + f"{plan.view_of_orig(seg[j][0]):5.1f}초 · "
                                               + (seg[j][2].replace(" || ", " ⏎⏎ ").replace(" | ", " ⏎ ")[:40]))
        j = _pick_index(pick, len(seg))
        S[f"{pick}_last"] = j
        i = idx[j]
        s, e, text = seg[j]
        with right:
            n1, n2, n3, n4 = st.columns([1, 1.3, 1, 1.6], vertical_alignment="center")
            n1.button("◀ 이전", on_click=_sub_nav, args=(sel, len(seg), -1), disabled=j == 0, width="stretch")
            n2.button("▶ 듣기", type="primary", on_click=_sub_play, width="stretch")
            n3.button("다음 ▶", on_click=_sub_nav, args=(sel, len(seg), 1), disabled=j >= len(seg) - 1, width="stretch")
            n4.toggle("넘기면 바로 듣기", True, key="sub_autoplay")
            with st.popover("듣기 설정"):
                st.slider("앞뒤 여유 (초)", 0.0, 1.5, 0.3, 0.1, key="sub_pad",
                          help="자막 시간 앞뒤로 조금 더 들려줍니다. 말이 잘리는지 확인할 때 늘리세요.")
            slots = [st.empty(), st.empty()]            # 같은 자막을 다시 눌러도 처음부터 재생되게 자리를 번갈아 씀
            req = S.get("sub_play_req", 0)
            if req and S.get("sub_play_seen") != req:   # 새 재생 요청 → 지금 고른 자막을 재생
                S.sub_play_seen, S.sub_play_i = req, i
            if req and S.get("sub_play_i") == i:
                try:
                    clip = audio_clip(Path(pj.source_video), s, e, pj.cache_dir / "sub_audio", pad=S.get("sub_pad", 0.3))
                    slots[req % 2].audio(str(clip), format="audio/mp4", autoplay=True)
                except FFmpegError as err:
                    show_ffmpeg_error(err)
            st.caption(f"릴스 {plan.view_of_orig(s):.2f}~{plan.view_of_orig(e):.2f}초 · 길이 {e - s:.2f}초 "
                       f"(원본 {short_time(s)})")
            if S.pop("sub_focus_text", False):
                st.info("새 자막을 넣었습니다. 아래 문구를 고치세요.")
            tk = f"sub_txt_{sel}_{i}_{ver}"
            st.text_area("문구", text, key=tk, height=80, on_change=_sub_apply, args=(sel, seg_s, seg_e, "text", seg[j], tk),
                         help="`|` = 줄바꿈, `||` = 다음 화면으로. 문구를 모두 지우면 이 자막이 삭제됩니다.")
            sk, ek = f"sub_s_{sel}_{i}_{ver}", f"sub_e_{sel}_{i}_{ver}"
            c1, c2 = st.columns(2)
            c1.number_input("시작 (원본 초)", 0.0, None, float(s), 0.05, format="%.2f", key=sk,
                            on_change=_sub_apply, args=(sel, seg_s, seg_e, "time", seg[j], sk, ek))
            c2.number_input("끝 (원본 초)", 0.0, None, float(e), 0.05, format="%.2f", key=ek,
                            on_change=_sub_apply, args=(sel, seg_s, seg_e, "time", seg[j], sk, ek))
            if sub_layers:                              # 이 줄의 모양 (자막 레이어에서 만든 것 중)
                cur = line_layers.get(line_key(s))
                cur = cur if cur in sub_layers else "main"
                lk = f"sub_layer_{sel}_{i}_{ver}"
                v = st.selectbox("이 자막의 레이어", ["main"] + list(sub_layers), key=lk,
                                 index=(["main"] + list(sub_layers)).index(cur),
                                 format_func=lambda x: "기본 자막" if x == "main" else sub_layers[x])
                if v != cur:
                    m = rclip.setdefault("line_layers", {})
                    if v == "main":
                        m.pop(line_key(s), None)
                    else:
                        m[line_key(s)] = v
                    S.pop("preview", None)
                    save()
                    st.rerun()
            if sps:                                      # 이 줄을 말한 사람
                cur_sp = line_spk.get(line_key(s))
                cur_sp = cur_sp if cur_sp in spk_ids else spk_ids[0]
                pk_ = f"spk_line_{sel}_{i}_{ver}"
                st.radio("이 자막의 화자", spk_ids, index=spk_ids.index(cur_sp), key=pk_, horizontal=True,
                         format_func=lambda x: f"{SPK_MARK[spk_ids.index(x)]} {sps[spk_ids.index(x)]['name']}",
                         on_change=_spk_line, args=(sel, s, pk_))
                if line_layers.get(line_key(s)) in sub_layers:
                    st.caption("이 줄은 다른 자막 레이어를 써서 그 레이어 색으로 나옵니다.")
            show_flash("sub", default="warn")

            words = sub_edit.tokens(text)
            if len(words) >= 2:
                st.markdown("**✂️ 나누기** — 나눌 자리를 고르세요")
                kk = f"sub_cut_{sel}_{i}_{ver}"
                st.select_slider("나눌 자리", list(range(1, len(words))), value=max(1, len(words) // 2), key=kk,
                                 label_visibility="collapsed",
                                 format_func=lambda k: f"{' '.join(words[:k])[-14:]}  ✂  {' '.join(words[k:])[:14]}")
                b1, b2 = st.columns(2)
                b1.button("두 자막으로 나누기", on_click=_sub_apply, args=(sel, seg_s, seg_e, "split", seg[j], kk), width="stretch",
                          help="앞뒤가 따로 나오는 두 자막이 됩니다. 시간은 글자 수만큼 나눕니다.")
                b2.button("같은 화면에서 줄바꿈", on_click=_sub_apply, args=(sel, seg_s, seg_e, "line", seg[j], kk), width="stretch",
                          help="한 자막 안에서 두 줄로 보이게 합니다.")
            d1, d2, d3 = st.columns(3)
            d1.button("⤵ 다음 자막과 합치기", on_click=_sub_apply, args=(sel, seg_s, seg_e, "merge", seg[j]),
                      disabled=i + 1 >= len(allsubs), width="stretch")
            d2.button("➕ 바로 뒤에 새 자막", on_click=_sub_apply, args=(sel, seg_s, seg_e, "add", seg[j]), width="stretch",
                      help="이 자막 끝에서 다음 자막 전까지(최대 2초)에 새 자막을 넣습니다.")
            d3.button("🗑 이 자막 삭제", on_click=_sub_apply, args=(sel, seg_s, seg_e, "delete", seg[j]), width="stretch")
        with look:                                      # 고른 자막이 영상에서 어떻게 보이는지 (지금 스타일 그대로)
            try:
                with st.spinner("자막 모양 그리는 중…"):
                    frames = subtitle_frames(s, e, text, opts)
                for n, (c, png) in enumerate(frames, 1):
                    st.image(str(png), width="stretch",
                             caption=f"화면 {n}/{len(frames)} · 릴스 {plan.view_of_orig(c.start):.1f}초" if len(frames) > 1
                             else "자막 모양 미리보기")
                if len(frames) > 1:
                    st.caption("글자 수·줄 수 설정 때문에 화면이 나뉘어 나옵니다. 한 화면에 보이게 하려면 나누기나 스타일의 "
                               "'한 줄 최대 글자 수'를 조정하세요.")
            except FFmpegError as err:
                show_ffmpeg_error(err)

    with st.expander("표로 한꺼번에 고치기 · 원본 SRT로 되돌리기"):
        subtitle_table(sel, seg_s, seg_e, plan, allsubs, idx)


def subtitle_table(sel, seg_s, seg_e, plan: Plan, allsubs, idx):
    """구간 자막 표 편집: 시간·문구 수정, 줄 추가(표 아래 +)·삭제(문구 비우기 또는 행 삭제)."""
    st.caption("시간은 **원본 영상 기준 초**입니다. `|` = 그 자리에서 줄바꿈, `||` = 그 자리에서 다음 화면으로 나누기. "
               "문구를 비우거나 행을 지우면 삭제, 표 아래 **+** 로 줄 추가.")
    rows = [{"시작": allsubs[i][0], "끝": allsubs[i][1],
             "릴스에서": f"{plan.view_of_orig(allsubs[i][0]):.2f}초",
             "자막": allsubs[i][2]} for i in idx]
    edited = st.data_editor(
        rows, hide_index=True, width="stretch", num_rows="dynamic",
        key=f"sub_editor_{sel}_{seg_s}_{seg_e}_{S.get('sub_ver', 0)}",
        disabled=["릴스에서"],
        column_config={
            "시작": st.column_config.NumberColumn(format="%.2f", step=0.05, min_value=0.0, width="small"),
            "끝": st.column_config.NumberColumn(format="%.2f", step=0.05, min_value=0.0, width="small"),
            "릴스에서": st.column_config.TextColumn(width="small"),
            "자막": st.column_config.TextColumn(width="large"),
        })
    new = [(r.get("시작"), r.get("끝"), (r.get("자막") or "").strip()) for r in edited]
    old = [(r["시작"], r["끝"], r["자막"]) for r in rows]
    if new != old:
        incomplete = [r for r in new if r[2] and (r[0] is None or r[1] is None)]
        bad = [r for r in new if r[2] and r[0] is not None and r[1] is not None and r[1] <= r[0]]
        if incomplete:
            st.warning("새 줄의 시작·끝 시간을 입력하세요.")
        elif bad:
            st.warning("끝 시간이 시작보다 뒤여야 합니다.")
        else:
            others = [x for i, x in enumerate(allsubs) if i not in set(idx)]
            pj.set_subtitles(others + [r for r in new if r[2]])
            save()
            S.sub_ver = S.get("sub_ver", 0) + 1
            S.pop("preview", None)
            st.rerun()
    st.button("이 구간 자막을 원본 SRT로 되돌리기", on_click=revert_range, args=(seg_s, seg_e))


@st.cache_data(show_spinner=False)
def _media_info(path: str, mtime: float):
    return media_info_any(path)


def media_info_safe(path: str):
    try:
        return _media_info(path, Path(path).stat().st_mtime)
    except (OSError, FFmpegError):
        return None


def pick_media(key: str):
    p = pick_file("media")
    if p:
        S[key] = str(Path(p))


def timeline_figure(plan: Plan, overlays, ending: Ending | None = None) -> go.Figure:
    """릴스 구성: 본편 조각(회색)·끼워넣기(초록)·화면 덮기(주황)·엔딩(보라)."""
    fig = go.Figure()
    rows = {"main": "영상", "ov": "화면 덮기", "end": "엔딩"}
    for p in plan.pieces:
        ins = p.kind == "insert"
        name = Path(plan.inserts[p.index].file).name if ins else "본편"
        fig.add_trace(go.Bar(y=[rows["main"]], x=[plan.view(p.length)], base=[plan.view(p.out_start)], orientation="h",
                             marker_color="#22a06b" if ins else "#9aa4b2", text=name if ins else "",
                             textposition="inside", insidetextanchor="middle", showlegend=False,
                             hovertemplate=f"{name}<br>%{{base:.1f}}초 ~ %{{x:.1f}}초 길이<extra></extra>"))
    for ov in overlays:
        for s, e, _ in plan.overlay_segments(ov):
            fig.add_trace(go.Bar(y=[rows["ov"]], x=[plan.view(e - s)], base=[plan.view(s)], orientation="h",
                                 marker_color="#f59e0b",
                                 text=Path(ov.file).name, textposition="inside", showlegend=False,
                                 hovertemplate=f"{Path(ov.file).name}<br>%{{base:.1f}}초부터 %{{x:.1f}}초<extra></extra>"))
    e0, e1 = ending.window(plan.view_length) if ending else (plan.view_length, plan.view_length)
    if e1 > e0:
        fig.add_trace(go.Bar(y=[rows["end"]], x=[e1 - e0], base=[e0], orientation="h", marker_color="#8b5cf6",
                             text="엔딩 멘트", textposition="inside", showlegend=False,
                             hovertemplate="엔딩 %{base:.1f}초부터 %{x:.1f}초<extra></extra>"))
    fig.update_layout(height=170 if e1 > e0 else 150, barmode="overlay", margin=dict(l=10, r=10, t=10, b=30),
                      xaxis=dict(title="릴스 시간(초)", range=[0, max(e1, 1)]),
                      yaxis=dict(categoryorder="array", categoryarray=[rows["end"], rows["ov"], rows["main"]]))
    return fig




def speed_control(clip: dict):
    """이 릴스 전체 배속. 소리는 음높이를 유지한 채 빨라진다."""
    cur = float(clip.get("speed", 1.0))
    if cur not in SPEEDS:
        cur = 1.0
    sp = st.select_slider("⏩ 배속 (릴스 전체, 목소리 높이는 그대로)", SPEEDS, value=cur,
                          format_func=lambda v: f"{v:g}x", key=f"speed_{id(clip)}")
    if sp != cur:
        clip["speed"] = sp
        save()
        S.pop("preview", None)
        st.rerun()


def media_panel(clip: dict, seg_s: float, seg_e: float):
    """구간 직접 삭제 / 끼워넣기 / 화면 덮기. 입력은 릴스 시간, 저장은 원본 시간."""
    st.subheader("영상 편집")
    cuts, auto = clip_cuts(clip, seg_s, seg_e)
    inserts, overlays = from_dicts(Insert, clip.get("inserts")), from_dicts(Overlay, clip.get("overlays"))
    speed_control(clip)
    plan = Plan(seg_s, seg_e, cuts, inserts, clip.get("speed", 1.0))

    def inside(cs):
        return sum(min(b, seg_e) - max(a, seg_s) for a, b in merge_cuts(tuple(c) for c in cs)
                   if b > seg_s and a < seg_e)
    sil, allc = inside(auto), inside(cuts)
    ending = Ending.from_dict(clip.get("ending"))
    e_add = ending.length if ending.active and ending.mode == "append" else 0.0
    st.markdown(f"원본 구간 {seg_e - seg_s:.1f}초 − 마 제거 {sil:.1f}초 − 직접 삭제 {allc - sil:.1f}초 "
                f"+ 끼워넣기 {sum(x.length for x in inserts):.1f}초"
                + (f" = {plan.length:.1f}초 ÷ 배속 {plan.speed:g}" if plan.speed != 1 else "")
                + (f" + 엔딩 {e_add:.1f}초" if e_add else "")
                + f" = **최종 {plan.view_length + e_add:.1f}초**")
    st.plotly_chart(timeline_figure(plan, overlays, ending), width="stretch", config={"displayModeBar": False})
    st.caption("아래에 입력하는 시간은 모두 **릴스 시간**(미리보기 영상에서 보이는 시간)입니다.")

    def changed():
        save()
        S.pop("preview", None)
        st.rerun()

    k = f"{seg_s}_{seg_e}"
    t1, t2, t3 = st.tabs(["✂️ 구간 삭제", "➕ 끼워넣기", "🎞️ 화면 덮기 (B롤)"])
    with t1:
        c1, c2, c3 = st.columns([1, 1, 1], vertical_alignment="bottom")
        a = c1.number_input("삭제 시작 (릴스 초)", 0.0, plan.view_length, 0.0, 0.1, format="%.2f", key=f"mc_a_{k}")
        b = c2.number_input("삭제 끝 (릴스 초)", 0.0, plan.view_length, min(1.0, plan.view_length), 0.1, format="%.2f",
                            key=f"mc_b_{k}")
        if c3.button("이 구간 삭제", type="primary", width="stretch"):
            oa, ob = plan.orig_of_view(min(a, b)), plan.orig_of_view(max(a, b))
            if ob - oa < 0.05:
                st.warning("지울 본편 구간이 없습니다. 끼워넣은 영상은 '끼워넣기' 탭에서 지우세요.")
            else:
                pj.manual_cuts.append([round(oa, 3), round(ob, 3)])
                changed()
        mine = [(i, c) for i, c in enumerate(pj.manual_cuts) if c[1] > seg_s and c[0] < seg_e]
        if mine:
            st.caption("직접 삭제한 구간 (원본 기준으로 저장되어 같은 부분을 쓰는 다른 릴스에도 적용됩니다)")
        for i, (oa, ob) in mine:
            r1, r2 = st.columns([4, 1], vertical_alignment="center")
            r1.write(f"원본 {short_time(oa)} ~ {short_time(ob)} ({ob - oa:.2f}초)")
            if r2.button("되살리기", key=f"mc_del_{i}_{oa}"):
                pj.manual_cuts.pop(i)
                changed()

    with t2:
        f1, f2 = st.columns([1, 4], vertical_alignment="bottom")
        f1.button("파일 선택…", key="ins_pick", on_click=pick_media, args=("ins_file",), width="stretch")
        f2.text_input("넣을 영상·사진 경로", key="ins_file")
        path = S.get("ins_file", "").strip().strip('"')
        info = media_info_safe(path) if path else None
        if path and not info:
            st.error("파일을 읽을 수 없습니다.")
        if info:
            img = is_image(path)
            c1, c2, c3, c4 = st.columns(4)
            pos = c1.number_input("넣을 위치 (릴스 초)", 0.0, plan.view_length, 0.0, 0.1, format="%.2f", key=f"ins_pos_{k}",
                                  help="0 = 맨 앞, 최종 길이 = 맨 뒤")
            if img:
                src_in = 0.0
                length = c2.number_input("보여줄 길이 (초)", 0.1, 60.0, 3.0, 0.1, key="ins_len_img")
                audio = False
                c3.caption("사진은 소리 없이 들어갑니다.")
            else:
                dur = max(0.1, info["duration"])
                src_in = c2.number_input(f"파일에서 시작 (초, 전체 {dur:.1f}초)", 0.0, max(0.0, dur - 0.1), 0.0, 0.1,
                                         key="ins_in")
                length = c3.number_input("길이 (초)", 0.1, max(0.1, dur - src_in), min(5.0, max(0.1, dur - src_in)),
                                         0.1, key="ins_len")
                audio = c4.checkbox("넣은 영상 소리 켜기", info["has_audio"], disabled=not info["has_audio"])
            if st.button("끼워넣기 추가", type="primary"):
                clip.setdefault("inserts", []).append(
                    Insert(path, round(plan.orig_of_view(pos), 3), round(length, 3), round(src_in, 3), audio).to_dict())
                changed()
        for p in plan.pieces:
            if p.kind != "insert":
                continue
            x = inserts[p.index]
            r1, r2 = st.columns([4, 1], vertical_alignment="center")
            r1.write(f"🟩 **{Path(x.file).name}** — 릴스 {plan.view(p.out_start):.2f}초부터 {plan.view(x.length):.2f}초"
                     + ("" if is_image(x.file) else f" (파일 {x.src_in:.1f}초부터, 소리 {'켬' if x.audio else '끔'})"))
            if r2.button("삭제", key=f"ins_del_{p.index}_{x.at}"):
                clip["inserts"].pop(p.index)
                changed()

    with t3:
        st.caption("말소리(원본 소리)와 자막은 그대로 두고 화면만 바꿉니다. 화면을 꽉 채우도록 잘라 맞춥니다.")
        f1, f2 = st.columns([1, 4], vertical_alignment="bottom")
        f1.button("파일 선택…", key="ov_pick", on_click=pick_media, args=("ov_file",), width="stretch")
        f2.text_input("덮을 영상·사진 경로", key="ov_file")
        path = S.get("ov_file", "").strip().strip('"')
        info = media_info_safe(path) if path else None
        if path and not info:
            st.error("파일을 읽을 수 없습니다.")
        if info:
            img = is_image(path)
            c1, c2, c3 = st.columns(3)
            s = c1.number_input("덮기 시작 (릴스 초)", 0.0, plan.view_length, 0.0, 0.1, format="%.2f", key=f"ov_s_{k}")
            max_len = 600.0 if img else max(0.1, info["duration"])
            length = c2.number_input("덮을 길이 (초)", 0.1, max_len, min(3.0, max_len), 0.1, key="ov_len")
            src_in = 0.0 if img else c3.number_input(f"파일에서 시작 (초, 전체 {info['duration']:.1f}초)", 0.0,
                                                      max(0.0, info["duration"] - 0.1), 0.0, 0.1, key="ov_in")
            if not img and src_in + length > info["duration"] + 0.05:
                st.caption("⚠️ 파일보다 길게 덮으면 파일이 끝난 뒤에는 본편 화면이 보입니다.")
            if st.button("화면 덮기 추가", type="primary"):
                oa, ob = plan.orig_of_view(s), plan.orig_of_view(min(plan.view_length, s + length))
                if ob - oa < 0.05:
                    st.warning("덮을 본편 구간이 없습니다 (끼워넣은 영상 위에는 덮지 않습니다).")
                else:
                    clip.setdefault("overlays", []).append(Overlay(path, round(oa, 3), round(ob, 3),
                                                                   round(src_in, 3)).to_dict())
                    changed()
        for i, ov in enumerate(overlays):
            segs = plan.overlay_segments(ov)
            where = ", ".join(f"{plan.view(a):.2f}~{plan.view(b):.2f}초" for a, b, _ in segs) or "(현재 구간 밖)"
            r1, r2 = st.columns([4, 1], vertical_alignment="center")
            r1.write(f"🟧 **{Path(ov.file).name}** — 릴스 {where}")
            if r2.button("삭제", key=f"ov_del_{i}_{ov.start}"):
                clip["overlays"].pop(i)
                changed()


def pick_into(key: str, kind: str):
    """파일 선택 창 → 입력칸(key)에 경로. 버튼 콜백용."""
    p = pick_file(kind)
    if p:
        S[key] = str(Path(p))


def place_ending_subs(clip: dict, k: str, length: float):
    """문구(한 줄 = 자막 하나)를 엔딩 길이에 글자 수 비율로 나눠 넣는다."""
    lines = [x.strip() for x in S.get(f"{k}_lines", "").splitlines() if x.strip()]
    total = sum(len(x.replace(" ", "")) for x in lines) or 1
    t, rows = 0.0, []
    for x in lines:
        d = length * len(x.replace(" ", "")) / total
        rows.append([round(t, 2), round(t + d, 2), x])
        t += d
    clip.setdefault("ending", {})["subs"] = rows
    save()
    S[f"{k}_ver"] = S.get(f"{k}_ver", 0) + 1
    S.pop("preview", None)


def _fast_ending(sel: str, start: float):
    """⏩ 빨리감기 엔딩: 릴스 끝 장면부터 원본 24초를 3초에 (8배), 영상 소리 30%."""
    clip = get_clip(sel)
    push_undo("빨리감기 엔딩 넣기", sel)
    old = Ending.from_dict(clip.get("ending"))
    clip["ending"] = Ending(enabled=True, mode="append", length=3.0, picture="fast", src_in=round(start, 3), ff_speed=8.0,
                            bg_volume=0.3, voice=old.voice, voice_volume=old.voice_volume, subs=old.subs).to_dict()
    # 입력칸 값을 직접 넣는다. 키만 지우면 브라우저가 기억하던 옛 값(엔딩 꺼짐 등)을 다시 보내 새 설정을 덮어쓴다.
    k = f"end_{sel}"
    S.update({f"{k}_on": True, f"{k}_mode": "append", f"{k}_pic": "fast", f"{k}_len": 3.0, f"{k}_bg": 30,
              f"{k}_ffsp": 8.0, f"{k}_ffin": float(round(start, 1))})
    S.pop("preview", None)
    save()
    undo_done()


def ending_panel(clip: dict, plan: Plan, sel: str) -> Ending:
    """엔딩 멘트: 릴스 뒤에 붙이거나 마지막 부분 위에. 영상 소리는 줄이고 내 목소리·엔딩 자막을 넣는다."""
    st.subheader("엔딩 멘트")
    end = Ending.from_dict(clip.get("ending"))
    k = f"end_{sel}"
    q1, q2 = st.columns([3, 2], vertical_alignment="center")
    q1.button("⏩ 빨리감기 엔딩 바로 넣기", key=f"{k}_ffquick", on_click=_fast_ending, args=(sel, plan.seg_e),
              help="릴스가 끝난 뒤 원본의 다음 장면을 8배 빠르게 3초 붙입니다. 아래에서 시작점·배속·길이를 고칠 수 있습니다.")
    if end.fast:
        q2.caption(f"⏩ 빨리감기 엔딩 사용 중 ({end.ff_speed:g}배, {end.length:g}초)")
    on = st.toggle("엔딩 멘트 넣기", end.enabled, key=f"{k}_on",
                   help="영상 소리는 줄이고, 내 목소리(녹음·파일)와 엔딩 자막을 넣습니다. 배속은 적용하지 않습니다.")
    if not on:
        if end.enabled:
            clip.setdefault("ending", {})["enabled"] = False
            save()
            S.pop("preview", None)
        return Ending()

    c1, c2, c3 = st.columns(3)
    mode = c1.radio("위치", ["append", "over"], index=["append", "over"].index(end.mode), key=f"{k}_mode",
                    format_func={"append": "릴스 뒤에 붙이기", "over": "릴스 마지막 부분 위에"}.get)
    S.setdefault(f"{k}_len", float(end.length))          # '목소리에 맞추기' 버튼이 바꿀 수 있게 값은 상태로만
    length = c2.number_input("엔딩 길이 (초)", 0.5, 60.0, step=0.5, format="%.1f", key=f"{k}_len")
    bg = c3.slider("엔딩 동안 영상 소리 (%)", 0, 100, int(round(end.bg_volume * 100)), 5, key=f"{k}_bg",
                   help="0 = 영상 소리 끄기, 100 = 그대로") / 100
    picture, file, src_in, ff_speed = end.picture, end.file, end.src_in, end.ff_speed
    if mode == "append":
        pics = ["continue", "fast", "freeze", "file"]
        picture = st.radio("엔딩 화면", pics, index=pics.index(end.picture) if end.picture in pics else 0,
                           horizontal=True, key=f"{k}_pic",
                           format_func={"continue": "원본 영상 이어서", "fast": "⏩ 원본 빨리감기",
                                        "freeze": "마지막 장면 멈춤", "file": "다른 영상·사진"}.get)
        if picture == "fast":
            dur = float((S.info or {}).get("duration") or 0)
            S.setdefault(f"{k}_ffsp", float(end.ff_speed))
            S.setdefault(f"{k}_ffin", float(end.src_in if end.picture == "fast" else plan.seg_e))
            g1, g2 = st.columns(2)
            ff_speed = g1.slider("빨리감기 배속", 2.0, 16.0, step=1.0, key=f"{k}_ffsp", format="%gx",
                                 help="원본 '엔딩 길이 × 배속'초를 엔딩 길이 동안 빠르게 보여줍니다.")
            src_in = g2.number_input("원본 어디서부터 (원본 초)", 0.0, max(0.0, dur - 0.5), step=1.0, format="%.1f",
                                     key=f"{k}_ffin")
            b1, b2 = st.columns(2)
            b1.button("릴스 끝 장면부터", key=f"{k}_ff_here", width="stretch",
                      on_click=lambda: S.update({f"{k}_ffin": float(plan.seg_e)}))
            b2.button("원본 맨 끝 (완성되는 장면)", key=f"{k}_ff_last", width="stretch",
                      on_click=lambda: S.update({f"{k}_ffin": round(max(0.0, dur - S[f"{k}_len"] * S[f"{k}_ffsp"] - 0.2), 1)}))
            need = length * ff_speed
            st.caption(f"원본 {short_time(src_in)} ~ {short_time(src_in + need)} ({need:.0f}초)를 {length:g}초에 "
                       f"{ff_speed:g}배로 보여줍니다. 소리는 '엔딩 동안 영상 소리'만큼 (빨라진 소리).")
            if src_in + need > dur + 0.05:
                st.warning(f"⚠️ 원본이 {src_in + need - dur:.1f}초 모자랍니다. 시작점을 앞당기거나 배속·길이를 줄이세요.")
        if picture == "file":
            S.setdefault(f"{k}_file", end.file)
            f1, f2 = st.columns([1, 4], vertical_alignment="bottom")
            f1.button("파일 선택…", key=f"{k}_fpick", on_click=pick_into, args=(f"{k}_file", "media"), width="stretch")
            file = f2.text_input("엔딩 화면 파일", key=f"{k}_file").strip().strip('"')
            finfo = media_info_safe(file) if file else None
            if file and not finfo:
                st.error("파일을 읽을 수 없습니다.")
            if finfo and not is_image(file):
                src_in = st.number_input(f"파일에서 시작 (초, 전체 {finfo['duration']:.1f}초)", 0.0,
                                         max(0.0, finfo["duration"] - 0.1), min(float(end.src_in), max(0.0, finfo["duration"] - 0.1)),
                                         0.1, key=f"{k}_in")
    else:
        st.caption(f"릴스 마지막 {min(length, plan.view_length):.1f}초 동안 영상 소리를 줄이고 목소리·자막을 얹습니다 (길이는 그대로).")

    # 내 목소리
    st.markdown("**내 목소리**")
    S.setdefault(f"{k}_voice", end.voice)
    v1, v2 = st.columns(2)
    rec = v1.audio_input("마이크로 녹음", key=f"{k}_rec", help="녹음이 끝나면 바로 엔딩 목소리로 쓰입니다.")
    if rec is not None:
        data = rec.getvalue()
        h = hashlib.md5(data).hexdigest()[:10]
        if S.get(f"{k}_rec_h") != h:                      # 새 녹음일 때만 (다른 파일을 고른 뒤 덮어쓰지 않게)
            path = pj.dir / "voice" / f"녹음_{h}.wav"
            path.parent.mkdir(parents=True, exist_ok=True)
            if not path.exists():
                path.write_bytes(data)
            S[f"{k}_rec_h"] = h
            S[f"{k}_voice"] = str(path)
    with v2:
        b1, b2 = st.columns(2)
        b1.button("목소리 파일 선택…", key=f"{k}_vpick", on_click=pick_into, args=(f"{k}_voice", "audio"), width="stretch")
        b2.button("목소리 빼기", key=f"{k}_vclear", on_click=lambda: S.update({f"{k}_voice": ""}), width="stretch")
        voice = st.text_input("목소리 파일", key=f"{k}_voice").strip().strip('"')
    vinfo = media_info_safe(voice) if voice else None
    if voice and not (vinfo and vinfo.get("has_audio")):
        st.error("목소리 파일을 읽을 수 없습니다.")
        voice = ""
    voice_volume = end.voice_volume
    if vinfo and voice:
        a1, a2, a3 = st.columns([2, 1, 1], vertical_alignment="center")
        a1.audio(voice)
        voice_volume = a2.slider("목소리 크기 (%)", 0, 200, int(round(end.voice_volume * 100)), 10, key=f"{k}_vv") / 100
        vd = round(vinfo["duration"] + 0.3, 1)
        a3.button(f"길이를 목소리에 맞추기 ({vd:.1f}초)", key=f"{k}_fit",
                  on_click=lambda: S.update({f"{k}_len": min(60.0, max(0.5, vd))}))
        if vinfo["duration"] > length + 0.05:
            st.caption(f"⚠️ 목소리({vinfo['duration']:.1f}초)가 엔딩보다 길어 뒷부분이 잘립니다.")

    # 엔딩 자막
    st.markdown("**엔딩 자막** (시간은 엔딩 시작 기준 초)")
    with st.expander("문구로 자동 채우기"):
        st.text_area("한 줄에 자막 하나", key=f"{k}_lines", placeholder="끝까지 봐주셔서 감사합니다\n팔로우하고 다음 편도 보세요!")
        st.button("엔딩 길이에 맞춰 자동 배치", key=f"{k}_place", on_click=place_ending_subs, args=(clip, k, length))
    rows = [{"시작": float(a), "끝": float(b), "자막": t} for a, b, t in end.subs]
    edited = st.data_editor(rows or [{"시작": 0.0, "끝": 3.0, "자막": ""}], hide_index=True, width="stretch",
                            num_rows="dynamic", key=f"{k}_subs_{S.get(f'{k}_ver', 0)}",
                            column_config={
                                "시작": st.column_config.NumberColumn(format="%.2f", step=0.1, min_value=0.0, width="small"),
                                "끝": st.column_config.NumberColumn(format="%.2f", step=0.1, min_value=0.0, width="small"),
                                "자막": st.column_config.TextColumn(width="large")})
    subs = [[r.get("시작"), r.get("끝"), (r.get("자막") or "").strip()] for r in edited]
    subs = [r for r in subs if r[2] and r[0] is not None and r[1] is not None]
    bad = [r for r in subs if r[1] <= r[0]]
    if bad:
        st.warning("끝 시간이 시작보다 뒤여야 합니다.")
        subs = [r for r in subs if r[1] > r[0]]

    new = Ending(enabled=True, mode=mode, length=round(length, 2), picture=picture, file=file, src_in=round(src_in, 3),
                 ff_speed=float(ff_speed), bg_volume=bg, voice=voice, voice_volume=voice_volume, subs=subs)
    if new.to_dict() != end.to_dict():
        subs_changed = new.subs != end.subs
        clip["ending"] = new.to_dict()
        save()
        S.pop("preview", None)
        if subs_changed:                                 # 표 편집 내용이 저장값이 되도록 표를 새로 그린다
            S[f"{k}_ver"] = S.get(f"{k}_ver", 0) + 1
            st.rerun()
    return new


def thumbnail_panel(clip: dict, plan: Plan, sel: str, opts: ExportOptions, seg_s: float, seg_e: float):
    """썸네일(커버): 영상 장면 또는 사진 + 큰 제목. `*강조*`, `|` 줄바꿈."""
    st.subheader("썸네일")
    th = Thumbnail.from_dict(clip.get("thumbnail"), current_style())
    sty = SubtitleStyle.from_dict(th.style)
    k = f"th_{sel}"
    left, right = st.columns([2, 1])
    with left:
        text = st.text_area("제목 문구", th.text, key=f"{k}_text", height=90,
                            placeholder="운동장을 *못 쓰는* 진짜 이유",
                            help="`|` 또는 엔터 = 줄바꿈, `*단어*` = 강조색")
        source = st.radio("배경", ["frame", "image"], index=["frame", "image"].index(th.source), horizontal=True,
                          key=f"{k}_src", format_func={"frame": "영상 장면", "image": "사진 파일"}.get)
        t, image = th.t, th.image
        if source == "frame":
            vl = max(0.1, plan.view_length)
            t = st.slider("장면 위치 (릴스 초)", 0.0, vl, min(float(th.t), vl), 0.1, key=f"{k}_t")
        else:
            S.setdefault(f"{k}_img", th.image)
            f1, f2 = st.columns([1, 4], vertical_alignment="bottom")
            f1.button("사진 선택…", key=f"{k}_ipick", on_click=pick_into, args=(f"{k}_img", "image"), width="stretch")
            image = f2.text_input("사진 경로", key=f"{k}_img").strip().strip('"')
        a, b = st.columns(2)
        fonts = cached_fonts(True)
        fmap = {f["name"]: f for f in fonts} | S.get("custom_fonts", {})
        if sty.font_name not in fmap:
            fmap[sty.font_name] = {"label": sty.font_name, "file": sty.font_file}
        names = list(fmap)
        font = a.selectbox("폰트", names, index=names.index(sty.font_name), format_func=lambda n: fmap[n]["label"],
                           key=f"{k}_font")
        size = a.slider("글자 크기 (px)", 60, 260, int(sty.size), key=f"{k}_size")
        max_chars = a.slider("한 줄 최대 글자 수", 4, 20, int(sty.max_chars), key=f"{k}_chars")
        position = a.slider("세로 위치 (화면 아래에서 %)", 0.0, 85.0, float(sty.position), 1.0, key=f"{k}_pos")
        c1, c2, c3 = b.columns(3)
        color = c1.color_picker("글자색", sty.color, key=f"{k}_color")
        highlight = c2.color_picker("강조색", th.highlight, key=f"{k}_hl", help="`*단어*`로 감싼 글자")
        ocolor = c3.color_picker("테두리색", sty.outline_color, key=f"{k}_ocolor")
        outline = b.slider("테두리 두께", 0.0, 20.0, float(sty.outline), 0.5, key=f"{k}_outline")
        bold = b.checkbox("굵게", sty.bold, key=f"{k}_bold")
        darken = b.slider("배경 어둡게", 0.0, 0.7, float(th.darken), 0.05, key=f"{k}_dark",
                          help="글자가 잘 보이도록 배경을 어둡게 합니다.")
    style = SubtitleStyle.from_dict({**sty.to_dict(), "font_name": font, "font_file": fmap[font].get("file"),
                                     "size": size, "max_chars": max_chars, "position": position, "color": color,
                                     "outline_color": ocolor, "outline": outline, "bold": bold, "box": False})
    new = Thumbnail(text=text.replace("\n", "|"), source=source, t=round(t, 2), image=image, highlight=highlight,
                    darken=darken, style=style.to_dict(), saved=th.saved)
    if new.to_dict() != th.to_dict():
        clip["thumbnail"] = new.to_dict()
        save()

    with right:
        o = ExportOptions(aspect=opts.aspect, fill=opts.fill, hdr_tonemap=opts.hdr_tonemap, brightness=opts.brightness,
                          contrast=opts.contrast, saturation=opts.saturation, zoom=opts.zoom, pan_x=opts.pan_x,
                          pan_y=opts.pan_y)
        o_prev = replace(o, width=540, height=960)            # 미리보기는 절반 해상도, 저장은 원래 크기
        src_t = plan.orig_of_view(new.t)
        key = hashlib.md5(json.dumps([pj.source_video, src_t, new.to_dict(), o.aspect, o.fill, o.hdr_tonemap,
                                      o.brightness, o.contrast, o.saturation, o.zoom, o.pan_x, o.pan_y],
                                     ensure_ascii=False).encode()).hexdigest()[:12]
        png = pj.cache_dir / "thumb_preview" / f"{key}.jpg"
        ok = source == "frame" or (image and Path(image).is_file())
        if ok and not png.exists():
            try:
                render_thumbnail(png, new, o_prev, Path(pj.source_video), src_t)
            except FFmpegError as e:
                show_ffmpeg_error(e)
        if ok and png.exists():
            st.image(str(png), caption="썸네일 미리보기", width=260)
        elif not ok:
            st.info("사진을 고르세요.")
        # 저장 이름 = 썸네일 제목 (영상·자막도 같은 이름 폴더에 저장됨)
        name = history.reel_name({**clip, "thumbnail": new.to_dict()}, seg_s, seg_e)
        mp4 = history.output_path(pj.dir, name, sel, seg_s, seg_e, own_files=[th.saved])
        out = history.thumbnail_path(mp4)
        st.caption(f"저장 이름: **{mp4.stem}**" + (" (같은 제목의 다른 릴스가 있어 번호를 붙임)" if mp4.stem != name else "")
                   + ("" if new.text.strip() else " — 제목을 쓰면 그 제목으로 저장됩니다"))
        if st.button("썸네일 저장", type="primary", width="stretch", disabled=not ok):
            try:
                render_thumbnail(out, new, o, Path(pj.source_video), src_t)
                old = th.saved
                clip.setdefault("thumbnail", new.to_dict())["saved"] = str(out)
                for x in clip.get("inserts") or []:     # 맨 앞에 넣은 썸네일도 새 파일로
                    if old and Path(x["file"]) == Path(old):
                        x["file"] = str(out)
                save()
                S.pop("preview", None)
                st.success(f"저장: {out.parent.name}/{out.name}")
            except FFmpegError as e:
                show_ffmpeg_error(e)
        if out.exists():
            st.download_button("썸네일 내려받기", out.read_bytes(), out.name, "image/jpeg", width="stretch",
                               key=f"{k}_dl_{out.stat().st_mtime}")
            ins = clip.get("inserts") or []
            at_front = any(Path(x["file"]) == out for x in ins)
            if at_front:
                if st.button("릴스 맨 앞에서 빼기", width="stretch"):
                    clip["inserts"] = [x for x in ins if Path(x["file"]) != out]
                    save()
                    S.pop("preview", None)
                    st.rerun()
            elif st.button("릴스 맨 앞에 넣기 (0.5초)", width="stretch",
                           help="피드에 보이는 첫 화면을 썸네일로. 썸네일을 다시 저장하면 같이 바뀝니다."):
                clip["inserts"] = [Insert(str(out), round(seg_s, 3), 0.5, 0.0, False).to_dict()] + ins
                save()
                S.pop("preview", None)
                st.rerun()


def copy_as_candidate(sel, seg_s, seg_e):
    """지금 구간·설정을 별도 후보로 복사해 선택한다 (같은 후보를 여러 구간에 쓰며 설정이 섞이지 않게)."""
    src = next((x for x in pj.highlights if x["id"] == sel), None) or pj.custom_clip
    new = json.loads(json.dumps(src))
    used = {x["id"] for x in pj.highlights}
    n = 1
    while f"c{n}" in used:
        n += 1
    title = (src.get("title") or "직접 지정") + f" ({short_time(seg_s)}~)"
    new.update(id=f"c{n}", title=title, start=round(seg_s, 3), end=round(seg_e, 3))
    for k in ("hook", "story", "reason"):
        new.setdefault(k, "")
    new.setdefault("score", 0)
    if (new.get("thumbnail") or {}).get("saved"):
        new["thumbnail"]["saved"] = ""                 # 썸네일 파일은 새로 저장 (이전 릴스 것을 덮지 않게)
        old = src["thumbnail"]["saved"]
        new["inserts"] = [x for x in new.get("inserts", []) if Path(x["file"]) != Path(old)]
    pj.highlights.append(new)
    save()
    S.selected_hl = new["id"]
    S.pop("preview", None)
    S.copy_msg = f"'{title}' 후보로 복사했습니다. 썸네일은 이 릴스용으로 다시 저장하세요."


# ── 자막 레이어: 줄마다 다른 모양 / 영상 내내 위에 떠 있는 문구 ──────────────

def _clip_of(sel: str) -> dict:
    return next((h for h in pj.highlights if h["id"] == sel), None) or pj.custom_clip


def _sub_layers(clip: dict) -> list[dict]:
    """자막 줄에 고를 수 있는 레이어 (기본 자막 제외)."""
    return [L for L in clip.get("layers") or [] if L.get("kind") == "subs"]


def _add_layer(sel: str, kind: str):
    clip = _clip_of(sel)
    layers = clip.setdefault("layers", [])
    base = current_style().to_dict()
    lid = uuid.uuid4().hex[:6]
    if kind == "subs":
        n = len(_sub_layers(clip)) + 1
        L = {"id": lid, "kind": "subs", "name": f"자막 레이어 {n}", "effect": "none", "enabled": True,
             "style": {**base, "color": "#FFE400", "size": round(base["size"] * 1.15)}}
    elif kind == "thumb":                               # 썸네일 제목을 영상 내내 화면 위쪽에
        th = Thumbnail.from_dict(clip.get("thumbnail"), current_style())
        st_ = {**th.style, "position": 72.0, "size": round(th.style.get("size", 130) * 0.75)}
        L = {"id": lid, "kind": "text", "name": "썸네일 제목", "text": th.text, "highlight": th.highlight,
             "start": None, "end": None, "effect": "none", "enabled": True, "style": st_}
    else:
        L = {"id": lid, "kind": "text", "name": "고정 문구", "text": "여기에 *문구*를 쓰세요", "highlight": "#FFE400",
             "start": None, "end": None, "effect": "none", "enabled": True,
             "style": {**base, "position": 72.0, "max_chars": 12, "max_lines": 4}}
    layers.append(L)
    S.ly_open = lid
    S.pop("preview", None)
    save()


def _save_layer_as_preset(sel: str, lid: str):
    L = next((x for x in _clip_of(sel).get("layers") or [] if x["id"] == lid), None)
    name = S.get(f"ly_{lid}_preset_name", "").strip()
    if L is None:
        return
    try:
        save_layer_preset(name, L)
    except (ValueError, OSError) as e:
        S.ly_msg = ("error", str(e))
        return
    S.ly_msg = ("ok", f"'{name}' 레이어를 저장했습니다. 다른 릴스에서 '💾 저장한 레이어'로 불러오세요.")


def _add_layer_from_preset(sel: str):
    name = S.get(f"ly_preset_pick_{sel}")
    p = load_layer_presets().get(name)
    if not p:
        return
    L = json.loads(json.dumps(p))                       # 저장본과 따로 고칠 수 있게 복사
    L["id"] = uuid.uuid4().hex[:6]
    L["style"] = dict(L.get("style") or {})
    fix_style_font(L["style"])                          # 다른 PC에서 저장한 폰트 파일 → 이 PC의 같은 폰트
    clip = _clip_of(sel)
    clip.setdefault("layers", []).append(L)
    S.ly_open = L["id"]
    S.pop("preview", None)
    save()
    S.ly_msg = ("ok", f"'{name}' 레이어를 넣었습니다.")


def _del_layer_preset(sel: str):
    name = S.get(f"ly_preset_pick_{sel}")
    delete_layer_preset(name)
    S.pop(f"ly_preset_pick_{sel}", None)
    S.ly_msg = ("ok", f"저장 목록에서 '{name}'을 지웠습니다.")


def _del_layer(sel: str, lid: str):
    clip = _clip_of(sel)
    clip["layers"] = [L for L in clip.get("layers") or [] if L["id"] != lid]
    clip["line_layers"] = {k: v for k, v in (clip.get("line_layers") or {}).items() if v != lid}   # 그 줄은 기본 자막으로
    for k in [k for k in S if isinstance(k, str) and k.startswith(f"ly_{lid}_")]:
        del S[k]
    S.pop("preview", None)
    save()


def _move_line_layer(old_s: float, new_s: float):
    """자막 시작 시간을 고치면 그 줄의 레이어 지정도 따라간다 (모든 릴스)."""
    old, new = line_key(old_s), line_key(new_s)
    if old == new:
        return
    for c in pj.highlights + [pj.custom_clip]:
        for name in LINE_MAPS:
            m = c.get(name) or {}
            if old in m:
                m[new] = m.pop(old)


LINE_MAPS = ("line_layers", "line_speakers", "line_styles", "line_spans")   # 자막 줄(시작 시간)마다 레이어·화자·모양·글자 꾸밈


def _carry_line_maps(old_all, new_all):
    """자막을 나누거나 합치면 새로 생긴 줄이 원래 줄의 레이어·화자를 이어받는다 (모든 릴스, 이미 정한 줄은 그대로)."""
    for c in pj.highlights + [pj.custom_clip]:
        for name in LINE_MAPS:
            m = c.get(name)
            if not m:
                continue
            for a, b, _ in new_all:
                k = line_key(a)
                if k in m:
                    continue
                src = next((x for x in old_all if x[0] - 1e-6 <= (a + b) / 2 <= x[1] + 1e-6 and line_key(x[0]) in m), None)
                if src:
                    m[k] = m[line_key(src[0])]


def layer_frame(o: ExportOptions, lid: str, sample: str, t: float) -> Path | None:
    """레이어 미리보기 한 장 (고정 문구 포함 최종 화면 구성)."""
    o = replace(o, width=540, height=960)
    key = hashlib.md5(json.dumps([pj.source_video, t, sample, lid, o.aspect, o.fill, o.hdr_tonemap, o.style.to_dict(),
                                  o.layers, o.main_effect, o.brightness, o.contrast, o.saturation, o.zoom, o.pan_x, o.pan_y],
                                 ensure_ascii=False).encode()).hexdigest()[:12]
    png = pj.cache_dir / "style_preview" / f"ly_{key}.png"
    if not png.exists():
        try:
            render_style_frame(Path(pj.source_video), t, sample, png, o, layer_id=lid)
        except FFmpegError as e:
            show_ffmpeg_error(e)
            return None
    return png


def layer_editor(sel: str, clip: dict, L: dict, o: ExportOptions, fmap: dict, sample: str, t: float):
    """레이어 하나의 설정. 위젯 값은 레이어(clip["layers"])에서 채우고, 바뀌면 저장."""
    lid, text_kind = L["id"], L.get("kind") == "text"
    k = lambda f: f"ly_{lid}_{f}"                       # noqa: E731
    stl = SubtitleStyle.from_dict(L.get("style")).to_dict()
    defaults = {"name": L.get("name", ""), "enabled": L.get("enabled", True), "effect": L.get("effect", "none"),
                "text": L.get("text", ""), "highlight": L.get("highlight", "#FFE400"),
                "whole": L.get("start") is None and L.get("end") is None,
                "start": float(L.get("start") or 0.0), "end": float(L.get("end") or 3.0),
                **{f"st_{f}": (float(v) if isinstance(v, float) else v) for f, v in stl.items()}}
    restore = S.pop(k("restore"), False)                 # 입력칸이 한꺼번에 비었던 경우 저장된 값으로 다시
    for f, v in defaults.items():
        if restore:
            S[k(f)] = v
        else:
            S.setdefault(k(f), v)
    S[k("st_size")] = int(min(260, max(30, S[k("st_size")])))   # 슬라이더 범위 밖 값(캡컷에서 가져온 문구 등)은 맞춘다
    if S[k("st_font_name")] not in fmap:
        fmap = {**fmap, S[k("st_font_name")]: {"label": S[k("st_font_name")], "file": stl.get("font_file")}}

    icon = "📌" if text_kind else "🅰️"
    with st.expander(f"{icon} {S[k('name')] or '이름 없음'}" + ("" if S[k("enabled")] else " (숨김)"),
                     expanded=S.get("ly_open") == lid):
        a, b, c = st.columns([2, 1, 1], vertical_alignment="bottom")
        a.text_input("레이어 이름", key=k("name"))
        b.checkbox("보이기", key=k("enabled"))
        c.button("🗑 삭제", key=k("del"), on_click=_del_layer, args=(sel, lid), width="stretch")
        left, right = st.columns([2, 1])
        with left:
            if text_kind:
                st.text_area("문구", key=k("text"), height=70,
                             help="`*단어*` = 강조색, `|` = 줄바꿈. 영상 위에 계속 떠 있습니다.")
                w1, w2 = st.columns(2)
                w1.color_picker(r"강조색 (\*단어\*)", key=k("highlight"))
                w2.checkbox("영상 처음부터 끝까지", key=k("whole"))
                if not S[k("whole")]:
                    t1, t2 = st.columns(2)
                    t1.number_input("시작 (완성 영상 초)", 0.0, None, step=0.1, format="%.1f", key=k("start"))
                    t2.number_input("끝 (완성 영상 초)", 0.0, None, step=0.1, format="%.1f", key=k("end"),
                                    help="미리보기·완성 영상에서 보이는 시간(배속 적용 후)입니다.")
            else:
                st.caption("아래 **자막 편집**에서 줄마다 이 레이어를 고르면 그 줄이 이 모양으로 나옵니다.")
            st.selectbox("효과", list(EFFECTS), format_func=EFFECTS.get, key=k("effect"))
            s1, s2 = st.columns(2)
            s1.selectbox("폰트", list(fmap), format_func=lambda n: fmap[n]["label"], key=k("st_font_name"))
            s1.slider("글자 크기 (px)", 30, 260, key=k("st_size"))
            s1.checkbox("굵게", key=k("st_bold"))
            q1, q2 = s1.columns(2)
            q1.color_picker("글자색", key=k("st_color"))
            q2.color_picker("테두리색", key=k("st_outline_color"), disabled=S[k("st_box")])
            s1.slider("테두리 두께", 0.0, 20.0, step=0.5, key=k("st_outline"), disabled=S[k("st_box")])
            s2.checkbox("배경 박스", key=k("st_box"))
            r1, r2 = s2.columns(2)
            r1.color_picker("박스 색", key=k("st_box_color"), disabled=not S[k("st_box")])
            r2.slider("박스 불투명도", 0.0, 1.0, step=0.05, key=k("st_box_opacity"), disabled=not S[k("st_box")])
            s2.radio("배경 모양", list(BOX_SHAPES), format_func=BOX_SHAPES.get, key=k("st_box_shape"), horizontal=True,
                     disabled=not S[k("st_box")])
            box_controls(s2, lambda f: k(f"st_{f}"))
            s2.button("🎞 테이프 자막바로", key=k("tape_btn"), on_click=_tape_style, args=(lambda f: k(f"st_{f}"),))
            s2.slider("세로 위치 (화면 아래에서 %)", 0.0, 95.0, step=1.0, key=k("st_position"),
                      help="70~85 = 화면 위쪽, 15~25 = 아래쪽 (릴스 버튼에 안 가리게)")
            s2.slider("좌우 여백 (%)", 0.0, 25.0, step=1.0, key=k("st_margin_x"))
            s2.slider("한 줄 최대 글자 수", 4, 30, key=k("st_max_chars"))
            s2.slider("최대 줄 수", 1, 6 if text_kind else 3, key=k("st_max_lines"))
            transform_controls(s2, lambda f: k(f"st_{f}"))
            S.setdefault(k("preset_name"), L.get("name", ""))
            p1, p2 = st.columns([3, 2], vertical_alignment="bottom")
            p1.text_input("저장 이름", key=k("preset_name"),
                          help="같은 이름이 있으면 덮어씁니다. 다른 릴스에서 '💾 저장한 레이어'로 그대로 불러옵니다")
            p2.button("💾 이 레이어 저장", key=k("save"), on_click=_save_layer_as_preset, args=(sel, lid),
                      width="stretch")
        new_style = {f: S[k(f"st_{f}")] for f in stl if f != "font_file"}
        new_style["font_file"] = fmap.get(new_style["font_name"], {}).get("file") or stl.get("font_file")
        new = {**L, "name": S[k("name")].strip(), "enabled": S[k("enabled")], "effect": S[k("effect")],
               "style": SubtitleStyle.from_dict(new_style).to_dict()}
        if text_kind:
            whole = S[k("whole")]
            new.update(text=S[k("text")], highlight=S[k("highlight")],
                       start=None if whole else float(S[k("start")]), end=None if whole else float(S[k("end")]))
        if new != L and style_wiped(new["style"], L.get("style")):
            S[k("restore")] = True                       # 저장하지 않고 다음 실행에서 저장된 값으로 되살린다
            flash("ly", "warn", f"'{L.get('name') or '레이어'}' 입력칸이 순간 비어 저장된 모양으로 되돌렸습니다 (바뀐 것 없음).")
            st.rerun()
        if new != L:
            L.clear()
            L.update(new)
            S.pop("preview", None)
            save()
        with right:
            png = layer_frame(replace(o, layers=clip.get("layers") or []), lid, sample, t)
            if png and png.exists():
                st.image(str(png), caption="이 레이어 미리보기 (고정 문구 포함 한 장면)", width=220)


def _get_fonts():
    """자막 템플릿 글꼴 받기 (static/fonts)."""
    bar = st.progress(0.0, "글꼴 받는 중…")
    r = fontpack.download(progress=lambda i, n, name: bar.progress(i / max(n, 1), f"글꼴 받는 중… {name}"))
    bar.empty()
    cached_fonts.clear()
    if r["failed"]:
        flash("tpl", "warn", "받지 못한 글꼴: " + ", ".join(r["failed"]) + " — 인터넷 연결을 확인하고 다시 눌러 주세요.")
    else:
        flash("tpl", "ok", f"글꼴 {len(r['ok'])}개를 받았습니다.")


def apply_sub_template(sel: str, tid: str):
    """템플릿 → 메인 = 기본 자막 스타일(이 원본의 모든 릴스), 인트로·포인트 = 이 릴스의 레이어."""
    pack = sub_templates.load()
    if tid not in (pack.get("templates") or {}):
        return
    clip = _clip_of(sel)
    push_undo(f"템플릿 {tid} 넣기", sel)
    fonts = {f["name"]: f for f in cached_fonts(False)}
    had = any(L.get("template") for L in clip.get("layers") or [])
    if not had:                                          # 템플릿 빼기로 되돌릴 기본 자막 스타일
        clip["template_prev_style"] = dict(pj.subtitle_style or current_style().to_dict())
    title = ((clip.get("thumbnail") or {}).get("text") or "").strip()
    main, intro, point = sub_templates.template_layers(pack, tid, fonts, clip.get("template_prev_style") or {},
                                                       clip.get("layers") or [], title)
    for L in (intro, point):
        if L["id"]:
            S[f"ly_{L['id']}_restore"] = True             # 같은 레이어를 새 모양으로 → 입력칸을 새 값으로
        else:
            L["id"] = uuid.uuid4().hex[:6]
    clip["layers"] = [L for L in clip.get("layers") or [] if not L.get("template")] + [intro, point]
    clip["template"] = tid
    eff = pack["templates"][tid]["main"].get("effect")
    if eff:                                              # 메인 자막 효과도 템플릿대로
        clip["main_effect"] = eff
        S[f"ly_main_effect_{sel}"] = eff
    pj.subtitle_style = main
    S.sty_restore = True
    S.ly_open = intro["id"]
    S.pop("preview", None)
    save()
    undo_done()
    subs = sub_templates.substituted(pack, tid, fonts)
    msg = (f"템플릿 {tid} '{pack['templates'][tid].get('name', '')}'을 넣었습니다. 메인 = 기본 자막, 📌 인트로 = 위쪽 고정 문구, "
           "🅰️ 포인트 = 자막 편집에서 줄마다 '이 자막의 레이어'로 고르세요.")
    if subs:
        msg += " 대신 쓴 글꼴: " + ", ".join(f"{a} → {b}" for a, b in subs) + " (원래 글꼴을 설치하면 다시 넣을 때 그것을 씁니다)."
    flash("tpl", "ok", msg)


def remove_sub_template(sel: str):
    clip = _clip_of(sel)
    push_undo("템플릿 빼기", sel)
    clip["layers"] = [L for L in clip.get("layers") or [] if not L.get("template")]
    prev = clip.pop("template_prev_style", None)
    clip.pop("template", None)
    if prev:
        pj.subtitle_style = prev
        S.sty_restore = True
    S.pop("preview", None)
    save()
    undo_done()
    flash("tpl", "ok", "템플릿을 뺐습니다 (인트로·포인트 레이어를 지우고 기본 자막 스타일을 넣기 전으로).")


def _save_current_as_template(sel: str):
    """지금 릴스의 모양(기본 자막 + 인트로·포인트 레이어)을 새 템플릿으로 저장."""
    clip = _clip_of(sel)
    name = S.get(f"tpl_new_name_{sel}", "").strip()
    entry = sub_templates.from_current(name, pj.subtitle_style or current_style().to_dict(), clip.get("layers") or [],
                                       clip.get("main_effect", "none"))
    pack, tid = sub_templates.add(sub_templates.load() or {"title": "자막 템플릿"}, entry)
    try:
        path = sub_templates.save(pack)
    except OSError as e:
        flash("tpl", "error", f"템플릿 파일을 저장하지 못했습니다: {e}")
        return
    S[f"tpl_pick_{sel}"], S[f"tpl_new_name_{sel}"] = tid, ""
    flash("tpl", "ok", f"지금 모양을 템플릿 {tid} '{entry['name']}'로 저장했습니다 ({path.name}).")


def _delete_template(sel: str, tid: str):
    pack = sub_templates.load()
    if tid not in (pack.get("templates") or {}):
        return
    name = pack["templates"][tid].get("name", "")
    sub_templates.save(sub_templates.remove(pack, tid))
    S.pop(f"tpl_pick_{sel}", None)
    flash("tpl", "ok", f"템플릿 {tid} '{name}'를 지웠습니다 (이미 넣은 릴스의 모양은 그대로).")


def _import_templates(sel: str, up):
    try:
        incoming = json.loads(up.getvalue().decode("utf-8-sig"))
        pack, n = sub_templates.merge(sub_templates.load(), incoming)
        path = sub_templates.save(pack)
    except (ValueError, UnicodeDecodeError, OSError) as e:
        flash("tpl", "error", f"템플릿 파일을 가져오지 못했습니다: {e}")
        return
    cached_fonts.clear()
    flash("tpl", "ok", f"템플릿 {n}개를 가져왔습니다 ({path.name}). 새 글꼴이 있으면 '⬇️ 템플릿 글꼴 받기'를 누르세요.")


def template_panel(sel: str, clip: dict):
    """자막 템플릿 (작업 폴더의 subtitle_templates.json): 인트로 / 메인 / 포인트를 한 번에 넣기, 지금 모양을 템플릿으로 저장,
    다른 템플릿 파일 가져오기."""
    pack = sub_templates.load()
    T = pack.get("templates") or {}
    title = pack.get("title") or "자막 템플릿"
    with st.expander(f"🎨 {title} (인트로 · 메인 · 포인트 한 번에)", expanded=bool(T) and not clip.get("template")):
        if T and fontpack.missing(pack=pack):
            st.info("템플릿 글꼴 중 아직 받지 않은 것이 있습니다. 받으면 이 프로그램 안에서만 씁니다 (윈도우에 설치하지 않음).")
            if st.button("⬇️ 템플릿 글꼴 받기", key=f"tpl_fonts_{sel}"):
                _get_fonts()
                st.rerun()
        pk = f"tpl_pick_{sel}"
        if T:
            if S.get(pk) not in T:
                S[pk] = clip.get("template") if clip.get("template") in T else next(iter(T))
            no_install = set(pack.get("no_install") or [])
            a, b, c = st.columns([3, 1, 1], vertical_alignment="bottom")
            a.selectbox("템플릿", list(T), key=pk, format_func=lambda i: f"{i} · {T[i].get('name', '')}"
                        + (" (설치 없이 캡컷에서도 됨)" if i in no_install else ""))
            tid = S[pk]
            b.button("넣기", key=f"tpl_apply_{sel}", type="primary", width="stretch", on_click=apply_sub_template,
                     args=(sel, tid), help="기본 자막 스타일을 '메인'으로 바꾸고, 이 릴스에 인트로·포인트 레이어를 넣습니다. "
                                          "다른 템플릿을 넣으면 인트로 문구와 줄마다 고른 포인트는 그대로 두고 모양만 바뀝니다.")
            c.button("템플릿 빼기", key=f"tpl_remove_{sel}", width="stretch", on_click=remove_sub_template, args=(sel,),
                     disabled=not clip.get("template"))
            t = T[tid]
            if t.get("desc"):
                st.caption(t["desc"])
            fonts = {f["name"]: f for f in cached_fonts(False)}
            manual = sub_templates.manual_missing(pack, tid, fonts)
            if manual:
                st.warning("이 템플릿의 글꼴 중 **직접 받아야 하는 것**이 있습니다: "
                           + ", ".join(f"[{label}]({url})" for label, url in manual)
                           + " — 받은 글꼴을 더블클릭해 **설치**하고 프로그램을 다시 켠 뒤 템플릿을 다시 넣으세요. "
                             "그 전에는 비슷한 글꼴로 대신합니다.")
            for r, label in sub_templates.ROLES.items():
                x = t[r]
                used = sub_templates.resolve_font(pack, x["font"], fonts)
                font = x["font"] + (f" → {used} (대신)" if used != sub_templates.font_name(pack, x["font"]) else "")
                look = f"배경 {x['box']}" if x.get("box") else (f"획 {x['stroke']}" if x.get("stroke") else "획 없음")
                look += f" · 그림자 {x['shadow']}%" if x.get("shadow") else ""
                look += f" · {EFFECTS.get(x['effect'], x['effect'])}" if x.get("effect") else ""
                st.markdown(f"<span style='display:inline-block;width:14px;height:14px;border-radius:3px;"
                            f"vertical-align:middle;background:{x['color']};border:1px solid #888'></span> **{label}** — "
                            f"{font} · 캡컷 크기 {x['size']} · {look}", unsafe_allow_html=True)
            st.caption("크기는 캡컷 숫자를 이 프로그램 크기로 바꾼 값이고, 넣은 뒤 레이어·자막 스타일에서 고칠 수 있습니다.")
        else:
            st.caption("아직 템플릿이 없습니다. 지금 모양을 저장하거나 템플릿 파일(.json)을 가져오세요.")
        st.markdown("**템플릿 만들기 · 가져오기**")
        n1, n2 = st.columns([3, 2], vertical_alignment="bottom")
        n1.text_input("새 템플릿 이름", key=f"tpl_new_name_{sel}", placeholder="예: 내 정보형 자막",
                      help="지금 기본 자막 스타일(메인) + 인트로 레이어(고정 문구) + 포인트 레이어(자막 스타일 레이어)의 "
                           "글꼴·크기·색·테두리·박스·그림자·위치·효과를 템플릿으로 저장합니다.")
        n2.button("💾 지금 모양을 템플릿으로 저장", key=f"tpl_save_{sel}", width="stretch",
                  on_click=_save_current_as_template, args=(sel,))
        i1, i2 = st.columns([3, 2], vertical_alignment="bottom")
        up = i1.file_uploader("템플릿 파일 가져오기 (.json)", type=["json"], key=f"tpl_upload_{sel}",
                              help="다른 PC·다른 사람이 만든 자막 템플릿 파일을 지금 템플릿에 더합니다 (같은 번호는 새 번호로).")
        if up is not None and S.get(f"tpl_uploaded_{sel}") != up.file_id:
            S[f"tpl_uploaded_{sel}"] = up.file_id
            _import_templates(sel, up)
            st.rerun()
        if T:
            i2.button(f"🗑 템플릿 {S[pk]} 지우기", key=f"tpl_del_{sel}", width="stretch",
                      on_click=_delete_template, args=(sel, S[pk]),
                      help="템플릿 목록에서만 지웁니다. 이미 넣은 릴스의 모양은 그대로입니다.")
        path = sub_templates.template_file()
        if path:
            st.caption(f"템플릿 파일: `{path}` (git에 올리지 않음)")
        show_flash("tpl")


def layers_panel(sel: str, clip: dict, o: ExportOptions, seg_s: float, seg_e: float, in_seg):
    """자막 레이어 목록·추가. o: 지금 영상 옵션(기본 자막 스타일 포함)."""
    st.subheader("자막 레이어")
    st.caption("기본 자막 말고도 **모양이 다른 자막 레이어**를 만들어 자막 줄마다 고르거나(아래 자막 편집), "
               "**영상 내내 떠 있는 문구**(예: 썸네일 제목을 화면 위쪽에)를 넣을 수 있습니다. "
               "레이어마다 폰트·크기·색·위치·효과를 따로 정합니다. 이 릴스에만 적용됩니다.")
    template_panel(sel, clip)
    me_key = f"ly_main_effect_{sel}"
    S.setdefault(me_key, clip.get("main_effect", "none"))
    m1, m2, m3, m4 = st.columns(4, vertical_alignment="bottom")
    me = m1.selectbox("기본 자막 효과", list(EFFECTS), format_func=EFFECTS.get, key=me_key,
                      help="기본 자막의 모양은 위 '자막 스타일'에서 정합니다.")
    if me != clip.get("main_effect", "none"):
        clip["main_effect"] = me
        S.pop("preview", None)
        save()
    m2.button("➕ 자막 스타일 레이어", on_click=_add_layer, args=(sel, "subs"), width="stretch",
              help="강조용 큰 글씨 등. 자막 편집에서 줄마다 고릅니다.")
    m3.button("➕ 고정 문구", on_click=_add_layer, args=(sel, "text"), width="stretch",
              help="정한 시간(기본: 영상 내내) 동안 화면에 떠 있는 문구")
    has_title = bool(((clip.get("thumbnail") or {}).get("text") or "").strip())
    m4.button("📌 썸네일 제목을 위에 고정", on_click=_add_layer, args=(sel, "thumb"), width="stretch",
              disabled=not has_title, help="아래 '썸네일'의 제목 문구·강조색·폰트로 영상 내내 화면 위쪽에 띄웁니다"
              if has_title else "아래 '썸네일'에서 제목 문구를 먼저 쓰세요")
    presets = load_layer_presets()
    if presets:                                         # 전에 저장한 레이어(고정 문구 등)를 그대로 다시 쓰기
        icon = lambda n: ("📌 " if presets[n].get("kind") == "text" else "🅰️ ") + n   # noqa: E731
        r1, r2, r3 = st.columns([3, 1, 1], vertical_alignment="bottom")
        r1.selectbox(f"💾 저장한 레이어 ({len(presets)}개)", list(presets), format_func=icon,
                     key=f"ly_preset_pick_{sel}",
                     help="다른 릴스·다른 PC(클라우드)에서 저장한 레이어도 여기 나옵니다")
        r2.button("➕ 이 레이어 추가", on_click=_add_layer_from_preset, args=(sel,), width="stretch")
        r3.button("🗑 저장 삭제", on_click=_del_layer_preset, args=(sel,), width="stretch",
                  help="저장 목록에서만 지웁니다. 이미 넣은 레이어는 그대로 있습니다")
    show_flash("ly")
    layers = clip.get("layers") or []
    if not layers:
        return
    with st.spinner("설치된 폰트를 읽는 중…"):
        fonts = cached_fonts(True)
    fmap = {f["name"]: f for f in fonts} | S.get("custom_fonts", {})
    sample = in_seg[0][2] if in_seg else "자막 미리보기 문구입니다"
    t = (in_seg[0][0] + in_seg[0][1]) / 2 if in_seg else seg_s + 0.5
    for L in list(layers):
        layer_editor(sel, clip, L, o, fmap, sample, t)


# ── 밝기·색 보정 (원본마다, project.grade) ─────────────────────────────

GRADE_FIELDS = {"brightness": "밝기", "contrast": "대비", "saturation": "채도"}
FRAME_DEFAULTS = {"zoom": 100.0, "pan_x": 0.0, "pan_y": 0.0}

# 밝기·화면 슬라이더는 Streamlit 입력칸 상태(key)에 기대지 않고, 저장된 값(project.grade·frame)을 매번 value로 넘겨 그린다.
# key를 쓰면 다시 그리는 도중 브라우저가 칸을 놓쳤을 때 칸이 최솟값(-50·-100)으로 새로 만들어지고, 그 값이 저장됐다
# (11-20 '인사 열심히 했다가 혼난 친구'가 밝기·대비·채도 -50, 위치 -100으로 까맣게 나온 오류). value로 그리면 놓쳐도 저장값으로 돌아온다.


def saved_grade() -> dict:
    return {f: float((pj.grade or {}).get(f, 0.0)) for f in GRADE_FIELDS}


def saved_frame() -> dict:
    return {f: float((pj.frame or {}).get(f, v)) for f, v in FRAME_DEFAULTS.items()}


def _save_look(grade: dict | None = None, frame: dict | None = None):
    p = project()
    if grade is not None:
        p.grade = {f: float(grade.get(f, 0.0)) for f in GRADE_FIELDS}
    if frame is not None:
        p.frame = {f: float(frame.get(f, v)) for f, v in FRAME_DEFAULTS.items()}
    save()
    S.pop("preview", None)


def _grade_set(values: dict, msg: str | None = None):
    _save_look(grade=values)
    if msg:
        flash("grade", "ok", msg)


def _grade_auto(seg_s: float, seg_e: float, hdr_mode: str):
    times = [seg_s + (seg_e - seg_s) * q for q in (0.15, 0.4, 0.65, 0.9)]
    y = measure_brightness(Path(pj.source_video), times, ExportOptions(hdr_tonemap=hdr_mode, **saved_frame()))
    if y is None:
        flash("grade", "error", "장면 밝기를 재지 못했습니다.")
        return
    v = auto_brightness(y)
    _grade_set({**saved_grade(), "brightness": v}, f"이 구간 평균 밝기 {y:.0f} → 목표 {AUTO_TARGET:.0f}에 맞춰 밝기를 {v:+.0f}로 했습니다. "
                                                  "미리보기로 확인하세요.")


def _look_sliders(where, specs: list[tuple], cur: dict) -> dict:
    """저장된 값으로 슬라이더를 그리고, 바뀐 값을 돌려준다. specs: [(필드, 라벨, 최소, 최대, help)]."""
    out = {}
    for f, label, lo, hi, help_ in specs:
        out[f] = float(where.slider(label, lo, hi, value=min(hi, max(lo, cur[f])), step=1.0, help=help_))
    return out


def hdr_sibling() -> Path | None:
    """지금 원본이 일반(SDR) 영상인데, 같은 폴더에 길이가 같은 HDR 원본이 있으면 그 파일 (변환된 사본을 불러온 경우)."""
    key = f"hdr_sibling_{pj.name}"
    if key not in S:
        S[key] = None
        src = Path(pj.source_video)
        if not ffmpeg_utils.is_hdr(S.info) and src.parent.is_dir():
            for f in sorted(src.parent.iterdir())[:40]:
                if f == src or f.suffix.lower() not in (".mp4", ".mov", ".mkv", ".m4v"):
                    continue
                i = media_info_safe(str(f))
                if i and ffmpeg_utils.is_hdr(i) and abs((i.get("duration") or 0) - duration) < 1.0:
                    S[key] = str(f)
                    break
    return Path(S[key]) if S.get(key) else None


# ── 화면 크기·위치 (원본마다, project.frame) ───────────────────────────

def frame_panel(seg_s: float, seg_e: float, aspect: str, fill: str, hdr_mode: str) -> dict:
    """🔍 화면 크기·위치: 원본을 확대하고 보여줄 곳을 옮긴다 (원본 영상에만, 자막·끼워넣은 파일은 그대로)."""
    cur = saved_frame()
    changed = cur != FRAME_DEFAULTS
    label = f" — 확대 {cur['zoom']:g}%" + (" · 위치 옮김" if cur["pan_x"] or cur["pan_y"] else "") if changed else ""
    with st.expander("🔍 화면 크기·위치" + label, expanded=changed):
        st.caption("원본 영상을 확대하고, 남는 부분 안에서 보여줄 곳을 옮깁니다 (사람을 크게 보이게 할 때). 이 영상의 모든 릴스에 같이 쓰이고 "
                   "미리보기·썸네일·내보내기·캡컷 프로젝트에 모두 반영됩니다. 확대할수록 화질은 조금 떨어집니다 (4K 원본은 150%까지 무난).")
        left, right = st.columns([2, 1])
        vals = _look_sliders(left, [
            ("zoom", "확대 (%)", 100.0, 250.0, None),
            ("pan_x", "좌우 위치 (← 왼쪽 · 오른쪽 →)", -100.0, 100.0,
             "확대하거나 가로 영상을 9:16으로 자를 때 남는 부분 안에서 움직입니다. 0 = 가운데."),
            ("pan_y", "위아래 위치 (↑ 위 · 아래 ↓)", -100.0, 100.0, None)], cur)
        if vals != cur:
            _save_look(frame=vals)
        left.button("처음대로 (확대 없음)", key="frame_reset", disabled=vals == FRAME_DEFAULTS,
                    on_click=_save_look, kwargs={"frame": dict(FRAME_DEFAULTS)})
        t = round(seg_s + min(3.0, (seg_e - seg_s) / 2), 2)
        o = ExportOptions(aspect=aspect, fill=fill, hdr_tonemap=hdr_mode, width=540, height=960, **saved_grade(), **vals)
        key = hashlib.md5(json.dumps([pj.source_video, t, aspect, fill, hdr_mode, saved_grade(), vals]).encode()).hexdigest()[:12]
        png = pj.cache_dir / "style_preview" / f"frame_{key}.png"
        try:
            if not png.exists():
                with st.spinner("화면 그리는 중…"):
                    render_style_frame(Path(pj.source_video), t, "", png, o, with_texts=False)
            right.image(str(png), caption=f"릴스 화면 ({short_time(t)})", width="stretch")
        except FFmpegError as err:
            show_ffmpeg_error(err)
    return vals


def grade_panel(seg_s: float, seg_e: float) -> dict:
    """🎨 밝기·색 보정. 원본 영상에만 걸리고 자막·끼워넣기 파일은 그대로. 값은 이 원본(프로젝트)에 저장."""
    sib = hdr_sibling()
    if sib:
        st.warning(f"⚠️ 지금 영상(`{Path(pj.source_video).name}`)은 HDR이 아닌 **변환된 사본**으로 보입니다. 같은 폴더의 "
                   f"**`{sib.name}`**가 같은 길이의 휴대폰 HDR 원본입니다 — 그 파일을 불러오면 HDR 색 변환이 적용돼 더 밝고 선명하게 "
                   "나옵니다. (자막·컷은 원본 기준이라 길이가 같으면 그대로 쓸 수 있습니다.) 사본을 계속 쓰려면 아래 🎨에서 밝기를 올리세요.")
    cur = saved_grade()
    changed = [f"{GRADE_FIELDS[f]} {v:+.0f}" for f, v in cur.items() if v]
    with st.expander("🎨 밝기·색 보정" + (f" — {', '.join(changed)}" if changed else ""), expanded=bool(changed or sib)):
        st.caption("원본 영상에만 적용됩니다 (자막·끼워넣은 파일은 그대로). 이 영상의 모든 릴스에 같이 쓰이고, "
                   "미리보기·자막 모양 미리보기·썸네일·내보내기에 모두 반영됩니다. 캡컷 프로젝트에는 들어가지 않습니다.")
        g = st.columns(3)
        vals = {}
        for col, (f, help_) in zip(g, [("brightness", "중간 밝기를 올리고 내립니다. 검은 곳·흰 곳은 덜 바뀌어 화면이 뿌옇게 뜨지 않습니다."),
                                       ("contrast", None), ("saturation", "+ = 색이 진하게, - = 흐리게")]):
            vals |= _look_sliders(col, [(f, GRADE_FIELDS[f], -50.0, 50.0, help_)], cur)
        if vals != cur:
            _save_look(grade=vals)
        b1, b2 = st.columns(2)
        b1.button("✨ 밝기 자동으로 맞추기", key="grade_auto", width="stretch", on_click=_grade_auto,
                  args=(seg_s, seg_e, S.get("opt_hdr", "mobius")),
                  help=f"이 구간 몇 장면의 평균 밝기를 재서 목표({AUTO_TARGET:.0f})에 맞춥니다.")
        b2.button("보정 없애기", key="grade_reset", width="stretch", disabled=not any(vals.values()),
                  on_click=_grade_set, args=({}, "밝기·색 보정을 없앴습니다."))
        show_flash("grade")
    return vals


def clip_status(sel: str, clip: dict):
    """이 릴스가 지금 어떤 상태인지 한 줄로 (컷 방식·배속·화자·엔딩…), 뜻대로 안 나올 설정은 경고로. 되돌리기도 여기서."""
    bits = clipstate.summary(clip, bool(pj.cuts), with_cut=True)
    with st.container():                                # 늘었다 줄었다 하는 알림은 한 칸 안에 (아래 타임라인 자리가 그대로 → 새로 그려지지 않음)
        a, b = st.columns([3, 2], vertical_alignment="center")
        a.caption("**이 릴스 상태** — " + " · ".join(bits))
        undo_button(b, f"undo_top_{sel}")
        for msg in clipstate.problems(clip, duration):
            st.warning("⚠️ " + msg)
        show_flash("undo")


# ── 🎬 타임라인 편집 화면 (components/timeline) ─────────────────────────
# 위: 프로그램 모니터(컷을 건너뛰며 재생, 자막을 겹쳐 그림) + 속성 칸, 아래: V1 영상·A1 소리·S1 자막·T1 문구·V2 덮기 트랙.
# 끌어서 고친 결과는 이벤트로 돌아온다 → S.tl_pending에 두고 다시 실행 → 다음 실행 맨 앞(입력칸을 그리기 전)에서 적용한다.

_timeline = components.declare_component("reel_timeline", path=str(ROOT / "components" / "timeline"))
PROXY_DIR = ROOT / "static" / "proxy"


def _same_sub(x, o) -> bool:
    return abs(float(x[0]) - float(o[0])) < 0.002 and abs(float(x[1]) - float(o[1])) < 0.002 and x[2] == o[2]


def _find_sub(allsubs, i, orig):
    if orig is None:
        return None
    if isinstance(i, int) and 0 <= i < len(allsubs) and _same_sub(allsubs[i], orig):
        return i
    return next((k for k, x in enumerate(allsubs) if _same_sub(x, orig)), None)


TL_LABELS = {"sub_update": "자막 고치기", "subs_times": "자막 경계 옮기기", "sub_split": "자막 나누기", "sub_delete": "자막 삭제", "sub_add": "자막 추가",
             "sub_merge": "자막 합치기", "sub_speaker": "자막 화자 바꾸기", "sub_layer": "자막 모양 바꾸기",
             "sub_style": "이 자막만 모양 바꾸기", "sub_style_push": "트랙 스타일에 반영", "sub_style_layer": "새 자막 스타일 레이어",
             "sub_span": "글자 꾸미기", "sub_span_del": "글자 꾸밈 지우기",
             "keeps": "영상 조각 다듬기", "seg": "구간 시작·끝 바꾸기"}


def _set_seg(sel: str, clip: dict, a: float, b: float):
    clip["start"], clip["end"] = round(a, 3), round(b, 3)
    S[f"s_{sel}"], S[f"e_{sel}"] = float(clip["start"]), float(clip["end"])   # 입력칸도 같이 (그리기 전이라 넣을 수 있다)


def _line_span_event(clip: dict, op: str, k: str, text: str, ev: dict):
    """자막 한 줄 안의 글자 일부 꾸미기 (글자를 골라 색·글꼴 바꾸기). 같은 글자를 다시 꾸미면 덮어쓴다."""
    m = clip.setdefault("line_spans", {})
    items = list(m.get(k) or [])
    if op == "sub_span_del":
        j = int(ev.get("j", -1))
        if 0 <= j < len(items):
            items.pop(j)
    else:
        t, n = str(ev.get("t") or ""), int(ev.get("n") or 0)
        if not t.strip() or spans.find(text, t, n) < 0:
            return
        style = spans.clean_style(ev.get("style"))
        if "font_name" in style:                         # 글꼴 이름 → 이 PC의 글꼴 파일
            f = next((x for x in cached_fonts(False) if x["name"] == style["font_name"]), None)
            style["font_file"] = f["file"] if f else None
        old = next((x for x in items if x.get("t") == t and int(x.get("n") or 0) == n), None)
        if old:
            old["style"] = {**(old.get("style") or {}), **style}
        else:
            a = spans.find(text, t, n)                   # 겹치는 꾸밈은 지우고 새로
            items = [x for x in items if not (spans.find(text, x.get("t", ""), int(x.get("n") or 0)) < a + len(t)
                                              and spans.find(text, x.get("t", ""), int(x.get("n") or 0))
                                              + len(x.get("t", "")) > a)]
            items.append({"t": t, "n": n, "style": style})
    if items:
        m[k] = items
    else:
        m.pop(k, None)


def _line_style_event(sel: str, clip: dict, op: str, k: str, style: dict | None):
    """자막 한 줄의 모양: 이 줄만 바꾸기 / 트랙 스타일에 반영 / 새 자막 스타일 레이어로."""
    m = clip.setdefault("line_styles", {})
    if op == "sub_style":
        if style is None:                                # 트랙 스타일로 되돌리기
            m.pop(k, None)
            return
        cur = {**(m.get(k) or {}), **clean_override(style)}
        if "font_name" in style:                         # 글꼴 이름 → 이 PC의 글꼴 파일
            f = next((x for x in cached_fonts(False) if x["name"] == style["font_name"]), None)
            cur["font_file"] = f["file"] if f else None
        m[k] = cur
        return
    ov = clean_override(m.get(k))
    if not ov:
        return
    lid = (clip.get("line_layers") or {}).get(k)
    L = next((x for x in clip.get("layers") or [] if x["id"] == lid and x.get("kind") == "subs"), None) if lid else None
    eff = ov.pop("effect", None)
    if op == "sub_style_push":                            # 이 줄의 모양을 트랙 스타일(레이어 또는 기본 자막)에 반영
        if L:
            L["style"] = {**(L.get("style") or {}), **ov}
            if eff:
                L["effect"] = eff
            S[f"ly_{L['id']}_restore"] = True
        else:
            pj.subtitle_style = {**(pj.subtitle_style or {}), **ov}
            S.sty_restore = True
            if eff:
                clip["main_effect"] = eff
                S[f"ly_main_effect_{sel}"] = eff
        same = clean_override(m.get(k))                  # 같은 트랙에서 똑같이 바꾼 줄들도 이제 트랙 스타일 그대로
        for kk in [kk for kk, v in m.items() if clean_override(v) == same
                   and (clip.get("line_layers") or {}).get(kk) == lid]:
            m.pop(kk, None)
        return
    base = dict(L.get("style") or {}) if L else dict(pj.subtitle_style or {})
    n = len(_sub_layers(clip)) + 1
    new = {"id": uuid.uuid4().hex[:6], "kind": "subs", "name": f"자막 스타일 {n}", "enabled": True,
           "effect": eff or (L.get("effect", "none") if L else clip.get("main_effect", "none")), "style": {**base, **ov}}
    clip.setdefault("layers", []).append(new)
    clip.setdefault("line_layers", {})[k] = new["id"]
    m.pop(k, None)


def apply_timeline_event(sel: str, clip: dict, ev: dict):
    """타임라인에서 온 편집 하나를 적용한다 (되돌리기에 쌓는다). 입력칸을 그리기 전에 부른다."""
    op = ev.get("op")
    if op == "undo":
        undo_last()
        return
    if op not in TL_LABELS:
        return
    allsubs = sorted(active_subs(), key=lambda x: (x[0], x[1]))
    push_undo(TL_LABELS[op], sel)
    if op in ("keeps", "seg"):
        seg_s, seg_e = float(clip.get("start", 0.0)), float(clip.get("end", 0.0))
        lo, hi = 0.0, duration                          # 화면이 이미 프록시 범위로 막아 준다 — 여기선 영상 길이만 지킨다
        if op == "keeps":
            keeps = tlv.sanitize_keeps(ev.get("keeps"), lo, hi)
        else:
            a, b = max(0.0, float(ev["s"])), min(duration, float(ev["e"]))
            if b - a < 0.5:
                S.undo_stack.pop()
                return
            cur = clip.get("keeps") or [list(k) for k in Plan(seg_s, seg_e, clip_cuts(clip, seg_s, seg_e)[0]).keeps]
            keeps = tlv.sanitize_keeps([[max(x, a), min(y, b)] for x, y in cur if y > a and x < b], a, b)
            if keeps and a < keeps[0][0]:
                keeps[0][0] = round(a, 3)                # 앞으로 늘린 만큼은 살린다
            if keeps and b > keeps[-1][1]:
                keeps[-1][1] = round(b, 3)
        if not keeps:
            S.undo_stack.pop()
            flash("tl", "warn", "남길 영상이 없어 바꾸지 않았습니다.")
            return
        clipstate.use_capcut_keeps(clip, keeps, source="timeline")
        a, b = keeps[0][0], keeps[-1][1]
        if op == "seg" or a < seg_s - 1e-3 or b > seg_e + 1e-3:   # 구간 밖으로 늘렸으면 구간도 넓힌다
            _set_seg(sel, clip, min(a, seg_s) if op == "keeps" else a, max(b, seg_e) if op == "keeps" else b)
        save()
    elif op == "subs_times":                          # 맞닿은 두 자막의 경계를 같이 옮김 (롤링 편집)
        idx = [(_find_sub(allsubs, c.get("i"), c.get("orig")), c) for c in ev.get("changes") or []]
        if not idx or any(i is None for i, _ in idx):
            S.undo_stack.pop()
            flash("tl", "warn", "자막이 그새 바뀌어 적용하지 못했습니다. 다시 해 주세요.")
            return
        new_all = list(allsubs)
        for i, c in idx:
            if float(c["e"]) - float(c["s"]) < 0.1:
                continue
            new_all[i] = (round(float(c["s"]), 3), round(float(c["e"]), 3), allsubs[i][2])
            _move_line_layer(allsubs[i][0], new_all[i][0])
        pj.set_subtitles(new_all)
        _carry_line_maps(allsubs, active_subs())
        save()
        S.sub_ver = S.get("sub_ver", 0) + 1
    else:
        i = _find_sub(allsubs, ev.get("i"), ev.get("orig")) if op != "sub_add" else None
        if op != "sub_add" and i is None:
            S.undo_stack.pop()
            flash("tl", "warn", "자막이 그새 바뀌어 적용하지 못했습니다. 다시 해 주세요.")
            return
        focus = None
        if op == "sub_update":
            s0 = allsubs[i][0]
            text = str(ev.get("text", allsubs[i][2])).strip()
            if not text:
                new_all, focus = sub_edit.delete(allsubs, i)
            else:
                new_all, focus = sub_edit.update(allsubs, i, start=ev.get("s"), end=ev.get("e"), text=text)
                _move_line_layer(s0, focus[0])
        elif op == "sub_split":
            new_all, focus = sub_edit.split_at_time(allsubs, i, float(ev["at"]))
        elif op == "sub_delete":
            new_all, focus = sub_edit.delete(allsubs, i)
            focus = None
        elif op == "sub_add":
            new_all, focus = sub_edit.insert_after(allsubs, None, text="새 자막", length=1.5, at=float(ev["at"]))
        elif op == "sub_merge":
            new_all, focus = sub_edit.merge_next(allsubs, i)
        elif op in ("sub_speaker", "sub_layer"):
            name, val = ("line_speakers", ev.get("sid")) if op == "sub_speaker" else ("line_layers", ev.get("lid"))
            m = clip.setdefault(name, {})
            k = line_key(allsubs[i][0])
            if val:
                m[k] = val
            else:
                m.pop(k, None)
            new_all = allsubs
        elif op in ("sub_style", "sub_style_push", "sub_style_layer"):
            _line_style_event(sel, clip, op, line_key(allsubs[i][0]), ev.get("style"))
            new_all = allsubs
        elif op in ("sub_span", "sub_span_del"):
            _line_span_event(clip, op, line_key(allsubs[i][0]), allsubs[i][2], ev)
            new_all = allsubs
        pj.set_subtitles(new_all)
        _carry_line_maps(allsubs, active_subs())
        save()
        S.sub_ver = S.get("sub_ver", 0) + 1
        if focus is not None and op in ("sub_add", "sub_split"):
            S.tl_focus = {"s": round(float(focus[0]), 3), "n": S.get("tl_nonce", "")}
    undo_done()
    S.pop("preview", None)


def ensure_proxy(o: ExportOptions, seg_s: float, seg_e: float):
    """타임라인 플레이어용 프록시 (없으면 만든다). 반환: (주소 또는 None, 범위, 알림)."""
    if not st.get_option("server.enableStaticServing"):
        return None, tlv.proxy_range(seg_s, seg_e, duration), "타임라인 플레이어를 쓰려면 프로그램을 다시 켜 주세요 (설정이 바뀌었습니다)."
    sig = tlv.proxy_sig(pj.source_video, o)
    found = tlv.find_proxy(PROXY_DIR, sig, seg_s, min(seg_e, duration - 2.0))   # 이미 덮는 프록시가 있으면 그대로
    if found:
        f, prange = found
        return f"/app/static/proxy/{f.name}", prange, None
    prange = tlv.proxy_range(seg_s, seg_e, duration)
    out = PROXY_DIR / tlv.proxy_name(sig, *prange)
    PROXY_DIR.mkdir(parents=True, exist_ok=True)
    bar = st.progress(0.0, "타임라인 미리보기 영상 만드는 중… (구간을 크게 바꾸거나 화면·밝기를 바꾸면 한 번씩)")
    try:
        tlv.make_proxy(Path(pj.source_video), *prange, o, out,
                       progress=lambda x: bar.progress(x, f"타임라인 미리보기 영상 만드는 중… {x * 100:.0f}%"))
        tlv.prune_proxies(PROXY_DIR)
    except FFmpegError as e:
        bar.empty()
        show_ffmpeg_error(e)
        return None, prange, "미리보기 영상을 만들지 못했습니다."
    bar.empty()
    return f"/app/static/proxy/{out.name}", prange, None


def timeline_editor(sel: str, clip: dict, seg_s: float, seg_e: float, plan: Plan, opts: ExportOptions,
                    ending: Ending):
    video, prange, note = ensure_proxy(opts, seg_s, seg_e)
    if note:
        st.info(note)
    allsubs = sorted(active_subs(), key=lambda x: (x[0], x[1]))
    events = clip_events(allsubs, plan, opts, ending, marks=True)
    u = undo_top()
    data = tlv.payload(seg=(seg_s, seg_e), prange=prange, plan=plan, o=opts, subs=allsubs, events=events, clip=clip,
                       speakers=clip.get("speakers") or [], sub_layers=_sub_layers(clip), curve=curve,
                       speech_db=waveform.speech_level(curve) if curve is not None and len(curve) else -30.0,
                       video_url=video, keeps_explicit=clip_cut_mode(clip) is CutMode.CAPCUT,
                       undo_label=u["label"] if u else None,
                       ending_len=ending.length if ending.active and ending.mode == "append" else 0.0,
                       keeps=clip.get("keeps") if clip_cut_mode(clip) is CutMode.CAPCUT else None,
                       font_list=cached_fonts(True))
    data["focus"] = S.pop("tl_focus", None)
    ev = _timeline(data=data, key=f"tl_{sel}", default=None)
    if ev and ev.get("nonce") and ev["nonce"] != S.get("tl_nonce"):
        S.tl_nonce = ev["nonce"]
        S.tl_pending = (sel, ev)
        st.rerun()
    show_flash("tl")



EDIT_PANELS = {"export": "📤 내보내기", "video": "🎬 영상·화면", "style": "🅰️ 자막 스타일", "layers": "📌 자막 레이어",
               "subs": "📝 자막 목록·화자", "tempo": "⚡ 템포(마 제거)", "ending": "🏁 엔딩", "thumb": "🖼 썸네일"}


def page_edit():
    hls = pj.highlights
    options = [h["id"] for h in hls] + ["__custom__"]
    names = {h["id"]: f"{h['title']} ({short_time(h['start'])}~{short_time(h['end'])})" for h in hls}
    names["__custom__"] = "직접 구간 지정"
    keep_pick("selected_hl", options, options[0])
    for k, v in OPT_DEFAULTS.items():                   # 영상 옵션 칸을 안 그리는 실행에도 값이 남게
        S[k] = S.get(k, v)
    S["edit_panel"] = S.get("edit_panel", "export")
    pend = S.pop("tl_pending", None)                    # 타임라인에서 온 편집 (입력칸을 그리기 전에 적용)
    if pend and pend[0] == S.get("selected_hl"):
        h0 = next((x for x in hls if x["id"] == pend[0]), None)
        apply_timeline_event(pend[0], h0 if h0 else pj.custom_clip, pend[1])

    top1, top2, top3, top4 = st.columns([5, 1.3, 1.3, 2.2], vertical_alignment="bottom")
    sel = top1.selectbox("릴스(구간)", options, format_func=names.get, key="selected_hl",
                         on_change=lambda: S.pop("preview", None))
    S["selected_hl__last"] = sel
    h = next((x for x in hls if x["id"] == sel), None)
    if h:
        base_s, base_e = h["start"], h["end"]
    else:
        base_s, base_e = pj.custom_clip.get("start", 0.0), pj.custom_clip.get("end", min(30.0, duration))
    seg_s = top2.number_input("시작(원본 초)", 0.0, duration, float(base_s), 0.1, format="%.1f", key=f"s_{sel}")
    seg_e = top3.number_input("끝(원본 초)", 0.0, duration, float(base_e), 0.1, format="%.1f", key=f"e_{sel}")
    if seg_e <= seg_s:
        st.error("끝이 시작보다 뒤여야 합니다.")
        return
    with top4:
        if h and (seg_s, seg_e) != (h["start"], h["end"]):
            if st.button("이 시간으로 후보 저장", width="stretch"):
                h["start"], h["end"] = round(seg_s, 3), round(seg_e, 3)
                save()
        st.button("이 구간을 새 후보로 복사", on_click=copy_as_candidate, args=(sel, seg_s, seg_e), width="stretch",
                  help="같은 후보로 구간을 바꿔 릴스를 여러 개 만들면 썸네일·엔딩·끼워넣기 설정을 함께 쓰게 됩니다. "
                       "새 후보로 복사하면 지금 설정을 가진 별도의 릴스가 되어 서로 영향을 주지 않습니다.")
    with st.container():
        show_flash("copy")
    clip = h if h else pj.custom_clip
    if not h and (clip.get("start"), clip.get("end")) != (seg_s, seg_e):
        clip["start"], clip["end"] = round(seg_s, 3), round(seg_e, 3)
        save()
    clip_status(sel, clip)
    tl_box = st.container()                             # 타임라인은 아래에서 값이 다 정해진 뒤 여기에 그린다

    panel = st.segmented_control("설정", list(EDIT_PANELS), format_func=EDIT_PANELS.get, key="edit_panel",
                                 label_visibility="collapsed") or "export"
    cuts = clip_cuts(clip, seg_s, seg_e)[0]
    inserts, overlays = from_dicts(Insert, clip.get("inserts")), from_dicts(Overlay, clip.get("overlays"))
    plan = Plan(seg_s, seg_e, cuts, inserts, clip.get("speed", 1.0))

    # 🎬 영상·화면
    if panel == "video":
        st.subheader("영상 옵션")
        o1, o2, o3, o4 = st.columns(4)
        o1.radio("비율", ["9:16", "original"], format_func={"9:16": "9:16 (릴스)", "original": "원본 비율"}.get,
                 key="opt_aspect")
        o2.radio("9:16 채우기", ["crop", "blur"], format_func={"crop": "가운데 크롭", "blur": "위아래 흐림 배경"}.get,
                 disabled=S.opt_aspect != "9:16", key="opt_fill")
        o3.radio("fps", ["30", "원본 유지"], key="opt_fps")
        o4.checkbox("자막 입히기", key="opt_burn")
        if ffmpeg_utils.is_hdr(S.info):
            o4.radio("HDR 원본 색 변환", ["mobius", "hable"], help="휴대폰 HDR 영상을 일반 화면용으로 바꿉니다.",
                     format_func={"mobius": "자연스럽게 (기본)", "hable": "차분하게"}.get, key="opt_hdr")
    aspect, fill, burn = S.opt_aspect, S.opt_fill, bool(S.opt_burn)
    fps_keep = S.opt_fps == "원본 유지"
    hdr_mode = S.opt_hdr if ffmpeg_utils.is_hdr(S.info) else "mobius"
    opt_state = {k: S.get(k, v) for k, v in OPT_DEFAULTS.items()}
    if panel == "video":
        frame = frame_panel(seg_s, seg_e, aspect, fill, hdr_mode)
        grade = grade_panel(seg_s, seg_e)
        media_panel(clip, seg_s, seg_e)
    else:
        frame, grade = saved_frame(), saved_grade()
        if hdr_sibling():
            st.warning(f"⚠️ 지금 영상은 HDR이 아닌 변환된 사본으로 보입니다 — 같은 폴더의 `{hdr_sibling().name}`를 불러오면 "
                       "더 밝고 선명합니다. (🎬 영상·화면 칸에서 자세히)")
    opt_state["frame"] = frame
    opt_state["grade"] = grade                          # 제작 기록에도 남겨 '기록 당시 설정으로 열기'로 되살린다

    subs_t = active_subs()
    in_seg = [x for x in subs_t if x[1] > seg_s and x[0] < seg_e]
    style = style_panel(aspect, fill, seg_s, seg_e, in_seg) if panel == "style" \
        else SubtitleStyle.from_dict(pj.subtitle_style)
    base_opts = ExportOptions(aspect=aspect, fill=fill, fps=None if fps_keep else 30, burn_subs=burn, style=style,
                              hdr_tonemap=hdr_mode, speed=plan.speed, main_effect=clip.get("main_effect", "none"),
                              **grade, **frame)
    if panel == "layers":
        layers_panel(sel, clip, base_opts, seg_s, seg_e, in_seg)
    opts = replace(base_opts, layers=clip.get("layers") or [], main_effect=clip.get("main_effect", "none"),
                   line_layers=clip.get("line_layers") or {}, speakers=clip.get("speakers") or [],
                   line_speakers=clip.get("line_speakers") or {}, line_styles=clip.get("line_styles") or {},
                   line_spans=clip.get("line_spans") or {})
    if panel == "subs":
        subtitle_editor(sel, seg_s, seg_e, plan, opts)
    if panel == "tempo":
        tempo_panel(clip, sel, seg_s, seg_e)
    subs_t = active_subs()
    ending = ending_panel(clip, plan, sel) if panel == "ending" else Ending.from_dict(clip.get("ending"))
    if panel == "thumb":
        thumbnail_panel(clip, plan, sel, opts, seg_s, seg_e)

    with tl_box:                                        # 🎬 타임라인 (맨 위에 보인다)
        timeline_editor(sel, clip, seg_s, seg_e, plan, opts, ending)

    if panel == "export":
        export_panel(sel, clip, seg_s, seg_e, cuts, plan, opts, style, ending, inserts, overlays, opt_state,
                     subs_t, in_seg, burn, aspect, fill, hdr_mode, grade, frame)


def export_panel(sel, clip, seg_s, seg_e, cuts, plan, opts, style, ending, inserts, overlays, opt_state,
                 subs_t, in_seg, burn, aspect, fill, hdr_mode, grade, frame):
    """📤 내보내기: 최종 미리보기(효과·엔딩 포함) · mp4 + SRT · 캡컷 보내기·가져오기."""
    # 결과물 이름 = 썸네일 제목. 다른 릴스가 같은 이름을 쓰고 있으면 '(2)'를 붙여 덮어쓰지 않는다
    base_name = history.reel_name(clip, seg_s, seg_e)
    out = history.output_path(pj.dir, base_name, sel, seg_s, seg_e,
                              own_files=[(clip.get("thumbnail") or {}).get("saved")])
    title = out.stem
    extra = dict(inserts=inserts, overlays=overlays, ending=ending)
    left, right = st.columns([1, 1])
    with left:
        st.subheader("내보내기")
        custom_dir = bool(os.environ.get(paths.EXPORT_KEY, "").strip())
        st.markdown(f"**내보내기 폴더**: `{paths.export_root(pj.dir)}`" + ("" if custom_dir else " (작업 폴더 안, 기본)"))
        d2, d3 = st.columns(2)
        d2.button("폴더 바꾸기…", width="stretch", on_click=pick_export_dir,
                  help="이 PC에서 내보내는 모든 릴스를 이 폴더 아래 릴스 이름 폴더에 저장합니다.")
        d3.button("기본으로", width="stretch", disabled=not custom_dir, on_click=set_export_dir, args=(None,))
        show_flash("export_dir", default="error")
        st.caption(f"저장 위치: `{out}` (+ 같은 이름의 .srt)"
                   + (f" — '{base_name}' 이름은 다른 릴스가 쓰고 있어 번호를 붙였습니다." if title != base_name else ""))
        if not burn and in_seg:
            st.warning("**'자막 입히기'가 꺼져 있어 영상에 자막이 들어가지 않습니다** (자막은 .srt 파일로만 따로 저장). "
                       "자막을 넣으려면 **🎬 영상·화면** 칸에서 켜세요.")
        if st.button("mp4 + SRT 내보내기" if burn or not in_seg else "mp4 + SRT 내보내기 (자막 없이)", type="primary",
                     width="stretch"):
            bar = st.progress(0.0, "내보내는 중…")
            try:
                res = export_clip(Path(pj.source_video), seg_s, seg_e, cuts, subs_t, out, opts,
                                  progress=lambda x: bar.progress(x, f"내보내는 중… {x * 100:.0f}%"), **extra)
                bar.empty()
                st.success(f"완료: {res['mp4'].name} ({res['duration']:.1f}초) — ③ 제작 기록에 남겼습니다.")
                S.last_export = str(res["mp4"])
                thumb = history.thumbnail_path(out)
                history.record(pj.dir, kind="mp4", clip_id=sel, clip=clip, seg_s=seg_s, seg_e=seg_e, title=title,
                               options=opt_state, style=style.to_dict(), mp4=res["mp4"], srt=res["srt"],
                               thumbnail=thumb if thumb.exists() else None, duration=res["duration"])
            except FFmpegError as e:
                bar.empty()
                show_ffmpeg_error(e)
        if S.get("last_export") and Path(S.last_export).exists():
            if st.button("내보낸 폴더 열기"):
                os.startfile(Path(S.last_export).parent)
    with right:
        st.subheader("최종 미리보기")
        st.caption("타임라인 플레이어는 빠른 확인용입니다. 자막 효과·엔딩·끼워넣기까지 최종과 똑같이 보려면 만들어 보세요.")
        key_src = json.dumps([seg_s, seg_e, cuts, subs_t, aspect, fill, burn, style.to_dict(), plan.speed, hdr_mode,
                              grade, frame, clip.get("inserts"), clip.get("overlays"), clip.get("ending"),
                              clip.get("layers"), clip.get("line_layers"), clip.get("main_effect"),
                              clip.get("speakers"), clip.get("line_speakers"), clip.get("line_styles"),
                              clip.get("line_spans")],
                             ensure_ascii=False)
        pkey = hashlib.md5(key_src.encode()).hexdigest()[:10]
        prev_path = pj.cache_dir / "preview" / f"{pkey}.mp4"
        if st.button("미리보기 만들기 (저해상도)", width="stretch"):
            if not prev_path.exists():
                bar = st.progress(0.0, "미리보기 만드는 중…")
                try:
                    export_clip(Path(pj.source_video), seg_s, seg_e, cuts, subs_t, prev_path,
                                preview_options(opts), progress=lambda x: bar.progress(x, "미리보기 만드는 중…"), **extra)
                except FFmpegError as e:
                    show_ffmpeg_error(e)
                bar.empty()
            S.preview = str(prev_path)
        if S.get("preview") == str(prev_path) and prev_path.exists():
            v1, _ = st.columns([2, 1])
            v1.video(str(prev_path))

    def capcut_done(r):
        history.record(pj.dir, kind="capcut", clip_id=sel, clip=clip, seg_s=seg_s, seg_e=seg_e, title=title,
                       options=opt_state, style=style.to_dict(), draft=r["name"])
    with st.expander("캡컷 프로젝트로 보내기 · 캡컷에서 다시 가져오기"):
        capcut_panel(title, seg_s, seg_e, cuts, subs_t, opts, extra, capcut_done)
        capcut_import_panel(sel, clip)


def capcut_panel(title, seg_s, seg_e, cuts, subs_t, opts, extra, on_done=None):
    """캡컷 프로젝트(초안) 만들기 — 타임라인 그대로 옮겨 캡컷에서 계속 편집."""
    st.subheader("캡컷 프로젝트로 보내기")
    st.caption("마 제거·직접 삭제·끼워넣기·화면 덮기·배속을 캡컷 타임라인 그대로 만들고, 자막은 캡컷 텍스트로 넣습니다 "
               "(캡컷에서 바로 고칠 수 있음). 자막 폰트는 캡컷 기본 폰트로 들어가며 크기·위치는 비슷하게 맞춥니다.")
    default = default_draft_dir()
    S.setdefault("capcut_dir", str(default) if default else "")
    st.text_input("캡컷 초안 폴더", key="capcut_dir",
                  help="캡컷 → 설정 → 초안 위치. 보통 %LOCALAPPDATA%/CapCut/User Data/Projects/com.lveditor.draft")
    name = st.text_input("캡컷 프로젝트 이름", title, key=f"capcut_name_{title}")
    if st.button("캡컷 프로젝트 만들기"):
        try:
            with st.spinner("캡컷 프로젝트 만드는 중…"):
                r = export_capcut(Path(pj.source_video), seg_s, seg_e, cuts, subs_t, name.strip() or title, opts,
                                  draft_dir=Path(S.capcut_dir.strip().strip('"')), **extra)
            st.success(f"캡컷 프로젝트 '{r['name']}'를 만들었습니다 (영상 {r['video']}개, 덮기 {r['overlay']}개, "
                       f"자막 {r['text']}개" + (", 엔딩 목소리" if r.get("voice") else "")
                       + "). 캡컷이 켜져 있으면 껐다가 다시 열어야 목록에 보입니다.")
            if on_done:
                on_done(r)
        except CapCutError as e:
            st.error(str(e))


# ── 캡컷 → 다시 가져오기: 캡컷에서 컷·자막을 고친 뒤 내보내기(HDR 색 변환·자막 입히기)는 여기서 ──────────

def _cc_folder() -> Path:
    return Path(S.get("capcut_dir", "").strip().strip('"'))


def _cc_read(sel: str, name: str):
    p, clip = project(), get_clip(sel)
    try:
        r = import_draft(_cc_folder() / name, Path(p.source_video), Ending.from_dict(clip.get("ending")),
                         p.source_size or None)
        S.cc_import = {"sel": sel, "name": name, "data": r}
    except CapCutError as e:
        S.cc_import = {"sel": sel, "name": name, "error": str(e)}


def _bars(t: str) -> str:
    """캡컷 줄바꿈 → 우리 줄바꿈 기호 | (줄 끝 띄어쓰기는 뺀다)."""
    return "|".join(x.strip() for x in t.split("\n"))


def _text_key(t: str) -> str:
    return "".join(ch for ch in t if ch not in " \n|*")


def _cc_apply(sel: str):
    res = S.get("cc_import")
    if not res or res.get("sel") != sel or "data" not in res:
        return
    r, p, clip = res["data"], project(), get_clip(sel)
    push_undo(f"캡컷 '{res['name']}' 가져오기", sel)
    seg_s, seg_e = r["seg"]
    # 자막: 이 구간 줄을 캡컷 줄로 바꾸고, 줄마다 고른 레이어는 같은 자리의 옛 줄에서 이어받는다
    new_all, old_in = replace_subtitles(active_subs(), r["subs"], seg_s, seg_e)
    gone = {line_key(x[0]) for x in old_in}
    for name in LINE_MAPS:                               # 레이어·화자·바꾼 모양
        m = clip.get(name) or {}
        new_m = {k: v for k, v in m.items() if k not in gone}
        for a, b, _ in r["subs"]:
            old = next((x for x in old_in if x[0] <= (a + b) / 2 <= x[1] and m.get(line_key(x[0]))), None)
            if old:
                new_m[line_key(round(a, 3))] = m[line_key(old[0])]
        clip[name] = new_m
    p.set_subtitles(new_all)
    clipstate.use_capcut_keeps(clip, r["keeps"])
    clip.update(start=round(seg_s, 3), end=round(seg_e, 3), speed=r["speed"],
                inserts=[x.to_dict() for x in r["inserts"]], overlays=[x.to_dict() for x in r["overlays"]],
                capcut_import={"draft": res["name"], "time": round(time.time(), 1)})
    # 고정 문구: 같은 레이어(트랙 이름·같은 글자·하나뿐인 문구)를 찾아 글자만 바꾸고, 없으면 새로 만든다
    layers = clip.setdefault("layers", [])
    texts, used = [L for L in layers if L.get("kind") == "text"], set()
    for f in r["texts"]:
        free = [L for L in texts if L["id"] not in used]
        L = next((x for x in free if f["track"] == f"문구 {x['id']}"), None) \
            or next((x for x in free if _text_key(x.get("text", "")) == _text_key(f["text"])), None) \
            or (free[0] if len(r["texts"]) == 1 and len(free) == 1 else None)
        when = (None, None) if f["whole"] else (f["start"], f["end"])
        if L is not None:
            used.add(L["id"])
            L["text"] = keep_markup(L.get("text", ""), f["text"]) or _bars(f["text"])
            L["start"], L["end"] = when
            L["enabled"] = True
        else:
            base = current_style().to_dict()
            pos, size = text_position(f["y"], f["size"], base["size"], f["text"].count("\n") + 1,
                                      base.get("font_file"))
            layers.append({"id": uuid.uuid4().hex[:6], "kind": "text", "name": "캡컷에서 가져온 문구",
                           "text": _bars(f["text"]), "highlight": "#FFE400", "start": when[0],
                           "end": when[1], "effect": "none", "enabled": True,
                           "style": {**base, "position": pos, "size": size, "max_chars": 20, "max_lines": 4}})
    _reset_clip_widgets(sel, clip)
    undo_done()
    S.cc_msg = ("ok", f"캡컷 '{res['name']}'의 컷·배속·자막을 이 릴스에 넣었습니다. 미리보기로 확인한 뒤 "
                      "**mp4 + SRT 내보내기**를 누르세요 (HDR 색 변환·자막 입히기는 여기서 합니다).")
    S.pop("cc_import", None)


def _reset_clip_widgets(sel: str, clip: dict):
    save()
    sync_clip_widgets(sel, clip)


def capcut_import_panel(sel: str, clip: dict):
    st.subheader("캡컷에서 다시 가져오기")
    st.caption("캡컷에서 컷·자막·배속을 고친 뒤 이 릴스로 다시 가져옵니다. 내보내기는 여기서 하므로 휴대폰 HDR 영상의 "
               "색 변환과 자막 스타일이 그대로 적용됩니다. 캡컷의 색보정·필터·효과·글꼴·자막 모양은 가져오지 않습니다.")
    show_flash("cc")
    undo_button(st, f"undo_cc_{sel}")
    drafts = list_drafts(_cc_folder())
    if not drafts:
        st.info("캡컷 초안 폴더에 프로젝트가 없습니다. 위 **캡컷 초안 폴더** 경로를 확인하세요.")
        return
    names = [d["name"] for d in drafts]
    made = [e.get("draft") for e in history.load(pj.dir) if e.get("kind") == "capcut" and e.get("clip_id") == sel]
    when = {d["name"]: time.strftime("%m-%d %H:%M", time.localtime(d["modified"])) for d in drafts}
    pk = f"cc_pick_{sel}"
    keep_pick(pk, names, next((n for n in made if n in names), names[0]))
    c1, c2 = st.columns([4, 1], vertical_alignment="bottom")
    pick = c1.selectbox("가져올 캡컷 프로젝트", names, key=pk,
                        format_func=lambda n: f"{n}  ({when[n]} 수정" + (", 이 릴스에서 보낸 것)" if n in made else ")"))
    S[f"{pk}__last"] = pick
    c2.button("내용 확인", key=f"cc_read_{sel}", on_click=_cc_read, args=(sel, pick), width="stretch")
    res = S.get("cc_import")
    if not res or res.get("sel") != sel or res.get("name") != pick:
        return
    if "error" in res:
        st.error(res["error"])
        return
    r = res["data"]
    seg_s, seg_e = r["seg"]
    now_in = [x for x in active_subs() if seg_s <= (x[0] + x[1]) / 2 <= seg_e]
    kept = sum(b - a for a, b in r["keeps"])
    lines = [f"- 구간 **{short_time(seg_s)} ~ {short_time(seg_e)}** (지금 {short_time(clip.get('start', 0))} ~ "
             f"{short_time(clip.get('end', 0))})",
             f"- 남길 조각 **{len(r['keeps'])}개** ({kept:.1f}초) · 배속 **{r['speed']:g}x**"
             + (f" (캡컷 평균 {r['speed_raw']:g}x)" if abs(r["speed_raw"] - r["speed"]) > 0.005 else ""),
             f"- 자막 **{len(r['subs'])}줄** — 지금 이 구간 자막 {len(now_in)}줄을 바꿉니다"]
    if r["inserts"] or clip.get("inserts"):
        lines.append(f"- 끼워넣기 {len(r['inserts'])}개 (지금 {len(clip.get('inserts') or [])}개)")
    if r["overlays"] or clip.get("overlays"):
        lines.append(f"- 화면 덮기 {len(r['overlays'])}개 (지금 {len(clip.get('overlays') or [])}개)")
    for f in r["texts"]:
        lines.append("- 고정 문구: “" + f["text"].replace("\n", " / ") + "”")
    st.markdown("\n".join(lines))
    cs, ce = clip.get("start", 0.0), clip.get("end", 0.0)
    if min(ce, seg_e) - max(cs, seg_s) < 0.3 * min(ce - cs, seg_e - seg_s):
        st.warning("⚠️ 이 캡컷 프로젝트는 지금 릴스와 구간이 거의 겹치지 않습니다 — **다른 릴스에서 보낸 초안**일 수 있습니다. "
                   "맞는 릴스(위 '구간')를 고른 뒤 가져오세요.")
    if r["speed_varies"]:
        st.warning("캡컷에서 조각마다 배속을 다르게 했습니다. 이 프로그램은 릴스 전체에 한 배속만 쓰므로 "
                   f"{r['speed']:g}x로 맞춥니다.")
    for msg in r["skipped"]:
        st.warning(f"그대로 옮기지 못한 부분: {msg}")
    with st.expander(f"가져올 자막 {len(r['subs'])}줄 (원본 기준 시간)"):
        st.dataframe([{"시작": short_time(a), "끝": short_time(b), "자막": t} for a, b, t in r["subs"]],
                     hide_index=True, width="stretch")
    st.button("이 릴스에 적용", type="primary", key=f"cc_apply_{sel}", on_click=_cc_apply, args=(sel,))


{P_REC: page_highlights, P_EDIT: page_edit}[S.page]()
