# -*- coding: utf-8 -*-
"""
Plot a frequency sweep experiment: the ExperimentData.csv the GUI's 'Frequency sweep experiment'
saves (one row per STAT read, inputs first, then the measurements).

<name>_GammaVsFrequency.png
    Gamma against frequency, one panel per pressure, one line per delivered power. The line is
    the mean of the STAT reads at each frequency, the band spans the reads, and the dot marks
    each sweep's lowest Gamma.
<name>_OptimumVsPressure.png
    Left: the lowest Gamma of each sweep against chamber pressure. Right: the optimum frequency
    (the frequency with the lowest Gamma) against chamber pressure. One line per power.
    Open markers: the lowest Gamma is within EdgeMargin_MHz of the end of the sweep, so the real
    minimum may be outside the frequencies swept.
<name>_Optimum.csv
    The numbers in the second figure, one row per sweep.

Gamma = sqrt(P_reverse / P_forward) from the PA's STAT, as the GUI saves it. Each flow and gas mix
in the file gets its own figures. Run with F5 in Spyder, or: python PlotRFSweepExperiment.py <csv>
"""

import math
import pathlib
import sys

import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
import numpy as np
import pandas as pd

# ==========================================
# Settings
# ==========================================
ExperimentFile = pathlib.Path(r'G:\Other computers\My Computer\PegasusChamberControl\DataFrames'
                              r'\RFSweepExperiment_20261210_085620\ExperimentData.csv')
OutputFolder = None            # None: a Plots folder next to ExperimentFile
EdgeMargin_MHz = 4             # a lowest Gamma this close to either end of the sweep is flagged (open marker)
UseMeasuredPressure = True     # x axis: the butterfly gauge's mean during each sweep. False: the set point
PanelsPerRow = 4               # Gamma-vs-frequency panels (one per pressure) in each row

# One blue, light -> dark with power (steps 250-700 of the reference ramp: every pair checked for
# contrast and lightness spacing). With n powers, n evenly spaced steps are used.
BLUE_RAMP = ['#84b9f3', '#6aabf1', '#519ced', '#338ced', '#257de0', '#2370cd', '#1b64be', '#1757ac',
             '#0f4a96', '#0e3d7e']
TEXT, MUTED, GRID = '#222222', '#666666', '#e7e7e7'


def PowerColors(Powers):
    """{power: colour}: low power light, high power dark."""
    Steps = [6] if len(Powers) == 1 else np.linspace(0, len(BLUE_RAMP) - 1, len(Powers)).round().astype(int)
    return {Power: BLUE_RAMP[Step] for Power, Step in zip(sorted(Powers), Steps)}


def Tidy(Ax):
    Ax.grid(True, color=GRID, lw=0.6)
    Ax.set_axisbelow(True)
    for Side in ('top', 'right'):
        Ax.spines[Side].set_visible(False)
    for Side in ('left', 'bottom'):
        Ax.spines[Side].set_color('#999999')
    Ax.tick_params(colors=MUTED, labelcolor=TEXT)


# ==========================================
# Numbers
# ==========================================
def SweepCurves(Data):
    """Gamma at each frequency of each sweep: mean, lowest and highest of the reads, and their SD."""
    return (Data.groupby(['Sweep', 'Frequency_MHz'])
                .agg(Gamma=('Gamma', 'mean'), GammaLow=('Gamma', 'min'), GammaHigh=('Gamma', 'max'),
                     GammaSD=('Gamma', 'std'), Reads=('Gamma', 'count'))
                .reset_index())


