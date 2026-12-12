// ws_client.js  (Member 2)
// Socket layer of the chat client. Follows docs/api_contract.md and docs/protocol_spec.md.
//
// What the UI (app.js) uses:
//   WSClient.connect({token, username, proto})  open the socket ("json" or "custom")
//   WSClient.send(envelope)                     msg / group_msg, kept "pending" until the ACK arrives
//   WSClient.setProtocol(proto)                 reconnect using the other codec
//   WSClient.onMessage(cb)  WSClient.onStatus(cb)  WSClient.close()
//
// The real server is the default. Use ?mock=1 only for the browser mock.

const USE_MOCK = new URLSearchParams(location.search).get("mock") === "1";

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
  } catch (e) {
    console.warn("Could not read local storage key", key, e);
    return fallback;
  }
}
function lsSet(key, value) {
  try { localStorage.setItem(key, JSON.stringify(value)); }
  catch (e) { console.warn("Could not save local storage key", key, e); }
}

const codecs = window.ChatCodecs;

// ---------------------------------------------------------------------------
// WSClient: the real logic (works the same with the mock or the real server)
// ---------------------------------------------------------------------------
const WSClient = (() => {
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
  const seqKey = () => "last_sync_seq:" + session.database_id + ":" + session.username;
  const outboxKey = () => "pending_messages:" + session.database_id + ":" + session.username;

  function persistPending() {
    if (session) lsSet(outboxKey(), Array.from(pending.values(), (item) => item.env));
  }

  function restorePending() {
    const saved = lsGet(outboxKey(), []);
    pending.clear();
    if (!Array.isArray(saved)) {
      console.warn("Saved pending messages are not a list");
      lsSet(outboxKey(), []);
      return;
    }
    saved.forEach((env) => {
      try {
        codecs[proto].encode_client_frame(env);
        pending.set(env.msg_id, { env, lastSent: 0 });
      } catch (e) {
        console.warn("Discarding invalid saved pending message", e);
      }
    });
    persistPending();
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
      lastSeenSeq = 0; // replay authoritative history; live sequence gaps are possible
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
      if (ev && ev.code === 1008) {             // 4408 heartbeat timeouts reconnect below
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
      case "directory_changed": emit(env); break;
      case "ack":
        pending.delete(env.msg_id);
        persistPending();
        emit(env);
        break;
      case "msg":
      case "group_msg": handleIncoming(env); break;
      case "sync_batch":
        env.messages.forEach(handleIncoming);
        if (env.messages.length) {
          const batchSeq = env.messages[env.messages.length - 1].seq;
          if (batchSeq > lastSeenSeq) {
            lastSeenSeq = batchSeq;
            lsSet(seqKey(), lastSeenSeq);
          }
        }
        if (env.has_more) sendRaw({ type: "sync", last_seen_seq: lastSeenSeq });
        break;
      case "error":
        if (env.code !== "DUPLICATE") emit(env);   // DUPLICATE is only informational
        break;
    }
  }

  function handleIncoming(m) {
    // Our own message coming back (for example in a sync) counts as an ACK.
    if (pending.has(m.msg_id)) {
      pending.delete(m.msg_id);
      persistPending();
      emit({ type: "ack", msg_id: m.msg_id, seq: m.seq });
      emit(m);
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
    connect({ token, username, database_id, proto: p }) {
      session = { token, username, database_id };
      proto = p === "custom" ? "custom" : "json";
      const savedSeq = lsGet(seqKey(), 0);
      lastSeenSeq = Number.isSafeInteger(savedSeq) && savedSeq >= 0 ? savedSeq : 0;
      restorePending();
      active = true;
      attempt = 0;
      startResendLoop();
      open();
    },
    send(env) {                                // env: msg or group_msg without sender/seq/created_at
      const p = { env, lastSent: 0 };
      pending.set(env.msg_id, p);
      persistPending();
      if (sendRaw(env)) p.lastSent = Date.now();
    },
    discardGroup(groupId) {
      for (const [id, item] of pending) if (item.env.group_id === groupId) pending.delete(id);
      persistPending();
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
      // Retain durable outbox across logout and restart.
      setStatus("offline");
    },
    onMessage(cb) { messageCb = cb; },
    onStatus(cb) { statusCb = cb; },
    pendingCount() { return pending.size; },
    lastSeenSeq() { return lastSeenSeq; },
  };
})();

// ---------------------------------------------------------------------------
// MockServer + MockSocket: an explicit browser-only demo mode.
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
      sock._out({ type: "sync_batch", messages: list.map(wire), has_more: false });
      return;
    }
    if (env.type === "msg" || env.type === "group_msg") {
      const old = byId.get(env.msg_id);
      if (old) {
        if (old.sender !== sock.user) {
          sock._out({ type: "error", code: "BAD_FORMAT", detail: "msg_id belongs to another sender" });
        } else {
          sock._out({ type: "ack", msg_id: old.msg_id, seq: old.seq });
        }
        return;
      }
      if (env.type === "msg") env.recipient = env.recipient.toLowerCase();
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
      const username = body && body.username, pw = body && body.password;
      if (typeof username !== "string" || !username || typeof pw !== "string" || !pw) return err(400, "BAD_FORMAT", "Missing username or password");
      const u = username.trim().toLowerCase();
      if (p === "/api/register") {
        if (users[u] !== undefined) return err(409, "DUPLICATE", "Username already exists");
        users[u] = pw; userIds[u] = nextUserId++;
      } else {
        if (users[u] === undefined) return err(401, "UNAUTHORIZED", "Invalid username or password");
        if (users[u] !== pw) return err(401, "UNAUTHORIZED", "Wrong password");
      }
      seedFor(u);
      return done(200, { token: "mock-" + u, username: u });
    }

    const me = userFor(token);
    if (!me) return err(401, "UNAUTHORIZED", "Invalid token");

    if (p === "/api/session") return done(200, {database_id: "mock", username: me});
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
      if (!g) return err(404, "GROUP_NOT_FOUND", "No such group");
      g.members.add(me);
      return done(200, { id: g.id, name: g.name, joined: true });
    }
    if (p === "/api/history" && method === "GET") {
      const otherParam = url.searchParams.get("with");
      const groupParam = url.searchParams.get("group_id");
      if ((otherParam === null) === (groupParam === null)) {
        return err(400, "BAD_FORMAT", "Provide exactly one of 'with' or 'group_id'");
      }
      if (groupParam !== null) {
        const groupId = Number(groupParam);
        if (!Number.isInteger(groupId) || groupId < 1) return err(400, "BAD_FORMAT", "Invalid group_id");
        const g = groups.find((x) => x.id === groupId);
        if (!g) return err(404, "GROUP_NOT_FOUND", "No such group");
        if (!g.members.has(me)) return err(403, "NOT_IN_GROUP", "Not a member of this group");
        return done(200, messages.filter((m) => m.group_id === groupId)
          .map((m) => ({ seq: m.seq, msg_id: m.msg_id, sender: m.sender, group_id: m.group_id,
                         payload: m.payload, created_at: m.created_at })));
      }
      const other = (otherParam || "").toLowerCase();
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
