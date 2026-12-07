# -*- coding: utf-8 -*-
"""
Created on Tue Dec  1 12:23:00 2026

@author: lab-admin
"""

import pathlib
import sys

# Main directory = the folder above ControlCodes. Putting it on the path lets this
# script import ControlFunctions and InitializePa no matter where it is run from.
MainFolder = pathlib.Path(__file__).resolve().parents[1]
if str(MainFolder) not in sys.path:
    sys.path.insert(0, str(MainFolder))

import ControlFunctions as ConF
import pandas as pd
import numpy as np
import re
import time

# Set Up experiment
ValvePositions = [100,90,80,70,60,50,40,30,20,10,9.5,9,8.5,8,7.5,7,6.5,6,5.5,5,4.5,4,4,3.5,3,2.5,2,1.5,1,0.5]
#ValvePositions = [100,90,80]
MassFlowRates = [5,10,15,20]
OutputFile = ConF.DataFolder / time.strftime('output_ArgonFull_%Y%m%d_%H%M%S.csv')  # timestamped so runs never overwrite
OutputFile.parent.mkdir(exist_ok=True)   # DataFrames isn't in git, so a fresh copy won't have it
SettleTime = 10      # s to wait after moving the valve before reading pressure
FlowSettleTime = 10  # s to wait after turning the gas on
PumpOutTime = 30     # s to wait with the gas off before opening the valve
TurboSafePressure = 200  # mTorr: above this the valve is opened in steps so the turbo doesn't get a slug of gas
OpenStep = 0.5           # % opened per step while above TurboSafePressure
OpenStepWait = 5         # s to wait after each step


def ToNumber(Response):
    """Pull the first number out of a controller reply, e.g. 'P+1.23E-01' -> 0.123"""
    Match = re.search(r'[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?', str(Response))
    return float(Match.group()) if Match else np.nan


def ReadButterflyPressure(ButterflySer):
    """Butterfly gauge in mTorr, NaN if the read fails."""
    try:
        return 100*ToNumber(ConF.ReadPressureButterfly(ButterflySer))
    except Exception as e:
        print(f'Butterfly read failed: {e}')
        return np.nan


def OpenValveSafely(ButterflySer, StartValve):
    """
    Open the butterfly valve to 100 % without dumping a slug of gas into the turbo.
    While the chamber is above TurboSafePressure (or the gauge can't be read) it
    opens OpenStep at a time from StartValve and waits OpenStepWait, up to 10 % open.
    Past 10 % the curves show the pressure is low, so it then opens fully.
    """
    Valve = max(StartValve, 0.5)   # never below the 0.5 % hard stop
    Pressure = ReadButterflyPressure(ButterflySer)
    while Valve < 10 and not Pressure <= TurboSafePressure:   # 'not <=' so a failed (NaN) read also steps
        Valve = min(Valve + OpenStep, 10)
        print(f'Chamber at {Pressure:.0f} mTorr: opening valve in steps, now {Valve:.1f} %')
        ConF.SetValvePosition(ButterflySer, Valve)
        time.sleep(OpenStepWait)
        Pressure = ReadButterflyPressure(ButterflySer)
    ConF.SetValvePosition(ButterflySer, 100)
    return 100


# Connect To MFCS
found_devices, FoundPort = ConF.FindMFCs()
AlicatSer = ConF.ConnectToMFCs(FoundPort)
MFCAddress = found_devices[1]['address']   # change if you want a different MFC
print(f'Alicat MFCs found on COM port {FoundPort}')
print(f'Found Devices at {found_devices}')
print(f'Using MFC at address {MFCAddress}')

# Connect to Butterfly Valve
ButterflySer = ConF.ConnectToButterfly()
print('Checking Butterfly Valve Connection...')
print('')

# Connect to Triple Gauge (INFICON VGC501)
VGCSer = ConF.ConnectToVGC501()

Data = []
CurrentValve = 0.5   # last position sent; unknown at the start, so assume nearly closed (only matters above TurboSafePressure)

try:
    # Start with the valve fully open (in steps if the chamber is above TurboSafePressure)
    CurrentValve = OpenValveSafely(ButterflySer, CurrentValve)

    for Flow in MassFlowRates:
        # Turn the gas on and let it settle
        print(f'\n===== Flow rate {Flow} =====')
        ConF.SetGasFlow(AlicatSer, MFCAddress, Flow)
        time.sleep(FlowSettleTime)

        # Make Pressure Flow Curve: step the valve closed, read pressure at each position
        for Valve in ValvePositions:
            ConF.SetValvePosition(ButterflySer, Valve)
            CurrentValve = Valve
            time.sleep(SettleTime)

            # Read Pressure from Tripleguage and Butterflyvalve
            try:
                TriplePressure = ConF.ReadPressureVGC501(VGCSer)
            except (ValueError, ConnectionError) as e:
                print(f'Triple gauge read failed: {e}')
                TriplePressure = np.nan
            
            ButterflyPressure = 100*ToNumber(ConF.ReadPressureButterfly(ButterflySer))
            Data.append({
                'Time': time.strftime('%H:%M:%S'),
                'FlowSetpoint': Flow,
                'MeasuredFlow': ConF.ReadGasFlow(AlicatSer, MFCAddress),
                'ValvePosition': Valve,
                'Pressure_TripleGauge': TriplePressure,
                'Pressure_Butterfly_mTorr': ButterflyPressure,
            })
            print(Data[-1])

            # SaveData (after every point so nothing is lost if the run stops early)
            pd.DataFrame(Data).to_csv(OutputFile, index=False)

        # Valve is at its smallest value: gas off, wait, then open the valve
        print(f'Curve done. Gas off, waiting {PumpOutTime} s before opening valve...')
        ConF.SetGasFlow(AlicatSer, MFCAddress, 0)
        time.sleep(PumpOutTime)
        ConF.SetGasFlow(AlicatSer, MFCAddress, 5)
        time.sleep(PumpOutTime)
        CurrentValve = OpenValveSafely(ButterflySer, CurrentValve)

finally:
    # Runs even if there is an error or you stop the script:
    # gas off, valve open (in steps if the chamber is above TurboSafePressure), Close Serial Ports
    ConF.SetGasFlow(AlicatSer, MFCAddress, 0)
    try:
        OpenValveSafely(ButterflySer, CurrentValve)
    finally:
        AlicatSer.close()
        ButterflySer.close()
        VGCSer.close()
        print(f'\nDone. {len(Data)} points saved to {OutputFile}')