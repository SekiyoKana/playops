<p align="center">
  <img src="docs/images/logo.svg" width="92" alt="PLAYOPS">
</p>

<h1 align="center">PLAYOPS · SLG Agent</h1>

<p align="center">
  <strong>Local-First Android SLG Automation Workbench: Deterministic Multi-Task YOLO Runner + Vision-Language Game Assistant</strong>
</p>

<p align="center">
  <a href="README.md">简体中文</a> · <b>English</b>
</p>

<p align="center">
  <img alt="Python" src="https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white">
  <img alt="FastAPI" src="https://img.shields.io/badge/FastAPI-Local%20Workbench-009688?logo=fastapi&logoColor=white">
  <img alt="Android" src="https://img.shields.io/badge/Android-ADB%20%C2%B7%20App%20Link%20%C2%B7%20Emulator-3DDC84?logo=android&logoColor=white">
  <img alt="YOLO" src="https://img.shields.io/badge/YOLO-Multi--Task%20ONNX-f59e0b">
  <img alt="Local Only" src="https://img.shields.io/badge/Bind-127.0.0.1%20Only-c5f66b">
</p>

<p align="center">
  <img src="docs/images/social-preview-en.png" alt="PLAYOPS Banner" width="100%">
</p>

<p align="center">
  <a href="#why-dual-engine">Dual-Engine Design</a> ·
  <a href="#system-architecture">Architecture</a> ·
  <a href="#features--visual-tour">Features & Visuals</a> ·
  <a href="#quick-start">Quick Start</a> ·
  <a href="#connecting-real-android-games">Real Devices</a> ·
  <a href="#security--local-data">Security & Data</a> ·
  <a href="#project-structure--testing">Project Structure</a>
</p>

---

## Why Dual-Engine

PLAYOPS turns repetitive SLG game routines (*capture screenshot → inspect UI state → tap → verify outcome*) into **configurable, recoverable, auditable, and strictly local** automation.

Built on shared device transports, live video streaming, and local SQLite persistence, PLAYOPS pairs **two complementary engines**:

| Aspect | Left Engine · Deterministic Multi-Task Runner | Right Engine · Autonomous VLM Game Assistant |
| --- | --- | --- |
| **Decision Source** | One versioned multi-task YOLO adapter per game (`yolo.<package>`, `schema=2`) | Vision-Language Model observing live frames, grounded UI boxes, and long-term memory |
| **Best For** | Daily/interval routines (daily rewards, alliance help, city queues, resource gathering) | Unseen games without adapters, tutorials, open-ended exploration, trajectory capture |
| **Runtime Cost** | **Zero LLM calls** (offline CPU ONNX Runtime inference) | OpenAI-compatible VLM per turn with automatic context compaction at 75% window |
| **Safety Contract** | Write `pending` before input, verify `expect`/`final`, device + account dual leases | Single validated action per turn, risk allowlist + confidence ≥ 0.85 |
| **Failure Mode** | Unverified non-replayable actions halt in `attention` for operator review — never blindly replayed | Loop Watchdog intervenes on stagnation; halts immediately with frame evidence on high-risk or uncertain states |

> **Explicit Non-Goals**: Cloud orchestration, multi-tenant login, automated combat strategies, payments/top-ups/gacha/account deletion, password entry, lock-screen bypass, or anti-cheat tampering.

---

## System Architecture

![PLAYOPS System Architecture](docs/images/architecture-en.png)

> Vector source: [architecture-en.svg](docs/images/architecture-en.svg) (Chinese: [architecture.svg](docs/images/architecture.svg)) · Deep-dive documentation: [Architecture & Guide (ZH)](docs/架构与使用指南.md).

The codebase is organized into five cleanly decoupled layers without core circular imports:

