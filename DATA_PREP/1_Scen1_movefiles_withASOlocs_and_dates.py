'''

We will actually HOLD OFF on running this and instead use this spreadsheet: 

OUTPUT_CSV = os.path.expanduser('~/SNOTEL_analysis/snotel_survey_data_ca_co_wChipID.csv')

as our linked list to point to Mahya's paths when we do the prediction 
'''

# import os
# import glob
# import pandas as pd
# import numpy as np
# import zarr

# # ==========================================
# # 1. Configuration & Paths
# # ==========================================
# INPUT_CSV = os.path.expanduser('/discover/nobackup/cmbreen/snotel_survey_data_ca_co_wTrainingInfo.csv')
# OUTPUT_CSV = os.path.expanduser('/discover/nobackup/cmbreen/snotel_survey_data_ca_co_wChipID.csv')

# # Mahya's root directory for the completed Zarr chips
# MAHYA_ZARR_ROOT = '/gpfsm/dnb07/projects/p228/mahya/Data/snow/output_zarr_chips_new'

# # ==========================================
# # 2. Main Processing Logic
# # ==========================================
# def main():
#     print(f"Loading SNOTEL dataset from {INPUT_CSV}...")
#     df = pd.read_csv(INPUT_CSV)
    
#     # *** DON'T FORGET TO CHANGE THIS TO YOUR ACTUAL DATE COLUMN NAME ***
#     temp_date = pd.to_datetime(df['Your_Date_Column']) 
#     df['Flight_Year'] = temp_date.dt.year
#     df['Flight_DOY'] = temp_date.dt.dayofyear
    
#     valid_rows = df[(df['basin'] == True) & (df['flight_date_observation'] == True)]
    
#     # Include the new Year and DOY columns
#     valid_stations = valid_rows[['Station_ID', 'Latitude', 'Longitude', 'Flight_Year', 'Flight_DOY']].drop_duplicates()
#     print(f"Found {len(valid_stations)} unique SNOTEL stations that are in-basin AND have valid flight dates.")
    
#     print("\nCataloging pre-built Zarr chips from Mahya's directory...")
#     zarr_stores = glob.glob(f"{MAHYA_ZARR_ROOT}/*/*.zarr") 
    
#     if not zarr_stores:
#         print(f"⚠️ WARNING: No Zarr stores found in {MAHYA_ZARR_ROOT}")
#         return

#     chip_catalog = []
#     for store_path in zarr_stores:
#         try:
#             root = zarr.open(store_path, mode='r')
#             for chip_name in root.group_keys():
#                 try:
#                     lat_array = root[chip_name]['lat'][:]
#                     lon_array = root[chip_name]['lon'][:]
                    
#                     chip_year = int(np.nanmax(root[chip_name]['year'][:]))
#                     chip_doy = int(np.nanmax(root[chip_name]['doy'][:]))
                    
#                     chip_catalog.append({
#                         'chip_path': f"{store_path}/{chip_name}", # <--- NOW SAVES THE EXACT PATH
#                         'year': chip_year,
#                         'doy': chip_doy,
#                         'min_lat': np.nanmin(lat_array), 
#                         'max_lat': np.nanmax(lat_array),
#                         'min_lon': np.nanmin(lon_array), 
#                         'max_lon': np.nanmax(lon_array)
#                     })
#                 except Exception:
#                     pass # Skip chips missing arrays silently
#         except Exception as e:
#             print(f"Could not open Zarr store: {store_path} | Error: {e}")
            
#     print(f"Successfully cataloged bounding boxes for {len(chip_catalog)} Zarr chips.")
    
#     print("\nMapping valid SNOTEL stations to Zarr chips...")
#     station_to_chip = {}
#     unique_chips_mapped = set()
    
#     for _, row in valid_stations.iterrows():
#         sid = row['Station_ID']
#         lat = row['Latitude']
#         lon = row['Longitude']
#         snotel_year = row['Flight_Year']
#         snotel_doy = row['Flight_DOY']
        
#         matched_chips = []
#         for chip in chip_catalog:
#             # Check Space and Time
#             in_bounds = (chip['min_lat'] <= lat <= chip['max_lat']) and (chip['min_lon'] <= lon <= chip['max_lon'])
#             same_time = (chip['year'] == snotel_year) and (chip['doy'] == snotel_doy)
            
#             if in_bounds and same_time:
#                 matched_chips.append(chip['chip_path'])
#                 unique_chips_mapped.add(chip['chip_path'])

#         if matched_chips:
#             station_to_chip[sid] = ", ".join(matched_chips)
#         else:
#             station_to_chip[sid] = "No Chip Found (Review bounds)"

