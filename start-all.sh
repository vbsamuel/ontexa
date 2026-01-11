#!/bin/bash

set -e

echo "🚀 Starting ONTEXA V2.0..."

# Load environment variables
if [ -f .env ]; then
    export $(grep -v '^#' .env | xargs)
fi

# Start PostgreSQL (if not running via Docker)
echo "Checking PostgreSQL..."
if ! nc -z localhost 5432 2>/dev/null; then
    echo "PostgreSQL not running. Please start it manually or use docker-compose."
fi

# Start Docker services (Redis, Neo4j, Ollama)
echo "Starting Docker services..."
docker-compose up -d
sleep 5

# Start Go service
echo "Starting Go service..."
cd ingest-go
go mod download
go run main.go > ../logs/go-service.log 2>&1 &
GO_PID=$!
cd ..
sleep 2

# Start Rust service
echo "Starting Rust service..."
cd ranker-rust
cargo build --release
./target/release/ranker-rust > ../logs/rust-service.log 2>&1 &
RUST_PID=$!
cd ..
sleep 2

# Install Python dependencies and start AI orchestrator
echo "Starting AI Orchestrator..."
cd services/ai_orchestrator
pip install -r requirements.txt --break-system-packages --quiet
python main.py > ../../logs/python-service.log 2>&1 &
PY_PID=$!
cd ../..
sleep 2

# Start React dev server
echo "Starting React frontend..."
npm install --silent
npm run dev > logs/react-service.log 2>&1 &
REACT_PID=$!
sleep 5

echo ""
echo "✅ ONTEXA V2.0 is running!"
echo ""
echo "Services:"
echo "  PostgreSQL:      localhost:5432"
echo "  Redis:           localhost:6379"
echo "  Neo4j:           localhost:7687"
echo "  Ollama:          localhost:11434"
echo "  Go Service:      localhost:8081"
echo "  Rust Service:    localhost:8082"
echo "  AI Orchestrator: localhost:8084"
echo "  Frontend:        http://localhost:5173"
echo ""
echo "Logs are in the ./logs directory"
echo "Press Ctrl+C to stop all services or run ./stop-all.sh"

# Save PIDs for cleanup
echo "$GO_PID $RUST_PID $PY_PID $REACT_PID" > .pids

# Wait for user interrupt
trap './stop-all.sh' INT
wait
