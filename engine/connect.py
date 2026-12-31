"""Connectors to the outside world. One class per provider, each checked against its public API documentation (2026-12-28).
Rule: raise Refused only when it certainly did not happen; anything unclear is Unsure."""
import base64, email, email.header, email.message, email.utils, hashlib, hmac, imaplib, json, mimetypes, os, smtplib, ssl, time, uuid

from core import Refused, Unsure, http


def get(core, what):
    name = core.get("connectors")[what]
    if name == "demo":
        import demo
        return demo.Fake(core)
    table = {"payments": {"payplus": PayPlus, "links": Links}, "supplier": {"cj": CJ, "manual": Manual}, "mail": {"imap": Mail},
             "ads": {"meta": Meta}, "social": {"uploadpost": UploadPost}, "receipts": {"payplus_docs": PayPlusDocs, "morning": Morning}}
    cls = table[what].get(name)
    return cls(core) if cls else None


def supplier_for(core, s):
    """Who fulfils this product. The owner's own stock, or a supplier we have no API for, is always a request to a person."""
    if s.get("own") or (core.get("connectors")["supplier"] == "cj" and not s.get("cj_vid")):
        return Manual(core)
    return get(core, "supplier")


# ---------- payments ----------
class PayPlus:
    """docs.payplus.co.il: PaymentPages/generateLink, Transactions/RefundByTransactionUID, signed callback."""
    manual = False

    def __init__(self, core):
        self.c, self.base = core, os.environ.get("PAYPLUS_BASE", "https://restapi.payplus.co.il/api/v1.0")

    def call(self, path, body):
        r = http("POST", self.base + path, body, {"api-key": self.c.secret("PAYPLUS_API_KEY", True), "secret-key": self.c.secret("PAYPLUS_SECRET_KEY", True)})
        res = r.get("results", {})
        if res.get("status") != "success":
            raise Refused("PayPlus: %s" % res.get("description", r))
        return r["data"]

    def link(self, o, title):
        u = self.c.get("public_url").rstrip("/")
        # when this system issues the receipts, the payment page must not issue a second one
        own = {"initial_invoice": False} if self.c.get("connectors")["receipts"] in ("payplus_docs", "morning") else {}
        d = self.call("/PaymentPages/generateLink", {
            **own,
            "payment_page_uid": self.c.secret("PAYPLUS_PAGE_UID", True), "amount": o["total"], "currency_code": "ILS", "charge_method": 1,
            "more_info": o["id"], "refURL_success": u + "/thanks.html", "refURL_callback": u + "/hook/payplus",
            "sendEmailApproval": True, "sendEmailFailure": False,
            "customer": {"customer_name": o["name"], "email": o["email"], "phone": o["phone"]},
            "items": [{"name": title, "quantity": 1, "price": o["total"]}]})
        return d["page_request_uid"], d["payment_page_link"]

    def verify(self, raw, headers):
        """Returns the charge, or None when the callback is not a successful charge. Raises when it is not from PayPlus."""
        key, sent = self.c.secret("PAYPLUS_SECRET_KEY", True).encode(), headers.get("hash") or ""
        body = json.loads(raw)
        ok = any(hmac.compare_digest(base64.b64encode(hmac.new(key, m, hashlib.sha256).digest()).decode(), sent)
                 for m in (raw, json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()))
        if not ok or headers.get("user-agent") != "PayPlus":
            raise Refused("חתימה לא תקינה")
        t = body.get("transaction") or {}
        if str(body.get("transaction_type", "")).lower() != "charge" or t.get("status_code") != "000":
            return None
        return {"order": t.get("more_info"), "amount": float(t["amount"]), "currency": t.get("currency"), "txn": t["uid"], "page": t.get("payment_request_uid")}

    def refund(self, o, amount):
        d = self.call("/Transactions/RefundByTransactionUID", {"transaction_uid": o["txn"], "amount": amount, "more_info": o["id"]})
        return d["transaction"]["uid"]

    def ping(self):
        for k in ("PAYPLUS_API_KEY", "PAYPLUS_SECRET_KEY", "PAYPLUS_PAGE_UID"):
            self.c.secret(k, True)
        if not self.c.get("public_url").startswith("https://"):
            raise Refused("צריך כתובת https ציבורית כדי לקבל אישורי תשלום")
        return "מפתחות מוגדרים. החיוב הראשון יאמת אותם"


