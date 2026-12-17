#!/usr/bin/env python3
"""
Written by Mahya
Copy and pasted from Catherine 
Complete Pipeline for Creating ML-Ready Zarr Chips from LiDAR SWE Data
v3: NDSI-based, fixed melt window, full melt-season HLS storage

Pipeline stages:
  Stage 1: SWE + Elevation chips (from LiDAR)
  Stage 2: HLS satellite composites at SWE date (day0-day4 progressive windows)
  Stage 3: Melt-season HLS + NDSI (all clear-sky scenes, SWE date → July 31)
  Stage 4: Climate time series (forward: Oct1→SWE, backward: SWE→Jul31 fixed)

Changes from v2:
  - NDSI used directly instead of fSCA (no Salomonson & Appel regression)
  - Backward climate uses FIXED July 31 end date (no snow-off dependency)
  - Full 6-band HLS + NDSI stored per clear-sky scene during melt season
  - DOY stored per melt scene (model learns temporal spacing)
  - Snow-off detection removed from core pipeline (optional post-hoc)
  - Pipeline no longer depends on any NDSI/fSCA threshold
  - All HLS bands stored as raw DN (no 0.0001 scaling) — normalization
    happens downstream in the dataloader
  - NDSI computed from raw DN (scale factor cancels in the ratio)
  - MAX_MELT_SCENES determined dynamically per watershed via discovery pass

Rationale (from team discussion):
  - Catherine/Carrie: Use NDSI directly since canopy is a separate input;
    avoids justifying MODIS-calibrated fSCA coefficients on Landsat/Sentinel-2
  - Fixed July 31 avoids circular dependency on snow-off threshold
  - Model learns snow disappearance timing from raw NDSI + HLS bands
  - SWIR captures snow wetness/grain size; NIR tracks vegetation greenup
  - Raw DN stored consistently across Stage 2 and Stage 3; all normalization
    deferred to the dataloader where it belongs

Usage:
    python create_zarr_chips_swe_prithvi_v3.py
    python create_zarr_chips_swe_prithvi_v3.py SacramentoMcCloud MiddlePit Mono
"""

'''
Catherine changes from 
create_zarr_chips_swe_prithvi_v3_FIXED.py 


'''

import numpy as np
import rasterio
from rasterio.windows import Window, from_bounds
from rasterio.warp import transform_bounds
import zarr
from pathlib import Path
from typing import List, Tuple, Dict, Optional
from datetime import datetime, timedelta
import glob
import os
import re
import json
import shutil
from collections import defaultdict
from tqdm import tqdm
import logging
import traceback
from pyproj import Transformer
from rasterio.crs import CRS
import sys
from scipy.ndimage import zoom
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

#### need to the proj fix ### 

import os
os.environ.pop('PROJ_LIB', None)
os.environ.pop('PROJ_DATA', None)


# =============================================================================
# SHARED UTILITY FUNCTIONS
# =============================================================================

def parse_hls_filename(filepath: str) -> Optional[dict]:
    """Parse HLS v2.0 filename → metadata dict."""
    basename = os.path.basename(filepath)
    parts = basename.split('.')
    if len(parts) < 7 or parts[0] != 'HLS':
        return None
    sensor = parts[1]
    tile_id = parts[2]
    dt_tag = parts[3]
    m = re.match(r'^(\d{4})(\d{3})T', dt_tag)
    if not m:
        return None
    year = int(m.group(1))
    doy = int(m.group(2))
    dt = datetime(year, 1, 1) + timedelta(days=doy - 1)
    band = parts[-1].replace('.tif', '')
    return dict(sensor=sensor, tile_id=tile_id, datetime_tag=dt_tag,
                date=dt, doy=doy, year=year, band=band)


def decode_fmask(fmask_data: np.ndarray) -> np.ndarray:
    """
    Decode HLS v2.0 Fmask → boolean clear-sky mask.
    Masks: cloud (bit1), adjacent (bit2), shadow (bit3), water (bit5).
    Snow/ice (bit4) is NOT masked — we need to see the snow.
    """
    fmask_data = np.asarray(fmask_data, dtype=np.float32)
    fmask_data = fmask_data.copy()
    fmask_data[fmask_data == -9999] = np.nan
    qa_valid = np.isfinite(fmask_data)
    # Cast only the valid (finite) elements to uint8 -> no NaN-cast warning.
    qa_int = np.zeros(fmask_data.shape, dtype=np.uint8)
    qa_int[qa_valid] = fmask_data[qa_valid].astype(np.uint8)
    cloud = qa_valid & ((qa_int & (1 << 1)) > 0)
    adjacent = qa_valid & ((qa_int & (1 << 2)) > 0)
    shadow = qa_valid & ((qa_int & (1 << 3)) > 0)
    water = qa_valid & ((qa_int & (1 << 5)) > 0)
    # HLS v2 Fmask: bit0 is cirrus/reserved (unused), bits6-7 aerosol level.
    # snow/ice (bit4) is intentionally KEPT (needed for the SWE task).
    clear = qa_valid & ~cloud & ~adjacent & ~shadow & ~water
    return clear


def compute_ndsi(green: np.ndarray, swir1: np.ndarray) -> np.ndarray:
    """
    Compute Normalized Difference Snow Index from raw DN values.

    NDSI = (Green - SWIR1) / (Green + SWIR1)

    The 0.0001 reflectance scale factor cancels in the ratio, so NDSI
    from raw DN is mathematically identical to NDSI from reflectance.
    All normalization is deferred to the dataloader.

    Range: -1 to 1 (snow typically > 0.4, per Hall et al. 2002)
    """
    denom = green + swir1
    valid = (denom != 0) & np.isfinite(green) & np.isfinite(swir1)
    ndsi = np.full_like(green, np.nan)
    ndsi[valid] = (green[valid] - swir1[valid]) / denom[valid]
    ndsi = np.clip(ndsi, -1.0, 1.0)
    ndsi[~valid] = np.nan
    return ndsi


def resample_to_chip(data: np.ndarray, chip_size: int,
                     is_categorical: bool = False) -> np.ndarray:
    """
    Resample data to chip_size × chip_size.
    Categorical data (Fmask) uses nearest-neighbor (order=0).
    Continuous data uses bilinear (order=1).
    """
    if data.shape == (chip_size, chip_size):
        return data
    order = 0 if is_categorical else 1
    return zoom(data, (chip_size / data.shape[0], chip_size / data.shape[1]),
                order=order).astype(data.dtype)


# =============================================================================
# STAGE 1: SWE CHIP PREPARATOR
# =============================================================================

