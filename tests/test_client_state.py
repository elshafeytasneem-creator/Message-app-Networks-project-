import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="Node.js is required for client-state tests")

CLIENT_STATE_SCRIPT = r"""
const assert = require("assert");
const fs = require("fs");
const vm = require("vm");

const input = JSON.parse(fs.readFileSync(0, "utf8"));
const codecs = require(input.codecsPath);

function createClient(storage) {
  const sockets = [];
  const scheduled = [];
  class FakeWebSocket {
    constructor(url) {
      this.url = url;
      this.readyState = 0;
      this.sent = [];
      sockets.push(this);
    }
    send(frame) {
      this.sent.push(codecs.json.decode_client_frame(frame));
    }
    close() {
      this.readyState = 3;
      if (this.onclose) this.onclose({ code: 1000 });
    }
    open() {
      this.readyState = 1;
      this.onopen();
    }
    receive(envelope) {
      this.onmessage({ data: codecs.json.encode_server_frame(envelope) });
    }
  }

  const localStorage = {
    getItem: (key) => storage.has(key) ? storage.get(key) : null,
    setItem: (key, value) => storage.set(key, value),
  };
  const context = {
    ChatCodecs: codecs,
    URLSearchParams,
    location: { search: "", protocol: "http:", host: "localhost:8000" },
    localStorage,
    WebSocket: FakeWebSocket,
    console,
    Date,
    Uint8Array,
    setTimeout: (callback, delay) => {
      scheduled.push({ callback, delay });
      return scheduled.length;
    },
    clearTimeout: () => {},
    setInterval: () => 1,
    clearInterval: () => {},
    window: { ChatCodecs: codecs },
  };
  vm.createContext(context);
  vm.runInContext(fs.readFileSync(input.clientPath, "utf8"), context);
  return {
    client: vm.runInContext("WSClient", context),
    sockets,
    scheduled,
  };
}

function message(msgId, seq, payload) {
  return {
    type: "msg",
    msg_id: msgId,
    seq,
    sender: "bob",
    recipient: "alice",
    payload,
    created_at: "2026-01-02T03:04:05Z",
  };
}

const storage = new Map();
const firstPage = createClient(storage);
const firstEvents = [];
firstPage.client.onMessage((event) => firstEvents.push(JSON.parse(JSON.stringify(event))));
firstPage.client.connect({ token: "token", username: "alice", proto: "json" });
const firstSocket = firstPage.sockets[0];
firstSocket.open();
assert.deepStrictEqual(firstSocket.sent[0], { type: "sync", last_seen_seq: 0 });

firstSocket.receive({
  type: "sync_batch",
  messages: [message("11111111-1111-4111-8111-111111111111", 3, "three")],
  has_more: true,
});
assert.deepStrictEqual(firstSocket.sent[1], { type: "sync", last_seen_seq: 3 });
firstSocket.receive({
  type: "sync_batch",
  messages: [message("22222222-2222-4222-8222-222222222222", 4, "four")],
  has_more: false,
});
assert.strictEqual(firstPage.client.lastSeenSeq(), 4);
assert.strictEqual(JSON.parse(storage.get("last_sync_seq:alice")), 4);

const delayed = message("33333333-3333-4333-8333-333333333333", 2, "delayed");
firstSocket.receive(delayed);
firstSocket.receive(delayed);
assert.strictEqual(firstEvents.filter((event) => event.msg_id === delayed.msg_id).length, 1);
assert.strictEqual(firstPage.client.lastSeenSeq(), 4);

const overlap = message("55555555-5555-4555-8555-555555555555", 5, "live and synced");
firstSocket.receive(overlap);
firstSocket.receive({ type: "sync_batch", messages: [overlap], has_more: false });
assert.strictEqual(firstEvents.filter((event) => event.msg_id === overlap.msg_id).length, 1);
assert.strictEqual(firstPage.client.lastSeenSeq(), 5);

const pending = {
  type: "msg",
  msg_id: "44444444-4444-4444-8444-444444444444",
  recipient: "bob",
  payload: "survives reload",
};
firstPage.client.send(pending);
assert.strictEqual(firstPage.client.pendingCount(), 1);
assert.deepStrictEqual(
  JSON.parse(storage.get("pending_messages:alice")),
  [pending],
);

const reloaded = createClient(storage);
reloaded.client.connect({ token: "token", username: "alice", proto: "json" });
const reloadedSocket = reloaded.sockets[0];
reloadedSocket.open();
assert.deepStrictEqual(reloadedSocket.sent[0], { type: "sync", last_seen_seq: 5 });
assert.deepStrictEqual(reloadedSocket.sent[1], pending);
assert.strictEqual(reloaded.client.pendingCount(), 1);
reloadedSocket.receive({ type: "ack", msg_id: pending.msg_id, seq: 5 });
assert.strictEqual(reloaded.client.pendingCount(), 0);
assert.deepStrictEqual(JSON.parse(storage.get("pending_messages:alice")), []);

const reconnect = createClient(new Map());
const statuses = [];
reconnect.client.onStatus((status) => statuses.push(status));
reconnect.client.connect({ token: "token", username: "alice", proto: "json" });
const reconnectSocket = reconnect.sockets[0];
reconnectSocket.open();
reconnectSocket.onclose({ code: 4408 });
assert(statuses.includes("offline"));
assert(!statuses.includes("unauthorized"));
assert.strictEqual(reconnect.scheduled[0].delay, 1000);
"""


def test_browser_socket_state_preserves_cursor_outbox_and_reconnect_behavior():
    completed = subprocess.run(
        [NODE, "-e", CLIENT_STATE_SCRIPT],
        cwd=ROOT,
        input=json.dumps(
            {
                "clientPath": str(ROOT / "client" / "ws_client.js"),
                "codecsPath": str(ROOT / "client" / "codecs.js"),
            }
        ),
        text=True,
        encoding="utf-8",
        capture_output=True,
        check=True,
        timeout=15,
    )
    assert completed.stdout == ""
