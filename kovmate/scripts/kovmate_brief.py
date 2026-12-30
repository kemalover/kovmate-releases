#!/usr/bin/env python3
"""kovmate kısa tanı (26.12).

Dosya gönderilemeyen yerler için (ör. şirket ağı): ekrandan okunup elle kopyalanabilecek kadar kısa bir metin. Başta bulgular
(ayarın ve donanımın bilinen sorunları), sonra durum ve seçilen sürenin günlüğü. Aynı uyarı bir kez, sayısıyla yazılır.
Bilgisayar ve kullanıcı adları, seri numaraları, ağ adresleri ve klasör yolları gizlenir. Ayrıntı için tam tanı durur.

Çekirdek (kovmate modülü) parametre olarak gelir: komut satırında __main__ olarak çalışır, ikinci kez yüklenmesin.
"""
import datetime
import json
import logging
import os
import re
import threading

try:
    from kovmate_i18n import T
except ImportError:  # pragma: no cover
    def T(s):
        return s

MINUTES = (10, 30, 60)      # uygulamadaki seçenekler
LOG_ROWS = 35               # günlükten en çok bu kadar satır
OLD_ROWS = 8                # seçilen sürede kayıt yoksa önceki son satırlar
LINE_MAX = 200
CHECK_ROWS = 18
_LINE = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)(?:[,.]\d+)? (DEBUG|INFO|WARNING|ERROR|CRITICAL) ?(.*)$")
_BAD = ("WARNING", "ERROR", "CRITICAL")
# bilgisayar adı olarak yazılmış genel sözcükler gizlenmez (metinde işletim sistemi olarak da geçerler)
_GENERIC = {"windows", "linux", "ubuntu", "pc", "laptop", "desktop", "kovmate", "localhost"}


class Mask:
    """Paylaşılacak metinde kişisel ya da kuruma özel bilgileri gizler."""

    def __init__(self, names=None, serials=None, home=None):
        self.home = home if home is not None else os.path.expanduser("~")
        pairs = dict(names or {})
        user = re.split(r"[\\/]", self.home.rstrip("\\/"))[-1]
        if user and user != "~":
            pairs.setdefault(user, T("kullanıcı"))
        pairs = {k: v for k, v in pairs.items() if len(k) > 1 and k.lower() not in _GENERIC}
        pairs.update((s, T("seri {0}").format(i + 1)) for i, s in enumerate(serials or []) if s)
        self.subs = [(re.compile(r"(?<![^\W_])%s(?![^\W_])" % re.escape(k), re.I), v)
                     for k, v in sorted(pairs.items(), key=lambda p: -len(p[0]))]

    def __call__(self, text):
        # Windows aygıt yolları (Bluetooth adresi içerir), ağ yolları, adresler
        text = re.sub(r"b?'?\\{2,4}[?.]\\{1,2}[^\s',)]+'?", T("(aygıt)"), text)
        if len(self.home) > 3:
            for h in {self.home, self.home.replace("\\", "\\\\")}:
                text = re.sub(re.escape(h), "~", text, flags=re.I)
        text = re.sub(r"(?<![\w:\\])\\\\[^\s'\",;)]+", T("(ağ yolu)"), text)
        text = re.sub(r"\b(?:https?|smb|ftp)://[^\s'\",;)]+", T("(adres)"), text)
        text = re.sub(r"[\w.+-]+@[\w-]+\.[\w.-]+", T("(e-posta)"), text)
        text = re.sub(r"\b[0-9a-f]{2}(?:[:-][0-9a-f]{2}){5}\b", T("(adres)"), text, flags=re.I)
        text = re.sub(r"\b(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)\b", T("(adres)"), text)
        for rx, new in self.subs:
            text = rx.sub(lambda _m, n=new: n, text)
        return text


