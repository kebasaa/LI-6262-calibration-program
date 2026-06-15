import serial, sys
from time import sleep
from PyQt5.QtCore import QThread, pyqtSignal

import logging
log = logging.getLogger('root')

class li6262Thread(QThread):
    def __init__(self,port):
        QThread.__init__(self)
		
        # Important variables
        self.port = port
        self.__rawdata = ""
        self.data = []
        self.field_map = {} # Maps standardized keys to column indices
		
        # Signal to shut down
        self.__stopping=False
		
        # Use Windows-specific prefix for COM ports to handle COM10+, 
        # but use raw device name for Linux/macOS
        if sys.platform == 'win32':
            self.port = "\\\\.\\" + self.port
            
        self.serialDevice = serial.Serial(self.port, 9600, timeout=2)
        
        # Request headers immediately upon connection (FCT 11)
        log.info("Requesting headers from LI-6262...")
        self.serialDevice.write('*11\r\n'.encode("utf8"))
	
    def run(self):
        while True:
            try: 
                self.__rawdata = self.serialDevice.readline()
                if not self.__rawdata:
                    if self.__stopping: break
                    continue
            except Exception as e:
                log.error("Serial read error: {}".format(e))
                break
                
            self.processData()
            
            if(self.__stopping):
                self.serialDevice.close()
                break
            else:
                sleep(1)
        log.debug("{} closing".format(self.port))

    # Calibration commands, LI-6262 manual, p. 4-11
    def zeroCO2(self):
        # Important: The same zero gas has to flow through both cells!
        self.serialDevice.write('*081,0,1,0\r\n'.encode("utf8"))

    def zeroH2O(self):
        # Important: The same zero gas has to flow through both cells!
        self.serialDevice.write('*082,0,1,0\r\n'.encode("utf8"))

    def spanCO2(self, CO2span):
        # The remote command sequence for the CO2 software zero and span is
        self.serialDevice.write(('*081,0,1,' + str(CO2span) + '\r\n').encode("utf8"))
		
    def spanH2O(self, H2Ospan, barometricP):
        dewpointTemp = H2Ospan
        if(barometricP == 0): barometricP = 101.3 # standard barometric pressure [kPa]
		
        # Manual p. 4-3: The water span needs the mole fraction
        H2OvaporP = 0.61083 * pow(10,((7.6448 * dewpointTemp)/(242.62 + dewpointTemp)))
        H2Ospan = 1000 * (H2OvaporP/barometricP)
		
        # The remote command sequence for the H2O software zero and span is
        self.serialDevice.write(('*082,0,1,' + str(H2Ospan) + '\r\n').encode("utf8"))

    def processData(self):
        try:
            line = self.__rawdata.decode("utf8").strip()
            if not line: return
            
            parts = line.split()
            
            # Check if this is a header row (contains non-numeric labels)
            # Standard labels from manual include C2, H2, Temp, P, Timer, etc.
            is_header = any(label in line for label in ["C2", "H2", "Temp", "P(kPa)", "Timer", "Aux"])
            
            if is_header:
                log.info("Detected header row: {}".format(line))
                new_map = {}
                for i, label in enumerate(parts):
                    # Standardize labels to common keys
                    key = None
                    if "C2" in label: key = "CO2"
                    elif "H2" in label: key = "H2O"
                    elif "Temp" in label: key = "Temp"
                    elif "P(kPa)" in label: key = "Pressure"
                    elif "Timer" in label: key = "Timer"
                    elif "Aux" in label: key = "Aux"
                    
                    if key:
                        new_map[key] = i
                
                if new_map:
                    self.field_map = new_map
                    log.debug("Updated field map: {}".format(self.field_map))
                return

            # Otherwise, parse as numeric data
            numeric_data = []
            for val in parts:
                try:
                    numeric_data.append(float(val))
                except ValueError:
                    numeric_data.append(float('nan'))
            
            self.data = numeric_data
            
        except Exception as e:
            log.warning("Failed to process data line: {} - Error: {}".format(self.__rawdata, e))

    def getValue(self, key):
        """Returns the value for a given standardized key (CO2, H2O, Temp, etc.)"""
        try:
            index = self.field_map.get(key)
            if index is not None and index < len(self.data):
                return self.data[index]
        except:
            pass
        return float('nan')

    def stop(self):
        log.info('Closing {} port'.format(self.port))
        self.serialDevice.close()
        self.__stopping=True	