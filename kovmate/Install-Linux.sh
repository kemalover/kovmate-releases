#!/usr/bin/env bash
# kovmate Linux kurulum başlatıcısı / installer launcher.
# Dosyalar'da: sağ tık → "Program Olarak Çalıştır" (Run as a Program). Terminalde: bash Install-Linux.sh
# Kurulum sayfası tarayıcıda açılır; gio launch ya da .desktop izni gerekmez.
cd "$(dirname "$(readlink -f "$0")")" || exit 1
exec bash scripts/install-linux.sh --web "$@"
