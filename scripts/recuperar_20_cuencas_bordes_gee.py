#!/usr/bin/env python3
# scripts/recuperar_20_cuencas_bordes_gee.py
"""
Recuperador DEM 30m (v3 — 100% `requests` puro, sin `/vsicurl/` ni permisos GEE IAM)
para completar al 100% las 20 cuencas transfronterizas faltantes (15 NSS3 + 5 NSS2)
en `public.matriz_maestra_fractal`.

Cascada resiliente sin dependencias de GDAL/libcurl remoto:
  1. **AWS Open Data SRTM 1-arcsec Skadi (`.hgt.gz`, 30 m exacto):**
     Solo 5 archivos (~6 MB c/u) cubren las 20 cuencas; se descargan 1 sola vez por
     HTTP estándar (`requests`) con reintentos, se cachean en SSD y se recortan en RAM
     con `gzip` + `numpy` (`>i2`, 3601×3601).
  2. **Respaldo ultraligero — AWS Open Data Terrarium Z12 PNG (~38 m, ~50 KB/tesela):**
     Si la red es muy lenta o falla `.hgt.gz`, descarga solo 2–6 teselas PNG diminutas
     (`elevation = R*256 + G + B/256 - 32768`), las reproyecta a EPSG:4326 y guarda
     el GeoTIFF local. (También selectable directo con `--fuente terrarium`).

Uso desde la raíz del repo:
  PYTHONPATH=frontend python3 scripts/recuperar_20_cuencas_bordes_gee.py --dry-run
  PYTHONPATH=frontend python3 scripts/recuperar_20_cuencas_bordes_gee.py
  PYTHONPATH=frontend python3 scripts/recuperar_20_cuencas_bordes_gee.py --fuente terrarium
"""

from __future__ import annotations

import argparse
import gzip
import io
import math
import os
import re
import sys
import time
from typing import Any, Dict, List, Optional, Set, Tuple

import geopandas as gpd
import numpy as np
import pandas as pd
from PIL import Image

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FRONTEND_DIR = os.path.join(ROOT_DIR, "frontend")
if FRONTEND_DIR not in sys.path:
    sys.path.insert(0, FRONTEND_DIR)

DEM_BORDES_CACHE_DIR = os.path.join(ROOT_DIR, ".cache_aleph_poligonos", "_dem_bordes_30m")
SKADI_BASE = "https://s3.amazonaws.com/elevation-tiles-prod/skadi"
TERRARIUM_BASE = "https://s3.amazonaws.com/elevation-tiles-prod/terrarium"
MERC_ORIGIN = 20037508.342789244


# ==============================================================================
# 1. DESCARGA Y RECORTE LOCAL DESDE AWS SKADI SRTM 30m (.hgt.gz)
# ==============================================================================
def listar_tiles_skadi_para_bbox(
    bbox_4326: Tuple[float, float, float, float],
    pad_deg: float = 0.008,
) -> List[Tuple[int, int, str, str]]:
    """
    Devuelve lista de `(lat_int, lon_int, tile_id, url_hgt_gz)` para las teselas 1°×1°
    SRTM 30m Skadi que cubren `bbox_4326` (+ margen `pad_deg`).
    """
    lon_min, lat_min, lon_max, lat_max = [float(x) for x in bbox_4326]
    lat_i0 = int(math.floor(lat_min - pad_deg))
    lat_i1 = int(math.floor(lat_max + pad_deg))
    lon_i0 = int(math.floor(lon_min - pad_deg))
    lon_i1 = int(math.floor(lon_max + pad_deg))

    out: List[Tuple[int, int, str, str]] = []
    for la in range(lat_i0, lat_i1 + 1):
        ns = f"{'N' if la >= 0 else 'S'}{abs(la):02d}"
        for lo in range(lon_i0, lon_i1 + 1):
            ew = f"{'E' if lo >= 0 else 'W'}{abs(lo):03d}"
            tid = f"{ns}{ew}"
            url = f"{SKADI_BASE}/{ns}/{tid}.hgt.gz"
            out.append((la, lo, tid, url))
    return out


