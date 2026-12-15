'''
look at all SNOTEL information adn identify the following criteria: 

3 dataset scenarios
SNOTEL stations inside ASO basins with matching flight dates
Action: Dictionary pointing to Mahya’s paths; no further processing
SNOTEL stations inside ASO basins and non-matching flight dates
Action: Used static variables (topography, pulled HLS and adjusted climate data to new dates)
SNOTEL stations outside ASO basins (and all other novel locations)
Action: Same as scenario #2 with fresh pulls for static variables (i.e., elevation) 
Advantage: enables testing in additional states. 


'''

import pandas as pd
import numpy as np
import rasterio
from rasterio.warp import transform_bounds
import glob
import re
import os
from datetime import datetime
from tqdm import tqdm

# =================================================================
# 1. SETUP AND DEFINITIONS
# =================================================================
BASIN_SPLITS = {
    'train': ['sanjoaquin', 'sanjoaquinmain', 'uscaw', 'uscase', 'uscas',
              'tuolumne', 'tuolumnecherry', 'uscace', 'uscatb', 'uscate',
              'gunnison', 'gunnisonlottis', 'taylor', 'taylorandlottis', 'uscogt',
              'kings', 'kingsmiddlesouth', 'uscakc', 'uscakn',
              'uscalb', 'upperowensbasin', 'kaweah', 'uscakw', 'conejos', 'uscocj'],
    
    'val':   ['merced', 'mercedpohono', 'mercedyosemite', 'uscamb',
              'mono', 'uscalv', 'uscarc'],
              
    'test':  ['blue', 'blueriver', 'tenmileck2019june13-25', 'uscobr',
              'gunnisoneastriver', 'uscocb', 'uscoge']
}

def get_split_for_basin(raw_basin):
    rb = raw_basin.lower()
    for split, basins in BASIN_SPLITS.items():
        if rb in basins:
            return split
    return 'unknown'

def extract_aso_dates(filename):
    filename = filename.split('/')[-1]
    dates = []
    
    for m in re.finditer(r'(20\d{2})(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])', filename):
        dates.append(datetime(int(m.group(1)), int(m.group(2)), int(m.group(3))))
    for m in re.finditer(r'(20\d{2})([A-Za-z]{3,4})(\d{1,2})', filename):
        try:
            month_str = m.group(2)[:3].capitalize()
            dates.append(datetime.strptime(f"{m.group(1)}{month_str}{m.group(3)}", "%Y%b%d"))
        except ValueError: pass
    for m in re.finditer(r'(20\d{2})([A-Za-z]{3,4})\d{1,2}-(\d{1,2})', filename):
        try:
            month_str = m.group(2)[:3].capitalize()
            dates.append(datetime.strptime(f"{m.group(1)}{month_str}{m.group(3)}", "%Y%b%d"))
        except ValueError: pass
    for m in re.finditer(r'(20\d{2})[A-Za-z]{3,4}\d{1,2}-([A-Za-z]{3,4})(\d{1,2})', filename):
        try:
            month_str = m.group(2)[:3].capitalize()
            dates.append(datetime.strptime(f"{m.group(1)}{month_str}{m.group(3)}", "%Y%b%d"))
        except ValueError: pass
        
    return dates

# # =================================================================
# # 2. CATALOG ASO TIFFS
# # =================================================================
# print("Scanning ASO TIFFs to extract spatial bounds and flight dates...")
# aso_tif_paths = glob.glob('/discover/nobackup/cmbreen/aso_data_wbasinname/swe_tifs/**/*.tif', recursive=True)

# aso_catalog = []

# for tif_path in tqdm(aso_tif_paths, desc="Cataloging ASO Flights"):
#     filename = os.path.basename(tif_path)
    
#     raw_basin = filename.split('_')[0].lower()
#     split = get_split_for_basin(raw_basin)
    
#     flight_dates = extract_aso_dates(filename)
#     if not flight_dates:
#         continue 
        
#     import IPython
#     #IPython.embed()

#     import os

#     # Completely REMOVE the conflicting environment variables if they exist
#     os.environ.pop('PROJ_LIB', None)
#     os.environ.pop('PROJ_DATA', None)

#     # Now import rasterio (it should automatically use its own internal PROJ data)
#     import rasterio
#     from rasterio.warp import transform_bounds
#     ########
#     with rasterio.open(tif_path) as src:
#         min_lon, min_lat, max_lon, max_lat = transform_bounds(src.crs, 'EPSG:4326', *src.bounds)
#         #  min_lon, min_lat, max_lon, max_lat = transform_bounds(src.crs, 'EPSG:4326', *src.bounds)

#     aso_catalog.append({
#         'basin_name': raw_basin,
#         'split': split,
#         'dates': flight_dates,
#         'min_lon': min_lon, 'max_lon': max_lon,
#         'min_lat': min_lat, 'max_lat': max_lat
#     })

# print(f"Successfully cataloged {len(aso_catalog)} ASO TIFFs with valid bounds and dates.")

# =================================================================
# 2. CATALOG ASO TIFFS
# =================================================================
print("Scanning ASO TIFFs to extract spatial bounds and flight dates...")
aso_tif_paths = glob.glob('/discover/nobackup/cmbreen/aso_data_wbasinname/swe_tifs/**/*.tif', recursive=True)

# ---> MOVED THESE OUTSIDE THE LOOP FOR SPEED <---
import os
os.environ.pop('PROJ_LIB', None)
os.environ.pop('PROJ_DATA', None)
import rasterio
from rasterio.warp import transform_bounds

