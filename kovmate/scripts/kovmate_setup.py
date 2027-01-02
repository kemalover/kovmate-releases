"""kovmate ayar uygulaması.

`kovmate setup` bu bilgisayarda yalnız 127.0.0.1 üzerinden erişilen küçük bir sunucu
başlatır ve tarayıcıda ayar sayfasını (setup_ui.html) açar.

Sayfa tüm düzeni (bilgisayarlar, monitörler, bağlantılar, durumlar, geçiş bölgeleri,
kısayollar, Hızlı Geçiş tuşları) tek bir modelde tutar. Bu dosya:
  - mevcut config_<Ad>.toml dosyalarını modele çevirir (içe aktarma),
  - modelden her bilgisayar için açıklamalı config_<Ad>.toml üretir,
  - üretilen config'i servisin kendi denetimiyle (check) doğrular,
  - bu bilgisayarın config'ini kaydeder (eskisi config_<Ad>.toml.bak olur).
"""

import contextlib
import copy
import datetime
import hashlib
import io
import json
import logging
import os
import platform
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlparse

import kovmate as core
import kovmate_history
from kovmate import T
try:
    import kovmate_i18n
except ImportError:          # dil dosyaları yoksa yalnız Türkçe
    kovmate_i18n = None

try:
    import kovmate_update
except ImportError:  # pragma: no cover
    kovmate_update = None

try:
    import kovmate_monitor
except ImportError:  # pragma: no cover
    kovmate_monitor = None

try:
    import kovmate_clipboard
except ImportError:  # pragma: no cover
    kovmate_clipboard = None
try:
    import kovmate_shared
except ImportError:  # pragma: no cover
    kovmate_shared = None

try:
    import kovmate_profile
except ImportError:  # pragma: no cover
    kovmate_profile = None

MODEL_VERSION = 1
HERE = os.path.dirname(os.path.abspath(__file__))
UI_FILE = (kovmate_i18n.data_file("setup_ui.html") if kovmate_i18n
           else os.path.join(HERE, "setup_ui.html"))

# [general] alanları: (anahtar, varsayılan, açıklama). Sıra, üretilen dosyadaki sıradır.
# Bilgisayara özel olanlar config_<Ad>.toml'a, ortak olanlar common_config.toml'a yazılır.
LOCAL_GENERAL_FIELDS = [
    ("backend", "auto", "imleç kaynağı: auto | gnome | x11 | hyprland | windows"),
    ("poll_ms", 30, "imleç sorgulama aralığı (ms)"),
    ("dwell_ms", 250, "imleç bölgede bu kadar ms kalırsa geçiş (kazara geçişi önler)"),
    ("cooldown_ms", 1500, "iki geçiş arası en az süre (ms)"),
    ("switch_when_locked", True, "ekran kilitliyken bölge ve kısayollarla geçiş yapılsın mı"),
    ("follow_keyboard_target", None, "klavye takibinde farenin önce gideceği kanal"),
    ("clipboard", None, 'uçan pano bu bilgisayarda: "off" | "both" (gönder ve al) | "send" | "receive"'),
]
SHARED_GENERAL_FIELDS = [
    ("quick_switch_mode", "control",
     '"native": tuşlar klavyeyi kendisi geçirir; "control": servis yakalar, '
     'klavye + fare birlikte geçer'),
    ("quick_switch_devices", ["keyboard", "mouse"], "control modunda birlikte geçecek cihazlar"),
    ("follow_keyboard", False, "Hızlı Geçiş tuşuyla klavye geçince fare de peşinden gitsin"),
    ("devices_follow_displays", None, "bu bilgisayara bağlı monitörlerin hepsi başka bilgisayara "
     "geçince klavye ve fare de geçsin (varsayılan true)"),
    ("follow_mouse", None, "fare kendi kanal düğmesiyle geçince monitör ve klavye de onu izlesin "
     "(varsayılan true)"),
    ("safe_targets", None, "kovmate'in hiç görülmediği bilgisayara otomatik geçişler (kenar, monitör kalmayınca) "
     "klavye ve fareyi götürmesin (varsayılan true)"),
    ("mouse_switch_button", None, 'farenin bu düğmesine basınca sıradaki bilgisayara geçilir: '
     '"none" | "gesture" (başparmak hareket düğmesi) | tuş kodu, ör. 0x00C3'),
    ("clipboard_send", None, 'uçan pano: "key" = kısayolla kopyala ve gönder / ortak alandan yapıştır, '
     '"auto" = her kopya gönderilir, geçişte panoya alınır'),
    ("clipboard_send_keys", None, 'uçan pano: kopyala ve gönder kısayolları (varsayılan ["Ctrl+Alt+C", "Ctrl+Alt+Shift+C"])'),
    ("clipboard_paste_keys", None, 'uçan pano: ortak alandan yapıştır kısayolları (varsayılan ["Ctrl+Alt+V", "Ctrl+Alt+Shift+V"])'),
    ("clipboard_max_chars", None, "uçan panoda en uzun metin (karakter, varsayılan 20000)"),
    ("clipboard_max_age", None, "gelen metin kaç dakika içinde kendiliğinden panoya alınsın (varsayılan 30)"),
    ("clipboard_history", None, "uçan pano geçmişinde tutulan kayıt (bütün bilgisayarlarda toplam, varsayılan 20)"),
    ("clipboard_encrypt", None, "uçan pano kayıtları şifrelensin (her bilgisayarda aynı parola girilir)"),
]
GENERAL_FIELDS = LOCAL_GENERAL_FIELDS + SHARED_GENERAL_FIELDS
DEVICE_FIELDS = [
    ("receiver", "auto", 'auto | "bolt" | "unifying" | "/dev/hidraw3"'),
    ("keyboard", "auto", "auto | slot numarası (1..6) | ad parçası, ör. \"Keys\""),
    ("mouse", "auto", "auto | slot numarası | ad parçası, ör. \"Mouse\""),
    ("devices", ["keyboard", "mouse"], "bölgelerde varsayılan olarak geçirilecek cihazlar"),
]
GENERAL_KEYS = {k for k, _, _ in GENERAL_FIELDS}
SHARED_KEYS = set(core.SHARED_GENERAL)
# 2.1-rc30: bilgisayara özel değeri olabilen ortak ayarlar (Davranış tablosu)
SHARED_ONLY = SHARED_KEYS - set(core.OVERRIDABLE_GENERAL)
DEVICE_KEYS = {k for k, _, _ in DEVICE_FIELDS}
KNOWN_TABLES = {"general", "devices", "zone", "hotkey", "display", "layout", "quick_switch",
                "computer", "screen", "update"}

CORNERS = ("top-left", "top-right", "bottom-left", "bottom-right")
EDGES = ("left", "right", "top", "bottom")
SCREEN_W, SCREEN_H = 1920, 1080


class SetupError(ValueError):
    pass


# ---------------------------------------------------------------------------
# Model
# ---------------------------------------------------------------------------

def new_model():
    return {
        "version": MODEL_VERSION,
        "computers": [],        # [{channel, name, os, enabled, screens, zones, general, devices, extra}]
        "monitors": [],         # [{name, match, model, inputs {kanal: giriş}, force, desk {x,y,w,h}}]
        "layouts": [],          # [{name, displays {monitör: kanal}}]
        "hotkeys": [],          # [{keys, target, displays, layout, devices}]
        "quick_switch": {},      # {"1": {displays, layout, repeat_displays, repeat_layout}}
        "display_force": False,
        "shared_general": {},   # quick_switch_mode, quick_switch_devices, follow_keyboard, ...
        "shared_stamp": None,   # common_config.toml'un son kaydedilen/okunan damgası
        "shared_hash": None,    # ve içerik imzası
    }


def default_os_name():
    if core.IS_WINDOWS:
        return "windows"
    return "linux"


_OS_DETAIL = None


def os_detail():
    """(ad ve sürüm, derleme) — Hakkında sayfası için (2.1-rc50, kullanıcı: "sadece windows veya ubuntu olarak
    gorunmesin. Surum ve build numaralarida cikabilir"). Windows: ("Windows 11 Pro 24H2", "26100.4061");
    Linux: ("Ubuntu 26.04 LTS", çekirdek sürümü). Okunamayan bölüm boş kalır."""
    global _OS_DETAIL
    if _OS_DETAIL is None:
        try:
            _OS_DETAIL = _windows_detail() if core.IS_WINDOWS else _linux_detail()
        except Exception:
            _OS_DETAIL = (" ".join(x for x in (platform.system(), platform.release()) if x), "")
    return _OS_DETAIL


def _windows_detail():
    import winreg
    v = {}
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion") as k:
        for name in ("ProductName", "DisplayVersion", "ReleaseId", "CurrentBuildNumber", "UBR"):
            try:
                v[name] = str(winreg.QueryValueEx(k, name)[0]).strip()
            except OSError:
                v[name] = ""
    build = v["CurrentBuildNumber"]
    name = v["ProductName"] or "Windows"
    if build.isdigit() and int(build) >= 22000:      # Windows 11'de de ProductName "Windows 10 …" yazar
        name = name.replace("Windows 10", "Windows 11", 1)
    # DisplayVersion 20H2'den beri var; daha eskilerde ReleaseId (ör. 1809)
    ver = v["DisplayVersion"] or v["ReleaseId"]
    return (name + (" " + ver if ver else ""), build + ("." + v["UBR"] if build and v["UBR"] else ""))


def _linux_detail(path="/etc/os-release"):
    v = {}
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                key, eq, val = line.strip().partition("=")
                if eq:
                    v[key] = val.strip("\"'")
    except OSError:
        pass
    return (v.get("PRETTY_NAME") or v.get("NAME") or "Linux", platform.release())


def default_computer_name(os_name):
    if os_name == "windows":
        return "Windows"
    try:
        with open("/etc/os-release", encoding="utf-8") as f:
            for line in f:
                if line.startswith("NAME="):
                    return line.split("=", 1)[1].strip().strip('"').split()[0] or "Linux"
    except OSError:
        pass
    return "Linux"


def new_computer(channel, name=None, os_name="unknown", enabled=True):
    return {
        "channel": int(channel),
        "name": name or T('Bilgisayar {0}').format(channel),
        "os": os_name,
        "form_factor": "desktop",   # "desktop" | "laptop" (dizüstü: ek denetimler, 2.1)
        "enabled": bool(enabled),
        "screens": [],          # [{monitor, mirror, x, y, w, h, primary}] bu bilgisayarın masaüstü
        "zones": [],
        "general": {},
        "devices": {},
        "extra": {},
        "local_hotkeys": [],    # yalnız bu bilgisayarda geçerli kısayollar
        "stamp": None,          # bu bilgisayarın config_<Ad>.toml'unun bilinen son damgası
        "base_hash": None,      # ve içerik imzası (içe aktarılan / kaydedilen hâl)
        "export_stamp": None,   # başka bilgisayar için hazırlanan dosyanın damgası
    }


# ---------------------------------------------------------------------------
# çift açılış: bilgisayarın modelinde o an seçili sistemin (sys) yapılandırması durur, ötekininki parked[sistem]'dedir
# ---------------------------------------------------------------------------
LOCAL_PARTS = {"screens": list, "screens_guess": bool, "zones": list, "general": dict, "devices": dict, "extra": dict, "local_hotkeys": list,
               "stamp": None, "base_hash": None, "base_sem": None, "export_stamp": None, "file": None}


def is_dual(comp):
    return (comp or {}).get("os") == core.DUAL_OS


def use_system(comp, system):
    """Bilgisayarın modelinde o işletim sisteminin yapılandırmasını öne alır."""
    if not is_dual(comp) or system not in core.SYSTEMS or comp.get("sys") == system:
        return
    parked = comp.setdefault("parked", {})
    if comp.get("sys"):
        parked[comp["sys"]] = {k: comp.get(k) for k in LOCAL_PARTS}
    new = parked.pop(system, {})
    for k, empty in LOCAL_PARTS.items():
        v = new.get(k)
        comp[k] = v if v is not None else empty() if empty else None
    comp["sys"] = system


def set_os(comp, os_name, system=None):
    """İşletim sistemini yazar. Çift açılışa geçince eldeki yapılandırma system'in (yoksa eski işletim sisteminin) olur."""
    if os_name == comp.get("os") and (is_dual(comp) or "sys" not in comp):
        return
    if os_name == core.DUAL_OS:
        old = comp.get("os")
        comp["os"], comp["parked"] = os_name, {}
        comp["sys"] = system or (old if old in core.SYSTEMS else "linux")
        return
    use_system(comp, os_name)
    comp["os"] = os_name
    comp.pop("sys", None)
    comp.pop("parked", None)


@contextlib.contextmanager
def on_system(comp, system):
    """Kısa süre öteki sistemin yapılandırmasıyla çalışır (dosyası üretilirken, okunurken)."""
    prev = comp.get("sys")
    use_system(comp, system)
    try:
        yield comp
    finally:
        use_system(comp, prev)


def systems(comp):
    """Bilgisayarın yapılandırmaları: [None] ya da çift açılışta [seçili sistem, dosyası bilinen öteki sistem]."""
    if not is_dual(comp):
        return [None]
    return [comp.get("sys")] + [q for q, v in sorted((comp.get("parked") or {}).items())
                                if v.get("base_hash") or v.get("stamp") or v.get("zones")]


def find_computer(model, channel):
    for c in model["computers"]:
        if int(c["channel"]) == int(channel):
            return c
    return None


def ensure_computer(model, channel, **kw):
    c = find_computer(model, channel)
    if c is None:
        c = new_computer(channel, **kw)
        model["computers"].append(c)
        model["computers"].sort(key=lambda c: c["channel"])
    return c


def input_text(v):
    """Config'teki giriş değerini modeldeki metne çevirir: 0x11 -> 'hdmi1'."""
    if isinstance(v, str):
        return v
    if kovmate_monitor:
        for alias in ("dp1", "dp2", "hdmi1", "hdmi2", "usbc", "vga1", "vga2", "dvi1", "dvi2"):
            if kovmate_monitor.INPUT_ALIASES.get(alias) == v:
                return alias
    return f"0x{int(v):02X}"


def find_monitor(model, name):
    for m in model["monitors"]:
        if m["name"] == name:
            return m
    return None


def screen_tuples(computer):
    return [(int(s["x"]), int(s["y"]), int(s["w"]), int(s["h"])) for s in computer["screens"]]


def screen_names(computer):
    """{monitör adı: dikdörtgen}: ekran düzeninde monitörü seçilmiş ekranlar."""
    return {s["monitor"]: t for s, t in zip(computer["screens"], screen_tuples(computer)) if s.get("monitor")}


def primary_index(computer):
    for i, s in enumerate(computer["screens"]):
        if s.get("primary"):
            return i
    for i, s in enumerate(computer["screens"]):
        if int(s["x"]) == 0 and int(s["y"]) == 0:
            return i
    return 0


# ---------------------------------------------------------------------------
# config -> model (içe aktarma)
# ---------------------------------------------------------------------------

def sem_hash(text):
    """Dosyanın AYAR içeriğinin imzası: açıklamalar, damga, boşluklar
    sayılmaz. Yalnız açıklaması değişen (ör. sürüm satırı) dosya "değişmemiş" kabul edilir. Dosyada kalmış
    eski uygulama ayarları (dil, güncelleme, ortak klasör) da sayılmaz."""
    try:
        data = parse_config_text(text)
    except SetupError:
        return None
    if isinstance(data.get("general"), dict):          # dosya adından da bilinir; yalnız bunun yazılması değişiklik değildir
        data["general"].pop("this_os", None)
    raw = json.dumps(data, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]


def parse_config_text(text):
    """Dosyanın içeriği. Eski sürümlerin dosyada tuttuğu uygulama ayarları alınmaz (core.move_app_settings taşır)."""
    data = _raw_config(text)
    if isinstance(data.get("general"), dict):
        data["general"] = {k: v for k, v in data["general"].items() if k not in core.APP_KEYS + core.RETIRED_GENERAL}
    return data


def _raw_config(text):
    text = text.lstrip("﻿")
    try:
        return core.flat_update(core.tomllib.loads(text) if core.tomllib is not None else core._mini_toml_loads(text))
    except Exception as e:
        raise SetupError(T('yapılandırma okunamadı: {0}').format(e))


def _old_app_keys(text):
    """Dosyada eski sürümden kalmış uygulama ayarı var mı? (varsa sonraki Kaydet'te dosya yeniden yazılır)"""
    g = _raw_config(text).get("general")
    return isinstance(g, dict) and any(k in g for k in core.APP_KEYS)


def _guess_screens(model, computer, zone_cfgs):
    """Bu bilgisayarın masaüstündeki ekranlar bilinmiyorsa tahmin eder: o kanala girişi olan
    monitörler masadaki sırayla yan yana. Tam bir monitör alanını kaplayan ve tek monitör
    geçiren bir bölge, o monitörün yerini sabitler (ör. x = -1920 -> sol monitör)."""
    ch = str(computer["channel"])
    mons = [m for m in sorted(model["monitors"], key=lambda m: (m["desk"]["x"], m["desk"]["y"]))
            if ch in m["inputs"]]
    if not mons:
        return [{"monitor": None, "x": 0, "y": 0, "w": SCREEN_W, "h": SCREEN_H, "primary": True}]
    pinned = {}
    for z in zone_cfgs:
        if z.get("type") == "rect" and len(z.get("displays") or []) == 1:
            try:
                w, h = int(z["w"]), int(z["h"])
                x, y = int(z["x"]), int(z["y"])
            except (KeyError, TypeError, ValueError):
                continue
            name = z["displays"][0]
            if (w, h) == (SCREEN_W, SCREEN_H) and any(m["name"] == name for m in mons):
                pinned.setdefault(name, (x, y))
    screens, used = [], set()
    for name, (x, y) in pinned.items():
        screens.append({"monitor": name, "x": x, "y": y, "w": SCREEN_W, "h": SCREEN_H})
        used.add((x, y))
    x = 0
    for m in mons:
        if m["name"] in pinned:
            continue
        while any(sx == x and sy == 0 for sx, sy in used):
            x += SCREEN_W
        screens.append({"monitor": m["name"], "x": x, "y": 0, "w": SCREEN_W, "h": SCREEN_H})
        used.add((x, 0))
        x += SCREEN_W
    screens.sort(key=lambda s: (s["x"], s["y"]))
    for s in screens:
        s["primary"] = s["x"] == 0 and s["y"] == 0
    if not any(s["primary"] for s in screens):
        screens[0]["primary"] = True
    return screens


def _short_span(a_px, b_px, start, length):
    """Piksel aralığını, build_zones ile aynı pikselleri veren en kısa ondalıklara çevirir."""
    def fit(a_px, f, conv):
        for d in (2, 3, 4, 5, 6):
            for cand in sorted({round(f, d), round(f + 10 ** -d, d), round(f - 10 ** -d, d)},
                               key=lambda c: abs(c - f)):
                if 0.0 <= cand <= 1.0 and conv(cand) == a_px:
                    return cand
        return round(f, 6)
    s0 = fit(a_px, (a_px - start) / length, lambda c: start + int(length * c))
    s1 = fit(b_px, (b_px - start) / length, lambda c: start + int(round(length * c)))
    return [s0, s1]


def classify_zone(rect, screens):
    """Mutlak dikdörtgeni bir ekranın köşesi / kenarı / tamamı olarak tanımlar."""
    x0, y0, x1, y1 = rect
    w, h = x1 - x0, y1 - y0
    for i, (sx, sy, sw, sh) in enumerate(screens):
        if (x0, y0, w, h) == (sx, sy, sw, sh):
            return {"kind": "area", "screen": i}
    for i, (sx, sy, sw, sh) in enumerate(screens):
        if w == h and w <= 200:
            for c in CORNERS:
                cx = sx if "left" in c else sx + sw - w
                cy = sy if "top" in c else sy + sh - h
                if (x0, y0) == (cx, cy):
                    return {"kind": "corner", "screen": i, "corner": c, "size": w}
        for e in EDGES:
            if e in ("left", "right"):
                ex = sx if e == "left" else sx + sw - w
                if x0 == ex and w <= 100 and sy <= y0 and y1 <= sy + sh and h > w:
                    return {"kind": "edge", "screen": i, "edge": e, "thickness": w,
                            "span": _short_span(y0, y1, sy, sh)}
            else:
                ey = sy if e == "top" else sy + sh - h
                if y0 == ey and h <= 100 and sx <= x0 and x1 <= sx + sw and w > h:
                    return {"kind": "edge", "screen": i, "edge": e, "thickness": h,
                            "span": _short_span(x0, x1, sx, sw)}
    cx, cy = (x0 + x1) // 2, (y0 + y1) // 2
    scr = next((i for i, (sx, sy, sw, sh) in enumerate(screens)
                if sx <= cx < sx + sw and sy <= cy < sy + sh), None)
    return {"kind": "rect", "screen": scr, "rect": [x0, y0, w, h]}


def bound_zone(z, computer):
    """Masaüstüne ya da adıyla bir monitöre bağlı bölge -> model (desktop | screen | monitor); değilse None.
    monitor: ekran düzeninde olmayan (şimdi takılı olmayan) monitörün adı."""
    typ, place = z.get("type", "edge"), core.zone_place(z.get("monitor"))
    if typ == "rect" or place is None:
        return None
    mz = {"kind": typ, "screen": None}
    if typ == "corner":
        mz.update(corner=z["corner"], size=max(1, int(z.get("size", 10))))
    elif typ == "edge":
        mz.update(edge=z["edge"], thickness=max(1, int(z.get("thickness", 2))),
                  span=[float(v) for v in z.get("span", [0.0, 1.0])])
    if place == "desktop":
        mz["desktop"] = True
    else:
        mz["screen"] = next((i for i, s in enumerate(computer["screens"]) if s.get("monitor") == place), None)
        if mz["screen"] is None:
            mz["monitor"] = place
    return mz


def zones_from_config(zone_cfgs, computer, defaults):
    screens = screen_tuples(computer)
    out = []
    for i, z in enumerate(zone_cfgs):
        try:
            mz = bound_zone(z, computer)
            names = dict(screen_names(computer))
            if mz and mz.get("monitor"):
                names[mz["monitor"]] = (0, 0, SCREEN_W, SCREEN_H)        # yalnız denetim için
            built = core.build_zones([z], screens, defaults, primary_index(computer), names)[0]
        except (KeyError, ValueError, TypeError) as e:
            raise SetupError(T("bölge '{0}': {1}").format(z.get('name', i + 1), e))
        if mz is None:
            mz = classify_zone(built.rect, screens)
            if mz["kind"] != "rect":
                mz["legacy"] = True       # göreli ad ya da koordinatla yazılmış: seçilene dek öyle kalır
        mz.update({
            "name": z.get("name", f"Bölge {i + 1}"),
            "target": z.get("target_channel"),
            "displays": list(z.get("displays") or []),
            "layout": z.get("layout"),
            "devices": list(z["devices"]) if "devices" in z else None,
            "dwell_ms": z.get("dwell_ms"),
            "no_screen": z.get("no_screen") if z.get("no_screen") in NO_SCREEN else None,
        })
        out.append(mz)
    return out


def _hk_from_cfg(h):
    return {"keys": h.get("keys", ""), "target": h.get("target_channel"),
            "displays": list(h.get("displays") or []), "layout": h.get("layout"),
            "devices": list(h["devices"]) if "devices" in h else None,
            "no_screen": h.get("no_screen") if h.get("no_screen") in NO_SCREEN else None}


def _monitor_entry(model, d):
    dname = str(d.get("name", "")).strip()
    m = find_monitor(model, dname)
    if m is None:
        n = len(model["monitors"])
        m = {"name": dname, "match": "", "model": "", "inputs": {}, "force": None,
             "desk": {"x": n * SCREEN_W, "y": 0, "w": SCREEN_W, "h": SCREEN_H}}
        model["monitors"].append(m)
    m["match"] = str(d.get("match", m["match"]))
    if d.get("model"):
        m["model"] = str(d["model"])
    desk = d.get("desk")
    if isinstance(desk, dict) and all(k in desk for k in ("x", "y", "w", "h")):
        m["desk"] = {k: int(desk[k]) for k in ("x", "y", "w", "h")}
    for k, v in (d.get("inputs") or {}).items():
        m["inputs"][str(int(k))] = input_text(v)
    if "force" in d:
        m["force"] = bool(d["force"])
    return m


