#!/usr/bin/env python3
"""
add_sentinel1_to_chips.py   (v2: HLS-tile discovery + two-phase download/ingest)
================================================================================
Add Sentinel-1 RTC backscatter (VV, VH, local incidence angle) to the per-chip
Zarr SWE dataset, mirroring the HLS hls_accum / hls_melt design.

Key design (per Mahya):
  * The Sentinel-1 tiles we need are found from the EXISTING HLS filenames in the
    flat HLS/ directory: each HLS file is  HLS.S30.T13SCB.<dt>.v2.0.B03.tif, and
    the Indigo S1 bucket uses the SAME MGRS tiles (T13SCB -> zone 13, band S,
    square CB). For each watershed we take the HLS tiles overlapping its chips and
    query only those in s3://sentinel-s1-rtc-indigo.
  * Discover has internet ONLY on login/datamover nodes, so the work is split:
        --download-only : run on a LOGIN node  (lists S3, downloads tiles to cache,
                          writes an index json). Needs internet.
        --ingest-only   : run under SLURM on a COMPUTE node (reads cache + index,
                          reprojects onto chips, writes Zarr). No internet.
    With neither flag it does both (small runs on a login node).

Per chip it writes, parallel to hls_accum / hls_melt:
    s1_pretarget        (T, S_pre, 3, 224, 224)  float32  VV, VH, INC   [Oct 1 -> target, incl.]
    s1_pretarget_doy    (T, S_pre)               int16    (-1 = empty)
    s1_pretarget_year   (T, S_pre)               int16    (-1 = empty)
    s1_pretarget_count  (T,)                     int16
    s1_posttarget*      (T, S_post, 3, 224, 224) ...                    [target -> target+4d, incl.]
Target-date acquisition is in BOTH windows (inclusive endpoints). Same-date tiles
are mosaicked (union of valid pixels). Watersheds/flights with no S1 get nothing.
Post-target is a short grab (SWE date .. SWE date + N days, default 4) to catch the
nearest S1 pass after the flight; set N with --post-days.

    pip install boto3 rasterio zarr numpy
    # LOGIN node:
    python add_sentinel1_to_chips.py --zarr-dir ZDIR --hls-dir HLS \
        --cache-dir $NOBACKUP/s1_cache --download-only --min-year 2016
    # COMPUTE node (SLURM):
    python add_sentinel1_to_chips.py --zarr-dir ZDIR --hls-dir HLS \
        --cache-dir $NOBACKUP/s1_cache --ingest-only
    # or both at once (login node):
    python add_sentinel1_to_chips.py --zarr /path/Carson_watershed.zarr --hls-dir HLS \
        --cache-dir $NOBACKUP/s1_cache --min-year 2016
"""

import os
import re
import sys
import json
import glob
import argparse
from datetime import datetime, timedelta
from collections import defaultdict

import numpy as np


# ---------------------------------------------------------------------------
def get_args():
    p = argparse.ArgumentParser(description="Add Sentinel-1 RTC to chip zarrs.")
    # Defaults resolved from create_zarr_chips_swe_prithvi_v3.py (run dir = .../Data/snow)
    _BASE = "/home/mghaziza/JupyterLinks/projects/hydro-proc/mahya/Data/snow"
    g = p.add_mutually_exclusive_group(required=False)
    g.add_argument("--zarr-dir",
                   default=f"{_BASE}/output_zarr_chips_new/train",
                   help="dir containing *_watershed.zarr (default: train split; "
                        "pass .../val or .../test for the others)")
    g.add_argument("--zarr", help="single <name>_watershed.zarr")
    p.add_argument("--watershed", default=None, help="only this watershed (with --zarr-dir)")
    p.add_argument("--hls-dir", default=f"{_BASE}/HLS",
                   help="flat dir of HLS .tif files")
    p.add_argument("--bucket", default="sentinel-s1-rtc-indigo")
    p.add_argument("--prefix-root", default="tiles/RTC/1/IW")
    p.add_argument("--region", default="us-west-2")
    p.add_argument("--cache-dir",
                   default=f"{_BASE}/S1_cache",
                   help="dir for downloaded S1 tiles + index, next to HLS "
                        "(shared by both phases)")
    p.add_argument("--min-year", type=int, default=2016)
    p.add_argument("--post-days", type=int, default=4,
                   help="post-target window length: SWE date .. SWE date + N days (default 4)")
    p.add_argument("--margin", type=float, default=1.05)
    ph = p.add_mutually_exclusive_group()
    ph.add_argument("--download-only", action="store_true",
                    help="LOGIN node: list S3 + download tiles + write index, no zarr writes")
    ph.add_argument("--ingest-only", action="store_true",
                    help="COMPUTE node: read cache/index + write zarr, no network")
    p.add_argument("--overwrite", action="store_true")
    p.add_argument("--dry-run", action="store_true",
                   help="plan + report counts only")
    return p.parse_args()


