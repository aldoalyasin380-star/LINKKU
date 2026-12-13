#!/usr/bin/env python3
"""Monitoring, bersih-bersih, backup CONFESS+. Hanya pakai library bawaan Python.

  python3 monitor.py                  status
  python3 monitor.py watch            status, refresh tiap 3 detik
  python3 monitor.py set --expired 2027-01-31 --kredit 50000 --biaya 1500
  python3 monitor.py password         bikin password admin baru
  python3 monitor.py backup | clean | list
  python3 monitor.py restore FILE     (jalankan ./stop.sh dulu)
  python3 monitor.py autostart        nyala otomatis setelah VPS reboot
"""
import datetime as dt
import hashlib, json, os, secrets, shutil, sqlite3, subprocess, sys, tarfile, tempfile, time
from pathlib import Path

BASE = Path(__file__).resolve().parent
DATA = Path(os.environ.get("CONFESS_DATA", BASE / "data"))
DB, CFG, BACKUPS = DATA / "confess.db", DATA / "config.json", DATA / "backups"
BACKUPS.mkdir(parents=True, exist_ok=True)


def load():
    try:
        return json.loads(CFG.read_text())
    except (OSError, ValueError):
        return {}


def save(**kw):
    cfg = {**load(), **kw}
    tmp = CFG.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, indent=2))
    tmp.chmod(0o600)
    tmp.replace(CFG)


def hash_pw(pw, salt):
    return hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), 200_000).hex()


def new_password():
    pw, salt = secrets.token_urlsafe(9), secrets.token_hex(16)
    save(admin_salt=salt, admin_hash=hash_pw(pw, salt))
    return pw


def set_vps(expired=None, kredit=None, biaya=None):
    """Simpan data VPS. Nilai yang salah format memunculkan ValueError."""
    new = {}
    if expired:
        dt.date.fromisoformat(expired)
        new["expired"] = expired
    if kredit not in (None, ""):
        new["kredit"] = float(kredit)
        new["kredit_tgl"] = dt.date.today().isoformat()
    if biaya not in (None, ""):
        new["biaya"] = float(biaya)
    save(**new)


def status():
    cfg, out = load(), {}
    try:
        mem = {k: int(v.split()[0]) for k, v in (l.split(":") for l in open("/proc/meminfo"))}
        total, free = mem["MemTotal"] / 1024, mem["MemAvailable"] / 1024
        out["RAM sisa"] = f"{free:.0f} MB dari {total:.0f} MB ({100 * free / total:.0f}%)"
        up = float(open("/proc/uptime").read().split()[0])
        out["VPS nyala"] = f"{int(up // 86400)} hari {int(up % 86400 // 3600)} jam"
        out["Beban CPU"] = f"{os.getloadavg()[0]:.2f} ({os.cpu_count()} core)"
    except OSError:
        pass
    d = shutil.disk_usage(BASE)
    out["Disk sisa"] = f"{d.free / 1e9:.1f} GB dari {d.total / 1e9:.1f} GB"
    for label, f in (("App", "app.pid"), ("Tunnel", "tunnel.pid")):
        try:
            os.kill(int((BASE / f).read_text()), 0)
            out[label] = "jalan"
        except (OSError, ValueError):
            out[label] = "MATI"
    link = DATA / "link.txt"
    out["Link"] = link.read_text().strip() if link.exists() else "-"
    if cfg.get("expired"):
        left = (dt.date.fromisoformat(cfg["expired"]) - dt.date.today()).days
        out["VPS expired"] = f"{cfg['expired']} ({left} hari lagi)" if left >= 0 else f"{cfg['expired']} (SUDAH LEWAT)"
    else:
        out["VPS expired"] = "belum diisi"
    if "kredit" in cfg:
        days = (dt.date.today() - dt.date.fromisoformat(cfg["kredit_tgl"])).days
        cost = cfg.get("biaya", 0)
        left = max(cfg["kredit"] - cost * days, 0)
        out["Sisa kredit"] = f"{left:,.2f}" + (f" (cukup ~{left / cost:.0f} hari, perkiraan)" if cost else "")
    else:
        out["Sisa kredit"] = "belum diisi"
    if DB.exists():
        with sqlite3.connect(DB, timeout=10) as con:
            for label, table in (("Room voting", "room"), ("Total suara", "vote"),
                                 ("Confess belum dibuka", "secret"), ("Laporan chat", "report")):
                try:
                    out[label] = con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                except sqlite3.OperationalError:
                    pass
    files = backups()
    out["Backup terakhir"] = files[0].name if files else "belum ada"
    return out


def backups():
    return sorted(BACKUPS.glob("backup-*.tar.gz"), reverse=True)


