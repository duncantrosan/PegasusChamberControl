# -*- coding: utf-8 -*-
"""
DRAFT: set the chamber pressure with the butterfly valve, using the measured
Argon pressure-flow curves (InputData/output_ArgonFull.csv) as a lookup table.

SetButterflyPressureFromData does:
    1. Read the Alicat mass flow.
    2. Search the pressure-flow curves (bisection) for the valve position that
       gives the target pressure at that flow.
    3. Move the butterfly valve there. If the chamber is above 200 mTorr and the
       move would drop the pressure by more than 50 mTorr, the valve opens in
       intermediate steps, waiting for the pressure to settle after each one, so
       the turbo never gets a big slug of gas at once.
    4. Wait for the pressure to settle and check it against the target. If it is
       off, scale the curve by measured/predicted and correct (up to 3 times).

Safety checks
    - HARD STOP: a valve position below 0.5 % is never sent (raises instead).
    - Turbo protection above 200 mTorr (step 3).
    - Refuses targets outside the measured curves instead of extrapolating.
    - Refuses to run if the gas is off, or if the MFC or the gauge can't be read.

To use: copy everything between the COPY FROM HERE and COPY TO HERE lines into
ControlFunctions.py (ButterflyValve section). It calls ReadGasFlow,
ReadPressureButterfly and SetValvePosition, which already live there, and
ControlFunctions already imports pathlib, re, time, numpy and pandas.
"""

import pathlib
import re
import time

import numpy as np
import pandas as pd

# Only needed while this is a separate file. Delete when pasting into ControlFunctions.py
try:
    from ControlFunctions import ReadGasFlow, ReadPressureButterfly, SetValvePosition
except ImportError as e:
    # PC without the hardware libraries (pyserial, seabreeze, ...): the curve
    # functions (LoadPressureFlowCurves, FindValvePosition, ...) still work
    print(f'ControlFunctions not loaded ({e}): curve functions only, no hardware control')


# ======================= COPY FROM HERE =======================
#%% Butterfly pressure control from measured pressure-flow curves

# ==========================================
# Settings
# ==========================================
ARGON_CURVE_FILE = pathlib.Path(__file__).resolve().parent / 'InputData' / 'output_ArgonFull.csv'
BUTTERFLY_TO_MTORR = 100         # mTorr = 100 * number in the R5 reply (same as the curve scripts)
MIN_VALVE_POSITION = 0.5         # % open. HARD STOP: nothing smaller is ever sent to the valve
MAX_CURVE_VALVE_POSITION = 10    # % open. Above this the curves are too steep and the gauge reads ~0
MIN_RELIABLE_PRESSURE_MTORR = 5  # butterfly gauge reads about -4 mTorr at base: ignore points below this
TURBO_SAFE_PRESSURE_MTORR = 200  # above this, opening the valve is done in steps
MAX_DROP_PER_STEP_MTORR = 50     # largest pressure drop allowed in one step while above TURBO_SAFE
MIN_GAS_FLOW = 0.5               # an MFC reading below this means the gas is off


def ToNumber(Response):
    """Pull the first number out of a controller reply, e.g. 'P+1.23E-01' -> 0.123"""
    Match = re.search(r'[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?', str(Response))
    return float(Match.group()) if Match else np.nan


def ReadButterflyPressure_mTorr(ButterflySer, NReads=1):
    """Read the butterfly controller's gauge in mTorr (average of NReads). Raises if no read works."""
    Readings = []
    for n in range(NReads):
        try:
            Readings.append(BUTTERFLY_TO_MTORR * ToNumber(ReadPressureButterfly(ButterflySer)))
        except Exception as e:
            print(f'Butterfly pressure read failed: {e}')
    Readings = [P for P in Readings if np.isfinite(P)]
    if not Readings:
        raise ConnectionError('Could not read the pressure from the butterfly controller.')
    return float(np.mean(Readings))


