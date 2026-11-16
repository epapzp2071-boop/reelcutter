"""릴스 템포: 마(말 없는 틈) 제거를 릴스마다, 자막을 다 만든 뒤 마지막에 정한다.
두 가지를 합친다.
  ① 소리 크기: 음량 곡선에서 말소리보다 조용한 구간 (core.silence와 같은 계산, 기준은 영상 전체 말소리)
  ② 자막 사이 빈 틈: 자막과 자막 사이(말이 없는 시간)를 자막 시간으로 자른다 — 자막이 정확하면 소리 크기보다 촘촘하게 자를 수 있다
모두 원본 기준 컷 목록을 돌려준다 (원칙 1). 실제 자르기는 내보낼 때 한 번."""
import re
from dataclasses import asdict, dataclass, fields
from difflib import SequenceMatcher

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
    cut_removed: bool = True           # 자막에서 지운 말(줄 앞·뒤)은 소리도 자르기
    protect_db: float = 16.0           # 말소리 보호 범위: 그 줄 목소리보다 이만큼 작은 소리까지 말로 봄 (작을수록 많이 자름)
    protect_subs: bool = True          # 자막 줄의 말소리(그 줄 목소리 크기 기준)는 무음 기준에 걸려도 자르지 않기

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


LINE_DB = 20.0          # 자막 한 줄 안에서 그 줄 목소리(최고 음량)보다 이만큼 이상 작으면 '말 사이 틈'으로 본다


def subtract(cuts, keep, min_len: float = 0.05):
    """컷에서 keep 구간들을 뺀다. 남는 조각이 min_len보다 짧으면 버린다."""
    keep = merge_cuts(tuple(k) for k in keep)
    out = []
    for a, b in cuts:
        cur = a
        for s, e in keep:
            if e <= cur or s >= b:
                continue
            if s - cur >= min_len:
                out.append((round(cur, 3), round(s, 3)))
            cur = max(cur, e)
        if b - cur >= min_len:
            out.append((round(cur, 3), round(b, 3)))
    return out


def speech_in_subs(curve, subs, seg_s: float, seg_e: float, join: float = 0.3, pad: float = 0.05,
                   line_db: float = LINE_DB, hop: float = HOP):
    """자막 줄마다 그 줄의 목소리 크기를 기준으로 찾은 말소리 구간 (원본 기준).
    작게 말하는 사람의 줄도 그 사람 목소리 기준이라 무음으로 잘리지 않는다. 줄 안의 말 사이 틈(join보다 긴)은 빠진다."""
    runs = []
    for x in subs:
        s, e = max(float(x[0]), seg_s), min(float(x[1]), seg_e)
        a, b = max(0, int(s / hop)), min(len(curve), int(np.ceil(e / hop)))
        part = curve[a:b]
        if len(part) < 2:
            continue
        on = part > np.percentile(part, 98) - line_db
        edges = np.flatnonzero(np.diff(np.r_[0, on.astype(np.int8), 0]))
        runs += [((a + i) * hop - pad, (a + j) * hop + pad) for i, j in zip(edges[::2], edges[1::2])]
    out = []
    for s, e in sorted(runs):                          # 짧은 틈은 이어 붙인다 (그만큼은 어차피 안 자름)
        if out and s - out[-1][1] < join:
            out[-1][1] = max(out[-1][1], e)
        else:
            out.append([s, e])
    return [(round(s, 3), round(e, 3)) for s, e in out]


def _compact(text: str) -> str:
    return re.sub(r"[\s|*.,!?~…·'\"]", "", text or "")


def speech_chunks(curve, s: float, e: float, line_db: float = LINE_DB, join: float = 0.12, hop: float = HOP):
    """한 줄 [s, e] 안의 말소리 덩어리 [(시작, 끝)] (그 줄 목소리 기준, join보다 짧은 끊김은 이어 붙임)."""
    a, b = max(0, int(s / hop)), min(len(curve), int(np.ceil(e / hop)))
    part = curve[a:b]
    if len(part) < 2:
        return []
    on = part > np.percentile(part, 98) - line_db
    edges = np.flatnonzero(np.diff(np.r_[0, on.astype(np.int8), 0]))
    out = []
    for i, j in zip(edges[::2], edges[1::2]):
        x, y = (a + i) * hop, (a + j) * hop
        if out and x - out[-1][1] < join:
            out[-1][1] = y
        else:
            out.append([x, y])
    return [(float(x), float(y)) for x, y in out if y - x >= 0.04]


