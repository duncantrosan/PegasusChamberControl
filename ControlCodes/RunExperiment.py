# -*- coding: utf-8 -*-
"""
Experiment framework (the finished version of the pseudocode in ExperimentCode.py).

Steps the chamber through every flow, pressure, gas mix, power and frequency in
the User Inputs, and at every setting saves one row per measurement with:
    the run           RunID, <ExperimentName>_<date>_<time>: the same in every row of the run,
                      so runs can be told apart once their files are combined or appended
    the settings      flow, pressure set point, gas mix, power, frequency, repeat
    always measured   each MFC's flow, butterfly pressure, valve position, and the
                      PA forward / reflected power and reflection coefficient
    the diagnostics   whichever are in Diagnostics, a few columns each. Big data
                      (a spectrum) goes in its own file and the row keeps its path
                      from the main folder.
Rows go to DataFiles/<ExperimentName>_<date>_<time>/ExperimentData.csv, saved after every row,
also with DataFrameToAppend: then at the end it asks whether to add them to that file now.

Spectrometer (Ocean Optics OES, as in LAS_OES_Experiment_Plasma_Interuption.py): before the
plasma is lit, a background at every integration time it may use. Then at every row, with
SearchIntegrationTime, a quick spectrum picks the integration time that puts the highest peak
near TargetCounts, the averaged spectrum is taken at it and saved in Spectra/ with that
integration time's background subtracted too.

Langmuir probe (Impedans software over Ethernet, ConF.ScanAndCheckLangmuirData): at every row it
scans until LangmuirScansToAgree scans agree within LangmuirTolerance. Their mean Vp, Vf, Ne and
Te go in the row; the I-V curves (the mean and each scan) go in Langmuir/ and the row keeps that
file's path from the main folder. The scan settings are the ones selected in the Impedans software.

Hairpin probe (Copper Mountain reflectometer, ConF.connect_hairpin and ConF.take_sweep): before the
plasma is lit, one reference sweep (plasma off). Then one sweep at every row, read from the RVNA software
over its socket server. The sweep (S11 at each frequency) goes in Hairpin/ and the row keeps that file's
path, the lowest S11, the frequency it is at, and the reference's path. The frequency range is
HairpinStart_MHz to HairpinStop_MHz. The points and S11 format are the ones selected in RVNA: don't change
them during a run, or the reference won't match.

Safety
    - The inputs are checked before any hardware is touched: every pressure must
      be reachable on the pressure-flow curves at every flow.
    - The pressure is set with ConF.SetButterflyPressureFromData: above 200 mTorr
      the valve opens in steps so the turbo never gets a slug of gas.
    - It stops if the reflected power goes above MaxReflectedPower.
    - At the end, on an error or on Ctrl+C: RF off, gas off, valve opened (in
      steps above 200 mTorr), every port closed.

To add a diagnostic, e.g. 'RGA'. The TripleGauge is the simplest one to
copy: every place 'TripleGauge' or VGCSer appears (Ctrl+F) is a place the new one goes.
    1. add 'RGA' to SUPPORTED_DIAGNOSTICS
    2. write MeasureRGA(), returning {column name: value}. A few numbers
       go straight in the row (like MeasureTripleGauge); a whole trace goes in its
       own file and the row keeps its path (like MeasureSpectrum)
    3. connect to it under 'Connect: diagnostics':
           if 'RGA' in Diagnostics:
               RGASer = ...
       and add RGASer to the line AlicatSer = ButterflySer = VGCSer = Spec = HairpinSer = None
       and to the list of ports ShutDown closes
    4. add to MeasureAndSave:
           if 'RGA' in Diagnostics:
               Row.update(MeasureRGA())
    5. put 'RGA' in Diagnostics (User Inputs) to use it

Only uses functions that are already in ControlFunctions.py and InitializePa.py.
Run with F5 in Spyder.

@author: dptro
"""

import os
import pathlib
import sys

# Main directory = the folder above ControlCodes. Putting it on the path lets this
# script import ControlFunctions and InitializePa no matter where it is run from.
MainFolder = pathlib.Path(__file__).resolve().parents[1]
if str(MainFolder) not in sys.path:
    sys.path.insert(0, str(MainFolder))

import time

import numpy as np
import pandas as pd

import ControlFunctions as ConF
import InitializePa as PA

#%% User Inputs
FlowRates = [20]                   # sccm, total flow (Gas1 + Gas2)
Pressures = [200, 100]             # mTorr, as read by the butterfly gauge
Gas1 = 'Argon'                     # main gas: 'Argon', 'Nitrogen' or 'Oxygen'
Gas2 = 'Nitrogen'                  # gas mixed in, or None for Gas1 only
Gas2Percents = [0, 0.2, 0.4]       # % of the total flow that is Gas2 (0.2 means 0.2 %). [0] if Gas2 is None
Powers = [20, 30, 40, 50]          # W delivered (sent as 'pow del')
Frequencies = [2450, 2400, 2350]   # MHz
NData = 3                          # measurements (rows) at every setting

# Diagnostics run at every setting: add or remove names to match what is in the chamber.
# Written so far: 'Spectrometer' (Ocean Optics), 'TripleGauge' (INFICON VGC501), 'Langmuir' (Impedans),
# 'HairpinProbe' (Copper Mountain reflectometer)
Diagnostics = ['Spectrometer']