def ReadMassFlow(AlicatSer, MFCAddress, NReads=3):
    """Step 1: read the Alicat flow NReads times and average. Raises if no read works."""
    Readings = []
    for n in range(NReads):
        Flow = ReadGasFlow(AlicatSer, MFCAddress)   # float, or raw string / None if it failed
        if isinstance(Flow, (int, float)) and np.isfinite(Flow):
            Readings.append(float(Flow))
    if not Readings:
        raise ConnectionError(f'Could not read the flow from MFC {MFCAddress}.')
    return float(np.mean(Readings))


def LoadPressureFlowCurves(CurveFile=ARGON_CURVE_FILE):
    """
    Load a pressure-flow curve CSV written by UpdatedPressureFlowCurves.py.

    Returns {FlowSetpoint: (ValvePositions, Pressures_mTorr)}, valve positions
    ascending. Repeated valve positions are averaged, only the usable part of each
    curve is kept (valve 0.5-10 %, pressure >= 5 mTorr), and pressure is made to
    only go down as the valve opens, so the search always has one answer.
    """
    Data = pd.read_csv(CurveFile)
    Data = Data.dropna(subset=['FlowSetpoint', 'ValvePosition', 'Pressure_Butterfly_mTorr'])
    Data = Data.groupby(['FlowSetpoint', 'ValvePosition'], as_index=False)['Pressure_Butterfly_mTorr'].mean()
    Keep = ((Data['ValvePosition'] >= MIN_VALVE_POSITION)
            & (Data['ValvePosition'] <= MAX_CURVE_VALVE_POSITION)
            & (Data['Pressure_Butterfly_mTorr'] >= MIN_RELIABLE_PRESSURE_MTORR))
    Data = Data[Keep]

    Curves = {}
    for Flow, Curve in Data.groupby('FlowSetpoint'):
        Curve = Curve.sort_values('ValvePosition')
        Valves = Curve['ValvePosition'].to_numpy(dtype=float)
        Pressures = np.minimum.accumulate(Curve['Pressure_Butterfly_mTorr'].to_numpy(dtype=float))
        if len(Valves) >= 2:
            Curves[float(Flow)] = (Valves, Pressures)
    if not Curves:
        raise ValueError(f'No usable pressure-flow curves in {CurveFile}')
    return Curves


def CurveAtFlow(Curves, Flow, FlowMargin=0.1):
    """
    Pressure vs valve curve at any flow: a linear blend of the two measured curves
    either side of Flow. Just outside the measured flows (within FlowMargin, e.g.
    4.9 when the lowest curve is 5) the nearest curve is scaled by flow, since
    pressure ~ flow at a fixed valve position. Further out it raises.
    """
    Flows = sorted(Curves)
    if not Flows[0] * (1 - FlowMargin) <= Flow <= Flows[-1] * (1 + FlowMargin):
        raise ValueError(f'Flow {Flow:.2f} is outside the measured curves ({Flows[0]:g}-{Flows[-1]:g}). '
                         'Take a pressure-flow curve at this flow first.')
    if Flow <= Flows[0] or Flow >= Flows[-1]:
        Nearest = Flows[0] if Flow <= Flows[0] else Flows[-1]
        Valves, Pressures = Curves[Nearest]
        return Valves, Pressures * Flow / Nearest

    Hi = int(np.searchsorted(Flows, Flow))   # Flows[Hi-1] < Flow <= Flows[Hi]
    F1, F2 = Flows[Hi - 1], Flows[Hi]
    (V1, P1), (V2, P2) = Curves[F1], Curves[F2]
    Valves = np.union1d(V1, V2)
    Valves = Valves[(Valves >= max(V1[0], V2[0])) & (Valves <= min(V1[-1], V2[-1]))]
    W = (Flow - F1) / (F2 - F1)
    Pressures = (1 - W) * np.interp(Valves, V1, P1) + W * np.interp(Valves, V2, P2)
    return Valves, Pressures


