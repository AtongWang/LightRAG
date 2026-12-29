"""Offline project agent and image approval contracts."""

import base64
import json
from io import BytesIO
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
import pytest
import test_ontology_integrity
from fastapi import FastAPI, HTTPException
from PIL import Image

from lightrag.projects import ProjectManager, agent_images
from lightrag.projects.agent import AgentRequest, project_graph
from lightrag.projects.chat_history import ChatHistory

rag = test_ontology_integrity.rag


@pytest.mark.asyncio
async def test_shared_history_accepts_only_matching_guest_image_owners(rag):
    creator = ChatHistory(rag, "demo", "guest:first")
    visitor = ChatHistory(rag, "demo", "guest:second")
    account = ChatHistory(rag, "demo", "user:alice")
    creator.begin(AgentRequest(query="old"))
    account.begin(AgentRequest(query="private"))
    assert len(visitor.sessions()) == len(account.sessions()) == 1
    draft = uuid4()
    creator.images.mkdir(parents=True, exist_ok=True)
    path = creator.images / f"{draft}.json"
    path.write_text(json.dumps({"owner": creator._image_key("guest:first")}), "utf8")
    assert visitor.read_record(draft)
    with pytest.raises(HTTPException) as exc:
        account.read_record(draft)
    assert exc.value.status_code == 404
    path.write_text(json.dumps({"owner": account.image_owner}), "utf8")
    with pytest.raises(HTTPException) as exc:
        visitor.read_record(draft)
    assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_image_provider_contract(monkeypatch):
    monkeypatch.setenv("IMAGE_API_KEY", "dummy")
    monkeypatch.setenv("IMAGE_BASE_URL", "https://test.invalid/v1")
    monkeypatch.setenv("IMAGE_MODEL", "mock")
    buf = BytesIO()
    Image.new("RGB", (2, 2)).save(buf, "PNG")
    png = buf.getvalue()
    calls = []

    async def post(self, url, **kwargs):
        assert self.headers["Authorization"] == "Bearer dummy"
        calls.append((url, kwargs))
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={"data": [{"b64_json": base64.b64encode(png).decode()}]},
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    assert await agent_images.render("draw", []) == (png, "mock")
    assert await agent_images.render("edit", [png]) == (png, "mock")
    assert calls[0] == (
        "https://test.invalid/v1/images/generations",
        {"json": {"model": "mock", "prompt": "draw"}},
    )
    assert calls[1][0].endswith("/images/edits")
    assert calls[1][1]["files"][0][1][1] == png


@pytest.mark.asyncio
async def test_real_project_search_and_attributes(rag):
    manager = ProjectManager(rag.project_metadata)
    a, b = await manager.create("A"), await manager.create("B")
    await test_ontology_integrity.insert(rag, a, "CATALOG_A")
    await test_ontology_integrity.insert(rag, b, "CATALOG_B")
    docs, _ = await rag.doc_status.get_docs_paginated(project_id=a.project_id)
    nodes = await rag.chunk_entity_relation_graph.get_all_nodes()
    vessel = next(
        n
        for n in nodes
        if n.get("display_name") == "Vessel" and n.get("project_id") == a.project_id
    )
    await rag.chunk_entity_relation_graph.upsert_node(
        vessel["id"], node_data={**vessel, "attributes": '{"color":"jade"}'}
    )
    graph = project_graph(
        rag,
        a.project_id,
        docs[0][1].chunks_list,
        AgentRequest(query="Vessel collection", mode="ask", enable_rerank=False),
    )
    result = await graph.ainvoke({"searches": [], "data": {}})
    assert result["data"]["entities"] and result["data"]["chunks"]
    assert "CATALOG_B" not in json.dumps(result["data"])
    assert "jade" in json.dumps(result["data"]["entities"])


