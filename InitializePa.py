# -*- coding: utf-8 -*-
"""
Created on Wed Apr 15 14:30:10 2026

@author: dptro
"""

# logger.py
#
# 20210120 - rev_dly 0.2
#
# 20201116 - rev_thld 200 - for controller testing only.
#
# 20201111 - thermlim 75, rev_thld 150, rev_dly 0.1
#
# TODO: config should be modified for 500W model
#
# Version 0.3.1 10/01/2020
# - added fa (failure analysis stat and DAC4 log)
#pf
# - handle "30Vin" -> "PA Vin" change for both setbias and statlog
# - changed config parameters for 250W (REV_THLD 200, REV_DLY 0.01)
#
# Version 0.3.0 9/30/2020
# - bugfix: sweep previously required that new freq was closer to 2450 than old freq
# - sweep no longer turns rf on or off. Requires rf to be on prior to sweep.
# - added pvd (Power vs DAC4)
# - added flog
# - added pulse
# - added chamber and process
# - changed to add more power levels for powlog
#
# Version 0.2.9 12/27/2019
# - added vco
#
# Version 0.2.8 9/19/2019
# - added menu option for rescan
# - tweaked sweep parameters
#
# Version 0.2.7 9/6/2019
# - added detection for 250W vs 500W
# - powlog goes to 500W for 500W model
#
# Version 0.2.6 5/10/2019
# - changed rfOff to use mode 0 (off) instead of 2 (external trigger)
#   NOTE: This requires explicit use of 'ext' command to setup use with chamber software.
# - bugfix: cycle log was missing header
# - use 921600 baud if available (implemented in VSerialPort.py)
#
# Version 0.2.5 4/24/2019
# - fixed buf in on <time>
#
# Version 0.2.4 4/3/2019
# - added powLog that sweeps DAC vs POW across Freq
# - OEN is not set to 2 when on
# - added cycle for RF on/off cycling
# - added logging to cycle
# - added support for sweep using POW DEL instead of FOR
# - added "single" command to force saving to single file
# - added setbias to set bias (gets called during config)
#pow for 10
# Version 0.2.3 3/14/2019
# - adjusted sweep number of tries to 25
# - made sweep fp tolerance +/- 5% or pow specified
#
# Version 0.2.2 3/13/2019
# - sweep now dynamically waits for FP to reach setpoint
# - sweep does not have fixed delays (needs firmware 0.10ma or later)
#
# Version 0.2.1 3/1/2019
# - added 'sweep' to find optimum 

# - bugfix: 'pf' displayed wrong resonator numbers 

# Version 0.2.0 2/27/2019
# - added 'pf' to show power and frequency of selected PAs
# - added 'rescan' to allow rescanning all devices w/o leaving logger
# - fixed log counters for recipe, cycle
# - split date and time into separate columns in logs
# - cleaned up consistency between log and slog
# - added hidden option 'userfile' forces single file for logs
# - removed 'no0'
#
# Version 0.1.6 2/20/2019
# - added "slog". Logs all data from STAT as of 0.10lc)
# - now resonators are mapped from NAME assumes "<serial>-res<#>"
# - "help" shows the first PA's help menu
# - change "s#" to just "#" for selection
# - change "all" to just "a" for selecting all
# - (internal) now all routines use paList. This reduces redundant code.
#
# Version 0.1.5 1/9/2019
# - split logging files to multiple csv files
#
# Version 0.1.4   12/21/2018
# - defaults to logging all records
# - added no0 command to allow skipping records where FP=0
# - removed "Characters read" debug message
#
# Version 0.1.3   12/21/2018
# - changed off command to be RFON ext. Needed for recipe running.
# - added poff and pon commands
# - changed logging to skip records where FP=0
#
# Version 0.1.2   9/21/2018
# - fixed "on" and "off" commands
# 
# Version 0.1.1   9/20/2018
# - fixed indexes in output
# - handle processor reset "Restarting from PowerUp"
# - handle no response
# 
# Version 0.1   9/19/2018
# - added logging for Forward, Reflected, Temperature for all PAs
# 
# TODO:
# - put UI and commands on separate threads
# - log exceptions in separate file
# - why is temperature sometimes 236

import VSerialPort
from VSerialPort import PortStatus, PAModel
import re
from time import perf_counter, sleep
from collections import deque
from datetime import datetime
import time
import csv
from msvcrt import kbhit, getch
from pathlib import Path
from os import path
import sys 
import ControlFunctions as ConF

MAX_RESONATORS = 19

def printPowFreq():
    global paList
    print("Res Power   Freq")
    print("--- ------- --------")
    powers = []
    for pa in paList:
        pa.write(b'pow\r')
    s = b'(?<=POWER )\d+ [A-Z]{3}'
    p = re.compile(s)
    for pa in paList:
        buf = pa.read(100)
        m = p.search(buf)
        powers.append(m.group(0).decode())
    for pa in paList:
        pa.write(b'F\r')
    s = b'(?<= Act )\d+(\.?\d*)'
    p = re.compile(s)
    for pa in paList:
        buf = pa.read(100)
        m = p.search(buf)
        print(f'{pa.resonator:3} {powers.pop(0):>7} {m.group(0).decode()}')

def getFRTAll():
    global paList
    for pa in paList:
        pa.write(b'FRT\r')
    now = datetime.now().isoformat(' ',timespec='milliseconds')
    for pa in paList:
        s = pa.read(21)
        frt = (int(s[5:8]), int(s[9:12]), int(s[13:16]))
        print(now, pa.name, *frt)

