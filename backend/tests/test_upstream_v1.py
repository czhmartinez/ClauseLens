"""Isolated upstream contract tests. Run from backend with no model providers configured."""

import base64
from copy import deepcopy

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.contracts import DATA_NOTICE_VERSION
from app.core.security import create_access_token
from app.main import create_app
from app.models import Base, Contract, UserAccount
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

import pytest


@pytest.fixture()
def integration(monkeypatch):
    from app.config import get_settings
    from app.db import get_db
    from app.core import user_center, yonyou_form

    def unavailable(*args, **kwargs):
        raise AssertionError("Vendor endpoints must not be called by generic intake")

    settings = get_settings()
    monkeypatch.setattr(settings, "legacy_upstream_adapter_enabled", False)
    monkeypatch.setattr(settings, "semantic_gate_enabled", False)
    for name in ("local_provider", "domestic_provider", "frontier_provider"):
        monkeypatch.setattr(getattr(settings, name), "enabled", False)
    monkeypatch.setattr(user_center, "exchange_ticket", unavailable)
    monkeypatch.setattr(yonyou_form, "query_form", unavailable)

    database = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(database)
    with Session(database) as db:
        db.add_all([UserAccount(name="integration-a", role="业务"), UserAccount(name="integration-b", role="业务")])
        db.commit()

    app = create_app()

    def database_dependency():
        with Session(database) as db:
            yield db

    app.dependency_overrides[get_db] = database_dependency
    a = {"Authorization": f"Bearer {create_access_token('integration-a', '业务')}"}
    b = {"Authorization": f"Bearer {create_access_token('integration-b', '业务')}"}
    with TestClient(app) as c:
        yield c, a, b, database
    database.dispose()


def submission(system="workflow-a", revision="1"):
    return {
        "source": {"system": system, "record_id": "TEST-42", "revision": revision},
        "document": {"kind": "text", "filename": "demo.txt", "text": "示例服务合同\n本合同仅用于接口测试。"},
        "sensitivity": "standard",
        "data_notice_version": DATA_NOTICE_VERSION,
        "data_notice_accepted": True,
        "approval_fields": {"contract_no": "TEST-42", "supplier": "Example Supplier Inc."},
    }


def test_import_replay_conflict_and_isolation(integration):
    client, a, b, engine = integration
    url = "/integration/v1/contracts"
    body = submission()
    assert client.post(url, json=body).status_code in {401, 403}
    cap = client.get("/integration/v1/capabilities", headers=a)
    assert cap.status_code == 200 and cap.json()["version"] == "1"
    assert cap.json()["auto_review"] is False
    created = client.post(url, json=body, headers=a)
    assert created.status_code == 201, created.text
    first = created.json()
    assert first["review_id"] is None and first["status"] == "imported"
    assert first["open_path"] == f"/intake?contract={first['contract_id']}"
    again = client.post(url, json=body, headers=a)
    assert again.status_code == 200, again.text
    assert again.json()["contract_id"] == first["contract_id"] and again.json()["replayed"] is True
    bad = deepcopy(body)
    bad["document"]["text"] += "\nAn edited clause."
    assert client.post(url, json=bad, headers=a).status_code == 409
    rev = client.post(url, json=submission(revision="2"), headers=a)
    assert rev.status_code == 201 and rev.json()["contract_id"] != first["contract_id"]
    second_system = client.post(url, json=submission("workflow-b"), headers=a)
    second_user = client.post(url, json=body, headers=b)
    assert second_system.status_code == 201 and second_user.status_code == 201
    assert len({first["contract_id"], rev.json()["contract_id"], second_system.json()["contract_id"],
                second_user.json()["contract_id"]}) == 4
    assert client.get(f"/contracts/{first['contract_id']}", headers=b).status_code in {403, 404}
    assert client.post("/integration/forms/query", json={}, headers=a).status_code == 404
    with Session(engine) as db:
        results = db.scalars(select(Contract).order_by(Contract.id)).all()
        assert len(results) == 4
        assert results[0].biz_key == results[1].biz_key and results[0].biz_key != results[2].biz_key
        assert results[0].upstream_submission["source"] == body["source"]
        assert results[0].extracted_facts["form_fields"]["supplier"]["value"] == "Example Supplier Inc."


def test_file_and_data_notice_and_no_untrusted_pull(integration):
    client, a, _, engine = integration
    url = "/integration/v1/contracts"
    body = submission()
    body["data_notice_accepted"] = False
    assert client.post(url, json=body, headers=a).status_code == 422
    body["data_notice_accepted"] = True
    body["data_notice_version"] = "outdated"
    assert client.post(url, json=body, headers=a).status_code == 422
    body["data_notice_version"] = DATA_NOTICE_VERSION
    body["document"] = {"kind": "file", "filename": "demo.txt", "file_base64": "not|base64"}
    assert client.post(url, json=body, headers=a).status_code == 422
    body["document"]["file_base64"] = base64.b64encode("示例文件\n这是测试内容。".encode()).decode()
    body["document"]["filename"] = "../demo.txt"
    assert client.post(url, json=body, headers=a).status_code == 422
    body["document"]["filename"] = "demo.txt"
    body["document"]["url"] = "https://invalid.example/should-not-be-read"
    remote = client.post(url, json=body, headers=a)
    assert remote.status_code == 422 and "should-not-be-read" not in remote.text
    del body["document"]["url"]
    result = client.post(url, json=body, headers=a)
    assert result.status_code == 201, result.text
    with Session(engine) as db:
        assert len(db.scalars(select(Contract)).all()) == 1
        assert "这是测试内容" in db.get(Contract, result.json()["contract_id"]).full_text


def test_ingress_sensitivity_can_only_raise(integration):
    client, a, _, _ = integration
    url = "/integration/v1/contracts"
    body = submission()
    body["document"]["text"] = "国家秘密\n密级：绝密\n虚构测试，不含真实秘密。"
    raised = client.post(url, json=body, headers=a)
    assert raised.status_code == 201, raised.text
    assert raised.json()["sensitivity"] == "classified" and raised.json()["sensitivity_raised"]
    body = submission(revision="2")
    body["sensitivity"] = "overseas_sensitive"
    kept = client.post(url, json=body, headers=a)
    assert kept.status_code == 201, kept.text
    assert kept.json()["sensitivity"] == "overseas_sensitive" and not kept.json()["sensitivity_raised"]


def test_upgrade_legacy_sqlite_preserves_data_and_is_repeatable():
    from sqlalchemy import inspect
    from app.schema_local import upgrade_local_contract_schema

    database = create_engine("sqlite://")
    with database.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE contract (id INTEGER PRIMARY KEY, filename TEXT)")
        conn.exec_driver_sql("INSERT INTO contract (id, filename) VALUES (1, 'existing-example.txt')")
    upgrade_local_contract_schema(database)
    upgrade_local_contract_schema(database)
    assert {c["name"] for c in inspect(database).get_columns("contract")} >= {
        "upstream_key", "upstream_submission", "filename",
    }
    with database.connect() as conn:
        assert conn.exec_driver_sql("SELECT filename, upstream_key FROM contract WHERE id=1").one() == ("existing-example.txt", None)
    database.dispose()
