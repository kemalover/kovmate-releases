"""kovmate uçan pano (flying clipboard): kopyalanan metin, iki bilgisayarın da erişebildiği ortak bir klasör
üzerinden diğer bilgisayara taşınır ve pano geçmişi olarak tutulur (kullanıcı, 2026-12-25: "sadece clipboard'a
kopyalanan belli uzunluktaki metinler servis ile paylasilan alana yazilir ve diger bilgisayara gecildiginde ...
clipboard'a alir", "temp bir dosya olsa ve bu dosya ayni zamana clipboard history olsa").

Akış:
  - Her bilgisayar yalnız kendi dosyasına yazar: <klasör>/kovmate-clip/<bilgisayar>.json. İki bilgisayar aynı
    dosyaya hiç yazmaz; dosya önce geçici adla yazılıp adı değiştirilir, okuyan yarım dosya görmez.
  - Gönderme (clipboard_send; kullanıcı: "ctrl+shift+c ile kopyalansin ve gonderilsin", "ctrl+shift+v yaparsa ortak
    alandaki bilgiyi alip onu yapistirsin"): "key" = iki pano ayrı. Gönderme kısayolu seçili metni kopyalar ve hemen
    yazar; yapıştırma kısayolu ortak alandaki son metni yerel panoyu bozmadan yapıştırır (zaman karşılaştırması ve
    süre sınırı yok). Geçişte yerel panoya dokunulmaz. "auto" = her kopya yazılır, klavye/fare gelince alınır (aşağıda).
  - Kopyalayınca ("auto"): servis panoyu izler; yeni metin sınırın altındaysa 1 sn sonra (art arda kopyalamalarda yalnız
    sonuncusu) kendi dosyasına "copy" kaydı olarak eklenir (metin, zaman, kaynak bilgisayar).
  - Klavye/fare gelince: diğer bilgisayarların dosyalarındaki en yeni kayda bakılır. clipboard_max_age dakikadan
    eski değilse, bu bilgisayarda daha önce alınmadıysa ve burada o andan sonra kopyalanmış bir şey yoksa metin
    panoya konur; kendi dosyasına "recv" kaydı yazılır (alan bilgisayar, panoya alınma zamanı). Yapıştırma anı
    güvenilir biçimde bilinemediği için "panoya alındı" zamanı tutulur.
  - Geçmiş (kullanıcı: "20 kayit olsun liste doldugunda circular olarak eskinin uzerine yazilsin"): bütün
    bilgisayarlarda toplam son clipboard_history kopya; daha eskisi sahibinin dosyasından da silinir.
  - Geçmişi temizle: bilgisayar kendi kayıtlarını siler ve dosyasına temizleme zamanı yazar; diğer bilgisayarların
    servisi bunu görünce kendi dosyasındaki eski kayıtları siler (kapalı bilgisayarınki açılana kadar kalır).
  - Klasör işleri ayrı bir iş parçacığında yapılır: ağ paylaşımına ulaşılamazsa geçiş hiç beklemez, hata yalnız
    günlüğe ve durum dosyasına yazılır.
  - Parola yöneticisinin "izleme" işareti koyduğu kopyalar gönderilmez.
  - Şifreleme isteğe bağlı (clipboard_encrypt, varsayılan kapalı): her bilgisayarda aynı parola girilir; parola
    yerine ondan türetilen anahtar yalnız settings.json'a yazılır (ortak klasöre ve config'e asla). cryptography
    paketi yalnız şifreleme açıkken gerekir.

Config:
  config_<Ad>.toml [general]  clipboard = "off" | "both" | "send" | "receive"   (varsayılan "off")
                              shared_folder = "\\\\sunucu\\pay\\kovmate" | "smb://sunucu/pay/kovmate" | "/mnt/pay"
  common_config.toml [general] clipboard_send = "key" | "auto",
                              clipboard_send_keys = ["Ctrl+Alt+C", "Ctrl+Alt+Shift+C"],
                              clipboard_paste_keys = ["Ctrl+Alt+V", "Ctrl+Alt+Shift+V"]
  common_config.toml [general] clipboard_max_chars = 20000, clipboard_max_age = 30 (dakika),
                              clipboard_history = 20 (kayıt), clipboard_encrypt = false

Dosya: {"v": 2, "computer": "<ad>", "updated": <epoch>, "cleared": <epoch|null>, "deleted": [<id>…], "records": [...]}
  deleted: tek tek silinen kayıtlar; her bilgisayar başkasının sildiği kaydı kendi dosyasından atar
  copy: {"kind": "copy", "id", "from", "time", "len", "text" | "enc": "<Fernet>"}
  recv: {"kind": "recv", "id": <kaynak kaydın id'si>, "from", "time": <kopyalama>, "by", "at": <panoya alınma>, "len"}
"""
import base64
import hashlib
import json
import logging
import os
import queue
import re
import secrets
import shutil
import subprocess
import threading
import time

try:
    from kovmate_i18n import T
except ImportError:  # pragma: no cover
    def T(text):
        return text

LOG = logging.getLogger("kovmate")
IS_WINDOWS = os.name == "nt"

MODES = ("off", "both", "send", "receive")
SUBDIR = "kovmate-clip"
EXT = ".json"
FORMAT = 2
SENDS = ("key", "auto")
DEFAULT_SEND = "key"
DEFAULT_SEND_KEYS = ("Ctrl+Alt+C", "Ctrl+Alt+Shift+C")
DEFAULT_PASTE_KEYS = ("Ctrl+Alt+V", "Ctrl+Alt+Shift+V")
DEFAULT_MAX_CHARS = 20000
DEFAULT_MAX_AGE = 30            # dakika: otomatik panoya alma
DEFAULT_HISTORY = 20            # kayıt
MAX_MAX_CHARS = 1000000
MAX_MAX_AGE = 24 * 60
MAX_HISTORY = 200
MAX_FILE = 64 * 1024 * 1024
MAX_DELETED = 200          # silinen kayıtların id'si; geçmiş sınırından çok uzun, dosya büyümesin
PASTE_RESTORE_S = 0.4           # yapıştırma tuşundan sonra eski pano bu kadar sonra geri konur
DEBOUNCE_S = 1.0                # art arda kopyalamalarda yalnız sonuncusu yazılır
POLL_S = 0.5                    # pano sayacına bakma aralığı
SCAN_S = 30.0                   # diğer dosyalardaki temizleme zamanına bakma aralığı
KEY_SALT = b"kovmate-flying-clipboard-v1"
KEY_ROUNDS = 200000
STATE_FILE = "clipboard_state.json"
SETTINGS_KEY = "clipboard_key"


class ClipError(Exception):
    pass


# ---------------------------------------------------------------------------
# config
# ---------------------------------------------------------------------------

def settings_of(cfg):
    """config'den uçan pano ayarları."""
    mode = str(cfg.get("clipboard") or "off").strip().lower()
    folder = cfg.get("shared_folder") if cfg.get("shared_folder_enabled") is not False else None
    folder = folder.strip().strip('"').strip() if isinstance(folder, str) else ""
    send = str(cfg.get("clipboard_send") or DEFAULT_SEND).strip().lower()
    return {"mode": mode, "folder": folder, "send": send,
            "send_keys": cfg.get("clipboard_send_keys", list(DEFAULT_SEND_KEYS)),
            "paste_keys": cfg.get("clipboard_paste_keys", list(DEFAULT_PASTE_KEYS)),
            "max_chars": cfg.get("clipboard_max_chars", DEFAULT_MAX_CHARS),
            "max_age": cfg.get("clipboard_max_age", DEFAULT_MAX_AGE),
            "history": cfg.get("clipboard_history", DEFAULT_HISTORY),
            "encrypt": cfg.get("clipboard_encrypt", False)}


def _int_in(v, lo, hi):
    return not isinstance(v, bool) and isinstance(v, int) and lo <= v <= hi