def log():
    global paList, userfile
    keep_logging = True
    runN,cycN,ptN,rowN=1,1,1,0
    t0=None # scope needs to be maintained across loops
    logfile=None # scope needs to be maintained across loops
    prevAnyOn = False
    everOn = False
    rcpEnd = False
    newCycle = True
    labels = ["Date","Time","Res","PA_Serial","Forward Power","Reverse Power","THERM3","Run","Cycle","Point"]

    print(f"Logging started.  Press [Enter] to stop.")
    while (keep_logging):
        newRecords = []
        for pa in paList:
            pa.write(b'FRT\r')
        now = datetime.now()
        isodate = now.strftime('%Y-%m-%d')
        isotime = now.strftime('%H:%M:%S.%f')[:-3]
        for pa in paList:
            s = pa.read(21)
            try:
                frt = (int(s[5:8]), int(s[9:12]), int(s[13:16]))                            
                if frt[0]>0: #uwave on , record data
                    rec = isodate, isotime, pa.resonator, pa.serial, *frt
                    newRecords.append(rec)
            except ValueError:
                s2 = s + pa.read(300)
                if (len(s2) == 0):
                    buf = "<no response>"
                else:
                    buf = s2.decode('utf-8', 'ignore')
                print(f"{pa.resonator}: {buf}")
        if newRecords: # if any of the PAs were powered
            everOn = True
            prevAnyOn = True
            rcpEnd = False
            if rowN==0:
                if userfile is not None:
                    logfile=userfile + '-log.csv'
                else:
                    logfile=now.strftime('%Y-%m-%d-%H-%M-%S')+'-log.csv'
                print(f"Writing to {logfile}")
            if newCycle:
                print(f"  Cycle: {cycN}")
                newCycle = False
            try:
                with open(logfile, 'a', newline='') as csvfile:
                    logwriter = csv.writer(csvfile, dialect='excel')
                    if rowN==0:
                        logwriter.writerow(labels)
                        rowN += 1
                    for rec in range(len(newRecords)):
                        logwriter.writerow([*newRecords[rec], runN, cycN, ptN])
                        ptN += 1
                        rowN += 1
            except PermissionError:
                print(f"File {logfile} cannot be opened. It may be open be another application")
                keep_logging = False
        elif everOn: # else none of the PAs were powered this iteration
            if prevAnyOn:           
                t0=datetime.now()
                cycN += 1
                newCycle = True
                prevAnyOn = False
            elif not rcpEnd and (datetime.now() - t0).seconds > 200: # end of recipe
                print(f"  Recipe {runN} finished")
                rcpEnd = True
                runN += 1
                cycN = 1
                newCycle = True
                ptN = 1
                if not userfile and rowN >= 50000:
                    rowN = 0

        # check for keystroke to end loop
        if kbhit():
            getch()  # throw away keystroke
            keep_logging = False

# Schema used to parse STAT response
statSchema = [
["FWBuild","(?<=version )\S+(?=\s+Build)",0],
["HWRev","(?<=indicate version )\S+",0],
["24Vin_V","(?<=24Vin)\s+(\S+)\s+(?=V)",1],
["24Vin_A","(?<=24Ain)\s+(\S+)\s+(?=A)",1],
["32Vin_V","(?<=( 30Vin|PA Vin))\s+(\S+)\s+(?=V)",2],
["DRVR_A","(?<=DRVR)\s+(\S+)\s+(?=A)",1],
["PA_A","(?<=PA)\s+(\S+)\s+(?=A)",1],
["DRVR_dBm","(?<=DRVR Output)\s+(\S+)\s+(?=dBm)",1],
["For_W","(?<=Forward W)\s+(\S+)\s+(?=W)",1],
["Rev_W","(?<=Reverse W)\s+(\S+)\s+(?=W)",1],
["6V","(?<=\+6V)\s+(\S+)\s+(?=V)",1],
["3_3V","(?<=\+3.3V RF)\s+(\S+)\s+(?=V)",1],
["5V_Bias","(?<=\+5V Bias)\s+(\S+)\s+(?=V)",1],
["5V_RF","(?<=\+5V RF)\s+(\S+)\s+(?=V)",1],
["ATTEN","(?<=ATTEN)\s+(\S+)\s+(?=V)",1],
["PA_Base_Temp","(?<=PA base temp)\s+(\S+)\s+(?=C)",1],
["TEST_ADC","(?<=TEST ADC)\s+(\S+)\s+(?=V)",1],
["INT_Temp","(?<=int_temp)\s+(\S+)\s+(?=C)",1],
["THERM3","(?<=THERM3)\s+(\S+)\s+(?=C)",1],
["TRIP_DRVR_A","(?<=DRVR    current at last trip =)\s*(\S+)\s+(?=Amps)",1],
["TRIP_PA_A","(?<=PA      current at last trip =)\s*(\S+)\s+(?=Amps)",1],
["TRIP_FOR_W","(?<=Current   power at last trip =)\s*(\S+)\s+(?=Watts)",1],
["TRIP_REV_W","(?<=Reflected power at last trip =)\s*(\S+)\s+(?=Watts)",1],
["32V_CONN","(?<=\+32V cable is )\S+",0],
["RF_CONN","(?<=RFOUT cable is )\S+",0],
["DRVR_DETSCALE","(?<=0:    DRVR  DetScale =)\s*(\S+)\s+",1],
["DRVR_ATT","(?<=0:    DRVR  DetScale =)\s*\S+\s+Attenuator = (\S+)",1],
["FWD_DETSCALE","(?<=1: FORWARD  DetScale =)\s*(\S+)\s+",1],
["FWD_ATT","(?<=1: FORWARD  DetScale =)\s*\S+\s+Attenuator = (\S+)",1],
["REV_DETSCALE","(?<=2: REVERSE  DetScale =)\s*(\S+)\s+",1],
["REV_ATT","(?<=2: REVERSE  DetScale =)\s*\S+\s+Attenuator = (\S+)",1],
["DRVRLIM_A","(?<=DRVRLIM )\S+(?=;)",0],
["PALIM_A","(?<=PALIM )\S+(?=;)",0],
["REV_THLD","(?<=REV_THLD )\S+(?=;)",0],
["REV_DLY","(?<=REV_DLY )\S+(?=;)",0],
["KP","(?<=Kp=)\d+.\d+",0],
["KI","(?<=Ki=)\d+.\d+",0]
]

