import socket

import uvicorn
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse

app = FastAPI()
clients: list[WebSocket] = []


@app.get("/", response_class=HTMLResponse)
async def index():
    return HTMLResponse(
        """
<!doctype html>
<html>
<head>
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Hotspot WebSocket Test</title>
</head>
<body>
  <h1>Hotspot WebSocket Test</h1>
  <input id="message" placeholder="Message">
  <button id="send">Send</button>
  <pre id="output"></pre>
  <script>
    const output = document.getElementById("output");
    const host = location.host;
    const socket = new WebSocket(`ws://${host}/ws`);
    socket.onmessage = (event) => {
      output.textContent += event.data + "\\n";
    };
    document.getElementById("send").onclick = () => {
      socket.send(document.getElementById("message").value);
      document.getElementById("message").value = "";
    };
  </script>
</body>
</html>
"""
    )


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    await websocket.accept()
    clients.append(websocket)
    try:
        while True:
            text = await websocket.receive_text()
            for client in list(clients):
                try:
                    await client.send_text(text)
                except WebSocketDisconnect:
                    clients.remove(client)
    except WebSocketDisconnect:
        pass
    finally:
        if websocket in clients:
            clients.remove(websocket)


def get_laptop_ip() -> str:
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.connect(("8.8.8.8", 80))
        return probe.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        probe.close()


if __name__ == "__main__":
    ip = get_laptop_ip()
    print(f"Open on phones: http://{ip}:8000/")
    uvicorn.run(app, host="0.0.0.0", port=8000)
