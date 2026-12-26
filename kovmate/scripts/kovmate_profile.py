"""Profil için ortak klasör (kullanıcı, 2026-12-25: "configlerde ortak klasore kopyalayayim ve buradan alabilsin
bilgisayarlar eger boyle bir ortak alan tanimlanmis ise").

Klasör: <ortak klasör>/kovmate-profile/
  common_config.toml   bütün bilgisayarların ortak profili; "Al" yalnız bunu uygular
  config_<Ad>.toml     her bilgisayarın kendi dosyasının yedeği; başka bilgisayara hiç uygulanmaz
Klasör: <ortak klasör>/kovmate-export/   elle aktarılan dosyalar (ayarlar, tanı, günlük); var olanın üstüne yazılmaz

Ortak klasör bütün özelliklerde tek ayardır: bu bilgisayarın config'indeki shared_folder (uçan pano aynı klasörün
kovmate-clip/ alt klasörünü kullanır).

Kimin değiştirdiği saatle değil içerikle anlaşılır: settings.json profile_synced, bu bilgisayarla klasörün en son aynı
olduğu hâlin imzasını tutar. Klasördeki ondan farklıysa yeni profil gelmiştir, buradaki farklıysa burada değişmiştir,
ikisi de farklıysa çakışma vardır ve hangisinin kalacağını kullanıcı seçer. Hiçbir profil kendiliğinden uygulanmaz.
"""
import json
import os
import re

import kovmate_history
import kovmate_shared
import kovmate_update
from kovmate_i18n import T

SUBDIR = "kovmate-profile"
EXPORT_DIR = "kovmate-export"
EXPORT_NAME = re.compile(r"kovmate-[A-Za-z0-9._-]{1,80}\.(json|zip|md|log)")
MAX_FILE = 2 * 1024 * 1024


class ProfileError(Exception):
    """Kullanıcıya gösterilecek ortak klasör hatası."""


def _setup():
    import kovmate_setup
    return kovmate_setup


def _core():
    return _setup().core


def find_folder(cfg_path):
    """Bu bilgisayarın kaydedilmiş ortak klasörü; yoksa ""."""
    try:
        g = _core().toml_load(cfg_path).get("general") or {}
    except (OSError, ValueError):
        return ""
    return kovmate_shared.folder_of(g) or ""


def _on_folder(fn, *args):
    """Klasör işini zaman sınırıyla yapar: paylaşımın olduğu bilgisayar kapalıysa sayfa sonsuza kadar beklemez."""
    try:
        return kovmate_update._with_timeout(fn, *args)
    except kovmate_update.UpdateError as e:
        raise ProfileError(str(e))


def _read(path):
    try:
        with open(path, "rb") as f:
            raw = f.read(MAX_FILE + 1)
    except FileNotFoundError:
        return None
    if len(raw) > MAX_FILE:
        raise ProfileError(T("Dosya çok büyük: {0}").format(path))
    try:
        return raw.decode("utf-8-sig").replace("\r\n", "\n")
    except UnicodeDecodeError:
        raise ProfileError(T("Dosya okunamadı (UTF-8 değil): {0}").format(path))


def _write(path, text):
    tmp = "%s.%d.tmp" % (path, os.getpid())
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        os.replace(tmp, path)
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def _read_folder(folder, own_name):
    base = kovmate_update.folder_path(folder)
    if not os.path.isdir(base):
        raise ProfileError(T("Klasör açılamadı: {0}").format(base))
    p = os.path.join(base, SUBDIR)
    return _read(os.path.join(p, _core().SHARED_FILE)), _read(os.path.join(p, own_name))


def _write_folder(folder, files):
    p = os.path.join(kovmate_update.folder_path(folder), SUBDIR)
    try:
        os.makedirs(p, exist_ok=True)
        for name, text in files.items():
            _write(os.path.join(p, name), text)
    except OSError as e:
        raise ProfileError(T("Klasöre yazılamadı: {0}").format(e))


def export_path(cfg_path, name):
    """Dışa aktarılan dosyanın ortak klasördeki yolu."""
    if not EXPORT_NAME.fullmatch(name):
        raise ProfileError(T("geçersiz dosya adı: {0}").format(name))
    folder = find_folder(cfg_path)
    if not folder:
        raise ProfileError(T("Ortak klasör tanımlı değil."))
    return os.path.join(kovmate_update.folder_path(folder), EXPORT_DIR, name)


