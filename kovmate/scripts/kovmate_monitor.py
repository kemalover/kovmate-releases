#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
mx-monitor (deneme sürümü)
==========================
Monitörlerin giriş kaynağını (DisplayPort / HDMI / USB-C ...) DDC/CI üzerinden
değiştirir: VESA MCCS, VCP kodu 0x60 "Input Source". Ek paket gerektirmez.

  Windows : sistemdeki dxva2.dll (ControlMyMonitor'ın kullandığı API ile aynı)
  Linux   : /dev/i2c-* üzerinden doğrudan DDC/CI (ddcutil gerekmez)

Komutlar:
  list                     monitörler, şu anki giriş, desteklenen girişler
  get   <monitör>          şu anki giriş
  set   <monitör> <giriş>  girişi değiştir; birden çok çift verilebilir:
                           set 1 hdmi1 2 hdmi1
  caps  <monitör>          ham capabilities metni (desteklenen VCP kodları)

<monitör>: sıra numarası (1, 2 ...), bağlantı adı (Linux: DP-1, HDMI-A-1;
           Windows: DISPLAY1), model veya seri numarasının bir parçası, ya da "all".
<giriş>  : dp1, dp2, hdmi1, hdmi2, usbc, dvi1, vga1 ... ya da ham değer (0x11, 17).

Bu dosya ileride kovmate'e katılacak şekilde yazıldı (Python 3.8+).
Lisans: MIT.
"""

import argparse
import glob
import os
import re
import sys
import time

try:
    from kovmate_i18n import T  # dil (Türkçe / İngilizce)
except ImportError:  # pragma: no cover
    def T(text):
        return text


IS_WINDOWS = os.name == "nt"
VCP_INPUT = 0x60
VCP_BRIGHTNESS = 0x10

# MCCS 2.2a VCP 0x60 değerleri (bazı üreticiler farklı değer kullanır; ham değer de verilebilir)
INPUT_NAMES = {
    0x01: "VGA-1", 0x02: "VGA-2", 0x03: "DVI-1", 0x04: "DVI-2",
    0x05: "Composite-1", 0x06: "Composite-2", 0x07: "S-Video-1", 0x08: "S-Video-2",
    0x09: "Tuner-1", 0x0A: "Tuner-2", 0x0B: "Tuner-3",
    0x0C: "Component-1", 0x0D: "Component-2", 0x0E: "Component-3",
    0x0F: "DisplayPort-1", 0x10: "DisplayPort-2", 0x11: "HDMI-1", 0x12: "HDMI-2",
    0x1B: "USB-C",
}
INPUT_ALIASES = {
    "vga": 0x01, "vga1": 0x01, "vga2": 0x02, "dvi": 0x03, "dvi1": 0x03, "dvi2": 0x04,
    "dp": 0x0F, "dp1": 0x0F, "dp2": 0x10, "displayport": 0x0F, "displayport1": 0x0F,
    "displayport2": 0x10, "hdmi": 0x11, "hdmi1": 0x11, "hdmi2": 0x12,
    "usbc": 0x1B, "usb-c": 0x1B, "typec": 0x1B,
}


class DDCError(Exception):
    pass


def parse_input(text):
    """'hdmi1' / 'HDMI-1' / '0x11' / '17' -> 0x11"""
    t = str(text).strip().lower().replace("_", "").replace(" ", "")
    if t in INPUT_ALIASES:
        return INPUT_ALIASES[t]
    for v, n in INPUT_NAMES.items():
        if t == n.lower().replace("-", "") or t == n.lower():
            return v
    try:
        v = int(t, 0)
    except ValueError:
        raise ValueError(T('bilinmeyen giriş: {0!r} (ör. dp1, dp2, hdmi1, hdmi2, usbc, 0x11)').format(text))
    if not 0 <= v <= 0xFFFF:
        raise ValueError(T('giriş değeri aralık dışı: {0!r}').format(text))
    return v


def same_input(cur, value):
    """Bazı monitörler değeri iki bayta yazar (0x0F0F); karşılaştırmada alt bayt esas."""
    return cur is not None and (cur & 0xFF) == (value & 0xFF)


def input_name(v):
    if v is None:
        return "?"
    # Bazı monitörler (ör. Dell U3821DW) değeri iki bayta yazar: 0x0F0F, 0x1111
    lo = v & 0xFF
    name = INPUT_NAMES.get(lo, f"0x{lo:02X}")
    return name if v <= 0xFF else f"{name} (ham 0x{v:04X})"


# ---------------------------------------------------------------------------
# EDID ve capabilities çözümleme
# ---------------------------------------------------------------------------

def parse_edid(edid):
    """{'mfg': 'DEL', 'product': 0x41A2, 'serial': '...', 'name': 'DELL U2723QE'}"""
    info = {"mfg": "", "product": 0, "serial": "", "name": ""}
    if not edid or len(edid) < 128 or edid[0:8] != b"\x00\xff\xff\xff\xff\xff\xff\x00":
        return info
    m = (edid[8] << 8) | edid[9]
    info["mfg"] = "".join(chr(((m >> s) & 0x1F) + 64) for s in (10, 5, 0))
    info["product"] = edid[10] | (edid[11] << 8)
    sn = edid[12] | (edid[13] << 8) | (edid[14] << 16) | (edid[15] << 24)
    for off in (54, 72, 90, 108):
        d = edid[off:off + 18]
        if d[0:3] == b"\x00\x00\x00":
            text = d[5:18].split(b"\n")[0].decode("cp437", "replace").strip()
            if d[3] == 0xFC:
                info["name"] = text
            elif d[3] == 0xFF:
                info["serial"] = text
    if not info["serial"] and sn:
        info["serial"] = str(sn)
    return info


def _caps_section(caps, key):
    """capabilities metninde 'key(' ile başlayan bölümün içini döndürür (iç içe parantezli)."""
    low = caps.lower()
    i = low.find(key.lower() + "(")
    while i > 0 and (low[i - 1].isalnum()):
        i = low.find(key.lower() + "(", i + 1)
    if i < 0:
        return None
    i += len(key) + 1
    depth, j = 1, i
    while j < len(caps) and depth:
        if caps[j] == "(":
            depth += 1
        elif caps[j] == ")":
            depth -= 1
        j += 1
    return caps[i:j - 1]


def caps_inputs(caps):
    """capabilities metninden VCP 0x60 için desteklenen giriş değerleri."""
    vcp = _caps_section(caps or "", "vcp")
    if vcp is None:
        return []
    i = 0
    s = vcp.replace("\n", " ")
    while i < len(s):
        if s[i].isspace():
            i += 1
            continue
        j = i
        while j < len(s) and not s[j].isspace() and s[j] != "(":
            j += 1
        code = s[i:j]
        while j < len(s) and s[j] == " ":       # "60 (0F 11)" biçimi
            j += 1
        if j < len(s) and s[j] == "(":
            depth, k = 1, j + 1
            while k < len(s) and depth:
                depth += {"(": 1, ")": -1}.get(s[k], 0)
                k += 1
            if code.upper() == "60":
                out = []
                for t in s[j + 1:k - 1].split():
                    try:
                        out.append(int(t, 16))
                    except ValueError:
                        pass
                return out
            i = k
        else:
            i = j
    return []


def caps_model(caps):
    m = _caps_section(caps or "", "model")
    return m.strip() if m else ""


# ---------------------------------------------------------------------------
# Linux: /dev/i2c-* üzerinden DDC/CI
# ---------------------------------------------------------------------------

I2C_SLAVE, I2C_SLAVE_FORCE = 0x0703, 0x0706
DDC_ADDR = 0x37


class LinuxI2C:
    def __init__(self, bus):
        import fcntl
        self.path = f"/dev/i2c-{bus}"
        try:
            self.fd = os.open(self.path, os.O_RDWR)
        except PermissionError:
            raise DDCError(T("{0} için izin yok. Bir kez kurulum gerekiyor: 'sudo python3 kovmate_monitor.py setup-linux' (README'ye bakın)").format(self.path))
        except FileNotFoundError:
            raise DDCError(T("{0} yok ('sudo modprobe i2c-dev' gerekli olabilir)").format(self.path))
        try:
            fcntl.ioctl(self.fd, I2C_SLAVE, DDC_ADDR)
        except OSError:
            fcntl.ioctl(self.fd, I2C_SLAVE_FORCE, DDC_ADDR)   # ddcci çekirdek sürücüsü tutuyorsa

    def write(self, data):
        os.write(self.fd, bytes(data))

    def read(self, n):
        return os.read(self.fd, n)

    def close(self):
        try:
            os.close(self.fd)
        except OSError:
            pass


class DDC:
    """DDC/CI protokolü (VESA DDC/CI 1.1). io: write(bytes), read(n) yapan nesne."""
    WAIT_WRITE = 0.05     # komut sonrası bekleme (ddcutil ile aynı)
    WAIT_READ = 0.04

    def __init__(self, io):
        self.io = io

    @staticmethod
    def _xor(data, start):
        c = start
        for b in data:
            c ^= b
        return c

    def _send(self, payload):
        msg = bytes([0x51, 0x80 | len(payload)]) + bytes(payload)
        self.io.write(msg + bytes([self._xor(msg, 0x6E)]))

    def _reply(self, n):
        r = self.io.read(n)
        if len(r) < 3 or r[0] != 0x6E:
            raise DDCError(T("geçersiz yanıt"))
        ln = r[1] & 0x7F
        if ln == 0:
            raise DDCError(T("monitör meşgul (boş yanıt)"))
        body = r[:2 + ln + 1]
        if len(body) < 2 + ln + 1 or self._xor(body[:-1], 0x50) != body[-1]:
            raise DDCError(T("yanıt sağlama toplamı hatalı"))
        return body[2:-1]

    def get_vcp(self, code, retries=3):
        err = None
        for _ in range(retries):
            try:
                self._send([0x01, code])
                time.sleep(self.WAIT_READ)
                d = self._reply(11)
                if len(d) < 8 or d[0] != 0x02 or d[2] != code:
                    raise DDCError(T("beklenmeyen yanıt"))
                if d[1] != 0:
                    raise DDCError(T('VCP 0x{0:02X} desteklenmiyor').format(code))
                return (d[6] << 8) | d[7], (d[4] << 8) | d[5]     # şu anki, en büyük
            except (DDCError, OSError) as e:
                err = e
                time.sleep(self.WAIT_WRITE)
        raise DDCError(T('VCP 0x{0:02X} okunamadı: {1}').format(code, err))

    def set_vcp(self, code, value):
        self._send([0x03, code, (value >> 8) & 0xFF, value & 0xFF])
        time.sleep(self.WAIT_WRITE)

    def capabilities(self):
        out, off, fails = b"", 0, 0
        while off < 8192:
            try:
                self._send([0xF3, off >> 8, off & 0xFF])
                time.sleep(self.WAIT_WRITE)
                d = self._reply(40)
                if d[0] != 0xE3 or ((d[1] << 8) | d[2]) != off:
                    raise DDCError(T("beklenmeyen capabilities yanıtı"))
            except (DDCError, OSError):
                fails += 1
                if fails > 4:
                    break
                continue
            chunk = d[3:]
            if not chunk:
                break
            out += chunk
            off += len(chunk)
        return out.split(b"\x00")[0].decode("ascii", "replace")


class Monitor:
    """Ortak monitör bilgisi. Alt sınıflar get_input/set_input/capabilities sağlar."""
    def __init__(self):
        self.index = 0
        self.connector = ""     # Linux: DP-1 / HDMI-A-1, Windows: DISPLAY1
        self.mfg = self.serial = self.model = ""
        self.connected = True
        self.position = None    # (x, y, w, h) biliniyorsa
        # masaüstünde gösterdiği ekranın kimliği: aynı kimlikteki monitörler "çoğalt" (aynı
        # görüntü) modundadır. None: bilinmiyor ya da masaüstünde etkin değil
        self.desk_key = None
        # dizüstünün kendi (dahili) ekranı: DDC/CI ile girişi değiştirilemez (2.1-rc8)
        self.internal = False
        self.note = ""
        self._caps = None

    def switch_input(self, value, force=False):
        """Girişi değiştirir; monitör zaten o girişteyse komut göndermez.
        Dönüş: True gönderildi, False zaten o girişteydi. Okuma başarısızsa yine gönderir."""
        if not force:
            try:
                if same_input(self.get_input(), value):
                    return False
            except (DDCError, OSError):
                pass
        self.set_input(value)
        return True

    def blink(self, seconds=2.0):
        """Parlaklığı kısa süre değiştirip eski değerine döndürür: kullanıcı masada hangi monitör olduğunu görür.
        Parlak ekran kısılır, zaten kısık olan açılır. Monitör komutu uygulamadıysa False."""
        cur, top = self.get_vcp(VCP_BRIGHTNESS)
        value = top // 20 if cur * 10 > top * 3 else top
        try:
            self.set_vcp(VCP_BRIGHTNESS, value)
            time.sleep(seconds)
            return self.get_vcp(VCP_BRIGHTNESS)[0] != cur
        finally:
            for _ in range(3):
                try:
                    self.set_vcp(VCP_BRIGHTNESS, cur)
                    if self.get_vcp(VCP_BRIGHTNESS)[0] == cur:
                        break
                except (DDCError, OSError):
                    time.sleep(0.2)

    def caps(self):
        if self._caps is None:
            try:
                self._caps = self.capabilities()
            except DDCError:
                self._caps = ""
        return self._caps

    def label(self):
        name = self.model or caps_model(self.caps()) or "?"
        return f"{self.mfg} {name}".strip()

    def matches(self, sel):
        s = str(sel).strip().lower()
        if s == str(self.index):
            return True
        return any(s and s in x.lower() for x in (self.connector, self.model, self.serial,
                                                  self.label()) if x)


class LinuxMonitor(Monitor):
    def __init__(self, bus, conn_dir=None, edid=None):
        super().__init__()
        self.bus = bus
        self.connector = f"i2c-{bus}"
        if conn_dir:
            base = os.path.basename(conn_dir)              # card1-DP-1
            self.connector = base.split("-", 1)[1] if "-" in base else base
            try:
                with open(os.path.join(conn_dir, "status")) as f:
                    self.connected = f.read().strip() == "connected"
            except OSError:
                pass
            if edid is None:
                try:
                    with open(os.path.join(conn_dir, "edid"), "rb") as f:
                        edid = f.read()
                except OSError:
                    edid = b""
        e = parse_edid(edid or b"")
        self.mfg, self.model, self.serial = e["mfg"], e["name"], e["serial"]
        self.internal = is_internal_connector(self.connector)

    def _ddc(self):
        return DDC(LinuxI2C(self.bus))

    def get_vcp(self, code):
        d = self._ddc()
        try:
            return d.get_vcp(code)
        finally:
            d.io.close()

    def set_vcp(self, code, value):
        d = self._ddc()
        try:
            d.set_vcp(code, value)
        finally:
            d.io.close()

    def get_input(self):
        return self.get_vcp(VCP_INPUT)[0]

    def set_input(self, value):
        self.set_vcp(VCP_INPUT, value)

    def capabilities(self):
        d = self._ddc()
        try:
            return d.capabilities()
        finally:
            d.io.close()


INTERNAL_CONNECTORS = ("edp", "lvds", "dsi")


def is_internal_connector(name):
    """Linux bağlantı adı dahili panel mi (eDP-1, LVDS-1, DSI-1)?"""
    n = str(name or "").lower()
    return any(n.startswith(p) for p in INTERNAL_CONNECTORS)


def _read(path, default=""):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return default


def i2c_bus_info(n, sysdir="/sys/class/i2c-dev"):
    """(ad, ekran kartına ait mi). Ekran kartı dışındaki hatlara (ör. anakart SMBus, RAM)
    hiç dokunulmaz; ddcutil'in udev kuralıyla aynı ölçüt: PCI sınıfı 0x0300xx / 0x0380xx."""
    base = os.path.join(sysdir, f"i2c-{n}")
    name = _read(os.path.join(base, "name"))
    d = os.path.realpath(os.path.join(base, "device"))
    for _ in range(12):
        cls = _read(os.path.join(d, "class"))
        if cls.startswith(("0x0300", "0x0380")):
            return name, True
        parent = os.path.dirname(d)
        if parent == d or not parent.startswith("/sys"):
            break
        d = parent
    return name, False


def read_edid_i2c(bus):
    """EDID'i I2C üzerinden (adres 0x50) okur; okunamazsa b''."""
    import fcntl
    try:
        fd = os.open(f"/dev/i2c-{bus}", os.O_RDWR)
    except OSError:
        return b""
    try:
        try:
            fcntl.ioctl(fd, I2C_SLAVE, 0x50)
        except OSError:
            fcntl.ioctl(fd, I2C_SLAVE_FORCE, 0x50)
        os.write(fd, b"\x00")
        return os.read(fd, 128)
    except OSError:
        return b""
    finally:
        os.close(fd)


def _bus_num(path):
    t = os.path.basename(path)
    return int(t[4:]) if t.startswith("i2c-") and t[4:].isdigit() else None


def linux_monitors(drm="/sys/class/drm", dev="/dev"):
    mons, seen = [], set()
    # 1) /sys/class/drm bağlantıları (Intel, AMD, nouveau): bağlantı adı bilinir (DP-1 ...)
    for conn in sorted(glob.glob(os.path.join(drm, "card*-*"))):
        bus = None
        ddc = os.path.join(conn, "ddc")
        if os.path.exists(ddc):                            # HDMI / DVI / VGA
            bus = _bus_num(os.path.realpath(ddc))
        else:                                              # DisplayPort: AUX kanalı
            aux = sorted(glob.glob(os.path.join(conn, "i2c-*")))
            if aux:
                bus = _bus_num(aux[0])
        if bus is None:
            continue
        m = LinuxMonitor(bus, conn_dir=conn)
        if not m.model:                                    # sysfs EDID'i boşsa hattan oku
            e = read_edid_i2c(bus)
            if e:
                m = LinuxMonitor(bus, conn_dir=conn, edid=e)
        if not m.connected and not m.model:
            continue                                       # hiç takılmamış bağlantı
        seen.add(bus)
        mons.append(m)
    # 2) bağlantıya bağlanmamış ekran kartı I2C hatları (ör. NVIDIA sürücüsü): EDID varsa monitör
    for path in sorted(glob.glob(os.path.join(dev, "i2c-*")), key=lambda p: _bus_num(p) or 0):
        n = _bus_num(path)
        if n is None or n in seen or not i2c_bus_info(n)[1]:
            continue
        e = read_edid_i2c(n)
        if parse_edid(e)["mfg"]:
            seen.add(n)
            mons.append(LinuxMonitor(n, edid=e))
    return mons


def linux_diag():
    """Monitör bulunamazsa gönderilecek tanı bilgisi."""
    print(T("== Ekran kartları"))
    for card in sorted(glob.glob("/sys/class/drm/card[0-9]")):
        drv = os.path.basename(os.path.realpath(os.path.join(card, "device", "driver")))
        print(T('  {0}: sürücü {1}, PCI {2}').format(os.path.basename(card), drv, _read(os.path.join(card, 'device', 'vendor'))))
    print(T("== Bağlantılar (/sys/class/drm)"))
    for conn in sorted(glob.glob("/sys/class/drm/card*-*")):
        ddc = os.path.join(conn, "ddc")
        aux = sorted(glob.glob(os.path.join(conn, "i2c-*")))
        bus = (os.path.basename(os.path.realpath(ddc)) if os.path.exists(ddc)
               else (os.path.basename(aux[0]) if aux else "-"))
        try:
            with open(os.path.join(conn, "edid"), "rb") as f:
                e = parse_edid(f.read())
        except OSError:
            e = parse_edid(b"")
        print(T('  {0}: {1}, i2c: {2}, EDID: {3}').format(os.path.basename(conn), _read(os.path.join(conn, 'status'), '?'), bus, (e['mfg'] + ' ' + e['name']).strip() or '-'))
    print(T("== I2C hatları"))
    print(T('  i2c-dev modülü: {0}').format(T('yüklü') if os.path.isdir('/sys/class/i2c-dev') else T('YÜKLÜ DEĞİL')))
    for path in sorted(glob.glob("/dev/i2c-*"), key=lambda p: _bus_num(p) or 0):
        n = _bus_num(path)
        if n is None:
            continue
        name, video = i2c_bus_info(n)
        rw = os.access(path, os.R_OK | os.W_OK)
        line = T('  {0}: {1!r}, ekran kartı: {2}, erişim: {3}').format(path, name, 'evet' if video else T('hayır'), T('var') if rw else T('YOK'))
        if video and rw:
            e = parse_edid(read_edid_i2c(n))
            line += f", EDID: {(e['mfg'] + ' ' + e['name']).strip() or '-'}"
            if e["mfg"]:
                try:
                    v = DDC(LinuxI2C(n)).get_vcp(VCP_INPUT)[0]
                    line += T(', DDC/CI: var (giriş {0})').format(input_name(v))
                except DDCError as ex:
                    line += T(', DDC/CI: yanıt yok ({0})').format(ex)
        print(line)
    return 0


# ---------------------------------------------------------------------------
# Windows: dxva2.dll (Monitor Configuration API)
# ---------------------------------------------------------------------------

class WindowsMonitor(Monitor):
    def __init__(self, api, handle, desc):
        super().__init__()
        self.api, self.handle = api, handle
        self.model = desc if desc and "generic" not in desc.lower() else ""

    def get_vcp(self, code):
        return self.api.get_vcp(self.handle, code)

    def set_vcp(self, code, value):
        self.api.set_vcp(self.handle, code, value)

    def get_input(self):
        return self.get_vcp(VCP_INPUT)[0]

    def set_input(self, value):
        self.set_vcp(VCP_INPUT, value)

    def capabilities(self):
        return self.api.capabilities(self.handle)


class WinAPI:
    """dxva2 + user32 + kayıt defteri (EDID) sarmalayıcısı."""

    def __init__(self):
        import ctypes
        from ctypes import wintypes as wt
        self.c, self.wt = ctypes, wt
        self.dxva2 = ctypes.WinDLL("dxva2", use_last_error=True)
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)

        class PHYSICAL_MONITOR(ctypes.Structure):
            _fields_ = [("hPhysicalMonitor", wt.HANDLE),
                        ("szPhysicalMonitorDescription", ctypes.c_wchar * 128)]

        class MONITORINFOEXW(ctypes.Structure):
            _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", wt.RECT), ("rcWork", wt.RECT),
                        ("dwFlags", wt.DWORD), ("szDevice", ctypes.c_wchar * 32)]

        class DISPLAY_DEVICEW(ctypes.Structure):
            _fields_ = [("cb", wt.DWORD), ("DeviceName", ctypes.c_wchar * 32),
                        ("DeviceString", ctypes.c_wchar * 128), ("StateFlags", wt.DWORD),
                        ("DeviceID", ctypes.c_wchar * 128), ("DeviceKey", ctypes.c_wchar * 128)]

        self.PM, self.MI, self.DD = PHYSICAL_MONITOR, MONITORINFOEXW, DISPLAY_DEVICEW
        self._owned = []

        # 64-bit Windows'ta tanıtıcılar kırpılmasın diye tüm imzalar açıkça tanımlanır
        P, D, H = ctypes.POINTER, wt.DWORD, wt.HANDLE
        dx, u = self.dxva2, self.user32
        sigs = [
            (dx.GetNumberOfPhysicalMonitorsFromHMONITOR, [wt.HMONITOR, P(D)]),
            (dx.GetPhysicalMonitorsFromHMONITOR, [wt.HMONITOR, D, P(PHYSICAL_MONITOR)]),
            (dx.DestroyPhysicalMonitors, [D, P(PHYSICAL_MONITOR)]),
            (dx.GetVCPFeatureAndVCPFeatureReply, [H, wt.BYTE, P(D), P(D), P(D)]),
            (dx.SetVCPFeature, [H, wt.BYTE, D]),
            (dx.GetCapabilitiesStringLength, [H, P(D)]),
            (dx.CapabilitiesRequestAndCapabilitiesReply, [H, ctypes.c_char_p, D]),
            (u.GetMonitorInfoW, [wt.HMONITOR, P(MONITORINFOEXW)]),
            (u.EnumDisplayDevicesW, [wt.LPCWSTR, D, P(DISPLAY_DEVICEW), D]),
        ]
        for fn, args in sigs:
            fn.argtypes, fn.restype = args, wt.BOOL
        self.ENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HMONITOR, wt.HDC, P(wt.RECT), wt.LPARAM)
        u.EnumDisplayMonitors.argtypes = [wt.HDC, P(wt.RECT), self.ENUMPROC, wt.LPARAM]
        u.EnumDisplayMonitors.restype = wt.BOOL

    def _err(self, what):
        raise DDCError(T('{0} başarısız (Windows hata {1})').format(what, self.c.get_last_error()))

    def get_vcp(self, h, code):
        c, wt = self.c, self.wt
        cur, mx, typ = wt.DWORD(), wt.DWORD(), wt.DWORD()
        for _ in range(3):
            if self.dxva2.GetVCPFeatureAndVCPFeatureReply(h, code, c.byref(typ),
                                                         c.byref(cur), c.byref(mx)):
                return cur.value, mx.value
            time.sleep(0.05)
        self._err(f"VCP 0x{code:02X} okuma")

    def set_vcp(self, h, code, value):
        if not self.dxva2.SetVCPFeature(h, code, value):
            self._err(f"VCP 0x{code:02X} yazma")

    def capabilities(self, h):
        c, wt = self.c, self.wt
        n = wt.DWORD()
        if not self.dxva2.GetCapabilitiesStringLength(h, c.byref(n)):
            self._err(T("capabilities uzunluğu"))
        buf = c.create_string_buffer(n.value)
        if not self.dxva2.CapabilitiesRequestAndCapabilitiesReply(h, buf, n):
            self._err("capabilities okuma")
        return buf.value.decode("ascii", "replace")

    def _edid_for(self, device_name, index=0):
        """\\\\.\\DISPLAY1 altındaki index'inci monitörün EDID'i (kayıt defterinden)."""
        c = self.c
        found = []
        for i in range(16):
            dd = self.DD()
            dd.cb = c.sizeof(dd)
            if not self.user32.EnumDisplayDevicesW(device_name, i, c.byref(dd), 1):
                break
            found.append(dd)
        # Çoğalt'tan Genişlet'e geçince eski monitör etkin olmadan listede kalabilir (DISPLAY_DEVICE_ACTIVE = 1)
        found = [d for d in found if d.StateFlags & 1] or found
        if index >= len(found):
            return b""
        dd = found[index]
        parts = dd.DeviceID.split("#")     # \\?\DISPLAY#DEL41A2#5&..&UID4352#{guid}
        if len(parts) < 3:
            return b""
        try:
            import winreg
            key = rf"SYSTEM\CurrentControlSet\Enum\DISPLAY\{parts[1]}\{parts[2]}\Device Parameters"
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as k:
                return bytes(winreg.QueryValueEx(k, "EDID")[0])
        except OSError:
            return b""

    def internal_sources(self):
        """Dahili panele (dizüstü ekranı) bağlı Windows ekranlarının adları (DISPLAY1 ...).
        QueryDisplayConfig: hedefin çıkış teknolojisi INTERNAL / gömülü DP / gömülü UDI.
        Okunamazsa boş küme (2.1-rc8)."""
        try:
            c, wt = self.c, self.wt

            class LUID(c.Structure):
                _fields_ = [("LowPart", wt.DWORD), ("HighPart", wt.LONG)]

            class SRC(c.Structure):
                _fields_ = [("adapterId", LUID), ("id", c.c_uint32), ("modeInfoIdx", c.c_uint32),
                            ("statusFlags", c.c_uint32)]

            class TGT(c.Structure):
                _fields_ = [("adapterId", LUID), ("id", c.c_uint32), ("modeInfoIdx", c.c_uint32),
                            ("outputTechnology", c.c_uint32), ("rotation", c.c_uint32),
                            ("scaling", c.c_uint32), ("refreshNum", c.c_uint32),
                            ("refreshDen", c.c_uint32), ("scanLineOrdering", c.c_uint32),
                            ("targetAvailable", wt.BOOL), ("statusFlags", c.c_uint32)]

            class PATH(c.Structure):
                _fields_ = [("sourceInfo", SRC), ("targetInfo", TGT), ("flags", c.c_uint32)]

            class SRCNAME(c.Structure):
                _fields_ = [("type", c.c_uint32), ("size", c.c_uint32), ("adapterId", LUID),
                            ("id", c.c_uint32), ("viewGdiDeviceName", c.c_wchar * 32)]

            u = self.user32
            QDC_ONLY_ACTIVE_PATHS, GET_SOURCE_NAME = 2, 1
            npaths, nmodes = c.c_uint32(), c.c_uint32()
            if u.GetDisplayConfigBufferSizes(QDC_ONLY_ACTIVE_PATHS, c.byref(npaths), c.byref(nmodes)):
                return set()
            paths = (PATH * max(npaths.value, 1))()
            modes = (c.c_byte * (64 * max(nmodes.value, 1)))()
            if u.QueryDisplayConfig(QDC_ONLY_ACTIVE_PATHS, c.byref(npaths), paths, c.byref(nmodes),
                                    modes, None):
                return set()
            techs = {}
            for i in range(npaths.value):
                p = paths[i]
                sn = SRCNAME()
                sn.type, sn.size = GET_SOURCE_NAME, c.sizeof(SRCNAME)
                sn.adapterId, sn.id = p.sourceInfo.adapterId, p.sourceInfo.id
                if u.DisplayConfigGetDeviceInfo(c.byref(sn)):
                    continue
                name = sn.viewGdiDeviceName.replace("\\\\.\\", "")
                techs.setdefault(name, []).append(p.targetInfo.outputTechnology)
            internal = (0x80000000, 11, 13)   # INTERNAL, DISPLAYPORT_EMBEDDED, UDI_EMBEDDED
            return {n for n, ts in techs.items() if ts and all(t in internal for t in ts)}
        except Exception:
            return set()

    def monitors(self):
        c, wt = self.c, self.wt
        internal = self.internal_sources()
        hmons = []
        cb = self.ENUMPROC(lambda h, *a: hmons.append(h) or 1)
        self.user32.EnumDisplayMonitors(None, None, cb, 0)
        out = []
        for hm in hmons:
            mi = self.MI()
            mi.cbSize = c.sizeof(mi)
            self.user32.GetMonitorInfoW(hm, c.byref(mi))
            n = wt.DWORD()
            if not self.dxva2.GetNumberOfPhysicalMonitorsFromHMONITOR(hm, c.byref(n)) or not n.value:
                continue
            arr = (self.PM * n.value)()
            if not self.dxva2.GetPhysicalMonitorsFromHMONITOR(hm, n.value, arr):
                continue
            self._owned.append((n.value, arr))
            r = mi.rcMonitor
            for i in range(n.value):
                m = WindowsMonitor(self, arr[i].hPhysicalMonitor,
                                   arr[i].szPhysicalMonitorDescription)
                m.connector = mi.szDevice.replace("\\\\.\\", "")
                m.position = (r.left, r.top, r.right - r.left, r.bottom - r.top)
                m.desk_key = m.connector      # Çoğalt: aynı Windows ekranında birden çok monitör
                m.internal = m.connector in internal and n.value == 1
                # "Çoğalt" modunda bir Windows ekranında birden çok monitör olur;
                # her birinin EDID'i (seri numarası) ayrı okunur
                e = parse_edid(self._edid_for(mi.szDevice, i))
                if e["mfg"]:
                    m.mfg, m.serial = e["mfg"], e["serial"]
                    m.model = e["name"] or m.model
                out.append(m)
        return out

    def close(self):
        for n, arr in self._owned:
            self.dxva2.DestroyPhysicalMonitors(n, arr)
        self._owned = []


