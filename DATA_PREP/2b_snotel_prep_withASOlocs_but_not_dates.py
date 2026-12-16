#!/usr/bin/env python3
"""
Custom Stage 1: SNOTEL-Base Zarr Chip Generator

This script replaces "Stage 1 (LiDAR SWE)" for stations that DO NOT have an
overlapping ASO flight. It reads a SNOTEL CSV, builds a 224x224 grid (30m res)
centered on the station, places the measured SNOTEL SWE in the center pixel,
and structures the Zarr file exactly how Mahya's Stage 2-4 scripts expect.
"""

# import os
# import glob
# import zarr
# import numpy as np
# import pandas as pd
# import rasterio
# from rasterio.windows import from_bounds
# from pyproj import Transformer
# from rasterio.crs import CRS
# from datetime import datetime
# from tqdm import tqdm

# # =============================================================================
# # 1. CONFIGURATION PATHS (UPDATE THESE)
# # =============================================================================
# INPUT_CSV = os.path.expanduser('~/SNOTEL_analysis/snotel_survey_data_ca_co_wChipID.csv')
# ZARR_OUTPUT_DIR = '/discover/nobackup/cmbreen/prithvi/SNOTEL_CHIPS_WITHOUT_ASO_OVERLAP'
# ELEVATION_DIR = '/home/mghaziza/JupyterLinks/projects/hydro-proc/mahya/Data/snow/climate/PRISM/dem_products_colorado'

# # Column names in your CSV
# COL_STATION_ID = 'Station_ID'
# COL_LAT = 'Latitude'
# COL_LON = 'Longitude'
# COL_DATE = 'Date'              # The column containing May-22, Jun-18, etc.
# COL_SWE = 'SWE_in'             # The column containing ground-truth SWE
# COL_FLIGHT_OBS = 'flight_date_observation'

# CHIP_SIZE = 224
# PIXEL_SIZE_METERS = 30.0

# # =============================================================================
# # 2. HELPER FUNCTIONS
# # =============================================================================

# def generate_chip_grid(lat, lon, chip_size, pixel_size):
#     """
#     Generate a 224x224 grid of lat/lons centered on a specific point.
#     Uses EPSG:5070 (CONUS Albers Equal Area) to ensure accurate 30m spacing.
#     """
#     to_meters = Transformer.from_crs("EPSG:4326", "EPSG:5070", always_xy=True)
#     to_degrees = Transformer.from_crs("EPSG:5070", "EPSG:4326", always_xy=True)
    
#     # Project center to meters
#     cx, cy = to_meters.transform(lon, lat)
    
#     # Create 1D arrays of coordinates (center pixel is at index 112)
#     half = chip_size // 2
#     x_coords = cx + (np.arange(chip_size) - half + 0.5) * pixel_size
#     y_coords = cy + (half - np.arange(chip_size) - 0.5) * pixel_size # y decreases downward
    
#     # Create 2D meshgrids
#     xv, yv = np.meshgrid(x_coords, y_coords)
    
#     # Project back to degrees
#     grid_lon, grid_lat = to_degrees.transform(xv, yv)
    
#     return grid_lat.astype(np.float32), grid_lon.astype(np.float32), (cx, cy)

# def extract_elevation(dem_dir, lat_grid, lon_grid, chip_size):
#     """
#     Searches DEM directory for a covering tile and samples elevation for the grid.
#     """
#     dem_files = glob.glob(os.path.join(dem_dir, "*.tif"))
#     elevation = np.full((chip_size, chip_size), np.nan, dtype=np.float32)
    
#     if not dem_files:
#         return elevation, False

#     # Get bounding box of the chip in lat/lon
#     min_lon, max_lon = lon_grid.min(), lon_grid.max()
#     min_lat, max_lat = lat_grid.min(), lat_grid.max()

#     for dem_path in dem_files:
#         try:
#             with rasterio.open(dem_path) as src:
#                 # Basic check to see if bounding boxes overlap
#                 src_bounds = src.bounds
#                 if src.crs == CRS.from_epsg(4326):
#                     if (min_lon > src_bounds.right or max_lon < src_bounds.left or
#                         min_lat > src_bounds.top or max_lat < src_bounds.bottom):
#                         continue
                        
#                 # Transform grid to DEM's CRS and sample
#                 if src.crs != CRS.from_epsg(4326):
#                     trans = Transformer.from_crs("EPSG:4326", src.crs, always_xy=True)
#                     xs, ys = trans.transform(lon_grid.ravel(), lat_grid.ravel())
#                 else:
#                     xs, ys = lon_grid.ravel(), lat_grid.ravel()
                    
#                 xs, ys = np.array(xs), np.array(ys)
                
