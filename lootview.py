"""A small web page that shows the Congrats screenshots of the Loots folder, to look at them from a
phone on the same Wi-Fi.

The LOOT VIEW button of the console starts and stops it. The page is protected by a key in the
address, so other devices on the network cannot open it without the address the console shows. The
key is made once and kept in lootview_token.txt (do not commit that file: add it to .gitignore).
"""
import hmac
import html
import io
import re
import secrets
import socket
import threading
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

from lootshot import LOOT_DIR

BASE = Path(__file__).parent
TOKEN_FILE = BASE / "lootview_token.txt"
FIRST_PORT = 8780            # the first port tried; the next ones are used when it is taken
PORT_TRIES = 20
THUMB_WIDTH = 480            # pixels: small pictures keep the page quick on a phone
THUMB_CACHE = 300            # thumbnails kept in memory

# yyyy_mm_dd_ACCOUNT_loot.png, or ..._loot_2.png for a second Congrats window of the same login
NAME = re.compile(r"^(\d{4})_(\d{2})_(\d{2})_(.+)_loot(?:_(\d+))?\.png$")


def _token():
    """The key of the address. Made on first use and kept in a file, so a bookmark on the phone keeps working."""
    try:
        text = TOKEN_FILE.read_text(encoding="utf-8").strip()
        if text:
            return text
    except OSError:
        pass
    text = secrets.token_urlsafe(9)
    TOKEN_FILE.write_text(text, encoding="utf-8")
    return text


def lan_address():
    """The address of this PC on the local network (no data is sent: the socket is only used to pick the route)."""
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.connect(("10.255.255.255", 1))
        return probe.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        probe.close()


def _shots():
    """The screenshots as dicts, newest first."""
    found = []
    if LOOT_DIR.is_dir():
        for path in LOOT_DIR.iterdir():
            match = NAME.match(path.name)
            if match and path.is_file():
                year, month, day, account, extra = match.groups()
                found.append({"name": path.name, "date": f"{year}_{month}_{day}", "account": account,
                              "extra": extra, "time": path.stat().st_mtime})
    found.sort(key=lambda s: s["time"], reverse=True)
    return found


class _Handler(BaseHTTPRequestHandler):
    server_version = "LootView"

    def log_message(self, *args):    # no console output for every request
        pass

    # ----- helpers -----
    def _send(self, code, body, kind, cache=None):
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        if cache:
            self.send_header("Cache-Control", cache)
        self.end_headers()
        self.wfile.write(body)

    def _deny(self):
        self._send(403, b"Forbidden", "text/plain; charset=utf-8")

    # ----- pages -----
    def do_GET(self):
        url = urlparse(self.path)
        query = parse_qs(url.query)
        key = (query.get("k") or [""])[0]
        if not hmac.compare_digest(key.encode(), self.server.token.encode()):
            return self._deny()
        if url.path in ("/", ""):
            return self._index((query.get("d") or [""])[0])
        for prefix, thumb in (("/img/", False), ("/thumb/", True)):
            if url.path.startswith(prefix):
                return self._picture(url.path[len(prefix):], thumb)
        self._send(404, b"Not found", "text/plain; charset=utf-8")

    def _picture(self, name, thumb):
        # Only names that are in the folder listing are served, so no path can lead anywhere else.
        if not any(s["name"] == name for s in _shots()):
            return self._send(404, b"Not found", "text/plain; charset=utf-8")
        path = LOOT_DIR / name
        if thumb:
            data = self.server.thumbnail(path)
            return self._send(200, data, "image/jpeg", "private, max-age=86400")
        self._send(200, path.read_bytes(), "image/png", "private, max-age=86400")

    def _index(self, day):
        shots = _shots()
        days = sorted({s["date"] for s in shots}, reverse=True)
        if day not in days:
            day = days[0] if days else ""
        key = quote(self.server.token)
        chips = "".join(
            f'<a class="chip{" on" if d == day else ""}" href="/?k={key}&d={d}">{html.escape(d.replace("_", "-"))}</a>'
            for d in days)
        cards = []
        for s in shots:
            if s["date"] != day:
                continue
            label = html.escape(s["account"] + (f" #{s['extra']}" if s["extra"] else ""))
            when = datetime.fromtimestamp(s["time"]).strftime("%H:%M")
            name = quote(s["name"])
            cards.append(
                f'<a class="card" data-name="{label.lower()}" href="/img/{name}?k={key}">'
                f'<img loading="lazy" src="/thumb/{name}?k={key}" alt="{label}">'
                f'<span>{label}<small>{when}</small></span></a>')
        body = "".join(cards) or '<p class="empty">No Congrats screenshots yet.</p>'
        page = _PAGE.format(chips=chips, cards=body, count=len(cards))
        self._send(200, page.encode("utf-8"), "text/html; charset=utf-8")


