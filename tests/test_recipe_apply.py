"""Tests for ctxpress/recipe/apply.py — pure-function recipe apply."""

from __future__ import annotations

import json

import pytest

from ctxpress.blocks.grouper import group_atoms
from ctxpress.blocks.model import AtomKind
from ctxpress.observe.tokens import EstimateCounter
from ctxpress.recipe.apply import (
    ApplyResult,
    RecipeApplyError,
    _replacement_text,
    apply_recipe,
    validate_operations,
)
from ctxpress.recipe.model import AtomId, Level


def _resolve(payload: dict, path: str):
    parts = path.strip("/").split("/")
    cur = payload
    for p in parts:
        cur = cur[int(p)] if p.isdigit() else cur[p]
    return cur


@pytest.fixture
def counter() -> EstimateCounter:
    return EstimateCounter()


def _anthropic_body_with_history() -> dict:
    return {
        "model": "claude-sonnet-4-20250514",
        "max_tokens": 1024,
        "system": "You are helpful.",
        "tools": [{"name": "Bash", "input_schema": {"type": "object"}}],
        "messages": [
            {"role": "user", "content": "first question"},
            {"role": "assistant", "content": "first answer"},
            {"role": "user", "content": "second question"},
            {"role": "assistant", "content": "second answer"},
            {"role": "user", "content": "current request"},
        ],
    }


def _anthropic_body_with_tool_cluster() -> dict:
    messages = [{"role": "user", "content": "start"}]
    for i in range(4):
        tu_id = f"tu_{i}"
        messages.append(
            {
                "role": "assistant",
                "content": [
                    {
                        "type": "tool_use",
                        "id": tu_id,
                        "name": "Read",
                        "input": {"path": f"/src/file{i}.py"},
                    }
                ],
            }
        )
        messages.append(
            {
                "role": "user",
                "content": [
                    {"type": "tool_result", "tool_use_id": tu_id, "content": f"content of file{i}"}
                ],
            }
        )
    messages.append({"role": "user", "content": "current request"})
    return {
        "model": "claude-sonnet-4-20250514",
        "max_tokens": 1024,
        "system": "You are helpful.",
        "messages": messages,
    }


def _openai_body_with_history() -> dict:
    return {
        "model": "gpt-4o-mini",
        "tools": [{"type": "function", "function": {"name": "Bash", "parameters": {}}}],
        "messages": [
            {"role": "system", "content": "You are helpful."},
            {"role": "user", "content": "first question"},
            {"role": "assistant", "content": "first answer"},
            {"role": "user", "content": "second question"},
            {"role": "assistant", "content": "second answer"},
            {"role": "user", "content": "current request"},
        ],
    }


def _openai_body_with_tool_calls() -> dict:
    return {
        "model": "gpt-4o-mini",
        "messages": [
            {"role": "user", "content": "run it"},
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {
                            "name": "read_file",
                            "arguments": '{"path": "/src/main.py"}',
                        },
                    },
                ],
            },
            {"role": "tool", "tool_call_id": "call_1", "content": "file content here"},
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call_2",
                        "type": "function",
                        "function": {
                            "name": "read_file",
                            "arguments": '{"path": "/src/util.py"}',
                        },
                    },
                ],
            },
            {"role": "tool", "tool_call_id": "call_2", "content": "utility file content"},
            {"role": "user", "content": "done"},
        ],
    }


class TestPayloadNotMutated:
    def test_anthropic_deep_copy(self, counter):
        body = _anthropic_body_with_history()
        original = json.dumps(body, sort_keys=True)
        atoms = group_atoms(body, "anthropic", "req1", "sess1", counter)
        unprotected = [a for a in atoms if not a.protected]
        assert len(unprotected) >= 1
        levels = {unprotected[0].atom_id: Level.L4_STUB}
        apply_recipe(body, "anthropic", atoms, levels, set(), counter)
        assert json.dumps(body, sort_keys=True) == original

    def test_openai_deep_copy(self, counter):
        body = _openai_body_with_history()
        original = json.dumps(body, sort_keys=True)
        atoms = group_atoms(body, "openai-chat", "req1", "sess1", counter)
        unprotected = [a for a in atoms if not a.protected]
        assert len(unprotected) >= 1
        levels = {unprotected[0].atom_id: Level.L4_STUB}
        apply_recipe(body, "openai-chat", atoms, levels, set(), counter)
        assert json.dumps(body, sort_keys=True) == original


