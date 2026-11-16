"""릴스 상태 규칙 (core.clipstate): 컷 방식·엔딩 종류·화자 켜기/끄기·요약·경고."""
from core import clipstate
from core.clipstate import CutMode, cut_mode, ending_kind, problems, set_speakers, summary, use_capcut_keeps, use_tempo
from core.compose import Ending


def test_cut_mode_priority():
    assert cut_mode({}) is CutMode.TEMPO                                   # 아무것도 없으면 기본 템포
    assert cut_mode({}, has_project_cuts=True) is CutMode.LEGACY           # 템포를 정한 적 없고 전체 컷이 있으면 예전 방식
    assert cut_mode({"tempo": {"preset": "fast"}}, True) is CutMode.TEMPO  # 릴스 템포가 전체 컷보다 먼저
    assert cut_mode({"tempo": {"preset": "fast"}, "keeps": [[0, 1]]}, True) is CutMode.CAPCUT   # 캡컷 조각이 맨 먼저
    assert cut_mode({"keeps": []}) is CutMode.TEMPO                        # 빈 조각 목록은 없는 것


def test_cut_mode_transitions():
    clip = {"tempo": {"preset": "fast"}}
    use_capcut_keeps(clip, [(1.0, 2.00049), (3, 4)])
    assert cut_mode(clip) is CutMode.CAPCUT and clip["keeps"] == [[1.0, 2.0], [3.0, 4.0]]
    assert clip["tempo"] == {"preset": "fast"}                             # 템포 설정은 남아 돌아갈 수 있다
    use_tempo(clip)
    assert cut_mode(clip) is CutMode.TEMPO and "keeps" not in clip
    use_capcut_keeps(clip, [(1, 2)])
    use_tempo(clip, {"preset": "custom"})                                  # 템포를 바꾸면 캡컷 조각은 버린다
    assert cut_mode(clip) is CutMode.TEMPO and clip["tempo"] == {"preset": "custom"}


def test_ending_kind():
    assert ending_kind({}) == "off"
    assert ending_kind({"ending": {"enabled": False, "picture": "fast"}}) == "off"
    assert ending_kind({"ending": {"enabled": True, "mode": "over"}}) == "over"
    assert ending_kind({"ending": {"enabled": True, "picture": "fast"}}) == "fast"
    assert ending_kind(Ending(enabled=True, picture="freeze")) == "freeze"
    assert ending_kind({"ending": {"enabled": True, "length": 0}}) == "off"   # 길이 0은 없는 것
    assert set(clipstate.ENDING_LABEL) == {"over", "continue", "fast", "freeze", "file"}


def test_speakers_on_off_keeps_names():
    clip = {}
    set_speakers(clip, True, [{"id": "a", "name": "화자 1", "color": "#FFFFFF"}])
    clip["speakers"][0]["name"] = "진행자"
    clip["line_speakers"] = {"1.00": "a"}
    set_speakers(clip, False)
    assert not clipstate.speakers_on(clip) and clip["line_speakers"] == {"1.00": "a"}
    set_speakers(clip, False)                                              # 두 번 꺼도 보관한 것이 지워지지 않는다
    set_speakers(clip, True, [{"id": "x", "name": "새", "color": "#000000"}])
    assert clip["speakers"][0]["name"] == "진행자" and "speakers_saved" not in clip


def test_summary_and_problems():
    clip = {"keeps": [[0, 1]], "speed": 1.3, "speakers": [{"id": "a"}, {"id": "b"}],
            "ending": {"enabled": True, "picture": "fast", "length": 3.0, "ff_speed": 8.0, "src_in": 90.0}}
    assert summary(clip, with_cut=True) == ["캡컷에서 가져온 컷", "배속 1.3x", "화자 2명", "⏩ 빨리감기 엔딩 8배·3초"]
    assert summary({}) == [] and summary({}, with_cut=True) == ["템포 컷"]
    assert problems(clip, duration=200.0) == []
    assert "모자랍니다" in problems(clip, duration=100.0)[0]                 # 90 + 3×8 = 114초 > 100초
    off = {"ending": {"enabled": False, "picture": "fast", "ff_speed": 8.0}}
    assert "꺼져 있어" in problems(off)[0]                                  # 설정만 해 두고 꺼진 빨리감기 엔딩
    gone = {"speakers": [{"id": "a"}], "line_speakers": {"1.00": "b"}}
    assert "지운 화자" in problems(gone)[0]
