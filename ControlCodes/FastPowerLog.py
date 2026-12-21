# -*- coding: utf-8 -*-
"""
FastPowerLog.py: log the PA's forward and reflected power as fast as it answers during a Langmuir scan,
then work out the probe voltage at every reading.

The question: does the microwave coupling change as the probe sweeps its voltage?

What one recording does
    1. Starts reading the PA's power.
    2. Raises the power by BlipPower W for BlipSeconds s: the "blip". It shows in the power log and, through
       the photodiode, on the oscilloscope, so both have one moment in common.
    3. LeadSeconds s later asks the Impedans software for a scan. Time_ms = 0 is this moment.
    4. Stops when the scan has finished, and saves.
    5. Asks for the time from the blip to the start of the main sweeps, read off the oscilloscope (halfway up the
       rise of the light -> sync out), and adds the probe voltage to every reading. Press Enter to use SweepDelay_ms
       instead, or to skip it and do it later in the console:
           AddVoltage(r'...\\Run1_Power.csv', [812.4])      (the number is only an example)
It prints the time from the request to the sweep for each run. If that is always the same to about 0.2 ms, put it
in SweepDelay_ms and the oscilloscope isn't needed any more. If it changes from run to run, keep reading it.

The probe voltage
    The voltages are the ones in the scan itself (Run1_Langmuir.csv), one after another at the times set in the
    Impedans software. Each step also takes StepOverhead_us more than those settings say: the .ldf files give the
    start of every quick scan, and in all 92 files a sweep of N points takes 1.102 + (N - 1) x 0.202 ms, not
    0.200. Over a 72 V sweep that is 0.6 ms, about 3 steps. The sweeps averaged in one scan are taken to follow
    each other with no gap, as the quick scans do: check the time per sweep it prints against the oscilloscope.
    The gap between scans isn't known, so give the start of each scan (of every group of SweepsPerScan sweeps).

How fast
    'FRT' is the PA's shortest power command (forward, reflected, THERM3, whole W). Its 21 byte answer takes
    0.23 ms at 921600 baud, so that is the limit, and only if the next FRT is already waiting in the PA when it
    finishes one. The PA's own logger ('log int 1') gives a row every 1 ms. SpeedTest tries both, FRT with
    different numbers waiting, and the fastest one that loses no readings is used. How often the numbers in the
    PA really change is printed after each recording: it may be slower than the readings.

Before running it
    - the GUI must not be connected to the PA (only one program can use its port): set the gas and pressure, then
      close the GUI or don't press Initialize PA in it
    - the Impedans software open with File -> Server on
    - the oscilloscope: photodiode and sync out on two channels, one single shot that holds the blip and the main
      sweeps, 0.05 ms per point or finer
    - the first time: SpeedTestOnly = True. It needs no plasma and doesn't change the PA's settings
RF goes off at the end, on an error or on Ctrl+C.

@author: dptro
"""

import collections
import pathlib
import re
import sys
import threading
import time

# Main directory = the folder above ControlCodes. Putting it on the path lets this
# script import ControlFunctions and InitializePa no matter where it is run from.
MainFolder = pathlib.Path(__file__).resolve().parents[1]
if str(MainFolder) not in sys.path:
    sys.path.insert(0, str(MainFolder))

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

import ControlFunctions as ConF
import InitializePa as PA

#%% Settings
SpeedTestOnly = False     # True: only find out how fast the PA can be read. RF is not touched

# RF
SparkFrequency = 2414     # MHz: RF goes on here first to light the plasma. None: you have already lit it in this
SparkPower = 100          # W forward, to light the plasma                        console with InitializePa
Frequency = 2580          # MHz during the recordings
Power = 50                # W during the recordings
PowerMode = 'del'         # 'del': the PA holds the delivered power (forward - reflected), as in the experiments.
                          # 'for': it holds the forward power, so it doesn't push back when the coupling changes
                          # (about 82 W forward gave 50 W delivered)
MaxReflectedPower = 140   # W: RF goes off if the reflected power stays above this for MaxReflectedSeconds
MaxReflectedSeconds = 0.1

# The blip (see above). BlipPower = 0: no blip
BlipPower = 10            # W added to Power
BlipSeconds = 0.05        # s it lasts
LeadSeconds = 0.1         # s from the start of the blip to asking for the scan

