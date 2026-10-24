"""캐시 정리: 미리보기·스타일 미리보기·썸네일 미리보기 등 다시 만들 수 있는 파일만 지운다.
내보낸 결과물(exports), project.json, 제작 기록, 엔딩에 쓰는 녹음은 절대 지우지 않는다."""
import json
import shutil
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from core import paths


@dataclass(frozen=True)
class Kind:
    key: str
    label: str
    help: str
    default: bool          # 정리 화면에서 처음부터 체크할지


KINDS = [
    Kind("preview", "편집 미리보기 영상", "미리보기 만들기로 만든 저해상도 영상. 다시 누르면 새로 만듭니다.", True),
    Kind("style_preview", "자막 스타일 미리보기 그림", "스타일을 바꿀 때마다 쌓이는 한 장면 그림. 필요할 때 다시 만듭니다.", True),
    Kind("thumb_preview", "썸네일 미리보기 그림", "썸네일 설정을 바꿀 때마다 쌓이는 그림 (저장한 썸네일은 그대로).", True),
    Kind("sub_audio", "자막 듣기 소리", "자막 편집에서 ▶ 듣기로 만든 짧은 소리 조각. 다시 누르면 새로 만듭니다.", True),
    Kind("voice_unused", "안 쓰는 녹음", "엔딩 멘트에 쓰지 않는 녹음 파일 (쓰고 있는 녹음은 남김).", True),
    Kind("temp", "남은 임시 폴더", "프로그램이 비정상 종료될 때 남은 작업용 임시 폴더.", True),
    Kind("loudness", "음량 분석 결과", "무음 컷 계산용. 지우면 다음에 영상을 불러올 때 다시 분석합니다(긴 영상은 수십 초).", False),
]
FOLDERS = {"preview": "preview", "style_preview": "style_preview", "thumb_preview": "thumb_preview",
           "sub_audio": "sub_audio"}


def _projects(workspace: Path):
    ws = Path(workspace)
    return [d for d in sorted(ws.iterdir()) if (d / "project.json").is_file()] if ws.is_dir() else []


def _used_voices(project_dir: Path) -> set[str]:
    """project.json(현재 설정)과 history.json(기록 당시 설정)에서 엔딩 목소리로 쓰는 파일."""
    used = set()
    for name in ("project.json", "history.json"):
        try:
            text = (project_dir / name).read_text(encoding="utf-8")
        except OSError:
            continue
        for v in _find_values(json.loads(text), "voice"):
            if v:
                used.add(Path(v).name.lower())
    return used


def _find_values(obj, key):
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k == key and isinstance(v, str):
                yield v
            else:
                yield from _find_values(v, key)
    elif isinstance(obj, list):
        for v in obj:
            yield from _find_values(v, key)


def _roots(workspace):
    """(작업물 위치, 캐시 위치). 작업물을 클라우드로 옮기면 캐시는 이 PC의 로컬 폴더에 따로 있다(core.paths)."""
    if workspace is not None:
        return Path(workspace), Path(workspace)
    return paths.workspace(), paths.cache_root()


def files(kind: str, workspace: Path | None = None) -> list[Path]:
    """이 종류로 지울 파일·폴더 목록."""
    out = []
    if kind == "temp":                                   # 1시간 넘은 것만 (지금 내보내는 중인 폴더는 건드리지 않게)
        old = time.time() - 3600
        return [p for p in Path(tempfile.gettempdir()).glob("reelcutter_*") if p.is_dir() and p.stat().st_mtime < old]
    ws, cr = _roots(workspace)
    if kind in FOLDERS or kind == "loudness":
        for d in [x for x in cr.iterdir() if x.is_dir()] if cr.is_dir() else []:
            if kind in FOLDERS:
                f = d / FOLDERS[kind]
                out += [p for p in f.iterdir() if p.is_file()] if f.is_dir() else []
            else:
                out += [p for p in [d / "loudness.npy"] if p.is_file()]
        return out
    for d in _projects(ws):
        if kind == "voice_unused":
            used = _used_voices(d)
            vd = d / "voice"
            out += [p for p in vd.iterdir() if p.is_file() and p.name.lower() not in used] if vd.is_dir() else []
    return out


def _size(p: Path) -> int:
    if p.is_dir():
        return sum(f.stat().st_size for f in p.rglob("*") if f.is_file())
    return p.stat().st_size


def usage(workspace: Path | None = None) -> dict:
    """{종류: (파일 수, 바이트)} + "exports": 내보낸 결과물(지우지 않음, 참고용)."""
    out = {}
    for k in KINDS:
        fs = files(k.key, workspace)
        out[k.key] = (len(fs), sum(_size(f) for f in fs))
    ex = [f for d in _projects(_roots(workspace)[0]) for f in (d / "exports").rglob("*") if f.is_file()]
    out["exports"] = (len(ex), sum(f.stat().st_size for f in ex))
    return out


def clear(kinds, workspace: Path | None = None) -> tuple[int, int]:
    """고른 종류를 지운다. 반환: (지운 수, 확보한 바이트). 사용 중이라 못 지운 파일은 건너뛴다."""
    n = freed = 0
    for kind in kinds:
        for p in files(kind, workspace):
            try:
                size = _size(p)
                shutil.rmtree(p) if p.is_dir() else p.unlink()
                n += 1
                freed += size
            except OSError:
                continue
    return n, freed


def human(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