1. **Entry & Workbench Interface (`web.py` + `routes/` + `static/`)**: Zero-build single-page workbench with 5 views. The local FastAPI shell binds to `127.0.0.1` only, enforces `Host`, same-origin `Origin`, and rotating `X-Playops-Token` on all mutations, and splits endpoints cleanly across `routes/{devices,sessions,agent,adapters}.py`.
2. **Orchestration & Domain Services (`platform.py`, `adapter_service.py`, `model_config.py`)**: Per-device worker threads with unified derived device state; `AdapterService` orchestrates per-game `yolo.<package>` multi-task generation, hot publishing, and guarded single-task deletion; `ModelConfigManager` maintains one single source of truth across the main model and 3 optional role overrides.
3. **Dual Execution Engines**:
   - *Deterministic Engine* (`config.py`, `vision.py`, `runner.py`, `store.py`): `schema=2` multi-task manifest validation, per-task ONNX detector caching, scheduled windows, and WAL SQLite ledger.
   - *Autonomous Engine* (`autonomous.py`, `frame_utils.py`, `subagent.py`, `agent_memory.py`, `agent_progress.py`): VLM decision loop, candidate snapping, 4-point in-box retry, watchdogs, subagent delegation, and per-game FTS5 memory.
4. **Device Transports & Local Plugins**: Unified `Device` protocol spanning `ADBDevice` (USB / Wi-Fi + scrcpy H.264), `LanDevice` (PlayOps Link Android app over LAN without ADB), `AndroidEmulatorDevice` (multi-AVD Android 15 via gRPC), `IOSSimulatorDevice`, and built-in `DemoDevice` (IRONHAVEN simulator).
5. **Safety Invariants**: Intent-first ledger (`pending → verified`), strict JSON-only model outputs (no arbitrary code or shell), hard blocks on destructive/payment flows, and `0600` local credential storage.

---

## Features & Visual Tour

### 1. Single-Screen Command Console & Grounded Region Overlays

The workbench provides five focused views: **Command Console / Task Orchestration / Game Adapters / Plugin Manager / Knowledge Library**, with Device Center opening as an in-place modal.

![Command Console and Region Overlays](docs/images/region-overlay.png)

- **Live Monitor & Deterministic Task HUD (Left)**: Android devices stream low-latency scrcpy H.264 via WebCodecs (≤1280px, ≤30 FPS) with automatic MJPEG fallback. The collapsible HUD controls task selection, scheduled looping, live event streams, and screenshot audit trails.
- **Human-Audit Region Overlays**: Displays the exact UI candidates seen by the assistant—Android accessibility nodes (solid green), local YOLO detections (dashed blue), and panel heuristics (dotted orange)—strictly for human inspection.
- **Game Assistant Console (Right)**: Clearly distinguishes **Goal Execution** vs **Free Exploration** modes, with quick dialogs for segment budgets, action risk permissions, plugin toggles, unified multi-role model config, progress/script reports, and knowledge inspection.

---

### 2. Multi-Channel Device Model

![Device Switcher and Multi-Channel Model](docs/images/device-switch-dialog.png)

- **1 Device = Multiple Channels**: USB ADB, Wi-Fi ADB, and PlayOps Link App sessions for the same phone automatically group into one device card. Switching transports preserves device context.
- **Drag-and-Drop APK / XAPK Installer**: Supports `.apk` (≤2 GiB) and `.xapk/.apks/.apkm` (≤4 GiB) bundles—automatically extracting split APKs for `install-multiple` and pushing `Android/obb/<package>/` assets with path-traversal and zip-bomb guards.
- **Built-in Multi-AVD Android 15 Emulator**: Install Google's official Android Emulator + API 35 system image online or via offline ZIP upload, create multiple independent AVDs, and power each instance on/off individually while preserving disk state.

| Transport | Capabilities | Ideal Use Case |
| --- | --- | --- |
| **Android ADB (USB / Wi-Fi)** | Screenshot, tap, swipe, back, home, launch, A11y tree, APK/XAPK install | Physical devices & local emulators; bundled ADB 37.0.1 requires zero PATH setup |
| **PlayOps Link (LAN App)** | Screenshot, tap, accelerated swipe, back, launch, A11y tree, QR pairing | Cable-free, ADB-free LAN control (no shell or silent install) |
| **Built-in Android Emulator** | Full ADB + direct gRPC input, clipboard paste, read-only mode, multi-AVD | Reproducible isolated environments without physical phones |
| **iOS Simulator** | Screenshot, tap, swipe, launch, `.app` install | macOS + Xcode + `idb` |
| **IRONHAVEN Demo** | Interactive built-in SLG simulation with 4 runnable daily tasks | Try the entire system in 60 seconds with zero devices or API keys |

