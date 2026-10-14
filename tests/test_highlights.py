import sys
from pathlib import Path

import pytest

from core.highlights import (build_requests, chunk_subs, from_manual, load_prompt, load_schema, postprocess,
                             recommend, snap_to_sentences, validate)
from core.llm import LLMError
from core.llm.claude_cli import ClaudeCLIProvider
from core.subtitles import Sub

FAKE = Path(__file__).parent / "fake_claude" / "fake_claude.py"


def make_subs():
    """2초마다 한 줄. 4줄마다 문장이 끝난다(…했어요)."""
    subs = []
    for i in range(60):
        text = f"문장 {i // 4} 조각 {i % 4}" + (" 했어요" if i % 4 == 3 else " 그리고")
        subs.append(Sub(i * 2.0, i * 2.0 + 1.8, text))
    return subs


SUBS = make_subs()   # 0~119.8초. 문장 시작: 0, 8, 16 ... / 문장 끝: 7.8, 15.8, 23.8 ...


def h(id, s, e, score=5.0):
    return {"id": id, "start": s, "end": e, "title": "t", "hook": "h", "story": "s", "score": score, "reason": "r"}


def test_schema_and_prompt_load():
    assert load_schema()["required"] == ["highlights"]
    p = load_prompt(20, 45)
    assert "20~45초" in p and "{min_len}" not in p


def test_validate_rejects_bad_json():
    with pytest.raises(LLMError):
        validate({"highlights": [{"id": "h1"}]})
    with pytest.raises(LLMError):
        validate({"highlights": []})                     # minItems 1
    with pytest.raises(LLMError):
        validate({"highlights": [{**h("h1", 0, 20), "score": 11}]})
    with pytest.raises(LLMError):
        validate({"highlights": [{**h("h1", 0, 20), "extra": 1}]})
    assert validate({"highlights": [h("h1", 0, 20)]})[0]["id"] == "h1"


def test_snap_to_sentence_boundaries():
    # 문장 중간(9.3)에서 시작, 문장 중간(29.1)에서 끝 → 8.0 / 31.8
    assert snap_to_sentences(9.3, 29.1, SUBS) == (8.0, 31.8)
    assert snap_to_sentences(12.5, 37.0, SUBS) == (16.0, 39.8)


def test_postprocess_filters():
    items = [
        h("a", 9.3, 29.1, 7),        # 유지 → 8.0~31.8
        h("b", 10.0, 30.0, 6),       # a와 거의 겹침 → 점수 낮아 버림
        h("c", 40.0, 41.0, 9),       # 너무 짧음
        h("d", 0.0, 100.0, 9),       # 너무 김
        h("e", 50.0, 40.0, 9),       # start >= end
        h("f", 100.0, 200.0, 9),     # 영상 길이 초과
        h("g", 64.0, 88.0, 8),       # 유지
    ]
    out = postprocess(items, SUBS, duration=119.8, min_len=15, max_len=60)
    assert [(x["start"], x["end"], x["score"]) for x in out] == [(64.0, 87.8, 8.0), (8.0, 31.8, 7.0)]
    assert [x["id"] for x in out] == ["h1", "h2"]


def test_postprocess_keeps_small_overlap():
    out = postprocess([h("a", 0, 23.8, 5), h("b", 16, 39.8, 6)], SUBS, 119.8)
    assert len(out) == 2            # 겹침 7.8/23.8 < 50%


def test_chunking_overlap():
    long = [Sub(i * 10.0, i * 10.0 + 9, "가" * 50) for i in range(200)]   # 2000초
    chunks = chunk_subs(long, 5_000)        # 전체 약 16,000자 → 여러 조각
    assert len(chunks) > 2
    assert chunks[0][0] is long[0] and chunks[-1][-1] is long[-1]
    for a, b in zip(chunks, chunks[1:]):
        assert a[-1].end - b[0].start >= 300 - 10           # 5분 겹침
        assert sum(len(t) + 1 for t in build_requests(a, 10**9)[0].split("\n")) <= 5_000
    texts = build_requests(long, 5_000)
    assert texts[1].startswith(f"[{long.index(chunks[1][0]) + 1}]")       # 번호는 전체 기준


