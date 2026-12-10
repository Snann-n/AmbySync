# AmbiSync

Lightweight Windows screen-to-RGB ambilight synchronization for **built-in laptop keyboards, lightbars, and external mechanical keyboards**, tuned specifically for anime and cinema.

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
- **Clean Tray App**
  - Presets (`Anime`, `Cinema`, `Gaming`, `Chill`), independent device enable toggles & brightness trims, monitor hot-plug dropdown, `--minimized` Windows startup toggle, and clean hardware restoration on pause/exit.

## Quick Setup (Any Windows 10/11 PC)

1. Clone this repository:
   ```powershell
   git clone https://github.com/<your-username>/AmbiSync.git
   cd AmbiSync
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

### External Keyboards & Non-ASUS Laptops
Plug in your keyboard and launch **AmbiSync**:
- If your laptop or keyboard is natively supported (**ASUS Aura** or **EVision `0x320F`**), it connects automatically with no extra software.
- If an external RGB keyboard or unsupported laptop brand is detected, click **Install / Start OpenRGB** right in the AmbiSync window to install OpenRGB via `winget` and start its local SDK server (`127.0.0.1:6742`).

## Tips for Browser Streaming (Netflix / Crunchyroll / Anime Sites)
If the preview shows **Sustained Black / DRM**, disable **Graphics / Hardware Acceleration** in your browser settings so HDCP DRM video frames become visible to screen capture.

## Development & Tests

```powershell
uv run pytest -v
```