def check_config(cfg):
    """Geçersiz ayarda ValueError (kovmate check, uygulama önizlemesi, servis)."""
    s = settings_of(cfg)
    if s["mode"] not in MODES:
        raise ValueError(T('clipboard = {0!r} geçersiz; "off", "both", "send" ya da "receive" olmalı').format(cfg.get("clipboard")))
    if s["send"] not in SENDS:
        raise ValueError(T('clipboard_send = {0!r} geçersiz; "key" ya da "auto" olmalı').format(cfg.get("clipboard_send")))
    f = cfg.get("shared_folder")
    if f is not None and (not isinstance(f, str) or len(f) > 1000 or re.search(r"[\x00-\x1f]", f)):
        raise ValueError(T("shared_folder = {0!r} geçersiz; klasör yolu olmalı").format(f))
    on = cfg.get("shared_folder_enabled")
    if on is not None and not isinstance(on, bool):
        raise ValueError(T("shared_folder_enabled = {0!r} geçersiz; true veya false olmalı").format(on))
    if not _int_in(s["max_chars"], 1, MAX_MAX_CHARS):
        raise ValueError(T("clipboard_max_chars = {0!r} geçersiz; 1 ile {1} arası olmalı").format(s["max_chars"], MAX_MAX_CHARS))
    if not _int_in(s["max_age"], 1, MAX_MAX_AGE):
        raise ValueError(T("clipboard_max_age = {0!r} geçersiz; dakika olarak 1 ile {1} arası olmalı").format(s["max_age"], MAX_MAX_AGE))
    if not _int_in(s["history"], 1, MAX_HISTORY):
        raise ValueError(T("clipboard_history = {0!r} geçersiz; 1 ile {1} arası olmalı").format(s["history"], MAX_HISTORY))
    if not isinstance(s["encrypt"], bool):
        raise ValueError(T("clipboard_encrypt = {0!r} geçersiz; true veya false olmalı").format(s["encrypt"]))
    return s


def config_notes(cfg):
    """kovmate check için uyarılar (hata değil)."""
    s = settings_of(cfg)
    out = []
    if s["mode"] != "off" and cfg.get("shared_folder_enabled") is False:
        out.append(T("Uçan pano açık ama ortak klasör bu bilgisayarda kapalı; pano taşınmaz."))
    elif s["mode"] != "off" and not s["folder"]:
        out.append(T("Uçan pano açık ama ortak klasör (shared_folder) yazılmamış; pano taşınmaz."))
    if s["mode"] != "off" and s["encrypt"] and not crypto_available():
        out.append(T("Uçan pano şifrelemesi için cryptography paketi gerekli; kurulu değil, pano taşınmaz."))
    return out


# ---------------------------------------------------------------------------
# şifreleme (isteğe bağlı)
# ---------------------------------------------------------------------------

def crypto_available():
    try:
        import cryptography.fernet  # noqa: F401
        return True
    except Exception:
        return False


def key_from_password(password):
    """Paroladan anahtar (Fernet biçiminde). Her bilgisayarda aynı parola aynı anahtarı verir."""
    password = str(password or "")
    if len(password) < 6:
        raise ClipError(T("Parola en az 6 karakter olmalı."))
    raw = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), KEY_SALT, KEY_ROUNDS, 32)
    return base64.urlsafe_b64encode(raw).decode("ascii")


def key_check(key):
    """Anahtarın kısa parmak izi: iki bilgisayarda aynı parolanın girildiği karşılaştırılabilir."""
    return hashlib.sha256(("check:" + key).encode("ascii")).hexdigest()[:6] if key else None


def _fernet(key):
    try:
        from cryptography.fernet import Fernet
    except Exception:
        raise ClipError(T("Şifreleme için cryptography paketi gerekli (pip install cryptography)."))
    return Fernet(key.encode("ascii"))



def seal(text, key=None):
    """Kayda konacak metin alanları."""
    if key:
        return {"enc": _fernet(key).encrypt(text.encode("utf-8")).decode("ascii")}
    return {"text": text}


def unseal(rec, key=None):
    if isinstance(rec.get("text"), str):
        return rec["text"]
    if isinstance(rec.get("enc"), str):
        if not key:
            raise ClipError(T("Pano şifreli geldi ama bu bilgisayarda parola girilmemiş."))
        try:
            return _fernet(key).decrypt(rec["enc"].encode("ascii")).decode("utf-8")
        except ClipError:
            raise
        except Exception:
            raise ClipError(T("Pano çözülemedi: bilgisayarlarda girilen parolalar farklı."))
    raise ClipError(T("Pano dosyası bozuk."))


# ---------------------------------------------------------------------------
# ortak klasör
# ---------------------------------------------------------------------------

def file_stem(name):
    n = re.sub(r"[^A-Za-z0-9._-]+", "_", str(name or "")).strip("._-")
    return n[:60] or "computer"


def resolve_folder(folder):
    """Yazılan yolun bu bilgisayardaki klasörü (smb:// ve \\\\sunucu\\pay güncellemedeki gibi çevrilir; Linux'ta
    paylaşım gerekirse Dosyalar'daki gibi bağlanır). Ağ yavaşsa uzun sürebilir: yalnız iş parçacığında çağrılır."""
    if not folder:
        raise ClipError(T("Ortak klasör yazılmamış."))
    try:
        import kovmate_update
        return kovmate_update.folder_path(folder)
    except ImportError:  # pragma: no cover
        return os.path.expanduser(folder)
    except Exception as e:  # kovmate_update.UpdateError
        raise ClipError(str(e))




def _valid_record(r):
    if not isinstance(r, dict) or r.get("kind") not in ("copy", "recv") or not isinstance(r.get("id"), str):
        return False
    if not isinstance(r.get("time"), (int, float)) or isinstance(r.get("time"), bool):
        return False
    return r["kind"] == "copy" or isinstance(r.get("at"), (int, float))


