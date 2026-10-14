"""ffmpeg / ffprobe 호출 공통 처리. 항상 인자 리스트 + utf-8로 호출한다."""
import json
import shutil
import subprocess
from pathlib import Path

INSTALL_HINT = "ffmpeg를 찾을 수 없습니다. 터미널에서 `winget install Gyan.FFmpeg`로 설치한 뒤 프로그램을 다시 시작하세요."


class FFmpegError(RuntimeError):
    """ffmpeg 실행 실패. 메시지에 stderr 마지막 20줄을 담는다."""


def find_tool(name: str, override: str | None = None) -> str:
    exe = override or shutil.which(name)
    if not exe:
        raise FFmpegError(INSTALL_HINT)
    return exe


def ffmpeg_exe() -> str:
    return find_tool("ffmpeg")


def ffprobe_exe() -> str:
    return find_tool("ffprobe")


def tail(text: str, n: int = 20) -> str:
    return "\n".join((text or "").splitlines()[-n:])


def run(args: list, cwd: Path | None = None, check: bool = True) -> subprocess.CompletedProcess:
    """args[0]은 실행파일. 실패하면 stderr 마지막 20줄로 FFmpegError."""
    r = subprocess.run([str(a) for a in args], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", cwd=str(cwd) if cwd else None)
    if check and r.returncode != 0:
        raise FFmpegError(f"ffmpeg 실행 실패 (코드 {r.returncode}):\n{tail(r.stderr)}")
    return r


def probe(path: Path) -> dict:
    r = run([ffprobe_exe(), "-v", "error", "-print_format", "json",
             "-show_format", "-show_streams", Path(path)])
    return json.loads(r.stdout)


def media_info(path: Path) -> dict:
    """duration(초), width, height, fps, has_audio."""
    p = probe(path)
    v = next((s for s in p.get("streams", []) if s.get("codec_type") == "video"), None)
    a = next((s for s in p.get("streams", []) if s.get("codec_type") == "audio"), None)
    fps = None
    if v and v.get("avg_frame_rate") and v["avg_frame_rate"] != "0/0":
        n, d = v["avg_frame_rate"].split("/")
        fps = float(n) / float(d) if float(d) else None
    return {
        "duration": round(float(p.get("format", {}).get("duration", 0.0)), 3),
        "width": int(v["width"]) if v else None,
        "height": int(v["height"]) if v else None,
        "fps": fps,
        "has_audio": a is not None,
        "color_transfer": (v or {}).get("color_transfer"),
        "color_primaries": (v or {}).get("color_primaries"),
        "color_space": (v or {}).get("color_space"),
        "rotation": _rotation(v),
    }


HDR_TRANSFERS = ("arib-std-b67", "smpte2084")          # HLG(휴대폰 HDR), PQ(HDR10)


def is_hdr(info: dict) -> bool:
    return info.get("color_transfer") in HDR_TRANSFERS


def _rotation(v) -> int:
    """휴대폰 영상의 회전 정보(도). 없으면 0."""
    for sd in (v or {}).get("side_data_list", []) or []:
        if "rotation" in sd:
            return int(sd["rotation"])
    try:
        return int((v or {}).get("tags", {}).get("rotate", 0))
    except ValueError:
        return 0
