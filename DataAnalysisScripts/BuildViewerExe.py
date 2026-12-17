# -*- coding: utf-8 -*-
r"""
BuildViewerExe.py: package MasterDataViewer.py as MasterDataViewer.exe, a Windows program that runs
without Python, to send to people. Press F5 (in Spyder) to make a new one after changing the viewer.

What it makes, in BUILD_FOLDER (outside Documents, so Google Drive doesn't upload it):
    MasterDataViewer\               ready to run: MasterDataViewer.exe, MasterDataFrame.csv, the raw files
                                    the master points to (DataFrames\...), and a README for whoever gets it
    MasterDataViewer_<date>.zip     that folder zipped, to send (the older zip is removed)
    env\                            the build's own Python environment, made the first time from the
                                    python.org Python (the 'py' launcher). That downloads about 200 MB:
                                    PyInstaller, and the viewer's libraries at the versions Spyder has
    work\                           PyInstaller's scratch files, and check.png: the new .exe's first start

The .exe opens MasterDataFrame.csv from its own folder (or one up to two levels above it) and reads raw
files from the DataFrames folder next to it; nothing has to be installed where it runs. The first build
takes a few minutes, later ones a minute or two.

@author: dptro
"""

#%% Imports
import importlib.metadata
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import time

#%% Settings
MainFolder = pathlib.Path(__file__).resolve().parents[1]      # the folder above DataAnalysisScripts
VIEWER = MainFolder / 'DataAnalysisScripts' / 'MasterDataViewer.py'
MASTER = MainFolder / 'MasterDataFrame.csv'
BUILD_FOLDER = pathlib.Path.home() / 'MasterDataViewerBuild'
NAME = 'MasterDataViewer'

PACKAGE_DATA = True     # MasterDataFrame.csv and the raw files it points to go in the package
ONE_FILE = True         # one .exe, easy to send; False: a folder of files, which starts faster
CHECK = True            # start the new .exe once, out of sight: it must open the master and draw
OPEN_WHEN_DONE = True   # show BUILD_FOLDER in Explorer at the end

LIBRARIES = ['numpy', 'pandas', 'matplotlib', 'QtPy', 'PyQt5']     # what the viewer uses
TOOLS = ['pyinstaller']

README = """\
{Title}

To start it
    1. Unzip everything into one folder (right-click the zip, Extract All): it does not run
       from inside the zip.
    2. Double-click {Name}.exe. It takes a few seconds to start, longer the first time.
       If Windows says "Windows protected your PC", click More info, then Run anyway.

It opens MasterDataFrame.csv from its own folder (Open... picks another data file), and the
raw files of a point (right-click it on the graph), like Langmuir sweeps, from the DataFrames
folder next to it. Nothing has to be installed.
"""

NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)     # no console window flashing up for each program


#%% Running programs
def Environment(**Extra):
    """For the programs run here: this computer's settings without Spyder's own (PYTHONPATH, its Qt and
    matplotlib settings, its folders in PATH), which would leak into the build."""
    Spyder = pathlib.Path(sys.prefix).resolve()
    if Spyder.parent.name.lower() == 'envs':        # a conda environment: leave out its whole installation
        Spyder = Spyder.parents[1]
    Mine = os.path.normcase(str(Spyder))
    Result = {Key: Value for Key, Value in os.environ.items()
              if not Key.upper().startswith(('PYTHON', 'QT_', 'MPL', 'SPY', 'CONDA'))}
    Result['PATH'] = os.pathsep.join(Folder for Folder in os.environ.get('PATH', '').split(os.pathsep)
                                     if Folder and not os.path.normcase(os.path.abspath(Folder)).startswith(Mine))
    Result.update(PYTHONIOENCODING='utf-8', PYINSTALLER_CONFIG_DIR=str(BUILD_FOLDER / 'work' / 'cache'), **Extra)
    return Result


def Run(Command, Folder=None):
    """Run a program and show what it prints, line by line (Spyder doesn't show a program's own output)."""
    Process = subprocess.Popen([str(Part) for Part in Command], cwd=Folder, env=Environment(),
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding='utf-8',
                               errors='replace', creationflags=NO_WINDOW)
    for Line in Process.stdout:
        if Line.strip():
            print('   ', Line.rstrip())
    if Process.wait():
        raise RuntimeError(f'{pathlib.Path(str(Command[0])).name} stopped with exit code {Process.returncode} '
                           '(what it said is above)')