# Spectrometer (Ocean Optics, when 'Spectrometer' is in Diagnostics)
SpectraToAverage = 3               # spectra averaged into each saved spectrum
IntegrationTime_us = 30000         # µs: used at every setting if SearchIntegrationTime is False,
                                   # otherwise only the first guess of the search
SearchIntegrationTime = True       # True: at every setting, pick the integration time that puts the highest
                                   # peak near TargetCounts (as in LAS_OES_Experiment_Plasma_Interuption.py)
TargetCounts = 120000              # counts the highest peak is aimed at (it saturates near 200000)
IntegrationTimeMin_us = 10000      # µs: the search picks from Min to Max in steps of Step. A background
IntegrationTimeMax_us = 100000     # (plasma off) is taken at each of them before the plasma is lit,
IntegrationTimeStep_us = 5000      # so fewer steps = a shorter wait at the start

# Langmuir probe (Impedans, when 'Langmuir' is in Diagnostics). The scan settings (voltage range,
# averaging) are whatever is selected in the Impedans software, and File -> Server must be on there
LangmuirURL = ConF.LangmuirURL     # the IP address and port: set LangmuirURL in ControlFunctions.py (the GUI uses it too)
LangmuirScansToAgree = 3           # scans whose Vp, Ne and Te must agree with each other
LangmuirTolerance = 0.15           # how close: 0.15 = all within 15 % of each other
LangmuirMaxScans = 10              # scans before giving up: the row then gets NaN, the curves are still saved

# Hairpin probe (reflectometer, when 'HairpinProbe' is in Diagnostics). RVNA must be open on this computer with
# its Socket server on (System > Misc Settings > Network Setup, port 5025). The points and S11 format (Log Mag
# for dB) are whatever is selected in RVNA
HairpinStart_MHz = None            # MHz: stimulus range of every sweep, e.g. 2000 to 4000 (the R140 does 85 to 14000).
HairpinStop_MHz = None             # Both None: the range selected in RVNA. RVNA keeps the new range after the run
HairpinTimeout = 10                # s to wait for each reply from RVNA before the sweep counts as failed

# RF
SparkFrequency = 2414              # MHz: RF goes on here first to light the plasma
SparkPower = 100                   # W forward, to light the plasma
MaxReflectedPower = 140            # W: above this the experiment stops and RF goes off

# Waits
GasSettleTime = 10                 # s after changing the gas, before setting the pressure
RFSettleTime = 0.5                 # s after changing power or frequency, before measuring

# Pressure-flow curves for Gas1 (the pressure control reads the Gas1 MFC)
CurveFile = ConF.ARGON_CURVE_FILE

# Output: DataFiles/<ExperimentName>_<date>_<time>/ExperimentData.csv in the main folder, spectra in its
# Spectra folder. The rows keep each spectrum's path from the main folder. Every row of a run starts with
# its RunID, <ExperimentName>_<date>_<time>: the same for the whole run, appended or not.
ExperimentName = 'OES_Experiment'  # name of the folder: letters, numbers, - and _
AddDateToFolderName = True         # False: DataFiles/<ExperimentName> (stops if it already has data, nothing is overwritten)
# To add this run's rows to an earlier run's file (or MainFolder / 'MasterDataFrame.csv') too, give it, e.g.
# MainFolder / 'DataFiles' / 'OES_Experiment_20261210_140000' / 'ExperimentData.csv'.
# The run still saves everything in its own folder (rows, spectra, Langmuir curves, Notes.txt), and when it
# has ended it asks 'Append ... now?': y adds its rows after the ones in that file, RunID first
DataFrameToAppend = None
Notes = ''                         # what is in the chamber etc. Saved in Notes.txt next to the data


#%% Check the inputs (no hardware is touched yet)
ALICAT_GAS_NAMES = {'Argon': 'Ar', 'Nitrogen': 'N2', 'Oxygen': 'O2'}   # gas -> name the Alicat reports
SUPPORTED_DIAGNOSTICS = ['Spectrometer', 'TripleGauge', 'Langmuir', 'HairpinProbe']   # still to write: 'RGA', 'TDLAS'
DATA_FILES_FOLDER = MainFolder / 'DataFiles'              # every run gets a folder in here
SATURATION_COUNTS = 0.9 * 200000   # a spectrum peak at or above this is saturated (as ConF.TakeSpectra)

for Name in Diagnostics:
    if Name not in SUPPORTED_DIAGNOSTICS:
        raise ValueError(f"No diagnostic called '{Name}'. Written so far: {SUPPORTED_DIAGNOSTICS}")
if (not ExperimentName or ExperimentName != ExperimentName.strip()
        or any(Character in ExperimentName for Character in '<>:"/\\|?*')):
    raise ValueError(f"ExperimentName '{ExperimentName}' can't be a folder name: use letters, numbers, - and _")
if not AddDateToFolderName and (DATA_FILES_FOLDER / ExperimentName / 'ExperimentData.csv').exists():
    raise ValueError(f'DataFiles/{ExperimentName} already has an ExperimentData.csv: change ExperimentName, set '
                     'AddDateToFolderName = True (to add this run to that file, also set DataFrameToAppend to it)')
