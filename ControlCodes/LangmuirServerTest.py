# -*- coding: utf-8 -*-
"""
LangmuirServerTest.py: does the Impedans software stay open through several scans started over its server?

The GUI starts Langmuir scans one after another through the Impedans server (File -> Server in the
Impedans software). If the software closes partway, run this to see where: it starts Scans scans in a
row and prints, with the time, every request it sends, how long the software took to answer and what it
said. No request is cut off from this end: it waits as long as each answer takes.

What it has shown so far: the request to start a scan is answered only once the scan has finished
(about 6.5 s), and the software sometimes drops a start request at once without starting a scan
(ConnectionResetError 10054) but stays open. So when a start request is dropped, this checks whether a
scan started anyway and, if not, tries again after RetryWaits[0] s, then RetryWaits[1] s, ... The
printout says which try worked and how long after the last scan, to see whether retrying is enough.

SettleCheck: how long after a scan does the Impedans software take to analyse it? ControlFunctions waits
LangmuirSettleTime s (2 s) after every scan before reading Vp, Ne and Te. With SettleCheck = True this
reads /data right after each scan and then every SettleCheckStep s, prints the values each time and says
when they reached their final values. If that is always at the first read, LangmuirSettleTime can be
made much shorter. For this the PLASMA HAS TO BE ON (with no plasma the values are all nan).

Before running it:
  - the Impedans software open, the probe connected and File -> Server turned on
  - ChamberControlGUI closed (it asks the server every 10 s, and only this should talk to it)
  - no plasma is needed unless SettleCheck = True: then it is, so the analysis gives real values

Run it in Spyder, or from the main folder:  python ControlCodes\\LangmuirServerTest.py
Then send the whole printout.
"""

import pathlib
import sys
import threading
import time

import requests

# Main directory = the folder above ControlCodes, so ControlFunctions can be imported from anywhere
MainFolder = pathlib.Path(__file__).resolve().parents[1]
if str(MainFolder) not in sys.path:
    sys.path.insert(0, str(MainFolder))

import ControlFunctions as ConF

#%% Settings
URL = ConF.LangmuirURL      # set in ControlFunctions.py
Scans = 5                   # scans to start, one after another
RetryWaits = [1, 2, 4, 8, 15]   # s to wait before each new try when the software drops a start request:
                                # 1 s before the 2nd try, 2 s before the 3rd, ... (6 tries in all here)
AskWhileScanning = True     # True: ask every PollPeriod s whether the scan has finished, as the GUI does.
                            # False: ask nothing for ScanSeconds after starting a scan, to see whether the
                            # questions during a scan are what upsets the software
PollPeriod = 1.0            # s between questions while a scan runs (AskWhileScanning = True)
ScanSeconds = 20            # s to ask nothing after starting a scan (AskWhileScanning = False): longer than a scan
SettleTime = 2.0            # s to wait after the scan finishes before reading it
GapSeconds = 0.0            # s between reading one scan and starting the next (the GUI starts it right away)
PollAfterAnswer = False     # False: once the start request is answered the scan has finished, so don't ask (as
                            # the GUI now does). True: still ask whether it has finished, as the GUI used to
SettleCheck = True          # True: find how long the analysis takes (see above; needs the plasma on).
                            # False: wait SettleTime s, then read the scan once, as the GUI does
SettleCheckSeconds = 3.0    # s after the scan to keep reading (SettleCheck = True)
SettleCheckStep = 0.5       # s between those reads
MaxAnswerWait = 120         # s to wait for one answer before giving up on it (the request is left open)

#%% Test
T0 = time.time()

def Say(Text):
    print(f'[{time.time() - T0:7.2f} s] {Text}', flush=True)

def Short(e):
    """How a request failed, in a few words."""
    Text = str(e)
    if 'refused' in Text or '10061' in Text:
        return 'connection refused: the Impedans server is not running'
    if any(Word in Text for Word in ('reset', '10054', 'aborted', 'RemoteDisconnected')):
        return 'dropped: the software closed the connection without answering'
    return f'{type(e).__name__}: {Text[:300]}'

