# -*- coding: utf-8 -*-
"""
Created on Wed Mar 18 09:50:52 2026

@author: dptro
"""

import serial
import serial.tools.list_ports
import time
import csv
import json
import os
from datetime import datetime
import numpy as np
import re
import pandas as pd
import matplotlib.pyplot as plt
import pathlib
import requests
import itertools
import threading

# Optional instrument libraries: if one isn't installed on this computer, everything
# else still loads and only the functions that need it fail when called
try:
    from seabreeze.spectrometers import Spectrometer, list_devices   # Ocean Optics spectrometer
except ImportError:
    Spectrometer = list_devices = None
    print('seabreeze not installed: Ocean Optics functions unavailable')
try:
    import pyvisa   # oscilloscope
except ImportError:
    pyvisa = None
    print('pyvisa not installed: oscilloscope functions unavailable')

#%% Main directory: every script finds its files from here, wherever it is run from
MainFolder = pathlib.Path(__file__).resolve().parent
DataFolder = MainFolder / 'DataFrames'    # experiment output CSVs (not in git)
InputFolder = MainFolder / 'InputData'    # files the code reads, e.g. calibration curves (in git)

#%% MFC Control Functions
# Status flags an Alicat adds after the gas in its reply, e.g. VOV = volumetric flow over range
ALICAT_STATUS_FLAGS = {'ADC', 'EXH', 'HLD', 'LCK', 'MOV', 'OPL', 'OVR', 'POV', 'TMF', 'TOV', 'VOV'}

def GasFromReply(Reply):
    """The gas in an Alicat reply 'A P T Vol Flow Setpoint Gas [flags]': its last word that is not a status flag."""
    Words = Reply.split()
    while Words and Words[-1].upper() in ALICAT_STATUS_FLAGS:
        Words.pop()
    return Words[-1] if Words else ''

def FindMFCs(target_gas=None, baudrate=19200, timeout=0.5):
    """
    Scan all COM ports and detect Alicat MFCs.

    Parameters:
        target_gas (str, optional): e.g. "Air", "N2", "O2"
        baudrate (int): Serial baudrate (default 19200)
        timeout (float): Read timeout

    Returns:
        List of dicts:
        [
            {
                "port": "COM3",
                "address": "A",
                "gas": "Air",
                "raw": "A 14.7 25.0 0.0 1.0 1.0 Air"
            },
            ...
        ]
    """

    found_devices = []

    ports = serial.tools.list_ports.comports()
    print('Connecting to Alicat Mass Flow Controllers...')
    for port in ports:
        port_name = port.device

        try:
            ser = serial.Serial(port_name, baudrate=baudrate, timeout=timeout)
            time.sleep(0.2)

            # Try common Alicat addresses
            for addr in "ABCD":
                try:
                    ser.write(f"{addr}\r".encode())
                    time.sleep(0.2)
                    response = ser.readline().decode().strip()

                    # Basic validation: Alicat responses start with address
                    if response.startswith(addr):
                        parts = response.split()

                        # Typical format:
                        # A P T Vol Flow Setpoint Gas [status flags]
                        if len(parts) >= 7:
                            gas = GasFromReply(response)

                            if (target_gas is None) or (gas.lower() == target_gas.lower()):
                                found_devices.append({
                                    "port": port_name,
                                    "address": addr,
                                    "gas": gas,
                                    "raw": response
                                })
                                FoundPort = port.name

                except Exception:
                    continue

            ser.close()

        except Exception:
            continue
        NDevice = len(found_devices)
        print(f'Number of Found Alicat Devices Found On Com Port: {NDevice}')
    return found_devices, FoundPort
def ConnectToMFCs(port, baudrate = 19200, timeout = 0.5):
    ser = serial.Serial(port, baudrate=baudrate, timeout=timeout)
    return ser
def SetGasFlow(ser, address, FlowRate):
    """
    Set gas flow rate for an Alicat MFC.
    
    Parameters:
    ser       : an open pyserial Serial object
    address   : device address (string, e.g. 'A')
    FlowRate  : desired flow rate (float, in units configured on MFC)
    
    Returns:
    response from device (string)
    """
    try:
        # Format command: e.g. "A1.25\r"
        command = f"{address}S{FlowRate:.2f}\r"
        
        # Send command
        ser.write(command.encode('ascii'))
        # Read response (Alicat usually replies with a line)
        response = ser.readline().decode('ascii').strip()
        
        return response
    
    except Exception as e:
        print(f"Error setting flow rate: {e}")
        return None  
def ReadGasFlow(ser, address):
    """
    Read gas flow rate from an Alicat MFC.

    Parameters:
    ser     : open pyserial Serial object
    address : device address (string, e.g. 'A')

    Returns:
    float flow rate (if parsing succeeds) or raw response string
    """
    try:
        # Query command (standard Alicat ASCII query)
        command = f"{address}\r"
        
        # Send query
        ser.write(command.encode('ascii'))
        time.sleep(0.2)
        # Read response
        response = ser.readline().decode('ascii').strip()
        
        # Example response often looks like:
        # "A 1.234 0.000 0.000 SLPM ..." (format depends on configuration)
        parts = response.split()
        
        # Try to extract the first numeric value after address
        # (commonly the measured flow)
        if len(parts) > 2:
            try:
                value = float(parts[4])
                return value
            except ValueError:
                value = None
        
        # fallback: return raw response if parsing fails
        return response

    except Exception as e:
        print(f"Error reading flow rate: {e}")
        return None
def ClearGasFlow(ser, address):
    """
    Set gas flow rate for an Alicat MFC.
    
    Parameters:
    ser       : an open pyserial Serial object
    address   : device address (string, e.g. 'A')
    FlowRate  : desired flow rate (float, in units configured on MFC)
    
    Returns:
    response from device (string)
    """
    try:
        # Format command: e.g. "A1.25\r"
        command = f"{address}{0.0}\r"
        
        # Send command
        ser.write(command.encode('ascii'))
        
        # Read response (Alicat usually replies with a line)
        response = ser.readline().decode('ascii').strip()
        
        return response
    
    except Exception as e:
        print(f"Error setting flow rate: {e}")
        return None  
def ListGases(ser):
    """
    Query all possible Alicat addresses and return their flow readings.

    Parameters:
        ser : open pyserial Serial object

    Returns:
        dict: {address: flow_rate}
    """
    results = {}

    # Alicat addresses are usually A–Z
    for addr in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
        try:
            # Send query (just the address)
            command = f"{addr}\r"
            ser.write(command.encode('ascii'))

            response = ser.readline().decode('ascii').strip()

            if not response:
                continue

            # Check response starts with the address
            if response[0] != addr:
                continue

            parts = response.split()

            # Typical format: [A, flow, pressure, temp, gas]
            # Flow is usually index 1
            flow = float(parts[1])

            results[addr] = flow
            
        except Exception:
            continue
    print(results)
    return results


def TwoGasMix(ser,Gas1,Gas2,FlowRate,PercentGas1):
    # Find Flow rates of both Gases
    if not 0 <= PercentGas1 <= 100:
        raise ValueError("PercentGas1 must be between 0 and 100")
    PercentGas1 = PercentGas1/100
    Gas1FlowRate = PercentGas1*FlowRate
    Gas2FlowRate = (1- PercentGas1) * FlowRate
    command = f"{Gas1}S {Gas1FlowRate:.2f}\r"
    # Send command
    ser.write(command.encode('ascii'))
    time.sleep(0.05)
    # Change Gas 2
    command = f"{Gas2}S {Gas2FlowRate:.2f}\r"
    # Send command
    ser.write(command.encode('ascii'))
    
    
def ReadAllGasFlows(ser,Address):
    FlowRates = []
    for n in Address:
        command = f'{n}?\r'
        ser.write(command.encode('ascii'))
        response = ser.readline().decode('ascii').strip()
        parts = response.split()
        FlowRates.append = parts[4]
    return FlowRates
    
#%% General COM Port Functions 

def list_com_ports():
    """
    Lists all available COM ports with useful details.
    """
    ports = serial.tools.list_ports.comports()

    port_list = []

    for port in ports:
        info = {
            "device": port.device,        # e.g. COM3
            "name": port.name,
            "description": port.description,
            "hwid": port.hwid,
            "manufacturer": port.manufacturer,
            "serial_number": port.serial_number,
            "location": port.location,
            "product": port.product,
            "interface": port.interface,
        }

        port_list.append(info)

    return port_list

def PortAvailable(port_name):
    """Check if a COM port is available (not in use)."""
    try:
        test_ser = serial.Serial(port_name)
        test_ser.close()
        return True
    except (serial.SerialException, OSError):
        return False
#%% MKS Pressure Control Functions
def find_mks_port(baudrate = 9600):
    print('Print Attempting to Control to MKS pressure Controller')
    ports = serial.tools.list_ports.comports()

    for port in ports:
        port_name = port.device
        print(f"\nChecking {port_name}...")

        # 🔹 Step 1: Check if port is free
        if not PortAvailable(port_name):
            print(f"Skipping {port_name}: Port is in use")
            continue

        try:
            # 🔹 Step 2: Open port
            ser = serial.Serial(
                port=port_name,
                baudrate=9600,
                bytesize=serial.EIGHTBITS,
                parity=serial.PARITY_NONE,
                stopbits=serial.STOPBITS_ONE,
                timeout=1
            )
            time.sleep(0.2)
            # 🔹 Step 3: Send command
            ser.write(b'R51\r')
            time.sleep(0.1)
            response = ser.read_until(b'\r')
            response = response.decode().strip()
            print(f"{port_name} -> {response}")

            # 🔹 Step 4: Check response
            if "V" in response:
                print("✅ MKS Pressure Controller found on", port_name)
                ser.close()
                return port_name

            ser.close()

        except Exception as e:
            print(f"Skipping {port_name}: {e}")

    return None
