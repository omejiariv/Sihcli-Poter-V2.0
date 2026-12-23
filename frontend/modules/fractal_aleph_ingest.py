# frontend/modules/fractal_aleph_ingest.py
"""
Fase 5A — Motor de Ingesta Directa (1 Clic) desde el Polígono Activo de Aleph
y los Rasters Locales de SIHCLI-POTER (DEM y Cob2026_Actualizada.tif).

Permite extraer, recortar al polígono activo y enviar directo al Laboratorio Fractal
con georreferenciación exacta WGS84 (EPSG:4326) y escala física automática en km:
  1. Red Hídrica / Drenaje D8 (desde DEM con relleno morfológico de depresiones).
  2. Relieve, Curvas y Lineamientos Estructurales (desde DEM: crestas/pendiente/hillshade).
  3. Mosaico de Bosque y Vegetación Natural (desde Cob2026_Actualizada.tif).
  4. Huella Urbana e Interfase Verde–Gris (desde Cob2026_Actualizada.tif).

Sin dependencias de Streamlit para pruebas unitarias y reutilización CLI.
"""

from __future__ import annotations

import glob
import io
import math
import os
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
from PIL import Image
from scipy import ndimage
from skimage import morphology


# ==============================================================================
# 1. AUTO-DESCUBRIMIENTO DE RASTERS LOCALES DE SIHCLI-POTER
# ==============================================================================
def _buscar_archivo_por_patrones(carpetas: List[str], patrones: List[str]) -> Optional[str]:
    """Busca el primer archivo existente recorriendo carpetas candidatas y patrones glob."""
    vistos = set()
    for base in carpetas:
        if not base or not os.path.isdir(base):
            continue
        base_abs = os.path.abspath(base)
        if base_abs in vistos:
            continue
        vistos.add(base_abs)
        for pat in patrones:
            # Búsqueda directa y hasta 2 niveles de profundidad
            for sub in ("", "*", os.path.join("*", "*")):
                ruta_g = os.path.join(base_abs, sub, pat) if sub else os.path.join(base_abs, pat)
                matches = sorted(glob.glob(ruta_g))
                for m in matches:
                    if os.path.isfile(m):
                        return m
    return None


def localizar_rasters_sihcli(
    path_cov_hint: Optional[str] = None,
    path_dem_hint: Optional[str] = None,
    session_state: Optional[Dict[str, Any]] = None,
) -> Dict[str, Optional[str]]:
    """
    Localiza automáticamente `Cob2026_Actualizada.tif` y el DEM del proyecto
    revisando pistas explícitas, `st.session_state` y directorios estándar.
    """
    st_s = session_state or {}

    def _valid(p: Any) -> Optional[str]:
        if isinstance(p, str) and p.strip() and os.path.isfile(p.strip()):
            return os.path.abspath(p.strip())
        return None

    cov_path = _valid(path_cov_hint)
    dem_path = _valid(path_dem_hint)

    if not cov_path:
        for k in ("path_cov", "ruta_coberturas", "cob_raster_path", "path_cov_seea"):
            cov_path = _valid(st_s.get(k))
            if cov_path:
                break
    if not dem_path:
        for k in ("path_dem", "ruta_dem", "dem_raster_path", "path_dem_seea"):
            dem_path = _valid(st_s.get(k))
            if dem_path:
                break

    mod_dir = os.path.dirname(os.path.abspath(__file__))
    fe_dir = os.path.dirname(mod_dir)
    root_dir = os.path.dirname(fe_dir)
    carpetas = [
        os.path.join(fe_dir, "data"),
        os.path.join(root_dir, "data"),
        os.path.join(fe_dir, "assets"),
        os.path.join(root_dir, "assets"),
        os.path.join(os.getcwd(), "data"),
        os.path.join(os.getcwd(), "frontend", "data"),
        fe_dir,
        root_dir,
    ]

    if not cov_path:
        cov_path = _buscar_archivo_por_patrones(
            carpetas,
            [
                "Cob2026_Actualizada.tif",
                "*Cob2026*.tif",
                "*Cobertura*.tif",
                "*cobertura*.tif",
                "*LandCover*.tif",
            ],
        )

    if not dem_path:
        dem_path = _buscar_archivo_por_patrones(
            carpetas,
            [
                "*DEM*.tif",
                "*dem*.tif",
                "*SRTM*.tif",
                "*ALOS*.tif",
                "*Elev*.tif",
                "*MDE*.tif",
            ],
        )

    return {"path_cov": cov_path, "path_dem": dem_path}


