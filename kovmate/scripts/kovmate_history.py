"""kovmate: config damgaları ve yerel geçmiş.

Ayar uygulamasının yazdığı her dosyanın ilk satırı bir damgadır (v2.0'dan beri İngilizce):

  # kovmate-stamp: file=common rev=7 date=2026-12-09T22:40:00+03:00 writer=ubuntu channel=2 sig=1a2b3c4d5e6f

  file    common (common_config.toml) ya da config (config_<Ad>.toml)
  rev     revizyon; içerik her değiştiğinde artar
  writer  dosyayı üreten bilgisayarın adı, channel: o bilgisayarın kanalı
  sig     damga satırı hariç içeriğin özeti; tutmazsa dosya sonradan elle değiştirilmiştir
  base    (yalnız config) başka bilgisayarda hazırlanan bir config'in hangi yerel hâli temel
          aldığı; bu bilgisayardaki son hâlin imzasıyla aynıysa yerel ince ayarlar korunmuştur

v1.x damgaları (# kovmate-damga: dosya=ortak ... yazan= tarih= kanal= imza= temel=) de
okunur. Her bilgisayar, kullandığı dosyaların kopyalarını config klasöründeki config_backup
klasöründe tutar (dosya başına son 30 sürüm). Servis başlarken yüklenen dosyayı geçmişle karşılaştırır ve şüpheli bir durumda
(eski sürüm yüklenmesi, aynı revizyonla farklı içerik, yerel ince ayarların kaybolması) uyarır.
Servis hiçbir dosyayı kendiliğinden geri almaz; geri almak için: kovmate restore <no>.
"""

import datetime
import hashlib
import json
import os
import platform
import re
import socket
import subprocess
import sys
import threading

try:
    from kovmate_i18n import T  # dil (Türkçe / İngilizce)
except ImportError:  # pragma: no cover
    def T(text):
        return text


IS_WINDOWS = sys.platform == "win32"
KEEP = 30
KINDS = ("common", "config")
SHARED_FILE = "common_config.toml"
BACKUP_DIR = "config_backup"
STAMP_PREFIX = "# kovmate-stamp:"
# geçmişteki yedekler önceki sürümlerin damgalarını taşıyabilir: program adı aranmaz, biçim yeter
_STAMP_RE = re.compile(r"^# [a-z-]+-(?:stamp|damga):(.*)$")
_OLD_KEYS = {"dosya": "file", "tarih": "date", "yazan": "writer", "kanal": "channel",
             "imza": "sig", "temel": "base"}
_OLD_KINDS = {"ortak": "common"}

# yerel karşılaştırmada bakılan [general] anahtarları (bilgisayara özel olanlar)
LOCAL_GENERAL = ("this_channel", "backend", "poll_ms", "dwell_ms", "cooldown_ms",
                 "switch_when_locked", "follow_keyboard_target")


def host_name():
    return re.sub(r"\s+", "_", socket.gethostname() or "bilinmeyen")


def host_id():
    """Bu bilgisayardaki bu işletim sisteminin değişmez kimliği: bilgisayara kovmate'te verilen ad değişince de aynı kalır."""
    return hashlib.sha256(f"{host_name()}|{platform.system()}".encode("utf-8")).hexdigest()[:8]


def by_me(st, this_host=None):
    """Damgalı dosyayı bu bilgisayar mı yazdı? Kimliksiz (eski) damgada yazan, bilgisayarın ağ adıdır."""
    st = st or {}
    return st["id"] == host_id() if st.get("id") else st.get("writer") == (this_host or host_name())


def now_text():
    return datetime.datetime.now().astimezone().replace(microsecond=0).isoformat()


# ---------------------------------------------------------------------------
# damga
# ---------------------------------------------------------------------------

def _body(text):
    lines = text.replace("\r\n", "\n").lstrip("﻿").split("\n")
    return "\n".join(l for l in lines if not _STAMP_RE.match(l)).strip("\n")


def body_hash(text):
    return hashlib.sha256(_body(text).encode("utf-8")).hexdigest()[:12]


