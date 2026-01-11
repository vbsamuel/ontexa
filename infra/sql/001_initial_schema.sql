CREATE TABLE IF NOT EXISTS questions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    question_text TEXT NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    status VARCHAR(50) DEFAULT 'pending'
);
CREATE TABLE IF NOT EXISTS datasets (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    accession VARCHAR(100) UNIQUE NOT NULL,
    title TEXT,
    organism VARCHAR(100),
    sample_count INTEGER,
    platform VARCHAR(100),
    raw_json JSONB,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS dataset_scores (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    dataset_id UUID REFERENCES datasets(id),
    question_id UUID REFERENCES questions(id),
    relevance FLOAT,
    total_score FLOAT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_datasets_accession ON datasets(accession);
CREATE INDEX IF NOT EXISTS idx_scores_dataset ON dataset_scores(dataset_id);
CREATE INDEX IF NOT EXISTS idx_scores_question ON dataset_scores(question_id);