def leer_hgt_gz_a_array(hgt_gz_path: str) -> np.ndarray:
    """Descomprime un `.hgt.gz` SRTM 1-arcsec (3601×3601) o 3-arcsec (1201×1201) a int16."""
    with gzip.open(hgt_gz_path, "rb") as f:
        raw = f.read()
    arr_1d = np.frombuffer(raw, dtype=">i2")
    n = int(round(math.sqrt(arr_1d.size)))
    if n * n != arr_1d.size or n not in (3601, 1201):
        raise ValueError(f"Tamaño HGT inesperado ({arr_1d.size} muestras en {hgt_gz_path})")
    return arr_1d.reshape((n, n)).astype(np.float32)


def _descargar_archivo_requests(url: str, dst_path: str, timeout_s: int = 35, reintentos: int = 2) -> Tuple[bool, str]:
    import requests

    if os.path.isfile(dst_path) and os.path.getsize(dst_path) > 512:
        return True, "caché"

    os.makedirs(os.path.dirname(dst_path), exist_ok=True)
    last_err = ""
    for intento in range(1, reintentos + 1):
        try:
            with requests.get(
                url,
                stream=True,
                timeout=(12, timeout_s),
                headers={"User-Agent": "SIHCLI-POTER-DEM/3.0"},
            ) as r:
                if r.status_code != 200:
                    last_err = f"HTTP {r.status_code}"
                    continue
                tmp = dst_path + ".tmp"
                with open(tmp, "wb") as f:
                    for chunk in r.iter_content(chunk_size=131072):
                        if chunk:
                            f.write(chunk)
                if os.path.getsize(tmp) > 512:
                    os.replace(tmp, dst_path)
                    return True, f"descargado ({os.path.getsize(dst_path)/1024/1024:.1f} MB)"
                last_err = "archivo vacío"
        except Exception as exc:
            last_err = str(exc)
            time.sleep(0.8 * intento)
    return False, last_err


