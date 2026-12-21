# -*- coding: utf-8 -*-
"""
Pegasus chamber control GUI: devices, chamber pressure, gas flow and the RF
power amplifier.

What it does
    - Scans the COM ports (and USB for an Ocean Optics spectrometer, with seabreeze)
      and lists the devices (DEVICES, a list that scrolls once there are more than
      fit) with a light each: green when it is connected and answering, red when it
      isn't found or stops answering (green again once it answers), and the
      matching picture from GUI_Design/PNGfiles in the top left corner.
    - Reads the butterfly gauge, valve position, triple gauge and every Alicat
      flow once a second, and plots pressure and flow for the last 10 minutes.
      The triple gauge isn't read while the PA is in use (RF on, or a sweep or
      experiment running): it doesn't answer with argon flowing, and its ion
      gauge isn't wanted with the plasma on.
    - Set points: chamber pressure (from a pressure-flow curve CSV: the Argon
      curves in InputData to start with, 'Load curves...' picks another), valve
      position, and the flow of Gas 1-4 (Alicat addresses A-D; the gas each one
      is set to is read when the devices are scanned, missing ones are greyed out).
    - RF power amplifier: 'Initialize PA' runs InitializePa.InitilizePAs(), then
      forward power, delivered power and frequency go out with PA.sendCommand
      ('pow for', 'pow del', 'freq'), and RF on / off with PA.rfOn / PA.rfOff.
      Once a second it reads the PA's STAT (one command) for forward, reflected
      and delivered power and the PA temperature.
    - Experimental diagnostics tab: 'RF frequency sweep...' opens a window with
      the settings of RFFrequencySweep.py (the values at the top of that script
      are the defaults) and runs the same sweep, saving forward and reflected
      power, Gamma and THERM3 at every read. It uses the PA this window is
      connected to and runs Initialize PA only if none is. 'None: I light the
      plasma myself' skips lighting the plasma and sweeps straight away.
      'Browse...' picks the file name and folder; by default it saves to
      DataFrames/output_RFSweep_<date>_<time>.csv like the script.
    - 'Frequency sweep experiment...' sets up an experiment in three steps, like
      the User Inputs of ExperimentCode.py: 1 parameters (gases, flow rates,
      pressures, gas mix, powers, frequencies), 2 experiment specifics (STAT
      reads per frequency, waits, lighting the plasma, the Ocean Optics spectrometer
      (a spectrum at every frequency, the integration time searched as in
      RunExperiment.py), the folder to save to, and 'Append to an existing
      ExperimentData.csv' to add the run to an earlier one or MasterDataFrame.csv:
      the run still saves everything in its own folder, and once it has ended
      the GUI asks whether to append its rows now),
      3 confirmation with the time estimate. It then runs the RF frequency sweep
      at every flow, pressure (lowest first), gas mix and power, setting the gas
      and pressure itself, and saves one CSV per sweep plus one with every read.
    - 'Added diagnostics...' is RunExperiment.py in the GUI (its User Inputs are
      the defaults), set up in four steps: 1 the diagnostics to take, ticked from a
      list of the connected ones (the Ocean Optics spectrometer, the Langmuir
      probe), then the same three steps, the specifics showing only the settings
      of the diagnostics ticked. At every flow, pressure (lowest first), gas mix,
      power and frequency it takes NData measurements, each a STAT read, then a
      spectrum (integration time searched as in RunExperiment.py; the background
      at the end, once RF is off) and then a Langmuir measurement (MeasureLangmuir
      in RunExperiment.py: scans until enough agree, the means in the row, the
      I-V curves in Langmuir/), as ticked. The data has the same columns as the
      frequency sweep experiment's.
    - Every row an RF sweep or experiment saves starts with RunID, the same for
      the whole run: RFSweep_<date>_<time>, RFSweepExperiment_<date>_<time> or
      DiagnosticsExperiment_<date>_<time> of its start (an experiment's new
      folder has that name too), so runs can be told apart once files are combined.

It only uses functions that are already in ControlFunctions.py and
InitializePa.py. One background thread owns all the serial ports, so a reading
and a set command never talk over each other, and the window stays responsive
while the valve is moving.

Safety (the same rules as ControlFunctions)
    - The valve is never sent below 0.5 % (ConF.SafeSetValvePosition).
    - Above 200 mTorr the valve opens in steps so the turbo never gets a slug of
      gas: a pressure set point steps down ~50 mTorr at a time along the curves,
      a manual valve move opens 0.5 % every 5 s.
    - Closing the window asks whether to turn RF off and the gas off, and open
      the valve (in steps), first. Disconnect turns RF off before it lets go of
      the PA, and so does the hardware thread if it ever stops on an error.
    - RF trip: a STAT reading with reflected power above 100 W turns RF off at
      once (the same limit as MaxReflectedPower in RunExperiment.py).
    - RF sweep: RF goes off at the end, on Stop sweep or RF off, on an error,
      when the window closes, and above the sweep's reflected-power limit.
    - Experiments (frequency sweep, added diagnostics): before one starts, every pressure is
      checked on the curves at every flow and gas mix, and it won't start while a
      device it needs is red. The same RF-off rules as the sweep, and 'All gas
      off' also stops it. At the end (or on a stop) it turns the gas off and
      opens the valve in steps too, unless that box is unticked. While the
      Langmuir probe scans, Stop and RF off still act within a second, the
      reflected power is read every second (same limit) and the gauges keep reading.

Run with F5 in Spyder.
"""

import pathlib
import sys

# Main directory = the folder above ControlCodes
MainFolder = pathlib.Path(__file__).resolve().parents[1]
if str(MainFolder) not in sys.path:
    sys.path.insert(0, str(MainFolder))

import ast
import os
import math
import queue
import re
import threading
import time
from collections import deque

import numpy as np
import pandas as pd
import requests

try:
    from qtpy import QtCore, QtGui, QtWidgets
except ImportError:
    from PyQt5 import QtCore, QtGui, QtWidgets
try:
    from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
except ImportError:
    from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg
from matplotlib.figure import Figure

import ControlFunctions as ConF

# ==========================================
# Settings
# ==========================================
PICTURE_FOLDER = MainFolder / 'GUI_Design' / 'PNGfiles'
# Picture for each combination of (butterfly, Alicat, PA) connected
STATUS_PICTURES = {
    (True, True, True): 'AllConnected.png',
    (True, True, False): 'NoPAConnected.png',
    (True, False, True): 'NoAlicatConnected.png',          # not drawn yet: shows text instead
    (True, False, False): 'NoAlicatNoPA.png',
    (False, True, True): 'NoButterflyConnected.png',
    (False, True, False): 'NoButterflyNoPAConnected.png',
    (False, False, True): 'NoButerflyNoAlicat.png',
    (False, False, False): 'NoneConnected.png',
}
PICTURE_SIZE = (330, 290)    # px shown in the top left corner

# Device list on the Chamber control tab, in this order: (key, name, text when it isn't found). It scrolls once
# there are more than fit. To add a device: a line here, its connect in Hardware.DoConnect, its text in
# Hardware.PostDevices and, if it is read every poll, its reads in Hardware.Poll through TryRead('<key>', ...):
# its light then goes red when it stops answering and green again when it answers.
DEVICES = [
    ('Butterfly', 'Butterfly valve (Nor-Cal APC)', 'Not found'),
    ('Alicat', 'Alicat mass flow controllers', 'Not found'),
    ('VGC', 'Triple gauge (INFICON VGC501)', 'Not found'),
    ('Spectrometer', 'Spectrometer (Ocean Optics)', 'Not found (USB cable? seabreeze installed?)'),
    ('Langmuir', 'Langmuir probe (Impedans software server)',
     'No answer: is the Impedans software open with File -> Server turned on, and the address right?'),
    ('PA', 'RF power amplifier', 'Not found: check the USB cable and 24 V supply'),
]
DEVICE_NAMES = {Key: Name for Key, Name, _ in DEVICES}
SPEC_CHECK_PERIOD = 5        # s between checks that the spectrometer still answers (it isn't read every poll)
SPEC_CHECK_TIME_US = 10000   # integration time that check sends it (every spectrum sets its own first)
LANGMUIR_CHECK_PERIOD = 10   # s between checks that the Impedans server still answers (GET /info)
LANGMUIR_CHECK_TIMEOUT = 3   # s that check waits for an answer (Rescan and Connect wait 5 s)

POLL_PERIOD = 0.5            # s between readings
PLOT_WINDOW = 300            # s of history in the plots
TRIPLE_GAUGE_UNIT = 'Torr'   # whatever unit the VGC501 is set to
MAX_FLOW = 40               # sccm, largest flow set point the GUI accepts
MFC_ADDRESSES = 'ABCD'       # Gas 1-4: the Alicat addresses ConF.FindMFCs looks for

# Pressure set point: starts with the curves in ConF.ARGON_CURVE_FILE, 'Load curves...' picks another CSV
SETTLE_TIME = 10             # s after the final valve move before checking the pressure
STEP_SETTLE_TIME = 5         # s after each turbo-protection step
SETTLE_TIMEOUT = 120          # s at most to wait for the pressure to settle
STABLE_READINGS = 10          # this many readings in a row must agree to count as settled
TOLERANCE = 0.05             # done when within max(5 %, ABS_TOLERANCE) of the target
ABS_TOLERANCE = 1.0          # mTorr
MAX_CORRECTIONS = 3

# Manual valve moves while the chamber is above ConF.TURBO_SAFE_PRESSURE_MTORR
OPEN_STEP = 0.5              # % opened per step
OPEN_STEP_WAIT = 5           # s between steps
STEP_LIMIT = 10              # % open: past this the curves show the pressure is low, so it goes straight on

# RF power amplifier (InitializePa)
PA_MAX_POWER = 250           # W, largest power the GUI accepts...
PA_MAX_POWER_500W = 500      # ...or this if every PA found reports the 500 W model
PA_FREQUENCY_RANGE = (2200, 2600)   # MHz the frequency box accepts
PA_DEFAULTS = {'Forward': 100, 'Delivered': 50, 'Frequency': 2450}   # starting values in the boxes
PA_POLL_PERIOD = 1.0         # s between STAT reads: one STAT command each, never more often than this
PA_MISSES_SHOWN = 3          # STAT replies in a row that fail before the readings show '--'
                             # (one cut short now and then just keeps the last values)
PA_REFLECTED_TRIP = 100      # W: a reading above this turns RF off at once (like MaxReflectedPower
                             # in RunExperiment.py); the reflected reading also shows red above it

# RF frequency sweep (Experimental diagnostics tab): the same sweep as RFFrequencySweep.py
SWEEP_SCRIPT = pathlib.Path(__file__).resolve().with_name('RFFrequencySweep.py')   # its settings are the defaults
SWEEP_FALLBACK = {'StartFrequency': 2400, 'StopFrequency': 2440, 'StepFrequency': 2, 'Power': 50,
                  'DwellTime': 0.2, 'ReadsPerStep': 3, 'MaxReflectedPower': 100,
                  'SparkFrequency': 2286, 'SparkPower': 10}   # only for settings the script doesn't give

# Frequency sweep experiment (Experimental diagnostics tab): the chamber settings at the top of
# RunExperiment.py are the defaults of its parameter page, the sweep settings come from SWEEP_SCRIPT
EXPERIMENT_SCRIPT = pathlib.Path(__file__).resolve().with_name('RunExperiment.py')
EXPERIMENT_FALLBACK = {'FlowRates': [20], 'Pressures': [200, 100], 'Gas1': 'Argon', 'Gas2': 'Nitrogen',
                       'Gas2Percents': [0, 0.2, 0.4], 'Powers': [20, 30, 40, 50], 'GasSettleTime': 10,
                       # Spectrometer (Ocean Optics OES): the same settings as RunExperiment.py
                       'Diagnostics': [], 'SpectraToAverage': 3, 'IntegrationTime_us': 30000,
                       'SearchIntegrationTime': True, 'TargetCounts': 120000, 'IntegrationTimeMin_us': 10000,
                       'IntegrationTimeMax_us': 100000, 'IntegrationTimeStep_us': 5000}
SATURATION_COUNTS = 0.9 * 200000   # a spectrum peak at or above this is saturated (as ConF.TakeSpectra)
SPECTRUM_READS = 4                 # detector reads in each ConF.TakeSpectra (it reads 4 times, keeping the last)
ALICAT_GAS_NAMES = {'Argon': 'Ar', 'Nitrogen': 'N2', 'Oxygen': 'O2'}   # gas -> name the Alicat reports
MAX_EXPERIMENT_SWEEPS = 2000   # more sweeps than this is almost certainly a typo in a range

# Added diagnostics experiment (Experiments tab): RunExperiment.py in the GUI. The User Inputs at the top of
# RunExperiment.py are the defaults of its window; these only for settings the script doesn't give
DIAGNOSTICS_FALLBACK = {**EXPERIMENT_FALLBACK, 'Frequencies': [2450, 2400, 2350], 'NData': 3, 'RFSettleTime': 0.5,
                'SparkFrequency': 2286, 'SparkPower': 100, 'MaxReflectedPower': 100,
                # Langmuir probe (Impedans software's server): the same settings as RunExperiment.py (its address is
                # LangmuirURL in ControlFunctions.py, for the GUI and the script both)
                'LangmuirScansToAgree': 3, 'LangmuirTolerance': 0.15,
                'LangmuirMaxScans': 10}
LANGMUIR_SCAN_SECONDS = 2     # s one Langmuir scan takes, the starting value of its box (only for the
                              # time estimates: it depends on the scan settings in the Impedans software)
LANGMUIR_SCAN_OVERHEAD = 0.5 + ConF.LangmuirSettleTime   # s each scan adds on top: starting it, reading the data
                                                          # back, and the wait for the Impedans software's analysis

FLOW_COLORS = ['#2f9e44', '#e8590c', '#7048e8', '#1098ad']
GREEN, RED, GREY = '#2fb344', '#e03131', '#adb5bd'


# ==========================================
# Console: keep the serial chatter out of it
# ==========================================
class ConsoleFilter:
    """
    Stands in for sys.stdout while the GUI runs. ControlFunctions prints every
    serial command ('>> R5', '<< ...'); from the hardware thread those are
    dropped, and anything else it prints goes to Hardware.ConsoleLine (the GUI
    log). Prints from any other thread reach the console as usual.
    """
    CHATTER = ('>>', '<<', 'Pressure response')

    def __init__(self, Console, HardwareThread):
        self.Console, self.Thread = Console, HardwareThread
        self.Buffer = ''

    def write(self, Text):
        if threading.current_thread() is not self.Thread:
            return self.Console.write(Text)
        self.Buffer += Text.replace('\r', '\n')   # the PA ends its lines with \r
        while '\n' in self.Buffer:
            Line, self.Buffer = self.Buffer.split('\n', 1)
            Line = Line.strip()
            if Line and not Line.startswith(self.CHATTER):
                self.Thread.ConsoleLine(Line)
        return len(Text)

    def flush(self):
        self.Console.flush()

    def __getattr__(self, Name):
        return getattr(self.Console, Name)


# ==========================================
# Jobs the hardware thread moves along one step per reading
# ==========================================
class ValveJob:
    """
    Move the valve to Target %. Opening while the chamber is above
    TURBO_SAFE_PRESSURE_MTORR goes OPEN_STEP at a time, OPEN_STEP_WAIT apart,
    until the pressure is below it or the valve is past STEP_LIMIT.
    """

    def __init__(self, Target):
        self.Target = Target
        self.NextStep = 0

    def Tick(self, Hw):
        if time.monotonic() < self.NextStep:
            return False
        P = Hw.Latest.get('Pressure', math.nan)
        # Position unknown: assume nearly closed, so it can only step more gently than needed
        Current = ConF.MIN_VALVE_POSITION if Hw.CommandedValve is None else Hw.CommandedValve
        if self.Target > Current and not P <= ConF.TURBO_SAFE_PRESSURE_MTORR and Current < STEP_LIMIT:
            Step = min(Current + OPEN_STEP, self.Target, STEP_LIMIT)   # 'not <=' so a failed (NaN) read also steps
            Hw.SetValve(Step)
            Hw.Status(f'Chamber at {P:.0f} mTorr: opening in steps, now {Step:.1f} % '
                      f'(going to {self.Target:g} %)')
            self.NextStep = time.monotonic() + OPEN_STEP_WAIT
            return Step >= self.Target
        Hw.SetValve(self.Target)
        Hw.Status(f'Valve set to {self.Target:g} %')
        return True


class PressureJob:
    """
    Pressure set point, the same steps as ConF.SetButterflyPressureFromData but
    one at a time so the readings keep coming:
    1. read the flow, 2. find the valve position on the curves, 3. move there
    (in ~50 mTorr steps while above 200 mTorr), 4. wait for the pressure to
    settle, check it, and correct by measured/predicted up to MAX_CORRECTIONS times.
    """

    def __init__(self, Target, Address):
        self.Target, self.Address = Target, Address
        self.State = 'start'
        self.Corrections = 0
        self.Pressure = math.nan       # last settled pressure
        self.Intermediate = False
        self.Final = self.Flow = self.MoveTime = None

    def ReadFlow(self, Hw):
        Flow = Hw.Latest.get('Flows', {}).get(self.Address, math.nan)
        if not Flow >= ConF.MIN_GAS_FLOW:
            raise RuntimeError(f'MFC {self.Address} reads {Flow:.2f}: gas looks off')
        return Flow

    def NextMove(self, Hw, P):
        """(valve %, is it an intermediate step)."""
        if P <= ConF.TURBO_SAFE_PRESSURE_MTORR or self.Target >= P - ConF.MAX_DROP_PER_STEP_MTORR:
            return self.Final, False
        Valves, Pressures = ConF.CurveAtFlow(Hw.Curves, self.Flow)
        Last = Hw.CommandedValve
        Known = Last is not None and Valves[0] <= Last <= Valves[-1]
        # Scale the curve by how far off it is at the last known position
        Ratio = ConF.CurveRatio(Hw.Curves, self.Flow, Last, P) if Known else 1.0
        StepPressure = np.clip((P - ConF.MAX_DROP_PER_STEP_MTORR) / Ratio, Pressures[-1], Pressures[0])
        Step = ConF.FindValvePosition(Hw.Curves, self.Flow, float(StepPressure))
        if Known:
            Step = max(Step, Last + 0.1)   # always open at least a little, so it can't stall
        if Step >= self.Final:
            return self.Final, False
        return Step, True

    def Tick(self, Hw):
        Now = time.monotonic()

        if self.State == 'start':   # steps 1 and 2
            self.Flow = self.ReadFlow(Hw)
            self.Final = ConF.FindValvePosition(Hw.Curves, self.Flow, self.Target)
            self.Pressure = Hw.Latest.get('Pressure', math.nan)
            Hw.Log(f'Pressure set point {self.Target:g} mTorr: flow {self.Flow:.2f}, '
                   f'curves give {self.Final:.2f} % open')
            self.State = 'move'

        if self.State == 'move':    # step 3
            P = self.Pressure if np.isfinite(self.Pressure) else Hw.Latest.get('Pressure', math.nan)
            if not np.isfinite(P):
                raise RuntimeError('no pressure reading from the butterfly controller')
            Valve, self.Intermediate = self.NextMove(Hw, P)
            Hw.SetValve(Valve)
            self.MoveTime, self.State = Now, 'settle'
            if self.Intermediate:
                Hw.Status(f'Turbo protection: {P:.0f} mTorr, stepping to {Valve:.2f} % '
                          f'(aiming for ~{P - ConF.MAX_DROP_PER_STEP_MTORR:.0f} mTorr)')
            else:
                Hw.Status(f'Valve at {Valve:.2f} %, waiting for the pressure to settle '
                          f'(target {self.Target:g} mTorr)')
            return False

        if self.State == 'settle':  # step 4a
            Wait = STEP_SETTLE_TIME if self.Intermediate else SETTLE_TIME
            Since = Now - self.MoveTime
            if Since < Wait:
                return False
            Recent = [P for T, P in Hw.History if T >= self.MoveTime + Wait and np.isfinite(P)][-STABLE_READINGS:]
            Settled = (len(Recent) == STABLE_READINGS
                       and max(Recent) - min(Recent) <= max(1.0, 0.02 * abs(np.mean(Recent))))
            if not Settled and Since < Wait + SETTLE_TIMEOUT:
                return False
            if not Recent:
                raise RuntimeError('no pressure readings while waiting for it to settle')
            if not Settled:
                Hw.Log(f'Pressure did not settle within {SETTLE_TIMEOUT} s, carrying on')
            self.Pressure = float(np.mean(Recent))
            self.State = 'move' if self.Intermediate else 'check'
            return False

        if self.State == 'check':   # step 4b
            Band = max(TOLERANCE * self.Target, ABS_TOLERANCE)
            if abs(self.Pressure - self.Target) <= Band:
                Hw.Status(f'At {self.Pressure:.1f} mTorr (target {self.Target:g}), '
                          f'valve {Hw.CommandedValve:.2f} %')
                Hw.Log(f'Target pressure reached: {self.Pressure:.1f} mTorr')
                return True
            if self.Corrections >= MAX_CORRECTIONS:
                Hw.Status(f'Stopped at {self.Pressure:.1f} mTorr: not within {Band:.1f} of '
                          f'{self.Target:g} after {MAX_CORRECTIONS} corrections')
                return True
            self.Flow = self.ReadFlow(Hw)
            Ratio = ConF.CurveRatio(Hw.Curves, self.Flow, Hw.CommandedValve, self.Pressure)
            try:
                self.Final = ConF.FindValvePosition(Hw.Curves, self.Flow, self.Target / Ratio)
            except ValueError as e:
                Hw.Status(f'Stopped at {self.Pressure:.1f} mTorr: cannot correct further. {e}')
                return True
            self.Corrections += 1
            Hw.Log(f'Correction {self.Corrections}: chamber reads {Ratio:.2f}x the curve, '
                   f'valve to {self.Final:.2f} %')
            self.State = 'move'
        return False


# ==========================================
# RF frequency sweep: RFFrequencySweep.py run by the hardware thread
# ==========================================
class SweepStopped(Exception):
    """Stop sweep (or RF off) was pressed."""


class SweepTripped(Exception):
    """A read showed more reflected power than MaxReflectedPower."""


def DefaultDataFolder():
    """DataFrames in the main folder (ConF.DataFolder), where every script saves its data."""
    return pathlib.Path(getattr(ConF, 'DataFolder', MainFolder / 'DataFrames'))


def ScriptSettings(Script):
    """{name: value} for every plain setting at the top level of a script (Name = a literal), e.g.
    {'StartFrequency': 2400, 'Pressures': [200, 100], 'Gas1': 'Argon'}. {} if it can't be read."""
    try:
        Tree = ast.parse(pathlib.Path(Script).read_text(encoding='utf-8'))
    except (OSError, SyntaxError, ValueError):
        return {}
    Settings = {}
    for Node in Tree.body:
        if isinstance(Node, ast.Assign) and len(Node.targets) == 1 and isinstance(Node.targets[0], ast.Name):
            try:
                Settings[Node.targets[0].id] = ast.literal_eval(Node.value)
            except (ValueError, TypeError, SyntaxError):
                continue   # not a plain value, e.g. CurveFile = ConF.ARGON_CURVE_FILE
    return Settings


def SweepDefaults():
    """The settings at the top of RFFrequencySweep.py (StartFrequency = 2400, ...), so the sweep window
    starts with the same values as the script. Any it can't read come from SWEEP_FALLBACK."""
    Defaults = dict(SWEEP_FALLBACK)
    for Name, Value in ScriptSettings(SWEEP_SCRIPT).items():
        if Name in Defaults and (isinstance(Value, (int, float))
                                 or (Value is None and Name in ('SparkFrequency', 'SparkPower'))):
            Defaults[Name] = Value   # None for the spark: you light the plasma yourself
    return Defaults


def SweepFrequencies(S):
    """The frequencies the sweep steps through, as in RFFrequencySweep.py (StopFrequency included)."""
    return range(S['StartFrequency'], S['StopFrequency'] + 1, S['StepFrequency'])


# Time estimates, calibrated on RFSweepExperiment_20261210_085620 (16 sweeps of 51 frequencies x 3 reads):
# a STAT read (and the saves after it) took 0.41 s, and between two frequencies the hardware thread polls
# every gauge, which took about 1.5 s with all of them answering: 2.86 s per frequency in all. A gauge that
# stops answering makes every poll wait for its timeout (the triple gauge stopped 2 min in: 2 s more per
# frequency, 4.86 s), so the estimates use how long the hardware thread's latest polls took (PollSeconds).
# The triple gauge isn't read at all now while the PA is in use, so it isn't counted in those polls.
SECONDS_PER_READ = 0.41          # s per STAT read in a sweep
SECONDS_PER_COMMAND = 0.1        # s per PA command (freq, pow del)
POLL_SECONDS = 1.5               # s one poll of the gauges takes, used until the hardware thread has timed some
RecentPolls = deque(maxlen=20)   # s the latest polls of the gauges took (Hardware.Poll)


def PollSeconds():
    """Typical s one poll of the gauges takes: the median of the latest ones, or POLL_SECONDS before any."""
    return float(np.median(RecentPolls)) if RecentPolls else POLL_SECONDS


def SweepEstimate(NumSteps, ReadsPerStep, DwellTime):
    """Rough sweep time in s, not counting lighting the plasma: 0.5 s after pow del, then for each frequency
    the gauge poll between steps, the freq command, DwellTime and the STAT reads."""
    return 0.5 + NumSteps * (PollSeconds() + SECONDS_PER_COMMAND + DwellTime + ReadsPerStep * SECONDS_PER_READ)


def SparkPlasma(Hw, Frequency, Power, Who):
    """RF on at Frequency MHz with Power W forward to light the plasma, the same steps as PA.SparkPlasmaOnlyPA."""
    Hw.PACommand(f'pow for {Power}')
    Hw.Post('pa_sent', 'Forward', Power)
    Hw.PACommand(f'freq {Frequency}')
    Hw.Post('pa_sent', 'Frequency', Frequency)
    Hw.Captured(Hw.PA.rfOn)
    Hw.Tripped = False
    Hw.Post('rf', True)
    Hw.Log(f'{Who}: RF on at {Frequency} MHz, {Power} W forward')


class SweepJob:
    """
    The sweep in RFFrequencySweep.py, on the PA this window is connected to (Start sweep runs
    Initialize PA only if no PA is connected yet), and the PA stays connected at the end:
    1. Light the plasma: pow for SparkPower, freq SparkFrequency, RF on. Then it waits for
       'Plasma is on: start sweep' in the sweep window (Stop sweep turns RF off instead).
       With SparkFrequency / SparkPower None ('None: I light the plasma myself') this is
       skipped and the sweep starts straight away on the plasma that is on.
    2. pow del Power, 0.5 s, then for each frequency: freq, wait DwellTime, ReadsPerStep STAT
       reads. One row per read (forward and reverse power, Gamma = sqrt(P_rev / P_fwd), THERM3,
       then everything else STAT reports), and the CSV is saved after every read.
    3. RF off at the end, on Stop sweep or RF off, on an error, or when a read shows more
       reflected power than MaxReflectedPower (Hardware.EndSweep).
    Each Tick does one whole frequency step, so the gauges are read and queued commands run
    between steps; Stop sweep also stops a step between two reads (Hardware.SweepStop).
    """
    Name, Title, Window = 'the RF sweep', 'Sweep', 'sweep'   # for messages, and the window that hears about it

    def __init__(self, Settings, OutputFile=None, Frequencies=None, Arrange=None, OnRead=None, AfterStep=None,
                 AfterRead=None, RunID=None):
        """
        OutputFile: the CSV picked with Browse..., or None for the timestamped name in DataFrames.
        RunID: the first column of every row, the same for the whole run so runs can be told apart once
        files are combined. An experiment gives its own; None (a sweep of its own): RFSweep_<date>_<time>.
        The experiments (ExperimentJob, DiagnosticsJob) run one of these at every condition, and also give
        Frequencies: a list, used instead of Start/Stop/StepFrequency
        Arrange(Hw, Row): the row to save instead of Row (the condition's inputs first, then the time,
                          the chamber readings and the PA's)
        OnRead(Hw, Row, Stat): called after every read instead of telling the sweep window
        AfterStep(Hw, Freq): called after the STAT reads of each frequency (so the reflected-power check
                          comes first), e.g. to take a spectrum. The {column: value} it returns is added
                          to every row of that frequency.
        AfterRead(Hw, Freq, Read): called after each STAT read instead (the added diagnostics experiment's), not
                          when that read is over MaxReflectedPower or Stop was pressed during it. The
                          {column: value} it returns is added to that read's row before it is saved.
        """
        self.S = dict(Settings)
        self.Frequencies = list(SweepFrequencies(self.S)) if Frequencies is None else list(Frequencies)
        self.Total = len(self.Frequencies) * self.S['ReadsPerStep']
        self.Estimate = SweepEstimate(len(self.Frequencies), self.S['ReadsPerStep'], self.S['DwellTime'])
        Stamp = time.strftime('%Y%m%d_%H%M%S')
        self.RunID = RunID or f'RFSweep_{Stamp}'   # an experiment gives its own, for every sweep it runs
        self.OutputFile = (pathlib.Path(OutputFile) if OutputFile is not None else   # timestamped so runs never overwrite
                           DefaultDataFolder() / f'output_RFSweep_{Stamp}.csv')
        self.Arrange, self.OnRead, self.AfterStep, self.AfterRead = Arrange, OnRead, AfterStep, AfterRead
        self.Data = []
        self.LightPlasma = self.S['SparkFrequency'] is not None and self.S['SparkPower'] is not None
        self.State = 'spark' if self.LightPlasma else 'power'   # spark -> waiting -> power -> step
        self.Step = 0            # index of the next frequency
        self.SweepStart = None   # perf_counter when the sweep power was set

    def PollStat(self):
        """Should the hardware poll read STAT now? Only while waiting for the plasma: the sweep reads it itself."""
        return self.State == 'waiting'

    def PlasmaOn(self, Hw):
        """'Plasma is on: start sweep' was pressed."""
        self.State = 'power'
        Hw.Post('sweep', 'running', 'Sweeping...')

    def Summary(self, Why):
        """How it went, for the log and the sweep window. Why: None when every frequency was done."""
        Parts = ['Sweep finished, RF off' if Why is None else f'Sweep stopped: {Why}',
                 f"{len(self.Data)} read{'s' if len(self.Data) != 1 else ''} saved to {self.OutputFile}"
                 if self.Data else 'No data saved']
        if self.SweepStart is not None:   # compare with the estimate to tune SECONDS_PER_READ / POLL_SECONDS
            Parts.append(f'Sweep took {time.perf_counter() - self.SweepStart:.0f} s '
                         f'(estimate was {self.Estimate:.0f} s)')
        return '. '.join(Parts)

    def Finish(self, Hw, Text, EndActions):
        """Nothing more to do at the end: every read is already saved and RF is off."""

    def ReadStat(self, Hw):
        """One STAT read as {name: number}: ReadStat in RFFrequencySweep.py."""
        def Stat():
            Hw.PA.clear_read_buffer()   # throw away leftover replies so this is a fresh STAT
            return Hw.PA.singlestat()
        Text, _ = Hw.Captured(Stat)
        if not Text:
            return {}
        return {Name: Item['value'] for Name, Item in Hw.PA.ParseStat(Text).items()
                if isinstance(Item, dict) and 'value' in Item}

    def Tick(self, Hw):
        """Move the sweep along. True when every frequency is done."""
        S = self.S
        if self.State == 'spark':   # same steps as PA.SparkPlasmaOnlyPA
            SparkPlasma(Hw, S['SparkFrequency'], S['SparkPower'], 'Sweep')
            self.State = 'waiting'
            Hw.Post('sweep', 'waiting', f"RF is on at {S['SparkFrequency']} MHz. Is the plasma on?")
            return False

        if self.State == 'waiting':   # until Hardware.DoSweepPlasmaOn
            return False

        if self.State == 'power':
            self.SweepStart = time.perf_counter()
            Hw.PACommand(f"pow del {S['Power']}")
            Hw.Post('pa_sent', 'Delivered', S['Power'])
            time.sleep(0.5)
            self.OutputFile.parent.mkdir(parents=True, exist_ok=True)   # DataFrames isn't in git, so a fresh copy won't have it
            self.State = 'step'   # and straight on to the first frequency

        # One frequency
        Freq = self.Frequencies[self.Step]
        Hw.Captured(Hw.PA.sendCommand, f'freq {Freq}')
        Hw.Post('pa_sent', 'Frequency', Freq)
        time.sleep(S['DwellTime'])
        StepRows = []   # this frequency's rows, for AfterStep
        for Read in range(1, S['ReadsPerStep'] + 1):
            if Hw.SweepStop.is_set():
                raise SweepStopped()
            Stat = self.ReadStat(Hw)
            Forward = Stat.get('Forward W', np.nan)
            Reverse = Stat.get('Reverse W', np.nan)
            Gamma = np.sqrt(Reverse / Forward) if Forward > 0 else np.nan   # |Gamma| = sqrt(P_rev / P_fwd)
            Row = {
                'RunID': self.RunID,
                'Time': time.strftime('%Y-%m-%d %H:%M:%S'),
                'Frequency_MHz': Freq,
                'DeliveredPowerSetpoint_W': S['Power'],
                'Read': Read,
                'ForwardPower_W': Forward,
                'ReversePower_W': Reverse,
                'Gamma': Gamma,
                'THERM3_C': Stat.get('THERM3', np.nan),
                **Stat,   # everything else STAT reports, for reference
            }
            if self.Arrange:   # the experiment: its inputs first, then the time and the measurements
                Row = self.Arrange(Hw, Row)
            Tripped = Stat.get('Reverse W', 0) > S['MaxReflectedPower']
            # Added diagnostics: its diagnostics with every read, unless this read tripped (the plasma has probably gone
            # out) or Stop was pressed during it (then the read is saved without one and the sweep stops)
            if self.AfterRead and not Tripped and not Hw.SweepStop.is_set():
                Row.update(self.AfterRead(Hw, Freq, Read))
            self.Data.append(Row)
            StepRows.append(Row)
            # SaveData (after every read so nothing is lost if the run stops early)
            pd.DataFrame(self.Data).to_csv(self.OutputFile, index=False)
            if self.OnRead:
                self.OnRead(Hw, Row, Stat)
            else:
                Hw.Post('sweep_read', Row, Stat, len(self.Data), self.Total)
            if Tripped:
                raise SweepTripped(f"reflected power {Stat['Reverse W']} W is above {S['MaxReflectedPower']} W")
        if self.AfterStep:
            if Hw.SweepStop.is_set():
                raise SweepStopped()
            Extra = self.AfterStep(Hw, Freq)
            for Row in StepRows:   # the same dicts the experiment keeps, so its ExperimentData.csv gets them too
                Row.update(Extra)
            pd.DataFrame(self.Data).to_csv(self.OutputFile, index=False)
        self.Step += 1
        return self.Step >= len(self.Frequencies)


