#!/usr/bin/env python3
"""
OnTexa Ontology Converter

Converts OBO format ontologies to JSONL format for Aho-Corasick matching.
Supports MONDO, UBERON, and GO ontologies.
"""

import json
import re
from pathlib import Path
from typing import Dict, List, Set
import sys


def parse_obo_file(obo_path: Path) -> List[Dict]:
    """
    Parse OBO format file and extract concepts with synonyms.

    Args:
        obo_path: Path to .obo file

    Returns:
        List of concept dictionaries
    """
    concepts = []
    current_term = {}
    in_term = False

    with open(obo_path, 'r', encoding='utf-8') as f:
        for line in f:
            line = line.strip()

            # Start of new term
            if line == "[Term]":
                if current_term and current_term.get('id') and current_term.get('name'):
                    concepts.append(current_term)
                current_term = {
                    'synonyms': set()
                }
                in_term = True
                continue

            # End of term
            if line == "" or line.startswith("["):
                if current_term and current_term.get('id') and current_term.get('name'):
                    concepts.append(current_term)
                current_term = {}
                in_term = False
                continue

            if not in_term:
                continue

            # Parse ID
            if line.startswith("id:"):
                current_term['id'] = line.split("id:", 1)[1].strip()

            # Parse name
            elif line.startswith("name:"):
                current_term['name'] = line.split("name:", 1)[1].strip()

            # Parse synonyms
            elif line.startswith("synonym:"):
                # Extract synonym text between quotes
                match = re.search(r'"([^"]+)"', line)
                if match:
                    synonym = match.group(1)
                    current_term['synonyms'].add(synonym)

    # Add last term if exists
    if current_term and current_term.get('id') and current_term.get('name'):
        concepts.append(current_term)

    return concepts


def convert_to_jsonl(concepts: List[Dict], ontology_name: str, output_path: Path):
    """
    Convert concepts to JSONL format.

    Args:
        concepts: List of concept dictionaries
        ontology_name: Name of ontology (e.g., "MONDO", "UBERON", "GO")
        output_path: Output JSONL file path
    """
    with open(output_path, 'w', encoding='utf-8') as f:
        for concept in concepts:
            # Convert synonyms set to list
            synonyms_list = list(concept['synonyms']) if concept.get('synonyms') else []

            # Add name as first synonym if not already present
            if concept['name'] not in synonyms_list:
                synonyms_list.insert(0, concept['name'])

            entry = {
                'id': concept['id'],
                'name': concept['name'],
                'ontology': ontology_name,
                'synonyms': synonyms_list
            }

            f.write(json.dumps(entry) + '\n')


def main():
    """Main conversion function."""
    # Determine base directory
    if len(sys.argv) > 1:
        onto_dir = Path(sys.argv[1])
    else:
        onto_dir = Path("/home/vsam/ontexa/infra/ontologies")

    onto_dir.mkdir(parents=True, exist_ok=True)

    print("=== OnTexa Ontology Converter ===")
    print(f"Source directory: {onto_dir}")
    print()

    conversions = [
        ("mondo.obo", "mondo.jsonl", "MONDO"),
        ("uberon.obo", "uberon.jsonl", "UBERON"),
        ("go.obo", "go.jsonl", "GO")
    ]

    for obo_file, jsonl_file, ontology_name in conversions:
        obo_path = onto_dir / obo_file
        jsonl_path = onto_dir / jsonl_file

        if not obo_path.exists():
            print(f"⚠️  Skipping {ontology_name}: {obo_file} not found")
            continue

        print(f"[{ontology_name}] Parsing {obo_file}...")
        concepts = parse_obo_file(obo_path)

        print(f"[{ontology_name}] Found {len(concepts)} concepts")

        print(f"[{ontology_name}] Writing to {jsonl_file}...")
        convert_to_jsonl(concepts, ontology_name, jsonl_path)

        # Calculate file size
        size_mb = jsonl_path.stat().st_size / (1024 * 1024)
        print(f"✓ {ontology_name} converted: {len(concepts)} concepts, {size_mb:.2f} MB")
        print()

    print("=== Conversion Complete ===")
    print(f"JSONL files saved to: {onto_dir}")
    print()
    print("Next step: Update .env with ontology paths:")
    print(f"  ONTOLOGY_DICTS={onto_dir}/mondo.jsonl,{onto_dir}/uberon.jsonl,{onto_dir}/go.jsonl")


if __name__ == "__main__":
    main()