def construir_geotiff_desde_skadi(
    geom_4326: Any,
    codigo: str,
    cache_dir: str = DEM_BORDES_CACHE_DIR,
    pad_deg: float = 0.008,
) -> Tuple[Optional[str], str]:
    """
    Descarga (1 sola vez por cuadrante 1°×1°) los `.hgt.gz` de AWS Skadi SRTM 30m,
    recorta/mosaica exactamente el bbox de la cuenca y guarda un GeoTIFF local EPSG:4326.
    """
    import rasterio
    from rasterio.transform import from_origin

    os.makedirs(cache_dir, exist_ok=True)
    slug = re.sub(r"[^A-Za-z0-9_-]", "_", str(codigo))
    tif_path = os.path.join(cache_dir, f"srtm30_{slug}.tif")

    if os.path.isfile(tif_path) and os.path.getsize(tif_path) > 1024:
        try:
            with rasterio.open(tif_path) as src:
                arr = src.read(1, masked=True)
                if int((~arr.mask).sum()) > 25:
                    return tif_path, f"caché SSD ({os.path.getsize(tif_path)/1024:.0f} KB)"
        except Exception:
            pass

    lon_min, lat_min, lon_max, lat_max = [float(x) for x in geom_4326.bounds]
    w_lon = lon_min - pad_deg
    s_lat = lat_min - pad_deg
    e_lon = lon_max + pad_deg
    n_lat = lat_max + pad_deg

    tiles = listar_tiles_skadi_para_bbox(geom_4326.bounds, pad_deg=pad_deg)
    skadi_dir = os.path.join(cache_dir, "_skadi_hgt")
    loaded_tiles: List[Tuple[int, int, np.ndarray]] = []
    for la, lo, tid, url in tiles:
        p_gz = os.path.join(skadi_dir, f"{tid}.hgt.gz")
        ok_dl, msg_dl = _descargar_archivo_requests(url, p_gz, timeout_s=45, reintentos=2)
        if not ok_dl:
            return None, f"Skadi {tid} falló ({msg_dl})"
        try:
            loaded_tiles.append((la, lo, leer_hgt_gz_a_array(p_gz)))
        except Exception as exc:
            try:
                os.remove(p_gz)
            except Exception:
                pass
            return None, f"Skadi {tid} corrupto ({exc})"

    # Mosaico en cuadrícula regular 1-arcsec (res = 1/3600°)
    n_grid = loaded_tiles[0][2].shape[0]
    step = 1.0 / float(n_grid - 1)
    n_cols = max(8, int(math.ceil((e_lon - w_lon) / step)) + 1)
    n_rows = max(8, int(math.ceil((n_lat - s_lat) / step)) + 1)

    out_arr = np.full((n_rows, n_cols), -9999.0, dtype=np.float32)
    # Coordenadas de centros de píxel de la salida
    lons_out = w_lon + np.arange(n_cols, dtype=np.float64) * step
    lats_out = n_lat - np.arange(n_rows, dtype=np.float64) * step

    for la, lo, t_arr in loaded_tiles:
        col_mask = (lons_out >= lo - 0.5 * step) & (lons_out <= lo + 1.0 + 0.5 * step)
        row_mask = (lats_out >= la - 0.5 * step) & (lats_out <= la + 1.0 + 0.5 * step)
        if not (col_mask.any() and row_mask.any()):
            continue
        c_idx_out = np.nonzero(col_mask)[0]
        r_idx_out = np.nonzero(row_mask)[0]
        t_cols = np.clip(np.round((lons_out[c_idx_out] - lo) / step).astype(int), 0, n_grid - 1)
        t_rows = np.clip(np.round(((la + 1.0) - lats_out[r_idx_out]) / step).astype(int), 0, n_grid - 1)
        sub_vals = t_arr[np.ix_(t_rows, t_cols)]
        sub_vals = np.where((sub_vals <= -32000.0) | (~np.isfinite(sub_vals)), -9999.0, sub_vals)
        out_arr[np.ix_(r_idx_out, c_idx_out)] = sub_vals

    valid_m = (out_arr > -500.0) & (out_arr < 9000.0)
    if int(np.count_nonzero(valid_m)) <= 25:
        return None, "Recorte Skadi SRTM sin suficientes píxeles válidos"

    tf = from_origin(w_lon - 0.5 * step, n_lat + 0.5 * step, step, step)
    tmp_p = tif_path + ".tmp"
    with rasterio.open(
        tmp_p,
        "w",
        driver="GTiff",
        height=n_rows,
        width=n_cols,
        count=1,
        dtype="float32",
        crs="EPSG:4326",
        transform=tf,
        nodata=-9999.0,
        compress="deflate",
    ) as dst:
        dst.write(out_arr, 1)
    os.replace(tmp_p, tif_path)

    zmin = float(np.min(out_arr[valid_m]))
    zmax = float(np.max(out_arr[valid_m]))
    return tif_path, f"SRTM Skadi 30m ({len(loaded_tiles)} tile · {os.path.getsize(tif_path)/1024:.0f} KB · Z={zmin:.0f}-{zmax:.0f}m)"


# ==============================================================================
# 2. RESPALDO ULTRALIGERO: AWS TERRARIUM Z12 PNG (~38 m, ~50 KB/tesela)
# ==============================================================================
def _lonlat_a_tile_xyz(lon: float, lat: float, z: int) -> Tuple[int, int]:
    n = 2 ** z
    x = int(math.floor((lon + 180.0) / 360.0 * n))
    lat_r = math.radians(max(-85.0511, min(85.0511, lat)))
    y = int(math.floor((1.0 - math.log(math.tan(lat_r) + 1.0 / math.cos(lat_r)) / math.pi) / 2.0 * n))
    return max(0, min(n - 1, x)), max(0, min(n - 1, y))


