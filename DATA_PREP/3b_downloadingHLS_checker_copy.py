import os
import argparse
import geopandas as gpd
import earthaccess
import pandas as pd
import warnings

warnings.filterwarnings('ignore')

# =======================================================
# 1. PARSE ARGUMENTS FOR CHUNKING (PARALLELIZATION)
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

required_bands = ['.B02.tif', '.B03.tif', '.B04.tif', '.B05.tif', '.B06.tif', '.B11.tif', '.Fmask.tif']
seasons = [
    ("2017-10-01", "2018-05-31"), ("2018-10-01", "2019-05-31"), ("2019-10-01", "2020-05-31"),
    ("2020-10-01", "2021-05-31"), ("2021-10-01", "2022-05-31"), ("2022-10-01", "2023-05-31"),
    ("2023-10-01", "2024-05-31"),
]

# =======================================================
# 3. LOGIN TO NASA EARTHDATA (Needed to know what should exist)
# =======================================================
print(f"[{args.start}-{args.end}] Logging into NASA Earthdata...")
earthaccess.login(persist=True)

# =======================================================
# 4. READ SNOTEL LOCATIONS AND PROCESS CHUNK
# =======================================================
gdf = gpd.read_file(f"zip://{zip_path}")
total_stations = len(gdf)

# Subset the dataframe based on the arguments
end_idx = args.end if args.end is not None else total_stations
gdf = gdf.iloc[args.start:end_idx]

print(f"Worker checking stations {args.start} to {end_idx} (Total: {len(gdf)}).")

missing_records = []

for idx, row in gdf.iterrows():
    site_name = row['name']
    bbox_4326 = row.geometry.bounds 
    
    print(f"\n[Station {idx}/{total_stations}] Verifying {site_name}...")
    
    for start_date, end_date in seasons:
        try:
            # Ask Earthdata what granules SHOULD be here
            results = earthaccess.search_data(
                short_name=['HLSS30', 'HLSL30'], 
                bounding_box=bbox_4326, 
                temporal=(start_date, end_date)
            )
            
            expected_count = 0
            found_count = 0
            
            for granule in results:
                for link in granule.data_links():
                    # Only check the bands we care about
                    if not any(link.endswith(b) for b in required_bands):
                        continue
                        
                    expected_count += 1
                    filename = link.split('/')[-1]
                    local_path = os.path.join(out_hls_dir, filename)
                    
                    # Check if file exists AND is larger than 1KB (meaning it's not a broken empty shell)
                    if os.path.exists(local_path) and os.path.getsize(local_path) > 1024:
                        found_count += 1
                    else:
                        missing_records.append({
                            'station': site_name,
                            'season': f"{start_date}_{end_date}",
                            'missing_file': filename,
                            'download_link': link
                        })
                            
            print(f"  -> {start_date[:4]}-{end_date[:4]}: Found {found_count}/{expected_count} expected files.")
            
        except Exception as e:
            print(f"     Error checking season {start_date}: {e}")

# =======================================================
# 5. SAVE REPORT
# =======================================================
if missing_records:
    df_missing = pd.DataFrame(missing_records)
    # Save a CSV specific to this chunk so they don't overwrite each other
    out_csv = f"missing_hls_report_{args.start}_to_{end_idx}.csv"
    df_missing.to_csv(out_csv, index=False)
    print(f"\nWorker [{args.start}-{args.end}] Complete! Found missing files. Report saved to {out_csv}")
else:
    print(f"\nWorker [{args.start}-{args.end}] Complete! All expected files are perfectly intact.")