# ---------------------------------------------------------------------------
# Masaüstü düzeni: monitörler "çoğalt" (aynı görüntü) mi "genişlet" mi?
# ---------------------------------------------------------------------------

def norm_connector(name):
    """Çekirdek (HDMI-A-1) ile Mutter/xrandr (HDMI-1) adlarını aynı biçime getirir."""
    return str(name or "").upper().replace("HDMI-A-", "HDMI-")


def mutter_desktop():
    """GNOME (Wayland/X11): org.gnome.Mutter.DisplayConfig.GetCurrentState.
    Döner: [{"connector", "serial", "key", "rect"}]; bir mantıksal ekranda birden çok monitör
    varsa onlar çoğaltılmıştır."""
    from gi.repository import Gio, GLib   # noqa: F401  (yoksa ImportError)
    conn = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    r = conn.call_sync("org.gnome.Mutter.DisplayConfig", "/org/gnome/Mutter/DisplayConfig",
                       "org.gnome.Mutter.DisplayConfig", "GetCurrentState", None, None,
                       Gio.DBusCallFlags.NONE, 800, None)
    return parse_mutter_state(r.unpack())


def parse_mutter_state(state):
    _serial, monitors, logical = state[0], state[1], state[2]
    size = {}
    for (spec, modes, _props) in monitors:
        for mode in modes:
            # (id, width, height, refresh, preferred_scale, supported_scales, props)
            if mode[6].get("is-current"):
                size[spec[0]] = (int(mode[1]), int(mode[2]))
    out = []
    for lm in logical:      # (x, y, scale, transform, primary, monitors, props)
        x, y, scale = int(lm[0]), int(lm[1]), float(lm[2]) or 1.0
        for spec in lm[5]:  # (connector, vendor, product, serial)
            w, h = size.get(spec[0], (0, 0))
            if lm[3] in (1, 3, 5, 7):          # 90/270 derece döndürülmüş
                w, h = h, w
            out.append({"connector": spec[0], "serial": spec[3], "key": f"{x},{y}",
                        "rect": (x, y, int(round(w / scale)), int(round(h / scale)))})
    return out


