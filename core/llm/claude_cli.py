"""Claude Code(구독 로그인)를 `claude -p`로 호출한다. API 키는 하위 프로세스에 넘기지 않는다(원칙 6)."""
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from core.llm import LLMError

BLOCKED_ENV = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")


def find_claude():
    """PATH의 claude. 없으면 공식 설치 프로그램 기본 위치(설치 직후 PATH가 갱신 안 된 경우 대비)."""
    exe = shutil.which("claude")
    if exe:
        return exe
    default = Path.home() / ".local" / "bin" / "claude.exe"
    return str(default) if os.name == "nt" and default.is_file() else None


class ClaudeCLIProvider:
    name = "claude_cli"
    max_input_chars = 150_000

    def __init__(self, model=None, timeout=600, exe=None):
        """exe: None이면 PATH의 claude. 테스트에서는 경로 문자열 또는 [실행파일, 스크립트] 리스트를 주입."""
        self.model, self.timeout = model or None, timeout
        self.exe = exe or find_claude()

    def available(self):
        return self.exe is not None

    def exe_display(self):
        return " ".join(self.exe) if isinstance(self.exe, (list, tuple)) else str(self.exe)

    def cmd_warning(self):
        """npm 설치본(claude.cmd)은 --json-schema 따옴표가 cmd.exe에서 깨질 수 있다 (5.4.4)."""
        if isinstance(self.exe, str) and self.exe.lower().endswith((".cmd", ".bat")):
            return ("claude가 .cmd(npm 설치본)로 잡혔습니다. 인자 따옴표가 깨질 수 있으니 공식 설치 프로그램의 "
                    "claude.exe를 권장합니다. 문제가 생기면 복사·붙여넣기 방식을 쓰세요.")
        return None

    def complete_json(self, system_prompt: str, user_text: str, schema: dict) -> dict:
        if not self.exe:
            raise LLMError("Claude Code가 설치돼 있지 않습니다. 설치 후 터미널에서 claude를 실행해 구독 계정으로 로그인하세요.")
        env = {k: v for k, v in os.environ.items() if k not in BLOCKED_ENV}   # 원칙 6
        base = list(self.exe) if isinstance(self.exe, (list, tuple)) else [self.exe]  # 테스트용 [python, fake.py] 허용
        cmd = base + ["-p",
                      "--output-format", "json",
                      "--json-schema", json.dumps(schema, ensure_ascii=False),
                      "--tools", "",                     # 파일·명령 도구 없이 답만
                      "--system-prompt", system_prompt]  # Claude Code 기본 프롬프트 대신 우리 프롬프트
        if self.model:
            cmd += ["--model", self.model]
        with tempfile.TemporaryDirectory() as d:  # 빈 폴더 → 프로젝트 CLAUDE.md·hook·MCP가 섞이지 않음
            try:
                r = subprocess.run(cmd, input=user_text, capture_output=True, text=True,
                                   encoding="utf-8", errors="replace", env=env, cwd=d, timeout=self.timeout)
            except subprocess.TimeoutExpired:
                raise LLMError(f"Claude Code 응답이 {self.timeout}초 안에 오지 않았습니다.")
            except OSError as e:
                raise LLMError(f"Claude Code를 실행하지 못했습니다: {e}")
        try:
            out = json.loads(r.stdout)
        except json.JSONDecodeError:
            raise LLMError("Claude Code 출력이 JSON이 아닙니다:\n" + (r.stdout or r.stderr or "")[-2000:])
        if not isinstance(out, dict):
            raise LLMError("Claude Code 출력 형식이 예상과 다릅니다.")
        if r.returncode != 0 or out.get("is_error"):
            raise LLMError("Claude Code 실행 실패(로그인/사용량 한도 확인):\n" + str(out.get("result"))[-2000:])
        so = out.get("structured_output")
        if so is None:
            raise LLMError("structured_output이 비어 있습니다.")
        return so
