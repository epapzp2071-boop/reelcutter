"""10ms 단위 음량 곡선(dB). 한 번만 ffmpeg로 계산해 .npy로 캐시한다."""
from pathlib import Path

import numpy as np

from core import ffmpeg_utils

SAMPLE_RATE = 16000
HOP = 0.01                       # 10ms
FLOOR_DB = -100.0


def decode_pcm(path: Path, ffmpeg: str | None = None) -> np.ndarray:
    """오디오를 16kHz 모노 float32 [-1, 1]로 디코딩."""
    exe = ffmpeg or ffmpeg_utils.ffmpeg_exe()
    import subprocess
    r = subprocess.run([exe, "-v", "error", "-i", str(path), "-vn", "-ac", "1", "-ar", str(SAMPLE_RATE),
                        "-f", "s16le", "-"], capture_output=True)
    if r.returncode != 0:
        raise ffmpeg_utils.FFmpegError("오디오 디코딩 실패:\n"
                                       + ffmpeg_utils.tail(r.stderr.decode("utf-8", "replace")))
    return np.frombuffer(r.stdout, dtype="<i2").astype(np.float32) / 32768.0


def db_curve(samples: np.ndarray, sr: int = SAMPLE_RATE, hop: float = HOP) -> np.ndarray:
    """프레임(hop초)별 RMS → dBFS. 마지막 남는 조각도 한 프레임으로 친다."""
    n = int(round(sr * hop))
    frames = int(np.ceil(len(samples) / n)) if len(samples) else 0
    pad = np.zeros(frames * n, dtype=np.float32)
    pad[:len(samples)] = samples
    rms = np.sqrt(np.mean(pad.reshape(frames, n) ** 2, axis=1))
    return np.maximum(20 * np.log10(np.maximum(rms, 1e-10)), FLOOR_DB).astype(np.float32)


def load_or_compute(video: Path, cache_dir: Path) -> np.ndarray:
    """cache_dir/loudness.npy가 원본보다 새로우면 재사용."""
    cache = Path(cache_dir) / "loudness.npy"
    if cache.exists() and cache.stat().st_mtime >= Path(video).stat().st_mtime:
        return np.load(cache)
    curve = db_curve(decode_pcm(video))
    cache.parent.mkdir(parents=True, exist_ok=True)
    np.save(cache, curve)
    return curve


def speech_level(curve: np.ndarray) -> float:
    """평소 말소리 음량: 거의 무음(-60dB 이하)을 뺀 프레임 dB의 중앙값."""
    voiced = curve[curve > -60]
    return float(np.median(voiced)) if len(voiced) else -30.0


def envelope(curve: np.ndarray, max_points: int = 4000, hop: float = HOP):
    """화면 표시용으로 줄인 (시간, dB 최댓값) 배열."""
    if len(curve) <= max_points:
        return np.arange(len(curve)) * hop, curve
    step = int(np.ceil(len(curve) / max_points))
    m = len(curve) // step * step
    peaks = curve[:m].reshape(-1, step).max(axis=1)
    return np.arange(len(peaks)) * step * hop, peaks
