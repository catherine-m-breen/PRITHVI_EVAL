# import os
# import geopandas as gpd
# import earthaccess
# import rasterio
# from rasterio.windows import from_bounds
# from rasterio.warp import transform_bounds
# import warnings

# # Suppress annoying coordinate warnings
# warnings.filterwarnings('ignore')

# # =======================================================
# # 1. CONFIGURATION
# # =======================================================
# zip_path = "/gpfsm/dnb07/projects/p228/mahya/Data/snow/snotel/download_lists/snotel_wy2024_chips_shapefile.zip"
# out_hls_dir = "/gpfsm/dnb07/projects/p228/mahya/Data/snow/snotel/HLS"
# os.makedirs(out_hls_dir, exist_ok=True)

# # The exact bands Mahya's pipeline requires
# required_bands = ['.B02.tif', '.B03.tif', '.B04.tif', '.B05.tif', '.B06.tif', '.B11.tif', '.Fmask.tif']

# # Seasons: Oct 1 of Year 1 -> May 31 of Year 2
# seasons = [
#     ("2017-10-01", "2018-05-31"),
#     ("2018-10-01", "2019-05-31"),
#     ("2019-10-01", "2020-05-31"),
#     ("2020-10-01", "2021-05-31"),
#     ("2021-10-01", "2022-05-31"),
#     ("2022-10-01", "2023-05-31"),
#     ("2023-10-01", "2024-05-31"),
# ]

# # =======================================================
# # 2. LOGIN TO NASA EARTHDATA
# # =======================================================
# print("Logging into NASA Earthdata...")
# earthaccess.login(persist=True)

# # =======================================================
# # 3. HELPER FUNCTION TO CROP REMOTE IMAGES
# # =======================================================
# def process_granule_link(link, bbox_4326, local_path):
#     """Opens remote file, extracts SNOTEL bbox, writes to sparse local file."""
#     try:
#         # earthaccess.open allows rasterio to read just the bytes it needs over the network
#         fileobj = earthaccess.open([link])[0]
        
#         with rasterio.open(fileobj) as src:
#             # Reproject our SNOTEL lat/lon box to the satellite's UTM coordinate system
#             min_lon, min_lat, max_lon, max_lat = bbox_4326
#             left, bottom, right, top = transform_bounds(
#                 'EPSG:4326', src.crs, min_lon, min_lat, max_lon, max_lat
#             )
            
#             # Calculate the pixel window (expanded by 2 pixels to be safe)
#             window = from_bounds(left, bottom, right, top, transform=src.transform)
#             window = window.round_offsets().round_lengths()
            
#             # Read ONLY the data inside that tiny window from the cloud
#             data = src.read(window=window)
            
#             # Create the file locally if it doesn't exist
#             if not os.path.exists(local_path):
#                 profile = src.profile.copy()
#                 profile.update(
#                     compress='deflate', # High compression for the empty space
#                     tiled=True,
#                     sparse_ok=True
#                 )
#                 # This creates an empty "Sparse" file on disk instantly
#                 with rasterio.open(local_path, 'w', **profile) as dst:
#                     pass 
                    
#             # Open the local file and write the tiny cropped window into it
#             with rasterio.open(local_path, 'r+') as dst:
#                 dst.write(data, window=window)
                
#         return True
#     except Exception as e:
#         # If it's a transient network error, we just return False and move on
#         return False

# # =======================================================
# # 4. READ SNOTEL LOCATIONS AND PROCESS
# # =======================================================
# print(f"Reading SNOTEL footprints from {zip_path}...")
# gdf = gpd.read_file(f"zip://{zip_path}")
# print(f"Found {len(gdf)} stations.")

# # Process each station
# for idx, row in gdf.iterrows():
#     site_name = row['name']
#     bbox_4326 = row.geometry.bounds # (min_lon, min_lat, max_lon, max_lat)
    
#     print(f"\n[{idx+1}/{len(gdf)}] Processing {site_name}...")
    
#     # Loop over the 7 requested seasons
#     for start_date, end_date in seasons:
#         print(f"  -> Season {start_date} to {end_date}")
        
