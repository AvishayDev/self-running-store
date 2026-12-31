"""Installs and opens the system. Used by the /setup-ecom command, and works by hand too.

  check                                      what this computer has
  start [--demo] [--no-open]                 run here, and open a private one-time link
  link [--demo] [--server]                   a new one-time link
  status [--demo] [--server]                 what is still missing
  fill                                       save details from JSON on stdin: business, url, limits, market, ids. Never keys or passwords
  tunnel                                     a temporary public address, for a look from outside (needs cloudflared)
  studio                                     put Blender here, so products are rendered and compared to their photos (free, about 1 GB)
  deploy --to root@1.2.3.4 --domain shop.com [--install-docker] [--with-data] [--studio]
  stop [--demo]

Every install makes its own password, keys and data. Nothing here prints a secret except the one-time link."""
import argparse, hashlib, io, json, os, platform, re, secrets, shutil, signal, socket, subprocess, sys, tarfile, time, urllib.error, urllib.request, webbrowser

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COMPOSE = "docker compose -f engine/docker-compose.yml"
FOLDER = "shop-engine"


def die(msg):
    sys.exit("לא הצליח: " + msg)


def folder(demo=False):
    return os.environ.get("DATA_DIR") or os.path.join(ROOT, "data", "demo" if demo else "live")


def read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def private(path, text):
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        f.write(text)


def invite(data, minutes=60):
    """A sign-in token that works once. Only its hash is kept."""
    t = secrets.token_urlsafe(24)
    private(os.path.join(data, "invite.json"), json.dumps({"hash": hashlib.sha256(t.encode()).hexdigest(), "until": time.time() + minutes * 60}))
    return t


def port_of(data):
    return read(os.path.join(data, "run.json")).get("port") or (int(os.environ.get("PORT", 8080)) if os.environ.get("DATA_DIR") else 0)


def alive(port):
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d/health" % port, timeout=3) as r:
            return json.load(r).get("ok") is True
    except (OSError, ValueError):
        return False


def running(data):
    p = port_of(data)
    return p if p and alive(p) else 0


def need_running(data):
    return running(data) or die("המערכת לא פועלת כאן. להפעיל עם start")


def cmd_check(a):
    ver = sys.version_info[:2]
    cloud = os.environ.get("CLAUDE_CODE_REMOTE") == "true"
    print(json.dumps({"system": platform.system(), "python": "%d.%d" % ver, "python_ok": ver >= (3, 10), "cloud_session": cloud, "claude": bool(shutil.which("claude")), "ssh": bool(shutil.which("ssh")),
                      "cloudflared": bool(shutil.which("cloudflared")), "live_running": bool(running(folder())), "demo_running": bool(running(folder(True))),
                      "server": read(os.path.join(ROOT, "data", "deploy.json")) or None}, ensure_ascii=False, indent=1))


def cmd_start(a):
    data = folder(a.demo)
    os.makedirs(data, mode=0o700, exist_ok=True)
    port = running(data)
    if not port:
        for port in list(range(8080, 8100)):
            with socket.socket() as s:
                if s.connect_ex(("127.0.0.1", port)):
                    break
        log = open(os.path.join(data, "server.log"), "a", encoding="utf-8")
        cmd = [sys.executable, os.path.join(ROOT, "engine", "server.py"), "--port", str(port), "--data", data] + (["--demo"] if a.demo else [])
        extra = {"creationflags": 0x208} if os.name == "nt" else {"start_new_session": True}
        p = subprocess.Popen(cmd, stdout=log, stderr=log, stdin=subprocess.DEVNULL, cwd=ROOT, env={**os.environ, "HOST": "127.0.0.1", "PYTHONUTF8": "1"}, **extra)
        for _ in range(120):
            if alive(port):
                break
            if p.poll() is not None:
                die("השרת נעצר. הסיבה בסוף הקובץ " + os.path.join(data, "server.log"))
            time.sleep(0.5)
        else:
            die("השרת לא עלה תוך דקה")
        private(os.path.join(data, "run.json"), json.dumps({"port": port, "pid": p.pid}))
    base = "http://127.0.0.1:%d" % port
    link = base + "/admin#k=" + invite(data)
    print("חנות:           %s\nלוח הבקרה:      %s/admin\nקישור כניסה:    %s\n(הקישור אישי, עובד פעם אחת ולמשך שעה. הסיסמה הקבועה שמורה בקובץ %s)" % (base, base, link, os.path.join(data, "password.txt")))
    if not a.no_open and os.environ.get("CLAUDE_CODE_REMOTE") != "true":
        print("נפתח בדפדפן" if webbrowser.open(link) else "לא נפתח דפדפן. להעתיק את קישור הכניסה")


def cmd_link(a):
    if a.server:
        return print(remote("link").strip())
    data = folder(a.demo)
    port = need_running(data)
    print("%s/admin#k=%s" % (os.environ.get("PUBLIC_URL") or "http://127.0.0.1:%d" % port, invite(data)))


