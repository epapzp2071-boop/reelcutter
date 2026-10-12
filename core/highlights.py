"""릴스 후보 추천: 프롬프트 조립 + 스키마 검증 + 후처리. provider와 무관."""
import json
from pathlib import Path

import jsonschema

from core.llm import LLMError
from core.subtitles import Sub, to_prompt_text

PROMPT_DIR = Path(__file__).resolve().parents[1] / "prompts"
CHUNK_OVERLAP = 300.0           # 긴 자막을 나눌 때 조각끼리 5분 겹침
SENTENCE_ENDS = (".", "?", "!", "…", "~", "다", "요", "죠", "까", "니다", "네")
MAX_SNAP_SHIFT = 5.0            # 문장 경계가 이보다 멀면 그냥 가장 가까운 자막 경계


def load_schema() -> dict:
    return json.loads((PROMPT_DIR / "highlight_schema.json").read_text(encoding="utf-8"))


def load_prompt(min_len: float = 15, max_len: float = 60) -> str:
    t = (PROMPT_DIR / "highlight_ko.md").read_text(encoding="utf-8")
    return t.replace("{min_len}", f"{min_len:g}").replace("{max_len}", f"{max_len:g}")


def validate(data, schema: dict | None = None) -> list[dict]:
    """스키마 검증. 실패하면 LLMError."""
    try:
        jsonschema.validate(data, schema or load_schema())
    except jsonschema.ValidationError as e:
        path = "/".join(str(p) for p in e.absolute_path)
        raise LLMError(f"AI 응답이 형식에 맞지 않습니다 ({path or '최상위'}): {e.message}")
    return data["highlights"]


# ── 긴 자막 나누기 ────────────────────────────────────────────────

def chunk_subs(subs: list[Sub], max_chars: int, overlap: float = CHUNK_OVERLAP) -> list[list[Sub]]:
    """프롬프트 텍스트가 max_chars를 넘지 않게 나눈다. 조각끼리 overlap초 겹친다."""
    lines = to_prompt_text(subs).split("\n") if subs else []
    if sum(len(l) + 1 for l in lines) <= max_chars:
        return [subs] if subs else []
    chunks, i = [], 0
    while i < len(subs):
        size, j = 0, i
        while j < len(subs) and (size + len(lines[j]) + 1 <= max_chars or j == i):
            size += len(lines[j]) + 1
            j += 1
        chunks.append(subs[i:j])
        if j >= len(subs):
            break
        back_to = subs[j - 1].end - overlap
        nxt = next((k for k in range(i + 1, j) if subs[k].start >= back_to), j)
        i = max(nxt, i + 1)
    return chunks


# ── 후처리 ───────────────────────────────────────────────────────

def is_sentence_end(text: str) -> bool:
    return text.rstrip().rstrip("\"'”’)").endswith(SENTENCE_ENDS)


def _nearest(t: float, cands: list[float]):
    return min(cands, key=lambda c: abs(c - t)) if cands else None


def snap_to_sentences(start: float, end: float, subs: list[Sub]):
    """start → 문장이 시작하는 자막의 시작, end → 문장이 끝나는 자막의 끝 중 가장 가까운 곳."""
    if not subs:
        return start, end
    all_starts = [s.start for s in subs]
    all_ends = [s.end for s in subs]
    sent_starts = [s.start for i, s in enumerate(subs) if i == 0 or is_sentence_end(subs[i - 1].text)]
    sent_ends = [s.end for s in subs if is_sentence_end(s.text)]

    def pick(t, sentence, every):
        c = _nearest(t, sentence)
        return c if c is not None and abs(c - t) <= MAX_SNAP_SHIFT else _nearest(t, every)

    return pick(start, sent_starts, all_starts), pick(end, sent_ends, all_ends)


def _overlap_ratio(a, b) -> float:
    inter = min(a["end"], b["end"]) - max(a["start"], b["start"])
    shorter = min(a["end"] - a["start"], b["end"] - b["start"])
    return max(0.0, inter) / shorter if shorter > 0 else 1.0


def postprocess(items: list[dict], subs: list[Sub], duration: float | None,
                min_len: float = 15, max_len: float = 60, max_overlap: float = 0.5) -> list[dict]:
    """AI 출력을 믿지 않는다: 경계 맞춤 → 범위·길이 필터 → 겹침 제거(점수 높은 것 우선). 점수순 반환."""
    kept = []
    for h in items:
        try:
            s, e, score = float(h["start"]), float(h["end"]), float(h["score"])
        except (KeyError, TypeError, ValueError):
            continue
        if s < 0 or s >= e or (duration and e > duration + 0.5):
            continue
        s, e = snap_to_sentences(s, e, subs)
        if s is None or e is None or s >= e:
            continue
        if duration:
            e = min(e, duration)
        if not (min_len - 1e-6 <= e - s <= max_len + 1e-6):
            continue
        kept.append({**h, "start": round(s, 3), "end": round(e, 3), "score": score})
    kept.sort(key=lambda h: -h["score"])
    out = []
    for h in kept:
        if all(_overlap_ratio(h, o) < max_overlap for o in out):
            out.append(h)
    for i, h in enumerate(out, 1):
        h["id"] = f"h{i}"
    return out


# ── 전체 흐름 ────────────────────────────────────────────────────

def build_requests(subs: list[Sub], max_chars: int) -> list[str]:
    """provider에 보낼 자막 텍스트 조각들. 번호는 전체 기준으로 유지."""
    out = []
    index = {id(s): i for i, s in enumerate(subs, 1)}
    for c in chunk_subs(subs, max_chars):
        out.append(to_prompt_text(c, index[id(c[0])]))
    return out


def recommend(provider, subs: list[Sub], duration: float | None, min_len: float = 15, max_len: float = 60,
              progress=None) -> list[dict]:
    """provider.complete_json으로 후보를 받아 검증·후처리. 조각마다 스키마 실패 시 1회 재요청."""
    if not subs:
        raise LLMError("자막이 없습니다. SRT 파일을 먼저 불러오세요.")
    system, schema = load_prompt(min_len, max_len), load_schema()
    texts = build_requests(subs, provider.max_input_chars)
    items = []
    for n, text in enumerate(texts, 1):
        if progress:
            progress(n, len(texts))
        for attempt in range(2):
            try:
                items += validate(provider.complete_json(system, text, schema), schema)
                break
            except LLMError as e:
                if attempt == 1 or "형식에 맞지 않습니다" not in str(e):
                    raise
    return postprocess(items, subs, duration, min_len, max_len)


def manual_prompts(subs: list[Sub], min_len: float = 15, max_len: float = 60, max_chars: int = 150_000) -> list[str]:
    from core.llm.manual import ManualProvider
    mp = ManualProvider()
    system, schema = load_prompt(min_len, max_len), load_schema()
    return [mp.build_prompt(system, t, schema) for t in build_requests(subs, max_chars)]


def from_manual(pasted: list[str], subs: list[Sub], duration: float | None,
                min_len: float = 15, max_len: float = 60) -> list[dict]:
    from core.llm.manual import ManualProvider
    mp, schema = ManualProvider(), load_schema()
    items = []
    for p in pasted:
        items += validate(mp.parse(p), schema)
    return postprocess(items, subs, duration, min_len, max_len)
