# AmbiSync — Custom Anime & Cinema Keyboard Ambilight Design

**Date:** 2026-12-07  
**Target Platform:** Windows 11 (ASUS ROG Strix G614JU + EvoFox Ronin TKL)  
**Project Root:** `C:\Users\ASUS\AmbiSync`

---

## 1. Intent & Why

Build a lightweight, zero-bloat native Windows application (**AmbiSync**) that delivers monitor-LED-strip-level **spatial screen colour synchronization** simultaneously across both keyboards:
1. Built-in **ASUS ROG Strix G614JU** 4-zone keyboard + 4-zone front lightbar (`0B05:19B6`).
2. External **EvoFox Ronin** per-key RGB mechanical keyboard (`320F:5055`).

Existing solutions fall short for watching anime and movies: G-Helper's built-in Ambient mode only performs coarse single-colour averaging, SignalRGB is heavy and lacks native EvoFox Ronin (`VS11K09A`) support, and the vendor's own EvoFox web app has broken per-key alignment and mislabeled custom mode IDs. AmbiSync replaces these with a custom **DXGI screen-capture + anime/cinema colour-grading pipeline** driving both HID controllers directly in lockstep.

---

## 2. Goals, Non-Goals, and Anti-Goals

### Goals
- **Simultaneous dual-device spatial colour sync:** Left, center, right, top, and bottom regions of the screen map proportionally across the EvoFox Ronin's 2D key grid and the ROG Strix's 4 keyboard zones + 4 front lightbar zones.
- **Anime & cinema colour quality:**
  - Automatic letterbox (top/bottom) and pillarbox (left/right) black-bar cropping so 21:9 movies and 4:3 anime never wash out or dim the lights.
  - Perceptual HSV saturation/vibrancy boost and subtle gamma lift so rich highlights and neon/pastel scenes pop instead of averaging to muddy grey.
  - Dual-rate temporal smoothing: silky frame transitions during slow atmospheric scenes, with fast catch-up on sharp anime action cuts.
  - Configurable **dark-scene ambient floor** (low moody glow instead of harsh black shutoff).
- **Clean hardware coexistence & recovery:** Snapshot both keyboards' original lighting state on start and cleanly restore them on pause or exit; coordinate with G-Helper (`%APPDATA%\GHelper\config.json` / process) so G-Helper's Aura loop does not overwrite live frames while syncing.
- **Simple daily control:** Compact dark control window + Windows system tray icon with **Anime**, **Cinema**, **Gaming**, and **Chill** presets plus live tuning sliders.

### Non-Goals
- Audio/music-reactive lighting or microphone visualizers (pure colour sync only).
- Cross-platform support (Linux/macOS) or Bluetooth RGB control.
- Key remapping, macro editing, or flashing custom keyboard firmware (`SonixQMK`).
- Bypassing hardware DRM (PlayReady/Widevine black frames in protected apps).

### Anti-Goals
- **Flash-memory wear on the EvoFox Ronin:** Never blindly hammer onboard SPI flash with `STOP_COMM (0x02)` commits 30+ times/second during multi-hour movies if RAM-only streaming isn't available; enforce delta gating and frame-rate caps when flash commits are required.
- **Strobe fatigue:** Never let raw 60 FPS single-frame pixel noise flicker violently on dark/bright subtitles or UI elements.
- **Game/video frame drops:** Screen capture and HID I/O must never block each other or consume noticeable CPU/GPU.

---

## 3. Hardware & OS Constraints (Measured on Target Machine)