# Langmuir scan
StartLangmuir = True      # False: don't ask for a scan, only log the power for RecordSeconds
LangmuirURL = ConF.LangmuirURL
RecordSeconds = 30        # s: longest recording. It ends 0.2 s after the scan has finished if that is sooner
SweepDelay_ms = None      # ms from the request to the start of the main sweeps, when you know it. None: not known

# The main sweeps: copy these from the Impedans software (1 average per step). The voltages come from the scan
FirstStepDelay_us = 1000  # us
NextStepDelay_us = 100    # us
Integration_us = 100      # us
SweepsPerScan = 10        # trace average: sweeps that follow each other in one scan
StepOverhead_us = 2       # us more per step than the settings say (see above). Not a setting in the software

# Ways to read the PA: ('FRT', how many FRT commands are kept waiting in the PA) or ('PA log',). Not several FRT in one
# command: the PA may then take those readings all at once and only send them one after another
Ways = [('FRT', 1), ('FRT', 2), ('FRT', 4), ('FRT', 8), ('FRT', 16), ('PA log',)]
SpeedTestSeconds = 0.5    # s on each of them

OutputFolder = MainFolder / 'DataFiles' / f'FastPowerLog_{time.strftime("%Y%m%d_%H%M%S")}'

#%% Reading the PA
# Each reader runs until Plan(Now, Forward, Reflected) returns None. Until then Plan returns a command to send
# to the PA now, or '' for nothing. Both return (table, info). Times are time.perf_counter() seconds.

# forward, reflected, THERM3 in an FRT answer: 3 characters each with one between them, as InitializePa.log reads them
FRTAnswer = re.compile(rb'([ \d]{2}\d)\W([ \d]{2}\d)\W([ \d]{2}\d)(?=\D)')
# columns of the PA's own log, from InitializePa.cycle
PALogColumns = ['PATimer', 'Forward_W', 'Reflected_W', 'DAC4', 'ForwardSetpoint_W', 'I_PA', 'V32']


def WhenRead(Sent, Arrived):
    """The moment the PA took each reading, from when it was asked for and when its answer arrived.
    Answers arrive a few at a time and Windows can be late, but the PA works through them at a steady rate. So a
    reading was taken at least one Gap before the next one (the Latest it can be), and at least one Gap after
    the one before it and not before it was asked for (the Earliest)."""
    n = np.arange(len(Sent))
    Over = min(200, len(n) - 1)
    Gap = 0.95 * np.median(Arrived[Over:] - Arrived[:-Over]) / Over   # a little short, so an error can't build up
    Latest = np.minimum.accumulate((Arrived - n * Gap)[::-1])[::-1] + n * Gap
    Earliest = np.maximum.accumulate(Sent - n * Gap) + n * Gap
    return np.minimum(Latest, Earliest + np.median(Latest - Earliest))


def ReadWithFRT(Pa, Waiting, Plan):
    """Ask FRT over and over, keeping up to Waiting of them in the PA so it never sits idle."""
    Line = b'FRT\r'
    Room = Waiting * len(Line)     # bytes that may wait in the PA
    InPA = collections.deque()     # what is waiting there: (bytes, when asked), when asked = None for other commands
    Rows, Raw, Commands, Sent, Lost = [], [], [], [], 0
    Buffer = b''
    Forward = Reflected = np.nan
    Ending = False                 # True: ask nothing more, only wait for the answers still on their way
    while not Ending or any(Asked for _, Asked in InPA):
        Now = time.perf_counter()
        Command = None if Ending else Plan(Now, Forward, Reflected)
        Ending = Command is None
        if Command:
            Commands.append(Command)
        Used = sum(Bytes for Bytes, _ in InPA)
        if Commands and (Used == 0 or Used + len(Commands[0]) + 1 <= Room):   # goes in line with the FRTs
            Command = Commands.pop(0)
            Pa.write(Command.encode() + b'\r')
            Sent.append((Now, Command))
            InPA.append((len(Command) + 1, None))
            Used += len(Command) + 1
        if not Commands and not Ending:
            Lines = (Room - Used) // len(Line)
            if Lines < 1 and not any(Asked for _, Asked in InPA):
                Lines = 1          # only a command is waiting: one FRT behind it shows when it is done
            if Lines > 0:
                Asked = time.perf_counter()
                Pa.write(Line * Lines)
                InPA.extend([(len(Line), Asked)] * Lines)

        New = Pa.read(1)           # waits for an answer, up to the port's timeout (0.1 s)
        if not New:                # nothing came: those answers are lost, start again
            Lost += sum(Asked is not None for _, Asked in InPA)
            InPA.clear()
            Buffer = b''
            continue
        New += Pa.read(Pa.in_waiting)
        Arrived = time.perf_counter()
        Raw.append(New)
        Buffer += New
        End = 0
        for Match in FRTAnswer.finditer(Buffer):
            Forward, Reflected, Therm3 = (int(Value) for Value in Match.groups())
            End = Match.end()
            while InPA and InPA[0][1] is None:
                InPA.popleft()
            Asked = InPA.popleft()[1] if InPA else (Rows[-1][0] if Rows else Arrived)
            Rows.append((Asked, Arrived, Forward, Reflected, Therm3))
        Buffer = Buffer[End:][-200:]
    PA.clear_read_buffer()

    Table = pd.DataFrame(Rows, columns=['Asked', 'Arrived', 'Forward_W', 'Reflected_W', 'THERM3_C'])
    if len(Table) > 1:
        Table.insert(0, 'Time', WhenRead(Table.pop('Asked').to_numpy(), Table.pop('Arrived').to_numpy()))
    else:
        Table = Table.rename(columns={'Arrived': 'Time'}).drop(columns='Asked')
    return Table, {'Raw': b''.join(Raw), 'Sent': Sent, 'Lost': Lost}


