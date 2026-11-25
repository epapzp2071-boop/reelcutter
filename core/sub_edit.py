"""자막 한 줄 단위 편집 (나누기·합치기·추가·삭제). 모두 원본 기준 [(start, end, text)] 목록을 받아 새 목록을 돌려준다.
화면에서는 결과 목록을 project.set_subtitles()로 저장하고, 돌려준 '바뀐 자막'으로 선택을 옮긴다."""
from core.subtitles import LINE_BREAK, plain_text

MIN_LEN = 0.2


def _chars(text: str) -> int:
    return len(plain_text(text).replace(" ", "")) or 1


def tokens(text: str) -> list[str]:
    """나눌 수 있는 단위(띄어쓰기 기준 어절)."""
    return text.split()


def split_parts(text: str, k: int) -> tuple[str, str]:
    """어절 k개 / 나머지로 나눈다. 앞뒤에 남는 줄바꿈 기호는 지운다."""
    t = tokens(text)
    k = max(1, min(k, len(t) - 1))
    strip = lambda s: s.strip().strip(LINE_BREAK).strip()   # noqa: E731
    return strip(" ".join(t[:k])), strip(" ".join(t[k:]))


def split(subs, i: int, k: int):
    """자막 i를 어절 k 뒤에서 두 자막으로 나눈다. 시간은 글자 수 비율로 나눈다. 반환: (새 목록, 뒤쪽 자막)."""
    s, e, text = subs[i]
    a, b = split_parts(text, k)
    if not a or not b:
        return list(subs), subs[i]
    t = round(s + (e - s) * _chars(a) / (_chars(a) + _chars(b)), 3)
    t = min(max(t, s + MIN_LEN / 2), e - MIN_LEN / 2)
    second = (t, e, b)
    return list(subs[:i]) + [(s, t, a), second] + list(subs[i + 1:]), second


def line_break(subs, i: int, k: int):
    """같은 화면 안에서 어절 k 뒤에 줄바꿈(`|`)을 넣는다."""
    s, e, text = subs[i]
    a, b = split_parts(text, k)
    if not a or not b:
        return list(subs), subs[i]
    new = (s, e, f"{a} {LINE_BREAK} {b}")
    return list(subs[:i]) + [new] + list(subs[i + 1:]), new


def merge_next(subs, i: int):
    """자막 i와 다음 자막을 하나로."""
    if i + 1 >= len(subs):
        return list(subs), subs[i]
    (s, _, a), (_, e, b) = subs[i], subs[i + 1]
    new = (s, max(e, subs[i][1]), f"{a} {b}".strip())
    return list(subs[:i]) + [new] + list(subs[i + 2:]), new


def insert_after(subs, i: int | None, text: str = "새 자막", length: float = 2.0, at: float | None = None):
    """자막 i 바로 뒤(i=None이면 at초)에 새 자막. 다음 자막과 겹치지 않게 빈 틈에 맞추고,
    틈이 너무 좁으면 length만큼 넣는다(겹치면 시간을 고치면 된다)."""
    start = subs[i][1] if i is not None else float(at or 0.0)
    nxt = next((x[0] for x in subs if x[0] >= start + 1e-6), None)
    end = start + length
    if nxt is not None and nxt - start >= 0.5:
        end = min(end, nxt)
    new = (round(start, 3), round(end, 3), text)
    out = sorted(list(subs) + [new], key=lambda x: (x[0], x[1]))
    return out, new


def update(subs, i: int, start=None, end=None, text=None):
    s, e, t = subs[i]
    new = (round(float(start if start is not None else s), 3), round(float(end if end is not None else e), 3),
           t if text is None else text)
    return list(subs[:i]) + [new] + list(subs[i + 1:]), new


def delete(subs, i: int):
    """반환: (새 목록, 그 자리의 다음 자막 또는 앞 자막)."""
    out = list(subs[:i]) + list(subs[i + 1:])
    focus = out[i] if i < len(out) else (out[i - 1] if out else None)
    return out, focus


def split_at_time(subs, i: int, t: float):
    """자막 i를 t초에서 두 자막으로 (타임라인의 가위). 글은 시간 비율에 가장 가까운 어절 경계에서 나눈다.
    어절이 하나뿐이면 같은 글을 두 번 쓴다. 반환: (새 목록, 뒤쪽 자막)."""
    s, e, text = subs[i]
    t = min(max(float(t), s + MIN_LEN / 2), e - MIN_LEN / 2)
    if e - s < MIN_LEN or t <= s or t >= e:
        return list(subs), subs[i]
    words = tokens(text)
    if len(words) >= 2:
        frac = (t - s) / (e - s)
        total = _chars(text)
        k = min(range(1, len(words)), key=lambda k: abs(_chars(" ".join(words[:k])) / total - frac))
        a, b = split_parts(text, k)
    else:
        a = b = text
    t = round(t, 3)
    second = (t, e, b)
    return list(subs[:i]) + [(s, t, a), second] + list(subs[i + 1:]), second
