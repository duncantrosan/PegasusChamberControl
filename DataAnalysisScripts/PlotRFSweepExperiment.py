# -*- coding: utf-8 -*-
"""
Plot a frequency sweep experiment: the ExperimentData.csv the GUI's 'Frequency sweep experiment'
saves (one row per STAT read, inputs first, then the measurements).

The sweeps of an experiment differ in pressure and in delivered power and / or the gas mix (the
Gas 2 %). Each of those two that has more than one value gets a set of figures with one line per
value of it (for each flow, and each value of the other one), in Plots/ next to the CSV:

<name>_<lines>_<fixed>_GammaVsFrequency_ByPressure.png
    Gamma against frequency, one panel per pressure, one line per power / gas mix. The line is the
    mean of the STAT reads at each frequency, the band spans the reads, and the marker is each
    sweep's lowest Gamma.
<name>_<lines>_<fixed>_GammaVsFrequency_By<lines>.png
    The same sweeps the other way round: one panel per power / gas mix, one line per pressure.
<name>_<lines>_<fixed>_OptimumVsPressure.png
    Left: the lowest Gamma of each sweep against chamber pressure. Right: the optimum frequency
    (the frequency with the lowest Gamma) against chamber pressure. One line per power / gas mix.
<name>_<lines>_<fixed>_OptimumVs<lines>.png
    The same against power / gas mix, one line per pressure.
<name>_<lines>_<fixed>_OptimumMap.png
    Both numbers for every pressure and power / gas mix, as two coloured tables.
<name>_Optimum.csv
    The numbers, one row per sweep.

Open markers (and * in the map): the lowest Gamma is within EdgeMargin_MHz of the end of the sweep,
so the real minimum may be outside the frequencies swept. Gamma = sqrt(P_reverse / P_forward) from
the PA's STAT, as the GUI saves it.
Run with F5 in Spyder, or: python PlotRFSweepExperiment.py <ExperimentData.csv>
"""

import math
import pathlib
import sys

import matplotlib.pyplot as plt
from matplotlib.colors import LinearSegmentedColormap, to_hex, to_rgb
from matplotlib.lines import Line2D
import numpy as np
import pandas as pd

# ==========================================
# Settings
# ==========================================
ExperimentFile = pathlib.Path(r'G:\Other computers\My Computer\PegasusChamberControl\DataFrames'
                              r'\RFSweepExperiment_20261211_062922\ExperimentData.csv')
OutputFolder = None            # None: a Plots folder next to ExperimentFile
EdgeMargin_MHz = 4             # a lowest Gamma this close to either end of the sweep is flagged (open marker)
UseMeasuredPressure = True     # pressure axis: the butterfly gauge's mean during each sweep. False: the set point
PanelsPerRow = 4               # at most this many Gamma-vs-frequency panels in a row

# Colours: one hue light -> dark as the value goes up. Power and gas mix: blue (steps 250-700 of the
# reference ramp). Pressure: orange (the same lightness range: the lightest has 2.1:1 contrast on white).
# The lines take evenly spaced points along the ramp; past 5 lines neighbours get close (6: OKLab dE 7.5),
# so every line also has its own marker shape.
BLUE_RAMP = ['#84b9f3', '#6aabf1', '#519ced', '#338ced', '#257de0', '#2370cd', '#1b64be', '#1757ac',
             '#0f4a96', '#0e3d7e']
ORANGE_RAMP = ['#ff9668', '#fe8045', '#f56d29', '#e5611d', '#d55510', '#c44902', '#b24101', '#9f3904',
               '#8b3209', '#782c0b']
BLUE_MAP = ['#cce3fd', '#9dc8f7', '#6aabf1', '#338ced', '#2370cd', '#1757ac', '#0e3d7e']   # heatmap: 100-700
ORANGE_MAP = ['#fee1d4', '#ffb592', '#fe8045', '#e5611d', '#c44902', '#9f3904', '#782c0b']
MARKERS = ['o', 's', '^', 'D', 'v', 'P', 'X', 'h']
TEXT, MUTED, GRID = '#222222', '#666666', '#e7e7e7'
PRESSURE = 'PressureSetpoint_mTorr'
SERIES = ['DeliveredPowerSetpoint_W', 'Gas2_Percent']   # what else can change between sweeps


