"""Double-click launcher: starts the local platform and opens its browser UI."""
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
import webbrowser
from pathlib import Path


def main():
    root = Path(__file__).resolve().parent
    python = root / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not python.exists():
        subprocess.run([sys.executable, "-m", "venv", str(root / ".venv")], check=True)
    check = subprocess.run([str(python), "-c", "import fastapi, uvicorn, grpc, google.protobuf, websockets, slg_agent.web"], capture_output=True)
    if check.returncode:
        import shutil
        if shutil.which("uv"):
            subprocess.run(["uv", "pip", "install", "--python", str(python), "-e", str(root) + "[vision]"], check=True)
        else:
            subprocess.run([str(python), "-m", "ensurepip"], check=True)
            subprocess.run([str(python), "-m", "pip", "install", "-e", str(root) + "[vision]"], check=True)
    runtime = root / "runtime" / "workbench"
    runtime.mkdir(parents=True, exist_ok=True)
    for port in range(8765, 8776):
        url = f"http://127.0.0.1:{port}"
        try:
            with urllib.request.urlopen(url + "/api/health", timeout=.4) as response:
                if json.load(response).get("app") == "playops":
                    webbrowser.open(url)
                    return
        except Exception:
            pass
        with socket.socket() as sock:
            try:
                sock.bind(("127.0.0.1", port))
            except OSError:
                continue
        with (runtime / "server.log").open("a") as log:
            proc = subprocess.Popen([str(python), "-m", "slg_agent.web", "--root", str(root), "--port", str(port)],
                                    cwd=root, stdout=log, stderr=log,
                                    start_new_session=os.name != "nt", creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0)
        (runtime / "server.pid").write_text(str(proc.pid))
        for _ in range(60):
            try:
                with urllib.request.urlopen(url + "/api/health", timeout=.4) as response:
                    if json.load(response).get("app") == "playops":
                        webbrowser.open(url)
                        return
            except Exception:
                if proc.poll() is not None:
                    raise RuntimeError(f"工作台启动失败，日志：{runtime / 'server.log'}")
                time.sleep(.25)
    raise RuntimeError("工作台启动失败，请检查 runtime/workbench/server.log")


if __name__ == "__main__":
    main()
