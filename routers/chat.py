from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from agent import Source as AgentSource
from assistant import college_agent
from auth import get_current_user
from database import get_db
from gemini import http_error
from models import User


router = APIRouter(prefix="/api/chat", tags=["chat"])


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)


class Source(BaseModel):
    document: str
    location: str


class ChatResponse(BaseModel):
    reply: str
    data_changed: bool
    sources: list[Source] = []


def _cited(candidates: list[AgentSource], reply: str) -> list[Source]:
    """Keep only the sources the reply actually cites (by file + location, else by file)."""
    text = reply.lower()
    in_reply = [s for s in candidates if s.document.lower() in text]
    exact = [s for s in in_reply if s.location.lower() in text]
    return [Source(document=s.document, location=s.location) for s in exact or in_reply]


@router.post("", response_model=ChatResponse)
def chat(
    request: ChatRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ChatResponse:
    try:
        result = college_agent.run(db, user, request.message)
    except Exception as error:  # noqa: BLE001 - Gemini SDK raises several unrelated error types
        raise http_error(error) from error
    return ChatResponse(
        reply=result.reply or "Sorry, I couldn't come up with an answer. Please try rephrasing.",
        data_changed=result.data_changed,
        sources=_cited(result.sources, result.reply),
    )


@router.delete("", status_code=status.HTTP_204_NO_CONTENT)
def reset_chat(user: User = Depends(get_current_user)) -> None:
    college_agent.reset(user.user_id)