def ConnectToMKS(p,br = 9600, to = 1):
            ser = serial.Serial(
                port=p,
                baudrate=br,
                bytesize=serial.EIGHTBITS,
                parity=serial.PARITY_NONE,
                stopbits=serial.STOPBITS_ONE,
                timeout=to
            )
            return ser
def ReadPressure(ser):
    # Read pressure from MKS pressure controller
    ser.write(b'R5 \r')
    #time.sleep(0.1)
    response = ser.read_until(b'\r')
    try:
        # convert bytes → string
        response_str = response.decode().strip()
    
        # Example response: "V1.23E-5"
        # Remove leading letter if present
        if response_str[0].isalpha():
            response_str = response_str[1:]
    
        p = float(response_str)
        pressure = 10*p/100
        return pressure

    except Exception as e:
        print("Failed to parse pressure:", e)
        return None
def SetPressureStable(ser,Pressure,SetPointNumber,tolerance=0.05,timeout = 30):
    # Read pressure from MKS pressure controller
    # Set to set Point A 
    ser.write(b'D1\r\n')
    # Convert to pressure to % full scale 
    P = Pressure*10
    #cmd = f"S {P:.1f}\r".encode()
    cmd = f"S{SetPointNumber} {P:.1f}\r".encode()
    ser.write(cmd)
    time.sleep(0.1)
    start_time = time.time()
    while True:
        p = ReadPressure(ser)
        Compare = abs(p - Pressure)/Pressure
        if p is not None:
            print(f"Pressure: {p}")
            
            # compare is smaller than tolerance
            if Compare <= tolerance:
                print("Target pressure reached")
                return True

        if time.time() - start_time > timeout:
            print("Timeout waiting for pressure")
            return False

        time.sleep(0.5)
def  SetControlValvePosition(ser,PositionPercent,SetPointNumber):
    # set the MKS pressure controller to the correct set point 
    ser.write(b'D2\r\n')
    cmd = f"S{SetPointNumber} {PositionPercent:.1f}\r".encode()
    ser.write(cmd)
    time.sleep(0.3)
    ser.write(b'R6\r\n')
    response = ser.read_until(b'\r')
    try:
        response_str = response.decode().strip()

        # Example: "V50.0"
        if response_str[0].isalpha():
            response_str = response_str[1:]

            #print('The valve position is now ',response_str)
        return float(response_str)

    except Exception as e:
        print("Parse error:", response, e)
        return None
def SetValveControlMode(ser):
    ser.write(b'D2\r')
    time.sleep(0.05) 
def SetPressureControlMode(ser):
    ser.write(b'D1\r')
    time.sleep(0.05)
def SetPressureFromData(ser,Pressure,tolerance = 0.3):
    print('UnderConstrunction')
    



#%% Data Handeling Functions
def CreateHeaderCSV(filename, data_dict):
    with open(filename, "w", newline="") as file:
        writer = csv.writer(file)

        # Write key-value pairs (header metadata)
        for key, value in data_dict.items():
            writer.writerow([key, value])

        # Write marker row
        writer.writerow(["Begin Data"])      
def ReadHeaderCSV(filename, num_columns=None):
    header_dict = {}
    data = []
    column_labels = []

    with open(filename, "r", newline="") as file:
        reader = csv.reader(file)

        # ---- 1. Read header until "Begin Data"
        for row in reader:
            if not row:
                continue

            if row[0].strip() == "Begin Data":
                break

            # key-value pairs
            if len(row) >= 2:
                header_dict[row[0]] = row[1]
            else:
                header_dict[row[0]] = None

        # ---- 2. Read column headers
        try:
            column_labels = next(reader)
        except StopIteration:
            return header_dict, column_labels, data

        # Optional validation
        if num_columns is not None:
            column_labels = column_labels[:num_columns]

        # ---- 3. Read data rows
        for row in reader:
            if not row:
                continue

            if num_columns is not None:
                row = row[:num_columns]

            data.append(row)

    return header_dict, column_labels, data



#%% Ocean Optics Functions 
def ConnectOceanOptics():
    
    devices = list_devices()
    print(devices)
    if len(devices) == 0:
        print('No Ocean Optics Spectrometers found...')
        return None
    print('Detected Ocean Optics Spectrometer')
    spec = Spectrometer(devices[0])
    return spec

def TakeSpectra(spec,IT=10000):
    # Integration time in microseconds
    # Set integration time (in microseconds)
    
    spec.integration_time_micros(IT)  # 100 ms
    print(f'Taking data with Integration time {IT}')
    # Get wavelength and intensity data
    wavelengths = spec.wavelengths()
    intensities = spec.intensities()
    intensities = spec.intensities()
    intensities = spec.intensities()
    intensities = spec.intensities()
    
    #check for saturation 
    MaxIntensity = intensities.max()
    Threshold = 0.9 *200000
    if MaxIntensity >= Threshold:
        ErrorCode = False 
    else:
        ErrorCode = True
    return wavelengths, intensities, ErrorCode

def TakeAveragedData(spec,IT,Accu,PlotLogic = 0):
    Sum = 0
    for n in range(Accu):
        WL,Inten,EC = TakeSpectra(spec,IT)
        Sum = Sum + Inten
        #check for saturation 
        MaxInten = Inten.max()
        if EC == False:
            print(f'WARNING!!!! Max intensity is Too High!! Max Intensity = {MaxInten}')
    AverageIntensity = Sum/Accu
    if PlotLogic == 1:
        plt.figure()
        plt.plot(WL,AverageIntensity)
        plt.xlabel('Wavelength / nm')
        plt.ylabel('Intensity / a.u.')
    return WL,AverageIntensity



def SaveSpectra(Filename, Folder, spec, IT=10000, Accu=1):
    """
    Take averaged Ocean Optics spectra and save them to a CSV file.

    Parameters
    ----------
    Filename : str
        Name of the output CSV file.
    Folder : str or pathlib.Path
        Folder in which to save the file.
    spec : Spectrometer
        Connected Ocean Optics spectrometer.
    IT : int
        Integration time in microseconds.
    Accu : int
        Number of spectra to average.

    Returns
    -------
    pathlib.Path
        Path to the saved CSV file.
    """

    # Create the folder if it doesn't exist
    Folder = pathlib.Path(Folder)
    Folder.mkdir(parents=True, exist_ok=True)

    # Ensure the filename ends in .csv
    Filename = pathlib.Path(Filename)
    if Filename.suffix.lower() != '.csv':
        Filename = Filename.with_suffix('.csv')

    # Full output path
    FilePath = Folder / Filename

    # Take the spectrum
    WL, AverageIntensity = TakeAveragedData(spec, IT, Accu)

    # Save wavelength and intensity data
    Data = pd.DataFrame({
        'Wavelength (nm)': WL,
        'Intensity (counts)': AverageIntensity
    })

    Data.to_csv(FilePath, index=False)

    print(f'Spectrum saved to: {FilePath.resolve()}')

    return FilePath
#%% Oscilliscope Functions 

def ConnectToScope():
    """
    Connects to an oscilloscope via GPIB or USB, auto-detecting the interface.
    
    Returns:
        scope: pyvisa resource object for the oscilloscope
    
    Raises:
        RuntimeError: If no oscilloscope is found or connection fails
    """
    rm = pyvisa.ResourceManager()
    ports = rm.list_resources()

    if not ports:
        raise RuntimeError("No VISA resources found. Check connections and drivers.")

    print(f"Available VISA resources: {ports}")

    # Known oscilloscope USB vendor IDs (add more as needed)
    SCOPE_VENDORS = {
        '0x0699': 'Tektronix',
        '0x0957': 'Keysight/Agilent',
        '0x1AB1': 'Rigol',
    }

    scope_port = None

    # Priority 1: USB connection (more explicit identification)
    for port in ports:
        if 'USB' in port:
            for vendor_id in SCOPE_VENDORS:
                if vendor_id.lower() in port.lower():
                    print(f"Found {SCOPE_VENDORS[vendor_id]} oscilloscope on USB: {port}")
                    scope_port = port
                    break
        if scope_port:
            break

    # Priority 2: GPIB connection (fall back if no USB scope found)
    if not scope_port:
        for port in ports:
            if 'GPIB' in port:
                print(f"Trying GPIB resource: {port}")
                scope_port = port
                break  # Can expand to query each GPIB device with *IDN? if needed

    if not scope_port:
        raise RuntimeError("No oscilloscope detected on USB or GPIB.")

    try:
        scope = rm.open_resource(scope_port)
        scope.timeout = 10000  # 10 second timeout in ms

        # Verify it's an oscilloscope using the standard SCPI identity query
        idn = scope.query('*IDN?').strip()
        print(f"Connected to: {idn}")

        if not any(keyword in idn.upper() for keyword in ['SCOPE', 'MSO', 'DPO', 'DSO', 'TDS', 'MDO']):
            print(f"Warning: Device may not be an oscilloscope. IDN: {idn}")

        # scope.write('*RST')  # Optional: reset to known state
        # scope.write('*CLS')  # Clear status registers

        return scope

    except pyvisa.errors.VisaIOError as e:
        raise RuntimeError(f"Failed to connect to oscilloscope at {scope_port}: {e}")




