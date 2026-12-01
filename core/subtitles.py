"""SRT 읽기/쓰기, 인코딩 처리, 릴스용 줄나눔. 내부 자막 형식: Sub(start, end, text), 원본 기준 초."""
import re
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

import srt

ENCODINGS = ("utf-8-sig", "utf-8", "cp949")


@dataclass
class Sub:
    start: float
    end: float
    text: str

    def as_tuple(self):
        return (self.start, self.end, self.text)


class SubtitleError(RuntimeError):
    pass


def read_text(path: Path) -> str:
    raw = Path(path).read_bytes()
    for enc in ENCODINGS:
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    raise SubtitleError("자막 파일 인코딩을 알 수 없습니다 (UTF-8 / CP949만 지원).")


def parse_srt(text: str) -> list[Sub]:
    try:
        items = list(srt.parse(text, ignore_errors=True))
    except srt.SRTParseError as e:
        raise SubtitleError(f"SRT 형식 오류: {e}")
    subs = [Sub(round(i.start.total_seconds(), 3), round(i.end.total_seconds(), 3),
                " ".join(i.content.split())) for i in items]
    return clean(subs)


def read_srt(path: Path) -> list[Sub]:
    return parse_srt(read_text(path))


def clean(subs: list[Sub]) -> list[Sub]:
    """빈 자막 제거, 시간순 정렬, 다음 자막과 겹치면 끝을 당긴다."""
    subs = sorted((s for s in subs if s.text.strip() and s.end > s.start), key=lambda s: s.start)
    out = []
    for i, s in enumerate(subs):
        end = s.end
        if i + 1 < len(subs) and subs[i + 1].start < end:
            end = subs[i + 1].start
        if end > s.start:
            out.append(Sub(s.start, round(end, 3), s.text))
    return out


def compose_srt(subs) -> str:
    """subs: Sub 또는 (start, end, text)."""
    items = []
    for i, s in enumerate(subs, 1):
        a, b, t = s.as_tuple() if isinstance(s, Sub) else s
        items.append(srt.Subtitle(i, timedelta(seconds=a), timedelta(seconds=b), t))
    return srt.compose(items, reindex=False)


def write_srt(subs, path: Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(compose_srt(subs), encoding="utf-8")
    return path


def fmt_time(t: float) -> str:
    ms = int(round(t * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}.{ms:03d}"


def to_prompt_text(subs: list[Sub], first_index: int = 1) -> str:
    """AI 입력용: `[번호] 00:02:05.400-00:02:09.100 자막`."""
    return "\n".join(f"[{i}] {fmt_time(s.start)}-{fmt_time(s.end)} {plain_text(s.text)}"
                     for i, s in enumerate(subs, first_index))


# ── 릴스용 다시 나누기 ─────────────────────────────────────────────

_MARKS = re.compile("[\ue000-\uefff]")     # 글자 일부 꾸밈 표시 (core.spans) — 글자 수에 넣지 않는다


def _vlen(s: str) -> int:
    return len(_MARKS.sub("", s))


def _wrap_words(words: list[str], max_chars: int) -> list[str]:
    """어절 단위로 한 줄 max_chars 이하가 되게 묶는다. 한 어절이 너무 길면 강제로 자른다."""
    lines, cur = [], ""
    for w in words:
        while _vlen(w) > max_chars and len(w) > max_chars:
            if cur:
                lines.append(cur)
                cur = ""
            lines.append(w[:max_chars])
            w = w[max_chars:]
        if not w:
            continue
        cand = f"{cur} {w}" if cur else w
        if _vlen(cand) <= max_chars:
            cur = cand
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


LINE_BREAK = "|"                   # 사용자가 넣는 강제 줄바꿈
SCREEN_BREAK = "||"                # 사용자가 넣는 강제 화면 나눔 (다음 자막으로)


def plain_text(text: str) -> str:
    """수동 줄바꿈 기호를 뺀 글 (AI 입력 등)."""
    return " ".join(text.replace(LINE_BREAK, " ").split())


def split_for_reels(subs, max_chars: int = 16, max_lines: int = 2):
    """한 줄 max_chars자, 최대 max_lines줄. 넘치면 여러 자막으로 나누고 시간은 글자 수 비율로 나눈다.
    `|`는 그 자리에서 줄바꿈, `||`는 그 자리에서 다음 화면으로 나눈다.
    입력/출력: Sub 또는 (start, end, text) — 출력은 Sub."""
    out = []
    for s in subs:
        a, b, text = s.as_tuple() if isinstance(s, Sub) else s
        chunks = []
        for screen in text.replace("\n", LINE_BREAK).split(SCREEN_BREAK):
            lines = []
            for part in screen.split(LINE_BREAK):
                lines += _wrap_words(part.split(), max_chars)
            chunks += [lines[i:i + max_lines] for i in range(0, len(lines), max_lines)]
        if not chunks:
            continue
        weights = [sum(_vlen(l.replace(" ", "")) for l in c) for c in chunks]
        total = sum(weights) or 1
        t = a
        for i, (c, w) in enumerate(zip(chunks, weights)):
            e = b if i == len(chunks) - 1 else round(t + (b - a) * w / total, 3)
            out.append(Sub(round(t, 3), round(e, 3), "\n".join(c)))
            t = e
    return out
