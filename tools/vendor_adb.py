"""Build-time provisioning only. End-user installs use bundled archives offline.

Fetch files pinned in manifest.json from Google's official repository, or verify
all three bundles with --check. Changing versions requires reviewing a new
official repository manifest and generating a reviewed checksum manifest.
"""
import argparse
import hashlib
import json
import urllib.request
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description="Verify or restore the pinned official ADB archives")
    parser.add_argument("--check", action="store_true", help="Verify local files without network requests")
    args = parser.parse_args()
    folder = Path(__file__).resolve().parents[1] / "src/slg_agent/vendor/adb"
    manifest = json.loads((folder / "manifest.json").read_text())
    for host, package in manifest["hosts"].items():
        path = folder / package["archive"]
        data = path.read_bytes() if path.exists() else b""
        valid = lambda b: len(b) == package["size"] and hashlib.sha256(b).hexdigest() == package["sha256"]
        if not valid(data):
            if args.check:
                raise SystemExit(f"Checksum mismatch or missing archive: {path.name}")
            if not package["url"].startswith("https://dl.google.com/android/repository/platform-tools_"):
                raise SystemExit("Unexpected archive source")
            with urllib.request.urlopen(package["url"], timeout=60) as response:
                data = response.read(package["size"] + 1)
            if not valid(data):
                raise SystemExit(f"Official archive checksum mismatch: {host}")
            temporary = path.with_suffix(".tmp")
            temporary.write_bytes(data)
            temporary.replace(path)
        print(f"{host}: {manifest['version']} SHA-256 OK")


if __name__ == "__main__":
    main()