def SaveScopeSetup(scope, filename=None, save_dir="scope_setups"):
    """
    Saves the complete oscilloscope setup to a JSON file.
    Captures: all channel settings, timebase, trigger, acquisition, measurements.
    
    Args:
        scope: pyvisa resource object
        filename: optional name for setup file (auto-generated if None)
        save_dir: directory to save setup files
    
    Returns:
        filepath: path to saved setup file
    """
    os.makedirs(save_dir, exist_ok=True)

    setup = {
        "metadata": {},
        "channels": {},
        "timebase": {},
        "trigger": {},
        "acquisition": {},
        "measurements": {}
    }

    # --- Metadata ---
    idn = scope.query('*IDN?').strip()
    setup["metadata"] = {
        "instrument": idn,
        "timestamp": datetime.now().isoformat(),
        "saved_by": "ScopeSetupManager"
    }

    # --- Channel Settings (CH1-CH4) ---
    for ch in range(1, 5):
        try:
            setup["channels"][f"CH{ch}"] = {
                "display":    scope.query(f'SELECT:CH{ch}?').strip(),         # Channel on/off
                "scale":      scope.query(f'CH{ch}:SCALE?').strip(),          # V/div
                "position":   scope.query(f'CH{ch}:POSITION?').strip(),       # Vertical position
                "coupling":   scope.query(f'CH{ch}:COUPLING?').strip(),       # AC/DC/GND
                "bandwidth":  scope.query(f'CH{ch}:BANDWIDTH?').strip(),      # Bandwidth limit
                "probe":      scope.query(f'CH{ch}:PROBE?').strip(),          # Probe attenuation (1x, 10x etc.)
                "invert":     scope.query(f'CH{ch}:INVERT?').strip(),         # Invert on/off
                "termination":scope.query(f'CH{ch}:TERMINATION?').strip(),    # 50ohm or 1Mohm
                "offset":     scope.query(f'CH{ch}:OFFSET?').strip(),         # DC offset
            }
        except pyvisa.errors.VisaIOError:
            print(f"Warning: Could not read CH{ch} settings (channel may not exist on this scope)")

    # --- Timebase / Horizontal ---
    setup["timebase"] = {
        "scale":       scope.query('HORIZONTAL:SCALE?').strip(),              # Time/div
        "position":    scope.query('HORIZONTAL:POSITION?').strip(),           # Horizontal position
        "record_length": scope.query('HORIZONTAL:RECORDLENGTH?').strip(),     # Number of samples
        "sample_rate": scope.query('HORIZONTAL:SAMPLERATE?').strip(),         # Samples/sec
        "mode":        scope.query('HORIZONTAL:MODE?').strip(),               # Auto/Manual/Constant
        "delay_mode":  scope.query('HORIZONTAL:DELAY:MODE?').strip(),         # Delay on/off
        "delay_time":  scope.query('HORIZONTAL:DELAY:TIME?').strip(),         # Delay time
    }

    # --- Trigger ---
    setup["trigger"] = {
        "type":       scope.query('TRIGGER:A:TYPE?').strip(),                 # Edge, Pulse, etc.
        "source":     scope.query('TRIGGER:A:EDGE:SOURCE?').strip(),          # CH1, CH2, EXT, etc.
        "slope":      scope.query('TRIGGER:A:EDGE:SLOPE?').strip(),           # Rise/Fall/Either
        "level":      scope.query('TRIGGER:A:LEVEL?').strip(),                # Trigger level voltage
        "mode":       scope.query('TRIGGER:A:MODE?').strip(),                 # Auto/Normal
        "coupling":   scope.query('TRIGGER:A:EDGE:COUPLING?').strip(),        # AC/DC/HF/LF reject
        "holdoff":    scope.query('TRIGGER:A:HOLDOFF:TIME?').strip(),         # Holdoff time
    }

    # --- Acquisition ---
    setup["acquisition"] = {
        "mode":       scope.query('ACQUIRE:MODE?').strip(),                   # Sample, Average, PeakDetect, etc.
        "numavg":     scope.query('ACQUIRE:NUMAVG?').strip(),                 # Number of averages
        "stopafter":  scope.query('ACQUIRE:STOPAFTER?').strip(),              # Run/Stop behavior
    }

    # --- Active Measurements (up to 8 slots) ---
    for m in range(1, 9):
        try:
            meas_type = scope.query(f'MEASUREMENT:MEAS{m}:TYPE?').strip()
            meas_src  = scope.query(f'MEASUREMENT:MEAS{m}:SOURCE?').strip()
            if meas_type.upper() not in ['NONE', '""', '']:
                setup["measurements"][f"MEAS{m}"] = {
                    "type":   meas_type,
                    "source": meas_src
                }
        except pyvisa.errors.VisaIOError:
            break

    # --- Save to JSON ---
    if filename is None:
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"scope_setup_{timestamp}.json"

    filepath = os.path.join(save_dir, filename)
    with open(filepath, 'w') as f:
        json.dump(setup, f, indent=4)

    print(f"Setup saved to: {filepath}")
    return filepath


def LoadScopeSetup(scope, filepath, restore_measurements=True):
    """
    Loads and applies a saved oscilloscope setup from a JSON file.
    
    Args:
        scope: pyvisa resource object
        filepath: path to the setup JSON file
        restore_measurements: whether to re-apply measurement slots
    """
    if not os.path.exists(filepath):
        raise FileNotFoundError(f"Setup file not found: {filepath}")

    with open(filepath, 'r') as f:
        setup = json.load(f)

    print(f"Loading setup from: {filepath}")
    print(f"Originally saved: {setup['metadata'].get('timestamp', 'Unknown')}")
    print(f"Instrument:       {setup['metadata'].get('instrument', 'Unknown')}")

    errors = []

    # --- Restore Channels ---
    for ch, settings in setup.get("channels", {}).items():
        ch_num = ch.replace("CH", "")
        commands = [
            (f'SELECT:{ch} {settings["display"]}',                  "display"),
            (f'{ch}:SCALE {settings["scale"]}',                     "scale"),
            (f'{ch}:POSITION {settings["position"]}',               "position"),
            (f'{ch}:COUPLING {settings["coupling"]}',               "coupling"),
            (f'{ch}:BANDWIDTH {settings["bandwidth"]}',             "bandwidth"),
            (f'{ch}:PROBE {settings["probe"]}',                     "probe"),
            (f'{ch}:INVERT {settings["invert"]}',                   "invert"),
            (f'{ch}:TERMINATION {settings["termination"]}',         "termination"),
            (f'{ch}:OFFSET {settings["offset"]}',                   "offset"),
        ]
        for cmd, label in commands:
            try:
                scope.write(cmd)
            except pyvisa.errors.VisaIOError as e:
                errors.append(f"{ch} {label}: {e}")

    # --- Restore Timebase ---
    tb = setup.get("timebase", {})
    timebase_commands = [
        (f'HORIZONTAL:MODE {tb.get("mode", "AUTO")}',                      "mode"),
        (f'HORIZONTAL:SCALE {tb["scale"]}',                                "scale"),
        (f'HORIZONTAL:POSITION {tb["position"]}',                          "position"),
        (f'HORIZONTAL:RECORDLENGTH {tb["record_length"]}',                 "record length"),
        (f'HORIZONTAL:DELAY:MODE {tb.get("delay_mode", "OFF")}',           "delay mode"),
        (f'HORIZONTAL:DELAY:TIME {tb.get("delay_time", "0")}',             "delay time"),
    ]
    for cmd, label in timebase_commands:
        try:
            scope.write(cmd)
        except pyvisa.errors.VisaIOError as e:
            errors.append(f"Timebase {label}: {e}")

    # --- Restore Trigger ---
    trig = setup.get("trigger", {})
    trigger_commands = [
        (f'TRIGGER:A:TYPE {trig["type"]}',                          "type"),
        (f'TRIGGER:A:EDGE:SOURCE {trig["source"]}',                 "source"),
        (f'TRIGGER:A:EDGE:SLOPE {trig["slope"]}',                   "slope"),
        (f'TRIGGER:A:LEVEL {trig["level"]}',                        "level"),
        (f'TRIGGER:A:MODE {trig["mode"]}',                          "mode"),
        (f'TRIGGER:A:EDGE:COUPLING {trig["coupling"]}',             "coupling"),
        (f'TRIGGER:A:HOLDOFF:TIME {trig["holdoff"]}',               "holdoff"),
    ]
    for cmd, label in trigger_commands:
        try:
            scope.write(cmd)
        except pyvisa.errors.VisaIOError as e:
            errors.append(f"Trigger {label}: {e}")

    # --- Restore Acquisition ---
    acq = setup.get("acquisition", {})
    acquisition_commands = [
        (f'ACQUIRE:MODE {acq["mode"]}',                             "mode"),
        (f'ACQUIRE:NUMAVG {acq["numavg"]}',                        "num averages"),
        (f'ACQUIRE:STOPAFTER {acq["stopafter"]}',                   "stop after"),
    ]
    for cmd, label in acquisition_commands:
        try:
            scope.write(cmd)
        except pyvisa.errors.VisaIOError as e:
            errors.append(f"Acquisition {label}: {e}")

    # --- Restore Measurements ---
    if restore_measurements:
        for meas_id, meas_settings in setup.get("measurements", {}).items():
            try:
                scope.write(f'MEASUREMENT:{meas_id}:TYPE {meas_settings["type"]}')
                scope.write(f'MEASUREMENT:{meas_id}:SOURCE {meas_settings["source"]}')
            except pyvisa.errors.VisaIOError as e:
                errors.append(f"{meas_id}: {e}")

    # --- Report ---
    if errors:
        print(f"\nSetup loaded with {len(errors)} warning(s):")
        for err in errors:
            print(f"  - {err}")
    else:
        print("Setup loaded successfully with no errors.")


