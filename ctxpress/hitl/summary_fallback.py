"""Deterministic extractive summary fallback for Context IDE segment cards."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

from ctxpress.blocks.model import Atom
from ctxpress.observe.tokens import TokenCounter

_PATH_RE = re.compile(r"\b[\w./-]+\.(?:py|ts|tsx|js|jsx|md|json|yaml|yml|toml|rs|go)\b")
_WORD_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}")


@dataclass(frozen=True)
class ExtractiveFallback:
    topic_label: str
    bullets: tuple[str, ...]
    text: str
    status: str = "extractive_fallback"


def build_extractive_fallback(
    *,
    label: str,
    atoms: list[Atom],
    raw_body: dict | None,
    counter: TokenCounter,
) -> ExtractiveFallback:
    """Create a source-backed fallback summary without LLM calls."""

    snippets = [_atom_text(raw_body, atom).strip() or atom.summary_l1 for atom in atoms]
    snippets = [snippet for snippet in snippets if snippet.strip()]
    paths = _top_paths(snippets)
    keywords = _top_keywords(" ".join(snippets))
    topic = _topic_label(label, paths, keywords, atoms)
    bullets = _representative_bullets(snippets, paths, keywords, counter)
    text = "\n".join(f"- {bullet}" for bullet in bullets)
    return ExtractiveFallback(topic_label=topic, bullets=bullets, text=text)


def _topic_label(label: str, paths: list[str], keywords: list[str], atoms: list[Atom]) -> str:
    if label and not label.startswith("Segment "):
        return label[:80]
    if paths:
        return paths[0][:80]
    if keywords:
        return " / ".join(keywords[:3])[:80]
    if atoms:
        return str(atoms[0].kind).replace("_", " ").title()
    return "Context segment"


def _representative_bullets(
    snippets: list[str],
    paths: list[str],
    keywords: list[str],
    counter: TokenCounter,
) -> tuple[str, ...]:
    candidates: list[str] = []
    if paths:
        candidates.append("Touches " + ", ".join(paths[:4]) + ".")
    if keywords:
        candidates.append("High-signal terms: " + ", ".join(keywords[:6]) + ".")
    for snippet in snippets:
        for sentence in _sentences(snippet):
            if _low_signal(sentence):
                continue
            candidates.append(sentence)
            if len(candidates) >= 8:
                break
        if len(candidates) >= 8:
            break
    if not candidates:
        candidates.append("Source-backed context is available but has no concise text preview.")

    bullets: list[str] = []
    total_tokens = 0
    for candidate in candidates:
        clean = _clip(candidate, 220)
        tokens = counter.count_text(clean)
        if total_tokens + tokens > 500 and len(bullets) >= 3:
            break
        bullets.append(clean)
        total_tokens += tokens
        if len(bullets) >= 6:
            break
    while len(bullets) < 3 and bullets:
        bullets.append(bullets[-1])
    return tuple(bullets[:6])


def _atom_text(raw_body: dict | None, atom: Atom) -> str:
    if raw_body is None:
        return atom.summary_l1
    parts: list[str] = []
    for path in atom.json_paths:
        value = _resolve_json_path(raw_body, path)
        if value is None:
            continue
        parts.append(_value_text(value))
    return "\n\n".join(parts)


def _resolve_json_path(payload: dict, path: str):
    if not path.startswith("/"):
        return None
    current: object = payload
    for part in path.strip("/").split("/"):
        if isinstance(current, dict):
            current = current.get(part)
        elif isinstance(current, list) and part.isdigit():
            index = int(part)
            current = current[index] if index < len(current) else None
        else:
            return None
        if current is None:
            return None
    return current


def _value_text(value: object) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        content = value.get("content")
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            parts = []
            for item in content:
                if isinstance(item, str):
                    parts.append(item)
                elif isinstance(item, dict):
                    parts.append(_value_text(item))
            return " ".join(part for part in parts if part)
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    except (TypeError, ValueError):
        return str(value)


def _top_paths(snippets: list[str]) -> list[str]:
    seen: dict[str, None] = {}
    for snippet in snippets:
        for match in _PATH_RE.findall(snippet):
            seen.setdefault(match, None)
    return list(seen)[:8]


def _top_keywords(text: str) -> list[str]:
    stop = {
        "the",
        "and",
        "for",
        "with",
        "that",
        "this",
        "from",
        "return",
        "context",
        "request",
        "message",
    }
    counts: dict[str, int] = {}
    for word in _WORD_RE.findall(text):
        key = word.lower()
        if key in stop or len(key) < 4:
            continue
        counts[key] = counts.get(key, 0) + 1
    return [
        word for word, _count in sorted(counts.items(), key=lambda item: (-item[1], item[0]))[:8]
    ]


def _sentences(text: str) -> list[str]:
    collapsed = re.sub(r"\s+", " ", text).strip()
    if not collapsed:
        return []
    parts = re.split(r"(?<=[.!?。！？])\s+", collapsed)
    if len(parts) == 1:
        parts = [collapsed[i : i + 220] for i in range(0, min(len(collapsed), 660), 220)]
    return [part.strip() for part in parts if part.strip()]


def _low_signal(sentence: str) -> bool:
    lowered = sentence.lower()
    return any(
        phrase in lowered
        for phrase in (
            "i will",
            "let me",
            "we need answer",
            "analysis to=",
            "chunk id:",
        )
    )


def _clip(value: str, limit: int) -> str:
    value = re.sub(r"\s+", " ", value).strip()
    if len(value) <= limit:
        return value
    return value[: limit - 1].rstrip() + "..."
