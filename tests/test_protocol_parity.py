import json
import shutil
import subprocess
from pathlib import Path

import pytest

from protocols import custom_protocol, json_protocol

ROOT = Path(__file__).resolve().parent.parent
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="Node.js is required for codec parity")

CLIENT_MESSAGE = {
    "type": "msg",
    "msg_id": "d9769f34-4179-4afe-b681-92b80d2f3e24",
    "recipient": "bob",
    "payload": 'مرحبا | "quoted" {brace} \\ literal\\n and\na real newline 😀',
}
SERVER_MESSAGE = {
    "type": "msg",
    "msg_id": CLIENT_MESSAGE["msg_id"],
    "seq": 7,
    "sender": "alice",
    "recipient": "bob",
    "payload": CLIENT_MESSAGE["payload"],
    "created_at": "2026-01-02T03:04:05Z",
}
SYNC_BATCH = {"type": "sync_batch", "messages": [SERVER_MESSAGE], "has_more": True}
NODE_CODEC_SCRIPT = """
const fs = require("fs");
const input = JSON.parse(fs.readFileSync(0, "utf8"));
const codec = require(input.modulePath)[input.protocol];
const encode = input.direction === "client"
  ? codec.encode_client_frame : codec.encode_server_frame;
const decode = input.direction === "client"
  ? codec.decode_client_frame : codec.decode_server_frame;
const frame = encode(input.envelope);
process.stdout.write(JSON.stringify({frame, decoded: decode(frame)}));
"""


def _javascript_codec(protocol, direction, envelope):
    completed = subprocess.run(
        [NODE, "-e", NODE_CODEC_SCRIPT],
        cwd=ROOT,
        input=json.dumps(
            {
                "modulePath": str(ROOT / "client" / "codecs.js"),
                "protocol": protocol,
                "direction": direction,
                "envelope": envelope,
            },
            ensure_ascii=True,
        ),
        text=True,
        encoding="utf-8",
        capture_output=True,
        check=True,
        timeout=15,
    )
    return json.loads(completed.stdout)


@pytest.mark.parametrize(
    ("name", "python_codec"),
    [("json", json_protocol), ("custom", custom_protocol)],
)
def test_client_codec_wire_matches_between_python_and_javascript(name, python_codec):
    javascript = _javascript_codec(name, "client", CLIENT_MESSAGE)
    python_frame = python_codec.encode_client(CLIENT_MESSAGE)

    assert javascript["frame"] == python_frame
    assert javascript["decoded"] == CLIENT_MESSAGE
    assert python_codec.decode_text(javascript["frame"], "client_to_server") == CLIENT_MESSAGE


@pytest.mark.parametrize(
    ("name", "python_codec"),
    [("json", json_protocol), ("custom", custom_protocol)],
)
def test_server_codec_wire_matches_between_python_and_javascript(name, python_codec):
    javascript = _javascript_codec(name, "server", SERVER_MESSAGE)
    python_frame = (
        python_codec.encode_json(SERVER_MESSAGE)
        if name == "json"
        else python_codec.encode_custom(SERVER_MESSAGE)
    )

    assert javascript["frame"] == python_frame
    assert javascript["decoded"] == SERVER_MESSAGE
    assert python_codec.decode_text(javascript["frame"], "server_to_client") == SERVER_MESSAGE


@pytest.mark.parametrize(
    ("name", "python_codec"),
    [("json", json_protocol), ("custom", custom_protocol)],
)
def test_sync_batch_codec_wire_matches_between_python_and_javascript(name, python_codec):
    javascript = _javascript_codec(name, "server", SYNC_BATCH)
    python_frame = (
        python_codec.encode_json(SYNC_BATCH)
        if name == "json"
        else python_codec.encode_custom(SYNC_BATCH)
    )

    assert javascript["frame"] == python_frame
    assert javascript["decoded"] == SYNC_BATCH
    assert python_codec.decode_text(javascript["frame"], "server_to_client") == SYNC_BATCH