# ==============================================================================
# 2. EXTRACCIÓN HIDROLÓGICA D8 Y RELIEVE DESDE ARRAYS DEM (NUMPY/SCIPY PURO)
# ==============================================================================
def _rellenar_depresiones_dem(dem_clean: np.ndarray, valid_mask: np.ndarray) -> np.ndarray:
    """
    Rellena sumideros/depresiones espurias del DEM mediante reconstrucción morfológica
    por erosión desde los bordes de la máscara válida (rápido y exacto en C).
    """
    if not np.any(valid_mask):
        return dem_clean.copy()

    z_min = float(np.nanmin(dem_clean[valid_mask]))
    z_max = float(np.nanmax(dem_clean[valid_mask]))
    if z_max <= z_min:
        return dem_clean.copy()

    dem_work = np.where(valid_mask, dem_clean, z_max + 50.0).astype(np.float64)

    # Identificar borde de salida de la máscara válida
    borde_mask = valid_mask & (~morphology.binary_erosion(valid_mask))
    borde_mask[0, :] |= valid_mask[0, :]
    borde_mask[-1, :] |= valid_mask[-1, :]
    borde_mask[:, 0] |= valid_mask[:, 0]
    borde_mask[:, -1] |= valid_mask[:, -1]

    seed = np.full_like(dem_work, z_max + 50.0)
    seed[borde_mask] = dem_work[borde_mask]

    filled = morphology.reconstruction(seed, dem_work, method="erosion")
    # Gradiente infinitesimal de desempate sobre zonas planas hacia el borde más cercano
    dist_borde = ndimage.distance_transform_edt(valid_mask)
    filled = filled + dist_borde * 1e-4
    return filled