def ListSetups(save_dir="scope_setups"):
    """Lists all saved setup files with their metadata."""
    if not os.path.exists(save_dir):
        print("No setup directory found.")
        return []

    files = [f for f in os.listdir(save_dir) if f.endswith('.json')]
    if not files:
        print("No saved setups found.")
        return []

    print(f"\n{'#':<4} {'Filename':<40} {'Saved':<22} {'Instrument'}")
    print("-" * 100)
    for i, fname in enumerate(sorted(files)):
        fpath = os.path.join(save_dir, fname)
        with open(fpath) as f:
            meta = json.load(f).get("metadata", {})
        ts   = meta.get("timestamp", "Unknown")[:19]
        inst = meta.get("instrument", "Unknown")[:40]
        print(f"{i+1:<4} {fname:<40} {ts:<22} {inst}")

    return [os.path.join(save_dir, f) for f in sorted(files)]


def SaveChannels(scope, ChannelList):
    """
    Captures waveform data from specified channels on the oscilloscope.
    
    Args:
        scope:       pyvisa resource object
        ChannelList: list of channel identifiers, flexible format e.g.:
                     ['Channel 1', 'ch2', 'CH3', 'channel 4', '1', 'C1']
    
    Returns:
        data:   dict with 'time' array and each channel's voltage array
        header: dict with per-channel metadata (sample rate, scale, etc.)
    
    Example:
        data, header = SaveChannels(scope, ['Channel 1', 'ch2'])
        # data = {'time': [...], 'CH1': [...], 'CH2': [...]}
    """


    # --- Normalize input strings to 'CH1', 'CH2' etc. ---
    def ParseChannelString(ch_str):
        ch_str = str(ch_str).strip().upper()
        # Match any format containing a digit 1-4: 'Channel 1', 'ch2', 'C3', '4', 'CH 4' etc.
        match = re.search(r'(\d)', ch_str)
        if match:
            ch_num = match.group(1)
            if ch_num in ['1', '2', '3', '4']:
                return f'CH{ch_num}'
        raise ValueError(f"Could not parse channel from string: '{ch_str}'. "
                         f"Use formats like 'Channel 1', 'ch2', 'CH3', '4'.")

    # Parse and deduplicate channels, preserving order
    parsed_channels = []
    seen = set()
    for ch in ChannelList:
        ch_id = ParseChannelString(ch)
        if ch_id not in seen:
            parsed_channels.append(ch_id)
            seen.add(ch_id)

    print(f"Capturing channels: {parsed_channels}")

    # --- Configure scope for binary waveform transfer ---
    scope.write('DATA:ENC RIB')        # Signed binary, MSB first
    scope.write('DATA:WIDTH 2')        # 2 bytes per sample (16-bit)
    scope.write('WFMOUTPRE:BYT_NR 2') # Match to DATA:WIDTH

    data   = {}
    header = {}
    time_captured = False

    for ch_id in parsed_channels:
        print(f"  Reading {ch_id}...", end=' ')

        try:
            # Point scope at this channel
            scope.write(f'DATA:SOURCE {ch_id}')
            scope.write('DATA:START 1')
            record_length = int(scope.query('HORizontal:RECOrdlength?').strip())
            scope.write(f'DATA:STOP {record_length}')

            # Read waveform metadata (preamble)
            preamble_keys = [
                'BYT_NR', 'BIT_NR', 'ENCDG', 'BN_FMT', 'BYT_OR',
                'NR_PT',  'WFID',   'PT_FMT','XINCR',  'PT_OFF',
                'XZERO',  'XUNIT',  'YMULT', 'YZERO',  'YOFF', 'YUNIT'
            ]
            pre = {}
            for key in preamble_keys:
                try:
                    pre[key] = scope.query(f'WFMPRE:{key}?').strip()
                except:
                    pre[key] = None

            x_increment = float(pre['XINCR'])
            x_zero      = float(pre['XZERO'])
            y_mult      = float(pre['YMULT'])
            y_zero      = float(pre['YZERO'])
            y_off       = float(pre['YOFF'])
            n_points    = int(pre['NR_PT'])

            header[ch_id] = {
                "points":      n_points,
                "x_increment": x_increment,
                "x_unit":      pre.get('XUNIT', 's'),
                "y_unit":      pre.get('YUNIT', 'V'),
                "y_mult":      y_mult,
                "y_zero":      y_zero,
                "y_offset":    y_off,
                "waveform_id": pre.get('WFID', ''),
                "encoding":    pre.get('ENCDG', ''),
            }

            # Fetch raw binary waveform
            raw = scope.query_binary_values(
                'CURVE?',
                datatype='h',     # signed 16-bit int
                is_big_endian=True,
                container=np.array
            )

            # Convert ADC counts -> voltage using scope scaling formula:
            # voltage = (raw - y_off) * y_mult + y_zero
            voltages = (raw - y_off) * y_mult + y_zero
            data[ch_id] = voltages

            # Build time array once (same for all channels on same timebase)
            if not time_captured:
                data['time'] = x_zero + np.arange(n_points) * x_increment
                time_captured = True

            print(f"OK ({n_points} points, {x_increment*1e9:.3f} ns/sample)")

        except pyvisa.errors.VisaIOError as e:
            print(f"FAILED: {e}")
            data[ch_id]   = None
            header[ch_id] = {"error": str(e)}

    # --- Stack into 2D array: [time, CH1, CH2, ...] ---
    ordered_cols  = [data['time']] + [data[ch] for ch in parsed_channels if data.get(ch) is not None]
    active_labels = ['time']      + [ch         for ch in parsed_channels if data.get(ch) is not None]
    data['array']  = np.column_stack(ordered_cols)
    data['labels'] = active_labels

    print(f"\nCaptured array shape: {data['array'].shape}  -> columns: {active_labels}")
    return data, header


def PauseScope(scope):
    """
    Stops oscilloscope acquisition and waits for confirmation.
    
    Returns:
        was_running: bool, so RestartScope knows whether to resume
    """
    acq_state = scope.query('ACQUIRE:STATE?').strip()
    was_running = acq_state in ['1', 'RUN', 'RUNNING']

    if was_running:
        scope.write('ACQUIRE:STATE STOP')
        scope.query('*OPC?')  # Block until scope confirms stopped
        print("Scope paused.")
    else:
        print("Scope was already stopped, nothing to pause.")

    return was_running


def RestartScope(scope, was_running):
    """
    Restarts oscilloscope acquisition if it was running before PauseScope was called.
    
    Args:
        was_running: bool returned from PauseScope()
    """
    if was_running:
        scope.write('ACQUIRE:STATE RUN')
        scope.query('*OPC?')  # Block until scope confirms running
        print("Scope restarted.")
    else:
        print("Scope was not running before capture, left in STOPPED state.")



    





#%% ButterflyValve Functions

# ==========================================
# Configuration
# ==========================================


# ==========================================
# Basic serial communication
# ==========================================

def send_command(ser, command):
    """Send a command and return the controller response."""

    ser.reset_input_buffer()

    print(f">> {command}")
    ser.write((command + "\r\n").encode("ascii"))
    ser.flush()

    response = ser.read_until(b"\n").decode(
        "ascii", errors="replace"
    ).strip()

    print(f"<< {response}")
    return response


# ==========================================
# Connect to butterfly controller
# ==========================================


# ==========================================
# Settings
# ==========================================
ARGON_CURVE_FILE = pathlib.Path(__file__).resolve().parent / 'InputData' / 'output_ArgonFull_updated.csv'   # 0.5 % steps to 20 % open
BUTTERFLY_TO_MTORR = 100         # mTorr = 100 * number in the R5 reply (same as the curve scripts)
MIN_VALVE_POSITION = 0.5         # % open. HARD STOP: nothing smaller is ever sent to the valve
MAX_INTERPOLATED_DROP_MTORR = 10 # a valve step on a curve where the pressure more than halves AND drops by
                                 # more than this is too coarse to draw a straight line across: the curve
                                 # stops before it (e.g. 10 -> 20 % in output_ArgonFull.csv: 61 -> 5 mTorr)
MIN_SCALING_PRESSURE_MTORR = 1   # below this the curve is about the gauge's noise and offset (it reads
                                 # -4 to 0 mTorr at base), so corrections do not scale by measured/predicted
TURBO_SAFE_PRESSURE_MTORR = 200  # above this, opening the valve is done in steps
MAX_DROP_PER_STEP_MTORR = 50     # largest pressure drop allowed in one step while above TURBO_SAFE
MIN_GAS_FLOW = 0.5               # an MFC reading below this means the gas is off


def ToNumber(Response):
    """Pull the first number out of a controller reply, e.g. 'P+1.23E-01' -> 0.123"""
    Match = re.search(r'[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?', str(Response))
    return float(Match.group()) if Match else np.nan


def ReadButterflyPressure_mTorr(ButterflySer, NReads=1):
    """Read the butterfly controller's gauge in mTorr (average of NReads). Raises if no read works."""
    Readings = []
    for n in range(NReads):
        try:
            Readings.append(BUTTERFLY_TO_MTORR * ToNumber(ReadPressureButterfly(ButterflySer)))
        except Exception as e:
            print(f'Butterfly pressure read failed: {e}')
    Readings = [P for P in Readings if np.isfinite(P)]
    if not Readings:
        raise ConnectionError('Could not read the pressure from the butterfly controller.')
    return float(np.mean(Readings))


