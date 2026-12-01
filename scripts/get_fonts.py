"""자막 템플릿 글꼴을 static/fonts/ 에 받는다 (앱의 '⬇️ 템플릿 글꼴 받기'와 같음). 다른 PC에서 한 번 실행하세요.
받을 목록은 작업 폴더의 subtitle_templates.json("downloads")에서 읽는다.
    python scripts/get_fonts.py"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import fontpack, sub_templates  # noqa: E402

if __name__ == "__main__":
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parents[1] / ".env")       # 작업 폴더 위치 (클라우드면 그곳의 템플릿 파일)
    pack = sub_templates.load()
    if not pack:
        print(f"자막 템플릿 파일({sub_templates.FILE_NAME})이 작업 폴더에 없습니다.")
        sys.exit(1)
    r = fontpack.download(progress=lambda i, n, name: name and print(f"[{i + 1}/{n}] {name}"), pack=pack)
    print(f"받음 {len(r['ok'])}개, 이미 있음 {len(fontpack.fonts_to_get(pack)) - len(r['ok']) - len(r['failed'])}개")
    for name, err in r["failed"].items():
        print(f"실패: {name} — {err}")
    sys.exit(1 if r["failed"] else 0)