def statlog(fa=False):
    global paList, statSchema, userfile
    t0=datetime.now()#leading timestamp
    rowN = 0
    # Create header for file
    labels = ["Date","Time","Res","PA_SER"]
    for record in statSchema:
        labels.append(record[0])
    labels.append("DAC4")
    if not fa:
        print(f"Logging started.  Press [Enter] to stop.")
    keep_logging = True
    
    while (keep_logging):
        newRecords = []
        # send STAT command(s)
        for pa in paList:
            pa.write(b'STAT\r')
        now = datetime.now()
        isodate = now.strftime('%Y-%m-%d')
        isotime = now.strftime('%H:%M:%S.%f')[:-3]
        sleep(0.3)
        
        # parse response(s) and log
        for pa in paList:
            content = ""
            fields = [isodate, isotime, pa.resonator, pa.serial]
            buf = pa.read(1500)
            if buf:
                content = buf.decode('utf-8', 'ignore')
                for record in statSchema:
                    p = re.compile(record[1])
                    m = p.search(content)
                    if m:
                        fields.append(m.group(record[2]))
                    else:
                        fields.append(None)
                # DAC4
                pa.write(b'DAC\r')
                buf = pa.read(500)
                p = re.compile(b"(?<=DAC4=)\d+")
                m = p.search(buf)
                if m:
                    fields.append(int(m.group()))
                newRecords.append(fields)
        if newRecords:
            if rowN == 0:
                if fa:
                    logfile = "falog.csv"
                    keep_logging = False
                elif userfile is not None:
                    logfile=userfile + '-slog.csv'
                else:
                    logfile=t0.strftime('%Y-%m-%d-%H-%M-%S')+'-slog.csv'
                print(f"Writing to {logfile}")
            try:
                if path.isfile(logfile):    # if logfile already exists
                    rowN = len(open(logfile).readlines())   # set rowN to number of lines in file
                with open(logfile, 'a', newline='') as csvfile:
                    logwriter = csv.writer(csvfile, dialect='excel')
                    if rowN==0:
                        logwriter.writerow(labels)
                        rowN += 1
                    for rec in range(len(newRecords)):
                        logwriter.writerow([*newRecords[rec]])
                        rowN += 1
            except PermissionError:
                print(f"File {logfile} cannot be opened. Another application may have it open")
                keep_logging = False
           
        # check for keystroke to end loop
        if kbhit():
            getch()  # throw away keystroke
            keep_logging = False
        if not userfile and not fa and rowN >= 50000:  # keep file from getting larger than 50000 records
            rowN = 0

def sweepFreq():
    global paList

    now = datetime.now()
    logfile = now.strftime('%Y-%m-%d-%H-%M-%S')+'-sweep.csv'
    labels = ["Date","Time","Res","PA_SER","Cycle","Freq","Fwd","Rev","Temp"]
    newFile = True

    print(f"Sweep started.  Press [Enter] to stop.")
    bAborted = False
    
    # set initial conditions
#    rfOff()
#    powerOn()
    
    # set frequency spaced out evenly around middle freq
    midFreq = 2450.
    freqSpacing = 0.1
    i = 0
    for pa in paList:
        freq = midFreq + (i - int(len(paList)/2)) * freqSpacing
        pa.write(b'F' + str(freq).encode('utf-8') + b'\r')
        i += 1

    # rfOn() # turn RF
    pa.read(500) # clear response buffer
    sleep(0.1) # wait 100ms to stabilize
    
    startFreq = 2400.
    endFreq = 2500.
    incFreq = 1
    numCycles = 1
    numSteps = int((endFreq - startFreq)/incFreq + 1)
    sampleDelay = 0.2
    powThresh = 0.01
    startTime = time.time()
    max_tries = 30
    for pa in paList:
        if bAborted:
            break
            
        # get forward power setpoint
        pa.write(b'POW\r')
        response = pa.read(100).split()
        pow = int(response[2])
        cPowMode = response[3][0:1]
        bForward = True
        if cPowMode == b'F':
            pass
        elif cPowMode == b'D':
            bForward = False
        else:
            print(f"Power mode of PA {pa.resonator} must be set to FOR or DEL. Aborting freq sweep.")
            bAborted = True
            break
        
        powTol = powThresh * pow

        # sweep
        minRev = None
        minRevFreq = None
        minRevFwd = None
        countLowFP = 0 
        for cycN in range(numCycles):
            if bAborted:
                break
            newRecords = []
            freq = startFreq
            for step in range(numSteps):
                if bAborted:
                    break
                freq = startFreq + step * incFreq
                pa.write(b'F' + str(freq).encode('utf-8') + b'\r')
                now = datetime.now()
                isodate = now.strftime('%Y-%m-%d')
                isotime = now.strftime('%H:%M:%S.%f')[:-3]
                sleep(sampleDelay)
                if int(10 * freq) % 10:
                    buf = pa.read(45)
                else:
                    buf = pa.read(41)

                fwd, rev, temp, delta = -99., -99., -99., 99.
                tries = 0
                record = None
                while abs(delta) > powTol and tries < max_tries:
                    pa.write(b'FRT\r')
                    s = pa.read(21)
                    fwd, rev, temp = int(s[5:8]), int(s[9:12]), int(s[13:16])
                    tries += 1
                    if kbhit():
                        getch()  # throw away keystroke
                        bAborted = True
                        print("Aborting sweep.")
                        break
                    if bForward:
                        delta = pow - fwd
                    else:
                        delta = pow - (fwd - rev)
                record = [isodate,isotime,pa.resonator,pa.serial,cycN,freq,fwd,rev,temp]
                newRecords.append(record)
                if abs(delta) > powTol:
                    countLowFP += 1
                elif minRev is None or rev < minRev or (rev == minRev and abs(2450 - freq) < abs(2450 - minRevFreq)):
                    minRev = rev
                    minRevFreq = freq
                    minRevFwd = fwd
            try:
                with open(logfile, 'a', newline='') as csvfile:
                    logwriter = csv.writer(csvfile, dialect='excel')
                    if newFile:
                        logwriter.writerow(labels)
                        newFile = False # prevent label header
                    for rec in range(len(newRecords)):
                        logwriter.writerow([*newRecords[rec]])
            except PermissionError:
                print(f"File {logfile} cannot be opened. Another application may have it open")
                return
        newFreq = 2450 # default to 2450
        if minRevFreq:
            newFreq = minRevFreq
            print(f"{pa.resonator:2}: {minRevFreq} MHz, Fwd {minRevFwd} W, Rev {minRev} W, lowFPcount = {countLowFP}")
        else:
            print(f"{pa.resonator:2}: No frequencies found with reverse power  within tolerance. Setting to 2450.")
        # set to frequency with minimum reverse power
        pa.write(b'F' + str(newFreq).encode('utf-8') + b'\r')
        pa.read(45)
        
    totalTime = time.time() - startTime
    print(f"Total time = {totalTime:0.1f} seconds")
#    rfOff()

def getDAC4():
    global paList

    if len(paList) != 1:
        print("getDAC4 must only be called when one PA is selected")
        return -1

    dac = 0
    pa = paList[0]
    pa.write(b'DAC\r')
    buf = pa.read(500)
    p = re.compile(b"(?<=DAC4=)\d+")
    m = p.search(buf)
    if m:
        dac = int(m.group())
    return dac

pvdMaxPow = 250
pvdDacInc = 10
pvdDacMin = 2000