#                 # Check bounds again in native CRS
#                 if (xs.min() > src_bounds.right or xs.max() < src_bounds.left or
#                     ys.min() > src_bounds.top or ys.max() < src_bounds.bottom):
#                     continue

#                 # Sample data
#                 inv = ~src.transform
#                 cols, rows = inv * (xs, ys)
#                 rows = np.clip(rows.astype(int), 0, src.height - 1)
#                 cols = np.clip(cols.astype(int), 0, src.width - 1)
                
#                 dem_data = src.read(1)
#                 nodata = src.nodata if src.nodata is not None else -9999
                
#                 sampled = dem_data[rows, cols].reshape(chip_size, chip_size).astype(np.float32)
#                 sampled[sampled == nodata] = np.nan
                
#                 # If we got valid data, fill our array and return
#                 valid_mask = ~np.isnan(sampled)
#                 if np.any(valid_mask):
#                     elevation[valid_mask] = sampled[valid_mask]
#                     return elevation, True
#         except Exception:
#             continue
            
#     return elevation, False

# # =============================================================================
# # 3. MAIN SCRIPT
# # =============================================================================

# def main():
#     os.makedirs(ZARR_OUTPUT_DIR, exist_ok=True)
    
#     print(f"Loading SNOTEL dataset from {INPUT_CSV}...")
#     df = pd.read_csv(INPUT_CSV)
    
#     # Filter for stations WITHOUT an ASO flight overlap
#     # We cast to string to safely handle both Boolean False and string "False"
#     mask_no_flight = df[COL_FLIGHT_OBS].astype(str).str.upper() == 'FALSE'
#     df_target = df[mask_no_flight].copy()
    
#     if df_target.empty:
#         print("No stations found where flight_date_observation is False.")
#         return
        
#     # Standardize the dates
#     df_target['Date_Parsed'] = pd.to_datetime(df_target[COL_DATE])
#     df_target['Date_Str'] = df_target['Date_Parsed'].dt.strftime('%Y-%m-%d')
#     df_target['Year'] = df_target['Date_Parsed'].dt.year
#     df_target['DOY'] = df_target['Date_Parsed'].dt.dayofyear
    
#     stations = df_target[COL_STATION_ID].unique()
#     print(f"Found {len(df_target)} records across {len(stations)} unique stations to generate.")

#     pbar = tqdm(stations, desc="Generating SNOTEL Base Chips")
    
#     for station in pbar:
#         station_df = df_target[df_target[COL_STATION_ID] == station].sort_values('Date_Parsed')
        
#         # Grab static station coordinates
#         lat = station_df[COL_LAT].iloc[0]
#         lon = station_df[COL_LON].iloc[0]
        
#         # Create output Zarr architecture
#         ws_name = f"SNOTEL_{station}"
#         output_zarr = os.path.join(ZARR_OUTPUT_DIR, f"{ws_name}_watershed.zarr")
        
#         store = zarr.DirectoryStore(output_zarr)
#         root = zarr.group(store=store, overwrite=True)
        
#         # 1. Generate Lat/Lon Grid & Sample Elevation
#         lat_grid, lon_grid, center_m = generate_chip_grid(lat, lon, CHIP_SIZE, PIXEL_SIZE_METERS)
#         elevation_grid, has_elevation = extract_elevation(ELEVATION_DIR, lat_grid, lon_grid, CHIP_SIZE)
        
#         # 2. Setup Timesteps
#         n_timesteps = len(station_df)
#         dates_list = station_df['Date_Str'].tolist()
#         years = station_df['Year'].values.astype(np.int16)
#         doys = station_df['DOY'].values.astype(np.int16)
        
#         # 3. Create Root Attributes
#         root.attrs['watershed'] = ws_name
#         root.attrs['n_chips'] = 1
#         root.attrs['n_timesteps'] = n_timesteps
#         root.attrs['chip_size'] = CHIP_SIZE
#         root.attrs['stride'] = CHIP_SIZE
#         root.attrs['dates'] = dates_list
#         root.attrs['swe_processed'] = True
#         root.attrs['has_elevation'] = has_elevation
        
#         # 4. Create the single Chip Group
#         cg = root.create_group('chip_0')
        
#         # Static Arrays
#         cg.array('lat', lat_grid, chunks=(CHIP_SIZE, CHIP_SIZE), dtype='float32')
#         cg.array('lon', lon_grid, chunks=(CHIP_SIZE, CHIP_SIZE), dtype='float32')
#         if has_elevation:
#             e = cg.array('elevation', elevation_grid, chunks=(CHIP_SIZE, CHIP_SIZE), dtype='float32')
#             e.attrs['units'] = 'meters'
            