class SWEChipPreparator:
    """Prepare LiDAR SWE data as 224x224 chips in zarr format."""

    def __init__(self, chip_size: int = 224, stride: int = None,
                 min_valid_ratio: float = 0.1):
        self.chip_size = chip_size
        self.stride = stride or chip_size
        self.min_valid_ratio = min_valid_ratio

    def extract_watershed_from_filename(self, filename: str) -> str:
        basename = os.path.basename(filename)
        match = re.match(r'^([^_]+(?:_[^_\d][^_]*)*?)_\d{8}_', basename)
        if match:
            return match.group(1)
        match = re.match(r'^([^_]+)_\d{8}_', basename)
        if match:
            return match.group(1)
        return None

    def extract_date_from_filename(self, filename: str) -> str:
        match = re.search(r'_(\d{8})_', filename)
        return match.group(1) if match else None

    def get_watershed_files(self, aligned_dir: str) -> Dict[str, List[str]]:
        pattern = os.path.join(aligned_dir, "*_aligned_30m.tif")
        all_files = glob.glob(pattern)
        watersheds = defaultdict(list)
        for filepath in all_files:
            ws = self.extract_watershed_from_filename(filepath)
            if ws:
                watersheds[ws].append(filepath)
        for ws in watersheds:
            watersheds[ws].sort(key=lambda f: self.extract_date_from_filename(f) or '')
        return dict(watersheds)

    def create_latlon_grids(self, src, window: Window) -> Tuple[np.ndarray, np.ndarray]:
        wt = src.window_transform(window)
        rows, cols = np.meshgrid(np.arange(window.height),
                                 np.arange(window.width), indexing='ij')
        xs, ys = rasterio.transform.xy(wt, rows.ravel(), cols.ravel())
        xs = np.array(xs).reshape(window.height, window.width)
        ys = np.array(ys).reshape(window.height, window.width)
        if src.crs is not None and src.crs != 'EPSG:4326':
            transformer = Transformer.from_crs(src.crs, 'EPSG:4326', always_xy=True)
            lons, lats = transformer.transform(xs.ravel(), ys.ravel())
            lons = np.array(lons).reshape(window.height, window.width)
            lats = np.array(lats).reshape(window.height, window.width)
        else:
            lons, lats = xs, ys
        return lats.astype('float32'), lons.astype('float32')

    def identify_valid_chip_locations(self, tif_path: str) -> List[Dict]:
        valid_chips = []
        with rasterio.open(tif_path) as src:
            data = src.read(1)
            valid_mask = (~np.isnan(data) & (data != src.nodata)) \
                if src.nodata is not None else ~np.isnan(data)
            rows, cols = np.where(valid_mask)
            if len(rows) == 0:
                return valid_chips
            min_row, max_row = rows.min(), rows.max()
            min_col, max_col = cols.min(), cols.max()
            chip_idx = 0
            for row in range(min_row, max_row - self.chip_size + 1, self.stride):
                for col in range(min_col, max_col - self.chip_size + 1, self.stride):
                    window = Window(col, row, self.chip_size, self.chip_size)
                    chip_data = src.read(1, window=window)
                    chip_mask = (~np.isnan(chip_data) & (chip_data != src.nodata)) \
                        if src.nodata is not None else ~np.isnan(chip_data)
                    valid_ratio = chip_mask.sum() / (self.chip_size ** 2)
                    if valid_ratio < self.min_valid_ratio:
                        continue
                    lats, lons = self.create_latlon_grids(src, window)
                    bounds = src.window_bounds(window)
                    valid_chips.append({
                        'chip_id': chip_idx, 'row': int(row), 'col': int(col),
                        'window': window, 'bounds': bounds,
                        'valid_ratio': float(valid_ratio),
                        'transform': src.window_transform(window).to_gdal(),
                        'lat': lats, 'lon': lons,
                    })
                    chip_idx += 1
        return valid_chips

    def read_elevation_chip(self, dem_path, window, ref_crs, ref_transform):
        try:
            with rasterio.open(dem_path) as dem_src:
                if dem_src.crs == ref_crs:
                    dem_data = dem_src.read(1, window=window).astype('float32')
                    if dem_src.nodata is not None:
                        dem_data[dem_data == dem_src.nodata] = np.nan
                    return dem_data
                else:
                    bounds = rasterio.windows.bounds(window, ref_transform)
                    dem_bounds = transform_bounds(ref_crs, dem_src.crs, *bounds)
                    dw = from_bounds(*dem_bounds, transform=dem_src.transform)
                    dw = dw.round_offsets().round_lengths()
                    r0 = max(0, int(dw.row_off))
                    c0 = max(0, int(dw.col_off))
                    h = min(int(dw.height), dem_src.height - r0)
                    w = min(int(dw.width), dem_src.width - c0)
                    if h <= 0 or w <= 0:
                        return np.full((self.chip_size, self.chip_size),
                                       np.nan, dtype='float32')
                    dem_data = dem_src.read(1, window=Window(c0, r0, w, h)).astype('float32')
                    if dem_src.nodata is not None:
                        dem_data[dem_data == dem_src.nodata] = np.nan
                    dem_data = resample_to_chip(dem_data, self.chip_size,
                                               is_categorical=False)
                    return dem_data.astype('float32')
        except Exception as e:
            print(f"  Warning: Could not read elevation: {e}")
            return np.full((self.chip_size, self.chip_size), np.nan, dtype='float32')

    def find_dem_file(self, elevation_dir, watershed_name):
        dem_path = os.path.join(elevation_dir, f"{watershed_name}_dem_30m.tif")
        if os.path.exists(dem_path):
            return dem_path
        for f in os.listdir(elevation_dir):
            if f.lower() == f"{watershed_name.lower()}_dem_30m.tif":
                return os.path.join(elevation_dir, f)
        return None

    def process_watershed(self, tif_files, output_zarr, elevation_dir=None):
        if not tif_files:
            raise ValueError("No TIFF files provided")
        file_dates = []
        for f in tif_files:
            ds = self.extract_date_from_filename(f)
            if ds:
                file_dates.append((f, datetime.strptime(ds, '%Y%m%d')))
        if not file_dates:
            raise ValueError("No valid dates found")
        file_dates.sort(key=lambda x: x[1])
        n_timesteps = len(file_dates)
        years = np.array([d.year for _, d in file_dates], dtype='int16')
        doys = np.array([d.timetuple().tm_yday for _, d in file_dates], dtype='int16')

        print(f"Identifying valid chip locations from "
              f"{os.path.basename(file_dates[0][0])}...")
        valid_chip_locations = self.identify_valid_chip_locations(file_dates[0][0])
        n_chips = len(valid_chip_locations)
        if n_chips == 0:
            raise ValueError("No valid chips found")
        print(f"Found {n_chips} valid chips")

        watershed_name = self.extract_watershed_from_filename(tif_files[0])
        dem_path = None
        has_elevation = False
        if elevation_dir:
            dem_path = self.find_dem_file(elevation_dir, watershed_name)
            has_elevation = dem_path is not None
            if has_elevation:
                print(f"Found elevation: {os.path.basename(dem_path)}")

        with rasterio.open(file_dates[0][0]) as ref_src:
            ref_crs, ref_transform = ref_src.crs, ref_src.transform

        store = zarr.DirectoryStore(output_zarr)
        root = zarr.group(store=store, overwrite=True)

        for ci in valid_chip_locations:
            cid = ci['chip_id']
            cg = root.create_group(f'chip_{cid}')
            cg.create_dataset('swe',
                shape=(n_timesteps, self.chip_size, self.chip_size),
                chunks=(1, self.chip_size, self.chip_size),
                dtype='float32', fill_value=np.nan)
            cg.create_dataset('mask',
                shape=(n_timesteps, self.chip_size, self.chip_size),
                chunks=(1, self.chip_size, self.chip_size), dtype='bool')
            cg.array('lat', ci['lat'],
                     chunks=(self.chip_size, self.chip_size), dtype='float32')
            cg.array('lon', ci['lon'],
                     chunks=(self.chip_size, self.chip_size), dtype='float32')
            cg.array('year', years, chunks=(n_timesteps,), dtype='int16')
            cg.array('doy', doys, chunks=(n_timesteps,), dtype='int16')
            if has_elevation and dem_path:
                elev = self.read_elevation_chip(dem_path, ci['window'],
                                               ref_crs, ref_transform)
                cg.array('elevation', elev,
                         chunks=(self.chip_size, self.chip_size), dtype='float32')
                cg['elevation'].attrs['units'] = 'meters'
            cg.attrs['chip_id'] = cid
            cg.attrs['bounds'] = ci['bounds']
            cg.attrs['row'] = ci['row']
            cg.attrs['col'] = ci['col']
            cg.attrs['transform'] = ci['transform']
            cg.attrs['valid_ratio'] = ci['valid_ratio']

        for ti, (tif_path, date) in enumerate(file_dates):
            print(f"  Timestep {ti+1}/{n_timesteps}: {date.strftime('%Y-%m-%d')}")
            with rasterio.open(tif_path) as src:
                for ci in valid_chip_locations:
                    fill_val = src.nodata if src.nodata is not None else np.nan
                    cd = src.read(1, window=ci['window'],
                                  boundless=True, fill_value=fill_val)
                    if cd.shape != (self.chip_size, self.chip_size):
                        padded = np.full((self.chip_size, self.chip_size),
                                        np.nan, dtype='float32')
                        h = min(cd.shape[0], self.chip_size)
                        w = min(cd.shape[1], self.chip_size)
                        padded[:h, :w] = cd[:h, :w]
                        cd = padded
                    cm = (~np.isnan(cd) & (cd != src.nodata)) \
                        if src.nodata is not None else ~np.isnan(cd)
                    cg = root[f'chip_{ci["chip_id"]}']
                    cg['swe'][ti] = cd
                    cg['mask'][ti] = cm

        root.attrs['watershed'] = watershed_name
        root.attrs['n_chips'] = n_chips
        root.attrs['n_timesteps'] = n_timesteps
        root.attrs['chip_size'] = self.chip_size
        root.attrs['stride'] = self.stride
        root.attrs['dates'] = [d.strftime('%Y-%m-%d') for _, d in file_dates]
        root.attrs['swe_processed'] = True
        root.attrs['has_elevation'] = has_elevation
        print(f"✓ Created: {output_zarr} ({n_chips} chips, {n_timesteps} timesteps)")
        return output_zarr

    def process_all_watersheds(self, aligned_dir, output_base_dir,
                               watershed_names=None, elevation_dir=None):
        os.makedirs(output_base_dir, exist_ok=True)
        wf = self.get_watershed_files(aligned_dir)
        if not wf:
            print(f"No watersheds found in {aligned_dir}")
            return
        if watershed_names:
            wf = {k: v for k, v in wf.items() if k in watershed_names}
        print("=" * 80)
        print(f"STAGE 1: SWE CHIP PREPARATION — {len(wf)} watersheds")
        print("=" * 80)
        for ws, files in wf.items():
            output_zarr = os.path.join(output_base_dir, f"{ws}_watershed.zarr")
            if os.path.exists(output_zarr):
                try:
                    zs = zarr.open(output_zarr, mode='r')
                    if zs.attrs.get('swe_processed', False):
                        print(f"✓ Already processed: {ws}")
                        continue
                except:
                    pass
            try:
                self.process_watershed(files, output_zarr,
                                       elevation_dir=elevation_dir)
            except Exception as e:
                print(f"✗ Failed {ws}: {e}")
                traceback.print_exc()


# =============================================================================
# CHECKPOINT MANAGER
# =============================================================================

class CheckpointManager:
    def __init__(self, checkpoint_dir: str):
        self.checkpoint_dir = Path(checkpoint_dir)
        self.checkpoint_dir.mkdir(exist_ok=True, parents=True)

    def get_checkpoint_path(self, ws, stage):
        return self.checkpoint_dir / f"{ws}_{stage}_checkpoint.json"

    def load_checkpoint(self, ws, stage):
        p = self.get_checkpoint_path(ws, stage)
        if p.exists():
            try:
                with open(p) as f:
                    return json.load(f)
            except:
                return {}
        return {}

    def save_checkpoint(self, ws, stage, data):
        try:
            with open(self.get_checkpoint_path(ws, stage), 'w') as f:
                json.dump(data, f, indent=2)
        except Exception as e:
            print(f"Warning: checkpoint save failed: {e}")

    def clear_checkpoint(self, ws, stage):
        p = self.get_checkpoint_path(ws, stage)
        if p.exists():
            p.unlink()

    def get_completed_chips(self, ws, stage):
        return self.load_checkpoint(ws, stage).get('completed_chips', [])

    def mark_chip_complete(self, ws, stage, chip_idx):
        cp = self.load_checkpoint(ws, stage)
        done = cp.get('completed_chips', [])
        if chip_idx not in done:
            done.append(chip_idx)
            done.sort()
        cp['completed_chips'] = done
        cp['last_updated'] = datetime.now().isoformat()
        self.save_checkpoint(ws, stage, cp)


# =============================================================================
# NLCD CANOPY + WATER MASK LOADER
# =============================================================================