def powVsDac(resp_tail):
    global paList, pvdMaxPow, pvdDacInc
    
    if len(paList) != 1:
        print("powVsDac can only be run on a single resonator")
        return
    pa = paList[0]

    # parse arguments
    params = resp_tail.split()
    if len(params) > 2:
        print("Invalid arguments.\nCorrect usage: pvd <max_power> <DAC4_increment>")
        return
    if len(params) >= 1:
        try:
            maxPow = int(params[0])
            pvdMaxPow = maxPow
            if len(params) >= 2:
                dacInc = int(params[1])
                pvdDacInc = dacInc
        except ValueError:
            print(f"Invalid arguments: {resp_tail}\nOnly integer arguments are allowed.")
            return

    MAXPOW = 500 if pa.model == PAModel.D2_500W else 250
    if pvdDacInc < 1:
        print("Invalid argument: <DAC4_increment> must be positive")
        return

    if pvdMaxPow > MAXPOW:
        print(f"Invalid argument: <max_power> exceeds limit for this model.\nSetting <max_power> to {MAXPOW}")
        pvdMaxPow = MAXPOW

    powerOn()
    rfOff()
    pa.write(b'POW OFF\r')
    pa.read(500)

    now = datetime.now()
    logfile = now.strftime('%y%m%d%H%M%S ') + 'powVsDac.csv'
    header1 = [pa.serial, now.strftime('%Y-%m-%d'), now.strftime('%H:%M:%S')]
    header2 = ["Freq","DAC4","Forward", "Reflected", "Temp"]
    bWriteHeader = True

    print(f"powlog started.  Press [Enter] to stop.")
    bAborted = False
  
    for freq in range(2400, 2501, 10):
        if bAborted:
            break
        pa.write(b'F' + str(freq).encode('utf-8') + b'\r')
        sleep(0.2)
        pa.read(500)
        print(f"F = {freq}. Press <Enter> when ready.")
        input()
        rfOn()
        pa.write(b'POW OFF\r')
        pa.read(500)
        newRecords = []
        plasmaVisible = 0
        dacTop = 4090   # only used if loop never reaches power
        for dac in range(pvdDacMin,4095,pvdDacInc):
            pa.write(b'DAC4 ' + str(dac).encode('utf-8') + b'\r')
            pa.read(500)
            pa.write(b'FRT\r')
            s = pa.read(21)
            frt = (int(s[5:8]), int(s[9:12]), int(s[13:16]))
            record = [freq,dac,frt[0],frt[1],frt[2],plasmaVisible]
            print(record)
            newRecords.append(record)
            if frt[0] >= pvdMaxPow:
                dacTop = dac
                pa.write(b'DAC4 0\r')
                pa.read(500)
                break
            if kbhit():
                ch = getch()  # throw away keystroke
                if ch == b's':
                    plasmaVisible = 1
                    print("Plasma visible")
                elif ch == b'd':
                    plasmaVisible = 0
                    print("Plasma off")
                else:
                    bAborted = True
                    print("Aborting powVsDac.")
                    break

        if not bAborted:
            for dac in range(dacTop, pvdDacMin, -pvdDacInc):
                pa.write(b'DAC4 ' + str(dac).encode('utf-8') + b'\r')
                pa.read(500)
                pa.write(b'FRT\r')
                s = pa.read(21)
                frt = (int(s[5:8]), int(s[9:12]), int(s[13:16]))
                record = [freq,dac,frt[0],frt[1],frt[2],plasmaVisible]
                print(record)
                newRecords.append(record)
                if kbhit():
                    ch = getch()  # throw away keystroke
                    if ch == b's':
                        plasmaVisible = 1
                        print("Plasma visible")
                    elif ch == b'd':
                        plasmaVisible = 0
                        print("Plasma off")
                    else:
                        bAborted = True
                        print("Aborting powVsDac.")
                        break
        rfOff()
        sleep(0.5)
        try:
            with open(logfile, 'a', newline='') as csvfile:
                logwriter = csv.writer(csvfile, dialect='excel')
                if bWriteHeader:
                    logwriter.writerow(header1)
                    logwriter.writerow(header2)
                    bWriteHeader = False
                for rec in range(len(newRecords)):
                    logwriter.writerow([*newRecords[rec]])
        except PermissionError:
            print(f"File {logfile} cannot be opened. Another application may have it open")
            break
            
    rfOff()
    pa.write(b'DAC4 0\r')
    pa.read(500)


def powLog():
    global paList

    if len(paList) != 1:
        print("powlog can only be run on a single resonator")
        return
        
    pa = paList[0]
    
    now = datetime.now()
    logfile = 'powlog.csv'
    isodate = now.strftime('%Y-%m-%d')
    isotime = now.strftime('%H:%M:%S.%f')[:-3]
    labels = ["Date","Time","PA_SER","Freq","FwdSP","DAC4","Fwd","Rev","Temp"]
    bWriteHeader = False

    # remember forward power so it can be restored later
    pa.write(b'POW\r')
    buf = pa.read(100)
    p = re.compile(b"(?<=POWER )\d+")
    m = p.search(buf)
    powSaved = m.group(0)
    
    print(f"powlog started.  Press [Enter] to stop.")
    bAborted = False
    
    # set initial conditions
    rfOff()
    powerOn()

    # turn RF on and clear response buffer
    rfOn()
    sleep(1) # wait 1s to stabilize
    
    startFreq = 2400
    endFreq = 2500
    incFreq = 10
    numCycles = 1
    numSteps = int((endFreq - startFreq)/incFreq + 1)
    fwdThresh = 0.01
    max_tries = 20
    powLevels = range(50,250,10)
    if pa.model == PAModel.D2_500W:
        powLevels = range(50,500,50)
    startTime = time.time()
    
    # loop
    for cycN in range(numCycles):
        if bAborted:
            break
        newRecords = []
        freq = startFreq
        for step in range(numSteps):
            if bAborted:
                break
            freq = startFreq + step * incFreq
            print(f"Frequency {freq}")
            pa.write(b'F' + str(freq).encode('utf-8') + b'\r')
            buf = pa.read(45)
            sleep(0.1)

            for pow in powLevels:
                if bAborted:
                    break
                pa.write(b'POW' + str(pow).encode('utf-8') + b'\r')
                buf = pa.read(100)
                sleep(0.1)
                fwdTol = fwdThresh * pow
                fwd, rev, temp = 0, 0, 0
                tries = 0
                while abs(pow - fwd) > fwdTol  and tries < max_tries:
                    pa.write(b'FRT\r')
                    s = pa.read(21)
                    fwd, rev, temp = int(s[5:8]), int(s[9:12]), int(s[13:16])
                    dac4 = getDAC4()
                    tries += 1
                    if kbhit():
                        getch()  # throw away keystroke
                        bAborted = True
                        print("Aborting powlog.")
                        break
                record = [isodate,isotime,pa.serial,freq,pow,dac4,fwd,rev,temp]
                print(record)
                if abs(pow - fwd) > fwdTol:
                    print("*** Could not reach power ***")
                newRecords.append(record)
        if not bWriteHeader:
            logpath = Path(logfile)
            bWriteHeader = not logpath.exists()
            print(f"{bWriteHeader}:{logpath}")
        try:
            with open(logfile, 'a', newline='') as csvfile:
                logwriter = csv.writer(csvfile, dialect='excel')
                if bWriteHeader: # if file doesn't exist, write header
                    logwriter.writerow(labels)
                    bWriteHeader = False
                for rec in range(len(newRecords)):
                    logwriter.writerow([*newRecords[rec]])
        except PermissionError:
            print(f"File {logfile} cannot be opened. Another application may have it open")
            return
    totalTime = time.time() - startTime
    print(f"Total time = {totalTime:0.1f} seconds")

    # restore original settings
    pa.write(b'POW' + powSaved + b'\r') # original power
    rfOff()

