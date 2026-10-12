"""무음("마") 감지 → 컷 목록. 슬라이더용 빠른 계산(음량 곡선)과 ffmpeg silencedetect(검증용) 두 가지."""
import re
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np

from core import ffmpeg_utils
from core.waveform import HOP, speech_level


@dataclass
class SilenceParams:
    threshold_db: float = -25.0   # relative=True면 "말소리보다 몇 dB 낮으면 무음"
    relative: bool = True
    min_silence: float = 0.5
    padding: float = 0.15

    def to_dict(self):
        return asdict(self)


def absolute_threshold(curve: np.ndarray, p: SilenceParams) -> float:
    return speech_level(curve) + p.threshold_db if p.relative else p.threshold_db


def raw_silences(curve: np.ndarray, threshold: float, min_silence: float, hop: float = HOP):
    """threshold보다 조용한 프레임이 min_silence 이상 이어지는 구간 [(s, e)]."""
    quiet = np.concatenate([[False], curve < threshold, [False]])
    edges = np.flatnonzero(np.diff(quiet.astype(np.int8)))
    starts, ends = edges[0::2], edges[1::2]
    out = []
    for s, e in zip(starts, ends):
        if (e - s) * hop >= min_silence - 1e-9:
            out.append((round(s * hop, 3), round(e * hop, 3)))
    return out


def apply_padding(silences, padding: float):
    """[s + padding, e - padding], 길이 0 이하면 버림."""
    out = []
    for s, e in silences:
        a, b = round(s + padding, 3), round(e - padding, 3)
        if b > a:
            out.append((a, b))
    return out


def detect_from_curve(curve: np.ndarray, p: SilenceParams, hop: float = HOP):
    """슬라이더 변경 시 즉시 다시 계산하는 경로 (ffmpeg 재실행 없음)."""
    thr = absolute_threshold(curve, p)
    return apply_padding(raw_silences(curve, thr, p.min_silence, hop), p.padding)


_START = re.compile(r"silence_start:\s*(-?[\d.]+)")
_END = re.compile(r"silence_end:\s*(-?[\d.]+)")


def parse_silencedetect(stderr: str, duration: float | None = None):
    """ffmpeg silencedetect stderr → [(start, end)]. 끝까지 무음이면 duration으로 닫는다."""
    out, cur = [], None
    for line in stderr.splitlines():
        m = _START.search(line)
        if m:
            cur = max(0.0, float(m.group(1)))
            continue
        m = _END.search(line)
        if m and cur is not None:
            out.append((round(cur, 3), round(float(m.group(1)), 3)))
            cur = None
    if cur is not None and duration:
        out.append((round(cur, 3), round(duration, 3)))
    return out


def detect_ffmpeg(path: Path, threshold_db: float, min_silence: float, duration: float | None = None,
                  ffmpeg: str | None = None):
    """정확도 검증용. threshold_db는 절대값(dBFS)."""
    exe = ffmpeg or ffmpeg_utils.ffmpeg_exe()
    r = ffmpeg_utils.run([exe, "-hide_banner", "-nostats", "-i", Path(path), "-vn",
                          "-af", f"silencedetect=noise={threshold_db}dB:d={min_silence}",
                          "-f", "null", "-"])
    return parse_silencedetect(r.stderr, duration)