def calcular_red_drenaje_d8_desde_dem(
    dem_arr: np.ndarray,
    valid_mask: np.ndarray,
    pixel_size_m: float = 30.0,
    percentil_umbral: float = 95.0,
) -> Dict[str, Any]:
    """
    Calcula dirección de flujo D8 y acumulación de flujo aguas arriba sobre un DEM
    recortado (<= 512×512 px) en <0.5 s sin librerías pesadas externas.
    """
    h, w = dem_arr.shape
    mask = valid_mask & np.isfinite(dem_arr)
    n_valid = int(np.count_nonzero(mask))
    if n_valid < 64:
        return {
            "acc": np.zeros((h, w), dtype=np.float32),
            "stream_mask": np.zeros((h, w), dtype=bool),
            "umbral_celdas": 0.0,
        }

    # Suavizado ligero para reducir ruido de cuantización del DEM
    z_med = float(np.nanmedian(dem_arr[mask]))
    dem_tmp = np.where(mask, dem_arr, z_med).astype(np.float64)
    dem_smooth = ndimage.gaussian_filter(dem_tmp, sigma=0.7)
    dem_fill = _rellenar_depresiones_dem(dem_smooth, mask)

    # Vecindad D8: (dy, dx, distancia relativa)
    vecinos = [
        (-1, 0, 1.0),
        (1, 0, 1.0),
        (0, -1, 1.0),
        (0, 1, 1.0),
        (-1, -1, math.sqrt(2.0)),
        (-1, 1, math.sqrt(2.0)),
        (1, -1, math.sqrt(2.0)),
        (1, 1, math.sqrt(2.0)),
    ]

    # Encontrar el vecino de máxima pendiente descendente para cada píxel (vectorizado)
    best_slope = np.zeros((h, w), dtype=np.float64)
    recv_idx = np.full((h, w), -1, dtype=np.int32)
    z_pad = np.pad(dem_fill, 1, mode="constant", constant_values=np.nan)
    m_pad = np.pad(mask, 1, mode="constant", constant_values=False)

    idx_grid = np.arange(h * w, dtype=np.int32).reshape(h, w)
    idx_pad = np.pad(idx_grid, 1, mode="constant", constant_values=-1)

    for dy, dx, dist_f in vecinos:
        z_nb = z_pad[1 + dy : 1 + dy + h, 1 + dx : 1 + dx + w]
        m_nb = m_pad[1 + dy : 1 + dy + h, 1 + dx : 1 + dx + w]
        i_nb = idx_pad[1 + dy : 1 + dy + h, 1 + dx : 1 + dx + w]
        slope = np.where(mask & m_nb, (dem_fill - z_nb) / dist_f, -1.0)
        mejor = slope > best_slope
        best_slope = np.where(mejor, slope, best_slope)
        recv_idx = np.where(mejor, i_nb, recv_idx)

    # Acumulación exacta recorriendo celdas válidas de mayor a menor elevación
    flat_z = dem_fill.ravel()
    flat_mask = mask.ravel()
    flat_recv = recv_idx.ravel()
    valid_indices = np.flatnonzero(flat_mask)
    orden = valid_indices[np.argsort(flat_z[valid_indices])[::-1]]

    acc = np.zeros(h * w, dtype=np.float64)
    acc[valid_indices] = 1.0
    for u in orden:
        r = flat_recv[u]
        if r >= 0:
            acc[r] += acc[u]

    acc_2d = acc.reshape(h, w)
    vals_acc = acc_2d[mask]
    pct = float(np.clip(percentil_umbral, 85.0, 99.2))
    thr = max(6.0, float(np.percentile(vals_acc, pct)))
    stream_mask = mask & (acc_2d >= thr)
    stream_mask = morphology.remove_small_objects(stream_mask, min_size=12)

    return {
        "acc": acc_2d.astype(np.float32),
        "stream_mask": stream_mask,
        "umbral_celdas": round(thr, 1),
        "area_drenaje_umbral_ha": round(thr * (pixel_size_m ** 2) / 10000.0, 2),
    }


def renderizar_capa_hidrografia_png(
    dem_arr: np.ndarray,
    valid_mask: np.ndarray,
    pixel_size_m: float = 30.0,
    percentil_umbral: float = 95.0,
) -> Tuple[bytes, Dict[str, Any]]:
    """Renderiza una imagen nítida de red de drenaje D8 (azul oscuro sobre fondo claro)."""
    res_d8 = calcular_red_drenaje_d8_desde_dem(
        dem_arr, valid_mask, pixel_size_m=pixel_size_m, percentil_umbral=percentil_umbral
    )
    h, w = dem_arr.shape
    acc = res_d8["acc"]
    st_mask = res_d8["stream_mask"]

    # Fondo muy claro (óptimo para segmentación contraluz/red_lineal)
    img_rgb = np.full((h, w, 3), 248, dtype=np.uint8)
    # Silueta tenue del territorio para referencia visual (sin activar umbral Otsu)
    img_rgb[valid_mask] = [238, 244, 248]

    if np.any(st_mask):
        # Escalonar el grosor del cauce según log(acumulación) (jerarquía fluvial real)
        log_acc = np.log1p(np.where(st_mask, acc, 0.0))
        v_pos = log_acc[st_mask]
        q65 = float(np.percentile(v_pos, 65))
        q90 = float(np.percentile(v_pos, 90))

        cauce_fino = st_mask
        cauce_medio = morphology.binary_dilation(st_mask & (log_acc >= q65), morphology.disk(1))
        cauce_ppal = morphology.binary_dilation(st_mask & (log_acc >= q90), morphology.disk(2))

        img_rgb[cauce_fino] = [18, 86, 130]
        img_rgb[cauce_medio] = [10, 62, 102]
        img_rgb[cauce_ppal] = [6, 38, 72]

    buf = io.BytesIO()
    Image.fromarray(img_rgb).save(buf, format="PNG", optimize=True)
    meta = {
        "n_px_red": int(np.count_nonzero(st_mask)),
        "umbral_celdas": res_d8["umbral_celdas"],
        "area_drenaje_umbral_ha": res_d8.get("area_drenaje_umbral_ha"),
    }
    return buf.getvalue(), meta


