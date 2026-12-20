-- SPDX-FileCopyrightText: 2026 OpenEPI contributors
-- SPDX-License-Identifier: AGPL-3.0-only
--
-- 0005: provision embeddings for semantic search (pgvector). 1024 dimensions matches the
-- default model (D-22, Qwen3-Embedding-0.6B). Rows are kept per model, so changing the model
-- re-embeds into new rows without losing the old ones mid-way.

CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE provision_embedding (
    provision_id  uuid NOT NULL REFERENCES provision(id),
    model         text NOT NULL CHECK (model <> ''),
    version_id    uuid NOT NULL REFERENCES document_version(id),
    embedding     vector(1024) NOT NULL,
    created_at    timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (provision_id, model)
);

CREATE INDEX provision_embedding_version ON provision_embedding (version_id, model);
CREATE INDEX provision_embedding_hnsw ON provision_embedding USING hnsw (embedding vector_cosine_ops);

GRANT SELECT, INSERT, UPDATE, DELETE ON provision_embedding TO openepi_app;

ALTER TABLE provision_embedding ENABLE ROW LEVEL SECURITY;
CREATE POLICY provision_embedding_visible ON provision_embedding TO openepi_app
    USING (EXISTS (SELECT 1 FROM document_version v WHERE v.id = version_id));
