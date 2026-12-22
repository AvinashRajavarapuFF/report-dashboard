"""Connect Claude: status, Console sign-in (ant), connect with an API key, disconnect."""
from fastapi import APIRouter, HTTPException, Request, Response
from starlette.concurrency import run_in_threadpool

from app.models import ConnectBody
from app.services import claude, console_login
from app.services.claude import GenerationError

LOCAL_HOSTS = {"127.0.0.1", "::1", "localhost", "testclient"}

router = APIRouter(prefix="/api/claude", tags=["claude"])


@router.get("/status")
async def get_status(refresh: bool = False):
    return await claude.status(force=refresh)


def _require_local(request: Request) -> None:
    # The OAuth callback lands on the server's localhost, so only a browser on that machine can finish it.
    host = request.client.host if request.client else None
    if host not in LOCAL_HOSTS:
        raise HTTPException(403, "Sign in from a browser on the server machine, or paste an API key instead.")


@router.get("/login")
def login_state():
    return console_login.snapshot()


@router.post("/login")
async def login_start(request: Request):
    _require_local(request)
    return await run_in_threadpool(console_login.start)


@router.delete("/login")
async def login_cancel(request: Request):
    _require_local(request)
    return await run_in_threadpool(console_login.cancel)


@router.post("/connect")
async def connect(body: ConnectBody):
    try:
        return await claude.connect_with_key(body.api_key)
    except GenerationError as e:  # message never contains the key
        raise HTTPException(400, str(e)) from None


@router.delete("/connect", status_code=204)
def disconnect():
    claude.disconnect()
    return Response(status_code=204)