class NLCDLoader:
    """
    Load NLCD data for:
      1. Tree Canopy Cover → stored as separate model input
      2. Water body mask → static mask to exclude lakes/glacial ice
    """

    FOREST_CANOPY = {41: 0.55, 42: 0.70, 43: 0.60}
    MAX_CANOPY_FRAC = 0.90
    WATER_ICE_CLASSES = {11, 12}

    @classmethod
    def load_for_chip(cls, nlcd_tcc_dir, nlcd_lc_dir, lat_grid, lon_grid,
                      target_year, chip_size, logger=None):
        """
        Load canopy fraction AND water/ice mask for a chip footprint.

        Returns:
            canopy_frac: [H,W] float32, tree canopy fraction 0-0.9
            water_ice_mask: [H,W] bool, True = permanent water or glacial ice
            source: str describing data source
        """
        H, W = chip_size, chip_size
        canopy = np.zeros((H, W), dtype=np.float32)
        water_ice = np.zeros((H, W), dtype=bool)
        source = "none"

        for nlcd_dir, is_tcc in [(nlcd_tcc_dir, True), (nlcd_lc_dir, False)]:
            if not nlcd_dir or not os.path.isdir(nlcd_dir):
                continue

            years = []
            for entry in sorted(os.listdir(nlcd_dir)):
                if os.path.isdir(os.path.join(nlcd_dir, entry)):
                    try:
                        years.append(int(entry))
                    except ValueError:
                        pass
            if not years:
                continue
            best_year = min(years, key=lambda y: abs(y - target_year))
            yd = os.path.join(nlcd_dir, str(best_year))

            for tif_name in sorted(os.listdir(yd)):
                if not tif_name.endswith('.tif'):
                    continue
                tif_path = os.path.join(yd, tif_name)
                try:
                    with rasterio.open(tif_path) as src:
                        nlcd_crs = src.crs
                        nlcd_transform = src.transform
                        nlcd_bounds = src.bounds

                        if nlcd_crs != CRS.from_epsg(4326):
                            t = Transformer.from_crs('EPSG:4326', nlcd_crs,
                                                     always_xy=True)
                            xs, ys = t.transform(lon_grid.ravel(),
                                                 lat_grid.ravel())
                        else:
                            xs = lon_grid.ravel().astype(np.float64)
                            ys = lat_grid.ravel().astype(np.float64)
                        xs, ys = np.array(xs), np.array(ys)

                        in_bounds = (
                            (xs >= nlcd_bounds.left) & (xs <= nlcd_bounds.right) &
                            (ys >= nlcd_bounds.bottom) & (ys <= nlcd_bounds.top))
                        if not np.any(in_bounds):
                            continue

                        eps = 0.5
                        xs_c = np.clip(xs, nlcd_bounds.left + eps,
                                       nlcd_bounds.right - eps)
                        ys_c = np.clip(ys, nlcd_bounds.bottom + eps,
                                       nlcd_bounds.top - eps)

                        inv = ~nlcd_transform
                        c_arr, r_arr = inv * (xs_c, ys_c)
                        r_arr = np.clip(r_arr.astype(int), 0, src.height - 1)
                        c_arr = np.clip(c_arr.astype(int), 0, src.width - 1)

                        nlcd_data = src.read(1)
                        sampled = nlcd_data[r_arr, c_arr].reshape(H, W).astype(
                            np.float32)
                        ib = in_bounds.reshape(H, W)

                        if is_tcc:
                            valid = (sampled >= 0) & (sampled <= 100)
                            canopy = np.where(valid & ib, sampled / 100.0, canopy)
                            source = f"TCC_{best_year}"
                        else:
                            for lc_cls, frac in cls.FOREST_CANOPY.items():
                                mask = (sampled == lc_cls) & ib
                                canopy[mask] = frac
                            for wic in cls.WATER_ICE_CLASSES:
                                water_ice |= (sampled.astype(int) == wic) & ib
                            if source == "none":
                                source = f"LC_est_{best_year}"

                        canopy = np.clip(canopy, 0.0, cls.MAX_CANOPY_FRAC)

                        if np.any(canopy > 0) or np.any(water_ice):
                            if is_tcc and nlcd_lc_dir and os.path.isdir(nlcd_lc_dir):
                                water_ice = cls._load_water_mask_only(
                                    nlcd_lc_dir, lat_grid, lon_grid,
                                    target_year, chip_size, logger)
                            return canopy, water_ice, source

                except Exception as e:
                    if logger:
                        logger.debug(f"NLCD read error {tif_name}: {e}")
                    continue

            if np.any(canopy > 0):
                return np.clip(canopy, 0.0, cls.MAX_CANOPY_FRAC), water_ice, source

        return canopy, water_ice, source

    @classmethod
    def _load_water_mask_only(cls, nlcd_lc_dir, lat_grid, lon_grid,
                               target_year, chip_size, logger=None):
        """Load just the water/ice mask from NLCD Land Cover."""
        H, W = chip_size, chip_size
        water_ice = np.zeros((H, W), dtype=bool)

        if not nlcd_lc_dir or not os.path.isdir(nlcd_lc_dir):
            return water_ice

        years = []
        for entry in sorted(os.listdir(nlcd_lc_dir)):
            if os.path.isdir(os.path.join(nlcd_lc_dir, entry)):
                try:
                    years.append(int(entry))
                except ValueError:
                    pass
        if not years:
            return water_ice

        best_year = min(years, key=lambda y: abs(y - target_year))
        yd = os.path.join(nlcd_lc_dir, str(best_year))

        for tif_name in sorted(os.listdir(yd)):
            if not tif_name.endswith('.tif'):
                continue
            try:
                with rasterio.open(os.path.join(yd, tif_name)) as src:
                    nlcd_crs = src.crs
                    nlcd_bounds = src.bounds
                    if nlcd_crs != CRS.from_epsg(4326):
                        t = Transformer.from_crs('EPSG:4326', nlcd_crs,
                                                 always_xy=True)
                        xs, ys = t.transform(lon_grid.ravel(), lat_grid.ravel())
                    else:
                        xs = lon_grid.ravel().astype(np.float64)
                        ys = lat_grid.ravel().astype(np.float64)
                    xs, ys = np.array(xs), np.array(ys)
                    in_bounds = (
                        (xs >= nlcd_bounds.left) & (xs <= nlcd_bounds.right) &
                        (ys >= nlcd_bounds.bottom) & (ys <= nlcd_bounds.top))
                    if not np.any(in_bounds):
                        continue
                    eps = 0.5
                    xs_c = np.clip(xs, nlcd_bounds.left + eps,
                                   nlcd_bounds.right - eps)
                    ys_c = np.clip(ys, nlcd_bounds.bottom + eps,
                                   nlcd_bounds.top - eps)
                    inv = ~src.transform
                    c_arr, r_arr = inv * (xs_c, ys_c)
                    r_arr = np.clip(r_arr.astype(int), 0, src.height - 1)
                    c_arr = np.clip(c_arr.astype(int), 0, src.width - 1)
                    lc = src.read(1)[r_arr, c_arr].reshape(H, W).astype(int)
                    ib = in_bounds.reshape(H, W)
                    for wic in cls.WATER_ICE_CLASSES:
                        water_ice |= (lc == wic) & ib
                    if np.any(water_ice):
                        return water_ice
            except:
                continue
        return water_ice


# =============================================================================
# SHARED HLS READING UTILITIES
# =============================================================================

class HLSReader:
    """Shared HLS band reading utilities used by multiple stages."""

    HLS_BANDS = ['B02', 'B03', 'B04', 'B05', 'B06', 'B11']
    HLS_BAND_NAMES = ['Blue', 'Green', 'Red', 'NIR', 'SWIR1', 'SWIR2']
    HLS_SCALE = 0.0001  # Kept for reference; NOT applied in storage
    HLS_NODATA = -9999

    @staticmethod
    def read_band_for_chip(hls_file, lat_grid, lon_grid, chip_size=None,
                            is_categorical=False):
        """Sample an HLS band at the EXACT stored SWE pixel centers. Returns DN.

        TRUE PER-PIXEL REGISTRATION: every SWE pixel center (lat_grid[r,c],
        lon_grid[r,c]) is transformed into the HLS source CRS and the HLS raster
        is sampled at that exact fractional pixel position. So output[r,c] is the
        HLS observation at SWE pixel [r,c]'s ground location — no intermediate
        EPSG:4326 destination raster, no assumption that the projected SWE grid
        is a regular north-up lat/lon grid (it isn't, after projection). This
        handles per-row longitude drift / per-column latitude drift / skew that a
        single 4326 affine cannot represent, and it works for tiles in any UTM
        zone because each center is transformed into that tile's CRS individually.

        lat_grid/lon_grid: 224x224 SWE pixel-CENTER arrays stored per chip.
        Spectral bands -> bilinear (order=1); Fmask/categorical -> nearest.

        READ-FAILURE HANDLING: pixels outside the tile become NaN (correct
        no-overlap). A genuine read exception logs to stderr and, if
        HLS_STRICT_READ is set, re-raises rather than silently returning NaN.
        """
        from scipy.ndimage import map_coordinates
        from pyproj import Transformer
        import os as _os, sys as _sys, time as _time
        lat_grid = np.asarray(lat_grid, dtype=np.float64)
        lon_grid = np.asarray(lon_grid, dtype=np.float64)
        n = lat_grid.shape[0]
        if chip_size is None:
            chip_size = n
        # Transient I/O errors (e.g. GPFS read glitches under heavy concurrent
        # load) are retried a few times before giving up. A genuinely bad file
        # fails all attempts and still raises under HLS_STRICT_READ, so real
        # corruption is still caught; only momentary read failures are absorbed.
        _MAX_TRIES = int(_os.environ.get("HLS_READ_RETRIES", "3"))
        _RETRY_WAIT = float(_os.environ.get("HLS_READ_RETRY_WAIT", "1.5"))
        _last_exc = None
        for _attempt in range(1, _MAX_TRIES + 1):
            try:
                with rasterio.open(hls_file) as src:
                    hls_crs = src.crs
                    # SWE pixel centers (lon,lat) -> HLS source CRS ground coords
                    if hls_crs is not None and hls_crs != CRS.from_epsg(4326):
                        tr = Transformer.from_crs("EPSG:4326", hls_crs, always_xy=True)
                        xs, ys = tr.transform(lon_grid.ravel(), lat_grid.ravel())
                    else:
                        xs, ys = lon_grid.ravel(), lat_grid.ravel()
                    # ground coords -> fractional (row,col) in the HLS raster.
                    # ~transform maps (x,y)->(col,row) at pixel EDGES; subtract 0.5 so
                    # integer index == pixel CENTER (map_coordinates convention).
                    inv = ~src.transform
                    cols, rows = inv * (np.asarray(xs), np.asarray(ys))
                    rows = np.asarray(rows, dtype=np.float64) - 0.5
                    cols = np.asarray(cols, dtype=np.float64) - 0.5

                    # I/O OPTIMIZATION: read ONLY the minimal source window the chip
                    # needs, not the whole HLS tile. A 224x224 chip touches a tiny
                    # part of a ~3600x3600 HLS tile; reading the full tile 7x per
                    # scene (6 bands + Fmask) x every chip x every date dominated
                    # runtime. We compute the row/col bounds of the requested samples,
                    # add a 2-px margin for bilinear support, read that window, and
                    # shift the sampling coordinates by the window origin. The sampled
                    # values are IDENTICAL to reading the full tile.
                    finite_rc = np.isfinite(rows) & np.isfinite(cols)
                    if not finite_rc.any():
                        return np.full((chip_size, chip_size), np.nan, dtype='float32')
                    MARGIN = 2
                    r_lo = int(np.floor(np.nanmin(rows))) - MARGIN
                    r_hi = int(np.ceil(np.nanmax(rows))) + MARGIN
                    c_lo = int(np.floor(np.nanmin(cols))) - MARGIN
                    c_hi = int(np.ceil(np.nanmax(cols))) + MARGIN
                    # clip to raster extent
                    r0 = max(0, r_lo); c0 = max(0, c_lo)
                    r1 = min(src.height, r_hi + 1); c1 = min(src.width, c_hi + 1)
                    if r1 <= r0 or c1 <= c0:
                        # requested area is entirely outside the tile
                        return np.full((chip_size, chip_size), np.nan, dtype='float32')
                    win = Window(c0, r0, c1 - c0, r1 - r0)
                    arr = src.read(1, window=win).astype(np.float32)
                    src_nodata = src.nodata if src.nodata is not None else -9999
                    arr[arr == src_nodata] = np.nan
                    arr[arr == -9999] = np.nan
                    # shift sample coords into the window's local frame
                    loc_rows = rows - r0
                    loc_cols = cols - c0
                    coords = np.vstack([loc_rows, loc_cols])
                    if is_categorical:
                        sampled = map_coordinates(np.nan_to_num(arr, nan=0.0), coords,
                                                  order=0, mode='constant', cval=0.0)
                        valid = map_coordinates(np.isfinite(arr).astype(np.float32),
                                                coords, order=0, mode='constant', cval=0.0)
                        out = np.where(valid > 0.5, sampled, np.nan)
                    else:
                        filled = np.nan_to_num(arr, nan=0.0)
                        sampled = map_coordinates(filled, coords, order=1,
                                                  mode='constant', cval=np.nan)
                        validw = map_coordinates(np.isfinite(arr).astype(np.float32),
                                                 coords, order=1, mode='constant', cval=0.0)
                        out = np.where(validw > 0.999, sampled, np.nan)
                    return out.reshape(n, n).astype(np.float32)
            except Exception as e:
                _last_exc = e
                # Retry only transient I/O-type failures; a malformed-file error
                # (not an I/O read failure) won't be helped by retrying, but we
                # still retry generically since RasterioIOError covers both and
                # the extra attempts are cheap relative to losing a 24h run.
                if _attempt < _MAX_TRIES:
                    print(f"[read_band_for_chip] transient read failure "
                          f"(attempt {_attempt}/{_MAX_TRIES}) on {hls_file}: "
                          f"{type(e).__name__}: {e} — retrying in {_RETRY_WAIT}s",
                          file=_sys.stderr)
                    _time.sleep(_RETRY_WAIT)
                    continue
                # all attempts exhausted
                msg = (f"[read_band_for_chip] FAILED to read {hls_file} after "
                       f"{_MAX_TRIES} attempts: "
                       f"{type(e).__name__}: {e}")
                print(msg, file=_sys.stderr)
                if _os.environ.get("HLS_STRICT_READ"):
                    raise RuntimeError(msg) from e
                return np.full((chip_size, chip_size), np.nan, dtype='float32')

    @staticmethod
    def check_spatial_overlap(hls_file, lat_grid, lon_grid):
        """Check if HLS file overlaps with chip and has valid data."""
        try:
            with rasterio.open(hls_file) as src:
                hls_crs = src.crs
                cb = (lon_grid.min(), lat_grid.min(),
                      lon_grid.max(), lat_grid.max())
                if hls_crs != CRS.from_epsg(4326):
                    cb = transform_bounds(CRS.from_epsg(4326), hls_crs, *cb)
                window = from_bounds(*cb, transform=src.transform)
                window = window.round_offsets().round_lengths()
                r0 = max(0, int(window.row_off))
                c0 = max(0, int(window.col_off))
                h = min(int(window.height), src.height - r0)
                w = min(int(window.width), src.width - c0)
                if h <= 0 or w <= 0:
                    return False, 0
                data = src.read(1, window=Window(c0, r0, w, h)).astype(
                    np.float32)
                data[data == -9999] = np.nan
                valid = ~np.isnan(data)
                fmask_file = hls_file.replace('.B02.tif', '.Fmask.tif')
                if os.path.exists(fmask_file):
                    with rasterio.open(fmask_file) as fs:
                        fm = fs.read(1, window=Window(c0, r0, w, h)).astype(
                            np.float32)
                        clear = decode_fmask(fm) & valid
                        return int(np.sum(clear)) > 0, int(np.sum(clear))
                return int(np.sum(valid)) > 0, int(np.sum(valid))
        except:
            return False, 0

    @staticmethod
    def extract_sensor(filename):
        parts = os.path.basename(filename).split('.')
        return parts[1] if len(parts) >= 2 and parts[0] == 'HLS' else None

    @staticmethod
    def extract_tile_id(filepath):
        parts = os.path.basename(filepath).split('.')
        return parts[2] if len(parts) >= 3 else None


