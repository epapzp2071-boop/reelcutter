import pytest

from core.timeline import keep_ranges, merge_cuts, remap, remap_sub, segment_cuts, segment_subs


def test_reference_cases():
    c = merge_cuts([(7.0, 7.8), (2.0, 3.5), (3.4, 4.0)])
    assert c == [(2.0, 4.0), (7.0, 7.8)]
    assert remap_sub(8.0, 9.0, c) == (5.2, 6.2)   # 컷 뒤 자막: 2.8초 당겨짐
    assert remap_sub(1.0, 3.0, c) == (1.0, 2.0)   # 컷에 걸친 자막: 끝이 잘림
    assert remap_sub(2.5, 3.5, c) is None         # 컷 안에 완전히 포함: 삭제
    assert remap_sub(6.5, 8.0, c) == (4.5, 5.2)   # 컷을 감싸는 자막: 길이 줄어듦
    assert remap(4.0, c) == 2.0 and remap(2.0, c) == 2.0
    assert segment_cuts(5, 9, c) == [(2.0, 2.8)]
    assert segment_cuts(3, 9, c) == [(0, 1.0), (4.0, 4.8)]


def test_merge_touching():
    assert merge_cuts([(1, 2), (2, 3)]) == [(1, 3)]


def test_keep_ranges():
    c = [(2.0, 4.0), (7.0, 7.8)]
    assert keep_ranges(0, 10, c) == [(0, 2.0), (4.0, 7.0), (7.8, 10)]
    assert keep_ranges(3, 9, c) == [(4.0, 7.0), (7.8, 9)]
    assert keep_ranges(5, 6, c) == [(5, 6)]


def test_segment_subs_and_keep_lengths_match():
    c = [(2.0, 4.0), (7.0, 7.8)]
    subs = [(1.0, 2.5, "a"), (4.5, 6.8, "b"), (8.0, 9.5, "c")]
    out = segment_subs(subs, 3, 9, c)
    # 구간 3~9, 컷 (0,1),(4,4.8) → 결과 길이 6-1.8 = 4.2초
    assert out == [(0.5, 2.8, "b"), (3.2, 4.2, "c")]
    total = sum(b - a for a, b in keep_ranges(3, 9, c))
    assert total == pytest.approx(4.2)