def parse_file(blob):
    try:
        d = json.loads(blob.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise ClipError(T("Pano dosyası bozuk."))
    if not isinstance(d, dict) or not isinstance(d.get("records"), list):
        raise ClipError(T("Pano dosyası bozuk."))
    if d.get("v") != FORMAT:
        raise ClipError(T("Pano dosyası başka bir kovmate sürümüyle yazılmış (biçim {0}).").format(d.get("v")))
    d["records"] = [r for r in d["records"] if _valid_record(r)]
    c = d.get("cleared")
    d["cleared"] = c if isinstance(c, (int, float)) and not isinstance(c, bool) else None
    x = d.get("deleted")
    d["deleted"] = [i for i in x if isinstance(i, str)] if isinstance(x, list) else []
    return d


def deleted_ids(files):
    return {i for f in files for i in f.get("deleted") or []}


def rec_time(r):
    return r["at"] if r["kind"] == "recv" else r["time"]


# Linux'ta Dosyalar üzerinden bağlanan ağ paylaşımında (gvfs) her dosyayı açmak on kadar ağ gidiş-dönüşüdür; dosyanın
# bilgisini sormak bir. Değişmemiş dosya yeniden okunmaz, klasör listesi de her seferinde alınmaz.
NAMES_S = SCAN_S                # klasöre yeni bir bilgisayarın dosyası gelmiş mi
_FILES = {}                     # yol -> ((değişme zamanı, boy), içerik)
_NAMES = {}                     # klasör -> (zaman, dosya adları)


class Store:
    """<klasör>/kovmate-clip/ içindeki geçmiş dosyaları; bu bilgisayar yalnız kendi dosyasına yazar."""

    def __init__(self, folder, me):
        self.dir = os.path.join(folder, SUBDIR)
        self.me_name = str(me or "")
        self.me = file_stem(me)

    def path(self, name=None):
        return os.path.join(self.dir, (file_stem(name) if name else self.me) + EXT)

    def write(self, records, cleared=None, now=None, deleted=()):
        d = {"v": FORMAT, "computer": self.me_name, "updated": round(now if now is not None else time.time(), 3),
             "cleared": cleared, "deleted": list(deleted)[-MAX_DELETED:], "records": records}
        blob = json.dumps(d, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        try:
            tmp = os.path.join(self.dir, ".%s.%s.tmp" % (self.me, secrets.token_hex(4)))
            try:
                f = open(tmp, "wb")
            except FileNotFoundError:           # ilk yazış: klasör henüz yok
                os.makedirs(self.dir, exist_ok=True)
                f = open(tmp, "wb")
            with f:
                f.write(blob)
            os.replace(tmp, self.path())
        except OSError as e:
            raise ClipError(T("Ortak klasöre yazılamadı: {0}").format(e))
        try:
            st = os.stat(self.path())
            if st.st_size == len(blob):
                _FILES[self.path()] = ((st.st_mtime_ns, st.st_size), parse_file(blob))
        except OSError:
            pass

    def _read(self, p):
        """Dosyanın içeriği; son okuyuştan beri değişmediyse bellekten. Dönen sözlük değiştirilmez."""
        st = os.stat(p)
        sig = (st.st_mtime_ns, st.st_size)
        c = _FILES.get(p)
        if c is not None and c[0] == sig:
            return c[1]
        with open(p, "rb") as f:
            d = parse_file(f.read(MAX_FILE))
        # zamanı saniyelik veren paylaşımda aynı saniyedeki ikinci yazış fark edilmeyebilir: yeni dosya saklanmaz
        if st.st_mtime_ns % 10 ** 9 or time.time() - st.st_mtime > 4:
            _FILES[p] = (sig, d)
        return d

    def own(self):
        """Kendi dosyası (yoksa boş)."""
        try:
            return self._read(self.path())
        except FileNotFoundError:
            return {"records": [], "cleared": None}
        except OSError as e:
            raise ClipError(T("Ortak klasör okunamadı: {0}").format(e))
        except ClipError as e:
            LOG.warning(T("Uçan pano: kendi geçmiş dosyası okunamadı, yeniden yazılacak (%s)"), e)
            return {"records": [], "cleared": None}

    def others(self, listed=False):
        """Başka bilgisayarların dosyaları: [sözlük]; okunamayanlar atlanır. listed: az önce alınmış klasör listesi
        yeter (kısayolla kopyalama/yapıştırma; klavye/fare gelince liste zaten yenilenir)."""
        at, names = _NAMES.get(self.dir, (None, ()))
        if not listed or at is None or not 0 <= time.monotonic() - at < NAMES_S or not any(self._other(n) for n in names):
            try:
                names = os.listdir(self.dir)
            except FileNotFoundError:
                return []
            except OSError as e:
                raise ClipError(T("Ortak klasör okunamadı: {0}").format(e))
            _NAMES[self.dir] = (time.monotonic(), names)
        out = []
        for n in sorted(names):
            if not self._other(n):
                continue
            try:
                d = self._read(os.path.join(self.dir, n))
            except (OSError, ClipError) as e:
                LOG.debug(T("Pano dosyası %s: %s"), n, e)
                continue
            out.append(dict(d, computer=d.get("computer", n[:-len(EXT)])))
        return out

    def _other(self, name):
        return name.endswith(EXT) and not name.startswith(".") and name != self.me + EXT

    def test(self):
        """Klasörü dene: yaz, oku, sil."""
        base = os.path.dirname(self.dir)
        if not os.path.isdir(base):
            raise ClipError(T("Ortak klasör bulunamadı: {0}").format(base))
        p = os.path.join(self.dir, ".test-%s-%s" % (self.me, secrets.token_hex(4)))
        data = secrets.token_bytes(16)
        try:
            os.makedirs(self.dir, exist_ok=True)
            with open(p, "wb") as f:
                f.write(data)
            with open(p, "rb") as f:
                ok = f.read() == data
            os.remove(p)
            names = os.listdir(self.dir)
        except OSError as e:
            raise ClipError(T("Ortak klasöre yazılamadı: {0}").format(e))
        if not ok:
            raise ClipError(T("Ortak klasöre yazılan geri okunamadı."))
        others = [n[:-len(EXT)] for n in names if self._other(n)]
        return {"ok": True, "folder": self.dir, "others": others}


# ---------------------------------------------------------------------------
# işletim sisteminin panosu
# ---------------------------------------------------------------------------

class SystemClipboard:
    """serial(): pano her değiştiğinde artan sayı (ya da değişen değer); text(): (metin ya da None, gizli mi);
    set_text(metin)."""
    name = "?"

    def serial(self):
        raise NotImplementedError

    def text(self):
        raise NotImplementedError

    def set_text(self, text):
        raise NotImplementedError

    def copy_selection(self):
        """Gönderme kısayolu: seçili metni panoya al. Dönüş: pano değişti mi."""
        return False

    def paste_text(self, text, restore_s=0.4):
        """Yapıştırma kısayolu: metni yerel panoyu bozmadan yapıştır. Dönüş: yapıştırma tuşu gönderildi mi."""
        raise ClipError(T("Kısayolla yapıştırma bu masaüstünde yok."))


class WindowsClipboard(SystemClipboard):
    name = "windows"
    CF_UNICODETEXT = 13
    GMEM_MOVEABLE = 0x0002

    def __init__(self):
        import ctypes
        from ctypes import wintypes
        self.c = ctypes
        u = self.u = ctypes.WinDLL("user32", use_last_error=True)
        k = self.k = ctypes.WinDLL("kernel32", use_last_error=True)
        u.GetClipboardSequenceNumber.restype = wintypes.DWORD
        u.OpenClipboard.argtypes = [wintypes.HWND]
        u.OpenClipboard.restype = wintypes.BOOL
        u.CloseClipboard.restype = wintypes.BOOL
        u.EmptyClipboard.restype = wintypes.BOOL
        u.GetClipboardData.argtypes = [wintypes.UINT]
        u.GetClipboardData.restype = wintypes.HANDLE
        u.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
        u.SetClipboardData.restype = wintypes.HANDLE
        u.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
        u.IsClipboardFormatAvailable.restype = wintypes.BOOL
        u.RegisterClipboardFormatW.argtypes = [wintypes.LPCWSTR]
        u.RegisterClipboardFormatW.restype = wintypes.UINT
        k.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
        k.GlobalAlloc.restype = wintypes.HGLOBAL
        k.GlobalLock.argtypes = [wintypes.HGLOBAL]
        k.GlobalLock.restype = wintypes.LPVOID
        k.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
        k.GlobalFree.argtypes = [wintypes.HGLOBAL]
        # parola yöneticilerinin "bu kopyayı izleme / geçmişe alma" işaretleri
        self.secret_formats = [u.RegisterClipboardFormatW(n) for n in
                               ("ExcludeClipboardContentFromMonitorProcessing", "Clipboard Viewer Ignore")]

    def serial(self):
        return int(self.u.GetClipboardSequenceNumber())

    def _open(self):
        for _ in range(10):          # başka bir program o an açık tutuyor olabilir
            if self.u.OpenClipboard(None):
                return True
            time.sleep(0.05)
        return False

    def text(self):
        if not self._open():
            raise ClipError(T("Pano açılamadı (başka bir program kullanıyor)."))
        try:
            secret = any(f and self.u.IsClipboardFormatAvailable(f) for f in self.secret_formats)
            if not self.u.IsClipboardFormatAvailable(self.CF_UNICODETEXT):
                return None, secret
            h = self.u.GetClipboardData(self.CF_UNICODETEXT)
            if not h:
                return None, secret
            p = self.k.GlobalLock(h)
            if not p:
                return None, secret
            try:
                return self.c.wstring_at(p), secret
            finally:
                self.k.GlobalUnlock(h)
        finally:
            self.u.CloseClipboard()

    def set_text(self, text):
        data = (text or "").replace("\r\n", "\n").replace("\n", "\r\n")
        buf = self.c.create_unicode_buffer(data)
        size = self.c.sizeof(buf)
        h = self.k.GlobalAlloc(self.GMEM_MOVEABLE, size)
        if not h:
            raise ClipError(T("Panoya yazılamadı."))
        p = self.k.GlobalLock(h)
        self.c.memmove(p, buf, size)
        self.k.GlobalUnlock(h)
        if not self._open():
            self.k.GlobalFree(h)
            raise ClipError(T("Pano açılamadı (başka bir program kullanıyor)."))
        try:
            self.u.EmptyClipboard()
            if not self.u.SetClipboardData(self.CF_UNICODETEXT, h):
                self.k.GlobalFree(h)
                raise ClipError(T("Panoya yazılamadı."))
        finally:
            self.u.CloseClipboard()


    VK_MODS = (0x10, 0x11, 0x12, 0x5B, 0x5C)      # Shift, Ctrl, Alt, sol/sağ Windows
    VK_SHIFT, VK_CONTROL, VK_INSERT = 0x10, 0x11, 0x2D
    KEYEVENTF_EXTENDEDKEY, KEYEVENTF_KEYUP = 0x0001, 0x0002
    # pano verisi HGLOBAL olmayan (GDI tutamacı) ya da Windows'un kendisinin ürettiği biçimler saklanmaz
    NO_SAVE = {2, 3, 9, 14, 0x80, 0x81, 0x82, 0x83, 0x8E}
    MAX_SAVE = 64 * 1024 * 1024

    def _wait_mods(self):
        """Kısayol tuşları bırakılsın (en çok 1 sn); hâlâ basılıysa False."""
        u = self.u
        u.GetAsyncKeyState.argtypes = [self.c.c_int]
        u.GetAsyncKeyState.restype = self.c.c_short
        end = time.monotonic() + 1.0
        while time.monotonic() < end and any(u.GetAsyncKeyState(v) & 0x8000 for v in self.VK_MODS):
            time.sleep(0.02)
        return not any(u.GetAsyncKeyState(v) & 0x8000 for v in self.VK_MODS)

    def _send(self, mod):
        """mod + Insert gönderir (Ctrl+Insert kopyalar, Shift+Insert yapıştırır; terminallerde de)."""
        c = self.c
        from ctypes import wintypes

        class KEYBDINPUT(c.Structure):
            _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                        ("time", wintypes.DWORD), ("dwExtraInfo", c.c_size_t)]

        class MOUSEINPUT(c.Structure):
            _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                        ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", c.c_size_t)]

        class _U(c.Union):
            _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT)]

        class INPUT(c.Structure):
            _fields_ = [("type", wintypes.DWORD), ("u", _U)]

        def key(vk, up, ext=False):
            i = INPUT(type=1)
            i.u.ki = KEYBDINPUT(vk, 0, (self.KEYEVENTF_KEYUP if up else 0) | (self.KEYEVENTF_EXTENDEDKEY if ext else 0), 0, 0)
            return i

        seq = (INPUT * 4)(key(mod, False), key(self.VK_INSERT, False, True), key(self.VK_INSERT, True, True), key(mod, True))
        self.u.SendInput.argtypes = [wintypes.UINT, c.c_void_p, c.c_int]
        self.u.SendInput.restype = wintypes.UINT
        return self.u.SendInput(4, c.byref(seq), c.sizeof(INPUT)) == 4

    def copy_selection(self, timeout=0.6):
        """Kısayol bırakılınca Ctrl+Insert gönderir (Ctrl+C terminalde çalışan programı keser).
        Yönetici olarak çalışan pencereler yönetici olmayan servisin tuşlarını almaz."""
        if not self._wait_mods():
            return False            # tuşlar hâlâ basılı: Ctrl+Alt+Shift+Insert başka bir şey yapabilir
        before = self.serial()
        if not self._send(self.VK_CONTROL):
            return False
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if self.serial() != before:
                time.sleep(0.05)    # program panoya yazmayı bitirsin
                return True
            time.sleep(0.03)
        return False

    def _save_all(self):
        """Panonun bütün biçimleri (görsel, dosya listesi dahil): [(biçim, bayt)]."""
        self.u.EnumClipboardFormats.argtypes = [self.c.c_uint]
        self.u.EnumClipboardFormats.restype = self.c.c_uint
        self.k.GlobalSize.argtypes = [self.c.c_void_p]
        self.k.GlobalSize.restype = self.c.c_size_t
        out, total, fmt = [], 0, 0
        if not self._open():
            raise ClipError(T("Pano açılamadı (başka bir program kullanıyor)."))
        try:
            while True:
                fmt = self.u.EnumClipboardFormats(fmt)
                if not fmt:
                    break
                if fmt in self.NO_SAVE or 0x200 <= fmt <= 0x3FF or fmt in self.secret_formats:
                    continue
                h = self.u.GetClipboardData(fmt)
                if not h:
                    continue
                n = self.k.GlobalSize(h)
                p = self.k.GlobalLock(h)
                if not p:
                    continue
                try:
                    if total + n > self.MAX_SAVE:
                        continue
                    out.append((fmt, self.c.string_at(p, n)))
                    total += n
                finally:
                    self.k.GlobalUnlock(h)
        finally:
            self.u.CloseClipboard()
        return out

    def _put_all(self, items, hidden=True):
        """Biçimleri panoya yazar; hidden: Win+V geçmişine ve pano izleyicilerine girmesin."""
        if not self._open():
            raise ClipError(T("Pano açılamadı (başka bir program kullanıyor)."))
        try:
            self.u.EmptyClipboard()
            extra = []
            if hidden:
                f = self.u.RegisterClipboardFormatW("CanIncludeInClipboardHistory")
                extra = [(f, b"\0\0\0\0")] + [(x, b"\0\0\0\0") for x in self.secret_formats[:1]]
            for fmt, data in list(items) + extra:
                h = self.k.GlobalAlloc(self.GMEM_MOVEABLE, max(len(data), 1))
                if not h:
                    continue
                p = self.k.GlobalLock(h)
                self.c.memmove(p, data, len(data))
                self.k.GlobalUnlock(h)
                if not self.u.SetClipboardData(fmt, h):
                    self.k.GlobalFree(h)
        finally:
            self.u.CloseClipboard()

    def paste_text(self, text, restore_s=0.4):
        """Kısayol bırakılınca: eski pano saklanır, metin geçici olarak konur, Shift+Insert, eski pano geri."""
        if not self._wait_mods():
            return False
        saved = self._save_all()
        data = (text or "").replace("\r\n", "\n").replace("\n", "\r\n").encode("utf-16-le") + b"\0\0"
        self._put_all([(self.CF_UNICODETEXT, data)])
        try:
            ok = self._send(self.VK_SHIFT)
            time.sleep(restore_s)
        finally:
            self._put_all(saved)
        return ok


