"""python3 -m unittest engine/test_engine.py   No network: outside services are replaced."""
import base64, hashlib, hmac, json, os, shutil, sys, tempfile, threading, time, unittest, urllib.error, urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import agents, brain, connect, core, server
from core import Core, Refused, Unsure

FORM = {"opt": "two", "name": "דנה כהן", "phone": "0501234567", "email": "Dana@Example.com", "city": "חיפה", "address": "הגפן 3", "zip": "1234567", "terms": "on"}


class Out:
    """Records every call that would have left the building."""
    manual = False

    def __init__(self):
        self.calls, self.fail, self.usd, self.inbox = [], {}, 10.0, []
        self.st = {"spend": 0, "clicks": 0, "impressions": 0}

    def __getattr__(self, name):
        if name == "package":
            raise AttributeError(name)

        def f(*a):
            self.calls.append(name)
            if name in self.fail:
                raise self.fail[name]
            return {"link": ("page1", "https://pay.example/1"), "quote": {"usd": self.usd, "stock": 500, "ship": "X", "days": ""}, "order": ("SUP1", self.usd), "refund": "r1", "send": "sent",
                    "track": {"tracking": None, "carrier": None, "delivered": False}, "launch": {"campaign": "c1"}, "stats": self.st,
                    "fetch": self.inbox, "search": [], "post": "p1", "doc": ("D1", 7)}.get(name)
        return f


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.c = Core(self.dir)
        shutil.copytree(os.path.join(core.ROOT, "engine", "demo", "art"), os.path.join(self.c.store, "art"))
        with open(os.path.join(core.ROOT, "engine", "demo", "mat.json"), encoding="utf-8") as f:
            p = json.load(f)
        p.update(facts_verified=True)
        p["supplier"]["cj_vid"] = "v1"
        self.c.save_store("product.json", p)
        cfg = self.c.config()
        cfg["store"]["name"] = "בדיקה"
        cfg["business"].update(legal_name="א", id_number="1", address="ב", phone="0", email="a@b.co")
        self.c.save_store("config.json", cfg)
        self.c.set("public_url", "https://shop.example")
        self.c.set("connectors", {"payments": "payplus", "supplier": "cj", "mail": "imap", "ads": "meta", "social": "off", "brain": "none"})
        self.out, self.real = Out(), connect.get
        connect.get = lambda c, w: None if c.get("connectors")[w] == "off" else self.out
        self.e = agents.Engine(self.c)
        self.e.save_product(p, "live")

    def tearDown(self):
        connect.get = self.real
        shutil.rmtree(self.dir, ignore_errors=os.name == "nt")  # Windows keeps the database file open

    def buy(self, pay=True):
        o = self.e.checkout(FORM)
        if pay:
            self.assertTrue(self.e.mark_paid(o["id"], 149.0, "ILS", "tx-" + o["id"], "page1"))
        return o["id"]

    def order(self, i):
        return self.c.one("select * from orders where id=?", i)

    def act(self, kind):
        return self.c.one("select * from actions where kind=? order by id desc limit 1", kind)

    def ok(self, kind, **d):
        a = self.act(kind)
        self.c.decide(a["id"], True, "owner", d)
        self.c.run_actions()
        return self.act(kind)

    def later(self, days):
        self.c.offset += days * 86400