#         cg.array('year', years, chunks=(n_timesteps,), dtype='int16')
#         cg.array('doy', doys, chunks=(n_timesteps,), dtype='int16')
        
#         # 5. Populate SWE and MASK over time
#         swe_arr = cg.create_dataset('swe', shape=(n_timesteps, CHIP_SIZE, CHIP_SIZE), 
#                                     chunks=(1, CHIP_SIZE, CHIP_SIZE), dtype='float32', fill_value=np.nan)
#         mask_arr = cg.create_dataset('mask', shape=(n_timesteps, CHIP_SIZE, CHIP_SIZE), 
#                                      chunks=(1, CHIP_SIZE, CHIP_SIZE), dtype='bool')
        
#         # Write SNOTEL data to the center pixel (112, 112)
#         center_idx = CHIP_SIZE // 2
#         for t_idx, (_, row) in enumerate(station_df.iterrows()):
#             swe_val = float(row[COL_SWE])
            
#             # Fill temporal chip with NaNs/False
#             t_swe = np.full((CHIP_SIZE, CHIP_SIZE), np.nan, dtype=np.float32)
#             t_mask = np.zeros((CHIP_SIZE, CHIP_SIZE), dtype=bool)
            
#             # Inject ground truth into the center pixel
#             # NOTE: If you need SWE in meters instead of inches, change to: swe_val * 0.0254
#             t_swe[center_idx, center_idx] = swe_val 
#             t_mask[center_idx, center_idx] = True
            
#             swe_arr[t_idx] = t_swe
#             mask_arr[t_idx] = t_mask

#         # 6. Final Chip Attributes
#         cg.attrs['chip_id'] = 0
#         cg.attrs['bounds'] = [float(lon_grid.min()), float(lat_grid.min()), 
#                               float(lon_grid.max()), float(lat_grid.max())]
#         cg.attrs['row'] = 0
#         cg.attrs['col'] = 0
#         # Valid ratio is extremely small because it's only 1 pixel out of 50,176
#         cg.attrs['valid_ratio'] = 1.0 / (CHIP_SIZE * CHIP_SIZE) 

#     print(f"\n✅ Successfully generated {len(stations)} base Zarr chips.")
#     print(f"Destination: {ZARR_OUTPUT_DIR}")
#     print("You can now pass this directory directly to Mahya's Stage 2 pipeline!")

# if __name__ == "__main__":
#     main()

'''
try 2 
this one did it for monthly snotel 
didn't include elevation 
and was doing it for snotel dates in the 1960s which we don't care about 
'''


# import os
# import zarr
# import numpy as np
# import pandas as pd
# import rasterio
# from pyproj import Transformer
# from rasterio.crs import CRS
# from tqdm import tqdm

# # =============================================================================
# # 1. CONFIGURATION PATHS (UPDATED)
# # =============================================================================
# INPUT_CSV = os.path.expanduser('/discover/nobackup/cmbreen/snotel_survey_data_ca_co_wChipID.csv')
# ZARR_OUTPUT_DIR = '/discover/nobackup/cmbreen/prithvi/SNOTEL_CHIPS_WITHOUT_ASO_OVERLAP'
# # UPDATED PATH: Pointing to your newly downloaded DEMs
# ELEVATION_DIR = '/discover/nobackup/cmbreen/prithvi/ELEVATION_SNOTEL_OUTSIDE_ASO'

# # Column names in your CSV
# COL_STATION_ID = 'Station_ID'
# COL_LAT = 'Latitude'
# COL_LON = 'Longitude'
# COL_DATE = 'Date'              # The column containing May-22, Jun-18, etc.
# COL_SWE = 'SWE_in'             # The column containing ground-truth SWE
# COL_FLIGHT_OBS = 'flight_date_observation'

# CHIP_SIZE = 224
# PIXEL_SIZE_METERS = 30.0

# # =============================================================================
# # 2. HELPER FUNCTIONS
# # =============================================================================

# def generate_chip_grid(lat, lon, chip_size, pixel_size):
#     """
#     Generate a 224x224 grid of lat/lons centered on a specific point.
#     Uses EPSG:5070 (CONUS Albers Equal Area) to ensure accurate 30m spacing.
#     """
#     to_meters = Transformer.from_crs("EPSG:4326", "EPSG:5070", always_xy=True)
#     to_degrees = Transformer.from_crs("EPSG:5070", "EPSG:4326", always_xy=True)
    
#     # Project center to meters
#     cx, cy = to_meters.transform(lon, lat)
    
#     # Create 1D arrays of coordinates (center pixel is at index 112)
#     half = chip_size // 2
#     x_coords = cx + (np.arange(chip_size) - half + 0.5) * pixel_size
#     y_coords = cy + (half - np.arange(chip_size) - 0.5) * pixel_size # y decreases downward
    
