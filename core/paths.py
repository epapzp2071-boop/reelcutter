"""작업물 저장 위치. 기본은 프로그램 폴더의 workspace/, 클라우드 동기화 폴더(원드라이브·구글 드라이브 등)로 바꿀 수 있다.
위치는 PC마다 다르므로(클라우드 폴더 경로가 다름) 이 PC의 .env(REELCUTTER_WORKSPACE)에 저장한다 — git에 올라가지 않는다.
미리보기 같은 캐시는 클라우드에 올리지 않도록, 작업 위치를 바꾸면 이 PC의 로컬 폴더(%LOCALAPPDATA%/ReelCutter/cache)에 둔다."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENV_FILE = ROOT / ".env"
WORKSPACE_KEY = "REELCUTTER_WORKSPACE"
CACHE_KEY = "REELCUTTER_CACHE"
EXPORT_KEY = "REELCUTTER_EXPORT_DIR"     # 내보낸 릴스를 둘 폴더 (비우면 작업 폴더의 exports/)


def export_root(project_dir: Path) -> Path:
    """내보내기 폴더. 이 PC의 .env에 정해 두면 그곳(릴스마다 하위 폴더), 아니면 <프로젝트>/exports."""
    v = os.environ.get(EXPORT_KEY, "").strip().strip('"')
    return Path(v) if v else Path(project_dir) / "exports"


def default_workspace() -> Path:
    return ROOT / "workspace"


def workspace() -> Path:
    v = os.environ.get(WORKSPACE_KEY, "").strip().strip('"')
    return Path(v) if v else default_workspace()


def is_custom_workspace() -> bool:
    return workspace().resolve() != default_workspace().resolve()


def workspace_ready() -> bool:
    """작업 폴더(또는 그 바로 위 폴더)가 지금 열리는지. 클라우드 폴더는 그 프로그램(구글 드라이브 등)이 꺼져 있으면
    드라이브째 사라진다 (예: G:\\내 드라이브가 없음) — 그때 새 작업을 만들거나 저장하면 안 된다."""
    ws = workspace()
    return ws.is_dir() or ws.parent.is_dir()


def cloud_app(ws: Path | None = None) -> tuple[str, Path] | None:
    """작업 폴더가 있는 클라우드 프로그램을 켜는 파일: (이름, 경로). 모르면 None."""
    s = str(ws or workspace()).lower()
    pf = Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
    local = Path(os.environ.get("LOCALAPPDATA", ""))
    cands = []
    if "드라이브" in s or ("drive" in s and "onedrive" not in s):
        cands.append(("구글 드라이브", pf / "Google" / "Drive File Stream" / "launch.bat"))
    if "onedrive" in s:
        cands += [("원드라이브", local / "Microsoft" / "OneDrive" / "OneDrive.exe"), ("원드라이브", pf / "Microsoft OneDrive" / "OneDrive.exe")]
    if "dropbox" in s:
        cands.append(("드롭박스", pf / "Dropbox" / "Client" / "Dropbox.exe"))
    return next(((n, p) for n, p in cands if p.is_file()), None)


def cache_root() -> Path:
    """다시 만들 수 있는 파일(미리보기·음량 분석 등) 위치. 기본 작업 위치면 예전처럼 작업 폴더 안."""
    v = os.environ.get(CACHE_KEY, "").strip().strip('"')
    if v:
        return Path(v)
    if is_custom_workspace():
        return Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "ReelCutter" / "cache"
    return workspace()


def save_env(key: str, value: str | None, env_file: Path | None = None):
    """.env의 key 줄을 바꾸거나 더한다(value가 None이면 지움). 지금 실행 중인 프로그램에도 바로 반영."""
    env_file = Path(env_file or ENV_FILE)
    lines = env_file.read_text(encoding="utf-8").splitlines() if env_file.exists() else []
    lines = [ln for ln in lines if not ln.strip().startswith(f"{key}=")]
    if value is not None:
        lines.append(f"{key}={value}")
        os.environ[key] = str(value)
    else:
        os.environ.pop(key, None)
    env_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
