"""릴스 한 편의 구성: 원본 구간(컷 적용) + 끼워넣은 영상 + 화면 덮기(B롤).
저장은 모두 원본 기준 시간(at, start, end)이고, 여기서 '릴스 시간'(최종 영상 시간)으로 바꾼다.

시간 세 가지:
  원본 시간  — 원본 영상 기준 (저장 단위)
  본편 시간  — 구간 시작 = 0, 컷 적용 후 (끼워넣기 전)
  릴스 시간  — 끼워넣은 영상까지 들어간 최종 영상 시간
"""
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from core.timeline import keep_ranges, merge_cuts, remap, segment_cuts

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
MIN_PIECE = 0.03


def is_image(path) -> bool:
    return Path(path).suffix.lower() in IMAGE_EXT


@dataclass
class Insert:
    """끼워넣기: 원본 시간 at 지점에 file의 [src_in, src_in + length]를 이어 붙인다."""
    file: str
    at: float
    length: float
    src_in: float = 0.0
    audio: bool = True              # 넣은 영상의 소리를 쓸지 (끄면 무음)

    def to_dict(self):
        return asdict(self)


@dataclass
class Overlay:
    """화면 덮기(B롤): 원본 [start, end] 동안 화면만 file로 바꾼다 (소리는 원본 그대로)."""
    file: str
    start: float
    end: float
    src_in: float = 0.0

    def to_dict(self):
        return asdict(self)


@dataclass
class Ending:
    """엔딩 멘트. 릴스 뒤에 붙이거나(append) 릴스 마지막 length초 위에 얹는다(over).
    그 동안 영상 소리는 bg_volume으로 줄이고, 내 목소리(voice)와 엔딩 자막(subs, 엔딩 시작 기준 초)을 넣는다.
    배속은 적용하지 않는다 (목소리는 원래 빠르기)."""
    enabled: bool = False
    mode: str = "append"            # "append"(뒤에 붙이기) | "over"(마지막 부분 위에)
    length: float = 5.0
    picture: str = "continue"       # append일 때 화면: "continue"(원본 이어서) | "freeze"(마지막 장면 정지) | "file"
    #                                 | "fast"(원본 장면 빨리감기 — 엔딩에 원본 다음 장면을 빠르게)
    file: str = ""                  # picture == "file"일 때 영상·사진
    src_in: float = 0.0             # file: 파일 안 시작점 / fast: 원본 기준 시작점
    ff_speed: float = 6.0           # fast: 빨리감기 배속 (원본 length × ff_speed초를 length초에 보여줌)
    bg_volume: float = 0.2          # 엔딩 동안 영상 소리 크기 (0 = 끔, 1 = 그대로)
    voice: str = ""                 # 목소리 파일 (녹음 또는 선택)
    voice_volume: float = 1.0
    subs: list = field(default_factory=list)   # [[s, e, text]] 엔딩 시작 기준 초

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict | None) -> "Ending":
        names = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in (d or {}).items() if k in names})

    @property
    def active(self) -> bool:
        return bool(self.enabled) and self.length > 0.05

    def window(self, view_length: float):
        """최종 영상에서 엔딩 위치: (시작, 끝=전체 길이). 꺼져 있으면 (view_length, view_length)."""
        if not self.active:
            return view_length, view_length
        if self.mode == "over":
            return max(0.0, view_length - self.length), view_length
        return view_length, view_length + self.length

    @property
    def fast(self) -> bool:
        """원본 장면을 빨리 감아 뒤에 붙이는 엔딩."""
        return self.active and self.mode == "append" and self.picture == "fast"

    def fast_range(self) -> tuple[float, float]:
        """빨리감기로 보여줄 원본 구간 (시작, 끝)."""
        return self.src_in, self.src_in + self.length * max(1.0, self.ff_speed)

    def files(self) -> list[str]:
        out = [self.voice] if self.voice else []
        if self.active and self.mode == "append" and self.picture == "file" and self.file:
            out.append(self.file)
        return out if self.active else []


def from_dicts(cls, items):
    names = {f.name for f in fields(cls)}
    return [cls(**{k: v for k, v in d.items() if k in names}) for d in (items or [])]


@dataclass
class Piece:
    kind: str                       # "main" | "insert"
    a: float                        # main: 원본 시작 / insert: 0
    b: float                        # main: 원본 끝   / insert: length
    index: int = -1                 # insert 번호
    out_start: float = 0.0

    @property
    def length(self):
        return self.b - self.a


