#!/usr/bin/env bash
# kovmate Linux kurulumu (tek program dosyası; ek paket gerekmez, internete çıkmaz)
set -euo pipefail
cd "$(dirname "$0")"
DATA="$(cd ../data && pwd)"
BIN="$(cd ../bin && pwd)/kovmate"
[ -x "$BIN" ] || chmod +x "$BIN" 2>/dev/null || true      # zip izinleri düşüren bir araçla açılmış olabilir

# Paket düzeni: program bin/, kurulum betikleri scripts/, veri dosyaları data/ altında.
# Fareyle kurulum: paketin en üstündeki Install-Linux.sh (sağ tık → Program Olarak Çalıştır)
# (install-linux.sh --web: tarayıcıda kurulum).
# Kanal: --channel 1|2|3 (yalnız ilk kurulumda, config yokken bu bilgisayarın config'ini seçer).
# Dil / language: ./install-linux.sh --lang en  (ya da KOVMATE_LANG=en); verilmezse kurulu olanın dili, o da yoksa Türkçe.
# Kuruluysa aynı komut günceller (paket daha yeni) ya da onarır (aynı sürüm); config korunur, sürüm değişiyorsa ya da
# Python sürümünün üstüne kuruluyorsa önce config_backup/before_v<sürüm>_<tarih>/ altına kopyalanır. Paket kurulu
# sürümden eskiyse durur (çıkış kodu 3): --force ile eski sürüme geçilir.
# Uygulamadan/servisten güncelleme (kv-update): KOVMATE_UPDATE=1; yönetici adımı atlanır (izin dosyaları aynı ya da az
# önce yenilendi), servis KOVMATE_UPDATE_SERVICE'e göre: enable | start | none.
# Kaldırma: --uninstall [--purge]  (--purge: config ve config geçmişi de silinir)
L="${KOVMATE_LANG:-}"
LANG_ARG=""
WEB=0
CHANNEL=""
UNINSTALL=""
PURGE=""
FORCE=""
while [ $# -gt 0 ]; do
  case "$1" in
    --web|--gui) WEB=1; shift ;;
    --uninstall) UNINSTALL=1; shift ;;
    --purge) PURGE=1; shift ;;
    --force) FORCE=1; shift ;;
    --channel) CHANNEL="${2:-}"; shift 2 || shift ;;
    --channel=*) CHANNEL="${1#--channel=}"; shift ;;
    --lang) L="${2:-}"; LANG_ARG="$L"; shift 2 || shift ;;
    --lang=*) L="${1#--lang=}"; LANG_ARG="$L"; shift ;;
    *) shift ;;
  esac
done
CFG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/kovmate"
if [ -z "$L" ]; then
  # dil settings.json'da; app_moved yoksa ayarlar henüz yapılandırma dosyasındadır (26.12'nin ilk paketleri ve öncesi)
  if grep -qs '"app_moved": true' "$CFG_DIR/settings/settings.json"; then
    if grep -qs '"language": "en"' "$CFG_DIR/settings/settings.json"; then L=en; fi
  elif grep -qsE '^[[:space:]]*language[[:space:]]*=[[:space:]]*"en' "$CFG_DIR/config/common_config.toml"; then
    L=en
  fi
fi
case "$L" in en*|EN*) L=en ;; *) L=tr ;; esac
# say "Türkçe" "English"
say() { if [ "$L" = en ]; then printf '%s\n' "$2"; else printf '%s\n' "$1"; fi; }
# Tarayıcıdan kurulumda ilerleme çubuğu için yüzde (install.html "##progress N" satırını
# çubuğa çevirir, ayrıntılarda göstermez); komut satırında hiçbir şey yazmaz.
progress() { if [ -n "${KOVMATE_WEB_CHILD:-}" ]; then printf '##progress %s\n' "$1"; fi; }

