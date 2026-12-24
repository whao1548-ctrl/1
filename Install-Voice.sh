#!/usr/bin/env bash
set -euo pipefail
voice_dir="$HOME/.local/share/workout-voice"
mkdir -p "$voice_dir"
stage=$(mktemp -d "$voice_dir/install.XXXXXX")
trap 'result=$?; rm -rf -- "$stage"; if [[ -t 0 ]]; then if ((result)); then echo "安装未完成，请查看上方错误。"; fi; read -r -p "按回车关闭窗口" _ || true; fi' EXIT
if ! command -v aplay >/dev/null || ! command -v curl >/dev/null; then
    sudo apt-get update
    sudo apt-get install -y alsa-utils curl
fi
python="$HOME/.venv311/bin/python"
if [[ ! -x "$python" ]]; then python=python3; fi
if ! "$python" -m venv "$voice_dir/venv"; then
    sudo apt-get update
    sudo apt-get install -y python3-venv
    python3 -m venv "$voice_dir/venv"
fi
"$voice_dir/venv/bin/python" -m pip install 'piper-tts==1.3.0'
model=zh_CN-huayan-medium.onnx
base=https://huggingface.co/rhasspy/piper-voices/resolve/main/zh/zh_CN/huayan/medium
for file in "$model" "$model.json"; do
    curl --fail --location --retry 3 --connect-timeout 20 "$base/$file" -o "$stage/$file"
done
(cd "$stage" && echo "9929917bf8cabb26fd528ea44d3a6699c11e87317a14765312420be230be0f3d  $model" | sha256sum -c -)
echo "训练开始，请保持动作平稳。" | "$voice_dir/venv/bin/piper" -m "$stage/$model" -f "$stage/test.wav"
mv "$stage/$model.json" "$stage/$model" "$voice_dir/"
echo "语音已安装，正在通过树莓派播放试听。"
aplay -q "$stage/test.wav"
