"""kovmate güncelleme: yeni sürümü kullanıcının verdiği yerde arar, indirir, denetler ve kurar.

Ayarlar config dosyalarının [update] bölümünde (26.12; 2.2'de settings.json'daydı): `source`, `period`, `mode`.
common_config.toml'daki bütün bilgisayarlarda geçerlidir; config_<Ad>.toml'da yazılan alan o bilgisayar için onun yerine geçer
(`mode` yalnız orada). Kaynak yazılmamışsa internet (DEFAULT_SOURCE). Adres, internet gerektirmez:
  - HTTP(S) sunucusu:   http://192.168.1.10:8000/kovmate/   (IP ya da ad)
  - dosya sunucusu ya da başka bir bilgisayarın paylaşılan klasörü: \\\\SUNUCU\\paylasim\\kovmate,
    smb://sunucu/paylasim/kovmate
  - bu bilgisayardan görünen herhangi bir klasör: /mnt/paylasim/kovmate, Z:\\kovmate

Sürüm bilgisi her kaynakta aynı dosyadan okunur: update.json (kullanıcı kararı, 2026-12-22: "hepsi icin
ortak olsun. json diye karar alalim"). tools/release.sh zip'in yanına yazar:
  {"version": "2.1-rc49",
   "method": "zip",                       önce denenecek yol: "zip" | "files"
   "zip": {"file": "kovmate-v2.1-rc49.zip", "sha256": "..."},
   "files": {"folder": "kovmate", "sha256": {"scripts/kovmate.py": "...", ...}},
   "built": "2026-12-24T16:20:05Z",       paketin çıkarıldığı an (UTC; pakette data/BUILD)
   "date": "2026-12-22", "notes": "isteğe bağlı kısa açıklama",
   "changes": {"tr": ["…"], "en": ["…"]},   yenilikler (2.2): bildirimde sürüm adının üzerine gelince; geçmiş kayıtlarında da
   "versions": [{"version": "2.1-rc49", "date": "...", "zip": {...}}, ...]}
Önce sürüm numarasına bakılır; numara aynıysa `built` karşılaştırılır (2.2): aynı numarayla yeniden çıkarılan paket de
güncelleme sayılır. Bilgisayarların saati hiç kullanılmaz. En üstteki kayıt son sürümdür ("Güncelle" ve otomatik güncelleme hep onu kurar). "versions" (2.1-rc50) geçmiş
sürümlerdir; kullanıcı "Belirli bir sürüm" ile seçer. Bu listeyi 2.1-rc49'un güncelleyicisi yok sayar.
Yollar update.json'un bulunduğu yere göredir. "zip" ve "files"tan biri yeter; ikisi de yazılıysa ve ilki
yerinde yoksa diğeri kullanılır (zip'i koymak ya da açıp kovmate/ klasörünü koymak yeterli).

`mode`: "manual" (varsayılan; yalnız kullanıcı isteyince) | "auto" (çalışan servis `period`
aralığıyla, varsayılan günde bir denetler, yeni sürüm varsa kurar). Uygulama sayfası her açıldığında ayrıca yalnız
bakılır (check_on_open); bu, otomatik denetimin zamanını değiştirmez. Kurulumu yeni paketin kendi betiği yapar (KOVMATE_UPDATE=1);
başarısız olursa eski program dosyaları geri konur.
"""
import calendar
import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zipfile
from urllib.parse import quote, unquote, urljoin, urlparse

try:
    from kovmate_i18n import T, language
except ImportError:  # pragma: no cover
    def T(text):
        return text

    def language():
        return "tr"

LOG = logging.getLogger("kovmate")
IS_WINDOWS = os.name == "nt"
WIN_NO_WINDOW = 0x08000000

MODES = ("manual", "auto")
ORIGINS = ("internet", "own", "shared")
LEGACY_KEYS = ("update_from", "update_source", "update_period", "update_mode")      # v2.2: settings.json'da
# kovmate'in indirme sitesi (2.1-rc51): kaynak seçilmemişse buradan
DEFAULT_SOURCE = "https://kemalover.github.io/kovmate-releases/"
METHODS = ("zip", "files")
MANIFEST = "update.json"
MIN_VERSION = "2.1-rc49"    # güncelleyicisi olan ilk sürüm: daha eskisine geçilirse uygulamadan geri dönülemez
SHA256 = re.compile(r"^[0-9a-f]{64}$")
VERSION = re.compile(r"^(\d+)\.(\d+)(?:\.(\d+))?(?:-rc(\d+))?$")
BUILT = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")      # hep UTC ve aynı biçimde: metin sırası = zaman sırası
MAX_ZIP = 200 * 1024 * 1024
MAX_UNPACKED = 500 * 1024 * 1024
MAX_MANIFEST = 1024 * 1024
MAX_FILES = 2000
PERIOD = 24 * 60            # otomatik denetim aralığı, dakika ([update] period)
MAX_PERIOD = 365 * 24 * 60
RETRY = 3600                # kaynağa ulaşılamazsa bir sonraki deneme
FIRST_DELAY = 120           # servis (oturum) açıldıktan sonra ilk denetim
FOLDER_TIMEOUT = 45         # kapalı bir bilgisayarın paylaşımı uzun süre yanıt vermeyebilir


_STATE_LOCK = threading.Lock()
RUNNING_BUILD = None        # çalışan programın çıkış zamanı; aşağıda bir kez okunur, üstüne kurulunca değişmez


class UpdateError(Exception):
    """Kullanıcıya gösterilecek güncelleme hatası."""


def version_key(v):
    """2.0-rc8 < 2.0 < 2.0.1 (kurulum betikleri ve install.html ile aynı sıra); okunamazsa None."""
    m = VERSION.match(str(v or "").strip())
    if not m:
        return None
    return (int(m[1]), int(m[2]), int(m[3] or 0), int(m[4]) if m[4] else 10 ** 9)


def is_newer(a, b):
    ka, kb = version_key(a), version_key(b)
    return ka is not None and kb is not None and ka > kb


def read_build(data_dir, version):
    """data/BUILD ("<sürüm> <UTC zaman>"): paketin çıkarıldığı an; yoksa (depo, 2.2 öncesi) None. Sürüm de yazılı, çünkü eski
    paketlerin kurulumu bu dosyayı bilmez: eski sürüme dönülünce geride kalan dosya yok sayılır."""
    try:
        with open(os.path.join(data_dir, "BUILD"), encoding="utf-8") as f:
            ver, _, built = f.read(200).strip().partition(" ")
    except (OSError, ValueError):
        return None
    return built if ver == version and BUILT.match(built) else None


