#!/usr/bin/env bash
# Install the recovery companion on an existing compatible controller only.
set -euo pipefail
cd "$(dirname "$0")"
base=/opt/xenoid-fleet-panel
target=$base/loop-recovery
[[ $EUID == 0 && ! -L "$target" && -x "$base/current/venv/bin/python" ]]
sha256sum --check --status SHA256SUMS
(
    cd "$base/current"
    sha256sum --check --status <<'SUMS'
b73cff2ab3ac6b8020a33f4e3035cba7f674bc2fd21b726c6848be321ae354db  device_scripts.py
e88c59ad3555aaadb28c061e2eb8d486c3ba3a4d5a108a3a4842eb5dba07354e  qa_ui_reader.py
SUMS
)
case "$(systemctl show -p ActiveState --value xenoid-qa-recovery.service)" in
    inactive|failed) ;;
    *)
    echo 'Wait for the current recovery check to finish.' >&2
    exit 1
    ;;
esac
install -d -o root -g root -m 0755 "$target"
for file in play.py sleep_token.py host.py controller.py; do
    install -o root -g root -m 0644 "$file" "$target/$file.new"
    mv -fT "$target/$file.new" "$target/$file"
done
for ext in service timer; do
    install -o root -g root -m 0644 "xenoid-qa-recovery.$ext" /etc/systemd/system/
done
systemctl daemon-reload
systemctl enable --now xenoid-qa-recovery.timer
systemctl is-active --quiet xenoid-qa-recovery.timer
