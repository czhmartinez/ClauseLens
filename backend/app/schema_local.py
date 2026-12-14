"""Additive schema updates for the standalone SQLite bootstrap."""
from sqlalchemy import inspect
from sqlalchemy.engine import Engine


def upgrade_local_contract_schema(engine: Engine) -> None:
    """Add v1 receipt columns to SQLite builds initialized with create_all."""
    with engine.begin() as connection:
        if connection.dialect.name != "sqlite":
            return
        columns = {column["name"] for column in inspect(connection).get_columns("contract")}
        if "upstream_key" not in columns:
            connection.exec_driver_sql("ALTER TABLE contract ADD COLUMN upstream_key VARCHAR(64)")
        if "upstream_submission" not in columns:
            connection.exec_driver_sql("ALTER TABLE contract ADD COLUMN upstream_submission JSON")
        connection.exec_driver_sql(
            "CREATE UNIQUE INDEX IF NOT EXISTS ix_contract_upstream_key ON contract (upstream_key)"
        )
