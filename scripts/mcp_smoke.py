"""Live MCP check: create a token through the API, then call the MCP tools as an MCP client would."""

import asyncio
import json

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

BASE = "http://127.0.0.1:8300"


async def main():
    with httpx.Client(base_url=BASE, headers={"X-Chartwise": "1"}) as c:
        c.post("/api/auth/login", json={"username": "dr.raman", "password": "chartwise-demo"}).raise_for_status()
        tok = c.post("/api/tokens", json={"label": "smoke test", "days": 1}).json()
    for label, token in (("valid token", tok["token"]), ("bad token", "cwt_not-a-real-token")):
        try:
            async with (
                create_mcp_http_client(headers={"Authorization": f"Bearer {token}"}) as http,
                streamable_http_client(f"{BASE}/mcp", http_client=http) as streams,
                ClientSession(streams[0], streams[1]) as s,
            ):
                await s.initialize()
                tools = [t.name for t in (await s.list_tools()).tools]
                pts = json.loads((await s.call_tool("list_patients", {})).content[0].text)
                pid = pts[0]["id"] if isinstance(pts, list) else pts["id"]
                ans = await s.call_tool("ask_nora", {"patient_id": pid, "question": "What allergies are recorded?"})
                other = await s.call_tool("patient_summary", {"patient_id": "P024"})
                print(label, "-> tools", tools)
                print("   ask_nora:", ans.content[0].text[:160])
                print(
                    "   unassigned patient:",
                    "refused" if getattr(other, "is_error", False) else "LEAK",
                    other.content[0].text[:80],
                )
        except BaseException as e:
            subs = getattr(e, "exceptions", [e])
            while subs and hasattr(subs[0], "exceptions"):
                subs = subs[0].exceptions
            print(label, "-> refused:", [f"{type(x).__name__}: {str(x)[:160]}" for x in subs])
    with httpx.Client(base_url=BASE, headers={"X-Chartwise": "1"}) as c:
        c.post("/api/auth/login", json={"username": "dr.raman", "password": "chartwise-demo"})
        c.delete(f"/api/tokens/{tok['id']}")


asyncio.run(main())
