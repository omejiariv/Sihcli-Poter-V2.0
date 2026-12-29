# frontend/modules/fractal_hydro_risk.py
"""
Fase 6A — Motor Hidromorfológico Integrado, Sentido del Agua, Zonas Críticas
(Inundación TWI / Torrencialidad SPI), Índice de Torrencialidad Morfométrica-Fractal
y Generador en Lote de Matriz Maestra Multi-Cuenca (SIHCLI-POTER).

Capacidades principales:
  1. Análisis físico DEM (Priority-Flood D8, pendiente %, TWI, SPI, lineamientos geológicos).
  2. Red Vial (OpenStreetMap Overpass API con respaldo urbano Cob2026) proyectada sobre el
     DEM para calcular cota inicial/final, pendiente longitudinal (%) y sentido exacto del agua.
  3. Generación de 4 mapas sincronizados (Panel 2×2 de alta nitidez):
       - Mapa 1: Red Vial / Calles con sentido del agua (coloreado por pendiente longitudinal).
       - Mapa 2: Estructuras Geológicas, crestas y lineamientos topográficos.
       - Mapa 3: Red de Drenaje Natural (D8) con sentido de pendiente y jerarquía fluvial.
       - Mapa 4: Red Real Integrada de Escorrentía (Drenaje + Calles + Geología + Zonas TWI/SPI).
  4. Índice de Torrencialidad:
       - Coeficiente Clásico de Torrencialidad (Ct = D1 * Dd, Gravelius / IDEAM).
       - Número de Melton (M = (Zmax - Zmin) / sqrt(Area), Melton 1965).
       - Índice Compuesto de Torrencialidad Morfométrica-Fractal (I_TMF ∈ [0, 100]).
  5. Visor Folium interactivo con flechas direccionales SVG en calles y drenajes + capas TWI/SPI.
  6. Motor Batch de Matriz Maestra para múltiples cuencas/unidades con exportación Excel (.xlsx),
     CSV, GeoJSON temático (QGIS) y Reporte HTML -> PDF.

Sin dependencias de Streamlit en el núcleo científico para pruebas CLI y reutilización.
"""

from __future__ import annotations

import gc
import html
import io
import json
import math
import os
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Tuple

import geopandas as gpd
import numpy as np
import pandas as pd
from PIL import Image, ImageDraw
from scipy import ndimage
from shapely.geometry import LineString, Polygon, mapping
from skimage import measure, morphology

try:
    from modules import fractal_aleph_ingest as fai
    from modules import fractal_engine as fe
    from modules import fractal_taxonomy as ft
except ImportError:
    import fractal_aleph_ingest as fai
    import fractal_engine as fe
    import fractal_taxonomy as ft


# ==============================================================================
# 1. UTILIDADES GEOMÉTRICAS Y DE DIBUJO DE FLECHAS DE FLUJO
# ==============================================================================
def _esc(val: Any) -> str:
    return html.escape(str("" if val is None else val))


def _dibujar_flecha_pil(
    draw: ImageDraw.ImageDraw,
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    color: Tuple[int, int, int],
    head_len: float = 8.0,
    head_ang_deg: float = 28.0,
    line_width: int = 0,
) -> None:
    """Dibuja una punta de flecha triangular rellena orientada estrictamente de (x0,y0) -> (x1,y1)."""
    dx = x1 - x0
    dy = y1 - y0
    dist = math.hypot(dx, dy)
    if dist < 1e-4:
        return
    if line_width > 0:
        draw.line([(x0, y0), (x1, y1)], fill=color, width=line_width)
    ang = math.atan2(dy, dx)
    a_rad = math.radians(head_ang_deg)
    bx1 = x1 - head_len * math.cos(ang - a_rad)
    by1 = y1 - head_len * math.sin(ang - a_rad)
    bx2 = x1 - head_len * math.cos(ang + a_rad)
    by2 = y1 - head_len * math.sin(ang + a_rad)
    draw.polygon([(x1, y1), (bx1, by1), (bx2, by2)], fill=color)


def _color_por_pendiente_calle(slope_pct: float) -> Tuple[int, int, int]:
    """Paleta semafórica para pendiente longitudinal de calles (escorrentía urbana)."""
    if slope_pct >= 15.0:
        return (185, 28, 28)    # Rojo oscuro: torrencial (>15%)
    if slope_pct >= 8.0:
        return (234, 88, 12)    # Naranja fuerte: alta (8-15%)
    if slope_pct >= 3.0:
        return (217, 119, 6)    # Ámbar: moderada (3-8%)
    return (2, 132, 199)        # Azul cielo: suave / riesgo encharcamiento (<3%)


def _hex_por_pendiente_calle(slope_pct: float) -> str:
    r, g, b = _color_por_pendiente_calle(slope_pct)
    return f"#{r:02x}{g:02x}{b:02x}"


def _lonlat_a_px(
    lon: float,
    lat: float,
    bbox_wgs84: Tuple[float, float, float, float],
    w: int,
    h: int,
) -> Tuple[float, float]:
    lon_min, lat_min, lon_max, lat_max = bbox_wgs84
    px = (lon - lon_min) / max(1e-9, lon_max - lon_min) * (w - 1)
    py = (lat_max - lat) / max(1e-9, lat_max - lat_min) * (h - 1)
    return float(px), float(py)


def _px_a_lonlat(
    px: float,
    py: float,
    bbox_wgs84: Tuple[float, float, float, float],
    w: int,
    h: int,
) -> Tuple[float, float]:
    lon_min, lat_min, lon_max, lat_max = bbox_wgs84
    lon = lon_min + (px / max(1.0, float(w - 1))) * (lon_max - lon_min)
    lat = lat_max - (py / max(1.0, float(h - 1))) * (lat_max - lat_min)
    return round(float(lon), 6), round(float(lat), 6)


def _bearing_deg(lon0: float, lat0: float, lon1: float, lat1: float) -> float:
    """Azimut geográfico en grados [0, 360) desde Norte horario (0=N, 90=E, 180=S, 270=O)."""
    lat_m = math.radians(0.5 * (lat0 + lat1))
    dx = (lon1 - lon0) * max(0.2, math.cos(lat_m))
    dy = lat1 - lat0
    return (math.degrees(math.atan2(dx, dy)) + 360.0) % 360.0


def _muestrear_dem_en_lonlat(
    dem_fill: np.ndarray,
    valid_mask: np.ndarray,
    bbox_wgs84: Tuple[float, float, float, float],
    lon: float,
    lat: float,
) -> Optional[float]:
    """Interpola bilinealmente la elevación del DEM en una coordenada WGS84."""
    h, w = dem_fill.shape
    px, py = _lonlat_a_px(lon, lat, bbox_wgs84, w, h)
    ix = int(round(px))
    iy = int(round(py))
    if ix < 0 or ix >= w or iy < 0 or iy >= h:
        return None
    if not valid_mask[iy, ix] or not np.isfinite(dem_fill[iy, ix]):
        # Buscar vecino válido inmediato (radio 2 px)
        y0, y1 = max(0, iy - 2), min(h, iy + 3)
        x0, x1 = max(0, ix - 2), min(w, ix + 3)
        sub_m = valid_mask[y0:y1, x0:x1] & np.isfinite(dem_fill[y0:y1, x0:x1])
        if not np.any(sub_m):
            return None
        return float(np.nanmedian(dem_fill[y0:y1, x0:x1][sub_m]))
    return float(dem_fill[iy, ix])


def _vectorizar_mascara_zonas_geojson(
    zone_mask: np.ndarray,
    bbox_wgs84: Tuple[float, float, float, float],
    pixel_size_m: float,
    tipo_zona: str,
    max_polys: int = 90,
) -> Dict[str, Any]:
    """Convierte parches de zonas críticas (TWI o SPI) a FeatureCollection GeoJSON en EPSG:4326."""
    h, w = zone_mask.shape
    if not np.any(zone_mask):
        return {"type": "FeatureCollection", "metadata": {"crs": "EPSG:4326", "tipo": tipo_zona}, "features": []}

    padded = np.pad(zone_mask.astype(np.uint8), 1, mode="constant", constant_values=0)
    contornos = measure.find_contours(padded, 0.5)
    feats: List[Dict[str, Any]] = []
    px_ha = (pixel_size_m ** 2) / 10000.0

    # Ordenar de mayor a menor perímetro para priorizar zonas críticas principales
    contornos_ord = sorted(contornos, key=len, reverse=True)
    for idx, cnt in enumerate(contornos_ord):
        if len(cnt) < 4 or len(feats) >= max_polys:
            break
        # Quitar offset de padding (1 px) y simplificar ligeramente
        pts_ll = [_px_a_lonlat(float(c[1] - 1.0), float(c[0] - 1.0), bbox_wgs84, w, h) for c in cnt]
        if pts_ll[0] != pts_ll[-1]:
            pts_ll.append(pts_ll[0])
        try:
            poly = Polygon(pts_ll)
            if not poly.is_valid:
                poly = poly.buffer(0)
            if poly.is_empty:
                continue
            # Estimación rápida de área en ha usando escala métrica
            cnt_px = np.column_stack([cnt[:, 1] - 1.0, cnt[:, 0] - 1.0])
            area_px = 0.5 * abs(
                float(np.dot(cnt_px[:, 0], np.roll(cnt_px[:, 1], -1)) - np.dot(cnt_px[:, 1], np.roll(cnt_px[:, 0], -1)))
            )
            area_ha = round(area_px * px_ha, 3)
            if area_ha < 0.005:
                continue
            poly_s = poly.simplify(0.00006, preserve_topology=True)
            feats.append({
                "type": "Feature",
                "geometry": mapping(poly_s),
                "properties": {
                    "zona_id": len(feats) + 1,
                    "tipo": tipo_zona,
                    "area_ha": area_ha,
                },
            })
        except Exception:
            continue

    return {
        "type": "FeatureCollection",
        "metadata": {"crs": "EPSG:4326", "tipo": tipo_zona, "n_zonas": len(feats)},
        "features": feats,
    }