# ==========================================
# Frequency sweep experiment: the RF sweep at every flow, pressure, gas mix and power
# ==========================================
def ScriptDefaults(Script, Fallback):
    """Fallback, with each of its settings that Script gives in a form that can be used: a list of numbers,
    a gas name (Gas2 may be None), a number (SparkFrequency / SparkPower may be None: you light the plasma)."""
    Defaults = dict(Fallback)
    for Name, Value in ScriptSettings(Script).items():
        if Name not in Defaults:
            continue
        if Name == 'Diagnostics':   # names, e.g. ['Spectrometer']
            Good = isinstance(Value, (list, tuple)) and all(isinstance(V, str) for V in Value)
        elif isinstance(Defaults[Name], list):
            Good = (isinstance(Value, (list, tuple)) and len(Value) > 0
                    and all(isinstance(V, (int, float)) for V in Value))
        elif Name in ('Gas1', 'Gas2'):
            Good = isinstance(Value, str) or (Name == 'Gas2' and Value is None)
        elif Name in ('SparkFrequency', 'SparkPower'):
            Good = Value is None or isinstance(Value, (int, float))
        elif isinstance(Defaults[Name], str):   # e.g. LangmuirURL
            Good = isinstance(Value, str)
        else:
            Good = isinstance(Value, (int, float))
        if Good:
            Defaults[Name] = list(Value) if isinstance(Value, tuple) else Value
    return Defaults


def ExperimentDefaults():
    """Starting values of the experiment window: the chamber settings at the top of RunExperiment.py
    (FlowRates, Pressures, Gas1, Gas2, Gas2Percents, Powers, GasSettleTime) and the sweep settings
    of RFFrequencySweep.py (frequencies, reads, waits, lighting the plasma)."""
    Defaults = ScriptDefaults(EXPERIMENT_SCRIPT, EXPERIMENT_FALLBACK)
    Defaults.update(SweepDefaults())
    return Defaults


def AndList(Items):
    """'a, b and c'"""
    return Items[0] if len(Items) == 1 else ', '.join(Items[:-1]) + ' and ' + Items[-1]


def DiagnosticsDefaults():
    """Starting values of the added diagnostics window: the User Inputs at the top of RunExperiment.py (FlowRates,
    Pressures, Gas1, Gas2, Gas2Percents, Powers, Frequencies, NData, the spectrometer, SparkFrequency,
    SparkPower, MaxReflectedPower, GasSettleTime, RFSettleTime). NData and RFSettleTime come back as
    ReadsPerStep and DwellTime, the names the experiment uses for them."""
    Defaults = ScriptDefaults(EXPERIMENT_SCRIPT, DIAGNOSTICS_FALLBACK)
    Defaults['ReadsPerStep'], Defaults['DwellTime'] = Defaults.pop('NData'), Defaults.pop('RFSettleTime')
    return Defaults


def ParseValues(Text):
    """
    The numbers typed in a box: '200, 100' -> [200.0, 100.0]. start:stop:step is a range with the
    stop included ('2400:2440:2' -> 2400, 2402, ..., 2440), start:stop steps by 1, and both can be
    mixed ('2350, 2400:2440:10'). Square brackets are ignored, so a Python list can be pasted.
    Raises ValueError saying what is wrong.
    """
    Values = []
    for Part in Text.replace('[', '').replace(']', '').replace(';', ',').split(','):
        Part = Part.strip()
        if not Part:
            continue
        try:
            Numbers = [float(N) for N in Part.split(':')]
        except ValueError:
            raise ValueError(f"'{Part}' is not a number") from None
        if len(Numbers) == 1:
            Values.append(Numbers[0])
            continue
        if len(Numbers) > 3:
            raise ValueError(f"'{Part}': a range is start:stop or start:stop:step")
        Start, Stop = Numbers[:2]
        Step = Numbers[2] if len(Numbers) == 3 else 1.0
        if Step == 0 or (Stop - Start) * Step < 0:
            raise ValueError(f"'{Part}': the step doesn't go from {Start:g} towards {Stop:g}")
        Count = int(math.floor((Stop - Start) / Step + 1e-9)) + 1
        if Count > 1000:
            raise ValueError(f"'{Part}' gives {Count} values: is the step right?")
        Values += [round(Start + k * Step, 6) for k in range(Count)]
    if not Values:
        raise ValueError('no values')
    return Values


def ShortList(Values, Unit=''):
    """'100, 200 mTorr', or '2400, 2402, 2404, ..., 2440 MHz   (21 values)' for a long list."""
    Text = [f'{V:g}' for V in Values]
    if len(Text) > 8:
        Text = Text[:3] + ['...'] + Text[-1:]
    return ', '.join(Text) + (f' {Unit}' if Unit else '') + (f'   ({len(Values)} values)' if len(Values) > 4 else '')


def Duration(Seconds):
    """'1 h 05 min', '12 min 30 s' or '45 s'."""
    Seconds = int(round(Seconds))
    if Seconds >= 3600:
        return f'{Seconds // 3600} h {Seconds % 3600 // 60:02d} min'
    if Seconds >= 60:
        return f'{Seconds // 60} min {Seconds % 60:02d} s'
    return f'{Seconds} s'


def ExperimentConditions(Plan):
    """
    Every frequency sweep of the experiment in the order it runs, as the loops in ExperimentCode.py:
    for each flow, each pressure (always lowest first), each gas mix and each power, one sweep.
    NewSetting: the gas mix or pressure changes before this sweep (the pressure is set again).
    NewGas: the flow or gas mix changes too (the gas is set and given GasSettleTime).
    """
    Conditions, Gas = [], None
    for Flow in Plan['Flows']:
        for Pressure in sorted(set(Plan['Pressures'])):
            for Gas2Percent in Plan['Gas2Percents']:
                for i, Power in enumerate(Plan['Powers']):
                    C = {'Flow': Flow, 'Pressure': Pressure, 'Gas2Percent': Gas2Percent, 'Power': Power,
                         'NewSetting': i == 0, 'NewGas': i == 0 and (Flow, Gas2Percent) != Gas}
                    Gas = (Flow, Gas2Percent)
                    Conditions.append(C)
    return Conditions


def PressureSetEstimate(From, To):
    """Rough s for a pressure set point (PressureJob) from From to To mTorr: the final move and its settling,
    plus the turbo-protection steps when it comes down from above TURBO_SAFE_PRESSURE_MTORR."""
    Settle = STABLE_READINGS * max(POLL_PERIOD, PollSeconds()) + 1   # readings that must agree after each wait
    Seconds = SETTLE_TIME + Settle
    Safe = ConF.TURBO_SAFE_PRESSURE_MTORR
    if From is not None and np.isfinite(From) and From > max(To, Safe) + ConF.MAX_DROP_PER_STEP_MTORR:
        Steps = math.ceil((From - max(To, Safe)) / ConF.MAX_DROP_PER_STEP_MTORR) - 1
        Seconds += Steps * (STEP_SETTLE_TIME + Settle)
    return Seconds


def SpectrumIntegrationTimes(Plan):
    """The integration times (us) the experiment's spectra can use: the search range, or just IntegrationTime_us."""
    if Plan['SearchIntegrationTime']:
        return list(range(int(Plan['IntegrationTimeMin_us']), int(Plan['IntegrationTimeMax_us']) + 1,
                          int(Plan['IntegrationTimeStep_us'])))
    return [int(Plan['IntegrationTime_us'])]


def SpectrumEstimate(Plan):
    """Rough s for one spectrum: SpectraToAverage of them averaged (plus a quick one first when searching
    the integration time), each SPECTRUM_READS detector reads of about IntegrationTime_us."""
    Spectra = Plan['SpectraToAverage'] + (1 if Plan['SearchIntegrationTime'] else 0)
    return Spectra * SPECTRUM_READS * (Plan['IntegrationTime_us'] / 1e6 + 0.01) + 0.05


def LangmuirEstimate(Plan):
    """Rough s for one Langmuir measurement at best: LangmuirScansToAgree scans of LangmuirScanSeconds each.
    Every scan that has to be retaken adds one more (up to LangmuirMaxScans)."""
    return Plan['LangmuirScansToAgree'] * (Plan['LangmuirScanSeconds'] + LANGMUIR_SCAN_OVERHEAD)


def FromMainFolder(File):
    """A file's path from the main folder, e.g. 'DataFrames/RFSweepExperiment_.../Spectra/...csv'
    (the whole path if it is somewhere else)."""
    File = pathlib.Path(File).resolve()
    return (File.relative_to(MainFolder) if File.is_relative_to(MainFolder) else File).as_posix()


def ExperimentTimes(Plan, Conditions, StartPressure=None):
    """Rough s for each sweep: [(gas change, pressure set point, sweep), ...], not counting lighting the plasma.
    StartPressure: the chamber now (mTorr), for the first pressure set point. The sweep includes the
    spectra with the spectrometer: one per frequency, or one per read in the added diagnostics experiment, and the
    Langmuir measurements (one per read, at best: see LangmuirEstimate)."""
    Sweep = 0.1 + SweepEstimate(len(Plan['Frequencies']), Plan['ReadsPerStep'], Plan['DwellTime'])   # + pow del
    if Plan.get('Spectrometer'):
        PerFrequency = Plan['ReadsPerStep'] if Plan.get('SpectrumEvery') == 'read' else 1
        Sweep += len(Plan['Frequencies']) * PerFrequency * SpectrumEstimate(Plan)
    if Plan.get('Langmuir'):   # one Langmuir measurement after every read
        Sweep += len(Plan['Frequencies']) * Plan['ReadsPerStep'] * LangmuirEstimate(Plan)
    Pressure, Times = StartPressure, []
    for C in Conditions:
        Gas = Plan['GasSettleTime'] + 0.5 if C['NewGas'] else 0
        Set = PressureSetEstimate(Pressure, C['Pressure']) if C['NewSetting'] else 0
        if C['NewSetting']:
            Pressure = C['Pressure']
        Times.append((Gas, Set, Sweep))
    return Times


def DescribeCondition(Plan, C):
    """'20 sccm, 100 mTorr, 0.2 % N2, 30 W'."""
    Gas2 = f", {C['Gas2Percent']:g} % {Plan['Gas2']['gas']}" if Plan['Gas2'] is not None else ''
    return f"{C['Flow']:g} sccm, {C['Pressure']:g} mTorr{Gas2}, {C['Power']:g} W"


def ExistingExperimentData(File):
    """
    The rows already in an ExperimentData.csv this run is appended to (a DataFrame) and the last sweep
    number in it (0 if it has no rows yet), so the new sweeps are numbered after it.
    Raises ValueError saying what is wrong with the file.
    """
    File = pathlib.Path(File)
    try:
        Rows = pd.read_csv(File)
    except FileNotFoundError:
        raise ValueError(f'{File} is not there any more.') from None
    except pd.errors.EmptyDataError:
        raise ValueError(f'{File.name} is empty: untick Append to write a new file.') from None
    except (OSError, ValueError, UnicodeDecodeError) as e:   # ParserError is a ValueError
        raise ValueError(f'{File.name} could not be read: {e}') from None
    if 'Sweep' not in Rows.columns:
        raise ValueError(f'{File.name} has no Sweep column: pick the ExperimentData.csv of a frequency sweep experiment.')
    Sweeps = pd.to_numeric(Rows['Sweep'], errors='coerce')
    return Rows, int(Sweeps.max()) if Sweeps.notna().any() else 0


SAME_FILE_TEXT = ('The folder to save in already holds the ExperimentData.csv to append to, and this run would write '
                  'its own ExperimentData.csv over it: pick another folder (or none, for a new one).')


def SameFile(A, B):
    """True when the paths A and B are the same file (also when written differently)."""
    try:
        return pathlib.Path(A).resolve() == pathlib.Path(B).resolve()
    except OSError:
        return False


def AppendRun(Target, Own, RunID):
    """
    Add the rows of one run's own ExperimentData.csv (Own) after the rows already in Target (an earlier
    run's ExperimentData.csv, or MasterDataFrame.csv), RunID first. Every value is copied exactly as it was
    written (both are read as text); a column only one of them has is left empty in the other's rows.
    Returns the number of rows added. Raises ValueError if Target already has this run's rows,
    PermissionError if Target is open in Excel (it is then as it was).
    """
    Target, Own = pathlib.Path(Target), pathlib.Path(Own)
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


