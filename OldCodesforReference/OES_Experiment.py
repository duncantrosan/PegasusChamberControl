# -*- coding: utf-8 -*-
"""
Created on Wed Apr 29 13:32:26 2026

@author: dptro
"""

# -*- coding: utf-8 -*-
"""
Created on Wed Apr 15 14:14:17 2026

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
import ControlFunctions as ConF
import time 
import serial 
import json
import numpy as np
import pathlib
import InitializePa as PA
import pandas as pd
from datetime import datetime
import uuid



#%% Input values
folder = pathlib.Path('TestData/Experiment4_OES_Spectrometer') 
Pressures = [1.1,1]
MassFlowSteps = [80]
Powers = [10,15,20,25,30,35,40,45,50,55,60,65,70,75,80,85]
Freqs = list(range(2400,2461,5))
NitrogenPercents = [0,1,2,3,4,5,10,15,20,25,30,35]
# Output -- filename contatining three columns  [Flow Rate] [Valve position] [Pressure] [STD]
OutputInfo = """
This file takes in an saves all the data from OES data for a varity of power/pressures and saves it also can sweep through nitrgeon concentrations 
at a set massflow 
"""
####################################End Inputs########################################

#%% Database Structuring
# Create Header dictionary 
run_id = str(uuid.uuid4())[:8]

HeaderData = {
    "run_id": run_id,
    "timestamp_start": datetime.now().isoformat(),

    "chamber": "MiniChamberv1",
    "pa_number": "Rev 4.4.1",

    "gas": {
        "gas_1": "Argon",
        "gas_2": None,
        "gas_3": None,
        "gas_4": None
    },

    "experiment_description": (
        "Reflection coefficient data from PA microwave chamber "
        "at varying pressure and flow conditions. Measures forward, "
        "reverse, and delivered power."
    ),

    "parameters": {
        "powers": Powers,
        "frequencies": Freqs,
        "mass_flow_steps": MassFlowSteps
    },

    "notes": OutputInfo.strip()
}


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
MKS_port = ConF.find_mks_port(baudrate=9600) ## This doesnt seem to work at the moment

print('The MKS Pressure Controller is on ',MKS_port)
PressureControlSer = serial.Serial(
                port='COM6',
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




###### Initilize PA 
[userfile, cycleTotalTime, cycleOnTime, cycleOffTime, pulse_ms, MAX_PULSE, chamber, process] = PA.InitilizePAs()

#%% CSV File and txt file creation 

folder.mkdir(exist_ok=True)
filepath = folder/'TXTtrial.txt'

#
# # Create txt file for experiment description 
with open(filepath, "w") as f:
    f.write("=== Experiment Description ===\n\n")
    f.write(OutputInfo + '\n\n')
    f.write("=== Experiment Header ===\n\n")
    for key, value in HeaderData.items():
        f.write(f"{key}\n    {value}\n\n")

        
#%% Preform Experiment
# ===== Run metadata =====
run_id = str(uuid.uuid4())[:8]   # short unique ID like 'a3f91c2d'
start_time = datetime.now()
# CSV file with Only Data
rows = []
# Need to Spark Plasma before the experiment starts 
PA.SparkPlasma(AlicatSer, PressureControlSer)

SetPointNumber = 1 # 1 for pressure control 2 for Valve Position Control
for n in Pressures:
    #ConF.SetPressureStable(PressureControlSer,n,SetPointNumber )
    time.sleep(20)
    for j in Powers:
        command = f'pow del {j}'
        PA.sendCommand(command)
        time.sleep(0.5)
        for l in Freqs:
            #pa.write(command.encode('utf-8') + b'\r')
            # Finds forward power and reverse power 
            command = f'freq {l}'
            PA.sendCommand(command)
            time.sleep(0.2)
            TxtData = PA.singlestat()
            DataRow = PA.ParseStat(TxtData)
            ForwardPower = DataRow['Forward W']['value']
            ReversePower = DataRow['Reverse W']['value']
            DeliveredPower = ForwardPower - ReversePower 
            # Gamma = sqrt(P_r/P_f)
            Gamma= np.sqrt(ReversePower/ForwardPower)
            # Saves each data point in a row
            rows.append({
                "run_id": run_id,
                "timestamp": datetime.now(),
                "date": datetime.now().date(),
            
                "pressure": n,
                "power": j,
                "frequency": l,
            
                "forward_power": ForwardPower,
                "reverse_power": ReversePower,
                "delivered_power": DeliveredPower,
                "gamma": Gamma
            })      

# Save Data 
df = pd.DataFrame(rows)
filename = f"Reflection_sweep_{run_id}_{start_time.strftime('%Y%m%d_%H%M%S')}.csv"
df.to_csv(filename, index=False)
# Save JSON file 
meta_filename = folder / f"metadata_{run_id}.json"
with open(meta_filename, "w") as f:
    json.dump(HeaderData, f, indent=4)

print(f"Saved: {filename}")

# Turn RF Off
PA.RFOff()
# Clear Gas flow
ConF.ClearGasFlow(AlicatSer, Ar)
time.sleep(2)
# Disconnect from Com Ports
AlicatSer.close()
ConF.SetControlValvePosition(PressureControlSer,100,2 )
PressureControlSer.close()
PA.ClosePAs()

print('Commands Finished and Serial Ports are closed')
            
            
            