def backup():
    """Backup database TANPA isi private confess dan cuplikan laporan."""
    if not DB.exists():
        raise SystemExit("Database belum ada. Jalankan ./start.sh dulu.")
    name = BACKUPS / f"backup-{dt.datetime.now():%Y%m%d-%H%M%S}.tar.gz"
    with tempfile.TemporaryDirectory(dir=DATA) as tmp:
        copy = Path(tmp) / "confess.db"
        src, dst = sqlite3.connect(DB, timeout=10), sqlite3.connect(copy)
        src.backup(dst)
        dst.execute("PRAGMA secure_delete=ON")
        dst.execute("DELETE FROM secret")
        dst.execute("DELETE FROM report")
        dst.commit()
        dst.execute("VACUUM")
        src.close()
        dst.close()
        old = os.umask(0o077)
        with tarfile.open(name, "w:gz") as tar:
            for f in (copy, DATA / "secret.key", CFG):
                if f.exists():
                    tar.add(f, arcname=f.name)
        os.umask(old)
    for f in backups()[7:]:
        f.unlink()
    return name


def restore(path):
    if status()["App"] == "jalan":
        raise SystemExit("App masih jalan. Jalankan ./stop.sh dulu.")
    with tarfile.open(path) as tar:
        for m in tar.getmembers():
            if m.isfile() and m.name in ("confess.db", "secret.key", "config.json"):
                target = DATA / m.name
                target.write_bytes(tar.extractfile(m).read())
                target.chmod(0o600)


def clean():
    """Hapus data basi, pangkas log, backup harian."""
    now, done = time.time(), []
    if DB.exists():
        with sqlite3.connect(DB, timeout=10) as con:
            con.execute("PRAGMA foreign_keys=ON")
            con.execute("PRAGMA secure_delete=ON")
            n = con.execute("DELETE FROM secret WHERE expires < ?", (now,)).rowcount
            done.append(f"{n} confess kedaluwarsa dihapus")
            n = con.execute("DELETE FROM room WHERE created < ?", (now - 30 * 86400,)).rowcount
            done.append(f"{n} room (umur 30 hari lebih) dihapus")
            n = con.execute("DELETE FROM report WHERE created < ?", (now - 7 * 86400,)).rowcount
            done.append(f"{n} laporan lama dihapus")
    for log in (BASE / "app.log", BASE / "tunnel.log"):
        if log.exists() and log.stat().st_size > 1_000_000:
            os.truncate(log, 0)
            done.append(f"{log.name} dipangkas")
    files = backups()
    if DB.exists() and (not files or now - files[0].stat().st_mtime > 86400):
        done.append(f"backup harian: {backup().name}")
    return done


def autostart():
    line = f"@reboot sleep 30 && cd '{BASE}' && ./start.sh >> '{BASE}/boot.log' 2>&1"
    old = subprocess.run(["crontab", "-l"], capture_output=True, text=True).stdout
    if line not in old:
        subprocess.run(["crontab", "-"], input=old.rstrip("\n") + "\n" + line + "\n", text=True, check=True)


def show():
    print("=== CONFESS+ MONITOR ===")
    for k, v in status().items():
        print(f"{k:<22}: {v}")


def main(args):
    cmd = args[0] if args else "status"
    if cmd == "status":
        show()
    elif cmd == "watch":
        try:
            while True:
                print("\033[2J\033[H", end="")
                show()
                time.sleep(3)
        except KeyboardInterrupt:
            pass
    elif cmd == "set":
        opts = dict(zip(args[1::2], args[2::2]))
        if not opts or set(opts) - {"--expired", "--kredit", "--biaya"}:
            raise SystemExit("Contoh: python3 monitor.py set --expired 2027-01-31 --kredit 50000 --biaya 1500")
        try:
            set_vps(**{k[2:]: v for k, v in opts.items()})
        except ValueError:
            raise SystemExit("Format salah. Tanggal YYYY-MM-DD, kredit dan biaya angka tanpa titik ribuan.")
        show()
    elif cmd == "password":
        print("Password admin baru:", new_password())
    elif cmd == "init":
        if "admin_hash" not in load():
            print(f"\n  PASSWORD ADMIN (catat, cuma muncul sekali): {new_password()}\n")
    elif cmd == "backup":
        print(backup())
    elif cmd == "list":
        print(*backups(), sep="\n")
    elif cmd == "clean":
        print(*clean(), sep="\n")
    elif cmd == "restore" and len(args) == 2:
        restore(args[1])
        print("Restore selesai. Jalankan ./start.sh")
    elif cmd == "autostart":
        autostart()
        print("Oke, CONFESS+ nyala otomatis setelah reboot (link tunnel akan baru).")
    else:
        print(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
