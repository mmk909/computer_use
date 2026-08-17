from pydantic import BaseModel, ConfigDict, Field
from typing import Any

JsonValue = Any


class MessageIn(BaseModel):
    role: str = Field(min_length=1)
    content: JsonValue


class MessageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    role: str
    content: JsonValue
    created_at: str


class SaveHistoryRequest(BaseModel):
    messages: list[MessageIn]


class SessionSummary(BaseModel):
    session_id: str
    message_count: int
    updated_at: str
    last_preview: str = ""
    vnc_port: int | None = None
    api_port: int | None = None
    container_name: str | None = None
    container_started_at: str | None = None
    container_status: str | None = None


class SessionsResponse(BaseModel):
    sessions: list[SessionSummary]


class HistoryResponse(BaseModel):
    session_id: str
    messages: list[MessageOut]