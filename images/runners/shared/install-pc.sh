#!/usr/bin/env bash
set -euo pipefail

install-packages \
      lib32-glibc lib32-gcc-libs lib32-mesa lib32-vulkan-icd-loader \
      lib32-vulkan-intel lib32-vulkan-radeon lib32-libpulse lib32-gnutls \
      lib32-libxcrypt-compat lib32-libx11 lib32-alsa-plugins lib32-fontconfig \
      lib32-libxss lib32-libxinerama lib32-libnm lib32-libva lib32-nss lib32-pipewire \
      lib32-libgpg-error lib32-systemd libxcrypt-compat xdg-user-dirs zenity \
      bubblewrap xdg-utils lsb-release lsof usbutils nss libxss libnotify \
      gtk3 desktop-file-utils libarchive sway xorg-xauth xorg-xprop
# Arch ships Sway with CAP_SYS_NICE. A nested compositor needs no such
# privilege and cannot start under a restricted capability bounding set.
if [ -n "$(getcap /usr/bin/sway)" ]; then setcap -r /usr/bin/sway; fi