def _set_enabled(model, channels):
    if channels is None:
        return
    active = {int(c) for c in channels}
    for c in sorted(active):
        if 1 <= c <= 3:
            ensure_computer(model, c, enabled=True)
    for c in model["computers"]:
        c["enabled"] = c["channel"] in active


def import_shared(model, data, text=None):
    """common_config.toml'u modele uygular: ortak kısımlar dosyadakiyle DEĞİŞTİRİLİR."""
    g = dict(data.get("general", {}))
    sg = {}
    for k, v in g.items():
        if k == "display_force":
            model["display_force"] = bool(v)
        elif k in SHARED_KEYS and k != "channels":
            sg[k] = v
    model["shared_general"] = sg
    for c in data.get("computer", []):
        try:
            ch = int(c["channel"])
        except (KeyError, TypeError, ValueError):
            continue
        comp = ensure_computer(model, ch)
        if c.get("name"):
            comp["name"] = str(c["name"])
        if c.get("os"):
            set_os(comp, str(c["os"]))
        ff = str(c.get("form_factor") or "desktop").lower()
        comp["form_factor"] = ff if ff in core.FORM_FACTORS else "desktop"
        comp["primary"] = core.primary_of({"computer_defs": [c]}, c["channel"])
    old_desk = {m["name"]: m["desk"] for m in model["monitors"]}
    model["monitors"] = []
    for d in data.get("display", []):
        if str(d.get("name", "")).strip():
            m = _monitor_entry(model, d)
            if "desk" not in d and m["name"] in old_desk:
                m["desk"] = old_desk[m["name"]]
    model["layouts"] = [{"name": str(l["name"]),
                         "displays": {str(k): int(v) for k, v in (l.get("displays") or {}).items()},
                         "move_devices": l.get("move_devices", True) is not False}
                        for l in data.get("layout", []) if str(l.get("name", "")).strip()]
    model["hotkeys"] = [_hk_from_cfg(h) for h in data.get("hotkey", [])]
    model["quick_switch"] = {}
    for k, e in (data.get("quick_switch") or {}).items():
        model["quick_switch"][str(int(k))] = {
            "displays": list(e.get("displays") or []), "layout": e.get("layout"),
            "repeat_displays": list(e.get("repeat_displays") or []),
            "repeat_layout": e.get("repeat_layout"),
            "repeat_skip": e.get("repeat_skip") is True,
            "devices": list(e["devices"]) if isinstance(e.get("devices"), list) else None}
    _set_enabled(model, g.get("channels"))
    if text is not None:
        model["shared_stamp"] = kovmate_history.parse_stamp(text)
        model["shared_hash"] = kovmate_history.body_hash(text)
        model["shared_sem"] = sem_hash(text)


def _import_legacy_shared(model, data, ch, notes):
    """Tek dosya düzenindeki (v1.8 ve öncesi) config'in ortak kısımlarını modele EKLER."""
    general = data.get("general", {})
    if "display_force" in general:
        model["display_force"] = bool(general["display_force"])
    sg = model.setdefault("shared_general", {})
    for k in SHARED_KEYS - {"channels", "display_force"}:
        if k in general:
            if k in sg and sg[k] != general[k]:
                notes.append(T('{0}: bilgisayarlar arasında farklı ({1!r} / {2!r}); {3!r} korundu').format(k, sg[k], general[k], sg[k]))
            else:
                sg[k] = general[k]
    for d in data.get("display", []):
        if str(d.get("name", "")).strip():
            _monitor_entry(model, d)
    for lay in data.get("layout", []):
        lname = str(lay.get("name", "")).strip()
        if not lname:
            continue
        disp = {str(k): int(v) for k, v in (lay.get("displays") or {}).items()}
        old = next((x for x in model["layouts"] if x["name"] == lname), None)
        if old is None:
            model["layouts"].append({"name": lname, "displays": disp})
        elif old["displays"] != disp:
            old["displays"] = disp
            notes.append(T("yerleşim '{0}' bu yapılandırmadaki hâliyle güncellendi").format(lname))
    hks = [_hk_from_cfg(h) for h in data.get("hotkey", [])]
    if not model["hotkeys"]:
        model["hotkeys"] = hks
    elif hks and _hk_keyset(hks) != _hk_keyset(model["hotkeys"]):
        notes.append(T("kısayollar mevcut düzendekinden farklı; düzendekiler korundu"))
    # Hızlı Geçiş: N tuşunun "displays" ayarı N dışındaki bilgisayarlarda, "repeat_" ayarı
    # yalnız N bilgisayarında etkilidir; her biri etkili olduğu config'ten alınır.
    for k, e in (data.get("quick_switch") or {}).items():
        n = str(int(k))
        es = model["quick_switch"].setdefault(n, _empty_es())
        if int(n) == ch:
            es["repeat_displays"] = list(e.get("repeat_displays") or [])
            es["repeat_layout"] = e.get("repeat_layout")
            es["repeat_skip"] = e.get("repeat_skip") is True
        elif not es["displays"] and not es["layout"]:
            es["displays"] = list(e.get("displays") or [])
            es["layout"] = e.get("layout")
            if isinstance(e.get("devices"), list):
                es["devices"] = list(e["devices"])
    return hks


def import_local(model, data, text=None, os_name=None, name=None, legacy=False):
    """Bir bilgisayarın config_<Ad>.toml'unu modele katar. legacy: tek dosya düzeni (ortak ayarlar
    da bu dosyada). Dönüş: (kanal, notlar)."""
    notes = []
    general = dict(data.get("general", {}))
    ch = general.pop("this_channel", None)
    if ch is None:
        raise SetupError(T("yapılandırmada [general] this_channel yok; hangi bilgisayara ait bilinmiyor"))
    ch = int(ch)
    if not 1 <= ch <= 3:
        raise SetupError(T('this_channel = {0} geçersiz (1, 2, 3)').format(ch))
    comp = find_computer(model, ch)
    if comp is None:
        comp = ensure_computer(model, ch, name=name or T('Bilgisayar {0}').format(ch),
                               os_name=os_name or "unknown")
    else:
        if name:
            comp["name"] = name
        if os_name and not is_dual(comp):
            comp["os"] = os_name
    system = general.pop("this_os", None) or (os_name if is_dual(comp) else None)
    if is_dual(comp) and system in core.SYSTEMS and comp.get("sys") != system:
        with on_system(comp, system):
            return _fill_local(model, comp, ch, data, general, text, legacy, notes)
    return _fill_local(model, comp, ch, data, general, text, legacy, notes)


def _fill_local(model, comp, ch, data, general, text, legacy, notes):
    channels = general.pop("channels", None)
    excl = SHARED_KEYS if legacy else SHARED_ONLY
    comp["general"] = {k: v for k, v in general.items() if k not in excl}
    comp["devices"] = dict(data.get("devices", {}))
    comp["extra"] = {k: v for k, v in data.items() if k not in KNOWN_TABLES}
    if legacy:
        hks = _import_legacy_shared(model, data, ch, notes)
        comp["local_hotkeys"] = []
        referenced = {int(z["target_channel"]) for z in data.get("zone", [])
                      if z.get("target_channel") is not None}
        referenced |= {int(h["target"]) for h in hks if h["target"] is not None}
        if channels is not None:
            referenced |= {int(c) for c in channels}
        for c in sorted(referenced):
            if 1 <= c <= 3:
                ensure_computer(model, c, enabled=True)
        _set_enabled(model, channels)
    else:
        comp["local_hotkeys"] = [_hk_from_cfg(h) for h in data.get("hotkey", [])]
        for t in ("display", "layout", "quick_switch", "computer"):
            if data.get(t):
                notes.append(T("config_<Ad>.toml [{0}] bölümü common_config.toml'da olmalı; yok sayıldı").format(t))
    comp = find_computer(model, ch)
    scr = data.get("screen")
    if scr:
        comp["screens"] = [{"monitor": sc.get("monitor") or None, "x": int(sc["x"]), "y": int(sc["y"]),
                            "w": int(sc["w"]), "h": int(sc["h"]), "primary": bool(sc.get("primary")),
                            **({"mirror": [str(n) for n in sc["mirror"]]} if sc.get("mirror") else {})}
                           for sc in scr]
        comp["screens_guess"] = any(sc.get("draft") for sc in scr)
    elif not comp["screens"]:
        comp["screens"] = _guess_screens(model, comp, data.get("zone", []))
    defaults = dict(core.DEFAULTS)
    defaults.update(general)
    defaults.update(comp["devices"])
    comp["zones"] = zones_from_config(data.get("zone", []), comp, defaults)
    if text is not None:
        comp["stamp"] = kovmate_history.parse_stamp(text)
        comp["base_hash"] = kovmate_history.body_hash(text)
        comp["base_sem"] = sem_hash(text)
        comp["export_stamp"] = None
    return ch, notes


def file_kind(text, data=None):
    """'common' ya da 'config' (yerel ya da tek dosya)."""
    st = kovmate_history.parse_stamp(text)
    if st and st.get("file") in kovmate_history.KINDS:
        return st["file"]
    data = data if data is not None else parse_config_text(text)
    if "this_channel" in data.get("general", {}):
        return "config"
    if any(data.get(t) for t in ("display", "computer", "layout", "quick_switch")) or \
            "channels" in data.get("general", {}):
        return "common"
    return "config"


def inspect_file(text):
    """İçe aktarmadan önce: dosyanın türü ve (config ise) ait olduğu kanal."""
    data = parse_config_text(text)
    kind = file_kind(text, data)
    ch = (data.get("general") or {}).get("this_channel") if kind != "common" else None
    st = kovmate_history.parse_stamp(text) or {}
    return {"kind": kind, "channel": int(ch) if isinstance(ch, int) else None, "system": core.config_system(text),
            "rev": st.get("rev"), "writer": st.get("writer"), "date": st.get("date")}


def import_config(model, text, os_name=None, name=None, split=None, channel=None):
    """Bir dosyayı (common_config.toml, config_<Ad>.toml ya da tek dosya düzeni) modele katar.
    channel: config dosyası bu kanaldaki bilgisayara aktarılır (dosyadaki this_channel yerine).
    Dönüş: (model, kanal ya da None, notlar, tür)."""
    data = parse_config_text(text)
    if channel is not None and file_kind(text, data) != "common":
        data.setdefault("general", {})["this_channel"] = int(channel)
    model = copy.deepcopy(model)
    model.setdefault("shared_general", {})
    kind = file_kind(text, data)
    if kind == "common":
        import_shared(model, data, text)
        return model, None, [], "common"
    if split is None:
        st = kovmate_history.parse_stamp(text)
        split = bool(st and st.get("file") == "config")
    ch, notes = import_local(model, data, text, os_name, name, legacy=not split)
    return model, ch, notes, ("config" if split else "tek")


def _empty_es():
    return {"displays": [], "layout": None, "repeat_displays": [], "repeat_layout": None,
            "repeat_skip": False, "devices": None}


def _hk_keyset(hks):
    return sorted((h.get("keys", ""), h.get("target"), h.get("layout")) for h in hks)


# ---------------------------------------------------------------------------
# model -> config
# ---------------------------------------------------------------------------

_BARE = re.compile(r"^[A-Za-z0-9_-]+$")


def tkey(k):
    k = str(k)
    return k if _BARE.match(k) else json.dumps(k, ensure_ascii=False)


