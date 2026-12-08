# RoadSense: combined RoadMonitorUnified + RoadView

One Pi app that brings together:

- The **TI AWR6843ISK radar** (60 GHz FMCW): point cloud, live range profile, and dry / water / ice surface matching.
- The **XIAO ESP32-S3 sensor board**: ToF, ADXL335, GPS and a **DHT11 temperature/humidity sensor** on D9.
- The **live map** (OpenStreetMap, in grayscale to match the red/white/black theme), with pins for potholes, debris, ice and water.
- A **radar technical panel**: range profile, radar specs worked out from the config file, dew point / frost risk, and classifier confidence.
- Recording, CSV export and optional Firebase backup.
- **Ship mode.** Power the device on and everything starts by itself: radar config, sensors, server, and a full-screen dashboard. Phones and laptops on the same network can open the dashboard too.

RoadMonitorUnified and the RoadView download are left untouched. This folder is a new, separate copy.

## How ice is decided

The radar decides **whether** something is on the road. The temperature sensor decides **water or ice**.

| Radar match | Air temperature | Road surface shown |
|---|---|---|
| dry | any | **DRY** (adds a cold-air note at 3 °C or below) |
| water/wet **or** ice | ≤ 1 °C | **ICE** |
| water/wet **or** ice | 1 to 3 °C | **ICE POSSIBLE** |
| water/wet **or** ice | above 3 °C | **WATER** |
| water/wet **or** ice | sensor missing | **WATER OR ICE** |
| unknown | any | **UNKNOWN** |
| no live radar | any | **NOT ASSESSED** |

- **Hysteresis.** Once the reading is ICE, it stays ICE until the air reaches 2 °C. The cold-air caution clears at 5 °C.
- **Settings.** Every threshold is in `config.json` (`ice_air_max_c`, `ice_air_clear_c`, `cold_air_max_c`, `cold_air_clear_c`).
- **Map pins.** When a water or ice result holds for 3 radar windows in a row, it becomes an event with a GPS pin. The same state won't create another pin for 10 seconds.
- **DHT11 vs DHT22.** A **DHT11 can't read below 0 °C**. With one, ICE only triggers at 0–1 °C readings. For real ice work use a **DHT22**, then change `DHT_TYPE` in the sketch.
- **Air temperature isn't road temperature.** The road can be colder than the air, for example on bridges, in shade, or overnight. "No ice" never means the road is safe.

### How the surface matching works

- **Range profile.** Each radar frame (about 14 per second) reports the received power in each 24.4 cm range bin.
- **Reference profiles.** For each surface (dry, wet, ice), the **median profile** of the recorded samples (`data/surface_samples.json`) is that surface's centroid.
- **Matching.** The live profile is compared with each centroid using a **normalized RMS distance**. Only **range bins 3–6 (0.73–1.71 m)** are used. The closest centroid wins.
- **Confidence check.** The result is reported as **UNKNOWN** in two cases:
  - the best match isn't clearly better than the second best: separation margin `(d_2nd − d_best) / d_2nd` below **0.25**;
  - the live profile is too far from every centroid.
- **What this is.** It's nearest-centroid template matching against our own samples. It's not a neural network, and the margin is not a probability.
- **Config check.** Matching only runs if `road_profile.cfg` is the config the samples were recorded with. The check ignores Windows/Mac line endings.

## Mounting height and recording samples

The road has to fall inside the matching window, **0.73–1.71 m** from the face of the radar board.

| | Height (radar board → surface) |
|---|---|
| Works | **0.75–1.2 m (30–47 in)** |
| Best | **≈ 1.0 m (40 in)** |
| Too low (UNKNOWN) | below 0.73 m (29 in) |
| ToF limit (potholes / debris) | ≈ 1.2 m (47 in) |

- **Bumper mounts.** A bumper is usually 0.45–0.6 m high, which is below the matching window. For a mount that low, **re-record the samples at the real height** and move the matching bins to cover it (for example bins 1–4 for about 0.5 m).
- **Use one height for everything.** Record dry, wet and ice at the **same height and on the same base surface**, so the only thing that changes is the condition.
- **Beam footprint.** At about 1 m the beam covers roughly **3 m wide × 0.5 m long** (about ±60° side to side, ±15° front to back). A small ice tray is mostly floor to the radar. Use as large an area as possible, at least **1 m × 0.6 m (3 ft × 2 ft)**, centred, with no metal nearby.
- **Config values.** Set `radar_mount_height_m` and `radar_pitch_down_deg` in `config.json` once the box is mounted. The radar height readout stays blank until they're set.
- **Where it reads.** It reads the road **directly under the vehicle**, not ahead of it.

