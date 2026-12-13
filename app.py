"""LINKKU - 1 web, 2 fungsi: upload gambar & pendekin link."""
import os, secrets, sqlite3, string
from contextlib import closing
from urllib.parse import urlsplit

from flask import Flask, Response, abort, redirect, render_template_string, request, send_from_directory
from PIL import Image, ImageOps
from werkzeug.middleware.proxy_fix import ProxyFix

BASE = os.path.dirname(os.path.abspath(__file__))
UPLOADS = os.path.join(BASE, "uploads")
DB = os.path.join(BASE, "links.db")
PASSWORD = os.environ.get("LINKKU_PASSWORD", "")  # kosong = siapa aja boleh upload

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 10 * 1024 * 1024  # maks 10 MB
app.wsgi_app = ProxyFix(app.wsgi_app, x_proto=1, x_host=1)  # biar link-nya https di belakang Cloudflare
Image.MAX_IMAGE_PIXELS = 30_000_000
os.makedirs(UPLOADS, exist_ok=True)


def query(sql, args=()):
    with closing(sqlite3.connect(DB, timeout=10)) as con, con:
        return con.execute(sql, args).fetchone()


query("CREATE TABLE IF NOT EXISTS links (code TEXT PRIMARY KEY, kind TEXT NOT NULL, target TEXT NOT NULL)")


def new_code(n=5):
    chars = string.ascii_letters + string.digits
    while True:
        code = "".join(secrets.choice(chars) for _ in range(n))
        if not query("SELECT 1 FROM links WHERE code=?", (code,)):
            return code


def save_image(stream, code):
    """Cek beneran gambar, kompres, buang metadata (termasuk lokasi GPS)."""
    img = Image.open(stream)
    if img.format not in ("JPEG", "PNG", "WEBP", "GIF"):
        raise ValueError("format")
    if img.format == "GIF":  # disimpen apa adanya biar animasinya jalan
        img.verify()
        stream.seek(0)
        name = code + ".gif"
        with open(os.path.join(UPLOADS, name), "wb") as out:
            out.write(stream.read())
        return name
    transparent = img.mode in ("RGBA", "LA", "PA") or "transparency" in img.info
    img = ImageOps.exif_transpose(img)
    img = img.convert("RGBA" if transparent else "RGB")
    img.thumbnail((1920, 1920))
    name = code + ".webp"
    img.save(os.path.join(UPLOADS, name), "WEBP", quality=82)
    return name


@app.before_request
def guard():
    # Password cuma buat halaman utama & bikin link. Link hasil tetep publik.
    if PASSWORD and request.endpoint in ("index", "upload", "shorten"):
        auth = request.authorization
        if not auth or not secrets.compare_digest((auth.password or "").encode(), PASSWORD.encode()):
            return Response("Butuh password", 401, {"WWW-Authenticate": 'Basic realm="LINKKU"'})


def page(tab="img", result=None, error=None, status=200):
    return render_template_string(HTML, tab=tab, result=result, error=error), status


@app.get("/")
def index():
    tab = "link" if request.args.get("tab") == "link" else "img"
    result = None
    code = request.args.get("new", "")
    row = query("SELECT kind FROM links WHERE code=?", (code,))
    if row:
        tab = row[0]
        result = f"{request.host_url}{'i' if tab == 'img' else 's'}/{code}"
    return page(tab, result)


@app.post("/upload")
def upload():
    f = request.files.get("file")
    if not f or not f.filename:
        return page("img", error="Pilih gambarnya dulu.", status=400)
    code = new_code()
    try:
        name = save_image(f.stream, code)
    except Exception:
        return page("img", error="File itu bukan gambar JPG/PNG/WEBP/GIF yang valid.", status=400)
    query("INSERT INTO links VALUES (?, 'img', ?)", (code, name))
    return redirect(f"/?new={code}", 303)


@app.post("/shorten")
def shorten():
    url = request.form.get("url", "").strip()
    try:
        parts = urlsplit(url)
        ok = parts.scheme in ("http", "https") and parts.netloc and len(url) <= 2000 and url.isprintable()
    except ValueError:
        ok = False
    if not ok:
        return page("link", error="Link harus diawali http:// atau https://", status=400)
    code = new_code()
    query("INSERT INTO links VALUES (?, 'link', ?)", (code, url))
    return redirect(f"/?new={code}", 303)


@app.get("/i/<code>")
def show_img(code):
    row = query("SELECT target FROM links WHERE code=? AND kind='img'", (code,))
    if not row:
        abort(404, "Gambar ga ketemu")
    res = send_from_directory(UPLOADS, row[0])
    res.headers["X-Content-Type-Options"] = "nosniff"
    return res


@app.get("/s/<code>")
def go(code):
    row = query("SELECT target FROM links WHERE code=? AND kind='link'", (code,))
    if not row:
        abort(404, "Link ga ketemu")
    return redirect(row[0])