# Tarayıcıdan kurulum (--web): yerel kurulum sunucusu açılır, install.html tarayıcıda açılır;
# dil, kanal, ilerleme ve sonuç sayfadadır. Kurulumun kendisi bu betiğin alt süreç olarak
# çalıştırılmasıyla yapılır (sudo şifresi sayfadan alınır, sudo -A).
if [ "$WEB" = 1 ]; then
  exec "$BIN" install-server ${LANG_ARG:+--lang "$LANG_ARG"}
fi
# tarayıcıdan kurulumun alt süreci: sudo şifresi sayfadan alınır
if [ -n "${KOVMATE_WEB_CHILD:-}" ] && [ -n "${SUDO_ASKPASS:-}" ]; then
  sudo() { command sudo -A "$@"; }
fi

# Kurulum kendi kullanıcınızla yapılır; sudo yalnız gereken adımlarda kendiliğinden istenir.
# root ile çalışırsa program root'un klasörüne kurulur ve masaüstü oturumuna ulaşamaz.
if [ "$(id -u)" = 0 ] && [ -z "${KOVMATE_ALLOW_ROOT:-}" ]; then
  say "!! Bu betiği sudo OLMADAN, masaüstünde oturum açtığınız kendi kullanıcınızla çalıştırın:
     bash scripts/install-linux.sh
   Gereken adımlarda sudo şifresini kendisi sorar." \
"!! Run this script WITHOUT sudo, as the user you are logged in to the desktop with:
     bash scripts/install-linux.sh
   It asks for the sudo password itself where needed."
  exit 1
fi

# su / ssh / bazı terminallerde oturum değişkenleri olmayabilir: masaüstü oturumu açıksa
# kullanıcı servis yöneticisinin adresi /run/user/<uid> altından bulunur.
if [ -z "${XDG_RUNTIME_DIR:-}" ] && [ -d "/run/user/$(id -u)" ]; then
  export XDG_RUNTIME_DIR="/run/user/$(id -u)"
fi
if [ -z "${DBUS_SESSION_BUS_ADDRESS:-}" ] && [ -n "${XDG_RUNTIME_DIR:-}" ] && \
   [ -S "$XDG_RUNTIME_DIR/bus" ]; then
  export DBUS_SESSION_BUS_ADDRESS="unix:path=$XDG_RUNTIME_DIR/bus"
fi
USER_BUS=1
systemctl --user show-environment > /dev/null 2>&1 || USER_BUS=0

APP_DIR="$HOME/.local/share/kovmate"
EXT_UUID="kovmate@local"
EXT_DIR="$HOME/.local/share/gnome-shell/extensions/$EXT_UUID"
UNIT_DIR="$HOME/.config/systemd/user"

# Kaldırma: kurulu programın kendi kaldırma komutu (yoksa paketteki) kullanılır
if [ -n "$UNINSTALL" ]; then
  MX="$APP_DIR/kovmate"
  [ -x "$MX" ] || MX="$BIN"          # Python sürümü ya da eksik kurulum: onların dosyalarını da siler
  progress 3
  say "==> kovmate kaldırılıyor" "==> Uninstalling kovmate"
  if [ -n "$PURGE" ]; then
    KOVMATE_LANG="$L" exec "$MX" uninstall -y --purge
  fi
  KOVMATE_LANG="$L" exec "$MX" uninstall -y
fi

VERSION="$(cat "$DATA/VERSION" 2>/dev/null || echo ?)"
INSTALLED="$(tr -d '[:space:]' 2>/dev/null < "$APP_DIR/data/VERSION" || true)"
# paket sürümü kurulu sürüme göre: newer | same | older | unknown (2.0-rc8 < 2.0 < 2.0.1)
if ! CMP="$("$BIN" version-cmp "$VERSION" "$INSTALLED")"; then
  say "!! Paketteki program bu bilgisayarda çalıştırılamadı: $BIN" "!! The program in the package could not run on this computer: $BIN"
  exit 1
fi
FROM_PYTHON=""
[ ! -f "$APP_DIR/scripts/kovmate.py" ] || FROM_PYTHON=1
if [ "$CMP" = older ] && [ -z "$FORCE" ]; then
  say "!! Kurulu sürüm (v$INSTALLED) bu paketten (v$VERSION) daha yeni; kurulum yapılmadı.
   Yine de eski sürüme geçmek için --force ekleyin (yapılandırma önce yedeklenir)." \
"!! The installed version (v$INSTALLED) is newer than this package (v$VERSION); nothing was installed.
   To install the older version anyway, add --force (the config is backed up first)."
  exit 3