def parse_xrandr(text):
    """'xrandr --props' çıktısı: etkin çıkışlar, konumları ve EDID'leri."""
    out, cur, edid = [], None, None
    for line in text.splitlines():
        if line and not line[0].isspace():
            edid = None
            cur = None
            mt = re.match(r"(\S+) connected (?:primary )?(\d+)x(\d+)\+(-?\d+)\+(-?\d+)", line)
            if mt:
                name, w, h, x, y = mt.group(1), *map(int, mt.groups()[1:])
                cur = {"connector": name, "serial": "", "key": f"{x},{y},{w},{h}",
                       "rect": (x, y, w, h), "edid": ""}
                out.append(cur)
            continue
        s = line.strip()
        if cur is None:
            continue
        if s.startswith("EDID:"):
            edid = True
            continue
        if edid and re.fullmatch(r"[0-9a-fA-F]+", s):
            cur["edid"] += s
            continue
        edid = None
    for o in out:
        try:
            o["serial"] = parse_edid(bytes.fromhex(o.pop("edid")))["serial"]
        except ValueError:
            o["serial"] = ""
    return out


def xrandr_desktop():
    import subprocess
    if not os.environ.get("DISPLAY"):
        return []
    r = subprocess.run(["xrandr", "--props"], capture_output=True, text=True, timeout=3)
    return parse_xrandr(r.stdout) if r.returncode == 0 else []


