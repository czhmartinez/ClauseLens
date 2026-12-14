import io
from pathlib import Path

from fastapi.testclient import TestClient
from openpyxl import Workbook
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.core.security import create_access_token
from app.db import get_db
from app.knowledge.rule_tabular import read_rule_sheet
from app.main import create_app
from app.models import Base, Rule, UserAccount

ASSETS = Path(__file__).resolve().parents[2] / "frontend/public"
HEADER = "category_id,category_name,rule_id,name,condition,judge_method,severity\n"


def test_shipped_templates_and_localized_csv():
    for ext in ("csv", "xlsx"):
        name = f"rule-import-template.{ext}"
        row = read_rule_sheet(name, (ASSETS/name).read_bytes())["categories"][0]["rules"][0]
        assert row["rule_id"] == "sample-01"
        assert row["judge_method"] == "确定性" and row["severity"] == "中"
    zh = ("分类编码,分类名称,规则编号,规则名称,规则原文,判定方式,严重度\r\n"
          'qa,演示,qa-01,核对,"包含逗号,\n和换行",混合,高\r\n')
    assert read_rule_sheet("cn.csv", zh.encode("gb18030"))["categories"][0]["rules"][0]["condition"] == "包含逗号,\n和换行"


def test_api_import_permissions_atomic_validation_and_modes():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        db.add_all([UserAccount(name="qa-admin", role="管理员"), UserAccount(name="qa-reader", role="业务")])
        db.commit()
    def database():
        with Session(engine) as db:
            yield db
    app = create_app()
    app.dependency_overrides[get_db] = database
    admin = {"Authorization": "Bearer " + create_access_token("qa-admin", "管理员")}
    viewer = {"Authorization": "Bearer " + create_access_token("qa-reader", "业务")}
    with TestClient(app) as c:
        url = "/rules/import-table"
        def upload(fn, raw, mode="incremental", headers=admin):
            return c.post(url, files={"file": (fn, raw)}, data={"mode": mode}, headers=headers)
        good = (HEADER + "demo,Demo,d-01,First,Check the terms.,Deterministic,Medium\n").encode()
        assert upload("demo.csv", good, headers=viewer).status_code == 403
        bad = good + b"demo,Demo,d-02,Bad,Check the dates.,unknown,High\n"
        response = upload("demo.csv", bad)
        assert response.status_code == 422 and response.json()["detail"]["row"] == 3
        with Session(engine) as db:
            assert db.scalars(select(Rule)).all() == []
        assert upload("demo.csv", good).json()["rules_added"] == 1
        assert upload("demo.csv", good.replace(b"First", b"Changed")).json()["rules_added"] == 0
        w = Workbook()
        w.active.append(HEADER.strip().split(","))
        w.active.append(["demo","Demo","d-01","Replacement","Check new dates.","Hybrid","Low"])
        data = io.BytesIO(); w.save(data)
        assert upload("demo.xlsx", data.getvalue(), "overwrite").json()["rules"] == 1
        with Session(engine) as db:
            assert db.get(Rule,"d-01").name == "Replacement"
        w.active["E2"] = "=1+1"
        data = io.BytesIO(); w.save(data)
        assert upload("demo.xlsx", data.getvalue()).json()["detail"]["code"] == "unsupported_cell"
        assert upload("fake.xlsx", b"not a workbook").status_code == 422
        assert upload("legacy.xls", b"x").status_code == 422
        assert upload("too-large.csv", b"a" * (2*1024*1024+1)).json()["detail"]["code"] == "sheet_too_large"
        old = read_rule_sheet("demo.csv", good.replace(b"d-01", b"d-02"))
        assert c.post("/rules/import", headers=admin, json={"data": old}).json()["rules_added"] == 1
