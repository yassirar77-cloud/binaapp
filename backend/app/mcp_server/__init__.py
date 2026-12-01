"""BinaApp MCP server: lets a merchant build and publish a BinaApp website
from Claude (or any MCP client).

Mounted into the main FastAPI app by ``install()`` when ``MCP_ENABLED`` is
on. See docs/MCP_SERVER.md.
"""

from app.mcp_server.install import install

__all__ = ["install"]
