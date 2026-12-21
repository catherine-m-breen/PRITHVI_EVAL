import os
import argparse
import geopandas as gpd
import earthaccess
import pandas as pd
from collections import defaultdict
from datetime import datetime, timedelta


import os
import argparse
import time
import random

# ==== PROJ FIX FOR NCCS DISCOVER ====
os.environ.pop('PROJ_LIB', None)
os.environ.pop('PROJ_DATA', None)
# ====================================

# # Set NCCS Discover proxy so the compute node can reach the internet
# os.environ['http_proxy'] = 'http://discover-proxy.nccs.nasa.gov:3128'
# os.environ['https_proxy'] = 'http://discover-proxy.nccs.nasa.gov:3128'

os.environ['http_proxy'] = 'http://discover-proxy:3128'
os.environ['https_proxy'] = 'http://discover-proxy:3128'

# =======================================================
# 1. PARSE ARGUMENTS
# =======================================================
parser = argparse.ArgumentParser()
parser.add_argument('--start', type=int, default=0, help="Start index")
parser.add_argument('--end', type=int, default=10, help="End index")
parser.add_argument('--out_dir', type=str, default="./inventory_chunks", help="Output directory")
args = parser.parse_args()

os.makedirs(args.out_dir, exist_ok=True)
out_csv = os.path.join(args.out_dir, f"snotel_inventory_{args.start}_{args.end}.csv")

# =======================================================
# 2. SETUP & LOGIN
# =======================================================
earthaccess.login(persist=True)

zip_path = "/gpfsm/dnb07/projects/p228/mahya/Data/snow/snotel/download_lists/snotel_wy2024_chips_shapefile.zip"

seasons = [
    ("2017-10-01", "2018-05-31"), ("2018-10-01", "2019-05-31"), 
    ("2019-10-01", "2020-05-31"), ("2020-10-01", "2021-05-31"), 
    ("2021-10-01", "2022-05-31"), ("2022-10-01", "2023-05-31"),
    ("2023-10-01", "2024-05-31"),
]

def parse_hls_date(datetime_tag):
    year = int(datetime_tag[:4])
    doy = int(datetime_tag[4:7])
    date_obj = datetime(year, 1, 1) + timedelta(days=doy - 1)
    return date_obj.strftime("%Y-%m-%d")

# =======================================================
# 3. LOAD STATIONS & SUBSET FOR THIS WORKER
# =======================================================
gdf = gpd.read_file(f"zip://{zip_path}")
total_stations = len(gdf)

# Protect against index out of bounds
end_idx = min(args.end, total_stations)
gdf_subset = gdf.iloc[args.start:end_idx]

if gdf_subset.empty:
    print(f"No stations to process for chunk {args.start}-{end_idx}. Exiting.")
    exit(0)

print(f"Worker processing stations {args.start} to {end_idx}...")

inventory_rows = []

for idx, row in gdf_subset.iterrows():
    site_name = row['name']
    bbox = row.geometry.bounds 
    
    print(f"  -> Scanning {site_name}...")
    
    for start_date, end_date in seasons:
        try:
            results = earthaccess.search_data(
                short_name=['HLSS30', 'HLSL30'], 
                bounding_box=bbox, 
                temporal=(start_date, end_date)
            )
            
            day_sensor_groups = defaultdict(lambda: {"tiles": set(), "granules": list()})
            
            for granule in results:
                native_id = granule['meta']['native-id']
                parts = native_id.split('.')
                if len(parts) >= 4:
                    sensor = parts[1]
                    tile_id = parts[2]
                    datetime_tag = parts[3]
                    
                    obs_date = parse_hls_date(datetime_tag)
                    key = (obs_date, sensor)
                    
                    day_sensor_groups[key]["tiles"].add(tile_id)
                    day_sensor_groups[key]["granules"].append(native_id)
            
            for (obs_date, sensor), info in day_sensor_groups.items():
                num_tiles = len(info["tiles"])
                inventory_rows.append({
                    "station_name": site_name,
                    "date": obs_date,
                    "sensor": sensor,
                    "num_tiles_needed": num_tiles,
                    "is_border_station": num_tiles > 1,
                    "tile_ids": ", ".join(sorted(info["tiles"])),
                    "granule_ids": " | ".join(info["granules"])
                })
        except Exception as e:
            print(f"Error scanning {site_name} for season {start_date}: {e}")

# =======================================================
# 4. SAVE CHUNK TO CSV
# =======================================================
if inventory_rows:
    df = pd.DataFrame(inventory_rows)
    df.to_csv(out_csv, index=False)
    print(f"✅ Chunk {args.start}-{end_idx} complete! Saved to {out_csv}")
else:
    print(f"⚠️ No records found for chunk {args.start}-{end_idx}.")