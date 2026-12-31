"""One process: the shop, the control room and the engine.   python3 engine/server.py [--demo] [--port 8080] [--data DIR]"""
import argparse, base64, functools, gzip, hashlib, hmac, json, mimetypes, os, re, secrets, sys, threading, time, traceback, urllib.parse
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import agents, connect, core as core_mod
from core import DEFAULTS, POLICY, ROOT, SECRETS, Core, Refused, Unsure

DAY = 86400
CHOICES = {"payments": ["off", "payplus", "links"], "supplier": ["manual", "cj"], "mail": ["off", "imap"], "ads": ["off", "meta"], "social": ["off", "uploadpost"],
           "receipts": ["off", "payplus_docs", "morning", "manual"],
           "brain": ["none", "anthropic", "openai", "claude_cli"]}
NEEDS = {"payplus": ["PAYPLUS_API_KEY", "PAYPLUS_SECRET_KEY", "PAYPLUS_PAGE_UID"], "payplus_docs": ["PAYPLUS_API_KEY", "PAYPLUS_SECRET_KEY"], "morning": ["MORNING_CLIENT_ID", "MORNING_CLIENT_SECRET"], "cj": ["CJ_API_KEY"], "imap": ["MAIL_USER", "MAIL_PASSWORD"], "meta": ["META_TOKEN", "META_AD_ACCOUNT", "META_PAGE_ID"],
         "uploadpost": ["UPLOAD_POST_API_KEY", "UPLOAD_POST_USER"], "anthropic": ["ANTHROPIC_API_KEY"], "openai": ["OPENAI_API_KEY"], "telegram": ["TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"]}

TYPES = {".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml", ".woff2": "font/woff2", ".glb": "model/gltf-binary"}  # not left to the machine's registry
squeeze = functools.lru_cache(24)(lambda body: gzip.compress(body, 6, mtime=0))


