"""Additive AI drafting tables. Templates point at a document version; drafts belong to one user."""

SCHEMA = """
CREATE TABLE IF NOT EXISTS ai_templates (
 id TEXT PRIMARY KEY, document_id TEXT NOT NULL REFERENCES documents(id), version INTEGER NOT NULL,
 title TEXT NOT NULL, outline TEXT NOT NULL, char_count INTEGER NOT NULL,
 created_by TEXT NOT NULL REFERENCES users(id), created_at TEXT NOT NULL,
 removed_at TEXT, removed_by TEXT REFERENCES users(id)
);
CREATE UNIQUE INDEX IF NOT EXISTS ai_template_active ON ai_templates(document_id) WHERE removed_at IS NULL;
CREATE TABLE IF NOT EXISTS ai_template_chunks (
 template_id TEXT NOT NULL REFERENCES ai_templates(id), seq INTEGER NOT NULL,
 heading TEXT NOT NULL, body TEXT NOT NULL, PRIMARY KEY(template_id,seq)
);
CREATE TABLE IF NOT EXISTS ai_drafts (
 id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id), title TEXT NOT NULL,
 content TEXT NOT NULL, instructions TEXT NOT NULL, template_ids TEXT NOT NULL,
 prompt TEXT NOT NULL, model TEXT NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('queued','running','done','failed','canceled')),
 output TEXT NOT NULL DEFAULT '', error TEXT NOT NULL DEFAULT '',
 created_at TEXT NOT NULL, started_at TEXT, finished_at TEXT, deleted_at TEXT
);
CREATE INDEX IF NOT EXISTS ai_drafts_queue ON ai_drafts(status,created_at);
CREATE INDEX IF NOT EXISTS ai_drafts_owner ON ai_drafts(user_id,created_at);
"""