def parse_stamp(text):
    for line in text.lstrip("﻿").replace("\r\n", "\n").split("\n")[:3]:
        m = _STAMP_RE.match(line)
        if m:
            st = {}
            for part in m.group(1).split():
                if "=" in part:
                    k, v = part.split("=", 1)
                    st[_OLD_KEYS.get(k, k)] = v
            if "file" in st:
                st["file"] = _OLD_KINDS.get(st["file"], st["file"])
            try:
                st["rev"] = int(st.get("rev", "0"))
            except ValueError:
                st["rev"] = 0
            return st
    return None


def verify(text):
    """Dönüş: (damga ya da None, elle değiştirilmiş mi)."""
    st = parse_stamp(text)
    if st is None:
        return None, True
    return st, st.get("sig") != body_hash(text)


def stamp(text, kind, rev, channel=None, base=None, writer=None, when=None, ident=None):
    """Metnin başına (eski damgayı silerek) yeni damga yazar. writer: bilgisayarın kovmate'teki adı, ident: host_id()."""
    body = _body(text)
    kind = _OLD_KINDS.get(kind, kind)
    fields = [f"file={kind}", f"rev={int(rev)}", f"date={when or now_text()}",
              "writer=" + re.sub(r"\s+", "_", str(writer or host_name()))]
    if ident or not writer:
        fields.append(f"id={ident or host_id()}")
    if channel is not None:
        fields.append(f"channel={channel}")
    fields.append(f"sig={hashlib.sha256(body.encode('utf-8')).hexdigest()[:12]}")
    if base:
        fields.append(f"base={base}")
    return f"{STAMP_PREFIX} " + " ".join(fields) + "\n" + body + "\n"


def describe_stamp(st):
    if not st:
        return T("damgasız")
    return f"rev {st.get('rev')}, {st.get('date', '?')}, {st.get('writer', '?')}"


# ---------------------------------------------------------------------------
# geçmiş
# ---------------------------------------------------------------------------

def config_dir():
    """Kullanıcının config klasörü: 2.1-rc9'dan beri kovmate klasöründe config/ (Windows'ta
    %LOCALAPPDATA%\\kovmate\\config, Linux'ta ~/.config/kovmate/config)."""
    env = os.environ.get("KOVMATE_CONFIG")
    if env:
        return env if os.path.isdir(env) or not env.endswith(".toml") else os.path.dirname(os.path.abspath(env))
    if IS_WINDOWS:
        return os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "kovmate", "config")
    return os.path.join(os.environ.get("XDG_CONFIG_HOME", os.path.expanduser("~/.config")), "kovmate", "config")


def home_of(cfg_dir):
    """Config klasörünün bağlı olduğu kovmate klasörü: config/ alt klasörüyse bir üstü (2.1-rc9
    düzeni), değilse kendisi (eski tek klasör düzeni ve testler)."""
    d = os.path.abspath(cfg_dir)
    return os.path.dirname(d) if os.path.basename(d) == "config" else d


def history_dir(cfg_dir=None):
    env = os.environ.get("KOVMATE_STATE")
    if env:
        return env
    return os.path.join(home_of(cfg_dir or config_dir()), BACKUP_DIR)


def config_key(channel):
    return f"config:{channel}"


_CH_RE = re.compile(r"^\s*this_channel\s*=\s*(\d+)", re.M)


def text_channel(text):
    m = _CH_RE.search(text or "")
    return int(m.group(1)) if m else None


def config_system(text, name=""):
    """config_<Ad>.toml hangi işletim sistemi için: this_os, yoksa dosya adının sonu; bilinmiyorsa None (çift açılış)."""
    m = re.search(r'^[ \t]*this_os[ \t]*=[ \t]*["\'](windows|linux)["\']', text or "", re.M) or \
        re.search(r"-(windows|linux)(?:-\d)?\.toml$", name or "", re.I)
    return m.group(1).lower() if m else None


