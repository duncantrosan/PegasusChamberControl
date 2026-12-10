# -*- coding: utf-8 -*-
"""
Plot gamma and reflected power against frequency for an RF frequency sweep
experiment (ExperimentData.csv written by ControlCodes/RFFrequencySweep.py),
and tabulate the lowest gamma of each sweep.

Layout is picked from what the experiment varied:
    - one column of panels per delivered power (if more than one power was run)
    - top row gamma, bottom row reflected power
    - one line per remaining condition (pressure, N2 %, flow), light -> dark blue
      as the value goes up

Each frequency has several STAT reads; the lines are the mean of those reads.
The lowest gamma is taken from those means (so one noisy read cannot pick the
frequency); the lowest single read is listed next to it for reference.

Usage:
    python PlotRFSweepGammaReflected.py [ExperimentFolder]

With no folder, the most recent RFSweepExperiment_* in ExperimentsFolder is used.
Writes <ExperimentName>_GammaReflected.png and <ExperimentName>_MinGamma.csv
to DataFiles/.
"""

import pathlib
import sys

import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
import numpy as np
import pandas as pd

RootFolder = pathlib.Path(__file__).resolve().parents[1]

# ==========================================
# Settings
# ==========================================
ExperimentsFolder = pathlib.Path(r'G:\Other computers\My Computer\PegasusChamberControl\DataFrames')
if len(sys.argv) > 1:
    ExperimentFolder = pathlib.Path(sys.argv[1])
else:
    ExperimentFolder = sorted(ExperimentsFolder.glob('RFSweepExperiment_*'))[-1]
SaveFolder = RootFolder / 'DataFiles'

# Sweep conditions the experiment can vary. Delivered power gets its own column of panels.
Conditions = ['Flow_sccm', 'PressureSetpoint_mTorr', 'Gas2_Percent', 'DeliveredPowerSetpoint_W']
PanelCondition = 'DeliveredPowerSetpoint_W'

# Blue ramp, light -> dark (ordinal: the lightest step still clears 2:1 on white)
BlueRamp = ['#84b9f3', '#6aabf1', '#519ced', '#338ced', '#257de0',
            '#2370cd', '#1b64be', '#1757ac', '#0f4a96', '#0e3d7e']
PickedRamps = {
    1: ['#257de0'],
    2: ['#6aabf1', '#0e3d7e'],
    3: ['#6aabf1', '#2370cd', '#0e3d7e'],
    4: ['#84b9f3', '#338ced', '#1b64be', '#0e3d7e'],
    5: ['#84b9f3', '#519ced', '#257de0', '#1757ac', '#0e3d7e'],
}
Ink, SecondaryInk, GridInk, AxisInk = '#191919', '#666666', '#e7e7e7', '#c2c2c2'
MaxDirectLabels = 4   # more lines than this: legend only


def RampColors(Count):
    if Count in PickedRamps:
        return PickedRamps[Count]
    if Count <= len(BlueRamp):
        return [BlueRamp[i] for i in np.linspace(0, len(BlueRamp) - 1, Count).round().astype(int)]
    return list(plt.cm.Blues(np.linspace(0.4, 0.95, Count)))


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


def LabelLineEnds(Ax, Ends, MinGapFraction=0.07):
    """Write a name at the right end of each line, nudged apart so they don't overlap.
    Ends: list of (y, text)."""
    Low, High = Ax.get_ylim()
    MinGap = MinGapFraction * (High - Low)
    Ends = sorted(Ends)
    Placed = []
    for Y, Text in Ends:
        if Placed and Y - Placed[-1][0] < MinGap:
            Y = Placed[-1][0] + MinGap
        Placed.append((Y, Text))
    # Re-centre the spread-out stack on the real line ends
    Shift = sum(Y for Y, _ in Ends) / len(Ends) - sum(Y for Y, _ in Placed) / len(Placed)
    Placed = [(Y + Shift, Text) for Y, Text in Placed]
    # If the stack ran off the top, shift it all down
    Overshoot = Placed[-1][0] - (High - 0.02 * (High - Low))
    if Overshoot > 0:
        Placed = [(Y - Overshoot, Text) for Y, Text in Placed]
    XEnd = Ax.get_xlim()[1]
    for Y, Text in Placed:
        Ax.annotate(Text, xy=(XEnd, Y), xytext=(6, 0), textcoords='offset points',
                    va='center', ha='left', fontsize=9, color=Ink, annotation_clip=False)