fi
progress 3
say "==> kovmate v$VERSION kuruluyor" "==> Installing kovmate v$VERSION"
case "$CMP" in
  newer) say "    güncelleme: v$INSTALLED → v$VERSION" "    update: v$INSTALLED → v$VERSION" ;;
  same) say "    onarım: aynı sürüm yeniden kuruluyor" "    repair: reinstalling the same version" ;;
  older) say "    eski sürüme geçiş: v$INSTALLED → v$VERSION" "    downgrade: v$INSTALLED → v$VERSION" ;;
esac
# Sürüm değişiyorsa ya da Python sürümünün üstüne kuruluyorsa config önce yedeklenir
HAVE_TOML=""
for t in "$CFG_DIR"/config/*.toml; do [ -f "$t" ] && HAVE_TOML=1; done
if [ -n "$HAVE_TOML" ] && { [ -n "$FROM_PYTHON" ] || { [ -n "$INSTALLED" ] && [ "$CMP" != same ]; }; }; then
  BK="$CFG_DIR/config_backup/before_v${VERSION}_$(date +%Y%m%d-%H%M%S)"
  mkdir -p "$BK"
  cp -p "$CFG_DIR"/config/*.toml "$BK/"
  if [ -f "$CFG_DIR/settings/settings.json" ]; then cp -p "$CFG_DIR/settings/settings.json" "$BK/"; fi
  say "    yapılandırma yedeklendi: $BK" "    config backed up: $BK"
fi
# Çalışan servis dosyalar değişirken durur (sonunda yeniden başlatılır)
if [ -n "$INSTALLED$FROM_PYTHON" ] && [ "$USER_BUS" = 1 ]; then
  systemctl --user stop kovmate.service > /dev/null 2>&1 || true
fi
progress 10
say "==> Program dosyaları: $APP_DIR" "==> Program files: $APP_DIR"
mkdir -p "$APP_DIR/data" "$CFG_DIR" "$UNIT_DIR"
# çalışan dosyanın üzerine yazılamaz: yanına yazılır, sonra yerine geçer
install -m 0755 "$BIN" "$APP_DIR/kovmate.new"
mv -f "$APP_DIR/kovmate.new" "$APP_DIR/kovmate"
for f in VERSION setup_ui.html ui_layout.js lang.tr_en.json; do
  install -m 0644 "$DATA/$f" "$APP_DIR/data/$f"
done
# paketin çıkış zamanı; pakette yoksa eskisi de kalmasın
if [ -f "$DATA/BUILD" ]; then install -m 0644 "$DATA/BUILD" "$APP_DIR/data/BUILD"; else rm -f "$APP_DIR/data/BUILD"; fi
# logo ve simgeler (uygulama menüsündeki simge buradan)
mkdir -p "$APP_DIR/data/icons"
for f in "$DATA"/icons/*; do
  [ -f "$f" ] && install -m 0644 "$f" "$APP_DIR/data/icons/$(basename "$f")"
done
# Python sürümünden kalan program dosyaları
rm -rf "$APP_DIR/scripts" "$APP_DIR/__pycache__"
# uygulama menüsü: "kovmate" (kovmate setup: servis, komutlar, ayarlar)
mkdir -p "$HOME/.local/share/applications"
sed -e "s|@BIN@|\"$HOME/.local/bin/kovmate\"|" -e "s|@ICON@|$APP_DIR/data/icons/kovmate-icon.svg|" "$DATA"/linux/kovmate-setup.desktop \
  > "$HOME/.local/share/applications/kovmate-setup.desktop"
chmod 0644 "$HOME/.local/share/applications/kovmate-setup.desktop"
# kaldırma ayrı menü kaydı
sed -e "s|@BIN@|\"$HOME/.local/bin/kovmate\"|" -e "s|@ICON@|$APP_DIR/data/icons/kovmate-icon.svg|" "$DATA"/linux/kovmate-uninstall.desktop \
  > "$HOME/.local/share/applications/kovmate-uninstall.desktop"
chmod 0644 "$HOME/.local/share/applications/kovmate-uninstall.desktop"
update-desktop-database "$HOME/.local/share/applications" > /dev/null 2>&1 || true
mkdir -p "$HOME/.local/bin"
rm -f "$HOME/.local/bin/kovmate"
cat > "$HOME/.local/bin/kovmate" <<EOF
#!/bin/sh
# kovmate komutu (kurulumla eklendi). Yardım: kovmate --help
exec "$APP_DIR/kovmate" "\$@"
EOF
chmod 0755 "$HOME/.local/bin/kovmate"
progress 25
say "==> Komut: kovmate  (yardım: kovmate --help)" "==> Command: kovmate  (help: kovmate --help)"

# Config: bu bilgisayarın config'i settings.json'a yazılır ve donanıma uyup uymadığı denetlenir; config yoksa uygulama
# ilk açılışta Masamı kur'u gösterir. --lang verildiyse dil de yazılır.
progress 30
INIT_ARGS=()
[ -n "$LANG_ARG" ] && INIT_ARGS+=(--lang "$L")
case "$CHANNEL" in 1|2|3) INIT_ARGS+=(--channel "$CHANNEL") ;; esac
KOVMATE_LANG="$L" "$APP_DIR/kovmate" init-config ${INIT_ARGS[@]+"${INIT_ARGS[@]}"} || true

progress 40
if [ -z "${KOVMATE_UPDATE:-}" ]; then
say "==> udev kuralı (sudo şifresi istenebilir)" "==> udev rule (the sudo password may be asked)"
sudo install -m 0644 "$DATA"/linux/70-kovmate.rules /etc/udev/rules.d/70-kovmate.rules
sudo udevadm control --reload-rules
sudo udevadm trigger --subsystem-match=hidraw
# Monitör giriş kaynağı (DDC/CI) için: i2c-dev modülü ve ekran kartı I2C hatlarına erişim
sudo install -m 0644 "$DATA"/linux/60-kovmate-i2c.rules /etc/udev/rules.d/60-kovmate-i2c.rules
echo i2c-dev | sudo tee /etc/modules-load.d/kovmate-i2c.conf > /dev/null
sudo modprobe i2c-dev 2>/dev/null || true
sudo udevadm control --reload-rules
sudo udevadm trigger --subsystem-match=i2c-dev 2>/dev/null || true
fi

progress 60
NEED_RELOGIN=0
if echo "${XDG_CURRENT_DESKTOP:-}" | grep -qi gnome || command -v gnome-shell > /dev/null 2>&1; then
  # GNOME 45+ yeni (ESM) biçimde, 3.36-44 eski biçimde eklenti ister
  GNOME_MAJOR="$(gnome-shell --version 2>/dev/null | grep -oE '[0-9]+' | head -n1 || true)"
  if [ -n "$GNOME_MAJOR" ] && [ "$GNOME_MAJOR" -lt 45 ]; then
    EXT_SRC="$DATA/gnome-extension/legacy/$EXT_UUID"
    say "==> GNOME yardımcı eklentisi (GNOME $GNOME_MAJOR, eski biçim): $EXT_DIR" \
        "==> GNOME helper extension (GNOME $GNOME_MAJOR, legacy format): $EXT_DIR"
  else
    EXT_SRC="$DATA/gnome-extension/$EXT_UUID"
    say "==> GNOME yardımcı eklentisi: $EXT_DIR" "==> GNOME helper extension: $EXT_DIR"
  fi
  [ -d "$EXT_DIR" ] || NEED_RELOGIN=1   # yeni eklenti (ilk kurulum ya da ad değişikliği)
  mkdir -p "$EXT_DIR"
  for f in "$EXT_SRC"/*; do
    n="$(basename "$f")"
    # asıl kodun adına özeti eklenir: GNOME aynı adlı dosyanın yenisini oturum boyunca okumaz
    [ "$n" != service.js ] || n="service-$(sha256sum "$f" | cut -c1-12).js"
    if ! cmp -s "$f" "$EXT_DIR/$n"; then
      NEED_RELOGIN=1   # çalışan GNOME'a sorulamazsa (aşağıda) yeniden oturum istenir
      cp "$f" "$EXT_DIR/$n"
    fi
    case "$n" in service-*) EXT_SERVICE="$n" ;; esac
  done
  for f in "$EXT_DIR"/service*.js; do      # önceki sürümlerin kodu
    if [ -e "$f" ] && [ "$(basename "$f")" != "${EXT_SERVICE:-}" ]; then rm -f "$f"; fi
  done
  if gnome-extensions enable "$EXT_UUID" 2>/dev/null; then
    say "    eklenti etkinleştirildi" "    extension enabled"
  else
    NEED_RELOGIN=1
  fi
  # yeni kod oturum kapatılmadan yüklenebiliyorsa yüklenir; çalışmayan özellik yoksa yeniden oturum istenmez
  case "$("$APP_DIR/kovmate" gnome-ext-reload 2>/dev/null || true)" in
    ok) NEED_RELOGIN=0 ;;
    relogin) NEED_RELOGIN=1 ;;
  esac
fi

progress 75
say "==> systemd kullanıcı servisi" "==> systemd user service"
install -m 0644 "$DATA"/linux/kovmate.service "$UNIT_DIR/kovmate.service"
if [ "$USER_BUS" = 1 ]; then
  systemctl --user daemon-reload
fi

progress 80
echo
"$APP_DIR/kovmate" list || true
echo
progress 88
if [ -n "${KOVMATE_UPDATE:-}" ]; then
  # güncelleme servisi önceki durumuna döndürür (kapatılmış servis ya da açılış ayarı değişmez)
  case "${KOVMATE_UPDATE_SERVICE:-none}" in
    enable|start) "$APP_DIR/kovmate" "$KOVMATE_UPDATE_SERVICE" || true ;;
  esac
elif [ "$USER_BUS" = 1 ]; then
  # açılışta başlatmayı aç ve servisi (yeniden) başlat; config hatalıysa başlatmaz
  "$APP_DIR/kovmate" enable || true
else
  say "!! Dosyalar kuruldu, ama servis BAŞLATILMADI: masaüstü oturumunun servis yöneticisine
   (systemd --user) bu terminalden ulaşılamıyor. Betik su, ssh ya da masaüstü dışı bir
   oturumdan çalıştırılmış olabilir.
   Masaüstünde oturum açıp oradaki bir terminalde şunu çalıştırın:
     kovmate enable" \
"!! Files installed, but the service was NOT STARTED: the desktop session's service manager
   (systemd --user) cannot be reached from this terminal. The script may have been run
   from su, ssh or a non-desktop session.
   Log in to the desktop and run this in a terminal there:
     kovmate enable"
fi
echo
if [ "$NEED_RELOGIN" = 1 ]; then
  if [ -n "${KOVMATE_UPDATE:-}" ]; then echo "##relogin"; fi
  say "!! GNOME eklentisi oturum yeniden açılınca devreye girer; o zamana kadar ekran kenarları,
   kısayollar ya da uçan pano çalışmayabilir. Açık işlerinizi kaydedip uygun olduğunuzda
   oturumu bir kez kapatıp açın; servis kendiliğinden başlar.
   Eklenti etkin değilse:
     gnome-extensions enable $EXT_UUID
     kovmate restart" \
"!! The GNOME extension takes effect after you log in again; until then screen edges,
   shortcuts or the flying clipboard may not work. Save your open work and log out and back
   in once when it suits you; the service starts by itself.
   If the extension is not enabled:
     gnome-extensions enable $EXT_UUID
     kovmate restart"
fi
progress 100
say "Kullanım:" "Usage:"
cat <<EOF
           kovmate status | restart | stop | start | enable | disable | log | uninstall
           kovmate --help
EOF