class ExperimentJob:
    """
    The frequency sweep experiment set up in the experiment window, run by the hardware thread:
    for each flow, each pressure (lowest first), each gas mix and each power (ExperimentConditions):
      1. gas: Gas 1 + Gas 2 = the flow, Gas 2 the given % of it (SetGasMix in RunExperiment.py),
         then GasSettleTime. Skipped when only the pressure or power changes.
      2. pressure: the same PressureJob as the pressure set point, reading the Gas 1 MFC.
         Skipped when only the power changes.
      3. the first time only, light the plasma (as the sweep) and wait for 'Plasma is on',
         unless it is None (you lit it).
      4. the RF frequency sweep at this power (a SweepJob): one CSV per sweep in Sweeps/, every
         read also in ExperimentData.csv. One row per read: every input first, then the time,
         the chamber readings and the PA's (ArrangeRow).
    Every run saves in its own Folder, its rows in its own ExperimentData.csv, appended or not. With
    AppendTo (an earlier run's ExperimentData.csv, or MasterDataFrame.csv) its sweeps are numbered on
    from the last one there (in the Sweep column and the sweep file names), and once it has ended the
    window asks whether to add its rows after the ones in AppendTo now (AppendRun).
    Every row starts with RunID, <FOLDER_PREFIX>_<date>_<time> of the start (the new folder's name too):
    the same in all of this run's rows, appended or not, so runs can be told apart once files are combined.
    With Spectrometer, after the STAT reads of every frequency an Ocean Optics spectrum is taken
    (TakeSpectrum, as MeasureSpectrum in RunExperiment.py) and saved in Spectra/; the rows of that
    frequency get its path from the main folder. The background is taken at the end, once RF is
    off (so it also works when you lit the plasma yourself), and subtracted into each spectrum file.
    RF goes off at the end and on every stop, as for the sweep. With EndSafe the gas goes off
    and the valve opens (in steps above 200 mTorr) too, as ShutDown in RunExperiment.py.
    DiagnosticsJob is this with the diagnostics after every read instead (Plan['SpectrumEvery'] = 'read'): a
    spectrum and / or, with Langmuir, a Langmuir measurement (MeasureLangmuir: the means go in the row, the
    I-V curves in Langmuir/).
    """
    Name, Title, Window = 'the frequency sweep experiment', 'Experiment', 'experiment'   # for messages
    Heading = 'Frequency sweep experiment'   # first line of its section in Notes.txt
    FOLDER_PREFIX = 'RFSweepExperiment'      # new folders: DataFrames/RFSweepExperiment_<date>_<time>

    def __init__(self, Plan, StartPressure=None):
        self.P = dict(Plan)
        self.Conditions = ExperimentConditions(self.P)
        self.Estimate = sum(map(sum, ExperimentTimes(self.P, self.Conditions, StartPressure)))
        self.Total = len(self.Conditions) * len(self.P['Frequencies']) * self.P['ReadsPerStep']
        # RunID: the first column of every row, the same for the whole run, appended or not, so runs can be told apart
        # once files are combined: <FOLDER_PREFIX>_<date>_<time> of the start (RunStamp also names the background file)
        self.RunStamp = time.strftime('%Y%m%d_%H%M%S')
        self.RunID = f'{self.FOLDER_PREFIX}_{self.RunStamp}'
        # Every run saves its files (sweeps, spectra, Langmuir curves, Notes.txt) in its own folder: the one picked, or
        # a new DataFrames/<RunID> (timestamped so runs never overwrite). The rows point to them from the main folder
        # (FromMainFolder). Its rows go in its own ExperimentData.csv there, appended or not: they are added to
        # AppendTo only at the end, when the window asks (AppendRun)
        self.Folder = pathlib.Path(self.P['Folder']) if self.P.get('Folder') else DefaultDataFolder() / self.RunID
        self.OutputFile = self.Folder / 'ExperimentData.csv'
        self.AppendTo = pathlib.Path(self.P['AppendTo']) if self.P.get('AppendTo') else None
        if self.AppendTo is not None:   # read now, for the sweep numbers to follow its last one
            if SameFile(self.AppendTo, self.OutputFile):
                raise ValueError(SAME_FILE_TEXT)
            Earlier, LastSweep = ExistingExperimentData(self.AppendTo)   # ValueError: not started
            self.Previous = len(Earlier)    # its reads now
        else:
            self.Previous, LastSweep = None, 0
        self.FirstSweep = LastSweep + 1     # the number this run's first sweep gets
        self.SweepFolder = self.Folder / 'Sweeps'
        self.Data = []                      # every read of every sweep of this run
        # Spectrometer: a spectrum after the reads of every frequency, or after every read (the added diagnostics experiment)
        self.Spectra = bool(self.P.get('Spectrometer'))
        self.EveryRead = self.Spectra and self.P.get('SpectrumEvery') == 'read'
        self.SpectraFolder = self.Folder / 'Spectra'
        if self.Spectra:
            self.IntegrationTimes = SpectrumIntegrationTimes(self.P)
            self.LastIntegrationTime = int(self.P['IntegrationTime_us'])   # where the search starts
        self.SpectrumFiles = []             # (file, integration time) of every spectrum, for the background
        # Langmuir probe: a measurement after every read (MeasureLangmuir), its I-V curves in Langmuir/
        self.Langmuir = bool(self.P.get('Langmuir'))
        self.LangmuirFolder = self.Folder / 'Langmuir'
        self.LangmuirCount = 0              # Langmuir measurements saved
        self.NextLangmuirCheck = 0          # monotonic time of the next STAT read and gauge poll while it scans
        self.RFOffOK = True                # Hardware.EndSweep: False if RF off failed (no background then)
        self.LightPlasma = self.P['SparkFrequency'] is not None and self.P['SparkPower'] is not None
        self.Lit = not self.LightPlasma     # None: you lit it before starting
        self.Index = 0                      # the sweep running, in self.Conditions
        self.Wait = 0                       # monotonic time the gas has settled
        self.Pressure = self.Current = None   # the PressureJob / SweepJob running
        self.SweepStart = None              # perf_counter at the start, for 'took ... (estimate was ...)'
        self.State = 'begin'   # begin -> next -> gas -> pressure -> (spark -> waiting) -> sweep -> next ...

    def PollStat(self):
        """Should the hardware poll read STAT now? Yes except while a sweep steps (it reads STAT itself),
        so the readings and the reflected-power trip keep going while the gas and pressure are set."""
        return self.Current is None

    def PlasmaOn(self, Hw):
        """'Plasma is on: start' was pressed."""
        self.Lit = True
        self.State = 'sweep'
        Hw.Post('experiment', 'running', 'Plasma on: sweeping...')

    def Tick(self, Hw):
        """Move the experiment along: a gas / pressure check, or one frequency of a sweep. True when done."""
        P, N = self.P, len(self.Conditions)
        if self.State == 'begin':
            self.SweepStart = time.perf_counter()
            self.SweepFolder.mkdir(parents=True, exist_ok=True)   # DataFrames isn't in git, so a fresh copy won't have it
            if self.Spectra:
                self.SpectraFolder.mkdir(exist_ok=True)
            if self.Langmuir:
                self.LangmuirFolder.mkdir(exist_ok=True)
            self.WriteNotes(Hw)
            self.State = 'next'

        C = self.Conditions[self.Index]
        Where = f'Sweep {self.Index + 1} of {N} ({DescribeCondition(P, C)})'
        if self.Previous is not None:
            Where += f', Sweep {self.SweepNumber()} for {self.AppendTo.name}'
        if self.State == 'next':
            Hw.Post('experiment_at', self.Index)
            if not C['NewSetting']:
                self.State = 'sweep'
            elif C['NewGas']:
                self.SetGas(Hw, C)
                self.Wait = time.monotonic() + P['GasSettleTime']
                Hw.Post('experiment', 'running', f"{Where}: gas set, waiting {P['GasSettleTime']:g} s for it to settle")
                self.State = 'gas'
                return False
            else:
                self.State = 'pressure'

        if self.State == 'gas':
            if time.monotonic() < self.Wait:
                return False
            self.State = 'pressure'

        if self.State == 'pressure':
            if self.Pressure is None:
                self.Pressure = PressureJob(C['Pressure'], P['Gas1']['address'])
                Hw.Post('target', C['Pressure'])   # the dashed line on the pressure plot
                Hw.Post('experiment', 'running', f"{Where}: setting {C['Pressure']:g} mTorr "
                                                 '(progress under Pressure set point in the main window)')
            if not self.Pressure.Tick(Hw):
                return False
            self.Pressure = None
            self.State = 'sweep' if self.Lit else 'spark'

        if self.State == 'spark':   # once, at the first condition
            SparkPlasma(Hw, P['SparkFrequency'], P['SparkPower'], self.Title)
            self.State = 'waiting'
            Hw.Post('experiment', 'waiting', f"RF is on at {P['SparkFrequency']} MHz with {P['SparkPower']} W forward. "
                                             'Is the plasma on?')
            return False

        if self.State == 'waiting':   # until Hardware.DoSweepPlasmaOn
            return False

        # 'sweep': one frequency of the sweep at this condition
        if self.Current is None:
            Settings = {'Power': int(C['Power']), 'ReadsPerStep': P['ReadsPerStep'], 'DwellTime': P['DwellTime'],
                        'MaxReflectedPower': P['MaxReflectedPower'], 'SparkFrequency': None, 'SparkPower': None}
            self.Current = SweepJob(Settings, self.SweepFolder / self.SweepFileName(C), Frequencies=P['Frequencies'],
                                    Arrange=lambda Hw, Row, C=C: self.ArrangeRow(Hw, Row, C), OnRead=self.OnRead,
                                    AfterStep=self.TakeSpectrum if self.Spectra and not self.EveryRead else None,
                                    AfterRead=self.MeasureAfterRead if self.EveryRead or self.Langmuir else None,
                                    RunID=self.RunID)
            Hw.Log(f'{self.Title}: {Where}')
            Hw.Post('experiment', 'running', f'{Where}: sweeping...')
        if not self.Current.Tick(Hw):
            return False
        self.Current = None
        self.SaveData(Hw)
        self.Index += 1
        if self.Index >= N:
            return True
        self.State = 'next'
        return False

    def SetGas(self, Hw, C):
        """Total flow C['Flow'] sccm, of which Gas2Percent % is Gas 2 and the rest Gas 1 (SetGasMix in
        RunExperiment.py)."""
        Gas2Flow = C['Flow'] * C['Gas2Percent'] / 100
        ConF.SetGasFlow(Hw.AlicatSer, self.P['Gas1']['address'], C['Flow'] - Gas2Flow)
        if self.P['Gas2'] is not None:
            ConF.SetGasFlow(Hw.AlicatSer, self.P['Gas2']['address'], Gas2Flow)
        Mix = f", {C['Gas2Percent']:g} % {self.P['Gas2']['gas']}" if self.P['Gas2'] is not None else ''
        Hw.Log(f"{self.Title}: gas {C['Flow']:g} sccm total{Mix}")

    def SweepNumber(self):
        """The sweep running, as saved: 1, 2, ... or, when appending, on from the last sweep in the file."""
        return self.FirstSweep + self.Index

    def SweepFileName(self, C):
        """'Sweep_003_20sccm_100mTorr_0.2pctN2_30W.csv'."""
        Gas2 = ''
        if self.P['Gas2'] is not None:
            Gas2 = f"_{C['Gas2Percent']:g}pct" + re.sub(r'[^\w.-]', '', str(self.P['Gas2']['gas']))
        return f"Sweep_{self.SweepNumber():03d}_{C['Flow']:g}sccm_{C['Pressure']:g}mTorr{Gas2}_{C['Power']:g}W.csv"

    def ArrangeRow(self, Hw, Row, C):
        """
        The row saved for one read: the run, every input, then the time and the measurements.
            run           RunID: the same in every row of this run, also in the sweep files
            inputs        Sweep, Flow_sccm, PressureSetpoint_mTorr, Gas1, Gas2, Gas2_Percent,
                          DeliveredPowerSetpoint_W, Frequency_MHz, Read
            time          Time
            chamber       Pressure_Butterfly_mTorr, ValvePosition_percent, <gas>_Flow_sccm for each gas,
                          (the last poll, at most one frequency step old; no triple gauge, as it isn't
                          read while the PA is in use)
            PA            ForwardPower_W, ReversePower_W, Gamma, THERM3_C, then everything else STAT reports
            spectrometer  Spectrum_File (from the main folder), Spectrum_IntegrationTime_us, Spectrum_MaxCounts,
                          Spectrum_Saturated, and at the end Spectrum_Background_File (TakeSpectrum, TakeBackground)
            Langmuir      Langmuir_File (from the main folder), Langmuir_Agreed, Langmuir_Vp_V, Langmuir_Vf_V,
                          Langmuir_Ne, Langmuir_Te_eV (MeasureLangmuir)
        Row is the row the sweep made (RFFrequencySweep.py's columns).
        """
        L = Hw.Latest
        Inputs = {'RunID': self.RunID,
                  'Sweep': self.SweepNumber(), 'Flow_sccm': C['Flow'], 'PressureSetpoint_mTorr': C['Pressure'],
                  'Gas1': self.P['Gas1']['gas'], 'Gas2': self.P['Gas2']['gas'] if self.P['Gas2'] is not None else None,
                  'Gas2_Percent': C['Gas2Percent'], 'DeliveredPowerSetpoint_W': Row['DeliveredPowerSetpoint_W'],
                  'Frequency_MHz': Row['Frequency_MHz'], 'Read': Row['Read'], 'Time': Row['Time']}
        Chamber = {'Pressure_Butterfly_mTorr': L.get('Pressure', np.nan), 'ValvePosition_percent': L.get('Valve', np.nan)}
        for Gas in (self.P['Gas1'], self.P['Gas2']):
            if Gas is not None:
                Chamber[f"{Gas['gas']}_Flow_sccm"] = L.get('Flows', {}).get(Gas['address'], np.nan)
        if 'Triple' in L:
            Chamber[f'Pressure_TripleGauge_{TRIPLE_GAUGE_UNIT}'] = L['Triple']
        PA = {Key: Value for Key, Value in Row.items() if Key not in Inputs}   # forward, reverse, Gamma, THERM3, STAT
        return {**Inputs, **Chamber, **PA}

    def OnRead(self, Hw, Row, Stat):
        self.Data.append(Row)
        Hw.Post('experiment_read', Row, Stat, len(self.Data), self.Total)

    # ---------- spectrometer ----------
    def FindIntegrationTime(self, Hw):
        """
        The integration time for this frequency (SearchIntegrationTime), as FindIntegrationTime in
        RunExperiment.py: a quick spectrum at the last time used, scaled so its highest peak would sit at
        TargetCounts, then the nearest of IntegrationTimes. A saturated one is tried again at the shorter
        time (a saturated peak reads low, so one scaling can still be too long).
        """
        Time = self.LastIntegrationTime
        for Try in range(3):
            (_, Intensity, _), _ = Hw.Captured(ConF.TakeSpectra, Hw.Spec, Time)
            Peak = float(np.max(Intensity))
            Ideal = Time * self.P['TargetCounts'] / Peak if Peak > 0 else self.IntegrationTimes[-1]
            Best = min(self.IntegrationTimes, key=lambda T: abs(T - Ideal))
            Done = Peak < SATURATION_COUNTS or Best >= Time   # not saturated, or already the shortest it can go
            Time = Best
            if Done:
                break
        self.LastIntegrationTime = Time
        return Time

    def TakeSpectrum(self, Hw, Freq, Read=None):
        """SweepJob.AfterStep (Read None): an averaged spectrum at this frequency, saved as
        Spectra/Sweep_003_20sccm_100mTorr_0.2pctN2_30W_2450MHz.csv. In the added diagnostics experiment it is AfterRead, one
        spectrum per read: ..._2450MHz_r2.csv is read 2's. Returns the columns for the rows."""
        if Hw.Spec is None:
            raise RuntimeError('the spectrometer is not connected any more (Rescan devices)')
        P = self.P
        Time = self.FindIntegrationTime(Hw) if P['SearchIntegrationTime'] else self.IntegrationTimes[0]
        (Wavelength, Intensity), _ = Hw.Captured(ConF.TakeAveragedData, Hw.Spec, Time, P['SpectraToAverage'])
        Stem = f"{pathlib.Path(self.SweepFileName(self.Conditions[self.Index])).stem}_{Freq}MHz"
        File = self.SpectraFolder / (Stem + ('' if Read is None else f'_r{Read}') + '.csv')
        pd.DataFrame({'Wavelength_nm': Wavelength, 'Intensity_counts': Intensity}).to_csv(File, index=False)
        self.SpectrumFiles.append((File, Time))
        MaxCounts = float(np.max(Intensity))
        Saturated = MaxCounts >= SATURATION_COUNTS
        Hw.Post('experiment_spectrum', Freq, Read, Time, MaxCounts, Saturated)
        return {'Spectrum_File': FromMainFolder(File), 'Spectrum_IntegrationTime_us': Time,
                'Spectrum_MaxCounts': MaxCounts, 'Spectrum_Saturated': Saturated}

    def MeasureAfterRead(self, Hw, Freq, Read):
        """SweepJob.AfterRead: the read's spectrum, then its Langmuir measurement (each if ticked)."""
        Extra = self.TakeSpectrum(Hw, Freq, Read) if self.EveryRead else {}
        if self.Langmuir:
            Extra.update(self.MeasureLangmuir(Hw, Freq, Read))
        return Extra

    # ---------- Langmuir probe ----------
    def MeasureLangmuir(self, Hw, Freq, Read):
        """
        A Langmuir measurement after the read's spectrum, as MeasureLangmuir in RunExperiment.py: scans until
        LangmuirScansToAgree scans agree (ConF.ScanAndCheckLangmuirData). The row gets their mean Vp, Vf, Ne and
        Te, and the path of Langmuir/Sweep_003_..._2450MHz_r2.csv with the I-V curves (ConF.LangmuirSummary: the
        mean and each scan, or every scan with the values NaN when none agree). If the Impedans server stops
        answering the row gets NaN and no file, and the experiment goes on. While it scans, LangmuirWait keeps
        Stop, RF off, the reflected-power check and the gauge readings going.
        """
        P = self.P
        Hw.Post('experiment_langmuir', f'Langmuir: scanning at {Freq} MHz, read {Read}...', False)
        self.NextLangmuirCheck = time.monotonic() + PA_POLL_PERIOD
        try:
            (Scans, Means), _ = Hw.Captured(lambda: ConF.ScanAndCheckLangmuirData(
                P['LangmuirURL'], MaxScans=P['LangmuirMaxScans'], NumAgree=P['LangmuirScansToAgree'],
                Tolerance=P['LangmuirTolerance'], OnWait=lambda: self.LangmuirWait(Hw)))
        except (SweepStopped, SweepTripped):
            raise
        except Exception as e:
            Text = f'Langmuir failed at {Freq} MHz, read {Read} ({e}): saved as NaN, going on'
            Hw.Log(f'{self.Title}: {Text}')
            Hw.Post('experiment_langmuir', Text, True)
            Values, _ = ConF.LangmuirSummary(None, None)
            return {'Langmuir_File': '', **Values}
        Values, Curves = ConF.LangmuirSummary(Scans, Means)   # the same columns as RunExperiment.py
        Stem = f"{pathlib.Path(self.SweepFileName(self.Conditions[self.Index])).stem}_{Freq}MHz_r{Read}"
        File = self.LangmuirFolder / (Stem + '.csv')
        Curves.to_csv(File, index=False)
        self.LangmuirCount += 1
        if Means is not None:
            Text = (f"Last Langmuir: {Freq} MHz, read {Read}: {len(Scans)} scans agree, "
                    f"Vp {Values['Langmuir_Vp_V']:.2f} V, Vf {Values['Langmuir_Vf_V']:.2f} V, "
                    f"Ne {Values['Langmuir_Ne']:.3g}, Te {Values['Langmuir_Te_eV']:.2f} eV")
        else:
            Text = (f"Last Langmuir: {Freq} MHz, read {Read}: no {P['LangmuirScansToAgree']} of {len(Scans)} scans "
                    f"agreed within {P['LangmuirTolerance'] * 100:g} %. Values NaN, the curves are saved")
            Hw.Log(f'{self.Title}: {Text}')
        Hw.Post('experiment_langmuir', Text, Means is None)
        return {'Langmuir_File': FromMainFolder(File), **Values}

    def LangmuirWait(self, Hw):
        """
        ScanLangmuir's OnWait, about every 0.25 s while the Langmuir probe scans. The hardware thread is busy with
        the scans, so nothing else would run: Stop or RF off stop the experiment at once (SweepStop), and every
        PA_POLL_PERIOD s a STAT read checks the reflected power against MaxReflectedPower, as every read of the
        sweep does, and the gauges are read so the main window's readings, plots and the rows stay current.
        """
        if Hw.SweepStop.is_set():
            raise SweepStopped()
        if time.monotonic() < self.NextLangmuirCheck:
            return
        Stat = self.Current.ReadStat(Hw)
        if Stat:
            Hw.Post('pa_stat', Stat)
        if Stat.get('Reverse W', 0) > self.P['MaxReflectedPower']:
            raise SweepTripped(f"reflected power {Stat['Reverse W']} W is above {self.P['MaxReflectedPower']} W "
                               '(during a Langmuir scan)')
        Hw.Poll()   # the gauges; no STAT read there while the sweep runs (PollStat)
        self.NextLangmuirCheck = time.monotonic() + PA_POLL_PERIOD

    def TakeBackground(self, Hw):
        """At the end, RF off: the background (plasma off) at every integration time the spectra used, saved as
        Spectra/Background_<date>_<time>.csv (a column each) and subtracted into each spectrum file as
        BackgroundSubtracted_counts. The rows get the background file's path."""
        if not self.SpectrumFiles:
            return
        if Hw.Spec is None or not self.RFOffOK:
            Hw.Log(f'{self.Title}: no spectrometer background (' + ('RF off failed, the plasma may be on' if not self.RFOffOK
                   else 'the spectrometer is not connected') + '): the spectra are saved without it')
            return
        Times = sorted({Time for _, Time in self.SpectrumFiles})
        Hw.Log(f"{self.Title}: spectrometer background (RF off) at {', '.join(str(T) for T in Times)} us")
        time.sleep(0.5)   # RF has only just gone off
        Backgrounds = {}
        for Time in Times:
            (Wavelength, Backgrounds[Time]), _ = Hw.Captured(ConF.TakeAveragedData, Hw.Spec, Time,
                                                              self.P['SpectraToAverage'])
        BackgroundFile = self.SpectraFolder / f'Background_{self.RunStamp}.csv'
        pd.DataFrame({'Wavelength_nm': Wavelength,
                      **{f'Background_{T}us_counts': B for T, B in Backgrounds.items()}}).to_csv(BackgroundFile, index=False)
        for File, Time in self.SpectrumFiles:
            Spectrum = pd.read_csv(File)
            Spectrum['BackgroundSubtracted_counts'] = Spectrum['Intensity_counts'].to_numpy() - Backgrounds[Time]
            Spectrum.to_csv(File, index=False)
        Path = FromMainFolder(BackgroundFile)
        for Row in self.Data:
            if 'Spectrum_File' in Row:
                Row['Spectrum_Background_File'] = Path

    def SaveData(self, Hw):
        """Write every read of this run to its own ExperimentData.csv (after each sweep and at the end; each
        sweep's own CSV is saved after every read), appending or not. If the file is open in Excel the save
        fails: it warns and carries on, the next save writes every row."""
        if not self.Data:
            return
        Rows = pd.DataFrame(self.Data)
        try:
            Rows.to_csv(self.OutputFile, index=False)
        except PermissionError:
            Hw.Log(f'!!! Could not save {self.OutputFile.name}: close it in Excel. Nothing is lost, '
                   'the next save writes every row. !!!')

    def WriteNotes(self, Hw):
        """Notes.txt in the folder: what this run is ('a': a run in the same folder adds its own section)."""
        P = self.P
        Gas2 = 'None' if P['Gas2'] is None else f"{P['Gas2']['gas']} (MFC {P['Gas2']['address']})"
        Spark = (f"{P['SparkFrequency']} MHz, {P['SparkPower']} W forward" if self.LightPlasma
                 else 'None (lit by hand before starting)')
        # What each measurement is: a STAT read, plus the diagnostics taken with every read
        WithRead = (['a spectrum'] if self.EveryRead else []) + (['a Langmuir measurement'] if self.Langmuir else [])
        Measurement = (f"Measurements per frequency (each {AndList(['a STAT read', *WithRead])})" if WithRead
                       else 'STAT reads per frequency')
        Lines = [f"{self.Heading} started {time.strftime('%Y-%m-%d %H:%M:%S')}",
                 f'Run ID: {self.RunID} (the RunID column of its rows)',
                 f"Notes: {P['Notes']}",
                 f"Gas 1: {P['Gas1']['gas']} (MFC {P['Gas1']['address']}), Gas 2: {Gas2}",
                 f"Flow rates (sccm): {', '.join(f'{V:g}' for V in P['Flows'])}",
                 f"Pressures (mTorr, run lowest first): {', '.join(f'{V:g}' for V in sorted(set(P['Pressures'])))}",
                 f"Gas 2 (% of the total flow): {', '.join(f'{V:g}' for V in P['Gas2Percents'])}",
                 f"Delivered powers (W): {', '.join(f'{V:g}' for V in P['Powers'])}",
                 f"Frequencies (MHz): {', '.join(f'{V:g}' for V in P['Frequencies'])}",
                 Measurement + f": {P['ReadsPerStep']}, wait after each frequency change: "
                 f"{P['DwellTime']:g} s, stop above {P['MaxReflectedPower']} W reflected",
                 f"Wait after changing the gas: {P['GasSettleTime']:g} s",
                 f'Lighting the plasma: {Spark}',
                 f'Pressure-flow curves: {Hw.CurveFile}',
                 f'{len(self.Conditions)} sweeps, {self.Total} reads, estimated {Duration(self.Estimate)}',
                 'At the end: RF off' + (', gas off and the valve opened' if P['EndSafe'] else
                                         ' (gas and valve left as they are)')]
        if self.Spectra:
            Lines.append(f"Spectrometer: a spectrum at every {'measurement' if self.EveryRead else 'frequency'} in "
                         f"Spectra/, {P['SpectraToAverage']} averaged, "
                         'integration time ' + (f"searched for {P['TargetCounts']:.0f} counts among "
                         f"{P['IntegrationTimeMin_us']:g}-{P['IntegrationTimeMax_us']:g} us in "
                         f"{P['IntegrationTimeStep_us']:g} us steps" if P['SearchIntegrationTime'] else
                         f"{P['IntegrationTime_us']:g} us") + f'. Background at the end (RF off): Background_{self.RunStamp}.csv')
        if self.Langmuir:
            Lines.append(f"Langmuir probe: {P['LangmuirURL']}, scan settings as selected in the Impedans software. After "
                         f"every spectrum, the mean of {P['LangmuirScansToAgree']} scans agreeing within "
                         f"{P['LangmuirTolerance'] * 100:g} % (at most {P['LangmuirMaxScans']} scans). I-V curves in Langmuir/")
        if self.Previous is not None:
            Lines.append(f'To append to {self.AppendTo} (asked at the end), after its {self.Previous} earlier reads: '
                         f'this run is Sweep {self.FirstSweep}-{self.FirstSweep + len(self.Conditions) - 1}')
        with open(self.Folder / 'Notes.txt', 'a', encoding='utf-8') as File:
            File.write('\n'.join(Lines) + '\n')

    def Summary(self, Why):
        """How it went, for the log and the experiment window. Why: None when every sweep was done."""
        Parts = [f'{self.Title} finished, RF off' if Why is None else f'{self.Title} stopped: {Why}']
        Reads = f"{len(self.Data)} read{'s' if len(self.Data) != 1 else ''}"
        if not self.Data:
            Parts.append('No data saved' + (f' ({self.AppendTo.name} is as it was)' if self.AppendTo is not None else ''))
        elif self.AppendTo is not None:
            Parts.append(f'{Reads} ({self.Index} of {len(self.Conditions)} sweeps complete, from Sweep {self.FirstSweep}) '
                         f'saved in {self.Folder}, not yet added to {self.AppendTo.name}')
        else:
            Parts.append(f'{Reads} ({self.Index} of {len(self.Conditions)} sweeps complete) saved in {self.Folder}')
        if self.SpectrumFiles:
            Parts.append(f'{len(self.SpectrumFiles)} spectra in {self.SpectraFolder.name}/')
        if self.LangmuirCount:
            Parts.append(f'{self.LangmuirCount} Langmuir measurements in {self.LangmuirFolder.name}/')
        if self.SweepStart is not None:   # compare with the estimate to tune it
            Parts.append(f'Took {Duration(time.perf_counter() - self.SweepStart)} '
                         f'(estimate was {Duration(self.Estimate)})')
        return '. '.join(Parts)

    def Finish(self, Hw, Text, EndActions):
        """At the end, on a stop, an error or a trip (RF is already off): save every read, add how it
        ended to Notes.txt and, with EndSafe, gas off and open the valve, as ShutDown in RunExperiment.py.
        EndActions False: leave the gas and valve to whoever stopped it (closing the GUI, All gas off).
        With the spectrometer, the background first (RF is off now), so the saved rows have its path."""
        try:
            self.TakeBackground(Hw)
        except Exception as e:
            Hw.Log(f'{self.Title}: spectrometer background failed ({e}): the spectra are saved without it')
        self.SaveData(Hw)
        if self.Folder.exists():
            try:
                with open(self.Folder / 'Notes.txt', 'a', encoding='utf-8') as File:
                    File.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {Text}\n\n")
            except OSError:
                pass
        if EndActions and self.P['EndSafe']:
            if Hw.AlicatSer is not None:
                Hw.DoGasOff()
            if Hw.Butterfly is not None:
                Hw.Log(f'{self.Title}: opening the valve (in steps above '
                       f'{ConF.TURBO_SAFE_PRESSURE_MTORR} mTorr)')
                Hw.StartJob(ValveJob(100))


class DiagnosticsJob(ExperimentJob):
    """
    The added diagnostics experiment (RunExperiment.py) set up in the 'Added diagnostics' window, run by the
    hardware thread. The same steps as ExperimentJob (gas, pressure, lighting the plasma once, then each power),
    but at every frequency it takes ReadsPerStep measurements (NData in RunExperiment.py), each a STAT read and
    then the diagnostics ticked on step 1 of its window (none after a read over MaxReflectedPower):
      Spectrometer  an Ocean Optics spectrum: Spectra/Sweep_003_..._2450MHz_r2.csv is read 2's at 2450 MHz.
                    The background is taken at the end, once RF is off, as in ExperimentJob.
      Langmuir      a Langmuir measurement (ExperimentJob.MeasureLangmuir), after the spectrum if there is one.
    With none ticked it is just the STAT reads. The rows have the same columns as the frequency sweep
    experiment's, so the same scripts read them: Sweep is the condition (flow, pressure, gas mix, power) and Read
    the measurement at that frequency.
    """
    Name, Title = 'the added diagnostics experiment', 'Added diagnostics'
    Heading = 'Added diagnostics experiment (RunExperiment.py in the GUI)'
    FOLDER_PREFIX = 'DiagnosticsExperiment'

    def __init__(self, Plan, StartPressure=None):
        super().__init__({**Plan, 'SpectrumEvery': 'read'}, StartPressure)


EXPERIMENT_JOBS = {'experiment': ExperimentJob, 'diagnostics': DiagnosticsJob}   # Plan['Kind'] -> what runs it


def AskLangmuir(URL):
    """Start asking the Impedans software's server at URL whether it answers (GET /info), in a thread of its own,
    for Hardware.Poll. Returns (thread, result): once the thread is done, result['Answer'] is True, or the
    exception saying why not. Prints nothing (it isn't the hardware thread's print)."""
    Result = {}

    def Ask():
        try:
            Reply = requests.get(f'{URL}/info', timeout=LANGMUIR_CHECK_TIMEOUT)
            Reply.raise_for_status()
            Result['Answer'] = True
        except Exception as e:
            Result['Answer'] = ConnectionError(f'no answer from the Langmuir server at {URL} ({type(e).__name__})')
    Thread = threading.Thread(target=Ask, name='LangmuirCheck', daemon=True)
    Thread.start()
    return Thread, Result