def SweepOptima(Data, Curves):
    """One row per sweep: its settings, the measured pressure, the lowest mean Gamma and where it is."""
    Rows = []
    for Sweep, Curve in Curves.groupby('Sweep'):
        Curve = Curve.dropna(subset=['Gamma'])
        if Curve.empty:
            continue
        Reads = Data[Data.Sweep == Sweep]
        First = Reads.iloc[0]
        Best = Curve.loc[Curve.Gamma.idxmin()]
        Low, High = Curve.Frequency_MHz.min(), Curve.Frequency_MHz.max()
        Rows.append({
            'Sweep': Sweep,
            'Flow_sccm': First.Flow_sccm,
            'Gas1': First.Gas1,
            'Gas2': First.Gas2,
            'Gas2_Percent': First.Gas2_Percent,
            'PressureSetpoint_mTorr': First.PressureSetpoint_mTorr,
            'DeliveredPowerSetpoint_W': First.DeliveredPowerSetpoint_W,
            'Pressure_Butterfly_mTorr': Reads.Pressure_Butterfly_mTorr.mean(),
            'LowestGamma': Best.Gamma,
            'LowestGamma_SD': Best.GammaSD,
            'OptimumFrequency_MHz': Best.Frequency_MHz,
            'ReadsAtOptimum': Best.Reads,
            'SweptFrom_MHz': Low,
            'SweptTo_MHz': High,
            'AtSweepEdge': bool(Best.Frequency_MHz - Low <= EdgeMargin_MHz or High - Best.Frequency_MHz <= EdgeMargin_MHz),
        })
    return pd.DataFrame(Rows)


def GasText(Row):
    """'20 sccm Ar' or '20 sccm Ar + 0.4 % N2'."""
    Text = f'{Row.Flow_sccm:g} sccm {Row.Gas1}'
    if isinstance(Row.Gas2, str) and Row.Gas2_Percent > 0:
        Text += f' + {Row.Gas2_Percent:g} % {Row.Gas2}'
    return Text


def AboveOneNote(Data):
    """A caveat for reads with Gamma above 1 (reflected read above forward), or ''."""
    Above = Data[Data.Gamma > 1]
    if Above.empty:
        return ''
    Where = []
    for (P, W), Group in Above.groupby(['PressureSetpoint_mTorr', 'DeliveredPowerSetpoint_W']):
        Where.append(f'{P:g} mTorr, {W:g} W at {Group.Frequency_MHz.min():g}-{Group.Frequency_MHz.max():g} MHz')
    return (f'{len(Above)} read{"s" if len(Above) > 1 else ""} with Gamma above 1 (reflected read higher than '
            f'forward), kept as measured: ' + '; '.join(Where) + '.')


# ==========================================
# Figures
# ==========================================
def PowerLegend(Fig, Colors, Y, Markers=False):
    """One row: the powers, and with Markers what filled and open markers mean."""
    Handles = [Line2D([], [], color=Color, lw=2, marker='o', ms=6) for Color in Colors.values()]
    Labels = [f'{Power:g} W' for Power in Colors]
    if Markers:
        Handles += [Line2D([], [], ls='none', marker='o', ms=6.5, color='#777777', mec='white'),
                    Line2D([], [], ls='none', marker='o', ms=6.5, mfc='white', mec='#777777', mew=1.6)]
        Labels += ['inside the sweep', f'within {EdgeMargin_MHz:g} MHz of its end']
    Fig.legend(Handles, Labels, title='Delivered power' + ('          Lowest Gamma' if Markers else ''),
               loc='upper center', ncol=len(Handles), frameon=False, bbox_to_anchor=(0.5, Y), fontsize=9,
               title_fontsize=9)