class GnomeClipboard(SystemClipboard):
    """GNOME Shell: kovmate eklentisi üzerinden (Wayland arka plandaki programa panoyu açmaz)."""
    name = "gnome"
    BUS, PATH, IFACE = "org.gnome.Shell", "/io/github/kovmate/Pointer", "io.github.kovmate.Pointer"

    def __init__(self):
        from gi.repository import Gio, GLib
        self.Gio, self.GLib = Gio, GLib
        self.conn = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        try:
            self.serial()
        except GLib.Error as e:
            raise self._ext_error(e, "GetClipboardSerial")

    def _ext_error(self, e, method):
        """Yüklü eklentide yöntem yoksa "eski sürüm", eklenti kapalı ya da yenileniyorsa "ulaşılamadı"."""
        try:
            xml = self.conn.call_sync(self.BUS, self.PATH, "org.freedesktop.DBus.Introspectable", "Introspect", None,
                                      self.GLib.VariantType("(s)"), self.Gio.DBusCallFlags.NONE, 1000, None).unpack()[0]
        except self.GLib.Error:
            xml = ""
        if '"%s"' % self.IFACE in xml and '"%s"' % method not in xml:
            return ClipError(T("GNOME eklentisi eski sürüm; uçan pano için oturumu kapatıp açın."))
        return ClipError(T("GNOME eklentisine ulaşılamadı: {0}").format(e))

    def _call(self, method, sig, params=None, timeout=1000):
        r = self.conn.call_sync(self.BUS, self.PATH, self.IFACE, method, params,
                                self.GLib.VariantType(sig) if sig else None,
                                self.Gio.DBusCallFlags.NONE, timeout, None)
        return r.unpack() if r is not None else ()

    def serial(self):
        return int(self._call("GetClipboardSerial", "(u)")[0])

    def text(self):
        t, secret = self._call("GetClipboard", "(sb)")
        return (t if t else None), bool(secret)

    def set_text(self, text):
        self._call("SetClipboard", None, self.GLib.Variant("(s)", (text,)))

    def paste_text(self, text, restore_s=0.4):
        try:
            return bool(self._call("PasteText", "(b)", self.GLib.Variant("(su)", (text, int(restore_s * 1000))),
                                   timeout=3000)[0])
        except self.GLib.Error as e:
            raise self._ext_error(e, "PasteText")

    def copy_selection(self):
        """Seçili metin (primary selection) panoya konur; GNOME'da tuş taklidi gerekmez."""
        try:
            return bool(self._call("CopySelection", "(b)")[0])
        except self.GLib.Error as e:
            LOG.debug(T("Seçili metin alınamadı: %s"), e)
            return False


