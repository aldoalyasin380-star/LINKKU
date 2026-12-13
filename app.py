"""CONFESS+ : voting, chat anonim, private confess, leaderboard (Flask)."""
import base64, hashlib, io, logging, os, secrets, sqlite3, threading, time
from pathlib import Path

from flask import Flask, abort, g, jsonify, redirect, render_template_string, request, session, url_for
from PIL import Image, ImageOps
from werkzeug.security import check_password_hash, generate_password_hash

import extra

BASE = Path(__file__).parent
DATA = Path(os.environ.get("CONFESS_DATA", BASE / "data"))
DATA.mkdir(exist_ok=True)
DB = DATA / "confess.db"
KEY = DATA / "secret.key"
if not KEY.exists():
    KEY.write_text(secrets.token_hex(32))
    KEY.chmod(0o600)

app = Flask(__name__)
app.secret_key = KEY.read_text()
app.config.update(MAX_CONTENT_LENGTH=6 * 1024 * 1024, SESSION_COOKIE_SAMESITE="Lax",
                  SESSION_COOKIE_HTTPONLY=True, PERMANENT_SESSION_LIFETIME=86400 * 30)

DAY = 86400
MAX_WRONG = 5


def connect():
    con = sqlite3.connect(DB, timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    con.execute("PRAGMA secure_delete=ON")  # data terhapus ditimpa, bukan cuma ditandai
    return con


with connect() as c:
    c.executescript("""
    CREATE TABLE IF NOT EXISTS room(id TEXT PRIMARY KEY, title TEXT, owner TEXT, closed INT DEFAULT 0, created REAL);
    CREATE TABLE IF NOT EXISTS opt(id INTEGER PRIMARY KEY, room TEXT REFERENCES room(id) ON DELETE CASCADE, name TEXT);
    CREATE TABLE IF NOT EXISTS vote(room TEXT REFERENCES room(id) ON DELETE CASCADE, voter TEXT,
                                    opt INT, PRIMARY KEY(room, voter));
    CREATE TABLE IF NOT EXISTS secret(id TEXT PRIMARY KEY, pw TEXT, body TEXT, photo BLOB,
                                      mode TEXT, expires REAL, wrong INT DEFAULT 0);
    """)


def db():
    if "db" not in g:
        g.db = connect()
    return g.db


@app.teardown_appcontext
def close_db(_):
    con = g.pop("db", None)
    if con:
        con.close()


def purge():
    with connect() as con:
        con.execute("DELETE FROM secret WHERE expires < ?", (time.time(),))


def purge_loop():
    while True:
        purge()
        time.sleep(300)


threading.Thread(target=purge_loop, daemon=True).start()

hits = {}


def limit(name, n, per):
    """Batasi spam per IP (disimpan di memori saja)."""
    ip = request.headers.get("CF-Connecting-IP", request.remote_addr)
    now = time.time()
    k = (name, ip)
    hits[k] = [t for t in hits.get(k, []) if now - t < per]
    if len(hits[k]) >= n:
        abort(429)
    hits[k].append(now)


def me():
    if "uid" not in session:
        session.permanent = True
        session["uid"] = secrets.token_hex(12)
    return hashlib.sha256(session["uid"].encode()).hexdigest()


def csrf():
    if "csrf" not in session:
        session["csrf"] = secrets.token_hex(16)
    return session["csrf"]


@app.before_request
def check_csrf():
    if request.method == "POST":
        sent = request.form.get("csrf", "")
        if not session.get("csrf") or not secrets.compare_digest(sent, session["csrf"]):
            abort(400)


@app.after_request
def headers(r):
    r.headers["Cache-Control"] = "no-store"
    r.headers["Referrer-Policy"] = "no-referrer"
    r.headers["X-Robots-Tag"] = "noindex"
    r.headers["X-Frame-Options"] = "DENY"
    return r


LAYOUT = """<!doctype html><html lang="id"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>CONFESS+</title>
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;600&family=Poppins:wght@700&display=swap" rel="stylesheet">
<style>
*{box-sizing:border-box}
body{margin:0;background:#0d0d0d;color:#f6eef7;font:15px/1.55 Inter,system-ui,sans-serif;padding:20px 16px 110px}
main{max-width:460px;margin:auto}
h1,h2,.logo{font-family:Poppins,system-ui,sans-serif;font-weight:700;line-height:1.25;overflow-wrap:anywhere}
h1{font-size:25px;margin:14px 0 4px}h2{font-size:17px;margin:0 0 8px}
.logo{font-size:19px;background:linear-gradient(90deg,#ff3d9a,#a855f7);-webkit-background-clip:text;background-clip:text;color:transparent}
.sub{color:#a99cad;margin:0 0 16px}
.card{background:#17131a;border:1px solid #33203a;border-radius:20px;padding:18px;margin-bottom:18px;box-shadow:0 0 38px #ff3d9a30}
input,textarea,select{width:100%;background:#0f0c11;color:#fff;border:1px solid #3b2a44;border-radius:12px;padding:12px;font:inherit;margin:4px 0 12px}
:focus-visible{outline:2px solid #ff77b8;outline-offset:2px}
button,.btn{display:block;width:100%;border:0;border-radius:14px;padding:13px;cursor:pointer;text-align:center;text-decoration:none;color:#fff;font:700 15px Poppins,system-ui,sans-serif;background:linear-gradient(90deg,#e6237f,#8b3cf0)}
.ghost{background:#241b29;margin-top:10px}
.row{display:block;margin-bottom:12px;color:inherit;text-decoration:none}
.meta{display:flex;justify-content:space-between;gap:10px;overflow-wrap:anywhere}
#st span{flex-shrink:0}
.bar{height:10px;background:#241b29;border-radius:9px;overflow:hidden;margin-top:4px}
.bar i{display:block;height:100%;background:linear-gradient(90deg,#ff3d9a,#a855f7);transition:width .6s}
.pick{display:flex;gap:10px;align-items:center;padding:12px;border:1px solid #3b2a44;border-radius:12px;margin-bottom:8px;cursor:pointer;overflow-wrap:anywhere}
.pick input{width:auto;margin:0;accent-color:#ff3d9a}
.err{background:#3a1222;border:1px solid #a52a5c;border-radius:12px;padding:12px;margin-bottom:14px}
.msg{white-space:pre-wrap;overflow-wrap:anywhere}
img{max-width:100%;border-radius:14px;margin-top:10px}
nav{position:fixed;left:0;right:0;bottom:0;display:flex;background:#130f16;border-top:1px solid #33203a;padding:8px 6px calc(8px + env(safe-area-inset-bottom))}
nav a{flex:1;text-align:center;color:#8f8295;text-decoration:none;font-size:12px;border-radius:12px;padding:6px 0}
nav a span{display:block;font-size:21px}nav a.on{color:#ff77b8;background:#2a1530}
</style></head><body><main><div class="logo">CONFESS+</div>{{ body|safe }}</main>
<nav>{% for k,i,t,u in [('vote','🗳️','Voting','/'),('chat','💬','Chat','/chat'),('private','🔒','Private','/private'),('rank','🏆','Rank','/rank')] %}
<a href="{{u}}" class="{{'on' if tab==k}}"><span>{{i}}</span>{{t}}</a>{% endfor %}</nav></body></html>"""


def page(tab, tpl, code=200, **kw):
    body = render_template_string(tpl, csrf=csrf(), **kw)
    return render_template_string(LAYOUT, body=body, tab=tab), code


# ---------- VOTING ----------
HOME = """<h1>Voting anonim</h1><p class="sub">Bikin room, sebar link-nya, hasilnya naik live.</p>
{% if err %}<div class="err">{{err}}</div>{% endif %}
<form class="card" method="post"><input type="hidden" name="csrf" value="{{csrf}}">
<label>Pertanyaan<input name="title" maxlength="100" required placeholder="Siapa paling lucu di kelas?"></label>
<label>Pilihan (satu per baris, 2 sampai 12)<textarea name="options" rows="5" required></textarea></label>
<label class="pick"><input type="checkbox" name="ranked" value="1">Masukin hasilnya ke Top Crush</label>
<button>Buat Room</button></form>
{% if rooms %}<div class="card"><h2>Room buatan lu</h2>{% for r in rooms %}
<a class="row" href="/v/{{r.id}}">{{r.title}} →</a>{% endfor %}</div>{% endif %}"""


@app.route("/", methods=["GET", "POST"])
def home():
    uid, err = me(), None
    if request.method == "POST":
        limit("room", 5, 600)
        title = request.form.get("title", "").strip()[:100]
        names = list(dict.fromkeys(x.strip()[:40] for x in request.form.get("options", "").splitlines() if x.strip()))
        if title and 2 <= len(names) <= 12:
            rid = secrets.token_urlsafe(6)
            with db() as con:
                con.execute("INSERT INTO room(id,title,owner,created,ranked) VALUES(?,?,?,?,?)",
                            (rid, title, uid, time.time(), 1 if request.form.get("ranked") else 0))
                con.executemany("INSERT INTO opt(room,name) VALUES(?,?)", [(rid, n) for n in names])
            return redirect(url_for("room", rid=rid))
        err = "Isi pertanyaan dan 2 sampai 12 pilihan yang berbeda."
    rooms = db().execute("SELECT * FROM room WHERE owner=? ORDER BY created DESC LIMIT 20", (uid,)).fetchall()
    return page("vote", HOME, err=err, rooms=rooms)


def get_room(rid):
    return db().execute("SELECT * FROM room WHERE id=?", (rid,)).fetchone() or abort(404)


def results(rid):
    return [dict(r) for r in db().execute(
        "SELECT o.id, o.name, COUNT(v.voter) n FROM opt o LEFT JOIN vote v ON v.opt=o.id "
        "WHERE o.room=? GROUP BY o.id ORDER BY o.id", (rid,))]


ROOM = """<h1>{{room.title}}</h1><p class="sub"><span id="total">{{total}}</span> suara{% if room.closed %} · voting ditutup{% endif %}</p>
{% if not voted and not room.closed %}<form class="card" method="post"><input type="hidden" name="csrf" value="{{csrf}}">
{% for o in res %}<label class="pick"><input type="radio" name="opt" value="{{o.id}}" required>{{o.name}}</label>{% endfor %}
<button>Kirim Suara</button></form>{% endif %}
<div class="card"><h2>Hasil live</h2>{% for o in res %}<div class="row" data-id="{{o.id}}">
<div class="meta"><span>{{o.name}}</span><b>{{o.n}}</b></div>
<div class="bar"><i style="width:{{ (100*o.n/total) if total else 0 }}%"></i></div></div>{% endfor %}</div>
<button type="button" onclick="navigator.clipboard.writeText(location.href);this.textContent='Link tersalin ✓'">Salin Link Room</button>
{% if owner %}<form method="post" action="/v/{{room.id}}/admin"><input type="hidden" name="csrf" value="{{csrf}}">
{% if not room.closed %}<button class="ghost" name="do" value="close">Tutup voting</button>{% endif %}
<button class="ghost" name="do" value="delete" onclick="return confirm('Hapus room ini?')">Hapus room</button></form>{% endif %}
<script>
setInterval(async()=>{const r=await fetch(location.pathname+'/data');if(!r.ok)return;const d=await r.json();
const t=d.reduce((a,o)=>a+o.n,0);document.getElementById('total').textContent=t;
for(const o of d){const e=document.querySelector('[data-id="'+o.id+'"]');e.querySelector('b').textContent=o.n;
e.querySelector('i').style.width=(t?100*o.n/t:0)+'%'}},3000)
</script>"""


@app.route("/v/<rid>", methods=["GET", "POST"])
def room(rid):
    r, uid = get_room(rid), me()
    if request.method == "POST":
        limit("vote", 60, 600)  # longgar: satu WiFi sekolah = satu IP
        o = db().execute("SELECT id FROM opt WHERE id=? AND room=?", (request.form.get("opt"), rid)).fetchone()
        if o and not r["closed"]:
            with db() as con:
                con.execute("INSERT OR IGNORE INTO vote VALUES(?,?,?)", (rid, uid, o["id"]))
        return redirect(url_for("room", rid=rid))
    res = results(rid)
    voted = db().execute("SELECT 1 FROM vote WHERE room=? AND voter=?", (rid, uid)).fetchone()
    return page("vote", ROOM, room=r, res=res, total=sum(x["n"] for x in res), voted=voted, owner=r["owner"] == uid)


@app.route("/v/<rid>/data")
def room_data(rid):
    get_room(rid)
    return jsonify(results(rid))


@app.route("/v/<rid>/admin", methods=["POST"])
def room_admin(rid):
    if get_room(rid)["owner"] != me():
        abort(403)
    delete = request.form.get("do") == "delete"
    with db() as con:
        con.execute("DELETE FROM room WHERE id=?" if delete else "UPDATE room SET closed=1 WHERE id=?", (rid,))
    return redirect("/" if delete else url_for("room", rid=rid))


# ---------- PRIVATE CONFESS ----------
NEW = """<h1>Private confess</h1><p class="sub">Cuma yang pegang link dan password yang bisa buka.</p>
{% if err %}<div class="err">{{err}}</div>{% endif %}
{% if link %}<div class="card"><h2>Confess siap dikirim</h2><input readonly value="{{link}}" onclick="this.select()">
<button type="button" onclick="navigator.clipboard.writeText('{{link}}');this.textContent='Link tersalin ✓'">Salin Link</button>
<p class="sub">Kirim password-nya lewat chat terpisah.</p></div>{% endif %}
<form class="card" method="post" enctype="multipart/form-data"><input type="hidden" name="csrf" value="{{csrf}}">
<label>Isi confess<textarea name="body" rows="5" maxlength="2000" required></textarea></label>
<label>Foto (opsional, maks 5 MB)<input type="file" name="photo" accept="image/*"></label>
<label>Buat siapa? (opsional, nama panggilan)<input name="to" maxlength="30"></label>
<label class="pick"><input type="checkbox" name="count" value="1">Hitung nama ini di Top Confess (nama tampil publik)</label>
<label>Password (min. 4 karakter)<input type="password" name="pw" minlength="4" maxlength="64" required></label>
<label>Kapan dihapus<select name="mode"><option value="once">Dibuka 1x (hangus kalau 24 jam gak dibuka)</option>
<option value="day">Hapus 24 jam (bisa dibuka berkali-kali)</option></select></label>
<button>Kunci & Buat Link</button></form>"""


def clean_photo(f):
    """Tulis ulang gambar: buang EXIF/GPS dan tolak file yang bukan gambar."""
    im = Image.open(f.stream)
    im = ImageOps.exif_transpose(im).convert("RGB")
    im.thumbnail((1600, 1600))
    out = io.BytesIO()
    im.save(out, "JPEG", quality=85)
    return out.getvalue()


@app.route("/private", methods=["GET", "POST"])
def private():
    err = link = None
    if request.method == "POST":
        limit("secret", 10, 600)
        body = request.form.get("body", "").strip()[:2000]
        pw = request.form.get("pw", "")
        mode = "day" if request.form.get("mode") == "day" else "once"
        f, photo = request.files.get("photo"), None
        if f and f.filename:
            try:
                photo = clean_photo(f)
            except Exception:
                err = "File itu bukan gambar yang bisa dibaca."
        if not err and (not body or not 4 <= len(pw) <= 64):
            err = "Isi confess dan password minimal 4 karakter."
        if not err:
            sid = secrets.token_urlsafe(12)
            with db() as con:
                con.execute("INSERT INTO secret(id,pw,body,photo,mode,expires) VALUES(?,?,?,?,?,?)",
                            (sid, generate_password_hash(pw), body, photo, mode, time.time() + DAY))
                if request.form.get("count"):
                    extra.add_tally(con, request.form.get("to", ""))
            link = request.host_url.rstrip("/") + url_for("open_secret", sid=sid)
            if request.headers.get("X-Forwarded-Proto") == "https":
                link = link.replace("http://", "https://", 1)
    return page("private", NEW, err=err, link=link)


GONE = """<div class="card"><h2>Confess sudah gak ada</h2><p>Sudah dibuka, kedaluwarsa, atau link-nya salah.</p>
<a class="btn" href="/private">Buat confess baru</a></div>"""

LOCK = """<h1>Ada confess buat lu 🔒</h1><p class="sub">{{'Cuma bisa dibuka sekali. Siap-siap sebelum buka.' if mode=='once' else 'Terhapus otomatis setelah 24 jam.'}}</p>
{% if err %}<div class="err">{{err}}</div>{% endif %}
<form class="card" method="post"><input type="hidden" name="csrf" value="{{csrf}}">
<label>Password<input type="password" name="pw" required autofocus></label><button>Buka</button></form>"""

SHOW = """<h1>Isi confess 💌</h1><p class="sub">{{'Sudah dihapus dari server. Kalau halaman ditutup, hilang.' if mode=='once' else 'Bisa dibuka lagi sampai 24 jam sejak dibuat.'}}</p>
<div class="card"><div class="msg">{{body}}</div>{% if photo %}<img alt="Foto confess" src="data:image/jpeg;base64,{{photo}}">{% endif %}</div>"""


@app.route("/s/<sid>", methods=["GET", "POST"])
def open_secret(sid):
    # GET tidak pernah menghapus, jadi preview link WhatsApp gak bikin hangus.
    s = db().execute("SELECT * FROM secret WHERE id=? AND expires>?", (sid, time.time())).fetchone()
    if not s:
        return page("private", GONE, 404)
    if request.method == "GET":
        return page("private", LOCK, mode=s["mode"], err=None)
    limit("open", 30, 600)
    if not check_password_hash(s["pw"], request.form.get("pw", "")):
        with db() as con:
            con.execute("UPDATE secret SET wrong=wrong+1 WHERE id=?", (sid,))
            gone = con.execute("DELETE FROM secret WHERE id=? AND wrong>=?", (sid, MAX_WRONG)).rowcount
        if gone:
            return page("private", GONE, 404)
        return page("private", LOCK, 403, mode=s["mode"], err=f"Password salah. {MAX_WRONG}x salah, confess hangus.")
    if s["mode"] == "once":
        with db() as con:  # hanya satu request yang berhasil menghapus = hanya satu yang bisa baca
            if con.execute("DELETE FROM secret WHERE id=?", (sid,)).rowcount != 1:
                return page("private", GONE, 404)
    photo = base64.b64encode(s["photo"]).decode() if s["photo"] else None
    return page("private", SHOW, body=s["body"], photo=photo, mode=s["mode"])


@app.errorhandler(400)
@app.errorhandler(403)
@app.errorhandler(404)
@app.errorhandler(413)
@app.errorhandler(429)
def error(e):
    text = {400: "Sesi habis. Balik, refresh, lalu coba lagi.", 403: "Gak boleh akses.",
            404: "Halaman gak ketemu.", 413: "Foto kegedean (maks 5 MB).",
            429: "Kebanyakan request. Tunggu sebentar."}[e.code]
    return page("", '<div class="card"><p>{{text}}</p><a class="btn" href="/">Ke beranda</a></div>', e.code, text=text)


extra.register(app, db, page, limit, me)

if __name__ == "__main__":
    logging.getLogger("werkzeug").setLevel(logging.ERROR)  # jangan catat IP pengunjung
    app.run(host="127.0.0.1", port=int(os.environ.get("PORT", 8090)), threaded=True)
