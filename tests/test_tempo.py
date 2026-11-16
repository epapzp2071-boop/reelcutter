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



def test_subtract():
    from core.tempo import subtract
    assert subtract([(0.0, 10.0)], [(1.0, 2.0), (5.0, 6.0)]) == [(0.0, 1.0), (2.0, 5.0), (6.0, 10.0)]
    assert subtract([(1.2, 1.5)], [(1.0, 2.0)]) == []
    assert subtract([(2.0, 2.03)], [(1.0, 1.5)]) == []                 # 너무 짧은 컷은 버린다


def _curve(levels, hop):
    """[(길이 초, dB)] → 음량 곡선."""
    import numpy as np
    return np.concatenate([np.full(int(round(d / hop)), db, dtype=float) for d, db in levels])


def test_quiet_speaker_not_cut():
    """무음 기준을 높여도(작게 말하는 사람의 말이 기준 아래) 그 자막 줄의 말소리는 남고, 말 사이 마는 잘린다."""
    from core.tempo import Tempo, reel_cuts
    from core.waveform import HOP
    # 0~2 큰 목소리 | 2~3 마 | 3~5 작은 목소리 | 5~6 마 | 6~8 큰 목소리, 배경 잡음 -60
    curve = _curve([(2, -10), (1, -60), (2, -35), (1, -60), (2, -10)], HOP)
    subs = [(0.0, 2.5, "크게"), (2.5, 5.5, "작게"), (5.5, 8.0, "크게2")]
    t = Tempo(preset="custom", threshold_db=0.0, min_silence=0.3, padding=0.05, sub_gaps=False)
    off = reel_cuts(curve, subs, 0.0, 8.0, Tempo(**{**t.to_dict(), "protect_subs": False}))
    assert any(a <= 3.5 and b >= 4.5 for a, b in off)                 # 끄면 작은 목소리까지 잘림
    on = reel_cuts(curve, subs, 0.0, 8.0, t)
    assert not any(a < 4.9 and b > 3.1 for a, b in on)                  # 작은 목소리는 남김
    assert any(a <= 2.2 and b >= 2.8 for a, b in on)                   # 마는 그대로 자름
    assert any(a <= 5.2 and b >= 5.8 for a, b in on)
    assert Tempo.from_dict({"preset": "fast"}).protect_subs            # 예전에 저장한 설정도 기본으로 보호


def _talk():
    """0~0.8 '그래요' | 0.8~2.5 마 | 2.5~4.5 말 | 4.5~5 짧은 숨 | 5~7 말 (배경 -60)."""
    from core.waveform import HOP
    return _curve([(0.8, -10), (1.7, -60), (2.0, -10), (0.5, -60), (2.0, -10)], HOP)


def test_removed_word_cut():
    """원래 자막 '그래요 여초회사 그거인 거 같다'에서 '그래요'를 지우면 그 말소리(앞 덩어리)를 자른다."""
    from core.tempo import removed_word_cuts
    orig = [(0.0, 7.0, "그래요 여초회사 그거인 거 같다 진짜로 그래요")]
    cut = removed_word_cuts(_talk(), orig, [(0.0, 7.0, "여초회사 그거인 거 같다 진짜로 그래요")], 0.0, 7.0)
    assert len(cut) == 1 and cut[0][0] == 0.0 and 2.3 < cut[0][1] < 2.5
    assert removed_word_cuts(_talk(), orig, [(0.0, 7.0, orig[0][2])], 0.0, 7.0) == []            # 안 지웠으면 그대로
    assert removed_word_cuts(_talk(), orig, [(0.0, 7.0, "완전히 다른 문장")], 0.0, 7.0) == []       # 다시 쓴 줄은 건드리지 않음


