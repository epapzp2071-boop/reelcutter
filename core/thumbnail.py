"""썸네일(커버) 이미지 만들기: 영상 한 장면 또는 사진 + 큰 제목 글자. 영상 인코딩 없이 ffmpeg 한 번.
제목 안에서 `*단어*`로 감싼 부분은 강조색, `|`는 줄바꿈."""
import shutil
import tempfile
from dataclasses import asdict, dataclass, field, fields, replace
from pathlib import Path

from core import ffmpeg_utils
from core.export import ExportOptions, _layout, _prepare_subs, media_info_any, output_size, to_sdr
from core.style import SubtitleStyle, ass_text, build_ass, play_res
from core.subtitles import split_for_reels

MARK = "*"


def default_title_style(base: SubtitleStyle | None = None) -> SubtitleStyle:
    """자막 폰트는 이어받고, 썸네일에 맞게 크고 가운데로."""
    b = base or SubtitleStyle()
    return replace(b, size=130, bold=True, outline=8.0, shadow=0.0, box=False, position=45.0,
                   margin_x=6.0, max_chars=9, max_lines=6)


@dataclass
class Thumbnail:
    """썸네일 설정 (릴스마다 clip["thumbnail"]에 저장)."""
    text: str = ""
    source: str = "frame"              # "frame"(영상 장면) | "image"(사진 파일)
    t: float = 0.0                     # 장면 위치 (최종 릴스 시간, 초)
    image: str = ""
    highlight: str = "#FFE400"         # *강조* 글자색
    darken: float = 0.25               # 배경 어둡게 (0~0.7), 글자가 잘 보이게
    style: dict = field(default_factory=lambda: default_title_style().to_dict())
    saved: str = ""                    # 마지막으로 저장한 썸네일 파일 (이름이 바뀌어도 '맨 앞에 넣기'를 따라 옮김)

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict | None, base_style: SubtitleStyle | None = None) -> "Thumbnail":
        names = {f.name for f in fields(cls)}
        th = cls(**{k: v for k, v in (d or {}).items() if k in names})
        if not d or "style" not in d:
            th.style = default_title_style(base_style).to_dict()
        return th


def title_markup(text: str, style: SubtitleStyle, highlight: str) -> str:
    """제목 → 줄나눔 + ASS 강조색 태그. `*`로 감싼 부분만 highlight 색 (줄이 바뀌어도 이어짐)."""
    screens = split_for_reels([(0.0, 10.0, text.replace("||", "|"))], style.max_chars, 99)
    wrapped = "\n".join(s.text for s in screens)
    h = highlight.lstrip("#")
    on = "{\\c&H" + (h[4:6] + h[2:4] + h[0:2]).upper() + "&}"
    off = "{\\c&H" + ass_bgr(style.color) + "&}"
    out, inside = [], False
    for i, part in enumerate(wrapped.split(MARK)):
        if i:
            inside = not inside
            out.append(on if inside else off)
        out.append(ass_text(part))
    return "".join(out)


def ass_bgr(hex_rgb: str) -> str:
    h = hex_rgb.lstrip("#")
    return (h[4:6] + h[2:4] + h[0:2]).upper()


def render_thumbnail(out: Path, th: Thumbnail, o: ExportOptions | None = None, src: Path | None = None,
                     src_t: float = 0.0, ffmpeg: str | None = None) -> Path:
    """th.source == "frame"이면 src의 src_t초(원본 시간) 장면, "image"면 th.image. 결과는 JPG/PNG(확장자대로)."""
    o = o or ExportOptions()
    style = SubtitleStyle.from_dict(th.style)
    o = replace(o, burn_subs=True, style=style)
    out = Path(out)
    if th.source == "image":
        if not th.image or not Path(th.image).is_file():
            raise ffmpeg_utils.FFmpegError(f"썸네일 사진을 찾을 수 없습니다: {th.image}")
        path, inp = Path(th.image), ["-i", th.image]
    else:
        path = Path(src)
        inp = ["-ss", f"{max(0.0, src_t):.3f}", "-i", str(src)]
    info = media_info_any(path)
    W, H = output_size(o, info.get("width"), info.get("height"))
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="reelcutter_") as work:
        work = Path(work)
        text = th.text.strip()
        subs_file, fonts_dir = _prepare_subs(work, [(0.0, 10.0, "x")] if text else [], o, info)
        if subs_file:                                    # 강조색 태그가 들어간 ASS로 다시 쓴다
            pw, ph = play_res(o.aspect, info.get("width"), info.get("height"))
            (work / subs_file).write_text(build_ass([(0.0, 10.0, title_markup(text, style, th.highlight))],
                                                    style, pw, ph, raw=True), encoding="utf-8")
        parts = _layout("[0:v]", "[lay]", o, W, H, "m", main=th.source != "image")
        chain = to_sdr(info, o) + "null"
        if th.darken > 0:
            chain += f",drawbox=x=0:y=0:w=iw:h=ih:color=black@{min(0.9, th.darken):.2f}:t=fill"
        if subs_file:
            chain += f",subtitles={subs_file}" + (f":fontsdir={fonts_dir}" if fonts_dir else "")
        parts.append(f"[lay]{chain}[vout]")
        tmp = work / ("thumb" + (out.suffix.lower() or ".jpg"))
        ffmpeg_utils.run([ffmpeg or ffmpeg_utils.ffmpeg_exe(), "-y", "-hide_banner", *inp,
                          "-filter_complex", ";".join(parts), "-map", "[vout]", "-frames:v", "1",
                          *(["-q:v", "2"] if tmp.suffix in (".jpg", ".jpeg") else []), str(tmp)], cwd=work)
        shutil.move(str(tmp), str(out))
    return out
