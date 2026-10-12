"""AI 연결 방식(provider). 모든 provider는 complete_json(system_prompt, user_text, schema) -> dict,
실패는 LLMError로 올린다 (manual은 build_prompt / parse)."""


class LLMError(RuntimeError):
    """AI 호출 실패. 화면에서는 수동(복사·붙여넣기) 방식으로 전환을 제안한다."""


PROVIDERS = {
    "claude_cli": "Claude Code 구독",
    "manual": "복사·붙여넣기",
}


def get_provider(name: str, **kwargs):
    if name == "claude_cli":
        from core.llm.claude_cli import ClaudeCLIProvider
        return ClaudeCLIProvider(**kwargs)
    if name == "manual":
        from core.llm.manual import ManualProvider
        return ManualProvider()
    if name in ("anthropic_api", "ollama"):
        raise LLMError(f"'{name}' 방식은 아직 지원하지 않습니다 (Phase 6 예정).")
    raise LLMError(f"알 수 없는 AI 연결 방식: {name}")