# ==============================================================================
# 2. ANÁLISIS FÍSICO DEM: D8 + PENDIENTE + TWI (INUNDACIÓN) + SPI (TORRENCIALIDAD)
# ==============================================================================
def analizar_hidromorfologia_dem(
    dem_arr: np.ndarray,
    valid_mask: np.ndarray,
    bbox_wgs84: Tuple[float, float, float, float],
    pixel_size_m: float = 25.0,
    percentil_drenaje: float = 94.5,
    umbral_area_km2: Optional[float] = None,
) -> Dict[str, Any]:
    """
    Calcula en una sola pasada sobre el DEM recortado:
      - Relieve rellenado (Priority-Flood) y dirección/acumulación D8.
      - Pendiente (%) y sombreado analítico (hillshade).
      - Estructuras geológicas / lineamientos topográficos (Laplaciano + quiebres).
      - TWI (Beven & Kirkby 1979) y Zonas Críticas de Acumulación / Inundación.
      - SPI (Moore et al. 1991) y Corredores de Creciente / Torrencialidad.
      - Flechas direccionales de drenaje en WGS84 (sentido exacto aguas abajo).
    """
    h, w = dem_arr.shape
    mask = valid_mask & np.isfinite(dem_arr)
    n_valid_nat = int(np.count_nonzero(mask))
    px_m = max(0.5, float(pixel_size_m))
    area_km2 = (n_valid_nat * (px_m ** 2)) / 1e6

    px_m_nativo = px_m
    remuestreado_bilineal = False
    factor_remuestreo = 1
    # DFI Micro-escala: si el polígono recortado es pequeño (ej. barrio urbano de 0.04–0.35 km²
    # sobre DEM nativo de 25–30 m, con <450 px válidos o <64 px por lado), remuestrear suavemente
    # por interpolación bilineal para eliminar el efecto de bloques pixelados y estabilizar D8/TWI.
    if n_valid_nat < 12:
        raise ValueError(
            f"El recorte DEM tiene muy pocos píxeles válidos ({n_valid_nat} nativos < 12; fuera del DEM o polígono mínimo)."
        )
    if (n_valid_nat < 450) or (max(h, w) < 64):
        rm = fai.remuestrear_dem_microcuenca(
            dem_arr, mask, pixel_size_m=px_m,
            umbral_activacion_px=500, objetivo_valid_px=1600, min_lado_objetivo=64, max_factor=6,
        )
        dem_arr = rm["dem_arr"]
        mask = rm["valid_mask"]
        px_m = rm["pixel_size_m"]
        remuestreado_bilineal = bool(rm["remuestreado"])
        factor_remuestreo = int(rm["factor_remuestreo"])
        h, w = dem_arr.shape
        n_valid = int(np.count_nonzero(mask))
        if n_valid < 64:
            raise ValueError(
                f"El recorte DEM tiene muy pocos píxeles válidos ({n_valid_nat} nativos; fuera del DEM o polígono mínimo)."
            )
    else:
        n_valid = n_valid_nat

    # 1. Suavizado enmascarado + Priority-Flood + D8 + Horton-Strahler exacto (en una sola pasada)
    dem_s = fai._suavizar_dem_con_mascara(dem_arr, mask, sigma=0.60)
    dem_fill = fai._rellenar_depresiones_dem(dem_s, mask)
    res_d8 = fai.calcular_red_drenaje_d8_desde_dem(
        dem_arr,
        mask,
        pixel_size_m=px_m,
        percentil_umbral=percentil_drenaje,
        umbral_area_km2=umbral_area_km2,
        dem_fill_precalc=dem_fill,
    )
    acc = res_d8["acc"].astype(np.float64)
    recv_idx = res_d8["recv_idx"]
    stream_mask = res_d8["stream_mask"]
    horton_d8 = res_d8.get("horton_d8") or {}

    # 2. Elevaciones, gradiente y pendiente (%)
    z_vals = dem_arr[mask].astype(np.float64)
    z_min = float(np.nanmin(z_vals))
    z_max = float(np.nanmax(z_vals))
    relieve_m = max(0.0, z_max - z_min)

    gy, gx = np.gradient(np.where(mask, dem_s, z_min), px_m)
    tan_beta = np.hypot(gx, gy)
    slope_pct = np.where(mask, tan_beta * 100.0, np.nan)
    slope_rad = np.arctan(tan_beta)

    pend_media_pct = float(np.nanmean(slope_pct[mask]))
    pend_p90_pct = float(np.nanpercentile(slope_pct[mask], 90))

    # Hillshade analítico para fondo de mapas
    az_l = math.radians(315.0)
    alt_l = math.radians(45.0)
    aspect = np.arctan2(-gx, gy)
    hs = math.sin(alt_l) * np.cos(slope_rad) + math.cos(alt_l) * np.sin(slope_rad) * np.cos(az_l - aspect)
    hillshade_u8 = np.clip((hs + 1.0) * 127.5, 25, 248).astype(np.uint8)

    # 3. Estructuras Geológicas / Lineamientos Topográficos (interior del polígono)
    interior = morphology.binary_erosion(mask, morphology.disk(2))
    if np.count_nonzero(interior) < 32:
        interior = mask
    lap = ndimage.laplace(np.where(mask, dem_s, z_min))
    abs_lap = np.abs(lap)
    thr_lap = float(np.percentile(abs_lap[interior], 87)) if np.any(interior) else 1.0
    mask_crestas = interior & (abs_lap >= max(1e-4, thr_lap))
    mask_crestas = morphology.remove_small_objects(mask_crestas, min_size=8, connectivity=2)

    # Quiebres fuertes de pendiente / escarpes (top 15% de gradiente de pendiente)
    gy_s, gx_s = np.gradient(np.where(mask, tan_beta, 0.0), px_m)
    grad_slope = np.hypot(gx_s, gy_s)
    thr_gs = float(np.percentile(grad_slope[interior], 88)) if np.any(interior) else 1.0
    mask_escarpes = interior & (grad_slope >= max(1e-5, thr_gs))
    mask_escarpes = morphology.remove_small_objects(mask_escarpes, min_size=8, connectivity=2)

    mask_geologia = mask_crestas | mask_escarpes

    # 4. TWI (Acumulación / Inundación) y SPI (Potencia de Corriente / Torrencialidad)
    a_spec = np.maximum(1.0, acc) * px_m  # Área específica de drenaje (m²/m)
    twi = np.where(mask, np.log(a_spec / np.maximum(0.005, tan_beta)), np.nan)
    spi = np.where(mask, np.log1p(a_spec * np.maximum(0.001, tan_beta)), np.nan)

    twi_v = twi[mask]
    spi_v = spi[mask]
    acc_v = acc[mask]
    slp_v = slope_pct[mask]

    thr_twi = float(np.percentile(twi_v, 90))
    thr_slp_baja = max(7.0, float(np.percentile(slp_v, 38)))
    thr_acc_inund = max(6.0, float(np.percentile(acc_v, 70)))
    mask_inundacion = mask & (twi >= thr_twi) & (slope_pct <= thr_slp_baja) & (acc >= thr_acc_inund)
    min_sz_z = 3 if remuestreado_bilineal else 6
    mask_inundacion = morphology.remove_small_objects(mask_inundacion, min_size=min_sz_z, connectivity=2)
    mask_inundacion = morphology.binary_closing(mask_inundacion, morphology.disk(1)) & mask

    thr_spi = float(np.percentile(spi_v, 93))
    thr_slp_alta = max(12.0, float(np.percentile(slp_v, 52)))
    thr_acc_torr = max(5.0, float(np.percentile(acc_v, 82)))
    mask_torrencial = mask & (spi >= thr_spi) & (slope_pct >= thr_slp_alta) & (acc >= thr_acc_torr)
    mask_torrencial = morphology.remove_small_objects(mask_torrencial, min_size=max(3, min_sz_z - 1), connectivity=2)
    mask_torrencial = morphology.binary_dilation(mask_torrencial, morphology.disk(1)) & mask

    pct_area_inund = round(float(np.count_nonzero(mask_inundacion)) / max(1, n_valid) * 100.0, 2)
    pct_area_torr = round(float(np.count_nonzero(mask_torrencial)) / max(1, n_valid) * 100.0, 2)
    area_inund_ha = round(float(np.count_nonzero(mask_inundacion)) * (px_m ** 2) / 10000.0, 2)
    area_torr_ha = round(float(np.count_nonzero(mask_torrencial)) * (px_m ** 2) / 10000.0, 2)

    # 5. Trazar flechas direccionales de drenaje D8 (espaciadas uniformemente aguas abajo)
    flechas_drenaje: List[Dict[str, Any]] = []
    if np.any(stream_mask):
        ys_s, xs_s = np.nonzero(stream_mask)
        # Muestrear ~55–85 flechas bien distribuidas priorizando cauces de mayor acumulación
        orden_acc = np.argsort(acc[ys_s, xs_s])[::-1]
        min_sep_px = max(10.0, min(h, w) / 14.0)
        usados: List[Tuple[int, int]] = []
        for idx_k in orden_acc:
            if len(flechas_drenaje) >= 75:
                break
            y0, x0 = int(ys_s[idx_k]), int(xs_s[idx_k])
            if any(math.hypot(y0 - uy, x0 - ux) < min_sep_px for uy, ux in usados):
                continue
            # Caminar 3 a 6 pasos aguas abajo por recv_idx para obtener vector suave
            cy, cx = y0, x0
            pasos = 0
            while pasos < 5:
                r_nx = int(recv_idx[cy, cx])
                if r_nx < 0:
                    break
                ny, nx_ = divmod(r_nx, w)
                if not mask[ny, nx_]:
                    break
                cy, cx = ny, nx_
                pasos += 1
            if pasos >= 2 and math.hypot(cy - y0, cx - x0) >= 1.5:
                usados.append((y0, x0))
                lon0, lat0 = _px_a_lonlat(x0, y0, bbox_wgs84, w, h)
                lon1, lat1 = _px_a_lonlat(cx, cy, bbox_wgs84, w, h)
                z0 = float(dem_fill[y0, x0])
                z1 = float(dem_fill[cy, cx])
                dist_m = math.hypot(cx - x0, cy - y0) * px_m
                slp_seg = max(0.0, (z0 - z1) / max(1.0, dist_m) * 100.0)
                flechas_drenaje.append({
                    "px0": (x0, y0),
                    "px1": (cx, cy),
                    "lon0": lon0,
                    "lat0": lat0,
                    "lon1": lon1,
                    "lat1": lat1,
                    "bearing_deg": round(_bearing_deg(lon0, lat0, lon1, lat1), 1),
                    "slope_pct": round(slp_seg, 2),
                    "acc": round(float(acc[y0, x0]), 1),
                    "z_ini_m": round(z0, 1),
                    "z_fin_m": round(z1, 1),
                })

    gj_inund = _vectorizar_mascara_zonas_geojson(mask_inundacion, bbox_wgs84, px_m, "inundacion_twi")
    gj_torr = _vectorizar_mascara_zonas_geojson(mask_torrencial, bbox_wgs84, px_m, "torrencialidad_spi")

    # GeoJSON de la red D8 segmentada aguas abajo (cadenas continuas con orden Strahler exacto)
    gj_d8_lines = _construir_geojson_drenaje_d8(
        stream_mask, recv_idx, acc, dem_fill, bbox_wgs84, px_m,
        order_grid=horton_d8.get("order_grid"),
    )

    return {
        "shape": (h, w),
        "valid_mask": mask,
        "dem_fill": dem_fill,
        "hillshade_u8": hillshade_u8,
        "acc": acc,
        "recv_idx": recv_idx,
        "stream_mask": stream_mask,
        "res_d8": res_d8,
        "horton_d8": horton_d8,
        "slope_pct": slope_pct,
        "twi": twi,
        "spi": spi,
        "mask_geologia": mask_geologia,
        "mask_crestas": mask_crestas,
        "mask_escarpes": mask_escarpes,
        "mask_inundacion": mask_inundacion,
        "mask_torrencial": mask_torrencial,
        "flechas_drenaje": flechas_drenaje,
        "geojson_drenaje_d8": gj_d8_lines,
        "geojson_inundacion_twi": gj_inund,
        "geojson_torrencialidad_spi": gj_torr,
        "stats_dem": {
            "area_km2": round(area_km2, 3),
            "z_min_m": round(z_min, 1),
            "z_max_m": round(z_max, 1),
            "relieve_m": round(relieve_m, 1),
            "pendiente_media_pct": round(pend_media_pct, 2),
            "pendiente_p90_pct": round(pend_p90_pct, 2),
            "twi_p90": round(thr_twi, 2),
            "spi_p93": round(thr_spi, 2),
            "pct_area_inundacion_twi": pct_area_inund,
            "area_inundacion_ha": area_inund_ha,
            "pct_area_torrencial_spi": pct_area_torr,
            "area_torrencial_ha": area_torr_ha,
            "n_flechas_drenaje": len(flechas_drenaje),
            "n_zonas_inundacion": len(gj_inund["features"]),
            "n_zonas_torrencialidad": len(gj_torr["features"]),
            "remuestreado_bilineal": remuestreado_bilineal,
            "factor_remuestreo": factor_remuestreo,
            "n_valid_nativos": n_valid_nat,
            "pixel_size_nativo_m": round(px_m_nativo, 1),
            "es_micro_poligono": bool(area_km2 < 0.25),
            "orden_strahler_d8": int(horton_d8.get("orden_strahler_max") or 0),
            "conteo_ordenes_d8": horton_d8.get("conteo_ordenes_strahler") or {},
            "rb_horton_d8": horton_d8.get("relacion_bifurcacion_rb"),
            "longitud_red_d8_km": float(horton_d8.get("longitud_red_d8_km") or 0.0),
            "umbral_celdas_d8": float(res_d8.get("umbral_celdas") or 0.0),
            "area_drenaje_umbral_ha": float(res_d8.get("area_drenaje_umbral_ha") or 0.0),
        },
    }