# ==========================================
# Hardware thread: owns every serial port
# ==========================================
class Hardware(threading.Thread):
    """
    Runs queued commands, reads every gauge once per POLL_PERIOD and moves the
    current job along. It talks to the window only through the Events queue.
    """

    def __init__(self):
        super().__init__(daemon=True, name='ChamberHardware')
        self.Commands = queue.Queue()
        self.Events = queue.Queue()
        self.Butterfly = self.AlicatSer = self.VGC = None
        self.Spec = None            # Ocean Optics spectrometer (seabreeze), for the experiment's spectra
        self.MFCs = []              # [{'address': 'A', 'gas': 'Ar'}, ...]
        self.Ports = {}             # device -> text for the device list
        self.CommandedValve = None  # last position this GUI sent (None = unknown)
        self.Latest = {}
        self.History = deque(maxlen=1000)   # (monotonic time, butterfly mTorr) for settling checks
        self.Job = None
        self.Curves = None
        self.CurveFile = None       # pathlib.Path of the CSV the curves came from
        # Reads that are failing: read name -> (device key, why, time.time() it started), e.g.
        # {'MFC B': ('Alicat', 'Error reading flow rate: ...', 1765400000.0)}. While a device has one, its light
        # in the device list is red (LostDevices); PostedLost is what the window was last told
        self.Failing = {}
        self.PostedLost = {}
        self.SpecCheckTime = SPEC_CHECK_TIME_US   # integration time sent to see that the spectrometer answers
        self.NextSpecCheck = 0      # monotonic time of the next spectrometer check
        # Langmuir probe: the Impedans software's server (a network address, not a port). Rescan asks it at
        # LangmuirURL (LangmuirURL in ControlFunctions.py to start with; Connect in the added diagnostics window changes
        # it until the GUI is closed)
        self.LangmuirURL = ConF.LangmuirURL
        self.LangmuirOK = False     # it answered at the last Rescan / Connect
        self.NextLangmuirCheck = 0  # monotonic time of the next check that it still answers
        self.LangmuirCheck = None   # (thread, result) of the check under way (AskLangmuir)
        self.Running = True
        # RF power amplifier: the InitializePa module once imported, and what was found
        self.PA = None
        self.PAText = None          # text for the device list; None = no PA connected
        self.PAMaxPower = PA_MAX_POWER
        self.PATried = False        # has Initialize PA been pressed yet
        self.PAInit = None          # what PA.InitilizePAs() returned ('things')
        self.NextPARead = 0         # monotonic time of the next STAT read
        self.PALast = None          # last good STAT values
        self.PAMisses = 0           # STAT reads in a row that failed
        self.Tripped = False        # RF was turned off by the reflected-power trip (logged once per trip)
        self.RFOn = False           # RF is on, as far as this window knows (the 'rf' events: Post)
        self.TriplePaused = False   # the triple gauge isn't being read: the PA is in use (Poll)
        self.Capturing = None      # list while prints are being collected instead of logged
        # The RF job while one runs: a SweepJob (RF frequency sweep) or an ExperimentJob (frequency sweep
        # experiment). Only one at a time, as both use the PA. SweepStop is the flag the windows set for
        # Stop (read between STAT reads, so a step stops without waiting for its turn in the command queue)
        self.Sweep = None
        self.SweepStop = threading.Event()

    # ---------- messages to the window ----------
    def Post(self, Kind, *Data):
        if Kind == 'rf':   # True: on. False or 'tripped': off. None: not known (taken as off)
            self.RFOn = Data[0] is True
        self.Events.put((Kind, *Data))

    def Log(self, Text):
        self.Post('log', Text)

    def Status(self, Text):
        self.Post('status', Text)

    def ConsoleLine(self, Line):
        """A line this thread printed (from ConsoleFilter)."""
        if self.Capturing is not None:
            self.Capturing.append(Line)
        else:
            self.Log(Line)

    def Captured(self, Function, *Args):
        """Run Function with this thread's prints collected instead of logged: (result, printed lines)."""
        Outer, self.Capturing = self.Capturing, []   # Outer: so it also works inside another Captured
        try:
            Result = Function(*Args)
        finally:
            Lines, self.Capturing = self.Capturing, Outer
        return Result, Lines

    # ---------- main loop ----------
    def run(self):
        try:
            self.LoadCurves(ConF.ARGON_CURVE_FILE)

            NextPoll = 0
            while self.Running:
                try:
                    Command = self.Commands.get(timeout=max(0, NextPoll - time.monotonic()))
                except queue.Empty:
                    Command = None
                if Command:
                    self.RunCommand(*Command)
                    continue
                NextPoll = time.monotonic() + POLL_PERIOD
                if self.LangmuirOK or any(D is not None for D in (self.Butterfly, self.AlicatSer, self.VGC, self.Spec,
                                                                  self.PAText)):
                    self.Poll()
                    self.TickJob()
                    self.TickSweep()
        except Exception as e:
            self.Log(f'Hardware thread stopped: {e}')
            self.ClosePA(RFOff=True)   # nothing would be watching the plasma any more
        finally:
            self.ClosePorts()
            self.ClosePA()
            self.Post('closed')

    def RunCommand(self, Name, *Args):
        try:
            getattr(self, 'Do' + Name)(*Args)
        except Exception as e:
            self.Log(f'{Name} failed: {e}')

    # ---------- readings ----------
    def TryRead(self, Device, Name, Read):
        """
        Value, or NaN if the read fails. Logs once when a read starts / stops failing, and while any read of
        Device (a key of DEVICES) fails, its light in the device list is red (Poll tells the window).
        What the read prints is kept out of the log, as a failing read prints on every poll: the first
        failure's line says what it printed.
        """
        Outer, self.Capturing = self.Capturing, []
        try:
            Value = Read()
        except Exception as e:
            if Name not in self.Failing:
                Why = self.Capturing[-1] if self.Capturing else (str(e) or type(e).__name__)
                self.Failing[Name] = (Device, Why, time.time())
                self.Log(f'{Name}: read failed ({Why})')
            return math.nan
        finally:
            self.Capturing = Outer
        if self.Failing.pop(Name, None) is not None:
            self.Log(f'{Name}: reading again')
        return Value

    def LostDevices(self):
        """{device key: text} for each connected device that has stopped answering, e.g. {'Alicat':
        'Not responding since 14:02:11 (MFC B): Error reading flow rate: ...'}. Its light is red."""
        Lost = {}
        for Name, (Device, Why, Since) in sorted(self.Failing.items(), key=lambda Item: Item[1][2]):
            Lost.setdefault(Device, ([], Why, Since))[0].append(Name)   # the first failure says why
        Text = {}
        for Device, (Names, Why, Since) in Lost.items():
            Why = Why if len(Why) <= 140 else Why[:137] + '...'   # the whole of it is in the log
            Text[Device] = (f"Not responding since {time.strftime('%H:%M:%S', time.localtime(Since))} "
                            f"({', '.join(Names)}): {Why}")
        return Text

    def ReadFlow(self, Address):
        Flow = ConF.ReadGasFlow(self.AlicatSer, Address)   # float, or the raw reply if it can't be parsed
        if not isinstance(Flow, (int, float)):
            raise ValueError(f'reply {Flow!r}')
        return float(Flow)

    def Poll(self):
        Start = time.monotonic()
        R = {'Time': time.time()}
        if self.Butterfly is not None:
            R['Pressure'] = self.TryRead('Butterfly', 'Butterfly pressure',
                                         lambda: ConF.ReadButterflyPressure_mTorr(self.Butterfly))
            R['Valve'] = self.TryRead('Butterfly', 'Valve position',
                                      lambda: ConF.ToNumber(ConF.ReadValvePosition(self.Butterfly)))
        if self.AlicatSer is not None:
            R['Flows'] = {M['address']: self.TryRead('Alicat', f'MFC {M["address"]}',
                                                     lambda A=M['address']: self.ReadFlow(A))
                          for M in self.MFCs}
        RecentPolls.append(time.monotonic() - Start)   # for the time estimates: every sweep step waits for this
        # The triple gauge isn't read while the PA is in use (RF on, or a sweep or experiment running): with argon
        # flowing it doesn't answer, and every read waited 2 s for its timeout (every sweep step waited for it),
        # and its ion gauge isn't wanted with the plasma on. So it isn't in the time above either
        if self.VGC is not None:
            Paused = self.RFOn or self.Sweep is not None
            if Paused != self.TriplePaused:
                self.TriplePaused = Paused
                self.Log('Triple gauge: not read while the PA is in use (RF on, or a sweep or experiment running)'
                         if Paused else 'Triple gauge: read again')
            if Paused:
                self.Failing.pop('Triple gauge', None)   # not read, so its light doesn't go red
                R['TriplePaused'] = True
            else:
                R['Triple'] = self.TryRead('VGC', 'Triple gauge', lambda: ConF.ReadPressureVGC501(self.VGC))
        # The spectrometer isn't read every poll: every SPEC_CHECK_PERIOD s it is sent an integration time, to see
        # that it still answers. Not while an experiment takes spectra with it (a failure there stops it anyway)
        if self.Spec is not None and Start >= self.NextSpecCheck and not getattr(self.Sweep, 'Spectra', False):
            self.NextSpecCheck = Start + SPEC_CHECK_PERIOD
            self.TryRead('Spectrometer', 'Spectrometer', lambda: self.Spec.integration_time_micros(self.SpecCheckTime))
        # The Langmuir probe's server: every LANGMUIR_CHECK_PERIOD s, is it still answering? Asked in a thread of
        # its own (AskLangmuir: a server that has gone takes seconds to say so, and the readings would wait for it),
        # the answer taken at the next poll after it comes. Not while an experiment scans with it (that waits for
        # the scans, and a failure there shows in its window)
        if self.LangmuirOK and not getattr(self.Sweep, 'Langmuir', False):
            if self.LangmuirCheck is not None and not self.LangmuirCheck[0].is_alive():
                Answer, self.LangmuirCheck = self.LangmuirCheck[1].get('Answer'), None
                def Answered(Answer=Answer):
                    if Answer is not True:
                        raise Answer if isinstance(Answer, Exception) else ConnectionError('no answer')
                self.TryRead('Langmuir', 'Langmuir probe', Answered)
            if self.LangmuirCheck is None and Start >= self.NextLangmuirCheck:
                self.NextLangmuirCheck = Start + LANGMUIR_CHECK_PERIOD
                self.LangmuirCheck = AskLangmuir(self.LangmuirURL)
        # While a sweep steps it reads STAT itself (and posts those readings), so no STAT read here then
        if self.PAText is not None and Start >= self.NextPARead and (self.Sweep is None or self.Sweep.PollStat()):
            self.NextPARead = Start + PA_POLL_PERIOD - 0.1   # 0.1 s slack so it keeps step with the poll
            R['PA'] = self.ReadPA()
        self.Latest = R
        self.History.append((time.monotonic(), R.get('Pressure', math.nan)))
        self.Post('reading', R)
        if self.LostDevices() != self.PostedLost:   # a device stopped or started answering: its light changes
            self.PostDevices()

    def TickJob(self):
        if self.Job is None:
            return
        try:
            Finished = self.Job.Tick(self)
        except Exception as e:
            self.Status(f'Stopped: {e}')
            self.Log(f'Stopped: {e}')
            Finished = True
        if Finished:
            self.Job = None
            self.Post('job', False)

    def StartJob(self, Job):
        if 'Pressure' not in self.Latest:
            self.Poll()   # jobs decide on the current pressure, so get one first
        if self.Job is not None:
            self.Log('Previous set point cancelled')
        self.Job = Job
        self.Post('job', True)
        self.TickJob()

    def SetValve(self, Position):
        ConF.SafeSetValvePosition(self.Butterfly, Position)   # refuses anything below 0.5 %
        self.CommandedValve = Position
        self.Post('valve_set', Position)

    # ---------- connections ----------
    def DoConnect(self):
        self.ClosePorts()
        self.Post('scanning', True)
        try:
            Found, Port = ConF.FindMFCs()
            self.AlicatSer = ConF.ConnectToMFCs(Port)
            self.MFCs = [{'address': D['address'], 'gas': D['gas']} for D in Found if D['port'] == Port]
            self.Ports['Alicat'] = Port
            self.Log(f'Alicat MFCs on {Port}: ' + ', '.join(f'{M["address"]} ({M["gas"]})' for M in self.MFCs))
        except Exception:
            self.AlicatSer, self.MFCs = None, []
            self.Log('No Alicat MFCs found')
        try:
            self.Butterfly = ConF.ConnectToButterfly()
            Serial = ConF.send_command(self.Butterfly, 'GSN')
            self.Ports['Butterfly'] = f'{self.Butterfly.port}   {Serial}'
            self.Log(f'Butterfly controller on {self.Butterfly.port}')
        except Exception:
            self.Butterfly = None
            self.Log('No butterfly controller found')
        try:
            self.VGC = ConF.ConnectToVGC501()
            self.Ports['VGC'] = self.VGC.port
            self.Log(f'Triple gauge on {self.VGC.port}')
        except Exception:
            self.VGC = None
            self.Log('No triple gauge found')
        if ConF.list_devices is None:   # ControlFunctions sets it to None when seabreeze isn't installed
            self.Log('No spectrometer: seabreeze is not installed (pip install seabreeze)')
        else:
            try:
                self.Spec, _ = self.Captured(ConF.ConnectOceanOptics)   # None when none is plugged in
            except Exception as e:
                self.Spec = None
                self.Log(f'Spectrometer: {e}')
            if self.Spec is not None:
                Model, Serial = getattr(self.Spec, 'model', 'Ocean Optics'), getattr(self.Spec, 'serial_number', '')
                self.Ports['Spectrometer'] = f'{Model}   {Serial}'.strip()
                self.Log(f"Spectrometer: {self.Ports['Spectrometer']}")
                try:   # an integration time it accepts, for the check that it still answers (Poll)
                    Low, High = self.Spec.integration_time_micros_limits   # its fixed limits: nothing is sent
                    self.SpecCheckTime = int(min(max(SPEC_CHECK_TIME_US, Low), High))
                except Exception:
                    self.SpecCheckTime = SPEC_CHECK_TIME_US
                self.NextSpecCheck = time.monotonic() + SPEC_CHECK_PERIOD
            else:
                self.Log('No Ocean Optics spectrometer found')
        self.ConnectLangmuir()
        self.CommandedValve = None
        self.PostDevices()
        self.Post('scanning', False)

    def ConnectLangmuir(self):
        """Does the Impedans software's server answer at LangmuirURL? Then the Langmuir probe is connected:
        its address and serial number go in the device list. Returns what it found, for the log and Connect."""
        self.Failing.pop('Langmuir probe', None)
        self.LangmuirCheck = None   # a check under way may have asked another address
        try:
            Serial, _ = self.Captured(ConF.ConnectToLangmuir, self.LangmuirURL)
        except Exception as e:
            self.LangmuirOK = False
            self.Ports.pop('Langmuir', None)
            Text = f'No Langmuir probe server answering at {self.LangmuirURL} ({type(e).__name__})'
            self.Log(Text)
            return Text
        self.LangmuirOK = True
        self.Ports['Langmuir'] = f'{self.LangmuirURL}   serial {Serial}'
        self.NextLangmuirCheck = time.monotonic() + LANGMUIR_CHECK_PERIOD
        Text = f'Langmuir probe: serial number {Serial} at {self.LangmuirURL}'
        self.Log(Text)
        return Text

    def DoLangmuirConnect(self, URL):
        """Connect in the added diagnostics window: use the Impedans server at URL from now on. Posts
        ('langmuir_connect', answered, text) for the window, after the device list."""
        if getattr(self.Sweep, 'Langmuir', False):
            self.Post('langmuir_connect', False, 'Not now: an experiment is scanning with the Langmuir probe')
            return
        self.LangmuirURL = URL
        Text = self.ConnectLangmuir()
        self.PostDevices()
        self.Post('langmuir_connect', self.LangmuirOK, Text)

    def DoDisconnect(self):
        self.ClosePorts()
        if self.PAText is not None:
            self.ClosePA(RFOff=True)
            self.Log('RF turned off and the PA let go')
        self.PATried = False   # shows 'press Initialize PA', not 'not found'
        self.PostDevices()
        self.Log('Disconnected')

    def ClosePorts(self):
        if isinstance(self.Sweep, ExperimentJob):   # it can't go on without the gas and the valve
            self.EndSweep('devices disconnected', EndActions=False)
        if self.Job is not None:
            self.Job = None
            self.Post('job', False)
        for Ser in (self.Butterfly, self.AlicatSer, self.VGC, self.Spec):   # after EndSweep: it may take a background
            try:
                if Ser is not None:
                    Ser.close()
            except Exception:
                pass
        self.Butterfly = self.AlicatSer = self.VGC = self.Spec = None
        self.LangmuirOK, self.LangmuirCheck = False, None   # nothing to close: it is a network server
        self.MFCs, self.Ports, self.Latest = [], {}, {}
        self.Failing = {Name: F for Name, F in self.Failing.items() if F[0] == 'PA'}   # the PA isn't closed here

    def PostDevices(self):
        """Tell the window what is connected, and which of those have stopped answering ('Lost')."""
        self.PostedLost = self.LostDevices()
        self.Post('devices', {
            'Butterfly': self.Ports.get('Butterfly') if self.Butterfly is not None else None,
            'Alicat': self.Ports.get('Alicat') if self.AlicatSer is not None else None,
            'MFCs': list(self.MFCs),
            'VGC': self.Ports.get('VGC') if self.VGC is not None else None,
            'Spectrometer': self.Ports.get('Spectrometer') if self.Spec is not None else None,
            'Langmuir': self.Ports.get('Langmuir') if self.LangmuirOK else None,
            'LangmuirURL': self.LangmuirURL,
            'PA': self.PAText,
            'PATried': self.PATried,
            'PAMaxPower': self.PAMaxPower,
            'Lost': self.PostedLost,
        })

    # ---------- RF power amplifier (InitializePa) ----------
    def DoInitPA(self):
        """import InitializePa, things = InitilizePAs(), and use every PA it found."""
        self.Post('pa_scanning', True)
        try:
            if self.PA is None:
                import InitializePa
                self.PA = InitializePa
            if self.PAText is not None:   # initializing again: let go of the old ports first
                self.ClosePA()
            self.PATried = True
            self.NextPARead, self.PAMisses, self.Tripped = 0, 0, False
            # It prints a table of ports and its command menu: keep only the useful lines
            self.PAInit, Lines = self.Captured(self.PA.InitilizePAs)
            Ours = {Ser.port for Ser in (self.Butterfly, self.AlicatSer, self.VGC) if Ser is not None}
            for Line in Lines:
                if 'not opening' in Line and Line.split()[0] in Ours:
                    continue   # one of this GUI's own ports (butterfly, Alicat, gauge)
                if any(Text in Line for Text in ('not communicating', 'not opening', 'assigned')):
                    self.Log(Line)
            PAs = list(getattr(self.PA, 'paList', []))
            if not PAs:
                self.Log('No PA found: check the USB cable and 24 V supply.')
                return
            Models = [getattr(getattr(pa, 'model', None), 'name', '') for pa in PAs]
            self.PAMaxPower = PA_MAX_POWER_500W if all(M == 'D2_500W' for M in Models) else PA_MAX_POWER
            self.PAText = ';  '.join(
                f'{pa.port}   serial {pa.serial}, res {pa.resonator}, '
                + {'D1_250W': '250 W', 'D2_500W': '500 W'}.get(M, 'model unknown')
                for pa, M in zip(PAs, Models))
            self.Log(f'PA ready: {self.PAText}')
        finally:
            self.Post('rf', None)   # RF state unknown until this window sends RF on / off
            self.Post('pa_scanning', False)
            self.PostDevices()

    def ReadPA(self):
        """
        One STAT read, the same way as ReadStat in RunExperiment.py:
        {'Forward W': .., 'Reverse W': .., 'THERM3': .., ...}. A reply cut short
        keeps the last values; PA_MISSES_SHOWN in a row give None.
        """
        def Stat():
            self.PA.clear_read_buffer()   # throw away leftover replies so this is a fresh STAT
            return self.PA.singlestat()
        try:
            Text, _ = self.Captured(Stat)   # singlestat prints 'Data Log is empty' when nothing comes back
            if not Text:
                raise ValueError('no reply to STAT')
            Values = {Name: Item['value'] for Name, Item in self.PA.ParseStat(Text).items()
                      if isinstance(Item, dict) and 'value' in Item}
            if 'Forward W' not in Values or 'Reverse W' not in Values:
                raise ValueError('STAT reply cut short')
        except Exception as e:
            self.PAMisses += 1
            if self.PAMisses < PA_MISSES_SHOWN:
                return self.PALast
            if 'PA' not in self.Failing:
                self.Failing['PA'] = ('PA', str(e) or type(e).__name__, time.time())   # its light goes red
                self.Log(f'PA: no STAT reading ({e})')
            self.PALast = None
            return None
        if self.Failing.pop('PA', None) is not None:
            self.Log('PA: reading again')
        self.PAMisses, self.PALast = 0, Values
        if Values['Reverse W'] > PA_REFLECTED_TRIP:   # only on a fresh reading, never on kept old values
            self.TripRF(Values['Reverse W'])
        return Values

    def TripRF(self, Reflected):
        """Reflected power above PA_REFLECTED_TRIP: RF off at once. Sent again on every reading that is
        still too high, but logged once per trip."""
        try:
            self.Captured(self.PA.rfOff)
        except Exception as e:
            self.Log(f'TRIP: reflected power {Reflected:.1f} W, but RF off failed: {e}')
            return
        if not self.Tripped:
            self.Log(f'TRIP: reflected power {Reflected:.1f} W is above {PA_REFLECTED_TRIP} W: RF turned off')
        self.Tripped = True
        self.Post('rf', 'tripped')
        if self.Sweep is not None:   # don't go on (or start sweeping) with RF off
            self.EndSweep('RF tripped', Tripped=True)

    def PACommand(self, Command):
        """PA.sendCommand(Command), with the PA's reply in one line of the log."""
        if self.PAText is None:
            raise RuntimeError('no PA: press Initialize PA first')
        self.PA.clear_read_buffer()   # so the end of a long STAT reply isn't taken for this reply
        _, Lines = self.Captured(self.PA.sendCommand, Command)
        # sendCommand prints '<res>: <serial>' and then the reply, for each PA
        Headers = {f'{pa.resonator}: {pa.serial}': pa.resonator for pa in self.PA.paList}
        Replies, Res = {}, None
        for Line in Lines:
            Line = re.sub(r'^(->\s*)+', '', Line).strip()   # drop the PA's '->' prompt
            if Line in Headers:
                Res = Headers[Line]
                Replies.setdefault(Res, [])
            elif Line and Line.lower() != Command.lower():   # skip the echo of the command
                Replies.setdefault(Res, []).append(Line)
        for Res, Reply in (Replies.items() or [(None, [])]):
            Who = f'PA res {Res}' if len(Headers) > 1 and Res is not None else 'PA'
            self.Log(f'{Who}: {Command}   (reply: {" | ".join(Reply) or "none"})')

    def NoSweep(self):
        if self.Sweep is not None:
            raise RuntimeError(f'{self.Sweep.Name} is using the PA: stop it first')

    def NoExperiment(self):
        if isinstance(self.Sweep, ExperimentJob):   # the frequency sweep or the added diagnostics
            raise RuntimeError(f'{self.Sweep.Name} is setting the gas and pressure: stop it first')

    def DoPAForward(self, Watts):
        self.NoSweep()
        self.PACommand(f'pow for {Watts}')
        self.Post('pa_sent', 'Forward', Watts)

    def DoPADelivered(self, Watts):
        self.NoSweep()
        self.PACommand(f'pow del {Watts}')
        self.Post('pa_sent', 'Delivered', Watts)

    def DoPAFrequency(self, MHz):
        self.NoSweep()
        self.PACommand(f'freq {MHz}')
        self.Post('pa_sent', 'Frequency', MHz)

    def DoRF(self, On):
        if self.PAText is None:
            raise RuntimeError('no PA: press Initialize PA first')
        if self.Sweep is not None:
            if On:
                self.NoSweep()
            self.EndSweep('RF off pressed')   # turns RF off
            return
        self.Captured(self.PA.rfOn if On else self.PA.rfOff)
        self.Tripped = False
        self.Post('rf', On)
        self.Log('RF on' if On else 'RF off')

    def ClosePA(self, RFOff=False):
        """Let go of the PA ports (PA.ClosePAs), turning RF off first if asked."""
        if self.PAText is None:
            return
        if self.Sweep is not None:
            self.EndSweep('PA let go')   # turns RF off
        try:
            if RFOff:
                self.Captured(self.PA.rfOff)
                self.Post('rf', False)
        except Exception as e:
            self.Log(f'RF off failed: {e}')
        finally:
            try:
                self.PA.ClosePAs()
            except Exception:
                pass
            self.PAText = self.PALast = None
            self.PAMisses = 0
            self.Failing.pop('PA', None)

    # ---------- RF frequency sweep (SweepJob) ----------
    def DoStartSweep(self, Settings, OutputFile=None):
        try:
            if self.Sweep is not None:
                raise RuntimeError(f'{self.Sweep.Name} is already running')
            if self.PAText is None:   # connects only when no PA is connected yet, never again if one is
                self.Log('Sweep: no PA connected yet, running Initialize PA first')
                self.DoInitPA()
                if self.PAText is None:
                    raise RuntimeError('no PA found: check the USB cable and 24 V supply')
            self.SweepStop.clear()
            Sweep = SweepJob(Settings, OutputFile)
        except Exception as e:
            self.Post('sweep', 'done', f'Sweep not started: {e}')
            raise
        self.Sweep = Sweep
        S = Sweep.S
        self.Log(f"Sweep: {S['StartFrequency']}-{S['StopFrequency']} MHz in {S['StepFrequency']} MHz steps at "
                 f"{S['Power']} W delivered, {Sweep.Total} reads, saving to {Sweep.OutputFile}, Run ID {Sweep.RunID}")
        if Sweep.LightPlasma:
            self.Post('sweep', 'starting', f"Lighting the plasma: {S['SparkPower']} W forward at {S['SparkFrequency']} MHz...")
        else:
            self.Log('Sweep: lighting the plasma: None (you lit it), sweeping straight away')
            self.Post('sweep', 'running', 'Sweeping the plasma you lit...')
        self.TickSweep()   # lights the plasma (or sweeps) now, not at the next reading

    # ---------- the experiments: frequency sweep (ExperimentJob) and added diagnostics (DiagnosticsJob) ----------
    def DoStartExperiment(self, Plan):
        Job = EXPERIMENT_JOBS[Plan.get('Kind', 'experiment')]
        try:
            if self.Sweep is not None:
                raise RuntimeError(f'{self.Sweep.Name} is already running')
            if self.Butterfly is None or self.AlicatSer is None:
                raise RuntimeError('the butterfly valve and the Alicat MFCs must be connected (Rescan devices)')
            if self.Curves is None:
                raise RuntimeError('no pressure-flow curves loaded')
            Found = {M['address'] for M in self.MFCs}
            for Gas in (Plan['Gas1'], Plan['Gas2']):
                if Gas is not None and Gas['address'] not in Found:
                    raise RuntimeError(f"no MFC at address {Gas['address']} any more: Rescan devices")
            Spectra = Plan.get('Spectrometer')
            Step = 1 if Job is DiagnosticsJob else 2   # the step of its window where the spectrometer is ticked
            if Spectra and self.Spec is None:
                raise RuntimeError(f'no spectrometer connected: plug it in and Rescan devices, or untick it on step {Step}')
            if Plan.get('Langmuir'):   # the Impedans software's server must answer now (File -> Server there)
                Serial, _ = self.Captured(ConF.ConnectToLangmuir, Plan['LangmuirURL'])   # ConnectionError: not started
                self.Failing.pop('Langmuir probe', None)   # it answers, whatever the last check in Poll said
                self.LangmuirCheck = None                  # and one under way is out of date
                self.Log(f"Langmuir probe: serial number {Serial} at {Plan['LangmuirURL']}")
            Lost = self.LostDevices()   # red in the device list: it would fail partway through
            Needed = ['Butterfly', 'Alicat', 'PA'] + (['Spectrometer'] if Spectra else [])
            if any(Key in Lost for Key in Needed):
                raise RuntimeError(', '.join(DEVICE_NAMES[Key] for Key in Needed if Key in Lost) + ' not responding: '
                                   'check the cable and power, then Rescan devices (Initialize PA again for the PA)')
            if self.PAText is None:   # connects only when no PA is connected yet, never again if one is
                self.Log(f'{Job.Title}: no PA connected yet, running Initialize PA first')
                self.DoInitPA()
                if self.PAText is None:
                    raise RuntimeError('no PA found: check the USB cable and 24 V supply')
            self.SweepStop.clear()
            Experiment = Job(Plan, StartPressure=self.Latest.get('Pressure'))
        except Exception as e:
            self.Post('experiment', 'done', f'{Job.Title} not started: {e}')
            raise
        if self.Job is not None:   # the experiment sets the pressure from now on
            self.Job = None
            self.Post('job', False)
            self.Log('Pressure / valve set point cancelled: the experiment sets the pressure')
        self.Sweep = Experiment
        self.Log(f'{Experiment.Title}: {len(Experiment.Conditions)} sweeps, {Experiment.Total} reads, '
                 f'saving in {Experiment.Folder}, Run ID {Experiment.RunID}')
        self.Post('experiment', 'running', 'Setting the gas...')
        self.TickSweep()   # sets the first gas now, not at the next reading

    # ---------- the RF job: a sweep or the experiment ----------
    def DoSweepPlasmaOn(self):
        """'Plasma is on' in the sweep or experiment window."""
        if self.Sweep is None or self.Sweep.State != 'waiting':
            return
        self.Sweep.PlasmaOn(self)
        self.TickSweep()

    def DoSweepStop(self):
        if self.Sweep is not None:
            self.EndSweep('Stop pressed')

    def TickSweep(self):
        if self.Sweep is None:
            return
        try:
            if self.SweepStop.is_set():
                raise SweepStopped()
            if self.Sweep.Tick(self):
                self.EndSweep(None)
        except SweepStopped:
            self.EndSweep('Stop pressed')
        except SweepTripped as e:
            self.EndSweep(str(e), Tripped=True)
        except Exception as e:
            self.EndSweep(str(e))

    def EndSweep(self, Why, Tripped=False, EndActions=True):
        """End the sweep or experiment: RF off, as at the end of RFFrequencySweep.py, then say how it went.
        Why: None when it got to the end, else why it stopped early. EndActions: the experiment may also
        turn the gas off and open the valve (ExperimentJob.Finish)."""
        Sweep, self.Sweep = self.Sweep, None
        if Sweep is None:
            return
        if self.PAText is not None:
            try:
                self.Captured(self.PA.rfOff)
                self.Tripped = Tripped
                self.Post('rf', 'tripped' if Tripped else False)
            except Exception as e:
                self.Log(f'{Sweep.Title}: RF off failed: {e}')
                Sweep.RFOffOK = False   # the experiment takes no spectrometer background with the plasma maybe on
        Text = Sweep.Summary(Why)
        self.Log(Text)
        try:
            Sweep.Finish(self, Text, EndActions)
        except Exception as e:
            self.Log(f'{Sweep.Title}: {e}')
        self.Post(Sweep.Window, 'done', Text)
        if getattr(Sweep, 'AppendTo', None) is not None and Sweep.Data and Sweep.OutputFile.exists():
            # the main window asks whether to add this run's rows to the file picked with Append now
            self.Post('experiment_append', Sweep.AppendTo, Sweep.OutputFile, Sweep.RunID, len(Sweep.Data), Sweep.Folder)

    # ---------- pressure-flow curves ----------
    def LoadCurves(self, File):
        """Use the pressure-flow curves in File (a CSV like UpdatedPressureFlowCurves.py writes).
        If it can't be used, the curves already loaded stay."""
        File = pathlib.Path(File)
        try:
            Curves = ConF.LoadPressureFlowCurves(File)
        except Exception as e:
            Why = f'no column {e}' if isinstance(e, KeyError) else str(e)
            Kept = f'still using {self.CurveFile.name}' if self.Curves else 'pressure set point is off'
            self.Log(f'Could not use {File.name} as pressure-flow curves ({Why}): {Kept}')
        else:
            self.Curves, self.CurveFile = Curves, File
            self.Log(f'Pressure-flow curves loaded from {File.name}: {self.CurveSummary()}')
        self.Post('curves', (self.CurveFile.name, self.CurveSummary()) if self.Curves else None)

    def CurveSummary(self):
        """e.g. '4 flows, 5-20 sccm, lowest 7.3-61.4 mTorr': the lowest pressure the curves reach at the
        lowest and the highest flow, which is where the pressure set point stops."""
        Flows = sorted(self.Curves)
        Low, High = (self.Curves[F][1][-1] for F in (Flows[0], Flows[-1]))
        return (f'{len(Flows)} flow{"s" if len(Flows) > 1 else ""}, {Flows[0]:g}-{Flows[-1]:g} sccm, '
                f'lowest {Low:.3g}-{High:.3g} mTorr')

    def DoLoadCurves(self, File):
        self.NoExperiment()
        if self.Job is not None:
            raise RuntimeError('stop the set point first, then load new curves')
        self.LoadCurves(File)

    # ---------- set points ----------
    def DoSetFlow(self, Address, Flow):
        self.NoExperiment()
        ConF.SetGasFlow(self.AlicatSer, Address, Flow)
        self.Log(f'MFC {Address} set to {Flow:g} sccm')

    def DoGasOff(self):
        if isinstance(self.Sweep, ExperimentJob):   # All gas off during the experiment stops it (RF off)
            self.EndSweep('All gas off pressed', EndActions=False)
        for M in self.MFCs:
            ConF.SetGasFlow(self.AlicatSer, M['address'], 0)
        self.Log('All gas off')

    def DoSetValve(self, Target):
        self.NoExperiment()
        self.StartJob(ValveJob(Target))

    def DoSetPressure(self, Target, Address):
        self.NoExperiment()
        if self.Curves is None:
            raise RuntimeError('no pressure-flow curves loaded')
        self.Status(f'Setting {Target:g} mTorr...')
        self.StartJob(PressureJob(Target, Address))

    def DoStop(self):
        if self.Job is not None:
            self.Job = None
            self.Post('job', False)
            Where = '' if self.CommandedValve is None else f' at {self.CommandedValve:.2f} %'
            self.Status(f'Stopped: valve left{Where}')
            self.Log('Set point stopped')

    def DoShutdown(self, Safe):
        """Close the GUI. Safe: RF off, gas off, then open the valve (in steps above 200 mTorr) first."""
        if self.Sweep is not None:   # a sweep or experiment always ends with RF off, even with 'Leave as is'
            self.EndSweep('window closed', EndActions=False)   # gas and valve: as chosen below
        self.Job = None
        if Safe and self.PAText is not None:
            self.ClosePA(RFOff=True)
        if Safe and self.AlicatSer is not None:
            self.DoGasOff()
        if Safe and self.Butterfly is not None:
            self.Status('Shutting down: opening the valve...')
            Job, Deadline = ValveJob(100), time.monotonic() + 300
            while time.monotonic() < Deadline:
                self.Poll()
                if Job.Tick(self):
                    break
                time.sleep(POLL_PERIOD)
        self.Running = False


# ==========================================
# Window
# ==========================================
STYLE = """
QMainWindow, QWidget#Central { background: #f4f5f7; }
QTabWidget::pane { border: 1px solid #d9dce1; top: -1px; }
QGroupBox { font-weight: 600; color: #222; background: white; border: 1px solid #d9dce1;
            border-radius: 6px; margin-top: 16px; padding: 8px 6px 6px 6px; }
QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 4px; }
QLabel { color: #222; }
QLabel#Caption { color: #666; font-weight: normal; }
QLabel#Big { font-size: 24pt; font-weight: 600; color: #0e3d7e; }
QLabel#Medium { font-size: 14pt; font-weight: 600; color: #0e3d7e; }
QLabel#Flow { color: #0e3d7e; }
QLabel:disabled, QLabel#Caption:disabled, QLabel#Flow:disabled { color: #b8bcc2; }
QLabel#Status { color: #444; background: #f1f3f5; border-radius: 4px; padding: 4px 6px; }
QPushButton { padding: 4px 12px; }
QPushButton#Primary { background: #1b64be; color: white; border: none; border-radius: 4px; padding: 5px 14px; }
QPushButton#Primary:disabled { background: #a9c3e6; }
QLabel#RF { font-weight: 600; border-radius: 4px; padding: 3px 8px; }
QPlainTextEdit { background: white; border: 1px solid #d9dce1; font-family: Consolas, monospace; }
"""


def LoadStatusPictures():
    """Small QPixmaps for each device combination, all cropped to the same box around the drawing."""
    Box = None
    try:   # common crop box, so the drawing doesn't jump when the picture changes
        from PIL import Image, ImageOps
        for Name in set(STATUS_PICTURES.values()):
            if (PICTURE_FOLDER / Name).exists():
                B = ImageOps.invert(Image.open(PICTURE_FOLDER / Name).convert('L')).getbbox()
                if B:
                    Box = B if Box is None else (min(Box[0], B[0]), min(Box[1], B[1]), max(Box[2], B[2]), max(Box[3], B[3]))
    except Exception:
        Box = None   # no PIL: show the pictures uncropped
    Pictures = {}
    for Key, Name in STATUS_PICTURES.items():
        if (PICTURE_FOLDER / Name).exists():
            Pix = QtGui.QPixmap(str(PICTURE_FOLDER / Name))
            if Box:
                M = 30
                Pix = Pix.copy(QtCore.QRect(Box[0] - M, Box[1] - M, Box[2] - Box[0] + 2 * M, Box[3] - Box[1] + 2 * M))
            Pictures[Key] = Pix.scaled(PICTURE_SIZE[0] * 2, PICTURE_SIZE[1] * 2,
                                       QtCore.Qt.KeepAspectRatio, QtCore.Qt.SmoothTransformation)
    return Pictures


def RunDialog(Dialog):
    return (Dialog.exec if hasattr(Dialog, 'exec') else Dialog.exec_)()