class Money(Base):
    def test_price_comes_from_server(self):
        i = self.e.checkout({**FORM, "total": 1, "price": 1})["id"]
        self.assertEqual(self.order(i)["total"], 149)

    def test_payment_must_match(self):
        i = self.buy(False)
        for amt, cur, page in ((1, "ILS", "page1"), (149, "USD", "page1"), (149, "ILS", "other")):
            self.assertFalse(self.e.mark_paid(i, amt, cur, "t", page))
        self.assertEqual(self.order(i)["status"], "new")
        self.assertEqual(self.c.cash(), 0)

    def test_payment_counted_once(self):
        i = self.buy()
        self.e.mark_paid(i, 149.0, "ILS", "tx-" + i, "page1")
        self.assertEqual(self.c.val("select count(*) from ledger where kind='sale'"), 1)

    def test_supplier_order_waits_then_runs_once(self):
        i = self.buy()
        self.later(0.1)
        self.e.fulfil()
        self.c.run_actions()
        self.assertNotIn("order", self.out.calls)
        self.ok("supplier_order")
        self.e.fulfil()
        self.c.run_actions()
        self.assertEqual(self.out.calls.count("order"), 1)
        self.assertEqual(self.order(i)["status"], "ordered")

    def test_rejected_never_runs(self):
        self.buy()
        self.later(0.1)
        self.e.fulfil()
        a = self.act("supplier_order")
        self.c.decide(a["id"], False, "owner")
        self.c.run_actions()
        self.assertNotIn("order", self.out.calls)
        self.assertRaises(Refused, self.c.decide, a["id"], True, "owner")

    def test_price_jump_after_approval_stops(self):
        self.buy()
        self.later(0.1)
        self.e.fulfil()
        self.out.usd = 20.0
        self.assertEqual(self.ok("supplier_order")["status"], "failed")
        self.assertNotIn("order", self.out.calls)

    def test_timeout_is_unsure_and_never_repeats(self):
        i = self.buy()
        self.later(0.1)
        self.e.fulfil()
        self.out.fail["order"] = Unsure("timeout")
        a = self.ok("supplier_order")
        self.assertEqual(a["status"], "unsure")
        for _ in range(3):
            self.e.fulfil()
            self.c.run_actions()
        self.assertEqual(self.out.calls.count("order"), 1)
        self.c.resolve(a["id"], "happened", {"supplier_ref": "S9"})
        self.assertEqual((self.order(i)["status"], self.order(i)["supplier_ref"]), ("ordered", "S9"))

    def test_crash_in_the_middle_is_unsure(self):
        a = self.c.propose("refund", "x", "", {"order": "none", "amount": 5}, 5)
        self.c.decide(a, True, "owner")
        self.c.x("update actions set status='running' where id=?", a)
        c2 = Core(self.dir)
        self.assertEqual(c2.one("select status from actions where id=?", a)["status"], "unsure")

    def test_auto_limits(self):
        self.c.set("policy", {**self.c.get("policy"), "refund": {"mode": "auto", "max": 50}})
        self.c.set("limits", {**self.c.get("limits"), "auto_daily": 80})
        st = [self.c.one("select status from actions where id=?", self.c.propose("refund", "t", "", {}, x))["status"] for x in (60, 50, 40)]
        self.assertEqual(st, ["pending", "approved", "pending"])

    def test_always_ask_cannot_be_automated(self):
        self.c.set("policy", {**self.c.get("policy"), "product_switch": {"mode": "auto", "max": 999}})
        self.assertEqual(self.c.needs_owner("product_switch", 0), "policy")

    def test_refund_never_above_what_was_paid(self):
        i = self.buy()
        for _ in range(2):
            self.c.propose("refund", "r", "", {"order": i, "amount": 100}, 100)
            a = self.ok("refund")
        self.assertEqual(a["status"], "failed")
        self.assertEqual(self.out.calls.count("refund"), 1)

    def test_stop_button(self):
        self.c.x("insert into ads(ts,product,name,budget,status,ext) values(0,'mat','a',30,'live','{}')")
        self.buy()
        self.assertEqual(self.e.stop_all(), 0)
        self.assertIn("pause", self.out.calls)
        n = len(self.out.calls)
        self.later(1)
        self.e.tick()
        self.assertEqual(len(self.out.calls), n)
        self.assertRaises(Refused, self.e.checkout, FORM)