# =============================================================================
# STAGE 2: HLS COMPOSITES AT SWE DATE (day0-day4)
# =============================================================================

class HLSChipAdder:
    """
    Add HLS multi-spectral data with progressive temporal windows at SWE date.
    All bands stored as raw DN — no scaling applied.
    """

    TEMPORAL_WINDOWS = [0, 1, 2, 3, 4]

    def __init__(self, log_dir="./logs/hls", checkpoint_dir="./checkpoints/hls"):
        self.log_dir = Path(log_dir)
        self.checkpoint_dir = Path(checkpoint_dir)
        self.log_dir.mkdir(exist_ok=True, parents=True)
        self.checkpoint_dir.mkdir(exist_ok=True, parents=True)
        self.checkpoint_manager = CheckpointManager(checkpoint_dir)
        self.setup_logging()
        self.stats = defaultdict(int)

    def setup_logging(self):
        ts = datetime.now().strftime('%Y%m%d_%H%M%S')
        log_file = self.log_dir / f'hls_{ts}.log'
        fmt = logging.Formatter('%(asctime)s - %(levelname)s - %(message)s',
                                datefmt='%Y-%m-%d %H:%M:%S')
        fh = logging.FileHandler(log_file)
        fh.setLevel(logging.DEBUG); fh.setFormatter(fmt)
        ch = logging.StreamHandler()
        ch.setLevel(logging.INFO); ch.setFormatter(fmt)
        self.logger = logging.getLogger('HLSProcessor')
        self.logger.setLevel(logging.DEBUG)
        self.logger.handlers = []
        self.logger.addHandler(fh); self.logger.addHandler(ch)

    def find_hls_files_for_window(self, hls_dir, target_date, window_days,
                                   lat_grid, lon_grid):
        hls_files = defaultdict(lambda: defaultdict(list))
        valid_tiles = set()
        for delta in range(-window_days, window_days + 1):
            sd = target_date + timedelta(days=delta)
            pat = f"{sd.year}{sd.timetuple().tm_yday:03d}"
            for fp in glob.glob(os.path.join(hls_dir,
                                             f"HLS.*.{pat}*.B02.tif")):
                ok, cnt = HLSReader.check_spatial_overlap(fp, lat_grid,
                                                          lon_grid)
                if ok and cnt > 0:
                    tid = HLSReader.extract_tile_id(fp)
                    if tid:
                        valid_tiles.add(tid)
        if not valid_tiles:
            return dict(hls_files)
        for delta in range(-window_days, window_days + 1):
            sd = target_date + timedelta(days=delta)
            pat = f"{sd.year}{sd.timetuple().tm_yday:03d}"
            ds = sd.strftime('%Y-%m-%d')
            for band in HLSReader.HLS_BANDS + ['Fmask']:
                for fp in glob.glob(os.path.join(hls_dir,
                                                 f"HLS.*.{pat}*.{band}.tif")):
                    tid = HLSReader.extract_tile_id(fp)
                    if tid in valid_tiles and fp not in hls_files[ds][band]:
                        hls_files[ds][band].append(fp)
        return dict(hls_files)

    def load_all_scenes_for_window(self, hls_files_by_date, target_date,
                                    window_days, lat_grid, lon_grid, chip_size):
        scenes = {}
        for date_str, band_files in hls_files_by_date.items():
            sd = datetime.strptime(date_str, '%Y-%m-%d')
            offset = abs((sd - target_date).days)
            if offset > window_days:
                continue
            sensors_tiles = defaultdict(
                lambda: defaultdict(lambda: defaultdict(list)))
            for bn, fl in band_files.items():
                for fp in fl:
                    s = HLSReader.extract_sensor(fp)
                    t = HLSReader.extract_tile_id(fp)
                    if s and t:
                        sensors_tiles[t][s][bn].append(fp)

            tile_data_list = []
            for tile, sensors in sensors_tiles.items():
                for sensor, sfiles in sensors.items():
                    req = set(HLSReader.HLS_BANDS + ['Fmask'])
                    if not req.issubset(set(sfiles.keys())):
                        continue
                    try:
                        bd = np.full((6, chip_size, chip_size), np.nan,
                                     dtype='float32')
                        for bi, bn in enumerate(HLSReader.HLS_BANDS):
                            bd[bi] = HLSReader.read_band_for_chip(
                                sfiles[bn][0], lat_grid, lon_grid, chip_size,
                                is_categorical=False)
                        fm = HLSReader.read_band_for_chip(
                            sfiles['Fmask'][0], lat_grid, lon_grid, chip_size,
                            is_categorical=True)
                        qm = decode_fmask(fm)
                        tile_data_list.append({
                            'bands': bd, 'quality_mask': qm,
                            'tile': tile, 'sensor': sensor})
                    except:
                        continue

            if tile_data_list:
                merged_b = np.full((6, chip_size, chip_size), np.nan,
                                   dtype='float32')
                merged_q = np.zeros((chip_size, chip_size), dtype=bool)
                for td in tile_data_list:
                    for bi in range(6):
                        fill = (np.isnan(merged_b[bi]) &
                                ~np.isnan(td['bands'][bi]))
                        merged_b[bi][fill] = td['bands'][bi][fill]
                    merged_q |= td['quality_mask']
                scenes[date_str] = {
                    'bands': merged_b, 'quality_mask': merged_q,
                    'days_offset': offset, 'date': sd,
                }
        return scenes

    def build_progressive_window_arrays(self, scenes, target_date,
                                         chip_mask, chip_size):
        arrays = {f'day{w}': np.full((6, chip_size, chip_size), np.nan,
                                     dtype='float32')
                  for w in self.TEMPORAL_WINDOWS}
        sorted_scenes = sorted(scenes.items(),
                               key=lambda x: x[1]['days_offset'])
        for wi, w in enumerate(self.TEMPORAL_WINDOWS):
            wn = f'day{w}'
            if wi > 0:
                arrays[wn] = arrays[f'day{w-1}'].copy()
            for _, sd in sorted_scenes:
                if sd['days_offset'] > w:
                    continue
                qm = sd['quality_mask'] & chip_mask
                for bi in range(6):
                    fill = (np.isnan(arrays[wn][bi]) & qm &
                            ~np.isnan(sd['bands'][bi]))
                    if np.any(fill):
                        arrays[wn][bi][fill] = sd['bands'][bi][fill]
        return arrays

    def add_hls_to_watershed(self, zarr_path, hls_dir):
        try:
            zs = zarr.open(zarr_path, mode='r+')
            ws = zs.attrs['watershed']
            nc = zs.attrs['n_chips']
            dates = zs.attrs['dates']
            cs = zs.attrs['chip_size']
            ts = len(dates)

            self.logger.info(f"\n{'='*60}")
            self.logger.info(f"STAGE 2: HLS COMPOSITES AT SWE DATE: {ws}")

            if zs.attrs.get('hls_processed', False):
                self.logger.info(f"✓ Already completed: {ws}")
                return True

            completed = self.checkpoint_manager.get_completed_chips(ws, 'hls')
            to_do = [i for i in range(nc) if i not in completed]
            if completed:
                self.logger.info(f"  Resuming: {len(completed)}/{nc} done")

            pbar = tqdm(to_do, desc=f"  HLS chips ({ws})",
                        leave=False, ncols=80)
            for ci in pbar:
                try:
                    cg = zs[f'chip_{ci}']
                    lat = cg['lat'][:]; lon = cg['lon'][:]
                    cm = (np.any(cg['mask'][:], axis=0) if 'mask' in cg
                          else np.ones((cs, cs), dtype=bool))

                    hls_arrs = {}
                    for w in self.TEMPORAL_WINDOWS:
                        an = f'hls_day{w}'
                        if an not in cg:
                            a = cg.create_dataset(
                                an, shape=(ts, 6, cs, cs),
                                chunks=(1, 6, cs, cs),
                                dtype='float32', fill_value=np.nan)
                            a.attrs['bands'] = HLSReader.HLS_BANDS
                            a.attrs['band_names'] = HLSReader.HLS_BAND_NAMES
                            a.attrs['temporal_window'] = f'±{w} days'
                            a.attrs['units'] = 'raw_DN'
                        hls_arrs[f'day{w}'] = cg[an]

                    for ti, ds in enumerate(dates):
                        sd = datetime.strptime(ds, '%Y-%m-%d')
                        hf = self.find_hls_files_for_window(
                            hls_dir, sd, 4, lat, lon)
                        if not hf:
                            continue
                        scenes = self.load_all_scenes_for_window(
                            hf, sd, 4, lat, lon, cs)
                        if not scenes:
                            continue
                        wa = self.build_progressive_window_arrays(
                            scenes, sd, cm, cs)
                        for w in self.TEMPORAL_WINDOWS:
                            hls_arrs[f'day{w}'][ti] = wa[f'day{w}']

                    self.checkpoint_manager.mark_chip_complete(ws, 'hls', ci)
                    self.stats['chips_processed'] += 1
                except Exception as e:
                    self.logger.error(f"  Chip {ci} error: {e}")
                    continue
            pbar.close()

            zs.attrs['hls_processed'] = True
            zs.attrs['hls_processed_date'] = datetime.now().isoformat()
            self.checkpoint_manager.clear_checkpoint(ws, 'hls')
            self.logger.info(f"  ✓ HLS composites complete: {ws}")
            return True
        except Exception as e:
            self.logger.error(f"  ✗ HLS failed: {e}")
            self.logger.debug(traceback.format_exc())
            return False

    def process_all_watersheds(self, zarr_base_dir, hls_dir,
                                watershed_names=None):
        all_zarr = sorted(glob.glob(os.path.join(zarr_base_dir,
                                                 "*_watershed.zarr")))
        if watershed_names:
            zf = [os.path.join(zarr_base_dir, f"{ws}_watershed.zarr")
                  for ws in watershed_names
                  if os.path.exists(os.path.join(zarr_base_dir,
                                                 f"{ws}_watershed.zarr"))]
        else:
            zf = all_zarr
        self.logger.info("=" * 80)
        self.logger.info(f"STAGE 2: HLS COMPOSITES — {len(zf)} watersheds")
        self.logger.info("=" * 80)
        for zp in zf:
            self.add_hls_to_watershed(zp, hls_dir)


