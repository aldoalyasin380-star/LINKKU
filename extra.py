"""Chat anonim, leaderboard, dan dashboard admin."""
import hmac, re, secrets, threading, time

from flask import abort, jsonify, redirect, request, send_file, session, url_for

import monitor

lock = threading.Lock()
users = {}      # uid -> data chat (hanya di memori, hilang saat restart)
banned = set()
LINKISH = re.compile(r"(https?://|www\.|\b\S+\.(com|id|net|me|org|xyz)\b|(\d[\s\-.]?){9,})", re.I)


def add_tally(con, name):
    name = " ".join(name.split())[:30]
    if name:
        con.execute("INSERT INTO tally(key,name,n) VALUES(?,?,1) ON CONFLICT(key) DO UPDATE SET n=n+1",
                    (name.casefold(), name))


# ---------- CHAT ----------
def drop(uid, note):
    """Putus pasangan chat. Dipanggil saat lock dipegang."""
    u = users.get(uid)
    other = users.get(u["mate"]) if u and u["mate"] else None
    if other and other["mate"] == uid:
        other.update(mate=None, waiting=False)
        other["inbox"].append({"sys": note})
    if u:
        u.update(mate=None, waiting=False)


def sweep():
    for uid in [k for k, u in users.items() if time.time() - u["seen"] > 15]:
        drop(uid, "Lawan chat keluar.")
        del users[uid]


def match(uid):
    u = users[uid]
    for oid, o in users.items():
        if oid != uid and o["waiting"] and oid != u["last"] and o["last"] != uid:
            for a, b in ((uid, oid), (oid, uid)):
                users[a].update(mate=b, last=b, waiting=False, log=[])
                users[a]["inbox"] = [{"sys": "Ketemu! Sapa dia 👋"}]
            return
    u["waiting"] = True


CHAT = """<h1>Chat anonim</h1><p class="sub"><span id="stat">Ketemu orang acak yang lagi online.</span></p>
<div class="card" id="rules"><h2>Aturan dulu</h2><p>Jangan kasih nama asli, nomor HP, alamat, atau sekolah. Jangan kirim hal jorok atau menghina.
Ada yang bikin gak nyaman? Tekan <b>Lapor</b>: 10 pesan terakhir dikirim ke admin. Selain itu chat gak disimpan.</p>
<button type="button" id="go">Setuju, Cari Teman Chat</button></div>
<div id="room" hidden><div class="card" id="log" style="height:45vh;overflow-y:auto"></div>
<form id="f" style="display:flex;gap:8px"><input id="t" maxlength="300" autocomplete="off" placeholder="Tulis pesan..."><button style="width:90px;margin:4px 0 12px">Kirim</button></form>
<div style="display:flex;gap:8px"><button type="button" class="ghost" id="next">Next ⏭</button><button type="button" class="ghost" id="rep">Lapor 🚩</button></div></div>
<script>
const $=i=>document.getElementById(i);let timer,busy=false;
const api=(p,d={})=>fetch('/chat/'+p,{method:'POST',body:new URLSearchParams({csrf:'{{csrf}}',...d})});
function add(text,mine,sys){const e=document.createElement('div');e.className='msg';e.textContent=(sys?'— ':mine?'Lu: ':'Dia: ')+text;
e.style.color=sys?'#a99cad':mine?'#ff77b8':'#fff';$('log').appendChild(e);$('log').scrollTop=1e9}
async function poll(){if(busy)return;busy=true;try{const r=await api('poll');if(r.ok){const d=await r.json();
for(const m of d.inbox){if(m.sys&&m.sys.startsWith('Ketemu'))$('log').textContent='';add(m.sys||m.msg,false,!!m.sys)}
$('stat').textContent=(d.state==='chat'?'Lagi ngobrol':d.state==='wait'?'Nyari orang...':'Tekan Next buat cari lagi')+' · '+d.online+' online'}}finally{busy=false}}
$('go').onclick=async()=>{const r=await api('next');if(!r.ok){$('stat').textContent='Akses chat ditolak.';return}
$('rules').hidden=true;$('room').hidden=false;timer=setInterval(poll,1500);poll()};
$('next').onclick=async()=>{$('log').textContent='';await api('next');poll()};
$('rep').onclick=async()=>{if(confirm('Laporkan lawan chat ini?')){await api('report');$('log').textContent='';add('Laporan terkirim.',false,true)}};
$('f').onsubmit=async e=>{e.preventDefault();const t=$('t').value.trim();if(!t)return;const r=await api('send',{t});
if(r.ok){add(t,true);$('t').value=''}else add((await r.json()).err,false,true)};
addEventListener('pagehide',()=>navigator.sendBeacon('/chat/leave',new URLSearchParams({csrf:'{{csrf}}'})));
</script>"""