def newer_package(pkg, version, built):
    """pkg, kurulu olandan (version, built) yeni mi? Numara aynıysa çıkış zamanı; kurulu paketinki bilinmiyorsa eskidir."""
    if pkg["version"] == version:
        return bool(pkg.get("built") and (not built or pkg["built"] > built))
    return is_newer(pkg["version"], version)


def build_text(built):
    """Çıkış zamanı, bilgisayarın yerel saatiyle: "24.12.2026 19:20"."""
    if not built:
        return ""
    return time.strftime("%d.%m.%Y %H:%M", time.localtime(calendar.timegm(time.strptime(built, "%Y-%m-%dT%H:%M:%SZ"))))


def _label(version, built):
    """Durum dosyasında paketi tanıtan ad: aynı numaralı yeni paket, öncekinin kurulum hatasını devralmasın."""
    return version + (" " + built if built else "")


def _name(version, built):
    return "v" + version + (", " + build_text(built) if built else "")


# ---------------------------------------------------------------------------
# kaynak
# ---------------------------------------------------------------------------

def clean_source(text):
    """Yazılan kaynağı düzeltir: tırnaklar atılır, yalnız "192.168.1.10:8000/x" yazılırsa http:// eklenir."""
    s = str(text or "").strip().strip('"').strip()
    if not s:
        return ""
    if len(s) > 1000 or re.search(r"[\x00-\x1f]", s):
        raise UpdateError(T("Geçersiz güncelleme kaynağı."))
    m = re.match(r"^([A-Za-z][A-Za-z0-9+.\-]+)://", s)
    if m:
        if m[1].lower() not in ("http", "https", "smb", "file"):
            raise UpdateError(T("Bu adres türü desteklenmiyor: {0}").format(m[1] + "://"))
        if m[1].lower() != "file" and not urlparse(s).hostname:
            raise UpdateError(T("Geçersiz güncelleme kaynağı."))
        return s
    if s.startswith(("\\\\", "/", "~")) or re.match(r"^[A-Za-z]:[\\/]", s):
        return s
    if re.match(r"^[A-Za-z0-9.\-]+(:\d+)?(/.*)?$", s) and ("." in s.split("/")[0] or ":" in s.split("/")[0]
                                                           or s.split("/")[0].lower() == "localhost"):
        return "http://" + s
    raise UpdateError(T("Kaynak bir adres (http://…) ya da klasör yolu olmalı."))


def is_http(source):
    return source.lower().startswith(("http://", "https://"))


def _is_local_host(host):
    """Yerel ağdaki sunucu: şirket vekil sunucusu (proxy) üzerinden aranmaz."""
    import ipaddress
    try:
        ip = ipaddress.ip_address(host)
        return ip.is_private or ip.is_loopback or ip.is_link_local
    except ValueError:
        return "." not in host or host.lower().endswith((".local", ".lan", ".home", ".internal"))


def _open_url(url, timeout=20):
    host = urlparse(url).hostname or ""
    handlers = [urllib.request.ProxyHandler({})] if _is_local_host(host) else []
    req = urllib.request.Request(url, headers={"User-Agent": "kovmate-update", "Cache-Control": "no-cache"})
    return urllib.request.build_opener(*handlers).open(req, timeout=timeout)


def _http_error(e):
    if isinstance(e, urllib.error.HTTPError):
        return T("Sunucu {0} yanıtını verdi.").format(e.code)
    reason = getattr(e, "reason", None) or e
    return T("Sunucuya ulaşılamadı: {0}").format(reason)


def _rel(text):
    """update.json'daki göreli yol; kaynağın dışına çıkamaz."""
    p = str(text or "").strip().strip("/")
    if not p or "\\" in p or ":" in p or any(x in ("", ".", "..") for x in p.split("/")):
        raise ValueError(p)
    return p


def _date(text):
    return text if isinstance(text, str) and re.match(r"^\d{4}-\d\d-\d\d$", text) else None


def _changes(d):
    """Sürümün yenilikleri: {"tr": [satırlar], "en": [satırlar]}; bozuk ya da boşsa None (güncellemeyi engellemez)."""
    out = {}
    for lang in ("tr", "en"):
        rows = d.get(lang) if isinstance(d, dict) else None
        rows = [x.strip()[:300] for x in rows if isinstance(x, str) and x.strip()][:12] if isinstance(rows, list) else []
        if rows:
            out[lang] = rows
    return out or None


def parse_manifest(raw):
    """update.json → {"version", "date", "ways": [{"kind": "zip"|"files", ...}], "notes", "versions": [geçmiş]}"""
    try:
        d = json.loads(raw.decode("utf-8-sig"))
        pkg = _parse_entry(d)
    except (ValueError, KeyError, TypeError, AttributeError):
        raise UpdateError(T("{0} okunamadı ya da eksik.").format(MANIFEST))
    old = {}
    for e in d["versions"] if isinstance(d.get("versions"), list) else []:
        try:                                     # bozuk bir geçmiş kaydı son sürümün kurulmasını engellemesin
            e = _parse_entry(e)
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
        if e["version"] != pkg["version"] and version_key(e["version"]) >= version_key(MIN_VERSION):
            old.setdefault(e["version"], e)
    pkg["versions"] = sorted(old.values(), key=lambda e: version_key(e["version"]), reverse=True)
    return pkg


def pick(pkg, version):
    """Kaynaktaki belirli bir sürümün paketi."""
    if version == pkg["version"]:
        return pkg
    for e in pkg["versions"]:
        if e["version"] == version:
            return dict(e, http=pkg["http"], base=pkg["base"])
    raise UpdateError(T("v{0} güncelleme kaynağında yok.").format(version))