# =============================================================================
# STAGE 3: MELT-SEASON HLS + NDSI (SWE date → July 31)
# =============================================================================

class MeltSeasonHLSAdder:
    """
    Store all clear-sky HLS scenes from SWE date through July 31.

    For each chip × SWE timestep, stores:
      - hls_melt: [N_max, 7, H, W] — 6 HLS bands (raw DN) + NDSI per scene
      - hls_melt_doy: [N_max] — DOY of each scene
      - hls_melt_count: scalar — number of valid scenes

    Also stores static layers (once per chip):
      - canopy_cover: [H, W] — NLCD TCC as separate model input
      - water_ice_mask: [H, W] — NLCD water/ice mask

    HLS bands are stored as raw DN (no 0.0001 scaling), consistent with
    Stage 2. NDSI is computed from raw DN — the scale factor cancels in
    the ratio. All normalization is deferred to the dataloader.

    MAX_MELT_SCENES is determined dynamically: a discovery pass counts
    the actual number of clear-sky scenes across all chips and timesteps,
    then allocates with a small margin.
    """

    MELT_END_MONTH = 7
    MELT_END_DAY = 31

    def __init__(self, log_dir="./logs/melt_hls",
                 checkpoint_dir="./checkpoints/melt_hls"):
        self.log_dir = Path(log_dir)
        self.checkpoint_dir = Path(checkpoint_dir)
        self.log_dir.mkdir(exist_ok=True, parents=True)
        self.checkpoint_dir.mkdir(exist_ok=True, parents=True)
        self.checkpoint_manager = CheckpointManager(checkpoint_dir)
        self.setup_logging()
        self.stats = defaultdict(int)

    def setup_logging(self):
        ts = datetime.now().strftime('%Y%m%d_%H%M%S')
        log_file = self.log_dir / f'melt_hls_{ts}.log'
        fmt = logging.Formatter('%(asctime)s - %(levelname)s - %(message)s',
                                datefmt='%Y-%m-%d %H:%M:%S')
        fh = logging.FileHandler(log_file)
        fh.setLevel(logging.DEBUG); fh.setFormatter(fmt)
        ch = logging.StreamHandler()
        ch.setLevel(logging.INFO); ch.setFormatter(fmt)
        self.logger = logging.getLogger('MeltHLSProcessor')
        self.logger.setLevel(logging.DEBUG)
        self.logger.handlers = []
        self.logger.addHandler(fh); self.logger.addHandler(ch)

    def discover_melt_scenes(self, hls_dir, lat_grid, lon_grid,
                              start_date, end_date):
        """Find all HLS scenes covering chip footprint in melt window."""
        all_b03 = glob.glob(os.path.join(hls_dir, "HLS.*.B03.tif"))
        scenes = []
        seen_keys = set()

        for b03_path in all_b03:
            parsed = parse_hls_filename(b03_path)
            if parsed is None:
                continue
            if not (start_date <= parsed['date'] <= end_date):
                continue

            scene_key = (f"{parsed['sensor']}.{parsed['tile_id']}."
                        f"{parsed['datetime_tag']}")
            if scene_key in seen_keys:
                continue

            try:
                with rasterio.open(b03_path) as src:
                    hls_crs = src.crs
                    hls_bounds = src.bounds
                    clat_min, clat_max = lat_grid.min(), lat_grid.max()
                    clon_min, clon_max = lon_grid.min(), lon_grid.max()

                    if hls_crs != CRS.from_epsg(4326):
                        chip_bounds_hls = transform_bounds(
                            CRS.from_epsg(4326), hls_crs,
                            clon_min, clat_min, clon_max, clat_max)
                    else:
                        chip_bounds_hls = (clon_min, clat_min,
                                           clon_max, clat_max)

                    if (chip_bounds_hls[2] < hls_bounds.left or
                        chip_bounds_hls[0] > hls_bounds.right or
                        chip_bounds_hls[3] < hls_bounds.bottom or
                        chip_bounds_hls[1] > hls_bounds.top):
                        continue
            except:
                continue

            seen_keys.add(scene_key)

            # Check all required bands exist
            prefix = b03_path.replace('.B03.tif', '')
            bands = {}
            for band_name in HLSReader.HLS_BANDS + ['Fmask']:
                bp = f"{prefix}.{band_name}.tif"
                if os.path.exists(bp):
                    bands[band_name] = bp

            required = set(HLSReader.HLS_BANDS + ['Fmask'])
            if required.issubset(set(bands.keys())):
                scenes.append({
                    'date': parsed['date'],
                    'doy': parsed['doy'],
                    'sensor': parsed['sensor'],
                    'tile_id': parsed['tile_id'],
                    'bands': bands,
                })

        scenes.sort(key=lambda s: s['date'])
        return scenes

    def count_melt_scenes_for_chip(self, chip_group, swe_dates, hls_dir,
                                    chip_size):
        """
        Discovery pass: count clear-sky scenes per timestep for one chip.
        Returns the maximum scene count across all timesteps.
        Used to dynamically size the hls_melt array.
        """
        lat_grid = chip_group['lat'][:]
        lon_grid = chip_group['lon'][:]
        max_scenes = 0

        for date_str in swe_dates:
            swe_date = datetime.strptime(date_str, '%Y-%m-%d')
            melt_end = datetime(swe_date.year, self.MELT_END_MONTH,
                               self.MELT_END_DAY)
            if swe_date >= melt_end:
                melt_end = datetime(swe_date.year, 10, 31)

            scenes = self.discover_melt_scenes(
                hls_dir, lat_grid, lon_grid, swe_date, melt_end)
            max_scenes = max(max_scenes, len(scenes))

        return max_scenes

    def process_chip_melt_season(self, chip_group, swe_date, hls_dir,
                                  nlcd_tcc_dir, nlcd_lc_dir, chip_size):
        """
        Extract all clear-sky HLS scenes + NDSI for one chip's melt season.

        All bands are stored as raw DN (no 0.0001 scaling).
        NDSI is computed from raw DN — the scale factor cancels in the ratio:
            (0.0001*G - 0.0001*S) / (0.0001*G + 0.0001*S) = (G - S) / (G + S)

        Returns dict with:
          - bands_stack: [N, 6, H, W] — raw DN HLS bands per scene
          - ndsi_stack: [N, H, W] — NDSI per scene (from raw DN)
          - clear_stack: [N, H, W] — clear-sky mask per scene
          - doy_array: [N] — DOY per scene
          - n_scenes: int
          - canopy_frac, water_ice_mask, nlcd_source (static)
        """
        lat_grid = chip_group['lat'][:]
        lon_grid = chip_group['lon'][:]

        # Melt window: SWE date → July 31
        melt_end = datetime(swe_date.year, self.MELT_END_MONTH,
                           self.MELT_END_DAY)
        if swe_date >= melt_end:
            # Edge case: SWE date after July 31
            melt_end = datetime(swe_date.year, 10, 31)

        scenes = self.discover_melt_scenes(
            hls_dir, lat_grid, lon_grid, swe_date, melt_end)

        if not scenes:
            return None

        # Load NLCD canopy + water/ice mask
        canopy_frac, water_ice_mask, nlcd_src = NLCDLoader.load_for_chip(
            nlcd_tcc_dir, nlcd_lc_dir, lat_grid, lon_grid,
            swe_date.year, chip_size, self.logger)

        # Process each scene
        n_scenes = len(scenes)
        bands_stack = np.full((n_scenes, 6, chip_size, chip_size),
                              np.nan, dtype=np.float32)
        ndsi_stack = np.full((n_scenes, chip_size, chip_size),
                             np.nan, dtype=np.float32)
        clear_stack = np.zeros((n_scenes, chip_size, chip_size), dtype=bool)
        doy_array = np.zeros(n_scenes, dtype=np.int16)

        valid_scene_indices = []

        for i, scene in enumerate(scenes):
            doy_array[i] = scene['doy']

            # Read all 6 bands (raw DN, no scaling)
            band_data = np.full((6, chip_size, chip_size), np.nan,
                                dtype=np.float32)
            for bi, bn in enumerate(HLSReader.HLS_BANDS):
                raw = HLSReader.read_band_for_chip(
                    scene['bands'][bn], lat_grid, lon_grid, chip_size,
                    is_categorical=False)
                band_data[bi] = raw

            # Read Fmask (nearest-neighbor)
            fmask_raw = HLSReader.read_band_for_chip(
                scene['bands']['Fmask'], lat_grid, lon_grid, chip_size,
                is_categorical=True)

            # Check for nodata
            nodata = np.any(np.isnan(band_data), axis=0)

            # Clear-sky mask
            clear = decode_fmask(fmask_raw) & (~nodata) & (~water_ice_mask)
            clear_stack[i] = clear

            # Compute NDSI from raw DN: Green (B03=index 1) and
            # SWIR1 (B11=index 5). Scale factor cancels in the ratio.
            ndsi = compute_ndsi(band_data[1], band_data[5])
            ndsi[~clear] = np.nan

            # Store raw DN bands and NDSI
            bands_stack[i] = band_data
            bands_stack[i][:, ~clear] = np.nan
            ndsi_stack[i] = ndsi

            # Track scenes with at least some clear pixels
            if np.sum(clear) > 0:
                valid_scene_indices.append(i)

        if not valid_scene_indices:
            return None

        # Filter to only scenes with clear data
        valid_idx = np.array(valid_scene_indices)
        bands_stack = bands_stack[valid_idx]
        ndsi_stack = ndsi_stack[valid_idx]
        clear_stack = clear_stack[valid_idx]
        doy_array = doy_array[valid_idx]
        n_valid = len(valid_idx)

        return {
            'bands_stack': bands_stack,
            'ndsi_stack': ndsi_stack,
            'clear_stack': clear_stack,
            'doy_array': doy_array,
            'n_scenes': n_valid,
            'canopy_frac': canopy_frac,
            'water_ice_mask': water_ice_mask,
            'nlcd_source': nlcd_src,
        }

    def add_melt_hls_to_watershed(self, zarr_path, hls_dir,
                                    nlcd_tcc_dir, nlcd_lc_dir):
        """Add melt-season HLS + NDSI to all chips in a watershed zarr."""
        try:
            zs = zarr.open(zarr_path, mode='r+')
            ws_name = zs.attrs['watershed']
            n_chips = zs.attrs['n_chips']
            dates = zs.attrs['dates']
            chip_size = zs.attrs['chip_size']
            t_swe = len(dates)

            self.logger.info(f"\n{'='*60}")
            self.logger.info(f"STAGE 3: MELT-SEASON HLS + NDSI: {ws_name}")
            self.logger.info(f"  Window: SWE date → July 31 (fixed)")
            self.logger.info(f"  Storing: 6 HLS bands (raw DN) + NDSI per "
                             f"clear scene")
            self.logger.info(f"  Chips: {n_chips}, Timesteps: {t_swe}")

            if zs.attrs.get('melt_hls_processed', False):
                self.logger.info(f"✓ Already completed: {ws_name}")
                return True

            completed = self.checkpoint_manager.get_completed_chips(
                ws_name, 'melt_hls')
            chips_to_do = [i for i in range(n_chips) if i not in completed]
            if completed:
                self.logger.info(
                    f"  Resuming: {len(completed)}/{n_chips} done")

            # =============================================================
            # DYNAMIC MAX_MELT_SCENES: Discovery pass
            # Count actual scenes across a sample of chips to determine
            # the array size, instead of hardcoding an arbitrary number.
            # =============================================================
            self.logger.info(f"  Discovery pass: counting melt scenes...")

            # FIX: scan ALL chips (not just 5) to estimate max scenes. With all
            # tiles retained, per-chip scene counts vary; sampling only 5 risks
            # under-allocating and truncating later chips' scenes.
            max_scenes_observed = 0
            for ci in chips_to_do:
                cg = zs[f'chip_{ci}']
                chip_max = self.count_melt_scenes_for_chip(
                    cg, dates, hls_dir, chip_size)
                max_scenes_observed = max(max_scenes_observed, chip_max)

            # Add 20% margin and enforce a minimum of 10
            max_melt_scenes = max(10, int(max_scenes_observed * 1.2))

            self.logger.info(
                f"  Discovery result: max {max_scenes_observed} scenes "
                f"observed across ALL {len(chips_to_do)} chips")
            self.logger.info(
                f"  Allocating {max_melt_scenes} scene slots "
                f"(observed + 20% margin)")

            # =============================================================
            # Process chips
            # =============================================================
            pbar = tqdm(chips_to_do,
                        desc=f"  Melt HLS chips ({ws_name})",
                        leave=False, ncols=80)

            for chip_idx in pbar:
                cg = zs[f'chip_{chip_idx}']

                # Create arrays if needed
                if 'hls_melt' not in cg:
                    # 7 channels: 6 HLS bands (raw DN) + NDSI
                    cg.create_dataset('hls_melt',
                        shape=(t_swe, max_melt_scenes, 7, chip_size,
                               chip_size),
                        chunks=(1, 1, 7, chip_size, chip_size),
                        dtype='float32', fill_value=np.nan)
                    cg['hls_melt'].attrs['channels'] = (
                        HLSReader.HLS_BAND_NAMES + ['NDSI'])
                    cg['hls_melt'].attrs['description'] = (
                        'Per clear-sky scene HLS bands (raw DN) + NDSI from '
                        'SWE date through July 31. No scaling applied. '
                        'Model learns melt dynamics directly.')
                    cg['hls_melt'].attrs['units'] = (
                        'bands: raw_DN, NDSI: dimensionless_ratio')

                    cg.create_dataset('hls_melt_doy',
                        shape=(t_swe, max_melt_scenes),
                        chunks=(1, max_melt_scenes),
                        dtype='int16', fill_value=-1)
                    cg['hls_melt_doy'].attrs['description'] = (
                        'DOY of each melt-season scene. -1 = no scene. '
                        'Model uses this for temporal spacing.')

                    cg.create_dataset('hls_melt_count',
                        shape=(t_swe,),
                        chunks=(t_swe,),
                        dtype='int16', fill_value=0)

                    # OBSERVATION-ONLY OPTICAL: this optical writer no longer
                    # creates or touches static NLCD layers (canopy_cover /
                    # water_ice_mask). It writes ONLY hls_melt / hls_melt_doy /
                    # hls_melt_count. Static layers are managed by their own step.

                # (static_written flag retained as no-op for compatibility below)
                static_written = True

                for t_idx, date_str in enumerate(dates):
                    swe_date = datetime.strptime(date_str, '%Y-%m-%d')

                    result = self.process_chip_melt_season(
                        cg, swe_date, hls_dir,
                        nlcd_tcc_dir, nlcd_lc_dir, chip_size)

                    if result is None:
                        continue

                    n_scenes = result['n_scenes']
                    # FIX: never silently truncate melt scenes either. If a chip
                    # exceeds the all-chip capacity estimate, fail loudly.
                    if n_scenes > max_melt_scenes:
                        raise RuntimeError(
                            f"chip {chip_idx} t={t_idx}: {n_scenes} melt scenes "
                            f"exceeds allocated {max_melt_scenes}. Increase the "
                            f"allocation and rebuild; do NOT truncate.")
                    n_store = n_scenes

                    # Store bands (6 raw DN) + NDSI (1) = 7 channels
                    combined = np.full((n_store, 7, chip_size, chip_size),
                                       np.nan, dtype=np.float32)
                    combined[:, :6, :, :] = result['bands_stack'][:n_store]
                    combined[:, 6, :, :] = result['ndsi_stack'][:n_store]

                    cg['hls_melt'][t_idx, :n_store] = combined
                    cg['hls_melt_doy'][t_idx, :n_store] = \
                        result['doy_array'][:n_store]
                    cg['hls_melt_count'][t_idx] = n_store

                    # OBSERVATION-ONLY OPTICAL: the optical rebuild no longer
                    # writes the static NLCD water/ice mask. water_ice_mask (and
                    # canopy_cover / TCC) are static NLCD-derived arrays managed
                    # separately; the optical redo must touch ONLY hls_melt /
                    # hls_melt_doy / hls_melt_count. If a downstream step wants a
                    # permanent-water/domain mask, apply it in the dataloader/loss,
                    # not by deleting HLS observations here.
                    # (was: cg['water_ice_mask'][:] = result['water_ice_mask'])

                    # (was: unreachable truncation warning — the raise above
                    # already handles n_scenes > max_melt_scenes.)

                self.checkpoint_manager.mark_chip_complete(
                    ws_name, 'melt_hls', chip_idx)
                self.stats['chips_processed'] += 1

            pbar.close()

            zs.attrs['melt_hls_processed'] = True
            zs.attrs['melt_hls_processed_date'] = datetime.now().isoformat()
            zs.attrs['melt_hls_params'] = {
                'melt_end': (f"{self.MELT_END_MONTH:02d}-"
                            f"{self.MELT_END_DAY:02d}"),
                'channels': HLSReader.HLS_BAND_NAMES + ['NDSI'],
                'max_scenes_allocated': max_melt_scenes,
                'max_scenes_observed': max_scenes_observed,
                'discovery_n_chips': len(chips_to_do),
                'ndsi_method': 'direct_from_raw_DN (no scaling, no fSCA)',
                'hls_units': 'raw_DN',
                'water_ice_masked': False,
                'quality_mask': 'HLS_Fmask_only',
                'fmask_resampling': 'nearest_neighbor',
            }
            self.checkpoint_manager.clear_checkpoint(ws_name, 'melt_hls')
            self.logger.info(f"  ✓ Melt-season HLS complete: {ws_name}")
            self.logger.info(
                f"    Scenes allocated: {max_melt_scenes} "
                f"(observed: {max_scenes_observed})")
            return True

        except Exception as e:
            self.logger.error(f"  ✗ Melt HLS failed: {e}")
            self.logger.debug(traceback.format_exc())
            return False

    def process_all_watersheds(self, zarr_base_dir, hls_dir,
                                nlcd_tcc_dir, nlcd_lc_dir,
                                watershed_names=None):
        all_zarr = sorted(glob.glob(os.path.join(zarr_base_dir,
                                                 "*_watershed.zarr")))
        if watershed_names:
            zarr_files = [
                os.path.join(zarr_base_dir, f"{ws}_watershed.zarr")
                for ws in watershed_names
                if os.path.exists(os.path.join(zarr_base_dir,
                                               f"{ws}_watershed.zarr"))]
        else:
            zarr_files = all_zarr

        self.logger.info("=" * 80)
        self.logger.info(
            f"STAGE 3: MELT-SEASON HLS + NDSI — {len(zarr_files)} watersheds")
        self.logger.info("=" * 80)

        for zp in zarr_files:
            self.add_melt_hls_to_watershed(
                zp, hls_dir, nlcd_tcc_dir, nlcd_lc_dir)


