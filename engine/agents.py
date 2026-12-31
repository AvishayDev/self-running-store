"""The workers. Each job reads the state, decides by plain rules, and proposes actions. Only the handlers at the end touch the outside world."""
import hashlib, html, importlib.util, json, os, random, re, sqlite3, subprocess, tempfile, threading, time, urllib.parse, urllib.request

import brain, connect
from core import ROOT, Refused, http



def tool(name):
    s = importlib.util.spec_from_file_location(name, os.path.join(ROOT, ".claude", "skills", "ecom-auto", name + ".py"))
    m = importlib.util.module_from_spec(s)
    s.loader.exec_module(m)
    return m


launch, studio, product_page = tool("launch"), tool("studio"), tool("product_page")

DAY, HOUR = 86400, 3600
LOOK = launch.look
THEMES = {"emerald": "ירוק עמוק וזהב, יוקרה קלאסית", "midnight": "כחול לילה, טכנולוגי ונקי", "ember": "חום־אדום וכתום, חמים וביתי", "plum": "סגול כהה, טיפוח ומתנות",
          "graphite": "שחור וכתום, ספורט וכלים", "olive": "ירוק זית וליים, חוץ וטבע", "ocean": "טורקיז כהה, רענן ומים", "rose": "ורוד ובורדו, עדין ומשפחתי"}
PAID = "('paid','ordered','shipped','delivered','refunded')"
INTENTS = [("damaged", r"פגום|שבור|קרוע|נקרע|לא עובד|התפרק|מוצר אחר|טעות במוצר|לא מה שהזמנתי|damaged|broken"),
           ("cancel", r"לבטל|ביטול|החזר|זיכוי|להחזיר|מתחרט|refund|cancel"),
           ("address", r"(לשנות|שינוי|טעות|לעדכן|עברתי).{0,25}(כתובת|דירה|רחוב)|address"),
           ("where", r"איפה|מתי.{0,15}(מגיע|יגיע)|לא הגיע|לא קיבלתי|סטטוס|מעקב|עיכוב|where|tracking")]


