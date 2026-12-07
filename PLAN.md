# Pi Face Greeter v2 — Rebuild Plan

Goal: a robot face on a Pi 5 in the office that **sees you walk in, recognizes you (or family/friends), greets you by name, and holds a short natural conversation.**

This is a working plan. We go one step at a time; each step ends with something runnable and tests passing. `PLAN.md` is deleted at the end (Step 19) once the README covers everything.

---

## Where the repo is today

| Area | Today | Problem |
|------|-------|---------|
| Face recognition | `face_recognition` (dlib) + Haar cascade | dlib wrapper unmaintained since 2020, 30+ min compile on the Pi, Haar misses angled faces |
| Conversation | Ollama `llama3.2:1b` on the Pi | A 1B model is a weak conversationalist and slow on the CPU; regex fact extraction |
| STT | faster-whisper `tiny.en` + Silero VAD + energy fallback | Several seconds of latency on the Pi; a lot of hand-tuned thresholds |
| Wake word | openWakeWord "Hey Jarvis" | Project stale; wrong name; adds a whole always-on pipeline |
| UI | Kivy kiosk | Hard to style/animate, history of Carousel/lifecycle bugs, admin only on the 5" screen |
| PIR | Code + validators, never wired | Camera presence already does the job |
| Packaging | pip + 3 shell scripts, `numpy<2` pin | Old pins, slow installs, no lockfile |
| Storage | `people.yaml` + `encodings.npy` + per-person YAML | Three formats for one concept |

Roughly 6,800 lines across ~45 modules. Most of it gets replaced, not upgraded.

---

## Pi baseline (recorded in Step 0, 2026-12-06)