1. **ASUS ROG Strix G614JU (`VID_0B05`, `PID_19B6`, Usage Page `0xFF31`, Usage `0x0079`):**
   - Controlled via 64-byte HID Feature Reports (`HidD_SetFeature`) and Output Reports (`WriteFile`) with Report ID `0x5D`.
   - Direct Mode init: `HidD_SetFeature([0x5D, 0xBC, 0x01])` + `50 ms` settle delay.
   - Direct Mode frame packet: `[0x5D, 0xBC, 0x00, 0x01, 0x04, 0x00, 0x00, 0x00, 0x00]` followed at offset `9` by `12` RGB triplets mapped via `packet4Zone = [0, 1, 2, 3, 0, 0, 7, 7, 6, 5, 4, 4]` (zones `0..3` = keyboard left→right, `4..7` = lightbar).
   - **Restore on Pause/Exit (Builder call — no readback on `0x5D`):** ASUS `0x5D` exposes no full effect readback. On Pause/Exit, AmbiSync exits Direct Mode (`[0x5D, 0xBC, 0x00]`) and reads `%APPDATA%\GHelper\config.json` (`aura_mode`, `aura_color`, `aura_color2`, `aura_speed`): if `aura_mode` is a hardware mode (`0..12`), send G-Helper's `0x5D 0xB3` packet (`[0x5D, 0xB3, 0x00, mode, R, G, B, speed, 0x00, randFlag, R2, G2, B2, 0...]`) followed by `MESSAGE_SET = [0x5D, 0xB5, 0, 0, 0]` and `MESSAGE_APPLY = [0x5D, 0xB4]` via `WriteFile`; if `aura_mode >= 20` (software mode like `24` Gradient) or config is missing, fall back to firmware Static (`mode=0`) with the user's configured `aura_color` (default soft cyan-white if absent).
   - **G-Helper Coexistence (Verified `Limited` non-elevated process):** `GHelper.exe` runs non-elevated and currently uses `"aura_mode": 24` (`GRADIENT`), which only applies once on boot/wake and **does not** run a background timer—so AmbiSync does **not** terminate or restart `GHelper.exe` (preserving fan curves, GPU mode, and Fn hotkeys). On startup, AmbiSync reads `config.json`: if `aura_mode` is one of G-Helper's polling software modes (`20` Heatmap, `21` GPU, `22` Ambient, `23` Battery, `25` ZoneTest, `26` Audio, `27` AudioPulse), AmbiSync displays a clear status warning in the control window advising the user to set G-Helper Aura to Static/Gradient while syncing; Windows Dynamic Lighting `AmbientLightingEnabled` stays `0`.

2. **EvoFox Ronin (`VID_320F`, `PID_5055`, Usage Page `0xFF1C`, Usage `0x0092`, Report ID `4`, `VS11K09A` fw `0x200`):**
   - Must be connected via USB cable (or 2.4GHz USB dongle exposing `320F:5055`), not Bluetooth.
   - **Exact Win32 HID Transport:** Opened via `CreateFileW` (`FILE_FLAG_OVERLAPPED`) and driven via synchronous/overlapped `WriteFile` and `ReadFile` on fixed **64-byte** reports (`REPORT_ID = 0x04`).
   - **Exact 64-byte Wire Packet Layout (`pkt[0..63]`):**
     - `pkt[0] = 0x04` (Report ID)
     - `pkt[1..2]` = little-endian 16-bit EVision checksum `sum(pkt[3:64]) & 0xFFFF` (`pkt[1] = chk & 0xFF`, `pkt[2] = (chk >> 8) & 0xFF`)
     - `pkt[3] = cmd` (`0x01` START_COMM, `0x02` STOP_COMM, `0x03` BASE_INFO, `0x05` GET_FUNC_INFO, `0x06` SET_FUNC_INFO, `0x0A` GET_USER_KEY_COLORS, `0x0B` SET_USER_KEY_COLORS, `0x1B` GET_LIGHT_MATRIX)
     - `pkt[4] = len` (`0..56`)
     - `pkt[5..6]` = little-endian 16-bit byte `offset` (`off & 0xFF`, `(off >> 8) & 0xFF`)
     - `pkt[7] = 0x00` (in responses: `0x00 = ACK`, `0xFF = NAK`)
     - `pkt[8..63]` = up to 56 payload bytes.
   - **Snapshot & Restore Encoding:**
     - `0x05` (`offset=0, len=56`) reads/writes the 56-byte profile block (`[0]=profile`, `[1]=light_mode`, `[2]=brightness 0..4`, `[3]=hw_speed`, `[4]=direction`, `[5]=mix_color`, `[6..8]=light_rgb`, `[32..34]=light_color BGR`).
     - `0x0A` reads `384` bytes (`128 × 3` RGB) in 56-byte chunks starting at `offset=0` with no priming read.
     - `0x1B` reads `128` bytes (`offset=0..127`) mapping `slot -> color_index` (`0xFF` = unset).
     - On startup, AmbiSync snapshots the `0x05` profile block and `0x0A` 384-byte table, then switches via `0x06` to `light_mode = 19` (`Custom`, max `brightness = 4`, `mix_color = 0`; note `20` = Off). On Pause/Exit, AmbiSync writes back the snapshotted `0x0A` colors and `0x05` profile block.
   - **Per-Key Write (`0x0B`) & Flash-Safety Requirement:**
     - RGB values clamp to `0..247` (`0xF7`) and are packed into a `384`-byte buffer at `3 * light_matrix[slot]` (first firmware-owned slots such as `Esc`/`F1`/`F2` may be ignored by firmware), sent in seven 56-byte chunks (`offset = 0, 56, ..., 336`, final len `48`) wrapped in `0x01` (`START_COMM`) and `0x02` (`STOP_COMM`).
     - **Flash safety check (Step 1 of Build):** Verify whether `0x0B` updates LEDs visually **without** `0x02` (`STOP_COMM`), or whether `0x12` works once `mode=19` is active. If `0x02` is mandatory to latch frames, enforce perceptual delta-gating (skip frames below color-delta threshold) and cap Ronin frame commits (`<= 8–10 Hz`) to avoid unnecessary SPI flash wear during multi-hour anime/movie sessions.