_PAGE = """<!doctype html>
<html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>RONW Loots</title>
<style>
body{{margin:0;background:#0b0f1a;color:#e8f4ff;font-family:system-ui,sans-serif}}
header{{position:sticky;top:0;background:#0b0f1a;padding:10px 12px;border-bottom:1px solid #1d2a44;z-index:2}}
h1{{font-size:17px;margin:0 0 8px}}
.chips{{display:flex;gap:6px;overflow-x:auto;padding-bottom:6px}}
.chip{{white-space:nowrap;padding:5px 10px;border-radius:14px;background:#16213a;color:#9fb4d6;text-decoration:none;font-size:13px}}
.chip.on{{background:#00c8ff;color:#001018}}
input{{width:100%;box-sizing:border-box;margin-top:6px;padding:8px;border-radius:8px;border:1px solid #1d2a44;background:#101830;color:#e8f4ff;font-size:15px}}
main{{display:grid;grid-template-columns:repeat(auto-fill,minmax(160px,1fr));gap:8px;padding:10px}}
.card{{display:block;background:#101830;border-radius:8px;overflow:hidden;text-decoration:none;color:inherit}}
.card img{{width:100%;display:block;aspect-ratio:1440/1032;object-fit:cover;background:#16213a}}
.card span{{display:flex;justify-content:space-between;padding:6px 8px;font-size:13px}}
.card small{{color:#7f93b8}}
.empty{{padding:20px;color:#7f93b8}}
</style></head><body>
<header><h1>RONW Loots <small style="color:#7f93b8">({count})</small></h1>
<div class="chips">{chips}</div>
<input id="q" placeholder="Filter by account" autocomplete="off"></header>
<main id="grid">{cards}</main>
<script>
document.getElementById('q').addEventListener('input', function (e) {{
  var q = e.target.value.trim().toLowerCase();
  document.querySelectorAll('.card').forEach(function (c) {{
    c.style.display = c.dataset.name.indexOf(q) >= 0 ? '' : 'none';
  }});
}});
</script></body></html>
"""


class _Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, token):
        super().__init__(address, _Handler)
        self.token = token
        self._thumbs = {}            # file name -> (modified time, JPEG bytes)
        self._lock = threading.Lock()

    def thumbnail(self, path):
        """A small JPEG of a screenshot, made once and kept in memory."""
        stamp = path.stat().st_mtime
        with self._lock:
            cached = self._thumbs.get(path.name)
            if cached and cached[0] == stamp:
                return cached[1]
        try:
            from PIL import Image
            with Image.open(path) as image:
                image = image.convert("RGB")
                image.thumbnail((THUMB_WIDTH, THUMB_WIDTH * 10))
                out = io.BytesIO()
                image.save(out, "JPEG", quality=80)
                data = out.getvalue()
        except Exception:
            data = path.read_bytes()     # the full picture is better than none
        with self._lock:
            if len(self._thumbs) >= THUMB_CACHE:
                self._thumbs.pop(next(iter(self._thumbs)))
            self._thumbs[path.name] = (stamp, data)
        return data


class LootServer:
    """Starts and stops the Loots page. Safe to call from the console's own thread."""

    def __init__(self, log):
        self.log = log
        self._server = None
        self._thread = None
        self.url = ""

    @property
    def running(self):
        return self._server is not None

    def start(self):
        token = _token()
        server, last_error = None, None
        for port in range(FIRST_PORT, FIRST_PORT + PORT_TRIES):
            try:
                server = _Server(("0.0.0.0", port), token)
                break
            except OSError as err:
                last_error = err
        if server is None:
            self.log(f"Loot view: no free port from {FIRST_PORT} on ({last_error}).", "ERROR")
            return False
        self._server = server
        self._thread = threading.Thread(target=server.serve_forever, name="loot-view", daemon=True)
        self._thread.start()
        self.url = f"http://{lan_address()}:{server.server_address[1]}/?k={quote(token)}"
        self.log(f"Loot view is ON. Open this on a phone on the same Wi-Fi: {self.url}", "OK")
        return True

    def stop(self):
        server, self._server = self._server, None
        if server is None:
            return
        def close():
            server.shutdown()        # waits until the serving loop has ended
            server.server_close()
        threading.Thread(target=close, daemon=True).start()
        self.url = ""
        self.log("Loot view is OFF.", "INFO")