#         try:
#             results = earthaccess.search_data(
#                 short_name=['HLSS30', 'HLSL30'],
#                 bounding_box=bbox_4326,
#                 temporal=(start_date, end_date)
#             )
            
#             # Filter links to only our required bands
#             links_to_process = []
#             for granule in results:
#                 for link in granule.data_links():
#                     if any(link.endswith(b) for b in required_bands):
#                         links_to_process.append(link)
            
#             success_count = 0
            
#             # Process each required band
#             for link in links_to_process:
#                 filename = link.split('/')[-1]
#                 local_path = os.path.join(out_hls_dir, filename)
                
#                 # Download and crop directly into the local file
#                 if process_granule_link(link, bbox_4326, local_path):
#                     success_count += 1
                    
#             print(f"     Cropped and saved {success_count} files.")
            
#         except Exception as e:
#             print(f"     Error during search for season {start_date}: {e}")

# print("\nAll stations processed! The HLS folder contains the sparse, clipped TIFs.")

'''

download then immediately delete large file rather than doing it on the fly 

'''

# #### need to the proj fix ### 
# import os
# os.environ.pop('PROJ_LIB', None)
# os.environ.pop('PROJ_DATA', None)

# import os
# import geopandas as gpd
# import earthaccess
# import rasterio
# from rasterio.windows import from_bounds, Window
# from rasterio.warp import transform_bounds
# import shutil
# from datetime import datetime
# import warnings

# warnings.filterwarnings('ignore')

# # =======================================================
# # 1. CONFIGURATION
# # =======================================================
# zip_path = "/gpfsm/dnb07/projects/p228/mahya/Data/snow/snotel/download_lists/snotel_wy2024_chips_shapefile.zip"
# out_hls_dir = "/gpfsm/dnb07/projects/p228/mahya/Data/snow/snotel/HLS"
# temp_dir = "/discover/nobackup/cmbreen/prithvi/HLS_TEMP"

# os.makedirs(out_hls_dir, exist_ok=True)
# os.makedirs(temp_dir, exist_ok=True)

# # The exact bands Mahya's pipeline requires
# required_bands = ['.B02.tif', '.B03.tif', '.B04.tif', '.B05.tif', '.B06.tif', '.B11.tif', '.Fmask.tif']

# # Seasons: Oct 1 of Year 1 -> May 31 of Year 2
# seasons = [
#     ("2017-10-01", "2018-05-31"),
#     ("2018-10-01", "2019-05-31"),
#     ("2019-10-01", "2020-05-31"),
#     ("2020-10-01", "2021-05-31"),
#     ("2021-10-01", "2022-05-31"),
#     ("2022-10-01", "2023-05-31"),
#     ("2023-10-01", "2024-05-31"),
# ]

# # =======================================================
# # 2. LOGIN TO NASA EARTHDATA
# # =======================================================
# print("Logging into NASA Earthdata...")
# earthaccess.login(persist=True)
# session = earthaccess.get_requests_https_session() 

# # =======================================================
# # 3. READ SNOTEL LOCATIONS AND PROCESS
# # =======================================================
# print(f"Reading SNOTEL footprints from {zip_path}...")
# gdf = gpd.read_file(f"zip://{zip_path}")
# print(f"Found {len(gdf)} stations.")

# for idx, row in gdf.iterrows():
#     site_name = row['name']
#     bbox_4326 = row.geometry.bounds # (min_lon, min_lat, max_lon, max_lat)
    
#     print(f"\n[{idx+1}/{len(gdf)}] Processing {site_name}...")
    
#     for start_date, end_date in seasons:
#         print(f"  -> Season {start_date} to {end_date}")
        
#         try:
#             results = earthaccess.search_data(
#                 short_name=['HLSS30', 'HLSL30'],
#                 bounding_box=bbox_4326,
#                 temporal=(start_date, end_date)
#             )
            
#             success_count = 0
            
#             for granule in results:
#                 for link in granule.data_links():
#                     if not any(link.endswith(b) for b in required_bands):
#                         continue
                        
#                     filename = link.split('/')[-1]
#                     local_path = os.path.join(out_hls_dir, filename)
#                     temp_path = os.path.join(temp_dir, filename)
                    
