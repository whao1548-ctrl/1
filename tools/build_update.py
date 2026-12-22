"""Build a single executable installer containing an explicit source allowlist."""
import base64
import hashlib
import io
from pathlib import Path
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
HEADER = r'''#!/bin/bash
set -eu
temp=$(mktemp -d)
trap 'status=$?; rm -rf -- "$temp"; if [ "$status" != 0 ] && [ -t 0 ]; then read -r -p "按回车关闭窗口…" _; fi' EXIT
python3 - "$0" "$temp" <<'EXTRACT'
import base64, hashlib, io, pathlib, sys, zipfile
payload = pathlib.Path(sys.argv[1]).read_bytes().split(b"\n#PAYLOAD\n", 1)[1]
raw = base64.b64decode(payload)
if hashlib.sha256(raw).hexdigest() != "DIGEST":
    raise SystemExit("文件不完整，请重新传输。")
with zipfile.ZipFile(io.BytesIO(raw)) as archive:
    archive.extractall(sys.argv[2])
    for entry in archive.infolist():
        if entry.filename.endswith((".sh", ".desktop")):
            (pathlib.Path(sys.argv[2]) / entry.filename).chmod(0o755)
EXTRACT
python3 -B "$temp/tools/install_update.py" "$@"
exit 0
#PAYLOAD
'''


def build(dest):
    files = [p for glob in ("*.py", "*.sh", "*.desktop", "*.md", "requirements.txt",
             "pose_landmarker_lite.task", "app/**/*.py", "tools/*.py", "tests/*.py",
             "templates/*.html", "static/*.css", "static/*.js")
             for p in ROOT.glob(glob) if p.name != dest.name]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for item in sorted(files):
            archive.write(item, item.relative_to(ROOT))
    raw = buf.getvalue()
    dest.write_bytes(HEADER.replace("DIGEST", hashlib.sha256(raw).hexdigest()).encode()
                     + base64.encodebytes(raw))
    dest.chmod(0o755)
    print(dest, len(files), dest.stat().st_size)


if __name__ == "__main__":
    build(Path(sys.argv[1]).resolve() if len(sys.argv)>1 else ROOT.parent / "Fitness-Update.sh")
