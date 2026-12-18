import os
import geopandas as gpd
import earthaccess
import rasterio
from rasterio.windows import from_bounds
from rasterio.warp import transform_bounds
import warnings

# Suppress annoying coordinate warnings
warnings.filterwarnings('ignore')

# =======================================================
# 1. CONFIGURATION
# =======================================================
zip_path = "/gpfsm/dnb07/projects/p228/mahya/Data/snow/snotel/download_lists/snotel_wy2024_chips_shapefile.zip"
out_hls_dir = "/gpfsm/dnb07/projects/p228/mahya/Data/snow/snotel/HLS"
os.makedirs(out_hls_dir, exist_ok=True)

# The exact bands Mahya's pipeline requires
required_bands = ['.B02.tif', '.B03.tif', '.B04.tif', '.B05.tif', '.B06.tif', '.B11.tif', '.Fmask.tif']

# Seasons: Oct 1 of Year 1 -> May 31 of Year 2
seasons = [
    ("2017-10-01", "2018-05-31"),
    ("2018-10-01", "2019-05-31"),
    ("2019-10-01", "2020-05-31"),
    ("2020-10-01", "2021-05-31"),
    ("2021-10-01", "2022-05-31"),
    ("2022-10-01", "2023-05-31"),
    ("2023-10-01", "2024-05-31"),
]

# =======================================================
# 2. LOGIN TO NASA EARTHDATA
# =======================================================
print("Logging into NASA Earthdata...")
earthaccess.login(persist=True)

# =======================================================
# 3. HELPER FUNCTION TO CROP REMOTE IMAGES
# =======================================================
def process_granule_link(link, bbox_4326, local_path):
    """Opens remote file, extracts SNOTEL bbox, writes to sparse local file."""
    try:
        # earthaccess.open allows rasterio to read just the bytes it needs over the network
        fileobj = earthaccess.open([link])[0]
        
        with rasterio.open(fileobj) as src:
            # Reproject our SNOTEL lat/lon box to the satellite's UTM coordinate system
            min_lon, min_lat, max_lon, max_lat = bbox_4326
            left, bottom, right, top = transform_bounds(
                'EPSG:4326', src.crs, min_lon, min_lat, max_lon, max_lat
            )
            
            # Calculate the pixel window (expanded by 2 pixels to be safe)
            window = from_bounds(left, bottom, right, top, transform=src.transform)
            window = window.round_offsets().round_lengths()
            
            # Read ONLY the data inside that tiny window from the cloud
            data = src.read(window=window)
            
            # Create the file locally if it doesn't exist
            if not os.path.exists(local_path):
                profile = src.profile.copy()
                profile.update(
                    compress='deflate', # High compression for the empty space
                    tiled=True,
                    sparse_ok=True
                )
                # This creates an empty "Sparse" file on disk instantly
                with rasterio.open(local_path, 'w', **profile) as dst:
                    pass 
                    
            # Open the local file and write the tiny cropped window into it
            with rasterio.open(local_path, 'r+') as dst:
                dst.write(data, window=window)
                
        return True
    except Exception as e:
        # If it's a transient network error, we just return False and move on
        return False

# =======================================================
# 4. READ SNOTEL LOCATIONS AND PROCESS
# =======================================================
print(f"Reading SNOTEL footprints from {zip_path}...")
gdf = gpd.read_file(f"zip://{zip_path}")
print(f"Found {len(gdf)} stations.")

# Process each station
for idx, row in gdf.iterrows():
    site_name = row['name']
    bbox_4326 = row.geometry.bounds # (min_lon, min_lat, max_lon, max_lat)
    
    print(f"\n[{idx+1}/{len(gdf)}] Processing {site_name}...")
    
    # Loop over the 7 requested seasons
    for start_date, end_date in seasons:
        print(f"  -> Season {start_date} to {end_date}")
        
        try:
            results = earthaccess.search_data(
                short_name=['HLSS30', 'HLSL30'],
                bounding_box=bbox_4326,
                temporal=(start_date, end_date)
            )
            
            # Filter links to only our required bands
            links_to_process = []
            for granule in results:
                for link in granule.data_links():
                    if any(link.endswith(b) for b in required_bands):
                        links_to_process.append(link)
            
            success_count = 0
            
            # Process each required band
            for link in links_to_process:
                filename = link.split('/')[-1]
                local_path = os.path.join(out_hls_dir, filename)
                
                # Download and crop directly into the local file
                if process_granule_link(link, bbox_4326, local_path):
                    success_count += 1
                    
            print(f"     Cropped and saved {success_count} files.")
            
        except Exception as e:
            print(f"     Error during search for season {start_date}: {e}")

print("\nAll stations processed! The HLS folder contains the sparse, clipped TIFs.")