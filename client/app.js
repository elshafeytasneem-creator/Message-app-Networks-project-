// app.js  (Member 2) - screens, REST calls and message storage.
// The socket itself lives in ws_client.js. Contract: docs/api_contract.md

const $ = (id) => document.getElementById(id);

const state = {
  session: lsGet("session", null),   // {token, username}, kept so a page reload keeps you logged in
  proto: lsGet("proto", "json"),     // "json" (Protocol A) or "custom" (Protocol B)
  registerMode: false,
  users: [],                         // [{id, username}]
  groups: [],                        // [{id, name}]
  joined: {},                        // group id -> true (groups this user already joined)
  messages: [],                      // ALL messages of this user, one flat list
  byId: new Map(),                   // msg_id -> message (local dedupe)
  unread: {},                        // chat key -> number
  current: null,                     // chat key of the open chat, e.g. "u:bob" or "g:3"
};

// A chat key tells us which separate log a message belongs to.
//   private chat with bob -> "u:bob"      group with id 3 -> "g:3"
const me = () => state.session.username;
function chatKey(m) {
  if (m.group_id !== undefined) return "g:" + m.group_id;
  return "u:" + (m.sender === me() ? m.recipient : m.sender);
}

// ---------- small helpers ----------
let toastTimer = null;
function toast(text) {
  const el = $("toast");
  el.textContent = text;
  el.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.remove("show"), 3000);
}

function showScreen(name) {
  document.querySelectorAll(".screen").forEach((s) => s.classList.remove("active"));
  $("screen-" + name).classList.add("active");
}