class App:
    def __init__(self, data, demo, password=None):
        self.c = Core(data, demo)
        self.e = agents.Engine(self.c)
        self.sim, self.wake, self.hits, self.hit_lock = None, threading.Event(), {}, threading.Lock()
        self.speed = 1
        if demo:
            import demo as d
            self.sim = d.Sim(self.e)
            if not self.c.get("demo_start"):
                print("מכין הדמיה של כמה שבועות, כמה שניות...", flush=True)
                self.sim.fill(75)
        url = os.environ.get("PUBLIC_URL", "")
        if url and url != self.c.get("public_url"):
            self.c.set("public_url", url)
        self.pw = password or os.environ.get("DASH_PASSWORD") or self.saved_password()

    def saved_password(self):
        p = os.path.join(self.c.dir, "password.txt")
        if not os.path.exists(p):
            with os.fdopen(os.open(p, os.O_WRONLY | os.O_CREAT, 0o600), "w") as f:
                f.write(secrets.token_urlsafe(12))
        with open(p) as f:
            return f.read().strip()

    def loop(self):
        while True:
            try:
                if self.sim and self.speed:
                    for _ in range(self.speed):
                        self.sim.hour()
                        self.e.tick()
                else:
                    self.e.tick()
            except Exception:
                traceback.print_exc()
            self.wake.wait(3)
            self.wake.clear()

    def limited(self, key, n, per):
        with self.hit_lock:
            now = time.time()
            if len(self.hits) > 20000:
                self.hits.clear()
            old = [t for t in self.hits.get(key, []) if now - t < per]
            self.hits[key] = old + [now]
            return len(old) >= n

    # session
    def token(self):
        exp = str(int(time.time()) + 7 * DAY)
        return exp + "." + self.sign(exp)

    def sign(self, s):
        return hmac.new((self.c.session_key() + self.pw).encode(), s.encode(), hashlib.sha256).hexdigest()

    def valid(self, tok):
        exp, _, sig = (tok or "").partition(".")
        return exp.isdigit() and int(exp) > time.time() and hmac.compare_digest(sig, self.sign(exp))

    def invite(self, tok):
        """A one-time sign-in link made by engine/setup.py on this machine."""
        p = os.path.join(self.c.dir, "invite.json")
        try:
            with open(p) as f:
                v = json.load(f)
        except (OSError, ValueError):
            v = {"hash": "", "until": 0}
        if v["until"] < time.time() or not hmac.compare_digest(v["hash"], hashlib.sha256(str(tok).encode()).hexdigest()):
            raise Refused("הקישור כבר נוצל או פג. אפשר לבקש קישור חדש או להיכנס עם הסיסמה")
        os.remove(p)

    def steps(self):
        """The opening checklist, shared by the control room and the /setup-ecom command."""
        c, con, seen = self.c, self.c.get("connectors"), self.c.get("confirmed")
        b = c.config()["business"]
        rows = [("business", all(v for v in b.values()), 1), ("limits", "limits" in seen, 1), ("brain", con["brain"] not in ("none", "off"), 1), ("supplier", con["supplier"] == "cj", 0),
                ("market", "market" in seen, 0), ("payments", con["payments"] != "off", 1), ("receipts", con["receipts"] != "off", 1), ("address", c.get("public_url").startswith("https://"), 1), ("mail", con["mail"] != "off", 0),
                ("phone", bool(c.secret("TELEGRAM_CHAT_ID")), 0), ("store", bool(c.product()), 1), ("test", bool(c.one("select 1 from ledger where kind='sale'")), 1),
                ("ads", con["ads"] != "off", 0), ("social", con["social"] != "off", 0)]
        return [{"id": i, "done": bool(d), "must": bool(m)} for i, d, m in rows]

    # everything the control room shows
    def state(self):
        c, now = self.c, self.c.now()
        p, cfg, lim = c.product(), c.config(), c.get("limits")

        def period(a, b):
            r = {x["kind"]: x["s"] for x in c.q("select kind, sum(amount) s from ledger where ts>? and ts<=? group by kind", now - a * DAY, now - b * DAY)}
            v = c.val("select count(distinct visitor) from events where type='view' and ts>? and ts<=?", now - a * DAY, now - b * DAY)
            n = c.val("select count(*) from orders where paid_at>? and paid_at<=?", now - a * DAY, now - b * DAY)
            return {"sales": r.get("sale", 0), "ads": -r.get("ads", 0), "refunds": -r.get("refund", 0), "goods": -r.get("supplier", 0), "profit": sum(r.values()), "visitors": v, "orders": n}
        days = {c.day(now - i * DAY): {"sales": 0, "profit": 0} for i in range(29, -1, -1)}
        for r in c.q("select ts, kind, amount from ledger where ts>?", now - 30 * DAY):
            d = days.get(c.day(r["ts"]))
            if d:
                d["profit"] += r["amount"]
                d["sales"] += r["amount"] if r["kind"] == "sale" else 0
        acts = c.q("select * from actions where status in('pending','failed','unsure') order by status='pending', id desc limit 60") + c.q("select * from actions where status not in('pending','failed','unsure') and kind not in('reply') order by id desc limit 40")
        for a in acts:
            pl = json.loads(a.pop("payload"))
            a["inputs"], a["label"] = json.loads(a["inputs"]), POLICY.get(a["kind"], (a["kind"],))[0]
            a["image"], a["text"] = pl.get("image"), pl.get("text") if a["kind"] in ("ad_launch", "social_post") else None
            a.pop("dedupe")
        ads = c.q("select * from ads order by status='live' desc, id desc limit 30")
        for a in ads:
            a.pop("ext")
            a["orders"], a["rev"] = self.e.ad_result(a)
        vs = c.q("select * from variants where product=? order by id desc limit 12", p["id"]) if p else []
        for v in vs:
            v["views"], v["sold"] = self.e.variant_stats(v)
        return {"demo": c.demo, "speed": self.speed, "now": now, "running": c.get("running"), "store": cfg["store"]["name"], "product": p and {k: p.get(k) for k in ("id", "name", "options", "supplier", "facts_verified", "images", "creatives", "stage")} | {"has_model": bool(p.get("model") or p.get("model_file"))}, "looks": agents.THEMES, "look": (cfg.get("theme") or {}).get("look"),
                "week": period(7, 0), "prev": period(14, 7), "cash": c.cash(), "days": [{"day": k, **{a: round(b) for a, b in v.items()}} for k, v in days.items()],
                "actions": acts, "log": self.logs({}), "orders": c.q("select * from orders where status!='abandoned' order by ts desc limit 80"),
                "messages": c.q("select * from messages order by id desc limit 40"), "ads": ads, "posts": c.q("select * from posts order by id desc limit 12"), "variants": vs,
                "products": c.q("select id,name,status,score,why,since from products order by since desc"),
                "signals": self.signals(), "jobs": [{**(c.one("select * from jobs where name=?", n) or {"name": n, "last": 0, "ok": 1, "msg": ""}), "every": e} for n, e, _ in self.e.jobs],
                "connectors": c.get("connectors"), "choices": CHOICES, "needs": NEEDS, "secrets": {s: bool(c.secret(s)) for s in SECRETS}, "blockers": self.e.blockers(),
                "policy": c.get("policy"), "labels": {k: v[0] for k, v in POLICY.items()}, "locked": sorted(core_mod.ALWAYS_ASK), "limits": lim, "market": c.get("market"), "business": cfg["business"],
                "url": c.get("public_url"), "steps": [] if c.demo else self.steps(), "ai_model": c.get("ai_model") or "", "ai_base": c.get("ai_base") or "", "bot": bool(c.get("bot_hash")), "agents": sorted({x["agent"] for x in c.q("select distinct agent from log")})}

    def signals(self):
        out = [x for x in self.e.candidates(None)[:8]]
        return [{"name": x["name"], "usd": x["usd"], "why": x["why"]} for x in out]

    def logs(self, f):
        sql, a = "select * from log where 1=1", []
        for k in ("agent", "level"):
            if f.get(k):
                sql += " and %s=?" % k
                a.append(f[k])
        if f.get("q"):
            sql += " and msg like ?"
            a.append("%" + f["q"] + "%")
        if str(f.get("before", "")).isdigit():
            sql += " and id<?"
            a.append(int(f["before"]))
        return self.c.q(sql + " order by id desc limit 120", *a)

    # what the owner can do
    def op(self, name, b):
        c, e = self.c, self.e
        if name == "decide":
            c.decide(int(b["id"]), bool(b["yes"]), "owner", b.get("data"))
        elif name == "resolve":
            c.resolve(int(b["id"]), b["what"], b.get("data"))
        elif name == "stop":
            bad = e.stop_all()
            return {"msg": "המערכת נעצרה וכל המודעות כובו" if not bad else "המערכת נעצרה, אבל %d מודעות לא כובו. לבדוק ביומן" % bad}
        elif name == "start":
            c.set("running", True)
            c.log("owner", "info", "המערכת הופעלה")
        elif name == "job":
            if b["name"] not in [n for n, _, _ in e.jobs]:
                raise Refused("אין עבודה כזאת")
            c.x("update jobs set last=0 where name=?", b["name"])
            return {"msg": "ירוץ תוך כמה שניות"}
        elif name == "policy":
            pol, k = c.get("policy"), b["kind"]
            if k not in POLICY or k in core_mod.ALWAYS_ASK or b["mode"] not in ("ask", "auto"):
                raise Refused("הפעולה הזאת תמיד מחכה לאישור")
            pol[k] = {"mode": b["mode"], "max": max(0, float(b.get("max") or 0))}
            c.set("policy", pol)
            c.log("owner", "info", "כלל עודכן: %s, %s" % (POLICY[k][0], "אוטומטי עד %.0f ₪" % pol[k]["max"] if b["mode"] == "auto" else "רק באישור"))
        elif name == "limits":
            lim = c.get("limits")
            for k, v in b["values"].items():
                if k in DEFAULTS["limits"]:
                    lim[k] = max(0, float(v)) if k in ("target_roas",) else int(max(0, float(v)))
            c.set("limits", lim)
            self.confirm("limits")
            c.log("owner", "info", "הגבולות עודכנו")
        elif name == "market":
            m = c.get("market")
            if "niche" in b:
                m["niche"] = str(b["niche"])[:60]
            if "keywords" in b:
                m["keywords"] = [w.strip()[:40] for w in str(b["keywords"]).split(",") if w.strip()][:12]
            if "watch" in b:
                m["watch"] = [u.strip().rstrip("/") for u in str(b["watch"]).split(",") if re.fullmatch(r"https://[\w.-]+\.[a-z]{2,}/?", u.strip())][:10]
            c.set("market", m)
            self.confirm("market")
        elif name == "secret":
            c.set_secret(b["name"], str(b.get("value", ""))[:4000])
            c.log("owner", "info", "מפתח עודכן: " + b["name"])
        elif name == "connect":
            what, kind = b["what"], b["kind"]
            if c.demo:
                raise Refused("בהדמיה החיבורים מדומים. מחברים במערכת האמיתית")
            if kind not in CHOICES.get(what, []):
                raise Refused("חיבור לא מוכר")
            for k in ("ai_model", "ai_base"):
                if k in b:
                    c.set(k, str(b[k]).strip()[:200])
            old = c.get("connectors")
            c.set("connectors", {**old, what: kind})
            try:
                msg = self.ping(what, kind)
            except Exception as x:
                c.set("connectors", old)
                raise Refused("לא התחבר: %s" % x)
            c.log("owner", "info", "חיבור עודכן: %s, %s" % (what, kind))
            return {"msg": msg}
        elif name == "store":
            cfg = c.config()
            for k in cfg["business"]:
                if k in b.get("business", {}):
                    cfg["business"][k] = str(b["business"][k]).strip()[:120]
            if cfg["business"]["vat_status"] not in ("patur", "murshe"):
                cfg["business"]["vat_status"] = "patur"
            url = str(b.get("url", c.get("public_url"))).strip().rstrip("/")
            if url and not re.fullmatch(r"https?://[\w.:-]+", url):
                raise Refused("כתובת האתר צריכה להתחיל ב-https://")
            c.set("public_url", url)
            c.save_store("config.json", cfg)
            p = c.product()
            if p:
                for o in p["options"]:
                    if o["id"] in b.get("links", {}):
                        o["payment_link"] = str(b["links"][o["id"]]).strip()
                if "cj_vid" in b:
                    p["supplier"]["cj_vid"] = str(b["cj_vid"]).strip()[:60]
                c.save_store("product.json", p)
                e.rebuild()
            c.log("owner", "info", "פרטי העסק והחנות עודכנו")
        elif name == "telegram":  # the owner wrote something to the bot; find who that is
            t = c.secret("TELEGRAM_BOT_TOKEN", True)
            got = [u["message"]["chat"] for u in core_mod.http("GET", "https://api.telegram.org/bot%s/getUpdates" % t, timeout=20)["result"] if u.get("message", {}).get("chat", {}).get("type") == "private"]
            if not got:
                raise Refused("לא מצאתי הודעה. צריך לשלוח לבוט הודעה כלשהי בטלגרם, ואז ללחוץ שוב")
            if len({x["id"] for x in got}) > 1:
                raise Refused("כמה אנשים כתבו לבוט הזה. צריך ליצור בוט חדש ולכתוב לו רק מהטלפון שלך")
            c.set_secret("TELEGRAM_CHAT_ID", str(got[-1]["id"]))
            connect.telegram(c)("מחובר. מכאן יגיעו בקשות לאישור.")
            return {"msg": "נשלחה אליך הודעת בדיקה"}
        elif name == "product":  # the owner found a product; the model writes the page
            if c.get("connectors")["brain"] == "none":
                raise Refused("כדי לכתוב דף מוצר צריך לחבר מודל AI")
            if not re.fullmatch(r"https://\S{5,300}", str(b.get("url", ""))) or not 0 < float(b.get("usd") or 0) < 200 or not b.get("name"):
                raise Refused("צריך שם, קישור לספק ומחיר בדולרים")
            pid = "m" + hashlib.sha1(b["url"].encode()).hexdigest()[:10]
            s = {"id": pid, "url": b["url"], "cj_vid": str(b.get("cj_vid", "")).strip(), "cj_logistic": "", "unit_usd": float(b["usd"]), "ship_usd_est": float(b.get("ship") or 0), "free_ship_over_usd": 1e9}
            new = e.write_up(pid, str(b["name"])[:120], str(b.get("details", ""))[:600], s, [], "המוצר נבחר על ידך")
            if not new:
                raise Refused("המודל לא הפיק דף תקין. לנסות שוב, או להוסיף פרטים על המוצר")
            e.offer(new)
            return {"msg": "הדף נכתב ומחכה לאישור שלך"}
        elif name == "look":  # how the site looks: a palette, and what stands on its stage
            p, cfg = c.product(), c.config()
            if not p or b.get("look") not in agents.THEMES or b.get("stage") not in ("model", "photos", "off"):
                raise Refused("צריך חנות פעילה, ערכת עיצוב מהרשימה ומה להציג")
            cfg["theme"], p["stage"] = {"look": b["look"]}, b["stage"]
            c.save_store("config.json", cfg)
            c.save_store("product.json", p)
            e.rebuild()
            c.log("owner", "info", "עיצוב האתר עודכן")
        elif name == "image":
            p, raw = c.product(), base64.b64decode(b["data"], validate=True)
            if p and raw[:4] == b"glTF" and len(raw) <= 8_000_000:
                fn = "%s-%s.glb" % (re.sub(r"[^\w-]", "", p["id"]), hashlib.sha1(raw).hexdigest()[:8])
                os.makedirs(os.path.join(c.dir, "creatives"), exist_ok=True)
                with open(os.path.join(c.dir, "creatives", fn), "wb") as f:
                    f.write(raw)
                p["model_file"], p["stage"] = "/creative/" + fn, "model"
                c.save_store("product.json", p)
                e.rebuild()
                c.log("owner", "info", "מודל תלת־ממד חדש נוסף לאתר")
                return {"msg": "המודל באתר. כדאי לפתוח את האתר ולבדוק איך הוא נראה"}
            ext = ".jpg" if raw[:3] == b"\xff\xd8\xff" else ".png" if raw[:4] == b"\x89PNG" else None
            if not p or not ext or len(raw) > 8_000_000:
                raise Refused("צריך תמונת JPG או PNG, או מודל GLB, עד 8 מגה, ומוצר פעיל")
            fn = "%s-%s%s" % (re.sub(r"[^\w-]", "", p["id"]), hashlib.sha1(raw).hexdigest()[:8], ext)
            os.makedirs(os.path.join(c.dir, "creatives"), exist_ok=True)
            with open(os.path.join(c.dir, "creatives", fn), "wb") as f:
                f.write(raw)
            p["creatives"] = [fn] + [x for x in p.get("creatives") or [] if x != fn]
            p["images"] = {k: "/creative/" + p["creatives"][i % len(p["creatives"])] for i, k in enumerate(("hero", "layers", "cat"))}
            c.save_store("product.json", p)
            e.rebuild()
            c.log("owner", "info", "תמונה חדשה נוספה למוצר")
        elif name == "refund":
            o = e.order(b["order"])
            left = round(o["total"] - o["refunded"], 2)
            if not o["paid_at"] or left <= 0:
                raise Refused("אין מה להחזיר בהזמנה הזאת")
            if e.refund_open(o["id"]) and c.one("select 1 from actions where dedupe=? and status in('pending','approved','running','unsure')", "refund:" + o["id"]):
                raise Refused("כבר יש בקשת החזר פתוחה להזמנה")
            c.propose("refund", "החזר ל%s על הזמנה %s" % (o["name"], o["id"]), "נפתח על ידך מתוך רשימת ההזמנות", {"order": o["id"], "amount": left}, left, "refund:%s:%d" % (o["id"], int(c.now())), "owner",
                      [{"key": "amount", "label": "סכום ההחזר", "type": "number", "value": left, "required": True}], force_ask=True)
            return {"msg": "הבקשה מחכה באישורים"}
        elif name == "delivered":
            e.delivered(b["order"])
        elif name == "speed" and self.sim:
            self.speed = max(0, min(12, int(b["n"])))
        elif name == "bot_token":
            t = secrets.token_urlsafe(24)
            c.set("bot_hash", hashlib.sha256(t.encode()).hexdigest())
            return {"token": t}
        else:
            raise Refused("פעולה לא מוכרת")
        return {"msg": "עודכן"}

    def confirm(self, step):
        self.c.set("confirmed", sorted(set(self.c.get("confirmed")) | {step}))

    def ping(self, what, kind):
        if kind in ("off", "none"):
            return "כבוי"
        if what == "brain":
            import brain
            r = brain.ask(self.c, "החזר את המילה תקין.", {}, {"word": "המילה"})
            if not r:
                last = self.c.one("select msg from log where agent='brain' order by id desc limit 1")
                raise Refused(last["msg"][:260] if last else "המודל לא ענה")
            return "המודל עונה"
        if what == "receipts" and kind == "manual":
            return "על כל מכירה תופיע ביומן תזכורת להפיק קבלה"
        return connect.get(self.c, what).ping()

    def bot(self, b):
        """An outside bot may suggest text. It can never approve, and every suggestion waits for the owner."""
        kind, p = b.get("kind"), self.c.product()
        import brain
        text, name = brain.clean(b.get("text"), 400), brain.clean(b.get("name") or "הצעה מבוט", 60)
        if kind not in ("ad_launch", "social_post", "site_copy") or not text or not name or not p:
            raise Refused("kind: ad_launch, social_post או site_copy; text עד 400 תווים, בלי קישורים ובלי טענות אסורות")
        if kind != "site_copy" and not p.get("creatives"):
            raise Refused("אין תמונות למוצר")
        lim = self.c.get("limits")
        load = {"site_copy": {"headline": name, "subhead": text, "product": p["id"]}, "social_post": {"text": text, "image": (p.get("creatives") or [""])[0], "product": p["id"]},
                "ad_launch": {"name": name, "text": text, "image": (p.get("creatives") or [""])[0], "budget": lim["ad_start"], "product": p["id"]}}[kind]
        aid = self.c.propose(kind, "%s, הצעה מבוט: %s" % (POLICY[kind][0], name), text, load, lim["ad_start"] if kind == "ad_launch" else 0, None, "bot", force_ask=True)
        return {"id": aid, "status": "pending"}


