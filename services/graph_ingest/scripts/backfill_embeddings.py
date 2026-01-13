import argparse
import os
from typing import List, Optional

import requests
from neo4j import GraphDatabase


def embed_text(text: str) -> Optional[List[float]]:
    if not text:
        return None
    base_url = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
    model = os.getenv("EMBEDDING_MODEL", "nomic-embed-text")
    resp = requests.post(
        f"{base_url}/api/embeddings",
        json={"model": model, "prompt": text},
        timeout=30,
    )
    resp.raise_for_status()
    data = resp.json()
    embedding = data.get("embedding")
    return embedding if isinstance(embedding, list) else None


def backfill(label: str, limit: int) -> int:
    host = os.getenv("NEO4J_HOST", "localhost")
    port = os.getenv("NEO4J_PORT", "7687")
    user = os.getenv("NEO4J_USER", "neo4j")
    password = os.getenv("NEO4J_PASSWORD", "ontexa_secure_password")
    uri = f"bolt://{host}:{port}"
    driver = GraphDatabase.driver(uri, auth=(user, password))
    model = os.getenv("EMBEDDING_MODEL", "nomic-embed-text")

    total = 0
    with driver.session() as session:
        rows = session.run(
            f"""
            MATCH (n:{label})
            WHERE n.embedding IS NULL
            RETURN n
            LIMIT $limit
            """,
            {"limit": limit},
        ).data()
        for row in rows:
            node = row.get("n")
            text = " ".join([node.get("title", ""), node.get("summary", "")]).strip()
            if not text:
                continue
            embedding = embed_text(text)
            if embedding is None:
                continue
            if label == "Paper":
                session.run(
                    """
                    MATCH (n:Paper {pmid: $id})
                    SET n.embedding = $embedding,
                        n.embedding_model = $model
                    """,
                    {"id": node.get("pmid"), "embedding": embedding, "model": model},
                )
            else:
                session.run(
                    """
                    MATCH (n:Dataset {external_id: $id})
                    SET n.embedding = $embedding,
                        n.embedding_model = $model
                    """,
                    {"id": node.get("external_id"), "embedding": embedding, "model": model},
                )
            total += 1

    driver.close()
    return total


def main() -> None:
    parser = argparse.ArgumentParser(description="Backfill embeddings for Paper/Dataset nodes.")
    parser.add_argument("--label", choices=["Paper", "Dataset"], required=True)
    parser.add_argument("--limit", type=int, default=500)
    args = parser.parse_args()

    count = backfill(args.label, args.limit)
    print(f"✅ Backfilled {count} {args.label} embeddings")


if __name__ == "__main__":
    main()
