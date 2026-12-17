"""Lets the Quest browser download finished videos over home Wi-Fi. Off until the person turns it on."""
import html
import os
import re
import secrets
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import quote

PAGE = """<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>Depth Cinema</title><style>body{{background:#15181d;color:#eceae6;font:20px/1.5 system-ui,sans-serif;
max-width:760px;margin:48px auto;padding:0 24px}}h1{{font-size:30px;margin:0 0 6px}}p{{color:#a5a9b1;margin:0 0 28px}}
a{{display:flex;justify-content:space-between;gap:20px;background:#20252c;color:inherit;text-decoration:none;
padding:22px 24px;border-radius:10px;margin:12px 0;overflow-wrap:anywhere}}a:hover{{background:#2b323b}}
span{{color:#f2a052;white-space:nowrap}}</style><h1>Your 3D videos</h1>
<p>Tap one to download it to the headset, then open it in your video player and choose side-by-side 3D.</p>{}"""


def local_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))        # sends nothing, only asks which network is in use
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


class Share:
    def __init__(self, files):
        self.files, self.code, self.misses = files, f"{secrets.randbelow(900000) + 100000}", 0
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def refuse(self, code):
                self.send_response(code)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def do_GET(self):
                m = re.fullmatch(r"/(\d{6})(?:/|/(\d+))?", self.path)
                if outer.misses > 30 or not m or not secrets.compare_digest(m[1], outer.code):
                    outer.misses += self.path != "/favicon.ico"
                    return self.refuse(404)
                files = [f for f in outer.files() if os.path.isfile(f)]
                if m[2] is None:
                    rows = "".join(f'<a href="/{outer.code}/{i}">{html.escape(os.path.basename(f))}'
                                   f"<span>{os.path.getsize(f) / 1e6:,.0f} MB</span></a>" for i, f in enumerate(files))
                    body = PAGE.format(rows or "<p>Nothing converted yet. Reload this page when a video is done.</p>").encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    return self.wfile.write(body)
                if int(m[2]) >= len(files):
                    return self.refuse(404)
                self.give(files[int(m[2])])

            def give(self, path):
                size = os.path.getsize(path)
                r = re.fullmatch(r"bytes=(\d+)-(\d*)", self.headers.get("Range", ""))
                a = int(r[1]) if r else 0
                b = min(int(r[2]) if r and r[2] else size - 1, size - 1)
                if a > b:
                    return self.refuse(416)
                self.send_response(206 if r else 200)
                self.send_header("Content-Type", "video/mp4")
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(b - a + 1))
                if r:
                    self.send_header("Content-Range", f"bytes {a}-{b}/{size}")
                self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quote(os.path.basename(path))}")
                self.end_headers()
                left = b - a + 1
                try:
                    with open(path, "rb") as f:
                        f.seek(a)
                        while left:
                            part = f.read(min(1 << 20, left))
                            if not part:
                                break
                            self.wfile.write(part)
                            left -= len(part)
                except OSError:
                    self.close_connection = True      # headset stopped the download

        for port in (8765, 8766, 8767, 0):
            try:
                self.server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
                break
            except OSError:
                if port == 0:
                    raise
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://{local_ip()}:{self.server.server_port}/{self.code}"

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