def linux_desktop():
    """Linux masaüstü düzeni; okunamazsa [] (çoğalt/genişlet bilinmez)."""
    try:
        return mutter_desktop()
    except Exception:
        pass
    try:
        return xrandr_desktop()
    except Exception:
        return []


def annotate_desktop(mons, desk):
    """Monitörlere masaüstündeki yerlerini (position) ve ekran kimliklerini (desk_key) yazar.
    Önce seri numarası, sonra bağlantı adı eşleşir."""
    used = set()
    for m in mons:
        hit = None
        if m.serial:
            hit = next((i for i, d in enumerate(desk) if i not in used and d.get("serial")
                        and d["serial"].strip().lower() == m.serial.strip().lower()), None)
        if hit is None and m.connector:
            hit = next((i for i, d in enumerate(desk) if i not in used
                        and norm_connector(d.get("connector")) == norm_connector(m.connector)), None)
        if hit is None:
            continue
        used.add(hit)
        m.position, m.desk_key = tuple(desk[hit]["rect"]), desk[hit]["key"]


def current_inputs():
    """{seri no: girişin alt baytı}; okunamayan ve dahili ekranlar yok. Açık Ana sayfa, monitörü diğer bilgisayar
    geçirdi mi diye bununla bakar (bu bilgisayara başka haber gelmez)."""
    mons, close = get_monitors()
    out = {}
    try:
        for m in mons:
            if m.internal or not m.serial:
                continue
            try:
                out[m.serial] = m.get_input() & 0xFF
            except (DDCError, OSError):
                pass
    finally:
        close()
    return out