| Item | Value |
|------|-------|
| Board | Raspberry Pi 5 Model B Rev 1.1, 8 GB RAM, 117 GB SD (13% used), 53 °C idle |
| OS | Raspberry Pi OS Trixie (Debian 13), aarch64, Python 3.13.5 |
| Desktop | labwc (Wayland), signed in as `todd`; SSH key auth from the Mac works (`todd@192.168.1.124`) |
| Display | **HDMI: Samsung C43J89x, 3840×1200** (the DSI 5" isn't connected), so the face UI must scale from 800×480 to ultrawide |
| Camera | Camera Module 3 (imx708) detected on CSI |
| Speaker | card 3: JMTek "USB PnP Audio Device" (playback + capture) |
| Mic | card 2: TI PCM2902 "USB PnP Sound Device" (capture only) |
| apt packages | `python3-picamera2` 0.3.39, `python3-opencv` 4.10.0 (has YuNet/SFace), `chromium` 156 |
| Not installed | uv, Hailo driver (no `/dev/hailo*`), no greeter systemd unit, no labwc autostart |
| Leftovers from v1 | Ollama + `llama3.2:1b` (1.3 GB) and `~/greeter.log`; removed in Step 12. The v1 checkout is gone from the Pi, so there are no enrolled photos to migrate. |
| Data to migrate | None (`todd.yaml` on the Mac has no facts; see Step 3) |

---

## Decisions (recommended, assumed "yes")

| Decision | Choice | Why |
|----------|--------|-----|
| Language | **Stay on Python 3.13** (Trixie's system Python) | Picamera2/libcamera, OpenCV, Piper, ONNX, and the Anthropic SDK are all Python-first. Switching to Go or Rust would mean writing camera and ML bindings ourselves for no real gain. |
| Env / packaging | **uv** + `pyproject.toml` + `uv.lock`, **ruff**, pytest | Fast, reproducible installs on the Pi. `uv venv --system-site-packages` still picks up apt's Picamera2. |
| Face detect + recognize | **OpenCV YuNet (detect) + SFace (embed)** ONNX models | Built into OpenCV ≥ 4.10 (apt `python3-opencv` on Trixie), no compiling, handles angled faces, real-time on the Pi 5 CPU. A Hailo AI HAT+ backend is added in Step 16. |
| Conversation brain | **Claude (`claude-haiku-5-5`) via the Anthropic SDK**, streaming + tool use | Large jump in conversation quality, roughly sub-second time to first token, and tools for memory ("remember that Sam likes hockey"). Faces and audio never leave the Pi; only transcribed text goes to the API. Offline fallback: greet by name, then a canned "I'm offline right now" line. **Ollama is removed.** |
| STT | **Moonshine** streaming (benchmarked against faster-whisper in Step 8; the loser is deleted) | Moonshine's own Pi 5 numbers: ~0.2–0.5 s vs several seconds for Whisper tiny, and it was built for live speech. |
| TTS | **Piper** (`piper-tts`, OHF-Voice/piper1-gpl, latest 1.x) | Still the best local voice on the Pi. Note: 1.9 renamed the module `piper` → `piper_tts`. |
| Conversation trigger | **Face arrival** starts it; **tap the screen** or say **"Hey Freyja"** (custom wake word, Step 14) to talk again | The v1 "Hey Jarvis" pipeline is removed first and rebuilt properly with a trained model. |
| UI | **Web kiosk**: FastAPI + WebSocket backend, Chromium `--kiosk` on labwc (Trixie's default Wayland compositor) | Animated SVG/CSS face is easier and nicer than Kivy canvas. The **admin pages (enroll, people, memory) work from your phone or laptop on the LAN**, not just the 5" screen. |
| Storage | **SQLite** (stdlib `sqlite3`): people, face embeddings, memory facts, visit log | One file, one backup, queryable ("when did Mom last visit?"). |
| Config | `config/config.yaml` validated by **pydantic v2**; secrets in `.env` (gitignored, `.env.example` committed) | Typed config, fail fast on typos. `ANTHROPIC_API_KEY` stays out of git. |
| PIR | **Removed** | Never wired; camera presence replaces it. |
| Process model | One `asyncio` service (`pi-face-greeter`) + Chromium pointed at `localhost` | One systemd user unit to manage; the UI is a thin client. |

---

## Target architecture

```
                ┌──────────────────────── pi-face-greeter (asyncio) ────────────────────────┐
 Camera Module 3 │ camera ──frames──▶ vision (YuNet+SFace) ──identity events──┐              │
                 │                                                            ▼              │
 USB mic ───────▶│ audio_in (VAD + Moonshine STT) ──text──▶  orchestrator (state machine)    │
                 │                                             │      ▲         │            │
 USB speaker ◀───│ audio_out (Piper) ◀──sentences── brain (Claude, tools) ◀─┘  store (SQLite)│
                 │        │ mouth envelope                     │                             │
                 │        └──────────────▶ web (FastAPI + WebSocket) ◀───────────────────────│
                 └───────────────────────────────┬───────────────────────────────────────────┘
                                                 │ ws://localhost
                     Chromium --kiosk (DSI 5")   │   Phone/laptop admin (LAN, PIN)
                     body: servos + LED ring ◀── same event bus (Step 17)
```

States: `IDLE → PRESENCE → RECOGNIZED → GREETING → LISTENING → THINKING → SPEAKING → (LISTENING | COOLDOWN) → IDLE`

New layout:

```
src/pi_face_greeter/
  config.py        # pydantic settings + .env
  store.py         # SQLite schema + queries
  camera.py        # Picamera2 (Pi) / OpenCV (Mac) behind one interface
  vision.py        # detect, embed, match, track, vote
  audio_in.py      # mic stream, VAD, STT
  audio_out.py     # Piper, ALSA device pick, mouth envelope
  brain.py         # Claude client, prompts, tools, offline fallback
  orchestrator.py  # state machine, cooldowns, greeting rules
  tools/           # Claude tools: memory, time, weather, calendar
  wake.py          # custom "Hey Freyja" detector
  body.py          # servos + LED ring (no-op without hardware)
  web/             # FastAPI app, routes, static face + admin pages
  cli.py           # `pgf` subcommands: run, enroll, test-camera/mic/speaker/brain
```

---

## Steps

### Step 0 — Branch and baseline
- Tag the current `main` as `v1-final`; do the work on a `v2` branch.
- Record the Pi facts (see **Pi baseline** above).
- **Done ✅:** `v1-final` tag and `v2` branch pushed; baseline recorded; no v1 photos exist on the Pi to export.

### Step 1 — Clean slate and tooling
- Delete Kivy app, PIR, Ollama, the v1 wake word code, dlib, Haar cascade, validators, `docs/`, `.cursor/` rules, old scripts and tests.
- New `pyproject.toml` (uv, Python ≥ 3.13, ruff, pytest, pytest-asyncio), dependency groups: `pi` (picamera2 via system packages), `dev` (opencv-python for Mac).
- Update GitHub Actions: `astral-sh/setup-uv`, `uv sync`, `ruff check`, `ruff format --check`, `pytest`, Python 3.13.
- Update `.gitignore` (add `.env`, `*.db`, `data/models/*`).
- **Done ✅:** v1 removed (tagged `v1-final`); uv 0.13, Python 3.13, ruff, pytest 9, pytest-asyncio; `pgf --version` smoke test; CI on `setup-uv@v10.4.2`.

### Step 2 — Config and secrets
- `config.py`: pydantic models for every section (camera, vision, audio, brain, ui, logging). Load `config/config.yaml` and `.env`.
- `.env.example` with `ANTHROPIC_API_KEY=` and `ADMIN_PIN=`.
- **Done ✅:** `config.py` (pydantic 2.14, pydantic-settings 2.16, typo-proof `extra=forbid`); `config/config.yaml` is gitignored with `config/config.yaml.example` committed (a test keeps it in sync with the defaults); `pgf config` prints the effective config with secrets shown only as set/not set. Brain defaults: `claude-haiku-5-5`, effort `low`, no temperature (the API rejects it).

### Step 3 — Storage (SQLite)
- Tables: `people(id, name, status, greeting, cooldown_seconds, created_at)`, `face_embeddings(person_id, model, vector BLOB, created_at)`, `facts(person_id, text, created_at)`, `visits(person_id, seen_at, greeted)`.
- No v1 import: `todd.yaml` has no facts (only a last-greeted date) and there are no v1 photos, so everyone, Todd included, starts fresh at enrollment in Step 6.
- **Done ✅:** `store.py` on stdlib `sqlite3` (STRICT tables, WAL, foreign keys with cascade deletes, `PRAGMA user_version` migrations, thread-safe). Embeddings are tagged by model so CPU (SFace) and Hailo vectors never mix (Step 16). People have an `active`/`pending` status for unknown visitors (Step 11). The database lives at `data/pgf.db` (gitignored).

### Step 4 — Camera
- One `Camera` interface: Picamera2 on the Pi (apt package), OpenCV webcam on the Mac.
- Background capture into a latest-frame buffer at ~15 fps, 640×480 for vision, plus MJPEG for the preview.
- `pgf test-camera` saves a frame.
- **Done ✅:** threaded capture with a latest-frame buffer and `wait_for_frame`; Picamera2 (continuous autofocus) on the Pi, OpenCV on the Mac. pip `opencv-python-headless` 5.1 everywhere; Picamera2 comes from apt via `--system-site-packages`. Pi: 640×480 at a steady 15.0 fps. The office was dark during the test (0.19 lux); recheck with the lights on in Step 18.

### Step 5 — Vision pipeline
- Download `face_detection_yunet_2023mar.onnx` and `face_recognition_sface_2021dec.onnx` (OpenCV Zoo) into `data/models/` during install.
- Detect → align → 128-d SFace embedding → cosine match against the store (threshold in config; start at 0.36, tune in Step 12).
- Simple IoU tracker so one person walking in is **one arrival event**, not 30 frames of greetings.
- Identity voting: N of M frames agree before `RECOGNIZED`; an unknown face after M frames becomes `UNKNOWN`.
- **Done ✅:** `models.py` downloads YuNet and SFace and verifies them against the Git LFS SHA-256s (`pgf download-models`). `vision.py` has the detector/embedder, a matcher with threshold plus runner-up margin (so look-alike family members aren't confused), an IoU tracker, and voting that emits one `Arrived` and one `Left` per visit. Pi timing: detection 25 ms, embedding 17 ms (only until a face is decided). Real-face accuracy is part of the physical test checklist.

### Step 6 — Enrollment
- `pgf enroll "Todd"`: capture ~10 frames at slightly different angles, keep only single-face frames, store embeddings.
- Web enrollment comes in Step 10.
- **Done ✅:** `enrollment.py` (shared with the web admin later) skips empty or multi-face frames and near-duplicate poses, drops outliers, refuses a face that already belongs to someone else, and saves a profile photo to `data/faces/`. CLI: `pgf enroll NAME [--count] [--replace]`, `pgf people`, `pgf forget NAME`. Enrolling real people is part of the physical test checklist.

### Step 7 — Voice out (Piper)
- `piper-tts` latest, voice `en_US-lessac-high` (or pick a new one; preview a few in this step).
- Auto-pick the USB ALSA card (port the useful bits of `alsa_devices.py`), with a config override.
- Stream sentence by sentence; emit an amplitude envelope over the event bus so the mouth moves in sync.
- **Done when:** `pgf say "Hello Todd"` plays on the Pi's USB speaker.
- **Done ✅:** `audio_out.py` plays through PipeWire (`pw-cat`), so the default USB speaker and its volume are used (ALSA `default` is HDMI on this Pi). Piper 1.9 with `en_US-lessac-high`, pinned and SHA-checked; real-time factor 0.61 on the Pi, first sentence starts in 0.55 s. Sentence streaming, a 20 ms mouth-level callback, a listening chime, and `pgf say`.

### Step 8 — Voice in (VAD + STT)
- Mic stream at 16 kHz mono; **mic is muted while the robot speaks** (half duplex, so it never hears itself; Step 15 adds barge-in).
- Benchmark Moonshine (tiny/small streaming) against faster-whisper on the Pi with your voice; keep the winner and delete the other.
- End-of-utterance detection from the STT's VAD, with one `silence_seconds` setting instead of the current five knobs.
- **Done when:** `pgf test-mic` transcribes a spoken sentence on the Pi in under ~1 s after you stop talking.
- **Done ✅:** Moonshine `small` streaming won the Pi benchmark over faster-whisper and was kept; it has its own VAD, so there are no silence knobs. `audio_in.py` records through PipeWire with mute while speaking; name keyterms bias recognition. `pgf listen` and `pgf test-audio` (speaker → mic loopback) both pass on the Pi.

### Step 9 — Brain (Claude)
- `anthropic` SDK (latest), model `claude-haiku-5-5`, streaming, prompt caching on the system prompt.
- System prompt: persona (keep the name **Freyja** or pick a new one), who is present, time of day, recent visits, remembered facts. Short, spoken-style replies.
- Tools: `remember_fact(person, fact)`, `end_conversation()`, plus `get_time`. Weather and calendar arrive in Step 13.
- Offline/timeout fallback: canned lines, conversation ends gracefully.
- **Done when:** `pgf chat --as Todd` holds a typed conversation that remembers a fact across runs.
- **Done ✅ (live test waits on the API key):** `brain.py` streams replies sentence by sentence with a manual tool loop (`remember_fact`, `end_conversation`; the time is in the context, so no `get_time`), handles refusals, `max_tokens`, and API errors with a spoken offline line, and caches the stable system prompt. Greetings come from Claude with a 4 s timeout and fall back to a template. `pgf chat --as NAME` works offline today.

### Step 10 — Web UI (face + admin)
- FastAPI + uvicorn; WebSocket pushes `state`, `mouth`, `transcript`, `faces` events.
- **Face page** (`/`): full-screen SVG face (blinking, eye direction following the detected face position, mouth driven by the TTS envelope), status line, last few transcript lines; tap anywhere to talk.
- **Admin pages** (`/admin`, PIN from `.env`, session cookie, LAN-only bind): people list, add/rename/delete, enroll from the live camera preview, view and edit remembered facts, recent visits, live logs.
- No build step: plain HTML, CSS, and a small amount of vanilla JS served as static files.
- **Done when:** the face page animates on the Mac browser and enrollment from the admin page works.
- **Done ✅:** FastAPI 0.165 + uvicorn 0.55. `events.py` fans events out from any thread to WebSocket clients (new clients get the latest state). Face page: SVG eyes that blink and follow the largest face, a mouth driven by the speech level, glow and dots per state, captions, tap to talk. Admin (`/admin`, PIN from `.env`, in-memory sessions, lockout after 5 wrong PINs): people with photos, rename, approve pending, custom greeting, facts, forget, recent visits, and enrollment with a live MJPEG preview through the shared `Enroller`. Checked in a browser against a scripted event feed; enrollment from the page with a real camera is checked with `pgf run` in Step 11.

### Step 11 — Orchestrator
- The asyncio state machine wiring vision → greeting → listen → brain → speak.
- Greeting rules:
  - Known person, first visit today: "Hi Todd! How's your day going?" (or their custom greeting), then conversation.
  - Known person, seen recently (within cooldown): a small wave or smile on screen, no speech.
  - Unknown person: "Hi there! I don't think we've met — what's your name?" The name is captured and the face saved as **pending**; you approve it in admin.
  - Nobody in frame for `presence_grace_seconds`: say goodbye and return to idle.
- Max turns and silence timeout end the conversation.
- **Done when:** a full walk-in → greet → 3-turn chat → walk-out loop works on the Mac end to end.
- **Done ✅ (walk-in test is on the physical checklist):** `orchestrator.py` runs vision on its own thread and conversations on another, with the web server on asyncio. Known people are greeted (custom greeting or Claude), recent visitors get a smile, strangers are asked their name and saved as **pending** with their face samples and photo (`learn_name` tool), and conversations end on goodbye, two silences, max turns, or walking away. `pgf run` starts everything; it runs on the Pi (PipeWire audio), starts in about 4 s, and streams face events to the page. Fake-driven tests cover each path.

### Step 12 — Pi deployment
- `scripts/install.sh` (`set -euo pipefail`, idempotent): apt packages (`python3-picamera2`, `python3-opencv`, `chromium`, `libportaudio2`, ALSA utils), install uv, `uv venv --system-site-packages`, `uv sync`, download models and voice, create `.env` from the example if it's missing.
- systemd **user** unit `pi-face-greeter.service` (backend) plus a labwc autostart entry for `chromium --kiosk http://localhost:8000`, with screen blanking disabled and the cursor hidden.
- Logs go to journald (`journalctl --user-unit pi-face-greeter`), which replaces the custom rotation code.
- **Done when:** the Pi boots straight into the face, and enrollment from your phone works.
- **Done ✅ (reboot into the kiosk and phone enrollment are on the physical checklist):** `scripts/install.sh` is idempotent (re-run after `git pull` to update): apt packages, uv, venv, `.env` and `config/config.yaml` from the examples, models, persistent journald (overrides Raspberry Pi OS volatile logs, capped at 200 MB), the `pi-face-greeter` user service (lingering, `KillMode=mixed`), the labwc kiosk entry (`deploy/kiosk.sh` waits for the page), and screen blanking off. Ollama is removed only with `--remove-ollama`. Installed on the Pi; the service is active and serving.

### Step 13 — Weather and calendar tools
- **Weather:** Open-Meteo (free, no API key); location (lat/lon) in `.env`. Tool `get_weather(when)`.
- **Calendar:** Google Calendar API, read-only, for your own calendar only (OAuth refresh token in `.env`, one-time `pgf calendar-auth` flow). Tool `get_calendar(day)`.
- Greeting hook: your first greeting of the day can mention the next meeting ("Morning Todd — you've got the 2 pm with Sam").
- Calendar details are only spoken to **you**; family and guests never get them (enforced in code, not just the prompt).
- **Done when:** "What's on my calendar today?" and "Do I need a jacket?" work by voice.
- **Done ✅ (voice test waits on the API key, location, and Google sign-in):** `weather.py` (Open-Meteo, cached 10 min; location lives in `config/config.yaml`, not `.env`, since it isn't a secret) and `gcal.py` (read-only Google Calendar on the standard library: refresh-token access, today/tomorrow summaries, next meeting). `get_calendar` is only handed to Claude when the person is `brain.owner_name`; everyone else never gets the tool. The owner's first greeting of the day mentions the next meeting. `pgf calendar-auth` runs the loopback sign-in (over an SSH tunnel from the Mac) and saves the refresh token to `.env`; `pgf test-info` prints what the tools return. No new dependencies.

### Step 14 — Custom wake word "Hey Freyja"
- Train a custom model with **microWakeWord** or **openWakeWord** (synthetic clips from Piper plus ~20 real recordings of the family); the choice is made in this step based on which is maintained and runs best on the Pi.
- Small always-on detector on the mic stream while idle; on a hit, the screen reacts and the robot listens. Tap-to-talk stays as a backup.
- Store the trained model in `data/models/` (gitignored); keep the training notebook or script in `scripts/`.
- **Done when:** "Hey Freyja" from across the room triggers reliably, with fewer than one false trigger per day.
- **Done ✅ (runtime; the "Hey Freyja" model itself still needs training):** openWakeWord won (microWakeWord targets ESP32; its notebook is broken). PyPI's openWakeWord 0.6 needs `tflite-runtime`, which has no Python 3.13 build, so `wake.py` runs its three ONNX models (mel spectrogram → speech embedding → wake word) directly on onnxruntime with checksummed downloads, no new dependencies. It listens only while the robot is idle; a hit acts like a tap. On the Pi it costs about 5% of one core, and the speaker→mic loopback test detects "Hey Jarvis" (the stock model in use until training) while ignoring other speech. `pgf test-wake` prints live detections for tuning `wake.threshold`.
- **Training "Hey Freyja" — Done ✅ (live voice test passed; family voices still untested):** free Colab had no GPU and dropped the run, so it was trained on the Mac (M5 Pro, about 15 min end to end) from the alfiedennen/openwakeword-colab-2026 notebook, ported to a script with fixes for macOS (CPU clip generation, `torchaudio.load`/`info` shims, a hand-written CMU pronunciation for "Freyja" because DeepPhonemizer's download is gone, FMA from its Hugging Face mirror). Phrases "hey freyja"/"hey freya"; about 30% of the negatives are the robot's own self-introductions ("I'm Freyja…") and near-misses ("hey friend", "hey Fred"). The shipped model is the stock one-layer network trained with those negatives: a live test by voice woke on every "Hey Freyja" (0.81–1.00) and stayed under threshold during normal talk. A three-layer network looked perfect on synthetic clips but heard nothing through the real speaker→mic, so bigger was worse. The model still reacts to "Freyja" on its own and sometimes to "hey friend", so `speak()` keeps the wake word deaf during sentences that contain the assistant's name, and `WakeWord.enable()` no longer resets the model when it is already listening. If false wakes become a problem, retrain with real recordings of the family. The Pi runs it via `wake.model: hey_freyja.onnx` in its local config.

### Step 15 — Barge-in (interrupt the robot)
- **Hardware:** a USB speakerphone with built-in echo cancellation (e.g. a Jabra Speak or Anker PowerConf class device) replaces the separate USB mic and speaker.
- Switch the mic from half duplex to full duplex: VAD keeps running while the robot speaks; real speech stops TTS playback and cancels the in-flight Claude stream.
- Fall back to half duplex automatically if no echo-cancelling device is detected.
- **Done when:** you can say "stop" or start a new question mid-sentence and it yields within ~300 ms.
- **Done ✅ (wake-word interrupt needs a physical test):** tested software echo cancellation (PipeWire `module-echo-cancel`, WebRTC) on the Pi first. It cut fan noise by about 27 dB but left enough echo that Moonshine heard phantom phrases while the robot spoke, and it garbled real speech ("Can you tell me what the weather…" came out wrong), so it was dropped and listening stays half duplex. Barge-in is a tap on the face or the wake word while the robot talks (`wake.while_speaking`): playback stops, the Claude stream is closed, history keeps only what was said plus "[cut off by the user]", a chime plays, and it listens again. A full-duplex "say stop" waits for an echo-cancelling speakerphone.

### Step 16 — Hailo AI HAT+ acceleration
- **Hardware:** Raspberry Pi AI HAT+ (Hailo-8L 13 TOPS is plenty; Hailo-8 26 TOPS for headroom) on the Pi 5 PCIe connector. Check clearance with the active cooler and the DSI ribbon.
- apt `hailo-all`; compiled `.hef` models for face detection (e.g. SCRFD/RetinaFace) and recognition (ArcFace MobileFaceNet) from the Hailo model zoo.
- `vision.py` gets a backend switch (`cpu` | `hailo`) behind the same interface; embeddings are recomputed when switching backends (different model, different vector space).
- Freed CPU goes to a larger, more accurate STT model.
- **Done when:** vision runs at 30 fps with CPU use under 15 %, and recognition accuracy is equal to or better than on the CPU.

### Step 17 — Physical robot: servo eyes and LED ring
- **Pan/tilt:** two micro servos on a pan/tilt bracket under the screen, or under the camera, driven by a PCA9685 servo HAT over I2C (smooth, no jitter). The head turns to track the face position from `vision.py`, with smoothing and limits.
- **LED ring:** WS2812 ring (12–24 LEDs) on the SPI pin via the Pi 5-compatible SPI NeoPixel driver (the old `rpi_ws281x` doesn't work on the Pi 5). Colors by state: idle breathing, listening blue, thinking spinner, speaking pulses with the TTS envelope.
- New module `body.py` subscribes to the same event bus as the web UI, and does nothing if no hardware is detected (so the Mac dev setup still works).
- Wiring table and power notes (servos on their own 5 V supply, common ground) go in the README.
- **Done when:** the robot turns to look at you as you walk across the room and the ring reflects what it's doing.

### Step 18 — Hardware tuning
- Tune the match threshold, voting frames, and camera exposure for your office lighting.
- Measure latency: end of speech → first spoken word (target < 2 s).
- Check mic placement, speaker volume, wake word sensitivity, and servo speed and limits.
- Thermal check under sustained load (Hailo + Pi 5 run hot; confirm the cooler handles it).
- **Done when:** a family member walks in cold and gets greeted correctly, 9 times out of 10.
- **Progress (bench parts done; the rest needs the API key and people in the room):** Piper `lessac-high` took 3.2 s per sentence on the Pi (barely faster than real time with vision running) and nothing plays until a sentence is synthesized, so the default voice is now `lessac-medium`: same speaker, 0.46 s for the same sentence. Moonshine finalizes about 1.1 s after speech ends; shorter `vad_window_duration` values didn't reliably help, so it stays at the default. Claude Haiku's first sentence arrives 0.7–0.8 s after the request from the Pi, so a turn is about 1.1 s (STT) + 0.75 s (Claude) + 0.4 s (TTS) ≈ 2.2 s, just over the 2 s target; each turn logs "First sentence ready … after the user stopped talking" for checking it live. Found in passing: a pause of about half a second splits a request into two lines and only the first is answered. Thermal: idle is 51 °C; four minutes of nonstop synthesis on top of vision reaches 85 °C with the fan at full speed (5,900 rpm) and soft throttling to 1.5–2.2 GHz, with no under-voltage. Normal conversation is bursty so it shouldn't get there, but check the cooler's seating and the case airflow, especially before adding the Hailo HAT.

### Step 19 — Docs and cleanup
- Rewrite the root `README.md` (purpose, hardware and wiring, setup, enroll, run, troubleshooting); commands only, short.
- Regenerate the architecture diagram.
- Delete `PLAN.md`.
- **Done when:** a fresh Pi can be set up from the README alone.

---

## Shopping list (for Steps 15–17)

| Item | For | Notes |
|------|-----|-------|
| USB speakerphone with echo cancellation | Step 15 | Replaces the USB sound card, speaker, and mic |
| Raspberry Pi AI HAT+ (Hailo-8L or Hailo-8) | Step 16 | Plus a stacking header if the cooler or other parts collide |
| PCA9685 16-channel servo driver | Step 17 | I2C, 5 V servo power input |
| 2× micro servos (SG90/MG90S) + pan/tilt bracket | Step 17 | MG90S (metal gear) is quieter and lasts longer |
| WS2812 / NeoPixel ring (12–24 LEDs) | Step 17 | 5 V; a level shifter is recommended for the 3.3 V data line |
| 5 V 3 A supply for servos and LEDs | Step 17 | Don't power servos from the Pi |

---

## Open questions (answer when we reach the step)

1. **Step 10:** Which screen is the robot's face: the Samsung ultrawide on HDMI, or will the 5" DSI touchscreen go back on? (Tap-to-talk needs a touchscreen.)
2. **Step 9:** Keep the name **Freyja**? Any personality notes (funny, dry, formal)?
3. **Step 9:** OK sending conversation **text** (not audio or images) to the Anthropic API? This needs an API key in `.env` on the Pi.
4. **Step 11:** Should kids or guests get a different tone or topic limits?
5. **Step 13:** Which Google account's calendar, and is it a personal or a work (Workspace) account?
6. **Step 17:** Should the servos move the screen (whole head turns) or just the camera?