#     # Create 2D meshgrids
#     xv, yv = np.meshgrid(x_coords, y_coords)
    
#     # Project back to degrees
#     grid_lon, grid_lat = to_degrees.transform(xv, yv)
    
#     return grid_lat.astype(np.float32), grid_lon.astype(np.float32), (cx, cy)

# def extract_elevation(dem_dir, station_id, lat_grid, lon_grid, chip_size):
#     """
#     Directly opens the specific DEM file for this station and samples elevation.
#     """
#     dem_path = os.path.join(dem_dir, f"SNOTEL_{station_id}_dem_30m.tif")
#     elevation = np.full((chip_size, chip_size), np.nan, dtype=np.float32)
    
#     if not os.path.exists(dem_path):
#         # Fallback just in case the file didn't download
#         return elevation, False

#     try:
#         with rasterio.open(dem_path) as src:
#             # Transform grid to DEM's CRS and sample
#             if src.crs != CRS.from_epsg(4326):
#                 trans = Transformer.from_crs("EPSG:4326", src.crs, always_xy=True)
#                 xs, ys = trans.transform(lon_grid.ravel(), lat_grid.ravel())
#             else:
#                 xs, ys = lon_grid.ravel(), lat_grid.ravel()
                
#             xs, ys = np.array(xs), np.array(ys)
            
#             # Sample data
#             inv = ~src.transform
#             cols, rows = inv * (xs, ys)
#             rows = np.clip(rows.astype(int), 0, src.height - 1)
#             cols = np.clip(cols.astype(int), 0, src.width - 1)
            
#             dem_data = src.read(1)
#             nodata = src.nodata if src.nodata is not None else -9999
            
#             sampled = dem_data[rows, cols].reshape(chip_size, chip_size).astype(np.float32)
#             sampled[sampled == nodata] = np.nan
            
#             # If we got valid data, fill our array and return
#             valid_mask = ~np.isnan(sampled)
#             if np.any(valid_mask):
#                 elevation[valid_mask] = sampled[valid_mask]
#                 return elevation, True
#     except Exception:
#         pass
            
#     return elevation, False

# # =============================================================================
# # 3. MAIN SCRIPT
# # =============================================================================

# def main():
#     os.makedirs(ZARR_OUTPUT_DIR, exist_ok=True)
    
#     print(f"Loading SNOTEL dataset from {INPUT_CSV}...")
#     df = pd.read_csv(INPUT_CSV)
    
#     # Filter for stations WITHOUT an ASO flight overlap
#     mask_no_flight = df[COL_FLIGHT_OBS].astype(str).str.upper() == 'FALSE'
#     df_target = df[mask_no_flight].copy()
    
#     if df_target.empty:
#         print("No stations found where flight_date_observation is False.")
#         return
        
#     # Standardize the dates
#     df_target['Date_Parsed'] = pd.to_datetime(df_target[COL_DATE])
#     df_target['Date_Str'] = df_target['Date_Parsed'].dt.strftime('%Y-%m-%d')
#     df_target['Year'] = df_target['Date_Parsed'].dt.year
#     df_target['DOY'] = df_target['Date_Parsed'].dt.dayofyear
    
#     stations = df_target[COL_STATION_ID].unique()
#     print(f"Found {len(df_target)} records across {len(stations)} unique stations to generate.")

#     pbar = tqdm(stations, desc="Generating SNOTEL Base Chips")
    
#     for station in pbar:
#         # Create output Zarr architecture
#         ws_name = f"SNOTEL_{station}"
#         output_zarr = os.path.join(ZARR_OUTPUT_DIR, f"{ws_name}_watershed.zarr")
        
#         # --- NEW: Check if already completed to skip/resume ---
#         if os.path.exists(output_zarr):
#             try:
#                 existing = zarr.open(output_zarr, mode='r')
#                 if existing.attrs.get('swe_processed', False):
#                     continue  # Safely skip this station, it's done!
#             except Exception:
#                 pass # If it fails to open, it's incomplete. Let it overwrite.
#         # ------------------------------------------------------
        
#         station_df = df_target[df_target[COL_STATION_ID] == station].sort_values('Date_Parsed')
        
#         # Grab static station coordinates
#         lat = station_df[COL_LAT].iloc[0]
#         lon = station_df[COL_LON].iloc[0]
        
#         store = zarr.DirectoryStore(output_zarr)
#         root = zarr.group(store=store, overwrite=True)
        