if DataFrameToAppend is not None and not pathlib.Path(DataFrameToAppend).exists():
    raise ValueError(f'DataFrameToAppend: {DataFrameToAppend} is not there')
if 'Langmuir' in Diagnostics and not (
        LangmuirScansToAgree >= 2 and LangmuirMaxScans >= LangmuirScansToAgree and LangmuirTolerance > 0):
    raise ValueError('Langmuir: needs LangmuirScansToAgree >= 2, LangmuirMaxScans >= LangmuirScansToAgree '
                     'and LangmuirTolerance > 0')
if 'HairpinProbe' in Diagnostics and (HairpinStart_MHz, HairpinStop_MHz) != (None, None) and (
        None in (HairpinStart_MHz, HairpinStop_MHz) or not 0 < HairpinStart_MHz < HairpinStop_MHz):
    raise ValueError('Hairpin probe: needs 0 < HairpinStart_MHz < HairpinStop_MHz, or both None')

# Integration times: the ones the search picks from, or just IntegrationTime_us
if SearchIntegrationTime:
    if not 0 < IntegrationTimeMin_us <= IntegrationTimeMax_us or IntegrationTimeStep_us <= 0:
        raise ValueError('Integration time search: needs 0 < IntegrationTimeMin_us <= IntegrationTimeMax_us '
                         'and IntegrationTimeStep_us > 0')
    if not 0 < TargetCounts < SATURATION_COUNTS:
        raise ValueError(f'TargetCounts must be between 0 and {SATURATION_COUNTS:.0f} (saturated)')
    IntegrationTimes = list(range(int(IntegrationTimeMin_us), int(IntegrationTimeMax_us) + 1, int(IntegrationTimeStep_us)))
else:
    IntegrationTimes = [int(IntegrationTime_us)]
for Gas in [Gas1, Gas2]:
    if Gas is not None and Gas not in ALICAT_GAS_NAMES:
        raise ValueError(f"Unknown gas '{Gas}': add it to ALICAT_GAS_NAMES")
if Gas2 is None and any(Gas2Percents):
    raise ValueError('Gas2 is None, so Gas2Percents must be [0]')

# Can the butterfly valve reach every pressure at every flow? The pressure control
# reads the Gas1 MFC, so this uses the Gas1 part of the flow. FindValvePosition
# raises with the reason if not, so a run can't stop halfway on an unreachable pressure.
Curves = ConF.LoadPressureFlowCurves(CurveFile)
for Flow in FlowRates:
    for Gas2Percent in Gas2Percents:
        for Pressure in Pressures:
            ConF.FindValvePosition(Curves, Flow * (100 - Gas2Percent) / 100, Pressure)

NRows = len(FlowRates) * len(Pressures) * len(Gas2Percents) * len(Powers) * len(Frequencies) * NData
print(f'Inputs OK: {NRows} rows to measure')
if 'Spectrometer' in Diagnostics:
    print(f'Spectrometer: integration time ' + (f'searched for {TargetCounts:.0f} counts among {len(IntegrationTimes)} '
          f'times, {IntegrationTimes[0]}-{IntegrationTimes[-1]} us' if SearchIntegrationTime
          else f'{IntegrationTimes[0]} us') + f', {SpectraToAverage} spectra averaged')


#%% Measurements: each returns {column name: value} for the row
# They use the devices connected further down (AlicatSer, ButterflySer, Spec, VGCSer, HairpinSer).

def MeasureGasAndPressure():
    """Always measured: each MFC's flow, the butterfly gauge and the valve position."""
    Row = {}
    for Gas, Address in MFCAddresses.items():
        Flow = ConF.ReadGasFlow(AlicatSer, Address)    # a number, or the raw reply if the read failed
        Row[f'{Gas}_Flow_sccm'] = Flow if isinstance(Flow, float) else np.nan
    Row['Pressure_Butterfly_mTorr'] = ConF.ReadButterflyPressure_mTorr(ButterflySer, NReads=3)
    Row['ValvePosition_percent'] = Valve               # where the pressure control put it
    return Row


def ReadStat():
    """One PA STAT read as {name: number}, e.g. {'Forward W': 45.0, 'Reverse W': 3.1, 'THERM3': 31.0}."""
    PA.clear_read_buffer()   # throw away leftover replies so this is a fresh STAT
    Text = PA.singlestat()
    if not Text:
        return {}
    return {Name: Item['value'] for Name, Item in PA.ParseStat(Text).items()
            if isinstance(Item, dict) and 'value' in Item}


def MeasureRF():
    """Always measured: PA forward and reflected power, reflection coefficient
    sqrt(reflected / forward) and the PA temperature (THERM3)."""
    Stat = ReadStat()
    if 'Forward W' not in Stat or 'Reverse W' not in Stat:
        Stat = ReadStat()   # once more: a STAT reply is sometimes cut short
    if 'Forward W' not in Stat or 'Reverse W' not in Stat:
        raise ConnectionError('No forward / reflected power from the PA (two STAT reads failed).')
    Forward, Reflected = Stat['Forward W'], Stat['Reverse W']
    return {'Forward_W': Forward,
            'Reflected_W': Reflected,
            'Delivered_W': Forward - Reflected,
            'ReflectionCoefficient': np.sqrt(Reflected / Forward) if Forward > 0 else np.nan,
            'PATemperature_C': Stat.get('THERM3', np.nan)}


