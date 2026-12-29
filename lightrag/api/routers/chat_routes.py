"""Project chat sessions. Authentication is inherited from the query router."""

import secrets
from asyncio import to_thread
from datetime import datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from lightrag.api import utils_api
from lightrag.projects import ProjectManager
from lightrag.projects.chat_history import ChatHistory


class ChatTitle(BaseModel):
    title: str = Field(max_length=100, pattern=r"\S")


class DraftEdit(BaseModel):
    prompt: str = Field(max_length=4000)
    selected: list[str] = Field(default_factory=list, max_length=3)
    reuse: bool = False


class LegacyTurn(BaseModel):
    timestamp: datetime
    question: str = Field(min_length=1, max_length=8000)
    mode: Literal["agent", "ask", "research", "image"] = "agent"
    text: str = Field(max_length=500000)
    draft_id: UUID | None = None
    edit: DraftEdit | None = None
    parent: UUID | None = None
    source: Literal["empty", "miss", "project", "direct"] | None = None
    data: dict[Literal["entities", "relationships", "chunks"], list[dict]] | None = None
    media: list[dict] = Field(default_factory=list)


class LegacySession(BaseModel):
    turns: list[LegacyTurn] = Field(min_length=1, max_length=20)


def history_for(
    rag, project_id: str, request: Request, response: Response
) -> ChatHistory:
    username = getattr(request.state, "authenticated_username", None)
    if username:
        owner = f"user:{username}"
    else:
        guest = request.cookies.get("lightrag_chat")
        if not guest or len(guest) != 64:
            guest = secrets.token_hex(32)
            response.set_cookie(
                "lightrag_chat",
                guest,
                httponly=True,
                samesite="lax",
                secure=request.url.scheme == "https",
                max_age=365 * 86400,
            )
        owner = f"api:{guest}" if utils_api.auth_configured else f"guest:{guest}"
    return ChatHistory(rag, project_id, owner)


def create_chat_routes(rag, auth) -> APIRouter:
    routes = APIRouter(
        prefix="/projects/{project_id}/agent/sessions", dependencies=[Depends(auth)]
    )

    async def history(
        project_id: str, request: Request, response: Response
    ) -> ChatHistory:
        if not await ProjectManager(rag.project_metadata).get(project_id):
            raise HTTPException(404, "项目不存在")
        response.headers["Cache-Control"] = "private, no-store"
        return history_for(rag, project_id, request, response)

    @routes.get("")
    async def sessions(store: ChatHistory = Depends(history)):
        return await to_thread(store.sessions)

    @routes.post("/import")
    async def migrate(legacy: LegacySession, store: ChatHistory = Depends(history)):
        return await to_thread(store.import_legacy, legacy.turns)

    @routes.get("/{chat}")
    async def read(chat: UUID, store: ChatHistory = Depends(history)):
        return await to_thread(store.read, str(chat))

    @routes.patch("/{chat}")
    async def rename(
        chat: UUID, edit: ChatTitle, store: ChatHistory = Depends(history)
    ):
        await to_thread(store.rename, str(chat), edit.title)

    @routes.patch("/{chat}/drafts/{turn}")
    async def edit_draft(
        chat: UUID, turn: UUID, edit: DraftEdit, store: ChatHistory = Depends(history)
    ):
        await to_thread(store.edit_draft, str(chat), str(turn), edit)

    @routes.delete("/{chat}")
    async def delete(chat: UUID, store: ChatHistory = Depends(history)):
        await to_thread(store.delete, str(chat))

    return routes