def _key_of(ch, text, name):
    """Çift açılışlı bilgisayarın iki dosyası aynı kanaldadır; geçmişleri karışmaz."""
    system = config_system(text, name)
    return config_key(ch if ch is not None else "?") + (":" + system if system else "")


class History:
    """Kayıt: {id, key, kind, name, file, hash, ...}. key: "common" ya da "config:<kanal>";
    name: dosyanın adı (common_config.toml, config_Ubuntu.toml); file: geçmişteki kopyası."""

    def __init__(self, path=None, cfg_dir=None):
        self.dir = path or history_dir(cfg_dir)
        self.index_path = os.path.join(self.dir, "index.json")

    def _load(self):
        try:
            with open(self.index_path, encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data.get("entries"), list):
                return {"entries": []}
        except (OSError, ValueError):
            return {"entries": []}
        for e in data["entries"]:         # v1.x kayıtları: kind ortak/config, anahtar yok
            if "key" not in e:
                e["kind"] = _OLD_KINDS.get(e.get("kind"), e.get("kind"))
                if e["kind"] == "common":
                    e["key"], e["name"] = "common", SHARED_FILE
                else:
                    ch = None
                    try:
                        ch = text_channel(self.text(e))
                    except OSError:
                        pass
                    e["key"] = config_key(ch if ch is not None else "?")
                    e["name"] = e.get("name") or "config.toml"
        return data

    def _save(self, data):
        os.makedirs(self.dir, exist_ok=True)
        tmp = self.index_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, self.index_path)

    def entries(self, key=None):
        """key: None (hepsi), "common", "config" (tüm config'ler) ya da "config:<kanal>"."""
        es = self._load()["entries"]
        if key is None:
            return es
        if key in KINDS:
            return [e for e in es if e["kind"] == key]
        return [e for e in es if e["key"] == key]

    def latest(self, key):
        es = self.entries(key)
        return es[-1] if es else None

    def get(self, no):
        for e in self.entries():
            if e["id"] == int(no):
                return e
        return None

    def text(self, entry):
        with open(os.path.join(self.dir, entry["file"]), encoding="utf-8") as f:
            return f.read()

    def record(self, kind, text, source, findings=(), name=None, channel=None):
        """Dosyanın bu hâlini geçmişe ekler (son kayıtla aynıysa eklemez). Dönüş: kayıt.
        kind: common | config; config için kanal metinden okunur (verilmezse)."""
        kind = _OLD_KINDS.get(kind, kind)
        if kind == "common":
            key, name = "common", SHARED_FILE
        else:
            ch = channel if channel is not None else text_channel(text)
            key = _key_of(ch, text, name)
            name = name or (f"config_{ch}.toml" if ch is not None else "config.toml")
        data = self._load()
        h = body_hash(text)
        same = [e for e in data["entries"] if e["key"] == key]
        if same and same[-1]["hash"] == h:
            if findings:
                same[-1].setdefault("findings", []).extend(list(findings))
                self._save(data)
            return same[-1]
        st, edited = verify(text)
        no = max([e["id"] for e in data["entries"]] or [0]) + 1
        fname = f"{no:04d}-{kind}-{h}.toml"
        os.makedirs(self.dir, exist_ok=True)
        with open(os.path.join(self.dir, fname), "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        e = {"id": no, "key": key, "kind": kind, "name": name, "file": fname, "hash": h,
             "recorded": now_text(), "source": source, "stamped": st is not None and not edited,
             "rev": st.get("rev") if st else None, "date": st.get("date") if st else None,
             "writer": st.get("writer") if st else None, "base": st.get("base") if st else None,
             "findings": list(findings)}
        data["entries"].append(e)
        # dosya başına son KEEP kayıt
        mine = [x for x in data["entries"] if x["key"] == key]
        for old in mine[:-KEEP]:
            data["entries"].remove(old)
            try:
                os.remove(os.path.join(self.dir, old["file"]))
            except OSError:
                pass
        self._save(data)
        return e

    def delete(self, no):
        """Bir kaydı siler. Dönüş: silindi mi."""
        data = self._load()
        for e in data["entries"]:
            if e["id"] == int(no):
                data["entries"].remove(e)
                try:
                    os.remove(os.path.join(self.dir, e["file"]))
                except OSError:
                    pass
                self._save(data)
                return True
        return False

    def clear(self):
        import shutil
        shutil.rmtree(self.dir, ignore_errors=True)


