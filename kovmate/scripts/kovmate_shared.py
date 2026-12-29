#!/usr/bin/env python3
"""kovmate ortak klasör (26.12).

Bilgisayarların hepsinin erişebildiği bir klasör (ağ paylaşımı ya da eşitlenen klasör). Her bilgisayar config_<Ad>.toml
[general] shared_folder'a klasörün kendisindeki yolunu yazar. Özellikler klasörün içinde kendi alt klasörünü kullanır
(uçan pano kovmate-clip/); bu modül yalnız hangi bilgisayarların klasörü gördüğünü tutar:

  <klasör>/kovmate-hosts/<bilgisayar>.json   {"name", "os", "version", "seen"}

Her bilgisayar yalnız kendi dosyasını yazar (servis 10 dakikada bir, uygulama açılınca ve "Klasörü dene"de).
En az iki bilgisayar aynı klasörde görülünce ortak klasör "etkin" sayılır; ona bağlı menüler (Uçan pano, Profil'in
ortak klasör bölümü) ancak o zaman görünür. Görülen bilgisayarlar settings/shared_state.json'da hatırlanır: diğer
bilgisayarın kapalı olması ya da klasöre kısa süre ulaşılamaması menüleri gizlemez. Klasör yolu değişince liste sıfırlanır.
"""
import json
import os
import platform
import queue
import re
import secrets
import threading
import time
from urllib.parse import unquote

try:
    from kovmate_i18n import T
except ImportError:  # pragma: no cover
    def T(s):
        return s

HOSTS_DIR = "kovmate-hosts"
STATE_FILE = "shared_state.json"
ANNOUNCE_S = 600          # servis kimlik dosyasını bu aralıkla yeniler
RETRY_S = 60              # klasöre ulaşılamazsa yeniden deneme


class SharedError(Exception):
    pass


def file_stem(name):
    n = re.sub(r"[^A-Za-z0-9._-]+", "_", str(name or "")).strip("._-")
    return n[:60] or "computer"


def folder_of(cfg):
    if (cfg or {}).get("shared_folder_enabled") is False:      # yol yazılı ama bu bilgisayarda kapalı
        return None
    f = (cfg or {}).get("shared_folder")
    return f.strip() if isinstance(f, str) and f.strip() else None


def resolve_folder(folder):
    """Yazılan yolun bu bilgisayardaki klasörü (smb:// ve \\\\sunucu\\pay güncellemedeki gibi). Ağ yavaşsa uzun sürebilir."""
    if not folder:
        raise SharedError(T("Ortak klasör yazılmamış."))
    try:
        import kovmate_update
        return kovmate_update.folder_path(folder)
    except ImportError:  # pragma: no cover
        return os.path.expanduser(folder)
    except Exception as e:  # kovmate_update.UpdateError
        raise SharedError(str(e))


def _version():
    try:
        import kovmate
        return kovmate.__version__
    except Exception:  # pragma: no cover
        return None


def _write_json(path, data):
    tmp = "%s.%s.tmp" % (path, secrets.token_hex(4))
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, path)


def announce(path, me, now=None):
    """Kimlik dosyasını yazar ve klasördeki bütün bilgisayarları döndürür: {ad: son görülme}."""
    if not os.path.isdir(path):
        raise SharedError(T("Ortak klasör bulunamadı: {0}").format(path))
    d = os.path.join(path, HOSTS_DIR)
    now = time.time() if now is None else now
    try:
        os.makedirs(d, exist_ok=True)
        was = _drop_old_names(d, str(me))
        _write_json(os.path.join(d, file_stem(me) + ".json"),
                    {"name": str(me), "os": platform.system().lower(), "version": _version(), "seen": now, "id": host_id(), "was": was})
    except OSError as e:
        raise SharedError(T("Ortak klasöre yazılamadı: {0}").format(e))
    return hosts(path)


def host_id():
    import kovmate_history
    return kovmate_history.host_id()


def _drop_old_names(d, me):
    """Bu bilgisayarın eski adıyla (ad verilmeden önceki ağ adı dahil) kalmış kimlik dosyalarını siler; yoksa ayrı bir bilgisayar
    gibi görünürdü. Eski adları döndürür: diğer bilgisayarlar da onları unutur."""
    import kovmate_history
    was = []
    for n in os.listdir(d):
        if not n.endswith(".json") or n.startswith("."):
            continue
        try:
            with open(os.path.join(d, n), encoding="utf-8") as f:
                rec = json.load(f)
            mine = rec["id"] == host_id() if rec.get("id") else \
                rec.get("name") == kovmate_history.host_name() and rec.get("os") == platform.system().lower()
            if not mine:
                continue
            was += list(rec.get("was") or []) + [str(rec.get("name") or n[:-5])]
            if n != file_stem(me) + ".json":
                os.remove(os.path.join(d, n))
        except (OSError, ValueError, TypeError, AttributeError):
            continue
    return sorted(set(was) - {me})[:20]