def ReadMassFlow(AlicatSer, MFCAddress, NReads=3):
    """Step 1: read the Alicat flow NReads times and average. Raises if no read works."""
    Readings = []
    for n in range(NReads):
        Flow = ReadGasFlow(AlicatSer, MFCAddress)   # float, or raw string / None if it failed
        if isinstance(Flow, (int, float)) and np.isfinite(Flow):
            Readings.append(float(Flow))
    if not Readings:
        raise ConnectionError(f'Could not read the flow from MFC {MFCAddress}.')
    return float(np.mean(Readings))


def LoadPressureFlowCurves(CurveFile=ARGON_CURVE_FILE):
    """
    Load a pressure-flow curve CSV written by UpdatedPressureFlowCurves.py.

    Returns {FlowSetpoint: (ValvePositions, Pressures_mTorr)}, valve positions
    ascending. Repeated valve positions are averaged and pressure is made to only
    go down as the valve opens, so the search always has one answer. There is no
    fixed limit: each curve is used as far open as it was measured, so the lowest
    pressure that can be set follows the file. A curve only stops early at a valve
    step too coarse to interpolate across (MAX_INTERPOLATED_DROP_MTORR). Readings
    below 0 (the gauge's offset at base pressure) count as 0.
    """
    Data = pd.read_csv(CurveFile)
    Data = Data.dropna(subset=['FlowSetpoint', 'ValvePosition', 'Pressure_Butterfly_mTorr'])
    Data = Data.groupby(['FlowSetpoint', 'ValvePosition'], as_index=False)['Pressure_Butterfly_mTorr'].mean()
    Data = Data[Data['ValvePosition'] >= MIN_VALVE_POSITION]

    Curves = {}
    for Flow, Curve in Data.groupby('FlowSetpoint'):
        Curve = Curve.sort_values('ValvePosition')
        Valves = Curve['ValvePosition'].to_numpy(dtype=float)
        Pressures = np.minimum.accumulate(Curve['Pressure_Butterfly_mTorr'].to_numpy(dtype=float))
        Coarse = np.flatnonzero((Pressures[1:] < 0.5 * Pressures[:-1])
                                & (Pressures[:-1] - Pressures[1:] > MAX_INTERPOLATED_DROP_MTORR))
        if len(Coarse):   # stop at the last point before the first big jump
            Valves, Pressures = Valves[:Coarse[0] + 1], Pressures[:Coarse[0] + 1]
        Pressures = np.maximum(Pressures, 0.0)
        if len(Valves) >= 2:
            Curves[float(Flow)] = (Valves, Pressures)
    if not Curves:
        raise ValueError(f'No usable pressure-flow curves in {CurveFile}')
    return Curves


def CurveAtFlow(Curves, Flow, FlowMargin=0.1):
    """
    Pressure vs valve curve at any flow: a linear blend of the two measured curves
    either side of Flow. Just outside the measured flows (within FlowMargin, e.g.
    4.9 when the lowest curve is 5) the nearest curve is scaled by flow, since
    pressure ~ flow at a fixed valve position. Further out it raises.
    """
    Flows = sorted(Curves)
    if not Flows[0] * (1 - FlowMargin) <= Flow <= Flows[-1] * (1 + FlowMargin):
        raise ValueError(f'Flow {Flow:.2f} is outside the measured curves ({Flows[0]:g}-{Flows[-1]:g}). '
                         'Take a pressure-flow curve at this flow first.')
    if Flow <= Flows[0] or Flow >= Flows[-1]:
        Nearest = Flows[0] if Flow <= Flows[0] else Flows[-1]
        Valves, Pressures = Curves[Nearest]
        return Valves, Pressures * Flow / Nearest

    Hi = int(np.searchsorted(Flows, Flow))   # Flows[Hi-1] < Flow <= Flows[Hi]
    F1, F2 = Flows[Hi - 1], Flows[Hi]
    (V1, P1), (V2, P2) = Curves[F1], Curves[F2]
    Valves = np.union1d(V1, V2)
    Valves = Valves[(Valves >= max(V1[0], V2[0])) & (Valves <= min(V1[-1], V2[-1]))]
    W = (Flow - F1) / (F2 - F1)
    Pressures = (1 - W) * np.interp(Valves, V1, P1) + W * np.interp(Valves, V2, P2)
    return Valves, Pressures


def PredictPressure(Curves, Flow, Valve):
    """Pressure (mTorr) the curves predict at this flow and valve position."""
    Valves, Pressures = CurveAtFlow(Curves, Flow)
    return float(np.interp(Valve, Valves, Pressures))


def CurveRatio(Curves, Flow, Valve, Pressure_mTorr):
    """
    How far the chamber is off the curves at this valve position: measured / predicted,
    kept to 0.5-2. 1 (trust the curve as it is) where the curve predicts less than
    MIN_SCALING_PRESSURE_MTORR, since near base pressure it is mostly gauge noise.
    """
    Predicted = PredictPressure(Curves, Flow, Valve)
    if not (np.isfinite(Pressure_mTorr) and Predicted >= MIN_SCALING_PRESSURE_MTORR):
        return 1.0
    return float(np.clip(Pressure_mTorr / Predicted, 0.5, 2))


def FindValvePosition(Curves, Flow, TargetPressure_mTorr):
    """
    Step 2: bisection search for the valve position that gives TargetPressure_mTorr
    at this flow. Pressure only goes down as the valve opens, so each step halves
    the window. Raises if the target is outside what the curves cover.
    """
    Valves, Pressures = CurveAtFlow(Curves, Flow)
    Lo = max(Valves[0], MIN_VALVE_POSITION)   # most closed -> highest pressure
    Hi = Valves[-1]                           # most open   -> lowest pressure
    PMax = np.interp(Lo, Valves, Pressures)
    PMin = np.interp(Hi, Valves, Pressures)
    if TargetPressure_mTorr > PMax:
        raise ValueError(f'{TargetPressure_mTorr:g} mTorr is above the most flow {Flow:.2f} reaches '
                         f'({PMax:.1f} mTorr at {Lo:g} %). Raise the flow: the valve will not go '
                         f'below {MIN_VALVE_POSITION} %.')
    if TargetPressure_mTorr < PMin:
        raise ValueError(f'{TargetPressure_mTorr:g} mTorr is below what the curves cover at flow {Flow:.2f} '
                         f'(lowest {PMin:.1f} mTorr at {Hi:g} % open, the most open point the curves can use). '
                         f'Lower the flow, or measure the curves at finer valve steps above {Hi:g} %.')

    while Hi - Lo > 0.005:
        Mid = (Lo + Hi) / 2
        if np.interp(Mid, Valves, Pressures) > TargetPressure_mTorr:
            Lo = Mid   # pressure still too high here: answer is more open
        else:
            Hi = Mid   # pressure too low here: answer is more closed
    return max(round((Lo + Hi) / 2, 2), MIN_VALVE_POSITION)


def SafeSetValvePosition(ButterflySer, Position):
    """SetValvePosition with the hard stop: refuses anything below MIN_VALVE_POSITION."""
    if not np.isfinite(Position) or Position < MIN_VALVE_POSITION or Position > 100:
        raise ValueError(f'Refusing valve position {Position}: must be {MIN_VALVE_POSITION}-100 %.')
    return SetValvePosition(ButterflySer, Position)


def WaitForStablePressure(ButterflySer, SettleTime=5, Timeout=90, Window=5,
                          StableBand_mTorr=1.0, StableFraction=0.02):
    """
    Wait SettleTime, then read once a second until the last Window readings agree
    within max(StableBand_mTorr, StableFraction * pressure).
    Returns (mean of the last Window readings, True if it settled before Timeout).
    """
    time.sleep(SettleTime)
    Start = time.monotonic()
    Readings = []
    while True:
        Readings.append(ReadButterflyPressure_mTorr(ButterflySer))
        Recent = Readings[-Window:]
        Mean = float(np.mean(Recent))
        if len(Recent) == Window and max(Recent) - min(Recent) <= max(StableBand_mTorr, StableFraction * abs(Mean)):
            return Mean, True
        if time.monotonic() - Start > Timeout:
            print(f'Pressure did not settle within {Timeout} s (last reading {Recent[-1]:.1f} mTorr)')
            return Mean, False
        time.sleep(1)


def MoveValveSafely(ButterflySer, Curves, Flow, NewValve, Pressure_mTorr, TargetPressure_mTorr,
                    CurrentValve=None, StepSettleTime=5, MaxSteps=30):
    """
    Step 3: move the valve to NewValve without dumping a lot of gas into the turbo.

    While the chamber is above TURBO_SAFE_PRESSURE_MTORR and the target is more than
    MAX_DROP_PER_STEP_MTORR below it, open to an intermediate position that the
    curves say drops the pressure by MAX_DROP_PER_STEP_MTORR, and wait for the
    pressure to settle before the next step. Below TURBO_SAFE (or within one step
    of the target) it goes straight to NewValve. Closing moves are never stepped.

    CurrentValve (the position last sent, if known) lets the first step scale the
    curve to the real chamber. Without it the first step trusts the curve as is,
    so if the chamber reads 20 % under the curve the first drop can be ~2x too big.
    """
    Valves, Pressures = CurveAtFlow(Curves, Flow)
    # Last known valve position inside the curves (None if unknown)
    StepValve = CurrentValve if CurrentValve is not None and Valves[0] <= CurrentValve <= Valves[-1] else None
    for Step in range(MaxSteps):
        if (Pressure_mTorr <= TURBO_SAFE_PRESSURE_MTORR
                or TargetPressure_mTorr >= Pressure_mTorr - MAX_DROP_PER_STEP_MTORR):
            break
        StepPressure = Pressure_mTorr - MAX_DROP_PER_STEP_MTORR
        # Scale the curve by how far off it is at the last known valve position
        if StepValve is None:
            print('Turbo protection: current valve position unknown, first step uses the curve as is')
        Ratio = 1.0 if StepValve is None else CurveRatio(Curves, Flow, StepValve, Pressure_mTorr)
        NextValve = FindValvePosition(Curves, Flow, np.clip(StepPressure / Ratio, Pressures[-1], Pressures[0]))
        if StepValve is not None:
            NextValve = max(NextValve, StepValve + 0.1)   # always open at least a little, so it can't stall
        if NextValve >= NewValve:
            break   # the next step would already be the final position
        print(f'Turbo protection: {Pressure_mTorr:.1f} mTorr > {TURBO_SAFE_PRESSURE_MTORR} mTorr, '
              f'intermediate step to {NextValve:.2f} % (aiming for ~{StepPressure:.0f} mTorr)')
        SafeSetValvePosition(ButterflySer, NextValve)
        StepValve = NextValve
        Pressure_mTorr, Settled = WaitForStablePressure(ButterflySer, SettleTime=StepSettleTime)
    else:
        # Leaves the valve at the last intermediate step instead of jumping open
        raise RuntimeError(f'Still at {Pressure_mTorr:.1f} mTorr after {MaxSteps} intermediate steps; '
                           f'valve left at {StepValve:.2f} %.')

    SafeSetValvePosition(ButterflySer, NewValve)
    return NewValve