class Links:
    """Fixed payment links from any provider. The owner confirms each payment and makes refunds at the provider."""
    manual = True

    def __init__(self, core):
        self.c = core

    def link(self, o, title):
        url = next((x["payment_link"] for x in self.c.product()["options"] if x["id"] == o["option"]), "")
        if not url:
            raise Refused("אין קישור תשלום לאפשרות הזאת")
        return "", url

    def refund(self, o, amount):
        return "manual"

    def ping(self):
        if not all(x["payment_link"] for x in self.c.product()["options"]):
            raise Refused("חסרים קישורי תשלום למוצר")
        return "קישורים קבועים, כל תשלום מאושר ידנית"


# ---------- receipts ----------
class PayPlusDocs:
    """docs.payplus.co.il, Invoice+: books/docs/new/{type}. unique_identifier makes PayPlus refuse a second copy of the same document."""

    def __init__(self, core):
        self.c, self.base = core, os.environ.get("PAYPLUS_BASE", "https://restapi.payplus.co.il/api/v1.0")

    def head(self):
        return {"api-key": self.c.secret("PAYPLUS_API_KEY", True), "secret-key": self.c.secret("PAYPLUS_SECRET_KEY", True)}

    def doc(self, kind, o, title, amount, vat, key, source=None):
        body = {"customer": {"name": o["name"], "email": o["email"], "phone": o["phone"]}, "items": [{"name": title, "price": amount, "quantity": 1}],
                "payments": [{"payment_type": "credit-card", "amount": amount}], "totalAmount": amount, "currency_code": "ILS", "language": "he",
                "send_document_email": True, "more_info": o["id"], "unique_identifier": key}
        if vat:
            body["vatType"] = "vat-type-included"
        if self.c.get("connectors")["payments"] == "payplus" and kind != "credit":
            body["transaction_uuid"] = o["txn"]
        r = http("POST", self.base + "/books/docs/new/" + {"receipt": "inv_receipt", "invoice": "inv_tax_receipt", "credit": "inv_refund"}[kind], body, self.head())
        if not r.get("docUID"):
            raise Unsure("PayPlus לא החזיר מספר מסמך: %s" % str(r)[:200])
        return r["docUID"], r.get("number")

    def ping(self):
        http("GET", self.base + "/books/doc_types", None, self.head())
        return "מחובר. המסמך הראשון יופק במכירה הבאה"


class Morning:
    """developers.morning.co: oauth/token, then documents. There is no idempotency key, so an unclear answer waits for the owner."""

    def __init__(self, core):
        self.c = core

    def token(self):
        r = http("POST", "https://api.morning.co/idp/v1/oauth/token", {"grant_type": "client_credentials", "client_id": self.c.secret("MORNING_CLIENT_ID", True), "client_secret": self.c.secret("MORNING_CLIENT_SECRET", True)})
        if not r.get("accessToken"):
            raise Refused("morning לא נתן גישה")
        return r["accessToken"]

    def doc(self, kind, o, title, amount, vat, key, source=None):
        try:
            head = {"Authorization": "Bearer " + self.token()}
        except Unsure as e:  # nothing was issued yet
            raise Refused(str(e))
        body = {"type": {"receipt": 400, "invoice": 320, "credit": 330}[kind], "lang": "he", "currency": "ILS", "vatType": 0, "description": "הזמנה " + o["id"], "remarks": "עסקה " + str(o["txn"]),
                "client": {"name": o["name"], "emails": [o["email"]], "phone": o["phone"], "address": o["address"], "city": o["city"], "zip": o["zip"] or ""},
                "income": [{"description": title, "quantity": 1, "price": amount, "currency": "ILS", "vatType": 1 if vat else 0}]}
        if kind != "credit":
            body["payment"] = [{"date": self.c.day(o["paid_at"]), "type": 3, "price": amount, "currency": "ILS", "cardType": 0, "dealType": 1}]
        elif source:
            body.update(linkedDocumentIds=[source], linkType="link")
        r = http("POST", "https://api.greeninvoice.co.il/api/v1/documents", body, head)
        if not r.get("id"):
            raise Unsure("morning לא החזיר מספר מסמך: %s" % str(r)[:200])
        return r["id"], r.get("number")

    def ping(self):
        self.token()
        return "מחובר. המסמך הראשון יופק במכירה הבאה"