# ==========================================
# Names
# ==========================================
def Gas2Name(Optima):
    Names = [G for G in Optima.Gas2.dropna().unique() if isinstance(G, str)]
    return Names[0] if Names else 'Gas 2'


def ValueText(Column, Value, Gas2):
    """'50 mTorr', '30 W' or '4 % N2'."""
    return {PRESSURE: f'{Value:g} mTorr', 'DeliveredPowerSetpoint_W': f'{Value:g} W'}.get(Column, f'{Value:g} % {Gas2}')


def AxisName(Column, Gas2):
    """What the column is, for legends and axes."""
    return {PRESSURE: 'Pressure set point', 'DeliveredPowerSetpoint_W': 'Delivered power (W)'}.get(
        Column, f'{Gas2} (% of the total flow)')


def ShortName(Column, Gas2):
    """For titles and file names: 'pressure', 'power' or 'N2 mix'."""
    return {PRESSURE: 'pressure', 'DeliveredPowerSetpoint_W': 'power'}.get(Column, f'{Gas2} mix')


def FileName(Column, Gas2):
    return {PRESSURE: 'Pressure', 'DeliveredPowerSetpoint_W': 'Power'}.get(Column, f'{Gas2}mix')


def ConditionText(Group, Line, Gas2):
    """What every sweep of the group shares, e.g. '20 sccm Ar + N2 (0-10 %), 50 W'."""
    First = Group.iloc[0]
    Text = f'{First.Flow_sccm:g} sccm {First.Gas1}'
    if Line == 'Gas2_Percent':
        Text += f' + {Gas2} ({Group.Gas2_Percent.min():g}-{Group.Gas2_Percent.max():g} %)'
    elif First.Gas2_Percent > 0:
        Text += f' + {First.Gas2_Percent:g} % {Gas2}'
    if Line != 'DeliveredPowerSetpoint_W':
        Text += f', {First.DeliveredPowerSetpoint_W:g} W'
    return Text


def Styles(Column, Values):
    """{value: (colour, marker)}: light to dark as the value goes up, and a marker shape each."""
    Map = LinearSegmentedColormap.from_list(Column, ORANGE_RAMP if Column == PRESSURE else BLUE_RAMP)
    Values = sorted(Values)
    Points = [0.7] if len(Values) == 1 else np.linspace(0, 1, len(Values))
    return {V: (to_hex(Map(P)), MARKERS[i % len(MARKERS)]) for i, (V, P) in enumerate(zip(Values, Points))}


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


def AboveOneNote(Data, Gas2):
    """A caveat for reads with Gamma above 1 (reflected read above forward), or ''."""
    Above = Data[Data.Gamma > 1]
    if Above.empty:
        return ''
    Where = []
    for (P, W, Pct), Group in Above.groupby([PRESSURE, 'DeliveredPowerSetpoint_W', 'Gas2_Percent']):
        Mix = f', {Pct:g} % {Gas2}' if Pct > 0 else ''
        Where.append(f'{P:g} mTorr, {W:g} W{Mix} at {Group.Frequency_MHz.min():g}-{Group.Frequency_MHz.max():g} MHz')
    return (f'{len(Above)} read{"s" if len(Above) > 1 else ""} with Gamma above 1 (reflected read higher than '
            f'forward), kept as measured: ' + '; '.join(Where) + '.')


