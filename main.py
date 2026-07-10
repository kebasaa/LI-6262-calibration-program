#-------------------------------------------------------------------------------
# Name:        LI-COR control software
# Purpose:	   This software automatically calibrates the LI-6262
#
# Author:      Jonathan D. Müller
#
# Created:     29/09/2016
# Copyright:   (c) Jonathan D. Müller 2016
# Licence:     GPL
#-------------------------------------------------------------------------------

# System stuff
import serial, sys
import ctypes # Needed to tell Windows to use my icon
import datetime
import json # used to parse config.json
import signal # for signals between threads
import os
import math
from time import strftime # For logging

# Import Qt6
from PyQt6 import QtCore, QtGui, QtWidgets
from PyQt6.QtCore import *
from PyQt6.QtWidgets import *

# Import pyqtgraph for live plotting
import pyqtgraph as pg
import numpy as np

# Import the user interface
from Interface import *
import functions.listCOM
serial_ports = functions.listCOM.serial_ports
import functions.serialThread
serialThread = functions.serialThread.serialThread
import functions.li6262
li6262Thread = functions.li6262.li6262Thread

# Logging
import logging
import sys
log = logging.getLogger('root')
log.setLevel(logging.DEBUG)
stream = logging.StreamHandler(sys.stdout)
stream.setLevel(logging.DEBUG)
formatter = logging.Formatter('[%(asctime)s] %(levelname)8s %(module)15s: %(message)s')
stream.setFormatter(formatter)
log.addHandler(stream)