@pytest.mark.asyncio
async def test_research_bounded_and_scoped(rag):
    rag.llm_model_func = AsyncMock(
        side_effect=[
            json.dumps({"mode": "local", "query": q, "image": True}) for q in "abc"
        ]
        + ["answer"]
    )
    rag.aquery_data = AsyncMock(
        return_value={
            "data": {
                "chunks": [{"chunk_id": "ours"}, {"chunk_id": "foreign"}],
                "entities": [{"source_id": "ours", "project_id": "other"}],
            }
        }
    )
    graph = project_graph(
        rag, "p", ["ours"], AgentRequest(query="why", mode="research")
    )
    result = await graph.ainvoke({"searches": [], "data": {}})
    assert not result["image"]
    assert rag.aquery_data.await_count == 3
    assert result["data"]["chunks"] == [{"chunk_id": "ours"}]
    assert not result["data"]["entities"]
    assert all(
        c.kwargs["param"].chunk_ids == ["ours"] for c in rag.aquery_data.await_args_list
    )


@pytest.mark.asyncio
async def test_automatic_bypass_still_searches_and_retries_text(rag):
    rag.llm_model_func = AsyncMock(
        side_effect=['{"mode":"bypass","query":"莫高窟历史"}', "回答"]
    )
    rag.aquery_data = AsyncMock(
        side_effect=[
            {"data": {}},
            {"data": {"chunks": [{"chunk_id": "ours", "content": "史料"}]}},
        ]
    )
    graph = project_graph(
        rag, "p", ["ours"], AgentRequest(query="敦煌莫高窟的具体历史")
    )
    await graph.ainvoke({"searches": [], "data": {}})
    assert [c.kwargs["param"].mode for c in rag.aquery_data.await_args_list] == [
        "mix",
        "naive",
    ]
    assert "史料" in rag.llm_model_func.await_args.args[0]


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["agent", "image"])
async def test_empty_project_never_injects_empty_object(rag, mode):
    rag.llm_model_func = AsyncMock(
        side_effect=['{"mode":"mix","query":"莫高窟"}', "回答"]
    )
    rag.aquery_data = AsyncMock()
    graph = project_graph(rag, "p", [], AgentRequest(query="敦煌莫高窟", mode=mode))
    events = [
        event
        async for event in graph.astream(
            {"searches": [], "data": {}}, stream_mode="custom"
        )
    ]
    rag.aquery_data.assert_not_awaited()
    assert {"source": "empty"} in events
    assert rag.llm_model_func.await_args.args[0] == "敦煌莫高窟"
    assert events[-1] == ({"prompt": "回答"} if mode == "image" else {"text": "回答"})


def configure_auth(monkeypatch, authenticated):
    with patch("sys.argv", ["lightrag-server"]):
        from lightrag.api import utils_api
    monkeypatch.setattr(utils_api, "auth_configured", authenticated)
    monkeypatch.setattr(
        utils_api.auth_handler,
        "validate_token",
        lambda token: {"username": token, "role": "user"},
    )
    return lambda user: {"Authorization": f"Bearer {user}"} if authenticated else {}


