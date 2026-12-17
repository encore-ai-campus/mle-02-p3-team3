"""Input integrity and JSONL encoding for the 2026-12-13 graph snapshot."""

import json
from collections.abc import Iterable
from dataclasses import asdict, dataclass, is_dataclass
from datetime import date
from hashlib import sha256
from pathlib import Path
from typing import Literal

OBSERVED_AT = date(2026, 12, 13)
DEFAULT_SNAPSHOT_MANIFEST_ID = "block-2026-12-13-v1"
_MANIFEST_DIR = Path(__file__).resolve().parents[1] / "data" / "processed" / "graph_load_manifests"


@dataclass(frozen=True)
class SnapshotManifest:
    manifest_id: str
    source_commit: str
    source_hashes: dict[str, str]
    source_counts: dict[str, int]
    approved_ids: tuple[str, ...]
    observed_at: date


def load_snapshot_manifest(manifest_id: str = DEFAULT_SNAPSHOT_MANIFEST_ID) -> SnapshotManifest:
    """Load a reviewed, versioned approval scope committed with the code."""
    if not manifest_id or Path(manifest_id).name != manifest_id:
        raise ValueError("invalid snapshot manifest id")
    path = _MANIFEST_DIR / f"{manifest_id}.json"
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if raw["manifest_id"] != manifest_id:
            raise ValueError("snapshot manifest id mismatch")
        hashes = raw["source_hashes"]
        counts = raw["source_counts"]
        approved = tuple(raw["approved_ids"])
        if (
            set(hashes) != {"products", "ingredients", "ingredient_map"}
            or any(not isinstance(v, str) or len(v) != 64 for v in hashes.values())
            or set(counts) != set(hashes)
            or any(type(v) is not int or v < 0 for v in counts.values())
            or len(set(approved)) != len(approved)
            or any(not isinstance(v, str) or not v.startswith("ING-") for v in approved)
        ):
            raise ValueError("invalid snapshot manifest content")
        return SnapshotManifest(
            manifest_id,
            raw["source_commit"],
            hashes,
            counts,
            approved,
            date.fromisoformat(raw["observed_at"]),
        )
    except (OSError, KeyError, TypeError, json.JSONDecodeError) as exc:
        raise ValueError(f"invalid snapshot manifest: {manifest_id}") from exc


# Backward-compatible default used by the loader; the selected manifest is also
# recorded in every bundle and revalidated there.
SNAPSHOT_SHA256 = load_snapshot_manifest().source_hashes


@dataclass(frozen=True)
class Manifest:
    source_hashes: dict[str, str]
    hash_basis: Literal["snapshot_bytes", "canonical_jsonl"]
    source_counts: dict[str, int]
    row_counts: dict[str, int]
    approved_ids: tuple[str, ...]
    excluded_count: int
    snapshot_manifest_id: str | None = None
    source_commit: str | None = None
    observed_at: date = OBSERVED_AT
    transformer_version: str = "1.0.0"
    # Fatal validation failures never produce a bundle. Missing optional fields
    # are counted separately under row_counts["exceptions"].
    error_count: int = 0


def verified_hashes(
    sources: dict[str, bytes], *, expected: dict[str, str] | None = None
) -> dict[str, str]:
    expected = SNAPSHOT_SHA256 if expected is None else expected
    if sources.keys() != expected.keys():
        raise ValueError("incomplete snapshot")
    hashes = {key: sha256(data).hexdigest() for key, data in sources.items()}
    for key, digest in hashes.items():
        if digest != expected[key]:
            raise ValueError(f"{key}: snapshot SHA-256 mismatch")
    return hashes


def _encode(value):
    if isinstance(value, date):
        return value.isoformat()
    if is_dataclass(value):
        return asdict(value)
    raise TypeError(f"unsupported JSONL value {type(value)}")


def jsonl(rows: Iterable[object]) -> bytes:
    """Preserve record order. Use UTF-8 without BOM and a single LF per record."""
    return b"".join(
        (
            json.dumps(
                row,
                default=_encode,
                sort_keys=True,
                ensure_ascii=False,
                allow_nan=False,
                separators=(",", ":"),
            )
            + "\n"
        ).encode()
        for row in rows
    )