# ---------- supplier ----------
class CJ:
    """developers.cjdropshipping.com API 2.0. The same orderNumber never creates a second order."""
    manual, base = False, "https://developers.cjdropshipping.com/api2.0/v1"
    last = 0.0

    def __init__(self, core):
        self.c = core

    def token(self):
        t = self.c.get("cj_token")
        if t and t["until"] > time.time():
            return t["token"]
        r = http("POST", self.base + "/authentication/getAccessToken", {"apiKey": self.c.secret("CJ_API_KEY", True)})
        if not r.get("result"):
            raise Refused("CJ: %s" % r.get("message"))
        self.c.set("cj_token", {"token": r["data"]["accessToken"], "until": time.time() + 86400 * 100})
        return r["data"]["accessToken"]

    def call(self, method, path, body=None):
        time.sleep(max(0, 1.1 - (time.time() - CJ.last)))  # one call a second
        CJ.last = time.time()
        r = http(method, self.base + path, body, {"CJ-Access-Token": self.token()})
        if not r.get("result"):
            err = Refused("CJ %s: %s" % (r.get("code"), r.get("message")))
            err.data = r.get("data")
            raise err
        return r["data"]

    def quote(self, supplier, units):
        vid = supplier.get("cj_vid")
        if not vid:
            raise Refused("המוצר עוד לא חובר ל-CJ")
        stock = sum(int(w.get("totalInventoryNum") or 0) for w in self.call("GET", "/product/stock/queryByVid?vid=" + vid) or [])
        v = self.call("GET", "/product/variant/queryByVid?vid=" + vid)
        ways = self.call("POST", "/logistic/freightCalculate", {"startCountryCode": "CN", "endCountryCode": "IL", "products": [{"quantity": units, "vid": vid}]}) or []
        if not ways:
            raise Refused("אין ל-CJ משלוח לישראל עבור המוצר")
        w = next((x for x in ways if x["logisticName"] == supplier.get("cj_logistic")), None) or min(ways, key=lambda x: float(x["logisticPrice"]))
        return {"usd": round(float(v["variantSellPrice"]) * units + float(w["logisticPrice"]), 2), "stock": stock, "ship": w["logisticName"], "days": w.get("logisticAging")}

    def order(self, o, supplier, q, payload):
        body = {"orderNumber": o["id"], "shippingCountry": "Israel", "shippingCountryCode": "IL", "shippingProvince": o["city"], "shippingCity": o["city"],
                "shippingAddress": o["address"], "shippingZip": o["zip"], "shippingPhone": o["phone"], "shippingCustomerName": o["name"], "email": "",
                "payType": 2, "logisticName": q["ship"], "fromCountryCode": "CN", "products": [{"vid": supplier["cj_vid"], "quantity": o["units"], "storeLineItemId": o["id"]}]}
        try:
            d = self.call("POST", "/shopping/order/createOrderV2", body)
        except Refused as e:
            if (getattr(e, "data", None) or {}).get("orderId"):  # created but not paid, for example a low CJ balance
                raise Unsure("ההזמנה נוצרה ב-CJ אבל לא שולמה: %s" % e)
            raise
        return d["orderId"], round(float(d.get("productAmount") or 0) + float(d.get("postageAmount") or 0), 2) or q["usd"]

    def track(self, o):
        d = self.call("GET", "/shopping/order/getOrderDetail?orderId=" + o["supplier_ref"])
        out = {"tracking": d.get("trackNumber"), "carrier": d.get("logisticName"), "delivered": False}
        if out["tracking"]:
            t = self.call("GET", "/logistic/trackInfo?trackNumber=" + out["tracking"]) or [{}]
            out["delivered"] = "deliver" in str(t[0].get("trackingStatus", "")).lower() and "out for" not in str(t[0].get("trackingStatus", "")).lower()
        return out

    def search(self, word, size=20):
        from urllib.parse import quote
        d = self.call("GET", "/product/listV2?page=1&size=%d&countryCode=CN&" % size + ("orderBy=1&keyWord=" + quote(word) if word else "productFlag=0"))
        return [{"key": p["id"], "name": p["nameEn"], "usd": float(str(p.get("nowPrice") or p["sellPrice"]).split("-")[0]), "listed": int(p.get("listedNum") or 0), "image": p.get("bigImage"),
                 "born": int(p.get("createAt") or 0) / 1000}
                for c in d.get("content") or [] for p in c.get("productList") or []]

    def detail(self, pid):
        d = self.call("GET", "/product/query?pid=" + pid)
        imgs = d.get("productImageSet") or []
        return {"name": d["productNameEn"], "images": imgs if isinstance(imgs, list) else json.loads(imgs),
                "variants": [{"vid": v["vid"], "name": v.get("variantNameEn") or v.get("variantKey"), "usd": float(v["variantSellPrice"])} for v in d.get("variants") or []]}

    def ping(self):
        self.token()
        return "מחובר ל-CJ"