def mirror_groups(mons):
    """Aynı görüntüyü gösteren ("çoğalt") monitör grupları: [[Monitor, ...], ...] (2+ üyeli)."""
    groups = {}
    for m in mons:
        if m.desk_key is not None:
            groups.setdefault(m.desk_key, []).append(m)
    return [g for g in groups.values() if len(g) > 1]


def get_monitors():
    """(monitörler, kapatma fonksiyonu)"""
    if IS_WINDOWS:
        api = WinAPI()
        mons = api.monitors()
        mons.sort(key=lambda m: (m.position or (0, 0))[:2])   # soldan sağa
        close = api.close
    else:
        mons = linux_monitors()
        try:
            annotate_desktop(mons, linux_desktop())
        except Exception:
            pass
        close = lambda: None   # noqa: E731
    for i, m in enumerate(mons, start=1):
        m.index = i
    return mons, close


def select(mons, sel):
    s = str(sel).strip().lower()
    if s == "all":
        return list(mons)
    if s.isdigit():                                   # sıra numarası
        found = [m for m in mons if m.index == int(s)]
    else:                                             # önce tam eşleşme, sonra parça
        found = [m for m in mons if s in (m.connector.lower(), m.serial.lower(),
                                          m.model.lower(), m.label().lower())]
        if not found:
            found = [m for m in mons if m.matches(s)]
    if not found:
        raise SystemExit(T("'{0}' ile eşleşen monitör yok. 'list' ile bakın.").format(sel))
    if len(found) > 1:
        raise SystemExit(T("'{0}' birden çok monitörle eşleşiyor: ").format(sel)
                         + ", ".join(f"#{m.index}" for m in found)
                         + T(". Seri numarası veya sıra numarası kullanın."))
    return found