@pytest.mark.asyncio
@pytest.mark.parametrize("authenticated", [False, True])
async def test_draft_confirmation_and_isolation(rag, monkeypatch, authenticated):
    headers = configure_auth(monkeypatch, authenticated)
    with patch("sys.argv", ["lightrag-server"]):
        from lightrag.api.routers import query_routes
    manager = ProjectManager(rag.project_metadata)
    a, b = await manager.create("Agent A"), await manager.create("Agent B")
    await test_ontology_integrity.insert(rag, a, "CATALOG_A")
    docs, _ = await rag.doc_status.get_docs_paginated(project_id=a.project_id)
    chunk = docs[0][1].chunks_list[0]
    rag.llm_model_func = AsyncMock(
        side_effect=[
            '{"mode":"mix","query":"Vessel","image":true}',
            "poster",
            '{"mode":"mix","query":"test","image":true}',
            "empty",
        ]
    )
    rag.aquery_data = AsyncMock(
        return_value={
            "data": {
                "chunks": [
                    {
                        "chunk_id": chunk,
                        "is_multimodal": True,
                        "modal_type": "image",
                        "asset_id": "source",
                        "description": "Blue and gold",
                    }
                ]
            }
        }
    )
    app = FastAPI()
    app.include_router(query_routes.create_query_routes(rag))
    buf = BytesIO()
    Image.new("RGB", (2, 2)).save(buf, "PNG")
    png = buf.getvalue()
    render = AsyncMock(return_value=(png, "mock"))
    monkeypatch.setattr(agent_images, "render", render)
    monkeypatch.setattr(
        "lightrag.kg.multimodal_storage.MultimodalAssetStorage.get_asset_content",
        AsyncMock(return_value=png),
    )
    prefix = f"/projects/{a.project_id}/agent"
    other = f"/projects/{b.project_id}/agent"
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
        headers=headers("alice"),
    ) as client:
        response = await client.post(prefix + "/stream", json={"query": "paint"})
        assert response.status_code == 200, response.text
        events = [json.loads(line) for line in response.iter_lines()]
        assert events[-1] == {"done": True}, events
        draft = events[-2]
        session = prefix + "/sessions/" + events[0]["session"]["id"]
        turn_id = events[0]["turn_id"]
        changed = {"prompt": "revised", "selected": ["source"], "reuse": False}
        assert (
            await client.patch(session + "/drafts/" + turn_id, json=changed)
        ).status_code == 200
        saved = (await client.get(session)).json()[0]
        assert saved["data"]["chunks"][0]["chunk_id"] == chunk
        assert saved["media"][0]["asset_id"] == "source"
        assert saved["draft"]["prompt"] == "revised"
        assert saved["draft"]["selected"] == ["source"]
        assert draft["prompt"] == "poster" and draft["assets"] == ["source"]
        assert draft["prompt_assets"] == ["source"]
        folder = agent_images.directory(rag, a.project_id)
        assert agent_images.reference_path(folder, "source").read_bytes() == png
        monkeypatch.setattr(
            "lightrag.kg.multimodal_storage.MultimodalAssetStorage.get_asset_content",
            AsyncMock(return_value=None),
        )
        render.assert_not_awaited()
        path = "/images/" + draft["draft"]
        body = {"prompt": "poster", "references": ["foreign"]}
        assert (await client.post(prefix + path, json=body)).status_code == 403
        body["references"] = ["source"]
        assert (await client.post(other + path, json=body)).status_code == 404
        for _ in range(2):
            assert (await client.post(prefix + path, json=body)).status_code == 200
        conflict = {**body, "prompt": "different"}
        assert (await client.post(prefix + path, json=conflict)).status_code == 409
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://lan",
            headers=headers("bob"),
        ) as visitor:
            expected = 404 if authenticated else 200
            for suffix in ("", "/references", "?reference=source"):
                assert (
                    await visitor.get(prefix + path + suffix)
                ).status_code == expected
            assert (
                await visitor.post(prefix + path, json=body)
            ).status_code == expected
            legacy = {
                "turns": [
                    {
                        "timestamp": "2026-01-01T00:00:00Z",
                        "question": "paint",
                        "text": "",
                        "draft_id": draft["draft"],
                        "edit": changed,
                    }
                ]
            }
            assert (
                await visitor.post(prefix + "/sessions/import", json=legacy)
            ).status_code == expected
        render.assert_awaited_once_with("poster", [png])
        finished = (await client.get(session)).json()[0]
        assert finished["generated"] and finished["draft"]["prompt"] == "poster"
        record = (await client.get(prefix + path + "/references")).json()
        assert record["references"] == record["prompt_assets"] == ["source"]
        assert (await client.get(prefix + path + "?reference=source")).content == png
        assert (
            await client.get(prefix + path + "?reference=foreign")
        ).status_code == 403
        assert (await client.get(other + path + "/references")).status_code == 404
        assert (await client.get(other + path + "?reference=source")).status_code == 404
        assert (await client.get(prefix + path)).content == png
        assert (await client.get(other + path)).status_code == 404
        response = await client.post(
            other + "/stream", json={"query": "lookup", "mode": "ask"}
        )
        assert '"source": "empty"' in response.text and "draft" not in response.text
        assert "当前项目还没有可检索的资料" in response.text
        rag.aquery_data.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("authenticated", [False, True])