#         # 1. Generate Lat/Lon Grid & Sample Elevation
#         lat_grid, lon_grid, center_m = generate_chip_grid(lat, lon, CHIP_SIZE, PIXEL_SIZE_METERS)
#         # PASSING THE STATION ID DIRECTLY NOW!
#         elevation_grid, has_elevation = extract_elevation(ELEVATION_DIR, station, lat_grid, lon_grid, CHIP_SIZE)
        
#         # 2. Setup Timesteps
#         n_timesteps = len(station_df)
#         dates_list = station_df['Date_Str'].tolist()
#         years = station_df['Year'].values.astype(np.int16)
#         doys = station_df['DOY'].values.astype(np.int16)
        
#         # 3. Create Root Attributes
#         root.attrs['watershed'] = ws_name
#         root.attrs['n_chips'] = 1
#         root.attrs['n_timesteps'] = n_timesteps
#         root.attrs['chip_size'] = CHIP_SIZE
#         root.attrs['stride'] = CHIP_SIZE
#         root.attrs['dates'] = dates_list
#         root.attrs['swe_processed'] = True
#         root.attrs['has_elevation'] = has_elevation
        
#         # 4. Create the single Chip Group
#         cg = root.create_group('chip_0')
        
#         # Static Arrays
#         cg.array('lat', lat_grid, chunks=(CHIP_SIZE, CHIP_SIZE), dtype='float32')
#         cg.array('lon', lon_grid, chunks=(CHIP_SIZE, CHIP_SIZE), dtype='float32')
#         if has_elevation:
#             e = cg.array('elevation', elevation_grid, chunks=(CHIP_SIZE, CHIP_SIZE), dtype='float32')
#             e.attrs['units'] = 'meters'
            
#         cg.array('year', years, chunks=(n_timesteps,), dtype='int16')
#         cg.array('doy', doys, chunks=(n_timesteps,), dtype='int16')
        
#         # 5. Populate SWE and MASK over time
#         swe_arr = cg.create_dataset('swe', shape=(n_timesteps, CHIP_SIZE, CHIP_SIZE), 
#                                     chunks=(1, CHIP_SIZE, CHIP_SIZE), dtype='float32', fill_value=np.nan)
#         mask_arr = cg.create_dataset('mask', shape=(n_timesteps, CHIP_SIZE, CHIP_SIZE), 
#                                      chunks=(1, CHIP_SIZE, CHIP_SIZE), dtype='bool')
        
#         # Write SNOTEL data to the center pixel (112, 112)
#         center_idx = CHIP_SIZE // 2
#         for t_idx, (_, row) in enumerate(station_df.iterrows()):
#             swe_val = float(row[COL_SWE])
            
#             # Fill temporal chip with NaNs/False
#             t_swe = np.full((CHIP_SIZE, CHIP_SIZE), np.nan, dtype=np.float32)
#             t_mask = np.zeros((CHIP_SIZE, CHIP_SIZE), dtype=bool)
            
#             # Inject ground truth into the center pixel
#             # NOTE: If you need SWE in meters instead of inches, change to: swe_val * 0.0254
#             t_swe[center_idx, center_idx] = swe_val 
#             t_mask[center_idx, center_idx] = True
            
#             swe_arr[t_idx] = t_swe
#             mask_arr[t_idx] = t_mask

#         # 6. Final Chip Attributes
#         cg.attrs['chip_id'] = 0
#         cg.attrs['bounds'] = [float(lon_grid.min()), float(lat_grid.min()), 
#                               float(lon_grid.max()), float(lat_grid.max())]
#         cg.attrs['row'] = 0
#         cg.attrs['col'] = 0
#         # Valid ratio is extremely small because it's only 1 pixel out of 50,176
#         cg.attrs['valid_ratio'] = 1.0 / (CHIP_SIZE * CHIP_SIZE) 

#     print(f"\n✅ Successfully generated {len(stations)} base Zarr chips.")
#     print(f"Destination: {ZARR_OUTPUT_DIR}")
#     print("You can now pass this directory directly to Mahya's Stage 2 pipeline!")

# if __name__ == "__main__":
#     main()

'''
try 3

this should now default to our elevation; wy dates oct 1 to may 31 and be for years 1996 to 2026 (30 years )


'''

import os

# =============================================================================
# --- FIX PROJ ENVIRONMENT CONFLICT ---
# Must be done BEFORE importing rasterio or pyproj!
# =============================================================================
os.environ.pop('PROJ_LIB', None)
os.environ.pop('PROJ_DATA', None)


import os
import zarr
import numpy as np
import pandas as pd
import rasterio
from pyproj import Transformer
from rasterio.crs import CRS
from tqdm import tqdm

