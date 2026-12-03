"""Request types used by both the coordinator and local Relay."""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from memory.scope import PROJECT_ID


Project = Annotated[str, Field(pattern="^" + PROJECT_ID.pattern + "$")]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")
