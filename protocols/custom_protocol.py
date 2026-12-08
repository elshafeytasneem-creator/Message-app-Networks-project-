"""Member 3 Protocol B: the submitted C1 pipe-delimited contract."""
import json_protocol as jsonp
import message_history
MAX_FRAME=jsonp.MAX_FRAME

def _esc(value, equals=False):
    text=str(value).replace("\\","\\\\").replace("|","\\|").replace("\n","\\n").replace("\r","\\r")
    return text.replace("=","\\e") if equals else text

def _unesc(text):
    out=[]; i=0; values={"\\":"\\","|":"|","n":"\n","r":"\r","e":"="}
    while i<len(text):
        if text[i]!="\\": out.append(text[i]); i+=1; continue
        i+=1
        if i>=len(text) or text[i] not in values: raise jsonp.ProtocolError("BAD_FORMAT: bad escape")
        out.append(values[text[i]]); i+=1
    return "".join(out)

def _split(text):
    parts=[]; cur=[]; i=0
    while i<len(text):
        if text[i]=="\\":
            if i+1>=len(text): raise jsonp.ProtocolError("BAD_FORMAT: bad escape")
            cur.extend((text[i],text[i+1])); i+=2
        elif text[i]=="|": parts.append("".join(cur));cur=[];i+=1
        else: cur.append(text[i]);i+=1
    parts.append("".join(cur));return parts

def decode(text):
    if len(text.encode("utf-8"))>MAX_FRAME or "\x00" in text: raise jsonp.ProtocolError("BAD_FORMAT: bad frame")
    parts=_split(text)
    if len(parts)<2 or parts[0]!="C1": raise jsonp.ProtocolError("BAD_FORMAT: missing C1 marker")
    typ=parts[1]; fields={}; payload=None
    for index,part in enumerate(parts[2:],start=2):
        if "=" not in part: raise jsonp.ProtocolError("BAD_FORMAT: bad field")
        key,raw=part.split("=",1)
        if key in fields or (key=="PAYLOAD" and payload is not None): raise jsonp.ProtocolError("BAD_FORMAT: duplicate field")
        if key=="PAYLOAD":
            if index!=len(parts)-1: raise jsonp.ProtocolError("BAD_FORMAT: PAYLOAD must be last")
            payload=_unesc(raw);continue
        if key in {"group_id","last_seen_seq"}:
            if not raw.isdigit(): raise jsonp.ProtocolError("BAD_FORMAT: invalid integer")
            fields[key]=int(raw)
        elif key in {"msg_id","recipient","sender","created_at","code"}: fields[key]=_unesc(raw)
        else: raise jsonp.ProtocolError("BAD_FORMAT: unknown field")
    if typ=="msg":
        if not {"msg_id","recipient"}<=fields.keys(): raise jsonp.ProtocolError("BAD_FORMAT: incomplete msg")
        return {"type":"send","msg_id":fields["msg_id"],"kind":"private","to":fields["recipient"],"body":payload or ""}
    if typ=="group_msg":
        if not {"msg_id","group_id"}<=fields.keys(): raise jsonp.ProtocolError("BAD_FORMAT: incomplete group_msg")
        gid=fields["group_id"];name=message_history.group_name(gid)
        return {"type":"send","msg_id":fields["msg_id"],"kind":"group","to":name or str(gid),"group_id":gid,"body":payload or ""}
    if typ=="sync":
        if "last_seen_seq" not in fields: raise jsonp.ProtocolError("BAD_FORMAT: incomplete sync")
        return {"type":"sync","last_seq":fields["last_seen_seq"]}
    if typ in {"ping","pong"}: return {"type":typ}
    raise jsonp.ProtocolError("BAD_FORMAT: unsupported type")

def _created(ts):
    from datetime import datetime,timezone
    return datetime.fromtimestamp(float(ts),timezone.utc).isoformat().replace("+00:00","Z")
def _group_id(name):
    for group in message_history.list_groups():
        if group["name"]==name:return group["id"]
    return 0

def encode(msg):
    typ=msg.get("type")
    if typ=="msg":
        if msg.get("kind")=="group": parts=["C1","group_msg",f"msg_id={_esc(msg['msg_id'])}",f"seq={int(msg['seq'])}",f"sender={_esc(msg['sender'])}",f"group_id={msg.get('group_id') or _group_id(msg['to'])}",f"created_at={_esc(_created(msg['ts']))}",f"PAYLOAD={_esc(msg['body'],True)}"]
        else: parts=["C1","msg",f"msg_id={_esc(msg['msg_id'])}",f"seq={int(msg['seq'])}",f"sender={_esc(msg['sender'])}",f"recipient={_esc(msg['to'])}",f"created_at={_esc(_created(msg['ts']))}",f"PAYLOAD={_esc(msg['body'],True)}"]
    elif typ=="ack": parts=["C1","ack",f"msg_id={_esc(msg['msg_id'])}",f"seq={int(msg['seq'])}"]
    elif typ=="error": parts=["C1","error","code=BAD_FORMAT",f"PAYLOAD={_esc(msg.get('reason',''),True)}"]
    elif typ in {"ping","pong"}: parts=["C1",typ]
    else: parts=["C1","pong"]
    return "|".join(parts)

def encode_client(obj):
    typ=obj.get("type")
    if typ=="msg": parts=["C1","msg",f"msg_id={_esc(obj['msg_id'])}",f"recipient={_esc(obj['recipient'])}",f"PAYLOAD={_esc(obj['payload'],True)}"]
    elif typ=="group_msg": parts=["C1","group_msg",f"msg_id={_esc(obj['msg_id'])}",f"group_id={int(obj['group_id'])}",f"PAYLOAD={_esc(obj['payload'],True)}"]
    elif typ=="sync": parts=["C1","sync",f"last_seen_seq={int(obj['last_seen_seq'])}"]
    elif typ in {"ping","pong"}: parts=["C1",typ]
    else: raise jsonp.ProtocolError("BAD_FORMAT: unsupported type")
    return "|".join(parts)

def decode_server(text):
    parts=_split(text)
    if len(parts)<2 or parts[0]!="C1": raise jsonp.ProtocolError("invalid server frame")
    typ=parts[1]; fields={}; payload=None
    for index,part in enumerate(parts[2:],start=2):
        key,raw=part.split("=",1)
        if key=="PAYLOAD": payload=_unesc(raw)
        elif key=="seq": fields[key]=int(raw)
        else: fields[key]=_unesc(raw)
    out={"type":typ};out.update(fields)
    if payload is not None: out["payload"]=payload
    return out