class ChamberWindow(QtWidgets.QMainWindow):

    def __init__(self):
        super().__init__()
        self.setWindowTitle('Pegasus Chamber Control')
        self.resize(1450, 920)
        self.setStyleSheet(STYLE)
        self.Hw = Hardware()
        self.Readings = deque(maxlen=int(PLOT_WINDOW / POLL_PERIOD * 1.5))
        self.Devices = {'Butterfly': None, 'Alicat': None, 'MFCs': [], 'VGC': None, 'Spectrometer': None,
                        'Langmuir': None, 'LangmuirURL': self.Hw.LangmuirURL,
                        'PA': None, 'PATried': False, 'PAMaxPower': PA_MAX_POWER, 'Lost': {}}
        self.CurvesLoaded = self.JobRunning = self.Scanning = self.Closing = self.HardwareDone = False
        self.PAScanning = False
        self.SweepState = None     # None, or 'starting' / 'waiting' / 'running' while an RF sweep runs
        self.SweepWindow = None    # made the first time 'RF frequency sweep...' is pressed
        # The experiments (frequency sweep, added diagnostics): one runs at a time, as both use the PA, the gas and the pressure
        self.ExperimentState = None    # None, or 'starting' / 'waiting' / 'running' while an experiment runs
        self.ExperimentKind = None     # which one: a key of EXPERIMENT_WINDOWS ('experiment' or 'diagnostics')
        self.Experiments = {}          # kind -> its window, made the first time its button is pressed
        self.Target = None
        self.MFCRows, self.FlowLines, self.FlowFound = {}, {}, None
        self.Pictures = LoadStatusPictures()

        self.BuildWindow()
        self.ShowDevices()

        # Serial chatter from the hardware thread stays out of the console
        self.RealStdout = sys.stdout
        sys.stdout = ConsoleFilter(self.RealStdout, self.Hw)
        self.Hw.start()
        self.Hw.Commands.put(('Connect',))

        self.Timer = QtCore.QTimer(self)
        self.Timer.timeout.connect(self.HandleEvents)
        self.Timer.start(100)

    # ---------- layout ----------
    def BuildWindow(self):
        Central = QtWidgets.QWidget(objectName='Central')
        self.setCentralWidget(Central)
        Outer = QtWidgets.QVBoxLayout(Central)
        self.Tabs = QtWidgets.QTabWidget()
        Outer.addWidget(self.Tabs, 1)

        # ---- Tab 1: chamber control ----
        ControlTab = QtWidgets.QWidget(objectName='Central')
        Page = QtWidgets.QVBoxLayout(ControlTab)
        Page.setContentsMargins(6, 6, 6, 6)

        # Top row: picture | devices | live readings
        Top = QtWidgets.QHBoxLayout()
        self.Picture = QtWidgets.QLabel(alignment=QtCore.Qt.AlignCenter)
        self.Picture.setFixedSize(*PICTURE_SIZE)
        self.Picture.setStyleSheet('background: white; border: 1px solid #d9dce1; border-radius: 6px;')
        Top.addWidget(self.Picture)
        Top.addWidget(self.BuildDevices(), 3)
        Top.addWidget(self.BuildReadings(), 4)
        Page.addLayout(Top)

        # Middle: controls | plots above the PA
        Middle = QtWidgets.QHBoxLayout()
        Controls = QtWidgets.QVBoxLayout()
        Controls.addWidget(self.BuildPressure())
        Controls.addWidget(self.BuildValve())
        Controls.addWidget(self.BuildFlows())
        Controls.addStretch()
        ControlsWidget = QtWidgets.QWidget()
        ControlsWidget.setLayout(Controls)
        Middle.addWidget(ControlsWidget)   # sized from its contents, so nothing is cut off at any font scaling
        Right = QtWidgets.QVBoxLayout()
        Right.addWidget(self.BuildPlots(), 1)   # the plots take whatever height the PA leaves
        Right.addWidget(self.BuildPA())
        Middle.addLayout(Right, 1)
        Page.addLayout(Middle, 1)
        self.Tabs.addTab(ControlTab, 'Chamber control')

        # ---- Tab 2: experimental diagnostics (add more widgets to self.DiagnosticsLayout) ----
        self.DiagnosticsTab = QtWidgets.QWidget(objectName='Central')
        self.DiagnosticsLayout = QtWidgets.QVBoxLayout(self.DiagnosticsTab)
        self.DiagnosticsLayout.addWidget(self.BuildExperiments())
        self.DiagnosticsLayout.addStretch()
        self.Tabs.addTab(self.DiagnosticsTab, 'Experimental diagnostics')

        # Bottom: log, seen from every tab
        self.LogBox = QtWidgets.QPlainTextEdit(readOnly=True)
        self.LogBox.setMaximumBlockCount(500)
        self.LogBox.setFixedHeight(self.LogBox.fontMetrics().lineSpacing() * 6 + 12)
        Outer.addWidget(self.LogBox)

    def BuildDevices(self):
        """The device list (DEVICES): a light, the name and what was found for each, in a list that scrolls once
        there are more devices than fit next to the picture. Rescan and Disconnect stay under it."""
        Group = QtWidgets.QGroupBox('Devices')
        Box = QtWidgets.QVBoxLayout(Group)
        Margins = Box.contentsMargins()
        Box.setContentsMargins(Margins.left(), 4, Margins.right(), Margins.bottom())   # the five fit without scrolling
        Box.setSpacing(4)
        List = QtWidgets.QWidget()
        Rows = QtWidgets.QVBoxLayout(List)
        Rows.setContentsMargins(0, 0, 6, 0)   # room for the scroll bar
        Rows.setSpacing(4)
        self.DeviceRows = {}
        for Key, Name, _ in DEVICES:   # light | name, and under the name what was found
            Grid = QtWidgets.QGridLayout()
            Grid.setVerticalSpacing(0)
            Dot = QtWidgets.QLabel()
            Dot.setFixedSize(12, 12)
            Detail = QtWidgets.QLabel(objectName='Caption', wordWrap=True)
            Grid.addWidget(Dot, 0, 0)
            Grid.addWidget(QtWidgets.QLabel(Name), 0, 1)
            Grid.addWidget(Detail, 1, 1)
            Grid.setColumnStretch(1, 1)
            Rows.addLayout(Grid)
            self.DeviceRows[Key] = (Dot, Detail)
        Rows.addStretch()   # packed at the top when there is room to spare
        Scroll = QtWidgets.QScrollArea(widgetResizable=True, frameShape=QtWidgets.QFrame.NoFrame)
        Scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        Scroll.setSizePolicy(QtWidgets.QSizePolicy.Preferred, QtWidgets.QSizePolicy.Ignored)   # as tall as the picture
        Scroll.setWidget(List)
        Scroll.viewport().setAutoFillBackground(False)   # setWidget fills them grey: let the group box's white show
        List.setAutoFillBackground(False)
        Box.addWidget(Scroll, 1)
        Buttons = QtWidgets.QHBoxLayout()
        self.RescanButton = QtWidgets.QPushButton('Rescan devices', clicked=lambda: self.Send('Connect'))
        self.DisconnectButton = QtWidgets.QPushButton('Disconnect', clicked=lambda: self.Send('Disconnect'))
        Buttons.addWidget(self.RescanButton)
        Buttons.addWidget(self.DisconnectButton)
        Buttons.addStretch()
        Box.addLayout(Buttons)
        return Group

    def BuildReadings(self):
        Group = QtWidgets.QGroupBox('Live readings')
        Grid = QtWidgets.QGridLayout(Group)
        self.PressureValue = QtWidgets.QLabel('--', objectName='Big')
        self.TripleValue = QtWidgets.QLabel('--', objectName='Medium', toolTip=(
            'Not read while the PA is in use (RF on, or a sweep or experiment running): it shows "paused" then'))
        self.ValveValue = QtWidgets.QLabel('--', objectName='Medium')
        self.TotalFlowValue = QtWidgets.QLabel('--', objectName='Medium')
        self.ForwardValue = QtWidgets.QLabel('--', objectName='Medium')
        self.ReflectedValue = QtWidgets.QLabel('--', objectName='Medium')
        for Col, (Caption, Value, Unit) in enumerate([
                ('Chamber pressure (butterfly gauge)', self.PressureValue, 'mTorr'),
                ('Triple gauge', self.TripleValue, TRIPLE_GAUGE_UNIT),
                ('RF forward power (PA)', self.ForwardValue, 'W'),
                ('Valve position (controller)', self.ValveValue, '% open'),
                ('Total gas flow', self.TotalFlowValue, 'sccm'),
                ('RF reflected power (PA)', self.ReflectedValue, 'W')]):
            Row, Column = divmod(Col, 3)
            Box = QtWidgets.QVBoxLayout()
            Box.addWidget(QtWidgets.QLabel(Caption, objectName='Caption'))
            Line = QtWidgets.QHBoxLayout()
            Line.addWidget(Value)
            Line.addWidget(QtWidgets.QLabel(Unit, objectName='Caption'), 0, QtCore.Qt.AlignBottom)
            Line.addStretch()
            Box.addLayout(Line)
            Grid.addLayout(Box, Row, Column, QtCore.Qt.AlignTop)
        self.ReadingTime = QtWidgets.QLabel('', objectName='Caption')
        self.PAExtra = QtWidgets.QLabel('', objectName='Caption')
        self.PAExtra.setToolTip(f"From the PA's STAT, read every {PA_POLL_PERIOD:g} s. "
                                'Delivered = forward - reflected; temperature is THERM3.')
        Grid.addWidget(self.ReadingTime, 2, 0, 1, 2)
        Grid.addWidget(self.PAExtra, 2, 2)
        self.ShowPAReading(None)
        return Group

    def BuildPressure(self):
        Group = QtWidgets.QGroupBox('Pressure set point')
        Grid = QtWidgets.QGridLayout(Group)
        self.PressureSpin = self.Spin(0, 1000, 1, 50, ' mTorr')
        self.PressureMFC = QtWidgets.QComboBox()
        self.SetPressureButton = QtWidgets.QPushButton('Set pressure', objectName='Primary', clicked=self.SetPressure)
        self.StopButton = QtWidgets.QPushButton('Stop', clicked=lambda: self.Send('Stop'))
        self.PressureStatus = QtWidgets.QLabel('Idle', objectName='Status')
        self.PressureStatus.setWordWrap(True)
        Grid.addWidget(QtWidgets.QLabel('Target', objectName='Caption'), 0, 0)
        Grid.addWidget(self.PressureSpin, 0, 1)
        Grid.addWidget(QtWidgets.QLabel('Flow from MFC', objectName='Caption'), 1, 0)
        Grid.addWidget(self.PressureMFC, 1, 1)
        Grid.addWidget(self.SetPressureButton, 0, 2)
        Grid.addWidget(self.StopButton, 1, 2)
        Grid.addWidget(self.PressureStatus, 2, 0, 1, 3)
        self.CurveLabel = QtWidgets.QLabel('Curves: loading...', objectName='Caption')
        self.CurveButton = QtWidgets.QPushButton('Load curves...', clicked=self.LoadCurves)
        self.CurveButton.setToolTip('Pick the pressure-flow curve CSV the pressure set point uses, e.g. a new one '
                                    'UpdatedPressureFlowCurves.py wrote in DataFrames. Pick the same file again to '
                                    'reload it. Only this window uses it; other scripts keep ConF.ARGON_CURVE_FILE.')
        Grid.addWidget(self.CurveLabel, 3, 0, 1, 2)
        Grid.addWidget(self.CurveButton, 3, 2, QtCore.Qt.AlignTop)
        self.SetPressureButton.setToolTip(f'Finds the valve position on the curves for the measured flow. Above '
                                          f'{ConF.TURBO_SAFE_PRESSURE_MTORR} mTorr it steps down '
                                          f'~{ConF.MAX_DROP_PER_STEP_MTORR} mTorr at a time to protect the turbo.')
        for Label in (self.PressureStatus, self.CurveLabel):   # room for two lines of wrapped text
            Label.setWordWrap(True)
            Label.setMinimumHeight(2 * Label.fontMetrics().lineSpacing() + 8)
        return Group

    def BuildValve(self):
        Group = QtWidgets.QGroupBox('Butterfly valve')
        Grid = QtWidgets.QGridLayout(Group)
        self.ValveSpin = self.Spin(ConF.MIN_VALVE_POSITION, 100, 2, 100, ' %')
        self.SetValveButton = QtWidgets.QPushButton('Set valve', clicked=lambda: self.Send('SetValve', self.ValveSpin.value()))
        self.OpenButton = QtWidgets.QPushButton('Open fully', clicked=lambda: self.Send('SetValve', 100.0))
        self.ValveSent = QtWidgets.QLabel('Last set by this window: --', objectName='Caption')
        Grid.addWidget(QtWidgets.QLabel('Position', objectName='Caption'), 0, 0)
        Grid.addWidget(self.ValveSpin, 0, 1)
        Grid.addWidget(self.SetValveButton, 0, 2)
        Grid.addWidget(self.OpenButton, 0, 3)
        Grid.addWidget(self.ValveSent, 1, 0, 1, 4)
        Note = QtWidgets.QLabel(f'Never below {ConF.MIN_VALVE_POSITION} %. Above {ConF.TURBO_SAFE_PRESSURE_MTORR} '
                                f'mTorr it opens {OPEN_STEP} % every {OPEN_STEP_WAIT} s.', objectName='Caption')
        Note.setWordWrap(True)
        Note.setMinimumHeight(2 * Note.fontMetrics().lineSpacing() + 4)
        Grid.addWidget(Note, 2, 0, 1, 4)
        return Group

    def BuildFlows(self):
        Group = QtWidgets.QGroupBox('Mass flow (Alicat)')
        Outer = QtWidgets.QVBoxLayout(Group)
        Grid = QtWidgets.QGridLayout()
        Grid.setVerticalSpacing(3)
        FlowFont = QtGui.QFont(self.font())   # set here, not in the style sheet, so the width below is right
        FlowFont.setPointSizeF(13)
        FlowFont.setBold(True)
        self.MFCRows = {}
        for Row, Address in enumerate(MFC_ADDRESSES):   # Gas 1-4, greyed out until found
            Name = QtWidgets.QLabel(f'Gas {Row + 1}  ({Address})')
            Name.setToolTip(f'Alicat address {Address}')
            Gas = QtWidgets.QLabel('--')
            Gas.setToolTip('The gas this Alicat is set to, read when the devices are scanned')
            Reading = QtWidgets.QLabel('--', objectName='Flow', alignment=QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
            Reading.setFont(FlowFont)
            Reading.setMinimumWidth(QtGui.QFontMetrics(FlowFont).horizontalAdvance('888.88') + 8)
            Unit = QtWidgets.QLabel('sccm', objectName='Caption')
            Spin = self.Spin(0, MAX_FLOW, 2, 0, ' sccm')
            Set = QtWidgets.QPushButton('Set', clicked=lambda _=False, A=Address, S=Spin: self.Send('SetFlow', A, S.value()))
            Widgets = (Name, Gas, Reading, Unit, Spin, Set)
            for Column, Widget in enumerate(Widgets):
                Grid.addWidget(Widget, Row, Column)
            self.MFCRows[Address] = {'Number': Row + 1, 'Gas': Gas, 'Reading': Reading, 'Spin': Spin, 'Set': Set,
                                     'Widgets': Widgets}
        Outer.addLayout(Grid)
        self.GasOffButton = QtWidgets.QPushButton('All gas off', clicked=lambda: self.Send('GasOff'))
        self.GasOffButton.setToolTip('Every MFC to 0 sccm. During the frequency sweep experiment this also stops '
                                     'it (RF off).')
        Line = QtWidgets.QHBoxLayout()
        Line.addWidget(self.GasOffButton)
        Line.addStretch()
        Outer.addLayout(Line)
        return Group

    def BuildPA(self):
        Group = QtWidgets.QGroupBox('RF power amplifier')
        Row = QtWidgets.QHBoxLayout(Group)
        # Initialize and RF on / off
        Left = QtWidgets.QGridLayout()
        self.InitPAButton = QtWidgets.QPushButton('Initialize PA', objectName='Primary', clicked=lambda: self.Send('InitPA'))
        self.InitPAButton.setToolTip('import InitializePa, then things = InitializePa.InitilizePAs()')
        self.RFOnButton = QtWidgets.QPushButton('RF on', clicked=lambda: self.Send('RF', True))
        self.RFOffButton = QtWidgets.QPushButton('RF off', clicked=self.RFOff)
        self.RFOnButton.setToolTip('PA.rfOn()')
        self.RFOffButton.setToolTip('PA.rfOff()')
        self.RFState = QtWidgets.QLabel(objectName='RF', alignment=QtCore.Qt.AlignCenter)
        self.RFState.setToolTip(f'RF goes off by itself when a reading shows more than {PA_REFLECTED_TRIP} W '
                                'reflected (TRIPPED). RF on starts again.')
        Left.addWidget(self.InitPAButton, 0, 0, 1, 2)
        Left.addWidget(self.RFOnButton, 1, 0)
        Left.addWidget(self.RFOffButton, 1, 1)
        Left.addWidget(self.RFState, 2, 0, 1, 2)
        Row.addLayout(Left)
        Row.addSpacing(10)
        Row.addWidget(QtWidgets.QFrame(frameShape=QtWidgets.QFrame.VLine, frameShadow=QtWidgets.QFrame.Sunken))
        Row.addSpacing(10)
        # Forward power, delivered power, frequency: PA.sendCommand(...)
        self.PARows = {}
        for Key, Caption, Command, Low, High, Suffix in [
                ('Forward', 'Forward power', 'PAForward', 0, PA_MAX_POWER, ' W'),
                ('Delivered', 'Delivered power', 'PADelivered', 0, PA_MAX_POWER, ' W'),
                ('Frequency', 'Frequency', 'PAFrequency', *PA_FREQUENCY_RANGE, ' MHz')]:
            Text = {'Forward': 'pow for', 'Delivered': 'pow del', 'Frequency': 'freq'}[Key]
            Box = QtWidgets.QGridLayout()
            Spin = self.Spin(Low, High, 0, PA_DEFAULTS[Key], Suffix)   # whole W and MHz
            Set = QtWidgets.QPushButton('Set', clicked=lambda _=False, C=Command, S=Spin: self.Send(C, int(round(S.value()))))
            Set.setToolTip(f"PA.sendCommand(f'{Text} {{value}}')")
            Sent = QtWidgets.QLabel('Sent: --', objectName='Caption')
            Box.addWidget(QtWidgets.QLabel(f'{Caption}   ({Text})', objectName='Caption'), 0, 0, 1, 2)
            Box.addWidget(Spin, 1, 0)
            Box.addWidget(Set, 1, 1)
            Box.addWidget(Sent, 2, 0, 1, 2)
            Row.addLayout(Box)
            Row.addSpacing(18)
            self.PARows[Key] = (Spin, Set, Sent, Suffix)
        Row.addStretch()
        self.ShowRF(None)
        return Group

    def BuildExperiments(self):
        Group = QtWidgets.QGroupBox('Experiments')
        Grid = QtWidgets.QGridLayout(Group)
        self.SweepButton = QtWidgets.QPushButton('RF frequency sweep...', objectName='Primary', clicked=self.OpenSweep)
        self.SweepButton.setToolTip('Opens the RF frequency sweep window (RFFrequencySweep.py)')
        self.ExperimentButton = QtWidgets.QPushButton('Frequency sweep experiment...', objectName='Primary',
                                                      clicked=lambda: self.OpenExperiment('experiment'))
        self.ExperimentButton.setToolTip('Opens the experiment window: parameters, experiment specifics, confirmation')
        self.DiagnosticsButton = QtWidgets.QPushButton('Added diagnostics...', objectName='Primary',
                                                       clicked=lambda: self.OpenExperiment('diagnostics'))
        self.DiagnosticsButton.setToolTip('Opens the added diagnostics window (RunExperiment.py): diagnostics, parameters, '
                                          'experiment specifics, confirmation')
        for Row, (Button, Text) in enumerate([
                (self.SweepButton, 'Steps the PA frequency and saves forward and reflected power, Gamma and THERM3 '
                                   'at every step (the same sweep as RFFrequencySweep.py), at the gas and pressure '
                                   'set in the main window.'),
                (self.ExperimentButton, 'Runs that sweep at every flow, pressure (lowest first), gas mix and power '
                                        'you list, setting the gas and pressure itself (like ExperimentCode.py). '
                                        'Step 2 of its window can add an Ocean Optics spectrum at every frequency.'),
                (self.DiagnosticsButton, 'RunExperiment.py: at every flow, pressure (lowest first), gas mix, power and '
                                         'frequency you list, it takes STAT reads, each with the diagnostics you tick '
                                         'from the connected ones (Ocean Optics spectrum, Langmuir probe), setting the '
                                         'gas and pressure itself.')]):
            Caption = QtWidgets.QLabel(Text, objectName='Caption', wordWrap=True)
            Grid.addWidget(Button, Row, 0)
            Grid.addWidget(Caption, Row, 1)
        Grid.setColumnStretch(1, 1)
        Grid.setHorizontalSpacing(14)
        return Group

    def OpenSweep(self):
        if self.SweepWindow is None:
            self.SweepWindow = SweepWindow(self)
        self.SweepWindow.show()
        self.SweepWindow.raise_()
        self.SweepWindow.activateWindow()

    def OpenExperiment(self, Kind):
        """Show an experiment's window ('experiment': frequency sweep, 'diagnostics'), made the first time."""
        Window = self.Experiments.get(Kind)
        if Window is None:
            Window = self.Experiments[Kind] = EXPERIMENT_WINDOWS[Kind](self)
        Window.show()
        Window.raise_()
        Window.activateWindow()

    def RunningExperiment(self):
        """The window of the experiment running (or last run), which hears how it goes, or None."""
        return self.Experiments.get(self.ExperimentKind)

    def AskAppend(self, Target, Own, RunID, Reads, Folder):
        """An experiment run with Append has ended: its rows are in its own ExperimentData.csv (Own). Ask whether
        to add them after the rows in Target (the file picked with Append) now, and do it on Yes (AppendRun).
        Target open in Excel: say so and offer to try again."""
        Window = self.RunningExperiment()
        Parent = Window if Window is not None and Window.isVisible() else self
        Box = QtWidgets.QMessageBox(Parent)
        Box.setWindowTitle('Append this run?')
        Box.setText(f'The experiment has ended. Append its {Reads} read{"s" * (Reads != 1)} to {Target.name} now?')
        Box.setInformativeText(f'Run ID {RunID}\n\nAdds them after the rows in\n{Target}\n\nEither way they are '
                               f'saved in\n{Own}')
        Yes = Box.addButton('Yes, append', QtWidgets.QMessageBox.YesRole)
        Box.addButton('No', QtWidgets.QMessageBox.NoRole)
        Box.setDefaultButton(Yes)
        while True:
            RunDialog(Box)
            if Box.clickedButton() != Yes:
                Text = f'Not appended to {Target.name}: run {RunID} is only in {Own}'
                break
            try:
                Added = AppendRun(Target, Own, RunID)
                Text = f'Appended the {Added} reads of run {RunID} to {Target}'
                break
            except PermissionError:   # open in Excel: it is as it was
                Box.setText(f'{Target.name} could not be saved: close it in Excel, then press Yes to try again.')
            except Exception as e:
                Text = f'Not appended to {Target.name} ({e}): run {RunID} is only in {Own}'
                QtWidgets.QMessageBox.warning(Parent, 'Append this run?', Text)
                break
        self.LogBox.appendPlainText(f'{time.strftime("%H:%M:%S")}  {Text}')
        try:
            with open(pathlib.Path(Folder) / 'Notes.txt', 'a', encoding='utf-8') as File:
                File.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {Text}\n\n")
        except OSError:
            pass

    def BuildPlots(self):
        Group = QtWidgets.QGroupBox(f'Last {PLOT_WINDOW // 60} minutes')
        Box = QtWidgets.QVBoxLayout(Group)
        try:   # constrained layout keeps the labels in view at any height
            self.Figure = Figure(figsize=(6, 3.2), facecolor='white', layout='constrained')
        except TypeError:   # matplotlib older than 3.5
            self.Figure = Figure(figsize=(6, 3.2), facecolor='white', constrained_layout=True)
        self.PressureAx, self.FlowAx = self.Figure.subplots(2, 1, sharex=True)
        self.PressureLine, = self.PressureAx.plot([], [], color='#1b64be', lw=1.8, label='Chamber')
        self.TargetLine, = self.PressureAx.plot([], [], color='#e8590c', lw=1.2, ls='--', label='Target')
        self.PressureAx.set_ylabel('Pressure (mTorr)')
        self.FlowAx.set_ylabel('Flow (sccm)')
        self.FlowAx.set_xlabel('Minutes ago')
        for Ax in (self.PressureAx, self.FlowAx):
            Ax.grid(True, color='#e7e7e7', lw=0.6)
            Ax.set_xlim(-PLOT_WINDOW / 60, 0)
            for Side in ('top', 'right'):
                Ax.spines[Side].set_visible(False)
        self.PressureAx.legend(loc='upper left', frameon=False, fontsize=8)
        self.Canvas = FigureCanvasQTAgg(self.Figure)
        Box.addWidget(self.Canvas)
        return Group

    def Spin(self, Low, High, Decimals, Value, Suffix):
        Spin = QtWidgets.QDoubleSpinBox(decimals=Decimals, suffix=Suffix, keyboardTracking=False)
        Spin.setRange(Low, High)
        Spin.setValue(Value)
        return Spin

    # ---------- talking to the hardware thread ----------
    def Send(self, Name, *Args):
        self.Hw.Commands.put((Name, *Args))

    def RFOff(self):
        if self.SweepState is not None or self.ExperimentState is not None:
            self.Hw.SweepStop.set()   # stops a sweep step between two reads, without waiting for the queue
        self.Send('RF', False)

    def LoadCurves(self):
        Folder = getattr(ConF, 'DataFolder', MainFolder)   # where UpdatedPressureFlowCurves.py saves new curves
        File, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, 'Pressure-flow curves for the pressure set point',
            str(Folder if pathlib.Path(Folder).exists() else MainFolder), 'CSV files (*.csv);;All files (*)')
        if File:
            self.Send('LoadCurves', File)

    def SetPressure(self):
        Address = self.PressureMFC.currentData()
        if Address is None:
            return
        self.Target = self.PressureSpin.value()
        self.Send('SetPressure', self.Target, Address)

    def HandleEvents(self):
        Redraw = False
        while True:
            try:
                Kind, *Data = self.Hw.Events.get_nowait()
            except queue.Empty:
                break
            if Kind == 'log':
                self.LogBox.appendPlainText(f'{time.strftime("%H:%M:%S")}  {Data[0]}')
            elif Kind == 'status':
                self.PressureStatus.setText(Data[0])
            elif Kind == 'reading':
                self.Readings.append(Data[0])
                self.ShowReading(Data[0])
                Redraw = True
            elif Kind == 'devices':
                self.Devices = Data[0]
                self.ShowDevices()
            elif Kind == 'valve_set':
                self.ValveSent.setText(f'Last set by this window: {Data[0]:.2f} %')
            elif Kind == 'job':
                self.JobRunning = Data[0]
            elif Kind == 'curves':   # (file name, summary), or None when no curves could be loaded
                self.CurvesLoaded = Data[0] is not None
                self.CurveLabel.setText(f'Curves: {Data[0][0]}\n{Data[0][1]}' if Data[0] else
                                        'Curves: none loaded, pressure set point is off')
            elif Kind == 'scanning':
                self.Scanning = Data[0]
                if self.Scanning:
                    for Key, (Dot, Detail) in self.DeviceRows.items():
                        if Key != 'PA':   # Rescan leaves the PA alone
                            Detail.setText('Scanning...')
                            Detail.setStyleSheet('')
            elif Kind == 'pa_scanning':
                self.PAScanning = Data[0]
                if self.PAScanning:
                    self.DeviceRows['PA'][1].setText('Searching for PAs (takes a few seconds)...')
                    self.ResetPASent()
            elif Kind == 'pa_sent':
                Key, Value = Data
                Spin, Set, Sent, Suffix = self.PARows[Key]
                Sent.setText(f'Sent: {Value}{Suffix}   at {time.strftime("%H:%M:%S")}')
            elif Kind == 'rf':
                self.ShowRF(Data[0])
            elif Kind == 'sweep':   # (state, text): 'starting', 'waiting', 'running' or 'done'
                State, Text = Data
                self.SweepState = None if State == 'done' else State
                if self.SweepWindow is not None:
                    self.SweepWindow.ShowState(State, Text)
                    if State == 'waiting':   # it needs an answer: bring the window back if it was closed
                        self.OpenSweep()
            elif Kind == 'sweep_read':   # (row saved, STAT values, reads done, reads in all)
                Row, Stat, Done, Total = Data
                if self.Devices['PA'] is not None:
                    self.ShowPAReading(Stat)   # the poll doesn't read STAT while the sweep does
                if self.SweepWindow is not None:
                    self.SweepWindow.ShowRead(Row, Done, Total)
            # The experiment events go to the window of the one running (ExperimentKind, set when it is started)
            elif Kind == 'experiment':   # (state, text): 'waiting', 'running' or 'done'
                State, Text = Data
                self.ExperimentState = None if State == 'done' else State
                Window = self.RunningExperiment()
                if Window is not None:
                    Window.ShowState(State, Text)
                    if State == 'waiting':   # it needs an answer: bring the window back if it was closed
                        self.OpenExperiment(self.ExperimentKind)
            elif Kind == 'experiment_at':   # the sweep (row of the table) the experiment is on now
                Window = self.RunningExperiment()
                if Window is not None:
                    Window.ShowAt(Data[0])
            elif Kind == 'experiment_read':   # (row saved, STAT values, reads done, reads in all)
                Row, Stat, Done, Total = Data
                if self.Devices['PA'] is not None:
                    self.ShowPAReading(Stat)   # the poll doesn't read STAT while a sweep does
                Window = self.RunningExperiment()
                if Window is not None:
                    Window.ShowRead(Row, Done, Total)
            elif Kind == 'experiment_spectrum':   # (frequency, read or None, integration time, highest count, saturated)
                Window = self.RunningExperiment()
                if Window is not None:
                    Window.ShowSpectrum(*Data)
            elif Kind == 'langmuir_connect':   # (answered?, text): Connect in the added diagnostics window
                Window = self.Experiments.get('diagnostics')
                if Window is not None:
                    Window.ShowLangmuirConnect(*Data)
            elif Kind == 'experiment_langmuir':   # (text, a problem?): the Langmuir probe scanning, or its last result
                Window = self.RunningExperiment()
                if Window is not None:
                    Window.ShowLangmuirResult(*Data)
            elif Kind == 'pa_stat':   # a STAT read the experiment took while the Langmuir probe scans
                if self.Devices['PA'] is not None:
                    self.ShowPAReading(Data[0])
            elif Kind == 'target':   # a pressure set point the experiment is going to
                self.Target = Data[0]
            elif Kind == 'experiment_append':   # (file picked with Append, own file, RunID, reads, folder): ask now
                QtCore.QTimer.singleShot(0, lambda Data=Data: self.AskAppend(*Data))   # after the other events
            elif Kind == 'closed':
                self.HardwareDone = True
                if self.Closing:
                    self.close()
                    return
                self.LogBox.appendPlainText('Hardware thread stopped: close and restart the GUI')
                self.Closing = True   # greys out the controls
        if Redraw:
            self.DrawPlots()
        self.UpdateButtons()

    # ---------- showing things ----------
    def ShowDevices(self):
        """The device list: green = connected and answering, red = not found or stopped answering (D['Lost'],
        green again once it answers), grey = PA not initialized yet."""
        D = self.Devices
        Lost = D.get('Lost', {})
        for Key, Name, Missing in DEVICES:
            Text = D.get(Key)
            if Key == 'Alicat' and Text is not None:
                Text = f'{Text}   ' + ', '.join(f'{M["address"]}: {M["gas"]}' for M in D['MFCs'])
            Dot, Detail = self.DeviceRows[Key]
            if Text and Key in Lost:   # connected, but it has stopped answering
                Again = 'Initialize PA again' if Key == 'PA' else 'Rescan devices'
                Color, State = RED, 'Not responding'
                Detail.setText(f'{Text}\n{Lost[Key]}. Check its cable and power, then {Again}.')
            elif Text:
                Color, State = GREEN, 'Connected and answering'
                Detail.setText(Text)
            elif Key == 'PA' and not D['PATried']:
                Color, State = GREY, 'Not initialized'
                Detail.setText('Not initialized: press Initialize PA')
            elif Key == 'Langmuir':   # a network address: say which one was asked
                Color, State = RED, 'Not answering'
                Detail.setText(f"{D.get('LangmuirURL')}\n{Missing}")
            else:
                Color, State = RED, 'Not found'
                Detail.setText(Missing)
            Dot.setStyleSheet(f'background: {Color}; border-radius: 6px;')
            Dot.setToolTip(State)
            Detail.setStyleSheet(f'color: {RED};' if Text and Key in Lost else '')
        OK = {Key: D.get(Key) is not None and Key not in Lost for Key in ('Butterfly', 'Alicat', 'PA')}
        self.ShowPicture((OK['Butterfly'], OK['Alicat'], OK['PA']))
        self.UpdateFlowRows()
        for Key in ('Forward', 'Delivered'):   # 500 W only if the PA says it is the 500 W model
            self.PARows[Key][0].setMaximum(D['PAMaxPower'])
        if D['PA'] is None:
            self.ResetPASent()
            self.ShowRF(None)
            self.ShowPAReading(None)

    def ResetPASent(self):
        for Spin, Set, Sent, Suffix in self.PARows.values():
            Sent.setText('Sent: --')

    def ShowRF(self, On):
        """On: True, False, 'tripped' (turned off for high reflected power), or None when not known
        (no PA, or not set since Initialize PA)."""
        Text, Style = {True: ('RF ON', f'background: {RED}; color: white;'),
                       False: ('RF off', 'background: #d3f9d8; color: #2b8a3e;'),
                       'tripped': ('RF OFF: TRIPPED', 'background: #f76707; color: white;'),
                       None: ('RF: not set yet', 'background: #e9ecef; color: #666;')}[On]
        self.RFState.setText(Text)
        self.RFState.setStyleSheet(Style)

    def ShowPicture(self, Key):
        Pix = self.Pictures.get(Key)
        if Pix is None:
            self.Picture.setPixmap(QtGui.QPixmap())
            self.Picture.setText(f'No picture for\n{STATUS_PICTURES[Key]}')
            return
        Ratio = self.Picture.devicePixelRatioF()
        Scaled = Pix.scaled(int(PICTURE_SIZE[0] * Ratio) - 4, int(PICTURE_SIZE[1] * Ratio) - 4,
                            QtCore.Qt.KeepAspectRatio, QtCore.Qt.SmoothTransformation)
        Scaled.setDevicePixelRatio(Ratio)
        self.Picture.setPixmap(Scaled)

    def UpdateFlowRows(self):
        """Gas names on the Gas 1-4 rows (greying out is in UpdateButtons), the pressure set point's MFC
        choice and the flow plot lines, from the MFCs the last scan found."""
        Found = [(M['address'], M['gas']) for M in self.Devices['MFCs'] if M['address'] in self.MFCRows]
        for Address, Row in self.MFCRows.items():
            Row['Gas'].setText(dict(Found).get(Address, 'not found'))
            if Address not in dict(Found):
                Row['Reading'].setText('--')
        if Found == self.FlowFound:
            return
        self.FlowFound = Found
        Label = {A: f'Gas {self.MFCRows[A]["Number"]}: {G}' for A, G in Found}
        # Flow-from-MFC choice for the pressure set point: the Argon one if there is one
        self.PressureMFC.clear()
        for Address, Gas in Found:
            self.PressureMFC.addItem(Label[Address], Address)
        Argon = [i for i, (A, G) in enumerate(Found) if G.lower() in ('ar', 'argon')]
        if Argon:
            self.PressureMFC.setCurrentIndex(Argon[0])
        # Flow plot lines
        for Line in self.FlowLines.values():
            Line.remove()
        self.FlowLines = {}
        for Address, Gas in Found:
            Color = FLOW_COLORS[(self.MFCRows[Address]['Number'] - 1) % len(FLOW_COLORS)]   # same colour per Gas n
            self.FlowLines[Address], = self.FlowAx.plot([], [], color=Color, lw=1.6, label=Label[Address])
        Legend = self.FlowAx.get_legend()
        if self.FlowLines:
            self.FlowAx.legend(loc='upper left', frameon=False, fontsize=8)
        elif Legend is not None:
            Legend.remove()

    def ShowReading(self, R):
        def Text(Value, Format):
            return '--' if Value is None or not np.isfinite(Value) else format(Value, Format)
        self.PressureValue.setText(Text(R.get('Pressure'), '.1f'))
        self.TripleValue.setText('paused' if R.get('TriplePaused') else Text(R.get('Triple'), '.3g'))
        self.ValveValue.setText(Text(R.get('Valve'), '.2f'))
        Flows = R.get('Flows', {})
        Good = [F for F in Flows.values() if np.isfinite(F)]
        self.TotalFlowValue.setText(f'{sum(Good):.2f}' if Good else '--')
        for Address, Row in self.MFCRows.items():
            Row['Reading'].setText(Text(Flows.get(Address), '.2f'))
        self.ReadingTime.setText(time.strftime('Updated %H:%M:%S', time.localtime(R['Time'])))
        if 'PA' in R:   # only in the readings that had a STAT read (every PA_POLL_PERIOD)
            self.ShowPAReading(R['PA'] if self.Devices['PA'] is not None else None)

    def ShowPAReading(self, Stat):
        """Stat: the STAT values ({'Forward W': .., 'Reverse W': .., 'THERM3': ..}), or None for no reading."""
        self.LastPAStat = Stat   # the sweep window shows it before a sweep on a plasma you lit
        Stat = Stat or {}
        Forward, Reflected, Temp = (Stat.get(K, math.nan) for K in ('Forward W', 'Reverse W', 'THERM3'))
        def Text(Value, Format):
            return '--' if not np.isfinite(Value) else format(Value, Format)
        self.ForwardValue.setText(Text(Forward, '.1f'))
        self.ReflectedValue.setText(Text(Reflected, '.1f'))
        self.ReflectedValue.setStyleSheet(f'color: {RED};' if Reflected > PA_REFLECTED_TRIP else '')
        self.PAExtra.setText(f'Delivered {Text(Forward - Reflected, ".1f")} W,   PA temp {Text(Temp, ".0f")} °C')

    def DrawPlots(self):
        Now = time.time()
        Rows = [R for R in self.Readings if Now - R['Time'] <= PLOT_WINDOW]
        X = np.array([(R['Time'] - Now) / 60 for R in Rows])
        self.PressureLine.set_data(X, [R.get('Pressure', np.nan) for R in Rows])
        if self.Target is not None and len(X):
            self.TargetLine.set_data([-PLOT_WINDOW / 60, 0], [self.Target, self.Target])
        for Address, Line in self.FlowLines.items():
            Line.set_data(X, [R.get('Flows', {}).get(Address, np.nan) for R in Rows])
        for Ax in (self.PressureAx, self.FlowAx):
            Ax.relim()
            Ax.autoscale_view(scalex=False)
            Ax.set_xlim(-PLOT_WINDOW / 60, 0)
        self.Canvas.draw_idle()

    def UpdateButtons(self):
        D = self.Devices
        Idle = not self.Scanning and not self.Closing
        Busy = self.SweepState is not None or self.ExperimentState is not None   # a sweep or the experiment has the PA
        Experiment = self.ExperimentState is not None   # it also sets the gas and the pressure
        Butterfly = Idle and D['Butterfly'] is not None and not Experiment
        Alicat = Idle and D['Alicat'] is not None and not Experiment
        PA = Idle and not self.PAScanning and D['PA'] is not None and not Busy
        self.RescanButton.setEnabled(Idle and not self.PAScanning and not Experiment)
        self.DisconnectButton.setEnabled(Idle and not self.PAScanning and not Experiment and
                                         any(D.get(Key) is not None for Key, *_ in DEVICES))
        self.InitPAButton.setEnabled(Idle and not self.PAScanning and not Busy)
        InitText = 'Initialize PA again' if D['PA'] is not None else 'Initialize PA'
        if self.InitPAButton.text() != InitText:
            self.InitPAButton.setText(InitText)
        for Spin, Set, Sent, Suffix in self.PARows.values():
            Spin.setEnabled(PA)
            Set.setEnabled(PA)
        self.RFOnButton.setEnabled(PA)
        self.RFOffButton.setEnabled(not self.Closing and D['PA'] is not None)   # queued even mid-scan
        for Widget in (self.ValveSpin, self.SetValveButton, self.OpenButton):
            Widget.setEnabled(Butterfly)
        for Widget in (self.PressureSpin, self.PressureMFC, self.SetPressureButton):
            Widget.setEnabled(Butterfly and Alicat and self.CurvesLoaded and self.PressureMFC.count() > 0)
        self.StopButton.setEnabled(self.JobRunning)
        self.GasOffButton.setEnabled(Idle and D['Alicat'] is not None)   # during the experiment it also stops it
        Found = {M['address'] for M in D['MFCs']}
        for Address, Row in self.MFCRows.items():   # a Gas row the scan didn't find is greyed out
            for Widget in Row['Widgets']:
                Widget.setEnabled(Alicat and Address in Found)
        self.CurveButton.setEnabled(Idle and not self.JobRunning and not Experiment)
        if self.SweepWindow is not None:
            self.SweepWindow.UpdateButtons()
        for Window in self.Experiments.values():
            Window.UpdateButtons()

    # ---------- closing ----------
    def AskHowToClose(self):
        """'safe', 'leave' or None (cancel)."""
        Box = QtWidgets.QMessageBox(self)
        RF = 'RF off, ' if self.Devices['PA'] is not None else ''
        Box.setWindowTitle('Close Pegasus Chamber Control')
        Box.setText(f'Turn {RF}the gas off and open the valve before closing?')
        Box.setInformativeText(f'Above {ConF.TURBO_SAFE_PRESSURE_MTORR} mTorr the valve opens in steps, '
                               'so this can take a minute. "Leave as is" leaves '
                               + ('RF, ' if RF else '') + 'gas and valve as they are.')
        Safe = Box.addButton('RF off, gas off, open valve' if RF else 'Gas off, open valve',
                             QtWidgets.QMessageBox.AcceptRole)
        Leave = Box.addButton('Leave as is', QtWidgets.QMessageBox.DestructiveRole)
        Box.addButton(QtWidgets.QMessageBox.Cancel)
        Box.setDefaultButton(Safe)
        RunDialog(Box)
        return {Safe: 'safe', Leave: 'leave'}.get(Box.clickedButton())

    def closeEvent(self, Event):
        if self.HardwareDone or not self.Hw.is_alive():   # ports closed: really close
            self.Timer.stop()
            sys.stdout = self.RealStdout
            Event.accept()
            return
        Event.ignore()
        if self.Closing:
            return
        Connected = any(self.Devices[K] is not None for K in ('Butterfly', 'Alicat', 'VGC', 'PA'))
        Choice = self.AskHowToClose() if Connected else 'leave'
        if Choice is None:
            return
        self.Closing = True
        self.PressureStatus.setText('Shutting down...')
        self.Send('Shutdown', Choice == 'safe')