def SetButterflyPressureFromData(ButterflySer, AlicatSer, MFCAddress, TargetPressure_mTorr,
                                 CurrentValve=None, CurveFile=ARGON_CURVE_FILE, Tolerance=0.05,
                                 AbsTolerance_mTorr=1.0, MaxCorrections=3, SettleTime=10, Timeout=90):
    """
    Set the chamber pressure with the butterfly valve, using measured pressure-flow
    curves (Argon by default) to pick the valve position for the current flow.

    Parameters:
        ButterflySer          : serial port from ConnectToButterfly()
        AlicatSer, MFCAddress : MFC port and address (the MFC whose flow is in the curves)
        TargetPressure_mTorr  : pressure wanted, as read by the butterfly gauge
        CurrentValve          : valve position now, if known (e.g. the last Result['ValvePosition']).
                                Makes the first turbo-protection step accurate.
        CurveFile            : pressure-flow curve CSV (same gas as is flowing!)
        Tolerance             : done when within max(Tolerance * target, AbsTolerance_mTorr)
        MaxCorrections        : how many times to correct the valve if it misses
        SettleTime, Timeout   : s to wait before / at most while checking the pressure

    Returns:
        dict with Success, TargetPressure_mTorr, Pressure_mTorr, ValvePosition,
        Flow, Corrections (handy to append straight into a Data list)
    """
    Curves = LoadPressureFlowCurves(CurveFile)

    # Step 1: read the mass flow
    Flow = ReadMassFlow(AlicatSer, MFCAddress)
    print(f'Step 1: flow = {Flow:.2f}')
    if Flow < MIN_GAS_FLOW:
        raise RuntimeError(f'Flow is {Flow:.2f}: gas looks off, so the curves cannot set the pressure.')

    # Step 2: search the curves for the valve position
    Valve = FindValvePosition(Curves, Flow, TargetPressure_mTorr)
    print(f'Step 2: curves give {Valve:.2f} % open for {TargetPressure_mTorr:g} mTorr')

    # Step 3: move the valve (in steps if it would dump a lot of gas into the turbo)
    Pressure = ReadButterflyPressure_mTorr(ButterflySer, NReads=3)
    print(f'Step 3: chamber at {Pressure:.1f} mTorr, moving valve to {Valve:.2f} %')
    MoveValveSafely(ButterflySer, Curves, Flow, Valve, Pressure, TargetPressure_mTorr, CurrentValve)

    # Step 4: confirm; if it missed, scale the curve by measured/predicted and correct
    Band = max(Tolerance * TargetPressure_mTorr, AbsTolerance_mTorr)
    Success = False
    for Correction in range(MaxCorrections + 1):
        Pressure, Settled = WaitForStablePressure(ButterflySer, SettleTime=SettleTime, Timeout=Timeout)
        print(f'Step 4: {Pressure:.1f} mTorr at {Valve:.2f} % (target {TargetPressure_mTorr:g} +/- {Band:.1f})')
        if abs(Pressure - TargetPressure_mTorr) <= Band:
            print('Target pressure reached')
            Success = True
            break
        if Correction == MaxCorrections:
            break

        Flow = ReadMassFlow(AlicatSer, MFCAddress)
        if Flow < MIN_GAS_FLOW:
            raise RuntimeError(f'Flow dropped to {Flow:.2f} while setting the pressure.')
        Ratio = CurveRatio(Curves, Flow, Valve, Pressure)
        try:
            NewValve = FindValvePosition(Curves, Flow, TargetPressure_mTorr / Ratio)
        except ValueError as e:
            print(f'Cannot correct further: {e}')
            break
        print(f'Correction {Correction + 1}: chamber reads {Ratio:.2f}x the curve, '
              f'moving {Valve:.2f} -> {NewValve:.2f} %')
        MoveValveSafely(ButterflySer, Curves, Flow, NewValve, Pressure, TargetPressure_mTorr, Valve)
        Valve = NewValve

    if not Success:
        print(f'WARNING: {Pressure:.1f} mTorr is not within {Band:.1f} mTorr of {TargetPressure_mTorr:g} mTorr')
    return {
        'Success': Success,
        'TargetPressure_mTorr': TargetPressure_mTorr,
        'Pressure_mTorr': Pressure,
        'ValvePosition': Valve,
        'Flow': Flow,
        'Corrections': Correction,
    }
# ======================== COPY TO HERE ========================




def ConnectToButterfly():
        
    BAUDRATE = 9600
    TIMEOUT = 2
    ports = serial.tools.list_ports.comports()

    print("Searching for Nor-Cal butterfly controller...")

    for port in ports:

        ser = None

        try:
            print(f"Checking {port.device}...")

            ser = serial.Serial(
                port=port.device,
                baudrate=BAUDRATE,
                bytesize=serial.EIGHTBITS,
                parity=serial.PARITY_NONE,
                stopbits=serial.STOPBITS_ONE,
                timeout=TIMEOUT
            )

            time.sleep(0.3)

            position = send_command(ser, 'GSN')

            if 'S/N' in position:

                print(f"Found butterfly controller on {port.device}")
                print(f"Controller: {position}")

                return ser

            ser.close()

        except (serial.SerialException, OSError) as e:

            print(f"Could not use {port.device}: {e}")

            if ser is not None and ser.is_open:
                ser.close()

    raise ConnectionError(
        "Could not find Nor-Cal butterfly controller."
    )


# ==========================================
# Valve position control
# ==========================================

def SetValvePosition(Ser, Setpoint):
    """Set butterfly valve position in percent open (0-100)."""

    if not 0 <= Setpoint <= 100:
        raise ValueError("Valve position must be between 0 and 100%.")

    return send_command(Ser, f'V{Setpoint:.2f}')


def ReadValvePosition(Ser):
    """Read current butterfly valve position."""

    return send_command(Ser, 'R6')


# ==========================================
# Pressure measurements and control
# ==========================================

def ReadPressureButterfly(Ser):
    """Read chamber pressure from the APC."""

    return send_command(Ser, 'R5')


def PressureSetpoint(Ser, Pressurein_mtorr, GaugeFullScale_mtorr):
    """
    Set pressure setpoint.

    Pressurein_mtorr: Desired pressure in mTorr.
    GaugeFullScale_mtorr: Full-scale pressure of configured gauge.

    Converts pressure into percentage of gauge full scale.
    """

    if GaugeFullScale_mtorr <= 0:
        raise ValueError("Gauge full scale must be positive.")

    if Pressurein_mtorr < 0:
        raise ValueError("Pressure cannot be negative.")

    Setpoint = (Pressurein_mtorr / GaugeFullScale_mtorr) * 100

    if Setpoint > 100:
        raise ValueError("Pressure exceeds gauge full-scale range.")

    return send_command(Ser, f'S1{Setpoint:.2f}')

#%% Inficon Pressure Monitor 
# ==========================================
# Connect to INFICON VGC501
# ==========================================

def ConnectToVGC501():

    ports = serial.tools.list_ports.comports()

    print("Searching for INFICON VGC501...")

    for port in ports:

        Ser = None

        try:
            print(f"Checking {port.device}...")

            Ser = serial.Serial(
                port=port.device,
                baudrate=115200,
                bytesize=serial.EIGHTBITS,
                parity=serial.PARITY_NONE,
                stopbits=serial.STOPBITS_ONE,
                timeout=2
            )

            time.sleep(0.3)

            # Send identification command
            Ser.reset_input_buffer()
            Ser.write('AYT\r'.encode('ascii'))
            Ser.flush()

            # Read acknowledgment
            ACK = Ser.read_until(b'\n').decode(
                'ascii', errors='replace'
            ).strip()

            print(f"ACK: {repr(ACK)}")

            if ACK != '\x06':
                Ser.close()
                continue

            # Request identification string
            Ser.write('\x05'.encode('ascii'))
            Ser.flush()

            Response = Ser.read_until(b'\n').decode(
                'ascii', errors='replace'
            ).strip()

            print(f"Identification: {Response}")

            # Check controller identification
            if 'VGC501' in Response.upper():

                print(f"Found VGC501 on {port.device}")

                return Ser

            Ser.close()

        except (serial.SerialException, OSError) as e:

            print(f"Could not use {port.device}: {e}")

            if Ser is not None and Ser.is_open:
                Ser.close()

    raise ConnectionError(
        "Could not find INFICON VGC501."
    )