3. **OS / Video Capture Constraint:**
   - Windows DXGI Desktop Duplication captures desktop, borderless/fullscreen games, VLC, mpv, Plex/Jellyfin, and browser video cleanly, except hardware-DRM-protected surfaces (e.g., Netflix desktop app / Edge Widevine L1) which render black by OS design.

---

## 4. Approaches Considered

1. **SignalRGB (`Screen Ambience`):** Easiest off-the-shelf canvas UI, **rejected** because it has heavy background overhead, paywalls Pro features, and lacks native EvoFox Ronin (`320F:5055` `VS11K09A`) protocol support.
2. **OpenRGB + Effects Plugin (Ambilight):** Free and open-source, **rejected** because its `EVisionV2` driver uses `0x12` Dynamic Mode which we proved does not visually update the EvoFox Ronin (`fw 0x200`).
3. **Custom Native Windows App (`AmbiSync` — Chosen):** Direct Python 3.12 application using DXGI capture + NumPy/Pillow-free fast downsampling (or NumPy) + direct `ctypes` Win32 HID drivers for both ASUS `0x5D` and EvoFox Ronin `0xFF1C`. Zero third-party RGB bloat, anime-tuned colour math, and verified working on both keyboards.

---

## 5. System Architecture & Components

```
[DXGI Screen Capture (45–60 FPS, downscaled to ~64x36)]
                       │
                       ▼
[Anime/Cinema Colour Pipeline]
  1. Black-bar detector (auto-crop letterbox / pillarbox)
  2. 2D Spatial Grid Sampler:
       - Top/mid/bottom × 14 columns -> EvoFox Ronin 6×14 key coordinates
       - Left-to-right 4 bands + lower edge 4 bands -> ASUS 4 KB + 4 Lightbar zones
  3. Perceptual boost (HSV saturation boost, gamma lift, dark ambient floor)
  4. Dual-rate temporal smoothing (smooth pan glide + fast scene-cut catch-up)
                       │
          ┌────────────┴────────────┐
          ▼                         ▼
[ASUS 0x5D HID Writer]     [EvoFox Ronin HID Writer]
  - Direct Feature 0x5D      - Reads 0x1B matrix + snapshots 0x05/0x0A
  - 30–60 FPS direct stream  - Switches to mode 19, streams clamped 0..247 RGB
  - Restores on pause/exit   - Flash-safe gating + restores original mode/colors
                       ▲
                       │
[Compact Dark Control Window + System Tray (pystray / tkinter)]
  - Presets: Anime | Cinema | Gaming | Chill
  - Live mini preview strip (14×6 + 8 zones)
  - Sliders: Brightness, Vibrancy, Smoothness, Dark Floor, Black-Bar Crop toggle
```