def _parse_entry(d):
    ver = str(d["version"]).strip()
    if not version_key(ver):
        raise ValueError(ver)
    ways = []
    if d.get("zip"):
        z = d["zip"] if isinstance(d["zip"], dict) else {"file": d["zip"]}
        sha = str(z.get("sha256") or "").strip().lower()
        if sha and not SHA256.match(sha):
            raise ValueError(sha)
        ways.append({"kind": "zip", "file": _rel(z["file"]), "sha256": sha or None})
    if d.get("files"):
        files = {_rel(k): str(v).strip().lower() for k, v in d["files"]["sha256"].items()}
        if not files or len(files) > MAX_FILES or not all(SHA256.match(v) for v in files.values()):
            raise ValueError("files")
        ways.append({"kind": "files", "folder": _rel(d["files"].get("folder") or "kovmate"), "sha256": files})
    if not ways or d.get("method", "zip") not in METHODS:
        raise ValueError("method")
    ways.sort(key=lambda w: w["kind"] != d.get("method", "zip"))
    built = d.get("built") if isinstance(d.get("built"), str) and BUILT.match(d["built"]) else None
    return {"version": ver, "built": built, "date": _date(d.get("date")), "ways": ways, "notes": str(d.get("notes") or "").strip()[:2000] or None,
            "changes": _changes(d.get("changes"))}


def _no_manifest():
    return UpdateError(T("Bu yerde {0} bulunamadı.").format(MANIFEST))


def _find_http(url):
    if not urlparse(url).path.lower().endswith(".json"):
        url = url + ("" if url.endswith("/") else "/") + MANIFEST
    try:
        with _open_url(url) as r:
            raw, real = r.read(MAX_MANIFEST + 1), r.geturl()
    except urllib.error.HTTPError as e:
        raise _no_manifest() if e.code == 404 else UpdateError(_http_error(e))
    except (OSError, ValueError) as e:
        raise UpdateError(_http_error(e))
    return dict(parse_manifest(raw), http=True, base=urljoin(real, "."))


def _gvfs_folder(server, share):
    """Linux: Dosyalar (gvfs) ile bağlanmış SMB paylaşımının klasörü."""
    root = os.path.join(os.environ.get("XDG_RUNTIME_DIR") or "/run/user/%d" % os.getuid(), "gvfs")
    try:
        names = os.listdir(root)
    except OSError:
        return None
    for n in names:
        if n.startswith("smb-share:"):
            kv = dict(x.split("=", 1) for x in n[len("smb-share:"):].split(",") if "=" in x)
            if unquote(kv.get("server", "")).lower() == server.lower() and unquote(kv.get("share", "")).lower() == share.lower():
                return os.path.join(root, n)
    return None


def folder_path(source):
    """Kaynağın bu bilgisayardaki klasör yolu. Linux'ta paylaşım gerekirse gvfs ile bağlanır."""
    s = source
    if s.lower().startswith("file:"):
        return urllib.request.url2pathname(urlparse(s).path) if not urlparse(s).netloc or not IS_WINDOWS \
            else "\\\\" + urlparse(s).netloc + urllib.request.url2pathname(urlparse(s).path)
    if IS_WINDOWS:
        if s.lower().startswith("smb://"):
            s = "\\\\" + unquote(s[6:]).replace("/", "\\")
        return os.path.expanduser(os.path.expandvars(s))
    if s.startswith("\\\\"):
        s = "smb://" + s[2:].replace("\\", "/")
    if not s.lower().startswith("smb://"):
        return os.path.expanduser(s)
    parts = [p for p in unquote(s[6:]).split("/") if p]
    if len(parts) < 2:
        raise UpdateError(T("Paylaşım adı eksik; ör. smb://sunucu/paylasim/kovmate"))
    server, share, rest = parts[0].rsplit("@", 1)[-1], parts[1], parts[2:]
    d = _gvfs_folder(server, share)
    for extra in ([], ["--anonymous"]):
        if d:
            break
        try:
            subprocess.run(["gio", "mount", *extra, "smb://%s/%s" % (server, quote(share))], stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15)
        except (OSError, subprocess.SubprocessError):
            pass
        d = _gvfs_folder(server, share)
    if not d:
        raise UpdateError(T("Paylaşım açılamadı: {0}. Dosyalar uygulamasında bu adresi bir kez açın; şifre soruyorsa "
                            "“Sonsuza kadar hatırla”yı seçin.").format("smb://%s/%s" % (server, share)))
    return os.path.join(d, *rest)


def _find_folder(source):
    p = folder_path(source)
    if not p.lower().endswith(".json"):
        if not os.path.isdir(p):
            raise UpdateError(T("Klasör açılamadı: {0}").format(p))
        p = os.path.join(p, MANIFEST)
    try:
        with open(p, "rb") as f:
            raw = f.read(MAX_MANIFEST + 1)
    except FileNotFoundError:
        raise _no_manifest()
    return dict(parse_manifest(raw), http=False, base=os.path.dirname(p))


def _with_timeout(fn, *args):
    """Klasör işlemleri kesilemez; yanıt vermeyen paylaşımda beklemeyi sınırlar."""
    box = {}

    def run():
        try:
            box["value"] = fn(*args)
        except BaseException as e:
            box["error"] = e
    th = threading.Thread(target=run, daemon=True)
    th.start()
    th.join(FOLDER_TIMEOUT)
    if th.is_alive():
        raise UpdateError(T("Klasör yanıt vermedi; paylaşımın olduğu bilgisayar açık mı?"))
    if isinstance(box.get("error"), OSError):
        raise UpdateError(T("Klasör okunamadı: {0}").format(box["error"]))
    if "error" in box:
        raise box["error"]
    return box["value"]


def find_latest(source):
    """Kaynaktaki update.json: {"version", "ways", "notes", "http", "base"}."""
    source = clean_source(source)
    if not source:
        raise UpdateError(T("Güncelleme kaynağı yazılmamış."))
    return _find_http(source) if is_http(source) else _with_timeout(_find_folder, source)


# ---------------------------------------------------------------------------
# indirme ve denetim
# ---------------------------------------------------------------------------

class _Missing(Exception):
    """update.json'da yazan dosya yerinde yok: diğer yol denenir."""


def _get(pkg, rel, dst, limit):
    """Kaynaktaki dosyayı dst'ye alır; (sha256, boyut) döndürür."""
    h, n = hashlib.sha256(), 0
    try:
        src = _open_url(urljoin(pkg["base"], quote(rel)), timeout=60) if pkg["http"] \
            else open(os.path.join(pkg["base"], *rel.split("/")), "rb")
        with src, open(dst, "wb") as d:
            while True:
                b = src.read(1 << 16)
                if not b:
                    return h.hexdigest(), n
                n += len(b)
                if n > limit:
                    raise UpdateError(T("Paket beklenenden büyük; kurulmadı."))
                h.update(b)
                d.write(b)
    except FileNotFoundError:
        raise _Missing(rel)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise _Missing(rel)
        raise UpdateError(_http_error(e))
    except (OSError, ValueError) as e:
        raise UpdateError(_http_error(e) if pkg["http"] else T("Klasör okunamadı: {0}").format(e))