#                     # Skip if we already perfectly clipped and saved this file
#                     if os.path.exists(local_path):
#                         continue
                        
#                     try:
#                         # 1. DOWNLOAD full file to temporary folder
#                         with session.get(link, stream=True) as r:
#                             r.raise_for_status()
#                             with open(temp_path, 'wb') as f:
#                                 shutil.copyfileobj(r.raw, f)
                                
#                         # 2. CLIP IT LOCALLY
#                         with rasterio.open(temp_path) as src:
#                             min_lon, min_lat, max_lon, max_lat = bbox_4326
#                             left, bottom, right, top = transform_bounds(
#                                 'EPSG:4326', src.crs, min_lon, min_lat, max_lon, max_lat
#                             )
                            
#                             window = from_bounds(left, bottom, right, top, transform=src.transform)
#                             window = window.round_offsets().round_lengths()
                            
#                             # Ensure window is inside the image bounds
#                             window = window.intersection(Window(0, 0, src.width, src.height))
                            
#                             if window.width > 0 and window.height > 0:
#                                 data = src.read(window=window)
                                
#                                 profile = src.profile.copy()
#                                 profile.update(
#                                     height=window.height,
#                                     width=window.width,
#                                     transform=src.window_transform(window),
#                                     compress='deflate',
#                                     tiled=False
#                                 )
                                
#                                 # Save the tiny file to Mahya's directory
#                                 with rasterio.open(local_path, 'w', **profile) as dst:
#                                     dst.write(data)
                                    
#                                 success_count += 1
                                
#                         # 3. DELETE the massive temporary file
#                         if os.path.exists(temp_path):
#                             os.remove(temp_path)
                            
#                     except Exception as e:
#                         print(f"     Failed to process {filename}: {e}")
#                         if os.path.exists(temp_path):
#                             os.remove(temp_path)
                            
#             print(f"     Downloaded and clipped {success_count} files.")
            
#         except Exception as e:
#             print(f"     Error searching for season {start_date}: {e}")

# print("\nAll stations processed! Mahya's HLS folder is ready.")

'''
try it again with teh proj thng
'''

# import os

# # ==== PROJ FIX FOR NCCS DISCOVER ====
# os.environ.pop('PROJ_LIB', None)
# os.environ.pop('PROJ_DATA', None)
# # ====================================

# import geopandas as gpd
# import earthaccess
# import rasterio
# from rasterio.windows import from_bounds, Window
# from rasterio.warp import transform_bounds
# import warnings
# from datetime import datetime

# warnings.filterwarnings('ignore')

# # =======================================================
# # 1. CONFIGURATION
# # =======================================================
# zip_path = "/gpfsm/dnb07/projects/p228/mahya/Data/snow/snotel/download_lists/snotel_wy2024_chips_shapefile.zip"
# out_hls_dir = "/gpfsm/dnb07/projects/p228/mahya/Data/snow/snotel/HLS"

# os.makedirs(out_hls_dir, exist_ok=True)

# required_bands = ['.B02.tif', '.B03.tif', '.B04.tif', '.B05.tif', '.B06.tif', '.B11.tif', '.Fmask.tif']

# seasons = [
#     ("2017-10-01", "2018-05-31"),
#     ("2018-10-01", "2019-05-31"),
#     ("2019-10-01", "2020-05-31"),
#     ("2020-10-01", "2021-05-31"),
#     ("2021-10-01", "2022-05-31"),
#     ("2022-10-01", "2023-05-31"),
#     ("2023-10-01", "2024-05-31"),
# ]

# # =======================================================
# # 2. LOGIN TO NASA EARTHDATA
# # =======================================================
# print("Logging into NASA Earthdata...")
# earthaccess.login(persist=True)

# # Set up GDAL environment variables to allow Rasterio to use Earthdata credentials for cloud streaming
# cookie_file = os.path.expanduser('~/.urs_cookies')
# rasterio_env = rasterio.Env(
#     GDAL_HTTP_COOKIEFILE=cookie_file,
#     GDAL_HTTP_COOKIEJAR=cookie_file,
#     GDAL_DISABLE_READDIR_ON_OPEN='EMPTY_DIR',
#     CPL_VSIL_CURL_ALLOWED_EXTENSIONS='tif'
# )

