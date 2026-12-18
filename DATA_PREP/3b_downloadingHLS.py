# import os
# import glob
# import zarr
# import earthaccess
# from datetime import datetime
# import shutil

# # =======================================================
# # 1. CONFIGURATION
# # =======================================================
# zarr_dir = "/discover/nobackup/cmbreen/prithvi/SNOTEL_CHIPS_FOR_PREDICTION_ANALYSIS"
# out_hls_dir = "/discover/nobackup/cmbreen/prithvi/HLS_SNOTEL"

# # Create output directory
# os.makedirs(out_hls_dir, exist_ok=True)

# # The exact bands your pipeline requires (saves TONS of disk space!)
# required_bands = ['.B02.tif', '.B03.tif', '.B04.tif', '.B05.tif', '.B06.tif', '.B11.tif', '.Fmask.tif']

# # =======================================================
# # 2. LOGIN TO NASA EARTHDATA
# # =======================================================
# print("Logging into NASA Earthdata...")
# # This will prompt for username/password if no valid token exists
# earthaccess.login(persist=True)
# session = earthaccess.get_requests_https_session() 

# # =======================================================
# # 3. SCAN ZARR CHIPS AND DOWNLOAD
# # =======================================================
# zarr_files = glob.glob(os.path.join(zarr_dir, "*_watershed.zarr"))

# for zf in zarr_files:
#     site_name = os.path.basename(zf).replace('_watershed.zarr', '')
#     print(f"\n[{site_name}] Analyzing bounding box and dates...")
    
#     try:
#         z = zarr.open(zf, mode='r')
        
#         # Get bounding box across all chips for this site
#         min_lat, min_lon = 90.0, 180.0
#         max_lat, max_lon = -90.0, -180.0
        
#         n_chips = z.attrs['n_chips']
#         for i in range(n_chips):
#             lat = z[f'chip_{i}']['lat'][:]
#             lon = z[f'chip_{i}']['lon'][:]
#             min_lat = min(min_lat, lat.min())
#             max_lat = max(max_lat, lat.max())
#             min_lon = min(min_lon, lon.min())
#             max_lon = max(max_lon, lon.max())
            
#         bbox = (min_lon, min_lat, max_lon, max_lat)
        
#         # Get all unique years from the dates
#         dates = z.attrs['dates']
#         years = set(datetime.strptime(d, '%Y-%m-%d').year for d in dates)
        
#         # For each year, we need data from roughly Jan 1 to Aug 31 
#         # to cover day0-day4 and the full melt season (Stage 2 and 3)
#         for year in years:
#             start_date = f"{year}-01-01"
#             end_date = f"{year}-08-31"
            
#             print(f"  Searching HLS v2.0 for {year} melt season...")
            
#             # Search both Sentinel-2 (HLSS30) and Landsat (HLSL30) Harmonized products
#             results = earthaccess.search_data(
#                 short_name=['HLSS30', 'HLSL30'],
#                 bounding_box=bbox,
#                 temporal=(start_date, end_date)
#             )
            
#             print(f"  Found {len(results)} granules. Downloading required bands...")
            
#             # Download only the specific .tif files needed to save storage
#             for granule in results:
#                 links = granule.data_links()
#                 for link in links:
#                     # Check if the link ends with one of our required bands
#                     if any(link.endswith(b) for b in required_bands):
#                         filename = link.split('/')[-1]
#                         local_path = os.path.join(out_hls_dir, filename)
                        
#                         # Skip if already downloaded
#                         if not os.path.exists(local_path):
#                             with session.get(link, stream=True) as r:
#                                 r.raise_for_status()
#                                 with open(local_path, 'wb') as f:
#                                     shutil.copyfileobj(r.raw, f)
                                    
#     except Exception as e:
#         print(f"Error processing {site_name}: {e}")

# print("\nDownload complete! Point your hls_dir to:", out_hls_dir)


'''

new to take in Mahya's chip footprint structure 

'''

import os
import pandas as pd
import earthaccess
from datetime import datetime
import shutil

# =======================================================
# 1. CONFIGURATION
# =======================================================
csv_path = "snotel_locations.csv"  # <-- CHANGE THIS to your CSV filename
out_hls_dir = "/discover/nobackup/cmbreen/prithvi/HLS" # Folder Mahya will use

# Set the date range: 2017-01-01 to today
start_date = "2017-01-01"
end_date = datetime.now().strftime("%Y-%m-%d")

# Buffer size to create a bounding box around a single point
# 0.05 degrees is roughly 5.5 km.
BUFFER = 0.05 

os.makedirs(out_hls_dir, exist_ok=True)

# =======================================================
# 2. LOGIN TO NASA EARTHDATA
# =======================================================
print("Logging into NASA Earthdata...")
earthaccess.login(persist=True)
session = earthaccess.get_requests_https_session() 

# =======================================================
# 3. READ CSV AND DOWNLOAD
# =======================================================
print(f"Reading locations from {csv_path}...")
df = pd.read_csv(csv_path)

# Make sure column names are lowercase for easy matching
df.columns = [col.lower().strip() for col in df.columns]

# Check that we have latitude and longitude columns
if 'lat' not in df.columns or 'lon' not in df.columns:
    if 'latitude' in df.columns and 'longitude' in df.columns:
        df = df.rename(columns={'latitude': 'lat', 'longitude': 'lon'})
    else:
        raise ValueError("CSV must contain 'lat' and 'lon' (or 'latitude' and 'longitude') columns.")

print(f"Found {len(df)} locations. Searching timeframe {start_date} to {end_date}...")

for idx, row in df.iterrows():
    site_name = row.get('site_name', row.get('id', f"Site_{idx}"))
    lat, lon = row['lat'], row['lon']
    
    print(f"\n[{site_name}] (Lat: {lat:.4f}, Lon: {lon:.4f})")
    
    # Create a bounding box around the point: (min_lon, min_lat, max_lon, max_lat)
    bbox = (lon - BUFFER, lat - BUFFER, lon + BUFFER, lat + BUFFER)
    
    try:
        # Search both Sentinel-2 (HLSS30) and Landsat (HLSL30) Harmonized products
        results = earthaccess.search_data(
            short_name=['HLSS30', 'HLSL30'],
            bounding_box=bbox,
            temporal=(start_date, end_date)
        )
        
        print(f"  Found {len(results)} granules. Downloading ALL files...")
        
        download_count = 0
        skip_count = 0
        
        # Loop through every granule and download EVERY file associated with it
        for granule in results:
            links = granule.data_links()
            for link in links:
                filename = link.split('/')[-1]
                local_path = os.path.join(out_hls_dir, filename)
                
                # Skip if already downloaded (allows you to restart if it fails)
                if not os.path.exists(local_path):
                    with session.get(link, stream=True) as r:
                        r.raise_for_status()
                        with open(local_path, 'wb') as f:
                            shutil.copyfileobj(r.raw, f)
                    download_count += 1
                else:
                    skip_count += 1
                        
        print(f"  -> Downloaded {download_count} new files (Skipped {skip_count} already existing).")
                                
    except Exception as e:
        print(f"Error processing {site_name}: {e}")

print("\nDownload complete! The 'HLS' folder is fully populated with all bands.")