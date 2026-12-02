from typing import Annotated

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, StringConstraints

from app.services.auth import SESSION_COOKIE, SESSION_SECONDS

router = APIRouter(prefix="/api/auth")


class LoginCredentials(BaseModel):
    username: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
    password: Annotated[str, StringConstraints(min_length=1, max_length=256)]


def optional_user(request: Request):
    return request.app.state.auth.user(request.cookies.get(SESSION_COOKIE))


def require_user(request: Request):
    if (user := optional_user(request)) is None:
        raise HTTPException(401, "로그인이 필요합니다.")
    return user


def secure_cookie(request: Request) -> bool:
    return request.app.state.cookie_secure or request.url.scheme == "https"


@router.get("/session")
async def session(request: Request):
    return {"user": optional_user(request)}


@router.post("/login")
async def login(data: LoginCredentials, request: Request, response: Response):
    auth = request.app.state.auth
    token, user = await auth.login(
        data.username, data.password, request.client.host if request.client else "unknown",
        request.cookies.get(SESSION_COOKIE),
    )
    response.set_cookie(SESSION_COOKIE, token, max_age=SESSION_SECONDS, path="/api", httponly=True,
                        secure=secure_cookie(request), samesite="lax")
    return {"user": user}


@router.post("/logout", status_code=204)
async def logout(request: Request):
    request.app.state.auth.logout(request.cookies.get(SESSION_COOKIE))
    response = Response(status_code=204)
    response.delete_cookie(SESSION_COOKIE, path="/api", httponly=True,
                           secure=secure_cookie(request), samesite="lax")
    return response