---

### 3. Autonomous VLM Agent Runtime Loop

![PLAYOPS Game Assistant Runtime Loop](docs/images/playops-agent-runtime-en.png)

> Vector source: [playops-agent-runtime-en.svg](docs/images/playops-agent-runtime-en.svg) · Detailed notes: [Assistant & Knowledge (ZH)](docs/游戏助手与知识审核.md) · [Agent Loop Lifecycle](docs/agent-loop-lifecycle.md).

- **Three-Layer Click Grounding (Snap → In-Box Probe → Visual Crosshair Feedback)**:
  1. **Target Snapping**: When the VLM's predicted box center falls inside an accessibility node or YOLO candidate, the tap snaps to the candidate center (preferring label matches, then smallest enclosing box).
  2. **4-Point In-Box Retry**: If a navigation tap causes no visible screen change, the runtime probes up to 4 offset points inside the box (bounded by ≤25% screen area and action budget) and records the actual working coordinate.
  3. **Open-Center Red Crosshair**: If still unapplied, the next frame sent to the model overlays an open-center red crosshair + `LAST TAP` label so the VLM can inspect the target pixel directly and correct its `box`.
- **8 Composable Plugins**: `mobile_use`, `user_select`, `memory`, `plan_tasks`, `screen_memory`, `region_detect`, `timer`, and `subagent` (off by default; isolated context, narrowed risk permissions, non-recursive).
- **Per-Game Long-Term Memory (`agent.sqlite3`)**: Isolated per `(game, account)`, combining bigram FTS5 knowledge retrieval across 5 structured categories, source-verified immediate indexing, step-verified reusable navigation scripts, automatic 75% context-window compaction, and portable JSON export/import.
- **Unified Multi-Role Models & Dual Watchdogs**: Configure one main model plus optional independent overrides (and `reasoning_effort`) for `loop_watchdog` (stagnation recovery), `progress_watchdog` (5-minute progress summaries), and `task_planner` (task selection & sample annotation).
- **Human-in-the-Loop & Sensitive Input Guards**: Pause safely on `ask_user` forms, accept live mid-run follow-up instructions, inject user-supplied phone/SMS/authorized identity fields solely by answer reference with readback verification and prompt redaction, and hard-stop on passwords, payments, or facial verification.

---

### 4. Two-Stage Loop: Explore → Per-Game Multi-Task YOLO Adapter (`schema = 2`)

![Two-Stage Loop: Explore to Multi-Task YOLO Distillation](docs/images/agent-two-stage-en.png)

> Vector source: [agent-two-stage-en.svg](docs/images/agent-two-stage-en.svg) · Specification: [Adapters & Task Orchestration (ZH)](docs/适配器与任务编排.md).

- **1 Game = 1 Versioned Adapter (`yolo.<package>/v<N>/`)**:
  - Multiple tasks for the same game live in a single `manifest.json` (`schema = 2`), with each task owning its own `detectors/<task_id>.onnx` weights and namespaced `<task_id>.<label>` selectors—eliminating cross-task label collisions while remaining 100% backwards-compatible with `schema = 1`.
  - `Vision` caches ONNX Runtime sessions per `(frame, detector_path)` and switches detectors seamlessly across tasks.
