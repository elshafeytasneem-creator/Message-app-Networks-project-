from pathlib import Path
import socket

import uvicorn
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from .config import HOST, PORT


# Resolve the client directory relative to this file, not the current directory.
BASE_DIR = Path(__file__).resolve().parent.parent
CLIENT_DIR = BASE_DIR / "client"

app = FastAPI()

# M4 API router: contract paths use /api; confirm router export and prefix ownership with M4.
# from .api_routes import router
# app.include_router(router, prefix="/api")

# Task 4 WebSocket endpoint placeholder. WebSocket handling is not implemented here.
# from fastapi import WebSocket
# @app.websocket("/ws")
# async def websocket_endpoint(websocket: WebSocket):
#     ...

# Keep this catch-all static mount last so it does not shadow API or WebSocket routes.
app.mount("/", StaticFiles(directory=CLIENT_DIR, html=True), name="client")


def local_ip():
    """Return the LAN IP selected for outbound traffic, or loopback if unavailable."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("10.255.255.255", 1))
            return sock.getsockname()[0]
    except OSError:
        return "127.0.0.1"


if __name__ == "__main__":
    print(f"Local URL: http://127.0.0.1:{PORT}")
    print(f"LAN URL: http://{local_ip()}:{PORT}")
    print(f"Dashboard URL: http://{local_ip()}:{PORT}/dashboard.html")
    uvicorn.run(app, host=HOST, port=PORT)