def FindIntegrationTime():
    """
    The integration time for this setting (SearchIntegrationTime): a quick spectrum at the last time
    used, scaled so its highest peak would sit at TargetCounts, then the nearest of IntegrationTimes
    (each has a background). As in LAS_OES_Experiment_Plasma_Interuption.py, but it starts from the
    last time, so repeats at one setting need no change, and a saturated spectrum is tried again at
    the shorter time (a saturated peak reads low, so one scaling can still be too long).
    """
    global LastIntegrationTime
    Time = LastIntegrationTime
    for Try in range(3):
        _, Intensity, _ = ConF.TakeSpectra(Spec, Time)
        Peak = float(np.max(Intensity))
        Ideal = Time * TargetCounts / Peak if Peak > 0 else IntegrationTimes[-1]
        Best = min(IntegrationTimes, key=lambda T: abs(T - Ideal))
        Done = Peak < SATURATION_COUNTS or Best >= Time   # not saturated, or already the shortest it can go
        Time = Best
        if Done:
            break
    LastIntegrationTime = Time
    return Time


def SettingsFileName(Prefix, Row):
    """'<Prefix>_0012_20sccm_100mTorr_0.2pctN2_30W_2450MHz_r1.csv', e.g. Prefix 'Spectrum': the point first
    so they sort in run order."""
    Gas2Text = f"_{Row['Gas2_Percent']:g}pct{ALICAT_GAS_NAMES[Gas2]}" if Gas2 is not None else ''
    return (f"{Prefix}_{Row['Point']:04d}_{Row['Flow_sccm']:g}sccm_{Row['PressureSetpoint_mTorr']:g}mTorr{Gas2Text}_"
            f"{Row['Power_W']:g}W_{Row['Frequency_MHz']:g}MHz_r{Row['Repeat']}.csv")


def FromMainFolder(File):
    """A file's path from the main folder, e.g. 'DataFiles/OES_Experiment_20261210_140000/Spectra/...csv'
    (the whole path if it is outside the main folder)."""
    File = pathlib.Path(File).resolve()
    return (File.relative_to(MainFolder) if File.is_relative_to(MainFolder) else File).as_posix()


def MeasureSpectrum(Row):
    """Diagnostic 'Spectrometer': Ocean Optics spectrum (average of SpectraToAverage) at the integration
    time found for this setting (or IntegrationTime_us), saved in Spectra/ with the background of that
    integration time subtracted too. The row keeps the file's path from the main folder."""
    Time = FindIntegrationTime() if SearchIntegrationTime else IntegrationTimes[0]
    Wavelength, Intensity = ConF.TakeAveragedData(Spec, Time, SpectraToAverage)
    File = SpectraFolder / SettingsFileName('Spectrum', Row)
    pd.DataFrame({'Wavelength_nm': Wavelength,
                  'Intensity_counts': Intensity,
                  'BackgroundSubtracted_counts': Intensity - Backgrounds[Time]}).to_csv(File, index=False)
    MaxCounts = float(np.max(Intensity))
    return {'Spectrum_File': FromMainFolder(File),
            'Spectrum_IntegrationTime_us': Time,
            'Spectrum_MaxCounts': MaxCounts,
            'Spectrum_Saturated': MaxCounts >= SATURATION_COUNTS,
            'Spectrum_Background_File': FromMainFolder(BackgroundFile)}


def MeasureTripleGauge():
    """Diagnostic 'TripleGauge': INFICON VGC501 pressure, in the unit the gauge is set to (NaN if the read fails)."""
    try:
        return {'Pressure_TripleGauge': ConF.ReadPressureVGC501(VGCSer)}
    except Exception as e:
        print(f'Triple gauge read failed: {e}')
        return {'Pressure_TripleGauge': np.nan}


def MeasureLangmuir(Row):
    """
    Diagnostic 'Langmuir': scans until LangmuirScansToAgree scans agree (ConF.ScanAndCheckLangmuirData).
    The row gets their mean Vp, Vf, Ne and Te (the Impedans software's own analysis; Te is its EEPF_kTe)
    and the path, from the main folder, of the CSV in Langmuir/ with the I-V curves:
        Voltage_V, Current_Mean, Current_Scan1, Current_Scan2, ...   (the scans that agreed)
    If no scans agree, the values are NaN and Langmuir_Agreed is False, but every scan's curve is still
    saved (Voltage_Scan1_V, Current_Scan1, ...) for your own analysis. If the server can't be reached the
    row gets NaN and no file, and the experiment goes on.
    """
    try:
        Scans, Means = ConF.ScanAndCheckLangmuirData(LangmuirURL, MaxScans=LangmuirMaxScans,
                                                     NumAgree=LangmuirScansToAgree, Tolerance=LangmuirTolerance)
    except Exception as e:
        print(f'Langmuir probe failed: {e}')
        Values, _ = ConF.LangmuirSummary(None, None)
        return {'Langmuir_File': '', **Values}
    Values, Curves = ConF.LangmuirSummary(Scans, Means)   # the same columns as the GUI's OES experiment
    File = LangmuirFolder / SettingsFileName('Langmuir', Row)
    Curves.to_csv(File, index=False)
    return {'Langmuir_File': FromMainFolder(File), **Values}


