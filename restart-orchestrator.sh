#!/bin/bash

echo "🔄 Restarting AI Orchestrator..."

# Kill any existing processes
pkill -f "python main.py" 2>/dev/null
lsof -ti:8084 | xargs kill -9 2>/dev/null
sleep 2

# Start fresh
cd /home/vsam/ontexa/services/ai_orchestrator
export $(grep -v '^#' ../../.env | xargs)
nohup python main.py > ../../logs/ai-orchestrator.log 2>&1 &

sleep 3

# Verify
if curl -s http://localhost:8084/health > /dev/null; then
    echo "✅ AI Orchestrator running on port 8084"
    curl -s http://localhost:8084/health | python3 -m json.tool
else
    echo "❌ Failed to start AI Orchestrator"
    echo "Check logs: tail -f ~/ontexa/logs/ai-orchestrator.log"
fi
