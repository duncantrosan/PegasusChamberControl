# -*- coding: utf-8 -*-
"""
Created on Wed Mar 18 09:50:52 2026

@author: dptro
"""

import serial
import serial.tools.list_ports
import time
import csv
from seabreeze.spectrometers import Spectrometer, list_devices
import pyvisa
import json
import os
from datetime import datetime
import numpy as np
import re
import pandas as pd
import matplotlib.pyplot as plt
import pathlib
#%% MFC Control Functions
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
                        # A P T Vol Flow Setpoint Gas
                        if len(parts) >= 7:
                            gas = parts[-1]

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
            

