#!/usr/bin/env python3
"""
add_terrain_to_chips.py
=======================
Add terrain derivatives (slope, aspect as northness/eastness) to the per-chip
Zarr SWE dataset, alongside the existing `elevation` layer.

Design (matches how elevation/HLS are handled in create_zarr_chips_swe_prithvi_v3.py):
  * Slope and aspect are computed on the FULL watershed DEM (not the 224x224 chip),
    so there are no edge artifacts at chip borders.
  * Aspect is circular (359 deg ~ 1 deg), so we never store the raw angle. We store
    northness = cos(aspect) and eastness = sin(aspect), each in [-1, 1], which are
    safe to bilinearly resample. Flat cells -> 0.
  * The full-DEM terrain layers are then reprojected onto each chip's stored lat/lon
    (EPSG:4326) grid, exactly like `elevation`, and written as static arrays:
        slope             (224, 224)  degrees
        aspect_northness  (224, 224)  cos(aspect), [-1, 1]
        aspect_eastness   (224, 224)  sin(aspect), [-1, 1]

The per-watershed DEM is the same file the pipeline reads: {watershed}_dem_30m.tif,
searched in the --dem-dir(s) (pass the Colorado and California dem_products dirs; the
script uses whichever contains the watershed's DEM).

    pip install rasterio zarr numpy
    python add_terrain_to_chips.py \
        --zarr-dir output_zarr_chips_new/train \
        --dem-dir .../climate/PRISM/dem_products_colorado \
        --dem-dir .../climate/PRISM/dem_products_california
    # single store / dry run:
    python add_terrain_to_chips.py --zarr output_zarr_chips_new/train/Conejos_watershed.zarr \
        --dem-dir ... --dry-run
"""

import os
import glob
import argparse
import numpy as np

_BASE = "/home/mghaziza/JupyterLinks/projects/hydro-proc/mahya/Data/snow"


def get_args():
    p = argparse.ArgumentParser(description="Add slope + aspect (north/east) to chip zarrs.")
    g = p.add_mutually_exclusive_group(required=False)
    g.add_argument("--zarr-dir", default=f"{_BASE}/output_zarr_chips_new/train",
                   help="dir of *_watershed.zarr (default: train; pass val/test too)")
    g.add_argument("--zarr", help="single <name>_watershed.zarr")
    p.add_argument("--watershed", default=None)
    p.add_argument("--dem-dir", action="append", default=None,
                   help="dir with {watershed}_dem_30m.tif; repeatable (CO and CA)")
    p.add_argument("--overwrite", action="store_true")
    p.add_argument("--dry-run", action="store_true")
    return p.parse_args()


def find_dem(dem_dirs, watershed):
    for d in dem_dirs:
        p = os.path.join(d, f"{watershed}_dem_30m.tif")
        if os.path.exists(p):
            return p
    # case-insensitive fallback
    for d in dem_dirs:
        if not os.path.isdir(d):
            continue
        for f in os.listdir(d):
            fl = f.lower()
            if fl.startswith(watershed.lower()) and fl.endswith("_dem_30m.tif"):
                return os.path.join(d, f)
    return None


def compute_terrain(dem, px, py):
    """Horn-style slope & aspect from a 2D DEM. px,py = pixel size (metres).
    Returns slope(deg), northness, eastness, all same shape as dem."""
    dem = dem.astype("float64")
    # gradient: np.gradient returns d/d(row)=y then d/d(col)=x
    dzdy, dzdx = np.gradient(dem, py, px)
    mag = np.sqrt(dzdx ** 2 + dzdy ** 2)
    slope = np.degrees(np.arctan(mag))
    # aspect: 0 deg = North, increasing clockwise
    aspect = (90.0 - np.degrees(np.arctan2(dzdy, -dzdx))) % 360.0
    ar = np.radians(aspect)
    north = np.cos(ar)
    east = np.sin(ar)
    flat = mag == 0
    north[flat] = 0.0
    east[flat] = 0.0
    return (slope.astype("float32"), north.astype("float32"), east.astype("float32"))


