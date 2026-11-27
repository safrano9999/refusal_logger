"""HTTP transport and operator interface; credentials are scoped to one interface."""
import base64
import hmac
import socket
from contextlib import ExitStack, asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

import uvicorn
from jinja2 import Environment, FileSystemLoader, select_autoescape
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.responses import FileResponse, HTMLResponse, PlainTextResponse, RedirectResponse
from starlette.routing import Mount, Route

from store import setting


def serve(mcp, store):
    bearer, password = setting("BEARER"), setting("ADMIN_PASSWORD")
    for secret in (bearer, password):
        if len(secret) < 32 or secret.startswith("example:"):
            raise SystemExit("Configure separate MCP and admin secrets of at least 32 characters")
    if bearer == password:
        raise SystemExit("MCP bearer and admin password must differ")

    basic = b"Basic " + base64.b64encode(("admin:" + password).encode())
    token = b"Bearer " + bearer.encode()
    app_mcp = mcp.streamable_http_app()
    templates = Environment(loader=FileSystemLoader(Path(__file__).with_name("templates")),
                            autoescape=select_autoescape())
    template = templates.get_template("index.html")

    def csrf(record_id):
        return hmac.digest(password.encode(), f"delete/{record_id}".encode(), "sha256").hex()

    def utc(ts):
        return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    async def index(request):
        try:
            raw = request.query_params.get("before")
            before = int(raw) if raw else None
            if before is not None and not 0 < before < 2**63:
                raise ValueError
        except ValueError:
            return PlainTextResponse("Ungültige Eintragsnummer", 400)
        rows = await run_in_threadpool(store.page, before, 31)
        return HTMLResponse(template.render(rows=rows[:30], older=len(rows) > 30,
                                           before=before, utc=utc, csrf=csrf))

    async def remove(request):
        record_id = request.path_params["record_id"]
        if record_id >= 2**63:
            return PlainTextResponse("Unbekannter Eintrag", 404)
        if not hmac.compare_digest(await request.body(), ("csrf=" + csrf(record_id)).encode()):
            return PlainTextResponse("Ungültige Formularbestätigung", 403)
        try:
            found = await run_in_threadpool(store.remove, record_id)
        except ValueError:
            return PlainTextResponse("Integritätsprüfung fehlgeschlagen", 409)
        if not found:
            return PlainTextResponse("Eintrag bereits gelöscht oder unbekannt", 404)
        return RedirectResponse("/", status_code=303)

    @asynccontextmanager
    async def lifespan(app):
        async with mcp.session_manager.run():
            yield

    app = Starlette(lifespan=lifespan, routes=[
        Route("/health", lambda request: PlainTextResponse("ok")),
        Route("/", index),
        Route("/delete/{record_id:int}", remove, methods=["POST"]),
        Mount("/", app=app_mcp),
    ])

    mcp_port = int(setting("PORT", "8000"))
    ui_port = int(setting("WEBUI_PORT", "8080"))
    if mcp_port == ui_port:
        raise SystemExit("MCP and WebUI ports must differ")

    async def authenticated(scope, receive, send):
        if scope["type"] == "http" and scope["path"] != "/health":
            is_mcp = scope["path"].rstrip("/") == "/mcp"
            if is_mcp != (scope["server"][1] == mcp_port):
                return await PlainTextResponse("Not found", 404)(scope, receive, send)
            if scope["path"] == "/favicon.svg" and scope["method"] in {"GET", "HEAD"}:
                icon = Path(__file__).with_name("templates") / "favicon.svg"
                return await FileResponse(icon, media_type="image/svg+xml")(scope, receive, send)
            auth = dict(scope["headers"]).get(b"authorization", b"")
            if not hmac.compare_digest(auth, token if is_mcp else basic):
                challenge = "Bearer" if is_mcp else 'Basic realm="Refusal Log", charset="UTF-8"'
                headers = {"WWW-Authenticate": challenge, "Cache-Control": "no-store"}
                if scope["path"] == "/" and scope["method"] in {"GET", "HEAD"}:
                    response = HTMLResponse(template.render(authentication_required=True), 401, headers=headers)
                else:
                    response = PlainTextResponse("Authentication required", 401, headers=headers)
                return await response(scope, receive, send)
            if not is_mcp:
                original_send = send
                async def send(message):
                    if message["type"] == "http.response.start":
                        message["headers"].extend([(b"cache-control", b"no-store"),
                            (b"content-security-policy", b"default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'")])
                    await original_send(message)
        await app(scope, receive, send)

    host = setting("HOST", "0.0.0.0")
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    server = uvicorn.Server(uvicorn.Config(authenticated))
    with ExitStack() as stack:
        listeners = [stack.enter_context(socket.create_server((host, port), family=family))
                     for port in (mcp_port, ui_port)]
        server.run(sockets=listeners)