# # =======================================================
# # 3. READ SNOTEL LOCATIONS AND PROCESS
# # =======================================================
# print(f"Reading SNOTEL footprints from {zip_path}...")
# gdf = gpd.read_file(f"zip://{zip_path}")
# print(f"Found {len(gdf)} stations.")

# # Activate the cloud-streaming environment
# with rasterio_env:
#     for idx, row in gdf.iterrows():
#         site_name = row['name']
#         bbox_4326 = row.geometry.bounds 
        
#         print(f"\n[{idx+1}/{len(gdf)}] Processing {site_name}...")
        
#         for start_date, end_date in seasons:
#             print(f"  -> Season {start_date} to {end_date}")
            
#             try:
#                 results = earthaccess.search_data(
#                     short_name=['HLSS30', 'HLSL30'],
#                     bounding_box=bbox_4326,
#                     temporal=(start_date, end_date)
#                 )
                
#                 success_count = 0
                
#                 for granule in results:
#                     for link in granule.data_links():
#                         if not any(link.endswith(b) for b in required_bands):
#                             continue
                            
#                         filename = link.split('/')[-1]
#                         local_path = os.path.join(out_hls_dir, filename)
                        
#                         # Skip if already perfectly clipped
#                         if os.path.exists(local_path):
#                             continue
                            
#                         try:
#                             # Stream the file directly from the HTTPS link without downloading!
#                             with rasterio.open(link) as src:
#                                 min_lon, min_lat, max_lon, max_lat = bbox_4326
#                                 left, bottom, right, top = transform_bounds(
#                                     'EPSG:4326', src.crs, min_lon, min_lat, max_lon, max_lat
#                                 )
                                
#                                 window = from_bounds(left, bottom, right, top, transform=src.transform)
#                                 window = window.round_offsets().round_lengths()
#                                 window = window.intersection(Window(0, 0, src.width, src.height))
                                
#                                 if window.width > 0 and window.height > 0:
#                                     # This line reads ONLY the 224x224 pixels over the internet
#                                     data = src.read(window=window)
                                    
#                                     profile = src.profile.copy()
#                                     profile.update(
#                                         height=window.height,
#                                         width=window.width,
#                                         transform=src.window_transform(window),
#                                         compress='deflate',
#                                         tiled=False
#                                     )
                                    
#                                     with rasterio.open(local_path, 'w', **profile) as dst:
#                                         dst.write(data)
                                        
#                                     success_count += 1
                                    
#                         except Exception as e:
#                             # We print the error so we can see if it's a cloud read issue
#                             print(f"     Failed to stream {filename}: {e}")
                                
#                 print(f"     Streamed and clipped {success_count} files.")
                
#             except Exception as e:
#                 print(f"     Error searching for season {start_date}: {e}")

# print("\nAll stations processed! Mahya's HLS folder is ready.")

'''

do it as sparse tifs so basically 
sf and la snotel stations both on larger HLS file 

'''

# import os

# # ==== PROJ FIX FOR NCCS DISCOVER ====
# os.environ.pop('PROJ_LIB', None)
# os.environ.pop('PROJ_DATA', None)
# # ====================================

# import geopandas as gpd
# import earthaccess
# import rasterio
# from rasterio.windows import from_bounds, Window
# from rasterio.warp import transform_bounds
# import warnings
# from datetime import datetime

# warnings.filterwarnings('ignore')

# # =======================================================
# # 1. CONFIGURATION
# # =======================================================
# zip_path = "/gpfsm/dnb07/projects/p228/mahya/Data/snow/snotel/download_lists/snotel_wy2024_chips_shapefile.zip"
# out_hls_dir = "/gpfsm/dnb07/projects/p228/mahya/Data/snow/snotel/HLS"

# os.makedirs(out_hls_dir, exist_ok=True)

# required_bands = ['.B02.tif', '.B03.tif', '.B04.tif', '.B05.tif', '.B06.tif', '.B11.tif', '.Fmask.tif']

