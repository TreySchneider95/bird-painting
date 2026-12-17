"""The controller's own API: painting status, archives and resets.

Image delivery is deliberately NOT here: Fugleramme already serves the painting
(/collage.png, /frame.png, /frame.e6) with ETags for low-power clients. This API
adds only what Fugleramme has no notion of: periods and archives.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import FileResponse

from .channels import Channel
from .sources import Unavailable
from .store import Archive, Store


def _archive_json(archive: Archive, request: Request) -> dict:
    return {
        "id": archive.id,
        "label": archive.label,
        "mode": archive.mode,
        "start": archive.start.isoformat() if archive.start else None,
        "end": archive.end.isoformat(),
        "created_at": archive.created_at.isoformat(),
        "species_count": len(archive.species),
        "species": archive.species,
        "image_url": str(
            request.url_for("archive_image", name=archive.channel, archive_id=archive.id)
        )
        if archive.image_file
        else None,
        "image_sha256": archive.image_sha256,
        "image_error": archive.image_error,
    }


def build_router(channels: dict[str, Channel], store: Store, archive_dir: Path) -> APIRouter:
    router = APIRouter(prefix="/api/v1")

    def channel_for(name: str) -> Channel:
        channel = channels.get(name)
        if channel is None:
            raise HTTPException(404, f"no channel {name!r} (enabled: {', '.join(channels)})")
        return channel

    # -- paintings -------------------------------------------------------------

    @router.get("/channels")
    async def list_channels():
        return {
            name: {"mode": c.mode.value, "frame": c.config.frame_public_url}
            for name, c in channels.items()
        }

    @router.get("/{name}/painting")
    async def painting(name: str):
        try:
            return await channel_for(name).painting()
        except Unavailable as error:
            raise HTTPException(502, str(error)) from error

    @router.get("/{name}/history")
    async def history(name: str, request: Request):
        channel_for(name)
        return [_archive_json(a, request) for a in store.archives(name)]

    @router.get("/{name}/history/{archive_id}/image", name="archive_image")
    async def archive_image(name: str, archive_id: int, request: Request):
        archive = store.archive(name, archive_id)
        if archive is None or not archive.image_file:
            raise HTTPException(404, "no image for that archive")
        etag = f'"{archive.image_sha256}"'
        if request.headers.get("if-none-match") == etag:
            return Response(status_code=304, headers={"ETag": etag})
        path = archive_dir / archive.image_file
        if not path.is_file():
            raise HTTPException(410, "the archived image file is gone")
        return FileResponse(path, media_type="image/png", headers={"ETag": etag})

    @router.post("/{name}/reset")
    async def reset(name: str, request: Request):
        try:
            archive = await channel_for(name).reset()
        except ValueError as error:
            raise HTTPException(409, str(error)) from error
        except Unavailable as error:
            raise HTTPException(502, f"detector unavailable, nothing reset: {error}") from error
        return {"archived": _archive_json(archive, request), "painting": await channel_for(name).painting()}

    return router
