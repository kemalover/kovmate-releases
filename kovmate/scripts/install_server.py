#!/usr/bin/env python3
"""kovmate: tarayıcıdan kurulum (Linux).

Yerel bir sunucu açar (yalnız 127.0.0.1) ve install.html'yi tarayıcıda açar. Sayfa dil ve kanalı
seçtirir, sudo şifresini alır ve kurulumu (install-linux.sh) alt süreç olarak başlatır; çıktı
sayfaya akar. Windows'taki karşılığı install-windows.ps1 -Web (aynı API).

API (hepsi X-Token başlığı ister; adres çubuğundaki ?t= ile aynı):
  GET  /api/state    işletim sistemi, paket sürümü, kurulu sürüm, kurulum bozuk mu, önceki config
                     var mı, şifre gerekip gerekmediği, iş durumu
  POST /api/install  {"lang": "tr"|"en", "channel": 0-3, "password": "...", "force": bool}
                     kurma, güncelleme ve onarma aynıdır; force: eski sürüme geçişe izin ver
  POST /api/uninstall {"lang": "tr"|"en", "purge": bool, "password": "..."}
  GET  /api/log?pos= yeni çıktı: {"text", "pos", "done", "rc"}
  POST /api/open     kurulan uygulamayı açar
  POST /api/quit     sunucuyu kapatır
Sayfadan 3 dakika istek gelmezse (kurulum sürmüyorsa) sunucu kendiliğinden kapanır.
"""
import json
import os
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PAGE = os.path.join(ROOT, "data", "install.html")
APP_DIR = os.path.join(os.path.expanduser("~"), ".local", "share", "kovmate")
COMMAND = os.path.join(os.path.expanduser("~"), ".local", "bin", "kovmate")
LEGACY_APP_DIR = os.path.join(os.path.expanduser("~"), ".local", "share", "mx-edge-switch")
CONFIG_NAMES = ("common_config.toml", "config.toml", "ortak.toml")
IDLE_SECONDS = 180


def read_text(path, default=""):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return default


def config_dir():
    return os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "kovmate")


def legacy_config_dir():
    return os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "mx-edge-switch")


def program_path():
    """Kurulu kovmate.py (2.1-rc9: scripts/ altında; eski kurulumda kökte), yoksa None"""
    for p in (os.path.join(APP_DIR, "scripts", "kovmate.py"), os.path.join(APP_DIR, "kovmate.py")):
        if os.path.exists(p):
            return p
    return None


def read_build(data_dir, version):
    """data/BUILD ("<sürüm> <UTC zaman>"): paketin çıkış zamanı; yoksa ya da başka sürümden kaldıysa None"""
    ver, _, built = (read_text(os.path.join(data_dir, "BUILD")) or "").strip().partition(" ")
    return built if built and ver == version else None


def install_state():
    """(kurulu sürüm ya da None, bozuk mu, önceki config var mı)"""
    # 2.1-rc9: program dosyaları scripts/ ve data/ altında; eski kurulum kökte
    installed = read_text(os.path.join(APP_DIR, "data", "VERSION")) or read_text(os.path.join(APP_DIR, "VERSION")) or None
    prog = program_path() is not None
    broken = (bool(installed) and (not prog or not os.path.exists(COMMAND))) or (prog and not installed)
    if not installed:
        # eski adla kurulu (mx-edge-switch, 2.1-rc2 ve öncesi): güncelleme olarak gösterilir,
        # kurulumda yeni ada geçirilir
        installed = read_text(os.path.join(LEGACY_APP_DIR, "VERSION")) or None
        broken = False
    cfg = any(os.path.exists(os.path.join(d, n))
              for d in (os.path.join(config_dir(), "config"), config_dir(), legacy_config_dir())
              for n in CONFIG_NAMES)
    return installed, broken, cfg