class Engine:
    def __init__(self, core):
        self.c = core
        core.handlers = {k: (getattr(self, "do_" + k, lambda p, a: None), getattr(self, "ok_" + k)) for k in __import__("core").POLICY}
        core.notifier = connect.telegram(core)
        self.site = os.path.join(core.store, "site")
        self.index, self.busy = "", ""  # busy: the slow work running beside the store, one at a time
        if core.product():
            self.rebuild()
        self.jobs = [("founder", 6 * HOUR, self.founder), ("orders", 300, self.orders), ("fulfil", 120, self.fulfil), ("tracking", 2 * HOUR, self.tracking), ("support", 120, self.support),
                     ("ads", HOUR, self.ads), ("content", 6 * HOUR, self.content), ("experiments", 3 * HOUR, self.experiments),
                     ("market", DAY, self.market), ("finance", DAY, self.finance), ("film", HOUR, self.film), ("health", 600, self.health)]

    def tick(self):
        for name, every, fn in self.jobs:
            if not self.c.get("running") and name != "health" or not self.c.product() and name not in ("founder", "health", "support"):
                continue
            j = self.c.one("select last from jobs where name=?", name)
            if not j or self.c.now() - j["last"] >= every:
                self.run_job(name, fn)
        self.c.run_actions()
        self.c.flush()

    def run_job(self, name, fn=None):
        fn = fn or next(f for n, _, f in self.jobs if n == name)
        ok, msg = 1, ""
        try:
            fn()
        except Exception as e:
            ok, msg = 0, "%s: %s" % (type(e).__name__, str(e)[:300])
            if self.c.once("job:%s:%s" % (name, msg[:60]), 0.25):
                self.c.log(name, "warn", "העבודה נכשלה, תנסה שוב בסיבוב הבא. " + msg)
        self.c.x("insert into jobs values(?,?,?,?) on conflict(name) do update set last=excluded.last, ok=excluded.ok, msg=excluded.msg", name, self.c.now(), ok, msg)

    def aside(self, what, fn):
        """Slow work (reading a product, rendering) runs in its own thread, so orders and customers never wait for it."""
        with self.c.lock:
            if self.busy:
                raise Refused("עכשיו רץ: %s. אפשר לנסות שוב כשזה יסתיים" % self.busy)
            self.busy = what

        def go():
            try:
                fn()
            except (Refused, product_page.Unreadable) as e:
                self.c.log("founder", "warn", "%s לא הושלם: %s" % (what, e))
            except Exception as e:
                self.c.log("founder", "warn", "%s נכשל: %s: %s" % (what, type(e).__name__, str(e)[:200]))
            finally:
                self.busy = ""
        t = threading.Thread(target=go, daemon=True)
        t.start()
        return t

    # ---------- store ----------
    def save_product(self, p, status, score=None, why=""):
        self.c.x("insert into products(id,ts,name,status,data,score,why,since) values(?,?,?,?,?,?,?,?) on conflict(id) do update set name=excluded.name, status=excluded.status, data=excluded.data, since=excluded.since",
                 p["id"], self.c.now(), p["name"], status, json.dumps(p, ensure_ascii=False), score, why, self.c.now())

    def product_of(self, pid):
        live = self.c.product()
        if live["id"] == pid:
            return live
        r = self.c.one("select data from products where id=?", pid)
        return json.loads(r["data"]) if r else live

    def rebuild(self):
        p = self.c.product()
        launch.build(self.c.store, self.c.config(), p, engine=True)
        if not self.c.one("select 1 from variants where product=? and status='control'", p["id"]):
            self.c.x("insert into variants(ts,product,headline,subhead,status,note) values(?,?,?,?,'control','הניסוח המקורי')", self.c.now(), p["id"], p["copy"]["headline"], p["copy"]["subhead"])
        with open(os.path.join(self.site, "index.html"), encoding="utf-8") as f:
            self.index = f.read()

    def blockers(self):
        """Why the store may not sell yet."""
        kind = self.c.get("connectors")["payments"]
        if not self.c.product():
            return ["עוד אין מוצר וחנות"]
        if self.c.demo:
            return []
        out = [e for e in launch.check(self.c.config(), self.c.product())[0] if kind == "links" or "קישור תשלום" not in e]
        if kind == "off":
            out.insert(0, "סליקה לא מחוברת")
        if not self.c.get("public_url"):
            out.append("לא הוגדרה כתובת האתר")
        return out

    def variants(self, pid):
        v = self.c.q("select * from variants where product=? and status in('control','challenger') order by status desc", pid)
        return v

    def page(self, visitor):
        p = self.c.product()
        vs = self.variants(p["id"])
        v = vs[int(visitor[:8], 16) % len(vs)]
        E, c = html.escape, p["copy"]
        out = self.index.replace("<h1>%s</h1>" % E(c["headline"]), "<h1>%s</h1>" % E(v["headline"]), 1).replace("<p>%s</p>" % E(c["subhead"]), "<p>%s</p>" % E(v["subhead"]), 1)
        return out, v["id"]

    def event(self, visitor, kind, ad="", variant=None):
        self.c.x("insert into events(ts,visitor,type,variant,ad,product) values(?,?,?,?,?,?)", self.c.now(), visitor, kind, variant, str(ad)[:20], self.c.product()["id"])

    def checkout(self, f, visitor=""):
        stop = self.blockers()
        if stop or not self.c.get("running"):
            raise Refused("החנות עוד לא פתוחה למכירה. לא בוצע חיוב.")
        p = self.c.product()
        opt = next((o for o in p["options"] if o["id"] == f.get("opt")), None)
        v = {k: re.sub(r"\s+", " ", str(f.get(k, ""))).strip()[:n] for k, n in (("name", 50), ("phone", 20), ("email", 80), ("city", 50), ("address", 150), ("zip", 10))}
        if not opt or not all(v.values()):
            raise Refused("חסרים פרטים בטופס")
        if not re.fullmatch(r"[^@\s<>\"']+@[^@\s<>\"']+\.[a-zA-Z]{2,}", v["email"]):
            raise Refused("כתובת הדוא\"ל לא נראית תקינה")
        if not re.fullmatch(r"(\+972|0)[\d\- ]{8,12}", v["phone"]):
            raise Refused("מספר הטלפון לא נראה תקין")
        if not re.fullmatch(r"\d{7}", v["zip"]):
            raise Refused("מיקוד הוא 7 ספרות")
        if not f.get("terms"):
            raise Refused("צריך לאשר את התקנון")
        first = self.c.one("select ad from events where visitor=? and ad!='' order by id desc limit 1", visitor) or {"ad": ""}
        var = self.c.one("select variant from events where visitor=? and type='view' and product=? order by id limit 1", visitor, p["id"]) or {"variant": None}
        o = {"id": "H" + "".join(random.SystemRandom().choices("23456789ABCDEFGHJKMNPQRSTUVWXYZ", k=8)), "option": opt["id"], "units": opt["units"], "total": float(opt["price"]), **v}
        pay = connect.get(self.c, "payments")
        self.c.x("insert into orders(id,ts,status,product,option,units,total,name,phone,email,address,city,zip,ad,variant) values(?,?,'new',?,?,?,?,?,?,?,?,?,?,?,?)",
                 o["id"], self.c.now(), p["id"], o["option"], o["units"], o["total"], o["name"], o["phone"], o["email"], o["address"], o["city"], o["zip"], first["ad"], var["variant"])
        ref, url = pay.link(o, "%s, %s" % (p["name"], opt["label"]))
        self.c.x("update orders set pay_ref=? where id=?", ref, o["id"])
        self.c.log("orders", "info", "הזמנה חדשה ממתינה לתשלום: %s, %s, %.0f ₪" % (o["id"], opt["label"], o["total"]), "order:" + o["id"])
        if pay.manual:
            self.c.propose("confirm_payment", "האם התקבל תשלום על הזמנה %s?" % o["id"], "לחפש אצל ספק הסליקה חיוב של %.0f ₪ על שם %s. בלי אישור כאן, המוצר לא יוזמן." % (o["total"], o["name"]),
                           {"order": o["id"], "amount": o["total"]}, o["total"], "pay:" + o["id"], "orders", [{"key": "txn", "label": "מספר עסקה אצל ספק הסליקה", "required": True}])
        return {"id": o["id"], "url": url}

    def mark_paid(self, order, amount, currency, txn, page=None):
        """The only place an order becomes paid."""
        with self.c.tx():
            o = self.c.one("select * from orders where id=?", order)
            if o and o["txn"] == txn:
                return False
            if not o or o["status"] != "new" or currency != "ILS" or abs(amount - o["total"]) > 0.01 or (page and o["pay_ref"] and page != o["pay_ref"]):
                self.c.log("orders", "critical", "תשלום לא תואם הזמנה: עסקה %s, הזמנה %s, %s %s. לא יוזמן מוצר עד שתבדוק." % (txn, order, amount, currency), "order:%s" % order)
                return False
            cfg = self.c.config()
            self.c.x("update orders set status='paid', txn=?, paid_at=? where id=?", txn, self.c.now(), order)
            self.c.book("sale", amount, order)
            self.c.book("fee", -(amount * cfg["pricing"]["payment_fee_pct"] / 100 + cfg["pricing"]["payment_fee_fixed"]), order)
            if cfg["business"]["vat_status"] != "patur":
                self.c.book("vat", -amount * cfg["pricing"]["vat_pct"] / (100 + cfg["pricing"]["vat_pct"]), order)
            self.c.log("orders", "money", "התקבל תשלום: %.0f ₪, הזמנה %s" % (amount, order), "order:" + order)
        p = self.product_of(o["product"])
        self.mail(o, "paid", "הזמנה %s התקבלה" % order, "ההזמנה שלך התקבלה והתשלום עבר: %.0f ₪.\nהמשלוח %s, בדרך כלל תוך %d עד %d ימי עסקים. נשלח מספר מעקב כשהחבילה תצא." % (
            amount, "יוצא מישראל" if launch.local(p) else "מגיע מחו\"ל", *launch.delivery(cfg, p)))
        self.receipt(self.order(order), amount)
        return True

    def receipt(self, o, amount, refund=None):
        """Every sale gets a document, and every refund of a VAT business gets a credit note."""
        mode, exempt = self.c.get("connectors")["receipts"], self.c.config()["business"]["vat_status"] == "patur"
        what = "זיכוי" if refund else "קבלה" if exempt else "חשבונית מס קבלה"
        if mode in ("off", "manual") or (refund and exempt):
            self.c.log("finance", "warn", "להוציא %s על %.2f ₪ להזמנה %s. המערכת לא מפיקה את המסמך הזה" % (what, amount, o["id"]), "order:" + o["id"])
            return
        self.c.propose("credit_note" if refund else "receipt", "%s על %.2f ₪ ל%s, הזמנה %s" % (what, amount, o["name"], o["id"]), "המסמך נשלח ללקוח במייל", {"order": o["id"], "sum": amount, "key": refund or "sale"},
                       0, "doc:%s:%s" % (o["id"], refund or "sale"), "finance")

    def mail(self, o, tag, subject, text, kind="reply", msg=None, reply_to=None, title=None, reason="", inputs=None, force=False, agent="support"):
        if self.c.get("connectors")["mail"] == "off":
            if self.c.once("nomail", 1):
                self.c.log(agent, "warn", "מיילים ללקוחות לא נשלחים כי תיבת המייל לא מחוברת")
            return None
        body = "שלום %s,\n\n%s\n\n%s" % (o["name"].split(" ")[0] if o.get("name") else "", text, self.c.config()["store"]["name"])
        return self.c.propose(kind, title or "מייל ל%s: %s" % (o.get("name") or o["email"], subject), reason or "עדכון ללקוח לפי נתוני ההזמנה", {"to": o["email"], "subject": subject, "body": body.replace("שלום ,", "שלום,"), "msg": msg, "reply_to": reply_to},
                              0, "mail:%s:%s" % (o.get("id") or o["email"], tag), agent, inputs, force_ask=force)

    # ---------- jobs ----------
    def orders(self):
        for o in self.c.q("select id from orders where status='new' and ts<?", self.c.now() - 3 * DAY):
            self.c.x("update orders set status='abandoned', name='', phone='', email='', address='', zip='' where id=? and status='new'", o["id"])

    def refund_open(self, oid):
        return self.c.one("select 1 from actions where kind='refund' and dedupe like ? and status in('pending','approved','running','unsure','done')", "refund:%s%%" % oid)

    def fulfil(self):
        fx = self.c.config()["fx"]["usd_ils"]
        for o in self.c.q("select * from orders where status='paid' and paid_at<?", self.c.now() - 1800):
            if self.refund_open(o["id"]):
                continue
            # a purchase set aside for a refund that was then declined, or one that expired, is offered again
            self.c.x("update actions set dedupe=null where dedupe=? and (status='expired' or (status='rejected' and decided_by='system'))", "supply:" + o["id"])
            if self.c.one("select 1 from actions where dedupe=?", "supply:" + o["id"]):
                continue
            s = self.product_of(o["product"])["supplier"]
            own, sup = s.get("own"), connect.supplier_for(self.c, s)
            try:
                q = sup.quote(s, o["units"])
            except Refused as e:
                if self.c.once("quote:" + o["id"], 1):
                    self.c.log("fulfil", "critical", "אי אפשר להזמין את %s מהספק: %s" % (o["id"], e), "order:" + o["id"])
                continue
            cost = q["usd"] * fx
            profit = o["total"] + self.c.val("select sum(amount) from ledger where ref=? and kind in('fee','vat')", o["id"]) - cost
            warn = []
            if q["stock"] is not None and q["stock"] < o["units"] * 5:
                warn.append("המלאי אצל הספק נמוך: %d" % q["stock"])
            if profit <= 0:
                warn.append("ההזמנה תפסיד כסף במחיר הנוכחי של הספק")
            if self.c.cash() < cost:
                warn.append("המזומן הפנוי (%.0f ₪) לא מכסה את העלות. התשלום של הלקוח עוד לא הגיע לבנק" % self.c.cash())
            inputs = [{"key": "supplier_ref", "label": "מספר משלוח או סימון שלך" if own else "מספר ההזמנה אצל הספק", "required": True}, {"key": "cost_usd", "label": "עלות המוצר והמשלוח, בדולרים" if own else "כמה שילמת, בדולרים", "type": "number", "value": q["usd"], "required": True}] if sup.manual else []
            why = "עלות %.2f$ כולל משלוח. רווח צפוי מההזמנה לפני פרסום: %.0f ₪." % (q["usd"], profit)
            if sup.manual:
                why += " %s אל: %s, %s, %s, מיקוד %s, טל' %s." % ("לארוז ולשלוח %d יח'" % o["units"] if own else "להזמין %d יח' בכתובת %s" % (o["units"], s["url"]), o["name"], o["address"], o["city"], o["zip"], o["phone"])
            self.c.propose("supplier_order", ("משלוח מהמלאי שלך עבור %s: %d יח', %.0f ₪" if own else "הזמנה מהספק עבור %s: %d יח', %.0f ₪") % (o["id"], o["units"], cost), " ".join(warn + [why]),
                           {"order": o["id"], "usd": q["usd"]}, cost, "supply:" + o["id"], "fulfil", inputs, days=10, force_ask=bool(warn))

    def tracking(self):
        ship = self.c.config()["ship"]
        for o in self.c.q("select * from orders where status in('ordered','shipped')"):
            sup = connect.supplier_for(self.c, self.product_of(o["product"])["supplier"])
            t = sup.track(o)
            if o["status"] == "ordered" and t["tracking"]:
                self.shipped(o, t["tracking"], t["carrier"])
            elif o["status"] == "ordered" and sup.manual and self.c.now() - o["ordered_at"] > 3 * DAY:
                self.c.propose("add_tracking", "מה מספר המעקב של %s?" % o["id"], "עברו 3 ימים מההזמנה אצל הספק (%s). אחרי ההזנה הלקוח יקבל מייל." % o["supplier_ref"], {"order": o["id"]}, 0, "track:" + o["id"], "tracking",
                               [{"key": "tracking", "label": "מספר מעקב", "required": True}], days=30)
            elif o["status"] == "shipped" and t["delivered"]:
                self.delivered(o["id"])
            elif self.c.now() - o["paid_at"] > ship["late_after_days"] * DAY and self.c.once("late:" + o["id"]):
                self.c.log("tracking", "critical", "ההזמנה %s מאחרת: עברו יותר מ־%d ימים" % (o["id"], ship["late_after_days"]), "order:" + o["id"])
                self.mail(o, "late", "עדכון על הזמנה %s" % o["id"], "החבילה מתעכבת מעבר לזמן שכתבנו. אנחנו בודקים את זה מול הספק. אם לא נוח לך לחכות, אפשר לענות למייל הזה ולבקש ביטול מלא, ללא דמי ביטול.", agent="tracking")

    def shipped(self, o, number, carrier=""):
        self.c.x("update orders set status='shipped', tracking=?, carrier=?, shipped_at=? where id=? and status='ordered'", number, carrier, self.c.now(), o["id"])
        self.c.log("tracking", "info", "החבילה של %s יצאה, מעקב %s" % (o["id"], number), "order:" + o["id"])
        self.mail(o, "shipped", "הזמנה %s בדרך" % o["id"], "החבילה יצאה. מספר המעקב: %s\nאפשר לעקוב כאן: https://t.17track.net/he#nums=%s" % (number, urllib.parse.quote(number)), agent="tracking")

    def delivered(self, oid):
        if self.c.x("update orders set status='delivered', delivered_at=? where id=? and status in('ordered','shipped')", self.c.now(), oid).rowcount:
            o = self.c.one("select * from orders where id=?", oid)
            self.c.log("tracking", "info", "הזמנה %s נמסרה" % oid, "order:" + oid)
            self.mail(o, "delivered", "הזמנה %s הגיעה" % oid, "לפי חברת השילוח החבילה נמסרה. אם משהו לא תקין, או שלא קיבלת אותה, אפשר לענות למייל הזה.", agent="tracking")

    def refund_for(self, o, intent):
        """(amount, why, sure). The amount comes from the store's rules, never from the message."""
        left = round(o["total"] - o["refunded"], 2)
        late = o["paid_at"] and not o["delivered_at"] and self.c.now() - o["paid_at"] > self.c.config()["ship"]["late_after_days"] * DAY
        if o["status"] == "paid":
            return left, "המוצר עוד לא הוזמן מהספק, לכן ההחזר מלא", True
        if intent == "damaged" or late:
            return left, ("הלקוח מדווח על פגם או טעות. לבקש תמונה לפני האישור" if intent == "damaged" else "ההזמנה מאחרת") + ". ההחזר מלא, בלי דמי ביטול", False
        if o["delivered_at"] and self.c.now() - o["delivered_at"] > self.c.config()["store"]["returns_days"] * DAY:
            return 0, "", False
        fee = min(0.05 * o["total"], 100)
        return round(left - fee, 2), "ביטול בתוך 14 יום. ירדו דמי ביטול של %.2f ₪. לאשר אחרי שהמוצר חזר או כשברור שהוא חוזר" % fee, False

    def support(self):
        box = connect.get(self.c, "mail")
        if not box:
            return
        for m in box.fetch():
            self.c.x("insert or ignore into messages(ts,ext,email,subject,body,status) values(?,?,?,?,?,'new')", self.c.now(), m["ext"], m["email"], m["subject"][:200], m["body"])
        box.done()
        for m in self.c.q("select * from messages where status='new'"):
            self.answer(m)

    def answer(self, m):
        text = m["subject"] + "\n" + m["body"]
        # an order is matched only when the sender is the person who placed it
        mine = self.c.q("select * from orders where lower(email)=lower(?) and status not in('new','abandoned') order by ts desc", m["email"])
        o = next((x for x in mine if x["id"] in text.upper()), mine[0] if mine else None)
        intent = next((k for k, rx in INTENTS if re.search(rx, text, re.I)), "other")
        self.c.x("update messages set status='open', order_id=?, intent=? where id=?", o and o["id"], intent, m["id"])
        self.c.log("support", "info", "פנייה מ%s: %s" % (o["name"] if o else m["email"], (m["subject"] or m["body"])[:80]), "message:%s" % m["id"])
        who = o or {"name": "", "email": m["email"]}
        sub = "Re: " + re.sub(r"[\r\n]+", " ", m["subject"] or "הפנייה שלך")
        tag, kw = "msg%s" % m["id"], {"msg": m["id"], "reply_to": m["ext"]}
        busy = self.c.val("select count(*) from messages where email=? and ts>?", m["email"], self.c.now() - DAY) > 5
        if o and intent == "where":
            days = int((self.c.now() - o["paid_at"]) / DAY)
            body = {"paid": "ההזמנה %s התקבלה לפני %d ימים ונמצאת בטיפול. נשלח מספר מעקב כשהיא תצא." % (o["id"], days),
                    "ordered": "ההזמנה %s הוזמנה מהספק ונארזת. נשלח מספר מעקב כשהיא תצא." % o["id"],
                    "shipped": "ההזמנה %s בדרך. מספר המעקב: %s\nhttps://t.17track.net/he#nums=%s" % (o["id"], o["tracking"], o["tracking"]),
                    "delivered": "לפי חברת השילוח ההזמנה %s נמסרה. אם היא לא אצלך, נשמח לדעת ונבדוק מולם." % o["id"],
                    "refunded": "על ההזמנה %s בוצע החזר של %.2f ₪. הזיכוי מופיע בדרך כלל בפירוט האשראי הקרוב." % (o["id"], o["refunded"])}[o["status"]]
            return self.mail(who, tag, sub, body, **kw, reason="הלקוח שאל איפה ההזמנה. התשובה בנויה מנתוני ההזמנה בלבד.", force=busy)
        if o and intent in ("cancel", "damaged") and o["status"] != "refunded":
            amount, why, sure = self.refund_for(o, intent)
            if amount > 0:
                self.c.x("update actions set dedupe=null where dedupe=? and status in('rejected','expired','closed')", "refund:" + o["id"])
                aid = self.c.propose("refund", "החזר של %.2f ₪ ל%s על הזמנה %s" % (amount, o["name"], o["id"]), why + ". ההודעה: \"%s\"" % m["body"][:300], {"order": o["id"], "amount": amount},
                                     amount, "refund:%s" % o["id"], "support", [{"key": "amount", "label": "סכום ההחזר", "type": "number", "value": amount, "required": True}], days=12, force_ask=not sure)
                if aid:
                    for s in self.c.q("select id from actions where dedupe=? and status='pending'", "supply:" + o["id"]):
                        self.c.decide(s["id"], False, "system")
                ask = "קיבלנו את הדיווח. אפשר לשלוח תמונה של המוצר בתשובה למייל הזה? זה יזרז את הטיפול." if intent == "damaged" else "קיבלנו את בקשת הביטול והיא בטיפול. נעדכן במייל כשהיא תושלם."
                return self.mail(who, tag, sub, "בקשר להזמנה %s: %s" % (o["id"], ask), **kw, reason="אישור קבלה בלבד. ההחזר עצמו מחכה להחלטה.", force=busy)
        draft = brain.ask(self.c, "נסח תשובה קצרה ללקוח. אם חסר מידע, שאל שאלה אחת. בלי פתיחת שלום ובלי חתימה.",
                          {"הודעת הלקוח": text[:3000], "הזמנה": o and {k: o[k] for k in ("id", "status", "tracking", "total")},
                           "שאלות ותשובות": self.c.product()["copy"]["faq"], "מפרט": self.c.product()["copy"]["specs"], "מדיניות": "ביטול תוך 14 יום מהקבלה; דמי ביטול 5% או 100 ש\"ח לפי הנמוך; פגם או איחור: החזר מלא"},
                          {"reply": "התשובה ללקוח"})
        body = (draft or {}).get("reply") or "קיבלנו את ההודעה ונחזור אליך בהקדם."
        note = "הלקוח כתב: \"%s\". " % m["body"][:400] + ("ניסוח של המודל. לקרוא לפני אישור." if draft else "אין תשובה מוכנה לשאלה הזאת. אפשר לכתוב כאן תשובה.")
        full = "שלום%s,\n\n%s\n\n%s" % (" " + o["name"].split(" ")[0] if o else "", body, self.c.config()["store"]["name"])
        self.mail(who, tag, sub, body, kind="reply_free", **kw, title="תשובה ל%s: %s" % (o["name"] if o else m["email"], (m["subject"] or "")[:60]), reason=note,
                  inputs=[{"key": "body", "label": "התשובה", "type": "text", "value": full, "required": True}], force=busy)

    # ads
    def ad_result(self, ad):
        r = self.c.one("select count(*) n, coalesce(sum(total-refunded),0) rev from orders where ad=? and status in" + PAID, str(ad["id"]))
        return r["n"], r["rev"]

    def margin(self, p=None):
        """Share of the price left after goods, shipping, fees and VAT, for the default option."""
        p, cfg = p or self.c.product(), self.c.config()
        r = next(x for x in launch.numbers(cfg, p) if x["id"] == p["default_option"])
        return r["profit"] if cfg["business"]["vat_status"] == "patur" else r["profit_if_vat_dealer"], r["price"]

    def ads(self):
        net, lim, p = connect.get(self.c, "ads"), self.c.get("limits"), self.c.product()
        if not net:
            return
        live = self.c.q("select * from ads where status='live'")
        waiting = lambda: sum(json.loads(x["payload"])["budget"] for x in self.c.q("select payload from actions where kind='ad_launch' and status in('pending','approved','running','unsure')"))
        broke = self.c.cash() < 0
        profit, price = self.margin()
        even = price / profit if profit > 0 else 99
        for a in live:
            s = net.stats(a)
            if s["spend"] > a["spend"]:
                self.c.book("ads", -(s["spend"] - a["spend"]), "ad:%s:%.2f" % (a["id"], s["spend"]), a["name"])
            self.c.x("update ads set spend=?, clicks=?, impressions=? where id=?", max(s["spend"], a["spend"]), s["clicks"], s["impressions"], a["id"])
            a["spend"] = max(s["spend"], a["spend"])
            n, rev = self.ad_result(a)
            roas = rev / a["spend"] if a["spend"] else 0
            # the last week decides, so an ad that used to work is stopped when it stops working
            week = self.c.now() - 7 * DAY
            s7 = -self.c.val("select sum(amount) from ledger where kind='ads' and ref like ? and ts>?", "ad:%s:%%" % a["id"], week)
            r7 = self.c.val("select sum(total-refunded) from orders where ad=? and paid_at>? and status in" + PAID, str(a["id"]), week)
            roas7 = r7 / s7 if s7 else 0
            if broke:
                self.c.propose("ad_pause", "עצירת המודעה \"%s\"" % a["name"], "המזומן הפנוי נגמר (%.0f ₪). המכירות כבר נרשמו, אבל הכסף עוד לא הגיע לבנק. עוצרים עד שיגיע." % self.c.cash(), {"ad": a["id"]}, 0, "pause:%s:%s" % (a["id"], self.c.day()), "ads")
            elif (n == 0 and a["spend"] >= 1.5 * profit) or (s7 >= 3 * profit and roas7 < even):
                self.c.propose("ad_pause", "עצירת המודעה \"%s\"" % a["name"], "בשבוע האחרון הוציאה %.0f ₪ והכניסה %.0f ₪, יחס של %.2f. כדי לא להפסיד צריך לפחות %.2f." % (s7, r7, roas7, even), {"ad": a["id"]}, 0, "pause:%s:%s" % (a["id"], self.c.day()), "ads")
            elif n >= 5 and min(roas, roas7) >= max(lim["target_roas"], even * 1.15) and self.c.now() - a["ts"] > 3 * DAY:
                new = round(min(a["budget"] * 1.2, lim["ads_daily"] - waiting() - sum(x["budget"] for x in live if x["id"] != a["id"])))
                if new > a["budget"] and self.c.cash() > lim["cash_reserve"] and self.c.once("scale:%s" % a["id"], 3):
                    self.c.propose("ad_budget", "הגדלת התקציב של \"%s\" מ־%.0f ל־%.0f ₪ ליום" % (a["name"], a["budget"], new), "בשבוע האחרון החזירה %.2f על כל שקל. סך הכול %d הזמנות." % (roas7, n), {"ad": a["id"], "budget": new}, new - a["budget"], None, "ads")
        open_ = self.c.q("select payload from actions where kind='ad_launch' and status in('pending','approved','running','unsure')")
        used = sum(a["budget"] for a in live if a["status"] == "live") + sum(json.loads(x["payload"])["budget"] for x in open_)
        used += self.c.val("select sum(amount) from actions where kind='ad_budget' and status in('pending','approved')")
        if self.blockers() or len(live) + len(open_) >= lim["active_ads"] or used + lim["ad_start"] > lim["ads_daily"]:
            return
        if not p.get("creatives"):
            if self.c.once("noimg:" + p["id"], 7):
                self.c.log("ads", "warn", "אין תמונות למוצר, ולכן אין מודעות ופוסטים. אפשר להעלות תמונות בלשונית החנות")
            return
        if self.c.cash() < lim["cash_reserve"] + 7 * lim["ad_start"]:
            if self.c.once("lowcash", 3):
                self.c.log("ads", "warn", "לא מציע מודעות חדשות: המזומן הפנוי %.0f ₪ קרוב לרזרבה של %.0f ₪" % (self.c.cash(), lim["cash_reserve"]))
            return
        idea = self.fresh("ads", "ad_launch", "כתוב מודעה חדשה לפייסבוק ואינסטגרם, בזווית שונה מהקודמות.", {"title": "שם קצר, עד 30 תווים", "text": "טקסט המודעה, עד 200 תווים"}, (40, 300))
        if idea:
            i, (name, text) = idea
            imgs = p["creatives"]
            self.c.propose("ad_launch", "מודעה חדשה: \"%s\", %.0f ₪ ליום" % (name, lim["ad_start"]), "%s המודעה תיעצר לבד אחרי כ־%.0f ₪ בלי מכירה." % (text, 1.5 * profit),
                           {"name": name, "text": text, "image": imgs[i % len(imgs)], "budget": lim["ad_start"], "product": p["id"]}, lim["ad_start"], "ad:%s:%d" % (p["id"], i), "ads")

    def fresh(self, bank, kind, task, fields, limits):
        """Next unused idea: first the prepared bank, then the model. Returns (index, [texts]) or None."""
        p = self.c.product()
        prefix = "%s:%s:" % ({"ad_launch": "ad", "site_copy": "copy", "social_post": "post"}[kind], p["id"])
        n = self.c.val("select count(*) from actions where dedupe like ?", prefix + "%")
        ready = (p.get("bank") or {}).get(bank) or []
        if n < len(ready):
            return n, ready[n] if isinstance(ready[n], list) else [ready[n]]
        old = [json.loads(r["payload"]) for r in self.c.q("select payload from actions where dedupe like ? order by id desc limit 8", prefix + "%")]
        out = brain.ask(self.c, task, {"מוצר": {"name": p["name"], "copy": p["copy"]}, "כבר היו": old}, fields)
        vals = out and [brain.clean(v, l) for v, l in zip(out.values(), limits)]
        if vals and all(vals):
            return n, vals
        if self.c.once("empty:" + prefix, 7):
            self.c.log("content", "warn", "נגמרו הרעיונות המוכנים (%s). חיבור מודל AI ייצור חדשים." % {"ads": "מודעות", "headlines": "כותרות", "posts": "פוסטים"}[bank])
        return None

    def content(self):
        if self.c.get("connectors")["social"] == "off" or self.blockers() or not self.c.product().get("creatives"):
            return
        last = self.c.one("select max(ts) t from posts")["t"] or 0
        if self.c.now() - last < 2 * DAY or self.c.one("select 1 from actions where kind='social_post' and status in('pending','approved','running')"):
            return
        idea = self.fresh("posts", "social_post", "כתוב פוסט קצר ומועיל לאינסטגרם, בלי לדחוף מכירה.", {"text": "הפוסט, עד 300 תווים"}, (400,))
        if idea:
            p, (i, (text,)) = self.c.product(), idea
            imgs = p["creatives"]
            self.c.propose("social_post", "פוסט: " + text[:60], text, {"text": text, "image": imgs[i % len(imgs)], "product": p["id"]}, 0, "post:%s:%d" % (p["id"], i), "content")

    # store upgrades
    def variant_stats(self, v):
        return (self.c.val("select count(distinct visitor) from events where type='view' and variant=?", v["id"]),
                self.c.val("select count(*) from orders where variant=? and status in" + PAID, v["id"]))

    def experiments(self):
        p = self.c.product()
        vs = self.variants(p["id"])
        ctl, ch = next(v for v in vs if v["status"] == "control"), next((v for v in vs if v["status"] == "challenger"), None)
        if ch:
            # same period for both, or an old control would be judged on another season
            stat = lambda v: (self.c.val("select count(distinct visitor) from events where type='view' and variant=? and ts>=?", v["id"], ch["ts"]),
                              self.c.val("select count(*) from orders where variant=? and ts>=? and status in" + PAID, v["id"], ch["ts"]))
            (n0, k0), (n1, k1) = stat(ctl), stat(ch)
            age = (self.c.now() - ch["ts"]) / DAY
            if min(n0, n1) < 300 or age < 7:
                return
            rnd = random.Random(1)
            win = sum(rnd.betavariate(1 + k1, 1 + max(n1 - k1, 0)) > rnd.betavariate(1 + k0, 1 + max(n0 - k0, 0)) for _ in range(4000)) / 4000
            facts = "%d מתוך %d מול %d מתוך %d" % (k1, n1, k0, n0)
            if win >= 0.95:
                self.c.x("update variants set status='old' where id=?", ctl["id"])
                self.c.x("update variants set status='control', note=? where id=?", "ניצח: " + facts, ch["id"])
                self.c.log("experiments", "info", "כותרת חדשה ניצחה ונשארת באתר: \"%s\". %s" % (ch["headline"], facts))
            elif win <= 0.1 or age > 30:
                self.c.x("update variants set status='lost', note=? where id=?", facts, ch["id"])
                self.c.log("experiments", "info", "הכותרת \"%s\" לא שיפרה ויורדת. %s" % (ch["headline"], facts))
            return
        if self.c.one("select 1 from actions where kind='site_copy' and status in('pending','approved','running')") or self.blockers():
            return
        idea = self.fresh("headlines", "site_copy", "כתוב כותרת ראשית ותת-כותרת חדשות לדף המוצר, בזווית אחרת. הכותרת מופיעה ענקית.", {"headline": "2 עד 5 מילים, עד 28 תווים", "subhead": "עד 140 תווים"}, (70, 170))
        if idea:
            i, (h, s) = idea
            self.c.propose("site_copy", "ניסוי כותרת: \"%s\"" % h, "חצי מהמבקרים יראו אותה. היא תישאר רק אם תמכור יותר.", {"headline": h, "subhead": s, "product": p["id"]}, 0, "copy:%s:%d" % (p["id"], i), "experiments")

    # market
    def health_of(self, p):
        """0 to 100: is this product still worth the ad money? Built only from the store's own numbers."""
        now, pid = self.c.now(), p["id"]
        since = self.c.val("select since from products where id=?", pid) or now
        sold = lambda a, b: self.c.val("select count(*) from orders where product=? and status in" + PAID + " and paid_at>=? and paid_at<?", pid, now - a * DAY, now - b * DAY)
        age = (now - since) / DAY
        best = max([sold(7 * (i + 1), 7 * i) for i in range(1, max(2, min(8, int(age // 7))))] or [0])
        week, m30 = sold(7, 0), sold(30, 0)
        gross = self.c.val("select sum(l.amount) from ledger l join orders o on o.id=l.ref where o.product=? and l.ts>? and l.kind!='ads'", pid, now - 14 * DAY)
        ads = self.c.val("select sum(l.amount) from ledger l join ads a on l.ref like 'ad:'||a.id||':%' where a.product=? and l.kind='ads' and l.ts>?", pid, now - 14 * DAY)
        back = self.c.val("select count(*) from orders where product=? and refunded>0 and paid_at>?", pid, now - 30 * DAY)
        season = p.get("season")
        off, bad = bool(season and int(time.strftime("%m", time.localtime(now))) not in season), m30 >= 10 and back / m30 > 0.1
        cold = [w for w, x in (("המכירות ירדו ל־%d%% מהשיא" % (100 * week / best if best else 0), best >= 5 and week < 0.4 * best), ("הפרסום עולה יותר ממה שהמוצר מכניס", ads < 0 and gross + ads < 0),
                               ("העונה נגמרה", off and week < 0.7 * best), ("יותר מ־10% מההזמנות מוחזרות", bad)) if x]
        parts = {"trend": round(40 * min(1, week / best)) if best else 20, "profit": 30 if gross + ads > 0 else (10 if gross == 0 and ads == 0 else 0),
                 "refunds": 0 if bad else 15, "season": 0 if off else 15}
        return sum(parts.values()), {**parts, "cold": cold, "week": week, "best": best, "profit14": round(gross + ads), "age": int(age)}

    def scan(self, sup):
        """Today's snapshot of what other shops are adding. With a model, the search words follow the niche, the season and past results."""
        mk = self.c.get("market")
        if self.c.once("words", 7):
            tried = self.c.q("select name, status, score, why from products order by since desc limit 6")
            out = brain.ask(self.c, "הצע 5 ביטויי חיפוש באנגלית למוצרים קטנים, קלים ולא שבירים, שיכולים להימכר בישראל בעונה הקרובה. מופרדים בפסיקים.",
                            {"נישה": mk["niche"] or "חופשי", "חודש": time.strftime("%m", time.localtime(self.c.now())), "כבר חיפשנו": mk["keywords"] + mk["auto"], "מוצרים קודמים ותוצאות": tried}, {"words": "ביטויים, מופרדים בפסיקים"})
            words = [w.strip().lower() for w in (out or {}).get("words", "").split(",") if re.fullmatch(r"[a-zA-Z][\w '-]{2,40}", w.strip())][:5]
            if words:
                mk["auto"] = words
                self.c.set("market", mk)
                self.c.log("market", "info", "השבוע מחפשים גם: " + ", ".join(words))
        day = self.c.day()
        for w in (mk["keywords"] + mk["auto"]) or [""]:
            for r in sup.search(w):
                self.c.x("insert or replace into signals values(?,?,?,?,?)", "item:" + r["key"], day, r["listed"], r["name"], json.dumps(r))

    def founder(self):
        """No store yet: find a product, name the shop, write it, and ask once before opening."""
        c = self.c
        if c.product() or c.one("select 1 from actions where kind='store_open' and status in('pending','approved','running')"):
            return
        sup = connect.get(c, "supplier")
        writer = c.demo or c.get("connectors")["brain"] not in ("none", "off")
        if sup.manual or not writer:
            if c.once("nofounder", 1):
                c.log("founder", "warn", "כדי שאמצא מוצר ואבנה חנות לבד צריך לחבר ספק עם API ומודל AI. אפשר גם להזין מוצר ידנית בלשונית החנות")
            return
        self.scan(sup)
        cand = self.candidates(sup)
        c.log("founder", "info", "נבדקו %d מוצרים. המובילים: %s" % (c.val("select count(distinct key) from signals where key like 'item:%'"), "; ".join(x["name"] for x in cand[:3]) or "אין"))
        new = self.package(sup, cand)
        if new:
            self.offer(new)

    def offer(self, new, why=""):
        """Turn a finished product package into one request: open the first store, or switch."""
        c, old = self.c, self.c.product()
        num = next(r for r in launch.numbers(c.config(), new) if r["id"] == new["default_option"])
        facts = "%s %s. מחיר %.0f ₪, רווח צפוי להזמנה לפני פרסום %.0f ₪. עמוד הספק: %s" % (why, new.get("why", "").rstrip("."), num["price"], num["profit"], new["supplier"]["url"])
        check = [{"key": "checked", "label": "בדקתי את עמוד הספק: המוצר, המחיר והמשלוח לישראל נכונים", "type": "check", "required": True}]
        if old:
            return c.propose("product_switch", "מעבר למוצר חדש: " + new["name"], facts.strip(" ."), {"product": new, "from": old["id"]}, 0, None, "market", check, days=7)
        name = {"key": "brand", "label": "שם החנות", "value": c.config()["store"]["name"] or new.get("brand", ""), "required": True}
        return c.propose("store_open", "בניית חנות: " + new["name"], facts.strip(" ."), {"product": new}, 0, None, "founder", [name] + check, days=30)

    def market(self):
        p, sup, mk = self.c.product(), connect.get(self.c, "supplier"), self.c.get("market")
        self.scan(sup)
        day = self.c.day()
        if not self.c.demo:
            for url in mk["watch"]:
                try:
                    new = [x for x in http("GET", url.rstrip("/") + "/products.json?limit=50", timeout=20)["products"]]
                    self.c.x("insert or replace into signals values(?,?,?,?,?)", "shop:" + url, day, len(new), url, json.dumps([[x["title"], x["published_at"]] for x in new[:8]], ensure_ascii=False))
                    seen = set(self.c.get("shop:" + url, []))
                    fresh = [x["title"] for x in new if str(x["id"]) not in seen]
                    if seen and fresh:
                        self.c.log("market", "info", "מוצר חדש אצל מתחרה %s: %s" % (urllib.parse.urlparse(url).netloc, ", ".join(fresh[:3])))
                    self.c.set("shop:" + url, [str(x["id"]) for x in new])
                except Exception as e:
                    if self.c.once("shopfail:" + url, 7):
                        self.c.log("market", "warn", "לא הצלחתי לקרוא את %s: %s" % (url, str(e)[:80]))
        score, facts = self.health_of(p)
        why = "מכירות בשבוע: %d (שיא: %d). רווח ב־14 ימים אחרי פרסום: %d ₪." % (facts["week"], facts["best"], facts["profit14"])
        self.c.x("update products set score=?, why=? where id=?", score, why, p["id"])
        cold = self.c.get("cold", {})
        cold = {p["id"]: cold.get(p["id"], 0) + 1} if facts["cold"] and facts["age"] >= self.c.get("limits")["switch_min_days"] else {}
        self.c.set("cold", cold)
        if not cold:
            return
        self.c.log("market", "warn", "המוצר מתקרר, יום %d ברצף: %s. %s" % (cold[p["id"]], ", ".join(facts["cold"]), why))
        if cold[p["id"]] < 5 or self.busy or self.c.one("select 1 from actions where kind='product_switch' and status in('pending','approved','running')") or not self.c.once("switch", 10):
            return
        cand = self.candidates(sup)

        def go():
            new = self.package(sup, cand)
            if new:
                self.offer(new, why)
            else:
                top = "; ".join("%s (%s, %.2f$)" % (x["name"], x["why"], x["usd"]) for x in cand[:3]) or "אין עדיין נתונים. צריך לחבר ספק עם API"
                self.c.log("market", "critical", "כדאי להחליף מוצר. המועמדים שעולים הכי מהר: " + top)
        if self.c.demo or self.c.get("connectors")["brain"] in ("none", "off"):
            go()
        else:
            self.aside("בניית מוצר מחליף", go)

    def candidates(self, sup):
        """Products that more and more shops are adding. With a week of snapshots it is measured growth, before that it is shops per day since the item appeared."""
        avoid = re.compile("|".join(self.c.config()["niche"]["avoid"] + ["medicine", "vitamin", "battery", "heating", "disney", "pokemon", "nike", "apple", "lego"]), re.I)
        out = []
        for r in self.c.q("select key, max(day) last, min(day) first from signals where key like 'item:%' and day>=? group by key", self.c.day(self.c.now() - 28 * DAY)):
            if r["last"] < self.c.day(self.c.now() - 2 * DAY):
                continue
            a, b = (self.c.one("select * from signals where key=? and day=?", r["key"], d) for d in (r["first"], r["last"]))
            d = json.loads(b["data"])
            if not 2 <= d["usd"] <= 15 or b["value"] < 20 or avoid.search(d["name"]) or self.c.one("select 1 from products where id=?", d["key"]):
                continue
            days = (time.mktime(time.strptime(r["last"], "%Y-%m-%d")) - time.mktime(time.strptime(r["first"], "%Y-%m-%d"))) / DAY
            if days >= 7:
                g = b["value"] / max(a["value"], 20) - 1
                if g > 0.05:
                    out.append({**d, "rank": 1 + g, "why": "מספר החנויות שמוכרות אותו עלה ב־%.0f%% ב־%d ימים" % (100 * g, days)})
            elif d.get("born"):
                per = b["value"] / max(7, (self.c.now() - d["born"]) / DAY)
                out.append({**d, "rank": per / (1 + per), "why": "%.1f חנויות ביום הוסיפו אותו מאז שהופיע אצל הספק" % per})
        return sorted(out, key=lambda x: -x["rank"])

    def package(self, sup, cand):
        """The first candidate that can really be shipped to Israel at a margin, written up as a full product page."""
        if hasattr(sup, "package"):
            return sup.package(cand)
        if self.c.get("connectors")["brain"] in ("none", "off"):
            return None
        for x in cand[:5]:
            try:
                d = sup.detail(x["key"])
                v = min(d["variants"], key=lambda z: z["usd"])
                s = {"id": x["key"], "url": "https://cjdropshipping.com/product/-p-%s.html" % x["key"], "cj_vid": v["vid"], "cj_logistic": ""}
                q = sup.quote(s, 1)
            except (Refused, ValueError):
                continue
            s.update(cj_logistic=q["ship"], unit_usd=v["usd"], ship_usd_est=round(q["usd"] - v["usd"], 2), free_ship_over_usd=1e9)
            if q["usd"] <= 20 and (q["stock"] or 0) >= 50:
                new = self.write_up(x["key"], d["name"], v["name"], s, self.fetch_images(x["key"], d["images"][:3]), x["why"])
                if new:
                    return new
        return None

    def own_product(self, b, photos):
        """A product the owner brought: read its page, look at the pictures, understand it, and only then write and build. Ends in a request."""
        c, page, url, name = self.c, {}, str(b.get("url") or "").strip(), str(b.get("name") or "").strip()[:120]
        own, facts = bool(b.get("own")), str(b.get("details") or "").strip()[:800]
        s = {"id": "", "url": url, "cj_vid": str(b.get("cj_vid") or "").strip()[:60], "cj_logistic": "", "unit_usd": float(b.get("usd") or 0), "ship_usd_est": float(b.get("ship") or 0), "free_ship_over_usd": 1e9}
        pid = "m" + hashlib.sha1((url or name + str(c.now())).encode()).hexdigest()[:10]
        fx = c.config()["fx"]["usd_ils"]
        if own:
            s.update(own=True, days=[1, 5])
        if b.get("money") == "ILS":
            s["unit_usd"], s["ship_usd_est"] = round(s["unit_usd"] / fx, 2), round(s["ship_usd_est"] / fx, 2)
        cj = re.search(r"cjdropshipping\.com/.*?-p-([\w-]+)\.html", url)
        links, public = [], bool(b.get("rights"))
        if cj and c.get("connectors")["supplier"] == "cj" and not own:  # the supplier's own data: exact variant, price and shipping
            d = connect.get(c, "supplier").detail(cj[1])
            v = next((x for x in d["variants"] if x["vid"] == s["cj_vid"]), None) or min(d["variants"], key=lambda z: z["usd"])
            s["cj_vid"] = v["vid"]
            q = connect.get(c, "supplier").quote(s, 1)
            s.update(cj_logistic=q["ship"], unit_usd=v["usd"], ship_usd_est=round(q["usd"] - v["usd"], 2))
            page, links, public = {"name": d["name"], "text": v["name"]}, d["images"][:4], True
        elif url:
            try:
                page = product_page.read(url)
                links = page["images"][:4]
                if not s["unit_usd"] and page["price"] and page["currency"] in ("USD", "ILS"):
                    s["unit_usd"] = round(page["price"] / (fx if page["currency"] == "ILS" else 1), 2)
            except product_page.Unreadable as e:
                if not photos:
                    raise Refused("%s. בינתיים אפשר לשמור תמונות מהעמוד ולצרף אותן לטופס" % e)
                c.log("founder", "info", "עמוד הספק לא נקרא (%s). ממשיך לפי התמונות והפרטים שלך" % e)
        refs = self.save_refs(pid, photos, links if not photos else [])
        name = name or page.get("name", "")
        if not name:
            raise Refused("צריך לכתוב מה המוצר")
        if not 0 < s["unit_usd"] < 200:
            raise Refused("צריך את העלות של יחידה: היא לא הופיעה בעמוד")
        if not refs:
            raise Refused("צריך לפחות תמונה אחת של המוצר, JPG או PNG")
        imgs = []
        if public:  # pictures the owner may publish; anything else is only looked at
            os.makedirs(os.path.join(c.dir, "creatives"), exist_ok=True)
            for p in refs:
                imgs.append(os.path.basename(p))
                with open(p, "rb") as f, open(os.path.join(c.dir, "creatives", imgs[-1]), "wb") as g:
                    g.write(f.read())
        new = self.write_up(pid, name, page.get("name") if page.get("name") != name else "", s, imgs, "המוצר נבחר על ידך", refs, " ".join(x for x in (facts, page.get("text", "")) if x))
        if not new:
            raise Refused("המודל לא הפיק דף תקין. לנסות שוב, או להוסיף פרטים על המוצר")
        if not new.get("model") and not imgs:
            raise Refused("לא הצלחתי לבנות מודל תלת־ממד שדומה למוצר, ואין תמונות שמותר לפרסם. צריך להעלות תמונות משלך ולסמן שמותר להשתמש בהן")
        self.offer(new)

    def save_refs(self, pid, photos, links):
        """Pictures to study, kept outside the public folder."""
        d, out = os.path.join(self.c.dir, "refs"), []
        os.makedirs(d, exist_ok=True)
        for u in links:
            try:
                photos = photos + [product_page.picture(u)[0]]
            except product_page.Unreadable:
                pass
        for raw in photos[:4]:
            ext = next((e for sig, e in product_page.KINDS if raw.startswith(sig)), None)
            if ext and len(raw) <= 8_000_000:
                out.append(os.path.join(d, "%s-%s%s" % (pid, hashlib.sha1(raw).hexdigest()[:8], ext)))
                with open(out[-1], "wb") as f:
                    f.write(raw)
        return out

    def study(self, name, facts, refs):
        """What the pictures really show. The page may only claim what is written here or in the supplier's facts."""
        return refs and brain.ask(self.c, "אלה תמונות של מוצר אחד. נתח אותו כמו מעצב מוצר. רק מה שרואים או מה שכתוב בעובדות; מה שלא בטוח כתוב תחת doubts.", {"name": name, "facts": facts}, {
            "what": "מה המוצר ולמה הוא משמש, משפט אחד", "parts": "כל החלקים הנראים, מלמעלה למטה: צורה, מיקום וגודל יחסי", "size": "יחסי מידות: רוחב, גובה, עומק. מידות אמיתיות רק אם הן כתובות",
            "materials": "החומר והגימור של כל חלק", "colors": "צבע hex מדויק של כל חלק כפי שהוא נראה באור לבן", "marks": "שם מותג או דגם של יצרן, לוגו או דמות מוכרת, בתמונות, בשם או בעובדות. רק השמות, או none", "doubts": "מה לא ברור מהתמונות"}, brain.pictures(refs)) or None

    def write_up(self, pid, name, variant, s, imgs, why="", refs=(), facts=""):
        """The model looks at the product, writes the page and builds it in 3D; prices come from the cost formula, and every text passes the claims filter."""
        refs = list(refs) or [self.c.image(x) for x in imgs]
        seen = self.study(name, facts, refs)
        cfg = self.c.config()
        F = {"brand": "שם קצר ומקורי לחנות בעברית, לא שם של מותג קיים", "theme": "העיצוב שמתאים למוצר. להחזיר רק את השם באנגלית: " + "; ".join("%s (%s)" % x for x in THEMES.items()), "months": "מספרי החודשים שבהם המוצר רלוונטי, בפסיקים, או all",
             "name": "שם המוצר בעברית", "headline": "כותרת ענקית למסך הפתיחה: 2 עד 4 מילים, עד 24 תווים", "subhead": "משפט אחד, עד 110 תווים", "how_title": "כותרת איך זה עובד", "how_note": "הסתייגות כנה אחת", "use_title": "כותרת שימושים, עד 24 תווים"}
        for k, n, txt in (("how", 3, "איך זה עובד"), ("use", 4, "שימוש"), ("ad", 3, "מודעה"), ("faq", 3, "שאלה נפוצה")):
            for i in range(1, n + 1):
                F["%s%d_t" % (k, i)], F["%s%d_b" % (k, i)] = txt + (": כותרת, עד 20 תווים" if k in ("how", "use") else ": כותרת"), txt + ": טקסט, עד 180 תווים"
        t = brain.ask(self.c, "כתוב דף מוצר מלא בעברית. רק עובדות שמופיעות בנתונים. אל תמציא מידות, חומרים או תוצאות, ואל תעתיק משפטים מהספק. seen הוא מה שנראה בתמונות: להשתמש בו כדי לתאר את המוצר הזה דווקא, לא כדי לטעון על חומר שלא כתוב ב־facts. בלי שמות מותגים."
                      + (" המוצר נשלח מישראל." if s.get("own") else ""), {"name": name, "variant": variant, "facts": facts[:2500], "seen": seen and {k: v for k, v in seen.items() if k != "colors"}}, F)
        t = t and {k: brain.clean(z, 220) for k, z in t.items()}
        if not t or not all(t.values()):
            self.c.log("market", "warn", "הטקסט למוצר \"%s\" לא עבר את הבדיקות. מנסה מוצר אחר" % name[:60])
            return None
        months = sorted({int(m) for m in re.findall(r"\d+", t["months"]) if 1 <= int(m) <= 12})
        pr, opts = cfg["pricing"], []
        for i, (oid, label) in enumerate((("one", "יחידה אחת"), ("two", "זוג"), ("three", "שלישייה")), 1):
            need = ((s["unit_usd"] * i + s["ship_usd_est"]) * cfg["fx"]["usd_ils"] + pr["payment_fee_fixed"]) / (1 - pr["target_margin_pct"] / 100 - pr["payment_fee_pct"] / 100)
            opts.append({"id": oid, "units": i, "price": max(49 + 30 * (i - 1), int(need // 10 * 10 + 9)), "label": label, "payment_link": ""})
        pair = lambda k, n: [[t["%s%d_t" % (k, i)], t["%s%d_b" % (k, i)]] for i in range(1, n + 1)]
        s["id"] = pid
        model, note = self.sculpt(name, variant, t["name"], refs, seen, t["theme"])
        if seen and seen["marks"].strip().lower() not in ("none", "אין", "") and brain.clean(seen["marks"], 160):
            note += " שים לב, זה כנראה שייך למותג או לדמות של מישהו אחר: %s. למכור רק עם אישור או כמשווק מורשה." % seen["marks"].strip()
        return {"id": pid, "name": t["name"], "brand": t["brand"], "theme": t["theme"], **({"model": model} if model else {}), "season": months, "price": opts[0]["price"], "cost": round((s["unit_usd"] + s["ship_usd_est"]) * cfg["fx"]["usd_ils"], 2), "ship_per_unit": 0,
                "supplier": s, "facts_verified": False, "sample_received": False, "options": opts, "default_option": "two", "creatives": imgs,
                "images": {k: "/creative/" + imgs[i % len(imgs)] for i, k in enumerate(("hero", "layers", "cat"))} if imgs else {},
                "why": " ".join(x for x in (why + "." if why else "", note.strip()) if x), "bank": {"ads": pair("ad", 3), "headlines": [], "posts": []},
                "copy": {**{k: t[k] for k in ("headline", "subhead", "how_title", "how_note", "use_title")}, "how": pair("how", 3), "uses": pair("use", 4),
                         "specs": [["דגם", brain.clean(variant, 80) or ("כפי שמופיע בתמונות" if imgs else "לפי עמוד הספק")]], "faq": [{"q": a, "a": b} for a, b in pair("faq", 3)]}}

    def sculpt(self, name, variant, hebrew, refs=(), seen=None, theme="emerald"):
        """The 3D product, built from its photos. With Blender here it is also rendered and compared to them, and corrected once.
        Returns (model or None, a note for the owner). Without a model the page puts the photos on the stage."""
        with open(os.path.join(launch.HERE, "model-guide.md"), encoding="utf-8") as f:
            guide = f.read()
        pics, field = brain.pictures(refs), {"model": "אובייקט ה-JSON של המודל, כטקסט, בלי הסברים"}
        data = {"name": name, "variant": variant, "hebrew": hebrew, "seen": seen}
        task = ("בנה מודל תלת־ממד של המוצר לפי המדריך. " + ("התמונות הן המקור: אותה צורה, אותם יחסים, אותם צבעים ואותם חלקים, כך שלקוח יזהה את המוצר. בתוך המוצר, שלא נראה בתמונות, רק מה שסביר מאוד. "
                if pics else "רק חלקים שסביר שיש במוצר הזה. ") + "\n\n" + guide)

        def build(task, data, images):
            wrong = ""
            for _ in range(2):  # one chance to fix a mistake
                t = brain.ask(self.c, task + wrong, data, field, images)
                if not t:
                    return None
                try:
                    m = LOOK.clean_model(t["model"])
                    for l in m["layers"]:
                        l["label"] = brain.clean(l["label"], 28) or ""
                    return m
                except LOOK.Bad as e:
                    wrong = "\n\nהניסיון הקודם נפסל: %s. תקן והחזר את המודל המלא." % str(e)[:200]
        m = build(task, data, pics)
        if not m:
            self.c.log("market", "info", "לא נבנה מודל תלת־ממד למוצר. הבמה באתר תציג את התמונות")
            return None, ""
        if not pics:
            return m, "המודל התלת־ממדי נבנה בלי תמונות, לפי השם בלבד."
        if not studio.command():
            return m, "המודל התלת־ממדי נבנה מהתמונות. לבדוק באתר שהוא דומה למוצר."
        best = None  # (score, model)
        for turn in range(2):
            shots = self.stills(m, theme)
            v = shots and brain.ask(self.c, "%d התמונות הראשונות הן המוצר האמיתי, והבאות הן המודל שבנינו, אחרונה בפירוק. השווה בקפדנות צורה, יחסים, צבעים וחלקים. זווית, רקע ותאורה לא חשובים." % min(2, len(pics)), {"name": name},
                                    {"score": "מספר שלם 1 עד 10: כמה לקוח יזהה שזה אותו מוצר", "fixes": "מה לתקן, לפי חשיבות, עם מספרים וצבעי hex. none אם אין"}, pics[:2] + shots)
            if not v:
                break
            score = int((re.findall(r"\d+", v["score"]) or ["0"])[0])
            best = max(best or (0, m), (score, m), key=lambda x: x[0])
            if turn or score >= 9:
                break
            m = build(task + "\n\nזה המודל הקודם, והתמונות האחרונות הן הרינדור שלו. תקן את מה שכתוב ב־fixes והחזר את המודל המלא.", {**data, "previous": m, "fixes": v["fixes"][:3000]}, pics[:2] + shots)
            if not m:
                break
        if not best:
            return m, "המודל התלת־ממדי נבנה מהתמונות. לבדוק באתר שהוא דומה למוצר."
        score, m = best
        self.c.log("market", "info", "המודל התלת־ממדי הושווה לתמונות המוצר: ציון דמיון %d מתוך 10" % score)
        if score < 5:
            return None, "המודל התלת־ממדי לא יצא דומה מספיק, ולכן האתר יציג תמונות."
        return m, "דמיון המודל התלת־ממדי לתמונות, לפי המודל: %d מתוך 10." % score

    def stills(self, model, theme):
        """Three quick renders, as pictures for the model to look at."""
        with tempfile.TemporaryDirectory() as d:
            try:
                studio.run({"what": "stills", "model": model, "look": LOOK.palette(theme, "x"), "font": self.font(theme), "headline": "", "out": d}, 900)
            except (RuntimeError, OSError, subprocess.SubprocessError) as e:
                self.c.log("market", "warn", "הרינדור לא הצליח: %s" % str(e)[-200:])
                return None
            return brain.pictures([os.path.join(d, "still-%s.jpg" % x) for x in "abc"])

    def font(self, theme):
        return os.path.join(LOOK.ASSETS, "fonts", LOOK.FONTS[LOOK.palette(theme, "x")["font"]][1] + "-hebrew.woff2")

    def film(self):
        """Once per model, where Blender is installed: ad pictures, then the frames the site plays. The store sells as usual meanwhile."""
        p = self.c.product()
        if self.c.demo or self.busy or not p.get("model") or p.get("model_file") or p.get("stage", "model") != "model" or not studio.command():
            return
        m = LOOK.model_for(self.c.store, p)
        if not m or "layers" not in m or "film" in m or not self.c.once("film:" + LOOK.fingerprint(m), 30):
            return

        def go():
            same = lambda: self.c.product()["id"] == p["id"] and self.c.product().get("model") == p["model"]
            d = studio.make(self.c.store, "ads")
            os.makedirs(os.path.join(self.c.dir, "creatives"), exist_ok=True)
            made = []
            for i in "123":
                made.append("%s-render%s-%s.jpg" % (re.sub(r"[^\w-]", "", p["id"]), i, LOOK.fingerprint(m)[:6]))
                with open(os.path.join(d, "ad-%s.jpg" % i), "rb") as f, open(os.path.join(self.c.dir, "creatives", made[-1]), "wb") as g:
                    g.write(f.read())
            with self.c.lock:
                if same():
                    now = self.c.product()
                    now["creatives"] = [x for x in now.get("creatives") or [] if x not in made] + made
                    self.c.save_store("product.json", now)
            studio.make(self.c.store, "film")
            with self.c.lock:
                if same():
                    self.rebuild()
                    self.c.log("founder", "info", "הרינדור ב־Blender הסתיים, והאתר מציג אותו")
        self.c.log("founder", "info", "התחיל רינדור של המוצר ב־Blender. זה לוקח זמן, והחנות ממשיכה לעבוד")
        self.aside("רינדור המוצר", go)

    def fetch_images(self, pid, urls):
        out, d = [], os.path.join(self.c.dir, "creatives")
        os.makedirs(d, exist_ok=True)
        for i, u in enumerate(urls):
            host = urllib.parse.urlparse(u)
            if host.scheme != "https" or not host.netloc.endswith((".cjdropshipping.com", ".aliyuncs.com")):
                continue
            with urllib.request.urlopen(u, timeout=30) as r:
                raw = r.read(8_000_000)
            ext = ".jpg" if raw[:3] == b"\xff\xd8\xff" else ".png" if raw[:4] == b"\x89PNG" else None
            if ext:
                name = re.sub(r"[^\w-]", "", pid) + "-%d%s" % (i, ext)
                with open(os.path.join(d, name), "wb") as f:
                    f.write(raw)
                out.append(name)
        return out

    # money and system
    def finance(self):
        c, day = self.c, self.c.now() - DAY
        r = {x["kind"]: x["s"] for x in c.q("select kind, sum(amount) s from ledger where ts>? group by kind", day)}
        if r:
            msg = "סיכום יממה: מכירות %.0f ₪, פרסום %.0f ₪, ספק %.0f ₪, החזרים %.0f ₪. רווח %.0f ₪. מזומן פנוי %.0f ₪." % (r.get("sale", 0), -r.get("ads", 0), -r.get("supplier", 0), -r.get("refund", 0), sum(r.values()), c.cash())
            c.log("finance", "money", msg)
            c.notify(msg)
        p, cfg, lim = c.product(), c.config(), c.get("limits")
        if not c.demo:
            try:
                fx = next(x for x in http("GET", "https://boi.org.il/PublicApi/GetExchangeRates?asJson=true", timeout=20)["exchangeRates"] if x["key"] == "USD")["currentExchangeRate"]
                if 2 < fx < 6:
                    cfg["fx"].update(usd_ils=fx, date=c.day())
                    c.save_store("config.json", cfg)
            except Exception as e:
                c.log("finance", "warn", "שער הדולר לא התעדכן: %s" % str(e)[:80])
        opt = next(o for o in p["options"] if o["id"] == p["default_option"])
        try:
            q = connect.supplier_for(c, p["supplier"]).quote(p["supplier"], opt["units"])["usd"]
        except Refused:
            return
        row = next(x for x in launch.numbers(cfg, p) if x["id"] == opt["id"])
        up = 100 * (q * cfg["fx"]["usd_ils"] / row["cost"] - 1)
        if up >= lim["cost_rise_pct"] and c.once("price:" + p["id"], 14):
            new = int(opt["price"] + q * cfg["fx"]["usd_ils"] - row["cost"]) // 10 * 10 + 9
            if new > opt["price"]:
                link = [{"key": "payment_link", "label": "קישור תשלום חדש על הסכום הזה", "required": True}] if c.get("connectors")["payments"] == "links" else []
                c.propose("price_change", "העלאת המחיר של %s מ־%s ל־%s ₪" % (opt["label"], opt["price"], new), "העלות אצל הספק עלתה ב־%.0f%%." % up, {"option": opt["id"], "price": new, "product": p["id"]}, 0, None, "finance", link)

    def health(self):
        c = self.c
        if not c.get("running") and c.one("select 1 from ads where status='live'"):
            self.pause_live()
        for o in c.q("select id from orders where status='paid' and paid_at<?", c.now() - 2 * DAY):
            if not self.refund_open(o["id"]) and c.once("stuck:" + o["id"], 2):
                c.log("health", "critical", "הזמנה %s שולמה לפני יותר מיומיים ועוד לא הוזמנה מהספק" % o["id"], "order:" + o["id"])
        for a in c.q("select id,title,expires from actions where status='pending' and expires<? and kind in('refund','supplier_order')", c.now() + 3 * DAY):
            if c.once("soon:%s" % a["id"]):
                c.log("health", "critical", "הבקשה תפוג בעוד פחות מ־3 ימים: " + a["title"], "action:%s" % a["id"])
        if not c.demo and c.once("backup", 1):
            d = os.path.join(c.dir, "backups")
            os.makedirs(d, exist_ok=True)
            path = os.path.join(d, c.day() + ".db")
            if not os.path.exists(path):
                with c.lock:
                    out = sqlite3.connect(path)
                    c.db.backup(out)
                    out.close()
            for old in sorted(os.listdir(d))[:-14]:
                os.remove(os.path.join(d, old))
            c.x("delete from events where ts<?", c.now() - 180 * DAY)

    def stop_all(self):
        """The red button: no more jobs or actions, and every live ad is switched off now."""
        self.c.set("running", False)
        self.c.log("owner", "critical", "המערכת נעצרה. מכבה את כל המודעות")
        return self.pause_live()

    def pause_live(self):
        bad = 0
        for a in self.c.q("select * from ads where status='live'"):
            try:
                self.do_ad_pause({"ad": a["id"]}, None)
                self.ok_ad_pause({"ad": a["id"]}, None, None)
            except Exception as e:
                bad += 1
                self.c.log("ads", "critical", "המודעה \"%s\" לא כובתה, לכבות ידנית במנהל המודעות: %s" % (a["name"], str(e)[:120]))
        return bad

    # ---------- handlers: do_* touches the outside world, ok_* records that it happened ----------
    def order(self, oid):
        o = self.c.one("select * from orders where id=?", oid)
        if not o:
            raise Refused("אין הזמנה כזאת")
        return o

    def need(self, what):
        x = connect.get(self.c, what)
        if not x:
            raise Refused({"payments": "סליקה", "mail": "תיבת מייל", "ads": "מודעות", "social": "רשתות חברתיות", "supplier": "ספק", "receipts": "הפקת קבלות"}[what] + " לא מחובר")
        return x

    def ok_confirm_payment(self, p, a, r):
        if not self.mark_paid(p["order"], p["amount"], "ILS", str(p["txn"])):
            raise Refused("ההזמנה לא הייתה במצב המתנה לתשלום")

    def do_supplier_order(self, p, a):
        o = self.order(p["order"])
        if o["status"] != "paid" or self.refund_open(o["id"]):
            raise Refused("ההזמנה בוטלה או כבר טופלה")
        s = self.product_of(o["product"])["supplier"]
        sup = connect.supplier_for(self.c, s) or self.need("supplier")
        if sup.manual:
            return sup.order(o, s, None, p)
        q = sup.quote(s, o["units"])
        if q["usd"] > p["usd"] * 1.05:
            raise Refused("המחיר עלה מ־%.2f$ ל־%.2f$ מאז האישור" % (p["usd"], q["usd"]))
        return sup.order(o, s, q, p)

    def ok_supplier_order(self, p, a, r):
        ref, usd = r or (p.get("supplier_ref"), float(p.get("cost_usd") or p["usd"]))
        if not ref:
            raise Refused("צריך להזין את מספר ההזמנה אצל הספק")
        cost = usd * self.c.config()["fx"]["usd_ils"]
        self.c.x("update orders set status='ordered', supplier_ref=?, cost=?, ordered_at=? where id=? and status='paid'", str(ref), cost, self.c.now(), p["order"])
        self.c.book("supplier", -cost, p["order"])
        return "מספר אצל הספק: %s" % ref

    def do_refund(self, p, a):
        o = self.order(p["order"])
        if not 0 < p["amount"] <= o["total"] - o["refunded"] + 0.001:
            raise Refused("הסכום גבוה ממה שנשאר להחזיר")
        return self.need("payments").refund(o, p["amount"])

    def ok_refund(self, p, a, r):
        self.c.x("update orders set refunded=refunded+?, status=case when refunded+?>=total*0.94 then 'refunded' else status end where id=?", p["amount"], p["amount"], p["order"])
        self.c.book("refund", -p["amount"], "%s#%s" % (p["order"], a["id"]))
        o = self.order(p["order"])
        self.receipt(o, p["amount"], "refund%s" % a["id"])
        if r == "manual":
            self.c.log("orders", "critical", "עכשיו צריך לבצע את ההחזר (%.2f ₪, %s) אצל ספק הסליקה, עסקה %s" % (p["amount"], o["id"], o["txn"]), "order:" + o["id"])
            return "נרשם. ההחזר עצמו נעשה ידנית אצל ספק הסליקה"
        self.mail(o, "refund%s" % a["id"], "החזר על הזמנה %s" % o["id"], "ביצענו החזר של %.2f ₪ לאמצעי התשלום שלך. הזיכוי מופיע בדרך כלל בפירוט הקרוב." % p["amount"])
        return "הוחזרו %.2f ₪" % p["amount"]

    def do_receipt(self, p, a, kind=None):
        o, vat = self.order(p["order"]), self.c.config()["business"]["vat_status"] != "patur"
        s = self.product_of(o["product"])
        opt = next((x["label"] for x in s["options"] if x["id"] == o["option"]), "")
        return self.need("receipts").doc(kind or ("invoice" if vat else "receipt"), o, ("%s, %s" % (s["name"], opt)).strip(", "), p["sum"], vat, "%s-%s" % (o["id"], p["key"]), self.c.get("doc:" + o["id"]))

    def ok_receipt(self, p, a, r):
        if r:
            self.c.set("doc:" + p["order"], r[0])
        return "מסמך מספר %s" % r[1] if r and r[1] else ""

    def do_credit_note(self, p, a):
        return self.do_receipt(p, a, "credit")

    def ok_credit_note(self, p, a, r):
        return "מסמך מספר %s" % r[1] if r and r[1] else ""

    def do_ad_launch(self, p, a):
        net = self.need("ads")
        if p["product"] != self.c.product()["id"]:
            raise Refused("המודעה שייכת למוצר שהוחלף")
        on = self.c.val("select sum(budget) from ads where status in('live','check')")
        if on + p["budget"] > self.c.get("limits")["ads_daily"]:
            raise Refused("המודעה תעבור את תקרת הפרסום היומית")
        ref = "action:%s" % a["id"]
        self.c.x("insert into ads(ts,product,name,text,image,budget,status,ext) select ?,?,?,?,?,?,'starting',? where not exists(select 1 from ads where ext=?)",
                 self.c.now(), p["product"], p["name"], p["text"], p["image"], p["budget"], ref, ref)
        ad = self.c.one("select * from ads where ext=?", ref)
        return ad["id"], net.launch(ad, "%s/?ad=%s" % (self.c.get("public_url").rstrip("/"), ad["id"]))

    def ok_ad_launch(self, p, a, r):
        if not r:
            self.c.x("update ads set status='check' where ext=?", "action:%s" % a["id"])
            return "המודעה רשומה אבל לא במעקב. לנהל אותה במנהל המודעות"
        self.c.x("update ads set status='live', ts=?, ext=? where id=?", self.c.now(), json.dumps(r[1]), r[0])
        return "באוויר, עד %.0f ₪ ליום" % p["budget"]

    def ad(self, p):
        return self.c.one("select * from ads where id=?", p["ad"]) or {}

    def do_ad_pause(self, p, a):
        self.need("ads").pause(self.ad(p))

    def ok_ad_pause(self, p, a, r):
        self.c.x("update ads set status='paused' where id=?", p["ad"])

    def do_ad_budget(self, p, a):
        others = self.c.val("select sum(budget) from ads where status in('live','check') and id!=?", p["ad"])
        if self.ad(p).get("status") != "live" or others + p["budget"] > self.c.get("limits")["ads_daily"]:
            raise Refused("המודעה כבר לא פעילה, או שהתקציב עובר את התקרה")
        self.need("ads").budget(self.ad(p), p["budget"])

    def ok_ad_budget(self, p, a, r):
        self.c.x("update ads set budget=? where id=?", p["budget"], p["ad"])

    def ok_price_change(self, p, a, r):
        prod = self.c.product()
        if prod["id"] != p["product"]:
            raise Refused("המוצר הוחלף בינתיים")
        for o in prod["options"]:
            if o["id"] == p["option"]:
                o["price"] = p["price"]
                o["payment_link"] = p.get("payment_link", "")
        prod["price"] = prod["options"][0]["price"]
        self.c.save_store("product.json", prod)
        self.rebuild()

    def ok_product_switch(self, p, a, r):
        old, new = self.c.product(), {**p["product"], "facts_verified": True}
        for ad in self.c.q("select * from ads where status='live' and product=?", old["id"]):
            self.c.propose("ad_pause", "עצירת המודעה \"%s\"" % ad["name"], "המוצר הוחלף", {"ad": ad["id"]}, 0, "pause:%s:switch" % ad["id"], "market")
        for x in self.c.q("select id from actions where status='pending' and kind in('ad_launch','ad_budget','site_copy','social_post','price_change')"):
            self.c.decide(x["id"], False, "system")
        self.save_product(old, "old")
        self.save_product(new, "live")
        self.c.save_store("product.json", new)
        self.rebuild()
        self.c.set("cold", {})
        return "האתר מוכר עכשיו: " + new["name"]

    def ok_store_open(self, p, a, r):
        if self.c.product():
            raise Refused("כבר יש חנות פעילה")
        cfg, new = self.c.config(), {**p["product"], "facts_verified": True, "brand": p["brand"]}
        cfg["store"]["name"] = p["brand"][:40]
        cfg["theme"] = {"look": new["theme"]} if new.get("theme") in THEMES else cfg.get("theme") or {}
        self.c.save_store("config.json", cfg)
        self.save_product(new, "live")
        self.c.save_store("product.json", new)
        self.rebuild()
        self.c.set("cold", {})
        left = self.blockers()
        return "החנות \"%s\" נבנתה. " % p["brand"] + ("לפני שאפשר למכור חסר: " + "; ".join(left) if left else "היא פתוחה למכירה")

    def ok_add_tracking(self, p, a, r):
        self.shipped(self.order(p["order"]), str(p["tracking"])[:60])

    def do_reply(self, p, a):
        return self.need("mail").send(p["to"], p["subject"], p["body"], p.get("reply_to"))

    def ok_reply(self, p, a, r):
        if p.get("msg"):
            self.c.x("update messages set status='answered', reply=? where id=?", p["body"], p["msg"])
        return r

    do_reply_free, ok_reply_free = do_reply, ok_reply

    def ok_site_copy(self, p, a, r):
        self.c.x("insert into variants(ts,product,headline,subhead,status,note) values(?,?,?,?,'challenger','')", self.c.now(), p["product"], p["headline"], p["subhead"])

    def do_social_post(self, p, a):
        return self.need("social").post(p["text"], p["image"], "shop-%s-%s" % (a["id"], int(a["ts"])))

    def ok_social_post(self, p, a, r):
        self.c.x("insert into posts(ts,product,text,image,status,ext) values(?,?,?,?,'sent',?)", self.c.now(), p["product"], p["text"], p["image"], r)