def test_retime_subs():
    """줄 시작은 말 시작으로, 나눈 줄의 경계는 말 사이 틈으로."""
    from core.tempo import retime_subs
    orig = [(0.0, 7.0, "그래요 여초회사 그거 진짜로 같다")]
    edited = [(0.0, 3.5, "여초회사 그거"), (3.5, 7.0, "진짜로 같다")]
    new, n = retime_subs(_talk(), orig, edited, 0.0, 7.0)
    assert n == 2
    assert 2.4 <= new[0][0] <= 2.5                       # '그래요'와 마를 건너뛴 말 시작
    assert 4.9 <= new[1][0] <= 5.0 and new[0][1] == new[1][0]   # 숨 쉰 곳에서 나뉨
    assert retime_subs(_talk(), orig, new, 0.0, 7.0)[1] == 0     # 다시 눌러도 그대로


def test_middle_word_cut():
    """줄 가운데에서 지운 늘인 말('이제..')도 그 앞뒤 말 사이 틈에서 자른다."""
    from core.tempo import removed_word_cuts
    from core.waveform import HOP
    # 0~1.5 '그렇기 때문에' | 1.5~1.8 쉼 | 1.8~3.0 '이제..'(길게) | 3.0~3.3 쉼 | 3.3~4.5 '언젠간 터진다'
    curve = _curve([(1.5, -10), (0.3, -60), (1.2, -12), (0.3, -60), (1.2, -10)], HOP)
    orig = [(0.0, 4.5, "그렇기 때문에 이제.. 언젠간 터진다")]
    cut = removed_word_cuts(curve, orig, [(0.0, 4.5, "그렇기 때문에 언젠간 터진다")], 0.0, 4.5)
    assert len(cut) == 1 and 1.4 < cut[0][0] < 1.6 and 3.2 < cut[0][1] < 3.35
    # 다른 줄로 나누고 시간을 바꿔도(캡컷 가져오기 등) 글자로 맞춘다
    cut2 = removed_word_cuts(curve, orig, [(0.0, 1.7, "그렇기 때문에"), (1.7, 4.5, "언젠간 터진다")], 0.0, 4.5)
    assert cut2 == cut


def test_strip_fillers():
    from core.tempo import is_filler_line, strip_fillers
    subs = [(0.0, 2.0, "그렇기 때문에 이제.. 언젠간 터진다"), (2.0, 3.0, "음.."), (3.0, 4.0, "이제 걷잡을 수 없지"),
            (9.0, 10.0, "구간 밖 이제..")]
    new, n = strip_fillers(subs, 0.0, 5.0)
    assert n == 2
    assert [x[2] for x in new] == ["그렇기 때문에 언젠간 터진다", "이제 걷잡을 수 없지", "구간 밖 이제.."]   # 늘이지 않은 '이제'는 남김
    assert is_filler_line("음..") and is_filler_line("어 음") and not is_filler_line("이제 걷잡을")


def test_filler_only_line_cut():
    """말버릇만 있던 줄을 통째로 지우면 그 소리도 자른다 (보통 줄 전체 삭제는 화면에서만 뺀 것으로 보고 안 자름)."""
    from core.tempo import deleted_spans
    orig = [(0.0, 2.0, "앞 말"), (2.0, 3.0, "음.."), (3.0, 4.0, "뒤 말")]
    _, spans = deleted_spans(orig, [(0.0, 2.0, "앞 말"), (3.0, 4.0, "뒤 말")], 0.0, 4.0)
    assert [(li, fa, fb) for li, fa, fb, _, _ in spans] == [(1, 0.0, 1.0)]
    _, spans2 = deleted_spans(orig, [(0.0, 2.0, "앞 말"), (2.0, 3.0, "음..")], 0.0, 4.0)
    assert spans2 == []                                   # 보통 말 줄 전체 삭제는 안 자름
    from core.tempo import removed_word_cuts
    assert removed_word_cuts(_talk(), orig, [(0.0, 2.0, "앞 말"), (3.0, 4.0, "뒤 말")], 0.0, 4.0) == [(2.0, 3.0)]