class TestProtectedAtom:
    def test_protected_atom_rejected(self, counter):
        body = _anthropic_body_with_history()
        atoms = group_atoms(body, "anthropic", "req1", "sess1", counter)
        protected = [a for a in atoms if a.protected]
        assert len(protected) >= 1
        for pa in protected:
            with pytest.raises(RecipeApplyError) as exc_info:
                apply_recipe(
                    body,
                    "anthropic",
                    atoms,
                    {pa.atom_id: Level.L4_STUB},
                    set(),
                    counter,
                )
            assert exc_info.value.code == "protected_atom"


class TestL2Summary:
    def test_l2_missing_summary_rejected(self, counter):
        body = _anthropic_body_with_history()
        atoms = group_atoms(body, "anthropic", "req1", "sess1", counter)
        unprotected = [a for a in atoms if not a.protected]
        assert len(unprotected) >= 1
        with pytest.raises(RecipeApplyError) as exc_info:
            apply_recipe(
                body,
                "anthropic",
                atoms,
                {unprotected[0].atom_id: Level.L2_SUMMARY},
                set(),
                counter,
            )
        assert exc_info.value.code == "missing_summary"

    def test_anthropic_text_l2_summary(self, counter):
        body = _anthropic_body_with_history()
        atoms = group_atoms(body, "anthropic", "req1", "sess1", counter)
        target_atom = [a for a in atoms if not a.protected and a.kind == AtomKind.ASSISTANT_MSG][0]
        result = apply_recipe(
            body,
            "anthropic",
            atoms,
            {target_atom.atom_id: Level.L2_SUMMARY},
            set(),
            counter,
            {target_atom.atom_id: "A concise cached summary."},
        )
        target = _resolve(result.rewritten, target_atom.json_paths[0])
        content = target.get("content", "")
        assert "[ctxpress summary:" in content
        assert "A concise cached summary." in content
        assert target_atom.atom_id in result.changed_atoms

    def test_openai_text_l2_summary(self, counter):
        body = _openai_body_with_history()
        atoms = group_atoms(body, "openai-chat", "req1", "sess1", counter)
        target_atom = [a for a in atoms if not a.protected and a.kind == AtomKind.ASSISTANT_MSG][0]
        result = apply_recipe(
            body,
            "openai-chat",
            atoms,
            {target_atom.atom_id: Level.L2_SUMMARY},
            set(),
            counter,
            {target_atom.atom_id: "OpenAI cached summary."},
        )
        target = _resolve(result.rewritten, target_atom.json_paths[0])
        assert "[ctxpress summary:" in target.get("content", "")
        assert "OpenAI cached summary." in target.get("content", "")

    def test_tool_call_l2_metadata_includes_summary(self, counter):
        body = _openai_body_with_tool_calls()
        atoms = group_atoms(body, "openai-chat", "req1", "sess1", counter)
        cluster = [
            a for a in atoms if a.kind in (AtomKind.FILE_READ_CLUSTER, AtomKind.TOOL_USE_CLUSTER)
        ][0]
        result = apply_recipe(
            body,
            "openai-chat",
            atoms,
            {cluster.atom_id: Level.L2_SUMMARY},
            set(),
            counter,
            {cluster.atom_id: "Read src/main.py and src/util.py."},
        )
        for jp in cluster.json_paths:
            target = _resolve(result.rewritten, jp)
            if target.get("role") == "assistant" and isinstance(target.get("tool_calls"), list):
                args_obj = json.loads(target["tool_calls"][0]["function"]["arguments"])
                assert args_obj["summary"] == "Read src/main.py and src/util.py."


