"""Ship mode: power on -> everything starts by itself.

Runs inside app.py (--ship). Two supervisor threads keep looking for hardware:
  * TI radar  : find CLI + data ports, send road_profile.cfg, stream frames into the
                point-cloud parser and the surface matcher. Replug or radar reset ->
                re-detect and re-configure automatically.
  * ESP32 hub : find the XIAO ESP32-S3 (temp/humidity, ToF, accel, GPS) and read its
                JSON lines. Replug -> re-detect.
Nothing here needs a person at a keyboard. Status is shown on the dashboard.
"""
import json, re, time

TI_CP2105 = (0x10C4, 0xEA70)   # AWR6843ISK standalone: Silicon Labs dual UART (Enhanced = CLI, Standard = data)
TI_XDS110 = (0x0451, 0xBEF3)   # ISK on MMWAVEICBOOST / XDS110 (interface 0 = CLI, 3 = data)
ESP32_VIDS = (0x303A,)         # Espressif native USB (XIAO ESP32-S3)


def _iface(p):
    m = re.search(r':\d+\.(\d+)$', p.location or '')
    return int(m.group(1)) if m else None


def _order(ports):
    return sorted(ports, key=lambda p: (_iface(p) if _iface(p) is not None else 99, p.device))


def find_radar(ports=None):
    """Return (cli, data) device names or (None, None)."""
    if ports is None:
        from serial.tools import list_ports
        ports = list(list_ports.comports())
    for vid_pid in (TI_CP2105, TI_XDS110):
        group = [p for p in ports if (p.vid, p.pid) == vid_pid]
        if len(group) < 2: continue
        # Windows names the CP2105 ports; prefer the description when present.
        enh = [p for p in group if 'enhanced' in (p.description or '').lower()]
        std = [p for p in group if 'standard' in (p.description or '').lower()]
        if enh and std: return enh[0].device, std[0].device
        g = _order(group)
        return g[0].device, g[-1].device
    return None, None


def find_esp32(ports=None, exclude=()):
    if ports is None:
        from serial.tools import list_ports
        ports = list(list_ports.comports())
    for p in ports:
        if p.vid in ESP32_VIDS and p.device not in exclude: return p.device
    return None


def _status(m, key, text):
    with m.lock:
        m.ship[key] = text


def radar_supervisor(m, cfg_path, surface_enabled, fixed=(None, None), baud=921600):
    import serial
    from radar import Parser, configure
    failures = 0
    while True:
        cli, data = fixed if all(fixed) else find_radar()
        if not cli:
            _status(m, 'radar', 'Waiting for TI radar USB (check cable / power)')
            time.sleep(3); continue
        with m.lock: m.ship['ports'].update(radar_cli=cli, radar_data=data)
        try:
            _status(m, 'radar', f'Configuring radar on {cli}')
            configured = True
            try:
                configure(cli, cfg_path, tolerant=('sensorStop', 'flushCfg'))
                failures = 0
            except Exception as e:  # radar may already be streaming this config (app restart)
                configured = False; failures += 1
                with m.lock: m.errors['radar'] = 'Config: ' + str(e)[:160]
            parser = Parser()
            surface = None
            if surface_enabled:
                from surface import Surface
                surface = Surface(m)
            with serial.Serial(data, baud, timeout=.2) as s:
                last = time.monotonic(); frames = 0
                _status(m, 'radar', 'Radar running' if configured else 'Radar not answering (powered off?), checking for data')
                while True:
                    chunk = s.read(8192)
                    if surface and chunk: surface.feed(chunk)
                    got = parser.feed(chunk) if chunk else []
                    for f in got: m.set_radar(f)
                    if got:
                        frames += len(got); last = time.monotonic()
                        if not configured and frames > 5: _status(m, 'radar', 'Radar running (existing stream)')
                    if time.monotonic() - last > 5:
                        raise TimeoutError('no radar frames for 5 s')
        except Exception as e:
            msg = type(e).__name__ + ': ' + str(e)[:120]
            if failures >= 3:
                msg += ' | If the radar IS powered and this repeats, unplug/replug its USB.'
            with m.lock: m.errors['radar'] = msg
            _status(m, 'radar', 'Radar off or not answering, retrying every few seconds')
            time.sleep(3)


def sensor_supervisor(m, fixed=None):
    import serial
    while True:
        with m.lock: radar_ports = tuple(v for k, v in m.ship['ports'].items() if k.startswith('radar'))
        port = fixed or find_esp32(exclude=radar_ports)
        if not port:
            _status(m, 'sensors', 'Waiting for ESP32 sensor board USB')
            time.sleep(3); continue
        with m.lock: m.ship['ports']['sensors'] = port
        try:
            with serial.Serial(port, 115200, timeout=1) as s:
                _status(m, 'sensors', 'Sensors running')
                quiet = time.monotonic()
                while True:
                    line = s.readline(4096)
                    if not line:
                        if time.monotonic() - quiet > 6: raise TimeoutError('no sensor data for 6 s')
                        continue
                    quiet = time.monotonic()
                    if line.startswith(b'#'): continue
                    try: m.ingest(json.loads(line))
                    except (ValueError, TypeError, AttributeError) as e:
                        with m.lock: m.errors['sensor'] = str(e)[:120]
        except Exception as e:
            with m.lock: m.errors['sensor'] = type(e).__name__ + ': ' + str(e)[:120]
            _status(m, 'sensors', 'Sensor board lost, retrying')
            time.sleep(3)


def load_control_code(path):
    import os, pathlib
    code = os.environ.get('ROADSENSE_CONTROL_CODE')
    if not code and path and pathlib.Path(path).expanduser().is_file():
        code = pathlib.Path(path).expanduser().read_text().strip()
    return code