def tval(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        r = repr(v)
        return r if ("." in r or "e" in r) else r + ".0"
    if isinstance(v, str):
        return json.dumps(v, ensure_ascii=False)
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(tval(x) for x in v) + "]"
    if isinstance(v, dict):
        if not v:
            return "{}"
        return "{ " + ", ".join(f"{tkey(k)} = {tval(x)}" for k, x in v.items()) + " }"
    raise SetupError(T("yapılandırmaya yazılamayan değer: {0!r}").format(v))


def _line(key, value, comment=None, width=40):
    s = f"{tkey(key)} = {tval(value)}"
    if comment:
        s = s.ljust(width) + f"  # {comment}"
    return s


def _monitor_ref(screens, i, side, primary):
    """Ekrana 'leftmost' gibi kararlı bir adla başvurmayı dener; olmazsa None."""
    if len(screens) == 1:
        return "desktop"
    prefs = []
    if "left" in side:
        prefs.append("leftmost")
    if "right" in side:
        prefs.append("rightmost")
    if "top" in side:
        prefs.append("topmost")
    if "bottom" in side:
        prefs.append("bottommost")
    prefs += [p for p in ("leftmost", "rightmost", "topmost", "bottommost") if p not in prefs]
    target = screens[i]
    for p in prefs:
        same = {"leftmost": lambda s: s[0] == target[0],
                "rightmost": lambda s: s[0] + s[2] == target[0] + target[2],
                "topmost": lambda s: s[1] == target[1],
                "bottommost": lambda s: s[1] + s[3] == target[1] + target[3]}[p]
        if core._ref_rect(p, screens, primary) == target and sum(1 for s in screens if same(s)) == 1:
            return p
    if i == primary and sum(1 for s in screens if s == target) == 1:
        return "primary"
    return None


def zone_to_config(z, computer):
    screens = screen_tuples(computer)
    primary = primary_index(computer)
    out = {"name": z.get("name") or T("Bölge")}
    kind = z.get("kind")
    geo = None
    i = z.get("screen")
    has = i is not None and 0 <= int(i) < len(screens)
    bind = "desktop" if z.get("desktop") and kind in ("corner", "edge") else None
    if not bind and not z.get("legacy"):
        bind = (computer["screens"][int(i)].get("monitor") if has else z.get("monitor")) or None
        if core.zone_place(bind) in (None, "desktop"):
            bind = None             # adı "primary" ya da "1" gibi olan monitöre adıyla başvurulamaz
    if kind in ("corner", "edge"):
        if not bind and not has:
            raise SetupError(T("bölge '{0}': ekran seçilmemiş").format(out['name']))
        if kind == "corner":
            if z.get("corner") not in CORNERS:
                raise SetupError(T("bölge '{0}': köşe geçersiz").format(out['name']))
            geo = {"type": "corner", "corner": z["corner"], "size": int(z.get("size") or 6)}
            side = z["corner"]
        else:
            if z.get("edge") not in EDGES:
                raise SetupError(T("bölge '{0}': kenar geçersiz").format(out['name']))
            geo = {"type": "edge", "edge": z["edge"]}
            span = [float(x) for x in (z.get("span") or [0.0, 1.0])]
            if not (0.0 <= span[0] < span[1] <= 1.0):
                raise SetupError(T("bölge '{0}': kenar aralığı geçersiz ({1})").format(out['name'], span))
            if span != [0.0, 1.0]:
                geo["span"] = [round(span[0], 6), round(span[1], 6)]
            t = int(z.get("thickness") or 2)
            if t != 2:
                geo["thickness"] = t
            side = z["edge"]
        if bind:
            geo["monitor"] = bind
            exact = ref = None
        else:
            i = int(i)
            exact = core.build_zones([dict(geo, monitor=i, target_channel=1)], screens,
                                     core.DEFAULTS, primary)[0].rect
            ref = _monitor_ref(screens, i, side, primary)
        if ref is not None:
            got = core.build_zones([dict(geo, monitor=ref, target_channel=1)], screens,
                                   core.DEFAULTS, primary)[0].rect
            if got == exact:
                geo["monitor"] = ref
        if "monitor" not in geo:
            x0, y0, x1, y1 = exact
            geo = {"type": "rect", "x": x0, "y": y0, "w": x1 - x0, "h": y1 - y0}
    elif kind == "area":
        if not bind and not has:
            raise SetupError(T("bölge '{0}': ekran seçilmemiş").format(out['name']))
        if bind:
            geo = {"type": "area", "monitor": bind}
        else:
            x, y, w, h = screens[int(i)]
            geo = {"type": "rect", "x": x, "y": y, "w": w, "h": h}
    elif kind == "rect":
        x, y, w, h = (int(v) for v in z.get("rect") or [0, 0, 6, 6])
        if w <= 0 or h <= 0:
            raise SetupError(T("bölge '{0}': genişlik ve yükseklik 0'dan büyük olmalı").format(out['name']))
        geo = {"type": "rect", "x": x, "y": y, "w": w, "h": h}
    else:
        raise SetupError(T("bölge '{0}': türü geçersiz ({1!r})").format(out['name'], kind))
    out.update(geo)
    if z.get("target") is not None:
        out["target_channel"] = int(z["target"])
    if z.get("devices") is not None:
        out["devices"] = list(z["devices"])
    if z.get("displays"):
        out["displays"] = list(z["displays"])
    if z.get("layout"):
        out["layout"] = z["layout"]
    if z.get("dwell_ms") not in (None, ""):
        out["dwell_ms"] = int(z["dwell_ms"])
    if z.get("no_screen") in NO_SCREEN and z.get("target") is not None and not z.get("displays") and not z.get("layout"):
        out["no_screen"] = z["no_screen"]   # hedefte ekran yoksa: "display" | "devices" (2.1-rc17)
    return out


def _table_block(header, d, comments=None):
    lines = [header]
    for k, v in d.items():
        if v is None:
            continue
        lines.append(_line(k, v, (comments or {}).get(k)))
    return lines


def _hk_lines(h, names):
    if not str(h.get("keys", "")).strip():
        raise SetupError(T("tuşları boş bir kısayol var"))
    L = ["", "[[hotkey]]", _line("keys", h["keys"])]
    if h.get("target") is not None:
        L.append(_line("target_channel", int(h["target"]), names.get(int(h["target"]))))
    if h.get("devices") is not None:
        L.append(_line("devices", list(h["devices"])))
    if h.get("displays"):
        L.append(_line("displays", list(h["displays"])))
    if h.get("layout"):
        L.append(_line("layout", h["layout"]))
    if h.get("no_screen") in NO_SCREEN and h.get("target") is not None and not h.get("displays") and not h.get("layout"):
        L.append(_line("no_screen", h["no_screen"]))
    return L


def _sep(L, *lines):
    L.append("")
    L.append("# " + "-" * 75)
    for x in lines:
        L.append("# " + x)
    L.append("# " + "-" * 75)


def generate_shared(model):
    """common_config.toml gövdesi (damgasız). Tüm bilgisayarlarda aynı olmalıdır."""
    names = {c["channel"]: c["name"] for c in model["computers"]}
    active = sorted(c["channel"] for c in model["computers"] if c.get("enabled", True))
    L = [T("# kovmate — ORTAK yapılandırma: tüm bilgisayarlarda AYNI olmalı."),
         T("# Bu dosyayı değiştirince diğer bilgisayarlara da kopyalayın (aynı klasöre, config_<Ad>.toml'un"),
         T("# yanına). Bilgisayara özel olanlar (bölgeler, süreler) her bilgisayarın config_<Ad>.toml'unda."),
         T('# kovmate uygulamasıyla üretildi (kovmate setup, v{0}).').format(core.__version__),
         "", "[general]",
         _line("channels", active, T("kullanılan kanallar; kapalı kanala geçiş yapılmaz")),
         _line("display_force", bool(model.get("display_force")),
               T("true: monitör zaten o girişteyse de komut gönder"))]
    sg = dict(model.get("shared_general") or {})
    for k, default, comment in SHARED_GENERAL_FIELDS:
        v = sg.pop(k, default)
        if v is not None:
            L.append(_line(k, v, T(comment)))
    for k, v in sg.items():
        if v is not None and k in SHARED_KEYS:
            L.append(_line(k, v))
    _sep(L, T("BİLGİSAYARLAR: kanal = klavyedeki Hızlı Geçiş tuşu."))
    for c in model["computers"]:
        L += ["", "[[computer]]", _line("channel", c["channel"]), _line("name", c["name"]),
              _line("os", c.get("os") or "unknown")]
        if c.get("form_factor") == "laptop":     # masaüstü varsayılan: yazılmaz
            L.append(_line("form_factor", "laptop", T("dizüstü: harici monitörsüz ve alıcısız kullanım denetlenir")))
        if c.get("primary") in {m["name"] for m in model["monitors"]}:
            L.append(_line("primary", c["primary"], T("birincil monitörü: orada ekran yokken klavye ve fareyle bu geçer")))
    if model["monitors"]:
        _sep(L, T("MONİTÖRLER (DDC/CI): inputs = kanal -> monitörün o bilgisayara bağlı girişi."),
             T("Bir monitöre komutu tetiklenen bilgisayar gönderir: kablosu bağlı olmalı."))
        for m in model["monitors"]:
            inputs = {str(k): v for k, v in sorted(m.get("inputs", {}).items(),
                                                     key=lambda kv: int(kv[0]))}
            ins_note = ", ".join(f"{k} = {names.get(int(k), T('kanal ') + k)}" for k in inputs)
            L += ["", "[[display]]", _line("name", m["name"]),
                  _line("match", m.get("match") or "", T("seri numarası") if m.get("match") else
                        T("seri numarası henüz yok: monitörün bağlı olduğu bilgisayarda uygulama açılınca taranır")),
                  _line("inputs", inputs, ins_note or None)]
            if m.get("force") is not None:
                L.append(_line("force", bool(m["force"])))
            if m.get("model"):
                L.append(_line("model", m["model"]))
            d = m.get("desk") or {}
            if d:
                L.append(_line("desk", {k: int(d[k]) for k in ("x", "y", "w", "h")},
                               T("kovmate uygulamasındaki masa çizimi")))
        for lay in model["layouts"]:
            L += ["", "[[layout]]", _line("name", lay["name"]),
                  _line("displays", {k: int(v) for k, v in lay["displays"].items()})]
            if lay.get("move_devices", True) is False:
                L.append(_line("move_devices", False, T("tüm monitörler tek bilgisayara geçse de klavye/fare geçmesin")))
    es_lines = []
    for n in sorted(model.get("quick_switch", {}), key=int):
        e = model["quick_switch"][n]
        block = [(k, e.get(k)) for k in ("displays", "layout", "repeat_displays", "repeat_layout")
                 if e.get(k) and not (e.get("repeat_skip") and k.startswith("repeat_"))]
        if e.get("repeat_skip"):
            block.append(("repeat_skip", True))
        if isinstance(e.get("devices"), list) and (e["devices"] or e.get("displays") or e.get("layout")) \
                and sorted(e["devices"]) != ["keyboard", "mouse"]:
            block.insert(0, ("devices", list(e["devices"])))
        if block:
            es_lines += ["", f"[quick_switch.{n}]".ljust(40) + T('  # {0} tuşu -> {1}').format(n, names.get(int(n), T('kanal ') + n))]
            es_lines += [_line(k, v) for k, v in block]
    if es_lines:
        _sep(L, T('HIZLI GEÇİŞ TUŞLARI (quick_switch_mode = "control" iken):'),
             T("  displays / layout               : başka bilgisayardayken N'e basılınca"),
             T("  repeat_displays / repeat_layout : N bilgisayarındayken N'e tekrar basılınca"),
             T("  devices = [] : yalnız monitörler; repeat_skip = true : tekrar basınca bir şey yapma"))
        L += es_lines
    if model["hotkeys"]:
        _sep(L, T("KISAYOLLAR (tüm bilgisayarlarda). Kendi kanalına giden kısayol orada yalnız"),
             T("monitörleri değiştirir. Yalnız bir bilgisayarda geçerli kısayollar o bilgisayarın"),
             "config_<Ad>.toml'unda.")
        for h in model["hotkeys"]:
            L += _hk_lines(h, names)
    return "\n".join(L) + "\n"


def generate_local(model, channel):
    """Bir bilgisayarın config_<Ad>.toml gövdesi (damgasız): yalnız o bilgisayara özel ayarlar."""
    comp = find_computer(model, channel)
    if comp is None:
        raise SetupError(T('kanal {0} için bilgisayar yok').format(channel))
    ch = int(channel)
    names = {c["channel"]: c["name"] for c in model["computers"]}
    L = [T('# kovmate — {0} (kanal {1}): BU BİLGİSAYARA ÖZEL yapılandırma.').format(comp['name'], ch),
         T("# Ortak yapılandırma (bilgisayarlar, monitörler, Hızlı Geçiş, kısayollar) yandaki common_config.toml'da."),
         T('# kovmate uygulamasıyla üretildi (kovmate setup, v{0}); elle de').format(core.__version__),
         T("# düzenlenebilir. Değişiklikten sonra:  kovmate check  ve  kovmate restart"),
         "", "[general]",
         _line("this_channel", ch, T("bu bilgisayarın kanal numarası (klavyedeki 1/2/3)"))]
    if is_dual(comp) and comp.get("sys"):
        L.append(_line("this_os", comp["sys"], T("çift açılışlı bilgisayar: bu dosyanın işletim sistemi")))
    g = dict(comp.get("general") or {})
    for k, default, comment in LOCAL_GENERAL_FIELDS:
        v = g.pop(k, default)
        if v is not None:
            L.append(_line(k, v, T(comment)))
    for k, v in g.items():          # bilinmeyen / ileri ayarlar olduğu gibi korunur
        if k in ("this_channel",) or k in SHARED_ONLY or k in core.RETIRED_GENERAL or v is None:
            continue
        if k == "unused_displays":
            v = unused_of(model, comp)
            if v:
                L.append(_line(k, v, T("bu bilgisayarda geçişler için kullanılmayan monitörler")))
            continue
        L.append(_line(k, v, T("bu bilgisayara özel; ortak değerin yerine geçer") if k in SHARED_KEYS else None))
    L += ["", "[devices]"]
    d = dict(comp.get("devices") or {})
    for k, default, comment in DEVICE_FIELDS:
        L.append(_line(k, d.pop(k, default), T(comment)))
    for k, v in d.items():
        L.append(_line(k, v))
    if comp["screens"]:
        _sep(L, T("EKRANLAR: bu bilgisayarın masaüstü düzeni (kovmate uygulaması kullanır; servis"),
             T("imleç konumunu işletim sisteminden okur)."))
        for sc in comp["screens"]:
            L += ["", "[[screen]]"]
            if sc.get("monitor"):
                L.append(_line("monitor", sc["monitor"]))
            if sc.get("mirror"):
                L.append(_line("mirror", list(sc["mirror"]), T("çoğaltma: aynı görüntüyü gösteren diğer monitörler")))
            L += [_line("x", int(sc["x"])), _line("y", int(sc["y"])), _line("w", int(sc["w"])),
                  _line("h", int(sc["h"]))]
            if sc.get("primary"):
                L.append(_line("primary", True))
            if comp.get("screens_guess"):
                L.append(_line("draft", True, T("taslak: başka bilgisayarda hazırlandı, gerçek yerleşim bu bilgisayarda alınır")))
    _sep(L, T("BÖLGELER: imleç bu alanda dwell_ms kadar kalınca geçiş olur."),
         T("  target_channel = bu bilgisayarın kendi kanalı ise klavye/fare geçmez, yalnız"),
         T("  displays/layout uygulanır (monitörü bu bilgisayara almak için)."))
    for z in comp.get("zones", []):
        zc = zone_to_config(z, comp)
        t = zc.get("target_channel")
        what = (T('-> {0} (kanal {1})').format(names.get(t, T('kanal %s') % t), t) if t is not None and t != ch
                else T("-> yalnız monitörler"))
        L += ["", "[[zone]]".ljust(40) + f"  # {what}"]
        L += [_line(k, v) for k, v in zc.items()]
    if comp.get("local_hotkeys"):
        _sep(L, T("YALNIZ BU BİLGİSAYARDA GEÇERLİ KISAYOLLAR (ortak kısayollara eklenir)."))
        for h in comp["local_hotkeys"]:
            L += _hk_lines(h, names)
    for table, val in (comp.get("extra") or {}).items():
        if isinstance(val, dict):
            L.append("")
            L += _table_block(f"[{tkey(table)}]", val)
        elif isinstance(val, list):
            for item in val:
                L.append("")
                L += _table_block(f"[[{tkey(table)}]]", item)
    return "\n".join(L) + "\n"


def generate_config(model, channel):
    """Tek dosya düzeni: ortak + yerel birleşik (yalnız karşılaştırma/test için)."""
    return generate_local(model, channel) + "\n" + generate_shared(model)


# --- damgalama: revizyon yalnız içerik değişince artar; değişmeyen dosya aynı damgayla
# bayt bayt aynı üretilir ---

def _restamp(body, kind, st, base=None):
    return kovmate_history.stamp(body, kind, st.get("rev", 0), st.get("channel"),
                            base or st.get("base"), st.get("writer") or "?", st.get("date"), st.get("id"))


def _writer(model, this_ch):
    """Damgaya yazılan ad: bu bilgisayarın yapılandırmadaki adı (kullanıcı ağ adını değil onu tanır)."""
    return (find_computer(model, this_ch) or {}).get("name") or kovmate_history.host_name()


def shared_sem_changed(model, text):
    old = model.get("shared_sem")
    return old is None or sem_hash(text) != old


def local_sem_changed(comp, text):
    old = comp.get("base_sem")
    return old is None or sem_hash(text) != old


def local_unsaved(comp, text, is_this=True):
    """Kaydedilmemiş mi: son okunan / yazılan hâline göre yalnız ayar içeriği karşılaştırılır."""
    return local_sem_changed(comp, text)


def stamped_shared(model, this_ch, assign=False):
    me = find_computer(model, this_ch)          # her bilgisayar ortak dosyaya yalnız kendi birincil monitörünü yazar
    if me and me["screens"] and not me.get("screens_guess"):
        me["primary"] = me["screens"][primary_index(me)].get("monitor") or me.get("primary")
    body = generate_shared(model)
    h = kovmate_history.body_hash(body)
    st = model.get("shared_stamp")
    if st and h == model.get("shared_hash"):
        return _restamp(body, "common", st), False
    rev = (st or {}).get("rev", 0) + 1
    text = kovmate_history.stamp(body, "common", rev, this_ch, writer=_writer(model, this_ch), ident=kovmate_history.host_id())
    if assign:
        model["shared_stamp"] = kovmate_history.parse_stamp(text)
        model["shared_hash"] = h
        model["shared_sem"] = sem_hash(body)
    return text, True


def stamped_local(model, channel, this_ch, assign=False):
    """Bir bilgisayarın config_<Ad>.toml'u (damgalı). Başka bilgisayarınki için damgadaki base,
    o bilgisayarın son okunan / yazılan hâlinin imzasıdır (oradaki servis ince ayarların
    korunup korunmadığını bununla anlar)."""
    comp = find_computer(model, channel)
    body = generate_local(model, channel)
    h = kovmate_history.body_hash(body)
    st = comp.get("stamp")
    if st and h == comp.get("base_hash"):
        return _restamp(body, "config", st), False
    rev = (st or {}).get("rev", 0) + 1
    base = comp.get("base_hash") if int(channel) != int(this_ch) else None
    text = kovmate_history.stamp(body, "config", rev, this_ch, base, _writer(model, this_ch), ident=kovmate_history.host_id())
    if assign:
        comp["stamp"], comp["base_hash"], comp["export_stamp"] = kovmate_history.parse_stamp(text), h, None
        comp["base_sem"] = sem_hash(body)
    return text, True


# ---------------------------------------------------------------------------
# doğrulama
# ---------------------------------------------------------------------------

def check_text(text, shared=None, here=True):
    """Üretilen config'i (varsa ortak dosyayla birlikte) servisin kendi denetimiyle doğrular.
    Dönüş: (geçerli mi, çıktı)."""
    d = tempfile.mkdtemp(prefix="kovmate-setup-")
    path = os.path.join(d, "config_check.toml")
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        if shared is not None:
            with open(os.path.join(d, core.SHARED_FILE), "w", encoding="utf-8") as f:
                f.write(shared)
        lines = []
        rc = core.config_check(path, history=False, say=lines.append, here=here)
        out = "".join(x + "\n" for x in lines).replace(os.path.join(d, ""), "")
        return rc == 0, out
    finally:
        import shutil
        shutil.rmtree(d, ignore_errors=True)


# --- hata yeri (2.1-rc21, kullanıcı: "Bu mesaj tiklanabilir olsun ve confige gidip hatali yeri
# gostersin ... Hatalar kirmizi ile highlight edebiliriz") ---
_ERR_SECTIONS = [  # (ileti başı, tablo, ad anahtarı, sayfa, seçim türü)
    (r"\[\[display\]\] '(.+?)':", "display", "name", "quick", "mon"),
    (r"(?:monitör|monitor) '(.+?)':", "display", "name", "quick", "mon"),
    (r"\[\[layout\]\] '(.+?)':", "layout", "name", "layouts", None),
    (r"\[\[zone\]\] '(.+?)':", "zone", "name", "zones", None),
    (r"(?:bölge|zone) '(.+?)':", "zone", "name", "zones", None),
    (r"\[\[hotkey\]\] (?:#\d+: )?'(.+?)':", "hotkey", "keys", "hotkeys", None),
    (r"\[quick_switch\.(\d)\]", "quick_switch.", None, "quickkeys", None),
]


def _find_block(text, table, key, value):
    """text'te [[table]] bloğu (key = value) ya da [table] başlığı: (ilk satır, son satır) 0'dan."""
    lines = (text or "").split("\n")
    heads = [i for i, l in enumerate(lines) if re.match(r"\s*\[", l)]

    def end_of(i):
        nxt = next((j for j in heads if j > i), len(lines))
        while nxt - 1 > i and not lines[nxt - 1].strip():
            nxt -= 1
        return nxt - 1
    for i in heads:
        hd = lines[i].split("#")[0].strip()
        if key is None:
            if hd == f"[{table}{value}]":
                return i, end_of(i)
            continue
        if hd != f"[[{table}]]":
            continue
        e = end_of(i)
        for l in lines[i + 1:e + 1]:
            m = re.match(rf"\s*{key}\s*=\s*(.+?)\s*(#.*)?$", l)
            if m:
                try:
                    v = (core.tomllib.loads if core.tomllib else core._mini_toml_loads)(f"v = {m.group(1)}")["v"]
                except Exception:
                    v = m.group(1).strip('"')
                if str(v) == str(value):
                    return i, e
    return None


# hatalı alan (2.1-rc43, kullanıcı: "Düzelt'e basıyor ise hatanın olduğu son noktaya gidebilmeli ... eksik/hatalı
# parametrenin olduğu yeri kırmızı çerçeve içinde göstermeli"): (tablo, ileti deseni, alan); ilk eşleşen
_ERR_FIELD_MAP = [
    ("display", r"'match'|seri numara", "match"),
    ("display", r"'name'|aynı ad", "name"),
    ("display", r"force", "force"),
    ("display", r"'inputs'|giriş|kanal \d|input", "inputs"),
    ("zone", r"ekran|kenar|köşe|genişlik|yükseklik|aralığ|screen|edge|corner|rect|size|thickness|span", "where"),
    ("zone", r"target_channel|hedef|cihaz|devices", "act"),
    ("zone", r"dwell|bekleme", "dwell"),
    ("zone", r"display|layout|monitör", "displays"),
    ("hotkey", r"tuş|keys|kısayol", "keys"),
    ("hotkey", r"", "what"),
    ("quick_switch.", r"", "what"),
]


def _err_field(table, msg):
    for t, pat, field in _ERR_FIELD_MAP:
        if t == table and re.search(pat, msg, re.I):
            return field
    return None


def locate_errors(check, local_text, shared_text):
    """Denetim çıktısındaki her hata için: ileti, dosya (local | common), satırlar ve düzeltileceği
    sayfa. Yer bulunamazsa yalnız ileti."""
    out = []
    for raw in (check or "").split("\n"):
        if not re.match(r"\s*(HATA|ERROR)\b", raw):
            continue
        msg = re.sub(r"^\s*(HATA|ERROR)\s*:\s*", "", raw).strip()
        msg = re.sub(r"^common_config\.toml:\s*", "", msg)
        e = {"msg": msg, "file": None, "from": None, "to": None, "page": None, "sel": None, "field": None}
        for pat, table, key, page, sel in _ERR_SECTIONS:
            m = re.match(pat, msg)
            if not m:
                continue
            e["page"] = page
            rest = msg[m.end():]
            e["field"] = {"t": table.rstrip("."), "name": m.group(1), "f": _err_field(table, rest)}
            if table == "display":
                k = re.search(r"kanal (\d)|channel (\d)", rest)
                if k:
                    e["field"]["ch"] = int(k.group(1) or k.group(2))
            if sel:
                e["sel"] = {"t": sel, "name": m.group(1)}
            for f, text in (("local", local_text), ("common", shared_text)):
                b = _find_block(text, table, key, m.group(1))
                if b:
                    e["file"], e["from"], e["to"] = f, b[0], b[1]
                    break
            break
        else:
            m = re.match(r"([a-z_]+)\s*=", msg)
            if m:
                e["page"] = "settings"
                e["field"] = {"t": "setting", "name": m.group(1), "f": m.group(1)}
                for f, text in (("local", local_text), ("common", shared_text)):
                    i = next((i for i, l in enumerate((text or "").split("\n"))
                              if re.match(rf"\s*{m.group(1)}\s*=", l)), None)
                    if i is not None:
                        e["file"], e["from"], e["to"] = f, i, i
                        break
            elif re.search(r"kısayol|hotkey", msg):
                e["page"] = "hotkeys"
        out.append(e)
    return out


def screen_warnings(model):
    """[[screen]] altında tanımlı olmayan monitör adı (elle ad değiştirilince diğer bilgisayarların dosyasında kalır)."""
    known, out = {m["name"] for m in model.get("monitors", [])}, []
    for c in model["computers"]:
        for q in [c] + list((c.get("parked") or {}).values()):
            names = [n for s in q.get("screens") or [] for n in [s.get("monitor")] + list(s.get("mirror") or []) if n and n not in known]
            for n in dict.fromkeys(names) if q.get("file") else ():
                out.append(T("{0}: [[screen]] altında “{1}” yazıyor, bu adda tanımlı monitör yok").format(q["file"], n))
    return out


def locate_lines(lines, local_text, shared_text, edited=None, read=lambda name: ""):
    """Arayüzde görünen hata ve uyarı satırlarının yeri (locate_errors sırasıyla); yeri olmayan satır için None.
    Yazım hatasında dosya ve satır. edited: düzenleyicide açık dosya (local | common). İleti "config_<Ad>.toml: " ile
    başlıyorsa yer o dosyada aranır (read)."""
    out = []
    for raw in lines:
        msg = re.sub(r"^.*?(?:\b(?:HATA|ERROR|UYARI|WARNING)\b\s*:?|!!)\s*", "", str(raw)).strip()
        own = re.match(r"(config_[^:]+\.toml): ", msg)
        texts = (("local", read(own.group(1)) if own else local_text), ("common", "" if own else shared_text))
        rest, e = msg, None
        while e is None or not e["page"] and ": " in rest:      # "yapılandırma okunamadı: [[display]] 'x': ..." gibi ön yazılar atlanır
            rest = rest if e is None else rest.split(": ", 1)[1]
            e = locate_errors("HATA: " + rest, local_text, shared_text)[0]
        n = re.search(r"\bline (\d+)|(\d+)\. satır", msg)
        if not e["page"] and (n or core.SHARED_FILE in msg):
            i = int(n.group(1) or n.group(2)) - 1 if n else None
            e.update(file="common" if core.SHARED_FILE in msg else edited or "local", **{"from": i, "to": i})
        elif not e["page"] and re.match(r"(Yapılandırmadaki (şu )?monitörler|The(se)? monitors in the config)", msg):
            e["page"] = "quick"
        elif not e["page"] and re.match(r"(Yapılandırma \S+ alıcısı|The config wants a)", msg):
            e.update(page="settings", field={"t": "setting", "name": "receiver", "f": "receiver"})
        elif not e["page"] and re.search(r"“(.+?)”", msg):       # tırnaktaki adın geçtiği satır
            q = '"%s"' % re.search(r"“(.+?)”", msg).group(1)
            for f, text in texts:
                i = next((i for i, l in enumerate((text or "").split("\n")) if q in l.split("#")[0]), None)
                if i is not None:
                    e.update(file=f, **{"from": i, "to": i})
                    break
        e["msg"], e["name"] = msg, own.group(1) if own else None
        out.append(e if e["page"] or e["file"] else None)
    return out


def unused_of(model, comp):
    """Bu bilgisayarda kullanılmayan, hâlâ tanımlı monitörler."""
    names = [m["name"] for m in model.get("monitors", [])]
    return [n for n in (comp.get("general") or {}).get("unused_displays") or [] if n in names]


def used_area(screens, names, unused):
    """Masaüstüne bağlı bölgelerin alanı: kullanılmayan monitörlerin ekranları dışındaki ekranlar."""
    here = {tuple(r) for n, r in names.items() if n not in unused}
    gone = {tuple(r) for n, r in names.items() if n in unused} - here
    return [s for s in screens if tuple(s) not in gone] or None


def zone_warnings(model, channel):
    comp = find_computer(model, channel)
    out = []
    screens = screen_tuples(comp)
    if not screens:
        return laptop_warnings(model, channel)
    built_all = []
    area = used_area(screens, screen_names(comp), unused_of(model, comp))
    for z in comp.get("zones", []):
        try:
            zc = zone_to_config(z, comp)
            built = core.build_zones([zc], screens, core.DEFAULTS, primary_index(comp), screen_names(comp), area)[0]
        except (SetupError, KeyError, ValueError, TypeError):
            continue
        # aynı yere düşen iki tetikleyici: monitöre bağlı olan çalışır
        for o in built_all:
            (own, desk) = (o, built) if built.place == "desktop" else (built, o)
            if own.place not in (None, "desktop") and desk.place == "desktop" and own.kind != "area" \
                    and own.on_screen([(r[0], r[1], r[2] - r[0], r[3] - r[1]) for r in desk.rects]):
                out.append({"zone": desk.name, "message": T(
                    "“{0}” ile aynı yere düşüyor; orada monitöre bağlı olan “{0}” çalışır").format(own.name)})
        built_all.append(built)
        moves = built.target is not None and built.target != int(channel)
        if not built.on_screen(screens):
            out.append({"zone": z.get("name"), "message": T(
                "hiçbir ekranın üzerinde değil: imleç oraya gidemez, bölge tetiklenmez")})
            continue
        if built.inner and moves:
            msg = (T("iki monitörün birleştiği yerde: imleç orada durmadan diğer monitöre "
                   "geçebilir"))
            if z.get("kind") == "corner" and comp.get("os") == "windows":
                msg += T(" (Windows köşede imleci kısa süre tutar; çoğu zaman yine çalışır)")
            out.append({"zone": z.get("name"), "message": msg})
    return out + laptop_warnings(model, channel)


def serial_warnings(model):
    """Seri numarası boş monitörler (2.1-rc43): hata değil, uyarı; "Düzelt" alanı kırmızı çerçeveyle gösterir."""
    return [{"zone": None, "message": T("Monitör “{0}”: seri numarası yok. Bağlı olduğu bilgisayarda uygulama açılınca "
                                        "taranır; o zamana kadar bu monitör geçmez.").format(m.get("name")),
             "fix": {"page": "quick", "sel": {"t": "mon", "name": m.get("name")},
                     "field": {"t": "display", "name": m.get("name"), "f": "match", "level": "warn"}}}
            for m in model.get("monitors", []) if not str(m.get("match") or "").strip()]


NO_SCREEN = ("display", "devices")   # [[zone]]/[[hotkey]] no_screen değerleri (2.1-rc17)


def screenless_warnings(model, channel, shared_hotkeys=False):
    """Monitör seçilmemiş, klavye ve fareyi başka bilgisayara geçiren kenar/kısayollar (2.1-rc17).
    Hedefte ekran yoksa servis onun birincil monitörünü de geçirir; kullanıcı ayar sayfasında "Hedef
    bilgisayarda ekran yoksa" sorusunu cevaplayınca (no_screen) bu uyarı çıkmaz. Kullanıcı: "asil konfigrasyonu olustururken bu durum
    ile ilgili farkindalik yaratip aksiyonu belirlemek mantikli"."""
    comp = find_computer(model, channel)
    if not comp:
        return []
    msg = T("monitör seçilmedi ve “{0} bilgisayarında ekran yoksa” sorusu cevaplanmadı; şimdilik o bilgisayarın "
            "birincil monitörü de geçer.")
    dflt = (comp.get("devices") or {}).get("devices") or ["keyboard", "mouse"]

    def bad(o):
        t = o.get("target")
        devs = o.get("devices") or dflt
        return (t is not None and int(t) != int(channel) and not o.get("displays") and not o.get("layout")
                and o.get("no_screen") not in NO_SCREEN and "keyboard" in devs and "mouse" in devs)
    name = lambda ch: (find_computer(model, int(ch)) or {}).get("name") or T("kanal {0}").format(ch)
    out = [{"zone": z.get("name"), "message": msg.format(name(z["target"])),
            "fix": {"page": "zones", "field": {"t": "zone", "name": z.get("name"), "f": "displays"}}}
           for z in comp.get("zones", []) if bad(z)]
    hks = list(comp.get("local_hotkeys") or []) + (list(model.get("hotkeys") or []) if shared_hotkeys else [])
    out += [{"zone": h.get("keys"), "message": msg.format(name(h["target"])),
             "fix": {"page": "hotkeys", "field": {"t": "hotkey", "name": h.get("keys")}}} for h in hks if bad(h)]
    return out


def key_warnings(model, channel, shared):
    """Aynı bilgisayarda iki işe verilmiş kısayol; Hızlı Geçiş tuşunda hedef bilgisayara bağlı olmayan monitör."""
    comp, out, seen = find_computer(model, channel), [], set()
    combo = lambda k: "+".join(sorted(x.strip().lower() for x in str(k or "").split("+") if x.strip()))
    for h in list(model.get("hotkeys") or []) + list((comp or {}).get("local_hotkeys") or []):
        k = combo(h.get("keys"))
        if k and k in seen:
            out.append({"zone": h.get("keys"), "message": T("bu kısayol birden çok işe verilmiş; yalnız biri çalışır."),
                        "fix": {"page": "hotkeys", "field": {"t": "hotkey", "name": h.get("keys")}}})
        seen.add(k)
    if shared:
        wired = {m["name"]: m.get("inputs") or {} for m in model.get("monitors") or []}
        for ch, o in sorted((model.get("quick_switch") or {}).items()):
            miss = [d for d in (o.get("displays") or []) + (o.get("repeat_displays") or []) if d in wired and str(ch) not in wired[d]]
            if miss:
                out.append({"zone": None, "message": T("{0} tuşu “{1}” monitörünü geçiremez: o monitör bu bilgisayara bağlı değil.").format(ch, "”, “".join(dict.fromkeys(miss))),
                            "fix": {"page": "quickkeys", "field": {"t": "quick_switch", "name": str(ch)}}})
    return out


def laptop_warnings(model, channel):
    """Dizüstü bilgisayar için: harici monitör çıkarılınca / alıcı takılı değilken sorun çıkaracak
    ayarlar (core.laptop_checks). Bölgeye bağlı olmayan uyarılarda zone = None."""
    comp = find_computer(model, channel)
    if not comp or comp.get("form_factor") != "laptop":
        return []
    zcs = []
    for z in comp.get("zones", []):
        try:
            zcs.append(zone_to_config(z, comp))
        except (SetupError, KeyError, ValueError, TypeError):
            continue
    return [{"zone": zn, "message": T("Dizüstü: {0}").format(msg)}
            for zn, msg in core.laptop_checks(zcs, comp.get("screens") or [], comp.get("devices") or {})]


_LIVE = {"t": -1e9, "v": None}


def live_desktop(cfg, max_age=10.0):
    """Bu bilgisayarın şu anki masaüstü: {"screens": [(x, y, w, h)], "mirror": [[seri, ...]]}.
    Okunamazsa None. Önbellekli (önizleme sık istenir)."""
    now = time.monotonic()
    if now - _LIVE["t"] < max_age:
        return _LIVE["v"]
    v = None
    try:
        be = core.make_backend(cfg.get("backend", "auto"))
        v = {"screens": [tuple(m) for m in be.monitors()], "mirror": [], "places": []}
        v["primary"] = be.primary_index(v["screens"]) if v["screens"] else 0
    except BaseException:            # make_backend SystemExit da atabilir
        v = None
    if v is not None and kovmate_monitor is not None:
        try:
            mons, close = kovmate_monitor.get_monitors()
            try:
                v["places"] = [{"serial": m.serial, "connector": m.connector, "model": m.model,
                                "position": tuple(m.position)} for m in mons if m.position]
                v["mirror"] = [[{"serial": m.serial, "connector": m.connector, "model": m.model}
                                for m in g] for g in kovmate_monitor.mirror_groups(mons)]
            finally:
                close()
        except Exception:
            pass
    _LIVE["t"], _LIVE["v"] = now, v
    return v


def _mon_name(model, info):
    for m in model.get("monitors", []):
        k = str(m.get("match") or "").strip().lower()
        if k and k in (str(info.get(x) or "").lower() for x in ("serial", "connector", "model")):
            return m["name"]
    return info.get("model") or info.get("serial") or info.get("connector") or "?"


def live_names(model, live):
    """{monitör adı: dikdörtgen}: tanımlı monitörlerin işletim sistemindeki yeri."""
    known = {m["name"] for m in model.get("monitors", [])}
    out = {}
    for p in live.get("places") or []:
        hit = next((s for s in live["screens"] if tuple(s[:2]) == tuple(p["position"][:2])), None)
        if hit and _mon_name(model, p) in known:
            out[_mon_name(model, p)] = tuple(hit)
    return out


def live_layout(model, live):
    """İşletim sistemindeki ekranlar, çizim için: [{x, y, w, h, primary, mons: [ad]}]; çoğaltmada birden çok ad.
    Hiçbir monitörün yeri okunamıyorsa None (kayıtlı düzen gösterilir)."""
    names = live_names(model, live) if live else {}
    if not names:
        return None
    order = [m["name"] for m in model.get("monitors", [])]
    return [{"x": s[0], "y": s[1], "w": s[2], "h": s[3], "primary": i == live.get("primary", 0),
             "mons": [n for n in order if names.get(n) == tuple(s)]} for i, s in enumerate(live["screens"])]


def seen_layout(model, lay, path=None):
    """Bu bilgisayarın birden çok tanımlı monitörü yan yana son gördüğü yerleşim ([{x, y, w, h, mons}], adlarla); hiç görmediyse None.
    Çoğaltmada ya da tek monitör kalınca yer bilinmez, o yüzden ayrı dosyada tutulur (yapılandırmaya yazılmaz; monitörler seri no ile)."""
    path = path or os.path.join(core.machine_dir(), "last_layout.json")
    serial = {m["name"]: m.get("match") for m in model.get("monitors", [])}
    name = {v: k for k, v in serial.items() if v}
    try:
        with open(path, encoding="utf-8") as f:
            old = [dict({k: int(q[k]) for k in "xywh"}, mons=[str(n) for n in q["mons"]]) for q in json.load(f)]
    except (OSError, ValueError, KeyError, TypeError):
        old = []
    now = [dict({k: q[k] for k in "xywh"}, mons=[serial[n] for n in q["mons"] if serial.get(n)]) for q in lay or []]
    now = [q for q in now if q["mons"]]
    ids = [{n for q in x if len(q["mons"]) == 1 for n in q["mons"]} for x in (now, old)]
    if len(now) > 1 and now != old and not ids[0] < ids[1]:      # eksik monitörlü an, daha tam olan kaydın yerine geçmez
        old = now
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                json.dump(now, f)
        except OSError:
            pass
    return [dict(q, mons=[name[n] for n in q["mons"] if n in name]) for q in old] or None


def save_mirror_order(model, lay, places, path=None):
    """Çoğaltılan monitörlerin kullanıcının gösterdiği yerleri ({ad: [sütun, satır]}): ortak kutu buna göre bölünüp son görülen yerleşim olarak yazılır.
    Monitörler genişletilince işletim sisteminin yerleşimi bunun yerine geçer."""
    serial = {m["name"]: m.get("match") for m in model.get("monitors", [])}
    path = path or os.path.join(core.machine_dir(), "last_layout.json")
    out = []
    for q in lay or []:
        at = [tuple(places[n]) for n in q["mons"] if n in places]
        if len(q["mons"]) < 2 or len(set(at)) < len(q["mons"]):      # yeri gösterilmemiş
            out.append(dict({k: q[k] for k in "xywh"}, mons=[serial[n] for n in q["mons"] if serial.get(n)]))
            continue
        cols, rows = (sorted({p[k] for p in at}) for k in (0, 1))     # boş kalan sütun ve satır atılır
        w, h = q["w"] // len(cols), q["h"] // len(rows)
        out += [{"x": q["x"] + cols.index(c) * w, "y": q["y"] + rows.index(r) * h, "w": w, "h": h, "mons": [serial[n]]}
                for n, (c, r) in zip(q["mons"], at) if serial.get(n)]
    out = [q for q in out if q["mons"]]
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f)
    return seen_layout(model, None, path)


