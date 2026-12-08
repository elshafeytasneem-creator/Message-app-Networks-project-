// Shared browser and Node codecs for the JSON and C1 protocols.
(function (root, factory) {
  const codecs = factory();
  if (typeof module !== "undefined" && module.exports) module.exports = codecs;
  if (root) root.ChatCodecs = codecs;
})(typeof window !== "undefined" ? window : globalThis, function () {
  "use strict";

  const BAD_FORMAT = "BAD_FORMAT";
  const MAX_FRAME = 32768;
  const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
  const CLIENT_FIELDS = {
    msg: ["type", "msg_id", "recipient", "payload"],
    group_msg: ["type", "msg_id", "group_id", "payload"],
    sync: ["type", "last_seen_seq"],
    ping: ["type"],
    pong: ["type"],
  };
  const SERVER_FIELDS = {
    msg: ["type", "msg_id", "seq", "sender", "recipient", "payload", "created_at"],
    group_msg: ["type", "msg_id", "seq", "sender", "group_id", "payload", "created_at"],
    ack: ["type", "msg_id", "seq"],
    sync_batch: ["type", "messages", "has_more"],
    ping: ["type"],
    pong: ["type"],
    error: ["type", "code", "detail"],
  };
  const JSON_ORDER = [
    "type", "msg_id", "seq", "sender", "recipient", "group_id", "payload",
    "created_at", "last_seen_seq", "messages", "has_more", "code", "detail",
  ];
  const CUSTOM_FIELDS = [
    "msg_id", "seq", "sender", "recipient", "group_id", "created_at",
    "last_seen_seq", "code",
  ];

  function badFormat(detail) {
    const error = new Error("BAD_FORMAT: " + detail);
    error.code = BAD_FORMAT;
    return error;
  }

  function byteLength(text) {
    if (typeof Buffer !== "undefined") return Buffer.byteLength(text, "utf8");
    return new TextEncoder().encode(text).length;
  }

  function validate(env, direction) {
    const allowed = direction === "client_to_server" ? CLIENT_FIELDS : SERVER_FIELDS;
    if (!allowed || !env || typeof env !== "object" || Array.isArray(env)) {
      throw badFormat("invalid envelope");
    }
    const fields = allowed[env.type];
    if (!fields || Object.keys(env).length !== fields.length ||
        Object.keys(env).some((key) => !fields.includes(key))) {
      throw badFormat("invalid fields");
    }
    if (["msg", "group_msg", "ack"].includes(env.type) &&
        (typeof env.msg_id !== "string" || !UUID_RE.test(env.msg_id))) {
      throw badFormat("msg_id is not a UUID");
    }
    if (env.type === "msg" || env.type === "group_msg") {
      if (typeof env.payload !== "string" || env.payload.includes("\0")) {
        throw badFormat("invalid payload");
      }
      if (env.type === "msg" &&
          (typeof env.recipient !== "string" || !env.recipient || env.recipient.includes("\0"))) {
        throw badFormat("invalid recipient");
      }
      if (env.type === "group_msg" &&
          (!Number.isSafeInteger(env.group_id) || env.group_id <= 0)) {
        throw badFormat("invalid group_id");
      }
      if (direction === "server_to_client" &&
          (!Number.isSafeInteger(env.seq) || env.seq <= 0 ||
           typeof env.sender !== "string" || !env.sender ||
           typeof env.created_at !== "string" || !env.created_at)) {
        throw badFormat("invalid server message");
      }
    } else if (env.type === "ack") {
      if (direction !== "server_to_client" ||
          !Number.isSafeInteger(env.seq) || env.seq <= 0) {
        throw badFormat("invalid ack");
      }
    } else if (env.type === "sync") {
      if (direction !== "client_to_server" ||
          !Number.isSafeInteger(env.last_seen_seq) || env.last_seen_seq < 0) {
        throw badFormat("invalid sync");
      }
    } else if (env.type === "sync_batch") {
      if (direction !== "server_to_client" || !Array.isArray(env.messages) ||
          typeof env.has_more !== "boolean" || (env.has_more && !env.messages.length)) {
        throw badFormat("invalid sync_batch");
      }
      let previousSeq = 0;
      env.messages.forEach((message) => {
        validate(message, "server_to_client");
        if (!["msg", "group_msg"].includes(message.type) || message.seq <= previousSeq) {
          throw badFormat("invalid sync order");
        }
        previousSeq = message.seq;
      });
    } else if (env.type === "error") {
      if (direction !== "server_to_client" ||
          typeof env.code !== "string" || !env.code ||
          typeof env.detail !== "string") {
        throw badFormat("invalid error");
      }
    }
    if (byteLength(JSON.stringify(env)) > MAX_FRAME) throw badFormat("frame too large");
    return env;
  }

  function ordered(env) {
    const result = {};
    JSON_ORDER.forEach((key) => {
      if (Object.prototype.hasOwnProperty.call(env, key)) {
        result[key] = key === "messages" ? env[key].map(ordered) : env[key];
      }
    });
    return result;
  }

  function jsonEncode(env, direction) {
    validate(env, direction);
    const frame = JSON.stringify(ordered(env));
    if (byteLength(frame) > MAX_FRAME) throw badFormat("frame too large");
    return frame;
  }

  function jsonDecode(text, direction) {
    if (typeof text !== "string" || byteLength(text) > MAX_FRAME) {
      throw badFormat("frame too large");
    }
    let envelope;
    try {
      envelope = JSON.parse(text);
    } catch (error) {
      throw badFormat("not JSON");
    }
    return validate(envelope, direction);
  }

  function escape(value, payload) {
    return value.replace(/[\\|\n\r=]/g, (char) => {
      if (char === "\\") return "\\\\";
      if (char === "|") return "\\|";
      if (char === "\n") return "\\n";
      if (char === "\r") return "\\r";
      return payload ? "\\e" : "=";
    });
  }

  function unescape(value, payload) {
    let result = "";
    for (let index = 0; index < value.length; index++) {
      const char = value[index];
      if (char !== "\\") {
        if (char === "=" && !payload) throw badFormat("unescaped equals");
        result += char;
        continue;
      }
      const next = value[++index];
      if (next === "\\") result += "\\";
      else if (next === "|") result += "|";
      else if (next === "n") result += "\n";
      else if (next === "r") result += "\r";
      else if (next === "e" && payload) result += "=";
      else throw badFormat("bad escape");
    }
    return result;
  }

  function splitPipes(text) {
    const parts = [];
    let start = 0;
    for (let index = 0; index < text.length; index++) {
      if (text[index] === "\\") {
        if (index + 1 >= text.length) throw badFormat("bad escape");
        index++;
      } else if (text[index] === "|") {
        parts.push(text.slice(start, index));
        start = index + 1;
      }
    }
    parts.push(text.slice(start));
    return parts;
  }

  function customEncode(env, direction) {
    validate(env, direction);
    const parts = ["C1", env.type];
    CUSTOM_FIELDS.forEach((key) => {
      if (Object.prototype.hasOwnProperty.call(env, key)) {
        parts.push(key + "=" + escape(String(env[key]), false));
      }
    });
    if (env.type === "sync_batch") {
      const inner = env.messages.map((item) => customEncode(item, "server_to_client")).join("\n");
      parts.push("count=" + env.messages.length);
      parts.push("has_more=" + env.has_more);
      parts.push("PAYLOAD=" + escape(inner, true));
    } else if (env.type === "msg" || env.type === "group_msg") {
      parts.push("PAYLOAD=" + escape(env.payload, true));
    } else if (env.type === "error") {
      parts.push("PAYLOAD=" + escape(env.detail, true));
    }
    const frame = parts.join("|");
    if (byteLength(frame) > MAX_FRAME) throw badFormat("frame too large");
    return frame;
  }

  function parseInteger(text, positive) {
    if (!/^\d+$/.test(text)) throw badFormat("invalid integer");
    const value = Number(text);
    if (!Number.isSafeInteger(value) || (positive && value <= 0)) {
      throw badFormat("invalid integer");
    }
    return value;
  }

  function customDecode(text, direction) {
    if (typeof text !== "string" || byteLength(text) > MAX_FRAME ||
        text.includes("\0") || text.includes("\n") || text.includes("\r")) {
      throw badFormat("invalid frame");
    }
    const parts = splitPipes(text);
    if (parts.length < 2 || parts[0] !== "C1") throw badFormat("missing C1 marker");
    const type = parts[1];
    const allowed = direction === "client_to_server" ? CLIENT_FIELDS : SERVER_FIELDS;
    if (!allowed[type]) throw badFormat("unknown type");

    if (type === "sync_batch") {
      if (direction !== "server_to_client" || parts.length !== 5 ||
          !parts[2].startsWith("count=") || !parts[3].startsWith("has_more=") ||
          !parts[4].startsWith("PAYLOAD=")) {
        throw badFormat("invalid sync_batch");
      }
      const count = parseInteger(parts[2].slice(6), false);
      const hasMoreRaw = parts[3].slice(9);
      if (hasMoreRaw !== "true" && hasMoreRaw !== "false") throw badFormat("invalid has_more");
      const inner = unescape(parts[4].slice(8), true);
      const messages = inner === "" ? [] : inner.split("\n").map((frame) =>
        customDecode(frame, "server_to_client"));
      if (messages.length !== count) throw badFormat("count mismatch");
      return validate({ type, messages, has_more: hasMoreRaw === "true" }, direction);
    }

    const envelope = { type };
    const seen = new Set();
    let payload;
    let count;
    for (let index = 2; index < parts.length; index++) {
      const equals = parts[index].indexOf("=");
      if (equals < 1) throw badFormat("invalid field");
      const name = parts[index].slice(0, equals);
      const raw = parts[index].slice(equals + 1);
      if (seen.has(name)) throw badFormat("duplicate field");
      seen.add(name);
      if (name === "PAYLOAD") {
        if (index !== parts.length - 1) throw badFormat("PAYLOAD must be last");
        payload = unescape(raw, true);
      } else if (name === "count") {
        count = parseInteger(raw, false);
      } else if (["seq", "group_id", "last_seen_seq"].includes(name)) {
        envelope[name] = parseInteger(raw, name !== "last_seen_seq");
      } else if (CUSTOM_FIELDS.includes(name)) {
        envelope[name] = unescape(raw, false);
      } else {
        throw badFormat("unknown field");
      }
    }
    if (count !== undefined) throw badFormat("unexpected count");
    if (payload !== undefined) {
      envelope[type === "error" ? "detail" : "payload"] = payload;
    }
    return validate(envelope, direction);
  }

  return {
    json: {
      encode_client_frame: (env) => jsonEncode(env, "client_to_server"),
      decode_client_frame: (text) => jsonDecode(text, "client_to_server"),
      encode_server_frame: (env) => jsonEncode(env, "server_to_client"),
      decode_server_frame: (text) => jsonDecode(text, "server_to_client"),
    },
    custom: {
      encode_client_frame: (env) => customEncode(env, "client_to_server"),
      decode_client_frame: (text) => customDecode(text, "client_to_server"),
      encode_server_frame: (env) => customEncode(env, "server_to_client"),
      decode_server_frame: (text) => customDecode(text, "server_to_client"),
    },
  };
});