# ==========================================
# Figures
# ==========================================
def Legend(Fig, Column, Style, Gas2, Y, Edge):
    """One row at the top: a colour and marker per value, then what an open marker means."""
    Handles = [Line2D([], [], color=C, lw=2, marker=M, ms=6, mec='white') for C, M in Style.values()]
    Labels = [ValueText(Column, V, Gas2) for V in Style]
    if Edge:
        Handles.append(Line2D([], [], ls='none', marker='o', ms=6.5, mfc='white', mec='#777777', mew=1.6))
        Labels.append(f'open: lowest Gamma within {EdgeMargin_MHz:g} MHz of the sweep end')
    Fig.legend(Handles, Labels, title=AxisName(Column, Gas2).replace(' (W)', ''), loc='upper center',
               ncol=len(Handles), frameon=False, bbox_to_anchor=(0.5, Y), fontsize=9, title_fontsize=9,
               handletextpad=0.4, columnspacing=1.2)


def PlotGammaVsFrequency(Data, Curves, Optima, Condition, File, Panel, Line, Gas2):
    """Gamma vs frequency: a panel per value of Panel, a line per value of Line."""
    Panels = sorted(Optima[Panel].unique())
    Style = Styles(Line, Optima[Line].unique())
    Columns = math.ceil(len(Panels) / math.ceil(len(Panels) / PanelsPerRow))
    Rows = math.ceil(len(Panels) / Columns)
    Height = 3.3 * Rows + 1.4
    Fig, Axes = plt.subplots(Rows, Columns, figsize=(3.6 * Columns + 0.6, Height), sharex=True, sharey=True,
                             squeeze=False)
    Axes = Axes.ravel()
    for Ax, Value in zip(Axes, Panels):
        Here = Optima[Optima[Panel] == Value].sort_values(Line)
        for _, Sweep in Here.iterrows():
            Curve = Curves[Curves.Sweep == Sweep.Sweep]
            Color, Marker = Style[Sweep[Line]]
            Ax.fill_between(Curve.Frequency_MHz, Curve.GammaLow, Curve.GammaHigh, color=Color, alpha=0.14, lw=0)
            Ax.plot(Curve.Frequency_MHz, Curve.Gamma, color=Color, lw=1.5)
            Ax.plot(Sweep.OptimumFrequency_MHz, Sweep.LowestGamma, ls='none', marker=Marker, ms=7, zorder=5,
                    **(dict(mfc='white', mec=Color, mew=1.6) if Sweep.AtSweepEdge else dict(color=Color, mec='white', mew=1)))
        if Panel == PRESSURE:
            Ax.set_title(f'{Value:g} mTorr set ({Here.Pressure_Butterfly_mTorr.mean():.1f} measured)',
                         fontsize=10, color=TEXT)
        else:
            Ax.set_title(ValueText(Panel, Value, Gas2), fontsize=10, color=TEXT)
        Tidy(Ax)
    for Ax in Axes[len(Panels):]:
        Ax.set_visible(False)
    for i, Ax in enumerate(Axes[:len(Panels)]):
        if i % Columns == 0:
            Ax.set_ylabel('Gamma = sqrt(P_rev / P_fwd)', color=TEXT)
        if i + Columns >= len(Panels):   # the bottom panel of each column
            Ax.set_xlabel('Frequency (MHz)', color=TEXT)
            Ax.xaxis.set_tick_params(labelbottom=True)

    Fig.suptitle(f'Gamma vs frequency by {ShortName(Panel, Gas2)} (panels) and {ShortName(Line, Gas2)} (lines), '
                 f'{Condition}', fontsize=12, color=TEXT, y=1 - 0.05 / Height, va='top')
    Legend(Fig, Line, Style, Gas2, 1 - 0.32 / Height, Optima.AtSweepEdge.any())
    Reads = int(Data.groupby(['Sweep', 'Frequency_MHz']).size().median())
    Note = (f'Line: mean of the {Reads} STAT reads at each frequency. Band: lowest to highest read. '
            'Marker: lowest mean Gamma of the sweep.')
    Above = AboveOneNote(Data, Gas2)
    Fig.text(0.01, 0.01, Note + ('\n' + Above if Above else ''), fontsize=8, color=MUTED, va='bottom', wrap=True)
    Fig.tight_layout(rect=(0, 0.42 / Height, 1, 1 - 0.66 / Height))
    Fig.savefig(File, dpi=200)
    plt.close(Fig)