def test_recommend_with_fake_claude(monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "ok")
    monkeypatch.delenv("FAKE_CLAUDE_LOG", raising=False)
    p = ClaudeCLIProvider(exe=[sys.executable, str(FAKE)])
    out = recommend(p, SUBS, 119.8)
    assert len(out) == 1 and (out[0]["start"], out[0]["end"]) == (0.0, 23.8)   # 1.0~20.0 → 문장 경계


def test_recommend_invalid_schema_raises(monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "invalid_schema")
    p = ClaudeCLIProvider(exe=[sys.executable, str(FAKE)])
    with pytest.raises(LLMError, match="형식"):
        recommend(p, SUBS, 119.8)


def test_recommend_retries_once():
    calls = []

    class Flaky:
        max_input_chars = 150_000

        def complete_json(self, s, u, schema):
            calls.append(1)
            return {"highlights": [{"id": 1}]} if len(calls) == 1 else {"highlights": [h("h1", 8, 31.8, 7)]}

    assert len(recommend(Flaky(), SUBS, 119.8)) == 1 and len(calls) == 2


def test_from_manual_same_result():
    pasted = '좋아요!\n```json\n{"highlights": [' + __import__("json").dumps(h("h1", 1.0, 20.0, 8)) + ']}\n```'
    out = from_manual([pasted], SUBS, 119.8)
    assert (out[0]["start"], out[0]["end"]) == (0.0, 23.8)


def test_additional_recommendation_keeps_existing():
    from core.highlights import manual_prompts, merge_new
    existing = [{**h("h1", 0.0, 23.8, 9), "title": "첫 이야기", "story": "도입 → 반전", "thumbnail": {"text": "내 썸네일"}},
                {**h("c1", 40.0, 63.8, 6), "title": "복사한 후보"}]
    seen = {}

    class Capture:
        max_input_chars = 150_000

        def complete_json(self, system, user, schema):
            seen.update(system=system, user=user)
            return {"highlights": [h("h1", 1.0, 20.0, 9.5),       # 기존 h1과 겹침 → 버림
                                   h("h2", 72.0, 95.8, 7)]}       # 새 주제
    new = recommend(Capture(), SUBS, 119.8, existing=existing, focus="육아")
    # AI에 기존 후보(시간·제목·요약)와 원하는 주제를 알리고, 다른 주제를 고르라고 지시
    assert "이미 고른 후보" in seen["user"] and "「첫 이야기」 — 도입 → 반전" in seen["user"]
    assert "00:00:00.000-00:00:23.800" in seen["user"] and "육아" in seen["user"]
    assert "다른 주제" in seen["system"] and seen["user"].index("# 자막") < seen["user"].index("[1]")
    merged, added, dropped = merge_new(existing, new)
    assert (added, dropped) == (1, 1)
    assert merged[:2] == existing                                  # 기존 후보·편집 내용 그대로
    assert merged[2]["id"] == "h2" and merged[2]["round"] == 2 and merged[2]["start"] == 72.0
    merged2, added, _ = merge_new(merged, [h("h1", 96.0, 119.8, 5)])
    assert added == 1 and merged2[3]["id"] == "h3" and merged2[3]["round"] == 3   # id 겹치지 않게
    # 처음 추천(기존 없음)이면 안내문이 붙지 않는다
    recommend(Capture(), SUBS, 119.8)
    assert "이미 고른 후보" not in seen["user"] and "다른 주제" not in seen["system"]
    # 복사·붙여넣기 프롬프트에도 같은 안내
    text = manual_prompts(SUBS, existing=existing, focus="게임")[0]
    assert "이미 고른 후보" in text and "게임" in text and text.count("# 자막") == 1
