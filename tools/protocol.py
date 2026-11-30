"""Wire contracts for trusted registry entries and untrusted model calls."""

from typing import Annotated, Literal, TypedDict

from pydantic import BaseModel, ConfigDict, Field


TOOL_PROTOCOL_VERSION = 1


class Arguments(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class ToolCall(Arguments):
    version: Literal[1]
    id: Annotated[str, Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}$")]
    name: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_.-]{0,63}$")]
    arguments: dict


class MemorySearch(Arguments):
    query: Annotated[str, Field(min_length=1, max_length=32768)]
    scope: str | None = "shared"


class ModelMemorySearch(Arguments):
    query: Annotated[str, Field(min_length=1, max_length=320)]


class FileRead(Arguments):
    path: Annotated[str, Field(min_length=1, max_length=512)]


class FileCreate(FileRead):
    content: Annotated[str, Field(max_length=65536)]


class ToolError(TypedDict):
    code: Literal["invalid_call", "invalid_arguments", "capability_denied", "tool_unavailable"]
    message: str
    retryable: bool


class ToolReceipt(TypedDict):
    version: int
    id: str
    call_id: str | None
    tool: str | None
    status: Literal["ok", "error"]
    result: dict | None
    error: ToolError | None
