# -*- coding: utf-8 -*-
"""
Plot the raw pressure-flow curve data against butterfly valve angle.

    Valve angle (deg) = 90 - Position(%) / 100 * 90
    100 % open -> 0 deg, 0 % open -> 90 deg

Markers: every raw reading in the curve file, unchanged.
Lines (butterfly gauge, zoomed panel): the curves LoadPressureFlowCurves()
returns, i.e. what SetButterflyPressureFromData uses: valve 0.5-10 % only,
>= 5 mTorr, repeated positions averaged, forced to only fall as the valve opens.

Top row: butterfly gauge (mTorr). Bottom row: triple gauge (INFICON VGC501),
in whatever unit the controller was set to when logging, on a log scale.
Left column: full 0-90 deg. Right column: zoom on 80-90 deg (0.5-10 % open),
where all the pressure change happens.
"""

import pathlib
import sys

import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.ticker import FuncFormatter, LogLocator
import numpy as np
import pandas as pd

RootFolder = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RootFolder))
try:
    from ControlFunctions import ARGON_CURVE_FILE, LoadPressureFlowCurves   # once the draft is pasted in
except ImportError:
    from DraftButterflyPressureControl import ARGON_CURVE_FILE, LoadPressureFlowCurves

# ==========================================
# Settings
# ==========================================
CurveFile = ARGON_CURVE_FILE                  # any CSV written by UpdatedPressureFlowCurves.py
GasName = 'Argon'
ZoomAngles = (80, 90)                         # deg shown in the right-hand panels
SaveFile = RootFolder / 'DataFiles' / 'PressureFlowCurves_vs_ValveAngle.png'

# One blue, light (low flow) -> dark (high flow)
FlowRamp = ['#84b9f3', '#338ced', '#1b64be', '#0e3d7e']
Ink, SecondaryInk, GridInk, AxisInk = '#191919', '#666666', '#e7e7e7', '#c2c2c2'


def ValveAngle(Position):
    """Butterfly valve angle in degrees from the position in % open."""
    return 90 - np.asarray(Position, dtype=float) / 100 * 90


def StyleAxes(Ax):
    Ax.grid(True, color=GridInk, linewidth=0.6)
    Ax.set_axisbelow(True)
    for Side in ['top', 'right']:
        Ax.spines[Side].set_visible(False)
    for Side in ['left', 'bottom']:
        Ax.spines[Side].set_color(AxisInk)
    Ax.tick_params(colors=SecondaryInk, labelcolor=SecondaryInk)
    Ax.xaxis.label.set_color(SecondaryInk)
    Ax.yaxis.label.set_color(SecondaryInk)


# ==========================================
# Load data
# ==========================================
Raw = pd.read_csv(CurveFile)
Raw['ValveAngle'] = ValveAngle(Raw['ValvePosition'])
Curves = LoadPressureFlowCurves(CurveFile)   # {Flow: (ValvePositions, Pressures_mTorr)}

Flows = sorted(Raw['FlowSetpoint'].dropna().unique())
if len(Flows) <= len(FlowRamp):
    Colors = dict(zip(Flows, FlowRamp[len(FlowRamp) - len(Flows):]))
else:
    Colors = dict(zip(Flows, plt.cm.Blues(np.linspace(0.4, 0.95, len(Flows)))))

# ==========================================
# Plot
# ==========================================
Fig, Axes = plt.subplots(2, 2, figsize=(12, 8.5), constrained_layout=True)
(AxBfFull, AxBfZoom), (AxTgFull, AxTgZoom) = Axes