class CommandClipboard(SystemClipboard):
    """GNOME dışı Linux: wl-paste/wl-copy (Wayland) ya da xclip/xsel (X11). Değişiklik metnin özetiyle anlaşılır."""

    def __init__(self):
        wl = bool(os.environ.get("WAYLAND_DISPLAY"))
        if wl and shutil.which("wl-paste") and shutil.which("wl-copy"):
            self.name, self.get = "wl-clipboard", ["wl-paste", "--no-newline", "--type", "text"]
            self.put = ["wl-copy", "--type", "text/plain;charset=utf-8"]
        elif os.environ.get("DISPLAY") and shutil.which("xclip"):
            self.name, self.get = "xclip", ["xclip", "-selection", "clipboard", "-o"]
            self.put = ["xclip", "-selection", "clipboard", "-i"]
        elif os.environ.get("DISPLAY") and shutil.which("xsel"):
            self.name, self.get = "xsel", ["xsel", "--clipboard", "--output"]
            self.put = ["xsel", "--clipboard", "--input"]
        else:
            raise ClipError(T("Panoya erişilemiyor: wl-clipboard ya da xclip kurulu değil."))
        self._last = None
        # copy_selection yok: seçimin yeni olduğu bilinemez, "son 30 sn'de kopyalanan" kuralı geçerli

    def _read(self):
        try:
            r = subprocess.run(self.get, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=2)
        except (OSError, subprocess.SubprocessError):
            return None
        return r.stdout.decode("utf-8", "replace") if r.returncode == 0 else None

    def serial(self):
        t = self._read()
        self._last = t
        return hashlib.sha256((t or "").encode("utf-8")).hexdigest()

    def text(self):
        t = self._last if self._last is not None else self._read()
        self._last = None
        return (t if t else None), False

    def set_text(self, text):
        try:
            subprocess.run(self.put, input=text.encode("utf-8"), stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=3)
        except (OSError, subprocess.SubprocessError) as e:
            raise ClipError(T("Panoya yazılamadı: {0}").format(e))


def system_clipboard():
    """Bu bilgisayarın panosu; erişilemezse ClipError."""
    if IS_WINDOWS:
        return WindowsClipboard()
    errors = []
    if "GNOME" in (os.environ.get("XDG_CURRENT_DESKTOP") or "").upper() or os.environ.get("GNOME_SETUP_DISPLAY"):
        try:
            return GnomeClipboard()
        except ImportError:
            pass
        except ClipError as e:
            errors.append(e)
    try:
        return CommandClipboard()
    except ClipError as e:
        raise errors[0] if errors else e




# ---------------------------------------------------------------------------
# geçmiş kayıtları
# ---------------------------------------------------------------------------

def _digest(text):
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def prune(records, s, cleared=None, others=(), deleted=()):
    """Temizlenen ve sınırı aşan kayıtları atar (dosyadan da silinir). Sınır bütün bilgisayarlardaki kopyaların
    toplamı: en yeni clipboard_history kopyanın dışında kalan kendi kopyaları ve onlara ait alma kayıtları gider."""
    lo = cleared or 0
    for o in others:
        lo = max(lo, o.get("cleared") or 0)
    gone = deleted_ids(others) | set(deleted)
    keep = sorted((r for r in records if rec_time(r) > lo and r["id"] not in gone), key=rec_time)
    copies = [r for r in keep if r["kind"] == "copy"]
    for o in others:
        copies += [r for r in o.get("records") or [] if r["kind"] == "copy" and r["time"] > lo and r["id"] not in gone]
    newest = {r["id"] for r in sorted(copies, key=lambda r: r["time"], reverse=True)[:s["history"]]}
    keep = [r for r in keep if r["id"] in newest]
    return keep


def merged_history(own, others, s, key=None):
    """Uygulamadaki tek liste: kopyalar en yeniden eskiye, her birinde hangi bilgisayarın ne zaman aldığı."""
    files = [own] + list(others)
    lo = max([f.get("cleared") or 0 for f in files] or [0])
    gone = deleted_ids(files)
    copies, recvs = {}, {}
    for f in files:
        for r in f.get("records") or []:
            if rec_time(r) <= lo or r["id"] in gone:
                continue
            if r["kind"] == "copy":
                copies.setdefault(r["id"], r)
            else:
                recvs.setdefault(r["id"], []).append({"by": r.get("by"), "at": r["at"], "pasted": bool(r.get("pasted"))})
    out = []
    for r in sorted(copies.values(), key=lambda r: r["time"], reverse=True)[:s["history"]]:
        item = {"id": r["id"], "from": r.get("from"), "time": r["time"], "len": r.get("len"),
                "encrypted": "enc" in r, "manual": bool(r.get("manual")), "received": sorted(recvs.get(r["id"], []), key=lambda x: x["at"])}
        try:
            item["text"] = unseal(r, key)
        except ClipError as e:
            item["text"], item["error"] = None, str(e)
        out.append(item)
    return out


# ---------------------------------------------------------------------------
# uçan pano (servis)
# ---------------------------------------------------------------------------

