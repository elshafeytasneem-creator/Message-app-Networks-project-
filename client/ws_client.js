// ws_client.js  (Member 2)
// Socket layer of the chat client. Follows docs/api_contract.md and docs/protocol_spec.md.
//
// What the UI (app.js) uses:
//   WSClient.connect({token, username, proto})  open the socket ("json" or "custom")
//   WSClient.send(envelope)                     msg / group_msg, kept "pending" until the ACK arrives
//   WSClient.setProtocol(proto)                 reconnect using the other codec
//   WSClient.onMessage(cb)  WSClient.onStatus(cb)  WSClient.close()
//
// Phase 1: a fake server runs inside the browser (MockServer below), so no real server is needed.
// Phase 2: open the page with  ?mock=0  (or change the default on the next line).

const USE_MOCK = new URLSearchParams(location.search).get("mock") !== "0";

const ACK_RESEND_MS = 3000;                         // contract: resend every 3 s until ACK
const BACKOFF_MS = [1000, 2000, 4000, 8000, 10000]; // contract: 1,2,4,8,10 s (then stays at 10)
const PING_MS = 20000;

// ---------------------------------------------------------------------------
// Small helpers
// ---------------------------------------------------------------------------
function uuid() {
  // crypto.randomUUID only exists on https / localhost. On a phone opening
  // http://192.168.x.x it is missing, so we build the UUID ourselves.
  if (window.crypto && crypto.randomUUID) return crypto.randomUUID();
  const b = new Uint8Array(16);
  crypto.getRandomValues(b);
  b[6] = (b[6] & 0x0f) | 0x40;
  b[8] = (b[8] & 0x3f) | 0x80;
  const h = Array.from(b, (x) => x.toString(16).padStart(2, "0")).join("");
  return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`;
}

function lsGet(key, fallback) {
  try {
    const v = localStorage.getItem(key);
    return v === null ? fallback : JSON.parse(v);
  } catch (e) { return fallback; }
}
function lsSet(key, value) {
  try { localStorage.setItem(key, JSON.stringify(value)); } catch (e) { /* storage blocked: ignore */ }
}

// ---------------------------------------------------------------------------
// Codecs: Protocol A (JSON) and Protocol B (custom "C1|..." text)
// These are simple stand-ins that follow docs/protocol_spec.md so the client works
// on its own. In Phase 2 M3's JS codecs can replace them: WSClient.codecs.json = ...
// A codec only needs encode_client_frame(envelope) and decode_server_frame(text).
// ---------------------------------------------------------------------------
const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

// Fields each type may contain (extra fields are rejected by the spec).
const ALLOWED = {
  msg:        ["type", "msg_id", "seq", "sender", "recipient", "payload", "created_at"],
  group_msg:  ["type", "msg_id", "seq", "sender", "group_id", "payload", "created_at"],
  ack:        ["type", "msg_id", "seq"],
  sync:       ["type", "last_seen_seq"],
  sync_batch: ["type", "messages"],
  ping:       ["type"],
  pong:       ["type"],
  error:      ["type", "code", "detail"],
};
const JSON_ORDER = ["type", "msg_id", "seq", "sender", "recipient", "group_id", "payload",
                    "created_at", "last_seen_seq", "messages", "code", "detail"];

function badFormat(detail) {
  const e = new Error("BAD_FORMAT: " + detail);
  e.code = "BAD_FORMAT";
  return e;
}

function validate(env) {
  if (!env || typeof env !== "object" || !ALLOWED[env.type]) throw badFormat("unknown type");
  for (const k of Object.keys(env)) {
    if (!ALLOWED[env.type].includes(k)) throw badFormat("unexpected field " + k);
  }
  if ("msg_id" in env && !UUID_RE.test(env.msg_id)) throw badFormat("msg_id is not a UUID");
  return env;
}

// ----- Protocol A: JSON -----
function jsonOrdered(env) {
  const out = {};
  for (const k of JSON_ORDER) {
    if (!(k in env)) continue;
    out[k] = k === "messages" ? env[k].map(jsonOrdered) : env[k];
  }
  return out;
}
function jsonEncode(env) {
  validate(env);
  return JSON.stringify(jsonOrdered(env));
}
function jsonDecode(text) {
  let env;
  try { env = JSON.parse(text); } catch (e) { throw badFormat("not JSON"); }
  validate(env);
  if (env.type === "sync_batch") {
    if (!Array.isArray(env.messages)) throw badFormat("messages must be a list");
    env.messages.forEach(validate);
  }
  return env;
}

// ----- Protocol B: C1|type|field=value|...|PAYLOAD=text -----
// Escapes: \\ for backslash, \| for pipe, \n, \r, and \e for "=" (inside message payloads).
function esc(s, escapeEquals) {
  return s.replace(/[\\|\n\r=]/g, (c) =>
    c === "\\" ? "\\\\" : c === "|" ? "\\|" : c === "\n" ? "\\n" : c === "\r" ? "\\r"
    : (escapeEquals ? "\\e" : "="));
}
function unesc(s) {
  let out = "";
  for (let i = 0; i < s.length; i++) {
    const c = s[i];
    if (c !== "\\") { out += c; continue; }
    const n = s[++i];
    if (n === "\\") out += "\\";
    else if (n === "|") out += "|";
    else if (n === "n") out += "\n";
    else if (n === "r") out += "\r";
    else if (n === "e") out += "=";
    else throw badFormat("bad escape");
  }
  return out;
}
function splitOnPipes(s) {            // split on "|" that is not escaped
  const parts = [];
  let cur = "";
  for (let i = 0; i < s.length; i++) {
    const c = s[i];
    if (c === "\\") { cur += c + (s[i + 1] === undefined ? "" : s[i + 1]); i++; }
    else if (c === "|") { parts.push(cur); cur = ""; }
    else cur += c;
  }
  parts.push(cur);
  return parts;
}

const CUSTOM_FIELDS = ["msg_id", "seq", "sender", "recipient", "group_id", "created_at", "last_seen_seq", "code"];
const INT_FIELDS = new Set(["seq", "group_id", "last_seen_seq", "count"]);

function customEncode(env) {
  validate(env);
  const parts = ["C1", env.type];
  for (const k of CUSTOM_FIELDS) {
    if (env[k] !== undefined) parts.push(k + "=" + esc(String(env[k]), false));
  }
  if (env.type === "sync_batch") {
    parts.push("count=" + env.messages.length);
    parts.push("PAYLOAD=" + esc(env.messages.map(customEncode).join("\n"), false));
  } else if (env.type === "msg" || env.type === "group_msg") {
    parts.push("PAYLOAD=" + esc(env.payload, true));
  } else if (env.type === "error") {
    parts.push("PAYLOAD=" + esc(env.detail || "", true));
  }
  return parts.join("|");
}
function customDecode(text) {
  if (typeof text !== "string" || text.includes("\0")) throw badFormat("bad frame");
  const parts = splitOnPipes(text);
  if (parts[0] !== "C1") throw badFormat("missing C1 marker");
  const type = parts[1];
  if (!ALLOWED[type]) throw badFormat("unknown type");
  const env = { type };
  const names = new Set();
  let count = null;
  let payloadRaw;
  for (let i = 2; i < parts.length; i++) {
    const eq = parts[i].indexOf("=");
    if (eq < 1) throw badFormat("bad field");
    const name = parts[i].slice(0, eq);
    const raw = parts[i].slice(eq + 1);
    if (names.has(name)) throw badFormat("duplicate field " + name);
    names.add(name);
    if (name === "PAYLOAD") {
      if (i !== parts.length - 1) throw badFormat("PAYLOAD must be the last field");
      payloadRaw = raw;
    } else if (INT_FIELDS.has(name)) {
      if (!/^\d+$/.test(raw)) throw badFormat(name + " must be digits");
      if (name === "count") count = Number(raw); else env[name] = Number(raw);
    } else if (CUSTOM_FIELDS.includes(name)) {
      env[name] = unesc(raw);
    } else {
      throw badFormat("unknown field " + name);
    }
  }
  if (count !== null && type !== "sync_batch") throw badFormat("count not allowed here");
  if (type === "sync_batch") {
    if (payloadRaw === undefined || count === null) throw badFormat("sync_batch needs count and PAYLOAD");
    const inner = unesc(payloadRaw);
    env.messages = inner === "" ? [] : inner.split("\n").map(customDecode);
    if (env.messages.length !== count) throw badFormat("count does not match messages");
  } else if (payloadRaw !== undefined) {
    env[type === "error" ? "detail" : "payload"] = unesc(payloadRaw);
  }
  return validate(env);
}

function makeCodec(encode, decode) {
  return {
    encode_client_frame: encode, decode_server_frame: decode,   // what the client uses
    encode_server_frame: encode, decode_client_frame: decode,   // used only by the mock server
  };
}

// ---------------------------------------------------------------------------
// WSClient: the real logic (works the same with the mock or the real server)
// ---------------------------------------------------------------------------
const WSClient = (() => {
  const codecs = { json: makeCodec(jsonEncode, jsonDecode), custom: makeCodec(customEncode, customDecode) };

  let ws = null;
  let session = null;                 // {token, username}
  let proto = "json";
  let messageCb = () => {};
  let statusCb = () => {};

  let active = false;                 // true between connect() and close()/auth failure
  let attempt = 0;                    // reconnect attempts since the last good connection
  let reconnectTimer = null;
  let pingTimer = null;
  let resendTimer = null;
  let lastSeenSeq = 0;

  const seen = new Set();             // msg_ids already shown (client-side dedupe)
  const pending = new Map();          // msg_id -> {env, lastSent}   (resend until ACK)

  const emit = (m) => messageCb(m);
  const setStatus = (s) => statusCb(s);
  const seqKey = () => "last_seen_seq:" + session.username;

  function bumpSeq(seq) {
    if (Number.isInteger(seq) && seq > lastSeenSeq) {
      lastSeenSeq = seq;
      lsSet(seqKey(), lastSeenSeq);
    }
  }

  function sendRaw(env) {
    if (!ws || ws.readyState !== 1) return false;
    try { ws.send(codecs[proto].encode_client_frame(env)); return true; }
    catch (e) { console.warn("could not send", e); return false; }
  }

  function open() {
    clearTimeout(reconnectTimer);
    setStatus("connecting");
    const scheme = location.protocol === "https:" ? "wss" : "ws";
    const url = `${scheme}://${location.host}/ws?token=${encodeURIComponent(session.token)}&proto=${proto}`;
    const sock = USE_MOCK ? new MockSocket(url) : new WebSocket(url);
    ws = sock;

    sock.onopen = () => {
      if (sock !== ws) return;
      attempt = 0;
      setStatus("online");
      sendRaw({ type: "sync", last_seen_seq: lastSeenSeq });    // contract: sync right after every connect
      pending.forEach((p) => { if (sendRaw(p.env)) p.lastSent = Date.now(); });
      clearInterval(pingTimer);
      pingTimer = setInterval(() => sendRaw({ type: "ping" }), PING_MS);
    };
    sock.onmessage = (ev) => { if (sock === ws) handleFrame(ev.data); };
    sock.onclose = (ev) => {
      if (sock !== ws) return;                  // an old socket we already replaced
      ws = null;
      clearInterval(pingTimer);
      if (!active) return;
      if (ev && ev.code === 1008) {             // server rejected the token or protocol
        active = false;
        setStatus("unauthorized");
        return;
      }
      setStatus("offline");
      const delay = BACKOFF_MS[Math.min(attempt, BACKOFF_MS.length - 1)];
      attempt++;
      reconnectTimer = setTimeout(open, delay);
    };
    sock.onerror = () => {};                    // onclose always follows
  }

  function handleFrame(text) {
    let env;
    try { env = codecs[proto].decode_server_frame(text); }
    catch (e) { console.warn("dropped bad frame:", e.message); return; }

    switch (env.type) {
      case "ping": sendRaw({ type: "pong" }); break;
      case "pong": break;
      case "ack":
        pending.delete(env.msg_id);
        bumpSeq(env.seq);
        emit(env);
        break;
      case "msg":
      case "group_msg": handleIncoming(env); break;
      case "sync_batch": env.messages.forEach(handleIncoming); break;
      case "error":
        if (env.code !== "DUPLICATE") emit(env);   // DUPLICATE is only informational
        break;
    }
  }

  function handleIncoming(m) {
    bumpSeq(m.seq);
    // Our own message coming back (for example in a sync) counts as an ACK.
    if (pending.has(m.msg_id)) {
      pending.delete(m.msg_id);
      emit({ type: "ack", msg_id: m.msg_id, seq: m.seq });
      return;
    }
    if (seen.has(m.msg_id)) return;            // duplicate: skip
    seen.add(m.msg_id);
    emit(m);
  }

  function startResendLoop() {
    clearInterval(resendTimer);
    resendTimer = setInterval(() => {
      const now = Date.now();
      pending.forEach((p) => {
        if (now - p.lastSent >= ACK_RESEND_MS && sendRaw(p.env)) p.lastSent = now;
      });
    }, 500);
  }

  return {
    codecs,
    connect({ token, username, proto: p }) {
      session = { token, username };
      proto = p === "custom" ? "custom" : "json";
      lastSeenSeq = lsGet(seqKey(), 0);
      active = true;
      attempt = 0;
      startResendLoop();
      open();
    },
    send(env) {                                // env: msg or group_msg without sender/seq/created_at
      seen.add(env.msg_id);
      const p = { env, lastSent: 0 };
      pending.set(env.msg_id, p);
      if (sendRaw(env)) p.lastSent = Date.now();
    },
    setProtocol(p) {                           // one connection = one codec, so reconnect
      proto = p === "custom" ? "custom" : "json";
      if (!active) return;
      const old = ws;
      ws = null;
      if (old) { try { old.close(); } catch (e) {} }
      clearInterval(pingTimer);
      attempt = 0;
      open();
    },
    seed(ids) { ids.forEach((id) => seen.add(id)); },   // msg_ids the app already has
    close() {
      active = false;
      clearTimeout(reconnectTimer);
      clearInterval(pingTimer);
      clearInterval(resendTimer);
      const old = ws;
      ws = null;
      if (old) { try { old.close(); } catch (e) {} }
      pending.clear();
      seen.clear();
      setStatus("offline");
    },
    onMessage(cb) { messageCb = cb; },
    onStatus(cb) { statusCb = cb; },
    pendingCount() { return pending.size; },
    lastSeenSeq() { return lastSeenSeq; },
  };
})();