# ==========================================
# Load data
# ==========================================
Data = pd.read_csv(ExperimentFolder / 'ExperimentData.csv')
Name = ExperimentFolder.name
Gas1, Gas2 = Data['Gas1'].iloc[0], Data['Gas2'].iloc[0]

ConditionText = {
    'Flow_sccm': lambda v: f'{v:g} sccm',
    'PressureSetpoint_mTorr': lambda v: f'{v:g} mTorr',
    'Gas2_Percent': lambda v: f'{v:g} % {Gas2}',
    'DeliveredPowerSetpoint_W': lambda v: f'{v:g} W delivered',
}

Varying = [C for C in Conditions if Data[C].nunique() > 1]
PanelBy = PanelCondition if PanelCondition in Varying else None
ColourBy = [C for C in Varying if C != PanelBy]

# Mean of the STAT reads at each frequency
Means = (Data.groupby(['Sweep'] + Conditions + ['Frequency_MHz'])
             .agg(Gamma=('Gamma', 'mean'),
                  ReversePower_W=('ReversePower_W', 'mean'),
                  ForwardPower_W=('ForwardPower_W', 'mean'))
             .reset_index())


def SeriesKey(Row):
    return tuple(Row[C] for C in ColourBy)


def SeriesText(Key):
    return ', '.join(ConditionText[C](V) for C, V in zip(ColourBy, Key)) or 'Mean of reads'


SeriesKeys = sorted({SeriesKey(Row) for _, Row in Means.iterrows()})
Colors = dict(zip(SeriesKeys, RampColors(len(SeriesKeys))))
Panels = sorted(Means[PanelBy].unique()) if PanelBy else [None]

# ==========================================
# Lowest gamma per sweep
# ==========================================
Rows = []
for Sweep, Sweep_Means in Means.groupby('Sweep'):
    Best = Sweep_Means.loc[Sweep_Means['Gamma'].idxmin()]
    Reads = Data[Data['Sweep'] == Sweep]
    BestRead = Reads.loc[Reads['Gamma'].idxmin()]
    Row = {'Sweep': Sweep}
    Row.update({C: Best[C] for C in Conditions})
    Row.update({
        'MinGamma_MeanOfReads': round(Best['Gamma'], 4),
        'Frequency_MHz': int(Best['Frequency_MHz']),
        'ReversePower_W': round(Best['ReversePower_W'], 2),
        'ForwardPower_W': round(Best['ForwardPower_W'], 2),
        'LowestSingleRead_Gamma': round(BestRead['Gamma'], 4),
        'LowestSingleRead_Frequency_MHz': int(BestRead['Frequency_MHz']),
    })
    Rows.append(Row)
MinTable = pd.DataFrame(Rows).rename(columns={'Gas2_Percent': f'{Gas2}_Percent'})

# ==========================================
# Plot
# ==========================================
Columns = len(Panels)
Fig, Axes = plt.subplots(2, Columns, figsize=(max(10, 4.3 * Columns + 1), 8),
                         sharex=True, squeeze=False)
for c in range(1, Columns):
    Axes[0, c].sharey(Axes[0, 0])   # gamma on one scale across powers; reflected power is not