def ConnectHairpin():
    """ConF.connect_hairpin, with a time limit so a reply that never comes can't hang the run with the RF on."""
    Socket = ConF.connect_hairpin()
    Socket.settimeout(HairpinTimeout)
    return Socket


def SetHairpinRange():
    """Set RVNA's stimulus range to HairpinStart_MHz - HairpinStop_MHz (both None: leave it as it is in RVNA)."""
    if HairpinStart_MHz is not None:
        HairpinSer.sendall(f'SENS1:FREQ:STAR {HairpinStart_MHz * 1e6:.0f}\n'.encode())
        HairpinSer.sendall(f'SENS1:FREQ:STOP {HairpinStop_MHz * 1e6:.0f}\n'.encode())


def CheckHairpinRange(Frequency):
    """Raise if a sweep's frequencies are not the range asked for, e.g. outside what the reflectometer can do."""
    if HairpinStart_MHz is not None and not np.allclose(
            [Frequency[0] / 1e6, Frequency[-1] / 1e6], [HairpinStart_MHz, HairpinStop_MHz], rtol=0, atol=0.001):
        raise ValueError(f'Hairpin range set to {HairpinStart_MHz:g}-{HairpinStop_MHz:g} MHz, but RVNA sweeps '
                         f'{Frequency[0] / 1e6:g}-{Frequency[-1] / 1e6:g} MHz: is it inside the reflectometer\'s range?')


def TakeHairpinSweep():
    """One reflectometer sweep (ConF.take_sweep): frequencies (Hz) and S11, in the format selected in RVNA.
    Raises if the reply was cut short."""
    Frequency, S11 = ConF.take_sweep(HairpinSer)
    if len(Frequency) == 0 or len(Frequency) != len(S11):
        raise ConnectionError(f'incomplete sweep: {len(Frequency)} frequencies, {len(S11)} S11 values')
    return Frequency, S11


def MeasureHairpinProbe(Row):
    """
    Diagnostic 'HairpinProbe': one reflectometer sweep, saved in Hairpin/ (Frequency_Hz, S11). The row gets
    the file's path from the main folder, the lowest S11 of the sweep, the frequency it is at, and the path
    of the run's plasma-off reference sweep. If the sweep fails the row gets NaN and no file, and the
    experiment goes on.
    """
    global HairpinSer
    try:
        Frequency, S11 = TakeHairpinSweep()
    except Exception as e:
        print(f'Hairpin probe failed: {e}')
        try:   # a new connection, so what is left of this reply isn't read as the next sweep
            HairpinSer.close()
            HairpinSer = ConnectHairpin()
        except OSError as e:
            print(f'Could not reconnect to RVNA ({e}): is it still open?')
        return {'Hairpin_File': '', 'Hairpin_MinS11': np.nan, 'Hairpin_MinS11Frequency_MHz': np.nan,
                'Hairpin_Reference_File': FromMainFolder(HairpinReferenceFile)}
    File = HairpinFolder / SettingsFileName('Hairpin', Row)
    pd.DataFrame({'Frequency_Hz': Frequency, 'S11': S11}).to_csv(File, index=False)
    Lowest = int(np.argmin(S11))
    return {'Hairpin_File': FromMainFolder(File),
            'Hairpin_MinS11': float(S11[Lowest]),
            'Hairpin_MinS11Frequency_MHz': float(Frequency[Lowest]) / 1e6,
            'Hairpin_Reference_File': FromMainFolder(HairpinReferenceFile)}


def SaveData():
    """Write every row of this run to its own OutputFile, appending or not. If the file is open in Excel
    the save fails: it warns and carries on, the rows stay in Data and the next save writes them all."""
    if not Data:
        return   # nothing measured yet: don't leave an empty file behind
    Rows = pd.DataFrame(Data)
    try:
        Rows.to_csv(OutputFile, index=False)
    except PermissionError:
        print(f'!!! Could not save {OutputFile.name}: close it in Excel. '
              'Nothing is lost, the next save writes every row. !!!')


def MeasureAndSave(Settings):
    """
    One row: the settings, everything always measured, then each diagnostic in
    Diagnostics. Saved straight away. Stops the experiment if the reflected power
    is above MaxReflectedPower.
    """
    Row = {'RunID': RunID, 'Point': FirstPoint + len(Data), 'Time': time.strftime('%Y-%m-%d %H:%M:%S'), 'Gas1': Gas1, 'Gas2': Gas2}
    Row.update(Settings)

    # Always measured
    Row.update(MeasureGasAndPressure())
    Row.update(MeasureRF())

    # Diagnostics: one if for each
    if 'Spectrometer' in Diagnostics:
        Row.update(MeasureSpectrum(Row))
    if 'TripleGauge' in Diagnostics:
        Row.update(MeasureTripleGauge())
    if 'Langmuir' in Diagnostics:
        Row.update(MeasureLangmuir(Row))
    if 'HairpinProbe' in Diagnostics:
        Row.update(MeasureHairpinProbe(Row))

    Data.append(Row)
    SaveData()
    Spectrum = (f", spectrum {Row['Spectrum_MaxCounts']:.0f} counts at {Row['Spectrum_IntegrationTime_us']} us"
                + (' (SATURATED)' if Row['Spectrum_Saturated'] else '') if 'Spectrometer' in Diagnostics else '')
    print(f"Point {Row['Point']} {Settings}: {Row['Pressure_Butterfly_mTorr']:.1f} mTorr, "
          f"forward {Row['Forward_W']:.1f} W, reflected {Row['Reflected_W']:.1f} W{Spectrum}")

    # Safety: a lot of reflected power usually means the plasma has gone out
    if Row['Reflected_W'] > MaxReflectedPower:
        raise SystemExit(f"Reflected power {Row['Reflected_W']:.0f} W is above {MaxReflectedPower} W: "
                         'experiment stopped.')


