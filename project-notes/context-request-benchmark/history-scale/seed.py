"""Create a disposable SQLite history fixture. Usage: seed.py NEW_DIRECTORY."""
import json
import shutil
import sqlite3
import argparse
import time
from contextlib import closing
from pathlib import Path

from cyrene.core.context import ContextStoreRouter
from cyrene.workbench.persistence.schema import _SCHEMA

BASE_NODES = 6280
BASE_MESSAGES = 3677
BATCH = 100_000


def populate(db, sql, count, directory):
    db.execute("CREATE TEMP TABLE IF NOT EXISTS numbers(i INTEGER PRIMARY KEY)")
    db.execute("""WITH RECURSIVE n(i) AS (VALUES(1) UNION ALL SELECT i+1 FROM n WHERE i<?)
                  INSERT OR IGNORE INTO numbers SELECT i FROM n""", (BATCH,))
    for offset in range(0, count, BATCH):
        if shutil.disk_usage(directory).free < 6 * 1024**3:
            raise RuntimeError("Insufficient disk space for fixture")
        db.execute(sql, {"base": offset, "n": min(count - offset, BATCH)})


def seed(directory, scale):
    if scale < 1:
        raise ValueError("Scale must be positive")
    nodes, messages = BASE_NODES * scale, BASE_MESSAGES * scale
    directory.mkdir(parents=True, exist_ok=False)
    with ContextStoreRouter(directory / "context") as router:
        tree = router.create_tree({"role": "system", "content": ""}, tree_id="bench", root_id="root")
        database = router.tree_database_path(tree.id)
    with closing(sqlite3.connect(database, isolation_level=None)) as db:
        # The load is offline and disposable. The normal checkpoint triggers resume
        # before any measured operation. Rebuild derived indexes/counts on first open.
        db.execute("PRAGMA journal_mode=OFF")
        db.execute("PRAGMA synchronous=OFF")
        triggers = db.execute("SELECT name,sql FROM sqlite_schema WHERE type='trigger'").fetchall()
        for name, _ in triggers:
            db.execute('DROP TRIGGER "' + name + '"')
        for name, in db.execute("SELECT name FROM sqlite_schema WHERE name LIKE 'idx_turn_%'").fetchall():
            db.execute('DROP INDEX "' + name + '"')
        db.execute("UPDATE context_nodes SET created_at='1999-01-01T00:00:00+00:00' WHERE node_id='root'")
        db.execute("UPDATE context_checkpoint_nodes SET created_at='1999-01-01T00:00:00+00:00' WHERE node_id='root'")
        populate(db, """INSERT INTO context_nodes SELECT printf('%08d',i+:base),
            CASE WHEN i+:base=1 THEN 'root' ELSE printf('%08d',i+:base-1) END,
            json_object('role',CASE WHEN (i+:base)%2=1 THEN 'user' ELSE 'assistant' END,
                'run_id',printf('r%d',(i+:base+1)/2),'content','x'),1,i+:base+1,'2000-01-01T00:00:00+00:00','2000-01-01T00:00:00+00:00'
            FROM numbers WHERE i<=:n""", nodes - 1, directory)
        for offset in range(1, nodes, BATCH):
            db.execute("""INSERT INTO context_checkpoint_nodes
                SELECT node_id,parent_id,json_remove(value_json,'$.content'),created_at,updated_at
                FROM context_nodes WHERE rowid>? AND rowid<=?""", (offset, offset+BATCH))
        for name, sql in triggers:
            if not name.startswith("turn_event_"):
                db.execute(sql)
    with closing(sqlite3.connect(directory / "workbench.db", isolation_level=None)) as db:
        db.executescript(_SCHEMA)
        db.execute("INSERT INTO workbench_chats VALUES('bench',1,?,'{}','2000-01-01T00:00:00+00:00')",
                   (json.dumps({"kind":"personal-assistant","generatedFiles":[]}),))
        populate(db, """INSERT INTO workbench_chat_messages SELECT 'bench',i+:base,printf('m%d',i+:base),
            json_object('role',CASE WHEN i%2=1 THEN 'user' ELSE 'assistant' END,
                        'content','x','id',printf('m%d',i+:base)) FROM numbers WHERE i<=:n""", messages, directory)
    (directory / "fixture.json").write_text(json.dumps({"nodes": nodes, "messages": messages}))
    (directory / "seed.log").write_text(f"{nodes} nodes, {messages} messages at {time.asctime()}\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--scale", type=int, default=10_000)
    args = parser.parse_args()
    seed(args.directory, args.scale)
