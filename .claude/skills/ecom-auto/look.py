"""How every store looks: three colours, one display font, and the 3D product. Standard library only, no network.
The page reads these through launch.py. The 3D format is documented in model-guide.md, and clean_model() is what enforces it."""
import hashlib, json, math, os, re, shutil

HERE = os.path.dirname(os.path.abspath(__file__))
ASSETS = os.path.join(HERE, "assets")
# deep: the dark stage and the text. paper: the light sections. accent: light on metal, numbers and details.
LOOKS = {
    "emerald": ("#06231b", "#f4f2ec", "#d6a852", "serif"), "midnight": ("#0a1630", "#eff3fa", "#8cc8ff", "thin"),
    "ember": ("#2b100c", "#fbf2e9", "#ff9166", "round"), "plum": ("#231034", "#f6f1fa", "#d8a8ff", "serif"),
    "graphite": ("#121315", "#f2f2f0", "#ff6a45", "poster"), "olive": ("#1c220f", "#f5f4e8", "#c9e65a", "poster"),
    "ocean": ("#062a33", "#eef6f5", "#5fe0cf", "thin"), "rose": ("#33101f", "#fcf1f2", "#ff9db0", "round")}
OLD = {"coral": "ember", "mint": "ocean", "sky": "midnight", "lilac": "plum", "lime": "olive"}
FONTS = {"serif": ("Noto Serif Hebrew", "noto-serif-hebrew", 200, 1.0), "thin": ("Heebo", "heebo", 200, 1.0),
         "round": ("Fredoka", "fredoka", 500, .94), "poster": ("Karantina", "karantina", 700, 1.42)}
RANGE = {"hebrew": "U+307-308,U+591-5F4,U+200C-2010,U+20AA,U+25CC,U+FB1D-FB4F", "latin": "U+0-FF,U+131,U+152-153,U+2C6,U+2DA,U+2DC,U+2013-2014,U+2018-201E,U+2022,U+2026,U+20AC,U+2122,U+2212"}
HEX = re.compile(r"#[0-9a-fA-F]{6}")