#%% The build's Python
def BasePython():
    """The python.org Python (through the 'py' launcher) that the build's environment is made from."""
    Launcher = shutil.which('py')
    if Launcher:
        Found = subprocess.run([Launcher, '-3', '-c', 'import sys; print(sys.executable)'], capture_output=True,
                               text=True, env=Environment(), creationflags=NO_WINDOW)
        if Found.returncode == 0 and Found.stdout.strip():
            return Found.stdout.strip()
    raise RuntimeError('No python.org Python found (the "py" launcher): install one from python.org '
                       '(3.10 or newer), then run this again.')


def BuildPython():
    r"""The build's own Python (BUILD_FOLDER\env), made the first time."""
    Python = BUILD_FOLDER / 'env' / 'Scripts' / 'python.exe'
    if not Python.is_file():
        Base = BasePython()
        print(f'Making the build environment from {Base}')
        Run([Base, '-m', 'venv', BUILD_FOLDER / 'env'])
    return Python


def Pinned():
    """The viewer's libraries at the versions this Python has (Spyder's, run with F5), so the .exe works
    the same; any this Python doesn't have, at their newest."""
    Wanted = []
    for Library in LIBRARIES:
        try:
            Wanted.append(f'{Library}=={importlib.metadata.version(Library)}')
        except importlib.metadata.PackageNotFoundError:
            Wanted.append(Library)
    return Wanted


def InstallLibraries(Python):
    print('Libraries (the first time, this downloads about 200 MB):', ', '.join(Pinned() + TOOLS))
    Pip = [Python, '-m', 'pip', 'install', '--disable-pip-version-check', '--no-cache-dir', '--progress-bar', 'off']
    try:
        Run(Pip + Pinned() + TOOLS)
    except RuntimeError:
        print('Those versions are not there for this Python: getting the newest instead.')
        Run(Pip + LIBRARIES + TOOLS)


#%% The viewer, packaged
HELPER = r"""
import csv, json, pathlib, sys
Folder, Master, Icon = sys.argv[1:4]
sys.path.insert(0, Folder)
import MasterDataViewer as Viewer
App = Viewer.StartApp()       # kept: a picture needs the app alive
if not Viewer.IconPicture(256).save(Icon):
    sys.exit('Could not save the icon ' + Icon)
Saved = set()
if pathlib.Path(Master).is_file():
    with open(Master, newline='', encoding='utf-8-sig') as File:
        Rows = csv.DictReader(File)
        Columns = [Column for Column in Rows.fieldnames or [] if Column.endswith('_File')]
        Saved = {(Row[Column] or '').strip() for Row in Rows for Column in Columns} - {''}
Found = {Path: Viewer.FindFile(Path, pathlib.Path(Master)) for Path in sorted(Saved)}
print(json.dumps({Path: str(Here) if Here else None for Path, Here in Found.items()}))
"""


def AskViewer(Python):
    """Run with the build's Python (which also shows the viewer starts with its libraries): the viewer's
    icon, saved as a picture for the .exe, and where the raw files the master points to are on this
    computer ({path as saved: file here, or None}), found the way the viewer finds them."""
    Icon = BUILD_FOLDER / 'work' / f'{NAME}.png'
    Result = subprocess.run([str(Python), '-c', HELPER, str(VIEWER.parent), str(MASTER), str(Icon)],
                            capture_output=True, text=True, encoding='utf-8', errors='replace',
                            env=Environment(), creationflags=NO_WINDOW)
    if Result.returncode:
        raise RuntimeError("The viewer does not start with the build's libraries:\n" + Result.stderr[-3000:])
    return Icon, json.loads(Result.stdout.strip().splitlines()[-1])


def BuildExe(Python, Icon, Stamp):
    r"""Freeze a copy of the viewer, stamped with the build's date, into work\dist. Returns the .exe (or,
    if not ONE_FILE, its folder)."""
    Work = BUILD_FOLDER / 'work'
    Text, Count = re.subn(r"^BUILT = ''", f"BUILT = '{Stamp}'", VIEWER.read_text(encoding='utf-8'),
                          count=1, flags=re.M)
    if Count != 1:
        raise RuntimeError(f"{VIEWER.name} has no line BUILT = '' to put the build's date in")
    Source = Work / f'{NAME}.py'
    Source.write_text(Text, encoding='utf-8')
    print('Packaging with PyInstaller (a minute or two)...')
    Run([Python, '-m', 'PyInstaller', '--noconfirm', '--log-level', 'WARN', '--windowed',
         '--onefile' if ONE_FILE else '--onedir', '--name', NAME, '--icon', Icon,
         '--distpath', Work / 'dist', '--workpath', Work / 'build', '--specpath', Work,
         '--exclude-module', 'tkinter', Source], Folder=Work)
    return Work / 'dist' / (f'{NAME}.exe' if ONE_FILE else NAME)