class FlyingClipboard:
    """Servisin uçan panosu. tick() iş parçacığında yarım saniyede bir çağrılır; arrived() klavye/fare bu
    bilgisayara gelince (servisin ana döngüsünden; beklemez). Kendi dosyası her değişiklikte yeniden okunur:
    uygulama da aynı dosyaya (Geçmişi temizle) yazabilir."""

    def __init__(self, cfg, me, clipboard=None, key=None, state_path=None, clock=time.time, folder_path=None,
                 key_fn=None):
        self.s = settings_of(cfg)
        self.me = me
        self.cb = clipboard
        self.key = key if self.s["encrypt"] else None
        self._key_fn = key_fn       # parola uygulamadan değişince servis yeniden başlamadan alır
        self.state_path = state_path
        self.clock = clock
        self._folder_path = folder_path         # testler: yol çözümü yerine
        self.store = None
        self.state = self._load_state()
        self._serial = None
        self._pending = None        # (zaman, metin): yazılmayı bekleyen kopya
        self._local_at = 0.0        # bu bilgisayarda en son ne zaman kopyalandı
        self._applied = None        # en son panoya konan metnin özeti (geri yankı olmasın)
        self._skipped = set(self.state.get("skipped_ids") or [])
        self._arrive = threading.Event()
        self._send_now = threading.Event()
        self._paste_now = threading.Event()
        self._stop = threading.Event()
        self._wake = threading.Event()      # kısayol ya da gelen klavye/fare: sıradaki turu beklemeden
        self._warm = threading.Event()      # klavye/fare geldi: yapıştırılacak metin önceden okunsun
        self._key_at = 0.0
        self._thread = None
        self._next_store_try = 0.0
        self._next_scan = 0.0
        self._offset = 0.0          # ortak klasörün saati - bu bilgisayarın saati
        self._offset_at = None

    # --- ayarlar ---
    @property
    def sends(self):
        return self.s["mode"] in ("both", "send")

    @property
    def receives(self):
        return self.s["mode"] in ("both", "receive")

    @property
    def enabled(self):
        return self.s["mode"] != "off" and bool(self.s["folder"])

    # --- durum dosyası (uygulama gösterir; metin yazılmaz) ---
    def _load_state(self):
        if not self.state_path:
            return {}
        try:
            with open(self.state_path, encoding="utf-8") as f:
                d = json.load(f)
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save_state(self, **kw):
        self.state.update(kw)
        self.state["skipped_ids"] = sorted(self._skipped)[-50:]
        if not self.state_path:
            return
        try:
            os.makedirs(os.path.dirname(self.state_path), exist_ok=True)
            tmp = self.state_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.state, f, ensure_ascii=False)
            os.replace(tmp, self.state_path)
        except OSError:
            pass

    def _error(self, msg):
        if self.state.get("error") != msg:
            LOG.warning(T("Uçan pano: %s"), msg)
        self._save_state(error=msg, error_time=round(self.clock()))

    def _ok(self):
        if self.state.get("error"):
            LOG.info(T("Uçan pano: ortak klasör yeniden kullanılabiliyor"))
            self._save_state(error=None, error_time=None)

    def _get_store(self):
        if self.store is not None:
            return self.store
        now = self.clock()
        if now < self._next_store_try:
            raise ClipError(self.state.get("error") or T("Ortak klasöre ulaşılamadı."))
        try:
            folder = self._folder_path or resolve_folder(self.s["folder"])
            if not os.path.isdir(folder):
                raise ClipError(T("Ortak klasör bulunamadı: {0}").format(folder))
        except ClipError:
            self._next_store_try = now + 30.0       # ağ paylaşımı yokken her yarım saniyede denenmesin
            raise
        self.store = Store(folder, self.me)
        self.measure_offset()
        return self.store

    OFFSET_EVERY_S = 600.0

    def measure_offset(self):
        """İki bilgisayarın saati farklı olabilir: kayıt zamanları ortak klasörün (dosya sunucusunun) saatiyle
        yazılır. Fark, küçük bir deneme dosyasının değişme zamanından ölçülür; ölçülemezse 0."""
        st = self.store
        p = os.path.join(st.dir, ".clock-%s" % st.me)
        try:
            os.makedirs(st.dir, exist_ok=True)
            t0 = self.clock()
            with open(p, "wb") as f:
                f.write(b"x")
            t1 = self.clock()
            m = os.stat(p).st_mtime
            os.remove(p)
            off = m - (t0 + t1) / 2
            self._offset = off if abs(off) > 2.0 else 0.0     # dosya zamanının çözünürlüğü kadar fark yok sayılır
            if self._offset:
                LOG.debug(T("Uçan pano: ortak klasörün saati %.1f sn farklı"), self._offset)
        except OSError:
            pass
        self._offset_at = self.clock()

    def snow(self, t=None):
        """Ortak klasörün saatiyle şimdi (ya da t)."""
        return (self.clock() if t is None else t) + self._offset

    def _update_own(self, change):
        """Kendi dosyasını oku, değiştir, buda, yaz. change(kayıtlar) -> kayıtlar."""
        st = self._get_store()
        others = st.others(listed=True)
        d = st.own()
        cl = max([o.get("cleared") or 0 for o in others] + [d.get("cleared") or 0]) or None
        gone = d.get("deleted") or []
        recs = prune(change(list(d["records"])), self.s, cl, others, gone)
        st.write(recs, cl, self.snow(), gone)
        return recs

    # --- kopyalayınca ---
    def poll_clipboard(self):
        """Pano değiştiyse metni okur, gönderilecekse bekletir. Dönüş: yazılmayı bekleyen var mı."""
        if self.cb is None:
            return False
        try:
            ser = self.cb.serial()
        except Exception as e:
            LOG.debug(T("Pano okunamadı: %s"), e)
            return False
        if self._serial is None:
            self._serial = ser              # başlarken panoda olan gönderilmez
            return False
        if ser == self._serial:
            return self._pending is not None
        self._serial = ser
        now = self.clock()
        try:
            text, secret = self.cb.text()
        except Exception as e:
            LOG.debug(T("Pano okunamadı: %s"), e)
            text, secret = None, False
        if text and self._applied is not None and _digest(text) == self._applied:
            return self._pending is not None    # az önce bizim koyduğumuz metin
        self._applied = None
        # "en son kopyalanan kazanır": görsel, dosya, uzun ya da gizli kopya da bu bilgisayarın kopyalama
        # zamanıdır; gelen metin bundan eskiyse panoya alınmaz (içerik yazılmaz)
        self._local_at = now
        if not text:
            self._pending = None
            return False
        if not self.sends or self.s["send"] != "auto":
            return False
        if secret:
            LOG.info(T("Uçan pano: parola yöneticisinden kopyalanan metin gönderilmedi"))
            self._pending = None
            return False
        if len(text) > self.s["max_chars"]:
            LOG.info(T("Uçan pano: kopyalanan metin çok uzun (%d karakter, sınır %d), gönderilmedi"),
                     len(text), self.s["max_chars"])
            self._pending = None
            return False
        self._pending = (now, text)
        return True

    def hotkeys_registered(self, res):
        """Servis kısayolları kaydedince: {kısayol: True | False | None}; uygulama tutmayanı gösterir."""
        self._save_state(hotkeys=res)
        for k in altgr_chars(list(res)):
            LOG.warning(T("Uçan pano kısayolu %s: klavye düzeni %s'de AltGr+%s '%s' yazıyor; kısayol bu karakteri "
                          "engeller (Uçan pano sayfasından değiştirilebilir)"), k["keys"], k["layout"], k["key"], k["char"])

    def paste_key(self):
        """Yapıştırma kısayolu basıldı (servisin ana döngüsünden; beklemez)."""
        if self.enabled and self.receives:
            self._key_at = time.monotonic()
            self._paste_now.set()
            self._wake.set()

    def paste_remote(self):
        """Ortak alandaki en yeni metni yerel panoyu bozmadan yapıştırır; geçmişe "yapıştırıldı" yazılır."""
        t0 = time.monotonic()
        try:
            st = self._get_store()
            others = st.others(listed=True)
            own = st.own()
        except ClipError as e:
            self._error(str(e))
            return None
        read_ms = (time.monotonic() - t0) * 1000
        cleared = max([o.get("cleared") or 0 for o in others] + [own.get("cleared") or 0])
        gone = deleted_ids([own] + others)
        best = None
        for o in others:
            for r in o["records"]:
                if r["kind"] == "copy" and r["time"] > cleared and r["id"] not in gone and (best is None or r["time"] > best["time"]):
                    best = r
        if best is None:
            LOG.info(T("Uçan pano: ortak alanda yapıştırılacak metin yok"))
            self._save_state(note=T("Ortak alanda yapıştırılacak metin yok"), note_time=round(self.clock()))
            return None
        try:
            text = unseal(best, self.key)
            ok = self.cb.paste_text(text, PASTE_RESTORE_S) if self.cb is not None else False
        except ClipError as e:
            self._error(str(e))
            return None
        except Exception as e:
            self._error(T("Yapıştırılamadı: {0}").format(e))
            return None
        if not ok:
            LOG.info(T("Uçan pano: kısayol tuşları bırakılmadı; yapıştırılmadı"))
            return None
        try:
            self._serial = self.cb.serial()     # geçici metin ve eski pano kopyalama sayılmasın
        except Exception:
            pass
        now = self.snow()
        src = best.get("from") or "?"
        recv = {"kind": "recv", "id": best["id"], "from": src, "time": best["time"], "by": self.me,
                "at": round(now, 3), "len": len(text), "pasted": True}
        try:
            self._update_own(lambda recs: recs + [recv])
        except ClipError as e:
            self._error(str(e))
        LOG.info(T("Uçan pano: %s bilgisayarından %d karakter yapıştırıldı (ortak klasörü okuma %d ms)"), src, len(text), read_ms)
        self._save_state(received_time=round(now), received_len=len(text), received_from=src)
        return len(text)

    def send_key(self):
        """Gönderme kısayolu basıldı (servisin ana döngüsünden; beklemez)."""
        if self.enabled and self.sends:
            self._key_at = time.monotonic()
            self._send_now.set()
            self._wake.set()

    RECENT_COPY_S = 30.0

    def send_now(self):
        """Kopyala ve gönder (kullanıcı: "ctrl+c yerine dogrudan ctrl+shift+c ile kopyalansin ve gonderilsin"):
        seçili metin panoya alınır ve hemen yazılır; kayıt "kısayolla gönderildi" diye işaretlenir. Seçim alınamazsa
        yalnız son 30 sn'de kopyalanmış metin gider (eski pano içeriği yanlışlıkla gitmesin)."""
        if self.cb is None:
            return False
        try:
            copied = self.cb.copy_selection()
        except Exception as e:
            LOG.debug(T("Seçili metin alınamadı: %s"), e)
            copied = False
        if copied:
            self._local_at = self.clock()
            try:
                self._serial = self.cb.serial()
            except Exception:
                pass
        elif not self._local_at or self.clock() - self._local_at > self.RECENT_COPY_S:
            LOG.info(T("Uçan pano: seçili metin alınamadı ve son 30 sn'de kopyalanan bir şey yok; gönderilmedi"))
            self._save_state(note=T("Seçili metin alınamadı; gönderilmedi"), note_time=round(self.clock()))
            return False
        try:
            text, secret = self.cb.text()
        except Exception as e:
            self._error(T("Pano okunamadı: {0}").format(e))
            return False
        if not text:
            LOG.info(T("Uçan pano: panoda metin yok, gönderilmedi"))
            return False
        if secret:
            LOG.info(T("Uçan pano: parola yöneticisinden kopyalanan metin gönderilmedi"))
            return False
        if len(text) > self.s["max_chars"]:
            LOG.info(T("Uçan pano: kopyalanan metin çok uzun (%d karakter, sınır %d), gönderilmedi"),
                     len(text), self.s["max_chars"])
            return False
        self._pending = (self.clock(), text)
        return self.flush(force=True, manual=True)

    def flush(self, force=False, manual=False):
        """Bekleyen kopyayı (DEBOUNCE_S geçtiyse) kendi geçmiş dosyasına yazar."""
        if not self._pending:
            return False
        t, text = self._pending
        if not force and self.clock() - t < DEBOUNCE_S:
            return False
        self._pending = None
        try:
            if self.s["encrypt"] and not self.key:
                raise ClipError(T("Şifreleme açık ama bu bilgisayarda parola girilmemiş."))
            self._get_store()
            rec = {"kind": "copy", "id": secrets.token_hex(8), "from": self.me, "time": round(self.snow(t), 3),
                   "len": len(text)}
            if manual:
                rec["manual"] = True
            rec.update(seal(text, self.key))
            dg = _digest(text)

            def add(recs):
                # aynı metin yeniden kopyalandıysa eski satırı kaldır (geçmişte bir kez, en üstte)
                out = []
                for r in recs:
                    if r["kind"] == "copy":
                        try:
                            if _digest(unseal(r, self.key)) == dg:
                                continue
                        except ClipError:
                            pass
                    out.append(r)
                return out + [rec]
            self._update_own(add)
        except ClipError as e:
            self._error(str(e))
            return False
        self._ok()
        if manual and self._key_at:
            LOG.info(T("Uçan pano: %d karakter ortak klasöre yazıldı (kısayoldan sonra %d ms)"), len(text),
                     (time.monotonic() - self._key_at) * 1000)
        else:
            LOG.info(T("Uçan pano: %d karakter ortak klasöre yazıldı"), len(text))
        self._save_state(sent_time=round(t), sent_len=len(text))
        return True

    # --- temizleme ve süre ---
    def sync_cleared(self, others=None):
        """Diğer bilgisayarlardan biri geçmişi temizlediyse ya da liste dolduysa kendi dosyasından da siler."""
        try:
            st = self._get_store()
            if others is None:
                others = st.others()
            d = st.own()
        except ClipError as e:
            self._error(str(e))
            return False
        cl = max([o.get("cleared") or 0 for o in others] + [d.get("cleared") or 0]) or None
        gone = d.get("deleted") or []
        keep = prune(d["records"], self.s, cl, others, gone)
        if keep == d["records"] and cl == d.get("cleared"):
            return False
        try:
            st.write(keep, cl, self.snow(), gone)
        except ClipError as e:
            self._error(str(e))
            return False
        if len(keep) != len(d["records"]):
            LOG.info(T("Uçan pano: geçmişten %d kayıt silindi"), len(d["records"]) - len(keep))
        return True

    # --- klavye/fare gelince ---
    def pull(self):
        """Başka bilgisayarlardan gelen en yeni metni panoya koyar. Dönüş: konan metnin uzunluğu ya da None."""
        if not self.receives:
            return None
        try:
            st = self._get_store()
            others = st.others()
            own = st.own()
        except ClipError as e:
            self._error(str(e))
            return None
        self._ok()
        self.sync_cleared(others)
        now = self.snow()
        cleared = max([o.get("cleared") or 0 for o in others] + [own.get("cleared") or 0])
        gone = deleted_ids([own] + others)
        taken = {r["id"] for r in own["records"] if r["kind"] == "recv"} | self._skipped
        best = None
        for o in others:
            for r in o["records"]:
                if r["kind"] == "copy" and r["time"] > cleared and r["id"] not in gone and (best is None or r["time"] > best["time"]):
                    best = r
        if best is None or best["id"] in taken or now - best["time"] > self.s["max_age"] * 60:
            return None
        if not best.get("manual") and self._local_at and self.snow(self._local_at) > best["time"]:
            LOG.info(T("Uçan pano: bu bilgisayarda daha yeni bir kopya var; gelen metin panoya alınmadı"))
            self._skipped.add(best["id"])
            self._save_state()
            return None
        try:
            text = unseal(best, self.key)
        except ClipError as e:
            self._error(str(e))
            return None
        if len(text) > self.s["max_chars"]:
            LOG.info(T("Uçan pano: gelen metin sınırdan uzun (%d karakter), panoya alınmadı"), len(text))
            self._skipped.add(best["id"])
            self._save_state()
            return None
        if self.cb is None:
            return None
        try:
            self.cb.set_text(text)
        except Exception as e:
            self._error(T("Panoya yazılamadı: {0}").format(e))
            return None
        self._applied = _digest(text)
        try:
            self._serial = self.cb.serial()     # kendi koyduğumuz değişiklik kopyalama sayılmasın
        except Exception:
            pass
        src = best.get("from") or "?"
        recv = {"kind": "recv", "id": best["id"], "from": src, "time": best["time"], "by": self.me,
                "at": round(now, 3), "len": len(text)}
        try:
            self._update_own(lambda recs: recs + [recv])
        except ClipError as e:
            self._skipped.add(best["id"])       # yazılamasa da ikinci kez alınmasın
            self._error(str(e))
        LOG.info(T("Uçan pano: %s bilgisayarından %d karakter panoya alındı"), src, len(text))
        self._save_state(received_time=round(now), received_len=len(text), received_from=src)
        return len(text)

    # --- iş parçacığı ---
    def arrived(self):
        """Klavye ya da fare bu bilgisayara geldi: beklemeden döner, iş parçacığı bakar."""
        if self.enabled and self.receives:
            (self._arrive if self.s["send"] == "auto" else self._warm).set()    # "key": yerel panoya dokunulmaz
            self._wake.set()

    def tick(self):
        self.poll_clipboard()
        self.flush()
        if self._send_now.is_set():
            self._send_now.clear()
            self.send_now()
        if self._paste_now.is_set():
            self._paste_now.clear()
            self.paste_remote()
        if self._arrive.is_set():
            self._arrive.clear()
            self.flush(force=True)          # önce kendi bekleyen kopyası (sırası karışmasın)
            self.pull()
        elif self._warm.is_set():
            self._warm.clear()
            try:
                self._get_store().others()
            except ClipError as e:
                self._error(str(e))
        elif self.store is not None and self.clock() - (self._offset_at or 0) >= self.OFFSET_EVERY_S:
            self.measure_offset()
        elif self.clock() >= self._next_scan:
            self._next_scan = self.clock() + SCAN_S
            if self._key_fn is not None and self.s["encrypt"]:
                try:
                    self.key = self._key_fn()
                except Exception:
                    pass
            if self.store is not None or self.clock() >= self._next_store_try:
                self.sync_cleared()

    def _loop(self):
        while not self._stop.is_set():
            self._wake.clear()
            try:
                self.tick()
            except Exception:
                LOG.exception(T("Uçan pano beklenmedik bir hata verdi"))
            self._wake.wait(POLL_S)

    def start(self):
        if not self.enabled or self._thread is not None:
            return False
        LOG.info(T("Uçan pano açık (%s): %s%s"), {"both": T("gönder ve al"), "send": T("yalnız gönder"),
                                                  "receive": T("yalnız al")}[self.s["mode"]], self.s["folder"],
                 T(", şifreli") if self.s["encrypt"] else "")
        self._thread = threading.Thread(target=self._loop, name="flying-clipboard", daemon=True)
        self._thread.start()
        return True

    def stop(self):
        self._stop.set()
        self._wake.set()


