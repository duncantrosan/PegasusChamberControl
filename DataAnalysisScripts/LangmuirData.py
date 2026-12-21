# -*- coding: utf-8 -*-
"""
LangmuirData.py: the raw Langmuir sweeps that MasterDataFrame.csv points to, ready to use in a script.

    from LangmuirData import CallLangmuirData, CallSpecificData, CallRandomData

    Data = CallLangmuirData()               # every sweep in the master: Data[0], Data[1], ...
    One = CallSpecificData('Langmuir/Sweep_052_20sccm_50mTorr_0pctN2_50W_2580MHz_r1.csv')
    Test = CallRandomData()                 # any one of them, for testing; prints which file it is

    for i in Data:
        plt.plot(Data[i]['Voltage'], Data[i]['SecondDerivative'])

(A script in another folder needs sys.path.append(<this folder>) before the import.)

Each sweep (Data[i], One and Test) is a dict:
    'Voltage'            V
    'Current'            A
    'FirstDerivative'    A/V
    'SecondDerivative'   A/V^2
                         four arrays of the same length. Voltage and Current are the mean of the file's
                         scans, and the derivatives are of that mean curve
    'Scans'              [scan 1, scan 2, ...]: each scan as it is in the file, a dict with the same
                         four arrays
    'Agreed'             False if the scans never agreed (the file then has every scan that was tried,
                         so be careful with their mean); None if the file is not in the master
    'File'               where the file is on this computer
    'Row'                the file's row in the master, e.g. Data[i]['Row']['DeliveredPowerSetpoint_W'],
                         ['PressureSetpoint_mTorr'], ['Gas2_Percent'], ['Sweep'], ['Langmuir_Vp_V'];
                         empty if the file is not in the master

The derivatives: at each voltage, a parabola is fitted to the points within HALF_WINDOW either side, and its
slope and curvature there are the first and second derivative. That smooths them a little; the raw current is
never smoothed. It is the method of MakeUpdateFigures.py (14 Dec 2026).

@author: dptro
"""

#%% Imports
import pathlib
import random

import numpy as np
import pandas as pd

#%% Settings
MainFolder = pathlib.Path(__file__).resolve().parents[1]      # the folder above DataAnalysisScripts
MASTER = MainFolder / 'MasterDataFrame.csv'
HALF_WINDOW = 4     # points either side in the derivative fits (0.25 V apart): more is smoother but blurs the knee


#%% The functions to call
def CallLangmuirData(Master=MASTER):
    """Every Langmuir sweep the master points to, as {0: sweep, 1: sweep, ...} in the master's order.
    Files that are not on this computer, or can't be read, are left out and listed."""
    Data, Problems = {}, []
    for Saved, Row in MasterRows(Master):
        File = FindFile(Saved, Master)
        if File is None:
            Problems.append(f'{Saved}: not on this computer')
            continue
        try:
            Data[len(Data)] = LoadSweep(File, Row)
        except (ValueError, OSError) as e:
            Problems.append(f'{Saved}: {e}')
    print(f'{len(Data)} Langmuir sweeps loaded' + (f', {len(Problems)} left out:' if Problems else ''))
    for Problem in Problems:
        print('   ', Problem)
    return Data


def CallSpecificData(FilePath, Master=MASTER):
    """The sweep in one file. FilePath: a full path, a path from the main folder as in the master
    ('Langmuir/Sweep_...csv'), or just the name of a file the master points to."""
    Rows = MasterRows(Master) if pathlib.Path(Master).is_file() else []
    Wanted = pathlib.Path(FilePath)
    File = FindFile(FilePath, Master)
    if File is None and len(Wanted.parts) == 1:     # just a name: look it up in the master
        Found = {Here for Saved, _ in Rows if pathlib.Path(Saved).name.lower() == Wanted.name.lower()
                 and (Here := FindFile(Saved, Master))}
        if len(Found) > 1:
            raise ValueError(f'More than one file is called {FilePath}, give its folder too:\n'
                             + '\n'.join(str(Here) for Here in sorted(Found)))
        File = next(iter(Found), None)
    if File is None:
        raise FileNotFoundError(f'{FilePath} is not on this computer (looked from {MainFolder})')
    Row = next((Row for Saved, Row in Rows if FindFile(Saved, Master) == File), {})
    return LoadSweep(File, Row)


def CallRandomData(Master=MASTER):
    """One sweep picked at random from the master. It prints the file, so CallSpecificData can get the same
    one again."""
    Here = [(File, Row) for Saved, Row in MasterRows(Master) if (File := FindFile(Saved, Master))]
    if not Here:
        raise FileNotFoundError(f'None of the Langmuir files in {Master} are on this computer')
    File, Row = random.choice(Here)
    print(f'Random sweep: {File}')
    return LoadSweep(File, Row)


#%% Reading the files
def MasterRows(Master=MASTER):
    """[(Langmuir_File as saved, the row as a dict)] for the rows of the master that have a Langmuir file."""
    Table = pd.read_csv(Master, low_memory=False)
    if 'Langmuir_File' not in Table:
        return []
    Table = Table[Table['Langmuir_File'].notna()]
    return [(str(Row['Langmuir_File']).strip(), Row) for Row in Table.to_dict('records')]