def hosts(path, was=None):
    """Klasördeki bilgisayarlar {ad: son görülme}; was listesi verilirse adı değişenlerin eski adları eklenir."""
    d = os.path.join(path, HOSTS_DIR)
    out = {}
    try:
        names = os.listdir(d)
    except OSError:
        return out
    for n in names:
        if not n.endswith(".json") or n.startswith("."):
            continue
        try:
            with open(os.path.join(d, n), encoding="utf-8") as f:
                rec = json.load(f)
            name = str(rec.get("name") or n[:-5])
            seen = float(rec.get("seen") or 0)
        except (OSError, ValueError, TypeError, AttributeError):
            continue
        out[name] = max(seen, out.get(name, 0))
        if was is not None:
            was += [str(x) for x in rec.get("was") or []]
    return out


# ---------- hatırlanan durum (settings/shared_state.json) ----------
def state_path(settings_dir):
    return os.path.join(settings_dir, STATE_FILE)


def load_state(path):
    try:
        with open(path, encoding="utf-8") as f:
            st = json.load(f)
        return st if isinstance(st, dict) else {}
    except (OSError, ValueError):
        return {}


def remember(path, folder, me, seen, error=None, now=None, gone=()):
    """Görülen bilgisayarları birleştirir. Klasör değiştiyse eski liste atılır. Yeni durumu döndürür."""
    now = time.time() if now is None else now
    st = load_state(path) if path else {}
    if st.get("folder") != folder:
        st = {"folder": folder, "hosts": {}}
    h = st.setdefault("hosts", {})
    for name, t in (seen or {}).items():
        h[name] = max(float(t or 0), float(h.get(name) or 0))
    for name in gone:
        h.pop(name, None)
    st["me"] = me
    if error:
        st["error"], st["error_time"] = str(error), now
    else:
        st.pop("error", None); st.pop("error_time", None)
        st["checked"] = now
    if path:
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            _write_json(path, st)
        except OSError:
            pass
    return st


def summary(st, folder, me):
    """Arayüzün kullandığı özet. active: en az iki bilgisayar (bu dahil) bu klasörü görmüş."""
    if not folder:
        return {"folder": None, "active": False, "peers": [], "me": me}
    if st.get("folder") != folder:
        st = {}
    hs = st.get("hosts") or {}
    peers = sorted(({"name": n, "seen": t} for n, t in hs.items() if n != me), key=lambda x: -x["seen"])
    return {"folder": folder, "me": me, "active": bool(peers) and me in hs, "peers": peers,
            "checked": st.get("checked"), "error": st.get("error")}


def _timed(fn, timeout):
    q = queue.Queue()

    def run():
        try:
            q.put(fn())
        except SharedError as e:
            q.put(e)
        except Exception as e:  # pragma: no cover
            q.put(SharedError(str(e)))

    threading.Thread(target=run, daemon=True).start()
    try:
        r = q.get(timeout=timeout)
    except queue.Empty:
        r = SharedError(T("Ortak klasör {0} saniyede yanıt vermedi.").format(int(timeout)))
    if isinstance(r, Exception):
        raise r
    return r


GVFS_RE = re.compile(r"^(.*?/gvfs)/smb-share:([^/]*)(/.*)?$")
MAX_DIRS = 500


def _typed(path):
    """Klasörün ayara yazılacak yolu: Linux'ta Dosyalar'ın bağladığı paylaşım smb:// olarak yazılır (oturum kapanınca
    bağlantı gider, bu yolla kovmate yeniden bağlar)."""
    m = GVFS_RE.match(path)
    if not m:
        return path
    kv = dict(x.split("=", 1) for x in m.group(2).split(",") if "=" in x)
    return "smb://%s/%s%s" % (unquote(kv.get("server", "")), unquote(kv.get("share", "")), (m.group(3) or "").rstrip("/"))