def cmd_list(mons):
    if not mons:
        print(T("DDC/CI destekli monitör bulunamadı."))
        if not IS_WINDOWS:
            print(T("Linux'ta: 'setup-linux' yapıldıysa oturumu kapatıp açın; sorun sürerse "
                  "'python3 kovmate_monitor.py diag' çıktısını gönderin."))
        return 1
    for m in mons:
        pos = f"  konum {m.position[0]},{m.position[1]}" if m.position else ""
        state = "" if m.connected else T("  (bağlı görünmüyor)")
        print(T('#{0}  {1}  [{2}]  seri: {3}{4}{5}').format(m.index, m.label(), m.connector, m.serial or '-', pos, state))
        if m.internal:
            print(T("     dahili ekran (dizüstünün kendi ekranı): DDC/CI desteklemez, girişi değiştirilemez"))
            continue
        try:
            cur = m.get_input()
            print(T('     şu anki giriş: {0}  (0x{1:02X})').format(input_name(cur), cur))
        except DDCError as e:
            print(T('     şu anki giriş okunamadı: {0}').format(e))
        ins = caps_inputs(m.caps())
        if ins:
            print(T("     desteklenen girişler: ") + ", ".join(f"{input_name(v)} (0x{v:02X})" for v in ins))
        else:
            print(T("     desteklenen girişler: monitör bildirmedi (yine de denenebilir)"))
    return 0


