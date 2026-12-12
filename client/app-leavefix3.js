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
    const r = await fetch(path, { method, cache: "no-store", headers, body: body ? JSON.stringify(body) : undefined });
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
function persist() { /* Accepted history is authoritative on the server. */ }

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
    text.className = "content";
    // Resolve each line independently.
    // Keep sender and timestamp outside the message's bidi context.
    m.payload.split("\n").forEach((line) => {
      const paragraph = document.createElement("div");
      paragraph.dir = "auto";
      paragraph.className = "message-line";
      paragraph.textContent = line;
      text.appendChild(paragraph);
    });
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

// Repair older cached HTML before binding or rendering group controls.
function ensureGroupActions() {
  let row = $("group-actions");
  if (!row) {
    row = document.createElement("div");
    row.id = "group-actions";
    $("messages").parentNode.insertBefore(row, $("messages"));
  }
  for (const [id, label] of [["leave-btn", "Leave Group"], ["invite-btn", "Add Members"]]) {
    let button = $(id);
    if (!button) {
      button = document.createElement("button");
      button.id = id;
      button.type = "button";
      button.className = "link-btn";
      button.textContent = label;
    }
    if (button.parentNode !== row) row.appendChild(button);
  }
  return row;
}
ensureGroupActions();
function renderGroupActions() {
  const group = state.groups.find(g => "g:" + g.id === state.current);
  const row = ensureGroupActions();
  row.hidden = !group;
  row.style.display = group ? "flex" : "none";
  $("leave-btn").hidden = !group;
  $("leave-btn").style.display = group ? "" : "none";
  $("invite-btn").hidden = !group || !group.is_creator;
  $("invite-btn").style.display = group && group.is_creator ? "" : "none";
}

// ---------- opening a chat ----------
async function openChat(key) {
  const session = state.session;
  if (key.startsWith("g:") && !state.groups.some(g => "g:" + g.id === key)) return;
  state.current = key;
  state.unread[key] = 0;
  $("chat-title").textContent = chatTitle(key);
  renderGroupActions();
  renderMessages();
  showScreen("chat");

  try {
    if (key.startsWith("u:")) {
      // history from the server fills in messages this device does not have yet
      const rows = await api("GET", "/api/history?with=" + encodeURIComponent(key.slice(2)));
      if (session !== state.session) return;
      rows.forEach((r) => addMessage({ msg_id: r.msg_id, seq: r.seq, type: "msg", sender: r.sender,
                                       recipient: r.recipient, payload: r.payload,
                                       created_at: r.created_at, status: "sent" }));
    } else {
      const groupId = Number(key.slice(2));

      const rows = await api("GET", "/api/history?group_id=" + encodeURIComponent(groupId));
      if (session !== state.session || !state.groups.some(g => g.id === groupId)) return;
      rows.forEach((r) => addMessage({ msg_id: r.msg_id, seq: r.seq, type: "group_msg",
                                       sender: r.sender, group_id: r.group_id, payload: r.payload,
                                       created_at: r.created_at, status: "sent" }));
    }
  } catch (e) { toast(e.message); }
  if (state.current === key) renderMessages();
}

// ---------- sending ----------
$("send-form").onsubmit = (e) => {
  e.preventDefault();
  const text = $("msg-input").value;
  if (!text.trim() || !state.current) return;

  // This is exactly what the contract allows a client to send. The server adds sender, seq, created_at.
  const env = state.current.startsWith("g:")
    ? { type: "group_msg", msg_id: uuid(), group_id: Number(state.current.slice(2)), payload: text }
    : { type: "msg", msg_id: uuid(), recipient: state.current.slice(2), payload: text };

  try { WSClient.codecs[state.proto].encode_client_frame(env); }
  catch (err) { toast(err.message); return; }
  addMessage(Object.assign({}, env, { sender: me(), created_at: new Date().toISOString(), status: "pending" }));
  renderMessages();
  renderLists();
  WSClient.send(env);          // stays pending and is re-sent every 3 s until the ACK arrives
  $("msg-input").value = "";
};

// ---------- messages coming from the socket ----------
WSClient.onMessage((env) => {
  if (env.type === "directory_changed") { refreshDirectory(); return; }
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
    if (state.current === key && $("screen-chat").classList.contains("active")) {
      renderMessages();
    }
    else state.unread[key] = (state.unread[key] || 0) + 1;
    renderLists();
  }
});

