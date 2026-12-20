"""
This module contains all query-related routes for the LightRAG API.
"""

import asyncio
import json
from typing import Any, Dict, List, Literal, Optional, cast
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field, field_validator

from lightrag.api.utils_api import get_combined_auth_dependency
from lightrag.api.routers.chat_routes import create_chat_routes, history_for
from lightrag.base import QueryParam
from lightrag.projects import agent_images
from lightrag.projects.agent import AgentRequest, project_graph
from lightrag.types import MultimodalQueryResult, MultimodalType
from lightrag.utils import logger

router = APIRouter(tags=["query"])


class QueryRequest(BaseModel):
    query: str = Field(
        min_length=1,
        description="The query text",
    )

    mode: Literal["local", "global", "hybrid", "naive", "mix", "bypass"] = Field(
        default="mix",
        description="Query mode",
    )

    only_need_context: Optional[bool] = Field(
        default=None,
        description="If True, only returns the retrieved context without generating a response.",
    )

    only_need_prompt: Optional[bool] = Field(
        default=None,
        description="If True, only returns the generated prompt without producing a response.",
    )

    response_type: Optional[str] = Field(
        min_length=1,
        default=None,
        description="Defines the response format. Examples: 'Multiple Paragraphs', 'Single Paragraph', 'Bullet Points'.",
    )

    top_k: Optional[int] = Field(
        ge=1,
        default=None,
        description="Number of top items to retrieve. Represents entities in 'local' mode and relationships in 'global' mode.",
    )

    chunk_top_k: Optional[int] = Field(
        ge=1,
        default=None,
        description="Number of text chunks to retrieve initially from vector search and keep after reranking.",
    )

    max_entity_tokens: Optional[int] = Field(
        default=None,
        description="Maximum number of tokens allocated for entity context in unified token control system.",
        ge=1,
    )

    max_relation_tokens: Optional[int] = Field(
        default=None,
        description="Maximum number of tokens allocated for relationship context in unified token control system.",
        ge=1,
    )

    max_total_tokens: Optional[int] = Field(
        default=None,
        description="Maximum total tokens budget for the entire query context (entities + relations + chunks + system prompt).",
        ge=1,
    )

    hl_keywords: list[str] = Field(
        default_factory=list,
        description="List of high-level keywords to prioritize in retrieval. Leave empty to use the LLM to generate the keywords.",
    )

    ll_keywords: list[str] = Field(
        default_factory=list,
        description="List of low-level keywords to refine retrieval focus. Leave empty to use the LLM to generate the keywords.",
    )

    conversation_history: Optional[List[Dict[str, Any]]] = Field(
        default=None,
        description="History messages are only sent to LLM for context, not used for retrieval. Format: [{'role': 'user/assistant', 'content': 'message'}].",
    )

    user_prompt: Optional[str] = Field(
        default=None,
        description="User-provided prompt for the query. If provided, this will be used instead of the default value from prompt template.",
    )

    enable_rerank: Optional[bool] = Field(
        default=None,
        description="Enable reranking for retrieved text chunks. If True but no rerank model is configured, a warning will be issued. Default is True.",
    )

    include_references: Optional[bool] = Field(
        default=True,
        description="If True, includes reference list in responses. Affects /query and /query/stream endpoints. /query/data always includes references.",
    )

    include_chunk_content: Optional[bool] = Field(
        default=False,
        description="If True, includes actual chunk text content in references. Only applies when include_references=True. Useful for evaluation and debugging.",
    )

    stream: Optional[bool] = Field(
        default=True,
        description="If True, enables streaming output for real-time responses. Only affects /query/stream endpoint.",
    )

    project_id: Optional[str] = Field(
        default=None,
        description="Project ID for project-level query isolation. When provided, only retrieves knowledge from the specified project's documents.",
    )

    @field_validator("query", mode="after")
    @classmethod
    def query_strip_after(cls, query: str) -> str:
        return query.strip()

    @field_validator("conversation_history", mode="after")
    @classmethod
    def conversation_history_role_check(
        cls, conversation_history: List[Dict[str, Any]] | None
    ) -> List[Dict[str, Any]] | None:
        if conversation_history is None:
            return None
        for msg in conversation_history:
            if "role" not in msg:
                raise ValueError("Each message must have a 'role' key.")
            if not isinstance(msg["role"], str) or not msg["role"].strip():
                raise ValueError("Each message 'role' must be a non-empty string.")
        return conversation_history

    def to_query_params(
        self, is_stream: bool, chunk_ids: list[str] = None
    ) -> "QueryParam":
        """Converts a QueryRequest instance into a QueryParam instance."""
        # Use Pydantic's `.model_dump(exclude_none=True)` to remove None values automatically
        # Exclude API-level parameters that don't belong in QueryParam
        request_data = self.model_dump(
            exclude_none=True, exclude={"query", "include_chunk_content", "project_id"}
        )

        # Ensure `mode` and `stream` are set explicitly
        param = QueryParam(**request_data)
        param.stream = is_stream

        # Set chunk_ids for project-level filtering
        if chunk_ids:
            param.chunk_ids = chunk_ids

        return param


class ReferenceItem(BaseModel):
    """A single reference item in query responses."""

    reference_id: str = Field(description="Unique reference identifier")
    file_path: str = Field(description="Path to the source file")
    content: Optional[List[str]] = Field(
        default=None,
        description="List of chunk contents from this file (only present when include_chunk_content=True)",
    )


class QueryResponse(BaseModel):
    response: str = Field(
        description="The generated response",
    )
    references: Optional[List[ReferenceItem]] = Field(
        default=None,
        description="Reference list (Disabled when include_references=False, /query/data always includes references.)",
    )
    multimodal_results: Optional[List[MultimodalQueryResult]] = Field(
        default=None,
        description="Multimodal results derived from retrieved chunks",
    )


class QueryDataResponse(BaseModel):
    status: str = Field(description="Query execution status")
    message: str = Field(description="Status message")
    data: Dict[str, Any] = Field(
        description="Query result data containing entities, relationships, chunks, and references"
    )
    metadata: Dict[str, Any] = Field(
        description="Query metadata including mode, keywords, and processing information"
    )


class StreamChunkResponse(BaseModel):
    """Response model for streaming chunks in NDJSON format"""

    references: Optional[List[Dict[str, str]]] = Field(
        default=None,
        description="Reference list (only in first chunk when include_references=True)",
    )
    multimodal_results: Optional[List[MultimodalQueryResult]] = Field(
        default=None,
        description="Multimodal results (only in first chunk if present)",
    )
    response: Optional[str] = Field(
        default=None, description="Response content chunk or complete response"
    )
    error: Optional[str] = Field(
        default=None, description="Error message if processing fails"
    )