// ---------------------------------------------------------------------------
// MockServer + MockSocket: a fake server for Phase 1. It follows the same contract
// (REST login, token, sync, ACK with seq, duplicate handling), so the client code
// above is exactly what will talk to the real server in Phase 2.
// ---------------------------------------------------------------------------
const MockServer = (() => {
  const users = { alice: "123", bob: "123", carol: "123" };   // username -> password
  const userIds = { alice: 1, bob: 2, carol: 3 };
  let nextUserId = 4;
  const groups = [{ id: 1, name: "Study Group", members: new Set(["alice", "bob"]) }];
  let nextGroupId = 2;
  const messages = [];                // every stored message, in seq order
  const byId = new Map();
  let seq = 0;
  let swallow = 0;                    // test helper: skip this many ACKs
  let current = null;                 // the one connected mock socket

  const now = () => new Date().toISOString().replace(/\.\d+Z$/, "Z");

  function store(m) {
    m.seq = ++seq;
    m.created_at = now();
    messages.push(m);
    byId.set(m.msg_id, m);
    return m;
  }
  function seedFor(user) {            // one message waiting for a new user: shows sync working
    if (messages.some((m) => m.recipient === user && m.sender === "alice")) return;
    store({ type: "msg", msg_id: uuid(), sender: "alice", recipient: user,
            payload: "Hi! This message was waiting for you." });
  }
  function visible(user, m) {
    if (m.group_id !== undefined) {
      const g = groups.find((x) => x.id === m.group_id);
      return !!g && g.members.has(user);
    }
    return m.sender === user || m.recipient === user;
  }
  function wire(m) {                  // the exact fields the spec lists for server-to-client
    const o = { type: m.type, msg_id: m.msg_id, seq: m.seq, sender: m.sender };
    if (m.group_id !== undefined) o.group_id = m.group_id; else o.recipient = m.recipient;
    o.payload = m.payload;
    o.created_at = m.created_at;
    return o;
  }
  // The mock forgets everything on page reload, but the browser keeps the saved token.
  // So any "mock-<name>" token is accepted (and the user is re-created if needed).
  const userFor = (token) => {
    if (!token || !token.startsWith("mock-") || token.length < 6) return null;
    const name = token.slice(5);
    if (users[name] === undefined) { users[name] = ""; userIds[name] = nextUserId++; }
    return name;
  };

  function echoReply(sock, m) {       // a fake friend answers so there is something to receive
    setTimeout(() => {
      let reply;
      if (m.group_id !== undefined) {
        const g = groups.find((x) => x.id === m.group_id);
        const other = Array.from(g.members).find((u) => u !== sock.user) || "alice";
        reply = store({ type: "group_msg", msg_id: uuid(), sender: other, group_id: m.group_id,
                        payload: "Echo: " + m.payload });
      } else {
        reply = store({ type: "msg", msg_id: uuid(), sender: m.recipient, recipient: sock.user,
                        payload: "Echo: " + m.payload });
      }
      if (current === sock) sock._out(wire(reply));   // if offline, it waits for the next sync
    }, 900);
  }

  function handle(sock, text) {
    let env;
    try { env = WSClient.codecs[sock.proto].decode_client_frame(text); }
    catch (e) { sock._out({ type: "error", code: "BAD_FORMAT", detail: e.message }); return; }

    if (env.type === "ping") { sock._out({ type: "pong" }); return; }
    if (env.type === "sync") {
      const list = messages.filter((m) => m.seq > env.last_seen_seq && visible(sock.user, m));
      sock._out({ type: "sync_batch", messages: list.map(wire) });
      return;
    }
    if (env.type === "msg" || env.type === "group_msg") {
      const old = byId.get(env.msg_id);
      if (old) { sock._out({ type: "ack", msg_id: old.msg_id, seq: old.seq }); return; }  // duplicate
      if (env.type === "msg" && users[env.recipient] === undefined) {
        sock._out({ type: "error", code: "UNKNOWN_USER", detail: "Unknown user" }); return;
      }
      if (env.type === "group_msg") {
        const g = groups.find((x) => x.id === env.group_id);
        if (!g || !g.members.has(sock.user)) {
          sock._out({ type: "error", code: "NOT_IN_GROUP", detail: "Not a member" }); return;
        }
      }
      const m = store(Object.assign({}, env, { sender: sock.user }));
      if (swallow > 0) swallow--; else sock._out({ type: "ack", msg_id: m.msg_id, seq: m.seq });
      echoReply(sock, m);
    }
  }

  function rest(method, path, body, token) {
    const done = (status, b) => new Promise((r) => setTimeout(() => r({ status, body: b }), 150));
    const err = (status, code, detail) => done(status, { type: "error", code, detail });
    const url = new URL(path, "http://x");
    const p = url.pathname;

    if (p === "/api/register" || p === "/api/login") {
      const u = body && body.username, pw = body && body.password;
      if (typeof u !== "string" || !u || typeof pw !== "string" || !pw) return err(400, "BAD_FORMAT", "Missing username or password");
      if (p === "/api/register") {
        if (users[u] !== undefined) return err(409, "DUPLICATE", "Username already exists");
        users[u] = pw; userIds[u] = nextUserId++;
      } else {
        if (users[u] === undefined) return err(404, "UNKNOWN_USER", "Unknown user");
        if (users[u] !== pw) return err(401, "UNAUTHORIZED", "Wrong password");
      }
      seedFor(u);
      return done(200, { token: "mock-" + u, username: u });
    }

    const me = userFor(token);
    if (!me) return err(401, "UNAUTHORIZED", "Invalid token");

    if (p === "/api/users" && method === "GET")
      return done(200, Object.keys(users).map((n) => ({ id: userIds[n], username: n })));
    if (p === "/api/groups" && method === "GET")
      return done(200, groups.map((g) => ({ id: g.id, name: g.name })));
    if (p === "/api/groups" && method === "POST") {
      if (!body || typeof body.name !== "string" || !body.name.trim()) return err(400, "BAD_FORMAT", "Missing name");
      const g = { id: nextGroupId++, name: body.name.trim(), members: new Set() };
      groups.push(g);
      return done(201, { id: g.id, name: g.name });
    }
    const join = p.match(/^\/api\/groups\/(\d+)\/join$/);
    if (join && method === "POST") {
      const g = groups.find((x) => x.id === Number(join[1]));
      if (!g) return err(404, "NOT_IN_GROUP", "No such group");
      g.members.add(me);
      return done(200, { id: g.id, name: g.name, joined: true });
    }
    if (p === "/api/history" && method === "GET") {
      const other = url.searchParams.get("with");
      if (!other) return err(400, "BAD_FORMAT", "Missing 'with'");
      if (users[other] === undefined) return err(404, "UNKNOWN_USER", "Unknown user");
      const list = messages
        .filter((m) => m.group_id === undefined &&
                       ((m.sender === me && m.recipient === other) || (m.sender === other && m.recipient === me)))
        .map((m) => ({ seq: m.seq, msg_id: m.msg_id, sender: m.sender, recipient: m.recipient,
                       payload: m.payload, created_at: m.created_at }));
      return done(200, list);
    }
    return err(404, "BAD_FORMAT", "Unknown endpoint");
  }

  return {
    rest, handle, userFor,
    attach(sock) { current = sock; },
    detach(sock) { if (current === sock) current = null; },
    // test helpers (type these in the browser console):
    swallowAcks(n) { swallow = n; },                 // MockServer.swallowAcks(1) -> next ACK is lost
    dropConnection() { if (current) current._serverClose(1006); },
    messageCount() { return messages.length; },
  };
})();

