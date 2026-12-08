import argparse
import getpass
import os
import re
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

import streamlit as st
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.routing import Route

from jobs import worker
from launch_ezprop import INSTANCE
from publishing import read_review
from workspace import (
    COOKIE, LOCAL_OWNER, PROJECT_ID, SESSION_SECONDS, create_account, local_mode,
    project_root, session_owner, sign_in, sign_out,
)


def request_owner(request):
    return LOCAL_OWNER if local_mode() else session_owner(request.cookies.get(COOKIE))


def launcher_status(request):
    if not local_mode():
        return Response(status_code=404)
    return JSONResponse({"local_instance": INSTANCE})


class ProtectUploads:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        from starlette.concurrency import run_in_threadpool

        if scope["type"] == "http" and scope["path"].startswith("/_stcore/upload_file/"):
            if not await run_in_threadpool(request_owner, Request(scope)):
                await Response(status_code=401)(scope, receive, send)
                return
        await self.app(scope, receive, send)


def login_page(message="", status=200):
    error = f'<p role="alert">{message}</p>' if message else ""
    return HTMLResponse(f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Sign in · EzProp</title>
<style>
  * {{box-sizing:border-box}}
  body {{margin:0;min-height:100svh;padding:clamp(2rem,12vh,8rem) 1rem 2rem;color-scheme:dark;
    background:radial-gradient(ellipse at 74% 0%,#283744,transparent 65%),#11151f;
    color:#eef2fa;font:1rem system-ui,sans-serif}}
  main {{width:min(100%,27rem);margin:auto;padding:clamp(1.25rem,5vw,2.5rem);
    background:#191f2c;border:1px solid #343e50;border-radius:1.25rem;box-shadow:0 20px 48px #0a101d66}}
  h1 {{margin:0 0 1.5rem;letter-spacing:-.045em}} label {{display:block;margin-top:1rem}}
  input,button {{width:100%;padding:.75rem .85rem;border:1px solid #343e50;border-radius:.7rem;font:inherit}}
  input {{margin-top:.35rem;background:#202838;color:inherit}}
  input:autofill {{box-shadow:0 0 0 1000px #202838 inset}}
  input:-webkit-autofill {{box-shadow:0 0 0 1000px #202838 inset;-webkit-text-fill-color:#eef2fa}}
  button {{margin-top:1.5rem;background:linear-gradient(115deg,#a2eed8,#75e2bf);
    color:#103127;font-weight:700;cursor:pointer}}
  button:hover {{box-shadow:0 4px 20px #75e2bf52}}
  :focus-visible {{outline:2px solid #75e2bf;outline-offset:3px}}
  ::selection {{color:#103127;background:#75e2bf}}
  @media (prefers-reduced-motion:no-preference) {{button {{transition:box-shadow 180ms ease-out}}}}
  [role=alert] {{color:#ffb4ae}}
</style></head><body><main><h1>Sign in to EzProp</h1>{error}
<form method="post">
  <label>Username<input name="username" autocomplete="username" maxlength="128" required></label>
  <label>Password<input name="password" type="password" autocomplete="current-password" maxlength="128" required></label>
  <button>Sign in</button>
</form></main></body></html>""", status_code=status, headers={
        "Cache-Control": "no-store",
        "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'",
    })


def login(request: Request):
    # Starlette runs sync handlers in its thread pool, including the password hash.
    return RedirectResponse("/") if request_owner(request) else login_page()


async def login_submit(request: Request):
    from starlette.concurrency import run_in_threadpool

    configured = os.getenv("EZPROP_ORIGIN", "")
    origin = request.headers.get("origin")
    allowed = configured or f"{request.url.scheme}://{request.url.netloc}"
    if origin != allowed or (not configured and request.url.hostname not in {"localhost", "127.0.0.1", "::1"}):
        return Response(status_code=403)
    # The login form contains two short URL-encoded fields.
    if request.headers.get("content-type") != "application/x-www-form-urlencoded":
        return Response(status_code=415)
    size = request.headers.get("content-length", "")
    if not size.isdecimal() or int(size) > 4096:
        return Response(status_code=413)
    async with request.form() as form:
        token = await run_in_threadpool(
            sign_in, str(form.get("username", "")), str(form.get("password", "")),
            request.client.host if request.client else "unknown",
        )
    if not token:
        return login_page("Sign-in failed. Check your credentials or try again in a few minutes.", 401)
    await run_in_threadpool(sign_out, request.cookies.get(COOKIE))
    response = RedirectResponse("/", status_code=303)
    response.set_cookie(COOKIE, token, max_age=SESSION_SECONDS, httponly=True,
                        secure=allowed.startswith("https://"), samesite="lax")
    return response


def media(request: Request):
    owner = request_owner(request)
    if owner is None:
        return Response(status_code=401)
    project, clip = request.path_params["project"], request.path_params["clip"]
    if not PROJECT_ID.fullmatch(project) or not re.fullmatch(r"clip-[0-9]+\.mp4", clip):
        return Response(status_code=404)
    root = project_root(owner).resolve()
    path = (root / project / clip).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        return Response(status_code=404)
    download = request.query_params.get("download") == "1"
    if download:
        clip_id = str(int(clip.removeprefix("clip-").removesuffix(".mp4")))
        decision = read_review(root / project)["clips"].get(clip_id, {}).get("decision")
        if decision != "Approved":
            return Response(status_code=404)
    return FileResponse(path, media_type="video/mp4", filename=clip if download else None, headers={
        "Cache-Control": "private, no-store",
        "X-Content-Type-Options": "nosniff",
        "Cross-Origin-Resource-Policy": "same-origin",
    })


def clip_editor(request):
    if not local_mode():
        return Response(status_code=404)
    root = Path(__file__).with_name("clip_editor").resolve()
    path = (root / (request.path_params["asset"] or "index.html")).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        return Response(status_code=404)
    return FileResponse(path, headers={"X-Content-Type-Options": "nosniff"})


@asynccontextmanager
async def lifespan(app):
    stop = threading.Event()
    thread = threading.Thread(target=worker, args=(stop,), daemon=True, name="ezprop-jobs")
    thread.start()
    try:
        yield
    finally:
        stop.set()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--local", action="store_true", help="Use the existing single-user library on loopback.")
    parser.add_argument("--port", type=int, default=5000)
    parser.add_argument("--create-account", metavar="USERNAME")
    args = parser.parse_args()
    if args.create_account:
        password = getpass.getpass("Password: ")
        if password != getpass.getpass("Confirm password: "):
            parser.error("Passwords must match.")
        try:
            create_account(args.create_account, password)
        except ValueError as error:
            parser.error(str(error))
        print("Account created.")
        return
    origin = os.getenv("EZPROP_ORIGIN", "")
    config = {"server.address": "127.0.0.1", "server.port": args.port}
    if origin:
        parts = urlsplit(origin)
        if (parts.scheme != "https" or not parts.hostname or parts.username is not None
                or parts.path or parts.query or parts.fragment):
            parser.error("EZPROP_ORIGIN must be the public HTTPS origin without a trailing slash.")
        config.update({"browser.serverAddress": parts.hostname, "browser.serverPort": parts.port or 443})
    os.environ["EZPROP_SERVER"] = "1"
    os.environ["EZPROP_LOCAL"] = "1" if args.local else "0"
    st.App(
        Path(__file__).with_name("app.py"),
        lifespan=lifespan,
        middleware=[Middleware(ProtectUploads)],
        routes=[
            Route("/account/login", login),
            Route("/account/login", login_submit, methods=["POST"]),
            Route("/private-media/{project}/{clip}", media),
            Route("/ezprop-launch", launcher_status),
            Route("/clip-editor/{asset:path}", clip_editor),
        ],
    ).run(config=config)


if __name__ == "__main__":
    main()
