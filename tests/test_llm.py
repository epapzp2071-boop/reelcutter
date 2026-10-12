"""가짜 claude 실행파일로 provider 테스트. 실제 Claude는 호출하지 않는다."""
import json
import sys
from pathlib import Path

import pytest

from core.llm import LLMError, get_provider
from core.llm.claude_cli import ClaudeCLIProvider
from core.llm.manual import ManualProvider

FAKE = Path(__file__).parent / "fake_claude" / "fake_claude.py"
SCHEMA = {"type": "object", "properties": {"highlights": {"type": "array"}}}


@pytest.fixture
def fake(monkeypatch, tmp_path):
    log = tmp_path / "log.json"
    monkeypatch.setenv("FAKE_CLAUDE_LOG", str(log))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-should-not-leak")
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "should-not-leak")

    def make(mode="ok", **kw):
        monkeypatch.setenv("FAKE_CLAUDE_MODE", mode)
        return ClaudeCLIProvider(exe=[sys.executable, str(FAKE)], **kw)

    make.log = lambda: json.loads(log.read_text(encoding="utf-8"))
    return make


def test_ok_and_invocation(fake):
    p = fake("ok", model="sonnet")
    out = p.complete_json("시스템 프롬프트", "[1] 00:00:01.000-00:00:02.000 안녕하세요 한글 자막", SCHEMA)
    assert out["highlights"][0]["title"] == "제목"
    log = fake.log()
    assert not log["has_api_key"] and not log["has_auth_token"]          # 원칙 6
    assert log["cwd_files"] == []                                       # 빈 임시 폴더
    assert Path(log["cwd"]).resolve() != Path.cwd().resolve()
    assert log["stdin"] == "[1] 00:00:01.000-00:00:02.000 안녕하세요 한글 자막"
    a = log["args"]
    assert a[0] == "-p" and "--bare" not in a
    assert a[a.index("--output-format") + 1] == "json"
    assert json.loads(a[a.index("--json-schema") + 1]) == SCHEMA
    assert a[a.index("--tools") + 1] == ""
    assert a[a.index("--system-prompt") + 1] == "시스템 프롬프트"
    assert a[a.index("--model") + 1] == "sonnet"


def test_no_model_flag_by_default(fake):
    fake("ok").complete_json("s", "u", SCHEMA)
    assert "--model" not in fake.log()["args"]


@pytest.mark.parametrize("mode", ["is_error", "nonjson", "no_structured"])
def test_errors_raise_llmerror(fake, mode):
    with pytest.raises(LLMError):
        fake(mode).complete_json("s", "u", SCHEMA)


def test_timeout(fake):
    with pytest.raises(LLMError, match="초 안에"):
        fake("slow", timeout=1).complete_json("s", "u", SCHEMA)


def test_not_installed(monkeypatch):
    monkeypatch.setattr("shutil.which", lambda name: None)
    monkeypatch.setattr("pathlib.Path.home", lambda: Path(r"C:\없는\홈"))
    p = ClaudeCLIProvider()
    assert not p.available()
    with pytest.raises(LLMError, match="설치"):
        p.complete_json("s", "u", SCHEMA)


def test_bad_exe_path():
    with pytest.raises(LLMError):
        ClaudeCLIProvider(exe=r"C:\없는\경로\claude.exe").complete_json("s", "u", SCHEMA)


def test_cmd_warning():
    assert ClaudeCLIProvider(exe=r"C:\npm\claude.cmd").cmd_warning()
    assert ClaudeCLIProvider(exe=r"C:\x\claude.exe").cmd_warning() is None


def test_get_provider():
    assert get_provider("manual").name == "manual"
    with pytest.raises(LLMError):
        get_provider("ollama")


@pytest.mark.parametrize("pasted", [
    '{"highlights": []}',
    '```json\n{"highlights": []}\n```',
    '```\n{"highlights": []}\n```',
    '네, 결과입니다.\n\n{"highlights": []}\n\n도움이 되었길 바랍니다.',
    '여기 있습니다:\n```json\n{"highlights": []}\n```\n끝',
])
def test_manual_parse(pasted):
    assert ManualProvider().parse(pasted) == {"highlights": []}


@pytest.mark.parametrize("pasted", ["", "JSON 없음", "{잘못된 json}"])
def test_manual_parse_errors(pasted):
    with pytest.raises(LLMError):
        ManualProvider().parse(pasted)


def test_manual_build_prompt():
    t = ManualProvider().build_prompt("시스템", "[1] 자막", SCHEMA)
    assert t.startswith("시스템") and "# 자막\n[1] 자막" in t and '"highlights"' in t
