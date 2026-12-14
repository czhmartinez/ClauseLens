"""Isolated local bootstrap with authored public-example rules and a new admin."""
from __future__ import annotations
import getpass
import json
import os
import secrets
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / ".clauselens"
STATE.mkdir(mode=0o700, exist_ok=True)
KEY = STATE / "jwt"
if not KEY.exists():
    with os.fdopen(os.open(KEY,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),"w") as f:
        f.write(secrets.token_hex(32))
os.environ["DATABASE_URL"] = f"sqlite:///{STATE / 'local.sqlite3'}"
os.environ["JWT_SECRET"] = KEY.read_text().strip()
os.environ.setdefault("ENVIRONMENT", "local")
os.environ.setdefault("AGENT_MODE","off")
os.environ.setdefault("NER_MODEL_DOWNLOAD","false")

def create_db(user: str, password: str) -> None:
    from sqlalchemy import select
    from app.core.security import hash_password
    from app.db import SessionLocal, engine
    from app.knowledge.rule_loader import import_contract_types, import_rule_base_incremental
    from app.models import UserAccount
    from app.models.base import Base
    from app.schema_local import upgrade_local_contract_schema
    Base.metadata.create_all(engine)
    upgrade_local_contract_schema(engine)
    with SessionLocal() as db:
        if db.scalar(select(UserAccount.id).where(UserAccount.name==user)) is None:
            if len(password)<12:
                raise SystemExit("Choose a unique admin password (12 characters minimum).")
            db.add(UserAccount(name=user,role="管理员",password_hash=hash_password(password)))
            db.commit()
        import_rule_base_incremental(db,json.loads((ROOT/"data/rules/rule_base.json").read_text()))
        import_contract_types(db,json.loads((ROOT/"data/rules/ctype_index.json").read_text()))

if __name__=="__main__":
    from sqlalchemy import select
    from app.db import SessionLocal, engine
    from app.models import UserAccount
    from app.models.base import Base
    Base.metadata.create_all(engine)
    user=os.getenv("CLAUSELENS_ADMIN") or "local-admin"
    with SessionLocal() as db:
        exists = db.scalar(select(UserAccount.id).where(UserAccount.name==user)) is not None
    pw = "" if exists else os.getenv("CLAUSELENS_ADMIN_PASSWORD") or getpass.getpass("Set local admin password: ")
    create_db(user,pw)
    import uvicorn
    uvicorn.run("app.main:app",host="127.0.0.1",port=int(os.getenv("CLAUSELENS_BACKEND_PORT","8008")))
