import json, pathlib, sys, tempfile, time, unittest
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from condition import Fusion
from core import Monitor, Store, normalize
ROOT = pathlib.Path(__file__).resolve().parents[1]
CFG = json.loads((ROOT/'config.json').read_text())


def sample(**kw):
    d = dict(schema='road-v1', tof_mm=580, ax=0, ay=0, az=1, gps_fix=True, lat=32.9, lon=-96.7,
             speed_kmh=5, satellites=8, temp_c=10.0, humidity_pct=60)
    d.update(kw); return d


class FusionTests(unittest.TestCase):
    def test_radar_decides_presence_temp_decides_ice(self):
        f = Fusion(CFG)
        self.assertEqual(f.evaluate('dry', -5)['state'], 'dry')
        self.assertEqual(Fusion(CFG).evaluate('ice', 15)['state'], 'water')       # warm -> water even if radar says ice
        self.assertEqual(Fusion(CFG).evaluate('water/wet', 0.5)['state'], 'ice')  # cold -> ice even if radar says wet
        self.assertEqual(Fusion(CFG).evaluate('water/wet', 2.5)['state'], 'ice_possible')
        self.assertEqual(Fusion(CFG).evaluate('ice', None)['state'], 'water_or_ice')
        self.assertEqual(Fusion(CFG).evaluate('unknown', 0)['state'], 'unknown')
        self.assertEqual(Fusion(CFG).evaluate(None, 0)['state'], 'not_assessed')

    def test_hysteresis(self):
        f = Fusion(CFG)
        self.assertEqual(f.evaluate('water/wet', 1.0)['state'], 'ice')
        self.assertEqual(f.evaluate('water/wet', 1.8)['state'], 'ice')          # still below clear point
        self.assertEqual(f.evaluate('water/wet', 2.0)['state'], 'ice_possible')  # cleared freezing, still cold
        self.assertEqual(f.evaluate('water/wet', 4.0)['state'], 'ice_possible')
        self.assertEqual(f.evaluate('water/wet', 5.0)['state'], 'water')

    def test_bad_thresholds_rejected(self):
        with self.assertRaises(ValueError): Fusion(dict(CFG, ice_air_max_c=4, ice_air_clear_c=3))

    def test_normalize_temperature(self):
        d = normalize(sample(temp_c=200, humidity_pct=-3, temp_sensor='DHT22'))
        self.assertIsNone(d['temp_c']); self.assertIsNone(d['humidity_pct']); self.assertEqual(d['temp_sensor'], 'DHT22')
        self.assertEqual(normalize(sample(temp_c=-12.5))['temp_c'], -12.5)


class MonitorConditionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.store = Store(self.tmp.name+'/db'); self.m = Monitor(dict(CFG), self.store)
    def tearDown(self): self.store.db.close(); self.tmp.cleanup()

    def surface(self, label):
        self.m.set_surface({'label': label, 'distances': [1, 1, 1], 'margin': .5, 'time': time.time()})

    def test_ice_event_with_gps_pin_after_persistence(self):
        self.m.ingest(sample(temp_c=0.0))
        self.surface('water/wet'); self.surface('water/wet'); self.assertFalse(self.m.events)
        self.surface('water/wet')
        e = self.m.events[0]
        self.assertEqual(e['label'], 'Possible ice'); self.assertEqual(e['lat'], 32.9); self.assertFalse(e['verified'])
        self.assertEqual(self.m.snapshot()['condition']['state'], 'ice')
        for _ in range(5): self.surface('water/wet')
        self.assertEqual(len(self.m.events), 1)  # cooldown, no spam

    def test_warm_water_and_recording(self):
        self.m.command('start'); self.m.ingest(sample(temp_c=12))
        for _ in range(3): self.surface('ice')
        self.assertEqual(self.m.events[0]['label'], 'Water on road')
        kinds = [r[3] for r in self.store.pending(100)]
        self.assertIn('surface', kinds); self.assertIn('event', kinds)

    def test_stale_radar_is_not_assessed(self):
        self.m.ingest(sample(temp_c=0)); self.surface('ice'); self.m.surface['time'] -= 10
        self.assertEqual(self.m.snapshot()['condition']['state'], 'not_assessed')
        self.assertTrue(self.m.snapshot()['condition']['cold_air'])


if __name__ == '__main__': unittest.main()
