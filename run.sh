#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
export PYTHONDONTWRITEBYTECODE=1
for candidate in "${WORKOUT_PYTHON:-}" "$HOME/.venv311/bin/python" "$PWD/.venv/bin/python" "${VIRTUAL_ENV:+$VIRTUAL_ENV/bin/python}" "$(command -v python3.11 || true)" "$(command -v python3 || true)"; do
  if [[ -x "$candidate" ]] && "$candidate" -c 'import sys
assert sys.version_info[:2] == (3, 11)
import flask, cv2, numpy, mediapipe' 2>/dev/null; then
    if [[ "${1:-}" == "--check" ]]; then
      echo "Python 3.11 环境可用  $candidate"
      exec "$candidate" -m tools.preflight
    fi
    exec "$candidate" main.py "$@"
  fi
done
echo "没有找到可加载 Flask、OpenCV、NumPy 和 MediaPipe 的 Python 3.11 环境。请检查 ~/.venv311。" >&2
exit 1
