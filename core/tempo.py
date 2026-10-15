"""릴스 템포: 마(말 없는 틈) 제거를 릴스마다, 자막을 다 만든 뒤 마지막에 정한다.
두 가지를 합친다.
  ① 소리 크기: 음량 곡선에서 말소리보다 조용한 구간 (core.silence와 같은 계산, 기준은 영상 전체 말소리)
  ② 자막 사이 빈 틈: 자막과 자막 사이(말이 없는 시간)를 자막 시간으로 자른다 — 자막이 정확하면 소리 크기보다 촘촘하게 자를 수 있다
모두 원본 기준 컷 목록을 돌려준다 (원칙 1). 실제 자르기는 내보낼 때 한 번."""
from dataclasses import asdict, dataclass, fields

import numpy as np

from core.silence import SilenceParams, absolute_threshold, raw_silences
from core.timeline import merge_cuts
from core.waveform import HOP

PRESETS = {
    "natural": {"label": "자연스럽게", "threshold_db": -25.0, "min_silence": 0.5, "padding": 0.15,
                "sub_gaps": False, "gap_min": 0.4, "gap_pad": 0.12},
    "fast": {"label": "빠르게", "threshold_db": -25.0, "min_silence": 0.3, "padding": 0.08,
             "sub_gaps": True, "gap_min": 0.25, "gap_pad": 0.08},
    "faster": {"label": "아주 빠르게", "threshold_db": -22.0, "min_silence": 0.2, "padding": 0.05,
               "sub_gaps": True, "gap_min": 0.15, "gap_pad": 0.05},
}
DEFAULT_PRESET = "fast"


@dataclass
class Tempo:
    preset: str = DEFAULT_PRESET       # natural | fast | faster | custom(직접 조절)
    threshold_db: float = -25.0        # 말소리보다 이만큼 조용하면 무음
    min_silence: float = 0.3           # 이 길이 이상 조용해야 자름
    padding: float = 0.08              # 무음 컷 앞뒤 여유
    sub_gaps: bool = True              # 자막 사이 빈 틈도 자르기
    gap_min: float = 0.25              # 이보다 짧은 틈은 남김 (여유를 뺀 뒤 길이)
    gap_pad: float = 0.08              # 자막 앞뒤 여유 (말끝·말머리 보호)

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict | None) -> "Tempo":
        names = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in (d or {}).items() if k in names})

    @classmethod
    def from_preset(cls, name: str) -> "Tempo":
        p = {k: v for k, v in PRESETS[name].items() if k != "label"}
        return cls(preset=name, **p)


def silence_cuts(curve: np.ndarray, seg_s: float, seg_e: float, t: Tempo, hop: float = HOP):
    """구간 안의 소리 크기 기준 무음 컷 (기준 dB는 영상 전체 말소리 음량에서 정한다)."""
    thr = absolute_threshold(curve, SilenceParams(t.threshold_db, True, t.min_silence, t.padding))
    a, b = max(0, int(seg_s / hop)), min(len(curve), int(np.ceil(seg_e / hop)))
    off = a * hop
    raw = [(float(s) + off, float(e) + off) for s, e in raw_silences(curve[a:b], thr, t.min_silence, hop)]
    out = []
    for (rs, re_), (s, e) in zip(raw, [(s + t.padding, e - t.padding) for s, e in raw]):
        if rs <= seg_s + hop:                           # 구간 처음·끝에 닿은 무음은 그쪽 여유가 필요 없다 (앞뒤에 말이 없음)
            s = seg_s
        if re_ >= seg_e - hop:
            e = seg_e
        s, e = max(s, seg_s), min(e, seg_e)
        if e - s > 1e-6:
            out.append((round(s, 3), round(e, 3)))
    return out


def gap_cuts(subs, seg_s: float, seg_e: float, gap_min: float, pad: float):
    """자막과 자막 사이(그리고 구간 처음·끝의 자막 없는 부분)를 자른다. 자막 앞뒤로 pad만큼은 남긴다."""
    inside = sorted((float(x[0]), float(x[1])) for x in subs if x[1] > seg_s and x[0] < seg_e)
    if not inside:
        return []
    cuts, prev = [], seg_s - pad
    for s, e in inside:
        a, b = max(seg_s, prev + pad), s - pad
        if b - a >= gap_min:
            cuts.append((round(a, 3), round(b, 3)))
        prev = max(prev, e)
    a = prev + pad
    if seg_e - a >= gap_min:
        cuts.append((round(a, 3), round(seg_e, 3)))
    return cuts


def reel_cuts(curve, subs, seg_s: float, seg_e: float, t: Tempo, manual_cuts=()):
    """이 릴스에 적용할 컷 = 무음 컷 ∪ 자막 사이 틈 ∪ 직접 지운 구간 (원본 기준, 병합)."""
    auto = silence_cuts(curve, seg_s, seg_e, t) if curve is not None and len(curve) else []
    if t.sub_gaps:
        auto += gap_cuts(subs, seg_s, seg_e, t.gap_min, t.gap_pad)
    return merge_cuts([tuple(c) for c in auto] + [tuple(c) for c in manual_cuts])
