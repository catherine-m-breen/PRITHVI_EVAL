'''

We will actually HOLD OFF on running this and instead use this spreadsheet: 

OUTPUT_CSV = os.path.expanduser('~/SNOTEL_analysis/snotel_survey_data_ca_co_wChipID.csv')

as our linked list to point to Mahya's paths when we do the prediction 
'''

import os
import glob
import pandas as pd
import numpy as np
import zarr
import datetime

# ==========================================
# 1. Configuration & Paths
# ==========================================
INPUT_CSV = os.path.expanduser('/discover/nobackup/cmbreen/snotel_survey_data_ca_co_wTrainingInfo.csv')
OUTPUT_CSV = os.path.expanduser('/discover/nobackup/cmbreen/snotel_survey_data_ca_co_wChipID.csv')

# Mahya's root directory for the completed Zarr chips
MAHYA_ZARR_ROOT = '/gpfsm/dnb07/projects/p228/mahya/Data/snow/output_zarr_chips_new'

# The heavy-storage directories on nobackup
OVERLAP_DIR = '/discover/nobackup/cmbreen/prithvi/SNOTEL_CHIPS_WITH_ASO_OVERLAP'
NO_OVERLAP_DIR = '/discover/nobackup/cmbreen/prithvi/SNOTEL_CHIPS_WITHOUT_ASO_OVERLAP'