#%% Chamber control

def SetGasMix(Flow, Gas2Percent):
    """
    Total flow Flow sccm, of which Gas2Percent % is Gas2 and the rest Gas1.
    Uses ConF.SetGasFlow, which reads each MFC's reply. (ConF.TwoGasMix leaves the
    replies unread, so the next flow reading would get an old reply instead.)
    """
    Gas2Flow = Flow * Gas2Percent / 100
    ConF.SetGasFlow(AlicatSer, MFCAddresses[Gas1], Flow - Gas2Flow)
    if Gas2 is not None:
        ConF.SetGasFlow(AlicatSer, MFCAddresses[Gas2], Gas2Flow)
    print(f'Gas: {Flow} sccm total, {Gas2Percent} % {Gas2}')


def OpenValveSafely():
    """
    Open the butterfly valve fully, gas already off, without dumping a slug of gas
    into the turbo: while the chamber is above 200 mTorr (or the gauge can't be read)
    it opens 0.5 % every 5 s, up to 10 %. Past that the pressure is low, so it opens
    to 100 %. Same steps as UpdatedPressureFlowCurves.py and the GUI.
    """
    Position = Valve if Valve is not None else ConF.MIN_VALVE_POSITION   # unknown: assume nearly closed
    while Position < 10:
        try:
            ChamberPressure = ConF.ReadButterflyPressure_mTorr(ButterflySer)
        except ConnectionError:
            ChamberPressure = np.nan
        if ChamberPressure <= ConF.TURBO_SAFE_PRESSURE_MTORR:   # False for NaN, so a failed read also steps
            break
        Position = min(Position + 0.5, 10)
        print(f'Chamber at {ChamberPressure:.0f} mTorr: opening the valve in steps, now {Position:.1f} %')
        ConF.SafeSetValvePosition(ButterflySer, Position)
        time.sleep(5)
    ConF.SafeSetValvePosition(ButterflySer, 100)
    print('Valve open')


def ShutDown():
    """
    RF off, gas off, valve open, every port closed. Runs at the end, on an error and
    on Ctrl+C. Only touches devices that got connected, and goes on if a step fails.
    """
    print('\nShutting down: RF off, gas off, valve open, ports closed')
    if PAConnected:
        try:
            PA.rfOff()
        except Exception as e:
            print(f'!!! RF OFF FAILED ({e}): TURN THE RF OFF BY HAND !!!')
    for Address in MFCAddresses.values():
        ConF.SetGasFlow(AlicatSer, Address, 0)         # prints its own error if it fails
    if ButterflySer is not None:
        try:
            OpenValveSafely()
        except Exception as e:
            print(f'!!! Opening the valve failed ({e}): open it by hand, in steps !!!')
    for Device in [AlicatSer, ButterflySer, VGCSer, Spec, HairpinSer]:
        try:
            if Device is not None:
                Device.close()
        except Exception as e:
            print(f'Could not close {Device}: {e}')
    if PAConnected:
        PA.ClosePAs()


#%% Output files
RunStart = time.strftime('%Y%m%d_%H%M%S')
RunID = f'{ExperimentName}_{RunStart}'                      # in every row of this run: tells the runs apart once combined
FolderName = RunID if AddDateToFolderName else ExperimentName
OutputFolder = DATA_FILES_FOLDER / FolderName              # this run's files, appending or not: the rows point to
                                                            # them from the main folder (FromMainFolder)
OutputFile = OutputFolder / 'ExperimentData.csv'            # this run's rows, appending or not
Data = []                                                   # one dict per row of this run
AppendTo = None if DataFrameToAppend is None else pathlib.Path(DataFrameToAppend)
if AppendTo is not None and AppendTo.resolve() == OutputFile.resolve():
    raise ValueError('DataFrameToAppend is the file this run saves its own rows in: '
                     'set AddDateToFolderName = True or change ExperimentName')