def _bad_hash(name):
    return UpdateError(T("{0}, {1} içindeki SHA-256 özetiyle uyuşmuyor (dosya eksik kopyalanmış olabilir); kurulmadı.")
                       .format(name, MANIFEST))


def _unzip(path, out):
    try:
        with zipfile.ZipFile(path) as z:
            infos = z.infolist()
            if sum(i.file_size for i in infos) > MAX_UNPACKED:
                raise UpdateError(T("Paket beklenenden büyük; kurulmadı."))
            for i in infos:
                parts = i.filename.replace("\\", "/").split("/")
                if ".." in parts or parts[0] == "" or ":" in i.filename:
                    raise UpdateError(T("Paketin içeriği geçersiz; kurulmadı."))
            z.extractall(out)               # her dosyanın CRC'si de denetlenir
    except (zipfile.BadZipFile, EOFError, NotImplementedError, RuntimeError, zipfile.zlib.error):
        raise UpdateError(T("Zip bozuk ya da henüz tamamı kopyalanmamış; kurulmadı."))


def _fetch_zip(pkg, way, work, out):
    zp = os.path.join(work, "package.zip")
    args = (pkg, way["file"], zp, MAX_ZIP)
    sha, _ = _get(*args) if pkg["http"] else _with_timeout(_get, *args)
    if way["sha256"] and sha != way["sha256"]:
        raise _bad_hash(way["file"])
    _unzip(zp, out)


def _fetch_files(pkg, way, work, out):
    def run():
        left = MAX_UNPACKED
        for rel, want in way["sha256"].items():
            dst = os.path.join(out, "kovmate", *rel.split("/"))
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            sha, n = _get(pkg, way["folder"] + "/" + rel, dst, left)
            left -= n
            if sha != want:
                raise _bad_hash(rel)
    run() if pkg["http"] else _with_timeout(run)


def fetch(pkg, work):
    """Paketi work klasörüne alır, denetler; açılmış paketin klasörünü döndürür."""
    for way in pkg["ways"]:
        out = os.path.join(work, "package")
        shutil.rmtree(out, ignore_errors=True)
        os.makedirs(out)
        try:
            (_fetch_zip if way["kind"] == "zip" else _fetch_files)(pkg, way, work, out)
            break
        except _Missing as e:
            missing = str(e)
    else:
        raise UpdateError(T("{0} içinde yazan dosya yerinde yok: {1}").format(MANIFEST, missing))
    root = os.path.join(out, "kovmate")
    need = ["scripts/kovmate.py", "scripts/kovmate_setup.py", "data/setup_ui.html", "data/VERSION",
            "scripts/install-windows.ps1" if IS_WINDOWS else "scripts/install-linux.sh"]
    if not all(os.path.isfile(os.path.join(root, *n.split("/"))) for n in need):
        raise UpdateError(T("Paketin içeriği geçersiz; kurulmadı."))
    with open(os.path.join(root, "scripts", "kovmate.py"), encoding="utf-8") as f:
        m = re.search(r'^__version__ = "([^"]+)"', f.read(), re.M)
    with open(os.path.join(root, "data", "VERSION"), encoding="utf-8") as f:
        ver = f.read(100).strip()
    if ver != pkg["version"] or not m or m[1] != ver or \
            (pkg.get("built") and read_build(os.path.join(root, "data"), ver) != pkg["built"]):
        raise UpdateError(T("Paketin içindeki sürüm, {0} içinde yazan sürümle uyuşmuyor; kurulmadı.").format(MANIFEST))
    return root


# ---------------------------------------------------------------------------
# ayarlar ve durum
# ---------------------------------------------------------------------------

def _core():
    import kovmate
    return kovmate


def _general(path):
    """Config dosyasının [general] ve [update] ayarları tek sözlükte; dosya yok ya da bozuksa boş (hatayı config denetimi gösterir)."""
    core = _core()
    try:
        g = core.flat_update(core.toml_load(path)).get("general")
        return g if isinstance(g, dict) else {}
    except (OSError, ValueError, AttributeError):
        return {}


def _source(v):
    try:
        v = v.strip() if isinstance(v, str) else ""
        return (DEFAULT_SOURCE if v.lower() == "internet" else clean_source(v)) or None
    except UpdateError:
        return None


def _period(v):
    return v if isinstance(v, int) and not isinstance(v, bool) and 1 <= v <= MAX_PERIOD else None


def _legacy(d):
    """v2.2 ve öncesinin bu bilgisayara özel ayarları (settings.json); kaydedince config_<Ad>.toml'a taşınır."""
    s = _core().local_settings(d)
    own, chosen = s.get("update_source"), s.get("update_from")
    if chosen not in ORIGINS:          # yalnız adres yazılmış (2.1-rc49)
        chosen = "own" if own else None
    return {"update_source": "internet" if chosen == "internet" else own or "" if chosen == "own" else None,
            "update_period": s.get("update_period"), "update_mode": s.get("update_mode")}


def local_update(d):
    """Bu bilgisayara özel güncelleme ayarları: config_<Ad>.toml [update], yazılmayan alan için settings.json'daki eski değer.
    source "" = kendi kaynağı seçili ama adresi yazılmamış (v2.2'den); None = ortak ayar geçerli."""
    old, g = _legacy(d), _general(_core().resolve_config_arg(d))
    src, per, mode = _source(g.get("update_source")), _period(g.get("update_period")), g.get("update_mode")
    if not src and old["update_source"] is not None:
        src = _source(old["update_source"]) or ""
    return {"source": src, "period": per or _period(old["update_period"]), "mode": mode if mode in MODES else old["update_mode"]}


def adopt_legacy(d, general):
    """settings.json'daki eski ayarları, config'te yazılı olmayan alanlara koyar. Dosya yazılınca drop_legacy çağrılır."""
    for k, v in _legacy(d).items():
        if v and v != ("manual" if k == "update_mode" else None):
            general.setdefault(k, v)


def drop_legacy(d):
    core = _core()
    old = core.local_settings(d)
    if set(LEGACY_KEYS) & set(old):
        core.set_local_settings(d, **dict(dict.fromkeys(LEGACY_KEYS), update_last_source=old.get("update_source") or old.get("update_last_source")))


