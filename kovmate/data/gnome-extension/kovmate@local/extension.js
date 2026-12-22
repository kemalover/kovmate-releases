// kovmate yardımcı GNOME Shell eklentisi (GNOME 45+)
// Wayland'da uygulamalar imlecin global konumunu okuyamaz ve global kısayol
// kaydedemez. Bu eklenti kovmate.py için oturum D-Bus'ında şunları sağlar:
//   - imleç konumu ve monitör düzeni (salt okunur)
//   - servisin istediği kısayolları kaydedip basılınca kuyruğa yazma
import Gio from 'gi://Gio';
import Meta from 'gi://Meta';
import Shell from 'gi://Shell';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

const IFACE = `
<node>
  <interface name="io.github.kovmate.Pointer">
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
  </interface>
</node>`;

const OBJECT_PATH = '/io/github/kovmate/Pointer';

export default class KovmateExtension extends Extension {
    enable() {
        this._grabs = new Map();   // action -> {index, name}
        this._events = [];
        this._accelId = global.display.connect('accelerator-activated',
            (display, action) => {
                const g = this._grabs.get(action);
                if (g && this._events.length < 16)
                    this._events.push(g.index);
            });
        this._dbus = Gio.DBusExportedObject.wrapJSObject(IFACE, this);
        this._dbus.export(Gio.DBus.session, OBJECT_PATH);
    }

    disable() {
        this._ungrabAll();
        if (this._accelId) {
            global.display.disconnect(this._accelId);
            this._accelId = 0;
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
            const action = global.display.grab_accelerator(accel, Meta.KeyBindingFlags.NONE);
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
}
