# -*- coding: utf-8 -*-
"""
Created on Wed Mar 18 09:46:07 2026

@author: dptro
"""

import serial
import time


class AlicatMFC:
    def __init__(self, port, address="A", baudrate=19200, timeout=1):
        self.address = address
        self.ser = serial.Serial(port, baudrate=baudrate, timeout=timeout)

    def send_command(self, command):
        full_cmd = f"{self.address} {command}\r".encode()
        self.ser.write(full_cmd)
        time.sleep(0.1)
        response = self.ser.readline().decode().strip()
        return response

    def read(self):
        """Read current MFC values"""
        self.ser.write(f"{self.address}\r".encode())
        time.sleep(0.1)
        return self.ser.readline().decode().strip()

    def set_flow(self, flow_rate):
        """Set flow rate in SLPM"""
        return self.send_command(f"S{flow_rate}")

    def set_gas(self, gas):
        """Set gas type (e.g., Air, N2, O2)"""
        return self.send_command(f"G{gas}")

    def tare(self):
        """Zero the flow"""
        return self.send_command("T")

    def valve_open(self):
        return self.send_command("O")

    def valve_close(self):
        return self.send_command("C")

    def valve_hold(self):
        return self.send_command("H")

    def close(self):
        self.ser.close()