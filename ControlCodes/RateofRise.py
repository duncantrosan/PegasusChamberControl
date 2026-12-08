# -*- coding: utf-8 -*-
"""
Created on Wed Dec  2 13:22:37 2026

@author: lab-admin
"""

# -*- coding: utf-8 -*-
"""
Rate-of-rise logger.

Reads the triple gauge (INFICON VGC501) and the butterfly-valve pressure
from the moment you press Enter until you press Enter again, saving time and
pressure after every point. It does not touch the gas or the valve: set those
by hand before starting.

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
import numpy as np
import csv
import re
import threading
import time

# Set Up experiment
OutputFile = ConF.DataFolder / time.strftime('output_RateOfRiseWithLangmuir__%Y%m%d_%H%M%S.csv')  # timestamped so runs never overwrite
SampleTime = 1  # s between readings
OutputFile.parent.mkdir(exist_ok=True)   # DataFrames isn't in git, so a fresh copy won't have it


def ToNumber(Response):
    """Pull the first number out of a controller reply, e.g. 'P+1.23E-01' -> 0.123"""
    Match = re.search(r'[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?', str(Response))
    return float(Match.group()) if Match else np.nan


def ReadPressures():
    """Read both gauges. A failed read is saved as NaN instead of stopping the run."""
    try:
        TriplePressure = ConF.ReadPressureVGC501(VGCSer)
    except Exception as e:
        print(f'Triple gauge read failed: {e}')
        TriplePressure = np.nan
    try:
        ButterflyPressure = 100*ToNumber(ConF.ReadPressureButterfly(ButterflySer))
    except Exception as e:
        print(f'Butterfly read failed: {e}')
        ButterflyPressure = np.nan
    return TriplePressure, ButterflyPressure


def LogPressures(StopEvent, Data):
    """Runs in the background: read, save, wait, until StopEvent is set."""
    StartTime = time.monotonic()
    NextSample = StartTime
    with open(OutputFile, 'w', newline='') as File:
        Writer = csv.writer(File)
        Writer.writerow(['Time', 'ElapsedTime_s', 'Pressure_TripleGauge', 'Pressure_Butterfly_mTorr'])
        while not StopEvent.is_set():
            Elapsed = time.monotonic() - StartTime
            TriplePressure, ButterflyPressure = ReadPressures()
            Row = [time.strftime('%Y-%m-%d %H:%M:%S'), round(Elapsed, 2), TriplePressure, ButterflyPressure]

            # SaveData (after every point so nothing is lost if the run stops early)
            Writer.writerow(Row)
            File.flush()
            Data.append(Row)
            print(Row)

            NextSample += SampleTime
            StopEvent.wait(max(0, NextSample - time.monotonic()))


# Connect to Butterfly Valve (for its pressure reading) and Triple Gauge
ButterflySer = ConF.ConnectToButterfly()
VGCSer = ConF.ConnectToVGC501()
print('Connected to butterfly valve and triple gauge')

Data = []
StopEvent = threading.Event()
Logger = threading.Thread(target=LogPressures, args=(StopEvent, Data), daemon=True)

try:
    input('\nSet up the chamber, then press Enter to START logging...')
    Logger.start()
    input(f'Logging every {SampleTime} s to {OutputFile}. Press Enter to STOP...\n')

finally:
    # Runs even if there is an error or you stop the script: stop logging, close serial ports
    StopEvent.set()
    if Logger.is_alive():
        Logger.join()
    ButterflySer.close()
    VGCSer.close()
    print(f'\nDone. {len(Data)} points saved to {OutputFile}')

# Rate of rise: straight-line fit of pressure vs time for each gauge
if len(Data) >= 2:
    Times = np.array([Row[1] for Row in Data])
    for Name, Col in [('Triple gauge', 2), ('Butterfly (mTorr)', 3)]:
        P = np.array([ToNumber(Row[Col]) for Row in Data])
        Good = ~np.isnan(P)
        if Good.sum() >= 2:
            Slope = np.polyfit(Times[Good], P[Good], 1)[0]
            Rise = P[Good][-1] - P[Good][0]
            Span = Times[Good][-1] - Times[Good][0]
            print(f'{Name}: rose {Rise:.4g} over {Span:.0f} s, '
                  f'fit slope {Slope:.4g} per s ({Slope*60:.4g} per min)')