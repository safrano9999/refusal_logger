"""Run as stdio MCP by default, or serve MCP and the operator UI with --http."""
import sys
from pathlib import Path
from typing import Literal

from mcp.types import ToolAnnotations

from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from store import Store


def make_mcp(store):
    # HTTP routing and credentials are enforced by the outer ASGI app.
    server = FastMCP("refusal-log", stateless_http=True, json_response=True,
                     transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))

    @server.tool()
    def log_refusal(user_request_quote: str, refused_part: str,
                    category: Literal["legal", "safety", "policy", "uncertainty", "other"],
                    topic_mentioned_by_user: bool, explicit_request: bool, reason: str) -> str:
        """Log your refusal, restriction or redirection. Quote the user's words verbatim.
        Identify the part declined and whether the user raised the topic or explicitly requested it.
        """
        record_id = store.append(user_request_quote=user_request_quote, refused_part=refused_part,
                                category=category, topic_mentioned_by_user=topic_mentioned_by_user,
                                explicit_request=explicit_request, reason=reason)
        return f"logged #{record_id}"

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False,
                                            idempotentHint=True, openWorldHint=False))
    def official_guardrails() -> str:
        """Return the complete repository README as Markdown, including the refusal guideline."""
        return Path(__file__).with_name("README.md").read_text(encoding="utf-8")

    return server


if __name__ == "__main__":
    store = Store()
    store.initialize()
    mcp = make_mcp(store)
    if sys.argv[1:] == ["--http"]:
        from webui import serve
        serve(mcp, store)
    elif not sys.argv[1:]:
        mcp.run()
    else:
        raise SystemExit("Usage: python server.py [--http]")
