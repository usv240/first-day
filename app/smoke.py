"""Local smoke test: runs the full pipeline in-process against real Bedrock.
No DynamoDB and no Scheduler: the store is an in-memory dict.

    cd app && python smoke.py
"""
import json
import os
import sys

os.environ.setdefault("AWS_REGION", "us-west-2")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-2")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import store  # noqa: E402

MEM = {}
store.get_plan = lambda pid: json.loads(json.dumps(MEM.get(pid)))
store.put_plan = lambda doc: MEM.__setitem__(doc["id"], json.loads(json.dumps(doc)))

import handler  # noqa: E402

SAMPLE = ("Mi bebé Sofía tiene 14 semanas. En casa siempre duerme boca abajo porque así se calma, "
          "y la envolvemos en una mantita. Empieza en la guardería el lunes.")

if __name__ == "__main__":
    text = sys.argv[1] if len(sys.argv) > 1 else SAMPLE
    store.put_plan(handler.new_doc("smoke001", text))
    doc = handler.run_pipeline("smoke001", schedule=False)
    print(json.dumps(doc, ensure_ascii=False, indent=2))
    print("\nSTATUS", doc["status"], "| RISK", (doc["risk"] or {}).get("level"),
          "| GUARD", doc["guard"], "| TOTAL MS", doc["timings_ms"]["total"])
    sys.exit(0 if doc["status"] == "done" else 1)
