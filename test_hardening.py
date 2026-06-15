import unittest
import math
import sys
import os

# Add current directory to path so we can import functions
sys.path.append(os.getcwd())

from functions.li6262 import li6262Thread

class MockSerial:
    def write(self, data):
        pass
    def close(self):
        pass

class TestHardening(unittest.TestCase):
    def setUp(self):
        # Patch serial.Serial to avoid actually opening a port
        import serial
        self.original_serial = serial.Serial
        serial.Serial = lambda *args, **kwargs: MockSerial()
        
        self.thread = li6262Thread("COM1")
        
    def tearDown(self):
        import serial
        serial.Serial = self.original_serial

    def test_header_parsing(self):
        # Simulate header row from manual
        self.thread._li6262Thread__rawdata = b"C2 um/m\tH2 mm/m\tTemp C\tP(kPa)\r\n"
        self.thread.processData()
        
        self.assertEqual(self.thread.field_map.get("CO2"), 0)
        self.assertEqual(self.thread.field_map.get("H2O"), 1)
        self.assertEqual(self.thread.field_map.get("Temp"), 2)
        self.assertEqual(self.thread.field_map.get("Pressure"), 3)

    def test_data_parsing_with_map(self):
        # Set up map first
        self.thread.field_map = {"CO2": 0, "H2O": 1, "Temp": 2}
        
        # Simulate data row
        self.thread._li6262Thread__rawdata = b"350.5\t12.3\t25.1\r\n"
        self.thread.processData()
        
        self.assertEqual(self.thread.getValue("CO2"), 350.5)
        self.assertEqual(self.thread.getValue("H2O"), 12.3)
        self.assertEqual(self.thread.getValue("Temp"), 25.1)

    def test_dynamic_remapping(self):
        # Header order 1
        self.thread._li6262Thread__rawdata = b"Temp C\tC2 um/m\r\n"
        self.thread.processData()
        self.thread._li6262Thread__rawdata = b"25.1\t350.5\r\n"
        self.thread.processData()
        
        self.assertEqual(self.thread.getValue("CO2"), 350.5)
        self.assertEqual(self.thread.getValue("Temp"), 25.1)
        
        # Header order changes (user changes settings)
        self.thread._li6262Thread__rawdata = b"C2 um/m\tTemp C\r\n"
        self.thread.processData()
        self.thread._li6262Thread__rawdata = b"360.2\t26.4\r\n"
        self.thread.processData()
        
        self.assertEqual(self.thread.getValue("CO2"), 360.2)
        self.assertEqual(self.thread.getValue("Temp"), 26.4)

    def test_robustness_to_garbage(self):
        self.thread.field_map = {"CO2": 0}
        
        # Malformed data line
        self.thread._li6262Thread__rawdata = b"350.5\tINVALID\t12.3\r\n"
        self.thread.processData()
        
        self.assertEqual(self.thread.getValue("CO2"), 350.5)
        self.assertTrue(math.isnan(self.thread.data[1]))
        
        # Empty line
        self.thread._li6262Thread__rawdata = b"\r\n"
        self.thread.processData() # Should not crash

if __name__ == '__main__':
    unittest.main()
