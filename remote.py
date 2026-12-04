"""Remote control: a small web page that shows the console on a phone and works its buttons.

The server runs in its own thread inside the program and uses only the standard library. The page
shows the same log lines and ACTION text as the console and has START/STOP, PAUSE/UNPAUSE and a
screenshot button. Commands are not carried out here: they are put on the console's queue and
carried out by the console itself, so the buttons on the PC and on the phone always agree.

Safety:
  * every request except the page itself needs the password in remote_key.txt (created on the first
    start with a random password; edit the file to choose another one),
  * only devices of the home network, this PC and Tailscale are served; any other address is refused,
  * eight wrong passwords from one address lock that address out for five minutes,
  * nothing but the log lines already shown in the console is sent, and passwords are never logged.
It is switched on with REMOTE = on in config.ini (the program must be restarted after a change).
"""
import hmac
import io
import ipaddress
import json
import secrets
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import config

KEY_FILE = Path(__file__).parent / "remote_key.txt"
COMMANDS = ("start", "stop", "pause", "resume")
MAX_LINES_PER_REPLY = 400
LOCKOUT_FAILS = 8
LOCKOUT_SECONDS = 300
SHOT_MAX_SIZE = 1000          # longest side of the screenshot sent to the phone, in pixels
SHOT_QUALITY = 70
BOOT = secrets.token_hex(4)   # changes at every start, so the page knows when the line numbers began again

# Loopback, home networks and Tailscale (100.64.0.0/10). Anything else is refused.
ALLOWED_NETWORKS = [ipaddress.ip_network(n) for n in (
    "127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16",
    "100.64.0.0/10", "::1/128", "fe80::/10")]


def _allowed(ip):
    try:
        address = ipaddress.ip_address(ip.split("%")[0])
    except ValueError:
        return False
    if address.version == 6 and address.ipv4_mapped:
        address = address.ipv4_mapped
    return any(address in network for network in ALLOWED_NETWORKS)


def load_key():
    """The password from remote_key.txt. A random one is written there when the file is missing.
    Returns None when the file cannot be created."""
    try:
        key = KEY_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        key = ""
    if key:
        return key
    key = secrets.token_urlsafe(9)
    try:
        KEY_FILE.write_text(key + "\n", encoding="utf-8")
    except OSError:
        return None
    return key


class _Guard:
    """Checks the password and locks an address out after too many wrong tries."""

    def __init__(self):
        self.lock = threading.Lock()
        self.fails = {}    # ip -> (wrong tries, locked until)

    def check(self, ip, supplied, key):
        """Returns (ok, reason) where reason is "" , "wrong" or "locked"."""
        now = time.time()
        with self.lock:
            count, until = self.fails.get(ip, (0, 0.0))
            if until > now:
                return False, "locked"
        if hmac.compare_digest(supplied.encode("utf-8", "ignore"), key.encode("utf-8")):
            with self.lock:
                self.fails.pop(ip, None)
            return True, ""
        time.sleep(0.5)    # makes guessing slow
        with self.lock:
            count += 1
            until = 0.0
            if count >= LOCKOUT_FAILS:
                count, until = 0, now + LOCKOUT_SECONDS
            self.fails[ip] = (count, until)
        return False, "wrong"


def _state(console, since):
    with console.history_lock:
        rows = [row for row in console.history if row[0] > since]
    rows = rows[-MAX_LINES_PER_REPLY:]
    return {"boot": BOOT, "state": console.state, "stopping": console.stopping,
            "action": console.action_text, "lines": [list(row) for row in rows],
            "last": rows[-1][0] if rows else since}


def _grab_jpeg(console):
    """A picture of the area where the launcher and the game are placed, as JPEG bytes."""
    from PIL import ImageGrab
    x, y, w, h = console.game_area
    image = ImageGrab.grab(bbox=(x, y, x + w, y + h), all_screens=True).convert("RGB")
    image.thumbnail((SHOT_MAX_SIZE, SHOT_MAX_SIZE))
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=SHOT_QUALITY)
    return buffer.getvalue()