def PlotOptima(Optima, Condition, File, X, Line, Gas2):
    """Lowest Gamma (left) and optimum frequency (right) against X, a line per value of Line."""
    Style = Styles(Line, Optima[Line].unique())
    if X == PRESSURE:
        XCol = 'Pressure_Butterfly_mTorr' if UseMeasuredPressure else PRESSURE
        XLabel = 'Chamber pressure (mTorr, butterfly gauge)' if UseMeasuredPressure else 'Pressure set point (mTorr)'
    else:
        XCol, XLabel = X, AxisName(X, Gas2)
    Fig, (GammaAx, FreqAx) = plt.subplots(1, 2, figsize=(11.5, 5.2))
    XMin, XMax = Optima[XCol].min(), Optima[XCol].max()
    Values = sorted(Style)
    # Lines often share an optimum frequency, so on that panel each line's markers are nudged sideways a little
    Nudge = 0.012 * (XMax - XMin or 10)
    Labelled = len(Values) <= 4   # direct labels at the line ends as well as the legend
    for Value, Group in Optima.sort_values(XCol).groupby(Line):
        Color, Marker = Style[Value]
        Edge = Group.AtSweepEdge.to_numpy()
        Offset = (Values.index(Value) - (len(Values) - 1) / 2) * Nudge
        for Ax, Y, Shift in ((GammaAx, 'LowestGamma', 0), (FreqAx, 'OptimumFrequency_MHz', Offset)):
            XS = Group[XCol] + Shift
            Ax.plot(XS, Group[Y], color=Color, lw=1.4, zorder=2)
            if Y == 'LowestGamma':   # SD of the reads at the optimum frequency
                Ax.errorbar(XS, Group[Y], yerr=Group.LowestGamma_SD.fillna(0), fmt='none', ecolor=Color,
                            elinewidth=1, capsize=2.5, zorder=2)
            Ax.plot(XS[~Edge], Group[Y][~Edge], ls='none', marker=Marker, ms=7, color=Color, mec='white', mew=1,
                    zorder=3)
            Ax.plot(XS[Edge], Group[Y][Edge], ls='none', marker=Marker, ms=7, mfc='white', mec=Color, mew=1.6,
                    zorder=3)
        if Labelled:
            Last = Group.iloc[-1]
            GammaAx.annotate(ValueText(Line, Value, Gas2), (Last[XCol], Last.LowestGamma), xytext=(8, 0),
                             textcoords='offset points', va='center', fontsize=9, color=TEXT)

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
    GammaAx.set_xlim(XMin - Pad, XMax + (3 if Labelled else 1) * Pad)
    FreqAx.set_xlim(XMin - Pad, XMax + Pad)
    if X != PRESSURE:
        for Ax in (GammaAx, FreqAx):
            Ax.set_xticks(sorted(Optima[X].unique()))
    for Ax in (GammaAx, FreqAx):
        Ax.set_xlabel(XLabel, color=TEXT)
        Tidy(Ax)

    Fig.suptitle(f'Lowest Gamma and optimum frequency vs {ShortName(X, Gas2)}, by {ShortName(Line, Gas2)}, '
                 f'{Condition}', fontsize=12, color=TEXT, y=0.99, va='top')
    Legend(Fig, Line, Style, Gas2, 0.935, Optima.AtSweepEdge.any())
    Note = (f'Swept {Low:g}-{High:g} MHz. Open marker: the lowest Gamma is within {EdgeMargin_MHz:g} MHz of the end of '
            'the sweep, so the true minimum may be outside it. Error bars: SD of the reads at the optimum frequency. '
            'Right panel: markers nudged sideways a little so equal optima do not hide each other.')
    Fig.text(0.01, 0.01, Note, fontsize=8, color=MUTED, va='bottom', wrap=True)
    Fig.tight_layout(rect=(0, 0.075, 1, 0.885))
    Fig.savefig(File, dpi=200)
    plt.close(Fig)