# seasons = [
#     ("2017-10-01", "2018-05-31"),
#     ("2018-10-01", "2019-05-31"),
#     ("2019-10-01", "2020-05-31"),
#     ("2020-10-01", "2021-05-31"),
#     ("2021-10-01", "2022-05-31"),
#     ("2022-10-01", "2023-05-31"),
#     ("2023-10-01", "2024-05-31"),
# ]

# # =======================================================
# # 2. LOGIN TO NASA EARTHDATA
# # =======================================================
# print("Logging into NASA Earthdata...")
# earthaccess.login(persist=True)

# # Set up GDAL environment variables to allow Rasterio to stream efficiently
# cookie_file = os.path.expanduser('~/.urs_cookies')
# rasterio_env = rasterio.Env(
#     GDAL_HTTP_COOKIEFILE=cookie_file,
#     GDAL_HTTP_COOKIEJAR=cookie_file,
#     GDAL_DISABLE_READDIR_ON_OPEN='EMPTY_DIR',
#     CPL_VSIL_CURL_ALLOWED_EXTENSIONS='tif'
# )

# # =======================================================
# # 3. READ SNOTEL LOCATIONS AND PROCESS
# # =======================================================
# print(f"Reading SNOTEL footprints from {zip_path}...")
# gdf = gpd.read_file(f"zip://{zip_path}")
# print(f"Found {len(gdf)} stations.")

# # Activate the cloud-streaming environment
# with rasterio_env:
#     for idx, row in gdf.iterrows():
#         site_name = row['name']
#         bbox_4326 = row.geometry.bounds 
        
#         print(f"\n[{idx+1}/{len(gdf)}] Processing {site_name}...")
        
#         for start_date, end_date in seasons:
#             print(f"  -> Season {start_date} to {end_date}")
            
#             try:
#                 results = earthaccess.search_data(
#                     short_name=['HLSS30', 'HLSL30'],
#                     bounding_box=bbox_4326,
#                     temporal=(start_date, end_date)
#                 )
                
#                 success_count = 0
                
#                 for granule in results:
#                     for link in granule.data_links():
#                         if not any(link.endswith(b) for b in required_bands):
#                             continue
                            
#                         filename = link.split('/')[-1]
#                         local_path = os.path.join(out_hls_dir, filename)
                            
#                         try:
#                             # Stream the file directly from the HTTPS link without downloading!
#                             with rasterio.open(link) as src:
#                                 min_lon, min_lat, max_lon, max_lat = bbox_4326
#                                 left, bottom, right, top = transform_bounds(
#                                     'EPSG:4326', src.crs, min_lon, min_lat, max_lon, max_lat
#                                 )
                                
#                                 window = from_bounds(left, bottom, right, top, transform=src.transform)
#                                 window = window.round_offsets().round_lengths()
#                                 window = window.intersection(Window(0, 0, src.width, src.height))
                                
#                                 if window.width > 0 and window.height > 0:
#                                     # Read ONLY the 224x224 pixels over the internet
#                                     data = src.read(window=window)
                                    
#                                     # If file doesn't exist, create an empty sparse canvas of the FULL NASA tile
#                                     if not os.path.exists(local_path):
#                                         profile = src.profile.copy()
#                                         profile.update(
#                                             compress='deflate',
#                                             tiled=True,
#                                             sparse_ok=True
#                                         )
#                                         # Creates an empty file structure taking up almost 0 bytes
#                                         with rasterio.open(local_path, 'w', **profile) as dst:
#                                             pass 
                                    
#                                     # Open the existing sparse file and inject THIS station's pixels into it
#                                     with rasterio.open(local_path, 'r+') as dst:
#                                         dst.write(data, window=window)
                                        
#                                     success_count += 1
                                    
#                         except Exception as e:
#                             print(f"     Failed to stream {filename}: {e}")
                                
#                 print(f"     Streamed and injected {success_count} files.")
                
#             except Exception as e:
#                 print(f"     Error searching for season {start_date}: {e}")

# print("\nAll stations processed! Mahya's HLS folder is ready.")

'''

enable chunking so it goes faster; this one works if we need to default to that !!! 

# '''

# import os
# import argparse
# import time
# import random

# # ==== PROJ FIX FOR NCCS DISCOVER ====
# os.environ.pop('PROJ_LIB', None)
# os.environ.pop('PROJ_DATA', None)
# # ====================================

