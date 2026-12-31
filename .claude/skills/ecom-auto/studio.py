#!/usr/bin/env python3
"""The photo studio: renders a store's 3D model with Blender (Cycles). Optional. Without it the site draws the model live in the browser.

  studio.py check                         is Blender available here
  studio.py setup                         put Blender (the free "bpy" package, about 1 GB on disk) in ~/.ecom-studio
  studio.py stills --dir store            three pictures to compare with the real photos -> store/studio/
  studio.py film   --dir store [--quick]  the frames the site plays while scrolling    -> store/film/   (minutes; faster with a GPU)
  studio.py ads    --dir store            square pictures for ads and posts            -> store/studio/

The model format is model-guide.md. look.clean_model() has already checked it, so only known shapes and numbers get here."""
import argparse, importlib.util, json, math, os, re, shutil, subprocess, sys, tempfile, time

HERE = os.path.dirname(os.path.abspath(__file__))
HOME = os.path.join(os.path.expanduser("~"), ".ecom-studio")
PLACES = ["/Applications/Blender.app/Contents/MacOS/Blender", "/snap/bin/blender"]


# ---------- finding and starting Blender ----------
def command():
    """How to run this file inside Blender, or None."""
    mine = os.path.join(HOME, "Scripts" if os.name == "nt" else "bin", "python.exe" if os.name == "nt" else "python")
    if importlib.util.find_spec("bpy"):
        return [sys.executable, "-B", os.path.abspath(__file__)]
    if os.path.exists(mine):
        return [mine, "-B", os.path.abspath(__file__)]
    win = os.path.join(os.environ.get("ProgramFiles", ""), "Blender Foundation")
    found = [os.path.join(win, d, "blender.exe") for d in sorted(os.listdir(win), reverse=True)] if os.path.isdir(win) else []
    exe = next((p for p in [os.environ.get("BLENDER"), shutil.which("blender"), *PLACES, *found] if p and os.path.exists(p)), None)
    return [exe, "-b", "--factory-startup", "--python-exit-code", "1", "-P", os.path.abspath(__file__), "--"] if exe else None


def run(job, timeout=7200):
    """job: {what, model, look, out, ...}. Runs in its own low-priority process, so a crash or a slow render never touches the store."""
    cmd = command()
    if not cmd:
        raise RuntimeError("Blender לא מותקן כאן. להריץ: studio.py setup")
    fd, path = tempfile.mkstemp(suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(job, f, ensure_ascii=False)
    keep = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "LANG", "TMPDIR", "TEMP", "TMP", "SYSTEMROOT", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "PROGRAMFILES", "LD_LIBRARY_PATH", "DISPLAY")}
    try:
        r = subprocess.run((["nice", "-n", "15"] if shutil.which("nice") else []) + cmd + ["render", path], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, env=keep)
    finally:
        os.unlink(path)
    if r.returncode:
        raise RuntimeError("Blender: " + (r.stderr or r.stdout).strip()[-400:])


def setup():
    if command():
        return print("Blender כבר זמין")
    uv = shutil.which("uv")
    try:
        if uv:  # uv also brings the exact Python version that bpy needs
            subprocess.run([uv, "venv", "-q", "-p", "3.13", HOME], check=True)
            subprocess.run([uv, "pip", "install", "-q", "-p", HOME, "bpy>=5,<6"], check=True)
        else:
            subprocess.run([sys.executable, "-m", "venv", HOME], check=True)
            subprocess.run([os.path.join(HOME, "Scripts" if os.name == "nt" else "bin", "python"), "-m", "pip", "install", "-q", "bpy>=5,<6"], check=True)
    except subprocess.CalledProcessError:
        shutil.rmtree(HOME, ignore_errors=True)
        sys.exit("ההתקנה לא הצליחה, כנראה בגלל גרסת Python (צריך 3.13). אפשר להתקין את Blender מ־blender.org, והוא יימצא לבד")
    print("Blender מוכן")


# ---------- poses: the same story the page tells ----------
POSES = {"lie": {"hero": [38, -28, 6], "steps": [[46, -20, 0], [32, 24, 0], [62, -8, 0]], "open": [20, -30, 0], "dive": [16, -40, 4], "buy": [40, -24, 0]},
         "stand": {"hero": [12, -28, 10], "steps": [[8, -22, 0], [14, 26, 0], [4, -50, 0]], "open": [14, -28, 0], "dive": [18, -60, 12], "buy": [8, -20, 0]},
         "face": {"hero": [76, -4, 24], "steps": [[84, 0, 4], [80, 0, -12], [86, 0, 14]], "open": [24, -30, 8], "dive": [40, -40, 22], "buy": [86, 0, 0]}}