# Point numbers follow the rows already in the file to append to
FirstPoint = 1 if AppendTo is None else len(pd.read_csv(AppendTo, dtype=str, keep_default_na=False)) + 1
SpectraFolder = OutputFolder / 'Spectra'                    # one CSV per spectrum
BackgroundFile = SpectraFolder / f'Background_{RunStart}.csv'   # plasma off, one column per integration time
LangmuirFolder = OutputFolder / 'Langmuir'                  # one CSV of I-V curves per row
HairpinFolder = OutputFolder / 'Hairpin'                    # one CSV per reflectometer sweep
HairpinReferenceFile = HairpinFolder / f'Reference_{RunStart}.csv'   # the sweep with the plasma off
OutputFolder.mkdir(parents=True, exist_ok=True)
with open(OutputFolder / 'Notes.txt', 'a', encoding='utf-8') as File:   # 'a': each run adds its own section
    File.write(f'Run started {RunStart}\nRun ID: {RunID} (the RunID column of its rows)\nNotes: {Notes}\n'
               f'Diagnostics: {Diagnostics}\n'
               f'Pressure curves: {CurveFile}\n')
    if 'Spectrometer' in Diagnostics:
        File.write(f'Spectrometer: {SpectraToAverage} spectra averaged, integration time '
                   + (f'searched for {TargetCounts:.0f} counts among {IntegrationTimeMin_us}-{IntegrationTimeMax_us} us '
                      f'in {IntegrationTimeStep_us} us steps' if SearchIntegrationTime else f'{IntegrationTime_us} us')
                   + f'. Background: {FromMainFolder(BackgroundFile)}\n')
    if 'Langmuir' in Diagnostics:
        File.write(f'Langmuir probe: {LangmuirURL}, scan settings as selected in the Impedans software. Each row is '
                   f'the mean of {LangmuirScansToAgree} scans agreeing within {LangmuirTolerance * 100:g} % '
                   f'(at most {LangmuirMaxScans} scans). I-V curves in {FromMainFolder(LangmuirFolder)}\n')
    if 'HairpinProbe' in Diagnostics:
        File.write(f'Hairpin probe: one reflectometer sweep per row, points and S11 format as selected in RVNA. '
                   f'HairpinStart_MHz: {HairpinStart_MHz}, HairpinStop_MHz: {HairpinStop_MHz} (None: the range selected in RVNA). '
                   f'Sweeps in {FromMainFolder(HairpinFolder)}. '
                   f'Plasma-off reference: {FromMainFolder(HairpinReferenceFile)}\n')
    File.write('\n')
print(f'Run ID {RunID}, saving to {OutputFile}' + (f', asks to append to {AppendTo} at the end' if AppendTo else ''))


def AppendRun(Target, Own):
    """Add the rows of this run's own file (Own) after the rows already in Target, RunID first. Every value is
    copied exactly as it was written (both are read as text). Returns the number of rows added. Raises ValueError
    if Target already has this run's rows, PermissionError if it is open in Excel (it is then as it was)."""
    Earlier = pd.read_csv(Target, dtype=str, keep_default_na=False)
    New = pd.read_csv(Own, dtype=str, keep_default_na=False)
    if 'RunID' in Earlier.columns and (Earlier['RunID'] == RunID).any():
        raise ValueError(f'{Target.name} already has the rows of run {RunID}')
    Rows = pd.concat([Earlier, New], ignore_index=True).fillna('')
    Rows = Rows[['RunID', *[Column for Column in Rows.columns if Column != 'RunID']]]
    Temp = Target.with_name(Target.name + '.tmp')   # written whole first, so a failed save never leaves half a file
    try:
        Rows.to_csv(Temp, index=False)
        os.replace(Temp, Target)
    finally:
        if Temp.exists():
            Temp.unlink()
    return len(New)


def AskAppend():
    """With DataFrameToAppend, once the run has ended: ask whether to add its rows to that file now, and
    do it on y. Open in Excel: says so and asks again. The answer goes in Notes.txt."""
    if AppendTo is None or not Data or not OutputFile.exists():
        return
    while True:
        try:
            Answer = input(f'\nAppend the {len(Data)} rows of run {RunID} to {AppendTo} now? '
                           f'(they are in {OutputFile} either way) y = append, anything else = no: ')
        except (EOFError, KeyboardInterrupt):
            Answer = ''
        if Answer.strip().lower() not in ('y', 'yes'):
            Text = f'Not appended to {AppendTo.name}: run {RunID} is only in {OutputFile}'
            break
        try:
            Text = f'Appended the {AppendRun(AppendTo, OutputFile)} rows of run {RunID} to {AppendTo}'
            break
        except PermissionError:
            print(f'!!! Could not save {AppendTo.name}: close it in Excel, then answer y again. !!!')
        except Exception as e:
            Text = f'Not appended to {AppendTo.name} ({e}): run {RunID} is only in {OutputFile}'
            break
    print(Text)
    with open(OutputFolder / 'Notes.txt', 'a', encoding='utf-8') as File:
        File.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {Text}\n\n")