# ==========================================
# Read pressure from INFICON VGC501
# ==========================================

def ReadPressureVGC501(Ser):

    # Send pressure query
    Ser.reset_input_buffer()

    Ser.write('PR1\r'.encode('ascii'))
    Ser.flush()

    # Read acknowledgement
    ACK = Ser.read_until(b'\n')

    if b'\x06' not in ACK:
        raise ConnectionError(
            f"VGC501 did not acknowledge PR1: {ACK!r}"
        )

    # Request measurement data
    Ser.write(b'\x05')
    Ser.flush()

    # Read pressure response
    Response = Ser.read_until(b'\n').decode(
        'ascii', errors='replace'
    ).strip()

    print(f"Pressure response: {Response}")

    # Parse response
    try:

        Status, Pressure = Response.split(',', 1)

        if Status != '0':
            raise ValueError(
                f"Invalid measurement status: {Status}"
            )

        return float(Pressure)

    except (ValueError, TypeError) as e:

        raise ValueError(
            f"Could not parse VGC501 pressure response: {Response}"
        ) from e
#%% NOt yet Implemented Functions


#%% Langmuir Probe (Impedans Box Server Control)
# The Impedans Langmuir software runs a small web server (File -> Server in their program).
# Scan settings (voltage range, averaging, time resolution) are set in their software:
# these functions can only start a scan and read back the results.
LangmuirURL = "http://152.1.150.56:8000"   # IP and port shown in the Impedans Server dialog
LangmuirPollPeriod = 1.0   # s between asking the server whether a scan has finished, only needed when the start request
                           # wasn't answered (it is answered once the scan has finished). Every 0.25 s was too often
LangmuirSettleTime = 2.0   # s to wait after a scan stops running before reading it and before starting the next one:
                           # the Impedans software analyses and plots the scan then. (Raising this and the poll
                           # period to 4 and 2 s did not stop the software closing on the second scan)
LangmuirReplyWait = 60     # s to wait for the server to answer one request during scans before giving up (the request
                           # to start a scan waits up to the scan's MaxWait instead). Never cut off (_AskLangmuir)
LangmuirRetryWaits = [1, 2, 4, 8, 15]   # s to wait before each new try when the Impedans software drops a request
                                        # to start a scan: 1 s before the 2nd try, 2 s before the 3rd, ... (ScanLangmuir)

def _LangmuirWhy(e):
    """A short reason for a failed request to the Impedans server."""
    Text = str(e)
    if 'refused' in Text or '10061' in Text:
        return 'connection refused: the Impedans software or its server is not running'
    if any(Word in Text for Word in ('aborted', 'RemoteDisconnected', 'reset', '10054')):
        return 'it dropped the request: closed the connection without answering'
    if isinstance(e, requests.exceptions.ConnectTimeout):
        return 'no answer to connecting: is the address right and the PC on the network?'
    return f'{type(e).__name__}: {Text[:200]}'

def _AskLangmuir(Method, URL, Path, What, OnWait=None, ReplyWait=LangmuirReplyWait, **Args):
    """
    One request to the Impedans server (requests.request(Method, URL + Path, **Args)): returns the reply.
    What says what it was for, in the error messages.
    The request runs in a thread of its own while this waits, calling OnWait about every 0.25 s, and it is
    never cut off from this end: after ReplyWait s this raises TimeoutError but leaves the request to finish
    by itself. The Impedans software answers the request to start a scan only once the scan has finished
    (about 6.5 s), and when the old 5 s limit hung up on it the software closed. Impedans's own example
    waits as long as the answer takes.
    """
    Result = {}
    def Send():
        try:   # 5 s to connect, no limit on the answer
            Result['Reply'] = requests.request(Method, URL + Path, timeout=(5, None), **Args)
        except Exception as e:
            Result['Error'] = e
    Thread = threading.Thread(target=Send, daemon=True, name='Langmuir request')
    Start = time.time()
    Thread.start()
    while True:
        Thread.join(0.25)
        if not Thread.is_alive():
            break
        if OnWait is not None:
            OnWait()
        if time.time() - Start > ReplyWait:
            raise TimeoutError(f'the Langmuir server had not answered {What} after {ReplyWait:g} s '
                               f'(is the Impedans software still open?)')
    if 'Error' in Result:
        raise ConnectionError(f'no answer from the Langmuir server at {URL} to {What} '
                              f'({_LangmuirWhy(Result["Error"])})') from Result['Error']
    Reply = Result['Reply']
    if not Reply.ok:
        raise ConnectionError(f'the Langmuir server answered {What} with HTTP {Reply.status_code} '
                              f'{Reply.reason}: {Reply.text[:200]!r}')
    return Reply

def ConnectToLangmuir(URL=LangmuirURL):
    """Check that the Impedans server is reachable. Returns the probe's serial number."""
    try:
        r = requests.get(f"{URL}/info", timeout=5)
        r.raise_for_status()
    except requests.exceptions.RequestException as e:
        raise ConnectionError(
            f"Could not reach the Langmuir server at {URL}. Is the Impedans software open "
            f"with File -> Server turned on, and are the IP and port right?") from e
    Serial = r.json().get('serial_number')
    print(f'Connected to Langmuir probe, serial number {Serial}')
    return Serial

def ParseLangmuirData(d):
    """One scan from the server -> dict with stripped key names, Voltage/Current as
    numpy arrays and the analysis results (sent as text) as floats."""
    out = {}
    for k, v in d.items():
        k = k.strip()
        if isinstance(v, list):
            out[k] = np.asarray(v, float)
        else:
            try: out[k] = float(v)
            except (TypeError, ValueError): out[k] = v
    return out

def _LangmuirFirstCurrent(r):
    """The Current list of the first scan in a /data reply, or None if there is none."""
    try:
        return r["data"][0][0]["Current"]
    except (KeyError, IndexError, TypeError):
        return None

def _SameLangmuirCurve(a, b):
    """True if two Current lists (or arrays) are the same curve: the scan read is still the old one."""
    if a is None or b is None:
        return a is None and b is None
    try:
        return np.array_equal(np.asarray(a, float), np.asarray(b, float), equal_nan=True)
    except (TypeError, ValueError):
        return a == b

_NotRead = object()   # ScanLangmuir's OldCurrent when the caller hasn't read the last scan

def ScanLangmuir(URL=LangmuirURL, StartWait=10, MaxWait=120, OnWait=None,
                 PollPeriod=LangmuirPollPeriod, SettleTime=LangmuirSettleTime, RetryWaits=LangmuirRetryWaits,
                 OldCurrent=_NotRead):
    """Start one scan with the settings selected in the Impedans software, wait for it
    to finish and return (scan, V, I) for the first position and time point.
    scan is the ParseLangmuirData dict (Vp, Ne, EEPF_kTe, ...).
    The software answers the request to start a scan only once the scan has finished,
    so then it checks that once and waits SettleTime s for the Impedans software to
    analyse the scan before reading it (and so before any next scan starts). It asks
    whether the scan has finished every PollPeriod s only if it was still running then
    after all, or if the request was dropped but a scan started anyway.
    The software sometimes drops the request to start a scan at once without starting
    a scan (but stays open). Then, unless a scan started anyway, it tries again after
    RetryWaits[0] s, then RetryWaits[1] s, ... (len(RetryWaits) + 1 tries in all).
    OldCurrent: the Current of the scan the server holds now, to tell a new scan from
    it. Read from the server if not given (ScanAndCheckLangmuirData passes the last
    scan's, so it isn't read twice).
    OnWait(): called about every 0.25 s while it waits, also for the server's
    answers (_AskLangmuir). It may raise to stop waiting (the GUI uses it for Stop,
    RF off and the reflected-power check)."""
    def Wait(Seconds):
        End = time.time() + Seconds
        while time.time() < End:
            time.sleep(min(0.25, max(0, End - time.time())))
            if OnWait is not None:
                OnWait()

    def Ask(Method, Path, What, **Args):
        return _AskLangmuir(Method, URL, Path, What, OnWait, **Args)

    def Running(r):
        return str(r.get("scan_running")).strip().lower() == "true"

    def NewScan(r):
        return not _SameLangmuirCurve(_LangmuirFirstCurrent(r), OldCurrent)

    # Remember the current curve, so a new scan can be told apart from the old one
    if OldCurrent is _NotRead:
        OldCurrent = _LangmuirFirstCurrent(Ask('GET', '/data', 'the request for the last scan').json())

    # Start the scan, trying again while the software drops the request (see above)
    ScanWait = max(MaxWait, LangmuirReplyWait)   # these answers can wait for a whole scan
    Answered = False
    for Try in range(len(RetryWaits) + 1):
        try:
            Ask('POST', '/', 'the request to start a scan', ReplyWait=ScanWait, data={"scan": "true"})
            Answered = True
            break
        except ConnectionError as e:   # dropped. A server that has gone fails the question below too
            r = Ask('GET', '/data', 'the question whether a scan started anyway', ReplyWait=ScanWait).json()
            if Running(r) or NewScan(r):
                break                  # it did: wait for that one
            if Try == len(RetryWaits):
                raise ConnectionError(f'{e}, {Try + 1} times (it still answered the questions in between)') from e
            print(f'Langmuir: the request to start a scan was dropped, trying again in {RetryWaits[Try]:g} s')
            Wait(RetryWaits[Try])
    if Try:
        print(f'Langmuir: the scan started on try {Try + 1}')

    # Answered only once the scan has finished: check that at once, so the settle below counts from its end
    Finished = False
    if Answered:
        r = Ask('GET', '/data', 'the question whether the scan has finished').json()
        Finished = not Running(r) and NewScan(r)
        if not Finished:
            print('Langmuir: the scan had not finished when the start request was answered, waiting for it')
    if not Finished:   # wait for it to finish, asking every PollPeriod s
        Start = time.time()
        SawRunning = Answered and Running(r)
        while True:
            Wait(PollPeriod)
            r = Ask('GET', '/data', 'the question whether the scan has finished').json()
            SawRunning = SawRunning or Running(r)
            # Done once it has stopped running AND this is a new scan: without the second
            # check, a scan that hasn't started yet would hand back the previous scan's data
            if not Running(r) and (SawRunning or NewScan(r)):
                break
            Waited = time.time() - Start
            if not SawRunning and Waited > StartWait:
                raise TimeoutError(f"Langmuir scan did not start within {StartWait} s")
            if Waited > MaxWait:
                raise TimeoutError(f"Langmuir scan still running after {MaxWait} s")
    Wait(SettleTime)                                              # let it finish analysing the scan
    r = Ask('GET', '/data', 'the request for the finished scan').json()   # the scan with its analysis

    try:
        scan = ParseLangmuirData(r["data"][0][0])
    except (KeyError, IndexError, TypeError) as e:
        raise ValueError(f"Langmuir server returned no scan data: {str(r)[:200]}") from e
    V, I = scan.get("Voltage"), scan.get("Current")
    print(f"Vp = {scan.get('Vp')}  Ne = {scan.get('Ne')}  kTe = {scan.get('EEPF_kTe')}")
    return scan, V, I

