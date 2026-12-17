"""The virtual e-ink display (dev tool) and a same-origin view of Fugleramme's
display endpoints for it.

The emulator polls `/frame.png` exactly as a physical panel client would
(If-None-Match -> 304 when unchanged). The browser cannot send conditional
requests to Fugleramme cross-origin, so these routes forward them verbatim.
Nothing is cached or re-rendered here.
"""

from __future__ import annotations

from pathlib import Path

import httpx
from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import FileResponse

STATIC = Path(__file__).parent / "static"
FRAME_FILES = {"frame.png", "collage.png", "frame.e6", "state"}
FORWARD = ("content-type", "etag", "cache-control", "fugleramme-rotation", "fugleramme-time")


def build_router(frames: dict[str, str], http: httpx.AsyncClient) -> APIRouter:
    router = APIRouter()

    @router.get("/display/", include_in_schema=False)
    async def emulator():
        return FileResponse(STATIC / "display" / "index.html")

    @router.get("/display/frames")
    async def available():
        return sorted(frames)

    @router.get("/display/frames/{channel}/{file}")
    async def frame(channel: str, file: str, request: Request):
        base = frames.get(channel)
        if base is None or file not in FRAME_FILES:
            raise HTTPException(404)
        headers = {}
        if tag := request.headers.get("if-none-match"):
            headers["If-None-Match"] = tag
        try:
            response = await http.get(f"{base}/{file}", headers=headers, timeout=30)
        except httpx.HTTPError as error:
            return Response(f"frame unreachable: {error}", status_code=502)
        out = {k: v for k, v in response.headers.items() if k.lower() in FORWARD}
        out["Cache-Control"] = "no-cache"
        return Response(response.content, status_code=response.status_code, headers=out)

    return router
