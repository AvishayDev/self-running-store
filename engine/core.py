"""Core: storage, settings, secrets, log, ledger, and the action queue that every outside effect goes through."""
import contextlib, json, os, secrets as pysecrets, socket, sqlite3, threading, time, urllib.error, urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HERE_DEMO = os.path.join(ROOT, "engine", "demo", "lick.json")

SCHEMA = """
create table if not exists settings(key text primary key, value text);
create table if not exists log(id integer primary key, ts real, agent text, level text, msg text, ref text);
create table if not exists actions(id integer primary key, ts real, kind text, agent text, title text, reason text, amount real,
  payload text, inputs text, status text, dedupe text unique, decided_by text, decided_at real, expires real, result text, tries integer default 0);
create table if not exists orders(id text primary key, ts real, status text, product text, option text, units integer, total real, refunded real default 0,
  name text, phone text, email text, address text, city text, zip text, ad text, variant integer, pay_ref text, txn text, supplier_ref text, cost real,
  tracking text, carrier text, paid_at real, ordered_at real, shipped_at real, delivered_at real, note text);
create table if not exists ledger(id integer primary key, ts real, kind text, amount real, ref text, note text, unique(kind, ref));
create table if not exists events(id integer primary key, ts real, visitor text, type text, variant integer, ad text, product text);
create index if not exists ev on events(type, ts);
create table if not exists messages(id integer primary key, ts real, ext text unique, email text, subject text, body text, order_id text, intent text, reply text, status text);
create table if not exists ads(id integer primary key, ts real, product text, name text, text text, image text, budget real, status text, ext text,
  spend real default 0, clicks integer default 0, impressions integer default 0);
create table if not exists variants(id integer primary key, ts real, product text, headline text, subhead text, status text, note text);
create table if not exists posts(id integer primary key, ts real, product text, text text, image text, status text, ext text);
create table if not exists products(id text primary key, ts real, name text, status text, data text, score real, why text, since real);
create table if not exists signals(key text, day text, value real, name text, data text, primary key(key, day));
create table if not exists jobs(name text primary key, last real, ok integer, msg text);
"""

# What each kind of action may do alone. "ask" waits for the owner. "auto" runs alone while the amount is at most max.
POLICY = {
    "refund": ("החזר כספי ללקוח", "ask", 0), "supplier_order": ("הזמנה מהספק", "ask", 100),
    "ad_launch": ("פרסום מודעה חדשה", "ask", 0), "ad_budget": ("הגדלת תקציב מודעה", "ask", 0),
    "ad_pause": ("עצירת מודעה", "auto", 0), "price_change": ("שינוי מחיר", "ask", 0),
    "product_switch": ("החלפת מוצר", "ask", 0), "store_open": ("בניית חנות חדשה", "ask", 0),
    "confirm_payment": ("אישור קבלת תשלום", "ask", 0), "add_tracking": ("הזנת מספר מעקב", "ask", 0),
    "receipt": ("קבלה או חשבונית ללקוח", "auto", 0), "credit_note": ("חשבונית זיכוי ללקוח", "auto", 0),
    "reply": ("תשובה ללקוח, עובדות מההזמנה", "auto", 0), "reply_free": ("תשובה ללקוח, ניסוח חופשי", "ask", 0),
    "site_copy": ("ניסוח חדש באתר", "auto", 0), "social_post": ("פוסט ברשתות", "auto", 0),
}
ALWAYS_ASK = {"confirm_payment", "add_tracking", "product_switch", "store_open"}
# Repeating these can not do harm twice (the other side has an idempotency key, or the end state is the same).
SAFE_RETRY = {"ad_pause", "site_copy", "price_change"}

DEFAULTS = {
    "running": True, "policy": {k: {"mode": m, "max": x} for k, (_, m, x) in POLICY.items()},
    "connectors": {"payments": "off", "supplier": "manual", "mail": "off", "ads": "off", "social": "off", "receipts": "off", "brain": "none"},
    "limits": {"auto_daily": 300, "ads_daily": 60, "ad_start": 30, "cash_start": 0, "cash_reserve": 500, "payout_days": 30,
               "target_roas": 2.0, "active_ads": 2, "ai_calls_daily": 100, "cost_rise_pct": 15, "switch_min_days": 21},
    "market": {"niche": "", "watch": [], "keywords": [], "auto": []},
    "public_url": "", "confirmed": [],
}
SECRETS = ["PAYPLUS_API_KEY", "PAYPLUS_SECRET_KEY", "PAYPLUS_PAGE_UID", "MORNING_CLIENT_ID", "MORNING_CLIENT_SECRET", "CJ_API_KEY", "MAIL_USER", "MAIL_PASSWORD", "META_TOKEN", "META_AD_ACCOUNT",
           "META_PAGE_ID", "UPLOAD_POST_API_KEY", "UPLOAD_POST_USER", "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"]


