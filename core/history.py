"""제작 기록: 내보낸 릴스(mp4·캡컷 초안)마다 그때의 설정을 남겨, 나중에 같은 설정으로 다시 열어 고칠 수 있게 한다.
저장 위치: workspace/<프로젝트>/history.json. 파일 경로는 프로젝트 폴더 기준 상대 경로로 저장한다
(workspace 폴더를 다른 PC로 옮겨도 그대로 동작)."""
import copy
import json
import re
import time
import uuid
from pathlib import Path

from core import paths
from core.project import safe_name, workspace

HISTORY = "history.json"
CUSTOM = "__custom__"


def clip_title(clip: dict | None, seg_s: float, seg_e: float) -> str:
    """내보내기 파일 이름 (확장자 없음)."""
    return safe_name(((clip or {}).get("title") or "구간") + f"_{seg_s:.0f}-{seg_e:.0f}")


def plain_title(text: str) -> str:
    """썸네일 제목 → 파일 이름용 글자 (`*강조*`, `|` 줄바꿈 기호 제거)."""
    return " ".join((text or "").replace("*", " ").replace("|", " ").split())


def reel_name(clip: dict | None, seg_s: float, seg_e: float) -> str:
    """결과물 이름: 썸네일 제목이 있으면 그것, 없으면 '후보 제목_시작-끝'."""
    t = plain_title(((clip or {}).get("thumbnail") or {}).get("text", ""))
    return safe_name(t) if t else clip_title(clip, seg_s, seg_e)


def _same_reel(entry: dict, clip_id: str, seg_s: float, seg_e: float) -> bool:
    """같은 릴스를 다시 내보내는 것인지: 같은 후보이고 구간이 절반 이상 겹침."""
    a, b = entry.get("seg") or (0.0, 0.0)
    o = min(b, seg_e) - max(a, seg_s)
    return entry.get("clip_id") == clip_id and o >= 0.5 * max(1e-6, min(b - a, seg_e - seg_s))


def output_path(project_dir: Path, name: str, clip_id: str, seg_s: float, seg_e: float,
                own_files=()) -> Path:
    """<내보내기 폴더>/<이름>/<이름>.mp4 (기본 exports/, paths.export_root). 다른 릴스가 이미 쓰는 이름이면
    '이름 (2)'…로 (덮어쓰지 않게). 같은 릴스를 다시 내보내거나, 이 릴스가 저장해 둔 썸네일(own_files)만 있는 폴더면 그대로 쓴다."""
    project_dir = Path(project_dir)
    root = paths.export_root(project_dir)
    items = [x for x in load(project_dir) if x.get("kind") == "mp4" and x.get("mp4")]
    own = {str(Path(f)) for f in own_files if f}
    for n in range(1, 100):
        nm = name if n == 1 else f"{name} ({n})"
        folder = root / nm
        p = folder / f"{nm}.mp4"
        owners = [x for x in items if resolve(x["mp4"], project_dir) == p]
        if owners:
            if all(_same_reel(x, clip_id, seg_s, seg_e) for x in owners):
                return p
            continue
        files = [f for f in folder.iterdir() if f.is_file()] if folder.is_dir() else []
        if all(str(f) in own for f in files):          # 비었거나 이 릴스의 썸네일만 있음
            return p
    return root / f"{name}_{seg_s:.0f}-{seg_e:.0f}" / f"{name}_{seg_s:.0f}-{seg_e:.0f}.mp4"


def thumbnail_path(mp4: Path) -> Path:
    return Path(mp4).with_name(Path(mp4).stem + "_썸네일.jpg")


def _rel(path, base: Path) -> str | None:
    if not path:
        return None
    p = Path(path)
    try:
        return p.resolve().relative_to(base.resolve()).as_posix()
    except ValueError:
        return str(p)


def resolve(entry_path: str | None, project_dir: Path) -> Path | None:
    """기록의 경로(상대/절대) → 실제 경로."""
    if not entry_path:
        return None
    p = Path(entry_path)
    return p if p.is_absolute() else Path(project_dir) / p


def find_file(entry_path: str | None, project_dir: Path) -> Path | None:
    """기록의 파일. 그 자리에 없으면(사용자가 exports 안 하위 폴더로 옮긴 경우 등) exports 아래에서 같은 이름을 찾는다."""
    p = resolve(entry_path, project_dir)
    if p is None or p.exists():
        return p
    for exports in dict.fromkeys([Path(project_dir) / "exports", paths.export_root(project_dir)]):
        found = next((f for f in exports.rglob(p.name) if f.is_file()), None) if exports.is_dir() else None
        if found:
            return found
    return p


def load(project_dir: Path) -> list[dict]:
    try:
        items = json.loads((Path(project_dir) / HISTORY).read_text(encoding="utf-8"))
        return items if isinstance(items, list) else []
    except (OSError, ValueError):
        return []


def _save(project_dir: Path, items: list[dict]):
    Path(project_dir).mkdir(parents=True, exist_ok=True)
    (Path(project_dir) / HISTORY).write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")


