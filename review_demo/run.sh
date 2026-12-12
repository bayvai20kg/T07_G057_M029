#!/usr/bin/env bash
set -euo pipefail
demo_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
mode="${1:-offline}"
port="${2:-8765}"
case "$mode" in offline|online|custom|local-lite) ;; *) echo "Usage: bash review_demo/run.sh [offline|online|custom|local-lite] [port]" >&2; exit 2;; esac
venv="$demo_dir/.local/venv"
if [[ ! -x "$venv/bin/python" ]]; then
  python3 -m venv "$venv"
fi
if [[ ! -f "$venv/m29-requirements-installed" ]]; then
  "$venv/bin/python" -m pip install -r "$demo_dir/requirements.txt"
  touch "$venv/m29-requirements-installed"
fi
if [[ "$mode" != offline ]]; then
  case "$mode" in
    online) M29_CVAT_URL=https://app.cvat.ai ;;
    local-lite) M29_CVAT_URL=http://localhost:8080 ;;
    custom) read -r -p 'CVAT base URL: ' M29_CVAT_URL ;;
  esac
  M29_CVAT_MODE="$mode"
  if [[ -z "${M29_CVAT_ORG:-}" ]]; then read -r -p 'CVAT Organization slug: ' M29_CVAT_ORG; fi
  if [[ "$mode" != local-lite ]]; then
    read -r -p 'Three CVAT usernames separated by commas: ' M29_CVAT_USERS
  fi
  if [[ -z "${M29_CVAT_TOKEN:-}" ]]; then
    read -r -s -p 'CVAT Personal Access Token: ' M29_CVAT_TOKEN
    printf '\n'
  fi
  export M29_CVAT_URL M29_CVAT_ORG M29_CVAT_USERS M29_CVAT_TOKEN M29_CVAT_MODE
fi
cd -- "$demo_dir/.."
echo "Open in your browser: http://127.0.0.1:$port/"
exec "$venv/bin/python" -B -m review_demo.app --port "$port"
