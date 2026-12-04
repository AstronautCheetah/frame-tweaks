#!/bin/bash
source "${FRAME_TWEAKS_LIB:-$(dirname "$0")/../../../lib}/common.sh"
sysctl_user disable --now frame-tweaks-stuck-buttons.service 2>/dev/null || true
remove_files "$BIN/frame-tweaks-stuck-buttons" "$HOME/.config/systemd/user/frame-tweaks-stuck-buttons.service"
sysctl_user daemon-reload || true
