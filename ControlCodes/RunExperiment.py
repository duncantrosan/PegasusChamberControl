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
Rows go to DataFiles/<ExperimentName>_<date>_<time>/ExperimentData.csv, saved after every row.

Spectrometer (Ocean Optics OES, as in LAS_OES_Experiment_Plasma_Interuption.py): before the
plasma is lit, a background at every integration time it may use. Then at every row, with
SearchIntegrationTime, a quick spectrum picks the integration time that puts the highest peak
near TargetCounts, the averaged spectrum is taken at it and saved in Spectra/ with that
integration time's background subtracted too.

Langmuir probe (Impedans software over Ethernet, ConF.ScanAndCheckLangmuirData): at every row it
scans until LangmuirScansToAgree scans agree within LangmuirTolerance. Their mean Vp, Vf, Ne and
Te go in the row; the I-V curves (the mean and each scan) go in Langmuir/ and the row keeps that
file's path from the main folder. The scan settings are the ones selected in the Impedans software.

Safety
    - The inputs are checked before any hardware is touched: every pressure must
      be reachable on the pressure-flow curves at every flow.
    - The pressure is set with ConF.SetButterflyPressureFromData: above 200 mTorr
      the valve opens in steps so the turbo never gets a slug of gas.
    - It stops if the reflected power goes above MaxReflectedPower.
    - At the end, on an error or on Ctrl+C: RF off, gas off, valve opened (in
      steps above 200 mTorr), every port closed.

To add a diagnostic, e.g. 'HairpinProbe'. The TripleGauge is the simplest one to
copy: every place 'TripleGauge' or VGCSer appears (Ctrl+F) is a place the new one goes.
    1. add 'HairpinProbe' to SUPPORTED_DIAGNOSTICS
    2. write MeasureHairpinProbe(), returning {column name: value}. A few numbers
       go straight in the row (like MeasureTripleGauge); a whole trace goes in its
       own file and the row keeps its path (like MeasureSpectrum)
    3. connect to it under 'Connect: diagnostics':
           if 'HairpinProbe' in Diagnostics:
               HairpinSer = ...
       and add HairpinSer to the line AlicatSer = ButterflySer = VGCSer = Spec = None
       and to the list of ports ShutDown closes
    4. add to MeasureAndSave:
           if 'HairpinProbe' in Diagnostics:
               Row.update(MeasureHairpinProbe())
    5. put 'HairpinProbe' in Diagnostics (User Inputs) to use it

Only uses functions that are already in ControlFunctions.py and InitializePa.py.
Run with F5 in Spyder.

@author: dptro
"""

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
# Written so far: 'Spectrometer' (Ocean Optics), 'TripleGauge' (INFICON VGC501), 'Langmuir' (Impedans)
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
# To add rows to an earlier run's file (or MainFolder / 'MasterDataFrame.csv') instead, give it, e.g.
# MainFolder / 'DataFiles' / 'OES_Experiment_20261210_140000' / 'ExperimentData.csv'.
# The run's spectra, Langmuir curves and Notes.txt still go in its own DataFiles/<ExperimentName>_<date>_<time>
DataFrameToAppend = None
Notes = ''                         # what is in the chamber etc. Saved in Notes.txt next to the data


#%% Check the inputs (no hardware is touched yet)
ALICAT_GAS_NAMES = {'Argon': 'Ar', 'Nitrogen': 'N2', 'Oxygen': 'O2'}   # gas -> name the Alicat reports
SUPPORTED_DIAGNOSTICS = ['Spectrometer', 'TripleGauge', 'Langmuir']   # still to write: 'HairpinProbe', 'RGA', 'TDLAS'
DATA_FILES_FOLDER = MainFolder / 'DataFiles'              # every run gets a folder in here
SATURATION_COUNTS = 0.9 * 200000   # a spectrum peak at or above this is saturated (as ConF.TakeSpectra)

for Name in Diagnostics:
    if Name not in SUPPORTED_DIAGNOSTICS:
        raise ValueError(f"No diagnostic called '{Name}'. Written so far: {SUPPORTED_DIAGNOSTICS}")
if (not ExperimentName or ExperimentName != ExperimentName.strip()
        or any(Character in ExperimentName for Character in '<>:"/\\|?*')):
    raise ValueError(f"ExperimentName '{ExperimentName}' can't be a folder name: use letters, numbers, - and _")
if DataFrameToAppend is None and not AddDateToFolderName and (DATA_FILES_FOLDER / ExperimentName / 'ExperimentData.csv').exists():
    raise ValueError(f'DataFiles/{ExperimentName} already has an ExperimentData.csv: change ExperimentName, set '
                     'AddDateToFolderName = True, or add to it with DataFrameToAppend')
if DataFrameToAppend is not None and not pathlib.Path(DataFrameToAppend).exists():
    raise ValueError(f'DataFrameToAppend: {DataFrameToAppend} is not there')
if 'Langmuir' in Diagnostics and not (
        LangmuirScansToAgree >= 2 and LangmuirMaxScans >= LangmuirScansToAgree and LangmuirTolerance > 0):
    raise ValueError('Langmuir: needs LangmuirScansToAgree >= 2, LangmuirMaxScans >= LangmuirScansToAgree '
                     'and LangmuirTolerance > 0')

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
# They use the devices connected further down (AlicatSer, ButterflySer, Spec, VGCSer).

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


def SaveData():
    """Write every row to OutputFile, RunID first. If the file is open in Excel the save fails:
    it warns and carries on, the rows stay in Data and the next save writes them all."""
    if not Data:
        return   # nothing measured yet: don't leave an empty file behind
    Rows = pd.DataFrame(Data)
    if 'RunID' in Rows.columns:   # first, also after appended-to rows from before RunIDs (theirs stay empty)
        Rows = Rows[['RunID', *[Column for Column in Rows.columns if Column != 'RunID']]]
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
    Row = {'RunID': RunID, 'Point': len(Data) + 1, 'Time': time.strftime('%Y-%m-%d %H:%M:%S'), 'Gas1': Gas1, 'Gas2': Gas2}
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
    for Device in [AlicatSer, ButterflySer, VGCSer, Spec]:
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
if DataFrameToAppend is None:
    OutputFile = OutputFolder / 'ExperimentData.csv'
    Data = []                                               # one dict per row
else:
    OutputFile = pathlib.Path(DataFrameToAppend)
    Data = pd.read_csv(OutputFile).to_dict('records')       # earlier rows first, new rows go after them
SpectraFolder = OutputFolder / 'Spectra'                    # one CSV per spectrum
BackgroundFile = SpectraFolder / f'Background_{RunStart}.csv'   # plasma off, one column per integration time
LangmuirFolder = OutputFolder / 'Langmuir'                  # one CSV of I-V curves per row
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
    File.write('\n')
print(f'Run ID {RunID}, saving to {OutputFile}')


#%% Connect, light the plasma and run the experiment
AlicatSer = ButterflySer = VGCSer = Spec = None   # None until connected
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
    New = sum(Row.get('RunID') == RunID for Row in Data)   # this run's rows (Data also has the ones appended to)
    print(f'\nDone. {New} rows of run {RunID} in {OutputFile}' if New else '\nDone. No data saved.')
