"""Row counts only. A disconnected dry run cannot distinguish inserts from updates."""

from dataclasses import dataclass


@dataclass(frozen=True)
class LoadReport:
    dry_run: bool
    planned_merges: dict[str, int]
    audit_counts: dict[str, int]
    committed_batches: int
