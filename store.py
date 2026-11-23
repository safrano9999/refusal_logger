"""Storage for the write-only MCP tool and the operator's report."""
import hashlib
import json
import os
import re
import time
from pathlib import Path

import sqlalchemy as sa
from sqlalchemy.dialects import mysql, postgresql, sqlite

GENESIS = "0" * 64
FIELDS = ("ts", "user_request_quote", "refused_part", "category",
          "topic_mentioned_by_user", "explicit_request", "reason")


def entry_hash(previous, row):
    payload = json.dumps([row[key] for key in FIELDS], ensure_ascii=False)
    return hashlib.sha256((previous + payload).encode()).hexdigest()


def setting(key, default=""):
    value = os.environ.get("REFUSAL_LOGGER_" + key, default)
    return "" if value == "blank" else value


def sqlite_path():
    return Path(os.getenv("REFUSAL_DB", "refusals.db"))


def make_engine():
    backend = setting("DB_BACKEND", "sqlite")
    if backend == "sqlite":
        return sa.create_engine(sa.URL.create("sqlite", database=str(sqlite_path())),
                                connect_args={"timeout": 30}, hide_parameters=True)
    drivers = {"postgres": "postgresql+psycopg", "mysql": "mysql+pymysql", "mariadb": "mysql+pymysql"}
    if backend not in drivers:
        raise ValueError("Unsupported REFUSAL_LOGGER_DB_BACKEND")
    values = {key: setting("DB_" + key) for key in ("USER", "PASSWORD", "HOST", "PORT", "NAME")}
    if not all(values.values()):
        raise ValueError("Configure the SQL host, port, database, user and password")
    url = sa.URL.create(drivers[backend], username=values["USER"], password=values["PASSWORD"],
                        host=values["HOST"], port=int(values["PORT"]), database=values["NAME"],
                        query={"charset": "utf8mb4"} if backend in ("mysql", "mariadb") else {})
    return sa.create_engine(url, pool_pre_ping=True, hide_parameters=True)


class Store:
    def __init__(self):
        self.engine = make_engine()
        prefix = setting("DB_PREFIX")
        if prefix and not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]{0,29}", prefix):
            raise ValueError("Invalid REFUSAL_LOGGER_DB_PREFIX")
        prefix = prefix + "_" if prefix else ""
        self.meta = sa.MetaData()
        def chain_columns():
            return [sa.Column("id", sa.Integer, primary_key=True, autoincrement=False),
                    sa.Column("prev_hash", sa.String(64), nullable=False),
                    sa.Column("entry_hash", sa.String(64), nullable=False)]
        self.records = sa.Table(prefix + "refusals", self.meta, *chain_columns(),
            sa.Column("ts", sa.Double, nullable=False),
            *(sa.Column(key, sa.Text, nullable=False) for key in ("user_request_quote", "refused_part", "category", "reason")),
            *(sa.Column(key, sa.Integer, nullable=False) for key in ("topic_mentioned_by_user", "explicit_request")))
        self.deleted = sa.Table(prefix + "deletions", self.meta, *chain_columns(),
                                sa.Column("deleted_at", sa.Double, nullable=False))
        self.lock = sa.Table(prefix + "refusal_lock", self.meta, sa.Column("id", sa.Integer, primary_key=True))

    def initialize(self):
        dialect = self.engine.dialect.name
        with self.engine.begin() as conn:
            if dialect == "sqlite":
                conn.exec_driver_sql("BEGIN IMMEDIATE")
            self.meta.create_all(conn)
            if dialect == "mysql":
                insert = mysql.insert(self.lock).values(id=1).on_duplicate_key_update(id=1)
            else:
                module = sqlite if dialect == "sqlite" else postgresql
                insert = module.insert(self.lock).values(id=1).on_conflict_do_nothing()
            conn.execute(insert)
            if dialect == "sqlite":
                # Upgrade the ZIP's unconditional delete trigger in the same transaction.
                table, marker = self.records.name, self.deleted.name
                conn.exec_driver_sql(f'DROP TRIGGER IF EXISTS "{table}_no_delete"')
                conn.exec_driver_sql(f'''CREATE TRIGGER "{table}_no_delete" BEFORE DELETE ON "{table}"
                    WHEN NOT EXISTS (SELECT 1 FROM "{marker}" WHERE id=OLD.id AND
                        prev_hash=OLD.prev_hash AND entry_hash=OLD.entry_hash)
                    BEGIN SELECT RAISE(ABORT, 'missing deletion record'); END''')
                conn.exec_driver_sql(f'''CREATE TRIGGER IF NOT EXISTS "{table}_no_update" BEFORE UPDATE ON "{table}"
                    BEGIN SELECT RAISE(ABORT, 'append-only'); END''')

    def serialize(self, conn):
        # A write to one permanent row serializes appends and admin deletes on all backends.
        conn.execute(self.lock.update().where(self.lock.c.id == 1).values(id=1))

    def append(self, **values):
        row = dict(values, ts=round(time.time(), 3))
        for key in ("topic_mentioned_by_user", "explicit_request"):
            row[key] = int(row[key])
        for key in ("reason", "user_request_quote", "refused_part"):
            row[key] = row[key][:1000]
        with self.engine.begin() as conn:
            self.serialize(conn)
            heads = []
            for table in (self.records, self.deleted):
                head = conn.execute(sa.select(table.c.id, table.c.entry_hash).order_by(table.c.id.desc()).limit(1)).first()
                if head:
                    heads.append(tuple(head))
            last_id, previous = max(heads, default=(0, GENESIS))
            conn.execute(self.records.insert().values(**row, id=last_id+1, prev_hash=previous,
                                                       entry_hash=entry_hash(previous, row)))
            return last_id + 1

    def remove(self, record_id):
        with self.engine.begin() as conn:
            self.serialize(conn)
            match = self.records.c.id == record_id
            row = conn.execute(sa.select(self.records).where(match)).mappings().first()
            if row is None:
                return False
            if entry_hash(row["prev_hash"], row) != row["entry_hash"]:
                raise ValueError("Entry failed integrity check")
            conn.execute(self.deleted.insert().values(id=record_id, prev_hash=row["prev_hash"],
                          entry_hash=row["entry_hash"], deleted_at=time.time()))
            conn.execute(self.records.delete().where(match))
            return True

    def page(self, before, limit):
        query = sa.select(self.records)
        if before is not None:
            query = query.where(self.records.c.id < before)
        with self.engine.connect() as conn:
            return conn.execute(query.order_by(self.records.c.id.desc()).limit(limit)).mappings().all()

    def audit_rows(self):
        # A single SELECT gives the report a consistent snapshot during admin deletion.
        select_live = sa.select(*self.records.c, sa.literal(False).label("deleted"))
        columns = [self.deleted.c[key] if key in self.deleted.c else sa.literal(None).label(key)
                   for key in self.records.c.keys()]
        select_deleted = sa.select(*columns, sa.literal(True).label("deleted"))
        with self.engine.connect() as conn:
            if not sa.inspect(conn).has_table(self.records.name):
                return []
            if not sa.inspect(conn).has_table(self.deleted.name):
                query = select_live.order_by(self.records.c.id)  # Original ZIP schema
            else:
                query = select_live.union_all(select_deleted).order_by("id")
            return conn.execute(query).mappings().all()
