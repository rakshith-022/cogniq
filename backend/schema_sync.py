"""
COGNIQ - lightweight schema synchronisation.

WHY THIS EXISTS (a real bug this project hit):
    `Base.metadata.create_all()` only creates tables that don't exist yet. It
    never alters an existing table. So when a new version of the code added a
    column (e.g. exams.course_id) and someone ran it against the cogniq.db
    created by an older version, every query touching that table failed with
    "no such column" - exam creation and listing both returned HTTP 500.

WHAT IT DOES (runs at every startup, idempotent):
    * adds any model column missing from an existing table (ALTER TABLE ... ADD
      COLUMN, nullable, with the model's scalar default so existing rows are
      sane), and
    * creates any model index missing from an existing table.

WHAT IT DELIBERATELY DOES NOT DO:
    It never drops, renames, or retypes anything, and doesn't add foreign-key
    constraints to pre-existing tables. For those kinds of changes, or for a
    production PostgreSQL deployment under change control, use a real
    migration tool (Alembic). This covers the common additive case safely.
"""
import logging
from typing import List

from sqlalchemy import inspect, text

log = logging.getLogger("cogniq.schema")


def _default_literal(column, dialect_name: str):
    default = column.default
    if default is None or not getattr(default, "is_scalar", False):
        return None
    value = default.arg
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, str):
        return "'" + value.replace("'", "''") + "'"
    return None  # enums, callables, etc.: leave NULL


def _q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def sync_schema(engine, metadata) -> List[str]:
    """Bring existing tables up to date with the models. Returns actions taken."""
    actions: List[str] = []
    inspector = inspect(engine)
    existing_tables = set(inspector.get_table_names())

    for table in metadata.sorted_tables:
        if table.name not in existing_tables:
            continue  # create_all() just made it, complete with indexes
        have = {c["name"] for c in inspector.get_columns(table.name)}
        for column in table.columns:
            if column.name in have:
                continue
            col_type = column.type.compile(dialect=engine.dialect)
            sql = f"ALTER TABLE {_q(table.name)} ADD COLUMN {_q(column.name)} {col_type}"
            literal = _default_literal(column, engine.dialect.name)
            if literal is not None:
                sql += f" DEFAULT {literal}"
            try:
                with engine.begin() as conn:
                    conn.execute(text(sql))
                actions.append(f"added column {table.name}.{column.name}")
                log.warning("Schema sync: added missing column %s.%s", table.name, column.name)
            except Exception as exc:  # never block startup on a sync problem
                log.error("Schema sync: could not add %s.%s: %s", table.name, column.name, exc)

    inspector = inspect(engine)  # refresh after DDL
    for table in metadata.sorted_tables:
        if table.name not in existing_tables:
            continue
        have_idx = {i["name"] for i in inspector.get_indexes(table.name)}
        for index in table.indexes:
            if index.name in have_idx:
                continue
            try:
                index.create(bind=engine, checkfirst=True)
                actions.append(f"created index {index.name}")
                log.info("Schema sync: created index %s", index.name)
            except Exception as exc:
                log.error("Schema sync: could not create index %s: %s", index.name, exc)

    return actions
