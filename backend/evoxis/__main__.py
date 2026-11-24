import uvicorn

from . import config

if __name__ == "__main__":
    print(f"\n  EVOXIS is starting on  http://localhost:{config.PORT}\n")
    uvicorn.run("evoxis.app:app", host=config.HOST, port=config.PORT, log_level="warning")