def own_only(d):
    """Kaynak ya da aralık yalnız bu bilgisayara mı yazılı (config_<Ad>.toml)? Değilse kart ortak ayarı değiştirir."""
    loc = local_update(d)
    return loc["source"] is not None or bool(loc["period"])


def save(d, **kw):
    """Güncelleme kartı ve `kovmate update --source`: kaynak ve aralık ortak [update]'e, bu bilgisayar kendi değerini
    kullanıyorsa oraya yazılır (kullanıcı: "iki secenek daha sade degil miydi?"). mode hep bilgisayara özeldir.
    own=True: bugünkü değerler bu bilgisayara özel olur; own=False: ortak ayara dönülür."""
    own = kw.pop("own", None)
    if own is not None:
        save_local(d, source=settings(d)[0] if own else None, period=period(d) if own else None)
    if "mode" in kw:
        save_local(d, mode=kw.pop("mode"))
    if kw:
        _save(d, kw, shared=not own_only(d))


def save_local(d, **kw):
    """config_<Ad>.toml [update]; None = alanı kaldır (ortak değer geçerli olur)."""
    _save(d, kw, shared=False)


def _save(d, kw, shared):
    """Henüz config yoksa ya da eski tek dosya düzenindeyse settings.json'da bekler, ilk Kaydet'te config'e taşınır."""
    if kw.get("source"):
        src = kw["source"].strip()
        src = DEFAULT_SOURCE if src.lower() == "internet" else clean_source(src)
        kw["source"] = "internet" if src.rstrip("/").lower() == DEFAULT_SOURCE.rstrip("/") else src
    general = {"update_" + k: v or None for k, v in kw.items()}
    if general.get("update_mode") == "manual":
        general["update_mode"] = None                      # varsayılan: yazılmaz
    was = own_source(d)
    if "source" in kw and was:                              # internete geçince yazılmış adres unutulmasın
        _core().set_local_settings(d, update_last_source=was)
    import kovmate_setup
    err = kovmate_setup.save_update(d, general, shared)
    if err is None:
        return
    if err:
        raise UpdateError(err)
    if "source" in kw:
        src = general.pop("update_source")
        general.update(update_from="internet" if src == "internet" else "own" if src else "shared",
                       update_source=None if src == "internet" else src)
    _core().set_local_settings(d, **general)


def own_source(d):
    """Kullanılan kendi kaynağının adresi; internet seçiliyken son yazılanı."""
    s, old = settings(d)[0], _core().local_settings(d)
    return s if s and s != DEFAULT_SOURCE else str(old.get("update_last_source") or old.get("update_source") or "")


def shared_settings(d):
    """common_config.toml [update] (kaynak, aralık); yazılmamışsa None. Dosyayla bütün bilgisayarlara taşınır."""
    g = _general(os.path.join(d, _core().SHARED_FILE))
    return _source(g.get("update_source")), _period(g.get("update_period"))


def origin(d):
    """Kaynak nereden: internet | own (bu bilgisayara özel) | shared (ortak). Hiçbiri yazılmamışsa internet."""
    s = local_update(d)["source"]
    if s is not None:
        return "internet" if s.rstrip("/").lower() == DEFAULT_SOURCE.rstrip("/") else "own"
    return "shared" if shared_settings(d)[0] else "internet"


def settings(d):
    """(kaynak, kip): bilgisayara özel, yoksa ortak, yoksa internet. Kip hep bilgisayara özeldir."""
    loc = local_update(d)
    src = loc["source"] if loc["source"] is not None else shared_settings(d)[0] or DEFAULT_SOURCE
    return src, loc["mode"] if loc["mode"] in MODES else "manual"


def uses_internet(d):
    return settings(d)[0] == DEFAULT_SOURCE


def period(d):
    """Otomatik denetim aralığı (dakika): bilgisayara özel, yoksa ortak, yoksa günde bir."""
    return local_update(d)["period"] or shared_settings(d)[1] or PERIOD


def state_path():
    return os.path.join(_core().machine_dir(), "update_state.json")