class TestUnknownAtom:
    def test_unknown_atom_rejected(self, counter):
        body = _anthropic_body_with_history()
        atoms = group_atoms(body, "anthropic", "req1", "sess1", counter)
        with pytest.raises(RecipeApplyError) as exc_info:
            apply_recipe(
                body,
                "anthropic",
                atoms,
                {AtomId("atom:fake123"): Level.L4_STUB},
                set(),
                counter,
            )
        assert exc_info.value.code == "unknown_atom"


class TestL4Stub:
    def test_anthropic_text_l4(self, counter):
        body = _anthropic_body_with_history()
        atoms = group_atoms(body, "anthropic", "req1", "sess1", counter)
        unprotected = [a for a in atoms if not a.protected and a.kind == AtomKind.ASSISTANT_MSG]
        assert len(unprotected) >= 1
        result = apply_recipe(
            body, "anthropic", atoms, {unprotected[0].atom_id: Level.L4_STUB}, set(), counter
        )
        assert isinstance(result, ApplyResult)
        assert unprotected[0].atom_id in result.changed_atoms
        assert result.estimated_tokens_saved != 0 or len(unprotected[0].summary_l1) <= 12
        target = _resolve(result.rewritten, unprotected[0].json_paths[0])
        assert "[ctxpress stub:" in target.get("content", "") or (
            isinstance(target.get("content"), list)
            and any("[ctxpress stub:" in str(b) for b in target["content"])
        )

    def test_openai_text_l4(self, counter):
        body = _openai_body_with_history()
        atoms = group_atoms(body, "openai-chat", "req1", "sess1", counter)
        unprotected = [a for a in atoms if not a.protected and a.kind == AtomKind.ASSISTANT_MSG]
        assert len(unprotected) >= 1
        result = apply_recipe(
            body, "openai-chat", atoms, {unprotected[0].atom_id: Level.L4_STUB}, set(), counter
        )
        assert unprotected[0].atom_id in result.changed_atoms
        target = _resolve(result.rewritten, unprotected[0].json_paths[0])
        assert "[ctxpress stub:" in target.get("content", "")

    def test_openai_user_text_parts_l4(self, counter):
        body = _openai_body_with_history()
        body["messages"][1]["content"] = [{"type": "text", "text": "first question"}]
        atoms = group_atoms(body, "openai-chat", "req1", "sess1", counter)
        user_atoms = [a for a in atoms if not a.protected and a.kind == AtomKind.USER_MSG]
        target_atom = user_atoms[0]

        result = apply_recipe(
            body, "openai-chat", atoms, {target_atom.atom_id: Level.L4_STUB}, set(), counter
        )

        target = _resolve(result.rewritten, target_atom.json_paths[0])
        content = target.get("content")
        assert isinstance(content, list)
        assert content == [{"type": "text", "text": _replacement_text(target_atom, Level.L4_STUB)}]

    def test_openai_user_input_text_parts_l1(self, counter):
        body = _openai_body_with_history()
        body["messages"][1]["content"] = [{"type": "input_text", "text": "first question"}]
        atoms = group_atoms(body, "openai-chat", "req1", "sess1", counter)
        user_atoms = [a for a in atoms if not a.protected and a.kind == AtomKind.USER_MSG]
        target_atom = user_atoms[0]

        result = apply_recipe(
            body, "openai-chat", atoms, {target_atom.atom_id: Level.L1_PREVIEW}, set(), counter
        )

        target = _resolve(result.rewritten, target_atom.json_paths[0])
        content = target.get("content")
        assert isinstance(content, list)
        assert content[0]["type"] == "input_text"
        assert "[ctxpress preview:" in content[0]["text"]

    def test_openai_user_mixed_content_parts_rejected(self, counter):
        body = _openai_body_with_history()
        body["messages"][1]["content"] = [
            {"type": "text", "text": "first question"},
            {"type": "image_url", "image_url": {"url": "data:image/png;base64,abc"}},
        ]
        atoms = group_atoms(body, "openai-chat", "req1", "sess1", counter)
        user_atoms = [a for a in atoms if not a.protected and a.kind == AtomKind.USER_MSG]
        target_atom = user_atoms[0]

        with pytest.raises(RecipeApplyError) as exc_info:
            apply_recipe(
                body,
                "openai-chat",
                atoms,
                {target_atom.atom_id: Level.L4_STUB},
                set(),
                counter,
            )

        assert exc_info.value.code == "schema_uncertain"


