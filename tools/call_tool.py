"""Call one tool of the AI agent by hand, without a language model.

Usage: python tools/call_tool.py                                   (list the tools)
       python tools/call_tool.py get_bgp_neighbors pe1 cust-a      (call one tool)
       python tools/call_tool.py propose_change cust-a "a test" "[]"
"""
import asyncio
import json
import sys
from pathlib import Path

from mcp import Client

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent.connection import server_parameters  # noqa: E402


async def main(arguments: list[str]) -> int:
    async with Client(server_parameters()) as client:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
        if not arguments:
            for name, tool in tools.items():
                print(f"{name} {' '.join(tool.input_schema.get('properties', {}))}")
                print(f"    {tool.description.splitlines()[0]}")
            return 0
        name, *values = arguments
        if name not in tools:
            print(f"Unknown tool: {name}")
            return 1
        parameters = list(tools[name].input_schema.get("properties", {}))
        if len(values) != len(parameters):
            print(f"Usage: {name} {' '.join(parameters)}")
            return 1
        # A list is written in JSON.
        values = [json.loads(value) if value.startswith("[") else value for value in values]
        result = await client.call_tool(name, dict(zip(parameters, values, strict=True)))
        for block in result.content:
            try:
                print(json.dumps(json.loads(block.text), indent=2))
            except ValueError:
                print(block.text)
        return 1 if result.is_error else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1:])))