def read_state():
    try:
        with open(state_path(), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def write_state(**kw):
    with _STATE_LOCK:          # aynı anda açılan iki sayfa
        return _write_state(kw)


def _write_state(kw):
    d = read_state()
    d.update(kw)
    d = {k: v for k, v in d.items() if v is not None}
    p = state_path()
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p + ".tmp", "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=1)
        os.replace(p + ".tmp", p)
    except OSError as e:
        LOG.warning(T("Güncelleme durumu yazılamadı: %s"), e)
    return d


def installed_version():
    """Diskte kurulu sürüm (çalışan sürümden yeni olabilir: uygulama açıkken güncellendiyse)."""
    try:
        with open(os.path.join(_core().app_dir(), "data", "VERSION"), encoding="utf-8") as f:
            return f.read().strip() or None
    except OSError:
        return None


def installed_build():
    ver = installed_version()
    return read_build(os.path.join(_core().app_dir(), "data"), ver) if ver else None


def current_build():
    return installed_build() if installed_version() else RUNNING_BUILD


def in_progress():
    """Bir güncelleme sürüyor mu? (servis ya da başka bir pencere başlatmış olabilir)"""
    try:
        with open(os.path.join(_core().machine_dir(), "update.lock")) as f:
            return _core().pid_alive(int(f.read().strip() or 0))
    except FileNotFoundError:
        return False
    except (OSError, ValueError):       # kilit şu an yazılıyor
        return True


def ready_version():
    """Açık uygulamanın geçebileceği kurulu sürüm; yoksa None. Kurulu programdan çalışmıyorsa (açılmış paket, depo)
    kurulu sürüme geçilmez."""
    core, here = _core(), os.path.dirname(os.path.abspath(__file__))
    ver = installed_version()
    if not ver or (ver == core.__version__ and installed_build() == RUNNING_BUILD) or in_progress() \
            or os.path.normcase(os.path.realpath(here)) != os.path.normcase(os.path.realpath(core.scripts_dir())):
        return None
    return ver


def current_version():
    return installed_version() or _core().__version__


def info(d):
    """Uygulama için özet; ağa çıkmaz."""
    src, mode = settings(d)
    st, cur, built = read_state(), current_version(), current_build()
    same_src = st.get("source") == src
    latest = st.get("latest") if same_src else None
    latest_built = st.get("latest_built") if latest else None
    waits = _label(latest, latest_built) if latest else ""
    versions = (st.get("versions") or []) if same_src else []
    # kurulu sürümden sonra çıkanların hepsi: arada sürüm atlayan kullanıcı onların yeniliklerini de görsün
    changes = [e for e in versions if e.get("changes") and newer_package({"version": e["version"], "built": e.get("built")}, cur, built)]
    sh, sh_period = shared_settings(d)
    return {"source": src, "from": origin(d), "shared": sh, "shared_period": sh_period, "own_only": own_only(d), "internet": uses_internet(d), "site": DEFAULT_SOURCE, "own": own_source(d), "mode": mode, "period": period(d), "current": cur, "running": _core().__version__,
            "current_built": built, "running_built": RUNNING_BUILD, "latest_built": latest_built,
            "installed": installed_version() is not None, "ready": ready_version(),
            "latest": latest, "newer": bool(latest and newer_package({"version": latest, "built": latest_built}, cur, built)),
            "notes": st.get("notes") if same_src else None,
            "checked": st.get("checked") if same_src else None,
            "versions": versions, "changes": changes,
            "chosen": bool(st.get("chosen") and st["chosen"] == [cur, latest]),
            "error": st.get("error") if same_src else None, "offline": bool(same_src and st.get("error") and st.get("offline")),
            "failed": latest if waits and st.get("failed") == waits else None,
            "needs_admin": latest if waits and st.get("needs_admin") == waits else None, "last": st.get("last")}


def check(d, auto=False):
    """Kaynağa bakar, sonucu durum dosyasına yazar; paketi döndürür. `tried` yalnız otomatik denetimin zamanıdır:
    sayfa açılışı ya da "Şimdi denetle" sıradaki otomatik güncellemeyi geciktirmez."""
    src, _ = settings(d)
    now, st = time.time(), read_state()
    when = {"tried": now} if auto else {"tried": None} if st.get("source") != src else {}
    try:
        pkg = find_latest(src)
    except UpdateError as e:
        write_state(source=src, error=str(e), offline=True, **when)      # kaynağa bakılamadı (kurulum hatası değil)
        raise
    if not auto and st.get("error"):
        when = {"tried": None}                 # kaynağa yeniden ulaşıldı: otomatik denetim beklemesin
    write_state(source=src, checked=now, **when, latest=pkg["version"], latest_built=pkg["built"], notes=pkg["notes"], error=None, offline=None,
                versions=[{"version": e["version"], "date": e["date"], "built": e["built"], "changes": e.get("changes")} for e in [pkg] + pkg["versions"]])
    return pkg


def check_on_open(d):
    """Uygulama sayfası açılınca ya da yenilenince: kaynak yazılıysa yeni sürüm var mı diye yalnız bakar, kurmaz."""
    if os.environ.get("KOVMATE_NO_OPEN_CHECK") or not settings(d)[0] or in_progress():      # testler ağa çıkmasın
        return False
    try:
        check(d)
    except UpdateError as e:
        LOG.info("update: %s", e)
    return True


def forget_check():
    """Otomatik kip açılınca servis ilk denetimi bir aralık beklemeden (birkaç dakika içinde) yapar."""
    write_state(tried=None, checked=None)


def due(d, now=None):
    """Otomatik kipte denetim zamanı geldi mi?"""
    src, mode = settings(d)
    if mode != "auto" or not src:
        return False
    now = time.time() if now is None else now
    st = read_state()
    if st.get("source") != src:
        return True
    tried, checked = float(st.get("tried") or 0), float(st.get("checked") or 0)
    if tried > now or checked > now:         # saat geri alınmış
        return True
    every = period(d) * 60
    return now - tried >= (min(RETRY, every) if st.get("error") else every)


# ---------------------------------------------------------------------------
# kurulum
# ---------------------------------------------------------------------------

# Yönetici izni isteyen dosyalar (yalnız Linux): pakettekiyle aynıysa güncelleme şifre sormaz
ADMIN_FILES = (("70-kovmate.rules", "udev/rules.d/70-kovmate.rules"),
               ("60-kovmate-i2c.rules", "udev/rules.d/60-kovmate-i2c.rules"))
ADMIN_SCRIPT = """set -e
install -m 0644 "$1/70-kovmate.rules" /etc/udev/rules.d/70-kovmate.rules
install -m 0644 "$1/60-kovmate-i2c.rules" /etc/udev/rules.d/60-kovmate-i2c.rules
echo i2c-dev > /etc/modules-load.d/kovmate-i2c.conf
modprobe i2c-dev 2>/dev/null || true
udevadm control --reload-rules
udevadm trigger --subsystem-match=hidraw
udevadm trigger --subsystem-match=i2c-dev 2>/dev/null || true
"""


def needs_admin(root):
    if IS_WINDOWS:
        return False
    etc = os.environ.get("KOVMATE_ETC", "/etc")
    for name, dst in ADMIN_FILES:
        try:
            with open(os.path.join(root, "data", "linux", name), "rb") as a, open(os.path.join(etc, dst), "rb") as b:
                if a.read() != b.read():
                    return True
        except OSError:
            return True
    return not os.path.exists(os.path.join(etc, "modules-load.d", "kovmate-i2c.conf"))


def _admin_step(root):
    """Tek şifreyle yönetici adımı: terminalde sudo, uygulamadan pkexec (masaüstünün şifre penceresi)."""
    tool = "sudo" if sys.stdin is not None and sys.stdin.isatty() else "pkexec"
    print(T("==> Aygıt izinleri yenileniyor (yönetici şifresi istenir)"), flush=True)
    try:
        rc = subprocess.run([tool, "/bin/sh", "-c", ADMIN_SCRIPT, "sh", os.path.join(root, "data", "linux")]).returncode
    except OSError:
        rc = 127
    if rc != 0:
        raise UpdateError(T("Yönetici izni verilmedi; güncelleme yapılmadı."))


class _Lock:
    """Aynı anda tek güncelleme (servis ve uygulama birlikte başlatabilir)."""

    def __enter__(self):
        self.path = os.path.join(_core().machine_dir(), "update.lock")
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        for _ in range(2):
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                with os.fdopen(fd, "w") as f:
                    f.write(str(os.getpid()))
                return self
            except FileExistsError:
                try:
                    with open(self.path) as f:
                        pid = int(f.read().strip() or 0)
                    fresh = time.time() - os.path.getmtime(self.path) < 5
                except (OSError, ValueError):
                    pid, fresh = 0, False
                if fresh or (pid != os.getpid() and _core().pid_alive(pid)):
                    break
                try:
                    os.remove(self.path)
                except OSError:
                    break
        raise UpdateError(T("Başka bir güncelleme sürüyor."))

    def __exit__(self, *a):
        try:
            os.remove(self.path)
        except OSError:
            pass


def _log_file():
    p = os.path.join(_core().logs_dir(), "update.log")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    try:
        if os.path.getsize(p) > 500_000:
            os.replace(p, p + ".old")
    except OSError:
        pass
    return open(p, "a", encoding="utf-8")


def _run_installer(root, service, log, older=False):
    """Yeni paketin kurulum betiği. Çıktısı ekrana ve logs/update.log'a yazılır."""
    env = dict(os.environ, KOVMATE_UPDATE="1", KOVMATE_UPDATE_SERVICE=service, KOVMATE_LANG=language(),
               PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
    env.pop("KOVMATE_WEB_CHILD", None)
    if os.environ.get("KOVMATE_PROGRESS"):
        env["KOVMATE_WEB_CHILD"] = "1"          # "##progress N" satırları
    kw = {}
    if IS_WINDOWS:
        cmd = ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
               os.path.join(root, "scripts", "install-windows.ps1")]
        kw["creationflags"] = WIN_NO_WINDOW
    else:
        cmd = ["bash", os.path.join(root, "scripts", "install-linux.sh")]
        kw["start_new_session"] = True          # terminal/uygulama kapanırsa kurulum yarım kalmasın
    if older:                                   # eski sürüme geçiş: betik bunsuz çıkış kodu 3 ile durur
        cmd.append("-Force" if IS_WINDOWS else "--force")
    relogin = False
    p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env,
                         cwd=root, **kw)
    for raw in p.stdout:
        line = raw.decode("utf-8", "replace").rstrip("\r\n")
        if line.startswith("##relogin"):
            relogin = True
            continue
        try:
            print(line, flush=True)
        except (OSError, ValueError):           # çıktıyı okuyan kapandı: kurulum sürer
            pass
        if not line.startswith("##progress"):
            log.write(line + "\n")
            log.flush()
    return p.wait(), relogin