class TestL1Preview:
    def test_l1_preview_text(self, counter):
        body = _anthropic_body_with_history()
        atoms = group_atoms(body, "anthropic", "req1", "sess1", counter)
        unprotected = [a for a in atoms if not a.protected and a.kind == AtomKind.ASSISTANT_MSG]
        assert len(unprotected) >= 1
        result = apply_recipe(
            body, "anthropic", atoms, {unprotected[0].atom_id: Level.L1_PREVIEW}, set(), counter
        )
        assert unprotected[0].atom_id in result.changed_atoms
        target = _resolve(result.rewritten, unprotected[0].json_paths[0])
        content = target.get("content", "")
        if isinstance(content, list):
            content = str(content)
        assert "[ctxpress preview:" in content


class TestL0Metadata:
    def test_l0_metadata_text(self, counter):
        body = _anthropic_body_with_history()
        atoms = group_atoms(body, "anthropic", "req1", "sess1", counter)
        unprotected = [a for a in atoms if not a.protected and a.kind == AtomKind.ASSISTANT_MSG]
        assert len(unprotected) >= 1
        result = apply_recipe(
            body, "anthropic", atoms, {unprotected[0].atom_id: Level.L0_METADATA}, set(), counter
        )
        target = _resolve(result.rewritten, unprotected[0].json_paths[0])
        content = target.get("content", "")
        if isinstance(content, list):
            content = str(content)
        assert "[ctxpress metadata:" in content
        assert str(unprotected[0].kind) in content


class TestAnthropicToolUse:
    def test_tool_use_retains_id_name(self, counter):
        body = _anthropic_body_with_tool_cluster()
        atoms = group_atoms(body, "anthropic", "req1", "sess1", counter)
        clusters = [
            a for a in atoms if a.kind in (AtomKind.FILE_READ_CLUSTER, AtomKind.TOOL_USE_CLUSTER)
        ]
        assert len(clusters) >= 1
        cluster = clusters[0]
        result = apply_recipe(
            body, "anthropic", atoms, {cluster.atom_id: Level.L4_STUB}, set(), counter
        )
        assert cluster.atom_id in result.changed_atoms
        for jp in cluster.json_paths:
            target = _resolve(result.rewritten, jp)
            if target.get("role") == "assistant" and isinstance(target.get("content"), list):
                for b in target["content"]:
                    if isinstance(b, dict) and b.get("type") == "tool_use":
                        assert "id" in b
                        assert "name" in b
                        assert isinstance(b.get("input"), dict)
                        assert b["input"].get("_ctxpress") is True

    def test_tool_result_retains_tool_use_id(self, counter):
        body = _anthropic_body_with_tool_cluster()
        atoms = group_atoms(body, "anthropic", "req1", "sess1", counter)
        clusters = [
            a for a in atoms if a.kind in (AtomKind.FILE_READ_CLUSTER, AtomKind.TOOL_USE_CLUSTER)
        ]
        assert len(clusters) >= 1
        cluster = clusters[0]
        result = apply_recipe(
            body, "anthropic", atoms, {cluster.atom_id: Level.L4_STUB}, set(), counter
        )
        for jp in cluster.json_paths:
            target = _resolve(result.rewritten, jp)
            if target.get("role") == "user" and isinstance(target.get("content"), list):
                for b in target["content"]:
                    if isinstance(b, dict) and b.get("type") == "tool_result":
                        assert "tool_use_id" in b
                        assert "[ctxpress stub:" in b.get("content", "")