def decodificar_terrarium_rgb(rgb_arr: np.ndarray) -> np.ndarray:
    """Decodifica píxeles RGB Terrarium (Mapzen/AWS) a elevación en metros (float32)."""
    r = rgb_arr[:, :, 0].astype(np.float32)
    g = rgb_arr[:, :, 1].astype(np.float32)
    b = rgb_arr[:, :, 2].astype(np.float32)
    return (r * 256.0 + g + b / 256.0) - 32768.0


def construir_geotiff_desde_terrarium(
    geom_4326: Any,
    codigo: str,
    cache_dir: str = DEM_BORDES_CACHE_DIR,
    zoom: int = 12,
    pad_deg: float = 0.008,
) -> Tuple[Optional[str], str]:
    """
    Descarga teselas PNG Terrarium (~50 KB c/u) desde AWS S3 usando `requests`,
    decodifica la elevación en metros y guarda un GeoTIFF local en EPSG:3857.
    """
    import rasterio
    from rasterio.transform import from_origin

    os.makedirs(cache_dir, exist_ok=True)
    slug = re.sub(r"[^A-Za-z0-9_-]", "_", str(codigo))
    tif_path = os.path.join(cache_dir, f"terr_z{zoom}_{slug}.tif")

    if os.path.isfile(tif_path) and os.path.getsize(tif_path) > 1024:
        try:
            with rasterio.open(tif_path) as src:
                arr = src.read(1, masked=True)
                if int((~arr.mask).sum()) > 25:
                    return tif_path, f"caché Terrarium SSD ({os.path.getsize(tif_path)/1024:.0f} KB)"
        except Exception:
            pass

    lon_min, lat_min, lon_max, lat_max = [float(x) for x in geom_4326.bounds]
    x0, y0 = _lonlat_a_tile_xyz(lon_min - pad_deg, lat_max + pad_deg, zoom)
    x1, y1 = _lonlat_a_tile_xyz(lon_max + pad_deg, lat_min - pad_deg, zoom)

    nx = x1 - x0 + 1
    ny = y1 - y0 + 1
    mosaic = np.full((ny * 256, nx * 256), -9999.0, dtype=np.float32)
    tile_dir = os.path.join(cache_dir, f"_terrarium_z{zoom}")

    n_ok_tiles = 0
    for ty in range(y0, y1 + 1):
        for tx in range(x0, x1 + 1):
            p_png = os.path.join(tile_dir, f"{zoom}_{tx}_{ty}.png")
            url = f"{TERRARIUM_BASE}/{zoom}/{tx}/{ty}.png"
            ok_dl, msg_dl = _descargar_archivo_requests(url, p_png, timeout_s=20, reintentos=2)
            if not ok_dl:
                return None, f"Terrarium tile {zoom}/{tx}/{ty} falló ({msg_dl})"
            img = Image.open(p_png).convert("RGB")
            elev = decodificar_terrarium_rgb(np.asarray(img))
            r0 = (ty - y0) * 256
            c0 = (tx - x0) * 256
            mosaic[r0 : r0 + 256, c0 : c0 + 256] = elev
            n_ok_tiles += 1

    valid_m = (mosaic > -500.0) & (mosaic < 9000.0) & np.isfinite(mosaic)
    if int(np.count_nonzero(valid_m)) <= 25:
        return None, "Mosaico Terrarium sin píxeles válidos"

    # Georreferencia exacta en EPSG:3857 (Web Mercator)
    n_tiles_z = float(2 ** zoom)
    tile_m = (2.0 * MERC_ORIGIN) / n_tiles_z
    px_m = tile_m / 256.0
    west_m = -MERC_ORIGIN + x0 * tile_m
    north_m = MERC_ORIGIN - y0 * tile_m
    tf = from_origin(west_m, north_m, px_m, px_m)

    tmp_p = tif_path + ".tmp"
    with rasterio.open(
        tmp_p,
        "w",
        driver="GTiff",
        height=int(mosaic.shape[0]),
        width=int(mosaic.shape[1]),
        count=1,
        dtype="float32",
        crs="EPSG:3857",
        transform=tf,
        nodata=-9999.0,
        compress="deflate",
    ) as dst:
        dst.write(mosaic, 1)
    os.replace(tmp_p, tif_path)

    zmin = float(np.min(mosaic[valid_m]))
    zmax = float(np.max(mosaic[valid_m]))
    return tif_path, f"Terrarium Z{zoom} ({n_ok_tiles} PNG · {os.path.getsize(tif_path)/1024:.0f} KB · Z={zmin:.0f}-{zmax:.0f}m)"


