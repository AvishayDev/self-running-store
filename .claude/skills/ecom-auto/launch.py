#!/usr/bin/env python3
"""ecom-auto: one command from data files to a finished Hebrew store. Standard library only, no network.

  launch.py all                      numbers + build + check
  launch.py numbers                  profit per option (exempt and VAT-registered dealer)
  launch.py build                    store/*.json + store/art/*.svg -> store/site/
  launch.py check                    what still blocks going live (exit 1 if anything does)
  launch.py connect --one URL --two URL --three URL     paste payment links from any provider
  launch.py business --name N --id N --address A --phone P --email E
  launch.py verified [--sample]      you compared the facts on the site with the supplier page / a real sample
Add --dir DIR for another data folder (default: store).
"""
import argparse, html, importlib.util, json, os, re, shutil, sys

HERE = os.path.dirname(os.path.abspath(__file__))
E = lambda s: html.escape(str(s), quote=True)
ENGINE_JS = """
<script>{const $=s=>document.querySelector(s),f=$('#order'),cur=()=>f.querySelector('[name=opt]:checked'),
send=(u,b)=>fetch(u,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(b),keepalive:true});
const ev=type=>send('/api/event',{type}).catch(()=>{});ev('view');let began=0;
f.oninput=()=>{if(!began){began=1;ev('begin')}};f.onchange=()=>{$('#sum').textContent=cur().dataset.price;$('#msg').textContent=''};
f.onsubmit=async e=>{e.preventDefault();const b=f.querySelector('button');b.disabled=true;$('#msg').textContent='פותחים את עמוד התשלום...';
try{const r=await send('/api/checkout',Object.fromEntries(new FormData(f))),d=await r.json();if(!r.ok)throw Error(d.error);location.href=d.url}
catch(x){$('#msg').textContent=x.message||'משהו השתבש. לא בוצע חיוב, אפשר לנסות שוב.';b.disabled=false}};
const st=$('.sticky');new IntersectionObserver(x=>st.classList.toggle('off',x[0].isIntersecting)).observe($('#buy'))}</script>"""
PAGES = [("shipping.html", "משלוחים וביטולים"), ("terms.html", "תקנון"), ("privacy.html", "פרטיות"),
         ("accessibility.html", "נגישות")]


def read(p):
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def read_text(p):
    with open(p, encoding="utf-8") as f:
        return f.read()


def write(p, text):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write(text)


def save(p, doc):
    write(p, json.dumps(doc, ensure_ascii=False, indent=2) + "\n")


def link_problem(u):
    if not u:
        return "חסר"
    if not re.match(r"^https://[a-z0-9.-]+\.[a-z]{2,}/\S+$", u, re.I):
        return "לא קישור https תקין"
    if re.search(r"example\.|/test_|sandbox|localhost", u, re.I):
        return "קישור בדיקה, לא קישור אמיתי"
    return ""


def numbers(cfg, prod):
    s, p = prod["supplier"], cfg["pricing"]
    fx, vat = cfg["fx"]["usd_ils"], p["vat_pct"] / 100.0
    rows = []
    for o in prod["options"]:
        goods = s["unit_usd"] * o["units"]
        ship = 0 if goods >= s["free_ship_over_usd"] else s["ship_usd_est"]
        cost = (goods + ship) * fx
        fee = o["price"] * p["payment_fee_pct"] / 100 + p["payment_fee_fixed"]
        profit = o["price"] - cost - fee
        rows.append({"id": o["id"], "label": o["label"], "price": o["price"], "cost": round(cost, 2), "fee": round(fee, 2),
                     "profit": round(profit, 2), "margin_pct": round(100 * profit / o["price"], 1),
                     "profit_if_vat_dealer": round(profit - o["price"] * vat / (1 + vat), 2),
                     "price_usd": round(o["price"] / fx, 2)})
    return rows


