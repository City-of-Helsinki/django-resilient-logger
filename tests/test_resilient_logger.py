from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from unittest.mock import patch

import pytest

from resilient_logger.resilient_logger import BatchSubmissionError, ResilientLogger
from resilient_logger.sources import AbstractLogSource
from resilient_logger.sources.abstract_log_source_entry import AbstractLogSourceEntry
from resilient_logger.targets import AbstractLogTarget


class FakeEntry(AbstractLogSourceEntry):
    def __init__(self, entry_id: str) -> None:
        self._id = entry_id
        self.sent = False

    def get_id(self) -> str:
        return self._id

    def is_sent(self) -> bool:
        return self.sent

    def mark_sent(self) -> None:
        self.sent = True

    def get_document(self) -> None:
        return None


class FakeSource(AbstractLogSource):
    def __init__(
        self, entries: list[FakeEntry], cleared_ids: list[str] | None = None
    ) -> None:
        self._entries = entries
        self._cleared_ids = cleared_ids or []

    def get_unsent_entries(self, chunk_size: int) -> Iterable[AbstractLogSourceEntry]:
        return iter(self._entries)

    def clear_sent_entries(self, days_to_keep: int = 30) -> list[str]:
        return list(self._cleared_ids)


class FakeTarget(AbstractLogTarget):
    def __init__(
        self,
        *,
        required: bool = True,
        behavior: (
            tuple[bool, Exception | None]
            | BaseException
            | Callable[[AbstractLogSourceEntry], tuple[bool, Exception | None]]
        ) = (True, None),
    ) -> None:
        self._required = required
        self._behavior = behavior
        self.calls: list[str] = []

    def is_required(self) -> bool:
        return self._required

    def submit(self, entry: AbstractLogSourceEntry) -> tuple[bool, Exception | None]:
        self.calls.append(str(entry.get_id()))
        if isinstance(self._behavior, BaseException):
            raise self._behavior
        if callable(self._behavior):
            return self._behavior(entry)
        return self._behavior


@pytest.mark.django_db
def test_submit_unsent_entries_logs_batch_error_and_commits_sent_entries(
    caplog: pytest.LogCaptureFixture,
) -> None:
    e1 = FakeEntry("1")
    e2 = FakeEntry("2")
    e3 = FakeEntry("3")
    source = FakeSource([e1, e2, e3])
    raw_msg = "line one\n  line two\r\nline three"
    expected_clean_msg = " ".join(raw_msg.split())

    def submit_side_effect(
        entry: AbstractLogSourceEntry,
    ) -> tuple[bool, Exception | None]:
        if entry.get_id() == "2":
            return (False, RuntimeError(raw_msg))
        return (True, None)

    target = FakeTarget(required=True, behavior=submit_side_effect)
    logger_obj = ResilientLogger(
        batch_limit=10,
        chunk_size=10,
        log_sources=[source],
        log_targets=[target],
    )

    with caplog.at_level(logging.ERROR, logger="resilient_logger.resilient_logger"):
        results = logger_obj.submit_unsent_entries()

    assert results == {"1": True, "2": False, "3": True}
    assert (e1.sent, e2.sent, e3.sent) == (True, False, True)

    error_records = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert len(error_records) == 1
    record = error_records[0]
    assert f"[2] RuntimeError: {expected_clean_msg}" in record.message
    assert record.exc_info is not None
    assert isinstance(record.exc_info[1], BatchSubmissionError)
    assert record.exc_info[1].errors == [f"[2] RuntimeError: {expected_clean_msg}"]


@pytest.mark.django_db
def test_submit_unsent_entries_optional_target_failure_still_marks_sent(
    caplog: pytest.LogCaptureFixture,
) -> None:
    entry = FakeEntry("42")
    source = FakeSource([entry])
    optional_failing = FakeTarget(
        required=False,
        behavior=(False, ValueError("non-fatal rejection")),
    )
    required_ok = FakeTarget(required=True, behavior=(True, None))

    logger_obj = ResilientLogger(
        batch_limit=10,
        chunk_size=10,
        log_sources=[source],
        log_targets=[optional_failing, required_ok],
    )

    with caplog.at_level(logging.ERROR, logger="resilient_logger.resilient_logger"):
        results = logger_obj.submit_unsent_entries()

    assert results == {"42": True}
    assert entry.sent is True
    assert optional_failing.calls == ["42"]
    assert required_ok.calls == ["42"]
    assert [r for r in caplog.records if r.levelno == logging.ERROR] == []