def PlotGammaVsFrequency(Data, Curves, Optima, Title, File):
    Pressures = sorted(Optima.PressureSetpoint_mTorr.unique())
    Colors = PowerColors(Optima.DeliveredPowerSetpoint_W.unique())
    Columns = min(len(Pressures), PanelsPerRow)
    Rows = math.ceil(len(Pressures) / Columns)
    Height = 3.3 * Rows + 1.3
    Fig, Axes = plt.subplots(Rows, Columns, figsize=(3.4 * Columns + 0.6, Height), sharex=True, sharey=True,
                             squeeze=False)
    Axes = Axes.ravel()
    for Ax, Pressure in zip(Axes, Pressures):
        Here = Optima[Optima.PressureSetpoint_mTorr == Pressure].sort_values('DeliveredPowerSetpoint_W')
        for _, Sweep in Here.iterrows():
            Curve = Curves[Curves.Sweep == Sweep.Sweep]
            Color = Colors[Sweep.DeliveredPowerSetpoint_W]
            Ax.fill_between(Curve.Frequency_MHz, Curve.GammaLow, Curve.GammaHigh, color=Color, alpha=0.18, lw=0)
            Ax.plot(Curve.Frequency_MHz, Curve.Gamma, color=Color, lw=1.6)
            Ax.plot(Sweep.OptimumFrequency_MHz, Sweep.LowestGamma, 'o', ms=6, color=Color, mec='white', mew=1.2,
                    zorder=5)
        Measured = Here.Pressure_Butterfly_mTorr.mean()
        Ax.set_title(f'{Pressure:g} mTorr set ({Measured:.1f} measured)', fontsize=10, color=TEXT)
        Ax.set_xlabel('Frequency (MHz)', color=TEXT)
        Tidy(Ax)
    for Ax in Axes[len(Pressures):]:
        Ax.set_visible(False)
    for Ax in Axes[::Columns]:
        Ax.set_ylabel('Gamma = sqrt(P_rev / P_fwd)', color=TEXT)

    Fig.suptitle(f'Gamma vs frequency at each pressure and power, {Title}', fontsize=12, color=TEXT,
                 y=1 - 0.05 / Height, va='top')
    PowerLegend(Fig, Colors, 1 - 0.32 / Height)
    Reads = int(Data.groupby(['Sweep', 'Frequency_MHz']).size().median())
    Note = (f'Line: mean of the {Reads} STAT reads at each frequency. Band: lowest to highest read. '
            'Dot: lowest mean Gamma of the sweep.')
    Above = AboveOneNote(Data)
    Fig.text(0.01, 0.01, Note + ('\n' + Above if Above else ''), fontsize=8, color=MUTED, va='bottom', wrap=True)
    Fig.tight_layout(rect=(0, 0.42 / Height, 1, 1 - 0.62 / Height))
    Fig.savefig(File, dpi=200)
    plt.close(Fig)


def PlotOptimaVsPressure(Optima, Title, File):
    Colors = PowerColors(Optima.DeliveredPowerSetpoint_W.unique())
    X = 'Pressure_Butterfly_mTorr' if UseMeasuredPressure else 'PressureSetpoint_mTorr'
    XLabel = 'Chamber pressure (mTorr, butterfly gauge)' if UseMeasuredPressure else 'Pressure set point (mTorr)'
    Fig, (GammaAx, FreqAx) = plt.subplots(1, 2, figsize=(11, 5))
    XMin, XMax = Optima[X].min(), Optima[X].max()
    Powers = sorted(Colors)
    # On the frequency panel several powers often share an optimum (same frequency, same pressure), so
    # each power's markers are nudged sideways a little there, not to hide each other
    Nudge = 0.012 * (XMax - XMin or 10)
    for Power, Group in Optima.sort_values(X).groupby('DeliveredPowerSetpoint_W'):
        Color = Colors[Power]
        Edge = Group.AtSweepEdge.to_numpy()
        Offset = (Powers.index(Power) - (len(Powers) - 1) / 2) * Nudge
        for Ax, Y, Shift in ((GammaAx, 'LowestGamma', 0), (FreqAx, 'OptimumFrequency_MHz', Offset)):
            XS = Group[X] + Shift
            Ax.plot(XS, Group[Y], color=Color, lw=1.4, zorder=2)
            if Y == 'LowestGamma':   # SD of the reads at the optimum frequency
                Ax.errorbar(XS, Group[Y], yerr=Group.LowestGamma_SD.fillna(0), fmt='none', ecolor=Color,
                            elinewidth=1, capsize=2.5, zorder=2)
            Ax.plot(XS[~Edge], Group[Y][~Edge], 'o', ms=6.5, color=Color, mec='white', mew=1.2, zorder=3)
            Ax.plot(XS[Edge], Group[Y][Edge], 'o', ms=6.5, mfc='white', mec=Color, mew=1.6, zorder=3)
        Last = Group.iloc[-1]   # direct label at the right end of each Gamma line
        GammaAx.annotate(f'{Power:g} W', (Last[X], Last.LowestGamma), xytext=(8, 0), textcoords='offset points',
                         va='center', fontsize=9, color=TEXT)

    GammaAx.set_title('Lowest Gamma of each sweep', fontsize=11, color=TEXT)
    GammaAx.set_ylabel('Lowest Gamma (mean of the reads)', color=TEXT)
    FreqAx.set_title('Optimum frequency (lowest Gamma)', fontsize=11, color=TEXT)
    FreqAx.set_ylabel('Optimum frequency (MHz)', color=TEXT)
    # Frequency axis: the optima, with room to show where the sweep starts / ends if that is close
    Low, High = Optima.SweptFrom_MHz.min(), Optima.SweptTo_MHz.max()
    Bottom, Top = Optima.OptimumFrequency_MHz.min(), Optima.OptimumFrequency_MHz.max()
    Margin = max(0.1 * (Top - Bottom), 4)
    Bottom, Top = max(Bottom - Margin, Low - 2), min(Top + 1.5 * Margin, High + 0.08 * (High - Low))
    FreqAx.set_ylim(Bottom, Top)
    for Edge, Text in ((Low, 'start'), (High, 'end')):   # an optimum at the end of the sweep shows as one
        if Bottom <= Edge <= Top:
            FreqAx.axhline(Edge, color='#999999', lw=1, ls='--', zorder=1)
            FreqAx.text(1, Edge, f'{Text} of sweep, {Edge:g} MHz', transform=FreqAx.get_yaxis_transform(),
                        ha='right', va='bottom', fontsize=8, color=MUTED)
    Pad = 0.06 * (XMax - XMin or 10)
    GammaAx.set_xlim(XMin - Pad, XMax + 2.5 * Pad)   # room for the power labels
    FreqAx.set_xlim(XMin - Pad, XMax + Pad)
    for Ax in (GammaAx, FreqAx):
        Ax.set_xlabel(XLabel, color=TEXT)
        Tidy(Ax)

    Fig.suptitle(f'Lowest Gamma and optimum frequency vs pressure, {Title}', fontsize=12, color=TEXT, y=0.99,
                 va='top')
    PowerLegend(Fig, Colors, 0.935, Markers=True)
    Note = (f'Swept {Low:g}-{High:g} MHz. Open marker: the lowest Gamma is within {EdgeMargin_MHz:g} MHz of the end of '
            'the sweep, so the true minimum may be outside it. Error bars: SD of the reads at the optimum frequency. '
            'Right panel: markers nudged sideways a little so equal optima do not hide each other.')
    Fig.text(0.01, 0.01, Note, fontsize=8, color=MUTED, va='bottom', wrap=True)
    Fig.tight_layout(rect=(0, 0.075, 1, 0.885))
    Fig.savefig(File, dpi=200)
    plt.close(Fig)


