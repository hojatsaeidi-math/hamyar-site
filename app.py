import os, shutil, json, secrets, hashlib, hmac, time, threading
from urllib.parse import parse_qs
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

FILES = {"/": ("index.html", "text/html; charset=utf-8"),
         "/index.html": ("index.html", "text/html; charset=utf-8"),
         "/teacher": ("teacher.html", "text/html; charset=utf-8"),
         "/student": ("student.html", "text/html; charset=utf-8"),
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

def num(v):
    t = "".join(str(int(c)) for c in str(v or "") if c.isdecimal())
    return int(t or 0)

def price(d, kind, ref):
    c = d["common"]
    if kind == "appt": return num((c.get("cfg") or {}).get("fee"))
    items = c.get("quizzes" if kind == "quiz" else "classes", [])
    for i, x in enumerate(items):
        if str(x.get("id", x.get("title"))) == str(ref): return num(x.get("price"))
    return 0

def view(d, sid, data):
    out = {**d["common"], **data}
    paid = d.get("paid", [])
    def has(kind, ref): return any(p["sid"] == sid and p["kind"] == kind and p["ref"] == str(ref) for p in paid)
    out["quizzes"] = [{**q, "q": [], "link": "", "locked": num(q.get("price"))} if num(q.get("price")) and not has("quiz", q["id"]) else q for q in out.get("quizzes", [])]
    out["classes"] = [{**c, "u": "", "locked": num(c.get("price"))} if num(c.get("price")) and not has("class", c.get("id", c["title"])) else c for c in out.get("classes", [])]
    out["fee"] = price(d, "appt", "0")
    out["apptCredit"] = sum(p["sid"] == sid and p["kind"] == "appt" and not p.get("used") for p in paid)
    return out

class Site(BaseHTTPRequestHandler):
    def reply(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def gateway(self, token):
        with LOCK: o = load().get("orders", {}).get(token)
        if not o or os.environ.get("PAY_TEST") != "1": return self.send_error(404)
        body = f"""<!doctype html><html dir=rtl lang=fa><meta charset=utf-8><meta name=viewport content="width=device-width"><body style="font-family:Tahoma;text-align:center;padding:40px">
<h2>درگاه آزمایشی</h2><p>پولی جابه‌جا نمی‌شود.</p><h3>{o["amount"]:,} تومان</h3><form method=post action=/pay><input type=hidden name=token value="{token}">
<button name=r value=ok style="padding:12px 24px">پرداخت موفق</button> <button name=r value=no style="padding:12px 24px">انصراف</button></form>""".encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(body)

    def settle(self, form):
        if os.environ.get("PAY_TEST") != "1": return self.send_error(404)
        with LOCK:
            d = load()
            o = d.get("orders", {}).pop(form.get("token", [""])[0], None)
            if o and form.get("r") == ["ok"]:
                d.setdefault("paid", []).append(o)
                save(d)
        self.send_response(303)
        self.send_header("Location", "/student")
        self.end_headers()

    def do_POST(self):
        try:
            size = int(self.headers.get("Content-Length", 0))
            if size > 30_000_000: return self.reply(413, {"error": "حجم زیاد است"})
            if self.path == "/pay": return self.settle(parse_qs(self.rfile.read(size).decode()))
            q = json.loads(self.rfile.read(size))
            with LOCK: self.api(q)
        except (ValueError, KeyError, TypeError, AttributeError):
            self.reply(400, {"error": "درخواست نادرست"})

    def api(self, q):
        d = load()
        if self.path in ("/api/sync", "/api/state"):
            key = os.environ.get("TEACHER_KEY", "")
            if len(key) < 8 or not hmac.compare_digest(key.encode(), str(q["key"]).encode()):
                time.sleep(1)
                return self.reply(403, {"error": "کلید استاد نادرست است یا در سرور تنظیم نشده"})
            if self.path == "/api/state":
                p = os.path.join(BASE, "teacher.json")
                if "state" in q:
                    with open(p, "w", encoding="utf-8") as f: json.dump(q["state"], f, ensure_ascii=False)
                    return self.reply(200, {"ok": True})
                if not os.path.isfile(p): return self.reply(404, {"error": "هنوز چیزی روی سرور ذخیره نشده"})
                with open(p, encoding="utf-8") as f: return self.reply(200, {"state": json.load(f)})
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
            return self.reply(200, view(d, sid, u["data"]))
        if self.path == "/api/password":
            if len(str(q["new"])) < 6: return self.reply(400, {"error": "رمز جدید حداقل ۶ نویسه باشد"})
            u["salt"] = os.urandom(16).hex()
            u["hash"] = digest(str(q["new"]), u["salt"])
            u["own"] = True
            save(d)
            return self.reply(200, {"ok": True})
        if self.path == "/api/order":
            if os.environ.get("PAY_TEST") != "1": return self.reply(503, {"error": "درگاه پرداخت هنوز فعال نشده"})
            kind, ref = str(q["kind"]), str(q["ref"])
            amount = price(d, kind, ref)
            if not amount: return self.reply(400, {"error": "مبلغی تعریف نشده"})
            token = secrets.token_urlsafe(16)
            d.setdefault("orders", {})[token] = {"sid": sid, "kind": kind, "ref": ref, "amount": amount}
            save(d)
            return self.reply(200, {"url": "/pay?token=" + token})
        if self.path == "/api/send":
            item = {**q["item"], "sid": sid, "type": q["type"], "id": f"{time.time():.3f}"}
            if q["type"] == "appt" and sum(x["type"] == "appt" and x["slot"] == item["slot"] for x in d["inbox"]) >= 2:
                return self.reply(409, {"error": "ظرفیت این نوبت تکمیل است"})
            if q["type"] == "appt" and price(d, "appt", "0"):
                credit = next((p for p in d.get("paid", []) if p["sid"] == sid and p["kind"] == "appt" and not p.get("used")), None)
                if not credit: return self.reply(402, {"error": "ابتدا هزینه نوبت باید پرداخت شود"})
                credit["used"] = True
            if q["type"] == "quiz":
                x = next((x for x in d["common"].get("quizzes", []) if str(x["id"]) == str(item.get("quiz"))), {})
                if num(x.get("price")) and not any(p["sid"] == sid and p["kind"] == "quiz" and p["ref"] == str(item.get("quiz")) for p in d.get("paid", [])):
                    return self.reply(402, {"error": "هزینه آزمون پرداخت نشده"})
            d["inbox"].append(item)
            save(d)
            return self.reply(200, {"ok": True})
        self.reply(404, {"error": "یافت نشد"})

    def do_GET(self):
        if self.path.startswith("/pay?"): return self.gateway(self.path.split("token=")[-1])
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
