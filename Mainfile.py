# -*- coding: utf-8 -*-
"""
Created on Wed Mar 18 09:46:27 2026

@author: dptro
"""

from DeviceClasses import AlicatMFC
import ControlFunctions as contr

if __name__ == "__main__":
    #devices = contr.find_mfcs()
    #mfcs = [AlicatMFC(d["port"], d["address"]) for d in devices]
    #mfcs.set_flow(1/1000)
    print('Com Ports Are')
    contr.list_com_ports()