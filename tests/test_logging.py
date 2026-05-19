from __future__ import annotations

import logging

from ctxpress import _logging as ctx_logging


def test_configure_writes_logs_to_file(tmp_path) -> None:
    log_path = tmp_path / "ctxpress.log"

    try:
        ctx_logging.configure(
            level="INFO",
            force=True,
            file_enabled=True,
            file_path=str(log_path),
            file_max_bytes=1024,
            file_backup_count=1,
        )
        logging.getLogger("ctxpress.test").info("file logging smoke")

        assert log_path.exists()
        text = log_path.read_text(encoding="utf-8")
        assert "INFO" in text
        assert "ctxpress.test" in text
        assert "file logging smoke" in text
    finally:
        ctx_logging.configure(level="WARNING", force=True, file_enabled=False)