class Manual:
    """No supplier API: the system prepares each purchase, a person places it and types in the number."""
    manual = True

    def __init__(self, core):
        self.c = core

    def quote(self, s, units):
        goods = s["unit_usd"] * units
        return {"usd": round(goods + (0 if goods >= s.get("free_ship_over_usd", 1e9) else s.get("ship_usd_est", 0)), 2), "stock": None, "ship": "", "days": ""}

    def order(self, o, supplier, q, payload):
        return payload["supplier_ref"], float(payload["cost_usd"])

    def track(self, o):
        return {"tracking": None, "carrier": None, "delivered": False}

    def search(self, word, size=20):
        return []

    def ping(self):
        return "ידני: המערכת מכינה, אתה מזמין"


# ---------- mail ----------
class Mail:
    """A mailbox used only by the store (Gmail: an app password). Only mail that arrives after connecting is read; nothing is marked or deleted."""

    def __init__(self, core):
        self.c, self.next = core, None
        self.user, self.pw = core.secret("MAIL_USER", True), core.secret("MAIL_PASSWORD", True)

    def fetch(self):
        out, m = [], imaplib.IMAP4_SSL(os.environ.get("IMAP_HOST", "imap.gmail.com"), timeout=40)
        try:
            m.login(self.user, self.pw)
            m.select("INBOX")
            valid = (m.response("UIDVALIDITY")[1] or [b""])[0].decode()
            mark = self.c.get("mail_mark") or {}
            uids = [int(u) for u in m.uid("search", None, "ALL")[1][0].split()]
            if mark.get("valid") != valid:  # first connection: start from now
                self.c.set("mail_mark", {"valid": valid, "uid": max(uids, default=0)})
                return []
            for n in [u for u in uids if u > mark["uid"]][:40]:
                self.next = {"valid": valid, "uid": n}
                raw = email.message_from_bytes(m.uid("fetch", str(n), "(BODY.PEEK[])")[1][0][1])
                sender = email.utils.parseaddr(raw.get("From", ""))[1].lower()
                robot = raw.get("Auto-Submitted", "no").lower() != "no" or raw.get("List-Unsubscribe") or raw.get("Precedence") or "noreply" in sender or "no-reply" in sender
                body = next((p.get_payload(decode=True).decode(p.get_content_charset() or "utf-8", "replace") for p in raw.walk()
                             if p.get_content_type() == "text/plain"), "")
                if not robot and sender and sender != self.user.lower():
                    out.append({"ext": raw.get("Message-ID") or "%s-%s" % (sender, n), "email": sender,
                                "subject": str(email.header.make_header(email.header.decode_header(raw.get("Subject", "")))), "body": body[:4000]})
        finally:
            try:
                m.logout()
            except Exception:
                pass
        return out

    def done(self):
        """Called once the messages are stored."""
        if self.next:
            self.c.set("mail_mark", self.next)

    def send(self, to, subject, body, reply_to=None):
        if any(c in to + subject for c in "\r\n"):
            raise Refused("כתובת לא תקינה")
        msg = email.message.EmailMessage()
        msg["From"], msg["To"], msg["Subject"] = email.utils.formataddr((self.c.config()["store"]["name"], self.user)), to, subject
        msg["Message-ID"], msg["Auto-Submitted"] = email.utils.make_msgid(), "auto-replied"
        if reply_to and reply_to.startswith("<"):
            msg["In-Reply-To"] = msg["References"] = reply_to
        msg.set_content(body)
        try:
            with smtplib.SMTP_SSL(os.environ.get("SMTP_HOST", "smtp.gmail.com"), 465, context=ssl.create_default_context(), timeout=40) as s:
                s.login(self.user, self.pw)
                s.send_message(msg)
        except (smtplib.SMTPAuthenticationError, smtplib.SMTPRecipientsRefused, smtplib.SMTPConnectError, ConnectionRefusedError) as e:
            raise Refused("המייל לא נשלח: %s" % e)
        return "נשלח אל " + to

    def ping(self):
        m = imaplib.IMAP4_SSL(os.environ.get("IMAP_HOST", "imap.gmail.com"), timeout=20)
        try:
            m.login(self.user, self.pw)
        finally:
            m.logout()
        return "מחובר לתיבה"


