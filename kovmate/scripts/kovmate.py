#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
kovmate
==============
Klavye + fareyi, imleç ekranın belirlenen bir kenarına/köşesine
geldiğinde, USB alıcısı (Unifying / Bolt) üzerinden HID++ "CHANGE_HOST"
(0x1814) komutuyla diğer bilgisayara geçirir. Ağ kullanmaz.

Linux (GNOME Wayland / X11 / Hyprland) ve Windows 10/11'de çalışır.

Komutlar:
    list                 Alıcıyı ve eşli cihazları listele
    switch <kanal>       Klavye + fareyi elle <kanal>'a (1..3) geçir
    where                İmleç konumunu, bölgeleri ve kısayolları göster
    run                  Arka plan servisi (bölgeleri ve kısayolları izler, geçiş yapar)

Lisans: MIT.
"""

import argparse
import glob
import json
import logging
import os
import queue
import re
import socket
import subprocess
import sys
import threading
import time

try:
    import tomllib  # Python 3.11+
except ImportError:  # pragma: no cover
    try:
        import tomli as tomllib  # Python 3.8-3.10'da kuruluysa
    except ImportError:
        tomllib = None    # yerleşik okuyucu kullanılır (_mini_toml_loads)

try:
    from kovmate_i18n import T, set_language as i18n_set_language  # dil (Türkçe / İngilizce)
except ImportError:  # pragma: no cover
    def T(text):
        return text

    def i18n_set_language(lang):
        return "tr"

try:
    import kovmate_monitor  # monitör giriş kaynağı (DDC/CI); programla aynı klasörde
except ImportError:  # pragma: no cover
    kovmate_monitor = None

try:
    import kovmate_history  # config damgaları ve yerel geçmiş; programla aynı klasörde
except ImportError:  # pragma: no cover
    kovmate_history = None

try:
    import kovmate_clipboard  # uçan pano: ortak klasör üzerinden pano taşıma
except ImportError:  # pragma: no cover
    kovmate_clipboard = None
try:
    import kovmate_shared  # ortak klasör: hangi bilgisayarlar görüyor (26.12)
except ImportError:  # pragma: no cover
    kovmate_shared = None
try:
    import kovmate_brief  # kısa tanı (26.12)
except ImportError:  # pragma: no cover
    kovmate_brief = None
try:
    import kovmate_update  # güncelleme denetimi ve kurulumu; programla aynı klasörde
except ImportError:  # pragma: no cover
    kovmate_update = None

__version__ = "27.01.1"

LOG = logging.getLogger("kovmate")
IS_WINDOWS = os.name == "nt"

LOGI_VID = 0x046D
RECEIVER_PIDS = {
    0xC52B: "Unifying",
    0xC532: "Unifying",
    0xC548: "Bolt",
}

# HID++ sabitleri
REPORT_SHORT = 0x10  # 7 bayt
REPORT_LONG = 0x11   # 20 bayt
LEN = {REPORT_SHORT: 7, REPORT_LONG: 20}
SW_ID = 0x0D          # yazılım kimliği (kernel 0x01 kullanır, çakışmasın)
RECEIVER_IDX = 0xFF
# Bluetooth'a doğrudan bağlı cihaz alıcı olmadan kendi HID++ arayüzünü açar; istekler cihaz
# numarası 0xFF ile gider (bazı cihazlar yanıtta 0x00 yazar). Uygulama içinde bu cihazlara
# alıcı slotlarıyla (1..6) karışmasın diye sanal slot verilir: 0x21, 0x22, ...
DIRECT_IDX = 0xFF
DIRECT_SLOT0 = 0x21
BUS_BLUETOOTH = 0x0005
# Solaar'ın Bluetooth ürün aralıkları (Windows'ta bus_type bildirilmezse yedek ölçüt)
BT_PID_RANGES = ((0xB012, 0xB0FF), (0xB317, 0xB3FF))


def is_bt_pid(pid):
    return any(a <= (pid or 0) <= b for a, b in BT_PID_RANGES)

FEAT_ROOT = 0x0000
FEAT_DEVICE_NAME = 0x0005
FEAT_CHANGE_HOST = 0x1814
FEAT_REPROG_V4 = 0x1B04   # tuş yönlendirme (divert)
FEAT_WIRELESS_STATUS = 0x1D4B   # cihaz yeniden bağlanınca olay gönderir; neden 1 = güç anahtarı

# Hızlı Geçiş (Host Switch Channel 1/2/3) tuşlarının kontrol kimlikleri
QUICK_SWITCH_CIDS = [0x00D1, 0x00D2, 0x00D3]
# Tek düğmeyle sıradaki kanala geçen farelerin alttaki düğmesi (Host Switch Channel; MX Master 3'te
# yönlendirilebilir listede, kullanıcının tanısı 2026-12-21: 0x00D7:A0*)
HOST_SWITCH_CID = 0x00D7
# farede geçiş düğmesi olarak kullanılabilecek kontroller (2.1-rc20): "gesture" = başparmak (hareket)
# düğmesi. Farenin kendi kanal düğmesi yönlendirilebilir olarak listelenirse (yeni modeller) onun
# kodu mouse_switch_button'a sayı olarak yazılabilir.
MOUSE_BUTTON_CIDS = {"gesture": 0x00C3}
# setCidReporting bayrakları: divert + dvalid = yönlendir, yalnız dvalid = bırak
DIVERT_ON, DIVERT_OFF = 0x03, 0x02

DEVICE_KINDS = {0: "keyboard", 1: "remote", 2: "numpad", 3: "mouse",
                4: "touchpad", 5: "trackball", 6: "presenter", 7: "receiver"}
POINTER_KINDS = {3, 4, 5}


class HidppError(Exception):
    def __init__(self, code, v1=False):
        super().__init__(T('HID++{0} hata kodu 0x{1:02X}').format(' 1.0' if v1 else ' 2.0', code))
        self.code = code
        self.v1 = v1


class LinkError(HidppError, OSError):
    """İstek yazılamadı: alıcı çıkarılmış ya da cihazın yolu kapanmış (v2.2). Hem HidppError hem OSError
    olarak yakalanır; servis durmaz, okuyucu iş parçacığı kopmayı ayrıca bildirir."""

    def __init__(self, cause):
        Exception.__init__(self, str(cause))
        self.code, self.v1 = -1, False


# alıcının (HID++ 1.0) yanıtları: slotta eşleşmiş cihaz yok / cihaz eşleşmiş ama çevrimdışı
ERR10_UNKNOWN_DEVICE = 0x08
ERR10_RESOURCE = 0x09


# ---------------------------------------------------------------------------
# Taşıma katmanı (alıcıya ham HID raporu yazma/okuma)
# ---------------------------------------------------------------------------

class LinuxHidrawTransport:
    """/dev/hidrawN üzerinden doğrudan erişim (ek paket gerekmez)."""

    def __init__(self, path):
        self.path = path
        self.fd = os.open(path, os.O_RDWR)
        self._closed = False
        self.quiet_gone = False   # Bluetooth cihazı başka bilgisayara geçince düğüm kaybolur

    @staticmethod
    def find():
        found = []
        for sysdir in sorted(glob.glob("/sys/class/hidraw/hidraw*")):
            try:
                with open(os.path.join(sysdir, "device", "uevent")) as f:
                    uevent = f.read()
                hid_id = [l for l in uevent.splitlines() if l.startswith("HID_ID=")]
                if not hid_id:
                    continue
                _bus, vid, pid = hid_id[0][7:].split(":")
                vid, pid = int(vid, 16), int(pid, 16)
                if vid != LOGI_VID or pid not in RECEIVER_PIDS:
                    continue
                with open(os.path.join(sysdir, "device", "report_descriptor"), "rb") as f:
                    desc = f.read()
                # HID++ arayüzü: vendor usage page 0xFF00 + uzun rapor (Report ID 0x11)
                if b"\x06\x00\xff" not in desc or b"\x85\x11" not in desc:
                    continue
                found.append({"path": "/dev/" + os.path.basename(sysdir),
                              "pid": pid, "kind": RECEIVER_PIDS[pid]})
            except OSError:
                continue
        return found

    @staticmethod
    def find_direct():
        """Bluetooth'a doğrudan bağlı Logitech HID++ cihazları (bus 0005). Alıcının
        arkasındaki cihazlar (hid-logitech-dj) bus 0003 olduğundan burada çıkmaz."""
        found = []
        for sysdir in sorted(glob.glob("/sys/class/hidraw/hidraw*")):
            try:
                with open(os.path.join(sysdir, "device", "uevent")) as f:
                    ue = dict(l.split("=", 1) for l in f.read().splitlines() if "=" in l)
                bus, vid, pid = (int(x, 16) for x in ue.get("HID_ID", "").split(":"))
                if bus != BUS_BLUETOOTH or vid != LOGI_VID:
                    continue
                with open(os.path.join(sysdir, "device", "report_descriptor"), "rb") as f:
                    desc = f.read()
                # HID++ uzun rapor (0x11), vendor sayfası 0xFF00 ya da BLE'deki 0xFF43
                if b"\x85\x11" not in desc or not (b"\x06\x00\xff" in desc or b"\x06\x43\xff" in desc):
                    continue
                path = "/dev/" + os.path.basename(sysdir)
                found.append({"path": path, "pid": pid, "kind": "Bluetooth",
                              "name": ue.get("HID_NAME", ""),
                              "key": "%s/%04X" % (ue.get("HID_UNIQ") or path, pid)})
            except (OSError, ValueError):
                continue
        return found

    def write(self, data):
        os.write(self.fd, bytes(data))

    def read_loop(self, callback, stop_event):
        import select
        while not stop_event.is_set():
            try:
                r, _, _ = select.select([self.fd], [], [], 0.5)
                if r:
                    data = os.read(self.fd, 64)
                    if data:
                        callback(bytes(data))
            except OSError as e:
                if not self._closed:
                    (LOG.debug if self.quiet_gone else LOG.error)(T("hidraw okuma hatası: %s"), e)
                    callback(None)
                return

    def close(self):
        self._closed = True
        try:
            os.close(self.fd)
        except OSError:
            pass


WINLIB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "winlib")


class WindowsHidapiTransport:
    """Windows: 'hidapi' paketi (pip install hidapi). Alıcının HID++ arayüzü
    Windows'ta iki ayrı koleksiyondur: usage 0x0001 (kısa) ve 0x0002 (uzun)."""

    def __init__(self, info):
        self.info = info
        self.handles = {}
        for rid, key in ((REPORT_SHORT, "short_path"), (REPORT_LONG, "long_path")):
            if info.get(key):
                self.handles[rid] = self._open(info[key])
        if REPORT_LONG not in self.handles:
            raise OSError(T("Alıcının uzun HID++ koleksiyonu açılamadı"))
        self.path = info.get("long_path")
        self.quiet_gone = False

    @staticmethod
    def _hid():
        try:
            import hid
        except ImportError:
            sys.path.append(WINLIB)       # bilgisayardaki Python'da yoksa paketteki; Python kendi sürümünün dosyasını seçer
            try:
                import hid
            except ImportError:
                raise SystemExit("'hidapi' paketi yüklenemedi; kovmate kurulum paketini yeniden çalıştırın")
        return hid

    def _open(self, path):
        hid = self._hid()
        if hasattr(hid, "device"):          # cython-hidapi ('pip install hidapi')
            d = hid.device()
            d.open_path(path)
            return ("cy", d)
        d = hid.Device(path=path)            # 'pip install hid' (ctypes sarmalayıcı)
        return ("ct", d)

    @staticmethod
    def find():
        hid = WindowsHidapiTransport._hid()
        groups = {}
        for d in hid.enumerate(LOGI_VID, 0):
            pid = d.get("product_id")
            if pid not in RECEIVER_PIDS or d.get("usage_page") != 0xFF00:
                continue
            path = d["path"]
            pstr = path.decode(errors="ignore") if isinstance(path, bytes) else str(path)
            base = pstr.lower().split("&col")[0]
            g = groups.setdefault(base, {"pid": pid, "kind": RECEIVER_PIDS[pid]})
            if d.get("usage") == 0x0001:
                g["short_path"] = path
            elif d.get("usage") == 0x0002:
                g["long_path"] = path
        out = []
        for g in groups.values():
            if "long_path" in g:
                g["path"] = g["long_path"]
                out.append(g)
        return out

    @staticmethod
    def find_direct():
        """Bluetooth'a doğrudan bağlı Logitech HID++ cihazları. Windows her HID koleksiyonunu
        ayrı aygıt yolu olarak verir; BLE cihazlarda HID++ sayfası çoğunlukla 0xFF43
        (uzun 0x0202, kısa 0x0201), klasik Bluetooth'ta 0xFF00 (0x0002 / 0x0001)."""
        try:
            hid = WindowsHidapiTransport._hid()
        except SystemExit:
            return []
        groups = {}
        for d in hid.enumerate(LOGI_VID, 0):
            pid = d.get("product_id")
            if pid in RECEIVER_PIDS or d.get("usage_page") not in (0xFF00, 0xFF43):
                continue
            path = d["path"]
            pstr = (path.decode(errors="ignore") if isinstance(path, bytes) else str(path)).lower()
            bt = d.get("bus_type") == 2 or "00001812-" in pstr or "00001124-" in pstr \
                or (d.get("bus_type") in (None, 0) and is_bt_pid(pid))
            if not bt:
                continue
            base = pstr.split("&col")[0]
            g = groups.setdefault(base, {"pid": pid, "kind": "Bluetooth", "key": base,
                                         "name": d.get("product_string") or ""})
            u = d.get("usage")
            if u in (0x0002, 0x0202):
                g["long_path"] = path
            elif u in (0x0001, 0x0201):
                g["short_path"] = path
            else:
                g.setdefault("other_path", path)
        out = []
        for g in groups.values():
            if "long_path" not in g and "other_path" in g:
                g["long_path"] = g["other_path"]     # bilinmeyen kullanım: uzun rapor varsayılır
            if "long_path" in g:
                g["path"] = g["long_path"]
                out.append(g)
        return out

    def write(self, data):
        rid = data[0]
        kind, h = self.handles.get(rid) or self.handles[REPORT_LONG]
        if kind == "cy":
            h.write(list(data))
        else:
            h.write(bytes(data))

    def read_loop(self, callback, stop_event):
        def worker(kind, h):
            while not stop_event.is_set():
                try:
                    if kind == "cy":
                        r = h.read(64, 500)
                    else:
                        r = h.read(64, timeout=500)
                    if r:
                        callback(bytes(r))
                except Exception as e:  # cihaz çıkarıldı vb.
                    if not stop_event.is_set():
                        if getattr(self, "quiet_gone", False):
                            # 2.1-rc8: Bluetooth cihazı başka bilgisayara geçince bağlantı kapanır;
                            # bu beklenen bir durum, hata değil
                            LOG.info(T("Bluetooth bağlantısı kapandı (cihaz başka bilgisayara geçmiş "
                                       "ya da kapanmış olabilir): %s"), e)
                        else:
                            LOG.error(T("HID okuma hatası: %s"), e)
                        callback(None)
                    return
        threads = [threading.Thread(target=worker, args=kh, daemon=True)
                   for kh in self.handles.values()]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

    def close(self):
        for kind, h in self.handles.values():
            try:
                h.close()
            except Exception:
                pass


def find_receivers():
    return (WindowsHidapiTransport if IS_WINDOWS else LinuxHidrawTransport).find()


def recv_partial(info):
    """Windows alıcıyı iki koleksiyon (kısa/uzun) olarak ekler. Yeni takılan alıcıda kısa olan henüz
    yoksa bağlantı bildirimleri okunamaz: açmadan önce biraz beklenir (v2.2)."""
    return "long_path" in info and "short_path" not in info


def open_transport(info):
    if IS_WINDOWS:
        return WindowsHidapiTransport(info)
    return LinuxHidrawTransport(info["path"])


def find_direct():
    """Bluetooth'a doğrudan bağlı cihazlar: [{path, pid, kind, name, key, ...}]"""
    try:
        return (WindowsHidapiTransport if IS_WINDOWS else LinuxHidrawTransport).find_direct()
    except Exception as e:      # numaralandırma hatası alıcı yolunu bozmasın
        LOG.debug(T("Bluetooth cihazları taranamadı: %s"), e)
        return []


def open_direct(info):
    t = open_transport(info)
    t.quiet_gone = True
    return t


# ---------------------------------------------------------------------------
# HID++ protokolü
# ---------------------------------------------------------------------------

class _Pending:
    def __init__(self, dev, b2, b3, alt=None):
        self.dev, self.b2, self.b3 = dev, b2, b3
        self.devs = {dev} if alt is None else {dev, alt}
        self.q = queue.Queue()

    def match(self, r):
        if len(r) < 5 or r[1] not in self.devs:
            return False
        if r[2] == self.b2 and r[3] == self.b3:
            return True
        if r[0] == REPORT_LONG and r[2] == 0xFF and r[3] == self.b2 and r[4] == self.b3:
            return True   # HID++ 2.0 hata
        if r[2] == 0x8F and r[3] == self.b2 and r[4] == self.b3:
            return True   # HID++ 1.0 hata
        return False


def probe_reason(code):
    """Cihaz sorgusunun sonucu (dilden bağımsız kod) -> kullanıcıya gösterilen açıklama."""
    return {"empty": T("boş (eşleşmiş cihaz yok)"),
            "offline": T("çevrimdışı (başka bilgisayarda ya da kapalı)"),
            "error": T("yanıt hatalı"),
            "slow": T("yanıt gecikti"),
            "ok": T("bağlı"),
            "partial": T("bilgileri eksik okundu (yanıt gecikti)")}.get(code, code)


class DeviceInfo:
    def __init__(self, slot, name, kind, fi_change_host, nb_hosts, cur_host, complete=True):
        self.slot, self.name, self.kind = slot, name, kind
        self.complete = complete     # ad/tür/kanal bilgisi eksiksiz okundu mu
        self.fi_change_host = fi_change_host
        self.nb_hosts, self.cur_host = nb_hosts, cur_host

    @property
    def kind_name(self):
        return DEVICE_KINDS.get(self.kind, f"type{self.kind}")

    def __repr__(self):
        ch = (T('kanal {0}/{1}').format(self.cur_host + 1, self.nb_hosts) if self.fi_change_host
              else T("CHANGE_HOST yok"))
        where = "Bluetooth" if is_direct_slot(self.slot) else f"slot {self.slot}"
        return f"{where}: {self.name} [{self.kind_name}] ({ch})"


def is_direct_slot(slot):
    """Bluetooth'a doğrudan bağlı cihazın sanal slotu mu (alıcı slotları 1..6)?"""
    return isinstance(slot, int) and DIRECT_SLOT0 <= slot < RECEIVER_IDX


class Receiver:
    """Tek bir HID++ yolu: alıcı (cihazlar slot 1..6) ya da direct=True ise Bluetooth'a
    doğrudan bağlı tek cihaz (cihaz numarası 0xFF)."""

    def __init__(self, transport, on_connection=None, on_disconnect=None, on_event=None,
                 direct=False):
        self.t = transport
        self.direct = direct
        self.on_connection = on_connection
        self.on_disconnect = on_disconnect
        self.on_event = on_event   # HID++ 2.0 cihaz bildirimi: (slot, feature_idx, func, data)
        self._lock = threading.Lock()
        self._plock = threading.Lock()
        self._pending = None
        self._stop = threading.Event()
        self._reader = threading.Thread(target=self.t.read_loop,
                                        args=(self._on_report, self._stop), daemon=True)
        self._reader.start()

    def close(self):
        self._stop.set()
        self.t.close()

    # okuyucu iş parçacığından çağrılır
    def _on_report(self, r):
        if r is None:
            if self.on_disconnect:
                self.on_disconnect()
            return
        if len(r) < 4 or r[0] not in (REPORT_SHORT, REPORT_LONG):
            return
        with self._plock:
            p = self._pending
        if p is not None and p.match(r):
            p.q.put(r)
            return
        # HID++ 2.0 cihaz bildirimi (yazılım kimliği 0), ör. yönlendirilmiş tuş olayı
        if r[0] == REPORT_LONG and len(r) >= 12 and (r[3] & 0x0F) == 0 and \
                r[2] not in (0x00, 0xFF, 0x8F) and self.on_event:
            self.on_event(r[1], r[2], r[3] >> 4, bytes(r[4:]))
            return
        # 0x41: cihaz bağlantı bildirimi (HID++ 1.0, alıcıdan)
        if r[2] == 0x41 and len(r) >= 7 and self.on_connection and not self.direct:
            linked = not (r[4] & 0x40)
            self.on_connection(r[1], linked)

    def request(self, dev, b2, b3, params=b"", long=True, timeout=0.6, reply=True):
        rid = REPORT_LONG if long else REPORT_SHORT
        buf = bytearray(LEN[rid])
        buf[0], buf[1], buf[2], buf[3] = rid, dev, b2, b3
        params = bytes(params)[:LEN[rid] - 4]
        buf[4:4 + len(params)] = params
        with self._lock:
            alt = 0x00 if self.direct and dev == DIRECT_IDX else None   # BT: yanıtta 0x00
            p = _Pending(dev, b2, b3, alt) if reply else None
            with self._plock:
                self._pending = p
            try:
                try:
                    self.t.write(buf)
                except Exception as e:     # OSError; Windows'ta hidapi sarmalayıcısının kendi hataları
                    raise LinkError(e) from e
                if not reply:
                    return None
                try:
                    r = p.q.get(timeout=timeout)
                except queue.Empty:
                    return None
            finally:
                with self._plock:
                    self._pending = None
        if r[0] == REPORT_LONG and r[2] == 0xFF and r[3] == b2:
            raise HidppError(r[5])
        if r[2] == 0x8F and r[3] == b2:
            raise HidppError(r[5], v1=True)
        return bytes(r[4:])

    def slots(self):
        """Sorgulanacak cihaz slotları."""
        return [] if self.direct else list(range(1, 7))

    def refresh(self):
        """Yeni bağlanan yolları ekler (Hub); tek alıcıda yapılacak bir şey yok."""
        return []

    # --- HID++ 2.0 yardımcıları ---
    def feature_index(self, slot, feature_id, timeout=0.6):
        d = self.request(slot, 0x00, (0 << 4) | SW_ID,
                         [feature_id >> 8, feature_id & 0xFF], timeout=timeout)
        if d is None:
            return None
        return d[0]

    def call(self, slot, fidx, func, params=b"", reply=True, timeout=0.6):
        return self.request(slot, fidx, (func << 4) | SW_ID, params,
                            reply=reply, timeout=timeout)

    def probe(self, slot, tries=1):
        """Slottaki cihazı sorgular. Boş / çevrimdışı / yanıtsızsa None; neden
        self.last_probe[slot] içinde. Yanıt gecikirse (cihaz bağlı ama meşgul) tries kez,
        artan sürelerle yeniden dener. Bilgi eksik kalırsa complete=False döner."""
        if not hasattr(self, "last_probe"):
            self.last_probe = {}
        timeout, info = 0.6, None
        for attempt in range(max(1, tries)):
            if attempt:
                time.sleep(0.12)
                timeout = min(timeout * 1.6, 2.0)
            try:
                fi_name = self.feature_index(slot, FEAT_DEVICE_NAME, timeout)
            except HidppError as e:
                if e.v1 and e.code == ERR10_UNKNOWN_DEVICE:
                    self.last_probe[slot] = "empty"
                    return None
                if e.v1 and e.code == ERR10_RESOURCE:
                    self.last_probe[slot] = "offline"
                    return None
                self.last_probe[slot] = "error"
                continue
            if fi_name is None:
                self.last_probe[slot] = "slow"
                continue
            info = self._describe(slot, fi_name, timeout)
            if info.complete:
                self.last_probe[slot] = "ok"
                return info
            self.last_probe[slot] = "partial"
        return info

    def _describe(self, slot, fi_name, timeout):
        name, kind, complete = T('Cihaz {0}').format(slot), -1, True
        try:
            if fi_name:
                n = self.call(slot, fi_name, 0, timeout=timeout)[0]
                chars = b""
                while len(chars) < n:
                    chunk = self.call(slot, fi_name, 1, [len(chars)], timeout=timeout)
                    if not chunk:
                        break
                    chars += chunk[:n - len(chars)]
                name = chars.split(b"\x00")[0].decode("utf-8", "replace") or name
                kind = self.call(slot, fi_name, 2, timeout=timeout)[0]
        except (HidppError, TypeError):
            complete = False
        fi_ch, nb, cur = 0, 0, 0
        try:
            fi_ch = self.feature_index(slot, FEAT_CHANGE_HOST, timeout) or 0
            if fi_ch:
                info = self.call(slot, fi_ch, 0, timeout=timeout)
                if info:
                    nb, cur = info[0], info[1]
                else:
                    complete = False
        except HidppError:
            fi_ch = 0
        except TypeError:
            complete = False
        return DeviceInfo(slot, name, kind, fi_ch, nb, cur, complete)

    def set_host(self, dev, channel):
        """channel: 1 tabanlı (klavyedeki 1/2/3 tuşları)."""
        # Cihaz komutu alır almaz kanal değiştirir; yanıt beklemiyoruz.
        self.call(dev.slot, dev.fi_change_host, 1, [channel - 1], reply=False)

    # CHANGE_HOST çerezleri (sürüm 1+): cihazın kendisinde, kanal başına 1 baytlık
    # not alanı. Klavye takibinde farenin nereden geldiğini işaretlemek için kullanılır.
    def get_cookies(self, dev):
        d = self.call(dev.slot, dev.fi_change_host, 2)
        if d is None:
            return None
        return list(d[:dev.nb_hosts or 3])

    def set_cookie(self, dev, channel, value):
        return self.call(dev.slot, dev.fi_change_host, 3, [channel - 1, value & 0xFF])

    # REPROG_CONTROLS_V4 (0x1B04): tuş listesi ve yönlendirme
    def list_controls(self, slot, fidx):
        """[(cid, flags), ...]  flags bit5 = geçici yönlendirilebilir"""
        d = self.call(slot, fidx, 0)
        if d is None:
            return None
        out = []
        for i in range(d[0]):
            info = self.call(slot, fidx, 1, [i])
            if info is None:
                return None
            out.append(((info[0] << 8) | info[1], info[4]))
        return out

    def set_analytics(self, slot, fidx, cid, on):
        """Tuş basılınca bildirim gönderilsin mi (olay 2). Tuşun kendi işi değişmez; yönlendirilemeyen tuşlarda da denenir."""
        return self.call(slot, fidx, 3, [cid >> 8, cid & 0xFF, 0, 0, 0, 0x03 if on else 0x02])

    def set_divert(self, slot, fidx, cid, on):
        flags = DIVERT_ON if on else DIVERT_OFF
        return self.call(slot, fidx, 3, [cid >> 8, cid & 0xFF, flags, 0, 0])

    def enable_connection_notifications(self):
        """Alıcının 'kablosuz bağlantı' bildirimlerini aç (register 0x00, bit 0x000100)."""
        try:
            cur = self.request(RECEIVER_IDX, 0x81, 0x00, long=False)
            if cur is None:
                return False
            b = bytearray(cur[:3])
            if b[1] & 0x01:
                return True
            b[1] |= 0x01
            self.request(RECEIVER_IDX, 0x80, 0x00, bytes(b), long=False)
            return True
        except HidppError as e:
            LOG.debug(T("Bildirim register'ı yazılamadı: %s"), e)
            return False


class Hub(Receiver):
    """Bu bilgisayardaki tüm HID++ yolları tek nesnede: en fazla bir alıcı (cihazlar slot
    1..6) ve Bluetooth'a doğrudan bağlı cihazlar (sanal slot 0x21, 0x22, ...). Receiver'ın
    yardımcıları (probe, call, set_host, çerezler, tuş yönlendirme) request() üzerinden
    çalıştığı için aynen kullanılır; request() isteği slotun yoluna gönderir.
    Karışık kullanım (ör. kanal 1'de alıcı, kanal 2'de Bluetooth) için ek bir şey gerekmez:
    CHANGE_HOST, cihaz o an hangi yoldan bağlıysa oradan gönderilir."""

    def __init__(self, recv_info=None, recv_t=None, on_connection=None, on_disconnect=None,
                 on_event=None, find_recv=None, bluetooth=True):
        self.on_connection, self.on_disconnect, self.on_event = on_connection, on_disconnect, on_event
        self.find_recv = find_recv          # alıcı sonradan takılırsa bulmak için
        self.bluetooth = bluetooth
        self.recv, self.recv_info = None, None
        self.direct = {}                    # sanal slot -> (Receiver, info)
        self._vslots = {}                   # cihaz anahtarı -> sanal slot (yeniden bağlanınca aynı)
        self._denied = set()                # izin hatası bir kez yazılsın
        self._partial = 0                   # alıcı eksik (kısa koleksiyonu olmadan) kaç kez görüldü
        self._dlock = threading.Lock()
        self.last_probe = {}
        if recv_t is not None:
            self._set_recv(recv_info, recv_t)

    def _set_recv(self, info, t):
        self.recv_info = info
        self.recv = Receiver(t, on_connection=self.on_connection,
                             on_disconnect=self._recv_lost, on_event=self.on_event)

    def _recv_lost(self):
        if self.on_disconnect:
            self.on_disconnect()

    def add_direct(self, info):
        """Bluetooth cihazının HID++ arayüzünü açar; sanal slotu döndürür (açılamazsa None)."""
        with self._dlock:
            if any(i["key"] == info["key"] for _, i in self.direct.values()):
                return None
            vs = self._vslots.get(info["key"])
            if vs is None:
                vs = DIRECT_SLOT0 + len(self._vslots)
                self._vslots[info["key"]] = vs
        try:
            t = open_direct(info)
        except PermissionError:
            if info["key"] not in self._denied:
                self._denied.add(info["key"])
                LOG.error(T("%s açılamadı: izin yok (Bluetooth cihazı). udev kuralını yeniden kurun."),
                          info["path"])
            return None
        except OSError as e:
            LOG.debug(T("%s açılamadı: %s"), info["path"], e)
            return None

        def ev(_slot, fidx, func, data, vs=vs):
            if self.on_event:
                self.on_event(vs, fidx, func, data)
        rx = Receiver(t, on_disconnect=lambda vs=vs: self._direct_lost(vs), on_event=ev,
                      direct=True)
        with self._dlock:
            self.direct[vs] = (rx, info)
        self.last_probe.pop(vs, None)
        LOG.info(T("Bluetooth: %s (046D:%04X)"), info.get("name") or "?", info["pid"])
        LOG.debug("Bluetooth yolu: %s", info["path"])
        return vs

    def _drop_direct(self, vs):
        with self._dlock:
            item = self.direct.pop(vs, None)
        if item is None:
            return False
        try:
            item[0].close()
        except Exception:
            pass
        self.last_probe[vs] = "offline"
        return True

    def _direct_lost(self, vs):
        """Okuyucu iş parçacığından: Bluetooth cihazı gitti (başka bilgisayara geçti/kapandı)."""
        if self._drop_direct(vs):
            LOG.debug(T("Bluetooth cihazı ayrıldı (slot 0x%02X)"), vs)
            if self.on_connection:
                self.on_connection(vs, False)

    def refresh(self):
        """Yeni takılan alıcıyı ve yeni bağlanan Bluetooth cihazlarını ekler, gidenleri çıkarır.
        Dönen liste: "receiver" (alıcı eklendi) ve/veya yeni sanal slotlar."""
        added = []
        if self.recv is None and self.find_recv:
            info = self.find_recv()
            if info and recv_partial(info) and self._partial < 5:
                self._partial += 1          # Windows arayüzleri sırayla ekler: tamamlanmasını bekle
                info = None
            if info:
                self._partial = 0
                try:
                    self._set_recv(info, open_transport(info))
                    added.append("receiver")
                    LOG.info(T("Alıcı: %s (%s, 046D:%04X)"), info["path"], info["kind"], info["pid"])
                except OSError as e:
                    LOG.debug(T("%s açılamadı: %s"), info["path"], e)
        if not self.bluetooth:
            return added
        found = {i["key"]: i for i in find_direct()}
        with self._dlock:
            gone = [vs for vs, (_, i) in self.direct.items() if i["key"] not in found]
            have = {i["key"] for _, i in self.direct.values()}
        for vs in gone:
            if self._drop_direct(vs) and self.on_connection:
                self.on_connection(vs, False)
        for k, info in found.items():
            if k not in have:
                vs = self.add_direct(info)
                if vs is not None:
                    added.append(vs)
        return added

    def slots(self):
        with self._dlock:
            ds = sorted(self.direct)
        return (list(range(1, 7)) if self.recv else []) + ds

    def receiver_slots(self):
        return list(range(1, 7)) if self.recv else []

    def describe_links(self):
        out = []
        if self.recv_info:
            out.append(f"{self.recv_info['kind']} {self.recv_info['path']}")
        with self._dlock:
            out += [f"Bluetooth {i.get('name') or '?'} {i['path']}" for _, i in self.direct.values()]
        return out

    def request(self, dev, b2, b3, params=b"", long=True, timeout=0.6, reply=True):
        with self._dlock:
            item = self.direct.get(dev)
        if item is not None:
            # Bluetooth'ta HID++ 2.0 isteği her zaman uzun raporla, cihaz numarası 0xFF
            return item[0].request(DIRECT_IDX, b2, b3, params, long=True, timeout=timeout,
                                   reply=reply)
        if is_direct_slot(dev) or self.recv is None:
            return None             # cihaz gitmiş: yanıt yok gibi
        return self.recv.request(dev, b2, b3, params, long=long, timeout=timeout, reply=reply)

    def enable_connection_notifications(self):
        return self.recv.enable_connection_notifications() if self.recv else False

    def close(self):
        if self.recv:
            self.recv.close()
        with self._dlock:
            items, self.direct = list(self.direct.values()), {}
        for rx, _ in items:
            try:
                rx.close()
            except Exception:
                pass


# ---------------------------------------------------------------------------
# İmleç / monitör arka uçları
# ---------------------------------------------------------------------------

class CursorBackend:
    name = "?"

    def pointer(self):
        raise NotImplementedError

    def monitors(self):
        """[(x, y, w, h), ...] imleçle aynı koordinat sisteminde."""
        raise NotImplementedError

    # --- kısayollar (varsayılan: desteklenmiyor) ---
    def register_hotkeys(self, hotkeys):
        if hotkeys:
            LOG.warning(T("'%s' ortamında servis içi kısayol desteklenmiyor; masaüstünüzün "
                        "kısayol ayarından '... kovmate.py switch N' komutunu tanımlayın."),
                        self.name)

    def poll_hotkeys(self):
        """Basılan kısayolların indeksleri."""
        return []

    def wait_released(self, hotkey, timeout=2.0):
        """Geçişten önce tuşların bırakılmasını bekle (takılı tuş kalmasın)."""
        time.sleep(0.3)

    def is_locked(self):
        """Ekran kilitli mi? Bilinmiyorsa False."""
        return False

    def primary_index(self, monitors):
        """Birincil monitörün listedeki sırası. Varsayılan: (0,0)'daki monitör
        (Windows'ta birincil monitör her zaman oradadır)."""
        for i, m in enumerate(monitors):
            if m[0] == 0 and m[1] == 0:
                return i
        return 0


class GnomeExtMissing(Exception):
    """GNOME çalışıyor, ama eklenti yanıt vermiyor (henüz yüklenmedi, kapalı ya da kurulu değil)."""


class GnomeBackend(CursorBackend):
    """GNOME Shell (Wayland/X11): bu paketteki küçük eklenti üzerinden."""
    name = "gnome"
    BUS, PATH, IFACE = "org.gnome.Shell", "/io/github/kovmate/Pointer", \
        "io.github.kovmate.Pointer"

    # Clutter: SHIFT, CONTROL, MOD1(Alt), MOD4(Super), SUPER, META  (CapsLock/NumLock hariç)
    MOD_MASK = 0x1 | 0x4 | 0x8 | 0x40 | (1 << 26) | (1 << 28)

    def __init__(self):
        from gi.repository import Gio, GLib
        self.Gio, self.GLib = Gio, GLib
        self.conn = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        try:
            self.pointer()  # eklenti yüklü mü?
        except GLib.Error as missing:
            raise GnomeExtMissing(missing.message) from None
        self._hk = []
        self._hk_expected = None
        self._hk_last_try = 0.0
        self._hk_old_ext_warned = False
        self._lk, self._lk_t = False, 0.0

    def is_locked(self):
        # GNOME Shell'in org.gnome.ScreenSaver arayüzü; 0.5 sn önbellekli
        now = time.monotonic()
        if now - self._lk_t < 0.5:
            return self._lk
        self._lk_t = now
        try:
            r = self.conn.call_sync("org.gnome.ScreenSaver", "/org/gnome/ScreenSaver",
                                    "org.gnome.ScreenSaver", "GetActive", None,
                                    self.GLib.VariantType("(b)"),
                                    self.Gio.DBusCallFlags.NONE, 300, None)
            self._lk = bool(r.unpack()[0])
        except self.GLib.Error as e:
            LOG.debug(T("kilit durumu okunamadı: %s"), e)
            self._lk = False
        return self._lk

    def _call(self, method, sig, params=None):
        r = self.conn.call_sync(self.BUS, self.PATH, self.IFACE, method, params,
                                self.GLib.VariantType(sig),
                                self.Gio.DBusCallFlags.NONE, 300, None)
        return r.unpack()

    def pointer(self):
        x, y = self._call("GetPointer", "(ii)")
        return x, y

    def monitors(self):
        return [tuple(m) for m in self._call("GetMonitors", "(a(iiii))")[0]]

    def primary_index(self, monitors):
        # GNOME'da monitör sırası oturumdan oturuma değişebilir; birincil monitörü
        # Mutter'ın DisplayConfig arayüzünden okuyup konumuna göre eşleştiriyoruz.
        try:
            r = self.conn.call_sync("org.gnome.Mutter.DisplayConfig",
                                    "/org/gnome/Mutter/DisplayConfig",
                                    "org.gnome.Mutter.DisplayConfig", "GetCurrentState",
                                    None, None, self.Gio.DBusCallFlags.NONE, 500, None)
            for lm in r.unpack()[2]:        # (x, y, scale, transform, primary, ...)
                if lm[4]:
                    for i, m in enumerate(monitors):
                        if m[0] == lm[0] and m[1] == lm[1]:
                            return i
        except Exception as e:
            if not getattr(self, "_prim_warned", False):
                LOG.warning(T("Birincil monitör okunamadı (%s); ilk monitör kullanılıyor"), e)
                self._prim_warned = True
        return super().primary_index(monitors)

    # --- kısayollar: eklentideki global.display.grab_accelerator üzerinden ---
    def register_hotkeys(self, hotkeys):
        self._hk = list(hotkeys)
        self._hk_expected = None
        if self._hk:
            self._try_register(first=True)

    def _ext_lacks(self, method):
        """Yüklü eklenti eski mi (yöntem tanımında yok)? Eklenti kapalıyken ya da yenilenirken False: gelince
        yeniden denenir. "Yöntem yok" hatası ikisinde de aynıdır, bu yüzden tanım (introspection) okunur."""
        try:
            xml = self.conn.call_sync(self.BUS, self.PATH, "org.freedesktop.DBus.Introspectable", "Introspect", None,
                                      self.GLib.VariantType("(s)"), self.Gio.DBusCallFlags.NONE, 300, None).unpack()[0]
        except self.GLib.Error:
            return False
        return '"%s"' % self.IFACE in xml and '"%s"' % method not in xml

    def _try_register(self, first=False):
        self._hk_last_try = time.monotonic()
        accels = [h.gnome_accel for h in self._hk]
        try:
            ok = self._call("SetHotkeys", "(ab)",
                            self.GLib.Variant("(as)", (accels,)))[0]
        except self.GLib.Error as e:
            self._hk_expected = None
            if self._ext_lacks("SetHotkeys"):
                if not self._hk_old_ext_warned:
                    LOG.error(T("GNOME eklentisi eski sürüm, kısayollar kaydedilemedi. "
                              "Oturumu kapatıp açın (Wayland'da eklenti kodu ancak böyle yenilenir)."))
                    self._hk_old_ext_warned = True
            else:
                LOG.debug(T("Kısayol kaydı başarısız: %s"), e)
            return
        self._hk_expected = sum(1 for x in ok if x)
        for h, good in zip(self._hk, ok):
            h.registered = bool(good)
            if good:
                (LOG.info if first else LOG.debug)(T("Kısayol: %s -> %s"), h.keys, h.describe())
            else:
                LOG.warning(T("Kısayol %s kaydedilemedi (GNOME'da başka bir kısayolla "
                            "çakışıyor olabilir)"), h.keys)
        if not first:
            LOG.info(T("Kısayollar yeniden kaydedildi"))

    def poll_hotkeys(self):
        if not self._hk:
            return []
        if self._hk_expected is None:
            if time.monotonic() - self._hk_last_try > 5.0:
                self._try_register()
            return []
        try:
            events, n = self._call("TakeHotkeyEvents", "(aii)")
        except self.GLib.Error:
            self._hk_expected = None  # eklenti yeniden yüklenmiş olabilir
            return []
        if n != self._hk_expected:     # GNOME Shell yeniden başladı vb.
            self._try_register()
            return []
        return [i for i in events if 0 <= i < len(self._hk)]

    def wait_released(self, hotkey, timeout=2.0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            try:
                mods = self._call("GetModifiers", "(u)")[0]
            except self.GLib.Error:
                time.sleep(0.3)
                return
            if not (mods & self.MOD_MASK):
                break
            time.sleep(0.02)
        time.sleep(0.08)


class X11Backend(CursorBackend):
    name = "x11"

    def __init__(self):
        import ctypes
        import ctypes.util
        self.c = ctypes
        lib = ctypes.util.find_library("X11")
        if not lib:
            raise OSError(T("libX11 bulunamadı"))
        self.x = ctypes.cdll.LoadLibrary(lib)
        self.x.XOpenDisplay.restype = ctypes.c_void_p
        self.x.XOpenDisplay.argtypes = [ctypes.c_char_p]
        self.x.XDefaultRootWindow.restype = ctypes.c_ulong
        self.x.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
        self.x.XQueryPointer.argtypes = [ctypes.c_void_p, ctypes.c_ulong] + \
            [ctypes.POINTER(ctypes.c_ulong)] * 2 + [ctypes.POINTER(ctypes.c_int)] * 4 + \
            [ctypes.POINTER(ctypes.c_uint)]
        self.dpy = self.x.XOpenDisplay(None)
        if not self.dpy:
            raise OSError(T("X ekranı açılamadı (DISPLAY?)"))
        self.root = self.x.XDefaultRootWindow(self.dpy)
        self.xrr = None
        lib = ctypes.util.find_library("Xrandr")
        if lib:
            try:
                self.xrr = ctypes.cdll.LoadLibrary(lib)
                self.xrr.XRRGetMonitors.restype = ctypes.c_void_p
                self.xrr.XRRGetMonitors.argtypes = [ctypes.c_void_p, ctypes.c_ulong,
                                                    ctypes.c_int, ctypes.POINTER(ctypes.c_int)]
                self.xrr.XRRFreeMonitors.argtypes = [ctypes.c_void_p]
            except (OSError, AttributeError):
                self.xrr = None

    def pointer(self):
        c = self.c
        r1, r2 = c.c_ulong(), c.c_ulong()
        rx, ry, wx, wy = c.c_int(), c.c_int(), c.c_int(), c.c_int()
        m = c.c_uint()
        self.x.XQueryPointer(self.dpy, self.root, c.byref(r1), c.byref(r2),
                             c.byref(rx), c.byref(ry), c.byref(wx), c.byref(wy), c.byref(m))
        return rx.value, ry.value

    def monitors(self):
        c = self.c
        if self.xrr:
            class MI(c.Structure):
                _fields_ = [("name", c.c_ulong), ("primary", c.c_int), ("automatic", c.c_int),
                            ("noutput", c.c_int), ("x", c.c_int), ("y", c.c_int),
                            ("width", c.c_int), ("height", c.c_int),
                            ("mwidth", c.c_int), ("mheight", c.c_int),
                            ("outputs", c.c_void_p)]
            n = c.c_int()
            p = self.xrr.XRRGetMonitors(self.dpy, self.root, 1, c.byref(n))
            if p and n.value > 0:
                arr = c.cast(p, c.POINTER(MI))
                mons = [(arr[i].x, arr[i].y, arr[i].width, arr[i].height) for i in range(n.value)]
                self._xprimary = next((i for i in range(n.value) if arr[i].primary), None)
                self.xrr.XRRFreeMonitors(p)
                return mons
        self.x.XDisplayWidth.argtypes = [c.c_void_p, c.c_int]
        self.x.XDisplayHeight.argtypes = [c.c_void_p, c.c_int]
        return [(0, 0, self.x.XDisplayWidth(self.dpy, 0), self.x.XDisplayHeight(self.dpy, 0))]

    def primary_index(self, monitors):
        p = getattr(self, "_xprimary", None)
        if p is not None and p < len(monitors):
            return p
        return super().primary_index(monitors)


class HyprlandBackend(CursorBackend):
    name = "hyprland"

    def __init__(self):
        self.pointer()

    def pointer(self):
        out = subprocess.run(["hyprctl", "cursorpos"], capture_output=True,
                             text=True, timeout=1).stdout
        x, y = out.replace(" ", "").split(",")[:2]
        return int(float(x)), int(float(y))

    def monitors(self):
        out = subprocess.run(["hyprctl", "monitors", "-j"], capture_output=True,
                             text=True, timeout=1).stdout
        mons = []
        for m in json.loads(out):
            s = float(m.get("scale", 1)) or 1
            w, h = m["width"] / s, m["height"] / s
            if m.get("transform", 0) % 2:
                w, h = h, w
            mons.append((m["x"], m["y"], int(w), int(h)))
        return mons


class WindowsBackend(CursorBackend):
    name = "windows"

    def __init__(self):
        import ctypes
        from ctypes import wintypes
        self.c, self.wt = ctypes, wintypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass
        self.u = ctypes.windll.user32

    def pointer(self):
        # UAC / kilit ekranı / Ctrl+Alt+Del gibi güvenli masaüstündeyken
        # GetCursorPos başarısız olur ve POINT (0,0) kalır; bunu geçerli konum
        # sanıp sol üst köşe bölgesini tetiklememek için hata fırlatılır.
        pt = self.wt.POINT()
        if not self.u.GetCursorPos(self.c.byref(pt)):
            raise OSError(T("GetCursorPos başarısız (UAC / kilit ekranı?)"))
        return pt.x, pt.y

    def monitors(self):
        c, wt = self.c, self.wt
        mons = []
        PROC = c.WINFUNCTYPE(c.c_int, wt.HMONITOR, wt.HDC, c.POINTER(wt.RECT), wt.LPARAM)

        def cb(hmon, hdc, rect, data):
            r = rect.contents
            mons.append((r.left, r.top, r.right - r.left, r.bottom - r.top))
            return 1
        self.u.EnumDisplayMonitors(None, None, PROC(cb), 0)
        return mons

    # --- kısayollar: RegisterHotKey + kendi mesaj döngüsü ---
    def register_hotkeys(self, hotkeys):
        if not hotkeys:
            return
        c, wt = self.c, self.wt
        u = c.WinDLL("user32", use_last_error=True)
        u.RegisterHotKey.argtypes = [wt.HWND, c.c_int, wt.UINT, wt.UINT]
        u.RegisterHotKey.restype = wt.BOOL
        u.GetMessageW.argtypes = [c.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT]
        u.GetMessageW.restype = wt.BOOL
        u.GetAsyncKeyState.argtypes = [c.c_int]
        u.GetAsyncKeyState.restype = c.c_short
        self._u = u
        self._hk_q = queue.Queue()
        ready = threading.Event()

        def loop():
            for i, h in enumerate(hotkeys):
                mods, vk = h.win_mods, h.win_vk
                h.registered = bool(u.RegisterHotKey(None, i + 1, mods | 0x4000, vk))   # 0x4000 = MOD_NOREPEAT
                if h.registered:
                    LOG.info(T("Kısayol: %s -> %s"), h.keys, h.describe())
                else:
                    err = c.get_last_error()
                    why = (T("başka bir uygulama bu kısayolu kullanıyor") if err == 1409
                           else T('Windows hata {0}').format(err))
                    LOG.error(T("Kısayol %s kaydedilemedi: %s"), h.keys, why)
            ready.set()
            msg = wt.MSG()
            while u.GetMessageW(c.byref(msg), None, 0, 0) > 0:
                if msg.message == 0x0312:   # WM_HOTKEY
                    self._hk_q.put(int(msg.wParam) - 1)

        threading.Thread(target=loop, daemon=True, name="hotkeys").start()
        ready.wait(3)

    def poll_hotkeys(self):
        out = []
        q = getattr(self, "_hk_q", None)
        while q is not None:
            try:
                out.append(q.get_nowait())
            except queue.Empty:
                break
        return out

    def wait_released(self, hotkey, timeout=2.0):
        vks = [hotkey.win_vk, 0x10, 0x11, 0x12, 0x5B, 0x5C]  # tuş, Shift, Ctrl, Alt, LWin, RWin
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if not any(self._u.GetAsyncKeyState(v) & 0x8000 for v in vks):
                break
            time.sleep(0.02)
        time.sleep(0.05)


GNOME_EXT_WAIT_S = 30   # oturum açılırken GNOME eklentileri servisten birkaç saniye sonra yükleyebilir


def wait_backend(name, sleep):
    """Servis için make_backend: kurulu GNOME eklentisi henüz yüklenmediyse hata vermeden bekler.
    sleep(saniye) True döndürürse (durdurma isteği) None döner."""
    end, told = time.monotonic() + GNOME_EXT_WAIT_S, False
    while not IS_WINDOWS and os.path.isdir(gnome_ext_dir()) and time.monotonic() < end:
        try:
            return make_backend(name, fallback=False)
        except SystemExit as e:
            if not isinstance(e.__context__, GnomeExtMissing):
                break
        if not told:
            LOG.info(T("GNOME eklentisinin yüklenmesi bekleniyor"))
            told = True
        if sleep(0.5):
            return None
    return make_backend(name)


def make_backend(name="auto", fallback=True):
    auto = name == "auto"
    if name == "auto":
        if IS_WINDOWS:
            name = "windows"
        elif os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
            name = "hyprland"
        elif "GNOME" in os.environ.get("XDG_CURRENT_DESKTOP", "").upper():
            name = "gnome"
        elif os.environ.get("DISPLAY"):
            name = "x11"
        else:
            name = "gnome"
    cls = {"windows": WindowsBackend, "gnome": GnomeBackend, "x11": X11Backend,
           "hyprland": HyprlandBackend}.get(name)
    if not cls:
        raise SystemExit(T('Bilinmeyen imleç arka ucu: {0}').format(name))
    try:
        return cls()
    except Exception as e:
        # GNOME eklentisi yüklenemediyse (ör. kurulumdan sonra oturum yenilenmedi) ve oturum
        # X11 ise imleç X11'den okunur; kısayollar ve kilit algısı bu durumda çalışmaz.
        x11_session = os.environ.get("XDG_SESSION_TYPE", "").lower() == "x11" or \
            (os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"))
        if fallback and auto and name == "gnome" and os.environ.get("DISPLAY") and x11_session:
            try:
                b = X11Backend()
                LOG.warning(T("GNOME eklentisine ulaşılamadı (%s); X11 ile devam ediliyor. "
                            "Kısayollar ve kilit ekranı algısı için eklentiyi etkinleştirip "
                            "oturumu yenileyin."), e)
                return b
            except Exception:
                pass
        hint = ""
        if name == "gnome":
            hint = (T("\n  -> GNOME eklentisi yüklü ve etkin mi? "
                    "'gnome-extensions enable kovmate@local' (ilk kurulumda "
                    "oturumu kapatıp açmak gerekir)."))
        raise SystemExit(T("İmleç arka ucu '{0}' başlatılamadı: {1}{2}").format(name, e, hint))


# ---------------------------------------------------------------------------
# Bölgeler
# ---------------------------------------------------------------------------

class Zone:
    def __init__(self, name, rect, target, dwell_ms, devices, displays=(), layout=None):
        self.name, self.rect, self.target = name, rect, target
        self.rects = [rect]     # masaüstüne bağlı kenar birden çok parça olabilir; rect ilki
        self.beyond = []        # kenarın ötesinde, bu bilgisayarı göstermeyen monitörler: imleç oraya girince de sayılır
        self.dwell_ms, self.devices = dwell_ms, devices
        self.displays, self.layout = list(displays), layout   # DDC/CI ile geçecek ekranlar
        self.inner = False   # iki monitörün birleştiği yerde mi?
        # yalnız ekran geçiren bölge (klavye/fare geçmez): diğer bölgeleri kilitlemez,
        # kendi içinden çıkınca yeniden kurulur. App bu bilgisayarın kanalına göre ayarlar.
        self.passive = False
        self.devices_only = False
        self.kind, self.place = "edge", None    # place: "desktop" | monitör adı | None (göreli ad, sabit yer)

    def contains(self, x, y):
        return any(x0 <= x < x1 and y0 <= y < y1 for x0, y0, x1, y1 in self.rects + self.beyond)

    def distance(self, x, y):
        """İmlecin bölgeye uzaklığı (piksel, yatay ve dikeyin büyüğü); içindeyse 0."""
        return min(max(x0 - x, x - x1 + 1, y0 - y, y - y1 + 1, 0) for x0, y0, x1, y1 in self.rects + self.beyond)

    def on_screen(self, monitors):
        return any(zone_on_screen(r, monitors) for r in self.rects)

    def moves_devices(self, this_ch):
        """Klavye/fare başka bilgisayara geçer mi? (değilse yalnız ekran bölgesi)"""
        return self.target is not None and self.target != this_ch and bool(self.devices)

    def has_displays(self):
        return bool(self.displays or self.layout)

    def describe(self):
        parts = [T('kanal {0}').format(self.target)] if self.target is not None else []
        if self.displays:
            parts.append("ekranlar " + ", ".join(self.displays))
        if self.layout:
            parts.append(T("yerleşim '{0}'").format(self.layout))
        return " + ".join(parts)

    def __repr__(self):
        warn = T("  !! iki monitörün birleştiği yerde") if self.inner else ""
        where = ", ".join(map(str, self.rects + self.beyond))
        return f"<{self.name}: {where} -> {self.describe()}>{warn}"


MONITOR_CHOICES = "desktop, primary, leftmost, rightmost, topmost, bottommost veya 0, 1, ..."


MONITOR_WORDS = ("desktop", "all", "primary", "leftmost", "rightmost", "topmost", "bottommost")


class ZoneWaiting(ValueError):
    """Bölgenin monitörü şu an masaüstünde yok: hata değil, monitör dönünce kurulur."""


def zone_place(spec):
    """[[zone]] monitor değeri neye bağlı: "desktop" | monitör adı | None (göreli ad ya da numara)."""
    if spec in (None, "desktop", "all"):
        return "desktop"
    if not isinstance(spec, str) or spec in MONITOR_WORDS or spec.strip().isdigit():
        return None
    return spec


def _ref_rect(spec, monitors, primary=0, names=None):
    """names: {monitör adı: dikdörtgen}, masaüstündeki tanımlı monitörler."""
    if zone_place(spec) not in (None, "desktop"):
        if names is not None and spec in names:
            return tuple(names[spec])
        raise ZoneWaiting(T("“{0}” monitörü şu an bu bilgisayarın masaüstünde değil").format(spec))
    if spec in (None, "desktop", "all"):
        x0 = min(m[0] for m in monitors)
        y0 = min(m[1] for m in monitors)
        x1 = max(m[0] + m[2] for m in monitors)
        y1 = max(m[1] + m[3] for m in monitors)
        return x0, y0, x1 - x0, y1 - y0
    pick = {
        "primary": lambda: monitors[min(primary, len(monitors) - 1)],
        "leftmost": lambda: min(monitors, key=lambda m: m[0]),
        "rightmost": lambda: max(monitors, key=lambda m: m[0] + m[2]),
        "topmost": lambda: min(monitors, key=lambda m: m[1]),
        "bottommost": lambda: max(monitors, key=lambda m: m[1] + m[3]),
    }
    if isinstance(spec, str) and spec in pick:
        return pick[spec]()
    try:
        i = int(spec)
    except (TypeError, ValueError):
        raise ValueError(T('monitor = {0!r} geçersiz; {1}').format(spec, T(MONITOR_CHOICES)))
    if i >= len(monitors):
        raise ValueError(T('monitör {0} yok ({1} monitör var)').format(i, len(monitors)))
    return monitors[i]


def build_zones_safe(zone_cfgs, monitors, defaults, primary=0, names=None, area=None):
    """Servis için: o anki ekran düzeninde kurulamayan bölge (ör. monitor = 1 ama tek ekran
    kaldı; dizüstünden harici monitör çıkarıldı) servisi durdurmaz, uyarıyla atlanır."""
    zones = []
    for i, zc in enumerate(zone_cfgs):
        try:
            # tek ekranda (Çoğalt dahil) imleç alandan hiç çıkmaz: "ekranın tamamı" tetiklenmemeli
            if zc.get("type") == "area" and len(monitors) < 2:
                raise ZoneWaiting(T("masaüstü şu an tek ekran"))
            zones += build_zones([zc], monitors, defaults, primary, names, area)
        except ZoneWaiting as e:
            LOG.info(T("  bölge '%s' bekliyor: %s"), zc.get("name", i + 1), e)
        except (KeyError, ValueError, TypeError, IndexError) as e:
            LOG.warning(T("  bölge '%s' bu ekran düzeninde kurulamadı, atlandı: %s"),
                        zc.get("name", i + 1), e)
    # imlecin girdiği monitörü buraya alan bölge varsa o monitör "kenarın ötesi" sayılmaz
    taken = {z.rect for z in zones if z.kind in ("area", "rect")}
    for z in zones:
        z.beyond = [r for r in z.beyond if r not in taken]
    return zones


FORM_FACTORS = ("desktop", "laptop")


def is_laptop(cfg, channel=None):
    """[[computer]] tanımında form_factor = "laptop" mı? (varsayılan masaüstü)"""
    ch = channel if channel is not None else cfg.get("this_channel")
    for c in cfg.get("computer_defs", []):
        try:
            if int(c.get("channel")) == int(ch):
                return str(c.get("form_factor", "")).lower() == "laptop"
        except (TypeError, ValueError):
            continue
    return False


# SMBIOS kasa türleri: dizüstü / taşınabilir (8 Portable, 9 Laptop, 10 Notebook, 11 Hand Held,
# 14 Sub Notebook, 30 Tablet, 31 Convertible, 32 Detachable)
LAPTOP_CHASSIS = {8, 9, 10, 11, 14, 30, 31, 32}


def primary_of(cfg, ch):
    """Kanal ch'deki bilgisayarın birincil monitörünün adı ([[computer]] primary; o bilgisayar kaydederken yazar), bilinmiyorsa None."""
    for c in cfg.get("computer_defs", []):
        if isinstance(c, dict) and str(c.get("channel")) == str(ch):
            return c["primary"] if isinstance(c.get("primary"), str) else None
    return None


def detect_form_factor(sys_root="/sys"):
    """Bu bilgisayar dizüstü mü? (2.1-rc8) Dönüş {"value": "laptop" | "desktop" | None,
    "reason": açıklama}. Linux: SMBIOS kasa türü, yoksa pil. Windows: pil (GetSystemPowerStatus).
    Kesin değildir (pilli masaüstü/UPS nadiren yanıltır); ayar uygulamasında öneri olarak gösterilir."""
    try:
        if IS_WINDOWS:
            import ctypes

            class SPS(ctypes.Structure):
                _fields_ = [("ACLineStatus", ctypes.c_ubyte), ("BatteryFlag", ctypes.c_ubyte),
                            ("BatteryLifePercent", ctypes.c_ubyte), ("SystemStatusFlag", ctypes.c_ubyte),
                            ("BatteryLifeTime", ctypes.c_ulong), ("BatteryFullLifeTime", ctypes.c_ulong)]
            st = SPS()
            if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(st)):
                return {"value": None, "reason": T("güç durumu okunamadı")}
            if st.BatteryFlag == 255:
                return {"value": None, "reason": T("pil durumu bilinmiyor")}
            if st.BatteryFlag & 128:
                return {"value": "desktop", "reason": T("pil yok")}
            return {"value": "laptop", "reason": T("pil var")}
        try:
            with open(os.path.join(sys_root, "class/dmi/id/chassis_type")) as f:
                ct = int(f.read().strip())
            if ct in LAPTOP_CHASSIS:
                return {"value": "laptop", "reason": T("kasa türü dizüstü ({0})").format(ct)}
            if ct in (3, 4, 5, 6, 7, 13, 15, 16, 24, 35, 36):
                return {"value": "desktop", "reason": T("kasa türü masaüstü ({0})").format(ct)}
        except (OSError, ValueError):
            pass
        for ps in glob.glob(os.path.join(sys_root, "class/power_supply/*")):
            try:
                with open(os.path.join(ps, "type")) as f:
                    typ = f.read().strip()
                scope = ""
                if os.path.exists(os.path.join(ps, "scope")):
                    with open(os.path.join(ps, "scope")) as f:
                        scope = f.read().strip()
            except OSError:
                continue
            if typ == "Battery" and scope != "Device":     # Device: fare/klavye pili
                return {"value": "laptop", "reason": T("pil var")}
        if os.path.isdir(os.path.join(sys_root, "class/power_supply")):
            return {"value": "desktop", "reason": T("pil yok")}
    except Exception as e:      # tanı amaçlı: hiçbir durumda hata vermesin
        return {"value": None, "reason": str(e)}
    return {"value": None, "reason": T("bilinmiyor")}


def laptop_checks(zone_cfgs, screens, devices_cfg):
    """Dizüstü bilgisayarın ayarlarında, harici monitör çıkarılıp yalnız kendi ekranı kaldığında
    ya da alıcı takılı olmadığında sorun çıkaracakları bulur. screens: [[screen]] listesi; kendi
    ekranı monitör adı (monitor) olmayan ekrandır. Döner: [(bölge adı ya da None, mesaj)]."""
    out = []
    if devices_cfg.get("bluetooth", True) is False:
        out.append((None, T("bluetooth = false: alıcı takılı değilken klavye ve fare bulunamaz. "
                            "Dizüstünde Bluetooth açık kalmalı.")))
    own = [s for s in screens or [] if not s.get("monitor")]
    if screens and not own:
        out.append((None, T("ekran düzeninde dizüstünün kendi ekranı yok (monitör seçilmemiş ekran); "
                            "harici monitör çıkarılınca bölgelerin ne olacağı denetlenemedi.")))
    try:
        alone = [(int(s["x"]), int(s["y"]), int(s["w"]), int(s["h"])) for s in own[:1]]
    except (KeyError, TypeError, ValueError):
        alone = []
    for i, z in enumerate(zone_cfgs):
        name = z.get("name", i + 1)
        mon = z.get("monitor")
        if zone_place(mon) not in (None, "desktop"):
            continue                # monitör adına bağlı: monitör takılı değilken bilerek bekler
        if z.get("type", "edge") != "rect" and mon is not None and \
                (not isinstance(mon, str) or mon.strip().isdigit()):
            out.append((name, T("monitör numarasıyla tanımlı (monitor = {0}); ekran sayısı değişince "
                                "başka ekranı gösterir ya da hiç bulunmaz. \"leftmost\", \"rightmost\", "
                                "\"primary\" ya da \"desktop\" kullanın.").format(mon)))
            continue
        if not alone:
            continue
        try:
            ok = build_zones([z], alone, DEFAULTS)[0].on_screen(alone)
        except (KeyError, ValueError, TypeError, IndexError):
            ok = False
        if not ok:
            out.append((name, T("dizüstü yalnız kendi ekranındayken bu bölge ekranın dışında kalır, "
                                "tetiklenmez (sabit koordinatlı bölge).")))
    return out


def _on_any_monitor(x, y, monitors):
    return any(m[0] <= x < m[0] + m[2] and m[1] <= y < m[1] + m[3] for m in monitors)


def zone_on_screen(rect, monitors):
    """Bölge (x0, y0, x1, y1) en az bir monitörle kesişiyor mu? (imleç oraya gidebilir mi)"""
    x0, y0, x1, y1 = rect
    return any(x0 < m[0] + m[2] and m[0] < x1 and y0 < m[1] + m[3] and m[1] < y1 for m in monitors)


def _is_inner(typ, side, rect, monitors):
    """Bölgenin dışa bakan tarafında başka bir monitör var mı? (imleç orada durmaz)"""
    x0, y0, x1, y1 = rect
    mx, my = (x0 + x1) // 2, (y0 + y1) // 2
    probes = []
    if "left" in side:
        probes.append((x0 - 1, my if typ == "edge" else y0))
    if "right" in side:
        probes.append((x1, my if typ == "edge" else y0))
    if "top" in side:
        probes.append((mx if typ == "edge" else x0, y0 - 1))
    if "bottom" in side:
        probes.append((mx if typ == "edge" else x0, y1))
    return any(_on_any_monitor(px, py, monitors) for px, py in probes)


def _desk_edges(edge, t, span, around, monitors):
    """Masaüstünün kenarı: o yanında başka monitör olmayan her monitör kenarı (aralık monitör başına). Dönüş
    (parçalar, ötesi): ötesi = kenardan imlecin geçebildiği ama bu bilgisayarı göstermeyen monitörler."""
    side = edge in ("left", "right")
    k, n = (1, 0) if side else (0, 1)            # kenar boyunca eksen, kenara dik eksen
    far = edge in ("right", "bottom")
    out, beyond = [], []

    def next_to(m, q):
        gap = q[n] - (m[n] + m[n + 2]) if far else m[n] - (q[n] + q[n + 2])
        return abs(gap) <= 10 and q[k] < m[k] + m[k + 2] and m[k] < q[k] + q[k + 2]
    for m in sorted(around, key=lambda q: -(q[n] + q[n + 2]) if far else q[n]):
        parts = [(m[k] + int(m[k + 2] * float(span[0])), m[k] + int(round(m[k + 2] * float(span[1]))))]
        for q in around:
            if q is not m and next_to(m, q):
                parts = [p for a, b in parts for p in ((a, min(b, q[k])), (max(a, q[k] + q[k + 2]), b)) if p[1] > p[0]]
        p0 = m[n] + m[n + 2] - t if far else m[n]
        out += [(p0, a, p0 + t, b) if side else (a, p0, b, p0 + t) for a, b in parts]
        for q in monitors if parts else []:
            if tuple(q) not in [tuple(x) for x in around] and next_to(m, q) and \
                    not any(next_to(q, x) for x in around):
                r = (q[0], q[1], q[0] + q[2], q[1] + q[3])
                if r not in beyond:
                    beyond.append(r)
    return out, beyond


def _corner_rect(c, s, monitors):
    """Masaüstünün köşesi: çevreleyen dikdörtgenin köşesi boşta kalıyorsa (monitörler farklı boyda ya da
    kaydırılmış) o yandaki en uç monitörün köşesi."""
    def at(m):
        return (m[0] if "left" in c else m[0] + m[2] - s, m[1] if "top" in c else m[1] + m[3] - s)
    x, y = at(_ref_rect("desktop", monitors))
    if not _on_any_monitor(x + s // 2, y + s // 2, monitors):
        x, y = at(_ref_rect("leftmost" if "left" in c else "rightmost", monitors))
    return x, y


def build_zones(zone_cfgs, monitors, defaults, primary=0, names=None, area=None):
    """area: "desktop" bölgelerinin alanı, yani bu bilgisayarı gösteren monitörler (yoksa hepsi)."""
    zones = []
    for i, z in enumerate(zone_cfgs):
        name = z.get("name", f"bölge{i + 1}")
        typ = z.get("type", "edge")
        if z.get("target_channel") is None:
            # yalnız ekran düzeni değiştiren bölge: klavye/fare geçmez
            if not z.get("layout") or z.get("displays") or z.get("devices"):
                raise ValueError(T('{0}: target_channel gerekli (ya da yalnız layout verin)').format(name))
            target = None
        else:
            target = int(z["target_channel"])
            if not 1 <= target <= 3:
                raise ValueError(T('{0}: target_channel 1, 2 veya 3 olmalı').format(name))
        dwell = int(z.get("dwell_ms", defaults["dwell_ms"]))
        devices = z.get("devices", defaults["devices"] if target is not None else [])
        if typ == "rect":
            x, y, w, h = (int(z[k]) for k in ("x", "y", "w", "h"))
            rect = (x, y, x + w, y + h)
        else:
            rects = beyond = None
            place = zone_place(z.get("monitor", "desktop"))
            around = (area or monitors) if place == "desktop" else monitors
            rx, ry, rw, rh = _ref_rect(z.get("monitor", "desktop"), around, primary, names)
            if typ == "area" and place != "desktop":
                rect = (rx, ry, rx + rw, ry + rh)
            elif typ == "edge":
                edge = z["edge"]
                t = max(1, int(z.get("thickness", 2)))
                s0, s1 = z.get("span", [0.0, 1.0])
                if edge in ("left", "right"):
                    a, b = ry + int(rh * float(s0)), ry + int(round(rh * float(s1)))
                    x0 = rx if edge == "left" else rx + rw - t
                    rect = (x0, a, x0 + t, b)
                elif edge in ("top", "bottom"):
                    a, b = rx + int(rw * float(s0)), rx + int(round(rw * float(s1)))
                    y0 = ry if edge == "top" else ry + rh - t
                    rect = (a, y0, b, y0 + t)
                else:
                    raise ValueError(T('{0}: edge left/right/top/bottom olmalı').format(name))
                if place == "desktop":
                    rects, beyond = _desk_edges(edge, t, (s0, s1), around, monitors)
                    rect = rects[0] if rects else rect
            elif typ == "corner":
                s = max(1, int(z.get("size", 10)))
                c = z["corner"]
                x0 = rx if "left" in c else rx + rw - s
                y0 = ry if "top" in c else ry + rh - s
                if not (("left" in c or "right" in c) and ("top" in c or "bottom" in c)):
                    raise ValueError(T('{0}: corner top-left/top-right/bottom-left/bottom-right olmalı').format(name))
                if place == "desktop":
                    x0, y0 = _corner_rect(c, s, around)
                rect = (x0, y0, x0 + s, y0 + s)
            elif typ == "area":
                raise ValueError(T('{0}: type = "area" için monitor bir monitör adı olmalı').format(name))
            else:
                raise ValueError(T('{0}: type edge/corner/area/rect olmalı').format(name))
        zone = Zone(name, rect, target, dwell, devices,
                    z.get("displays", []), z.get("layout"))
        # no_screen = "devices": hedefte ekran yoksa da monitör geçmez, yalnız klavye/fare
        # ("display" ya da yazılmamışsa hedefin birincil monitörü de geçer; 2.1-rc17)
        zone.devices_only = z.get("no_screen") == "devices"
        zone.kind, zone.place = typ, None if typ == "rect" else place
        if typ == "edge" and place == "desktop" and rects:
            zone.rects, zone.beyond = rects, beyond
        elif typ in ("edge", "corner"):
            zone.inner = _is_inner(typ, z.get("edge") or z.get("corner"), rect, around)
        zones.append(zone)
    return zones


class ZoneEngine:
    """İmleç bir bölgede dwell_ms boyunca kalırsa tetikler. Tetikledikten sonra
    imleç tüm bölgelerin dışına çıkana kadar yeniden kurulmaz (geri dönüşte
    hemen geri sekmesin diye)."""

    def __init__(self, zones, cooldown_ms):
        self.zones = zones
        self.cooldown_ms = cooldown_ms
        self.armed = False          # başlangıçta imleç bölgedeyse önce çıkması gerekir
        self.current = None
        self.enter_t = 0.0
        self.cooldown_until = 0.0
        # yalnız ekran bölgeleri: her biri ayrı kurulur; tetiklenen, imleç ondan çıkana
        # kadar yeniden tetiklenmez. Başlangıçta imlecin içinde olduğu bölgeler kurulu değil.
        self.p_current, self.p_enter_t = None, 0.0
        self.p_latched = None

    def zone_at(self, x, y, passive=False):
        """Klavye/fare geçiren bölgeler, aynı yeri kaplayan yalnız ekran bölgelerinden önce gelir."""
        # monitöre bağlı kenar/köşe, aynı yerdeki masaüstüne bağlı olandan önce gelir
        own = any(z.place not in (None, "desktop") and z.kind != "area" and z.contains(x, y) for z in self.zones)
        for z in self.zones:
            if z.passive == passive and z.contains(x, y) and not (own and z.place == "desktop"):
                return z
        return None

    def reset(self):
        """İmleç yeniden bölgelerin dışına çıkana kadar hiçbir bölge tetiklenmez."""
        self.armed, self.current = False, None
        self.p_current, self.p_latched = None, None

    def disarm(self, now):
        self.armed = False
        self.cooldown_until = now + self.cooldown_ms / 1000.0

    def step(self, x, y, now):
        z = self.zone_at(x, y)
        hit = self._step_passive(x, y, now, blocked=z is not None)
        if not self.armed:
            if z is None:
                self.armed = True
                self.current = None
            return hit
        if z is not self.current:
            self.current, self.enter_t = z, now
        if z is not None and now >= self.cooldown_until and \
                (now - self.enter_t) * 1000.0 >= z.dwell_ms:
            self.disarm(now)
            return z
        return hit

    def _step_passive(self, x, y, now, blocked):
        inside = {id(z) for z in self.zones if z.passive and z.contains(x, y)}
        if self.p_latched is None:              # ilk adım
            self.p_latched = set(inside)
        self.p_latched &= inside                # çıkılan bölge yeniden kurulur
        p = None if blocked else self.zone_at(x, y, passive=True)
        if p is not self.p_current:
            self.p_current, self.p_enter_t = p, now
        if p is None or id(p) in self.p_latched or now < self.cooldown_until:
            return None
        if (now - self.p_enter_t) * 1000.0 >= p.dwell_ms:
            self.p_latched.add(id(p))
            return p
        return None


# ---------------------------------------------------------------------------
# Kısayollar
# ---------------------------------------------------------------------------

MOD_ALIASES = {"ctrl": "ctrl", "control": "ctrl", "ctl": "ctrl", "alt": "alt",
               "shift": "shift", "super": "super", "win": "super", "windows": "super",
               "meta": "super", "cmd": "super"}
MOD_ORDER = ["ctrl", "alt", "shift", "super"]
MOD_GNOME = {"ctrl": "<Control>", "alt": "<Alt>", "shift": "<Shift>", "super": "<Super>"}
MOD_WIN = {"alt": 0x1, "ctrl": 0x2, "shift": 0x4, "super": 0x8}
NAMED_KEYS = {  # ad: (GNOME keysym, Windows VK)
    "left": ("Left", 0x25), "up": ("Up", 0x26), "right": ("Right", 0x27),
    "down": ("Down", 0x28), "home": ("Home", 0x24), "end": ("End", 0x23),
    "pageup": ("Page_Up", 0x21), "pagedown": ("Page_Down", 0x22),
    "insert": ("Insert", 0x2D), "delete": ("Delete", 0x2E), "space": ("space", 0x20),
    "tab": ("Tab", 0x09), "escape": ("Escape", 0x1B), "esc": ("Escape", 0x1B),
    "pause": ("Pause", 0x13), "scrolllock": ("Scroll_Lock", 0x91),
    "backspace": ("BackSpace", 0x08), "enter": ("Return", 0x0D),
}


class Hotkey:
    """keys: "ctrl+alt+shift+2", "super+f12", "scrolllock" ..."""

    def __init__(self, keys, target, devices, displays=(), layout=None):
        self.keys, self.devices = keys, list(devices)
        self.displays, self.layout = list(displays), layout
        self.devices_only = False   # parse_hotkeys ayarlar (2.1-rc17)
        if target is None:
            # yalnız ekran düzeni değiştiren kısayol: klavye/fare geçmez
            if self.devices or self.displays or not self.layout:
                raise ValueError(T("'{0}': target_channel gerekli (ya da yalnız layout verin)").format(keys))
            self.target = None
        else:
            self.target = int(target)
            if not 1 <= self.target <= 3:
                raise ValueError(T("'{0}': target_channel 1, 2 veya 3 olmalı").format(keys))
        mods, key = set(), None
        for p in [p.strip().lower() for p in str(keys).split("+")]:
            if not p:
                continue
            if p in MOD_ALIASES:
                mods.add(MOD_ALIASES[p])
            elif key is None:
                key = p
            else:
                raise ValueError(T("'{0}': birden fazla ana tuş var").format(keys))
        if key is None:
            raise ValueError(T("'{0}': ana tuş yok (ör. ctrl+alt+shift+2)").format(keys))
        if len(key) == 1 and key.isascii() and key.isalnum():
            sym, vk = key, ord(key.upper())
            if not mods:
                raise ValueError(T("'{0}': harf/rakam tek başına kullanılamaz, ctrl/alt/shift/super ekleyin").format(keys))
        elif key[0] == "f" and key[1:].isdigit() and 1 <= int(key[1:]) <= 24:
            n = int(key[1:])
            sym, vk = f"F{n}", 0x6F + n
        elif key in NAMED_KEYS:
            sym, vk = NAMED_KEYS[key]
        else:
            raise ValueError(T("'{0}': bilinmeyen tuş '{1}'. Harf, rakam, f1..f24 veya ").format(keys, key)
                             + ", ".join(sorted(NAMED_KEYS)) + T(" kullanın"))
        self.mods = [m for m in MOD_ORDER if m in mods]
        self.gnome_accel = "".join(MOD_GNOME[m] for m in self.mods) + sym
        self.win_mods = sum(MOD_WIN[m] for m in self.mods)
        self.win_vk = vk

    def describe(self):
        if getattr(self, "clip", None):
            return T("uçan pano: kopyala ve gönder") if self.clip == "send" else T("uçan pano: ortak alandan yapıştır")
        parts = [T('kanal {0}').format(self.target)] if self.target is not None else []
        if self.displays:
            parts.append("ekranlar " + ", ".join(self.displays))
        if self.layout:
            parts.append(T("yerleşim '{0}'").format(self.layout))
        return " + ".join(parts)

    def __repr__(self):
        if self.target is None:
            return T('<{0} -> düzen {1}>').format(self.keys, self.layout)
        return T('<{0} -> kanal {1}>').format(self.keys, self.target)


def parse_hotkeys(cfgs, defaults):
    out = []
    for i, h in enumerate(cfgs):
        try:
            target = h.get("target_channel")
            devices = h.get("devices", defaults["devices"] if target is not None else [])
            out.append(Hotkey(h["keys"], target, devices,
                              h.get("displays", []), h.get("layout")))
            out[-1].devices_only = h.get("no_screen") == "devices"
        except KeyError as e:
            raise SystemExit(f"[[hotkey]] #{i + 1}: '{e.args[0]}' eksik")
        except ValueError as e:
            raise SystemExit(f"[[hotkey]] #{i + 1}: {e}")
    return out


# ---------------------------------------------------------------------------
# Yapılandırma
# ---------------------------------------------------------------------------

DEFAULTS = {
    "this_channel": None,
    "receiver": "auto",
    # Bluetooth'a doğrudan (alıcısız) bağlı cihazları da kullan; false = yalnız alıcı
    "bluetooth": True,
    "keyboard": "auto",
    "mouse": "auto",
    "backend": "auto",
    "poll_ms": 30,
    "dwell_ms": 250,
    "cooldown_ms": 1500,
    "devices": ["keyboard", "mouse"],
    "follow_keyboard": False,
    "follow_keyboard_target": None,
    "switch_when_locked": True,
    # Hızlı Geçiş tuşları: "native" = klavye kendisi geçer, "control" = servis yakalar
    # ve klavye + fareyi (+ monitörü) birlikte basılan kanala geçirir. 2.1-rc14'ten beri
    # varsayılan "control" (kullanıcı: "Hızlı Geçiş tuşu ve trigger arasinda kullanim farki
    # olmamasi beklenir"); klavye tuş yakalamayı desteklemiyorsa tuşlar kendi işini görür.
    "quick_switch_mode": "control",
    "quick_switch_devices": ["keyboard", "mouse"],
    "quick_switch_cids": QUICK_SWITCH_CIDS,
    # Kullanılan kanallar. Bir bilgisayar kaldırılınca listeden çıkarılır; o kanala giden
    # bölge, kısayol, Hızlı Geçiş tuşu ve klavye takibi yönlendirmesi devre dışı kalır.
    "channels": [1, 2, 3],
    # Monitör girişi: false = önce şu anki giriş okunur, aynıysa komut gönderilmez;
    # true = her seferinde gönderilir. [[display]] içinde force ile monitör başına ezilir.
    "display_force": False,
    # Arayüz, günlük ve config açıklamalarının dili: "tr" | "en"
    "language": "tr",
    # Elle geçişte (switch) hedef bilgisayarda hiç monitör yoksa o bilgisayara geçirilecek
    # monitör: [[display]] adı; boş = hedef kanala girişi tanımlı ilk monitör; "none" = hiçbiri
    "unused_displays": [],         # bu bilgisayarda geçişler için kullanılmayan monitörler ([[display]] adları)
    # Bu bilgisayara bağlı monitörlerin hepsi (gerçek giriş durumuna göre) tek bir başka
    # bilgisayara geçince klavye ve fare de oraya geçer (her yoldan: bölge, kısayol, Hızlı Geçiş,
    # elle giriş değiştirme). false: yalnız tetikleyicinin kendi eşlemesi tüm monitörleri
    # geçiriyorsa geçer.
    "devices_follow_displays": True,
    # fare kendi kanal düğmesiyle geçince klavye ve monitör onu izlesin (2.1-rc20)
    "follow_mouse": True,
    "safe_targets": True,      # 2.1-rc22: kovmate görülmemiş kanala otomatik geçiş cihaz götürmez
    # farenin bir düğmesi Hızlı Geçiş tuşu gibi: basınca sıradaki bilgisayar (2.1-rc20)
    "mouse_switch_button": "none",
    # Uçan pano: kopyalanan metin ortak klasör üzerinden diğer bilgisayara taşınır.
    # Bu bilgisayar: "off" | "both" | "send" | "receive"; klasör bu bilgisayardaki yoluyla.
    "clipboard": "off",
    "shared_folder": None,
    "shared_folder_enabled": True,     # false: yol kalır, bu bilgisayar ortak klasörü kullanmaz
    # ortak: "key" = kısayolla kopyala ve gönder / ortak alandan yapıştır (iki pano ayrı),
    # "auto" = her kopya gönderilir, klavye/fare gelince panoya alınır
    "clipboard_send": "key",
    # kullanıcı (2026-12-25): "4 tus kombinasyonu backup olarak dursun"
    "clipboard_send_keys": ["Ctrl+Alt+C", "Ctrl+Alt+Shift+C"],
    "clipboard_paste_keys": ["Ctrl+Alt+V", "Ctrl+Alt+Shift+V"],
    # ortak: en uzun metin (karakter), gelen metnin kendiliğinden panoya alınacağı süre (dakika),
    # geçmişteki kayıt sayısı (bütün bilgisayarlarda toplam; dolunca en eskisi silinir), şifreleme
    "clipboard_max_chars": 20000,
    "clipboard_max_age": 30,
    "clipboard_history": 20,
    "clipboard_encrypt": False,
}


def active_channels(cfg):
    """config'deki 'channels' listesini doğrular ve sıralı döndürür."""
    raw = cfg.get("channels", [1, 2, 3])
    try:
        chs = sorted({int(c) for c in raw})
    except (TypeError, ValueError):
        raise ValueError(T('channels = {0!r} geçersiz; ör. [1, 2] veya [1, 2, 3]').format(raw))
    if any(c not in (1, 2, 3) for c in chs):
        raise ValueError(T('channels = {0!r} geçersiz; kanallar yalnız 1, 2, 3 olabilir').format(raw))
    if len(chs) < 2:
        raise ValueError(T('channels = {0!r}: en az iki kanal gerekli').format(raw))
    this_ch = cfg.get("this_channel")
    if this_ch and int(this_ch) not in chs:
        raise ValueError(T('this_channel = {0} ama channels = {1} içinde değil').format(this_ch, chs))
    return chs


# ---------------------------------------------------------------------------
# v2.0 dosya düzeni: config klasöründe
#   common_config.toml      tüm bilgisayarlarda aynı ayarlar
#   config_<Ad>.toml        her bilgisayarın kendi ayarları (hepsi her klasörde durabilir)
#   settings.json           hangi config'in bu bilgisayarın olduğu (bilgisayar adına göre), tema
#   config_backup/          config geçmişi
# ---------------------------------------------------------------------------
SETTINGS_FILE = "settings.json"
SETUP_FILE = "setup.json"
CONFIG_PREFIX = "config_"
LEGACY_LOCAL_FILE = "config.toml"
LEGACY_SHARED_FILE = "ortak.toml"
_TR_MAP = str.maketrans("çğıöşüÇĞİÖŞÜâÂîÎûÛ", "cgiosuCGIOSUaAiIuU")


def safe_name(name):
    """Bilgisayar adından dosya adına uygun parça: Türkçe harfler sadeleşir, diğerleri '_'."""
    n = str(name or "").translate(_TR_MAP)
    n = re.sub(r"[^A-Za-z0-9._-]+", "_", n).strip("._-")
    return n[:40] or "computer"


def config_file_name(name):
    return f"{CONFIG_PREFIX}{safe_name(name)}.toml"


def is_config_file(fname):
    return (fname.startswith(CONFIG_PREFIX) and fname.endswith(".toml")
            and fname != SHARED_FILE and fname != LEGACY_LOCAL_FILE)


def config_base_dir():
    env = os.environ.get("KOVMATE_CONFIG")
    if env:
        return env if os.path.isdir(env) else os.path.dirname(os.path.abspath(env))
    try:
        if needs_hierarchy(user_root()):
            migrate_hierarchy(user_root())
    except OSError:
        pass
    return user_config_dir()


def machine_name():
    return re.sub(r"\s+", "_", socket.gethostname() or "unknown")


def read_settings(d):
    try:
        with open(settings_path(d), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def local_settings(d):
    """Bu bilgisayarın ayarları (settings.json içinde bilgisayar adıyla: klasör başka
    bilgisayara kopyalansa da her bilgisayar kendi kaydını bulur)."""
    return dict((read_settings(d).get("machines") or {}).get(machine_name()) or {})


def set_local_settings(d, **kw):
    data = read_settings(d)
    m = data.setdefault("machines", {}).setdefault(machine_name(), {})
    for k, v in kw.items():
        if v is None:
            m.pop(k, None)
        else:
            m[k] = v
    p = settings_path(d)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, p)


# Uygulama ayarları: yalnız settings.json'da, bu bilgisayar için (26.12; kullanıcı: "common_config sadece ... tüm
# bilgisayarların sağlıklı geçişler yapabilmesi için gerekli olan parametrelerden oluşur"). Önceden yapılandırma
# dosyalarındaydılar; oradaki değer yalnız app_moved işareti konana kadar okunur.
APP_KEYS = ("language", "update_source", "update_period", "update_mode", "shared_folder", "shared_folder_enabled")


def _app_value(k, v):
    """Geçerli değer, değilse None: elle bozulmuş bir uygulama ayarı servisi durdurmasın."""
    if k == "language":
        return v if v in ("tr", "en") else None
    if k == "update_mode":
        return v if v in ("manual", "auto") else None
    if k == "update_period":
        return v if isinstance(v, int) and not isinstance(v, bool) and 1 <= v <= 365 * 24 * 60 else None
    if k == "shared_folder_enabled":
        return False if v is False else None            # yazılmamış = kullanılıyor
    v = v.strip() if isinstance(v, str) else ""
    if k == "update_source" and v and v.lower() != "internet":
        try:
            import kovmate_update
            kovmate_update.clean_source(v)
        except Exception:                               # UpdateError: http(s), smb ya da klasör değil
            return None
    return v if v and len(v) <= 1000 and not re.search(r"[\x00-\x1f]", v) else None


def _old_app_settings(d, cfg_path, local):
    """Taşınmamış ayarlar: config_<Ad>.toml, v2.2'nin settings.json kaydı, common_config.toml (öncelik bu sırada).
    Dilde settings.json sonda: orada yalnız yapılandırma yokken kurulumda seçilen dil durur, sonradan değişmiş olabilir."""
    def general(path):
        try:
            g = flat_update(toml_load(path)).get("general") if path and os.path.exists(path) else None
            return g if isinstance(g, dict) else {}
        except Exception:                               # bozuk dosyayı yapılandırma denetimi bildirir
            return {}
    old = dict(local)
    if old.get("update_from") == "internet":
        old["update_source"] = "internet"
    elif old.get("update_from") == "shared":
        old.pop("update_source", None)
    shared = {k: v for k, v in general(shared_path(cfg_path or os.path.join(d, SHARED_FILE))).items()
              if k in ("language", "update_source", "update_period")}
    own, out = general(cfg_path), {}
    for k in APP_KEYS:
        for src in (own, shared, old) if k == "language" else (own, old, shared):
            v = _app_value(k, src.get(k))
            if v is not None:
                out[k] = v
                break
    return out


def app_settings(d, cfg_path=None):
    """Bu bilgisayarın APP_KEYS ayarları; yazılmamış olan sözlükte yoktur. Yalnız okur."""
    local = local_settings(d)
    if not local.get("app_moved"):
        return _old_app_settings(d, cfg_path or resolve_config_arg(d), local)
    return {k: v for k, v in ((k, _app_value(k, local.get(k))) for k in APP_KEYS) if v is not None}


def move_app_settings(d, cfg_path=None, wait=True):
    """Yapılandırma dosyalarındaki uygulama ayarlarını bir kez settings.json'a taşır; yapılandırma yoksa bekler (wait)."""
    local = local_settings(d)
    if local.get("app_moved") or wait and not (list_configs(d) or os.path.exists(os.path.join(d, SHARED_FILE))):
        return
    last = local.get("update_last_source") or (local.get("update_source") if local.get("update_from") else None)
    set_local_settings(d, **dict(dict.fromkeys(APP_KEYS), **app_settings(d, cfg_path)), app_moved=True, update_from=None,
                       update_last_source=last)


def set_app_settings(d, cfg_path=None, **kw):
    if set(kw) & set(APP_KEYS):
        move_app_settings(d, cfg_path, wait=False)
    set_local_settings(d, **kw)


# Aynı bilgisayarda iki işletim sistemi (çift açılış): [[computer]] os = "windows+linux". Tuş, ad ve monitör girişleri ortaktır;
# her sistemin kendi config_<Ad>-<Sistem>.toml'u vardır ([general] this_os).
SYSTEMS = {"windows": "Windows", "linux": "Linux"}
DUAL_OS = "windows+linux"


def my_os():
    return "windows" if IS_WINDOWS else "linux"


def config_system(text, fname=""):
    """config_<Ad>.toml hangi işletim sistemi için; bilinmiyorsa None."""
    return kovmate_history.config_system(text, fname) if kovmate_history else None


def list_configs(d):
    """Klasördeki config_<Ad>.toml dosyaları: [(dosya adı, kanal ya da None)]."""
    out = []
    try:
        names = sorted(os.listdir(d))
    except OSError:
        return out
    for n in names:
        if not is_config_file(n):
            continue
        try:
            with open(os.path.join(d, n), "rb") as f:
                ch = kovmate_history.text_channel(f.read().decode("utf-8-sig", "replace")) if kovmate_history else None
        except OSError:
            ch = None
        out.append((n, ch))
    return out


def resolve_active_config(d, channel=None):
    """Bu bilgisayarın config dosyası. settings.json'daki dosya yoksa (ör. bilgisayar adı
    değiştiği için yeniden adlandırıldıysa) aynı kanalın config'i bulunur. Dönüş: yol ya da None."""
    s = local_settings(d)
    f = s.get("active_config")
    ch = channel if channel is not None else s.get("channel")
    if f and os.path.exists(os.path.join(d, f)):
        return os.path.join(d, f)
    cfgs = list_configs(d)
    pick = None
    if ch is not None:
        same = [n for n, c in cfgs if c == int(ch)]
        if len(same) > 1:           # çift açılış: aynı kanalın öteki sistemdeki dosyası değil
            def system(n):
                with open(os.path.join(d, n), encoding="utf-8-sig", errors="replace") as f:
                    return config_system(f.read(), n)
            same = [n for n in same if system(n) == my_os()]
        pick = same[0] if len(same) == 1 else None
    elif len(cfgs) == 1:
        pick = cfgs[0][0]
    if pick:
        try:
            set_local_settings(d, active_config=pick, channel=dict(cfgs).get(pick))
        except OSError:
            pass
        return os.path.join(d, pick)
    return None


# ---------------------------------------------------------------------------
# Bu bilgisayarda devreye alma (2.1-rc5). Config'teki donanım bu bilgisayarda yoksa (başka
# bilgisayardan gelen ya da kopyalanan config) config devreye alınmaz: servis geçiş yapmaz,
# uygulama nedenini gösterir. Denetim bir kez yapılır, sonucu settings.json'da (bu bilgisayarın
# kaydında "activation") saklanır; monitörler o an başka girişteyken yanlış engellenmesin diye
# her açılışta tekrarlanmaz. Yalnız kesin uyuşmazlık engeller.
# ---------------------------------------------------------------------------

def _scan_monitors():
    """[(seri/model/bağlantı eşleştiricisi olan Monitor)] ya da okunamazsa None."""
    if kovmate_monitor is None:
        return None
    try:
        mons, close = kovmate_monitor.get_monitors()
    except Exception:
        return None
    try:
        close()
    except Exception:
        pass
    return mons


def hardware_check(cfg, monitors=None, receivers=None, directs=None):
    """Config bu bilgisayarın donanımına uyuyor mu? Dönüş {"ok", "problems", "warnings"}.
    Engelleyen (kesin) uyuşmazlıklar: config başka işletim sisteminin bilgisayarı; monitörler
    okunabildiği hâlde config'teki monitörlerin hiçbiri yok; Logitech alıcısı da Bluetooth
    cihazı da yok; config belirli bir alıcı türü istiyor ama bu bilgisayardaki başka tür."""
    problems, warnings, other = [], [], False
    ch = cfg.get("this_channel")
    for c in cfg.get("computer_defs") or []:
        try:
            same = ch is not None and int(c.get("channel")) == int(ch)
        except (TypeError, ValueError):
            same = False
        made_for = cfg.get("this_os") if c.get("os") == DUAL_OS else c.get("os")
        if same and made_for in SYSTEMS and made_for != my_os():
            other = True
            problems.append(T("Yapılandırma bir {0} bilgisayarı için ({1}), bu bilgisayar {2}.").format(
                SYSTEMS[made_for], c.get("name") or T("kanal {0}").format(ch), SYSTEMS[my_os()]))
    want = [str(d.get("match", "")).strip() for d in cfg.get("display_defs") or []]
    want = [w for w in want if w]
    if want:
        mons = _scan_monitors() if monitors is None else monitors
        # dizüstünün kendi ekranı sayılmaz: harici monitör çıkarılmış dizüstü engellenmesin (rc8)
        ext = [m for m in mons or [] if not getattr(m, "internal", False)]
        if mons and not ext:
            warnings.append(T("Yalnız dizüstünün kendi ekranı var; yapılandırmadaki harici monitörler "
                              "denetlenemedi."))
        elif not mons:
            warnings.append(T("Monitörler okunamadı (DDC/CI); yapılandırmadaki monitörler denetlenemedi."))
        else:
            mons = ext
            found = [w for w in want if any(m.matches(w) for m in mons)]
            here = ", ".join(m.serial or m.model or m.connector or "?" for m in mons)
            if not found:
                problems.append(T("Yapılandırmadaki monitörler bu bilgisayarda yok: {0}. Bu bilgisayarda "
                                  "bulunanlar: {1}.").format(", ".join(want), here))
            elif len(found) < len(want):
                warnings.append(T("Yapılandırmadaki şu monitörler bu bilgisayarda görünmüyor: {0}.").format(
                    ", ".join(w for w in want if w not in found)))
    if receivers is None:
        try:
            receivers = find_receivers()
        except Exception:
            receivers = []
    bt = cfg.get("bluetooth", True) is not False
    if directs is None:
        directs = find_direct() if bt else []
    if not receivers and not directs:
        problems.append(T("USB alıcısı ya da Bluetooth'a bağlı uyumlu klavye/fare bulunamadı."))
    rk = str(cfg.get("receiver") or "auto").lower()
    if receivers and (rk in ("bolt", "unifying") or re.fullmatch(r"[0-9a-f]{4}", rk)) and \
            not any(rk in (r["kind"].lower(), "%04x" % r["pid"]) for r in receivers):
        problems.append(T("Yapılandırma {0} alıcısı istiyor, bu bilgisayardaki: {1}.").format(
            rk.capitalize(), ", ".join(sorted({r["kind"] for r in receivers}))))
    return {"ok": not problems, "problems": problems, "warnings": warnings, "other_os": other}


def activation_gated(d):
    """Denetim yalnız settings.json ile yönetilen config klasöründe yapılır (kurulum ya da ayar
    uygulaması oluşturur); elle verilen tek dosya (--config yol/dosya.toml) denetlenmez."""
    return bool(d) and os.path.exists(settings_path(d)) \
        and not os.environ.get("KOVMATE_NO_ACTIVATION")


def activation_state(cfg_path):
    """Bu bilgisayarda bu config için kayıtlı devreye alma sonucu ya da None."""
    a = local_settings(os.path.dirname(os.path.abspath(cfg_path))).get("activation")
    if isinstance(a, dict) and a.get("config") == os.path.basename(cfg_path):
        return a
    return None


def activate(cfg_path, force=False, cfg=None, **scan):
    """Donanımı denetler, sonucu kaydeder. state: ok | blocked | forced (kullanıcı yine de
    devreye aldı). Dönüş: kayıt."""
    import datetime
    d = os.path.dirname(os.path.abspath(cfg_path))
    if cfg is None:
        lvl = logging.root.manager.disable
        logging.disable(logging.CRITICAL)
        try:
            cfg = load_config(cfg_path)
        finally:
            logging.disable(lvl)
    res = hardware_check(cfg, **scan)
    rec = {"config": os.path.basename(cfg_path),
           "state": "ok" if res["ok"] else ("forced" if force else "blocked"),
           "problems": res["problems"], "warnings": res["warnings"], "other_os": bool(res.get("other_os")),
           "date": datetime.datetime.now().isoformat(timespec="seconds")}
    try:
        set_local_settings(d, activation=rec)
    except OSError:
        pass
    return rec


def ensure_activation(cfg_path, cfg=None):
    """Kayıt yoksa (ilk kez bu bilgisayarda, ya da config değişti) denetleyip kaydeder.
    Denetlenmeyen klasör ya da config yoksa None."""
    d = os.path.dirname(os.path.abspath(cfg_path))
    if not os.path.exists(cfg_path) or not activation_gated(d):
        return None
    return activation_state(cfg_path) or activate(cfg_path, cfg=cfg)


def activation_blocked(cfg_path, cfg=None):
    a = ensure_activation(cfg_path, cfg=cfg)
    return a if a and a.get("state") == "blocked" else None


def print_activation(a, out=print):
    out(T("!! Yapılandırma bu bilgisayarda devreye alınmadı ({0}): donanım uymuyor.").format(a["config"]))
    for p in a.get("problems") or []:
        out("   - " + p)
    out(T("   kovmate uygulamasını açın: bu bilgisayar için yeni yapılandırma oluşturun, kendi yedeğinizi "
          "içe aktarın ya da yine de devreye alın (komut satırında: kovmate activate --force)."))


def cmd_activate(args, cfg_path):
    if not os.path.exists(cfg_path):
        print(T("HATA: yapılandırma dosyası yok: {0}").format(cfg_path))
        return 1
    a = activate(cfg_path, force=args.force)
    for w in a["warnings"]:
        print("   ! " + w)
    if a["state"] == "blocked":
        print_activation(a)
        return 3
    if a["state"] == "forced":
        for p in a["problems"]:
            print("   ! " + p)
        print(T("==> Yapılandırma uyuşmazlığa rağmen devreye alındı: {0}").format(a["config"]))
    else:
        print(T("==> Yapılandırma bu bilgisayarda devreye alındı: {0}").format(a["config"]))
    return 0


def migrate_layout(d):
    """v1.x düzenini (config.toml, ortak.toml, ayrı geçmiş klasörü) v2.0'a çevirir. Tekrar
    çalıştırmak zararsızdır. Dönüş: yapılanların listesi."""
    done = []
    if not d or not os.path.isdir(d):
        return done
    old_sh, new_sh = os.path.join(d, LEGACY_SHARED_FILE), os.path.join(d, SHARED_FILE)
    if os.path.exists(old_sh) and not os.path.exists(new_sh):
        os.replace(old_sh, new_sh)
        done.append(f"{LEGACY_SHARED_FILE} -> {SHARED_FILE}")
    old_cfg = os.path.join(d, LEGACY_LOCAL_FILE)
    if os.path.exists(old_cfg):
        try:
            with open(old_cfg, "rb") as f:
                text = f.read().decode("utf-8-sig")
            ch = kovmate_history.text_channel(text) if kovmate_history else None
        except OSError:
            text, ch = "", None
        name = None
        if ch is not None and os.path.exists(new_sh):
            try:
                for c in toml_load(new_sh).get("computer", []):
                    if int(c.get("channel", 0)) == ch and c.get("name"):
                        name = c["name"]
            except Exception:
                pass
        name = name or (("Windows" if IS_WINDOWS else "Linux") + (f"-{ch}" if ch else ""))
        target = os.path.join(d, config_file_name(name))
        if os.path.exists(target):
            target = os.path.join(d, f"{CONFIG_PREFIX}{safe_name(name)}-{ch}.toml")
        os.replace(old_cfg, target)
        done.append(f"{LEGACY_LOCAL_FILE} -> {os.path.basename(target)}")
        try:
            set_local_settings(d, active_config=os.path.basename(target), channel=ch)
        except OSError:
            pass
    return done


# Günlük dosyası (Windows: log.txt) saklama süresi: settings.json "log_days"
# (gün; 0 = günlük tutma, -1 = sınırsız). Linux'ta günlük journald'dadır; 0 orada da kapatır.
LOG_DAYS_DEFAULT = 7
_LOG_TS = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})")


def log_days(d):
    try:
        v = int(local_settings(d).get("log_days", LOG_DAYS_DEFAULT))
    except (TypeError, ValueError):
        v = LOG_DAYS_DEFAULT
    return v if v >= -1 else LOG_DAYS_DEFAULT


def prune_log(path, days, now=None):
    """Günlükten `days` günden eski kayıtları siler (zaman damgası olmayan satırlar, ör. hata
    ayrıntısı, bir önceki kayda aittir). Dönüş: silinen satır sayısı."""
    if days is None or days < 0 or not os.path.exists(path):
        return 0
    import datetime
    limit = (now or datetime.datetime.now()) - datetime.timedelta(days=days)
    with open(path, "rb") as f:
        lines = f.read().decode("utf-8", "replace").splitlines(True)
    keep, cur, dropped = [], True, 0
    for line in lines:
        m = _LOG_TS.match(line)
        if m:
            try:
                cur = datetime.datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S") >= limit
            except ValueError:
                pass
        if cur:
            keep.append(line)
        else:
            dropped += 1
    if dropped:
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8", newline="") as f:
            f.write("".join(keep))
        os.replace(tmp, path)
    return dropped


class RetentionFileHandler(logging.FileHandler):
    """Günlük dosyası; açılışta ve saatte bir eski kayıtları siler (days < 0: sınırsız)."""
    PRUNE_EVERY = 3600

    def __init__(self, path, days):
        try:
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        except OSError:
            pass
        self.days = days
        try:
            prune_log(path, days)
        except OSError:
            pass
        super().__init__(path, encoding="utf-8")
        self._last = time.monotonic()

    def emit(self, record):
        if self.days >= 0 and time.monotonic() - self._last > self.PRUNE_EVERY:
            self._last = time.monotonic()
            try:
                if self.stream:
                    self.stream.close()
                    self.stream = None          # bir sonraki yazışta yeniden açılır
                prune_log(self.baseFilename, self.days)
            except OSError:
                pass
        super().emit(record)


def cmd_init_config(args):
    """Kurulum yardımcısı: v1.x düzenini çevirir; config yoksa şablonları kopyalar; bu bilgisayarın
    config'ini (kanala ya da işletim sistemine göre) seçer; --lang verildiyse dili yazar."""
    import shutil
    d = args.config if args.config and os.path.isdir(args.config) else config_base_dir()
    if os.path.normcase(os.path.abspath(d)) == os.path.normcase(os.path.abspath(user_root())):
        for x in migrate_hierarchy(d):          # 2.1-rc9: kovmate klasörü verildiyse config/
            print(T("==> Taşındı: {0}").format(x))
        d = user_config_dir()
    os.makedirs(d, exist_ok=True)
    for x in migrate_layout(d):
        print(T("==> Dönüştürüldü: {0}").format(x))
    have = list_configs(d) or os.path.exists(os.path.join(d, SHARED_FILE))
    if not have and args.templates and os.path.isdir(args.templates):
        for n in sorted(os.listdir(args.templates)):
            if n.endswith(".toml") and not os.path.exists(os.path.join(d, n)):
                shutil.copy2(os.path.join(args.templates, n), os.path.join(d, n))
                print(T("==> Şablondan oluşturuldu: {0}").format(os.path.join(d, n)))
    else:
        print(T("==> Mevcut yapılandırma korundu: {0}").format(d))
    ch = args.channel
    if not ch and not local_settings(d).get("active_config"):
        # işletim sistemine göre: common_config.toml'da bu işletim sisteminden tek bilgisayar varsa
        try:
            cands = [int(c["channel"]) for c in toml_load(os.path.join(d, SHARED_FILE)).get("computer", [])
                     if c.get("os") in (my_os(), DUAL_OS)]
            ch = cands[0] if len(cands) == 1 else None
        except Exception:
            ch = None
    active = resolve_active_config(d, channel=ch)
    if active:
        print(T("==> Bu bilgisayarın yapılandırması: {0}").format(active))
        a = ensure_activation(active)
        if a and a["state"] == "blocked":
            print_activation(a)
        elif a:
            for w in a.get("warnings") or []:
                print("   ! " + w)
    else:
        print(T("==> Bu bilgisayar için yapılandırma yok: kovmate uygulaması ilk açılışta Masamı kur ekranını "
                "gösterir (yeni yapılandırma ya da kendi yedeğinizi içe aktarma)."))
        try:     # sihirbaz kurulumda seçilen kanal ve dille açılsın
            set_local_settings(d, channel=int(ch) if ch else None)
        except (OSError, ValueError):
            pass
    if args.lang:
        try:
            set_app_settings(d, active, language="en" if str(args.lang).lower().startswith("en") else "tr")
            print(T("==> Dil: {0} ({1})").format(args.lang, settings_path(d)))
        except OSError as e:
            print("   ! %s" % e)
    return 0


def default_config_path():
    """Bu bilgisayarın config dosyası (settings.json'a göre). Bulunamazsa config klasöründe
    var olmayan bir yol döner (komutlar 'config yok' der; ayar uygulaması oluşturur)."""
    env = os.environ.get("KOVMATE_CONFIG")
    if env and not os.path.isdir(env):
        return env
    d = config_base_dir()
    try:
        migrate_layout(d)
    except OSError:
        pass
    p = resolve_active_config(d)
    return p or os.path.join(d, LEGACY_LOCAL_FILE)


def resolve_config_arg(p):
    """--config: klasör, config_<Ad>.toml ya da (v1.x) config.toml yolu."""
    if not p:
        return default_config_path()
    if os.path.isdir(p) and os.path.normcase(os.path.abspath(p)) == os.path.normcase(os.path.abspath(user_root())):
        # 2.1-rc8 ve öncesinin kısayolları / açılış kaydı kovmate klasörünü verir (Windows)
        try:
            if needs_hierarchy(p):
                migrate_hierarchy(p)
        except OSError:
            pass
        p = user_config_dir()
        os.makedirs(p, exist_ok=True)
    if os.path.isdir(p):
        try:
            migrate_layout(p)
        except OSError:
            pass
        return resolve_active_config(p) or os.path.join(p, LEGACY_LOCAL_FILE)
    if os.path.basename(p) == LEGACY_LOCAL_FILE:
        d = os.path.dirname(os.path.abspath(p))
        if not os.path.exists(p) or os.path.exists(settings_path(d)):
            try:
                migrate_layout(d)
            except OSError:
                pass
            return resolve_active_config(d) or p
    return p


class TomlError(ValueError):
    pass


_TOML_ESC = {'"': '"', "\\": "\\", "n": "\n", "t": "\t", "r": "\r", "b": "\b", "f": "\f"}
_TOML_NUM = re.compile(r"[+-]?(?:0x[0-9A-Fa-f_]+|0o[0-7_]+|0b[01_]+|inf|nan|"
                       r"\d[\d_]*(?:\.\d[\d_]*)?(?:[eE][+-]?\d[\d_]*)?)")


class _TomlParser:
    """Python 3.11 öncesi için küçük TOML okuyucusu. Desteklenen: yorumlar, [tablo],
    [[tablo dizisi]], noktalı/tırnaklı anahtarlar, temel ve literal dizgiler, tamsayı
    (10/16/8/2 tabanı), ondalık, true/false, çok satırlı diziler, satır içi tablolar.
    Desteklenmeyen (bu config'lerde gerekmez): çok satırlı dizgiler, tarih/saat."""

    def __init__(self, text):
        self.t, self.i, self.n = text, 0, len(text)

    def err(self, msg):
        raise TomlError(T('{0} (satır {1})').format(msg, self.t.count(chr(10), 0, self.i) + 1))

    def peek(self):
        return self.t[self.i] if self.i < self.n else ""

    def ws(self):
        while self.i < self.n and self.t[self.i] in " \t":
            self.i += 1

    def ws_nl(self):
        while self.i < self.n:
            c = self.t[self.i]
            if c in " \t\r\n":
                self.i += 1
            elif c == "#":
                while self.i < self.n and self.t[self.i] != "\n":
                    self.i += 1
            else:
                break

    def eol(self):
        self.ws()
        if self.peek() == "#":
            while self.i < self.n and self.t[self.i] != "\n":
                self.i += 1
        if self.peek() == "\r":
            self.i += 1
        if self.i < self.n and self.t[self.i] != "\n":
            self.err(f"beklenmeyen karakter: {self.t[self.i]!r}")
        self.i += 1

    def key(self):
        parts = []
        while True:
            self.ws()
            c = self.peek()
            if c == '"':
                parts.append(self.basic_str())
            elif c == "'":
                parts.append(self.literal_str())
            else:
                j = self.i
                while self.i < self.n and ((self.t[self.i].isascii() and self.t[self.i].isalnum())
                                           or self.t[self.i] in "_-"):
                    self.i += 1
                if j == self.i:
                    self.err("anahtar bekleniyordu")
                parts.append(self.t[j:self.i])
            self.ws()
            if self.peek() != ".":
                return parts
            self.i += 1

    def basic_str(self):
        if self.t.startswith('"""', self.i):
            self.err(T("çok satırlı dizgi desteklenmiyor"))
        self.i += 1
        out = []
        while True:
            if self.i >= self.n or self.t[self.i] == "\n":
                self.err(T("kapanmamış dizgi"))
            c = self.t[self.i]
            if c == '"':
                self.i += 1
                return "".join(out)
            if c == "\\":
                e = self.t[self.i + 1:self.i + 2]
                self.i += 2
                if e in _TOML_ESC:
                    out.append(_TOML_ESC[e])
                elif e in ("u", "U"):
                    k = 4 if e == "u" else 8
                    h = self.t[self.i:self.i + k]
                    if len(h) != k or any(ch not in "0123456789abcdefABCDEF" for ch in h):
                        self.err(T("geçersiz \\u kaçışı"))
                    out.append(chr(int(h, 16)))
                    self.i += k
                else:
                    self.err(T('geçersiz kaçış: \\{0}').format(e))
            else:
                out.append(c)
                self.i += 1

    def literal_str(self):
        if self.t.startswith("'''", self.i):
            self.err(T("çok satırlı dizgi desteklenmiyor"))
        j = self.t.find("'", self.i + 1)
        nl = self.t.find("\n", self.i + 1)
        if j < 0 or (0 <= nl < j):
            self.err(T("kapanmamış dizgi"))
        s = self.t[self.i + 1:j]
        self.i = j + 1
        return s

    def value(self):
        c = self.peek()
        if c == '"':
            return self.basic_str()
        if c == "'":
            return self.literal_str()
        if c == "[":
            return self.array()
        if c == "{":
            return self.inline_table()
        for word, val in (("true", True), ("false", False)):
            if self.t.startswith(word, self.i):
                self.i += len(word)
                self._end_of_scalar()
                return val
        m = _TOML_NUM.match(self.t, self.i)
        if not m or m.end() == self.i:
            self.err(T("geçersiz değer"))
        self.i = m.end()
        self._end_of_scalar()
        tok = m.group(0).replace("_", "")
        body = tok.lstrip("+-")
        if body in ("inf", "nan"):
            return float(tok)
        if body[:2] in ("0x", "0o", "0b"):
            return int(tok, 0)
        if any(ch in tok for ch in ".eE"):
            return float(tok)
        return int(tok, 10)

    def _end_of_scalar(self):
        if self.i < self.n and self.t[self.i] not in " \t\r\n,]}#":
            self.err(T("geçersiz değer (tarih/saat desteklenmiyor)"))

    def array(self):
        self.i += 1
        out = []
        while True:
            self.ws_nl()
            if self.peek() == "]":
                self.i += 1
                return out
            out.append(self.value())
            self.ws_nl()
            c = self.peek()
            if c == ",":
                self.i += 1
            elif c == "]":
                self.i += 1
                return out
            else:
                self.err(T("dizide ',' veya ']' bekleniyordu"))

    def inline_table(self):
        self.i += 1
        d = {}
        self.ws()
        if self.peek() == "}":
            self.i += 1
            return d
        while True:
            k = self.key()
            if self.peek() != "=":
                self.err("'=' bekleniyordu")
            self.i += 1
            self.ws()
            self._set(d, k, self.value())
            self.ws()
            c = self.peek()
            if c == ",":
                self.i += 1
            elif c == "}":
                self.i += 1
                return d
            else:
                self.err(T("satır içi tabloda ',' veya '}' bekleniyordu"))

    def _walk(self, d, keys):
        for k in keys:
            x = d.setdefault(k, {})
            if isinstance(x, list):
                if not x or not isinstance(x[-1], dict):
                    self.err(T("'{0}' bir tablo değil").format(k))
                x = x[-1]
            elif not isinstance(x, dict):
                self.err(T("'{0}' bir tablo değil").format(k))
            d = x
        return d

    def _set(self, d, keys, v):
        d = self._walk(d, keys[:-1])
        if keys[-1] in d:
            self.err(T("'{0}' iki kez tanımlanmış").format('.'.join(keys)))
        d[keys[-1]] = v

    def parse(self):
        root = cur = {}
        while True:
            self.ws_nl()
            if self.i >= self.n:
                return root
            if self.t.startswith("[[", self.i):
                self.i += 2
                k = self.key()
                if not self.t.startswith("]]", self.i):
                    self.err("']]' bekleniyordu")
                self.i += 2
                self.eol()
                parent = self._walk(root, k[:-1])
                arr = parent.setdefault(k[-1], [])
                if not isinstance(arr, list):
                    self.err(T("'{0}' bir tablo dizisi değil").format(k[-1]))
                cur = {}
                arr.append(cur)
            elif self.peek() == "[":
                self.i += 1
                k = self.key()
                if self.peek() != "]":
                    self.err("']' bekleniyordu")
                self.i += 1
                self.eol()
                cur = self._walk(root, k)
            else:
                k = self.key()
                if self.peek() != "=":
                    self.err("'=' bekleniyordu")
                self.i += 1
                self.ws()
                v = self.value()
                self.eol()
                self._set(cur, k, v)


def _mini_toml_loads(text):
    return _TomlParser(text).parse()


def toml_load(path):
    with open(path, "rb") as f:
        text = f.read().decode("utf-8-sig")   # Not Defteri'nin eklediği BOM'u da kabul et
    return tomllib.loads(text) if tomllib is not None else _mini_toml_loads(text)


# Ortak ayarlar dosyası: config_<Ad>.toml ile aynı klasörde. Tüm bilgisayarlarda aynı olan
# ayarlar (bilgisayarlar, monitörler, durumlar, Hızlı Geçiş, kısayollar) buradadır; config_<Ad>.toml
# yalnız o bilgisayara özel ayarları (kanal, bölgeler, süreler, cihaz seçimi) taşır.
SHARED_FILE = "common_config.toml"
SHARED_GENERAL = ("channels", "display_force", "quick_switch_mode", "quick_switch_devices",
                  "quick_switch_cids", "follow_keyboard",
                  "devices_follow_displays", "follow_mouse", "mouse_switch_button", "safe_targets",
                  "clipboard_send", "clipboard_send_keys", "clipboard_paste_keys", "clipboard_max_chars", "clipboard_max_age",
                  "clipboard_history", "clipboard_encrypt")
# 2.1-rc30 (kullanıcı: Davranış tablosu, "her bilgisayarin altindaki kutu"): bu ortak ayarlar
# config_<Ad>.toml'da yazılırsa o bilgisayar için ortak değerin yerine geçer. 26.12 (kullanıcı: "ortak alandaki tum
# parametreleri customize edebilecek mi?", "bilgisayarlar kendisi icin hangi ayari degistiriyor ise o ayar kendi konfigine
# eklenecek"): bir bilgisayarda farklı olması düzeni bozmayan her ayar. Bütün bilgisayarların aynı bilmesi gerekenler ortak
# kalır: kanallar, Hızlı Geçiş, klavye takibi, uçan panonun şifrelemesi ve geçmiş sınırı
OVERRIDABLE_GENERAL = ("devices_follow_displays", "safe_targets", "follow_mouse",
                       "display_force", "mouse_switch_button",
                       "clipboard_send", "clipboard_send_keys", "clipboard_paste_keys", "clipboard_max_chars", "clipboard_max_age")
RETIRED_GENERAL = ("manual_switch_display",)     # eski dosyalarda kalmış olabilir: yok sayılır, sonraki Kaydet'te silinir
SHARED_TABLES = ("computer", "display", "layout", "quick_switch")
LOCAL_ONLY_TABLES = ("zone", "devices", "screen")


def shared_path(cfg_path):
    d = os.path.dirname(os.path.abspath(cfg_path))
    p = os.path.join(d, SHARED_FILE)
    old = os.path.join(d, LEGACY_SHARED_FILE)       # dönüştürülmemiş v1.x klasörü
    return old if not os.path.exists(p) and os.path.exists(old) else p


def _hk_norm(keys):
    return frozenset(t.strip().lower() for t in str(keys).split("+") if t.strip())


PERIOD_UNITS = {"m": 1, "h": 60, "d": 1440}


def period_minutes(v):
    """"30m" / "12h" / "1d" -> dakika; sayı dakikadır. Anlaşılmayan değer olduğu gibi döner (denetim hata verir)."""
    m = re.fullmatch(r"\s*(\d+)\s*([mhd])\s*", v, re.I) if isinstance(v, str) else None
    return int(m.group(1)) * PERIOD_UNITS[m.group(2).lower()] if m else v


def period_text(minutes):
    """Dakika -> en büyük tam birimle yazılışı: 1440 -> "1d", 90 -> "90m"."""
    unit = next(u for u in ("d", "h", "m") if minutes % PERIOD_UNITS[u] == 0)
    return "%d%s" % (minutes // PERIOD_UNITS[unit], unit)


def flat_update(data):
    """[update] source / period / mode -> program içinde [general] update_source / update_period (dakika) / update_mode.
    Yalnız eski dosyalarda vardır; değerler settings.json'a taşınır (move_app_settings).
    v2.2 bu iki ayarı doğrudan [general]'a yazıyordu: okunur, ikisi de yazılıysa [update] geçerlidir.
    [update]'teki tanınmayan adlar yerinde kalır (unknown_shared söyler)."""
    u = data.get("update")
    if not isinstance(u, dict):
        return data
    data, rest = dict(data), dict(u)
    g = dict(data.get("general") or {})
    if "source" in rest:
        g["update_source"] = rest.pop("source")
    if "period" in rest:
        g["update_period"] = period_minutes(rest.pop("period"))
    if "mode" in rest:
        g["update_mode"] = rest.pop("mode")
    data["general"] = g
    if rest:
        data["update"] = rest
    else:
        del data["update"]
    return data


def unknown_shared(shared):
    """common_config.toml'daki tanınmayan bölümler ve [general] ayarları (ör. yazım hatası): yok sayılırlar."""
    known = SHARED_TABLES + LOCAL_ONLY_TABLES + ("general", "hotkey", "update")
    shared = flat_update(shared)
    g, u = shared.get("general"), shared.get("update")
    return ["[general] " + k for k in (g if isinstance(g, dict) else {}) if k not in SHARED_GENERAL and k not in DEFAULTS and k not in APP_KEYS + RETIRED_GENERAL] \
        + ["[update]" + (" " + k if k else "") for k in (u if isinstance(u, dict) else [""] if u is not None else [])] \
        + ["[%s]" % t for t in shared if t not in known]


def merge_config_data(local, shared):
    """config_<Ad>.toml (yerel) ile common_config.toml'u birleştirir. Dönüş: (veri, notlar).
    Ortak dosyanın tanımladığı ortak ayarlar geçerlidir; yerel dosyada tekrarlanırsa yok sayılır
    ve not düşülür. Yerel kısayollar ortak kısayollara eklenir (aynı tuşlar hariç)."""
    if shared is None:
        return flat_update(local), []
    local, shared, notes = flat_update(local), flat_update(shared), []
    data = {k: v for k, v in local.items() if k not in SHARED_TABLES}
    g = dict(local.get("general", {}))
    sg = shared.get("general", {})
    for k, v in sg.items():
        if k in SHARED_GENERAL:
            if k in OVERRIDABLE_GENERAL and k in g:
                continue                 # bilgisayara özel değer geçerli (2.1-rc30)
            if k in g and g[k] != v:
                notes.append(T("config_<Ad>.toml [general] {0}: common_config.toml'daki değer ({1!r}) geçerli, buradaki ({2!r}) yok sayıldı").format(k, v, g[k]))
            g[k] = v
        elif k in DEFAULTS and k not in APP_KEYS:
            notes.append(T("common_config.toml [general] {0}: bilgisayara özel bir değer, ortak dosyada yok sayıldı (config_<Ad>.toml'a yazın)").format(k))
    data["general"] = g
    for t in SHARED_TABLES:
        if t in shared:
            if local.get(t) and local.get(t) != shared[t]:
                notes.append(T("config_<Ad>.toml [{0}] bölümü: common_config.toml'daki geçerli, buradaki yok sayıldı").format(t))
            data[t] = shared[t]
        elif t in local:
            data[t] = local[t]
    for t in unknown_shared(shared):
        notes.append(T("common_config.toml: {0} tanınmıyor, yok sayıldı").format(t))
    for t in LOCAL_ONLY_TABLES:
        if t in shared:
            notes.append(T("common_config.toml [{0}] bölümü: bilgisayara özel, ortak dosyada yok sayıldı (config_<Ad>.toml'a yazın)").format(t))
    hks = list(shared.get("hotkey", []))
    seen = {_hk_norm(h.get("keys", "")) for h in hks}
    for h in local.get("hotkey", []):
        if _hk_norm(h.get("keys", "")) in seen:
            notes.append(T("config_<Ad>.toml kısayol {0!r}: common_config.toml'da da var, ortak olan geçerli").format(h.get('keys')))
            continue
        hks.append(h)
    data["hotkey"] = hks
    return data, notes


def read_config_data(path):
    """config_<Ad>.toml ve varsa yanındaki common_config.toml'u okuyup birleştirir. Dönüş: (veri, notlar,
    ortak dosya yolu ya da None)."""
    local = toml_load(path) if path and os.path.exists(path) else {}
    sp = shared_path(path) if path else None
    if sp and os.path.exists(sp):
        try:
            shared = toml_load(sp)
        except Exception as e:
            raise ValueError(T('{0} okunamadı: {1}').format(SHARED_FILE, e))
        data, notes = merge_config_data(local, shared)
        return data, notes, sp
    return flat_update(local), [], None


def layout_device_target(layout):
    """[[layout]] tüm monitörleri tek bir kanala geçiriyorsa ve move_devices kapalı değilse o
    kanal (klavye ve fare de geçer); değilse None."""
    if not isinstance(layout, dict) or layout.get("move_devices", True) is False:
        return None
    chans = set()
    for v in (layout.get("displays") or {}).values():
        try:
            chans.add(int(v))
        except (TypeError, ValueError):
            return None
    return chans.pop() if len(chans) == 1 else None


def shared_rev(path):
    """common_config.toml damgasındaki rev; dosya/damga yoksa None."""
    if not path or kovmate_history is None:
        return None
    try:
        with open(path, "rb") as f:
            st = kovmate_history.parse_stamp(f.read().decode("utf-8-sig", "replace"))
    except OSError:
        return None
    return int(st["rev"]) if st and st.get("rev") else None


def load_config(path):
    cfg = dict(DEFAULTS)
    zones, hotkeys = [], []
    notes, sp = [], None
    if path and os.path.exists(path):
        data, notes, sp = read_config_data(path)
        general = data.get("general", {})
        cfg.update({k: v for k, v in general.items()})
        cfg.update({k: v for k, v in data.get("devices", {}).items()})
        zones = data.get("zone", [])
        hotkeys = data.get("hotkey", [])
        cfg["display_defs"] = data.get("display", [])
        cfg["layout_defs"] = data.get("layout", [])
        cfg["quick_switch_cfg"] = data.get("quick_switch", {})
        cfg["computer_defs"] = data.get("computer", [])
        cfg["screen_defs"] = data.get("screen", [])
        cfg["this_os"] = general.get("this_os") or config_system("", os.path.basename(path))
        app = app_settings(os.path.dirname(os.path.abspath(path)), path)
        cfg.update(dict({k: DEFAULTS.get(k) for k in APP_KEYS}, **app))
        if app.get("language"):
            i18n_set_language(app["language"])
        LOG.info(T("Yapılandırma: %s%s"), path, f" + {sp}" if sp else "")
        for n in notes:
            LOG.warning(T("Yapılandırma: %s"), n)
    elif path:
        LOG.warning(T("Yapılandırma dosyası yok (%s); bölge tanımlı değil."), path)
    # Tüm monitörleri tek bilgisayara geçiren düzen (move_devices, varsayılan açık): yalnız düzen
    # uygulayan bölge ve kısayollar klavye ve fareyi de o bilgisayara geçirir.
    lt = {n: c for n, c in ((l.get("name"), layout_device_target(l)) for l in data.get("layout", []))
          if c is not None} if path and os.path.exists(path) else {}
    def follow_layout(items):
        out = []
        for it in items:
            if it.get("target_channel") is None and it.get("layout") in lt \
                    and not it.get("displays") and not it.get("devices"):
                it = dict(it, target_channel=lt[it["layout"]])
            out.append(it)
        return out
    zones, hotkeys = follow_layout(zones), follow_layout(hotkeys)
    cfg["zones"] = zones
    cfg["hotkeys"] = hotkeys
    cfg["config_notes"] = notes
    cfg["shared_path"] = sp
    cfg.setdefault("display_defs", [])
    cfg.setdefault("layout_defs", [])
    cfg.setdefault("quick_switch_cfg", {})
    return cfg


# ---------------------------------------------------------------------------
# Ekranlar (monitör giriş kaynağı, DDC/CI) — kovmate_monitor.py
# ---------------------------------------------------------------------------

def _channel_key(k, where):
    try:
        ch = int(k)
    except (TypeError, ValueError):
        raise ValueError(T("{0}: '{1}' bir kanal numarası değil (1, 2, 3)").format(where, k))
    if not 1 <= ch <= 3:
        raise ValueError(T('{0}: kanal {1} geçersiz (1, 2, 3)').format(where, ch))
    return ch


CLIP_KEY_ACTIONS = (("clipboard_send_keys", "send"), ("clipboard_paste_keys", "paste"))


def clipboard_hotkeys(cfg):
    """Uçan panonun kısayolları: [Hotkey] (hedefi yok, .clip = "send" | "paste"). Geçersizse ValueError."""
    out = []
    for key, action in CLIP_KEY_ACTIONS:
        keys = cfg.get(key, DEFAULTS[key])
        if keys is None:
            keys = []
        if not isinstance(keys, list) or not all(isinstance(k, str) for k in keys):
            raise ValueError(T("{0} = {1!r} geçersiz; kısayol listesi olmalı, ör. [\"Ctrl+Alt+C\"]").format(key, keys))
        for k in keys:
            if not k.strip():
                continue
            try:
                h = Hotkey(k, 1, [])
            except ValueError as e:
                raise ValueError("%s: %s" % (key, e))
            h.target, h.clip = None, action
            out.append(h)
    seen = {}
    for h in out:
        sig = (tuple(h.mods), h.win_vk)
        if sig in seen:
            raise ValueError(T("Uçan pano kısayolu {0} iki kez yazılmış").format(h.keys))
        seen[sig] = h
    return out


def parse_display_config(cfg):
    """[[display]], [[layout]] ve [quick_switch.N] bölümlerini doğrular.
    Döner: displays {ad: {"match", "inputs": {kanal: değer}}},
           layouts  {ad: {ekran adı: kanal}},
           quick     {kanal: {"displays", "layout", "repeat_displays", "repeat_layout"}}"""
    displays, layouts, quick = {}, {}, {}
    if not isinstance(cfg.get("display_force", False), bool):
        raise ValueError(T('display_force = {0!r} geçersiz; true veya false olmalı').format(cfg.get('display_force')))
    defs = cfg.get("display_defs", [])
    if defs and kovmate_monitor is None:
        raise ValueError(T("[[display]] için kovmate_monitor.py gerekli (programla aynı klasörde olmalı)"))
    for i, d in enumerate(defs):
        name = str(d.get("name", "")).strip()
        where = f"[[display]] '{name or i + 1}'"
        if not name:
            raise ValueError(T("[[display]] #{0}: 'name' eksik").format(i + 1))
        if name in displays:
            raise ValueError(T('{0}: aynı ad iki kez kullanılmış').format(where))
        # boş match (2.1-rc43, kullanıcı: "Seri no girebilecekleri bir alan da olsun. Girmezler ise ... otomatik
        # tarama"): monitör tanımlı kalır ama hiçbir monitörle eşleşmez; ayar uygulaması o monitörün bağlı olduğu
        # bilgisayarda açılınca seri numarasını tarayıp yazar
        match = str(d.get("match", "")).strip()
        raw = d.get("inputs", {})
        if not isinstance(raw, dict) or not raw:
            raise ValueError(T('{0}: \'inputs\' eksik, ör. inputs = {{ 1 = "hdmi1", 2 = "dp1" }}').format(where))
        inputs = {}
        for k, v in raw.items():
            ch = _channel_key(k, where)
            try:
                inputs[ch] = kovmate_monitor.parse_input(v)
            except ValueError as e:
                raise ValueError(f"{where}: {e}")
        # bir girişe tek kablo takılır: iki bilgisayar aynı girişte olamaz (2.1-rc21, kullanıcı:
        # "Bilgisayarlar bir monitore ayni porttan bagli olamaz")
        seen = {}
        for ch, v in sorted(inputs.items()):
            if v & 0xFF in seen:
                raise ValueError(T("{0}: kanal {1} ve kanal {2} aynı girişte ({3}); bir girişe tek bilgisayar bağlanabilir")
                                 .format(where, seen[v & 0xFF], ch, kovmate_monitor.input_name(v)))
            seen[v & 0xFF] = ch
        force = d.get("force", cfg.get("display_force", False))
        if not isinstance(force, bool):
            raise ValueError(T('{0}: force = {1!r} geçersiz; true veya false olmalı').format(where, force))
        displays[name] = {"match": match, "inputs": inputs, "force": force}

    def check_names(names, where):
        if isinstance(names, str):
            names = [names]
        for n in names or []:
            if n not in displays:
                raise ValueError(T("{0}: '{1}' adında [[display]] yok").format(where, n))
        return list(names or [])

    for i, l in enumerate(cfg.get("layout_defs", [])):
        name = str(l.get("name", "")).strip()
        where = f"[[layout]] '{name or i + 1}'"
        if not name:
            raise ValueError(T("[[layout]] #{0}: 'name' eksik").format(i + 1))
        mapping = l.get("displays", {})
        if not isinstance(mapping, dict) or not mapping:
            raise ValueError(T("{0}: 'displays' eksik, ör. displays = {{ sol = 2, sag = 1 }}").format(where))
        out = {}
        for disp, ch in mapping.items():
            check_names([disp], where)
            out[disp] = _channel_key(ch, where)
            if out[disp] not in displays[disp]["inputs"]:
                raise ValueError(T("{0}: '{1}' için kanal {2} girişi tanımlı değil").format(where, disp, out[disp]))
        layouts[name] = out

    def check_layout(name, where):
        if name is not None and name not in layouts:
            raise ValueError(T("{0}: '{1}' adında [[layout]] yok").format(where, name))
        return name

    for k, v in (cfg.get("quick_switch_cfg") or {}).items():
        ch = _channel_key(k, "[quick_switch]")
        where = f"[quick_switch.{ch}]"
        quick[ch] = {"displays": check_names(v.get("displays"), where),
                    "layout": check_layout(v.get("layout"), where),
                    "repeat_displays": check_names(v.get("repeat_displays"), where),
                    "repeat_layout": check_layout(v.get("repeat_layout"), where),
                    "repeat_skip": v.get("repeat_skip") is True}
        # 2.1-rc30: tuşa özel cihazlar; [] = yalnız monitörler (monitör ya da hazır ayar gerekir)
        if v.get("devices") is not None:
            devs = v.get("devices")
            if not isinstance(devs, list) or any(d not in ("keyboard", "mouse") for d in devs):
                raise ValueError(T('{0}: devices = {1!r} geçersiz; "keyboard" ve/veya "mouse" olmalı').format(where, devs))
            if not devs and not (quick[ch]["displays"] or quick[ch]["layout"]):
                raise ValueError(T("{0}: devices = [] ise monitör ya da hazır monitör düzeni (layout) verilmeli").format(where))
            quick[ch]["devices"] = list(devs)
    if mouse_button_cid(cfg) == -1:
        raise ValueError(T('mouse_switch_button = {0!r} geçersiz; "none", "gesture" ya da tuş kodu (ör. 0x00C3) olmalı').format(
            cfg.get("mouse_switch_button")))
    if kovmate_clipboard is not None:
        cs = kovmate_clipboard.check_config(cfg)
        cks = clipboard_hotkeys(cfg)
        if cks and cs["mode"] != "off" and cs["send"] == "key":
            for h in cfg.get("hotkeys", []):
                try:
                    hk = Hotkey(h.get("keys", ""), 1, [])
                except ValueError:
                    continue
                for ck in cks:
                    if (hk.mods, hk.win_vk) == (ck.mods, ck.win_vk):
                        raise ValueError(T("Uçan pano kısayolu {0} bir [[hotkey]] kısayoluyla aynı").format(ck.keys))
    if not isinstance(cfg.get("safe_targets", True), bool):
        raise ValueError(T('safe_targets = {0!r} geçersiz; true veya false olmalı').format(cfg.get("safe_targets")))
    if not isinstance(cfg.get("follow_mouse", True), bool):
        raise ValueError(T('follow_mouse = {0!r} geçersiz; true veya false olmalı').format(cfg.get("follow_mouse")))
    if not isinstance(cfg.get("devices_follow_displays", True), bool):
        raise ValueError(T('devices_follow_displays = {0!r} geçersiz; true veya false olmalı').format(
            cfg.get("devices_follow_displays")))
    for i, z in enumerate(cfg.get("zones", [])):
        where = f"[[zone]] '{z.get('name', i + 1)}'"
        if z.get("type", "edge") != "rect" and zone_place(z.get("monitor")) not in (None, "desktop"):
            check_names([z["monitor"]], where)
        check_names(z.get("displays"), where)
        check_layout(z.get("layout"), where)
    for i, h in enumerate(cfg.get("hotkeys", [])):
        where = f"[[hotkey]] '{h.get('keys', i + 1)}'"
        check_names(h.get("displays"), where)
        check_layout(h.get("layout"), where)
    return displays, layouts, quick


class DisplayManager:
    """Adlandırılmış ekranları bulur ve girişlerini değiştirir. Monitörler ilk kullanımda
    listelenir; bulunamazsa veya komut hata verirse liste yenilenip bir kez daha denenir."""

    def __init__(self, displays, layouts, active, unused=()):
        """unused: bu bilgisayarda kullanılmayan monitörler (unused_displays). Hiçbir tetikleyici, tuş ya da düğme
        onları geçirmez, "monitör kalmadı" hesabına girmezler; yalnız masaüstündeki yerleri bilinir."""
        self.all_defs = displays
        self.unused = {n for n in unused or () if n in displays}
        self.defs = {n: d for n, d in displays.items() if n not in self.unused}
        self.layouts, self.active = layouts, active
        self.mons, self._close = None, None
        self.last_same = []
        self.last_applied = {}    # son apply'da istenen girişe geçen ya da zaten orada olanlar
        self.recent = {}          # servisin henüz bölge hesabına katmadığı geçişler

    def _refresh(self):
        self.close()
        try:
            self.mons, self._close = kovmate_monitor.get_monitors()
        except Exception as e:
            LOG.warning(T("Monitörler listelenemedi: %s"), e)
            self.mons, self._close = [], None

    def close(self):
        if self._close:
            try:
                self._close()
            except Exception:
                pass
        self._close = None

    def _find(self, name):
        m = self.all_defs[name]["match"].lower()
        if not m:                                   # seri numarası henüz taranmadı (2.1-rc43)
            return None
        exact = [x for x in self.mons
                 if m in (x.serial.lower(), x.connector.lower(), x.model.lower())]
        cands = exact or [x for x in self.mons if x.matches(m)]
        if len(cands) > 1:
            LOG.warning(T("Ekran '%s': '%s' birden çok monitörle eşleşiyor; seri numarası kullanın"),
                        name, self.all_defs[name]["match"])
            return None
        return cands[0] if cands else None

    def places(self, monitors, screens=(), fresh=True):
        """{ad: dikdörtgen}: tanımlı monitörlerin bu bilgisayarın masaüstündeki yeri. Monitörlerin kimliği hiç
        okunamıyorsa yapılandırmadaki ekran düzeni ([[screen]]) kullanılır; okunuyor ama biri yoksa o monitör
        masaüstünde değildir."""
        if self.mons is None or fresh:
            self._refresh()
        out, known = {}, False
        for name in self.all_defs:
            mon = self._find(name)
            if mon is None or not mon.position:
                continue
            known = True
            hit = next((m for m in monitors if tuple(m[:2]) == tuple(mon.position[:2])), None)
            if hit:
                out[name] = tuple(hit)
        if not known:
            for s in screens or []:
                try:
                    q = tuple(int(s[k]) for k in ("x", "y", "w", "h"))
                except (KeyError, TypeError, ValueError):
                    continue
                if s.get("monitor") in self.all_defs and q in [tuple(m) for m in monitors]:
                    out[s["monitor"]] = q
        return out

    def away(self, this_ch, names=None):
        """Başka bir bilgisayarı gösterdiği kesin olan monitörler (girişi okunamayan sayılmaz)."""
        if self.mons is None:
            self._refresh()
        out = set()
        for name, d in self.defs.items():
            mon = self._find(name) if names is None or name in names else None
            if mon is None:
                continue
            try:
                cur = mon.get_input()
            except (kovmate_monitor.DDCError, OSError):
                continue
            if any(kovmate_monitor.same_input(cur, v) for c, v in d["inputs"].items() if c != this_ch):
                out.add(name)
        return out

    def mapping(self, target=None, displays=(), layout=None):
        """Tetikleyicinin ekran eşlemesi: önce düzen, sonra 'displays' -> hedef kanal.
        Kapalı kanallar (channels) atlanır."""
        out = dict(self.layouts.get(layout, {})) if layout else {}
        if target is not None:
            for d in displays or []:
                out[d] = target
        return {d: ch for d, ch in out.items() if ch in self.active and d not in self.unused}

    def device_target(self, mapping):
        """Eşleme tanımlı tüm monitörleri tek bir kanala geçiriyorsa o kanal; değilse None.
        Böyle bir geçişte klavye ve fare de o bilgisayara gitmeli, yoksa geri dönüş yalnız
        Hızlı Geçiş tuşuyla olur."""
        if not self.defs or not mapping or set(self.defs) - set(mapping):
            return None
        chans = set(mapping.values())
        return chans.pop() if len(chans) == 1 else None

    def on_channel(self, name, ch):
        """Monitör şu an kanal ch'nin girişinde mi? Okunamazsa False (bilinmiyor)."""
        value = self.defs[name]["inputs"].get(ch)
        if value is None:
            return False
        if self.mons is None:
            self._refresh()
        mon = self._find(name)
        if mon is None:
            return False
        try:
            return kovmate_monitor.same_input(mon.get_input(), value)
        except (kovmate_monitor.DDCError, OSError):
            return False

    def state_target(self, known=None):
        """Bu bilgisayarda görünen tanımlı monitörlerin hepsi şu an aynı kanalın girişindeyse o
        kanal; değilse None. known: {ad: kanal}, az önce geçirilen monitörler (giriş okumak
        yerine bu kullanılır: bazı monitörler değişimden sonra bir süre eski girişi bildirir).
        Bu bilgisayarda görünmeyen monitörler (kablosu yok ya da başka girişe geçince kaybolan)
        hesaba katılmaz; görünen bir monitörün girişi okunamaz ya da tanımlı bir kanala
        karşılık gelmezse None (emin olunmadan cihaz geçirilmez)."""
        known = dict(known or {})
        if self.mons is None:
            self._refresh()
        chans = set(known.values())
        for name, d in self.defs.items():
            if name in known:
                continue
            for attempt in (1, 2):
                mon = self._find(name)
                if mon is None:
                    break
                try:
                    cur = mon.get_input()
                except (kovmate_monitor.DDCError, OSError):
                    if attempt == 1:
                        self._refresh()         # başka girişe geçince kaybolmuş olabilir
                        continue
                    LOG.debug(T("Ekran '%s': giriş okunamadı; klavye/fare geçirilmiyor"), name)
                    return None
                ch = next((c for c, v in d["inputs"].items() if kovmate_monitor.same_input(cur, v)), None)
                if ch is None:
                    LOG.debug(T("Ekran '%s': giriş 0x%02X tanımlı bir kanala karşılık gelmiyor"), name, cur & 0xFF)
                    return None
                chans.add(ch)
                break
        return chans.pop() if len(chans) == 1 else None

    def none_here_target(self, this_ch, known=None, prefer=None):
        """Bu bilgisayarda görünen tanımlı monitörlerin hiçbiri artık this_ch'yi göstermiyorsa
        (monitörler farklı bilgisayarlara dağılmış olsa da) klavye ve farenin gideceği kanal:
        prefer (tetikleyicinin hedefi) monitörlerden birinde ise o, değilse en çok monitörün
        gösterdiği kanal. Biri hâlâ bu bilgisayarı gösteriyorsa, girişi okunamıyorsa ya da
        tanımlı bir kanala karşılık gelmiyorsa None. Kullanıcı 2.1-rc13: "tum monitorleri bir
        bilgisayara aktaran kisi klavye ve mouse'u da oraya aktarmak istiyordur"."""
        if this_ch is None:
            return None
        known = dict(known or {})
        if self.mons is None:
            self._refresh()
        chans = []
        for name, d in self.defs.items():
            if name in known:
                chans.append(known[name])
                continue
            mon = self._find(name)
            if mon is None:
                continue
            try:
                cur = mon.get_input()
            except (kovmate_monitor.DDCError, OSError):
                return None
            ch = next((c for c, v in d["inputs"].items() if kovmate_monitor.same_input(cur, v)), None)
            if ch is None:
                return None
            chans.append(ch)
        if not chans or this_ch in chans:
            return None
        if prefer in chans:
            return prefer
        return max(sorted(set(chans)), key=chans.count)

    def default_for(self, ch, wanted=None, primary=None):
        """Kanal ch'de ekran yokken oraya geçecek monitör: wanted (komut satırında yazılan ad), yoksa o bilgisayarın
        birincil monitörü (primary), o da bağlı değilse ch girişi tanımlı ilk monitör. "none" ise ya da uygun monitör yoksa None."""
        if wanted == "none":
            return None
        if wanted and wanted not in self.unused:
            return wanted if wanted in self.defs and ch in self.defs[wanted]["inputs"] else None
        if primary in self.defs and ch in self.defs[primary]["inputs"]:
            return primary
        return next((n for n, d in self.defs.items() if ch in d["inputs"]), None)

    def apply(self, mapping, quiet=False):
        if not mapping:
            return []
        if self.mons is None:
            self._refresh()
        done, same = [], []
        self.last_applied = {}
        for name, ch in mapping.items():
            value = self.defs[name]["inputs"].get(ch)
            if value is None:
                LOG.warning(T("Ekran '%s' için kanal %d girişi tanımlı değil"), name, ch)
                continue
            for attempt in (1, 2):
                mon = self._find(name)
                if mon is None:
                    if attempt == 1:
                        self._refresh()
                        continue
                    if not self.defs[name]["match"]:
                        LOG.warning(T("Ekran '%s' için seri numarası henüz yok; bağlı olduğu bilgisayarda "
                                      "kovmate uygulamasını açıp kaydedin"), name)
                    else:
                        LOG.warning(T("Ekran '%s' (%s) bu bilgisayarda bulunamadı; kablosu bu "
                                      "bilgisayara bağlı mı?"), name, self.defs[name]["match"])
                    break
                try:
                    # önce şu anki giriş okunur; zaten oradaysa komut gönderilmez
                    if mon.switch_input(value, force=self.defs[name].get("force", False)):
                        done.append(T('{0} -> {1} (kanal {2})').format(name, kovmate_monitor.input_name(value), ch))
                    else:
                        same.append(f"{name} ({kovmate_monitor.input_name(value)})")
                    self.last_applied[name] = self.recent[name] = ch
                    break
                except kovmate_monitor.DDCError as e:
                    if attempt == 1:
                        self._refresh()
                        continue
                    LOG.warning(T("Ekran '%s' geçirilemedi: %s"), name, e)
        if done:
            LOG.info(T("Ekranlar: %s"), ", ".join(done))
            note_desk()
        if same:
            (LOG.debug if quiet else LOG.info)(
                T("Ekranlar zaten doğru girişte, komut gönderilmedi: %s"), ", ".join(same))
        self.last_same = same
        return done


# ---------------------------------------------------------------------------
# Uygulama
# ---------------------------------------------------------------------------

def mouse_button_cid(cfg):
    """mouse_switch_button ayarının tuş kodu: None = kapalı, -1 = geçersiz."""
    v = cfg.get("mouse_switch_button", "none")
    if v in (None, "", "none", False):
        return None
    if isinstance(v, str) and v.lower() in MOUSE_BUTTON_CIDS:
        return MOUSE_BUTTON_CIDS[v.lower()]
    try:
        n = int(v, 0) if isinstance(v, str) else int(v)
    except (TypeError, ValueError):
        return -1
    return n if 0 < n <= 0xFFFF else -1


class App:
    def __init__(self, cfg):
        self.cfg = cfg
        try:
            self.active = active_channels(cfg)
            disp, layouts, self.quick_cfg = parse_display_config(cfg)
        except ValueError as e:
            raise SystemExit(T('Yapılandırma hatası: {0}').format(e))
        self.displays = DisplayManager(disp, layouts, self.active, cfg.get("unused_displays")) if disp else None
        self.rx = None
        self.rx_info = None
        self.clip = None          # uçan pano (yalnız serviste)
        self.start_clip = None    # onu başlatan işlev (run çağırır)
        self.presence = None      # ortak klasör kimlik dosyası (yalnız serviste)
        self.devices = {}         # slot -> DeviceInfo
        self.refresh_interval = 10.0   # geç yanıt veren cihazları yeniden deneme aralığı (sn)
        self.events = queue.Queue()
        self._lost = threading.Event()
        self._es = None           # yakalanan Hızlı Geçiş tuşları: {"slot","fi","cids","name"}
        self._listen = None          # yalnız tuş testinde: gelen her olay
        self._es_cache = {}       # klavye adı -> (feature index, {cid: flags})
        self._es_pressed = set()
        self._es_warned = False
        self._es_capable = {}     # klavye adı -> tuşları yakalanabildi mi
        self.stop_file = None     # varsa ve dosya oluşursa run() düzgünce çıkar
        self._kb_sent_at = -1e9   # klavyeyi bu servis en son ne zaman gönderdi
        self._ms_sent_at = -1e9   # fareyi bu servis en son ne zaman gönderdi (fare takibi)
        self._mb = None           # yönlendirilmiş fare düğmesi: {"slot", "fi", "cid"}
        self._mch = None          # farenin yönlendirilmiş kanal düğmeleri (2.1-rc30): {"slot","fi","cids"}
        self._mch_pressed = set()
        self._newer_logged = set()
        # v2.2: cihaz geri gelince ne olduğunu ayırt etmek için. True: bu bilgisayardaydı (uyku, güç
        # anahtarı, alıcı çıkarma); False: başka bilgisayara gitti; yok: bilinmiyor
        self._home = {}
        # uyuduğu için geçişe katılamayan cihaz: rol -> hedef kanal; uyanınca arkadan gönderilir
        self._follow_later = {}
        self._follow_due = {}     # rol -> gönderme zamanı (öteki cihaz da buraya geliyorsa vazgeçilir)
        self._service = False     # run() çalışıyor (servis); komutlarda False
        self._setup_todo = {}     # tuşları yakalanamayan (yanıt vermeyen) cihazlar: slot -> kalan deneme
        self._late = set()        # bağlandığını bildirip sorguya yanıt vermeyen slotlar
        self._sent_wait = {}         # gönderilen ama ayrıldığı henüz görülmeyen cihazlar (sent_step)
        self._ms_owned = set()       # kanal düğmesi serviste olan fareler (adları)
        self._sent_here = False      # son gelen fareyi başka bilgisayarın servisi mi gönderdi
        self._ws = {}             # slot -> WirelessDeviceStatus özelliğinin sırası
        self.profile_rev = shared_rev(cfg.get("shared_path"))   # ortak profil rev'i (çerez işareti, 2.1-rc44)
        self._mb_pressed = False

    # --- alıcı ---
    def pick_receiver(self):
        recs = find_receivers()
        want = self.cfg.get("receiver", "auto")
        if want not in (None, "auto"):
            recs = [r for r in recs if str(r["path"]).endswith(str(want))
                    or str(want).lower() == r["kind"].lower()
                    or str(want).lower() == f"{r['pid']:04x}"]
        if not recs:
            return None
        return recs[0]

    def open_receiver(self, quiet=False, allow_empty=False):
        """Alıcıyı ve Bluetooth'a doğrudan bağlı cihazları açar (Hub). Hiçbiri yoksa False;
        allow_empty ise (servis) boş açılır, sonradan bağlananlar refresh() ile eklenir."""
        info = self.pick_receiver()
        bt = self.cfg.get("bluetooth", True) is not False
        directs = find_direct() if bt else []
        allow_empty = allow_empty and bt
        if info and allow_empty and recv_partial(info):
            info = None                # Hub.refresh birazdan tamamıyla açar
        if not info and not directs and not allow_empty:
            if not quiet:
                LOG.error(T("USB alıcısı bulunamadı%s."),
                          "" if IS_WINDOWS else
                          T(" (takılı mı? /dev/hidraw* erişim izni var mı? udev kuralını kurun)"))
                if bt:
                    LOG.error(T("Bluetooth'a doğrudan bağlı uyumlu klavye ya da fare de bulunamadı."))
            return False
        t = None
        if info:
            try:
                t = open_transport(info)
            except PermissionError:
                LOG.error(T("%s açılamadı: izin yok. udev kuralını kurup alıcıyı çıkarıp takın."),
                          info["path"])
            except OSError as e:
                LOG.error(T("%s açılamadı: %s"), info["path"], e)
            if t is None and not directs and not allow_empty:
                return False
        self._lost.clear()
        self.rx = Hub(info if t else None, t, on_connection=self._on_conn,
                      on_disconnect=self._lost.set, on_event=self._on_event,
                      find_recv=self.pick_receiver, bluetooth=bt)
        self.rx_info = info if t else None
        self.devices = {}
        self._es = None
        if t is not None:
            LOG.info(T("Alıcı: %s (%s, 046D:%04X)"), info["path"], info["kind"], info["pid"])
        for d in directs:
            self.rx.add_direct(d)
        if not self.rx.slots() and not quiet:
            LOG.warning(T("Şimdilik alıcı ya da Bluetooth'a bağlı uyumlu klavye/fare yok; "
                          "takılınca/bağlanınca kullanılacak"))
        return True

    def _on_conn(self, slot, linked):
        self.events.put(("conn", slot, linked))
        if self._service:
            note_desk()

    # --- Hızlı Geçiş tuşlarını yakalama (quick_switch_mode = "control") ---
    def _on_event(self, slot, fidx, func, data):
        """Okuyucu iş parçacığından: yönlendirilmiş tuş olayı (REPROG_V4, olay 0)."""
        if self._listen:
            self._listen(slot, fidx, func, bytes(data))
        if func == 0 and fidx == self._ws.get(slot) and len(data) >= 3 and data[0] == 1:
            if data[2] == 1:
                self.events.put(("power", slot))      # güç anahtarıyla açıldı
            return
        mb = self._mb
        if mb and slot == mb["slot"] and fidx == mb["fi"] and func == 0 and len(data) >= 8:
            pressed = mb["cid"] in {(data[i] << 8) | data[i + 1] for i in range(0, 8, 2)}
            if pressed and not self._mb_pressed:
                self.events.put(("mbutton",))
            self._mb_pressed = pressed
            if not (self._mch and slot == self._mch["slot"]):
                return
        mch = self._mch
        if mch and slot == mch["slot"] and fidx == mch["fi"] and func == 0 and len(data) >= 8:
            # 2.1-rc30: farenin 1/2/3 kanal düğmesi = klavyedeki Hızlı Geçiş tuşu
            pressed = {(data[i] << 8) | data[i + 1] for i in range(0, 8, 2)} - {0}
            for cid in pressed - self._mch_pressed:
                ch = mch["cids"].get(cid)
                if ch:
                    self.events.put(("quick", ch))
            self._mch_pressed = pressed
            return
        es = self._es
        if not es or slot != es["slot"] or fidx != es["fi"] or func != 0 or len(data) < 8:
            return
        pressed = {(data[i] << 8) | data[i + 1] for i in range(0, 8, 2)} - {0}
        new = pressed - self._es_pressed
        self._es_pressed = pressed
        for cid in new:
            ch = es["cids"].get(cid)
            if ch:
                self.events.put(("quick", ch))

    def quick_switch_attach(self, kb, quiet=False):
        """Klavyenin Hızlı Geçiş tuşlarını servise yönlendir (geçici yönlendirme)."""
        cids = [int(c) for c in self.cfg.get("quick_switch_cids", QUICK_SWITCH_CIDS)][:3]
        warn = (lambda *a: None) if (quiet or self._es_warned) else LOG.warning
        try:
            if kb.name in self._es_cache:
                fi, avail = self._es_cache[kb.name]
            else:
                fi = self.rx.feature_index(kb.slot, FEAT_REPROG_V4)
                ctrls = (self.rx.list_controls(kb.slot, fi) or []) if fi else []
                avail = dict(ctrls)
                if fi is None or (fi and not ctrls):
                    self.setup_later(kb)  # klavye yanıt vermedi; sonra tekrar denenir
                    return False
                self._es_cache[kb.name] = (fi, avail)
            if not fi:
                warn(T("%s tuş yönlendirmeyi (0x1B04) desteklemiyor; Hızlı Geçiş yakalanamaz"),
                     kb.name)
                self._es_warned = True
                self._es_capable[kb.name] = False
                return False
            mapping, silent = {}, False
            for ch, cid in enumerate(cids, start=1):
                flags = avail.get(cid)
                if flags is None or not flags & 0x20:
                    continue
                if self.rx.set_divert(kb.slot, fi, cid, True) is not None:
                    mapping[cid] = ch
                else:
                    silent = True
            if silent:
                self.setup_later(kb)
                if not mapping:
                    return False
        except HidppError as e:
            self.setup_later(kb)
            warn(T("Hızlı Geçiş tuşları yakalanamadı: %s"), e)
            self._es_warned = True
            return False
        if not mapping:
            warn(T("%s: Hızlı Geçiş tuşları (%s) yönlendirilemiyor; 'check-quick-switch' "
                 "komutuyla kontrol edin"), kb.name, ", ".join(f"0x{c:04X}" for c in cids))
            self._es_warned = True
            self._es_capable[kb.name] = False
            return False
        self._es_capable[kb.name] = True
        self._es = {"slot": kb.slot, "fi": fi, "cids": mapping, "name": kb.name}
        self._es_pressed = set()
        LOG.info(T("Klavye bağlandı, Hızlı Geçiş tuşları kullanıma hazır (%s): kanal %s"), kb.name,
                 ", ".join(str(c) for c in sorted(mapping.values())))
        return True

    def quick_switch_release(self):
        """Yönlendirmeyi kaldır: klavye tuşları yeniden kendi işlevini görsün."""
        es, self._es = self._es, None
        if not es or not self.rx:
            return
        wait = True
        for cid in es["cids"]:
            try:
                # v2.2: klavye bir kez yanıt vermezse kalanlar beklemeden gönderilir (geçiş gecikmesin)
                r = self.rx.call(es["slot"], es["fi"], 3, [cid >> 8, cid & 0xFF, DIVERT_OFF, 0, 0], reply=wait)
                wait = wait and r is not None
            except (HidppError, OSError):
                pass

    # --- cihaz geri gelince hazırlık (v2.2) ---
    SETUP_TRIES = 8

    def setup_later(self, dev):
        """Cihaz yanıt vermedi: tuşları run() döngüsünde yeniden yakalanır (en çok SETUP_TRIES kez)."""
        self._setup_todo.setdefault(dev.slot, self.SETUP_TRIES)

    def mouse_captured(self):
        """Farenin kendi kanal düğmesi serviste mi? Öyleyse fare kendiliğinden başka bilgisayara gidemez."""
        return bool(self._mch) or bool(self._mb and self._mb["cid"] == HOST_SWITCH_CID)

    def mouse_was_sent(self, ms):
        """Buraya gelen fareyi başka bilgisayarın servisi mi gönderdi? Kanal düğmesi yakalanabilen fare
        kovmate çalışan bilgisayardan başka türlü gelemez (ek yazma gerekmez); diğerlerinde SENT_MARK."""
        return self._sent_here or (ms is not None and ms.name in self._ms_owned)

    def note_home(self):
        """Şu an burada görülen klavye ve fare: sonradan ayrılırsa nereye gittiğine bakılır."""
        for d in self.devices.values():
            if d.kind == 0:
                self._home["keyboard"] = True
            elif d.kind in POINTER_KINDS:
                self._home["mouse"] = True

    FOLLOW_LATER_S = 2.0

    def follow_later(self, role, channel):
        """Cihaz bu bilgisayarın ama uykuda/kapalı (klavye birkaç dakikada uyur): geçiş ona ulaşmadı.
        Uyanınca aynı kanala gönderilir ki klavye ve fare ayrı bilgisayarlarda kalmasın."""
        if not self._service:
            note_sent(role, "want", channel)      # `kovmate switch`: çalışan servis tamamlar
            return False
        home = self._home.get(role)
        if home is None and role == "keyboard" and \
                str(self.cfg.get("quick_switch_mode", "control")).lower() == "control":
            # Yeri bilinmiyor: buraya gönderilmiş ama uyuduğu için hiç bağlanmamış olabilir. Tuşlar
            # serviste olduğundan klavye buraya faresiz gelmez; fare yokken uyanırsa buradaydı.
            self._follow_later[role] = channel
            LOG.info(T("  klavye bu bilgisayarda görünmüyor; burada uyanırsa kanal %d'ye gönderilecek (%s)"),
                     channel, self.why_missing())
            return True
        if home is not True:
            return False
        self._follow_later[role] = channel
        LOG.info(T("  %s uykuda ya da kapalı; açılınca kanal %d'ye gönderilecek"),
                 {"keyboard": T("klavye"), "mouse": T("fare")}[role], channel)
        return True

    def follow_arrived(self, role):
        """role bu bilgisayara bağlandı: bekleyen gönderme varsa zamanı kurulur, ötekininki iptal olur."""
        if self.clip is not None:
            self.clip.arrived()       # uçan pano: diğer bilgisayardan gelen metne bakılır (beklemez)
        self._follow_later.pop("mouse" if role == "keyboard" else "keyboard", None)
        if role in self._follow_later:
            self._follow_due[role] = time.monotonic() + self.FOLLOW_LATER_S

    def follow_step(self):
        for role, t in list(self._follow_due.items()):
            if time.monotonic() < t:
                continue
            del self._follow_due[role]
            ch = self._follow_later.pop(role, None)
            other = "mouse" if role == "keyboard" else "keyboard"
            if ch is None or self.has_role(other) or not self.has_role(role):
                continue
            LOG.info(T("%s açıldı; diğer cihazın gittiği kanal %d'ye gönderiliyor"),
                     {"keyboard": T("klavye"), "mouse": T("fare")}[role], ch)
            self.switch(ch, roles=(role,), auto=True)

    def note_left(self, role, captured):
        """Cihaz servis göndermeden ayrıldı. Kanal tuşu serviste olan cihaz yalnız uyur ya da kapanır:
        bu bilgisayarın cihazı sayılır. `kovmate switch` / `key` (uygulama) gönderdiyse gitmiştir."""
        if self._home.get(role) is False:
            return
        if role in read_sent():
            self._home[role] = False
            other = "mouse" if role == "keyboard" else "keyboard"
            ch = read_sent("want").get(other)
            if ch:
                self.follow_later(other, ch)
        elif not captured:
            self._home.pop(role, None)

    def mouse_was_here(self):
        """Yeniden bağlanan fare başka bilgisayardan mı geldi, yoksa hep burada mıydı? Bilinmiyorsa:
        klavye bu bilgisayarda uyuyor/kapalıysa fare de buradaydı sayılır."""
        h = self._home.get("mouse")
        if h is not None:
            return h
        return bool(self._home.get("keyboard")) and not self.has_role("keyboard")

    def mouse_controls(self, ms):
        """(REPROG özelliğinin sırası, {tuş kodu: bayraklar}); fare yanıt vermediyse sonra yeniden denenir."""
        fi = self.rx.feature_index(ms.slot, FEAT_REPROG_V4)
        ctrls = self.rx.list_controls(ms.slot, fi) if fi else []
        if fi is None or ctrls is None:
            self.setup_later(ms)
        return fi or 0, dict(ctrls or [])

    def mouse_channels_attach(self, ms):
        """Yeni farelerde alttaki 1/2/3 kanal düğmeleri yönlendirilebilir olarak listelenirse
        (Host Switch Channel 0x00D1..0x00D3) klavyedeki Hızlı Geçiş tuşları gibi yakalanır
        (2.1-rc30, kullanıcı: "o tuslara erisebildiginde, klavyedeki ayni davranis olmali").
        Tek düğmeyle sıradakine geçen farelerde bu düğmeler listede yoktur."""
        if ms is None or str(self.cfg.get("quick_switch_mode", "control")).lower() != "control":
            return False
        try:
            fi, ctrls = self.mouse_controls(ms)
            mapping = {}
            for ch, cid in enumerate(QUICK_SWITCH_CIDS, start=1):
                flags = ctrls.get(cid)
                if flags is not None and flags & 0x20:
                    if self.rx.set_divert(ms.slot, fi, cid, True) is not None:
                        mapping[cid] = ch
                    else:
                        self.setup_later(ms)
        except HidppError as e:
            self.setup_later(ms)
            LOG.debug(T("Farenin kanal düğmeleri yakalanamadı: %s"), e)
            return False
        if not mapping:
            return False
        self._mch = {"slot": ms.slot, "fi": fi, "cids": mapping}
        self._ms_owned.add(ms.name)
        self._mch_pressed = set()
        LOG.info(T("Fare bağlandı, kanal düğmeleri kullanıma hazır (%s): kanal %s"), ms.name,
                 ", ".join(str(c) for c in sorted(mapping.values())))
        return True

    def mouse_button_attach(self, ms, quiet=False):
        """Farenin seçilen düğmesini (mouse_switch_button) servise yönlendir (2.1-rc20).
        2.1-rc30: önce farenin kanal düğmeleri (varsa) yakalanır."""
        if ms is None:
            return False
        if ms.slot not in self._ws:
            try:
                fi = self.rx.feature_index(ms.slot, FEAT_WIRELESS_STATUS)
                if fi is not None:
                    self._ws[ms.slot] = fi or None
            except HidppError:
                pass
        has_ch = self.mouse_channels_attach(ms)
        cid = mouse_button_cid(self.cfg)
        auto = False
        if not cid and not has_ch and \
                str(self.cfg.get("quick_switch_mode", "control")).lower() == "control":
            # 2.1-rc48: farenin alttaki kanal düğmesi yakalanabiliyorsa Hızlı Geçiş tuşu gibi
            # (sıradaki bilgisayar) servis geçirir; yakalanamazsa fare takibi devam eder
            cid, auto, quiet = HOST_SWITCH_CID, True, True
        if not cid or cid == -1:
            return has_ch
        try:
            fi, ctrls = self.mouse_controls(ms)
            flags = ctrls.get(cid)
            if flags is None or not flags & 0x20:
                if not quiet and ms.slot not in self._setup_todo:
                    LOG.warning(T("%s: geçiş düğmesi (0x%04X) yönlendirilemiyor; mouse_switch_button çalışmaz"),
                                ms.name, cid)
                return False
            if self.rx.set_divert(ms.slot, fi, cid, True) is None:
                self.setup_later(ms)
                return False
        except HidppError as e:
            self.setup_later(ms)
            if not quiet:
                LOG.warning(T("Fare düğmesi yakalanamadı: %s"), e)
            return False
        self._mb = {"slot": ms.slot, "fi": fi, "cid": cid}
        if cid == HOST_SWITCH_CID:
            self._ms_owned.add(ms.name)
        self._mb_pressed = False
        if auto:
            LOG.info(T("Fare bağlandı, kanal düğmesi kullanıma hazır (%s)"), ms.name)
        else:
            LOG.info(T("Fare bağlandı, geçiş düğmesi kullanıma hazır (%s, 0x%04X)"), ms.name, cid)
        return True

    def mouse_button_release(self):
        mch, self._mch = self._mch, None
        if mch and self.rx:
            for cid in mch["cids"]:
                try:
                    self.rx.set_divert(mch["slot"], mch["fi"], cid, False)
                except (HidppError, OSError):
                    pass
        mb, self._mb = self._mb, None
        if mb and self.rx:
            try:
                self.rx.set_divert(mb["slot"], mb["fi"], mb["cid"], False)
            except (HidppError, OSError):
                pass

    def next_channel(self, this_ch):
        """Fare düğmesiyle geçişte sıradaki bilgisayar: etkin kanallarda bu kanaldan sonraki
        (sonuncudaysa ilki)."""
        act = sorted(c for c in self.active if c != this_ch)
        known = {c.get("channel") for c in self.cfg.get("computer_defs") or [] if isinstance(c, dict)}
        if known & set(act):                      # tanımlı bilgisayarı olmayan kanal atlanır
            act = [c for c in act if c in known]
        if not act or this_ch is None:
            return None
        return next((c for c in act if c > this_ch), act[0])

    HOME_KEEP_S = 120.0

    def save_home(self):
        """Servis yeniden başlatılırken (ayar kaydedilince) uyuyan cihazların nerede olduğu unutulmasın."""
        d = _read_moves()
        d["home"] = {"t": time.time(), "home": self._home, "follow": self._follow_later}
        _write_moves(d)

    def load_home(self):
        try:
            e = _read_moves()["home"]
            if abs(time.time() - float(e["t"])) <= self.HOME_KEEP_S:
                self._home = {r: bool(v) for r, v in e["home"].items() if r in ("keyboard", "mouse")}
                self._follow_later = {r: int(c) for r, c in e["follow"].items()
                                      if r in ("keyboard", "mouse") and int(c) in self.active}
        except (KeyError, TypeError, ValueError, AttributeError):
            pass

    def shutdown(self):
        if self.clip is not None:
            self.clip.stop()
        if self.presence is not None:
            self.presence.stop()
        if self._service:
            self.save_home()
            self._service = False
        if self.rx:
            self.mouse_button_release()
            self.quick_switch_release()
            self.rx.close()
        if self.displays:
            self.displays.close()

    def screen_for(self, ch, displays=None, layout=None):
        """Klavye/fare kanal ch'ye gidiyor: tetikleyici monitör getirmiyorsa ve hedefte hiç ekran
        yoksa o bilgisayarın birincil monitörünü (bilinmiyorsa ch girişi tanımlı ilk monitör)
        ekler. kullanıcının kural seti (2026-12-14, 3 ve 6b): klavye/fare ekransız bir bilgisayarda
        kalmasın; hedefte ekran varsa yalnız klavye/fare gider (5a ilk aşama). Dizüstünün kendi
        ekranı ekran sayılır. Monitörü hiç bağlı olmayan bilgisayara yalnız klavye/fare gider (2)."""
        if displays and self.displays:                 # bu bilgisayarda kullanılmayan monitör yazılmamış sayılır
            displays = [d for d in displays if d not in self.displays.unused]
        if displays or layout or not self.displays or ch is None:
            return displays
        if is_laptop(self.cfg, ch):
            return displays
        dm = self.displays
        if any(dm.on_channel(n, ch) for n in dm.defs):
            return displays
        d = dm.default_for(ch, primary=primary_of(self.cfg, ch))
        if d:
            LOG.info(T("Kanal %d bilgisayarında ekran yok; monitör de geçiyor: %s"), ch, d)
            return [d]
        return displays

    def quick_first_stage(self, ch, es_devices=("keyboard", "mouse"), ecfg=None):
        """Hızlı Geçiş N tuşu (başka bilgisayardayken): [quick_switch.N] ayarındaki cihazlar ve monitörler.
        Servis tuşa basılınca, `kovmate key N` (Ana sayfa › Sık kullanılanlar, 2.1-rc44) aynı işi yapar."""
        ecfg = self.quick_cfg.get(ch, {}) if ecfg is None else ecfg
        # 2.1-rc30: tuşa özel cihazlar ([quick_switch.N] devices; [] = yalnız monitörler)
        k_devs = tuple(ecfg["devices"]) if ecfg.get("devices") is not None else tuple(es_devices)
        if "keyboard" in k_devs:
            self.quick_switch_release()
        ok = True
        if k_devs:
            ok = bool(self.switch(ch, roles=k_devs))
        # [quick_switch.N] monitör yazmıyorsa: hedefte ekran yoksa onun birincil
        # monitörü de geçer, varsa yalnız klavye/fare (kural 5a/6b)
        es_disp = self.screen_for(ch, ecfg.get("displays"), ecfg.get("layout")) \
            if k_devs else ecfg.get("displays")
        done = self.apply_displays(ch, es_disp, ecfg.get("layout"),
                                   moved=ch if set(k_devs) >= {"keyboard", "mouse"} else None)
        return ok, k_devs, done

    def desk_area(self, monitors, away=None, fresh=True):
        """(adlar, alan): tanımlı monitörlerin yeri ve bu bilgisayarı gösteren monitörler. Yalnız "desktop" ya da
        monitör adı yazan bölge varken monitörlere sorulur; away verilmişse girişler yeniden okunmaz."""
        kinds = {zone_place(z.get("monitor")) for z in self.cfg["zones"] if z.get("type", "edge") != "rect"} - {None}
        if not kinds or not self.displays:
            return {}, None
        every = self.displays.places(monitors, self.cfg.get("screen_defs"), fresh)
        names = {n: r for n, r in every.items() if n not in self.displays.unused}
        if "desktop" not in kinds or len(monitors) < 2:
            self.desk_away = set()
            return names, None
        if away is None:
            away = self.displays.away(self.cfg.get("this_channel") or getattr(self, "this_ch", None), names)
        self.desk_away = set(away)
        # çoğaltılan monitörlerden biri bile bu bilgisayarı gösteriyorsa ekran buradadır
        here = {names[n] for n in names if n not in away}
        gone = {r for n, r in every.items() if n in away or n not in names} - here
        return names, [m for m in monitors if tuple(m) not in gone] or None

    def zone_rank(self, names):
        """Aynı yere düşen bölgelerde sıra: monitör adına bağlı, sonra ötekiler. Çoğaltmada iki monitör tek ekrandır:
        ana ekranın bölgesi öne geçer."""
        main = next((s.get("monitor") for s in self.cfg.get("screen_defs", []) if s.get("primary")), None)
        return lambda z: 2 if z.place == "desktop" else 1 if z.place not in names or z.place != main else 0

    def apply_displays(self, target=None, displays=(), layout=None, quiet=False, moved=None):
        """Tetikleyiciye bağlı ekranları (DDC/CI) geçirir; tanımlı değilse bir şey yapmaz.
        Tüm monitörler bu bilgisayar dışında tek bir bilgisayara geçiyorsa klavye ve fare de
        geçer (moved: tetikleyicinin zaten klavye/fareyi gönderdiği kanal; o zaman tekrar
        gönderilmez). Düzende move_devices = false ise geçmez. Çoğalt modunda da yalnız
        tetikleyicide yazan monitörler geçer (kullanıcı isteği, 2.0.1)."""
        if not self.displays or not (displays or layout):
            return []
        mapping = self.displays.mapping(target, displays, layout)
        done = self.displays.apply(mapping, quiet=quiet)
        ch = self.displays.device_target(mapping)
        off = False
        if layout:
            ldef = next((l for l in self.cfg.get("layout_defs", []) if l.get("name") == layout), {})
            off = isinstance(ldef, dict) and ldef.get("move_devices", True) is False
        if off:
            ch = None
        this_ch = getattr(self, "this_ch", None) or self.cfg.get("this_channel") \
            or self.detected_channel()
        if ch is None and not off and this_ch and self.displays.last_applied \
                and self.cfg.get("devices_follow_displays", True):
            ch = self.displays.state_target(self.displays.last_applied)
            if ch is None:
                ch = self.displays.none_here_target(this_ch, self.displays.last_applied, target)
                if ch is not None and ch != moved:
                    LOG.info(T("Bu bilgisayarda monitör kalmadı; klavye ve fare kanal %d bilgisayarına "
                               "geçiriliyor"), ch)
                    self.switch(ch, auto=True)
                return done
            if ch is not None and ch != this_ch and ch != moved:
                LOG.info(T("Bu bilgisayara bağlı monitörlerin hepsi kanal %d bilgisayarında; "
                           "klavye ve fare de geçiriliyor"), ch)
                self.switch(ch, auto=True)
            return done
        if ch is not None and this_ch and ch != this_ch and ch != moved:
            LOG.info(T("Tüm monitörler kanal %d bilgisayarına geçti; klavye ve fare de geçiriliyor"), ch)
            self.switch(ch, auto=True)
        return done

    def scan(self, slots=None, tries=1):
        if slots is None:
            slots = self.rx.slots()
        for s in slots:
            d = self.rx.probe(s, tries)
            if d and d.complete:
                self.devices[s] = d
                LOG.debug("  %r", d)
            else:
                # bilgisi eksik cihaz önbelleğe alınmaz: türü bilinmezse klavye/fare
                # olarak tanınamaz ve bir daha sorgulanmazdı
                self.devices.pop(s, None)
                LOG.debug(T("  slot %d: %s"), s, getattr(self.rx, "last_probe", {}).get(s, "?"))

    def resolve(self, role):
        """role: 'keyboard' / 'mouse' -> DeviceInfo veya None (bu PC'de değilse)."""
        spec = self.cfg.get(role, "auto")

        def matches(d):
            if isinstance(spec, int):
                return d.slot == spec
            if spec in (None, "auto"):
                return d.kind == 0 if role == "keyboard" else d.kind in POINTER_KINDS
            return str(spec).lower() in d.name.lower()

        for d in self.devices.values():
            if matches(d):
                return d
        # önbellekte yok: tekrar tara (cihaz yeni bağlanmış olabilir). Bağlı ama meşgul bir
        # cihaz sorguya geç yanıt verebilir: birkaç kez dene.
        slots = [spec] if isinstance(spec, int) else [s for s in self.rx.slots() if s not in self.devices]
        self.scan(slots, tries=3)
        for d in self.devices.values():
            if matches(d):
                return d
        return None

    def why_missing(self):
        lp = getattr(self.rx, "last_probe", {}) if self.rx else {}
        # v2.2 (kullanıcı: "mouse icin slot 1,2,3,4,5,6 diyor"): çevrimdışılar tek tek sayılmaz
        parts = [f"{'Bluetooth' if is_direct_slot(s) else 'slot %d' % s}: {probe_reason(r)}"
                 for s, r in sorted(lp.items())
                 if s not in self.devices and r not in ("empty", "offline")]
        if any(r == "offline" for s, r in lp.items() if s not in self.devices):
            parts.insert(0, T("çevrimdışı: uykuda, kapalı ya da başka bilgisayarda"))
        if parts:
            return "; ".join(parts)
        if self.rx is not None and getattr(self.rx, "recv", None) is None:
            return T("alıcı yok, Bluetooth'ta da yok")
        return T("alıcıda eşleşmiş başka cihaz yok")

    def has_role(self, role):
        """Önbellekte (taramadan) bu rolde bir cihaz var mı?"""
        spec = self.cfg.get(role, "auto")
        for d in self.devices.values():
            if isinstance(spec, int):
                if d.slot == spec:
                    return True
            elif spec in (None, "auto"):
                if (d.kind == 0) if role == "keyboard" else (d.kind in POINTER_KINDS):
                    return True
            elif str(spec).lower() in d.name.lower():
                return True
        return False

    # --- ulaşılamayan bilgisayara cihaz gönderilmez (2.1-rc22) ---
    # Kullanıcı: "simdi olmayan bir bilgisar icin hepsini 3. bir bilgisayara yonlendirdigimizde geri
    # almak sikinti olacak". kovmate'in çalıştığı her bilgisayar, cihaz kendisine bağlanınca o
    # cihazın kendi kanal çerezine "burada kovmate var" işareti yazar. Otomatik geçişler (kenar ve
    # köşeler, "monitör kalmayınca klavye/fare de geçer", fare/klavye takibi) bu işareti hiç
    # görülmemiş kanala klavye ve fareyi göndermez. Elle istenen geçişler (Hızlı Geçiş tuşu, kısayol,
    # uygulama düğmesi, `switch`) gönderir. Çerezi olmayan cihazda bilinemez: gönderilir.
    SEEN_MARK = 0xC0     # çerez: üst 4 bit işaret, alt 4 bit kanal (FOLLOW_MARK 0xA0'dan ayrı)
    # 2.1-rc44 (kullanıcının seçtiği öneri: "daha yeni profil başka bilgisayarda" işareti): kovmate'in
    # bu sürümü kendi kanal baytına SEEN yerine PROFILE_MARK | (ortak profil rev'i mod 16) yazar. Bayt
    # hem "burada kovmate var" hem de o bilgisayardaki common_config.toml'un rev'ini taşır; başka
    # kanaldaki rev buradakinden ileriyse (mod 16 farkı 1..7) ortak ayarlar dağıtılmamış olabilir.
    # Yazma yalnız rev değişince (önce okunur); eski sürümler bu işareti "görülmemiş" sayar.
    PROFILE_MARK = 0xE0
    # v2.2: servis bir tetikleyiciyle fareyi klavyesiz gönderdiyse (klavye uykuda, başka bilgisayarda ya da
    # ayar gereği) hedef kanalın baytına yazılır: varan bilgisayar bunu farenin kendi düğmesi sanıp
    # fazladan monitör çekmesin. Oradaki servis okuyunca kendi işaretine çevirir.
    SENT_MARK = 0xB0     # çerez: üst 4 bit işaret, alt 4 bit kaynak kanal

    @classmethod
    def is_seen_byte(cls, v, ch):
        hi = v & 0xF0
        return hi == cls.PROFILE_MARK or (hi == cls.SEEN_MARK and (v & 0x0F) == ch)

    def own_mark(self, this_ch):
        rev = getattr(self, "profile_rev", None)
        return self.PROFILE_MARK | (rev & 0x0F) if rev is not None else self.SEEN_MARK | int(this_ch)

    def newer_profiles(self, ck, this_ch):
        """Çerezlerde rev'i bu bilgisayardakinden ileri olan kanallar: [(kanal, rev mod 16)]."""
        rev = getattr(self, "profile_rev", None)
        if rev is None or not ck:
            return []
        out = []
        for i, v in enumerate(ck):
            if i + 1 != this_ch and v & 0xF0 == self.PROFILE_MARK and 1 <= ((v & 0x0F) - rev) % 16 <= 7:
                out.append((i + 1, v & 0x0F))
        return out

    def note_sent_mark(self, dev, v, this_ch):
        """v: farenin bu kanaldaki baytı. Başka bilgisayarın servisi mi gönderdi?"""
        if dev.kind in POINTER_KINDS and v & 0xF0 == self.SENT_MARK and (v & 0x0F) != this_ch:
            self._sent_here = True
            return True
        return False

    def mark_sent(self, dev, channel):
        """Fare klavyesiz gönderilmeden önce hedef kanalın baytına SENT_MARK yazar (yalnız gerekirse)."""
        src = self.cfg.get("this_channel") or getattr(self, "this_ch", None)
        if not src or not dev.fi_change_host:
            return
        try:
            ck = self.rx.get_cookies(dev)
            if not ck or len(ck) < channel:
                return
            v = ck[channel - 1]
            if v & 0xF0 == self.FOLLOW_MARK or v == self.SENT_MARK | int(src):
                return          # klavye takibinin kendi işareti var
            self.learn_seen(dev, ck)      # üstüne yazılan "görüldü" işareti yerel kayıtta kalsın
            self.rx.set_cookie(dev, channel, self.SENT_MARK | int(src))
        except (HidppError, OSError) as e:
            LOG.debug(T("çerez yazılamadı: %s"), e)

    def mark_seen(self, dev, this_ch):
        if dev is None or not dev.fi_change_host or not this_ch:
            return False
        try:
            ck = self.rx.get_cookies(dev)
            if not ck or len(ck) < this_ch:
                return False
            self.learn_seen(dev, ck, this_ch)
            self.note_newer(dev, ck, this_ch)
            v = ck[this_ch - 1]
            self.note_sent_mark(dev, v, this_ch)
            if v == self.own_mark(this_ch) or v & 0xF0 == self.FOLLOW_MARK:
                return True      # klavye takibi işareti read_follow_mark'ta silinip yerine yazılır
            return self.rx.set_cookie(dev, this_ch, self.own_mark(this_ch)) is not None
        except (HidppError, OSError) as e:
            LOG.debug(T("çerez yazılamadı: %s"), e)
            return False

    def learn_seen(self, dev, ck, this_ch=None):
        """Çerezlerdeki işaretli kanalları (ve bu bilgisayarın kanalını) yerel kayda ekler."""
        chans = [i + 1 for i, v in enumerate(ck or []) if self.is_seen_byte(v, i + 1)]
        if this_ch:
            chans.append(int(this_ch))
        try:
            remember_seen(dev.name, chans)
        except Exception:      # kayıt yazılamazsa geçişi etkilemesin
            pass

    def target_seen(self, dev, channel):
        """True: o kanalda kovmate görülmüş (cihazda ya da bu bilgisayarın kaydında); False: görülmemiş;
        None: bilinemiyor (çerez yok)."""
        if dev is None or not dev.fi_change_host:
            return None
        try:
            ck = self.rx.get_cookies(dev)
        except (HidppError, OSError):
            return None
        if not ck or len(ck) < channel:
            return None
        if self.is_seen_byte(ck[channel - 1], channel):
            self.learn_seen(dev, ck)
            return True
        return int(channel) in read_seen().get(dev.name, [])   # cihaz kapanınca çerez silinmiş olabilir

    def note_newer(self, dev, ck, this_ch):
        """Başka bilgisayarda daha yeni ortak profil varsa servis günlüğüne bir kez yazar."""
        for ch, tag in self.newer_profiles(ck, this_ch):
            key = (ch, tag)
            if key in self._newer_logged:
                continue
            self._newer_logged.add(key)
            LOG.warning(T("Kanal %d'deki bilgisayarda ortak yapılandırma (common_config.toml) buradakinden daha yeni "
                          "görünüyor: oradan Dosyalar ve Aktarma → Kaydet ve dağıt yapılmamış olabilir (%s hafızası)"), ch, dev.name)

    def blocked_target(self, channel, roles=("keyboard", "mouse")):
        """Otomatik geçiş kanal channel'a cihaz götürmemeli mi? (safe_targets; uyarı 30 sn'de bir)"""
        if not self.cfg.get("safe_targets", True):
            return False
        unseen = [d.name for d in (self.resolve(r) for r in roles) if self.target_seen(d, channel) is False]
        if not unseen:
            return False
        warned = self.__dict__.setdefault("_unseen_warned", {})
        if time.monotonic() - warned.get(channel, -1e9) > 30:
            LOG.warning(T("Kanal %d bilgisayarında kovmate henüz görülmedi; klavye ve fare oraya "
                          "gönderilmedi (%s). O bilgisayarda kovmate çalışırken cihazları bir kez "
                          "kendi tuşuyla oraya götürün."), channel, ", ".join(unseen))
            warned[channel] = time.monotonic()
        return True

    def switch(self, channel, roles=("keyboard", "mouse"), auto=False):
        sent, kb_sent = [], False
        # klavyeyi önce gönder, fareyi en son
        order = [r for r in ("keyboard", "mouse") if r in roles]
        if auto and self.blocked_target(channel, order):
            return []
        for role in order:
            d = self.resolve(role)
            self._follow_later.pop(role, None)
            if d is None:
                if self.follow_later(role, channel):
                    continue
                LOG.info(T("  %s bu bilgisayarda bulunamadı, atlandı (%s)"),
                         {"keyboard": T("klavye"), "mouse": T("fare")}.get(role, role), self.why_missing())
                continue
            if not d.fi_change_host:
                LOG.warning(T("  %s (%s) CHANGE_HOST desteklemiyor"), role, d.name)
                continue
            if d.nb_hosts and channel > d.nb_hosts:
                LOG.warning(T("  %s yalnızca %d kanal destekliyor"), d.name, d.nb_hosts)
                continue
            try:
                if role == "mouse" and not kb_sent and d.name not in self._ms_owned:
                    self.mark_sent(d, channel)
                self.rx.set_host(d, channel)
                if not is_direct_slot(d.slot):
                    self._sent_wait[d.slot] = {"dev": d, "role": role, "ch": channel, "tries": 0,
                                               "at": time.monotonic() + self.SENT_CHECK_S}
                sent.append(d.name)
                kb_sent = kb_sent or role == "keyboard"
                self._home[role] = False      # geri gelirse başka bilgisayardan geliyor demektir
                if not self._service:
                    note_sent(role, "sent", channel)
                if role == "keyboard":
                    # klavyeyi biz gönderdik: gelecek "bağlantı koptu" bildirimi klavye
                    # takibini tetiklemesin
                    self._kb_sent_at = time.monotonic()
                else:
                    self._ms_sent_at = time.monotonic()
                # cihaz artık başka hosta gidiyor; önbellekten düşür
                self.devices.pop(d.slot, None)
            except OSError as e:
                LOG.error(T("  %s gönderilemedi: %s"), d.name, e)
        if sent:
            LOG.info(T("-> kanal %d: %s"), channel, ", ".join(sent))
        return sent

    # Kanal değiştirme komutunun yanıtı yoktur. Yeni bağlanmış klavye komutu kaçırabiliyor (kullanıcının
    # günlüğü 2026-12-24 18:57:42, 19:07:12: bağlandıktan 1-2 sn sonra gönderildi, yerinde kaldı).
    SENT_CHECK_S = 0.5
    SENT_TRIES = 4

    def sent_step(self):
        """Gönderilen cihaz gerçekten ayrıldı mı? Hâlâ buradaysa komut yinelenir. Döner: vazgeçilen slotlar."""
        stuck = []
        for slot, w in list(self._sent_wait.items()):
            if time.monotonic() < w["at"]:
                continue
            try:
                d = self.rx.probe(slot)
                if d is None or not d.complete:
                    here = getattr(self.rx, "last_probe", {}).get(slot) not in ("empty", "offline")
                else:
                    here = True
                if not here:
                    del self._sent_wait[slot]
                    continue
                w["tries"] += 1
                w["at"] = time.monotonic() + self.SENT_CHECK_S * (1 + w["tries"])
                if w["tries"] >= self.SENT_TRIES:
                    del self._sent_wait[slot]
                    LOG.warning(T("%s kanal %d'ye gönderilemedi; bu bilgisayarda kaldı"), w["dev"].name, w["ch"])
                    stuck.append(slot)
                    continue
                if d is None or not d.complete or d.cur_host + 1 == w["ch"]:
                    continue              # meşgul ya da geçiş sürüyor: yeniden bakılır
                LOG.info(T("%s kanal %d'ye geçmedi; yeniden gönderiliyor"), d.name, w["ch"])
                self.rx.set_host(d, w["ch"])
                if w["role"] == "keyboard":
                    self._kb_sent_at = time.monotonic()
                else:
                    self._ms_sent_at = time.monotonic()
            except (HidppError, OSError):
                self._sent_wait.pop(slot, None)
        return stuck

    def confirm_sent(self):
        """Komut satırından geçişte: cihazlar ayrılana kadar (en çok birkaç saniye) izlenir."""
        while self._sent_wait:
            time.sleep(max(0.0, min(w["at"] for w in self._sent_wait.values()) - time.monotonic()) + 0.01)
            self.sent_step()

    # --- fare takibi (follow_mouse, 2.1-rc20) ---
    # Farenin kanal düğmesi HID++ ile yakalanamıyor (ilk nesil MX Master'ın tuş listesinde yok;
    # kullanıcının tanısı 2026-12-15). Ağ olmadan monitör zinciri: fare B'ye varınca B'nin servisi
    # (klavye B'de değilse) A'yı gösteren bir monitörü (önce varsayılan) kendine çeker; A'nın servisi
    # fare ayrıldıktan sonra bir süre monitörlere bakar, kendisini gösteren bir monitör B'ye geçtiyse
    # klavyeyi B'ye gönderir. Fare uyuyup ayrıldıysa monitörler değişmez, bir şey olmaz.
    MOUSE_WATCH_S = 8.0     # A: fare ayrıldıktan sonra monitörlere bakma süresi
    MOUSE_ARRIVE_S = 2.5    # B: fare geldikten sonra klavyenin de gelip gelmediğini bekleme süresi
    MOUSE_RETURN_HOLD_S = 30.0   # fare tek başına gelince cihaz götüren bölgelerin bekleme süresi (2.1-rc22)
    # döngünün beklemesi (imleç ve kısayol okuma aralığı): en yakın bölgeye en hızlı el hareketiyle varma süresi, poll_ms ile LOOK_MAX_S arasında
    LOOK_MAX_S = 0.1
    POINTER_MAX_SPEED = 8000.0   # piksel/sn

    def monitor_channels(self):
        """{monitör adı: gösterdiği kanal} (bu bilgisayarda görünen, girişi okunabilen ve tanımlı
        bir kanala karşılık gelen monitörler)."""
        dm = self.displays
        if not dm:
            return {}
        dm.mons = None                     # taze oku
        dm._refresh()
        out = {}
        for name, d in dm.defs.items():
            mon = dm._find(name)
            if mon is None:
                continue
            try:
                cur = mon.get_input()
            except (kovmate_monitor.DDCError, OSError):
                continue
            ch = next((c for c, v in d["inputs"].items() if kovmate_monitor.same_input(cur, v)), None)
            if ch is not None:
                out[name] = ch
        return out

    def mouse_left_check(self, this_ch, before):
        """A tarafı: fare ayrıldı, klavye burada. before: fare ayrılırken monitörlerin kanalları.
        Görünen bir monitör o andan beri başka bir bilgisayara geçtiyse (farenin vardığı
        bilgisayar onu çekti; üç bilgisayarda C'yi gösteren monitör de olabilir) ya da hiçbir monitör bu bilgisayarı göstermiyorsa klavyeyi oraya
        gönderir. Döner: gönderilen kanal ya da None."""
        if not self.displays or this_ch is None:
            return None
        asleep = self.resolve("keyboard") is None
        if asleep and self._home.get("keyboard") is not True:
            return None
        now = self.monitor_channels()
        # üç+ bilgisayarda B, C'yi gösteren monitörü çekmiş olabilir: herhangi bir değişim sayılır
        moved = [c for n, c in now.items() if n in before and before[n] != c and c != this_ch]
        ch = moved[0] if moved else None
        if ch is None and now and this_ch not in now.values():
            ch = self.displays.none_here_target(this_ch)
        if ch is None or ch not in self.active or ch == this_ch:
            return None
        devs = (getattr(self, "quick_cfg", None) or {}).get(ch, {}).get("devices")
        if devs is not None and "keyboard" not in devs:
            return None                   # [quick_switch.N] klavyeyi götürmüyor: fare tuşu da götürmez
        if asleep:                        # v2.2: klavye uyuyor, uyanınca farenin arkasından gider
            return ch if self.follow_later("keyboard", ch) else None
        LOG.info(T("Fare ayrıldı, monitör kanal %d'ye geçti; klavye de gönderiliyor"), ch)
        if not self.switch(ch, roles=("keyboard",), auto=True):
            return None
        return ch

    def mouse_arrived_check(self, this_ch):
        """B tarafı: fare geldi, klavye gelmedi. Fare kendi kanal düğmesiyle geldiyse bu,
        klavyede bu bilgisayarın Hızlı Geçiş tuşuna basmakla aynı sayılır (2.1-rc48, kullanıcı:
        "Mouse'un altinda bulunan kanal gecis dugmesi ile gecildiginde monitorler hatali gecis
        yapiyor ... Klavye Hızlı Geçiş tuşlarında bir sikinti olmuyor"): [quick_switch.<bu kanal>]
        monitör ya da hazır ayar yazıyorsa onlar buraya alınır. Yazmıyorsa (ya da hepsi zaten
        buradaysa) bu bilgisayara girişi olan ve başka bilgisayarı gösteren bir monitör (önce
        birincil monitörü) çekilir. Önceki bilgisayar monitör değişimini görüp klavyeyi gönderir.
        Döner: çekilen monitörler ya da None."""
        dm = self.displays
        if not dm or this_ch is None or self.resolve("keyboard") is not None:
            return None
        cur = self.monitor_channels()
        ecfg = (getattr(self, "quick_cfg", None) or {}).get(this_ch, {})
        if ecfg.get("displays") or ecfg.get("layout"):
            mp = dm.mapping(this_ch, ecfg.get("displays"), ecfg.get("layout"))
            todo = [n for n, c in mp.items() if n in cur and cur[n] != c]
            if todo:
                LOG.info(T("Fare bu bilgisayara klavyesiz bağlandı; Hızlı Geçiş %d tuşundaki monitörler alınıyor: %s"),
                         this_ch, ", ".join(todo))
                self.apply_displays(this_ch, ecfg.get("displays"), ecfg.get("layout"))
                return todo
        first = dm.default_for(this_ch, primary=primary_of(self.cfg, this_ch))
        names = ([first] if first else []) + [n for n, d in dm.defs.items() if this_ch in d["inputs"] and n != first]
        pick = next((n for n in names if n in cur and cur[n] != this_ch), None)
        if pick is None:
            return None
        LOG.info(T("Fare bu bilgisayara klavyesiz bağlandı; monitör buraya alınıyor: %s"), pick)
        self.apply_displays(this_ch, [pick])
        return [pick]

    # --- klavye takibi (follow_keyboard) ---
    FOLLOW_MARK = 0xA0   # çerez: üst 4 bit işaret, alt 4 bit kaynak kanal

    def detected_channel(self):
        """Bu PC'ye bağlı bir cihazın bildirdiği kanal (cihaz şu an buradaysa)."""
        for d in self.devices.values():
            if d.fi_change_host and d.nb_hosts:
                return d.cur_host + 1
        return None

    def follow_guess(self, follow_target, this_ch):
        if follow_target and int(follow_target) != this_ch and int(follow_target) in self.active:
            return int(follow_target)
        return next((c for c in self.active if c != this_ch), None)

    def follow_mouse(self, guess, this_ch):
        """Fareyi tahmini hedefe gönderir; önce farenin hafızasına kaynağı yazar."""
        ms = self.resolve("mouse")
        if self.blocked_target(guess, ("mouse",)):
            return                    # işaret yazılmadan önce bakılır: yazılınca görülmüş sayılmaz
        marked = False
        if ms and ms.fi_change_host and this_ch:
            try:
                marked = self.rx.set_cookie(ms, guess, self.FOLLOW_MARK | int(this_ch)) is not None
            except HidppError as e:
                LOG.debug(T("çerez yazılamadı: %s"), e)
        if not marked:
            LOG.debug(T("fare çerezleri desteklenmiyor/yazılamadı; yönlendirme olmadan gönderiliyor"))
        self.switch(guess, roles=("mouse",))

    def read_follow_mark(self, dev, this_ch):
        """Fare bu PC'ye klavye takibiyle mi geldi? Geldiyse kaynak kanalı döndürür
        ve işareti siler."""
        if not dev.fi_change_host or not this_ch:
            return None
        try:
            ck = self.rx.get_cookies(dev)
        except HidppError:
            return None
        if not ck or len(ck) < this_ch:
            return None
        v = ck[this_ch - 1]
        sent = self.note_sent_mark(dev, v, this_ch)
        if v & 0xF0 != self.FOLLOW_MARK and not sent:
            return None
        try:
            self.rx.set_cookie(dev, this_ch, self.own_mark(this_ch))   # burada kovmate var
        except HidppError:
            pass
        if sent:
            return None
        src = v & 0x0F
        return src if 1 <= src <= 3 and src != this_ch else None

    def keyboard_here(self):
        """Klavye şu an bu alıcıya bağlı mı? (önbellek yerine taze tarama)"""
        for s, d in list(self.devices.items()):
            if d.kind == 0:
                self.devices.pop(s, None)
        self.scan([s for s in self.rx.slots() if s not in self.devices])
        return any(d.kind == 0 for d in self.devices.values())

    # --- durdurma isteği ---
    def wait_event(self, seconds):
        """Alıcıdan olay (Hızlı Geçiş tuşu, bağlanan cihaz) gelene kadar, en çok seconds sn bekler; olay kuyrukta kalır."""
        q = self.events
        with q.not_empty:
            if not q.queue:
                q.not_empty.wait(seconds)

    def _stop_requested(self):
        if self.stop_file and os.path.exists(self.stop_file):
            try:
                with open(self.stop_file) as f:
                    why = f.read(40).strip()
            except OSError:
                why = ""
            try:
                os.remove(self.stop_file)
            except OSError:
                pass
            LOG.info(T("Durdurma isteği alındı; servis kapanıyor") + " (%s)", stop_reason(why))
            return True
        return False

    def _wait_or_stop(self, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if self._stop_requested():
                return True
            time.sleep(0.2)
        return False

    # --- ana döngü ---
    def run(self):
        cfg = self.cfg
        LOG.info(T("kovmate v%s"), __version__)
        backend = wait_backend(cfg.get("backend", "auto"), self._wait_or_stop)
        if backend is None:
            return
        LOG.info(T("İmleç arka ucu: %s"), backend.name)
        if self.start_clip is not None:
            self.clip = self.start_clip()   # GNOME eklentisi beklendikten sonra: pano da onun üzerinden
        this_ch = cfg.get("this_channel")
        follow = bool(cfg.get("follow_keyboard"))
        follow_target = cfg.get("follow_keyboard_target")
        es_on = str(cfg.get("quick_switch_mode", "control")).lower() == "control"
        es_devices = tuple(cfg.get("quick_switch_devices", ["keyboard", "mouse"]))
        if es_on:
            LOG.info(T("Hızlı Geçiş modu: control (tuşlar yakalanır, klavye + fare birlikte geçer)"))
            if follow:
                LOG.info(T("Tuşlar yakalanamazsa follow_keyboard yedek olarak çalışır"))
        need_notif = follow or es_on or bool(cfg.get("follow_mouse", True)) or bool(mouse_button_cid(cfg))
        es_guard = 0.0   # Hızlı Geçiş geçişinden hemen sonra klavye takibi devreye girmesin

        LOG.info(T("Etkin kanallar: %s"), ", ".join(map(str, self.active)))
        if follow and follow_target and int(follow_target) not in self.active:
            LOG.warning(T("follow_keyboard_target = %s kapalı bir kanal; etkin kanallardan "
                        "biri kullanılacak"), follow_target)

        hotkeys = []
        for h in parse_hotkeys(cfg.get("hotkeys", []), cfg):
            has_displays = bool(h.displays or h.layout)
            if h.target is not None and h.target not in self.active:
                LOG.info(T("Kısayol %s: kanal %d kapalı (channels), atlandı"), h.keys, h.target)
            elif h.target == this_ch and not has_displays:
                LOG.debug(T("Kısayol %s bu bilgisayarın kendi kanalı (%d), atlandı"),
                          h.keys, h.target)
            else:
                hotkeys.append(h)   # kendi kanalına giden kısayol yalnız ekranları geçirir
        clip_hks = []
        if self.clip is not None and self.clip.s["send"] == "key":
            clip_hks = [h for h in clipboard_hotkeys(cfg)
                        if (h.clip == "send" and self.clip.sends) or (h.clip == "paste" and self.clip.receives)]
            hotkeys += clip_hks
        backend.register_hotkeys(hotkeys)
        if self.clip is not None:
            self.clip.hotkeys_registered({h.keys: getattr(h, "registered", None) for h in clip_hks})

        quiet = False
        while not self.open_receiver(quiet=quiet, allow_empty=True):
            quiet = True
            if self._wait_or_stop(5):
                return
        # v2.2: bildirimler taramadan önce açılır; tarama sürerken bağlanan cihaz da duyulsun
        notif_ok = not need_notif or self.rx.enable_connection_notifications()
        self.scan()
        if es_on:
            kb = next((d for d in self.devices.values() if d.kind == 0), None)
            if kb:
                self.quick_switch_attach(kb)
        # 2.1-rc30: kanal düğmeli fareler için Servis yönetsin modunda da fare bağlanınca bakılır
        mb_on = bool(mouse_button_cid(cfg)) or es_on
        # yalnız kanal düğmeleri için taranmış fareye bakılır (resolve yeniden sorgular, geç yanıtta önbelleği değiştirir)
        mb_dev = (lambda: self.resolve("mouse")) if mouse_button_cid(cfg) else \
            (lambda: next((d for d in self.devices.values() if d.kind in POINTER_KINDS), None))
        if mb_on:
            self.mouse_button_attach(mb_dev())
        det = self.detected_channel()
        if det and this_ch and det != this_ch:
            LOG.warning(T("Yapılandırmada this_channel = %s, ama cihazlar bu bilgisayara kanal %d "
                        "üzerinden bağlı. Yapılandırmayı düzeltin!"), this_ch, det)
        elif det and not this_ch:
            this_ch = det
            LOG.info(T("this_channel yapılandırmada yok; cihazlardan algılandı: %d"), det)
        if this_ch and this_ch not in self.active:
            LOG.warning(T("Bu bilgisayarın kanalı (%d) channels listesinde yok!"), this_ch)
        self.this_ch = this_ch
        for d in list(self.devices.values()):
            self.mark_seen(d, this_ch)      # "burada kovmate var" (2.1-rc22)
        self._service = True
        self.load_home()
        self.note_home()

        def prepare(slots=None):
            """Alıcı yeniden bağlanınca (v2.2): bildirimler, tarama, tuşlar, işaret; hep aynı sırayla."""
            ok = not need_notif or self.rx.enable_connection_notifications()
            self.scan(slots)
            if es_on and not self._es:
                kb = next((d for d in self.devices.values() if d.kind == 0), None)
                if kb:
                    self.quick_switch_attach(kb, quiet=True)
            if mb_on and not self._mb and not self._mch:
                self.mouse_button_attach(mb_dev(), quiet=True)
            for d in list(self.devices.values()):
                if not (follow and d.kind in POINTER_KINDS):
                    self.mark_seen(d, this_ch)
            self.note_home()
            return ok

        monitors, zones, engine, mon_t, primary = None, [], None, 0.0, 0
        self.desk_away, away, look_at = set(), None, None   # başka bilgisayarı gösteren monitörler; yeniden bakma zamanı
        # masaüstünün köşesi/kenarı eksik monitörle hesaplanmışsa imleç oraya girince monitörlere yeniden sorulur
        doubt, in_doubt, probe = [], True, False
        relay = None   # klavye takibi yönlendirmesi: {"src": kanal, "deadline": zaman}
        follow_ms = bool(cfg.get("follow_mouse", True))
        ms_watch = None    # fare takibi (A): {"until": zaman, "next": zaman}
        ms_arrive = None   # fare takibi (B): bakılacak zaman
        kb_seen_at = -1e9  # klavye en son ne zaman bu bilgisayara bağlandı
        power_ok, power_at = False, {}   # fare güç anahtarıyla mı açıldı (WirelessDeviceStatus, v2.2)
        zone_hold = 0.0    # fare kendi düğmesiyle (klavyesiz) dönünce cihaz götüren bölgeler bekler
        paused, next_pause = False, 0.0
        next_refresh = time.monotonic() + self.refresh_interval   # geç yanıt verenleri yeniden dene
        links_every = 3.0 if IS_WINDOWS else 2.0   # yeni alıcı / Bluetooth cihazı taraması
        next_links = time.monotonic() + links_every
        poll = max(5, int(cfg["poll_ms"])) / 1000.0
        next_setup, setup_wait = 0.0, 1.0           # yanıt vermeyen cihazın tuşlarını yeniden yakalama
        kb_slot = None
        warned = False
        pointer_lost = False
        block_when_locked = not bool(cfg.get("switch_when_locked", True))
        was_locked = False

        while True:
            now, pause = time.monotonic(), poll

            # 'kovmate stop' isteği: düzgün çık (tuşlar serbest bırakılır)
            if self._stop_requested():
                return

            # alıcı çıkarıldıysa yeniden bağlan
            if self._lost.is_set():
                LOG.warning(T("Alıcı bağlantısı koptu, yeniden deneniyor..."))
                try:
                    self.rx.close()
                except Exception:
                    pass
                while not self.open_receiver(quiet=True, allow_empty=True):
                    if self._wait_or_stop(3):
                        return
                self._es = self._mb = self._mch = None
                self._setup_todo.clear()
                self._late.clear()
                self._sent_wait.clear()
                ms_watch = ms_arrive = None
                notif_ok = prepare()

            # duraklatma (2.1-rc22): servis açık kalır, otomatik geçiş yapılmaz, tuşlar serbest
            if now >= next_pause:
                next_pause = now + 1.0
                p = read_pause()
                if p and not paused:
                    paused = True
                    LOG.info(T("Otomatik geçişler duraklatıldı%s"), T(" (saat %s'e kadar)") % time.strftime(
                        "%H:%M", time.localtime(p["until"])) if p["until"] else "")
                    self.quick_switch_release()
                    self.mouse_button_release()
                elif not p and paused:
                    paused = False
                    LOG.info(T("Otomatik geçişler devam ediyor"))
                    ms_watch = ms_arrive = relay = None
                    if engine:
                        engine.reset()
                    self.devices.clear()
                    self.scan()
                    if es_on:
                        kb = next((d for d in self.devices.values() if d.kind == 0), None)
                        if kb:
                            self.quick_switch_attach(kb, quiet=True)
                    if mb_on:
                        self.mouse_button_attach(mb_dev(), quiet=True)
            if paused:
                try:
                    while True:
                        self.events.get_nowait()
                except queue.Empty:
                    pass
                time.sleep(0.25)
                continue

            # yeni takılan alıcı, Bluetooth'tan bağlanan/ayrılan cihazlar
            if now >= next_links:
                next_links = now + links_every
                try:
                    added = self.rx.refresh()
                except Exception as e:
                    LOG.debug(T("Bağlantı taraması: %s"), e)
                    added = []
                for a in added:
                    if a == "receiver":
                        notif_ok = prepare(self.rx.receiver_slots())
                    else:
                        self.events.put(("conn", a, True))
                        note_desk()

                if not notif_ok and getattr(self.rx, "recv", True):
                    notif_ok = self.rx.enable_connection_notifications()    # yeni takılan alıcı meşguldü

            # tuşları yakalanırken yanıt vermeyen cihazlar (v2.2): 1, 2, 4, 8 … sn arayla
            if self._setup_todo and now >= next_setup:
                if not next_setup:
                    next_setup = now + setup_wait
                else:
                    todo, self._setup_todo = self._setup_todo, {}
                    for sl, left in todo.items():
                        d = self.devices.get(sl)
                        if d is None or left <= 0:
                            continue               # gitti: geri gelince yeniden yakalanır
                        if d.kind == 0 and es_on:
                            self.quick_switch_attach(d, quiet=True)
                        elif d.kind in POINTER_KINDS and mb_on:
                            self.mouse_button_attach(d, quiet=True)
                        if sl in self._setup_todo:
                            self._setup_todo[sl] = left - 1
                    setup_wait = min(setup_wait * 2, 30.0)
                    next_setup = time.monotonic() + setup_wait
            elif not self._setup_todo:
                next_setup, setup_wait = 0.0, 1.0

            # monitör yerleşimi her 2 sn'de bir kontrol edilir
            if now - mon_t > 2.0 or probe:
                mon_t, asked, probe = now, probe, False
                try:
                    m = backend.monitors()
                    p = backend.primary_index(m) if m else 0
                except Exception as e:
                    m, p = monitors, primary
                    if not warned:
                        LOG.warning(T("Monitör bilgisi alınamadı: %s"), e)
                        warned = True
                moved_away = None
                if self.displays and (m != monitors or len(m or []) < 2):
                    self.displays.recent = {}       # girişler zaten yeniden okunur: eski geçiş sonradan sayılmasın
                if m and m != monitors:
                    look_at, asked = now + 3.0, False   # yerleşim değişirken monitör yanlış giriş bildirebilir
                if m and m == monitors and self.displays and len(m) > 1:
                    # masaüstü alanı: servisin geçirdiği monitör hemen bilinir; diğer bilgisayarın geçirdiğine
                    # klavye ya da fare gelince bakılır (monitöre sürekli sorulmaz)
                    applied, self.displays.recent = dict(self.displays.recent), {}
                    if applied:
                        moved_away = {n for n in self.desk_away if n not in applied} | \
                            {n for n, c in applied.items() if c != this_ch}
                    if look_at is not None and now >= look_at:
                        look_at = None
                        self.desk_area(m, fresh=False)
                        moved_away = set(self.desk_away)
                if m and (m != monitors or p != primary or (moved_away is not None and moved_away != away)):
                    if monitors and len(m) != len(monitors):
                        LOG.info(T("Ekran sayısı değişti: %d -> %d; bölgeler yeniden hesaplanıyor"),
                                 len(monitors), len(m))
                    names, area = self.desk_area(m, moved_away, fresh=m != monitors)
                    monitors, primary, away = m, p, set(self.desk_away)
                    zones = sorted(build_zones_safe(cfg["zones"], monitors, cfg, primary, names, area),
                                   key=self.zone_rank(names))
                    for z in zones:
                        if z.target is not None and z.target not in self.active \
                                and z.target != this_ch:
                            LOG.info(T("  bölge '%s': kanal %d kapalı (channels), atlandı"),
                                     z.name, z.target)
                    # kendi kanalına giden bölge yalnız ekranları geçirir; ekran yoksa atlanır
                    zones = [z for z in zones
                             if z.target is None
                             or (z.target == this_ch and z.has_displays())
                             or (z.target != this_ch and z.target in self.active)]
                    for z in zones:
                        z.passive = not z.moves_devices(this_ch)
                    # Düzen değiştiğinde (monitör takıldı/çıkarıldı) işletim sistemi imleci
                    # başka yere taşıyabilir; kenara düşerse istemeden geçiş olmasın diye
                    # imleç önce bölgelerden çıkmalı.
                    engine = ZoneEngine(zones, int(cfg["cooldown_ms"]))
                    engine.armed = asked            # imleç köşeye kendisi girdi: çıkıp girmesi beklenmez
                    doubt = [z for z in build_zones_safe(cfg["zones"], monitors, cfg, primary, names)
                             if z.place == "desktop"] + [z for z in zones if z.place == "desktop"] if area else []
                    in_doubt = in_doubt or not asked
                    LOG.info(T("Monitörler: %s  (birincil: %d)"), monitors, primary)
                    if away:
                        LOG.info(T("  başka bilgisayarı gösteren monitörler: %s"), ", ".join(sorted(away)))
                    for z in zones:
                        LOG.info(T("  bölge %r"), z)
                        if not z.on_screen(monitors):
                            LOG.warning(T("  '%s' hiçbir ekranın üzerinde değil, tetiklenemez (ekran "
                                          "düzeni değişmiş olabilir; Windows'ta \"Çoğalt\" modunda "
                                          "monitörler tek ekran sayılır)"), z.name)
                        if z.inner and z.moves_devices(this_ch):
                            LOG.warning(T("  '%s' iki monitörün birleştiği yerde; imleç orada "
                                        "durmadan diğer monitöre geçer. monitor = \"rightmost\"/"
                                        "\"leftmost\" veya \"desktop\" kullanın."), z.name)

            # alıcı olayları (klavyeyi takip)
            try:
                while True:
                    ev = self.events.get_nowait()
                    if ev[0] == "mbutton":
                        nxt = self.next_channel(this_ch)
                        if nxt is None:
                            continue
                        LOG.info(T("Fare geçiş düğmesi -> kanal %d"), nxt)
                        ev = ("quick", nxt)
                    if ev[0] == "quick":
                        ch = ev[1]
                        ecfg = self.quick_cfg.get(ch, {})
                        if ch == this_ch:
                            # zaten bu bilgisayardayken tekrar basıldı: yalnız ekranlar
                            if ecfg.get("repeat_skip"):
                                LOG.info(T("Hızlı Geçiş %d (bu bilgisayar): seçiminiz gereği bir şey yapılmadı"), ch)
                            elif ecfg.get("repeat_displays") or ecfg.get("repeat_layout"):
                                LOG.info(T("Hızlı Geçiş %d (bu bilgisayar): ekranlar"), ch)
                                self.apply_displays(ch, ecfg.get("repeat_displays"),
                                                    ecfg.get("repeat_layout"))
                            elif self.displays:
                                # kural 5a ikinci aşama (kullanıcı, 2026-12-14): bu bilgisayarı
                                # göstermeyen, bu bilgisayara bağlı monitörler de buraya gelir
                                names = [n for n, d in self.displays.defs.items() if ch in d["inputs"]]
                                LOG.info(T("Hızlı Geçiş %d (bu bilgisayar): monitörler buraya"), ch)
                                self.apply_displays(ch, names)
                            else:
                                LOG.debug(T("Hızlı Geçiş %d: zaten bu bilgisayar"), ch)
                            continue
                        if ch not in self.active:
                            LOG.info(T("Hızlı Geçiş %d: kanal %d kapalı (channels), yok sayıldı"),
                                     ch, ch)
                            continue
                        LOG.info(T("Hızlı Geçiş %d basıldı -> kanal %d"), ch, ch)
                        es_guard = time.monotonic() + 2.0
                        # Klavye diğer bilgisayara yönlendirilmemiş (doğal) hâlde varsın;
                        # oradaki servis tuşları yeniden yakalar. Servis yoksa tuşlar
                        # orada normal çalışmaya devam eder.
                        self.quick_first_stage(ch, es_devices)
                        if engine:
                            engine.disarm(time.monotonic())
                        # v2.2: geçiş sürerken yeniden basılmışsa (klavye geç yanıt verince olur) o
                        # basış yeni bir geçiş değildir; cihazlar gitti
                        rest = []
                        try:
                            while True:
                                rest.append(self.events.get_nowait())
                        except queue.Empty:
                            pass
                        for e in rest:
                            if e[0] not in ("quick", "mbutton"):
                                self.events.put(e)
                        continue
                    if ev[0] == "power":
                        d = self.devices.get(ev[1])
                        if d is not None and d.kind in POINTER_KINDS and power_ok:
                            LOG.debug(T("Fare güç anahtarıyla açıldı"))
                            zone_hold, ms_arrive = 0.0, None
                        elif d is None and self._home.get("mouse") is None:
                            power_at[ev[1]] = time.monotonic()     # bağlantı bildiriminden önce geldi
                        continue
                    _, slot, linked = ev
                    if linked:
                        LOG.debug(T("slot %d bağlandı"), slot)
                        look_at = time.monotonic() + 1.5     # diğer bilgisayar monitör de geçirmiş olabilir
                        again = slot in self.devices      # alıcı bağlantıyı yinelerse varış yeniden sayılmaz
                        self._sent_here = False
                        # Bluetooth cihazı bağlanır bağlanmaz yanıt vermeyebilir: birkaç kez dene
                        self.scan([slot], tries=3 if is_direct_slot(slot) else 2)
                        d = self.devices.get(slot)
                        self._late.discard(slot)
                        if d is None:
                            self._late.add(slot)      # aşağıda birazdan yeniden sorulur
                            next_refresh = min(next_refresh, time.monotonic() + 1.0)
                        was_here = self.mouse_was_here()
                        if d is not None and es_on and d.kind == 0:
                            self.quick_switch_attach(d)
                        if d is not None and not (follow and d.kind in POINTER_KINDS):
                            self.mark_seen(d, this_ch)   # takip işaretini read_follow_mark okur
                        if d is not None and d.kind == 0:
                            kb_seen_at = time.monotonic()
                            ms_arrive = None          # klavye de geldi: tetikleyiciyle geçiş
                            zone_hold = 0.0
                            self._home["keyboard"] = True
                            self.follow_arrived("keyboard")
                        elif d is not None and d.kind in POINTER_KINDS:
                            t = time.monotonic()
                            if follow:
                                src = self.read_follow_mark(d, this_ch)
                            # v2.2: yalnız kapatılıp açılan, uyanan ya da alıcısı çıkarılıp takılan fare
                            # "başka bilgisayardan döndü" sayılmaz: bölge beklemez, monitör çekilmez
                            power_ok = self._home.get("mouse") is None
                            if t - power_at.pop(slot, -1e9) < 5.0 and power_ok:
                                was_here = True
                            self._home["mouse"] = True
                            if not was_here and self._home.get("keyboard") is False:
                                self._home.pop("keyboard")     # klavye de gönderilmiş, uyuyor olabilir
                            self.follow_arrived("mouse")
                            if was_here:
                                LOG.debug(T("Fare yeniden bağlandı (bu bilgisayardaydı)"))
                            if mb_on:
                                self.mouse_button_attach(d, quiet=True)
                            sent = self.mouse_was_sent(d)
                            if t - kb_seen_at >= 2.0 and not was_here and not sent:
                                # fare tek başına geldi (kendi düğmesi ya da uyanma): imleç kenardaysa
                                # hemen geri gönderilmesin (kullanıcı geri dönmek için basmış olabilir)
                                zone_hold = t + self.MOUSE_RETURN_HOLD_S
                            if follow_ms and not again:
                                ms_watch = None       # fare geri geldi (uyku sonrası da olabilir)
                                t = time.monotonic()
                                # klavye fareden hemen önce geldiyse tetikleyiciyle geçiş
                                ms_arrive = None if was_here or sent or t - kb_seen_at < 2.0 \
                                    else t + self.MOUSE_ARRIVE_S
                        if d is None or not follow:
                            continue
                        if d.kind == 0 and relay:
                            LOG.info(T("Klavye de geldi; fare doğru bilgisayarda"))
                            relay = None
                        elif d.kind in POINTER_KINDS:
                            if src:
                                LOG.debug(T("Fare kanal %d'den klavye takibiyle geldi"), src)
                                # Klavye fareden önce yola çıktığı için genellikle zaten
                                # yerine varmıştır: hemen bak, yoksa kısa bir süre daha bekle.
                                if self.keyboard_here():
                                    LOG.info(T("Klavye burada; fare doğru bilgisayarda"))
                                else:
                                    relay = {"src": src, "deadline": time.monotonic() + 0.25}
                        continue
                    LOG.debug(T("slot %d bağlantısı koptu"), slot)
                    self._sent_wait.pop(slot, None)
                    self._late.discard(slot)
                    left = self.devices.get(slot)
                    if left is not None and left.kind == 0:
                        self.note_left("keyboard", es_on and self._es_capable.get(left.name))
                    elif left is not None and left.kind in POINTER_KINDS:
                        self.note_left("mouse", self.mouse_captured())
                    if self._es and self._es["slot"] == slot:
                        self._es = None   # klavye gitti; geri gelince yeniden yakalanır
                    if self._mb and self._mb["slot"] == slot:
                        self._mb = None   # fare gitti; geri gelince yeniden yakalanır
                    if self._mch and self._mch["slot"] == slot:
                        self._mch = None
                    kb = self.devices.get(slot)
                    if kb is not None and kb.kind == 0:
                        kb_slot = slot
                    if kb is not None and kb.kind in POINTER_KINDS and follow_ms and \
                            now - self._ms_sent_at > 2.0 and now >= es_guard:
                        # fare biz göndermeden ayrıldı: kendi düğmesi ya da uyku
                        try:
                            before = self.monitor_channels()
                        except Exception:
                            before = {}
                        ms_watch = {"until": now + self.MOUSE_WATCH_S, "next": now + 1.0, "before": before}
                        ms_arrive = None
                    self.devices.pop(slot, None)
                    # Tuşlar yakalanıyorsa klavye ancak uyku/kapanma ile ayrılır: fare kalsın.
                    captured = es_on and self._es_capable.get(kb.name if kb else None)
                    self_sent = now - self._kb_sent_at < 2.0
                    if follow and slot == kb_slot and not captured and now >= es_guard and \
                            not self_sent:
                        guess = self.follow_guess(follow_target, this_ch)
                        if guess:
                            LOG.info(T("Klavye ayrıldı; fare -> kanal %d"), guess)
                            self.follow_mouse(guess, this_ch)
                            if engine:
                                engine.disarm(now)
            except queue.Empty:
                pass

            # bağlı ama sorgulara geç yanıt vermiş cihazları arada yeniden dene: önbellekte
            # olmazlarsa geçişte "bulunamadı" sayılırlar (ör. fare hareket ederken)
            if time.monotonic() >= next_refresh:
                next_refresh = time.monotonic() + self.refresh_interval
                lp = getattr(self.rx, "last_probe", {})
                # v2.2: klavye ya da fare burada görünmüyorsa çevrimdışılara da bakılır: bağlantı bildirimi
                # kaçırılmış olabilir. Alıcı bağlı olmayan cihaz için hemen yanıt verir, cihaza gidilmez.
                missing = time.monotonic() - max(self._kb_sent_at, self._ms_sent_at) > 5.0 and \
                    not (self.has_role("keyboard") and self.has_role("mouse"))
                off = [sl for sl, r in lp.items() if sl not in self.devices and r == "offline"
                       and not is_direct_slot(sl)] if missing else []
                self._late.update(off)
                slow = [sl for sl, r in lp.items() if sl not in self.devices and sl not in self._sent_wait
                        and (r not in ("empty", "offline") or sl in self._late)]
                if slow:
                    self.scan(slow, tries=2)
                    for sl in slow:
                        if sl in self.devices:
                            LOG.info(T("Cihaz yeniden bulundu: %r"), self.devices[sl])
                            if sl in self._late:
                                self.devices.pop(sl)
                                self.events.put(("conn", sl, True))    # gecikmiş bağlanma: her şeyiyle işlenir
                            else:
                                self.setup_later(self.devices[sl])
                self._late.difference_update(off)

            for sl in self.sent_step():
                self.events.put(("conn", sl, True))      # bu bilgisayarda kaldı: tuşları yeniden yakalanır
            self.follow_step()

            # fare takibi (follow_mouse): A tarafı monitörlere bakar, B tarafı monitörü çeker
            if ms_watch and time.monotonic() >= ms_watch["next"]:
                t = time.monotonic()
                if t > ms_watch["until"]:
                    ms_watch = None
                else:
                    ms_watch["next"] = t + 1.0
                    try:
                        if self.mouse_left_check(this_ch, ms_watch["before"]) is not None:
                            ms_watch = None
                            if engine:
                                engine.disarm(time.monotonic())
                    except Exception as e:
                        LOG.debug(T("fare takibi: %s"), e)
            if ms_arrive and (self._ms_sent_at > ms_arrive - self.MOUSE_ARRIVE_S
                              or self._kb_sent_at > ms_arrive - self.MOUSE_ARRIVE_S):
                ms_arrive = None              # bu arada biz geçiş yaptık
            if ms_arrive and time.monotonic() >= ms_arrive:
                ms_arrive = None
                try:
                    if self.mouse_was_sent(next((d for d in self.devices.values()
                                                 if d.kind in POINTER_KINDS), None)):
                        zone_hold = 0.0           # düğmesi geç yakalandı: servis göndermiş
                    else:
                        self.mouse_arrived_check(this_ch)
                except Exception as e:
                    LOG.debug(T("fare takibi: %s"), e)

            # klavye takibi: fare yanlış tahminle buraya geldiyse üçüncü bilgisayara aktar
            if relay and time.monotonic() >= relay["deadline"]:
                src, relay = relay["src"], None
                if self.keyboard_here():
                    LOG.info(T("Klavye burada; fare doğru bilgisayarda"))
                else:
                    rest = [c for c in self.active if c not in (src, this_ch)]
                    if len(rest) == 1:
                        LOG.info(T("Klavye bu bilgisayara gelmedi; fare -> kanal %d"), rest[0])
                        self.switch(rest[0], roles=("mouse",))
                        if engine:
                            engine.disarm(time.monotonic())

            # ekran kilidi (switch_when_locked = false ise bölge ve kısayollar durur)
            locked = False
            if block_when_locked:
                try:
                    locked = backend.is_locked()
                except Exception:
                    locked = False
                if locked != was_locked:
                    LOG.info(T("Ekran %s"), T("kilitlendi: bölgeler ve kısayollar duraklatıldı")
                             if locked else T("kilidi açıldı: bölgeler ve kısayollar devam ediyor"))
                    was_locked = locked
                if locked and engine:
                    engine.reset()            # kilit açılınca imleç önce bölgeden çıkmalı

            # kısayollar
            if hotkeys:
                try:
                    pressed = backend.poll_hotkeys()
                except Exception as e:
                    LOG.debug(T("kısayol sorgusu: %s"), e)
                    pressed = []
                if pressed and locked:
                    LOG.info(T("Ekran kilitli, kısayol yok sayıldı"))
                    pressed = []
                if pressed and getattr(hotkeys[pressed[-1]], "clip", None):
                    ch = hotkeys[pressed[-1]]
                    LOG.info(T("Kısayol %s -> %s"), ch.keys, ch.describe())
                    (self.clip.send_key if ch.clip == "send" else self.clip.paste_key)()
                    pressed = []
                if pressed:
                    h = hotkeys[pressed[-1]]
                    LOG.info(T("Kısayol %s -> %s"), h.keys, h.describe())
                    backend.wait_released(h)
                    moved = None
                    if h.target is not None and h.target != this_ch and h.devices:
                        self.switch(h.target, roles=tuple(h.devices))
                        moved = h.target if set(h.devices) >= {"keyboard", "mouse"} else None
                    hd = self.screen_for(h.target, h.displays, h.layout) if moved and not h.devices_only else h.displays
                    self.apply_displays(h.target, hd, h.layout, moved=moved)
                    if engine:
                        engine.disarm(time.monotonic())
                    continue

            # imleç
            if engine and locked:
                time.sleep(0.25)
                continue
            if engine:
                try:
                    x, y = backend.pointer()
                except Exception as e:
                    if not pointer_lost:
                        LOG.info(T("İmleç okunamıyor, bölgeler duraklatıldı (%s)"), e)
                        pointer_lost = True
                    # okuma geri gelince imleç önce bölgelerden çıkmalı
                    engine.reset()
                    time.sleep(0.5)
                    continue
                if pointer_lost:
                    LOG.info(T("İmleç yeniden okunuyor, bölgeler devam ediyor"))
                    pointer_lost = False
                was, in_doubt = in_doubt, any(z.contains(x, y) for z in doubt)
                if in_doubt and not was and engine.armed:
                    look_at, probe = now, True
                    continue
                far = min((z.distance(x, y) for z in engine.zones + doubt), default=float("inf"))
                if not relay:
                    pause = max(poll, min(self.LOOK_MAX_S, far / self.POINTER_MAX_SPEED))
                z = engine.step(x, y, now)
                if z:
                    moves = z.moves_devices(this_ch)
                    # yalnız ekran bölgesi sık tetiklenebilir (monitör zaten doğruysa bir şey
                    # yapılmaz); günlüğü doldurmasın diye yalnız gerçek geçiş INFO yazılır
                    (LOG.info if moves else LOG.debug)(T("Bölge '%s' (%d,%d) tetiklendi"),
                                                       z.name, x, y)
                    moved = None
                    if moves and now < zone_hold:
                        LOG.info(T("Bölge '%s' bekletildi: fare az önce klavyesiz bağlandı"), z.name)
                        continue
                    if moves and self.blocked_target(z.target, tuple(z.devices)):
                        continue     # monitörler de geçmez: ekran boş bir bilgisayarda kalmasın
                    if moves:
                        self.switch(z.target, roles=tuple(z.devices))
                        moved = z.target if set(z.devices) >= {"keyboard", "mouse"} else None
                    zd = self.screen_for(z.target, z.displays, z.layout) if moved and not z.devices_only else z.displays
                    self.apply_displays(z.target, zd, z.layout, quiet=not moves,
                                        moved=moved)
            self.wait_event(pause)


# ---------------------------------------------------------------------------
# Komut satırı
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Servis yönetimi: status, start, stop, restart, enable, disable, log, check, uninstall
#   Linux  : systemd kullanıcı servisi (kovmate.service)
#   Windows: arka planda pythonw süreci; açılışta başlatma = HKCU\...\Run kaydı
#   Her iki platformda servis PID dosyası yazar; 'stop' önce durdurma isteği dosyasıyla
#   düzgün kapatmayı dener (Hızlı Geçiş tuşları serbest bırakılır).
# ---------------------------------------------------------------------------

UNIT_NAME = "kovmate.service"
WIN_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
WIN_RUN_VALUE = "kovmate"
WIN_UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\kovmate"
WIN_NO_WINDOW = 0x08000000


# 2.1-rc9 klasör düzeni (kullanıcı: "config dosyaları config klasoru içinde olsun, ayar dosyaları
# settings içinde olsun, sciptler script içnde"):
#   program klasörü (Windows %LOCALAPPDATA%\kovmate, Linux ~/.local/share/kovmate)
#     scripts/   *.py            data/   setup_ui.html, lang.tr_en.json, VERSION
#     kovmate.cmd (yalnız Windows; PATH'teki komut)
#   kovmate klasörü (Windows: program klasörüyle aynı, Linux ~/.config/kovmate)
#     config/    common_config.toml, config_<Ad>.toml
#     settings/  settings.json, setup.json (Windows: python-path.txt, service.pid/.stop)
#     config_backup/   profil geçmişi        logs/   günlükler, işlem kaydı, tanı raporları
# Eski tek klasör düzeni ilk açılışta migrate_hierarchy ile taşınır. Testlerdeki gibi config/
# adını taşımayan bir klasör verilirse (--config, KOVMATE_CONFIG) her şey o klasörde kalır.
SCRIPTS_SUBDIR = "scripts"
DATA_SUBDIR = "data"
CONFIG_SUBDIR = "config"
SETTINGS_SUBDIR = "settings"


def app_dir():
    """Program klasörü (betikler scripts/, veri dosyaları data/ altında)."""
    if IS_WINDOWS:
        return os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")),
                            "kovmate")
    return os.path.join(os.environ.get("XDG_DATA_HOME", os.path.expanduser("~/.local/share")),
                        "kovmate")


def scripts_dir():
    return os.path.join(app_dir(), SCRIPTS_SUBDIR)


def user_root():
    """kovmate klasörü: config/, settings/, config_backup/, logs/ (Windows'ta program klasörü)."""
    if IS_WINDOWS:
        return app_dir()
    return os.path.join(os.environ.get("XDG_CONFIG_HOME", os.path.expanduser("~/.config")),
                        "kovmate")


def user_config_dir():
    """Kullanıcının config klasörü (config dosyaları): kovmate klasöründe config/."""
    return os.path.join(user_root(), CONFIG_SUBDIR)


def home_of(d):
    """Config klasörünün kovmate klasörü: config/ ise bir üstü, değilse kendisi."""
    d = os.path.abspath(d)
    return os.path.dirname(d) if os.path.basename(d) == CONFIG_SUBDIR else d


def settings_dir(d):
    """settings.json / setup.json klasörü: 2.1-rc9 düzeninde kovmate klasöründe settings/,
    eski tek klasör düzeninde config klasörünün kendisi."""
    h = home_of(d)
    return os.path.join(h, SETTINGS_SUBDIR) if h != os.path.abspath(d) else os.path.abspath(d)


def settings_path(d):
    return os.path.join(settings_dir(d), SETTINGS_FILE)


def setup_json_path(d):
    return os.path.join(settings_dir(d), SETUP_FILE)


def machine_dir():
    """Bu kurulumun kendi dosyaları (Windows: python-path.txt, service.pid, service.stop)."""
    return os.path.join(user_root(), SETTINGS_SUBDIR)


# Eski tek klasör düzeninde kovmate klasörünün kökünde duran, taşınacak / silinecek öğeler
HIER_SETTINGS = ("settings.json", "setup.json")
OLD_PROGRAM_FILES = ("kovmate.py", "kovmate_monitor.py", "kovmate_setup.py", "kovmate_history.py",
                     "kovmate_i18n.py", "lang.tr_en.json", "lang_en.json", "setup_ui.html", "VERSION")


def needs_hierarchy(root):
    """Kökte eski düzenden kalan config / settings dosyası var mı?"""
    try:
        return any(n.endswith(".toml") or n in HIER_SETTINGS for n in os.listdir(root))
    except OSError:
        return False


def migrate_hierarchy(root=None):
    """Eski tek klasör düzenini (2.1-rc8 ve öncesi) 2.1-rc9 düzenine çevirir: kökteki *.toml ->
    config/, settings.json ve setup.json -> settings/, Windows'ta python-path.txt ve
    service.pid/.stop -> settings/, log.txt ve activity_log.jsonl -> logs/. Kökteki eski program
    dosyaları burada silinmez (kurulum betikleri yenilerini kopyaladıktan sonra siler). Tekrar
    çalıştırmak zararsızdır; hedefte aynı adlı dosya varsa kökteki config_backup'a taşınır.
    Dönüş: yapılanların listesi."""
    import shutil
    root = root or user_root()
    done = []
    try:
        names = os.listdir(root)
    except OSError:
        return done
    cfg, st = os.path.join(root, CONFIG_SUBDIR), os.path.join(root, SETTINGS_SUBDIR)
    moves = []
    for n in sorted(names):
        src = os.path.join(root, n)
        if not os.path.isfile(src):
            continue
        if n.endswith(".toml"):
            moves.append((src, os.path.join(cfg, n)))
        elif n in HIER_SETTINGS or n.endswith(".json.tmp"):
            if n.endswith(".tmp"):
                continue
            moves.append((src, os.path.join(st, n)))
        elif IS_WINDOWS and n in ("python-path.txt", "service.pid", "service.stop"):
            moves.append((src, os.path.join(st, n)))
    stamp = time.strftime("%Y%m%d-%H%M%S")
    for src, dst in moves:
        try:
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            if os.path.exists(dst):
                bk = os.path.join(root, "config_backup", "before_layout_" + stamp)
                os.makedirs(bk, exist_ok=True)
                shutil.move(src, os.path.join(bk, os.path.basename(src)))
                done.append(f"{src} -> {bk}")
            else:
                os.replace(src, dst)
                done.append(f"{src} -> {dst}")
        except OSError:
            pass
    done += migrate_logs(root)
    return done


def win_start_links():
    """2.1-rc39 (kullanıcı: "Baslat menusunde KoVMate sub folder olusturup icerisinde kovmate ve uninstall kovmate
    artifcatleri olsun"): Başlat menüsünde kovmate klasörü; [uygulama, kaldırma] kısayolları."""
    d = os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs", "kovmate")
    return [os.path.join(d, "kovmate.lnk"), os.path.join(d, "Uninstall kovmate.lnk")]


def win_remove_from_path(d):
    """Klasörü kullanıcı PATH'inden çıkarır; çıkarıldıysa True."""
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0,
                            winreg.KEY_READ | winreg.KEY_WRITE) as k:
            val, typ = winreg.QueryValueEx(k, "Path")
            parts = [p for p in val.split(";")
                     if p and os.path.normcase(p.rstrip("\\")) != os.path.normcase(d.rstrip("\\"))]
            if ";".join(parts) == val:
                return False
            winreg.SetValueEx(k, "Path", 0, typ, ";".join(parts))
            import ctypes
            res = ctypes.c_ulong()
            ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x001A, 0, "Environment",
                                                     2, 5000, ctypes.byref(res))
            return True
    except OSError:
        return False


def pid_path():
    return os.path.join(machine_dir(), "service.pid")


def stop_path():
    return os.path.join(machine_dir(), "service.stop")


# --- duraklatma (2.1-rc22, kullanıcı: "servisi gecici durdurma aksiyonu mu tanimlamaliyiz") ---
# Servis çalışmaya devam eder ama hiçbir otomatik geçiş yapmaz; Hızlı Geçiş tuşları ve fare düğmesi
# serbest kalır (klavye kendi tuşlarıyla geçer). Süre dolunca, `kovmate resume` ya da servis yeniden
# başlayınca biter.
def pause_path():
    return os.path.join(machine_dir(), "service.pause")


# 2.1-rc23 (kullanıcı: "servis calisirken klavye ve mouse yazdin sonra bunlari acip kapattim ayarlar gidecek
# mi?"): cihazda bir kez görülen "kovmate burada" işaretleri bu bilgisayarda da tutulur; cihaz kapanınca
# çerezler silinse bile o kanallar görülmüş sayılır. Dosya yalnız yeni kanal öğrenilince yazılır.
def seen_path():
    return os.path.join(machine_dir(), "seen_channels.json")


def moves_path():
    return os.path.join(os.path.dirname(seen_path()), "device_moves.json")


def _read_moves():
    try:
        with open(moves_path(), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_moves(d):
    try:
        os.makedirs(os.path.dirname(moves_path()), exist_ok=True)
        tmp = "%s.%d.tmp" % (moves_path(), os.getpid())
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f)
        os.replace(tmp, moves_path())
    except OSError:
        pass


def desk_stamp_path():
    return os.path.join(os.path.dirname(seen_path()), "desk_changed")


def note_desk():
    """Masa değişti (klavye/fare bağlandı ya da ayrıldı, monitör geçti): açık Ana sayfa bu damgayı izler ve kendini
    yeniler. Yalnız dosyanın zamanı kullanılır; monitörler sürekli yoklanmaz."""
    try:
        os.makedirs(os.path.dirname(desk_stamp_path()), exist_ok=True)
        with open(desk_stamp_path(), "w", encoding="ascii") as f:
            f.write("%.3f" % time.time())
    except OSError:
        pass


def read_desk_stamp():
    try:
        with open(desk_stamp_path(), encoding="ascii") as f:
            return f.read(32)
    except (OSError, ValueError):
        return ""


def note_sent(role, what="sent", channel=0):
    """Ayrı çalışan `kovmate switch` / `key` cihazı gönderdi ("sent") ya da uyuduğu için gönderemedi
    ("want"); çalışan servis bunu cihaz ayrılırken okur."""
    d = _read_moves()
    d["%s_%s" % (what, role)] = {"t": time.time(), "channel": channel}
    _write_moves(d)


def read_sent(what="sent", within=10.0):
    """Son saniyelerde gönderilen cihazlar: {"keyboard" | "mouse": kanal}"""
    d, out = _read_moves(), {}
    for role in ("keyboard", "mouse"):
        try:
            e = d["%s_%s" % (what, role)]
            if abs(time.time() - float(e["t"])) <= within:
                out[role] = int(e["channel"])
        except (KeyError, TypeError, ValueError):
            pass
    return out


def read_seen():
    """{"<cihaz adı>": [kanal, ...]}"""
    try:
        with open(seen_path(), encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return {}
    if not isinstance(d, dict):
        return {}
    return {str(k): sorted({int(c) for c in v if isinstance(c, int) and 1 <= c <= 6})
            for k, v in d.items() if isinstance(v, list)}


def remember_seen(name, channels):
    """Yeni kanal varsa dosyaya ekler; True = yazıldı."""
    d = read_seen()
    old = set(d.get(name, []))
    new = old | {int(c) for c in channels if c}
    if new == old:
        return False
    d[name] = sorted(new)
    p = seen_path()
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=1)
        os.replace(tmp, p)
    except OSError:
        return False
    return True


def clear_pause():
    try:
        os.remove(pause_path())
        return True
    except OSError:
        return False


def read_pause():
    """None = duraklatılmadı; {"until": epoch saniye | None (devam ettirilene kadar)}."""
    try:
        with open(pause_path(), encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return None
    until = d.get("until") if isinstance(d, dict) else None
    if until is not None:
        try:
            until = float(until)
        except (TypeError, ValueError):
            until = None
        if until is not None and until <= time.time():
            clear_pause()
            return None
    return {"until": until}


def set_pause(minutes=0):
    os.makedirs(machine_dir(), exist_ok=True)
    until = time.time() + minutes * 60 if minutes and minutes > 0 else None
    with open(pause_path(), "w", encoding="utf-8") as f:
        json.dump({"until": until}, f)
    return until


def cmd_pause(args):
    until = set_pause(getattr(args, "minutes", 0) or 0)
    if until:
        print(T("Otomatik geçişler {0} dakika duraklatıldı (saat {1}'e kadar).").format(
            args.minutes, time.strftime("%H:%M", time.localtime(until))))
    else:
        print(T("Otomatik geçişler duraklatıldı; devam ettirene ya da servis yeniden başlayana kadar."))
    if not svc_running()[0]:
        print(T("Not: servis şu an çalışmıyor."))
    return 0


def cmd_resume(args):
    print(T("Otomatik geçişler devam ediyor.") if clear_pause() else T("Duraklatılmamıştı."))
    return 0


# 2.1-rc8: günlükler, işlem kaydı, kurulum günlükleri ve tanı raporları tek klasörde: config
# klasöründe logs/ (Windows: %LOCALAPPDATA%\kovmate\logs, Linux: ~/.config/kovmate/logs).
# Kullanıcı bu klasörü sıkıştırıp gönderince ne olduğu anlaşılabilsin diye.
LOGS_DIR = "logs"
SERVICE_LOG = "service.log"
ACTIVITY_LOG = "activity_log.jsonl"


def logs_dir(d=None):
    return os.path.join(home_of(d or config_base_dir()), LOGS_DIR)


def win_log_path():
    return os.path.join(user_root(), LOGS_DIR, SERVICE_LOG)


def service_log_path():
    """Servis günlük dosyası (Linux'ta journald'a ek olarak yazılır)."""
    return win_log_path() if IS_WINDOWS else os.path.join(logs_dir(), SERVICE_LOG)


def migrate_logs(d):
    """Eski yerlerdeki günlükleri logs/ klasörüne taşır (2.1-rc8): Windows log.txt ->
    logs/service.log, activity_log.jsonl -> logs/activity_log.jsonl. Dönüş: yapılanlar."""
    done = []
    if not d or not os.path.isdir(d):
        return done
    moves = [(ACTIVITY_LOG, ACTIVITY_LOG)]
    if IS_WINDOWS and os.path.normcase(os.path.abspath(d)) == os.path.normcase(os.path.abspath(app_dir())):
        moves.append(("log.txt", SERVICE_LOG))
    for old, new in moves:
        src, dst = os.path.join(d, old), os.path.join(logs_dir(d), new)
        if not os.path.exists(src):
            continue
        try:
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            if os.path.exists(dst):            # ikisi de varsa eskisi başa eklenir
                with open(src, "rb") as f:
                    old_data = f.read()
                with open(dst, "rb") as f:
                    new_data = f.read()
                with open(dst, "wb") as f:
                    f.write(old_data + (b"" if old_data.endswith(b"\n") or not old_data else b"\n") + new_data)
                os.remove(src)
            else:
                os.replace(src, dst)
            done.append(f"{src} -> {dst}")
        except OSError:
            pass
    return done


def old_stop_paths():
    """2.1-rc8 ve öncesinin servis dosyaları kovmate klasörünün kökündeydi: güncellemede hâlâ
    eski sürüm çalışıyorsa durdurma isteği oraya da yazılır."""
    return [os.path.join(app_dir(), "service.stop")] if IS_WINDOWS else []


def read_pid():
    for p in [pid_path()] + ([os.path.join(app_dir(), "service.pid")] if IS_WINDOWS else []):
        try:
            with open(p) as f:
                return int(f.read().strip())
        except (OSError, ValueError):
            pass
    return None


def pid_alive(pid):
    if not pid:
        return False
    if IS_WINDOWS:
        import ctypes
        k = ctypes.windll.kernel32
        h = k.OpenProcess(0x1000, False, pid)        # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        try:
            code = ctypes.c_ulong()
            if not k.GetExitCodeProcess(h, ctypes.byref(code)) or code.value != 259:
                return False                         # 259 = STILL_ACTIVE
            buf = ctypes.create_unicode_buffer(1024)
            n = ctypes.c_ulong(1024)
            if k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
                return "python" in os.path.basename(buf.value).lower()
            return True
        finally:
            k.CloseHandle(h)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            return b"kovmate" in f.read()
    except OSError:
        return True


def service_pid():
    pid = read_pid()
    return pid if pid_alive(pid) else None


def kill_pid(pid):
    if IS_WINDOWS:
        import ctypes
        k = ctypes.windll.kernel32
        h = k.OpenProcess(0x0001, False, pid)        # PROCESS_TERMINATE
        if h:
            k.TerminateProcess(h, 1)
            k.CloseHandle(h)
    else:
        import signal
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass


def win_python_paths():
    py = None
    for p in (os.path.join(machine_dir(), "python-path.txt"), os.path.join(app_dir(), "python-path.txt")):
        try:
            with open(p, encoding="utf-8-sig") as f:
                py = f.read().strip()
            break
        except OSError:
            pass
    if not py or not os.path.exists(py):
        py = sys.executable
    pyw = os.path.join(os.path.dirname(py), "pythonw.exe")
    return py, (pyw if os.path.exists(pyw) else py)


def win_service_cmd():
    _, pyw = win_python_paths()
    return [pyw, os.path.join(scripts_dir(), "kovmate.py"), "--config", user_config_dir(),
            "--log", win_log_path(), "run"]


def win_enabled():
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, WIN_RUN_KEY) as k:
            winreg.QueryValueEx(k, WIN_RUN_VALUE)
            return True
    except OSError:
        return False


def win_set_enabled(on):
    import winreg
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, WIN_RUN_KEY) as k:
        if on:
            winreg.SetValueEx(k, WIN_RUN_VALUE, 0, winreg.REG_SZ,
                              subprocess.list2cmdline(win_service_cmd()))
        else:
            try:
                winreg.DeleteValue(k, WIN_RUN_VALUE)
            except OSError:
                pass


def fix_user_bus_env():
    """su / ssh gibi masaüstü dışı terminallerde XDG_RUNTIME_DIR ve DBUS_SESSION_BUS_ADDRESS
    tanımsız olabilir; masaüstü oturumu açıksa /run/user/<uid> altından tamamlanır."""
    if IS_WINDOWS:
        return
    env = os.environ
    if not env.get("XDG_RUNTIME_DIR"):
        d = os.path.join(RUN_USER_DIR, str(os.getuid()))
        if os.path.isdir(d):
            env["XDG_RUNTIME_DIR"] = d
    if not env.get("DBUS_SESSION_BUS_ADDRESS") and env.get("XDG_RUNTIME_DIR"):
        bus = os.path.join(env["XDG_RUNTIME_DIR"], "bus")
        if os.path.exists(bus):
            env["DBUS_SESSION_BUS_ADDRESS"] = "unix:path=" + bus


RUN_USER_DIR = "/run/user"

USER_BUS_HELP = """!! Masaüstü oturumunun servis yöneticisine (systemd --user) bu terminalden ulaşılamıyor.
   Komut su, ssh ya da masaüstü dışı bir oturumdan çalıştırılmış olabilir.
   Masaüstünde oturum açıp oradaki bir terminalde tekrar deneyin."""

ROOT_HELP = """!! Bu komutu sudo OLMADAN, masaüstünde oturum açtığınız kendi kullanıcınızla çalıştırın.
   Servis kullanıcı servisidir; root ile yönetilemez."""


def user_bus_ok():
    try:
        r = subprocess.run(["systemctl", "--user", "show-environment"], capture_output=True)
    except FileNotFoundError:
        return True        # systemctl yok: ilgili komut kendi hatasını verir
    return r.returncode == 0


def systemctl(*a, check=False, capture=False):
    try:
        r = subprocess.run(["systemctl", "--user", *a], capture_output=capture, text=True)
    except FileNotFoundError:
        print(T("HATA: systemctl bulunamadı"))
        return None
    if check and r.returncode != 0:
        print(T('!! systemctl {0} başarısız (kod {1})').format(' '.join(a), r.returncode))
    return r


class LogMark:
    """'start/restart' sonrası yalnız yeni günlük satırlarını göstermek için."""

    def __init__(self):
        self.t = time.strftime("%Y-%m-%d %H:%M:%S")
        self.n = 0
        if IS_WINDOWS and os.path.exists(win_log_path()):
            with open(win_log_path(), encoding="utf-8", errors="replace") as f:
                self.n = sum(1 for _ in f)

    def show(self, limit=25):
        print(T("==> Günlük:"))
        if IS_WINDOWS:
            try:
                with open(win_log_path(), encoding="utf-8", errors="replace") as f:
                    lines = f.readlines()[self.n:]
            except OSError:
                lines = []
            for l in lines[-limit:]:
                print("   ", l.rstrip())
        else:
            subprocess.run(f"journalctl --user -u {UNIT_NAME} --since '{self.t}' --no-pager "
                           f"-o cat | tail -n {limit} | sed 's/^/    /'", shell=True)


def config_check(cfg_path, quiet=False, history=True, say=print, here=True):
    """config'i doğrular; geçerliyse 0. quiet değilse özet yazar.
    say: satırları alan işlev. Ayar sunucusu çıktıyı bununla toplar; sys.stdout'u değiştirmek süreç geneline işler,
    aynı anda çalışan iki istek birbirinin yazısını karıştırır. here=False: başka bir bilgisayarın yapılandırması."""
    out = (lambda *a: None) if quiet else say
    if not os.path.exists(cfg_path):
        say(T('HATA: yapılandırma dosyası yok: {0}').format(cfg_path))
        return 1
    lvl = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    try:
        cfg = load_config(cfg_path)
    except Exception as e:  # TOML sözdizimi hatası satır/sütun bilgisini içerir
        say(T('HATA: yapılandırma okunamadı: {0}').format(e))
        return 1
    finally:
        logging.disable(lvl)
    try:
        hks = parse_hotkeys(cfg.get("hotkeys", []), cfg)
    except SystemExit as e:
        say(T('HATA: {0}').format(e))
        return 1
    try:   # gerçek monitörler bilinmediğinden 4 sanal monitörle denetlenir
        four = [(i * 1920, 0, 1920, 1080) for i in range(4)]
        zones = build_zones(cfg["zones"], four, cfg,
                            names={str(d.get("name", "")).strip(): four[i % 4] for i, d in enumerate(cfg.get("display_defs", []))})
    except (KeyError, ValueError, TypeError) as e:
        say(T('HATA: bölge tanımı: {0}').format(e))
        return 1
    try:
        active = active_channels(cfg)
        disp, layouts, quick = parse_display_config(cfg)
    except ValueError as e:
        say(T('HATA: {0}').format(e))
        return 1
    mode = str(cfg.get("quick_switch_mode", "control")).lower()
    if mode not in ("native", "control"):
        say(T('HATA: quick_switch_mode = {0!r} geçersiz; "native" veya "control" olmalı').format(mode))
        return 1
    bad = [d for d in cfg.get("quick_switch_devices", []) if d not in ("keyboard", "mouse")]
    if bad:
        say(T('HATA: quick_switch_devices içinde geçersiz değer: {0}').format(bad))
        return 1
    this_ch = cfg.get("this_channel")
    out(T('Yapılandırma geçerli ({0}): {1} bölge, {2} kısayol, bu bilgisayar kanal {3}').format(cfg_path, len(zones), len(hks), this_ch))
    if cfg.get("shared_path"):
        out(T('  ortak yapılandırma: {0}').format(cfg['shared_path']))
    else:
        out(T("  ortak yapılandırma: tek dosya düzeni ({0} yok; hepsi config_<Ad>.toml'da)").format(SHARED_FILE))
    for n in cfg.get("config_notes", []):
        out(T('  UYARI: {0}').format(n))
    for n in kovmate_clipboard.config_notes(cfg) if kovmate_clipboard else []:
        out(T('  UYARI: {0}').format(n))
    if this_ch and is_laptop(cfg, this_ch):
        out(T("  bu bilgisayar dizüstü: harici monitör çıkarılınca ve alıcı takılı değilken denetlendi"))
        for zn, msg in laptop_checks(cfg["zones"], cfg.get("screen_defs", []), cfg):
            out(T('  UYARI: dizüstü: {0}').format(T("bölge '{0}': {1}").format(zn, msg) if zn is not None else msg))
    if here and this_ch and any(str(c.get("channel")) == str(this_ch) for c in cfg.get("computer_defs") or []):
        ff = detect_form_factor()
        if ff.get("value") and (ff["value"] == "laptop") != is_laptop(cfg, this_ch):
            out(T("  not: bu bilgisayar {0} görünüyor ({1}); yapılandırmada {2}. kovmate uygulaması → Bilgisayarlar ve "
                  "Monitörler → Tür").format(T("dizüstü") if ff["value"] == "laptop" else T("masaüstü"), ff["reason"],
                                            T("dizüstü") if is_laptop(cfg, this_ch) else T("masaüstü")))
    if history and kovmate_history is not None and is_config_file(os.path.basename(cfg_path)) \
            and (os.environ.get("KOVMATE_STATE")
                 or os.path.abspath(os.path.dirname(cfg_path)) == os.path.abspath(config_base_dir())):
        try:
            for lv, msg in kovmate_history.check_files(cfg_path):
                out(f"  {T('GEÇMİŞ UYARISI') if lv == 'uyari' else T('geçmiş')}: {msg}")
        except Exception:
            pass
    out(T('  etkin kanallar: {0}').format(', '.join(map(str, active))))
    def disp_note(target, displays, layout):
        parts = []
        if displays:
            parts.append(T('ekranlar {0} -> kanal {1}').format(', '.join(displays), target))
        if layout:
            parts.append(T("yerleşim '{0}'").format(layout))
        return ("  + " + "; ".join(parts)) if parts else ""
    for h in hks:
        dn = disp_note(h.target, h.displays, h.layout)
        if h.target is None:
            out(T('  kısayol {0} -> yalnız ekranlar{1}').format(h.keys, dn))
            continue
        note = (T("  (kanal kapalı, kullanılmayacak)") if h.target not in active else
                (T("  (kendi kanalı: yalnız ekranlar)") if dn else T("  (kendi kanalı, atlanacak)"))
                if h.target == this_ch else "")
        out(T('  kısayol {0} -> kanal {1}{2}{3}').format(h.keys, h.target, note, dn))
    for z in zones:
        dn = disp_note(z.target, z.displays, z.layout)
        if z.target is None:
            out(T("  bölge '{0}' -> yalnız ekranlar{1}").format(z.name, dn))
        elif z.target == this_ch:
            out(T("  bölge '{0}' -> kanal {1}  ").format(z.name, z.target) +
                (T('(kendi kanalı: yalnız ekranlar){0}').format(dn) if dn else T("(kendi kanalı, atlanacak)")))
        elif dn:
            out(T("  bölge '{0}' -> kanal {1}{2}").format(z.name, z.target, dn))
    if disp:
        out(T("  ekranlar:"))
        for name, d in disp.items():
            ins = ", ".join(T('kanal {0}: {1}').format(ch, kovmate_monitor.input_name(v))
                            for ch, v in sorted(d["inputs"].items()))
            note = T("  [force: her seferinde gönderilir]") if d.get("force") else ""
            out(f"    {name} ({d['match']}): {ins}{note}")
        for name, l in layouts.items():
            out(T("  yerleşim '{0}': ").format(name) + ", ".join(T('{0} -> kanal {1}').format(d, c) for d, c in l.items()))
    for ch, e in sorted(quick.items()):
        a = disp_note(ch, e["displays"], e["layout"])
        r = disp_note(ch, e["repeat_displays"], e["repeat_layout"])
        out(f"  Hızlı Geçiş {ch}:{a or T(' ekran yok')}" + (T('; bu bilgisayardayken tekrar:{0}').format(r) if r else ""))
    if quick and mode != "control":
        out(T("  UYARI: [quick_switch.N] monitör seçimleri yalnız quick_switch_mode = \"control\" iken çalışır"))
    for z in zones:
        if z.target is not None and z.target not in active:
            out(T("  bölge '{0}' -> kanal {1}  (kanal kapalı, kullanılmayacak)").format(z.name, z.target))
    ft = cfg.get("follow_keyboard_target")
    if cfg.get("follow_keyboard") and ft and int(ft) not in active:
        out(T('  UYARI: follow_keyboard_target = {0} kapalı; etkin kanallardan biri kullanılacak').format(ft))
    out(T("  Hızlı Geçiş modu: {0}").format(mode)
        + (T(' ({0} birlikte geçer)').format(', '.join(cfg.get('quick_switch_devices', [])))
           if mode == "control" else ""))
    if mode == "control" and cfg.get("follow_keyboard"):
        out(T("  (follow_keyboard yalnızca tuşlar yakalanamazsa yedek olarak çalışır)"))
    if not IS_WINDOWS:
        out(T('  kilit ekranında geçiş: {0}').format(T('açık') if cfg.get('switch_when_locked', True) else T('kapalı')))
    if cfg.get("follow_keyboard"):
        out(T('  klavye takibi açık -> fare kanal {0}').format(ft))
    return 0


GNOME_EXT_UUID = "kovmate@local"
# eklentinin yüklü kodunda bulunması gereken yöntem -> yoksa çalışmayan özellik
GNOME_EXT_NEEDS = (("GetPointer", "edges"), ("SetHotkeys", "hotkeys"), ("GetClipboardSerial", "clipboard"))


def gnome_ext_dir():
    return os.path.expanduser("~/.local/share/gnome-shell/extensions/" + GNOME_EXT_UUID)


def gnome_ext_state():
    """GNOME'un belleğindeki eklenti kurulu olanla aynı mı? GNOME değilse ya da sorulamıyorsa None.
    {"state": "ok" | "reload" (kapatıp açınca yüklenir) | "off" (kapalı) | "relogin" (oturum yenilenince yüklenir),
     "missing": o zamana kadar çalışmayan özellikler}"""
    if IS_WINDOWS or not os.path.isdir(gnome_ext_dir()):
        return None
    try:
        from gi.repository import Gio, GLib
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)

        def call(path, iface, method, params=None):
            return bus.call_sync(GnomeBackend.BUS, path, iface, method, params, None,
                                 Gio.DBusCallFlags.NO_AUTO_START, 1000, None).unpack()

        known = call("/org/gnome/Shell", "org.gnome.Shell.Extensions", "GetExtensionInfo",
                     GLib.Variant("(s)", (GNOME_EXT_UUID,)))[0]
        # hata iletileri masaüstünün dilindedir; yöntemler bu yüzden tanımdan (introspection) okunur
        try:
            xml = call(GnomeBackend.PATH, "org.freedesktop.DBus.Introspectable", "Introspect")[0]
        except GLib.Error:
            xml = ""
        version = call(GnomeBackend.PATH, GnomeBackend.IFACE, "GetVersion")[0] if '"GetVersion"' in xml else None
    except Exception as e:          # python3-gi yok, GNOME çalışmıyor ya da yanıt vermiyor
        LOG.debug("gnome_ext_state: %s", e)
        return None
    missing = [feature for method, feature in GNOME_EXT_NEEDS if '"%s"' % method not in xml]
    service = next((f for f in sorted(os.listdir(gnome_ext_dir())) if re.match(r"service-.+\.js$", f)), None)
    if len(missing) == len(GNOME_EXT_NEEDS):
        state = "off" if known and not known.get("enabled", True) else "relogin"
    elif service is None:           # GNOME 44 ve öncesinin eklentisi sürüm bildirmez
        state = "relogin" if missing else "ok"
    else:
        state = "ok" if version == service else "reload" if version else "relogin"
    return {"state": state, "missing": missing}


def gnome_ext_reload():
    """Kapalı ya da yenilenmiş eklentiyi oturum kapatılmadan yükler; son durumu döndürür."""
    st = gnome_ext_state()
    if st and st["state"] in ("off", "reload"):
        for a in ("disable", "enable"):
            try:
                subprocess.run(["gnome-extensions", a, GNOME_EXT_UUID], capture_output=True, timeout=10)
            except (OSError, subprocess.SubprocessError):
                return st
        for _ in range(15):         # GNOME yeni kodu arka planda yükler
            time.sleep(0.2)
            st = gnome_ext_state()
            if st is None or st["state"] == "ok":
                break
    return st


def svc_running():
    """(çalışıyor mu, PID)"""
    if not IS_WINDOWS:
        r = systemctl("is-active", UNIT_NAME, capture=True)
        if r is not None and r.stdout.strip() == "active":
            return True, service_pid()
    pid = service_pid()
    return bool(pid), pid


def svc_enabled():
    if IS_WINDOWS:
        return win_enabled()
    r = systemctl("is-enabled", UNIT_NAME, capture=True)
    return r is not None and r.stdout.strip() == "enabled"


def svc_release_keys(cfg_path):
    """Servis zorla kapatıldıysa yakalı kalan Hızlı Geçiş tuşlarını serbest bırak."""
    try:
        logging.disable(logging.CRITICAL)
        cfg = load_config(cfg_path)
        app = App(cfg)
        try:
            cmd_release_keys(app, None)
        finally:
            app.shutdown()
    except (Exception, SystemExit):
        pass
    finally:
        logging.disable(logging.NOTSET)


def stop_reason(code):
    """Servisi kim durdurdu (günlük için; v2.2)."""
    return {"save": T("yapılandırma kaydedildi, yeniden başlıyor"), "restart": T("yeniden başlatma istendi"),
            "update": T("güncelleme"), "test": T("Tanılama testi, bitince yeniden başlar")
            }.get(code, T("durdurma komutu"))


def svc_stop(cfg_path, quiet=False, reason="stop"):
    say = (lambda *a: None) if quiet else print
    reason = os.environ.get("KOVMATE_STOP_REASON") or ("update" if os.environ.get("KOVMATE_UPDATE") else reason)
    pid = service_pid()
    if not IS_WINDOWS:
        if pid:                        # servis nedeni günlüğe yazıp kendisi çıksın
            try:
                with open(stop_path(), "w") as f:
                    f.write(reason)
                end = time.monotonic() + 1.5
                while time.monotonic() < end and pid_alive(pid):
                    time.sleep(0.05)
            except OSError:
                pass
        systemctl("stop", UNIT_NAME)
        pid = service_pid()
    if pid:
        # düzgün kapanma isteği; servis en geç birkaç yüz ms içinde görür
        for sp in [stop_path()] + old_stop_paths():
            try:
                os.makedirs(os.path.dirname(sp), exist_ok=True)
                with open(sp, "w") as f:
                    f.write(reason)
            except OSError:
                pass
        end = time.monotonic() + 5
        while time.monotonic() < end and pid_alive(pid):
            time.sleep(0.1)
        if pid_alive(pid):
            say(T("    servis yanıt vermedi, zorla kapatılıyor"))
            kill_pid(pid)
            time.sleep(0.5)
            svc_release_keys(cfg_path)
    for f in [stop_path()] + old_stop_paths():
        try:
            os.remove(f)
        except OSError:
            pass
    say(T("    servis durduruldu") if (pid or not IS_WINDOWS) else T("    servis zaten durmuştu"))


def svc_start(cfg_path):
    if config_check(cfg_path, quiet=True) != 0:
        print(T("!! Yapılandırma hatalı; servis BAŞLATILMADI. Ayrıntı: kovmate check"))
        return 1
    blk = activation_blocked(cfg_path)
    if blk:
        print_activation(blk)
        print(T("!! Servis BAŞLATILMADI."))
        return 3
    running, pid = svc_running()
    if running:
        print(T('    servis zaten çalışıyor (PID {0})').format(pid) if pid else T("    servis zaten çalışıyor"))
        return 0
    mark = LogMark()
    if IS_WINDOWS:
        try:
            os.remove(stop_path())
        except OSError:
            pass
        subprocess.Popen(win_service_cmd(), cwd=app_dir(), close_fds=True,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=0x00000008 | 0x00000200 | WIN_NO_WINDOW)
    else:
        systemctl("start", UNIT_NAME, check=True)
    end = time.monotonic() + 4
    while time.monotonic() < end and not service_pid():
        time.sleep(0.2)
    time.sleep(1.0)
    running, pid = svc_running()
    print(T('    çalışıyor (PID {0})').format(pid) if running else T("!! servis başlamadı"))
    mark.show()
    return 0 if running else 1


def svc_status(cfg_path):
    running, pid = svc_running()
    print(T('kovmate v{0}').format(__version__))
    print(T('  Servis            : {0}').format(T('çalışıyor') + (f' (PID {pid})' if pid else '') if running else T('durmuş')))
    print(T('  Açılışta başlatma : {0}').format(T('açık') if svc_enabled() else T('kapalı')))
    print(T('  Yapılandırma      : {0}').format(cfg_path))
    a = activation_state(cfg_path) if os.path.exists(cfg_path) else None
    if a:
        print(T('  Devreye alma      : {0}').format(
            {"ok": T("donanım uyuyor"), "forced": T("uyuşmazlığa rağmen devreye alındı"),
             "blocked": T("DEVREYE ALINMADI (kovmate activate)")}.get(a.get("state"), a.get("state"))))
    print(T('  Program klasörü   : {0}').format(app_dir()))
    if IS_WINDOWS:
        print(T('  Günlük            : {0}').format(win_log_path()))
    print(T("Son günlük satırları:"))
    svc_log(10, follow=False, indent="    ")
    return 0


def svc_log_lines(n=100):
    """Servis günlüğünün son n satırı, eskiden yeniye (uygulamadaki canlı pencere). Linux'ta journald,
    okunamıyorsa günlük dosyası."""
    if not IS_WINDOWS:
        try:
            r = subprocess.run(["journalctl", "--user", "-u", UNIT_NAME, "--no-pager", "-q", "-o", "cat", "-n", str(n)],
                               capture_output=True, text=True, errors="replace", timeout=10)
            if r.returncode == 0 and r.stdout.strip():
                return r.stdout.splitlines()[-n:]
        except (OSError, subprocess.SubprocessError):
            pass
    try:
        with open(service_log_path(), "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            start = max(0, size - 2_000_000)       # büyük dosyada yalnız son kısım
            f.seek(start)
            lines = f.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return []
    return (lines[1:] if start else lines)[-n:]


def svc_log(n=30, follow=False, indent=""):
    if not IS_WINDOWS:
        a = ["journalctl", "--user", "-u", UNIT_NAME, "--no-pager", "-o", "cat", "-n", str(n)]
        if follow:
            a.append("-f")
        try:
            if indent:
                out = subprocess.run(a, capture_output=True, text=True).stdout
                for l in out.splitlines():
                    print(indent + l)
            else:
                subprocess.run(a)
        except FileNotFoundError:
            print(T("journalctl bulunamadı"))
        except KeyboardInterrupt:
            pass
        return 0
    p = win_log_path()
    try:
        with open(p, encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
    except OSError:
        print(indent + T("(günlük yok)"))
        return 0
    for l in lines[-n:]:
        print(indent + l.rstrip())
    if follow:
        try:
            with open(p, encoding="utf-8", errors="replace") as f:
                f.seek(0, 2)
                while True:
                    l = f.readline()
                    if l:
                        print(indent + l.rstrip())
                    else:
                        time.sleep(0.3)
        except KeyboardInterrupt:
            pass
    return 0


def confirm(question, yes):
    if yes:
        return True
    try:
        return input(f"{question} (e/H) ").strip().lower().startswith(("e", "y"))
    except EOFError:
        return False


def web_progress(pct):
    """Tarayıcıdan kurulum/kaldırmada ilerleme çubuğu için yüzde (install.html "##progress N"
    satırını çubuğa çevirir); komut satırında ve uygulamada hiçbir şey yazmaz."""
    if os.environ.get("KOVMATE_WEB_CHILD") or os.environ.get("KOVMATE_PROGRESS"):   # 2.1-rc46: uygulamadaki kaldırma penceresi de
        print(f"##progress {pct}", flush=True)


def svc_uninstall(cfg_path, purge, yes):
    d = app_dir()
    if IS_WINDOWS:
        print(T("kovmate kaldırılacak:"))
        print(T("  - servis durdurulur, Hızlı Geçiş tuşları serbest bırakılır"))
        print(T("  - açılışta başlatma, Başlat menüsü kısayolu, komut, Uygulamalar kaydı silinir"))
        print(T("  - program dosyaları silinir: {0}").format(d))
        print(T("  - yapılandırma, settings.json ve config_backup SİLİNİR (--purge): {0}").format(d) if purge else
              T("  - yapılandırma dosyaları, settings.json ve config_backup klasörde kalır: {0}").format(d))
        print(T("  Bilgisayardaki başka Python kurulumlarına dokunulmaz."))
    else:
        cfg_dir = user_root()
        print(T("kovmate kaldırılacak:"))
        print(T("  - servis durdurulur (Hızlı Geçiş tuşları serbest bırakılır) ve kaldırılır"))
        print(T('  - GNOME yardımcı eklentisi, komut ve {0} silinir').format(d))
        print(T("  - udev kuralı silinir (sudo şifresi istenebilir)"))
        print(T('  - yapılandırma SİLİNİR: {0}').format(cfg_dir) if purge else T("  - yapılandırma korunur: {0}").format(cfg_dir))
    if not confirm("\nDevam edilsin mi?", yes):
        print(T("Vazgeçildi."))
        return 0

    web_progress(10)
    print(T("==> Servis durduruluyor"))
    if IS_WINDOWS:
        svc_stop(cfg_path)
        import winreg
        win_set_enabled(False)
        progs = os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs")
        for lnk in win_start_links() + [os.path.join(progs, "kovmate.lnk")]:
            try:
                os.remove(lnk)
            except OSError:
                pass
        try:
            os.rmdir(os.path.dirname(win_start_links()[0]))
        except OSError:
            pass
        web_progress(50)
        print(T("==> Kısayollar ve Uygulamalar kaydı siliniyor"))
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, WIN_UNINSTALL_KEY)
        except OSError:
            pass
        # kullanıcı PATH'inden çıkar
        if win_remove_from_path(d):
            print(T("==> PATH'ten çıkarıldı: {0}").format(d))
        # Program dosyaları: komutu çağıran .cmd oradan çalıştığı için kısa gecikmeyle silinir.
        # Config dosyaları, settings.json, setup.json ve config_backup kalır (--purge: hepsi).
        os.chdir(os.environ.get("TEMP", os.path.expanduser("~")))
        web_progress(75)
        print(T('==> {0} siliniyor').format(d) if purge else T("==> Program dosyaları siliniyor"))
        win_run_deleter(win_delete_script(d, purge))
    else:
        import shutil
        # systemctl stop SIGTERM gönderir; servis çıkarken tuşları serbest bırakır
        systemctl("disable", "--now", UNIT_NAME)
        unit = os.path.expanduser(f"~/.config/systemd/user/{UNIT_NAME}")
        if os.path.exists(unit):
            os.remove(unit)
        systemctl("daemon-reload")
        systemctl("reset-failed", UNIT_NAME, capture=True)
        ext = os.path.expanduser("~/.local/share/gnome-shell/extensions/kovmate@local")
        web_progress(35)
        if os.path.isdir(ext):
            print(T("==> GNOME eklentisi kaldırılıyor"))
            subprocess.run(["gnome-extensions", "disable", "kovmate@local"],
                           capture_output=True)
            shutil.rmtree(ext, ignore_errors=True)
        web_progress(50)
        print(T("==> Komut ve program dosyaları siliniyor"))
        b = os.path.expanduser("~/.local/bin")
        for p in [os.path.join(b, "kovmate")]:
            try:
                ours = os.path.islink(p) or "kovmate" in open(p, errors="ignore").read()
            except OSError:
                ours = False
            if ours:
                os.remove(p)
        for n in ("kovmate-setup", "kovmate-uninstall"):
            desk = os.path.expanduser(f"~/.local/share/applications/{n}.desktop")
            if os.path.exists(desk):
                os.remove(desk)
        shutil.rmtree(d, ignore_errors=True)
        etc = os.environ.get("KOVMATE_ETC", "/etc")
        rules = [p for p in (
            os.environ.get("KOVMATE_UDEV_RULE",
                           os.path.join(etc, "udev/rules.d/70-kovmate.rules")),
            os.path.join(etc, "udev/rules.d/60-kovmate-i2c.rules"),
            os.path.join(etc, "modules-load.d/kovmate-i2c.conf")) if os.path.exists(p)]
        web_progress(70)
        if rules:
            print(T("==> udev kuralları siliniyor"))
            # tarayıcıdan kaldırmada sudo şifresi sayfadan gelir (SUDO_ASKPASS, sudo -A)
            sudo = ["sudo", "-A"] if os.environ.get("KOVMATE_WEB_CHILD") and os.environ.get("SUDO_ASKPASS") else ["sudo"]
            if subprocess.run(sudo + ["rm", "-f"] + rules).returncode == 0:
                subprocess.run(sudo + ["udevadm", "control", "--reload-rules"])
            else:
                print(T("!! udev kuralları silinemedi; elle silin: sudo rm ") + " ".join(rules))
        if purge:
            cd = user_root()
            if os.path.basename(cd) == "kovmate":   # emniyet: yalnız kendi klasörümüz
                shutil.rmtree(cd, ignore_errors=True)
                print(T("==> Yapılandırma ve yapılandırma geçmişi silindi"))
    web_progress(100)
    print(T("\nkovmate kaldırıldı."))
    if not purge:
        print(T('Yapılandırma duruyor: {0}  (yeniden kurarsanız kullanılır)').format(user_root()))
    return 0


def win_delete_script(d, purge):
    """Kaldırmanın son adımı için .cmd metni. Komutu çağıran süreçler (kovmate.cmd, ayar
    uygulaması) birkaç saniye içinde kapanır; dosya kilitli kalırsa ~45 sn boyunca yeniden denenir.
    purge: klasörün tamamı; değilse yalnız program dosyaları (config ve geçmiş kalır).
    Not: komut tek dize olarak cmd'ye verilir; liste olarak verilirse Python tırnakları \" yapar ve
    cmd yolu tanımaz (rc7 ve öncesinde kaldırmada hiçbir dosya silinmiyordu)."""
    L = ["@echo off", "chcp 65001 >nul", "set n=0", ":again", "ping -n 4 127.0.0.1 >nul", "set /a n+=1"]
    # Açık kalan ayar uygulaması python klasörünü kilitler: ~9 sn'de kapanmayanı kapat (önce sayfa sonucu göstersin)
    # (bilgisayardaki Python'la çalışıyorsa paketteki hidapi'yi, data klasörünü kilitler)
    py, data = ((os.path.join(d, x) + os.sep).replace("'", "''") for x in ("python", "data"))
    L.append("if %n% equ 3 powershell -NoProfile -Command \"Get-Process python* | Where-Object { @($_.Path) + @($_.Modules.FileName) | "
             f"Where-Object {{ $_ -and ($_.StartsWith('{py}', [StringComparison]::OrdinalIgnoreCase) -or $_.StartsWith('{data}', "
             "[StringComparison]::OrdinalIgnoreCase)) } } | Stop-Process -Force\" >nul 2>nul")
    if purge:
        L.append(f'rmdir /s /q "{d}" 2>nul')
        checks = [d]
    else:
        files = [os.path.join(d, n) for n in PROGRAM_FILES]
        L += [f'del /f /q "{f}" 2>nul' for f in files]
        dirs = [os.path.join(d, x) for x in PROGRAM_DIRS]
        L += [f'rmdir /s /q "{x}" 2>nul' for x in dirs]
        checks = files + dirs
    L.append("if %n% geq 15 goto done")
    L += [f'if exist "{c}" goto again' for c in checks]
    L += [":done", '(goto) 2>nul & del "%~f0"']
    return "\r\n".join(L) + "\r\n"


def win_run_deleter(script):
    import tempfile
    fd, bat = tempfile.mkstemp(prefix="kovmate-uninstall-", suffix=".cmd")
    with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
        f.write(script)
    # 2.1-rc44 (kullanıcı: "uninstall esnasında ping penceresi gorunmesn"): DETACHED_PROCESS ile cmd'nin konsolu
    # olmuyordu, içindeki ping.exe kendine yeni (görünür) konsol açıyordu. Artık gizli konsol (CREATE_NO_WINDOW) +
    # yeni süreç grubu (0x200): ping bu gizli konsolu kullanır; çağıran kapansa da betik çalışmayı sürdürür.
    si = None
    if hasattr(subprocess, "STARTUPINFO"):    # yalnız Windows'ta var (testler Linux'ta taklit eder)
        si = subprocess.STARTUPINFO()
        si.dwFlags |= 1                # STARTF_USESHOWWINDOW
        si.wShowWindow = 0             # SW_HIDE
    subprocess.Popen(f'cmd /d /c "{bat}"', creationflags=WIN_NO_WINDOW | 0x00000200, startupinfo=si, close_fds=True,
                     cwd=os.path.dirname(bat), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL)
    return bat


# Windows'ta program klasöründeki program dosyaları (kaldırmada yalnız bunlar silinir)
# (2.1-rc9: betikler scripts/, veri data/ altında; kökte yalnız kovmate.cmd. Eski düzenin kökteki
# dosyaları da silinir.)
PROGRAM_FILES = OLD_PROGRAM_FILES + ("kovmate.cmd", "log.txt", "log.old.txt", "service.pid", "service.stop",
                                     "python-path.txt") + tuple(
    os.path.join(SETTINGS_SUBDIR, n) for n in ("python-path.txt", "service.pid", "service.stop"))
PROGRAM_DIRS = (SCRIPTS_SUBDIR, DATA_SUBDIR, "templates", "__pycache__", "python")      # python: paketle gelen Python (26.12)

LINUX_SERVICE_COMMANDS = ("status", "start", "stop", "restart", "enable", "disable", "log")


def manage(cmd, args, cfg_path):
    if not IS_WINDOWS and cmd in LINUX_SERVICE_COMMANDS:
        if os.geteuid() == 0 and not os.environ.get("KOVMATE_ALLOW_ROOT"):
            print(T(ROOT_HELP))
            return 1
        if cmd != "log" and not user_bus_ok():     # journalctl --user bus gerektirmez
            print(T(USER_BUS_HELP))
            if cmd != "status":
                return 1
    if cmd == "check":
        print(T('kovmate v{0}').format(__version__))
        return config_check(cfg_path)
    if cmd == "status":
        return svc_status(cfg_path)
    if cmd == "log":
        return svc_log(args.lines, args.follow)
    if cmd == "uninstall":
        return svc_uninstall(cfg_path, args.purge, args.yes)
    if cmd == "stop":
        print(T("==> Servis durduruluyor"))
        svc_stop(cfg_path)
        return 0
    if cmd in ("start", "enable") and not os.path.exists(cfg_path):
        # 2.1-rc12: kurulumda config henüz yokken hata değil; servis sihirbazdan sonra başlatılır
        print(T("==> Bu bilgisayar için henüz yapılandırma yok; servis şimdi başlatılmadı. kovmate uygulamasını "
                "açın: Masamı kur adımlarının sonunda servis başlatılır ve açılışta başlatma açılır."))
        return 0
    if cmd == "start":
        print(T("==> Servis başlatılıyor"))
        return svc_start(cfg_path)
    if cmd == "restart":
        print(T('==> Yapılandırma kontrol ediliyor: {0}').format(cfg_path))
        if config_check(cfg_path) != 0:
            print(T("\n!! Yapılandırma hatalı; servis yeniden BAŞLATILMADI "
                  "(önceki yapılandırmayla çalışmaya devam ediyor)."))
            return 1
        print(T("\n==> Servis yeniden başlatılıyor"))
        svc_stop(cfg_path, quiet=True, reason="restart")
        return svc_start(cfg_path)
    if cmd == "enable":
        if config_check(cfg_path, quiet=True) != 0:
            print(T("!! Yapılandırma hatalı; önce düzeltin. Ayrıntı: kovmate check"))
            return 1
        print(T("==> Açılışta başlatma açılıyor"))
        if IS_WINDOWS:
            win_set_enabled(True)
        else:
            systemctl("daemon-reload")
            systemctl("enable", UNIT_NAME, check=True)
        print(T("==> Servis (yeniden) başlatılıyor"))
        svc_stop(cfg_path, quiet=True)
        return svc_start(cfg_path)
    if cmd == "disable":
        print(T("==> Servis durduruluyor ve açılışta başlatma kapatılıyor"))
        if IS_WINDOWS:
            win_set_enabled(False)
            svc_stop(cfg_path, quiet=True)
        else:
            systemctl("disable", "--now", UNIT_NAME)
            svc_stop(cfg_path, quiet=True)
        print(T("    devre dışı. Tekrar açmak için: kovmate enable"))
        return 0
    return 2


def display_command(argv, cfg_path):
    """kovmate display ...: config'deki adlarla ekran geçişi veya kovmate_monitor komutları."""
    if kovmate_monitor is None:
        print(T("HATA: kovmate_monitor.py bulunamadı (programla aynı klasörde olmalı)"))
        return 1
    if argv and argv[0] in ("layout", "switch"):
        cfg = load_config(cfg_path)
        try:
            active = active_channels(cfg)
            disp, layouts, _ = parse_display_config(cfg)
        except ValueError as e:
            print(T('HATA: {0}').format(e))
            return 1
        if not disp:
            print(T("Yapılandırmada [[display]] tanımlı değil."))
            return 1
        dm = DisplayManager(disp, layouts, active, cfg.get("unused_displays"))
        follow_off = False
        try:
            if argv[0] == "layout":
                if len(argv) != 2 or argv[1] not in layouts:
                    print(T("Kullanım: kovmate display layout <ad>\nTanımlı yerleşimler: ")
                          + (", ".join(layouts) or T("yok")))
                    return 2
                done = dm.apply(dm.mapping(layout=argv[1]))
                ldef = next((l for l in cfg.get("layout_defs", []) if l.get("name") == argv[1]), None)
                dev_target = layout_device_target(ldef)
                follow_off = isinstance(ldef, dict) and ldef.get("move_devices", True) is False
            else:
                if len(argv) < 2:
                    print(T("Kullanım: kovmate display switch <kanal> [ekran ...]\n"
                          "Tanımlı ekranlar: ") + ", ".join(disp))
                    return 2
                try:
                    ch = _channel_key(argv[1], "display switch")
                except ValueError as e:
                    print(T('HATA: {0}').format(e))
                    return 2
                names = argv[2:] or [n for n in disp if ch in disp[n]["inputs"]]
                bad = [n for n in names if n not in disp]
                if bad:
                    print(T('HATA: tanımsız ekran: {0} (tanımlı: {1})').format(', '.join(bad), ', '.join(disp)))
                    return 2
                mp = dm.mapping(ch, names)
                done = dm.apply(mp)
                dev_target = dm.device_target(mp)
            state = False
            if dev_target is None and not follow_off and dm.last_applied \
                    and cfg.get("devices_follow_displays", True):
                dev_target, state = dm.state_target(dm.last_applied), True
                if dev_target is None:
                    prefer = ch if argv[0] != "layout" else None
                    dev_target = dm.none_here_target(cfg.get("this_channel"), dm.last_applied, prefer)
                    state = "none_here" if dev_target is not None else state
        finally:
            dm.close()
        same = getattr(dm, "last_same", [])
        for d in done:
            print("  " + d)
        for d in same:
            print(T('  {0}: zaten bu girişte, komut gönderilmedi').format(d))
        rc = 0 if (done or same) else 2
        if done or same:
            rc = _devices_follow(cfg, cfg_path, active, dev_target, state) or rc
        return rc
    rc = kovmate_monitor.main(argv)
    if rc == 0 and argv and argv[0] == "set":
        _set_follow(argv[1:], cfg_path)
    return rc


def _devices_follow(cfg, cfg_path, active, dev_target, state=False):
    """Monitörler başka bir bilgisayara geçtiyse klavye ve fareyi de oraya geçirir (CLI)."""
    this_ch = cfg.get("this_channel")
    if dev_target is None or dev_target not in active or dev_target == this_ch:
        return 0
    if this_ch is None:
        try:
            app = App(cfg)
            if app.open_receiver():
                app.scan()
                this_ch = app.detected_channel()
            app.shutdown()
        except Exception:
            this_ch = None
        if this_ch is None or this_ch == dev_target:
            return 0
    print(T("Bu bilgisayarda monitör kalmadı; klavye ve fare kanal {0} bilgisayarına "
            "geçiriliyor").format(dev_target) if state == "none_here" else
          T("Bu bilgisayara bağlı monitörlerin hepsi kanal {0} bilgisayarında; klavye ve fare de "
            "geçiriliyor").format(dev_target) if state else
          T("Tüm monitörler kanal {0} bilgisayarına geçti; klavye ve fare de geçiriliyor").format(dev_target))
    ns = argparse.Namespace(channel=dev_target, only=None, cmd="switch", display="none", auto=True)
    return _device_command("switch", ns, cfg_path)


def _set_follow(rest, cfg_path):
    """display set <monitör> <giriş> ... sonrası: bu bilgisayara bağlı monitörlerin hepsi başka
    bir bilgisayardaysa klavye ve fare de oraya geçer (devices_follow_displays)."""
    pairs = [a for a in rest if not a.startswith("-")]
    try:
        cfg = load_config(cfg_path)
        if not cfg.get("devices_follow_displays", True):
            return 0
        active = active_channels(cfg)
        disp, layouts, _ = parse_display_config(cfg)
    except (ValueError, SystemExit, OSError):
        return 0
    if not disp or len(pairs) % 2:
        return 0
    dm = DisplayManager(disp, layouts, active, cfg.get("unused_displays"))
    try:
        dm._refresh()
        known = {}
        for sel, inp in zip(pairs[0::2], pairs[1::2]):
            try:
                v = kovmate_monitor.parse_input(inp)
                mons = kovmate_monitor.select(dm.mons, sel)
            except (ValueError, SystemExit):
                return 0
            for mon in mons:
                name = next((n for n in disp if dm._find(n) is mon), None)
                if name is None:
                    continue                    # config'de tanımlı olmayan monitör
                ch = next((c for c, x in disp[name]["inputs"].items() if kovmate_monitor.same_input(v, x)), None)
                if ch is None:
                    return 0                    # bu giriş hiçbir bilgisayara ait değil
                known[name] = ch
        if not known:
            return 0
        target, state = dm.state_target(known), True
        if target is None:
            target = dm.none_here_target(cfg.get("this_channel"), known, list(known.values())[-1])
            state = "none_here"
    finally:
        dm.close()
    return _devices_follow(cfg, cfg_path, active, target, state=state)


MANAGE_COMMANDS = ("status", "start", "stop", "restart", "enable", "disable", "log", "check",
                   "uninstall")


def cmd_list(app, args):
    recs = find_receivers()
    bts = find_direct() if app.cfg.get("bluetooth", True) is not False else []
    if not recs and not bts:
        print(T("Alıcı bulunamadı."))
        return 1
    for r in recs:
        print(T('Alıcı: {0}  ({1}, 046D:{2:04X})').format(r['path'], r['kind'], r['pid']))
    for b in bts:
        print(T('Bluetooth: {0}  (046D:{1:04X})').format(b.get('name') or '?', b['pid']))
    if not app.open_receiver():
        return 1
    app.scan()
    if not app.devices:
        print(T("  Bu alıcıda şu an bağlı (çevrimiçi) cihaz yok. Cihazlar bu PC'ye "
              "bağlıyken tekrar deneyin."))
    for d in sorted(app.devices.values(), key=lambda d: d.slot):
        print("  ", d)
    kb, ms = app.resolve("keyboard"), app.resolve("mouse")
    print(T('\nKlavye olarak: {0}').format(kb.name if kb else '-'))
    print(T('Fare olarak  : {0}').format(ms.name if ms else '-'))
    det = app.detected_channel()
    if det:
        cfg_ch = app.cfg.get("this_channel")
        note = "" if cfg_ch in (None, det) else T("   !! yapılandırmada this_channel = {0}").format(cfg_ch)
        print(T('Bu bilgisayarın kanalı (cihazlara göre): {0}{1}').format(det, note))
    return 0


# ---------------------------------------------------------------------------
# Donanım özeti ve tam tanı (2.1-rc8)
# ---------------------------------------------------------------------------

def mouse_buttons_of(app, ms):
    """Farenin geçişte kullanılabilecek düğmeleri (2.1-rc30): "channels" = alttaki 1/2/3 kanal
    düğmeleri ayrı ayrı yakalanabiliyor; "gesture" = başparmak düğmesi. Okunamazsa None."""
    try:
        fi = app.rx.feature_index(ms.slot, FEAT_REPROG_V4) or 0
        if not fi:
            return {"channels": False, "gesture": False}
        ctrls = dict(app.rx.list_controls(ms.slot, fi) or [])
    except Exception:
        return None
    if not ctrls:
        return None
    ok = lambda cid: bool((ctrls.get(cid) or 0) & 0x20)
    # 2.1-rc32: geçiş için seçilebilecek gerçek düğmeler (yönlendirilebilir, sanal olmayan, kanal düğmeleri dışında)
    # (MX Anywhere 3: 0x52 orta, 0x53 geri, 0x56 ileri, 0xC4 SmartShift; 0xD7 sanal hareket düğmesi)
    usable = sorted(c for c, f in ctrls.items() if f & 0x20 and not f & 0x80 and c not in QUICK_SWITCH_CIDS)
    # 2.1-rc49: "host_switch" = alttaki tek kanal düğmesi (0x00D7) yönlendirilebilir; servis 2.1-rc48'den beri yakalar
    return {"channels": any(ok(c) for c in QUICK_SWITCH_CIDS), "gesture": ok(MOUSE_BUTTON_CIDS["gesture"]),
            "host_switch": ok(HOST_SWITCH_CID), "buttons": usable}


def hardware_summary(cfg, monitors=True):
    """Bu bilgisayarda o an ne var? Alıcılar, Bluetooth cihazları, klavye/fare (rolüyle),
    monitörler (dahili mi, DDC/CI ile okunabiliyor mu), dizüstü mü. Ayar uygulaması bununla
    eksik donanıma bağlı ayarları kapalı gösterir; tanı raporu da bunu yazar."""
    out = {"form_factor": detect_form_factor(), "receivers": [], "bluetooth": [], "devices": [],
           "keyboard": None, "mouse": None, "offline": 0, "monitors": [], "errors": []}
    try:
        recs = find_receivers()
    except Exception as e:
        recs = []
        out["errors"].append(T("alıcılar aranamadı: {0}").format(e))
    out["receivers"] = [{"kind": r["kind"], "pid": "%04X" % r["pid"]} for r in recs]
    bt = cfg.get("bluetooth", True) is not False
    try:
        directs = find_direct() if bt else []
    except Exception as e:
        directs = []
        out["errors"].append(T("Bluetooth cihazları aranamadı: {0}").format(e))
    out["bluetooth"] = [{"name": d.get("name") or "?", "pid": "%04X" % d["pid"]} for d in directs]
    if recs or directs:
        app = None
        try:
            app = App(cfg)
            if app.open_receiver(quiet=True):
                app.scan()
                kb, ms = app.resolve("keyboard"), app.resolve("mouse")
                out["keyboard"] = kb.name if kb else None
                out["mouse"] = ms.name if ms else None
                if ms:
                    out["mouse_buttons"] = mouse_buttons_of(app, ms)
                # 2.1-rc44: başka bilgisayarda daha yeni ortak profil (cihaz hafızasından, yalnız okunur)
                tch = cfg.get("this_channel") or app.detected_channel()
                newer = set()
                for d in (kb, ms):
                    if d is not None and d.fi_change_host and tch:
                        try:
                            newer |= {c for c, _ in app.newer_profiles(app.rx.get_cookies(d), tch)}
                        except (HidppError, OSError):
                            pass
                out["profile_newer"] = sorted(newer)
                out["devices"] = [{"name": d.name, "kind": d.kind_name, "bluetooth": is_direct_slot(d.slot),
                                   "slot": d.slot, "text": str(d)}
                                  for d in sorted(app.devices.values(), key=lambda d: d.slot)]
                if not kb or not ms:
                    out["why_missing"] = app.why_missing()
                lp = getattr(app.rx, "last_probe", {}) or {}
                # alıcıda eşleşmiş ama şu an bağlı olmayan cihaz (diğer bilgisayarda olabilir)
                out["offline"] = sum(1 for sl, r in lp.items() if r == "offline" and not is_direct_slot(sl))
        except BaseException as e:      # App config hatasında SystemExit atar
            out["errors"].append(T("cihazlar okunamadı: {0}").format(e))
        finally:
            try:
                if app and app.rx:
                    app.rx.close()
            except Exception:
                pass
    if monitors and kovmate_monitor is not None:
        try:
            mons, close = kovmate_monitor.get_monitors()
        except Exception as e:
            mons, close = [], (lambda: None)
            out["errors"].append(T("monitörler okunamadı: {0}").format(e))
        try:
            for m in mons:
                e = {"label": m.label() if not m.internal else (m.model or m.mfg or "?"),
                     "serial": m.serial, "connector": m.connector, "internal": bool(m.internal),
                     "position": list(m.position) if m.position else None, "ddc": False,
                     "input": None, "error": None}
                if not m.internal:
                    try:
                        cur = m.get_input()
                        e["ddc"] = True
                        e["input"] = kovmate_monitor.input_name(cur)
                        e["input_code"] = cur & 0xFF
                    except Exception as ex:
                        e["error"] = str(ex)
                out["monitors"].append(e)
        finally:
            try:
                close()
            except Exception:
                pass
    ext = [m for m in out["monitors"] if not m["internal"]]
    out["ready"] = {"keyboard": bool(out["keyboard"]), "mouse": bool(out["mouse"]),
                    "monitors": sum(1 for m in ext if m["ddc"]),
                    "monitors_seen": len(ext), "internal_display": any(m["internal"] for m in out["monitors"])}
    return out


def print_hardware(hw, out=print):
    ff = hw.get("form_factor") or {}
    out(T("Bilgisayar türü (algılanan): {0} ({1})").format(
        {"laptop": T("dizüstü"), "desktop": T("masaüstü")}.get(ff.get("value"), T("bilinmiyor")), ff.get("reason") or "-"))
    out(T("Alıcılar     : {0}").format(", ".join(f"{r['kind']} (046D:{r['pid']})" for r in hw["receivers"]) or "-"))
    out(T("Bluetooth    : {0}").format(", ".join(f"{b['name']} (046D:{b['pid']})" for b in hw["bluetooth"]) or "-"))
    for d in hw.get("devices") or []:
        out("   " + d["text"])
    out(T("Klavye       : {0}").format(hw["keyboard"] or T("YOK")))
    out(T("Fare         : {0}").format(hw["mouse"] or T("YOK")))
    if hw.get("offline"):
        out(T("   alıcıda eşleşmiş ama şu an bağlı olmayan cihaz: {0} (diğer bilgisayarda ya da kapalı)").format(hw["offline"]))
    if hw.get("why_missing"):
        out(T("   (bulunamayanlar: {0})").format(hw["why_missing"]))
    if not hw["monitors"]:
        out(T("Monitörler   : -"))
    for m in hw["monitors"]:
        if m["internal"]:
            st = T("dahili ekran, DDC/CI yok")
        elif m["ddc"]:
            st = T("DDC/CI çalışıyor, giriş: {0}").format(m["input"])
        else:
            st = T("DDC/CI okunamadı: {0}").format(m["error"])
        out(T("Monitör      : {0} [{1}] seri {2}: {3}").format(m["label"], m["connector"], m["serial"] or "-", st))
    for e in hw.get("errors") or []:
        out("!! " + e)


def cmd_hardware(app_cfg_path):
    cfg = load_config(app_cfg_path) if os.path.exists(app_cfg_path) else {}
    print_hardware(hardware_summary(cfg))
    return 0


def _diag_section(title, fn, out):
    import contextlib
    import io
    out.append("")
    out.append("=" * 78)
    out.append("== " + title)
    out.append("=" * 78)
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            r = fn()
        if isinstance(r, str):
            buf.write(r + "\n")
    except BaseException as e:      # bir bölüm bozulsa da rapor sürsün
        import traceback
        buf.write("!! " + T("bu bölüm hata verdi: {0}").format(e) + "\n")
        if not isinstance(e, SystemExit):
            buf.write(traceback.format_exc())
    out.extend(buf.getvalue().rstrip("\n").splitlines())


def _tail_file(path, n):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return "".join(f.readlines()[-n:]).rstrip("\n")
    except OSError as e:
        return T("(okunamadı: {0})").format(e)


def diagnose_report(cfg_path):
    """Tam tanı raporu (metin). Sorunu anlamak için gereken her şey: sürüm, sistem, yollar,
    settings.json, config denetimi, devreye alma, donanım, ekran düzeni, servis, son günlük
    satırları, işlem kaydı, kurulum günlükleri."""
    import datetime
    import platform
    d = os.path.dirname(os.path.abspath(cfg_path))
    out = [T("kovmate tanı raporu"),
           T("Sürüm      : {0}").format(__version__),
           T("Tarih      : {0}").format(datetime.datetime.now().isoformat(timespec="seconds")),
           T("Bilgisayar : {0}").format(socket.gethostname()),
           T("Sistem     : {0}").format(platform.platform()),
           "Python     : %s (%s)" % (sys.version.split()[0], sys.executable)]
    if not IS_WINDOWS:
        out.append(T("Oturum     : {0} / {1}").format(os.environ.get("XDG_SESSION_TYPE", "?"),
                                                    os.environ.get("XDG_CURRENT_DESKTOP", "?")))

    def paths():
        print(T("Program klasörü : {0}").format(app_dir()))
        print(T("Yapılandırma klasörü : {0}").format(d))
        print(T("Yapılandırma    : {0}{1}").format(cfg_path, "" if os.path.exists(cfg_path) else T("  (YOK)")))
        print(T("Günlük klasörü  : {0}").format(logs_dir(d)))
        home = home_of(d)
        print(T("kovmate klasörü : {0}").format(home))
        for root, sub in [(home, "")] + [(os.path.join(home, x), x + "/") for x in (CONFIG_SUBDIR, SETTINGS_SUBDIR, LOGS_DIR)
                                         if os.path.isdir(os.path.join(home, x)) and os.path.join(home, x) != home]:
            try:
                names = sorted(os.listdir(root))
            except OSError:
                continue
            for n in names:
                p = os.path.join(root, n)
                if os.path.isdir(p):
                    try:
                        cnt = len(os.listdir(p))
                    except OSError:
                        cnt = "?"
                    print(f"   {sub}{n}/  ({cnt})")
                else:
                    st = os.stat(p)
                    print(f"   {sub}{n}  {st.st_size} B  {datetime.datetime.fromtimestamp(st.st_mtime):%Y-%m-%d %H:%M}")
        if IS_WINDOWS:
            lnk = win_start_links()[0]
            print(T("Başlat kısayolu : {0}").format(T("var") if os.path.exists(lnk) else T("YOK")))
            print("python-path.txt : " + _tail_file(os.path.join(machine_dir(), "python-path.txt"), 1))

    def settings():
        print(redact_secrets(json.dumps(read_settings(d), ensure_ascii=False, indent=1)))
        print(T("Bu bilgisayarın kaydı: machines.{0}").format(machine_name()))

    def check():
        return config_check(cfg_path, history=False)

    def activation():
        a = activation_state(cfg_path) if os.path.exists(cfg_path) else None
        print(T("Kayıtlı sonuç: {0}").format(json.dumps(a, ensure_ascii=False) if a else "-"))
        if os.path.exists(cfg_path):
            res = hardware_check(load_config(cfg_path))
            print(T("Şimdi denetlenseydi: {0}").format(T("uyuyor") if res["ok"] else T("UYMUYOR")))
            for p in res["problems"]:
                print("   - " + p)
            for w in res["warnings"]:
                print("   ! " + w)

    def hardware():
        cfg = load_config(cfg_path) if os.path.exists(cfg_path) else {}
        hw = hardware_summary(cfg)
        print_hardware(hw)
        if cfg and is_laptop(cfg) != (hw["form_factor"].get("value") == "laptop") and hw["form_factor"].get("value"):
            print(T("!! Yapılandırmadaki bilgisayar türü algılanandan farklı."))
        if hw.get("mouse"):
            # farenin kanal düğmesi yakalanabilir mi? (2.1-rc19 araştırması)
            app = None
            try:
                app = App(cfg or dict(DEFAULTS))
                if app.open_receiver(quiet=True):
                    app.scan()
                    print_mouse_controls(app)
            except BaseException as e:
                print(T("cihazlar okunamadı: {0}").format(e))
            finally:
                try:
                    if app and app.rx:
                        app.rx.close()
                except Exception:
                    pass

    def screens():
        be = make_backend("auto")
        mons = be.monitors()
        print(T("Ekranlar: {0}  (birincil: {1})").format(mons, be.primary_index(mons) if mons else "-"))
        if kovmate_monitor is not None:
            ms, close = kovmate_monitor.get_monitors()
            try:
                for g in kovmate_monitor.mirror_groups(ms):
                    print(T("Çoğalt modu: {0}").format(", ".join(m.serial or m.model or m.connector for m in g)))
            finally:
                close()

    def ddc():
        return display_command(["list"], cfg_path)

    def service():
        return svc_status(cfg_path)

    def linux_extra():
        for a in (["gnome-extensions", "info", "kovmate@local"], ["id"],
                  ["sh", "-c", "ls -l /dev/i2c-* /dev/hidraw* 2>&1 | head -40"],
                  ["sh", "-c", "ls -l /etc/udev/rules.d/*kovmate* /etc/udev/rules.d/*mx-edge* 2>&1"],
                  ["systemctl", "--user", "--no-pager", "status", UNIT_NAME]):
            print("$ " + " ".join(a))
            try:
                r = subprocess.run(a, capture_output=True, text=True, timeout=10)
                print((r.stdout + r.stderr).rstrip())
            except (OSError, subprocess.SubprocessError) as e:
                print("   " + str(e))

    def log_tail():
        p = os.path.join(logs_dir(d), SERVICE_LOG)
        if os.path.exists(p):
            print(_tail_file(p, 300))
        elif not IS_WINDOWS:
            svc_log(300)
        else:
            print(T("(günlük yok)"))

    def activity():
        p = os.path.join(logs_dir(d), ACTIVITY_LOG)
        try:
            lines = open(p, encoding="utf-8").read().splitlines()[-40:]
        except OSError:
            print(T("(işlem günlüğü yok)"))
            return
        for l in lines:
            try:
                e = json.loads(l)
            except ValueError:
                continue
            print(f"{e.get('time')}  {e.get('action')}  {'OK' if e.get('ok') else 'HATA'}  {e.get('detail')}")
            if not e.get("ok") and e.get("output"):
                for ol in str(e["output"]).splitlines()[-15:]:
                    print("      " + ol)

    def installs():
        found = sorted(glob.glob(os.path.join(logs_dir(d), "install*.log")))
        print(T("logs/ içindeki kurulum günlükleri: {0}").format(len(found)))
        if found:
            print(T("Son kurulum günlüğü ({0}):").format(os.path.basename(found[-1])))
            print(_tail_file(found[-1], 80))

    _diag_section(T("Yollar ve dosyalar"), paths, out)
    _diag_section("settings.json", settings, out)
    _diag_section(T("Yapılandırma denetimi (kovmate check)"), check, out)
    _diag_section(T("Devreye alma"), activation, out)
    _diag_section(T("Donanım (alıcı, Bluetooth, klavye, fare, monitörler)"), hardware, out)
    _diag_section(T("Ekran düzeni"), screens, out)
    _diag_section(T("Monitörler (kovmate display list)"), ddc, out)
    _diag_section(T("Servis (kovmate status)"), service, out)
    if not IS_WINDOWS:
        _diag_section(T("Linux: eklenti, izinler, systemd"), linux_extra, out)
    _diag_section(T("Servis günlüğü (son 300 satır)"), log_tail, out)
    _diag_section(T("İşlem günlüğü (son 40)"), activity, out)
    _diag_section(T("Kurulum günlükleri"), installs, out)
    return "\n".join(out) + "\n"


def write_diagnose(cfg_path):
    """Raporu logs/diagnose-<tarih>.txt olarak yazar (son 10 rapor tutulur). Dönüş (yol, metin)."""
    import datetime
    d = os.path.dirname(os.path.abspath(cfg_path))
    text = diagnose_report(cfg_path)
    ld = logs_dir(d)
    os.makedirs(ld, exist_ok=True)
    path = os.path.join(ld, "diagnose-%s.txt" % datetime.datetime.now().strftime("%Y%m%d-%H%M%S"))
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    for old in sorted(glob.glob(os.path.join(ld, "diagnose-*.txt")))[:-10]:
        try:
            os.remove(old)
        except OSError:
            pass
    return path, text


SECRET_SETTINGS = ("clipboard_key",)


def redact_secrets(text):
    """Tanıya giren settings.json'da uçan pano anahtarı gizlenir (paylaşılan tanıdan pano okunamasın)."""
    for k in SECRET_SETTINGS:
        text = re.sub(r'("%s"\s*:\s*)"[^"]*"' % k, r'\1"***"', text)
    return text


def diagnostics_zip(cfg_dir):
    """logs/ klasörü + config dosyaları + settings.json: (dosya adı, zip baytları). Sorun
    bildirirken gönderilecek tek dosya."""
    import datetime
    import io
    import zipfile
    name = "kovmate-diagnostics-%s-%s.zip" % (safe_name(socket.gethostname() or "pc"),
                                              datetime.datetime.now().strftime("%Y%m%d-%H%M"))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        ld = logs_dir(cfg_dir)
        for root, _dirs, files in os.walk(ld):
            for fn in files:
                if fn.endswith(".zip") or fn.startswith(DIAG_MD_PREFIX):
                    continue
                p = os.path.join(root, fn)
                z.write(p, os.path.join(LOGS_DIR, os.path.relpath(p, ld)))
        for fn in sorted(os.listdir(cfg_dir)) if os.path.isdir(cfg_dir) else []:
            if fn.endswith(".toml"):
                z.write(os.path.join(cfg_dir, fn), os.path.join(CONFIG_SUBDIR, fn))
        sd = settings_dir(cfg_dir)
        for fn in (SETTINGS_FILE, SETUP_FILE, "python-path.txt"):
            p = os.path.join(sd, fn)
            if os.path.isfile(p) and fn == SETTINGS_FILE:
                with open(p, encoding="utf-8", errors="replace") as f:
                    z.writestr(os.path.join(SETTINGS_SUBDIR, fn), redact_secrets(f.read()))
            elif os.path.isfile(p):
                z.write(p, os.path.join(SETTINGS_SUBDIR, fn))
    return name, buf.getvalue()


DIAG_MD_PREFIX = "kovmate-diagnostics-"
DIAG_MD_MAX_LINES = 1500          # dosya başına en çok bu kadar son satır
DIAG_MD_MAX_BYTES = 200 * 1024    # dosya başına en çok bu kadar son bayt


def _md_fence(text, lang=""):
    """Metni kod bloğuna koyar; içindeki ``` dizileri bloğu bozmasın diye çit daha uzun olur."""
    import re
    runs = [len(m) for m in re.findall(r"`{3,}", text)]
    fence = "`" * max([3] + [n + 1 for n in runs])
    return "%s%s\n%s\n%s" % (fence, lang, text.rstrip("\n"), fence)


def _md_file_text(path):
    """Dosyanın metni (uzunsa son kısmı) ve kısaltma notu. İkili dosyalar alınmaz."""
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError as e:
        return None, T("(okunamadı: {0})").format(e)
    if b"\0" in data[:4096]:
        return None, T("(ikili dosya, alınmadı: {0} B)").format(len(data))
    note = ""
    total_lines = data.count(b"\n") + (0 if data.endswith(b"\n") or not data else 1)
    if len(data) > DIAG_MD_MAX_BYTES:
        data = data[-DIAG_MD_MAX_BYTES:]
        data = data[data.find(b"\n") + 1:] if b"\n" in data else data
    text = data.decode("utf-8", errors="replace")
    lines = text.splitlines()
    if len(lines) > DIAG_MD_MAX_LINES:
        lines = lines[-DIAG_MD_MAX_LINES:]
    if len(lines) < total_lines:
        note = T("(kısaltıldı: {0} satırın son {1} satırı)").format(total_lines, len(lines))
    return "\n".join(lines), note


def diagnostics_markdown(cfg_path, report=None):
    """Tanı raporu + logs/ + config dosyaları + settings tek Markdown metninde: (dosya adı, metin).
    Zip yükleyemeyen (ör. şirket ağı) kullanıcı bunu kopyalayıp yapıştırabilir (2.1-rc11).
    Zip ile aynı kaynaklar; uzun günlüklerin yalnız son kısmı alınır."""
    import datetime
    d = os.path.dirname(os.path.abspath(cfg_path))
    now = datetime.datetime.now()
    name = "%s%s-%s.md" % (DIAG_MD_PREFIX, safe_name(socket.gethostname() or "pc"), now.strftime("%Y%m%d-%H%M"))
    if report is None:
        report = diagnose_report(cfg_path)
    files = []      # (göreli ad, tam yol, dil)
    ld = logs_dir(d)
    for root, _dirs, fns in os.walk(ld):
        for fn in sorted(fns):
            # zip'ler, eski tanı raporları (yenisi zaten başta) ve eski .md'ler alınmaz
            if fn.endswith(".zip") or fn.startswith("diagnose-") or fn.startswith(DIAG_MD_PREFIX):
                continue
            p = os.path.join(root, fn)
            files.append((LOGS_DIR + "/" + os.path.relpath(p, ld).replace(os.sep, "/"), p, ""))
    for fn in sorted(os.listdir(d)) if os.path.isdir(d) else []:
        if fn.endswith(".toml"):
            files.append((CONFIG_SUBDIR + "/" + fn, os.path.join(d, fn), "toml"))
    sd = settings_dir(d)
    for fn in (SETTINGS_FILE, SETUP_FILE, "python-path.txt"):
        if os.path.isfile(os.path.join(sd, fn)):
            files.append((SETTINGS_SUBDIR + "/" + fn, os.path.join(sd, fn), "json" if fn.endswith(".json") else ""))
    out = ["# " + T("kovmate tanı raporu"), "",
           "- " + T("Sürüm: {0}").format(__version__),
           "- " + T("Bilgisayar: {0}").format(socket.gethostname()),
           "- " + T("Tarih: {0}").format(now.isoformat(timespec="seconds")),
           "", "## " + T("İçindekiler"), "", "1. " + T("Tam tanı"),
           ]
    out += ["%d. `%s`" % (i + 2, rel) for i, (rel, _p, _l) in enumerate(files)]
    out += ["", "## 1. " + T("Tam tanı"), "", _md_fence(report)]
    for i, (rel, p, lang) in enumerate(files):
        text, note = _md_file_text(p)
        if os.path.basename(p) == SETTINGS_FILE:
            text = redact_secrets(text)
        out += ["", "## %d. `%s`" % (i + 2, rel), ""]
        if note:
            out += ["_%s_" % note, ""]
        if text is not None:
            out.append(_md_fence(text, lang))
    return name, "\n".join(out) + "\n"


def write_diagnostics_markdown(cfg_path, report=None):
    """Markdown tanı dosyasını logs/ klasörüne yazar (son 5 tutulur). Dönüş (yol, ad, metin)."""
    d = os.path.dirname(os.path.abspath(cfg_path))
    name, text = diagnostics_markdown(cfg_path, report)
    ld = logs_dir(d)
    os.makedirs(ld, exist_ok=True)
    path = os.path.join(ld, name)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    for old in sorted(glob.glob(os.path.join(ld, DIAG_MD_PREFIX + "*.md")))[:-5]:
        try:
            os.remove(old)
        except OSError:
            pass
    return path, name, text


def cmd_diagnose(args, cfg_path):
    if getattr(args, "brief", None) is not None:
        if kovmate_brief is None:
            print(T("HATA: kovmate_brief.py bulunamadı (programla aynı klasörde olmalı)"))
            return 1
        print(kovmate_brief.report(sys.modules[__name__], cfg_path, args.brief), end="")
        return 0
    path, text = write_diagnose(cfg_path)
    print(text)
    print(T("==> Tanı raporu yazıldı: {0}").format(path))
    if getattr(args, "zip", False):
        d = os.path.dirname(os.path.abspath(cfg_path))
        name, data = diagnostics_zip(d)
        dl = os.path.join(os.path.expanduser("~"), "Downloads")
        target = os.path.join(dl if os.path.isdir(dl) else d, name)
        with open(target, "wb") as f:
            f.write(data)
        print(T("==> Tanı paketi: {0}").format(target))
    if getattr(args, "md", False):
        mpath, _name, _mtext = write_diagnostics_markdown(cfg_path, text)
        print(T("==> Tek dosyalık tanı (Markdown): {0}").format(mpath))
    if not getattr(args, "zip", False) and not getattr(args, "md", False):
        print(T("    Göndermek için {0} klasörünü sıkıştırın ya da: kovmate diagnose --zip  (zip gönderilemiyorsa: --md)").format(logs_dir(os.path.dirname(os.path.abspath(cfg_path)))))
    return 0


def print_mouse_controls(app):
    """Farenin tuş/kontrol listesi (REPROG_V4): kanal (Hızlı Geçiş) düğmesi yönlendirilebiliyor mu?
    2.1-rc19 araştırması (kullanıcı: "klavyedeki switch tusunun yerine mouse'un altindaki tus ile
    yapabilmeliyiz"); düğmenin kodu fareye göre değişebildiği için tümü yazılır."""
    ms = app.resolve("mouse")
    if not ms:
        return
    try:
        fi = app.rx.feature_index(ms.slot, FEAT_REPROG_V4)
        ctrls = app.rx.list_controls(ms.slot, fi) if fi else None
    except HidppError as e:
        print(T('{0}: tuş listesi okunamadı ({1})').format(ms.name, e))
        return
    if not fi or not ctrls:
        print(T('{0}: tuş yönlendirme özelliği (0x1B04) yok.').format(ms.name))
        return
    print(T('{0} (fare): {1} tuş/kontrol (cid:bayrak, * = yönlendirilebilir):').format(ms.name, len(ctrls)))
    print("  " + " ".join(f"0x{c:04X}:{f:02X}" + ("*" if f & 0x20 else "") for c, f in ctrls))


def key_mark(*a):
    """Uygulamadaki Hızlı Geçiş testi kutuları için "##key …" satırı (setup_ui.html keyTest); komut satırında yazılmaz."""
    if os.environ.get("KOVMATE_PROGRESS"):
        print("##key", *a, flush=True)


def listen_quick_keys(app, kb, fi, cids, secs=30):
    """Yakalanamayan Hızlı Geçiş tuşları basılınca klavye haber veriyor mu? Yalnız dinler: tuş işini yapar, klavye
    geçer. İki yol denenir: tuş bildirimi (0x1B04 olay 2) ve kanal değiştirme bildirimi (0x1814 olay 0)."""
    names = {cid: ch for ch, cid in cids.items()}
    on = []
    for ch, cid in cids.items():
        try:
            if app.rx.set_analytics(kb.slot, fi, cid, True) is not None:
                on.append(cid)
        except HidppError as e:
            print(T("  Hızlı Geçiş {0}: bildirim açılamadı ({1})").format(ch, e))
    app.rx.enable_connection_notifications()        # klavyenin ayrıldığı an da görülsün
    here = kb.cur_host + 1
    print(T("\nDİNLEME TESTİ ({0} sn). Tuşlar yakalanamıyor; basıldıklarında klavyenin haber verip vermediğine bakılıyor "
            "(bildirimi açılan tuş: {1}).\nÖnce {2} tuşuna, sonra başka bir bilgisayarın tuşuna basın. Klavye geçecektir, bu beklenen durumdur.")
          .format(secs, len(on), here), flush=True)
    key_mark("wait", secs, here, "listen")
    q, t0, heard, raw = queue.Queue(), time.monotonic(), set(), 0
    app._listen = lambda slot, fidx, func, data: q.put((time.monotonic(), slot, fidx, func, data))
    try:
        while time.monotonic() - t0 < secs:
            try:
                ev = app.events.get_nowait()
                if ev[0] == "conn" and ev[1] == kb.slot:
                    print(T("  {0:.2f} sn: klavye {1}").format(time.monotonic() - t0, T("bağlandı") if ev[2] else T("ayrıldı")), flush=True)
            except queue.Empty:
                pass
            try:
                t, slot, fidx, func, data = q.get(timeout=0.1)
            except queue.Empty:
                continue
            if slot != kb.slot:
                continue
            found = []
            if fidx == fi and func == 2:
                found = [(names[c], data[i + 2]) for i in range(0, min(len(data), 15) - 2, 3)
                         for c in [(data[i] << 8) | data[i + 1]] if c in names]
                for ch, what in found:
                    print(T("  {0:.2f} sn: Hızlı Geçiş {1} bildirimi geldi (olay {2})").format(t - t0, ch, what), flush=True)
            elif kb.fi_change_host and fidx == kb.fi_change_host and func == 0 and len(data) >= 2:
                found = [(data[1] + 1, 0)] if data[1] < 3 else []
                print(T("  {0:.2f} sn: kanal değiştirme bildirimi geldi ({1} -> {2})").format(t - t0, data[0] + 1, data[1] + 1), flush=True)
            for ch, _ in found:
                if ch not in heard:
                    heard.add(ch)
                    key_mark(ch, "heard")
            if raw < 40:
                raw += 1
                print(f"    [{t - t0:.2f}] {fidx:02X}.{func} {data.hex(' ')}", flush=True)
    finally:
        app._listen = None
        key_mark("end")
        for cid in on:
            try:
                app.rx.set_analytics(kb.slot, fi, cid, False)
            except HidppError:
                pass                   # klavye diğer bilgisayarda; ayar kapanınca ya da ayrılınca silinir
    if heard:
        print(T("\nHABER GELİYOR: {0} tuşları duyuldu. Yakalanamıyorlar ama basıldıkları anlaşılıyor.").format(sorted(heard)))
    else:
        print(T("\nKlavyeden hiçbir bildirim gelmedi."))
    return heard


def cmd_check_quick_switch(app, args):
    """Klavyenin Hızlı Geçiş tuşlarının yakalanıp yakalanamadığını dener."""
    if not app.open_receiver():
        return 1
    app.scan()
    print_mouse_controls(app)
    kb = app.resolve("keyboard")
    if not kb:
        # 2.1-rc8: neden ve ne yapılacağı açıkça yazılsın (yalnız fare olan dizüstünde de)
        print(T("Klavye bu bilgisayarda bulunamadı; Hızlı Geçiş tuşları klavyede olduğu için test yapılamadı."))
        found = [str(d) for d in sorted(app.devices.values(), key=lambda d: d.slot)]
        print(T("  Bulunan cihazlar: {0}").format("; ".join(found) if found else "-"))
        print(T("  Bulunamayanlar: {0}").format(app.why_missing()))
        print(T("  Klavye diğer bilgisayardaysa Hızlı Geçiş tuşuyla bu bilgisayara getirip tekrar deneyin. "
                "Bu bilgisayarda klavye hiç kullanılmıyorsa (ör. yalnız Bluetooth fare) bu test gerekmez."))
        return 1
    try:
        fi = app.rx.feature_index(kb.slot, FEAT_REPROG_V4)
        ctrls = app.rx.list_controls(kb.slot, fi) if fi else None
    except HidppError as e:
        print(T('{0}: tuş listesi okunamadı ({1})').format(kb.name, e))
        return 2
    if not fi or not ctrls:
        print(T('{0}: tuş yönlendirme özelliği (0x1B04) yok; quick_switch_mode = "control" kullanılamaz.').format(kb.name))
        return 2
    want = [int(c) for c in app.cfg.get("quick_switch_cids", QUICK_SWITCH_CIDS)][:3]
    avail = dict(ctrls)
    print(T('{0}: {1} tuş/kontrol. Yönlendirilebilenler (cid):').format(kb.name, len(ctrls)))
    print("  " + " ".join(f"0x{c:04X}" for c, f in ctrls if f & 0x20))
    ok_all = True
    for ch, cid in enumerate(want, start=1):
        f = avail.get(cid)
        state = T("yok") if f is None else (T("yönlendirilebilir") if f & 0x20 else T("yönlendirilemez"))
        ok_all &= f is not None and bool(f & 0x20)
        print(T('  Hızlı Geçiş {0} (0x{1:04X}): {2}').format(ch, cid, state))
        if f is None or not f & 0x20:
            key_mark(ch, "no")
    if not ok_all:
        print(T("\nHızlı Geçiş tuşlarının hepsi yakalanamıyor; quick_switch_mode = \"control\" "
              "bu klavyede çalışmaz.\n(Kodlar farklıysa yukarıdaki listeden bulup "
              "quick_switch_cids değerine yazabilirsiniz.)"))
        there = {ch: cid for ch, cid in enumerate(want, start=1) if cid in avail}
        if there or kb.fi_change_host:
            listen_quick_keys(app, kb, fi, there)
        return 2
    if not app.quick_switch_attach(kb):
        print(T("Yönlendirme komutu başarısız oldu."))
        return 2
    here = kb.cur_host + 1
    ek = {1: "'e", 2: "'ye", 3: "'e"}.get(here, "")
    print(T('\nCANLI TEST (20 sn). Önce bu bilgisayarın kendi tuşuna, Hızlı Geçiş {0}{1} basın.\nAlgılanırsa diğer tuşları da deneyin: test sırasında klavye GEÇMEMELİ.\nBir tuş algılanmadan klavye geçerse yakalama çalışmıyor demektir.').format(here, ek))
    key_mark("wait", 20, here)
    seen = set()
    end = time.monotonic() + 20
    try:
        while time.monotonic() < end and len(seen) < 3:
            try:
                ev = app.events.get(timeout=0.2)
            except queue.Empty:
                continue
            if ev[0] == "quick":
                seen.add(ev[1])
                print(T('  Hızlı Geçiş {0} algılandı (klavye yerinde kaldı)').format(ev[1]), flush=True)
                key_mark(ev[1], "ok")
    finally:
        key_mark("end")
        app.quick_switch_release()
    if seen:
        print(T('\nBAŞARILI: {0} tuşları yakalandı. Yapılandırmada quick_switch_mode = "control" kullanabilirsiniz.').format(sorted(seen)))
        return 0
    print(T("\nHiçbir tuş algılanmadı."))
    return 2


def cmd_release_keys(app, args):
    """Hızlı Geçiş tuş yönlendirmesini kaldırır (servis zorla durdurulduysa / kaldırırken)."""
    if not app.open_receiver(quiet=True):
        print(T("Alıcı bulunamadı; yapılacak bir şey yok."))
        return 0
    app.scan()
    kb = app.resolve("keyboard")
    if not kb:
        print(T("Klavye bu bilgisayara bağlı değil; yapılacak bir şey yok."))
        return 0
    try:
        fi = app.rx.feature_index(kb.slot, FEAT_REPROG_V4)
    except HidppError:
        fi = None
    if not fi:
        print(T('{0}: tuş yönlendirme özelliği yok; yapılacak bir şey yok.').format(kb.name))
        return 0
    cids = [int(c) for c in app.cfg.get("quick_switch_cids", QUICK_SWITCH_CIDS)][:3]
    done = 0
    for cid in cids:
        try:
            if app.rx.set_divert(kb.slot, fi, cid, False) is not None:
                done += 1
        except HidppError:
            pass
    print(T('{0}: Hızlı Geçiş tuşları serbest bırakıldı ({1}/{2}).').format(kb.name, done, len(cids)))
    return 0


def cmd_check_follow(app, args):
    """Farenin CHANGE_HOST çerezlerini (3 bilgisayarda klavye takibi için gerekli) dener."""
    if not app.open_receiver():
        return 1
    app.scan()
    ms = app.resolve("mouse")
    if not ms:
        print(T("Fare bu bilgisayara bağlı değil. Fareyi bu bilgisayara getirip tekrar deneyin."))
        return 1
    if not ms.fi_change_host:
        print(T('{0}: CHANGE_HOST özelliği yok.').format(ms.name))
        return 1
    ch = ms.cur_host + 1
    try:
        ck = app.rx.get_cookies(ms)
        if ck is None:
            raise HidppError(0)
        old = ck[ch - 1]
        test = 0x5A if old != 0x5A else 0x5B
        app.rx.set_cookie(ms, ch, test)
        ok = app.rx.get_cookies(ms)[ch - 1] == test
        app.rx.set_cookie(ms, ch, old)
    except (HidppError, IndexError, TypeError):
        ok = False
    if ok:
        print(T('{0}: çerezler destekleniyor.\n3 bilgisayarda klavye takibi, fare yanlış bilgisayara giderse onu doğru bilgisayara aktarabilir.').format(ms.name))
        return 0
    print(T('{0}: çerezler desteklenmiyor.\nKlavye takibi çalışır ama fare her zaman follow_keyboard_target kanalına gider.').format(ms.name))
    return 2


def cmd_cookies(app, args):
    """Cihaz hafızasını (CHANGE_HOST çerezleri) yalnız okur; hiçbir şey yazmaz (2.1-rc23)."""
    if not app.open_receiver():
        return 1
    app.scan()
    seen = read_seen()
    found = False
    for role, label in (("keyboard", T("klavye")), ("mouse", T("fare"))):
        d = app.resolve(role)
        if d is None:
            print(T("{0}: bu bilgisayara bağlı değil").format(label.capitalize()))
            continue
        found = True
        if not d.fi_change_host:
            print(T("{0} ({1}): CHANGE_HOST yok").format(d.name, label))
            continue
        try:
            ck = app.rx.get_cookies(d)
        except (HidppError, OSError):
            ck = None
        if not ck:
            print(T("{0} ({1}): hafıza okunamadı (çerez desteği yok)").format(d.name, label))
            continue
        parts = []
        for i, v in enumerate(ck):
            ch = i + 1
            if v & 0xF0 == App.PROFILE_MARK:
                what = T("kovmate işareti, ortak yapılandırma rev ≡ {0} (mod 16)").format(v & 0x0F)
            elif v & 0xF0 == App.SEEN_MARK:
                what = T("kovmate işareti")
            elif v & 0xF0 == App.SENT_MARK:
                what = T("fare klavyesiz gönderildi (kanal {0}'den)").format(v & 0x0F)
            elif v & 0xF0 == App.FOLLOW_MARK:
                what = T("klavye takibi işareti (kanal {0}'den)").format(v & 0x0F)
            elif v == 0:
                what = T("boş")
            else:
                what = T("başka değer")
            parts.append(T("kanal {0}: 0x{1:02X} {2}").format(ch, v, what))
        print(T("{0} ({1}), şu an kanal {2}:").format(d.name, label, d.cur_host + 1))
        for x in parts:
            print("  " + x)
        if app.profile_rev is not None:
            print("  " + T("bu bilgisayarın ortak yapılandırma rev'i: {0} (≡ {1})").format(app.profile_rev, app.profile_rev & 0x0F))
        for ch, tag in app.newer_profiles(ck, app.cfg.get("this_channel") or d.cur_host + 1):
            print("  " + T("UYARI: kanal {0}'deki bilgisayarda ortak yapılandırma daha yeni görünüyor; dağıtılmamış olabilir").format(ch))
        rem = seen.get(d.name, [])
        print("  " + (T("bu bilgisayarın kaydında görülmüş kanallar: {0}").format(", ".join(map(str, rem))) if rem
                       else T("bu bilgisayarın kaydında görülmüş kanal yok")))
    if found:
        print(T("Cihazı kapatıp açtıktan sonra yeniden okuyun: işaretler duruyorsa hafıza kalıcıdır."))
    return 0 if found else 1


def cmd_switch(app, args):
    if args.channel not in app.active:
        print(T("Kanal {0} kapalı (yapılandırmada channels = {1}).").format(args.channel, app.active))
        return 2
    if not app.open_receiver():
        return 1
    app.scan()
    roles = ("keyboard", "mouse") if args.only is None else (args.only,)
    if not app.switch(args.channel, roles, auto=bool(getattr(args, "auto", False))):
        return 2
    app.confirm_sent()
    switch_default_display(app, args.channel, getattr(args, "display", None))
    return 0


def cmd_key(app, args):
    """`kovmate key N [--what all|devices|monitors]`: Hızlı Geçiş N tuşuna (başka bilgisayardayken) basılmış gibi;
    Ana sayfa › Sık kullanılanlar düğmesi (2.1-rc44, kullanıcı A'yı seçti: düğme = tuş). --what yalnız bu seferlik."""
    ch = args.channel
    if ch not in app.active:
        print(T("Kanal {0} kapalı (yapılandırmada channels = {1}).").format(ch, app.active))
        return 2
    if not app.open_receiver():
        return 1
    app.scan()
    ecfg = dict(app.quick_cfg.get(ch, {}))
    what = getattr(args, "what", None)
    if what:
        mons = [n for n, d in app.displays.defs.items() if ch in d["inputs"]] if app.displays else []
        ecfg = {"devices": [] if what == "monitors" else ["keyboard", "mouse"],
                "displays": mons if what in ("all", "monitors") else None}
        if what == "monitors" and not mons:
            print(T("Kanal {0} bilgisayarına bağlı monitör tanımlı değil.").format(ch))
            return 2
    es_devices = tuple(app.cfg.get("quick_switch_devices", ["keyboard", "mouse"]))
    ok, k_devs, done = app.quick_first_stage(ch, es_devices, ecfg)
    app.confirm_sent()
    if done:
        print(T("Monitörler geçirildi: {0}").format(", ".join(done)))
    if k_devs and not ok:
        return 2
    return 0


def switch_default_display(app, ch, wanted=None):
    """Elle geçişten sonra: kanal ch'yi gösteren hiç monitör yoksa o bilgisayarın birincil
    monitörünü (bilinmiyorsa ch girişi tanımlı ilk monitörü) de oraya geçirir;
    klavye ve fare monitörü olmayan bir bilgisayarda kalmasın. 2.1-rc16'ya kadar koşul "hepsi
    ch'de değilse" idi; biri zaten oradayken başka monitörü de çekiyordu."""
    dm = app.displays
    if not dm:
        return None
    name = dm.default_for(ch, wanted, primary_of(app.cfg, ch))
    if name is None:
        if wanted and wanted != "none":
            LOG.warning(T("Monitör '%s' için kanal %d girişi tanımlı değil; monitör geçirilmedi"), wanted, ch)
        return None
    if any(dm.on_channel(n, ch) for n in dm.defs):
        print(T("Kanal {0} bilgisayarında zaten monitör var; monitör geçirilmedi.").format(ch))
        return None
    if is_laptop(app.cfg, ch):
        # dizüstünün kendi ekranı ekran sayılır (kural seti 2026-12-14)
        print(T("Kanal {0} bilgisayarı dizüstü, kendi ekranı var; monitör geçirilmedi.").format(ch))
        return None
    done = dm.apply({name: ch})
    if done:
        print(T("Monitör de geçirildi: {0}").format(", ".join(done)))
    elif dm.last_same:
        print(T("Monitör zaten kanal {0} girişinde: {1}").format(ch, name))
    else:
        print(T("Monitör ({0}) geçirilemedi; ayrıntı günlükte.").format(name))
    return name


def cmd_where(app, args):
    backend = make_backend(app.cfg.get("backend", "auto"))
    mons = backend.monitors()
    prim = backend.primary_index(mons)
    print(T('Arka uç: {0}\nMonitörler (x, y, genişlik, yükseklik):').format(backend.name))
    for i, m in enumerate(mons):
        tags = []
        if i == prim:
            tags.append("birincil")
        if m == min(mons, key=lambda q: q[0]):
            tags.append("en sol")
        if m == max(mons, key=lambda q: q[0] + q[2]):
            tags.append(T("en sağ"))
        print(f"  [{i}] {m}  {', '.join(tags)}")
    names, area = app.desk_area(mons)
    zones = build_zones_safe(app.cfg["zones"], mons, app.cfg, prim, names, area)
    off = T("  (kanal kapalı, kullanılmıyor)")
    print(T('Etkin kanallar: {0}').format(', '.join(map(str, app.active))))
    print(T("Bölgeler:"))
    for z in zones:
        print(f"  {z}" + (off if z.target is not None and z.target not in app.active else ""))
    hks = parse_hotkeys(app.cfg.get("hotkeys", []), app.cfg)
    if hks:
        print(T("Kısayollar:"))
        for h in hks:
            print(f"  {h.keys:<22} -> {h.describe()}  {h.devices or ''}"
                  + (off if h.target is not None and h.target not in app.active else ""))
    print(T("\nİmleci gezdirin (Ctrl+C ile çıkış)..."))
    last = None
    try:
        while True:
            x, y = backend.pointer()
            hit = next((z.name for z in zones if z.contains(x, y)), "")
            line = T('\r  imleç: {0:6d},{1:6d}   {2:<30}').format(x, y, hit)
            if line != last:
                sys.stdout.write(line)
                sys.stdout.flush()
                last = line
            time.sleep(0.05)
    except KeyboardInterrupt:
        print()
    return 0


def config_language(cfg_path):
    """Bu bilgisayarın dili (settings.json); seçilmemişse "tr"."""
    try:
        if cfg_path:
            return app_settings(os.path.dirname(os.path.abspath(cfg_path)), cfg_path).get("language", "tr")
    except Exception:
        pass
    return "tr"


def _argv_config(argv):
    for i, a in enumerate(argv):
        if a in ("-c", "--config") and i + 1 < len(argv):
            return argv[i + 1]
        if a.startswith("--config="):
            return a.split("=", 1)[1]
    return None


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    for f in (sys.stdout, sys.stderr):      # Windows'ta çıktı dosyaya/boruya giderse cp1254: “→” yazılamayınca durmasın
        if hasattr(f, "reconfigure"):
            f.reconfigure(errors="replace")
    # Dil, yardım metinleri kurulmadan önce belirlenir
    i18n_set_language(config_language(resolve_config_arg(_argv_config(argv))))
    ap = argparse.ArgumentParser(
        prog="kovmate",
        description=T("Klavye, fare ve monitörleri bilgisayarlar arasında geçirir"),
        epilog=T("Servis: status, start, stop, restart, enable, disable, log, check, uninstall · Uygulama: setup"))
    ap.add_argument("-c", "--config", default=None, help=T("yapılandırma klasörü ya da config_<Ad>.toml yolu"))
    ap.add_argument("-v", "--verbose", action="store_true")
    ap.add_argument("--version", action="version", version=f"kovmate v{__version__}")
    ap.add_argument("--log", help=T("günlük dosyası (Windows'ta servis kullanır)"))
    ap.add_argument("--pause", action="store_true", help=T("bitince Enter bekle (kısayollar için)"))
    sub = ap.add_subparsers(dest="cmd", metavar=T("komut"))
    sub.add_parser("status", help=T("servis durumu, sürüm ve son günlük satırları"))
    sub.add_parser("start", help=T("servisi başlat"))
    sub.add_parser("stop", help=T("servisi durdur (Hızlı Geçiş tuşları serbest bırakılır)"))
    sub.add_parser("restart", help=T("yapılandırmayı kontrol edip servisi yeniden başlat"))
    sub.add_parser("enable", help=T("açılışta başlatmayı aç ve servisi başlat"))
    sub.add_parser("disable", help=T("servisi durdur ve açılışta başlatmayı kapat"))
    lp = sub.add_parser("log", help=T("günlüğü göster"))
    lp.add_argument("-n", "--lines", type=int, default=30, help=T("satır sayısı"))
    lp.add_argument("-f", "--follow", action="store_true", help=T("canlı izle (Ctrl+C ile çık)"))
    sub.add_parser("check", help=T("yapılandırmayı doğrula"))
    up = sub.add_parser("uninstall", help=T("kaldır (yapılandırma korunur)"))
    up.add_argument("--purge", action="store_true", help=T("yapılandırmayı da sil"))
    up.add_argument("-y", "--yes", action="store_true", help=T("onay sorma"))
    sub.add_parser("list", help=T("alıcı ve cihazları listele"))
    sp = sub.add_parser("switch", help=T("elle kanal değiştir"))
    sp.add_argument("channel", type=int, choices=[1, 2, 3])
    sp.add_argument("--only", choices=["keyboard", "mouse"])
    sp.add_argument("--display", metavar="NAME|none",
                    help=T("hedefte hiç monitör yoksa geçirilecek monitör (varsayılan: "
                           "o bilgisayarın birincil monitörü; none = monitör geçirme)"))
    kp = sub.add_parser("key", help=T("Hızlı Geçiş N tuşuna basılmış gibi geç (tuşun göreviyle)"))
    kp.add_argument("channel", type=int, choices=[1, 2, 3])
    kp.add_argument("--what", choices=["all", "devices", "monitors"],
                    help=T("yalnız bu seferlik: all = her şey, devices = klavye ve fare, monitors = yalnız monitörler"))
    sub.add_parser("where", help=T("imleç konumu, bölgeler ve kısayollar"))
    sub.add_parser("check-follow", help=T("farenin klavye takibi için not (çerez) desteğini dene"))
    sub.add_parser("cookies", help=T("klavye ve farenin hafızasını (kanal işaretleri) yalnız okur"))
    sub.add_parser("check-quick-switch", help=T("klavyenin Hızlı Geçiş tuşları yakalanabiliyor mu?"))
    sub.add_parser("release-keys", help=T("Hızlı Geçiş tuşlarını serbest bırak"))
    pp = sub.add_parser("pause", help=T("otomatik geçişleri duraklat: pause [dakika] (0 = devam ettirene kadar)"))
    pp.add_argument("minutes", type=int, nargs="?", default=0)
    sub.add_parser("resume", help=T("duraklatılan otomatik geçişleri sürdür"))
    dp = sub.add_parser("display", help=T("monitör girişleri: display list | set | layout <ad> | "
                                        "switch <kanal> [ekran ...] | diag"))
    dp.add_argument("args", nargs=argparse.REMAINDER)
    hp = sub.add_parser("history", help=T("yapılandırma dosyalarının yerel geçmişi"))
    hp.add_argument("args", nargs="*", help=T("[common|config] ya da: show <no>"))
    rp = sub.add_parser("restore", help=T("geçmişteki bir yapılandırmayı geri yükle"))
    rp.add_argument("no", type=int)
    acp = sub.add_parser("activate", help=T("yapılandırmanın bu bilgisayarın donanımına uyduğunu denetleyip "
                                            "devreye al"))
    acp.add_argument("--force", action="store_true", help=T("uymasa da devreye al"))
    dgp = sub.add_parser("diagnose", help=T("tam tanı: her şeyi denetler, raporu logs/ klasörüne yazar"))
    dgp.add_argument("--zip", action="store_true", help=T("logs/ ve yapılandırmayı tek zip dosyasında topla"))
    dgp.add_argument("--md", action="store_true", help=T("raporu, günlükleri ve yapılandırmayı tek Markdown (.md) dosyasında topla (logs/ klasörüne)"))
    dgp.add_argument("--brief", type=int, nargs="?", const=30, metavar=T("DK"), help=T("kısa tanı: bulgular, durum ve son dakikaların günlüğü (varsayılan 30); adlar gizlenir, dosya yazılmaz"))
    sub.add_parser("hardware", help=T("bu bilgisayardaki alıcı, klavye, fare ve monitörler"))
    upp = sub.add_parser("update", help=T("yeni sürümü denetle ve kur (kaynak: kovmate sitesi, HTTP sunucusu ya da paylaşılan klasör)"))
    upp.add_argument("--check", action="store_true", help=T("yalnız denetle, kurma"))
    upp.add_argument("-y", "--yes", action="store_true", help=T("onay sorma"))
    upp.add_argument("--list", action="store_true", help=T("kaynaktaki sürümleri listele"))
    upp.add_argument("--to", metavar=T("SÜRÜM"), help=T("son sürüm yerine kaynaktaki bu sürümü kur (eskisi de olabilir)"))
    upp.add_argument("--source", metavar="internet|shared|URL|" + T("klasör"), help=T("güncelleme kaynağını ayarla: update.json'un bulunduğu yer ya da “internet” (kovmate sitesi)"))
    upp.add_argument("--mode", choices=["manual", "auto"], help=T("manual = elle, auto = düzenli denetle (varsayılan günde bir) ve kendiliğinden kur"))
    upp.add_argument("--auto", action="store_true", help=argparse.SUPPRESS)      # servisin otomatik denetimi
    ic = sub.add_parser("init-config", help="-")       # kurulum yardımcısı; yardımda gösterilmez
    ic.add_argument("--templates", default=None)
    ic.add_argument("--channel", type=int, default=None)
    ic.add_argument("--lang", default=None)
    sub._choices_actions = [a for a in sub._choices_actions if a.dest != "init-config"]
    stp = sub.add_parser("setup", help=T("kovmate uygulamasını tarayıcıda aç (yapılandırmayı görsel düzenle)"))
    stp.add_argument("--no-browser", action="store_true", help=T("tarayıcıyı açma, adresi yaz"))
    stp.add_argument("--port", type=int, default=0, help=T("yerel port (varsayılan: boş bir port)"))
    stp.add_argument("--uninstall", action="store_true", help=T("yalnız kaldırma penceresini aç"))
    sub.add_parser("run", help=T("servisin kendisi (normalde elle çalıştırılmaz)"))
    # --pause komuttan önce ya da sonra yazılabilsin (Başlat menüsü kısayolu ve Uygulamalar
    # listesindeki kaldırma kaydı "restart --pause" / "uninstall --pause" biçiminde çağırır)
    pause = "--pause" in argv
    argv = [a for a in argv if a != "--pause"]
    try:
        args = ap.parse_args(argv)
    except SystemExit:
        if pause:                    # kısayoldan açılan pencere hatayı gösterip hemen kapanmasın
            _pause_prompt()
        raise
    args.pause = pause
    cmd = args.cmd or "status"

    level = logging.DEBUG if args.verbose else (
        logging.WARNING if cmd in MANAGE_COMMANDS or cmd in ("display", "setup", "history", "restore", "activate",
                                                          "diagnose", "hardware", "update")
        else logging.INFO)
    handlers = [logging.StreamHandler()] if sys.stderr else []
    if cmd in ("run", "setup", "status", "log", "diagnose"):
        try:
            migrate_logs(config_base_dir())
        except Exception:
            pass
    # Linux servisi (systemd) journald'a ek olarak logs/service.log'a da yazar (2.1-rc8)
    if cmd == "run" and not IS_WINDOWS and not args.log and os.environ.get("INVOCATION_ID") \
            and os.path.exists(settings_path(config_base_dir())):
        args.log = service_log_path()
    days = log_days(config_base_dir()) if cmd == "run" else None
    if cmd == "run" and days == 0 and not args.verbose:
        handlers = []                # günlük tutulmaz (Sistem → Günlük kaydı)
    if args.log:
        try:                         # v1.x'ten kalan yedek kopya
            os.remove(os.path.splitext(args.log)[0] + ".old.txt")
        except OSError:
            pass
        if days == 0:
            try:
                os.remove(args.log)
            except OSError:
                pass
        else:
            handlers.append(RetentionFileHandler(args.log, days if days is not None else LOG_DAYS_DEFAULT))
    logging.basicConfig(level=level, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=handlers or [logging.NullHandler()])
    if cmd == "init-config":
        return cmd_init_config(args)
    cfg_path = resolve_config_arg(args.config)
    fix_user_bus_env()

    try:
        if cmd in MANAGE_COMMANDS:
            return manage(cmd, args, cfg_path)
        if cmd == "display":
            return display_command(args.args, cfg_path)
        if cmd == "history":
            return cmd_history(args, cfg_path)
        if cmd == "restore":
            return cmd_restore(args, cfg_path)
        if cmd == "activate":
            return cmd_activate(args, cfg_path)
        if cmd == "diagnose":
            return cmd_diagnose(args, cfg_path)
        if cmd == "hardware":
            return cmd_hardware(cfg_path)
        if cmd == "update":
            if kovmate_update is None:
                print(T("HATA: kovmate_update.py bulunamadı (programla aynı klasörde olmalı)"))
                return 1
            return kovmate_update.cmd_update(args, cfg_path)
        if cmd == "pause":
            return cmd_pause(args)
        if cmd == "resume":
            return cmd_resume(args)
        if cmd == "setup":
            # pythonw (Başlat menüsü kısayolu, konsol yok): çıktı gidecek yer yok
            if sys.stdout is None:
                sys.stdout = open(os.devnull, "w", encoding="utf-8")
            if sys.stderr is None:
                sys.stderr = open(os.devnull, "w", encoding="utf-8")
            try:
                import kovmate_setup
            except ImportError:
                print(T("HATA: kovmate_setup.py bulunamadı (programla aynı klasörde olmalı)"))
                return 1
            return kovmate_setup.run(cfg_path, open_browser=not args.no_browser, port=args.port,
                                     page="uninstall" if args.uninstall else None)
        return _device_command(cmd, args, cfg_path)
    except KeyboardInterrupt:
        return 130
    finally:
        if args.pause:
            _pause_prompt()


def _pause_prompt():
    try:
        input(T("\nKapatmak için Enter'a basın"))
    except (EOFError, KeyboardInterrupt):
        pass


def history_check_on_start(cfg_path):
    """Yüklenen config'i yerel geçmişle karşılaştırır, geçmişe ekler; şüpheli durumda bildirir.
    Servisin çalışmasını hiçbir durumda engellemez."""
    if kovmate_history is None:
        return []
    try:
        found = kovmate_history.check_files(cfg_path, record=True, source="servis")
    except Exception as e:  # geçmiş yardımcıdır; hata servisi durdurmasın
        LOG.warning(T("Yapılandırma geçmişi denetlenemedi: %s"), e)
        return []
    for lv, msg in found:
        (LOG.warning if lv == "uyari" else LOG.info)(T("Yapılandırma geçmişi: %s"), msg)
    warns = [m for lv, m in found if lv == "uyari"]
    if warns:
        kovmate_history.notify(T("kovmate: yapılandırma uyarısı"),
                          "\n\n".join(warns) + T("\n\nAyrıntı ve geri alma: kovmate history"))
    return found


def cmd_history(args, cfg_path):
    if kovmate_history is None:
        print(T("HATA: kovmate_history.py bulunamadı (programla aynı klasörde olmalı)"))
        return 1
    hist = kovmate_history.History(cfg_dir=os.path.dirname(os.path.abspath(cfg_path)))
    a = list(args.args or [])
    if a and a[0] == "show":
        e = hist.get(a[1]) if len(a) > 1 and a[1].isdigit() else None
        if not e:
            print(T("Kullanım: kovmate history show <no>"))
            return 1
        sys.stdout.write(hist.text(e))
        return 0
    es = hist.entries(a[0] if a and a[0] in kovmate_history.KINDS else None)
    if not es:
        print(T('Geçmiş boş ({0}).').format(hist.dir))
        return 0
    print(T('Yapılandırma geçmişi ({0}):').format(hist.dir))
    print("  {0:>4}  {1:<26} {2:>4}  {3:<16} {4:<25} {5}".format(
        T("no"), T("dosya"), "rev", T("yazan"), T("tarih"), T("kaynak")))
    for e in es[-40:]:
        rev = e.get("rev") if e.get("stamped") else "-"
        print(f"  {e['id']:>4}  {(e.get('name') or e['kind']):<26} {str(rev):>4}  "
              f"{(e.get('writer') or T('elle')):<16} {(e.get('date') or e['recorded']):<25} "
              f"{e['source']}")
        for f in e.get("findings", []):
            print(f"        {f}")
    print(T("\nİçerik: kovmate history show <no>   Geri yükle: kovmate restore <no>"))
    return 0


def cmd_restore(args, cfg_path):
    if kovmate_history is None:
        print(T("HATA: kovmate_history.py bulunamadı (programla aynı klasörde olmalı)"))
        return 1
    d = os.path.dirname(os.path.abspath(cfg_path))
    hist = kovmate_history.History(cfg_dir=d)
    e = hist.get(args.no)
    if not e:
        print(T('Geçmişte {0} numaralı kayıt yok. Liste: kovmate history').format(args.no))
        return 1
    text = hist.text(e)
    if e["kind"] == "common":
        target = os.path.join(d, SHARED_FILE)
    else:
        ch = kovmate_history.text_channel(text)
        mine = kovmate_history.text_channel(open(cfg_path, encoding="utf-8").read()) if os.path.exists(cfg_path) else None
        # bu bilgisayarın config'i: dosya adı sonradan değişmiş olsa da etkin dosyaya yazılır
        both = open(cfg_path, encoding="utf-8").read() if ch is not None and ch == mine else ""
        if both and config_system(text, e.get("name")) in (None, config_system(both, os.path.basename(cfg_path)) or my_os()):
            target = cfg_path
        else:
            same = [n for n, c in list_configs(d) if c == ch and ch is not None]
            same = [n for n in same if n == e.get("name")] or same       # çift açılışta aynı kanalın iki dosyası olur
            target = os.path.join(d, same[0] if same else (e.get("name") or f"config_{ch}.toml"))
    if os.path.exists(target):
        with open(target, "rb") as f:
            cur = f.read().decode("utf-8-sig")
        hist.record(e["kind"], cur, T("geri yüklemeden önce"), name=os.path.basename(target))
    with open(target, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    hist.record(e["kind"], text, T('geri yükleme ({0})').format(e['id']), name=os.path.basename(target))
    print(T('{0} geri yüklendi (kayıt {1}).').format(target, e['id']))
    rc = config_check(cfg_path, quiet=True) if os.path.exists(cfg_path) else 1
    print(T("Uygulamak için: kovmate restart") if rc == 0 else
          T("UYARI: geri yüklenen yapılandırma denetimden geçmedi: kovmate check"))
    return 0


def clipboard_state_path():
    return os.path.join(machine_dir(), kovmate_clipboard.STATE_FILE) if kovmate_clipboard else None


def this_computer_name(cfg):
    """Bu bilgisayarın config'teki adı (uçan pano kayıtlarında kaynak / alan); yoksa makine adı. Çift açılışta
    çalışan sistem de yazılır: ortak klasörde her sistemin kendi dosyası olur."""
    ch = cfg.get("this_channel")
    for c in cfg.get("computer_defs") or []:
        if ch is not None and c.get("channel") == ch and c.get("name"):
            return str(c["name"]) + (" (%s)" % SYSTEMS[my_os()] if c.get("os") == DUAL_OS else "")
    return machine_name()


def start_presence(cfg):
    """Servis: shared_folder yazılıysa kimlik dosyasını ortak klasöre yazar (ayrı iş parçacığında, servisi bekletmez)."""
    if kovmate_shared is None:
        return None
    folder = kovmate_shared.folder_of(cfg)
    if not folder:
        return None
    return kovmate_shared.Presence(folder, this_computer_name(cfg), machine_dir(), log=LOG).start()


def start_clipboard(cfg, cfg_path):
    """Servis: uçan pano açıksa iş parçacığını başlatır. Pano ya da klasör sorunu servisi durdurmaz."""
    if kovmate_clipboard is None:
        return None
    s = kovmate_clipboard.settings_of(cfg)
    if s["mode"] == "off":
        return None
    for note in kovmate_clipboard.config_notes(cfg):
        LOG.warning(note)
    if not s["folder"]:
        return None
    d = os.path.dirname(os.path.abspath(cfg_path))
    local = local_settings(d)
    try:
        cb = kovmate_clipboard.system_clipboard()
    except kovmate_clipboard.ClipError as e:
        LOG.warning(T("Uçan pano kapalı: %s"), e)
        return None
    except Exception as e:  # beklenmedik: servis yine çalışsın
        LOG.warning(T("Uçan pano kapalı: %s"), e)
        return None
    fc = kovmate_clipboard.FlyingClipboard(cfg, this_computer_name(cfg), clipboard=cb,
                                           key=kovmate_clipboard.load_key(local),
                                           key_fn=lambda: kovmate_clipboard.load_key(local_settings(d)),
                                           state_path=clipboard_state_path())
    fc.start()
    return fc


def _device_command(cmd, args, cfg_path):
    # list config'siz de çalışır (kurulumda config yokken): "bölge tanımlı değil" uyarısı gereksiz
    cfg = load_config(cfg_path if cmd != "list" or os.path.exists(cfg_path) else None)
    app = App(cfg)
    owns_pid = False
    try:
        if cmd == "list":
            return cmd_list(app, args)
        if cmd == "switch":
            return cmd_switch(app, args)
        if cmd == "key":
            return cmd_key(app, args)
        if cmd == "where":
            return cmd_where(app, args)
        if cmd == "check-follow":
            return cmd_check_follow(app, args)
        if cmd == "cookies":
            return cmd_cookies(app, args)
        if cmd == "check-quick-switch":
            return cmd_check_quick_switch(app, args)
        if cmd == "release-keys":
            return cmd_release_keys(app, args)
        # --- run: servisin kendisi ---
        other = service_pid()
        if other and other != os.getpid():
            LOG.error(T("Servis zaten çalışıyor (PID %d). Önce durdurun: kovmate stop"), other)
            return 1
        try:
            os.makedirs(machine_dir(), exist_ok=True)
            if os.path.exists(stop_path()):
                os.remove(stop_path())
            if clear_pause():
                LOG.info(T("Servis yeniden başladı; duraklatma kaldırıldı"))
            with open(pid_path(), "w") as f:
                f.write(str(os.getpid()))
            owns_pid = True
        except OSError as e:
            LOG.warning(T("PID dosyası yazılamadı: %s"), e)
        app.stop_file = stop_path()
        blk = activation_blocked(cfg_path, cfg=cfg)
        if blk:
            print_activation(blk, out=LOG.error)
            LOG.error(T("Servis geçiş yapmadan kapanıyor."))
            return 0
        history_check_on_start(cfg_path)
        if not IS_WINDOWS:
            # systemctl stop -> SIGTERM: Hızlı Geçiş tuşlarını serbest bırakarak çık
            import signal
            signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
        # Windows'ta servis pythonw ile çalışır, stderr yoktur: beklenmedik hatalar da
        # günlük dosyasına yazılsın
        if hasattr(threading, "excepthook"):
            threading.excepthook = lambda a: LOG.error(
                T("İş parçacığı %s hatayla durdu"), a.thread.name if a.thread else "?",
                exc_info=(a.exc_type, a.exc_value, a.exc_traceback))
        if kovmate_update is not None:
            kovmate_update.start_daily(cfg_path)
        app.start_clip = lambda: start_clipboard(cfg, cfg_path)
        app.presence = start_presence(cfg)
        try:
            app.run()
        except Exception:
            LOG.exception(T("Servis beklenmedik bir hatayla durdu"))
            raise
        return 0
    finally:
        app.shutdown()
        if owns_pid and read_pid() == os.getpid():
            try:
                os.remove(pid_path())
            except OSError:
                pass


if __name__ == "__main__":
    sys.exit(main())
