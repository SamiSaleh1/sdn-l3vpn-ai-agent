"""How the agent starts its tool server (agent/server.py)."""
import os
import sys
from pathlib import Path

from mcp import StdioServerParameters

ROOT = Path(__file__).resolve().parent.parent


def server_parameters() -> StdioServerParameters:
    """The server is a separate program. It receives the SDN_ variables, not the keys of the models."""
    settings = {name: value for name, value in os.environ.items() if name.startswith("SDN_")}
    return StdioServerParameters(command=sys.executable, args=["-m", "agent.server"], env=settings, cwd=ROOT)
