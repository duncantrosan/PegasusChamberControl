# -*- coding: utf-8 -*-

"""
Created on Thu May 21 17:10:32 2026

@author: dptro
"""


# This Code goes through several powers and nitrogen percents (pressure optional) and potentially frequency 
# and then saves an oscilliscope trace This is mainly intended to use for Laser Absoption Spectroscopy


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
import matplotlib.pyplot as plt




#%% Input values
Pressures = [0.6] # Torr
FlowRate = 80 # SCCM

NitrogenPercent = np.linspace(1,11,5)
#np.linspace(0,3,10) # Percent
#NitrogenPercent = NitrogenPercent_Half[::-1]
#NitrogenPercent = np.concatenate((NitrogenPercent_Half,NitrogenPercent_Reverse))

#NitrogenPercent =  np.arange(12,13,2)
#Powers = [30,35,40,45,50,55,60,65,70,75,80]# W
Powers = [30,35,40,45,50,55,60,65,70,75,80,85,90,95,100,105,110]# W
#Freqs_default = np.linspace(2410,2460,6) # MHz
Freqs_default = [2420]
IntegrationTime = 10000 # microseconds
LaserLogic = False

timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
folder = Path(f"Data/NafisaData/LAS_{Pressures[0]}Torr_Freq_2420_Nafisa")
optimal_frequency_file = Path(r"C:\Users\scsha\Documents\Duncan\MiniChamberControlCode\Data\ReflectionCoefficientWithNitrogen_20260901_141202\Optimum_Frequency_All_Cases_7eecb481_20260901_141215_80to100W.csv")
ScopeFolder = os.path.join(folder,f'OscopeData_Laser_{LaserLogic}')
os.makedirs(ScopeFolder, exist_ok=True)
SpectraFolder = os.path.join(folder,f'Spectra_{LaserLogic}')
os.makedirs(SpectraFolder, exist_ok=True)
TrialNumber = 1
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
        "LAS Experiment for Minichamber goes through powers and saves the data."
    ),

    "parameters": {
        "powers": Powers,
        "frequencies": Freqs_default,
        "Mass_Flow_Rate":FlowRate,
        "Nitrogen_Percent": NitrogenPercent,
        "Argon_Perccent":ArgonPercent,
        'Laser_On?':LaserLogic,
        'Number of Trials':TrialNumber
    },

    "notes": OutputInfo.strip()
}

print(HeaderData)
input('Does this input data look correct?')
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

###### Initiaize Oscilliscope
Scope = ConF.ConnectToScope()

###### Initiaize Spectrometer 
Spec = ConF.ConnectOceanOptics()  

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

integration_t = np.arange(9000,100000,1000) #placeholder integration times
#Set Target Intensity 
target_intensity = 120000

base_spectra = []

#Take base spectra at multiple integration times
for int_t in integration_t:
    base_wave, base_int, EC = ConF.TakeSpectra(Spec,int_t)
    base_spectra.append((base_wave, base_int))

df = pd.DataFrame({"Wavelength": base_spectra[0][0]})

for int_time, (_, intensity) in zip(integration_t, base_spectra):
    df[f"Int_{int_time}micro_secs"] = intensity

base_file = os.path.join(folder, f"base_spectra_{timestamp}_{LaserLogic}.csv")
df.to_csv(base_file, index=False)

AllData = []
## Take No plasma Data 
for nn in range(3):
    Data, Header = ConF.SaveChannels(Scope, ['Ch1', 'Ch2', 'Ch3'])  
    AllData.append(Data)

# Build oscilloscope DataFrame from AllData
scope_dfs = []
for nn, Data in enumerate(AllData):
    temp_df = pd.DataFrame(Data['array'], columns=Data['labels'])
    temp_df['repeat'] = nn
    scope_dfs.append(temp_df)

ScopeDataFrame = pd.concat(scope_dfs, ignore_index=True)

ScopeFilename = 'Plasma Off Measuremnt.csv'
ScopeSaveLocation = os.path.join(ScopeFolder, ScopeFilename)
ScopeDataFrame.to_csv(ScopeSaveLocation, index=False)
print(f'Scope data saved to {ScopeSaveLocation}')

# Need to Spark Plasma before the experiment starts
PA.SparkPlasmaOnlyPA()
GammaOld = 0
SetPointNumber = 1 # 1 for pressure control 2 for Valve Position Control

df_optimal_data = pd.read_csv(optimal_frequency_file)