def ReadPALog(Pa, Plan):
    """The PA's own logger, a row every 1 ms, fetched every 0.05 s while it runs (as InitializePa.cycle does)."""
    Rows, Raw, Sent = [], [], []
    Buffer = b''
    LastFetch = 0
    Forward = Reflected = np.nan
    Started = time.perf_counter()
    Pa.write(b'log comma;log int 1 on\r')
    try:
        while True:
            Now = time.perf_counter()
            Command = Plan(Now, Forward, Reflected)
            if Command is None:
                break
            if Command:
                Pa.write(Command.encode() + b'\r')
                Sent.append((Now, Command))
            if Now - LastFetch > 0.05:
                Pa.write(b'log read\r')
                LastFetch = Now
            New = Pa.read(Pa.in_waiting or 1)
            Arrived = time.perf_counter()
            Raw.append(New)
            *Lines, Buffer = (Buffer + New).split(b'\n')
            for Line in Lines:
                try:
                    Values = [float(Value) for Value in Line.replace(b'->', b'').split(b',')]
                except ValueError:
                    continue       # the command repeated back, a heading or an empty line
                if len(Values) < 3 or (Rows and Values[0] <= Rows[-1][1]):
                    continue       # not a row, or a row that was already fetched
                Rows.append((Arrived, *Values))
                Forward, Reflected = Values[1], Values[2]
    finally:
        Pa.write(b'log off\r')
        PA.clear_read_buffer()

    Width = max((len(Row) for Row in Rows), default=4) - 1
    Names = PALogColumns
    if Width != len(Names):
        Names = Names[:3] + [f'Column{n}' for n in range(4, Width + 1)]
    Table = pd.DataFrame(Rows, columns=['Arrived', *Names])
    Arrived = Table.pop('Arrived').to_numpy(float)
    Time = Arrived
    if len(Table) > 10 and np.ptp(Arrived) > 0:
        # the PA's timer gives the times. Its unit (ms?) comes from comparing it with this computer's clock. The
        # first row is put 1 ms after the logger was started, but never later than a row arrived
        Timer = Table['PATimer'].to_numpy(float)
        PerSecond = 10.0 ** round(np.log10(np.polyfit(Arrived - Arrived[0], Timer, 1)[0]))
        Time = Timer / PerSecond
        Time = Time + min(Started + 0.001 - Time[0], np.min(Arrived - Time))
    Table.insert(0, 'Time', Time)
    return Table, {'Raw': b''.join(Raw), 'Sent': Sent, 'Lost': 0}


def ReadPower(Pa, Way, Plan):
    """Read the PA in one of the Ways until Plan returns None."""
    return ReadPALog(Pa, Plan) if Way[0] == 'PA log' else ReadWithFRT(Pa, Way[1], Plan)


HighSince = None   # when the reflected power went above MaxReflectedPower