WSClient.onStatus((s) => {
  const el = $("conn-status");
  el.textContent = s;
  el.className = "status " + s;
  if (s === "online" && state.session) refreshDirectory();
  if (s === "unauthorized") logout("Session expired. Please log in again.");
});

// ---------- session: login, logout, start ----------
async function startSession() {
  const session = state.session;
  const identity = await api("GET", "/api/session");
  if (session !== state.session) return;
  session.database_id = identity.database_id;
  state.messages = lsGet("pending_messages:" + identity.database_id + ":" + me(), []).map(env => ({...env, sender: me(), status: "pending"}));
  state.byId = new Map(state.messages.map((m) => [m.msg_id, m]));
  state.groups = [];
  state.users = [];
  state.joined = {};
  state.unread = {};
  state.current = null;

  $("me-name").textContent = me();
  $("protocol-select").value = state.proto;
  renderLists();
  showScreen("list");

  WSClient.seed(Array.from(state.byId.keys()));
  WSClient.connect({ token: state.session.token, username: me(), database_id: identity.database_id, proto: state.proto });
  refreshDirectory();
}

let directoryRequest = 0;
// Fallback for missed notifications or backgrounded browser tabs.
setInterval(() => { if (state.session) refreshDirectory(); }, 1500);
window.addEventListener("focus", () => { if (state.session) refreshDirectory(); });
async function refreshDirectory() {
  const session = state.session;
  if (!session) return;
  const request = ++directoryRequest;
  try {
    const [users, groups] = await Promise.all([api("GET", "/api/users"), api("GET", "/api/groups")]);
    if (session !== state.session || request !== directoryRequest) return;
    state.users = users;
    state.groups = groups;
    const allowed = new Set(groups.map(g => g.id));
    for (const m of state.messages) if (m.group_id !== undefined && !allowed.has(m.group_id)) {
      state.byId.delete(m.msg_id);
      delete state.unread["g:" + m.group_id];
      WSClient.discardGroup(m.group_id);
    }
    state.messages = state.messages.filter(m => m.group_id === undefined || allowed.has(m.group_id));
    if (state.current?.startsWith("g:") && !allowed.has(Number(state.current.slice(2)))) {
      state.current = null;
      
      showScreen("list");
    }
    renderGroupActions();
    renderLists();
  } catch (e) {
    if (session !== state.session || request !== directoryRequest) return;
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
    await startSession();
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

function chooseMembers() {
  const names = state.users.filter(u => u.username !== me()).map(u => u.username);
  const raw = prompt("Enter usernames separated by commas. Available users: " + names.join(", "), "");
  return raw === null ? null : raw.split(",").map(n => n.trim()).filter(Boolean);
}
$("leave-btn").onclick = async () => {
  const group = state.groups.find(g => "g:" + g.id === state.current);
  if (!group || !confirm("Leave " + group.name + "? Only the creator can invite you back.")) return;
  try {
    await api("POST", "/api/groups/" + group.id + "/leave");
    ++directoryRequest;
    state.groups = state.groups.filter(g => g.id !== group.id);
    state.messages = state.messages.filter(m => { if (m.group_id !== group.id) return true; state.byId.delete(m.msg_id); return false; });
    WSClient.discardGroup(group.id);
    delete state.unread["g:" + group.id];
    if (state.current === "g:" + group.id) { state.current = null; showScreen("list"); }
    renderLists();
    await refreshDirectory();
    toast("You left the group");
  } catch (err) { toast(err.message); }
};
$("invite-btn").onclick = async () => {
  const group = state.groups.find(g => "g:" + g.id === state.current && g.is_creator);
  if (!group) return;
  const members = chooseMembers();
  if (!members || !members.length) return;
  try { await api("POST", "/api/groups/" + group.id + "/invite", {members}); toast("Members added"); }
  catch (err) { toast(err.message); }
};

$("new-group-btn").onclick = async () => {
  const name = prompt("Group name:");
  if (!name || !name.trim()) return;
  try {
    const members = chooseMembers();
    if (members === null) return;
    await api("POST", "/api/groups", { name: name.trim(), members });
    await refreshDirectory();
  } catch (err) { toast(err.message); }
};

$("protocol-select").onchange = (e) => {
  state.proto = e.target.value;
  lsSet("proto", state.proto);
  WSClient.setProtocol(state.proto);             // one connection uses one codec, so it reconnects
};

// ---------- on page load ----------
if (state.session) startSession().catch(e => logout(e.message));