def _places():
    """Gözat'ın başlangıç yerleri: ev klasörü, bağlı ağ paylaşımları ve diskler."""
    out = [{"name": T("Ev klasörü"), "path": os.path.expanduser("~")}]
    if os.name == "nt":  # pragma: no cover
        import ctypes
        mask = ctypes.windll.kernel32.GetLogicalDrives()
        return out + [{"name": d, "path": d} for d in ("%c:\\" % (65 + i) for i in range(26) if mask >> i & 1)]
    run = os.environ.get("XDG_RUNTIME_DIR") or "/run/user/%d" % os.getuid()
    for base in (os.path.join(run, "gvfs"), "/mnt", os.path.join("/media", os.path.basename(os.path.expanduser("~")))):
        try:
            names = sorted(os.listdir(base))
        except OSError:
            continue
        for n in names:
            p = _typed(os.path.join(base, n))
            if p.startswith("smb://") or os.path.isdir(p):
                out.append({"name": p if p.startswith("smb://") else n, "path": p})
    return out


def browse(folder, timeout=8.0):
    """Gözat: klasörün alt klasörleri. Boş yol: ev klasörü."""
    def run():
        p = resolve_folder(folder) if folder else os.path.expanduser("~")
        dirs = []
        try:
            with os.scandir(p) as it:
                for e in it:
                    try:
                        hidden = e.name.startswith((".", "$")) or getattr(e.stat(follow_symlinks=False), "st_file_attributes", 0) & 2
                        if not hidden and e.is_dir():
                            dirs.append({"name": e.name, "path": _typed(os.path.join(p, e.name))})
                    except OSError:
                        continue
        except OSError as e:
            raise SharedError(T("Klasör açılamadı: {0}").format(e))
        dirs.sort(key=lambda d: d["name"].casefold())
        up, here = os.path.dirname(p.rstrip("/") or "/"), _typed(p)
        top = up == p or not up or re.match(r"smb://[^/]+/[^/]+$", here)
        return {"ok": True, "path": here, "parent": None if top else _typed(up), "dirs": dirs[:MAX_DIRS], "more": len(dirs) > MAX_DIRS}
    try:
        out = _timed(run, timeout)
    except SharedError as e:
        out = {"ok": False, "error": str(e)}
    out["places"] = _places()
    return out


def check(folder, me, settings_dir, timeout=8.0):
    """Klasöre kimlik yazar, görülenleri hatırlar ve özeti döndürür ("Klasörü dene", uygulama açılışı).
    Klasöre ulaşılamazsa hata özetin içinde döner; hatırlanan bilgisayarlar silinmez."""
    sp = state_path(settings_dir) if settings_dir else None
    if not folder:
        return summary({}, None, me)
    try:
        was = []

        def look():
            p = resolve_folder(folder)
            announce(p, me)
            return hosts(p, was)
        seen = _timed(look, timeout)
        st = remember(sp, folder, me, seen, gone=[n for n in was if n not in seen])
        out = summary(st, folder, me)
        out["ok"] = True
    except SharedError as e:
        st = remember(sp, folder, me, {}, error=e)
        out = summary(st, folder, me)
        out["ok"] = False
        out["error"] = str(e)
    return out


def cached(folder, me, settings_dir):
    """Klasöre dokunmadan hatırlanan özet (menülerin görünürlüğü)."""
    st = load_state(state_path(settings_dir)) if settings_dir else {}
    return summary(st, folder, me)


class Presence:
    """Servis: shared_folder yazılıysa kimlik dosyasını ANNOUNCE_S'de bir yeniler (ayrı iş parçacığında)."""

    def __init__(self, folder, me, settings_dir, log=None):
        self.folder, self.me, self.settings_dir, self.log = folder, me, settings_dir, log
        self._stop = threading.Event()
        self._th = None
        self._last_err = None

    def tick(self):
        r = check(self.folder, self.me, self.settings_dir, timeout=30.0)
        err = None if r.get("ok") else r.get("error")
        if err != self._last_err and self.log:
            if err:
                self.log.warning(T("Ortak klasör: %s"), err)
            else:
                self.log.info(T("Ortak klasör: %s bilgisayar görüyor"), len(r["peers"]) + 1)
        self._last_err = err
        return r

    def _run(self):
        while not self._stop.is_set():
            r = self.tick()
            self._stop.wait(ANNOUNCE_S if r.get("ok") else RETRY_S)

    def start(self):
        self._th = threading.Thread(target=self._run, name="kovmate-shared", daemon=True)
        self._th.start()
        return self

    def stop(self):
        self._stop.set()
