# -*- coding: utf-8 -*-
"""
Pegasus chamber control GUI: devices, chamber pressure, gas flow and the RF
power amplifier.

What it does
    - Scans the COM ports and shows which devices are connected, with the
      matching picture from GUI_Design/PNGfiles in the top left corner.
    - Reads the butterfly gauge, valve position, triple gauge and every Alicat
      flow once a second, and plots pressure and flow for the last 10 minutes.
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

Run with F5 in Spyder.
"""

import pathlib
import sys

# Main directory = the folder above ControlCodes
MainFolder = pathlib.Path(__file__).resolve().parents[1]
if str(MainFolder) not in sys.path:
    sys.path.insert(0, str(MainFolder))

import ast
import math
import queue
import re
import threading
import time
from collections import deque

import numpy as np
import pandas as pd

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
        Ratio = np.clip(P / ConF.PredictPressure(Hw.Curves, self.Flow, Last), 0.5, 2) if Known else 1.0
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
            Ratio = float(np.clip(self.Pressure / ConF.PredictPressure(Hw.Curves, self.Flow, Hw.CommandedValve), 0.5, 2))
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


def SweepDefaults():
    """The settings at the top of RFFrequencySweep.py (StartFrequency = 2400, ...), so the sweep window
    starts with the same values as the script. Any it can't read come from SWEEP_FALLBACK."""
    Defaults = dict(SWEEP_FALLBACK)
    try:
        Tree = ast.parse(SWEEP_SCRIPT.read_text(encoding='utf-8'))
    except (OSError, SyntaxError, ValueError):
        return Defaults
    for Node in Tree.body:
        if (isinstance(Node, ast.Assign) and len(Node.targets) == 1 and isinstance(Node.targets[0], ast.Name)
                and Node.targets[0].id in Defaults):
            try:
                Value = ast.literal_eval(Node.value)
            except ValueError:
                continue
            Name = Node.targets[0].id
            if isinstance(Value, (int, float)) or (Value is None and Name in ('SparkFrequency', 'SparkPower')):
                Defaults[Name] = Value   # None for the spark: you light the plasma yourself
    return Defaults


def SweepFrequencies(S):
    """The frequencies the sweep steps through, as in RFFrequencySweep.py (StopFrequency included)."""
    return range(S['StartFrequency'], S['StopFrequency'] + 1, S['StepFrequency'])