def make_handler(console, key):
    guard = _Guard()

    class Handler(BaseHTTPRequestHandler):
        server_version = "RONW"

        def log_message(self, *args):    # the console log is not filled with web requests
            pass

        def _ip(self):
            return self.client_address[0]

        def _send(self, code, body=b"", content_type="text/plain; charset=utf-8"):
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, code, data):
            self._send(code, json.dumps(data).encode("utf-8"), "application/json")

        def _authorised(self):
            ok, reason = guard.check(self._ip(), self.headers.get("X-Key", ""), key)
            if not ok:
                self._json(423 if reason == "locked" else 401, {"error": reason})
            return ok

        def do_GET(self):
            if not _allowed(self._ip()):
                return self._send(403, b"Forbidden")
            url = urlparse(self.path)
            if url.path in ("/", "/index.html"):
                return self._send(200, PAGE.encode("utf-8"), "text/html; charset=utf-8")
            if url.path == "/manifest.json":
                return self._send(200, MANIFEST.encode("utf-8"), "application/manifest+json")
            if url.path == "/api/state":
                if not self._authorised():
                    return
                try:
                    since = int(parse_qs(url.query).get("since", ["0"])[0])
                except ValueError:
                    since = 0
                return self._json(200, _state(console, since))
            if url.path == "/api/shot":
                if not self._authorised():
                    return
                try:
                    data = _grab_jpeg(console)
                except Exception:
                    return self._json(503, {"error": "The screenshot could not be taken."})
                return self._send(200, data, "image/jpeg")
            self._send(404, b"Not found")

        def do_POST(self):
            if not _allowed(self._ip()):
                return self._send(403, b"Forbidden")
            if urlparse(self.path).path != "/api/cmd":
                return self._send(404, b"Not found")
            if not self._authorised():
                return
            try:
                length = int(self.headers.get("Content-Length", "0") or 0)
            except ValueError:
                length = 0
            if length > 1024:
                return self._send(413, b"Too large")
            try:
                command = json.loads(self.rfile.read(length) or b"{}").get("command")
            except (ValueError, AttributeError):
                command = None
            if command not in COMMANDS:
                return self._json(400, {"error": "Unknown command."})
            console.ui_queue.put(("remote", command))
            self._json(200, {"ok": True})

    return Handler


def addresses(port):
    """The addresses this PC can be reached at, as web addresses. Tailscale addresses are marked."""
    found = []
    try:
        names = socket.gethostbyname_ex(socket.gethostname())[2]
    except OSError:
        names = []
    for name in names:
        try:
            address = ipaddress.ip_address(name)
        except ValueError:
            continue
        if address.is_loopback or address.version != 4 or not _allowed(name):
            continue
        tail = " (Tailscale)" if address in ipaddress.ip_network("100.64.0.0/10") else ""
        found.append(f"http://{name}:{port}{tail}")
    return found or [f"http://localhost:{port}"]


def start_if_enabled(console):
    """Starts the server when config.ini has REMOTE = on. Returns the server, or None."""
    if not config.remote_enabled():
        return None
    key = load_key()
    if key is None:
        console.log("Remote control: remote_key.txt could not be created. Not started.", "WARN")
        return None
    port = config.remote_port()
    try:
        server = ThreadingHTTPServer(("0.0.0.0", port), make_handler(console, key))
    except OSError as err:
        console.log(f"Remote control: port {port} could not be opened ({err.strerror}). Not started.", "WARN")
        return None
    threading.Thread(target=server.serve_forever, daemon=True, name="Remote").start()
    console.log("Remote control is on: " + "   ".join(addresses(port)) + ". The password is in remote_key.txt.", "OK")
    return server


MANIFEST = json.dumps({"name": "RONW AUTOniBOSS", "short_name": "RONW", "start_url": "/",
                       "display": "standalone", "background_color": "#0b0f1a", "theme_color": "#0b0f1a"})