### Key Decisions Made
- **Language & Runtime:** Python 3.12 (already installed on machine), packaged in a self-contained `.venv` under `C:\Users\ASUS\AmbiSync\.venv` using `dxcam` (DXGI Desktop Duplication) + `numpy` + `pystray` + `Pillow` + `customtkinter` (or dark-themed `tkinter`) and pure `ctypes` Win32 HID (`hid.dll` / `setupapi.dll` / `kernel32.dll`) so no C++ compiler is required.
- **2D Screen Mapping for Anime/Movies:**
  - Rather than sampling only the bottom edge, sample a weighted **full-frame perimeter + lower-center grid** (top 20% → Ronin F-row/num-row; middle 50% → Q/A/Z rows; bottom 30% → spacebar row + ROG laptop lightbar & keyboard lower edge), keeping horizontal left-to-right spatial accuracy across all 14 Ronin columns and 4 ASUS zones.
- **Default Presets:**
  - **Anime (default):** High vibrancy (`1.45x`), medium-fast smoothing (`EMA α=0.28`, scene-cut jump `α=0.70`), black-bar crop ON, subtle dark ambient floor (`6%` deep indigo-tinted or dim residual).
  - **Cinema:** Moderate vibrancy (`1.25x`), silky slow smoothing (`α=0.14`, scene-cut `α=0.45`), black-bar crop ON, low dark floor (`3%`).
  - **Gaming:** High vibrancy (`1.35x`), snappy response (`α=0.65`), black-bar crop OFF, zero/minimal floor.
  - **Chill:** Gentle low-brightness (`50%`) slow ambient blend (`α=0.08`).
- **Async Decoupling:** Capture + colour math runs on its own loop; each keyboard has a dedicated non-blocking writer thread holding only the latest target frame (dropping intermediate frames if a device lags) so neither HID bus can stall capture or the UI.
- **G-Helper Coexistence:** AmbiSync reads `%APPDATA%\GHelper\config.json` on startup, warns only if G-Helper is configured in a live-polling mode (`20..23, 25..27`), and leaves `GHelper.exe` running undisturbed; on Pause/Exit, AmbiSync sends `0x5D 0xB3/0xB5/0xB4` to restore the configured hardware Aura color/mode.

---

## 6. What Is Left to the Builder

1. **Empirical Ronin Flash-Safety Verification (Step 1 of Build):** Test live on the plugged-in Ronin whether `CMD 0x0B` updates LEDs without `0x02` (`STOP_COMM`), or whether `0x12` works once `mode=19` is active; wire the Ronin driver to use the RAM-only path if confirmed, or enforce change-threshold + rate-capped `0x0B` / optional fast-static `0x06` fallback if flash commits are required.
2. **Exact Key-Coordinate Calibration (`ronin_layout.py`):** Map `CMD 0x1B` (`126` active hardware slots) to normalized `(x, y)` coordinates `(0..1, 0..1)` using `akashrchandran/ronin-config`'s verified physical slot order (`320f_5055_2` / `3`) so left-to-right and top-to-bottom colours align cleanly with physical keycaps.
3. **DXGI Multi-Monitor & Exclusive-Fullscreen Handling:** Handle `dxcam` target monitor selection, sleep/wake/UAC desktop switches (graceful capture re-init without crashing), and `pythonw.exe` desktop shortcut for silent launch into tray.
4. **Automated Unit Tests:** Test black-bar cropping, HSV vibrancy/gamma/floor math, scene-cut smoothing, ASUS `0x5D` packet serialization, and Ronin checksum/56-byte chunk framing without needing live HID hardware in unit tests.