def SweepEstimate(NumSteps, ReadsPerStep, DwellTime, SecondsPerRead=0.45, SecondsPerCommand=0.1):
    """Rough sweep time in s, not counting lighting the plasma: EstimateRunTime in RFFrequencySweep.py."""
    return 0.5 + NumSteps * (SecondsPerCommand + DwellTime + ReadsPerStep * SecondsPerRead)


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

    def __init__(self, Settings, OutputFile=None):
        """OutputFile: the CSV picked with Browse..., or None for the timestamped name in DataFrames."""
        self.S = dict(Settings)
        self.Frequencies = list(SweepFrequencies(self.S))
        self.Total = len(self.Frequencies) * self.S['ReadsPerStep']
        self.Estimate = SweepEstimate(len(self.Frequencies), self.S['ReadsPerStep'], self.S['DwellTime'])
        Folder = pathlib.Path(getattr(ConF, 'DataFolder', MainFolder / 'DataFrames'))
        self.OutputFile = (pathlib.Path(OutputFile) if OutputFile is not None else
                           Folder / time.strftime('output_RFSweep_%Y%m%d_%H%M%S.csv'))   # timestamped so runs never overwrite
        self.Data = []
        self.LightPlasma = self.S['SparkFrequency'] is not None and self.S['SparkPower'] is not None
        self.State = 'spark' if self.LightPlasma else 'power'   # spark -> waiting -> power -> step
        self.Step = 0            # index of the next frequency
        self.SweepStart = None   # perf_counter when the sweep power was set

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
            Hw.PACommand(f"pow for {S['SparkPower']}")
            Hw.Post('pa_sent', 'Forward', S['SparkPower'])
            Hw.PACommand(f"freq {S['SparkFrequency']}")
            Hw.Post('pa_sent', 'Frequency', S['SparkFrequency'])
            Hw.Captured(Hw.PA.rfOn)
            Hw.Tripped = False
            Hw.Post('rf', True)
            Hw.Log(f"Sweep: RF on at {S['SparkFrequency']} MHz, {S['SparkPower']} W forward")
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
        for Read in range(1, S['ReadsPerStep'] + 1):
            if Hw.SweepStop.is_set():
                raise SweepStopped()
            Stat = self.ReadStat(Hw)
            Forward = Stat.get('Forward W', np.nan)
            Reverse = Stat.get('Reverse W', np.nan)
            Gamma = np.sqrt(Reverse / Forward) if Forward > 0 else np.nan   # |Gamma| = sqrt(P_rev / P_fwd)
            Row = {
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
            self.Data.append(Row)
            # SaveData (after every read so nothing is lost if the run stops early)
            pd.DataFrame(self.Data).to_csv(self.OutputFile, index=False)
            Hw.Post('sweep_read', Row, Stat, len(self.Data), self.Total)
            if Stat.get('Reverse W', 0) > S['MaxReflectedPower']:
                raise SweepTripped(f"Reflected power {Stat['Reverse W']} W is above "
                                   f"{S['MaxReflectedPower']} W: sweep stopped")
        self.Step += 1
        return self.Step >= len(self.Frequencies)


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
        self.MFCs = []              # [{'address': 'A', 'gas': 'Ar'}, ...]
        self.Ports = {}             # device -> text for the device list
        self.CommandedValve = None  # last position this GUI sent (None = unknown)
        self.Latest = {}
        self.History = deque(maxlen=1000)   # (monotonic time, butterfly mTorr) for settling checks
        self.Job = None
        self.Curves = None
        self.CurveFile = None       # pathlib.Path of the CSV the curves came from
        self.Failing = set()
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
        self.Capturing = None       # list while prints are being collected instead of logged
        # RF frequency sweep: the SweepJob while one runs, and the flag the window sets for Stop sweep
        # (read between STAT reads, so a step stops without waiting for its turn in the command queue)
        self.Sweep = None
        self.SweepStop = threading.Event()

    # ---------- messages to the window ----------
    def Post(self, Kind, *Data):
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
        self.Capturing = []
        try:
            Result = Function(*Args)
        finally:
            Lines, self.Capturing = self.Capturing, None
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
                if any(D is not None for D in (self.Butterfly, self.AlicatSer, self.VGC, self.PAText)):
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
    def TryRead(self, Name, Read):
        """Value, or NaN if the read fails. Logs once when a device starts / stops failing."""
        try:
            Value = Read()
        except Exception as e:
            if Name not in self.Failing:
                self.Failing.add(Name)
                self.Log(f'{Name}: read failed ({e})')
            return math.nan
        if Name in self.Failing:
            self.Failing.discard(Name)
            self.Log(f'{Name}: reading again')
        return Value

    def ReadFlow(self, Address):
        Flow = ConF.ReadGasFlow(self.AlicatSer, Address)   # float, or the raw reply if it can't be parsed
        if not isinstance(Flow, (int, float)):
            raise ValueError(f'reply {Flow!r}')
        return float(Flow)

    def Poll(self):
        Start = time.monotonic()
        R = {'Time': time.time()}
        if self.Butterfly is not None:
            R['Pressure'] = self.TryRead('Butterfly pressure', lambda: ConF.ReadButterflyPressure_mTorr(self.Butterfly))
            R['Valve'] = self.TryRead('Valve position', lambda: ConF.ToNumber(ConF.ReadValvePosition(self.Butterfly)))
        if self.VGC is not None:
            R['Triple'] = self.TryRead('Triple gauge', lambda: ConF.ReadPressureVGC501(self.VGC))
        if self.AlicatSer is not None:
            R['Flows'] = {M['address']: self.TryRead(f'MFC {M["address"]}', lambda A=M['address']: self.ReadFlow(A))
                          for M in self.MFCs}
        # While the sweep steps it reads STAT itself (and posts those readings), so no STAT read here then
        if self.PAText is not None and Start >= self.NextPARead and (self.Sweep is None or self.Sweep.State == 'waiting'):
            self.NextPARead = Start + PA_POLL_PERIOD - 0.1   # 0.1 s slack so it keeps step with the poll
            R['PA'] = self.ReadPA()
        self.Latest = R
        self.History.append((time.monotonic(), R.get('Pressure', math.nan)))
        self.Post('reading', R)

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
        self.CommandedValve = None
        self.PostDevices()
        self.Post('scanning', False)

    def DoDisconnect(self):
        self.ClosePorts()
        if self.PAText is not None:
            self.ClosePA(RFOff=True)
            self.Log('RF turned off and the PA let go')
        self.PATried = False   # shows 'press Initialize PA', not 'not found'
        self.PostDevices()
        self.Log('Disconnected')

    def ClosePorts(self):
        if self.Job is not None:
            self.Job = None
            self.Post('job', False)
        for Ser in (self.Butterfly, self.AlicatSer, self.VGC):
            try:
                if Ser is not None:
                    Ser.close()
            except Exception:
                pass
        self.Butterfly = self.AlicatSer = self.VGC = None
        self.MFCs, self.Ports, self.Latest, self.Failing = [], {}, {}, set()

    def PostDevices(self):
        self.Post('devices', {
            'Butterfly': self.Ports.get('Butterfly') if self.Butterfly is not None else None,
            'Alicat': self.Ports.get('Alicat') if self.AlicatSer is not None else None,
            'MFCs': list(self.MFCs),
            'VGC': self.Ports.get('VGC') if self.VGC is not None else None,
            'PA': self.PAText,
            'PATried': self.PATried,
            'PAMaxPower': self.PAMaxPower,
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
                self.Failing.add('PA')
                self.Log(f'PA: no STAT reading ({e})')
            self.PALast = None
            return None
        if 'PA' in self.Failing:
            self.Failing.discard('PA')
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
        if self.Sweep is not None:   # waiting for the plasma: don't start sweeping with RF off
            self.EndSweep('Sweep stopped: RF tripped', Tripped=True)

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
            raise RuntimeError('the RF sweep is using the PA: stop the sweep first')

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
            self.EndSweep('Sweep stopped: RF off pressed')   # turns RF off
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
            self.EndSweep('Sweep stopped: PA let go')   # turns RF off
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
            self.Failing.discard('PA')

    # ---------- RF frequency sweep (SweepJob) ----------
    def DoStartSweep(self, Settings, OutputFile=None):
        try:
            if self.Sweep is not None:
                raise RuntimeError('a sweep is already running')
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
                 f"{S['Power']} W delivered, {Sweep.Total} reads, saving to {Sweep.OutputFile}")
        if Sweep.LightPlasma:
            self.Post('sweep', 'starting', f"Lighting the plasma: {S['SparkPower']} W forward at {S['SparkFrequency']} MHz...")
        else:
            self.Log('Sweep: lighting the plasma: None (you lit it), sweeping straight away')
            self.Post('sweep', 'running', 'Sweeping the plasma you lit...')
        self.TickSweep()   # lights the plasma (or sweeps) now, not at the next reading

    def DoSweepPlasmaOn(self):
        if self.Sweep is None or self.Sweep.State != 'waiting':
            return
        self.Sweep.State = 'power'
        self.Post('sweep', 'running', 'Sweeping...')
        self.TickSweep()

    def DoSweepStop(self):
        if self.Sweep is not None:
            self.EndSweep('Sweep stopped')

    def TickSweep(self):
        if self.Sweep is None:
            return
        try:
            if self.SweepStop.is_set():
                raise SweepStopped()
            if self.Sweep.Tick(self):
                self.EndSweep(None)
        except SweepStopped:
            self.EndSweep('Sweep stopped')
        except SweepTripped as e:
            self.EndSweep(str(e), Tripped=True)
        except Exception as e:
            self.EndSweep(f'Sweep stopped: {e}')

    def EndSweep(self, Why, Tripped=False):
        """RF off, as at the end of RFFrequencySweep.py, and say how it went. Why: None when every
        frequency was done, else why it stopped early."""
        Sweep, self.Sweep = self.Sweep, None
        if Sweep is None:
            return
        if self.PAText is not None:
            try:
                self.Captured(self.PA.rfOff)
                self.Tripped = Tripped
                self.Post('rf', 'tripped' if Tripped else False)
            except Exception as e:
                self.Log(f'Sweep: RF off failed: {e}')
        Parts = [Why or 'Sweep finished, RF off',
                 f'{len(Sweep.Data)} reads saved to {Sweep.OutputFile}' if Sweep.Data else 'No data saved']
        if Sweep.SweepStart is not None:   # compare with the estimate to tune SecondsPerRead
            Parts.append(f'Sweep took {time.perf_counter() - Sweep.SweepStart:.0f} s '
                         f'(estimate was {Sweep.Estimate:.0f} s)')
        Text = '. '.join(Parts)
        self.Log(Text)
        self.Post('sweep', 'done', Text)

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
        Flows = sorted(self.Curves)
        return f'{len(Flows)} flow{"s" if len(Flows) > 1 else ""}, {Flows[0]:g}-{Flows[-1]:g} sccm'

    def DoLoadCurves(self, File):
        if self.Job is not None:
            raise RuntimeError('stop the set point first, then load new curves')
        self.LoadCurves(File)

    # ---------- set points ----------
    def DoSetFlow(self, Address, Flow):
        ConF.SetGasFlow(self.AlicatSer, Address, Flow)
        self.Log(f'MFC {Address} set to {Flow:g} sccm')

    def DoGasOff(self):
        for M in self.MFCs:
            ConF.SetGasFlow(self.AlicatSer, M['address'], 0)
        self.Log('All gas off')

    def DoSetValve(self, Target):
        self.StartJob(ValveJob(Target))

    def DoSetPressure(self, Target, Address):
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
        if self.Sweep is not None:   # a sweep always ends with RF off, even with 'Leave as is'
            self.EndSweep('Sweep stopped: window closed')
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
        self.Devices = {'Butterfly': None, 'Alicat': None, 'MFCs': [], 'VGC': None,
                        'PA': None, 'PATried': False, 'PAMaxPower': PA_MAX_POWER}
        self.CurvesLoaded = self.JobRunning = self.Scanning = self.Closing = self.HardwareDone = False
        self.PAScanning = False
        self.SweepState = None     # None, or 'starting' / 'waiting' / 'running' while an RF sweep runs
        self.SweepWindow = None    # made the first time 'RF frequency sweep...' is pressed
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
        Group = QtWidgets.QGroupBox('Devices')
        Grid = QtWidgets.QGridLayout(Group)
        self.DeviceRows = {}
        for Row, (Key, Name) in enumerate([('Butterfly', 'Butterfly valve (Nor-Cal APC)'),
                                           ('Alicat', 'Alicat mass flow controllers'),
                                           ('VGC', 'Triple gauge (INFICON VGC501)'),
                                           ('PA', 'RF power amplifier')]):
            Dot = QtWidgets.QLabel()
            Dot.setFixedSize(12, 12)
            Detail = QtWidgets.QLabel(objectName='Caption')
            Detail.setWordWrap(True)
            Grid.addWidget(Dot, 2 * Row, 0)
            Grid.addWidget(QtWidgets.QLabel(Name), 2 * Row, 1)
            Grid.addWidget(Detail, 2 * Row + 1, 1)
            self.DeviceRows[Key] = (Dot, Detail)
        Buttons = QtWidgets.QHBoxLayout()
        self.RescanButton = QtWidgets.QPushButton('Rescan devices', clicked=lambda: self.Send('Connect'))
        self.DisconnectButton = QtWidgets.QPushButton('Disconnect', clicked=lambda: self.Send('Disconnect'))
        Buttons.addWidget(self.RescanButton)
        Buttons.addWidget(self.DisconnectButton)
        Buttons.addStretch()
        Grid.addLayout(Buttons, 8, 0, 1, 2)
        Grid.setColumnStretch(1, 1)
        return Group

    def BuildReadings(self):
        Group = QtWidgets.QGroupBox('Live readings')
        Grid = QtWidgets.QGridLayout(Group)
        self.PressureValue = QtWidgets.QLabel('--', objectName='Big')
        self.TripleValue = QtWidgets.QLabel('--', objectName='Medium')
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
        Row = QtWidgets.QHBoxLayout(Group)
        self.SweepButton = QtWidgets.QPushButton('RF frequency sweep...', objectName='Primary', clicked=self.OpenSweep)
        self.SweepButton.setToolTip('Opens the RF frequency sweep window (RFFrequencySweep.py)')
        Row.addWidget(self.SweepButton)
        Row.addSpacing(10)
        Row.addWidget(QtWidgets.QLabel('Steps the PA frequency and saves forward and reflected power, Gamma and THERM3 '
                                       'at every step (the same sweep as RFFrequencySweep.py).', objectName='Caption'), 1)
        return Group

    def OpenSweep(self):
        if self.SweepWindow is None:
            self.SweepWindow = SweepWindow(self)
        self.SweepWindow.show()
        self.SweepWindow.raise_()
        self.SweepWindow.activateWindow()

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
        if self.SweepState is not None:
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
                            Detail.setText('Scanning COM ports...')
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
        D = self.Devices
        Rows = {
            'Butterfly': (D['Butterfly'], 'Not found'),
            'Alicat': (None if D['Alicat'] is None else
                       f'{D["Alicat"]}   ' + ', '.join(f'{M["address"]}: {M["gas"]}' for M in D['MFCs']), 'Not found'),
            'VGC': (D['VGC'], 'Not found'),
            'PA': (D['PA'], 'Not found: check the USB cable and 24 V supply' if D['PATried']
                   else 'Not initialized: press Initialize PA'),
        }
        for Key, (Text, Missing) in Rows.items():
            Dot, Detail = self.DeviceRows[Key]
            Color = GREEN if Text else (GREY if Key == 'PA' and not D['PATried'] else RED)
            Dot.setStyleSheet(f'background: {Color}; border-radius: 6px;')
            Detail.setText(Text or Missing)
        self.ShowPicture((D['Butterfly'] is not None, D['Alicat'] is not None, D['PA'] is not None))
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
        self.TripleValue.setText(Text(R.get('Triple'), '.3g'))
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
        Butterfly = Idle and D['Butterfly'] is not None
        Alicat = Idle and D['Alicat'] is not None
        PA = Idle and not self.PAScanning and D['PA'] is not None and self.SweepState is None   # the sweep has the PA
        self.RescanButton.setEnabled(Idle and not self.PAScanning)
        self.DisconnectButton.setEnabled(Idle and not self.PAScanning and
                                         (Butterfly or Alicat or D['VGC'] is not None or D['PA'] is not None))
        self.InitPAButton.setEnabled(Idle and not self.PAScanning and self.SweepState is None)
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
        self.GasOffButton.setEnabled(Alicat)
        Found = {M['address'] for M in D['MFCs']}
        for Address, Row in self.MFCRows.items():   # a Gas row the scan didn't find is greyed out
            for Widget in Row['Widgets']:
                Widget.setEnabled(Alicat and Address in Found)
        self.CurveButton.setEnabled(Idle and not self.JobRunning)
        if self.SweepWindow is not None:
            self.SweepWindow.UpdateButtons()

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
        return pathlib.Path(getattr(ConF, 'DataFolder', MainFolder / 'DataFrames'))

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
        self.UpdateButtons()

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
        self.StartButton.setEnabled(Idle and self.Valid and not M.Closing and not M.PAScanning)   # connects if needed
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


def Main():
    App = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv)
    App.setStyle('Fusion')
    Window = ChamberWindow()
    Window.show()
    RunDialog(App)
    return Window


if __name__ == '__main__':
    Main()