def get32V():
    global paList
    pa = paList[0]
    pa.write(b"STAT\r")
    sleep(0.1)
    buf = pa.read(1600)
    p = re.compile(b"(?<=( 30Vin|PA Vin))\s+(\S+)\s+(?=V)")
    m = p.search(buf)
    v32 = -1.
    if m:
        v32 = float(m.group(2))
    return v32
 
def getDrvrBias():   
    global paList
    pa = paList[0]
    pa.write(b"STAT\r")
    sleep(0.1)
    buf = pa.read(1600)
    p = re.compile(b"(?<=DRVR)\s+(\S+)\s+(?=A)")
    m = p.search(buf)
    drvrBias = -1.
    if m:
        drvrBias = float(m.group(1))
    return drvrBias
    
def getPABias():   
    global paList
    pa = paList[0]
    pa.write(b"STAT\r")
    sleep(0.1)
    buf = pa.read(1600)
    p = re.compile(b"(?<=PA)\s+(\S+)\s+(?=A)")
    m = p.search(buf)
    paBias = -1.
    if m:
        paBias = float(m.group(1))
    return paBias

def setDAC(dacNum, dac):
    global paList
    pa = paList[0]
    s = "DAC" + str(dacNum) + " " + str(dac) + "\r"
    pa.write(s.encode('utf-8'))
    pa.read(500)
    
def findBias(biasFunc, dacNum, target, initial_value):
    global paList
    pa = paList[0]
    bSuccess = False
    bContinueSearch = True
    steps = [1, 10, 100]
    stepIndex = len(steps) - 1
    maxDAC = 4095
    dac = initial_value
    meas = 0. # measured current
    while bContinueSearch and not bSuccess:
        dac = min(dac + steps[stepIndex], maxDAC)
        setDAC(dacNum, dac)
        prev = meas
        meas = biasFunc()
        print(f"DAC({dacNum}) {dac} {meas}A")
        if meas == -1.:
            print("Bad bias value read.")
            break
        
        if meas == target:
            bSuccess = True
        if meas > target:
            if stepIndex > 0:
                dac = dac - steps[stepIndex]
                stepIndex = stepIndex - 1
            else:
                if (meas - target) > (target - prev):
                    dac = dac - 1
                    bSuccess = True
        elif dac == maxDAC and meas < target:  # low current with max DAC reached
                break
        if kbhit():
            getch()  # throw away keystroke
            bContinueSearch = False
            print("Aborting bias search.")
            break
    if bSuccess:
        print(f"=== Bias setting found ===")
        setDAC(dacNum, dac)
    else:
        print("!!! Bias setting FAILED !!!")
        setDAC(dacNum, 0)

    return bSuccess   

def setBias():
    global paList

    if len(paList) != 1:
        print("config can only be run on a single resonator")
        return
    pa = paList[0]

    bSuccess = False

    # Check 32V power
    v32 = get32V()
    if 31. < v32 < 33.:
        # Current targets in Amps
        targetDrvr = 0.1
        targetPA = 0.3
        timeStep = 0.1 # seconds
        
        # Initialize
        pa.write(b"PDN0\rOEN0\rRFON0\rDAC1 0\rTRIPR\rDAC0 0\rPAON1\r")
        pa.read(1000)
        sleep(1)

        bSuccess = findBias(getDrvrBias, 0, targetDrvr, 1800) and \
                   findBias(getPABias, 1, targetPA, 1000)

        # restore settings
        pa.write(b"PDN1\rOEN2\rRFON0\r")
        pa.read(1000)
    else:
        print(f"!!! Unable to set bias because 32V is out of range: {v32}V !!!")
        
    return bSuccess
            
def config():
    global paList

    if len(paList) != 1:
        print("config can only be run on a single resonator")
        return

    pa = paList[0]
    pa.write(b'DRVRLIM1.3\rPALIM 20\rREV_THLD 200\rREV_DLY0.2\rTRIPR\rSERD3\rser_thld 1.5\rCALA1 47\rCALA2 47\rTHERMLIM 75\r')
    buf = pa.read(5000)
    print(buf)
    setBias()

def powerOn():
    global paList
    for pa in paList:
        pa.write(b'PDN1\rOEN2\rPAON1\r')
    print("Power On")
    for pa in paList:
        pa.read(100)

def powerOff():
    global paList
    for pa in paList:
        pa.write(b'PDN0\rOEN0\rPAON0\r')
    print("Power Off")
    for pa in paList:
        pa.read(100)

def rfOn():
    global paList
    for pa in paList:
        pa.write(b'RFON1\r')
    print("RF ON")
    for pa in paList:
        pa.read(100)

def rfOff():
    global paList
    for pa in paList:
        pa.write(b'RFON0\r')
    print("RF OFF")
    for pa in paList:
        pa.read(100)

def rfExt():
    global paList
    for pa in paList:
        pa.write(b'RFON2\r')
    print("RF EXT")
    for pa in paList:
        pa.read(100)
    

