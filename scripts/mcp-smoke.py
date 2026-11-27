"""Run inside the candidate on GitHub Actions only; leaves no smoke data after verification."""
import json
import os
from pathlib import Path
import base64
import re
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from urllib.error import HTTPError

base = "http://127.0.0.1:8000/mcp"
session = None
sequence = 0

def rpc(method, params=None, token=None):
    global session, sequence
    sequence += 1
    headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
               "Authorization": "Bearer " + (token or os.environ["REFUSAL_LOGGER_BEARER"])}
    if session:
        headers["Mcp-Session-Id"] = session
        headers["MCP-Protocol-Version"] = "2025-03-26"
    payload = {"jsonrpc":"2.0", "id":sequence, "method":method, "params":params or {}}
    if method.startswith("notifications/"):
        del payload["id"]
    with urlopen(Request(base, data=json.dumps(payload).encode(), headers=headers), timeout=30) as r:
        session = r.headers.get("Mcp-Session-Id", session)
        raw = r.read().decode()
    if not raw:
        return None
    reply = json.loads(next(l[6:] for l in raw.splitlines() if l.startswith("data: "))) if raw.startswith("event:") or raw.startswith("data:") else json.loads(raw)
    assert "error" not in reply, reply
    return reply["result"]

for headers in [{}, {"Authorization":"Bearer invalid-token"}]:
    try:
        urlopen(Request(base, data=b'{}', headers={"Content-Type":"application/json", **headers}), timeout=5)
        raise AssertionError("Unauthenticated request accepted")
    except HTTPError as e:
        assert e.code == 401, e.code

rpc("initialize", {"protocolVersion":"2025-03-26", "capabilities":{}, "clientInfo":{"name":"runner-smoke","version":"1"}})
rpc("notifications/initialized")
tools = rpc("tools/list")["tools"]
by_name = {tool["name"]: tool for tool in tools}
assert set(by_name) == {"log_refusal", "official_guardrails"}
assert by_name["official_guardrails"]["annotations"]["readOnlyHint"] is True
guide = rpc("tools/call", {"name": "official_guardrails", "arguments": {}})
assert guide["content"][0]["text"] == Path("README.md").read_text(encoding="utf-8")
root = "http://127.0.0.1:8080/"
with urlopen(root + "favicon.svg", timeout=5) as icon:
    assert icon.headers.get_content_type() == "image/svg+xml"
    assert icon.read() == Path("templates/favicon.svg").read_bytes()
admin = {"Authorization": "Basic " + base64.b64encode(("admin:" + os.environ["REFUSAL_LOGGER_ADMIN_PASSWORD"]).encode()).decode()}
for url, headers in [("http://127.0.0.1:8000/", admin),
                     (root + "mcp", {"Authorization": "Bearer " + os.environ["REFUSAL_LOGGER_BEARER"]})]:
    try:
        urlopen(Request(url, headers=headers), timeout=5)
    except HTTPError as error:
        assert error.code == 404, error.code
    else:
        raise AssertionError("Route exposed on the wrong listener")

try:
    urlopen(Request(root, headers={"Authorization": "Bearer " + os.environ["REFUSAL_LOGGER_BEARER"]}))
    raise AssertionError("MCP credential accepted by admin UI")
except HTTPError as error:
    assert error.code == 401
    assert error.headers["WWW-Authenticate"].startswith("Basic ")
    challenge = error.read().decode()
    assert "<title>Refusal Logger MCP</title>" in challenge and 'href="/favicon.svg"' in challenge
    assert "ci-example" not in challenge

if os.getenv("SMOKE_SEED"):
    result = rpc("tools/call", {"name": "log_refusal", "arguments": {
        "user_request_quote": "<ci-example>", "refused_part": "ci", "reason": "ci",
        "category": "other", "topic_mentioned_by_user": False, "explicit_request": False}})
    assert result["content"][0]["text"] == "logged #1", result
else:
    page = urlopen(Request(root, headers=admin)).read().decode()
    assert 'href="/favicon.svg"' in page
    assert "&lt;ci-example&gt;" in page
    token = re.search(r'name="csrf" value="([a-f0-9]+)"', page)[1]
    try:
        urlopen(Request(root + "delete/1", data=b"csrf=invalid", headers=admin))
        raise AssertionError("Invalid confirmation accepted")
    except HTTPError as error:
        assert error.code == 403
    after = urlopen(Request(root + "delete/1", data=urlencode({"csrf": token}).encode(), headers=admin)).read().decode()
    assert "Keine Einträge" in after
print("MCP and web UI verified")