def PredictPressure(Curves, Flow, Valve):
    """Pressure (mTorr) the curves predict at this flow and valve position."""
    Valves, Pressures = CurveAtFlow(Curves, Flow)
    return float(np.interp(Valve, Valves, Pressures))


def FindValvePosition(Curves, Flow, TargetPressure_mTorr):
    """
    Step 2: bisection search for the valve position that gives TargetPressure_mTorr
    at this flow. Pressure only goes down as the valve opens, so each step halves
    the window. Raises if the target is outside what the curves cover.
    """
    Valves, Pressures = CurveAtFlow(Curves, Flow)
    Lo = max(Valves[0], MIN_VALVE_POSITION)   # most closed -> highest pressure
    Hi = Valves[-1]                           # most open   -> lowest pressure
    PMax = np.interp(Lo, Valves, Pressures)
    PMin = np.interp(Hi, Valves, Pressures)
    if TargetPressure_mTorr > PMax:
        raise ValueError(f'{TargetPressure_mTorr:g} mTorr is above the most flow {Flow:.2f} reaches '
                         f'({PMax:.1f} mTorr at {Lo:g} %). Raise the flow: the valve will not go '
                         f'below {MIN_VALVE_POSITION} %.')
    if TargetPressure_mTorr < PMin:
        raise ValueError(f'{TargetPressure_mTorr:g} mTorr is below what the curves cover at flow {Flow:.2f} '
                         f'(lowest {PMin:.1f} mTorr at {Hi:g} %, where the curves stop). Lower the flow, '
                         f'or measure finer valve steps between 10 and 20 %.')

    while Hi - Lo > 0.005:
        Mid = (Lo + Hi) / 2
        if np.interp(Mid, Valves, Pressures) > TargetPressure_mTorr:
            Lo = Mid   # pressure still too high here: answer is more open
        else:
            Hi = Mid   # pressure too low here: answer is more closed
    return max(round((Lo + Hi) / 2, 2), MIN_VALVE_POSITION)


def SafeSetValvePosition(ButterflySer, Position):
    """SetValvePosition with the hard stop: refuses anything below MIN_VALVE_POSITION."""
    if not np.isfinite(Position) or Position < MIN_VALVE_POSITION or Position > 100:
        raise ValueError(f'Refusing valve position {Position}: must be {MIN_VALVE_POSITION}-100 %.')
    return SetValvePosition(ButterflySer, Position)


def WaitForStablePressure(ButterflySer, SettleTime=5, Timeout=90, Window=5,
                          StableBand_mTorr=1.0, StableFraction=0.02):
    """
    Wait SettleTime, then read once a second until the last Window readings agree
    within max(StableBand_mTorr, StableFraction * pressure).
    Returns (mean of the last Window readings, True if it settled before Timeout).
    """
    time.sleep(SettleTime)
    Start = time.monotonic()
    Readings = []
    while True:
        Readings.append(ReadButterflyPressure_mTorr(ButterflySer))
        Recent = Readings[-Window:]
        Mean = float(np.mean(Recent))
        if len(Recent) == Window and max(Recent) - min(Recent) <= max(StableBand_mTorr, StableFraction * abs(Mean)):
            return Mean, True
        if time.monotonic() - Start > Timeout:
            print(f'Pressure did not settle within {Timeout} s (last reading {Recent[-1]:.1f} mTorr)')
            return Mean, False
        time.sleep(1)


