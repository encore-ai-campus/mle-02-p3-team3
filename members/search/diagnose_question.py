"""Run local search resolution for one question without LLM or Neo4j access."""

from __future__ import annotations

import argparse
import json
import os


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("question", help="Question text to resolve")
    parser.add_argument(
        "--included",
        action="append",
        default=[],
        help="Ingredient name already extracted by interpretation (repeatable)",
    )
    args = parser.parse_args()

    # Search-node diagnostics must stay offline even when the shell has Aura credentials.
    os.environ.pop("NEO4J_URI", None)

    from members.search.agent import search_node
    from shared.contracts.schemas import Interpretation

    interpretation = Interpretation(included=args.included)
    retrieval = search_node(
        {"question": args.question, "interpretation": interpretation}
    )["retrieval"]
    result = {
        "question": args.question,
        "interpreted_included": args.included,
        "entities": retrieval.entities,
        "evidence": [
            {"id": node.evidence_id, "source": node.source, "text": node.text}
            for node in retrieval.nodes
        ],
        "unmatched_mentions": retrieval.unmatched_mentions,
        "match_tier": retrieval.match_tier,
        "chunks": len(retrieval.chunks),
        "paths": len(retrieval.paths),
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