# ---------------------------------------------------------------------------
# karşılaştırma
# ---------------------------------------------------------------------------

def _loads(text):
    try:
        try:
            import tomllib
            return tomllib.loads(_body(text))
        except ImportError:
            import kovmate as core
            return core._mini_toml_loads(_body(text))
    except Exception:
        return None


def local_diff(old_text, new_text):
    """Bilgisayara özel ayarlarda (bölgeler, yerel [general], [devices]) farklar."""
    a, b = _loads(old_text), _loads(new_text)
    if a is None or b is None:
        return []
    out = []
    ga, gb = a.get("general", {}), b.get("general", {})
    for k in LOCAL_GENERAL + tuple(sorted((set(ga) | set(gb)) - set(LOCAL_GENERAL))):     # ortak değerin yerine geçenler dahil
        if ga.get(k) != gb.get(k):
            out.append(T('[general] {0}: {1!r} -> {2!r}').format(k, ga.get(k), gb.get(k)))
    ua, ub = a.get("update", {}), b.get("update", {})
    for k in sorted(set(ua) | set(ub)):
        if ua.get(k) != ub.get(k):
            out.append(T('[update] {0}: {1!r} -> {2!r}').format(k, ua.get(k), ub.get(k)))
    da, db = a.get("devices", {}), b.get("devices", {})
    for k in sorted(set(da) | set(db)):
        if da.get(k) != db.get(k):
            out.append(T('[devices] {0}: {1!r} -> {2!r}').format(k, da.get(k), db.get(k)))
    za = {z.get("name", f"#{i + 1}"): z for i, z in enumerate(a.get("zone", []))}
    zb = {z.get("name", f"#{i + 1}"): z for i, z in enumerate(b.get("zone", []))}
    for n in za:
        if n not in zb:
            out.append(T("bölge '{0}' gelen dosyada yok").format(n))
        elif za[n] != zb[n]:
            keys = sorted(k for k in set(za[n]) | set(zb[n]) if za[n].get(k) != zb[n].get(k))
            out.append(T("bölge '{0}': ").format(n) + ", ".join(
                f"{k} {za[n].get(k)!r} -> {zb[n].get(k)!r}" for k in keys))
    for n in zb:
        if n not in za:
            out.append(T("bölge '{0}' yeni").format(n))
    ha = [h.get("keys") for h in a.get("hotkey", [])]
    hb = [h.get("keys") for h in b.get("hotkey", [])]
    if ha != hb:
        out.append(T('yerel kısayollar: {0} -> {1}').format(ha, hb))
    return out