async def _build_multimodal_results(
    chunks: List[Dict[str, Any]] | None,
    asset_storage: Any | None,
) -> List[MultimodalQueryResult]:
    if not chunks:
        logger.debug("[_build_multimodal_results] No chunks provided")
        return []

    # Initialize asset_storage if not already initialized
    if (
        asset_storage
        and hasattr(asset_storage, "_initialized")
        and not asset_storage._initialized
    ):
        try:
            await asset_storage.initialize()
        except Exception as e:
            logger.warning(f"Failed to initialize asset_storage: {e}")
            asset_storage = None

    logger.debug(f"[_build_multimodal_results] Processing {len(chunks)} chunks")
    results: List[MultimodalQueryResult] = []
    multimodal_count = 0

    for chunk in chunks:
        if not isinstance(chunk, dict):
            continue
        if not chunk.get("is_multimodal"):
            continue

        modal_type = chunk.get("modal_type") or "generic"
        asset_id = chunk.get("asset_id")
        asset_url = None
        thumbnail_url = None
        if asset_storage and asset_id:
            try:
                await asset_storage.get_asset(asset_id)
                # Use correct base_url: routes are at /multimodal, not /api/multimodal
                asset_url = asset_storage.get_asset_url(
                    asset_id, base_url="/multimodal"
                )
                thumbnail_url = asset_storage.get_thumbnail_url(
                    asset_id, base_url="/multimodal"
                )
            except Exception as e:
                logger.debug(f"Failed to get asset URLs for {asset_id}: {e}")
                asset_url = None
                thumbnail_url = None

        results.append(
            MultimodalQueryResult(
                content_type=modal_type,
                content_id=chunk.get("chunk_id", ""),
                asset_id=asset_id,
                description=chunk.get("description") or chunk.get("content", ""),
                asset_url=asset_url,
                thumbnail_url=thumbnail_url,
                table_html=chunk.get("table_html"),
                table_markdown=chunk.get("table_markdown"),
                equation_latex=chunk.get("equation_latex"),
                source_file=chunk.get("file_path") or chunk.get("source_file"),
                page_index=chunk.get("page_idx"),
            )
        )
        multimodal_count += 1

    logger.debug(
        f"[_build_multimodal_results] Found {multimodal_count} multimodal chunks"
    )
    logger.debug(f"[_build_multimodal_results] Returning {len(results)} results")
    return results


async def _build_multimodal_results_from_entities(
    entities: List[Dict[str, Any]] | None,
    asset_storage: Any | None,
) -> List[MultimodalQueryResult]:
    if not entities:
        logger.debug("[_build_multimodal_results_from_entities] No entities provided")
        return []

    if (
        asset_storage
        and hasattr(asset_storage, "_initialized")
        and not asset_storage._initialized
    ):
        try:
            await asset_storage.initialize()
        except Exception as e:
            logger.warning(f"Failed to initialize asset_storage: {e}")
            asset_storage = None

    def normalize_modal_type(value: str | None) -> MultimodalType:
        normalized = (value or "").strip().lower()
        if normalized in {"image", "table", "equation", "audio", "video", "generic"}:
            return cast(MultimodalType, normalized)
        if normalized in {"figure", "chart", "diagram"}:
            return "image"
        if normalized in {"图像", "图片"}:
            return "image"
        if normalized in {"表格"}:
            return "table"
        if normalized in {"公式"}:
            return "equation"
        return "generic"

    results: List[MultimodalQueryResult] = []
    multimodal_count = 0

    for entity in entities:
        if not isinstance(entity, dict):
            continue

        meta = entity.get("multimodal_meta")
        if isinstance(meta, str):
            try:
                meta = json.loads(meta)
            except json.JSONDecodeError:
                meta = {}
        meta = meta if isinstance(meta, dict) else {}

        if not (
            entity.get("is_multimodal")
            or meta.get("is_multimodal")
            or entity.get("asset_id")
            or meta.get("asset_id")
            or entity.get("table_html")
            or meta.get("table_html")
            or entity.get("equation_latex")
            or meta.get("equation_latex")
        ):
            continue

        modal_type = normalize_modal_type(
            entity.get("modal_type")
            or meta.get("modal_type")
            or entity.get("entity_type")
        )

        asset_id = entity.get("asset_id") or meta.get("asset_id")
        asset_url = None
        thumbnail_url = None
        if asset_storage and asset_id:
            try:
                await asset_storage.get_asset(asset_id)
                asset_url = asset_storage.get_asset_url(
                    asset_id, base_url="/multimodal"
                )
                thumbnail_url = asset_storage.get_thumbnail_url(
                    asset_id, base_url="/multimodal"
                )
            except Exception as e:
                logger.debug(f"Failed to get asset URLs for {asset_id}: {e}")
                asset_url = None
                thumbnail_url = None

        results.append(
            MultimodalQueryResult(
                content_type=modal_type,
                content_id=entity.get("source_id") or entity.get("entity_name", ""),
                asset_id=asset_id,
                description=entity.get("description", ""),
                asset_url=asset_url,
                thumbnail_url=thumbnail_url,
                table_html=entity.get("table_html") or meta.get("table_html"),
                table_markdown=entity.get("table_markdown")
                or meta.get("table_markdown"),
                equation_latex=entity.get("equation_latex")
                or meta.get("equation_latex"),
                source_file=entity.get("file_path"),
                page_index=entity.get("page_idx") or meta.get("page_idx"),
            )
        )
        multimodal_count += 1

    logger.debug(
        f"[_build_multimodal_results_from_entities] Found {multimodal_count} multimodal entities"
    )
    logger.debug(
        f"[_build_multimodal_results_from_entities] Returning {len(results)} results"
    )
    return results


async def _collect_multimodal_results(entities, chunks, asset_storage):
    """Prefer source chunks without dropping additional entity-only assets."""
    candidates = await _build_multimodal_results(chunks, asset_storage)
    candidates.extend(await _build_multimodal_results_from_entities(entities, asset_storage))
    results = {}
    for item in candidates:
        key = (item.content_type, item.asset_id or item.table_html or item.equation_latex or item.content_id)
        results.setdefault(key, item)
    return list(results.values())


