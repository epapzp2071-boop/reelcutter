"""클라우드 연동: 작업물을 클라우드 동기화 폴더(원드라이브·구글 드라이브·드롭박스 등)로 옮기고, 다른 PC에서 연결한다.
클라우드 폴더 안 구조:
  <클라우드>/ReelCutter/workspace/<프로젝트>/   project.json · history.json · exports/ · voice/
  <클라우드>/ReelCutter/원본/<프로젝트>/         (선택) 원본 영상·SRT·끼워넣기·덮기·엔딩 자료
캐시(미리보기·음량 분석)는 옮기지 않는다 — 각 PC에서 필요할 때 다시 만든다.
복사만 하고 원래 작업 폴더는 지우지 않는다 (되돌릴 수 있게)."""
import json
import os
import shutil
from pathlib import Path

from core.project import Project, locate_source

SYNC_DIR = "ReelCutter"
MEDIA_DIR = "원본"
SKIP = {"preview", "style_preview", "thumb_preview", "sub_audio", "loudness.npy", "editing.json"}


def detect_cloud_folders() -> list[tuple[str, Path]]:
    """이 PC의 클라우드 동기화 폴더 [(이름, 경로)]."""
    found: list[tuple[str, Path]] = []

    def add(label, p):
        p = Path(p)
        if p.is_dir() and all(p.resolve() != q.resolve() for _, q in found):
            found.append((label, p))
    for env, label in (("OneDriveConsumer", "OneDrive"), ("OneDriveCommercial", "OneDrive (회사·학교)"),
                       ("OneDrive", "OneDrive")):
        if os.environ.get(env):
            add(label, os.environ[env])
    home = Path.home()
    for name, label in (("Dropbox", "Dropbox"), ("Google Drive", "Google Drive"), ("My Drive", "Google Drive"),
                        ("내 드라이브", "Google Drive"), ("MYBOX", "네이버 MYBOX"), ("iCloudDrive", "iCloud Drive")):
        add(label, home / name)
    for letter in "DEFGHIJKLMNOPQRSTUVWXYZ":           # 구글 드라이브(데스크톱)는 가상 드라이브(G: 등)로 붙는다
        for sub in ("내 드라이브", "My Drive"):
            p = Path(f"{letter}:/") / sub
            try:
                if p.is_dir():
                    add("Google Drive", p)
            except OSError:
                pass
    return found


DRIVE_HOMES = ("내 드라이브", "My Drive")          # 구글 드라이브: 드라이브 맨 위(G:/)에는 쓸 수 없고 이 안에만 저장된다


def cloud_home(folder: Path) -> Path:
    """사용자가 고른 폴더 → 실제로 파일을 둘 수 있는 클라우드 폴더 (구글 드라이브: G: 맨 위 → G:/내 드라이브)."""
    folder = Path(folder)
    for sub in DRIVE_HOMES:
        if (folder / sub).is_dir() and folder.name not in DRIVE_HOMES:
            return folder / sub
    return folder


def check_writable(ws: Path):
    """작업 위치에 폴더·파일을 만들 수 있는지 미리 확인. 안 되면 이유를 담은 OSError."""
    try:
        Path(ws).mkdir(parents=True, exist_ok=True)
        t = Path(ws) / ".reelcutter_write_test"
        t.write_text("ok", encoding="utf-8")
        t.unlink()
    except OSError as e:
        raise OSError(f"'{ws}' 에 파일을 만들 수 없습니다 ({e.strerror or e}). 클라우드 앱이 켜져 있고 로그인돼 있는지, "
                      "구글 드라이브라면 '내 드라이브' 안을 골랐는지 확인하세요.") from e


def sync_workspace(folder: Path) -> Path:
    """클라우드 폴더 → 그 안의 작업물 위치."""
    folder = cloud_home(Path(folder))
    if folder.name == "workspace" and folder.parent.name == SYNC_DIR:
        return folder
    if folder.name == SYNC_DIR:
        return folder / "workspace"
    return folder / SYNC_DIR / "workspace"


def _norm(p) -> str:
    return os.path.normcase(os.path.abspath(str(p)))


def _projects(ws: Path):
    return [d for d in sorted(Path(ws).iterdir()) if (d / "project.json").is_file()] if Path(ws).is_dir() else []


def _load(d: Path) -> Project:
    data = json.loads((d / "project.json").read_text(encoding="utf-8"))
    known = {k: v for k, v in data.items() if k in Project.__dataclass_fields__ and k != "name"}
    return Project(**known, name=d.name)