def Ask(Method, Path, **Args):
    """Send one request and wait for the answer, saying so every 10 s while there is none.
    Returns (reply, seconds it took). Raises if it fails or no answer comes within MaxAnswerWait s."""
    Result = {}
    def Send():
        try:   # 5 s to connect, no limit on the answer
            Result['Reply'] = requests.request(Method, URL + Path, timeout=(5, None), **Args)
        except Exception as e:
            Result['Error'] = e
    Name = f"{Method} {Path}" + (f" {Args['data']}" if 'data' in Args else '')
    Start = time.time()
    Thread = threading.Thread(target=Send, daemon=True)
    Thread.start()
    while True:
        Thread.join(10)
        Took = time.time() - Start
        if not Thread.is_alive():
            break
        Say(f'{Name}: still no answer after {Took:.0f} s')
        if Took > MaxAnswerWait:
            raise TimeoutError(f'{Name}: no answer after {MaxAnswerWait} s')
    if 'Error' in Result:
        Say(f'{Name}: FAILED after {Took:.2f} s: {Short(Result["Error"])}')
        raise Result['Error']
    return Result['Reply'], Took

def Describe(Reply):
    """(running, first Current list, text) from a /data reply."""
    D = Reply.json()
    Running = str(D.get('scan_running')).strip().lower() == 'true'
    try:
        Scan = D['data'][0][0]
    except (KeyError, IndexError, TypeError):
        return Running, None, f'scan_running {D.get("scan_running")!r}, no scan data'
    Values = {k.strip(): v for k, v in Scan.items() if not isinstance(v, list)}
    return Running, Scan.get('Current'), (
        f'scan_running {D.get("scan_running")!r}, {len(D["data"])} position(s) x {len(D["data"][0])} time(s), '
        f'{len(Scan.get("Voltage") or [])} points, Vp {Values.get("Vp")}, Ne {Values.get("Ne")}, '
        f'kTe {Values.get("EEPF_kTe")}')

def Analysis(Reply):
    """The analysis values of the first scan in a /data reply, to see when they change."""
    try:
        Scan = Reply.json()['data'][0][0]
    except (KeyError, IndexError, TypeError, ValueError):
        return None
    Values = {k.strip(): v for k, v in Scan.items() if not isinstance(v, list)}
    return tuple(str(Values.get(k)) for k in ('Vp', 'Vf', 'Ne', 'EEPF_kTe'))

ReadyTimes = []   # per scan (SettleCheck): s after the scan ended at which the values were final

def WatchAnalysis(Ended):
    """SettleCheck: read /data right away and every SettleCheckStep s until SettleCheckSeconds s after the scan
    ended (Ended), printing the values each time. Returns the last read's Current."""
    Seen = []
    while True:
        Reply, Took = Ask('GET', '/data')
        Since = time.time() - Ended
        Running, Current, Text = Describe(Reply)
        Say(f'GET /data, {Since:.2f} s after the scan ended: answered in {Took:.2f} s: {Text}')
        Seen.append((Since, Analysis(Reply)))
        if Since >= SettleCheckSeconds:
            break
        time.sleep(SettleCheckStep)
    Final = Seen[-1][1]
    Ready = next(t for t, v in Seen if v == Final)
    ReadyTimes.append(Ready)
    Changed = len({v for _, v in Seen}) > 1
    Say(f'The values were final {Ready:.2f} s after the scan ended'
        + (' (they changed in between)' if Changed else ' (the same at every read)'))
    return Current

def GetData(Label=''):
    Reply, Took = Ask('GET', '/data')
    Running, Current, Text = Describe(Reply)
    Say(f'GET /data{Label}: answered in {Took:.2f} s: {Text}')
    return Running, Current