#     print("Applying Chip Paths back to the full dataset...")
    
#     def assign_chip(row):
#         if not row['basin'] or not row['flight_date_observation']: 
#             return "Needs Generation (Phase 2)"
#         return station_to_chip.get(row['Station_ID'], "No Chip Found (Review bounds)")
        
#     # Column now specifically indicates it holds the PATH
#     df['Zarr_Chip_Path'] = df.apply(assign_chip, axis=1)
    
#     os.makedirs(os.path.dirname(OUTPUT_CSV), exist_ok=True)
#     df.to_csv(OUTPUT_CSV, index=False)

#     # ==========================================
#     # 3. Summary Statistics
#     # ==========================================
#     total_records = len(df)
#     needs_gen = len(df[df['Zarr_Chip_Path'] == "Needs Generation (Phase 2)"])
#     mapped = len(df[(df['basin'] == True) & (df['flight_date_observation'] == True) & (~df['Zarr_Chip_Path'].str.contains("No Chip Found"))])
    
#     print("\n" + "="*50)
#     print("📊 MAPPING SUMMARY (LINKED LIST APPROACH)")
#     print("="*50)
#     print(f"Total SNOTEL records          : {total_records:,}")
#     print(f"✅ Exact Spatio-Temporal Matches: {mapped:,} records")
#     print(f"⏳ Needs Data Generation (Out) : {needs_gen:,} records")
#     print("-" * 50)
#     print(f"🔗 Mapped to {len(unique_chips_mapped)} unique Zarr Chip paths.")
#     print("="*50)
#     print(f"Finished! Pointer CSV saved to: {OUTPUT_CSV}\n")

# if __name__ == "__main__":
#     main()


import os
import glob
import pandas as pd
import numpy as np
import zarr

# ==========================================
# 1. Configuration & Paths
# ==========================================
INPUT_CSV = os.path.expanduser('/discover/nobackup/cmbreen/snotel_survey_data_ca_co_wTrainingInfo_DAILY.csv')
OUTPUT_CSV = os.path.expanduser('/discover/nobackup/cmbreen/snotel_survey_data_ca_co_wChipID.csv')

# Mahya's root directory for the completed Zarr chips
MAHYA_ZARR_ROOT = '/gpfsm/dnb07/projects/p228/mahya/Data/snow/output_zarr_chips_new'

