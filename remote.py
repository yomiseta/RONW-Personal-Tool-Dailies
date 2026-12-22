"""Remote control: a small web page that shows the console on a phone and works its buttons.

The server runs in its own thread inside the program and uses only the standard library. The page
shows the same log lines and ACTION text as the console and has START/STOP, PAUSE/UNPAUSE, a
screenshot button, a LOOTS button that shows the Congrats screenshots of the Loots folder, and an
ACCOUNTS button to check or uncheck the accounts that are automated. Commands are not carried out here: they are put on the console's queue and
carried out by the console itself, so the buttons on the PC and on the phone always agree.

Safety:
  * every request except the page itself needs the password in remote_key.txt (created on the first
    start with a random password; edit the file to choose another one),
  * only devices of the home network, this PC and Tailscale are served; any other address is refused,
  * eight wrong passwords from one address lock that address out for five minutes,
  * nothing but the log lines already shown in the console, the screen picture and the Loots pictures
    is sent, and passwords are never logged.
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

import accounts
import config
import lootview
import runerrors
import settings

KEY_FILE = Path(__file__).parent / "remote_key.txt"
COMMANDS = ("start", "stop", "pause", "resume")
MAX_AFK_BODY = 256            # bytes of the request that chooses an AFK Grind monster
MAX_CHARS_BODY = 512          # bytes of the request that chooses the characters of an account
MAX_ACCOUNTS_BODY = 8192      # bytes of the request that checks or unchecks accounts
_accounts_lock = threading.Lock()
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


def _monster_names():
    """The AFK Grind monsters for the drop-down, "None" first. Only "None" when the folder cannot be read."""
    try:
        import AfkGrind
        return AfkGrind.monster_names()
    except Exception:
        return ["None"]


def _accounts_state(console):
    """The account names in file order with their checked state. Passwords are never sent."""
    try:
        names = [acc.name for acc in accounts.load_all()]
    except accounts.AccountsError as err:
        return {"error": str(err)}
    unchecked = accounts.disabled_names(console.settings)
    return {"accounts": [{"name": n, "enabled": n not in unchecked,
                          "chars": accounts.chars_of(console.settings, n),
                          "afk": {str(i): accounts.afk_monster(console.settings, n, i)
                                  for i in range(1, accounts.CHAR_COUNT + 1)}} for n in names],
            "monsters": _monster_names(),
            "running": console.state != "IDLE"}


def _set_accounts(console, names, enabled):
    """Checks or unchecks accounts, like the checkboxes of the Accounts window (same saved choice).
    Only names that exist in Accounts.ini are accepted. Returns how many were changed, or None when
    Accounts.ini cannot be read. The running bot keeps its list: a change counts from the next START."""
    with _accounts_lock:
        try:
            known = {acc.name for acc in accounts.load_all()}
        except accounts.AccountsError:
            return None
        chosen = [n for n in names if n in known]
        for name in chosen:
            accounts.set_enabled(console.settings, name, enabled)
        settings.save(console.settings)
    if len(chosen) == 1:
        console.log(f"Remote: account {chosen[0]} {'checked' if enabled else 'unchecked'}.")
    elif chosen:
        console.log(f"Remote: {len(chosen)} accounts {'checked' if enabled else 'unchecked'}.")
    return len(chosen)


def _set_chars(console, name, chars):
    """Saves which characters (1 to 4) of an account the bot runs, like the CHAR window of the
    Accounts window. Only an account of Accounts.ini is accepted. Returns the saved list, or None
    when the account is unknown or Accounts.ini cannot be read."""
    with _accounts_lock:
        try:
            known = {acc.name for acc in accounts.load_all()}
        except accounts.AccountsError:
            return None
        if name not in known:
            return None
        accounts.set_chars(console.settings, name, chars)
        settings.save(console.settings)
        saved = accounts.chars_of(console.settings, name)
    console.log(f"Remote: characters of {name}: {', '.join(str(n) for n in saved)}.")
    return saved


def _set_afk(console, name, number, monster):
    """Saves the AFK Grind monster of one character, like the drop-down of the Accounts window.
    Only an account of Accounts.ini and a monster of the AfkGrind folder are accepted. Returns the
    saved monster, or None when something is not accepted."""
    if monster not in _monster_names():
        return None
    with _accounts_lock:
        try:
            known = {acc.name for acc in accounts.load_all()}
        except accounts.AccountsError:
            return None
        if name not in known:
            return None
        accounts.set_afk_monster(console.settings, name, number, monster)
        settings.save(console.settings)
    console.log(f"Remote: AFK Grind monster of {name}, character {number}: {monster}.")
    return monster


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

        def _send(self, code, body=b"", content_type="text/plain; charset=utf-8", cache="no-store"):
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", cache)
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
            if url.path == "/api/accounts":
                if not self._authorised():
                    return
                return self._json(200, _accounts_state(console))
            if url.path == "/api/errors":
                if not self._authorised():
                    return
                return self._json(200, {"errors": runerrors.items(), "running": console.state != "IDLE"})
            if url.path == "/api/error/shot":
                if not self._authorised():
                    return
                # Only a screenshot named in this run's error list is served, never a free file name.
                name = parse_qs(url.query).get("name", [""])[0]
                path = Path(__file__).parent / "Logs" / name
                if name not in runerrors.shot_names() or not path.is_file():
                    return self._json(404, {"error": "Not found."})
                return self._send(200, path.read_bytes(), "image/png", "private, max-age=3600")
            if url.path == "/api/loots":
                if not self._authorised():
                    return
                return self._json(200, {"shots": lootview.list_shots()})
            if url.path in ("/api/loot/thumb", "/api/loot/img"):
                if not self._authorised():
                    return
                thumb = url.path.endswith("thumb")
                data = lootview.read_picture(parse_qs(url.query).get("name", [""])[0], thumb)
                if data is None:
                    return self._json(404, {"error": "Not found."})
                # A screenshot never changes once it is saved, so the phone may keep it.
                return self._send(200, data, "image/jpeg" if thumb else "image/png", "private, max-age=86400")
            self._send(404, b"Not found")

        def do_POST(self):
            if not _allowed(self._ip()):
                return self._send(403, b"Forbidden")
            path = urlparse(self.path).path
            if path not in ("/api/cmd", "/api/accounts", "/api/chars", "/api/afk"):
                return self._send(404, b"Not found")
            if not self._authorised():
                return
            try:
                length = int(self.headers.get("Content-Length", "0") or 0)
            except ValueError:
                length = 0
            limit = {"/api/accounts": MAX_ACCOUNTS_BODY, "/api/chars": MAX_CHARS_BODY,
                     "/api/afk": MAX_AFK_BODY}.get(path, 1024)
            if length > limit:
                return self._send(413, b"Too large")
            if path == "/api/afk":
                try:
                    body = json.loads(self.rfile.read(length) or b"{}")
                    name, number, monster = body.get("name"), body.get("number"), body.get("monster")
                except (ValueError, AttributeError):
                    name = number = monster = None
                if (not isinstance(name, str) or type(number) is not int
                        or not 1 <= number <= accounts.CHAR_COUNT or not isinstance(monster, str)):
                    return self._json(400, {"error": "A name, a character 1 to 4 and a monster are needed."})
                saved = _set_afk(console, name, number, monster)
                if saved is None:
                    return self._json(404, {"error": "Unknown account or monster."})
                return self._json(200, {"ok": True, "monster": saved})
            if path == "/api/chars":
                try:
                    body = json.loads(self.rfile.read(length) or b"{}")
                    name, chars = body.get("name"), body.get("chars")
                except (ValueError, AttributeError):
                    name = chars = None
                if (not isinstance(name, str) or not isinstance(chars, list)
                        or not all(type(n) is int and 1 <= n <= accounts.CHAR_COUNT for n in chars)):
                    return self._json(400, {"error": "A name and characters 1 to 4 are needed."})
                saved = _set_chars(console, name, chars)
                if saved is None:
                    return self._json(404, {"error": "Unknown account."})
                return self._json(200, {"ok": True, "chars": saved})
            if path == "/api/accounts":
                try:
                    body = json.loads(self.rfile.read(length) or b"{}")
                    names, enabled = body.get("names"), body.get("enabled")
                except (ValueError, AttributeError):
                    names = enabled = None
                if (not isinstance(names, list) or not all(isinstance(n, str) for n in names)
                        or not isinstance(enabled, bool)):
                    return self._json(400, {"error": "Names and enabled are needed."})
                changed = _set_accounts(console, names, enabled)
                if changed is None:
                    return self._json(503, {"error": "Accounts.ini could not be read."})
                return self._json(200, {"ok": True, "changed": changed})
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
#bar{display:grid;grid-template-columns:repeat(6,1fr);gap:10px;padding:12px 16px calc(12px + env(safe-area-inset-bottom))}
#main,#pause{grid-column:span 3}#shot,#loot,#accts,#errs{grid-column:span 2}
button{flex:1;min-height:48px;border:1.5px solid currentColor;border-radius:10px;background:var(--bg);
       font:600 15px system-ui,sans-serif;letter-spacing:.04em;cursor:pointer}
button:disabled{opacity:.35}
#errs{color:var(--red)}#accts{color:var(--green)}#main{color:var(--green)}#main.stop{color:var(--red)}#pause{color:var(--yellow)}#shot{color:var(--cyan)}#loot{color:var(--magenta)}
#note{display:none;margin:0 16px 8px;color:var(--red);font-size:13px}
.layer{position:fixed;inset:0;display:none;flex-direction:column;align-items:center;justify-content:center;
       gap:14px;padding:16px;background:rgba(5,8,15,.985)}
.layer.on{display:flex}
.layer input{width:100%;max-width:320px;padding:12px;border-radius:10px;border:1.5px solid var(--cyan);
             background:var(--panel);color:var(--text);font-size:16px}
.layer .msg{color:var(--red);min-height:1.2em;font-size:14px}
#pic{max-width:100%;max-height:70vh;border:1px solid var(--cyan);border-radius:8px}
.layer .buttons{display:flex;gap:10px;width:100%;max-width:320px}
.full{justify-content:flex-start;align-items:stretch;gap:8px;padding:calc(12px + env(safe-area-inset-top)) 12px calc(12px + env(safe-area-inset-bottom))}
.full{background:var(--bg)}
.full header{padding:0}
#days{display:flex;gap:6px;overflow-x:auto;flex:none;padding-bottom:2px}
.day{flex:none;min-height:0;padding:5px 12px;border-radius:999px;border:1px solid var(--line);color:var(--muted);font-size:13px}
.day.on{border-color:var(--cyan);color:var(--cyan)}
#find{flex:none;width:100%;max-width:none;padding:10px;border-radius:10px;border:1.5px solid var(--line);background:var(--panel);color:var(--text);font-size:16px}
#grid{flex:1;min-height:0;overflow-y:auto;-webkit-overflow-scrolling:touch;display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));grid-auto-rows:max-content;gap:8px;align-content:start}
.card{border:1px solid var(--line);border-radius:8px;background:var(--panel);overflow:hidden;cursor:pointer}
.card .thumb{position:relative;width:100%;padding-top:71.7%;background:var(--line)}
.card .thumb img{position:absolute;top:0;left:0;width:100%;height:100%;object-fit:contain}
.card .label{display:flex;justify-content:space-between;gap:6px;padding:6px 8px;font-size:12px;overflow-wrap:anywhere}
.card small{color:var(--muted);flex:none}
#viewBox{flex:1;min-height:0;display:flex;overflow:auto;border:1px solid var(--cyan);border-radius:8px;background:#000;touch-action:pan-x pan-y pinch-zoom}
#viewPic{display:block;margin:auto;max-width:100%;max-height:100%;object-fit:contain}
#viewPic.zoom{width:250%;max-width:none;max-height:none}
#acctList{flex:1;min-height:0;overflow-y:auto;-webkit-overflow-scrolling:touch;display:flex;flex-direction:column;gap:6px}
.acct{flex:none;display:flex;align-items:center;gap:12px;min-height:48px;padding:8px 12px;border:1px solid var(--line);border-radius:10px;background:var(--panel);cursor:pointer}
.acct .box{flex:none;width:24px;height:24px;border:2px solid var(--muted);border-radius:6px;display:flex;align-items:center;justify-content:center;font-size:16px;line-height:1;color:var(--bg)}
.acct.on{border-color:var(--green)}
.acct.on .box{background:var(--green);border-color:var(--green)}
.acct .n{flex:none;width:28px;text-align:right;color:var(--muted);font-size:12px}
.acct .name{overflow-wrap:anywhere;flex:1}
.acct .chr{flex:none;min-height:34px;padding:0 12px;border-radius:8px;color:var(--cyan);font-size:13px}
#chars{gap:10px}
.chk{display:flex;align-items:center;gap:12px;width:100%;max-width:380px;min-height:48px;padding:8px 12px;border:1px solid var(--line);border-radius:10px;background:var(--panel);cursor:pointer}
.chk.on{border-color:var(--cyan)}
.chk select{margin-left:auto;flex:none;max-width:45%;padding:6px;border-radius:8px;border:1.5px solid var(--cyan);background:var(--bg);color:var(--text);font:600 13px system-ui,sans-serif}
.chk .box{flex:none;width:24px;height:24px;border:2px solid var(--muted);border-radius:6px;display:flex;align-items:center;justify-content:center;color:var(--bg)}
.chk.on .box{background:var(--cyan);border-color:var(--cyan)}
#errList{flex:1;min-height:0;overflow-y:auto;-webkit-overflow-scrolling:touch;display:flex;flex-direction:column;gap:8px;width:100%}
.err{flex:none;padding:10px 12px;border:1px solid var(--red);border-radius:10px;background:var(--panel);font-size:13px;overflow-wrap:anywhere}
.err b{display:block;color:var(--yellow);margin-bottom:4px}
.err a{color:var(--cyan);display:inline-block;margin-top:6px;cursor:pointer;text-decoration:underline}
.acct.off .name{color:var(--muted)}
#acctNote{flex:none;color:var(--muted);font-size:13px;min-height:1.2em}
#viewInfo{flex:none;text-align:center;font-size:13px;color:var(--muted)}
.bar2{display:flex;gap:10px;flex:none}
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
  <button id="loot">LOOTS</button>
  <button id="accts">ACCOUNTS</button>
  <button id="errs">ERRORS</button>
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

<div id="loots" class="layer full">
  <header><h1>LOOTS</h1><span class="chip IDLE" id="lootCount">0</span></header>
  <div id="days"></div>
  <input id="find" placeholder="Filter by account" autocomplete="off">
  <div class="msg" id="lootMsg"></div>
  <div id="grid"></div>
  <div class="bar2">
    <button id="lootAgain" style="color:var(--cyan)">REFRESH</button>
    <button id="lootClose" style="color:var(--muted)">CLOSE</button>
  </div>
</div>

<div id="accounts" class="layer full">
  <header><h1>ACCOUNTS</h1><span class="chip IDLE" id="acctCount">0</span></header>
  <div id="acctNote"></div>
  <div class="bar2">
    <button id="acctAll" style="color:var(--green)">CHECK ALL</button>
    <button id="acctNone" style="color:var(--yellow)">UNCHECK ALL</button>
  </div>
  <div id="acctList"></div>
  <div class="bar2">
    <button id="acctClose" style="color:var(--muted)">CLOSE</button>
  </div>
</div>

<div id="chars" class="layer">
  <h1 id="charTitle">CHARACTERS</h1>
  <div id="charBoxes" style="display:flex;flex-direction:column;gap:10px;width:100%;align-items:center"></div>
  <div class="msg" id="charMsg" style="color:var(--muted)">No tick means the 1st character.</div>
  <button id="charClose" style="flex:none;width:100%;max-width:320px;color:var(--muted)">CLOSE</button>
</div>

<div id="errors" class="layer full">
  <header><h1>ERRORS</h1><span class="chip IDLE" id="errCount">0</span></header>
  <div class="msg" id="errMsg"></div>
  <div id="errList"></div>
  <div class="bar2">
    <button id="errAgain" style="color:var(--cyan)">REFRESH</button>
    <button id="errClose" style="color:var(--muted)">CLOSE</button>
  </div>
</div>

<div id="viewer" class="layer full">
  <div id="viewInfo"></div>
  <div id="viewBox"><img id="viewPic" alt="Loot screenshot"></div>
  <div class="msg" id="viewMsg"></div>
  <div class="bar2">
    <button id="prev" style="color:var(--cyan)">PREV</button>
    <button id="next" style="color:var(--cyan)">NEXT</button>
    <button id="viewClose" style="color:var(--muted)">BACK</button>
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
  options.cache = options.cache || "no-store";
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

// ----- Loots: the Congrats screenshots, newest first -----
let shots = [], lootDay = "", lootUrls = [], shown = [], viewIndex = 0, viewUrl = "", lazy = null;

async function pictureUrl(kind, name) {
  const r = await api("/api/loot/" + kind + "?name=" + encodeURIComponent(name), {cache: "default"});
  if (!r.ok) throw new Error(r.status);
  return URL.createObjectURL(await r.blob());
}

function clearGrid() {
  if (lazy) lazy.disconnect();
  lootUrls.forEach(u => URL.revokeObjectURL(u));
  lootUrls = [];
  $("grid").textContent = "";
}

function renderLoots() {
  const days = [...new Set(shots.map(s => s.date))];
  if (!days.includes(lootDay)) lootDay = days[0] || "";
  $("days").textContent = "";
  for (const d of days) {
    const b = document.createElement("button");
    b.className = "day" + (d === lootDay ? " on" : "");
    b.textContent = d.replace(/_/g, "-");
    b.onclick = () => { lootDay = d; renderLoots(); };
    $("days").appendChild(b);
  }
  const q = $("find").value.trim().toLowerCase();
  shown = shots.filter(s => s.date === lootDay && s.account.toLowerCase().includes(q));
  $("lootCount").textContent = shown.length;
  $("lootMsg").textContent = shots.length ? "" : "No Congrats screenshots yet.";
  clearGrid();
  lazy = new IntersectionObserver(entries => {
    for (const e of entries) {
      if (!e.isIntersecting) continue;
      lazy.unobserve(e.target);
      const img = e.target;
      pictureUrl("thumb", img.dataset.name).then(u => { lootUrls.push(u); img.src = u; }).catch(() => {});
    }
  }, {root: $("grid"), rootMargin: "200px"});
  shown.forEach((s, i) => {
    const card = document.createElement("div");
    card.className = "card";
    const thumb = document.createElement("div");
    thumb.className = "thumb";
    const img = document.createElement("img");
    img.dataset.name = s.name;
    img.alt = s.account;
    thumb.appendChild(img);
    const label = document.createElement("div");
    label.className = "label";
    const who = document.createElement("span");
    who.textContent = s.account + (s.extra ? " #" + s.extra : "");
    const when = document.createElement("small");
    when.textContent = s.time;
    label.appendChild(who);
    label.appendChild(when);
    card.appendChild(thumb);
    card.appendChild(label);
    card.onclick = () => openViewer(i);
    $("grid").appendChild(card);
    lazy.observe(img);
  });
}

async function loadLoots() {
  $("lootMsg").textContent = "Loading...";
  try {
    const r = await api("/api/loots");
    if (!r.ok) throw new Error(r.status);
    shots = (await r.json()).shots;
    renderLoots();
  } catch (e) {
    $("lootMsg").textContent = "The list could not be loaded.";
  }
}

async function openViewer(i) {
  if (i < 0 || i >= shown.length) return;
  viewIndex = i;
  const s = shown[i];
  $("viewer").classList.add("on");
  $("viewInfo").textContent = s.account + (s.extra ? " #" + s.extra : "") + "  " + s.date.replace(/_/g, "-") +
                              " " + s.time + "  (" + (i + 1) + "/" + shown.length + ")";
  $("viewMsg").textContent = "Loading...";
  $("viewPic").classList.remove("zoom");
  try {
    const u = await pictureUrl("img", s.name);
    if (viewIndex !== i) { URL.revokeObjectURL(u); return; }   // another picture was chosen meanwhile
    if (viewUrl) URL.revokeObjectURL(viewUrl);
    viewUrl = u;
    $("viewPic").src = u;
    $("viewMsg").textContent = "";
  } catch (e) {
    $("viewMsg").textContent = "The picture could not be loaded.";
  }
}

$("loot").onclick = () => { $("loots").classList.add("on"); loadLoots(); };
$("lootAgain").onclick = loadLoots;
$("lootClose").onclick = () => { $("loots").classList.remove("on"); clearGrid(); };
$("find").addEventListener("input", renderLoots);
$("prev").onclick = () => openViewer(viewIndex - 1);
$("next").onclick = () => openViewer(viewIndex + 1);
$("viewPic").onclick = () => $("viewPic").classList.toggle("zoom");
$("viewClose").onclick = () => $("viewer").classList.remove("on");

// Swipe left for the next picture, right for the previous one. While the picture is zoomed a drag
// moves the picture instead, and two fingers are the browser's own pinch zoom.
let swipe = null;
$("viewBox").addEventListener("touchstart", e => {
  swipe = e.touches.length === 1 ? {x: e.touches[0].clientX, y: e.touches[0].clientY, t: Date.now()} : null;
}, {passive: true});
$("viewBox").addEventListener("touchend", e => {
  const start = swipe;
  swipe = null;
  if (!start || $("viewPic").classList.contains("zoom")) return;
  const t = e.changedTouches[0];
  const dx = t.clientX - start.x, dy = t.clientY - start.y;
  if (Math.abs(dx) > 50 && Math.abs(dx) > Math.abs(dy) * 1.5 && Date.now() - start.t < 900) {
    openViewer(viewIndex + (dx < 0 ? 1 : -1));
  }
}, {passive: true});

// ----- Accounts: check or uncheck the accounts the bot works through -----
let acctList = [], acctMonsters = ["None"];

function renderAccounts() {
  const list = $("acctList");
  list.textContent = "";
  acctList.forEach((a, i) => {
    const row = document.createElement("div");
    row.className = "acct " + (a.enabled ? "on" : "off");
    const n = document.createElement("span");
    n.className = "n";
    n.textContent = (i + 1) + ".";
    const box = document.createElement("span");
    box.className = "box";
    box.textContent = a.enabled ? "\u2713" : "";
    const name = document.createElement("span");
    name.className = "name";
    name.textContent = a.name;
    row.appendChild(n);
    row.appendChild(box);
    row.appendChild(name);
    const chr = document.createElement("button");
    chr.className = "chr";
    chr.textContent = (a.chars && a.chars.length && a.chars.join() !== "1") ? "CHAR " + a.chars.join(",") : "CHAR";
    chr.onclick = ev => { ev.stopPropagation(); openChars(a); };   // does not check or uncheck the account
    row.appendChild(chr);
    row.onclick = () => setAccounts([a.name], !a.enabled);
    list.appendChild(row);
  });
  $("acctCount").textContent = acctList.filter(a => a.enabled).length + "/" + acctList.length;
}

async function loadAccounts() {
  $("acctNote").textContent = "Loading...";
  try {
    const r = await api("/api/accounts");
    const data = await r.json();
    if (!r.ok || data.error) throw new Error(data.error || r.status);
    acctList = data.accounts;
    acctMonsters = data.monsters || ["None"];
    renderAccounts();
    $("acctNote").textContent = data.running
      ? "The bot is running. A change counts from the next START." : "";
  } catch (e) {
    $("acctNote").textContent = "The accounts could not be loaded.";
  }
}

async function setAccounts(names, enabled) {
  const before = acctList.map(a => a.enabled);
  acctList.forEach(a => { if (names.includes(a.name)) a.enabled = enabled; });   // shown at once
  renderAccounts();
  try {
    const r = await api("/api/accounts", {method: "POST", body: JSON.stringify({names, enabled})});
    if (!r.ok) throw new Error(r.status);
  } catch (e) {
    acctList.forEach((a, i) => { a.enabled = before[i]; });
    renderAccounts();
    $("acctNote").textContent = "The change was not saved.";
  }
}

// ----- Characters of one account -----
let charAcct = null;

function renderChars() {
  const box = $("charBoxes");
  box.textContent = "";
  ["1st", "2nd", "3rd", "4th"].forEach((text, i) => {
    const n = i + 1, on = charAcct.chars.includes(n);
    const row = document.createElement("div");
    row.className = "chk" + (on ? " on" : "");
    const mark = document.createElement("span");
    mark.className = "box";
    mark.textContent = on ? "\u2713" : "";
    const label = document.createElement("span");
    label.textContent = text + " Character";
    row.appendChild(mark);
    row.appendChild(label);
    const pick = document.createElement("select");          // the AFK Grind monster of this character
    for (const m of acctMonsters) {
      const opt = document.createElement("option");
      opt.value = opt.textContent = m;
      pick.appendChild(opt);
    }
    pick.value = (charAcct.afk && charAcct.afk[String(n)]) || "None";
    pick.onclick = ev => ev.stopPropagation();               // does not tick or untick the character
    pick.onchange = () => setAfk(n, pick.value);
    row.appendChild(pick);
    row.onclick = () => toggleChar(n);
    box.appendChild(row);
  });
}

function openChars(a) {
  charAcct = a;
  $("charTitle").textContent = a.name;
  $("charMsg").textContent = "No tick means the 1st character.";
  renderChars();
  $("chars").classList.add("on");
}

async function setAfk(n, monster) {
  const before = (charAcct.afk && charAcct.afk[String(n)]) || "None";
  charAcct.afk = charAcct.afk || {};
  charAcct.afk[String(n)] = monster;
  try {
    const r = await api("/api/afk", {method: "POST", body: JSON.stringify({name: charAcct.name, number: n, monster})});
    if (!r.ok) throw new Error(r.status);
  } catch (e) {
    charAcct.afk[String(n)] = before;
    $("charMsg").textContent = "The monster was not saved.";
    renderChars();
  }
}

async function toggleChar(n) {
  const before = charAcct.chars.slice();
  const now = before.includes(n) ? before.filter(x => x !== n) : before.concat([n]).sort();
  charAcct.chars = now;
  renderChars();
  try {
    const r = await api("/api/chars", {method: "POST", body: JSON.stringify({name: charAcct.name, chars: now})});
    if (!r.ok) throw new Error(r.status);
    charAcct.chars = (await r.json()).chars;       // the server's answer: [1] when nothing is ticked
  } catch (e) {
    charAcct.chars = before;
    $("charMsg").textContent = "The change was not saved.";
  }
  renderChars();
  renderAccounts();
}

$("charClose").onclick = () => $("chars").classList.remove("on");

// ----- Errors of the current run, each with a link to its screenshot -----
let errUrls = [];

async function viewErrorShot(name) {
  try {
    const r = await api("/api/error/shot?name=" + encodeURIComponent(name));
    if (!r.ok) throw new Error(r.status);
    const url = URL.createObjectURL(await r.blob());
    errUrls.push(url);
    window.open(url, "_blank");
  } catch (e) {
    $("errMsg").textContent = "The screenshot could not be opened.";
  }
}

async function loadErrors() {
  $("errMsg").textContent = "Loading...";
  try {
    const r = await api("/api/errors");
    const data = await r.json();
    if (!r.ok) throw new Error(r.status);
    errUrls.forEach(u => URL.revokeObjectURL(u));
    errUrls = [];
    $("errList").textContent = "";
    $("errCount").textContent = data.errors.length;
    $("errMsg").textContent = data.errors.length ? "" : "No errors in this run.";
    for (const e of data.errors) {
      const card = document.createElement("div");
      card.className = "err";
      const head = document.createElement("b");
      head.textContent = e.account + "  \u00b7  " + e.time;
      const text = document.createElement("div");
      text.textContent = e.message;
      card.appendChild(head);
      card.appendChild(text);
      if (e.shot) {
        const link = document.createElement("a");
        link.textContent = "[VIEW SCREENSHOT]";
        link.onclick = () => viewErrorShot(e.shot);
        card.appendChild(link);
      }
      $("errList").appendChild(card);
    }
  } catch (e) {
    $("errMsg").textContent = "The errors could not be loaded.";
  }
}

$("errs").onclick = () => { $("errors").classList.add("on"); loadErrors(); };
$("errAgain").onclick = loadErrors;
$("errClose").onclick = () => $("errors").classList.remove("on");

$("accts").onclick = () => { $("accounts").classList.add("on"); loadAccounts(); };
$("acctClose").onclick = () => $("accounts").classList.remove("on");
$("acctAll").onclick = () => setAccounts(acctList.map(a => a.name), true);
$("acctNone").onclick = () => { if (confirm("Uncheck every account?")) setAccounts(acctList.map(a => a.name), false); };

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