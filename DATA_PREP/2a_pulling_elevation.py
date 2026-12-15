#!/usr/bin/env python3
"""
download_snotel_dems.py

Reads the SNOTEL CSV, identifies stations without an ASO flight overlap, 
and downloads a local 30m DEM GeoTIFF for each station directly from the 
USGS 3DEP cloud database. 

These TIFFs can then be fed into Stage 1 and Mahya's add_terrain_to_chips.py.
"""

# import os
# import pandas as pd
# import rasterio
# from rasterio.windows import from_bounds
# from tqdm import tqdm

# # ==========================================
# # 1. Configuration & Paths
# # ==========================================
# INPUT_CSV = os.path.expanduser('~/SNOTEL_analysis/snotel_survey_data_ca_co_wChipID.csv')
# OUTPUT_DIR = '/discover/nobackup/cmbreen/prithvi/ELEVATION_SNOTEL_OUTSIDE_ASO'

# # USGS 3DEP Seamless DEM hosted publicly on AWS
# USGS_DEM_URL = "/vsicurl/https://prd-tnm.s3.amazonaws.com/StagedProducts/Elevation/1/TIFF/USGS_Seamless_DEM_1.vrt"

# # Buffer size in degrees (~0.05 degrees is ~5.5km, making an 11x11km box)
# # This is plenty of space for a 224x224 30m chip (6.7km) plus margins for slope/aspect calc
# BUFFER_DEG = 0.05 

# def main():
#     # 1. Create the target directory
#     os.makedirs(OUTPUT_DIR, exist_ok=True)
#     print(f"Ensured output directory exists:\n{OUTPUT_DIR}\n")

#     # 2. Load the SNOTEL data
#     print(f"Loading SNOTEL dataset from {INPUT_CSV}...")
#     df = pd.read_csv(INPUT_CSV)
    
#     # Filter for non-flight stations
#     mask_no_flight = df['flight_date_observation'].astype(str).str.upper() == 'FALSE'
#     df_target = df[mask_no_flight].copy()
    
#     if df_target.empty:
#         print("No stations found where flight_date_observation is False.")
#         return
        
#     # Get unique stations and their static coordinates
#     unique_stations = df_target.drop_duplicates(subset=['Station_ID'])
#     print(f"Found {len(unique_stations)} unique stations to download DEMs for.")

#     # 3. Connect to the Cloud DEM and Download
#     print("Connecting to USGS 3DEP Cloud Database...")
    
#     # We open the cloud raster once to keep the connection alive
#     try:
#         with rasterio.open(USGS_DEM_URL) as src:
            
#             pbar = tqdm(unique_stations.iterrows(), total=len(unique_stations), desc="Downloading DEMs")
            
#             for _, row in pbar:
#                 station_id = row['Station_ID']
#                 lat = row['Latitude']
#                 lon = row['Longitude']
                
#                 # Format exactly how Mahya's script expects: {watershed}_dem_30m.tif
#                 # We prefix with SNOTEL_ to match the Zarr watershed names in Stage 1
#                 out_filename = f"SNOTEL_{station_id}_dem_30m.tif"
#                 out_filepath = os.path.join(OUTPUT_DIR, out_filename)
                
#                 # Skip if we already downloaded it (built-in resume feature)
#                 if os.path.exists(out_filepath):
#                     continue
                
#                 # Define the bounding box
#                 min_lon = lon - BUFFER_DEG
#                 max_lon = lon + BUFFER_DEG
#                 min_lat = lat - BUFFER_DEG
#                 max_lat = lat + BUFFER_DEG
                
#                 # Get the window and transform
#                 window = from_bounds(min_lon, min_lat, max_lon, max_lat, transform=src.transform)
                
#                 # Read the data from AWS
#                 try:
#                     dem_data = src.read(1, window=window)
#                     win_transform = src.window_transform(window)
                    
#                     # Setup metadata for the local GeoTIFF
#                     out_meta = src.meta.copy()
#                     out_meta.update({
#                         "driver": "GTiff",
#                         "height": dem_data.shape[0],
#                         "width": dem_data.shape[1],
#                         "transform": win_transform,
#                         "compress": "deflate" # Compress to save your disk quota!
#                     })
                    
#                     # Write it locally
#                     with rasterio.open(out_filepath, "w", **out_meta) as dest:
#                         dest.write(dem_data, 1)
                        
