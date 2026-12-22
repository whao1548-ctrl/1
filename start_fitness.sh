#!/usr/bin/env bash
set -eu
cd "$(dirname "$0")"
if [[ "${1:-}" == "--check" ]]; then exec bash run.sh --check; fi
echo "正在打开健身训练系统。训练时请保留这个窗口。"
bash run.sh --host 0.0.0.0 --browser || {
  echo "启动失败，请查看上方提示。"
  if [[ -t 0 ]]; then read -r -p "按回车关闭窗口…" _; fi
  exit 1
}