# ---------------------------------------------------------------------------
# uygulama (kovmate_setup) için
# ---------------------------------------------------------------------------

def load_key(local):
    """settings.json'daki bu bilgisayarın anahtarı (local_settings sözlüğünden)."""
    k = (local or {}).get(SETTINGS_KEY)
    return k if isinstance(k, str) and len(k) == 44 else None


def status(cfg, local, state_path):
    """Durum (klasöre dokunmaz, metin içermez)."""
    s = settings_of(cfg)
    st = {}
    if state_path:
        try:
            with open(state_path, encoding="utf-8") as f:
                st = json.load(f)
        except (OSError, ValueError):
            st = {}
    key = load_key(local)
    return {"mode": s["mode"], "folder": s["folder"], "send": s["send"], "send_keys": s["send_keys"],
            "paste_keys": s["paste_keys"], "hotkeys": st.get("hotkeys"), "altgr": altgr_chars(s["send_keys"] + s["paste_keys"])
            if isinstance(s["send_keys"], list) and isinstance(s["paste_keys"], list) else [],
            "encrypt": s["encrypt"], "key_set": bool(key),
            "key_check": key_check(key), "crypto": crypto_available() if s["encrypt"] else None,
            "sent_time": st.get("sent_time"), "sent_len": st.get("sent_len"),
            "received_time": st.get("received_time"), "received_len": st.get("received_len"),
            "received_from": st.get("received_from"), "error": st.get("error"), "error_time": st.get("error_time")}


