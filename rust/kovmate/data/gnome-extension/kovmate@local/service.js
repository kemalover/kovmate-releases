// kovmate yardımcı GNOME Shell eklentisinin asıl kodu (GNOME 45+). extension.js yükler; kurulumda dosya adına
// içeriğin özeti eklenir (service-<özet>.js), böylece yeni sürüm oturum kapatılmadan yüklenebilir.
// Wayland'da uygulamalar imlecin global konumunu okuyamaz ve global kısayol
// kaydedemez. Bu eklenti kovmate.py için oturum D-Bus'ında şunları sağlar:
//   - imleç konumu ve monitör düzeni (salt okunur)
//   - servisin istediği kısayolları kaydedip basılınca kuyruğa yazma
//   - uçan pano: panonun değişme sayacı, metni okuma ve yazma (Wayland'da arka plandaki
//     program panoya erişemez; Shell içinden odak gerekmez), seçili metni kopyalama ve
//     ortak alandaki metni yerel panoyu bozmadan yapıştırma (sanal tuş)
import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Meta from 'gi://Meta';
import Shell from 'gi://Shell';
import St from 'gi://St';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';

const IFACE = `
<node>
  <interface name="io.github.kovmate.Pointer">
    <method name="GetVersion">
      <arg type="s" direction="out" name="version"/>
    </method>
    <method name="GetPointer">
      <arg type="i" direction="out" name="x"/>
      <arg type="i" direction="out" name="y"/>
    </method>
    <method name="GetMonitors">
      <arg type="a(iiii)" direction="out" name="monitors"/>
    </method>
    <method name="GetModifiers">
      <arg type="u" direction="out" name="mods"/>
    </method>
    <method name="SetHotkeys">
      <arg type="as" direction="in" name="accelerators"/>
      <arg type="ab" direction="out" name="ok"/>
    </method>
    <method name="TakeHotkeyEvents">
      <arg type="ai" direction="out" name="indices"/>
      <arg type="i" direction="out" name="registered"/>
    </method>
    <method name="GetClipboardSerial">
      <arg type="u" direction="out" name="serial"/>
    </method>
    <method name="GetClipboard">
      <arg type="s" direction="out" name="text"/>
      <arg type="b" direction="out" name="secret"/>
    </method>
    <method name="SetClipboard">
      <arg type="s" direction="in" name="text"/>
    </method>
    <method name="CopySelection">
      <arg type="b" direction="out" name="copied"/>
    </method>
    <method name="PasteText">
      <arg type="s" direction="in" name="text"/>
      <arg type="u" direction="in" name="restore_ms"/>
      <arg type="b" direction="out" name="pasted"/>
    </method>
  </interface>
</node>`;

const OBJECT_PATH = '/io/github/kovmate/Pointer';

export default class KovmateService {
    constructor(version) {
        this._version = version;
    }

    enable() {
        this._grabs = new Map();   // action -> {index, name}
        this._events = [];
        this._accelId = global.display.connect('accelerator-activated',
            (display, action) => {
                const g = this._grabs.get(action);
                if (g && this._events.length < 16)
                    this._events.push(g.index);
            });
        this._clipSerial = 0;
        this._selection = global.display.get_selection();
        this._selId = this._selection.connect('owner-changed', (sel, type) => {
            if (type === Meta.SelectionType.SELECTION_CLIPBOARD)
                this._clipSerial = (this._clipSerial + 1) >>> 0;
            else if (type === Meta.SelectionType.SELECTION_PRIMARY) {
                // seçim ne zaman ve hangi pencere etkinken değişti (eski seçim yanlışlıkla gönderilmesin)
                this._primaryAt = GLib.get_monotonic_time();
                this._primaryWin = global.display.focus_window;
            }
        });
        this._dbus = Gio.DBusExportedObject.wrapJSObject(IFACE, this);
        this._dbus.export(Gio.DBus.session, OBJECT_PATH);
    }

    disable() {
        this._ungrabAll();
        if (this._restore)
            this._putBack(this._takeRestore());
        if (this._accelId) {
            global.display.disconnect(this._accelId);
            this._accelId = 0;
        }
        if (this._selId) {
            this._selection.disconnect(this._selId);
            this._selId = 0;
        }
        this._selection = null;
        this._primaryWin = null;
        if (this._vkbd) {
            this._vkbd.run_dispose();
            this._vkbd = null;
        }
        if (this._dbus) {
            this._dbus.unexport();
            this._dbus = null;
        }
        this._grabs = null;
        this._events = null;
    }

