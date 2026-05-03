"""SSE parser + UsageAccumulator for both providers."""

from __future__ import annotations

from ctxpress.proxy.sse import SSEParser, UsageAccumulator


def test_parser_handles_split_chunks():
    parser = SSEParser()
    chunks = [
        b'data: {"type": "ping"}',
        b'\n\nevent: msg\ndata: {"v": 1}\n\n',
    ]
    events = []
    for c in chunks:
        events.extend(list(parser.feed(c)))
    assert len(events) == 2
    assert events[0].data == b'{"type": "ping"}'
    assert events[1].event == "msg"
    assert events[1].data == b'{"v": 1}'


def test_parser_skips_comments_and_blank_lines():
    parser = SSEParser()
    chunk = b": comment\ndata: {\"a\":1}\n\n"
    evs = list(parser.feed(chunk))
    assert len(evs) == 1
    assert evs[0].data == b'{"a":1}'


def test_anthropic_usage_accumulator():
    accum = UsageAccumulator("anthropic")
    parser = SSEParser()
    stream = (
        b'event: message_start\n'
        b'data: {"type":"message_start","message":{"usage":{"input_tokens":120,'
        b'"cache_read_input_tokens":80,"cache_creation_input_tokens":10}}}\n\n'
        b'event: content_block_delta\n'
        b'data: {"type":"content_block_delta","delta":{"type":"text_delta",'
        b'"text":"Hello"}}\n\n'
        b'event: content_block_delta\n'
        b'data: {"type":"content_block_delta","delta":{"type":"text_delta",'
        b'"text":" world"}}\n\n'
        b'event: message_delta\n'
        b'data: {"type":"message_delta","usage":{"output_tokens":25}}\n\n'
    )
    for ev in parser.feed(stream):
        accum.feed_event(ev)

    snap = accum.snapshot()
    assert snap.input_tokens == 120
    assert snap.cache_read_input_tokens == 80
    assert snap.cache_creation_input_tokens == 10
    assert snap.output_tokens == 25
    assert accum.text_chars == len("Hello world")


def test_openai_usage_accumulator_tracks_cached_tokens():
    accum = UsageAccumulator("openai-chat")
    parser = SSEParser()
    # Final chunk carries usage with cached_tokens detail.
    stream = (
        b'data: {"choices":[{"delta":{"content":"hi"}}]}\n\n'
        b'data: {"choices":[{"delta":{"content":" there"}}],'
        b'"usage":{"prompt_tokens":50,"completion_tokens":3,'
        b'"prompt_tokens_details":{"cached_tokens":40}}}\n\n'
    )
    for ev in parser.feed(stream):
        accum.feed_event(ev)
    snap = accum.snapshot()
    assert snap.input_tokens == 50
    assert snap.output_tokens == 3
    assert snap.cache_read_input_tokens == 40
    assert accum.text_chars == len("hi there")


def test_accumulator_captures_response_preview():
    """Inspector needs to show the assistant's reply, not just its length."""
    accum = UsageAccumulator("anthropic")
    parser = SSEParser()
    stream = (
        b'event: content_block_delta\n'
        b'data: {"type":"content_block_delta","delta":{"type":"text_delta",'
        b'"text":"Hello "}}\n\n'
        b'event: content_block_delta\n'
        b'data: {"type":"content_block_delta","delta":{"type":"text_delta",'
        b'"text":"world. Here is your answer."}}\n\n'
    )
    for ev in parser.feed(stream):
        accum.feed_event(ev)
    assert accum.text_chars == len("Hello world. Here is your answer.")
    assert accum.preview == "Hello world. Here is your answer."


def test_accumulator_caps_preview_at_500_chars():
    accum = UsageAccumulator("anthropic")
    parser = SSEParser()
    big = "x" * 1000
    payload = (
        b'event: content_block_delta\n'
        b'data: {"type":"content_block_delta","delta":{"type":"text_delta","text":"'
        + big.encode()
        + b'"}}\n\n'
    )
    for ev in parser.feed(payload):
        accum.feed_event(ev)
    assert accum.text_chars == 1000
    assert len(accum.preview) == 500
    assert accum.preview == "x" * 500


def test_accumulator_tolerates_garbage():
    accum = UsageAccumulator("anthropic")
    parser = SSEParser()
    # Malformed JSON should not raise.
    for ev in parser.feed(b"data: not-json\n\n"):
        accum.feed_event(ev)
    snap = accum.snapshot()
    assert snap.input_tokens == 0