def _split_at(chunks, frac: float, tol: float = 0.2):
    """말소리 덩어리 사이 틈 중, 앞쪽 말 시간 비율이 frac에 가장 가까운 틈 (gap_start, gap_end). 멀면 None."""
    total = sum(y - x for x, y in chunks)
    if total <= 0 or len(chunks) < 2:
        return None
    best, acc = None, 0.0
    for (x0, y0), (x1, _) in zip(chunks, chunks[1:]):   # 비율이 가깝고 길게 쉰 틈일수록 말이 끊긴 곳
        acc += y0 - x0
        d = abs(acc / total - frac)
        score = (x1 - y0) * (1 - d / tol)
        if d <= tol and (best is None or score > best[0]):
            best = (score, float(y0), float(x1))
    return (best[1], best[2]) if best else None


DRAWN = ("..", "…", "~")      # 인식기가 말을 길게 늘인 곳에 붙이는 표시 (예: '이제..')
DRAWN_WEIGHT = 3.0            # 늘인 말은 글자 수보다 길게 걸리므로 시간 비율을 계산할 때 이만큼 무겁게


def _chars_with_weight(text: str):
    """줄 문구 → [(글자, 무게)] (띄어쓰기·문장부호 뺌, 길게 늘인 낱말은 무겁게)."""
    out = []
    for tok in (text or "").split():
        w = DRAWN_WEIGHT if any(m in tok for m in DRAWN) else 1.0
        out += [(c, w) for c in _compact(tok)]
    return out


def _gaps(chunks):
    """말소리 덩어리 사이 틈 [(앞쪽 말 시간 비율, 틈 시작, 틈 끝)]."""
    total = sum(y - x for x, y in chunks)
    out, acc = [], 0.0
    for (x0, y0), (x1, _) in zip(chunks, chunks[1:]):
        acc += y0 - x0
        out.append((acc / total if total else 0.0, float(y0), float(x1)))
    return out


def _best_gap(gaps, frac: float, tol: float = 0.2):
    """비율이 frac에 가깝고 길게 쉰 틈 (말이 끊긴 곳). 멀면 None."""
    best = None
    for g in gaps:
        d = abs(g[0] - frac)
        score = (g[2] - g[1]) * (1 - d / tol)
        if d <= tol and (best is None or score > best[0]):
            best = (score, g)
    return best[1] if best else None


FILLERS = ("어", "음", "으", "아", "에", "엄", "흠")        # 뜻 없이 내는 소리 (말버릇)


def _bare(tok: str) -> str:
    return re.sub(r"[.,!?~…·'\"]", "", tok)


def is_drawn(tok: str) -> bool:
    return any(m in tok for m in DRAWN) and bool(_bare(tok))


def is_filler(tok: str, words=FILLERS) -> bool:
    """말버릇: 길게 늘인 말('이제..', '그..') 또는 뜻 없는 소리('어', '음')."""
    return is_drawn(tok) or _bare(tok) in words


def is_filler_line(text: str) -> bool:
    toks = (text or "").split()
    return bool(toks) and all(is_filler(t) for t in toks)


def strip_fillers(subs, seg_s: float, seg_e: float, words=FILLERS):
    """구간 자막에서 말버릇 낱말을 뺀다 (지운 말은 템포에서 소리도 잘림). 반환: (새 전체 자막, 뺀 낱말 수).
    말버릇만 있던 줄은 줄째 지운다. 줄바꿈 표시(|, ||)는 남긴다."""
    out, n = [], 0
    for x in subs:
        s, e, text = float(x[0]), float(x[1]), x[2]
        if not (e > seg_s and s < seg_e):
            out.append(tuple(x))
            continue
        toks = text.split(" ")
        keep = [t for t in toks if not (t.strip() and t.strip() not in ("|", "||") and is_filler(t.strip(), words))]
        n += len(toks) - len(keep)
        new = re.sub(r"\s+", " ", " ".join(keep)).strip(" |")
        if new:
            out.append((s, e, new))
    return out, n


