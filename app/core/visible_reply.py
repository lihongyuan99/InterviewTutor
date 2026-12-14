"""Filter provider reasoning envelopes before emitting or persisting reply text."""

from typing import Any

_TAGS = {"<think>": "</think>", "<thinking>": "</thinking>",
         "<|begin_of_thought|>": "<|end_of_thought|>"}


def text_delta(chunk: Any) -> str:
    content = getattr(chunk, "content", chunk)
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(item if isinstance(item, str) else item["text"]
                       for item in content
                       if isinstance(item, str) or isinstance(item, dict)
                       and item.get("type") in (None, "text", "text_delta", "output_text")
                       and isinstance(item.get("text"), str))
    return ""


class LeadingReasoningFilter:
    """Treat only leading protocol envelopes as hidden; keep answer/code literal."""

    def __init__(self):
        self.pending = ""
        self.end = None
        self.visible = False

    def feed(self, text: str) -> str:
        if self.visible:
            return text
        self.pending += text
        while True:
            if self.end:
                end_at = self.pending.lower().find(self.end)
                if end_at < 0:
                    # Keep only a possible closing-tag suffix.
                    self.pending = self.pending[-(len(self.end) - 1):]
                    return ""
                self.pending = self.pending[end_at + len(self.end):]
                self.end = None
            stripped = self.pending.lstrip()
            leading = self.pending[:len(self.pending) - len(stripped)]
            if leading.rsplit("\n", 1)[-1].startswith(("    ", "\t")):
                self.visible = True
                result, self.pending = self.pending, ""
                return result
            lower = stripped.lower()
            opener = next((tag for tag in _TAGS if lower.startswith(tag)), None)
            if opener:
                self.pending = stripped[len(opener):]
                self.end = _TAGS[opener]
            elif any(tag.startswith(lower) for tag in _TAGS):
                self.pending = self.pending[-64:]
                return ""
            else:
                self.visible = True
                result, self.pending = self.pending, ""
                return result


def visible_reply(text: str) -> str:
    return LeadingReasoningFilter().feed(text)
