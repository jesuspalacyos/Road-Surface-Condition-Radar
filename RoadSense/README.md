# RoadSense: combined RoadMonitorUnified + RoadView

One Pi app that brings together:

- The **TI AWR6843ISK radar**: point cloud plus dry / water / ice surface matching.
- The **XIAO ESP32-S3 sensor board**: ToF, ADXL335, GPS and a new **DHT temperature/humidity sensor**.
- The **live map** (OpenStreetMap, in grayscale to match the red/white/black theme), with pins for potholes, debris, ice and water.
- Recording, CSV export and optional Firebase backup. These work the same as before.
- **Ship mode.** Switch the device on and everything starts by itself: radar config, sensors, server, and a full-screen browser.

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

## 1. Flash the sensor board

1. Open `firmware/RoadSenseS3/RoadSenseS3.ino` in Arduino IDE 2.
   - Board: **XIAO_ESP32S3**, with "USB CDC On Boot" set to Enabled.
   - Libraries: Adafruit VL53L0X, TinyGPSPlus, DHT sensor library (Adafruit).
2. Wire it like this, using the header labels:

   | Sensor | XIAO pin |
   |---|---|
   | ADXL335 X / Y / Z | D0 / D1 / D2 |
   | DHT DATA | **D3** (add a 10 kΩ pull-up to 3V3 if the module has none) |
   | VL53L0X SDA / SCL | D4 / D5 |
   | GPS TX | D7 |

3. What the board sends:
   - Over USB to the Pi: one JSON line every 100 ms, including `temp_c` and `humidity_pct`.
   - Over BLE: the same packets as before, so the old `RoadView.html` page still works with this board.

The firmware has **not been compiled here**. Click Verify in the Arduino IDE before uploading.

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
2. `roadsense.service` starts. It:
   - **auto-detects the TI radar**. It looks for the CP2105 "Enhanced" port (CLI) and "Standard" port (data), or for an XDS110.
   - **sends `road_profile.cfg`** to the radar, retrying until the radar answers.
   - auto-detects the **ESP32-S3**.
   - turns on surface matching.
   - **re-detects and re-configures by itself** if a cable is unplugged and plugged back in.
3. Chromium opens **full screen** on the dashboard and connects automatically. The SHIP MODE badge appears, and the sensor panel shows "All systems on" once both the radar and the sensors are running.

### If the Pi stays powered all the time

The Pi doesn't need to reboot for ship mode to work:

- The service and the full-screen dashboard start once, when the Pi first boots, and then keep running.
- The radar and the sensor board are checked every few seconds.
- **When the radar or sensors are switched on** (battery switch, plug-in, or 5 V on T13), they are found, the radar is sent its config, and the dashboard changes from "Radar off or not answering" to "All systems on". No keyboard needed.
- **When they are switched off**, the dashboard shows that they're off, and everything restarts by itself the next time they come back on.
- If Chromium crashes or gets closed, it reopens after 5 seconds. To leave the kiosk for good, run `pkill -f roadsense-kiosk`.
- Recording only runs while you have it started. Stop it at the end of a test so the database doesn't keep growing.

Other commands:

- **Logs:** `journalctl -u roadsense -f`
- **Turn ship mode off:** `bash shipmode/uninstall_ship_mode.sh`
- **Pin ports manually** (if auto-detect picks the wrong one): edit the service's `ExecStart` and add `--radar-cli-port ... --radar-data-port ... --sensor-port ...`.

Start recording, Stop and Calibrate still need the control code. It's stored in `~/.config/roadsense/control_code`.

**Power note:** the radar's calibration status was `0xffe` on USB power only. If ship mode keeps showing "Radar lost, retrying", power the radar from 5 V (T13 = 5 V, T12 = GND) instead of the Pi's USB port.

## Checks

```bash
python3 -m unittest discover -s tests -v
```

There are 24 tests. They cover the fusion and hysteresis logic, the ice and water events with GPS pins, port auto-detection for Linux and Windows names, the radar parser and the CSV export.

The full ship pipeline was also tested end to end on emulated serial ports: a fake radar CLI and data stream, plus a fake ESP32. It has **not** been tested on your actual Pi, radar or sensors.

The older documentation is in `ORIGINAL_ROADMONITOR_README.md`.
