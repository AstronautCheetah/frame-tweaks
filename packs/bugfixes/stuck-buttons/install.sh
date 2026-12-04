#!/bin/bash
# Release stuck Bluetooth keys and buttons: a user service that lets go of a key or mouse button a
# Bluetooth device still holds after losing its release (docs/research/stuck-modifiers.md).
source "${FRAME_TWEAKS_LIB:-$(dirname "$0")/../../../lib}/common.sh"
install -m755 "$TWEAK_DIR/frame-tweaks-stuck-buttons" "$BIN/"
# (ReadWritePaths needs the folder to exist when the service starts)
mkdir -p "$HOME/.config/systemd/user" "$HOME/.local/state/frame-tweaks/logs"
cp "$TWEAK_DIR/frame-tweaks-stuck-buttons.service" "$HOME/.config/systemd/user/"
sysctl_user daemon-reload
sysctl_user enable frame-tweaks-stuck-buttons.service
# (a failed unit's record cleared, so a reinstall starts it again whatever happened to it before)
sysctl_user reset-failed frame-tweaks-stuck-buttons.service 2>/dev/null || true
sysctl_user restart frame-tweaks-stuck-buttons.service
say "$(t 'Stuck Bluetooth keys and buttons are now released by themselves: %s' "$("$BIN/frame-tweaks-stuck-buttons" --status)")"