def PlotOptimumMap(Optima, Condition, File, Column, Gas2):
    """Lowest Gamma and optimum frequency for every pressure (rows) and value of Column, as coloured tables."""
    Pressures = sorted(Optima[PRESSURE].unique())
    Values = sorted(Optima[Column].unique())
    def Grid(Y):
        return (Optima.pivot_table(index=PRESSURE, columns=Column, values=Y, aggfunc='first')
                      .reindex(index=Pressures, columns=Values))
    Gamma, Freq, Edge = Grid('LowestGamma'), Grid('OptimumFrequency_MHz'), Grid('AtSweepEdge').fillna(False).astype(bool)
    Fig, Axes = plt.subplots(1, 2, figsize=(1.0 * len(Values) * 2 + 4.2, 0.55 * len(Pressures) + 2.6))
    Panels = [(Axes[0], Gamma, BLUE_MAP, 'Lowest Gamma', '{:.3f}', np.zeros_like(Edge)),
              (Axes[1], Freq, ORANGE_MAP, 'Optimum frequency (MHz)', '{:.0f}', Edge.to_numpy())]
    for Ax, Table, Ramp, Name, Format, Masked in Panels:
        Map = LinearSegmentedColormap.from_list(Name, Ramp)
        Numbers = Table.to_numpy(float)
        Inside = Numbers[~Masked & np.isfinite(Numbers)]   # optima at the sweep end aren't on the colour scale
        Low, High = (Inside.min(), Inside.max()) if Inside.size else (0, 1)
        Low, High = (Low - 0.5, High + 0.5) if High == Low else (Low, High)
        Image = Ax.imshow(np.ma.masked_array(Numbers, Masked | ~np.isfinite(Numbers)), cmap=Map, vmin=Low,
                          vmax=High, origin='lower', aspect='auto')
        for (r, c), Number in np.ndenumerate(Numbers):
            if not np.isfinite(Number):
                continue
            if Masked[r, c]:
                Ax.add_patch(plt.Rectangle((c - 0.5, r - 0.5), 1, 1, color=GRID, zorder=0))
                Ink = TEXT
            else:
                Ink = 'white' if np.dot([0.2126, 0.7152, 0.0722], to_rgb(Map((Number - Low) / (High - Low)))) < 0.45 else TEXT
            Ax.text(c, r, Format.format(Number) + ('*' if Edge.to_numpy()[r, c] else ''), ha='center', va='center',
                    fontsize=9, color=Ink)
        Ax.set_xticks(range(len(Values)), [ValueText(Column, V, Gas2) for V in Values], fontsize=9)
        Ax.set_yticks(range(len(Pressures)), [f'{P:g} mTorr' for P in Pressures], fontsize=9)
        Ax.set_xlabel(AxisName(Column, Gas2), color=TEXT)
        Ax.set_title(Name, fontsize=11, color=TEXT)
        for Side in Ax.spines.values():
            Side.set_visible(False)
        Ax.tick_params(length=0, labelcolor=TEXT)
        Bar = Fig.colorbar(Image, ax=Ax, fraction=0.05, pad=0.03)
        Bar.outline.set_visible(False)
        Bar.ax.tick_params(labelsize=8, colors=MUTED, labelcolor=TEXT)
        if Format == '{:.0f}' and 1 < len(np.unique(Inside)) <= 8:   # frequencies: just the ones found
            Bar.set_ticks(np.unique(Inside))
    Axes[0].set_ylabel('Pressure set point', color=TEXT)
    Fig.suptitle(f'Lowest Gamma and optimum frequency by pressure and {ShortName(Column, Gas2)}, {Condition}',
                 fontsize=12, color=TEXT, y=0.99, va='top')
    Note = (f'* within {EdgeMargin_MHz:g} MHz of the end of the sweep ({Optima.SweptFrom_MHz.min():g}-'
            f'{Optima.SweptTo_MHz.max():g} MHz): the true minimum may be outside it (grey, not on the colour scale).'
            if Edge.to_numpy().any() else 'Every optimum is inside the frequencies swept.')
    Fig.text(0.01, 0.01, Note, fontsize=8, color=MUTED, va='bottom')
    Fig.tight_layout(rect=(0, 0.05, 1, 0.93))
    Fig.savefig(File, dpi=200)
    plt.close(Fig)


