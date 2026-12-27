import os, shutil, json, hashlib, hmac, time, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

FILES = {"/": ("index.html", "text/html; charset=utf-8"),
         "/index.html": ("index.html", "text/html; charset=utf-8"),
         "/student.apk": ("student.apk", "application/vnd.android.package-archive")}
BASE = os.path.dirname(os.path.abspath(__file__))

DB = os.path.join(BASE, "data.json")
LOCK, FAILS = threading.Lock(), {}

def load():
    try:
        with open(DB, encoding="utf-8") as f: return json.load(f)
    except (OSError, ValueError):
        return {"students": {}, "common": {}, "inbox": []}

def save(d):
    with open(DB + ".tmp", "w", encoding="utf-8") as f: json.dump(d, f, ensure_ascii=False)
    os.replace(DB + ".tmp", DB)

def digest(p, salt):
    return hashlib.pbkdf2_hmac("sha256", p.encode(), bytes.fromhex(salt), 100000).hex()

class Site(BaseHTTPRequestHandler):
    def reply(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        try:
            size = int(self.headers.get("Content-Length", 0))
            if size > 30_000_000: return self.reply(413, {"error": "حجم زیاد است"})
            q = json.loads(self.rfile.read(size))
            with LOCK: self.api(q)
        except (ValueError, KeyError, TypeError, AttributeError):
            self.reply(400, {"error": "درخواست نادرست"})

    def api(self, q):
        d = load()
        if self.path == "/api/sync":
            key = os.environ.get("TEACHER_KEY", "")
            if len(key) < 8 or not hmac.compare_digest(key.encode(), str(q["key"]).encode()):
                time.sleep(1)
                return self.reply(403, {"error": "کلید استاد نادرست است یا در سرور تنظیم نشده"})
            old, d["students"] = d["students"], {}
            for sid, v in q["students"].items():
                salt = os.urandom(16).hex()
                new = {"salt": salt, "hash": digest(v["pass"], salt), "data": v["data"]}
                new.update(tsalt=new["salt"], thash=new["hash"])
                prev = old.get(sid)
                # keep the student's own password unless the teacher set a new one
                if prev and prev.get("own") and digest(v["pass"], prev["tsalt"]) == prev["thash"]:
                    new.update({k: prev[k] for k in ("salt", "hash", "tsalt", "thash", "own")})
                d["students"][sid] = new
            d["common"] = q["common"]
            save(d)
            return self.reply(200, {"inbox": d["inbox"]})
        sid = str(q["sid"])
        recent = [t for t in FAILS.get(sid, []) if time.time() - t < 900]
        if len(recent) >= 5: return self.reply(429, {"error": "تلاش زیاد؛ ۱۵ دقیقه بعد"})
        u = d["students"].get(sid)
        if not u or not hmac.compare_digest(digest(str(q["pass"]), u["salt"]), u["hash"]):
            FAILS[sid] = recent + [time.time()]
            return self.reply(403, {"error": "شماره دانشجویی یا رمز نادرست است"})
        if self.path == "/api/login":
            return self.reply(200, {**d["common"], **u["data"]})
        if self.path == "/api/password":
            if len(str(q["new"])) < 6: return self.reply(400, {"error": "رمز جدید حداقل ۶ نویسه باشد"})
            u["salt"] = os.urandom(16).hex()
            u["hash"] = digest(str(q["new"]), u["salt"])
            u["own"] = True
            save(d)
            return self.reply(200, {"ok": True})
        if self.path == "/api/send":
            item = {**q["item"], "sid": sid, "type": q["type"], "id": f"{time.time():.3f}"}
            if q["type"] == "appt" and sum(x["type"] == "appt" and x["slot"] == item["slot"] for x in d["inbox"]) >= 2:
                return self.reply(409, {"error": "ظرفیت این نوبت تکمیل است"})
            d["inbox"].append(item)
            save(d)
            return self.reply(200, {"ok": True})
        self.reply(404, {"error": "یافت نشد"})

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