for Trial in range(TrialNumber):
    for n in Pressures:
        #ConF.SetPressureStable(PressureControlSer,n,SetPointNumber )
        for k in NitrogenPercent:
            ConF.TwoGasMix(AlicatSer, N2, Ar, FlowRate, k)
            #Turn off plasma to take off data to account for absorbtion dip drift
            PA.rfOff()
            print(input("Is the Plasma Off?"))
            
            AllData = []
            ## Take No plasma Data 
            for nn in range(3):
                Data, Header = ConF.SaveChannels(Scope, ['Ch1', 'Ch2', 'Ch3'])  
                AllData.append(Data)

            # Build oscilloscope DataFrame from AllData
            scope_dfs = []
            for nn, Data in enumerate(AllData):
                temp_df = pd.DataFrame(Data['array'], columns=Data['labels'])
                temp_df['repeat'] = nn
                scope_dfs.append(temp_df)

            ScopeDataFrame_loop = pd.concat(scope_dfs, ignore_index=True)

            ScopeFilename_loop = f'Plasma_Off_Measuremnt_{k}.csv'
            ScopeSaveLocation_loop = os.path.join(ScopeFolder, ScopeFilename_loop)
            ScopeDataFrame_loop.to_csv(ScopeSaveLocation_loop, index=False)
            print(f'Scope data saved to {ScopeSaveLocation_loop}')
            
            #Spark plasma again to continue experiment
            PA.SparkPlasmaOnlyPA()
            
            #Change gas flow
            time.sleep(0.1)
            ArgonGasFlow = ConF.ReadGasFlow(AlicatSer, Ar)
            NitrogenGasFlow = ConF.ReadGasFlow(AlicatSer, N2)
            
            
            time.sleep(10)
            
            print(f'Argon Gas Flow: {ArgonGasFlow}')
            print(f'Nitrogen Gas Flow: {NitrogenGasFlow}')
            for j in Powers:
                command = f'pow del {j}'
                PA.sendCommand(command)
                time.sleep(5)
                i = 0
                ##################################
                exists = ((df_optimal_data['pressure'] == n) & (k + 0.0005 >= df_optimal_data['Nitrogen_Percent']) & (df_optimal_data['Nitrogen_Percent'] >= k - 0.0005) & (df_optimal_data['power'] == j)).any()

                if exists == True:
                    Freqs = [df_optimal_data.loc[(df_optimal_data['pressure'] == n) & (k + 0.0005 >= df_optimal_data['Nitrogen_Percent']) & (df_optimal_data['Nitrogen_Percent'] >= k - 0.0005) & (df_optimal_data['power'] == j),'optimum_frequency'].iloc[0]]
                    print(f"found matching optimal frequency:{Freqs}")
                else:
                    print("no matching optimal frequency found...switching to default")
                    Freqs = Freqs_default
                    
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
                    Wavelength = []
                    Intensity = []
                    Subtracted_Intensity = []
                    SpectraRows = []
                    AllData = []
                    for nn in range(3):
                        SpectraFilename = f'Spectra_{j}W_{n}Torr_{k}NitrogenFlow_{LaserLogic}'
                        TxtData = PA.singlestat()
                        DataRow = PA.ParseStat(TxtData)
                        
                        fwd = float(DataRow['Forward W']['value'])
                        rev = float(DataRow['Reverse W']['value'])
                        Temp = float(DataRow['THERM3']['value'])
                        
                        ForwardPowerTemp.append(fwd)
                        ReversePowerTemp.append(rev)
                        DeliveredPowerTemp.append(fwd - rev)
                        
                        GammaTemp.append(np.sqrt(rev / fwd) if fwd > 0 else np.nan)
                        WL , Inten , EC = ConF.TakeSpectra(Spec,IntegrationTime)
                        #find where max of intensity is and its value

                        max_idx = np.argmax(Inten)

                        max_intensity = Inten[max_idx]
                        print(f'The Measured Maximum Intensity is {max_intensity} Counts')
                        #ratio to match integration time array
                        opt_int_time = IntegrationTime * target_intensity / max_intensity
                    
                        #MaxInten = np.max(Inten)
                        
                        #print(f'The Maximum Intensity After Calibration {MaxInten} Counts')
                        match_idx = np.argmin(np.abs(integration_t - opt_int_time))
                        
                        matched_base = base_spectra[match_idx]
                        
                        WL , Inten , EC = ConF.TakeSpectra(Spec,integration_t[match_idx])
                        MaxInten = np.max(Inten)
                        print(f'The Maximum Intensity After Calibration {MaxInten} Counts')
                        
                        matched_base_intensity = matched_base[1]

                        subtracted_intensity = Inten - matched_base_intensity
                        
                        Wavelength.append(WL)
                        Intensity.append(Inten)
                        Subtracted_Intensity.append(subtracted_intensity)
                        
                        Data, Header = ConF.SaveChannels(Scope, ['Ch1', 'Ch2', 'Ch3'])  
                        AllData.append(Data)
                        time.sleep(2)
                    # Save the Spectra 
                    # After the nn loop - build the spectra DataFrame
                    spectra_dfs = []
                    for nn, (WL, Inten, subtracted_intensity) in enumerate(zip(Wavelength, Intensity, Subtracted_Intensity)):
                        temp_df = pd.DataFrame({
                            'repeat': nn,
                            'wavelength': WL,
                            'intensity': Inten,
                            'subtracted_intensity': subtracted_intensity
                        })
                        spectra_dfs.append(temp_df)

                    SpectraDataFrame = pd.concat(spectra_dfs, ignore_index=True)
                    SpectraFilename = f'Spectra_{j:.2f}W_{n:.2f}Torr_{k:.2f}NitrogenFlow_{l:.2f}MHz_{LaserLogic}.csv'
                    SpectraSaveLocation = os.path.join(SpectraFolder, SpectraFilename)
                    SpectraDataFrame.to_csv(SpectraSaveLocation, index=False)
                    print(f'Data Saved to {SpectraSaveLocation}')
                        
                    # Build oscilloscope DataFrame from AllData
                    scope_dfs = []
                    for nn, Data in enumerate(AllData):
                        temp_df = pd.DataFrame(Data['array'], columns=Data['labels'])
                        temp_df['repeat'] = nn
                        scope_dfs.append(temp_df)
                    
                    ScopeDataFrame = pd.concat(scope_dfs, ignore_index=True)
                    
                    ScopeFilename = f'Scope_TrialNumber_{Trial}_{j:.2f}W_{n:.2f}Torr_{k:.2f}NitrogenFlow_{l:.2f}MHz.csv'
                    ScopeSaveLocation = os.path.join(ScopeFolder, ScopeFilename)
                    ScopeDataFrame.to_csv(ScopeSaveLocation, index=False)
                    print(f'Scope data saved to {ScopeSaveLocation}')
                        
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
                        'gamma_error':GammaError,
                        'ScopeFileLocation':ScopeSaveLocation,
                        'ScopeFileLocation_Off_Loop':ScopeSaveLocation_loop,
                        'SpectraFileLocation':SpectraSaveLocation,
                        'Laser_On?':LaserLogic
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
filename = f"LAS_DataFrame_{run_id}_Laser_{LaserLogic}_{start_time.strftime('%Y%m%d_%H%M%S')}.csv"
SaveLocation = os.path.join(folder,filename)
df.to_csv(SaveLocation, index=False)
# Save JSON file 
meta_filename = folder / f"metadata_{run_id}.json"
# with open(meta_filename, "w") as f:
#     json.dump(HeaderData, f, indent=4)

