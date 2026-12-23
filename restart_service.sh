#!/usr/bin/env bash
set -euo pipefail

# Script untuk reload konfigurasi systemd dan restart service Web/PWA pdf-converter
# di Raspberry Pi OS / Ubuntu / CachyOS.
#
# Secara default menunggu sampai semua job konversi aktif/antre selesai sebelum restart.
#
# Penggunaan:
#   ./restart_service.sh
#   ./restart_service.sh nama-service-lain.service
#   ./restart_service.sh --port 8000 --timeout 600
#   ./restart_service.sh --force

SERVICE_NAME="${SERVICE_NAME:-pdfmulti-web.service}"
SERVICE_PORT="${SERVICE_PORT:-8000}"
WAIT_TIMEOUT="${RESTART_WAIT_TIMEOUT:-0}"  # 0 = tunggu sampai semua job selesai
POLL_INTERVAL="${RESTART_POLL_INTERVAL:-5}"
FORCE_RESTART=0
POSITIONAL_SERVICE=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --force|-f)
      FORCE_RESTART=1
      shift
      ;;
    --port)
      if [[ $# -lt 2 ]] || ! [[ "$2" =~ ^[0-9]+$ ]]; then
        echo "Error: --port membutuhkan angka port yang valid." >&2
        exit 1
      fi
      SERVICE_PORT="$2"
      shift 2
      ;;
    --timeout)
      if [[ $# -lt 2 ]] || ! [[ "$2" =~ ^[0-9]+$ ]]; then
        echo "Error: --timeout membutuhkan angka detik (>= 0)." >&2
        exit 1
      fi
      WAIT_TIMEOUT="$2"
      shift 2
      ;;
    --help|-h)
      echo "Penggunaan: $0 [SERVICE_NAME] [--port PORT] [--timeout DETIK] [--force]"
      echo "  --port PORT      Port web service untuk cek /api/system (default: ${SERVICE_PORT})"
      echo "  --timeout DETIK  Maksimal waktu tunggu job selesai; 0 = tanpa batas (default: ${WAIT_TIMEOUT})"
      echo "  --force, -f      Langsung restart tanpa menunggu job aktif"
      exit 0
      ;;
    *)
      POSITIONAL_SERVICE="$1"
      shift
      ;;
  esac
done

if [[ -n "${POSITIONAL_SERVICE}" ]]; then
  SERVICE_NAME="${POSITIONAL_SERVICE}"
fi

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

query_active_jobs() {
  python3 - "$SERVICE_PORT" <<'PY'
import json
import sys
import urllib.request

port = sys.argv[1]
url = f"http://127.0.0.1:{port}/api/system"
try:
    with urllib.request.urlopen(url, timeout=3) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    active = int(data.get("active_jobs") or 0)
    queued = int(data.get("queued_jobs") or 0)
    print(f"{active} {queued}")
except Exception:
    print("UNREACHABLE")
PY
}

echo "==> [1/4] Memeriksa job konversi aktif di port ${SERVICE_PORT}..."
if [[ "${FORCE_RESTART}" -eq 1 ]]; then
  echo "    Mode --force aktif: melewati pengecekan job."
else
  start_ts="$(date +%s)"
  last_msg=""
  while true; do
    status_out="$(query_active_jobs)"
    if [[ "${status_out}" == "UNREACHABLE" ]]; then
      echo "    Endpoint /api/system tidak merespons (service mungkin mati). Lanjut restart."
      break
    fi

    read -r active_jobs queued_jobs <<< "${status_out}"
    total_jobs=$((active_jobs + queued_jobs))
    if [[ "${total_jobs}" -eq 0 ]]; then
      echo "    Tidak ada job aktif/antre. Aman untuk restart."
      break
    fi

    elapsed=$(( $(date +%s) - start_ts ))
    msg="    Menunggu job selesai: ${active_jobs} jalan, ${queued_jobs} antre (${elapsed}s)..."
    if [[ "${msg}" != "${last_msg}" ]]; then
      echo "${msg}"
      last_msg="${msg}"
    fi

    if [[ "${WAIT_TIMEOUT}" -gt 0 && "${elapsed}" -ge "${WAIT_TIMEOUT}" ]]; then
      echo "Error: batas waktu tunggu ${WAIT_TIMEOUT}s tercapai sementara masih ada ${active_jobs} job jalan & ${queued_jobs} job antre." >&2
      echo "Restart dibatalkan agar job tidak terpotong. Gunakan --force jika ingin tetap restart." >&2
      exit 1
    fi

    sleep "${POLL_INTERVAL}"
  done
fi

echo "==> [2/4] Reload konfigurasi systemd (daemon-reload)..."
"${SUDO[@]}" systemctl daemon-reload

echo "==> [3/4] Restart service: ${SERVICE_NAME}..."
if ! "${SUDO[@]}" systemctl restart "${SERVICE_NAME}"; then
  echo ""
  echo "Gagal merestart ${SERVICE_NAME}. Log terakhir:" >&2
  "${SUDO[@]}" journalctl -u "${SERVICE_NAME}" -n 30 --no-pager || true
  exit 1
fi

sleep 1

echo "==> [4/4] Status service ${SERVICE_NAME}:"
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
