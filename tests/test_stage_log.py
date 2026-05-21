import logging

from ctxpress.observe.stage_log import log_stage


def test_log_stage_emits_parseable_key_value_row(caplog) -> None:
    caplog.set_level(logging.INFO, logger="ctxpress.pipeline")

    log_stage(
        pipeline="auto_memory",
        stage="retrieval",
        status="ok",
        request_id="req1",
        session_id="sess1",
        retrieved_events=2,
        fallback_reason=None,
        reason="contains spaces",
    )

    text = caplog.text
    assert "pipeline=auto_memory" in text
    assert "stage=retrieval" in text
    assert "status=ok" in text
    assert "request_id=req1" in text
    assert "session_id=sess1" in text
    assert "retrieved_events=2" in text
    assert 'reason="contains spaces"' in text
    assert "fallback_reason" not in text
