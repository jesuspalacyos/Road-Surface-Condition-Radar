"""TI xWR68xx mmWave SDK 3.x out-of-box UART only; not tracking/compressed TLVs."""
import struct, math
MAGIC=b'\x02\x01\x04\x03\x06\x05\x08\x07'
class Parser:
    def __init__(self): self.buffer=bytearray(); self.rejected=0
    def feed(self,data):
        self.buffer.extend(data); frames=[]
        while True:
            i=self.buffer.find(MAGIC)
            if i<0:
                self.buffer=self.buffer[-7:]; break
            if i: del self.buffer[:i]
            if len(self.buffer)<40: break
            version,total,platform,frame,ticks,objects,ntlv,sub=struct.unpack_from('<8I',self.buffer,8)
            if total<40 or total>1048576 or ntlv>128 or objects>65536:
                del self.buffer[:8]; self.rejected+=1; continue
            if len(self.buffer)<total: break
            packet=bytes(self.buffer[:total]); del self.buffer[:total]
            try:
                pts=[]; power=None; profile=None; off=40; seen=False
                for _ in range(ntlv):
                    if off+8>total: raise ValueError('short TLV header')
                    typ,n=struct.unpack_from('<II',packet,off); off+=8
                    # SDK 3 OOB TLV length excludes its 8-byte header.
                    if off+n>total: raise ValueError('short TLV body')
                    body=packet[off:off+n]; off+=n
                    if typ==1:
                        if n!=objects*16: raise ValueError('not SDK3 float Cartesian points')
                        pts=list(struct.iter_unpack('<ffff',body)); seen=True
                        if not all(all(math.isfinite(v) for v in p) for p in pts): raise ValueError('nonfinite point')
                    if typ==2 and n and n%2==0:
                        vals=struct.unpack('<'+'H'*(n//2),body); power=sum(vals)/len(vals); profile=vals
                if objects and not seen: raise ValueError('point TLV missing; verify guiMonitor / firmware')
                frames.append({'frame':frame,'points':pts,'range_power_mean':power,'profile':profile,'rejected':self.rejected})
            except (ValueError,struct.error): self.rejected+=1
        return frames

def configure(port,path,tolerant=()):
    # tolerant: commands whose error replies are ignored (e.g. sensorStop when already stopped).
    import serial, time
    with serial.Serial(port,115200,timeout=.2) as cli:
        time.sleep(.3); cli.reset_input_buffer()
        for line in open(path):
            line=line.strip()
            if not line or line.startswith(('%','#')): continue
            cli.write((line+'\n').encode()); answer=b''; end=time.monotonic()+4
            while time.monotonic()<end:
                answer+=cli.read(cli.in_waiting or 1)
                if b'Done' in answer or b'Error' in answer or b'not recognized' in answer: break
            if line.split()[0] in tolerant: continue
            if b'Done' not in answer or b'Error' in answer:
                raise RuntimeError('Radar rejected/timed out: '+line+' | '+answer.decode(errors='replace')[-200:])


C=299792458.0
def cfg_spec(path):
    """Derive the radar's key parameters from an SDK 3.x .cfg (for the dashboard spec panel)."""
    import pathlib
    cmd={}
    for line in pathlib.Path(path).read_text(errors='ignore').splitlines():
        t=line.split()
        if t and not t[0].startswith('%'): cmd.setdefault(t[0],[]).append(t[1:])
    try:
        rx,tx=int(cmd['channelCfg'][0][0]),int(cmd['channelCfg'][0][1])
        p=[float(v) for v in cmd['profileCfg'][0]]
        f0,idle,ramp,slope,n,fs=p[1],p[2],p[4],p[7],int(p[9]),p[10]*1e3   # GHz, us, us, MHz/us, samples, sps
        fr=[float(v) for v in cmd['frameCfg'][0]]
        nrx,ntx=bin(rx).count('1'),bin(tx).count('1')
        chirps=int(fr[1]-fr[0]+1)*int(fr[2])
        bw=slope*1e12*n/fs                      # Hz actually swept while sampling
        nfft=1<<(n-1).bit_length()
        res=C*fs/(2*slope*1e12*nfft)            # m per range bin
        tc=(idle+ramp)*1e-6*max(1,int(fr[1]-fr[0]+1))
        lam=C/(f0*1e9)
        period=fr[4]
        return {'start_ghz':f0,'slope_mhz_us':slope,'bandwidth_mhz':round(bw/1e6,1),'adc_samples':n,'sample_rate_msps':round(fs/1e6,3),
                'range_res_m':round(res,4),'range_bins':nfft,'max_range_m':round(res*nfft,1),'tx':ntx,'rx':nrx,'virtual':ntx*nrx,
                'chirps_per_frame':chirps,'frame_ms':period,'fps':round(1000/period,1) if period else None,
                'max_velocity_ms':round(lam/(4*tc),2),'vel_res_ms':round(lam/(2*chirps*tc),3),'wavelength_mm':round(lam*1e3,2)}
    except (KeyError,IndexError,ValueError,ZeroDivisionError):
        return None