class LoginNeeded(Refused):
    pass


class Web(BaseHTTPRequestHandler):
    app, server_version, sys_version = None, "shop", ""
    protocol_version = "HTTP/1.1"
    timeout = 30

    def log_message(self, *a):
        pass

    def ip(self):
        f = self.headers.get("X-Forwarded-For")
        return f.split(",")[-1].strip() if f and (os.environ.get("TRUST_PROXY") or self.client_address[0] == "127.0.0.1") else self.client_address[0]

    def cookie(self, k):
        try:
            c = SimpleCookie(self.headers.get("Cookie", ""))
        except Exception:
            return ""
        return c[k].value if k in c else ""

    def out(self, code, body, ctype="application/json; charset=utf-8", head=()):
        if not isinstance(body, (bytes, str)):
            body = json.dumps(body, ensure_ascii=False)
        body = body.encode() if isinstance(body, str) else body
        head = list(head)
        if len(body) > 1400 and not self.path.startswith("/admin") and re.match(r"text/|application/json|image/svg", ctype) and "gzip" in self.headers.get("Accept-Encoding", ""):
            body = squeeze(body)
            head += [("Content-Encoding", "gzip"), ("Vary", "Accept-Encoding")]
        self.send_response(code)
        for k, v in [("Content-Type", ctype), ("Content-Length", str(len(body))), ("X-Content-Type-Options", "nosniff"), ("X-Frame-Options", "DENY"), ("Referrer-Policy", "same-origin")] + head:
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def file(self, base, name, cache="public, max-age=300"):
        p = os.path.realpath(os.path.join(base, name))
        if not p.startswith(os.path.realpath(base) + os.sep) or not os.path.isfile(p):
            return self.out(404, "לא נמצא", "text/plain; charset=utf-8")
        with open(p, "rb") as f:
            t = TYPES.get(os.path.splitext(p)[1]) or mimetypes.guess_type(p)[0] or "application/octet-stream"
            self.out(200, f.read(), t + ("; charset=utf-8" if t.startswith("text/") else ""), [("Cache-Control", cache)])

    def safe(self, fn):
        try:
            fn()
        except LoginNeeded as e:
            self.close_connection = True
            self.out(401, {"error": str(e)})
        except (Refused, Unsure) as e:
            self.out(400, {"error": str(e)})
        except (KeyError, ValueError, TypeError, AttributeError) as e:
            self.out(400, {"error": "בקשה לא תקינה: %s" % type(e).__name__})
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass
        except Exception:
            traceback.print_exc()
            self.out(500, {"error": "שגיאה בשרת"})

    def do_GET(self):
        self.safe(self.get)

    do_HEAD = do_GET

    def do_POST(self):
        self.safe(self.post)

    def get(self):
        a, u = self.app, urllib.parse.urlparse(self.path)
        q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
        path = u.path
        if path in ("/", "/index.html"):
            if not a.c.product():
                return self.out(200, SOON, "text/html; charset=utf-8", [("Cache-Control", "no-store")])
            vid = self.cookie("v")
            head = [("Cache-Control", "no-store")]
            if not re.fullmatch(r"[0-9a-f]{32}", vid):
                vid = secrets.token_hex(16)
                head.append(("Set-Cookie", "v=%s; Path=/; Max-Age=7776000; HttpOnly; SameSite=Lax" % vid))
            if re.fullmatch(r"\d{1,9}", q.get("ad", "")) and not a.limited("ad:" + self.ip(), 30, 600):
                a.e.event(vid, "click", q["ad"])
            self.out(200, a.e.page(vid)[0], "text/html; charset=utf-8", head)
        elif path in ("/admin", "/admin/"):
            with open(os.path.join(ROOT, "engine", "ui.html"), encoding="utf-8") as f:
                self.out(200, f.read(), "text/html; charset=utf-8", [("Cache-Control", "no-store"), ("Content-Security-Policy",
                         "default-src 'self'; img-src 'self' data:; style-src 'unsafe-inline'; script-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")])
        elif path == "/admin/api/state":
            self.need_login()
            self.out(200, a.state(), head=[("Cache-Control", "no-store")])
        elif path == "/admin/api/log":
            self.need_login()
            self.out(200, a.logs(q), head=[("Cache-Control", "no-store")])
        elif path == "/api/bot":
            self.need_bot()
            s = a.state()
            self.out(200, {k: s[k] for k in ("store", "running", "week", "prev", "cash", "blockers", "products", "signals")} | {"waiting": [{"id": x["id"], "kind": x["kind"], "amount": x["amount"]} for x in s["actions"] if x["status"] == "pending"]})
        elif path == "/demo-pay" and a.sim:
            o = a.e.order(q.get("o", ""))
            self.out(200, PAY % (o["total"], o["id"], o["id"]), "text/html; charset=utf-8")
        elif path == "/health":
            self.out(200, {"ok": True})
        elif path.startswith("/creative/"):
            n = os.path.basename(path)
            self.file(os.path.dirname(a.c.image(n)), n)
        else:
            self.file(a.e.site, urllib.parse.unquote(path.lstrip("/")), *(["public, max-age=31536000, immutable"] if "v" in q else []))

    def body(self, cap=100_000):
        n = int(self.headers.get("Content-Length") or 0)
        if not 0 <= n <= cap:
            self.close_connection = True
            raise Refused("הבקשה גדולה מדי")
        return self.rfile.read(n)

    def data(self, cap=100_000):
        raw = self.body(cap)
        if "application/json" not in (self.headers.get("Content-Type") or ""):
            raise Refused("צריך JSON")
        b = json.loads(raw or b"{}")
        if not isinstance(b, dict):
            raise ValueError
        return b

    def sign_in(self):
        sec = "; Secure" if self.headers.get("X-Forwarded-Proto") == "https" else ""
        self.out(200, {"ok": True}, head=[("Set-Cookie", "s=%s; Path=/admin; Max-Age=604800; HttpOnly; SameSite=Strict%s" % (self.app.token(), sec))])

    def need_login(self):
        if not self.app.valid(self.cookie("s")):
            raise LoginNeeded("צריך להתחבר")

    def need_bot(self):
        h, tok = self.app.c.get("bot_hash"), (self.headers.get("Authorization") or "").removeprefix("Bearer ")
        if self.app.limited("bot:" + self.ip(), 60, 60) or not h or not hmac.compare_digest(h, hashlib.sha256(tok.encode()).hexdigest()):
            raise Refused("אין הרשאה")

    def post(self):
        a, path = self.app, urllib.parse.urlparse(self.path).path
        if path == "/api/event":
            b, vid = self.data(2000), self.cookie("v")
            if re.fullmatch(r"[0-9a-f]{32}", vid) and b.get("type") in ("view", "begin") and a.c.product() and not a.limited("ev:" + self.ip(), 60, 600):
                a.e.event(vid, b["type"], variant=a.e.page(vid)[1])
            self.out(200, {})
        elif path == "/api/checkout":
            b = self.data(5000)
            if a.limited("co:" + self.ip(), 12, 3600):
                raise Refused("יותר מדי ניסיונות. לא בוצע חיוב, אפשר לנסות שוב מאוחר יותר.")
            self.out(200, a.e.checkout(b, self.cookie("v")))
        elif path == "/hook/payplus":
            raw = self.body()
            if a.c.get("connectors")["payments"] != "payplus":
                raise Refused("לא פעיל")
            t = connect.PayPlus(a.c).verify(raw, self.headers)
            if t:
                a.e.mark_paid(t["order"], t["amount"], t["currency"], t["txn"], t["page"])
                a.wake.set()
            self.out(200, {"ok": True})
        elif path == "/demo-pay" and a.sim:
            o = a.e.order(self.data()["o"])
            a.e.mark_paid(o["id"], o["total"], "ILS", "demo-txn-" + o["id"])
            self.out(200, {"url": "/thanks.html"})
        elif path == "/api/bot":
            self.need_bot()
            self.out(200, a.bot(self.data()))
        elif path == "/admin/api/login":
            b = self.data(2000)
            if a.limited("login:" + self.ip(), 8, 900):
                raise Refused("יותר מדי ניסיונות. לנסות שוב בעוד רבע שעה")
            if not hmac.compare_digest(str(b.get("password", "")).encode(), a.pw.encode()):
                a.c.log("system", "warn", "ניסיון כניסה שגוי ללוח הבקרה")
                raise Refused("הסיסמה לא נכונה")
            self.sign_in()
        elif path == "/admin/api/invite":
            if a.limited("login:" + self.ip(), 8, 900):
                raise Refused("יותר מדי ניסיונות. לנסות שוב בעוד רבע שעה")
            a.invite(self.data(2000).get("token"))
            self.sign_in()
        elif path.startswith("/admin/api/"):
            self.need_login()
            b = self.data(12_000_000 if path.endswith("/image") else 100_000)  # JSON plus a SameSite=Strict cookie: other sites can not send this
            r = a.op(path.rsplit("/", 1)[1], b)
            a.wake.set()
            self.out(200, r)
        else:
            self.body()
            self.out(404, {"error": "לא נמצא"})

    def handle_one_request(self):
        try:
            super().handle_one_request()
        except (ConnectionResetError, BrokenPipeError):
            self.close_connection = True


