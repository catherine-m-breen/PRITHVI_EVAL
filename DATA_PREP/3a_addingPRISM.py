'''
Mahya has PRISM from 2013-2025

We will need to add the 1996 but can start with this for now 

'''


#!/usr/bin/env python3
import os
import glob
import re
import numpy as np
import rasterio
from rasterio.warp import reproject, Resampling
from scipy.ndimage import map_coordinates
from tqdm import tqdm
import datetime

# --- Paths ---
PRISM_RAW_DIR = "/gpfsm/dnb07/projects/p228/mahya/Data/GNSS-VOD/PRISM"
ELEVATION_DIR = "/discover/nobackup/cmbreen/prithvi/ELEVATION_SNOTEL_ALL"
OUTPUT_BASE_DIR = "/discover/nobackup/cmbreen/prithvi/PRISM_DOWNSCALED_SNOTEL"

# Define the variable mapping to Mahya's folder structure
VARS = {
    'ppt': 'ppt/precip',
    'tmin': 'tmin/tmin',
    'tmax': 'tmax/tmax',
    'tmean': 'tmean/tmean'
}

def get_prism_files(var_key, raw_dir):
    """Finds all available raw PRISM files for a given variable."""
    search_path = os.path.join(raw_dir, VARS[var_key], f"prism_{var_key}_us_30s_*.tif")
    files = glob.glob(search_path)
    # Extract date and map: 'YYYYMMDD' -> filepath
    file_dict = {}
    for f in files:
        match = re.search(r'_(\d{8})\.tif', f)
        if match:
            file_dict[match.group(1)] = f
    return file_dict

def bilinear_resample(src, dest_transform, dest_shape, dest_crs):
    """Resamples a rasterio dataset to a new shape and transform."""
    dest_data = np.full(dest_shape, np.nan, dtype=np.float32)
    reproject(
        source=rasterio.band(src, 1),
        destination=dest_data,
        src_transform=src.transform,
        src_crs=src.crs,
        dst_transform=dest_transform,
        dst_crs=dest_crs,
        resampling=Resampling.bilinear
    )
    return dest_data

def process_watershed(dem_path, watershed_name, output_dir):
    """Downscales PRISM data to match a specific DEM."""
    os.makedirs(output_dir, exist_ok=True)
    
    with rasterio.open(dem_path) as dem_src:
        dem_data = dem_src.read(1)
        dem_meta = dem_src.profile
        dest_shape = dem_data.shape
        dest_transform = dem_src.transform
        dest_crs = dem_src.crs

    # Find all available dates across all 4 variables
    files_by_var = {v: get_prism_files(v, PRISM_RAW_DIR) for v in VARS}
    
    # Get intersection of dates where all 4 variables exist
    common_dates = set.intersection(*(set(d.keys()) for d in files_by_var.values()))
    common_dates = sorted(list(common_dates))
    
    print(f"[{watershed_name}] Found {len(common_dates)} valid dates to downscale.")

    # Process each date
    for date_str in tqdm(common_dates, desc=f"Downscaling {watershed_name}"):
        
        # Check if all 4 files are already processed to allow safe resume
        all_exist = True
        for var in VARS:
            out_path = os.path.join(output_dir, f"{var}_{date_str}_30m_downscaled.tif")
            if not os.path.exists(out_path):
                all_exist = False
                break
        if all_exist:
            continue
            
        # Process and write each variable
        for var in VARS:
            in_file = files_by_var[var][date_str]
            out_path = os.path.join(output_dir, f"{var}_{date_str}_30m_downscaled.tif")
            
            try:
                with rasterio.open(in_file) as src:
                    # Bilinear downscaling directly to 30m grid
                    # (Note: In a full pipeline, temperature often uses a dynamic lapse rate against the 30m DEM.
                    # This uses strict bilinear interpolation which is standard baseline downscaling).
                    downscaled = bilinear_resample(src, dest_transform, dest_shape, dest_crs)
                    
                    # Write output
                    out_meta = dem_meta.copy()
                    out_meta.update({
                        'dtype': 'float32',
                        'nodata': np.nan,
                        'count': 1
                    })
                    
                    with rasterio.open(out_path, 'w', **out_meta) as dst:
                        dst.write(downscaled, 1)
            except Exception as e:
                print(f"Error processing {in_file}: {e}")

def main():
    # Find all DEMs in the elevation directory
    dem_files = glob.glob(os.path.join(ELEVATION_DIR, "*_dem_30m.tif"))
    
    print(f"Found {len(dem_files)} SNOTEL DEMs to process.")
    
    for dem_path in dem_files:
        # Extract watershed name (e.g., "SNOTEL_1052" from "SNOTEL_1052_dem_30m.tif")
        basename = os.path.basename(dem_path)
        watershed_name = basename.replace("_dem_30m.tif", "")
        
        ws_out_dir = os.path.join(OUTPUT_BASE_DIR, watershed_name)
        process_watershed(dem_path, watershed_name, ws_out_dir)

if __name__ == "__main__":
    main()