def obtener_dem_para_cuenca(
    geom_4326: Any,
    codigo: str,
    fuente: str = "auto",
) -> Tuple[Optional[str], str]:
    """Obtiene el GeoTIFF recortado usando Skadi SRTM 30m y/o Terrarium Z12 (100% requests)."""
    if fuente == "terrarium":
        return construir_geotiff_desde_terrarium(geom_4326, codigo, zoom=12)

    if fuente == "skadi":
        return construir_geotiff_desde_skadi(geom_4326, codigo)

    # Modo auto: intenta Skadi 30m exacto y, si la señal falla, cae a Terrarium Z12 (~200 KB)
    tif_p, msg = construir_geotiff_desde_skadi(geom_4326, codigo)
    if tif_p:
        return tif_p, msg
    print(f"    ↪ Aviso Skadi ({msg}); cambiando a respaldo ultraligero Terrarium Z12...")
    return construir_geotiff_desde_terrarium(geom_4326, codigo, zoom=12)


# ==============================================================================
# 3. DETECCIÓN DE PENDIENTES Y PUBLICACIÓN EN `public.matriz_maestra_fractal`
# ==============================================================================
def formatear_nombre_unidad(nombre_raw: Any, codigo: str, nivel_corto: str) -> str:
    cod = str(codigo).strip()
    nom = str(nombre_raw or "").strip()
    if not nom or nom.lower() in ("none", "nan", "null"):
        nom = "Q. SN" if nivel_corto == "NSS3" else "SN"
    if f"({cod})" in nom:
        return nom
    return f"{nom} ({cod})"


def detectar_cuencas_faltantes(gdf_cuencas: gpd.GeoDataFrame, cods_presentes: Set[str]) -> List[Dict[str, Any]]:
    cmap = {c.lower(): c for c in gdf_cuencas.columns}
    specs = [
        ("NSS3", "cuenca_nss3_unica", "nss3", "nom_nss3"),
        ("NSS2", "cuenca_nss2_unica", "nss2", "nom_nss2"),
    ]
    pendientes: List[Dict[str, Any]] = []

    for niv_corto, niv_sql, col_c_low, col_n_low in specs:
        if col_c_low not in cmap:
            continue
        col_c = cmap[col_c_low]
        col_n = cmap.get(col_n_low)
        sub = gdf_cuencas[gdf_cuencas[col_c].notna()].copy()
        sub["_cod"] = sub[col_c].astype(str).str.strip()
        sub = sub[sub["_cod"] != ""]
        sub["_nom"] = sub[col_n].astype(str).str.strip() if col_n else ""

        falt_raw = sub[~sub["_cod"].isin(cods_presentes)].copy()
        if falt_raw.empty:
            continue

        falt = falt_raw[["_cod", "_nom", "geometry"]].dissolve(by="_cod", aggfunc={"_nom": "first"}).reset_index()
        falt_m = falt.to_crs(epsg=3116)
        for idx, r in falt.iterrows():
            cod = str(r["_cod"]).strip()
            nom_fmt = formatear_nombre_unidad(r["_nom"], cod, niv_corto)
            area_km2 = float(falt_m.loc[idx, "geometry"].area) / 1e6
            pendientes.append({
                "nivel_corto": niv_corto,
                "nivel_sql": niv_sql,
                "codigo": cod,
                "unidad_analisis": nom_fmt,
                "area_km2": round(area_km2, 2),
                "geometry": r.geometry,
            })
    return pendientes


