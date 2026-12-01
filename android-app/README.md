# PLAYOPS Link — Android 局域网控制端

> **兼容性更新**：旧包是 minSdk 30（Android 11+），在 Android 8–10 上安装会报
> “解析软件包时出现问题”。当前包已降到 **minSdk 26（Android 8.0+）**，并增加
> MediaProjection 截图回退。

Sideloaded Android companion for the PLAYOPS workbench. It holds a single outbound
WebSocket to the workbench and executes a small, fixed set of device actions through
an `AccessibilityService` (screenshots, taps, swipes, back, app launch, app list,
foreground app). No ADB, root, or shell is used at runtime.

- App id: `com.playops.link`
- Version: **1.3.3**, versionCode **8**
- Accelerated swipes retain a single pointer through continued accessibility strokes. The optional `acceleration` value ranges from -1 to 1; positive values increase release velocity. LAN clients advertise `swipe_acceleration`. ADB uses a fixed `GestureReceiver` endpoint guarded by `android.permission.DUMP`, with the accessibility service enabled by the user.
- Min / target / compile SDK: **26 / 35 / 35** (Android 8.0+)
- Screenshots: `AccessibilityService.takeScreenshot` on Android 11+, and a
  `MediaProjection` fallback on Android 8–10 (a one-time screen-capture consent
  is requested when connecting)
- Kotlin 2.0.21, Android Gradle Plugin 8.7.3, Gradle 8.9, OkHttp 4.12.0
- Text entry: `input_text` sets and verifies a focused, editable, non-password field through accessibility. The workbench accepts user-provided phone numbers, SMS login codes, and explicitly authorized real-name fields through current-goal answer references. Identity input requires the `identity_input` capability and supports UTF-8 names and 18-character identity numbers. The fixed ADB text receiver requires the platform DUMP permission. Password entry is unsupported. Authentication reconnects refresh version and capability metadata.
- UI language: 中文

---

## Build

Prerequisites:

- JDK 17+ (tested with JDK 21 at `/usr/bin/java`)
- Android SDK with platform `android-35` and build-tools `35.0.0`
- Network access to Google Maven and Maven Central on the first build
- `local.properties` points at your local Android SDK:

  ```properties
  sdk.dir=/path/to/Android/sdk
  ```

Build the debug APK (the Gradle wrapper downloads Gradle 8.9 if it is not cached):

```bash
cd android-app
./gradlew :app:assembleDebug
```

Optional checks:

```bash
./gradlew :app:lintDebug      # currently reports "No issues found"
```

Outputs:

- Deliverable copy: `android-app/build-output/playops-link-debug.apk`
- Normal Gradle output: `android-app/app/build/outputs/apk/debug/app-debug.apk`

To refresh the deliverable copy after a rebuild:

```bash
cp app/build/outputs/apk/debug/app-debug.apk build-output/playops-link-debug.apk
```

The debug APK is signed with the standard debug keystore; it is for sideloading,
not for Play Store distribution.

---

## Automatic install from the workbench

The Python workbench bundles this APK at `src/slg_agent/assets/playops-link.apk` and installs/updates it automatically with `adb install -r` when:

- you add an ADB device,
- you add a device after wireless ADB pairing,
- an Android emulator session starts from the workbench.

The connect toast reports success or the failure reason (the device session itself still opens). The app has a dark/lime PLAYOPS launcher icon. Automatic install does not enable the accessibility service or pair the app; those remain explicit steps below.

## Install (sideload)

One-time ADB install is fine, or copy the APK to the phone manually:

```bash
adb install -r android-app/build-output/playops-link-debug.apk
```

Manual sideload: enable “Install unknown apps” for the file manager/browser, open
the APK, and confirm. After installation no ADB connection is needed — the phone
only needs to reach the workbench over the LAN.

The app does not auto-start after reboot; open it once and reconnect.

---

## Enable the accessibility service

1. Open **PLAYOPS Link**.
2. Tap **开启无障碍服务** (or go to Settings → Accessibility → Downloaded apps).
3. Select **PLAYOPS Link 无障碍控制**, enable it, and accept the system warning.
4. Return to the app; the status card should show `无障碍   已开启`.

Without this service, every command returns an error result
(“无障碍服务未开启…”). On Android 11+ screenshots use
`AccessibilityService.takeScreenshot`; on Android 8–10 the app asks for a
one-time **屏幕采集 / MediaProjection** permission when you press “连接 / 配对”
and uses that projection for screenshots.

The accessibility service can read screen content and inject gestures. Only enable
it on a phone you control and only pair with a workbench you trust.

---

## Scanner orientation

The QR scanner uses a small `PortraitCaptureActivity` subclass because ZXing's
built-in `CaptureActivity` is hard-coded to `sensorLandscape`. The scanner now
opens in portrait, matching the app and the workbench dialog.

## Accessibility button state

The **开启无障碍服务** button reflects the live system state. Once the PLAYOPS Link
accessibility service is enabled, the button changes to **已开启**, turns green,
and is disabled (not clickable). It refreshes on resume and once per second, and
becomes clickable again if the service is turned off in system settings.

