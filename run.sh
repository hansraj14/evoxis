#!/usr/bin/env bash
# Start EVOXIS: http://localhost:8000
set -e
cd "$(dirname "$0")/backend"
python3 -c "import starlette, uvicorn, psutil, requests" 2>/dev/null || { echo "Install dependencies first:  pip install -r requirements.txt"; exit 1; }
exec python3 -m evoxis