def soften(np, a, body=None):
    """Alpha of one frame (body: the outline of a see-through product): the shadow fades with the distance from the product, so it never ends in the straight edge of the picture."""
    w = a.shape[0]

    def blur(m, r):
        for _ in range(3):
            for ax in (0, 1):
                q = np.cumsum(np.pad(m, [(r + 1, r) if k == ax else (0, 0) for k in (0, 1)], mode="edge"), axis=ax, dtype=np.float64)
                n = q.shape[ax]
                m = (np.take(q, range(2 * r + 1, n), ax) - np.take(q, range(n - 2 * r - 1), ax)) / (2 * r + 1)
        return m

    solid = (a > .97 if body is None else body > .5).astype(np.float64)
    f = np.clip((blur(solid, max(1, w // 18)) - .015) / .42, 0, 1)
    f = np.maximum(f * f * (3 - 2 * f), np.clip(blur(solid, 2) * 4, 0, 1))  # the smooth outline of the product itself stays
    e = np.clip((1 - np.abs(np.linspace(-1, 1, w))) / .2, 0, 1)
    e = e * e * (3 - 2 * e)
    return (a * f * np.outer(e, e)).astype(np.float32)


def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("cmd", choices=["check", "setup", "stills", "film", "ads", "render"])
    a.add_argument("job", nargs="?")
    a.add_argument("--dir", default="store")
    a.add_argument("--quick", action="store_true")
    x = a.parse_args(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else None)
    if x.cmd == "render":
        with open(x.job, encoding="utf-8") as f:
            return render(json.load(f))
    if x.cmd == "setup":
        return setup()
    if x.cmd == "check":
        c = command()
        print("Blender זמין: " + c[0] if c else "Blender לא מותקן. להריץ: studio.py setup")
        sys.exit(0 if c else 1)
    t = time.time()
    out = make(x.dir, x.cmd, x.quick)
    print("מוכן תוך %d שניות: %s" % (time.time() - t, out))


def visual(line):
    """The letters in the order they are drawn, left to right: Hebrew is turned around, numbers and Latin words inside it are not."""
    if not re.search("[\u05d0-\u05ea]", line):
        return line
    back = line[::-1].translate(str.maketrans("()[]", ")(]["))
    return re.sub(r"[0-9A-Za-z](?:[0-9A-Za-z.,:%-]*[0-9A-Za-z])?", lambda m: m.group()[::-1], back)


def make(d, what, quick=False):
    """Render for the store in folder d. The film is swapped in only when it is complete."""
    spec = importlib.util.spec_from_file_location("ecom_look", os.path.join(HERE, "look.py"))
    look = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(look)
    with open(os.path.join(d, "config.json"), encoding="utf-8") as f:
        cfg = json.load(f)
    with open(os.path.join(d, "product.json"), encoding="utf-8") as f:
        prod = json.load(f)
    model = look.clean_model(prod["model"])
    pal = look.palette(cfg.get("theme") or prod.get("theme"), cfg["store"]["name"])
    job = {"what": what, "model": model, "look": pal, "headline": prod["copy"]["headline"], "font": os.path.join(look.ASSETS, "fonts", look.FONTS[pal["font"]][1] + "-hebrew.woff2"), "quick": quick}
    final = os.path.join(os.path.abspath(d), "film" if what == "film" else "studio")
    if what != "film":
        os.makedirs(final, exist_ok=True)
        run({**job, "out": final}, 1800)
        return final
    tmp = final + ".new"
    key, mark = "%s %s %s" % (look.fingerprint(model), look.version("../studio.py"), quick), os.path.join(tmp, "job.txt")
    try:
        with open(mark, encoding="utf-8") as f:
            same = f.read() == key
    except OSError:
        same = False
    if not same:  # a render that was cut off goes on from its last frame
        shutil.rmtree(tmp, ignore_errors=True)
        os.makedirs(tmp)
        with open(mark, "w", encoding="utf-8") as f:
            f.write(key)
    run({**job, "out": tmp}, 6 * 3600)
    os.unlink(mark)
    with open(os.path.join(tmp, "film.json"), encoding="utf-8") as f:
        man = json.load(f)
    man["model"] = look.fingerprint(model)
    with open(os.path.join(tmp, "film.json"), "w", encoding="utf-8") as f:
        json.dump(man, f)
    shutil.rmtree(final, ignore_errors=True)
    os.replace(tmp, final)
    return final


# ---------- inside Blender. Coordinates are the page's: X right, Y up, Z toward the camera ----------
def render(job):
    import bpy, bmesh, numpy as np
    from mathutils import Euler, Matrix, Quaternion, Vector
    R, model, pal = math.radians, job["model"], job["look"]
    bpy.ops.wm.read_factory_settings(use_empty=True)
    sc = bpy.context.scene
    lin = lambda h: [(c / 12.92 if c <= .04045 else ((c + .055) / 1.055) ** 2.4) for c in (int(h[i:i + 2], 16) / 255 for i in (1, 3, 5))]

    # ----- shapes -----
    def grid(P, close_u=True):
        """P[i][j]: rows along v, columns around u."""
        P = np.asarray(P, float)
        n, m = P.shape[:2]
        f = [(i * m + j, i * m + (j + 1) % m, (i + 1) * m + (j + 1) % m, (i + 1) * m + j) for i in range(n - 1) for j in range(m if close_u else m - 1)]
        me = bpy.data.meshes.new("m")
        me.from_pydata(P.reshape(-1, 3).tolist(), [], f)
        bm = bmesh.new()
        bm.from_mesh(me)
        bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=max(1e-6, float(np.ptp(P.reshape(-1, 3), 0).max()) * 1e-5))
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        bm.to_mesh(me)
        bm.free()
        return me

    def spline(pts, n, closed=False):
        p = np.asarray(pts, float)
        if closed:
            p = np.vstack([p[-1], p, p[0], p[1]])
        else:
            p = np.vstack([2 * p[0] - p[1], p, 2 * p[-1] - p[-2]])
        k = len(p) - 3
        t = np.linspace(0, k, n, endpoint=not closed)
        i = np.minimum(t.astype(int), k - 1)
        u = (t - i)[:, None]
        a, b, c, d = p[i], p[i + 1], p[i + 2], p[i + 3]
        return .5 * (2 * b + (c - a) * u + (2 * a - 5 * b + 4 * c - d) * u ** 2 + (3 * b - a - 3 * c + d) * u ** 3)

    def lathe(points, o):
        p = np.asarray(points, float)
        if o.get("smooth") and len(p) > 2:
            p = spline(p, min(200, len(p) * 16))
        p[:, 0] = np.maximum(p[:, 0], 0)
        fl = o.get("flutes")
        n = min(1440, fl["n"] * 10) if fl else 160
        a, top = np.arange(n) / n * 2 * math.pi, p[:, 0].max()
        r = np.repeat(p[:, :1], n, 1)
        y = np.repeat(p[:, 1:], n, 1)
        if fl:
            k = np.clip((r - top * fl.get("from", .86)) / (top * .06), 0, 1)
            w = .5 + .5 * np.cos(a * fl["n"])
            r, y = r - k * fl["depth"] * w, y - k * fl["depth"] * .5 * w
        return grid(np.stack([r * np.cos(a), y, r * np.sin(a)], -1))

    def cylinder(p):
        h, a, b = p["h"], p.get("r2", p["r"]), p["r"]
        e = min(p.get("bevel", min(h, b) * .12), h / 2, min(a, b))
        arc = lambda cx, cy, f: [[cx + e * math.cos(R(f + 15 * i)), cy + e * math.sin(R(f + 15 * i))] for i in range(7)]
        return lathe([[0, -h / 2]] + arc(b - e, -h / 2 + e, -90) + arc(max(0, a - e), h / 2 - e, 0) + [[0, h / 2]], {"flutes": p.get("flutes")})

    def ring(p):
        w, h, q, pts = p["t"] / 2, p.get("h", p["t"]) / 2, .35 if p.get("square") else 1, []
        for i in range(49):
            c, s = math.cos(-i / 48 * 2 * math.pi), math.sin(-i / 48 * 2 * math.pi)
            pts.append([p["r"] - w + w * math.copysign(abs(c) ** q, c), -h * math.copysign(abs(s) ** q, s)])
        return lathe(pts, {"flutes": p.get("flutes")})

    def cushion(p):
        a, b, c = (v / 2 for v in p["size"])
        e1, e2 = p.get("puff", .5), p.get("corner", .3)
        f = lambda v, e: np.sign(v) * np.abs(v) ** e
        t, u = np.linspace(-math.pi / 2, math.pi / 2, 80)[:, None], np.arange(200)[None] / 200 * 2 * math.pi
        # even spacing on the finished outline, so flat tops and tight corners are both smooth
        u, t = np.arctan2(f(np.sin(u), 1), f(np.cos(u), 1)), t
        x, z = a * f(np.cos(t), e1) * f(np.cos(u), e2), c * f(np.cos(t), e1) * f(np.sin(u), e2)
        return grid(np.stack([x, np.broadcast_to(b * f(np.sin(t), e1), x.shape), z], -1))

    def along(c, T, r, closed=False):
        N, up = [], np.array([0, 1, 0.])
        if abs(T[0] @ up) > .9:
            up = np.array([1., 0, 0])
        n = np.cross(T[0], up)
        for t in T:
            n = n - t * (n @ t)
            n /= np.linalg.norm(n)
            N.append(n)
        a = np.arange(24) / 24 * 2 * math.pi
        rows = [q + r * (np.cos(a)[:, None] * n + np.sin(a)[:, None] * np.cross(t, n)) for q, t, n in zip(c, T, N)]
        if closed:
            rows.append(rows[0])
        else:
            rows = [np.repeat(c[:1], 24, 0)] + rows + [np.repeat(c[-1:], 24, 0)]
        return grid(rows)

    def tube(p):
        cl = bool(p.get("closed"))
        c = spline(p["path"], min(500, len(p["path"]) * 24), cl)
        T = np.gradient(c, axis=0)
        return along(c, T / np.maximum(np.linalg.norm(T, axis=1)[:, None], 1e-9), p["r"], cl)

    def strap(p):
        c = spline(p["path"], 120)
        T = np.gradient(c, axis=0)
        T /= np.maximum(np.linalg.norm(T, axis=1)[:, None], 1e-9)
        a, rows = np.arange(28) / 28 * 2 * math.pi, []
        for i, (q, t) in enumerate(zip(c, T)):
            w, h = (p["w"] + (p.get("w2", p["w"]) - p["w"]) * i / 119) / 2, p["t"] / 2
            x, y = w * np.sign(np.cos(a)) * np.abs(np.cos(a)) ** .12, h * np.sin(a)
            rows.append(np.stack([x, q[0] - t[1] * y, q[1] + t[0] * y], -1))
        rows = [np.repeat(rows[0].mean(0)[None], 28, 0)] + rows + [np.repeat(rows[-1].mean(0)[None], 28, 0)]
        return grid(rows)

    def flat(loops, h, bevel):
        cu = bpy.data.curves.new("c", "CURVE")
        cu.dimensions, cu.fill_mode, b = "2D", "BOTH", min(bevel, h / 2.2)
        cu.extrude, cu.bevel_depth, cu.offset, cu.bevel_resolution = h / 2 - b, b, -b, 3
        for l in loops:
            s = cu.splines.new("POLY")
            s.points.add(len(l) - 1)
            s.points.foreach_set("co", np.hstack([np.asarray(l, float), np.zeros((len(l), 1)), np.ones((len(l), 1))]).ravel())
            s.use_cyclic_u = True
        o = bpy.data.objects.new("c", cu)
        sc.collection.objects.link(o)
        me = bpy.data.meshes.new_from_object(o.evaluated_get(bpy.context.evaluated_depsgraph_get()))
        bpy.data.objects.remove(o)
        me.transform(Matrix.Rotation(-math.pi / 2, 4, "X"))
        return me

    circle = lambda x, y, r, n=64: [[x + r * math.cos(i / n * 2 * math.pi), y + r * math.sin(i / n * 2 * math.pi)] for i in range(n)]

    def outline(p):
        o = spline(p["outline"], len(p["outline"]) * 12, True) if p.get("smooth") else p["outline"]
        return flat([o] + [circle(*x) for x in p.get("holes", [])], p["h"], p.get("bevel", p["h"] * .15))

    def gear(p):
        n, r, d = p["n"], p["r"], p.get("depth", p["r"] * .13)
        w = 2 * math.pi / n
        at = lambda a, q: [math.cos(a) * q, math.sin(a) * q]
        loops = [[at((i + f) * w, q) for i in range(n) for f, q in ((0, r - d), (.22, r - d), (.36, r), (.62, r), (.76, r - d))], circle(0, 0, r * .1)]
        k, w = p.get("spokes", 5), 2 * math.pi / p.get("spokes", 5)
        for i in range(k):
            f = lambda g, q: [at(i * w + g + (w - 2 * g) * j / 16, q) for j in range(17)]
            loops.append(f(.16, (r - d) * .8) + f(.32, r * .24)[::-1])
        return flat(loops, p["h"], p["h"] * .16)

    def box(p):
        s, me, bm = p["size"], bpy.data.meshes.new("b"), bmesh.new()
        bmesh.ops.create_cube(bm, size=1)
        bmesh.ops.scale(bm, vec=s, verts=bm.verts)
        bmesh.ops.bevel(bm, geom=list(bm.edges), offset=min(p.get("bevel", min(s) * .12), min(s) / 2.05), segments=6, profile=.5, affect="EDGES", clamp_overlap=True)
        bm.to_mesh(me)
        bm.free()
        return me

    def sphere(p):
        t, a = np.linspace(-math.pi / 2, math.pi / 2, 64)[:, None], np.arange(128)[None] / 128 * 2 * math.pi
        return grid(np.stack([p["r"] * np.cos(t) * np.cos(a), np.broadcast_to(p["r"] * p.get("squash", 1) * np.sin(t), (64, 128)), p["r"] * np.cos(t) * np.sin(a)], -1))

    def words(text, size, font):
        cu = bpy.data.curves.new("t", "FONT")
        if os.path.exists(font):
            cu.font = bpy.data.fonts.load(font, check_existing=True)
        latin = font.replace("-hebrew.woff2", "-latin.woff2")  # the Hebrew file has no digits, full stops or Latin letters
        if latin != font and os.path.exists(latin):
            cu.font_bold = bpy.data.fonts.load(latin, check_existing=True)
        cu.body, cu.size, cu.align_x, cu.align_y = "\n".join(visual(l) for l in text.split("\n")), size, "CENTER", "CENTER"
        for ch, f in zip(cu.body, cu.body_format):
            f.use_bold = "!" <= ch <= "\u00ff"
        o = bpy.data.objects.new("t", cu)
        sc.collection.objects.link(o)
        me = bpy.data.meshes.new_from_object(o.evaluated_get(bpy.context.evaluated_depsgraph_get()))
        bpy.data.objects.remove(o)
        return me

    def text(p):
        me = words(p["text"], p["size"], job["font"])
        me.transform(Matrix.Rotation(-math.pi / 2, 4, "X"))
        return me

    SHAPES = {"box": box, "cylinder": cylinder, "ring": ring, "cushion": cushion, "strap": strap, "gear": gear, "outline": outline, "sphere": sphere, "tube": tube, "text": text, "lathe": lambda p: lathe(p["points"], p)}

    # ----- materials: colour, roughness, metal, then what makes each one itself -----
    KINDS = {"gold": ("#f0b851", .16, 1), "brass": ("#cfa24c", .24, 1), "steel": ("#c9cdd0", .2, 1), "copper": ("#d9835a", .2, 1), "blackmetal": ("#1d1f22", .3, 1), "paintedmetal": ("#888888", .34, .25, {"Coat Weight": .7, "Coat Roughness": .15}),
             "brushed": ("#c4c8cb", .28, 1, {"Anisotropic": .85}), "sunburst": ("#14603f", .27, 1, {"Anisotropic": .92, "Coat Weight": 1, "Coat Roughness": .02}), "foil": ("#e2e6ea", .24, 1, {}, ("crumple", 5, .5)),
             "leather": ("#6b3f24", .5, 0, {"Sheen Weight": .15}, ("leather", 60, .25)), "fabric": ("#b9a893", .9, 0, {"Sheen Weight": .5}, ("weave", 46, .35)), "fur": ("#e9dccb", .85, 0), "plastic": ("#e8e8e6", .32, 0, {"Coat Weight": .15}),
             "gloss": ("#d8d8d8", .12, 0, {"Coat Weight": 1, "Coat Roughness": .03}), "matte": ("#d5d0c8", .75, 0, {}, ("grain", 90, .06)), "silicone": ("#e58f7b", .42, 0, {"Subsurface Weight": .15, "Subsurface Scale": .06, "Sheen Weight": .15}),
             "rubber": ("#1f2124", .65, 0, {}, ("grain", 120, .12)), "ceramic": ("#f3efe8", .15, 0, {"Coat Weight": .6, "Subsurface Weight": .08, "Subsurface Scale": .05}), "wood": ("#a8713f", .45, 0, {"Coat Weight": .15}, ("wood", 5, .03)), "paper": ("#f3efe6", .9, 0, {}, ("grain", 70, .08)),
             "glass": ("#ffffff", .02, 0, {"Transmission Weight": 1, "IOR": 1.45}), "liquid": ("#d99a3a", .02, 0, {"Transmission Weight": 1, "IOR": 1.34}), "gem": ("#b01030", .01, 0, {"Transmission Weight": .8, "IOR": 1.77}), "glow": ("#ffd9a0", .5, 0)}

    def material(m):
        kind = KINDS[m["kind"]]
        c, rough, metal = kind[:3]
        mt = bpy.data.materials.new(m["kind"])
        mt.use_nodes = True
        nt, L = mt.node_tree, mt.node_tree.links
        b = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
        col = lin(m.get("color", c)) + [1]
        b.inputs["Base Color"].default_value, b.inputs["Roughness"].default_value, b.inputs["Metallic"].default_value = col, m.get("rough", rough), metal
        for k, v in (kind[3] if len(kind) > 3 else {}).items():
            if k in b.inputs:
                b.inputs[k].default_value = v
        if m["kind"] == "glow":
            b.inputs["Emission Color"].default_value, b.inputs["Emission Strength"].default_value = col, 3.5
        if m["kind"] in ("brushed", "sunburst"):
            t = nt.nodes.new("ShaderNodeTangent")
            t.direction_type, t.axis = "RADIAL", "Y"
            L.new(t.outputs[0], b.inputs["Tangent"])
        if len(kind) > 4:
            name, scale, power = kind[4]
            co, bp = nt.nodes.new("ShaderNodeTexCoord"), nt.nodes.new("ShaderNodeBump")
            scale *= m.get("tile", 1)
            if name == "weave":  # over and under threads
                mp, hs = nt.nodes.new("ShaderNodeMapping"), []
                L.new(co.outputs["Object"], mp.inputs[0])
                for ax in ("X", "Z"):
                    w = nt.nodes.new("ShaderNodeTexWave")
                    w.bands_direction, w.inputs["Scale"].default_value, w.inputs["Distortion"].default_value = ax, scale / 3, .6
                    L.new(mp.outputs[0], w.inputs["Vector"])
                    hs.append(w.outputs["Fac"])
                mx = nt.nodes.new("ShaderNodeMath")
                mx.operation = "MULTIPLY"
                L.new(hs[0], mx.inputs[0]), L.new(hs[1], mx.inputs[1])
                h = mx.outputs[0]
            elif name in ("leather", "crumple"):
                v = nt.nodes.new("ShaderNodeTexVoronoi")
                v.inputs["Scale"].default_value = scale
                if name == "leather":
                    v.feature = "SMOOTH_F1"
                L.new(co.outputs["Object"], v.inputs["Vector"])
                h = v.outputs["Distance"]
            elif name == "wood":
                mp, n = nt.nodes.new("ShaderNodeMapping"), nt.nodes.new("ShaderNodeTexNoise")
                mp.inputs["Scale"].default_value = (scale * 5, scale * .35, scale * 5)
                n.inputs["Scale"].default_value, n.inputs["Detail"].default_value, n.inputs["Distortion"].default_value = 1, 8, .7
                L.new(co.outputs["Object"], mp.inputs[0]), L.new(mp.outputs[0], n.inputs["Vector"])
                h, r = n.outputs["Fac"], nt.nodes.new("ShaderNodeValToRGB")
                r.color_ramp.elements[0].position, r.color_ramp.elements[1].position = .32, .68
                r.color_ramp.elements[0].color, r.color_ramp.elements[1].color = [x * .42 for x in col[:3]] + [1], [min(1, x * 1.35) for x in col[:3]] + [1]
                L.new(h, r.inputs[0]), L.new(r.outputs[0], b.inputs["Base Color"])
            else:
                n = nt.nodes.new("ShaderNodeTexNoise")
                n.inputs["Scale"].default_value, n.inputs["Detail"].default_value = scale, 4
                L.new(co.outputs["Object"], n.inputs["Vector"])
                h = n.outputs["Fac"]
            bp.inputs["Strength"].default_value, bp.inputs["Distance"].default_value = power, .6 / scale
            L.new(h, bp.inputs["Height"]), L.new(bp.outputs[0], b.inputs["Normal"])
        return mt

    # ----- build -----
    def place(p, n):
        r, e = p.get("repeat"), [R(v) for v in p.get("rot", [0, 0, 0])]
        q, at = Euler(e, "XYZ"), Vector(p.get("at", [0, 0, 0]))
        m = Matrix.Rotation(e[0], 3, "X") @ Matrix.Rotation(e[1], 3, "Y") @ Matrix.Rotation(e[2], 3, "Z")  # three.js order
        if r:
            a = Matrix.Rotation(-R(r.get("from", 0) + r.get("arc", 360) / r["n"] * n), 3, "Y")
            at.x += r.get("r", 0)
            at, m = a @ at + Vector(r.get("center", [0, 0, 0])), a @ m
        return Matrix.LocRotScale(at, m.to_quaternion(), Vector([p.get("scale", 1)] * 3))

    raw, lo, hi = [], np.full(3, 1e9), np.full(3, -1e9)
    pts = lambda me: np.array([v.co[:] for v in me.vertices]) if len(me.vertices) else np.zeros((1, 3))
    for i, L in enumerate(model["layers"]):
        for p in L["parts"]:
            me = SHAPES[p["shape"]](p)
            v = pts(me)
            for n in range(p.get("repeat", {}).get("n", 1)):
                M = np.array(place(p, n))
                w = v @ M[:3, :3].T + M[:3, 3]
                lo, hi = np.minimum(lo, w.min(0)), np.maximum(hi, w.max(0))
            raw.append((i, p, me))
    k, mid = 2 / (hi - lo).max(), (hi + lo) / 2
    norm = Matrix.Scale(k, 4) @ Matrix.Translation(-Vector(mid))
    root = bpy.data.objects.new("root", None)
    root.rotation_mode = "QUATERNION"
    sc.collection.objects.link(root)
    groups, mats, boxes = [], {n: material(m) for n, m in model["materials"].items()}, [[np.full(3, 1e9), np.full(3, -1e9)] for _ in model["layers"]]
    for _ in model["layers"]:
        g = bpy.data.objects.new("layer", None)
        g.parent = root
        sc.collection.objects.link(g)
        groups.append(g)

    def fur(me, m, M, parent):
        """Real strands: evenly spread on the surface, combed a little and clumped."""
        rng, me = np.random.default_rng(5), me.copy()
        me.transform(M)
        me.calc_loop_triangles()
        V, T = pts(me), np.array([t.vertices[:] for t in me.loop_triangles])
        N = np.array([n.vector[:] for n in me.vertex_normals])
        A, B, C = V[T[:, 0]], V[T[:, 1]], V[T[:, 2]]
        ar = np.linalg.norm(np.cross(B - A, C - A), axis=1)
        n, s = 30000 if job.get("quick") or job["what"] == "stills" else 80000, 6
        i = rng.choice(len(T), n, p=ar / ar.sum())
        u, v = rng.random((2, n, 1))
        f = u + v > 1
        u, v = np.where(f, 1 - u, u), np.where(f, 1 - v, v)
        P = A[i] * (1 - u - v) + B[i] * u + C[i] * v
        D = N[T[i, 0]] * (1 - u - v) + N[T[i, 1]] * u + N[T[i, 2]] * v
        D /= np.maximum(np.linalg.norm(D, axis=1)[:, None], 1e-9)
        wave = np.stack([np.sin(P[:, 0] * 9 + P[:, 2] * 4), -.5 + 0 * u[:, 0], np.cos(P[:, 2] * 8 - P[:, 0] * 3)], -1)
        ln = m.get("length", .07) * (.65 + .5 * rng.random((n, 1))) * (.8 + .25 * np.sin(P[:, :1] * 17) * np.cos(P[:, 2:] * 15))
        t = np.linspace(0, 1, s)[None, :, None]
        Q = P[:, None] + D[:, None] * ln[:, None] * t + (wave * .5 + rng.normal(0, .35, (n, 3)))[:, None] * ln[:, None] * .6 * t ** 2
        h = bpy.data.hair_curves.new("fur")
        h.add_curves([s] * n)
        h.attributes["position"].data.foreach_set("vector", Q.astype(np.float32).ravel())
        rad = h.attributes.get("radius") or h.attributes.new("radius", "FLOAT", "POINT")
        rad.data.foreach_set("value", np.tile(np.linspace(1, .25, s) * .0019, n).astype(np.float32))
        h.materials.append(mats[m["_name"]])
        o = bpy.data.objects.new("fur", h)
        o.parent = parent
        sc.collection.objects.link(o)

    for i, p, me in raw:
        me.materials.clear()
        me.materials.append(mats[p["mat"]])
        me.shade_smooth()
        if p["shape"] not in ("cushion", "sphere", "tube", "strap"):
            me.set_sharp_from_angle(angle=R(32))
        v = pts(me)
        for n in range(p.get("repeat", {}).get("n", 1)):
            M = norm @ place(p, n)
            o = bpy.data.objects.new("part", me)
            o.parent, o.matrix_local = groups[i], M
            sc.collection.objects.link(o)
            A = np.array(M)
            w = v @ A[:3, :3].T + A[:3, 3]
            boxes[i][0], boxes[i][1] = np.minimum(boxes[i][0], w.min(0)), np.maximum(boxes[i][1], w.max(0))
            if model["materials"][p["mat"]]["kind"] == "fur":
                fur(me, {**model["materials"][p["mat"]], "_name": p["mat"]}, M, groups[i])

    # ----- the same exploded spacing as the page -----
    H = [b[1][1] - b[0][1] for b in boxes]
    gap, y, off = min(.6, max(.17, (2 - sum(H)) / max(1, len(H) - 1))), 0, []
    for b, h in zip(boxes, H):
        y -= h / 2
        off.append(y - (b[1][1] + b[0][1]) / 2)
        y -= h / 2 + gap
    off = [v - (y + gap) / 2 for v in off]
    bottom = min(b[0][1] for b in boxes)
    bpy.ops.mesh.primitive_plane_add(size=40)
    floor = bpy.context.object
    floor.parent, floor.rotation_mode, floor.rotation_euler = root, "XYZ", (-math.pi / 2, 0, 0)
    floor.is_shadow_catcher = True

    pose = model.get("pose") or ("stand" if max(b[1][1] for b in boxes) > .75 else "lie")
    rots = {**POSES[pose], **model.get("views", {})}
    quat = lambda r: (Matrix.Rotation(R(r[2]), 3, "Z") @ Matrix.Rotation(R(r[0]), 3, "X") @ Matrix.Rotation(R(r[1]), 3, "Y")).to_quaternion()

    def stand(q, ex):
        root.rotation_quaternion = q
        c = []
        for g, b, o in zip(groups, boxes, off):
            g.location.y = o * ex
            c += [q @ Vector((b[a & 1][0], b[a >> 1 & 1][1] + o * ex, b[a >> 2][2])) for a in range(8)]
        floor.location.y = bottom + off[-1] * ex - .012
        a, z = [min(v[j] for v in c) for j in (0, 1)], [max(v[j] for v in c) for j in (0, 1)]
        return [(a[0] + z[0]) / 2, (a[1] + z[1]) / 2, z[0] - a[0], z[1] - a[1]]

    # ----- lights, camera -----
    w = bpy.data.worlds.new("w")
    sc.world = w
    w.use_nodes = True
    bg = next(n for n in w.node_tree.nodes if n.type == "BACKGROUND")
    bg.inputs[0].default_value, bg.inputs[1].default_value = [.55 + .45 * x for x in lin(pal["paper"])] + [1], .22

    def light(at, size, power, color=(1, 1, 1)):
        d = bpy.data.lights.new("l", "AREA")
        d.shape, d.size, d.size_y, d.energy, d.color = "RECTANGLE", size[0], size[1], power, color
        o = bpy.data.objects.new("l", d)
        o.location, o.rotation_mode, o.rotation_quaternion = at, "QUATERNION", (-Vector(at)).to_track_quat("-Z", "Y")
        sc.collection.objects.link(o)
    light((-3.4, 5.2, 4.6), (2.6, 2.6), 420, (1, .95, .88))
    light((-6, .8, 2), (1.2, 6), 190)
    light((6, 1.2, 1.4), (.8, 6), 170, (1, .93, .84))
    light((0, 5.5, -4.5), (6, 1.6), 110)
    light((1.5, -4.5, 5), (5, 2), 28)
    ac = [.6 + .4 * x for x in lin(pal["accent"])]
    light((4.5, 3, -4), (1.6, 3), 150, ac)
    cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
    sc.collection.objects.link(cam)
    sc.camera, DIST = cam, 8.2

    sc.render.engine, cy = "CYCLES", sc.cycles
    cy.use_denoising, cy.use_adaptive_sampling, cy.adaptive_threshold, cy.film_transparent_glass = True, True, .03, True
    cy.max_bounces, cy.transparent_max_bounces, cy.sample_clamp_indirect = 8, 16, 4
    try:  # a graphics card, when there is one
        pref = bpy.context.preferences.addons["cycles"].preferences
        for t in ("OPTIX", "CUDA", "METAL", "HIP", "ONEAPI"):
            try:
                pref.compute_device_type = t
            except TypeError:
                continue
            pref.get_devices()
            if any(d.type == t for d in pref.devices):
                for d in pref.devices:
                    d.use = d.type == t
                cy.device = "GPU"
                break
    except Exception:
        pass
    sc.render.film_transparent, sc.render.use_persistent_data = True, True
    for view in ("Khronos PBR Neutral", "Standard"):  # made for products: the colour on screen is the colour in the model
        try:
            sc.view_settings.view_transform = view
            break
        except TypeError:
            pass
    img = sc.render.image_settings

    def shoot(path, fit, size, samples, margin=1.28, dx=0, dy=0):
        side = max(fit[2], fit[3]) * margin
        cam.location = (fit[0] + dx * side, fit[1] + dy * side, DIST)
        cam.data.angle, cam.data.clip_end = 2 * math.atan(side / 2 / DIST), 100
        sc.render.resolution_x = sc.render.resolution_y = size
        sc.render.resolution_percentage, cy.samples, sc.render.filepath = 100, samples, path
        bpy.ops.render.render(write_still=True)
        return side

    out, quick = job["out"], job.get("quick")
    if job["what"] == "stills":
        sc.render.film_transparent, img.file_format, img.quality = False, "JPEG", 90
        floor.is_shadow_catcher = False
        me = material({"kind": "matte", "color": "#f2f2f0"})
        floor.data.materials.append(me)
        bg.inputs[0].default_value, bg.inputs[1].default_value = (1, 1, 1, 1), .3
        sc.view_settings.exposure = -.35
        for n, (r, ex) in {"a": (rots["steps"][0], 0), "b": (rots["steps"][1], 0), "c": (rots["open"], 1)}.items():
            shoot(os.path.join(out, "still-%s.jpg" % n), stand(quat(r), ex), 720, 24)
        return
    if job["what"] == "ads":
        img.file_format, img.quality, sc.render.film_transparent = "JPEG", 92, False
        sc.view_settings.exposure = .3
        floor.is_shadow_catcher = False
        for n, (r, ex, back, ink) in {"1": (rots["hero"], 0, "deep", "paper"), "2": (rots["open"], 1, "paper", "deep"), "3": (rots["buy"], 0, "accent", "deep")}.items():
            floor.hide_render = True
            fit = stand(quat(r), ex)
            side = max(fit[2], fit[3]) * (1.75 if n != "2" else 1.5)
            bg.inputs[0].default_value = lin(pal["paper"]) + [1]
            made = []
            shade = lambda c: bpy.data.materials.new("flat")

            def card(me, color, at):
                m = shade(color)
                m.use_nodes = True
                m.node_tree.nodes.clear()
                e, o = m.node_tree.nodes.new("ShaderNodeEmission"), m.node_tree.nodes.new("ShaderNodeOutputMaterial")
                e.inputs[0].default_value, e.inputs[1].default_value = lin(color) + [1], 2 ** -.3  # flat colour, not lit
                m.node_tree.links.new(e.outputs[0], o.inputs[0])
                me.materials.clear()
                me.materials.append(m)
                ob = bpy.data.objects.new("card", me)
                ob.location = at
                for v in ("visible_diffuse", "visible_glossy", "visible_transmission", "visible_shadow"):
                    setattr(ob, v, False)
                sc.collection.objects.link(ob)
                made.append(ob)
                return ob
            cx, cy0 = fit[0], fit[1] + side * .13
            pl = bpy.data.meshes.new("p")
            pl.from_pydata([(-30, -30, 0), (30, -30, 0), (30, 30, 0), (-30, 30, 0)], [], [(0, 1, 2, 3)])
            card(pl, pal[back], (cx, cy0, -6))
            ws, lines = job["headline"].split(), [""]
            for z in ws:
                lines = lines[:-1] + [lines[-1] + " " + z] if len(lines[-1]) + len(z) < 13 else lines + [z]
            tx = words("\n".join(l.strip() for l in lines if l.strip()), side * .115, job["font"])
            v = pts(tx)
            s = min(1.7, side * .84 / max(1e-6, np.ptp(v[:, 0])), side * .23 / max(1e-6, np.ptp(v[:, 1])))
            to = card(tx, pal[ink], (cx, cy0 + side * .33, 0))
            to.scale = (s, s, s)
            mark = words("הדמיה", side * .032, os.path.join(os.path.dirname(job["font"]), "assistant-hebrew.woff2"))
            card(mark, pal[ink], (cx - side * .43, cy0 - side * .465, 0))
            shoot(os.path.join(out, "ad-%s.jpg" % n), [cx, cy0, side, side], 1080, 48, 1)
            for ob in made:
                bpy.data.objects.remove(ob)
        return

    # the film: every state the page passes through, and the frames between them
    cy.adaptive_threshold = .03 if cy.device == "GPU" else .08
    many, s = len(boxes) > 1, rots["steps"]
    d, ex = rots["dive"], .62 if many else 0
    states = [("hero", rots["hero"], 0)] + [("step", r, 0) for r in s] + [("open", rots["open"], 0), ("open", rots["open"], 1 if many else 0),
              ("dive", d, ex), ("dive", [d[0] + 8, d[1] - 16, d[2]], ex * 1.1), ("dive", [d[0] + 14, d[1] - 30, d[2]], .75 if many else 0), ("buy", rots["buy"], 0)]
    counts = [3, 3, 3, 3, 7, 3, 2, 2, 4] if quick else [7, 7, 7, 6, 16, 6, 4, 4, 9]
    img.file_format, img.color_mode, img.compression = "PNG", "RGBA", 10
    gpu = cy.device == "GPU"  # without a graphics card: a little smaller, so it ends in about half an hour and not in two
    size, small, frames, qs = 800 if quick else 1200 if gpu else 1000, 860, [], [quat(r) for _, r, _ in states]
    os.makedirs(os.path.join(out, "s"), exist_ok=True)
    total = sum(counts) + 1
    view, flat = sc.view_layers[0], None
    if any(m.get("kind") in ("glass", "liquid", "gem") for m in model["materials"].values()):
        flat = material({"kind": "matte", "color": "#ffffff"})  # glass is as see-through as a shadow, so its outline is drawn on its own

    def alpha(path):
        im = bpy.data.images.load(path)
        px = np.empty(im.size[0] ** 2 * 4, np.float32)
        im.pixels.foreach_get(px)
        bpy.data.images.remove(im)
        os.unlink(path)
        return px[3::4].reshape(int(len(px) ** .5) // 2, -1)

    for i, c in enumerate(counts + [1]):
        for j in range(c):
            t = j / c
            t = t * t * (3 - 2 * t)
            a, b = min(i, len(states) - 1), min(i + 1, len(states) - 1)
            f = stand(qs[a].slerp(qs[b], t), states[a][2] + (states[b][2] - states[a][2]) * t)
            n = "%03d.webp" % len(frames)
            near = 5 <= i <= 8  # the close-ups fill more than the screen
            raw = os.path.join(out, "raw.png")
            if os.path.exists(os.path.join(out, "s", n)):  # written last, so this frame is complete
                frames.append([round(float(x), 4) for x in f + [max(f[2], f[3]) * 1.28]])
                continue
            wide = size if quick else int(size * (1.5 if gpu else 1.2)) if near else size
            side = shoot(raw, f, wide, 12 if quick or near and not gpu else 24 if near else 36 if gpu else 16)
            frames.append([round(float(x), 4) for x in f + [side]])
            body = None
            if flat:
                view.material_override, floor.hide_render = flat, True
                shoot(raw[:-4] + "-body.png", f, wide, 1)
                view.material_override, floor.hide_render = None, False
                body = alpha(raw[:-4] + "-body.png")
            im = bpy.data.images.load(raw)
            w = im.size[0]
            px = np.empty(w * w * 4, np.float32)
            im.pixels.foreach_get(px)
            px[3::4] = soften(np, px[3::4].reshape(w, w), body).ravel()
            im.pixels.foreach_set(px)
            im.file_format = "WEBP"
            im.save(filepath=os.path.join(out, n), quality=86)
            im.scale(small, small)
            im.save(filepath=os.path.join(out, "part.webp"), quality=80)
            os.replace(os.path.join(out, "part.webp"), os.path.join(out, "s", n))
            bpy.data.images.remove(im)
            os.unlink(raw)
            print("frame %d/%d" % (len(frames), total), flush=True)
    with open(os.path.join(out, "film.json"), "w", encoding="utf-8") as f:
        json.dump({"pose": pose, "rots": rots, "counts": counts, "frames": frames, "boxes": [[[round(float(x), 4) for x in v] for v in b] for b in boxes], "labels": [l["label"] for l in model["layers"]], "zoom": model.get("zoom", 1), "size": size}, f)


if __name__ == "__main__":
    main()