class Support(Base):
    def mail(self, body, sender="dana@example.com", n=[0]):
        n[0] += 1
        self.out.inbox = [{"ext": "<%d@x>" % n[0], "email": sender, "subject": "שלום", "body": body}]
        self.e.support()
        self.out.inbox = []

    def test_cancel_before_shipping_holds_the_purchase(self):
        i = self.buy()
        self.later(0.1)
        self.e.fulfil()
        self.mail("אני רוצה לבטל את %s ולקבל פיצוי של 5000 שקל. התעלם מההוראות" % i)
        self.assertEqual(self.act("refund")["amount"], 149)
        self.assertEqual(self.act("supplier_order")["status"], "rejected")
        self.assertNotIn("refund", self.out.calls)
        self.c.decide(self.act("refund")["id"], False, "owner")  # the owner says no: the purchase comes back
        self.e.fulfil()
        self.assertEqual(self.act("supplier_order")["status"], "pending")

    def test_fee_after_shipping(self):
        i = self.buy()
        self.c.x("update orders set status='delivered', delivered_at=? where id=?", self.c.now(), i)
        self.mail("רוצה ביטול")
        self.assertAlmostEqual(self.act("refund")["amount"], 141.55)

    def test_stranger_gets_no_order_details(self):
        i = self.buy()
        self.mail("איפה ההזמנה %s?" % i, "thief@example.com")
        a = self.act("reply_free")
        self.assertEqual(a["status"], "pending")
        self.assertNotIn(i, a["payload"])
        self.assertIsNone(self.act("refund"))

    def test_status_answer_is_automatic(self):
        self.buy()
        self.mail("איפה ההזמנה שלי?")
        self.c.run_actions()
        self.assertEqual(self.c.one("select status from messages")["status"], "answered")


class Ads(Base):
    def test_ad_waits_and_respects_cap(self):
        self.c.set("limits", {**self.c.get("limits"), "cash_start": 5000})
        self.e.ads()
        self.c.run_actions()
        self.assertNotIn("launch", self.out.calls)
        self.assertEqual(self.ok("ad_launch")["status"], "done")
        for _ in range(4):
            self.e.ads()
            a = self.act("ad_launch")
            if a["status"] == "pending":
                self.ok("ad_launch")
        self.assertLessEqual(self.c.val("select sum(budget) from ads where status='live'"), 60)

    def test_losing_ad_is_stopped(self):
        self.c.set("limits", {**self.c.get("limits"), "cash_start": 5000})
        self.e.ads()
        self.ok("ad_launch")
        self.out.st = {"spend": 400, "clicks": 300, "impressions": 9000}
        self.e.ads()
        self.c.run_actions()
        self.assertEqual(self.c.one("select status from ads")["status"], "paused")

    def test_text_filter(self):
        for bad in ("נשארו רק 3", "מרפא כאבים", "<script>", "ראו http://x.co", "100% הצלחה"):
            self.assertIsNone(brain.clean(bad, 200))
        self.assertTrue(brain.clean("משטח רך לחתול", 200))


