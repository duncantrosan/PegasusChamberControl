# -*- coding: utf-8 -*-
"""
Created on Fri Apr 17 09:43:05 2026

@author: dptro
"""

# -*- coding: utf-8 -*-
"""
Created on Tue Apr 14 10:15:16 2026

@author: dptro
"""

# This Code goes through several flow rates and determines the pressure at a varity of mass flow rates 
# Sweeps thhrought the mass flow rates and within each sweep goes through valve positions 
# Has limits on pressure to make sure that pressure does not go above 20 Torr 
# Logs final infromation in columns with order [Flow rate] [valve position] [Pressure] [STD]
# Saves data to csv with file name under filename variable


# Import ControlFunctions.py and libraries 
import csv 
import ControlFunctions as ConF
import time 
import serial 
import json
import numpy as np
import sys
import pathlib
import pandas as pd



#%% Input values
folder = pathlib.Path('Experiment3DataTrial_TimeResolvedPressureFlow') 
filename = 'PressureFlowCurves.csv'
MassFlowSteps = [20,30,40,50,60]
#ValvePosition = [0.1,0.5,1,2,4,10,15,20,25,30,35,40]
ValvePosition = [0.1,20]
SampleDuration = 30
# Create Header dictionary 
HeaderData = {
    'Chamber':'MiniChamberv1',
    'Gas 1':'Argon',
    'Gas 2':'N/A',
    'Gas 3':'N/A',
    'Gas 4':'N/A',
    'Power/PowerRange':'0',
    'FlowRate/FlowRateRange':json.dumps(MassFlowSteps),
    'Pressures':'Dependent',
    'Experiment Specific Data':'******************',
    'Valve Position':json.dumps(ValvePosition),
    'Time Measured from Valve change':SampleDuration
    
    }

# Output -- filename contatining three columns  [Flow Rate] [Valve position] [Pressure] [STD]
OutputInfo = """
This file contains pressure flow curves for the Minichamber
for determining optimal flow conditions to achieve specific pressures
It also determines a standard deviation of pressure measurements to 
use in error propagation. The data is presented with each file being a specific mass flow rows being 
time steps and each column being a valve position the final two columns are the mean steadystate density 
and the stadard deviation
"""

#%% Connection to equipment
print('Attempting to connect to ports...')
## Connect to Alicat MFCs 
AlicatData = ConF.FindMFCs()
print(len(AlicatData),'Alicat Mass Flow Controllers Found')
AlicatSer = serial.Serial(
                port=AlicatData[0]['port'],
                baudrate=19200,
                bytesize=serial.EIGHTBITS,
                parity=serial.PARITY_NONE,
                stopbits=serial.STOPBITS_ONE,
                timeout=1
            )
Ar = None
N2 = None
for device in AlicatData:
    if device["gas"].lower() == "ar":
        Ar = device["address"]
        break
    if device["gas"].lower() == "nitrogen":
        N2 = device["address"]
        break
print('Argon Address ',Ar,'Nitrogen Address ',N2)

# Connect to MKS pressure controller 
MKS_port = ConF.find_mks_port(baudrate=9600)

print('The MKS Pressure Controller is on ',MKS_port)
PressureControlSer = serial.Serial(
                port='COM11',
                baudrate=9600,
                bytesize=serial.EIGHTBITS,
                parity=serial.PARITY_NONE,
                stopbits=serial.STOPBITS_ONE,
                timeout=1
            )

PressureControlSer.write(b'R51 \r\n')
time.sleep(0.1)  
response = PressureControlSer.read_until(b'\r')

print(['The response of the PC is',response])
#%% CSV File and txt file creation 

folder.mkdir(exist_ok=True)
filepath = folder/'TXTtrial.txt'


# # Create txt file for experiment description 
with open(filepath, "w") as f:
    f.write("=== Experiment Description ===\n\n")
    f.write(OutputInfo + '\n\n')
    f.write("=== Experiment Header ===\n\n")
    for key, value in HeaderData.items():
        f.write(f"{key}\n    {value}\n\n")

filepath = folder/filename
        
#%% Preform Experiment
# Create CSV File 
with open(filepath, "w", newline="") as file:
    writer = csv.writer(file)
    writer.writerow(HeaderData.keys())
    writer.writerow(HeaderData.values())
    writer.writerow([])
    writer.writerow(['Set Flow Rate (sccm)','Set Valve Position (%)','Measured Flow Rate (scm)','Measured Pressure / (Torr)','Pressure Deviation (Torr)'])
    print(f"{'FLOW RATE':<15}{'VALVE POSITION':<20}{'PRESSURE':<10}")
    print("-" * 45)
    #ConF.SetValveControlMode(PressureControlSer)
    for n in MassFlowSteps:
        for j in ValvePosition:
            ConF.SetGasFlow(AlicatSer,Ar, n)
            time.sleep(2)
            MeasuredFlowRate = ConF.ReadGasFlow(AlicatSer,Ar)
            # Sets timer for the 
            valve_start_time = time.time()
            ConF.SetControlValvePosition(PressureControlSer, j, 2)
            
            TimeData = []
            PressureData = []
            
            SampleInterval = 0.2
            ValveStartTime = time.perf_counter()
            NextSampleTime = ValveStartTime
            
            while True:
                CurrentTime = time.perf_counter()
                ElapsedTime = CurrentTime - ValveStartTime
            
                if ElapsedTime >= SampleDuration:
                    break
            
                PressureNow = ConF.ReadPressure(PressureControlSer)
            
                TimeData.append(ElapsedTime)
                PressureData.append(PressureNow)
            
                NextSampleTime += SampleInterval
                SleepTime = NextSampleTime - time.perf_counter()
            
                if SleepTime > 0:
                    time.sleep(SleepTime)
                        
            Pressure = np.mean(PressureData)
            PressureDeviation = np.std(PressureData)

            writer.writerow([n, j, MeasuredFlowRate, Pressure, PressureDeviation])
            print(f"{MeasuredFlowRate:<15}{j:<20}{Pressure:<10}")



df = pd.DataFrame({
    "flow_rate_sccm": n,
    "valve_position": j,
    "measured_flow_rate": MeasuredFlowRate,
    "time_s": TimeData,
    "pressure_torr": PressureData
})

df.to_csv(
    folder / f"time_resolved_n{n}_j{j}.csv",
    index=False
)

ConF.ClearGasFlow(AlicatSer, Ar)
time.sleep(2)
AlicatSer.close()
ConF.SetControlValvePosition(PressureControlSer,100,2 )
PressureControlSer.close()

print('Commands Finished and Serial Ports are closed')