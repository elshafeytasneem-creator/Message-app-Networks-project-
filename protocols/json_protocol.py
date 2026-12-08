"""Member 3 Protocol A: the single JSON contract used by the submitted client."""
import json
from datetime import datetime, timezone
import message_history

MAX_FRAME = 32_768
class ProtocolError(ValueError): pass
CLIENT_FIELDS = {
    "msg":{"type","msg_id","recipient","payload"}, "group_msg":{"type","msg_id","group_id","payload"},
    "sync":{"type","last_seen_seq"}, "ping":{"type"}, "pong":{"type"},
}
SERVER_TYPES={"msg","group_msg","ack","sync_batch","ping","pong","error"}

def _check_client(obj):
    if not isinstance(obj,dict) or obj.get("type") not in CLIENT_FIELDS: raise ProtocolError("BAD_FORMAT: unknown type")
    allowed=CLIENT_FIELDS[obj["type"]]
    if set(obj)!=allowed: raise ProtocolError("BAD_FORMAT: missing or unexpected field")
    if obj["type"]=="sync" and (not isinstance(obj["last_seen_seq"],int) or obj["last_seen_seq"]<0): raise ProtocolError("BAD_FORMAT: invalid sequence")
    if obj["type"]=="group_msg" and (not isinstance(obj["group_id"],int) or obj["group_id"]<1): raise ProtocolError("BAD_FORMAT: invalid group")
    return obj

def encode_client(obj):
    text=json.dumps(_check_client(obj),ensure_ascii=False,separators=(",",":"))
    if len(text.encode("utf-8"))>MAX_FRAME: raise ProtocolError("BAD_FORMAT: frame too large")
    return text

def decode(text):
    if len(text.encode("utf-8"))>MAX_FRAME: raise ProtocolError("BAD_FORMAT: frame too large")
    try: obj=json.loads(text)
    except json.JSONDecodeError: raise ProtocolError("BAD_FORMAT: invalid JSON") from None
    obj=_check_client(obj)
    if obj["type"]=="msg": return {"type":"send","msg_id":obj["msg_id"],"kind":"private","to":obj["recipient"],"body":obj["payload"]}
    if obj["type"]=="group_msg":
        name=message_history.group_name(obj["group_id"])
        return {"type":"send","msg_id":obj["msg_id"],"kind":"group","to":name or str(obj["group_id"]),"group_id":obj["group_id"],"body":obj["payload"]}
    if obj["type"]=="sync": return {"type":"sync","last_seq":obj["last_seen_seq"]}
    return {"type":obj["type"]}

def _created(ts): return datetime.fromtimestamp(float(ts),timezone.utc).isoformat().replace("+00:00","Z")
def _group_id(name):
    for group in message_history.list_groups():
        if group["name"]==name:return group["id"]
    return 0

def encode(msg):
    typ=msg.get("type")
    if typ=="msg":
        if msg.get("kind")=="group":
            out={"type":"group_msg","msg_id":msg["msg_id"],"seq":int(msg["seq"]),"sender":msg["sender"],"group_id":msg.get("group_id") or _group_id(msg["to"]),"payload":msg["body"],"created_at":_created(msg["ts"])}
        else: out={"type":"msg","msg_id":msg["msg_id"],"seq":int(msg["seq"]),"sender":msg["sender"],"recipient":msg["to"],"payload":msg["body"],"created_at":_created(msg["ts"])}
    elif typ=="ack": out={"type":"ack","msg_id":msg["msg_id"],"seq":int(msg["seq"])}
    elif typ=="error": out={"type":"error","code":"BAD_FORMAT","detail":msg.get("reason","")}
    elif typ in {"ping","pong"}: out={"type":typ}
    elif typ=="sync_done": out={"type":"sync_batch","messages":[]}
    else: out={"type":"pong"}
    return json.dumps(out,ensure_ascii=False,separators=(",",":"))

def decode_server(text):
    try: obj=json.loads(text)
    except json.JSONDecodeError: raise ProtocolError("invalid server JSON") from None
    if obj.get("type") not in SERVER_TYPES: raise ProtocolError("invalid server type")
    return obj