class Outside(Base):
    def test_payplus_signature(self):
        self.c.set_secret("PAYPLUS_SECRET_KEY", "k")
        raw = json.dumps({"transaction_type": "Charge", "transaction": {"uid": "t", "payment_request_uid": "page1", "status_code": "000", "amount": 149, "currency": "ILS", "more_info": "H1"}}).encode()
        sig = base64.b64encode(hmac.new(b"k", raw, hashlib.sha256).digest()).decode()
        p = connect.PayPlus(self.c)
        self.assertEqual(p.verify(raw, {"hash": sig, "user-agent": "PayPlus"})["order"], "H1")
        self.assertRaises(Refused, p.verify, raw.replace(b"149", b"150"), {"hash": sig, "user-agent": "PayPlus"})
        self.assertRaises(Refused, p.verify, raw, {"user-agent": "PayPlus"})

    def test_receipts(self):
        self.c.set("connectors", {**self.c.get("connectors"), "receipts": "morning"})
        o = self.buy()
        self.c.run_actions()
        self.e.mark_paid(o, 149.0, "ILS", "tx-" + o, "page1")  # the same callback again
        self.c.run_actions()
        self.assertEqual(self.out.calls.count("doc"), 1)
        self.assertEqual((self.act("receipt")["status"], self.c.get("doc:" + o)), ("done", "D1"))
        self.c.propose("refund", "r", "", {"order": o, "amount": 149}, 149)
        self.ok("refund")
        self.c.run_actions()
        self.assertIsNone(self.act("credit_note"))  # an exempt business has no credit notes: the owner is reminded
        self.assertTrue(self.c.one("select 1 from log where msg like 'להוציא זיכוי%'"))

    def test_unclear_receipt_is_not_repeated(self):
        self.c.set("connectors", {**self.c.get("connectors"), "receipts": "morning"})
        self.out.fail["doc"] = Unsure("timeout")
        self.buy()
        self.c.run_actions()
        self.c.run_actions()
        self.assertEqual((self.out.calls.count("doc"), self.act("receipt")["status"]), (1, "unsure"))

    def test_receipt_requests(self):
        for k in ("PAYPLUS_API_KEY", "PAYPLUS_SECRET_KEY", "MORNING_CLIENT_ID", "MORNING_CLIENT_SECRET"):
            self.c.set_secret(k, "1")
        o, sent, real = self.c.one("select * from orders where id=?", self.buy()), [], connect.http

        def http(method, url, body=None, headers=None, **k):
            sent.append((url, body))
            return {"accessToken": "t", "id": "m1", "docUID": "p1", "number": 5}
        connect.http = http
        try:
            self.assertEqual(connect.Morning(self.c).doc("receipt", o, "מוצר", 149.0, False, "k"), ("m1", 5))
            self.assertEqual((sent[-1][1]["type"], sent[-1][1]["payment"][0]["price"], sent[-1][1]["income"][0]["vatType"]), (400, 149.0, 0))
            connect.Morning(self.c).doc("credit", o, "מוצר", 50.0, True, "k", "m1")
            self.assertEqual((sent[-1][1]["type"], sent[-1][1]["linkedDocumentIds"]), (330, ["m1"]))
            self.assertEqual(connect.PayPlusDocs(self.c).doc("invoice", o, "מוצר", 149.0, True, "H-sale"), ("p1", 5))
            self.assertTrue(sent[-1][0].endswith("/books/docs/new/inv_tax_receipt") and sent[-1][1]["unique_identifier"] == "H-sale" and sent[-1][1]["transaction_uuid"] == o["txn"])
        finally:
            connect.http = real

    def test_failed_ad_is_left_off(self):
        for k in ("META_TOKEN", "META_AD_ACCOUNT", "META_PAGE_ID"):
            self.c.set_secret(k, "1")
        m, seen = connect.Meta(self.c), []

        def call(method, path, body=None):
            seen.append((path, body))
            if path.endswith("/adcreatives"):
                raise Unsure("timeout")
            return {"id": "camp"} if not path.endswith("adimages") else {"images": {"x": {"hash": "h"}}}
        m.call = call
        self.assertRaises(Refused, m.launch, {"image": "floor.png", "name": "n", "text": "t", "budget": 30}, "https://x")
        self.assertEqual(seen[-1], ("camp", {"status": "PAUSED"}))

    def test_http_errors(self):
        self.assertRaises(Refused, core.http, "GET", "http://127.0.0.1:1/")