def blink_monitor(serial):
    """Seri numarası verilen monitörün parlaklığını kısa süre değiştirir. Dönüş: {ok, error}."""
    if kovmate_monitor is None or not serial:
        return {"ok": False}
    try:
        mons, close = kovmate_monitor.get_monitors()
    except (kovmate_monitor.DDCError, OSError) as e:
        return {"ok": False, "error": str(e)}
    try:
        for m in mons:
            if serial.strip().lower() in (str(x or "").lower() for x in (m.serial, m.connector, m.model)):
                return {"ok": m.blink()}
        return {"ok": False}
    except (kovmate_monitor.DDCError, OSError) as e:
        return {"ok": False, "error": str(e)}
    finally:
        close()


def open_display_settings():
    """İşletim sisteminin ekran ayarlarını açar. Açılamazsa False (sayfa yolu yazar)."""
    if os.environ.get("KOVMATE_NO_OPEN"):
        return True
    try:
        if sys.platform == "win32":
            os.startfile("ms-settings:display")
            return True
        for cmd in (["gnome-control-center", "display"], ["kcmshell6", "kcm_kscreen"]):
            if shutil.which(cmd[0]):
                subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 start_new_session=True)
                return True
    except OSError:
        pass
    return False


def layout_change(model, channel, live):
    """İşletim sistemindeki ekran yerleşimi yapılandırmadakinden farklıysa (ya da orada hiç yoksa) soldan sağa monitör adları, değilse None.
    Çoğaltılan monitörler tek ekrandır ("sol | sağ"), aralarındaki yer bilinmez. Ekranı eksik
    (o an diğer bilgisayarı gösterdiği için düşmüş olabilir) düzen değişiklik sayılmaz."""
    comp = find_computer(model, channel)
    if not live or not comp:
        return None
    screens, saved = live["screens"], screen_tuples(comp) if comp.get("screens") else []
    if not screens or len(screens) < len(saved):
        return None
    names = live_names(model, live)
    order = [m["name"] for m in model.get("monitors", [])]

    def group(found):
        return " | ".join(n for n in order if n in found)

    def norm(rects, name_of, primary):
        x0, y0 = min(r[0] for r in rects), min(r[1] for r in rects)
        return sorted((r[0] - x0, r[1] - y0, r[2], r[3], name_of(i), i == primary) for i, r in enumerate(rects))
    now = norm(screens, lambda i: group([n for n, r in names.items() if r == tuple(screens[i])]), live.get("primary", 0))
    was = [] if not saved else norm(saved, lambda i: group([comp["screens"][i].get("monitor")] + (comp["screens"][i].get("mirror") or [])), primary_index(comp))
    same = not comp.get("screens_guess") and len(now) == len(was) and all(a[:4] == b[:4] and a[5] == b[5] and (not a[4] or a[4] == b[4]) for a, b in zip(now, was))
    return None if same else [r[4] or f"{r[2]}×{r[3]}" for r in now]


def live_warnings(model, channel, live):
    """Önizlemeye eklenen, bu bilgisayarın gerçek ekran düzenine göre uyarılar."""
    out = {"warnings": [], "notes": []}
    if not live:
        return out
    comp = find_computer(model, channel)
    for g in live.get("mirror") or []:
        out["notes"].append(T("Monitörler çoğalt modunda (aynı görüntü): {0}. Bu bilgisayar onları tek ekran sayar. Geçişlerde yalnız yapılandırmada yazan monitörler geçer; diğeri bu bilgisayarın görüntüsünü göstermeye devam eder.").format(
            ", ".join(_mon_name(model, x) for x in g)))
    screens = live.get("screens") or []
    if not screens or not comp:
        return out
    # monitörlerin kimliği okunamıyorsa yapılandırmadaki ekran düzeni kullanılır (servis de öyle yapar)
    names = live_names(model, live) if live.get("places") else \
        {n: r for n, r in screen_names(comp).items() if r in [tuple(q) for q in screens]}
    unused = unused_of(model, comp)
    area = used_area(screens, names, unused)
    for z in comp.get("zones", []):
        try:
            zc = zone_to_config(z, comp)
        except (SetupError, KeyError, ValueError, TypeError):
            continue
        if zc.get("monitor") in unused:
            out["notes"].append(T("“{0}” bekliyor: “{1}” monitörü bu bilgisayarda kullanılmıyor.").format(z.get("name"), zc["monitor"]))
            continue
        if zc.get("type") == "area" and len(screens) < 2:
            out["notes"].append(T("“{0}” bekliyor: masaüstü şu an tek ekran, imlecin monitör değiştirdiği anlaşılamaz.").format(z.get("name")))
            continue
        try:
            built = core.build_zones([zc], screens, core.DEFAULTS, 0, names, area)[0]
            ok = built.on_screen(screens)
        except core.ZoneWaiting:
            out["notes"].append(T("“{0}” bekliyor: “{1}” monitörü şu an bu bilgisayarın masaüstünde değil. Monitör dönünce kendiliğinden çalışır.").format(
                z.get("name"), zc["monitor"]))
            continue
        except (KeyError, ValueError, TypeError, IndexError):
            ok = False
        if not ok:
            out["warnings"].append({"zone": z.get("name"), "message": T(
                "bu bilgisayarın şu anki ekranlarının dışında ({0} ekran); şimdilik tetiklenmez. "
                "Windows'ta \"Çoğalt\" modunda monitörler tek ekran sayılır.").format(len(screens))})
    return out


def _safe_computer_file(model, comp):
    try:
        return computer_file(model, comp)
    except Exception:
        return None


def fill_failed_from_disk(res, cfg_dir):
    """2.1-rc26 (kullanıcı: "Hata olustugunda ... common_config.toml veya <Ad> configleri de acilmiyor ve
    elle duzenleye basildiginda gecersiz dosya adi hatasi veriyor"): ayarlar dosyaya çevrilemediğinde
    (failed) dosyanın diskteki kayıtlı hâli gösterilir; `from_disk` işaretlenir."""
    items = list(res.get("computers", {}).values()) + [res.get("shared") or {}]
    for r in items:
        if r.get("text") or not r.get("file") or not (r.get("failed") or r.get("error")):
            continue
        fp = os.path.join(cfg_dir, os.path.basename(r["file"]))
        if os.path.exists(fp):
            try:
                r["text"], r["from_disk"] = _read(fp), True
            except OSError:
                pass
    return res


def fill_unchanged_from_disk(res, cfg_dir):
    """Değişmemiş dosya kaydedilmez; Profil de onu diskteki hâliyle gösterir (yalnız açıklamaları farklı
    olabilir). Böylece görünüm, "Elle düzenle" ve dosyanın kendisi aynı metindir. Hatalı config'te üretilen metin
    kalır: hatanın satırları ona göre."""
    comps = [r for r in res.get("computers", {}).values() if not r.get("skipped")]
    items = [r for r in comps if r.get("ok")]
    if len(items) == len(comps):
        items.append(res.get("shared") or {})
    for r in items:
        if r.get("changed") or r.get("from_disk") or not r.get("text") or not r.get("file"):
            continue
        try:
            text = _read(os.path.join(cfg_dir, os.path.basename(r["file"])))
        except (OSError, UnicodeDecodeError):
            continue
        sem = sem_hash(text)
        if sem is not None and sem == sem_hash(r["text"]):
            r["text"] = text
    return res


def _preview_one(model, c, this_ch, shared, shared_err):
    ch = c["channel"]
    if not c.get("enabled", True):
        return {"ok": True, "skipped": True, "text": "", "warnings": [],
                           "check": T("Bu bilgisayar kullanılmıyor; yapılandırma üretilmez.")}
    if shared_err:
        chk = T('HATA: common_config.toml: {0}').format(shared_err)
        return {"ok": False, "text": "", "check": chk, "warnings": [], "failed": True,
                           "file": _safe_computer_file(model, c),
                           "errors": locate_errors(chk, "", "")}
    try:
        text, changed = stamped_local(model, ch, this_ch)
        if changed and not local_sem_changed(c, text):
            changed = False
            if c.get("stamp"):      # 2.1-rc44: damga kayıtlı hâliyle (yukarıdaki gibi)
                text = _restamp(kovmate_history._body(text), "config", c["stamp"])
    except (SetupError, KeyError, TypeError, ValueError) as e:
        chk = T('HATA: {0}').format(e)
        return {"ok": False, "text": "", "check": chk, "warnings": [], "failed": True,
                           "file": _safe_computer_file(model, c),
                           "errors": locate_errors(chk, "", shared)}
    ok, out = check_text(text, shared, here=int(ch) == int(this_ch))
    # o bilgisayarın config_<Ad>.toml'u hiç okunmadıysa ve burada da tasarlanmadıysa (bölge yok),
    # üretilen dosya oradaki gerçek ayarların yerine geçer: indirilmesine izin verilmez
    known = (int(ch) == int(this_ch) or c.get("base_hash") is not None
             or c.get("stamp") is not None or bool(c.get("zones")))
    return {"ok": ok, "text": text, "check": out, "changed": changed, "known": known,
                       "errors": [] if ok else locate_errors(out, text, shared),
                       "file": computer_file(model, c),
                       "unsaved": local_unsaved(c, text, int(ch) == int(this_ch)),
                       "rev": kovmate_history.parse_stamp(text)["rev"] if changed or not c.get("stamp")
                       else c["stamp"].get("rev"),
                       "warnings": zone_warnings(model, ch)
                       + screenless_warnings(model, ch, int(ch) == int(this_ch))
                       + key_warnings(model, ch, int(ch) == int(this_ch))
                       + (serial_warnings(model) if int(ch) == int(this_ch) else [])}


def preview(model, this_ch=None):
    this_ch = this_ch or next((c["channel"] for c in model["computers"]), 1)
    result = {}
    try:
        shared, sh_changed = stamped_shared(model, this_ch)
        if sh_changed and not shared_sem_changed(model, shared):
            sh_changed = False       # yalnız açıklamalar farklı: kaydetmeye gerek yok
            # 2.1-rc44: önizlemede damga da kayıtlı hâliyle (eskiden bir sonraki rev görünüyordu; dosya zaten yazılmaz)
            if model.get("shared_stamp"):
                shared = _restamp(kovmate_history._body(shared), "common", model["shared_stamp"])
        shared_err = None
    except (SetupError, KeyError, TypeError, ValueError) as e:
        shared, sh_changed, shared_err = "", False, str(e)
    for c in model["computers"]:
        for i, system in enumerate(systems(c)):
            with on_system(c, system):
                r = _preview_one(model, c, this_ch, shared, shared_err)
            if system:
                r["system"] = system
            result[str(c["channel"]) if i == 0 else "%s:%s" % (c["channel"], system)] = r
    return {"computers": result,
            "shared": {"text": shared, "changed": sh_changed, "unsaved": sh_changed, "error": shared_err,
                       "file": core.SHARED_FILE,
                       "rev": ((kovmate_history.parse_stamp(shared) or {}).get("rev") if sh_changed or not model.get("shared_stamp")
                               else model["shared_stamp"].get("rev")) if shared else None}}


# ---------------------------------------------------------------------------
# algılama
# ---------------------------------------------------------------------------

def detect(cfg):
    info = {"os": default_os_name(), "hostname": socket.gethostname(),
            "screens": [], "primary": 0, "monitors": [], "errors": []}
    try:
        be = core.make_backend(cfg.get("backend", "auto"))
        mons = be.monitors()
        info["screens"] = [list(m) for m in mons]
        info["primary"] = be.primary_index(mons) if mons else 0
    except BaseException as e:      # make_backend SystemExit da atabilir
        info["errors"].append(T('ekran düzeni okunamadı: {0}').format(e))
    try:
        info["receivers"] = [{"kind": r["kind"], "pid": r["pid"]} for r in core.find_receivers()]
    except Exception:
        info["receivers"] = []
    info["bluetooth"] = [d.get("name") or d.get("kind") for d in core.find_direct()]
    info["form_factor"] = core.detect_form_factor()
    if kovmate_monitor is None:
        info["errors"].append(T("kovmate_monitor.py bulunamadı"))
        return info
    try:
        mons, close = kovmate_monitor.get_monitors()
    except Exception as e:
        info["errors"].append(T('monitörler okunamadı: {0}').format(e))
        return info
    info["mirror"] = [[m.serial or m.model or m.connector for m in g]
                      for g in kovmate_monitor.mirror_groups(mons)]
    _LIVE["t"] = -1e9            # önizleme uyarıları da yeni düzene göre tazelensin
    try:
        for m in mons:
            cur = None
            try:
                cur = None if m.internal else m.get_input()
            except Exception:
                pass
            info["monitors"].append({
                "serial": m.serial, "model": m.model, "mfg": m.mfg, "internal": bool(m.internal),
                "connector": m.connector, "position": list(m.position) if m.position else None,
                "current": input_text(cur & 0xFF) if cur is not None else None,
                "current_name": kovmate_monitor.input_name(cur) if cur is not None else None,
            })
    finally:
        try:
            close()
        except Exception:
            pass
    if not [m for m in info["monitors"] if not m["internal"]]:
        # 2.1-rc45 (kullanıcı: "kullanıcı nereye yonlendırmesı gerekiyor?"): kısa ileti + arayüzde ne yapılacağı (ddc_missing)
        info["errors"].append(T("Girişi değiştirilebilen (DDC/CI destekli) monitör bulunamadı."))
        info["ddc_missing"] = True
    return info


# ---------------------------------------------------------------------------
# durum: config + setup.json
# ---------------------------------------------------------------------------

def computer_file(model, comp):
    """Bilgisayarın config dosyasının adı: config_<Ad>.toml (aynı ada düşen iki bilgisayar
    varsa kanal eklenir). Çift açılışta config_<Ad>-Windows.toml / config_<Ad>-Linux.toml."""
    def base(c, system):
        return core.safe_name(c["name"]) + ("-" + core.SYSTEMS[system] if system in core.SYSTEMS else "")
    mine = base(comp, comp.get("sys") if is_dual(comp) else None)
    taken = [n for c in model["computers"] for n in ([base(c, q) for q in core.SYSTEMS] if is_dual(c) else [base(c, None)])]
    if taken.count(mine) > 1:
        mine += "-%s" % comp["channel"]
    return core.CONFIG_PREFIX + mine + ".toml"


def left_files(comp):
    """Çift açılıştan vazgeçilen bilgisayarın klasörde kalmış olabilecek config_<Ad>-<Sistem>.toml dosyaları."""
    if is_dual(comp):
        return []
    c = dict(comp, os=core.DUAL_OS)
    return [computer_file({"computers": [c]}, dict(c, sys=q)) for q in core.SYSTEMS]


def name_from_file(fname):
    """config_<Ad>.toml -> <Ad> (bilgisayar adı bilinmiyorsa)."""
    base = os.path.basename(fname or "")
    if core.is_config_file(base):
        return base[len(core.CONFIG_PREFIX):-5] or None
    return None


def setup_path(cfg_path):
    return core.setup_json_path(os.path.dirname(os.path.abspath(cfg_path)))


def _read(path):
    with open(path, "rb") as f:
        return f.read().decode("utf-8-sig")


def _migrate_model(model):
    """v1.8 düzen dosyası: ortak [general] anahtarları bilgisayarlardan ortak kısma taşınır."""
    if "quick_switch" not in model:             # başka adla kaydedilmiş düzen: ortak ayarlar dosyadan yeniden okunur
        model["quick_switch"], model["shared_hash"] = {}, None
    model.setdefault("shared_general", {})
    model.setdefault("shared_stamp", None)
    model.setdefault("shared_hash", None)
    model.setdefault("shared_sem", None)
    for c in model.get("computers", []):
        for k in ("local_hotkeys",):
            c.setdefault(k, [])
        for k in ("stamp", "base_hash", "base_sem", "export_stamp"):
            c.setdefault(k, None)
        g = c.setdefault("general", {})
        for k in core.APP_KEYS:                # dosyadan okunmuş eski uygulama ayarları (settings.json'a taşındı)
            g.pop(k, None)
            model["shared_general"].pop(k, None)
        for k in list(g):
            if k in SHARED_ONLY:
                v = g.pop(k)
                if k != "channels" and k != "display_force":
                    model["shared_general"].setdefault(k, v)
    model["version"] = MODEL_VERSION
    return model


HOME_ITEM = re.compile(r"(?:key|all|dev|mon):[1-9]|here|lay:[^\r\n]{1,64}|pause:(?:0|15|60)|restart")
UI_SIZE_KEY = re.compile(r"^[a-z][a-z0-9-]{0,47}$")


def clean_ui_sizes(v):
    """Ayar uygulamasındaki panel/alt pencere boyutları (settings.json ui_sizes, 2.1-rc9):
    {ad: piksel}. None ya da boş = varsayılanlar."""
    if not v:
        return None
    if not isinstance(v, dict):
        raise SetupError(T("geçersiz değer: {0}").format(v))
    out = {}
    for k, n in list(v.items())[:80]:
        if isinstance(k, str) and UI_SIZE_KEY.match(k) and isinstance(n, (int, float)) and not isinstance(n, bool):
            out[k] = max(0, min(5000, int(n)))
    return out or None


def app_prefs(d):
    """Sayfanın uygulama ayarları; dil, güncelleme ve ortak klasör henüz taşınmadıysa da geçerli değerleriyle."""
    return dict({k: v for k, v in core.local_settings(d).items() if k not in core.APP_KEYS}, **core.app_settings(d))


def pref_text(k, v, old=None):
    """Değişen uygulama ayarının işlem günlüğündeki yazılışı (kullanıcı: "“Sayfa düzeni: Ayarlar → Sekmeli” biçiminde yazılsın")."""
    if k == "ui_sizes":
        return T("pencere ve panel boyutları varsayılana döndü")
    if k == "page_layout":
        kind = {"tabs": T("Sekmeli"), "page": T("Tek sayfa")}
        pages = {"quick": T("Masamı düzenle"), "clipboard": T("Uçan pano"), "settings": T("Davranış"),
                 "save": T("Dosyalar ve Aktarma"), "zones": T("Kenar ve köşeler"), "keys": T("Klavye ve Fare"), "service": T("Servis ve Tanılama"),
                 "prefs": T("Ayarlar"), "about": T("Hakkında")}
        old = old if isinstance(old, dict) else {}
        new = v if isinstance(v, dict) else {"*": v} if v else {}
        diff = [(p, x) for p, x in new.items() if x != old.get(p) and (p != "*" or len(new) == 1)]
        return T("Sayfa düzeni") + ": " + (", ".join((pages.get(p, p) + " → " if p != "*" else "") + kind[x] for p, x in diff)
                                           or T("varsayılan"))
    names = {"theme": T("Tema"), "color_theme": T("Renk teması"), "ui_level": T("Görünüm"), "keys_layout": T("Tuş düzeni"), "log_days": T("Günlük saklama"),
             "language": T("Dil"), "shared_folder": T("Ortak klasör"),
             "shared_folder_enabled": T("Ortak klasör kullanımı"), "update_source": T("Güncelleme kaynağı"), "update_mode": T("Güncelleme"),
             "update_period": T("Otomatik denetim aralığı")}
    values = {"light": T("açık renk"), "dark": T("koyu renk"), "system": T("sisteme uyar"), "simple": T("Basit"), "advanced": T("Gelişmiş"), "frames": T("Çerçeveler"),
              "table": T("Tablo"), "tr": "Türkçe", "en": "English", "manual": T("Elle"), "auto": T("Otomatik"), "internet": T("İnternet"),
              "lacivert": T("Lacivert"), "grafit": T("Grafit"), "okyanus": T("Okyanus"), "orman": T("Orman"), "mor": T("Mor"), "gul": T("Gül"), "bordo": T("Bordo"),
              "bakir": T("Bakır"), "kum": T("Kum"), "turkuaz": T("Turkuaz"), "kutup": T("Kutup"), "mono": T("Siyah-beyaz")}
    if k == "shared_folder_enabled":
        text = T("kapalı") if v is False else T("açık")
    elif v is None or v == "":
        text = T("varsayılan") if k != "shared_folder" else T("kaldırıldı")
    elif k == "log_days":
        text = T("Sınırsız") if v < 0 else T("günlük tutulmaz") if v == 0 else T("{0} gün").format(v)
    elif k == "update_period":
        text = T("{0} dakika").format(v)
    else:
        text = str(v) if k == "shared_folder" else values.get(str(v).replace("-tone", ""), str(v))
    return names.get(k, k) + ": " + text