def renderizar_capa_relieve_png(
    dem_arr: np.ndarray,
    valid_mask: np.ndarray,
    pixel_size_m: float = 30.0,
    estilo: str = "lineamientos_crestas",
) -> Tuple[bytes, Dict[str, Any]]:
    """
    Renderiza el relieve del territorio desde el DEM:
      - 'lineamientos_crestas': extrae crestas topográficas, cambios bruscos de pendiente
        y curvas de nivel (óptimo para D₂D, P21 y Rosa de Orientaciones estructurales).
      - 'sombreado_hillshade': mapa de sombreado analítico clásico (azimut 315°, alt 45°).
    """
    h, w = dem_arr.shape
    mask = valid_mask & np.isfinite(dem_arr)
    img_rgb = np.full((h, w, 3), 246, dtype=np.uint8)
    if np.count_nonzero(mask) < 64:
        buf = io.BytesIO()
        Image.fromarray(img_rgb).save(buf, format="PNG")
        return buf.getvalue(), {"z_min_m": None, "z_max_m": None}

    z_min = float(np.nanmin(dem_arr[mask]))
    z_max = float(np.nanmax(dem_arr[mask]))
    z_med = float(np.nanmedian(dem_arr[mask]))
    dem_s = ndimage.gaussian_filter(np.where(mask, dem_arr, z_med).astype(np.float64), sigma=1.0)
    gy, gx = np.gradient(dem_s, max(1.0, float(pixel_size_m)))
    slope_rad = np.arctan(np.hypot(gx, gy))

    if estilo == "sombreado_hillshade":
        az = math.radians(315.0)
        alt = math.radians(45.0)
        aspect = np.arctan2(-gx, gy)
        hs = (
            math.sin(alt) * np.cos(slope_rad)
            + math.cos(alt) * np.sin(slope_rad) * np.cos(az - aspect)
        )
        hs_u8 = np.clip((hs + 1.0) * 127.5, 15, 245).astype(np.uint8)
        for ch in range(3):
            img_rgb[:, :, ch] = np.where(mask, hs_u8, 248)
    else:
        # Extracción de crestas/escarpes (curvatura Laplaciana + rupturas de pendiente + curvas)
        img_rgb[mask] = [242, 239, 232]
        lap = ndimage.laplace(dem_s)
        abs_lap = np.abs(lap)
        thr_lap = float(np.percentile(abs_lap[mask], 88)) if np.any(mask) else 1.0
        crestas = mask & (abs_lap >= max(1e-4, thr_lap))

        # Curvas de nivel discretas (~12 niveles equidistantes)
        rango_z = max(10.0, z_max - z_min)
        paso_c = rango_z / 12.0
        niveles = np.floor((dem_s - z_min) / paso_c)
        curvas = mask & (
            (niveles != np.roll(niveles, 1, axis=0)) | (niveles != np.roll(niveles, 1, axis=1))
        )
        # Limpiar borde del polígono
        interior = morphology.binary_erosion(mask, morphology.disk(2))
        trazas = (crestas | curvas) & interior
        trazas = morphology.remove_small_objects(trazas, min_size=10)
        img_rgb[curvas & interior] = [110, 82, 52]
        img_rgb[crestas & interior] = [52, 36, 22]

    buf = io.BytesIO()
    Image.fromarray(img_rgb).save(buf, format="PNG", optimize=True)
    return buf.getvalue(), {
        "z_min_m": round(z_min, 1),
        "z_max_m": round(z_max, 1),
        "pendiente_media_pct": round(float(np.nanmean(np.tan(slope_rad[mask]) * 100.0)), 1),
    }