    _ungrabAll() {
        if (!this._grabs)
            return;
        for (const [action, g] of this._grabs) {
            global.display.ungrab_accelerator(action);
            Main.wm.allowKeybinding(g.name, Shell.ActionMode.NONE);
        }
        this._grabs.clear();
    }

    // yüklü kodun dosya adı: kurulum ve ayar sayfası diskteki dosyayla karşılaştırır
    GetVersion() {
        return this._version;
    }

    GetPointer() {
        const [x, y] = global.get_pointer();
        return [x, y];
    }

    GetMonitors() {
        return Main.layoutManager.monitors.map(m => [m.x, m.y, m.width, m.height]);
    }

    GetModifiers() {
        const [, , mods] = global.get_pointer();
        return mods >>> 0;
    }

    SetHotkeys(accels) {
        this._ungrabAll();
        this._events = [];
        const ok = [];
        accels.forEach((accel, index) => {
            // tuş basılı tutulunca bir kez (Windows'taki MOD_NOREPEAT gibi)
            const action = global.display.grab_accelerator(accel, Meta.KeyBindingFlags.IGNORE_AUTOREPEAT);
            if (action === Meta.KeyBindingAction.NONE) {
                ok.push(false);
                return;
            }
            const name = Meta.external_binding_name_for_action(action);
            // ALL: kilit ekranında da çalışsın (kilitli PC'den diğerine geçebilmek için)
            Main.wm.allowKeybinding(name, Shell.ActionMode.ALL);
            this._grabs.set(action, {index, name});
            ok.push(true);
        });
        return ok;
    }

    TakeHotkeyEvents() {
        const ev = this._events;
        this._events = [];
        return [ev, this._grabs.size];
    }

    GetClipboardSerial() {
        return this._clipSerial;
    }

    // Parola yöneticilerinin "bu kopyayı izleme" işareti: x-kde-passwordManagerHint
    GetClipboardAsync(params, invocation) {
        const mimes = this._selection.get_mimetypes(Meta.SelectionType.SELECTION_CLIPBOARD) || [];
        const secret = mimes.includes('x-kde-passwordManagerHint');
        St.Clipboard.get_default().get_text(St.ClipboardType.CLIPBOARD, (cb, text) => {
            invocation.return_value(new GLib.Variant('(sb)', [text || '', secret]));
        });
    }

    // Kopyala ve gönder: seçili metin (primary) yalnız etkin pencerede seçildiyse ya da son 30 sn'de
    // seçildiyse panoya konur; değilse false (servis "son 30 sn'de kopyalanan" kuralına düşer).
    CopySelectionAsync(params, invocation) {
        const fresh = this._primaryAt &&
            ((this._primaryWin && this._primaryWin === global.display.focus_window) ||
             GLib.get_monotonic_time() - this._primaryAt < 30 * 1000000);
        if (!fresh) {
            invocation.return_value(new GLib.Variant('(b)', [false]));
            return;
        }
        St.Clipboard.get_default().get_text(St.ClipboardType.PRIMARY, (cb, text) => {
            if (text)
                St.Clipboard.get_default().set_text(St.ClipboardType.CLIPBOARD, text);
            invocation.return_value(new GLib.Variant('(b)', [!!text]));
        });
    }

    // Kısayolla yapıştır: kısayol tuşları bırakılınca eski pano saklanır, metin geçici olarak panoya
    // konur, yapıştırma tuşu (terminalde Ctrl+Shift+V, diğerlerinde Ctrl+V) gönderilir, restore_ms
    // sonra eski içerik geri konur (görsel/dosya ise tek biçimle).
    PasteTextAsync(params, invocation) {
        const [text, restoreMs] = params;
        const MODS = Clutter.ModifierType.SHIFT_MASK | Clutter.ModifierType.CONTROL_MASK |
            Clutter.ModifierType.MOD1_MASK | Clutter.ModifierType.MOD4_MASK | Clutter.ModifierType.SUPER_MASK;
        let tries = 0;
        GLib.timeout_add(GLib.PRIORITY_DEFAULT, 20, () => {
            const [, , mods] = global.get_pointer();
            if ((mods & MODS) && ++tries < 50)
                return GLib.SOURCE_CONTINUE;
            if (mods & MODS)
                invocation.return_value(new GLib.Variant('(b)', [false]));
            else if (this._restore)      // önceki yapıştırmanın eski panosu henüz geri konmadı: şimdiki içerik geçici metin
                this._pasteWith(text, this._takeRestore(), restoreMs || 400, invocation);
            else
                this._saveClipboard(saved => this._pasteWith(text, saved, restoreMs || 400, invocation));
            return GLib.SOURCE_REMOVE;
        });
    }

