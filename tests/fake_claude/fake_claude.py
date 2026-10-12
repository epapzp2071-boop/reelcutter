"""가짜 claude 실행파일. 받은 인자·환경·작업 폴더·표준입력을 FAKE_CLAUDE_LOG에 기록하고
FAKE_CLAUDE_MODE(ok / is_error / nonjson / no_structured / slow / invalid_schema)에 따라 출력한다."""
import json
import os
import sys
import time

stdin = sys.stdin.buffer.read().decode("utf-8")
log = os.environ.get("FAKE_CLAUDE_LOG")
if log:
    with open(log, "w", encoding="utf-8") as f:
        json.dump({
            "args": sys.argv[1:],
            "has_api_key": "ANTHROPIC_API_KEY" in os.environ,
            "has_auth_token": "ANTHROPIC_AUTH_TOKEN" in os.environ,
            "cwd": os.getcwd(),
            "cwd_files": os.listdir(os.getcwd()),
            "stdin": stdin,
        }, f, ensure_ascii=False)

mode = os.environ.get("FAKE_CLAUDE_MODE", "ok")
answer = {"highlights": [{"id": "h1", "start": 1.0, "end": 20.0, "title": "제목", "hook": "후크",
                          "story": "도입 → 갈등 → 해소", "score": 8, "reason": "이유"}]}
if mode == "ok":
    print(json.dumps({"type": "result", "is_error": False, "result": "", "structured_output": answer}))
elif mode == "invalid_schema":
    print(json.dumps({"type": "result", "is_error": False, "structured_output": {"highlights": [{"id": 1}]}}))
elif mode == "is_error":
    print(json.dumps({"type": "result", "is_error": True, "result": "Invalid API key · Please run /login"}))
    sys.exit(1)
elif mode == "nonjson":
    print("Error: not logged in")
    sys.exit(1)
elif mode == "no_structured":
    print(json.dumps({"type": "result", "is_error": False, "result": "plain text"}))
elif mode == "slow":
    time.sleep(10)
