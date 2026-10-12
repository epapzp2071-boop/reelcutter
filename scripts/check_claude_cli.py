"""수동 점검: 실제 claude를 1회 호출한다 (구독 사용량을 조금 씀).

    python scripts/check_claude_cli.py                 # 기본 점검
    python scripts/check_claude_cli.py --dummy-key     # 가짜 API 키를 환경에 넣고도 구독으로 동작하는지
    python scripts/check_claude_cli.py --srt 원본.srt   # 실제 SRT로 후보 추천까지

--dummy-key: 잘못된 ANTHROPIC_API_KEY를 넣는다. 키가 claude로 전달되면 인증 실패가 나야 하므로,
성공하면 키가 차단되고 구독 로그인으로 동작한 것이다 (원칙 6, Phase 4 완료 기준 ③).
"""
import argparse
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.stdout.reconfigure(encoding="utf-8")

from core.llm import LLMError                      # noqa: E402
from core.llm.claude_cli import ClaudeCLIProvider  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dummy-key", action="store_true")
    ap.add_argument("--srt")
    ap.add_argument("--model")
    a = ap.parse_args()

    p = ClaudeCLIProvider(model=a.model)
    print("claude 경로:", p.exe or "(없음)")
    if not p.available():
        print("✗ claude를 찾지 못했습니다. 공식 설치 프로그램으로 설치하고 `claude`로 로그인하세요.")
        return 1
    if p.cmd_warning():
        print("⚠", p.cmd_warning())
    if a.dummy_key:
        os.environ["ANTHROPIC_API_KEY"] = "sk-ant-api03-DUMMY-INVALID-KEY"
        print("가짜 ANTHROPIC_API_KEY를 환경에 넣었습니다.")

    t = time.time()
    try:
        if a.srt:
            from core.highlights import recommend
            from core.subtitles import read_srt
            subs = read_srt(Path(a.srt))
            out = recommend(p, subs, subs[-1].end if subs else None,
                            progress=lambda n, m: print(f"  조각 {n}/{m} 요청 중…"))
            for h in out:
                print(f"  [{h['score']:.1f}] {h['start']:.1f}~{h['end']:.1f}s {h['title']} — {h['hook']}")
        else:
            schema = {"type": "object", "required": ["answer"],
                      "properties": {"answer": {"type": "string"}, "n": {"type": "number"}}}
            out = p.complete_json("JSON으로만 답하세요.", "한국어로 '안녕'이라고 answer에, 3+4를 n에 넣으세요.", schema)
            print("  structured_output:", out)
    except LLMError as e:
        print("✗ 실패:", e)
        return 1
    print(f"✓ 성공 ({time.time() - t:.1f}초)" + (" — API 키가 차단되고 구독으로 동작함" if a.dummy_key else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