PAGE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="theme-color" content="#0b0f1a">
<link rel="manifest" href="/manifest.json">
<title>RONW AUTOniBOSS</title>
<style>
:root{--bg:#0b0f1a;--panel:#111827;--line:#1f2a44;--text:#d7e3f4;--muted:#6b7a99;
      --cyan:#27e3ff;--green:#3dff8b;--yellow:#ffd23f;--red:#ff4d6d;--magenta:#ff3df0}
*{box-sizing:border-box}
html,body{height:100%;margin:0;background:var(--bg);color:var(--text);
          font-family:system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
body{display:flex;flex-direction:column;padding-top:env(safe-area-inset-top)}
header{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:12px 16px 8px}
h1{margin:0;font-size:18px;letter-spacing:.06em;color:var(--cyan)}
.chip{padding:4px 12px;border-radius:999px;border:1px solid currentColor;font-size:13px;
      font-weight:600;letter-spacing:.05em}
.IDLE{color:var(--muted)}.RUNNING{color:var(--green)}.PAUSED{color:var(--yellow)}.STOPPING{color:var(--red)}
#action{margin:0 16px 8px;padding:10px 12px;border:1px solid var(--magenta);border-radius:8px;
        background:var(--panel);display:flex;gap:10px;font-size:14px}
#action span:first-child{color:var(--muted);font-size:12px;padding-top:1px}
#action span:last-child{color:var(--cyan);font-weight:600;overflow-wrap:anywhere}
#log{flex:1;margin:0 16px;padding:8px 10px;overflow-y:auto;border:1px solid var(--cyan);border-radius:8px;
     background:var(--panel);font:12px/1.5 ui-monospace,Consolas,Menlo,monospace}
.row{overflow-wrap:anywhere}
.t{color:var(--muted)}
.l-OK{color:var(--green)}.l-WARN{color:var(--yellow)}.l-ERROR{color:var(--red)}
#bar{display:flex;gap:10px;padding:12px 16px calc(12px + env(safe-area-inset-bottom))}
button{flex:1;min-height:48px;border:1.5px solid currentColor;border-radius:10px;background:var(--bg);
       font:600 15px system-ui,sans-serif;letter-spacing:.04em;cursor:pointer}
button:disabled{opacity:.35}
#main{color:var(--green)}#main.stop{color:var(--red)}#pause{color:var(--yellow)}#shot{color:var(--cyan)}
#note{display:none;margin:0 16px 8px;color:var(--red);font-size:13px}
.layer{position:fixed;inset:0;display:none;flex-direction:column;align-items:center;justify-content:center;
       gap:14px;padding:16px;background:rgba(5,8,15,.985)}
.layer.on{display:flex}
.layer input{width:100%;max-width:320px;padding:12px;border-radius:10px;border:1.5px solid var(--cyan);
             background:var(--panel);color:var(--text);font-size:16px}
.layer .msg{color:var(--red);min-height:1.2em;font-size:14px}
#pic{max-width:100%;max-height:70vh;border:1px solid var(--cyan);border-radius:8px}
.layer .buttons{display:flex;gap:10px;width:100%;max-width:320px}
</style>
</head>
<body>
<header><h1>RONW AUTOniBOSS</h1><span id="chip" class="chip IDLE">...</span></header>
<div id="action"><span>ACTION</span><span id="actionText">-</span></div>
<div id="note">Connection lost. Trying again...</div>
<div id="log"></div>
<div id="bar">
  <button id="main" disabled>START</button>
  <button id="pause" disabled>PAUSE</button>
  <button id="shot">SCREEN</button>
</div>

<div id="login" class="layer">
  <h1>RONW AUTOniBOSS</h1>
  <input id="pw" type="password" placeholder="Password" autocomplete="current-password">
  <div class="msg" id="loginMsg"></div>
  <button id="go" style="flex:none;width:100%;max-width:320px;color:var(--cyan)">OPEN</button>
</div>

<div id="shots" class="layer">
  <img id="pic" alt="Game screen">
  <div class="msg" id="shotMsg"></div>
  <div class="buttons">
    <button id="again" style="color:var(--cyan)">REFRESH</button>
    <button id="close" style="color:var(--muted)">CLOSE</button>
  </div>
</div>

<script>
"use strict";
const $ = id => document.getElementById(id);
let key = "";
try { key = localStorage.getItem("ronw_key") || ""; } catch (e) {}
let since = 0, boot = null, current = {state: "IDLE", stopping: false}, timer = null, failed = 0;