def _installed_ok(version, built=None):
    core = _core()
    exe = core.win_python_paths()[0] if IS_WINDOWS else "python3"
    kw = {"creationflags": WIN_NO_WINDOW} if IS_WINDOWS else {}
    try:
        r = subprocess.run([exe, os.path.join(core.scripts_dir(), "kovmate.py"), "--version"], capture_output=True,
                           timeout=60, stdin=subprocess.DEVNULL, **kw)
    except (OSError, subprocess.SubprocessError):
        return False
    return r.returncode == 0 and r.stdout.decode("utf-8", "replace").strip() == "kovmate v" + version \
        and installed_version() == version and (not built or installed_build() == built)


def _restore(backup):
    core = _core()
    for sub in ("scripts", "data"):
        shutil.copytree(os.path.join(backup, sub), os.path.join(core.app_dir(), sub), dirs_exist_ok=True)
    if not os.path.exists(os.path.join(backup, "data", "BUILD")):      # yeni paketten kalan zaman eskisine yapışmasın
        try:
            os.remove(os.path.join(core.app_dir(), "data", "BUILD"))
        except OSError:
            pass


def install(pkg, cfg_path, auto=False):
    """Paketi indirir, denetler, kurar. auto: şifre gereken sürüm kurulmaz, kullanıcıya bırakılır."""
    core = _core()
    old, new = current_version(), pkg["version"]
    # aynı numaralı yeni pakette iletiler çıkış zamanını da yazar
    old_name, new_name = (_name(old, current_build()), _name(new, pkg.get("built"))) if old == new else ("v" + old, "v" + new)
    if installed_version() is None:
        raise UpdateError(T("kovmate bu bilgisayarda kurulu değil; önce kurulum paketini çalıştırın."))
    with _Lock():
        work = tempfile.mkdtemp(prefix="kovmate-update-")
        try:
            print(T("==> İndiriliyor: kovmate {0}").format(new_name), flush=True)
            root = fetch(pkg, work)
            if needs_admin(root):
                if auto:
                    write_state(needs_admin=_label(new, pkg.get("built")))
                    raise UpdateError(T("Bu sürüm yönetici şifresi istiyor; uygulamadan “Güncelle” ile kurun."))
                _admin_step(root)
            running = core.svc_running()[0]
            service = "none" if not running else "enable" if core.svc_enabled() else "start"
            backup = os.path.join(work, "backup")
            for sub in ("scripts", "data"):
                shutil.copytree(os.path.join(core.app_dir(), sub), os.path.join(backup, sub),
                                ignore=shutil.ignore_patterns("__pycache__"))
            with _log_file() as log:
                log.write("%s  %s -> %s (%s)\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), old_name, new_name,
                                                     "auto" if auto else "manual"))
                rc, relogin = _run_installer(root, service, log, older=is_newer(old, new))
                # yeni sürümde servis açılmıyorsa da eskisine dönülür: klavye/fare geçişsiz kalmasın
                svc_ok = not running or core.svc_running()[0]
                if rc != 0 or not _installed_ok(new, pkg.get("built")) or not svc_ok:
                    log.write("FAILED rc=%s service=%s\n" % (rc, svc_ok))
                    write_state(failed=_label(new, pkg.get("built")))
                    _restore(backup)
                    if running and not core.svc_running()[0]:
                        core.svc_start(cfg_path)
                    raise UpdateError(T("{0} kurulamadı; {1} geri kondu. Ayrıntı: logs/update.log").format(new_name, old_name))
            write_state(failed=None, needs_admin=None,
                        last={"from": old, "to": new, "time": time.time(), "auto": bool(auto), "relogin": relogin})
            print(T("==> kovmate güncellendi: {0} → {1}").format(old_name, new_name), flush=True)
            if relogin:
                print(T("    GNOME eklentisi de yenilendi: oturumu bir kez kapatıp açın."))
        finally:
            shutil.rmtree(work, ignore_errors=True)
    return new


def install_version(d, pkg, version, cfg_path):
    """Kullanıcının seçtiği sürüm. Son sürüm değilse otomatik kip kapatılır: yoksa servis ertesi gün son sürüme
    geri çekerdi (v2.2 ve öncesi config'teki kipi okumaz, orada hep elle)."""
    core = _core()
    one, latest = pick(pkg, version), pkg["version"]
    hold = version != latest and settings(d)[1] == "auto"
    if hold:
        save_local(d, mode=None)
    try:
        new = install(one, cfg_path)
    except BaseException:
        if hold:
            save_local(d, mode="auto")
        raise
    write_state(chosen=[version, latest] if version != latest else None)
    if hold:
        print(T("    Otomatik güncelleme kapatıldı; açmak için: Sistem → Hakkında → ⚙."))
    return new


