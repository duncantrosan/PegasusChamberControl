# -*- coding: utf-8 -*-
"""
ArgonNitrgonReflectionCoefficient
Created on Wed Apr 29 22:42:06 2026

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
import os
from pathlib import Path


#%% Input values

Pressures = [0.7]
FlowRate = 80
#NitrogenPercent = np.arange(0,12,1)
NitrogenPercent = np.linspace(0,3,10)
#Powers =list(range(30,91,5))
Powers = [30,35,40,45,50,55,60,65,70,75,80]# W
Freqs = list(range(2400,2441,2))
timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
folder = Path(f"Data/ReflectionCoefficientWithNitrogen_{Pressures}_Torr_{timestamp}")
# Output -- filename contatining three columns  [Flow Rate] [Valve position] [Pressure] [STD]
OutputInfo = """
This file takes in an saves all the data from OES data for a varity of power/pressures and saves it also can sweep through nitrgeon concentrations 
at a set massflow 
"""
####################################End Inputs########################################
ArgonPercent = 100 - NitrogenPercent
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
        "gas_2": "Nitrogen",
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
        "Mass_Flow_Rate":FlowRate,
        "Nitrogen_Percent": NitrogenPercent,
        "Argon_Perccent":ArgonPercent
    },

    "notes": OutputInfo.strip()
}


#%% Connection to equipment
print('Attempting to connect to ports...')


## Connect to Alicat MFCs 
AlicatData,AlicatCOM = ConF.FindMFCs()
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
    if device["gas"].lower() == "n2":
        N2 = device["address"]
print('Argon Address ',Ar,'Nitrogen Address ',N2)


# Connect to MKS pressure controller 
MKS_port = ConF.find_mks_port(baudrate=9600) ## This doesnt seem to work at the moment


print('The MKS Pressure Controller is on ',MKS_port)
PressureControlSer = serial.Serial(
                port='COM9',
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
PA.SparkPlasmaOnlyPA()
GammaOld = 0;
SetPointNumber = 1 # 1 for pressure control 2 for Valve Position Control
command = 'freq 2420'
for n in Pressures:
    #ConF.SetPressureStable(PressureControlSer,n,SetPointNumber )
    for k in NitrogenPercent:
        ConF.TwoGasMix(AlicatSer, N2, Ar, FlowRate, k)
        ArgonGasFlow = ConF.ReadGasFlow(AlicatSer, Ar)
        NitrogenGasFlow = ConF.ReadGasFlow(AlicatSer, N2)
        print(f'Argon Gas Flow: {ArgonGasFlow}')
        print(f'Nitrogen Gas Flow: {NitrogenGasFlow}')
        time.sleep(10)
        
        for j in Powers:
            command = f'pow del {j}'
            PA.sendCommand(command)
            time.sleep(0.5)
            i = 0
            for l in Freqs:
                #pa.write(command.encode('utf-8') + b'\r')
                # Finds forward power and reverse power 
                command = f'freq {l}'
                PA.sendCommand(command)
                time.sleep(0.05)
                ForwardPowerTemp = []
                ReversePowerTemp = []
                DeliveredPowerTemp = []
                GammaTemp = []
                
                for nn in range(3):
                    TxtData = PA.singlestat()
                    DataRow = PA.ParseStat(TxtData)
                
                    fwd = float(DataRow['Forward W']['value'])
                    rev = float(DataRow['Reverse W']['value'])
                    Temp = float(DataRow['THERM3']['value'])
                    
                    ForwardPowerTemp.append(fwd)
                    ReversePowerTemp.append(rev)
                    DeliveredPowerTemp.append(fwd - rev)
                
                    GammaTemp.append(np.sqrt(rev / fwd) if fwd > 0 else np.nan)
                
                ForwardPower = np.mean(ForwardPowerTemp)
                ReversePower = np.mean(ReversePowerTemp)
                DeliveredPower = np.mean(DeliveredPowerTemp)
                Gamma = np.mean(GammaTemp)
                ForwardPowerError = np.std(ForwardPowerTemp)
                ReversePowerError = np.std(ReversePowerTemp)
                DeliveredPowerError = np.std(DeliveredPowerTemp)
                GammaError = np.std(GammaTemp)
                ArgonGasFlow = ConF.ReadGasFlow(AlicatSer, Ar)
                NitrogenGasFlow = ConF.ReadGasFlow(AlicatSer, N2)
                MeasuredPressure = ConF.ReadPressure(PressureControlSer)
                # Saves each data point in a row
                rows.append({
                    "run_id": run_id,
                    "timestamp": datetime.now(),
                    "date": datetime.now().date(),
                
                    "pressure": n,
                    'Measured Pressure':MeasuredPressure,
                    'Argon_Gas_Flow':ArgonGasFlow,
                    'Nitrogen_Gas_Flow':NitrogenGasFlow,
                    'Nitrogen_Percent':k,
                    "power": j,
                    "frequency": l,
                    "Temperaure3":Temp,
                    "forward_power": ForwardPower,
                    "forward_power_error":ForwardPowerError,
                    "reverse_power": ReversePower,
                    'reverse_power_error':ReversePowerError,
                    "delivered_power": DeliveredPower,
                    'delivered_power_error':DeliveredPowerError,
                    "gamma": Gamma,
                    'gamma_error':GammaError
                }) 
                print(f'Forward Power: {ForwardPower}')
                print(f'Reverse Power: {ReversePower}')
                print(f'Temp3: {Temp}')
                print(f'Argon Gas Flow {ArgonGasFlow}')
                if i > 1:
                    # Check the descripencies between gammas
                    PercentChange = (GammaOld - Gamma)/GammaOld
                    if PercentChange > 0.2:
                        PA.rfOff()
                        print('Plasma Has probably de-ignigted')
                        break
                GammaOld = Gamma
                i = i+1
                if ReversePower > 100:
                    print('Warning!! Too much reflected Power!')
                    PA.rfOff()
                    break

# Save Data 
df = pd.DataFrame(rows)



# Save Data 
df = pd.DataFrame(rows)

# Find the row with minimum reflected power for each power and nitrogen percent
idx = df.groupby(["power", "Nitrogen_Percent"])["reverse_power"].idxmin()

optimum = (
    df.loc[idx, ["power", "pressure", "Nitrogen_Percent", "frequency", "reverse_power"]]
      .sort_values(["power", "Nitrogen_Percent"])
      .reset_index(drop=True)
      .rename(columns={
          "Nitrogen_Percent": "nitrogen_percent",
          "pressure":"pressure",
          "frequency": "optimum_frequency",
          "reverse_power": "lowest_reflected_power"
      })
)

print(optimum)

# Save one CSV containing all cases
summary_filename = f"Optimum_Frequency_Pressure_{Pressures[0]}_{run_id}_{start_time.strftime('%Y%m%d_%H%M%S')}.csv"
summary_path = os.path.join(folder, summary_filename)
optimum.to_csv(summary_path, index=False)

print("Saved summary to:", summary_path)

# Save the full data CSV as before
filename = f"Trial_Reflection_sweep_{run_id}_{start_time.strftime('%Y%m%d_%H%M%S')}.csv"
SaveLocation = os.path.join(folder, filename)
df.to_csv(SaveLocation, index=False)


filename = f"Trial_Reflection_sweep_{run_id}_{start_time.strftime('%Y%m%d_%H%M%S')}.csv"
SaveLocation = os.path.join(folder,filename)
df.to_csv(SaveLocation, index=False)
# Save JSON file 
meta_filename = folder / f"metadata_{run_id}.json"
# with open(meta_filename, "w") as f:
#     json.dump(HeaderData, f, indent=4)

print(f"Saved: {filename}")

# Turn RF Off
PA.rfOff()
# Clear Gas flow
ConF.ClearGasFlow(AlicatSer, Ar)
ConF.ClearGasFlow(AlicatSer, N2)
time.sleep(2)
# Disconnect from Com Ports
AlicatSer.close()
ConF.SetControlValvePosition(PressureControlSer,100,2 )
PressureControlSer.close()
PA.ClosePAs()

print('Commands Finished and Serial Ports are closed')
            