# ==========================================
# 2. Main Processing Logic
# ==========================================
def main():
    os.makedirs(OVERLAP_DIR, exist_ok=True)
    os.makedirs(NO_OVERLAP_DIR, exist_ok=True)
    print(f"Ensured organization directories exist on nobackup:\n - {OVERLAP_DIR}\n - {NO_OVERLAP_DIR}\n")

    # print(f"Loading SNOTEL dataset from {INPUT_CSV}...")
    # df = pd.read_csv(INPUT_CSV)
    
    # # MODIFICATION 1: Only find unique stations that have BOTH Basin=True AND FlightDate=True
    # valid_rows = df[(df['basin'] == True) & (df['flight_date_observation'] == True)]
    # valid_stations = valid_rows[['Station_ID', 'Latitude', 'Longitude']].drop_duplicates()

    print(f"Loading SNOTEL dataset from {INPUT_CSV}...")
    df = pd.read_csv(INPUT_CSV)
    
    # --- NEW: Convert 6/1/2018 to Year and DOY integers ---
    temp_date = pd.to_datetime(df['Your_Date_Column']) # <--- CHANGE COLUMN NAME HERE
    df['Flight_Year'] = temp_date.dt.year
    df['Flight_DOY'] = temp_date.dt.dayofyear
    # ------------------------------------------------------
    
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
            path_parts = store_path.split('/')
            split_name = path_parts[-2]
            watershed_name = path_parts[-1]
            
            root = zarr.open(store_path, mode='r')
            
        #     for chip_name in root.group_keys():
        #         try:
        #             lat_array = root[chip_name]['lat'][:]
        #             lon_array = root[chip_name]['lon'][:]
                    
        #             chip_catalog.append({
        #                 'chip_id': f"{split_name}/{watershed_name}/{chip_name}",
        #                 'store_path': store_path,
        #                 'split_name': split_name,
        #                 'watershed_name': watershed_name,
        #                 'chip_name': chip_name,
        #                 'min_lat': np.nanmin(lat_array), 'max_lat': np.nanmax(lat_array),
        #                 'min_lon': np.nanmin(lon_array), 'max_lon': np.nanmax(lon_array)
        #             })
        #         except Exception:
        #             pass # Skip chips missing lat/lon arrays silently
        # except Exception as e:
        #     print(f"Could not open Zarr store: {store_path} | Error: {e}")
            

            for chip_name in root.group_keys():
                try:
                    lat_array = root[chip_name]['lat'][:]
                    lon_array = root[chip_name]['lon'][:]
                    
                    # --- NEW: Grab Year and DOY from the chip ---
                    chip_year = int(np.nanmax(root[chip_name]['year'][:]))
                    chip_doy = int(np.nanmax(root[chip_name]['doy'][:]))
                    # --------------------------------------------
                    
                    chip_catalog.append({
                        'chip_id': f"{split_name}/{watershed_name}/{chip_name}",
                        'store_path': store_path,
                        'split_name': split_name,
                        'watershed_name': watershed_name,
                        'chip_name': chip_name,
                        'year': chip_year, # ADDED
                        'doy': chip_doy,   # ADDED
                        'min_lat': np.nanmin(lat_array), 'max_lat': np.nanmax(lat_array),
                        'min_lon': np.nanmin(lon_array), 'max_lon': np.nanmax(lon_array)
                    })
                except Exception:
                    pass # Skip chips missing arrays silently

        except Exception as e:
            print(f"Could not open Zarr store: {store_path} | Error: {e}")
    print(f"Successfully cataloged bounding boxes for {len(chip_catalog)} Zarr chips.")
    
    print("\nMapping valid SNOTEL stations to Zarr chips...")
    station_to_chip = {}
    chips_to_copy = set()
    
    for _, row in valid_stations.iterrows():
        sid = row['Station_ID']
        lat = row['Latitude']
        lon = row['Longitude']
        
        # --- NEW: Get the station's target time ---
        snotel_year = row['Flight_Year']
        snotel_doy = row['Flight_DOY']
        # ------------------------------------------
        
        matched_chips = []
        for chip in chip_catalog:
            # Check Space
            in_bounds = (chip['min_lat'] <= lat <= chip['max_lat']) and (chip['min_lon'] <= lon <= chip['max_lon'])
            
            # Check Time
            same_time = (chip['year'] == snotel_year) and (chip['doy'] == snotel_doy)
            
            # If BOTH are true, we found our exact chip!
            if in_bounds and same_time:
                matched_chips.append(chip['chip_id'])
                
                chips_to_copy.add((
                    chip['store_path'], 
                    chip['split_name'], 
                    chip['watershed_name'], 
                    chip['chip_name']
                ))

        if matched_chips:
            station_to_chip[sid] = ", ".join(matched_chips)
        else:
            station_to_chip[sid] = "No Chip Found (Review bounds)"

    print("Applying Chip IDs back to the full dataset...")
    
    # MODIFICATION 2: Assign chip ONLY if BOTH conditions are met for that specific row
    def assign_chip(row):
        # If it's outside the basin OR it's not a flight date, we have to generate it later
        if not row['basin'] or not row['flight_date_observation']: 
            return "Needs Generation (Phase 2)"
        
        # If it IS a flight date inside the basin, grab the chip ID
        return station_to_chip.get(row['Station_ID'], "No Chip Found (Review bounds)")
        
    df['Zarr_Chip_ID'] = df.apply(assign_chip, axis=1)
    
    os.makedirs(os.path.dirname(OUTPUT_CSV), exist_ok=True)
    df.to_csv(OUTPUT_CSV, index=False)

    # ==========================================
    # 3. Zarr Copying Logic
    # ==========================================
    print(f"\nCopying {len(chips_to_copy)} matched chips into your drive...")
    print(f"Destination: {OVERLAP_DIR}")
    
    for i, (src_store_path, split_name, watershed_name, chip_name) in enumerate(chips_to_copy):
        try:
            dest_split_dir = os.path.join(OVERLAP_DIR, split_name)
            os.makedirs(dest_split_dir, exist_ok=True)
            
            dest_store_path = os.path.join(dest_split_dir, watershed_name)
            
            src_root = zarr.open(src_store_path, mode='r')
            dest_root = zarr.open(dest_store_path, mode='a')
            
            if not dest_root.attrs:
                dest_root.attrs.update(src_root.attrs)
                
            if chip_name not in dest_root:
                zarr.copy(src_root[chip_name], dest_root, name=chip_name)
                
            if (i + 1) % 10 == 0:
                print(f"  ...Copied {i + 1} / {len(chips_to_copy)} chips")
                
        except Exception as e:
            print(f"Error copying {chip_name} from {watershed_name}: {e}")

    # ==========================================
    # 4. Summary Statistics
    # ==========================================
    total_records = len(df)
    needs_gen = len(df[df['Zarr_Chip_ID'] == "Needs Generation (Phase 2)"])
    mapped = len(df[(df['basin'] == True) & (df['flight_date_observation'] == True) & (~df['Zarr_Chip_ID'].str.contains("No Chip Found"))])
    
    print("\n" + "="*50)
    print("📊 MAPPING & COPYING SUMMARY")
    print("="*50)
    print(f"Total SNOTEL records          : {total_records:,}")
    print(f"✅ Exact Spatio-Temporal Matches: {mapped:,} records")
    print(f"⏳ Needs Data Generation (Out) : {needs_gen:,} records")
    print("-" * 50)
    print(f"📁 Copied {len(chips_to_copy)} unique Zarr Chips to:")
    print(f"   {OVERLAP_DIR}")
    print("="*50)
    print(f"Finished! Output saved to: {OUTPUT_CSV}\n")

if __name__ == "__main__":
    main()