def deleted_spans(orig_subs, edited_subs, seg_s: float, seg_e: float):
    """원래 자막(SRT)과 고친 자막을 구간 전체로 맞춰 보고, 지운 말을 줄마다 [(줄 번호, 앞 비율, 뒤 비율)]로.
    줄을 나누거나 시간을 바꿔도(캡컷 가져오기 등) 글자로 맞추므로 상관없다. 줄 전체를 지운 경우는 뺀다."""
    lines = [o for o in orig_subs if float(o[1]) > seg_s and float(o[0]) < seg_e]
    chars, owner = [], []
    for li, o in enumerate(lines):
        cw = _chars_with_weight(o[2])
        chars += cw
        owner += [(li, k) for k in range(len(cw))]
    now = "".join(_compact(x[2]) for x in sorted(edited_subs, key=lambda x: (x[0], x[1]))
                  if float(x[1]) > seg_s and float(x[0]) < seg_e)
    orig = "".join(c for c, _ in chars)
    if not orig or not now:
        return lines, []
    m = SequenceMatcher(None, orig, now, autojunk=False)
    if m.ratio() < 0.5:
        return lines, []
    spans = []
    for op, i1, i2, j1, j2 in m.get_opcodes():
        if op == "delete" or (op == "replace" and (j2 - j1) * 3 <= i2 - i1):
            k = i1
            while k < i2:                                # 줄 경계에서 나눈다
                li = owner[k][0]
                end = k
                while end < i2 and owner[end][0] == li:
                    end += 1
                spans.append((li, owner[k][1], owner[end - 1][1] + 1))
                k = end
    out = []
    for li, a, b in spans:
        cw = _chars_with_weight(lines[li][2])
        n = len(cw)
        if b - a < 2 and not any(cw[q][1] > 1 for q in range(a, b)):   # 한 글자(조사 등)는 무시
            continue
        if a == 0 and b == n and not is_filler_line(lines[li][2]):   # 줄 전체 → 화면에서만 뺀 것일 수 있음
            continue
        tot = sum(w for _, w in cw)
        out.append((li, sum(w for _, w in cw[:a]) / tot, sum(w for _, w in cw[:b]) / tot, a == 0, b == n))
    return lines, out


def _speech_between(chunks, a: float, b: float) -> float:
    return sum(max(0.0, min(y, b) - max(x, a)) for x, y in chunks)


def removed_word_cuts(curve, orig_subs, edited_subs, seg_s: float, seg_e: float, pad: float = 0.04):
    """자막에서 지운 말(줄 앞·가운데·뒤)의 말소리도 자른다.
    지운 말의 위치·길이를 글자 비율(늘인 말은 무겁게)로 짐작하고, '말 사이 틈'에서 자르는 후보 중
    잘리는 말소리 길이가 짐작과 가장 비슷한 것을 고른다. 맞는 후보가 없으면 자르지 않는다 (남기는 게 안전)."""
    lines, spans = deleted_spans(orig_subs, edited_subs, seg_s, seg_e)
    out = []
    for li, fa, fb, head, tail in spans:
        s, e = float(lines[li][0]), float(lines[li][1])
        if head and tail:                                # 말버릇만 있던 줄을 통째로 지움 → 줄 전체
            out.append((max(s, seg_s), min(e, seg_e)))
            continue
        chunks = speech_chunks(curve, s, e)
        gaps = _gaps(chunks)
        total = sum(y - x for x, y in chunks)
        if not gaps or total <= 0:
            continue
        want = (fb - fa) * total                         # 지운 말이 차지할 말소리 시간 (짐작)
        if head:
            cands = [(s, g[2] - pad, g[2] - g[1]) for g in gaps]
        elif tail:
            cands = [(g[1] + pad, e, g[2] - g[1]) for g in gaps]
        else:
            cands = [(ga[1] + pad, gb[2] - pad, min(ga[2] - ga[1], gb[2] - gb[1]))
                     for i, ga in enumerate(gaps) for gb in gaps[i + 1:]]
        best = None
        for a, b, gap in cands:
            got = _speech_between(chunks, a, b)
            if got <= 0:
                continue
            r = got / want
            if not (0.35 <= r <= 2.2):                   # 너무 많이/적게 잘리면 다른 말까지 자르는 것
                continue
            mid = (_speech_between(chunks, s, a) + got / 2) / total     # 자르는 곳의 위치도 짐작과 가까워야
            if abs(mid - (fa + fb) / 2) > 0.25:
                continue
            cost = abs(np.log(r)) + 2 * abs(mid - (fa + fb) / 2) - 0.3 * min(gap, 0.6)
            if best is None or cost < best[0]:
                best = (cost, a, b)
        if best:
            out.append((max(best[1], seg_s), min(best[2], seg_e)))
    return [(round(a, 3), round(b, 3)) for a, b in out if b - a > 0.05]


