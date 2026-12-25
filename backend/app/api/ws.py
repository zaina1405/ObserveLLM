"""Live viewer stream. The server pushes; a viewer can only ask for a resync.
Viewers can never send anything to the creature, which keeps prompt
injection off the table."""

from __future__ import annotations

import asyncio
import json
from urllib.parse import urlparse

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.security import client_ip

router = APIRouter()


def _origin_ok(ws: WebSocket, settings) -> bool:
    origin = ws.headers.get("origin")
    if not origin:
        return not settings.is_production  # browsers always send Origin; scripts in dev may not
    host = urlparse(origin).hostname or ""
    return host in settings.allowed_hosts or origin in settings.cors_origins


@router.websocket("/ws")
async def live(ws: WebSocket):
    settings = ws.app.state.settings
    runtime = ws.app.state.runtime
    ip = client_ip(ws, settings)
    if not _origin_ok(ws, settings) or not runtime.ws.can_accept(ip):
        await ws.close(code=1008)
        return
    await ws.accept()
    runtime.ws.add(ws, ip)
    try:
        await ws.send_text(json.dumps(runtime.hello_message(), separators=(",", ":")))
        while True:
            raw = await asyncio.wait_for(ws.receive_text(), timeout=120)
            if len(raw) > 200:
                break
            try:
                msg = json.loads(raw)
            except ValueError:
                continue
            kind = msg.get("type") if isinstance(msg, dict) else None
            if kind == "resync":
                await ws.send_text(json.dumps(runtime.hello_message(), separators=(",", ":")))
            # "ping" and anything else: ignored, it only keeps the socket alive
    except (WebSocketDisconnect, asyncio.TimeoutError, RuntimeError):
        pass
    finally:
        runtime.ws.remove(ws)
