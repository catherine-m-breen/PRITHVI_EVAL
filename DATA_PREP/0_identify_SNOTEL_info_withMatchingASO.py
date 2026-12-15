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
# from rasterio.warp import transform_bounds
# import pandas as pd
# import numpy as np
# import rasterio
# import glob
# import re
# import os
# from datetime import datetime
# from tqdm import tqdm

# # =================================================================
# # 1. SETUP AND DEFINITIONS
# # =================================================================

# # The Train/Val/Test Basin Mapping from your notes
# BASIN_SPLITS = {
#     'train': ['sanjoaquin', 'sanjoaquinmain', 'uscaw', 'uscase', 'uscas',
#               'tuolumne', 'tuolumnecherry', 'uscace', 'uscatb', 'uscate',
#               'gunnison', 'gunnisonlottis', 'taylor', 'taylorandlottis', 'uscogt',
#               'kings', 'kingsmiddlesouth', 'uscakc', 'uscakn',
#               'uscalb', 'upperowensbasin', 'kaweah', 'uscakw', 'conejos', 'uscocj'],
    
#     'val':   ['merced', 'mercedpohono', 'mercedyosemite', 'uscamb',
#               'mono', 'uscalv', 'uscarc'],
              
#     'test':  ['blue', 'blueriver', 'tenmileck2019june13-25', 'uscobr',
#               'gunnisoneastriver', 'uscocb', 'uscoge']
# }

# def get_split_for_basin(raw_basin):
#     rb = raw_basin.lower()
#     for split, basins in BASIN_SPLITS.items():
#         if rb in basins:
#             return split
#     return 'unknown'

# # Your exact date extraction function
# def extract_aso_dates(filename):
#     """Extracts all possible dates from messy ASO target filenames into a list of datetimes."""
#     filename = filename.split('/')[-1]
#     dates = []
    
#     for m in re.finditer(r'(20\d{2})(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])', filename):
#         dates.append(datetime(int(m.group(1)), int(m.group(2)), int(m.group(3))))
#     for m in re.finditer(r'(20\d{2})([A-Za-z]{3,4})(\d{1,2})', filename):
#         try:
#             month_str = m.group(2)[:3].capitalize()
#             dates.append(datetime.strptime(f"{m.group(1)}{month_str}{m.group(3)}", "%Y%b%d"))
#         except ValueError: pass
#     for m in re.finditer(r'(20\d{2})([A-Za-z]{3,4})\d{1,2}-(\d{1,2})', filename):
#         try:
#             month_str = m.group(2)[:3].capitalize()
#             dates.append(datetime.strptime(f"{m.group(1)}{month_str}{m.group(3)}", "%Y%b%d"))
#         except ValueError: pass
#     for m in re.finditer(r'(20\d{2})[A-Za-z]{3,4}\d{1,2}-([A-Za-z]{3,4})(\d{1,2})', filename):
#         try:
#             month_str = m.group(2)[:3].capitalize()
#             dates.append(datetime.strptime(f"{m.group(1)}{month_str}{m.group(3)}", "%Y%b%d"))
#         except ValueError: pass
        
#     return dates

# # =================================================================
# # 2. CATALOG ASO TIFFS (Get bounds, dates, and basins)
# # =================================================================
# print("Scanning ASO TIFFs to extract spatial bounds and flight dates...")
# aso_tif_paths = glob.glob('/discover/nobackup/cmbreen/aso_data_wbasinname/swe_tifs/**/*.tif', recursive=True)

# aso_catalog = []

# for tif_path in tqdm(aso_tif_paths, desc="Cataloging ASO Flights"):
#     filename = os.path.basename(tif_path)
    
#     # 1. Extract raw basin name
#     raw_basin = filename.split('_')[0].lower()
#     split = get_split_for_basin(raw_basin)
    
#     # 2. Extract flight dates
#     flight_dates = extract_aso_dates(filename)
#     if not flight_dates:
#         continue # Skip if we can't figure out when this flight happened
        
#     # # 3. Extract spatial bounds
#     # try:
#     #     with rasterio.open(tif_path) as src:
#     #         bounds = src.bounds
#     #         # Assuming ASO tifs are in UTM/Meters, transform bounds to lat/lon if needed
#     #         # If they are already EPSG:4326, just use bounds directly.
#     #         # (Using a simple bounds check here, adjust projection handling if needed)
#     #         min_lon, min_lat, max_lon, max_lat = bounds.left, bounds.bottom, bounds.right, bounds.top
#     # except Exception:
#     #     continue

#     # 3. Extract spatial bounds
#     try:
#         with rasterio.open(tif_path) as src:
#             # Transform bounds from the TIFF's native CRS to EPSG:4326 (Lat/Lon)
#             min_lon, min_lat, max_lon, max_lat = transform_bounds(src.crs, 'EPSG:4326', *src.bounds)
#     except Exception as e:
#         continue

