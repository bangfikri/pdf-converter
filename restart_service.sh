#!/usr/bin/env bash
set -euo pipefail

# Script untuk reload konfigurasi systemd dan restart service Web/PWA pdf-converter
# di Raspberry Pi OS / Ubuntu / CachyOS.
#
# Penggunaan:
#   ./restart_service.sh
#   ./restart_service.sh nama-service-lain.service

SERVICE_NAME="${1:-${SERVICE_NAME:-pdfmulti-web.service}}"

if [[ "${EUID}" -eq 0 ]]; then
  SUDO=()
else
  if command -v sudo >/dev/null 2>&1; then
    SUDO=(sudo)
  else
    echo "Error: script ini perlu dijalankan sebagai root atau dengan sudo." >&2
    exit 1
  fi
fi

echo "==> [1/3] Reload konfigurasi systemd (daemon-reload)..."
"${SUDO[@]}" systemctl daemon-reload

echo "==> [2/3] Restart service: ${SERVICE_NAME}..."
if ! "${SUDO[@]}" systemctl restart "${SERVICE_NAME}"; then
  echo ""
  echo "Gagal merestart ${SERVICE_NAME}. Log terakhir:" >&2
  "${SUDO[@]}" journalctl -u "${SERVICE_NAME}" -n 30 --no-pager || true
  exit 1
fi

sleep 1

echo "==> [3/3] Status service ${SERVICE_NAME}:"
if ! "${SUDO[@]}" systemctl is-active --quiet "${SERVICE_NAME}"; then
  "${SUDO[@]}" systemctl status "${SERVICE_NAME}" --no-pager -l || true
  echo ""
  echo "Service tidak aktif. Log terakhir:" >&2
  "${SUDO[@]}" journalctl -u "${SERVICE_NAME}" -n 30 --no-pager || true
  exit 1
fi

"${SUDO[@]}" systemctl status "${SERVICE_NAME}" --no-pager -l | head -n 15
echo ""
echo "Selesai! ${SERVICE_NAME} sudah aktif dengan perubahan terbaru."
echo "Pantau log real-time: journalctl -u ${SERVICE_NAME} -f"