## Pairing

1. Start the PLAYOPS workbench’s Link server. It must listen on
   `ws://<host>:<port>/link` (default port **8766**) and be reachable from the phone
   on the same LAN. The app never hardcodes a server address.
2. Make sure phone and computer are on the same Wi-Fi/LAN and that the computer’s
   firewall allows the port.
3. Tap **扫码连接工作台** in the app, allow the camera permission, and scan the QR code shown in the workbench’s “通过 App 连接” dialog. The host, port and pairing code are filled and the app connects automatically. Alternatively enter:
   - **工作台 IP** — e.g. `192.168.1.10` (scheme/path are stripped; do not use a URL)
   - **端口** — `8766` by default
   - **6 位配对码** — the six digits shown/generated by the workbench
4. Tap **连接 / 配对** if you entered the fields manually. On Android 13+ allow notifications when prompted; on Android 8–10 allow the screen-capture prompt.
5. The workbench replies with `paired`; the app saves the token and the status card
   shows `配对 已配对`.
6. Later launches only need the host, port, and **连接 / 配对** — the saved token is
   used with `auth`, no code required.

Re-pairing: if the workbench reports an invalid/expired token, the app shows
`令牌已失效，需要重新配对` and stops automatic retries. Enter a fresh 6-digit code
and tap **连接 / 配对** again. The old token stays stored (never silently cleared)
until a successful `paired` replaces it.

**停止** stops the foreground service and the WebSocket. The host, port, device id,
and token are kept.

---

## Battery and background notes

- Allow the app to run unrestricted: Settings → Apps → PLAYOPS Link → Battery →
  **Unrestricted** (wording varies by OEM).
- On Xiaomi/MIUI, Huawei, OPPO/ColorOS, vivo, Samsung, etc. also disable “battery
  optimization”/“sleep standby” and allow autostart or background activity where the
  OEM exposes such a setting. Otherwise the socket may be killed while the screen is
  off.
- The persistent foreground notification is intentional; keep it visible. The
  `dataSync` foreground service is declared with
  `FOREGROUND_SERVICE_DATA_SYNC`.
- Android 15 (target 35) limits `dataSync` foreground services to roughly 6 hours per
  24-hour period. The app overrides `Service.onTimeout`, stops cleanly, and shows
  `已停止：系统前台服务时限`; reopen the app to continue.
- Screenshots and gestures need the screen on and unlocked. The app does not and
  cannot unlock the device.

---

## Protocol summary

Endpoint: `ws://<host>:<port>/link` — plain `ws`, no TLS. All frames are JSON text.
Cleartext traffic is explicitly permitted in the manifest because the protocol is
plain WebSocket on a trusted LAN.

### Client → server

Pair (first time / re-pair):

```json
{
  "type": "pair",
  "code": "123456",
  "device": {
    "id": "<stable-uuid>",
    "name": "<MANUFACTURER> <MODEL>",
    "model": "<Build.MODEL>",
    "android": "<Build.VERSION.RELEASE>",
    "width": 1080,
    "height": 2400,
    "capabilities": ["screenshot", "gesture", "launch", "apps", "foreground"]
  }
}
```

Auth (saved token, no code):

```json
{"type":"auth","token":"<saved-token>"}
```

Command result:

```json
{"type":"result","id":123,"ok":true}
{"type":"result","id":123,"ok":false,"error":"..."}
```

### Server → client

```json
{"type":"paired","token":"...","device_id":"..."}
{"type":"welcome","device_id":"..."}
{"type":"error","error":"..."}
{"type":"command","id":123,"action":"screenshot"}
```

Commands and result fields:

| Command | Extra request fields | Result on success |
|---|---|---|
| `screenshot` | — | `png` (base64 PNG, no data-URL prefix), `width`, `height`, `foreground` |
| `tap` | `x`, `y` | `{ok:true}` after gesture callback completes |
| `swipe` | `x1`, `y1`, `x2`, `y2`, `duration` | `{ok:true}` after gesture callback completes |
| `back` | — | `{ok:true}` after `GLOBAL_ACTION_BACK` |
| `launch` | `package` | `{ok:true}` after `startActivity` with `FLAG_ACTIVITY_NEW_TASK` |
| `apps` | — | `packages` (JSON array of third-party package names) |
| `foreground` | — | `package` (from `rootInActiveWindow`, may be `""`) |

Gesture behavior:

- `tap`: 50 ms stroke at `(x, y)`.
- `swipe`: duration clamped to **50–3000 ms**; success only after
  `GestureResultCallback.onCompleted`.
- All coordinates are **native display pixels**, never screenshot-scaled pixels.

**Screenshot dimensions are important:** the PNG may be downscaled so its longest
edge is ≤1280 px, but the returned `width` and `height` are always the **native
display pixel size** of the source frame — the same coordinate space used by
`tap`/`swipe`. Example: a 1080×2400 device returns `width:1080,height:2400` even
though the PNG may be 576×1280. Servers must decode the PNG to get its scaled
dimensions and use the returned native size for gesture mapping.

