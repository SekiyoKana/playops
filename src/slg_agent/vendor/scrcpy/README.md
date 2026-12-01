# scrcpy video runtime

Bundled scrcpy-server 3.3.3 from the official Genymobile/scrcpy release.
The pinned 3.x protocol is used by live_video.py; do not replace the server without updating the demuxer.
manifest.json records the source URL, version, size, and SHA-256. LICENSE preserves the upstream Apache-2.0 license.

Only video is enabled. The server is pushed to /data/local/tmp and executed through app_process; no Android app installation or root is required. Each hub uses a unique localabstract socket and removes its ADB forward on exit.