# =============================================================================
# STAGE 4: CLIMATE DATA — Forward + Backward (Fixed July 31)
# =============================================================================

class ClimateDataAdder:
    """
    Add climate time series to zarr chips.

    Windows:
      Forward:  Oct 1 (configurable) → SWE date (accumulation season)
      Backward: SWE date → July 31 (fixed melt season, no snow-off dependency)
    """

    def __init__(self, forward_start_month=10, forward_start_day=1,
                 backward_end_month=7, backward_end_day=31,
                 log_dir="./logs/climate",
                 checkpoint_dir="./checkpoints/climate"):
        self.forward_start_month = forward_start_month
        self.forward_start_day = forward_start_day
        self.backward_end_month = backward_end_month
        self.backward_end_day = backward_end_day
        self.log_dir = Path(log_dir)
        self.checkpoint_dir = Path(checkpoint_dir)
        self.log_dir.mkdir(exist_ok=True, parents=True)
        self.checkpoint_dir.mkdir(exist_ok=True, parents=True)
        self.setup_logging()
        self._raster_cache = {}
        self._raster_metadata = {}
        self.stats = defaultdict(int)

    def setup_logging(self):
        ts = datetime.now().strftime('%Y%m%d_%H%M%S')
        log_file = self.log_dir / f'climate_{ts}.log'
        fmt = logging.Formatter('%(asctime)s - %(levelname)s - %(message)s',
                                datefmt='%Y-%m-%d %H:%M:%S')
        fh = logging.FileHandler(log_file)
        fh.setLevel(logging.DEBUG); fh.setFormatter(fmt)
        ch = logging.StreamHandler()
        ch.setLevel(logging.INFO); ch.setFormatter(fmt)
        self.logger = logging.getLogger('ClimateProcessor')
        self.logger.setLevel(logging.DEBUG)
        self.logger.handlers = []
        self.logger.addHandler(fh); self.logger.addHandler(ch)

    def clear_cache(self):
        self._raster_cache.clear()
        self._raster_metadata.clear()

    def load_climate_raster(self, filepath):
        if filepath in self._raster_cache:
            self.stats['cache_hits'] += 1
            return self._raster_cache[filepath], self._raster_metadata[filepath]
        self.stats['cache_misses'] += 1
        with rasterio.open(filepath) as src:
            data = src.read(1).astype(np.float32)
            nd = src.nodata if src.nodata is not None else -9999
            data[data == nd] = np.nan
            meta = {'crs': src.crs, 'transform': src.transform,
                    'bounds': src.bounds, 'shape': data.shape}
        self._raster_cache[filepath] = data
        self._raster_metadata[filepath] = meta
        return data, meta

    def get_climate_files(self, climate_dir, watershed):
        wd = os.path.join(climate_dir, watershed)
        if not os.path.exists(wd):
            return {}
        climate_by_date = defaultdict(dict)
        for fp in glob.glob(os.path.join(wd, "*_*_30m_downscaled.tif")):
            bn = os.path.basename(fp)
            m = re.match(
                r'^(ppt|tmin|tmax|tmean)_(\d{8})_30m_downscaled\.tif$', bn)
            if m:
                climate_by_date[m.group(2)][m.group(1)] = fp
        return {d: f for d, f in climate_by_date.items() if len(f) == 4}

    def sample_from_raster(self, raster_data, metadata, lat_grid, lon_grid,
                            transformer=None):
        cs = lat_grid.shape[0]
        if transformer is not None:
            xs, ys = transformer.transform(lon_grid.ravel(), lat_grid.ravel())
            xs, ys = np.array(xs), np.array(ys)
        else:
            xs = lon_grid.ravel().astype(np.float64)
            ys = lat_grid.ravel().astype(np.float64)
        b = metadata['bounds']
        xs = np.clip(xs, b.left + 0.5, b.right - 0.5)
        ys = np.clip(ys, b.bottom + 0.5, b.top - 0.5)
        inv = ~metadata['transform']
        cols, rows = inv * (xs, ys)
        rows = np.clip(rows.astype(int), 0, metadata['shape'][0] - 1)
        cols = np.clip(cols.astype(int), 0, metadata['shape'][1] - 1)
        return raster_data[rows, cols].reshape(cs, cs).astype(np.float32)

    def _get_forward_start_date(self, swe_date):
        """Compute accumulation season start for a given SWE date."""
        if swe_date.month < self.forward_start_month:
            return datetime(swe_date.year - 1, self.forward_start_month,
                          self.forward_start_day)
        else:
            return datetime(swe_date.year, self.forward_start_month,
                          self.forward_start_day)

    def _get_backward_end_date(self, swe_date):
        """
        Fixed backward end date: July 31 of the SWE year.
        No snow-off dependency.
        """
        end = datetime(swe_date.year, self.backward_end_month,
                      self.backward_end_day)
        if end <= swe_date:
            # Edge case: SWE date is after July 31
            end = datetime(swe_date.year, 10, 31)
        return end

    def add_climate_to_watershed(self, zarr_path, climate_dir):
        try:
            zs = zarr.open(zarr_path, mode='r+')
            ws = zs.attrs['watershed']
            nc = zs.attrs['n_chips']
            dates = zs.attrs['dates']
            cs = zs.attrs['chip_size']
            ts = len(dates)

            months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun',
                      'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
            fwd_label = (f"{months[self.forward_start_month-1]} "
                        f"{self.forward_start_day}")
            bwd_label = (f"{months[self.backward_end_month-1]} "
                        f"{self.backward_end_day}")

            self.logger.info(f"\n{'='*60}")
            self.logger.info(f"STAGE 4: CLIMATE (FWD + BWD FIXED): {ws}")
            self.logger.info(
                f"  Forward:  {fwd_label} → SWE date (accumulation)")
            self.logger.info(
                f"  Backward: SWE date → {bwd_label} (fixed, no snow-off)")

            if zs.attrs.get('climate_processed', False):
                self.logger.info(f"✓ Already completed: {ws}")
                return True

            climate_data = self.get_climate_files(climate_dir, ws)
            if not climate_data:
                self.logger.error(f"  ✗ No climate data found")
                return False
            self.logger.info(
                f"  Climate days available: {len(climate_data)}")

            var_order = ['ppt', 'tmin', 'tmax', 'tmean']

            # Build FORWARD date lists: accumulation start → SWE date
            fwd_date_lists = []
            for date_str in dates:
                swe_date = datetime.strptime(date_str, '%Y-%m-%d')
                fwd_start = self._get_forward_start_date(swe_date)
                fwd_dates = []
                cur = fwd_start
                while cur < swe_date:
                    dk = cur.strftime('%Y%m%d')
                    if dk in climate_data:
                        fwd_dates.append(dk)
                    cur += timedelta(days=1)
                fwd_date_lists.append(fwd_dates)

            max_fwd = max(len(d) for d in fwd_date_lists) if fwd_date_lists else 0
            self.logger.info(
                f"  Max forward sequence: {max_fwd} days "
                f"({fwd_label} → SWE)")

            # Build BACKWARD date lists: SWE date → July 31 (FIXED)
            bwd_date_lists = []
            for date_str in dates:
                swe_date = datetime.strptime(date_str, '%Y-%m-%d')
                bwd_end = self._get_backward_end_date(swe_date)
                bwd_dates = []
                cur = swe_date + timedelta(days=1)
                while cur <= bwd_end:
                    dk = cur.strftime('%Y%m%d')
                    if dk in climate_data:
                        bwd_dates.append(dk)
                    cur += timedelta(days=1)
                bwd_date_lists.append(bwd_dates)

            max_bwd = max(len(d) for d in bwd_date_lists) if bwd_date_lists else 0
            self.logger.info(
                f"  Max backward sequence: {max_bwd} days "
                f"(SWE → {bwd_label})")

            if max_fwd == 0 and max_bwd == 0:
                self.logger.error(
                    f"  ✗ No valid climate sequences")
                return False

            # Pre-load chip coords
            chip_coords = []
            for ci in range(nc):
                cg = zs[f'chip_{ci}']
                chip_coords.append((cg['lat'][:], cg['lon'][:]))

            # Create climate arrays
            for ci in range(nc):
                cg = zs[f'chip_{ci}']

                if max_fwd > 0 and 'climate_forward' not in cg:
                    cg.create_dataset('climate_forward',
                        shape=(ts, max_fwd, 4, cs, cs),
                        chunks=(1, min(max_fwd, 30), 4, cs, cs),
                        dtype='float32', fill_value=np.nan)
                    cg['climate_forward'].attrs['variables'] = var_order
                    cg['climate_forward'].attrs['window'] = \
                        f'{fwd_label}_to_SWE_date'
                    cg['climate_forward'].attrs['description'] = (
                        f'Forward climate: {fwd_label} to SWE date. '
                        f'Accumulation season signal.')

                if max_bwd > 0 and 'climate_backward' not in cg:
                    cg.create_dataset('climate_backward',
                        shape=(ts, max_bwd, 4, cs, cs),
                        chunks=(1, min(max_bwd, 30), 4, cs, cs),
                        dtype='float32', fill_value=np.nan)
                    cg['climate_backward'].attrs['variables'] = var_order
                    cg['climate_backward'].attrs['window'] = \
                        f'SWE_date_to_{bwd_label}'
                    cg['climate_backward'].attrs['description'] = (
                        f'Backward climate: SWE date to {bwd_label} (fixed). '
                        f'Melt energy signal. No snow-off threshold needed.')

            # Collect all unique dates
            all_dates = set()
            for dl in fwd_date_lists:
                all_dates.update(dl)
            for dl in bwd_date_lists:
                all_dates.update(dl)
            all_dates = sorted(all_dates)

            # CRS transformer
            transformer = None
            if all_dates:
                first_file = climate_data[all_dates[0]]['ppt']
                with rasterio.open(first_file) as src:
                    ccrs = src.crs
                if ccrs is not None and ccrs != CRS.from_epsg(4326):
                    transformer = Transformer.from_crs(
                        CRS.from_epsg(4326), ccrs, always_xy=True)

            # Build date → positions mapping
            fwd_pos = defaultdict(list)
            for t_idx, dl in enumerate(fwd_date_lists):
                for day_idx, cd in enumerate(dl):
                    fwd_pos[cd].append((t_idx, day_idx))

            bwd_pos = defaultdict(list)
            for t_idx, dl in enumerate(bwd_date_lists):
                for day_idx, cd in enumerate(dl):
                    bwd_pos[cd].append((t_idx, day_idx))

            # Process all climate dates
            self.logger.info(
                f"  Processing {len(all_dates)} unique climate dates...")
            pbar = tqdm(all_dates, desc="  Climate dates",
                        ncols=80, leave=False)

            for cd in pbar:
                cfiles = climate_data[cd]
                loaded = {}
                loaded_meta = {}
                for var in var_order:
                    r, m = self.load_climate_raster(cfiles[var])
                    loaded[var] = r; loaded_meta[var] = m

                for ci in range(nc):
                    lat, lon = chip_coords[ci]
                    climate_chip = np.full((4, cs, cs), np.nan,
                                          dtype='float32')
                    for vi, var in enumerate(var_order):
                        climate_chip[vi] = self.sample_from_raster(
                            loaded[var], loaded_meta[var],
                            lat, lon, transformer)

                    cg = zs[f'chip_{ci}']

                    if max_fwd > 0:
                        for t_idx, day_idx in fwd_pos.get(cd, []):
                            cg['climate_forward'][t_idx, day_idx] = \
                                climate_chip

                    if max_bwd > 0:
                        for t_idx, day_idx in bwd_pos.get(cd, []):
                            cg['climate_backward'][t_idx, day_idx] = \
                                climate_chip

                if len(self._raster_cache) > 100:
                    self.clear_cache()

            pbar.close()

            # Store metadata
            fwd_lengths = [len(d) for d in fwd_date_lists]
            bwd_lengths = [len(d) for d in bwd_date_lists]

            zs.attrs['climate_window'] = 'forward_and_backward_fixed'
            zs.attrs['climate_forward_start'] = \
                f"{self.forward_start_month:02d}-{self.forward_start_day:02d}"
            zs.attrs['climate_backward_end'] = \
                f"{self.backward_end_month:02d}-{self.backward_end_day:02d}"
            zs.attrs['climate_backward_method'] = \
                'fixed_date (no snow-off dependency)'
            zs.attrs['climate_forward_lengths'] = fwd_lengths
            zs.attrs['climate_backward_lengths'] = bwd_lengths
            zs.attrs['climate_processed'] = True
            zs.attrs['climate_processed_date'] = datetime.now().isoformat()

            self.logger.info(f"  ✓ Climate complete: {ws}")
            self.logger.info(
                f"    Forward:  max {max_fwd} days ({fwd_label} → SWE)")
            self.logger.info(
                f"    Backward: max {max_bwd} days "
                f"(SWE → {bwd_label}, fixed)")
            self.clear_cache()
            return True

        except Exception as e:
            self.logger.error(f"  ✗ Climate failed: {e}")
            self.logger.debug(traceback.format_exc())
            return False

    def process_all_watersheds(self, zarr_base_dir, climate_dir,
                                watershed_names=None):
        all_zarr = sorted(glob.glob(os.path.join(zarr_base_dir,
                                                 "*_watershed.zarr")))
        if watershed_names:
            zf = [os.path.join(zarr_base_dir, f"{ws}_watershed.zarr")
                  for ws in watershed_names
                  if os.path.exists(os.path.join(zarr_base_dir,
                                                 f"{ws}_watershed.zarr"))]
        else:
            zf = all_zarr
        self.logger.info("=" * 80)
        self.logger.info(
            f"STAGE 4: CLIMATE (FWD + BWD FIXED) — {len(zf)} watersheds")
        self.logger.info("=" * 80)
        for zp in zf:
            self.add_climate_to_watershed(zp, climate_dir)