print(f"Saved: {filename}")

# Turn RF Off
PA.rfOff()

#Take Laser with no plasma again
if LaserLogic == True:
    AllData_after = []
    ## Take No plasma Data 
    for nn in range(3):
        Data, Header = ConF.SaveChannels(Scope, ['Ch1', 'Ch2', 'Ch3'])  
        AllData_after.append(Data)

    # Build oscilloscope DataFrame from AllData_after
    scope_dfs_after = []
    for nn, Data in enumerate(AllData_after):
        temp_df = pd.DataFrame(Data['array'], columns=Data['labels'])
        temp_df['repeat'] = nn
        scope_dfs_after.append(temp_df)

    ScopeDataFrame = pd.concat(scope_dfs_after, ignore_index=True)

    ScopeFilename = 'Plasma Off Measuremnt_after.csv'
    ScopeSaveLocation = os.path.join(ScopeFolder, ScopeFilename)
    ScopeDataFrame.to_csv(ScopeSaveLocation, index=False)
    print(f'Scope data saved to {ScopeSaveLocation}')


# Clear Gas flow
#ConF.ClearGasFlow(AlicatSer, Ar)
#ConF.ClearGasFlow(AlicatSer, N2)
time.sleep(2)
# Disconnect from Com Ports
AlicatSer.close()
ConF.SetControlValvePosition(PressureControlSer,100,2 )
PressureControlSer.close()
PA.ClosePAs()

print('Commands Finished and Serial Ports are closed')