class SweepWindow(QtWidgets.QDialog):
    """
    RF frequency sweep: the settings of RFFrequencySweep.py (the values at the top of the script
    are the defaults), the estimated time, and the progress. The sweep itself runs in the hardware
    thread (SweepJob) on the PA this window is connected to (Initialize PA first only if none is).
    Closing this window doesn't stop a sweep.
    """
    # (setting in RFFrequencySweep.py, caption, low, high, decimals, suffix)
    SWEEP_FIELDS = [
        ('StartFrequency', 'Start frequency', *PA_FREQUENCY_RANGE, 0, ' MHz'),
        ('StopFrequency', 'Stop frequency (included)', *PA_FREQUENCY_RANGE, 0, ' MHz'),
        ('StepFrequency', 'Step', 1, 100, 0, ' MHz'),
        ('Power', 'Delivered power   (pow del)', 0, PA_MAX_POWER, 0, ' W'),
        ('DwellTime', 'Wait after each frequency change', 0, 10, 2, ' s'),
        ('ReadsPerStep', 'STAT reads saved per frequency', 1, 50, 0, ''),
        ('MaxReflectedPower', 'Stop above reflected power', 1, PA_REFLECTED_TRIP, 0, ' W'),
    ]
    SPARK_FIELDS = [
        ('SparkFrequency', 'Frequency', *PA_FREQUENCY_RANGE, 0, ' MHz'),
        ('SparkPower', 'Forward power   (pow for)', 0, PA_MAX_POWER, 0, ' W'),
    ]

    def __init__(self, Main):
        super().__init__(Main, objectName='Central')
        self.Main = Main
        self.Valid = True
        self.EstimateText = ''
        self.setWindowTitle('RF frequency sweep')
        Defaults = SweepDefaults()
        Layout = QtWidgets.QVBoxLayout(self)

        self.Spins = {}
        for Title, Fields in [('Sweep', self.SWEEP_FIELDS), ('Lighting the plasma first', self.SPARK_FIELDS)]:
            Group = QtWidgets.QGroupBox(Title)
            Grid = QtWidgets.QGridLayout(Group)
            for i, (Key, Caption, Low, High, Decimals, Suffix) in enumerate(Fields):
                Row, Column = divmod(i, 3)
                Value = SWEEP_FALLBACK[Key] if Defaults[Key] is None else Defaults[Key]   # None: see NoSpark
                Spin = Main.Spin(Low, High, Decimals, Value, Suffix)
                Spin.setToolTip(f'{Key} in RFFrequencySweep.py')
                Spin.valueChanged.connect(self.UpdateEstimate)
                Grid.addWidget(QtWidgets.QLabel(Caption, objectName='Caption'), 2 * Row, Column)
                Grid.addWidget(Spin, 2 * Row + 1, Column)
                self.Spins[Key] = Spin
            Layout.addWidget(Group)
        # None option for lighting the plasma (SparkFrequency = None in the script)
        self.NoSpark = QtWidgets.QCheckBox('None: I light the plasma myself, the sweep starts straight away')
        self.NoSpark.setToolTip('SparkFrequency = None in RFFrequencySweep.py: no pow for / freq / RF on and no '
                                '"Is the plasma on?" before the sweep. RF still goes off at the end.')
        self.NoSpark.setChecked(Defaults['SparkFrequency'] is None or Defaults['SparkPower'] is None)
        self.NoSpark.toggled.connect(self.UpdateEstimate)
        Grid.addWidget(self.NoSpark, 2, 0, 1, 3)   # under the spark settings
        self.Spins['MaxReflectedPower'].setToolTip(
            f'MaxReflectedPower in RFFrequencySweep.py: a read above this turns RF off and stops the sweep. '
            f'At most {PA_REFLECTED_TRIP} W, the trip limit of this window.')

        self.Estimate = QtWidgets.QLabel(objectName='Status', wordWrap=True)
        Layout.addWidget(self.Estimate)
        # Where the data goes: the timestamped name in DataFrames unless Browse... picks a name and folder
        self.OutputFile = None   # None: DataFrames/output_RFSweep_<date>_<time>.csv, named when the sweep starts
        FileRow = QtWidgets.QHBoxLayout()
        self.SavesTo = QtWidgets.QLabel(objectName='Caption', wordWrap=True)
        self.BrowseButton = QtWidgets.QPushButton('Browse...', clicked=self.BrowseOutput)
        self.BrowseButton.setToolTip('Pick the name and folder of the CSV this sweep saves')
        self.DefaultFileButton = QtWidgets.QPushButton('Default name', clicked=lambda: self.SetOutput(None))
        self.DefaultFileButton.setToolTip('Back to DataFrames/output_RFSweep_<date>_<time>.csv')
        FileRow.addWidget(self.SavesTo, 1)
        for Button in (self.BrowseButton, self.DefaultFileButton):
            Button.setAutoDefault(False)
            FileRow.addWidget(Button, 0, QtCore.Qt.AlignTop)
        Layout.addLayout(FileRow)

        Buttons = QtWidgets.QHBoxLayout()
        self.StartButton = QtWidgets.QPushButton('Start sweep', objectName='Primary', clicked=self.Start)
        self.PlasmaButton = QtWidgets.QPushButton('Plasma is on: start sweep', objectName='Primary',
                                                  clicked=lambda: self.Main.Send('SweepPlasmaOn'))
        self.StopButton = QtWidgets.QPushButton('Stop sweep (RF off)', clicked=self.Stop)
        for Button in (self.StartButton, self.PlasmaButton, self.StopButton):
            Button.setAutoDefault(False)   # Enter in a box doesn't press a button
            Buttons.addWidget(Button)
        Buttons.addStretch()
        Layout.addLayout(Buttons)

        self.Progress = QtWidgets.QProgressBar(format='%v / %m reads')
        self.Progress.setValue(0)
        self.Status = QtWidgets.QLabel('Not started', objectName='Status', wordWrap=True)
        self.Status.setMinimumHeight(2 * self.Status.fontMetrics().lineSpacing() + 8)
        self.LastRead = QtWidgets.QLabel('', objectName='Caption', wordWrap=True)
        self.NoPA = QtWidgets.QLabel('No PA connected yet: Start sweep runs Initialize PA first.', wordWrap=True)
        Note = QtWidgets.QLabel('Uses the PA the main window is connected to (it only connects if none is) and leaves '
                                'it connected at the end. Set the gas and pressure in the main window first. RF off in '
                                'the main window also stops the sweep.', objectName='Caption', wordWrap=True)
        for Widget in (self.Progress, self.Status, self.LastRead, self.NoPA, Note):
            Layout.addWidget(Widget)
        self.resize(640, self.sizeHint().height())

        self.SetOutput(None)
        self.UpdateEstimate()

    def Settings(self):
        """{setting: value} with the names in RFFrequencySweep.py; whole numbers except DwellTime, and
        SparkFrequency / SparkPower None when you light the plasma yourself."""
        S = {Key: Spin.value() for Key, Spin in self.Spins.items()}
        S = {Key: Value if Key == 'DwellTime' else int(round(Value)) for Key, Value in S.items()}
        if self.NoSpark.isChecked():
            S['SparkFrequency'] = S['SparkPower'] = None
        return S

    def DefaultFolder(self):
        return DefaultDataFolder()

    def SetOutput(self, File):
        """File: the CSV to save to, or None for the default timestamped name in DataFrames."""
        self.OutputFile = None if File is None else pathlib.Path(File)
        self.SavesTo.setText(f'Saves to {self.DefaultFolder() / "output_RFSweep_<date>_<time>.csv"}'
                             if self.OutputFile is None else f'Saves to {self.OutputFile}')
        self.UpdateButtons()

    def BrowseOutput(self):
        # Starts at the current choice, or at the default folder with the default name for now
        Suggested = self.OutputFile or self.DefaultFolder() / time.strftime('output_RFSweep_%Y%m%d_%H%M%S.csv')
        if not Suggested.parent.exists():   # DataFrames isn't in git, so a fresh copy won't have it
            Suggested = MainFolder / Suggested.name
        File, _ = QtWidgets.QFileDialog.getSaveFileName(self, 'Save the sweep data as', str(Suggested),
                                                        'CSV files (*.csv);;All files (*)')
        if File:
            File = pathlib.Path(File)
            self.SetOutput(File if File.suffix else File.with_suffix('.csv'))

    def UpdateEstimate(self):
        S = self.Settings()
        self.Valid = S['StopFrequency'] >= S['StartFrequency']
        if self.Valid:
            N = len(SweepFrequencies(S))
            Minutes, Seconds = divmod(round(SweepEstimate(N, S['ReadsPerStep'], S['DwellTime'])), 60)
            self.EstimateText = (f"{N} frequencies x {S['ReadsPerStep']} reads = {N * S['ReadsPerStep']} measurements, "
                                 f'estimated sweep time {Minutes} min {Seconds} s')
        else:
            self.EstimateText = 'The stop frequency is below the start frequency'
        self.Estimate.setText(self.EstimateText)
        self.UpdateButtons()

    def Start(self):
        S = self.Settings()
        Box = QtWidgets.QMessageBox(self)
        Box.setWindowTitle('RF frequency sweep')
        Box.setText(f'{self.EstimateText}\n\nContinue?')
        if S['SparkFrequency'] is not None:
            Info = (f"RF goes on at {S['SparkFrequency']} MHz with {S['SparkPower']} W forward to light the plasma, "
                    'then it asks whether the plasma is on.')
        else:
            Info = 'Lighting the plasma: None. The sweep starts straight away, so the plasma should be on already.'
            Stat = (self.Main.LastPAStat or {}) if self.Main.Devices['PA'] is not None else {}
            if np.isfinite(Stat.get('Forward W', math.nan)):
                Info += f"\nThe PA reads {Stat['Forward W']:.1f} W forward, {Stat.get('Reverse W', math.nan):.1f} W reflected now."
                if Stat['Forward W'] < 1:
                    Info += ' Is RF on?'
        if self.Main.Devices['PA'] is None:
            Info += '\nNo PA is connected yet: it runs Initialize PA first.'
        if self.OutputFile is None:
            Info += f'\n\nSaves to {self.DefaultFolder() / "output_RFSweep_<date>_<time>.csv"}'
        else:
            Info += f'\n\nSaves to {self.OutputFile}'
            if self.OutputFile.exists():
                Info += f'\n{self.OutputFile.name} already exists: it will be replaced.'
        Box.setInformativeText(Info)
        Yes = Box.addButton('Yes', QtWidgets.QMessageBox.YesRole)
        Box.addButton('No', QtWidgets.QMessageBox.NoRole)
        Box.setDefaultButton(Yes)
        RunDialog(Box)
        if Box.clickedButton() != Yes:
            return
        self.Main.SweepState = 'starting'   # until the hardware thread says how it went
        self.Progress.setRange(0, len(SweepFrequencies(S)) * S['ReadsPerStep'])
        self.Progress.setValue(0)
        self.LastRead.setText('')
        self.Status.setText('Starting...')
        self.Main.Send('StartSweep', S, self.OutputFile)
        self.Main.UpdateButtons()   # every window: the PA controls and the experiment's Start lock at once

    def Stop(self):
        self.Main.Hw.SweepStop.set()   # stops a step between two reads, without waiting for the queue
        self.Main.Send('SweepStop')

    def ShowState(self, State, Text):
        self.Status.setText(Text)
        self.UpdateButtons()

    def ShowRead(self, Row, Done, Total):
        def Text(Value, Format):
            return '--' if not np.isfinite(Value) else format(Value, Format)
        self.Progress.setRange(0, Total)
        self.Progress.setValue(Done)
        self.Status.setText(f"Sweeping: {Row['Frequency_MHz']} MHz")
        self.LastRead.setText(f"Last read: {Row['Frequency_MHz']} MHz, read {Row['Read']}: "
                              f"forward {Text(Row['ForwardPower_W'], '.1f')} W, "
                              f"reflected {Text(Row['ReversePower_W'], '.1f')} W, "
                              f"gamma {Text(Row['Gamma'], '.3f')}, THERM3 {Text(Row['THERM3_C'], '.0f')} °C")

    def UpdateButtons(self):
        M = self.Main
        Idle = M.SweepState is None
        self.StartButton.setEnabled(Idle and self.Valid and not M.Closing and not M.PAScanning   # connects if needed
                                    and M.ExperimentState is None)
        self.PlasmaButton.setEnabled(M.SweepState == 'waiting')
        self.StopButton.setEnabled(not Idle and not M.Closing)
        for Key, Spin in self.Spins.items():
            Spin.setEnabled(Idle and not (Key.startswith('Spark') and self.NoSpark.isChecked()))
        self.NoSpark.setEnabled(Idle)
        self.BrowseButton.setEnabled(Idle)
        self.DefaultFileButton.setEnabled(Idle and self.OutputFile is not None)
        for Key in ('Power', 'SparkPower'):   # 500 W only if the PA says it is the 500 W model
            if self.Spins[Key].maximum() != M.Devices['PAMaxPower']:
                self.Spins[Key].setMaximum(M.Devices['PAMaxPower'])
        self.NoPA.setVisible(M.Devices['PA'] is None)