def FindFile(Saved, Master=MASTER):
    """Where a file named in the master is on this computer, or None. Paths are from the main folder."""
    Path = pathlib.Path(str(Saved).strip())
    Tries = (MainFolder / Path, pathlib.Path(Master).parent / Path, Path)
    return next((Try.resolve() for Try in Tries if Try.is_file()), None)


def LoadSweep(File, Row=None):
    """One raw file as the dict described at the top."""
    Scans = [WithDerivatives(V, I) for V, I in ReadScans(File)]
    Row = Row or {}
    return {**WithDerivatives(*MeanCurve(Scans)), 'Scans': Scans,
            'Agreed': bool(Row['Langmuir_Agreed']) if pd.notna(Row.get('Langmuir_Agreed')) else None,
            'File': pathlib.Path(File), 'Row': Row}


def ReadScans(File):
    """[(voltage, current)] of each scan in a file, as saved by LangmuirSummary in ControlFunctions.py: a
    voltage column for each scan (Voltage_Scan1_V, Current_Scan1, ...) or one for all (Voltage_V)."""
    if pathlib.Path(File).suffix.lower() != '.csv':
        raise ValueError('not a CSV file (only the CSV sweeps the experiments save can be read)')
    Table = pd.read_csv(File)
    Scans = []
    for Column in Table.columns:
        if Column.startswith('Current_Scan'):
            Number = Column.removeprefix('Current_Scan')
            Volts = next((Name for Name in (f'Voltage_Scan{Number}_V', 'Voltage_V') if Name in Table), None)
            if Volts is None:
                raise ValueError(f'no voltage column for {Column}')
            Good = Table[[Volts, Column]].dropna().sort_values(Volts)
            if len(Good):
                Scans.append((Good[Volts].to_numpy(float), Good[Column].to_numpy(float)))
    if not Scans:
        raise ValueError('no Langmuir scans in it')
    return Scans


def MeanCurve(Scans):
    """Mean voltage and current of the scans. Their voltages differ by a few mV, so they are averaged point
    by point; scans with really different voltages are first put on the first scan's, where all overlap."""
    Volts = [Scan['Voltage'] for Scan in Scans]
    First = Volts[0]
    Step = np.median(np.diff(First)) if len(First) > 1 else 0
    if all(len(V) == len(First) and np.abs(V - First).max() <= Step / 2 for V in Volts):
        return np.mean(Volts, axis=0), np.mean([Scan['Current'] for Scan in Scans], axis=0)
    V = First[(First >= max(v[0] for v in Volts)) & (First <= min(v[-1] for v in Volts))]
    return V, np.mean([np.interp(V, Scan['Voltage'], Scan['Current']) for Scan in Scans], axis=0)


#%% Derivatives
def WithDerivatives(V, I):
    First, Second = Derivatives(V, I)
    return {'Voltage': V, 'Current': I, 'FirstDerivative': First, 'SecondDerivative': Second}


def Derivatives(V, I, Half=HALF_WINDOW):
    """dI/dV and d2I/dV2 at each voltage, from a parabola fitted to the points within Half either side (fewer
    at the ends of the sweep, so the last few values there are less certain)."""
    N = len(V)
    if N < 3:
        return np.full(N, np.nan), np.full(N, np.nan)
    Near = np.arange(N)[:, None] + np.arange(-Half, Half + 1)       # each point's window, as point numbers
    Inside = (Near >= 0) & (Near < N)
    Near = Near.clip(0, N - 1)
    x = (V[Near] - V[:, None]) * Inside
    Scale = np.abs(x).max()                                         # x within -1 to 1, for an accurate fit
    Terms = np.stack([np.ones_like(x), x / Scale, (x / Scale) ** 2], axis=-1) * Inside[..., None]
    Square = np.einsum('nki,nkj->nij', Terms, Terms)                # least squares, every point at once
    Right = np.einsum('nki,nk->ni', Terms, I[Near])
    Fit = np.linalg.solve(Square, Right[..., None])[..., 0]
    return Fit[:, 1] / Scale, 2 * Fit[:, 2] / Scale ** 2


#%% Try it: F5 in Spyder loads everything and plots one random sweep
if __name__ == '__main__':
    import matplotlib.pyplot as plt

    Data = CallLangmuirData()
    Test = CallRandomData()
    Fig, Axes = plt.subplots(3, 1, sharex=True, figsize=(7, 8), constrained_layout=True)
    for Ax, (Key, Unit) in zip(Axes, {'Current': 'A', 'FirstDerivative': 'A/V', 'SecondDerivative': 'A/V²'}.items()):
        for Scan in Test['Scans']:
            Ax.plot(Scan['Voltage'], Scan[Key], color='0.75', lw=1)
        Ax.plot(Test['Voltage'], Test[Key])
        Ax.set_ylabel(f'{Key} ({Unit})')
        Ax.grid(alpha=0.3)
    Axes[0].set_title(f"{Test['File'].name}\n(blue: mean, grey: each scan)", fontsize=10)
    Axes[-1].set_xlabel('Probe voltage (V)')
    plt.show()
