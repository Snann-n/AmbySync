# AmbiSync

Lightweight Windows screen-to-RGB ambilight synchronization for **built-in laptop keyboards, lightbars, and external mechanical keyboards**, tuned specifically for anime and cinema.

<p align="center">
  <img src="docs/assets/main-ui.png" alt="AmbiSync Main Controls" width="380" />
  <img src="docs/assets/drivers-ui.png" alt="AmbiSync Drivers & Keys Panel" width="400" />
</p>

## Features

- **Universal Device Detection & Drivers**
  - **ASUS ROG / Strix / Zephyrus / Flow (`0x0B05`)** — Zero-install native `0x5D 0xBC` Direct Mode supporting 4-zone, lightbar, and single-zone Aura laptops, with clean firmware restore (and G-Helper polling conflict detection).
  - **EVision V2 / Sonix Per-Key Keyboards (`0x320F`, e.g. EvoFox Ronin, Redragon, Ajazz, KeebMonkey)** — Zero-install native volatile RAM streaming (`0x12` / `0x13`) for smooth flicker-free per-key updates with zero flash wear.
  - **Every Other Laptop or External Keyboard (Razer, Corsair, Logitech, Keychron, SteelSeries, HyperX, Wooting, MSI, Lenovo, etc.)** — Automatic detection + 1-click **Install / Start OpenRGB** button (via `winget install OpenRGB.OpenRGB`) and full 2D matrix spatial sync over the OpenRGB SDK.
- **Anime & Cinema Colour Engine**
  - Auto-crops black letterbox/pillarbox bars (`detect_content_box`) while avoiding false crops on dark scenes.
  - Samples the `35%–88%` vertical zone for bottom laptop lightbars so subtitles and the Windows taskbar don't wash out colors.
  - Dual-rate EMA smoothing: silky pans with crisp scene-cut snaps, gamma lift, luma-preserving saturation boost, and an ambient dark floor.
- **Fast Capture With Built-In Resilience**
  - Hardware-accelerated `BGRA` DXGI Desktop Duplication (`dxcam` without OpenCV) with cached GDI `StretchBlt` failover and lock-screen idle backoff.
- **Clean Tray App & System Integration**
  - Presets (`Anime`, `Cinema`, `Gaming`, `Chill`), independent device enable toggles & brightness trims, monitor hot-plug dropdown, `--minimized` Windows startup toggle, global **`Ctrl+Alt+A`** Pause/Resume hotkey, automatic **Pause on Lock / Sleep** with auto-resume on unlock/wake, and clean hardware restoration on pause/exit.

## Quick Setup (Any Windows 10/11 PC)

1. Clone this repository:
   ```powershell
   git clone https://github.com/Snann-n/AmbySync.git
   cd AmbySync
   ```
2. Run the one-click installer (installs `uv` if needed, sets up Python 3.14, and creates the Desktop shortcut):
   ```bat
   install.bat
   ```
   Or manually via `uv`:
   ```powershell
   uv sync
   uv run python -m ambisync
   ```

### External Keyboards, Drivers & Vendor Software Compatibility
Plug in your keyboard and launch **AmbiSync**, or open **Drivers & Keys** in the top bar:
- **Zero-install native drivers:** **ASUS Aura** (`0x0B05`) and **EVision V2 (`0x320F`)** keyboards connect automatically.
- **Universal external keyboards & non-ASUS laptops:** Click **Install / Start OpenRGB** to install OpenRGB via `winget` and start its SDK server (`127.0.0.1:6742`), or click **Open OpenRGB UI** to adjust custom zone counts.
- **Use your keyboard with its OEM driver/configurator cleanly:** Click **Release to Vendor App** (or **Pause & Restore** / `Ctrl+Alt+A`) to restore lighting and close HID handles cleanly so Logitech G HUB, Razer Synapse, Corsair iCUE, Armoury Crate, or EvoFox configurators work without conflicts. Conflicting RGB apps, OpenRGB duplicate native detectors (`Prevent OpenRGB Duplicate-Owner Overlap`), and Bluetooth/wireless read-only modes are flagged automatically.
- **On-board EVision controls & Live Key/Chatter Tester:** Adjust Win-Key Lock, WASD/Arrow swap, hardware Anti-Chatter Debounce (`0–4`), reset onboard lighting, and test key hold time, simultaneous NKRO depth, and switch chatter (`<25 ms`) live.

## Building a Standalone `.exe` Bundle (Optional)

GitHub Actions automatically builds `AmbiSync-Windows-x64.zip` on version tags (`v*`) via [.github/workflows/release.yml](.github/workflows/release.yml). To build locally:

```powershell
.\scripts\build_exe.ps1
```

## Tips for Browser Streaming (Netflix / Crunchyroll / Anime Sites)
If the preview shows **Sustained Black / DRM**, disable **Graphics / Hardware Acceleration** in your browser settings so HDCP DRM video frames become visible to screen capture.

## Development & Tests

```powershell
uv run pytest -v
```
