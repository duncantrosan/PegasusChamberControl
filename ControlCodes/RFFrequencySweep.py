# -*- coding: utf-8 -*-
"""
RF frequency sweep on the power amplifier.

Cut-down version of the sweep in OldCodesforReference/ArgonNitrogenReflectionCoefficeint.py:
it only drives the PA (no gas, pressure or spectrometer control), so set the gas
and pressure by hand before starting.

1. Finds the PA with InitializePa and turns RF on at SparkFrequency / SparkPower,
   then asks if the plasma is on. Any answer but y turns RF off and stops.
2. Sets the sweep power, then steps the frequency from StartFrequency to
   StopFrequency. At each step it waits DwellTime, reads STAT ReadsPerStep
   times and saves every number STAT reports (forward and reflected power,
   temperatures, voltages, ...), one row per read.
3. Turns RF off and closes the PA port at the end, on an error, or on Ctrl+C.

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
import InitializePa as PA
import pandas as pd
import time

# Set Up experiment
StartFrequency = 2400    # MHz, whole numbers like the old sweeps
StopFrequency = 2440     # MHz, included in the sweep
StepFrequency = 2        # MHz
Power = 50               # W delivered power during the sweep (sent as 'pow del')
DwellTime = 0.2          # s to wait after each frequency change before reading
ReadsPerStep = 3         # STAT reads saved at each frequency (each read takes about 0.4 s)
MaxReflectedPower = 100  # W: above this RF is turned off and the sweep stops
SparkFrequency = 2286    # MHz: RF is turned on here first to light the plasma
SparkPower = 10         # W forward power used to light the plasma
OutputFile = ConF.DataFolder / time.strftime('output_RFSweep_%Y%m%d_%H%M%S.csv')  # timestamped so runs never overwrite
OutputFile.parent.mkdir(exist_ok=True)   # DataFrames isn't in git, so a fresh copy won't have it

Frequencies = range(StartFrequency, StopFrequency + 1, StepFrequency)


def ReadStat():
    """One STAT read as {name: number}, e.g. {'Forward W': 45.0, 'Reverse W': 3.1, ...}"""
    PA.clear_read_buffer()   # throw away leftover replies so this is a fresh STAT
    Text = PA.singlestat()
    if not Text:
        return {}
    Stat = PA.ParseStat(Text)
    return {Name: Item['value'] for Name, Item in Stat.items()
            if isinstance(Item, dict) and 'value' in Item}


# Connect to the PA (finds every PA and selects them all; the values it returns aren't needed here)
PA.InitilizePAs()
if not PA.paList:
    raise SystemExit('No PA found: check the USB cable and 24 V supply.')

Data = []
try:
    # Light the plasma: same steps as PA.SparkPlasmaOnlyPA
    PA.sendCommand(f'pow for {SparkPower}')
    PA.sendCommand(f'freq {SparkFrequency}')
    PA.rfOn()
    PA.sendCommand('stat')
    Answer = input(f'\nRF is on at {SparkFrequency} MHz. Is the plasma on? '
                   'y = start the sweep, anything else = RF off and stop: ')
    if Answer.strip().lower() not in ('y', 'yes'):
        raise SystemExit('Sweep not started.')

    # Sweep
    PA.sendCommand(f'pow del {Power}')
    time.sleep(0.5)
    for Freq in Frequencies:
        PA.sendCommand(f'freq {Freq}')
        time.sleep(DwellTime)

        for Read in range(1, ReadsPerStep + 1):
            Stat = ReadStat()
            Data.append({
                'Time': time.strftime('%Y-%m-%d %H:%M:%S'),
                'Frequency_MHz': Freq,
                'DeliveredPowerSetpoint_W': Power,
                'Read': Read,
                **Stat,
            })
            print(f"{Freq} MHz, read {Read}: forward {Stat.get('Forward W')} W, "
                  f"reflected {Stat.get('Reverse W')} W")

            # SaveData (after every read so nothing is lost if the run stops early)
            pd.DataFrame(Data).to_csv(OutputFile, index=False)

            if Stat.get('Reverse W', 0) > MaxReflectedPower:
                raise SystemExit(f"Reflected power {Stat['Reverse W']} W is above "
                                 f"{MaxReflectedPower} W: sweep stopped.")

finally:
    # Runs even if there is an error or you stop the script: RF off, close the PA port
    try:
        PA.rfOff()
    finally:
        PA.ClosePAs()
        print(f'\nDone. {len(Data)} reads saved to {OutputFile}' if Data else '\nDone. No data saved.')
