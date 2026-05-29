"""Context Manifest construction and provider-safe insertion."""

from __future__ import annotations

import copy
import hashlib
import json

from ctxpress.hitl.model import ManifestPlan, ManifestSection
from ctxpress.hitl.provider_graph import ProviderGraph
from ctxpress.observe.tokens import TokenCounter


def render_manifest_text(plan: ManifestPlan) -> str:
    lines = [f"<{plan.wrapper}>"]
    for section in plan.sections:
        lines.append(f"{section.title}:")
        for raw_item in section.text.splitlines():
            raw_item = raw_item.rstrip()
            if not raw_item:
                continue
            if raw_item[0].isspace():
                lines.append(raw_item)
                continue
            item = raw_item.lstrip()
            lines.append(item if item.startswith("-") else f"- {item}")
        lines.append("")
    lines.append(f"</{plan.wrapper}>")
    return "\n".join(lines).strip()


def build_manifest_plan(
    sections: list[ManifestSection],
    graph: ProviderGraph,
) -> ManifestPlan:
    if not sections:
        return ManifestPlan(sections=(), insertion="none")
    slot = graph.preferred_manifest_slot()
    if slot is None:
        return ManifestPlan(sections=tuple(sections), insertion="none")
    return ManifestPlan(
        sections=tuple(sections),
        insertion=slot.kind,  # type: ignore[arg-type]
        insertion_index=slot.message_index,
    )


def materialize_manifest_payload(
    raw_payload: dict,
    provider_format: str,
    manifest_plan: ManifestPlan,
    graph: ProviderGraph,
    counter: TokenCounter,
    *,
    request_id: str,
    plan_id: str,
) -> tuple[dict, dict[str, object]]:
    payload = copy.deepcopy(raw_payload)
    if manifest_plan.insertion == "none" or not manifest_plan.sections:
        return payload, _metadata(payload, payload, request_id, plan_id, counter)
    manifest_text = render_manifest_text(manifest_plan)
    if manifest_plan.insertion == "before_current_user":
        _insert_manifest_message(
            payload,
            provider_format,
            manifest_text,
            manifest_plan.insertion_index,
        )
    elif manifest_plan.insertion == "prepend_current_user":
        _prepend_manifest_to_current_user(
            payload,
            provider_format,
            manifest_text,
            graph.current_user_index,
        )
    else:
        raise ValueError(f"unsupported manifest insertion: {manifest_plan.insertion}")
    return payload, _metadata(raw_payload, payload, request_id, plan_id, counter)


def _insert_manifest_message(
    payload: dict,
    provider_format: str,
    manifest_text: str,
    index: int | None,
) -> None:
    messages = payload.get("messages")
    if not isinstance(messages, list):
        raise ValueError("provider payload has no messages list")
    insert_at = len(messages) if index is None else max(0, min(index, len(messages)))
    messages.insert(insert_at, _manifest_message(provider_format, manifest_text))


def _prepend_manifest_to_current_user(
    payload: dict,
    provider_format: str,
    manifest_text: str,
    current_user_index: int | None,
) -> None:
    messages = payload.get("messages")
    if not isinstance(messages, list) or current_user_index is None:
        raise ValueError("provider payload has no current user message")
    if current_user_index >= len(messages) or not isinstance(messages[current_user_index], dict):
        raise ValueError("current user message is unavailable")
    message = messages[current_user_index]
    if provider_format == "anthropic":
        content = message.get("content")
        prefix = f"{manifest_text}\n\n<user_request>\n"
        suffix = "\n</user_request>"
        if isinstance(content, str):
            message["content"] = f"{prefix}{content}{suffix}"
            return
        if isinstance(content, list):
            message["content"] = [{"type": "text", "text": manifest_text}, *content]
            return
    if provider_format == "openai-chat":
        content = message.get("content")
        if isinstance(content, str):
            message["content"] = f"{manifest_text}\n\n<user_request>\n{content}\n</user_request>"
            return
        if isinstance(content, list):
            message["content"] = [{"type": "text", "text": manifest_text}, *content]
            return
    raise ValueError(f"cannot prepend manifest for provider format {provider_format}")


def _manifest_message(provider_format: str, manifest_text: str) -> dict:
    if provider_format == "anthropic":
        return {"role": "user", "content": [{"type": "text", "text": manifest_text}]}
    if provider_format == "openai-chat":
        return {"role": "user", "content": manifest_text}
    raise ValueError(f"unsupported provider format {provider_format}")


def _metadata(
    raw_payload: dict,
    payload: dict,
    request_id: str,
    plan_id: str,
    counter: TokenCounter,
) -> dict[str, object]:
    raw_json = _stable_json(raw_payload)
    payload_json = _stable_json(payload)
    return {
        "materialized_payload_id": "mat_" + hashlib.sha256(payload_json.encode()).hexdigest()[:16],
        "plan_id": plan_id,
        "request_id": request_id,
        "token_estimate": counter.count_text(payload_json),
        "original_payload_hash": "sha256:raw:" + hashlib.sha256(raw_json.encode()).hexdigest()[:16],
        "materialized_payload_hash": "sha256:mat:"
        + hashlib.sha256(payload_json.encode()).hexdigest()[:16],
        "changed_paths": ["/messages"],
        "validation": {"status": "ok", "errors": []},
    }


def _stable_json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
