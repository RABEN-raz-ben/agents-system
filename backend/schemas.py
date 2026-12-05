from typing import Annotated, Literal
from pydantic import Field, StrictBool

from backend.api_types import Input, Project
from orchestration.strength import STRENGTH_CAPS, Strength

Short = Annotated[str, Field(min_length=1, max_length=160)]
WorkerIDs = Annotated[list[Short], Field(min_length=1, max_length=STRENGTH_CAPS["strong"])]
Content = Annotated[str, Field(min_length=1, max_length=64000)]


class Job(Input):
    project: Project = "default"
    prompt: Annotated[str, Field(min_length=1, max_length=4000)]
    strength: Strength | None = None
    workers: WorkerIDs | None = None


class NoteEdit(Input):
    title: Short
    content: Content


class Note(NoteEdit):
    scope: Literal["private", "shared", "agent"] = "private"
    owner: Short = "user"
    kind: Literal["note", "document"] = "note"


class FilePath(Input):
    path: Annotated[str, Field(min_length=1, max_length=240)]


class FileWrite(FilePath):
    content: Content


class Decision(Input):
    approve: StrictBool


class Confirm(Input):
    confirm_id: Short


class Followup(Input):
    strength: Strength | None = None
    prompt: Annotated[str, Field(min_length=1, max_length=1800)]


ConversationTitle = Annotated[str, Field(min_length=1, max_length=100)]


class ProjectCreate(Input):
    id: Project
    title: ConversationTitle


class ConversationCreate(Input):
    title: ConversationTitle


class ExcerptReply(Input):
    quote: Annotated[str, Field(min_length=1, max_length=4000)]
    comment: Annotated[str, Field(max_length=4000)]


class ConversationMessage(Input):
    strength: Strength = "medium"
    prompt: Annotated[str, Field(max_length=4000)]
    replies: list[ExcerptReply] = Field(default_factory=list, max_length=8)
    mode: Literal["auto", "direct", "specialist", "multi_agent", "workflow", "dynamic", "engineering", "repository", "application", "skill"] = "auto"
    editable_paths: list[Annotated[str, Field(min_length=1, max_length=180)]] | None = Field(
        default=None, min_length=1, max_length=24)
    runtime_family: Annotated[int, Field(strict=True, ge=1, le=10)] | None = None
    runtime_language: Literal["he", "en"] | None = None