# import geopandas as gpd
# import earthaccess
# import rasterio
# from rasterio.windows import from_bounds, Window
# from rasterio.warp import transform_bounds
# import warnings
# from datetime import datetime

# warnings.filterwarnings('ignore')

# # =======================================================
# # 1. PARSE ARGUMENTS FOR PARALLELIZATION
# # =======================================================
# parser = argparse.ArgumentParser()
# parser.add_argument('--start', type=int, default=0, help="Start index for stations")
# parser.add_argument('--end', type=int, default=None, help="End index for stations")
# args = parser.parse_args()

# # =======================================================
# # 2. CONFIGURATION
# # =======================================================
# zip_path = "/gpfsm/dnb07/projects/p228/mahya/Data/snow/snotel/download_lists/snotel_wy2024_chips_shapefile.zip"
# out_hls_dir = "/gpfsm/dnb07/projects/p228/mahya/Data/snow/snotel/HLS"

# os.makedirs(out_hls_dir, exist_ok=True)

# required_bands = ['.B02.tif', '.B03.tif', '.B04.tif', '.B05.tif', '.B06.tif', '.B11.tif', '.Fmask.tif']
# seasons = [
#     ("2017-10-01", "2018-05-31"), ("2018-10-01", "2019-05-31"), ("2019-10-01", "2020-05-31"),
#     ("2020-10-01", "2021-05-31"), ("2021-10-01", "2022-05-31"), ("2022-10-01", "2023-05-31"),
#     ("2023-10-01", "2024-05-31"),
# ]

# # =======================================================
# # 3. LOGIN TO NASA EARTHDATA
# # =======================================================
# print(f"[{args.start}-{args.end}] Logging into NASA Earthdata...")
# earthaccess.login(persist=True)

# cookie_file = os.path.expanduser('~/.urs_cookies')
# rasterio_env = rasterio.Env(
#     GDAL_HTTP_COOKIEFILE=cookie_file,
#     GDAL_HTTP_COOKIEJAR=cookie_file,
#     GDAL_DISABLE_READDIR_ON_OPEN='EMPTY_DIR',
#     CPL_VSIL_CURL_ALLOWED_EXTENSIONS='tif'
# )

# # =======================================================
# # 4. READ SNOTEL LOCATIONS AND PROCESS CHUNK
# # =======================================================
# gdf = gpd.read_file(f"zip://{zip_path}")
# total_stations = len(gdf)

# # Subset the dataframe based on the arguments!
# end_idx = args.end if args.end is not None else total_stations
# gdf = gdf.iloc[args.start:end_idx]

# print(f"Worker assigned stations {args.start} to {end_idx} (Total: {len(gdf)}).")

# with rasterio_env:
#     for idx, row in gdf.iterrows():
#         site_name = row['name']
#         bbox_4326 = row.geometry.bounds 
        
#         print(f"\n[Station {idx}/{total_stations}] Processing {site_name}...")
        
#         for start_date, end_date in seasons:
#             try:
#                 results = earthaccess.search_data(
#                     short_name=['HLSS30', 'HLSL30'], bounding_box=bbox_4326, temporal=(start_date, end_date)
#                 )
                
#                 success_count = 0
#                 for granule in results:
#                     for link in granule.data_links():
#                         if not any(link.endswith(b) for b in required_bands):
#                             continue
                            
#                         filename = link.split('/')[-1]
#                         local_path = os.path.join(out_hls_dir, filename)
                        
#                         try:
#                             with rasterio.open(link) as src:
#                                 min_lon, min_lat, max_lon, max_lat = bbox_4326
#                                 left, bottom, right, top = transform_bounds('EPSG:4326', src.crs, min_lon, min_lat, max_lon, max_lat)
                                
#                                 window = from_bounds(left, bottom, right, top, transform=src.transform)
#                                 window = window.round_offsets().round_lengths()
#                                 window = window.intersection(Window(0, 0, src.width, src.height))
                                
#                                 if window.width > 0 and window.height > 0:
#                                     data = src.read(window=window)
                                    