def _at_speech(chunks, frac: float, snap: float = 0.15) -> float:
    """말소리 덩어리에서 말 시간 비율 frac 지점 (가까운 말 사이 틈이 있으면 그 틈 끝으로)."""
    total = sum(y - x for x, y in chunks)
    want, acc = frac * total, 0.0
    for i, (x, y) in enumerate(chunks):
        if acc + (y - x) >= want:
            t = x + (want - acc)
            if t - x <= snap * total and i > 0:          # 덩어리 시작 근처 → 앞 틈 끝(말 시작)으로
                return x
            if y - t <= snap * total and i + 1 < len(chunks):
                return chunks[i + 1][0]
            return t
        acc += y - x
    return chunks[-1][1]


def retime_subs(curve, orig_subs, edited_subs, seg_s: float, seg_e: float, lead: float = 0.05):
    """자막 시간을 말소리에 맞춘다 (구간 안). 원래 자막 줄마다:
      - 첫 줄 시작을 실제 말이 시작하는 곳으로 (지운 앞말·앞쪽 마는 건너뜀)
      - 한 줄을 여러 줄로 나눴으면 나눈 지점을 글자 수 비율 → 말소리 시간 비율로 (말 사이 틈에 맞춤)
    끝은 다음 줄 시작에 이어 둔다. 반환: (새 전체 자막, 바뀐 줄 수)."""
    edited = [list(x) for x in sorted(edited_subs, key=lambda x: (x[0], x[1]))]
    groups = [(float(o[0]), float(o[1]), o[2]) for o in orig_subs] or              [(float(x[0]), float(x[1]), x[2]) for x in edited]
    changed = 0
    for s, e, text in groups:
        if e <= seg_s or s >= seg_e:
            continue
        mine = [x for x in edited if s <= (x[0] + x[1]) / 2 <= e]
        chunks = speech_chunks(curve, s, e)
        if not mine or not chunks:
            continue
        orig, now = _compact(text), _compact(" ".join(x[2] for x in mine))
        head = tail = 0
        if orig and now and orig != now:                 # 앞·뒤에서 지운 말만큼 말소리를 건너뛴다
            m = SequenceMatcher(None, orig, now, autojunk=False)
            bl = [b for b in m.get_matching_blocks() if b.size]
            if bl and m.ratio() >= 0.5:
                head = bl[0].a if bl[0].b == 0 else 0
                tail = len(orig) - (bl[-1].a + bl[-1].size) if bl[-1].b + bl[-1].size == len(now) else 0
        if head >= 2 and (g := _split_at(chunks, head / len(orig))):
            chunks = [c for c in chunks if c[0] >= g[1] - 1e-6]
        if tail >= 2 and (g := _split_at(chunks, 1 - tail / len(orig))):
            chunks = [c for c in chunks if c[1] <= g[0] + 1e-6]
        if not chunks:
            continue
        starts = [max(s, chunks[0][0] - lead)]
        n = [max(1, len(_compact(x[2]))) for x in mine]
        tot = sum(n)
        for i in range(1, len(mine)):
            starts.append(max(starts[-1] + 0.2, _at_speech(chunks, sum(n[:i]) / tot) - lead))
        for i, x in enumerate(mine):
            new_s = round(starts[i], 3)
            new_e = round(starts[i + 1], 3) if i + 1 < len(mine) else x[1]
            if new_e - new_s < 0.2:
                continue
            if abs(new_s - x[0]) > 0.01 or abs(new_e - x[1]) > 0.01:
                changed += 1
            x[0], x[1] = new_s, new_e
    return [tuple(x) for x in edited], changed


def reel_cuts(curve, subs, seg_s: float, seg_e: float, t: Tempo, manual_cuts=(), orig_subs=None):
    """이 릴스에 적용할 컷 = 무음 컷 ∪ 자막 사이 틈 ∪ 직접 지운 구간 (원본 기준, 병합).
    protect_subs면 무음 컷이 자막 줄의 말소리를 피한다 — 말 사이 마는 자르고 말은 남긴다 (직접 지운 구간은 그대로)."""
    auto = silence_cuts(curve, seg_s, seg_e, t) if curve is not None and len(curve) else []
    if t.protect_subs and auto:
        inside = [x for x in subs if x[1] > seg_s and x[0] < seg_e]
        auto = subtract(auto, speech_in_subs(curve, inside, seg_s, seg_e, join=t.min_silence, line_db=t.protect_db))
    if t.cut_removed and orig_subs and curve is not None and len(curve):
        auto += removed_word_cuts(curve, orig_subs, subs, seg_s, seg_e)
    if t.sub_gaps:
        auto += gap_cuts(subs, seg_s, seg_e, t.gap_min, t.gap_pad)
    return merge_cuts([tuple(c) for c in auto] + [tuple(c) for c in manual_cuts])
