#!/usr/bin/env bash
# kovmate Linux kurulumu (Ubuntu 26.04 / GNOME için test edilmiş akış)
set -euo pipefail
cd "$(dirname "$0")"
DATA="$(cd ../data 2>/dev/null && pwd || pwd)"   # paket: ../data; eski düz düzen: aynı klasör

# Paket düzeni: betikler scripts/, veri dosyaları (arayüz, şablonlar, udev/systemd dosyaları,
# GNOME eklentisi) data/ altında. Kurulu programda hepsi tek klasördedir.
# Fareyle kurulum: paketin en üstündeki Install-Linux.sh (sağ tık → Program Olarak Çalıştır)
# (install-linux.sh --web: tarayıcıda kurulum).
# Kanal: --channel 1|2|3 (yalnız ilk kurulumda, config yokken bu bilgisayarın config'ini seçer).
# Dil / language: ./install-linux.sh --lang en  (ya da KOVMATE_LANG=en).
# Verilmezse mevcut config'teki dil (language = "en"), o da yoksa Türkçe.
# Kuruluysa aynı komut günceller (paket daha yeni) ya da onarır (aynı sürüm); config korunur,
# sürüm değişiyorsa önce config_backup/before_v<sürüm>_<tarih>/ altına kopyalanır. Paket kurulu
# sürümden eskiyse durur: --force ile eski sürüme geçilir.
# Uygulamadan/servisten güncelleme (kovmate_update.py): KOVMATE_UPDATE=1; yönetici adımı atlanır (izin
# dosyaları aynı ya da az önce yenilendi), servis KOVMATE_UPDATE_SERVICE'e göre: enable | start | none.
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
# 2.1-rc2 ve öncesi eski ürün adıyla kuruluyordu (mx-edge-switch); kurulumda yeni ada geçirilir
LEGACY_CFG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/mx-edge-switch"
if [ -z "$L" ]; then
  # dil settings.json'da; app_moved yoksa ayarlar henüz yapılandırma dosyasındadır (26.12'nin ilk paketleri ve öncesi)
  if grep -qs '"app_moved": true' "$CFG_DIR/settings/settings.json"; then
    if grep -qs '"language": "en"' "$CFG_DIR/settings/settings.json"; then L=en; fi
  elif grep -qsE '^[[:space:]]*language[[:space:]]*=[[:space:]]*"en' "$CFG_DIR/config/common_config.toml" "$CFG_DIR/common_config.toml" "$CFG_DIR/ortak.toml" "$CFG_DIR/config.toml" \
       "$LEGACY_CFG_DIR/common_config.toml" "$LEGACY_CFG_DIR/ortak.toml" "$LEGACY_CFG_DIR/config.toml"; then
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
  exec python3 "$(pwd)/install_server.py" ${LANG_ARG:+--lang "$LANG_ARG"}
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
LEGACY_APP_DIR="$HOME/.local/share/mx-edge-switch"

# Kaldırma: kurulu programın kendi kaldırma komutu (yoksa paketteki) kullanılır
if [ -n "$UNINSTALL" ]; then
  MX="$APP_DIR/scripts/kovmate.py"
  [ -f "$MX" ] || MX="$APP_DIR/kovmate.py"   # 2.1-rc8 ve öncesinin düzeni
  [ -f "$MX" ] || MX="$(pwd)/kovmate.py"   # eski adla kurulum da temizlenir
  progress 3
  say "==> kovmate kaldırılıyor" "==> Uninstalling kovmate"
  if [ -n "$PURGE" ]; then
    KOVMATE_LANG="$L" exec python3 "$MX" uninstall -y --purge
  fi
  KOVMATE_LANG="$L" exec python3 "$MX" uninstall -y
fi

VERSION="$(cat "$DATA/VERSION" 2>/dev/null || echo ?)"
INSTALLED="$(tr -d '[:space:]' 2>/dev/null < "$APP_DIR/data/VERSION" || true)"
[ -n "$INSTALLED" ] || INSTALLED="$(tr -d '[:space:]' 2>/dev/null < "$APP_DIR/VERSION" || true)"   # 2.1-rc8 ve öncesi
if [ -z "$INSTALLED" ]; then   # eski adla kurulu (mx-edge-switch)
  INSTALLED="$(tr -d '[:space:]' 2>/dev/null < "$LEGACY_APP_DIR/VERSION" || true)"
fi
# paket sürümü kurulu sürüme göre: newer | same | older | unknown (2.0-rc8 < 2.0 < 2.0.1)
CMP="$(python3 -c '
import re, sys
def p(v):
    m = re.match(r"\s*(\d+)\.(\d+)(?:\.(\d+))?(?:-rc(\d+))?", v)
    return None if not m else (int(m[1]), int(m[2]), int(m[3] or 0), int(m[4]) if m[4] else 10 ** 9)
