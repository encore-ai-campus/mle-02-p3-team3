"""Exercise real transformation and loader code against a small in-memory driver."""

import csv
import io
import json
import re
from copy import deepcopy
from dataclasses import replace
from datetime import date
from hashlib import sha256
from unittest.mock import Mock

import pytest

from shared.graph import manifest, transform
from shared.graph.loader import load_bundle


@pytest.fixture
def bundle(monkeypatch, tmp_path):
    products = [
        {
            "SELF_IMPORT_SEQ": str(num),
            "PRDT_NM": "Builder's $name",
            "CRET_DTM": "20261123",
            "INGR_NM_LST": "Evodiamine, Unverified" if num == 1 else "",
        }
        for num in (1, 2, 3)
    ]
    event = {
        "RAW_IRDNT_NM": "에보디아민",
        "RAW_IRDNT_ENG_NM": "Evodiamine",
        "APPN_RELS_DVS": "Y",
        "APPN_DT": "2026-02-05",
        "APPN_RSN": "제44조의3제1항제2호",
    }
    past = dict(
        event,
        APPN_DT="2023-07-03",
        APPN_RELS_DVS="N",
        RELS_DT="2024-04-15",
        RELS_RSN="제44조의3제2항제1호",
    )
    pending = dict(event, RAW_IRDNT_NM="미승인", RAW_IRDNT_ENG_NM="Unverified")
    buffer = io.StringIO()
    csv.writer(buffer).writerows(
        [
            [
                "canonical_id",
                "source_system",
                "first_snapshot",
                "source_id",
                "source_id_status",
                "source_listing_status",
                "name_ko_raw",
                "name_en_raw",
                "review_status",
            ],
            [
                "ING-000200",
                "block_ingredient_2026-12-13",
                "2026-12-13",
                "",
                "NO_ID_FIELD",
                "Y",
                "에보디아민",
                "Evodiamine",
                "APPROVED",
            ],
            [
                "ING-000001",
                "block_ingredient_2026-12-13",
                "2026-12-13",
                "",
                "NO_ID_FIELD",
                "Y",
                "미승인",
                "Unverified",
                "PENDING",
            ],
        ]
    )
    sources = {
        "products": json.dumps(products).encode(),
        "ingredients": json.dumps([event, past, pending]).encode(),
        "ingredient_map": buffer.getvalue().encode(),
    }
    manifest_id = "test-approval-v1"
    manifest_dir = tmp_path / "manifests"
    manifest_dir.mkdir()
    manifest_file = {
        "manifest_id": manifest_id,
        "source_commit": "test-commit",
        "observed_at": "2026-12-13",
        "source_hashes": {name: sha256(raw).hexdigest() for name, raw in sources.items()},
        "source_counts": {"products": 3, "ingredients": 3, "ingredient_map": 2},
        "approved_ids": ["ING-000200"],
    }
    (manifest_dir / f"{manifest_id}.json").write_text(json.dumps(manifest_file), encoding="utf-8")
    monkeypatch.setattr(manifest, "_MANIFEST_DIR", manifest_dir)
    return transform.transform_snapshot(**sources, manifest_id=manifest_id)