def ReflectedTooHigh(Now, Reflected):
    """True once the reflected power has been above MaxReflectedPower for MaxReflectedSeconds."""
    global HighSince
    if not Reflected > MaxReflectedPower:
        HighSince = None
        return False
    if HighSince is None:
        HighSince = Now
    return Now - HighSince > MaxReflectedSeconds


def SpeedTest(Pa):
    """Try every way in Ways. Returns the fastest one that loses no readings: where FRTs get lost, a power command
    could be too."""
    print(f'\nSpeed test, {SpeedTestSeconds:g} s each:')
    Best, BestSpacing = None, np.inf
    for Way in Ways:
        Stop = time.perf_counter() + SpeedTestSeconds
        Tripped = []

        def Plan(Now, Forward, Reflected):
            if ReflectedTooHigh(Now, Reflected):
                Tripped.append(Reflected)
            return None if Tripped or Now > Stop else ''

        Table, Info = ReadPower(Pa, Way, Plan)
        if Tripped:
            raise SystemExit(f'Reflected power {Tripped[0]:g} W is above {MaxReflectedPower} W: stopped.')
        Name = 'PA log, 1 ms' if Way[0] == 'PA log' else f'FRT, {Way[1]:2d} waiting'
        if len(Table) < 10:
            print(f'    {Name:16s} no readings' + (f' (it answered {Info["Raw"][:60]!r})' if Info['Raw'] else ''))
            continue
        Spacing = 1000 * np.ptp(Table['Time']) / (len(Table) - 1)
        Longest = 1000 * Table['Time'].diff().max()
        print(f'    {Name:16s} a reading every {Spacing:6.3f} ms, longest gap {Longest:5.1f} ms, {Info["Lost"]} lost')
        # more waiting wins a near tie: the PA then keeps going when this computer is late
        if Info['Lost'] == 0 and (Spacing < BestSpacing or Way[0] == 'FRT' and Spacing < 1.05 * BestSpacing):
            Best, BestSpacing = Way, Spacing
    if Best is None:
        raise SystemExit('No way of reading the PA worked: send the printout above.')
    print(f'Using {Best}: a reading every {BestSpacing:.3f} ms')
    return Best


#%% The probe voltage
def SweepTimes(Points):
    """For a sweep of this many voltages: ms until the first is done, ms for each one after it, ms per sweep."""
    First = (FirstStepDelay_us + Integration_us + StepOverhead_us) / 1000
    Step = (NextStepDelay_us + Integration_us + StepOverhead_us) / 1000
    return First, Step, First + (Points - 1) * Step


def ProbeVoltage(Time_ms, Starts_ms, Voltages):
    """Sweep number (1, 2, ...; 0 = no main sweep running) and probe voltage (nan then) at each Time_ms.
    Starts_ms: when each scan's group of SweepsPerScan sweeps starts, on the same clock.
    Voltages: the voltages of one sweep, in order."""
    Time_ms, Voltages = np.asarray(Time_ms, float), np.asarray(Voltages, float)
    First, Step, Period = SweepTimes(len(Voltages))
    Sweep = np.zeros(len(Time_ms), int)
    Voltage = np.full(len(Time_ms), np.nan)
    for Group, Start in enumerate(sorted(Starts_ms)):
        Since = Time_ms - Start
        In = (Since >= 0) & (Since < SweepsPerScan * Period)
        Number, Into = np.divmod(Since[In], Period)
        Point = np.where(Into < First, 0, 1 + np.floor((Into - First) / Step)).astype(int)
        Sweep[In] = Group * SweepsPerScan + Number + 1
        Voltage[In] = Voltages[np.minimum(Point, len(Voltages) - 1)]
    return Sweep, Voltage


def AddVoltage(PowerFile, Starts_ms, FromBlip=True):
    """Add the sweep number and probe voltage to a saved Run1_Power.csv and plot the power against them. The
    voltages are read from Run1_Langmuir.csv next to it.
    Starts_ms: list with the start of each scan's main sweeps, ms after the blip (FromBlip=True, as read off the
    oscilloscope) or after the request (False)."""
    PowerFile = pathlib.Path(PowerFile)
    Table = pd.read_csv(PowerFile)
    Voltages = pd.read_csv(str(PowerFile).replace('_Power.csv', '_Langmuir.csv'))['Voltage_V']
    Clock = 'FromBlip_ms' if FromBlip else 'Time_ms'
    if Clock not in Table:
        raise ValueError('no blip was found in this recording: give the starts after the request, with FromBlip=False')
    Table['Sweep'], Table['Voltage_V'] = ProbeVoltage(Table[Clock], Starts_ms, Voltages)
    Table.to_csv(PowerFile, index=False)
    Plot(Table, PowerFile.with_suffix('.png'))
    return Table