def renderizar_capa_cobertura_png(
    cov_arr: np.ndarray,
    valid_mask: np.ndarray,
    objetivo_mask: np.ndarray,
    color_objetivo: Tuple[int, int, int] = (22, 92, 52),
    color_fondo_poligono: Tuple[int, int, int] = (238, 242, 236),
) -> Tuple[bytes, Dict[str, Any]]:
    """Renderiza una capa binaria nítida de cobertura (bosque o huella urbana) sobre fondo claro."""
    h, w = cov_arr.shape
    img_rgb = np.full((h, w, 3), 248, dtype=np.uint8)
    img_rgb[valid_mask] = list(color_fondo_poligono)
    obj = valid_mask & objetivo_mask
    img_rgb[obj] = list(color_objetivo)

    pct_obj = float(np.count_nonzero(obj) / max(1, int(np.count_nonzero(valid_mask))) * 100.0)
    buf = io.BytesIO()
    Image.fromarray(img_rgb).save(buf, format="PNG", optimize=True)
    return buf.getvalue(), {
        "pct_objetivo_uea": round(pct_obj, 2),
        "n_px_objetivo": int(np.count_nonzero(obj)),
    }


# ==============================================================================
# 3. ORQUESTADOR DE RECORTE RASTER SOBRE POLÍGONO ALEPH (CON BBOX WGS84 EXACTO)
# ==============================================================================
def _leer_y_recortar_raster_a_poligono(
    path_raster: str,
    gdf_poligono: Any,
    max_dim: int = 512,
    es_cobertura: bool = False,
) -> Dict[str, Any]:
    """
    Abre un GeoTIFF, lo recorta exactamente al polígono Aleph, submuestrea a <= max_dim
    para proteger RAM en Streamlit Cloud y calcula el BBox exacto en WGS84 (EPSG:4326).
    """
    import rasterio
    from rasterio.features import geometry_mask
    from rasterio.mask import mask as rio_mask
    from rasterio.warp import transform_bounds

    z = gdf_poligono.copy()
    if z.crs is None:
        z = z.set_crs(epsg=4326)
    z["geometry"] = z.geometry.buffer(0)

    with rasterio.open(path_raster) as src:
        crs_src = src.crs if src.crs else rasterio.crs.CRS.from_string("EPSG:3116")
        z_src = z.to_crs(crs_src)
        nodata_src = src.nodata if src.nodata is not None else (255 if es_cobertura else -9999.0)

        out_img, out_tf = rio_mask(src, z_src.geometry, crop=True, filled=True, nodata=nodata_src)
        arr_raw = out_img[0]
        h0, w0 = arr_raw.shape

        poly_mask_full = ~geometry_mask(
            z_src.geometry,
            out_shape=(h0, w0),
            transform=out_tf,
            invert=False,
        )
        if np.isnan(nodata_src):
            valid_full = poly_mask_full & np.isfinite(arr_raw)
        else:
            valid_full = poly_mask_full & (arr_raw != nodata_src)

        if es_cobertura:
            try:
                from modules import land_cover as lc
                arr_raw = lc.homologar_leyenda_satelite(arr_raw, nodata_val=nodata_src)
            except Exception:
                pass
            arr_raw = np.where(valid_full, arr_raw, 0)

        # Calcular bounds exactos de la ventana recortada en WGS84
        left = float(out_tf[2])
        top = float(out_tf[5])
        right = left + float(out_tf[0]) * w0
        bottom = top + float(out_tf[4]) * h0
        lon_min, lat_min, lon_max, lat_max = transform_bounds(
            crs_src, "EPSG:4326", min(left, right), min(bottom, top), max(left, right), max(bottom, top)
        )

        # Tamaño de píxel en metros
        res_x = abs(float(out_tf[0]))
        res_y = abs(float(out_tf[4]))
        if crs_src.is_geographic:
            lat_mid = 0.5 * (lat_min + lat_max)
            px_m = math.sqrt((res_x * 111320.0 * max(0.2, math.cos(math.radians(lat_mid)))) * (res_y * 110574.0))
        else:
            px_m = math.sqrt(res_x * res_y)

    # Submuestreo seguro para trabajar en <= max_dim px
    factor = max(1, int(math.ceil(max(h0, w0) / float(max_dim))))
    if factor > 1:
        arr_work = arr_raw[::factor, ::factor]
        valid_work = valid_full[::factor, ::factor]
        px_work_m = px_m * factor
    else:
        arr_work = arr_raw
        valid_work = valid_full
        px_work_m = px_m

    lat_mid = 0.5 * (lat_min + lat_max)
    ancho_km = abs(lon_max - lon_min) * 111.32 * max(0.2, math.cos(math.radians(lat_mid)))
    alto_km = abs(lat_max - lat_min) * 110.574

    return {
        "arr": arr_work,
        "valid_mask": valid_work,
        "pixel_size_m": round(float(px_work_m), 2),
        "bbox_wgs84": (round(float(lon_min), 6), round(float(lat_min), 6), round(float(lon_max), 6), round(float(lat_max), 6)),
        "centroide_latlon": (round(float(lat_mid), 6), round(float(0.5 * (lon_min + lon_max)), 6)),
        "ancho_km": round(float(ancho_km), 3),
        "alto_km": round(float(alto_km), 3),
        "dimensiones_px": (int(arr_work.shape[1]), int(arr_work.shape[0])),
    }


