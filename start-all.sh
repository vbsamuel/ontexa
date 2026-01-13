#!/bin/bash

set -e

echo "🚀 Starting ONTEXA V2.0..."

# Load environment variables
if [ -f .env ]; then
    export $(grep -v '^#' .env | xargs)
fi

check_port() {
    local name=$1
    local host=$2
    local port=$3
    local retries=${4:-20}
    local delay=${5:-1}
    for i in $(seq 1 "$retries"); do
        if nc -z "$host" "$port" 2>/dev/null; then
            echo "✅ $name ready on $host:$port"
            return 0
        fi
        sleep "$delay"
    done
    echo "❌ $name not ready on $host:$port"
    return 1
}

# Start PostgreSQL (if not running via Docker)
echo "Checking PostgreSQL..."
check_port "PostgreSQL" "localhost" 5432 || exit 1

# Start Docker services (Redis, Neo4j, Ollama)
echo "Starting Docker services..."
docker-compose up -d
check_port "Redis" "localhost" 6379 || exit 1
check_port "Neo4j" "localhost" 7687 || exit 1
check_port "Ollama" "localhost" 11434 || exit 1

# Start Go service
echo "Starting Go service..."
cd ingest-go
go mod download
go run main.go > ../logs/go-service.log 2>&1 &
GO_PID=$!
cd ..
check_port "Go Service" "localhost" 8081 || exit 1

# Start Rust service
echo "Starting Rust service..."
cd ranker-rust
cargo build --release
./target/release/ranker-rust > ../logs/rust-service.log 2>&1 &
RUST_PID=$!
cd ..
check_port "Rust Service" "localhost" 8082 || exit 1

# Install Python dependencies and start AI orchestrator
echo "Starting AI Orchestrator..."
cd services/ai_orchestrator
pip install -r requirements.txt --break-system-packages --quiet
python main.py > ../../logs/python-service.log 2>&1 &
PY_PID=$!
cd ../..
check_port "AI Orchestrator" "localhost" 8084 || exit 1

# Start React dev server
echo "Starting React frontend..."
npm install --silent
npm run dev > logs/react-service.log 2>&1 &
REACT_PID=$!
check_port "Frontend" "localhost" 5173 || exit 1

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