def load_state(cfg_path):
    """Ayar uygulamasının modeli: setup.json + klasördeki dosyalar. Klasördeki bir dosya modelde
    bilinen hâlinden farklıysa (elle düzenlenmiş, başka bilgisayardan kopyalanmış) yeniden okunur."""
    d = os.path.dirname(os.path.abspath(cfg_path))
    try:
        core.migrate_layout(d)
    except OSError:
        pass
    cfg_path = core.resolve_config_arg(cfg_path)
    try:
        core.move_app_settings(d, cfg_path)
    except OSError:
        pass
    if kovmate_i18n:              # varsayılan bilgisayar adları vb. seçilen dilde olsun
        core.i18n_set_language(core.config_language(cfg_path))
    notes, warnings = [], []
    this_os = default_os_name()
    sp = core.shared_path(cfg_path)
    cfg_text = _read(cfg_path) if os.path.exists(cfg_path) else None
    sh_text = _read(sp) if os.path.exists(sp) else None
    model = None
    jp = setup_path(cfg_path)
    if os.path.exists(jp):
        try:
            with open(jp, encoding="utf-8") as f:
                model = _migrate_model(json.load(f))
        except (OSError, ValueError) as e:
            notes.append(T("kayıtlı düzen okunamadı ({0}); yapılandırmadan yeniden okundu").format(e))
            model = None
    fresh = model is None
    if model is None:
        model = new_model()
    this_ch = None
    try:
        if sh_text is not None and kovmate_history.body_hash(sh_text) != model.get("shared_hash"):
            model, _, _, _ = import_config(model, sh_text)
            if not fresh:
                notes.append(T("{0} değişmiş; ortak yapılandırma dosyadan okundu").format(core.SHARED_FILE))
        if cfg_text is not None:
            data = parse_config_text(cfg_text)
            ch = (data.get("general") or {}).get("this_channel")
            comp = find_computer(model, ch) if ch is not None else None
            use_system(comp, core.config_system(cfg_text) or this_os)
            if comp is None or kovmate_history.body_hash(cfg_text) != comp.get("base_hash"):
                fname_name = name_from_file(cfg_path)
                model, this_ch, n, kind = import_config(
                    model, cfg_text, os_name=core.config_system(cfg_text) if is_dual(comp) and core.config_system(cfg_text) else this_os,
                    name=None if comp and comp.get("name") and not comp["name"].startswith(("Bilgisayar ", "Computer "))
                    else (fname_name or default_computer_name(this_os)),
                    split=sh_text is not None)
                notes += n
                if not fresh:
                    notes.append(T("{0} değişmiş; bu bilgisayarın yapılandırması dosyadan okundu").format(
                        os.path.basename(cfg_path)))
                if kind == "tek":
                    notes.append(T("Tek dosya düzeni: kaydedince yapılandırma {0} (tüm bilgisayarlar) ve "
                                 "{1} (yalnız bu bilgisayar) olarak ikiye ayrılır").format(
                                     core.SHARED_FILE, os.path.basename(cfg_path)))
            else:
                this_ch = int(ch)
            me = find_computer(model, this_ch)
            if me is not None:
                me["file"] = os.path.basename(cfg_path)
                use_system(me, this_os)
        # klasördeki diğer bilgisayarların config dosyaları
        for fname, fch in core.list_configs(d):
            path = os.path.join(d, fname)
            if os.path.abspath(path) == os.path.abspath(cfg_path) or fch is None:
                continue
            text = _read(path)
            comp = find_computer(model, fch)
            system = core.config_system(text, fname) if is_dual(comp) else None
            if fch == this_ch and system in (None, comp.get("sys")):
                continue
            if comp and not is_dual(comp) and fname in left_files(comp):
                continue                     # çift açılıştan vazgeçilmiş: kalan öteki sistemin dosyası
            prev = (comp or {}).get("sys")
            use_system(comp, system)
            if comp is None or kovmate_history.body_hash(text) != comp.get("base_hash"):
                model, _, n, _ = import_config(model, text, split=True,
                                               name=None if comp else name_from_file(fname))
                notes += n
                if not fresh:
                    notes.append(T("{0} değişmiş; o bilgisayarın yapılandırması dosyadan okundu").format(fname))
            comp = find_computer(model, fch)
            if comp is not None:
                comp["file"] = fname
                use_system(comp, prev)
    except SetupError as e:
        notes.append(T('yapılandırma okunamadı: {0}').format(e))
    for c in model["computers"]:              # dosyası olan sistem öne gelir, boş olan değil
        if c["channel"] != this_ch and len(systems(c)) > 1 and not (c.get("base_hash") or c.get("zones")):
            use_system(c, systems(c)[1])
    # ayar imzası diskteki (modelle aynı) dosyadan hesaplanır: önceki sürümün imzası başka türlü alınmış olabilir
    if sh_text is not None and kovmate_history.body_hash(sh_text) == model.get("shared_hash"):
        model["shared_sem"] = sem_hash(sh_text)
        defs = {"computer_defs": parse_config_text(sh_text).get("computer", [])}
        for c in model["computers"]:          # birincili bilmeyen sürümün kaydettiği düzende yoktur
            c["primary"] = core.primary_of(defs, c["channel"])
    for c in [q for c in model["computers"] for q in [c] + list((c.get("parked") or {}).values())]:
        f = c.get("file")
        if f and os.path.exists(os.path.join(d, f)):
            t = _read(os.path.join(d, f))
            if kovmate_history.body_hash(t) == c.get("base_hash"):
                c["base_sem"] = sem_hash(t)
    if sh_text is not None:
        try:
            warnings += [T("common_config.toml: {0} tanınmıyor, yok sayıldı").format(t)
                         for t in core.unknown_shared(parse_config_text(sh_text))]
        except SetupError:
            pass
    try:
        for lv, msg in kovmate_history.check_files(cfg_path):
            if lv == "uyari":
                warnings.append(msg)
    except Exception:
        pass
    return {"model": model, "this_channel": this_ch, "notes": notes, "warnings": warnings + screen_warnings(model),
            "os": this_os, "hostname": socket.gethostname(), "host": kovmate_history.host_name(),
            "config_path": cfg_path, "config_dir": d, "shared_path": sp,
            "config_exists": cfg_text is not None,
            "split": sh_text is not None, "version": core.__version__,
            "activation": _activation(cfg_path) if cfg_text is not None else None,
            "form_factor": core.detect_form_factor(),
            "prefs": app_prefs(d)}


def _activation(cfg_path):
    try:
        return core.ensure_activation(cfg_path)
    except Exception as e:          # denetim uygulamayı açılmaz yapmasın
        return {"config": os.path.basename(cfg_path), "state": "ok", "problems": [],
                "warnings": [T("donanım denetlenemedi: {0}").format(e)]}


def _known(c, this_ch):
    return (int(c["channel"]) == int(this_ch) or c.get("base_hash") is not None
            or c.get("stamp") is not None or bool(c.get("zones")))


def restart_service(d):
    """Kaydedilen ya da alınan ayarlar kullanılsın diye servisi yeniden başlatır: {"ok", "output"}."""
    script = os.path.join(HERE, "kovmate.py")
    try:
        r = subprocess.run([_python_for_commands(), script, "--config", d, "restart"],
                           capture_output=True, encoding="utf-8", errors="replace", timeout=90,
                           env=dict(os.environ, KOVMATE_STOP_REASON="save", PYTHONIOENCODING="utf-8"),
                           creationflags=core.WIN_NO_WINDOW if core.IS_WINDOWS else 0)
        return {"ok": r.returncode == 0, "output": (r.stdout + r.stderr).strip()}
    except (OSError, subprocess.SubprocessError) as e:
        return {"ok": False, "output": str(e)}


def _save_text(model, c, ch, d, shared, mine):
    """Kaydedilecek dosya: (ad, metin, geçerli mi, denetim çıktısı). Ayarları değişmemişse diskteki metin."""
    fname, text = computer_file(model, c), None
    cur = os.path.join(d, c.get("file") or fname)
    if os.path.exists(cur) and c.get("stamp"):
        old = _read(cur)
        if kovmate_history.body_hash(old) == c.get("base_hash") \
                and not local_sem_changed(c, stamped_local(model, c["channel"], ch)[0]) and not _old_app_keys(old):
            text = old
    if text is None:
        text, _ = stamped_local(model, c["channel"], ch, assign=True)
    ok, out = check_text(text, shared, here=mine)
    return fname, text, ok, out


def save_this(cfg_path, model, channel, restart=False):
    """Klasöre yazar: common_config.toml ve bilinen tüm bilgisayarların config_<Ad>.toml'u
    (ayarları değişmeyen dosya olduğu gibi kalır). Bilgisayar adı değiştiyse eski dosya silinir
    (geçmişte kalır). settings.json'a bu bilgisayarın config'i, setup.json'a düzen yazılır."""
    model = _migrate_model(copy.deepcopy(model))
    ch = int(channel)
    d = os.path.dirname(os.path.abspath(cfg_path))
    sp = os.path.join(d, core.SHARED_FILE)
    me = find_computer(model, ch)
    if me is None:
        raise SetupError(T("kanal {0} için bilgisayar yok").format(ch))
    use_system(me, default_os_name())
    core.move_app_settings(d, cfg_path)       # dosyalar yazılınca eski yerindeki değerler kalkar
    # Ayarları değişmeyen dosya (yalnız açıklaması farklı olsa da) olduğu gibi bırakılır
    shared = None
    old_sp = core.shared_path(cfg_path)
    if os.path.exists(old_sp) and model.get("shared_stamp"):
        old = _read(old_sp)
        if kovmate_history.body_hash(old) == model.get("shared_hash") \
                and not shared_sem_changed(model, stamped_shared(model, ch)[0]) and not _old_app_keys(old):
            shared = old
    if shared is None:
        shared, _ = stamped_shared(model, ch, assign=True)
    # yazılacak config'ler: bu bilgisayar + bilinen, kullanılan diğerleri
    files = []        # (bilgisayar, işletim sistemi, dosya adı, metin)
    for c, system in [(c, q) for c in sorted(model["computers"], key=lambda c: c["channel"] != ch) for q in systems(c)]:
        mine = c is me and system == me.get("sys")
        with on_system(c, system):
            if c is not me and (not c.get("enabled", True) or not _known(c, ch)):
                continue
            fname, text, ok, out = _save_text(model, c, ch, d, shared, mine)
        if not ok:
            return {"ok": False, "check": out, "file": fname}
        if mine:
            my_out = out
        files.append((c, system, fname, text))
    os.makedirs(d, exist_ok=True)
    hist = kovmate_history.History(cfg_dir=d)
    written, removed = [], []

    def write(path, text, kind, name=None, channel=None):
        if os.path.exists(path):
            old = _read(path)
            if old == text:
                return
            try:     # üzerine yazılan hâl de geçmişte dursun (ör. elle yapılmış değişiklik)
                hist.record(kind, old, T("kovmate uygulaması kaydetmeden önce"), name=name, channel=channel)
            except OSError:
                pass
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        os.replace(tmp, path)
        written.append(path)
        try:
            hist.record(kind, text, T("kovmate uygulaması"), name=name, channel=channel)
        except OSError:
            pass

    write(sp, shared, "common")
    if old_sp != sp and os.path.exists(old_sp):        # v1.x common_config.toml kaldıysa
        os.remove(old_sp)
        removed.append(old_sp)
    for c, system, fname, text in files:
        path = os.path.join(d, fname)
        with on_system(c, system):
            old_f, c["file"] = c.get("file"), fname
        write(path, text, "config", name=fname, channel=c["channel"])
        if old_f and old_f != fname and os.path.exists(os.path.join(d, old_f)):
            try:
                hist.record("config", _read(os.path.join(d, old_f)),
                            T("yeniden adlandırılmadan önce ({0})").format(old_f), name=old_f, channel=c["channel"])
            except OSError:
                pass
            os.remove(os.path.join(d, old_f))
            removed.append(os.path.join(d, old_f))
    names = {fname for _, _, fname, _ in files}
    for c in model["computers"]:                       # çift açılıştan vazgeçilen bilgisayarın öteki sistemdeki dosyası
        for old_f in left_files(c):
            path = os.path.join(d, old_f)
            if old_f in names or not os.path.exists(path):
                continue
            text = _read(path)
            if kovmate_history.text_channel(text) == c["channel"]:
                hist.record("config", text, T("çift açılıştan vazgeçilmeden önce ({0})").format(old_f), name=old_f, channel=c["channel"])
                os.remove(path)
                removed.append(path)
    my_path = os.path.join(d, computer_file(model, me))
    if os.path.abspath(cfg_path) != os.path.abspath(my_path) and os.path.exists(cfg_path) \
            and os.path.basename(cfg_path) == core.LEGACY_LOCAL_FILE:
        os.remove(cfg_path)                            # v1.x config_<Ad>.toml
        removed.append(cfg_path)
    core.set_local_settings(d, active_config=os.path.basename(my_path), channel=ch)
    os.makedirs(os.path.dirname(setup_path(my_path)), exist_ok=True)
    with open(setup_path(my_path), "w", encoding="utf-8") as f:
        json.dump(model, f, ensure_ascii=False, indent=1)
    res = {"ok": True, "warnings": screen_warnings(model), "check": my_out, "path": my_path, "shared_path": sp, "written": written,
           "removed": removed, "model": model, "history": hist.dir}
    # devreye alma: henüz denetlenmediyse ya da engellendiyse (donanım değişmiş olabilir) yeniden
    # denetlenir; kullanıcının "yine de devreye al" kararı korunur
    if core.activation_gated(d):
        a = core.activation_state(my_path)
        if a is None or a.get("state") == "blocked":
            a = core.activate(my_path)
        res["activation"] = a
        if a.get("state") == "blocked":
            restart = False        # servis zaten başlamaz; nedenini uygulama gösterir
    if restart:
        res["restart"] = restart_service(d)
    return res


def export_files(model, channel, this_ch, cfg_dir=None, system=None):
    """Bir bilgisayar için common_config.toml + config_<Ad>.toml (kaydedilmiş hâl: klasörde varsa
    oradan). O bilgisayarın config'i hiç okunmadıysa (ve burada bölge tasarlanmadıysa) verilmez."""
    model = _migrate_model(copy.deepcopy(model))
    shared, _ = stamped_shared(model, this_ch)
    c = find_computer(model, channel)
    if c is None:
        raise SetupError(T('kanal {0} için bilgisayar yok').format(channel))
    use_system(c, system)
    fname = computer_file(model, c)
    local = None
    if _known(c, this_ch):
        local = stamped_local(model, channel, this_ch)[0]
        if cfg_dir and os.path.exists(os.path.join(cfg_dir, fname)):
            t = _read(os.path.join(cfg_dir, fname))
            if kovmate_history.body_hash(t) == c.get("base_hash"):
                local = t
    if cfg_dir and os.path.exists(os.path.join(cfg_dir, core.SHARED_FILE)):
        t = _read(os.path.join(cfg_dir, core.SHARED_FILE))
        if kovmate_history.body_hash(t) == model.get("shared_hash"):
            shared = t
    return {"common": shared, "config": local, "config_name": fname, "common_name": core.SHARED_FILE}


# ---------------------------------------------------------------------------
# Tüm config dosyaları tek zip'te (2.1-rc49): Profil → "Tüm config dosyalarını dışa aktar" ve İçe aktar
# ---------------------------------------------------------------------------
ZIP_MAX_BYTES = 5 * 1024 * 1024      # açılmış toplam boyut; config'ler birkaç KB'tır


def config_zip(model, this_ch, cfg_dir=None):
    """common_config.toml + bilinen, kullanılan her bilgisayarın config_<Ad>.toml'u. Config'i henüz
    okunmamış bilgisayarlar pakete girmez, adları "skipped" ile döner."""
    import base64
    import datetime
    import io
    import zipfile
    files, skipped = {}, []
    for c in sorted(model.get("computers", []), key=lambda c: c["channel"]):
        if not c.get("enabled", True):
            continue
        for system in systems(c):
            r = export_files(model, c["channel"], this_ch, cfg_dir, system)
            files[r["common_name"]] = r["common"]
            if r["config"]:
                files[r["config_name"]] = r["config"]
            else:
                skipped.append(c["name"])
    if not any(core.is_config_file(n) for n in files):
        raise SetupError(T("dışa aktarılacak yapılandırma yok; önce kaydedin"))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for n, t in files.items():
            z.writestr(n, t.encode("utf-8"))
    return {"name": "kovmate-config-" + datetime.datetime.now().strftime("%Y%m%d-%H%M") + ".zip",
            "data": base64.b64encode(buf.getvalue()).decode("ascii"), "files": list(files), "skipped": skipped}


def zip_config_files(data):
    """Zip'teki (base64) config dosyaları: {ad: metin}, common_config.toml başta. Diske açılmaz;
    klasör içindekiler de bulunur (en üstteki geçerli), config_backup ve diğer dosyalar atlanır."""
    import base64
    import io
    import zipfile
    import zlib
    found = {}
    left = ZIP_MAX_BYTES
    try:
        with zipfile.ZipFile(io.BytesIO(base64.b64decode(data or ""))) as z:
            for i in sorted(z.infolist(), key=lambda i: i.filename.replace("\\", "/").count("/")):
                *dirs, n = i.filename.replace("\\", "/").split("/")
                if n in found or not (n == core.SHARED_FILE or core.is_config_file(n)) \
                        or "config_backup" in dirs or "__MACOSX" in dirs:
                    continue
                with z.open(i) as f:
                    raw = f.read(left + 1)
                left -= len(raw)
                if left < 0:
                    raise SetupError(T("zip dosyası çok büyük"))
                found[n] = raw.decode("utf-8-sig")
    except (ValueError, zipfile.BadZipFile, zlib.error, EOFError, OSError, RuntimeError, NotImplementedError) as e:
        raise SetupError(T("zip dosyası okunamadı: {0}").format(e))
    if not found:
        raise SetupError(T("zip dosyasında yapılandırma yok (common_config.toml, config_<Ad>.toml)"))
    return {n: found[n] for n in sorted(found, key=lambda n: (n != core.SHARED_FILE, n))}


def import_zip(model, data):
    """Zip'teki tüm config'leri modele katar: önce ortak ayarlar, sonra bilgisayarlar. Bilgisayar adı
    ortak dosyadaki hâliyle kalır; dosya adı yalnız bilinmeyen bilgisayar için kullanılır.
    Dönüş: {"model", "items": [{file, kind, channel, notes} ya da {file, error}]}."""
    files = zip_config_files(data)
    split = True if core.SHARED_FILE in files else None
    items, seen = [], {}
    for n, text in files.items():
        try:
            if n == core.SHARED_FILE:
                parsed = parse_config_text(text)
                m = copy.deepcopy(model)
                m.setdefault("shared_general", {})
                import_shared(m, parsed, text)
                model, ch, notes, kind = m, None, [], "common"
            else:
                ch = inspect_file(text)["channel"]
                known = find_computer(model, ch) if ch is not None else None
                system = core.config_system(text, n) if is_dual(known) else None
                if (ch, system) in seen:
                    raise SetupError(T("kanal {0} zaten {1} dosyasından alındı").format(ch, seen[ch, system]))
                model, ch, notes, kind = import_config(
                    model, text, split=split, name=None if known else name_from_file(n),
                    os_name=system if known or not re.search("LOCALAPPDATA|Windows", n + text) else "windows")
                seen[ch, system] = n
            items.append({"file": n, "kind": kind, "channel": ch, "notes": notes})
        except (SetupError, KeyError, TypeError, ValueError, AttributeError) as e:
            items.append({"file": n, "error": str(e)})
    return {"model": model, "items": items}


# ---------------------------------------------------------------------------
# Tüm ayarları tek dosyada dışa/içe aktarma (2.1-rc5): yeni bilgisayara kendi ayarlarınızı
# getirmek için. Dosya: {"kovmate_settings": 1, "version", "date", "files": {ad: metin}}
# ---------------------------------------------------------------------------
BUNDLE_KEY = "kovmate_settings"


def bundle_export(cfg_dir):
    import datetime
    files = {}
    names = [core.SHARED_FILE] + [n for n, _ in core.list_configs(cfg_dir)]
    for n in names:
        p = os.path.join(cfg_dir, n)
        if os.path.exists(p):
            files[n] = _read(p)
    if not any(core.is_config_file(n) for n in files):
        raise SetupError(T("dışa aktarılacak yapılandırma yok; önce kaydedin"))
    now = datetime.datetime.now()
    data = {BUNDLE_KEY: 1, "version": core.__version__, "host": socket.gethostname(),
            "date": now.isoformat(timespec="seconds"), "files": files}
    return {"name": "kovmate-config-" + now.strftime("%Y%m%d-%H%M") + ".json",
            "text": json.dumps(data, ensure_ascii=False, indent=1)}


def bundle_from_zip(data):
    """Config zip'i -> ayar dosyası metni (sihirbazda .json yerine zip de seçilebilir)."""
    return json.dumps({BUNDLE_KEY: 1, "files": zip_config_files(data)}, ensure_ascii=False)


def bundle_parse(text):
    try:
        data = json.loads(text)
    except ValueError:
        data = None
    if not isinstance(data, dict) or data.get(BUNDLE_KEY) != 1 or not isinstance(data.get("files"), dict):
        raise SetupError(T("bu dosya bir kovmate yapılandırma yedeği değil (Dosyalar ve Aktarma → Yapılandırmayı yedekle)"))
    files = {}
    for n, t in data["files"].items():
        n = os.path.basename(str(n))
        if (n == core.SHARED_FILE or core.is_config_file(n)) and isinstance(t, str):
            files[n] = t
    if not any(core.is_config_file(n) for n in files):
        raise SetupError(T("yapılandırma yedeğinde bilgisayar yapılandırması yok"))
    return data, files