## 1. Flash the sensor board

1. Open `firmware/RoadSenseS3/RoadSenseS3.ino` in the Arduino IDE (1.8.19 and 2.x both work).
   - **Board:** XIAO_ESP32S3 (esp32 core by Espressif).
   - **Tools → USB CDC On Boot: Enabled.** Without it the Pi receives no data.
   - **Libraries (Library Manager):**
     - **DHT sensor library** (Adafruit; accept "Install all")
     - **Adafruit_VL53L0X**
     - **TinyGPSPlus** (Mikal Hart)
2. Wire it like this, using the header labels:

   | Sensor | XIAO pin |
   |---|---|
   | ADXL335 X / Y / Z | D0 / D1 / D2 |
   | DHT11 DATA | **D9 (GPIO8)**, powered from 3V3. Add a 10 kΩ pull-up to 3V3 if the module has none. |
   | VL53L0X SDA / SCL | D4 / D5 |
   | GPS TX | D7 |

3. **Upload.** If the upload fails: hold **B**, tap **R**, release **B**, then upload again.
4. **Check it.** Serial Monitor at 115200 should print `# RoadSense S3 ready ... Temp sensor: OK on D9`, followed by JSON lines.

What the board sends:

- Over USB to the Pi: one JSON line every 100 ms, including `temp_c` and `humidity_pct`.
- The board still advertises its old BLE packets for `RoadView.html`. The Pi app no longer uses Bluetooth.

**Use a data USB-C cable.** A charge-only cable powers the board, but the Pi never sees it, and the dashboard says "Waiting for ESP32 sensor board USB". Check with `ls /dev/ttyACM*`.

## 2. Try it without hardware

```bash
python3 app.py --demo --db demo.sqlite --control-code 482631
```

Then open http://localhost:8000 and click **Use this Pi's browser**. The demo swings the air temperature between 0 and 9 °C, so you'll see DRY, WATER, ICE POSSIBLE and ICE.

## 3. Ship mode on the Pi

Use Raspberry Pi OS with the desktop.

```bash
cd ~/Road-Surface-Condition-Radar/RoadSense
bash shipmode/install_ship_mode.sh      # prints your 6-digit control code
sudo reboot
```

After the install, turning on the device does all of this:

1. The Pi boots and logs in to the desktop automatically. Screen blanking is turned off.
2. `roadsense.service` starts `app.py --ship --host 0.0.0.0`. It:
   - **auto-detects the TI radar**. It looks for the CP2105 "Enhanced" port (CLI) and "Standard" port (data), or for an XDS110.
   - **sends `road_profile.cfg`** to the radar, retrying until the radar answers.
   - auto-detects the **ESP32-S3** (USB vendor ID 303a).
   - turns on surface matching.
   - **re-detects by itself** if a cable is unplugged and plugged back in. Nothing needs restarting.
3. The **kiosk** opens Chromium full screen on `localhost:8000/?ship=1`. The kiosk:
   - waits as long as needed for the server, so you never land on "localhost refused to connect";
   - **closes and reopens the page** if the server is unreachable for about 10 s;
   - runs as a single copy only (lock file plus its own browser profile), so it can't get into a refresh loop.

### Control code

- **What it's for.** Start recording, Stop and Calibrate ask for a 6-digit code. Viewing needs no code.
- **Where it's kept.** In `~/.config/roadsense/control_code`. See it with `cat ~/.config/roadsense/control_code`.
- **Changing it.** **Type** the command by hand (pasting can add junk characters), then restart:

  ```bash
  echo 242424 > ~/.config/roadsense/control_code
  sudo systemctl restart roadsense
  ```

- **If the file is missing or isn't exactly 6 digits**, ship mode makes a new random code, saves it, and logs it:

  ```bash
  journalctl -u roadsense -b | grep "control code"
  ```

### Viewing from a phone or laptop

- **Address.** With `--host 0.0.0.0`, any device **on the same network** can open:
  - `http://raspberrypi.local:8000/?ship=1`
  - or `http://<pi-ip>:8000/?ship=1`, where you get the IP from `hostname -I` on the Pi.