def _construir_geojson_drenaje_d8(
    stream_mask: np.ndarray,
    recv_idx: np.ndarray,
    acc: np.ndarray,
    dem_fill: np.ndarray,
    bbox_wgs84: Tuple[float, float, float, float],
    px_m: float,
    order_grid: Optional[np.ndarray] = None,
    max_features_web: int = 3500,
) -> Dict[str, Any]:
    """
    Traza cadenas orientadas aguas abajo (u -> recv[u]) como LineStrings WGS84,
    etiquetando cada tramo con su Orden de Horton-Strahler exacto. En redes
    departamentales muy densas (>3,500 tramos), conserva TODOS los cauces de
    Orden >= 2 y prioriza los tributarios de Orden 1 más largos para mantener
    fluido el visor interactivo.
    """
    h, w = stream_mask.shape
    if not np.any(stream_mask):
        return {"type": "FeatureCollection", "metadata": {"crs": "EPSG:4326"}, "features": []}

    in_deg = np.zeros((h, w), dtype=np.int32)
    ys, xs = np.nonzero(stream_mask)
    for y, x in zip(ys.tolist(), xs.tolist()):
        r = int(recv_idx[y, x])
        if r >= 0:
            ry, rx = divmod(r, w)
            if stream_mask[ry, rx]:
                in_deg[ry, rx] += 1

    log_acc = np.log1p(np.where(stream_mask, acc, 0.0))
    v_pos = log_acc[stream_mask]
    q55 = float(np.percentile(v_pos, 55))
    q85 = float(np.percentile(v_pos, 85))
    has_ord = order_grid is not None and order_grid.shape == (h, w)

    inicios = [(int(y), int(x)) for y, x in zip(ys.tolist(), xs.tolist()) if in_deg[y, x] == 0 or in_deg[y, x] >= 2]
    visitado_arista = set()
    feats: List[Dict[str, Any]] = []

    for sy, sx in inicios:
        cy, cx = sy, sx
        cadena_px = [(cx, cy)]
        while True:
            r = int(recv_idx[cy, cx])
            if r < 0:
                break
            ny, nx_ = divmod(r, w)
            key = (cy, cx, ny, nx_)
            if key in visitado_arista:
                break
            visitado_arista.add(key)
            cadena_px.append((nx_, ny))
            if not stream_mask[ny, nx_] or in_deg[ny, nx_] >= 2 or len(cadena_px) > 140:
                break
            cy, cx = ny, nx_

        if len(cadena_px) < 2:
            continue

        # Simplificación suave de vértices en cadenas largas para aligerar GeoJSON
        if len(cadena_px) > 18:
            paso_v = max(1, len(cadena_px) // 16)
            cad_out = cadena_px[::paso_v]
            if cad_out[-1] != cadena_px[-1]:
                cad_out.append(cadena_px[-1])
        else:
            cad_out = cadena_px

        coords_ll = [_px_a_lonlat(p[0], p[1], bbox_wgs84, w, h) for p in cad_out]
        z0 = float(dem_fill[cadena_px[0][1], cadena_px[0][0]])
        z1 = float(dem_fill[cadena_px[-1][1], cadena_px[-1][0]])
        l_m = sum(math.hypot(cadena_px[i + 1][0] - cadena_px[i][0], cadena_px[i + 1][1] - cadena_px[i][1]) for i in range(len(cadena_px) - 1)) * px_m
        slp = max(0.0, (z0 - z1) / max(1.0, l_m) * 100.0)
        mid_px = cadena_px[len(cadena_px) // 2]
        la_mid = float(log_acc[mid_px[1], mid_px[0]])
        jerarquia = 3 if la_mid >= q85 else (2 if la_mid >= q55 else 1)
        ord_st = int(order_grid[cadena_px[0][1], cadena_px[0][0]]) if has_ord else jerarquia

        feats.append({
            "type": "Feature",
            "geometry": {"type": "LineString", "coordinates": coords_ll},
            "properties": {
                "cauce_id": len(feats) + 1,
                "orden_strahler": max(1, ord_st),
                "jerarquia_d8": jerarquia,
                "longitud_km": round(l_m / 1000.0, 3),
                "pendiente_pct": round(slp, 2),
                "z_ini_m": round(z0, 1),
                "z_fin_m": round(z1, 1),
                "sentido_agua": f"{round(z0)} m -> {round(z1)} m",
            },
        })

    if len(feats) > int(max_features_web):
        feats = sorted(
            feats,
            key=lambda f: (int(f["properties"]["orden_strahler"]), float(f["properties"]["longitud_km"])),
            reverse=True,
        )[: int(max_features_web)]

    return {"type": "FeatureCollection", "metadata": {"crs": "EPSG:4326", "n_tramos": len(feats)}, "features": feats}


# ==============================================================================
# 3. RED VIAL (OPENSTREETMAP OVERPASS + PENDIENTE LONGITUDINAL DESDE DEM)
# ==============================================================================
_OVERPASS_URLS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
]


def descargar_calles_osm_y_pendiente(
    gdf_poligono: Any,
    dem_fill: np.ndarray,
    valid_mask: np.ndarray,
    bbox_wgs84: Tuple[float, float, float, float],
    mask_inundacion: Optional[np.ndarray] = None,
    timeout: int = 20,
    max_segmentos: int = 900,
) -> Dict[str, Any]:
    """
    Descarga la malla vial (OpenStreetMap Overpass) dentro del polígono activo, muestrea
    las elevaciones del DEM en los extremos de cada tramo vial, orienta cada calle
    estrictamente aguas abajo (z_alta -> z_baja) y calcula su pendiente longitudinal (%).
    """
    import requests
    from shapely.ops import unary_union

    lon_min, lat_min, lon_max, lat_max = bbox_wgs84
    lat_mid = 0.5 * (lat_min + lat_max)
    ancho_km = abs(lon_max - lon_min) * 111.32 * max(0.2, math.cos(math.radians(lat_mid)))
    alto_km = abs(lat_max - lat_min) * 110.574

    # Proteger Overpass si el polígono es demasiado grande (ej. departamento entero)
    if (ancho_km * alto_km) > 350.0:
        hw_filter = '["highway"~"^(motorway|trunk|primary|secondary|tertiary)$"]'
    else:
        hw_filter = '["highway"~"^(motorway|trunk|primary|secondary|tertiary|residential|unclassified|living_street)$"]'

    q_overpass = (
        f"[out:json][timeout:{max(10, timeout - 3)}];"
        f"(way{hw_filter}({lat_min:.5f},{lon_min:.5f},{lat_max:.5f},{lon_max:.5f}););"
        f"out body geom;"
    )

    data_osm = None
    origen_msg = "OpenStreetMap (Overpass)"
    for url_ov in _OVERPASS_URLS:
        try:
            r = requests.post(
                url_ov,
                data={"data": q_overpass},
                headers={"User-Agent": "SIHCLI-POTER-Fractaloteca/2.2 (hydro-morphometry)"},
                timeout=timeout,
            )
            if r.status_code == 200:
                data_osm = r.json()
                break
        except Exception:
            continue

    if not data_osm or not data_osm.get("elements"):
        return {
            "disponible": False,
            "origen": "Sin vías OSM detectadas / Overpass ocupado",
            "segmentos": [],
            "geojson_calles": {"type": "FeatureCollection", "metadata": {"crs": "EPSG:4326"}, "features": []},
            "stats_calles": {
                "n_tramos": 0,
                "longitud_vial_km": 0.0,
                "pendiente_vial_media_pct": None,
                "n_tramos_torrenciales": 0,
                "n_tramos_anegamiento": 0,
            },
        }

    # Geometría del polígono en WGS84 para recorte espacial exacto
    poly_union = None
    if gdf_poligono is not None and not getattr(gdf_poligono, "empty", True):
        try:
            z = gdf_poligono.copy()
            if z.crs is None:
                z = z.set_crs(epsg=4326)
            elif z.crs.to_epsg() != 4326:
                z = z.to_crs("+proj=longlat +datum=WGS84 +no_defs")
            poly_union = unary_union(z.geometry.buffer(0))
        except Exception:
            poly_union = None

    h, w = dem_fill.shape
    segmentos: List[Dict[str, Any]] = []
    feats: List[Dict[str, Any]] = []
    pendientes_all: List[float] = []
    long_total_km = 0.0
    n_torr = 0
    n_aneg = 0

    for el in data_osm.get("elements", []):
        if len(segmentos) >= max_segmentos:
            break
        geom_pts = el.get("geometry") or []
        if len(geom_pts) < 2:
            continue
        coords_raw = [(float(p["lon"]), float(p["lat"])) for p in geom_pts]
        try:
            ls = LineString(coords_raw)
            if poly_union is not None:
                inter = ls.intersection(poly_union)
                if inter.is_empty:
                    continue
                if inter.geom_type == "LineString":
                    lines_use = [inter]
                elif inter.geom_type == "MultiLineString":
                    lines_use = list(inter.geoms)
                else:
                    continue
            else:
                lines_use = [ls]
        except Exception:
            continue

        tags = el.get("tags") or {}
        nombre_v = str(tags.get("name") or tags.get("highway") or "Vía")
        tipo_v = str(tags.get("highway") or "road")

        for line_i in lines_use:
            if len(segmentos) >= max_segmentos:
                break
            c_list = list(line_i.coords)
            if len(c_list) < 2:
                continue

            # Calcular longitud real en metros
            l_m = 0.0
            for k in range(len(c_list) - 1):
                dx_m = (c_list[k + 1][0] - c_list[k][0]) * 111320.0 * max(0.2, math.cos(math.radians(lat_mid)))
                dy_m = (c_list[k + 1][1] - c_list[k][1]) * 110574.0
                l_m += math.hypot(dx_m, dy_m)
            if l_m < 18.0:
                continue

            z_a = _muestrear_dem_en_lonlat(dem_fill, valid_mask, bbox_wgs84, c_list[0][0], c_list[0][1])
            z_b = _muestrear_dem_en_lonlat(dem_fill, valid_mask, bbox_wgs84, c_list[-1][0], c_list[-1][1])
            if z_a is None or z_b is None:
                continue

            # Orientar la calle estrictamente aguas abajo (de mayor a menor elevación)
            if z_b > z_a:
                c_list = list(reversed(c_list))
                z_ini, z_fin = z_b, z_a
            else:
                z_ini, z_fin = z_a, z_b

            slp_pct = max(0.0, (z_ini - z_fin) / max(1.0, l_m) * 100.0)
            mid_pt = c_list[len(c_list) // 2]
            px_m_pt, py_m_pt = _lonlat_a_px(mid_pt[0], mid_pt[1], bbox_wgs84, w, h)
            en_inund = False
            if mask_inundacion is not None:
                ix_m = int(np.clip(round(px_m_pt), 0, w - 1))
                iy_m = int(np.clip(round(py_m_pt), 0, h - 1))
                en_inund = bool(mask_inundacion[iy_m, ix_m])

            if slp_pct >= 15.0:
                clase_r = "Torrencial (>15%)"
                n_torr += 1
            elif en_inund and slp_pct < 5.0:
                clase_r = "Anegamiento / Acumulación"
                n_aneg += 1
            elif slp_pct >= 8.0:
                clase_r = "Escorrentía rápida (8-15%)"
            elif slp_pct >= 3.0:
                clase_r = "Pendiente moderada (3-8%)"
            else:
                clase_r = "Pendiente suave (<3%)"

            # Vector representativo de flecha en el tramo medio
            i_mid = max(0, len(c_list) // 2 - 1)
            lon0, lat0 = c_list[i_mid]
            lon1, lat1 = c_list[min(len(c_list) - 1, i_mid + 1)]
            brg = round(_bearing_deg(lon0, lat0, lon1, lat1), 1)

            pendientes_all.append(slp_pct)
            long_total_km += l_m / 1000.0

            seg_info = {
                "coords_ll": c_list,
                "nombre": nombre_v,
                "tipo": tipo_v,
                "longitud_m": round(l_m, 1),
                "z_ini_m": round(z_ini, 1),
                "z_fin_m": round(z_fin, 1),
                "pendiente_pct": round(slp_pct, 2),
                "clase_riesgo": clase_r,
                "mid_lonlat": (round(0.5 * (lon0 + lon1), 6), round(0.5 * (lat0 + lat1), 6)),
                "bearing_deg": brg,
                "color_hex": _hex_por_pendiente_calle(slp_pct),
            }
            segmentos.append(seg_info)
            feats.append({
                "type": "Feature",
                "geometry": {"type": "LineString", "coordinates": [[round(x, 6), round(y, 6)] for x, y in c_list]},
                "properties": {
                    "via": nombre_v,
                    "tipo_via": tipo_v,
                    "longitud_m": round(l_m, 1),
                    "z_alta_m": round(z_ini, 1),
                    "z_baja_m": round(z_fin, 1),
                    "pendiente_pct": round(slp_pct, 2),
                    "sentido_agua": f"{round(z_ini)} m -> {round(z_fin)} m (Az {brg}°)",
                    "riesgo_vial": clase_r,
                },
            })

    return {
        "disponible": len(segmentos) > 0,
        "origen": origen_msg,
        "segmentos": segmentos,
        "geojson_calles": {"type": "FeatureCollection", "metadata": {"crs": "EPSG:4326"}, "features": feats},
        "stats_calles": {
            "n_tramos": len(segmentos),
            "longitud_vial_km": round(long_total_km, 2),
            "pendiente_vial_media_pct": round(float(np.mean(pendientes_all)), 2) if pendientes_all else None,
            "n_tramos_torrenciales": n_torr,
            "n_tramos_anegamiento": n_aneg,
        },
    }


# ==============================================================================
# 4. RENDERIZADOR DE LOS 4 MAPAS SINCRONIZADOS (PANEL 2×2 CON FLECHAS DE FLUJO)
# ==============================================================================
def descargar_manzanas_y_edificaciones_osm(
    gdf_poligono: Any,
    bbox_wgs84: Tuple[float, float, float, float],
    calles_geojson: Optional[Dict[str, Any]] = None,
    timeout: int = 20,
    max_edificios: int = 2200,
) -> Dict[str, Any]:
    """
    Descarga las huellas de **Edificaciones (`way["building"]`)** y **Manzanas Urbanas**
    desde OpenStreetMap (Overpass API) dentro del polígono activo (para unidades urbanas
    <= 25 km², como Barrios de Medellín, Comunas o microcuencas urbanas).

    - Si OSM no trae polígonos explícitos de manzanas, sintetiza **manzanas morfológicas**
      agrupando las edificaciones contiguas (buffer 11 m + erosión) y separándolas con
      los ejes viales OSM, devolviendo ambos GeoJSON listos para Folium y QGIS.
    - Calcula `n_edificaciones`, `n_manzanas`, `area_construida_ha`, `pct_huella_construida`,
      `d2d_edificaciones` y `lacunaridad_edificaciones`.
    """
    import requests
    from shapely.geometry import LineString, Polygon, mapping
    from shapely.ops import unary_union

    vacio = {
        "disponible": False,
        "origen": "Omitido o fuera de rango urbano",
        "edificaciones_polys": [],
        "manzanas_polys": [],
        "geojson_edificaciones": {"type": "FeatureCollection", "metadata": {"crs": "EPSG:4326"}, "features": []},
        "geojson_manzanas": {"type": "FeatureCollection", "metadata": {"crs": "EPSG:4326"}, "features": []},
        "stats_urbano": {
            "n_edificaciones": 0,
            "n_manzanas": 0,
            "area_construida_ha": 0.0,
            "pct_huella_construida": 0.0,
            "d2d_edificaciones": None,
            "lacunaridad_edificaciones": None,
        },
    }

    lon_min, lat_min, lon_max, lat_max = [float(v) for v in bbox_wgs84]
    lat_mid = 0.5 * (lat_min + lat_max)
    cos_lat = max(0.2, math.cos(math.radians(lat_mid)))
    ancho_km = abs(lon_max - lon_min) * 111.32 * cos_lat
    alto_km = abs(lat_max - lat_min) * 110.574
    area_bbox_km2 = ancho_km * alto_km

    if area_bbox_km2 > 28.0:
        vacio["origen"] = f"Polígono extenso ({area_bbox_km2:.1f} km² > 28 km²): consulta de edificaciones limitada a escala barrio/comuna/microcuenca."
        return vacio

    q_ov = (
        f"[out:json][timeout:{max(10, timeout - 3)}];"
        f"("
        f'way["building"]({lat_min:.5f},{lon_min:.5f},{lat_max:.5f},{lon_max:.5f});'
        f'way["landuse"~"^(residential|commercial|industrial|retail|institutional)$"]({lat_min:.5f},{lon_min:.5f},{lat_max:.5f},{lon_max:.5f});'
        f");"
        f"out body geom;"
    )

    data_osm = None
    for url_ov in _OVERPASS_URLS:
        try:
            r = requests.post(
                url_ov,
                data={"data": q_ov},
                headers={"User-Agent": "SIHCLI-POTER-Fractaloteca/2.3 (urban-blocks)"},
                timeout=timeout,
            )
            if r.status_code == 200:
                data_osm = r.json()
                break
        except Exception:
            continue

    if not data_osm or not data_osm.get("elements"):
        vacio["origen"] = "Sin edificaciones/manzanas OSM detectadas o Overpass ocupado"
        return vacio

    poly_union = None
    area_poly_m2 = max(100.0, area_bbox_km2 * 1e6)
    m_per_deg_lat = 110574.0
    m_per_deg_lon = 111320.0 * cos_lat
    deg2_to_m2 = m_per_deg_lat * m_per_deg_lon

    if gdf_poligono is not None and not getattr(gdf_poligono, "empty", True):
        try:
            z = gdf_poligono.copy()
            if z.crs is None:
                z = z.set_crs(epsg=4326)
            elif z.crs.to_epsg() != 4326:
                z = z.to_crs("+proj=longlat +datum=WGS84 +no_defs")
            poly_union = unary_union(z.geometry.buffer(0))
            if poly_union and not poly_union.is_empty:
                area_poly_m2 = max(100.0, float(poly_union.area) * deg2_to_m2)
        except Exception:
            poly_union = None

    feats_edif: List[Dict[str, Any]] = []
    edif_geoms: List[Any] = []
    edif_coords_list: List[List[Tuple[float, float]]] = []
    landuse_geoms: List[Tuple[Any, str]] = []
    area_const_m2 = 0.0

    for el in data_osm.get("elements") or []:
        if el.get("type") != "way":
            continue
        geom_pts = el.get("geometry") or []
        if len(geom_pts) < 4:
            continue
        coords = [(float(p["lon"]), float(p["lat"])) for p in geom_pts if "lon" in p and "lat" in p]
        if len(coords) < 4:
            continue
        if coords[0] != coords[-1]:
            coords.append(coords[0])
        try:
            pg = Polygon(coords).buffer(0)
            if pg.is_empty or pg.area <= 0:
                continue
            if poly_union is not None:
                if not pg.intersects(poly_union):
                    continue
                pg = pg.intersection(poly_union)
                if pg.is_empty or pg.area <= 0:
                    continue
        except Exception:
            continue

        tags = el.get("tags") or {}
        if "building" in tags:
            if len(feats_edif) >= max_edificios:
                continue
            a_m2 = float(pg.area) * deg2_to_m2
            if a_m2 < 8.0:
                continue
            area_const_m2 += a_m2
            edif_geoms.append(pg)
            tipo_b = str(tags.get("building") or "yes")
            nom_b = str(tags.get("name") or "")
            feats_edif.append({
                "type": "Feature",
                "geometry": mapping(pg),
                "properties": {
                    "edif_id": len(feats_edif) + 1,
                    "tipo": tipo_b,
                    "nombre": nom_b or f"Edificación #{len(feats_edif) + 1}",
                    "area_m2": round(a_m2, 1),
                },
            })
            if pg.geom_type == "Polygon":
                edif_coords_list.append(list(pg.exterior.coords))
            elif pg.geom_type == "MultiPolygon":
                for sp in pg.geoms:
                    edif_coords_list.append(list(sp.exterior.coords))
        elif "landuse" in tags:
            a_m2 = float(pg.area) * deg2_to_m2
            if 250.0 <= a_m2 <= 450000.0:
                landuse_geoms.append((pg, str(tags.get("landuse") or "urbano")))

    # Sintetizar manzanas urbanas a partir de las edificaciones separadas por los ejes viales OSM
    manz_geoms: List[Tuple[Any, str, int]] = []
    if edif_geoms:
        try:
            buf_deg = 11.0 / m_per_deg_lat  # ~11 m agrupa casas contiguas de una misma manzana
            bloques = unary_union([g.buffer(buf_deg) for g in edif_geoms])
            # Cortar bloques con los ejes de calles OSM para separar claramente cada manzana
            if calles_geojson and calles_geojson.get("features"):
                lineas_c = []
                for ft in calles_geojson["features"]:
                    gm_c = ft.get("geometry") or {}
                    if gm_c.get("type") == "LineString" and len(gm_c.get("coordinates") or []) >= 2:
                        lineas_c.append(LineString(gm_c["coordinates"]))
                if lineas_c:
                    corredor_vial = unary_union(lineas_c).buffer(5.5 / m_per_deg_lat)
                    bloques = bloques.difference(corredor_vial)

            bloques = bloques.buffer(-4.5 / m_per_deg_lat).buffer(0)
            if poly_union is not None:
                bloques = bloques.intersection(poly_union)

            cand_polys = []
            if bloques.geom_type == "Polygon":
                cand_polys = [bloques]
            elif bloques.geom_type in ("MultiPolygon", "GeometryCollection"):
                cand_polys = [g for g in bloques.geoms if g.geom_type == "Polygon"]

            for bp in cand_polys:
                a_m2 = float(bp.area) * deg2_to_m2
                if a_m2 < 120.0:
                    continue
                n_ed_in = sum(1 for eg in edif_geoms if bp.intersects(eg))
                manz_geoms.append((bp, "Manzana morfológica (OSM Edif.+Vías)", max(1, n_ed_in)))
        except Exception:
            manz_geoms = []

    if not manz_geoms and landuse_geoms:
        for lg, uso_l in landuse_geoms:
            manz_geoms.append((lg, f"Bloque {uso_l} (OSM)", 0))

    feats_manz: List[Dict[str, Any]] = []
    manz_coords_list: List[List[Tuple[float, float]]] = []
    for idx_m, (mp_g, orig_m, n_ed_m) in enumerate(manz_geoms, 1):
        a_ha = round(float(mp_g.area) * deg2_to_m2 / 10000.0, 3)
        feats_manz.append({
            "type": "Feature",
            "geometry": mapping(mp_g),
            "properties": {
                "manzana_id": idx_m,
                "origen": orig_m,
                "n_edificaciones": int(n_ed_m),
                "area_ha": a_ha,
            },
        })
        if mp_g.geom_type == "Polygon":
            manz_coords_list.append(list(mp_g.exterior.coords))

    # Calcular firma fractal real (D2D y Lacunaridad) de la huella construida (edificaciones)
    d2d_ed, lac_ed = None, None
    if edif_coords_list:
        try:
            g_dim = 256
            im_ed = Image.new("L", (g_dim, g_dim), 0)
            dr_ed = ImageDraw.Draw(im_ed)
            for crds in edif_coords_list:
                pts = [_lonlat_a_px(x, y, bbox_wgs84, g_dim, g_dim) for x, y in crds]
                if len(pts) >= 3:
                    dr_ed.polygon(pts, fill=255)
            mask_ed = np.asarray(im_ed) > 127
            if int(np.count_nonzero(mask_ed)) >= 25:
                try:
                    from modules import fractal_batch_publisher as fbp
                except ImportError:
                    import fractal_batch_publisher as fbp
                d2d_ed, _, lac_ed = fbp.calcular_boxcounting_y_lacunaridad_rapido(mask_ed)
        except Exception:
            d2d_ed, lac_ed = None, None

    area_const_ha = round(area_const_m2 / 10000.0, 2)
    pct_huella = round(min(100.0, (area_const_m2 / area_poly_m2) * 100.0), 1)
    disp = bool(feats_edif or feats_manz)

    return {
        "disponible": disp,
        "origen": f"OpenStreetMap Overpass ({len(feats_edif)} edificaciones · {len(feats_manz)} manzanas)" if disp else "Sin edificaciones OSM en el polígono",
        "edificaciones_polys": edif_coords_list,
        "manzanas_polys": manz_coords_list,
        "geojson_edificaciones": {
            "type": "FeatureCollection",
            "metadata": {"crs": "EPSG:4326", "source": "OpenStreetMap Overpass"},
            "features": feats_edif,
        },
        "geojson_manzanas": {
            "type": "FeatureCollection",
            "metadata": {"crs": "EPSG:4326", "source": "OpenStreetMap Overpass (Manzanas Morfológicas)"},
            "features": feats_manz,
        },
        "stats_urbano": {
            "n_edificaciones": len(feats_edif),
            "n_manzanas": len(feats_manz),
            "area_construida_ha": area_const_ha,
            "pct_huella_construida": pct_huella,
            "d2d_edificaciones": d2d_ed,
            "lacunaridad_edificaciones": lac_ed,
        },
    }


def renderizar_cuatro_mapas_hidromorfologia(
    hidro: Dict[str, Any],
    calles: Dict[str, Any],
    bbox_wgs84: Tuple[float, float, float, float],
    mask_urbano: Optional[np.ndarray] = None,
    target_max_dim: int = 560,
    urbano_osm: Optional[Dict[str, Any]] = None,
) -> Dict[str, bytes]:
    """
    Genera 4 mapas PNG sincronizados (misma extensión y máscara del polígono):
      1. `mapa_calles`: Red vial coloreada por pendiente longitudinal + flechas sentido del agua.
      2. `mapa_geologia`: Hillshade + estructuras geológicas, crestas y escarpes.
      3. `mapa_drenaje`: Red de drenaje D8 jerarquizada + flechas sentido aguas abajo.
      4. `mapa_integrado`: Red Real Integrada (Calles + Geología + Drenaje D8 + TWI Inundación + SPI Torrencialidad).
    """
    h, w = hidro["shape"]
    mask = hidro["valid_mask"]
    hs_u8 = hidro["hillshade_u8"]
    acc = hidro["acc"]
    recv_idx = hidro["recv_idx"]
    st_mask = hidro["stream_mask"]
    geo_c = hidro["mask_crestas"]
    geo_e = hidro["mask_escarpes"]
    m_inund = hidro["mask_inundacion"]
    m_torr = hidro["mask_torrencial"]

    eff_dim = max(int(target_max_dim), min(1150, max(h, w)))
    scale = max(1.0, float(eff_dim) / float(max(h, w, 1)))
    out_w = max(w, int(round(w * scale)))
    out_h = max(h, int(round(h * scale)))

    # Borde del polígono para encuadre nítido en los 4 mapas
    borde_poly = mask ^ morphology.binary_erosion(mask, morphology.disk(1))

    def _base_hillshade_pil(tint_bg: Tuple[int, int, int] = (248, 250, 252), alpha_hs: float = 0.25) -> Image.Image:
        base = np.full((h, w, 3), tint_bg, dtype=np.float32)
        hs_norm = hs_u8.astype(np.float32)
        for ch in range(3):
            base[:, :, ch] = np.where(mask, (1.0 - alpha_hs) * 244.0 + alpha_hs * hs_norm, tint_bg[ch])
        img = Image.fromarray(np.clip(base, 0, 255).astype(np.uint8)).resize((out_w, out_h), Image.BILINEAR)
        # Contorno del polígono
        b_hi = np.asarray(Image.fromarray((borde_poly.astype(np.uint8) * 255)).resize((out_w, out_h), Image.NEAREST)) > 127
        arr = np.asarray(img, dtype=np.uint8).copy()
        arr[b_hi] = [15, 118, 110]
        return Image.fromarray(arr)

    def _dibujar_drenaje_con_flechas(img_in: Image.Image, alpha_extra: bool = False) -> Image.Image:
        draw = ImageDraw.Draw(img_in)
        if np.any(st_mask):
            ord_grid = (hidro.get("horton_d8") or {}).get("order_grid")
            has_ord = ord_grid is not None and ord_grid.shape == (h, w)
            if not has_ord:
                log_acc = np.log1p(np.where(st_mask, acc, 0.0))
                v_pos = log_acc[st_mask]
                q55 = float(np.percentile(v_pos, 55))
                q85 = float(np.percentile(v_pos, 85))
            ys, xs = np.nonzero(st_mask)
            orden = np.argsort(acc[ys, xs])
            for k in orden:
                y, x = int(ys[k]), int(xs[k])
                r = int(recv_idx[y, x])
                if r < 0:
                    continue
                ry, rx = divmod(r, w)
                if has_ord:
                    o_c = int(ord_grid[y, x])
                    if o_c >= 6:
                        lw, col = max(4, int(round(3.1 * scale))), (4, 24, 72)
                    elif o_c == 5:
                        lw, col = max(3, int(round(2.5 * scale))), (7, 46, 108)
                    elif o_c == 4:
                        lw, col = max(2, int(round(1.9 * scale))), (3, 78, 146)
                    elif o_c == 3:
                        lw, col = max(2, int(round(1.4 * scale))), (2, 112, 182)
                    elif o_c == 2:
                        lw, col = max(1, int(round(1.05 * scale))), (14, 148, 210)
                    else:
                        lw, col = 1, (56, 182, 232)
                else:
                    la = float(log_acc[y, x])
                    if la >= q85:
                        lw, col = max(3, int(round(2.4 * scale))), (7, 52, 110)
                    elif la >= q55:
                        lw, col = max(2, int(round(1.6 * scale))), (2, 108, 176)
                    else:
                        lw, col = max(1, int(round(1.0 * scale))), (14, 148, 210)
                draw.line(
                    [((x + 0.5) * scale, (y + 0.5) * scale), ((rx + 0.5) * scale, (ry + 0.5) * scale)],
                    fill=col,
                    width=lw,
                )
        # Flechas de sentido del agua aguas abajo
        col_fl = (2, 44, 88) if not alpha_extra else (255, 255, 255)
        for fl in hidro["flechas_drenaje"]:
            x0, y0 = fl["px0"]
            x1, y1 = fl["px1"]
            sx0, sy0 = (x0 + 0.5) * scale, (y0 + 0.5) * scale
            sx1, sy1 = (x1 + 0.5) * scale, (y1 + 0.5) * scale
            if alpha_extra:
                _dibujar_flecha_pil(draw, sx0, sy0, sx1, sy1, (15, 23, 42), head_len=10.5, head_ang_deg=30.0)
                _dibujar_flecha_pil(draw, sx0, sy0, sx1, sy1, (56, 189, 248), head_len=8.0, head_ang_deg=26.0)
            else:
                _dibujar_flecha_pil(draw, sx0, sy0, sx1, sy1, (14, 165, 233), head_len=10.5, head_ang_deg=30.0)
                _dibujar_flecha_pil(draw, sx0, sy0, sx1, sy1, col_fl, head_len=7.5, head_ang_deg=26.0)
        return img_in

    def _dibujar_calles_con_flechas(img_in: Image.Image, tenue: bool = False) -> Image.Image:
        draw = ImageDraw.Draw(img_in)
        segs = calles.get("segmentos") or []
        if not segs and mask_urbano is not None and np.any(mask_urbano & mask):
            # Respaldo visual urbano si el polígono es rural sin calles OSM
            u_hi = np.asarray(Image.fromarray(((mask_urbano & mask).astype(np.uint8) * 255)).resize((out_w, out_h), Image.NEAREST)) > 127
            arr = np.asarray(img_in, dtype=np.uint8).copy()
            arr[u_hi] = [148, 163, 184] if tenue else [71, 85, 105]
            return Image.fromarray(arr)

        flechas_puestas: List[Tuple[float, float]] = []
        min_sep = max(24.0, min(out_w, out_h) / 11.0)
        for seg in segs:
            pts_px = [_lonlat_a_px(lon, lat, bbox_wgs84, out_w, out_h) for lon, lat in seg["coords_ll"]]
            if len(pts_px) < 2:
                continue
            col = _color_por_pendiente_calle(seg["pendiente_pct"])
            if tenue:
                col = tuple(int(0.55 * c + 0.45 * 190) for c in col)
            lw = 2 if not tenue else 1
            draw.line(pts_px, fill=col, width=lw)

            # Colocar flecha en el punto medio si hay espacio visual
            im = max(0, len(pts_px) // 2 - 1)
            x0, y0 = pts_px[im]
            x1, y1 = pts_px[min(len(pts_px) - 1, im + 1)]
            mx, my = 0.5 * (x0 + x1), 0.5 * (y0 + y1)
            if not tenue and math.hypot(x1 - x0, y1 - y0) >= 2.0:
                if not any(math.hypot(mx - fx, my - fy) < min_sep for fx, fy in flechas_puestas):
                    flechas_puestas.append((mx, my))
                    # Extender vector unitario para flecha bien visible
                    ux, uy = (x1 - x0) / math.hypot(x1 - x0, y1 - y0), (y1 - y0) / math.hypot(x1 - x0, y1 - y0)
                    _dibujar_flecha_pil(draw, mx - ux * 5.0, my - uy * 5.0, mx + ux * 6.0, my + uy * 6.0, col, head_len=8.5, head_ang_deg=28.0)
        return img_in

    def _dibujar_manzanas_y_edificios(img_in: Image.Image) -> Image.Image:
        if not urbano_osm or not urbano_osm.get("disponible"):
            return img_in
        dr_u = ImageDraw.Draw(img_in)
        for crds_m in (urbano_osm.get("manzanas_polys") or [])[:500]:
            pts = [_lonlat_a_px(x, y, bbox_wgs84, out_w, out_h) for x, y in crds_m]
            if len(pts) >= 3:
                dr_u.polygon(pts, fill=(254, 243, 199), outline=(217, 119, 6))
        for crds_e in (urbano_osm.get("edificaciones_polys") or [])[:1800]:
            pts = [_lonlat_a_px(x, y, bbox_wgs84, out_w, out_h) for x, y in crds_e]
            if len(pts) >= 3:
                dr_u.polygon(pts, fill=(148, 163, 184), outline=(71, 85, 105))
        return img_in

    # --- MAPA 1: CALLES CON SENTIDO DEL AGUA + MANZANAS Y EDIFICACIONES OSM ---
    img_base_p1 = _dibujar_manzanas_y_edificios(_base_hillshade_pil(alpha_hs=0.22))
    img_calles = _dibujar_calles_con_flechas(img_base_p1, tenue=False)

    # --- MAPA 2: ESTRUCTURAS GEOLÓGICAS Y LINEAMIENTOS ---
    img_geo = _base_hillshade_pil(tint_bg=(248, 246, 242), alpha_hs=0.58)
    arr_geo = np.asarray(img_geo, dtype=np.uint8).copy()
    e_hi = np.asarray(Image.fromarray((geo_e.astype(np.uint8) * 255)).resize((out_w, out_h), Image.NEAREST)) > 127
    c_hi = np.asarray(Image.fromarray((geo_c.astype(np.uint8) * 255)).resize((out_w, out_h), Image.NEAREST)) > 127
    arr_geo[e_hi] = [180, 83, 9]    # Ámbar quemado: escarpes / rupturas de pendiente
    arr_geo[c_hi] = [78, 42, 18]    # Sepia oscuro: crestas / lineamientos estructurales
    img_geo = Image.fromarray(arr_geo)

    # --- MAPA 3: RED DE DRENAJE NATURAL (D8) CON SENTIDO DE PENDIENTE ---
    img_dren = _dibujar_drenaje_con_flechas(_base_hillshade_pil(alpha_hs=0.28), alpha_extra=False)

    # --- MAPA 4: RED REAL INTEGRADA (CALLES + GEOLOGÍA + DRENAJE + ZONAS TWI / SPI) ---
    img_int = _base_hillshade_pil(alpha_hs=0.35)
    arr_int = np.asarray(img_int, dtype=np.uint8).copy()

    # Trazas geológicas suaves en el fondo
    arr_int[c_hi] = (0.62 * arr_int[c_hi] + 0.38 * np.array([120, 72, 36])).astype(np.uint8)

    # Zonas Críticas de Acumulación / Inundación (TWI) en cian/índigo translúcido
    in_hi = np.asarray(Image.fromarray((m_inund.astype(np.uint8) * 255)).resize((out_w, out_h), Image.NEAREST)) > 127
    arr_int[in_hi] = (0.42 * arr_int[in_hi] + 0.58 * np.array([6, 182, 212])).astype(np.uint8)

    # Corredores de Creciente / Torrencialidad (SPI) en rojo/magenta de alta energía
    to_hi = np.asarray(Image.fromarray((m_torr.astype(np.uint8) * 255)).resize((out_w, out_h), Image.NEAREST)) > 127
    arr_int[to_hi] = (0.30 * arr_int[to_hi] + 0.70 * np.array([220, 38, 38])).astype(np.uint8)

    img_int = Image.fromarray(arr_int)
    img_int = _dibujar_calles_con_flechas(img_int, tenue=True)
    img_int = _dibujar_drenaje_con_flechas(img_int, alpha_extra=True)

    def _to_png(im: Image.Image) -> bytes:
        b = io.BytesIO()
        im.save(b, format="PNG", optimize=True)
        return b.getvalue()

    # --- CAPAS RGBA TRANSPARENTES (GEORREFERENCIADAS) PARA EL VISOR FOLIUM ---
    # Se construyen con fondo transparente fuera y sobre zonas neutras para superponerlas
    # limpiamente sobre Satelital, OSM, Topográfico u Ortofoto 2024.
    mask_hi = np.asarray(Image.fromarray((mask.astype(np.uint8) * 255)).resize((out_w, out_h), Image.NEAREST)) > 127

    def _dibujar_calles_rgba(tenue: bool = False) -> Image.Image:
        im_r = Image.new("RGBA", (out_w, out_h), (0, 0, 0, 0))
        dr_r = ImageDraw.Draw(im_r)
        segs = calles.get("segmentos") or []
        if not segs and mask_urbano is not None and np.any(mask_urbano & mask):
            u_hi = np.asarray(Image.fromarray(((mask_urbano & mask).astype(np.uint8) * 255)).resize((out_w, out_h), Image.NEAREST)) > 127
            arr_u = np.zeros((out_h, out_w, 4), dtype=np.uint8)
            arr_u[u_hi] = [148, 163, 184, 150] if tenue else [51, 65, 85, 215]
            return Image.fromarray(arr_u, mode="RGBA")

        flechas_p: List[Tuple[float, float]] = []
        min_sep = max(24.0, min(out_w, out_h) / 11.0)
        for seg in segs:
            pts_px = [_lonlat_a_px(lon, lat, bbox_wgs84, out_w, out_h) for lon, lat in seg["coords_ll"]]
            if len(pts_px) < 2:
                continue
            r_c, g_c, b_c = _color_por_pendiente_calle(seg["pendiente_pct"])
            col_a = (r_c, g_c, b_c, 165 if tenue else 240)
            lw = 2 if not tenue else 1
            dr_r.line(pts_px, fill=col_a, width=lw)
            im = max(0, len(pts_px) // 2 - 1)
            x0, y0 = pts_px[im]
            x1, y1 = pts_px[min(len(pts_px) - 1, im + 1)]
            mx, my = 0.5 * (x0 + x1), 0.5 * (y0 + y1)
            if not tenue and math.hypot(x1 - x0, y1 - y0) >= 2.0:
                if not any(math.hypot(mx - fx, my - fy) < min_sep for fx, fy in flechas_p):
                    flechas_p.append((mx, my))
                    dist_s = math.hypot(x1 - x0, y1 - y0)
                    ux, uy = (x1 - x0) / dist_s, (y1 - y0) / dist_s
                    _dibujar_flecha_pil(dr_r, mx - ux * 5.0, my - uy * 5.0, mx + ux * 6.0, my + uy * 6.0, col_a, head_len=8.5, head_ang_deg=28.0)
        return im_r

    def _dibujar_drenaje_rgba(im_base: Image.Image, contraste_oscuro: bool = False) -> Image.Image:
        dr_r = ImageDraw.Draw(im_base)
        if np.any(st_mask):
            ord_grid = (hidro.get("horton_d8") or {}).get("order_grid")
            has_ord = ord_grid is not None and ord_grid.shape == (h, w)
            if not has_ord:
                log_acc = np.log1p(np.where(st_mask, acc, 0.0))
                v_pos = log_acc[st_mask]
                q55 = float(np.percentile(v_pos, 55))
                q85 = float(np.percentile(v_pos, 85))
            ys, xs = np.nonzero(st_mask)
            orden = np.argsort(acc[ys, xs])
            for k in orden:
                y, x = int(ys[k]), int(xs[k])
                r = int(recv_idx[y, x])
                if r < 0:
                    continue
                ry, rx = divmod(r, w)
                if has_ord:
                    o_c = int(ord_grid[y, x])
                    if o_c >= 6:
                        lw, col = max(4, int(round(3.1 * scale))), (4, 24, 72, 245)
                    elif o_c == 5:
                        lw, col = max(3, int(round(2.5 * scale))), (7, 46, 108, 240)
                    elif o_c == 4:
                        lw, col = max(2, int(round(1.9 * scale))), (3, 78, 146, 235)
                    elif o_c == 3:
                        lw, col = max(2, int(round(1.4 * scale))), (2, 112, 182, 230)
                    elif o_c == 2:
                        lw, col = max(1, int(round(1.05 * scale))), (14, 148, 210, 220)
                    else:
                        lw, col = 1, (56, 189, 248, 210)
                else:
                    la = float(log_acc[y, x])
                    if la >= q85:
                        lw, col = max(3, int(round(2.4 * scale))), (7, 52, 110, 240)
                    elif la >= q55:
                        lw, col = max(2, int(round(1.6 * scale))), (2, 108, 176, 230)
                    else:
                        lw, col = max(1, int(round(1.0 * scale))), (56, 189, 248, 215)
                dr_r.line(
                    [((x + 0.5) * scale, (y + 0.5) * scale), ((rx + 0.5) * scale, (ry + 0.5) * scale)],
                    fill=col,
                    width=lw,
                )
        for fl in hidro["flechas_drenaje"]:
            x0, y0 = fl["px0"]
            x1, y1 = fl["px1"]
            sx0, sy0 = (x0 + 0.5) * scale, (y0 + 0.5) * scale
            sx1, sy1 = (x1 + 0.5) * scale, (y1 + 0.5) * scale
            if contraste_oscuro:
                _dibujar_flecha_pil(dr_r, sx0, sy0, sx1, sy1, (15, 23, 42, 245), head_len=10.5, head_ang_deg=30.0)
                _dibujar_flecha_pil(dr_r, sx0, sy0, sx1, sy1, (56, 189, 248, 245), head_len=8.0, head_ang_deg=26.0)
            else:
                _dibujar_flecha_pil(dr_r, sx0, sy0, sx1, sy1, (14, 165, 233, 240), head_len=10.5, head_ang_deg=30.0)
                _dibujar_flecha_pil(dr_r, sx0, sy0, sx1, sy1, (2, 44, 88, 245), head_len=7.5, head_ang_deg=26.0)
        return im_base

    # Overlay 1: Calles con sentido (RGBA transparente)
    ov_calles = _dibujar_calles_rgba(tenue=False)

    # Overlay 2: Geología y Lineamientos (escarpes ámbar + crestas sepia sobre alpha=0)
    arr_ov_geo = np.zeros((out_h, out_w, 4), dtype=np.uint8)
    arr_ov_geo[e_hi] = [217, 119, 6, 205]    # Escarpes / quiebres de pendiente
    arr_ov_geo[c_hi] = [120, 53, 15, 235]    # Crestas / lineamientos estructurales
    ov_geo = Image.fromarray(arr_ov_geo, mode="RGBA")

    # Overlay 3: Red de Drenaje Natural D8 (RGBA transparente)
    ov_dren = _dibujar_drenaje_rgba(Image.new("RGBA", (out_w, out_h), (0, 0, 0, 0)), contraste_oscuro=False)

    # Overlay 4: Red Real Integrada (TWI + SPI + Geología + Calles + Drenaje D8 en RGBA transparente)
    arr_ov_int = np.zeros((out_h, out_w, 4), dtype=np.uint8)
    arr_ov_int[c_hi] = [120, 72, 36, 130]
    arr_ov_int[in_hi] = [6, 182, 212, 170]
    arr_ov_int[to_hi] = [220, 38, 38, 195]
    ov_int = Image.fromarray(arr_ov_int, mode="RGBA")
    ov_int = Image.alpha_composite(ov_int, _dibujar_calles_rgba(tenue=True))
    ov_int = _dibujar_drenaje_rgba(ov_int, contraste_oscuro=True)
    # Limpiar estrictamente fuera del polígono
    arr_clean = np.asarray(ov_int, dtype=np.uint8).copy()
    arr_clean[~mask_hi, 3] = 0
    ov_int = Image.fromarray(arr_clean, mode="RGBA")

    return {
        "mapa_calles": _to_png(img_calles),
        "mapa_geologia": _to_png(img_geo),
        "mapa_drenaje": _to_png(img_dren),
        "mapa_integrado": _to_png(img_int),
        "overlay_calles_rgba": _to_png(ov_calles),
        "overlay_geologia_rgba": _to_png(ov_geo),
        "overlay_drenaje_rgba": _to_png(ov_dren),
        "overlay_integrado_rgba": _to_png(ov_int),
    }


# ==============================================================================
# 5. ÍNDICE DE TORRENCIALIDAD MORFOMÉTRICA–FRACTAL (Ct, MELTON M e I_TMF 0-100)
# ==============================================================================
def calcular_indice_torrencialidad(
    stats_dem: Dict[str, Any],
    metricas_fractal: Dict[str, Any],
    metricas_escaladas: Dict[str, Any],
    pct_urbano: Optional[float] = None,
    pct_bosque: Optional[float] = None,
    horton_d8: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Calcula tres indicadores complementarios de torrencialidad y respuesta hidrológica:
      1. Coeficiente de Torrencialidad Clásico (Ct = D1 * Dd, Gravelius / IDEAM).
      2. Número de Melton (M = Relieve_km / sqrt(Area_km2), Melton 1965):
         M >= 0.30 indica susceptibilidad a avenidas torrenciales / flujos de detritos.
      3. Índice Compuesto de Torrencialidad Morfométrica-Fractal (I_TMF ∈ [0, 100]):
         ponderea Ct (25%), Energía de Relieve/Melton (25%), Complejidad Fractal D2D (15%),
         Encajonamiento Estructural (15%) e Impermeabilización/Cobertura (20%).
    """
    area_km2 = max(0.01, float(stats_dem.get("area_km2") or metricas_escaladas.get("area_dominio_hull") or 1.0))
    relieve_m = float(stats_dem.get("relieve_m") or 0.0)
    pend_pct = float(stats_dem.get("pendiente_media_pct") or 0.0)

    hd8 = horton_d8 or {}
    if int(hd8.get("n_cauces_orden1") or 0) > 0:
        n1 = int(hd8["n_cauces_orden1"])
    else:
        conteo_ord = metricas_fractal.get("conteo_ordenes_strahler") or {}
        n1 = int(conteo_ord.get(1) or conteo_ord.get("1") or max(1, metricas_fractal.get("extremos_terminales", 1)))
    d1 = n1 / area_km2  # Frecuencia de cauces Orden 1 (cauces / km²)

    if float(hd8.get("longitud_red_d8_km") or 0.0) > 0.0:
        l_tot_km = float(hd8["longitud_red_d8_km"])
    else:
        l_tot_km = float(metricas_escaladas.get("longitud_total_red") or 0.0) if metricas_escaladas.get("escala_calibrada") else 0.0
    dd = (l_tot_km / area_km2) if l_tot_km > 0 else float(metricas_escaladas.get("densidad_red_dominio") or 0.0)
    ct_clasico = d1 * dd  # Coeficiente de Torrencialidad Gravelius (cauces*km / km^4)

    melton = (relieve_m / 1000.0) / math.sqrt(area_km2)

    d2 = float(metricas_fractal.get("dimension_fractal_2d") or 1.35)
    aniso = float(metricas_fractal.get("anisotropia_direccional") or 0.25)
    sinu = float(metricas_fractal.get("sinuosidad_media") or 1.15)
    rb = float(hd8.get("relacion_bifurcacion_rb") or metricas_fractal.get("relacion_bifurcacion_rb") or 3.5)
    ang = metricas_fractal.get("angulo_mediano_deg")

    # Sub-índices normalizados [0, 100] con saturación logarítmica/física robusta
    # 1) Ct clásico (Ct=0 -> 0, Ct=1 -> 45, Ct=5 -> 85, Ct>=12 -> 100)
    s_ct = float(np.clip(math.log1p(ct_clasico * 1.6) / math.log1p(12.0 * 1.6) * 100.0, 0.0, 100.0))

    # 2) Energía del relieve: 60% Melton (0.60 -> 100) + 40% Pendiente media (45% -> 100)
    s_melton = float(np.clip((melton / 0.60) * 100.0, 0.0, 100.0))
    s_pend = float(np.clip((pend_pct / 45.0) * 100.0, 0.0, 100.0))
    s_relieve = 0.60 * s_melton + 0.40 * s_pend

    # 3) Complejidad fractal D2D + densidad de drenaje Dd
    s_d2 = float(np.clip(((d2 - 1.05) / 0.75) * 100.0, 0.0, 100.0))
    s_dd = float(np.clip((dd / 4.0) * 100.0, 0.0, 100.0))
    s_fractal = 0.55 * s_d2 + 0.45 * s_dd

    # 4) Encajonamiento estructural: alta anisotropía + baja sinuosidad + ángulo agudo + Rb
    s_aniso = float(np.clip((aniso / 0.80) * 100.0, 0.0, 100.0))
    s_rect = float(np.clip(((1.45 - sinu) / 0.45) * 100.0, 0.0, 100.0))
    s_ang = float(np.clip(((75.0 - float(ang)) / 45.0) * 100.0, 0.0, 100.0)) if ang is not None else 50.0
    s_rb = float(np.clip(((rb - 2.0) / 3.5) * 100.0, 0.0, 100.0))
    s_estructural = 0.35 * s_aniso + 0.30 * s_rect + 0.20 * s_ang + 0.15 * s_rb

    # 5) Cobertura / Impermeabilización (si hay Cob2026)
    if pct_urbano is not None and pct_bosque is not None:
        s_cobertura = float(np.clip(0.65 * pct_urbano + 0.35 * max(0.0, 100.0 - pct_bosque), 0.0, 100.0))
        i_tmf = 0.25 * s_ct + 0.25 * s_relieve + 0.15 * s_fractal + 0.15 * s_estructural + 0.20 * s_cobertura
    else:
        s_cobertura = None
        i_tmf = (0.25 * s_ct + 0.25 * s_relieve + 0.15 * s_fractal + 0.15 * s_estructural) / 0.80

    i_tmf = round(float(np.clip(i_tmf, 0.0, 100.0)), 1)

    if i_tmf >= 75.0:
        cat, col = "Muy Alta / Crítica", "#dc2626"
    elif i_tmf >= 55.0:
        cat, col = "Alta", "#ea580c"
    elif i_tmf >= 30.0:
        cat, col = "Moderada", "#d97706"
    else:
        cat, col = "Baja", "#15803d"

    tipo_amenaza = (
        "Avenida torrencial / flujo de detritos (Melton ≥ 0.30)"
        if melton >= 0.30
        else (
            "Creciente súbita en ladera / drenaje rápido"
            if (pend_pct >= 18.0 or i_tmf >= 55.0)
            else "Anegamiento / inundación lenta en fondos de valle"
        )
    )

    return {
        "indice_torrencialidad_tmf": i_tmf,
        "categoria_torrencialidad": cat,
        "color_hex": col,
        "tipo_amenaza_dominante": tipo_amenaza,
        "coef_torrencialidad_ct": round(ct_clasico, 3),
        "numero_melton": round(melton, 3),
        "n_cauces_orden1": n1,
        "densidad_orden1_d1": round(d1, 3),
        "densidad_drenaje_dd": round(dd, 3),
        "componentes_0_100": {
            "Ct clásico (D₁·Dd) [25%]": round(s_ct, 1),
            "Relieve y Melton [25%]": round(s_relieve, 1),
            "Fractalidad (D₂D·Dd) [15%]": round(s_fractal, 1),
            "Encajonamiento estructural [15%]": round(s_estructural, 1),
            **(
                {"Impermeabilización / Cobertura [20%]": round(s_cobertura, 1)}
                if s_cobertura is not None
                else {}
            ),
        },
    }


# ==============================================================================
# 6. ORQUESTADOR DE ANÁLISIS COMPLETO SOBRE 1 POLÍGONO ALEPH + MAPA FOLIUM
# ==============================================================================
def ejecutar_analisis_hidrorriesgo_poligono(
    gdf_poligono: Any,
    nombre_territorio: str,
    path_dem: str,
    path_cov: Optional[str] = None,
    percentil_drenaje: float = 94.5,
    incluir_calles_osm: bool = True,
    max_dim: int = 384,
    umbral_area_km2: Optional[float] = None,
    incluir_manzanas_osm: bool = True,
) -> Dict[str, Any]:
    """
    Ejecuta en un solo llamado el paquete hidromorfológico completo sobre el polígono activo:
      - Recorte DEM + D8 Priority-Flood + TWI + SPI + Geología.
      - Morfometría fractal de la red D8 (vía `fractal_engine`).
      - Coberturas opcionales (`Cob2026`: % Bosque, % Urbano).
      - Descarga de calles OSM con elevación DEM y sentido del agua.
      - Índice de torrencialidad (`Ct`, Melton `M`, `I_TMF`).
      - 4 mapas sincronizados (Panel 2×2).
    """
    rec_dem = fai._leer_y_recortar_raster_a_poligono(
        path_dem, gdf_poligono, max_dim=max_dim, es_cobertura=False
    )
    bbox = rec_dem["bbox_wgs84"]

    hidro = analizar_hidromorfologia_dem(
        dem_arr=rec_dem["arr"],
        valid_mask=rec_dem["valid_mask"],
        bbox_wgs84=bbox,
        pixel_size_m=rec_dem["pixel_size_m"],
        percentil_drenaje=percentil_drenaje,
        umbral_area_km2=umbral_area_km2,
    )
    horton_d8 = hidro.get("horton_d8") or {}

    # Reutilizar `res_d8` precalculado (cero reproceso Priority-Flood) a alta resolución
    dim_frac = min(1024, max(512, int(max_dim)))
    png_d8, _ = fai.renderizar_capa_hidrografia_png(
        rec_dem["arr"], rec_dem["valid_mask"],
        pixel_size_m=rec_dem["pixel_size_m"],
        percentil_umbral=percentil_drenaje,
        target_max_dim=dim_frac,
        umbral_area_km2=umbral_area_km2,
        res_d8_precalc=hidro.get("res_d8"),
    )
    img_d8 = Image.open(io.BytesIO(png_d8))
    cal_d8 = ft.construir_calibracion_escala(
        dimensiones_px=img_d8.size,
        unidad="km",
        modo_calibracion="georreferencia_bbox",
        bbox_wgs84=bbox,
    )
    res_frac = fe.ejecutar_analisis_fractal_completo(
        image_pil=img_d8,
        modo_segmentacion="contraluz",
        max_dim=dim_frac,
        min_tamano_objeto=12 if int(max_dim) >= 768 else 16,
        tipologia="hidrologia",
        subtipo="cuenca_dendritica",
        calibracion_escala=cal_d8,
    )
    # Inyectar jerarquía topológica D8 exacta en métricas compactas para consistencia física
    if int(horton_d8.get("orden_strahler_max") or 0) > 0:
        res_frac["metricas_compactas"]["orden_strahler_max"] = int(horton_d8["orden_strahler_max"])
        res_frac["metricas_compactas"]["relacion_bifurcacion_rb"] = horton_d8.get("relacion_bifurcacion_rb")
        res_frac["metricas_compactas"]["conteo_ordenes_strahler"] = horton_d8.get("conteo_ordenes_strahler")

    # Coberturas opcionales (% bosque y % urbano)
    pct_bosque: Optional[float] = None
    pct_urbano: Optional[float] = None
    mask_urb_aligned: Optional[np.ndarray] = None
    if path_cov and os.path.isfile(path_cov):
        try:
            rec_cov = fai._leer_y_recortar_raster_a_poligono(
                path_cov, gdf_poligono, max_dim=max_dim, es_cobertura=True
            )
            nat_ids, urb_ids = fai._identificar_clases_natural_urbano()
            vc = rec_cov["valid_mask"]
            n_vc = max(1, int(np.count_nonzero(vc)))
            m_nat = vc & np.isin(rec_cov["arr"], list(nat_ids))
            m_urb = vc & np.isin(rec_cov["arr"], list(urb_ids))
            pct_bosque = round(float(np.count_nonzero(m_nat)) / n_vc * 100.0, 2)
            pct_urbano = round(float(np.count_nonzero(m_urb)) / n_vc * 100.0, 2)
            h_d, w_d = hidro["shape"]
            mask_urb_aligned = (
                np.asarray(Image.fromarray((m_urb.astype(np.uint8) * 255)).resize((w_d, h_d), Image.NEAREST)) > 127
            )
        except Exception:
            pass

    # Calles OSM con sentido de pendiente
    if incluir_calles_osm:
        calles = descargar_calles_osm_y_pendiente(
            gdf_poligono=gdf_poligono,
            dem_fill=hidro["dem_fill"],
            valid_mask=hidro["valid_mask"],
            bbox_wgs84=bbox,
            mask_inundacion=hidro["mask_inundacion"],
        )
    else:
        calles = {
            "disponible": False,
            "origen": "Omitido por el usuario",
            "segmentos": [],
            "geojson_calles": {"type": "FeatureCollection", "metadata": {"crs": "EPSG:4326"}, "features": []},
            "stats_calles": {"n_tramos": 0, "longitud_vial_km": 0.0, "pendiente_vial_media_pct": None, "n_tramos_torrenciales": 0, "n_tramos_anegamiento": 0},
        }

    # Índice de torrencialidad (alimentado con red D8 topológica exacta)
    torr = calcular_indice_torrencialidad(
        stats_dem=hidro["stats_dem"],
        metricas_fractal=res_frac["metricas"],
        metricas_escaladas=res_frac["metricas_escaladas"],
        pct_urbano=pct_urbano,
        pct_bosque=pct_bosque,
        horton_d8=horton_d8,
    )

    # Manzanas y Edificaciones OSM (para escala barrio / comuna / microcuenca urbana <= 28 km²)
    if incluir_manzanas_osm:
        urbano_osm = descargar_manzanas_y_edificaciones_osm(
            gdf_poligono=gdf_poligono,
            bbox_wgs84=bbox,
            calles_geojson=calles.get("geojson_calles"),
        )
    else:
        urbano_osm = {
            "disponible": False,
            "origen": "Omitido por el usuario",
            "edificaciones_polys": [],
            "manzanas_polys": [],
            "geojson_edificaciones": {"type": "FeatureCollection", "metadata": {"crs": "EPSG:4326"}, "features": []},
            "geojson_manzanas": {"type": "FeatureCollection", "metadata": {"crs": "EPSG:4326"}, "features": []},
            "stats_urbano": {"n_edificaciones": 0, "n_manzanas": 0, "area_construida_ha": 0.0, "pct_huella_construida": 0.0, "d2d_edificaciones": None, "lacunaridad_edificaciones": None},
        }

    # Panel de 4 mapas sincronizados (2x2) a resolución acorde a `max_dim`
    mapas_png = renderizar_cuatro_mapas_hidromorfologia(
        hidro=hidro,
        calles=calles,
        bbox_wgs84=bbox,
        mask_urbano=mask_urb_aligned,
        target_max_dim=max(560, min(1150, int(max_dim))),
        urbano_osm=urbano_osm,
    )

    return {
        "nombre_territorio": nombre_territorio,
        "bbox_wgs84": bbox,
        "ancho_km": rec_dem["ancho_km"],
        "alto_km": rec_dem["alto_km"],
        "pixel_size_m": rec_dem["pixel_size_m"],
        "hidro": hidro,
        "calles": calles,
        "urbano_osm": urbano_osm,
        "fractal": res_frac["metricas_compactas"],
        "fractal_escalado": res_frac["metricas_escaladas"],
        "torrencialidad": torr,
        "pct_bosque": pct_bosque,
        "pct_urbano": pct_urbano,
        "mapas_png": mapas_png,
    }


def construir_mapa_hidrorriesgo_folium(
    res_hr: Dict[str, Any],
    gdf_poligono: Any = None,
    en_medellin: bool = True,
) -> Any:
    """
    Construye un mapa interactivo Folium (Pantalla Completa) integrando:
      - Calles orientadas aguas abajo con flechas SVG + tooltip de pendiente (%).
      - Red de drenaje D8 con flechas SVG de sentido del agua.
      - Zonas críticas de acumulación / inundación (TWI).
      - Corredores de creciente / torrencialidad (SPI).
      - Fondos Satelital, OSM, Esri Claro, OpenTopoMap y Ortofoto 2024 / LiDAR Medellín.
    """
    import folium
    from folium import plugins

    bbox = res_hr["bbox_wgs84"]
    lon_min, lat_min, lon_max, lat_max = bbox
    lat_c, lon_c = 0.5 * (lat_min + lat_max), 0.5 * (lon_min + lon_max)

    m = folium.Map(location=[lat_c, lon_c], zoom_start=14, tiles=None, control_scale=True, prefer_canvas=True)

    folium.TileLayer(
        tiles="https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
        attr="Esri World Imagery",
        name="🛰️ Satelital (Esri)",
        overlay=False, control=True, show=True, max_zoom=19,
    ).add_to(m)
    folium.TileLayer(tiles="OpenStreetMap", name="🗺️ OpenStreetMap", overlay=False, control=True, show=False).add_to(m)
    folium.TileLayer(
        tiles="https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Light_Gray_Base/MapServer/tile/{z}/{y}/{x}",
        attr="Esri World Gray Canvas",
        name="⬜ Mapa Claro (Esri)",
        overlay=False, control=True, show=False, max_zoom=16,
    ).add_to(m)
    folium.TileLayer(
        tiles="https://tile.opentopomap.org/{z}/{x}/{y}.png",
        attr="© OpenTopoMap",
        name="⛰️ Topográfico (OpenTopoMap)",
        overlay=False, control=True, show=False, max_zoom=17,
    ).add_to(m)

    if en_medellin:
        try:
            try:
                from modules import fractal_map_viewer as fmv
            except ImportError:
                import fractal_map_viewer as fmv
            l_o = fmv._resolver_nombre_capa_wms(fmv.WMS_MEDELLIN_ORTOFOTO_2024, "Ortofoto_Medellin_2024")
            folium.WmsTileLayer(
                url=fmv.WMS_MEDELLIN_ORTOFOTO_2024, name="📸 Ortofoto Medellín 2024 (10 cm)",
                layers=l_o, fmt="image/png", transparent=False, version="1.3.0",
                attr="Alcaldía de Medellín", overlay=False, control=True, show=False,
            ).add_to(m)
            # Capa oficial Catastro / Manzanas GeoMedellín (WMS opcional activable en LayerControl)
            wms_cat_url = "https://www.medellin.gov.co/mapas/services/ServiciosCatastro/OPENDATA_Catastro/MapServer/WMSServer"
            l_cat = fmv._resolver_nombre_capa_wms(wms_cat_url, "0")
            folium.WmsTileLayer(
                url=wms_cat_url, name="🏛️ Catastro / Manzanas GeoMedellín (WMS)",
                layers=l_cat, fmt="image/png", transparent=True, version="1.3.0",
                attr="GeoMedellín — Alcaldía de Medellín", overlay=True, control=True, show=False, opacity=0.72,
            ).add_to(m)
        except Exception:
            pass

    # Polígono
    if gdf_poligono is not None and not getattr(gdf_poligono, "empty", True):
        try:
            z = gdf_poligono.copy()
            if z.crs is None:
                z = z.set_crs(epsg=4326)
            elif z.crs.to_epsg() != 4326:
                z = z.to_crs("+proj=longlat +datum=WGS84 +no_defs")
            fg_p = folium.FeatureGroup(name=f"🔷 Polígono ({res_hr['nombre_territorio']})", show=True)
            folium.GeoJson(
                data=json.loads(z[["geometry"]].to_json()),
                style_function=lambda _: {"color": "#14b8a6", "weight": 2.8, "fillOpacity": 0.04, "dashArray": "6,4"},
            ).add_to(fg_p)
            fg_p.add_to(m)
        except Exception:
            pass

    # Zonas Críticas de Inundación (TWI)
    gj_in = res_hr["hidro"]["geojson_inundacion_twi"]
    if gj_in.get("features"):
        fg_in = folium.FeatureGroup(name=f"💧 Zonas Críticas Acumulación / Inundación TWI ({len(gj_in['features'])})", show=True)
        folium.GeoJson(
            data=gj_in,
            style_function=lambda _: {"color": "#0891b2", "weight": 1.6, "fillColor": "#06b6d4", "fillOpacity": 0.48},
            tooltip=folium.GeoJsonTooltip(fields=["zona_id", "area_ha"], aliases=["Zona TWI #", "Área (ha):"]),
        ).add_to(fg_in)
        fg_in.add_to(m)

    # Corredores Críticos de Torrencialidad (SPI)
    gj_to = res_hr["hidro"]["geojson_torrencialidad_spi"]
    if gj_to.get("features"):
        fg_to = folium.FeatureGroup(name=f"⚡ Corredores de Creciente / Torrencialidad SPI ({len(gj_to['features'])})", show=True)
        folium.GeoJson(
            data=gj_to,
            style_function=lambda _: {"color": "#b91c1c", "weight": 1.8, "fillColor": "#ef4444", "fillOpacity": 0.55},
            tooltip=folium.GeoJsonTooltip(fields=["zona_id", "area_ha"], aliases=["Corredor SPI #", "Área (ha):"]),
        ).add_to(fg_to)
        fg_to.add_to(m)

    # Red de Drenaje D8 + Flechas SVG de sentido del agua
    gj_d8 = res_hr["hidro"]["geojson_drenaje_d8"]
    if gj_d8.get("features"):
        fg_d8 = folium.FeatureGroup(name=f"🌊 Red de Drenaje D8 con Sentido del Agua ({len(gj_d8['features'])})", show=True)
        _col_ord = {1: "#38bdf8", 2: "#0ea5e9", 3: "#0284c7", 4: "#1d4ed8", 5: "#1e3a8a", 6: "#0f172a"}
        folium.GeoJson(
            data=gj_d8,
            style_function=lambda feat: {
                "color": _col_ord.get(min(6, int((feat.get("properties") or {}).get("orden_strahler", 1))), "#0f172a"),
                "weight": min(5.5, 1.3 + 0.75 * max(0, int((feat.get("properties") or {}).get("orden_strahler", 1)) - 1)),
                "opacity": 0.94,
            },
            tooltip=folium.GeoJsonTooltip(
                fields=["cauce_id", "orden_strahler", "pendiente_pct", "sentido_agua"],
                aliases=["Cauce #", "Orden Strahler:", "Pendiente (%):", "Sentido:"],
            ),
        ).add_to(fg_d8)

        for fl in res_hr["hidro"]["flechas_drenaje"][:65]:
            ang = fl["bearing_deg"]
            svg = (
                f'<div style="transform:rotate({ang}deg);width:16px;height:16px;display:flex;align-items:center;justify-content:center;">'
                f'<svg width="14" height="14" viewBox="0 0 14 14"><polygon points="7,0 13,13 7,9.5 1,13" fill="#38bdf8" stroke="#0c4a6e" stroke-width="1.2"/></svg></div>'
            )
            folium.Marker(
                location=[0.5 * (fl["lat0"] + fl["lat1"]), 0.5 * (fl["lon0"] + fl["lon1"])],
                icon=folium.DivIcon(html=svg, icon_size=(16, 16), icon_anchor=(8, 8)),
                tooltip=f"🌊 Flujo D8 · Pend {fl['slope_pct']}% · {fl['z_ini_m']} m → {fl['z_fin_m']} m",
            ).add_to(fg_d8)
        fg_d8.add_to(m)

    # Manzanas y Edificaciones Urbanas (OpenStreetMap)
    urb_d = res_hr.get("urbano_osm") or {}
    gj_mz = urb_d.get("geojson_manzanas") or {}
    if gj_mz.get("features"):
        fg_mz = folium.FeatureGroup(name=f"🏘️ Manzanas Urbanas OSM ({len(gj_mz['features'])})", show=True)
        folium.GeoJson(
            data=gj_mz,
            style_function=lambda _: {"color": "#d97706", "weight": 1.8, "fillColor": "#fde68a", "fillOpacity": 0.22},
            tooltip=folium.GeoJsonTooltip(fields=["manzana_id", "n_edificaciones", "area_ha"], aliases=["Manzana #", "Edificaciones:", "Área (ha):"]),
        ).add_to(fg_mz)
        fg_mz.add_to(m)

    gj_ed = urb_d.get("geojson_edificaciones") or {}
    if gj_ed.get("features"):
        fg_ed = folium.FeatureGroup(name=f"🏢 Edificaciones / Huellas OSM ({len(gj_ed['features'])})", show=True)
        folium.GeoJson(
            data=gj_ed,
            style_function=lambda _: {"color": "#334155", "weight": 0.9, "fillColor": "#64748b", "fillOpacity": 0.45},
            tooltip=folium.GeoJsonTooltip(fields=["nombre", "tipo", "area_m2"], aliases=["Edificación:", "Uso/Tipo:", "Área (m²):"]),
        ).add_to(fg_ed)
        fg_ed.add_to(m)

    # Red Vial / Calles + Flechas SVG de sentido de pendiente
    gj_c = res_hr["calles"]["geojson_calles"]
    if gj_c.get("features"):
        fg_c = folium.FeatureGroup(name=f"🛣️ Calles con Sentido de Pendiente ({len(gj_c['features'])})", show=True)
        folium.GeoJson(
            data=gj_c,
            style_function=lambda feat: {
                "color": _hex_por_pendiente_calle(float((feat.get("properties") or {}).get("pendiente_pct") or 0.0)),
                "weight": 2.2,
                "opacity": 0.86,
            },
            tooltip=folium.GeoJsonTooltip(fields=["via", "pendiente_pct", "sentido_agua", "riesgo_vial"], aliases=["Vía:", "Pendiente (%):", "Sentido:", "Riesgo:"]),
        ).add_to(fg_c)

        # Flechas en una muestra bien espaciada de calles principales/empinadas
        segs_ord = sorted(res_hr["calles"]["segmentos"], key=lambda s: s["pendiente_pct"], reverse=True)
        for seg in segs_ord[:85]:
            mlon, mlat = seg["mid_lonlat"]
            ang = seg["bearing_deg"]
            col = seg["color_hex"]
            svg = (
                f'<div style="transform:rotate({ang}deg);width:14px;height:14px;display:flex;align-items:center;justify-content:center;">'
                f'<svg width="12" height="12" viewBox="0 0 12 12"><polygon points="6,0 11,11 6,8 1,11" fill="{col}" stroke="#ffffff" stroke-width="0.9"/></svg></div>'
            )
            folium.Marker(
                location=[mlat, mlon],
                icon=folium.DivIcon(html=svg, icon_size=(14, 14), icon_anchor=(7, 7)),
                tooltip=f"🛣️ {seg['nombre']} · Pend {seg['pendiente_pct']}% · {seg['z_ini_m']} m → {seg['z_fin_m']} m",
            ).add_to(fg_c)
        fg_c.add_to(m)

    # --- LAS 4 CAPAS DEL PANEL COMPARATIVO COMO OVERLAYS ACTIVABLES / DESACTIVABLES ---
    mp_all = res_hr.get("mapas_png") or {}
    import base64 as _b64

    def _add_panel_overlay(key_rgba: str, key_fallback: str, nombre_capa: str, show_default: bool = False, opacity: float = 0.88) -> None:
        png_b = mp_all.get(key_rgba) or mp_all.get(key_fallback)
        if not png_b:
            return
        data_uri = "data:image/png;base64," + _b64.b64encode(png_b).decode("ascii")
        folium.raster_layers.ImageOverlay(
            image=data_uri,
            bounds=[[lat_min, lon_min], [lat_max, lon_max]],
            opacity=opacity,
            interactive=False,
            cross_origin=False,
            name=nombre_capa,
            overlay=True,
            control=True,
            show=show_default,
        ).add_to(m)

    _add_panel_overlay(
        "overlay_geologia_rgba", "mapa_geologia",
        "🏔️ Panel 2: Estructuras Geológicas y Lineamientos",
        show_default=False, opacity=0.86,
    )
    _add_panel_overlay(
        "overlay_calles_rgba", "mapa_calles",
        "🛣️ Panel 1: Red Vial / Calles con Sentido (Capa PNG)",
        show_default=False, opacity=0.90,
    )
    _add_panel_overlay(
        "overlay_drenaje_rgba", "mapa_drenaje",
        "🌊 Panel 3: Red de Drenaje Natural D8 Completa (Capa PNG)",
        show_default=False, opacity=0.90,
    )
    _add_panel_overlay(
        "overlay_integrado_rgba", "mapa_integrado",
        "⚡ Panel 4: Red Real Integrada + TWI/SPI (Capa PNG)",
        show_default=False, opacity=0.86,
    )

    plugins.Fullscreen(position="topleft", title="Pantalla Completa", title_cancel="Salir", force_separate_button=True).add_to(m)
    plugins.MeasureControl(position="topleft", primary_length_unit="meters", secondary_length_unit="kilometers", primary_area_unit="hectares").add_to(m)
    plugins.MousePosition(position="bottomright", separator=" , ", prefix="WGS84:", num_digits=5).add_to(m)
    folium.LayerControl(collapsed=False, position="topright").add_to(m)
    m.fit_bounds([[lat_min, lon_min], [lat_max, lon_max]], padding=(16, 16))

    try:
        from modules import fractal_wms_legend as fwl
    except ImportError:
        import fractal_wms_legend as fwl

    secciones_hr = [
        {
            "titulo": "🌊 Red de Drenaje D8 (Horton-Strahler)",
            "match": "Drenaje",
            "visible_inicial": bool(gj_d8.get("features")),
            "items": [
                {"color": "#38bdf8", "forma": "line", "label": "Orden 1–2 (Cabeceras y tributarios)"},
                {"color": "#0284c7", "forma": "line", "label": "Orden 3–4 (Cauces intermedios)"},
                {"color": "#1e3a8a", "forma": "line", "label": "Orden 5–6 (Cauce principal)"},
                {"color": "#38bdf8", "borde": "#0c4a6e", "forma": "triangle", "label": "Flecha = sentido exacto aguas abajo"},
            ],
        },
        {
            "titulo": "🛣️ Calles por Pendiente Longitudinal",
            "match": "Calles",
            "visible_inicial": bool(gj_c.get("features")),
            "items": [
                {"color": "#0284c7", "forma": "line", "label": "Suave (< 3% · posible encharcamiento)"},
                {"color": "#d97706", "forma": "line", "label": "Moderada (3 – 8%)"},
                {"color": "#ea580c", "forma": "line", "label": "Alta (8 – 15% · escorrentía rápida)"},
                {"color": "#b91c1c", "forma": "line", "label": "Torrencial (> 15% · alta energía)"},
            ],
        },
        {
            "titulo": "💧 Zonas Críticas de Inundación (TWI)",
            "match": "TWI",
            "visible_inicial": bool(gj_in.get("features")),
            "items": [
                {"color": "#06b6d4", "borde": "#0891b2", "forma": "box", "label": "Convergencia / anegamiento (TWI ≥ P90)"},
            ],
        },
        {
            "titulo": "⚡ Corredores de Creciente (SPI)",
            "match": "SPI",
            "visible_inicial": bool(gj_to.get("features")),
            "items": [
                {"color": "#ef4444", "borde": "#b91c1c", "forma": "box", "label": "Alta potencia erosiva / torrencialidad"},
            ],
        },
        {
            "titulo": "🏘️ Trama Urbana (OSM)",
            "match": "Manzanas",
            "visible_inicial": bool(gj_mz.get("features")),
            "items": [
                {"color": "#fde68a", "borde": "#d97706", "forma": "box", "label": "Manzanas urbanas delimitadas"},
                {"color": "#64748b", "borde": "#334155", "forma": "box", "label": "Edificaciones / huellas construidas"},
            ],
        },
        {
            "titulo": "🏔️ Estructuras Geológicas (Panel 2)",
            "match": "Geológicas",
            "visible_inicial": False,
            "items": [
                {"color": "#78350f", "forma": "line", "label": "Crestas y lineamientos estructurales"},
                {"color": "#d97706", "forma": "line", "label": "Escarpes / quiebres de pendiente"},
            ],
        },
    ]
    fwl.agregar_leyenda_dinamica_folium(
        m,
        titulo="Convenciones — Escorrentía y Riesgo",
        subtitulo=f"{res_hr.get('nombre_territorio', '')} · Dinámica por capa",
        secciones=secciones_hr,
    )
    return m


# ==============================================================================
# 7. MOTOR BATCH: MATRIZ MAESTRA MULTI-CUENCA / UNIDADES DE ANÁLISIS
# ==============================================================================
def evaluar_unidad_para_matriz_maestra(
    gdf_unidad: gpd.GeoDataFrame,
    nombre_unidad: str,
    path_dem: str,
    path_cov: Optional[str] = None,
    percentil_drenaje: float = 94.5,
    max_dim: int = 256,
    umbral_area_km2: Optional[float] = None,
) -> Dict[str, Any]:
    """
    Calcula en formato rápido y reproducible la fila completa de la Matriz Maestra
    para una unidad de análisis (cuenca, microcuenca, vereda, municipio o departamento),
    utilizando el grafo topológico D8 exacto para Orden Strahler (hasta Orden 6–7),
    Rb de Horton, N1 y longitud real de la red en km.
    """
    rec_dem = fai._leer_y_recortar_raster_a_poligono(
        path_dem, gdf_unidad, max_dim=max_dim, es_cobertura=False
    )
    bbox = rec_dem["bbox_wgs84"]
    hidro = analizar_hidromorfologia_dem(
        dem_arr=rec_dem["arr"],
        valid_mask=rec_dem["valid_mask"],
        bbox_wgs84=bbox,
        pixel_size_m=rec_dem["pixel_size_m"],
        percentil_drenaje=percentil_drenaje,
        umbral_area_km2=umbral_area_km2,
    )
    horton_d8 = hidro.get("horton_d8") or {}

    dim_frac = min(1024, max(256, int(max_dim)))
    png_d8, _ = fai.renderizar_capa_hidrografia_png(
        rec_dem["arr"], rec_dem["valid_mask"],
        pixel_size_m=rec_dem["pixel_size_m"],
        percentil_umbral=percentil_drenaje,
        target_max_dim=dim_frac,
        umbral_area_km2=umbral_area_km2,
        res_d8_precalc=hidro.get("res_d8"),
    )
    img_d8 = Image.open(io.BytesIO(png_d8))
    cal_d8 = ft.construir_calibracion_escala(
        dimensiones_px=img_d8.size,
        unidad="km",
        modo_calibracion="georreferencia_bbox",
        bbox_wgs84=bbox,
    )
    res_f = fe.ejecutar_analisis_fractal_completo(
        image_pil=img_d8,
        modo_segmentacion="contraluz",
        max_dim=dim_frac,
        min_tamano_objeto=12,
        tipologia="hidrologia",
        subtipo="cuenca_dendritica",
        calibracion_escala=cal_d8,
    )

    pct_bosque, pct_urbano = None, None
    if path_cov and os.path.isfile(path_cov):
        try:
            rec_c = fai._leer_y_recortar_raster_a_poligono(
                path_cov, gdf_unidad, max_dim=min(512, max_dim), es_cobertura=True
            )
            nat_ids, urb_ids = fai._identificar_clases_natural_urbano()
            vc = rec_c["valid_mask"]
            n_vc = max(1, int(np.count_nonzero(vc)))
            pct_bosque = round(float(np.count_nonzero(vc & np.isin(rec_c["arr"], list(nat_ids)))) / n_vc * 100.0, 2)
            pct_urbano = round(float(np.count_nonzero(vc & np.isin(rec_c["arr"], list(urb_ids)))) / n_vc * 100.0, 2)
        except Exception:
            pass

    sd = hidro["stats_dem"]
    mf = res_f["metricas"]
    me = res_f["metricas_escaladas"]
    torr = calcular_indice_torrencialidad(
        sd, mf, me, pct_urbano=pct_urbano, pct_bosque=pct_bosque, horton_d8=horton_d8
    )

    ord_final = int(horton_d8["orden_strahler_max"]) if int(horton_d8.get("orden_strahler_max") or 0) > 0 else mf.get("orden_strahler_max")
    rb_final = horton_d8.get("relacion_bifurcacion_rb") if horton_d8.get("relacion_bifurcacion_rb") is not None else mf.get("relacion_bifurcacion_rb")
    long_final = float(horton_d8["longitud_red_d8_km"]) if float(horton_d8.get("longitud_red_d8_km") or 0.0) > 0.0 else me.get("longitud_total_red")

    return {
        "Unidad_Analisis": str(nombre_unidad),
        "Area_km2": sd["area_km2"],
        "Z_min_m": sd["z_min_m"],
        "Z_max_m": sd["z_max_m"],
        "Relieve_m": sd["relieve_m"],
        "Pendiente_Media_pct": sd["pendiente_media_pct"],
        "Numero_Melton": torr["numero_melton"],
        "D2D_Fractal": mf.get("dimension_fractal_2d"),
        "R2_Fractal": mf.get("r2_ajuste"),
        "Lacunaridad": mf.get("lacunaridad_media"),
        "Orden_Strahler": ord_final,
        "Rb_Horton": rb_final,
        "N1_Orden1": torr["n_cauces_orden1"],
        "D1_Cauces_km2": torr["densidad_orden1_d1"],
        "Longitud_Red_km": long_final,
        "Dd_km_km2": torr["densidad_drenaje_dd"],
        "Sinuosidad": mf.get("sinuosidad_media"),
        "Angulo_Confluencia_deg": mf.get("angulo_mediano_deg"),
        "Azimut_deg": mf.get("azimut_dominante_deg"),
        "Eje_Cardinal": fe.azimut_a_eje_cardinal(mf.get("azimut_dominante_deg")),
        "Anisotropia_R": mf.get("anisotropia_direccional"),
        "Entropia_H": mf.get("entropia_orientacion"),
        "Bosque_Natural_pct": pct_bosque,
        "Urbano_Impermeable_pct": pct_urbano,
        "Coef_Torrencialidad_Ct": torr["coef_torrencialidad_ct"],
        "Indice_Torrencialidad_ITMF": torr["indice_torrencialidad_tmf"],
        "Categoria_Torrencialidad": torr["categoria_torrencialidad"],
        "Amenaza_Dominante": torr["tipo_amenaza_dominante"],
        "Area_Critica_Inundacion_TWI_pct": sd["pct_area_inundacion_twi"],
        "Area_Critica_Torrencial_SPI_pct": sd["pct_area_torrencial_spi"],
        "Lat_Centroide": rec_dem["centroide_latlon"][0],
        "Lon_Centroide": rec_dem["centroide_latlon"][1],
    }


def ejecutar_matriz_maestra_lote(
    gdf_unidades: gpd.GeoDataFrame,
    col_nombre: str,
    path_dem: str,
    path_cov: Optional[str] = None,
    percentil_drenaje: float = 94.5,
    max_dim: int = 256,
    progress_cb: Optional[Callable[[int, int, str], None]] = None,
    umbral_area_km2: Optional[float] = None,
) -> Tuple[pd.DataFrame, gpd.GeoDataFrame, List[str]]:
    """Ejecuta el lote de la Matriz Maestra para todas las unidades seleccionadas."""
    filas: List[Dict[str, Any]] = []
    geoms_ok: List[Any] = []
    errores: List[str] = []
    total = len(gdf_unidades)

    for idx_i, (_, row) in enumerate(gdf_unidades.iterrows(), 1):
        nom = str(row.get(col_nombre) or f"Unidad_{idx_i}").strip()
        if progress_cb is not None:
            progress_cb(idx_i, total, nom)
        try:
            g_one = gpd.GeoDataFrame([row], crs=gdf_unidades.crs)
            fila = evaluar_unidad_para_matriz_maestra(
                gdf_unidad=g_one,
                nombre_unidad=nom,
                path_dem=path_dem,
                path_cov=path_cov,
                percentil_drenaje=percentil_drenaje,
                max_dim=max_dim,
                umbral_area_km2=umbral_area_km2,
            )
            filas.append(fila)
            geoms_ok.append(row.geometry)
        except Exception as exc:
            errores.append(f"{nom}: {exc}")
        if idx_i % 5 == 0:
            gc.collect()

    df_m = pd.DataFrame(filas)
    if not df_m.empty:
        df_m = df_m.sort_values("Indice_Torrencialidad_ITMF", ascending=False).reset_index(drop=True)
        # Reordenar geometrías según el mismo orden de Unidad_Analisis
        geom_map = {f["Unidad_Analisis"]: g for f, g in zip(filas, geoms_ok)}
        gdf_out = gpd.GeoDataFrame(
            df_m.copy(),
            geometry=[geom_map[u] for u in df_m["Unidad_Analisis"]],
            crs=gdf_unidades.crs,
        )
        try:
            if gdf_out.crs is not None and gdf_out.crs.to_epsg() != 4326:
                gdf_out = gdf_out.to_crs("+proj=longlat +datum=WGS84 +no_defs")
        except Exception:
            pass
    else:
        gdf_out = gpd.GeoDataFrame()

    return df_m, gdf_out, errores


def exportar_matriz_maestra_excel_bytes(df_matriz: pd.DataFrame) -> bytes:
    """Exporta la Matriz Maestra a Excel (.xlsx) con estilos ejecutivos y diccionario de fórmulas."""
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Matriz_Maestra_Fractal"

    cols = list(df_matriz.columns)
    ws.append(cols)
    fill_hdr = PatternFill(start_color="0F766E", end_color="0F766E", fill_type="solid")
    font_hdr = Font(color="FFFFFF", bold=True, size=10)
    for col_i in range(1, len(cols) + 1):
        c = ws.cell(row=1, column=col_i)
        c.fill = fill_hdr
        c.font = font_hdr
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

    import datetime as _dt
    import decimal as _dec

    def _sanitizar_celda_excel(v: Any) -> Any:
        if v is None:
            return None
        try:
            if pd.isna(v):
                return None
        except Exception:
            pass
        if isinstance(v, pd.Timestamp):
            if v.tzinfo is not None:
                try:
                    v = v.tz_convert("America/Bogota").tz_localize(None)
                except Exception:
                    v = v.tz_localize(None)
            return v.to_pydatetime()
        if isinstance(v, (_dt.datetime, _dt.time)):
            if v.tzinfo is not None:
                return v.replace(tzinfo=None)
            return v
        if isinstance(v, _dec.Decimal):
            return float(v)
        if isinstance(v, np.integer):
            return int(v)
        if isinstance(v, np.floating):
            return None if (math.isnan(float(v)) or math.isinf(float(v))) else float(v)
        if isinstance(v, np.bool_):
            return bool(v)
        if isinstance(v, (dict, list, tuple, set)):
            return str(v)
        return v

    for _, row in df_matriz.iterrows():
        ws.append([_sanitizar_celda_excel(v) for v in row.tolist()])

    ws.freeze_panes = "B2"
    for col_i, col_name in enumerate(cols, 1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(col_i)].width = max(14, min(28, len(col_name) + 3))

    ws_dic = wb.create_sheet("Diccionario_Formulas")
    ws_dic.append(["Indicador", "Fórmula / Fundamento", "Interpretación operativa"])
    for col_i in range(1, 4):
        c = ws_dic.cell(row=1, column=col_i)
        c.fill = fill_hdr
        c.font = font_hdr
    dic_rows = [
        ("Coef_Torrencialidad_Ct", "Ct = D1 * Dd = (N1/A) * (L_tot/A)", "Gravelius / IDEAM: combina densidad de cabeceras Orden 1 con densidad total de drenaje."),
        ("Numero_Melton", "M = (Zmax - Zmin)_km / sqrt(Area_km2)", "Melton (1965): M >= 0.30 señala propensión a avenidas torrenciales / flujos de detritos."),
        ("Indice_Torrencialidad_ITMF", "0.25*Ct + 0.25*Relieve_Melton + 0.15*Fractal + 0.15*Estructural + 0.20*Impermeabilización", "Escala 0-100: Baja (<30), Moderada (30-55), Alta (55-75), Muy Alta/Crítica (>=75)."),
        ("Area_Critica_Inundacion_TWI_pct", "TWI = ln(a / (tan(beta) + 0.005)) >= P90 y pendiente baja", "Beven & Kirkby (1979): zonas llanas de convergencia y acumulación de agua (anegamiento)."),
        ("Area_Critica_Torrencial_SPI_pct", "SPI = ln(a * tan(beta) + 1) >= P93 y pendiente alta", "Moore et al. (1991): corredores de alta potencia erosiva y crecientes súbitas."),
        ("D2D_Fractal", "Box-Counting log-log sobre red D8 (R² >= 0.96)", "Complejidad espacial de la red de drenaje proyectada en 2D (1.0 a 2.0)."),
    ]
    for r_d in dic_rows:
        ws_dic.append(list(r_d))
    ws_dic.column_dimensions["A"].width = 30
    ws_dic.column_dimensions["B"].width = 56
    ws_dic.column_dimensions["C"].width = 64

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def construir_reporte_html_matriz_maestra(df_matriz: pd.DataFrame, titulo: str = "Matriz Maestra Morfométrica y de Torrencialidad") -> str:
    """Genera un resumen ejecutivo autocontenido HTML -> PDF de la Matriz Maestra."""
    fecha = datetime.now().strftime("%Y-%m-%d %H:%M")
    cols_show = [
        "Unidad_Analisis", "Area_km2", "Pendiente_Media_pct", "Numero_Melton",
        "D2D_Fractal", "Orden_Strahler", "Rb_Horton", "Dd_km_km2",
        "Coef_Torrencialidad_Ct", "Indice_Torrencialidad_ITMF",
        "Categoria_Torrencialidad", "Area_Critica_Inundacion_TWI_pct", "Area_Critica_Torrencial_SPI_pct",
    ]
    cols_ok = [c for c in cols_show if c in df_matriz.columns]
    ths = "".join(f"<th>{_esc(c.replace('_', ' '))}</th>" for c in cols_ok)
    trs = ""
    for _, r in df_matriz.iterrows():
        tds = ""
        for c in cols_ok:
            v = r[c]
            txt = f"{v:.2f}" if isinstance(v, float) and not pd.isna(v) else ("" if pd.isna(v) else str(v))
            st_c = ""
            if c == "Categoria_Torrencialidad":
                col_b = "#dc2626" if "Muy Alta" in txt else ("#ea580c" if txt == "Alta" else ("#d97706" if txt == "Moderada" else "#15803d"))
                st_c = f" style='font-weight:700;color:{col_b};'"
            tds += f"<td{st_c}>{_esc(txt)}</td>"
        trs += f"<tr>{tds}</tr>"

    return f"""<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="utf-8" />
<title>{_esc(titulo)} — SIHCLI-POTER</title>
<style>
  @page {{ size: A4 landscape; margin: 12mm; }}
  body {{ font-family: 'Segoe UI', Arial, sans-serif; color: #0f172a; margin: 0; padding: 18px; background: #f8fafc; }}
  .sheet {{ background: #fff; padding: 20px 24px; border-radius: 10px; box-shadow: 0 2px 10px rgba(15,23,42,0.08); }}
  h1 {{ margin: 0; font-size: 1.32rem; color: #0f172a; }}
  .sub {{ font-size: 0.84rem; color: #475569; margin: 4px 0 14px 0; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 0.76rem; }}
  th, td {{ border: 1px solid #cbd5e1; padding: 5px 6px; text-align: left; }}
  th {{ background: #0f766e; color: #fff; font-weight: 700; }}
  tr:nth-child(even) {{ background: #f8fafc; }}
  .btn {{ background: #0f766e; color: #fff; border: none; padding: 7px 14px; border-radius: 6px; cursor: pointer; font-weight: 600; margin-bottom: 10px; }}
  @media print {{ body {{ background: #fff; padding: 0; }} .sheet {{ box-shadow: none; padding: 0; }} .btn {{ display: none; }} }}
</style>
</head>
<body>
<div class="sheet">
  <button class="btn" onclick="window.print()">🖨️ Imprimir / Guardar PDF</button>
  <h1>{_esc(titulo)}</h1>
  <div class="sub">SIHCLI-POTER · Laboratorio de Morfometría Fractal e Hidromorfología · {len(df_matriz)} unidades evaluadas · {_esc(fecha)}</div>
  <table><thead><tr>{ths}</tr></thead><tbody>{trs}</tbody></table>
</div>
</body>
</html>"""


# ==============================================================================
# 8. AUTODIAGNÓSTICO CLI (TWI + SPI + TORRENCIALIDAD + 4 MAPAS + EXCEL)
# ==============================================================================
if __name__ == "__main__":
    print("Ejecutando autodiagnóstico de fractal_hydro_risk.py (Fase 6A)...")
    h, w = 180, 240
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float64)
    valid = (((xx - w * 0.52) / (w * 0.44)) ** 2 + ((yy - h * 0.50) / (h * 0.44)) ** 2) <= 1.0
    # Valle andino empinado al Este (alta torrencialidad) con abanico plano al Oeste (inundación TWI)
    x_norm = xx / float(w)
    dem_syn = (
        1500.0
        + 920.0 * (x_norm ** 1.7)
        + 45.0 * np.abs((yy - h * 0.5) / (h * 0.5)) * (0.25 + x_norm)
        + 26.0 * np.abs(np.sin((yy - h * 0.5) / 14.0 + 0.30 * xx / 18.0))
    )
    bbox_t = (-75.578, 6.187, -75.524, 6.224)

    hidro = analizar_hidromorfologia_dem(dem_syn, valid, bbox_t, pixel_size_m=25.0, percentil_drenaje=94.0)
    sd = hidro["stats_dem"]
    print(f"  [DEM+TWI+SPI] Area={sd['area_km2']} km² | Relieve={sd['relieve_m']} m | Pend={sd['pendiente_media_pct']}% | Inund_TWI={sd['pct_area_inundacion_twi']}% ({sd['n_zonas_inundacion']} zonas) | Torr_SPI={sd['pct_area_torrencial_spi']}% ({sd['n_zonas_torrencialidad']} corr) | Flechas={sd['n_flechas_drenaje']}")
    assert sd["n_flechas_drenaje"] >= 10 and sd["pct_area_inundacion_twi"] > 0 and sd["pct_area_torrencial_spi"] > 0

    # Simular 12 calles sintéticas orientadas aguas abajo para probar renderizado 2x2
    calles_syn = {"disponible": True, "origen": "Sintético", "segmentos": [], "geojson_calles": {"type": "FeatureCollection", "metadata": {"crs": "EPSG:4326"}, "features": []}, "stats_calles": {"n_tramos": 12, "longitud_vial_km": 6.4, "pendiente_vial_media_pct": 11.2, "n_tramos_torrenciales": 3, "n_tramos_anegamiento": 2}}
    for k in range(12):
        lat_k = 6.192 + k * 0.0025
        calles_syn["segmentos"].append({
            "coords_ll": [(-75.532, lat_k), (-75.552, lat_k - 0.001), (-75.568, lat_k)],
            "nombre": f"Calle {k+1}", "tipo": "residential", "longitud_m": 450.0,
            "z_ini_m": 1950.0, "z_fin_m": 1620.0, "pendiente_pct": 5.0 + k * 1.4,
            "clase_riesgo": "Alta", "mid_lonlat": (-75.552, lat_k - 0.001),
            "bearing_deg": 265.0, "color_hex": _hex_por_pendiente_calle(5.0 + k * 1.4),
        })

    mapas = renderizar_cuatro_mapas_hidromorfologia(hidro, calles_syn, bbox_t, target_max_dim=512)
    for k_m, b_png in mapas.items():
        assert len(b_png) > 2000
    print(f"  [Panel 2x2] 4 mapas PNG generados OK: { {k: len(v) for k, v in mapas.items()} }")

    # Probar motor fractal + Índice de Torrencialidad
    png_d8, _ = fai.renderizar_capa_hidrografia_png(dem_syn, valid, pixel_size_m=25.0, percentil_umbral=94.0)
    img_d8 = Image.open(io.BytesIO(png_d8))
    cal = ft.construir_calibracion_escala(img_d8.size, unidad="km", modo_calibracion="georreferencia_bbox", bbox_wgs84=bbox_t)
    rf = fe.ejecutar_analisis_fractal_completo(img_d8, modo_segmentacion="contraluz", min_tamano_objeto=16, tipologia="hidrologia", subtipo="cuenca_dendritica", calibracion_escala=cal)
    torr = calcular_indice_torrencialidad(sd, rf["metricas"], rf["metricas_escaladas"], pct_urbano=38.0, pct_bosque=42.0)
    print(f"  [Torrencialidad] I_TMF={torr['indice_torrencialidad_tmf']}/100 ({torr['categoria_torrencialidad']}) | Ct={torr['coef_torrencialidad_ct']} | Melton={torr['numero_melton']} | Amenaza={torr['tipo_amenaza_dominante']}")
    assert 0 <= torr["indice_torrencialidad_tmf"] <= 100

    # Probar exportación Excel y HTML de Matriz Maestra
    df_syn = pd.DataFrame([{
        "Unidad_Analisis": "Q. LA PRESIDENTA (Test)", "Area_km2": sd["area_km2"],
        "Pendiente_Media_pct": sd["pendiente_media_pct"], "Numero_Melton": torr["numero_melton"],
        "D2D_Fractal": rf["metricas"]["dimension_fractal_2d"], "Orden_Strahler": rf["metricas"]["orden_strahler_max"],
        "Rb_Horton": rf["metricas"]["relacion_bifurcacion_rb"], "Dd_km_km2": torr["densidad_drenaje_dd"],
        "Coef_Torrencialidad_Ct": torr["coef_torrencialidad_ct"], "Indice_Torrencialidad_ITMF": torr["indice_torrencialidad_tmf"],
        "Categoria_Torrencialidad": torr["categoria_torrencialidad"],
        "Area_Critica_Inundacion_TWI_pct": sd["pct_area_inundacion_twi"],
        "Area_Critica_Torrencial_SPI_pct": sd["pct_area_torrencial_spi"],
    }])
    xlsx_b = exportar_matriz_maestra_excel_bytes(df_syn)
    html_m = construir_reporte_html_matriz_maestra(df_syn)
    assert len(xlsx_b) > 3000 and "Matriz Maestra" in html_m
    print(f"  [Matriz Maestra Export] Excel={len(xlsx_b):,} bytes | HTML={len(html_m):,} chars OK")
    print("Autodiagnóstico Fase 6A completado con éxito.")