a, b = p(sys.argv[1]), p(sys.argv[2])
print("unknown" if a is None or b is None else "newer" if a > b else "same" if a == b else "older")
' "$VERSION" "$INSTALLED")"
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
# Eski addan geçiş: eski servis durdurulup kaldırılır, config ~/.config/kovmate'e taşınır, eski
# program dosyaları, komut, menü kaydı ve GNOME eklentisi silinir (eski udev kuralları aşağıda).
if [ -d "$LEGACY_APP_DIR" ] || [ -d "$LEGACY_CFG_DIR" ] || [ -f "$UNIT_DIR/mx-edge-switch.service" ]; then
  python3 "$(pwd)/kovmate.py" migrate-legacy || true
fi
# Sürüm değişiyorsa config önce yedeklenir (config_backup/before_v<sürüm>_<tarih>/)
# (2.1-rc9'dan beri config dosyaları config/, settings.json settings/ altında; eski düzende kökte)
HAVE_TOML=""
for t in "$CFG_DIR"/config/*.toml "$CFG_DIR"/*.toml; do [ -f "$t" ] && HAVE_TOML=1; done
if [ -n "$INSTALLED" ] && [ "$CMP" != same ] && [ -n "$HAVE_TOML" ]; then
  BK="$CFG_DIR/config_backup/before_v${VERSION}_$(date +%Y%m%d-%H%M%S)"
  mkdir -p "$BK"
  for t in "$CFG_DIR"/config/*.toml "$CFG_DIR"/*.toml; do
    if [ -f "$t" ]; then cp -p "$t" "$BK/"; fi
  done
  for j in "$CFG_DIR/settings/settings.json" "$CFG_DIR/settings.json"; do
    if [ -f "$j" ]; then cp -p "$j" "$BK/"; break; fi
  done
  say "    yapılandırma yedeklendi: $BK" "    config backed up: $BK"
fi
# Çalışan servis dosyalar taşınırken eski yerlere yazmasın (sonunda yeniden başlatılır)
if [ -n "$INSTALLED" ] && [ "$USER_BUS" = 1 ]; then
  systemctl --user stop kovmate.service > /dev/null 2>&1 || true
fi
progress 10
say "==> Program dosyaları: $APP_DIR" "==> Program files: $APP_DIR"
# 2.1-rc9 düzeni: betikler scripts/, veri dosyaları data/ altında
mkdir -p "$APP_DIR/scripts" "$APP_DIR/data" "$CFG_DIR" "$UNIT_DIR"
for f in kovmate.py kovmate_monitor.py kovmate_setup.py kovmate_history.py kovmate_i18n.py kovmate_update.py kovmate_clipboard.py kovmate_shared.py kovmate_profile.py kovmate_brief.py; do
  install -m 0644 "$f" "$APP_DIR/scripts/$f"
done
chmod 0755 "$APP_DIR/scripts/kovmate.py"
for f in VERSION setup_ui.html ui_layout.js lang.tr_en.json; do
  install -m 0644 "$DATA/$f" "$APP_DIR/data/$f"
done
# paketin çıkış zamanı (2.2); pakette yoksa eskisi de kalmasın
if [ -f "$DATA/BUILD" ]; then install -m 0644 "$DATA/BUILD" "$APP_DIR/data/BUILD"; else rm -f "$APP_DIR/data/BUILD"; fi
# 2.1-rc25: logo ve simgeler (uygulama menüsündeki simge buradan)
mkdir -p "$APP_DIR/data/icons"
for f in "$DATA"/icons/*; do
  [ -f "$f" ] && install -m 0644 "$f" "$APP_DIR/data/icons/$(basename "$f")"
done
# 2.1-rc8 ve öncesinde hepsi program klasörünün kökündeydi; v2.0-rc4 ve öncesi lang_en.json
for f in kovmate.py kovmate_monitor.py kovmate_setup.py kovmate_history.py kovmate_i18n.py \
         VERSION setup_ui.html lang.tr_en.json lang_en.json; do
  rm -f "$APP_DIR/$f"
done
rm -rf "$APP_DIR/__pycache__"
# uygulama menüsü: "kovmate" (kovmate setup: servis, komutlar, ayarlar)
mkdir -p "$HOME/.local/share/applications"
sed -e "s|@BIN@|$HOME/.local/bin/kovmate|" -e "s|@ICON@|$APP_DIR/data/icons/kovmate-icon.svg|" "$DATA"/linux/kovmate-setup.desktop \
  > "$HOME/.local/share/applications/kovmate-setup.desktop"
chmod 0644 "$HOME/.local/share/applications/kovmate-setup.desktop"
# 2.1-rc39 (kullanıcı: "Linuxta uninstall kovmate olarak olabilir"): kaldırma ayrı menü kaydı
sed -e "s|@BIN@|$HOME/.local/bin/kovmate|" -e "s|@ICON@|$APP_DIR/data/icons/kovmate-icon.svg|" "$DATA"/linux/kovmate-uninstall.desktop \
  > "$HOME/.local/share/applications/kovmate-uninstall.desktop"
chmod 0644 "$HOME/.local/share/applications/kovmate-uninstall.desktop"
update-desktop-database "$HOME/.local/share/applications" > /dev/null 2>&1 || true
# v1.2 ve öncesinden kalan ayrı betikler artık 'kovmate <komut>' içinde
rm -f "$APP_DIR/check_config.py" "$APP_DIR/restart-linux.sh" "$APP_DIR/uninstall-linux.sh"
mkdir -p "$HOME/.local/bin"
for old in mx-edge-switch-restart mx-edge-switch-uninstall; do
  if [ -L "$HOME/.local/bin/$old" ]; then rm -f "$HOME/.local/bin/$old"; fi
done
cat > "$HOME/.local/bin/kovmate" <<EOF
#!/bin/sh
# kovmate komutu (kurulumla eklendi). Yardım: kovmate --help
exec python3 "$APP_DIR/scripts/kovmate.py" "\$@"
EOF
chmod 0755 "$HOME/.local/bin/kovmate"
progress 25
say "==> Komut: kovmate  (yardım: kovmate --help)" "==> Command: kovmate  (help: kovmate --help)"

# Config: v1.x düzeni (config.toml, ortak.toml) dönüştürülür; bu bilgisayarın config'i settings.json'a
# yazılır ve donanıma uyup uymadığı denetlenir. 2.1-rc5'ten beri pakette hazır config yok: config
# yoksa uygulama ilk açılışta kurulum sihirbazını gösterir. --lang verildiyse dil config'e yazılır.
progress 30
rm -rf "$APP_DIR/templates"            # 2.1-rc4 ve öncesinin şablonları
INIT_ARGS=()
[ -n "$LANG_ARG" ] && INIT_ARGS+=(--lang "$L")
case "$CHANNEL" in 1|2|3) INIT_ARGS+=(--channel "$CHANNEL") ;; esac
KOVMATE_LANG="$L" python3 "$APP_DIR/scripts/kovmate.py" init-config ${INIT_ARGS[@]+"${INIT_ARGS[@]}"} || true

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
# kovmate_monitor.py setup-linux ile yapılmış eski kurulum dosyaları (aynı işi görür)
sudo rm -f /etc/udev/rules.d/60-mx-monitor-i2c.rules /etc/modules-load.d/mx-monitor-i2c.conf
# eski ürün adıyla (mx-edge-switch, 2.1-rc2 ve öncesi) kurulan kurallar
sudo rm -f /etc/udev/rules.d/70-mx-edge-switch.rules /etc/udev/rules.d/60-mx-edge-switch-i2c.rules \
  /etc/modules-load.d/mx-edge-switch-i2c.conf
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
  # kurulum internete çıkmaz; GNOME masaüstünde python3-gi hazır gelir
  python3 -c "import gi; from gi.repository import Gio" 2>/dev/null || \
    say "!! python3-gi paketi yok; ekran kenarı ve kısayollar bu paketle çalışır. Kurmak için:
     sudo apt install python3-gi" \
"!! The python3-gi package is missing; screen edges and shortcuts need it. To install it:
     sudo apt install python3-gi"
  if gnome-extensions enable "$EXT_UUID" 2>/dev/null; then
    say "    eklenti etkinleştirildi" "    extension enabled"
  else
    NEED_RELOGIN=1
  fi
  # yeni kod oturum kapatılmadan yüklenebiliyorsa yüklenir; çalışmayan özellik yoksa yeniden oturum istenmez
  case "$(python3 - "$APP_DIR/scripts" 2>/dev/null <<'PY' || true
import sys
sys.path.insert(0, sys.argv[1])
import kovmate
st = kovmate.gnome_ext_reload()
print("" if st is None else "relogin" if st["missing"] else "ok")
PY
)" in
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
python3 "$APP_DIR/scripts/kovmate.py" list || true
echo
progress 88
if [ -n "${KOVMATE_UPDATE:-}" ]; then
  # güncelleme servisi önceki durumuna döndürür (kapatılmış servis ya da açılış ayarı değişmez)
  case "${KOVMATE_UPDATE_SERVICE:-none}" in
    enable|start) python3 "$APP_DIR/scripts/kovmate.py" "$KOVMATE_UPDATE_SERVICE" || true ;;
  esac
elif [ "$USER_BUS" = 1 ]; then
  # açılışta başlatmayı aç ve servisi (yeniden) başlat; config hatalıysa başlatmaz
  python3 "$APP_DIR/scripts/kovmate.py" enable || true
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
