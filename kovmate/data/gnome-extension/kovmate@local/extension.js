// kovmate yardımcı GNOME Shell eklentisi (GNOME 45+): yalnız yükleyici.
// GNOME Shell bir eklentinin kodunu oturum boyunca bellekte tutar; aynı adlı dosya değişse de yenisi okunmaz.
// Asıl kod bu yüzden her sürümde adı değişen service-<özet>.js dosyasındadır: eklenti kapatılıp açılınca yeni
// dosya yüklenir, oturumu kapatmak gerekmez. BU DOSYA DEĞİŞİRSE oturumu kapatıp açmak yine gerekir.
import Gio from 'gi://Gio';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

export default class KovmateExtension extends Extension {
    enable() {
        const run = this._run = {};
        this._load(run).catch(e => console.error(`kovmate: ${e}\n${e.stack}`));
    }

    async _load(run) {
        const name = this._serviceFile();
        const module = await import(this.dir.get_child(name).get_uri());
        if (this._run !== run)      // yüklenirken kapatıldı
            return;
        run.service = new module.default(name);
        run.service.enable();
    }

    _serviceFile() {
        const names = [];
        const files = this.dir.enumerate_children('standard::name', Gio.FileQueryInfoFlags.NONE, null);
        for (let f; (f = files.next_file(null));)
            names.push(f.get_name());
        files.close(null);
        return names.find(n => /^service-.+\.js$/.test(n)) || 'service.js';
    }

    disable() {
        const run = this._run;
        this._run = null;
        if (run && run.service)
            run.service.disable();
    }
}
