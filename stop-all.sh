#!/bin/bash

echo "🛑 Stopping ONTEXA services..."

# Kill background processes
if [ -f .pids ]; then
    pids=$(cat .pids)
    for pid in $pids; do
        kill $pid 2>/dev/null || true
    done
    rm .pids
fi

# Stop Docker services
docker-compose down

echo "✅ All services stopped"