#                                     # Retry logic in case another parallel job is writing to this file right now
#                                     for attempt in range(5):
#                                         try:
#                                             if not os.path.exists(local_path):
#                                                 profile = src.profile.copy()
#                                                 profile.update(compress='deflate', tiled=True, sparse_ok=True)
#                                                 with rasterio.open(local_path, 'w', **profile) as dst:
#                                                     pass 
                                            
#                                             with rasterio.open(local_path, 'r+') as dst:
#                                                 dst.write(data, window=window)
#                                             success_count += 1
#                                             break # Success! Break out of the retry loop
#                                         except Exception as write_error:
#                                             if attempt < 4:
#                                                 time.sleep(random.uniform(0.5, 2.5)) # Wait a second and try again
#                                             else:
#                                                 print(f"     Write conflict for {filename}: {write_error}")
                                                
#                         except Exception as e:
#                             pass # Silently skip read errors to keep the logs clean
                                
#                 print(f"  -> {start_date[:4]}-{end_date[:4]}: Streamed {success_count} files.")
                
#             except Exception as e:
#                 print(f"     Error searching for season {start_date}: {e}")

# print(f"\nWorker [{args.start}-{args.end}] complete!")

'''

Running it again to see what files we missed 

'''

import os
import argparse
import time
import random
import pandas as pd # <--- Added pandas for CSV export

# ==== PROJ FIX FOR NCCS DISCOVER ====
os.environ.pop('PROJ_LIB', None)
os.environ.pop('PROJ_DATA', None)
# ====================================

import geopandas as gpd
import earthaccess
import rasterio
from rasterio.windows import from_bounds, Window
from rasterio.warp import transform_bounds
import warnings
from datetime import datetime

warnings.filterwarnings('ignore')

# =======================================================
# 1. PARSE ARGUMENTS FOR PARALLELIZATION
# =======================================================
parser = argparse.ArgumentParser()
parser.add_argument('--start', type=int, default=0, help="Start index for stations")
parser.add_argument('--end', type=int, default=None, help="End index for stations")
args = parser.parse_args()

# =======================================================
# 2. CONFIGURATION
# =======================================================
zip_path = "/gpfsm/dnb07/projects/p228/mahya/Data/snow/snotel/download_lists/snotel_wy2024_chips_shapefile.zip"
out_hls_dir = "/gpfsm/dnb07/projects/p228/mahya/Data/snow/snotel/HLS"

os.makedirs(out_hls_dir, exist_ok=True)

required_bands = ['.B02.tif', '.B03.tif', '.B04.tif', '.B05.tif', '.B06.tif', '.B11.tif', '.Fmask.tif']
seasons = [
    ("2017-10-01", "2018-05-31"), ("2018-10-01", "2019-05-31"), ("2019-10-01", "2020-05-31"),
    ("2020-10-01", "2021-05-31"), ("2021-10-01", "2022-05-31"), ("2022-10-01", "2023-05-31"),
    ("2023-10-01", "2024-05-31"),
]

# =======================================================
# TRACKER SETUP
# =======================================================
# We will store dictionaries of {station, season, file, status, link} here
download_log = [] 

# =======================================================
# 3. LOGIN TO NASA EARTHDATA
# =======================================================
print(f"[{args.start}-{args.end}] Logging into NASA Earthdata...")
earthaccess.login(persist=True)

cookie_file = os.path.expanduser('~/.urs_cookies')
rasterio_env = rasterio.Env(
    GDAL_HTTP_COOKIEFILE=cookie_file,
    GDAL_HTTP_COOKIEJAR=cookie_file,
    GDAL_DISABLE_READDIR_ON_OPEN='EMPTY_DIR',
    CPL_VSIL_CURL_ALLOWED_EXTENSIONS='tif'
)

# =======================================================
# 4. READ SNOTEL LOCATIONS AND PROCESS CHUNK
# =======================================================
gdf = gpd.read_file(f"zip://{zip_path}")
total_stations = len(gdf)

# Subset the dataframe based on the arguments!
end_idx = args.end if args.end is not None else total_stations
gdf = gdf.iloc[args.start:end_idx]

print(f"Worker assigned stations {args.start} to {end_idx} (Total: {len(gdf)}).")