class Plan:
    """구간 + 컷 + 끼워넣기 → 이어 붙일 조각 목록과 시간 변환."""

    def __init__(self, seg_s: float, seg_e: float, cuts, inserts: list[Insert] = (), speed: float = 1.0):
        self.seg_s, self.seg_e = seg_s, seg_e
        self.speed = speed or 1.0       # 배속. 아래 '릴스 시간'은 배속 전, view()는 배속 후(최종 영상에서 보이는 시간)
        cuts = merge_cuts(tuple(c) for c in cuts)
        self.cuts = cuts                                   # 원본 기준
        self.inner = merge_cuts(segment_cuts(seg_s, seg_e, cuts))
        self.keeps = [(a, b) for a, b in keep_ranges(seg_s, seg_e, cuts) if b - a >= MIN_PIECE]
        self.inserts = list(inserts)
        # 끼워넣을 위치(본편 시간). 같은 위치면 추가한 순서대로
        self.ins_pos = sorted(((self.main_of_orig(x.at), i) for i, x in enumerate(self.inserts)),
                              key=lambda p: (p[0], p[1]))
        self.pieces = self._build()

    # ── 시간 변환 ──
    def main_of_orig(self, t: float) -> float:
        return remap(min(max(t, self.seg_s), self.seg_e) - self.seg_s, self.inner)

    def main_length(self) -> float:
        return sum(b - a for a, b in self.keeps)

    def shift(self, m: float) -> float:
        """본편 시간 m 앞에 들어간 끼워넣기 길이 합 (같은 위치의 끼워넣기는 m 앞에 온다)."""
        return sum(self.inserts[i].length for p, i in self.ins_pos if p <= m + 1e-9)

    def out_of_main(self, m: float) -> float:
        return m + self.shift(m)

    def out_of_orig(self, t: float) -> float:
        return self.out_of_main(self.main_of_orig(t))

    def main_of_out(self, t: float) -> float:
        """릴스 시간 → 본편 시간. 끼워넣은 영상 안이면 그 끼워넣기 위치."""
        m = 0.0
        for p in self.pieces:
            if p.kind == "main":
                if t < p.out_start + p.length:
                    return m + max(0.0, t - p.out_start)
                m += p.length
            elif t < p.out_start + p.length:
                return m
        return m

    def orig_of_main(self, m: float) -> float:
        acc = 0.0
        for a, b in self.keeps:
            if m <= acc + (b - a) + 1e-9:
                return a + (m - acc)
            acc += b - a
        return self.seg_e

    def orig_of_out(self, t: float) -> float:
        return self.orig_of_main(self.main_of_out(t))

    @property
    def length(self) -> float:
        return sum(p.length for p in self.pieces)

    # ── 배속 후 시간(최종 영상에서 보이는 시간) ──
    def view(self, t: float) -> float:
        return t / self.speed

    def unview(self, t: float) -> float:
        return t * self.speed

    @property
    def view_length(self) -> float:
        return self.length / self.speed

    def orig_of_view(self, t: float) -> float:
        return self.orig_of_out(self.unview(t))

    def view_of_orig(self, t: float) -> float:
        return self.view(self.out_of_orig(t))

    # ── 조각 만들기 ──
    def _build(self) -> list[Piece]:
        pieces, pending, m = [], list(self.ins_pos), 0.0

        def place(i):
            pieces.append(Piece("insert", 0.0, self.inserts[i].length, i))

        for a, b in self.keeps:
            ma, mb, cur = m, m + (b - a), a
            while pending and pending[0][0] < mb - 1e-9:
                pos, i = pending.pop(0)
                if pos > ma + 1e-9:                       # 이 조각 가운데 → 나눠서 사이에 넣기
                    split = a + (pos - ma)
                    if split - cur >= MIN_PIECE:
                        pieces.append(Piece("main", cur, split))
                    cur = split
                place(i)
            if b - cur >= MIN_PIECE:
                pieces.append(Piece("main", cur, b))
            m = mb
        for _, i in pending:                              # 끝 지점(또는 그 뒤)
            place(i)
        t = 0.0
        for p in pieces:
            p.out_start = round(t, 3)
            t += p.length
        return pieces

    # ── 자막·덮기 시간 ──
    def split_main_range(self, s: float, e: float):
        """본편 [s, e] → 끼워넣기 지점에서 나눈 릴스 시간 조각들 [(out_s, out_e, main_s)]."""
        cuts = [p for p, _ in self.ins_pos if s + 1e-9 < p < e - 1e-9]
        bounds = [s] + sorted(set(cuts)) + [e]
        out = []
        for x, y in zip(bounds, bounds[1:]):
            if y - x > 1e-6:
                sh = self.shift(x)
                out.append((round(x + sh, 3), round(y + sh, 3), x))
        return out

    def map_events(self, events, min_dur: float = 0.2):
        """본편 시간 자막 [(s, e, text)] → 릴스 시간. 끼워넣기에 걸치면 앞뒤로 나눈다."""
        out = []
        for s, e, text in events:
            for a, b, _ in self.split_main_range(s, e):
                if b - a >= min_dur:
                    out.append((a, b, text))
        return out

    def overlay_segments(self, ov: Overlay):
        """덮기 → [(out_s, out_e, 파일 안 시작점)]. 끼워넣기 구간에는 덮지 않는다."""
        ms, me = self.main_of_orig(ov.start), self.main_of_orig(ov.end)
        return [(a, b, round(ov.src_in + (x - ms), 3)) for a, b, x in self.split_main_range(ms, me)
                if b - a >= MIN_PIECE]
