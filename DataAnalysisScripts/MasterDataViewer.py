# -*- coding: utf-8 -*-
"""
MasterDataViewer.py: look through MasterDataFrame.csv (or any ExperimentData.csv with the same
columns) one graph at a time, in a dark window.

The window
    Sidebar        Input parameters: every input that is not on the x-axis (or drawn as curves)
                   holds one value. Flow, pressure, power and frequency are sliders (SLIDERS), the
                   gases drop-down lists. Drag a slider or click a stop, use the arrows, the mouse
                   wheel or the arrow keys, and the graph follows. Dim stops and grey values have
                   no data with the other inputs as they are. Picking a parameter that has no data
                   at the inputs as they are moves them to where it has the most.
                   Data file: the file shown. It is read again by itself when it changes (an
                   experiment adding rows); 'Open...' picks another.
    Graph tab      the graph, and the table of its points if asked for
    Data map tab   a square for each setting: filled where the graph's parameter has been measured,
                   empty where it still has to be. Its columns are the x-axis values, its rows
                   every combination of the other inputs' values in the file; the rows on the graph
                   are framed. It follows the graph. Click a row to show it on the graph.
    Under them     Graph: Diagnostic (RF, Langmuir probe, OES, Chamber, Power supply: every value of
                   the PA's STAT read, and any new diagnostic in the file), Parameter (the y-axis),
                   X-axis, Curve for each (one curve for each value of an input), and Data, where
                   the points come from when a setting was measured more than once:
                       Latest data          each point from the newest measurement that has it
                       Average of all data  every read of the point, from every run, averaged
                       Every read           every row its own dot
                       a run                only that run's data
                   A point is the mean of its measurement's reads, and its error bar their standard
                   deviation. A measurement is one sweep; a run is the rows with the same RunID
                   (saved since Dec 17 2026). Rows from before RunIDs are split into runs by a break
                   of more than RUN_GAP_MINUTES, a step back in time or the sweep number going down.
                   OES: electron density and temperature fitted to the argon lines of each spectrum,
                   and the lines (the OES_ columns, written by ArgonCrModel's OESDatabaseFit.py).
                   'OES fit range' draws the range its fit allows (68 %) as a pale bar.
                   Langmuir vs OES: ne or Te from both on one graph, the probe as solid lines with
                   circles and OES as dashed lines with squares. The line under the graph gives
                   their ratio, from the reads that have both (COMPARISONS).

On the graph, hover over a point for its value, reads, sweep and time, and right-click for
    the raw files of the point's reads, e.g. its Langmuir I-V sweeps (from Langmuir_File)
    hiding a curve, showing only it, or every curve again (a click on a curve's name in the legend
    hides or shows it too)
    copying the graph's data (x and y values) to paste into Excel, or saving it as a CSV file
The toolbar above the graph zooms, pans and saves the figure (dark, as on screen).

Adding a diagnostic: name its columns <Diagnostic>_<Parameter>_<unit>, e.g. Hairpin_ne or
RGA_N2_Torr. It shows up in the Diagnostic list by itself, named after the part before the
first _. To give it a longer name or a place in the list, add it to DIAGNOSTICS; to give a column
a nicer name, add it to LABELS. A column <Diagnostic>_File with the path of a file saved for each
read gives its points a 'Show the raw ...' entry in the right-click menu (RAW_FILES names it).
Columns of text (file paths) and True/False are not plotted.

Run with F5 in Spyder. BuildViewerExe.py packages it as MasterDataViewer.exe, a Windows program that
runs without Python, to send to people.

@author: dptro
"""

import csv
import fnmatch
import itertools
import pathlib
import re
import sys
import tempfile
import textwrap
import time
import traceback
import warnings
from types import SimpleNamespace

import numpy as np
import pandas as pd

try:
    from qtpy import QtCore, QtGui, QtWidgets
except ImportError:
    from PyQt5 import QtCore, QtGui, QtWidgets
try:
    from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg, NavigationToolbar2QT
except ImportError:
    from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg, NavigationToolbar2QT
from matplotlib.colors import LinearSegmentedColormap
from matplotlib.figure import Figure
from matplotlib.lines import Line2D

Qt = QtCore.Qt
Signal = getattr(QtCore, 'Signal', None) or getattr(QtCore, 'pyqtSignal')

# Main directory = the folder above DataAnalysisScripts. The .exe (BuildViewerExe.py) has no such folder:
# there it is the folder with MasterDataFrame.csv, the .exe's own or one up to two levels above it
if getattr(sys, 'frozen', False):
    _ExeFolder = pathlib.Path(sys.executable).resolve().parent
    MainFolder = next((Folder for Folder in [_ExeFolder, *_ExeFolder.parents][:3]
                       if (Folder / 'MasterDataFrame.csv').is_file()), _ExeFolder)
else:
    MainFolder = pathlib.Path(__file__).resolve().parents[1]
BUILT = ''      # when the .exe was made: BuildViewerExe.py fills it in, for the window's title
APP_NAME = 'Pegasus data viewer' + (f' (built {BUILT})' if BUILT else '')


#%% Settings
DEFAULT_FILE = MainFolder / 'MasterDataFrame.csv'   # opened at the start ('Open...' picks another)
RUN_GAP_MINUTES = 30        # rows without a RunID saved further apart than this are in different runs
CHECK_FILE_EVERY = 2        # s between looks at the file for new rows

# Input parameters, in the order they are listed: column -> (name, unit)
INPUTS = {
    'Flow_sccm': ('Flow', 'sccm'),
    'PressureSetpoint_mTorr': ('Pressure set point', 'mTorr'),
    'Gas1': ('Gas 1', ''),
    'Gas2': ('Gas 2', ''),
    'Gas2_Percent': ('Gas 2', '%'),
    'DeliveredPowerSetpoint_W': ('Power set point', 'W'),
    'Frequency_MHz': ('Frequency', 'MHz'),
}
# Inputs shown as sliders; the others are drop-down lists
SLIDERS = ['Flow_sccm', 'PressureSetpoint_mTorr', 'DeliveredPowerSetpoint_W', 'Frequency_MHz']

# Columns that are neither inputs nor measurements: never plotted
BOOKKEEPING = ['RunID', 'Sweep', 'Read', 'Time', 'Point', 'Repeat']

# Diagnostics, in the order of the Diagnostic list: name -> its columns, listed in this order.
# * matches anything: 'Langmuir_*' is every column starting with Langmuir_. A column goes to the
# first diagnostic it matches; one that matches none goes under the part of its name before the
# first _ (Hairpin_ne -> 'Hairpin'), or under OTHER if it has no _.
DIAGNOSTICS = {
    'RF': ['Gamma', 'ForwardPower_W', 'ReversePower_W'],
    'Langmuir probe': ['Langmuir_*'],
    'OES': ['OES_Ne', 'OES_Te', 'OES_Chi2', 'OES_Scale', 'OES_*'],
    'Hairpin probe': ['Hairpin_*'],
    'RGA': ['RGA_*'],
    'TDLAS': ['TDLAS_*'],
    'Spectrometer': ['Spectrum_*'],
    'Chamber': ['Pressure_*', 'ValvePosition_*', '*_Flow_sccm'],
    # The PA's STAT read. Its lines can change with the PA firmware: '+*' and '* *' (a space in
    # the name) catch new ones
    'Power supply': ['THERM3_C', 'THERM3', 'PA base temp', 'int_temp', 'Forward W', 'Reverse W',
                     '24Vin', '24Ain', 'PA Vin', 'DRVR', 'DRVR Output', 'PA', 'ATTEN', '*DetScale*',
                     '+*', 'TEST ADC', 'Jumpers indicate version', '* *'],
}
OTHER = 'Other'

# The same quantity from two diagnostics, on one graph: name in the Diagnostic list -> pairs of columns
# in the same unit. The first of a pair gives the axis its name
COMPARISONS = {
    'Langmuir vs OES': [('Langmuir_Ne', 'OES_Ne'), ('Langmuir_Te_eV', 'OES_Te')],
}

# Columns with the range a fit allows: column -> (lowest, highest) columns. They are drawn and listed with
# their column, not as parameters of their own
FIT_RANGES = {
    'OES_Ne': ('OES_Ne_lo', 'OES_Ne_hi'),
    'OES_Te': ('OES_Te_lo', 'OES_Te_hi'),
}

# Names shown for measured columns, in the lists and on the axes: column -> (name, unit). A column
# not here is named from its own name: 'RGA_N2_Torr' -> ('RGA N2', 'Torr')
LABELS = {
    'Gamma': ('Reflection coefficient Gamma', ''),
    'ForwardPower_W': ('Forward power', 'W'),
    'ReversePower_W': ('Reflected power', 'W'),
    'Langmuir_Vp_V': ('Plasma potential Vp', 'V'),
    'Langmuir_Vf_V': ('Floating potential Vf', 'V'),
    'Langmuir_Ne': ('Electron density ne', 'm⁻³'),
    'Langmuir_Te_eV': ('Electron temperature Te', 'eV'),
    'OES_Ne': ('OES electron density ne', 'm⁻³'),
    'OES_Te': ('OES electron temperature Te', 'eV'),
    'OES_Chi2': ('OES fit chi²/dof (about 1: good)', ''),
    'OES_Scale': ('OES fit scale factor', ''),
    'Pressure_Butterfly_mTorr': ('Pressure, butterfly gauge', 'mTorr'),
    'Pressure_TripleGauge_Torr': ('Pressure, triple gauge', 'Torr'),
    'ValvePosition_percent': ('Valve position', '%'),
    'THERM3_C': ('PA temperature THERM3', '°C'),
}

# Units at the end of a column name (after the last _) -> as shown
UNITS = {'V': 'V', 'eV': 'eV', 'W': 'W', 'mW': 'mW', 'A': 'A', 'mA': 'mA', 'uA': 'µA',
         'mTorr': 'mTorr', 'Torr': 'Torr', 'Pa': 'Pa', 'sccm': 'sccm', 'Hz': 'Hz', 'kHz': 'kHz',
         'MHz': 'MHz', 'GHz': 'GHz', 'C': '°C', 'K': 'K', 'percent': '%', 'Percent': '%', 'pct': '%',
         's': 's', 'ms': 'ms', 'us': 'µs', 'nm': 'nm'}

# Raw files: a column with the path of a file saved for each read -> (what the file is, columns
# marked on it with a dashed line). Any other *_File column is shown too, as '<prefix> file'.
# A file with Voltage... and Current... columns (amperes) is drawn as I-V sweeps in mA, any other
# as its columns against its first one (a spectrum: only the one with the background subtracted, if it has it)
RAW_FILES = {
    'Langmuir_File': ('Langmuir sweep', ['Langmuir_Vf_V', 'Langmuir_Vp_V']),
    'Spectrum_File': ('OES spectrum file', []),
    'Spectrum_Background_File': ('OES background file', []),
}

# Sizes
SIDEBAR_WIDTH = 450     # px
FONT_SIZE = 10          # pt: the window's text
TICK_SIZE = 12          # pt: the numbers on the graph's axes
AXIS_SIZE = 14          # pt: the axes' names
TITLE_SIZE = 16         # pt: the graph's title
NOTE_SIZE = 11.5        # pt: the subtitle, legend and hover box

# Dark colors (the dark steps of the chart palette): surfaces, text and lines
PAGE, SURFACE, RAISED = '#0b0b0b', '#191919', '#232323'     # window, panels and graph, fields
BORDER, EDGE = '#2c2c2c', '#3d3d3d'                         # panel borders, field borders
INK, INK_2, DIM = '#efefef', '#9c9c9c', '#6e6e6e'           # text, quieter text, no data
GRID, AXIS = '#303030', '#474747'
ACCENT, SELECTED = '#338ced', '#1757ac'
STOP_EMPTY, MAP_EMPTY = '#4a4a4a', '#4f4f4f'                # a slider stop / map square with no data
SERIES = ['#338ced', '#e76624', '#00a888', '#d28e05', '#e24d8b', '#0aac23', '#9887ef', '#eb6263']   # text values (gases), in order
RAMP = LinearSegmentedColormap.from_list(                    # numbers (power, pressure...): lighter = higher
    'Blues', ['#1757ac', '#2370cd', '#338ced', '#6aabf1', '#9dc8f7', '#cce3fd'])

STYLE = """
QMainWindow, QWidget#Central, QWidget#RawWindow { background: @PAGE; }
QScrollArea#Side { background: transparent; border: none; }
QScrollArea#Side > QWidget > QWidget { background: transparent; }
QGroupBox { font-weight: 600; color: @INK; background: @SURFACE; border: 1px solid @BORDER;
            border-radius: 8px; margin-top: 20px; padding: 12px 10px 10px 10px; }
QGroupBox::title { subcontrol-origin: margin; left: 12px; padding: 0 4px; color: @INK_2; }
QGroupBox QWidget { font-weight: normal; }
QLabel { color: @INK; background: transparent; }
QLabel#Caption { color: @INK_2; }
QLabel#Value { font-weight: 600; }
QLabel#Title { font-weight: 600; font-size: 13pt; }
QFrame#Panel { background: @SURFACE; border: 1px solid @BORDER; border-radius: 8px; }
QComboBox { background: @RAISED; color: @INK; border: 1px solid @EDGE; border-radius: 5px;
            padding: 3px 8px; }
QComboBox:hover { border-color: #5a5a5a; }
QComboBox:disabled { color: @DIM; }
QComboBox QAbstractItemView { background: @RAISED; color: @INK; border: 1px solid @EDGE;
                              selection-background-color: @SELECTED; selection-color: #ffffff; outline: 0; }
QPushButton { background: #262626; color: @INK; border: 1px solid @EDGE; border-radius: 5px;
              padding: 5px 14px; }
QPushButton:hover { background: #2e2e2e; border-color: #5a5a5a; }
QPushButton:pressed { background: @SURFACE; }
QToolButton { border: none; border-radius: 4px; padding: 2px; }
QToolButton:hover { background: #2e2e2e; }
QToolButton:checked { background: @SELECTED; }
QCheckBox { color: @INK; spacing: 8px; }
QCheckBox:disabled { color: @DIM; }
QCheckBox::indicator { width: 14px; height: 14px; border: 1px solid #5a5a5a; border-radius: 3px;
                       background: @RAISED; }
QCheckBox::indicator:hover { border-color: @INK_2; }
QCheckBox::indicator:checked { background: @ACCENT; border-color: @ACCENT; @CHECK }
QCheckBox::indicator:checked:hover { background: #4f9cf0; border-color: #4f9cf0; }
QCheckBox::indicator:disabled { background: @SURFACE; border-color: @EDGE; }
QCheckBox::indicator:checked:disabled { background: #24476f; border-color: #24476f; }
QTabWidget::pane { border: none; }
QTabBar::tab { background: transparent; color: @INK_2; padding: 7px 22px; border: none;
               border-bottom: 2px solid transparent; font-weight: 600; }
QTabBar::tab:selected { color: @INK; border-bottom: 2px solid @ACCENT; }
QTabBar::tab:hover { color: @INK; }
QTableWidget { background: @SURFACE; alternate-background-color: #1f1f1f; color: @INK;
               gridline-color: @BORDER; border: 1px solid @BORDER; selection-background-color: @SELECTED; }
QHeaderView::section { background: @RAISED; color: @INK_2; border: none; border-bottom: 1px solid @BORDER;
                       padding: 4px 8px; }
QTableCornerButton::section { background: @RAISED; border: none; }
QScrollArea#Map { background: @SURFACE; border: none; }
QScrollBar:vertical { background: transparent; width: 11px; margin: 2px; }
QScrollBar:horizontal { background: transparent; height: 11px; margin: 2px; }
QScrollBar::handle:vertical { background: @EDGE; border-radius: 3px; min-height: 30px; }
QScrollBar::handle:horizontal { background: @EDGE; border-radius: 3px; min-width: 30px; }
QScrollBar::handle:hover { background: #5a5a5a; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0px; height: 0px; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
QMenu { background: @RAISED; color: @INK; border: 1px solid @EDGE; padding: 4px; }
QMenu::item { padding: 6px 24px 6px 14px; border-radius: 4px; }
QMenu::item:selected { background: @SELECTED; color: #ffffff; }
QMenu::item:disabled { color: @INK_2; }
QMenu::separator { height: 1px; background: @EDGE; margin: 4px 8px; }
QToolTip { background: #262626; color: @INK; border: 1px solid @EDGE; padding: 5px; }
QSplitter::handle { background: @SURFACE; }
QToolBar { background: transparent; border: none; }
"""
for _Name, _Color in sorted({'PAGE': PAGE, 'SURFACE': SURFACE, 'RAISED': RAISED, 'BORDER': BORDER,
                             'EDGE': EDGE, 'INK_2': INK_2, 'INK': INK, 'DIM': DIM, 'ACCENT': ACCENT,
                             'SELECTED': SELECTED}.items(), key=lambda Item: -len(Item[0])):
    STYLE = STYLE.replace('@' + _Name, _Color)     # longest names first: @INK_2 before @INK
_TickFile = None