with rasterio_env:
    for idx, row in gdf.iterrows():
        site_name = row['name']
        bbox_4326 = row.geometry.bounds 
        
        print(f"\n[Station {idx}/{total_stations}] Processing {site_name}...")
        
        for start_date, end_date in seasons:
            season_str = f"{start_date[:4]}-{end_date[:4]}"
            try:
                results = earthaccess.search_data(
                    short_name=['HLSS30', 'HLSL30'], bounding_box=bbox_4326, temporal=(start_date, end_date)
                )
                
                success_count = 0
                for granule in results:
                    for link in granule.data_links():
                        if not any(link.endswith(b) for b in required_bands):
                            continue
                            
                        filename = link.split('/')[-1]
                        local_path = os.path.join(out_hls_dir, filename)
                        
                        # ===================================================
                        # SMART SKIP LOGIC: If it exists and is > 1KB, skip it!
                        # ===================================================
                        if os.path.exists(local_path) and os.path.getsize(local_path) > 1024:
                            download_log.append({
                                'station': site_name, 'season': season_str,
                                'filename': filename, 'status': 'Already Exists', 'link': link
                            })
                            success_count += 1
                             # === ADD THIS PRINT STATEMENT HERE ===
                            print(f"     [+] PATCHED MISSING FILE: {filename}")
                             # =====================================
                            continue # Skip the expensive download step below!
                        
                        # If we made it here, the file is missing or corrupted (0 bytes). We must download it.
                        try:
                            with rasterio.open(link) as src:
                                min_lon, min_lat, max_lon, max_lat = bbox_4326
                                left, bottom, right, top = transform_bounds('EPSG:4326', src.crs, min_lon, min_lat, max_lon, max_lat)
                                
                                window = from_bounds(left, bottom, right, top, transform=src.transform)
                                window = window.round_offsets().round_lengths()
                                window = window.intersection(Window(0, 0, src.width, src.height))
                                
                                if window.width > 0 and window.height > 0:
                                    data = src.read(window=window)
                                    
                                    write_success = False
                                    for attempt in range(5):
                                        try:
                                            if not os.path.exists(local_path):
                                                profile = src.profile.copy()
                                                profile.update(compress='deflate', tiled=True, sparse_ok=True)
                                                with rasterio.open(local_path, 'w', **profile) as dst:
                                                    pass 
                                            
                                            with rasterio.open(local_path, 'r+') as dst:
                                                dst.write(data, window=window)
                                            
                                            write_success = True
                                            break 
                                        except Exception as write_error:
                                            if attempt < 4:
                                                time.sleep(random.uniform(0.5, 2.5)) 
                                            else:
                                                download_log.append({
                                                    'station': site_name, 'season': season_str,
                                                    'filename': filename, 'status': f'Failed Write: {write_error}', 'link': link
                                                })
                                                print(f"     Write conflict for {filename}: {write_error}")
                                    
                                    if write_success:
                                        download_log.append({
                                            'station': site_name, 'season': season_str,
                                            'filename': filename, 'status': 'Downloaded Successfully', 'link': link
                                        })
                                        success_count += 1
                                else:
                                    # Technically out of bounds for this specific window 
                                    download_log.append({
                                        'station': site_name, 'season': season_str,
                                        'filename': filename, 'status': 'Skipped - Out of Bounds', 'link': link
                                    })
                                                
                        except Exception as e:
                            download_log.append({
                                'station': site_name, 'season': season_str,
                                'filename': filename, 'status': f'Failed Read: {str(e)}', 'link': link
                            })
                            pass 
                                
                print(f"  -> {season_str}: Successfully secured {success_count} files (Downloaded + Pre-existing).")
                
            except Exception as e:
                print(f"     Error searching for season {start_date}: {e}")

# =======================================================
# 5. EXPORT TRACKING LOG TO CSV
# =======================================================
if download_log:
    df_log = pd.DataFrame(download_log)
    out_csv = f"download_tracker_{args.start}_to_{end_idx}.csv"
    df_log.to_csv(out_csv, index=False)
    print(f"\n[Worker {args.start}-{args.end}] Tracker saved to {out_csv}!")

print(f"Worker [{args.start}-{args.end}] complete!")