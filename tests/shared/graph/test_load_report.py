"""Unit tests for the immutable load report value object."""

from dataclasses import FrozenInstanceError

import pytest

from shared.graph.load_report import LoadReport


def test_load_report_stores_dry_run_counts_and_committed_batches():
    report = LoadReport(
        dry_run=True,
        planned_merges={"Product": 3},
        audit_counts={"exclusions": 1},
        committed_batches=0,
    )

    assert report.dry_run is True
    assert report.planned_merges == {"Product": 3}
    assert report.audit_counts == {"exclusions": 1}
    assert report.committed_batches == 0


def test_load_report_fields_are_frozen():
    report = LoadReport(
        dry_run=False,
        planned_merges={},
        audit_counts={},
        committed_batches=2,
    )

    with pytest.raises(FrozenInstanceError):
        report.committed_batches = 3