class TestOpenAIToolCalls:
    def test_tool_calls_retain_id_name(self, counter):
        body = _openai_body_with_tool_calls()
        atoms = group_atoms(body, "openai-chat", "req1", "sess1", counter)
        clusters = [
            a for a in atoms if a.kind in (AtomKind.FILE_READ_CLUSTER, AtomKind.TOOL_USE_CLUSTER)
        ]
        assert len(clusters) >= 1
        cluster = clusters[0]
        result = apply_recipe(
            body, "openai-chat", atoms, {cluster.atom_id: Level.L4_STUB}, set(), counter
        )
        for jp in cluster.json_paths:
            target = _resolve(result.rewritten, jp)
            if target.get("role") == "assistant" and isinstance(target.get("tool_calls"), list):
                for tc in target["tool_calls"]:
                    assert "id" in tc
                    assert tc.get("type") == "function"
                    fn = tc.get("function", {})
                    assert "name" in fn
                    args_obj = json.loads(fn["arguments"])
                    assert args_obj.get("_ctxpress") is True
            if target.get("role") == "tool":
                assert "[ctxpress stub:" in target.get("content", "")

    def test_tool_call_content_none_preserved(self, counter):
        body = _openai_body_with_tool_calls()
        atoms = group_atoms(body, "openai-chat", "req1", "sess1", counter)
        clusters = [
            a for a in atoms if a.kind in (AtomKind.FILE_READ_CLUSTER, AtomKind.TOOL_USE_CLUSTER)
        ]
        assert len(clusters) >= 1
        cluster = clusters[0]
        result = apply_recipe(
            body, "openai-chat", atoms, {cluster.atom_id: Level.L4_STUB}, set(), counter
        )
        for jp in cluster.json_paths:
            target = _resolve(result.rewritten, jp)
            if target.get("role") == "assistant" and isinstance(target.get("tool_calls"), list):
                assert target.get("content") is None or isinstance(target.get("content"), str)


class TestPinnedAtoms:
    def test_pinned_atom_forces_l3(self, counter):
        body = _anthropic_body_with_history()
        atoms = group_atoms(body, "anthropic", "req1", "sess1", counter)
        unprotected = [a for a in atoms if not a.protected and a.kind == AtomKind.ASSISTANT_MSG]
        assert len(unprotected) >= 1
        target_atom = unprotected[0]
        result = apply_recipe(
            body,
            "anthropic",
            atoms,
            {target_atom.atom_id: Level.L4_STUB},
            {target_atom.atom_id},
            counter,
        )
        assert target_atom.atom_id not in result.changed_atoms
        assert result.estimated_tokens_saved == 0
        diff = [d for d in result.per_atom_diff if d.atom_id == target_atom.atom_id][0]
        assert diff.changed is False
        assert diff.level == Level.L3_FULL


class TestMultipleAtoms:
    def test_all_unprotected_stub(self, counter):
        body = _anthropic_body_with_history()
        atoms = group_atoms(body, "anthropic", "req1", "sess1", counter)
        unprotected = [a for a in atoms if not a.protected]
        levels = {a.atom_id: Level.L4_STUB for a in unprotected}
        result = apply_recipe(body, "anthropic", atoms, levels, set(), counter)
        assert len(result.changed_atoms) == len(unprotected)
        assert all(d.changed for d in result.per_atom_diff if d.atom_id in levels)


