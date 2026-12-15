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
