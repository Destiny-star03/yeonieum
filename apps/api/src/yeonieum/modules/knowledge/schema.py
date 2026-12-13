"""Retired excerpt approvals from the first AI guide (P-05). The 2026-12-13 search reads files
directly under library permissions; the table stays so earlier approval records are kept."""

SCHEMA = """
CREATE TABLE IF NOT EXISTS knowledge_approvals (
 document_id TEXT PRIMARY KEY REFERENCES documents(id), approval_id TEXT NOT NULL UNIQUE,
 version INTEGER NOT NULL, revision INTEGER NOT NULL, excerpt TEXT NOT NULL,
 valid_until TEXT NOT NULL, approved_by TEXT NOT NULL REFERENCES users(id),
 approved_at TEXT NOT NULL, revoked_at TEXT,
 FOREIGN KEY(document_id,version) REFERENCES document_versions(document_id,version)
);
"""

# C-26 / C-42: summary jobs for the team PC worker. Rows are short-lived (pruned after an hour);
# the question has already been checked for personal identifiers.
JOB_SCHEMA = """
CREATE TABLE IF NOT EXISTS ai_jobs (
 id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id),
 document_id TEXT NOT NULL REFERENCES documents(id), version INTEGER NOT NULL,
 question TEXT NOT NULL, status TEXT NOT NULL CHECK(status IN ('queued','done','failed')),
 result TEXT, created_at TEXT NOT NULL, finished_at TEXT
);
CREATE INDEX IF NOT EXISTS ai_jobs_created ON ai_jobs(created_at);
CREATE TABLE IF NOT EXISTS ai_worker_status (
 id TEXT PRIMARY KEY, model TEXT NOT NULL, ready INTEGER NOT NULL, seen_at TEXT NOT NULL
);
"""
