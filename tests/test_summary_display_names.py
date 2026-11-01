from unittest.mock import AsyncMock

import pytest

from lightrag import operate


@pytest.mark.asyncio
async def test_single_description_removes_internal_scope_without_llm():
    scoped = "project:" + "a" * 32 + ":"
    descriptions = [f"{scoped}圆形头光是光环。"]
    result, used_llm = await operate._handle_entity_relation_summary(
        "Entity", scoped + "圆形头光", descriptions, "<SEP>", {}
    )
    assert result == "圆形头光是光环。"
    assert used_llm is False
    assert descriptions == [f"{scoped}圆形头光是光环。"]


@pytest.mark.asyncio
async def test_duplicate_descriptions_collapse_after_removing_scope():
    scoped = "project:" + "a" * 32 + ":"
    result, used_llm = await operate._handle_entity_relation_summary(
        "Entity", scoped + "洞窟",
        [f"{scoped}洞窟包含壁画。", "洞窟包含壁画。"], "<SEP>", {},
    )
    assert result == "洞窟包含壁画。"
    assert used_llm is False


@pytest.mark.asyncio
async def test_summary_prompt_and_output_use_readable_names(monkeypatch):
    scoped = "project:" + "a" * 32 + ":"
    llm = AsyncMock(return_value=(f"{scoped}洞窟承载壁画与造像。", None))
    monkeypatch.setattr(operate, "use_llm_func_with_cache", llm)

    class Tokenizer:
        def encode(self, text):
            return list(text)

    config = {
        "llm_model_func": AsyncMock(),
        "addon_params": {"language": "Chinese"},
        "summary_length_recommended": 100,
        "summary_context_size": 12000,
        "summary_max_tokens": 1200,
        "force_llm_summary_on_merge": 2,
        "tokenizer": Tokenizer(),
    }
    result, used_llm = await operate._handle_entity_relation_summary(
        "Relationship", (scoped + "洞窟", scoped + "壁画"),
        [f"{scoped}洞窟承载壁画。", "洞窟包含造像。"], "<SEP>", config,
    )
    assert used_llm is True
    assert result == "洞窟承载壁画与造像。"
    prompt = llm.call_args.args[0]
    assert "project:" not in prompt
    assert "洞窟" in prompt and "壁画" in prompt
