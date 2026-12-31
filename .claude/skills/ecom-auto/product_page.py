#!/usr/bin/env python3
"""Reads one public product page: name, description, price and pictures. Standard library only.

  product_page.py URL --out store/refs     save the pictures there and print what was found

Works with pages that publish their product data: Shopify and most shops, and suppliers with JSON-LD or social tags. A site that
answers with a robot check (AliExpress usually does) is left alone: the result says "blocked", and the owner adds the pictures."""
import argparse, html, ipaddress, json, os, re, socket, sys, urllib.error, urllib.parse, urllib.request

UA = {"User-Agent": "Mozilla/5.0 (compatible; shop-engine/1.0)", "Accept-Language": "en,he;q=0.8"}
WALL = re.compile(r"captcha|/punish\?|_____tmd_____|unusual traffic|are you a robot|cf-challenge|Just a moment\.\.\.", re.I)
KINDS = ((b"\xff\xd8\xff", ".jpg"), (b"\x89PNG", ".png"))


class Unreadable(Exception):
    pass


def safe(url):
    """Public https addresses only: a link must never reach this machine or its network."""
    u = urllib.parse.urlparse(url)
    if u.scheme != "https" or not u.hostname or u.port not in (None, 443) or u.username:
        raise Unreadable("צריך קישור https רגיל")
    try:
        ips = {x[4][0] for x in socket.getaddrinfo(u.hostname, 443, type=socket.SOCK_STREAM)}
    except socket.gaierror:
        raise Unreadable("האתר לא נמצא: " + u.hostname)
    if not all(ipaddress.ip_address(i.split("%")[0]).is_global for i in ips):
        raise Unreadable("הקישור לא מוביל לאתר ציבורי")
    return url


class _Follow(urllib.request.HTTPRedirectHandler):
    max_redirections = 6

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        safe(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def get(url, limit=4_000_000, accept="text/html,application/json"):
    try:
        with urllib.request.build_opener(_Follow).open(urllib.request.Request(safe(url), headers={**UA, "Accept": accept}), timeout=25) as r:
            return r.read(limit + 1)[:limit], r.geturl()
    except urllib.error.HTTPError as e:
        raise Unreadable("האתר ענה %s" % e.code)
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise Unreadable("האתר לא נקרא: %s" % str(getattr(e, "reason", e))[:80])


def _text(s, n):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", html.unescape(str(s or ""))))).strip()[:n]


def _products(x):
    """Every Product in a JSON-LD tree."""
    if isinstance(x, list):
        for y in x:
            yield from _products(y)
    elif isinstance(x, dict):
        t = x.get("@type")
        if "Product" in (t if isinstance(t, list) else [t]) or "ProductGroup" in (t if isinstance(t, list) else [t]):
            yield x
        for k in ("@graph", "mainEntity", "hasVariant"):
            yield from _products(x.get(k))


def _price(offers):
    o = offers[0] if isinstance(offers, list) and offers else offers if isinstance(offers, dict) else {}
    o = {**(o.get("priceSpecification") if isinstance(o.get("priceSpecification"), dict) else {}), **o}
    return o.get("price") or o.get("lowPrice"), o.get("priceCurrency")


def parse(page, url):
    """{name, text, images, price, currency} from the HTML. Missing values are empty; nothing is guessed."""
    name = text = price = cur = None
    imgs = []
    for raw in re.findall(r"<script[^>]+application/ld\+json[^>]*>(.*?)</script>", page, re.S | re.I):
        try:
            found = list(_products(json.loads(raw.strip(), strict=False)))
        except ValueError:
            continue
        for p in found:
            name, text = name or p.get("name"), text or p.get("description")
            if price is None:
                price, cur = _price(p.get("offers"))
            i = p.get("image")
            imgs += [x.get("url") or x.get("contentUrl") if isinstance(x, dict) else x for x in (i if isinstance(i, list) else [i])]
    meta = {}
    for tag in re.findall(r"<meta\b[^>]*>", page, re.I):
        a = {k.lower(): html.unescape(v or w) for k, v, w in re.findall(r"([\w:-]+)\s*=\s*(?:\"([^\"]*)\"|'([^']*)')", tag)}
        k = (a.get("property") or a.get("name") or "").lower()
        if k and a.get("content"):
            meta.setdefault(k, []).append(a["content"])
    one = lambda *ks: next((meta[k][0] for k in ks if k in meta), None)
    title = re.search(r"<title[^>]*>(.*?)</title>", page, re.S | re.I)
    imgs += meta.get("og:image:secure_url", []) + meta.get("og:image", []) + meta.get("twitter:image", [])
    if price is None:
        price, cur = one("product:price:amount", "og:price:amount"), one("product:price:currency", "og:price:currency")
    full = [urllib.parse.urljoin(url, str(i)).replace("http://", "https://", 1) for i in imgs if i]
    try:
        price = float(str(price).replace(",", "")) if price not in (None, "") else None
    except ValueError:
        price = None
    return {"name": _text(name or one("og:title") or (title and title[1]), 160), "text": _text(text or one("og:description", "description"), 2500),
            "images": list(dict.fromkeys(full))[:8], "price": price, "currency": str(cur or "")[:3].upper(), "product": bool(name)}


def read(url):
    """The page as data. Raises Unreadable with a reason the owner can act on."""
    u = urllib.parse.urlparse(url)
    out = None
    shop = re.search(r"(/products/[^/?#]+)", u.path)
    if shop:  # Shopify publishes every product as data
        try:
            p = json.loads(get("https://%s%s.json" % (u.netloc, shop[1]))[0])["product"]
            v = (p.get("variants") or [{}])[0]
            out = {"name": _text(p["title"], 160), "text": _text(p.get("body_html"), 2500), "images": [i["src"] + ("&" if "?" in i["src"] else "?") + "width=1400" for i in p.get("images") or []][:8],
                   "price": float(v["price"]) if v.get("price") else None, "currency": str(v.get("price_currency") or "")[:3]}
        except (Unreadable, ValueError, KeyError, TypeError):
            pass
    if not out:
        raw, at = get(url)
        page = raw.decode("utf-8", "replace")
        out = parse(page, at)
        if WALL.search(at) or (WALL.search(page) and not out["images"]) or not (out["name"] and out["images"]):
            raise Unreadable("האתר חוסם קריאה אוטומטית או לא מפרסם את פרטי המוצר. צריך לצרף תמונות של המוצר ולכתוב את הפרטים")
        if not out.pop("product") and urllib.parse.urlparse(at).path.rstrip("/") != u.path.rstrip("/"):  # a dead link often lands on a category
            raise Unreadable("הקישור מוביל לעמוד אחר, לא למוצר. כדאי לבדוק אותו")
    return out


def picture(url):
    """(bytes, extension) of one JPG or PNG."""
    raw, _ = get(url, 8_000_001, "image/jpeg,image/png")
    ext = next((e for sig, e in KINDS if raw.startswith(sig)), None)
    if not ext or len(raw) > 8_000_000:
        raise Unreadable("לא תמונת JPG או PNG")
    return raw, ext


def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("url")
    a.add_argument("--out", default="store/refs")
    x = a.parse_args()
    try:
        r = read(x.url)
    except Unreadable as e:
        sys.exit("blocked: %s" % e)
    os.makedirs(x.out, exist_ok=True)
    r["files"] = []
    for i, u in enumerate(r.pop("images")):
        try:
            raw, ext = picture(u)
        except Unreadable:
            continue
        p = os.path.join(x.out, "ref-%d%s" % (i, ext))
        with open(p, "wb") as f:
            f.write(raw)
        r["files"].append(p)
    print(json.dumps(r, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