def cmd_status(a):
    if a.server:
        return print(remote("status").strip())
    data = folder(a.demo)
    s = Session(data).get("state")
    print(json.dumps({"store": s["store"], "running": s["running"], "url": s["url"], "steps": s["steps"], "blockers": s["blockers"], "waiting": [x["title"] for x in s["actions"] if x["status"] == "pending"],
                      "warnings": [x["msg"] for x in s["log"] if x["level"] in ("warn", "critical")][:8], "failed_jobs": [j["name"] for j in s["jobs"] if not j["ok"]]}, ensure_ascii=False, indent=1))


class Session:
    """Signs in on this machine the same way the browser does."""

    def __init__(self, data):
        self.base = "http://127.0.0.1:%d/admin/api/" % need_running(data)
        with self.open("invite", {"token": invite(data)}) as r:
            self.cookie = r.headers["Set-Cookie"].split(";")[0]

    def open(self, path, body=None):
        h = {"Content-Type": "application/json", "Cookie": getattr(self, "cookie", "")}
        return urllib.request.urlopen(urllib.request.Request(self.base + path, None if body is None else json.dumps(body).encode(), h), timeout=30)

    def get(self, path):
        with self.open(path) as r:
            return json.load(r)

    def post(self, path, body):
        with self.open(path, body) as r:
            return json.load(r)


FILL = {"business": ("legal_name", "id_number", "address", "phone", "email", "vat_status"), "limits": ("cash_start", "cash_reserve", "ads_daily"), "market": ("niche", "keywords", "watch"),
        "ids": ("META_AD_ACCOUNT", "META_PAGE_ID", "UPLOAD_POST_USER", "MAIL_USER")}


def cmd_fill(a):
    try:
        d = json.loads(sys.stdin.read())
        bad = [k for k in d if k not in FILL and k != "url"] + [k for g in FILL for k in d.get(g, {}) if k not in FILL[g]]
    except (ValueError, TypeError, AttributeError):
        die("צריך JSON תקין")
    if bad:
        die("אי אפשר למלא מכאן: %s. מפתחות וסיסמאות מקלידים בלוח הבקרה" % ", ".join(map(str, bad)))
    s = Session(folder(a.demo))
    try:
        if d.get("business") or "url" in d:
            s.post("store", {k: d[k] for k in ("business", "url") if k in d})
        if d.get("limits"):
            s.post("limits", {"values": d["limits"]})
        if d.get("market"):
            s.post("market", d["market"])
        for k, v in d.get("ids", {}).items():
            s.post("secret", {"name": k, "value": str(v)})
    except urllib.error.HTTPError as e:
        die(json.loads(e.read()).get("error", "HTTP %d" % e.code))
    print("נשמר: " + ", ".join(d))


def cmd_stop(a):
    data = folder(a.demo)
    if not running(data):
        return print("לא פועלת")
    if not a.demo and any(x["status"] == "live" for x in Session(data).get("state")["ads"]):
        die('יש מודעות באוויר שימשיכו להוציא כסף. קודם ללחוץ בלוח על "עצירת הכול"')
    os.kill(read(os.path.join(data, "run.json"))["pid"], signal.SIGTERM)
    os.remove(os.path.join(data, "run.json"))
    print("נעצרה. הנתונים נשמרו")


def cmd_tunnel(a):
    data = folder()
    port = need_running(data)
    exe = shutil.which("cloudflared") or die("צריך להתקין cloudflared")
    log = os.path.join(data, "tunnel.log")
    with open(log, "w") as f:
        p = subprocess.Popen([exe, "tunnel", "--url", "http://127.0.0.1:%d" % port], stdout=f, stderr=f, stdin=subprocess.DEVNULL, **({"creationflags": 0x208} if os.name == "nt" else {"start_new_session": True}))
    for _ in range(60):
        time.sleep(0.5)
        with open(log, encoding="utf-8", errors="replace") as f:
            m = re.search(r"https://[a-z0-9-]+\.trycloudflare\.com", f.read())
        if m:
            Session(data).post("store", {"url": m[0]})
            return print("כתובת זמנית: %s\nלוח הבקרה: %s/admin#k=%s\nהיא מתחלפת בכל הפעלה, ומתאימה לבדיקה בלבד. לסגירה: לעצור את תהליך %d" % (m[0], m[0], invite(data), p.pid))
        if p.poll() is not None:
            break
    die("הכתובת לא נפתחה. הסיבה בקובץ " + log)


# ---------- the owner's server ----------
def ssh(to, cmd, stdin=None, show=False):
    r = subprocess.run(["ssh", "-o", "ConnectTimeout=15", "-o", "BatchMode=yes", "--", to, cmd], input=stdin, stdout=None if show else subprocess.PIPE, stderr=None if show else subprocess.STDOUT)
    return r.returncode, "" if show else r.stdout.decode("utf-8", "replace")


def remote(cmd):
    d = read(os.path.join(ROOT, "data", "deploy.json")) or die("עוד לא הועלה לשרת")
    code, out = ssh(d["to"], "cd %s && %s exec -T shop python3 engine/setup.py %s" % (FOLDER, COMPOSE, cmd))
    return out if code == 0 else die(out[-800:])