SOON = '<!DOCTYPE html><html lang="he" dir="rtl"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>בקרוב</title><body style="font:22px/1.6 Arial;display:grid;place-items:center;min-height:90vh"><p>החנות נפתחת בקרוב.</p>'
PAY = """<!DOCTYPE html><html lang="he" dir="rtl"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>תשלום לדוגמה</title><body style="font:20px/1.6 Arial;max-width:420px;margin:12vh auto;padding:16px">
<h1>תשלום לדוגמה</h1><p>%.0f ₪, הזמנה %s. זו הדמיה, אין כאן חיוב.</p><button style="font:inherit;padding:14px 24px" onclick="fetch('/demo-pay',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({o:'%s'})}).then(r=>r.json()).then(d=>location=d.url)">לשלם</button>"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--demo", action="store_true")
    ap.add_argument("--port", type=int, default=int(os.environ.get("PORT", 8080)))
    ap.add_argument("--host", default=os.environ.get("HOST", "127.0.0.1"))
    ap.add_argument("--data", default=os.environ.get("DATA_DIR"))
    x = ap.parse_args()
    app = Web.app = App(x.data or os.path.join(ROOT, "data", "demo" if x.demo else "live"), x.demo)
    threading.Thread(target=app.loop, daemon=True).start()
    srv = ThreadingHTTPServer((x.host, x.port), Web)
    srv.daemon_threads = True
    where = "http://127.0.0.1:%d" % x.port
    print("%s\nחנות:      %s\nלוח בקרה:  %s/admin\nסיסמה:     %s" % ("הדמיה" if x.demo else "מערכת אמיתית", where, where, "לפי DASH_PASSWORD" if os.environ.get("DASH_PASSWORD") else app.pw), flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
