"""복사·붙여넣기 방식. 화면이 build_prompt()를 보여주고, 사용자가 붙여넣은 답을 parse()한다."""
import json

from core.llm import LLMError


class ManualProvider:
    name = "manual"
    max_input_chars = 150_000

    def available(self):
        return True

    def build_prompt(self, system_prompt, user_text, schema):
        return (system_prompt + "\n\n# 출력 형식\n아래 JSON 스키마에 맞는 JSON만, 코드블록 없이 출력하세요.\n"
                + json.dumps(schema, ensure_ascii=False, indent=2)
                + ("\n\n" if user_text.startswith("# ") else "\n\n# 자막\n") + user_text)   # 제목이 이미 있으면 그대로

    def parse(self, pasted: str) -> dict:
        fence = "`" * 3                     # 문서 안 코드블록이 끊기지 않도록 백틱 3개를 직접 쓰지 않음
        t = (pasted or "").strip()
        if t.startswith(fence):
            t = t.split("\n", 1)[1].rsplit(fence, 1)[0] if "\n" in t else ""
        s, e = t.find("{"), t.rfind("}")
        if s < 0 or e < 0:
            raise LLMError("붙여넣은 내용에서 JSON을 찾지 못했습니다.")
        try:
            return json.loads(t[s:e + 1])
        except json.JSONDecodeError as ex:
            raise LLMError(f"붙여넣은 JSON을 읽지 못했습니다: {ex}")

    def complete_json(self, system_prompt, user_text, schema):
        raise LLMError("복사·붙여넣기 방식은 화면에서 프롬프트를 복사해 claude.ai에 붙여넣어 주세요.")