- **Campus Wi-Fi usually blocks one device from reaching another.** For expo or demos, use a **phone hotspot** and join the Pi and the viewing devices to it.
- **Who can do what.** Anyone on that network can watch. Recording and calibration still need the control code.
- **No network at all?** The device itself needs none. The radar and sensors are on USB, GPS comes from satellites, and recordings stay on the SD card. Only street-map tiles, git, SSH and cloud backup need a network. Without internet the map shows the offline route view.

### Everyday commands

| Task | Command |
|---|---|
| Live logs | `journalctl -u roadsense -f` |
| Is the server answering? | `curl -s localhost:8000/api/state \| head -c 100` |
| Restart the server | `sudo systemctl restart roadsense` |
| Close the kiosk window | `pkill -f roadsense-kiosk.sh; pkill -f roadsense-kiosk-profile` |
| Reopen the kiosk (from tty/SSH) | `DISPLAY=:0 WAYLAND_DISPLAY=wayland-0 nohup ~/Road-Surface-Condition-Radar/RoadSense/shipmode/roadsense-kiosk.sh >/dev/null 2>&1 &` |
| Back to the desktop from a tty | Ctrl+Alt+F7 (or F1) |
| Screenshot | Print Screen, or `grim ~/screen.png` |
| Turn ship mode off | `bash shipmode/uninstall_ship_mode.sh` |
| Pin ports manually | Add `--radar-cli-port ... --radar-data-port ... --sensor-port ...` to the service's `ExecStart` |

### Updating the code

Edit and push from the Mac. On the Pi, only pull:

```bash
cd ~/Road-Surface-Condition-Radar && git pull && sudo systemctl restart roadsense
```

Changes to the web page only need F5 on the dashboard. Python changes need the restart.

### Troubleshooting

| What you see | Cause / fix |
|---|---|
| "localhost refused to connect" | The server isn't running. Run `journalctl -u roadsense -b --no-pager \| tail -30`. |
| Service restarting with `--control-code must have six digits` | Old code. Pull the latest version (it now makes a new code) or fix the file by hand. |
| "Waiting for ESP32 sensor board USB" | Charge-only cable or a loose plug. `ls /dev/ttyACM*` should list a port. |
| Temperature `—` while ToF works | DHT wiring: data on D9, 3V3, GND, pull-up. |
| "surface matching off (config mismatch)" | `road_profile.cfg` is not the config the samples were recorded with. |
| Surface always UNKNOWN | The mount height is outside 0.73–1.71 m, or the samples were recorded at a different height or on a different surface. |
| Kiosk keeps refreshing | Two launchers. Delete `~/.config/autostart/roadsense-kiosk.desktop` when labwc autostart is used. |
| Radar "lost, retrying", calibration status `0xffe` | The radar is short of power. Feed it 5 V on T13 (T12 = GND) instead of the Pi's USB. |

## Dashboard sections

1. **Connection hub:** Pi local, demo.
2. **Road overview:** fused road surface, air temperature/humidity, potholes, debris.
3. **Live map & sensors:** GPS trail and pins, plus every raw reading.
4. **Radar surface intelligence:** fused result and a plot of each surface's centroid distance over time. Lower means a closer match.
5. **Radar technical:**
   - **Live range profile:** power (dB) against range (m), with the strongest return marked and the matching bins shaded.
   - **Radar configuration**, worked out from `road_profile.cfg`:
     - 60 GHz start frequency, 30 MHz/µs slope;
     - **614.4 MHz sampled bandwidth → 24.4 cm range resolution (c / 2B)**;
     - 256 samples @ 12.5 Msps;
     - 1 TX × 2 RX;
     - 16 chirps per frame, 71.4 ms frames (14 fps);
     - maximum velocity ±1.13 m/s.
   - **Dew point & frost risk** (Magnus formula), dew-point spread and frost point.
   - **Classifier confidence:** separation margin with the 0.25 threshold, measured frame rate, detected points and rejected packets.
6. **Recording & events:** start/stop (needs the code), CSV export, event list.

## Checks

```bash
python3 -m unittest discover -s tests -v
```

There are 24 tests. They cover the fusion and hysteresis logic, the ice and water events with GPS pins, port auto-detection for Linux and Windows names, the radar parser and the CSV export.

**Hardware status (Dec 2026):** ship mode runs on the real Pi 4 with the AWR6843ISK and the ESP32-S3: auto-start, radar config, sensor detection and the live dashboard all work. Surface matching has **not** been validated on a real road at the final mount height yet.

The older documentation is in `ORIGINAL_ROADMONITOR_README.md`.
