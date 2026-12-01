"""자막 템플릿용 무료 글꼴 받기 (받을 목록은 자막 템플릿 파일의 "downloads" — 코드에는 없음). 글꼴은 static/fonts/ 에 두고(git에는 올리지 않음 — 배포 허락 범위가 글꼴마다 다름),
앱은 윈도우에 설치된 글꼴과 함께 이 폴더도 읽는다 (core.style.font_files). static/ 아래라 타임라인 미리보기 화면도 같은 글꼴로 그린다.
웹 글꼴(woff·woff2)은 받아서 ttf로 바꾼다 (libass·캡컷은 ttf/otf만 읽음) — 이건 글꼴 파일 수정·배포를 허락한 글꼴(OFL 등)만.
'수정 금지' 글꼴은 저작권자가 배포하는 원본 파일을 그대로 받게 적고, 원본을 자동으로 받을 수 없는 것은 템플릿 파일의
"manual"로 안내한다."""
import io
import urllib.request
import zipfile
from pathlib import Path

from core.paths import ROOT

FONT_DIR = ROOT / "static" / "fonts"


def fonts_to_get(pack: dict | None = None) -> dict:
    """받을 글꼴 {저장 파일 이름: 주소} — 자막 템플릿 파일(core.sub_templates)의 "downloads"."""
    if pack is None:
        from core import sub_templates
        pack = sub_templates.load()
    return dict(pack.get("downloads") or {})


def _get(url: str) -> bytes:
    from urllib.parse import quote
    url = quote(url, safe=":/@#?=&%")
    req = urllib.request.Request(url, headers={"User-Agent": "ReelCutter-fontpack"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return r.read()


def missing(folder: Path = FONT_DIR, pack: dict | None = None) -> list[str]:
    """받을 글꼴 중 아직 없는 것."""
    return [n for n in fonts_to_get(pack) if not (Path(folder) / n).is_file()]


def download(folder: Path = FONT_DIR, progress=None, pack: dict | None = None) -> dict:
    """없는 글꼴만 받는다. 반환 {"ok": [...], "failed": {이름: 오류}}. progress(i, n, 이름)."""
    from fontTools.ttLib import TTFont
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    urls = fonts_to_get(pack)
    todo, ok, failed, zips = missing(folder, pack), [], {}, {}
    for i, name in enumerate(todo):
        if progress:
            progress(i, len(todo), name)
        url = urls[name]
        try:
            if "#" in url:                                  # 압축 파일 안의 글꼴
                zurl, member = url.split("#", 1)
                if zurl not in zips:
                    zips[zurl] = zipfile.ZipFile(io.BytesIO(_get(zurl)))
                z = zips[zurl]
                info = next(i for i in z.infolist() if _zip_name(i) == member)
                data = z.read(info)
            else:
                data = _get(url)
            out = folder / name
            if url.lower().endswith((".woff", ".woff2")):  # 웹 글꼴 → ttf
                f = TTFont(io.BytesIO(data))
                f.flavor = None
                f.save(str(out))
            else:
                out.write_bytes(data)
            ok.append(name)
        except Exception as e:                               # 한 글꼴이 실패해도 나머지는 받는다
            failed[name] = str(e)
    if progress:
        progress(len(todo), len(todo), "")
    return {"ok": ok, "failed": failed}


def _zip_name(info: zipfile.ZipInfo) -> str:
    n = info.filename
    if not info.flag_bits & 0x800:                           # UTF-8 표시가 없는 한국어 압축 → cp949
        try:
            n = n.encode("cp437").decode("cp949")
        except (UnicodeEncodeError, UnicodeDecodeError):
            pass
    return n