def Plot(Table, FigureFile):
    """The power against time and, when the voltage is known, against voltage (every sweep, and their mean)."""
    HasVoltage = 'Voltage_V' in Table and Table['Voltage_V'].notna().any()
    Figure, Axes = plt.subplots(1 + HasVoltage, 1, figsize=(9, 4 + 4 * HasVoltage), layout='constrained',
                                squeeze=False)
    Lines = [('Forward_W', 'Forward', 'tab:blue'), ('Reflected_W', 'Reflected', 'tab:orange')]
    Top = Axes[0, 0]
    for Column, Name, Colour in Lines:
        Top.plot(Table['Time_ms'], Table[Column], lw=0.8, color=Colour, label=Name)
    Top.axvline(0, color='grey', ls='--', lw=1, label='Scan asked for')
    Top.set(xlabel='Time after asking for the scan (ms)', ylabel='Power (W)')
    Top.legend()
    if HasVoltage:
        Bottom = Axes[1, 0]
        Swept = Table[Table['Sweep'] > 0]
        for Column, Name, Colour in Lines:
            for _, One in Swept.groupby('Sweep'):
                Bottom.plot(One['Voltage_V'], One[Column], lw=0.5, alpha=0.25, color=Colour)
            Mean = Swept.groupby('Voltage_V')[Column].mean()
            Bottom.plot(Mean.index, Mean, lw=2, color=Colour,
                        label=f'{Name}, mean of {Swept["Sweep"].nunique()} sweeps')
        Bottom.set(xlabel='Probe voltage (V)', ylabel='Power (W)')
        Bottom.legend()
    Figure.savefig(FigureFile, dpi=150)
    plt.show(block=False)          # goes on while the figure is open: the plasma may still be on
    plt.pause(0.1)


#%% One recording
def FindBlip(Table, SentAt):
    """(when the delivered power rose halfway up the blip, time between the readings on either side of that), or
    (None, None) if it can't be seen."""
    Time = Table['Time'].to_numpy()
    Delivered = (Table['Forward_W'] - Table['Reflected_W']).to_numpy(float)
    Before = Delivered[(Time > SentAt - 0.1) & (Time < SentAt)]
    During = np.flatnonzero((Time >= SentAt) & (Time < SentAt + BlipSeconds + 0.01))
    if len(Before) < 3 or len(During) < 3 or During[0] == 0:
        return None, None
    Low, High = np.median(Before), np.percentile(Delivered[During], 90)
    if High - Low < max(BlipPower / 4, 3 * np.std(Before)):
        return None, None
    Half = (Low + High) / 2
    i = During[np.argmax(Delivered[During] >= Half)]
    Gap = Time[i] - Time[i - 1]
    Rise = Delivered[i] - Delivered[i - 1]
    return Time[i - 1] + Gap * (np.clip((Half - Delivered[i - 1]) / Rise, 0, 1) if Rise > 0 else 1), Gap