def cmd_set(mons, pairs, force=False):
    if len(pairs) % 2:
        raise SystemExit(T("set için <monitör> <giriş> çiftleri gerekli, ör. set 1 hdmi1 2 hdmi1"))
    jobs = []
    for sel, inp in zip(pairs[0::2], pairs[1::2]):
        v = parse_input(inp)
        for m in select(mons, sel):
            jobs.append((m, v))
    rc = 0
    for m, v in jobs:
        try:
            if m.switch_input(v, force=force):
                print(f"#{m.index} {m.label()}: -> {input_name(v)}")
            else:
                print(T('#{0} {1}: zaten {2}, komut gönderilmedi').format(m.index, m.label(), input_name(v)))
        except DDCError as e:
            print(T('#{0} {1}: değiştirilemedi: {2}').format(m.index, m.label(), e))
            rc = 2
    return rc


def setup_linux():
    """i2c-dev modülünü kalıcı yükler ve ekran kartı I2C veriyollarına masa başındaki
    kullanıcıya erişim verir (ddcutil paketinin kuralıyla aynı yaklaşım)."""
    if os.geteuid() != 0:
        raise SystemExit(T("Bu komut root ister: sudo python3 kovmate_monitor.py setup-linux"))
    with open("/etc/modules-load.d/mx-monitor-i2c.conf", "w") as f:
        f.write("i2c-dev\n")
    with open("/etc/udev/rules.d/60-mx-monitor-i2c.rules", "w") as f:
        f.write(T('# mx-monitor: ekran kartı I2C veriyolları (DDC/CI) için masa başı kullanıcıya erişim\n'
                'SUBSYSTEM=="i2c-dev", KERNEL=="i2c-[0-9]*", ATTRS{class}=="0x030000", TAG+="uaccess"\n'
                'SUBSYSTEM=="i2c-dev", KERNEL=="i2c-[0-9]*", ATTRS{class}=="0x038000", TAG+="uaccess"\n'))
    os.system("modprobe i2c-dev; udevadm control --reload-rules; "
              "udevadm trigger --subsystem-match=i2c-dev")
    print(T("Tamam: i2c-dev yüklendi ve izin kuralı eklendi. Artık sudo olmadan deneyebilirsiniz."))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="kovmate_monitor.py",
                                 description=T("Monitör giriş kaynağını DDC/CI ile değiştir"))
    sub = ap.add_subparsers(dest="cmd", metavar=T("komut"))
    sub.add_parser("list", help=T("monitörler ve girişleri"))
    g = sub.add_parser("get", help=T("şu anki giriş"))
    g.add_argument("monitor")
    s = sub.add_parser("set", help=T("girişi değiştir: set <monitör> <giriş> [<monitör> <giriş> ...]"))
    s.add_argument("pairs", nargs="+")
    s.add_argument("-f", "--force", action="store_true",
                   help=T("monitör zaten o girişte görünse de komutu gönder"))
    c = sub.add_parser("caps", help=T("ham capabilities metni"))
    c.add_argument("monitor")
    sub.add_parser("setup-linux", help=T("Linux'ta bir kerelik izin kurulumu (sudo)"))
    sub.add_parser("diag", help=T("Linux: monitör bulunamazsa tanı bilgisi"))
    args = ap.parse_args(argv)
    cmd = args.cmd or "list"
    if cmd == "setup-linux":
        return setup_linux()
    if cmd == "diag":
        if IS_WINDOWS:
            print(T("diag yalnız Linux içindir; Windows'ta 'list' çıktısı yeterli."))
            return 0
        return linux_diag()
    mons, close = get_monitors()
    try:
        if cmd == "list":
            return cmd_list(mons)
        if cmd == "get":
            for m in select(mons, args.monitor):
                v = m.get_input()
                print(f"#{m.index} {m.label()}: {input_name(v)} (0x{v:02X})")
            return 0
        if cmd == "set":
            return cmd_set(mons, args.pairs, args.force)
        if cmd == "caps":
            for m in select(mons, args.monitor):
                print(f"#{m.index} {m.label()}:\n{m.capabilities()}")
            return 0
    except DDCError as e:
        print(T('HATA: {0}').format(e))
        return 2
    finally:
        close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