def create_query_routes(rag, api_key: Optional[str] = None, top_k: int = 60):
    # Each app must bind its own storage and authentication dependencies.
    routes = APIRouter(tags=["query"]) if router.routes else router
    combined_auth = get_combined_auth_dependency(api_key)
    routes.include_router(create_chat_routes(rag, combined_auth))
    asset_storage = None
    try:
        from lightrag.kg.multimodal_storage import MultimodalAssetStorage

        asset_storage = MultimodalAssetStorage(working_dir=rag.working_dir)
    except Exception:
        asset_storage = None

    async def get_project_chunk_ids(project_id: str) -> list[str]:
        """
        Get all chunk IDs belonging to a specific project.

        Args:
            project_id: The project ID to get chunks for

        Returns:
            List of chunk IDs belonging to the project, or None if project not found
        """
        if not project_id:
            return None

        try:
            from lightrag.projects import ProjectManager

            kv_storage = rag.project_metadata
            project_manager = ProjectManager(kv_storage)

            project = await project_manager.get(project_id)
            if not project:
                logger.warning(f"Project '{project_id}' not found for query filtering")
                raise HTTPException(status_code=404, detail=f"Project '{project_id}' not found")

            # Get all documents belonging to this project
            doc_status_storage = rag.doc_status
            from lightrag.projects.service import get_project_documents

            docs_list, total_count = await get_project_documents(doc_status_storage, project_id)

            if not docs_list:
                logger.info(f"No documents found for project '{project_id}'")
                return []

            # Collect all chunk IDs from project documents
            project_chunk_ids = []
            for doc_id, doc_status in docs_list:
                if doc_status.chunks_list:
                    project_chunk_ids.extend(doc_status.chunks_list)

            logger.info(
                f"Project '{project_id}' has {len(project_chunk_ids)} chunks for query filtering"
            )
            return project_chunk_ids

        except HTTPException:
            raise
        except Exception as e:
            logger.error(f"Error getting project chunk IDs for '{project_id}': {e}")
            raise HTTPException(status_code=500, detail="Project filtering failed") from e

    @routes.post("/projects/{project_id}/agent/stream", dependencies=[Depends(combined_auth)])
    async def agent_stream(project_id: str, request: AgentRequest, http: Request, response: Response):
        scope = await get_project_chunk_ids(project_id)
        graph = project_graph(rag, project_id, scope, request)
        store = history_for(rag, project_id, http, response)
        started = await asyncio.to_thread(store.begin, request)

        async def events():
            data, media = {}, []
            result = {"text": ""}
            try:
                yield json.dumps(started, ensure_ascii=False) + "\n"
                async for kind, event in graph.astream(
                    {"searches": [], "data": {}}, stream_mode=["updates", "custom"]
                ):
                    if kind == "updates":
                        if "retrieve" not in event:
                            continue
                        data = event["retrieve"]["data"]
                        media = await _collect_multimodal_results(
                            data["entities"], data["chunks"], asset_storage
                        )
                        event = {
                            "data": data,
                            "media": [item.model_dump(mode="json") for item in media],
                        }
                    elif "prompt" in event:
                        event.update(await agent_images.save_draft(
                            store.images, store.image_owner, media, data, event["prompt"], asset_storage
                        ))
                    if "text" in event:
                        result["text"] += event["text"]
                    elif "draft" in event:
                        result["draft"] = event
                    elif "step" not in event:
                        result.update(event)
                    yield json.dumps(event, ensure_ascii=False) + "\n"
            except (asyncio.CancelledError, GeneratorExit):
                result["interrupted"] = True
                raise
            except Exception as exc:
                logger.warning("Project agent failed (%s)", type(exc).__name__)
                result["interrupted"] = True
            finally:
                try:
                    await asyncio.shield(asyncio.to_thread(store.finish, started["turn_id"], result))
                except Exception as exc:
                    logger.error("Could not save chat turn (%s)", type(exc).__name__)
                    result["save_failed"] = True
            if result.get("save_failed"):
                yield '{"error":"对话未能完整保存，请检查工作目录。"}\n'
            elif result.get("interrupted"):
                yield '{"error":"任务中断，请检查模型与检索服务。"}\n'
            else:
                yield '{"done":true}\n'

        stream = StreamingResponse(events(), media_type="application/x-ndjson")
        if "set-cookie" in response.headers:
            stream.headers["set-cookie"] = response.headers["set-cookie"]
        return stream

    @routes.post("/projects/{project_id}/agent/images/{draft}", dependencies=[Depends(combined_auth)])
    async def create_image(project_id: str, draft: UUID, request: agent_images.ImageRequest, http: Request, response: Response):
        scope = await get_project_chunk_ids(project_id)
        store = history_for(rag, project_id, http, response)
        return await agent_images.generate(store.images, store.image_owner, draft, request, scope, asset_storage)

    @routes.get("/projects/{project_id}/agent/images/{draft}/references", dependencies=[Depends(combined_auth)])
    async def image_references(project_id: str, draft: UUID, http: Request, response: Response):
        await get_project_chunk_ids(project_id)
        response.headers["Cache-Control"] = "private, no-store"
        store = history_for(rag, project_id, http, response)
        info = agent_images.read_record(store.images, draft, store.image_owner)
        return {
            "prompt_assets": info.get("prompt_assets", []),
            "references": info.get("references", []),
            "parent": info.get("parent"),
            "draft_prompt": info.get("draft_prompt"),
        }

    @routes.get("/projects/{project_id}/agent/images/{draft}", dependencies=[Depends(combined_auth)])
    async def read_image(project_id: str, draft: UUID, http: Request, response: Response, reference: str | None = None):
        scope = await get_project_chunk_ids(project_id)
        store = history_for(rag, project_id, http, response)
        folder = store.images
        info = agent_images.read_record(folder, draft, store.image_owner)
        path = folder / f"{draft}.image"
        if reference is not None:
            from lightrag.constants import GRAPH_FIELD_SEP

            source = info["assets"].get(reference)
            if not source or not set(source.split(GRAPH_FIELD_SEP)) <= set(scope):
                raise HTTPException(403, "参考图不属于当前项目或已移除")
            try:
                archived = await agent_images.archive_reference(folder, reference, asset_storage)
            except (OSError, ValueError):
                archived = None
            if not archived:
                raise HTTPException(404, "参考图不可用")
            mime = f"image/{agent_images.image_type(archived.read_bytes())}"
            return FileResponse(archived, media_type=mime, headers={"Cache-Control": "private, no-store"})
        if not path.is_file():
            raise HTTPException(404, "未找到作品")
        return FileResponse(path, media_type=info["mime"], headers={"Cache-Control": "private, no-store"})

    @routes.post(
        "/query",
        response_model=QueryResponse,
        dependencies=[Depends(combined_auth)],
        responses={
            200: {
                "description": "Successful RAG query response",
                "content": {
                    "application/json": {
                        "schema": {
                            "type": "object",
                            "properties": {
                                "response": {
                                    "type": "string",
                                    "description": "The generated response from the RAG system",
                                },
                                "references": {
                                    "type": "array",
                                    "items": {
                                        "type": "object",
                                        "properties": {
                                            "reference_id": {"type": "string"},
                                            "file_path": {"type": "string"},
                                            "content": {
                                                "type": "array",
                                                "items": {"type": "string"},
                                                "description": "List of chunk contents from this file (only included when include_chunk_content=True)",
                                            },
                                        },
                                    },
                                    "description": "Reference list (only included when include_references=True)",
                                },
                            },
                            "required": ["response"],
                        },
                        "examples": {
                            "with_references": {
                                "summary": "Response with references",
                                "description": "Example response when include_references=True",
                                "value": {
                                    "response": "Artificial Intelligence (AI) is a branch of computer science that aims to create intelligent machines capable of performing tasks that typically require human intelligence, such as learning, reasoning, and problem-solving.",
                                    "references": [
                                        {
                                            "reference_id": "1",
                                            "file_path": "/documents/ai_overview.pdf",
                                        },
                                        {
                                            "reference_id": "2",
                                            "file_path": "/documents/machine_learning.txt",
                                        },
                                    ],
                                },
                            },
                            "with_chunk_content": {
                                "summary": "Response with chunk content",
                                "description": "Example response when include_references=True and include_chunk_content=True. Note: content is an array of chunks from the same file.",
                                "value": {
                                    "response": "Artificial Intelligence (AI) is a branch of computer science that aims to create intelligent machines capable of performing tasks that typically require human intelligence, such as learning, reasoning, and problem-solving.",
                                    "references": [
                                        {
                                            "reference_id": "1",
                                            "file_path": "/documents/ai_overview.pdf",
                                            "content": [
                                                "Artificial Intelligence (AI) represents a transformative field in computer science focused on creating systems that can perform tasks requiring human-like intelligence. These tasks include learning from experience, understanding natural language, recognizing patterns, and making decisions.",
                                                "AI systems can be categorized into narrow AI, which is designed for specific tasks, and general AI, which aims to match human cognitive abilities across a wide range of domains.",
                                            ],
                                        },
                                        {
                                            "reference_id": "2",
                                            "file_path": "/documents/machine_learning.txt",
                                            "content": [
                                                "Machine learning is a subset of AI that enables computers to learn and improve from experience without being explicitly programmed. It focuses on the development of algorithms that can access data and use it to learn for themselves."
                                            ],
                                        },
                                    ],
                                },
                            },
                            "without_references": {
                                "summary": "Response without references",
                                "description": "Example response when include_references=False",
                                "value": {
                                    "response": "Artificial Intelligence (AI) is a branch of computer science that aims to create intelligent machines capable of performing tasks that typically require human intelligence, such as learning, reasoning, and problem-solving."
                                },
                            },
                            "different_modes": {
                                "summary": "Different query modes",
                                "description": "Examples of responses from different query modes",
                                "value": {
                                    "local_mode": "Focuses on specific entities and their relationships",
                                    "global_mode": "Provides broader context from relationship patterns",
                                    "hybrid_mode": "Combines local and global approaches",
                                    "naive_mode": "Simple vector similarity search",
                                    "mix_mode": "Integrates knowledge graph and vector retrieval",
                                },
                            },
                        },
                    }
                },
            },
            400: {
                "description": "Bad Request - Invalid input parameters",
                "content": {
                    "application/json": {
                        "schema": {
                            "type": "object",
                            "properties": {"detail": {"type": "string"}},
                        },
                        "example": {
                            "detail": "Query text must be at least 3 characters long"
                        },
                    }
                },
            },
            500: {
                "description": "Internal Server Error - Query processing failed",
                "content": {
                    "application/json": {
                        "schema": {
                            "type": "object",
                            "properties": {"detail": {"type": "string"}},
                        },
                        "example": {
                            "detail": "Failed to process query: LLM service unavailable"
                        },
                    }
                },
            },
        },
    )
    async def query_text(request: QueryRequest):
        """
        Comprehensive RAG query endpoint with non-streaming response. Parameter "stream" is ignored.

        This endpoint performs Retrieval-Augmented Generation (RAG) queries using various modes
        to provide intelligent responses based on your knowledge base.

        **Query Modes:**
        - **local**: Focuses on specific entities and their direct relationships
        - **global**: Analyzes broader patterns and relationships across the knowledge graph
        - **hybrid**: Combines local and global approaches for comprehensive results
        - **naive**: Simple vector similarity search without knowledge graph
        - **mix**: Integrates knowledge graph retrieval with vector search (recommended)
        - **bypass**: Direct LLM query without knowledge retrieval

        conversation_history parameteris sent to LLM only, does not affect retrieval results.

        **Usage Examples:**

        Basic query:
        ```json
        {
            "query": "What is machine learning?",
            "mode": "mix"
        }
        ```

        Bypass initial LLM call by providing high-level and low-level keywords:
        ```json
        {
            "query": "What is Retrieval-Augmented-Generation?",
            "hl_keywords": ["machine learning", "information retrieval", "natural language processing"],
            "ll_keywords": ["retrieval augmented generation", "RAG", "knowledge base"],
            "mode": "mix"
        }
        ```

        Advanced query with references:
        ```json
        {
            "query": "Explain neural networks",
            "mode": "hybrid",
            "include_references": true,
            "response_type": "Multiple Paragraphs",
            "top_k": 10
        }
        ```

        Conversation with history:
        ```json
        {
            "query": "Can you give me more details?",
            "conversation_history": [
                {"role": "user", "content": "What is AI?"},
                {"role": "assistant", "content": "AI is artificial intelligence..."}
            ]
        }
        ```

        Args:
            request (QueryRequest): The request object containing query parameters:
                - **query**: The question or prompt to process (min 3 characters)
                - **mode**: Query strategy - "mix" recommended for best results
                - **include_references**: Whether to include source citations
                - **response_type**: Format preference (e.g., "Multiple Paragraphs")
                - **top_k**: Number of top entities/relations to retrieve
                - **conversation_history**: Previous dialogue context
                - **max_total_tokens**: Token budget for the entire response

        Returns:
            QueryResponse: JSON response containing:
                - **response**: The generated answer to your query
                - **references**: Source citations (if include_references=True)

        Raises:
            HTTPException:
                - 400: Invalid input parameters (e.g., query too short)
                - 500: Internal processing error (e.g., LLM service unavailable)
        """
        try:
            # Get project chunk IDs for filtering if project_id is provided
            chunk_ids = None
            if request.project_id:
                chunk_ids = await get_project_chunk_ids(request.project_id)
                if chunk_ids is not None and len(chunk_ids) == 0:
                    # Project has no documents yet
                    return QueryResponse(
                        response="该项目暂无文档，无法进行知识检索。请先上传文档。",
                        references=None,
                    )

            param = request.to_query_params(
                False, chunk_ids=chunk_ids
            )  # Ensure stream=False for non-streaming endpoint
            # Force stream=False for /query endpoint regardless of include_references setting
            param.stream = False

            # Unified approach: always use aquery_llm for both cases
            result = await rag.aquery_llm(request.query, param=param)

            # Extract LLM response and references from unified result
            llm_response = result.get("llm_response", {})
            data = result.get("data", {})
            references = data.get("references", [])

            # Get the non-streaming response content
            response_content = llm_response.get("content", "")
            if not response_content:
                response_content = "No relevant context found for the query."

            # Enrich references with chunk content if requested
            if request.include_references and request.include_chunk_content:
                chunks = data.get("chunks", [])
                # Create a mapping from reference_id to chunk content
                ref_id_to_content = {}
                for chunk in chunks:
                    ref_id = chunk.get("reference_id", "")
                    content = chunk.get("content", "")
                    if ref_id and content:
                        # Collect chunk content; join later to avoid quadratic string concatenation
                        ref_id_to_content.setdefault(ref_id, []).append(content)

                # Add content to references
                enriched_references = []
                for ref in references:
                    ref_copy = ref.copy()
                    ref_id = ref.get("reference_id", "")
                    if ref_id in ref_id_to_content:
                        # Keep content as a list of chunks (one file may have multiple chunks)
                        ref_copy["content"] = ref_id_to_content[ref_id]
                    enriched_references.append(ref_copy)
                references = enriched_references

            multimodal_results = await _collect_multimodal_results(
                data.get("entities", []), data.get("chunks", []), asset_storage,
            )

            logger.info(
                f"[/query] Returning {len(multimodal_results) if multimodal_results else 0} multimodal results"
            )

            # Return response with or without references based on request
            if request.include_references:
                return QueryResponse(
                    response=response_content,
                    references=references,
                    multimodal_results=multimodal_results or None,
                )
            else:
                return QueryResponse(
                    response=response_content,
                    references=None,
                    multimodal_results=multimodal_results or None,
                )
        except HTTPException:
            raise
        except Exception as e:
            logger.error(f"Error processing query: {str(e)}", exc_info=True)
            raise HTTPException(status_code=500, detail=str(e))

    @routes.post(
        "/query/stream",
        dependencies=[Depends(combined_auth)],
        responses={
            200: {
                "description": "Flexible RAG query response - format depends on stream parameter",
                "content": {
                    "application/x-ndjson": {
                        "schema": {
                            "type": "string",
                            "format": "ndjson",
                            "description": "Newline-delimited JSON (NDJSON) format used for both streaming and non-streaming responses. For streaming: multiple lines with separate JSON objects. For non-streaming: single line with complete JSON object.",
                            "example": '{"references": [{"reference_id": "1", "file_path": "/documents/ai.pdf"}]}\n{"response": "Artificial Intelligence is"}\n{"response": " a field of computer science"}\n{"response": " that focuses on creating intelligent machines."}',
                        },
                        "examples": {
                            "streaming_with_references": {
                                "summary": "Streaming mode with references (stream=true)",
                                "description": "Multiple NDJSON lines when stream=True and include_references=True. First line contains references, subsequent lines contain response chunks.",
                                "value": '{"references": [{"reference_id": "1", "file_path": "/documents/ai_overview.pdf"}, {"reference_id": "2", "file_path": "/documents/ml_basics.txt"}]}\n{"response": "Artificial Intelligence (AI) is a branch of computer science"}\n{"response": " that aims to create intelligent machines capable of performing"}\n{"response": " tasks that typically require human intelligence, such as learning,"}\n{"response": " reasoning, and problem-solving."}',
                            },
                            "streaming_with_chunk_content": {
                                "summary": "Streaming mode with chunk content (stream=true, include_chunk_content=true)",
                                "description": "Multiple NDJSON lines when stream=True, include_references=True, and include_chunk_content=True. First line contains references with content arrays (one file may have multiple chunks), subsequent lines contain response chunks.",
                                "value": '{"references": [{"reference_id": "1", "file_path": "/documents/ai_overview.pdf", "content": ["Artificial Intelligence (AI) represents a transformative field...", "AI systems can be categorized into narrow AI and general AI..."]}, {"reference_id": "2", "file_path": "/documents/ml_basics.txt", "content": ["Machine learning is a subset of AI that enables computers to learn..."]}]}\n{"response": "Artificial Intelligence (AI) is a branch of computer science"}\n{"response": " that aims to create intelligent machines capable of performing"}\n{"response": " tasks that typically require human intelligence."}',
                            },
                            "streaming_without_references": {
                                "summary": "Streaming mode without references (stream=true)",
                                "description": "Multiple NDJSON lines when stream=True and include_references=False. Only response chunks are sent.",
                                "value": '{"response": "Machine learning is a subset of artificial intelligence"}\n{"response": " that enables computers to learn and improve from experience"}\n{"response": " without being explicitly programmed for every task."}',
                            },
                            "non_streaming_with_references": {
                                "summary": "Non-streaming mode with references (stream=false)",
                                "description": "Single NDJSON line when stream=False and include_references=True. Complete response with references in one message.",
                                "value": '{"references": [{"reference_id": "1", "file_path": "/documents/neural_networks.pdf"}], "response": "Neural networks are computational models inspired by biological neural networks that consist of interconnected nodes (neurons) organized in layers. They are fundamental to deep learning and can learn complex patterns from data through training processes."}',
                            },
                            "non_streaming_without_references": {
                                "summary": "Non-streaming mode without references (stream=false)",
                                "description": "Single NDJSON line when stream=False and include_references=False. Complete response only.",
                                "value": '{"response": "Deep learning is a subset of machine learning that uses neural networks with multiple layers (hence deep) to model and understand complex patterns in data. It has revolutionized fields like computer vision, natural language processing, and speech recognition."}',
                            },
                            "error_response": {
                                "summary": "Error during streaming",
                                "description": "Error handling in NDJSON format when an error occurs during processing.",
                                "value": '{"references": [{"reference_id": "1", "file_path": "/documents/ai.pdf"}]}\n{"response": "Artificial Intelligence is"}\n{"error": "LLM service temporarily unavailable"}',
                            },
                        },
                    }
                },
            },
            400: {
                "description": "Bad Request - Invalid input parameters",
                "content": {
                    "application/json": {
                        "schema": {
                            "type": "object",
                            "properties": {"detail": {"type": "string"}},
                        },
                        "example": {
                            "detail": "Query text must be at least 3 characters long"
                        },
                    }
                },
            },
            500: {
                "description": "Internal Server Error - Query processing failed",
                "content": {
                    "application/json": {
                        "schema": {
                            "type": "object",
                            "properties": {"detail": {"type": "string"}},
                        },
                        "example": {
                            "detail": "Failed to process streaming query: Knowledge graph unavailable"
                        },
                    }
                },
            },
        },
    )
    async def query_text_stream(request: QueryRequest):
        """
        Advanced RAG query endpoint with flexible streaming response.

        This endpoint provides the most flexible querying experience, supporting both real-time streaming
        and complete response delivery based on your integration needs.

        **Response Modes:**
        - Real-time response delivery as content is generated
        - NDJSON format: each line is a separate JSON object
        - First line: `{"references": [...]}` (if include_references=True)
        - Subsequent lines: `{"response": "content chunk"}`
        - Error handling: `{"error": "error message"}`

        > If stream parameter is False, or the query hit LLM cache, complete response delivered in a single streaming message.

        **Response Format Details**
        - **Content-Type**: `application/x-ndjson` (Newline-Delimited JSON)
        - **Structure**: Each line is an independent, valid JSON object
        - **Parsing**: Process line-by-line, each line is self-contained
        - **Headers**: Includes cache control and connection management

        **Query Modes (same as /query endpoint)**
        - **local**: Entity-focused retrieval with direct relationships
        - **global**: Pattern analysis across the knowledge graph
        - **hybrid**: Combined local and global strategies
        - **naive**: Vector similarity search only
        - **mix**: Integrated knowledge graph + vector retrieval (recommended)
        - **bypass**: Direct LLM query without knowledge retrieval

        conversation_history parameteris sent to LLM only, does not affect retrieval results.

        **Usage Examples**

        Real-time streaming query:
        ```json
        {
            "query": "Explain machine learning algorithms",
            "mode": "mix",
            "stream": true,
            "include_references": true
        }
        ```

        Bypass initial LLM call by providing high-level and low-level keywords:
        ```json
        {
            "query": "What is Retrieval-Augmented-Generation?",
            "hl_keywords": ["machine learning", "information retrieval", "natural language processing"],
            "ll_keywords": ["retrieval augmented generation", "RAG", "knowledge base"],
            "mode": "mix"
        }
        ```

        Complete response query:
        ```json
        {
            "query": "What is deep learning?",
            "mode": "hybrid",
            "stream": false,
            "response_type": "Multiple Paragraphs"
        }
        ```

        Conversation with context:
        ```json
        {
            "query": "Can you elaborate on that?",
            "stream": true,
            "conversation_history": [
                {"role": "user", "content": "What is neural network?"},
                {"role": "assistant", "content": "A neural network is..."}
            ]
        }
        ```

        **Response Processing:**

        ```python
        async for line in response.iter_lines():
            data = json.loads(line)
            if "references" in data:
                # Handle references (first message)
                references = data["references"]
            if "response" in data:
                # Handle content chunk
                content_chunk = data["response"]
            if "error" in data:
                # Handle error
                error_message = data["error"]
        ```

        **Error Handling:**
        - Streaming errors are delivered as `{"error": "message"}` lines
        - Non-streaming errors raise HTTP exceptions
        - Partial responses may be delivered before errors in streaming mode
        - Always check for error objects when processing streaming responses

        Args:
            request (QueryRequest): The request object containing query parameters:
                - **query**: The question or prompt to process (min 3 characters)
                - **mode**: Query strategy - "mix" recommended for best results
                - **stream**: Enable streaming (True) or complete response (False)
                - **include_references**: Whether to include source citations
                - **response_type**: Format preference (e.g., "Multiple Paragraphs")
                - **top_k**: Number of top entities/relations to retrieve
                - **conversation_history**: Previous dialogue context for multi-turn conversations
                - **max_total_tokens**: Token budget for the entire response

        Returns:
            StreamingResponse: NDJSON streaming response containing:
                - **Streaming mode**: Multiple JSON objects, one per line
                  - References object (if requested): `{"references": [...]}`
                  - Content chunks: `{"response": "chunk content"}`
                  - Error objects: `{"error": "error message"}`
                - **Non-streaming mode**: Single JSON object
                  - Complete response: `{"references": [...], "response": "complete content"}`

        Raises:
            HTTPException:
                - 400: Invalid input parameters (e.g., query too short, invalid mode)
                - 500: Internal processing error (e.g., LLM service unavailable)

        Note:
            This endpoint is ideal for applications requiring flexible response delivery.
            Use streaming mode for real-time interfaces and non-streaming for batch processing.
        """
        try:
            # Get project chunk IDs for filtering if project_id is provided
            chunk_ids = None
            if request.project_id:
                chunk_ids = await get_project_chunk_ids(request.project_id)
                if chunk_ids is not None and len(chunk_ids) == 0:
                    # Project has no documents yet - return error as stream
                    async def empty_project_generator():
                        yield f"{json.dumps({'response': '该项目暂无文档，无法进行知识检索。请先上传文档。'})}\n"

                    return StreamingResponse(
                        empty_project_generator(),
                        media_type="application/x-ndjson",
                        headers={
                            "Cache-Control": "no-cache",
                            "Connection": "keep-alive",
                            "Content-Type": "application/x-ndjson",
                        },
                    )

            # Use the stream parameter from the request, defaulting to True if not specified
            stream_mode = request.stream if request.stream is not None else True
            param = request.to_query_params(stream_mode, chunk_ids=chunk_ids)

            # Unified approach: always use aquery_llm for all cases
            result = await rag.aquery_llm(request.query, param=param)
            data = result.get("data", {})
            chunks = data.get("chunks", [])

            logger.info(
                f"[/query/stream] Received {len(chunks)} chunks from query result"
            )

            multimodal_results = await _collect_multimodal_results(
                data.get("entities", []), chunks, asset_storage,
            )

            logger.info(
                f"[/query/stream] Built {len(multimodal_results) if multimodal_results else 0} multimodal results"
            )

            async def stream_generator():
                # Extract references and LLM response from unified result
                references = data.get("references", [])
                llm_response = result.get("llm_response", {})

                # Enrich references with chunk content if requested
                if request.include_references and request.include_chunk_content:
                    data_payload = result.get("data", {})
                    chunks = data_payload.get("chunks", [])
                    # Create a mapping from reference_id to chunk content
                    ref_id_to_content = {}
                    for chunk in chunks:
                        ref_id = chunk.get("reference_id", "")
                        content = chunk.get("content", "")
                        if ref_id and content:
                            # Collect chunk content
                            ref_id_to_content.setdefault(ref_id, []).append(content)

                    # Add content to references
                    enriched_references = []
                    for ref in references:
                        ref_copy = ref.copy()
                        ref_id = ref.get("reference_id", "")
                        if ref_id in ref_id_to_content:
                            # Keep content as a list of chunks (one file may have multiple chunks)
                            ref_copy["content"] = ref_id_to_content[ref_id]
                        enriched_references.append(ref_copy)
                    references = enriched_references

                if llm_response.get("is_streaming"):
                    # Streaming mode: send references/multimodal first, then stream response chunks
                    first_chunk = {}
                    if request.include_references:
                        first_chunk["references"] = references
                    if multimodal_results:
                        first_chunk["multimodal_results"] = [
                            item.model_dump() if isinstance(item, BaseModel) else item
                            for item in multimodal_results
                        ]
                    if first_chunk:
                        yield f"{json.dumps(first_chunk)}\n"

                    response_stream = llm_response.get("response_iterator")
                    if response_stream:
                        try:
                            async for chunk in response_stream:
                                if chunk:  # Only send non-empty content
                                    yield f"{json.dumps({'response': chunk})}\n"
                        except Exception as e:
                            logger.error(f"Streaming error: {str(e)}")
                            yield f"{json.dumps({'error': str(e)})}\n"
                else:
                    # Non-streaming mode: send complete response in one message
                    response_content = llm_response.get("content", "")
                    if not response_content:
                        response_content = "No relevant context found for the query."

                    # Create complete response object
                    complete_response = {"response": response_content}
                    if request.include_references:
                        complete_response["references"] = references
                    if multimodal_results:
                        complete_response["multimodal_results"] = [
                            item.model_dump() if isinstance(item, BaseModel) else item
                            for item in multimodal_results
                        ]

                    yield f"{json.dumps(complete_response)}\n"

            return StreamingResponse(
                stream_generator(),
                media_type="application/x-ndjson",
                headers={
                    "Cache-Control": "no-cache",
                    "Connection": "keep-alive",
                    "Content-Type": "application/x-ndjson",
                    "X-Accel-Buffering": "no",  # Ensure proper handling of streaming response when proxied by Nginx
                },
            )
        except HTTPException:
            raise
        except Exception as e:
            logger.error(f"Error processing streaming query: {str(e)}", exc_info=True)
            raise HTTPException(status_code=500, detail=str(e))

    @routes.post(
        "/query/data",
        response_model=QueryDataResponse,
        dependencies=[Depends(combined_auth)],
        responses={
            200: {
                "description": "Successful data retrieval response with structured RAG data",
                "content": {
                    "application/json": {
                        "schema": {
                            "type": "object",
                            "properties": {
                                "status": {
                                    "type": "string",
                                    "enum": ["success", "failure"],
                                    "description": "Query execution status",
                                },
                                "message": {
                                    "type": "string",
                                    "description": "Status message describing the result",
                                },
                                "data": {
                                    "type": "object",
                                    "properties": {
                                        "entities": {
                                            "type": "array",
                                            "items": {
                                                "type": "object",
                                                "properties": {
                                                    "entity_name": {"type": "string"},
                                                    "entity_type": {"type": "string"},
                                                    "description": {"type": "string"},
                                                    "source_id": {"type": "string"},
                                                    "file_path": {"type": "string"},
                                                    "reference_id": {"type": "string"},
                                                },
                                            },
                                            "description": "Retrieved entities from knowledge graph",
                                        },
                                        "relationships": {
                                            "type": "array",
                                            "items": {
                                                "type": "object",
                                                "properties": {
                                                    "src_id": {"type": "string"},
                                                    "tgt_id": {"type": "string"},
                                                    "description": {"type": "string"},
                                                    "keywords": {"type": "string"},
                                                    "weight": {"type": "number"},
                                                    "source_id": {"type": "string"},
                                                    "file_path": {"type": "string"},
                                                    "reference_id": {"type": "string"},
                                                },
                                            },
                                            "description": "Retrieved relationships from knowledge graph",
                                        },
                                        "chunks": {
                                            "type": "array",
                                            "items": {
                                                "type": "object",
                                                "properties": {
                                                    "content": {"type": "string"},
                                                    "file_path": {"type": "string"},
                                                    "chunk_id": {"type": "string"},
                                                    "reference_id": {"type": "string"},
                                                },
                                            },
                                            "description": "Retrieved text chunks from vector database",
                                        },
                                        "references": {
                                            "type": "array",
                                            "items": {
                                                "type": "object",
                                                "properties": {
                                                    "reference_id": {"type": "string"},
                                                    "file_path": {"type": "string"},
                                                },
                                            },
                                            "description": "Reference list for citation purposes",
                                        },
                                    },
                                    "description": "Structured retrieval data containing entities, relationships, chunks, and references",
                                },
                                "metadata": {
                                    "type": "object",
                                    "properties": {
                                        "query_mode": {"type": "string"},
                                        "keywords": {
                                            "type": "object",
                                            "properties": {
                                                "high_level": {
                                                    "type": "array",
                                                    "items": {"type": "string"},
                                                },
                                                "low_level": {
                                                    "type": "array",
                                                    "items": {"type": "string"},
                                                },
                                            },
                                        },
                                        "processing_info": {
                                            "type": "object",
                                            "properties": {
                                                "total_entities_found": {
                                                    "type": "integer"
                                                },
                                                "total_relations_found": {
                                                    "type": "integer"
                                                },
                                                "entities_after_truncation": {
                                                    "type": "integer"
                                                },
                                                "relations_after_truncation": {
                                                    "type": "integer"
                                                },
                                                "final_chunks_count": {
                                                    "type": "integer"
                                                },
                                            },
                                        },
                                    },
                                    "description": "Query metadata including mode, keywords, and processing information",
                                },
                            },
                            "required": ["status", "message", "data", "metadata"],
                        },
                        "examples": {
                            "successful_local_mode": {
                                "summary": "Local mode data retrieval",
                                "description": "Example of structured data from local mode query focusing on specific entities",
                                "value": {
                                    "status": "success",
                                    "message": "Query executed successfully",
                                    "data": {
                                        "entities": [
                                            {
                                                "entity_name": "Neural Networks",
                                                "entity_type": "CONCEPT",
                                                "description": "Computational models inspired by biological neural networks",
                                                "source_id": "chunk-123",
                                                "file_path": "/documents/ai_basics.pdf",
                                                "reference_id": "1",
                                            }
                                        ],
                                        "relationships": [
                                            {
                                                "src_id": "Neural Networks",
                                                "tgt_id": "Machine Learning",
                                                "description": "Neural networks are a subset of machine learning algorithms",
                                                "keywords": "subset, algorithm, learning",
                                                "weight": 0.85,
                                                "source_id": "chunk-123",
                                                "file_path": "/documents/ai_basics.pdf",
                                                "reference_id": "1",
                                            }
                                        ],
                                        "chunks": [
                                            {
                                                "content": "Neural networks are computational models that mimic the way biological neural networks work...",
                                                "file_path": "/documents/ai_basics.pdf",
                                                "chunk_id": "chunk-123",
                                                "reference_id": "1",
                                            }
                                        ],
                                        "references": [
                                            {
                                                "reference_id": "1",
                                                "file_path": "/documents/ai_basics.pdf",
                                            }
                                        ],
                                    },
                                    "metadata": {
                                        "query_mode": "local",
                                        "keywords": {
                                            "high_level": ["neural", "networks"],
                                            "low_level": [
                                                "computation",
                                                "model",
                                                "algorithm",
                                            ],
                                        },
                                        "processing_info": {
                                            "total_entities_found": 5,
                                            "total_relations_found": 3,
                                            "entities_after_truncation": 1,
                                            "relations_after_truncation": 1,
                                            "final_chunks_count": 1,
                                        },
                                    },
                                },
                            },
                            "global_mode": {
                                "summary": "Global mode data retrieval",
                                "description": "Example of structured data from global mode query analyzing broader patterns",
                                "value": {
                                    "status": "success",
                                    "message": "Query executed successfully",
                                    "data": {
                                        "entities": [],
                                        "relationships": [
                                            {
                                                "src_id": "Artificial Intelligence",
                                                "tgt_id": "Machine Learning",
                                                "description": "AI encompasses machine learning as a core component",
                                                "keywords": "encompasses, component, field",
                                                "weight": 0.92,
                                                "source_id": "chunk-456",
                                                "file_path": "/documents/ai_overview.pdf",
                                                "reference_id": "2",
                                            }
                                        ],
                                        "chunks": [],
                                        "references": [
                                            {
                                                "reference_id": "2",
                                                "file_path": "/documents/ai_overview.pdf",
                                            }
                                        ],
                                    },
                                    "metadata": {
                                        "query_mode": "global",
                                        "keywords": {
                                            "high_level": [
                                                "artificial",
                                                "intelligence",
                                                "overview",
                                            ],
                                            "low_level": [],
                                        },
                                    },
                                },
                            },
                            "naive_mode": {
                                "summary": "Naive mode data retrieval",
                                "description": "Example of structured data from naive mode using only vector search",
                                "value": {
                                    "status": "success",
                                    "message": "Query executed successfully",
                                    "data": {
                                        "entities": [],
                                        "relationships": [],
                                        "chunks": [
                                            {
                                                "content": "Deep learning is a subset of machine learning that uses neural networks with multiple layers...",
                                                "file_path": "/documents/deep_learning.pdf",
                                                "chunk_id": "chunk-789",
                                                "reference_id": "3",
                                            }
                                        ],
                                        "references": [
                                            {
                                                "reference_id": "3",
                                                "file_path": "/documents/deep_learning.pdf",
                                            }
                                        ],
                                    },
                                    "metadata": {
                                        "query_mode": "naive",
                                        "keywords": {"high_level": [], "low_level": []},
                                    },
                                },
                            },
                        },
                    }
                },
            },
            400: {
                "description": "Bad Request - Invalid input parameters",
                "content": {
                    "application/json": {
                        "schema": {
                            "type": "object",
                            "properties": {"detail": {"type": "string"}},
                        },
                        "example": {
                            "detail": "Query text must be at least 3 characters long"
                        },
                    }
                },
            },
            500: {
                "description": "Internal Server Error - Data retrieval failed",
                "content": {
                    "application/json": {
                        "schema": {
                            "type": "object",
                            "properties": {"detail": {"type": "string"}},
                        },
                        "example": {
                            "detail": "Failed to retrieve data: Knowledge graph unavailable"
                        },
                    }
                },
            },
        },
    )
    async def query_data(request: QueryRequest):
        """
        Advanced data retrieval endpoint for structured RAG analysis.

        This endpoint provides raw retrieval results without LLM generation, perfect for:
        - **Data Analysis**: Examine what information would be used for RAG
        - **System Integration**: Get structured data for custom processing
        - **Debugging**: Understand retrieval behavior and quality
        - **Research**: Analyze knowledge graph structure and relationships

        **Key Features:**
        - No LLM generation - pure data retrieval
        - Complete structured output with entities, relationships, and chunks
        - Always includes references for citation
        - Detailed metadata about processing and keywords
        - Compatible with all query modes and parameters

        **Query Mode Behaviors:**
        - **local**: Returns entities and their direct relationships + related chunks
        - **global**: Returns relationship patterns across the knowledge graph
        - **hybrid**: Combines local and global retrieval strategies
        - **naive**: Returns only vector-retrieved text chunks (no knowledge graph)
        - **mix**: Integrates knowledge graph data with vector-retrieved chunks
        - **bypass**: Returns empty data arrays (used for direct LLM queries)

        **Data Structure:**
        - **entities**: Knowledge graph entities with descriptions and metadata
        - **relationships**: Connections between entities with weights and descriptions
        - **chunks**: Text segments from documents with source information
        - **references**: Citation information mapping reference IDs to file paths
        - **metadata**: Processing information, keywords, and query statistics

        **Usage Examples:**

        Analyze entity relationships:
        ```json
        {
            "query": "machine learning algorithms",
            "mode": "local",
            "top_k": 10
        }
        ```

        Explore global patterns:
        ```json
        {
            "query": "artificial intelligence trends",
            "mode": "global",
            "max_relation_tokens": 2000
        }
        ```

        Vector similarity search:
        ```json
        {
            "query": "neural network architectures",
            "mode": "naive",
            "chunk_top_k": 5
        }
        ```

        Bypass initial LLM call by providing high-level and low-level keywords:
        ```json
        {
            "query": "What is Retrieval-Augmented-Generation?",
            "hl_keywords": ["machine learning", "information retrieval", "natural language processing"],
            "ll_keywords": ["retrieval augmented generation", "RAG", "knowledge base"],
            "mode": "mix"
        }
        ```

        **Response Analysis:**
        - **Empty arrays**: Normal for certain modes (e.g., naive mode has no entities/relationships)
        - **Processing info**: Shows retrieval statistics and token usage
        - **Keywords**: High-level and low-level keywords extracted from query
        - **Reference mapping**: Links all data back to source documents

        Args:
            request (QueryRequest): The request object containing query parameters:
                - **query**: The search query to analyze (min 3 characters)
                - **mode**: Retrieval strategy affecting data types returned
                - **top_k**: Number of top entities/relationships to retrieve
                - **chunk_top_k**: Number of text chunks to retrieve
                - **max_entity_tokens**: Token limit for entity context
                - **max_relation_tokens**: Token limit for relationship context
                - **max_total_tokens**: Overall token budget for retrieval

        Returns:
            QueryDataResponse: Structured JSON response containing:
                - **status**: "success" or "failure"
                - **message**: Human-readable status description
                - **data**: Complete retrieval results with entities, relationships, chunks, references
                - **metadata**: Query processing information and statistics

        Raises:
            HTTPException:
                - 400: Invalid input parameters (e.g., query too short, invalid mode)
                - 500: Internal processing error (e.g., knowledge graph unavailable)

        Note:
            This endpoint always includes references regardless of the include_references parameter,
            as structured data analysis typically requires source attribution.
        """
        try:
            # Get project chunk IDs for filtering if project_id is provided
            chunk_ids = None
            if request.project_id:
                chunk_ids = await get_project_chunk_ids(request.project_id)
                if chunk_ids is not None and len(chunk_ids) == 0:
                    # Project has no documents yet
                    return QueryDataResponse(
                        status="success",
                        message="Project has no documents",
                        data={
                            "entities": [],
                            "relationships": [],
                            "chunks": [],
                            "references": [],
                        },
                        metadata={
                            "query_mode": request.mode,
                            "project_id": request.project_id,
                        },
                    )

            param = request.to_query_params(
                False, chunk_ids=chunk_ids
            )  # No streaming for data endpoint
            response = await rag.aquery_data(request.query, param=param)

            # aquery_data returns the new format with status, message, data, and metadata
            if isinstance(response, dict):
                return QueryDataResponse(**response)
            else:
                # Handle unexpected response format
                return QueryDataResponse(
                    status="failure",
                    message="Invalid response type",
                    data={},
                )
        except HTTPException:
            raise
        except Exception as e:
            logger.error(f"Error processing data query: {str(e)}", exc_info=True)
            raise HTTPException(status_code=500, detail=str(e))

    return routes
