import os, shutil
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

FILES = {"/": ("index.html", "text/html; charset=utf-8"),
         "/index.html": ("index.html", "text/html; charset=utf-8"),
         "/student.apk": ("student.apk", "application/vnd.android.package-archive")}
BASE = os.path.dirname(os.path.abspath(__file__))

class Site(BaseHTTPRequestHandler):
    def do_GET(self):
        item = FILES.get(self.path.split("?")[0])
        path = os.path.join(BASE, item[0]) if item else ""
        if not os.path.isfile(path):
            return self.send_error(404)
        self.send_response(200)
        self.send_header("Content-Type", item[1])
        self.send_header("Content-Length", str(os.path.getsize(path)))
        self.end_headers()
        with open(path, "rb") as f:
            shutil.copyfileobj(f, self.wfile)

ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT", 8000))), Site).serve_forever()