for Flow in Flows:
    Data = Raw[Raw['FlowSetpoint'] == Flow].sort_values('ValveAngle')
    Color = Colors[Flow]
    Label = f'{Flow:g} sccm'
    Marker = dict(marker='o', markersize=6, markeredgecolor='white', markeredgewidth=1, color=Color)

    # Raw readings, thin guide line in the full-range panels
    AxBfFull.plot(Data['ValveAngle'], Data['Pressure_Butterfly_mTorr'], linewidth=1, label=Label, **Marker)
    AxTgFull.plot(Data['ValveAngle'], Data['Pressure_TripleGauge'], linewidth=1, label=Label, **Marker)
    AxTgZoom.plot(Data['ValveAngle'], Data['Pressure_TripleGauge'], linewidth=1, label=Label, **Marker)
    AxBfZoom.plot(Data['ValveAngle'], Data['Pressure_Butterfly_mTorr'], linestyle='none',
                  label=f'{Label} raw', **Marker)

    # Curve LoadPressureFlowCurves keeps for pressure control
    if float(Flow) in Curves:
        Valves, Pressures = Curves[float(Flow)]
        Angles = ValveAngle(Valves)
        AxBfZoom.plot(Angles, Pressures, color=Color, linewidth=2, label=f'{Label} used for control')
        AxBfZoom.annotate(Label, (Angles[0], Pressures[0]), xytext=(8, 0), textcoords='offset points',
                          va='center', fontsize=9, color=Ink, annotation_clip=False)

# Show where the zoom panels sit on the full range
for Ax in [AxBfFull, AxTgFull]:
    Ax.axvspan(*ZoomAngles, color='#efefef', zorder=0)
    Ax.set_xlim(0, 90)
for Ax in [AxBfZoom, AxTgZoom]:
    Ax.set_xlim(*ZoomAngles)
for Ax in [AxTgFull, AxTgZoom]:
    Ax.set_yscale('log')
# Fit the zoomed triple gauge y-range to the readings inside the zoom window
InZoom = Raw['ValveAngle'].between(*ZoomAngles)
AxTgZoom.set_ylim(Raw.loc[InZoom, 'Pressure_TripleGauge'].min() * 0.8,
                  Raw.loc[InZoom, 'Pressure_TripleGauge'].max() * 1.25)
AxTgZoom.yaxis.set_major_locator(LogLocator(subs=[1, 2, 5]))
AxTgZoom.yaxis.set_major_formatter(FuncFormatter(lambda Value, Pos: f'{Value:g}'))

AxBfFull.set_title('Butterfly gauge, full range', loc='left', color=Ink)
AxBfZoom.set_title(f'Butterfly gauge, {ZoomAngles[0]}-{ZoomAngles[1]} deg', loc='left', color=Ink)
AxTgFull.set_title('Triple gauge, full range', loc='left', color=Ink)
AxTgZoom.set_title(f'Triple gauge, {ZoomAngles[0]}-{ZoomAngles[1]} deg', loc='left', color=Ink)
for Ax in [AxBfFull, AxBfZoom]:
    Ax.set_ylabel('Pressure (mTorr)')
for Ax in [AxTgFull, AxTgZoom]:
    Ax.set_ylabel('Pressure (VGC501 units, log)')
    Ax.set_xlabel('Valve angle (deg) = 90 - position(%) / 100 * 90')

for Ax in Axes.flat:
    StyleAxes(Ax)
AxBfFull.legend(title='Flow setpoint', frameon=False, labelcolor=SecondaryInk)

# Zoomed butterfly panel: one legend entry for "raw" and one for "used for control"
AxBfZoom.legend(handles=[
    Line2D([], [], marker='o', linestyle='none', markersize=6, color=SecondaryInk, label='raw reading'),
    Line2D([], [], color=SecondaryInk, linewidth=2, label='LoadPressureFlowCurves (used for control)'),
], frameon=False, loc='upper left', labelcolor=SecondaryInk)

Fig.suptitle(f'{GasName} pressure-flow curves vs butterfly valve angle  ({pathlib.Path(CurveFile).name})',
             color=Ink, x=0.01, ha='left')

SaveFile.parent.mkdir(exist_ok=True)
Fig.savefig(SaveFile, dpi=150)
print(f'Saved {SaveFile}')
plt.show()
