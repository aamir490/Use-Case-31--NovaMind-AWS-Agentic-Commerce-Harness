from __future__ import annotations

from typing import Any

from botocore.exceptions import ClientError


class ConditionalConflict(Exception):
    pass


class StateStore:
    """Single-table adapter. PK/SK are always owner-prefixed; no customer access uses Scan."""
    def __init__(self, table: Any):
        self.table = table

    def get_owned(self, owner: str, kind: str, object_id: str) -> dict[str, Any] | None:
        r = self.table.get_item(Key={"PK": f"OWNER#{owner}", "SK": f"{kind}#{object_id}"}, ConsistentRead=True)
        return r.get("Item")

    def create(self, owner: str, kind: str, object_id: str, item: dict[str, Any]) -> None:
        payload = {"PK": f"OWNER#{owner}", "SK": f"{kind}#{object_id}", **item}
        try:
            self.table.put_item(Item=payload, ConditionExpression="attribute_not_exists(PK) AND attribute_not_exists(SK)")
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                raise ConditionalConflict("item already exists") from exc
            raise

    def transition(self, owner: str, kind: str, object_id: str, expected: str, target: str, extra: dict[str, Any]) -> None:
        names = {"#status": "status"}
        values = {":expected": expected, ":target": target}
        sets = ["#status = :target"]
        for idx, (key, value) in enumerate(extra.items()):
            names[f"#k{idx}"] = key
            values[f":v{idx}"] = value
            sets.append(f"#k{idx} = :v{idx}")
        try:
            self.table.update_item(Key={"PK": f"OWNER#{owner}", "SK": f"{kind}#{object_id}"}, UpdateExpression="SET " + ", ".join(sets), ConditionExpression="#status = :expected", ExpressionAttributeNames=names, ExpressionAttributeValues=values)
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                raise ConditionalConflict("state transition conflict") from exc
            raise
