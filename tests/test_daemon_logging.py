from __future__ import annotations

import logging

from run_daemon import configure_logging


def test_configure_logging_suppresses_httpx_urls(monkeypatch):
    monkeypatch.setenv("LOG_LEVEL", "INFO")
    logging.getLogger("httpx").setLevel(logging.NOTSET)

    configure_logging()

    assert logging.getLogger("httpx").level == logging.WARNING