class TestValidateOperations:
    def test_empty_operations_ok(self):
        effective = validate_operations([], {})
        assert effective == {}

    def test_set_level_ok(self):
        effective = validate_operations(
            [{"op": "SET_LEVEL", "atom_id": "atom:abc", "args": {"level": "L4_STUB"}}],
            {},
        )
        assert effective[AtomId("atom:abc")] == Level.L4_STUB

    def test_set_level_matches_block_levels(self):
        effective = validate_operations(
            [{"op": "SET_LEVEL", "atom_id": "atom:abc", "args": {"level": "L4_STUB"}}],
            {AtomId("atom:abc"): Level.L4_STUB},
        )
        assert effective[AtomId("atom:abc")] == Level.L4_STUB

    def test_set_level_conflict(self):
        with pytest.raises(RecipeApplyError) as exc_info:
            validate_operations(
                [{"op": "SET_LEVEL", "atom_id": "atom:abc", "args": {"level": "L4_STUB"}}],
                {AtomId("atom:abc"): Level.L0_METADATA},
            )
        assert exc_info.value.code == "operation_conflict"

    def test_reorder_rejected(self):
        with pytest.raises(RecipeApplyError) as exc_info:
            validate_operations(
                [{"op": "REORDER", "atom_id": "atom:abc", "args": {"after": "atom:def"}}],
                {},
            )
        assert exc_info.value.code == "unsupported_operation"

    def test_drop_rejected(self):
        with pytest.raises(RecipeApplyError) as exc_info:
            validate_operations(
                [{"op": "DROP", "atom_id": "atom:abc", "args": {}}],
                {},
            )
        assert exc_info.value.code == "unsupported_operation"

    def test_invalid_level_rejected(self):
        with pytest.raises(RecipeApplyError) as exc_info:
            validate_operations(
                [{"op": "SET_LEVEL", "atom_id": "atom:abc", "args": {"level": "INVALID"}}],
                {},
            )
        assert exc_info.value.code == "invalid_recipe"


class TestL3Identity:
    def test_default_l3_no_change(self, counter):
        body = _anthropic_body_with_history()
        atoms = group_atoms(body, "anthropic", "req1", "sess1", counter)
        result = apply_recipe(body, "anthropic", atoms, {}, set(), counter)
        assert result.changed_atoms == []
        assert result.estimated_tokens_saved == 0
        assert json.dumps(result.rewritten, sort_keys=True) == json.dumps(body, sort_keys=True)


class TestReplacementTextFormat:
    def test_stub_format(self, counter):
        body = _anthropic_body_with_history()
        atoms = group_atoms(body, "anthropic", "req1", "sess1", counter)
        unprotected = [a for a in atoms if not a.protected][:1]
        assert len(unprotected) == 1
        text = _replacement_text(unprotected[0], Level.L4_STUB)
        assert text.startswith("[ctxpress stub:")
        assert "atom=" in text
        assert "tokens=" in text
        assert "hash=" in text

    def test_preview_format(self, counter):
        body = _anthropic_body_with_history()
        atoms = group_atoms(body, "anthropic", "req1", "sess1", counter)
        unprotected = [a for a in atoms if not a.protected][:1]
        text = _replacement_text(unprotected[0], Level.L1_PREVIEW)
        assert text.startswith("[ctxpress preview:")
        assert "\n" in text

    def test_metadata_format(self, counter):
        body = _anthropic_body_with_history()
        atoms = group_atoms(body, "anthropic", "req1", "sess1", counter)
        unprotected = [a for a in atoms if not a.protected][:1]
        text = _replacement_text(unprotected[0], Level.L0_METADATA)
        assert text.startswith("[ctxpress metadata:")
        assert "kind=" in text

    def test_l0_and_l4_contracts_are_structured_non_llm_replacements(self, counter):
        body = _anthropic_body_with_history()
        atoms = group_atoms(body, "anthropic", "req1", "sess1", counter)
        atom = [a for a in atoms if not a.protected][0]

        metadata = _replacement_text(atom, Level.L0_METADATA)
        stub = _replacement_text(atom, Level.L4_STUB)

        assert metadata == (
            f"[ctxpress metadata: atom={atom.atom_id}, kind={atom.kind}, "
            f"tokens={atom.tokens}, hash={atom.content_hash}]"
        )
        assert (
            stub
            == f"[ctxpress stub: atom={atom.atom_id}, tokens={atom.tokens}, hash={atom.content_hash}]"
        )
        assert atom.summary_l1 not in metadata
        assert atom.summary_l1 not in stub
        assert "\n" not in metadata
        assert "\n" not in stub