def LangmuirValuesOK(scan, Keys=('Vp', 'Ne', 'EEPF_kTe')):
    """True if the analysis values exist and are physical: finite numbers, and every
    one except Vp above 0 (a failed analysis seems to come back as 0)."""
    for k in Keys:
        v = scan.get(k)
        if not isinstance(v, float) or not np.isfinite(v):
            return False
        if k != 'Vp' and v <= 0:
            return False
    return True

def _RelativeSpread(Values):
    """(max - min) / |mean|: 0.15 means the values all lie within 15% of each other."""
    Values = np.asarray(Values, float)
    with np.errstate(divide='ignore', invalid='ignore'):
        return (Values.max() - Values.min()) / abs(Values.mean())

def ScanAndCheckLangmuirData(URL=LangmuirURL, MaxScans=10, NumAgree=3, Tolerance=0.15,
                             Keys=('Vp', 'Ne', 'EEPF_kTe'), OnWait=None):
    """Scan until NumAgree scans agree with each other, because a scan is sometimes too
    messy for the analysis and has to be retaken.

    A scan counts only if LangmuirValuesOK passes. A set of scans agrees when, for every
    quantity in Keys, (max - min) / mean <= Tolerance. The scans in a set don't have to
    be back to back: any NumAgree of the good scans so far can make a set.

    Returns (Scans, Means): the agreeing scans (ParseLangmuirData dicts, each with its
    own Voltage and Current) and a dict of their mean values, which also holds the
    averaged I-V curve as 'Voltage'/'Current' when all scans share one voltage grid.
    If no set agrees within MaxScans scans it warns and returns (AllScans, None): every
    scan it took, so the raw curves can still be saved for your own analysis.
    OnWait: passed on to ScanLangmuir."""
    AllScans = []                               # every scan taken
    Good = []                                   # scans whose values exist and are physical
    for n in range(MaxScans):
        try:   # after the first, the last scan read is what the server holds: no need to read it again
            Old = {'OldCurrent': AllScans[-1].get('Current')} if AllScans else {}
            scan, V, I = ScanLangmuir(URL, OnWait=OnWait, **Old)
        except (ConnectionError, TimeoutError, ValueError) as e:   # say which scan it was
            Kind = next(K for K in (ConnectionError, TimeoutError, ValueError) if isinstance(e, K))
            raise Kind(f'scan {n+1}: {e}') from e
        AllScans.append(scan)
        if not LangmuirValuesOK(scan, Keys):
            print(f'Scan {n+1}/{MaxScans}: analysis values missing or unphysical, retaking')
            continue
        Good.append(scan)

        # Only sets that include the newest scan can be new; keep the tightest one
        Best = None
        for Others in itertools.combinations(Good[:-1], NumAgree - 1):
            Set = list(Others) + [scan]
            Worst = max(_RelativeSpread([s[k] for s in Set]) for k in Keys)
            if Worst <= Tolerance and (Best is None or Worst < Best[0]):
                Best = (Worst, Set)

        if Best is None:
            print(f'Scan {n+1}/{MaxScans}: {len(Good)} good scans, no {NumAgree} agree yet')
            continue

        Worst, Set = Best
        Means = {k: float(np.mean([s[k] for s in Set])) for k in Keys}
        Volts = [s.get('Voltage') for s in Set]
        if all(v is not None and v.shape == Volts[0].shape and np.allclose(v, Volts[0])
               for v in Volts):
            Means['Voltage'] = Volts[0]
            Means['Current'] = np.mean([s['Current'] for s in Set], axis=0)
        print(f'{NumAgree} scans agree within {Worst*100:.1f}% after {n+1} scans: '
              + ', '.join(f'{k} = {v:.4g}' for k, v in Means.items() if k in Keys))
        return Set, Means

    print(f'WARNING: no {NumAgree} Langmuir scans agreed within {Tolerance*100:.0f}% '
          f'in {MaxScans} scans ({len(Good)} had usable values)')
    return AllScans, None

def LangmuirSummary(Scans, Means):
    """What is saved from ScanAndCheckLangmuirData's (Scans, Means), the same in RunExperiment.py
    and the GUI. Returns (Values, Curves):
    Values  the columns for the data row: Langmuir_Agreed, then the mean Vp, Vf, Ne and Te of
            the agreeing scans (Te is the Impedans EEPF_kTe), NaN when none agreed
    Curves  DataFrame of the I-V curves for the file the row points to: Voltage_V, Current_Mean,
            Current_Scan1, ... (the scans that agreed; one Voltage column when they share one
            voltage grid), otherwise Voltage_Scan1_V, Current_Scan1, ... for every scan
    Scans None (the scans failed): NaN values and an empty DataFrame."""
    Values = {'Langmuir_Agreed': Means is not None, 'Langmuir_Vp_V': np.nan, 'Langmuir_Vf_V': np.nan,
              'Langmuir_Ne': np.nan, 'Langmuir_Te_eV': np.nan}
    Scans = Scans or []
    if Means is not None:
        def Mean(Key):   # mean over the agreeing scans, NaN if a scan has no number for it
            V = [s.get(Key) for s in Scans]
            return float(np.mean(V)) if all(isinstance(v, float) for v in V) else np.nan
        Values.update({'Langmuir_Vp_V': Mean('Vp'), 'Langmuir_Vf_V': Mean('Vf'),
                       'Langmuir_Ne': Mean('Ne'), 'Langmuir_Te_eV': Mean('EEPF_kTe')})
    if Means is not None and 'Voltage' in Means:
        Columns = {'Voltage_V': Means['Voltage'], 'Current_Mean': Means['Current']}
        Columns.update({f'Current_Scan{n}': s['Current'] for n, s in enumerate(Scans, 1)})
    else:
        Columns = {}
        for n, s in enumerate(Scans, 1):
            Columns[f'Voltage_Scan{n}_V'] = s.get('Voltage')
            Columns[f'Current_Scan{n}'] = s.get('Current')
    Curves = pd.DataFrame({Name: pd.Series(V, dtype=float) for Name, V in Columns.items()})
    return Values, Curves


    
# Hairpin Probe Measurments


# Delay Generator Functions 

# LIF laser diode Function

# ICCD Functions 


# Princeton Functions




# Example usage
if __name__ == "__main__":
    ports = list_com_ports()

    # if not ports:
    #     print("No COM ports found.")
    # else:
    #     print("Available COM Ports:\n")
    #     for p in ports:
    #         print(f"Port: {p['device']}")
    #         print(f"  Description: {p['description']}")
    #         print(f"  Manufacturer: {p['manufacturer']}")
    #         print(f"  Serial Number: {p['serial_number']}")
    #         print(f"  HWID: {p['hwid']}")
    #         print("-" * 40)

    if not ports:
        print("No COM ports found.")
    else:
        print("Available COM Ports:\n")
        for p in ports:
            print(f"Port: {p['device']}")
            print(f"  Description: {p['description']}")
            print(f"  Manufacturer: {p['manufacturer']}")
            print(f"  Serial Number: {p['serial_number']}")
            print(f"  HWID: {p['hwid']}")
            print("-" * 40)

#%% Hairpin Probe Stuff

import socket

def connect_hairpin():
    s = socket.socket()
    #Connect to probe
    s.connect(("127.0.0.1", 5025))
    return s
    
def take_sweep(s):
    #prime reflectometer to take a sweep
    s.sendall(b'INIT1\n')
    s.sendall(b'*TRG\n')
    
    s.sendall(b'*OPC?\n')
    s.recv(1024)

    #Extract and process frequency data
    s.sendall(b'SENS1:FREQ:DATA?\n')
    time.sleep(.3)
    freq = s.recv(200000)
    freq.decode().strip()
    freq_array = np.fromstring(freq,sep = ',')

    #Extract and process resonance data 
    s.sendall(b"CALC1:TRAC1:DATA:FDAT?\n")
    time.sleep(.3)
    s11 = s.recv(400000)
    s11.decode().strip()
    s11_array = np.fromstring(s11,sep = ',')
    s11_array = s11_array[::2]

    return freq_array, s11_array

# Close connection
#s.close()
#>>>>>>> ecc8db095c65fa4f91c27d6f7210225a459cf024
            

