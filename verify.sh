#!/bin/bash

echo "🔍 Verifying ONTEXA services..."
echo ""

# Check PostgreSQL
echo -n "PostgreSQL (5432)... "
nc -zv localhost 5432 2>/dev/null > /dev/null && echo "✅" || echo "❌"

# Check Redis
echo -n "Redis (6379)... "
nc -zv localhost 6379 2>/dev/null > /dev/null && echo "✅" || echo "❌"

# Check Neo4j
echo -n "Neo4j (7687)... "
nc -zv localhost 7687 2>/dev/null > /dev/null && echo "✅" || echo "❌"

# Check Ollama
echo -n "Ollama (11434)... "
nc -zv localhost 11434 2>/dev/null > /dev/null && echo "✅" || echo "❌"

# Check Go Service
echo -n "Go Service (8081)... "
curl -s http://localhost:8081/health > /dev/null && echo "✅" || echo "❌"

# Check Rust Service
echo -n "Rust Service (8082)... "
curl -s http://localhost:8082/health > /dev/null && echo "✅" || echo "❌"

# Check AI Orchestrator
echo -n "AI Orchestrator (8084)... "
curl -s http://localhost:8084/health > /dev/null && echo "✅" || echo "❌"

# Check Frontend
echo -n "Frontend (5173)... "
curl -s http://localhost:5173 > /dev/null && echo "✅" || echo "❌"

echo ""
echo "✅ Verification complete"