def bundle_inspect(text, scan=None):
    """Ayar dosyasındaki bilgisayarlar ve her birinin bu bilgisayarın donanımına uyup uymadığı."""
    import shutil
    import tempfile
    data, files = bundle_parse(text)
    if scan is None:
        scan = {"monitors": core._scan_monitors(), "receivers": core.find_receivers(),
                "directs": core.find_direct()}
    tmp = tempfile.mkdtemp(prefix="kovmate-import-")
    out = []
    try:
        for n, t in files.items():
            with open(os.path.join(tmp, n), "w", encoding="utf-8", newline="\n") as f:
                f.write(t)
        comps = {}
        if core.SHARED_FILE in files:
            try:
                for c in core.toml_load(os.path.join(tmp, core.SHARED_FILE)).get("computer", []):
                    comps[int(c.get("channel"))] = c
            except Exception:
                pass
        lvl = logging.root.manager.disable
        logging.disable(logging.CRITICAL)
        try:
            for n in sorted(files):
                if not core.is_config_file(n):
                    continue
                ch = kovmate_history.text_channel(files[n]) if kovmate_history else None
                c = comps.get(ch) or {}
                try:
                    chk = core.hardware_check(core.load_config(os.path.join(tmp, n)), **scan)
                except Exception as e:
                    chk = {"ok": False, "problems": [T("yapılandırma okunamadı: {0}").format(e)], "warnings": []}
                system = core.config_system(files[n], n) if c.get("os") == core.DUAL_OS else None
                out.append({"file": n, "channel": ch, "name": c.get("name") or name_from_file(n),
                            "os": system or c.get("os"), "check": chk})
        finally:
            logging.disable(lvl)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    ok = [x for x in out if x["check"]["ok"]]
    return {"host": data.get("host"), "date": data.get("date"), "version": data.get("version"),
            "computers": out, "suggested": ok[0]["file"] if len(ok) == 1 else None}


def add_system(model, channel):
    """Bilgisayarda bu işletim sistemi de var: eldeki yapılandırma öteki sistemin olarak kalır, bununki onun kopyasıyla başlar.
    Ekranlar kopyalanmaz (yer bu işletim sisteminden alınır); yere değil koordinata bağlı kenar ve köşeler geçmez."""
    model, now = _migrate_model(copy.deepcopy(model)), default_os_name()
    comp = find_computer(model, channel)
    if comp is None:
        raise SetupError(T('kanal {0} için bilgisayar yok').format(channel))
    other = next(q for q in core.SYSTEMS if q != now)
    if not is_dual(comp):
        set_os(comp, core.DUAL_OS, other)
    use_system(comp, other)
    src = copy.deepcopy({k: comp.get(k) for k in LOCAL_PARTS})
    use_system(comp, now)
    if comp["zones"] or comp.get("base_hash"):
        return model                      # bu sistemin yapılandırması zaten var
    comp["devices"], comp["local_hotkeys"], comp["extra"] = src["devices"] or {}, src["local_hotkeys"] or [], src["extra"] or {}
    comp["general"] = {k: v for k, v in (src["general"] or {}).items() if k != "backend"}
    for z in src["zones"] or []:
        i = z.get("screen")
        if not z.get("desktop") and not z.get("monitor") and i is not None and not z.get("legacy") and i < len(src["screens"] or []):
            z["monitor"] = src["screens"][i].get("monitor")
        z["screen"] = None
        if z.get("desktop") or z.get("monitor") and not z.get("legacy"):
            comp["zones"].append(z)
    return model


def bundle_apply(cfg_dir, text, fname, force=False, dual=False):
    """Ayar dosyasını config klasörüne yazar (üzerine yazılanlar geçmişe), fname'i bu bilgisayarın
    config'i yapar ve devreye almayı denetler."""
    _, files = bundle_parse(text)
    fname = os.path.basename(str(fname or ""))
    if fname not in files or not core.is_config_file(fname):
        raise SetupError(T("yapılandırma yedeğinde {0} yok").format(fname))
    os.makedirs(cfg_dir, exist_ok=True)
    hist = kovmate_history.History(cfg_dir=cfg_dir)
    written = []
    for n, t in files.items():
        p = os.path.join(cfg_dir, n)
        kind = "common" if n == core.SHARED_FILE else "config"
        ch = None if kind == "common" else kovmate_history.text_channel(t)
        if os.path.exists(p):
            old = _read(p)
            if old == t:
                continue
            try:
                hist.record(kind, old, T("içe aktarmadan önce"), name=n if kind == "config" else None, channel=ch)
            except OSError:
                pass
        with open(p + ".tmp", "w", encoding="utf-8", newline="\n") as f:
            f.write(t)
        os.replace(p + ".tmp", p)
        written.append(n)
        try:
            hist.record(kind, t, T("içe aktarıldı"), name=n if kind == "config" else None, channel=ch)
        except OSError:
            pass
    try:      # eski düzen kaydı yeni dosyalarla karışmasın: uygulama dosyalardan yeniden okur
        os.remove(core.setup_json_path(cfg_dir))
    except OSError:
        pass
    path = os.path.join(cfg_dir, fname)
    core.set_local_settings(cfg_dir, active_config=fname, channel=kovmate_history.text_channel(files[fname]))
    if dual:                                  # dosya aynı bilgisayarın öteki işletim sistemi için: buna da yapılandırma açılır
        st = load_state(path)
        r = save_this(path, add_system(st["model"], st["this_channel"]), st["this_channel"])
        if not r["ok"]:
            raise SetupError(r["check"])
        path = r["path"]
    a = core.activate(path, force=force)
    return {"ok": True, "path": path, "written": written, "activation": a}


# ---------------------------------------------------------------------------
# sunucu
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# komutlar: arayüzden kovmate komutlarını çalıştırma (çıktı sayfada akar)
# ---------------------------------------------------------------------------

_ARG = re.compile(r"^[\w.:+\-]{1,64}$")
SIMPLE_COMMANDS = ("status", "start", "stop", "restart", "enable", "disable", "check", "list",
                   "release-keys")
# kendiliğinden bitmeyen ya da uzun süren komutlar: "Durdur" ile kesilebilir
STOPPABLE = ("where", "log")


TERMINAL_ALLOW = ("status", "start", "stop", "restart", "enable", "disable", "log", "check", "list",
                  "switch", "key", "where", "check-follow", "check-quick-switch", "cookies", "release-keys", "display", "pause", "resume",
                  "history", "restore", "activate", "diagnose", "hardware", "update")
TERMINAL_DENY = ("run", "setup", "init-config", "uninstall")


def _arg(v):
    v = str(v)
    if not _ARG.match(v):
        raise SetupError(T("geçersiz değer: {0}").format(v))
    return v


def _channel_arg(v):
    ch = int(v)
    if ch not in (1, 2, 3):
        raise SetupError(T("kanal 1, 2 ya da 3 olmalı"))
    return str(ch)


def build_command(cmd, p):
    """Arayüzdeki komut adını ve seçeneklerini adımlara çevirir (beyaz liste).
    Adım: {"args": [...], "always": bool, "stop": bool} — always: önceki adım durdurulsa da çalışır."""
    def step(*a, always=False, stop=False):
        return {"args": list(a), "always": always, "stop": stop}
    if cmd in SIMPLE_COMMANDS:
        return [step(cmd)]
    if cmd == "version":
        return [step("--version")]
    if cmd == "update":
        to = str(p.get("to") or "")
        if to and not (kovmate_update and kovmate_update.version_key(to)):
            raise SetupError(T("v{0} güncelleme kaynağında yok.").format(to))
        return [step("update", "-y", *(["--to", to] if to else []))]
    if cmd == "pause":
        return [step("pause", str(max(0, min(int(p.get("minutes") or 0), 24 * 60))))]
    if cmd == "resume":
        return [step("resume")]
    if cmd == "log":
        n = max(1, min(int(p.get("n") or 50), 5000))
        return [step("log", "-n", str(n), *(["-f"] if p.get("follow") else []), stop=bool(p.get("follow")))]
    if cmd == "where":
        return [step("where", stop=True)]
    if cmd == "switch":
        a = ["switch", _channel_arg(p.get("channel"))]
        if p.get("only") in ("keyboard", "mouse"):
            a += ["--only", p["only"]]
        disp = p.get("display")
        if isinstance(disp, str) and disp and re.fullmatch(r"[^\s-][^\r\n]{0,63}", disp):
            a += ["--display", disp]
        return [step(*a)]
    if cmd == "key":
        a = ["key", _channel_arg(p.get("channel"))]
        if p.get("what") in ("all", "devices", "monitors"):
            a += ["--what", p["what"]]
        return [step(*a)]
    if cmd == "cookies":
        return [step(cmd)]              # v2.2: yalnız okur, servis durdurulmadan çalışır
    if cmd in ("check-quick-switch", "check-follow"):
        # testler servisle aynı anda çalışmamalı: gerekirse servis durdurulup sonra başlatılır
        running = False
        if p.get("stop_service", True):
            try:
                running = core.svc_running()[0]
            except Exception:
                running = False
        steps = [dict(step("stop"), reason="test")] if running else []
        steps.append(step(cmd))
        if running:
            steps.append(step("start", always=True))
        return steps
    if cmd == "display":
        sub = p.get("sub")
        if sub in ("list", "diag"):
            return [step("display", sub)]
        if sub == "set":
            a = ["display", "set"] + (["-f"] if p.get("force") else [])
            return [step(*a, _arg(p.get("monitor")), _arg(p.get("input")))]
        if sub == "switch":
            return [step("display", "switch", _channel_arg(p.get("channel")),
                         *[_arg(d) for d in (p.get("displays") or [])])]
        if sub == "layout":
            return [step("display", "layout", _arg(p.get("layout")))]
        raise SetupError(T("bilinmeyen monitör komutu: {0}").format(sub))
    if cmd == "restore":
        return [step("restore", str(int(p.get("id"))))]
    if cmd == "diagnose":
        return [step("diagnose")]
    if cmd == "syscheck":
        return [step("--version", always=True), step("status", always=True), step("check", always=True),
                step("list", always=True), step("display", "list", always=True)]
    if cmd == "uninstall":
        return [step("uninstall", "-y", *(["--purge"] if p.get("purge") else []))]
    if cmd == "raw":
        # Sistem → Terminal: yalnız kovmate alt komutları (kabuk yok; argümanlar listeyle verilir)
        import shlex
        try:
            args = shlex.split(str(p.get("line") or ""), posix=not core.IS_WINDOWS)
        except ValueError as e:
            raise SetupError(T("geçersiz komut satırı: {0}").format(e))
        args = [a.strip('"') for a in args]
        if args and args[0] in ("kovmate", "kovmate.py"):
            args = args[1:]
        if not args:
            raise SetupError(T("komut yok"))
        sub = next((a for a in args if not a.startswith("-")), None)
        if sub in TERMINAL_DENY or any(a in ("-c", "--config", "--log", "--pause") or a.startswith("--config=")
                                       for a in args):
            raise SetupError(T("Bu komut terminalden çalıştırılamaz: {0}").format(" ".join(args)))
        if sub is None and not any(a in ("--version", "-h", "--help") for a in args):
            raise SetupError(T("komut yok"))
        if sub is not None and sub not in TERMINAL_ALLOW:
            raise SetupError(T("bilinmeyen komut: {0} (yardım: --help)").format(sub))
        return [step(*args, stop=True)]
    raise SetupError(T("bilinmeyen komut: {0}").format(cmd))


def _python_for_commands():
    """Windows'ta pythonw'nun çıktısı yok: komutlar penceresiz python.exe ile çalıştırılır."""
    exe = sys.executable
    if core.IS_WINDOWS and os.path.basename(exe).lower() == "pythonw.exe":
        alt = os.path.join(os.path.dirname(exe), "python.exe")
        if os.path.exists(alt):
            exe = alt
    return exe


class Job:
    def __init__(self, jid, steps, cfg_path, lang, title="", on_done=None):
        self.id, self.steps, self.cfg_path = jid, steps, cfg_path
        self.lang, self.title, self.on_done = lang, title, on_done
        self.out = []            # metin parçaları
        self.size = 0
        self.lock = threading.Lock()
        self.done = False
        self.cancelled = False
        self.proc = None
        self.results = []        # her adım: {"cmd": "...", "rc": n}
        self.stoppable = any(st.get("stop") for st in steps)
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _write(self, text):
        with self.lock:
            self.out.append(text)
            self.size += len(text)

    def _run(self):
        script = os.path.join(HERE, "kovmate.py")
        env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
        if self.lang:
            env["KOVMATE_LANG"] = self.lang
        if any(st["args"][:1] in (["uninstall"], ["update"]) for st in self.steps):
            env["KOVMATE_PROGRESS"] = "1"       # 2.1-rc46: kaldırma penceresinde ilerleme çubuğu ("##progress N")
        multi = len(self.steps) > 1
        for st in self.steps:
            if self.cancelled and not st.get("always"):
                continue
            shown = "kovmate " + " ".join(st["args"])
            if multi:
                self._write(("" if not self.results else "\n") + "$ " + shown + "\n")
            kw = {}
            if core.IS_WINDOWS:
                kw["creationflags"] = core.WIN_NO_WINDOW
            else:
                kw["start_new_session"] = True      # durdurunca alt süreçler (journalctl) de kapansın
            rc = None
            senv = dict(env)
            if st["args"][:1] == ["check-quick-switch"]:      # "##key …" satırları: geri sayım, tuş başına ✓/✗
                senv["KOVMATE_PROGRESS"] = "1"
            if st.get("reason"):
                senv["KOVMATE_STOP_REASON"] = st["reason"]
            try:
                self.proc = subprocess.Popen(
                    [_python_for_commands(), script, "--config", self.cfg_path] + st["args"],
                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    env=senv,
                    cwd=os.path.expanduser("~"), **kw)
                import codecs
                dec = codecs.getincrementaldecoder("utf-8")("replace")
                fd = self.proc.stdout.fileno()
                while True:
                    b = os.read(fd, 4096)
                    if not b:
                        break
                    self._write(dec.decode(b))
                self._write(dec.decode(b"", final=True))
                rc = self.proc.wait()
                self.proc.stdout.close()
            except OSError as e:
                self._write(T("Komut çalıştırılamadı: {0}").format(e) + "\n")
                rc = -1
            self.results.append({"cmd": shown, "rc": rc, "cancelled": self.cancelled})
        self.proc = None
        self.done = True
        if self.on_done:
            try:
                self.on_done(self)
            except Exception:
                pass

    def text(self):
        with self.lock:
            return "".join(self.out)

    def cancel(self):
        self.cancelled = True
        p = self.proc
        if p is None or p.poll() is not None:
            return
        try:
            if core.IS_WINDOWS:
                p.terminate()
            else:
                os.killpg(p.pid, signal.SIGINT)     # Ctrl+C gibi: komut temizlik yapabilsin
                threading.Timer(2.0, self._kill_hard, args=(p,)).start()
        except (OSError, ProcessLookupError):
            pass

    @staticmethod
    def _kill_hard(p):
        if p.poll() is None:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except (OSError, ProcessLookupError):
                pass

    def info(self, pos):
        with self.lock:
            text = "".join(self.out)
        return {"id": self.id, "pos": len(text), "out": text[pos:], "done": self.done,
                "results": list(self.results), "stoppable": self.stoppable,
                "cancelled": self.cancelled}


class Jobs:
    KEEP = 20

    def __init__(self):
        self.jobs = {}
        self.n = 0
        self.lock = threading.Lock()

    def start(self, steps, cfg_path, lang=None, title="", on_done=None):
        with self.lock:
            busy = [j for j in self.jobs.values() if not j.done]
            if busy:
                raise SetupError(T("Önceki komut hâlâ çalışıyor; önce bitmesini bekleyin ya da durdurun."))
            self.n += 1
            job = Job(str(self.n), steps, cfg_path, lang, title, on_done)
            self.jobs[job.id] = job
            for old in sorted(self.jobs, key=int)[:-self.KEEP]:
                del self.jobs[old]
            return job

    def get(self, jid):
        job = self.jobs.get(str(jid))
        if job is None:
            raise SetupError(T("komut bulunamadı"))
        return job

    def wait_update(self, limit=900):
        """Sayfa kapatılsa da süren güncelleme yarıda kesilmez."""
        for j in list(self.jobs.values()):
            if not j.done and any(st["args"][:2] == ["update", "-y"] for st in j.steps):
                j.thread.join(limit)

    def stop_all(self):
        for j in list(self.jobs.values()):
            if not j.done:
                j.cancel()


def system_info(cfg_path):
    """Ana sayfa ve Sistem sayfası için özet (komut çalıştırmadan, hızlı)."""
    info = {"version": core.__version__, "os": default_os_name(), "config_path": cfg_path,
            "shared_path": core.shared_path(cfg_path), "app_dir": os.path.dirname(HERE) if os.path.basename(HERE) == "scripts" else HERE,
            "python": sys.version.split()[0]}
    info["os_name"], info["os_build"] = os_detail()
    try:
        info["running"], info["pid"] = core.svc_running()
    except Exception:
        info["running"], info["pid"] = None, None
    try:
        info["enabled"] = core.svc_enabled()
    except Exception:
        info["enabled"] = None
    info["paused"] = core.read_pause()     # 2.1-rc22: {"until": epoch | None} ya da None
    info["log"] = core.win_log_path() if core.IS_WINDOWS else "journalctl --user -u kovmate"
    info["logs_dir"] = core.logs_dir(os.path.dirname(os.path.abspath(cfg_path)))
    info["log_file"] = core.IS_WINDOWS
    try:
        info["log_size"] = os.path.getsize(core.win_log_path()) if core.IS_WINDOWS else None
    except OSError:
        info["log_size"] = 0
    info["log_days"] = core.log_days(os.path.dirname(os.path.abspath(cfg_path)))
    d = os.path.dirname(os.path.abspath(cfg_path))
    info["config_dir"] = d
    info["settings_path"] = core.settings_path(d)
    info["home_dir"] = core.home_of(d)
    info["update"] = kovmate_update.info(d) if kovmate_update else None
    info["gnome_ext"] = core.gnome_ext_state()
    info["activity_path"] = Activity(d).path
    try:
        h = kovmate_history.History(cfg_dir=d)
        info["history_dir"] = h.dir
        info["history_count"] = len(h.entries())
    except Exception:
        info["history_dir"], info["history_count"] = None, 0
    try:
        info["config_ok"] = core.config_check(cfg_path, quiet=True, history=False, say=lambda s: None) == 0
    except Exception:
        info["config_ok"] = False
    return info


def history_list(cfg_dir=None):
    h = kovmate_history.History(cfg_dir=cfg_dir)
    out = []
    for e in reversed(h.entries()):
        out.append({"id": e["id"], "file": e.get("name") or e["kind"], "kind": e["kind"], "key": e.get("key"),
                    "rev": e.get("rev") if e.get("stamped") else None,
                    "writer": e.get("writer"), "date": e.get("date") or e.get("recorded"),
                    "recorded": e.get("recorded"), "source": e.get("source"),
                    "findings": e.get("findings", [])})
    return {"dir": h.dir, "entries": out}


def history_show(no, cfg_dir=None):
    h = kovmate_history.History(cfg_dir=cfg_dir)
    e = h.get(str(no))
    if not e:
        raise SetupError(T("Geçmişte {0} numaralı kayıt yok. Liste: kovmate history").format(no))
    out = {"id": e["id"], "text": h.text(e), "name": e.get("name") or e["kind"]}
    out.update(current_file_for(e, cfg_dir))
    return out


def current_file_for(e, cfg_dir):
    """Geçmiş kaydının bugünkü karşılığı (karşılaştırma için): aynı adlı dosya; yoksa
    config için aynı kanalın config_<Ad>.toml'u (bilgisayarın adı değişmiş olabilir)."""
    d = cfg_dir or kovmate_history.config_dir()
    name = os.path.basename(str(e.get("name") or ""))
    cands = []
    if e.get("kind") == "common":
        cands = [core.SHARED_FILE, core.LEGACY_SHARED_FILE]
    else:
        if name and core.is_config_file(name):
            cands.append(name)
        ch = None
        key = str(e.get("key") or "")
        if key.startswith("config:"):
            try:
                ch = int(key.split(":", 1)[1])
            except ValueError:
                ch = None
        cands += [n for n, c in core.list_configs(d) if ch is not None and c == ch and n not in cands]
    for n in cands:
        path = os.path.join(d, n)
        if os.path.isfile(path):
            try:
                with open(path, encoding="utf-8-sig") as f:
                    return {"current_name": n, "current": f.read().replace("\r\n", "\n")}
            except OSError:
                continue
    return {"current_name": None, "current": None}


# 2.1-rc28 (kullanıcı: "Kurulum->Klasorler menusundeki dosyalar oldugu frame de edit edilebilmeli. ayni configte
# oldugu gibi. klasorler ise isletim sisteminin dosya gezgininde acilabilmeli"): Sistem → Dosya konumları.
# Yalnız bilinen yerler (anahtarla); istemci yol göndermez.
def known_paths(cfg_path):
    i = system_info_paths(cfg_path)
    return {"app": i["app_dir"], "home": i["home_dir"], "config": i["config_path"], "shared": i["shared_path"],
            "settings": i["settings_path"], "log": i["log_path"], "activity": i["activity_path"],
            "history": i["history_dir"], "logs": i["logs_dir"],
            "configdir": os.path.dirname(os.path.abspath(i["config_path"])), "settingsdir": os.path.dirname(i["settings_path"])}


def list_logs(cfg_path):
    """2.1-rc29: logs/ klasöründeki dosyalar (ad, boyut, değişme zamanı), yeniden eskiye."""
    d = known_paths(cfg_path)["logs"]
    out = []
    if d and os.path.isdir(d):
        for n in os.listdir(d):
            fp = os.path.join(d, n)
            if os.path.isfile(fp):
                st = os.stat(fp)
                out.append({"name": n, "size": st.st_size, "mtime": st.st_mtime})
    out.sort(key=lambda x: -x["mtime"])
    return {"dir": d, "files": out}


def delete_logs(cfg_path, names=None):
    """2.1-rc32 (kullanıcı: "Gunlukler logs klasorunun sag tarafında da cop kutusu olsun ve tum logları silsin"): logs/
    klasöründeki dosyaları siler; names None ise hepsini. Kullanımdaki dosya (Windows'ta servis günlüğü) silinemezse
    "failed" listesinde döner."""
    d = known_paths(cfg_path)["logs"]
    if not d or not os.path.isdir(d):
        return {"deleted": [], "failed": []}
    if names is None:
        names = [n for n in os.listdir(d) if os.path.isfile(os.path.join(d, n))]
    deleted, failed = [], []
    for n in names:
        n = str(n)
        if not n or n != os.path.basename(n) or n in (".", ".."):
            raise SetupError(T("geçersiz dosya: {0}").format(n))
        fp = os.path.join(d, n)
        if not os.path.isfile(fp):
            continue
        try:
            os.remove(fp)
            deleted.append(n)
        except OSError:
            try:                         # kullanımdaki günlük: silinemiyorsa boşalt
                open(fp, "w").close()
                deleted.append(n)
            except OSError:
                failed.append(n)
    return {"deleted": deleted, "failed": failed}


def system_info_paths(cfg_path):
    d = os.path.dirname(os.path.abspath(cfg_path))
    try:
        hdir = kovmate_history.History(cfg_dir=d).dir
    except Exception:
        hdir = None
    return {"app_dir": os.path.dirname(HERE) if os.path.basename(HERE) == "scripts" else HERE,
            "home_dir": core.home_of(d), "config_path": cfg_path, "shared_path": core.shared_path(cfg_path),
            "settings_path": core.settings_path(d), "log_path": core.win_log_path() if core.IS_WINDOWS else None,
            "activity_path": Activity(d).path, "history_dir": hdir, "logs_dir": core.logs_dir(d)}


def open_in_file_manager(path):
    """Klasörü (dosyaysa bulunduğu klasörü, Windows'ta dosya seçili) işletim sisteminin dosya gezgininde açar."""
    if not path or not os.path.exists(path):
        raise SetupError(T("bulunamadı: {0}").format(path or "–"))
    if os.environ.get("KOVMATE_NO_OPEN"):           # testler
        return path
    folder = path if os.path.isdir(path) else os.path.dirname(path)
    try:
        _open_fm(path, folder)
    except OSError as e:                             # ör. xdg-open kurulu değil
        raise SetupError(T("dosya gezgini açılamadı: {0}").format(e))
    return folder