def MoveValveSafely(ButterflySer, Curves, Flow, NewValve, Pressure_mTorr, TargetPressure_mTorr,
                    CurrentValve=None, StepSettleTime=5, MaxSteps=30):
    """
    Step 3: move the valve to NewValve without dumping a lot of gas into the turbo.

    While the chamber is above TURBO_SAFE_PRESSURE_MTORR and the target is more than
    MAX_DROP_PER_STEP_MTORR below it, open to an intermediate position that the
    curves say drops the pressure by MAX_DROP_PER_STEP_MTORR, and wait for the
    pressure to settle before the next step. Below TURBO_SAFE (or within one step
    of the target) it goes straight to NewValve. Closing moves are never stepped.

    CurrentValve (the position last sent, if known) lets the first step scale the
    curve to the real chamber. Without it the first step trusts the curve as is,
    so if the chamber reads 20 % under the curve the first drop can be ~2x too big.
    """
    Valves, Pressures = CurveAtFlow(Curves, Flow)
    # Last known valve position inside the curves (None if unknown)
    StepValve = CurrentValve if CurrentValve is not None and Valves[0] <= CurrentValve <= Valves[-1] else None
    for Step in range(MaxSteps):
        if (Pressure_mTorr <= TURBO_SAFE_PRESSURE_MTORR
                or TargetPressure_mTorr >= Pressure_mTorr - MAX_DROP_PER_STEP_MTORR):
            break
        StepPressure = Pressure_mTorr - MAX_DROP_PER_STEP_MTORR
        # Scale the curve by how far off it is at the last known valve position
        if StepValve is None:
            print('Turbo protection: current valve position unknown, first step uses the curve as is')
        Ratio = 1.0 if StepValve is None else np.clip(Pressure_mTorr / PredictPressure(Curves, Flow, StepValve), 0.5, 2)
        NextValve = FindValvePosition(Curves, Flow, np.clip(StepPressure / Ratio, Pressures[-1], Pressures[0]))
        if StepValve is not None:
            NextValve = max(NextValve, StepValve + 0.1)   # always open at least a little, so it can't stall
        if NextValve >= NewValve:
            break   # the next step would already be the final position
        print(f'Turbo protection: {Pressure_mTorr:.1f} mTorr > {TURBO_SAFE_PRESSURE_MTORR} mTorr, '
              f'intermediate step to {NextValve:.2f} % (aiming for ~{StepPressure:.0f} mTorr)')
        SafeSetValvePosition(ButterflySer, NextValve)
        StepValve = NextValve
        Pressure_mTorr, Settled = WaitForStablePressure(ButterflySer, SettleTime=StepSettleTime)
    else:
        # Leaves the valve at the last intermediate step instead of jumping open
        raise RuntimeError(f'Still at {Pressure_mTorr:.1f} mTorr after {MaxSteps} intermediate steps; '
                           f'valve left at {StepValve:.2f} %.')

    SafeSetValvePosition(ButterflySer, NewValve)
    return NewValve