async def test_session_survives_reopen_and_is_scoped(rag, monkeypatch, authenticated):
    headers = configure_auth(monkeypatch, authenticated)
    with patch("sys.argv", ["lightrag-server"]):
        from lightrag.api.routers.query_routes import create_query_routes
    manager = ProjectManager(rag.project_metadata)
    a, b = await manager.create("A"), await manager.create("B")
    prefix = f"/projects/{a.project_id}/agent"
    sessions = prefix + "/sessions"
    rag.llm_model_func = AsyncMock(
        side_effect=[
            '{"mode":"mix","query":"q"}',
            "first",
            '{"mode":"mix","query":"q"}',
            "second",
        ]
    )

    def connect(cookies=None, user="alice"):
        app = FastAPI()
        app.include_router(create_query_routes(rag))
        return httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
            cookies=cookies,
            headers=headers(user),
        )

    async with connect() as client:
        assert (await client.get(sessions)).json() == []
        response = await client.post(prefix + "/stream", json={"query": "history"})
        sid = json.loads(response.text.splitlines()[0])["session"]["id"]
        url = sessions + "/" + sid
        cookies = client.cookies
    async with connect(None if authenticated else cookies) as reopened:
        assert (await reopened.get(sessions)).json()[0]["title"] == "history"
        assert (await reopened.get(url)).json()[0]["text"] == "first"
        assert (
            await reopened.get(url.replace(a.project_id, b.project_id))
        ).status_code == 404
        assert (
            await reopened.patch(url, json={"title": "研究笔记"})
        ).status_code == 200
    async with connect() as reopened:
        summary = (await reopened.get(sessions)).json()[0]
        assert summary["shared"] is not authenticated
        assert summary["can_manage"] is authenticated
        if not authenticated:
            assert (await reopened.delete(url)).status_code == 403
            assert (
                await reopened.patch(url, json={"title": "other"})
            ).status_code == 403
        await reopened.post(
            prefix + "/stream", json={"query": "more", "session_id": sid}
        )
        assert [m["text"] for m in (await reopened.get(url)).json()] == [
            "first",
            "second",
        ]
        assert (await reopened.get(sessions)).json()[0]["title"] == "研究笔记"
    with monkeypatch.context() as auth:
        auth.setattr("lightrag.api.utils_api.auth_configured", True)
        async with connect(user="bob") as visitor:
            visitor.headers["Authorization"] = "Bearer bob"
            assert (await visitor.get(sessions)).json() == []
            assert (await visitor.get(url)).status_code == 404
            assert (await visitor.delete(url)).status_code == 404
            assert (
                await visitor.post(
                    prefix + "/stream", json={"query": "x", "session_id": sid}
                )
            ).status_code == 404
    async with connect(cookies) as client:
        assert (await client.delete(url)).status_code == 200
        assert (await client.get(sessions)).json() == []
        legacy = {
            "turns": [
                {
                    "timestamp": "2026-01-01T00:00:00Z",
                    "question": "旧消息",
                    "text": "旧回答",
                }
            ]
        }
        for _ in range(2):
            imported = (await client.post(sessions + "/import", json=legacy)).json()
        assert len((await client.get(sessions)).json()) == 1
        assert (await client.get(sessions + "/" + imported["id"])).json()[0][
            "text"
        ] == "旧回答"
        legacy["turns"].append({**legacy["turns"][0], "question": "追问"})
        second = (await client.post(sessions + "/import", json=legacy)).json()
        assert second["id"] != imported["id"]
        assert len((await client.get(sessions + "/" + second["id"])).json()) == 2