    _saveClipboard(done) {
        const T = Meta.SelectionType.SELECTION_CLIPBOARD;
        const mimes = this._selection.get_mimetypes(T) || [];
        const textMime = ['text/plain;charset=utf-8', 'UTF8_STRING', 'text/plain', 'STRING'].find(m => mimes.includes(m));
        if (textMime || !mimes.length) {
            if (!mimes.length) {
                done(null);
                return;
            }
            St.Clipboard.get_default().get_text(St.ClipboardType.CLIPBOARD, (cb, t) => done({text: t || ''}));
            return;
        }
        const mime = ['image/png', 'text/uri-list', 'x-special/gnome-copied-files'].find(m => mimes.includes(m)) || mimes[0];
        const out = Gio.MemoryOutputStream.new_resizable();
        this._selection.transfer_async(T, mime, -1, out, null, (sel, res) => {
            try {
                sel.transfer_finish(res);
                out.close(null);
                done({mime, bytes: out.steal_as_bytes()});
            } catch (e) {
                done(null);
            }
        });
    }

    _pasteWith(text, saved, restoreMs, invocation) {
        St.Clipboard.get_default().set_text(St.ClipboardType.CLIPBOARD, text);
        const win = global.display.focus_window;
        const cls = (win && win.get_wm_class()) || '';
        const term = /terminal|ptyxis|kitty|alacritty|konsole|tilix|wezterm|foot|xterm|terminator/i.test(cls);
        if (!this._vkbd)
            this._vkbd = Clutter.get_default_backend().get_default_seat()
                .create_virtual_device(Clutter.InputDeviceType.KEYBOARD_DEVICE);
        GLib.timeout_add(GLib.PRIORITY_DEFAULT, 30, () => {
            const keys = [Clutter.KEY_Control_L].concat(term ? [Clutter.KEY_Shift_L] : []);
            const t = GLib.get_monotonic_time();
            const P = Clutter.KeyState.PRESSED, R = Clutter.KeyState.RELEASED;
            keys.forEach(k => this._vkbd.notify_keyval(t, k, P));
            this._vkbd.notify_keyval(t, Clutter.KEY_v, P);
            this._vkbd.notify_keyval(t, Clutter.KEY_v, R);
            keys.slice().reverse().forEach(k => this._vkbd.notify_keyval(t, k, R));
            const id = GLib.timeout_add(GLib.PRIORITY_DEFAULT, restoreMs, () => {
                this._restore = null;
                this._putBack(saved);
                return GLib.SOURCE_REMOVE;
            });
            this._restore = {id, saved};
            invocation.return_value(new GLib.Variant('(b)', [true]));
            return GLib.SOURCE_REMOVE;
        });
    }

    // Bekleyen geri koymayı durdurur, saklanan eski panoyu verir
    _takeRestore() {
        const {id, saved} = this._restore;
        GLib.source_remove(id);
        this._restore = null;
        return saved;
    }

    _putBack(saved) {
        const cb = St.Clipboard.get_default();
        if (!saved)
            cb.set_text(St.ClipboardType.CLIPBOARD, '');
        else if (saved.bytes)
            this._selection.set_owner(Meta.SelectionType.SELECTION_CLIPBOARD,
                Meta.SelectionSourceMemory.new(saved.mime, saved.bytes));
        else
            cb.set_text(St.ClipboardType.CLIPBOARD, saved.text);
    }

    SetClipboard(text) {
        St.Clipboard.get_default().set_text(St.ClipboardType.CLIPBOARD, text);
    }
}