def _open_fm(path, folder):
    if core.IS_WINDOWS:
        if os.path.isfile(path):
            subprocess.Popen(["explorer", "/select,", path])
        else:
            os.startfile(folder)                     # noqa: S606 (yerel, bilinen yol)
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-R", path] if os.path.isfile(path) else ["open", folder])
    else:
        subprocess.Popen(["xdg-open", folder], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


def open_key_path(cfg_path, key):
    """2.1-rc33 (kullanıcı: "dosya ismi olan her yerde o isme tıklandığında dosya gezgini ile dosyanın olduğu yer
    açılsın"): dosya gezgininde açılacak yol. İstemci yol göndermez, yalnız anahtar: bilinen yerler (`known_paths`),
    `logs/<ad>`, `cfg/<ad>` (config klasöründeki common_config.toml / config_*.toml / settings.json; dosya henüz yoksa
    klasör), `hist/<no>` (Profil geçmişindeki kaydın kopyası)."""
    kp = known_paths(cfg_path)
    one = lambda n: bool(n) and n == os.path.basename(n) and n not in (".", "..")
    if key.startswith("logs/"):
        n = key[5:]
        if not one(n) or not kp["logs"]:
            raise SetupError(T("geçersiz dosya: {0}").format(key))
        return os.path.join(kp["logs"], n)
    if key.startswith("cfg/"):
        n = key[4:]
        if not one(n) or not (n == core.SHARED_FILE or core.is_config_file(n) or n == os.path.basename(kp["settings"] or "")):
            raise SetupError(T("geçersiz dosya: {0}").format(key))
        d = kp["settingsdir"] if n == os.path.basename(kp["settings"] or "") else kp["configdir"]
        fp = os.path.join(d, n)
        return fp if os.path.exists(fp) else d
    if key.startswith("export/") and kovmate_profile:        # ortak klasöre dışa aktarılan dosya
        try:
            return kovmate_profile.export_path(cfg_path, key[7:])
        except (kovmate_profile.ProfileError, kovmate_profile.kovmate_update.UpdateError) as e:
            raise SetupError(str(e))
    if key.startswith("hist/"):
        h = kovmate_history.History(cfg_dir=os.path.dirname(os.path.abspath(cfg_path)))
        try:
            e = h.get(key[5:])
        except ValueError:
            e = None
        if not e or not one(str(e.get("file") or "")):
            raise SetupError(T("geçersiz dosya: {0}").format(key))
        fp = os.path.join(h.dir, e["file"])
        return fp if os.path.exists(fp) else h.dir
    if key not in kp:
        raise SetupError(T("geçersiz dosya: {0}").format(key))
    return kp[key]


def view_known_file(cfg_path, key, limit=200_000):
    kp = known_paths(cfg_path)
    if key.startswith("logs/"):          # logs klasöründeki bir dosya (yalnız ad; alt klasör ya da .. yok)
        n = key[5:]
        if not n or n != os.path.basename(n) or n in (".", "..") or not kp["logs"]:
            raise SetupError(T("geçersiz dosya: {0}").format(key))
        p = os.path.join(kp["logs"], n)
    else:
        p = kp.get(key)
    if not (key in ("settings", "log", "activity") or key.startswith("logs/")) or not p:
        raise SetupError(T("geçersiz dosya: {0}").format(key))
    if not os.path.exists(p):
        return {"exists": False, "text": "", "path": p, "cut": False}
    with open(p, "rb") as f:
        f.seek(0, 2)
        size = f.tell()
        f.seek(max(0, size - limit))
        data = f.read().decode("utf-8", "replace")
    return {"exists": True, "text": data, "path": p, "cut": size > limit}


def write_settings_file(cfg_path, text):
    """settings.json'u elle düzenleme: geçerli JSON nesnesi olmalı; eski hâli .bak olarak kalır."""
    p = known_paths(cfg_path)["settings"]
    try:
        data = json.loads(text)
    except ValueError as e:
        return {"ok": False, "check": T("HATA: geçersiz JSON: {0}").format(e)}
    if not isinstance(data, dict):
        return {"ok": False, "check": T("HATA: settings.json bir JSON nesnesi olmalı")}
    if os.path.exists(p):
        with open(p, "rb") as f:
            old = f.read()
        with open(p + ".bak", "wb") as f:
            f.write(old)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text if text.endswith("\n") else text + "\n")
    os.replace(tmp, p)
    return {"ok": True, "path": p}


def write_file(cfg_path, name, text):
    """Profil → elle düzenleme: dosyayı denetleyip olduğu gibi (açıklamalarıyla) yazar;
    damgası yenilenir (rev+1, bu bilgisayar). Dönüş: {"ok", "check", "path"}."""
    d = os.path.dirname(os.path.abspath(cfg_path))
    name = os.path.basename(str(name or ""))
    if name != core.SHARED_FILE and not core.is_config_file(name):
        raise SetupError(T("geçersiz dosya adı: {0}").format(name))
    path = os.path.join(d, name)
    text = text.replace("\r\n", "\n")
    try:
        kind = "common" if name == core.SHARED_FILE else "config"
        data = parse_config_text(text)
        if kind == "config" and not isinstance((data.get("general") or {}).get("this_channel"), int):
            raise SetupError(T("yapılandırmada [general] this_channel yok; hangi bilgisayara ait bilinmiyor"))
    except SetupError as e:
        return {"ok": False, "check": T('HATA: {0}').format(e)}
    if kind == "common":
        own = core.resolve_active_config(d)
        ok, out = check_text(_read(own), text) if own and os.path.exists(own) else (True, "")
    else:
        sp = os.path.join(d, core.SHARED_FILE)
        ok, out = check_text(text, _read(sp) if os.path.exists(sp) else None)
    if not ok:
        return {"ok": False, "check": out}
    old = _read(path) if os.path.exists(path) else None
    st = (kovmate_history.parse_stamp(old) if old else None) or kovmate_history.parse_stamp(text) or {}
    this_ch = kovmate_history.text_channel(_read(cfg_path)) if os.path.exists(cfg_path) else None
    try:
        me = core.this_computer_name(core.load_config(cfg_path)) if os.path.exists(cfg_path) else None
    except (SystemExit, Exception):      # kayıtlı yapılandırma bozuksa ağ adı yazılır
        me = None
    new = kovmate_history.stamp(text, kind, st.get("rev", 0) + 1, this_ch, st.get("base") if kind == "config" else None, me,
                                ident=kovmate_history.host_id())
    hist = kovmate_history.History(cfg_dir=d)
    if old is not None:
        try:
            hist.record(kind, old, T("elle düzenlemeden önce"), name=name)
        except OSError:
            pass
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(new)
    os.replace(tmp, path)
    try:
        hist.record(kind, new, T("kovmate uygulaması (elle düzenleme)"), name=name)
    except OSError:
        pass
    return {"ok": True, "check": out, "path": path}


class Activity:
    """Ayar uygulamasından yapılan işlemlerin kaydı (config klasöründe activity_log.jsonl).
    Her satır: {"time", "action", "detail", "ok", "output"}. Son KEEP kayıt tutulur."""
    KEEP = 1000
    OUT_MAX = 20000

    def __init__(self, cfg_dir):
        self.cfg_dir = cfg_dir
        # 2.1-rc8: tüm günlüklerle birlikte logs/ klasöründe (eski yerdeki kayıt taşınır)
        self.path = os.path.join(core.logs_dir(cfg_dir), core.ACTIVITY_LOG)
        if os.path.exists(os.path.join(cfg_dir, core.ACTIVITY_LOG)):
            try:
                core.migrate_logs(cfg_dir)
            except Exception:
                pass

    def add(self, action, detail="", ok=True, output=None):
        # 2.1-rc24 (kullanıcı: "Gunluk kaydi ile ilgili ayarlardan islem kaydida etkilensin"): Sistem → Günlük
        # kaydı işlem kaydına da uygulanır: "Günlük tutma" yazmaz, "Son N gün" eskileri siler.
        days = core.log_days(self.cfg_dir)
        if days == 0:
            return
        e = {"time": kovmate_history.now_text(), "host": core.machine_name(), "action": action,
             "detail": detail, "ok": bool(ok)}
        if output:
            out = str(output)
            e["output"] = out if len(out) <= self.OUT_MAX else "…" + out[-self.OUT_MAX:]
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")
        if days > 0:
            self.prune(days)
        try:
            if os.path.getsize(self.path) > 4_000_000 or self._count() > self.KEEP * 1.2:
                lines = open(self.path, encoding="utf-8").read().splitlines()[-self.KEEP:]
                with open(self.path, "w", encoding="utf-8") as f:
                    f.write("\n".join(lines) + "\n")
        except OSError:
            pass

    def stamp(self):
        """Kayıt değişti mi (açık pencere birkaç saniyede bir sorar)."""
        try:
            st = os.stat(self.path)
        except OSError:
            return "-"
        return "%d-%d" % (st.st_mtime_ns, st.st_size)

    def prune(self, days):
        """days günden eski kayıtları siler (zamanı okunamayan satır kalır)."""
        cut = datetime.datetime.now().astimezone() - datetime.timedelta(days=days)
        try:
            with open(self.path, encoding="utf-8") as f:
                lines = f.read().splitlines()
        except OSError:
            return
        keep = []
        for l in lines:
            try:
                t = datetime.datetime.fromisoformat(json.loads(l)["time"])
                if t.tzinfo is None:
                    t = t.astimezone()
                if t < cut:
                    continue
            except (ValueError, KeyError, TypeError):
                pass
            keep.append(l)
        if len(keep) != len(lines):
            with open(self.path, "w", encoding="utf-8") as f:
                f.write("\n".join(keep) + ("\n" if keep else ""))

    def _count(self):
        with open(self.path, encoding="utf-8") as f:
            return sum(1 for _ in f)

    def entries(self, limit=500):
        try:
            with open(self.path, encoding="utf-8") as f:
                lines = f.read().splitlines()
        except OSError:
            return []
        out = []
        for l in reversed(lines):
            try:
                out.append(json.loads(l))
            except ValueError:
                continue
            if len(out) >= limit:
                break
        return out

    def clear(self):
        try:
            os.remove(self.path)
        except OSError:
            pass


def start_installed(cfg_dir, timeout=40):
    """Kurulu sürümün ayar sunucusunu tarayıcı açmadan başlatır, adresini döndürür. Adres, sunucunun ekrana yazdığı
    satırdan alınır: geçilen sürüm bu özellikten eski de olsa çalışır."""
    script = os.path.join(core.scripts_dir(), "kovmate.py")
    if not os.path.exists(script):
        raise SetupError(T("kovmate bu bilgisayarda kurulu değil; önce kurulum paketini çalıştırın."))
    # boru değil dosya: bu süreç kapanınca yeni sunucunun yazdıkları hata vermesin
    fd, out = tempfile.mkstemp(prefix="kovmate-setup-", suffix=".log")
    kw = {"creationflags": 0x00000200 | core.WIN_NO_WINDOW} if core.IS_WINDOWS else {"start_new_session": True}
    try:
        with os.fdopen(fd, "wb") as f:
            p = subprocess.Popen([core.win_python_paths()[0] if core.IS_WINDOWS else sys.executable, script,
                                  "--config", cfg_dir, "setup", "--no-browser"], cwd=os.path.expanduser("~"),
                                 env=dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8"), close_fds=True,
                                 stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT, **kw)
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            dead = p.poll() is not None
            with open(out, "rb") as f:
                m = re.search(rb"(http://127\.0\.0\.1:\d+/\?t=[\w-]+)\s", f.read())
            if m and not dead:
                return m[1].decode("ascii")
            if dead:
                break
            time.sleep(0.1)
        else:
            p.kill()
        raise SetupError(T("Yeni sürüm kendiliğinden açılamadı. Bu sayfayı kapatıp kovmate'i menüden açın."))
    except OSError as e:
        raise SetupError(T("Komut çalıştırılamadı: {0}").format(e))
    finally:
        try:
            os.remove(out)          # Windows'ta sunucu açıkken silinemez; geçici klasörde küçük bir dosya kalır
        except OSError:
            pass