def compare(kind, text, hist, this_host=None, name=None):
    """Yüklenen dosyayı geçmişle karşılaştırır. Dönüş: [(düzey, mesaj)], düzey 'uyari'|'bilgi'."""
    this_host = this_host or host_name()
    kind = _OLD_KINDS.get(kind, kind)
    if kind == "common":
        key, name = "common", SHARED_FILE
    else:
        ch = text_channel(text)
        key = _key_of(ch, text, name)
        name = name or "config"
    es = hist.entries(key)
    if not es:
        return []
    last = es[-1]
    h = body_hash(text)
    if h == last["hash"]:
        return []
    st, edited = verify(text)
    if st is None or edited:
        return [("bilgi", T('{0} elle değiştirilmiş (önceki: {1})').format(name, describe_stamp(_entry_stamp(last))))]
    out = []
    stamped = [e for e in es if e.get("stamped") and e.get("rev") is not None]
    max_e = max(stamped, key=lambda e: e["rev"], default=None)
    same_rev = [e for e in stamped if e["rev"] == st["rev"] and e["hash"] != h]
    if max_e and st["rev"] < max_e["rev"]:
        out.append(("uyari", T('{0} daha eski bir sürümle değiştirildi: şimdi {1}; bu bilgisayarda daha önce {2} kullanılıyordu').format(name, describe_stamp(st), describe_stamp(_entry_stamp(max_e)))))
    elif same_rev:
        out.append(("uyari", T('{0}: aynı revizyon ({1}) farklı içerikle geldi ({2} ile {3}). Dosya iki bilgisayarda ayrı ayrı değiştirilmiş olabilir').format(name, st['rev'], st.get('writer', '?'), same_rev[-1].get('writer') or '?')))
    if kind == "config" and st.get("writer") and not by_me(st, this_host):
        if st.get("base") and st["base"] == last["hash"]:
            out.append(("bilgi", T('{0} {1} bilgisayarında, bu bilgisayardaki son hâl temel alınarak hazırlanmış').format(name, st['writer'])))
        else:
            try:
                diffs = local_diff(hist.text(last), text)
            except OSError:
                diffs = []
            if diffs:
                out.append(("uyari", T('{0} {1} bilgisayarında hazırlanmış ve bu bilgisayardaki son hâli temel almıyor. Bu bilgisayara özel yapılandırmada farklar var (burada yapılmış ince ayarlar kaybolmuş olabilir): ').format(name, st['writer']) + "; ".join(diffs[:8]) +
                                     (f" (+{len(diffs) - 8})" if len(diffs) > 8 else "")))
    if not out:
        out.append(("bilgi", T('{0} güncellendi: {1}').format(name, describe_stamp(st))))
    return out


def _entry_stamp(e):
    if not e.get("stamped"):
        return None
    return {"rev": e.get("rev"), "date": e.get("date"), "writer": e.get("writer")}


def check_files(cfg_path, hist=None, record=False, source="service"):
    """Bu bilgisayarın config'ini ve varsa common_config.toml'u geçmişle karşılaştırır;
    record=True ise geçmişe ekler. Dönüş: [(düzey, mesaj)]."""
    d = os.path.dirname(os.path.abspath(cfg_path))
    hist = hist or History(cfg_dir=d)
    found = []
    for kind, p in (("common", os.path.join(d, SHARED_FILE)), ("config", cfg_path)):
        if not os.path.exists(p):
            continue
        with open(p, "rb") as f:
            text = f.read().decode("utf-8-sig")
        name = os.path.basename(p)
        fs = compare(kind, text, hist, name=name)
        found += fs
        if record:
            try:
                hist.record(kind, text, source, [f"{lv}: {m}" for lv, m in fs], name=name)
            except OSError:
                pass
    return found


# ---------------------------------------------------------------------------
# bildirim
# ---------------------------------------------------------------------------

def notify(title, body, retries=6, delay=10.0):
    """Masaüstü bildirimi (arka planda; oturum hazır değilse birkaç kez dener)."""
    def run():
        import time
        for _ in range(max(1, retries)):
            if _notify_once(title, body):
                return
            time.sleep(delay)
    threading.Thread(target=run, daemon=True).start()


def _notify_once(title, body):
    try:
        if IS_WINDOWS:
            import ctypes
            # MB_OK | MB_ICONWARNING | MB_TOPMOST | MB_SETFOREGROUND
            ctypes.windll.user32.MessageBoxW(None, body, title, 0x0 | 0x30 | 0x40000 | 0x10000)
            return True
        for cmd in (["notify-send", "-a", "kovmate", "-i", "dialog-warning", title, body],
                    ["gdbus", "call", "--session", "--dest", "org.freedesktop.Notifications",
                     "--object-path", "/org/freedesktop/Notifications",
                     "--method", "org.freedesktop.Notifications.Notify", "kovmate", "0",
                     "dialog-warning", title, body, "[]", "{}", "0"]):
            try:
                if subprocess.run(cmd, capture_output=True, timeout=10).returncode == 0:
                    return True
            except (OSError, subprocess.SubprocessError):
                continue
    except Exception:
        pass
    return False