def head(title, desc, cfg):
    ph = ""
    if cfg["growth"].get("posthog_key"):
        path = os.path.join(HERE, "..", "ecom-build", "build.py")
        spec = importlib.util.spec_from_file_location("ecom_build", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        ph = mod.posthog_head(mod.settings(cfg))
    return ('<!DOCTYPE html>\n<html lang="he" dir="rtl"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1"><title>%s</title>'
            '<meta name="description" content="%s"><meta name="claude:search" content="%s">'
            '<link rel="preconnect" href="https://fonts.googleapis.com">'
            '<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Fredoka:wght@500;600&family=Assistant:wght@400;600;700&display=swap">'
            '<link rel="stylesheet" href="style.css">%s</head><body><a class="skip" href="#main">דילוג לתוכן</a>'
            % (E(title), E(desc), E(desc), ph))


def foot(cfg):
    b = cfg["business"]
    who = " · ".join(E(x) for x in [b["legal_name"], b["id_number"] and "עוסק " + b["id_number"], b["address"],
                                     b["phone"], b["email"]] if x)
    return ('<footer class="band"><strong class="logo">%s</strong><nav aria-label="מידע">%s</nav><p>%s</p></footer>'
            % (E(cfg["store"]["name"]), "".join('<a href="%s">%s</a>' % x for x in PAGES),
               who or "פרטי העסק יופיעו כאן לפני פתיחת המכירה."))


def build(d, cfg, prod, engine=False):
    """engine=True: the store runs behind engine/server.py, which takes the order itself."""
    site, c, name = os.path.join(d, "site"), prod["copy"], cfg["store"]["name"]
    live = not any(link_problem(o["payment_link"]) for o in prod["options"])
    lead, (t1, t2) = cfg["ship"]["supplier_lead_days"], cfg["ship"]["transit_days"]
    eta = "%d עד %d ימי עסקים" % (lead + t1, lead + t2)
    art = {}
    for n in ("hero", "layers", "cat"):
        photo = (prod.get("images") or {}).get(n)
        if photo:
            art[n] = '<img src="%s" alt="%s">' % (E(photo), E(prod["name"]))
            continue
        svg = os.path.join(d, "art", n + ".svg")
        art[n] = read_text(svg) if not engine or os.path.exists(svg) else ""
    base = prod["options"][0]["price"]
    opts = ""
    for o in prod["options"]:
        per, saving = o["price"] / o["units"], base * o["units"] - o["price"]
        note = "%d ₪ ליחידה, חוסכים %d ₪ לעומת קנייה בנפרד" % (round(per), saving) if o["units"] > 1 else prod.get("one_note", "להתחיל בקטן")
        opts += ('<label><input type="radio" name="opt" value="%s" data-link="%s" data-price="%s"%s><span><b>%s</b>'
                 '<small>%s</small></span><strong>%s ₪</strong></label>'
                 % (E(o["id"]), E(o["payment_link"] if live else ""), o["price"],
                    " checked" if o["id"] == prod["default_option"] else "", E(o["label"]), E(note), o["price"]))
    pairs = lambda rows, t: "".join(t % (E(a), E(b)) for a, b in rows)
    chosen = next(o for o in prod["options"] if o["id"] == prod["default_option"])
    ask = lambda k, t, typ, auto: '<p class="field"><label for="f-%s">%s</label><input id="f-%s" name="%s" type="%s" autocomplete="%s" required></p>' % (k, t, k, k, typ, auto)
    fields = "" if not engine else ('<fieldset class="who"><legend>לאן שולחים?</legend>' + ask("name", "שם מלא", "text", "name") + ask("phone", "טלפון", "tel", "tel")
              + ask("email", "דוא\"ל", "email", "email") + ask("city", "עיר", "text", "address-level2") + ask("address", "רחוב, מספר ודירה", "text", "street-address")
              + ask("zip", "מיקוד", "text", "postal-code") + '<label class="ok"><input type="checkbox" name="terms" required> <span>קראתי את <a href="terms.html">התקנון</a> ואת <a href="shipping.html">תנאי המשלוח והביטול</a></span></label></fieldset>')
    header = '<header class="band"><a class="logo" href="index.html">%s</a><a href="%s#buy">להזמנה</a></header>'
    page = head(name + ", " + prod["name"], c["subhead"], cfg) + header % (E(name), "") + f"""
<main id="main">
<section class="hero"><div class="band"><div><h1>{E(c['headline'])}</h1><p>{E(c['subhead'])}</p>
<a class="btn" href="#buy">בחירת כמות, החל מ־{base} ₪</a></div>{art['hero']}</div></section>
<section class="band buy" id="buy"><div><h2>{E(prod['name'])}</h2>
<dl>{pairs(c['specs'], '<div><dt>%s</dt><dd>%s</dd></div>')}</dl></div>
<form id="order"><fieldset><legend>כמה להזמין?</legend>{opts}</fieldset>{fields}
<button class="btn" type="submit">לתשלום מאובטח, <span id="sum">{chosen['price']}</span> ₪</button>
<p id="msg" role="status"></p>
<p class="fine">המשלוח כלול במחיר ומגיע מחו"ל, בדרך כלל תוך {eta}. ביטול עד 14 יום מהקבלה.</p></form></section>
<section class="how"><div class="band">{art['layers']}<div><h2>{E(c['how_title'])}</h2>
<dl>{pairs(c['how'], '<dt>%s</dt><dd>%s</dd>')}</dl><p>{E(c['how_note'])}</p></div></div></section>
<section class="band uses"><div><h2>{E(c['use_title'])}</h2><ul>{pairs(c['uses'], '<li><b>%s</b>%s</li>')}</ul></div>{art['cat']}</section>
<section class="faq"><div class="band"><h2>לפני שמזמינים</h2><div>{pairs([(f['q'], f['a']) for f in c['faq']], '<details><summary>%s</summary><p>%s</p></details>')}</div></div></section>
</main><a class="btn sticky" href="#buy">להזמנה, החל מ־{base} ₪</a>""" + foot(cfg) + (ENGINE_JS if engine else """
<script>{const $=s=>document.querySelector(s),f=$('#order'),cur=()=>f.querySelector(':checked'),
ph=(e,p)=>window.posthog&&posthog.capture&&posthog.capture(e,p);ph('product_viewed',{});
const sync=()=>{$('#sum').textContent=cur().dataset.price;$('#msg').textContent=''};sync();f.onchange=sync;
f.onsubmit=e=>{e.preventDefault();const o=cur();ph('checkout_clicked',{option:o.value,value:+o.dataset.price,currency:'ILS'});
if(o.dataset.link)location.href=o.dataset.link;else $('#msg').textContent='החנות עוד לא פתוחה למכירה. התשלום יחובר בקרוב, ולא בוצע חיוב.'};
const st=$('.sticky');new IntersectionObserver(x=>st.classList.toggle('off',x[0].isIntersecting)).observe($('#buy'))}</script>""") + "</body></html>"
    if os.path.isdir(site):
        shutil.rmtree(site)
    write(os.path.join(site, "index.html"), page)
    theme = "".join("--%s:%s;" % (k, v) for k, v in (cfg.get("theme") or {}).items() if re.fullmatch(r"#[0-9a-f]{6}", v) and k.isalpha())
    write(os.path.join(site, "style.css"), read_text(os.path.join(HERE, "style.css")) + (":root{%s}\n" % theme if theme else ""))

    contact = E(cfg["business"]["email"] or "כתובת הדוא\"ל שתופיע בתחתית האתר")
    docs = {
        "shipping.html": ("משלוחים וביטולים", [
            ("זמן אספקה", [f"המוצר נשלח מספק בחו\"ל ישירות אליכם. הזמן הצפוי: {eta} ממועד ההזמנה. המשלוח כלול במחיר."]),
            ("ביטול הזמנה", ["אפשר לבטל בכתב מרגע ההזמנה ועד 14 יום מיום קבלת המוצר או מיום קבלת מסמך פרטי העסקה, לפי המאוחר.",
              "אדם עם מוגבלות, בני 65 ומעלה ועולים חדשים רשאים לבטל תוך ארבעה חודשים, אם העסקה כללה שיחה עם העסק, כולל בצ'אט.",
              "בביטול שלא עקב פגם או אי־התאמה ייגבו דמי ביטול של 5% ממחיר המוצר או 100 ₪, לפי הנמוך, והחזרת המוצר היא על חשבון הלקוח.",
              "הגיע מוצר פגום או שונה ממה שהוזמן, או שלא סופק בזמן? ההחזר מלא וללא דמי ביטול.",
              "ההחזר יבוצע תוך 14 יום מקבלת הודעת הביטול."]),
            ("איך מבטלים", [f"שולחים שם, מספר הזמנה וטלפון אל {contact}."]),
            ("מכס ומע\"מ", ["ההזמנה נשלחת כיבוא אישי. אם יידרש תשלום מס על חבילה שהזמנתם כאן, פנו אלינו לפני התשלום."])]),
        "terms.html": ("תקנון", [
            ("המוכר", [("העסק: " + E(cfg["business"]["legal_name"])) if cfg["business"]["legal_name"] else "פרטי המוכר המלאים יופיעו בתחתית האתר לפני פתיחת המכירה."]),
            ("ההזמנה", ["ההזמנה מתקבלת לאחר אישור התשלום אצל ספק הסליקה. המחירים בשקלים וכוללים משלוח.",
              "אם המוצר אזל אצל הספק, נודיע לכם ונחזיר את מלוא התשלום."]),
            ("המוצר", ["הציורים באתר הם איור להמחשה. ייתכנו הבדלים קלים בגוון ובמידה.",
              E(prod.get("terms_note", "המוצר מיועד לשימוש ביתי רגיל, לפי הוראות היצרן."))]),
            ("דין", ["על התקנון חל הדין הישראלי. אין בו כדי לגרוע מזכויות לפי חוק הגנת הצרכן."])]),
        "privacy.html": ("פרטיות", [
            ("מה נאסף", ["שם, טלפון, כתובת ודוא\"ל שתמסרו בעמוד התשלום, לצורך אספקת ההזמנה ושירות. פרטי כרטיס האשראי נמסרים לספק הסליקה בלבד ואינם מגיעים אלינו."]),
            ("למי מועבר", ["לספק הסליקה, לספק המוצר ולחברת המשלוחים, כולל מחוץ לישראל, ככל שנדרש למשלוח."]),
            ("מדידה", ["באתר פועל כלי מדידה (PostHog) שאוסף נתוני שימוש כדי לשפר את העמוד." if cfg["growth"].get("posthog_key") else ("האתר שומר עוגייה אחת משלו, כדי לספור ביקורים ולדעת מאיזו מודעה הגיעה הזמנה. המידע לא נמסר לרשתות פרסום. גופנים" if engine else "אין באתר כרגע כלי מעקב או פרסום. גופנים נטענים מ־Google Fonts.")]),
            ("הזכויות שלכם", [f"אפשר לבקש לעיין במידע, לתקן אותו או למחוק אותו בפנייה אל {contact}."])]),
        "accessibility.html": ("נגישות", [
            ("מה עשינו", ["האתר נבנה לניווט במקלדת, עם כותרות מסודרות, ניגודיות גבוהה, תיאורי איור ותמיכה בהקטנת תנועה. עוד לא נערכה בו בדיקת נגישות מקצועית."]),
            ("נתקלתם בבעיה?", [f"כתבו אל {contact} ונטפל בכך."])]),
        "thanks.html": ("תודה, ההזמנה התקבלה", [
            ("מה קורה עכשיו", [f"אישור התשלום נשלח אליכם מספק הסליקה. המשלוח צפוי תוך {eta}."])]),
    }
    for fn, (title, secs) in docs.items():
        body = "".join("<h2>%s</h2>%s" % (h, "".join("<p>%s</p>" % p for p in ps)) for h, ps in secs)
        extra = "<script>window.posthog&&posthog.capture&&posthog.capture('order_completed')</script>" if fn == "thanks.html" else ""
        write(os.path.join(site, fn), head(title + ", " + name, title + " של החנות " + name, cfg) + header % (E(name), "index.html")
              + '<main id="main" class="band doc"><h1>%s</h1>%s</main>' % (title, body) + foot(cfg) + extra + "</body></html>")
    return live


def check(cfg, prod):
    err, warn = [], []
    for o in prod["options"]:
        p = link_problem(o["payment_link"])
        if p:
            err.append("קישור תשלום ל%s (%s ₪): %s" % (o["label"], o["price"], p))
    links = [o["payment_link"] for o in prod["options"] if o["payment_link"]]
    if len(set(links)) < len(links):
        err.append("אותו קישור תשלום מופיע בשתי אפשרויות: הלקוח יחויב בסכום שגוי")
    names = {"legal_name": "שם העסק", "id_number": "מספר עוסק", "address": "כתובת", "phone": "טלפון", "email": "דוא\"ל"}
    miss = [v for k, v in names.items() if not cfg["business"].get(k)]
    if miss:
        err.append("פרטי עסק שחייבים להופיע באתר: " + ", ".join(miss))
    if not prod["facts_verified"]:
        err.append("המפרט, המחיר והמשלוח לישראל לא אומתו מול עמוד הספק: " + prod["supplier"]["url"])
    for r in numbers(cfg, prod):
        if r["profit"] <= 0:
            err.append("%s מפסיד כסף" % r["label"])
        if r["price_usd"] > 75:
            warn.append("%s עולה מעל 75$: הלקוח עלול לשלם מע\"מ ביבוא" % r["label"])
    if not prod["sample_received"]:
        warn.append("עוד לא הגיעה דוגמית, והאתר מציג איורים ולא צילומים")
    warn.append("התקנון הוא תבנית: כדאי שעורך דין ורואה חשבון יעברו עליו")
    return err, warn


def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("cmd", choices=["all", "numbers", "build", "check", "connect", "business", "verified"])
    a.add_argument("--dir", default="store")
    a.add_argument("--sample", action="store_true")
    for f in ("one", "two", "three", "name", "id", "address", "phone", "email"):
        a.add_argument("--" + f)
    x = a.parse_args()
    cp, pp = os.path.join(x.dir, "config.json"), os.path.join(x.dir, "product.json")
    cfg, prod = read(cp), read(pp)
    if x.cmd == "connect":
        for o in prod["options"]:
            u = getattr(x, o["id"], None)
            if u:
                if link_problem(u):
                    sys.exit("%s: %s" % (o["label"], link_problem(u)))
                o["payment_link"] = u
        save(pp, prod)
    if x.cmd == "business":
        for k, v in {"legal_name": x.name, "id_number": x.id, "address": x.address, "phone": x.phone, "email": x.email}.items():
            if v:
                cfg["business"][k] = v
        cfg["store"]["email"] = cfg["business"]["email"]
        save(cp, cfg)
    if x.cmd == "verified":
        prod["facts_verified"] = True
        prod["sample_received"] = prod["sample_received"] or x.sample
        save(pp, prod)
    if x.cmd in ("all", "numbers"):
        for r in numbers(cfg, prod):
            print("{label}: מחיר {price} | ספק ומשלוח {cost} | סליקה {fee} | נשאר {profit} ({margin_pct}%) | עוסק מורשה: {profit_if_vat_dealer}".format(**r))
    if x.cmd not in ("numbers", "check"):
        build(x.dir, cfg, prod)
        print("האתר נבנה: " + os.path.join(x.dir, "site"))
    if x.cmd != "numbers":
        err, warn = check(cfg, prod)
        for e in err:
            print("חוסם: " + e)
        for w in warn:
            print("שים לב: " + w)
        print("מוכן לעלייה לאוויר" if not err else "עוד לא מוכן: %d חסמים" % len(err))
        if x.cmd == "check" and err:
            sys.exit(1)


if __name__ == "__main__":
    main()