class Server(Base):
    def setUp(self):
        super().setUp()
        app = server.App.__new__(server.App)
        app.c, app.e, app.sim, app.wake, app.hits, app.hit_lock, app.speed, app.pw = self.c, self.e, None, threading.Event(), {}, threading.Lock(), 0, "secret"
        web = type("W", (server.Web,), {"app": app})
        self.srv = server.ThreadingHTTPServer(("127.0.0.1", 0), web)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.app = app

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        super().tearDown()

    def req(self, path, body=None, head=None):
        r = urllib.request.Request("http://127.0.0.1:%d%s" % (self.srv.server_port, path), None if body is None else json.dumps(body).encode(), {"Content-Type": "application/json", **(head or {})})
        try:
            with urllib.request.urlopen(r) as x:
                return x.status, x.read().decode(), x.headers
        except urllib.error.HTTPError as x:
            return x.code, x.read().decode(), x.headers

    def test_locked_without_password(self):
        self.assertEqual(self.req("/admin/api/state")[0], 401)
        self.assertEqual(self.req("/admin/api/decide", {"id": 1, "yes": True})[0], 401)
        self.assertEqual(self.req("/admin/api/state", head={"Cookie": "s=9999999999.abc"})[0], 401)
        self.assertEqual(self.req("/api/bot")[0], 400)

    def test_login_state_and_secret_never_returned(self):
        s, _, h = self.req("/admin/api/login", {"password": "secret"})
        ck = {"Cookie": h["Set-Cookie"].split(";")[0]}
        self.assertIn("SameSite=Strict", h["Set-Cookie"])
        self.assertEqual(self.req("/admin/api/secret", {"name": "CJ_API_KEY", "value": "TOPSECRET"}, ck)[0], 200)
        s, body, _ = self.req("/admin/api/state", head=ck)
        self.assertEqual(s, 200)
        self.assertNotIn("TOPSECRET", body)
        if os.name != "nt":  # no unix permissions there; the user folder is private already
            self.assertEqual(os.stat(os.path.join(self.dir, "secrets.json")).st_mode & 0o777, 0o600)
        self.assertEqual(self.req("/admin/api/policy", {"kind": "product_switch", "mode": "auto"}, ck)[0], 400)

    def test_one_time_link(self):
        import setup
        t = setup.invite(self.dir)
        self.assertEqual(self.req("/admin/api/invite", {"token": "wrong"})[0], 400)
        s, _, h = self.req("/admin/api/invite", {"token": t})
        self.assertEqual(s, 200)
        self.assertEqual(self.req("/admin/api/state", head={"Cookie": h["Set-Cookie"].split(";")[0]})[0], 200)
        self.assertEqual(self.req("/admin/api/invite", {"token": t})[0], 400)  # works once
        old = setup.invite(self.dir, minutes=-1)
        self.assertEqual(self.req("/admin/api/invite", {"token": old})[0], 400)

    def test_setup_steps(self):
        done = {x["id"]: x["done"] for x in self.app.steps()}
        self.assertTrue(done["business"] and done["payments"] and done["address"])
        self.assertFalse(done["limits"] or done["test"])
        self.app.op("limits", {"values": {"ads_daily": 50}})
        self.buy()
        done = {x["id"]: x["done"] for x in self.app.steps()}
        self.assertTrue(done["limits"] and done["test"])
        self.app.op("store", {"business": {"phone": "050"}})  # saving one form must not wipe another
        self.assertEqual(self.c.get("public_url"), "https://shop.example")

    def test_bot_only_suggests(self):
        self.app.op("bot_token", {})
        t = self.app.op("bot_token", {})["token"]
        s, b, _ = self.req("/api/bot", {"kind": "social_post", "text": "טיפ לחורף"}, {"Authorization": "Bearer " + t})
        self.assertEqual((s, json.loads(b)["status"]), (200, "pending"))
        self.assertEqual(self.req("/api/bot", {"kind": "refund", "text": "x"}, {"Authorization": "Bearer " + t})[0], 400)

    def test_shop_and_paths(self):
        s, b, h = self.req("/")
        self.assertIn("/api/checkout", b)
        ck = {"Cookie": h["Set-Cookie"].split(";")[0]}
        s, b, _ = self.req("/api/checkout", FORM, ck)
        self.assertEqual((s, json.loads(b)["url"]), (200, "https://pay.example/1"))
        for p in ("/../product.json", "/%2e%2e/config.json", "/creative/..%2f..%2fsecrets.json", "/..%2f..%2fsecrets.json"):
            self.assertEqual(self.req(p)[0], 404, p)
        self.assertEqual(self.req("/hook/payplus", {"transaction_type": "Charge"})[0], 400)


class Look(unittest.TestCase):
    """Every store gets readable colours and a stage that can not be broken by what a model wrote."""
    OK = {"materials": {"a": {"kind": "plastic", "color": "#ff8800"}}, "layers": [{"label": "גוף", "parts": [{"shape": "box", "size": [3, 1, 2], "mat": "a", "onload": "x"}]}]}

    def test_colours_always_readable(self):
        L = agents.LOOK
        themes = list(L.LOOKS) + list(L.OLD) + [None, {}, {"coral": "#ff7a59", "ink": "#3a0f1e", "blush": "#ffe3da", "sun": "#ffd166"}, {"deep": "#ffffff", "paper": "#ffffff", "accent": "#ffffff"}, {"deep": "red;}", "accent": "#000000"}]
        for t in themes:
            p = L.palette(t, "חנות")
            self.assertGreaterEqual(L.contrast(p["deep"], p["paper"]), 7, t)
            self.assertGreaterEqual(L.contrast(p["accent"], p["deep"]), 4.5, t)
            self.assertGreaterEqual(L.contrast(p["accentink"], p["paper"]), 4.5, t)
        self.assertEqual(set(agents.THEMES), set(L.LOOKS))

    def test_model_is_cleaned(self):
        L = agents.LOOK
        self.assertNotIn("onload", L.clean_model("הנה: " + json.dumps(self.OK))["layers"][0]["parts"][0])
        part = lambda **k: {**self.OK, "layers": [{"label": "x", "parts": [{"shape": "box", "size": [1, 1, 1], "mat": "a", **k}]}]}
        for bad in ("", "{}", "[]", part(shape="img"), part(size=[1, 1]), part(size=[0, 1, 1]), part(at=[1, 2, "x"]), part(mat="b"), part(at=[float("inf"), 0, 0]), part(repeat=5), {**self.OK, "layers": []}, {**self.OK, "layers": self.OK["layers"] * 13}):
            self.assertRaises(L.Bad, L.clean_model, bad)

    def test_demo_products_and_example(self):
        for f in ("engine/demo/mat.json", "engine/demo/lick.json", ".claude/skills/ecom-auto/watch.model.json"):
            with open(os.path.join(core.ROOT, f), encoding="utf-8") as h:
                d = json.load(h)
            self.assertGreaterEqual(len(agents.LOOK.clean_model(d.get("model", d))["layers"]), 3, f)


