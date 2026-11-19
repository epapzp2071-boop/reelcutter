"""프로젝트 파일 workspace/<name>/project.json 읽기/쓰기. 원본은 건드리지 않는다."""
import json
import os
import re
import socket
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from core import paths

ROOT = paths.ROOT
LOCK_FILE = "editing.json"          # 마지막으로 저장한 PC (클라우드로 두 PC에서 동시에 고치는 것 경고)
LOCK_MINUTES = 15


def workspace() -> Path:
    """작업물 위치 (기본 workspace/, 클라우드 폴더로 바꿀 수 있음 — core.paths)."""
    return paths.workspace()


def safe_name(text: str) -> str:
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", text).strip(" .")
    return name[:80] or "project"


@dataclass
class Project:
    source_video: str
    duration: float = 0.0
    silence_params: dict = field(default_factory=dict)
    cuts: list = field(default_factory=list)          # 원본 기준 [[s, e], ...] (켜진 무음 컷만)
    manual_cuts: list = field(default_factory=list)   # 사용자가 직접 지운 구간, 원본 기준 [[s, e], ...]
    custom_clip: dict = field(default_factory=dict)   # "직접 구간 지정"의 start/end/inserts/overlays
    disabled_cuts: list = field(default_factory=list)  # 사용자가 끈 컷
    subtitles_srt: str | None = None
    highlights: list = field(default_factory=list)
    subtitle_edits: dict = field(default_factory=dict)  # (예전 형식) {자막 번호: 수정 문구} → subtitles_edited로 옮김
    subtitles_edited: list | None = None                # 수정한 전체 자막 [[s, e, text]] (원본 기준). None이면 SRT 그대로
    subtitle_style: dict = field(default_factory=dict)  # core.style.SubtitleStyle
    frame: dict = field(default_factory=dict)          # 화면 크기·위치 {"zoom", "pan_x", "pan_y"} (원본마다)
    grade: dict = field(default_factory=dict)          # 밝기·색 보정 {"brightness", "contrast", "saturation"} (원본마다)
    source_size: int = 0                                # 원본 파일 크기 (다른 위치·다른 PC에서 같은 원본인지 확인)
    name: str = ""
    moved_from: str | None = field(default=None, repr=False)   # 이번에 다른 위치에서 이어받았으면 예전 원본 경로 (저장 안 함)
    relocated: int = field(default=0, repr=False)              # 그때 자동으로 고친 경로 수 (저장 안 함)

    @property
    def dir(self) -> Path:
        return workspace() / self.name

    @property
    def cache_dir(self) -> Path:
        """미리보기·음량 분석 등 다시 만들 수 있는 파일. 작업물이 클라우드에 있으면 이 PC의 로컬 폴더."""
        return paths.cache_root() / self.name

    def save(self) -> Path:
        self.dir.mkdir(parents=True, exist_ok=True)
        p = self.dir / "project.json"
        skip = {"name", "moved_from", "relocated"}
        data = {k: v for k, v in asdict(self).items() if k not in skip}
        p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        try:
            (self.dir / LOCK_FILE).write_text(json.dumps({"host": socket.gethostname(), "time": time.time()}),
                                              encoding="utf-8")
        except OSError:
            pass
        return p

    def other_editor(self) -> str | None:
        """최근(15분 안)에 다른 PC가 이 프로젝트를 저장했으면 그 PC 이름 (클라우드 동시 편집 경고용)."""
        try:
            d = json.loads((self.dir / LOCK_FILE).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if d.get("host") != socket.gethostname() and time.time() - float(d.get("time", 0)) < LOCK_MINUTES * 60:
            return d.get("host")
        return None

    @classmethod
    def for_video(cls, video: Path) -> "Project":
        """같은 원본이면 기존 project.json을 이어서 쓴다.
        경로가 달라도(폴더 이동·다른 PC) 파일 이름과 크기가 같으면 같은 원본으로 보고 이어받으며,
        자막·끼워넣기·덮기·폰트 경로를 새 위치 기준으로 자동으로 고친다.
        이름만 같은 다른 영상이면 기존 작업을 덮어쓰지 않도록 '이름 (2)' 폴더를 쓴다."""
        video = Path(video)
        size = video.stat().st_size if video.is_file() else 0
        base = safe_name(video.stem)
        for n in range(1, 100):
            name = base if n == 1 else f"{base} ({n})"
            p = workspace() / name / "project.json"
            if not p.exists():
                return cls(source_video=str(video), name=name, subtitle_style=load_default_style(),
                           source_size=size)
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            old = Path(data.get("source_video", ""))
            same_path = old == video
            same_file = old.name == video.name and data.get("source_size") in (size, 0, None)
            if not (same_path or same_file):
                continue
            known = {k: v for k, v in data.items() if k in cls.__dataclass_fields__ and k != "name"}
            pj = cls(**known, name=name)
            pj.subtitle_style = pj.subtitle_style or load_default_style()
            pj.source_size = size
            if not same_path:
                pj.moved_from = str(old)
                pj.source_video = str(video)
                pj.relocated = pj.relocate(old.parent, video.parent)
            pj.relocated += pj.fix_moved_paths()
            return pj
        raise RuntimeError("같은 이름의 프로젝트가 너무 많습니다.")

    # ── 다른 파일 경로 (자막·끼워넣기·덮기·폰트) ──
    def file_refs(self):
        """[(설명, 경로, 경로 바꾸는 함수)]."""
        refs = []
        if self.subtitles_srt:
            refs.append(("자막 SRT", self.subtitles_srt, lambda p: setattr(self, "subtitles_srt", p)))
        if self.subtitle_style.get("font_file"):
            refs.append(("자막 폰트", self.subtitle_style["font_file"],
                         lambda p: self.subtitle_style.__setitem__("font_file", p)))
        clips = [(h.get("title") or h.get("id", "후보"), h) for h in self.highlights] + [("직접 구간", self.custom_clip)]
        for cname, clip in clips:
            for key, label in (("inserts", "끼워넣기"), ("overlays", "화면 덮기")):
                for item in clip.get(key) or []:
                    refs.append((f"{cname} · {label}", item["file"],
                                 lambda p, it=item: it.__setitem__("file", p)))
            end = clip.get("ending") or {}
            for key, label in (("voice", "엔딩 목소리"), ("file", "엔딩 화면")):
                if end.get(key):
                    refs.append((f"{cname} · {label}", end[key], lambda p, d=end, k=key: d.__setitem__(k, p)))
            th = clip.get("thumbnail") or {}
            for key, label in (("image", "썸네일 사진"), ("saved", "저장한 썸네일")):
                if th.get(key):
                    refs.append((f"{cname} · {label}", th[key], lambda p, d=th, k=key: d.__setitem__(k, p)))
        return refs

    def missing_files(self) -> list[tuple[str, str]]:
        """찾을 수 없는 파일 [(설명, 경로)] (같은 경로는 한 번만)."""
        seen, out = set(), []
        for label, path, _ in self.file_refs():
            if path not in seen and not Path(path).is_file():
                seen.add(path)
                out.append((label, path))
        return out

    def replace_path(self, old: str, new: str) -> int:
        n = 0
        for _, path, setter in self.file_refs():
            if path == old:
                setter(str(new))
                n += 1
        return n

    def relocate(self, old_base: Path, new_base: Path) -> int:
        """없는 파일을 '예전 원본 폴더 기준 상대 위치' → '새 원본 폴더 기준'으로 찾아 고친다. 고친 경로 수."""
        fixed = 0
        for _, path in self.missing_files():
            found = relocated_path(Path(path), Path(old_base), Path(new_base))
            if found:
                fixed += self.replace_path(path, str(found))
        return fixed

    def fix_moved_paths(self) -> int:
        """작업 폴더를 옮겼거나(클라우드) 다른 PC라서 경로 앞부분이 달라진 파일을 찾아 고친다. 고친 경로 수.
        ① 이 프로젝트 폴더 안 파일(녹음·저장한 썸네일 등): '.../<프로젝트 이름>/나머지' → 지금 프로젝트 폴더/나머지
        ② 클라우드 폴더 안 파일(원본 등): '.../<클라우드 폴더 이름>/나머지' → 지금 클라우드 폴더/나머지"""
        fixed = 0
        for _, path in self.missing_files():
            found = moved_path(Path(path), self.dir, workspace().parent)
            if found:
                fixed += self.replace_path(path, str(found))
        return fixed

    def find_in_folder(self, folder: Path, max_files: int = 50_000) -> int:
        """없는 파일을 folder 아래(하위 폴더 포함)에서 같은 파일 이름으로 찾아 고친다. 고친 경로 수."""
        missing = {Path(p).name.lower(): p for _, p in self.missing_files()}
        fixed = 0
        for i, f in enumerate(Path(folder).rglob("*")):
            if i >= max_files or not missing:
                break
            old = missing.pop(f.name.lower(), None) if f.is_file() else None
            if old:
                fixed += self.replace_path(old, str(f))
        return fixed

    def all_cuts(self) -> list[tuple]:
        """실제로 적용할 컷 = 무음 컷 + 직접 지운 구간 (원본 기준, 병합)."""
        from core.timeline import merge_cuts
        return merge_cuts(tuple(c) for c in list(self.cuts) + list(self.manual_cuts))

    def subtitles(self, srt_subs) -> list[tuple]:
        """작업에 쓸 자막 [(s, e, text)] (원본 기준). srt_subs: SRT에서 읽은 Sub 목록."""
        if self.subtitles_edited is not None:
            return [tuple(x) for x in self.subtitles_edited]
        return [(s.start, s.end, self.subtitle_edits.get(str(i), s.text)) for i, s in enumerate(srt_subs)]

    def set_subtitles(self, subs):
        """자막 전체를 바꾼다. 빈 문구·길이 0 이하는 버리고 시간순 정렬."""
        clean = sorted(([round(float(s), 3), round(float(e), 3), str(t).strip()] for s, e, t in subs
                        if str(t).strip() and float(e) > float(s)), key=lambda x: (x[0], x[1]))
        self.subtitles_edited, self.subtitle_edits = clean, {}


def relocated_path(path: Path, old_base: Path, new_base: Path) -> Path | None:
    """예전에 old_base 기준으로 있던 파일을 new_base 기준 같은 상대 위치에서 찾는다. 없으면 같은 이름을 new_base에서."""
    try:
        rel = Path(os.path.relpath(path, old_base))      # 다른 드라이브면 ValueError
        cand = (new_base / rel).resolve()
        if cand.is_file():
            return cand
    except ValueError:
        pass
    cand = new_base / path.name
    return cand if cand.is_file() else None


def moved_path(path: Path, project_dir: Path, sync_root: Path) -> Path | None:
    """없는 경로를 지금 위치 기준으로 다시 찾는다 (fix_moved_paths 설명 참고)."""
    parts = [x.lower() for x in path.parts]
    for anchor, base in ((project_dir.name, project_dir), (sync_root.name, sync_root)):
        if anchor.lower() in parts:
            i = len(parts) - 1 - parts[::-1].index(anchor.lower())
            cand = base.joinpath(*path.parts[i + 1:])
            if cand.is_file():
                return cand
    return None


def locate_source(source: str, sync_root: Path | None = None, size: int | None = None, dirs=()) -> Path | None:
    """프로젝트의 원본 영상 경로. 그 자리에 없으면 클라우드 폴더 기준으로 다시 찾고(다른 PC),
    그래도 없으면 dirs(이 PC에서 다른 원본이 있는 폴더 등)에서 같은 이름(size가 있으면 크기까지 같은) 파일을 찾는다."""
    p = Path(source)
    if p.is_file():
        return p
    root = sync_root or workspace().parent
    parts = [x.lower() for x in p.parts]
    if root.name.lower() in parts:
        i = len(parts) - 1 - parts[::-1].index(root.name.lower())
        cand = root.joinpath(*p.parts[i + 1:])
        if cand.is_file():
            return cand
    for d in dirs:
        cand = Path(d) / p.name
        try:
            if p.name and cand.is_file() and (not size or cand.stat().st_size == size):
                return cand
        except OSError:
            pass
    return None


def list_projects(extra_dirs=()) -> list[dict]:
    """작업 목록 [{"name", "source", "found"(이 PC에서 찾은 원본 경로 또는 None), "modified"}], 최근 수정 순.
    원본을 못 찾은 작업은 extra_dirs와 다른 작업의 원본이 있는 폴더에서 같은 이름·크기의 영상을 찾는다."""
    rows = []
    ws = workspace()
    for d in ws.iterdir() if ws.is_dir() else []:
        pf = d / "project.json"
        if not pf.is_file():
            continue
        try:
            data = json.loads(pf.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        src = data.get("source_video", "")
        rows.append(({"name": d.name, "source": src, "found": locate_source(src), "modified": pf.stat().st_mtime},
                     data.get("source_size")))
    dirs = list(dict.fromkeys([Path(x) for x in extra_dirs] + [r["found"].parent for r, _ in rows if r["found"]]))
    for r, size in rows:
        if not r["found"] and dirs:
            r["found"] = locate_source(r["source"], size=size, dirs=dirs)
    return sorted((r for r, _ in rows), key=lambda x: -x["modified"])


def same_file(a, b) -> bool:
    """경로가 같거나, 이름과 크기가 같으면 같은 파일로 본다 (다른 위치로 옮긴 경우)."""
    a, b = Path(a), Path(b)
    if a == b:
        return True
    try:
        return a.name == b.name and a.stat().st_size == b.stat().st_size
    except OSError:
        return a.name == b.name and not a.exists()     # 예전 경로가 사라졌으면 이름만으로


def default_style_file() -> Path:
    return workspace() / "subtitle_style.json"     # 모든 프로젝트에 쓰는 기본 자막 스타일


def load_default_style() -> dict:
    try:
        return json.loads(default_style_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_default_style(style: dict):
    f = default_style_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(style, ensure_ascii=False, indent=2), encoding="utf-8")


STYLE_PRESETS = "subtitle_styles.json"      # 이름 붙여 저장한 자막 스타일 {이름: 스타일}
LAYER_PRESETS = "layer_presets.json"        # 이름 붙여 저장한 자막 레이어(고정 문구 등) {이름: 레이어}


def _load_presets(file: str) -> dict[str, dict]:
    try:
        data = json.loads((workspace() / file).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_presets(file: str, presets: dict):
    f = workspace() / file
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(presets, ensure_ascii=False, indent=2), encoding="utf-8")


def _save_preset(file: str, name: str, value: dict, what: str):
    """같은 이름이 있으면 덮어쓴다."""
    name = name.strip()
    if not name:
        raise ValueError(f"{what} 이름을 입력하세요.")
    _write_presets(file, {**_load_presets(file), name: value})


def _delete_preset(file: str, name: str):
    presets = _load_presets(file)
    if presets.pop(name, None) is not None:
        _write_presets(file, presets)


def load_style_presets() -> dict[str, dict]:
    return _load_presets(STYLE_PRESETS)


def save_style_preset(name: str, style: dict):
    _save_preset(STYLE_PRESETS, name, style, "스타일")


def delete_style_preset(name: str):
    _delete_preset(STYLE_PRESETS, name)


def load_layer_presets() -> dict[str, dict]:
    return _load_presets(LAYER_PRESETS)


def save_layer_preset(name: str, layer: dict):
    """레이어 설정(문구·시간·강조색·효과·스타일)을 저장. id는 빼고 저장하고 불러올 때 새로 붙인다."""
    _save_preset(LAYER_PRESETS, name, {k: v for k, v in layer.items() if k != "id"}, "레이어")


def delete_layer_preset(name: str):
    _delete_preset(LAYER_PRESETS, name)