def _buscar_cobertura_local() -> Optional[str]:
    for cand in (
        os.path.join(FRONTEND_DIR, "data", "Cob25m_WGS84.tiff"),
        os.path.join(FRONTEND_DIR, "data", "Cob2026_Antioquia.tif"),
        os.path.join(ROOT_DIR, "Cob25m_WGS84.tiff"),
    ):
        if os.path.isfile(cand) and os.path.getsize(cand) > 1024:
            return cand
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description="Completa cuencas NSS3/NSS2 faltantes en matriz_maestra_fractal (AWS Skadi SRTM 30m + Terrarium Z12).")
    parser.add_argument("--dry-run", action="store_true", help="Lista las cuencas pendientes y sus cuadrantes sin escribir en Supabase.")
    parser.add_argument("--fuente", choices=["auto", "skadi", "terrarium"], default="auto", help="Fuente DEM: auto (Skadi 30m -> Terrarium Z12), skadi o terrarium.")
    parser.add_argument("--max-dim", type=int, default=256, help="Resolución matricial estándar (default: 256).")
    parser.add_argument("--percentil-d8", type=float, default=94.5, help="Percentil umbral D8 estándar (default: 94.5).")
    parser.add_argument("--limit", type=int, default=0, help="Límite opcional de unidades a procesar (0 = todas).")
    args = parser.parse_args()

    from sqlalchemy import text
    from modules.aleph_fast_loader import leer_cache_sql_disco
    from modules.db_manager import get_engine
    from modules.fractal_hydro_risk import evaluar_unidad_para_matriz_maestra
    from modules.fractal_matriz_db import guardar_lote_matriz_maestra_supabase

    print("1) Leyendo cuencas desde caché SSD local...")
    gdf_cuencas = leer_cache_sql_disco("SELECT * FROM cuencas", geom_col="geometry", permitir_expirado=True)
    if gdf_cuencas is None or gdf_cuencas.empty:
        print("❌ No se encontró el caché SSD de `cuencas` en `.cache_aleph_poligonos/`.")
        return 1
    gdf_cuencas = gdf_cuencas.set_crs(epsg=4326, allow_override=True)

    print("2) Consultando unidades existentes en `public.matriz_maestra_fractal`...")
    engine = get_engine()
    with engine.begin() as conn:
        df_mmf = pd.read_sql(text("SELECT nivel_analisis, unidad_analisis FROM public.matriz_maestra_fractal"), conn)

    cods_presentes: Set[str] = set()
    for v in df_mmf["unidad_analisis"].dropna().astype(str):
        s = v.strip()
        cods_presentes.add(s)
        for m in re.findall(r"\(([^()]+)\)", s):
            cods_presentes.add(m.strip())
        for m in re.findall(r"\b\d{4}-\d{2}-\d{2}(?:-\d{2})?\b", s):
            cods_presentes.add(m.strip())

    pendientes = detectar_cuencas_faltantes(gdf_cuencas, cods_presentes)
    n_nss3 = sum(1 for x in pendientes if x["nivel_corto"] == "NSS3")
    n_nss2 = sum(1 for x in pendientes if x["nivel_corto"] == "NSS2")
    print(f"   → Pendientes detectadas: {len(pendientes)} ({n_nss3} NSS3 · {n_nss2} NSS2)")
    if not pendientes:
        print("✅ ¡Cobertura al 100%! No faltan unidades NSS3 ni NSS2.")
        return 0

    if args.limit and args.limit > 0:
        pendientes = pendientes[: args.limit]

    if args.dry_run:
        print(f"\n=== DRY-RUN (fuente={args.fuente}) ===")
        for idx, item in enumerate(pendientes, 1):
            tids = [t[2] for t in listar_tiles_skadi_para_bbox(item["geometry"].bounds)]
            print(f"  {idx:2d}. [{item['nivel_sql']}] {item['unidad_analisis']} ({item['area_km2']:.2f} km²) -> skadi={tids}")
        return 0

    path_cov = _buscar_cobertura_local()
    print(f"3) Procesando {len(pendientes)} cuencas (fuente={args.fuente}, max_dim={args.max_dim}, D8={args.percentil_d8}%)...")

    n_ok, n_err = 0, 0
    t_all = time.time()
    for idx, item in enumerate(pendientes, 1):
        t0 = time.time()
        tag = f"[{idx:2d}/{len(pendientes)}] {item['nivel_corto']} · {item['unidad_analisis']}"
        tif_path, msg_dem = obtener_dem_para_cuenca(item["geometry"], item["codigo"], fuente=args.fuente)
        if not tif_path:
            print(f"  ❌ {tag} -> {msg_dem}")
            n_err += 1
            continue

        try:
            gdf_u = gpd.GeoDataFrame(
                [{"unidad_analisis": item["unidad_analisis"], "codigo": item["codigo"]}],
                geometry=[item["geometry"]],
                crs="EPSG:4326",
            )
            fila = evaluar_unidad_para_matriz_maestra(
                gdf_unidad=gdf_u,
                nombre_unidad=item["unidad_analisis"],
                path_dem=tif_path,
                path_cov=path_cov,
                percentil_drenaje=float(args.percentil_d8),
                max_dim=int(args.max_dim),
            )
            df_one = pd.DataFrame([fila])
            ok_db, msg_db, n_ins = guardar_lote_matriz_maestra_supabase(
                df_lote=df_one,
                nivel_analisis=item["nivel_sql"],
                catalogo_origen="public.cuencas",
                resolucion_px=int(args.max_dim),
                umbral_d8_pct=float(args.percentil_d8),
            )
            if ok_db and n_ins >= 1:
                d2d = fila.get("D2D_Fractal") or fila.get("d2d_fractal") or "—"
                itmf = fila.get("Indice_Torrencialidad_ITMF") or fila.get("indice_torrencialidad_itmf") or "—"
                print(f"  ✅ {tag} | {msg_dem} | D2D={d2d} · ITMF={itmf} | UPSERT OK ({time.time()-t0:.1f}s)")
                n_ok += 1
            else:
                print(f"  ❌ {tag} -> Error UPSERT: {msg_db}")
                n_err += 1
        except Exception as exc:
            print(f"  ❌ {tag} -> Error morfométrico: {exc}")
            n_err += 1

    print(f"\n=== RESUMEN FINAL ({time.time()-t_all:.1f}s) ===")
    print(f"  ✅ Publicadas en public.matriz_maestra_fractal: {n_ok}/{len(pendientes)}")
    if n_err:
        print(f"  ⚠️ Fallidas (re-ejecuta para reintentar solo las pendientes): {n_err}")

    with engine.begin() as conn:
        df_fin = pd.read_sql(
            text(
                "SELECT nivel_analisis, COUNT(*) AS filas "
                "FROM public.matriz_maestra_fractal "
                "WHERE nivel_analisis IN ('cuenca_nss3_unica', 'cuenca_nss2_unica') "
                "GROUP BY 1 ORDER BY 1"
            ),
            conn,
        )
    print("\nConteo actualizado en `public.matriz_maestra_fractal`:")
    print(df_fin.to_string(index=False))
    return 0 if n_err == 0 else 3


if __name__ == "__main__":
    sys.exit(main())