class ExperimentWindow(QtWidgets.QDialog):
    """
    Frequency sweep experiment, set up in three steps like the User Inputs of ExperimentCode.py:
      1 Parameters: the gases, and the flow rates, pressures, gas mixes, powers and frequencies to
        step through. The pressures always run lowest first.
      2 Experiment specifics: for the frequency sweep, the STAT reads per frequency, the waits,
        lighting the plasma and the folder the data goes to, or an earlier ExperimentData.csv to
        append to (its rows kept, this run's sweeps numbered on from its last one).
      3 Confirm and run: every sweep in the order it runs with the time estimate, then Start. The
        progress shows here while it runs.
    The experiment runs in the hardware thread (ExperimentJob). Closing this window doesn't stop it.
    DiagnosticsWindow is this window for the added diagnostics experiment: the class settings below are what it
    changes. It has a step before these (DIAGNOSTICS_STEP): the diagnostics to take, and the specifics step then
    shows only their settings. To add a diagnostic there, see DIAGNOSTICS.
    """
    KIND = 'experiment'     # names it to the main window (ExperimentKind) and to the hardware thread (EXPERIMENT_JOBS)
    TITLE = 'Frequency sweep experiment'
    FOLDER_PREFIX = ExperimentJob.FOLDER_PREFIX
    RUN_ORDER = ('Run order, as in ExperimentCode.py: for each flow, each pressure (lowest first), each gas mix and each '
                 'power, one frequency sweep.')
    SPECIFIC_TITLE = 'RF frequency sweep at every condition (as RFFrequencySweep.py)'
    SOURCES = {'ReadsPerStep': 'ReadsPerStep in RFFrequencySweep.py', 'DwellTime': 'DwellTime in RFFrequencySweep.py',
               'GasSettleTime': 'GasSettleTime in RunExperiment.py', 'SparkFrequency': 'SparkFrequency in RFFrequencySweep.py',
               'SparkPower': 'SparkPower in RFFrequencySweep.py'}   # tooltips on page 2: where each default comes from
    SPECTRUM_EVERY = 'frequency'     # with the spectrometer: a spectrum after the reads of every frequency ('read': every read)
    SPECTROMETER_REQUIRED = False    # True: no tick box, it always takes spectra
    SPECTROMETER_TITLE = 'Spectrometer (Ocean Optics OES, as in RunExperiment.py)'
    SPECTRUM_BOX = 'Take a spectrum at every frequency (after its STAT reads)'   # the tick box that turns it on
    PROGRESS_FORMAT = '%v / %m reads'
    # (key, name, label, unit, setting in RunExperiment.py) of the boxes on page 1
    LIST_FIELDS = [
        ('Flows', 'Flow rates', 'Flow rates (sccm, total of both gases)', 'sccm', 'FlowRates'),
        ('Pressures', 'Pressures', 'Pressures (mTorr)', 'mTorr', 'Pressures'),
        ('Gas2Percents', 'Gas 2', 'Gas 2 (% of the total flow)', '%', 'Gas2Percents'),
        ('Powers', 'Delivered powers', 'Delivered powers (W, pow del)', 'W', 'Powers'),
        ('Frequencies', 'Frequencies', 'Frequencies (MHz)', 'MHz', None),
    ]
    # (setting, caption, low, high, decimals, suffix) on page 2
    SPECIFIC_FIELDS = [
        ('ReadsPerStep', 'STAT reads saved per frequency', 1, 50, 0, ''),
        ('DwellTime', 'Wait after each frequency change', 0, 10, 2, ' s'),
        ('MaxReflectedPower', 'Stop above reflected power', 1, PA_REFLECTED_TRIP, 0, ' W'),
        ('GasSettleTime', 'Wait after changing the gas', 0, 600, 0, ' s'),
    ]
    # (setting, caption, low, high, decimals, suffix) of the spectrometer on page 2: settings of RunExperiment.py
    SPECTROMETER_FIELDS = [
        ('SpectraToAverage', 'Spectra averaged', 1, 50, 0, ''),
        ('IntegrationTime_us', 'Integration time (first guess when searching)', 100, 10000000, 0, ' µs'),
        ('TargetCounts', 'Highest peak aimed at', 1000, SATURATION_COUNTS - 1, 0, ' counts'),
        ('IntegrationTimeMin_us', 'Search from', 100, 10000000, 0, ' µs'),
        ('IntegrationTimeMax_us', 'Search up to', 100, 10000000, 0, ' µs'),
        ('IntegrationTimeStep_us', 'In steps of', 100, 10000000, 0, ' µs'),
    ]
    LANGMUIR = False                 # True: the Langmuir probe group on the specifics page (added diagnostics)
    LANGMUIR_TITLE = 'Langmuir probe (Impedans software over Ethernet, as in RunExperiment.py)'
    # (setting, caption, low, high, decimals, suffix) of the Langmuir probe on the specifics page: settings of
    # RunExperiment.py, but the scan time, which is only for the time estimates
    LANGMUIR_FIELDS = [
        ('LangmuirScansToAgree', 'Scans that must agree', 2, 10, 0, ''),
        ('LangmuirTolerance', 'Agree within', 1, 100, 0, ' %'),
        ('LangmuirMaxScans', 'Give up after', 2, 50, 0, ' scans'),
        ('LangmuirScanSeconds', 'One scan takes about', 0.1, 600, 1, ' s'),
    ]
    DIAGNOSTICS_STEP = False         # True: a first step to tick the diagnostics (DiagnosticsWindow)
    DIAGNOSTICS, DIAGNOSTIC_GROUPS, STILL_TO_ADD = [], {}, ''   # what that step lists (DiagnosticsWindow)
    PAGE_TITLES = ['Step 1 of 3: Parameters', 'Step 2 of 3: Experiment specifics', 'Step 3 of 3: Confirm and run']
    FILES_TEXT = ('ExperimentData.csv (one row per read: every input, then the time and the measurements), Sweeps/Sweep_001_'
                  '<flow>_<pressure>_<gas mix>_<power>.csv (one per sweep, saved after every read), Notes.txt and, with '
                  'the spectrometer, Spectra/ (one CSV per frequency of every sweep, and the background)')

    def __init__(self, Main):
        super().__init__(Main, objectName='Central')
        self.Main = Main
        self.Folder = None          # None: DataFrames/<FOLDER_PREFIX>_<date>_<time>, made when it starts
        self.GasList = None         # the MFCs the gas boxes were filled from
        self.Values = {}            # page 1 values as read
        self.Problems = []          # what stops page 1 going on
        self.Plan = None            # what page 3 shows and Start runs
        self.setWindowTitle(self.TITLE)
        self.Defaults = self.LoadDefaults()
        Layout = QtWidgets.QVBoxLayout(self)
        self.Heading = QtWidgets.QLabel(objectName='Medium')
        Layout.addWidget(self.Heading)
        self.Pages = QtWidgets.QStackedWidget()
        Parameters, self.Specifics = self.BuildParameters(), self.BuildSpecifics()
        # Step 2 sits in a scroll area: there its wrapped captions get every line they need (the layouts alone
        # squeeze them to two), and on a short screen it scrolls instead of going off the bottom (FitHeight)
        Scroll = QtWidgets.QScrollArea(widgetResizable=True, frameShape=QtWidgets.QFrame.NoFrame)
        Scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        Scroll.setWidget(self.Specifics)
        Scroll.viewport().setAutoFillBackground(False)
        Scroll.setMinimumWidth(self.Specifics.minimumSizeHint().width()   # so its scroll bar never covers it
                               + self.style().pixelMetric(QtWidgets.QStyle.PM_ScrollBarExtent))
        # The pages in order, and where each is: with DIAGNOSTICS_STEP the diagnostics come first
        Pages = [Parameters, Scroll, self.BuildConfirm()]
        if self.DIAGNOSTICS_STEP:
            Pages.insert(0, self.BuildDiagnostics())   # after the specifics: its ticks show or hide their groups
        for Page in Pages:
            self.Pages.addWidget(Page)
        self.DiagnosticsPage = 0 if self.DIAGNOSTICS_STEP else None
        self.ParametersPage, self.SpecificsPage, self.ConfirmPage = (Pages.index(Page) for Page in Pages[-3:])
        Layout.addWidget(self.Pages, 1)

        Buttons = QtWidgets.QHBoxLayout()
        self.StopButton = QtWidgets.QPushButton('Stop experiment (RF off)', clicked=self.Stop)
        self.BackButton = QtWidgets.QPushButton('< Back', clicked=lambda: self.GoTo(self.Pages.currentIndex() - 1))
        self.NextButton = QtWidgets.QPushButton('Next >', objectName='Primary', clicked=self.Next)
        self.PlasmaButton = QtWidgets.QPushButton('Plasma is on: start', objectName='Primary',
                                                  clicked=lambda: self.Main.Send('SweepPlasmaOn'))
        self.StartButton = QtWidgets.QPushButton('Start experiment', objectName='Primary', clicked=self.Start)
        Buttons.addWidget(self.StopButton)
        Buttons.addStretch()
        for Button in (self.StopButton, self.BackButton, self.NextButton, self.PlasmaButton, self.StartButton):
            Button.setAutoDefault(False)   # Enter in a box doesn't press a button
            if Button is not self.StopButton:
                Buttons.addWidget(Button)
        Layout.addLayout(Buttons)
        self.resize(880, 820)

        self.SetFolder(None)
        self.RefreshGases()
        self.GoTo(0)
        self.FitHeight()   # once every text is in

    def FitHeight(self, Grow=False):
        """As tall as the specifics step (the tallest page) needs at this width, so it doesn't scroll, but no
        taller than the screen the main window is on (it scrolls there instead). Grow: never shorter than now."""
        self.layout().activate()   # gives the pages their size before the window is first shown
        Width = self.Pages.width()
        Needed = self.Specifics.heightForWidth(Width)
        if Needed < 0:
            Needed = self.Specifics.sizeHint().height()
        Screen = QtGui.QGuiApplication.screenAt(self.Main.geometry().center()) or QtGui.QGuiApplication.primaryScreen()
        Room = Screen.availableGeometry().height() - 40   # keeps the title bar on the screen
        Height = max(400, min(self.height() - self.Pages.height() + Needed, Room))
        self.resize(self.width(), max(Height, self.height()) if Grow else Height)

    def LoadDefaults(self):
        """Starting values of every box: RunExperiment.py's chamber settings, RFFrequencySweep.py's sweep."""
        return ExperimentDefaults()

    def Running(self):
        """Is this window's experiment the one running? (one experiment runs at a time)"""
        return self.Main.ExperimentState is not None and self.Main.ExperimentKind == self.KIND

    def FilesText(self):
        """The files it saves, under Save to on the specifics page."""
        return self.FILES_TEXT

    def CountText(self, N, NF, R):
        """Page 3's first line: N sweeps of NF frequencies with R reads at each."""
        return f'{N} sweeps x {NF} frequencies x {R} reads = {N * NF * R} measurements'

    # ---------- the diagnostics step (DIAGNOSTICS_STEP: the added diagnostics window's step 1) ----------
    def BuildDiagnostics(self):
        """
        Step 1: a tick box for each diagnostic in DIAGNOSTICS, with its light and text from the main window's device
        list. Only a connected one can be ticked (one ticked can always be unticked). The ticks are the diagnostics'
        own Use boxes (hidden on the specifics step) and show or hide their settings there (SyncDiagnostics). The
        Langmuir probe's server address can be changed here: Connect asks it (Hardware.DoLangmuirConnect).
        """
        D, Devices = self.Defaults, self.Main.Devices
        Page = QtWidgets.QWidget(objectName='Central')
        Box = QtWidgets.QVBoxLayout(Page)
        Group = QtWidgets.QGroupBox('Diagnostics taken with every measurement')
        Grid = QtWidgets.QGridLayout(Group)
        Grid.addWidget(QtWidgets.QLabel(
            'Every measurement is a STAT read of the PA. Tick the diagnostics to take with it: only connected ones can '
            "be ticked (the lights are the main window's device list: Rescan devices there). The next steps show the "
            'settings of the ones ticked. None ticked: just the STAT reads.', objectName='Caption', wordWrap=True),
            0, 0, 1, 3)
        self.DiagnosticChecks, self.DiagnosticRows = {}, {}
        self.LangmuirAsking = False   # Connect pressed, no answer yet
        Use = {'Spectrometer': self.UseSpectrometer, 'Langmuir': self.UseLangmuir}
        Row = 1
        for Key, Name, _, What in self.DIAGNOSTICS:
            Check = QtWidgets.QCheckBox(Name, objectName='Medium')
            Check.setChecked(Key in D['Diagnostics'] and Devices.get(Key) is not None)
            Check.setToolTip(f"Ticked at the start when Diagnostics in RunExperiment.py has '{Key}' and it is connected")
            Check.toggled.connect(self.SyncDiagnostics)
            Dot = QtWidgets.QLabel()
            Dot.setFixedSize(12, 12)
            Detail = QtWidgets.QLabel(objectName='Caption', wordWrap=True)
            Grid.addWidget(Dot, Row, 0)
            Grid.addWidget(Check, Row, 1, 1, 2)
            Grid.addWidget(QtWidgets.QLabel(What, wordWrap=True), Row + 1, 1, 1, 2)
            Grid.addWidget(Detail, Row + 2, 1, 1, 2)
            Row += 3
            if Key == 'Langmuir':   # its server address, and Connect to ask it
                self.LangmuirAddress = QtWidgets.QLineEdit(Devices.get('LangmuirURL') or ConF.LangmuirURL)
                self.LangmuirAddress.setToolTip('http://<IP address>:<port>, as the Server dialog of the Impedans '
                                                'software (File -> Server) shows them. LangmuirURL in ControlFunctions.py '
                                                'to start with: Connect uses this one until the GUI is closed')
                self.LangmuirAddress.textChanged.connect(lambda: self.LangmuirAddressInfo.setText(''))
                self.LangmuirConnectButton = QtWidgets.QPushButton('Connect', clicked=self.ConnectLangmuir)
                self.LangmuirConnectButton.setAutoDefault(False)
                self.LangmuirConnectButton.setToolTip('Ask the Impedans server at this address (Rescan devices asks it too)')
                self.LangmuirAddressInfo = QtWidgets.QLabel(objectName='Caption', wordWrap=True)
                Grid.addWidget(QtWidgets.QLabel('Server address', objectName='Caption'), Row, 1)
                Grid.addWidget(self.LangmuirAddress, Row + 1, 1)
                Grid.addWidget(self.LangmuirConnectButton, Row + 1, 2)
                Grid.addWidget(self.LangmuirAddressInfo, Row + 2, 1, 1, 2)
                Row += 3
            Grid.setRowMinimumHeight(Row, 8)   # a gap before the next diagnostic
            Row += 1
            self.DiagnosticChecks[Key] = Check
            self.DiagnosticRows[Key] = (Dot, Detail, Use[Key], self.DIAGNOSTIC_GROUPS[Key](self))
        Grid.addWidget(QtWidgets.QLabel(f'Still to add: {self.STILL_TO_ADD}. Each gets a box here once its code is written '
                                        "(see DIAGNOSTICS in this window's code).", objectName='Caption', wordWrap=True),
                       Row, 1, 1, 2)
        Grid.setColumnStretch(1, 1)
        Box.addWidget(Group)
        self.DiagnosticsInfo = QtWidgets.QLabel(objectName='Caption', wordWrap=True)
        Box.addWidget(self.DiagnosticsInfo)
        Box.addStretch()
        self.SyncDiagnostics()
        return Page

    def SyncDiagnostics(self):
        """Step 1's ticks -> each diagnostic's own Use box (hidden on the specifics step), and its settings
        shown there only when it is ticked."""
        for Key, Check in self.DiagnosticChecks.items():
            Dot, Detail, Use, Group = self.DiagnosticRows[Key]
            Use.setChecked(Check.isChecked())
            Group.setVisible(Check.isChecked())
        self.FilesLabel.setText(f'Files: {self.FilesText()}.')
        self.UpdateButtons()

    def DiagnosticsProblems(self):
        """What stops step 1 going on: a diagnostic ticked that isn't connected, or has stopped answering."""
        if not self.DIAGNOSTICS_STEP:
            return []
        Devices, Lost, Problems = self.Main.Devices, self.Main.Devices.get('Lost', {}), []
        for Key, Name, *_ in self.DIAGNOSTICS:
            if not self.DiagnosticChecks[Key].isChecked():
                continue
            if Devices.get(Key) is None:
                How = 'Connect below or Rescan devices' if Key == 'Langmuir' else 'plug it in and Rescan devices'
                Problems.append(f'{Name}: not connected. {How}, or untick it.')
            elif Key in Lost:
                Problems.append(f"{Name}: not answering (red in the main window's device list). Check it and Rescan "
                                'devices, or untick it.')
        return Problems

    def ShowDiagnostics(self):
        """Step 1's lights and texts from the main window's device list, which boxes can be ticked, and what is
        wrong. A diagnostic can be ticked only while it is connected, and unticked always."""
        if not self.DIAGNOSTICS_STEP:
            return
        Devices, Lost = self.Main.Devices, self.Main.Devices.get('Lost', {})
        for Key, Check in self.DiagnosticChecks.items():
            Dot, Detail, Use, Group = self.DiagnosticRows[Key]
            Text = Devices.get(Key)
            if Text and Key in Lost:
                Color, Say = RED, f'{Text}\nNot answering: {Lost[Key]}'
            elif Text:
                Color, Say = GREEN, f'Connected: {Text}'
            elif Key == 'Langmuir':
                Color, Say = RED, f"No answer at {Devices.get('LangmuirURL')}: is the Impedans software open with File -> " \
                                  'Server turned on, and the address right? Then Connect.'
            else:
                Color, Say = RED, 'Not connected: plug it in and Rescan devices in the main window.'
            Dot.setStyleSheet(f'background: {Color}; border-radius: 6px;')
            Detail.setText(Say)
            Check.setEnabled(Check.isChecked() or (Text is not None and Key not in Lost))
        if hasattr(self, 'LangmuirConnectButton'):
            Free = not self.Running() and not self.Main.Closing and not self.Main.Scanning
            self.LangmuirConnectButton.setEnabled(Free and not self.LangmuirAsking)
            self.LangmuirAddress.setEnabled(Free and not self.LangmuirAsking)
        Problems = self.DiagnosticsProblems()
        self.DiagnosticsInfo.setText('\n'.join(Problems) if Problems else f'Each measurement: {self.EachText()}.')
        self.DiagnosticsInfo.setStyleSheet(f'color: {RED};' if Problems else '')

    def EachText(self):
        """What each measurement is: 'a STAT read, a spectrum and a Langmuir measurement' (the diagnostics ticked)."""
        return AndList(['a STAT read', *(Said for Key, _, Said, _ in self.DIAGNOSTICS
                                         if self.DiagnosticChecks[Key].isChecked())])

    def ConnectLangmuir(self):
        """Connect on step 1: ask the Impedans server at the address typed (the device list then shows how it went)."""
        URL = self.LangmuirAddress.text().strip().rstrip('/')   # ScanLangmuir adds the /
        if not re.fullmatch(r'https?://[^\s/:]+(:\d+)?', URL):
            self.LangmuirAddressInfo.setText(f'Type it as http://<IP address>:<port>, e.g. {ConF.LangmuirURL}')
            self.LangmuirAddressInfo.setStyleSheet(f'color: {RED};')
            return
        self.LangmuirAddress.setText(URL)
        self.LangmuirAddressInfo.setStyleSheet('')
        self.LangmuirAddressInfo.setText(f'Asking {URL} (up to 5 s)...')
        self.LangmuirAsking = True   # Connect stays off until it answers (ShowLangmuirConnect)
        self.UpdateButtons()
        self.Main.Send('LangmuirConnect', URL)

    def ShowLangmuirConnect(self, Answered, Text):
        """What Connect found (Hardware.DoLangmuirConnect). The light above is the device list's."""
        self.LangmuirAsking = False
        self.LangmuirAddressInfo.setText(Text)
        self.LangmuirAddressInfo.setStyleSheet('' if Answered else f'color: {RED};')
        self.UpdateButtons()

    # ---------- page 1: parameters ----------
    def BuildParameters(self):
        D = self.Defaults
        Page = QtWidgets.QWidget(objectName='Central')
        Box = QtWidgets.QVBoxLayout(Page)

        Gases = QtWidgets.QGroupBox('Gases (the Alicat MFCs the main window found)')
        Grid = QtWidgets.QGridLayout(Gases)
        self.Gas1, self.Gas2 = QtWidgets.QComboBox(), QtWidgets.QComboBox()
        for Column, (Combo, Caption) in enumerate([(self.Gas1, 'Gas 1: main gas (its flow sets the pressure)'),
                                                   (self.Gas2, 'Gas 2: mixed in')]):
            Combo.currentIndexChanged.connect(self.CheckParameters)
            Grid.addWidget(QtWidgets.QLabel(Caption, objectName='Caption'), 0, Column)
            Grid.addWidget(Combo, 1, Column)
        Box.addWidget(Gases)

        Group = QtWidgets.QGroupBox('Conditions to step through')
        Grid = QtWidgets.QGridLayout(Group)
        Grid.addWidget(QtWidgets.QLabel('Comma-separated values, e.g. 100, 200. A range is start:stop:step with the stop '
                                        'included, e.g. 2400:2440:2.', objectName='Caption', wordWrap=True), 0, 0, 1, 3)
        self.Lists, self.Previews = {}, {}
        for Row, (Key, Name, Label, Unit, Setting) in enumerate(self.LIST_FIELDS, start=1):
            if Setting is None:   # frequencies: the range of RFFrequencySweep.py
                Text = f"{D['StartFrequency']}:{D['StopFrequency']}:{D['StepFrequency']}"
            else:
                Text = ', '.join(f'{V:g}' for V in D[Setting])
            Edit = QtWidgets.QLineEdit(Text)
            Edit.setToolTip(f'{Setting} in RunExperiment.py' if Setting else
                            'StartFrequency:StopFrequency:StepFrequency of RFFrequencySweep.py, or a list')
            Edit.textChanged.connect(self.CheckParameters)
            Preview = QtWidgets.QLabel(objectName='Caption', wordWrap=True)
            Grid.addWidget(QtWidgets.QLabel(Label), Row, 0)
            Grid.addWidget(Edit, Row, 1)
            Grid.addWidget(Preview, Row, 2)
            self.Lists[Key], self.Previews[Key] = Edit, Preview
        Grid.setColumnStretch(1, 2)
        Grid.setColumnStretch(2, 3)
        Box.addWidget(Group)

        Box.addWidget(QtWidgets.QLabel(self.RUN_ORDER, objectName='Caption', wordWrap=True))
        self.CurveInfo = QtWidgets.QLabel(objectName='Caption', wordWrap=True)
        self.ProblemText = QtWidgets.QLabel(wordWrap=True)
        self.ProblemText.setStyleSheet(f'color: {RED};')
        Box.addWidget(self.CurveInfo)
        Box.addWidget(self.ProblemText)
        Box.addStretch()
        return Page

    def RefreshGases(self):
        """When the main window's devices or curves change: fill the gas boxes again from the MFCs it found
        (starting at Gas1 / Gas2 of RunExperiment.py, Argon and Nitrogen, and keeping what you picked if it
        is still there), and check page 1 again."""
        M = self.Main
        MFCs = [(D['address'], D['gas']) for D in M.Devices['MFCs']]
        Seen = (MFCs, M.Devices['Butterfly'] is not None, M.Devices['Alicat'] is not None, M.CurvesLoaded,
                M.Hw.CurveFile, M.Devices['PAMaxPower'], tuple(sorted(M.Devices.get('Lost', {}))))
        if Seen == getattr(self, 'Seen', None):
            return
        self.Seen = Seen
        if MFCs == self.GasList:
            self.CheckParameters()
            return
        First = not self.GasList   # nothing found before (opened before the scan): start at the defaults
        self.GasList = MFCs
        Wanted = {Combo: Combo.currentData() for Combo in (self.Gas1, self.Gas2)}
        if First:   # the gas names in RunExperiment.py -> what the Alicat reports
            for Combo, Name in ((self.Gas1, self.Defaults['Gas1']), (self.Gas2, self.Defaults['Gas2'])):
                Alicat = ALICAT_GAS_NAMES.get(Name, Name or '').lower()
                Wanted[Combo] = next((A for A, G in MFCs if G.lower() in (Alicat, str(Name).lower())), None)
        for Combo in (self.Gas1, self.Gas2):
            Combo.blockSignals(True)
            Combo.clear()
            if Combo is self.Gas2:
                Combo.addItem('None (Gas 1 only)', None)
            for Address, Gas in MFCs:
                Combo.addItem(f'{Gas}   (MFC {Address})', Address)
            Index = Combo.findData(Wanted[Combo]) if Wanted[Combo] is not None else -1
            Combo.setCurrentIndex(Index if Index >= 0 else 0)
            Combo.blockSignals(False)
        if First and self.Gas2.currentData() == self.Gas1.currentData():
            self.Gas2.setCurrentIndex(0)
        self.CheckParameters()

    def GasOf(self, Combo):
        """{'address': 'A', 'gas': 'Ar'} picked in a gas box, or None."""
        Address = Combo.currentData()
        Gas = dict(self.GasList or []).get(Address)
        return None if Address is None or Gas is None else {'address': Address, 'gas': Gas}

    def ReadParameters(self):
        """The page 1 values ({'Flows': [...], ...}, pressures lowest first) and the problems found."""
        M = self.Main
        Values, Problems = {}, []
        Gas1, Gas2 = self.GasOf(self.Gas1), self.GasOf(self.Gas2)
        Captions = {Key: Name for Key, Name, *_ in self.LIST_FIELDS}
        for Key, Caption, Label, Unit, Setting in self.LIST_FIELDS:
            Edit, Preview = self.Lists[Key], self.Previews[Key]
            if Key == 'Gas2Percents' and Gas2 is None:
                Edit.setEnabled(False)
                Values[Key] = [0.0]
                Preview.setText('No Gas 2: Gas 1 only')
                continue
            Edit.setEnabled(True)
            try:
                V = ParseValues(Edit.text())
            except ValueError as e:
                Problems.append(f'{Caption}: {e}')
                Preview.setText('--')
                continue
            if Key == 'Pressures':
                V = sorted(set(V))   # always lowest first
            Values[Key] = V
            Preview.setText(ShortList(V, Unit) + ('   (run lowest first)' if Key == 'Pressures' and len(V) > 1 else ''))

        MaxPower, (Low, High) = M.Devices['PAMaxPower'], PA_FREQUENCY_RANGE
        Limits = {'Flows': (lambda V: 0 < V <= MAX_FLOW, f'between 0 and {MAX_FLOW} sccm'),
                  'Pressures': (lambda V: V > 0, 'above 0 mTorr'),
                  'Gas2Percents': (lambda V: 0 <= V < 100, 'from 0 to below 100 %'),
                  'Powers': (lambda V: 1 <= V <= MaxPower and V == int(V), f'whole watts, 1-{MaxPower} W'),
                  'Frequencies': (lambda V: Low <= V <= High and V == int(V), f'whole MHz, {Low}-{High} MHz')}
        for Key, (Good, Text) in Limits.items():
            Bad = [V for V in Values.get(Key, []) if not Good(V)]
            if Bad:
                Problems.append(f"{Captions[Key]}: {ShortList(Bad)} {'is' if len(Bad) == 1 else 'are'} not {Text}")
        for Key in ('Powers', 'Frequencies'):
            Values[Key] = [int(V) for V in Values.get(Key, [])]

        # The devices and gases
        if M.Devices['Butterfly'] is None or M.Devices['Alicat'] is None:
            Problems.append('Connect the butterfly valve and the Alicat MFCs in the main window (Rescan devices).')
        Lost = [DEVICE_NAMES[Key] for Key in ('Butterfly', 'Alicat', 'PA') if Key in M.Devices.get('Lost', {})]
        if Lost:
            Problems.append(f"Not responding (red in the main window's device list): {', '.join(Lost)}. Check the cable "
                            'and power, then Rescan devices (or Initialize PA again for the PA).')
        if not M.CurvesLoaded or M.Hw.Curves is None:
            Problems.append('No pressure-flow curves: load them in the main window (Load curves...).')
        if Gas1 is None:
            Problems.append('Pick Gas 1.')
        elif Gas2 is not None and Gas2['address'] == Gas1['address']:
            Problems.append('Gas 1 and Gas 2 are the same MFC.')

        # Can the valve reach every pressure at every flow and gas mix? The pressure control reads the Gas 1
        # MFC, so this uses the Gas 1 part of the flow, as RunExperiment.py does before it touches anything.
        Ready = all(Key in Values for Key in ('Flows', 'Pressures', 'Gas2Percents')) and M.Hw.Curves is not None
        if Ready and not Problems:
            Unreachable = []
            for Flow in Values['Flows']:
                for Percent in Values['Gas2Percents']:
                    Gas1Flow = Flow * (100 - Percent) / 100
                    Mix = f', {Percent:g} % Gas 2' if Gas2 is not None else ''
                    if Gas1Flow < ConF.MIN_GAS_FLOW:
                        Unreachable.append(f'{Flow:g} sccm{Mix}: Gas 1 would get {Gas1Flow:.2f} sccm, below '
                                           f'{ConF.MIN_GAS_FLOW} sccm')
                        continue
                    for Pressure in Values['Pressures']:
                        try:
                            ConF.FindValvePosition(M.Hw.Curves, Gas1Flow, Pressure)
                        except ValueError as e:
                            Unreachable.append(f'{Pressure:g} mTorr at {Flow:g} sccm{Mix}: {e}')
            Problems += Unreachable[:3] + ([f'...and {len(Unreachable) - 3} more.'] if len(Unreachable) > 3 else [])

        if all(Key in Values for Key, *_ in self.LIST_FIELDS):
            Sweeps = (len(Values['Flows']) * len(Values['Pressures']) * len(Values['Gas2Percents'])
                      * len(Values['Powers']))
            if Sweeps > MAX_EXPERIMENT_SWEEPS:
                Problems.append(f'{Sweeps} sweeps: more than {MAX_EXPERIMENT_SWEEPS}. Is a range right?')
        return Values, Problems

    def CheckParameters(self):
        self.Values, self.Problems = self.ReadParameters()
        self.ProblemText.setText('\n'.join(self.Problems))
        Hw = self.Main.Hw
        if Hw.Curves is not None and Hw.CurveFile is not None:
            self.CurveInfo.setText(f'Pressure set points use the curves loaded in the main window: {Hw.CurveFile.name} '
                                   f'({Hw.CurveSummary()}), with the flow of Gas 1. Every pressure is checked on them.')
        else:
            self.CurveInfo.setText('')
        self.UpdateButtons()

    # ---------- page 2: experiment specifics ----------
    def BuildSpecifics(self):
        D = self.Defaults
        Page = QtWidgets.QWidget(objectName='Central')
        Box = QtWidgets.QVBoxLayout(Page)

        Group = QtWidgets.QGroupBox(self.SPECIFIC_TITLE)
        Grid = QtWidgets.QGridLayout(Group)
        self.Spins = {}
        for i, (Key, Caption, Low, High, Decimals, Suffix) in enumerate(self.SPECIFIC_FIELDS):
            Row, Column = divmod(i, 4)   # the four in one row: step 2 then fits a 1080p screen
            Spin = self.Main.Spin(Low, High, Decimals, D[Key], Suffix)
            Spin.setToolTip(self.SOURCES.get(Key, ''))
            Grid.addWidget(QtWidgets.QLabel(Caption, objectName='Caption'), 2 * Row, Column)
            Grid.addWidget(Spin, 2 * Row + 1, Column)
            self.Spins[Key] = Spin
        self.Spins['MaxReflectedPower'].setToolTip(
            f'A read above this turns RF off and stops the experiment. At most {PA_REFLECTED_TRIP} W, the trip limit '
            'of the main window.')
        Box.addWidget(Group)

        Group = QtWidgets.QGroupBox('Lighting the plasma (once, after the first gas and pressure are set)')
        Grid = QtWidgets.QGridLayout(Group)
        for Column, (Key, Caption, Low, High, Decimals, Suffix) in enumerate(SweepWindow.SPARK_FIELDS):
            Value = SWEEP_FALLBACK[Key] if D[Key] is None else D[Key]   # None: see NoSpark
            Spin = self.Main.Spin(Low, High, Decimals, Value, Suffix)
            Spin.setToolTip(self.SOURCES.get(Key, ''))
            Grid.addWidget(QtWidgets.QLabel(Caption, objectName='Caption'), 0, Column)
            Grid.addWidget(Spin, 1, Column)
            self.Spins[Key] = Spin
        self.NoSpark = QtWidgets.QCheckBox('None: I light the plasma myself before starting (no "Is the plasma on?")')
        self.NoSpark.setChecked(D['SparkFrequency'] is None or D['SparkPower'] is None)
        self.NoSpark.toggled.connect(self.UpdateButtons)
        Grid.addWidget(self.NoSpark, 2, 0, 1, 3)
        Grid.setColumnStretch(2, 1)
        Box.addWidget(Group)

        # Spectrometer: an OES spectrum after the STAT reads of every frequency, or after every read (SPECTRUM_EVERY;
        # ExperimentJob.TakeSpectrum)
        Group = self.SpectrometerGroup = QtWidgets.QGroupBox(self.SPECTROMETER_TITLE)
        Grid = QtWidgets.QGridLayout(Group)
        self.UseSpectrometer = QtWidgets.QCheckBox(self.SPECTRUM_BOX)
        self.UseSpectrometer.setVisible(not self.DIAGNOSTICS_STEP)   # there step 1 ticks it (SyncDiagnostics)
        if self.SPECTROMETER_REQUIRED:   # ticked for good (ShowSpectrometer keeps it greyed out)
            self.UseSpectrometer.setChecked(True)
            self.UseSpectrometer.setToolTip('Always on in this experiment')
        else:
            self.UseSpectrometer.setChecked('Spectrometer' in D['Diagnostics']
                                            and self.Main.Devices.get('Spectrometer') is not None)
            self.UseSpectrometer.setToolTip("Ticked at the start when Diagnostics in RunExperiment.py has 'Spectrometer' "
                                            'and the main window found one')
        self.SearchTime = QtWidgets.QCheckBox('Search the integration time for every spectrum, so the highest peak is '
                                              'near the counts aimed at')
        self.SearchTime.setChecked(bool(D['SearchIntegrationTime']))
        self.SearchTime.setToolTip('SearchIntegrationTime in RunExperiment.py. Off: the integration time above throughout')
        for Check in (self.UseSpectrometer, self.SearchTime):
            Check.toggled.connect(self.UpdateButtons)
        self.SpecSpins = {}
        for Key, Caption, Low, High, Decimals, Suffix in self.SPECTROMETER_FIELDS:
            Spin = self.Main.Spin(Low, High, Decimals, D[Key], Suffix)
            Spin.setToolTip(f'{Key} in RunExperiment.py')
            Spin.valueChanged.connect(self.UpdateButtons)
            self.SpecSpins[Key] = Spin
        Grid.addWidget(self.UseSpectrometer, 0, 0, 1, 4)
        for Column, Key in enumerate(('SpectraToAverage', 'IntegrationTime_us')):
            Grid.addWidget(QtWidgets.QLabel(self.SPECTROMETER_FIELDS[Column][1], objectName='Caption'), 1, Column)
            Grid.addWidget(self.SpecSpins[Key], 2, Column)
        Grid.addWidget(self.SearchTime, 3, 0, 1, 4)
        for Column, (Key, Caption, *_) in enumerate(self.SPECTROMETER_FIELDS[2:]):
            Grid.addWidget(QtWidgets.QLabel(Caption, objectName='Caption'), 4, Column)
            Grid.addWidget(self.SpecSpins[Key], 5, Column)
        self.SpecInfo = QtWidgets.QLabel(objectName='Caption', wordWrap=True)
        Grid.addWidget(self.SpecInfo, 6, 0, 1, 4)
        Box.addWidget(Group)

        if self.LANGMUIR:
            self.LangmuirGroup = self.BuildLangmuir()
            Box.addWidget(self.LangmuirGroup)

        Group = QtWidgets.QGroupBox('Save to')
        Grid = QtWidgets.QGridLayout(Group)
        self.FolderLabel = QtWidgets.QLabel(wordWrap=True)
        self.BrowseButton = QtWidgets.QPushButton('Browse...', clicked=self.BrowseFolder)
        self.BrowseButton.setToolTip('Pick the folder this experiment saves in (the dialog can make a new one)')
        self.DefaultFolderButton = QtWidgets.QPushButton('Default folder', clicked=lambda: self.SetFolder(None))
        self.DefaultFolderButton.setToolTip(f'Back to a new DataFrames/{self.FOLDER_PREFIX}_<date>_<time> folder')
        for Button in (self.BrowseButton, self.DefaultFolderButton):
            Button.setAutoDefault(False)
        Grid.addWidget(self.FolderLabel, 0, 0)
        Grid.addWidget(self.BrowseButton, 0, 1, QtCore.Qt.AlignTop)
        Grid.addWidget(self.DefaultFolderButton, 0, 2, QtCore.Qt.AlignTop)
        # Append: add this run's rows to the ExperimentData.csv of an earlier run (DataFrameToAppend in RunExperiment.py)
        self.AppendFile = None      # the ExperimentData.csv picked to add to
        self.AppendLast, self.AppendProblem = 0, ''   # its last sweep number, or what is wrong with it
        self.Append = QtWidgets.QCheckBox('Append to an existing ExperimentData.csv')
        self.Append.setToolTip('This run still saves in its own folder; once it has ended you are asked whether to add '
                               'its rows after the ones in this file. Its sweeps are numbered on from the last one there')
        self.Append.toggled.connect(self.AppendToggled)
        self.AppendBrowseButton = QtWidgets.QPushButton('Browse...', clicked=self.BrowseAppend)
        self.AppendBrowseButton.setToolTip('Pick the ExperimentData.csv to add this run to')
        self.AppendBrowseButton.setAutoDefault(False)
        self.AppendLabel = QtWidgets.QLabel(objectName='Caption', wordWrap=True)
        Grid.addWidget(self.Append, 1, 0)
        Grid.addWidget(self.AppendBrowseButton, 1, 1)
        Grid.addWidget(self.AppendLabel, 2, 0, 1, 3)
        self.FilesLabel = QtWidgets.QLabel(f'Files: {self.FilesText()}.', objectName='Caption', wordWrap=True)
        Grid.addWidget(self.FilesLabel, 3, 0, 1, 3)
        self.Notes = QtWidgets.QLineEdit(placeholderText='What is in the chamber etc. Saved in Notes.txt')
        Grid.addWidget(QtWidgets.QLabel('Notes', objectName='Caption'), 4, 0, 1, 3)
        Grid.addWidget(self.Notes, 5, 0, 1, 3)
        Grid.setColumnStretch(0, 1)
        Box.addWidget(Group)

        Group = QtWidgets.QGroupBox('At the end')
        Line = QtWidgets.QVBoxLayout(Group)
        self.EndSafe = QtWidgets.QCheckBox(f'Turn the gas off and open the valve (in steps above '
                                           f'{ConF.TURBO_SAFE_PRESSURE_MTORR} mTorr), as RunExperiment.py does')
        self.EndSafe.setChecked(True)
        Line.addWidget(self.EndSafe)
        Line.addWidget(QtWidgets.QLabel('Also on Stop, a reflected-power trip or an error. RF always goes off.',
                                        objectName='Caption'))
        Box.addWidget(Group)
        Box.addStretch()
        return Page

    def BuildLangmuir(self):
        """The specifics page's Langmuir probe group (LANGMUIR): a Langmuir measurement after every read
        (ExperimentJob.MeasureLangmuir). Its starting values are the Langmuir settings of RunExperiment.py. It is
        ticked on step 1 (UseLangmuir is that tick, kept hidden here) and its server address is set there too."""
        D = self.Defaults
        Group = QtWidgets.QGroupBox(self.LANGMUIR_TITLE)
        Grid = QtWidgets.QGridLayout(Group)
        self.UseLangmuir = QtWidgets.QCheckBox('Langmuir probe')
        self.UseLangmuir.setVisible(False)   # step 1 ticks it (SyncDiagnostics)
        self.UseLangmuir.toggled.connect(self.UpdateButtons)
        Grid.addWidget(self.UseLangmuir, 0, 0, 1, 4)
        Values = {'LangmuirScansToAgree': D['LangmuirScansToAgree'], 'LangmuirTolerance': D['LangmuirTolerance'] * 100,
                  'LangmuirMaxScans': D['LangmuirMaxScans'], 'LangmuirScanSeconds': LANGMUIR_SCAN_SECONDS}
        Tips = {'LangmuirScansToAgree': 'LangmuirScansToAgree in RunExperiment.py: their Vp, Ne and Te must agree',
                'LangmuirTolerance': 'LangmuirTolerance in RunExperiment.py: (max - min) / mean of each, at most this',
                'LangmuirMaxScans': 'LangmuirMaxScans in RunExperiment.py: then the values are NaN, the curves still saved',
                'LangmuirScanSeconds': 'Only for the time estimates: how long one scan takes with the settings in the '
                                       'Impedans software'}
        self.LangmuirSpins = {}
        for Column, (Key, Caption, Low, High, Decimals, Suffix) in enumerate(self.LANGMUIR_FIELDS):
            Spin = self.Main.Spin(Low, High, Decimals, Values[Key], Suffix)
            Spin.setToolTip(Tips[Key])
            Spin.valueChanged.connect(self.UpdateButtons)
            Grid.addWidget(QtWidgets.QLabel(Caption, objectName='Caption'), 1, Column)
            Grid.addWidget(Spin, 2, Column)
            self.LangmuirSpins[Key] = Spin
        self.LangmuirInfo = QtWidgets.QLabel(objectName='Caption', wordWrap=True)
        Grid.addWidget(self.LangmuirInfo, 3, 0, 1, 4)
        return Group

    def LangmuirSettings(self):
        """The Langmuir settings, as the plan (and RunExperiment.py) names them: Langmuir (ticked on step 1),
        LangmuirURL (the server the main window's device list asked: Connect on step 1 changes it),
        LangmuirScansToAgree, LangmuirTolerance (0.15 = 15 %), LangmuirMaxScans, LangmuirScanSeconds.
        Just Langmuir False in a window without the group."""
        if not self.LANGMUIR:
            return {'Langmuir': False}
        S = {Key: Spin.value() for Key, Spin in self.LangmuirSpins.items()}
        return {'Langmuir': self.UseLangmuir.isChecked(),
                'LangmuirURL': self.Main.Devices.get('LangmuirURL') or ConF.LangmuirURL,
                'LangmuirScansToAgree': int(round(S['LangmuirScansToAgree'])),
                'LangmuirTolerance': S['LangmuirTolerance'] / 100,
                'LangmuirMaxScans': int(round(S['LangmuirMaxScans'])),
                'LangmuirScanSeconds': S['LangmuirScanSeconds']}

    def LangmuirProblem(self):
        """What stops the Langmuir settings being used ('' if nothing). Whether it is connected is step 1's
        (DiagnosticsProblems), and Start asks its server once more (Hardware.DoStartExperiment)."""
        if not self.LANGMUIR or not self.UseLangmuir.isChecked():
            return ''
        S = self.LangmuirSettings()
        if S['LangmuirMaxScans'] < S['LangmuirScansToAgree']:
            return (f'Langmuir: "Give up after" must be at least the {S["LangmuirScansToAgree"]} scans that '
                    'must agree.')
        return ''

    def ShowLangmuirSettings(self):
        """Grey out the Langmuir settings while it is off and say what it will do (or what is wrong)."""
        if not self.LANGMUIR:
            return
        On = self.UseLangmuir.isChecked()
        for Spin in self.LangmuirSpins.values():
            Spin.setEnabled(On)
        Problem = self.LangmuirProblem()
        if Problem:
            Text = Problem
        elif not On:
            Text = 'Off.'
        else:
            S = self.LangmuirSettings()
            Most = S['LangmuirMaxScans'] * (S['LangmuirScanSeconds'] + LANGMUIR_SCAN_OVERHEAD)
            Text = (f"At least {Duration(LangmuirEstimate(S))} per measurement ({S['LangmuirScansToAgree']} scans), up "
                    f'to {Duration(Most)} when scans have to be retaken. The scans use the settings selected in the '
                    f"Impedans software at {S['LangmuirURL']}. The row gets the mean Vp, Vf, Ne and Te and the path of "
                    'its I-V curves in Langmuir/.')
        self.LangmuirInfo.setText(Text)
        self.LangmuirInfo.setStyleSheet(f'color: {RED};' if Problem else '')

    def SpectrometerSettings(self):
        """The spectrometer settings on page 2, as the plan (and RunExperiment.py) names them."""
        S = {Key: Spin.value() for Key, Spin in self.SpecSpins.items()}
        for Key in ('SpectraToAverage', 'IntegrationTime_us', 'IntegrationTimeMin_us', 'IntegrationTimeMax_us',
                    'IntegrationTimeStep_us'):
            S[Key] = int(round(S[Key]))
        S.update(Spectrometer=self.UseSpectrometer.isChecked(), SearchIntegrationTime=self.SearchTime.isChecked())
        return S

    def SpectrometerProblem(self):
        """What stops the spectrometer settings being used ('' if nothing)."""
        if not self.UseSpectrometer.isChecked():
            return ''
        Or = '' if self.SPECTROMETER_REQUIRED else ', or untick it' + (' on step 1' if self.DIAGNOSTICS_STEP else '')
        if self.Main.Devices.get('Spectrometer') is None:
            return f'No spectrometer connected: plug it in and Rescan devices in the main window{Or}.'
        if 'Spectrometer' in self.Main.Devices.get('Lost', {}):
            return (f"The spectrometer isn't answering (red in the main window's device list): check its USB cable, "
                    f'then Rescan devices{Or}.')
        S = self.SpectrometerSettings()
        if S['SearchIntegrationTime'] and S['IntegrationTimeMin_us'] > S['IntegrationTimeMax_us']:
            return 'Integration time search: "Search from" is above "Search up to".'
        return ''

    def SpecificProblems(self):
        """What stops page 2 going on: the file to append to, the spectrometer, the Langmuir probe."""
        return [Problem for Problem in (self.AppendProblem, self.SpectrometerProblem(), self.LangmuirProblem())
                if Problem]

    def ShowSpectrometer(self):
        """Grey out the spectrometer settings not in use and say what it will do (or what is wrong)."""
        On, Search = self.UseSpectrometer.isChecked(), self.SearchTime.isChecked()
        self.UseSpectrometer.setEnabled(not self.SPECTROMETER_REQUIRED   # can always untick, unless it is required
                                        and (On or self.Main.Devices.get('Spectrometer') is not None))
        self.SearchTime.setEnabled(On)
        for Key, Spin in self.SpecSpins.items():
            Spin.setEnabled(On and (Search or Key in ('SpectraToAverage', 'IntegrationTime_us')))
        Problem = self.SpectrometerProblem()
        if Problem:
            Text = Problem
        elif not On:
            Text = ('Off.' if self.Main.Devices.get('Spectrometer') is not None else
                    'No spectrometer connected (main window: Devices).')
        else:
            S = self.SpectrometerSettings()
            Times = SpectrumIntegrationTimes(S)
            Text = (f'About {SpectrumEstimate(S):.1f} s per spectrum (more when the search picks a long time). '
                    + (f'The search picks from {len(Times)} integration times. ' if Search else '')
                    + 'The background (plasma off) is taken at the end, once RF is off, at every integration time '
                      'used, and subtracted into each spectrum file.')
        self.SpecInfo.setText(Text)
        self.SpecInfo.setStyleSheet(f'color: {RED};' if Problem else '')

    def SetFolder(self, Folder):
        """Folder: where the experiment saves, or None for a new DataFrames/<FOLDER_PREFIX>_<date>_<time>."""
        self.Folder = None if Folder is None else pathlib.Path(Folder)
        self.ShowSaveTo()

    def Appending(self):
        """True when this run adds its rows to an existing ExperimentData.csv (Append ticked, a file picked)."""
        return self.Append.isChecked() and self.AppendFile is not None

    def SaveFolder(self):
        """The folder the run saves its files in, appending or not: the one picked, or None for a new one."""
        return self.Folder

    def FolderText(self):
        """The folder it saves in, for the labels. It may wrap after any \\ (a zero-width space there), so a long
        path wraps instead of making step 2 wider than its scroll area."""
        Folder = self.SaveFolder()
        Text = str(DefaultDataFolder() / f'{self.FOLDER_PREFIX}_<date>_<time>') if Folder is None else str(Folder)
        return Text.replace('\\', '\\​').replace('/', '/​')

    def BrowseFolder(self):
        Start = self.Folder or DefaultDataFolder()
        if not Start.exists():   # DataFrames isn't in git, so a fresh copy won't have it
            Start = MainFolder
        Folder = QtWidgets.QFileDialog.getExistingDirectory(self, 'Folder to save the experiment in', str(Start))
        if Folder:
            self.SetFolder(Folder)

    def AppendToggled(self, On):
        """Ticking Append with no file picked yet opens the file dialog; cancelling it unticks the box."""
        if On and self.AppendFile is None:
            self.BrowseAppend()
            if self.AppendFile is None:
                self.Append.setChecked(False)
                return
        self.ShowSaveTo()

    def BrowseAppend(self):
        """Pick the ExperimentData.csv this run adds to (and tick Append)."""
        Start = self.AppendFile or self.Folder or DefaultDataFolder()
        if not Start.exists():
            Start = MainFolder
        File, _ = QtWidgets.QFileDialog.getOpenFileName(self, 'ExperimentData.csv to add this run to', str(Start),
                                                        'CSV files (*.csv);;All files (*)')
        if not File:
            return
        self.AppendFile = pathlib.Path(File)
        self.Append.blockSignals(True)   # AppendToggled would open the dialog again
        self.Append.setChecked(True)
        self.Append.blockSignals(False)
        self.ShowSaveTo()

    def ShowSaveTo(self):
        """The 'Save to' labels. With Append, reads the picked file again: how many reads and sweeps it has
        (self.AppendLast, the number the new sweeps follow) or what is wrong with it (self.AppendProblem)."""
        self.AppendLast, self.AppendProblem = 0, ''
        if self.Appending():
            try:
                if self.Folder is not None and SameFile(self.AppendFile, self.Folder / 'ExperimentData.csv'):
                    raise ValueError(SAME_FILE_TEXT)
                Rows, self.AppendLast = ExistingExperimentData(self.AppendFile)
                Info = (f'{self.AppendFile.name} has {len(Rows)} reads in sweeps up to {self.AppendLast}: they are '
                        f'kept. This run saves in its own folder, its sweeps numbered from {self.AppendLast + 1}, '
                        'and once it has ended you are asked whether to append its rows to this file.')
            except ValueError as e:
                self.AppendProblem = Info = str(e)
            self.FolderLabel.setText(f'Saves in {self.FolderText()}, then asks to append to {self.AppendFile.name}')
        else:
            Info = '' if self.AppendFile is None else 'Append is off: this run writes its own ExperimentData.csv.'
            self.FolderLabel.setText(f'Saves in {self.FolderText()}')
        self.AppendLabel.setText(Info)
        self.AppendLabel.setVisible(bool(Info))   # no empty gap under the Append box
        self.AppendLabel.setStyleSheet(f'color: {RED};' if self.AppendProblem else '')
        self.UpdateButtons()

    # ---------- page 3: confirm and run ----------
    def BuildConfirm(self):
        Page = QtWidgets.QWidget(objectName='Central')
        Box = QtWidgets.QVBoxLayout(Page)
        self.EstimateLabel = QtWidgets.QLabel(objectName='Status', wordWrap=True)
        Box.addWidget(self.EstimateLabel)
        self.Table = QtWidgets.QTableWidget(0, 7)
        self.Table.setHorizontalHeaderLabels(['Sweep', 'Flow (sccm)', 'Pressure (mTorr)', 'Gas 2 (%)', 'Power (W)',
                                              'Before the sweep', 'Time'])
        self.Table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.Table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.Table.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.Table.verticalHeader().setVisible(False)
        self.Table.horizontalHeader().setStretchLastSection(True)
        Box.addWidget(self.Table, 1)
        self.Info = QtWidgets.QLabel(objectName='Caption', wordWrap=True)
        Box.addWidget(self.Info)
        self.Progress = QtWidgets.QProgressBar(format=self.PROGRESS_FORMAT)
        self.Progress.setValue(0)
        self.Status = QtWidgets.QLabel('Not started', objectName='Status', wordWrap=True)
        self.Status.setMinimumHeight(2 * self.Status.fontMetrics().lineSpacing() + 8)
        self.LastRead = QtWidgets.QLabel('', objectName='Caption', wordWrap=True)
        self.LastSpectrum = QtWidgets.QLabel('', objectName='Caption', wordWrap=True)
        self.LastLangmuir = QtWidgets.QLabel('', objectName='Caption', wordWrap=True)
        for Widget in (self.Progress, self.Status, self.LastRead, self.LastSpectrum, self.LastLangmuir):
            Box.addWidget(Widget)
        return Page

    def MakePlan(self):
        """Everything the experiment needs (ExperimentJob), from pages 1 and 2."""
        S = {Key: Spin.value() for Key, Spin in self.Spins.items()}
        Plan = {Key: list(self.Values[Key]) for Key, *_ in self.LIST_FIELDS}
        Plan.update(Kind=self.KIND, SpectrumEvery=self.SPECTRUM_EVERY,   # Kind: which job runs it (EXPERIMENT_JOBS)
                    Gas1=self.GasOf(self.Gas1), Gas2=self.GasOf(self.Gas2),
                    ReadsPerStep=int(round(S['ReadsPerStep'])), DwellTime=S['DwellTime'],
                    MaxReflectedPower=int(round(S['MaxReflectedPower'])), GasSettleTime=S['GasSettleTime'],
                    SparkFrequency=None if self.NoSpark.isChecked() else int(round(S['SparkFrequency'])),
                    SparkPower=None if self.NoSpark.isChecked() else int(round(S['SparkPower'])),
                    Folder=self.SaveFolder(), AppendTo=self.AppendFile if self.Appending() else None,
                    FirstSweep=self.AppendLast + 1 if self.Appending() else 1,   # shown on page 3; the run reads the file again
                    Notes=self.Notes.text().strip(), EndSafe=self.EndSafe.isChecked())
        Plan.update(self.SpectrometerSettings())   # Spectrometer, SpectraToAverage, IntegrationTime_us, ...
        Plan.update(self.LangmuirSettings())       # Langmuir, LangmuirURL, LangmuirScansToAgree, ...
        return Plan

    def FillConfirm(self):
        """Page 3: every sweep in run order with its time, the estimate, and what will happen."""
        M = self.Main
        P = self.Plan = self.MakePlan()
        Conditions = ExperimentConditions(P)
        Times = ExperimentTimes(P, Conditions, M.Hw.Latest.get('Pressure'))
        self.Table.setRowCount(len(Conditions))
        for Row, (C, T) in enumerate(zip(Conditions, Times)):
            Before = 'gas + pressure' if C['NewGas'] else ('pressure' if C['NewSetting'] else '')
            Cells = [f"{P['FirstSweep'] + Row}", f"{C['Flow']:g}", f"{C['Pressure']:g}",
                     f"{C['Gas2Percent']:g}" if P['Gas2'] is not None else '--', f"{C['Power']:g}", Before,
                     Duration(sum(T))]
            for Column, Text in enumerate(Cells):
                Item = QtWidgets.QTableWidgetItem(Text)
                Item.setTextAlignment(QtCore.Qt.AlignCenter)
                self.Table.setItem(Row, Column, Item)
        self.Table.resizeColumnsToContents()
        self.Table.clearSelection()

        N, NF, R = len(Conditions), len(P['Frequencies']), P['ReadsPerStep']
        Gas, Pressure, Sweep = (sum(T[i] for T in Times) for i in range(3))
        Total = Gas + Pressure + Sweep
        Finish = time.strftime('%H:%M', time.localtime(time.time() + Total))
        if not self.Running():
            self.Progress.setRange(0, N * NF * R)
            self.Progress.setValue(0)
        self.EstimateLabel.setText(
            f'{self.CountText(N, NF, R)}\n'
            f'Estimated time {Duration(Total)}: sweeps {Duration(Sweep)}, gas changes {Duration(Gas)}, '
            f'pressure set points {Duration(Pressure)} (rough: a pressure can take longer to settle)\n'
            f'Finishes around {Finish} if started now' + (', plus the time to light the plasma'
                                                         if P['SparkFrequency'] is not None else ''))

        Gas2 = 'none' if P['Gas2'] is None else f"{P['Gas2']['gas']} (MFC {P['Gas2']['address']})"
        Lines = [f"Gas 1: {P['Gas1']['gas']} (MFC {P['Gas1']['address']}),  Gas 2: {Gas2}.  "
                 f"Frequencies: {ShortList(P['Frequencies'], 'MHz')}."]
        if P['SparkFrequency'] is not None:
            Lines.append(f"Once the first gas and pressure are set, RF goes on at {P['SparkFrequency']} MHz with "
                         f"{P['SparkPower']} W forward and it asks whether the plasma is on.")
        else:
            Text = 'Lighting the plasma: None. Light it before starting: the sweeps start once the first pressure is set.'
            Stat = (M.LastPAStat or {}) if M.Devices['PA'] is not None else {}
            if np.isfinite(Stat.get('Forward W', math.nan)):
                Text += f" The PA reads {Stat['Forward W']:.1f} W forward now."
                if Stat['Forward W'] < 1:
                    Text += ' Is RF on?'
            Lines.append(Text)
        if M.Devices['PA'] is None:
            Lines.append('No PA is connected yet: it runs Initialize PA first.')
        if P['Spectrometer']:
            EveryRead = P['SpectrumEvery'] == 'read'
            Spectra = N * NF * (R if EveryRead else 1)
            When = 'right after every STAT read' if EveryRead else 'after the reads at every frequency'
            Lines.append(f"Spectrometer: a spectrum {When} ({Spectra} spectra, about "
                         f"{Duration(Spectra * SpectrumEstimate(P))} of the time above), {P['SpectraToAverage']} averaged, "
                         + (f"integration time searched for {P['TargetCounts']:.0f} counts among "
                            f"{P['IntegrationTimeMin_us']}-{P['IntegrationTimeMax_us']} µs" if P['SearchIntegrationTime']
                            else f"integration time {P['IntegrationTime_us']} µs")
                         + '. The background is taken at the end, once RF is off.')
        if P['Langmuir']:
            Count = N * NF * R
            Lines.append(f"Langmuir probe: a measurement after every STAT read{' and its spectrum' if P['Spectrometer'] else ''} "
                         f"({Count}, at least "
                         f"{Duration(Count * LangmuirEstimate(P))} of the time above, more when scans are retaken), "
                         f"{P['LangmuirScansToAgree']} scans agreeing within {P['LangmuirTolerance'] * 100:g} % (at most "
                         f"{P['LangmuirMaxScans']} scans), from {P['LangmuirURL']}. Start checks that it answers.")
        if M.JobRunning:
            Lines.append('The pressure / valve set point running in the main window is cancelled.')
        Lines.append('At the end, on Stop, a trip or an error: RF off'
                     + (', gas off and the valve opened (in steps).' if P['EndSafe'] else '; gas and valve left as they are.'))
        if P['AppendTo'] is not None:
            Lines.append(f"Saves in {self.FolderText()} (ExperimentData.csv, sweep files, spectra, Langmuir curves), "
                         f"as Sweep {P['FirstSweep']}-{P['FirstSweep'] + N - 1}. When it has ended it asks whether to "
                         f"append its rows to {P['AppendTo']} (its {P['FirstSweep'] - 1} earlier sweeps are kept).")
        else:
            Lines.append(f'Saves in {self.FolderText()}')
        if self.Folder is not None and (self.Folder / 'ExperimentData.csv').exists():
            Lines.append(f'{self.Folder.name} already has an ExperimentData.csv: it will be replaced, and sweep '
                         f'files with the same names too (leave the folder empty for a new one).')
        self.Info.setText('\n'.join(Lines))

    def Next(self):
        Page = self.Pages.currentIndex()
        if Page == self.DiagnosticsPage and self.DiagnosticsProblems():
            return
        if Page == self.ParametersPage:
            self.CheckParameters()
            if self.Problems:
                return
        if Page == self.SpecificsPage:
            if self.DiagnosticsProblems():   # devices may have changed since the diagnostics step
                self.GoTo(self.DiagnosticsPage)
                return
            self.CheckParameters()   # devices may have changed since the parameters step
            if self.Problems:
                self.GoTo(self.ParametersPage)
                return
            self.ShowSaveTo()   # the file to append to may have changed since it was picked
            if self.SpecificProblems():
                return
            self.FillConfirm()
        self.GoTo(Page + 1)

    def GoTo(self, Page):
        self.Pages.setCurrentIndex(max(0, min(Page, self.Pages.count() - 1)))
        self.Heading.setText(self.PAGE_TITLES[self.Pages.currentIndex()])
        if self.DIAGNOSTICS_STEP and self.Pages.currentIndex() == self.SpecificsPage:
            self.FitHeight(Grow=True)   # the diagnostics ticked may have made it taller
        self.UpdateButtons()

    def Start(self):
        if self.Plan is None:
            return
        if self.Plan['AppendTo'] is not None:   # a run since page 3 was filled may have added sweeps to the file
            self.ShowSaveTo()
            if self.AppendProblem:
                self.Status.setText(f'Not started: {self.AppendProblem}')
                return
            self.FillConfirm()
        # This window's experiment is the one running: 'starting' until the hardware thread says how it went
        self.Main.ExperimentState, self.Main.ExperimentKind = 'starting', self.KIND
        N = len(ExperimentConditions(self.Plan)) * len(self.Plan['Frequencies']) * self.Plan['ReadsPerStep']
        self.Progress.setRange(0, N)
        self.Progress.setValue(0)
        self.LastRead.setText('')
        self.LastSpectrum.setText('')
        self.LastLangmuir.setText('')
        self.Status.setText('Starting...')
        self.Main.Send('StartExperiment', self.Plan)
        self.Main.UpdateButtons()   # every window: gas, pressure, PA and the sweep's Start lock at once

    def Stop(self):
        self.Main.Hw.SweepStop.set()   # stops a sweep step between two reads, without waiting for the queue
        self.Main.Send('SweepStop')

    # ---------- progress ----------
    def ShowState(self, State, Text):
        self.Status.setText(Text)
        if State == 'done' and self.Pages.currentIndex() != self.ConfirmPage:
            self.GoTo(self.ConfirmPage)   # 'not started' shows where the progress goes
        self.UpdateButtons()

    def ShowAt(self, Index):
        if Index < self.Table.rowCount():
            self.Table.selectRow(Index)
            self.Table.scrollToItem(self.Table.item(Index, 0))

    def ShowRead(self, Row, Done, Total):
        def Text(Value, Format):
            return '--' if not np.isfinite(Value) else format(Value, Format)
        self.Progress.setRange(0, Total)
        self.Progress.setValue(Done)
        self.LastRead.setText(f"Last read: sweep {Row['Sweep']}, {Row['Frequency_MHz']} MHz, read {Row['Read']}: "
                              f"forward {Text(Row['ForwardPower_W'], '.1f')} W, "
                              f"reflected {Text(Row['ReversePower_W'], '.1f')} W, "
                              f"gamma {Text(Row['Gamma'], '.3f')}, THERM3 {Text(Row['THERM3_C'], '.0f')} °C, "
                              f"chamber {Text(Row['Pressure_Butterfly_mTorr'], '.1f')} mTorr")

    def ShowSpectrum(self, Freq, Read, Time, MaxCounts, Saturated):
        """The last spectrum the experiment took (ExperimentJob.TakeSpectrum). Read is None when it takes one
        per frequency."""
        Where = f'{Freq} MHz' + ('' if Read is None else f', read {Read}')
        self.LastSpectrum.setText(f'Last spectrum: {Where}, highest peak {MaxCounts:.0f} counts at {Time} µs'
                                  + ('   SATURATED: lower "Highest peak aimed at" or the integration time' if Saturated else ''))
        self.LastSpectrum.setStyleSheet(f'color: {RED};' if Saturated else '')

    def ShowLangmuirResult(self, Text, Problem):
        """The Langmuir probe scanning, or its last measurement (ExperimentJob.MeasureLangmuir); red when the scans
        didn't agree or failed."""
        self.LastLangmuir.setText(Text)
        self.LastLangmuir.setStyleSheet(f'color: {RED};' if Problem else '')

    def UpdateButtons(self):
        if not hasattr(self, 'StartButton'):   # still being built
            return
        M = self.Main
        self.RefreshGases()
        Running = self.Running()   # this window's experiment (one runs at a time)
        Free = not Running and not M.Closing
        Page = self.Pages.currentIndex()
        self.BackButton.setVisible(Page > 0)
        self.BackButton.setEnabled(Free)
        self.NextButton.setVisible(Page < self.ConfirmPage)
        self.ShowDiagnostics()
        self.ShowSpectrometer()
        self.ShowLangmuirSettings()
        self.NextButton.setEnabled(Free and not (Page == self.DiagnosticsPage and self.DiagnosticsProblems())
                                   and not (Page == self.ParametersPage and self.Problems)
                                   and not (Page == self.SpecificsPage and self.SpecificProblems()))
        self.StartButton.setVisible(Page == self.ConfirmPage)
        Other = M.ExperimentState is not None and not Running   # the other experiment is running
        self.StartButton.setEnabled(Free and not Other and self.Plan is not None and not self.Problems
                                    and M.SweepState is None and not M.PAScanning)
        self.StartButton.setToolTip('Another experiment is running: one runs at a time' if Other else '')
        self.PlasmaButton.setVisible(Running and M.ExperimentState == 'waiting')
        self.StopButton.setVisible(Running)
        self.StopButton.setEnabled(not M.Closing)
        for Index in range(self.ConfirmPage):   # nothing changes under a running experiment
            self.Pages.widget(Index).setEnabled(Free)
        for Key in ('SparkFrequency', 'SparkPower'):
            self.Spins[Key].setEnabled(not self.NoSpark.isChecked())
        if self.Spins['SparkPower'].maximum() != M.Devices['PAMaxPower']:   # 500 W only for the 500 W model
            self.Spins['SparkPower'].setMaximum(M.Devices['PAMaxPower'])
        self.DefaultFolderButton.setEnabled(self.Folder is not None)