@pytest.mark.django_db
def test_submit_unsent_entries_required_target_false_without_exception(
    caplog: pytest.LogCaptureFixture,
) -> None:
    entry = FakeEntry("99")
    source = FakeSource([entry])
    target = FakeTarget(required=True, behavior=(False, None))

    logger_obj = ResilientLogger(
        batch_limit=10,
        chunk_size=10,
        log_sources=[source],
        log_targets=[target],
    )

    with caplog.at_level(logging.ERROR, logger="resilient_logger.resilient_logger"):
        results = logger_obj.submit_unsent_entries()

    assert results == {"99": False}
    assert entry.sent is False
    error_records = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert len(error_records) == 1
    assert (
        "[99] Submission returned False without exception" in error_records[0].message
    )
    assert error_records[0].exc_info is not None
    assert isinstance(error_records[0].exc_info[1], BatchSubmissionError)


@pytest.mark.django_db
def test_submit_unsent_entries_respects_batch_limit(
    caplog: pytest.LogCaptureFixture,
) -> None:
    entries = [FakeEntry(str(i)) for i in range(5)]
    source = FakeSource(entries)
    target = FakeTarget(required=True, behavior=(True, None))

    logger_obj = ResilientLogger(
        batch_limit=2,
        chunk_size=10,
        log_sources=[source],
        log_targets=[target],
    )

    with caplog.at_level(logging.INFO, logger="resilient_logger.resilient_logger"):
        results = logger_obj.submit_unsent_entries()

    assert results == {"0": True, "1": True}
    assert [e.sent for e in entries] == [True, True, False, False, False]
    assert target.calls == ["0", "1"]
    assert any("Job limit of 2 logs reached." in r.message for r in caplog.records)


@pytest.mark.django_db
def test_clear_sent_entries_aggregates_ids_across_sources() -> None:
    s1 = FakeSource([], cleared_ids=["a", "b"])
    s2 = FakeSource([], cleared_ids=["c"])
    logger_obj = ResilientLogger(
        batch_limit=10,
        chunk_size=10,
        log_sources=[s1, s2],
        log_targets=[],
    )

    assert logger_obj.clear_sent_entries(days_to_keep=14) == ["a", "b", "c"]


@pytest.mark.django_db
def test_submit_unsent_entries_logs_dynamic_batch_error_without_duplicate_message(
    caplog: pytest.LogCaptureFixture,
) -> None:
    e1 = FakeEntry("1")
    e2 = FakeEntry("2")
    source = FakeSource([e1, e2])

    def submit_side_effect(
        entry: AbstractLogSourceEntry,
    ) -> tuple[bool, Exception | None]:
        if entry.get_id() == "2":
            return (False, RuntimeError("rejected by remote"))
        return (True, None)

    target = FakeTarget(required=True, behavior=submit_side_effect)
    logger_obj = ResilientLogger(
        batch_limit=10,
        chunk_size=10,
        log_sources=[source],
        log_targets=[target],
    )

    with caplog.at_level(logging.ERROR, logger="resilient_logger.resilient_logger"):
        results = logger_obj.submit_unsent_entries()

    assert results == {"1": True, "2": False}
    assert (e1.sent, e2.sent) == (True, False)

    error_records = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert len(error_records) == 1
    record = error_records[0]
    assert "BatchSubmissionError: One or more log entries failed" in record.message
    assert "[2] RuntimeError: rejected by remote" in record.message
    assert record.exc_info is not None
    assert isinstance(record.exc_info[1], BatchSubmissionError)


def test_create_instantiates_sources_and_targets_without_mutating_config() -> None:
    raw_sources = [{"class": "tests.test_resilient_logger.FakeSource", "entries": []}]
    raw_targets = [
        {"class": "tests.test_resilient_logger.FakeTarget", "required": False}
    ]
    cfg = {
        "batch_limit": 25,
        "chunk_size": 5,
        "sources": raw_sources,
        "targets": raw_targets,
    }

    with patch(
        "resilient_logger.resilient_logger.get_resilient_logger_config",
        return_value=cfg,
    ):
        instance = ResilientLogger.create()

    assert instance._batch_limit == 25
    assert instance._chunk_size == 5
    assert len(instance._log_sources) == 1
    assert isinstance(instance._log_sources[0], FakeSource)
    assert len(instance._log_targets) == 1
    assert isinstance(instance._log_targets[0], FakeTarget)
    assert "class" in raw_sources[0]
    assert "class" in raw_targets[0]