# ---------------------------------------------------------------------------
# S3 (unsigned)
# ---------------------------------------------------------------------------
def make_s3_client(region):
    import boto3
    from botocore import UNSIGNED
    from botocore.config import Config
    return boto3.client("s3", region_name=region,
                        config=Config(signature_version=UNSIGNED))


_DATE_RE_NAME = re.compile(r"(20\d{2})(\d{2})(\d{2})")
_DATE_RE_PATH = re.compile(r"/(20\d{2})/(\d{2})/(\d{2})/")


def _parse_date_from_key(key):
    base = key.rsplit("/", 1)[-1]
    m = _DATE_RE_NAME.search(base) or _DATE_RE_PATH.search(key) or _DATE_RE_NAME.search(key)
    if not m:
        return None
    try:
        return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def _band_role(key):
    k = key.lower()
    if not (k.endswith(".tif") or k.endswith(".tiff")):
        return None
    if "vv" in k:
        return "vv"
    if "vh" in k:
        return "vh"
    if ("incid" in k) or ("local_incident" in k) or ("_inc" in k) or ("lia" in k):
        return "inc"
    return None


def list_tile_year_products(s3, bucket, prefix_root, tile, year):
    """tile=(zone,band,square). Return [{date, vv, vh, inc}] with VV+VH present."""
    zone, band, square = tile
    prefix = f"{prefix_root}/{zone}/{band}/{square}/{year}/"
    products = {}
    paginator = s3.get_paginator("list_objects_v2")
    try:
        for page in paginator.paginate(Bucket=bucket, Prefix=prefix):
            for obj in page.get("Contents", []):
                key = obj["Key"]
                role = _band_role(key)
                if role is None:
                    continue
                date = _parse_date_from_key(key)
                if date is None:
                    continue
                pkey = (key.rsplit("/", 1)[0], date.strftime("%Y%m%d"))
                d = products.setdefault(pkey, {"date": date.strftime("%Y-%m-%d"),
                                               "vv": None, "vh": None, "inc": None})
                d[role] = key
    except Exception as e:
        print(f"    [warn] list {prefix}: {type(e).__name__}: {e}", file=sys.stderr)
        return []
    out = [d for d in products.values() if d["vv"] and d["vh"]]
    out.sort(key=lambda d: d["date"])
    return out


def download_key(s3, bucket, key, cache_dir):
    local = os.path.join(cache_dir, key)
    if os.path.exists(local) and os.path.getsize(local) > 0:
        return local
    os.makedirs(os.path.dirname(local), exist_ok=True)
    tmp = local + ".part"
    s3.download_file(bucket, key, tmp)
    os.replace(tmp, local)
    return local


# ---------------------------------------------------------------------------
# HLS -> tiles (the Mahya approach)
# ---------------------------------------------------------------------------
_TILE_RE = re.compile(r"^T?(\d{1,2})([A-Z])([A-Z]{2})$")


def parse_tile_id(tid):
    m = _TILE_RE.match(tid.strip())
    return (m.group(1), m.group(2), m.group(3)) if m else None


def hls_tile_bounds(hls_dir):
    """Map tile-id-string -> (left,bottom,right,top) in EPSG:4326, from one
    representative HLS file per tile."""
    import rasterio
    from rasterio.crs import CRS
    from rasterio.warp import transform_bounds
    bounds = {}
    files = glob.glob(os.path.join(hls_dir, "HLS.*.tif"))
    seen = set()
    for fp in files:
        parts = os.path.basename(fp).split(".")
        if len(parts) < 3:
            continue
        tid = parts[2]                      # e.g. T13SCB
        if tid in seen:
            continue
        try:
            with rasterio.open(fp) as src:
                b = src.bounds
                if src.crs != CRS.from_epsg(4326):
                    b = transform_bounds(src.crs, CRS.from_epsg(4326),
                                         b.left, b.bottom, b.right, b.top)
                else:
                    b = (b.left, b.bottom, b.right, b.top)
            bounds[tid] = b
            seen.add(tid)
        except Exception:
            continue
    return bounds


def _bbox_overlap(a, b):
    return not (a[2] < b[0] or a[0] > b[2] or a[3] < b[1] or a[1] > b[3])