def lum(c):
    v = [int(c[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = [x / 12.92 if x <= .03928 else ((x + .055) / 1.055) ** 2.4 for x in v]
    return .2126 * r + .7152 * g + .0722 * b


def contrast(a, b):
    a, b = sorted((lum(a), lum(b)))
    return (b + .05) / (a + .05)


def toward(c, to, k):
    return "#" + "".join("%02x" % round(int(c[i:i + 2], 16) * (1 - k) + int(to[i:i + 2], 16) * k) for i in (1, 3, 5))


def palette(theme, seed=""):
    """Three readable colours and a font key. An unknown or old theme still gives a full look; unreadable colours are corrected."""
    t = theme if isinstance(theme, dict) else {"look": theme}
    name = OLD.get(t.get("look"), t.get("look"))
    if name not in LOOKS:
        name = list(LOOKS)[sum(map(ord, seed)) % len(LOOKS)] if seed else "emerald"
    deep, paper, accent, font = LOOKS[name]
    if "ink" in t:  # stores that were built before the looks: keep their colours
        t = {"deep": t["ink"], "paper": toward(t.get("blush", paper), "#ffffff", .5), "accent": t.get("sun", accent), "font": "round"}
    ok = lambda k, d: t[k].lower() if HEX.fullmatch(str(t.get(k, ""))) else d
    deep, paper, accent = ok("deep", deep), ok("paper", paper), ok("accent", accent)
    for _ in range(20):
        if contrast(deep, paper) >= 10:
            break
        deep, paper = toward(deep, "#000000", .15), toward(paper, "#ffffff", .15)
    for _ in range(20):
        if contrast(accent, deep) >= 5:
            break
        accent = toward(accent, "#ffffff", .15)
    ink = accent  # the accent, dark enough to read on paper
    for _ in range(30):
        if contrast(ink, paper) >= 4.6:
            break
        ink = toward(ink, deep, .12)
    return {"deep": deep, "paper": paper, "accent": accent, "accentink": ink, "font": t.get("font") if t.get("font") in FONTS else font}


def css(theme, seed=""):
    p = palette(theme, seed)
    fam, slug, weight, scale = FONTS[p["font"]]
    face = "".join("@font-face{font-family:'%s';src:url(fonts/%s-%s.woff2) format('woff2');font-weight:%s;font-display:swap;unicode-range:%s}\n"
                   % (f, s, sub, w, RANGE[sub]) for f, s, w in ((fam, slug, "100 900"), ("Assistant", "assistant", "200 800")) for sub in RANGE)
    with open(os.path.join(HERE, "style.css"), encoding="utf-8") as f:
        base = f.read()
    return "%s:root{--deep:%s;--paper:%s;--accent:%s;--accentink:%s;--display:'%s';--dw:%d;--ds:%s}\n%s" % (
        face, p["deep"], p["paper"], p["accent"], p["accentink"], fam, weight, scale, base)


def version(name):
    with open(os.path.join(ASSETS, name), "rb") as f:
        return hashlib.sha1(f.read()).hexdigest()[:10]


def copy_assets(site, theme, seed="", stage=True):
    os.makedirs(os.path.join(site, "fonts"), exist_ok=True)
    for slug in (FONTS[palette(theme, seed)["font"]][1], "assistant"):
        for sub in RANGE:
            n = "%s-%s.woff2" % (slug, sub)
            shutil.copyfile(os.path.join(ASSETS, "fonts", n), os.path.join(site, "fonts", n))
    for n in ("three.min.js", "stage.js", "LICENSES.txt") if stage else ("LICENSES.txt",):
        shutil.copyfile(os.path.join(ASSETS, n), os.path.join(site, n))


# ---------- the 3D product ----------
KINDS = ("gold brass steel copper blackmetal paintedmetal brushed sunburst foil leather fabric fur plastic gloss matte silicone rubber "
         "ceramic wood paper glass liquid gem glow").split()
NEED = {"box": ("size",), "cylinder": ("r", "h"), "ring": ("r", "t"), "cushion": ("size",), "strap": ("path", "w", "t"), "gear": ("r", "n", "h"),
        "outline": ("outline", "h"), "lathe": ("points",), "sphere": ("r",), "tube": ("path", "r"), "text": ("text", "size")}
POS = {"r", "r2", "h", "t", "w", "w2", "n", "scale", "size", "squash"}  # these must be above zero
NUM = POS | {"bevel", "puff", "corner", "depth", "spokes", "spin"}
DIM = {"path": (2, 3), "points": (2,), "outline": (2,), "holes": (3,)}


class Bad(ValueError):
    pass


def _n(v, pos=False):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or abs(v) > 1e4 or (pos and v <= 0):
        raise Bad("מספר לא תקין: %r" % (v,))
    return v


def _vec(v, n, pos=False):
    if not isinstance(v, list) or len(v) != n:
        raise Bad("צריך %d מספרים: %r" % (n, v))
    return [_n(x, pos) for x in v]


def _part(p, mats):
    kind = p.get("shape")
    if kind not in NEED:
        raise Bad("צורה לא מוכרת: %r" % kind)
    miss = [k for k in NEED[kind] if k not in p]
    if miss:
        raise Bad("%s: חסר %s" % (kind, ", ".join(miss)))
    if p.get("mat") not in mats:
        raise Bad("%s: החומר %r לא הוגדר" % (kind, p.get("mat")))
    o = {"shape": kind, "mat": p["mat"]}
    for k, v in p.items():
        if k == "size" and kind != "text":
            o[k] = _vec(v, 3, True)
        elif k in NUM:
            o[k] = _n(v, k in POS)
        elif k in ("at", "rot"):
            o[k] = _vec(v, 3)
        elif k in DIM:
            n = 3 if (kind, k) == ("tube", "path") else DIM[k][0]
            if not isinstance(v, list) or not (1 if k == "holes" else 2) <= len(v) <= 80:
                raise Bad("%s: %s צריך 2 עד 80 נקודות" % (kind, k))
            o[k] = [_vec(x, n) for x in v]
        elif k in ("smooth", "square", "closed"):
            o[k] = bool(v)
        elif k == "text":
            o[k] = str(v)[:24]
        elif k == "flutes":
            o[k] = {"n": int(min(240, max(3, _n(v["n"])))), "depth": _n(v["depth"], True), **({"from": _n(v["from"])} if "from" in v else {})}
        elif k == "repeat":
            o[k] = {"n": int(min(240, max(1, _n(v["n"])))), **{x: _n(v[x]) for x in ("r", "from", "arc") if x in v}, **({"center": _vec(v["center"], 3)} if "center" in v else {})}
    for k, top in (("n", 240), ("spokes", 12)):
        if k in o:
            o[k] = int(min(top, max(3, o[k])))
    if kind == "outline" and len(o["outline"]) < 3:
        raise Bad("outline: צריך לפחות 3 נקודות")
    return o


def clean_model(m):
    """Only known shapes, materials and finite numbers survive. Raises Bad with the reason, so whoever wrote it can fix it."""
    try:
        if isinstance(m, str):
            m = json.loads(m[m.index("{"):m.rindex("}") + 1])
        mats = {}
        for k, v in m["materials"].items():
            if v.get("kind") not in KINDS:
                raise Bad("סוג חומר לא מוכר: %r" % v.get("kind"))
            mats[str(k)] = {"kind": v["kind"], **({"color": v["color"]} if HEX.fullmatch(str(v.get("color", ""))) else {}),
                            **{x: _n(v[x], True) for x in ("rough", "tile", "length", "density") if x in v}}
        layers = [{"label": re.sub(r"[<>]", "", str(l.get("label", ""))).strip()[:28], "parts": [_part(p, mats) for p in l["parts"]]} for l in m["layers"] if l.get("parts")]
        count = sum(len(l["parts"]) for l in layers)
        if not 1 <= len(layers) <= 12 or count > 90:
            raise Bad("צריך 1 עד 12 שכבות ועד 90 חלקים")
        out = {"materials": mats, "layers": layers}
        if m.get("pose") in ("lie", "stand", "face"):
            out["pose"] = m["pose"]
        if "zoom" in m:
            out["zoom"] = min(2.5, max(.6, _n(m["zoom"])))
        v = {k: _vec(x, 3) for k, x in (m.get("views") or {}).items() if k in ("hero", "open", "dive", "buy")}
        if v:
            out["views"] = v
        return out
    except Bad:
        raise
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError) as e:
        raise Bad("המבנה לא תקין: %s %s" % (type(e).__name__, e))


def fingerprint(model):
    return hashlib.sha1(json.dumps(model, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:12]


def film_for(d, model):
    """The frames studio.py rendered, only if they show this exact model and none is missing."""
    try:
        with open(os.path.join(d, "film", "film.json"), encoding="utf-8") as f:
            m = json.load(f)
        if m["model"] != fingerprint(model) or not all(os.path.exists(os.path.join(d, "film", x, "%03d.webp" % (len(m["frames"]) - 1))) for x in ("", "s")):
            return None
        return {**{k: m[k] for k in ("counts", "frames", "boxes")}, "v": m["model"]}
    except (OSError, ValueError, KeyError):
        return None


def model_for(d, prod):
    """What stands on the stage: a real 3D file, the model written for this product, or its photos. None when there is nothing to show."""
    if prod.get("stage") == "off":
        return None
    if prod.get("model_file"):
        return {"file": prod["model_file"]}
    if os.path.exists(os.path.join(d, "art", "model.glb")):
        return {"file": "model.glb"}
    if prod.get("model") and prod.get("stage") != "photos":
        try:
            m = clean_model(prod["model"])
            film = film_for(d, m)
            return {**m, "film": film} if film else m
        except Bad:
            pass
    photos = list(dict.fromkeys((prod.get("images") or {}).values()))
    return {"photos": photos[:3]} if photos else None


def review(d, cfg, prod):
    """What would keep this store from looking first class."""
    out, m, c = [], model_for(d, prod), prod["copy"]
    if prod.get("model"):
        try:
            clean_model(prod["model"])
        except Bad as e:
            out.append("מודל התלת־ממד לא תקין ולא יוצג: %s" % e)
    if not m:
        out.append("אין מוצר על הבמה: צריך model ב־product.json, קובץ art/model.glb או תמונות")
    elif "photos" in m:
        out.append("הבמה מציגה צילומים. מודל תלת־ממד יאפשר גם פירוק לשכבות")
    elif "layers" in m and sum(bool(l["label"]) for l in m["layers"]) < 3:
        out.append("פחות משלוש שכבות עם שם: הפירוק בגלילה ייראה דל")
    elif "layers" in m and "film" not in m:
        out.append("המוצר מצויר חי בדפדפן. studio.py film ירנדר אותו ב־Blender ברמה גבוהה יותר")
    if len(c["headline"]) > 32:
        out.append("הכותרת ארוכה (%d תווים). עד 24 תווים היא תופיע ענקית" % len(c["headline"]))
    if any(len(a) > 22 for a, _ in c["how"]):
        out.append("כותרות השלבים ארוכות: עד 22 תווים")
    return out