#                 except Exception as e:
#                     print(f"\nFailed to download {station_id}: {e}")
                    
#     except Exception as e:
#         print(f"Could not connect to USGS Cloud: {e}")
#         return

#     print("\n✅ All DEMs downloaded successfully!")
#     print(f"They are saved in: {OUTPUT_DIR}")
#     print("You can now point ELEVATION_DIR in your Stage 1 script to this folder.")

# if __name__ == "__main__":
#     main()

'''
now will pull for all snotel (could work for any point in situ data)

'''

#!/usr/bin/env python3
"""
download_snotel_dems.py

Reads the SNOTEL CSV and downloads a local 30m DEM GeoTIFF for EVERY 
unique SNOTEL station directly from the USGS 3DEP cloud database. 
"""

import os
import pandas as pd
import rasterio
from rasterio.windows import from_bounds
from tqdm import tqdm

# ==========================================
# 1. Configuration & Paths
# ==========================================
INPUT_CSV = os.path.expanduser('/discover/nobackup/cmbreen/snotel_survey_data_ca_co_wChipID.csv')

# ---> CHANGED: Updated folder name to reflect it contains ALL stations
OUTPUT_DIR = '/discover/nobackup/cmbreen/prithvi/ELEVATION_SNOTEL_ALL'

# USGS 3DEP Seamless DEM hosted publicly on AWS
USGS_DEM_URL = "/vsicurl/https://prd-tnm.s3.amazonaws.com/StagedProducts/Elevation/1/TIFF/USGS_Seamless_DEM_1.vrt"

# Buffer size in degrees (~0.05 degrees is ~5.5km, making an 11x11km box)
# This is plenty of space for a 224x224 30m chip (6.7km) plus margins for slope/aspect calc
BUFFER_DEG = 0.05 

def main():
    # 1. Create the target directory
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    print(f"Ensured output directory exists:\n{OUTPUT_DIR}\n")

    # 2. Load the SNOTEL data
    print(f"Loading SNOTEL dataset from {INPUT_CSV}...")
    df = pd.read_csv(INPUT_CSV)
    
    # ---> CHANGED: Removed the filter so it grabs EVERY station
    unique_stations = df.drop_duplicates(subset=['Station_ID'])
    print(f"Found {len(unique_stations)} unique stations to download DEMs for.")

    # 3. Connect to the Cloud DEM and Download
    print("Connecting to USGS 3DEP Cloud Database...")
    
    # We open the cloud raster once to keep the connection alive
    try:
        with rasterio.open(USGS_DEM_URL) as src:
            
            pbar = tqdm(unique_stations.iterrows(), total=len(unique_stations), desc="Downloading DEMs")
            
            for _, row in pbar:
                station_id = row['Station_ID']
                lat = row['Latitude']
                lon = row['Longitude']
                
                # Format exactly how Mahya's script expects
                out_filename = f"SNOTEL_{station_id}_dem_30m.tif"
                out_filepath = os.path.join(OUTPUT_DIR, out_filename)
                
                # Skip if we already downloaded it (built-in resume feature)
                if os.path.exists(out_filepath):
                    continue
                
                # Define the bounding box
                min_lon = lon - BUFFER_DEG
                max_lon = lon + BUFFER_DEG
                min_lat = lat - BUFFER_DEG
                max_lat = lat + BUFFER_DEG
                
                # Get the window and transform
                window = from_bounds(min_lon, min_lat, max_lon, max_lat, transform=src.transform)
                
                # Read the data from AWS
                try:
                    dem_data = src.read(1, window=window)
                    win_transform = src.window_transform(window)
                    
                    # Setup metadata for the local GeoTIFF
                    out_meta = src.meta.copy()
                    out_meta.update({
                        "driver": "GTiff",
                        "height": dem_data.shape[0],
                        "width": dem_data.shape[1],
                        "transform": win_transform,
                        "compress": "deflate" # Compress to save your disk quota!
                    })
                    
                    # Write it locally
                    with rasterio.open(out_filepath, "w", **out_meta) as dest:
                        dest.write(dem_data, 1)
                        
                except Exception as e:
                    print(f"\nFailed to download {station_id}: {e}")
                    
    except Exception as e:
        print(f"Could not connect to USGS Cloud: {e}")
        return

    print("\n✅ All DEMs downloaded successfully!")
    print(f"They are saved in: {OUTPUT_DIR}")

if __name__ == "__main__":
    main()