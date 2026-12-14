"""Typed numeric description of one successfully sent bounded tutor prompt."""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

SAVED_CONTEXT_USAGE = "interview_tutor_context_usage_v1"


class ReplyContextUsage(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    estimator: Literal["interview-tutor-text-v1"] = "interview-tutor-text-v1"
    role: Literal["tutor", "aggregator"]
    model_id: str = Field(min_length=1, max_length=200)
    effort: Literal["none", "low", "high", "max"] | None = None
    project_window: int = Field(ge=128)
    input_limit: int = Field(ge=128)
    input_used: int = Field(ge=1)
    output_reserved: int = Field(ge=0)
    template_reserve: int = Field(ge=0)
    instructions: int = Field(ge=0)
    background: int = Field(ge=0)
    history: int = Field(ge=0)
    current_turn: int = Field(ge=0)

    @model_validator(mode="after")
    def mathematically_consistent(self):
        if self.input_limit + self.output_reserved + self.template_reserve != self.project_window:
            raise ValueError("invalid context window budget")
        if self.input_used != self.instructions + self.background + self.history + self.current_turn:
            raise ValueError("invalid context usage partition")
        if self.input_used > self.input_limit:
            raise ValueError("input exceeds measured budget")
        return self


def read_context_usage(value: Any) -> ReplyContextUsage | None:
    if not isinstance(value, dict) or value.get("estimator") != "interview-tutor-text-v1":
        return None
    try:
        return ReplyContextUsage.model_validate(value)
    except ValidationError:
        return None


def usage_from_reply(message: Any) -> ReplyContextUsage | None:
    metadata = getattr(message, "additional_kwargs", None)
    return read_context_usage(metadata.get(SAVED_CONTEXT_USAGE)) if isinstance(metadata, dict) else None