def _write_export(cfg_path, name, data):
    path = export_path(cfg_path, name)
    base = os.path.dirname(os.path.dirname(path))
    if not os.path.isdir(base):
        raise ProfileError(T("Klasör açılamadı: {0}").format(base))
    stem, ext = os.path.splitext(path)
    n = 1
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        while True:
            try:
                with open(path, "xb") as f:
                    f.write(data)
                return path
            except FileExistsError:
                n += 1
                path = "%s-%d%s" % (stem, n, ext)
    except OSError as e:
        raise ProfileError(T("Klasöre yazılamadı: {0}").format(e))


def export_file(cfg_path, name, data):
    """Elle dışa aktarılan dosyayı (bayt) ortak klasöre yazar: {"name", "path"}."""
    path = _on_folder(_write_export, cfg_path, name, data)
    return {"name": os.path.basename(path), "path": path}


# ---------------------------------------------------------------------------
# farklar
# ---------------------------------------------------------------------------

def _val(v):
    return T("yok") if v is None else json.dumps(v, ensure_ascii=False) if not isinstance(v, str) else v


def _named(items, key):
    return {str(x.get(key, "#%d" % (i + 1))): x for i, x in enumerate(items or []) if isinstance(x, dict)}


def shared_diff(old_text, new_text):
    """İki ortak profil arasındaki farklar, okunur satırlar hâlinde (eski -> yeni)."""
    S = _setup()
    a, b = S.parse_config_text(old_text), S.parse_config_text(new_text)
    kinds = {"computer": (T("Bilgisayar"), "channel"), "display": (T("Monitör"), "name"),
             "layout": (T("Hazır monitör ayarı"), "name"), "hotkey": (T("Kısayol"), "keys")}
    out = []

    def fields(x, y):
        return ", ".join("%s: %s → %s" % (k, _val(x.get(k)), _val(y.get(k)))
                         for k in sorted(set(x) | set(y), key=str) if x.get(k) != y.get(k))
    for sec in sorted(set(a) | set(b), key=lambda s: (s not in kinds, s)):
        x, y = a.get(sec), b.get(sec)
        if x == y:
            continue
        if sec in kinds:
            label, key = kinds[sec]
            xs, ys = _named(x, key), _named(y, key)
            title = lambda n, o: "%s %s" % (label, o.get("name") or n)
            out += [T("{0}: silinmiş").format(title(n, xs[n])) for n in xs if n not in ys]
            out += [T("{0}: yeni").format(title(n, ys[n])) for n in ys if n not in xs]
            out += ["%s: %s" % (title(n, ys[n]), fields(xs[n], ys[n])) for n in ys if n in xs and xs[n] != ys[n]]
        elif sec == "quick_switch":
            x, y = x or {}, y or {}
            out += [T("{0} tuşu").format(n) + ": " + fields(x.get(n) or {}, y.get(n) or {})
                    for n in sorted(set(x) | set(y), key=str) if x.get(n) != y.get(n)]
        elif isinstance(x or {}, dict) and isinstance(y or {}, dict):
            x, y = x or {}, y or {}
            show = lambda v: T("varsayılan") if v is None else _val(v)
            out += ["%s: %s → %s" % (k, show(x.get(k)), show(y.get(k))) for k in sorted(set(x) | set(y), key=str) if x.get(k) != y.get(k)]
        else:
            out.append("%s: %s → %s" % (sec, _val(x), _val(y)))
    return out


def update_change(d, remote):
    """Profil alınınca bu bilgisayarın güncelleme adresi değişecekse {"from", "to"}; program oradan indirildiği için
    ayrıca onaylanır. Adresi bu bilgisayarda seçilmişse ortak ayar onu değiştirmez."""
    if kovmate_update.local_update(d)["source"] is not None:
        return None
    g = _core().flat_update(_setup().parse_config_text(remote)).get("general") or {}
    new = kovmate_update._source(g.get("update_source")) or kovmate_update.DEFAULT_SOURCE
    cur = kovmate_update.settings(d)[0]
    return None if new == cur else {"from": cur, "to": new}


# ---------------------------------------------------------------------------
# durum, gönder, al
# ---------------------------------------------------------------------------