def parse_log(lines):
    """Günlük satırları → [zaman, düzey, ileti]. Hata izinde (Traceback) yalnız son satır iletiye eklenir."""
    out = []
    for raw in lines:
        m = _LINE.match(raw)
        if m:
            out.append([datetime.datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S"), m.group(2), m.group(3).rstrip(), ""])
        elif out and raw.strip():
            out[-1][3] = raw.strip()
    return [[t, lv, msg + (" … " + tail if tail else "")] for t, lv, msg, tail in out]


def collapse(entries):
    """Yinelenenleri toplar: uyarı/hata sürenin tamamında bir kez, bilgi satırı yalnız art arda aynıysa."""
    rows, seen = [], {}
    for t, lv, msg in entries:
        row = seen.get((lv, msg)) if lv in _BAD else (rows[-1] if rows and rows[-1]["level"] == lv and rows[-1]["msg"] == msg else None)
        if row:
            row["n"] += 1
            row["last"] = t
            continue
        row = {"time": t, "last": t, "level": lv, "msg": msg, "n": 1}
        rows.append(row)
        if lv in _BAD:
            seen[(lv, msg)] = row
    return rows


def pick(rows, limit=LOG_ROWS):
    """Sığmıyorsa önce uyarı ve hatalar, sonra geçişler ("-> kanal"), sonra en yeni bilgi satırları kalır. (satırlar, atlanan)"""
    def rank(i):
        r = rows[i]
        return (0 if r["level"] in _BAD else 1 if "->" in r["msg"] and not r["msg"].startswith("  ") else 2, -i)
    keep = sorted(sorted(range(len(rows)), key=rank)[:limit])
    return [rows[i] for i in keep], len(rows) - len(keep)


def row_text(r):
    lv = {"WARNING": T("UYARI") + " ", "ERROR": T("HATA") + " ", "CRITICAL": T("HATA") + " "}.get(r["level"], "")
    n = " " + T("({0} kez, son {1})").format(r["n"], r["last"].strftime("%H:%M:%S")) if r["n"] > 1 else ""
    msg = r["msg"].strip()
    return r["time"].strftime("%H:%M:%S") + " " + lv + (msg if len(msg) <= LINE_MAX else msg[:LINE_MAX] + "…") + n


_muted = threading.local()
# ayar sunucusunda istekler paraleldir: sys.stdout ve logging.disable süreç geneldir, yalnız bu iş parçacığı susturulur
logging.getLogger("kovmate").addFilter(lambda rec: not getattr(_muted, "on", False))


def _quiet(fn, *a):
    """Çekirdek denetimleri günlüğe yazmasın."""
    _muted.on = True
    try:
        return fn(*a)
    finally:
        _muted.on = False


def _monitors(cfg, displays, hw, found):
    """Bu bilgisayara bağlı tanımlı monitörler: durum satırları; sorunlar found'a."""
    ch, out = cfg.get("this_channel"), []
    for name, d in displays.items():
        if ch not in d["inputs"]:
            continue
        sel = d["match"].lower()
        if not sel:
            found.append(T("“{0}” monitörünün seri numarası henüz yok; bu bilgisayarda kovmate uygulamasını açıp kaydedin").format(name))
            continue
        m = next((x for x in hw["monitors"] if any(sel in str(x.get(k) or "").lower() for k in ("serial", "label", "connector"))), None)
        if m is None:
            found.append(T("“{0}” monitörü bulunamadı (kapalı, uykuda ya da kablosu takılı değil olabilir)").format(name))
        elif not m["ddc"]:
            found.append(T("“{0}” monitörüne ulaşılamadı (DDC/CI): {1}").format(name, m["error"]))
        else:
            shows = [c for c, v in d["inputs"].items() if v & 0xFF in _input_codes(m["input"])]
            out.append(T("Monitör “{0}”: {1}, {2}").format(name, m["input"], T("kanal {0} bilgisayarını gösteriyor").format(shows[0])
                                                          if shows else T("tanımlı olmayan giriş")))
    return out


def _input_codes(name):
    import kovmate_monitor
    try:
        return {kovmate_monitor.parse_input(name) & 0xFF}
    except ValueError:
        return set()


def _failed_actions(core, cfg_dir, since):
    """Süre içinde başarısız olan uygulama işlemleri (son 5)."""
    out = []
    try:
        with open(os.path.join(core.logs_dir(cfg_dir), core.ACTIVITY_LOG), encoding="utf-8") as f:
            lines = f.read().splitlines()[-300:]
    except OSError:
        return out
    for line in lines:
        try:
            e = json.loads(line)
            t = datetime.datetime.strptime(str(e["time"])[:19], "%Y-%m-%dT%H:%M:%S")
        except (ValueError, KeyError, TypeError):
            continue
        if e.get("ok") is False and t >= since:
            last = (str(e.get("output") or "").strip().splitlines() or [""])[-1].strip()
            out.append("%s %s %s%s" % (t.strftime("%H:%M:%S"), e.get("action"), e.get("detail") or "", ": " + last if last else ""))
    return [x[:LINE_MAX] for x in out[-5:]]


def report(core, cfg_path, minutes=30, now=None):
    """Kısa tanı metni."""
    import platform
    now = now or datetime.datetime.now()
    minutes = max(1, int(minutes))
    since = now - datetime.timedelta(minutes=minutes)
    cfg_dir = os.path.dirname(os.path.abspath(cfg_path))
    found, state, cfg, rows_check = [], [], {}, []

    # ayar
    if not os.path.exists(cfg_path):
        found.append(T("Bu bilgisayarda henüz yapılandırma yok; uygulamada Masamı kur ile oluşturun"))
    else:
        lines = []
        rc = core.config_check(cfg_path, history=False, say=lines.append)
        if rc:
            found += [x.strip() for x in lines if x.strip()][:3]
        else:
            warn = T("  UYARI: {0}").split("{0}")[0]
            found += [x.strip() for x in lines if x.startswith(warn)][:4]
            rows_check = [x.strip() for x in lines[2:] if x.strip() and not x.startswith(warn)]
            if len(rows_check) > CHECK_ROWS:
                rows_check[CHECK_ROWS:] = [T("(yer kalmadı: {0} satır daha var)").format(len(rows_check) - CHECK_ROWS)]
        try:
            cfg = _quiet(core.load_config, cfg_path)
        except Exception:       # okunamayan config yukarıda bulgu olarak yazıldı
            cfg = {}
    a = core.activation_state(cfg_path)
    if a and a.get("state") == "blocked":
        found.append(T("Yapılandırma bu bilgisayarda devreye alınmadı; servis geçiş yapmıyor") + ": " + " ".join(a.get("problems") or []))

    # servis
    running, _pid = core.svc_running()
    if not running:
        found.insert(0, T("Servis çalışmıyor"))
    paused = core.read_pause() if running else None
    if paused:
        found.insert(0, T("Otomatik geçişler duraklatılmış"))
    ext = core.gnome_ext_state()
    if ext and ext["missing"]:
        names = {"edges": T("ekran kenarları"), "hotkeys": T("kısayollar"), "clipboard": T("uçan pano")}
        found.append((T("GNOME eklentisi kapalı; çalışmayanlar: {0}") if ext["state"] == "off" else
                      T("GNOME eklentisi oturum yeniden açılınca yüklenecek; o zamana kadar çalışmayanlar: {0}"))
                     .format(", ".join(names[x] for x in ext["missing"])))
    state.append(T("Servis: {0}, açılışta başlatma {1}").format(T("çalışıyor") if running else T("durmuş"),
                                                                 T("açık") if core.svc_enabled() else T("kapalı")))

    # donanım
    hw = _quiet(core.hardware_summary, cfg or dict(core.DEFAULTS))
    state.append(T("Alıcı: {0}; Bluetooth: {1}").format(", ".join(r["kind"] for r in hw["receivers"]) or "-",
                                                        ", ".join(b["name"] for b in hw["bluetooth"]) or "-"))
    # klavyesi (ya da faresi) bu bilgisayarda hiç görülmemişse ayrı düşmüş sayılmaz: ör. yalnız fareyle kullanılan dizüstü
    seen = core.local_settings(cfg_dir).get("hw_seen") or {}
    here = [hw[r] or (T("burada değil") if seen.get(r) else T("bu bilgisayarda hiç görülmedi")) for r in ("keyboard", "mouse")]
    state.append(T("Klavye: {0}; fare: {1}").format(*here))
    if not hw["receivers"] and not hw["bluetooth"]:
        found.append(T("USB alıcısı ya da Bluetooth klavye/fare bulunamadı"))
    elif bool(hw["keyboard"]) != bool(hw["mouse"]) and (seen.get("mouse" if hw["keyboard"] else "keyboard") or hw.get("offline")):
        found.append(T("Klavye ve fare ayrı düşmüş: yalnız {0} bu bilgisayarda").format(T("klavye") if hw["keyboard"] else T("fare")))
    found += hw.get("errors") or []
    try:
        displays = core.parse_display_config(cfg)[0] if cfg else {}
    except ValueError:          # config denetimi yazdı
        displays = {}
    state += _monitors(cfg, displays, hw, found)

    # günlük
    entries = parse_log(core.svc_log_lines(20000))
    recent = [e for e in entries if e[0] >= since]
    rows, skipped = pick(collapse(recent))
    for r in sorted((r for r in rows if r["level"] in _BAD and r["n"] >= 3), key=lambda r: -r["n"])[:3]:
        found.append(T("Günlükte {0} kez: {1}").format(r["n"], r["msg"].strip()[:LINE_MAX]))
    # kaydetme, düğme, güncelleme ve test de servisi yeniden başlatır: nedeni günlükte yazan başlamalar sorun değildir
    asked = sum(1 for e in recent if e[2].startswith(T("Durdurma isteği alındı; servis kapanıyor")))
    starts = sum(1 for e in recent if e[2].startswith(T("kovmate v%s").split("%")[0])) - asked
    if starts >= 3:
        found.append(T("Servis bu sürede {0} kez kendiliğinden yeniden başladı").format(starts))
    log_rows = [row_text(r) for r in rows]
    if skipped:
        log_rows.insert(0, T("(yer kalmadı: {0} bilgi satırı atlandı)").format(skipped))
    if not recent:
        log_rows = [T("Bu sürede kayıt yok.")]
        if entries:
            log_rows.append(T("Önceki son kayıtlar ({0}):").format(entries[-1][0].strftime("%Y-%m-%d")))
            log_rows += [row_text(r) for r in collapse(entries[-OLD_ROWS:])]

    # adları gizle
    this_ch, names = cfg.get("this_channel"), {}
    for c in cfg.get("computer_defs") or []:
        if c.get("name"):
            for n in {str(c["name"]), core.safe_name(str(c["name"]))}:
                names[n] = T("Bilgisayar {0}").format(c.get("channel"))
    names.setdefault(core.machine_name(), T("Bilgisayar {0}").format(this_ch) if this_ch else T("bu bilgisayar"))
    serials = [d["match"] for d in displays.values()]
    serials += [m["serial"] for m in hw["monitors"] if m.get("serial") and m["serial"] not in serials]
    for k in ("shared_folder", "update_source"):
        if cfg.get(k):
            names[str(cfg[k])] = T("(ağ yolu)")
    mask = Mask(names, serials)

    built = None
    if core.kovmate_update is not None:
        built = core.kovmate_update.installed_build()
    out = [T("kovmate kısa tanı"),
           T("Sürüm: {0}").format(core.__version__) + (" (%s)" % built if built else ""),
           T("Sistem: {0}").format(platform.platform()) + ("" if core.IS_WINDOWS else " / " + os.environ.get("XDG_SESSION_TYPE", "?")),
           T("Tarih: {0}").format(now.strftime("%Y-%m-%d %H:%M")) + ", " + T("son {0} dakika").format(minutes)]
    if this_ch:
        out.append(T("Bu bilgisayar: kanal {0}").format(this_ch))
    out += ["", "== " + T("Bulgular")]
    out += ["%d. %s" % (i + 1, x) for i, x in enumerate(dict.fromkeys(found))] or [T("Bilinen bir sorun bulunmadı.")]
    out += ["", "== " + T("Durum")] + state
    if rows_check:
        out += ["", "== " + T("Ayarlar")] + rows_check
    out += ["", "== " + T("Servis günlüğü")] + log_rows
    failed = _failed_actions(core, cfg_dir, since)
    if failed:
        out += ["", "== " + T("Başarısız işlemler")] + failed
    return mask("\n".join(out)) + "\n"
