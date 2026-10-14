import pytest

from core.compose import Insert, Overlay, Plan, from_dicts, is_image

CUTS = [(3.2, 4.2), (7.0, 7.5)]          # 구간 2~10: 본편 길이 8 - 1.5 = 6.5


def test_no_inserts_matches_keep_ranges():
    p = Plan(2, 10, CUTS)
    assert [(x.kind, x.a, x.b) for x in p.pieces] == [("main", 2, 3.2), ("main", 4.2, 7.0), ("main", 7.5, 10)]
    assert p.length == pytest.approx(6.5)
    assert p.out_of_orig(5.0) == pytest.approx(2.0)


def test_insert_splits_main_and_shifts():
    ins = [Insert("a.mp4", at=5.0, length=2.0)]        # 본편 2.0초 지점
    p = Plan(2, 10, CUTS, ins)
    assert [(x.kind, round(x.a, 3), round(x.b, 3)) for x in p.pieces] == [
        ("main", 2, 3.2), ("main", 4.2, 5.0), ("insert", 0, 2.0), ("main", 5.0, 7.0), ("main", 7.5, 10)]
    assert p.length == pytest.approx(8.5)
    assert p.out_of_orig(4.9) == pytest.approx(1.9)     # 넣은 곳 앞: 그대로
    assert p.out_of_orig(5.0) == pytest.approx(4.0)     # 넣은 곳: 넣은 영상 뒤
    assert p.out_of_orig(9.0) == pytest.approx(7.5)     # 본편 5.5 + 넣은 2초
    # 역변환: 릴스 시간 → 원본
    assert p.orig_of_out(1.0) == pytest.approx(3.0)     # 첫 조각(원본 2~3.2) 안
    assert p.orig_of_out(1.5) == pytest.approx(4.5)     # 컷(3.2~4.2) 건너뜀
    assert p.orig_of_out(2.5) == pytest.approx(5.0)     # 끼워넣은 영상 안 → 넣은 위치
    assert p.orig_of_out(4.5) == pytest.approx(5.5)


def test_insert_inside_cut_and_edges():
    p = Plan(2, 10, CUTS, [Insert("s.mp4", at=0, length=1), Insert("c.mp4", at=3.5, length=1),
                           Insert("e.mp4", at=99, length=1)])
    kinds = [(x.kind, x.index) for x in p.pieces]
    assert kinds[0] == ("insert", 0) and kinds[-1] == ("insert", 2)
    assert ("insert", 1) in kinds and kinds.index(("insert", 1)) == 2      # 컷 안 → 컷 자리(두 조각 사이)
    assert p.length == pytest.approx(9.5)


def test_events_split_around_insert():
    p = Plan(0, 10, [], [Insert("a.mp4", at=3.0, length=2.0)])
    out = p.map_events([(1.0, 2.5, "앞"), (2.5, 4.0, "걸침"), (5.0, 6.0, "뒤")])
    assert out == [(1.0, 2.5, "앞"), (2.5, 3.0, "걸침"), (5.0, 6.0, "걸침"), (7.0, 8.0, "뒤")]


def test_overlay_segments():
    p = Plan(0, 10, [(4.0, 5.0)], [Insert("a.mp4", at=6.0, length=2.0)])
    segs = p.overlay_segments(Overlay("b.mp4", start=3.0, end=8.0, src_in=1.0))
    # 본편 3~4 / (컷) / 4~5 → 본편 3~7, 끼워넣기 본편 5.0에서 나뉨
    assert segs == [(3.0, 5.0, 1.0), (7.0, 9.0, 3.0)]


def test_from_dicts_and_image():
    assert from_dicts(Insert, [{"file": "x.png", "at": 1, "length": 2, "모름": 0}])[0].length == 2
    assert is_image("사진.JPG") and not is_image("a.mp4")


def test_view_time_with_speed():
    p = Plan(0, 10, [], [Insert("a.mp4", at=4.0, length=2.0)], speed=2.0)
    assert p.length == pytest.approx(12.0) and p.view_length == pytest.approx(6.0)
    assert p.view_of_orig(5.0) == pytest.approx(3.5)            # (5 + 2) / 2
    assert p.orig_of_view(3.5) == pytest.approx(5.0)