def SetButterflyPressureFromData(ButterflySer, AlicatSer, MFCAddress, TargetPressure_mTorr,
                                 CurrentValve=None, CurveFile=ARGON_CURVE_FILE, Tolerance=0.05,
                                 AbsTolerance_mTorr=1.0, MaxCorrections=3, SettleTime=10, Timeout=90):
    """
    Set the chamber pressure with the butterfly valve, using measured pressure-flow
    curves (Argon by default) to pick the valve position for the current flow.

    Parameters:
        ButterflySer          : serial port from ConnectToButterfly()
        AlicatSer, MFCAddress : MFC port and address (the MFC whose flow is in the curves)
        TargetPressure_mTorr  : pressure wanted, as read by the butterfly gauge
        CurrentValve          : valve position now, if known (e.g. the last Result['ValvePosition']).
                                Makes the first turbo-protection step accurate.
        CurveFile            : pressure-flow curve CSV (same gas as is flowing!)
        Tolerance             : done when within max(Tolerance * target, AbsTolerance_mTorr)
        MaxCorrections        : how many times to correct the valve if it misses
        SettleTime, Timeout   : s to wait before / at most while checking the pressure

    Returns:
        dict with Success, TargetPressure_mTorr, Pressure_mTorr, ValvePosition,
        Flow, Corrections (handy to append straight into a Data list)
    """
    Curves = LoadPressureFlowCurves(CurveFile)

    # Step 1: read the mass flow
    Flow = ReadMassFlow(AlicatSer, MFCAddress)
    print(f'Step 1: flow = {Flow:.2f}')
    if Flow < MIN_GAS_FLOW:
        raise RuntimeError(f'Flow is {Flow:.2f}: gas looks off, so the curves cannot set the pressure.')

    # Step 2: search the curves for the valve position
    Valve = FindValvePosition(Curves, Flow, TargetPressure_mTorr)
    print(f'Step 2: curves give {Valve:.2f} % open for {TargetPressure_mTorr:g} mTorr')

    # Step 3: move the valve (in steps if it would dump a lot of gas into the turbo)
    Pressure = ReadButterflyPressure_mTorr(ButterflySer, NReads=3)
    print(f'Step 3: chamber at {Pressure:.1f} mTorr, moving valve to {Valve:.2f} %')
    MoveValveSafely(ButterflySer, Curves, Flow, Valve, Pressure, TargetPressure_mTorr, CurrentValve)

    # Step 4: confirm; if it missed, scale the curve by measured/predicted and correct
    Band = max(Tolerance * TargetPressure_mTorr, AbsTolerance_mTorr)
    Success = False
    for Correction in range(MaxCorrections + 1):
        Pressure, Settled = WaitForStablePressure(ButterflySer, SettleTime=SettleTime, Timeout=Timeout)
        print(f'Step 4: {Pressure:.1f} mTorr at {Valve:.2f} % (target {TargetPressure_mTorr:g} +/- {Band:.1f})')
        if abs(Pressure - TargetPressure_mTorr) <= Band:
            print('Target pressure reached')
            Success = True
            break
        if Correction == MaxCorrections:
            break

        Flow = ReadMassFlow(AlicatSer, MFCAddress)
        if Flow < MIN_GAS_FLOW:
            raise RuntimeError(f'Flow dropped to {Flow:.2f} while setting the pressure.')
        Ratio = float(np.clip(Pressure / PredictPressure(Curves, Flow, Valve), 0.5, 2))
        try:
            NewValve = FindValvePosition(Curves, Flow, TargetPressure_mTorr / Ratio)
        except ValueError as e:
            print(f'Cannot correct further: {e}')
            break
        print(f'Correction {Correction + 1}: chamber reads {Ratio:.2f}x the curve, '
              f'moving {Valve:.2f} -> {NewValve:.2f} %')
        MoveValveSafely(ButterflySer, Curves, Flow, NewValve, Pressure, TargetPressure_mTorr, Valve)
        Valve = NewValve

    if not Success:
        print(f'WARNING: {Pressure:.1f} mTorr is not within {Band:.1f} mTorr of {TargetPressure_mTorr:g} mTorr')
    return {
        'Success': Success,
        'TargetPressure_mTorr': TargetPressure_mTorr,
        'Pressure_mTorr': Pressure,
        'ValvePosition': Valve,
        'Flow': Flow,
        'Corrections': Correction,
    }
# ======================== COPY TO HERE ========================


if __name__ == '__main__':
    # Dry run, no hardware: what valve position the curves give for some targets
    Curves = LoadPressureFlowCurves()
    for Flow in [5, 7.5, 10, 12.5, 15, 20]:
        for Target in [10, 25, 50, 100, 200, 400]:
            try:
                print(f'flow {Flow:>5}: {Target:>4} mTorr -> {FindValvePosition(Curves, Flow, Target):5.2f} % open')
            except ValueError as e:
                print(f'flow {Flow:>5}: {Target:>4} mTorr -> not reachable: {e}')

    # With hardware (same connections as ControlCodes/UpdatedPressureFlowCurves.py):
    # import ControlFunctions as ConF
    # found_devices, FoundPort = ConF.FindMFCs()
    # AlicatSer = ConF.ConnectToMFCs(FoundPort)
    # MFCAddress = found_devices[1]['address']
    # ButterflySer = ConF.ConnectToButterfly()
    # ConF.SetGasFlow(AlicatSer, MFCAddress, 10)
    # time.sleep(10)
    # Result = SetButterflyPressureFromData(ButterflySer, AlicatSer, MFCAddress, 50)
    # print(Result)