def StartScan(Current, LastEnd):
    """Ask the software to start a scan. Each time it drops the request: if no scan started anyway, wait the
    next of RetryWaits and try again. Returns (tries it took, whether the start request was answered).
    Current: the last scan's current, to tell whether a new scan started. LastEnd: when the last scan ended."""
    Tries = len(RetryWaits) + 1
    for Try in range(1, Tries + 1):
        Since = '' if LastEnd is None else f', {time.time() - LastEnd:.1f} s after the last scan ended'
        Say(f'Start request, try {Try} of {Tries}{Since}')
        try:
            Reply, Took = Ask('POST', '/', data={'scan': 'true'})
            Say(f'POST / (start a scan): answered in {Took:.2f} s: HTTP {Reply.status_code}, '
                f'reply {Reply.text[:200]!r}')
            return Try, True
        except requests.exceptions.ConnectionError:
            pass   # Ask has said how; a server that has gone fails the GetData below too
        Running, NewCurrent = GetData(' (did a scan start anyway?)')
        if Running or NewCurrent != Current:
            Say('A scan started even though the start request was dropped')
            return Try, False
        if Try < Tries:
            Say(f'No scan started: trying again in {RetryWaits[Try - 1]:g} s')
            time.sleep(RetryWaits[Try - 1])
    raise ConnectionError(f'the software dropped all {Tries} start requests')

TriesNeeded = []   # per scan: how many start requests it took

def Run():
    Say(f'Impedans server at {URL}: {Scans} scans, '
        + (f'asking every {PollPeriod:g} s while a scan runs' if AskWhileScanning
           else f'asking nothing for {ScanSeconds:g} s after starting a scan')
        + f', retrying a dropped start request after {", ".join(f"{w:g}" for w in RetryWaits)} s')
    Reply, Took = Ask('GET', '/info')
    Say(f'GET /info: answered in {Took:.2f} s: {Reply.text.strip()[:200]}')
    _, Current = GetData(' (the last scan)')
    LastEnd = None
    for n in range(1, Scans + 1):
        Say(f'---------- scan {n} of {Scans} ----------')
        Try, Answered = StartScan(Current, LastEnd)
        TriesNeeded.append(Try)
        Started = time.time()
        if Answered and not PollAfterAnswer:
            LastEnd = time.time()
            Say('The start request was answered, so the scan has finished')
        elif AskWhileScanning:
            SawRunning = False
            while True:
                time.sleep(PollPeriod)
                Running, NewCurrent = GetData()
                SawRunning = SawRunning or Running
                if not Running and (SawRunning or NewCurrent != Current):
                    break
                if time.time() - Started > 300:
                    raise TimeoutError('the scan had not finished after 300 s')
            LastEnd = time.time()
            Say(f'The scan has finished ({time.time() - Started:.1f} s after '
                + ('the start request was answered)' if Answered else 'it was seen to start)'))
        else:
            Say(f'Asking nothing for {ScanSeconds:g} s')
            time.sleep(ScanSeconds)
            LastEnd = time.time()
        if SettleCheck:
            Current = WatchAnalysis(LastEnd)
        else:
            Say(f'Waiting {SettleTime:g} s for the analysis')
            time.sleep(SettleTime)
            _, Current = GetData(' (the finished scan)')
        if n < Scans and GapSeconds > 0:
            Say(f'Waiting {GapSeconds:g} s before the next scan')
            time.sleep(GapSeconds)
    Say(f'All {Scans} scans ran, and the Impedans software still answers.')

try:
    Run()
except Exception as e:
    Say(f'STOPPED: {Short(e)}')
    time.sleep(2)
    try:
        requests.get(URL + '/info', timeout=(5, 10))
        Say('The server still answers /info.')
    except Exception:
        Say('The server no longer answers: the Impedans software (or its server) has closed.')
if TriesNeeded:
    Say('Start requests each scan needed: ' + ', '.join(f'scan {n}: {t}' for n, t in enumerate(TriesNeeded, 1)))
if ReadyTimes:
    Say('Analysis values final after (s): ' + ', '.join(f'scan {n}: {t:.2f}' for n, t in enumerate(ReadyTimes, 1))
        + f'. Longest {max(ReadyTimes):.2f} s: LangmuirSettleTime in ControlFunctions.py could be about that'
        + ' plus 0.5 s')