def record(project_dir: Path, *, kind: str, clip_id: str, clip: dict, seg_s: float, seg_e: float,
           title: str, options: dict, style: dict, mp4=None, srt=None, thumbnail=None, duration=None,
           draft: str | None = None, created: float | None = None, auto: bool = False) -> dict:
    """기록 하나를 맨 앞에 추가한다. 같은 결과물(같은 mp4 경로 / 같은 캡컷 초안)을 다시 만들면 예전 기록을 바꾼다."""
    project_dir = Path(project_dir)
    entry = {
        "id": uuid.uuid4().hex[:8],
        "created": round(created or time.time(), 1),
        "kind": kind,                                   # "mp4" | "capcut"
        "title": title,
        "clip_id": clip_id,
        "seg": [round(seg_s, 3), round(seg_e, 3)],
        "clip": copy.deepcopy(clip),                    # 끼워넣기·덮기·배속·엔딩·썸네일 등 릴스 설정 전체
        "options": dict(options),                       # 비율·채우기·fps·자막 입히기·HDR 변환
        "style": copy.deepcopy(style),                  # 자막 스타일
        "mp4": _rel(mp4, project_dir),
        "srt": _rel(srt, project_dir),
        "thumbnail": _rel(thumbnail, project_dir),
        "duration": duration,
        "draft": draft,
        "auto": auto,                                   # 기록 기능 이전에 만든 파일을 나중에 찾아 넣은 것
    }
    key = (kind, entry["mp4"] if kind == "mp4" else draft)
    items = [x for x in load(project_dir) if (x.get("kind"), x.get("mp4") if x.get("kind") == "mp4" else x.get("draft")) != key]
    _save(project_dir, [entry] + items)
    return entry


def remove(project_dir: Path, entry_id: str) -> bool:
    items = load(project_dir)
    rest = [x for x in items if x.get("id") != entry_id]
    if len(rest) != len(items):
        _save(project_dir, rest)
    return len(rest) != len(items)


def all_entries(ws: Path | None = None) -> list[tuple[Path, dict]]:
    """모든 프로젝트의 기록, 최신순. [(프로젝트 폴더, 기록)]"""
    out = []
    ws = Path(ws or workspace())
    for d in sorted(ws.iterdir()) if ws.is_dir() else []:
        if (d / "project.json").is_file():
            out += [(d, e) for e in load(d)]
    return sorted(out, key=lambda x: x[1].get("created", 0), reverse=True)


def backfill(project_dir: Path) -> int:
    """기록 기능 이전에 내보낸 mp4를 찾아 기록에 넣는다 (파일 이름으로 후보·직접 구간을 맞춤).
    설정은 지금 프로젝트에 남아 있는 값이다. 반환: 추가한 수."""
    project_dir = Path(project_dir)
    exports = project_dir / "exports"
    if not exports.is_dir():
        return 0
    try:
        data = json.loads((project_dir / "project.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0
    known = {Path(x["mp4"]).name for x in load(project_dir) if x.get("mp4")}   # 옮긴 파일도 이름으로 알아본다
    clips = [(h.get("id"), h) for h in data.get("highlights", [])]
    if data.get("custom_clip", {}).get("end"):
        clips.append((CUSTOM, data["custom_clip"]))
    added = 0
    for f in sorted(exports.rglob("*.mp4"), key=lambda p: p.stat().st_mtime):   # 하위 폴더로 정리해 둔 것까지
        if f.name in known:
            continue
        cid, c, seg = _match(f.stem, clips)
        srt = f.with_suffix(".srt")
        thumb = f.with_name(f.stem + "_썸네일.jpg")
        record(project_dir, kind="mp4", clip_id=cid or "", clip=c,
               seg_s=seg[0], seg_e=seg[1], title=f.stem, options={},
               style=data.get("subtitle_style", {}), mp4=f, srt=srt if srt.exists() else None,
               thumbnail=thumb if thumb.exists() else None, created=f.stat().st_mtime, auto=True)
        added += 1
    return added


def _match(stem: str, clips):
    """파일 이름 '제목_시작-끝' → (clip_id, clip, (시작, 끝)). 제목이 같은 후보 중 시간이 가장 가까운 것.
    (내보낼 때 구간을 미세 조정했으면 파일 이름 숫자와 저장된 후보 시간이 조금 다를 수 있다)"""
    m = re.match(r"^(.*)_(\d+)-(\d+)$", stem)
    if not m:
        return None, {}, (0.0, 0.0)
    name, a, b = m.group(1), float(m.group(2)), float(m.group(3))
    cands = [(cid, c) for cid, c in clips
             if safe_name((c.get("title") if cid != CUSTOM else None) or "구간") == name
             and c.get("start") is not None and c.get("end") is not None]
    if not cands:                                       # 제목이 바뀐 경우(추천을 다시 받음 등): 구간이 많이 겹치는 후보
        def overlap(c):
            o = min(b, c["end"]) - max(a, c["start"])
            return o / max(1e-6, min(b - a, c["end"] - c["start"]))
        cands = [(cid, c) for cid, c in clips if c.get("start") is not None and c.get("end") is not None
                 and overlap(c) >= 0.6]
    if not cands:
        return None, {}, (a, b)
    cid, c = min(cands, key=lambda x: abs(x[1]["start"] - a) + abs(x[1]["end"] - b))
    return cid, c, (a, b)
