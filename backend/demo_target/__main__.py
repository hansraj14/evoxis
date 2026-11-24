import os

import uvicorn

from .main import app

if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("EVOXIS_DEMO_PORT", "8001")), log_level="warning")