def watershed_bbox(zs, n_chips):
    lo = [np.inf, np.inf, -np.inf, -np.inf]
    for ci in range(n_chips):
        cg = zs[f"chip_{ci}"]
        la = cg["lat"][:]; lo_ = cg["lon"][:]
        lo[0] = min(lo[0], float(lo_.min())); lo[1] = min(lo[1], float(la.min()))
        lo[2] = max(lo[2], float(lo_.max())); lo[3] = max(lo[3], float(la.max()))
    return tuple(lo)   # (lonmin, latmin, lonmax, latmax)


# ---------------------------------------------------------------------------
# Reproject a source tif onto the chip grid (mirrors read_band_for_chip)
# ---------------------------------------------------------------------------
def reproject_to_chip(path, lat_grid, lon_grid, chip_size, nodata_zero=True):
    import rasterio
    from rasterio.crs import CRS
    from rasterio.warp import reproject, Resampling, transform_bounds
    from rasterio.transform import from_bounds as transform_from_bounds
    try:
        with rasterio.open(path) as src:
            scrs = src.crs
            dst_bounds = (float(lon_grid.min()), float(lat_grid.min()),
                          float(lon_grid.max()), float(lat_grid.max()))
            left, bottom, right, top = dst_bounds
            tb = (transform_bounds(CRS.from_epsg(4326), scrs, *dst_bounds)
                  if scrs != CRS.from_epsg(4326) else dst_bounds)
            sb = src.bounds
            if (tb[2] < sb.left or tb[0] > sb.right or
                    tb[3] < sb.bottom or tb[1] > sb.top):
                return np.full((chip_size, chip_size), np.nan, dtype="float32")
            dst_transform = transform_from_bounds(left, bottom, right, top,
                                                  chip_size, chip_size)
            dst = np.full((chip_size, chip_size), np.nan, dtype="float32")
            src_nodata = src.nodata
            if src_nodata is None and nodata_zero:
                src_nodata = 0.0
            reproject(source=rasterio.band(src, 1), destination=dst,
                      src_transform=src.transform, src_crs=scrs,
                      dst_transform=dst_transform, dst_crs=CRS.from_epsg(4326),
                      src_nodata=src_nodata, dst_nodata=np.nan,
                      resampling=Resampling.bilinear)
            return dst.astype("float32")
    except Exception as e:
        print(f"    [warn] reproject {path}: {type(e).__name__}: {e}", file=sys.stderr)
        return np.full((chip_size, chip_size), np.nan, dtype="float32")


# ---------------------------------------------------------------------------
# Windows (mirror HLS)
# ---------------------------------------------------------------------------
def pretarget_window(d):
    start = datetime(d.year, 10, 1) if d.month >= 10 else datetime(d.year - 1, 10, 1)
    return start, d


def posttarget_window(d, post_days=4):
    # short window: SWE date .. SWE date + N days (inclusive)
    return d, d + timedelta(days=post_days)


def years_needed(dates, min_year, post_days=4):
    years = set()
    for ds in dates:
        d = datetime.strptime(ds, "%Y-%m-%d")
        ps, _ = pretarget_window(d); _, pe = posttarget_window(d, post_days)
        years.update({ps.year, d.year, pe.year})
    return sorted(y for y in years if y >= min_year)


# ---------------------------------------------------------------------------
# Index (shared by the two phases)
# ---------------------------------------------------------------------------
def index_path(cache_dir):
    return os.path.join(cache_dir, "s1_index.json")


def load_index(cache_dir):
    p = index_path(cache_dir)
    if os.path.exists(p):
        with open(p) as f:
            return json.load(f)
    return {}


def save_index(cache_dir, idx):
    os.makedirs(cache_dir, exist_ok=True)
    with open(index_path(cache_dir), "w") as f:
        json.dump(idx, f)


def tkey(tile):
    return "/".join(tile)


# ---------------------------------------------------------------------------
# Build one mosaicked scene (3,H,W) from cached files for a date
# ---------------------------------------------------------------------------
def build_scene(products, cache_dir, lat, lon, chip_size):
    stack = np.full((3, chip_size, chip_size), np.nan, dtype="float32")
    got = False
    for prod in products:
        for ci, role in enumerate(("vv", "vh", "inc")):
            key = prod.get(role)
            if not key:
                continue
            local = os.path.join(cache_dir, key)
            if not os.path.exists(local):
                continue
            arr = reproject_to_chip(local, lat, lon, chip_size, nodata_zero=True)
            fill = np.isnan(stack[ci]) & ~np.isnan(arr)
            if np.any(fill):
                stack[ci][fill] = arr[fill]
                if role in ("vv", "vh"):
                    got = True
    return stack if got else None


