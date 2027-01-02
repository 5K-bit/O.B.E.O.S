#!/usr/bin/env bash
# Start O.B.E.O.S. inside WSL with D.A.I.S.E. on the model that Windows is already running.
#   BLACKFONG_WINDOWS_PYTHON=/mnt/c/.../python.exe tools/daise-wsl.sh            open her chat page
#   BLACKFONG_WINDOWS_PYTHON=/mnt/c/.../python.exe tools/daise-wsl.sh <command>  run any blackfong command
set -euo pipefail

repo="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/.." && pwd)"
port="${BLACKFONG_WINDOWS_MODEL_PORT:-11435}"
export BLACKFONG_OLLAMA_URL="http://127.0.0.1:$port"
model_answers() { curl -fs -m 10 -o /dev/null "$BLACKFONG_OLLAMA_URL/api/version"; }

if ! model_answers; then
  : "${BLACKFONG_WINDOWS_PYTHON:?set it to a Windows python.exe, as a /mnt/... path}"
  log="${XDG_CACHE_HOME:-$HOME/.cache}/daise-model-link.log"
  mkdir -p "$(dirname "$log")"
  setsid python3 "$repo/tools/windows_model_link.py" "$BLACKFONG_WINDOWS_PYTHON" --port "$port" \
    >"$log" 2>&1 </dev/null &
  for _ in $(seq 20); do
    model_answers && break
    sleep 0.5
  done
  if ! model_answers; then
    echo "The model on Windows did not answer. Is Ollama running there? Details: $log" >&2
    exit 1
  fi
fi

if [ "$#" -eq 0 ]; then
  page="${BLACKFONG_HUD_PORT:-8098}"
  # The always-on containers already run the event API here.
  export BLACKFONG_EVENT_API_ENABLED="${BLACKFONG_EVENT_API_ENABLED:-0}"
  echo "D.A.I.S.E. will be at http://localhost:$page (Ctrl+C stops her)."
  set -- hud --host 127.0.0.1 --port "$page" --no-open-browser
fi
exec blackfong "$@"