def package():
    buf = io.BytesIO()
    skip = lambda t: None if "__pycache__" in t.name or t.name.endswith("/.env") else t
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for p in (".dockerignore", "engine", ".claude/skills/ecom-auto", ".claude/skills/ecom-build"):
            tar.add(os.path.join(ROOT, p), p, filter=skip)
    return buf.getvalue()


def cmd_studio(a):
    raise SystemExit(subprocess.call([sys.executable, os.path.join(ROOT, ".claude", "skills", "ecom-auto", "studio.py"), "setup"]))


def cmd_deploy(a):
    if not re.fullmatch(r"[a-z_][a-z0-9_-]*@[A-Za-z0-9][A-Za-z0-9.-]*", a.to) or not re.fullmatch(r"([a-z0-9]([a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}", a.domain):
        die("הפורמט הוא --to root@1.2.3.4 --domain myshop.com")
    live = folder()
    if a.with_data and running(live):
        die("קודם לעצור את המערכת כאן (stop), כדי ששתי מערכות לא יעבדו על אותן הזמנות")
    code, out = ssh(a.to, "docker compose version")
    if code == 255:
        die("אין חיבור לשרת. לבדוק שמפתח ה־SSH שלך נמצא בשרת. " + out[-300:])
    if code:
        if not a.install_docker:
            die("אין Docker בשרת. להריץ שוב עם --install-docker כדי להתקין אותו מ־get.docker.com")
        print("מתקין Docker בשרת...", flush=True)
        if ssh(a.to, "curl -fsSL https://get.docker.com | sh", show=True)[0]:
            die("ההתקנה של Docker נכשלה")
    host = a.to.split("@")[1]
    try:
        want, got = socket.gethostbyname(host), socket.gethostbyname(a.domain)
    except OSError:
        want, got = host, ""
    if want != got:
        die("הדומיין עוד לא מפנה לשרת. אצל מי שמכר את הדומיין מוסיפים רשומת A: שם @, ערך %s. עכשיו הוא מפנה אל: %s" % (want, got or "שום מקום"))
    print("מעביר קבצים...", flush=True)
    if ssh(a.to, "mkdir -p {0} && rm -rf {0}/engine {0}/.claude && tar xz -C {0} && printf 'DOMAIN={1}\\nSTUDIO={2}\\n' > {0}/engine/.env".format(FOLDER, a.domain, int(a.studio)), package())[0]:
        die("העברת הקבצים נכשלה")
    up = "cd %s && %s " % (FOLDER, COMPOSE)
    print("בונה ומפעיל, זה לוקח כמה דקות בפעם הראשונה...", flush=True)
    if ssh(a.to, up + "build", show=True)[0]:
        die("הבנייה נכשלה")
    if a.with_data:
        code, out = ssh(a.to, up + "run --rm -T --no-deps --entrypoint sh shop -c 'test -e /data/engine.db'")
        if code == 0:
            die("בשרת כבר יש נתונים. לא דורס אותם")
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tar:
            for n in os.listdir(live):
                if n not in ("run.json", "server.log", "tunnel.log", "invite.json"):
                    tar.add(os.path.join(live, n), n)
        code, out = ssh(a.to, up + "run --rm -T --no-deps --user root --entrypoint sh shop -c 'tar xz -C /data && chown -R shop /data'", buf.getvalue())
        if code:
            die("העברת הנתונים נכשלה: " + out[-300:])
    if ssh(a.to, up + "up -d", show=True)[0]:
        die("ההפעלה נכשלה")
    os.makedirs(os.path.join(ROOT, "data"), exist_ok=True)
    private(os.path.join(ROOT, "data", "deploy.json"), json.dumps({"to": a.to, "domain": a.domain}))
    url = "https://" + a.domain
    for _ in range(45):
        try:
            with urllib.request.urlopen(url + "/health", timeout=5) as r:
                if r.status == 200:
                    break
        except OSError:
            time.sleep(2)
    else:
        die("המערכת הועלתה, אבל %s עוד לא עונה. לבדוק שפורטים 80 ו־443 פתוחים בשרת, ולנסות שוב בעוד כמה דקות" % url)
    link = remote("link").strip()
    print("באוויר: %s\nקישור כניסה אישי, פעם אחת: %s" % (url, link))
    if not a.no_open and os.environ.get("CLAUDE_CODE_REMOTE") != "true":
        webbrowser.open(link)


def main():
    for s in (sys.stdout, sys.stderr):
        s.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["check", "start", "link", "status", "fill", "tunnel", "studio", "deploy", "stop"])
    for f in ("demo", "no-open", "server", "install-docker", "with-data", "studio"):
        ap.add_argument("--" + f, action="store_true")
    ap.add_argument("--to", default="")
    ap.add_argument("--domain", default="")
    a = ap.parse_args()
    globals()["cmd_" + a.cmd](a)


if __name__ == "__main__":
    main()
