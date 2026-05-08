"""Tests for ctxpress/proxy/keepalive.py — SSE keepalive frame shapes."""

from __future__ import annotations

from ctxpress.proxy.keepalive import build_keepalive_frame


class TestBuildKeepaliveFrame:
    def test_anthropic_frame(self):
        frame = build_keepalive_frame("anthropic")
        assert frame == b'event: ping\ndata: {"type":"ping"}\n\n'

    def test_openai_frame(self):
        frame = build_keepalive_frame("openai_chat")
        assert frame == b": keepalive\n\n"

    def test_unknown_format(self):
        frame = build_keepalive_frame("unknown")
        assert frame == b": keepalive\n\n"

    def test_empty_format(self):
        frame = build_keepalive_frame("")
        assert frame == b": keepalive\n\n"
