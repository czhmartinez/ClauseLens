"""Replay a synthetic purchase reconciliation against a local ClauseLens instance."""
from __future__ import annotations

import argparse
from decimal import Decimal
from getpass import getpass
import json
import os
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import httpx

SAMPLES = Path(__file__).resolve().parents[2] / "samples" / "submission"
CONTRACT = SAMPLES / "purchase-agreement.txt"
AWARD = SAMPLES / "采购定标单.txt"


def main() -> None:
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--base-url", default="http://127.0.0.1:8008")
    args.add_argument("--username", default="local-admin")
    a = args.parse_args()
    url = urlsplit(a.base_url)
    if (url.scheme not in {"http", "https"} or url.hostname not in {"127.0.0.1", "localhost", "::1"}
            or url.username or url.password or url.query or url.fragment):
        args.error("Use a loopback instance for this synthetic replay.")
    with httpx.Client(base_url=a.base_url, timeout=25, trust_env=False) as client:
        def expect(method: str, path: str, code: int, **options):
            result = client.request(method, path, **options)
            if result.status_code != code:
                raise SystemExit(f"{method} {path}: expected {code}, got {result.status_code}")
            return result.json()

        login = expect("POST", "/auth/login", 200, json={
            "username": a.username,
            "password": os.getenv("CLAUSELENS_DEMO_PASSWORD") or getpass("Local ClauseLens password: "),
        })
        client.headers["Authorization"] = "Bearer " + login["access_token"]
        version = expect("GET", "/integration/v1/capabilities", 200)["data_notice_version"]
        record = "SUBMISSION-DEMO-" + uuid4().hex[:10]
        cases = []
        for seq, approval in enumerate((12500, 12000), 1):
            payload = {
                "source": {"system": "synthetic-demo", "record_id": record, "revision": str(seq)},
                "document": {"kind": "text", "filename": CONTRACT.name, "text": CONTRACT.read_text(encoding="utf-8")},
                "contract_type": "采购合同",
                "sensitivity": "standard",
                "data_notice_accepted": True,
                "data_notice_version": version,
                "approval_fields": {
                    "contract_company": "示例装备有限公司", "supplier": "示例配件有限公司",
                    "contract_name": "虚构设备采购合同", "contract_no": "DEMO-PO-001", "contract_amount": str(approval),
                },
            }
            submitted = expect("POST", "/integration/v1/contracts", 201, json=payload)
            cid = submitted["contract_id"]
            if submitted.get("review_id") is not None:
                raise AssertionError("Intake should not trigger review")
            expect("POST", f"/contracts/{cid}/attachments", 200, files={
                "file": (AWARD.name, AWARD.read_bytes(), "text/plain")
            })
            shown = expect("GET", f"/contracts/{cid}/attachments", 200)
            amount = next(row for row in shown["form_alignment"]["rows"] if row["key"] == "contract_amount")
            if amount["status"] != ("不一致" if seq == 1 else "一致"):
                raise AssertionError(f"Unexpected amount comparison: {amount}")
            expected = {"表单": Decimal(approval), "合同": Decimal(12000), "附件": Decimal(12000)}
            actual = {p["side"]: Decimal(p["value"].replace(",", "")) for p in amount["parties"] if p["value"]}
            if actual != expected:
                raise AssertionError(f"Incorrect evidence values: {amount}")
            replay = expect("POST", "/integration/v1/contracts", 200, json=payload)
            if not replay["replayed"] or replay["contract_id"] != cid:
                raise AssertionError("The same source revision did not replay idempotently")
            cases.append({"revision": seq, "open_path": submitted["open_path"],
                          "comparison": amount["status"], "approval": approval,
                          "contract": 12000, "attachment": 12000, "replay": True})
        print(json.dumps({"synthetic": True, "model_calls": 0, "checks": cases}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