# =============================================================================
# 1. CONFIGURATION & PATHS
# =============================================================================
INPUT_CSV = os.path.expanduser('/discover/nobackup/cmbreen/snotel_survey_data_ca_co_wChipID.csv')
ZARR_OUTPUT_DIR = '/discover/nobackup/cmbreen/prithvi/SNOTEL_CHIPS_WITHOUT_ASO_OVERLAP'

# Pointing to your newly downloaded DEMs
ELEVATION_DIR = '/discover/nobackup/cmbreen/prithvi/ELEVATION_SNOTEL_ALL'

# --- TEMPORAL FILTERING CONFIGURATION ---
FILTER_START_YEAR = 1996
FILTER_END_YEAR = 2026
# Months to keep: Oct (10), Nov (11), Dec (12), Jan (1), Feb (2), Mar (3), Apr (4), May (5)
##FILTER_MONTHS = [10, 11, 12, 1, 2, 3, 4, 5] 
FILTER_MONTHS = [11, 1, 3, 5] 

# --- DATA CONFIGURATION ---
COL_STATION_ID = 'Station_ID'
COL_LAT = 'Latitude'
COL_LON = 'Longitude'
COL_DATE = 'Date'              
COL_SWE = 'SWE_in'             
COL_FLIGHT_OBS = 'flight_date_observation'
COL_BASIN = 'basin'

### snotel is in inches ##
CONVERT_SWE_TO_METERS = True   # Set to False if you want to keep SWE in inches

CHIP_SIZE = 224
PIXEL_SIZE_METERS = 30.0

# =============================================================================
# --- SCENARIO SAMPLING CONFIGURATION ---
# =============================================================================
ENABLE_SCENARIO_SAMPLING = True

# Scenario 1: Inside ASO basin WITH matching flight dates
SCENARIO_1_COUNT = 10
# Scenario 2: Inside ASO basin WITHOUT matching flight dates
SCENARIO_2_COUNT = 0
# Scenario 3: Outside ASO basin (all novel locations)
SCENARIO_3_COUNT = 10

# =============================================================================
# 2. HELPER FUNCTIONS
# =============================================================================

def generate_chip_grid(lat, lon, chip_size, pixel_size):
    """
    Generate a 224x224 grid of lat/lons centered on a specific point.
    Uses EPSG:5070 (CONUS Albers Equal Area) to ensure accurate 30m spacing.
    """
    to_meters = Transformer.from_crs("EPSG:4326", "EPSG:5070", always_xy=True)
    to_degrees = Transformer.from_crs("EPSG:5070", "EPSG:4326", always_xy=True)
    
    # Project center to meters
    cx, cy = to_meters.transform(lon, lat)
    
    # Create 1D arrays of coordinates (center pixel is at index 112)
    half = chip_size // 2
    x_coords = cx + (np.arange(chip_size) - half + 0.5) * pixel_size
    y_coords = cy + (half - np.arange(chip_size) - 0.5) * pixel_size # y decreases downward
    
    # Create 2D meshgrids
    xv, yv = np.meshgrid(x_coords, y_coords)
    
    # Project back to degrees
    grid_lon, grid_lat = to_degrees.transform(xv, yv)
    
    return grid_lat.astype(np.float32), grid_lon.astype(np.float32), (cx, cy)

def extract_elevation(dem_dir, station_id, lat_grid, lon_grid, chip_size):
    """
    Directly opens the specific DEM file for this station and samples elevation.
    """
    # import IPython
    # IPython.embed()
    dem_path = os.path.join(dem_dir, f"SNOTEL_{station_id}_dem_30m.tif")
    elevation = np.full((chip_size, chip_size), np.nan, dtype=np.float32)
    
    if not os.path.exists(dem_path):
        print(f"  -> Warning: Missing DEM for station {station_id} at {dem_path}")
        return elevation, False

    # try:
    with rasterio.open(dem_path) as src:
        # Transform grid to DEM's CRS and sample
        if src.crs != CRS.from_epsg(4326):
            trans = Transformer.from_crs("EPSG:4326", src.crs, always_xy=True)
            xs, ys = trans.transform(lon_grid.ravel(), lat_grid.ravel())
        else:
            xs, ys = lon_grid.ravel(), lat_grid.ravel()
            
        xs, ys = np.array(xs), np.array(ys)
        
        # Sample data
        inv = ~src.transform
        cols, rows = inv * (xs, ys)
        rows = np.clip(rows.astype(int), 0, src.height - 1)
        cols = np.clip(cols.astype(int), 0, src.width - 1)
        
        dem_data = src.read(1)
        nodata = src.nodata if src.nodata is not None else -9999
        
        sampled = dem_data[rows, cols].reshape(chip_size, chip_size).astype(np.float32)
        sampled[sampled == nodata] = np.nan
        
        # If we got valid data, fill our array and return
        valid_mask = ~np.isnan(sampled)
        if np.any(valid_mask):
            elevation[valid_mask] = sampled[valid_mask]
            
    return elevation, True
    # except Exception as e:
    #     print(f"  -> Error reading DEM for station {station_id}: {e}")
            
    #return elevation, False

