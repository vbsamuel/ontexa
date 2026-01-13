import argparse
import json
from pathlib import Path


def parse_obo(path: Path):
    current = None
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line or line.startswith("!"):
                continue
            if line == "[Term]":
                if current:
                    yield current
                current = {"synonyms": []}
                continue
            if current is None:
                continue
            if line.startswith("id:"):
                current["id"] = line.split("id:", 1)[1].strip()
            elif line.startswith("name:"):
                current["name"] = line.split("name:", 1)[1].strip()
            elif line.startswith("synonym:"):
                parts = line.split("synonym:", 1)[1].strip()
                if parts.startswith('"'):
                    end = parts.find('"', 1)
                    if end > 1:
                        current["synonyms"].append(parts[1:end])
            elif line.startswith("alt_id:"):
                current.setdefault("synonyms", []).append(line.split("alt_id:", 1)[1].strip())
    if current:
        yield current


def main() -> None:
    parser = argparse.ArgumentParser(description="Convert OBO to ontology JSONL.")
    parser.add_argument("--obo", required=True, help="Path to .obo file")
    parser.add_argument("--ontology", required=True, help="Ontology short name (e.g., MONDO)")
    parser.add_argument("--out", required=True, help="Output JSONL path")
    args = parser.parse_args()

    out_path = Path(args.out)
    with out_path.open("w", encoding="utf-8") as handle:
        for term in parse_obo(Path(args.obo)):
            if not term.get("id") or not term.get("name"):
                continue
            record = {
                "id": term["id"],
                "name": term["name"],
                "ontology": args.ontology,
                "synonyms": term.get("synonyms", []),
            }
            handle.write(json.dumps(record, ensure_ascii=True) + "\n")


if __name__ == "__main__":
    main()
