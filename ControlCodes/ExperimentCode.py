# -*- coding: utf-8 -*-
"""
Created on Mon Dec  7 13:53:13 2026

@author: dptro
"""

import pathlib
import sys

# Main directory = the folder above ControlCodes. Putting it on the path lets this
# script import ControlFunctions and InitializePa no matter where it is run from.
MainFolder = pathlib.Path(__file__).resolve().parents[1]
if str(MainFolder) not in sys.path:
    sys.path.insert(0, str(MainFolder))


import ControlFunctions as ConF
import InitilizePA as PA
import pandas as pd

#%% User Inputs 
# Pressure / mTorr 
Pressures = [200,100]
# Flow Rate SCCM 
FlowRates = [25]
# Gas Admixture (Nitrogen PErcent / MFC 'B' Address) Only 2 gas admixtures supported
GasPercents = [0,0.2,0.4]
# Gases 
# Avialble Gases 'Argon', 'Nitrogen','Oxygen'
Gas1 = 'Argon'
Gas2 = 'Nitrogen' 
# Powers / W
Powers = [20,30,40,50]
# Frequency / MHz
Frequencies = [2450,2400,2350]
# Output Folder folder to save all raw data and final DataFrame to. 
# OutputFolder = 
# Make Derictory if it doesnt exist 
# Experiments 
# List of supported Devices
# Supported List do not change here for reference
# SupportedList = ['PressureButterfly','ReflectionCoefficent','LangmuirProbe','HairpinProbe','RGA','TDLAS']
DeviceList = ['PressureButterfly','ReflectionCoefficent']
# Append on exisiting DataFrome?
DataFrameToAppend = None # used to add data to an exsisting file
# Number of measurements per replicate 
NData = 3
#%% Connect to devices
SupportedList = ['PressureButterfly','ReflectionCoefficent','LangmuirProbe','HairpinProbe','RGA','TDLAS']

for Dev in DeviceList:
    if Dev in [SupportedList]:
        if Dev == 'PressureButterfly':
            ButterflySer = ConF.ConnectToButterfly()
        if Dev == 'ReflectionCoefficent':
            userfile, cycleTotalTime, cycleOnTime, cycleOffTime, pulse_ms, MAX_PULSE, chamber, process = PA.InitilizePA
        # Rest of Devices Create directories
        
#%% Sete up Dataframe and chamber
## DataToSave = ..Dataframe to 
# PA.SparkPAOnlyPlasma   
# Is plasma on input 
# Check flow rate and make sure it matches array [0] of Flowrates

#%% Begin Experiment 
for flow in FlowRates:
    for pres in Pressures:
        ConF.SetPressureFromDataSafe(ButterflySer,AlicatSer,pres)
        for  gas in GasPercents:
            Conf.TwoGasMix(AlicatSer,flow,gas)
            for power in Powers:
                PA.sendCommand(f'pow del {power}')
                for freq in Frequencies: 
                    PA.sendCommand(f'freq {freq}')
                    # Preform and save Experimental data dending on devices
                    for n in range(1,NData):
                        refdata = PA.SingleStat()
                        data = PA.ParseStat(refdata)
                        # Rest of measurements in big If staatement or something
                        # Save location of Data file in reference to MainDirectory
                        
                        
                    
                    
                    
                