class TestClusterTokenAccounting:
    def test_multi_path_cluster_rewritten_tokens_not_undercounted(self, counter):
        body = _anthropic_body_with_tool_cluster()
        atoms = group_atoms(body, "anthropic", "req1", "sess1", counter)
        clusters = [
            a for a in atoms if a.kind in (AtomKind.FILE_READ_CLUSTER, AtomKind.TOOL_USE_CLUSTER)
        ]
        assert len(clusters) >= 1
        cluster = clusters[0]
        assert len(cluster.json_paths) >= 3, (
            f"expected >=3 json_paths, got {len(cluster.json_paths)}"
        )

        result = apply_recipe(
            body, "anthropic", atoms, {cluster.atom_id: Level.L4_STUB}, set(), counter
        )
        diff = [d for d in result.per_atom_diff if d.atom_id == cluster.atom_id][0]
        assert diff.changed is True
        single_repl = _replacement_text(cluster, Level.L4_STUB)
        single_count = counter.count_text(single_repl)
        assert diff.rewritten_tokens == single_count * len(cluster.json_paths)
        assert diff.rewritten_tokens != single_count


class TestUnknownPinnedAtom:
    def test_unknown_pinned_atom_rejected(self, counter):
        body = _anthropic_body_with_history()
        atoms = group_atoms(body, "anthropic", "req1", "sess1", counter)
        with pytest.raises(RecipeApplyError) as exc_info:
            apply_recipe(
                body,
                "anthropic",
                atoms,
                {},
                {AtomId("atom:fake_pinned")},
                counter,
            )
        assert exc_info.value.code == "unknown_atom"
        assert "pinned" in exc_info.value.message


def _anthropic_body_with_content_blocks() -> dict:
    return {
        "model": "claude-sonnet-4-20250514",
        "max_tokens": 1024,
        "system": "You are helpful.",
        "messages": [
            {"role": "user", "content": [{"type": "text", "text": "first question here"}]},
            {
                "role": "assistant",
                "content": [
                    {
                        "type": "text",
                        "text": "Here is my analysis of the codebase structure and architecture.",
                    }
                ],
            },
            {
                "role": "user",
                "content": [{"type": "text", "text": "Can you explain the module layout?"}],
            },
            {"role": "user", "content": "current request"},
        ],
    }


class TestAnthropicContentBlockSchema:
    def test_assistant_content_blocks_remain_dict_list(self, counter):
        body = _anthropic_body_with_content_blocks()
        atoms = group_atoms(body, "anthropic", "req1", "sess1", counter)
        assistant_atoms = [a for a in atoms if a.kind == AtomKind.ASSISTANT_MSG and not a.protected]
        assert len(assistant_atoms) >= 1
        result = apply_recipe(
            body, "anthropic", atoms, {assistant_atoms[0].atom_id: Level.L4_STUB}, set(), counter
        )
        target = _resolve(result.rewritten, assistant_atoms[0].json_paths[0])
        content = target["content"]
        assert isinstance(content, list)
        assert len(content) >= 1
        assert isinstance(content[0], dict)
        assert content[0]["type"] == "text"
        assert "[ctxpress stub:" in content[0]["text"]

    def test_user_content_blocks_remain_dict_list(self, counter):
        body = _anthropic_body_with_content_blocks()
        atoms = group_atoms(body, "anthropic", "req1", "sess1", counter)
        user_atoms = [a for a in atoms if a.kind == AtomKind.USER_MSG and not a.protected]
        list_user = None
        for ua in user_atoms:
            idx = int(ua.json_paths[0].strip("/").split("/")[-1])
            if isinstance(body["messages"][idx].get("content"), list):
                list_user = ua
                break
        assert list_user is not None, "need a non-protected user atom with list content"
        result = apply_recipe(
            body, "anthropic", atoms, {list_user.atom_id: Level.L4_STUB}, set(), counter
        )
        target = _resolve(result.rewritten, list_user.json_paths[0])
        content = target["content"]
        assert isinstance(content, list)
        assert len(content) >= 1
        assert isinstance(content[0], dict)
        assert content[0]["type"] == "text"
        assert "[ctxpress stub:" in content[0]["text"]