def needs_password():
    """sudo şifre isteyecek mi? (şifresiz sudo ya da önbellekte geçerli izin varsa hayır)"""
    try:
        return subprocess.run(["sudo", "-n", "true"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, timeout=10).returncode != 0
    except (OSError, subprocess.TimeoutExpired):
        return True


def check_password(pw):
    try:
        r = subprocess.run(["sudo", "-S", "-k", "-p", "", "-v"], input=(pw + "\n").encode(),
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20)
        return r.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


class Installer:
    def __init__(self, lang):
        self.lang = lang
        self.token = secrets.token_urlsafe(18)
        self.lock = threading.Lock()
        self.buf = ""
        self.proc = None
        self.rc = None
        self.last = time.time()
        self.quit = False
        self.askdir = None
        self.action = None
        self.purge = False
        self.script = os.path.join(HERE, "install-linux.sh")

    def state(self):
        installed, broken, cfg = install_state()
        version = read_text(os.path.join(ROOT, "data", "VERSION"), "?")
        return {"os": "linux", "version": version, "build": read_build(os.path.join(ROOT, "data"), version),
                "installed": installed, "installed_build": read_build(os.path.join(APP_DIR, "data"), installed), "broken": broken, "config_found": cfg, "config_dir": config_dir(),
                "lang": self.lang, "needs_password": needs_password() if not self.running() else False,
                "running": self.running(), "done": self.rc is not None, "rc": self.rc,
                "action": self.action, "purge": self.purge, "app_dir": APP_DIR}

    def running(self):
        return self.proc is not None and self.rc is None

    def start(self, lang, channel, password, force=False):
        args = ["--lang", lang]
        if channel in (1, 2, 3):
            args += ["--channel", str(channel)]
        if force:
            args.append("--force")
        self._run(args, password, "install")

    def uninstall(self, lang, purge, password):
        self._run(["--lang", lang, "--uninstall"] + (["--purge"] if purge else []), password, "uninstall")
        self.purge = bool(purge)

    def _run(self, script_args, password, action):
        if self.running():
            raise ValueError("busy")
        env = dict(os.environ, KOVMATE_WEB_CHILD="1", PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
        if password:
            if not check_password(password):
                raise PermissionError("password")
            self.askdir = tempfile.mkdtemp(prefix="kovmate-")
            # şifre yalnız bu kullanıcının okuyabildiği geçici klasörde; kurulum bitince silinir
            ask, pwf = os.path.join(self.askdir, "askpass"), os.path.join(self.askdir, "pw")
            fd = os.open(pwf, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w") as f:
                f.write(password + "\n")
            with open(ask, "w") as f:
                f.write('#!/bin/sh\nexec cat "$(dirname "$0")/pw"\n')
            os.chmod(ask, stat.S_IRWXU)
            env["SUDO_ASKPASS"] = ask
        args = ["bash", self.script] + script_args
        with self.lock:
            self.buf, self.rc = "", None
        self.action, self.purge = action, False
        self.proc = subprocess.Popen(args, cwd=HERE, env=env, stdin=subprocess.DEVNULL,
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        threading.Thread(target=self._pump, daemon=True).start()

    def _pump(self):
        p = self.proc
        for raw in iter(p.stdout.readline, b""):
            with self.lock:
                self.buf += raw.decode("utf-8", "replace")
        rc = p.wait()
        if self.askdir:
            shutil.rmtree(self.askdir, ignore_errors=True)
            self.askdir = None
        with self.lock:
            self.rc = rc
        self._save_log(rc)

    def _save_log(self, rc):
        """2.1-rc8: kurulum çıktısı kovmate'in günlük klasörüne (~/.config/kovmate/logs) yazılır;
        kullanıcı o klasörü gönderince kurulumda ne olduğu da görülür. Config tamamen
        silindiyse (kaldır + sil) yazılmaz."""
        if self.action == "uninstall" and self.purge:
            return
        try:
            import datetime
            d = os.path.join(config_dir(), "logs")
            os.makedirs(d, exist_ok=True)
            p = os.path.join(d, "install-%s-%s.log" % (datetime.datetime.now().strftime("%Y%m%d-%H%M%S"),
                                                        self.action or "install"))
            with self.lock:
                text = self.buf
            with open(p, "w", encoding="utf-8") as f:
                f.write(text + ("\n" if text and not text.endswith("\n") else "") + "rc=%s\n" % rc)
        except OSError:
            pass

    def log(self, pos):
        with self.lock:
            pos = max(0, min(pos, len(self.buf)))
            return {"text": self.buf[pos:], "pos": len(self.buf), "done": self.rc is not None, "rc": self.rc}

    def open_app(self):
        exe = program_path()
        if not exe:
            raise FileNotFoundError(os.path.join(APP_DIR, "scripts", "kovmate.py"))
        subprocess.Popen([sys.executable, exe, "setup"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)


def make_handler(inst, port):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, body, ctype="application/json; charset=utf-8"):
            data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(data)

        def _ok_origin(self):
            # yalnız kendi adresimiz (DNS yeniden bağlama ve başka sitelerden istekler engellenir)
            return self.headers.get("Host", "") in (f"127.0.0.1:{port}", f"localhost:{port}")

        def _authed(self):
            return self._ok_origin() and secrets.compare_digest(self.headers.get("X-Token", ""), inst.token)

        def do_GET(self):
            inst.last = time.time()
            u = urlparse(self.path)
            if not self._ok_origin():
                return self._send(403, {"error": "forbidden"})
            if u.path in ("/", "/install.html"):
                with open(PAGE, "rb") as f:
                    html = f.read()
                return self._send(200, html, "text/html; charset=utf-8")
            if not self._authed():
                return self._send(403, {"error": "token"})
            if u.path == "/api/state":
                return self._send(200, inst.state())
            if u.path == "/api/log":
                try:
                    pos = int(parse_qs(u.query).get("pos", ["0"])[0])
                except ValueError:
                    pos = 0
                return self._send(200, inst.log(pos))
            return self._send(404, {"error": "not found"})

        def do_POST(self):
            inst.last = time.time()
            if not self._authed():
                return self._send(403, {"error": "token"})
            try:
                n = int(self.headers.get("Content-Length") or 0)
                req = json.loads(self.rfile.read(n).decode("utf-8") or "{}") if n else {}
            except ValueError:
                return self._send(400, {"error": "json"})
            path = urlparse(self.path).path
            try:
                if path == "/api/install":
                    lang = "en" if str(req.get("lang", "tr")).startswith("en") else "tr"
                    ch = int(req.get("channel") or 0)
                    inst.start(lang, ch, str(req.get("password") or ""), bool(req.get("force")))
                    return self._send(200, {"ok": True})
                if path == "/api/uninstall":
                    lang = "en" if str(req.get("lang", "tr")).startswith("en") else "tr"
                    inst.uninstall(lang, bool(req.get("purge")), str(req.get("password") or ""))
                    return self._send(200, {"ok": True})
                if path == "/api/open":
                    inst.open_app()
                    return self._send(200, {"ok": True})
                if path == "/api/quit":
                    inst.quit = True
                    return self._send(200, {"ok": True})
            except PermissionError:
                return self._send(400, {"error": "password"})
            except (ValueError, OSError) as e:
                return self._send(400, {"error": str(e)})
            return self._send(404, {"error": "not found"})
    return H


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="kovmate: tarayıcıdan kurulum")
    ap.add_argument("--lang", default="")
    ap.add_argument("--no-browser", action="store_true", help="tarayıcıyı açma (adres yazdırılır)")
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--script", default=None, help=argparse.SUPPRESS)   # testler: sahte kurulum betiği
    a = ap.parse_args(argv)
    lang = a.lang or os.environ.get("KOVMATE_LANG", "")
    if not lang:
        base = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "kovmate")
        txt = read_text(os.path.join(base, "settings", "settings.json"))
        if '"app_moved": true' in txt:
            lang = "en" if '"language": "en"' in txt else "tr"
        else:                                 # dil henüz yapılandırma dosyasında
            txt = read_text(os.path.join(base, "config", "common_config.toml")) or read_text(os.path.join(base, "common_config.toml"))
            lang = "en" if 'language = "en' in txt else "tr"
    inst = Installer("en" if lang.startswith("en") else "tr")
    if a.script:
        inst.script = os.path.abspath(a.script)
    srv = HTTPServer(("127.0.0.1", a.port), None)
    port = srv.server_address[1]
    srv.RequestHandlerClass = make_handler(inst, port)
    srv.timeout = 0.5
    url = f"http://127.0.0.1:{port}/?t={inst.token}"
    print(url, flush=True)
    if not a.no_browser:
        threading.Thread(target=webbrowser.open, args=(url,), daemon=True).start()
    while not inst.quit:
        srv.handle_request()
        if not inst.running() and time.time() - inst.last > IDLE_SECONDS:
            break
    srv.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