@app.errorhandler(413)
def too_big(_):
    return page("img", error="Kegedean, maksimal 10 MB.", status=413)


HTML = """<!DOCTYPE html>
<html lang="id"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>LINKKU</title>
<link href="https://fonts.googleapis.com/css2?family=Poppins:wght@400;600;800&display=swap" rel="stylesheet">
<style>
*{box-sizing:border-box}
body{margin:0;background:#0f0f0f;color:#fff;font-family:Poppins,sans-serif;padding:24px 16px;text-align:center}
main{max-width:450px;margin:auto}
.card{background:#1a1a1a;padding:20px;border-radius:18px;border:1px solid #7c3aed;box-shadow:0 0 32px #7c3aed33;margin-bottom:16px}
h1{font-size:34px;font-weight:800;margin:4px 0}h1 span{color:#a855f7;text-shadow:0 0 18px #a855f7}
h2{font-size:16px;margin:0 0 10px}
p{color:#aaa;font-size:14px;margin:0 0 18px}
.tab{display:flex;gap:10px;margin-bottom:16px}
.tab a{flex:1;padding:14px 6px;background:#222;border-radius:12px;color:#fff;text-decoration:none;font-weight:600;font-size:14px}
.tab a.active{background:linear-gradient(90deg,#7c3aed,#3b82f6)}
input{width:100%;padding:13px;border-radius:10px;border:1px solid #333;background:#111;color:#fff;font:inherit;font-size:16px}
button{font:inherit;font-weight:600;color:#fff;border:0;border-radius:10px;cursor:pointer;background:linear-gradient(90deg,#7c3aed,#3b82f6)}
.main{width:100%;padding:13px;margin-top:12px}
.box{background:#111;padding:14px;border-radius:12px;margin-top:16px;overflow-wrap:anywhere}
.err{color:#fca5a5;border:1px solid #7f1d1d}
.box img{max-width:100%;border-radius:10px;margin-top:12px}
a{color:#c084fc}
ul{list-style:none;margin:0;padding:0;text-align:left}
li{display:flex;gap:10px;align-items:center;padding:9px 0;border-top:1px solid #2a2a2a;font-size:13px}
li a{flex:1;min-width:0;overflow-wrap:anywhere}
li button{padding:8px 14px}
</style></head><body><main>
<div class="card">
<h1>LINK<span>KU</span> 🔥</h1>
<p>1 Web, 2 Fungsi. Upload &amp; Pendekin Link.</p>
<nav class="tab">
<a href="/?tab=img" class="{{ 'active' if tab=='img' }}">📸 Gambar</a>
<a href="/?tab=link" class="{{ 'active' if tab=='link' }}">🔗 Pendekin Link</a>
</nav>
{% if tab=='img' %}
<form method="post" action="/upload" enctype="multipart/form-data">
<input type="file" name="file" accept="image/jpeg,image/png,image/webp,image/gif" required>
<button class="main">UPLOAD &amp; JADIIN LINK</button></form>
{% else %}
<form method="post" action="/shorten">
<input type="url" name="url" placeholder="Paste link panjang di sini..." required>
<button class="main">PENDEKIN LINK</button></form>
{% endif %}
{% if error %}<div class="box err">{{ error }}</div>{% endif %}
{% if result %}
<div class="box">✅ Link lu:<br><a id="result" href="{{ result }}">{{ result }}</a>
<button class="main" data-copy="{{ result }}">📋 COPY LINK</button>
{% if tab=='img' %}<img src="{{ result }}" alt="Hasil upload">{% endif %}</div>
{% endif %}
</div>
<div class="card"><h2>Riwayat Link Lu</h2><ul id="history"></ul></div>
</main>
<script>
let items = [];
try { items = JSON.parse(localStorage.getItem("linkku")) || []; } catch (e) {}
const result = document.getElementById("result");
if (result) {
  items = [result.href, ...items.filter(x => x !== result.href)].slice(0, 20);
  try { localStorage.setItem("linkku", JSON.stringify(items)); } catch (e) {}
}
const list = document.getElementById("history");
for (const url of items) {
  const li = document.createElement("li"), a = document.createElement("a"), b = document.createElement("button");
  a.href = a.textContent = url;
  b.textContent = "Copy"; b.dataset.copy = url;
  li.append(a, b); list.append(li);
}
if (!items.length) list.innerHTML = "<li>Belum ada link.</li>";
document.addEventListener("click", async e => {
  const b = e.target.closest("[data-copy]");
  if (!b) return;
  try { await navigator.clipboard.writeText(b.dataset.copy); }
  catch (err) { prompt("Copy manual:", b.dataset.copy); return; }
  const old = b.textContent; b.textContent = "Ke-copy!";
  setTimeout(() => b.textContent = old, 1200);
});
</script>
</body></html>"""

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=34086)