- **Automated Capture → Annotate → Train → Holdout Replay → Hot-Publish**:
  - Trigger `POST /api/sessions/{key}/adapter-generation/automatic`: collects ≥3 independent pure-navigation traces (isolated from the user's progress journal), annotates screenshots via `task_planner`, trains and exports local YOLO11n ONNX weights, replays the held-out trace through the real `Runner`, seals all manifest + `.onnx` digests with SHA-256, and hot-publishes to the active session.
- **Incremental Merge, `plan_tasks`, & Safe Single-Task Deletion**:
  - Generating a new task for an existing game preserves all prior verified tasks and increments the revision (`v1 → v2`).
  - `plan_tasks` selects tasks from the game's multi-task catalog and automatically expands `depends_on` chains.
  - Delete individual tasks via the **Task Orchestration** view or `DELETE /api/adapters/{id}/tasks/{task_id}` (guarded against dependent tasks, busy sessions, system adapters, and last-task removal).

---

### 5. Deterministic Task Execution & Recovery Loop

![Deterministic Task Execution Closed Loop](docs/images/execution-flow-en.png)

> Vector source: [execution-flow-en.svg](docs/images/execution-flow-en.svg).

- **Idempotent & Auditable**: Checks `expect` before acting (skipping already-satisfied steps), writes `pending` before touching the device, verifies `expect` after input, and asserts `final` with screenshot proof. Unconfirmed non-replayable steps transition to `attention` for explicit operator resolution (`retry`, `complete`, or `failed`).
- **Scheduled Windows & Dual Leases**: Supports `daily` (game IANA timezone + `reset_hour`) and `interval` windows (`already_complete` on duplicate runs), backed by SQLite WAL with device + account leases for multi-process safety.

---

### 6. Local Icon Detector Plugin (OmniParser YOLOv8)

![Local Vision Detector Plugin](docs/images/detector-plugin.png)

Enabling **Visual Candidate Regions (`region_detect`)** prompts for explicit user consent before downloading the pinned OmniParser YOLOv8 icon detector (~12 MB ONNX from [onnx-community/OmniParser-icon_detect](https://huggingface.co/onnx-community/OmniParser-icon_detect)), verifying exact file size, SHA-256 checksum, and live CPU inference. All inference runs offline via ONNX Runtime (capped at 2 intra-op threads).

---

## Quick Start

### 1. Installation

Requires **Python 3.11+**:

```bash
git clone https://github.com/SekiyoKana/playops.git
cd playops

# Recommended: using uv
uv venv .venv
uv pip install --python .venv/bin/python -e '.[vision]'

# Or standard Python venv
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[vision]'

# Optional: install training extras for local multi-task YOLO adapter generation
uv pip install --python .venv/bin/python -e '.[vision,training]'
```

> Official Android Platform-Tools **ADB 37.0.1** (macOS / Windows / Linux) are bundled under `src/slg_agent/vendor/adb/` with pinned SHA-256 verification and automatic extraction—no manual ADB installation or `PATH` setup required.

### 2. Launch the Local Workbench

| Method | Command / Action |
| --- | --- |
| **One-Click Launcher** | macOS: `PlayOps.app` or `启动工作台.command` · Windows: `启动工作台.bat` · Linux: `启动工作台.sh` |
| **CLI Launch** | `.venv/bin/python -m slg_agent.web --root . --port 8765`, then open `http://127.0.0.1:8765` |
| **VS Code** | Press `F5` to start the built-in launch configuration and open the browser automatically |

On first open, PLAYOPS boots directly into the built-in **IRONHAVEN Demo** so you can explore task execution, live streaming, the assistant, and recovery workflows without connecting a phone or configuring an API key.

### 3. Headless CLI Demo

```bash
# Validate adapter JSON schema, selectors, and DAG dependencies
.venv/bin/slg-agent validate --adapter src/slg_agent/adapters/demo_slg.json

# Inspect task catalog and execution order
.venv/bin/slg-agent plan --adapter src/slg_agent/adapters/demo_slg.json

# Execute all 4 demo tasks (re-running in the same window returns already_complete)
.venv/bin/slg-agent run --adapter src/slg_agent/adapters/demo_slg.json \
  --device demo --account demo --runtime runtime/demo

# Run specific tasks / inspect ledger / run continuous scheduler
.venv/bin/slg-agent run --adapter src/slg_agent/adapters/demo_slg.json \
  --device demo --account demo --tasks daily_rewards,alliance_help --runtime runtime/demo
.venv/bin/slg-agent status --account demo --runtime runtime/demo
.venv/bin/slg-agent serve --adapter src/slg_agent/adapters/demo_slg.json \
  --device demo --account demo --poll 30 --runtime runtime/demo
```

CLI exit codes: `0` complete / already complete, `1` failed or attention required, `2` config/environment error, `130` interrupted by user.

---

## Connecting Real Android Games

1. **Attach a Device** via **Add Device** in the workbench:
   - **USB / Wi-Fi ADB**: Enable Developer Options & USB/Wireless Debugging; pair with a 6-digit code (TCP/IP bridge supported for Android ≤10).
   - **PlayOps Link App (No ADB)**: Install the bundled `playops-link.apk`, enable Accessibility Service, and scan the QR code in the workbench over LAN.
   - **Built-in Android 15 Emulator**: Install the Emulator plugin (online or offline ZIP), create an AVD instance, and power it on.
2. **Configure a Vision Model**: Open Model Settings in the top-right corner of the Game Assistant and enter any OpenAI-compatible `base_url`, `name`, and `api_key` (or see `.env.example`). Probe endpoint capabilities anytime with:
   ```bash
   .venv/bin/python tools/model_probe.py --base http://127.0.0.1:8000/v1 --model <your-model-name>
   ```
3. **Generate Multi-Task Game Adapters**:
   - Launch your game and click **Identify Game** to confirm the Android package name.
   - Click **Add Automated Task** (`新增自动化任务`), describe the navigation goal (or leave blank to auto-discover daily quest pages), and let the pipeline capture traces, train local YOLO11n ONNX weights, verify holdout replay, and hot-publish into `yolo.<package>`.
   - Add more tasks to the same game anytime—they merge cleanly into the same adapter and become selectable via the Task HUD, Task Orchestration table, and `plan_tasks`.

---

## Key HTTP API Endpoints

All mutating requests (`POST / PUT / PATCH / DELETE`) require the rotating `X-Playops-Token` issued by `GET /api/bootstrap`.

| Domain | Endpoints | Purpose |
| --- | --- | --- |
| **Bootstrap** | `GET /api/health` · `GET /api/bootstrap` | Health check, CSRF token, sessions, adapter catalog, model summary |
| **Devices & Links** | `GET /api/devices` · `POST /api/wireless/{pair,connect,disconnect,tcpip}` · `/api/device-link/*` · `/api/plugins/android/*` | ADB scan, Wi-Fi pairing, PlayOps Link, built-in multi-AVD emulator |
| **Sessions & Runner** | `GET /api/sessions/{key}` · `POST /api/sessions/{key}/{run,stop,recover,apk,power,input}` · `WS /api/sessions/{key}/video` | Deterministic execution, recovery, APK/XAPK upload, H.264/MJPEG live stream |
| **Game Assistant** | `POST /api/sessions/{key}/agent/{identify,start,skill,messages}` · `GET /api/agents/{aid}/{conversation,progress,memory-export}` | Autonomous runs, `plan_tasks` skill, live follow-ups, progress & memory portability |
| **Multi-Task Adapters** | `POST /api/sessions/{key}/adapter-generation/automatic{,/stop}` · `GET/DELETE /api/adapters/{key}` · `DELETE /api/adapters/{key}/tasks/{task_id}` | Automated pipeline, adapter catalog/source, guarded single-task & adapter deletion |
| **Models & Plugins** | `PUT /api/agent-model` · `PUT /api/agent-model/{role}` · `GET/PUT /api/agent-plugins` · `POST /api/plugins/detector/install` | Unified main & role model overrides, 8 assistant plugins, local detector installer |

---

## Security & Local Data

All local runtime state stays inside `runtime/` (excluded by `.gitignore`):

```text
runtime/workbench/
  platform.json                  # Sessions & model settings (0600 perms; API keys never sent to UI)
  device_links.json              # Paired PlayOps Link devices & auth tokens
  state.sqlite3                  # Deterministic runner ledger (runs / actions / events / locks)
  screenshots/                   # Task execution audit evidence
  adapters/yolo.<package>/v<N>/  # Versioned multi-task YOLO bundles (manifest + detectors/*.onnx + verification)
  detectors/                     # Local OmniParser YOLOv8 ONNX weights
  agents/<id>/                   # Isolated per-(game, account) agent.sqlite3 & step frames
```

- **Localhost-Only Attack Surface**: Binds strictly to `127.0.0.1` with `Host` allowlist, same-origin `Origin` check, rotating `X-Playops-Token`, and disabled Swagger/ReDoc. Do not expose to public networks.
- **No Code Execution from LLMs**: Models output strictly validated JSON (normalized boxes, known task IDs, or user-answer references)—never shell commands or executable scripts.
- **Data Privacy**: VLM exploration sends screenshots only to the model endpoint you configure; deterministic YOLO execution and local icon region detection run 100% offline.

---

## Project Structure & Testing

```text
playops/
├── src/slg_agent/
│   ├── web.py                    # FastAPI security shell, asset cache-busting & entry point
│   ├── routes/                   # Modular routers (devices / sessions / agent / adapters)
│   ├── platform.py               # Session lifecycle, frame/video hubs & assistant orchestration
│   ├── adapter_service.py        # Per-game multi-task YOLO adapter lifecycle & hot publishing
│   ├── adapter_generation.py     # Trace filtering, auto-labeling, YOLO11n training, merge & replay
│   ├── model_config.py           # Unified model settings (main / watchdogs / task planner)
│   ├── config.py vision.py runner.py store.py   # Deterministic engine, multi-ONNX cache & WAL store
│   ├── autonomous.py frame_utils.py subagent.py # VLM loop, frame overlays & subagent delegation
│   ├── agent_memory.py agent_progress.py memory_common.py image_hash.py  # FTS5 RAG, progress & hashing
│   ├── assistant_plugins.py skills.py questions.py  # Plugin prompts, plan_tasks & user forms
│   ├── device.py emulator.py device_link.py wireless.py adb_runtime.py  # Device transports
│   ├── adapters/                 # Built-in JSON manifests (demo_slg.json / android_manual.json)
│   └── static/                   # Zero-build single-page workbench (vanilla HTML/CSS/JS)
├── android-app/                  # PlayOps Link Android client (Kotlin, Accessibility + WebSocket)
├── .agents/skills/               # Built-in Agent Skills for JSON adapter & task validation
├── docs/                         # Architecture blueprints, design specs & user guides
├── tools/                        # Model capability probe & dashboard ablation utilities
└── tests/                        # 548 Python unit tests + 14 Node frontend tests
```

### Running the Offline Test Suite

All tests run completely offline with zero live devices or external API calls:

```bash
# Full Python regression suite (548 tests)
.venv/bin/python -m unittest discover -s tests

# Frontend JS tests
for f in tests/*.cjs; do node "$f"; done
```

> Note: `tests/test_question_frontend.cjs` uses the optional Node package `linkedom`; the other 13 frontend test files require only built-in Node modules.

---

## Documentation & Known Limitations

### Documentation

- [Architecture & Usage Guide (ZH)](docs/架构与使用指南.md)
- [Adapters & Task Orchestration (ZH)](docs/适配器与任务编排.md)
- [Game Assistant & Knowledge (ZH)](docs/游戏助手与知识审核.md)
- [Agent Loop Lifecycle (ZH)](docs/agent-loop-lifecycle.md)
- [Beginner Guide (ZH)](docs/新手使用指南.md)
- [PlayOps Link Android Client](android-app/README.md)
- Agent Skills: [Adapter Generator](.agents/skills/playops-adapter-generator/SKILL.md) · [Task Generator](.agents/skills/playops-task-generator/SKILL.md)

### Known Limitations

- Custom-rendered game UIs typically do not expose Android Accessibility nodes; accessibility snapping primarily helps with system dialogs and native widgets, while in-game controls rely on the VLM, local YOLO detections, or in-box retry.
- Generic icon detectors do not carry game-specific semantics; business-level intent still comes from your VLM or trained per-game YOLO adapter weights.
- The automated adapter generator currently targets **pure-tap navigation** sequences; tasks with side effects (claiming rewards, spending resources) require explicit observable `expect` / `final` conditions and `replay_safe=false`.

---

<p align="center"><sub>PLAY MORE. REPEAT LESS.</sub></p>