def reproject_array_to_chip(arr, src_transform, src_crs, lat, lon, chip_size):
    """Reproject a full-DEM array onto a chip's lat/lon (EPSG:4326) grid."""
    import rasterio
    from rasterio.crs import CRS
    from rasterio.warp import reproject, Resampling
    from rasterio.transform import from_bounds as transform_from_bounds
    left, bottom, right, top = (float(lon.min()), float(lat.min()),
                                float(lon.max()), float(lat.max()))
    dst_transform = transform_from_bounds(left, bottom, right, top, chip_size, chip_size)
    dst = np.full((chip_size, chip_size), np.nan, dtype="float32")
    reproject(source=arr, destination=dst,
              src_transform=src_transform, src_crs=src_crs,
              dst_transform=dst_transform, dst_crs=CRS.from_epsg(4326),
              src_nodata=np.nan, dst_nodata=np.nan,
              resampling=Resampling.bilinear)
    return dst


def process(zpath, dem_dirs, args):
    import zarr
    import rasterio
    name = os.path.basename(zpath).replace("_watershed.zarr", "")
    do_write = not args.dry_run
    zs = zarr.open(zpath, mode="r+" if do_write else "r")
    if zs.attrs.get("terrain_derivatives_added", False) and not args.overwrite and do_write:
        print(f"[{name}] terrain already added; skip (use --overwrite)."); return

    dem_path = find_dem(dem_dirs, name)
    if dem_path is None:
        print(f"[{name}] DEM {name}_dem_30m.tif not found in {dem_dirs}; skip."); return

    with rasterio.open(dem_path) as src:
        dem = src.read(1).astype("float32")
        if src.nodata is not None:
            dem[dem == src.nodata] = np.nan
        px = abs(src.transform.a); py = abs(src.transform.e)
        dem_transform = src.transform; dem_crs = src.crs
    slope, north, east = compute_terrain(np.nan_to_num(dem, nan=np.nanmean(dem)), px, py)

    n_chips = int(zs.attrs["n_chips"]); chip_size = int(zs.attrs["chip_size"])
    print(f"[{name}] DEM {os.path.basename(dem_path)} CRS={dem_crs} px={px:.1f}m "
          f"chips={n_chips} slope[{np.nanmin(slope):.1f},{np.nanmax(slope):.1f}]")
    if args.dry_run:
        return

    for ci in range(n_chips):
        cg = zs[f"chip_{ci}"]
        lat = cg["lat"][:]; lon = cg["lon"][:]
        for base, arr in (("slope", slope), ("aspect_northness", north),
                          ("aspect_eastness", east)):
            out = reproject_array_to_chip(arr, dem_transform, dem_crs,
                                          lat, lon, chip_size)
            if base in cg:
                del cg[base]
            a = cg.create_dataset(base, shape=(chip_size, chip_size),
                                  chunks=(chip_size, chip_size),
                                  dtype="float32", fill_value=np.nan)
            a[:] = out
            a.attrs["units"] = ("degrees" if base == "slope" else "cos/sin(aspect), [-1,1]")
            a.attrs["source"] = f"3DEP DEM derivative ({os.path.basename(dem_path)})"
        if (ci + 1) % 10 == 0:
            print(f"    [{name}] {ci+1}/{n_chips}")

    zs.attrs["terrain_derivatives_added"] = True
    zs.attrs["terrain_params"] = {
        "layers": ["slope", "aspect_northness", "aspect_eastness"],
        "method": "Horn gradient on full DEM (metre spacing); "
                  "slope=atan(|grad|); north=cos(aspect), east=sin(aspect); flat->0; "
                  "reprojected bilinear onto chip 4326 grid",
        "dem": os.path.basename(dem_path),
    }
    print(f"[{name}] terrain added.")


def main():
    args = get_args()
    dem_dirs = args.dem_dir or [
        f"{_BASE}/climate/PRISM/dem_products_colorado",
        f"{_BASE}/climate/PRISM/dem_products_california",
    ]
    if args.zarr:
        zpaths = [args.zarr]
    else:
        zpaths = sorted(glob.glob(os.path.join(args.zarr_dir, "*_watershed.zarr")))
        if args.watershed:
            zpaths = [z for z in zpaths
                      if os.path.basename(z).replace("_watershed.zarr", "") == args.watershed]
    if not zpaths:
        print("No zarr stores found."); return
    for zp in zpaths:
        try:
            process(zp, dem_dirs, args)
        except Exception as e:
            import traceback
            print(f"[{zp}] FAILED: {type(e).__name__}: {e}")
            traceback.print_exc()


if __name__ == "__main__":
    main()