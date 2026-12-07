import logging

import pytest

from enduranceos_worker.main import HANDLERS, main


def test_once_mode_exits_cleanly(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO, logger="enduranceos.worker"):
        assert main(["--once"]) == 0
    assert "registered_handlers=0" in caplog.text


def test_continuous_mode_fails_loudly_without_queue() -> None:
    """Regression guard: the worker must not idle pretending to process jobs."""
    assert main([]) == 2


def test_no_handlers_registered_before_job_primitives() -> None:
    assert dict(HANDLERS) == {}


def test_unknown_argument_is_rejected() -> None:
    with pytest.raises(SystemExit) as excinfo:
        main(["--athlete-id", "x"])
    assert excinfo.value.code == 2