def Record(Pa, Way, Name):
    """One recording, saved as Name_Power.csv etc. Returns its row for Runs.csv."""
    OldCurrent = None
    if StartLangmuir:              # the scan the server holds now, so ScanLangmuir can tell the new one from it
        Reply = ConF.requests.get(f'{LangmuirURL}/data', timeout=30).json()
        OldCurrent = ConF._LangmuirFirstCurrent(Reply)
    Scan = {}

    def RunScan():                 # in a thread of its own: the request is answered only when the scan is done
        Scan['Asked'] = time.perf_counter()
        try:
            Scan['Result'] = ConF.ScanLangmuir(LangmuirURL, SettleTime=0, OldCurrent=OldCurrent)
        except Exception as e:
            Scan['Error'] = e
        Scan['Finished'] = time.perf_counter()

    Scanner = threading.Thread(target=RunScan, daemon=True, name='Langmuir scan')
    Start = time.perf_counter()
    BlipAt = Start + 0.3           # some readings before anything happens
    AskAt = BlipAt + LeadSeconds
    Todo = [(BlipAt, f'pow {PowerMode} {Power + BlipPower}'),
            (BlipAt + BlipSeconds, f'pow {PowerMode} {Power}')] if BlipPower else []
    Ended = []

    def Plan(Now, Forward, Reflected):
        if ReflectedTooHigh(Now, Reflected):
            PA.paList[0].write(b'RFON0\r')     # at once, then the recording ends
            Ended.append(f'reflected power {Reflected:g} W is above {MaxReflectedPower} W: RF turned off')
        elif Now > Start + RecordSeconds:
            Ended.append(f'RecordSeconds ({RecordSeconds} s) is over')
        elif 'Finished' in Scan and Now > Scan['Finished'] + 0.2:
            Ended.append('the scan has finished')
        if Ended:
            return None
        if StartLangmuir and Now >= AskAt and Scanner.ident is None:
            Scanner.start()
        if Todo and Now >= Todo[0][0]:
            return Todo.pop(0)[1]
        return ''

    Table, Info = ReadPower(Pa, Way, Plan)
    if BlipPower and not Ended[0].startswith('reflected'):
        PA.sendCommand(f'pow {PowerMode} {Power}')   # again, in case the PA missed the end of the blip
    (OutputFolder / f'{Name}_PAReplies.txt').write_bytes(Info['Raw'])   # what the PA really sent, just in case
    if len(Table) < 10:
        raise RuntimeError(f'only {len(Table)} readings: see {Name}_PAReplies.txt')

    # Times from the request and from the blip
    Zero = Scan.get('Asked', AskAt)
    Blip, BlipGap = FindBlip(Table, Info['Sent'][0][0]) if Info['Sent'] else (None, None)
    Seconds = Table.pop('Time')
    Table.insert(0, 'Time_ms', 1000 * (Seconds - Zero))
    if Blip is not None:
        Table.insert(1, 'FromBlip_ms', 1000 * (Seconds - Blip))
    Table['Delivered_W'] = Table['Forward_W'] - Table['Reflected_W']
    Table['Gamma'] = np.sqrt(Table['Reflected_W'] / Table['Forward_W'].where(Table['Forward_W'] > 0))
    PowerFile = OutputFolder / f'{Name}_Power.csv'
    Table.round(4).to_csv(PowerFile, index=False)

    Spacing = np.ptp(Table['Time_ms']) / (len(Table) - 1)
    Changes = int((Table[['Forward_W', 'Reflected_W']].diff().iloc[1:] != 0).any(axis=1).sum())
    print(f'\n{Name}: {len(Table)} readings, one every {Spacing:.3f} ms, longest gap '
          f'{Table["Time_ms"].diff().max():.1f} ms, {Info["Lost"]} lost. Ended because {Ended[0]}')
    print(f'    the power changed between readings {Changes} times, on average every '
          f'{np.ptp(Table["Time_ms"]) / max(Changes, 1):.2f} ms')
    if 'Error' in Scan:
        print(f'    LANGMUIR SCAN FAILED: {Scan["Error"]}')
    if 'Result' in Scan:
        pd.DataFrame({'Voltage_V': Scan['Result'][1], 'Current_A': Scan['Result'][2]}).to_csv(
            OutputFolder / f'{Name}_Langmuir.csv', index=False)
        print(f'    the request was answered after {1000 * (Scan["Finished"] - Scan["Asked"]):.0f} ms')
        Points = len(Scan['Result'][1])
        Period = SweepTimes(Points)[2]
        print(f'    a main sweep has {Points} voltages and should take {Period:.2f} ms, so {SweepsPerScan} in a row '
              f'{SweepsPerScan * Period:.1f} ms: check the time between two sweeps on the oscilloscope')
    if BlipPower and Blip is None:
        print('    The blip can\'t be seen in the power: raise BlipPower or BlipSeconds')
    if Blip is not None:
        print(f'    the blip is at {1000 * (Blip - Zero):.2f} ms, between two readings {1000 * BlipGap:.2f} ms apart')

    # When did the main sweeps start?
    FromBlip = Blip is not None
    Starts = []
    if 'Result' in Scan:
        if FromBlip:
            Starts = AskStarts()
        if not Starts and SweepDelay_ms is not None:
            Starts, FromBlip = [SweepDelay_ms], False
            print(f'    using SweepDelay_ms = {SweepDelay_ms} ms after the request')
    AfterRequest = [Value + (1000 * (Blip - Zero) if FromBlip else 0) for Value in Starts]
    if Starts:
        AddVoltage(PowerFile, Starts, FromBlip)
        print('    from the request to the main sweeps: ' + ', '.join(f'{Value:.2f}' for Value in AfterRequest) + ' ms')
    else:
        Plot(Table, PowerFile.with_suffix('.png'))
    return {'Run': Name, 'Time': time.strftime('%Y-%m-%d %H:%M:%S'), 'Frequency_MHz': Frequency, 'Power_W': Power,
            'PowerMode': PowerMode, 'Way': str(Way), 'Readings': len(Table), 'Spacing_ms': round(Spacing, 4),
            'Lost': Info['Lost'], 'Blip_ms': None if Blip is None else round(1000 * (Blip - Zero), 3),
            'RequestToSweep_ms': ' '.join(f'{Value:.2f}' for Value in AfterRequest), 'Ended': Ended[0]}