def PackagePath(Saved):
    """Where a raw file goes in the package so the .exe finds it: at the path it was saved with (from
    DataFrames on, for a path saved whole on the lab computer)."""
    Path = pathlib.PureWindowsPath(Saved)
    Parts = list(Path.parts)
    Lower = [Part.lower() for Part in Parts]
    if not Path.anchor and '..' not in Parts:
        return pathlib.Path(*Parts)
    if 'dataframes' in Lower:
        return pathlib.Path(*Parts[Lower.index('dataframes'):])
    return pathlib.Path(*Parts[-2:])


def MakePackage(Exe, Raw, Stamp):
    r"""BUILD_FOLDER\MasterDataViewer: the program, the data and a README. Returns the .exe in it and the
    number of raw files copied."""
    Package = BUILD_FOLDER / NAME
    if Package.exists():
        if not (Package / 'README.txt').is_file():      # only ever remove the folder made here
            raise RuntimeError(f'{Package} is in the way and was not made here: move it, then run this again')
        shutil.rmtree(Package)
    Package.mkdir(parents=True)
    if ONE_FILE:
        shutil.copy2(Exe, Package / Exe.name)
    else:
        shutil.copytree(Exe, Package, dirs_exist_ok=True)
    Copied = 0
    if PACKAGE_DATA and MASTER.is_file():
        shutil.copy2(MASTER, Package / MASTER.name)
        for Saved, Here in Raw.items():
            if Here:
                Where = Package / PackagePath(Saved)
                Where.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(Here, Where)
                Copied += 1
    (Package / 'README.txt').write_text(README.format(Title=f'Pegasus data viewer, built {Stamp}', Name=NAME),
                                        encoding='utf-8')
    return Package / f'{NAME}.exe', Copied


def CheckExe(Program):
    r"""Start the new .exe once, out of sight (Qt's offscreen screen): it must open the master and draw.
    It saves a picture of its window as work\check.png."""
    Picture = BUILD_FOLDER / 'work' / 'check.png'
    Problem = Picture.with_suffix('.txt')
    for Old in (Picture, Problem):
        if Old.exists():
            Old.unlink()
    Master = [] if (Program.parent / MASTER.name).is_file() else [str(MASTER)]     # else it finds the one next to it
    Fonts = pathlib.Path(os.environ.get('WINDIR', r'C:\Windows')) / 'Fonts'
    print('Checking the new program (it opens the data and draws, out of sight)...')
    try:
        Result = subprocess.run([str(Program), *Master, '--check', str(Picture)], cwd=Program.parent,
                                env=Environment(QT_QPA_PLATFORM='offscreen', QT_QPA_FONTDIR=str(Fonts)),
                                timeout=300, creationflags=NO_WINDOW)
    except subprocess.TimeoutExpired:
        raise RuntimeError('The new .exe did not finish its check in 5 minutes') from None
    if Result.returncode or not Picture.is_file():
        Why = Problem.read_text(encoding='utf-8') if Problem.is_file() else f'exit code {Result.returncode}'
        raise RuntimeError('The new .exe failed its check:\n' + Why)
    print(f'    It works. A picture of its first start: {Picture}')


def ZipPackage(Stamp):
    """The package zipped, to send. The older zip goes."""
    for Old in BUILD_FOLDER.glob(f'{NAME}_*.zip'):
        Old.unlink()
    return pathlib.Path(shutil.make_archive(str(BUILD_FOLDER / f'{NAME}_{Stamp[:10]}'), 'zip',
                                            root_dir=BUILD_FOLDER, base_dir=NAME))


#%% Run
def Main():
    Started = time.time()
    Stamp = time.strftime('%Y-%m-%d %H:%M')
    (BUILD_FOLDER / 'work').mkdir(parents=True, exist_ok=True)
    Python = BuildPython()
    InstallLibraries(Python)
    Icon, Raw = AskViewer(Python)
    Exe = BuildExe(Python, Icon, Stamp)
    Program, Copied = MakePackage(Exe, Raw, Stamp)
    if CHECK:
        CheckExe(Program)
    Zip = ZipPackage(Stamp)
    Missing = sum(Here is None for Here in Raw.values())
    print(f'\nDone in {(time.time() - Started) / 60:.1f} min.')
    print(f'    To run:  {Program} ({Program.stat().st_size / 1e6:.0f} MB)')
    print(f'    To send: {Zip} ({Zip.stat().st_size / 1e6:.0f} MB)')
    if PACKAGE_DATA:
        print(f'    It has {MASTER.name} and {Copied} raw file{"s" * (Copied != 1)}'
              + (f'; {Missing} more that the master points to are not on this computer' if Missing else ''))
    if OPEN_WHEN_DONE:
        os.startfile(BUILD_FOLDER)
    return Program, Zip


if __name__ == '__main__':
    Main()