def rfOnTime(duration):
    global paList
    # turn on for x seconds
    # read argument
    try:
        on_period = float(duration)
    except ValueError:
        print( "*** Invalid Command! ***" )
        return
    # RF on
    for pa in paList:
        pa.write(b'RFON1\r')
    start = perf_counter()
    print("RF ON for %.1f seconds" % on_period)
    # clear input buffer
    for pa in paList:
        pa.read(100)
    now = perf_counter()
    remaining = on_period - (now - start)
    if remaining > 0.:
        sleep(remaining)
    for pa in paList:
        pa.write(b'RFON0\r')
    print("RF OFF")
    # clear buffer
    for pa in paList:
        pa.read(100)
    
def cycle(cycle_args):
    global paList, cycleTotalTime, cycleOnTime, cycleOffTime

    now = datetime.now()
    logfile = now.strftime('%Y-%m-%d-%H-%M-%S')+'-cyclog.csv'
    logpath = Path(logfile) # used to test if file exists
    labels = ["Date","Time","PA_SER","Res","Timer","Fwd","Rev","DAC4","FwdSP","I_PA","32V"]
    NUM_FIELDS = len(labels)
    bArgsGood = True
    bContinueCycling = True
    bOneMoreCycle = False
    for argNum in range(len(cycle_args)):
        try:
            fArg = float(cycle_args[argNum])
        except ValueError:
            print("Invalid arguments. Usage: cycle <total time> <on time> <off time>")
            bArgsGood = False
            break
        
        if argNum == 0:
            cycleTotalTime = fArg
            if cycleTotalTime <0. or cycleTotalTime>1000000.:
                print("Total time must be within 0 to 1000000 seconds")
                bArgsGood=False
                break
        if argNum == 1:
            cycleOnTime = fArg
            if cycleOnTime <=0. or cycleOnTime>cycleTotalTime:
                print("On time must be within 0 to <total time> seconds")
                bArgsGood=False
                break
            if len(cycle_args) == 2:
                cycleOffTime = cycleOnTime
        if argNum == 2:
            cycleOffTime = fArg
            if cycleOffTime <=0. or cycleOffTime>cycleTotalTime:
                print("On time must be within 0 to <total time> seconds")
                bArgsGood=False
                break
        if argNum > 2:
            print("Too many arguments. Usage: cycle <total time> <on time> <off time>")
            bArgsGood = False
            break
            
    if bArgsGood:
        for pa in paList:
            pa.write(b'logging int250 comma on\r')
            pa.read(500)
        print(f"Cycle beginning: {cycleTotalTime:0.1f}s total, {cycleOnTime:0.1f}s on, {cycleOffTime:0.1f}s off. (Press any key to abort)")
        now = perf_counter()
        finish = now + cycleTotalTime
        nextTime = now
        cycleRFisOn = False
        while bContinueCycling:
            if now > finish:
                bContinueCycling = False
            elif now > nextTime:
                if cycleRFisOn:
                    # start RF off phase
                    nextTime = nextTime + cycleOffTime
                    rfOff()
                else:
                    # start RF on phase
                    nextTime = nextTime + cycleOnTime
                    rfOn()
                cycleRFisOn = not cycleRFisOn
            sleep(0.1)
            if kbhit():
                getch()  # throw away keystroke
                print("Cycle aborted")
                bContinueCycling = False
            if not bContinueCycling:
                if cycleRFisOn:
                    rfOff()

            newRecords = []
            for pa in paList:
                pa.write(b'logging read\r')
                lognow = datetime.now()
                isodate = lognow.strftime('%Y-%m-%d')
                isotime = lognow.strftime('%H:%M:%S.%f')[:-3]
                buf = pa.read(5000)
                lines = buf.splitlines()
                for line in lines:
                    if line[:1] == b'l': # skip 'logging...'
                        continue
                    elif line == b'' or line == b'->':
                        break
                    record = [isodate, isotime, pa.serial, pa.resonator]
                    try:
                        record.extend([float(f) for f in line.split(b',')])
                    except ValueError:
                        pass
                    if len(record) == NUM_FIELDS:
                        newRecords.append(record)
            bWriteHeader = not logpath.exists()
            try:
                with open(logfile, 'a', newline='') as csvfile:
                    logwriter = csv.writer(csvfile, dialect='excel')
                    if bWriteHeader: # if file was new, write header
                        logwriter.writerow(labels)
                    for rec in newRecords:
                        logwriter.writerow(rec)
            except PermissionError:
                print(f"File {logfile} cannot be opened. Another application may have it open")
            now = perf_counter()
        for pa in paList:
            pa.write(b'logging off\r')
            clear_read_buffer()

def clear_read_buffer():
    global paList
    for pa in paList:
        pa.reset_input_buffer()
    # There are problems with reset_input_buffer(). It doesn't flush in one shot.
    # This delay and 2nd reset_input_buffer make it work. (It's magic!!!)
    sleep(0.1)
    for pa in paList:
        pa.reset_input_buffer()

def flog(params):
    global chamber, process
    if not chamber or not process:
        prompt_for_header()
    interval = 1
    duration = 30
    paramsValid = True
    # verify correct number of arguments
    if len(params) < 2 or len(params) > 4:
        paramsValid = False
    # verify integer arguments
    if paramsValid:
        try:
            start_freq = int(params[0])
            end_freq = int(params[1])
            if len(params) >= 3:
                interval = int(params[2])
            if len(params) >= 4:
                duration = int(params[3])
        except ValueError():
            paramsValid = False
    # verify values are within range
    if paramsValid:
        if start_freq < 2400 or start_freq > 2500 or end_freq < 2400 or end_freq > 2500:
            paramsValid = False
        else:
            if start_freq > end_freq:
                interval = -abs(interval)
                end_freq = end_freq - 1
            else:
                end_freq += 1
            if duration > 4000:
                paramsValid = false
                
    if not paramsValid:
        print("Usage: flog <start_freq> <end_freq> <interval> <duration>")
        print("     - start_freq and end_freq must be specified")
        print("     - All values are positive integers")
        print("     - defaults: interval=1 duration=100")
        return

    now = datetime.now()
    clear_read_buffer()

    write_header = True
    for freq in range (start_freq, end_freq, interval):
        freq_command = b'log comma;log int 1 on' \
                     + b';F' + str(freq).encode('utf-8') \
                     + b';wait' + str(duration).encode('utf-8') \
                     + b';log off;log read\r'
        for pa in paList:
            pa.write(freq_command)
        print(f"Logging for {duration} ms at {freq} MHz.")
        sleep(duration * .001)
        filename = now.strftime('%Y%m%d-%H%M%S')+'-flog.csv'
        try:
            with open(filename, 'a') as logfile:
                if write_header:
                    logfile.write(now.strftime('%Y%m%d,%H:%M:%S') + '\n')
                    logfile.write('CHAMBER,' + chamber + '\n')
                    logfile.write('PROCESS,' + process + '\n')
                    write_header = False
                for pa in paList:
                    logfile.write('PA,' + pa.name + '\n')
                    buf = pa.read(5000)
                    while (buf):
                        logfile.write(buf.replace(b'\r\n', b'\n').decode())
                        buf = pa.read(5000)
        except PermissionError:
            print(f"File {logfile} cannot be opened. Another application may have it open")
            break

