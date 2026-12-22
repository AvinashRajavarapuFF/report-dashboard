"""AI providers: overall status, the active provider, and the Gemini connection."""
from typing import Literal

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel

from app.services import gemini, providers
from app.services.claude import GenerationError

router = APIRouter(prefix="/api", tags=["providers"])


class ActiveBody(BaseModel):
    provider: Literal["claude", "gemini"]


class GeminiKeyBody(BaseModel):
    api_key: str


class GeminiModelBody(BaseModel):
    model: str


@router.get("/providers")
async def get_providers(refresh: bool = False):
    return await providers.status(force=refresh)


@router.put("/providers/active")
async def set_active(body: ActiveBody):
    providers.set_active(body.provider)
    return await providers.status()


@router.post("/gemini/connect")
async def gemini_connect(body: GeminiKeyBody):
    try:
        return await gemini.connect_with_key(body.api_key)
    except GenerationError as e:   # never contains the key
        raise HTTPException(400, str(e)) from None


@router.delete("/gemini/connect", status_code=204)
def gemini_disconnect():
    gemini.disconnect()
    return Response(status_code=204)


@router.put("/gemini/model")
async def gemini_model(body: GeminiModelBody):
    try:
        return await gemini.set_model(body.model)
    except GenerationError as e:
        raise HTTPException(400, str(e)) from None
