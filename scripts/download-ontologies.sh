#!/bin/bash

# OnTexa Ontology Download Script
# Downloads MONDO, UBERON, and GO ontologies from OBO Foundry

set -e  # Exit on error

ONTO_DIR=/home/vsam/ontexa/infra/ontologies
mkdir -p "$ONTO_DIR"

echo "=== OnTexa Ontology Download ==="
echo "Target directory: $ONTO_DIR"
echo

# MONDO - Disease Ontology
echo "[1/3] Downloading MONDO (Monarch Disease Ontology)..."
curl -L -o "$ONTO_DIR/mondo.obo" \
  "http://purl.obolibrary.org/obo/mondo.obo"
echo "✓ MONDO downloaded: $(wc -l < "$ONTO_DIR/mondo.obo") lines"
echo

# UBERON - Anatomy Ontology
echo "[2/3] Downloading UBERON (Uber Anatomy Ontology)..."
curl -L -o "$ONTO_DIR/uberon.obo" \
  "http://purl.obolibrary.org/obo/uberon/basic.obo"
echo "✓ UBERON downloaded: $(wc -l < "$ONTO_DIR/uberon.obo") lines"
echo

# GO - Gene Ontology
echo "[3/3] Downloading GO (Gene Ontology)..."
curl -L -o "$ONTO_DIR/go.obo" \
  "http://purl.obolibrary.org/obo/go/go-basic.obo"
echo "✓ GO downloaded: $(wc -l < "$ONTO_DIR/go.obo") lines"
echo

echo "=== Download Complete ==="
echo "Next step: Run convert-ontology.py to convert OBO to JSONL format"
echo "  cd /home/vsam/ontexa"
echo "  python scripts/convert-ontology.py"
