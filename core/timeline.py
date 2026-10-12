"""컷 목록(EDL) 처리. 모든 시간은 원본 영상 기준 초(float)."""


def merge_cuts(cuts):
    """겹치거나 맞닿은 컷을 합치고 정렬한다."""
    out = []
    for a, b in sorted(cuts):
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [tuple(x) for x in out]


def remap(t, cuts):
    """원본 시간 t → 컷 적용 후 시간. 컷 안의 시점은 컷 시작점으로 붙인다. cuts는 merge_cuts 결과."""
    shift = 0.0
    for a, b in cuts:
        if t >= b:
            shift += b - a
        elif t > a:
            return a - shift
        else:
            break
    return t - shift


def remap_sub(start, end, cuts, min_dur=0.2):
    """자막 1개의 시간을 재계산. 너무 짧아지면(컷에 완전히 포함 등) None."""
    s, e = remap(start, cuts), remap(end, cuts)
    return None if e - s < min_dur else (round(s, 3), round(e, 3))


def segment_cuts(seg_s, seg_e, cuts):
    """릴스 구간 [seg_s, seg_e] 안의 컷만 남기고, 구간 시작을 0초로 옮긴다."""
    inner = [(max(a, seg_s) - seg_s, min(b, seg_e) - seg_s) for a, b in cuts if b > seg_s and a < seg_e]
    return [(a, b) for a, b in inner if b > a]


def keep_ranges(seg_s, seg_e, cuts):
    """구간 [seg_s, seg_e]에서 컷을 뺀 '남길 구간' 목록 (원본 기준 시간). 내보내기용."""
    keep, cur = [], seg_s
    for a, b in merge_cuts(cuts):
        if b <= seg_s or a >= seg_e:
            continue
        a, b = max(a, seg_s), min(b, seg_e)
        if a > cur:
            keep.append((round(cur, 3), round(a, 3)))
        cur = max(cur, b)
    if seg_e > cur:
        keep.append((round(cur, 3), round(seg_e, 3)))
    return keep


def total_cut(cuts):
    return sum(b - a for a, b in merge_cuts(cuts))


def segment_subs(subs, seg_s, seg_e, cuts, min_dur=0.2):
    """릴스 구간의 자막 계산 (5.3 순서).
    subs: [(start, end, text)] 원본 기준. 반환: [(start, end, text)] 구간 시작=0, 컷 적용 후."""
    inner_cuts = merge_cuts(segment_cuts(seg_s, seg_e, cuts))
    out = []
    for s, e, text in subs:
        if e <= seg_s or s >= seg_e:                         # ① 겹치는 자막만
            continue
        s2, e2 = max(s, seg_s) - seg_s, min(e, seg_e) - seg_s  # ② 구간 기준 이동 + 잘라냄
        r = remap_sub(s2, e2, inner_cuts, min_dur)              # ③ 컷 적용
        if r:
            out.append((r[0], r[1], text))
    return out