def _identificar_clases_natural_urbano() -> Tuple[set, set]:
    """Obtiene los IDs de cobertura natural y urbana desde land_cover + seea_condition_engine."""
    try:
        from modules import land_cover as lc
        from modules import seea_condition_engine as sce
        nat_ids, urb_ids = sce.identificar_ids_por_leyenda(lc.LAND_COVER_LEGEND)
        if nat_ids or urb_ids:
            return set(nat_ids), set(urb_ids)
    except Exception:
        pass
    # Respaldo estándar Cob2026_Actualizada.tif (9=Bosque, 10=Herbácea/Arbustiva, 1=Urbano)
    return {9, 10}, {1}


def extraer_capa_aleph_para_fractal(
    gdf_poligono: Any,
    nombre_territorio: str,
    tipo_extraccion: str = "hidrologia_dem",
    path_cov: Optional[str] = None,
    path_dem: Optional[str] = None,
    percentil_drenaje: float = 95.0,
    max_dim: int = 512,
) -> Dict[str, Any]:
    """
    Extrae en 1 clic una capa del polígono activo de Aleph y retorna todo lo necesario
    para inyectarla directamente en el Laboratorio Fractal con georreferenciación WGS84:
      - tipo_extraccion:
          * 'hidrologia_dem'  : Red de drenaje D8 desde DEM -> tipología 'hidrologia'
          * 'relieve_dem'     : Curvas y crestas desde DEM  -> tipología 'relieve'
          * 'mosaico_bosque'  : Bosque/natural desde Cob2026 -> tipología 'paisaje'
          * 'huella_urbana'   : Urbano/construido desde Cob2026 -> tipología 'urbano'
    """
    if gdf_poligono is None or getattr(gdf_poligono, "empty", True):
        raise ValueError("No hay un polígono activo en Aleph. Selecciona un territorio en la barra lateral.")

    slug_terr = "".join(c if c.isalnum() else "_" for c in str(nombre_territorio)).strip("_")[:35] or "Aleph"

    if tipo_extraccion in ("hidrologia_dem", "relieve_dem"):
        if not path_dem or not os.path.isfile(path_dem):
            raise FileNotFoundError(
                "No se encontró el raster DEM local en el servidor para extraer drenaje/relieve."
            )
        rec = _leer_y_recortar_raster_a_poligono(path_dem, gdf_poligono, max_dim=max_dim, es_cobertura=False)
        if tipo_extraccion == "hidrologia_dem":
            png_bytes, meta_ext = renderizar_capa_hidrografia_png(
                rec["arr"], rec["valid_mask"], pixel_size_m=rec["pixel_size_m"], percentil_umbral=percentil_drenaje
            )
            cfg = {
                "tipologia": "hidrologia",
                "subtipo": "cuenca_dendritica",
                "modo_seg": "contraluz",
                "nombre_archivo": f"Aleph_DrenajeD8_{slug_terr}.png",
                "etiqueta_sugerida": f"Red hídrica D8 — {nombre_territorio}",
            }
        else:
            png_bytes, meta_ext = renderizar_capa_relieve_png(
                rec["arr"], rec["valid_mask"], pixel_size_m=rec["pixel_size_m"], estilo="lineamientos_crestas"
            )
            cfg = {
                "tipologia": "relieve",
                "subtipo": "geoforma_relieve",
                "modo_seg": "contraluz",
                "nombre_archivo": f"Aleph_Relieve_{slug_terr}.png",
                "etiqueta_sugerida": f"Relieve y lineamientos — {nombre_territorio}",
            }
    elif tipo_extraccion in ("mosaico_bosque", "huella_urbana"):
        if not path_cov or not os.path.isfile(path_cov):
            raise FileNotFoundError(
                "No se encontró el raster de coberturas (`Cob2026_Actualizada.tif`) en el servidor."
            )
        rec = _leer_y_recortar_raster_a_poligono(path_cov, gdf_poligono, max_dim=max_dim, es_cobertura=True)
        nat_ids, urb_ids = _identificar_clases_natural_urbano()

        if tipo_extraccion == "mosaico_bosque":
            obj_mask = np.isin(rec["arr"], list(nat_ids))
            png_bytes, meta_ext = renderizar_capa_cobertura_png(
                rec["arr"], rec["valid_mask"], obj_mask, color_objetivo=(20, 88, 48)
            )
            cfg = {
                "tipologia": "paisaje",
                "subtipo": "mosaico_bosque_pasto",
                "modo_seg": "contraluz",
                "nombre_archivo": f"Aleph_Bosque_{slug_terr}.png",
                "etiqueta_sugerida": f"Mosaico natural — {nombre_territorio}",
            }
        else:
            obj_mask = np.isin(rec["arr"], list(urb_ids))
            png_bytes, meta_ext = renderizar_capa_cobertura_png(
                rec["arr"], rec["valid_mask"], obj_mask, color_objetivo=(36, 44, 62)
            )
            cfg = {
                "tipologia": "urbano",
                "subtipo": "manzana_barrio",
                "modo_seg": "contraluz",
                "nombre_archivo": f"Aleph_Urbano_{slug_terr}.png",
                "etiqueta_sugerida": f"Huella urbana — {nombre_territorio}",
            }
    else:
        raise ValueError(f"Tipo de extracción no soportado: {tipo_extraccion}")

    return {
        "image_bytes": png_bytes,
        "bbox_wgs84": rec["bbox_wgs84"],
        "centroide_latlon": rec["centroide_latlon"],
        "ancho_km": rec["ancho_km"],
        "alto_km": rec["alto_km"],
        "pixel_size_m": rec["pixel_size_m"],
        "dimensiones_px": rec["dimensiones_px"],
        "meta_extraccion": meta_ext,
        "fuente_captura": "mapa_sig",
        **cfg,
    }


