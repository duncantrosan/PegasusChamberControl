# VSerialPort.py
#
# Version 0.2.9 12/27/2019
# - EOL conversion to Windows style using Notepad++
#
# Version 0.2.8 10/31/2019
# - replaced deprecated function clock() with perf_counter() in VSerialPort.py
#
# Version 0.2.7 9/6/2019
# - added detection for 250W vs 500W
#
# Version 0.2.6 5/10/2019
# - changed baudrate to 921600

import sys
import serial
import serial.tools.list_ports
from serial import SerialException
import re
from time import perf_counter, sleep
from enum import Enum

class PortStatus(Enum):
    READY = 0
    CLOSED = 1  # could be another app using device
    ERROR = 2   # not communicating; could be USB not plugged in or wrong Baud

class PAModel(Enum):
    UNKNOWN = 0
    D1_250W = 1
    D2_500W = 2

def generateSerialPortList():
    portList = []
    for comport in serial.tools.list_ports.grep("0403:6001"):
        portList.append(comport.device)
    return portList

class VSerialPort( serial.Serial ):
    def __init__( self, port ):
        super().__init__()
        self.port = port
        self.baudrate = 921600
        self.timeout=0.1
        self.write_timeout=0.5
        self.status = PortStatus.CLOSED
        self.model = PAModel.UNKNOWN

        try:
            self.open()
        except SerialException:
            return # client should use status to detect failure

        success = self.isOpen()

        # verify baud is 921600 on device
        if success:
            # try communicating at 921600
            if (self.send_and_confirm(b'\r', b'\r->') or
                self.send_and_confirm(b'\r', b'\r->')):
                success = True  # device verified at 921600
            else:
                self.baudrate = 115200
                self.timeout = 0.1
                self.write_timeout = 1.0
                self.write( b'\r')
                self.read(3000)
                self.write(b'BAUD 921600\r')
                self.read(300)
                sleep(0.5) # allow device time to change baud rate
                self.baudrate = 921600
                self.timeout = 0.1
                self.write_timeout = 1.0
                self.read(100)
                success = self.send_and_confirm(b'BAUD\r', b'BAUD 921600')

            if not success:
                self.baudrate = 9600
                self.timeout = 2.0
                self.write_timeout = 2.0
                self.write( b'\r')
                self.read(3000)
                self.write( b'BAUD 921600\r')
                sleep(0.5) # allow device time to change baud rate
                self.baudrate = 921600
                self.timeout = 0.1
                self.write_timeout = 0.5
                self.read(100)
                # self.reset_input_buffer()
                success = self.send_and_confirm(b'BAUD\r', b'BAUD 921600')

        if (success):
            self.status = PortStatus.READY
            self.write(b'ID\r')
            buf = self.read(100)
            if (buf[4:5] == b'A'): # b'Applied'
                self.model = PAModel.D1_250W
            elif (buf[4:5] == b'P'): # b'Prescient'
                self.model = PAModel.D2_500W
            
            self.write(b'NAM\r')
            buf = self.read(100)
            s=b'(?<=NAME )(\d+)([- ]res)?(\d+)?(?=;)'
            p = re.compile(s)
            m = p.search(buf)
            self.serial = '(' + self.port + ')'
            self.resonator = 0
            if m:
                if m.group(1):
                    self.serial = m.group(1).decode()
                if m.group(3):
                    self.resonator = int(m.group(3))
        else:
            self.status = PortStatus.ERROR

        return
        # ----- End of Constructor -----
        
    def send_and_confirm( self, cmd, confirmation, timeout=1.0, polling_period=0.1 ):
        confirmed = False
        p = re.compile(confirmation) # confirmation is the regex pattern to search for
        if self.in_waiting > 0:
            self.read(100)
        self.write(cmd)
        start_time = perf_counter()
        while not confirmed and perf_counter() - start_time < timeout:
            r = self.read(100)
            if p.search(r) is not None:
                confirmed = True
            else:
                sleep(polling_period)
        return confirmed
