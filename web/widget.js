/* Jewellery ordering assistant: embeddable chat bubble.
 *
 * <script src="https://YOUR-SERVER/widget.js" data-store-name="Monarch" data-color="#1f3b2d" defer></script>
 *
 * Optional attributes: data-api (server URL, defaults to where this script came from),
 * data-store-name, data-color, data-greeting.
 * Plain DOM, no libraries, and messages are inserted as text (never as HTML).
 */
(function () {
  "use strict";
  var script = document.currentScript;
  if (!script || window.__jewelleryChatLoaded) return;
  window.__jewelleryChatLoaded = true;

  var API = (script.getAttribute("data-api") || new URL(script.src).origin).replace(/\/$/, "");
  var STORE = script.getAttribute("data-store-name") || "our store";
  var COLOR = script.getAttribute("data-color") || "#1f3b2d";
  var GREETING = script.getAttribute("data-greeting") ||
    "Hi! Ask me about rings, earrings, necklaces and more. English, සිංහල, தமிழ் or Singlish is fine.";
  var KEY = "jw_chat_session", LAST = "jw_chat_last_id", LIVE = "jw_chat_live";

  function load(k) { try { return window.localStorage.getItem(k); } catch (e) { return null; } }
  function save(k, v) { try { window.localStorage.setItem(k, v); } catch (e) { /* storage blocked */ } }

  var css = [
    ".jwc-btn{position:fixed;right:20px;bottom:20px;width:58px;height:58px;border-radius:50%;border:0;",
    "background:" + COLOR + ";color:#fff;font-size:26px;cursor:pointer;box-shadow:0 6px 20px rgba(0,0,0,.25);z-index:2147483000}",
    ".jwc-panel{position:fixed;right:20px;bottom:90px;width:360px;max-width:calc(100vw - 40px);height:520px;",
    "max-height:calc(100vh - 120px);background:#fff;border-radius:14px;box-shadow:0 10px 40px rgba(0,0,0,.25);",
    "display:none;flex-direction:column;overflow:hidden;z-index:2147483000;font:14px/1.45 system-ui,-apple-system,Segoe UI,sans-serif;color:#222}",
    ".jwc-panel.open{display:flex}",
    ".jwc-head{background:" + COLOR + ";color:#fff;padding:14px 16px;font-weight:600;display:flex;justify-content:space-between;align-items:center}",
    ".jwc-head button{background:none;border:0;color:#fff;font-size:20px;cursor:pointer;margin-left:6px}",
    ".jwc-head .jwc-new{font-size:12px;border:1px solid rgba(255,255,255,.5);border-radius:12px;padding:2px 9px}",
    ".jwc-banner{display:none;background:#fff7e0;color:#6b5414;font-size:12px;padding:6px 14px;border-bottom:1px solid #ecd9a4}",
    ".jwc-banner.on{display:block}",
    ".jwc-log{flex:1;overflow-y:auto;padding:14px;background:#f7f6f3}",
    ".jwc-msg{max-width:82%;margin:6px 0;padding:9px 12px;border-radius:12px;white-space:pre-wrap;word-wrap:break-word}",
    ".jwc-bot{background:#fff;border:1px solid #e6e3dc}",
    ".jwc-me{background:" + COLOR + ";color:#fff;margin-left:auto}",
    ".jwc-staff{background:#fff7e0;border:1px solid #ecd9a4}",
    ".jwc-who{display:block;font-size:11px;font-weight:600;color:#8a6d1d;margin-bottom:2px}",
    ".jwc-typing{color:#888;font-style:italic;font-size:13px;margin:6px 2px}",
    ".jwc-form{display:flex;border-top:1px solid #eee}",
    ".jwc-form input{flex:1;border:0;padding:14px;font:inherit;outline:none}",
    ".jwc-form button{border:0;background:none;color:" + COLOR + ";font-weight:600;padding:0 16px;cursor:pointer}",
    ".jwc-note{font-size:11px;color:#999;text-align:center;padding:4px 8px 8px}"
  ].join("");
  var style = document.createElement("style");
  style.textContent = css;
  document.head.appendChild(style);

  var btn = document.createElement("button");
  btn.className = "jwc-btn";
  btn.setAttribute("aria-label", "Chat with " + STORE);
  btn.textContent = "💬";

  var panel = document.createElement("div");
  panel.className = "jwc-panel";
  panel.setAttribute("role", "dialog");
  panel.innerHTML =
    '<div class="jwc-head"><span></span><div><button type="button" class="jwc-new" title="Start a new chat">New chat</button>' +
    '<button type="button" class="jwc-close" aria-label="Close">×</button></div></div>' +
    '<div class="jwc-banner">You are now chatting with a person from our team.</div>' +
    '<div class="jwc-log" aria-live="polite"></div>' +
    '<form class="jwc-form"><input type="text" maxlength="1000" autocomplete="off" placeholder="Type a message…" aria-label="Message">' +
    '<button type="submit">Send</button></form>' +
    '<div class="jwc-note">AI assistant. Orders are confirmed by our team. Never share card details here.</div>';
  panel.querySelector(".jwc-head span").textContent = STORE;

  document.body.appendChild(panel);
  document.body.appendChild(btn);

  var log = panel.querySelector(".jwc-log");
  var form = panel.querySelector("form");
  var input = form.querySelector("input");
  var sendBtn = form.querySelector("button");
  var busy = false;

  // Text only (no innerHTML), so nothing in a reply can inject HTML. **bold** becomes <strong>.
  function fill(node, text) {
    String(text).split(/(\*\*[^*]+\*\*)/).forEach(function (part) {
      if (/^\*\*[^*]+\*\*$/.test(part)) {
        var b = document.createElement("strong"); b.textContent = part.slice(2, -2); node.appendChild(b);
      } else if (part) {
        node.appendChild(document.createTextNode(part));
      }
    });
  }
  function add(text, who) {
    var d = document.createElement("div");
    d.className = "jwc-msg " + (who === "me" ? "jwc-me" : who === "staff" ? "jwc-staff" : "jwc-bot");
    if (who === "staff") {
      var label = document.createElement("span"); label.className = "jwc-who";
      label.textContent = STORE + " team"; d.appendChild(label);
    }
    fill(d, text);
    log.appendChild(d);
    log.scrollTop = log.scrollHeight;
    return d;
  }

  // While a person from the store is handling the chat, check for their replies every few seconds.
  var lastId = parseInt(load(LAST) || "0", 10) || 0;
  var pollTimer = null;
  function poll() {
    var sid = load(KEY);
    if (!sid) return;
    fetch(API + "/api/messages?session_id=" + encodeURIComponent(sid) + "&after=" + lastId)
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (data) {
        if (!data) return;
        data.messages.forEach(function (m) {
          add(m.text, "staff"); lastId = Math.max(lastId, m.id);
          if (!panel.classList.contains("open")) btn.textContent = "🔔";
        });
        save(LAST, String(lastId));
        if (!data.paused) { stopPolling(); setLive(false); }
      }).catch(function () {});
  }
  function startPolling() { if (!pollTimer) { pollTimer = setInterval(poll, 4000); poll(); } }
  function stopPolling() { if (pollTimer) { clearInterval(pollTimer); pollTimer = null; } }
  if (load(LIVE) === "1") startPolling();

  var greeted = false;
  function toggle(open) {
    panel.classList.toggle("open", open);
    if (open && !greeted) {
      greeted = true;
      var sid = load(KEY);
      if (!sid) { add(GREETING, "bot"); }
      else {
        fetch(API + "/api/history?session_id=" + encodeURIComponent(sid))
          .then(function (r) { return r.ok ? r.json() : null; })
          .then(function (data) {
            if (!data || !data.messages.length) { add(GREETING, "bot"); return; }
            data.messages.forEach(function (m) {
              add(m.text, m.role === "customer" ? "me" : m.role === "staff" ? "staff" : "bot");
              lastId = Math.max(lastId, m.id);
            });
            save(LAST, String(lastId));
            setLive(data.paused);
          }).catch(function () { add(GREETING, "bot"); });
      }
    }
    if (open) btn.textContent = "💬";
    if (open) input.focus();
  }
  btn.addEventListener("click", function () { toggle(!panel.classList.contains("open")); });
  panel.querySelector(".jwc-close").addEventListener("click", function () { toggle(false); });
  var banner = panel.querySelector(".jwc-banner");
  function setLive(on) { banner.classList.toggle("on", !!on); save(LIVE, on ? "1" : ""); if (on) startPolling(); }
  panel.querySelector(".jwc-new").addEventListener("click", function () {
    stopPolling(); save(KEY, ""); save(LAST, "0"); lastId = 0; setLive(false);
    log.textContent = ""; add(GREETING, "bot"); input.focus();
  });

  form.addEventListener("submit", function (e) {
    e.preventDefault();
    var text = input.value.trim();
    if (!text || busy) return;
    busy = true; sendBtn.disabled = true; input.value = "";
    add(text, "me");
    var typing = document.createElement("div");
    typing.className = "jwc-typing";
    typing.textContent = "typing…";
    log.appendChild(typing);
    log.scrollTop = log.scrollHeight;

    var body = { message: text };
    var sid = load(KEY);
    if (sid) body.session_id = sid;

    fetch(API + "/api/chat", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body)
    }).then(function (r) {
      if (r.status === 429) throw new Error("Too many messages. Please wait a minute and try again.");
      if (!r.ok) throw new Error("Sorry, the assistant is unavailable right now.");
      return r.json();
    }).then(function (data) {
      if (data.session_id) save(KEY, data.session_id);
      if (data.last_id) { lastId = Math.max(lastId, data.last_id); save(LAST, String(lastId)); }
      if (data.reply) add(data.reply, "bot");
      if (data.handed_off) setLive(true);
    }).catch(function (err) {
      add(err.message || "Connection problem. Please try again.", "bot");
    }).then(function () {
      typing.remove(); busy = false; sendBtn.disabled = false; input.focus();
    });
  });
})();
