# Graph Ingest Service (PubMed + GEO + SRA)

Ingests open-access metadata into Neo4j via NCBI E-utilities.

## Setup

```bash
cd ~/ontexa/services/graph_ingest
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## Run

```bash
export $(grep -v '^#' ../../.env | xargs)
python main.py --term "lung adenocarcinoma" --limit 200 --sources pubmed,geo,sra --years 10
```

## PubMed abstract/conclusion enrichment

```bash
export PUBMED_EFETCH_ENABLED=true
python main.py --term "lung adenocarcinoma" --limit 200 --sources pubmed --years 10
```

## PMC open-access full text

```bash
export PMC_EFETCH_ENABLED=true
export PMC_EFETCH_LIMIT=20
python main.py --term "lung adenocarcinoma" --limit 200 --sources pubmed --years 10
```

PMC full text will be parsed into `full_text`, `methods`, `results`, `discussion`, and `conclusion` fields when available.

## Embeddings (semantic search)

```bash
export EMBEDDINGS_ENABLED=true
export EMBEDDING_MODEL=nomic-embed-text
python main.py --term "lung adenocarcinoma" --limit 200 --sources pubmed,geo,sra --years 10
```

Backfill existing nodes:

```bash
python scripts/backfill_embeddings.py --label Dataset --limit 500
python scripts/backfill_embeddings.py --label Paper --limit 500
```

## Incremental ingest (rolling window)

```bash
chmod +x scripts/run_incremental.sh
export QUERY_FILE=/home/vsam/ontexa/infra/queries/ingest_terms.txt
export SINCE_DAYS=7
scripts/run_incremental.sh
```

## Ontology normalization (optional)

Provide dictionary files as JSONL and set `ONTOLOGY_DICTS`:

```bash
export ONTOLOGY_DICTS="/path/to/mondo.jsonl,/path/to/uberon.jsonl"
export ONTOLOGY_MATCHER=aho
export ONTOLOGY_MIN_TERM_LEN=3
```

JSONL format (one concept per line):

```json
{"id": "MONDO:0008903", "name": "lung adenocarcinoma", "ontology": "MONDO", "synonyms": ["pulmonary adenocarcinoma"]}
```

Build JSONL dictionaries from OBO:

```bash
python scripts/obo_to_jsonl.py --obo /path/to/mondo.obo --ontology MONDO --out /tmp/mondo.jsonl
python scripts/obo_to_jsonl.py --obo /path/to/uberon.obo --ontology UBERON --out /tmp/uberon.jsonl
```

## Neo4j Schema

Apply constraints/indexes once:

```bash
cat ~/ontexa/infra/neo4j/schema.cypher | docker exec -i ontexa-neo4j-1 cypher-shell -u neo4j -p ontexa_secure_password
```

## Notes
- For higher throughput, set `NCBI_API_KEY` and `NCBI_EMAIL`.
- SRA fields vary; raw JSON is stored in `Dataset.raw_json`.
