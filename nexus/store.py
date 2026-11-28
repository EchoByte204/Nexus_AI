import sqlite3
import uuid
from contextlib import closing, contextmanager
from pathlib import Path

LATEST_VERSION = "v.version = (SELECT MAX(newer.version) FROM versions newer WHERE newer.source_id = s.id)"

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    username TEXT NOT NULL UNIQUE,
    password TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS local_profile (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
    owner_id TEXT NOT NULL REFERENCES users(id)
);
CREATE TABLE IF NOT EXISTS workspaces (
    id TEXT PRIMARY KEY,
    owner_id TEXT NOT NULL REFERENCES users(id),
    name TEXT NOT NULL,
    created TEXT DEFAULT CURRENT_TIMESTAMP NOT NULL
);
CREATE INDEX IF NOT EXISTS workspaces_owner ON workspaces(owner_id);
CREATE TABLE IF NOT EXISTS conversations (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    is_default INTEGER DEFAULT 0 NOT NULL CHECK(is_default IN (0, 1)),
    created TEXT DEFAULT CURRENT_TIMESTAMP NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS conversations_default ON conversations(workspace_id) WHERE is_default = 1;
CREATE INDEX IF NOT EXISTS conversations_workspace ON conversations(workspace_id, created);
CREATE TABLE IF NOT EXISTS sources (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    UNIQUE(workspace_id, name)
);
CREATE TABLE IF NOT EXISTS versions (
    id TEXT PRIMARY KEY,
    source_id TEXT NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    version INTEGER NOT NULL,
    digest TEXT NOT NULL,
    original BLOB NOT NULL,
    created TEXT DEFAULT CURRENT_TIMESTAMP NOT NULL,
    UNIQUE(source_id, version)
);
CREATE TABLE IF NOT EXISTS ingestion_jobs (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    digest TEXT NOT NULL,
    visual INTEGER NOT NULL,
    original BLOB,
    status TEXT NOT NULL,
    cancel_requested INTEGER NOT NULL DEFAULT 0,
    retryable INTEGER NOT NULL DEFAULT 0,
    result TEXT,
    error TEXT,
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    started TEXT,
    finished TEXT
);
CREATE INDEX IF NOT EXISTS ingestion_queue ON ingestion_jobs(status, created, id);
CREATE INDEX IF NOT EXISTS ingestion_workspace ON ingestion_jobs(workspace_id, created, id);
CREATE UNIQUE INDEX IF NOT EXISTS ingestion_active_file ON ingestion_jobs(workspace_id, name, digest, visual)
    WHERE status IN ('queued', 'running');
CREATE TABLE IF NOT EXISTS chunks (
    id TEXT PRIMARY KEY,
    version_id TEXT NOT NULL REFERENCES versions(id) ON DELETE CASCADE,
    ordinal INTEGER NOT NULL,
    location TEXT NOT NULL,
    body TEXT NOT NULL,
    UNIQUE(version_id, ordinal)
);
CREATE TABLE IF NOT EXISTS passage_vectors (
    chunk_id TEXT NOT NULL REFERENCES chunks(id) ON DELETE CASCADE,
    model_key TEXT NOT NULL,
    vector BLOB NOT NULL,
    PRIMARY KEY(chunk_id, model_key)
);
CREATE TABLE IF NOT EXISTS graph_index (
    version_id TEXT PRIMARY KEY REFERENCES versions(id) ON DELETE CASCADE,
    revision INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS visual_versions (
    version_id TEXT PRIMARY KEY REFERENCES versions(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS graph_links (
    chunk_id TEXT NOT NULL REFERENCES chunks(id) ON DELETE CASCADE,
    left_id TEXT NOT NULL,
    left_label TEXT NOT NULL,
    predicate TEXT NOT NULL,
    right_id TEXT NOT NULL,
    right_label TEXT NOT NULL,
    start INTEGER NOT NULL CHECK(start >= 0),
    end INTEGER NOT NULL CHECK(end > start),
    PRIMARY KEY(chunk_id, left_id, predicate, right_id)
);
CREATE INDEX IF NOT EXISTS graph_links_left ON graph_links(left_id, predicate, right_id);
CREATE INDEX IF NOT EXISTS graph_links_right ON graph_links(right_id);
CREATE TABLE IF NOT EXISTS saved_evidence (
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    chunk_id TEXT NOT NULL REFERENCES chunks(id) ON DELETE CASCADE,
    note TEXT DEFAULT '' NOT NULL,
    created TEXT DEFAULT CURRENT_TIMESTAMP NOT NULL,
    PRIMARY KEY(workspace_id, chunk_id)
);
CREATE INDEX IF NOT EXISTS saved_evidence_chunk ON saved_evidence(chunk_id);
CREATE TABLE IF NOT EXISTS exchanges (
    id INTEGER PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    conversation_id TEXT REFERENCES conversations(id) ON DELETE CASCADE,
    follow_up_to INTEGER REFERENCES exchanges(id) ON DELETE SET NULL,
    question TEXT NOT NULL,
    mode TEXT NOT NULL,
    strategy TEXT DEFAULT 'bm25' NOT NULL,
    evidence_ids TEXT NOT NULL,
    created TEXT DEFAULT CURRENT_TIMESTAMP NOT NULL
);
CREATE INDEX IF NOT EXISTS exchanges_workspace ON exchanges(workspace_id, id);
CREATE TABLE IF NOT EXISTS exchange_contexts (
    exchange_id INTEGER PRIMARY KEY REFERENCES exchanges(id) ON DELETE CASCADE,
    details TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS exchange_chat_replies (
    exchange_id INTEGER PRIMARY KEY REFERENCES exchanges(id) ON DELETE CASCADE,
    reply TEXT NOT NULL,
    model TEXT
);
CREATE TABLE IF NOT EXISTS exchange_answers (
    exchange_id INTEGER PRIMARY KEY REFERENCES exchanges(id) ON DELETE CASCADE,
    status TEXT NOT NULL,
    model TEXT NOT NULL,
    expected_claims INTEGER NOT NULL,
    prompt_tokens INTEGER,
    output_tokens INTEGER
);
CREATE TABLE IF NOT EXISTS answer_claims (
    exchange_id INTEGER NOT NULL REFERENCES exchange_answers(exchange_id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    chunk_id TEXT NOT NULL REFERENCES chunks(id) ON DELETE CASCADE,
    reference TEXT NOT NULL,
    text TEXT NOT NULL,
    quote TEXT NOT NULL,
    PRIMARY KEY(exchange_id, position)
);
CREATE INDEX IF NOT EXISTS answer_claims_chunk ON answer_claims(chunk_id);
CREATE TABLE IF NOT EXISTS model_usage (
    id TEXT PRIMARY KEY,
    workspace_id TEXT REFERENCES workspaces(id) ON DELETE SET NULL,
    purpose TEXT NOT NULL,
    model TEXT NOT NULL,
    status TEXT NOT NULL,
    charge_microusd INTEGER NOT NULL CHECK(charge_microusd >= 0),
    input_tokens INTEGER,
    output_tokens INTEGER,
    latency_ms INTEGER,
    created TEXT DEFAULT CURRENT_TIMESTAMP NOT NULL
);
CREATE TABLE IF NOT EXISTS research_runs (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    question TEXT NOT NULL,
    mode TEXT NOT NULL,
    model TEXT NOT NULL,
    strategy TEXT NOT NULL,
    status TEXT NOT NULL,
    cancel_requested INTEGER NOT NULL DEFAULT 0,
    report TEXT,
    failure TEXT,
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    started TEXT,
    finished TEXT
);
CREATE INDEX IF NOT EXISTS research_queue ON research_runs(status, created, id);
CREATE INDEX IF NOT EXISTS research_workspace ON research_runs(workspace_id, created, id);
CREATE TABLE IF NOT EXISTS research_events (
    id INTEGER PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES research_runs(id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    state TEXT NOT NULL,
    detail TEXT NOT NULL,
    data TEXT NOT NULL,
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS research_trace ON research_events(run_id, id);
CREATE TABLE IF NOT EXISTS research_evidence (
    run_id TEXT NOT NULL REFERENCES research_runs(id) ON DELETE CASCADE,
    chunk_id TEXT NOT NULL REFERENCES chunks(id) ON DELETE CASCADE,
    reference TEXT NOT NULL,
    excerpt TEXT NOT NULL,
    PRIMARY KEY(run_id, reference)
);
"""


class Store:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=10)) as conn:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.executescript(SCHEMA)
        self.owner_id = self.initialize_profile()
        self.initialize_conversations()

    def initialize_conversations(self) -> None:
        with self.connect(write=True) as conn:
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(exchanges)")}
            if "strategy" not in columns:
                conn.execute("ALTER TABLE exchanges ADD COLUMN strategy TEXT DEFAULT 'bm25' NOT NULL")
            if "conversation_id" not in columns:
                conn.execute("ALTER TABLE exchanges ADD COLUMN conversation_id TEXT REFERENCES conversations(id) ON DELETE CASCADE")
            if "follow_up_to" not in columns:
                conn.execute("ALTER TABLE exchanges ADD COLUMN follow_up_to INTEGER REFERENCES exchanges(id) ON DELETE SET NULL")
            conn.execute("CREATE INDEX IF NOT EXISTS exchanges_conversation ON exchanges(conversation_id, id)")
            conn.execute(
                """INSERT OR IGNORE INTO conversations(id, workspace_id, title, is_default)
                   SELECT id, id, 'Main conversation', 1 FROM workspaces""",
            )
            conn.execute("UPDATE exchanges SET conversation_id = workspace_id WHERE conversation_id IS NULL")

    def initialize_profile(self) -> str:
        with self.connect(write=True) as conn:
            profile = conn.execute("SELECT owner_id FROM local_profile").fetchone()
            if profile:
                return profile["owner_id"]

            owners = conn.execute("SELECT id FROM users LIMIT 2").fetchall()
            if len(owners) == 1:
                owner_id = owners[0]["id"]
            else:
                # Keep legacy profiles separate when their ownership is ambiguous.
                owner_id = uuid.uuid4().hex
                conn.execute(
                    "INSERT INTO users(id, username, password) VALUES (?, ?, '')",
                    (owner_id, f"@local-{owner_id}"),
                )
            conn.execute("INSERT INTO local_profile VALUES (1, ?)", (owner_id,))
            conn.execute(
                """INSERT INTO workspaces(id, owner_id, name)
                   SELECT ?, ?, 'My workspace'
                   WHERE NOT EXISTS (SELECT 1 FROM workspaces WHERE owner_id = ?)""",
                (uuid.uuid4().hex, owner_id, owner_id),
            )
            return owner_id

    @contextmanager
    def connect(self, *, write: bool = False):
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()