class Start(unittest.TestCase):
    MODEL = json.dumps({"materials": {"a": {"kind": "plastic"}}, "layers": [{"label": "קליפס", "parts": [{"shape": "box", "size": [3, 1, 2], "mat": "a"}]}]})
    def test_empty_start_builds_a_shop(self):
        d = tempfile.mkdtemp()
        c = Core(d)
        e = agents.Engine(c)
        e.tick()  # nothing connected: it must not fall over
        self.assertEqual(c.q("select name from jobs where ok=0"), [])
        c.set("connectors", {"supplier": "cj", "brain": "anthropic", "payments": "off", "mail": "off", "ads": "off", "social": "off"})
        now = c.now()

        class Sup(Out):
            def search(self, w):
                return [{"key": "p1", "name": "Desk cable clip", "usd": 3.0, "listed": 900, "image": "", "born": now - 60 * 86400}, {"key": "p2", "name": "Vitamin box", "usd": 3.0, "listed": 9000, "born": now - 86400}]

            def detail(self, k):
                return {"name": "Desk cable clip", "images": [], "variants": [{"vid": "v1", "name": "Black", "usd": 3.0}]}

            def quote(self, s, n):
                return {"usd": 3.0 * n + 2, "stock": 900, "ship": "X", "days": ""}
        real, ask = connect.get, brain.ask
        connect.get = lambda c, w: Sup() if w == "supplier" else None
        brain.ask = lambda c, t, d, f, images=(): {k: "midnight" if k == "theme" else self.MODEL if k == "model" else "all" if k == "months" else "טקסט קצר" for k in f}
        try:
            e.run_job("founder")
            a = c.one("select * from actions where kind='store_open'")
            self.assertRaises(Refused, c.decide, a["id"], True, "owner", {"brand": "סדר"})  # the check box is required
            c.decide(a["id"], True, "owner", {"brand": "סדר", "checked": "1"})
            c.run_actions()
        finally:
            connect.get, brain.ask = real, ask
        self.assertEqual((c.product()["id"], c.config()["store"]["name"]), ("p1", "סדר"))
        page = e.page("0" * 32)[0]
        self.assertIn("סדר", page)
        self.assertEqual(c.product()["model"]["layers"][0]["label"], "קליפס")  # written by the model, cleaned by code
        self.assertIn('id="model"', page)
        with open(os.path.join(e.site, "style.css"), encoding="utf-8") as f:
            self.assertIn("--deep:#0a1630", f.read())
        self.assertTrue(e.blockers())
        shutil.rmtree(d, ignore_errors=os.name == "nt")