# ==============================================================================
# 4. AUTODIAGNÓSTICO LOCAL (VALIDACIÓN D8 + RELIEVE + COBERTURA + FRACTAL ENGINE)
# ==============================================================================
if __name__ == "__main__":
    print("Ejecutando autodiagnóstico de fractal_aleph_ingest.py (Fase 5A)...")
    try:
        from modules import fractal_engine as fe
        from modules import fractal_taxonomy as ft
    except ImportError:
        import fractal_engine as fe
        import fractal_taxonomy as ft

    # 1. Crear DEM sintético realista de valle andino con tributarios (256x256 px, 30 m/px)
    n = 256
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64)
    # Polígono elíptico de cuenca
    valid = (((xx - n / 2) / (n * 0.44)) ** 2 + ((yy - n / 2) / (n * 0.44)) ** 2) <= 1.0
    # Valle principal hacia abajo + tributarios laterales
    dem_syn = (
        2200.0
        + 4.2 * (n - yy)
        + 3.5 * np.abs(xx - n / 2 + 18.0 * np.sin(yy / 28.0))
        + 55.0 * np.abs(np.sin(yy / 14.0 + 0.4 * np.abs(xx - n / 2) / 14.0))
    )

    # Test 1: Red Hídrica D8 -> PNG -> Motor Fractal
    png_h, meta_h = renderizar_capa_hidrografia_png(dem_syn, valid, pixel_size_m=30.0, percentil_umbral=93.0)
    img_h = Image.open(io.BytesIO(png_h))
    cal_h = ft.construir_calibracion_escala(img_h.size, unidad="km", modo_calibracion="ancho_escena", ancho_escena_val=n * 0.03)
    res_h = fe.ejecutar_analisis_fractal_completo(img_h, modo_segmentacion="contraluz", tipologia="hidrologia", subtipo="cuenca_dendritica", calibracion_escala=cal_h)
    mh = res_h["metricas_compactas"]
    meh = res_h["metricas_escaladas"]
    assert mh["dimension_fractal_2d"] is not None and mh["r2_ajuste"] >= 0.96
    print(f"  [Test 1 - Drenaje D8] D2D={mh['dimension_fractal_2d']:.3f} (R²={mh['r2_ajuste']:.4f}) | Ord={mh['orden_strahler_max']} | Dd={meh['densidad_red_dominio']:.2f} km/km² | meta={meta_h}")

    # Test 2: Relieve y lineamientos -> PNG -> Motor Fractal
    png_r, meta_r = renderizar_capa_relieve_png(dem_syn, valid, pixel_size_m=30.0)
    img_r = Image.open(io.BytesIO(png_r))
    res_r = fe.ejecutar_analisis_fractal_completo(img_r, modo_segmentacion="contraluz", tipologia="relieve", subtipo="geoforma_relieve", calibracion_escala=cal_h)
    mr = res_r["metricas_compactas"]
    assert mr["dimension_fractal_2d"] is not None and mr["r2_ajuste"] >= 0.96
    print(f"  [Test 2 - Relieve]    D2D={mr['dimension_fractal_2d']:.3f} (R²={mr['r2_ajuste']:.4f}) | Az={mr['azimut_dominante_deg']}° | meta={meta_r}")

    # Test 3: Mosaico bosque -> PNG -> Motor Fractal
    bosque_m = valid & ((dem_syn > 2650.0) | (np.sin(xx / 9.0) * np.cos(yy / 9.0) > 0.25))
    png_b, meta_b = renderizar_capa_cobertura_png(bosque_m.astype(np.uint8), valid, bosque_m)
    img_b = Image.open(io.BytesIO(png_b))
    res_b = fe.ejecutar_analisis_fractal_completo(img_b, modo_segmentacion="contraluz", tipologia="paisaje", subtipo="mosaico_bosque_pasto", calibracion_escala=cal_h)
    mb = res_b["metricas_compactas"]
    assert mb["dimension_fractal_2d"] is not None and mb["r2_ajuste"] >= 0.96
    print(f"  [Test 3 - Bosque]     D2D={mb['dimension_fractal_2d']:.3f} (R²={mb['r2_ajuste']:.4f}) | Λ={mb['lacunaridad_media']:.2f} | meta={meta_b}")

    print("Autodiagnóstico Fase 5A completado con éxito.")