# ---------- ads and posts ----------
class Meta:
    """Graph API v27.0: campaign, ad set, creative and ad are all created PAUSED; the last call switches the campaign on."""
    base = "https://graph.facebook.com/v27.0/"

    def __init__(self, core):
        self.c, self.acc = core, "act_" + core.secret("META_AD_ACCOUNT", True).replace("act_", "")

    def call(self, method, path, body=None):
        return http(method, self.base + path, body, {"Authorization": "Bearer " + self.c.secret("META_TOKEN", True)})

    def launch(self, ad, url):
        with open(self.c.image(ad["image"]), "rb") as f:
            img = self.call("POST", self.acc + "/adimages", {"bytes": base64.b64encode(f.read()).decode()})
        camp = self.call("POST", self.acc + "/campaigns", {"name": ad["name"], "objective": "OUTCOME_TRAFFIC", "status": "PAUSED", "special_ad_categories": [], "is_adset_budget_sharing_enabled": False})["id"]
        try:
            aset = self.call("POST", self.acc + "/adsets", {
                "name": ad["name"], "campaign_id": camp, "daily_budget": int(round(ad["budget"] * 100)), "billing_event": "IMPRESSIONS", "optimization_goal": "LANDING_PAGE_VIEWS",
                "bid_strategy": "LOWEST_COST_WITHOUT_CAP", "destination_type": "WEBSITE", "status": "ACTIVE",
                "targeting": {"geo_locations": {"countries": ["IL"]}, "age_min": 21, "targeting_automation": {"advantage_audience": 1}}})["id"]
            crea = self.call("POST", self.acc + "/adcreatives", {"name": ad["name"], "object_story_spec": {"page_id": self.c.secret("META_PAGE_ID", True), "link_data": {
                "link": url, "message": ad["text"], "name": ad["name"], "image_hash": next(iter(img["images"].values()))["hash"], "call_to_action": {"type": "SHOP_NOW", "value": {"link": url}}}}})["id"]
            adid = self.call("POST", self.acc + "/ads", {"name": ad["name"], "adset_id": aset, "creative": {"creative_id": crea}, "status": "ACTIVE"})["id"]
            self.call("POST", camp, {"status": "ACTIVE"})
            return {"campaign": camp, "adset": aset, "ad": adid}
        except Exception as e:
            try:  # whatever happened, leave nothing that spends money
                self.call("POST", camp, {"status": "PAUSED"})
            except Exception:
                raise Unsure("לבדוק במנהל המודעות את הקמפיין %s: %s" % (camp, e))
            raise Refused("המודעה לא עלתה, הקמפיין נשאר כבוי: %s" % e)

    def pause(self, ad):
        self.call("POST", json.loads(ad["ext"])["campaign"], {"status": "PAUSED"})

    def budget(self, ad, amount):
        self.call("POST", json.loads(ad["ext"])["adset"], {"daily_budget": int(round(amount * 100))})

    def stats(self, ad):
        d = self.call("GET", json.loads(ad["ext"])["campaign"] + "/insights?date_preset=maximum&fields=spend,impressions,inline_link_clicks").get("data") or [{}]
        return {"spend": float(d[0].get("spend", 0)), "impressions": int(d[0].get("impressions", 0)), "clicks": int(d[0].get("inline_link_clicks", 0))}

    def ping(self):
        r = self.call("GET", self.acc + "?fields=name,currency,account_status")
        if r.get("currency") != "ILS":
            raise Refused("חשבון המודעות צריך להיות בשקלים, הוא ב-%s" % r.get("currency"))
        return "מחובר לחשבון " + r["name"]