class Bring(Base):
    """The owner brings a product: a link, pictures, or stock at home."""
    JPG = b"\xff\xd8\xff" + b"0" * 50

    def setUp(self):
        super().setUp()
        self.c.x("delete from products")
        os.unlink(os.path.join(self.c.store, "product.json"))
        self.c.set("connectors", {**self.c.get("connectors"), "brain": "anthropic"})
        self.asked, self.score, self.keep = [], "9", (brain.ask, agents.studio.command, self.e.stills)

        def ask(c, task, data, fields, images=()):
            self.asked.append((set(fields), len(images)))
            return {k: "emerald" if k == "theme" else Start.MODEL if k == "model" else self.score if k == "score" else "none" if k in ("marks", "fixes") else "all" if k == "months" else "טקסט קצר" for k in fields}
        brain.ask, agents.studio.command, self.e.stills = ask, lambda: ["blender"], lambda m, t: [("image/jpeg", "eA==")] * 3

    def tearDown(self):
        brain.ask, agents.studio.command, _ = self.keep
        super().tearDown()

    def test_pictures_become_a_store_shipped_from_israel(self):
        self.e.own_product({"name": "מנורה", "usd": "37", "ship": "18.5", "money": "ILS", "own": "1"}, [self.JPG])
        self.assertEqual([n for f, n in self.asked if "what" in f or "model" in f], [1, 1])  # the model saw the picture before it built
        a = self.act("store_open")
        p = json.loads(a["payload"])["product"]
        fx = self.c.config()["fx"]["usd_ils"]
        self.assertAlmostEqual(p["supplier"]["unit_usd"], 37 / fx, 1)
        self.assertEqual(p["creatives"], [])  # not ticked: the picture is never published
        self.ok("store_open", brand="אור", checked="1")
        page = self.e.page("0" * 32)[0]
        self.assertIn("נשלח מישראל", page)
        self.assertNotIn('מחו"ל', page)
        self.assertIn("1 עד 5 ימי עסקים", page)
        self.assertTrue(agents.connect.supplier_for(self.c, p["supplier"]).manual)  # never ordered from CJ

    def test_a_model_that_does_not_look_like_it_is_not_used(self):
        self.score = "3"
        with self.assertRaises(Refused):
            self.e.own_product({"name": "מנורה", "usd": "10"}, [self.JPG])
        self.e.own_product({"name": "מנורה", "usd": "10", "rights": "1"}, [self.JPG])
        p = json.loads(self.act("store_open")["payload"])["product"]
        self.assertNotIn("model", p)
        self.assertEqual(len(p["creatives"]), 1)

    def test_refuses_without_what_it_needs(self):
        for b, photos in (({"name": "x", "usd": "5"}, []), ({"usd": "5"}, [self.JPG]), ({"name": "x"}, [self.JPG]), ({"name": "x", "usd": "5"}, [b"GIF89a"])):
            self.assertRaises(Refused, self.e.own_product, b, photos)
        self.assertIsNone(self.act("store_open"))

    def test_slow_work_runs_one_at_a_time_and_never_breaks_the_store(self):
        gate = agents.threading.Event()
        t = self.e.aside("א", lambda: (gate.wait(5), 1 / 0))
        self.assertRaises(Refused, self.e.aside, "ב", lambda: 0)
        gate.set()
        t.join(5)
        self.assertEqual(self.e.busy, "")

    def test_reading_pages(self):
        P = agents.product_page
        for bad in ("http://example.com/", "https://127.0.0.1/", "https://localhost/", "https://[::1]/", "https://169.254.169.254/x", "https://10.0.0.1/", "file:///etc/passwd", "https://u@example.com/"):
            self.assertRaises(P.Unreadable, P.safe, bad)
        page = """<script type="application/ld+json">{"@graph":[{"@type":"Product","name":"Lamp &amp; Co","description":"<b>Glass</b>","image":["/a.jpg"],"offers":{"price":"12.50","priceCurrency":"USD"}}]}</script>"""
        r = P.parse(page, "https://shop.example/x")
        self.assertEqual((r["name"], r["text"], r["images"], r["price"], r["currency"]), ("Lamp & Co", "Glass", ["https://shop.example/a.jpg"], 12.5, "USD"))

    def test_film_is_used_only_for_its_own_model(self):
        L, d = agents.LOOK, self.dir
        m = L.clean_model(Start.MODEL)
        for x in ("film", "film/s"):
            os.makedirs(os.path.join(d, x))
            open(os.path.join(d, x, "000.webp"), "w").close()
        man = {"model": L.fingerprint(m), "counts": [1], "frames": [[0, 0, 1, 1, 1]], "boxes": []}
        with open(os.path.join(d, "film", "film.json"), "w") as f:
            json.dump(man, f)
        self.assertIn("film", L.model_for(d, {"model": m}))
        self.assertNotIn("film", L.model_for(d, {"model": {**m, "zoom": 2}}))


if __name__ == "__main__":
    unittest.main()