# =============================================================================
# 3. MAIN SCRIPT
# =============================================================================

def main():
    os.makedirs(ZARR_OUTPUT_DIR, exist_ok=True)
    
    print(f"Loading SNOTEL dataset from {INPUT_CSV}...")
    df = pd.read_csv(INPUT_CSV)

    #########################

    if ENABLE_SCENARIO_SAMPLING:
        print("Grouping stations by Scenario to apply sample cap...")
        
        # Determine each station's category based on its full history
        station_stats = df.groupby(COL_STATION_ID).agg(
            is_inside_basin=(COL_BASIN, lambda x: any(str(v).upper() == 'TRUE' for v in x)),
            has_flight=(COL_FLIGHT_OBS, lambda x: any(str(v).upper() == 'TRUE' for v in x))
        ).reset_index()

        # Isolate candidates for each scenario
        s1_cands = station_stats[(station_stats['is_inside_basin']) & (station_stats['has_flight'])][COL_STATION_ID].values
        s2_cands = station_stats[(station_stats['is_inside_basin']) & (~station_stats['has_flight'])][COL_STATION_ID].values
        s3_cands = station_stats[~station_stats['is_inside_basin']][COL_STATION_ID].values

        np.random.seed(42) # Ensure we get the same 20 stations every run!
        
        selected_s1 = np.random.choice(s1_cands, min(SCENARIO_1_COUNT, len(s1_cands)), replace=False)
        selected_s2 = np.random.choice(s2_cands, min(SCENARIO_2_COUNT, len(s2_cands)), replace=False)
        selected_s3 = np.random.choice(s3_cands, min(SCENARIO_3_COUNT, len(s3_cands)), replace=False)
        
        target_stations = np.concatenate([selected_s1, selected_s2, selected_s3])
        df_target = df[df[COL_STATION_ID].isin(target_stations)].copy()
        
        print(f"  -> Scenario 1 (Inside + Flight): Selected {len(selected_s1)} / {len(s1_cands)} candidates")
        print(f"  -> Scenario 2 (Inside + No Flight): Selected {len(selected_s2)} / {len(s2_cands)} candidates")
        print(f"  -> Scenario 3 (Outside ASO): Selected {len(selected_s3)} / {len(s3_cands)} candidates")
    else:
        # Fallback to older behavior if sampling is turned off
        mask_no_flight = df[COL_FLIGHT_OBS].astype(str).str.upper() == 'FALSE'
        df_target = df[mask_no_flight].copy()
    
    if df_target.empty:
        print("No stations found matching criteria.")
        return

    #########################


    # # 1. Filter for stations WITHOUT an ASO flight overlap
    # mask_no_flight = df[COL_FLIGHT_OBS].astype(str).str.upper() == 'FALSE'
    # df_target = df[mask_no_flight].copy()
    
    # if df_target.empty:
    #     print("No stations found where flight_date_observation is False.")
    #     return
        
    # 2. Parse Dates
    df_target['Date_Parsed'] = pd.to_datetime(df_target[COL_DATE])
    
    # 3. Apply Temporal Filters (Years and Months)
    print(f"Filtering dates: {FILTER_START_YEAR}-{FILTER_END_YEAR}, Months: {FILTER_MONTHS}...")
    mask_year = (df_target['Date_Parsed'].dt.year >= FILTER_START_YEAR) & \
                (df_target['Date_Parsed'].dt.year <= FILTER_END_YEAR)
    mask_month = df_target['Date_Parsed'].dt.month.isin(FILTER_MONTHS)
    
    df_target = df_target[mask_year & mask_month].copy()
    
    if df_target.empty:
        print("No records left after applying temporal filters.")
        return

    # Standardize the date strings for Zarr
    df_target['Date_Str'] = df_target['Date_Parsed'].dt.strftime('%Y-%m-%d')
    df_target['Year'] = df_target['Date_Parsed'].dt.year
    df_target['DOY'] = df_target['Date_Parsed'].dt.dayofyear
    
    stations = df_target[COL_STATION_ID].unique()
    print(f"Found {len(df_target)} records across {len(stations)} unique stations to generate.")

    pbar = tqdm(stations, desc="Generating SNOTEL Base Chips")
    
    for station in pbar:
        # Create output Zarr architecture
        ws_name = f"SNOTEL_{station}"
        output_zarr = os.path.join(ZARR_OUTPUT_DIR, f"{ws_name}_watershed.zarr")
        
        # Check if already completed to skip/resume
        if os.path.exists(output_zarr):
            try:
                existing = zarr.open(output_zarr, mode='r')
                if existing.attrs.get('swe_processed', False):
                    continue  # Safely skip this station, it's done!
            except Exception:
                pass # If it fails to open, it's incomplete. Let it overwrite.
        
        station_df = df_target[df_target[COL_STATION_ID] == station].sort_values('Date_Parsed')
        
        # Grab static station coordinates
        lat = station_df[COL_LAT].iloc[0]
        lon = station_df[COL_LON].iloc[0]
        
        store = zarr.DirectoryStore(output_zarr)
        root = zarr.group(store=store, overwrite=True)
        
        # 1. Generate Lat/Lon Grid & Sample Elevation
        lat_grid, lon_grid, center_m = generate_chip_grid(lat, lon, CHIP_SIZE, PIXEL_SIZE_METERS)
        elevation_grid, has_elevation = extract_elevation(ELEVATION_DIR, station, lat_grid, lon_grid, CHIP_SIZE)
        
        # 2. Setup Timesteps
        n_timesteps = len(station_df)
        dates_list = station_df['Date_Str'].tolist()
        years = station_df['Year'].values.astype(np.int16)
        doys = station_df['DOY'].values.astype(np.int16)
        
        # 3. Create Root Attributes
        root.attrs['watershed'] = ws_name
        root.attrs['n_chips'] = 1
        root.attrs['n_timesteps'] = n_timesteps
        root.attrs['chip_size'] = CHIP_SIZE
        root.attrs['stride'] = CHIP_SIZE
        root.attrs['dates'] = dates_list
        root.attrs['swe_processed'] = True
        root.attrs['has_elevation'] = has_elevation
        
        # 4. Create the single Chip Group
        cg = root.create_group('chip_0')
        
        # Static Arrays
        cg.array('lat', lat_grid, chunks=(CHIP_SIZE, CHIP_SIZE), dtype='float32')
        cg.array('lon', lon_grid, chunks=(CHIP_SIZE, CHIP_SIZE), dtype='float32')
        if has_elevation:
            e = cg.array('elevation', elevation_grid, chunks=(CHIP_SIZE, CHIP_SIZE), dtype='float32')
            e.attrs['units'] = 'meters'
            
        cg.array('year', years, chunks=(n_timesteps,), dtype='int16')
        cg.array('doy', doys, chunks=(n_timesteps,), dtype='int16')
        
        # 5. Populate SWE and MASK over time
        swe_arr = cg.create_dataset('swe', shape=(n_timesteps, CHIP_SIZE, CHIP_SIZE), 
                                    chunks=(1, CHIP_SIZE, CHIP_SIZE), dtype='float32', fill_value=np.nan)
        mask_arr = cg.create_dataset('mask', shape=(n_timesteps, CHIP_SIZE, CHIP_SIZE), 
                                     chunks=(1, CHIP_SIZE, CHIP_SIZE), dtype='bool')
        
        # Write SNOTEL data to the center pixel (112, 112)
        center_idx = CHIP_SIZE // 2
        for t_idx, (_, row) in enumerate(station_df.iterrows()):
            swe_val = float(row[COL_SWE])
            
            if CONVERT_SWE_TO_METERS:
                swe_val = swe_val * 0.0254
            
            # Fill temporal chip with NaNs/False
            t_swe = np.full((CHIP_SIZE, CHIP_SIZE), np.nan, dtype=np.float32)
            t_mask = np.zeros((CHIP_SIZE, CHIP_SIZE), dtype=bool)
            
            # Inject ground truth into the center pixel
            t_swe[center_idx, center_idx] = swe_val 
            t_mask[center_idx, center_idx] = True
            
            swe_arr[t_idx] = t_swe
            mask_arr[t_idx] = t_mask

        # 6. Final Chip Attributes
        cg.attrs['chip_id'] = 0
        cg.attrs['bounds'] = [float(lon_grid.min()), float(lat_grid.min()), 
                              float(lon_grid.max()), float(lat_grid.max())]
        cg.attrs['row'] = 0
        cg.attrs['col'] = 0
        # Valid ratio is extremely small because it's only 1 pixel out of 50,176
        cg.attrs['valid_ratio'] = 1.0 / (CHIP_SIZE * CHIP_SIZE) 

    print(f"\n✅ Successfully generated {len(stations)} base Zarr chips.")
    print(f"Destination: {ZARR_OUTPUT_DIR}")
    print("You can now pass this directory directly to Mahya's Stage 2 pipeline!")

if __name__ == "__main__":
    main()