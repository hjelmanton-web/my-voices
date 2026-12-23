"""A read-only web page showing the current estimate. No login, so it binds to localhost."""

from __future__ import annotations

from collections.abc import Callable
from importlib.resources import files

from aiohttp import web

SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}
LOCAL_NAMES = {"127.0.0.1", "localhost", "::1"}
PAGES = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"), "/style.css": ("style.css", "text/css")}


def create_app(snapshot: Callable[[], dict], host: str) -> web.Application:
    @web.middleware
    async def guard(request: web.Request, handler) -> web.StreamResponse:
        # A web page elsewhere could point its own domain name at 127.0.0.1 and read this API
        # through the visitor's browser ("DNS rebinding"). Checking the Host header stops that.
        if host in LOCAL_NAMES and (request.url.host or "") not in LOCAL_NAMES:
            raise web.HTTPForbidden(text="Open the dashboard as http://127.0.0.1")
        response = await handler(request)
        response.headers.update(SECURITY_HEADERS)
        return response

    async def page(request: web.Request) -> web.Response:
        name, content_type = PAGES[request.path]
        text = files("voice_origin.dashboard").joinpath("static", name).read_text(encoding="utf-8")
        return web.Response(text=text, content_type=content_type)

    async def state(_request: web.Request) -> web.Response:
        return web.json_response(snapshot())

    app = web.Application(middlewares=[guard])
    for path in PAGES:
        app.router.add_get(path, page)
    app.router.add_get("/api/state", state)
    return app


async def start_dashboard(snapshot: Callable[[], dict], host: str, port: int) -> web.AppRunner:
    runner = web.AppRunner(create_app(snapshot, host), access_log=None)
    await runner.setup()
    await web.TCPSite(runner, host, port).start()
    return runner