def cmd_update(args, cfg_path):
    d = os.path.dirname(os.path.abspath(cfg_path))
    core = _core()
    auto, before = bool(args.auto), None
    if auto:
        try:
            import kovmate_setup  # noqa: F401  (dosyalar değişmeden yüklensin; _record kullanır)
        except Exception:
            pass
    try:
        if args.source is not None:
            if args.source.strip().lower() == "shared":
                save(d, own=False)
            else:
                save(d, source=args.source.strip() or "internet")
        if args.mode:
            save_local(d, mode=args.mode)
            if args.mode == "auto":
                forget_check()
        src, mode = settings(d)
        if args.source is not None or args.mode:
            print(T("Güncelleme kaynağı: {0}").format(src or "–"))
            print(T("Güncelleme: {0}").format(T("{0} dakikada bir denetle ve kendiliğinden kur").format(period(d)) if mode == "auto" else T("elle")))
            return 0
        if auto and not due(d):
            return 0
        before = read_state().get("error")
        print(T("==> Yeni sürüm aranıyor: {0}").format(src or "–"), flush=True)
        pkg = check(d, auto=auto)
        cur, built = current_version(), current_build()
        newer = newer_package(pkg, cur, built)
        if args.list:
            for e in [pkg] + pkg["versions"]:
                when = build_text(e["built"]) or e["date"]
                print("    v%s%s%s" % (e["version"], "  " + when if when else "",
                                       "  " + T("(kurulu)") if e["version"] == cur and not (e is pkg and newer) else ""))
            return 0
        if args.to:
            want = args.to.strip().lstrip("v")
            pick(pkg, want)
            if want == cur and not (want == pkg["version"] and newer):
                print(T("    v{0} zaten kurulu.").format(cur))
                return 0
            print(T("    Seçilen sürüm: v{0} (kurulu: v{1})").format(want, cur), flush=True)
            if not args.check and core.confirm(T("Şimdi kurulsun mu?"), args.yes):
                install_version(d, pkg, want, cfg_path)
            return 0
        if not newer:
            print(T("    kovmate güncel ({0}).").format(_name(cur, built)))
            return 0
        if pkg["version"] == cur:
            print(T("    v{0} için daha yeni bir paket var: {1}").format(cur, build_text(pkg["built"])), flush=True)
        else:
            print(T("    Yeni sürüm: v{0} (kurulu: v{1})").format(pkg["version"], cur), flush=True)
        if args.check:
            return 0
        if auto:
            st = read_state()
            if _label(pkg["version"], pkg["built"]) in (st.get("failed"), st.get("needs_admin")):
                LOG.info("update: v%s skipped (failed or needs admin)", pkg["version"])
                return 0
        elif not core.confirm(T("Şimdi kurulsun mu?"), args.yes):
            print(T("Kurmak için: kovmate update -y"))
            return 0
        new = install(pkg, cfg_path, auto=auto)
        write_state(chosen=None)
        if auto:
            _record(d, T("otomatik güncelleme: v{0} → v{1}").format(cur, new), True)
        return 0
    except UpdateError as e:
        print("!! " + str(e))
        if uses_internet(d) and read_state().get("offline"):
            print(T("Bu bilgisayar internete çıkmıyorsa kendi kaynağınızı yazın: kovmate update --source ADRES"))
        if auto:
            write_state(error=str(e))          # en geç bir saat sonra yeniden denenir
            if str(e) != before:               # internetsiz bilgisayarda her saat aynı satır işlem kaydını doldurmasın
                _record(d, str(e), False)
        return 1


def _record(d, detail, ok):
    """Otomatik güncellemenin sonucu uygulamadaki işlem kaydında da görünsün."""
    try:
        import kovmate_setup
        kovmate_setup.Activity(d).add("update", detail, ok)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# düzenli denetim (servis)
# ---------------------------------------------------------------------------

def spawn_auto(cfg_path):
    """Güncellemeyi servisten bağımsız bir süreçte başlatır (kurulum servisi durdurup yeniden başlatır)."""
    core = _core()
    script = os.path.join(core.scripts_dir(), "kovmate.py")
    if not os.path.exists(script):
        return False
    tail = [script, "--config", os.path.dirname(os.path.abspath(cfg_path)), "update", "--auto"]
    if IS_WINDOWS:
        # pythonw değil python: kurulum betiğinin çıktısı günlüğe alınır; pencere açılmaz
        subprocess.Popen([core.win_python_paths()[0]] + tail, close_fds=True, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=0x00000200 | WIN_NO_WINDOW)
        return True
    # systemd servis durunca onun başlattığı süreçleri de kapatır: ayrı geçici birim gerekir
    env = [f"--setenv={k}={os.environ[k]}" for k in
           ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CURRENT_DESKTOP", "KOVMATE_LANG") if os.environ.get(k)]
    r = subprocess.run(["systemd-run", "--user", "--collect", "--quiet", "--unit=kovmate-update", *env,
                        "python3"] + tail, capture_output=True, stdin=subprocess.DEVNULL, timeout=30)
    if r.returncode != 0:
        raise OSError(r.stderr.decode("utf-8", "replace").strip() or "systemd-run")
    return True


def start_daily(cfg_path, first=FIRST_DELAY, every=30):
    """Servisin arka plan iş parçacığı. Ayar her seferinde yeniden okunur: servisi yeniden başlatmak gerekmez."""
    d = os.path.dirname(os.path.abspath(cfg_path))

    def loop():
        time.sleep(first)
        while True:
            try:
                if due(d):
                    LOG.info(T("Güncelleme denetimi başlatılıyor"))
                    spawn_auto(cfg_path)
            except Exception as e:           # güncelleme servisi hiçbir durumda durdurmasın
                LOG.warning(T("Güncelleme denetimi başlatılamadı: %s"), e)
            time.sleep(every)
    th = threading.Thread(target=loop, name="update", daemon=True)
    th.start()
    return th


def _running_build():
    data = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
    try:
        with open(os.path.join(data, "VERSION"), encoding="utf-8") as f:
            return read_build(data, f.read(100).strip())
    except OSError:
        return None


RUNNING_BUILD = _running_build()
