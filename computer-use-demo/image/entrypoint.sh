#!/bin/bash
set -e

./start_all.sh
./novnc_startup.sh

uvicorn computer_use_demo.app:app --host 0.0.0.0 --port 8080 > /tmp/fastapi_stdout.log 2>&1 &

echo "✨ Computer Use Demo is ready!"
echo "➡️  Open http://localhost:8080 in your browser to begin"

# Keep the container running
tail -f /dev/null