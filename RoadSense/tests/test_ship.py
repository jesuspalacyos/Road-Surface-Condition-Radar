import pathlib, sys, unittest
from types import SimpleNamespace as P
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from ship import find_radar, find_esp32

class ShipDetect(unittest.TestCase):
    def test_cp2105_linux(self):
        ports=[P(device='/dev/ttyUSB1',vid=0x10C4,pid=0xEA70,location='1-1.2:1.1',description='CP2105 Dual USB to UART Bridge Controller - Standard Com Port'),
               P(device='/dev/ttyUSB0',vid=0x10C4,pid=0xEA70,location='1-1.2:1.0',description='CP2105 Dual USB to UART Bridge Controller - Enhanced Com Port'),
               P(device='/dev/ttyACM0',vid=0x303A,pid=0x1001,location='1-1.3:1.0',description='USB JTAG/serial debug unit')]
        self.assertEqual(find_radar(ports),('/dev/ttyUSB0','/dev/ttyUSB1'))
        self.assertEqual(find_esp32(ports),'/dev/ttyACM0')
    def test_xds110_by_interface(self):
        ports=[P(device='/dev/ttyACM2',vid=0x0451,pid=0xBEF3,location='1-1.4:1.3',description='XDS110'),
               P(device='/dev/ttyACM1',vid=0x0451,pid=0xBEF3,location='1-1.4:1.0',description='XDS110')]
        self.assertEqual(find_radar(ports),('/dev/ttyACM1','/dev/ttyACM2'))
    def test_windows_names(self):
        ports=[P(device='COM3',vid=0x10C4,pid=0xEA70,location=None,description='Silicon Labs Dual CP2105 USB to UART Bridge: Standard COM Port (COM3)'),
               P(device='COM4',vid=0x10C4,pid=0xEA70,location=None,description='Silicon Labs Dual CP2105 USB to UART Bridge: Enhanced COM Port (COM4)')]
        self.assertEqual(find_radar(ports),('COM4','COM3'))  # matches the team's COM4 CLI / COM3 data
    def test_nothing(self):
        self.assertEqual(find_radar([]),(None,None)); self.assertIsNone(find_esp32([]))
if __name__=='__main__': unittest.main()