for c, Panel in enumerate(Panels):
    AxGamma, AxReflected = Axes[0, c], Axes[1, c]
    PanelMeans = Means if Panel is None else Means[Means[PanelBy] == Panel]
    GammaEnds, ReflectedEnds, MinFrequencies = [], [], set()

    for Sweep, Sweep_Means in PanelMeans.groupby('Sweep'):
        Sweep_Means = Sweep_Means.sort_values('Frequency_MHz')
        Key = SeriesKey(Sweep_Means.iloc[0])
        Color = Colors[Key]
        AxGamma.plot(Sweep_Means['Frequency_MHz'], Sweep_Means['Gamma'], color=Color, linewidth=2)
        AxReflected.plot(Sweep_Means['Frequency_MHz'], Sweep_Means['ReversePower_W'],
                         color=Color, linewidth=2)
        GammaEnds.append((Sweep_Means['Gamma'].iloc[-1], SeriesText(Key)))
        ReflectedEnds.append((Sweep_Means['ReversePower_W'].iloc[-1], SeriesText(Key)))

        # Lowest gamma: marker with a white ring so it sits clear of the lines
        Best = Sweep_Means.loc[Sweep_Means['Gamma'].idxmin()]
        AxGamma.plot(Best['Frequency_MHz'], Best['Gamma'], 'o', markersize=8, color=Color,
                     markeredgecolor='white', markeredgewidth=2, zorder=5, clip_on=False)
        MinFrequencies.add(int(Best['Frequency_MHz']))

    # Guide line at each frequency where a sweep in this panel had its lowest gamma
    for Frequency in MinFrequencies:
        for Ax in (AxGamma, AxReflected):
            Ax.axvline(Frequency, color=SecondaryInk, linewidth=1, linestyle='--', zorder=0)
    AxGamma.annotate('Lowest \u0393: ' + ', '.join(str(f) for f in sorted(MinFrequencies)) + ' MHz',
                     xy=(min(MinFrequencies), 1), xycoords=('data', 'axes fraction'),
                     xytext=(-4, -4), textcoords='offset points', ha='right', va='top',
                     fontsize=9, color=SecondaryInk)

    if Panel is None:
        AxGamma.set_title('Gamma (mean of reads at each frequency)', color=Ink, fontsize=11, loc='left')
        AxReflected.set_title('Reflected power', color=Ink, fontsize=11, loc='left')
    else:
        AxGamma.set_title(ConditionText[PanelBy](Panel), color=Ink, fontsize=11, loc='left')
    AxReflected.set_xlabel('Frequency (MHz)')
    for Ax in (AxGamma, AxReflected):
        StyleAxes(Ax)
        Ax.set_xlim(Means['Frequency_MHz'].min(), Means['Frequency_MHz'].max())
    if c > 0:
        AxGamma.tick_params(labelleft=False)

Axes[0, 0].set_ylabel('\u0393 (mean of reads)')
Axes[1, 0].set_ylabel('Reflected power (W)')

# Title: everything that was held constant
First = Data.iloc[0]
GasText = Gas1 if (Data['Gas2_Percent'] == 0).all() else f'{Gas1}/{Gas2}'
Constant = [ConditionText[C](First[C]) for C in Conditions
            if C not in Varying and not (C == 'Gas2_Percent' and First[C] == 0)]
Fig.suptitle(f'RF frequency sweep: {GasText}, ' + ', '.join(Constant),
             color=Ink, fontsize=12, x=0.01, y=0.985, ha='left')

Handles = [Line2D([], [], color=Colors[K], linewidth=2, label=SeriesText(K)) for K in SeriesKeys]
Handles.append(Line2D([], [], marker='o', linestyle='none', markersize=8, color=SecondaryInk,
                      markeredgecolor='white', markeredgewidth=2, label='Lowest \u0393'))
Fig.legend(handles=Handles, frameon=False, labelcolor=SecondaryInk, fontsize=9,
           loc='upper left', bbox_to_anchor=(0.005, 0.955), ncol=len(Handles))

DirectLabels = len(SeriesKeys) <= MaxDirectLabels
Fig.tight_layout(rect=(0, 0, 0.93 if DirectLabels else 1, 0.95))
if DirectLabels:
    LabelLineEnds(Axes[0, -1], GammaEnds)
    LabelLineEnds(Axes[1, -1], ReflectedEnds)

SaveFolder.mkdir(exist_ok=True)
FigureFile = SaveFolder / f'{Name}_GammaReflected.png'
TableFile = SaveFolder / f'{Name}_MinGamma.csv'
Fig.savefig(FigureFile, dpi=150)
MinTable.to_csv(TableFile, index=False)

print(MinTable.to_string(index=False))
print(f'\nSaved {FigureFile}\nSaved {TableFile}')
plt.show()