class DiagnosticsWindow(ExperimentWindow):
    """
    Added diagnostics, RunExperiment.py in the GUI. A first step ticks the diagnostics to take, from a list of
    them with their lights from the main window's device list (only connected ones can be ticked), then the same
    three steps as the frequency sweep experiment, the specifics showing only the settings of those ticked. At
    every condition (flow, pressure, gas mix, power) it goes through a list of frequencies and makes NData
    measurements at each, every one a STAT read and then the diagnostics ticked (DiagnosticsJob). Its files have
    the same columns as the frequency sweep experiment's, so the same scripts read them: Sweep is the condition,
    Read the measurement.
    To add a diagnostic: a line in DIAGNOSTICS (and in DEVICES, so Rescan devices looks for it), its settings
    group on the specifics page (BuildSpecifics, with a hidden Use tick box) in DIAGNOSTIC_GROUPS, its tick in
    BuildDiagnostics' Use, and its measurement in ExperimentJob.MeasureAfterRead.
    """
    KIND = 'diagnostics'
    TITLE = 'Added diagnostics'
    FOLDER_PREFIX = DiagnosticsJob.FOLDER_PREFIX
    RUN_ORDER = ('Run order, as in RunExperiment.py: for each flow, each pressure (lowest first), each gas mix, each '
                 'power and each frequency (in the order typed), the measurements.')
    SPECIFIC_TITLE = 'Measurements at every frequency (as RunExperiment.py)'
    SOURCES = {'ReadsPerStep': 'NData in RunExperiment.py', 'DwellTime': 'RFSettleTime in RunExperiment.py',
               'GasSettleTime': 'GasSettleTime in RunExperiment.py', 'SparkFrequency': 'SparkFrequency in RunExperiment.py',
               'SparkPower': 'SparkPower in RunExperiment.py'}
    SPECTRUM_EVERY = 'read'
    SPECTROMETER_TITLE = 'Spectrometer (Ocean Optics OES, as in RunExperiment.py)'
    SPECTRUM_BOX = 'A spectrum right after every STAT read'
    LANGMUIR = True
    DIAGNOSTICS_STEP = True
    # The diagnostics on step 1, in this order: (key in DEVICES and in Diagnostics in RunExperiment.py, name, what
    # one is called in a sentence, what it takes), and the group of its settings on the specifics page
    DIAGNOSTICS = [
        ('Spectrometer', 'Spectrometer (Ocean Optics)', 'a spectrum',
         'An OES spectrum after every STAT read, integration time searched as in RunExperiment.py (Spectra/, and the '
         'background at the end, once RF is off).'),
        ('Langmuir', 'Langmuir probe (Impedans)', 'a Langmuir measurement',
         'A Langmuir measurement after every STAT read (after the spectrum): scans until enough agree, using the scan '
         'settings selected in the Impedans software. The mean Vp, Vf, Ne and Te go in the row, the I-V curves in '
         'Langmuir/.'),
    ]
    DIAGNOSTIC_GROUPS = {'Spectrometer': lambda Window: Window.SpectrometerGroup,
                         'Langmuir': lambda Window: Window.LangmuirGroup}
    STILL_TO_ADD = 'hairpin probe, RGA, TDLAS'
    PAGE_TITLES = ['Step 1 of 4: Diagnostics', 'Step 2 of 4: Parameters', 'Step 3 of 4: Experiment specifics',
                   'Step 4 of 4: Confirm and run']
    PROGRESS_FORMAT = '%v / %m measurements'
    LIST_FIELDS = [*ExperimentWindow.LIST_FIELDS[:-1],   # frequencies: the list in RunExperiment.py, not a range
                   ('Frequencies', 'Frequencies', 'Frequencies (MHz)', 'MHz', 'Frequencies')]
    SPECIFIC_FIELDS = [('ReadsPerStep', 'Measurements at every frequency', 1, 50, 0, ''),
                       *ExperimentWindow.SPECIFIC_FIELDS[1:]]

    def LoadDefaults(self):
        """Starting values of every box: the User Inputs at the top of RunExperiment.py."""
        return DiagnosticsDefaults()

    def FilesText(self):
        Files = ['ExperimentData.csv (one row per measurement: every input, then the time, the STAT read, the chamber '
                 'readings' + (' and the Langmuir means and file' if self.UseLangmuir.isChecked() else '') + ')',
                 'Sweeps/Sweep_001_<flow>_<pressure>_<gas mix>_<power>.csv (one per condition, saved after every '
                 'measurement)']
        if self.UseSpectrometer.isChecked():
            Files.append('Spectra/ (one CSV per measurement, and the background)')
        if self.UseLangmuir.isChecked():
            Files.append('Langmuir/ (the I-V curves of every measurement)')
        return ', '.join(Files) + ' and Notes.txt'

    def CountText(self, N, NF, R):
        return (f'{N} sweeps (one per condition) x {NF} frequencies x {R} measurements = {N * NF * R} measurements, '
                f'each {self.EachText()}')


EXPERIMENT_WINDOWS = {'experiment': ExperimentWindow, 'diagnostics': DiagnosticsWindow}   # ExperimentKind -> its window


def Main():
    App = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv)
    App.setStyle('Fusion')
    Window = ChamberWindow()
    Window.show()
    RunDialog(App)
    return Window


if __name__ == '__main__':
    Main()