function fmtTime(iso) {
  const d = new Date(iso);
  return isNaN(d) ? "" : d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

// REST call. Adds the Authorization header. Throws an Error with .code and .status on failure.
async function api(method, path, body) {
  let res;
  const token = state.session ? state.session.token : null;
  if (USE_MOCK) {
    res = await MockServer.rest(method, path, body, token);
  } else {
    const headers = { "Content-Type": "application/json" };
    if (token) headers.Authorization = "Bearer " + token;
    const r = await fetch(path, { method, headers, body: body ? JSON.stringify(body) : undefined });
    let json = null;
    try { json = await r.json(); } catch (e) {}
    res = { status: r.status, body: json };
  }
  if (res.status >= 400) {
    const b = res.body || {};
    const err = new Error(b.detail || b.code || "Request failed (" + res.status + ")");
    err.code = b.code;
    err.status = res.status;
    throw err;
  }
  return res.body;
}

// ---------- message storage (one list, saved in localStorage per user) ----------
function persist() { lsSet("msgs:" + me(), state.messages); }

// Returns the stored message, or null if we already had this msg_id (dedupe).
function addMessage(m) {
  const old = state.byId.get(m.msg_id);
  if (old) {
    if (m.seq && !old.seq) { old.seq = m.seq; old.status = "sent"; persist(); }
    return null;
  }
  state.messages.push(m);
  state.byId.set(m.msg_id, m);
  persist();
  return m;
}

function chatMessages(key) {
  return state.messages.filter((m) => chatKey(m) === key).sort((a, b) => {
    if (a.seq && b.seq) return a.seq - b.seq;
    if (a.seq) return -1;                       // messages with a seq come before pending ones
    if (b.seq) return 1;
    return String(a.created_at).localeCompare(String(b.created_at));
  });
}

// ---------- rendering ----------
function makeItem(key, title, isGroup) {
  const list = chatMessages(key);
  const last = list[list.length - 1];
  const li = document.createElement("li");

  const info = document.createElement("div");
  info.className = "info";
  const name = document.createElement("div");
  name.className = "name";
  name.textContent = (isGroup ? "👥 " : "") + title;
  const preview = document.createElement("div");
  preview.className = "preview";
  preview.textContent = last ? last.payload : "No messages yet";
  info.append(name, preview);
  li.appendChild(info);

  if (state.unread[key]) {
    const b = document.createElement("span");
    b.className = "badge";
    b.textContent = state.unread[key];
    li.appendChild(b);
  }
  li.onclick = () => openChat(key);
  return li;
}

function renderLists() {
  const ul = $("user-list");
  const gl = $("group-list");
  ul.replaceChildren();
  gl.replaceChildren();
  const others = state.users.filter((u) => u.username !== me());
  others.forEach((u) => ul.appendChild(makeItem("u:" + u.username, u.username, false)));
  if (!others.length) ul.appendChild(emptyItem("No other users yet"));
  state.groups.forEach((g) => gl.appendChild(makeItem("g:" + g.id, g.name, true)));
  if (!state.groups.length) gl.appendChild(emptyItem("No groups yet. Tap + Group"));
}
function emptyItem(text) {
  const li = document.createElement("li");
  li.className = "empty";
  li.textContent = text;
  return li;
}

function renderMessages() {
  const box = $("messages");
  box.replaceChildren();
  if (!state.current) return;
  const isGroup = state.current.startsWith("g:");
  chatMessages(state.current).forEach((m) => {
    const mine = m.sender === me();
    const div = document.createElement("div");
    div.className = "msg" + (mine ? " mine" : "");
    if (isGroup && !mine) {
      const s = document.createElement("div");
      s.className = "sender";
      s.textContent = m.sender;
      div.appendChild(s);
    }
    const text = document.createElement("div");
    text.textContent = m.payload;
    const meta = document.createElement("div");
    meta.className = "meta";
    let tick = "";
    if (mine) tick = m.status === "pending" ? " …" : m.status === "failed" ? " ✗ not sent" : " ✓";
    if (m.status === "failed") meta.classList.add("failed");
    meta.textContent = fmtTime(m.created_at) + tick;
    div.append(text, meta);
    box.appendChild(div);
  });
  box.scrollTop = box.scrollHeight;
}

function chatTitle(key) {
  if (key.startsWith("g:")) {
    const g = state.groups.find((x) => "g:" + x.id === key);
    return g ? g.name : "Group " + key.slice(2);
  }
  return key.slice(2);
}

// ---------- opening a chat ----------
async function openChat(key) {
  state.current = key;
  state.unread[key] = 0;
  $("chat-title").textContent = chatTitle(key);
  renderMessages();
  showScreen("chat");

  try {
    if (key.startsWith("u:")) {
      // history from the server fills in messages this device does not have yet
      const rows = await api("GET", "/api/history?with=" + encodeURIComponent(key.slice(2)));
      rows.forEach((r) => addMessage({ msg_id: r.msg_id, seq: r.seq, type: "msg", sender: r.sender,
                                       recipient: r.recipient, payload: r.payload,
                                       created_at: r.created_at, status: "sent" }));
    } else {
      await ensureJoined(Number(key.slice(2)));
    }
  } catch (e) { toast(e.message); }
  if (state.current === key) renderMessages();
}

async function ensureJoined(groupId) {
  if (state.joined[groupId]) return;
  await api("POST", "/api/groups/" + groupId + "/join");
  state.joined[groupId] = true;
  lsSet("joined:" + me(), state.joined);
}

// ---------- sending ----------
$("send-form").onsubmit = (e) => {
  e.preventDefault();
  const text = $("msg-input").value.trim();
  if (!text || !state.current) return;

  // This is exactly what the contract allows a client to send. The server adds sender, seq, created_at.
  const env = state.current.startsWith("g:")
    ? { type: "group_msg", msg_id: uuid(), group_id: Number(state.current.slice(2)), payload: text }
    : { type: "msg", msg_id: uuid(), recipient: state.current.slice(2), payload: text };

  addMessage(Object.assign({}, env, { sender: me(), created_at: new Date().toISOString(), status: "pending" }));
  renderMessages();
  renderLists();
  WSClient.send(env);          // stays pending and is re-sent every 3 s until the ACK arrives
  $("msg-input").value = "";
};

// ---------- messages coming from the socket ----------
WSClient.onMessage((env) => {
  if (env.type === "ack") {
    const m = state.byId.get(env.msg_id);
    if (m) { m.seq = env.seq; m.status = "sent"; persist(); }
    renderMessages();
    return;
  }
  if (env.type === "error") { toast(env.code + ": " + env.detail); return; }

  if (env.type === "msg" || env.type === "group_msg") {
    const m = addMessage(Object.assign({}, env, { status: "sent" }));
    if (!m) return;                              // already had it
    const key = chatKey(m);
    if (key.startsWith("g:") && !state.groups.some((g) => "g:" + g.id === key)) refreshDirectory();
    if (state.current === key && $("screen-chat").classList.contains("active")) renderMessages();
    else state.unread[key] = (state.unread[key] || 0) + 1;
    renderLists();
  }
});

WSClient.onStatus((s) => {
  const el = $("conn-status");
  el.textContent = s;
  el.className = "status " + s;
  if (s === "unauthorized") logout("Session expired. Please log in again.");
});

// ---------- session: login, logout, start ----------
function startSession() {
  state.messages = lsGet("msgs:" + me(), []);
  state.messages.forEach((m) => { if (m.status === "pending") m.status = "failed"; });  // lost while the page was closed
  state.byId = new Map(state.messages.map((m) => [m.msg_id, m]));
  state.joined = lsGet("joined:" + me(), {});
  state.unread = {};
  state.current = null;

  $("me-name").textContent = me();
  $("protocol-select").value = state.proto;
  renderLists();
  showScreen("list");

  WSClient.seed(Array.from(state.byId.keys()));
  WSClient.connect({ token: state.session.token, username: me(), proto: state.proto });
  refreshDirectory();
}

async function refreshDirectory() {
  try {
    state.users = await api("GET", "/api/users");
    state.groups = await api("GET", "/api/groups");
    renderLists();
  } catch (e) {
    if (e.status === 401) logout("Session expired. Please log in again.");
    else toast(e.message);
  }
}

function logout(message) {
  WSClient.close();
  lsSet("session", null);
  state.session = null;
  state.current = null;
  $("login-error").textContent = message || "";
  $("password").value = "";
  showScreen("login");
}

$("toggle-mode").onclick = () => {
  state.registerMode = !state.registerMode;
  $("login-btn").textContent = state.registerMode ? "Register" : "Login";
  $("toggle-mode").textContent = state.registerMode ? "Have an account? Login" : "No account? Register";
  $("login-error").textContent = "";
};

$("login-form").onsubmit = async (e) => {
  e.preventDefault();
  const btn = $("login-btn");
  btn.disabled = true;
  $("login-error").textContent = "";
  try {
    const body = { username: $("username").value.trim(), password: $("password").value };
    const res = await api("POST", state.registerMode ? "/api/register" : "/api/login", body);
    state.session = { token: res.token, username: res.username };
    lsSet("session", state.session);
    startSession();
  } catch (err) {
    $("login-error").textContent = err.message;
  } finally {
    btn.disabled = false;
  }
};

$("logout-btn").onclick = () => logout("");

$("back-btn").onclick = () => {
  state.current = null;
  renderLists();
  showScreen("list");
};

$("new-group-btn").onclick = async () => {
  const name = prompt("Group name:");
  if (!name || !name.trim()) return;
  try {
    const g = await api("POST", "/api/groups", { name: name.trim() });
    await ensureJoined(g.id);                    // the creator joins their own group
    await refreshDirectory();
  } catch (err) { toast(err.message); }
};

$("protocol-select").onchange = (e) => {
  state.proto = e.target.value;
  lsSet("proto", state.proto);
  WSClient.setProtocol(state.proto);             // one connection uses one codec, so it reconnects
};

// ---------- on page load ----------
if (state.session) startSession();