class Main(QMainWindow, Ui_Dialog):
    def __init__(self, parent=None):
        QMainWindow.__init__(self)
        self.ui = Ui_Dialog()
        log.info("Starting LI-6262 program")
        
        # Initialize variables
        self.data = [strftime("%Y-%m-%d %H:%M:%S"), float('nan'), float('nan'), float('nan'), float('nan')]
        self.li6262_running = False
        self.logging_active = False
        self.log_file_path = ""
        
        # Graphing buffers (last 300 seconds)
        self.buffer_size = 300
        self.time_buffer = np.arange(-self.buffer_size, 0)
        self.co2_buffer = np.full(self.buffer_size, np.nan)
        self.h2o_buffer = np.full(self.buffer_size, np.nan)
        
        self.initUI()
        self.initThreads()

    def initThreads(self):
        # Update every second
        self.timer = QtCore.QTimer()
        self.timer.timeout.connect(self.timed_tasks)
        self.timer.start(1000)

    def initUI(self):
        # Create a central widget and layout to hold the Tab Widget
        self.central_widget = QWidget()
        self.setCentralWidget(self.central_widget)
        self.main_layout = QVBoxLayout(self.central_widget)
        
        self.tabs = QTabWidget()
        self.main_layout.addWidget(self.tabs)
        
        # --- TAB 1: OPERATION ---
        self.op_tab = QWidget()
        self.op_layout = QVBoxLayout(self.op_tab)
        self.tabs.addTab(self.op_tab, "Operation")
        
        # Container for original fixed-geometry UI
        self.ui_container = QWidget()
        self.ui_container.setFixedSize(500, 250)
        self.ui.setupUi(self.ui_container)
        self.op_layout.addWidget(self.ui_container)
        
        # --- Logging Controls ---
        self.log_group = QGroupBox("Logging Control")
        log_layout = QHBoxLayout()
        self.log_path_display = QLineEdit()
        self.log_path_display.setReadOnly(True)
        self.btn_browse = QPushButton("Browse...")
        self.btn_browse.clicked.connect(self.select_log_file)
        self.btn_log_toggle = QPushButton("Start Logging")
        self.btn_log_toggle.clicked.connect(self.toggle_logging)
        self.btn_log_toggle.setCheckable(True)
        log_layout.addWidget(QLabel("File:"))
        log_layout.addWidget(self.log_path_display)
        log_layout.addWidget(self.btn_browse)
        log_layout.addWidget(self.btn_log_toggle)
        self.log_group.setLayout(log_layout)
        self.op_layout.addWidget(self.log_group)
        
        # --- Live Graph ---
        self.graph_widget = pg.PlotWidget(title="Live Data (Last 5 min)")
        self.graph_widget.setBackground('w')
        self.graph_widget.showGrid(x=True, y=True)
        self.graph_widget.setLabel('left', "CO2 (umol/mol)", color='red')
        self.co2_plot = self.graph_widget.plot(self.time_buffer, self.co2_buffer, pen=pg.mkPen('r', width=2))
        
        self.p2 = pg.ViewBox()
        self.graph_widget.showAxis('right')
        self.graph_widget.scene().addItem(self.p2)
        self.graph_widget.getAxis('right').linkToView(self.p2)
        self.p2.setXLink(self.graph_widget.vb)
        self.graph_widget.getAxis('right').setLabel("H2O (mmol/mol)", color='blue')
        self.h2o_plot = pg.PlotDataItem(self.time_buffer, self.h2o_buffer, pen=pg.mkPen('b', width=2))
        self.p2.addItem(self.h2o_plot)
        
        def updateViews():
            self.p2.setGeometry(self.graph_widget.vb.sceneBoundingRect())
            self.p2.linkedViewChanged(self.graph_widget.vb, self.p2.XAxis)
        self.graph_widget.vb.sigResized.connect(updateViews)
        self.op_layout.addWidget(self.graph_widget)

        # --- TAB 2: CALIBRATION LOG ---
        self.cal_tab = QWidget()
        self.cal_layout = QVBoxLayout(self.cal_tab)
        self.tabs.addTab(self.cal_tab, "Calibration Log")
        
        self.cal_history_table = QTableWidget()
        self.cal_history_table.setColumnCount(6)
        self.cal_history_table.setHorizontalHeaderLabels(["Timestamp", "Type", "Target", "Pre-Value", "Post-Value", "Drift"])
        self.cal_history_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.cal_layout.addWidget(self.cal_history_table)
        
        # --- TAB 3: DEVICE SETTINGS ---
        self.settings_tab = QWidget()
        self.set_layout = QFormLayout(self.settings_tab)
        self.tabs.addTab(self.settings_tab, "Device Settings")
        
        self.set_interval = QDoubleSpinBox()
        self.set_interval.setRange(0.1, 3600)
        self.set_interval.setValue(1.0)
        self.set_layout.addRow("Print Interval (*14) (s):", self.set_interval)
        
        self.set_averaging = QSpinBox()
        self.set_averaging.setRange(0, 30)
        self.set_layout.addRow("Signal Averaging (*74) (s):", self.set_averaging)
        
        self.set_header_int = QSpinBox()
        self.set_header_int.setRange(1, 999)
        self.set_header_int.setValue(20)
        self.set_layout.addRow("Auto Header Every N lines (*15):", self.set_header_int)
        
        self.btn_apply_settings = QPushButton("Apply to Device")
        self.btn_apply_settings.clicked.connect(self.apply_device_settings)
        self.set_layout.addRow(self.btn_apply_settings)

        self.resize(800, 850)
        
        # Initialize Settings and Connections
        self.addCOM()
        self.get_config()
        self.ui.connectLI6262.clicked.connect(self.connectLI6262)
        
        # Overwrite default calibrate button behavior with the logging wrapper
        self.ui.CO2Zero.clicked.connect(lambda: self.perform_calibration("CO2 Zero", 0, self.li6262.zeroCO2))
        self.ui.H2OZero.clicked.connect(lambda: self.perform_calibration("H2O Zero", 0, self.li6262.zeroH2O))
        self.ui.CO2Span.clicked.connect(lambda: self.perform_calibration(
            "CO2 Span", 
            float(self.ui.CO2SpanVal.text()), 
            lambda: self.li6262.spanCO2(int(self.ui.CO2SpanVal.text()))
        ))
        self.ui.H2OSpan.clicked.connect(lambda: self.perform_calibration(
            "H2O Span", 
            float(self.ui.H2OSpanVal.text()), 
            lambda: self.li6262.spanH2O(int(self.ui.H2OSpanVal.text()), 101.3)
        ))

    def perform_calibration(self, type_name, target_val, cal_func):
        if not self.li6262_running:
            QMessageBox.warning(self, "Not Connected", "Please connect to LI-6262 first.")
            return
            
        # 1. Capture Pre-Value (Current Reading)
        pre_val = self.data[1] if "CO2" in type_name else self.data[2]
        timestamp = self.data[0]
        
        # 2. Execute Calibration Command
        log.info("Performing {}: Pre-Value={}, Target={}".format(type_name, pre_val, target_val))
        cal_func()
        
        # 3. Capture Post-Value (Wait 2 seconds for stabilization)
        def capture_post():
            post_val = self.data[1] if "CO2" in type_name else self.data[2]
            drift = pre_val - target_val
            
            # Log to UI Table
            row = self.cal_history_table.rowCount()
            self.cal_history_table.insertRow(row)
            self.cal_history_table.setItem(row, 0, QTableWidgetItem(timestamp))
            self.cal_history_table.setItem(row, 1, QTableWidgetItem(type_name))
            self.cal_history_table.setItem(row, 2, QTableWidgetItem("{:.3f}".format(target_val)))
            self.cal_history_table.setItem(row, 3, QTableWidgetItem("{:.3f}".format(pre_val)))
            self.cal_history_table.setItem(row, 4, QTableWidgetItem("{:.3f}".format(post_val)))
            self.cal_history_table.setItem(row, 5, QTableWidgetItem("{:.3f}".format(drift)))
            
            # Log to persistent file
            self.write_cal_log(timestamp, type_name, target_val, pre_val, post_val, drift)

        QtCore.QTimer.singleShot(2000, capture_post)

    def write_cal_log(self, ts, ttype, target, pre, post, drift):
        log_file = "calibration_history.csv"
        exists = os.path.exists(log_file)
        try:
            with open(log_file, 'a') as f:
                if not exists:
                    f.write("Timestamp,Type,Target,Pre_Value,Post_Value,Drift\n")
                f.write("{},{},{},{},{},{}\n".format(ts, ttype, target, pre, post, drift))
        except Exception as e:
            log.error("Failed to write cal log: {}".format(e))

    def apply_device_settings(self):
        if not self.li6262_running:
            QMessageBox.warning(self, "Not Connected", "Please connect to LI-6262 first.")
            return
            
        try:
            # Send sequential remote commands to the instrument
            avg = self.set_averaging.value()
            self.li6262.serialDevice.write('*74{}\r\n'.format(avg).encode("utf8"))
            
            interval = self.set_interval.value()
            self.li6262.serialDevice.write('*14{}\r\n'.format(interval).encode("utf8"))
            
            h_int = self.set_header_int.value()
            self.li6262.serialDevice.write('*15{}\r\n'.format(h_int).encode("utf8"))
            
            self.li6262.serialDevice.write('*11\r\n'.encode("utf8"))
            
            QMessageBox.information(self, "Settings Applied", "Configuration commands sent to LI-6262.")
        except Exception as e:
            log.error("Failed to apply settings: {}".format(e))
            QMessageBox.critical(self, "Error", "Failed to send commands: {}".format(e))

    def get_config(self):
        try:
            if os.path.exists('settings.json'):
                with open('settings.json', 'r') as config_file:
                    self.config = json.load(config_file)
            else:
                self.config = {"co2_span": 400, "h2o_span": 17, "last_log_file": ""}
        except Exception as e:
            log.error("Failed to load config: {}".format(e))
            self.config = {"co2_span": 400, "h2o_span": 17, "last_log_file": ""}
            
        self.log_file_path = self.config.get("last_log_file", "")
        self.log_path_display.setText(self.log_file_path)
        self.ui.CO2SpanVal.setText(str(self.config.get("co2_span", 400)))
        self.ui.H2OSpanVal.setText(str(self.config.get("h2o_span", 17)))

    def set_config(self):
        self.config["co2_span"] = int(self.ui.CO2SpanVal.text())
        self.config["h2o_span"] = int(self.ui.H2OSpanVal.text())
        self.config["last_log_file"] = self.log_file_path
        with open('settings.json', 'w') as cfile:
            cfile.write(json.dumps(self.config))

    def select_log_file(self):
        filename, _ = QFileDialog.getSaveFileName(self, "Select Log File", self.log_file_path, "CSV Files (*.csv);;All Files (*)")
        if filename:
            self.log_file_path = filename
            self.log_path_display.setText(filename)
            self.config["last_log_file"] = filename
            self.set_config()

    def toggle_logging(self):
        if self.btn_log_toggle.isChecked():
            if not self.log_file_path:
                QMessageBox.warning(self, "No File", "Please select a log file first.")
                self.btn_log_toggle.setChecked(False)
                return
            log.info("Started logging to: {}".format(self.log_file_path))
            self.logging_active = True
            self.btn_log_toggle.setText("Stop Logging")
            self.btn_log_toggle.setStyleSheet("background-color: red; color: white;")
            if not os.path.exists(self.log_file_path) or os.path.getsize(self.log_file_path) == 0:
                with open(self.log_file_path, 'w') as f:
                    f.write("Timestamp,CO2_umol_mol,H2O_mmol_mol,Pressure_kPa,Temp_C\n")
        else:
            log.info("Stopped logging.")
            self.logging_active = False
            self.btn_log_toggle.setText("Start Logging")
            self.btn_log_toggle.setStyleSheet("")

    def timed_tasks(self):
        self.collect_data()
        self.update_label()
        self.update_graph()
        self.write_to_log()

    def update_graph(self):
        self.co2_buffer[:-1] = self.co2_buffer[1:]
        self.h2o_buffer[:-1] = self.h2o_buffer[1:]
        self.co2_buffer[-1] = self.data[1]
        self.h2o_buffer[-1] = self.data[2]
        self.co2_plot.setData(self.time_buffer, self.co2_buffer)
        self.h2o_plot.setData(self.time_buffer, self.h2o_buffer)
        valid_h2o = self.h2o_buffer[~np.isnan(self.h2o_buffer)]
        if len(valid_h2o) > 0:
            ymin, ymax = np.min(valid_h2o), np.max(valid_h2o)
            padding = (ymax - ymin) * 0.1 if ymax != ymin else 1.0
            self.p2.setYRange(ymin - padding, ymax + padding)

    def write_to_log(self):
        if self.logging_active and self.li6262_running:
            try:
                with open(self.log_file_path, 'a') as f:
                    csv_line = "{},{},{},{},{}\n".format(self.data[0], self.data[1], self.data[2], self.data[3], self.data[4])
                    f.write(csv_line)
            except Exception as e:
                log.error("Logging error: {}".format(e))
                self.toggle_logging()
                QMessageBox.critical(self, "Logging Error", "Failed to write to log file: {}".format(e))

    def collect_data(self):
        self.data[0] = strftime("%Y-%m-%d %H:%M:%S")
        if not self.li6262_running:
            for i in range(1, 5): self.data[i] = float('nan')
            return
        try:
            self.data[1] = self.li6262.getValue("CO2")
            self.data[2] = self.li6262.getValue("H2O")
            self.data[3] = self.li6262.getValue("Pressure")
            self.data[4] = self.li6262.getValue("Temp")
        except:
            for i in range(1, 5): self.data[i] = float('nan')

    def isNaN(self, num):
        return math.isnan(num)
        
    def update_label(self):
        try:
            co2_val = self.data[1]
            h2o_val = self.data[2]
            if self.isNaN(co2_val): self.ui.co2.setText("---")
            else: self.ui.co2.setText("{:.3f}".format(co2_val))
            if self.isNaN(h2o_val): self.ui.h2o.setText("---")
            else: self.ui.h2o.setText("{:.3f}".format(h2o_val))
        except:
            self.ui.co2.setText("")
            self.ui.h2o.setText("")
		
    def connectLI6262(self):
        if(self.li6262_running == True):
            log.info("Disconnecting LI-6262")
            self.li6262.stop()
            del self.li6262
            self.ui.connectLI6262.setText("Connect")
            self.li6262_running = False
        else:
            log.info("Connecting LI-6262")
            try:
                port = self.COM["device"][self.ui.COM_LI6262.currentIndex()]
                self.li6262 = li6262Thread(port)
                self.li6262.start()
                self.ui.connectLI6262.setText("Disconnect")
                self.li6262_running = True
            except Exception as e:
                log.error("Failed to connect: {}".format(e))
                QMessageBox.critical(self, "Connection Error", "Failed to open port: {}".format(e))
		
    def addCOM(self):
        self.COM = serial_ports()
        self.ui.COM_LI6262.clear()
        for i in range(len(self.COM["device"])):
            self.ui.COM_LI6262.addItem(str(self.COM["device"][i] + " - " + self.COM["name"][i]))
			
    def closeEvent(self, event):
        self.closeThreads()
        event.accept()
		
    def closeThreads(self):
        log.info("Shutting down application")
        if self.li6262_running:
            try: self.li6262.stop()
            except: pass
        self.set_config()
        log.info("Shutdown completed")
		
if __name__ == "__main__":
    # This tells Windows to use my icon
    if sys.platform == 'win32':
        import ctypes
        try:
            myappid = 'mycompany.myproduct.subproduct.version' # arbitrary string
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(myappid)
        except:
            pass

    app = QApplication(sys.argv)
    myapp = Main()
    myapp.show()
    sys.exit(app.exec_())
