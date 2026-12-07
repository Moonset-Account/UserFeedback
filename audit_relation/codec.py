"""``RelationProof`` 的 JSON 序列化/反序列化（便于公开传递与留存）。

序列化内容只包含公开证明字段与行链接坐标，绝不包含列值或盲因子。
"""

from __future__ import annotations

import json
from typing import Any

from .model import RelationProof, RowEndpoint, RowLink, RowProof


def proof_to_dict(proof: RelationProof) -> dict[str, Any]:
    return {
        "format": "audit-relation-proof/v1",
        "links": [
            {
                "a": {
                    "audit_id": link.a.audit_id,
                    "row_index": link.a.row_index,
                    "sequence": link.a.sequence,
                },
                "b": {
                    "audit_id": link.b.audit_id,
                    "row_index": link.b.row_index,
                    "sequence": link.b.sequence,
                },
            }
            for link in proof.links
        ],
        "rows": [
            {
                "context_digest": row.context_digest,
                "challenge": row.challenge,
                "nonce": row.nonce,
                "response": row.response,
            }
            for row in proof.rows
        ],
    }


def proof_to_json(proof: RelationProof, indent: int | None = None) -> str:
    return json.dumps(
        proof_to_dict(proof), ensure_ascii=False, indent=indent, sort_keys=True
    )


def _endpoint_from_dict(data: dict[str, Any]) -> RowEndpoint:
    return RowEndpoint(
        audit_id=data["audit_id"],
        row_index=data["row_index"],
        sequence=data["sequence"],
    )


def proof_from_dict(data: dict[str, Any]) -> RelationProof:
    links = tuple(
        RowLink(a=_endpoint_from_dict(item["a"]), b=_endpoint_from_dict(item["b"]))
        for item in data["links"]
    )
    rows = tuple(
        RowProof(
            context_digest=item["context_digest"],
            challenge=item["challenge"],
            nonce=item["nonce"],
            response=item["response"],
        )
        for item in data["rows"]
    )
    if len(links) != len(rows):
        raise ValueError("proof JSON 中 links 与 rows 数量不一致")
    return RelationProof(links=links, rows=rows)


def proof_from_json(text: str) -> RelationProof:
    return proof_from_dict(json.loads(text))