# ---------------------------------------------------------------------------
# Zarr array allocation
# ---------------------------------------------------------------------------
def alloc_arrays(cg, base, T, S, chip_size, win_desc):
    if S == 0:
        return
    for nm in (base, base + "_doy", base + "_year", base + "_count"):
        if nm in cg:
            del cg[nm]
    a = cg.create_dataset(base, shape=(T, S, 3, chip_size, chip_size),
                          chunks=(1, 1, 3, chip_size, chip_size),
                          dtype="float32", fill_value=np.nan)
    a.attrs["channels"] = ["VV", "VH", "local_incidence_angle"]
    a.attrs["units"] = "VV,VH: linear RTC gamma0; INC: degrees"
    a.attrs["window"] = win_desc
    a.attrs["source"] = "sentinel-s1-rtc-indigo"
    cg.create_dataset(base + "_doy", shape=(T, S), chunks=(1, S),
                      dtype="int16", fill_value=-1)
    cg.create_dataset(base + "_year", shape=(T, S), chunks=(1, S),
                      dtype="int16", fill_value=-1)
    cg.create_dataset(base + "_count", shape=(T,), chunks=(T,),
                      dtype="int16", fill_value=0)


# ---------------------------------------------------------------------------
# Per watershed
# ---------------------------------------------------------------------------
def process_watershed(zpath, args, s3, hls_bounds):
    import zarr
    name = os.path.basename(zpath).replace("_watershed.zarr", "")
    do_write = not (args.download_only or args.dry_run)
    zs = zarr.open(zpath, mode="r+" if do_write else "r")

    try:
        dates = list(zs.attrs["dates"])
        n_chips = int(zs.attrs["n_chips"])
        chip_size = int(zs.attrs["chip_size"])
    except KeyError as e:
        print(f"[{name}] missing attr {e}; skip"); return

    if zs.attrs.get("s1_processed", False) and not args.overwrite and do_write:
        print(f"[{name}] already has S1; skip (use --overwrite)."); return

    post_days = args.post_days
    swe_dates = [datetime.strptime(d, "%Y-%m-%d") for d in dates]
    wanted_years = years_needed(dates, args.min_year, post_days)
    if not wanted_years:
        print(f"[{name}] all flights before {args.min_year}; no S1."); return

    # ---- watershed tiles from HLS footprints overlapping the watershed bbox ----
    wbbox = watershed_bbox(zs, n_chips)
    tiles = {}
    for tid, b in hls_bounds.items():
        if _bbox_overlap(b, wbbox):
            t = parse_tile_id(tid)
            if t:
                tiles[t] = b
    if not tiles:
        print(f"[{name}] no HLS tiles overlap; cannot locate S1 tiles."); return
    print(f"[{name}] chips={n_chips} T={len(dates)} "
          f"tiles={[''.join(t) for t in tiles]} years={wanted_years}")

    # ---- union download window ----
    u_start = min(pretarget_window(d)[0] for d in swe_dates)
    u_end = max(posttarget_window(d, post_days)[1] for d in swe_dates)

    # ---- index: build (download/both) or load (ingest-only) ----
    idx = load_index(args.cache_dir)
    if not args.ingest_only:
        for t in tiles:
            if tkey(t) in idx:
                continue
            prods = []
            for yr in wanted_years:
                prods += list_tile_year_products(s3, args.bucket,
                                                 args.prefix_root, t, yr)
            # keep only products inside the union window
            prods = [p for p in prods
                     if u_start <= datetime.strptime(p["date"], "%Y-%m-%d") <= u_end]
            idx[tkey(t)] = prods
            print(f"    tile {''.join(t)}: {len(prods)} S1 products in window")
        save_index(args.cache_dir, idx)

    # ---- download phase: fetch files, done ----
    if args.download_only:
        n = 0
        for t in tiles:
            for p in idx.get(tkey(t), []):
                for role in ("vv", "vh", "inc"):
                    if p.get(role):
                        try:
                            download_key(s3, args.bucket, p[role], args.cache_dir)
                            n += 1
                        except Exception as e:
                            print(f"    [warn] dl {p[role]}: {e}", file=sys.stderr)
        print(f"[{name}] downloaded/verified {n} files into cache.")
        return

    # ---- ingest (or both): reproject + write ----
    total = 0
    for ci in range(n_chips):
        cg = zs[f"chip_{ci}"]
        lat = cg["lat"][:]; lon = cg["lon"][:]
        cbbox = (float(lon.min()), float(lat.min()), float(lon.max()), float(lat.max()))
        # products for tiles overlapping THIS chip, grouped by date
        by_date = defaultdict(list)
        for t, tb in tiles.items():
            if not _bbox_overlap(tb, cbbox):
                continue
            for p in idx.get(tkey(t), []):
                by_date[p["date"]].append(p)
        if not by_date:
            continue
        cand = sorted(by_date.keys())

        pre_per_t, post_per_t = [], []
        for d in swe_dates:
            ps, pe = pretarget_window(d); qs, qe = posttarget_window(d, post_days)
            pre = [c for c in cand if ps <= datetime.strptime(c, "%Y-%m-%d") <= pe]
            post = [c for c in cand if qs <= datetime.strptime(c, "%Y-%m-%d") <= qe]
            pre_per_t.append(pre); post_per_t.append(post)
        S_pre = int(np.ceil(max((len(x) for x in pre_per_t), default=0) * args.margin))
        S_post = int(np.ceil(max((len(x) for x in post_per_t), default=0) * args.margin))
        if S_pre == 0 and S_post == 0:
            continue

        if args.dry_run:
            print(f"    chip_{ci}: S_pre={S_pre} S_post={S_post}")
            total += 1; continue

        alloc_arrays(cg, "s1_pretarget", len(dates), S_pre, chip_size,
                     "Oct1 -> target (incl.)")
        alloc_arrays(cg, "s1_posttarget", len(dates), S_post, chip_size,
                     f"target -> target+{post_days}d (incl.)")
        for t_idx in range(len(dates)):
            for base, dts, Smax in (("s1_pretarget", pre_per_t[t_idx], S_pre),
                                    ("s1_posttarget", post_per_t[t_idx], S_post)):
                if Smax == 0 or not dts:
                    continue
                slot = 0
                for dstr in dts:
                    if slot >= Smax:
                        break
                    scene = build_scene(by_date[dstr], args.cache_dir,
                                        lat, lon, chip_size)
                    if scene is None:
                        continue
                    dt = datetime.strptime(dstr, "%Y-%m-%d")
                    cg[base][t_idx, slot] = scene
                    cg[base + "_doy"][t_idx, slot] = dt.timetuple().tm_yday
                    cg[base + "_year"][t_idx, slot] = dt.year
                    slot += 1
                cg[base + "_count"][t_idx] = slot
        total += 1
        if (ci + 1) % 10 == 0:
            print(f"    [{name}] {ci+1}/{n_chips} chips")

    if do_write and not args.dry_run:
        zs.attrs["s1_processed"] = True
        zs.attrs["s1_processed_date"] = datetime.now().isoformat()
        zs.attrs["s1_params"] = {
            "bucket": args.bucket,
            "channels": ["VV", "VH", "local_incidence_angle"],
            "channel_units": "VV,VH: linear RTC gamma0; INC: degrees",
            "pretarget": "Oct 1 -> SWE date (incl.)",
            "posttarget": f"SWE date -> SWE date + {post_days} days (incl.)",
            "target_in_both_windows": True,
            "tiles_from": "HLS filenames overlapping watershed",
            "resampling": "bilinear onto chip 4326 grid; same-date tiles mosaicked",
        }
    print(f"[{name}] chips with S1: {total}/{n_chips}"
          f"{' (dry-run)' if args.dry_run else ''}")


# ---------------------------------------------------------------------------
def main():
    args = get_args()
    os.makedirs(args.cache_dir, exist_ok=True)
    s3 = None if args.ingest_only else make_s3_client(args.region)

    # HLS tile footprints (needed to pick S1 tiles). Ingest-only can reuse a
    # cached copy so it needs no HLS dir / network.
    hb_cache = os.path.join(args.cache_dir, "hls_tile_bounds.json")
    if args.ingest_only and os.path.exists(hb_cache):
        with open(hb_cache) as f:
            hls_bounds = {k: tuple(v) for k, v in json.load(f).items()}
    else:
        hls_bounds = hls_tile_bounds(args.hls_dir)
        with open(hb_cache, "w") as f:
            json.dump({k: list(v) for k, v in hls_bounds.items()}, f)
    print(f"HLS tiles found: {sorted(hls_bounds)}")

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
            process_watershed(zp, args, s3, hls_bounds)
        except Exception as e:
            import traceback
            print(f"[{zp}] FAILED: {type(e).__name__}: {e}")
            traceback.print_exc()


if __name__ == "__main__":
    main()