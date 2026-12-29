"""Profil için ortak klasör (kullanıcı, 2026-12-25: "configlerde ortak klasore kopyalayayim ve buradan alabilsin
bilgisayarlar eger boyle bir ortak alan tanimlanmis ise").

Klasör: <ortak klasör>/kovmate-profile/
  common_config.toml   bütün bilgisayarların ortak profili; "Al" yalnız bunu uygular
  config_<Ad>.toml     her bilgisayarın kendi dosyası. Diğer bilgisayarlar yalnız kendilerindeki kopyasını, sorarak,
                       yeniler (oradaki ayarlar bu bilgisayarın çalışmasını değiştirmez). Diğer bilgisayarın
                       dosyası burada hazırlandıysa ve klasörde yoksa o da gönderilir; orada sorularak alınır
Klasör: <ortak klasör>/kovmate-export/   elle aktarılan dosyalar (ayarlar, tanı, günlük); var olanın üstüne yazılmaz

Ortak klasör bütün özelliklerde tek ayardır: bu bilgisayarın settings.json'ındaki shared_folder (uçan pano aynı klasörün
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
    return kovmate_shared.folder_of(_core().app_settings(os.path.dirname(os.path.abspath(cfg_path)), cfg_path)) or ""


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


def _read_folder(folder):
    """Klasördeki yapılandırma dosyaları: {ad: metin}."""
    base = kovmate_update.folder_path(folder)
    if not os.path.isdir(base):
        raise ProfileError(T("Klasör açılamadı: {0}").format(base))
    p = os.path.join(base, SUBDIR)
    if not os.path.isdir(p):
        return {}
    core = _core()
    names = [n for n in os.listdir(p) if n == core.SHARED_FILE or core.is_config_file(n)]
    return {n: t for n in sorted(names) for t in [_read(os.path.join(p, n))] if t is not None}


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
             "layout": (T("Hazır monitör düzeni"), "name"), "hotkey": (T("Kısayol"), "keys"),
             "zone": (T("Bölge"), "name"), "screen": (T("Ekran"), "monitor")}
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
            was = len(out)
            out += [T("{0}: silinmiş").format(title(n, xs[n])) for n in xs if n not in ys]
            out += [T("{0}: yeni").format(title(n, ys[n])) for n in ys if n not in xs]
            out += ["%s: %s" % (title(n, ys[n]), fields(xs[n], ys[n])) for n in ys if n in xs and xs[n] != ys[n]]
            if len(out) == was:                     # sıra ya da aynı adlı öğeler
                out.append(T("{0}: değişti").format(label))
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


# ---------------------------------------------------------------------------
# durum, gönder, al
# ---------------------------------------------------------------------------

def _look(cfg_path):
    """Klasörü okur: durum sözlüğü ve metinler (buradaki ortak, klasördeki ortak, buradaki kendi, klasördeki kendi,
    gönderilecekler {ad: metin}; ortak dosya bunlarda yoktur)."""
    S, core = _setup(), _core()
    d = os.path.dirname(os.path.abspath(cfg_path))
    folder, own_name = find_folder(cfg_path), os.path.basename(cfg_path)
    local = core.local_settings(d)
    st = {"ok": True, "folder": folder, "auto": bool(local.get("profile_autosend")), "state": "none"}
    if not folder:
        return st, None
    mine, own = _read(os.path.join(d, core.SHARED_FILE)), _read(cfg_path)
    if mine is None or own is None:
        st["state"] = "unsaved"
        return st, None
    there = _on_folder(_read_folder, folder)
    own_name = _own_name(mine, own, own_name)
    remote, backup = there.get(core.SHARED_FILE), there.get(own_name)
    prepared = _prepared(local, folder, own, backup, mine)
    if prepared:
        st["prepared"] = prepared
    elif backup is not None and S.sem_hash(backup) == S.sem_hash(own):
        _own_synced(d, local, folder, S.sem_hash(own))
    out, st["files"], updates = {}, [], []
    if not prepared and _differs(backup, own):
        out[own_name] = own
    st["files"].append({"name": own_name, "own": True, "state": "prepared" if prepared else "send" if own_name in out else "same"})
    for name, who in _others(mine, own_name):
        text = _read(os.path.join(d, name))
        if text is None:
            if who.endswith(tuple(" (%s)" % q for q in core.SYSTEMS.values())) and there.get(name) is None:
                continue                # çift açılışlı bilgisayarın hiç kurulmamış öteki sistemi
            state = "missing"
        elif not _differs(there.get(name), text):
            state = "same"
        elif there.get(name) is None or _by_me(there[name]) and _by_me(text):
            state, out[name] = "send", text
        elif _rev(there[name]) > _rev(text) and S.sem_hash(there[name]) is not None:
            # o bilgisayarda değişmiş (kullanıcı: "daha guncel olani ... kkullaniciyi yeni dosya var al demesi gerekmiyor mu?")
            state, stamp = "update", kovmate_history.parse_stamp(there[name])
            updates.append({"name": name, "computer": who, "hash": S.sem_hash(there[name]), "writer": _who(stamp, mine), "date": stamp.get("date"),
                            "rev": [_rev(text), _rev(there[name])], "changes": shared_diff(text, there[name])})
        else:
            state = "theirs"
        st["files"].append({"name": name, "computer": who, "state": state})
    if updates:
        st["updates"] = updates
    st["backup_old"] = own_name in out
    texts = (mine, remote, own, backup, out, there)
    if remote is None:
        st["state"] = "empty"
    else:
        h_mine, h_there = S.sem_hash(mine), S.sem_hash(remote)
        if h_there is None:
            raise ProfileError(T("Ortak klasördeki common_config.toml okunamadı; dosya bozuk olabilir."))
        synced = local.get("profile_synced") or {}
        base = synced.get("hash") if synced.get("folder") == folder else None
        stamp = kovmate_history.parse_stamp(remote) or {}
        st.update(hash=h_there, writer=_who(stamp, remote, mine), date=stamp.get("date"))
        if h_mine == h_there:
            st["state"] = "same"
            if base != h_there:
                _synced(d, folder, h_there)
        else:
            st["state"] = "ahead" if base == h_there else "new" if base == h_mine else "conflict"
            st["changes"] = shared_diff(remote, mine) if st["state"] == "ahead" else shared_diff(mine, remote)
    st["files"].insert(0, {"name": core.SHARED_FILE,
                           "state": {"empty": "send", "ahead": "send", "same": "same"}.get(st["state"], "newer")})
    return st, texts


def _differs(a, b):
    return a is None or kovmate_history.body_hash(a) != kovmate_history.body_hash(b)


def _rev(text):
    return (kovmate_history.parse_stamp(text) or {}).get("rev") or 0


def _by_me(text):
    """Dosyayı en son bu bilgisayar mı yazdı (damgadaki kimlik)."""
    return kovmate_history.by_me(kovmate_history.parse_stamp(text))


def _who(stamp, *shared):
    """Dosyayı yazan bilgisayarın adı. Eski damgalarda ağ adı yazar: kanalından yapılandırmadaki adı bulunur."""
    if not stamp.get("id"):
        for text in shared:
            for c in _setup().parse_config_text(text).get("computer") or [] if text else ():
                if c.get("name") and str(c.get("channel")) == stamp.get("channel"):
                    return c["name"]
    return stamp.get("writer")


def _others(shared, own_name):
    """Ortak yapılandırmadaki diğer bilgisayarlar: (dosya adı, bilgisayar adı)."""
    S = _setup()
    cs = [c for c in S.parse_config_text(shared).get("computer") or [] if c.get("name")]
    return [(n, c["name"] + (" (%s)" % _core().SYSTEMS[q] if q else "")) for c in cs
            for q in (_core().SYSTEMS if S.is_dual(c) else [None]) for n in [S.computer_file({"computers": cs}, dict(c, sys=q))] if n != own_name]


def _own_name(shared, own, name):
    """Bu bilgisayarın dosyasının klasördeki adı. Çift açılışta çalışan sistemin adı eklidir; dosya burada henüz eski
    adıyla duruyor olabilir (ad, sonraki kaydetmede değişir)."""
    S = _setup()
    cs = [c for c in S.parse_config_text(shared).get("computer") or [] if c.get("name")]
    me = next((c for c in cs if c.get("channel") == kovmate_history.text_channel(own)), None)
    return S.computer_file({"computers": cs}, dict(me, sys=S.default_os_name())) if S.is_dual(me) else name


def _prepared(local, folder, own, backup, shared):
    """Klasördeki dosya bu bilgisayar için başka bilgisayarda hazırlanmışsa özeti, değilse None. Burada daha önce
    alınmış, gönderilmiş ya da istenmemiş hâl (profile_own_synced) yeni sayılmaz."""
    S = _setup()
    stamp = kovmate_history.parse_stamp(backup) if backup is not None else None
    if not stamp or _by_me(backup):
        return None
    h, seen = S.sem_hash(backup), local.get("profile_own_synced") or {}
    if h is None or h == S.sem_hash(own) or seen == {"folder": folder, "hash": h}:
        return None
    return {"hash": h, "writer": _who(stamp, shared), "date": stamp.get("date"), "changes": shared_diff(own, backup)}


def _synced(d, folder, h):
    _core().set_local_settings(d, profile_synced={"folder": folder, "hash": h})


def _own_synced(d, local, folder, h):
    v = {"folder": folder, "hash": h}
    if local.get("profile_own_synced") != v:
        _core().set_local_settings(d, profile_own_synced=v)


def status(cfg_path):
    return _look(cfg_path)[0]


def _record(d, text, why, name=None):
    try:
        kovmate_history.History(cfg_dir=d).record("config" if name else "common", text, why, name=name)
    except OSError as e:
        raise ProfileError(T("Yedek alınamadı, hiçbir şey değiştirilmedi: {0}").format(e))


def send(cfg_path, replace=None):
    """Kaydedilmiş profili klasöre yazar. Klasörde burada henüz alınmamış bir profil varsa yazmaz; kullanıcı onun
    yerine buradakini seçtiyse `replace` gördüğü profilin imzasıdır (o arada değişmişse yine yazılmaz).
    Diğer bilgisayarın dosyası yalnız klasörde yoksa ya da oradakini de bu bilgisayar hazırladıysa yazılır."""
    core, d = _core(), os.path.dirname(os.path.abspath(cfg_path))
    st, texts = _look(cfg_path)
    if texts is None:
        raise ProfileError(T("Ortak klasör tanımlı değil.") if st["state"] == "none" else T("Önce yapılandırmayı kaydedin."))
    mine, remote, own, _, files, _ = texts
    if st["state"] in ("new", "conflict"):
        if replace != st["hash"]:
            return dict(st, ok=False)
        _record(d, remote, T("ortak klasördeki yapılandırma (yerine bu bilgisayardaki gönderilmeden önce)"))
    if st["state"] != "same":
        files[core.SHARED_FILE] = mine
    _on_folder(_write_folder, st["folder"], files)
    _synced(d, st["folder"], _setup().sem_hash(mine))
    return status(cfg_path)


def keep_own(cfg_path, seen):
    """Bu bilgisayar için hazırlanan dosya istenmedi: geçmişe alınır, klasörde yerine buradaki geçer."""
    d, name = os.path.dirname(os.path.abspath(cfg_path)), os.path.basename(cfg_path)
    st, texts = _look(cfg_path)
    if texts is None or (st.get("prepared") or {}).get("hash") != seen:
        return dict(st, ok=False)
    own, backup = texts[2:4]
    _record(d, backup, T("ortak klasörde bu bilgisayar için hazırlanan (alınmadı)"), name)
    _on_folder(_write_folder, st["folder"], {_own_name(texts[0], own, name): own})
    _own_synced(d, {}, st["folder"], _setup().sem_hash(own))
    return status(cfg_path)


def take(cfg_path, seen=None, own_seen=None, others=None):
    """Klasördekini bu bilgisayara uygular: `seen` kullanıcının onayladığı ortak profilin, `own_seen` bu bilgisayar için
    hazırlanan dosyanın imzası, `others` diğer bilgisayarların yenilenmiş dosyaları {ad: imza}; verilmeyen alınmaz."""
    S, core, d = _setup(), _core(), os.path.dirname(os.path.abspath(cfg_path))
    st, texts = _look(cfg_path)
    others = others or {}
    if texts is None or texts[1] is None and not (own_seen or others):
        raise ProfileError(T("Ortak klasörde yapılandırma yok."))
    mine, remote, own, backup, _, there = texts
    if st["state"] == "same" and not (own_seen or others):
        return dict(st, taken=False)
    if seen and seen != st.get("hash") or own_seen and own_seen != (st.get("prepared") or {}).get("hash") or not (seen or own_seen or others) \
            or not set(others.items()) <= {(u["name"], u["hash"]) for u in st.get("updates") or []}:
        return dict(st, ok=False)
    ok, out = S.check_text(backup if own_seen else own, remote if seen else mine)
    for n in others if ok else ():
        ok, out = S.check_text(there[n], remote if seen else mine, here=False)
        if not ok:
            break
    if not ok:
        return dict(st, ok=False, check=out)
    name = os.path.basename(cfg_path)
    todo = ([(mine, remote, core.SHARED_FILE, None)] if seen else []) + ([(own, backup, name, name)] if own_seen else []) \
        + [(_read(os.path.join(d, n)), there[n], n, n) for n in others]
    for old, _new, _file, n in todo:
        _record(d, old, T("ortak klasörden almadan önce"), n)
    for _old, new, file, n in todo:
        _write(os.path.join(d, file), new)
        try:
            _record(d, new, T("ortak klasörden alındı"), n)
        except ProfileError:      # uygulandı; eski hâlin yedeği yukarıda alındı
            pass
    if seen:
        _synced(d, st["folder"], st["hash"])
    if own_seen:
        core.set_local_settings(d, channel=kovmate_history.text_channel(backup))
    return dict(status(cfg_path), taken=True)


def folder_files(cfg_path):
    """Klasördeki bütün yapılandırma dosyaları {ad: metin}: yapılandırması olmayan bilgisayarda ilk kurulum için."""
    folder = find_folder(cfg_path)
    if not folder:
        raise ProfileError(T("Ortak klasör tanımlı değil."))
    files = _on_folder(_read_folder, folder)
    if not any(_core().is_config_file(n) for n in files):
        raise ProfileError(T("Ortak klasörde yapılandırma yok. Önce diğer bilgisayarda “Ortak klasöre gönder”e basın."))
    return files