def pulse(pulse_ms):
    global chamber, process
    if not chamber or not process:
        prompt_for_header()
    now = datetime.now()
    clear_read_buffer()
    pulse_command = b'log comma;log int 1 on;wait5;rfon1;wait' + str(pulse_ms).encode('utf-8') + b';rfon0;wait5;log off;log read\r'
    for pa in paList:
        pa.write(pulse_command)
    duration = 5 + pulse_ms + 5
    print(f"Logging for {duration} ms.")
    sleep(duration * .001)
    filename = now.strftime('%Y-%m-%d-%H-%M-%S')+'-pulse.csv'
    try:
        with open(filename, 'a') as logfile:
            logfile.write(now.strftime('%Y%m%d,%H:%M:%S') + '\n')
            logfile.write('CHAMBER,' + chamber + '\n')
            logfile.write('PROCESS,' + process + '\n')
            for pa in paList:
                logfile.write('PA,' + pa.name + '\n')
                buf = pa.read(5000)
#                print(buf.replace(b'\r\n', b'\n'))
                while (buf):
                    logfile.write(buf.replace(b'\r\n', b'\n').decode())
                    buf = pa.read(5000)
    except PermissionError:
        print(f"File {logfile} cannot be opened. Another application may have it open")


def prompt_for_header():
    global chamber, process
    print("example: 'T, mushroom r2'")
    chamber = input("Enter chamber description: ").strip()
    print("example: 'AR 300 sccm, 100 mTorr'")
    process = input("Enter process description: ").strip()

def set_chamber(user_string):
    global chamber
    if user_string:
        chamber = user_string.strip()
    else:
        print(f"CHAMBER: {chamber}")

def set_process(user_string):
    global process
    if user_string:
        process = user_string.strip()
    else:
        print(f"PROCESS: {process}")

def initialize_vco():
    for pa in paList:
        pa.write(b'vco\r')
    sleep(1)
    clear_read_buffer()
    print("VCOs initialized.")    

def sendCommand(command):
    global paList
    localbufsize = 3000
    bLargeBuffer = False
    if command.lower() == "stat" or command.lower() == "help" or len(command) > 3 and command.lower()[:3] == 'log':
        bLargeBuffer = True
        localbufsize = 20000
    # if command is "help", show only first PA's help
    if command.lower() == "help" and paList:
        pa = paList[0]
        if bLargeBuffer:
            pa.timeout = 1.0
        print(f"{pa.resonator}: {pa.serial}")
        pa.write(command.encode('utf-8') + b'\r')
        buf = pa.read(localbufsize)            
        print(buf.decode('utf-8', 'ignore'))
        if bLargeBuffer:
            pa.timeout = 0.1
    else:
        for pa in paList:
            if bLargeBuffer:
                pa.timeout = 1.0
            pa.write(command.encode('utf-8') + b'\r')
        for pa in paList:
            print(f"{pa.resonator}: {pa.serial}")
            buf = pa.read(localbufsize)            
            print(buf.decode('utf-8', 'ignore'))
            if bLargeBuffer:
                pa.timeout = 0.1
        
def setSelection(choice):
    global paDict, paList, prompt
    if choice == 0:
        paList = []
        for res in sorted(paDict):
            paList.append(paDict[res])
        prompt = "ALL>"
    elif choice in paDict:
        paList = [paDict[choice]]
        prompt = str(choice) + '>'
    else:
        print(f"Resonator {choice} is not valid.")
        pass

def getConnectedPAs():
    global paDict
    paDict = {}
    listUnassigned = []
    print("Searching for PAs...")
    # get COM ports
    print(" Port  Serial Res")
    print("------ ------ ---")
    for port in VSerialPort.generateSerialPortList():
        pa = VSerialPort.VSerialPort(port)
        if pa.status == PortStatus.READY:
            print(f"{pa.port:6} {pa.serial:6} {pa.resonator:3}")
            resN = pa.resonator
            if resN <= 0 or resN > MAX_RESONATORS or resN in paDict:
                listUnassigned.append(pa)
            else:
                paDict[pa.resonator] = pa
        else:
            if pa.status == PortStatus.ERROR:
                print(f"{pa.port} not communicating. Check 24V power." )
            elif pa.status == PortStatus.CLOSED:
                print(f"{pa.port} not opening. Another app may be using this PA.")
            del pa
           
    # assign all unassigned PAs to unused resonators
    for pa in listUnassigned:
        bAssigned = False
        for r in range(1, MAX_RESONATORS):
            if r not in paDict:
                pa.resonator = r
                paDict[pa.resonator] = pa
                print(f"{pa.port:6} {pa.serial:6} reassigned to resonator {r}")
                bAssigned = True
                break
        if not bAssigned:
            print(f"{pa.port:6} {pa.serial:6} could not be assigned to a resonator")
    setSelection(0)
    showList()
    return

def showList():
    global paDict
    print("\r\nRes Model Serial")
    print("--- ----- ----------")
    for res in sorted(paDict):
        mod = " UNK "
        if paDict[res].model == PAModel.D1_250W:
            mod = "250W"
        elif paDict[res].model == PAModel.D2_500W:
            mod = "500W"
        print(f"{paDict[res].resonator:3} {mod:5} {paDict[res].serial}")
    print(f"Total number of PAs: {len(paDict)}")

