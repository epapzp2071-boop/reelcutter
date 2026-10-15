"""릴스 템포(마 제거): 소리 크기 무음 + 자막 사이 틈, 릴스 구간마다."""
import numpy as np

from core.tempo import PRESETS, Tempo, gap_cuts, reel_cuts, silence_cuts


def curve_with_pauses():
    """0~10초: 말소리(-20dB), 3.0~3.6초·6.0~6.25초는 조용함(-70dB). 10ms 단위."""
    c = np.full(1000, -20.0, dtype=np.float32)
    c[300:360] = -70
    c[600:625] = -70
    return c


def test_silence_cuts_by_strength():
    c = curve_with_pauses()
    natural, fast, faster = (Tempo.from_preset(k) for k in ("natural", "fast", "faster"))
    assert silence_cuts(c, 0, 10, natural) == [(3.15, 3.45)]          # 0.6초 쉼만, 여유 0.15
    assert silence_cuts(c, 0, 10, fast) == [(3.08, 3.52)]             # 여유 0.08
    assert silence_cuts(c, 0, 10, faster) == [(3.05, 3.55), (6.05, 6.2)]   # 0.25초 쉼까지
    assert silence_cuts(c, 3.3, 10, fast) == [(3.3, 3.52)]             # 구간 밖은 잘라냄


def test_gap_cuts_between_subtitles():
    subs = [(1.0, 2.0, "가"), (2.1, 3.0, "나"), (4.0, 5.0, "다")]
    # 구간 0.5~6: 앞 0.5~0.92 / 2.0~2.1은 너무 짧아 남김 / 3.08~3.92 / 5.08~6
    assert gap_cuts(subs, 0.5, 6.0, 0.25, 0.08) == [(0.5, 0.92), (3.08, 3.92), (5.08, 6.0)]
    assert gap_cuts(subs, 1.0, 5.0, 0.25, 0.08) == [(3.08, 3.92)]    # 구간이 자막에 딱 맞으면 앞뒤는 없음
    assert gap_cuts([], 0, 5, 0.2, 0.05) == []                        # 자막 없으면 자막 기준 컷 없음
    assert gap_cuts([(1, 3, "a"), (2, 2.5, "겹침"), (3.2, 4, "b")], 1, 4, 0.1, 0.05) == [(3.05, 3.15)]


def test_reel_cuts_merges_all():
    c = curve_with_pauses()
    subs = [(0.0, 3.0, "앞"), (3.6, 9.0, "뒤")]
    t = Tempo.from_preset("fast")
    out = reel_cuts(c, subs, 0, 10, t, manual_cuts=[[8.0, 8.5]])
    assert out == [(3.08, 3.52), (8.0, 8.5), (9.08, 10.0)]
    assert reel_cuts(c, subs, 0, 10, Tempo.from_preset("natural")) == [(3.15, 3.45)]   # 자막 틈 끔
    assert Tempo.from_dict(t.to_dict()) == t and set(PRESETS) == {"natural", "fast", "faster"}


def test_positive_threshold_for_noisy_audio():
    """주변 잡음이 큰 영상: 말소리 -15dB, 쉬는 곳도 잡음 때문에 -18dB. 음수 기준으로는 못 자르고 양수 쪽으로 올려야 잘린다."""
    c = np.full(1000, -15.0, dtype=np.float32)
    c[300:360] = -18
    t = Tempo.from_preset("fast")
    assert silence_cuts(c, 0, 10, t) == []                                 # -25 dB: 잡음이 기준보다 커서 안 잘림
    t.threshold_db = 0.0                                                   # 말소리와 같은 크기까지 → 잡음 구간 잘림
    assert silence_cuts(c, 0, 10, t) == [(3.08, 3.52)]
    t.threshold_db = 5.0                                                   # 양수: 기준이 말소리보다 큼 → 전부 무음
    assert silence_cuts(c, 0, 10, t) == [(0.0, 10.0)]
