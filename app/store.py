"""DynamoDB and EventBridge Scheduler helpers."""
import json
import os
import time
from datetime import datetime, timezone

import boto3

_ddb = None
_sched = None


def _table():
    global _ddb
    if _ddb is None:
        _ddb = boto3.resource("dynamodb").Table(os.environ["TABLE_NAME"])
    return _ddb


def get_plan(pid: str):
    item = _table().get_item(Key={"pk": f"plan#{pid}"}).get("Item")
    return json.loads(item["doc"]) if item else None


def put_plan(doc: dict):
    _table().put_item(Item={"pk": f"plan#{doc['id']}", "doc": json.dumps(doc)})


def put_key(api_key: str, name: str):
    _table().put_item(Item={"pk": f"key#{api_key}", "name": name or "",
                            "created_at": datetime.now(timezone.utc).isoformat(), "uses": 0})


def use_key(api_key: str) -> bool:
    if not api_key or not api_key.startswith("fd_"):
        return False
    try:
        _table().update_item(Key={"pk": f"key#{api_key}"}, UpdateExpression="ADD uses :one",
                             ConditionExpression="attribute_exists(pk)",
                             ExpressionAttributeValues={":one": 1})
        return True
    except Exception:
        return False


def create_schedule(name: str, when: datetime, payload: dict) -> bool:
    global _sched
    try:
        if _sched is None:
            _sched = boto3.client("scheduler")
        _sched.create_schedule(
            Name=name[:64],
            ScheduleExpression=f"at({when:%Y-%m-%dT%H:%M:%S})",
            ScheduleExpressionTimezone="UTC",
            FlexibleTimeWindow={"Mode": "OFF"},
            Target={"Arn": os.environ["FUNCTION_ARN"], "RoleArn": os.environ["SCHEDULER_ROLE_ARN"],
                    "Input": json.dumps(payload)},
            ActionAfterCompletion="DELETE",
        )
        return True
    except Exception as e:  # plan still completes
        print(f"scheduler error: {e}")
        return False


def now_ms() -> int:
    return int(time.time() * 1000)
