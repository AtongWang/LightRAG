"""Persistent chat transcripts, separate from the retrieval and model caches."""

import hashlib
import json
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from fastapi import HTTPException

from lightrag.projects.agent_images import directory


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


class ChatHistory:
    def __init__(self, rag, project: str, owner: str):
        self.path = Path(rag.working_dir) / "agent_history.sqlite3"
        self.images = directory(rag, project)
        self.scope = (getattr(rag, "workspace", "") or "", project, owner)
        self.shared = owner.startswith("guest:")
        self.image_owner = self._image_key("shared" if self.shared else owner)

    def _image_key(self, owner: str) -> str:
        scope = (*self.scope[:2], owner)
        return hashlib.sha256(json.dumps(scope).encode()).hexdigest()

    def read_record(self, draft: UUID) -> dict:
        path = self.images / f"{draft}.json"
        if path.is_file():
            info = json.loads(path.read_text(encoding="utf8"))
            # Early project-wide files have no owner. Later ones used a guest hash.
            if info.get("owner", self.image_owner) == self.image_owner:
                return info
            if self.shared:
                with self.connect() as db:
                    guests = db.execute(
                        "SELECT DISTINCT owner FROM chats WHERE workspace=? AND project=? AND owner GLOB 'guest:*'",
                        self.scope[:2],
                    )
                    if any(self._image_key(row[0]) == info["owner"] for row in guests):
                        return info
        raise HTTPException(404, "未找到创作记录")

    @contextmanager
    def connect(self):
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            db.execute("""CREATE TABLE IF NOT EXISTS chats (
                id TEXT PRIMARY KEY, workspace TEXT, project TEXT, owner TEXT,
                title TEXT, updated_at TEXT)""")
            db.execute("""CREATE TABLE IF NOT EXISTS turns (
                id TEXT PRIMARY KEY, chat TEXT REFERENCES chats(id) ON DELETE CASCADE,
                timestamp TEXT, question TEXT, mode TEXT, parent TEXT, result TEXT)""")
            db.execute("CREATE INDEX IF NOT EXISTS by_chat ON turns(chat)")
            yield db

    def _visible(self, db, chat: str | None = None):
        workspace, project, owner = self.scope
        rows = db.execute(
            """SELECT id,title,updated_at,owner=? AS can_manage
               FROM chats WHERE workspace=? AND project=?
               AND (owner=? OR (? AND owner GLOB 'guest:*'))"""
            + (" AND id=?" if chat is not None else " ORDER BY updated_at DESC"),
            (owner, workspace, project, owner, self.shared)
            + ((chat,) if chat is not None else ()),
        )
        return [
            dict(row, can_manage=bool(row["can_manage"]), shared=self.shared)
            for row in rows
        ]

    def _get(self, db, chat: str, *, manage: bool = False) -> dict:
        rows = self._visible(db, chat)
        if not rows:
            raise HTTPException(404, "未找到会话")
        if manage and not rows[0]["can_manage"]:
            raise HTTPException(403, "仅创建此对话的浏览器可改名或删除")
        return rows[0]

    def sessions(self) -> list[dict]:
        with self.connect() as db:
            return self._visible(db)

    def begin(self, request) -> dict:
        chat = str(request.session_id or uuid4())
        timestamp, turn = now(), str(uuid4())
        with self.connect() as db:
            if request.session_id:
                self._get(db, chat)
                db.execute(
                    "UPDATE chats SET updated_at=? WHERE id=?", (timestamp, chat)
                )
            else:
                title = " ".join(request.query.split())[:48]
                db.execute(
                    "INSERT INTO chats VALUES (?,?,?,?,?,?)",
                    (chat, *self.scope, title, timestamp),
                )
            db.execute(
                "INSERT INTO turns VALUES (?,?,?,?,?,?,NULL)",
                (
                    turn,
                    chat,
                    timestamp,
                    request.query,
                    request.mode,
                    str(request.parent) if request.parent else None,
                ),
            )
            return {"session": self._get(db, chat), "turn_id": turn}

    def finish(self, turn: str, result: dict) -> None:
        with self.connect() as db:
            db.execute(
                "UPDATE turns SET result=? WHERE id=?",
                (json.dumps(result, ensure_ascii=False), turn),
            )

    def import_legacy(self, turns: list) -> dict:
        # A retry after a lost response must not duplicate the old browser session.
        first = turns[0]
        chat = str(
            uuid5(
                NAMESPACE_URL, repr((self.scope, [t.model_dump_json() for t in turns]))
            )
        )
        with self.connect() as db:
            inserted = db.execute(
                "INSERT OR IGNORE INTO chats VALUES (?,?,?,?,?,?)",
                (
                    chat,
                    *self.scope,
                    first.question[:48],
                    turns[-1].timestamp.isoformat(),
                ),
            )
            if inserted.rowcount:
                for turn in turns:
                    result = {"text": turn.text, "source": turn.source}
                    if turn.data is not None:
                        result.update(
                            data={
                                k: turn.data.get(k, [])
                                for k in ("entities", "relationships", "chunks")
                            },
                            media=turn.media,
                        )
                    if turn.draft_id and turn.edit:
                        info = self.read_record(turn.draft_id)
                        result["draft"] = dict(
                            turn.edit.model_dump(),
                            draft=str(turn.draft_id),
                            assets=list(info["assets"]),
                            prompt_assets=info.get("prompt_assets", []),
                        )
                    db.execute(
                        "INSERT INTO turns VALUES (?,?,?,?,?,?,?)",
                        (
                            str(uuid4()),
                            chat,
                            turn.timestamp.isoformat(),
                            turn.question,
                            turn.mode,
                            str(turn.parent) if turn.parent else None,
                            json.dumps(result, ensure_ascii=False),
                        ),
                    )
            return self._get(db, chat)

    def read(self, chat: str) -> list[dict]:
        with self.connect() as db:
            self._get(db, chat)
            rows = db.execute(
                "SELECT * FROM turns WHERE chat=? ORDER BY rowid", (chat,)
            ).fetchall()
        turns = []
        for row in rows:
            item = dict(row)
            raw = item.pop("result")
            item.update(json.loads(raw) if raw else {"interrupted": True})
            draft = item.get("draft")
            if draft:
                path = self.images / f"{UUID(draft['draft'])}.image"
                if path.is_file():
                    info = self.read_record(UUID(draft["draft"]))
                    item["generated"] = True
                    draft.update(
                        prompt=info["prompt"],
                        selected=info.get("references", []),
                        reuse=bool(info.get("parent")),
                    )
                    item["parent"] = info.get("parent")
            turns.append(item)
        return turns

    def edit_draft(self, chat: str, turn: str, changes) -> None:
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self._get(db, chat)
            row = db.execute(
                "SELECT result FROM turns WHERE id=? AND chat=?", (turn, chat)
            ).fetchone()
            result = json.loads(row[0]) if row and row[0] else {}
            draft = result.get("draft")
            if not draft:
                raise HTTPException(404, "未找到草稿")
            if not set(changes.selected) <= set(draft["assets"]):
                raise HTTPException(422, "参考图不属于该草稿")
            draft.update(changes.model_dump())
            db.execute(
                "UPDATE turns SET result=? WHERE id=?",
                (json.dumps(result, ensure_ascii=False), turn),
            )

    def rename(self, chat: str, title: str) -> None:
        with self.connect() as db:
            self._get(db, chat, manage=True)
            db.execute("UPDATE chats SET title=? WHERE id=?", (title.strip(), chat))

    def delete(self, chat: str) -> None:
        with self.connect() as db:
            self._get(db, chat, manage=True)
            db.execute("DELETE FROM chats WHERE id=?", (chat,))

    def delete_project(self) -> None:
        if self.path.exists():
            with self.connect() as db:
                db.execute(
                    "DELETE FROM chats WHERE workspace=? AND project=?", self.scope[:2]
                )