# ==========================================
# Run
# ==========================================
def Main(File=ExperimentFile, Output=OutputFolder):
    File = pathlib.Path(File)
    Output = pathlib.Path(Output) if Output else File.parent / 'Plots'
    Output.mkdir(parents=True, exist_ok=True)
    Name = File.parent.name   # e.g. RFSweepExperiment_20261210_085620
    Data = pd.read_csv(File)
    Curves = SweepCurves(Data)
    Optima = SweepOptima(Data, Curves)

    Saved = []
    Conditions = Optima.groupby(['Flow_sccm', 'Gas2_Percent'])
    for (Flow, Percent), Group in Conditions:
        Title = GasText(Group.iloc[0])
        Suffix = '' if Conditions.ngroups == 1 else f'_{Flow:g}sccm_{Percent:g}pct'
        Sweeps = Group.Sweep.unique()
        Here = Data[Data.Sweep.isin(Sweeps)]
        PlotGammaVsFrequency(Here, Curves[Curves.Sweep.isin(Sweeps)], Group, Title,
                             Output / f'{Name}{Suffix}_GammaVsFrequency.png')
        PlotOptimaVsPressure(Group, Title, Output / f'{Name}{Suffix}_OptimumVsPressure.png')
        Saved += [Output / f'{Name}{Suffix}_GammaVsFrequency.png', Output / f'{Name}{Suffix}_OptimumVsPressure.png']
    Table = Output / f'{Name}_Optimum.csv'
    Optima.to_csv(Table, index=False)
    Saved.append(Table)

    Columns = ['PressureSetpoint_mTorr', 'Pressure_Butterfly_mTorr', 'DeliveredPowerSetpoint_W', 'LowestGamma',
               'OptimumFrequency_MHz', 'AtSweepEdge']
    print(Optima[Columns].round(3).to_string(index=False))
    print('\nSaved:\n  ' + '\n  '.join(str(S) for S in Saved))
    return Optima


if __name__ == '__main__':
    Main(sys.argv[1] if len(sys.argv) > 1 else ExperimentFile)
