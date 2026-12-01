# Bundled Android SDK Platform-Tools

Version: 37.0.1. All three official archives are distributed unmodified.

Source: https://dl.google.com/android/repository/repository2-1.xml

Documentation: https://developer.android.com/tools/releases/platform-tools

The archive sizes and SHA-1 values were checked against Google's repository
metadata during provisioning. `manifest.json` additionally pins SHA-256 for
each archive and every extracted file. Use `tools/vendor_adb.py --check` to
verify the committed archives. Only build-time restoration uses the network;
the installed application uses these archives offline.

Each original archive includes `platform-tools/NOTICE.txt` with the upstream
copyright and license notices. These files are retained and extracted with
the runtime, together with supporting libraries (including Windows DLLs).

Supported runtime hosts: macOS x86_64 and arm64 (universal binary), Windows
x86_64, Linux x86_64. The Linux archive includes libc++.so; other operating
system dependencies remain the host distribution's responsibility. Linux
ARM64 and Windows ARM64 native binaries are not included by this release.