# ==========================================
# 2. Main Processing Logic
# ==========================================
def main():
    print(f"Loading SNOTEL dataset from {INPUT_CSV}...")
    df = pd.read_csv(INPUT_CSV)
    
    # *** DON'T FORGET TO CHANGE THIS TO YOUR ACTUAL DATE COLUMN NAME ***
    temp_date = pd.to_datetime(df['Date']) 
    df['Flight_Year'] = temp_date.dt.year
    df['Flight_DOY'] = temp_date.dt.dayofyear
    
    valid_rows = df[(df['basin'] == True) & (df['flight_date_observation'] == True)]
    
    # Include the new Year and DOY columns
    valid_stations = valid_rows[['Station_ID', 'Latitude', 'Longitude', 'Flight_Year', 'Flight_DOY']].drop_duplicates()
    print(f"Found {len(valid_stations)} unique SNOTEL stations that are in-basin AND have valid flight dates.")
    
    print("\nCataloging pre-built Zarr chips from Mahya's directory...")
    zarr_stores = glob.glob(f"{MAHYA_ZARR_ROOT}/*/*.zarr") 
    
    if not zarr_stores:
        print(f"⚠️ WARNING: No Zarr stores found in {MAHYA_ZARR_ROOT}")
        return

    chip_catalog = []
    for store_path in zarr_stores:
        try:
            root = zarr.open(store_path, mode='r')
            for chip_name in root.group_keys():
                try:
                    lat_array = root[chip_name]['lat'][:]
                    lon_array = root[chip_name]['lon'][:]
                    
                    chip_year = int(np.nanmax(root[chip_name]['year'][:]))
                    chip_doy = int(np.nanmax(root[chip_name]['doy'][:]))
                    
                    chip_catalog.append({
                        'chip_path': f"{store_path}/{chip_name}", # <--- NOW SAVES THE EXACT PATH
                        'year': chip_year,
                        'doy': chip_doy,
                        'min_lat': np.nanmin(lat_array), 
                        'max_lat': np.nanmax(lat_array),
                        'min_lon': np.nanmin(lon_array), 
                        'max_lon': np.nanmax(lon_array)
                    })
                except Exception:
                    pass # Skip chips missing arrays silently
        except Exception as e:
            print(f"Could not open Zarr store: {store_path} | Error: {e}")
            
    print(f"Successfully cataloged bounding boxes for {len(chip_catalog)} Zarr chips.")
    
    # print("\nMapping valid SNOTEL stations to Zarr chips...")
    # station_to_chip = {}
    # unique_chips_mapped = set()
    
    # for _, row in valid_stations.iterrows():
    #     sid = row['Station_ID']
    #     lat = row['Latitude']
    #     lon = row['Longitude']
    #     snotel_year = row['Flight_Year']
    #     snotel_doy = row['Flight_DOY']
        
    #     matched_chips = []
    #     for chip in chip_catalog:
    #         # Check Space and Time
    #         in_bounds = (chip['min_lat'] <= lat <= chip['max_lat']) and (chip['min_lon'] <= lon <= chip['max_lon'])
    #         same_time = (chip['year'] == snotel_year) and (chip['doy'] == snotel_doy)
            
    #         if in_bounds and same_time:
    #             matched_chips.append(chip['chip_path'])
    #             unique_chips_mapped.add(chip['chip_path'])

    #     if matched_chips:
    #         station_to_chip[sid] = ", ".join(matched_chips)
    #     else:
    #         station_to_chip[sid] = "No Chip Found (Review bounds)"

    print("\nMapping valid SNOTEL stations to Zarr chips...")
    station_to_chip = {}
    unique_chips_mapped = set()
    
    for _, row in valid_stations.iterrows():
        sid = row['Station_ID']
        lat = row['Latitude']
        lon = row['Longitude']
        snotel_year = row['Flight_Year']
        snotel_doy = row['Flight_DOY']
        
        # ---> NEW: Create a unique key using Station ID, Year, and DOY
        unique_key = (sid, snotel_year, snotel_doy)
        
        matched_chips = []
        for chip in chip_catalog:
            # Check Space and Time
            in_bounds = (chip['min_lat'] <= lat <= chip['max_lat']) and (chip['min_lon'] <= lon <= chip['max_lon'])
            same_time = (chip['year'] == snotel_year) and (chip['doy'] == snotel_doy)
            
            if in_bounds and same_time:
                matched_chips.append(chip['chip_path'])
                unique_chips_mapped.add(chip['chip_path'])

        if matched_chips:
            station_to_chip[unique_key] = ", ".join(matched_chips) # <--- USE UNIQUE KEY
        else:
            station_to_chip[unique_key] = "No Chip Found (Review bounds)" # <--- USE UNIQUE KEY

    # print("Applying Chip Paths back to the full dataset...")
    
    # def assign_chip(row):
    #     if not row['basin'] or not row['flight_date_observation']: 
    #         return "Needs Generation (Phase 2)"
    #     return station_to_chip.get(row['Station_ID'], "No Chip Found (Review bounds)")
        
    # # Column now specifically indicates it holds the PATH
    # df['Zarr_Chip_Path'] = df.apply(assign_chip, axis=1)

    print("Applying Chip Paths back to the full dataset...")
    
    def assign_chip(row):
        if not row['basin'] or not row['flight_date_observation']: 
            return "Needs Generation (Phase 2)"
            
        # ---> NEW: Look up using the exact same unique key
        unique_key = (row['Station_ID'], row['Flight_Year'], row['Flight_DOY'])
        return station_to_chip.get(unique_key, "No Chip Found (Review bounds)")
        
    # Column now specifically indicates it holds the PATH
    df['Zarr_Chip_Path'] = df.apply(assign_chip, axis=1)
    
    os.makedirs(os.path.dirname(OUTPUT_CSV), exist_ok=True)
    df.to_csv(OUTPUT_CSV, index=False)

    # ==========================================
    # 3. Summary Statistics
    # ==========================================
    total_records = len(df)
    needs_gen = len(df[df['Zarr_Chip_Path'] == "Needs Generation (Phase 2)"])
    mapped = len(df[(df['basin'] == True) & (df['flight_date_observation'] == True) & (~df['Zarr_Chip_Path'].str.contains("No Chip Found"))])
    
    print("\n" + "="*50)
    print("📊 MAPPING SUMMARY (LINKED LIST APPROACH)")
    print("="*50)
    print(f"Total SNOTEL records          : {total_records:,}")
    print(f"✅ Exact Spatio-Temporal Matches: {mapped:,} records")
    print(f"⏳ Needs Data Generation (Out) : {needs_gen:,} records")
    print("-" * 50)
    print(f"🔗 Mapped to {len(unique_chips_mapped)} unique Zarr Chip paths.")
    print("="*50)
    print(f"Finished! Pointer CSV saved to: {OUTPUT_CSV}\n")

if __name__ == "__main__":
    main()