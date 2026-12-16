"""검색 결과에서 경로별 근거를 순서대로 모읍니다."""

from dataclasses import dataclass
from datetime import date

from shared.contracts.schemas import Evidence, EvidencePath, RetrievalResult


@dataclass
class AssembledPath:
    """한 경로의 근거와 확인이 필요한 사항입니다."""

    path: EvidencePath
    evidence: list[Evidence]
    issues: list[str]
    warnings: list[str]

    @property
    def complete(self) -> bool:
        return not self.issues


def assemble_path(retrieval: RetrievalResult, as_of: date) -> list[AssembledPath]:
    """경로마다 검색된 근거를 조립합니다. 문제는 경로별로 보존합니다.

    결과가 완전한지 확인한 뒤에만 Writer가 해당 경로를 사용해야 합니다.
    공고는 지정 사건의 notice_doc_id가 알려진 경우에만 연결합니다.
    """
    evidence_by_id: dict[str, Evidence] = {}
    for evidence in [*retrieval.nodes, *retrieval.chunks]:
        previous = evidence_by_id.get(evidence.evidence_id)
        if previous is not None and previous != evidence:
            raise ValueError(f"같은 근거 ID에 서로 다른 내용이 있습니다: {evidence.evidence_id}")
        evidence_by_id[evidence.evidence_id] = evidence

    assembled: list[AssembledPath] = []
    for path in retrieval.paths:
        issues: list[str] = []
        warnings: list[str] = []
        evidence: list[Evidence] = []
        ids = list(dict.fromkeys(path.node_ids))
        edge = path.edge

        if edge is None:
            issues.append("지정 관계가 없습니다")
        else:
            for required_id in (edge.ingredient_id, edge.rule_id):
                if required_id not in ids:
                    issues.append(f"경로에 지정 관계의 노드가 없습니다: {required_id}")
            if not edge.notice_doc_id:
                warnings.append("지정 공고 ID를 확인할 수 없습니다")
            elif edge.notice_doc_id not in ids:
                ids.append(edge.notice_doc_id)

        for evidence_id in ids:
            item = evidence_by_id.get(evidence_id)
            if item is None:
                issues.append(f"검색 결과에 근거가 없습니다: {evidence_id}")
                continue
            if item.source == "notice" and (edge is None or item.evidence_id != edge.notice_doc_id):
                issues.append(f"지정 관계와 공고를 연결할 수 없습니다: {evidence_id}")
                continue
            if edge and evidence_id == edge.notice_doc_id and item.source != "notice":
                issues.append(f"지정 공고의 근거 유형이 잘못되었습니다: {evidence_id}")
                continue
            if item.source == "law_article" and (edge is None or evidence_id != edge.rule_id):
                if item.effective_date is None:
                    issues.append(f"법령 시행일을 확인할 수 없습니다: {evidence_id}")
                    continue
                if item.effective_date > as_of or (item.effective_to and as_of >= item.effective_to):
                    issues.append(f"기준일에 시행 중인 법령이 아닙니다: {evidence_id}")
                    continue
            evidence.append(item)

        if edge and not any(
            item.source == "law_article" and item.evidence_id != edge.rule_id
            for item in evidence
        ):
            issues.append("기준일에 적용되는 법령 근거가 없습니다")

        assembled.append(AssembledPath(path=path, evidence=evidence, issues=issues, warnings=warnings))
    return assembled