def showMenu():
    print('\r\nCommands:')
    print('        a - select all PAs')
    print(' <number> - select PA by resonator <number> (e.g. 7)')
    print('     list - show list of connected PAs')
    print('      pon - power selected PAs on')
    print('     poff - power selected PAs off')
    print('       on - RF on selected PAs')
    print('on <time> - RF on selected PAs for <time> seconds (e.g. on 2.5)')
    print('      off - RF off selected PAs')
    print('      ext - set to external mode for use with chamber software')
    print('    cycle - cycle RF on and off. Usage: cycle <total_time> <time_on> <time_off>')
    print('      log - fast log Forward Reflected and Temperature')
    print('     slog - log all data (STAT and DAC)')
    print('       pf - show power and frequency settings for selected PAs')
    print('    sweep - sweep frequency to find and set to min reverse power')
    print('   powlog - capture DAC vs Power across Frequencies')
    print('pulse <t> - pulse RF on for <t> ms and log')
    print('  chamber - set chamber header for pulse (chamber, configuration)')
    print('  process - set process header for pulse (gases, pressure)')
    print('   rescan - rescan for added or removed PAs and regenerate list')
    print('   config - set default parameters')
    print('       fa - write to "fa.log" failure analysis log file')
    print('menu or ? - show menu')
    print('        q - exit')


#%% Make My random nonsense commands 
def singlestat(): # Just a shortened version of statlog that returns the unparsed and unlogged content variable
# Example PAdata = singlestat() -> parse and save PA data that you want with other experimental data and log. 
    global paList, statSchema, userfile
    t0=datetime.now()#leading timestamp
    # Create header for file
    labels = ["Date","Time","Res","PA_SER"]
    for record in statSchema:
        labels.append(record[0])
    labels.append("DAC4")
    # send STAT command(s)
    for pa in paList:
        pa.write(b'STAT\r')
    now = datetime.now()
    isodate = now.strftime('%Y-%m-%d')
    isotime = now.strftime('%H:%M:%S.%f')[:-3]
    sleep(0.3)
    
    # parse response(s) and log
    for pa in paList:
        content = ""
        fields = [isodate, isotime, pa.resonator, pa.serial]
        buf = pa.read(1500)
        if buf:
            content = buf.decode('utf-8', 'ignore')
            for record in statSchema: # unnessesary delete later 
                p = re.compile(record[1])
                m = p.search(content)
                if m:
                    fields.append(m.group(record[2]))
                else:
                    fields.append(None)
            return content
        else:
            print('Data Log is empty')
            return

def ClosePAs():
    for pa in paList:
        pa.close()

def ParseStat(stat_text: str):
    """
    Parse a STAT output string into a structured dictionary.
    Input: one large string (not a file)
    Output: dictionary of parsed values
    """

    data = {}

    lines = stat_text.splitlines()

    kv_pattern = re.compile(r"^\s*(.+?)\s+([-+]?\d*\.?\d+)\s*([A-Za-z%]*)\s*$")
    simple_kv = re.compile(r"^([A-Za-z0-9_+\-]+)\s*=\s*(.+)$")
    gain_pattern = re.compile(r"Kp=([\d.]+),\s*Ki=([\d.]+)")
    uid_pattern = re.compile(r"UID=(\S+)\s+(\S+)\s+(\S+)")

    for line in lines:
        line = line.strip()

        if not line or line == "STAT":
            continue

        # ---- header ----
        if "Applied Materials" in line:
            data["header"] = line
            continue

        # ---- key = value ----
        m = simple_kv.match(line)
        if m:
            key, val = m.groups()
            data[key.strip()] = val.strip()
            continue

        # ---- numeric values with units ----
        m = kv_pattern.match(line)
        if m:
            key, value, unit = m.groups()
            data[key.strip()] = {
                "value": float(value),
                "unit": unit.strip()
            }
            continue

        # ---- servo gains ----
        m = gain_pattern.search(line)
        if m:
            data["servo_gains"] = {
                "Kp": float(m.group(1)),
                "Ki": float(m.group(2))
            }
            continue

        # ---- UID block ----
        m = uid_pattern.search(line)
        if m:
            data["uid"] = {
                "part1": m.group(1),
                "part2": m.group(2),
                "flash": m.group(3)
            }
            continue

        # ---- cable status ----
        if "cable is" in line:
            data.setdefault("cables", []).append(line)
            continue

        # ---- fallback ----
        data.setdefault("unparsed", []).append(line)

    return data


def SparkPlasma(AlicatSer, PressureControlSer,f = 2286,Pow = 100, Pres = 1.2, Flow = 90, SetPointNumber = 1,address = 'A'):
    ConF.SetGasFlow(AlicatSer, address, Flow)
    time.sleep(5)
    ConF.SetPressureStable(PressureControlSer, Pres, SetPointNumber)
    print('Waiting on system to stabilize')
    command = f'pow for {Pow}'
    sendCommand(command)
    command = f'freq {f}'
    sendCommand(command)
    rfOn()
    sendCommand('stat')
    print('')
    print('')
    print('Is Plasma Currently On? Y for yes N for No')
    
    Response = input()
    if Response in ('Y','y','yes','Yes'):
        return
    else:
        rfOff()
        ConF.SetGasFlow(AlicatSer, address, 0)
        AlicatSer.close()
        ConF.SetControlValvePosition(PressureControlSer,100,2 )
        PressureControlSer.close()
        ClosePAs()
        
        print('Plasma Not Sparked Adjust Parameters and try again')
        sys.exit




def SparkPlasmaOnlyPA(f = 2286,Pow = 100):
    command = f'pow for {Pow}'
    sendCommand(command)
    command = f'freq {f}'
    sendCommand(command)
    rfOn()
    sendCommand('stat')
    print('')
    print('')
    print('Is Plasma Currently On? Y for yes N for No')
    
    Response = input()
    if Response in ('Y','y','yes','Yes'):
        return
    else:
        rfOff()
        ClosePAs()
        
        print('Plasma Not Sparked Adjust Parameters and try again')
        sys.exit



def InitilizePAs():
    # example 
    # [userfile, cycleTotalTime, cycleOnTime, cycleOffTime, pulse_ms, MAX_PULSE, chamber, process] = InitilizePAs():
    # Search COM ports for PAs and initialize
    getConnectedPAs()
    
    # Variables
    userfile = None
    
    # Show menu     
    showMenu()
    
    # Cycle defaults
    cycleTotalTime = 300.
    cycleOnTime = 5.
    cycleOffTime = 5.
    
    # Pulse default
    pulse_ms = 200
    MAX_PULSE = 4000
    
    # Headers
    chamber = ''
    process = ''
    
    return userfile, cycleTotalTime, cycleOnTime, cycleOffTime, pulse_ms, MAX_PULSE, chamber, process