def register(app, db, page, limit, me):
    with app.app_context():
        con = db()
        con.executescript("""
        CREATE TABLE IF NOT EXISTS tally(key TEXT PRIMARY KEY, name TEXT, n INT);
        CREATE TABLE IF NOT EXISTS hidden(key TEXT PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS report(id INTEGER PRIMARY KEY, target TEXT, lines TEXT, created REAL);
        CREATE TABLE IF NOT EXISTS ban(uid TEXT PRIMARY KEY);
        """)
        if "ranked" not in [r["name"] for r in con.execute("PRAGMA table_info(room)")]:
            con.execute("ALTER TABLE room ADD COLUMN ranked INT DEFAULT 0")
        con.commit()
        banned.update(r["uid"] for r in con.execute("SELECT uid FROM ban"))

    def loop():
        while True:
            try:
                monitor.clean()
            except Exception as e:
                print("bersih-bersih gagal:", e, flush=True)
            time.sleep(600)

    threading.Thread(target=loop, daemon=True).start()

    @app.route("/chat")
    def chat():
        me()
        return page("chat", CHAT)

    @app.route("/chat/<act>", methods=["POST"])
    def chat_api(act):
        uid = me()
        if uid in banned:
            return jsonify(err="Kamu diblokir dari chat."), 403
        with lock:
            sweep()
            u = users.setdefault(uid, {"mate": None, "last": None, "waiting": False, "inbox": [], "log": [], "sent": [], "seen": 0})
            u["seen"] = time.time()
            mate = users.get(u["mate"]) if u["mate"] else None
            if act == "next":
                drop(uid, "Lawan chat pindah.")
                u["inbox"] = []
                match(uid)
            elif act == "send":
                text = request.form.get("t", "").strip()[:300]
                u["sent"] = [t for t in u["sent"] if time.time() - t < 10]
                if not mate:
                    return jsonify(err="Belum ada lawan chat."), 409
                if len(u["sent"]) >= 10:
                    return jsonify(err="Pelan-pelan, jangan spam."), 429
                if not text or LINKISH.search(text):
                    return jsonify(err="Link dan nomor telepon gak boleh dikirim."), 400
                u["sent"].append(time.time())
                mate["inbox"].append({"msg": text})
                for side, who in ((u, "pelapor"), (mate, "dilaporkan")):
                    side["log"] = (side["log"] + [f"{who}: {text}"])[-10:]
            elif act == "report":
                if mate:
                    with db() as con:
                        con.execute("INSERT INTO report(target,lines,created) VALUES(?,?,?)",
                                    (u["mate"], "\n".join(u["log"]), time.time()))
                    drop(uid, "Chat diakhiri.")
            elif act == "leave":
                drop(uid, "Lawan chat keluar.")
                users.pop(uid, None)
                return "", 204
            elif act == "poll":
                if u["waiting"]:
                    match(uid)
                inbox, u["inbox"] = u["inbox"], []
                return jsonify(inbox=inbox, online=len(users),
                               state="chat" if u["mate"] else "wait" if u["waiting"] else "idle")
            else:
                abort(404)
        return jsonify(ok=True)

    # ---------- LEADERBOARD ----------
    RANK = """<h1>Leaderboard</h1><p class="sub">Cuma dari room dan confess yang dicentang buat masuk ranking.</p>
    {% for title, rows, unit in boards %}<div class="card"><h2>{{title}}</h2>{% if not rows %}<p class="sub">Belum ada data.</p>{% endif %}
    {% for r in rows %}<div class="row"><div class="meta"><span>{{ ['🥇','🥈','🥉'][loop.index0] if loop.index<=3 else loop.index ~ '.' }} {{r.name}}</span><b>{{r.n}} {{unit}}</b></div>
    <div class="bar"><i style="width:{{100*r.n/rows[0].n}}%"></i></div></div>{% endfor %}</div>{% endfor %}"""

    @app.route("/rank")
    def rank():
        crush = db().execute(
            "SELECT MIN(o.name) name, COUNT(*) n FROM vote v JOIN opt o ON o.id=v.opt JOIN room r ON r.id=v.room "
            "WHERE r.ranked=1 AND lower(o.name) NOT IN (SELECT key FROM hidden) "
            "GROUP BY lower(o.name) ORDER BY n DESC LIMIT 10").fetchall()
        confess = db().execute("SELECT name,n FROM tally WHERE key NOT IN (SELECT key FROM hidden) "
                               "ORDER BY n DESC LIMIT 10").fetchall()
        return page("rank", RANK, boards=[("💘 Top Crush", crush, "suara"), ("💌 Top Confess", confess, "confess")])

    # ---------- ADMIN ----------
    LOGIN = """<h1>Admin</h1>{% if err %}<div class="err">{{err}}</div>{% endif %}<form class="card" method="post">
    <input type="hidden" name="csrf" value="{{csrf}}"><label>Password admin<input type="password" name="pw" required></label><button>Masuk</button></form>"""

    ADMIN = """<h1>Monitoring</h1>{% if msg %}<div class="err">{{msg}}</div>{% endif %}
    <div class="card"><div id="st">{% for k,v in st.items() %}<div class="meta row"><span>{{k}}</span><b style="text-align:right">{{v}}</b></div>{% endfor %}
    <div class="meta row"><span>Lagi di chat</span><b>{{online}}</b></div></div></div>
    {% macro f() %}<input type="hidden" name="csrf" value="{{csrf}}">{% endmacro %}
    <form class="card" method="post">{{f()}}<h2>Data VPS (isi dari panel provider)</h2>
    <label>Expired<input type="date" name="expired" value="{{cfg.get('expired','')}}"></label>
    <label>Sisa kredit sekarang<input type="number" step="any" min="0" name="kredit"></label>
    <label>Biaya per hari<input type="number" step="any" min="0" name="biaya" value="{{cfg.get('biaya','')}}"></label><button name="do" value="vps">Simpan</button></form>
    <form class="card" method="post">{{f()}}<h2>Perawatan</h2><button name="do" value="clean">Bersihin sekarang</button>
    <button class="ghost" name="do" value="backup">Backup sekarang</button>
    {% for b in files %}<a class="row" href="/admin/backup/{{b}}">⬇ {{b}}</a>{% endfor %}</form>
    <div class="card"><h2>Laporan chat</h2>{% for r in reports %}<form method="post" class="row">{{f()}}<input type="hidden" name="id" value="{{r.id}}">
    <div class="msg">{{r.lines or '(belum ada pesan)'}}</div><button class="ghost" name="do" value="ban">Blokir dari chat</button>
    <button class="ghost" name="do" value="ignore">Abaikan</button></form>{% else %}<p class="sub">Kosong.</p>{% endfor %}</div>
    <div class="card"><h2>Room voting</h2>{% for r in rooms %}<form method="post" class="row">{{f()}}<input type="hidden" name="id" value="{{r.id}}">
    <a class="row" href="/v/{{r.id}}">{{r.title}} →</a><button class="ghost" name="do" value="room">Hapus room</button></form>{% else %}<p class="sub">Kosong.</p>{% endfor %}</div>
    <form class="card" method="post">{{f()}}<h2>Sembunyikan nama dari ranking</h2><input name="name" maxlength="40" required>
    <button name="do" value="hide">Sembunyikan</button></form>
    <form method="post">{{f()}}<button class="ghost" name="do" value="logout">Keluar</button></form>
    <script>setInterval(async()=>{const h=await (await fetch('/admin')).text();
    const n=new DOMParser().parseFromString(h,'text/html').getElementById('st');if(n)document.getElementById('st').innerHTML=n.innerHTML},5000)</script>"""

    def is_admin():
        h = monitor.load().get("admin_hash")
        return bool(h) and session.get("admin") == h[:16]

    @app.route("/admin", methods=["GET", "POST"])
    def admin():
        cfg, msg = monitor.load(), None
        if not is_admin():
            err = None
            if request.method == "POST":
                limit("login", 5, 300)
                h = cfg.get("admin_hash")
                if h and hmac.compare_digest(monitor.hash_pw(request.form.get("pw", ""), cfg["admin_salt"]), h):
                    session["admin"] = h[:16]
                    return redirect(url_for("admin"))
                err = "Password salah."
            return page("", LOGIN, err=err)
        if request.method == "POST":
            do, rid = request.form.get("do"), request.form.get("id")
            if do == "logout":
                session.pop("admin")
                return redirect("/")
            if do == "vps":
                try:
                    monitor.set_vps(**{k: request.form.get(k) for k in ("expired", "kredit", "biaya")})
                    msg = "Tersimpan."
                except ValueError:
                    msg = "Format salah."
            elif do == "clean":
                msg = ", ".join(monitor.clean())
            elif do == "backup":
                msg = "Backup dibuat: " + monitor.backup().name
            else:
                with db() as con:
                    if do == "ban":
                        r = con.execute("SELECT target FROM report WHERE id=?", (rid,)).fetchone()
                        if r:
                            con.execute("INSERT OR IGNORE INTO ban VALUES(?)", (r["target"],))
                            con.execute("DELETE FROM report WHERE target=?", (r["target"],))
                            banned.add(r["target"])
                            with lock:
                                drop(r["target"], "Chat diakhiri.")
                                users.pop(r["target"], None)
                    elif do == "ignore":
                        con.execute("DELETE FROM report WHERE id=?", (rid,))
                    elif do == "room":
                        con.execute("DELETE FROM room WHERE id=?", (rid,))
                    elif do == "hide":
                        name = " ".join(request.form.get("name", "").split()).casefold()
                        con.execute("INSERT OR IGNORE INTO hidden VALUES(?)", (name,))
                        msg = "Disembunyikan dari ranking."
        with lock:
            sweep()
            online = len(users)
        return page("", ADMIN, msg=msg, st=monitor.status(), cfg=monitor.load(), online=online,
                    files=[f.name for f in monitor.backups()],
                    reports=db().execute("SELECT * FROM report ORDER BY created DESC LIMIT 20").fetchall(),
                    rooms=db().execute("SELECT * FROM room ORDER BY created DESC LIMIT 30").fetchall())

    @app.route("/admin/backup/<name>")
    def admin_backup(name):
        if not is_admin():
            abort(403)
        f = next((x for x in monitor.backups() if x.name == name), None) or abort(404)
        return send_file(f, as_attachment=True)