#     aso_catalog.append({
#         'basin_name': raw_basin,
#         'split': split,
#         'dates': flight_dates, # List of datetimes
#         'min_lon': min_lon, 'max_lon': max_lon,
#         'min_lat': min_lat, 'max_lat': max_lat
#     })

# # =================================================================
# # 3. PROCESS SNOTEL DAILY DATA
# # =================================================================
# # Load the CORRECT daily dataset
# print("\nLoading daily SNOTEL data...")
# daily_snotel_path = '/discover/nobackup/cmbreen/snotel_station_data_ca_co.csv'
# df = pd.read_csv(daily_snotel_path)

# # Ensure Date is a datetime object
# df['Date'] = pd.to_datetime(df['Date'])

# # Create our new columns, defaulting to False/None
# df['basin'] = False
# df['basin_train_val'] = False
# df['flight_date_observation'] = False
# df['basin_name'] = 'Outside'

# # Get unique stations to speed up spatial checking (check space once per station, not per day)
# unique_stations = df[['Station_ID', 'Latitude', 'Longitude']].drop_duplicates()

# print(f"\nMapping {len(unique_stations)} SNOTEL stations to ASO boundaries...")

# # Dictionary to hold spatial match results for each station
# station_metadata = {}

# for _, row in tqdm(unique_stations.iterrows(), total=len(unique_stations)):
#     sid = row['Station_ID']
#     lat = row['Latitude']
#     lon = row['Longitude']
    
#     in_basin = False
#     station_basin_name = 'Outside'
#     station_split = 'unknown'
#     station_flight_dates = set()
    
#     # Check if station falls inside ANY ASO tif
#     for aso in aso_catalog:
#         # NOTE: ASO TIFFs usually use projected meters. If min_lon/max_lon are in meters (e.g. 300000) 
#         # and SNOTEL lon is in degrees (-120.0), this check will fail! 
#         # *If* that is true, you need to use pyproj to convert lat/lon to UTM first.
#         # Assuming for now they match:
#         if (aso['min_lat'] <= lat <= aso['max_lat']) and (aso['min_lon'] <= lon <= aso['max_lon']):
#             in_basin = True
#             station_basin_name = aso['basin_name']
#             station_split = aso['split']
#             # Add all flight dates for this basin to a set
#             for d in aso['dates']:
#                 station_flight_dates.add(d)
                
#     station_metadata[sid] = {
#         'in_basin': in_basin,
#         'basin_name': station_basin_name,
#         'split': station_split,
#         'valid_flight_dates': station_flight_dates
#     }

# # =================================================================
# # 4. APPLY METADATA TO THE FULL DAILY DATAFRAME
# # =================================================================
# print("\nApplying metadata to daily rows...")

# def apply_metadata(row):
#     meta = station_metadata[row['Station_ID']]
    
#     # 1. Basin Spatial Flag
#     in_basin = meta['in_basin']
    
#     # 2. Train/Val Spatial Flag
#     is_train_val = meta['split'] in ['train', 'val']
    
#     # 3. Flight Date Temporal Flag (Is this exact day a flight day for this basin?)
#     is_flight_day = False
#     if in_basin and (row['Date'] in meta['valid_flight_dates']):
#         is_flight_day = True
        
#     return pd.Series([in_basin, is_train_val, is_flight_day, meta['basin_name']])

# # Apply the function to create the new columns
# df[['basin', 'basin_train_val', 'flight_date_observation', 'basin_name']] = df.apply(apply_metadata, axis=1)

# # =================================================================
# # 5. SAVE THE CORRECTED MASTER CSV
# # =================================================================
# output_path = os.path.expanduser('/discover/nobackup/cmbreen/snotel_survey_data_ca_co_wTrainingInfo_DAILY.csv')
# df.to_csv(output_path, index=False)

# print(f"\n✅ DONE! Daily Master CSV saved to:")
# print(f"   {output_path}")

# # Quick summary
# print("\n--- Summary Statistics ---")
# print(f"Total Daily Observations: {len(df):,}")
# print(f"Observations INSIDE Basins: {df['basin'].sum():,}")
# print(f"Exact ASO Flight Observations (inside basin AND on flight date): {df['flight_date_observation'].sum():,}")


# # =================================================================
# # 6. SUMMARY & SCENARIO BREAKDOWN
# # =================================================================
# print("\n--- Summary Statistics ---")
# print(f"Total Daily Observations: {len(df):,}")
# print(f"Observations INSIDE Basins: {df['basin'].sum():,}")
# print(f"Exact ASO Flight Observations: {df['flight_date_observation'].sum():,}")

# print("\n--- 3 Dataset Scenarios Breakdown ---")
# scen1_count = ((df['basin'] == True) & (df['flight_date_observation'] == True)).sum()
# scen2_count = ((df['basin'] == True) & (df['flight_date_observation'] == False)).sum()
# scen3_count = (df['basin'] == False).sum()

