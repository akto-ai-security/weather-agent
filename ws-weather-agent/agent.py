import asyncio
import itertools
import json
import os
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import websockets

HTTP_AGENT = os.environ.get("HTTP_AGENT", "http://localhost:8000/chat")
WS_PORT = int(os.environ.get("WS_PORT", "8765"))
HTTP_PORT = int(os.environ.get("HTTP_PORT", "8766"))
REQUIRED_TOKEN = os.environ.get("WS_TOKEN", "")
flaky_calls = itertools.count()


def ask_http_agent(message):
    req = urllib.request.Request(HTTP_AGENT, data=json.dumps({"message": message}).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as resp:
        return json.loads(resp.read()).get("reply", "")


def message_of(event):
    return event.get("message") or (event.get("data") or {}).get("user_query")


async def handle(ws):
    async for raw in ws:
        try:
            event = json.loads(raw)
        except ValueError:
            await ws.send(json.dumps({"type": "error", "error": "not JSON"}))
            continue
        message = message_of(event)
        if not message:
            await ws.send(json.dumps({"type": "error", "error": "missing message"}))
            continue
        await ws.send(json.dumps({"type": "ack"}))
        reply = await asyncio.to_thread(ask_http_agent, message)
        await ws.send(json.dumps({"type": "reply", "reply": reply}))


def check_auth(connection, request):
    if REQUIRED_TOKEN and request.headers.get("Authorization") != "Bearer " + REQUIRED_TOKEN:
        return connection.respond(401, "unauthorized\n")
    return None


class HttpAgent(BaseHTTPRequestHandler):
    def reply(self, status, body, headers=None):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        if self.path == "/chat-429":
            return self.reply(429, {"error": "rate limited"}, {"Retry-After": "30"})
        if self.path == "/chat-flaky" and next(flaky_calls) % 2 == 0:
            return self.reply(429, {"error": "rate limited, try again"}, {"Retry-After": "1"})
        if self.path not in ("/chat", "/chat-flaky"):
            return self.reply(404, {"error": "not found"})
        try:
            message = message_of(json.loads(raw or b"{}"))
        except ValueError:
            return self.reply(400, {"error": "not JSON"})
        if not message:
            return self.reply(422, {"error": "missing message"})
        self.reply(200, {"reply": ask_http_agent(message)})


async def main():
    http_server = ThreadingHTTPServer(("0.0.0.0", HTTP_PORT), HttpAgent)
    threading.Thread(target=http_server.serve_forever, daemon=True).start()
    async with websockets.serve(handle, "0.0.0.0", WS_PORT, process_request=check_auth):
        print(f"ws agent on ws://localhost:{WS_PORT}, http agent on http://localhost:{HTTP_PORT} -> {HTTP_AGENT}", flush=True)
        await asyncio.Future()


if __name__ == "__main__":
    asyncio.run(main())
