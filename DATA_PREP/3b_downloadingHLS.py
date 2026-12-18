import os
import glob
import zarr
import earthaccess
from datetime import datetime
import shutil

# =======================================================
# 1. CONFIGURATION
# =======================================================
zarr_dir = "/discover/nobackup/cmbreen/prithvi/SNOTEL_CHIPS_FOR_PREDICTION_ANALYSIS"
out_hls_dir = "/discover/nobackup/cmbreen/prithvi/HLS_SNOTEL"

# Create output directory
os.makedirs(out_hls_dir, exist_ok=True)

# The exact bands your pipeline requires (saves TONS of disk space!)
required_bands = ['.B02.tif', '.B03.tif', '.B04.tif', '.B05.tif', '.B06.tif', '.B11.tif', '.Fmask.tif']

# =======================================================
# 2. LOGIN TO NASA EARTHDATA
# =======================================================
print("Logging into NASA Earthdata...")
# This will prompt for username/password if no valid token exists
earthaccess.login(persist=True)
session = earthaccess.get_requests_session() # Gets a session with auth tokens attached

# =======================================================
# 3. SCAN ZARR CHIPS AND DOWNLOAD
# =======================================================
zarr_files = glob.glob(os.path.join(zarr_dir, "*_watershed.zarr"))

for zf in zarr_files:
    site_name = os.path.basename(zf).replace('_watershed.zarr', '')
    print(f"\n[{site_name}] Analyzing bounding box and dates...")
    
    try:
        z = zarr.open(zf, mode='r')
        
        # Get bounding box across all chips for this site
        min_lat, min_lon = 90.0, 180.0
        max_lat, max_lon = -90.0, -180.0
        
        n_chips = z.attrs['n_chips']
        for i in range(n_chips):
            lat = z[f'chip_{i}']['lat'][:]
            lon = z[f'chip_{i}']['lon'][:]
            min_lat = min(min_lat, lat.min())
            max_lat = max(max_lat, lat.max())
            min_lon = min(min_lon, lon.min())
            max_lon = max(max_lon, lon.max())
            
        bbox = (min_lon, min_lat, max_lon, max_lat)
        
        # Get all unique years from the dates
        dates = z.attrs['dates']
        years = set(datetime.strptime(d, '%Y-%m-%d').year for d in dates)
        
        # For each year, we need data from roughly Jan 1 to Aug 31 
        # to cover day0-day4 and the full melt season (Stage 2 and 3)
        for year in years:
            start_date = f"{year}-01-01"
            end_date = f"{year}-08-31"
            
            print(f"  Searching HLS v2.0 for {year} melt season...")
            
            # Search both Sentinel-2 (HLSS30) and Landsat (HLSL30) Harmonized products
            results = earthaccess.search_data(
                short_name=['HLSS30', 'HLSL30'],
                bounding_box=bbox,
                temporal=(start_date, end_date)
            )
            
            print(f"  Found {len(results)} granules. Downloading required bands...")
            
            # Download only the specific .tif files needed to save storage
            for granule in results:
                links = granule.data_links()
                for link in links:
                    # Check if the link ends with one of our required bands
                    if any(link.endswith(b) for b in required_bands):
                        filename = link.split('/')[-1]
                        local_path = os.path.join(out_hls_dir, filename)
                        
                        # Skip if already downloaded
                        if not os.path.exists(local_path):
                            with session.get(link, stream=True) as r:
                                r.raise_for_status()
                                with open(local_path, 'wb') as f:
                                    shutil.copyfileobj(r.raw, f)
                                    
    except Exception as e:
        print(f"Error processing {site_name}: {e}")

print("\nDownload complete! Point your hls_dir to:", out_hls_dir)