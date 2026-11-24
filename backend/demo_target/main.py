"""EVOXIS demo target: the 'Target Microservice' from the SRS (reference implementation, section 5).

Differences from the SRS sketch: failures return a real HTTP 500 (the sketch's `return {...}, 500` is a Flask idiom
that FastAPI/Starlette would serialise as a 200 tuple), a /health endpoint reports real process metrics, and a
/trigger-hang endpoint simulates timeouts. Binds to 127.0.0.1 only. Mutating endpoints accept GET (as in the SRS) and POST.
"""
from __future__ import annotations

import asyncio
import time

import psutil
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route

STATE = {"status": "HEALTHY", "since": time.time(), "crashes": 0, "heals": 0}
_proc = psutil.Process()
_proc.cpu_percent(None)


async def root(request):
    return JSONResponse({"status": STATE["status"], "system": "EVOXIS Demo Target"})


async def health(request):
    if STATE["status"] == "CRASHED":
        return JSONResponse({"error": "Internal Server Error", "status": "CRASHED"}, status_code=500)
    if STATE["status"] == "HANGING":
        await asyncio.sleep(60)
    return JSONResponse({"status": "ok", "cpu_percent": _proc.cpu_percent(None),
                         "memory_percent": round(_proc.memory_percent(), 2), "db_connections": None,
                         "uptime_s": round(time.time() - STATE["since"], 1)})


async def data(request):
    if STATE["status"] == "CRASHED":
        return JSONResponse({"error": "Internal Server Error"}, status_code=500)
    return JSONResponse({"data": "EVOXIS operational metrics delivered successfully."})


async def trigger_crash(request):
    STATE.update(status="CRASHED", since=time.time())
    STATE["crashes"] += 1
    return JSONResponse({"message": "Synthetic crash triggered successfully."})


async def trigger_hang(request):
    STATE.update(status="HANGING", since=time.time())
    return JSONResponse({"message": "Synthetic hang triggered; /health will now time out."})


async def auto_heal(request):
    STATE.update(status="HEALTHY", since=time.time())
    STATE["heals"] += 1
    return JSONResponse({"message": "EVOXIS autonomous engine has restored normal system state."})


M = ["GET", "POST"]
app = Starlette(routes=[
    Route("/", root), Route("/health", health), Route("/data", data),
    Route("/trigger-crash", trigger_crash, methods=M), Route("/trigger-hang", trigger_hang, methods=M),
    Route("/auto-heal", auto_heal, methods=M),
])
