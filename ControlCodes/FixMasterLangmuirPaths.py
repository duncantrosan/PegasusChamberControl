# -*- coding: utf-8 -*-
"""
FixMasterLangmuirPaths.py: a one-time fix for MasterDataFrame.csv.

Runs appended to MasterDataFrame.csv before the GUI fix saved their Langmuir curves loose in
PegasusChamberControl/Langmuir/, and the rows say 'Langmuir/Sweep_049_....csv'. This moves those
files to DataFrames/<NewFolder>/Langmuir/ and rewrites the rows to
'DataFrames/<NewFolder>/Langmuir/Sweep_049_....csv', like every other experiment.

Only the Langmuir_File column changes (every other value is copied as it is), a copy of the old CSV
is kept in DataFrames/ first, and running it again changes nothing. A file not found (e.g. on a PC
the curves were never copied to) is reported, and its row is still rewritten.
"""

import csv
import pathlib
import shutil
import time

MainFolder = pathlib.Path(__file__).resolve().parents[1]
Master = MainFolder / 'MasterDataFrame.csv'
NewFolder = 'DiagnosticsExperiment_20261217_073328'   # named after the first such row's time (2026-12-17 07:33:28)

with open(Master, newline='', encoding='utf-8') as File:
    Rows = list(csv.reader(File))
Header, Data = Rows[0], Rows[1:]
Column = Header.index('Langmuir_File')

Changed, Moved, Missing = 0, 0, []
for Row in Data:
    Old = Row[Column] if Column < len(Row) else ''
    if not Old.startswith('Langmuir/'):
        continue
    New = f'DataFrames/{NewFolder}/{Old}'
    Source, Target = MainFolder / Old, MainFolder / New
    if Source.exists():
        Target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(Source), str(Target))
        Moved += 1
    elif not Target.exists():
        Missing.append(Old)
    Row[Column] = New
    Changed += 1

if Changed:
    Backup = MainFolder / 'DataFrames' / f'MasterDataFrame_before_path_fix_{time.strftime("%Y%m%d_%H%M%S")}.csv'
    Backup.parent.mkdir(exist_ok=True)
    shutil.copy2(Master, Backup)
    with open(Master, 'w', newline='', encoding='utf-8') as File:
        csv.writer(File).writerows([Header] + Data)
    print(f'Old copy kept as {Backup}')
print(f'{Changed} rows rewritten to DataFrames/{NewFolder}/Langmuir/..., {Moved} files moved')
for Old in Missing:
    print(f'  not found here (row rewritten anyway): {Old}')
Loose = MainFolder / 'Langmuir'
if Loose.is_dir() and not any(Loose.iterdir()):
    Loose.rmdir()
    print('Removed the empty Langmuir folder from the main folder')