function api(path, options) {
  options = options || {};
  options.headers = Object.assign({}, options.headers, {"X-Key": key});
  options.cache = "no-store";
  return fetch(path, options);
}

function showLogin(message) {
  $("login").classList.add("on");
  $("loginMsg").textContent = message || "";
  setTimeout(() => $("pw").focus(), 50);
}

function addLines(lines) {
  const log = $("log");
  const atEnd = log.scrollHeight - log.scrollTop - log.clientHeight < 40;
  for (const [, stamp, level, message] of lines) {
    const row = document.createElement("div");
    row.className = "row l-" + level;
    const time = document.createElement("span");
    time.className = "t";
    time.textContent = "[" + stamp + "] ";
    row.appendChild(time);
    row.appendChild(document.createTextNode(message));
    log.appendChild(row);
  }
  while (log.childElementCount > 700) log.removeChild(log.firstChild);
  if (atEnd) log.scrollTop = log.scrollHeight;
}

function render(data) {
  current = data;
  const name = data.stopping ? "STOPPING" : data.state;
  $("chip").textContent = name;
  $("chip").className = "chip " + name;
  $("actionText").textContent = data.action || "-";
  const main = $("main"), pause = $("pause");
  const running = data.state !== "IDLE";
  main.textContent = data.stopping ? "STOPPING..." : (running ? "STOP" : "START");
  main.className = running ? "stop" : "";
  main.disabled = data.stopping;
  pause.textContent = data.state === "PAUSED" ? "UNPAUSE" : "PAUSE";
  pause.disabled = !running || data.stopping;
}

async function poll() {
  clearTimeout(timer);
  let delay = document.hidden ? 5000 : 1500;
  if (!key) { showLogin(""); return; }
  try {
    const r = await api("/api/state?since=" + since);
    if (r.status === 401) { showLogin("Wrong password."); return; }
    if (r.status === 423) { showLogin("Too many wrong tries. Wait a few minutes."); return; }
    const data = await r.json();
    if (boot !== null && data.boot !== boot) { since = 0; $("log").textContent = ""; boot = data.boot; timer = setTimeout(poll, 100); return; }
    boot = data.boot;
    addLines(data.lines);
    since = data.last;
    render(data);
    failed = 0;
    $("note").style.display = "none";
  } catch (e) {
    if (++failed >= 2) $("note").style.display = "block";
    delay = 3000;
  }
  timer = setTimeout(poll, delay);
}

async function send(command) {
  try {
    const r = await api("/api/cmd", {method: "POST", body: JSON.stringify({command})});
    if (!r.ok) throw new Error(r.status);
  } catch (e) {
    $("note").textContent = "The command was not sent.";
    $("note").style.display = "block";
    setTimeout(() => { $("note").textContent = "Connection lost. Trying again..."; }, 3000);
  }
  poll();
}

$("main").onclick = () => {
  if (current.state === "IDLE") send("start");
  else if (confirm("Stop the bot?")) send("stop");
};
$("pause").onclick = () => send(current.state === "PAUSED" ? "resume" : "pause");

async function showShot() {
  $("shots").classList.add("on");
  $("shotMsg").textContent = "Taking the picture...";
  try {
    const r = await api("/api/shot");
    if (!r.ok) throw new Error(r.status);
    const url = URL.createObjectURL(await r.blob());
    const old = $("pic").src;
    $("pic").src = url;
    if (old.startsWith("blob:")) URL.revokeObjectURL(old);
    $("shotMsg").textContent = "";
  } catch (e) {
    $("shotMsg").textContent = "The picture could not be taken.";
  }
}
$("shot").onclick = showShot;
$("again").onclick = showShot;
$("close").onclick = () => $("shots").classList.remove("on");

function login() {
  key = $("pw").value;
  try { localStorage.setItem("ronw_key", key); } catch (e) {}
  $("login").classList.remove("on");
  $("pw").value = "";
  poll();
}
$("go").onclick = login;
$("pw").addEventListener("keydown", e => { if (e.key === "Enter") login(); });
document.addEventListener("visibilitychange", () => { if (!document.hidden) poll(); });
poll();
</script>
</body>
</html>
"""