def _look(cfg_path):
    """Klasörü okur: durum sözlüğü ve metinler (buradaki ortak, klasördeki ortak, buradaki kendi, klasördeki kendi)."""
    S, core = _setup(), _core()
    d = os.path.dirname(os.path.abspath(cfg_path))
    folder = find_folder(cfg_path)
    local = core.local_settings(d)
    st = {"ok": True, "folder": folder, "auto": bool(local.get("profile_autosend")), "state": "none"}
    if not folder:
        return st, None
    mine, own = _read(os.path.join(d, core.SHARED_FILE)), _read(cfg_path)
    if mine is None or own is None:
        st["state"] = "unsaved"
        return st, None
    remote, backup = _on_folder(_read_folder, folder, os.path.basename(cfg_path))
    texts = (mine, remote, own, backup)
    st["backup_old"] = backup is None or kovmate_history.body_hash(backup) != kovmate_history.body_hash(own)
    if remote is None:
        st["state"] = "empty"
        return st, texts
    here, there = S.sem_hash(mine), S.sem_hash(remote)
    if there is None:
        raise ProfileError(T("Ortak klasördeki common_config.toml okunamadı; dosya bozuk olabilir."))
    synced = local.get("profile_synced") or {}
    base = synced.get("hash") if synced.get("folder") == folder else None
    stamp = kovmate_history.parse_stamp(remote) or {}
    st.update(hash=there, writer=stamp.get("writer"), date=stamp.get("date"))
    if here == there:
        st["state"] = "same"
        if base != there:
            _synced(d, folder, there)
        return st, texts
    st["state"] = "ahead" if base == there else "new" if base == here else "conflict"
    st["changes"] = shared_diff(remote, mine) if st["state"] == "ahead" else shared_diff(mine, remote)
    if st["state"] != "ahead":
        st["update"] = update_change(d, remote)
    return st, texts


def _synced(d, folder, h):
    _core().set_local_settings(d, profile_synced={"folder": folder, "hash": h})


def status(cfg_path):
    return _look(cfg_path)[0]


def _record(d, text, why):
    try:
        kovmate_history.History(cfg_dir=d).record("common", text, why)
    except OSError as e:
        raise ProfileError(T("Yedek alınamadı, hiçbir şey değiştirilmedi: {0}").format(e))


def send(cfg_path, replace=None):
    """Kaydedilmiş profili klasöre yazar. Klasörde burada henüz alınmamış bir profil varsa yazmaz; kullanıcı onun
    yerine buradakini seçtiyse `replace` gördüğü profilin imzasıdır (o arada değişmişse yine yazılmaz)."""
    core, d = _core(), os.path.dirname(os.path.abspath(cfg_path))
    st, texts = _look(cfg_path)
    if texts is None:
        raise ProfileError(T("Ortak klasör tanımlı değil.") if st["state"] == "none" else T("Önce ayarları kaydedin."))
    mine, remote, own, _ = texts
    if st["state"] in ("new", "conflict"):
        if replace != st["hash"]:
            return dict(st, ok=False)
        _record(d, remote, T("ortak klasördeki profil (yerine bu bilgisayardaki gönderilmeden önce)"))
    files = {os.path.basename(cfg_path): own}
    if st["state"] != "same":
        files[core.SHARED_FILE] = mine
    _on_folder(_write_folder, st["folder"], files)
    _synced(d, st["folder"], _setup().sem_hash(mine))
    return status(cfg_path)


def take(cfg_path, seen, update=None):
    """Klasördeki ortak profili bu bilgisayara uygular; config_<Ad>.toml yalnız "keep" seçilirse değişir. `seen`: kullanıcının
    onayladığı profilin imzası. `update`: güncelleme adresi değişiyorsa "accept" | "keep"."""
    S, core, d = _setup(), _core(), os.path.dirname(os.path.abspath(cfg_path))
    st, texts = _look(cfg_path)
    if texts is None or texts[1] is None:
        raise ProfileError(T("Ortak klasörde profil yok."))
    mine, remote, own, _ = texts
    if st["state"] == "same":
        return dict(st, taken=False)
    if seen != st["hash"] or (st.get("update") and update not in ("accept", "keep")):
        return dict(st, ok=False)
    ok, out = S.check_text(own, remote)
    if not ok:
        return dict(st, ok=False, check=out)
    _record(d, mine, T("ortak klasörden almadan önce"))
    if st.get("update") and update == "keep":
        kovmate_update.save_local(d, source=st["update"]["from"])      # config_<Ad>.toml [update]: ortak adres yerine geçer
    _write(os.path.join(d, core.SHARED_FILE), remote)
    try:
        kovmate_history.History(cfg_dir=d).record("common", remote, T("ortak klasörden alındı"))
    except OSError:      # uygulandı; eski hâlin yedeği yukarıda alındı
        pass
    _synced(d, st["folder"], st["hash"])
    return dict(status(cfg_path), taken=True)