# ---> NEW: Create a flat list of all known basins to search for <---
ALL_KNOWN_BASINS = [basin for basins_list in BASIN_SPLITS.values() for basin in basins_list]

aso_catalog = []

for tif_path in tqdm(aso_tif_paths, desc="Cataloging ASO Flights"):
    filename = os.path.basename(tif_path)
    filename_lower = filename.lower()
    
    # ---> NEW: Bulletproof Basin Name Extraction <---
    raw_basin = "unknown"
    for known_basin in ALL_KNOWN_BASINS:
        if known_basin in filename_lower:
            raw_basin = known_basin
            break
            
    # Fallback to the directory name if it still can't find it
    if raw_basin == "unknown":
        raw_basin = tif_path.split('/')[-2].lower()
    # ------------------------------------------------
    
    split = get_split_for_basin(raw_basin)
    
    flight_dates = extract_aso_dates(filename)
    if not flight_dates:
        continue 
        
    with rasterio.open(tif_path) as src:
        min_lon, min_lat, max_lon, max_lat = transform_bounds(src.crs, 'EPSG:4326', *src.bounds)

    aso_catalog.append({
        'basin_name': raw_basin,
        'split': split,
        'dates': flight_dates,
        'min_lon': min_lon, 'max_lon': max_lon,
        'min_lat': min_lat, 'max_lat': max_lat
    })

print(f"Successfully cataloged {len(aso_catalog)} ASO TIFFs with valid bounds and dates.")

# =================================================================
# 3. PROCESS SNOTEL DAILY DATA (Station-level mapping)
# =================================================================
print("\nLoading daily SNOTEL data...")
daily_snotel_path = '/discover/nobackup/cmbreen/snotel_station_data_ca_co.csv'
df = pd.read_csv(daily_snotel_path)

df['Date'] = pd.to_datetime(df['Date']).dt.normalize()

unique_stations = df[['Station_ID', 'Latitude', 'Longitude']].drop_duplicates()
print(f"\nMapping {len(unique_stations)} SNOTEL stations to ASO boundaries...")

station_metadata = {}
matched_station_count = 0

# Using to_dict('records') prevents Pandas from silently changing Station_ID to a float!
for row in tqdm(unique_stations.to_dict('records')):
    sid = row['Station_ID']
    lat = float(row['Latitude'])
    lon = float(row['Longitude'])
    
    in_basin = False
    station_basin_name = 'Outside'
    station_split = 'unknown'
    station_flight_dates = set()
    
    for aso in aso_catalog:
        if (aso['min_lat'] <= lat <= aso['max_lat']) and (aso['min_lon'] <= lon <= aso['max_lon']):
            in_basin = True
            station_basin_name = aso['basin_name']
            station_split = aso['split']
            for d in aso['dates']:
                station_flight_dates.add(d)
                
    if in_basin:
        matched_station_count += 1
                
    station_metadata[sid] = {
        'in_basin': in_basin,
        'basin_name': station_basin_name,
        'split': station_split,
        'valid_flight_dates': station_flight_dates
    }

print(f"Found {matched_station_count} unique SNOTEL stations inside ASO boundaries!")

# =================================================================
# 4. FAST VECTORIZED APPLICATION TO DAILY DATAFRAME
# =================================================================
print("\nApplying metadata to 1.9M daily rows (Vectorized)...")

# 1. Fast mapping for station-level static variables
df['basin'] = df['Station_ID'].map(lambda x: station_metadata[x]['in_basin']).fillna(False).astype(bool)
df['basin_train_val'] = df['Station_ID'].map(lambda x: station_metadata[x]['split'] in ['train', 'val']).fillna(False).astype(bool)
df['basin_name'] = df['Station_ID'].map(lambda x: station_metadata[x]['basin_name']).fillna('Outside')

# 2. Fast mapping for exact flight dates
valid_station_dates = set()
for sid, meta in station_metadata.items():
    if meta['in_basin']:
        for d in meta['valid_flight_dates']:
            valid_station_dates.add((sid, pd.Timestamp(d)))

df['flight_date_observation'] = [(s, d) in valid_station_dates for s, d in zip(df['Station_ID'], df['Date'])]

# =================================================================
# 5. SAVE AND SUMMARIZE
# =================================================================
output_path = '/discover/nobackup/cmbreen/snotel_survey_data_ca_co_wTrainingInfo_DAILY.csv'
df.to_csv(output_path, index=False)

print(f"\n✅ DONE! Daily Master CSV saved to:")
print(f"   {output_path}")

print("\n--- Summary Statistics ---")
print(f"Total Daily Observations: {len(df):,}")
print(f"Observations INSIDE Basins: {df['basin'].sum():,}")
print(f"Exact ASO Flight Observations: {df['flight_date_observation'].sum():,}")

print("\n--- 3 Dataset Scenarios Breakdown ---")
scen1_count = ((df['basin'] == True) & (df['flight_date_observation'] == True)).sum()
scen2_count = ((df['basin'] == True) & (df['flight_date_observation'] == False)).sum()
scen3_count = (df['basin'] == False).sum()

print(f"Scenario 1 (Inside ASO + Exact Flight Date):     {scen1_count:,}")
print(f"Scenario 2 (Inside ASO + Non-Matching Date):     {scen2_count:,}")
print(f"Scenario 3 (Outside ASO Basins):                 {scen3_count:,}")
print("-" * 50)