def AskStarts():
    """The start of each scan's main sweeps as typed in, in ms."""
    while True:
        Answer = input('    ms from the blip (halfway up the rise of the light) to the start of the main sweeps\n'
                       '    (one number per scan, commas between. Enter = not now): ')
        try:
            return [float(Value) for Value in Answer.split(',') if Value.strip()]
        except ValueError:
            print('    Numbers only, like 812.4 or 812.4, 1420.1')


#%% Run it
def Main():
    if PowerMode not in ('del', 'for'):
        raise ValueError("PowerMode must be 'del' or 'for'")
    if BlipPower and BlipSeconds >= LeadSeconds:
        raise ValueError('BlipSeconds must be shorter than LeadSeconds, so the blip is over before the scan')
    if StartLangmuir and not SpeedTestOnly:
        ConF.ConnectToLangmuir(LangmuirURL)    # stops here if the Impedans server can't be reached

    # Use the PA if it is already connected in this console, e.g. you lit the plasma with InitializePa
    AlreadyConnected = bool(getattr(PA, 'paList', [])) and all(getattr(pa, 'is_open', False) for pa in PA.paList)
    if not AlreadyConnected:
        PA.InitilizePAs()
    if len(getattr(PA, 'paList', [])) != 1:
        raise SystemExit(f'{len(PA.paList)} PAs found, this needs 1: check the USB cable, the 24 V and that the GUI '
                         'is not using it.')
    Pa = PA.paList[0]

    if SpeedTestOnly:
        try:
            PA.clear_read_buffer()
            SpeedTest(Pa)
        finally:
            if not AlreadyConnected:
                PA.ClosePAs()
        return

    Runs = []
    try:
        if SparkFrequency is not None:         # light the plasma, as RFFrequencySweep does
            PA.sendCommand(f'pow for {SparkPower}')
            PA.sendCommand(f'freq {SparkFrequency}')
            PA.rfOn()
            PA.sendCommand('stat')
            if input(f'\nRF is on at {SparkFrequency} MHz. Is the plasma on? y = go on, anything else = RF off and '
                     'stop: ').strip().lower() not in ('y', 'yes'):
                raise SystemExit('Plasma not on: nothing recorded.')
        PA.sendCommand(f'pow {PowerMode} {Power}')
        PA.sendCommand(f'freq {Frequency}')
        time.sleep(0.5)
        PA.clear_read_buffer()
        Way = SpeedTest(Pa)
        OutputFolder.mkdir(parents=True, exist_ok=True)

        while True:
            Answer = input('\nSet the oscilloscope to Single, then Enter = record, q = RF off and stop: ')
            if Answer.strip().lower() == 'q':
                break
            Runs.append(Record(Pa, Way, f'Run{len(Runs) + 1}'))
            pd.DataFrame(Runs).to_csv(OutputFolder / 'Runs.csv', index=False)
            if Runs[-1]['Ended'].startswith('reflected'):
                break
    finally:
        # Runs at the end, on an error, or on Ctrl+C
        try:
            PA.rfOff()
        finally:
            if not AlreadyConnected:
                PA.ClosePAs()
            print(f'\nDone. {len(Runs)} recordings in {OutputFolder}' if Runs else '\nDone. No recordings saved.')


if __name__ == '__main__':
    Main()
