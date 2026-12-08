#!/usr/bin/env python3
import hashlib
import argparse, asyncio, json, math, os, pathlib, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from core import Monitor, Store, SERVICE, TELEMETRY, CONTROL
from radar import Parser, configure
from reporting import iter_csv
ROOT=pathlib.Path(__file__).resolve().parent

def sensors(m,port):
    import serial
    while True:
        try:
            with serial.Serial(port,115200,timeout=1) as s:
                while True:
                    line=s.readline(4096)
                    if not line or line.startswith(b'#'): continue  # firmware status text
                    try: m.ingest(json.loads(line))
                    except (ValueError,TypeError,AttributeError) as e:
                        with m.lock: m.errors['sensor']=str(e)[:120]
        except Exception as e:
            with m.lock: m.errors['sensor']=type(e).__name__+': check port, permissions and cable'
            time.sleep(3)

def radar(m,port,baud,surface_enabled=False):
    import serial
    while True:
        try:
            parser=Parser()
            from surface import Surface
            surface=Surface(m) if surface_enabled else None
            with serial.Serial(port,baud,timeout=.2) as s:
                while True:
                    data=s.read(8192)
                    if surface: surface.feed(data)
                    for f in parser.feed(data): m.set_radar(f)
                    if parser.rejected:
                        with m.lock: m.errors['radar']='Rejected UART frames; check SDK3 OOB firmware/config. Count: '+str(parser.rejected)
        except Exception as e:
            with m.lock: m.errors['radar']=type(e).__name__+': check radar data port and firmware'
            time.sleep(3)