# =============================================================================
# MAIN EXECUTION
# =============================================================================

if __name__ == "__main__":
    # ===== CONFIGURE YOUR PATHS HERE =====
    swe_lidar_dir = "lidar_data/aligned_lidar_tif_colorado"
    climate_dir = ("/discover/nobackup/cmbreen/prithvi/PRISM/downscaled_climate_30m_colorado")
    hls_dir = "HLS"
    zarr_output_dir = "/discover/nobackup/cmbreen/prithvi/SNOTEL_CHIPS_WITHOUT_ASO_OVERLAP"
    elevation_dir = ("discover/nobackup/cmbreen/prithvi/dem_products_colorado")

    # NLCD directories
    nlcd_tcc_dir = "NLCD_TCC"
    nlcd_lc_dir = ("/discover/nobackup/cmbreen/prithvi/NLCD_tiles")

    # ===== WINDOW CONFIGURATION =====
    FORWARD_START_MONTH = 10  # October
    FORWARD_START_DAY = 1
    BACKWARD_END_MONTH = 7    # July
    BACKWARD_END_DAY = 31

    # Parse command-line arguments
    watershed_names = None
    if len(sys.argv) > 1:
        watershed_names = sys.argv[1:]
        print("=" * 80)
        print(f"BATCH MODE: Processing {len(watershed_names)} "
              f"specified watersheds")
        print("=" * 80)
        print(f"Watersheds: {', '.join(watershed_names)}")
    else:
        print("=" * 80)
        print("FULL MODE: Processing all watersheds in directory")
        print("=" * 80)

    months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun',
              'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
    fwd_label = f"{months[FORWARD_START_MONTH-1]} {FORWARD_START_DAY}"
    bwd_label = f"{months[BACKWARD_END_MONTH-1]} {BACKWARD_END_DAY}"

    print(f"\nConfiguration:")
    print(f"  SWE LiDAR directory: {swe_lidar_dir}")
    print(f"  Climate directory:   {climate_dir}")
    print(f"  HLS directory:       {hls_dir}")
    print(f"  Elevation directory: {elevation_dir}")
    print(f"  NLCD TCC directory:  {nlcd_tcc_dir}")
    print(f"  NLCD LC directory:   {nlcd_lc_dir}")
    print(f"  Output directory:    {zarr_output_dir}")
    print(f"  Forward window:      {fwd_label} → SWE date")
    print(f"  Backward window:     SWE date → {bwd_label} (fixed)")

    print(f"\n✨ Pipeline stages (v3 — NDSI, fixed melt window):")
    print(f"  Stage 1: SWE + Elevation (base zarr from LiDAR)")
    print(f"  Stage 2: HLS composites at SWE date (day0–day4, Prithvi input)")
    print(f"  Stage 3: Melt-season HLS + NDSI (all clear scenes, "
          f"SWE → {bwd_label})")
    print(f"  Stage 4: Climate forward ({fwd_label} → SWE) + "
          f"backward (SWE → {bwd_label})")
    print(f"  - Checkpoint after each chip — safe to Ctrl+C and restart")
    print(f"\n  Key v3 changes (from v2):")
    print(f"  • NDSI used directly (no fSCA regression)")
    print(f"  • Fixed {bwd_label} end date (no snow-off threshold needed)")
    print(f"  • All 6 HLS bands (raw DN) + NDSI stored per melt scene")
    print(f"  • DOY stored per scene (model learns temporal spacing)")
    print(f"  • Snow-off detection removed from core pipeline")
    print(f"  • No HLS scaling — raw DN stored consistently across stages")
    print(f"  • MAX_MELT_SCENES determined dynamically per watershed")
    print("=" * 80)

    # ======================================================================
    # STAGE 1: Create base zarr files
    # ======================================================================
    print("\n[STAGE 1/4] Creating base SWE zarr files (with elevation)...")
    '''
    
    Catherine note: we did this separately because we didn't have the lidar shapefiles so 
    had to build them ourselves
    using 224 x 224 with SNOTEL stations at the center 

    '''
    # preparator = SWEChipPreparator(
    #     chip_size=224, stride=224, min_valid_ratio=0.1)
    # preparator.process_all_watersheds(
    #     aligned_dir=swe_lidar_dir,
    #     output_base_dir=zarr_output_dir,
    #     watershed_names=watershed_names,
    #     elevation_dir=elevation_dir,
    # )

    # ======================================================================
    # STAGE 2: HLS composites at SWE date
    # ======================================================================
    print("\n[STAGE 2/4] Adding HLS satellite composites at SWE date "
          "(day0–day4, raw DN)...")
    hls_adder = HLSChipAdder(
        log_dir="./logs/hls",
        checkpoint_dir="./checkpoints/hls",
    )
    hls_adder.process_all_watersheds(
        zarr_base_dir=zarr_output_dir,
        hls_dir=hls_dir,
        watershed_names=watershed_names,
    )

    # ======================================================================
    # STAGE 3: Melt-season HLS + NDSI
    # ======================================================================
    print(f"\n[STAGE 3/4] Storing melt-season HLS (raw DN) + NDSI "
          f"(SWE date → {bwd_label})...")
    melt_adder = MeltSeasonHLSAdder(
        log_dir="./logs/melt_hls",
        checkpoint_dir="./checkpoints/melt_hls",
    )
    melt_adder.process_all_watersheds(
        zarr_base_dir=zarr_output_dir,
        hls_dir=hls_dir,
        nlcd_tcc_dir=nlcd_tcc_dir,
        nlcd_lc_dir=nlcd_lc_dir,
        watershed_names=watershed_names,
    )

    # ======================================================================
    # STAGE 4: Climate (forward + backward fixed)
    # ======================================================================
    print(f"\n[STAGE 4/4] Adding climate data "
          f"(forward: {fwd_label}→SWE + backward: SWE→{bwd_label})...")
    climate_adder = ClimateDataAdder(
        forward_start_month=FORWARD_START_MONTH,
        forward_start_day=FORWARD_START_DAY,
        backward_end_month=BACKWARD_END_MONTH,
        backward_end_day=BACKWARD_END_DAY,
        log_dir="./logs/climate",
        checkpoint_dir="./checkpoints/climate",
    )
    climate_adder.process_all_watersheds(
        zarr_base_dir=zarr_output_dir,
        climate_dir=climate_dir,
        watershed_names=watershed_names,
    )

    # ======================================================================
    # FINAL SUMMARY
    # ======================================================================
    print("\n" + "=" * 80)
    print("COMPLETE PIPELINE FINISHED (v3)")
    print("=" * 80)
    print(f"  Zarr output: {zarr_output_dir}")
    print(f"\nZarr structure per chip:")
    print(f"  ── Static layers ──")
    print(f"  elevation            [224, 224]              3DEP DEM (meters)")
    print(f"  canopy_cover         [224, 224]              NLCD TCC "
          f"(separate model input)")
    print(f"  water_ice_mask       [224, 224]              "
          f"NLCD water/ice mask")
    print(f"  lat / lon            [224, 224]              Coordinates")
    print(f"")
    print(f"  ── Per SWE timestep ──")
    print(f"  swe                  [T, 224, 224]           "
          f"LiDAR SWE (labels)")
    print(f"  mask                 [T, 224, 224]           Valid data mask")
    print(f"  year / doy           [T]                     "
          f"Temporal indices")
    print(f"")
    print(f"  ── Prithvi encoder input (at SWE date) ──")
    print(f"  hls_day0..day4       [T, 6, 224, 224]        "
          f"6 HLS bands (raw DN), progressive composites")
    print(f"")
    print(f"  ── Climate encoder inputs ──")
    print(f"  climate_forward      [T, Nf, 4, 224, 224]    "
          f"{fwd_label} → SWE (P, Tmin, Tmax, Tmean)")
    print(f"  climate_backward     [T, Nb, 4, 224, 224]    "
          f"SWE → {bwd_label} (P, Tmin, Tmax, Tmean)")
    print(f"  hls_melt             [T, Ns, 7, 224, 224]    "
          f"6 HLS bands (raw DN) + NDSI per clear scene")
    print(f"  hls_melt_doy         [T, Ns]                 "
          f"DOY of each melt scene")
    print(f"  hls_melt_count       [T]                     "
          f"Number of valid melt scenes")
    print(f"")
    print(f"  Ns = dynamic (determined per watershed via discovery pass)")
    print(f"  All HLS bands stored as raw DN — normalization in dataloader")
    print(f"")
    print(f"Experiment configurations:")
    print(f"  Forward only:  climate_forward + HLS@SWE + "
          f"elevation + canopy")
    print(f"  Backward only: climate_backward + hls_melt + "
          f"HLS@SWE + elevation + canopy")
    print(f"  Both:          all of the above")
    print(f"\nCheck logs/ for detailed processing information.")