class UploadPost:
    """docs.upload-post.com: POST /api/upload_photos (multipart), with an Idempotency-Key."""

    def __init__(self, core):
        self.c = core

    def post(self, text, image, key):
        b, parts = uuid.uuid4().hex, []
        for k, v in (("user", self.c.secret("UPLOAD_POST_USER", True)), ("title", text), ("platform[]", "instagram"), ("platform[]", "facebook"), ("async_upload", "true")):
            parts.append(('--%s\r\nContent-Disposition: form-data; name="%s"\r\n\r\n%s\r\n' % (b, k, v)).encode())
        with open(self.c.image(image), "rb") as f:
            parts.append(('--%s\r\nContent-Disposition: form-data; name="photos[]"; filename="p%s"\r\nContent-Type: %s\r\n\r\n' % (b, os.path.splitext(image)[1], mimetypes.guess_type(image)[0])).encode() + f.read() + b"\r\n")
        parts.append(("--%s--\r\n" % b).encode())
        r = http("POST", "https://api.upload-post.com/api/upload_photos", None, {"Authorization": "Apikey " + self.c.secret("UPLOAD_POST_API_KEY", True), "Idempotency-Key": key},
                 form="multipart/form-data; boundary=" + b, data=b"".join(parts))
        if r.get("success") is False:
            raise Refused(str(r.get("message") or r.get("error"))[:200])
        return r.get("request_id") or "ok"

    def ping(self):
        self.c.secret("UPLOAD_POST_API_KEY", True), self.c.secret("UPLOAD_POST_USER", True)
        return "מפתח ופרופיל מוגדרים"


def telegram(core):
    def send(text):
        t, chat = core.secret("TELEGRAM_BOT_TOKEN"), core.secret("TELEGRAM_CHAT_ID")
        if t and chat:
            http("POST", "https://api.telegram.org/bot%s/sendMessage" % t, {"chat_id": chat, "text": text}, timeout=15)
    return send