# print(f"Scenario 1 (Inside ASO + Exact Flight Date):     {scen1_count:,}")
# print(f"Scenario 2 (Inside ASO + Non-Matching Date):     {scen2_count:,}")
# print(f"Scenario 3 (Outside ASO Basins):                 {scen3_count:,}")
# print("-" * 50)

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

# The Train/Val/Test Basin Mapping from your notes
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
    """Extracts all possible dates from messy ASO target filenames into a list of datetimes."""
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

# =================================================================
# 2. CATALOG ASO TIFFS (Get bounds, dates, and basins)
# =================================================================
print("Scanning ASO TIFFs to extract spatial bounds and flight dates...")
aso_tif_paths = glob.glob('/discover/nobackup/cmbreen/aso_data_wbasinname/swe_tifs/**/*.tif', recursive=True)

aso_catalog = []

for tif_path in tqdm(aso_tif_paths, desc="Cataloging ASO Flights"):
    filename = os.path.basename(tif_path)
    
    # 1. Extract raw basin name
    raw_basin = filename.split('_')[0].lower()
    split = get_split_for_basin(raw_basin)
    
    # 2. Extract flight dates
    flight_dates = extract_aso_dates(filename)
    if not flight_dates:
        continue # Skip if we can't figure out when this flight happened
        
    # 3. Extract spatial bounds and transform to Lat/Lon
    try:
        with rasterio.open(tif_path) as src:
            # Transform bounds from the TIFF's native CRS to EPSG:4326 (Lat/Lon)
            min_lon, min_lat, max_lon, max_lat = transform_bounds(src.crs, 'EPSG:4326', *src.bounds)
    except Exception:
        continue

    aso_catalog.append({
        'basin_name': raw_basin,
        'split': split,
        'dates': flight_dates, # List of datetimes
        'min_lon': min_lon, 'max_lon': max_lon,
        'min_lat': min_lat, 'max_lat': max_lat
    })

# =================================================================
# 3. PROCESS SNOTEL DAILY DATA
# =================================================================
print("\nLoading daily SNOTEL data...")
daily_snotel_path = '/discover/nobackup/cmbreen/snotel_station_data_ca_co.csv'
df = pd.read_csv(daily_snotel_path)

# Ensure Date is a datetime object
df['Date'] = pd.to_datetime(df['Date'])

# Create our new columns, defaulting to False/None
df['basin'] = False
df['basin_train_val'] = False
df['flight_date_observation'] = False
df['basin_name'] = 'Outside'

# Get unique stations to speed up spatial checking (check space once per station, not per day)
unique_stations = df[['Station_ID', 'Latitude', 'Longitude']].drop_duplicates()

print(f"\nMapping {len(unique_stations)} SNOTEL stations to ASO boundaries...")

# Dictionary to hold spatial match results for each station
station_metadata = {}

for _, row in tqdm(unique_stations.iterrows(), total=len(unique_stations)):
    sid = row['Station_ID']
    lat = row['Latitude']
    lon = row['Longitude']
    
    in_basin = False
    station_basin_name = 'Outside'
    station_split = 'unknown'
    station_flight_dates = set()
    
    # Check if station falls inside ANY ASO tif
    for aso in aso_catalog:
        if (aso['min_lat'] <= lat <= aso['max_lat']) and (aso['min_lon'] <= lon <= aso['max_lon']):
            in_basin = True
            station_basin_name = aso['basin_name']
            station_split = aso['split']
            # Add all flight dates for this basin to a set
            for d in aso['dates']:
                station_flight_dates.add(d)
                
    station_metadata[sid] = {
        'in_basin': in_basin,
        'basin_name': station_basin_name,
        'split': station_split,
        'valid_flight_dates': station_flight_dates
    }

# =================================================================
# 4. APPLY METADATA TO THE FULL DAILY DATAFRAME
# =================================================================
print("\nApplying metadata to daily rows...")

def apply_metadata(row):
    meta = station_metadata[row['Station_ID']]
    
    # 1. Basin Spatial Flag
    in_basin = meta['in_basin']
    
    # 2. Train/Val Spatial Flag
    is_train_val = meta['split'] in ['train', 'val']
    
    # 3. Flight Date Temporal Flag (Is this exact day a flight day for this basin?)
    is_flight_day = False
    if in_basin and (row['Date'] in meta['valid_flight_dates']):
        is_flight_day = True
        
    return pd.Series([in_basin, is_train_val, is_flight_day, meta['basin_name']])

# Apply the function to create the new columns
df[['basin', 'basin_train_val', 'flight_date_observation', 'basin_name']] = df.apply(apply_metadata, axis=1)

# =================================================================
# 5. SAVE THE CORRECTED MASTER CSV
# =================================================================
output_path = os.path.expanduser('/discover/nobackup/cmbreen/snotel_survey_data_ca_co_wTrainingInfo_DAILY.csv')
df.to_csv(output_path, index=False)

print(f"\n✅ DONE! Daily Master CSV saved to:")
print(f"   {output_path}")

# =================================================================
# 6. SUMMARY & SCENARIO BREAKDOWN
# =================================================================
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