# ==========================================
# Run
# ==========================================
def Main(File=ExperimentFile, Output=OutputFolder):
    File = pathlib.Path(File)
    Output = pathlib.Path(Output) if Output else File.parent / 'Plots'
    Output.mkdir(parents=True, exist_ok=True)
    Name = File.parent.name   # e.g. RFSweepExperiment_20261211_062922
    Data = pd.read_csv(File)
    Curves = SweepCurves(Data)
    Optima = SweepOptima(Data, Curves)
    Gas2 = Gas2Name(Optima)

    Saved = []
    Varying = [C for C in SERIES if Optima[C].nunique() > 1] or SERIES[:1]
    for Line in Varying:   # a set of figures with a line per power, and / or a line per gas mix
        Fixed = ['Flow_sccm'] + [C for C in SERIES if C != Line]
        for Key, Group in Optima.groupby(Fixed):
            Key = Key if isinstance(Key, tuple) else (Key,)
            Units = {'Flow_sccm': 'sccm', 'DeliveredPowerSetpoint_W': 'W', 'Gas2_Percent': f'pct{Gas2}'}
            Stem = Output / '_'.join([Name, FileName(Line, Gas2)] + [f'{V:g}{Units[C]}' for C, V in zip(Fixed, Key)])
            Condition = ConditionText(Group, Line, Gas2)
            Sweeps = Group.Sweep.unique()
            Here, HereCurves = Data[Data.Sweep.isin(Sweeps)], Curves[Curves.Sweep.isin(Sweeps)]
            Both = Group[PRESSURE].nunique() > 1 and Group[Line].nunique() > 1
            Jobs = [('GammaVsFrequency_ByPressure', lambda F: PlotGammaVsFrequency(Here, HereCurves, Group, Condition, F,
                                                                                   PRESSURE, Line, Gas2)),
                    ('OptimumVsPressure', lambda F: PlotOptima(Group, Condition, F, PRESSURE, Line, Gas2))]
            if Both:
                Short = FileName(Line, Gas2)
                Jobs += [(f'GammaVsFrequency_By{Short}', lambda F: PlotGammaVsFrequency(Here, HereCurves, Group, Condition,
                                                                                        F, Line, PRESSURE, Gas2)),
                         (f'OptimumVs{Short}', lambda F: PlotOptima(Group, Condition, F, Line, PRESSURE, Gas2)),
                         ('OptimumMap', lambda F: PlotOptimumMap(Group, Condition, F, Line, Gas2))]
            for Kind, Plot in Jobs:
                Target = Stem.with_name(f'{Stem.name}_{Kind}.png')
                Plot(Target)
                Saved.append(Target)
            if Both:   # the numbers, as the map shows them
                for Y, Format in (('LowestGamma', '{:.3f}'), ('OptimumFrequency_MHz', '{:.0f}')):
                    Table = Group.pivot_table(index=PRESSURE, columns=Line, values=Y, aggfunc='first')
                    print(f'\n{Y}, {Condition} (rows: pressure set point, columns: {ShortName(Line, Gas2)})')
                    print(Table.apply(lambda Col: Col.map(Format.format)).to_string())
    Table = Output / f'{Name}_Optimum.csv'
    Optima.to_csv(Table, index=False)
    Saved.append(Table)
    print('\nSaved:\n  ' + '\n  '.join(str(S) for S in Saved))
    return Optima


if __name__ == '__main__':
    Main(sys.argv[1] if len(sys.argv) > 1 else ExperimentFile)