def demo(m):
    i=0
    while True:
        phase=i%260; t=i/1000
        mm=580+(85 if 80<phase<90 else -75 if 160<phase<170 else 0)
        m.set_radar({'frame':i,'points':[(0,1,-.5)]*3,'range_power_mean':None})
        temp=round(4.5+4.5*math.cos(i/300),1)  # slowly swings 0..9 C so WATER/ICE POSSIBLE/ICE all appear
        m.ingest({'schema':'road-v1','tof_mm':mm,'ax':0,'ay':0,'az':1+.02*math.sin(i),
                  'gps_fix':True,'lat':32.985+0.001*math.sin(t),'lon':-96.75+0.001*math.cos(t),
                  'speed_kmh':8,'satellites':9,'temp_c':temp,'humidity_pct':round(70+10*math.sin(i/90),1),'temp_sensor':'DHT22'})
        if i%3==0:
            label=['dry','water/wet','ice','water/wet'][(i//120)%4]
            k={'dry':0,'water/wet':1,'ice':2}[label]
            m.set_surface({'label':label,'margin':.45,'distances':[.35+abs(j-k)*1.1+.1*math.sin(i/5+j) for j in range(3)],
                           'time':time.time(),'frame':i,'experimental':True,'simulated':True})
        i+=1; time.sleep(.1)

def cloud(m,key):
    # Explicit credentials on Pi only. Idempotent document IDs survive retries/reboots.
    import firebase_admin
    from firebase_admin import credentials, firestore
    with m.lock: m.cloud['enabled']=True
    db=None
    while True:
        try:
            if db is None:
                app=firebase_admin.get_app() if firebase_admin._apps else firebase_admin.initialize_app(credentials.Certificate(key))
                db=firestore.client(app)
            rows=m.store.pending()
            if rows:
                batch=db.batch()
                for ident,session,ts,kind,payload in rows:
                    ref=db.collection(m.c['cloud_collection']).document(m.c['cloud_device_id']).collection('records').document(ident)
                    batch.set(ref,{'session':session,'timestamp':ts,'kind':kind,'data':json.loads(payload)})
                batch.commit(timeout=15)
                m.store.mark([r[0] for r in rows])
                with m.lock: m.cloud.update(last_sync=time.time(),error=None)
            time.sleep(2)
        except Exception as e:
            # Never echo credentials or full provider payloads into BLE/browser logs.
            msg='Cloud unavailable ('+type(e).__name__+'). Data remains queued on Pi.'
            if 'Invalid JWT Signature' in str(e): msg='Firebase key rejected: generate a new service-account key and restart.'
            with m.lock: m.cloud['error']=msg
            time.sleep(10)

def ble_snapshot(s):
    """Trimmed state for slow BLE links: only what the dashboard draws (~5x smaller)."""
    sf=s.get('surface') or {}
    keep=lambda d,keys:{k:d.get(k) for k in keys if d.get(k) is not None}
    r=lambda v,n=3: round(v,n) if isinstance(v,float) else v
    return {'time':round(s['time'],1),'demo':s['demo'],'sensor_fresh':s['sensor_fresh'],'radar_fresh':s['radar_fresh'],
        'calibrated':s['calibrated'],'calibrating':s['calibrating'],'recording':s['recording'],'session':s['session'],'saved':s['saved'],
        'current_alert':s['current_alert'],'message':s['message'],'errors':s['errors'],'ship':s.get('ship'),
        'sensor':{k:r(v) for k,v in keep(s['sensor'],['tof_mm','depth_mm','shock_g','gps_fix','lat','lon','speed_kmh','satellites','temp_c','humidity_pct','temp_sensor']).items()},
        'radar':keep(s['radar'],['road_points','height_mm']),
        'surface':{'fresh':sf.get('fresh',False),'label':sf.get('label'),'time':r(sf.get('time'),1),'margin':r(sf.get('margin')),
                   'distances':[r(d) for d in sf.get('distances') or []]} if sf.get('fresh') else {'fresh':False},
        'condition':keep(s['condition'],['state','title','detail','cold_air','freezing_air']),
        'events':[{k:r(v,6) if k in('lat','lon') else r(v,1) for k,v in keep(e,['time','label','evidence','lat','lon','temp_c']).items()} for e in s['events'][:5]],
        'cloud':keep(s['cloud'],['enabled','pending','last_sync','error'])}

async def ble(m,token):
    from bless import BlessServer, GATTCharacteristicProperties as P, GATTAttributePermissions as A
    server=BlessServer(name='RoadMonitor-Pi',loop=asyncio.get_running_loop())
    def write(characteristic,value,**kwargs):
        try:
            # ASCII: six-digit local control code + ':' + verb, <=20 bytes.
            code,cmd=bytes(value).decode().split(':',1)
            if code!=token: return
            m.command(cmd)
        except (ValueError,UnicodeError): pass
    server.write_request_func=write
    await server.add_new_service(SERVICE)
    await server.add_new_characteristic(SERVICE,TELEMETRY,P.notify,bytearray(),A.readable)
    await server.add_new_characteristic(SERVICE,CONTROL,P.write,bytearray(),A.writeable)
    await server.start()
    print('BLE advertising: RoadMonitor-Pi. Browser controls require your --control-code.')
    try:
        while True:
            # 20-byte notifications work with default ATT MTU; RS starts a frame and LF ends it.
            data=b'\x1e'+json.dumps(ble_snapshot(m.snapshot()),separators=(',',':'),ensure_ascii=True).encode()+b'\n'
            for offset in range(0,len(data),20):
                server.get_characteristic(TELEMETRY).value=bytearray(data[offset:offset+20])
                server.update_value(SERVICE,TELEMETRY)
                await asyncio.sleep(.05)
            await asyncio.sleep(.3)
    finally: await server.stop()

def http(m,port,token,host='127.0.0.1'):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*a): pass
        def reply(self,code,data,kind='application/json'):
            self.send_response(code); self.send_header('Content-Type',kind); self.send_header('Cache-Control','no-store'); self.end_headers(); self.wfile.write(data)
        def do_GET(self):
            path=self.path.split('?',1)[0]
            if path=='/api/state': self.reply(200,json.dumps(m.snapshot()).encode())
            elif path in ('/','/index.html'): self.reply(200,(ROOT/'web/index.html').read_bytes(),'text/html; charset=utf-8')
            else: self.reply(404,b'{}')
        def do_POST(self):
            if self.path=='/api/export':
                if self.headers.get('X-Control-Code')!=token: return self.reply(403,b'{"error":"Wrong control code"}')
                try:
                    n=int(self.headers.get('Content-Length','0'))
                    if n<1 or n>256: raise ValueError()
                    body=json.loads(self.rfile.read(n))
                    if not isinstance(body,dict): raise ValueError()
                    session=body.get('session')
                    if session is not None and (not isinstance(session,str) or len(session)>64): raise ValueError()
                except (ValueError,TypeError): return self.reply(400,b'{"error":"Invalid export request"}')
                self.send_response(200)
                self.send_header('Content-Type','text/csv; charset=utf-8')
                self.send_header('Content-Disposition','attachment; filename="roadsense-recordings.csv"')
                self.send_header('Cache-Control','no-store')
                self.end_headers()
                try:
                    for chunk in iter_csv(m.store,session): self.wfile.write(chunk.encode('utf-8'))
                except (BrokenPipeError,ConnectionResetError): pass
                return
            if self.path!='/api/command': return self.reply(404,b'{}')
            if self.headers.get('X-Control-Code')!=token: return self.reply(403,b'{"error":"Wrong control code"}')
            try:
                n=int(self.headers.get('Content-Length','0'))
                if n<1 or n>100: raise ValueError()
                m.command(json.loads(self.rfile.read(n))['command']); self.reply(200,b'{}')
            except Exception: self.reply(400,b'{"error":"Invalid command"}')
    ThreadingHTTPServer((host,port),Handler).serve_forever()

def cfg_matches(path):
    """True if the radar .cfg is the one the surface model was trained with (ignores CRLF vs LF)."""
    raw=pathlib.Path(path).read_bytes(); lf=raw.replace(b'\r\n',b'\n')
    from radar_model import load_model
    want=load_model()[0]["cfg_sha256"]
    return want in {hashlib.sha256(x).hexdigest() for x in (raw,lf,lf.replace(b'\n',b'\r\n'))}


def main():
    p=argparse.ArgumentParser(description='RoadMonitor: USB sensors/radar -> Pi -> BLE browser')
    p.add_argument('--surface',action='store_true',help='Enable experimental matching with the bundled training profile')
    p.add_argument('--sensor-port'); p.add_argument('--radar-data-port'); p.add_argument('--radar-cli-port'); p.add_argument('--radar-config')
    p.add_argument('--radar-baud',type=int,default=921600); p.add_argument('--config',default=str(ROOT/'config.json'))
    p.add_argument('--db',default=str(ROOT/'recordings.sqlite')); p.add_argument('--cloud-key'); p.add_argument('--ble',action='store_true')
    p.add_argument('--demo',action='store_true'); p.add_argument('--port',type=int,default=8000)
    p.add_argument('--host',default='127.0.0.1',help='0.0.0.0 = let phones/laptops on the same network open the dashboard')
    p.add_argument('--control-code',help='Six digits for local recording/calibration commands (ship mode reads it from --code-file)')
    p.add_argument('--ship',action='store_true',help='Ship mode: auto-detect radar + sensor board, configure radar, retry forever')
    p.add_argument('--code-file',default='~/.config/roadsense/control_code',help='Ship mode control-code file')
    a=p.parse_args()
    if a.ship:
        from ship import load_control_code
        a.control_code=a.control_code or load_control_code(a.code_file)
        if not (a.control_code and len(a.control_code)==6 and a.control_code.isdigit()):
            # Ship mode must never fail to boot over the code file: make a fresh one.
            import secrets, pathlib as _pl
            a.control_code=f'{secrets.randbelow(10**6):06d}'
            f=_pl.Path(a.code_file).expanduser()
            try:
                f.parent.mkdir(parents=True,exist_ok=True); f.write_text(a.control_code+'\n'); f.chmod(0o600)
            except OSError as e: print('Could not save new control code:',e,flush=True)
            print(f'Control code file missing or invalid. New control code: {a.control_code} (saved to {f})',flush=True)
        a.radar_config=a.radar_config or str(ROOT/'road_profile.cfg')
        if a.demo: p.error('--ship and --demo are separate modes')
    if not a.control_code: p.error('--control-code is required')
    if not a.demo and not a.cloud_key:
        a.cloud_key=os.environ.get("ROADMONITOR_FIREBASE_KEY")
    if len(a.control_code)!=6 or not a.control_code.isdigit(): p.error('--control-code must have six digits')
    if not a.demo and not a.ship and not (a.sensor_port or a.radar_data_port): p.error('Provide --sensor-port or --radar-data-port, or use --demo')
    if a.demo and a.cloud_key: p.error('Demo cloud upload disabled: keep synthetic data out of live project')
    if a.radar_config and not a.ship and not (a.radar_cli_port and a.radar_data_port): p.error('Radar config requires both CLI and data ports')
    if a.ship:
        from radar_model import load_model
        a.surface=cfg_matches(a.radar_config)
        if not a.surface: print('Ship mode: radar config differs from the training profile, surface matching disabled.')
    elif a.surface and not a.demo:
        from radar_model import load_model
        if not a.radar_data_port or not a.radar_config: p.error('--surface requires --radar-data-port, --radar-cli-port and --radar-config')
        if not cfg_matches(a.radar_config): p.error('Surface matching requires the bundled road_profile.cfg used for training')
    c=json.load(open(a.config))
    if c['cloud_snapshot_s']<=0 or c['persistence_samples']<1: p.error('Invalid recording / detection settings')
    if a.cloud_key:
        if not os.path.isfile(a.cloud_key): p.error('Firebase key file not found')
        import firebase_admin  # fail visibly at startup if optional dependency missing
    m=Monitor(c,Store(a.db),a.demo)
    if a.radar_config:
        from radar import cfg_spec
        m.radar_spec=cfg_spec(a.radar_config)
    def start(fn,*args): threading.Thread(target=fn,args=args,daemon=True).start()
    # Open data reader before sensorStart to avoid dropping initial frames.
    if a.ship:
        import ship
        m.ship={'enabled':True,'radar':'Starting','sensors':'Starting','ports':{},'surface':a.surface}
        start(ship.radar_supervisor,m,a.radar_config,a.surface,(a.radar_cli_port,a.radar_data_port),a.radar_baud)
        start(ship.sensor_supervisor,m,a.sensor_port)
    else:
        if a.radar_data_port:start(radar,m,a.radar_data_port,a.radar_baud,a.surface)
        if a.radar_config: configure(a.radar_cli_port,a.radar_config)
        if a.demo: start(demo,m)
        elif a.sensor_port: start(sensors,m,a.sensor_port)
    if a.cloud_key:start(cloud,m,a.cloud_key)
    print(f'Pi browser: http://localhost:{a.port}. Press Ctrl+C to stop. Recording starts only with Start recording.')
    if a.ble:
        start(http,m,a.port,a.control_code,a.host)
        asyncio.run(ble(m,a.control_code))
    else:http(m,a.port,a.control_code,a.host)
if __name__=='__main__':
    try: main()
    except KeyboardInterrupt: pass