def _timed(fn, timeout):
    """Ağ paylaşımı yanıt vermezse en çok timeout sn bekler."""
    q = queue.Queue()

    def run():
        try:
            q.put(fn())
        except ClipError as e:
            q.put({"ok": False, "error": str(e)})
        except Exception as e:  # pragma: no cover
            q.put({"ok": False, "error": str(e)})

    threading.Thread(target=run, daemon=True).start()
    try:
        return q.get(timeout=timeout)
    except queue.Empty:
        return {"ok": False, "error": T("Ortak klasör {0} saniyede yanıt vermedi.").format(int(timeout))}


def test_folder(folder, me, timeout=8.0):
    """'Klasörü dene'."""
    return _timed(lambda: Store(resolve_folder(folder), me).test(), timeout)


def history(cfg, local, me, timeout=8.0):
    """Birleştirilmiş geçmiş: {"ok", "items": [...]}."""
    s = settings_of(cfg)

    def run():
        st = Store(resolve_folder(s["folder"]), me)
        key = load_key(local) if s["encrypt"] else None
        return {"ok": True, "items": merged_history(st.own(), st.others(), s, key)}
    return _timed(run, timeout)


def clear_history(cfg, me, timeout=8.0):
    """Geçmişi temizle: kendi kayıtları hemen silinir, temizleme zamanı diğer bilgisayarlara bildirilir."""
    s = settings_of(cfg)

    def run():
        st = Store(resolve_folder(s["folder"]), me)
        st.write([], None)
        try:
            t = os.stat(st.path()).st_mtime    # ortak klasörün saatiyle (kayıt zamanları gibi)
        except OSError:
            t = time.time()
        st.write([], round(t, 3), t)
        return {"ok": True, "others": [o.get("computer") for o in st.others()]}
    return _timed(run, timeout)


def delete_record(cfg, me, ident, timeout=8.0):
    """Geçmişten tek kayıt: kendi dosyasından hemen silinir; başka bilgisayarın kaydı listeden hemen kalkar, onun
    dosyasından orada kovmate çalışırken silinir (her bilgisayar yalnız kendi dosyasına yazar)."""
    s = settings_of(cfg)

    def run():
        st = Store(resolve_folder(s["folder"]), me)
        d = st.own()
        st.write([r for r in d["records"] if r["id"] != ident], d.get("cleared"),
                 deleted=[i for i in d.get("deleted") or [] if i != ident] + [ident])
        return {"ok": True}
    return _timed(run, timeout)


def find_text(cfg, local, me, ident, timeout=8.0):
    """Geçmişten yeniden kopyalamak için kaydın metni."""
    r = history(cfg, local, me, timeout)
    if not r.get("ok"):
        return r
    for it in r["items"]:
        if it["id"] == ident:
            if it.get("text") is None:
                return {"ok": False, "error": it.get("error") or T("Kayıt okunamadı.")}
            return {"ok": True, "text": it["text"]}
    return {"ok": False, "error": T("Kayıt geçmişte yok (silinmiş olabilir).")}


def altgr_chars(keys):
    """Windows'ta AltGr = Ctrl+Alt: Ctrl+Alt+<tuş> kısayolu, yüklü bir klavye düzeninde AltGr+<tuş> karakter
    üretiyorsa o karakteri yazdırmaz. Dönüş: [{"keys", "key", "layout", "char"}] (Windows dışında boş)."""
    if not IS_WINDOWS:
        return []
    cands = []
    for k in keys or []:
        parts = [p.strip().lower() for p in str(k).split("+") if p.strip()]
        mods = set(parts[:-1])
        if len(parts) >= 2 and len(parts[-1]) == 1 and parts[-1].isalnum() and \
                mods <= {"ctrl", "control", "alt"} and {"ctrl", "alt"} <= {m.replace("control", "ctrl") for m in mods}:
            cands.append((k, parts[-1]))
    if not cands:
        return []
    try:
        import ctypes
        from ctypes import wintypes
        u = ctypes.WinDLL("user32")
        n = u.GetKeyboardLayoutList(0, None)
        hkls = (wintypes.HANDLE * max(n, 1))()
        n = u.GetKeyboardLayoutList(n, hkls)
        u.MapVirtualKeyExW.argtypes = [wintypes.UINT, wintypes.UINT, wintypes.HANDLE]
        u.ToUnicodeEx.argtypes = [wintypes.UINT, wintypes.UINT, ctypes.c_char_p, wintypes.LPWSTR, ctypes.c_int,
                                  wintypes.UINT, wintypes.HANDLE]
        state = bytearray(256)
        for vk in (0x11, 0x12, 0xA2, 0xA5):          # Ctrl, Alt, sol Ctrl, sağ Alt (AltGr)
            state[vk] = 0x80
        out = []
        for i in range(n):
            hkl = hkls[i]
            for k, ch in cands:
                vk = ord(ch.upper())
                sc = u.MapVirtualKeyExW(vk, 0, hkl)
                buf = ctypes.create_unicode_buffer(8)
                r = u.ToUnicodeEx(vk, sc, bytes(state), buf, 8, 4, hkl)   # 4: klavye durumunu değiştirme
                if r > 0 and buf.value and buf.value.isprintable():
                    out.append({"keys": k, "key": ch.upper(), "layout": "%08X" % ((hkl or 0) & 0xFFFFFFFF),
                                "char": buf.value})
        return out
    except Exception:
        return []