def StyleSheet():
    """STYLE, with the check boxes' white tick: a style sheet draws pictures only from files, so the tick
    is drawn once into the temp folder (the boxes still turn blue when on if that fails)."""
    global _TickFile
    if _TickFile is None:
        _TickFile = ''
        try:
            Pixmap = QtGui.QPixmap(32, 32)
            Pixmap.fill(Qt.transparent)
            Painter = QtGui.QPainter(Pixmap)
            Painter.setRenderHint(QtGui.QPainter.Antialiasing)
            Painter.setPen(QtGui.QPen(QtGui.QColor('#ffffff'), 4.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            Tick = QtGui.QPainterPath(QtCore.QPointF(7, 16.5))
            Tick.lineTo(13.5, 23)
            Tick.lineTo(25, 9)
            Painter.drawPath(Tick)
            Painter.end()
            File = pathlib.Path(tempfile.gettempdir()) / 'MasterDataViewer_tick.png'
            if Pixmap.save(str(File), 'PNG'):
                _TickFile = File.as_posix()
        except Exception:
            pass
    return STYLE.replace('@CHECK', f'image: url("{_TickFile}");' if _TickFile else '')


#%% Names, values and text
def NameAndUnit(Column):
    """(name, unit) of a column: from INPUTS or LABELS, else made from the column name,
    'RGA_N2_Torr' -> ('RGA N2', 'Torr'), 'Spectrum_MaxCounts' -> ('Spectrum Max Counts', '')."""
    if Column in INPUTS:
        return INPUTS[Column]
    if Column in LABELS:
        return LABELS[Column]
    Detector = re.fullmatch(r'\s*\d+:\s*(\w+)\s+DetScale\s*=\s*([\d.]+)\s+Attenuator\s*=\s*', Column)
    if Detector:   # a PA STAT line such as '0:    DRVR  DetScale =  7.00   Attenuator ='
        return f'{Detector[1]} attenuator (DetScale {Detector[2]})', ''
    ArgonLine = re.fullmatch(r'OES_sI_([\d.]+)nm', Column)
    if ArgonLine:  # a line's intensity on the fitted model's scale
        return f'Ar {ArgonLine[1]} nm line intensity (scaled)', 'photons m⁻³ s⁻¹'
    Gas = re.fullmatch(r'(\w+?)_Flow_sccm', Column)
    if Gas:        # an MFC's reading, e.g. Ar_Flow_sccm
        return f'{Gas[1]} flow, measured', 'sccm'
    Parts = Column.split('_')
    Unit = UNITS[Parts.pop()] if len(Parts) > 1 and Parts[-1] in UNITS else ''
    Name = ' '.join(re.sub(r'(?<=[a-z])(?=[A-Z])', ' ', Part) for Part in Parts)   # CamelCase -> Camel Case
    return ' '.join(Name.split()), Unit


def Label(Column):
    """'Plasma potential Vp (V)': a column's name with its unit."""
    Name, Unit = NameAndUnit(Column)
    return f'{Name} ({Unit})' if Unit else Name


def NameOf(Column):
    """A column's name without its unit, 'Plasma potential Vp'."""
    return NameAndUnit(Column)[0]


def ShortName(Column, Held=None):
    """A short name for an input: 'Pressure' for the pressure set point, the gas ('N2') for gas 2's
    share when Held says which gas it is."""
    Gas = (Held or {}).get('Gas2')
    if Column == 'Gas2_Percent' and isinstance(Gas, str) and Gas != 'none':
        return Gas
    return NameOf(Column).replace(' set point', '')


def Lowered(Text):
    """'frequency' from 'Frequency', but 'RGA N2' stays as it is."""
    return Text if Text[1:2].isupper() else Text[:1].lower() + Text[1:]


def AndList(Words):
    """'a, b and c'."""
    Words = list(Words)
    return ' and '.join(Words) if len(Words) < 3 else ', '.join(Words[:-1]) + ' and ' + Words[-1]


def NoneIfNan(Value):
    return None if Value is None or (not isinstance(Value, str) and pd.isna(Value)) else Value


def ValueText(Column, Value, Unit=False):
    """A value as shown: '70', 'Ar', 'none' (an empty cell); with Unit, '70 mTorr'."""
    Value = NoneIfNan(Value)
    if Value is None:
        return 'none'
    if isinstance(Value, str):
        return Value
    Shown = NameAndUnit(Column)[1] if Unit else ''
    return f'{Value:g} {Shown}' if Shown else f'{Value:g}'


def SettingText(Column, Value, Held):
    """An input's value with its unit, and gas 2's share with its gas: '70 mTorr', '0.4 % N2'."""
    Text = ValueText(Column, Value, Unit=True)
    Gas = Held.get('Gas2')
    if Column == 'Gas2_Percent' and NoneIfNan(Value) is not None and isinstance(Gas, str) and Gas != 'none':
        Text += f' {Gas}'
    return Text


def Same(A, B):
    """True when two values of an input are the same (None: an empty cell)."""
    A, B = NoneIfNan(A), NoneIfNan(B)
    return A is None and B is None or A is not None and B is not None and A == B


def IndexOf(Values, Value):
    """Where Value is in the list Values (None if it isn't there)."""
    return next((Index for Index, Each in enumerate(Values) if Same(Each, Value)), None)


def Matches(Column, Value):
    """True for the rows where Column (a Series) holds Value (None: an empty cell)."""
    return Column.isna() if NoneIfNan(Value) is None else Column == Value


def IsRun(Mode):
    """True when the Data list's pick is a run (its number) rather than 'latest', 'average', 'every'."""
    return isinstance(Mode, (int, np.integer)) and not isinstance(Mode, bool)


def Compact(Numbers):
    """'1–4, 7' for 1, 2, 3, 4, 7 (whole numbers; empty cells left out)."""
    Ranges = []
    for Number in sorted({int(n) for n in Numbers if pd.notna(n)}):
        if Ranges and Number == Ranges[-1][1] + 1:
            Ranges[-1][1] = Number
        else:
            Ranges.append([Number, Number])
    return ', '.join(f'{A}' if A == B else f'{A}–{B}' for A, B in Ranges)


def SweepText(Sweeps):
    """'sweep 5' or 'sweeps 1–48' ('' when there are no sweep numbers)."""
    Text = Compact(Sweeps)
    return '' if not Text else f'sweep {Text}' if Text.isdigit() else f'sweeps {Text}'


def GasText(Held):
    """'Ar + 0.4 % N2' from whichever of Gas1, Gas2 and Gas2_Percent are in Held."""
    Parts = [ValueText('Gas1', Held['Gas1'])] if 'Gas1' in Held else []
    if Held.get('Gas2') == 'none':
        return ' + '.join(Parts)
    Mix = [ValueText('Gas2_Percent', Held['Gas2_Percent'], Unit=True)] if 'Gas2_Percent' in Held else []
    if 'Gas2' in Held:
        Mix.append(ValueText('Gas2', Held['Gas2']))
    elif Mix:
        Mix.append('gas 2')
    if Mix:
        Parts.append(' '.join(Mix))
    return ' + '.join(Parts)


def ModeText(Mode, Runs):
    """What the Data list's pick is, as text: 'latest data', 'run Dec 08 13:05, sweeps 1–48'."""
    return ({'latest': 'latest data', 'average': 'average of all data', 'every': 'every read'}.get(Mode)
            or f'run {Runs.get(Mode, Mode)}')


def DiagnosticOf(Column):
    """(diagnostic, place in its list) of a measured column: the first DIAGNOSTICS entry with a
    pattern it matches, else the part of its name before the first _, else OTHER."""
    for Name, Patterns in DIAGNOSTICS.items():
        for Place, Pattern in enumerate(Patterns):
            if fnmatch.fnmatchcase(Column, Pattern):
                return Name, Place
    Prefix = Column.split('_')[0].strip()
    return (Prefix, 0) if '_' in Column and Prefix else (OTHER, 0)


def RawName(Column):
    """What a raw-file column's files are: 'Langmuir sweep', or 'Spectrum file' for Spectrum_File."""
    return RAW_FILES[Column][0] if Column in RAW_FILES else f'{Column.rsplit("_", 1)[0]} file'


def IsTrueFalse(Column):
    """True for a column of True/False with empty cells (e.g. Langmuir_Agreed): pandas reads it as
    text, but it would turn into 1 and 0."""
    Values = Column.dropna()
    return Column.dtype == object and len(Values) > 0 and Values.map(
        lambda Value: isinstance(Value, (bool, np.bool_)) or str(Value).strip() in ('True', 'False')).all()


def FileStamp(File):
    """(time modified, size) of File: it changes when the file is saved again."""
    Stat = pathlib.Path(File).stat()
    return Stat.st_mtime_ns, Stat.st_size


def FindFile(Saved, DataFile):
    """Where a file named in the data (e.g. a Langmuir sweep) is on this computer, or None. Paths
    are saved from the main folder (DataFrames/...); also tried: from the data file's folder, from
    the DataFrames folder on (a path saved on the lab computer), and <data folder>/<its folder>/<name>."""
    Path = pathlib.Path(str(Saved).strip())
    Tries = [MainFolder / Path, DataFile.parent / Path]
    Parts = Path.parts
    Tries += [MainFolder.joinpath(*Parts[Number:]) for Number, Part in enumerate(Parts) if Part.lower() == 'dataframes']
    if len(Parts) >= 2:
        Tries.append(DataFile.parent / Parts[-2] / Parts[-1])
    Tries.append(DataFile.parent / Path.name)
    return next((Try for Try in Tries if Try.is_file()), None)


def VoltageCurrentPairs(Table):
    """[(voltage column, current column)] of an I-V file (Voltage_Scan1_V, Current_Scan1, ...)."""
    Volts = [Column for Column in Table.columns if str(Column).lower().startswith('voltage')]
    Amps = [Column for Column in Table.columns if str(Column).lower().startswith('current')]
    return list(zip(Volts, Amps)) if Volts and len(Volts) == len(Amps) else []


def Blocks(Numbers):
    """(first, last) of each run of consecutive numbers: [1, 2, 3, 7] -> [(1, 3), (7, 7)]."""
    Found = []
    for Number in sorted(Numbers):
        if Found and Number == Found[-1][1] + 1:
            Found[-1][1] = Number
        else:
            Found.append([Number, Number])
    return [tuple(Block) for Block in Found]


#%% The data
class MasterData:
    """
    A data file, read and sorted out for the graphs.
        Data         the rows as read (measured columns as numbers), plus _When (when measured), _Run
                     (its run's number), _Sweep, _Read and _Visit (one measurement: a sweep of a run)
        Inputs       the input columns in the file; Numeric, the ones holding numbers
        Values       {input: its values, sorted}; None stands for an empty cell
        Groups       {diagnostic: [its measured columns]}, in the order of the Diagnostic list; a
                     comparison (COMPARISONS) has the first column of each pair measured
        Ranges       {column: (lowest, highest)}: the FIT_RANGES in the file
        Runs         {run number: name, e.g. 'Dec 08 13:05, sweeps 1–48'}
        FileColumns  the columns naming a raw file for each read (Langmuir_File, ...)
        HasTime      False when the file has no times: then the row order stands in for them
    """

    def __init__(self, File):
        self.File = pathlib.Path(File)
        Data = pd.read_csv(self.File, low_memory=False)
        Data.columns = [str(Column) for Column in Data.columns]
        self.Inputs = [Column for Column in INPUTS if Column in Data.columns]
        if not self.Inputs:
            raise ValueError(f'it has none of the input columns ({", ".join(INPUTS)})')
        # A row with nothing measured is left out: e.g. the last line cut short when the file is
        # read while an experiment is saving it (the next look reads it whole)
        Measured = [Column for Column in Data.columns if Column not in self.Inputs and Column not in BOOKKEEPING]
        if Measured:
            Data = Data[Data[Measured].notna().any(axis=1)].reset_index(drop=True)
        if Data.empty:
            raise ValueError('it has no rows yet')

        # Inputs and their values. A text input (a gas) left empty is 'none'
        self.Values, self.Numeric = {}, []
        for Column in self.Inputs:
            if pd.api.types.is_numeric_dtype(Data[Column]) and not pd.api.types.is_bool_dtype(Data[Column]):
                self.Numeric.append(Column)
                Values = sorted(float(Value) for Value in Data[Column].dropna().unique())
                self.Values[Column] = Values + ([None] if Data[Column].isna().any() else [])
            else:
                Data[Column] = Data[Column].fillna('none').astype(str).str.strip()
                self.Values[Column] = sorted(Data[Column].unique(), key=lambda Value: (Value == 'none', Value))

        # When each row was measured: its Time (a row without one gets its neighbour's), or the
        # row order when there are no times
        When = (pd.to_datetime(Data['Time'], errors='coerce') if 'Time' in Data.columns
                else pd.Series(pd.NaT, index=Data.index))
        self.HasTime = bool(When.notna().any())
        Data['_When'] = (When.ffill().bfill() if self.HasTime
                         else pd.Timestamp(2000, 1, 1) + pd.to_timedelta(np.arange(len(Data)), unit='s'))
        Data['_Sweep'] = pd.to_numeric(Data['Sweep'], errors='coerce') if 'Sweep' in Data.columns else np.nan
        Data['_Read'] = pd.to_numeric(Data['Read'], errors='coerce') if 'Read' in Data.columns else np.nan

        # Runs: the rows with the same RunID are one run, wherever they are in the file. Rows without
        # one (saved before RunIDs) are in the order they were saved, and a new run starts after a
        # break of more than RUN_GAP_MINUTES, a step back in time, the sweep number going down or a
        # row with a RunID
        ID = (Data['RunID'].astype('string').str.strip().fillna('').astype(str) if 'RunID' in Data.columns
              else pd.Series('', index=Data.index))
        Step = Data['_When'].diff()
        NewRun = ((Step > pd.Timedelta(minutes=RUN_GAP_MINUTES)) | (Step < pd.Timedelta(0))
                  | (Data['_Sweep'].diff() < 0) | (ID != ID.shift()))
        NewRun.iloc[0] = True
        Key = NewRun.cumsum().astype(str).where(ID == '', 'ID ' + ID)   # a run's key: its RunID, or its block
        Data['_Run'] = pd.Series(pd.factorize(Key)[0] + 1, index=Data.index)   # numbered in the order they start
        # One measurement of a setting: its reads in one sweep of a run (the whole run without sweeps)
        Data['_Visit'] = Data.groupby([Data['_Run'], Data['_Sweep'].fillna(-1)], sort=False).ngroup()

        # Measured columns, as numbers, sorted into diagnostics. Text (file paths) and True/False
        # columns, and columns with no number yet, are left out
        Groups = {}
        self.Ranges = {Column: Ends for Column, Ends in FIT_RANGES.items()
                       if all(Each in Data.columns for Each in (Column, *Ends))}
        Ends = {End for Pair in self.Ranges.values() for End in Pair}
        for Number, Column in enumerate(Data.columns):
            if Column in self.Inputs or Column in BOOKKEEPING or Column.startswith('_'):
                continue
            if pd.api.types.is_bool_dtype(Data[Column]) or IsTrueFalse(Data[Column]):
                continue
            Numbers = pd.to_numeric(Data[Column], errors='coerce')
            if Column in Ends:
                Data[Column] = Numbers
                continue
            if Numbers.notna().sum() == 0:
                continue
            Data[Column] = Numbers
            Diagnostic, Place = DiagnosticOf(Column)
            Groups.setdefault(Diagnostic, []).append((Place, Number, Column))
        Order = ([Name for Name in DIAGNOSTICS if Name in Groups]
                 + sorted(Name for Name in Groups if Name not in DIAGNOSTICS and Name != OTHER)
                 + ([OTHER] if OTHER in Groups else []))
        self.Groups = {Name: [Column for _, _, Column in sorted(Groups[Name])] for Name in Order}
        Measured = {Column for Columns in self.Groups.values() for Column in Columns}
        for Name, Pairs in COMPARISONS.items():
            Both = [Pair for Pair in Pairs if set(Pair) <= Measured]
            if Both:        # in the list right after the diagnostic it compares with
                Names = list(self.Groups)
                Names.insert(Names.index(DiagnosticOf(Both[0][1])[0]) + 1, Name)
                self.Groups[Name] = [First for First, _ in Both]
                self.Groups = {Each: self.Groups[Each] for Each in Names}
        self.FileColumns = [Column for Column in Data.columns if Column.endswith('_File') and Column not in self.Inputs]

        self.Runs = {}
        for Run, Rows in Data.groupby('_Run'):
            Name = f"{Rows['_When'].iloc[0]:%b %d %H:%M}" if self.HasTime else f'{Run}'
            Sweeps = SweepText(Rows['_Sweep'])
            self.Runs[int(Run)] = f'{Name}, {Sweeps}' if Sweeps else Name
        self.Data = Data

    def Rows(self, Y, X, Curve, Held, Mode, Free=None):
        """The rows with a Y value and every input but X, Curve and Free at its value in Held
        (and only that run's rows when Mode is a run)."""
        Data = self.Data
        Keep = Data[Y].notna() & Data[X].notna()
        for Column in self.Inputs:
            if Column not in (X, Curve, Free):
                Keep &= Matches(Data[Column], Held.get(Column))
        if IsRun(Mode):
            Keep &= Data['_Run'] == Mode
        return Data[Keep]

    def Points(self, Y, X, Curve, Held, Mode):
        """
        The graph's points, as SimpleNamespace(Points, Rows, Repeated):
            Points    one row per point: X, Curve (if any), Mean, Std, Reads, Sweeps (text), When
                      (newest read) and Runs (text); with Mode 'every' also Sweep, Read and _Row
                      (its row in Rows); for a Y in Ranges also Low and High (the mean of its reads')
            Rows      the rows they come from
            Repeated  how many of the points were measured more than once
        Mode
            'latest'  each point from its newest measurement with a Y value: the mean of its reads
            'average' each point the mean of all its reads, from every measurement
            'every'   every read its own point
            a run     as 'latest', from that run's rows only
        """
        Rows = self.Rows(Y, X, Curve, Held, Mode)
        Keys = [X] + ([Curve] if Curve else [])
        if Mode == 'every':
            Points = Rows[Keys].copy()
            Points['Mean'], Points['Std'], Points['Reads'] = Rows[Y], np.nan, 1
            Points['Sweep'], Points['Read'], Points['When'] = Rows['_Sweep'], Rows['_Read'], Rows['_When']
            Points['Runs'] = Rows['_Run'].map(self.Runs)
            Points['_Row'] = Rows.index
            if Y in self.Ranges:
                Points['Low'], Points['High'] = (Rows[End] for End in self.Ranges[Y])
            Points = Points.sort_values(Keys + ['When'], kind='stable').reset_index(drop=True)
            return SimpleNamespace(Points=Points, Rows=Rows, Repeated=0)

        Repeated = 0
        if not Rows.empty:
            Visits = Rows.groupby(Keys, dropna=False)['_Visit'].transform('nunique')
            Repeated = len(Rows.loc[Visits > 1, Keys].drop_duplicates())
            if Mode != 'average':   # keep each point's newest measurement: the one read last
                End = Rows.groupby(Keys + ['_Visit'], dropna=False)['_When'].transform('max')
                Newest = End.groupby([Rows[Key] for Key in Keys], dropna=False).transform('max')
                Rows = Rows[End == Newest]
        Groups = Rows.groupby(Keys, dropna=False)
        Points = Groups[Y].agg(Mean='mean', Std='std', Reads='count')
        if Y in self.Ranges:
            Points['Low'], Points['High'] = (Groups[End].mean() for End in self.Ranges[Y])
        Points['Sweeps'] = Groups['_Sweep'].agg(SweepText)
        Points['When'] = Groups['_When'].max()
        Points['Runs'] = Groups['_Run'].agg(lambda Runs: '; '.join(self.Runs[Run] for Run in sorted(set(Runs))))
        return SimpleNamespace(Points=Points.reset_index(), Rows=Rows, Repeated=Repeated)

    def ValuesWithData(self, Column, Y, X, Curve, Held, Mode):
        """The values of the input Column that give Y data with every other input as in Held."""
        Values = self.Rows(Y, X, Curve, Held, Mode, Free=Column)[Column]
        return set(Values.dropna().unique()) | ({None} if Values.isna().any() else set())

    def RunsWithData(self, Y, X, Curve, Held):
        """The runs with Y data at the inputs in Held."""
        return {int(Run) for Run in self.Rows(Y, X, Curve, Held, 'latest')['_Run'].unique()}

    def BestSettings(self, Y, X, Curve, Mode, Other=None):
        """Values for every input but X and Curve where Y (and Other, if given, in the same reads) has
        the most points (then the newest data): {input: value}. None if there is no such data at all
        (in Mode's run)."""
        Data = self.Data
        Keep = Data[Y].notna() & Data[X].notna()
        if Other:
            Keep &= Data[Other].notna()
        if IsRun(Mode):
            Keep &= Data['_Run'] == Mode
        Rows = Data[Keep]
        Held = [Column for Column in self.Inputs if Column not in (X, Curve)]
        if Rows.empty or not Held:
            return None if Rows.empty else {}
        Keys = [X] + ([Curve] if Curve else [])
        Rows = Rows.assign(_Point=Rows.groupby(Keys, dropna=False).ngroup())
        Groups = Rows.groupby(Held, dropna=False)
        Score = pd.DataFrame({'Points': Groups['_Point'].nunique(), 'Newest': Groups['_When'].max()})
        Best = Score.sort_values(['Points', 'Newest'], ascending=False).index[0]
        Best = Best if isinstance(Best, tuple) else (Best,)
        return {Column: NoneIfNan(Value) for Column, Value in zip(Held, Best)}

    def Coverage(self, Y, X, Curve, Held, Mode, Hidden=(), Most=60000):
        """
        What has been measured, for the data map: SimpleNamespace of
            Columns    X's values: the map's columns
            RowInputs  the inputs that make the rows, outer first: every number input but X with
                       more than one value, then Curve (innermost)
            Rows       every combination of their values in the file (tuples)
            Fixed      {input: value} the same for every row: gases as held in Held (they are not
                       mixed), inputs with one value, and inputs held because the map would have
                       more than Most squares (Limited)
            Taken      {(row number, column number): SimpleNamespace(Reads, Visits, When, Sweeps)}
                       for the settings where Y was measured (in Mode's run, if it is one)
            OnGraph    the row numbers drawn on the graph (curves in Hidden left out)
        """
        Data = self.Data
        Scope = pd.Series(True, index=Data.index)
        Fixed, Limited = {}, []
        for Column in self.Inputs:
            if Column not in self.Numeric and Column not in (X, Curve):
                Fixed[Column] = Held.get(Column)
                Scope &= Matches(Data[Column], Held.get(Column))

        def Present(Column):
            In = Data.loc[Scope, Column]
            return [Value for Value in self.Values[Column] if Matches(In, Value).any()]

        RowInputs = [Column for Column in self.Numeric if Column not in (X, Curve) and len(Present(Column)) > 1]
        if Curve:
            RowInputs.append(Curve)
        while len(RowInputs) > 1 and np.prod([len(Present(Column)) for Column in RowInputs]) * len(Present(X)) > Most:
            Column = RowInputs.pop(0)       # too many squares: the outermost input holds its value
            Limited.append(Column)
            Scope &= Matches(Data[Column], Held.get(Column))
        for Column in self.Numeric:
            if Column not in (X, Curve) and Column not in RowInputs:
                Values = Present(Column)
                if Column in Limited:
                    Fixed[Column] = Held.get(Column)
                elif len(Values) == 1:
                    Fixed[Column] = Values[0]

        Columns = Present(X)
        Rows = list(itertools.product(*[Present(Column) for Column in RowInputs]))
        RowNumber = {Row: Number for Number, Row in enumerate(Rows)}
        ColumnNumber = {Value: Number for Number, Value in enumerate(Columns)}
        Measured = Data[Scope & Data[Y].notna()]
        if IsRun(Mode):
            Measured = Measured[Measured['_Run'] == Mode]
        Taken = {}
        if not Measured.empty and Columns:
            Groups = Measured.groupby(RowInputs + [X], dropna=False)
            Stats = pd.DataFrame({'Reads': Groups[Y].count(), 'Visits': Groups['_Visit'].nunique(),
                                  'When': Groups['_When'].max(), 'Sweeps': Groups['_Sweep'].agg(SweepText)})
            for Key, Stat in Stats.iterrows():
                Key = tuple(NoneIfNan(Value) for Value in (Key if isinstance(Key, tuple) else (Key,)))
                Row, Column = RowNumber.get(Key[:-1]), ColumnNumber.get(Key[-1])
                if Row is not None and Column is not None:
                    Taken[(Row, Column)] = SimpleNamespace(Reads=int(Stat['Reads']), Visits=int(Stat['Visits']),
                                                           When=Stat['When'], Sweeps=Stat['Sweeps'])
        OnGraph = set()
        if all(Same(Held.get(Column), Value) for Column, Value in Fixed.items()):
            for Number, Row in enumerate(Rows):
                Free = [(Column, Value) for Column, Value in zip(RowInputs, Row) if Column != Curve]
                if all(Same(Held.get(Column), Value) for Column, Value in Free) and not (Curve and Row[-1] in Hidden):
                    OnGraph.add(Number)
        return SimpleNamespace(Y=Y, X=X, Curve=Curve, Columns=Columns, RowInputs=RowInputs, Rows=Rows,
                               Fixed=Fixed, Limited=Limited, Taken=Taken, OnGraph=OnGraph, HasTime=self.HasTime)


#%% Small pieces of the window
MISSING = object()      # 'no curve here' (None is a curve's value: an empty cell)


def RunApp(App):
    return (App.exec if hasattr(App, 'exec') else App.exec_)()


def Popup(Menu, Where):
    """Show a menu at Where (a point on the screen) and wait for the pick."""
    return (Menu.exec if hasattr(Menu, 'exec') else Menu.exec_)(Where)


def ShowMessage(Parent, Text, Title='Data viewer', Kind='Information'):
    """A message box in the window's dark colors (a box of its own takes the style sheet, not the palette)."""
    Box = QtWidgets.QMessageBox(getattr(QtWidgets.QMessageBox, Kind), Title, Text, QtWidgets.QMessageBox.Ok, Parent)
    if Parent is not None:
        Box.setPalette(Parent.palette())
        Box.setFont(Parent.font())
    return (Box.exec if hasattr(Box, 'exec') else Box.exec_)()


def Call(Function, *Arguments):
    """A slot calling Function(*Arguments), whatever the signal sends with it."""
    return lambda *_: Function(*Arguments)


def Align(*Flags):
    """Qt alignment flags as one number, for QPainter.drawText."""
    Value = 0
    for Flag in Flags:
        Value |= int(Flag)
    return Value


def TextWidth(Metrics, Text):
    return Metrics.horizontalAdvance(Text) if hasattr(Metrics, 'horizontalAdvance') else Metrics.width(Text)


def EventPos(Event):
    """Where a Qt mouse event happened in its widget (Qt 5 and 6)."""
    return Event.position() if hasattr(Event, 'position') else QtCore.QPointF(Event.pos())


def DarkPalette():
    """The window's colors, for the widgets the style sheet leaves to the palette."""
    Palette = QtGui.QPalette()
    Roles = {'Window': SURFACE, 'WindowText': INK, 'Base': RAISED, 'AlternateBase': '#1f1f1f', 'Text': INK,
             'Button': '#262626', 'ButtonText': INK, 'BrightText': '#ffffff', 'Highlight': SELECTED,
             'HighlightedText': '#ffffff', 'ToolTipBase': '#262626', 'ToolTipText': INK, 'Link': ACCENT,
             'Light': '#3a3a3a', 'Midlight': '#2e2e2e', 'Mid': '#262626', 'Dark': '#111111', 'Shadow': '#000000',
             'PlaceholderText': INK_2}
    for Role, Color in Roles.items():
        if hasattr(QtGui.QPalette, Role):
            Palette.setColor(getattr(QtGui.QPalette, Role), QtGui.QColor(Color))
    for Role in ('WindowText', 'Text', 'ButtonText'):
        Palette.setColor(QtGui.QPalette.Disabled, getattr(QtGui.QPalette, Role), QtGui.QColor(DIM))
    return Palette


def ArrowIcon(Left):
    """A small triangle pointing left or right: grey, white under the mouse, dim when it can't be used."""
    Icon = QtGui.QIcon()
    for Color, Mode in ((INK_2, QtGui.QIcon.Normal), (INK, QtGui.QIcon.Active), (STOP_EMPTY, QtGui.QIcon.Disabled)):
        Pixmap = QtGui.QPixmap(24, 24)      # drawn at twice the size shown, for sharp edges
        Pixmap.fill(Qt.transparent)
        Painter = QtGui.QPainter(Pixmap)
        Painter.setRenderHint(QtGui.QPainter.Antialiasing)
        Painter.setPen(Qt.NoPen)
        Painter.setBrush(QtGui.QColor(Color))
        Points = [(17, 4), (6, 12), (17, 20)] if Left else [(7, 4), (18, 12), (7, 20)]
        Painter.drawPolygon(QtGui.QPolygonF([QtCore.QPointF(x, y) for x, y in Points]))
        Painter.end()
        Icon.addPixmap(Pixmap, Mode)
    return Icon


def ArrowButton(Left, Tip):
    Button = QtWidgets.QToolButton(autoRaise=True, toolTip=Tip)
    Button.setIcon(ArrowIcon(Left))
    Button.setIconSize(QtCore.QSize(12, 12))
    Button.setFixedSize(24, 24)
    return Button


def IconPicture(Size=256):
    """The viewer's icon: a blue line graph on a dark square (BuildViewerExe.py makes it the .exe's too)."""
    Pixmap = QtGui.QPixmap(Size, Size)
    Pixmap.fill(Qt.transparent)
    Painter = QtGui.QPainter(Pixmap)
    Painter.setRenderHint(QtGui.QPainter.Antialiasing)
    Painter.scale(Size / 256, Size / 256)       # drawn on a 256 x 256 square
    Painter.setPen(Qt.NoPen)
    Painter.setBrush(QtGui.QColor(RAISED))
    Painter.drawRoundedRect(QtCore.QRectF(8, 8, 240, 240), 52, 52)
    Painter.setPen(QtGui.QPen(QtGui.QColor(INK_2), 16, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    Painter.drawPolyline(QtGui.QPolygonF([QtCore.QPointF(58, 50), QtCore.QPointF(58, 198), QtCore.QPointF(206, 198)]))
    Points = [QtCore.QPointF(x, y) for x, y in ((86, 162), (120, 110), (152, 138), (194, 66))]
    Painter.setPen(QtGui.QPen(QtGui.QColor(ACCENT), 20, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    Painter.drawPolyline(QtGui.QPolygonF(Points))
    Painter.setPen(Qt.NoPen)
    Painter.setBrush(QtGui.QColor(INK))
    for Point in Points:
        Painter.drawEllipse(Point, 14, 14)
    Painter.end()
    return Pixmap


def AppIcon():
    return QtGui.QIcon(IconPicture())


def StyleAxes(Ax):
    """Dark axes: no box, quiet grid, big tick labels."""
    Ax.set_facecolor(SURFACE)
    for Side in ('top', 'right'):
        Ax.spines[Side].set_visible(False)
    for Side in ('left', 'bottom'):
        Ax.spines[Side].set_color(AXIS)
    Ax.tick_params(color=AXIS, labelcolor=INK_2, labelsize=TICK_SIZE, length=4, width=1)
    Ax.grid(True, color=GRID, lw=0.8)
    Ax.set_axisbelow(True)
    Ax.ticklabel_format(useOffset=False, useMathText=True)   # 0.684, not 0.004 + 0.68


def EmptyAxes(Ax, Text):
    """No graph: the axes cleared and Text in their middle."""
    Ax.set_xticks([])
    Ax.set_yticks([])
    for Spine in Ax.spines.values():
        Spine.set_visible(False)
    Text = '\n'.join(textwrap.fill(Line, 80) for Line in Text.split('\n'))
    Ax.text(0.5, 0.5, Text, transform=Ax.transAxes, ha='center', va='center', color=INK_2, fontsize=13)


def LegendHandles(Legend):
    return getattr(Legend, 'legend_handles', None) or getattr(Legend, 'legendHandles', [])


def DrawSquare(Painter, Box, Kind):
    """A square of the data map in the cell Box: 'taken' filled, 'again' filled with a dot (measured
    more than once), 'empty' an outline."""
    Inner = Box.adjusted(1.5, 1.5, -1.5, -1.5)
    Painter.save()
    if Kind == 'empty':
        Painter.setPen(QtGui.QPen(QtGui.QColor(MAP_EMPTY), 1))
        Painter.setBrush(Qt.NoBrush)
        Painter.drawRoundedRect(Inner.adjusted(0.5, 0.5, -0.5, -0.5), 3, 3)
    else:
        Painter.setPen(Qt.NoPen)
        Painter.setBrush(QtGui.QColor(ACCENT))
        Painter.drawRoundedRect(Inner, 3, 3)
        if Kind == 'again':
            Painter.setBrush(QtGui.QColor(SURFACE))
            Painter.drawEllipse(Inner.center(), 2.8, 2.8)
    Painter.restore()


class Canvas(FigureCanvasQTAgg):
    """A graph's canvas. While the window is first laid out it is too small for the graph for a
    moment; matplotlib's warning about that is not printed."""

    def draw(self):
        with warnings.catch_warnings():
            warnings.filterwarnings('ignore', message='constrained_layout not applied')
            super().draw()


class ValueSlider(QtWidgets.QWidget):
    """
    A slider over a list of values: one stop per value, evenly spaced, and the handle on the value
    held. Drag it or click a stop, or turn the mouse wheel or press the arrow keys over it. Stops of
    values with no data (with the other inputs as they are) are dim, and the handle is hollow on
    one. When the input is on the x-axis or drawn as curves (Whole), the whole track lights up and
    the handle goes: every value is on the graph.
    Moved(index) is sent when the user moves it (not when the program does).
    """
    Moved = Signal(int)

    def __init__(self, Unit=''):
        super().__init__()
        self.Unit = Unit
        self.Texts, self.HasData, self.Index, self.Whole = [], [], 0, False
        self.Dragging, self.Wheel, self.Hovered = False, 0, None
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(True)
        self.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)

    def sizeHint(self):
        return QtCore.QSize(260, int(self.Small()[1].height()) + 30)

    def minimumSizeHint(self):
        return QtCore.QSize(120, int(self.Small()[1].height()) + 30)

    def Small(self):
        """The font of the values under the stops, a bit smaller than the window's, and its metrics."""
        Font = QtGui.QFont(self.font())
        if Font.pointSizeF() > 0:
            Font.setPointSizeF(Font.pointSizeF() * 0.92)
        return Font, QtGui.QFontMetricsF(Font)

    def SetValues(self, Texts, Index):
        self.Texts = list(Texts)
        self.HasData = [True] * len(self.Texts)
        self.Index = min(max(int(Index), 0), max(len(self.Texts) - 1, 0))
        self.update()

    def SetIndex(self, Index):
        if self.Texts:
            self.Index = min(max(int(Index), 0), len(self.Texts) - 1)
            self.update()

    def SetHasData(self, HasData):
        self.HasData = list(HasData)
        self.update()

    def SetWhole(self, Whole):
        if Whole != self.Whole:
            self.Whole = Whole
            self.setFocusPolicy(Qt.NoFocus if Whole else Qt.StrongFocus)
            self.update()

    def MoveTo(self, Index):
        """Move the handle to Index (kept on the slider), and say so if it moved."""
        if self.Whole or not self.Texts:
            return
        Index = min(max(int(Index), 0), len(self.Texts) - 1)
        if Index != self.Index:
            self.Index = Index
            self.update()
            self.Moved.emit(Index)

    def Stops(self):
        """x of each stop (evenly spaced, with room for the end values) and y of the track."""
        Metrics = self.Small()[1]
        if not self.Texts:
            return [], 12.0
        Left = max(10.0, TextWidth(Metrics, self.Texts[0]) / 2 + 2)
        Right = self.width() - max(10.0, TextWidth(Metrics, self.Texts[-1]) / 2 + 2)
        if len(self.Texts) == 1:
            return [(Left + Right) / 2], 12.0
        Count = len(self.Texts) - 1
        return [Left + (Right - Left) * Number / Count for Number in range(Count + 1)], 12.0

    def Written(self, Stops, Metrics):
        """The stops with their value written under them: every k-th (as many as fit), the last,
        and the value held if it fits too."""
        N = len(self.Texts)
        Widths = [TextWidth(Metrics, Text) for Text in self.Texts]

        def Apart(A, B):
            return Stops[A] + Widths[A] / 2 + 6 <= Stops[B] - Widths[B] / 2

        for Step in range(1, N + 1):
            Shown = list(range(0, N, Step))
            if Shown[-1] != N - 1:
                if len(Shown) > 1 and not Apart(Shown[-1], N - 1):
                    Shown.pop()
                Shown.append(N - 1)
            if all(Apart(A, B) for A, B in zip(Shown, Shown[1:])):
                break
        if not self.Whole and self.Index not in Shown:
            if all(Apart(A, self.Index) if A < self.Index else Apart(self.Index, A) for A in Shown):
                Shown.append(self.Index)
        return Shown

    def paintEvent(self, Event):
        if not self.Texts:
            return
        Painter = QtGui.QPainter(self)
        Painter.setRenderHint(QtGui.QPainter.Antialiasing)
        Stops, y = self.Stops()
        Font, Metrics = self.Small()
        Track = QtGui.QPen(QtGui.QColor(ACCENT if self.Whole else EDGE), 4)
        Track.setCapStyle(Qt.RoundCap)
        Painter.setPen(Track)
        Painter.drawLine(QtCore.QPointF(Stops[0], y), QtCore.QPointF(Stops[-1], y))
        Painter.setPen(Qt.NoPen)
        for Number, x in enumerate(Stops):
            Color = '#cce3fd' if self.Whole else INK_2 if self.HasData[Number] else STOP_EMPTY
            Painter.setBrush(QtGui.QColor(Color))
            Painter.drawEllipse(QtCore.QPointF(x, y), 3.2, 3.2)
        if not self.Whole:
            Middle = QtCore.QPointF(Stops[self.Index], y)
            if self.hasFocus():
                Painter.setBrush(QtGui.QColor(51, 140, 237, 70))
                Painter.drawEllipse(Middle, 12.5, 12.5)
            Painter.setBrush(QtGui.QColor(SURFACE))
            Painter.drawEllipse(Middle, 9.5, 9.5)
            if self.HasData[self.Index]:
                Painter.setBrush(QtGui.QColor(ACCENT))
                Painter.drawEllipse(Middle, 7.5, 7.5)
            else:   # no data at this value: a hollow handle
                Painter.setPen(QtGui.QPen(QtGui.QColor(ACCENT), 2.4))
                Painter.setBrush(Qt.NoBrush)
                Painter.drawEllipse(Middle, 6.3, 6.3)
        Painter.setFont(Font)
        for Number in self.Written(Stops, Metrics):
            Held = Number == self.Index and not self.Whole
            Painter.setPen(QtGui.QColor(INK if Held else INK_2 if self.Whole or self.HasData[Number] else DIM))
            Width = TextWidth(Metrics, self.Texts[Number])
            Painter.drawText(QtCore.QRectF(Stops[Number] - Width / 2 - 3, y + 11, Width + 6, Metrics.height() + 2),
                             Align(Qt.AlignCenter), self.Texts[Number])

    def Nearest(self, x):
        return int(np.argmin(np.abs(np.asarray(self.Stops()[0]) - x)))

    def StopText(self, Number):
        Text = f'{self.Texts[Number]} {self.Unit}'.strip()
        if not self.Whole and not self.HasData[Number]:
            Text += '\nNo data with the other inputs as they are'
        return Text

    def mousePressEvent(self, Event):
        if self.Whole or not self.Texts or Event.button() != Qt.LeftButton:
            return super().mousePressEvent(Event)
        self.Dragging = True
        self.MoveTo(self.Nearest(EventPos(Event).x()))

    def mouseMoveEvent(self, Event):
        Pos = EventPos(Event)
        if self.Dragging:
            self.MoveTo(self.Nearest(Pos.x()))
            return
        if not self.Texts:
            return
        Stops, y = self.Stops()
        Number = self.Nearest(Pos.x())
        if abs(Stops[Number] - Pos.x()) > 9 or abs(Pos.y() - y) > 15:
            if self.Hovered is not None:
                self.Hovered = None
                QtWidgets.QToolTip.hideText()
        elif Number != self.Hovered:
            self.Hovered = Number
            QtWidgets.QToolTip.showText(self.mapToGlobal(Pos.toPoint()), self.StopText(Number), self)

    def mouseReleaseEvent(self, Event):
        self.Dragging = False
        super().mouseReleaseEvent(Event)

    def leaveEvent(self, Event):
        self.Hovered = None
        super().leaveEvent(Event)

    def wheelEvent(self, Event):
        if self.Whole or not self.Texts:
            return Event.ignore()
        Delta = Event.angleDelta()
        self.Wheel += Delta.y() or Delta.x()
        while abs(self.Wheel) >= 120:
            Step = 1 if self.Wheel > 0 else -1
            self.Wheel -= 120 * Step
            self.MoveTo(self.Index + Step)
        Event.accept()

    def keyPressEvent(self, Event):
        Key = Event.key()
        if Key in (Qt.Key_Left, Qt.Key_Down):
            self.MoveTo(self.Index - 1)
        elif Key in (Qt.Key_Right, Qt.Key_Up):
            self.MoveTo(self.Index + 1)
        elif Key == Qt.Key_Home:
            self.MoveTo(0)
        elif Key == Qt.Key_End:
            self.MoveTo(len(self.Texts) - 1)
        else:
            super().keyPressEvent(Event)

    def focusInEvent(self, Event):
        self.update()
        super().focusInEvent(Event)

    def focusOutEvent(self, Event):
        self.update()
        super().focusOutEvent(Event)


class InputRow:
    """
    An input parameter in the sidebar: its name, ◀ ▶ to step through its values, and a slider (an
    input in SLIDERS) or a drop-down list of them. The window's InputChanged(column) is called when
    the user picks a value.
    """

    def __init__(self, Window, Column):
        self.Window, self.Column = Window, Column
        self.IsSlider = Column in SLIDERS
        self.Shown = None           # the role shown, to restyle only when it changes
        self.Widget = QtWidgets.QWidget()
        self.Back = ArrowButton(True, 'Previous value')
        self.Forward = ArrowButton(False, 'Next value')
        self.Back.clicked.connect(Call(self.Step, -1))
        self.Forward.clicked.connect(Call(self.Step, 1))
        self.Role = QtWidgets.QLabel(objectName='Caption')
        Picked = Call(Window.InputChanged, Column)
        if self.IsSlider:
            self.Name = QtWidgets.QLabel(NameOf(Column))
            self.Readout = QtWidgets.QLabel(objectName='Value')
            self.Readout.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            self.Control = ValueSlider(NameAndUnit(Column)[1])
            self.Control.Moved.connect(Picked)
            Grid = QtWidgets.QGridLayout(self.Widget)
            Grid.setContentsMargins(0, 0, 0, 0)
            Grid.setHorizontalSpacing(2)
            Grid.setVerticalSpacing(1)
            Grid.addWidget(self.Name, 0, 0, 1, 2)
            Grid.addWidget(self.Readout, 0, 2, 1, 2)
            Grid.addWidget(self.Back, 1, 0, Qt.AlignTop)
            Grid.addWidget(self.Control, 1, 1, 1, 2)
            Grid.addWidget(self.Forward, 1, 3, Qt.AlignTop)
            Grid.setColumnStretch(1, 1)
            Grid.setColumnStretch(2, 1)
        else:
            self.Name = QtWidgets.QLabel(Label(Column))
            self.Name.setMinimumWidth(96)
            self.Readout = None
            self.Control = Window.List(Picked)
            Row = QtWidgets.QHBoxLayout(self.Widget)
            Row.setContentsMargins(0, 0, 0, 0)
            Row.setSpacing(2)
            Row.addWidget(self.Name)
            Row.addSpacing(6)
            Row.addWidget(self.Back)
            Row.addWidget(self.Control, 1)
            Row.addWidget(self.Forward)
            Row.addWidget(self.Role, 1)
            self.Role.hide()

    def SetValues(self, Values, Index):
        Texts = [ValueText(self.Column, Value) for Value in Values]
        if self.IsSlider:
            self.Control.SetValues(Texts, Index)
        else:
            self.Window.Fill(self.Control, [(Text, Number, '') for Number, Text in enumerate(Texts)], Index)

    def Index(self):
        return self.Control.Index if self.IsSlider else self.Control.currentData()

    def Count(self):
        return len(self.Control.Texts) if self.IsSlider else self.Control.count()

    def SetIndex(self, Index):
        """Show the value number Index, without calling InputChanged."""
        if self.IsSlider:
            self.Control.SetIndex(Index)
            return
        self.Window.Filling = True
        try:
            self.Control.setCurrentIndex(Index)
        finally:
            self.Window.Filling = False

    def Step(self, By):
        if self.IsSlider:
            self.Control.MoveTo(self.Control.Index + By)
        elif 0 <= self.Control.currentIndex() + By < self.Control.count():
            self.Control.setCurrentIndex(self.Control.currentIndex() + By)

    def Mark(self, Present, Role, HasData, Held):
        """Show the row if the file has the input, its role ('on the x-axis', 'a curve for each
        value' or ''), which values have data (a flag per value; None leaves them as they are) and
        the value held."""
        self.Widget.setVisible(Present)
        if not Present:
            return
        if self.IsSlider:
            self.Control.SetWhole(bool(Role))
            if HasData is not None:
                self.Control.SetHasData(HasData)
            self.Readout.setText(Role or ValueText(self.Column, Held, Unit=True))
            if Role != self.Shown:
                self.Readout.setStyleSheet(f'color: {INK_2}; font-weight: normal;' if Role else '')
        else:
            self.Role.setText(Role)
            self.Role.setVisible(bool(Role))
            for Widget in (self.Back, self.Control, self.Forward):
                Widget.setVisible(not Role)
            if HasData is not None:
                Model = self.Control.model()
                for Number, Has in enumerate(HasData):
                    Item = Model.item(Number)
                    if Item is not None:
                        Item.setForeground(QtGui.QBrush(QtGui.QColor(INK if Has else DIM)))
                        Item.setToolTip('' if Has else 'No data with the other inputs as they are')
        self.Shown = Role
        Index = self.Index()
        self.Back.setEnabled(not Role and Index is not None and Index > 0)
        self.Forward.setEnabled(not Role and Index is not None and Index < self.Count() - 1)


class MapKey(QtWidgets.QWidget):
    """The data map's key: what its squares and frames mean."""
    ENTRIES = [('taken', 'measured'), ('empty', 'still to measure'), ('again', 'measured more than once'),
               ('frame', 'on the graph')]

    def __init__(self):
        super().__init__()
        self.setSizePolicy(QtWidgets.QSizePolicy.Fixed, QtWidgets.QSizePolicy.Fixed)

    def sizeHint(self):
        Metrics = QtGui.QFontMetricsF(self.font())
        Width = sum(22 + 7 + TextWidth(Metrics, Text) + 20 for _, Text in self.ENTRIES)
        return QtCore.QSize(int(Width), int(max(26, Metrics.height() + 8)))

    def paintEvent(self, Event):
        Painter = QtGui.QPainter(self)
        Painter.setRenderHint(QtGui.QPainter.Antialiasing)
        Metrics = QtGui.QFontMetricsF(self.font())
        x, Height = 0.0, self.height()
        for Kind, Text in self.ENTRIES:
            Box = QtCore.QRectF(x, (Height - 22) / 2, 22, 22)
            if Kind == 'frame':
                DrawSquare(Painter, Box.adjusted(3, 3, -3, -3), 'taken')
                Painter.setPen(QtGui.QPen(QtGui.QColor(INK), 1.6))
                Painter.setBrush(Qt.NoBrush)
                Painter.drawRoundedRect(Box.adjusted(0.8, 0.8, -0.8, -0.8), 5, 5)
            else:
                DrawSquare(Painter, Box, Kind)
            Painter.setPen(QtGui.QColor(INK_2))
            Width = TextWidth(Metrics, Text)
            Painter.drawText(QtCore.QRectF(x + 29, 0, Width + 4, Height), Align(Qt.AlignLeft, Qt.AlignVCenter), Text)
            x += 22 + 7 + Width + 20


class CoverageMap(QtWidgets.QWidget):
    """
    The data map: a square for each setting, filled where the graph's parameter has been measured.
    Columns are the x-axis values; rows every combination of the other inputs' values (outer
    first, the curves' input innermost), their labels written where they change. The rows on the
    graph are framed. Hover over a square for what was measured there; a click on a row calls
    Clicked(row number, False), a double-click Clicked(row number, True).
    """
    CELL_H, MIN_W, MAX_W, PAD = 22, 22, 58, 12

    def __init__(self, Clicked):
        super().__init__()
        self.Clicked = Clicked
        self.Cover, self.Message, self.Hovered, self.Places = None, '', None, None
        self.setMouseTracking(True)

    def SetCoverage(self, Cover, Message=''):
        """Show Cover (MasterData.Coverage with the texts added), or Message when it is None."""
        self.Cover, self.Message, self.Hovered = Cover, Message, None
        self.Arrange()
        self.update()

    def Fonts(self):
        Bold = QtGui.QFont(self.font())
        Bold.setBold(True)
        return self.font(), Bold, QtGui.QFontMetricsF(self.font()), QtGui.QFontMetricsF(Bold)

    def Arrange(self):
        """Where everything goes at the widget's width; asks for the room it needs."""
        Cover = self.Cover
        if Cover is None:
            self.Places = None
            self.setMinimumSize(0, 0)
            return
        _, _, Metrics, BoldMetrics = self.Fonts()
        Line = Metrics.height()
        Widths = [max([TextWidth(Metrics, Head)] + [TextWidth(BoldMetrics, Texts[Number]) for Texts in Cover.RowTexts]) + 18
                  for Number, Head in enumerate(Cover.RowHeads)]
        Left = self.PAD + sum(Widths)
        N = max(len(Cover.Columns), 1)
        CellW = min(self.MAX_W, max(self.MIN_W, (self.width() - Left - self.PAD) / N))
        LabelW = max([TextWidth(Metrics, Text) for Text in Cover.ColumnTexts] or [0])
        Rotated = LabelW + 8 > CellW
        LabelsH = LabelW + 6 if Rotated else Line + 2
        Top = self.PAD + Line + 6 + LabelsH + 6          # the x-axis' name, the column labels, a gap
        Ys, Changes, y, Previous = [], [], Top, None
        for Texts in Cover.RowTexts:
            Change = 0 if Previous is None else next(
                (Number for Number, (A, B) in enumerate(zip(Texts, Previous)) if A != B), len(Texts))
            if Previous is not None:
                y += max(0, len(Texts) - 1 - Change) * 6     # a gap where an outer input changes
            Ys.append(y)
            Changes.append(Change)
            y += self.CELL_H
            Previous = Texts
        self.Places = SimpleNamespace(Widths=Widths, Left=Left, CellW=CellW, Rotated=Rotated, LabelsH=LabelsH,
                                      Top=Top, Ys=Ys, Changes=Changes, Line=Line)
        self.setMinimumSize(int(Left + N * self.MIN_W + self.PAD), int(y + self.PAD))

    def resizeEvent(self, Event):
        self.Arrange()
        super().resizeEvent(Event)

    def paintEvent(self, Event):
        Painter = QtGui.QPainter(self)
        Painter.setRenderHint(QtGui.QPainter.Antialiasing)
        Painter.fillRect(self.rect(), QtGui.QColor(SURFACE))
        Cover, At = self.Cover, self.Places
        Normal, Bold, _, _ = self.Fonts()
        if Cover is None or At is None:
            Painter.setPen(QtGui.QColor(INK_2))
            Painter.drawText(QtCore.QRectF(self.rect()).adjusted(20, 20, -20, -20),
                             Align(Qt.AlignCenter, Qt.TextWordWrap), self.Message)
            return
        N, H, W = len(Cover.Columns), self.CELL_H, At.CellW
        Right = At.Left + N * W
        for Row, Texts in enumerate(Cover.RowTexts):
            y = At.Ys[Row]
            On = Row in Cover.OnGraph
            Painter.setFont(Bold if On else Normal)
            Painter.setPen(QtGui.QColor(INK if On else INK_2))
            First = On and Row - 1 not in Cover.OnGraph     # the first row on the graph: every label
            x = self.PAD
            for Number, Text in enumerate(Texts):
                if Number >= At.Changes[Row] or First:
                    Painter.drawText(QtCore.QRectF(x, y, At.Widths[Number] - 10, H), Align(Qt.AlignLeft, Qt.AlignVCenter), Text)
                x += At.Widths[Number]
            for Column in range(N):
                Cell = Cover.Taken.get((Row, Column))
                Kind = 'empty' if Cell is None else 'again' if Cell.Visits > 1 else 'taken'
                DrawSquare(Painter, QtCore.QRectF(At.Left + Column * W, y, W, H), Kind)
        Painter.setFont(Normal)
        Painter.setBrush(Qt.NoBrush)
        Painter.setPen(QtGui.QPen(QtGui.QColor(INK), 1.6))
        for First, Last in Blocks(Cover.OnGraph):
            Painter.drawRoundedRect(QtCore.QRectF(self.PAD - 6, At.Ys[First] - 3, Right - self.PAD + 9,
                                                  At.Ys[Last] + H - At.Ys[First] + 6), 6, 6)
        if self.Hovered is not None:
            Row, Column = self.Hovered
            Painter.setPen(QtGui.QPen(QtGui.QColor(INK), 2))
            Painter.drawRoundedRect(QtCore.QRectF(At.Left + Column * W + 0.5, At.Ys[Row] + 0.5, W - 1, H - 1), 4, 4)

        # The heading (the x-axis' name, the column labels, the row inputs' names) stays at the
        # top of the part of the map in sight
        Offset = self.HeadingOffset()
        Painter.fillRect(QtCore.QRectF(0, Offset, self.width(), At.Top - 2), QtGui.QColor(SURFACE))
        if Offset > 0:
            Painter.setPen(QtGui.QPen(QtGui.QColor(BORDER), 1))
            Painter.drawLine(QtCore.QPointF(0, Offset + At.Top - 2), QtCore.QPointF(self.width(), Offset + At.Top - 2))
        Painter.translate(0, Offset)
        Bottom = At.Top - 6         # where the column labels end
        Painter.setPen(QtGui.QColor(INK_2))
        Painter.drawText(QtCore.QRectF(At.Left, self.PAD, max(self.width() - At.Left, 10), At.Line),
                         Align(Qt.AlignLeft, Qt.AlignVCenter), Cover.XHead)
        x = self.PAD
        for Number, Head in enumerate(Cover.RowHeads):
            Painter.drawText(QtCore.QRectF(x, Bottom - At.Line, At.Widths[Number], At.Line),
                             Align(Qt.AlignLeft, Qt.AlignBottom), Head)
            x += At.Widths[Number]
        for Column, Text in enumerate(Cover.ColumnTexts):
            Middle = At.Left + (Column + 0.5) * W
            if At.Rotated:
                Painter.save()
                Painter.translate(Middle, Bottom)
                Painter.rotate(-90)
                Painter.drawText(QtCore.QRectF(0, -At.Line / 2, At.LabelsH, At.Line),
                                 Align(Qt.AlignLeft, Qt.AlignVCenter), Text)
                Painter.restore()
            else:
                Painter.drawText(QtCore.QRectF(Middle - W / 2, Bottom - At.Line, W, At.Line),
                                 Align(Qt.AlignHCenter, Qt.AlignBottom), Text)

    def HeadingOffset(self):
        """How far down the heading is drawn: the top of the part of the map in sight."""
        return max(0, self.visibleRegion().boundingRect().top())

    def CellAt(self, Pos):
        """(row, column) of the square at Pos; column None on a row's labels; None elsewhere."""
        Cover, At = self.Cover, self.Places
        if Cover is None or At is None or Pos.x() < self.PAD - 6 or Pos.y() < self.HeadingOffset() + At.Top - 4:
            return None
        Row = next((Number for Number, Top in enumerate(At.Ys) if Top <= Pos.y() < Top + self.CELL_H), None)
        if Row is None:
            return None
        if Pos.x() < At.Left:
            return Row, None
        Column = int((Pos.x() - At.Left) // At.CellW)
        return (Row, Column) if Column < len(Cover.Columns) else None

    def CellText(self, Row, Column):
        """The hover box of a square: its setting, and what was measured there."""
        Cover = self.Cover
        Setting = '  ·  '.join(Cover.RowTips[Row] + [ValueText(Cover.X, Cover.Columns[Column], Unit=True)])
        Cell = Cover.Taken.get((Row, Column))
        if Cell is None:
            return f'{Setting}\nStill to measure'
        When = f'{Cell.When:%b %d %H:%M}' if Cover.HasTime and pd.notna(Cell.When) else ''
        Lines = [Setting, ', '.join(Text for Text in (f'{Cell.Reads} read{"s" * (Cell.Reads != 1)}', Cell.Sweeps) if Text)]
        if Cell.Visits > 1:
            Lines.append(f'Measured {Cell.Visits} times' + (f', newest {When}' if When else ''))
        elif When:
            Lines.append(When)
        return '\n'.join(Lines)

    def mouseMoveEvent(self, Event):
        Hit = self.CellAt(EventPos(Event))
        Cell = Hit if Hit is not None and Hit[1] is not None else None
        if Cell != self.Hovered:
            self.Hovered = Cell
            self.update()
            if Cell is None:
                QtWidgets.QToolTip.hideText()
            else:
                QtWidgets.QToolTip.showText(self.mapToGlobal(EventPos(Event).toPoint()), self.CellText(*Cell), self)

    def leaveEvent(self, Event):
        if self.Hovered is not None:
            self.Hovered = None
            self.update()
        super().leaveEvent(Event)

    def mousePressEvent(self, Event):
        Hit = self.CellAt(EventPos(Event))
        if Event.button() == Qt.LeftButton and Hit is not None:
            self.Clicked(Hit[0], False)

    def mouseDoubleClickEvent(self, Event):
        Hit = self.CellAt(EventPos(Event))
        if Event.button() == Qt.LeftButton and Hit is not None:
            self.Clicked(Hit[0], True)


class RawFileWindow(QtWidgets.QWidget):
    """
    The raw files of a point's reads (e.g. its Langmuir I-V sweeps), in a window of their own:
    each read in its own color (every scan in a file drawn), the columns in RAW_FILES marked with
    dashed lines (Vf, Vp), and each read's values and file listed under the graph.
    Entries: SimpleNamespace(Name, Saved (the path in the data), File (on this computer, or None),
    Row (the read's row)) for each read.
    """

    def __init__(self, Parent, Title, Setting, Column, Entries):
        super().__init__(Parent, Qt.Window)
        self.setObjectName('RawWindow')
        self.setWindowTitle(f'{Title}: {Setting}')
        self.setWindowIcon(Parent.windowIcon())
        self.setPalette(Parent.palette())
        self.setStyleSheet(StyleSheet())
        self.setFont(Parent.font())
        self.resize(1100, 780)
        self.Title, self.Setting, self.Column, self.Entries = Title, Setting, Column, Entries
        self.Marks = RAW_FILES.get(Column, ('', []))[1]
        for Entry in Entries:
            Entry.Table, Entry.Problem = None, ''
            if Entry.File is None:
                Entry.Problem = 'not on this computer'
                continue
            try:
                Entry.Table = pd.read_csv(Entry.File)
            except Exception as e:
                Entry.Problem = f'could not be read: {e}'

        Layout = QtWidgets.QVBoxLayout(self)
        Layout.setContentsMargins(10, 10, 10, 10)
        Panel = QtWidgets.QFrame(objectName='Panel')
        Panel.setPalette(self.palette())     # light toolbar icons on the dark panel
        Inside = QtWidgets.QVBoxLayout(Panel)
        Inside.setContentsMargins(10, 6, 10, 10)
        self.Figure = Figure(figsize=(9, 6), facecolor=SURFACE, layout='constrained')
        self.Ax = self.Figure.add_subplot()
        self.Canvas = Canvas(self.Figure)
        Inside.addWidget(NavigationToolbar2QT(self.Canvas, Panel))
        Inside.addWidget(self.Canvas, 1)
        self.Log = QtWidgets.QCheckBox('Log scale (size of the values)', toggled=Call(self.Draw))
        Inside.addWidget(self.Log)
        self.Info = QtWidgets.QLabel(objectName='Caption', wordWrap=True)
        self.Info.setTextInteractionFlags(Qt.TextSelectableByMouse)
        Inside.addWidget(self.Info)
        Layout.addWidget(Panel)
        self.Info.setText(self.InfoText())
        self.Draw()

    def Draw(self):
        Ax = self.Ax
        Ax.clear()
        StyleAxes(Ax)
        Readable = [Entry for Entry in self.Entries if Entry.Table is not None]
        Log, Sweeps, Names = self.Log.isChecked(), False, None
        for Number, Entry in enumerate(Readable):
            Color = SERIES[Number] if len(Readable) <= len(SERIES) else ACCENT
            Table = Entry.Table
            Pairs = VoltageCurrentPairs(Table)
            if Pairs:          # I-V sweeps: current in A, drawn in mA
                Sweeps = True
                Lines = [(Table[Volts], Table[Amps] * 1000) for Volts, Amps in Pairs]
            else:              # any other file: its columns against its first one
                Numbers = Table.apply(pd.to_numeric, errors='coerce')
                Names = list(Numbers.columns)
                if 'BackgroundSubtracted_counts' in Names:
                    Names = [Names[0], 'BackgroundSubtracted_counts']
                Lines = [(Numbers.iloc[:, 0], Numbers[Name]) for Name in Names[1:]]
            for Scan, (x, y) in enumerate(Lines):
                x = pd.to_numeric(x, errors='coerce').to_numpy(float)
                y = pd.to_numeric(y, errors='coerce').to_numpy(float)
                Ax.plot(x, np.abs(y) if Log else y, '-', lw=1.6, color=Color, alpha=0.9, zorder=3,
                        label=Entry.Name if Scan == 0 else None)
        if not Readable:
            EmptyAxes(Ax, 'None of these files are on this computer.')
            self.Canvas.draw_idle()
            return
        if Log:
            Ax.set_yscale('log')
        for Mark in self.Marks:          # e.g. Vf and Vp: the mean over the reads
            Values = [Entry.Row.get(Mark) for Entry in Readable]
            Values = [float(Value) for Value in Values
                      if isinstance(Value, (int, float, np.number)) and not isinstance(Value, (bool, np.bool_)) and pd.notna(Value)]
            if not Values:
                continue
            Value, Unit = float(np.mean(Values)), NameAndUnit(Mark)[1]
            Ax.axvline(Value, color=INK_2, lw=1.2, ls=(0, (5, 4)), zorder=2)
            Ax.annotate(f'{NameOf(Mark).split()[-1]} {Value:.3g} {Unit}'.strip(), (Value, 1),
                        xycoords=('data', 'axes fraction'), xytext=(5, -6), textcoords='offset points',
                        ha='left', va='top', color=INK, fontsize=NOTE_SIZE)
        if Sweeps:
            XLabel, YLabel = 'Probe voltage (V)', '|Probe current| (mA)' if Log else 'Probe current (mA)'
        else:
            XLabel, YLabel = str(Names[0]), ', '.join(str(Name) for Name in Names[1:4]) + (', ...' if len(Names) > 4 else '')
        Ax.set_xlabel(XLabel, color=INK_2, fontsize=AXIS_SIZE)
        Ax.set_ylabel(YLabel, color=INK_2, fontsize=AXIS_SIZE)
        Ax.set_title(self.Title, loc='left', pad=28, fontsize=TITLE_SIZE, fontweight='semibold', color=INK)
        Ax.annotate(self.Setting, (0, 1), xycoords='axes fraction', xytext=(0, 9), textcoords='offset points',
                    fontsize=NOTE_SIZE, color=INK_2, ha='left', va='bottom')
        if len(Readable) > 1:
            Ax.legend(loc='upper left', frameon=False, fontsize=NOTE_SIZE, labelcolor=INK_2)
        self.Canvas.draw_idle()

    def InfoText(self):
        """A line per read: its values of the diagnostic (Vp, Vf, ...) and its file."""
        Prefix = self.Column[:-len('File')]          # 'Langmuir_'
        Lines = []
        for Entry in self.Entries:
            Values = []
            for Name, Value in Entry.Row.items():
                if (isinstance(Name, str) and Name.startswith(Prefix) and Name != self.Column
                        and isinstance(Value, (int, float, np.number)) and not isinstance(Value, (bool, np.bool_))
                        and pd.notna(Value)):
                    Unit = NameAndUnit(Name)[1]
                    Values.append(f'{NameOf(Name).split()[-1]} {Value:.4g}' + (f' {Unit}' if Unit else ''))
            File = Entry.File.name if Entry.File is not None else Entry.Saved
            Problem = f' ({Entry.Problem})' if Entry.Problem else ''
            Lines.append(f'{Entry.Name[:1].upper() + Entry.Name[1:]}: ' + ', '.join(Values) + f'  ·  {File}{Problem}')
        return '\n'.join(Lines)


#%% The window
class ViewerWindow(QtWidgets.QMainWindow):

    def __init__(self, File=DEFAULT_FILE):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(AppIcon())
        self.setPalette(DarkPalette())
        self.setStyleSheet(StyleSheet())
        Font = QtGui.QFont(self.font())
        Font.setPointSizeF(FONT_SIZE)
        self.setFont(Font)
        Screen = QtWidgets.QApplication.primaryScreen()
        Room = Screen.availableGeometry() if Screen is not None else QtCore.QRect(0, 0, 1600, 1000)
        self.resize(min(1560, Room.width() - 40), min(980, Room.height() - 60))
        self.Data = None            # MasterData of the file shown (None until one is read)
        self.File = pathlib.Path(File)
        self.Stamp = None           # FileStamp of the file when it was read
        self.ReadAt = None          # when it was read
        self.Problem = ''           # why the file could not be read, if it couldn't
        self.Held = {}              # input -> the value it holds (kept while it is the x-axis or curves)
        self.Parameters = {}        # diagnostic -> the parameter last picked in it
        self.Hidden = {}            # curve input -> its values whose curves are hidden
        self.Filling = False        # True while lists are filled: their signals do nothing then
        self.Drawn = None           # the last graph with points: XY (its x and y), Auto (its automatic axis
                                    # ranges), Shown (as shown, e.g. zoomed), OnScreen (False under an empty graph)
        self.Results = {}           # column drawn -> its points (MasterData.Points): two in a comparison
        self.TableRows = []         # the table, header first, for Copy
        self.RawWindows = []        # raw-file windows open
        self.SaveFolder = MainFolder
        self.ClearDrawn()
        self.BuildWindow()
        self.Load(self.File, Quiet=True)
        self.Timer = QtCore.QTimer(self, interval=int(CHECK_FILE_EVERY * 1000), timeout=self.CheckFile)
        self.Timer.start()

    def ClearDrawn(self):
        """Forget the points and curves drawn (for hovering, right-clicks and the legend)."""
        self.HoverXY = np.empty((0, 2))     # the points drawn, in data units
        self.HoverText = []                 # their hover boxes
        self.HoverPoint = []                # (their column, their row in its Points)
        self.HoverCurve = []                # their curve's value
        self.CurveLines = {}                # (column, curve value) -> (x, y) of its line
        self.LegendItems = []               # (legend handle or name, curve value)
        self.TipAt = None

    # ---------- building the window ----------
    def BuildWindow(self):
        Central = QtWidgets.QWidget(objectName='Central')
        self.setCentralWidget(Central)
        Layout = QtWidgets.QHBoxLayout(Central)
        Layout.setContentsMargins(10, 6, 10, 10)
        Layout.setSpacing(10)

        Inside = QtWidgets.QWidget()
        Side = QtWidgets.QVBoxLayout(Inside)
        Side.setContentsMargins(0, 0, 6, 0)
        Side.addWidget(self.InputsBox())
        Side.addWidget(self.FileBox())
        Side.addStretch(1)
        Scroll = QtWidgets.QScrollArea(objectName='Side', widgetResizable=True)
        Scroll.setWidget(Inside)
        Scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        Scroll.setFixedWidth(SIDEBAR_WIDTH)
        Layout.addWidget(Scroll)

        Main = QtWidgets.QVBoxLayout()
        Main.setSpacing(6)
        self.Tabs = QtWidgets.QTabWidget(documentMode=True)
        self.Tabs.tabBar().setDrawBase(False)
        self.GraphTab, self.MapTab = self.GraphPanel(), self.MapPanel()
        self.Tabs.addTab(self.GraphTab, 'Graph')
        self.Tabs.addTab(self.MapTab, 'Data map')
        self.Tabs.setTabToolTip(1, 'What has been measured and what is still to measure, for the graph as it is')
        self.Tabs.currentChanged.connect(Call(self.RefreshMap))
        Main.addWidget(self.Tabs, 1)
        Main.addWidget(self.GraphBox())
        Layout.addLayout(Main, 1)

    def List(self, Changed, Tip=''):
        """A drop-down list calling Changed() when the user picks something in it."""
        List = QtWidgets.QComboBox(toolTip=Tip)
        List.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        List.setMinimumContentsLength(6)
        List.currentIndexChanged.connect(lambda _: self.Filling or Changed())
        return List

    def GraphBox(self):
        """The graph's lists and options, under the graph."""
        Box = QtWidgets.QGroupBox('Graph')
        Grid = QtWidgets.QGridLayout(Box)
        Grid.setHorizontalSpacing(14)
        Grid.setVerticalSpacing(3)
        self.DiagnosticList = self.List(self.DiagnosticChanged, 'Where the parameter comes from')
        self.ParameterList = self.List(self.GraphChanged, 'What goes on the y-axis')
        self.XList = self.List(self.GraphChanged, 'The input parameter on the x-axis')
        self.CurveList = self.List(self.GraphChanged, 'Draw a curve for each value of this input; '
                                                      'every other input holds one value')
        self.DataList = self.List(self.GraphChanged, 'Where the points come from when a setting was '
                                                     'measured more than once')
        for Number, (Name, List, Stretch) in enumerate([
                ('Diagnostic', self.DiagnosticList, 2), ('Parameter', self.ParameterList, 3),
                ('X-axis', self.XList, 2), ('Curve for each', self.CurveList, 2), ('Data', self.DataList, 2)]):
            Grid.addWidget(QtWidgets.QLabel(Name, objectName='Caption'), 0, Number)
            Grid.addWidget(List, 1, Number)
            Grid.setColumnStretch(Number, Stretch)
        self.ErrorBars = QtWidgets.QCheckBox('Error bars: spread of the reads', checked=True,
                                             toggled=Call(self.Redraw, 'zoom'))
        self.ErrorBars.setToolTip('± 1 standard deviation of the reads that make each point')
        self.FitRange = QtWidgets.QCheckBox('OES fit range (68 %)', toggled=Call(self.Redraw, 'zoom'))
        self.FitRange.setToolTip('A pale bar at each OES point: the densities or temperatures its fit to the argon '
                                 'lines allows (68 %). Much wider than the spread of the reads')
        self.HoldRanges = QtWidgets.QCheckBox('Hold the axis ranges while stepping')
        self.HoldRanges.setToolTip('Keep the axes as they are when an input changes, to compare graphs '
                                   '(off: every graph fits its own data)')
        self.ShowTable = QtWidgets.QCheckBox('Table of the points', toggled=self.TableToggled)
        self.ShowTable.setToolTip('A table of the points under the graph, to copy into Excel')
        Checks = QtWidgets.QHBoxLayout()
        Checks.setContentsMargins(0, 8, 0, 0)
        Checks.setSpacing(28)
        for Check in (self.ErrorBars, self.FitRange, self.HoldRanges, self.ShowTable):
            Checks.addWidget(Check)
        Checks.addStretch(1)
        Grid.addLayout(Checks, 2, 0, 1, 5)
        return Box

    def InputsBox(self):
        Box = QtWidgets.QGroupBox('Input parameters')
        Layout = QtWidgets.QVBoxLayout(Box)
        Layout.setSpacing(12)
        self.InputRows = {}
        for Column in INPUTS:
            self.InputRows[Column] = InputRow(self, Column)
            Layout.addWidget(self.InputRows[Column].Widget)
        self.InputNote = QtWidgets.QLabel(objectName='Caption', wordWrap=True)
        self.InputNote.hide()
        Layout.addWidget(self.InputNote)
        return Box

    def FileBox(self):
        Box = QtWidgets.QGroupBox('Data file')
        Layout = QtWidgets.QVBoxLayout(Box)
        self.FileName = QtWidgets.QLabel(wordWrap=True)
        self.FileInfo = QtWidgets.QLabel(objectName='Caption', wordWrap=True)
        Buttons = QtWidgets.QHBoxLayout()
        Buttons.addWidget(QtWidgets.QPushButton('Open...', clicked=Call(self.OpenFile),
                                                toolTip='Look at another CSV, e.g. one run\'s ExperimentData.csv'))
        Buttons.addWidget(QtWidgets.QPushButton('Reload', clicked=lambda: self.Load(self.File),
                                                toolTip='Read the file again (it is also read again by itself '
                                                        'when it changes)'))
        Buttons.addStretch(1)
        for Widget in (self.FileName, self.FileInfo):
            Layout.addWidget(Widget)
        Layout.addLayout(Buttons)
        return Box

    def GraphPanel(self):
        Panel = QtWidgets.QFrame(objectName='Panel')
        Panel.setPalette(self.palette())     # the toolbar picks light icons on a dark panel
        Layout = QtWidgets.QVBoxLayout(Panel)
        Layout.setContentsMargins(10, 6, 10, 8)
        self.Figure = Figure(figsize=(9, 6), facecolor=SURFACE, layout='constrained')
        self.Ax = self.Figure.add_subplot()
        self.Canvas = Canvas(self.Figure)
        self.Canvas.setMinimumSize(400, 300)
        self.Canvas.mpl_connect('motion_notify_event', self.Hover)
        self.Canvas.mpl_connect('axes_leave_event', lambda Event: self.HideTip())
        self.Canvas.mpl_connect('button_press_event', self.Pressed)
        self.Canvas.mpl_connect('pick_event', self.LegendPicked)
        self.Toolbar = NavigationToolbar2QT(self.Canvas, Panel)
        Layout.addWidget(self.Toolbar)

        self.TableBox = QtWidgets.QWidget()
        TableLayout = QtWidgets.QVBoxLayout(self.TableBox)
        TableLayout.setContentsMargins(0, 4, 0, 0)
        Top = QtWidgets.QHBoxLayout()
        Top.addWidget(QtWidgets.QLabel('The points on the graph', objectName='Caption'))
        Top.addStretch(1)
        Top.addWidget(QtWidgets.QPushButton('Copy', clicked=Call(self.CopyTable),
                                            toolTip='Copy the table, to paste into Excel'))
        TableLayout.addLayout(Top)
        self.Table = QtWidgets.QTableWidget(alternatingRowColors=True)
        self.Table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.Table.verticalHeader().hide()
        TableLayout.addWidget(self.Table)
        self.TableBox.hide()

        self.Splitter = QtWidgets.QSplitter(Qt.Vertical, childrenCollapsible=False)
        self.Splitter.addWidget(self.Canvas)
        self.Splitter.addWidget(self.TableBox)
        Layout.addWidget(self.Splitter, 1)
        self.Summary = QtWidgets.QLabel(objectName='Caption', wordWrap=True)
        Layout.addWidget(self.Summary)
        return Panel

    def MapPanel(self):
        Panel = QtWidgets.QFrame(objectName='Panel')
        Layout = QtWidgets.QVBoxLayout(Panel)
        Layout.setContentsMargins(16, 12, 16, 10)
        Layout.setSpacing(6)
        self.MapTitle = QtWidgets.QLabel(objectName='Title')
        self.MapSubtitle = QtWidgets.QLabel(objectName='Caption', wordWrap=True)
        Key = QtWidgets.QHBoxLayout()
        Key.addWidget(MapKey())
        Key.addStretch(1)
        self.MapCount = QtWidgets.QLabel()
        Key.addWidget(self.MapCount)
        self.Map = CoverageMap(self.MapClicked)
        self.MapScroll = QtWidgets.QScrollArea(objectName='Map', widgetResizable=True)
        self.MapScroll.setWidget(self.Map)
        for Bar in (self.MapScroll.verticalScrollBar(), self.MapScroll.horizontalScrollBar()):
            Bar.valueChanged.connect(Call(self.Map.update))     # the heading moves with the view
        Hint = QtWidgets.QLabel('Hover over a square for what was measured there. Click a row to show its settings '
                                'on the graph; double-click to go to the graph too.', objectName='Caption', wordWrap=True)
        for Widget in (self.MapTitle, self.MapSubtitle):
            Layout.addWidget(Widget)
        Layout.addLayout(Key)
        Layout.addWidget(self.MapScroll, 1)
        Layout.addWidget(Hint)
        return Panel

    def Fill(self, List, Items, *Keep):
        """Put Items, (text, data, tooltip) or None for a line, in List and pick the first of Keep
        that is there (else the first item). Its signal does nothing meanwhile."""
        self.Filling = True
        try:
            List.clear()
            for Item in Items:
                if Item is None:
                    List.insertSeparator(List.count())
                    continue
                Text, Data, Tip = Item
                List.addItem(Text, Data)
                if Tip:
                    List.setItemData(List.count() - 1, Tip, Qt.ToolTipRole)
            Datas = [List.itemData(Index) for Index in range(List.count())]
            List.setCurrentIndex(next((Datas.index(Each) for Each in Keep if Each is not None and Each in Datas), 0))
            List.view().setMinimumWidth(List.view().sizeHintForColumn(0) + 30)
        finally:
            self.Filling = False

    # ---------- the file ----------
    def Load(self, File, Quiet=False):
        """Read File and show it, the graph kept as it was where the file allows. Returns True if
        it was read; if not, says why (in a message unless Quiet) and keeps what was shown."""
        File = pathlib.Path(File)
        try:
            Stamp = FileStamp(File)
            Data = MasterData(File)
        except Exception as e:
            self.Problem = (f'{File.name} is not there: Open... picks a file.' if isinstance(e, FileNotFoundError)
                            else f'Could not read {File.name}: {e}')
            if not Quiet:
                ShowMessage(self, self.Problem, Kind='Warning')
            if self.Data is None:
                self.File = File
                self.Redraw()
            self.ShowFileInfo()
            return False
        Again = self.Data is not None and File == self.File
        First = not self.Held       # the first file: open where the graph has the most points
        self.Data, self.File, self.Stamp, self.ReadAt, self.Problem = Data, File, Stamp, time.localtime(), ''
        self.setWindowTitle(f'{APP_NAME}: {File.name}')
        self.InputNote.hide()
        self.FillLists()
        self.EnsureData(Always=First)
        self.Redraw(Keep='zoom' if Again else None)
        self.ShowFileInfo()
        return True

    def CheckFile(self):
        """Read the file again if it changed (an experiment adding rows). A file caught half
        written can't be read: it is tried again at the next look."""
        try:
            Stamp = FileStamp(self.File)
        except OSError:
            return
        if Stamp != self.Stamp:
            self.Load(self.File, Quiet=True)

    def OpenFile(self):
        Folder = self.File.parent if self.File.parent.exists() else MainFolder
        File, _ = QtWidgets.QFileDialog.getOpenFileName(self, 'Data to look through', str(Folder),
                                                        'CSV files (*.csv);;All files (*)')
        if File:
            self.Load(File)

    def ShowFileInfo(self):
        self.FileName.setText(self.File.name)
        self.FileName.setToolTip(str(self.File))
        Lines = []
        if self.Data is not None:
            D = self.Data
            Runs = len(D.Runs)
            Lines.append(', '.join(Text for Text in (f'{len(D.Data)} rows', f'{Runs} run{"s" * (Runs != 1)}',
                                                     SweepText(D.Data['_Sweep'])) if Text))
            if D.HasTime:
                Lines.append(f"{D.Data['_When'].min():%b %d %H:%M} to {D.Data['_When'].max():%b %d %H:%M}")
            Lines.append(f'Read at {time.strftime("%H:%M:%S", self.ReadAt)}, and again by itself when the file changes')
        if self.Problem:
            Lines.append(self.Problem)
        self.FileInfo.setText('\n'.join(Lines))

    # ---------- the lists and inputs ----------
    def FillLists(self):
        """Fill every list from the file, keeping what was picked where it is still there."""
        D = self.Data
        self.Fill(self.DiagnosticList, [(Name, Name, f'{len(Columns)} values') for Name, Columns in D.Groups.items()],
                  self.DiagnosticList.currentData(), 'RF')
        self.FillParameters()
        Choices = [Column for Column in D.Numeric if len(D.Values[Column]) > 1] or D.Numeric
        self.Fill(self.XList, [(Label(Column), Column, '') for Column in Choices],
                  self.XList.currentData(), 'Frequency_MHz')
        self.FillCurves()
        Items = [('Latest data', 'latest', 'Each point from the newest measurement that has it: the mean of its '
                                           'reads. Older measurements of the same setting are left out'),
                 ('Average of all data', 'average', 'Each point the mean of every read at its setting, from every run'),
                 ('Every read', 'every', 'Every row its own dot: the spread, and repeats that disagree'),
                 None]
        Items += [(f'Run {Name}', Run, f'Only this run\'s data (a run: the rows with the same RunID; rows from '
                                       f'before RunIDs: saved without a break of more than {RUN_GAP_MINUTES} min)')
                  for Run, Name in reversed(D.Runs.items())]
        self.Fill(self.DataList, Items, self.DataList.currentData(), 'latest')
        self.FillInputs()

    def FillParameters(self):
        Diagnostic = self.DiagnosticList.currentData()
        self.Fill(self.ParameterList,
                  [(Label(Column), Column, f'Column {Column}') for Column in self.Data.Groups.get(Diagnostic, [])],
                  self.ParameterList.currentData(), self.Parameters.get(Diagnostic), 'Gamma')

    def FillCurves(self):
        """The Curve for each list: every input with more than one value, but the x-axis."""
        D, X = self.Data, self.XList.currentData()
        Choices = [Column for Column in D.Inputs if Column != X and len(D.Values[Column]) > 1]
        self.Fill(self.CurveList, [('none (one curve)', '', '')] + [(Label(Column), Column, '') for Column in Choices],
                  self.CurveList.currentData())

    def FillInputs(self):
        """Each input's values; it keeps the value it held, or takes the newest row's."""
        D = self.Data
        Newest = D.Data.loc[D.Data['_When'].idxmax()]
        for Column, Row in self.InputRows.items():
            if Column not in D.Inputs:
                continue
            Values = D.Values[Column]
            Index = IndexOf(Values, self.Held[Column]) if Column in self.Held else None
            if Index is None:
                Index = IndexOf(Values, Newest[Column]) or 0
            Row.SetValues(Values, Index)
            self.Held[Column] = Values[Row.Index()]

    def Picked(self):
        """(y, x, curve or None, data) as picked in the lists."""
        return (self.ParameterList.currentData(), self.XList.currentData(),
                self.CurveList.currentData() or None, self.DataList.currentData() or 'latest')

    def Columns(self):
        """The measured columns drawn: the parameter's, and in a comparison the one it is compared with."""
        Y = self.ParameterList.currentData()
        Pairs = dict(COMPARISONS.get(self.DiagnosticList.currentData(), []))
        return [Y] + ([Pairs[Y]] if Y in Pairs else [])

    def YName(self, Column):
        """A drawn column's name; in a comparison also whose it is: 'Electron density ne, OES'."""
        Columns = self.Columns()
        return f'{NameOf(Columns[0])}, {DiagnosticOf(Column)[0]}' if len(Columns) > 1 else NameOf(Column)

    def YLabel(self, Column):
        Unit = NameAndUnit(Column)[1]
        return self.YName(Column) + (f' ({Unit})' if Unit else '')

    def HasPoints(self):
        """True when the graph has points (of either column, in a comparison)."""
        return any(not Result.Points.empty for Result in self.Results.values())

    def DiagnosticChanged(self):
        self.FillParameters()
        self.GraphChanged()

    def GraphChanged(self):
        """The parameter, x-axis, curves or data changed."""
        if self.Data is None:
            return
        self.Parameters[self.DiagnosticList.currentData()] = self.ParameterList.currentData()
        self.FillCurves()           # the x-axis can't also be the curves
        self.InputNote.hide()
        self.EnsureData()
        self.Redraw(Keep='always' if self.HoldRanges.isChecked() else None)

    def InputChanged(self, Column):
        Index = self.InputRows[Column].Index()
        if self.Data is None or Index is None:
            return
        self.Held[Column] = self.Data.Values[Column][Index]
        self.InputNote.hide()
        self.Redraw(Keep='always' if self.HoldRanges.isChecked() else None)

    def Step(self, Column, By):
        self.InputRows[Column].Step(By)

    def Hold(self, Column, Value):
        """Make the input Column hold Value (if it is one of its values), without redrawing."""
        Values = self.Data.Values[Column]
        Index = IndexOf(Values, Value)
        if Index is not None:
            self.Held[Column] = Values[Index]
            self.InputRows[Column].SetIndex(Index)

    def EnsureData(self, Always=False):
        """Move the inputs to where the graph has the most points (then the newest data): Always when
        the first file is opened, otherwise only if the graph has no data at the inputs as they are
        (after the parameter, x-axis, curves or data changed: never when an input is stepped)."""
        Y, X, Curve, Mode = self.Picked()
        if self.Data is None or Y is None or X is None:
            return
        Other = self.Columns()[1] if len(self.Columns()) > 1 else None
        Rows = self.Data.Rows(Y, X, Curve, self.Held, Mode)
        if not Always and not Rows.empty and (Other is None or Rows[Other].notna().any()):
            return
        Best = self.Data.BestSettings(Y, X, Curve, Mode, Other)
        if not Best and Other and Rows.empty:       # never measured together: at least the first
            Other = None
            Best = self.Data.BestSettings(Y, X, Curve, Mode)
        if not Best:
            return
        Moved = [NameOf(Column) if Column != 'Gas2_Percent' else 'Gas 2 %' for Column, Value in Best.items()
                 if not Same(self.Held.get(Column), Value)]
        for Column, Value in Best.items():
            self.Hold(Column, Value)
        if Moved and not Always:
            Who, Has, It = ((f'{self.DiagnosticList.currentData()}: no reads with both', '', 'they have') if Other
                            else (NameOf(Y), ' has no data', 'it has'))
            self.InputNote.setText(f'{Who}{Has} at the inputs as they were: moved '
                                   f'{", ".join(Lowered(Name) for Name in Moved)} to where {It} the most.')
            self.InputNote.show()

    def MarkLists(self, Y, X, Curve, Mode):
        """Show which input is the x-axis or the curves, and dim the values and runs with no data
        at the other inputs as they are."""
        D = self.Data
        Ready = D is not None and Y is not None and X is not None
        for Column, Row in self.InputRows.items():
            Present = D is not None and Column in D.Inputs
            Role = ('' if not Present else 'on the x-axis' if Column == X
                    else 'a curve for each value' if Column == Curve else '')
            HasData = None
            if Present and not Role and Ready:
                Found = set().union(*(D.ValuesWithData(Column, Each, X, Curve, self.Held, Mode) for Each in self.Columns()))
                HasData = [Value in Found for Value in D.Values[Column]]
            Row.Mark(Present, Role, HasData, self.Held.get(Column))
        if Ready:
            Runs = set().union(*(D.RunsWithData(Each, X, Curve, self.Held) for Each in self.Columns()))
            Model = self.DataList.model()
            for Index in range(self.DataList.count()):
                Run = self.DataList.itemData(Index)
                if IsRun(Run):
                    Model.item(Index).setForeground(QtGui.QBrush(QtGui.QColor(INK if Run in Runs else DIM)))
        self.ErrorBars.setEnabled(Mode != 'every')
        self.FitRange.setEnabled(Ready and any(Column in D.Ranges for Column in self.Columns()))

    # ---------- the graph ----------
    def Redraw(self, Keep=None):
        """Draw the graph for the lists and inputs as they are. Keep: None fits the axes to the
        data, 'always' keeps their ranges, 'zoom' keeps them only if the user zoomed or panned
        (both only while the graph has the same x and y)."""
        Ax = self.Ax
        Y, X, Curve, Mode = self.Picked()
        Last = self.Drawn
        if Last is not None and Last['OnScreen']:
            Last['Shown'] = (Ax.get_xlim(), Ax.get_ylim())     # as the user left them, zoomed or not
        Columns = self.Columns()
        KeepRanges = (Last is not None and Last['XY'] == (X, Columns)
                      and (Keep == 'always' or Keep == 'zoom' and Last['Shown'] != Last['Auto']))
        Ax.clear()
        StyleAxes(Ax)
        self.ClearDrawn()
        self.Results = {}
        Ready = self.Data is not None and Y is not None and X is not None
        if not Ready:
            EmptyAxes(Ax, self.Problem or 'No data file: Open... picks one.')
        else:
            self.Results = {Column: self.Data.Points(Column, X, Curve, self.Held, Mode) for Column in Columns}
            if not self.HasPoints():
                EmptyAxes(Ax, f'No {Lowered(NameOf(Y))} data at these settings.\nDim values on the input sliders '
                              'and lists have no data with the other inputs as they are.')
            else:
                self.DrawPoints(X, Curve, Mode)
            self.Titles(Y, X, Curve, Mode)
        self.Tip = Ax.annotate('', (0, 0), xytext=(14, 14), textcoords='offset points', fontsize=NOTE_SIZE, color=INK,
                               zorder=10, visible=False, annotation_clip=False,
                               bbox=dict(boxstyle='round,pad=0.55', fc='#262626', ec=EDGE, lw=0.8))
        (self.Ring,) = Ax.plot([], [], 'o', ms=15, mfc='none', mec=INK, mew=1.6, zorder=9, visible=False)
        for Artist in (self.Tip, self.Ring):
            Artist.set_in_layout(False)
        if self.HasPoints():
            Auto = (Ax.get_xlim(), Ax.get_ylim())
            if KeepRanges:
                Ax.set_xlim(Last['Shown'][0])
                Ax.set_ylim(Last['Shown'][1])
            self.Drawn = {'XY': (X, Columns), 'Auto': Auto, 'Shown': (Ax.get_xlim(), Ax.get_ylim()), 'OnScreen': True}
        elif Last is not None:
            Last['OnScreen'] = False    # an empty graph: the next one with points gets the last one's ranges
        self.Canvas.draw_idle()
        self.Toolbar.update()       # Home: this graph
        self.MarkLists(Y, X, Curve, Mode)
        self.Summary.setText(self.SummaryText(Y, X, Curve, Mode) if Ready else '')
        self.FillTable()
        self.RefreshMap()

    def HeldParts(self, X, Curve):
        """The inputs held, as text: 'Ar + 0.4 % N2', '20 sccm', '70 mTorr', ..."""
        Held = {Column: Value for Column, Value in self.Held.items()
                if Column in self.Data.Inputs and Column not in (X, Curve)}
        Parts = [GasText(Held)] + [ValueText(Column, Value, Unit=True) for Column, Value in Held.items()
                                   if Column not in ('Gas1', 'Gas2', 'Gas2_Percent')]
        return [Part for Part in Parts if Part]

    def Titles(self, Y, X, Curve, Mode):
        Ax = self.Ax
        Ax.set_xlabel(Label(X), color=INK_2, fontsize=AXIS_SIZE, labelpad=8)
        Ax.set_ylabel(Label(Y), color=INK_2, fontsize=AXIS_SIZE, labelpad=8)
        # A big or small y-axis has its power of ten above it: the titles go higher, clear of it
        Largest = np.abs(Ax.get_ylim()).max()
        Up = 18 if self.HasPoints() and not 1e-4 < Largest < 1e6 else 0
        Ax.yaxis.get_offset_text().set(color=INK_2, fontsize=TICK_SIZE)
        Compared = f': {self.DiagnosticList.currentData()}' if len(self.Columns()) > 1 else ''
        Ax.set_title(f'{NameOf(Y)} vs {Lowered(NameOf(X))}{Compared}', loc='left', pad=30 + Up, fontsize=TITLE_SIZE,
                     fontweight='semibold', color=INK)
        Parts = self.HeldParts(X, Curve) + [ModeText(Mode, self.Data.Runs)]
        Ax.annotate('  ·  '.join(Parts), (0, 1), xycoords='axes fraction', xytext=(0, 9 + Up),
                    textcoords='offset points', fontsize=NOTE_SIZE, color=INK_2, ha='left', va='bottom')

    def CurveColor(self, Curve, Value):
        """A curve's color, fixed by its value (not by which curves are drawn): blues from dark to
        light for numbers (low to high), the series colors in order for text (gases)."""
        if Curve is None:
            return SERIES[0]
        Values = self.Data.Values[Curve]
        Index = IndexOf(Values, Value)
        if Curve not in self.Data.Numeric:
            return SERIES[Index] if Index < len(SERIES) else DIM
        return RAMP(Index / (len(Values) - 1)) if len(Values) > 1 else SERIES[0]

    def HiddenOf(self, Curve):
        """The values of the input Curve whose curves are hidden (a set to change; empty without curves)."""
        return self.Hidden.setdefault(Curve, set()) if Curve else set()

    def NotHidden(self, Frame, Curve):
        """True for the rows of Frame (points or rows) that are not on a hidden curve."""
        Keep = pd.Series(True, index=Frame.index)
        for Value in self.HiddenOf(Curve):
            Keep &= ~Matches(Frame[Curve], Value)
        return Keep

    def ShownPoints(self, Column):
        """The points of a drawn column on the graph: the hidden curves' left out."""
        Points, Curve = self.Results[Column].Points, self.Picked()[2]
        return Points[self.NotHidden(Points, Curve)] if Curve else Points

    def ShownRows(self, Column):
        """The rows those points come from."""
        Rows, Curve = self.Results[Column].Rows, self.Picked()[2]
        return Rows[self.NotHidden(Rows, Curve)] if Curve else Rows

    def OnCurve(self, Curve, Value):
        """True when a drawn column has points on the curve of Value (hidden or not)."""
        return any(Matches(Result.Points[Curve], Value).any() for Result in self.Results.values())

    def DrawPoints(self, X, Curve, Mode):
        """Draw Results. In a comparison the first column has solid lines with circles and the second dashed
        lines with open squares; a curve has the same color in both."""
        Ax, Columns = self.Ax, list(self.Results)
        Compare = len(Columns) > 1
        Values = [None] if Curve is None else [Value for Value in self.Data.Values[Curve] if self.OnCurve(Curve, Value)]
        Hidden = self.HiddenOf(Curve)
        XY, Handles, Names = [], [], []
        for Value in Values:
            Color = self.CurveColor(Curve, Value)
            if Curve is not None:       # its name in the legend (faded when hidden)
                Handles.append(Line2D([], [], color=Color, marker='o', lw=2.2, ms=7, mec=SURFACE, mew=1.5,
                                      ls='none' if Mode == 'every' else '-', alpha=0.3 if Value in Hidden else 1))
                Names.append(ValueText(Curve, Value, Unit=True))
                if Value in Hidden:
                    continue
            for Number, Column in enumerate(Columns):
                Points = self.Results[Column].Points
                Part = Points if Curve is None else Points[Matches(Points[Curve], Value)]
                if Part.empty:
                    continue
                if Compare and Curve is None:
                    Color = SERIES[Number]
                Style = self.SourceStyle(Number, Color)
                x, y = Part[X].to_numpy(float), Part['Mean'].to_numpy(float)
                if 'Low' in Part and self.FitRange.isChecked():
                    Ax.vlines(x, Part['Low'], Part['High'], color=Color, lw=7, alpha=0.22, zorder=1.5)
                if Mode == 'every':
                    Ax.plot(x, y, color=Color, alpha=0.9, zorder=3, **{**Style, 'ls': 'none'})
                else:
                    Std = Part['Std'].to_numpy(float)
                    Bars = np.isfinite(Std) & (Std > 0)
                    if self.ErrorBars.isChecked() and Bars.any():
                        Ax.errorbar(x[Bars], y[Bars], yerr=Std[Bars], fmt='none', ecolor=Color, elinewidth=1.3,
                                    capsize=3.5, alpha=0.8, zorder=2)
                    Ax.plot(x, y, lw=2.2, color=Color, zorder=3, solid_joinstyle='round', solid_capstyle='round', **Style)
                    self.CurveLines[(Column, Value)] = (x, y)
                XY.extend(zip(x, y))
                self.HoverPoint.extend((Column, Index) for Index in Part.index)
                self.HoverCurve.extend([Value] * len(Part))
                self.HoverText.extend(self.PointText(Point, Column, X, Curve, Mode) for _, Point in Part.iterrows())
        self.HoverXY = np.array(XY, dtype=float).reshape(-1, 2)
        if Compare:     # which is which, after the curves' names
            if Curve is not None:
                Handles.append(Line2D([], [], ls='none'))
                Names.append('')
            for Number, Column in enumerate(Columns):
                Color = INK_2 if Curve is not None else SERIES[Number]
                Style = self.SourceStyle(Number, Color)
                Handles.append(Line2D([], [], lw=2.2, color=Color, **({**Style, 'ls': 'none'} if Mode == 'every' else Style)))
                Names.append(DiagnosticOf(Column)[0])
        if Names:
            Title = None if Curve is None else Label(Curve) if Curve in self.Data.Numeric else NameOf(Curve)
            Legend = Ax.legend(Handles, Names, title=Title, loc='upper left', bbox_to_anchor=(1.01, 1.0), frameon=False,
                               fontsize=NOTE_SIZE, title_fontsize=NOTE_SIZE, labelcolor=INK_2, alignment='left',
                               handlelength=2.8 if Compare else 2)
            Legend.get_title().set_color(INK_2)
            if Curve is not None:
                for Handle, Text, Value in zip(LegendHandles(Legend), Legend.get_texts(), Values):
                    if Value in Hidden:
                        Text.set_alpha(0.45)
                    for Artist in (Handle, Text):
                        Artist.set_picker(True)
                        self.LegendItems.append((Artist, Value))

    @staticmethod
    def SourceStyle(Number, Color):
        """Line and marker of the first (0) or second (1) column drawn."""
        if Number == 0:
            return dict(ls='-', marker='o', ms=7, mec=SURFACE, mew=1.5)
        return dict(ls=(0, (3.5, 2)), marker='s', ms=7, mfc=SURFACE, mec=Color, mew=1.8)

    def PointText(self, Point, Y, X, Curve, Mode):
        """The hover box of a point: its x (and curve), its value, and where it comes from."""
        Lines = [f'{NameOf(X)}: {ValueText(X, Point[X], Unit=True)}']
        if Curve:
            Lines.append(f'{NameOf(Curve)}: {ValueText(Curve, Point[Curve], Unit=True)}')
        Name, Unit = self.YName(Y), NameAndUnit(Y)[1]
        Value = f'{Point["Mean"]:.4g}'
        if Mode != 'every' and Point['Reads'] > 1 and np.isfinite(Point['Std']):
            Value += f' ± {Point["Std"]:.2g}'
        Lines.append(f'{Name}: {Value}' + (f' {Unit}' if Unit else ''))
        if 'Low' in Point and np.isfinite(Point['Low']) and np.isfinite(Point['High']):
            Lines.append(f'Its fit allows {Point["Low"]:.3g} to {Point["High"]:.3g}' + (f' {Unit}' if Unit else '') + ' (68 %)')
        if Mode == 'every':
            Where = ', '.join(Text for Text in (SweepText([Point['Sweep']]),
                                                f'read {Point["Read"]:g}' if pd.notna(Point['Read']) else '') if Text)
        else:
            Reads = int(Point['Reads'])
            Where = ', '.join(Text for Text in (f'mean of {Reads} read{"s" * (Reads != 1)}', Point['Sweeps']) if Text)
        When = self.WhenText(Point['When'], Seconds=Mode == 'every')
        Detail = ' · '.join(Text for Text in (Where, When) if Text)
        if Detail:
            Lines.append(Detail[:1].upper() + Detail[1:])
        Lines.append('Right-click for more')
        return '\n'.join(Lines)

    def WhenText(self, When, Seconds=False):
        if self.Data is None or not self.Data.HasTime or pd.isna(When):
            return ''
        return f'{When:%b %d %H:%M:%S}' if Seconds else f'{When:%b %d %H:%M}'

    def SummaryText(self, Y, X, Curve, Mode):
        """The line under the graph: how many points, and what they are made of."""
        if not self.HasPoints():
            return ''
        Points, Rows, Repeated = self.ShownPoints(Y), self.ShownRows(Y), self.Results[Y].Repeated
        N = len(Points)
        Source = ', '.join(Text for Text in (f'{len(Rows)} read{"s" * (len(Rows) != 1)}', SweepText(Rows['_Sweep'])) if Text)
        Count = f'{N} point{"s" * (N != 1)}'
        if len(self.Results) > 1:
            Text = self.ComparisonText(Mode)
        elif Mode == 'every':
            Text = f'{len(Rows)} reads, each its own dot ({SweepText(Rows["_Sweep"]) or "no sweep numbers"}).'
        elif Mode == 'average':
            Text = f'{Count}, each the mean of every read at its setting ({Source}).'
            if Repeated:
                Text += f' {Repeated} of them average more than one measurement.'
        else:
            Run = f' in the run {self.Data.Runs[Mode]}' if IsRun(Mode) else ''
            Text = f'{Count}, each the mean of the reads of its newest measurement{Run} ({Source}).'
            if Repeated:
                Text += (f' {Repeated} of them were measured more than once: Average of all data, or a '
                         f'run in the Data list, shows the others.')
        if self.ErrorBars.isChecked() and Mode != 'every':
            Text += ' Error bars: ± 1 standard deviation of the reads.'
        for Column in self.Results:
            Ends = self.ShownPoints(Column)
            if 'Low' in Ends and Ends['Low'].notna().any():
                Unit = NameAndUnit(Column)[1]
                Text += (f' The OES fits allow {Ends["Low"].min():.2g} to {Ends["High"].max():.2g} {Unit} at these points '
                         f'(68 %{", the pale bars" if self.FitRange.isChecked() else ""}).')
        if Curve:
            Hidden = sum(self.OnCurve(Curve, Value) for Value in self.HiddenOf(Curve))
            if Hidden:
                Text += (f' {Hidden} curve{"s" * (Hidden != 1)} hidden: click {"its name" if Hidden == 1 else "their names"} '
                         f'in the legend to show {"it" if Hidden == 1 else "them"} again.')
        return Text

    def ComparisonText(self, Mode):
        """How many points each column of a comparison has, and their ratio in the reads drawn that have both."""
        First, Second = self.Results
        A, B = (DiagnosticOf(Column)[0] for Column in (First, Second))
        Counts = [len(self.ShownPoints(Column)) for Column in (First, Second)]
        What = {'every': 'each read its own dot', 'average': 'each the mean of every read at its setting'}.get(
            Mode, 'each the mean of the reads of its newest measurement')
        Text = f'{A}: {Counts[0]} points, {B}: {Counts[1]} points, {What}.'
        Rows = self.ShownRows(First)
        Rows = Rows.loc[Rows.index.intersection(self.ShownRows(Second).index)]
        Ratio = (Rows[Second] / Rows[First].where(Rows[First] > 0)).dropna()
        if Ratio.empty:
            return Text + ' No read here has both.'
        return Text + (f' {B} / {A}: {Ratio.mean():.2f} on average, {Ratio.min():.2f} to {Ratio.max():.2f} '
                       f'({len(Ratio)} read{"s" * (len(Ratio) != 1)} with both).')

    # ---------- hovering ----------
    def PixelRatio(self):
        return getattr(self.Canvas, 'device_pixel_ratio', 1) or 1

    def PointAt(self, x, y):
        """The point drawn nearest to (x, y) (pixels), if it is within 12 px: its number in HoverXY."""
        if not len(self.HoverXY):
            return None
        Screen = self.Ax.transData.transform(self.HoverXY)
        Distance = np.hypot(Screen[:, 0] - x, Screen[:, 1] - y)
        Distance[~np.isfinite(Distance)] = np.inf
        Index = int(np.argmin(Distance))
        return Index if Distance[Index] <= 12 * self.PixelRatio() else None

    def Hover(self, Event):
        Index = self.PointAt(Event.x, Event.y) if Event.inaxes is self.Ax else None
        if Index is None:
            return self.HideTip()
        if Index == self.TipAt:
            return
        self.TipAt = Index
        x, y = self.HoverXY[Index]
        Screen = self.Ax.transData.transform([(x, y)])[0]
        Box = self.Ax.bbox
        Right = Screen[0] > (Box.x0 + Box.x1) / 2   # the box goes on the side with more room
        Top = Screen[1] > (Box.y0 + Box.y1) / 2
        self.Tip.xy = (x, y)
        self.Tip.set_text(self.HoverText[Index])
        self.Tip.set_position((-16 if Right else 16, -16 if Top else 16))
        self.Tip.set_horizontalalignment('right' if Right else 'left')
        self.Tip.set_verticalalignment('top' if Top else 'bottom')
        self.Tip.set_visible(True)
        self.Ring.set_data([x], [y])
        self.Ring.set_visible(True)
        self.Canvas.draw_idle()

    def HideTip(self):
        if self.TipAt is None:
            return
        self.TipAt = None
        self.Tip.set_visible(False)
        self.Ring.set_visible(False)
        self.Canvas.draw_idle()

    # ---------- right-clicks and the legend ----------
    def Pressed(self, Event):
        """A click on the graph: the right button opens its menu (not while zooming or panning)."""
        if Event.button != 3 or self.Toolbar.mode:
            return
        self.HideTip()
        Popup(self.GraphMenu(Event), QtGui.QCursor.pos())

    def CurveAt(self, Event, Index):
        """The curve under the mouse (its value): a name in the legend, the curve of the point
        Index, or the line within 8 px. MISSING if there is none."""
        for Artist, Value in self.LegendItems:
            try:
                if Artist.contains(Event)[0]:
                    return Value
            except Exception:
                pass
        if Index is not None:
            return self.HoverCurve[Index]
        if Event.inaxes is not self.Ax:
            return MISSING
        Mouse, Best, Found = np.array([Event.x, Event.y], float), np.inf, MISSING
        for (_, Value), (x, y) in self.CurveLines.items():
            Screen = self.Ax.transData.transform(np.column_stack([x, y]))
            Screen = Screen[np.isfinite(Screen).all(axis=1)]
            if len(Screen) == 1:
                Distance = np.hypot(*(Screen[0] - Mouse))
            elif len(Screen) > 1:
                Start, Along = Screen[:-1], Screen[1:] - Screen[:-1]
                Length = (Along ** 2).sum(axis=1)
                t = np.clip(((Mouse - Start) * Along).sum(axis=1) / np.where(Length > 0, Length, 1), 0, 1)
                Distance = np.hypot(*(Start + t[:, None] * Along - Mouse).T).min()
            else:
                continue
            if Distance < Best:
                Best, Found = Distance, Value
        return Found if Best <= 8 * self.PixelRatio() else MISSING

    def GraphMenu(self, Event):
        """The right-click menu: for the point and curve under the mouse, then for the graph."""
        Menu = QtWidgets.QMenu(self)
        Y, X, Curve, Mode = self.Picked()
        Ready = self.HasPoints()
        Index = self.PointAt(Event.x, Event.y) if Ready and Event.inaxes is self.Ax else None
        Value = self.CurveAt(Event, Index) if Ready and Curve else MISSING
        if Index is not None:
            Column, Number = self.HoverPoint[Index]
            Point = self.Results[Column].Points.loc[Number]
            Menu.addAction(self.PointHeading(Point, Column, X, Curve)).setEnabled(False)
            Raw = self.RawFiles(self.PointRows(Point, Column, X, Curve, Mode))
            for Column, Entries in Raw.items():
                Name = RawName(Column)
                Text = f'Show the raw {Name}' if len(Entries) == 1 else f'Show the raw {Name}s of its {len(Entries)} reads'
                Menu.addAction(Text, Call(self.ShowRawFiles, Column, Entries, Point))
            Diagnostic = self.DiagnosticList.currentData()
            for Column in self.Data.FileColumns:
                if Column not in Raw and DiagnosticOf(Column)[0] == Diagnostic:
                    Menu.addAction(f'No raw {RawName(Column)} saved for this point').setEnabled(False)
            Menu.addSeparator()
        Hidden = [Each for Each in self.HiddenOf(Curve) if Ready and self.OnCurve(Curve, Each)]
        if Value is not MISSING:
            Name = ValueText(Curve, Value, Unit=True)
            if Value in self.HiddenOf(Curve):
                Menu.addAction(f'Show the {Name} curve again', Call(self.ToggleCurve, Curve, Value))
            else:
                Menu.addAction(f'Hide the {Name} curve', Call(self.ToggleCurve, Curve, Value))
            Menu.addAction(f'Show only the {Name} curve', Call(self.ShowOnly, Curve, Value))
        if Hidden:
            Menu.addAction(f'Show every curve ({len(Hidden)} hidden)', Call(self.ShowAll, Curve))
        if Value is not MISSING or Hidden:
            Menu.addSeparator()
        Menu.addAction('Copy the graph data (x and y values, to paste into Excel)', Call(self.CopyGraphData)).setEnabled(Ready)
        Menu.addAction('Save the graph data as a CSV file...', Call(self.SaveGraphData)).setEnabled(Ready)
        Menu.addAction('Save the figure...', Call(self.Toolbar.save_figure))
        return Menu

    def PointHeading(self, Point, Y, X, Curve):
        """'2410 MHz  ·  70 mTorr:  Reflection coefficient Gamma 0.684'."""
        Parts = [ValueText(X, Point[X], Unit=True)] + ([ValueText(Curve, Point[Curve], Unit=True)] if Curve else [])
        Name, Unit = self.YName(Y), NameAndUnit(Y)[1]
        return f'{"  ·  ".join(Parts)}:  {Name} {Point["Mean"]:.4g}' + (f' {Unit}' if Unit else '')

    def PointRows(self, Point, Column, X, Curve, Mode):
        """The rows a point of a drawn column was made from."""
        Rows = self.Results[Column].Rows
        if Mode == 'every':
            return Rows.loc[[Point['_Row']]]
        Keep = Matches(Rows[X], Point[X])
        if Curve:
            Keep &= Matches(Rows[Curve], Point[Curve])
        return Rows[Keep]

    def RawFiles(self, Rows):
        """{file column: [SimpleNamespace(Name, Saved, File, Row)]}: the raw files of Rows' reads,
        oldest first (File: where it is on this computer, None if it isn't)."""
        Found = {}
        for Column in self.Data.FileColumns:
            Entries = []
            for _, Row in Rows.sort_values('_When', kind='stable').iterrows():
                Saved = Row.get(Column)
                if not isinstance(Saved, str) or not Saved.strip():
                    continue
                Name = ', '.join(Text for Text in (SweepText([Row['_Sweep']]),
                                                   f'read {Row["_Read"]:g}' if pd.notna(Row['_Read']) else '') if Text)
                Entries.append(SimpleNamespace(Name=Name or 'read', Saved=Saved.strip(),
                                               File=FindFile(Saved, self.Data.File), Row=Row))
            if Entries:
                Found[Column] = Entries
        return Found

    def ShowRawFiles(self, Column, Entries, Point):
        """Open a window with the raw files of a point's reads (or say they aren't on this computer)."""
        Y, X, Curve, Mode = self.Picked()
        Name, Many = RawName(Column), len(Entries) > 1
        if not any(Entry.File is not None for Entry in Entries):
            Paths = [pathlib.PurePosixPath(Entry.Saved.replace('\\', '/')) for Entry in Entries]
            Folders = {str(Path.parent) for Path in Paths}
            if len(Folders) == 1 and Folders != {'.'}:
                Saved = f'in the folder\n{next(iter(Folders))}\n\n' + '\n'.join(Path.name for Path in Paths)
            else:
                Saved = 'as\n\n' + '\n'.join(str(Path) for Path in Paths)
            # Where it looked: the saved path from the main folder (the folder above DataAnalysisScripts)
            Looked = (str(MainFolder.joinpath(*pathlib.PurePosixPath(next(iter(Folders))).parts))
                      if len(Folders) == 1 and Folders != {'.'} else str(MainFolder))
            ShowMessage(self, f'The raw {Name}{"s" * Many} of this point {"are" if Many else "is"} not on this '
                              f'computer. {"They were" if Many else "It was"} saved {Saved}\n\nLooked in\n{Looked}\n'
                              f'(the main folder is {MainFolder}). Copy '
                              f'{"that folder" if len(Folders) <= 1 else "them"} from the computer that ran it to '
                              f'the same place here to see {"them" if Many else "it"}.', Title='Raw files')
            return
        Setting = '  ·  '.join([ValueText(X, Point[X], Unit=True)]
                               + ([ValueText(Curve, Point[Curve], Unit=True)] if Curve else [])
                               + self.HeldParts(X, Curve))
        for Old in self.RawWindows:
            if not Old.isVisible():
                Old.deleteLater()
        self.RawWindows = [Old for Old in self.RawWindows if Old.isVisible()]
        Window = RawFileWindow(self, f'Raw {Name}{"s" * Many}', Setting, Column, Entries)
        self.RawWindows.append(Window)
        Window.show()

    def ToggleCurve(self, Curve, Value):
        Hidden = self.HiddenOf(Curve)
        if Value in Hidden:
            Hidden.discard(Value)
        else:
            Hidden.add(Value)
        self.Redraw(Keep='zoom')

    def ShowOnly(self, Curve, Value):
        Hidden = self.HiddenOf(Curve)
        Hidden.clear()
        Hidden.update(Each for Each in self.Data.Values[Curve] if not Same(Each, Value))
        self.Redraw(Keep='zoom')

    def ShowAll(self, Curve):
        self.HiddenOf(Curve).clear()
        self.Redraw(Keep='zoom')

    def LegendPicked(self, Event):
        """A left click on a curve's name (or line) in the legend hides or shows that curve."""
        if getattr(Event.mouseevent, 'button', None) != 1:
            return
        Value = next((Value for Artist, Value in self.LegendItems if Artist is Event.artist), MISSING)
        Curve = self.Picked()[2]
        if Value is not MISSING and Curve:
            self.ToggleCurve(Curve, Value)

    # ---------- the graph's data, out ----------
    def GraphData(self):
        """The graph's data, header first: x and y values, a y column for each curve shown (every
        read: a row per read, with its curve's value)."""
        if not self.HasPoints():
            return []
        Y, X, Curve, Mode = self.Picked()
        Shown = {Column: self.ShownPoints(Column) for Column in self.Results}

        def Number(Value):
            return '' if pd.isna(Value) else f'{Value:.10g}'

        if Mode == 'every':     # a row per read, with each column's value
            Reads = {}
            for Column, Points in Shown.items():
                for _, Point in Points.iterrows():
                    Read = Reads.setdefault(Point['_Row'], {'Key': [Number(Point[X])] + ([ValueText(Curve, Point[Curve])] if Curve else []),
                                                            'Sort': (float(Point[X]), Point['When'])})
                    Read[Column] = Point['Mean']
            Header = [Label(X)] + ([Label(Curve)] if Curve else []) + [self.YLabel(Column) for Column in Shown]
            Order = Reads.values() if len(Shown) == 1 else sorted(Reads.values(), key=lambda Read: Read['Sort'])
            return [Header] + [Read['Key'] + [Number(Read.get(Column, np.nan)) for Column in Shown] for Read in Order]
        Values = [None] if Curve is None else [Value for Value in self.Data.Values[Curve] if any(
            Matches(Points[Curve], Value).any() for Points in Shown.values())]
        Means = {(Column, float(Point[X]), NoneIfNan(Point[Curve]) if Curve else None): Point['Mean']
                 for Column, Points in Shown.items() for _, Point in Points.iterrows()}
        Header = [Label(X)] + [self.YLabel(Column) + (f', {ValueText(Curve, Value, Unit=True)}' if Curve else '')
                               for Value in Values for Column in Shown]
        Rows = [[Number(x)] + [Number(Means.get((Column, x, Value), np.nan)) for Value in Values for Column in Shown]
                for x in sorted({float(x) for Points in Shown.values() for x in Points[X]})]
        return [Header] + Rows

    def CopyGraphData(self):
        Rows = self.GraphData()
        if Rows:
            QtWidgets.QApplication.clipboard().setText('\n'.join('\t'.join(Row) for Row in Rows))

    def SaveGraphData(self):
        Rows = self.GraphData()
        if not Rows:
            return
        Y, X, Curve, Mode = self.Picked()
        Name = re.sub(r'[^\w\- ]+', '', f'{NameOf(Y)} vs {NameOf(X)}').strip() + '.csv'
        File, _ = QtWidgets.QFileDialog.getSaveFileName(self, 'Save the graph data', str(self.SaveFolder / Name),
                                                        'CSV files (*.csv)')
        if not File:
            return
        self.SaveFolder = pathlib.Path(File).parent
        try:
            with open(File, 'w', newline='', encoding='utf-8-sig') as Out:   # -sig: Excel reads ° and µ right
                csv.writer(Out).writerows(Rows)
        except OSError as e:
            ShowMessage(self, f'Could not save {File}: {e}', Kind='Warning')

    # ---------- the data map ----------
    def RefreshMap(self):
        """Draw the data map for the graph as it is (only while its tab is shown)."""
        if self.Tabs.currentWidget() is not self.MapTab:
            return
        Y, X, Curve, Mode = self.Picked()
        if self.Data is None or Y is None or X is None:
            for Label_ in (self.MapTitle, self.MapSubtitle, self.MapCount):
                Label_.setText('')
            self.Map.SetCoverage(None, self.Problem or 'No data file: Open... picks one.')
            return
        Cover = self.Data.Coverage(Y, X, Curve, self.Held, Mode, self.HiddenOf(Curve))
        self.MapTitle.setText(f'{NameOf(Y)}: measured and still to measure')
        if not Cover.Columns or not Cover.Rows:
            self.MapSubtitle.setText('')
            self.MapCount.setText('')
            self.Map.SetCoverage(None, 'The file has no rows with the gases as they are held.')
            return
        self.DescribeCoverage(Cover, Mode)
        self.Map.SetCoverage(Cover)
        if Cover.OnGraph:
            QtCore.QTimer.singleShot(0, self.ShowFramedRows)    # once the map has its new size

    def DescribeCoverage(self, Cover, Mode):
        """Add the map's texts to Cover, and write its subtitle and count."""
        Held = {**self.Held, **Cover.Fixed}
        Cover.XHead = Label(Cover.X)
        Cover.ColumnTexts = [ValueText(Cover.X, Value) for Value in Cover.Columns]
        if Cover.RowInputs:
            Cover.RowHeads = [ShortName(Column, Held) for Column in Cover.RowInputs]
            Cover.RowTexts = [[ValueText(Column, Value, Unit=True) for Column, Value in zip(Cover.RowInputs, Row)]
                              for Row in Cover.Rows]
            Cover.RowTips = [[SettingText(Column, Value, Held) for Column, Value in zip(Cover.RowInputs, Row)]
                             for Row in Cover.Rows]
        else:
            Cover.RowHeads, Cover.RowTexts, Cover.RowTips = [''], [['as held']], [[]]
        Names = [f'{ShortName(Column, Held)} %' if Column == 'Gas2_Percent' else Lowered(ShortName(Column, Held))
                 for Column in Cover.RowInputs]
        Parts = [f'Columns: {Lowered(NameOf(Cover.X))}',
                 f'rows: every combination of {AndList(Names)} in the file' if len(Names) > 1
                 else f'rows: every {Names[0]} in the file' if Names else 'one row: every other input as held']
        Gases = {Column: Value for Column, Value in Cover.Fixed.items() if Column in ('Gas1', 'Gas2', 'Gas2_Percent')}
        Parts.append(GasText(Gases))
        Parts += [ValueText(Column, Value, Unit=True) for Column, Value in Cover.Fixed.items()
                  if Column not in ('Gas1', 'Gas2', 'Gas2_Percent')]
        Parts.append(f'only the run {self.Data.Runs.get(Mode, Mode)}' if IsRun(Mode) else 'all runs')
        if Cover.Limited:
            Parts.append(f'{AndList(Lowered(ShortName(Column, Held)) for Column in Cover.Limited)} held as in the '
                         f'sidebar to keep the map small')
        self.MapSubtitle.setText('  ·  '.join(Part for Part in Parts if Part))
        Total, Done = len(Cover.Rows) * len(Cover.Columns), len(Cover.Taken)
        self.MapCount.setText(f'<b>{Done}</b> of {Total} settings measured ({Done / Total:.0%})  ·  '
                              f'<b>{Total - Done}</b> still to measure')

    def ShowFramedRows(self):
        """If the rows on the graph are out of sight, scroll them to the middle of the map in sight."""
        Cover, At = self.Map.Cover, self.Map.Places
        if Cover is None or At is None or not Cover.OnGraph:
            return
        Top = At.Ys[min(Cover.OnGraph)] - 4
        Bottom = At.Ys[max(Cover.OnGraph)] + self.Map.CELL_H + 4
        Bar, Height = self.MapScroll.verticalScrollBar(), self.MapScroll.viewport().height()
        if Bar.value() + At.Top <= Top and Bottom <= Bar.value() + Height:
            return      # in sight already, below the heading
        Bar.setValue(int((Top + Bottom) / 2 - (At.Top + Height) / 2))

    def MapClicked(self, Number, Double):
        """A row of the map clicked: its settings go on the graph (a hidden curve shows again)."""
        Cover = self.Map.Cover
        if Cover is None or self.Data is None:
            return
        Curve = self.Picked()[2]
        for Column, Value in zip(Cover.RowInputs, Cover.Rows[Number]):
            if Column == Curve:
                self.HiddenOf(Curve).discard(Value)
            else:
                self.Hold(Column, Value)
        self.InputNote.hide()
        self.Redraw(Keep='always' if self.HoldRanges.isChecked() else None)
        if Double:
            self.Tabs.setCurrentWidget(self.GraphTab)

    # ---------- the table ----------
    def TableToggled(self, On):
        self.TableBox.setVisible(On)
        if On:
            Height = self.Splitter.height()
            self.Splitter.setSizes([int(Height * 0.65), int(Height * 0.35)])
        self.FillTable()

    def FillTable(self):
        """The points drawn, in the table under the graph (when it is shown)."""
        self.TableRows = []
        if not self.ShowTable.isChecked() or not self.Results:
            self.Table.clear()
            self.Table.setRowCount(0)
            self.Table.setColumnCount(0)
            return
        Y, X, Curve, Mode = self.Picked()
        Compare, Ranged = len(self.Results) > 1, any(Column in self.Data.Ranges for Column in self.Results)
        Header = ([Label(X)] + ([Label(Curve)] if Curve else []) + (['From'] if Compare else []) + [Label(Y)]
                  + (['Fit range, low', 'high (68 %)'] if Ranged else []))
        Header += ['Sweep', 'Read', 'Time'] if Mode == 'every' else ['Std dev', 'Reads', 'Sweeps', 'Newest read']
        Rows = []
        for Column in self.Results:
            for _, Point in self.ShownPoints(Column).iterrows():
                Cells = ([ValueText(X, Point[X])] + ([ValueText(Curve, Point[Curve])] if Curve else [])
                         + ([DiagnosticOf(Column)[0]] if Compare else []) + [f'{Point["Mean"]:.6g}'])
                if Ranged:
                    Cells += [f'{Point[End]:.4g}' if pd.notna(Point.get(End)) else '' for End in ('Low', 'High')]
                if Mode == 'every':
                    Cells += [Compact([Point['Sweep']]), f'{Point["Read"]:g}' if pd.notna(Point['Read']) else '',
                              self.WhenText(Point['When'], Seconds=True)]
                else:
                    Cells += [f'{Point["Std"]:.3g}' if np.isfinite(Point['Std']) else '', f'{int(Point["Reads"])}',
                              Point['Sweeps'], self.WhenText(Point['When'])]
                Rows.append(Cells)
        self.TableRows = [Header] + Rows
        self.Table.clear()
        self.Table.setColumnCount(len(Header))
        self.Table.setRowCount(len(Rows))
        self.Table.setHorizontalHeaderLabels(Header)
        for RowNumber, Cells in enumerate(Rows):
            for ColumnNumber, Text in enumerate(Cells):
                self.Table.setItem(RowNumber, ColumnNumber, QtWidgets.QTableWidgetItem(Text))
        self.Table.resizeColumnsToContents()

    def CopyTable(self):
        if self.TableRows:
            QtWidgets.QApplication.clipboard().setText('\n'.join('\t'.join(Row) for Row in self.TableRows))


#%% Run
_Problems = []      # what went wrong, outside Spyder (see ReportProblem)


def ReportProblem(*Problem):
    """sys.excepthook outside Spyder: a bug in one action is printed (the .exe has no console: it shows the
    first one in a message) and the window carries on. Left alone, Qt would close it."""
    _Problems.append(''.join(traceback.format_exception(*Problem)))
    if sys.stderr is not None:
        sys.stderr.write(_Problems[-1])
    elif len(_Problems) == 1:
        ShowMessage(QtWidgets.QApplication.activeWindow(),
                    'Something went wrong (the window carries on):\n\n' + _Problems[-1][-1500:], Kind='Warning')


def StartApp():
    """The QApplication: Spyder has one already; the .exe and a terminal make it here."""
    App = QtWidgets.QApplication.instance()
    if App is None:
        if QtCore.qVersion().startswith('5.'):     # Qt 5: in proportion and sharp on scaled screens (Qt 6 always is)
            QtWidgets.QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
            QtWidgets.QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
            if hasattr(QtGui.QGuiApplication, 'setHighDpiScaleFactorRoundingPolicy'):
                QtGui.QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
        App = QtWidgets.QApplication(sys.argv)
    App.setStyle('Fusion')
    return App


def CheckBuild(File, Picture):
    """BuildViewerExe.py's test of a new .exe (MasterDataViewer.exe --check <picture.png>): open File, draw,
    save a picture of the window and close. Exit code 0 if all went well; else 1, with what went wrong
    in <picture>.txt."""
    global ShowMessage
    App = StartApp()
    sys.excepthook = lambda *Problem: _Problems.append(''.join(traceback.format_exception(*Problem)))
    ShowMessage = lambda Parent, Text, **Options: _Problems.append(Text)      # nobody to click OK

    def Finish():
        try:
            Window.Canvas.draw()
            Window.grab().save(Picture)
        finally:
            App.quit()
    try:
        Window = ViewerWindow(File)
        Window.show()
        QtCore.QTimer.singleShot(2000, Finish)
        RunApp(App)
        if Window.Data is None:
            _Problems.append(Window.Problem or f'{File} was not read')
    except Exception:
        _Problems.append(traceback.format_exc())
    if _Problems:
        pathlib.Path(Picture).with_suffix('.txt').write_text('\n'.join(_Problems), encoding='utf-8')
    sys.exit(1 if _Problems else 0)


def Main(File=None):
    """Open the viewer on File (a CSV given on the command line, else DEFAULT_FILE)."""
    Arguments = sys.argv[1:]
    if File is None:
        File = next((Argument for Argument in Arguments if Argument.lower().endswith('.csv')), DEFAULT_FILE)
    if '--check' in Arguments[:-1]:
        CheckBuild(File, Arguments[Arguments.index('--check') + 1])
    App = StartApp()
    if sys.excepthook is sys.__excepthook__:    # not Spyder, which shows bugs itself
        sys.excepthook = ReportProblem
    Window = ViewerWindow(File)
    Window.show()
    RunApp(App)
    return Window


if __name__ == '__main__':
    Main()
