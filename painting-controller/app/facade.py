"""A BirdNET-Go-shaped detector API per channel, for Fugleramme to read.

Fugleramme's integration point is BirdNET-Go's `/api/v2` (it never reads the
database), and its detector address may carry a path. So pointing it at
`http://painting-controller:8080/<channel>` instead of BirdNET-Go is enough to
give it calendar periods, without changing a line of Fugleramme:

* `/analytics/species/summary` and `/detections/recent` are answered from the
  channel's source, clipped to the current painting period.
* `/health` and `/ping` are answered locally.
* Everything else (species names, locales, dictionaries, login) is passed
  through to BirdNET-Go untouched, so Fugleramme's names keep working.

Fugleramme should run with lookback "All time" (0) against this facade.
"""

from __future__ import annotations

import json
import logging
from datetime import date, datetime, timedelta

import httpx
from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import JSONResponse

from .channels import Channel
from .periods import local_midnight
from .sources import Unavailable

log = logging.getLogger(__name__)

PASS_REQUEST_HEADERS = ("accept", "accept-encoding", "content-type", "cookie", "if-none-match")
PASS_RESPONSE_HEADERS = (
    "content-type",
    "etag",
    "cache-control",
    "last-modified",
    "set-cookie",
    "location",
    "vary",
)


def _date(text: str | None) -> date | None:
    if not text:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError as error:
        raise HTTPException(400, f"invalid date {text!r}, use YYYY-MM-DD") from error


def _intersect(
    lo: datetime | None, hi: datetime | None, req_lo: datetime | None, req_hi: datetime | None
) -> tuple[datetime | None, datetime | None]:
    if req_lo is not None:
        lo = req_lo if lo is None else max(lo, req_lo)
    if req_hi is not None:
        hi = req_hi if hi is None else min(hi, req_hi)
    return lo, hi


SUMMARY_STAMPS = ("first_heard", "last_heard")
FEED_STAMPS = ("timestamp", "beginTime", "endTime")


def rebase(row: dict, offset: timedelta, tz, stamps: tuple[str, ...]) -> dict:
    """Shift a row's stamps from source time to presented (real) time.

    Live channels have offset 0 and pass through untouched. A simulated
    detection 3 simulated days old is presented as 3 real days old."""
    if not offset:
        return row
    row = dict(row)
    for key in stamps:
        if row.get(key):
            row[key] = (datetime.fromisoformat(row[key]) - offset).astimezone(tz).isoformat(timespec="seconds")
    if "timestamp" in stamps and row.get("timestamp"):
        at = datetime.fromisoformat(row["timestamp"])
        row["date"], row["time"] = at.strftime("%Y-%m-%d"), at.strftime("%H:%M:%S")
    return row


def build_router(channels: dict[str, Channel], birdnet_url: str, http: httpx.AsyncClient) -> APIRouter:
    router = APIRouter()

    def channel_for(name: str) -> Channel:
        channel = channels.get(name)
        if channel is None:
            raise HTTPException(404, f"no channel {name!r} (enabled: {', '.join(channels)})")
        return channel

    def requested_window(
        channel: Channel, start_date: str | None, end_date: str | None
    ) -> tuple[datetime | None, datetime | None]:
        """The request's dates are in *presented* (real) local time; turn them
        into source-time instants. Live: offset 0. Sim: the clock's lead."""
        tz = channel.config.tz
        offset = channel.clock.offset()
        start, end = _date(start_date), _date(end_date)
        req_lo = local_midnight(start, tz) + offset if start else None
        req_hi = local_midnight(end + timedelta(days=1), tz) + offset if end else None
        return req_lo, req_hi

    @router.get("/{name}/api/v2/health")
    async def health(name: str):
        channel_for(name)
        return {"status": "healthy", "service": "bird-painting controller", "channel": name}

    @router.get("/{name}/api/v2/ping")
    async def ping(name: str):
        channel_for(name)
        return {"status": "ok"}

    @router.get("/{name}/api/v2/analytics/species/summary")
    async def summary(
        name: str,
        start_date: str | None = None,
        end_date: str | None = None,
        limit: int = 0,
    ):
        channel = channel_for(name)
        lo, hi = _intersect(*channel.window(), *requested_window(channel, start_date, end_date))
        if lo is not None and hi is not None and lo >= hi:
            return []
        try:
            rows = await channel.species(lo, hi)
        except Unavailable as error:
            return JSONResponse({"error": str(error)}, status_code=502)
        rows = rows[:limit] if limit > 0 else rows
        offset, tz = channel.clock.offset(), channel.config.tz
        return [rebase(row, offset, tz, SUMMARY_STAMPS) for row in rows]

    @router.get("/{name}/api/v2/detections/recent")
    async def recent(name: str, limit: int = 10):
        channel = channel_for(name)
        limit = max(1, min(limit, 1000))
        lo, hi = channel.window()
        try:
            rows = await channel.source.recent(limit, lo, hi)
        except Unavailable as error:
            return JSONResponse({"error": str(error)}, status_code=502)
        offset, tz = channel.clock.offset(), channel.config.tz
        rows = [row for row in rows if channel.keep_feed_row(row)][:limit]
        return [rebase(row, offset, tz, FEED_STAMPS) for row in rows]

    @router.api_route("/{name}/api/v2/{path:path}", methods=["GET", "HEAD", "POST"])
    async def passthrough(name: str, path: str, request: Request):
        channel_for(name)
        headers = {k: v for k, v in request.headers.items() if k.lower() in PASS_REQUEST_HEADERS}
        upstream = httpx.URL(f"{birdnet_url}/api/v2/{path}", params=request.query_params)
        try:
            response = await http.request(
                request.method, upstream, headers=headers, content=await request.body()
            )
        except httpx.HTTPError as error:
            return JSONResponse({"error": f"BirdNET-Go unreachable: {error}"}, status_code=502)
        # httpx has already decoded any gzip, so the body goes out uncompressed
        # (Content-Encoding is dropped); ETags and cookies pass through as sent.
        body = response.content
        out_headers = {
            k: v
            for k, v in response.headers.items()
            if k.lower() in PASS_RESPONSE_HEADERS and k.lower() not in ("set-cookie", "content-encoding")
        }
        if path == "auth/login":
            body = _prefix_redirect(body, f"/{name}")
        result = Response(content=body, status_code=response.status_code, headers=out_headers)
        for cookie in response.headers.get_list("set-cookie"):
            result.headers.append("set-cookie", cookie)
        return result

    return router


def _prefix_redirect(body: bytes, prefix: str) -> bytes:
    """BirdNET-Go's login answers a root-relative callback URL, which Fugleramme
    resolves against its detector address; keep it inside this channel."""
    try:
        payload = json.loads(body)
    except ValueError:
        return body
    redirect = payload.get("redirectUrl") if isinstance(payload, dict) else None
    if isinstance(redirect, str) and redirect.startswith("/api/v2/"):
        payload["redirectUrl"] = prefix + redirect
        return json.dumps(payload).encode()
    return body
