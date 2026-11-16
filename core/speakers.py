"""화자 나누기(추측): 자막 줄마다 목소리 높이(기본 주파수)를 재서 두 무리로 나눈다.
목소리 높이가 확실히 다른 두 사람(남녀 등)이면 잘 맞고, 비슷한 두 사람이면 틀릴 수 있다 → 결과는 '추측'으로 보여주고
편집 화면에서 줄마다 고칠 수 있게 한다. 인터넷·AI 없이 이 PC에서만 계산한다."""
import subprocess
from pathlib import Path

import numpy as np

from core import ffmpeg_utils

SR = 16000
FRAME = 0.04                         # 분석 창 40ms
HOP = 0.01
F_MIN, F_MAX = 70.0, 400.0           # 사람 목소리 높이 범위 (Hz)
PALETTE = ["#FFFFFF", "#FFE400", "#7FD6FF", "#FF9AC1"]


def decode(path: Path, start: float, end: float) -> np.ndarray:
    """[start, end] 구간 소리 (모노 16kHz, -1~1)."""
    r = subprocess.run([ffmpeg_utils.ffmpeg_exe(), "-v", "error", "-ss", f"{max(0.0, start):.3f}",
                        "-t", f"{max(0.01, end - start):.3f}", "-i", str(path), "-vn", "-ac", "1", "-ar", str(SR),
                        "-f", "s16le", "-"], capture_output=True)
    if r.returncode != 0:
        raise ffmpeg_utils.FFmpegError(r.stderr.decode("utf-8", "replace")[-500:])
    return np.frombuffer(r.stdout, dtype=np.int16).astype(np.float32) / 32768.0


def pitch_track(x: np.ndarray, sr: int = SR) -> np.ndarray:
    """프레임마다 목소리 높이(Hz). 목소리가 아닌 프레임(조용함·잡음)은 뺀다."""
    n, h = int(FRAME * sr), int(HOP * sr)
    if len(x) < n:
        return np.array([])
    frames = np.lib.stride_tricks.sliding_window_view(x, n)[::h]
    energy = np.sqrt((frames ** 2).mean(axis=1))
    loud = energy > max(1e-4, np.percentile(energy, 60) * 0.5)   # 이 줄에서 소리가 큰 쪽(말소리)만
    lo, hi = int(sr / F_MAX), int(sr / F_MIN)
    out = []
    win = np.hanning(n).astype(np.float32)
    for f in frames[loud]:
        f = (f - f.mean()) * win
        spec = np.fft.rfft(f, 2 * n)
        ac = np.fft.irfft(spec * np.conj(spec))[:n]
        if ac[0] <= 0:
            continue
        ac = ac / ac[0]
        lag = lo + int(np.argmax(ac[lo:hi]))
        if ac[lag] > 0.45:                                # 주기가 뚜렷해야 목소리
            out.append(sr / lag)
    return np.array(out)


def line_pitches(path: Path, lines, start: float, end: float) -> list[float | None]:
    """자막 줄 [(s, e, …)]마다 목소리 높이 중앙값 (Hz, 모르면 None). 소리는 구간 한 번만 읽는다."""
    x = decode(path, start, end)
    out = []
    for ln in lines:
        a, b = int((float(ln[0]) - start) * SR), int((float(ln[1]) - start) * SR)
        p = pitch_track(x[max(0, a):max(0, b)])
        out.append(float(np.median(p)) if len(p) >= 8 else None)
    return out


def split_two(pitches: list[float | None]) -> tuple[list[int | None], float]:
    """목소리 높이로 두 무리 (0 = 줄이 더 많은 쪽, 1 = 다른 쪽). 반환: (줄마다 무리, 두 무리 차이(반음)).
    차이가 작으면(약 2반음 미만) 한 사람이거나 비슷한 목소리라 믿기 어렵다."""
    vals = np.array([np.log2(p) * 12 for p in pitches if p])    # 반음 단위
    if len(vals) < 2:
        return [0 if p else None for p in pitches], 0.0
    c = np.percentile(vals, [25, 75]).astype(float)
    for _ in range(30):                                    # 1차원 k-평균 (k=2)
        lab = np.abs(vals[:, None] - c[None, :]).argmin(axis=1)
        new = np.array([vals[lab == k].mean() if (lab == k).any() else c[k] for k in (0, 1)])
        if np.allclose(new, c):
            break
        c = new
    gap = float(abs(c[1] - c[0]))
    lab = np.abs(vals[:, None] - c[None, :]).argmin(axis=1)
    major = 0 if (lab == 0).sum() >= (lab == 1).sum() else 1
    it = iter(lab)
    return [(0 if next(it) == major else 1) if p else None for p in pitches], gap


def guess(path: Path, lines, start: float, end: float) -> dict:
    """구간 자막 줄들의 화자 추측. 반환: {"groups": [0|1|None], "gap": 반음 차이, "pitches": [Hz|None], "sure": bool}."""
    pitches = line_pitches(path, lines, start, end)
    groups, gap = split_two(pitches)
    return {"groups": groups, "gap": round(gap, 1), "pitches": pitches,
            "sure": gap >= 3.0 and sum(1 for g in groups if g == 1) >= 1}


def default_speakers(base_color: str) -> list[dict]:
    """처음 켤 때 두 화자: 1 = 지금 자막 색, 2 = 노랑(지금 색이 노란 계열이면 하늘색)."""
    second = PALETTE[2] if base_color.upper() in ("#FFE400", "#FFFF00", "#FFD400") else PALETTE[1]
    return [{"id": "a", "name": "화자 1", "color": base_color}, {"id": "b", "name": "화자 2", "color": second}]