Ordering: after `open`, the app sends `auth` when a token exists, otherwise `pair`.
It emits `paired` handling (save token), `welcome` handling (connected), `error`
handling, and command results exactly as above.

Reconnect: a 20 s WebSocket ping; unexpected closes retry after 3 s, 5 s, 7 s, then
every 10 s while the service remains started. The token is never cleared on a normal
disconnect.

### Device info fields / capabilities the server can expect

| Field | Value |
|---|---|
| `id` | Stable UUID generated once and stored in private SharedPreferences (`playops_link` / `device_id`) |
| `name` | `"${Build.MANUFACTURER} ${Build.MODEL}".trim()` |
| `model` | `Build.MODEL` |
| `android` | `Build.VERSION.RELEASE` |
| `width`, `height` | Native display pixels from `WindowManager.currentWindowMetrics.bounds` (current orientation) |
| `capabilities` | Exactly `["screenshot","gesture","launch","apps","foreground"]` |

Commands outside the table above are rejected with
`{"ok":false,"error":"未知命令：..."}`. All commands require the accessibility
service to be enabled; otherwise the app returns an accessibility error result and
performs no action.

---

## Permissions and manifest

- `INTERNET`, `WAKE_LOCK`
- `POST_NOTIFICATIONS` (runtime request on Android 13+)
- `FOREGROUND_SERVICE`, `FOREGROUND_SERVICE_DATA_SYNC`
- `QUERY_ALL_PACKAGES` plus a broad `<queries>` block for launcher/VIEW intents
- Foreground service type: `dataSync`
- Accessibility service: exported with
  `android.permission.BIND_ACCESSIBILITY_SERVICE`, config has
  `canPerformGestures`, `canRetrieveWindowContent`, `canTakeScreenshot`,
  `flagDefault|flagReportViewIds`, `typeWindowStateChanged`
- `android:usesCleartextTraffic="true"` (required for plain `ws://`; the protocol
  intentionally has no TLS)

---

## Security

- No hardcoded server address; the user enters host/port.
- Token, host, port, and device UUID live in the app-private SharedPreferences.
- Pairing codes are never persisted.
- No shell, root, arbitrary command execution, silent install, or password/OTP
  collection. The app implements only the actions listed above.
- Plain `ws://` has no transport encryption. Use it only on a trusted LAN; anyone
  who can sniff the LAN can read screenshots and tokens.
- The token is not additionally encrypted at rest; Android app-private storage is
  the protection boundary.

---

## Limitations

- No silent install/uninstall/update of APKs, no shell, no root, no lock-screen
  unlock, no password/OTP entry, no file transfer, no notification reading.
- Screenshots of `FLAG_SECURE` windows may fail or be black; capture can also fail
  on some OEM builds.
- Gestures need an unlocked, awake screen and the accessibility service enabled.
- `launch` uses `getLaunchIntentForPackage`. Some OEMs block background activity
  starts; if so, open the app manually or grant the OEM’s “background activity”
  permission.
- `apps` returns third-party packages only (apps with `ApplicationInfo.FLAG_SYSTEM`
  are excluded; updated preinstalled apps may also be excluded).
- One workbench connection per app; no TLS; no automatic start after reboot; no
  multi-server support.
- The app is a debug build signed with the debug key — reinstall with the same
  keystore to keep the saved token, otherwise the key change forces re-pairing.
- Android 15 `dataSync` foreground-service time limit applies (see above).

---

## Project layout

```
android-app/
├── build-output/playops-link-debug.apk       # deliverable
├── app/build.gradle.kts
├── app/src/main/AndroidManifest.xml
├── app/src/main/java/com/playops/link/
│   ├── MainActivity.kt                       # 中文 UI, prefs, status polling
│   ├── LinkService.kt                        # foreground WebSocket, pairing, commands
│   ├── LinkAccessibilityService.kt           # screenshot + gesture primitives
│   └── LinkState.kt                          # in-process status shared with the UI
├── app/src/main/res/xml/accessibility_service_config.xml
├── app/src/main/res/values/{strings,themes}.xml
├── gradle/wrapper/…, gradlew, gradlew.bat    # Gradle 8.9 wrapper
├── local.properties                          # sdk.dir (machine-specific)
└── README.md
```

## Troubleshooting

- **连接断开 / 一直重连**: check the phone is on the same LAN, the workbench listens on
  the entered host and port with path `/link`, and the host firewall allows it.
- **Accessibility shows 未开启**: open system accessibility settings and enable
  “PLAYOPS Link 无障碍控制”; some OEMs require reopening the app afterwards.
- **No notification on Android 13+**: grant the notification permission; without it
  the foreground service still runs but its notification may be hidden.
- **Socket dies with the screen off**: set battery usage to Unrestricted and disable
  OEM background restrictions.
- **Screenshot fails**: check the screen is on/unlocked and the foreground app does
  not set `FLAG_SECURE`.