class SetupServer:
    IDLE_EXIT = 90          # sayfa kapandıktan bu kadar sonra çık (yenilenince aynı sunucu sürsün)
    # 26.12 (kullanıcı: "belirli bir süre sonra refresh ettiğimde sayfa yüklenmyor"): tarayıcı arka plandaki sekmeyi
    # uyutunca yaşam sinyali kesilir ama sayfa hâlâ açıktır. Kapandığını bildirmeyen sayfa için bu kadar beklenir
    # (tarayıcı çökerse ya da uyuyan sekme kapatılırsa süreç sonsuza dek kalmasın).
    LOST_EXIT = 3 * 24 * 3600
    BYE_GRACE = 5           # kapanan sayfanın yoldaki istekleri onu yeniden açık saydırmasın

    def __init__(self, cfg_path, port=0):
        self.cfg_path = cfg_path
        self.token = secrets.token_urlsafe(18)
        self.last_seen = time.monotonic()
        self.seen_page = False
        self.pages, self.closed_pages = set(), {}      # açık sayfalar; kapandığını bildirenler → zamanı
        self.stop = threading.Event()
        self.jobs = Jobs()
        self.relaunch_lock, self.next_url = threading.Lock(), None
        owner = self

        class Handler(BaseHTTPRequestHandler):
            server_version = "kovmate-setup"

            def log_message(self, fmt, *a):
                pass

            def _host_ok(self):
                host = (self.headers.get("Host") or "").split(":")[0]
                return host in ("127.0.0.1", "localhost")

            def _send(self, code, body, ctype="application/json; charset=utf-8"):
                data = body if isinstance(body, bytes) else body.encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Referrer-Policy", "no-referrer")
                try:
                    self.end_headers()
                    self.wfile.write(data)
                except ConnectionError:         # sayfa yanıtı beklemeden kapandı ya da yenilendi
                    self.close_connection = True

            def _json(self, code, obj):
                self._send(code, json.dumps(obj, ensure_ascii=False))

            def do_GET(self):
                if not self._host_ok():
                    return self._send(403, "yasak", "text/plain; charset=utf-8")
                u = urlparse(self.path)
                if u.path in ("/", "/index.html"):
                    if parse_qs(u.query).get("t", [""])[0] != owner.token:
                        return self._send(403, T("Bu adres süresi geçmiş bir oturuma ait. "
                                          "kovmate setup komutunu yeniden çalıştırın."),
                                          "text/plain; charset=utf-8")
                    with open(UI_FILE, "rb") as f:
                        html = f.read().replace(b"__MX_TOKEN__", owner.token.encode())
                    with open(os.path.join(os.path.dirname(UI_FILE), "ui_layout.js"), "rb") as f:      # yerleşim katmanı
                        html = html.replace(b'<script src="ui_layout.js"></script>', b"<script>\n" + f.read() + b"</script>")
                    cat = kovmate_i18n.catalog() if kovmate_i18n else {}
                    lang = kovmate_i18n.language() if kovmate_i18n else "tr"
                    i18n = json.dumps({"lang": lang, "en": cat}, ensure_ascii=False)
                    i18n = i18n.replace("</", "<\\/")      # </script> kaçışı
                    html = html.replace(b"/*__MX_I18N__*/null", i18n.encode("utf-8"))
                    owner.seen_page = True
                    owner.last_seen = time.monotonic()
                    return self._send(200, html, "text/html; charset=utf-8")
                if u.path == "/api/drag":
                    # 2.1-rc45 (kullanıcı: "Dosya isimlerinin oldugu dosyalarda surukle-bırak ozellği ile de dışarıya
                    # kopyalabilelim"): sürüklenen dosya adı (Chrome/Edge DownloadURL) bu adresten indirilir. Yalnız
                    # open_key_path'in bildiği dosyalar; adresteki t= oturum anahtarı.
                    q = parse_qs(u.query)
                    if q.get("t", [""])[0] != owner.token:
                        return self._send(403, "yetkisiz", "text/plain; charset=utf-8")
                    try:
                        fp = open_key_path(owner.cfg_path, q.get("key", [""])[0])
                    except SetupError as e:
                        return self._send(404, str(e), "text/plain; charset=utf-8")
                    if not os.path.isfile(fp):
                        return self._send(404, T("yok"), "text/plain; charset=utf-8")
                    with open(fp, "rb") as f:
                        data = f.read()
                    owner.last_seen = time.monotonic()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/octet-stream")
                    self.send_header("Content-Length", str(len(data)))
                    self.send_header("Content-Disposition", "attachment; filename*=UTF-8''" + quote(os.path.basename(fp)))
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("X-Content-Type-Options", "nosniff")
                    self.end_headers()
                    self.wfile.write(data)
                    return None
                return self._send(404, T("yok"), "text/plain; charset=utf-8")

            def do_POST(self):
                u = urlparse(self.path)
                if u.path == "/api/bye":      # sendBeacon başlık gönderemez: oturum anahtarı adreste
                    q = parse_qs(u.query)
                    if not self._host_ok() or q.get("t", [""])[0] != owner.token:
                        return self._send(403, '{"error": "yetkisiz"}')
                    owner.page_closed(q.get("p", [""])[0])
                    return self._json(200, {"ok": True})
                if not self._host_ok() or self.headers.get("X-Kovmate-Token") != owner.token:
                    return self._send(403, '{"error": "yetkisiz"}')
                owner.page_alive(self.headers.get("X-Kovmate-Page") or "")
                n = int(self.headers.get("Content-Length") or 0)
                try:
                    req = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
                except ValueError:
                    return self._json(400, {"error": T("geçersiz istek")})
                try:
                    return self._json(200, owner.handle(urlparse(self.path).path, req))
                except SetupError as e:
                    return self._json(200, {"error": str(e)})
                except Exception as e:  # beklenmeyen: sayfada gösterilsin
                    return self._json(500, {"error": f"{type(e).__name__}: {e}"})

        self.httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]

    def page_alive(self, page):
        self.last_seen = now = time.monotonic()
        if page and now - self.closed_pages.get(page, -1e9) > self.BYE_GRACE:
            self.closed_pages.pop(page, None)
            self.pages.add(page)

    def page_closed(self, page):
        self.last_seen = self.closed_pages[page] = time.monotonic()
        self.pages.discard(page)

    def abandoned(self, now=None):
        """Sayfa kapandı mı? Açık sayfa varken (sekme uykuda, bilgisayar uyudu) sunucu yaşar."""
        idle = (time.monotonic() if now is None else now) - self.last_seen
        return self.seen_page and idle > (self.LOST_EXIT if self.pages else self.IDLE_EXIT)

    @property
    def url(self):
        return f"http://127.0.0.1:{self.port}/?t={self.token}"

    def _set_lang(self):
        if kovmate_i18n:
            core.i18n_set_language(core.config_language(self.cfg_path))

    @property
    def cfg_dir(self):
        return os.path.dirname(os.path.abspath(self.cfg_path))

    def shared_api(self, req):
        """Ortak klasör: status (klasöre dokunmaz, hatırlanan), check (kimlik yazar + görülenler; "Klasörü dene" ve açılış).
        Klasör bu bilgisayarın uygulama ayarıdır (settings.json)."""
        if kovmate_shared is None:
            raise SetupError(T("HATA: kovmate_shared.py bulunamadı (programla aynı klasörde olmalı)"))
        if req.get("action") == "browse":           # Gözat: yalnız alt klasör adları
            return kovmate_shared.browse(str(req.get("folder") or "").strip())
        try:
            saved = core.load_config(self.cfg_path) if os.path.exists(self.cfg_path) else dict(core.DEFAULTS)
        except (SystemExit, Exception):
            saved = dict(core.DEFAULTS)
        folder = kovmate_shared.folder_of(core.app_settings(self.cfg_dir, self.cfg_path))
        me = str(req.get("me") or core.this_computer_name(saved))
        if str(req.get("action") or "status") == "check":
            return kovmate_shared.check(folder, me, core.machine_dir())
        return kovmate_shared.cached(folder, me, core.machine_dir())

    def _folder_changed(self):
        """Servis ortak klasörü açılışta okur: çalışıyorsa yeni klasörle yeniden başlar."""
        if os.path.exists(self.cfg_path) and core.svc_running()[0]:
            restart_service(self.cfg_dir)

    def clipboard_api(self, req):
        """Uçan pano: durum, klasörü dene, geçmiş, temizle, geçmişten kopyala, parola. Ayarlar sayfadaki
        (kaydedilmemiş olabilir) hâlden, ortak klasör settings.json'dan gelir; metin içeriği yalnız geçmiş ve kopyalama yanıtında döner."""
        if kovmate_clipboard is None:
            raise SetupError(T("HATA: kovmate_clipboard.py bulunamadı (programla aynı klasörde olmalı)"))
        C = kovmate_clipboard
        act = str(req.get("action") or "status")
        cfg = {k: v for k, v in (req.get("cfg") or {}).items() if str(k).startswith("clipboard")}
        cfg.update({k: v for k, v in core.app_settings(self.cfg_dir, self.cfg_path).items() if k.startswith("shared_")})
        try:
            saved = core.load_config(self.cfg_path) if os.path.exists(self.cfg_path) else dict(core.DEFAULTS)
        except (SystemExit, Exception):
            saved = dict(core.DEFAULTS)
        me = str(req.get("me") or core.this_computer_name(saved))
        local = core.local_settings(self.cfg_dir)
        if act == "status":
            st = C.status(cfg, local, core.clipboard_state_path())
            st["me"] = me
            return st
        if act == "password":
            pw = req.get("password")
            if not pw:
                core.set_local_settings(self.cfg_dir, clipboard_key=None)
                self.log("clipboard", T("uçan pano parolası silindi"), True)
                return {"ok": True, "key_set": False}
            try:
                key = C.key_from_password(pw)
            except C.ClipError as e:
                return {"ok": False, "error": str(e)}
            core.set_local_settings(self.cfg_dir, clipboard_key=key)
            self.log("clipboard", T("uçan pano parolası girildi"), True)
            return {"ok": True, "key_set": True, "key_check": C.key_check(key)}
        try:
            C.check_config(cfg)
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        folder = C.settings_of(cfg)["folder"]
        if not folder:
            return {"ok": False, "error": T("Ortak klasör yazılmamış.")}
        if act == "test":
            return C.test_folder(folder, me)
        if act == "history":
            return C.history(cfg, local, me)
        if act == "delete":
            if not re.fullmatch(r"[0-9a-f]{8,64}", str(req.get("id") or "")):
                raise SetupError(T("geçersiz değer: {0}").format(req.get("id")))
            r = C.delete_record(cfg, me, req["id"])
            self.log("clipboard", T("uçan pano geçmişinden bir kayıt silindi"), bool(r.get("ok")))
            return r
        if act == "clear":
            r = C.clear_history(cfg, me)
            self.log("clipboard", T("uçan pano geçmişi temizlendi"), bool(r.get("ok")))
            return r
        if act == "copy":
            r = C.find_text(cfg, local, me, str(req.get("id") or ""))
            if not r.get("ok"):
                return r
            try:
                C.system_clipboard().set_text(r["text"])
            except Exception as e:
                return {"ok": False, "error": T("Panoya yazılamadı: {0}").format(e)}
            return {"ok": True}
        raise SetupError(T("geçersiz değer: {0}").format(act))

    def profile_api(self, req):
        """Profilin ortak klasörü: durum, kendiliğinden gönderme ayarı, gönder, al."""
        P = kovmate_profile
        if P is None:
            raise SetupError(T("HATA: kovmate_profile.py bulunamadı (programla aynı klasörde olmalı)"))
        act = str(req.get("action") or "status")
        try:
            if act == "status":
                return P.status(self.cfg_path)
            if act == "settings":
                core.set_local_settings(self.cfg_dir, profile_autosend=True if req.get("auto") else None)
                return P.status(self.cfg_path)
            if act == "send":
                r = P.send(self.cfg_path, req.get("replace"))
                if r["ok"]:
                    self.log("profile", T("yapılandırma ortak klasöre gönderildi: {0}").format(r["folder"]))
                return r
            if act == "keep":
                r = P.keep_own(self.cfg_path, req.get("own"))
                if r["ok"]:
                    self.log("profile", T("bu bilgisayar için hazırlanan yapılandırma alınmadı"))
                return r
            if act == "bundle":                      # ilk kurulum: klasördekiler yedek dosyası gibi incelenir
                text = json.dumps({BUNDLE_KEY: 1, "files": P.folder_files(self.cfg_path)}, ensure_ascii=False)
                return dict(bundle_inspect(text), text=text, ok=True)
            if act == "export":                      # elle dışa aktarılan dosya: indirme yerine ortak klasöre
                import base64
                r = P.export_file(self.cfg_path, str(req.get("name") or ""), base64.b64decode(req.get("data") or ""))
                self.log("export", T("ortak klasöre dışa aktarıldı: {0}").format(r["path"]))
                return dict(r, ok=True)
            if act == "take":
                others = req.get("others")
                r = P.take(self.cfg_path, req.get("seen"), req.get("own"), others if isinstance(others, dict) else None)
                if r.get("taken"):
                    if core.activation_gated(self.cfg_dir) and (core.activation_state(self.cfg_path) or {}).get("state") in (None, "blocked"):
                        core.activate(self.cfg_path)
                    if req.get("restart") and (core.activation_state(self.cfg_path) or {}).get("state") != "blocked":
                        r["restart"] = restart_service(self.cfg_dir)
                    self.log("profile", T("yapılandırma ortak klasörden alındı: {0}").format(r.get("writer") or r["folder"]),
                             r.get("restart", {}).get("ok", True), r.get("restart", {}).get("output"))
                return r
        except P.ProfileError as e:
            # "error" alanı sayfada bildirim açar; klasöre ulaşılamaması kartın içinde gösterilir
            return {"ok": False, "state": "error", "problem": str(e), "folder": P.find_folder(self.cfg_path),
                    "auto": bool(core.local_settings(self.cfg_dir).get("profile_autosend"))}
        raise SetupError(T("geçersiz değer: {0}").format(act))

    def log(self, action, detail="", ok=True, output=None):
        try:
            Activity(self.cfg_dir).add(action, detail, ok, output)
        except OSError:
            pass

    def _job_done(self, job):
        if any(st["args"][:1] == ["uninstall"] and "--purge" in st["args"] for st in job.steps):
            return      # config klasörü (Windows'ta program klasörü) siliniyor: kayıt dosyası yeniden oluşmasın
        res = job.results
        ok = bool(res) and all(r["rc"] == 0 for r in res) and not job.cancelled
        detail = job.title + "  (" + "; ".join(f"{r['cmd']} → {r['rc']}" for r in res) + ")"
        if job.cancelled:
            detail += " " + T("[durduruldu]")
        self.log("command", detail, ok, job.text())

    def handle(self, path, req):
        self._set_lang()
        if path == "/api/state":
            st = load_state(self.cfg_path)
            self.cfg_path = st["config_path"]
            return st
        if path == "/api/heartbeat":
            # sayfa açıkken servis kendiliğinden güncellediyse sayfa yeni sürüme geçer
            return {"ok": True, "ready": kovmate_update.ready_version() if kovmate_update else None}
        if path == "/api/desk_stamp":          # Ana sayfa: servis masada değişiklik gördü mü (ucuz, donanıma gidilmez)
            out = {"stamp": core.read_desk_stamp()}
            if req.get("monitors") and kovmate_monitor:
                try:
                    out["inputs"] = kovmate_monitor.current_inputs()
                except Exception:              # okunamadı: sayfa bildiğini göstermeyi sürdürür
                    pass
            return out
        if path == "/api/quit":
            self.stop.set()
            return {"ok": True}
        if path == "/api/update_check":
            if kovmate_update is None:
                raise SetupError(T("HATA: kovmate_update.py bulunamadı (programla aynı klasörde olmalı)"))
            if req.get("open"):               # sayfa açıldı ya da yenilendi
                return {"ok": True, "checked": kovmate_update.check_on_open(self.cfg_dir)}
            try:
                kovmate_update.check(self.cfg_dir)
            except kovmate_update.UpdateError:
                pass                          # ileti info()["error"] içinde
            # sonuç /api/info'dan okunur: "error" alanı burada dönerse sayfa isteği başarısız sayıp ayrıca bildirim gösterir
            return {"ok": True}
        if path == "/api/relaunch":
            # güncellemeden sonra: yeni sürümün sunucusu başlar, sayfa aynı sekmede ona geçer, bu (eski) sunucu kapanır
            with self.relaunch_lock:
                if not self.next_url:            # aynı uygulama iki sekmede açıksa ikisi de aynı yeni sunucuya geçer
                    self.next_url = start_installed(self.cfg_dir)
                    threading.Timer(3, self.stop.set).start()       # yanıt sayfaya ulaşsın
            return {"ok": True, "url": self.next_url}
        if path == "/api/preview":
            res = fill_failed_from_disk(preview(req["model"], req.get("channel")), self.cfg_dir)
            res = fill_unchanged_from_disk(res, self.cfg_dir)
            ch = req.get("channel")
            r = res["computers"].get(str(ch)) if ch is not None else None
            if r is not None and not r.get("skipped"):
                try:
                    cfg = core.load_config(self.cfg_path) if os.path.exists(self.cfg_path) \
                        else dict(core.DEFAULTS)
                    lw = live_warnings(req["model"], ch, live_desktop(cfg))
                except Exception:
                    lw = {"warnings": [], "notes": []}
                seen = {w.get("zone") for w in r.get("warnings", [])}
                r["warnings"] = r.get("warnings", []) + [w for w in lw["warnings"]
                                                         if w.get("zone") not in seen]
                r["notes"] = lw["notes"]
            return res
        if path == "/api/layout":             # Masam ve Kenar ve köşeler açıkken: ekran yerleşimi değişti mi
            cfg = core.load_config(self.cfg_path) if os.path.exists(self.cfg_path) \
                else dict(core.DEFAULTS)
            live = live_desktop(cfg)
            lay = live_layout(req["model"], live)
            raw = [dict(zip(("x", "y", "w", "h"), q), primary=i == live.get("primary", 0), mons=[]) for i, q in enumerate(live["screens"])] if live else None
            return {"changed": layout_change(req["model"], req.get("channel"), live), "live": lay, "screens": lay or raw, "seen": seen_layout(req["model"], lay)}
        if path == "/api/mirror_order":       # çoğaltmada kullanıcının gösterdiği yerler
            return {"seen": save_mirror_order(req["model"], req.get("live"), {str(n): [int(v) for v in p[:2]] for n, p in (req.get("places") or {}).items()})}
        if path == "/api/monitor_blink":      # hangi monitör olduğunu göstermek için kısa süre karart
            return blink_monitor(str(req.get("serial") or ""))
        if path == "/api/display_settings":   # işletim sisteminin ekran ayarları
            return {"ok": open_display_settings()}
        if path == "/api/detect":
            cfg = core.load_config(self.cfg_path) if os.path.exists(self.cfg_path) \
                else dict(core.DEFAULTS)
            self.log("detect", T("monitörler algılandı"))
            return detect(cfg)
        if path == "/api/inspect":
            return inspect_file(req["text"])
        if path == "/api/import":
            ch = req.get("channel")
            fname = req.get("filename") or ""
            model, ch, notes, kind = import_config(req["model"], req["text"],
                                                   os_name=req.get("os") or None,
                                                   name=req.get("name") or name_from_file(fname),
                                                   channel=int(ch) if ch is not None else None)
            self.log("import", T("{0} içe aktarıldı ({1})").format(fname or "?", kind if ch is None else T("kanal {0}").format(ch)))
            return {"model": model, "channel": ch, "notes": notes, "kind": kind}
        if path == "/api/add_system":
            return {"model": add_system(req["model"], int(req["channel"]))}
        if path == "/api/gnome_ext_reload":
            st = core.gnome_ext_reload()
            self.log("gnome_ext", T("GNOME eklentisi yeniden yüklendi"), bool(st and st["state"] == "ok"))
            return {"gnome_ext": st}
        if path == "/api/info":
            return system_info(self.cfg_path)
        if path == "/api/history":
            return history_list(self.cfg_dir)
        if path == "/api/history_show":
            return history_show(req.get("id"), self.cfg_dir)
        if path == "/api/history_delete":
            ok = kovmate_history.History(cfg_dir=self.cfg_dir).delete(int(req.get("id")))
            self.log("history", T("geçmiş kaydı silindi: {0}").format(req.get("id")), ok)
            return {"ok": ok}
        if path == "/api/history_clear":
            kovmate_history.History(cfg_dir=self.cfg_dir).clear()
            self.log("history", T("yapılandırma geçmişinin tamamı silindi"))
            return {"ok": True}
        if path == "/api/run":
            steps = build_command(req.get("cmd"), req.get("params") or {})
            return self.jobs.start(steps, self.cfg_dir, core.config_language(self.cfg_path), title=req.get("title") or req.get("cmd"),
                                   on_done=self._job_done).info(0)
        if path == "/api/job":
            return self.jobs.get(req.get("id")).info(int(req.get("pos") or 0))
        if path == "/api/job_stop":
            self.jobs.get(req.get("id")).cancel()
            return {"ok": True}
        if path == "/api/export":
            r = export_files(req["model"], int(req["channel"]), int(req["this_channel"]), self.cfg_dir, req.get("system"))
            self.log("export", T("indirildi: {0}").format(req.get("which") or ""))
            return r
        if path == "/api/config_zip":
            r = config_zip(req["model"], int(req["this_channel"]), self.cfg_dir)
            self.log("export", T("indirildi: {0}").format(r["name"] + " (" + ", ".join(r["files"]) + ")"))
            return r
        if path == "/api/import_zip":
            r = import_zip(req["model"], req.get("data"))
            good = [i["file"] for i in r["items"] if "error" not in i]
            self.log("import", T("{0} içe aktarıldı ({1})").format(req.get("filename") or "?", ", ".join(good) or "-"),
                     len(good) == len(r["items"]))
            return r
        if path == "/api/save":
            ch = req.get("channel")
            if ch is None:
                raise SetupError(T("bu bilgisayarın kanalı seçilmemiş"))
            res = save_this(self.cfg_path, req["model"], int(ch), bool(req.get("restart")))
            if res.get("ok"):
                self.cfg_path = res["path"]
                names = [os.path.basename(p) for p in res["written"]] + \
                    [T("silindi: {0}").format(os.path.basename(p)) for p in res.get("removed", [])]
                self.log("save", ", ".join(names) or T("değişiklik yoktu"),
                         not res.get("restart") or res["restart"]["ok"],
                         (res.get("restart") or {}).get("output"))
            else:
                self.log("save", T("denetimden geçmedi: {0}").format(res.get("file", "")), False, res.get("check"))
            return res
        if path == "/api/activation":
            if not os.path.exists(self.cfg_path):
                raise SetupError(T("bu bilgisayarın yapılandırması yok"))
            force = req.get("action") == "force"
            a = core.activate(self.cfg_path, force=force)
            self.log("activate", "{0}: {1}".format(a["config"], a["state"]), a["state"] != "blocked",
                     "\n".join(a["problems"] + a["warnings"]) or None)
            return a
        if path == "/api/hardware":
            cfg = core.load_config(self.cfg_path) if os.path.exists(self.cfg_path) \
                else dict(core.DEFAULTS)
            hw = core.hardware_summary(cfg, monitors=req.get("monitors", True) is not False)
            for m in hw["monitors"]:        # okunan giriş "HDMI-1", config'teki "hdmi1": sayfa config'tekiyle karşılaştırır
                if m.get("input_code") is not None:
                    m["input_key"] = input_text(m["input_code"])
            # bu bilgisayarda bir kez görülen klavye/fare/monitör hatırlanır: cihaz o an diğer
            # bilgisayardayken ayarlar kapalı görünmesin (2.1-rc8)
            seen = dict(core.local_settings(self.cfg_dir).get("hw_seen") or {})
            new = dict(seen)
            for role in ("keyboard", "mouse"):
                if hw.get(role):
                    new[role] = hw[role]
            # 2.1-rc30: farenin kanal düğmeleri ayrı mı (Fare sekmesi buna göre)
            if isinstance(hw.get("mouse_buttons"), dict):
                new["mouse_channels"] = bool(hw["mouse_buttons"].get("channels"))
                new["mouse_host_switch"] = bool(hw["mouse_buttons"].get("host_switch"))
                if isinstance(hw["mouse_buttons"].get("buttons"), list):
                    new["mouse_buttons"] = [int(c) for c in hw["mouse_buttons"]["buttons"]][:16]
            if hw["ready"]["monitors"]:
                new["monitors"] = max(int(seen.get("monitors") or 0), hw["ready"]["monitors"])
            if new != seen and os.path.exists(core.settings_path(self.cfg_dir)):
                try:
                    core.set_local_settings(self.cfg_dir, hw_seen=new)
                except OSError:
                    pass
            hw["seen"] = new
            # testler (KOVMATE_NO_ACTIVATION) donanımsız ortamda çalışır: ayarlar kapatılmaz
            hw["gate"] = not os.environ.get("KOVMATE_NO_ACTIVATION")
            return hw
        if path == "/api/diagnostics_zip":
            import base64
            try:
                core.write_diagnose(self.cfg_path)
            except Exception as e:
                logging.getLogger("kovmate").warning("tanı raporu yazılamadı: %s", e)
            name, data = core.diagnostics_zip(self.cfg_dir)
            self.log("diagnose", T("tanı paketi indirildi: {0}").format(name))
            return {"name": name, "data": base64.b64encode(data).decode("ascii")}
        if path == "/api/diagnostics_md":
            mpath, name, text = core.write_diagnostics_markdown(self.cfg_path)
            self.log("diagnose", T("tek dosyalık tanı (Markdown) hazırlandı: {0}").format(name))
            return {"name": name, "path": mpath, "text": text}
        if path == "/api/diagnostics_brief":
            if core.kovmate_brief is None:
                raise SetupError(T("HATA: kovmate_brief.py bulunamadı (programla aynı klasörde olmalı)"))
            try:
                minutes = max(1, min(1440, int(req.get("minutes") or 30)))
            except (TypeError, ValueError):
                minutes = 30
            return {"text": core.kovmate_brief.report(core, self.cfg_path, minutes)}
        if path == "/api/bundle_export":
            r = bundle_export(self.cfg_dir)
            self.log("export", T("yapılandırma yedeklendi: {0}").format(r["name"]))
            return r
        if path == "/api/bundle_inspect":
            text = bundle_from_zip(req["zip"]) if req.get("zip") else req.get("text") or ""
            return dict(bundle_inspect(text), text=text)
        if path == "/api/bundle_apply":
            r = bundle_apply(self.cfg_dir, req.get("text") or "", req.get("file"), bool(req.get("force")), bool(req.get("dual")))
            self.cfg_path = r["path"]
            self.log("import", T("yapılandırma yedeği içe aktarıldı: {0} ({1})").format(
                req.get("file"), r["activation"]["state"]), r["activation"]["state"] != "blocked")
            return r
        if path == "/api/read_file":
            name = os.path.basename(str(req.get("name") or ""))
            if name != core.SHARED_FILE and not core.is_config_file(name):
                raise SetupError(T("geçersiz dosya adı: {0}").format(name))
            fp = os.path.join(self.cfg_dir, name)
            return {"exists": os.path.exists(fp), "text": _read(fp) if os.path.exists(fp) else ""}
        if path == "/api/list_logs":
            return list_logs(self.cfg_path)
        if path == "/api/delete_logs":
            res = delete_logs(self.cfg_path, None if req.get("all") else list(req.get("names") or []))
            self.log("delete", T("günlükler silindi: {0}").format(", ".join(res["deleted"]) or "–"), not res["failed"],
                     ", ".join(res["failed"]) or None)
            return res
        if path == "/api/locate":             # tıklanan hata ya da uyarı nerede: sayfa ve alan ya da dosyadaki satır
            d = os.path.dirname(os.path.abspath(self.cfg_path))
            sp, name, text = os.path.join(d, core.SHARED_FILE), req.get("name"), req.get("text") or ""
            edited = None if not name else "common" if name == core.SHARED_FILE else "local"
            loc, sh = (text if edited == k else _read(p) if os.path.exists(p) else "" for k, p in (("local", self.cfg_path), ("common", sp)))

            def read(n):
                p = os.path.join(d, os.path.basename(n))
                return text if n == name else _read(p) if os.path.exists(p) else ""
            return {"found": locate_lines(list(req.get("lines") or [])[:2000], loc, sh, edited, read)}
        if path == "/api/open_folder":
            return {"ok": True, "path": open_in_file_manager(open_key_path(self.cfg_path, str(req.get("key") or "")))}
        if path == "/api/view_file":
            return view_known_file(self.cfg_path, str(req.get("key") or ""))
        if path == "/api/write_settings":
            res = write_settings_file(self.cfg_path, req.get("text") or "")
            self.log("edit", T("elle düzenlendi: {0}").format("settings.json"), res["ok"], None if res["ok"] else res.get("check"))
            return res
        if path == "/api/write_file":
            res = write_file(self.cfg_path, req.get("name"), req.get("text") or "")
            self.log("edit", T("elle düzenlendi: {0}").format(req.get("name")), res["ok"],
                     None if res["ok"] else res.get("check"))
            return res
        if path == "/api/shared":
            return self.shared_api(req)
        if path == "/api/clipboard":
            return self.clipboard_api(req)
        if path == "/api/profile":
            return self.profile_api(req)
        if path == "/api/prefs":
            prefs = {k: v for k, v in (req.get("prefs") or {}).items() if k in ("theme", "color_theme", "log_days", "ui_sizes", "ui_level", "keys_layout", "page_layout", "log_order", "home_items",
                                                                               "language", "shared_folder", "shared_folder_enabled", "update_source", "update_mode", "update_period")}
            if "ui_sizes" in prefs:
                prefs["ui_sizes"] = clean_ui_sizes(prefs["ui_sizes"])
            if prefs.get("theme") not in (None, "light", "dark", "system"):
                raise SetupError(T("geçersiz değer: {0}").format(prefs["theme"]))
            # renk teması = palet; sondaki -tone 26.12 ve öncesinin yazılışı
            if "color_theme" in prefs and not (prefs["color_theme"] is None or re.fullmatch(
                    r"(?:lacivert|grafit|okyanus|orman)(?:-tone)?|mono|mor|gul|bordo|bakir|kum|turkuaz|kutup", str(prefs["color_theme"]))):
                raise SetupError(T("geçersiz değer: {0}").format(prefs["color_theme"]))
            if prefs.get("ui_level") not in (None, "simple", "advanced"):
                raise SetupError(T("geçersiz değer: {0}").format(prefs["ui_level"]))
            for k in ("language", "update_mode", "update_period", "shared_folder"):
                if prefs.get(k) not in (None, "") and core._app_value(k, prefs[k]) is None:
                    raise SetupError(T("geçersiz değer: {0}").format(prefs[k]))
            if "shared_folder" in prefs:
                prefs["shared_folder"] = core._app_value("shared_folder", prefs["shared_folder"])
            if "shared_folder_enabled" in prefs:
                prefs["shared_folder_enabled"] = False if prefs["shared_folder_enabled"] is False else None
            if kovmate_update and str(prefs.get("update_source") or "").lower() != "internet":      # "internet" = hazır site
                try:
                    kovmate_update.clean_source(prefs.get("update_source"))
                except kovmate_update.UpdateError as e:
                    raise SetupError(str(e))
            if prefs.get("keys_layout") not in (None, "frames", "table"):
                raise SetupError(T("geçersiz değer: {0}").format(prefs["keys_layout"]))
            pl = prefs.get("page_layout")          # {menü: "tabs" | "page"}; tek değer 26.12'nin ilk yazılışı
            if pl not in (None, "tabs", "page") and not (isinstance(pl, dict) and len(pl) <= 40 and all(
                    re.fullmatch(r"[a-z]{1,20}|\*", k) and v in ("tabs", "page") for k, v in pl.items())):
                raise SetupError(T("geçersiz değer: {0}").format(pl))
            lo = prefs.get("log_order")
            if lo is not None and not (isinstance(lo, dict) and set(lo) <= {"svc", "act"} and set(lo.values()) <= {"new", "old"}):
                raise SetupError(T("geçersiz değer: {0}").format(lo))
            hi = prefs.get("home_items")            # Ana sayfa › Sık kullanılanlar; None = varsayılan düzen
            if hi is not None and not (isinstance(hi, list) and len(hi) <= 40 and all(isinstance(x, str) and HOME_ITEM.fullmatch(x) for x in hi)):
                raise SetupError(T("geçersiz değer: {0}").format(hi))
            if prefs.get("log_days") is not None:
                try:
                    prefs["log_days"] = int(prefs["log_days"])
                except (TypeError, ValueError):
                    prefs["log_days"] = -2
                if not -1 <= prefs["log_days"] <= 3650:
                    raise SetupError(T("geçersiz değer: {0}").format(req["prefs"]["log_days"]))
            asked, before = dict(prefs), core.local_settings(self.cfg_dir)
            upd = {k[7:]: prefs.pop(k) for k in [k for k in prefs if k.startswith("update_")]}
            if not upd.get("source"):
                upd.pop("source", None)                 # adres silinince son kaynak geçerli kalır
            if prefs:
                folder = core.app_settings(self.cfg_dir, self.cfg_path)
                core.set_app_settings(self.cfg_dir, self.cfg_path, **prefs)
                self._set_lang()
                if any(k in prefs and prefs[k] != folder.get(k) for k in ("shared_folder", "shared_folder_enabled")):
                    threading.Thread(target=self._folder_changed, daemon=True).start()
            if upd and kovmate_update:
                try:
                    kovmate_update.save(self.cfg_dir, **upd)
                except kovmate_update.UpdateError as e:
                    raise SetupError(str(e))
            if upd.get("mode") == "auto" and kovmate_update:
                kovmate_update.forget_check()
            if req.get("imported"):
                self.log("import", T("uygulama ayarları içe aktarıldı"))
            elif "ui_sizes" in prefs and prefs["ui_sizes"] is not None or set(asked) in ({"log_order"}, {"home_items"}):
                pass  # boyut sürüklemeleri, günlük sırası ve Ana sayfa düğmeleri işlem kaydını doldurmasın; yalnız sıfırlama yazılır
            elif asked:
                self.log("prefs", ", ".join(pref_text(k, v, before.get(k)) for k, v in asked.items()))
            return {"prefs": app_prefs(self.cfg_dir)}
        if path == "/api/activity":
            act = Activity(self.cfg_dir)
            stamp = act.stamp()
            if req.get("stamp") and req["stamp"] == stamp:
                return {"same": True}
            return {"entries": act.entries(), "path": act.path, "stamp": stamp}
        if path == "/api/service_log":
            try:
                n = max(1, min(20000, int(req.get("n") or 100)))
            except (TypeError, ValueError):
                n = 100
            return {"lines": core.svc_log_lines(n)}
        if path == "/api/activity_clear":
            Activity(self.cfg_dir).clear()
            return {"ok": True}
        raise SetupError(T('bilinmeyen istek: {0}').format(path))

    def serve(self, open_browser=True, out=print, page=None):
        th = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        th.start()
        self.log("open", T("uygulama açıldı (v{0})").format(core.__version__))
        out(T("kovmate açıldı:"))
        url = self.url + ("#uninstall" if page == "uninstall" else "")
        out(f"  {url}")
        out(T("Tarayıcı açılmazsa bu adresi kopyalayıp açın. Kapatmak için sayfadaki 'Kapat'"))
        out(T("düğmesini kullanın ya da bu pencereyi kapatın (Ctrl+C)."))
        if open_browser:
            try:
                webbrowser.open(url)
            except Exception:
                pass
        try:
            while not self.stop.wait(1.0):
                if self.abandoned():
                    out(T("Sayfa kapatıldı; kovmate uygulaması sonlandı."))
                    break
        except KeyboardInterrupt:
            pass
        finally:
            self.jobs.wait_update()
            self.jobs.stop_all()
            self.httpd.shutdown()
            self.httpd.server_close()
        return 0


def run(cfg_path, open_browser=True, port=0, page=None):
    """page = "uninstall": yalnız kaldırma penceresi (2.1-rc39, Başlat menüsündeki "Uninstall kovmate")."""
    if not os.path.exists(UI_FILE):
        print(T('HATA: arayüz dosyası yok: {0}').format(UI_FILE))
        return 1
    return SetupServer(cfg_path, port).serve(open_browser, page=page)


if __name__ == "__main__":
    sys.exit(run(core.default_config_path()))