#%% Connect, light the plasma and run the experiment
AlicatSer = ButterflySer = VGCSer = Spec = HairpinSer = None   # None until connected
PAConnected = False
MFCAddresses = {}         # gas -> MFC address, e.g. {'Argon': 'A', 'Nitrogen': 'B'}
Valve = None              # valve position last sent by the pressure control (None = unknown)
try:
    # ---------- Connect: hardware every experiment needs ----------
    # Alicat MFCs: find the address of each gas
    try:
        Found, AlicatPort = ConF.FindMFCs()
    except UnboundLocalError:   # what FindMFCs raises when no MFC answers
        raise ConnectionError('No Alicat MFCs found: check their power and cable.')
    AlicatSer = ConF.ConnectToMFCs(AlicatPort)
    for Gas in [Gas1, Gas2]:
        if Gas is None:
            continue
        Addresses = [D['address'] for D in Found
                     if D['port'] == AlicatPort and D['gas'].lower() == ALICAT_GAS_NAMES[Gas].lower()]
        if not Addresses:
            raise ConnectionError(f'No {Gas} MFC found. MFCs found: {Found}')
        MFCAddresses[Gas] = Addresses[0]
    print(f'MFC addresses: {MFCAddresses}')

    # Butterfly valve: pressure control
    ButterflySer = ConF.ConnectToButterfly()

    # PA: power and frequency (finds every PA and selects them all)
    PA.InitilizePAs()
    PAConnected = True
    if not PA.paList:
        raise ConnectionError('No PA found: check the USB cable and 24 V supply.')

    # ---------- Connect: diagnostics ----------
    if 'Spectrometer' in Diagnostics:
        Spec = ConF.ConnectOceanOptics() if ConF.list_devices else None   # list_devices is None without seabreeze
        if Spec is None:
            raise ConnectionError('No Ocean Optics spectrometer found (USB cable? seabreeze installed?)')
        # Background with the plasma off at every integration time the run can use: saved once,
        # and the one at a spectrum's integration time is subtracted from it
        SpectraFolder.mkdir(exist_ok=True)
        print(f'Spectrometer: taking the background (plasma off) at {len(IntegrationTimes)} integration time(s)...')
        Backgrounds = {}   # integration time (us) -> background counts
        for Time in IntegrationTimes:
            Wavelength, Backgrounds[Time] = ConF.TakeAveragedData(Spec, Time, SpectraToAverage)
        pd.DataFrame({'Wavelength_nm': Wavelength,
                      **{f'Background_{Time}us_counts': B for Time, B in Backgrounds.items()}}).to_csv(
            BackgroundFile, index=False)
        LastIntegrationTime = int(IntegrationTime_us)   # where FindIntegrationTime starts

    if 'TripleGauge' in Diagnostics:
        VGCSer = ConF.ConnectToVGC501()

    if 'Langmuir' in Diagnostics:
        ConF.ConnectToLangmuir(LangmuirURL)   # stops here if the Impedans server can't be reached
        LangmuirFolder.mkdir(exist_ok=True)

    if 'HairpinProbe' in Diagnostics:
        try:
            HairpinSer = ConnectHairpin()
            SetHairpinRange()
            Frequency, S11 = TakeHairpinSweep()   # the reference, plasma off. Stops here if it fails
        except OSError as e:
            raise ConnectionError(f'No sweep from the reflectometer ({e}): is RVNA open, Ready, and its Socket server '
                                  'on (System > Misc Settings > Network Setup, port 5025)?')
        CheckHairpinRange(Frequency)
        HairpinFolder.mkdir(exist_ok=True)
        pd.DataFrame({'Frequency_Hz': Frequency, 'S11': S11}).to_csv(HairpinReferenceFile, index=False)
        print(f'Hairpin probe: {len(Frequency)} points, {Frequency[0] / 1e6:.0f}-{Frequency[-1] / 1e6:.0f} MHz. Plasma-off '
              f'reference saved, lowest S11 {np.min(S11):.2f} at {Frequency[np.argmin(S11)] / 1e6:.1f} MHz')

    # ---------- Light the plasma at the first gas mix and pressure ----------
    SetGasMix(FlowRates[0], Gas2Percents[0])
    time.sleep(GasSettleTime)
    Result = ConF.SetButterflyPressureFromData(ButterflySer, AlicatSer, MFCAddresses[Gas1], Pressures[0],
                                               CurveFile=CurveFile)
    Valve = Result['ValvePosition']
    PA.sendCommand(f'pow for {SparkPower}')
    PA.sendCommand(f'freq {SparkFrequency}')
    PA.rfOn()
    Answer = input(f'\nRF is on at {SparkFrequency} MHz, {SparkPower} W. Is the plasma on? '
                   'y = start the experiment, anything else = stop: ')
    if Answer.strip().lower() not in ('y', 'yes'):
        raise SystemExit('Plasma not on: experiment not started.')

    # ---------- The experiment ----------
    for Flow in FlowRates:
        for Pressure in Pressures:
            for Gas2Percent in Gas2Percents:
                # Gas: the total flow stays at Flow, Gas2 is Gas2Percent % of it
                SetGasMix(Flow, Gas2Percent)
                time.sleep(GasSettleTime)

                # Pressure: valve position from the pressure-flow curves. Above 200 mTorr
                # the valve opens in steps so the turbo never gets a slug of gas.
                Result = ConF.SetButterflyPressureFromData(ButterflySer, AlicatSer, MFCAddresses[Gas1],
                                                           Pressure, CurrentValve=Valve, CurveFile=CurveFile)
                Valve = Result['ValvePosition']

                for Power in Powers:
                    PA.sendCommand(f'pow del {Power}')
                    for Freq in Frequencies:
                        PA.sendCommand(f'freq {Freq}')
                        time.sleep(RFSettleTime)

                        for Repeat in range(1, NData + 1):
                            MeasureAndSave({'Flow_sccm': Flow, 'PressureSetpoint_mTorr': Pressure,
                                            'Gas2_Percent': Gas2Percent, 'Power_W': Power,
                                            'Frequency_MHz': Freq, 'Repeat': Repeat})

finally:
    # Runs at the end, on an error, or on Ctrl+C
    ShutDown()
    SaveData()   # once more, in case a save failed while the file was open in Excel
    print(f'\nDone. {len(Data)} rows of run {RunID} in {OutputFile}' if Data else '\nDone. No data saved.')
    AskAppend()