class Refused(Exception):
    """It certainly did not happen. Safe to try again."""


class Unsure(Exception):
    """It may have happened (timeout, 5xx). Never repeated without a person looking."""


def http(method, url, body=None, headers=None, form=None, timeout=40, data=None):
    h = {"Accept": "application/json", "User-Agent": "shop-engine/1.0", **(headers or {})}
    if body is not None:
        data, h["Content-Type"] = json.dumps(body, ensure_ascii=False).encode(), "application/json"
    elif form is not None:
        h["Content-Type"] = form
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data, h, method=method), timeout=timeout) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:
        text = e.read()[:400].decode("utf-8", "replace")
        raise (Unsure if e.code >= 500 or e.code == 408 else Refused)("HTTP %s: %s" % (e.code, text))
    except urllib.error.URLError as e:
        never_sent = isinstance(e.reason, (ConnectionRefusedError, socket.gaierror))
        raise (Refused if never_sent else Unsure)("רשת: %s" % e.reason)
    except (TimeoutError, OSError) as e:
        raise Unsure("רשת: %s" % e)
    try:
        return json.loads(raw)
    except ValueError:
        raise Unsure("תשובה שאינה JSON: %r" % raw[:120])


class Core:
    def __init__(self, data, demo=False):
        self.dir, self.demo, self.lock, self.offset = data, demo, threading.RLock(), 0.0
        os.makedirs(data, exist_ok=True)
        os.chmod(data, 0o700)
        self.db = sqlite3.connect(os.path.join(data, "engine.db"), check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("pragma journal_mode=wal")
        self.db.executescript(SCHEMA)
        self.handlers, self.notifier, self.outbox = {}, None, []
        self.offset = self.get("clock_offset", 0.0) if demo else 0.0
        if demo:
            self.set("connectors", {k: "demo" for k in DEFAULTS["connectors"]} | {"brain": "none"})
        self.store = os.path.join(data, "store")
        if not os.path.exists(self.store):
            os.makedirs(self.store)
            with open(os.path.join(ROOT, "engine", "config.json"), encoding="utf-8") as f:
                cfg = json.load(f)
            self.save_store("config.json", cfg)
        for r in self.q("select id,title from actions where status='running'"):
            self.x("update actions set status='unsure', result='המערכת נעצרה באמצע הביצוע' where id=?", r["id"])
            self.log("system", "critical", "לא ברור אם הפעולה בוצעה: " + r["title"], "action:%s" % r["id"])

    # storage
    def now(self):
        return time.time() + self.offset

    def day(self, ts=None):
        return time.strftime("%Y-%m-%d", time.localtime(ts or self.now()))

    def x(self, sql, *a):
        with self.lock:
            return self.db.execute(sql, a)

    @contextlib.contextmanager
    def tx(self):
        """All or nothing, for steps that belong together (order status and ledger)."""
        with self.lock:
            if self.db.in_transaction:
                yield
                return
            self.db.execute("begin immediate")
            try:
                yield
                self.db.execute("commit")
            except BaseException:
                self.db.execute("rollback")
                raise

    def once(self, key, days=36500):
        """True the first time in this many days."""
        with self.lock:
            if self.now() - self.get("once:" + key, 0) < days * 86400:
                return False
            self.set("once:" + key, self.now())
            return True

    def image(self, name):
        name = os.path.basename(name)
        mine = os.path.join(self.dir, "creatives", name)
        return mine if os.path.exists(mine) else os.path.join(ROOT, "engine", "creatives", name)

    def q(self, sql, *a):
        with self.lock:
            return [dict(r) for r in self.db.execute(sql, a).fetchall()]

    def one(self, sql, *a):
        r = self.q(sql, *a)
        return r[0] if r else None

    def val(self, sql, *a):
        r = self.one(sql, *a)
        return (list(r.values())[0] if r else None) or 0

    def get(self, key, default=None):
        r = self.one("select value from settings where key=?", key)
        base = DEFAULTS.get(key, default)
        if not r:
            return json.loads(json.dumps(base))
        v = json.loads(r["value"])
        return {**base, **v} if isinstance(base, dict) and isinstance(v, dict) else v

    def set(self, key, value):
        self.x("insert into settings values(?,?) on conflict(key) do update set value=excluded.value", key, json.dumps(value, ensure_ascii=False))

    def _secret_file(self):
        try:
            with open(os.path.join(self.dir, "secrets.json"), encoding="utf-8") as f:
                return json.load(f)
        except OSError:
            return {}

    def secret(self, name, need=False):
        v = os.environ.get(name) or self._secret_file().get(name, "")
        if need and not v:
            raise Refused("חסר מפתח: " + name)
        return v

    def set_secret(self, name, value):
        if name not in SECRETS:
            raise Refused("מפתח לא מוכר")
        d = self._secret_file()
        d.pop(name, None)
        if value:
            d[name] = value.strip()
        p = os.path.join(self.dir, "secrets.json")
        fd = os.open(p + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(d, f)
        os.replace(p + ".tmp", p)

    def session_key(self):
        k = self.get("session_key")
        if not k:
            k = pysecrets.token_hex(32)
            self.set("session_key", k)
        return k

    def product(self):
        """The product on sale, or None before the first store is built."""
        try:
            with open(os.path.join(self.store, "product.json"), encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            return None

    def config(self):
        with open(os.path.join(self.store, "config.json"), encoding="utf-8") as f:
            return json.load(f)

    def save_store(self, name, doc):
        p = os.path.join(self.store, name)
        with self.lock:
            with open(p + ".tmp", "w", encoding="utf-8") as f:
                json.dump(doc, f, ensure_ascii=False, indent=2)
            os.replace(p + ".tmp", p)

    # log and money
    def log(self, agent, level, msg, ref=""):
        """level: info, money, warn, critical"""
        self.x("insert into log(ts,agent,level,msg,ref) values(?,?,?,?,?)", self.now(), agent, level, msg, ref)
        if level == "critical":
            self.notify("⚠️ " + msg)

    def notify(self, text):
        if not self.demo:
            self.outbox.append(text)

    def flush(self):
        """Phone notifications are sent by the engine thread, never while the database is locked."""
        while self.outbox and self.notifier:
            text = self.outbox.pop(0)
            try:
                self.notifier(text + ("\n" + self.get("public_url") + "/admin" if self.get("public_url") else ""))
            except Exception as e:  # a failed notification must never stop the work itself
                self.log("system", "warn", "התראה לא נשלחה: %s" % type(e).__name__)

    def book(self, kind, amount, ref, note=""):
        """One ledger row per (kind, ref), so nothing is counted twice."""
        return self.x("insert or ignore into ledger(ts,kind,amount,ref,note) values(?,?,?,?,?)", self.now(), kind, round(amount, 2), str(ref), note).rowcount

    def cash(self):
        """Money really available now: sales younger than payout_days have not reached the bank yet."""
        lim = self.get("limits")
        held = self.val("select sum(amount) from ledger where kind='sale' and ts>?", self.now() - lim["payout_days"] * 86400)
        return round(lim["cash_start"] + self.val("select sum(amount) from ledger") - held, 2)

    # the action queue
    def propose(self, kind, title, reason, payload, amount=0.0, dedupe=None, agent="system", inputs=None, days=3, force_ask=False):
        with self.lock:
            if dedupe and self.one("select 1 from actions where dedupe=?", dedupe):
                return None
            aid = self.x("insert into actions(ts,kind,agent,title,reason,amount,payload,inputs,status,dedupe,expires) values(?,?,?,?,?,?,?,?,?,?,?)",
                         self.now(), kind, agent, title, reason, round(amount, 2), json.dumps(payload, ensure_ascii=False),
                         json.dumps(inputs or [], ensure_ascii=False), "pending", dedupe, self.now() + days * 86400).lastrowid
        why = self.needs_owner(kind, amount, force_ask)
        if why is None:
            self.decide(aid, True, "auto")
        else:
            self.log(agent, "money" if amount else "info", "ממתין לאישור: " + title, "action:%s" % aid)
            self.notify("ממתין לאישור שלך: " + title)
        return aid

    def needs_owner(self, kind, amount, force=False):
        p = self.get("policy").get(kind, {"mode": "ask", "max": 0})
        if force or kind in ALWAYS_ASK or p["mode"] != "auto":
            return "policy"
        if amount > 0:
            if amount > p["max"]:
                return "above max"
            since = self.now() - 86400
            spent = self.val("select sum(amount) from actions where decided_by='auto' and decided_at>? and status in('approved','running','done','unsure')", since)
            if spent + amount > self.get("limits")["auto_daily"]:
                return "daily cap"
        return None

    def decide(self, aid, yes, by, data=None):
        """The one door from 'proposed' to 'approved'. Only a pending action passes, and only once."""
        with self.lock:
            a = self.one("select * from actions where id=?", aid)
            if not a or a["status"] != "pending":
                raise Refused("הבקשה כבר טופלה")
            payload, data = json.loads(a["payload"]), data or {}
            if yes:
                for i in json.loads(a["inputs"]):
                    v = str(data.get(i["key"], "")).strip()
                    if i.get("type") == "number" and v:
                        try:
                            v = float(v)
                        except ValueError:
                            raise Refused("%s: צריך מספר" % i["label"])
                        if not 0 <= v < 1e7:
                            raise Refused("%s: מספר לא סביר" % i["label"])
                    if i.get("required") and v in ("", None):
                        raise Refused("חסר: " + i["label"])
                    if v != "":
                        payload[i["key"]] = v
            self.x("update actions set status=?, decided_by=?, decided_at=?, payload=? where id=?", "approved" if yes else "rejected", by, self.now(),
                   json.dumps(payload, ensure_ascii=False), aid)
        if by != "auto":
            self.log("owner", "info", ("אושר: " if yes else "נדחה: ") + a["title"], "action:%s" % aid)

    def run_actions(self):
        if not self.get("running"):
            return
        self.x("update actions set status='expired' where status='pending' and expires<?", self.now())
        for a in self.q("select * from actions where status='approved' order by id"):
            # claim it in the database first: after a crash it is 'running', never 'approved' again
            if not self.get("running") or self.x("update actions set status='running', tries=tries+1 where id=? and status='approved'", a["id"]).rowcount != 1:
                continue
            ref = "action:%s" % a["id"]
            try:
                do, record = self.handlers[a["kind"]]
                p = json.loads(a["payload"])
                out = do(p, a)
                with self.tx():
                    res = record(p, a, out)
                    self.x("update actions set status='done', result=? where id=?", res or "בוצע", a["id"])
                self.log(a["agent"], "money" if a["amount"] else "info", "בוצע: %s%s" % (a["title"], ". " + res if res else ""), ref)
            except Refused as e:
                self.x("update actions set status='failed', result=? where id=?", str(e)[:500], a["id"])
                self.log(a["agent"], "warn", "לא בוצע: %s. %s" % (a["title"], str(e)[:200]), ref)
            except Exception as e:
                if a["kind"] in SAFE_RETRY and a["tries"] < 3:
                    self.x("update actions set status='approved', result=? where id=?", str(e)[:500], a["id"])
                    continue
                self.x("update actions set status='unsure', result=? where id=?", "%s: %s" % (type(e).__name__, str(e)[:500]), a["id"])
                self.log(a["agent"], "critical", "לא ברור אם בוצע, צריך לבדוק: " + a["title"], ref)

    def resolve(self, aid, what, data=None):
        """Owner's answer for a failed or unsure action: it did happen, try again, or close it."""
        a = self.one("select * from actions where id=?", aid)
        if not a or a["status"] not in ("failed", "unsure") or what not in ("happened", "retry", "close"):
            raise Refused("אין מה לעדכן")
        with self.tx():
            if what == "happened":
                p = {**json.loads(a["payload"]), **{k: v for k, v in (data or {}).items() if k in ("supplier_ref", "cost_usd", "tracking")}}
                res = self.handlers[a["kind"]][1](p, a, None)
                self.x("update actions set status='done', result=? where id=?", (res or "") + " (אושר ידנית שבוצע)", aid)
            else:
                self.x("update actions set status=? where id=?", "approved" if what == "retry" else "closed", aid)
        self.log("owner", "info", {"happened": "סומן שבוצע: ", "retry": "ניסיון חוזר: ", "close": "נסגר בלי ביצוע: "}[what] + a["title"], "action:%s" % aid)