class MockSocket {
  constructor(url) {
    const u = new URL(url);
    this.readyState = 0;
    this.proto = u.searchParams.get("proto");
    this.user = MockServer.userFor(u.searchParams.get("token"));
    setTimeout(() => {
      if (this.readyState !== 0) return;
      if (this.proto !== "json" && this.proto !== "custom") return this._reject("UNKNOWN_PROTO", "Unknown protocol", "json");
      if (!this.user) return this._reject("UNAUTHORIZED", "Invalid token", this.proto);
      this.readyState = 1;
      MockServer.attach(this);
      if (this.onopen) this.onopen({});
    }, 300);
  }
  _out(env) {
    setTimeout(() => {
      if (this.readyState === 1 && this.onmessage) {
        this.onmessage({ data: WSClient.codecs[this.proto].encode_server_frame(env) });
      }
    }, 80);
  }
  _reject(code, detail, proto) {
    const frame = WSClient.codecs[proto].encode_server_frame({ type: "error", code, detail });
    this.readyState = 3;
    if (this.onmessage) this.onmessage({ data: frame });
    if (this.onclose) this.onclose({ code: 1008 });
  }
  _serverClose(code) {
    if (this.readyState === 3) return;
    this.readyState = 3;
    MockServer.detach(this);
    if (this.onclose) this.onclose({ code });
  }
  send(text) { if (this.readyState === 1) MockServer.handle(this, text); }
  close(code) {
    if (this.readyState === 3) return;
    this.readyState = 3;
    MockServer.detach(this);
    setTimeout(() => { if (this.onclose) this.onclose({ code: code || 1000 }); }, 0);
  }
}
