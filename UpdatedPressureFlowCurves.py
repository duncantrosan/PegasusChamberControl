# -*- coding: utf-8 -*-
"""
Created on Tue Dec  1 12:23:00 2026

@author: lab-admin
"""

import ControlFunctions as ConF
import pandas as pd
import numpy as np
import re
import time

# Set Up experiment
ValvePositions = [100,90,80,70,60,50,40,30,20,19.5,19,18.5,18,17.5,17,16.5,16,15.5,15,14.5,14,13.5,13,12.5,12,11.5,11,10.5,10,9.5,9,8.5,8,7.5,7,6.5,6,5.5,5,4.5,4,4,3.5,3,2.5,2,1.5,1,0.5]
#ValvePositions = [100,90,80]
MassFlowRates = [5,10,15,20]
OutputFile = 'output_ArgonFull_Updated.csv'
SettleTime = 10      # s to wait after moving the valve before reading pressure
FlowSettleTime = 10  # s to wait after turning the gas on
PumpOutTime = 30     # s to wait with the gas off before opening the valve


def ToNumber(Response):
    """Pull the first number out of a controller reply, e.g. 'P+1.23E-01' -> 0.123"""
    Match = re.search(r'[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?', str(Response))
    return float(Match.group()) if Match else np.nan


# Connect To MFCS
found_devices, FoundPort = ConF.FindMFCs()
AlicatSer = ConF.ConnectToMFCs(FoundPort)
MFCAddress = found_devices[0]['address']   # change if you want a different MFC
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

try:
    # Start with the valve fully open
    ConF.SetValvePosition(ButterflySer, 100)

    for Flow in MassFlowRates:
        # Turn the gas on and let it settle
        print(f'\n===== Flow rate {Flow} =====')
        ConF.SetGasFlow(AlicatSer, MFCAddress, Flow)
        time.sleep(FlowSettleTime)

        # Make Pressure Flow Curve: step the valve closed, read pressure at each position
        for Valve in ValvePositions:
            ConF.SetValvePosition(ButterflySer, Valve)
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
        ConF.SetValvePosition(ButterflySer, 100)
        time.sleep(PumpOutTime)
        ConF.SetValvePosition(ButterflySer, 100)

finally:
    # Runs even if there is an error or you stop the script:
    # gas off, valve open, Close Serial Ports
    ConF.SetGasFlow(AlicatSer, MFCAddress, 0)
    ConF.SetValvePosition(ButterflySer, 100)
    AlicatSer.close()
    ButterflySer.close()
    VGCSer.close()
    print(f'\nDone. {len(Data)} points saved to {OutputFile}')