def external_files(d: Path, include_source: bool = True) -> list[Path]:
    """이 프로젝트가 쓰는, 프로젝트 폴더 밖의 파일(원본 영상·SRT·끼워넣기 등) 중 이 PC에 있는 것.
    include_source=False면 원본 영상은 뺀다 (용량이 커서 클라우드에 안 올릴 때)."""
    pj = _load(d)
    src = locate_source(pj.source_video)
    refs = ([src] if src and include_source else []) + [Path(p) for _, p, _ in pj.file_refs()
                                                        if not (src and _norm(p) == _norm(src))]
    win_fonts = _norm(Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts")   # 윈도우 기본 폰트는 어느 PC에나 있음
    out, seen = [], set()
    for f in refs:
        if _norm(f).startswith(win_fonts + os.sep):
            continue
        if f.is_file() and not _norm(f).startswith(_norm(d) + os.sep) and _norm(f) not in seen:
            seen.add(_norm(f))
            out.append(f)
    return out


def _work_size(d: Path) -> int:
    return sum(f.stat().st_size for f in d.rglob("*")
               if f.is_file() and not (set(f.relative_to(d).parts) & SKIP))


def free_space(path: Path) -> int:
    """path가 있는 드라이브의 남은 공간 (바이트). 아직 없는 폴더면 있는 부모 기준."""
    p = Path(path)
    while not p.exists() and p.parent != p:
        p = p.parent
    return shutil.disk_usage(p).free


def plan(src_ws: Path, dst_ws: Path, with_media: bool, names=None, include_source: bool = True) -> dict:
    """옮기기 전 미리 보기: 프로젝트별 상태(copy | exists)·크기. names: 옮길 프로젝트(None이면 전부)."""
    rows, work, media = [], 0, 0
    for d in _projects(src_ws):
        if names is not None and d.name not in names:
            continue
        exists = (Path(dst_ws) / d.name / "project.json").exists()
        w = _work_size(d)
        m = sum(f.stat().st_size for f in external_files(d, include_source)) if with_media else 0
        rows.append({"name": d.name, "status": "exists" if exists else "copy", "work": w, "media": m})
        if not exists:
            work, media = work + w, media + m
    return {"projects": rows, "work_bytes": work, "media_bytes": media}


def _rewrite(obj, mapping: dict, old_dir: str, new_dir: str):
    """JSON 안의 경로 문자열 바꾸기: mapping(정확히 같은 파일) → 새 경로, 옛 프로젝트 폴더 안 → 새 프로젝트 폴더 안."""
    if isinstance(obj, dict):
        return {k: _rewrite(v, mapping, old_dir, new_dir) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_rewrite(v, mapping, old_dir, new_dir) for v in obj]
    if isinstance(obj, str) and len(obj) > 3 and (":" in obj or obj.startswith(("/", "\\"))):
        n = _norm(obj)
        if n in mapping:
            return mapping[n]
        if n.startswith(old_dir + os.sep):
            return str(Path(new_dir) / os.path.relpath(n, old_dir))
    return obj


def copy_workspace(src_ws: Path, dst_ws: Path, with_media: bool, progress=None, names=None,
                   include_source: bool = True) -> dict:
    """작업물을 클라우드 위치로 복사(원래 것은 그대로). 이미 있는 프로젝트는 건너뛴다(다른 PC의 작업을 덮어쓰지 않게).
    progress(완료 바이트, 전체 바이트, 지금 파일 이름). 반환: {"copied": [...], "skipped": [...], "media": 파일 수}."""
    src_ws, dst_ws = Path(src_ws), Path(dst_ws)
    check_writable(dst_ws)
    p = plan(src_ws, dst_ws, with_media, names, include_source)
    total, done = p["work_bytes"] + p["media_bytes"], 0
    if total > free_space(dst_ws) - 1024 ** 3:          # 1GB는 남겨 둔다
        raise OSError(f"클라우드 폴더가 있는 드라이브에 공간이 부족합니다 (필요 {total / 1024 ** 3:.1f}GB).")
    report = {"copied": [], "skipped": [], "media": 0}

    def tick(n, name):
        nonlocal done
        done += n
        if progress:
            progress(done, max(total, 1), name)

    for d in _projects(src_ws):
        if names is not None and d.name not in names:
            continue
        dst = dst_ws / d.name
        if (dst / "project.json").exists():
            report["skipped"].append(d.name)
            continue
        for f in sorted(d.rglob("*")):
            rel = f.relative_to(d)
            if not f.is_file() or set(rel.parts) & SKIP:
                continue
            (dst / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, dst / rel)
            tick(f.stat().st_size, f.name)
        mapping = {}
        if with_media:
            mdir = dst_ws.parent / MEDIA_DIR / d.name
            mdir.mkdir(parents=True, exist_ok=True)
            for f in external_files(d, include_source):
                target, n = mdir / f.name, 2
                while target.exists() and target.stat().st_size != f.stat().st_size:   # 이름만 같은 다른 파일
                    target = mdir / f"{f.stem} ({n}){f.suffix}"
                    n += 1
                if not target.exists():
                    shutil.copy2(f, target)
                mapping[_norm(f)] = str(target)
                report["media"] += 1
                tick(f.stat().st_size, f.name)
        for name in ("project.json", "history.json"):
            jf = dst / name
            if jf.exists():
                data = json.loads(jf.read_text(encoding="utf-8"))
                data = _rewrite(data, mapping, _norm(d), str(dst))
                jf.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        report["copied"].append(d.name)
    style = src_ws / "subtitle_style.json"
    if style.exists() and not (dst_ws / "subtitle_style.json").exists():
        shutil.copy2(style, dst_ws / "subtitle_style.json")
    presets = src_ws / "subtitle_styles.json"          # 저장한 스타일: 클라우드에 없는 이름만 더한다
    if presets.exists():
        try:
            mine = json.loads(presets.read_text(encoding="utf-8"))
            there = json.loads((dst_ws / "subtitle_styles.json").read_text(encoding="utf-8")) \
                if (dst_ws / "subtitle_styles.json").exists() else {}
            (dst_ws / "subtitle_styles.json").write_text(json.dumps({**mine, **there}, ensure_ascii=False, indent=2),
                                                         encoding="utf-8")
        except (OSError, ValueError):
            pass
    return report