class MemoryDriver:
    """Model a single database keyed by Cypher MERGE patterns."""

    def __init__(self):
        self.nodes = {}
        self.edges = {}
        self.commands = []
        self.batches = []

    def session(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def execute_write(self, callback, *args):
        return callback(self, *args)

    def run(self, query, **params):
        result = Mock()
        query = " ".join(query.split())
        self.commands.append(query)
        if query.startswith("CREATE CONSTRAINT"):
            assert " IF NOT EXISTS " in query and " IS UNIQUE" in query
            return result

        rows = params["rows"]
        self.batches.append(rows)
        assert query.startswith("UNWIND $rows AS row ")
        assert "SET n =" not in query and "+=" not in query
        assert not re.search(r"\b(CREATE|DELETE|DROP|REMOVE|DETACH)\b", query)
        assert "Builder" not in query
        node = re.search(r"MERGE \(n:(\w+) \{(\w+): row\.\2\}\)", query)
        processed = 0
        for row in rows:
            if node:
                label, field = node.groups()
                props = self.nodes.setdefault((label, row[field]), {field: row[field]})
            else:
                assert "MATCH (i:Ingredient {canonical_id: row.canonical_id})" in query
                assert "MATCH (r:Rule {rule_id: row.rule_id})" in query
                edge = re.search(
                    r"MERGE \(i\)-\[e:(\w+) \{designation_id: row\.designation_id\}\]->\(r\)",
                    query,
                )
                start = ("Ingredient", row["canonical_id"])
                end = ("Rule", row["rule_id"])
                if start not in self.nodes or end not in self.nodes:
                    continue
                props = self.edges.setdefault(
                    (start, edge[1], row["designation_id"], end), {}
                )
            for prop, fallback, field in re.findall(
                r"[ne]\.(\w+) = (coalesce\()?row\.(\w+)", query
            ):
                if row[field] is not None:
                    props[prop] = row[field]
                elif not fallback:
                    props.pop(prop, None)
            if "coalesce(n.evidence_status, 'UNKNOWN')" in query:
                props.setdefault("evidence_status", "UNKNOWN")
            processed += 1
        result.single.return_value = {"processed": processed}
        return result


def test_dry_run_never_contacts_driver(bundle):
    driver = Mock()
    report = load_bundle(driver, bundle, batch_size=2)
    assert report == load_bundle(None, bundle, batch_size=2)
    assert not driver.mock_calls
    assert report.dry_run and report.committed_batches == 0
    assert report.planned_merges == {
        "Product": 3,
        "Ingredient": 1,
        "Rule": 2,
        "BLOCKED_BY": 2,
        "RELEASED_BY": 1,
        "CONTAINS": 0,
    }
    assert report.audit_counts == {"exclusions": 1, "review_queue": 1, "exceptions": 11}
    assert "Builder" not in repr(report)


def test_bounded_idempotent_merge_preserves_properties_and_history(bundle):
    driver = MemoryDriver()
    key = ("Product", "MFDS-PRD-1")
    driver.nodes[key] = {"name": "old", "evidence_status": "VERIFIED", "note": "manual"}
    first = load_bundle(driver, bundle, dry_run=False, batch_size=2)
    assert first.committed_batches == len(driver.batches) == 6
    assert sorted(map(len, driver.batches)) == [1, 1, 1, 2, 2, 2]
    assert len(driver.commands) == 9
    assert (len(driver.nodes), len(driver.edges)) == (6, 3)
    assert driver.nodes[key] == {
        "name": "Builder's $name",
        "evidence_status": "VERIFIED",
        "note": "manual",
        "observed_at": date(2026, 12, 13),
        "listed_at": date(2026, 11, 23),
    }
    assert driver.nodes["Product", "MFDS-PRD-2"]["evidence_status"] == "UNKNOWN"
    assert driver.nodes["Ingredient", "ING-000200"]["name_en"] == "Evodiamine"
    assert driver.nodes["Rule", "44조의3②-1"]["kind"] == "해제"
    old = driver.edges[
        ("Ingredient", "ING-000200"),
        "BLOCKED_BY",
        "ING-000200@2023-07-03",
        ("Rule", "44조의3①-2"),
    ]
    assert old["revoked_at"] == date(2024, 4, 15)
    old["notice_doc_id"] = "manual"
    expected = deepcopy((driver.nodes, driver.edges))
    assert load_bundle(driver, bundle, dry_run=False, batch_size=2) == first
    assert (driver.nodes, driver.edges) == expected


def test_snapshot_nulls_clear_stale_source_properties_on_reload(bundle):
    driver = MemoryDriver()
    product = ("Product", "MFDS-PRD-1")
    ingredient = ("Ingredient", "ING-000200")
    current = (
        ingredient,
        "BLOCKED_BY",
        "ING-000200@2026-02-05",
        ("Rule", "44조의3①-2"),
    )
    driver.nodes[product] = {"maker": "old", "country": "old", "note": "manual"}
    driver.nodes[ingredient] = {
        "source_id_status": "HAS_ID",
        "source_id": "obsolete",
        "condition_text": "obsolete",
        "category": "manual",
    }
    driver.edges[current] = {
        "revoked_at": date(2026, 2, 6),
        "notice_doc_id": "manual",
    }

    load_bundle(driver, bundle, dry_run=False)
    assert "revoked_at" not in driver.edges[current]
    assert driver.edges[current]["notice_doc_id"] == "manual"
    assert {"condition_text", "source_id"}.isdisjoint(driver.nodes[ingredient])
    assert driver.nodes[ingredient]["source_id_status"] == "NO_ID_FIELD"
    assert driver.nodes[ingredient]["category"] == "manual"
    assert {"maker", "country"}.isdisjoint(driver.nodes[product])
    assert driver.nodes[product]["note"] == "manual"
    corrected = deepcopy((driver.nodes, driver.edges))
    load_bundle(driver, bundle, dry_run=False)
    assert (driver.nodes, driver.edges) == corrected


def test_unreviewed_candidates_never_enter_graph_or_product_paths(bundle):
    driver = MemoryDriver()
    load_bundle(driver, bundle, dry_run=False)
    (item,) = bundle.review_queue
    assert item.candidate_ids == ("ING-000200",) and item.reviewed is False
    assert not any("CONTAINS" in query for query in driver.commands)
    for marker in (
        "Unverified",
        "ING-000001",
        "candidate_ids",
        "source_hashes",
        "STT_YMD",
    ):
        assert marker not in repr(driver.batches)


@pytest.mark.parametrize(
    "field", ["products", "ingredients", "rules", "blocked_by", "released_by"]
)
def test_rejects_duplicate_keys_even_with_matching_counts(bundle, field):
    rows = getattr(bundle, field)
    counts = bundle.manifest.row_counts.copy()
    counts[
        {"products": "Product", "ingredients": "Ingredient", "rules": "Rule"}.get(
            field, field.upper()
        )
    ] += 1
    bad = replace(
        bundle,
        **{field: rows + (rows[0],)},
        manifest=replace(bundle.manifest, row_counts=counts),
    )
    driver = Mock()
    with pytest.raises(ValueError, match="duplicate"):
        load_bundle(driver, bad, dry_run=False)
    assert not driver.mock_calls


@pytest.mark.parametrize(
    "change",
    [
        lambda b: {
            "products": (replace(b.products[0], listed_at=None), *b.products[1:])
        },
        lambda b: {
            "ingredients": (replace(b.ingredients[0], canonical_id="ING-000001"),)
        },
        lambda b: {"rules": (replace(b.rules[0], item=8), b.rules[1])},
        lambda b: {
            "blocked_by": (
                replace(b.blocked_by[0], canonical_id="ING-000092"),
                b.blocked_by[1],
            )
        },
        lambda b: {
            "blocked_by": (
                replace(b.blocked_by[0], rule_id="44조의3①-7"),
                b.blocked_by[1],
            )
        },
        lambda b: {
            "blocked_by": (replace(b.blocked_by[0], revoked_at=None), b.blocked_by[1])
        },
        lambda b: {
            "blocked_by": (
                replace(b.blocked_by[0], notice_doc_id="DOC-1"),
                b.blocked_by[1],
            )
        },
        lambda b: {
            "released_by": (
                replace(
                    b.released_by[0], designation_id=b.blocked_by[1].designation_id
                ),
            )
        },
        lambda b: {"released_by": (replace(b.released_by[0], rule_id="44조의3①-2"),)},
        lambda b: {"contains": ({"reviewed": False},)},
        lambda b: {"contains": ({"reviewed": True},)},
        lambda b: {"exclusions": ("ING-000200",)},
        lambda b: {"manifest": replace(b.manifest, approved_ids=())},
        lambda b: {"manifest": replace(b.manifest, error_count=1)},
        lambda b: {"manifest": replace(b.manifest, source_hashes={})},
        lambda b: {
            "manifest": replace(
                b.manifest, row_counts={**b.manifest.row_counts, "CITES": 1}
            )
        },
    ],
)
def test_preflight_rejects_invalid_bundle_before_any_driver_call(bundle, change):
    driver = Mock()
    with pytest.raises(ValueError):
        load_bundle(driver, replace(bundle, **change(bundle)), dry_run=False)
    assert not driver.mock_calls


@pytest.mark.parametrize(
    "extra", ["articles", "article_versions", "chunks", "based_on", "cites"]
)
def test_rejects_unsupported_bundle_extensions(bundle, extra):
    object.__setattr__(bundle, extra, ({"id": "1"},))
    with pytest.raises(ValueError):
        load_bundle(None, bundle)


def test_only_pinned_snapshot_can_write(bundle):
    unpinned = replace(
        bundle, manifest=replace(bundle.manifest, hash_basis="canonical_jsonl")
    )
    assert load_bundle(None, unpinned).dry_run
    driver = Mock()
    with pytest.raises(ValueError, match="snapshot_bytes"):
        load_bundle(driver, unpinned, dry_run=False)
    assert not driver.mock_calls


@pytest.mark.parametrize(
    "kwargs",
    [
        {"batch_size": 0},
        {"batch_size": 1.5},
        {"batch_size": True},
        {"batch_size": 10**9},
        {"dry_run": None},
        {"dry_run": 0},
    ],
)
def test_rejects_unsafe_execution_options_before_driver_calls(bundle, kwargs):
    driver = Mock()
    with pytest.raises(ValueError):
        load_bundle(driver, bundle, **kwargs)
    assert not driver.mock_calls


def test_short_match_aborts_batch_and_retry_is_safe(bundle):
    class MissingEndpoint(MemoryDriver):
        def run(self, query, **params):
            if (
                "MERGE (i)-[e:RELEASED_BY" in query
                and ("Rule", "44조의3②-1") in self.nodes
            ):
                self.nodes.pop(("Rule", "44조의3②-1"))
            return super().run(query, **params)

    driver = MissingEndpoint()
    with pytest.raises(RuntimeError, match="MERGE count"):
        load_bundle(driver, bundle, dry_run=False)
    assert len(driver.edges) == 2
    recovered = MemoryDriver()
    recovered.nodes, recovered.edges = driver.nodes, driver.edges
    load_bundle(recovered, bundle, dry_run=False)
    assert (len(recovered.nodes), len(recovered.edges)) == (6, 3)


def test_cannot_promote_pending_by_changing_manifest(bundle):
    pending = replace(bundle.ingredients[0], canonical_id="ING-000001")
    fake = replace(
        bundle,
        ingredients=(pending,),
        exclusions=("ING-000002",),
        manifest=replace(bundle.manifest, approved_ids=(pending.canonical_id,)),
    )
    driver = Mock()
    with pytest.raises(ValueError, match="snapshot hash mismatch"):
        load_bundle(driver, fake, dry_run=False)
    assert not driver.mock_calls


def test_pinned_manifest_cannot_be_narrowed_to_catalog_only(bundle):
    counts = {
        **bundle.manifest.row_counts,
        "Ingredient": 0,
        "Rule": 0,
        "BLOCKED_BY": 0,
        "RELEASED_BY": 0,
    }
    catalog = replace(
        bundle,
        ingredients=(),
        rules=(),
        blocked_by=(),
        released_by=(),
        manifest=replace(bundle.manifest, row_counts=counts, approved_ids=()),
    )
    with pytest.raises(ValueError, match="snapshot hash mismatch"):
        load_bundle(MemoryDriver(), catalog, dry_run=False)
