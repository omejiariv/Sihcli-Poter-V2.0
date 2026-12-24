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
import heapq
import io
import math
import os
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
from PIL import Image, ImageDraw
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
# 1B. REMUESTREO BILINEAL AUTOMÁTICO PARA MICROCUENCAS PEQUEÑAS (12–63 PX NATIVOS)
# ==============================================================================
def remuestrear_dem_microcuenca(
    dem_arr: np.ndarray,
    valid_mask: np.ndarray,
    pixel_size_m: float = 30.0,
    min_valid_nativos: int = 12,
    umbral_activacion_px: int = 64,
    objetivo_valid_px: int = 320,
    min_lado_objetivo: int = 24,
    max_factor: int = 6,
) -> Dict[str, Any]:
    """
    Rescata microcuencas pequeñas dentro del DEM (p. ej. 12 a 63 píxeles nativos)
    aplicando interpolación bilineal enmascarada normalizada antes del cálculo D8.

    Garantías físicas:
      - Cero contaminación por NoData exterior (interpolación normalizada zoom(z*m)/zoom(m)).
      - Preserva cotas exactas (z_min, z_max, relieve) y pendiente local (dz/dx), ya que
        `pixel_size_m` se divide por el mismo factor de escala.
      - Si `n_valid >= umbral_activacion_px` (64), devuelve el array intacto (factor = 1).
    """
    h, w = dem_arr.shape
    mask = np.asarray(valid_mask, dtype=bool) & np.isfinite(dem_arr)
    n_valid = int(np.count_nonzero(mask))
    px_m = max(0.1, float(pixel_size_m))

    if n_valid >= umbral_activacion_px or n_valid < min_valid_nativos:
        return {
            "dem_arr": dem_arr,
            "valid_mask": mask,
            "pixel_size_m": px_m,
            "remuestreado": False,
            "factor_remuestreo": 1,
            "n_valid_nativos": n_valid,
            "n_valid_final": n_valid,
            "area_nativa_km2": round((n_valid * (px_m ** 2)) / 1e6, 4),
        }

    # Calcular factor entero mínimo que garantice >= objetivo_valid_px y lado >= min_lado_objetivo
    f_area = math.sqrt(float(objetivo_valid_px) / float(max(1, n_valid)))
    f_lado = float(min_lado_objetivo) / float(max(1, min(h, w)))
    factor = int(min(max_factor, max(2, math.ceil(max(f_area, f_lado)))))

    z_f = np.where(mask, dem_arr.astype(np.float64), 0.0)
    m_f = mask.astype(np.float64)

    # Interpolación bilineal normalizada (order=1) sin mezcla con el exterior NoData
    num = ndimage.zoom(z_f, zoom=factor, order=1, mode="nearest")
    den = ndimage.zoom(m_f, zoom=factor, order=1, mode="nearest")
    mask_up = den >= 0.5
    if int(np.count_nonzero(mask_up)) < 64:
        # Fallback suave si la microcuenca es muy alargada/estrecha
        mask_up = den >= 0.35

    z_vals_nat = dem_arr[mask].astype(np.float64)
    z_min_nat = float(np.nanmin(z_vals_nat))
    z_max_nat = float(np.nanmax(z_vals_nat))
    z_med_nat = float(np.nanmedian(z_vals_nat))

    dem_up = np.where(mask_up & (den > 1e-6), num / np.maximum(den, 1e-6), np.nan)
    # Acotar estrictamente al rango físico nativo [z_min_nat, z_max_nat]
    dem_up = np.where(mask_up, np.clip(dem_up, z_min_nat, z_max_nat), z_med_nat)

    px_up = px_m / float(factor)
    n_valid_up = int(np.count_nonzero(mask_up))

    return {
        "dem_arr": dem_up.astype(np.float64),
        "valid_mask": mask_up.astype(bool),
        "pixel_size_m": px_up,
        "remuestreado": True,
        "factor_remuestreo": factor,
        "n_valid_nativos": n_valid,
        "n_valid_final": n_valid_up,
        "area_nativa_km2": round((n_valid * (px_m ** 2)) / 1e6, 4),
    }


# ==============================================================================
# 2. EXTRACCIÓN HIDROLÓGICA D8 (PRIORITY-FLOOD) Y RELIEVE DESDE ARRAYS DEM
# ==============================================================================
def _suavizar_dem_con_mascara(
    dem_arr: np.ndarray,
    valid_mask: np.ndarray,
    sigma: float = 0.6,
) -> np.ndarray:
    """
    Convolución Gaussiana normalizada estrictamente dentro de `valid_mask`.
    Evita contaminar la salida (desembocadura) con valores altos del exterior/mediana
    que crearían diques artificiales.
    """
    mask = valid_mask & np.isfinite(dem_arr)
    if not np.any(mask) or sigma <= 0:
        return dem_arr.astype(np.float64)
    w_arr = mask.astype(np.float64)
    z_arr = np.where(mask, dem_arr.astype(np.float64), 0.0)
    num = ndimage.gaussian_filter(z_arr, sigma=sigma)
    den = ndimage.gaussian_filter(w_arr, sigma=sigma)
    return np.where(mask & (den > 1e-9), num / np.maximum(den, 1e-9), dem_arr.astype(np.float64))


def _rellenar_depresiones_dem(dem_clean: np.ndarray, valid_mask: np.ndarray) -> np.ndarray:
    """
    Algoritmo Priority-Flood exacto con gradiente epsilon (Barnes, Lehman & Mulla 2014),
    optimizado con índices planos 1D para soportar grillas departamentales de 768–1280 px
    en pocos segundos con consumo mínimo de RAM.
    """
    h, w = dem_clean.shape
    mask = valid_mask & np.isfinite(dem_clean)
    n = h * w
    if not np.any(mask):
        return np.full((h, w), np.nan, dtype=np.float64)

    borde = mask & (~morphology.binary_erosion(mask))
    borde[0, :] |= mask[0, :]
    borde[-1, :] |= mask[-1, :]
    borde[:, 0] |= mask[:, 0]
    borde[:, -1] |= mask[:, -1]

    mask_f = mask.ravel().tolist()
    dem_f = dem_clean.astype(np.float64).ravel().tolist()
    filled_l = [0.0] * n
    closed = [False] * n
    heap: List[Tuple[float, int]] = []

    borde_idx = np.flatnonzero(borde.ravel()).tolist()
    heappush = heapq.heappush
    heappop = heapq.heappop

    for idx in borde_idx:
        z = dem_f[idx]
        filled_l[idx] = z
        closed[idx] = True
        heappush(heap, (z, idx))

    eps = 1e-4
    w_m1 = w - 1
    h_m1 = h - 1
    offsets = (-w, w, -1, 1, -w - 1, -w + 1, w - 1, w + 1)

    while heap:
        z_cur, idx = heappop(heap)
        y = idx // w
        x = idx - y * w
        if 0 < y < h_m1 and 0 < x < w_m1:
            for off in offsets:
                nidx = idx + off
                if not closed[nidx] and mask_f[nidx]:
                    closed[nidx] = True
                    z_nb = dem_f[nidx]
                    z_new = z_nb if z_nb > z_cur + eps else (z_cur + eps)
                    filled_l[nidx] = z_new
                    heappush(heap, (z_new, nidx))
        else:
            for dy in (-1, 0, 1):
                ny = y + dy
                if 0 <= ny < h:
                    row_off = ny * w
                    for dx in (-1, 0, 1):
                        if dy == 0 and dx == 0:
                            continue
                        nx = x + dx
                        if 0 <= nx < w:
                            nidx = row_off + nx
                            if not closed[nidx] and mask_f[nidx]:
                                closed[nidx] = True
                                z_nb = dem_f[nidx]
                                z_new = z_nb if z_nb > z_cur + eps else (z_cur + eps)
                                filled_l[nidx] = z_new
                                heappush(heap, (z_new, nidx))

    arr_out = np.array(filled_l, dtype=np.float64)
    arr_out[~mask.ravel()] = np.nan
    return arr_out.reshape(h, w)


def calcular_horton_strahler_d8_exacto(
    stream_mask: np.ndarray,
    recv_idx: np.ndarray,
    dem_fill: np.ndarray,
    pixel_size_m: float,
) -> Dict[str, Any]:
    """
    Calcula la jerarquía exacta de Horton-Strahler (1945/1957) directamente sobre el grafo
    dirigido D8 (`stream_mask` + `recv_idx`), sin colapso por rasterización PNG:
      - Orden Strahler exacto por celda (`order_grid`), Orden máximo W.
      - Conteo exacto de corrientes (streams) N_w para w = 1..W.
      - Relación de Bifurcación Rb de Horton (media geométrica de N_w / N_{w+1}).
      - Longitud total real de la red D8 en km (1.0 en ortogonales, sqrt(2) en diagonales).
    """
    h, w = stream_mask.shape
    st_flat = stream_mask.ravel()
    recv_flat = recv_idx.ravel()
    st_nodes = np.flatnonzero(st_flat)
    if len(st_nodes) < 3:
        return {
            "orden_strahler_max": 0,
            "conteo_ordenes_strahler": {},
            "n_cauces_orden1": 0,
            "relacion_bifurcacion_rb": None,
            "longitud_red_d8_km": 0.0,
            "order_grid": np.zeros((h, w), dtype=np.uint8),
        }

    z_flat = dem_fill.ravel()
    orden_nodes = st_nodes[np.argsort(z_flat[st_nodes])[::-1]].tolist()
    recv_l = recv_flat.tolist()
    st_l = st_flat.tolist()
    n_tot = h * w
    max_in_l = [0] * n_tot
    cnt_max_l = [0] * n_tot
    ord_l = [0] * n_tot

    diag_dist = math.sqrt(2.0)
    total_len_px = 0.0

    for u in orden_nodes:
        m_o = max_in_l[u]
        if m_o == 0:
            o_u = 1
        elif cnt_max_l[u] >= 2:
            o_u = m_o + 1
        else:
            o_u = m_o
        ord_l[u] = o_u

        r = recv_l[u]
        if r >= 0:
            diff = abs(r - u)
            total_len_px += 1.0 if (diff == 1 or diff == w) else diag_dist
            if st_l[r]:
                mr = max_in_l[r]
                if o_u > mr:
                    max_in_l[r] = o_u
                    cnt_max_l[r] = 1
                elif o_u == mr:
                    cnt_max_l[r] += 1

    conteo: Dict[int, int] = {}
    orden_max = 0
    for u in orden_nodes:
        o_u = ord_l[u]
        if o_u > orden_max:
            orden_max = o_u
        r = recv_l[u]
        if r < 0 or (not st_l[r]) or (ord_l[r] != o_u):
            conteo[o_u] = conteo.get(o_u, 0) + 1

    ratios = [
        conteo[k] / float(conteo[k + 1])
        for k in range(1, orden_max)
        if conteo.get(k, 0) > 0 and conteo.get(k + 1, 0) > 0
    ]
    rb = round(float(np.exp(np.mean(np.log(ratios)))), 3) if ratios else None
    ord_grid = np.array(ord_l, dtype=np.uint8).reshape(h, w)

    return {
        "orden_strahler_max": int(orden_max),
        "conteo_ordenes_strahler": {int(k): int(v) for k, v in sorted(conteo.items())},
        "n_cauces_orden1": int(conteo.get(1, 0)),
        "relacion_bifurcacion_rb": rb,
        "longitud_red_d8_km": round(total_len_px * float(pixel_size_m) / 1000.0, 3),
        "order_grid": ord_grid,
    }


def calcular_red_drenaje_d8_desde_dem(
    dem_arr: np.ndarray,
    valid_mask: np.ndarray,
    pixel_size_m: float = 30.0,
    percentil_umbral: float = 95.0,
    umbral_area_km2: Optional[float] = None,
    dem_fill_precalc: Optional[np.ndarray] = None,
) -> Dict[str, Any]:
    """
    Calcula dirección de flujo D8 (8-conectada), acumulación aguas arriba y jerarquía
    topológica exacta de Horton-Strahler sobre un DEM recortado (hasta 1280×1280 px).
    Soporta umbral relativo (`percentil_umbral` ∈ [75, 99]) o físico directo (`umbral_area_km2`).
    """
    h, w = dem_arr.shape
    mask = valid_mask & np.isfinite(dem_arr)
    n_valid = int(np.count_nonzero(mask))
    if n_valid < 64:
        if n_valid >= 12:
            rm = remuestrear_dem_microcuenca(dem_arr, mask, pixel_size_m=pixel_size_m)
            dem_arr = rm["dem_arr"]
            mask = rm["valid_mask"]
            pixel_size_m = rm["pixel_size_m"]
            h, w = dem_arr.shape
            n_valid = int(np.count_nonzero(mask))
            dem_fill_precalc = None
        if n_valid < 64:
            return {
                "acc": np.zeros((h, w), dtype=np.float32),
                "recv_idx": np.full((h, w), -1, dtype=np.int32),
                "stream_mask": np.zeros((h, w), dtype=bool),
                "umbral_celdas": 0.0,
                "area_drenaje_umbral_ha": 0.0,
                "dem_fill": np.full((h, w), np.nan, dtype=np.float64),
                "horton_d8": {
                    "orden_strahler_max": 0,
                    "conteo_ordenes_strahler": {},
                    "n_cauces_orden1": 0,
                    "relacion_bifurcacion_rb": None,
                    "longitud_red_d8_km": 0.0,
                    "order_grid": np.zeros((h, w), dtype=np.uint8),
                },
            }

    if dem_fill_precalc is not None and dem_fill_precalc.shape == (h, w):
        dem_fill = dem_fill_precalc
    else:
        dem_smooth = _suavizar_dem_con_mascara(dem_arr, mask, sigma=0.6)
        dem_fill = _rellenar_depresiones_dem(dem_smooth, mask)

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
    flat_recv = recv_idx.ravel().tolist()
    valid_indices = np.flatnonzero(mask.ravel())
    orden = valid_indices[np.argsort(flat_z[valid_indices])[::-1]].tolist()

    acc_l = [0.0] * (h * w)
    for u in valid_indices.tolist():
        acc_l[u] = 1.0
    for u in orden:
        r = flat_recv[u]
        if r >= 0:
            acc_l[r] += acc_l[u]

    acc_2d = np.array(acc_l, dtype=np.float64).reshape(h, w)
    vals_acc = acc_2d[mask]

    if umbral_area_km2 is not None and float(umbral_area_km2) > 0.0:
        px_area_km2 = max(1e-8, (float(pixel_size_m) ** 2) / 1e6)
        thr = max(4.0, float(umbral_area_km2) / px_area_km2)
    else:
        pct = float(np.clip(percentil_umbral, 75.0, 99.0))
        thr = max(4.0, float(np.percentile(vals_acc, pct)))

    stream_mask = mask & (acc_2d >= thr)
    # CRÍTICO: connectivity=2 (8-conectividad) para preservar cauces diagonales D8
    min_obj = 3 if max(h, w) >= 700 else 5
    stream_mask = morphology.remove_small_objects(stream_mask, min_size=min_obj, connectivity=2)

    horton_d8 = calcular_horton_strahler_d8_exacto(stream_mask, recv_idx, dem_fill, pixel_size_m)

    return {
        "acc": acc_2d.astype(np.float32),
        "recv_idx": recv_idx,
        "stream_mask": stream_mask,
        "umbral_celdas": round(thr, 1),
        "area_drenaje_umbral_ha": round(thr * (pixel_size_m ** 2) / 10000.0, 2),
        "dem_fill": dem_fill,
        "horton_d8": horton_d8,
    }


def renderizar_capa_hidrografia_png(
    dem_arr: np.ndarray,
    valid_mask: np.ndarray,
    pixel_size_m: float = 30.0,
    percentil_umbral: float = 95.0,
    target_max_dim: int = 512,
    umbral_area_km2: Optional[float] = None,
    res_d8_precalc: Optional[Dict[str, Any]] = None,
) -> Tuple[bytes, Dict[str, Any]]:
    """
    Renderiza la red de drenaje D8 conectando vectorialmente cada celda de cauce con su
    celda receptora aguas abajo (`u -> recv[u]`), conservando alta resolución (hasta 1280 px)
    y diferenciando grosores por Orden de Horton-Strahler exacto.
    """
    if res_d8_precalc is not None:
        res_d8 = res_d8_precalc
        h, w = res_d8["stream_mask"].shape
        valid_mask = valid_mask if valid_mask.shape == (h, w) else np.isfinite(res_d8["dem_fill"])
    else:
        mask_in = np.asarray(valid_mask, dtype=bool) & np.isfinite(dem_arr)
        n_val_in = int(np.count_nonzero(mask_in))
        if 12 <= n_val_in < 64:
            rm = remuestrear_dem_microcuenca(dem_arr, mask_in, pixel_size_m=pixel_size_m)
            dem_arr = rm["dem_arr"]
            valid_mask = rm["valid_mask"]
            pixel_size_m = rm["pixel_size_m"]

        res_d8 = calcular_red_drenaje_d8_desde_dem(
            dem_arr, valid_mask, pixel_size_m=pixel_size_m,
            percentil_umbral=percentil_umbral, umbral_area_km2=umbral_area_km2,
        )
        h, w = dem_arr.shape

    acc = res_d8["acc"]
    recv_idx = res_d8["recv_idx"]
    st_mask = res_d8["stream_mask"]
    horton_d8 = res_d8.get("horton_d8") or {}
    ord_grid = horton_d8.get("order_grid")

    eff_target = max(int(target_max_dim), min(1280, max(h, w)))
    scale = max(1.0, float(eff_target) / float(max(h, w, 1)))
    out_w = max(w, int(round(w * scale)))
    out_h = max(h, int(round(h * scale)))

    bg_rgb = np.full((h, w, 3), 248, dtype=np.uint8)
    bg_rgb[valid_mask] = [238, 244, 248]
    img = Image.fromarray(bg_rgb).resize((out_w, out_h), Image.NEAREST)
    draw = ImageDraw.Draw(img)

    n_links = 0
    if np.any(st_mask):
        ys, xs = np.nonzero(st_mask)
        orden_dibujo = np.argsort(acc[ys, xs])
        has_ord = ord_grid is not None and ord_grid.shape == (h, w)
        if not has_ord:
            log_acc = np.log1p(np.where(st_mask, acc, 0.0))
            v_pos = log_acc[st_mask]
            q50, q82, q95 = np.percentile(v_pos, [50, 82, 95])

        for k in orden_dibujo:
            y = int(ys[k])
            x = int(xs[k])
            r = int(recv_idx[y, x])
            if r < 0:
                continue
            ry, rx = divmod(r, w)
            if has_ord:
                o_c = int(ord_grid[y, x])
                if o_c >= 6:
                    lw, col = max(4, int(round(3.0 * scale))), (4, 24, 58)
                elif o_c == 5:
                    lw, col = max(3, int(round(2.4 * scale))), (6, 38, 78)
                elif o_c == 4:
                    lw, col = max(2, int(round(1.9 * scale))), (8, 56, 100)
                elif o_c == 3:
                    lw, col = max(2, int(round(1.45 * scale))), (12, 78, 126)
                elif o_c == 2:
                    lw, col = max(1, int(round(1.1 * scale))), (18, 98, 146)
                else:
                    lw, col = max(1, int(round(0.85 * scale))), (26, 114, 160)
            else:
                la = float(log_acc[y, x])
                if la >= q95:
                    lw, col = max(3, int(round(2.4 * scale))), (6, 38, 72)
                elif la >= q82:
                    lw, col = max(2, int(round(1.7 * scale))), (10, 62, 102)
                elif la >= q50:
                    lw, col = max(2, int(round(1.25 * scale))), (16, 84, 128)
                else:
                    lw, col = max(1, int(round(0.95 * scale))), (24, 104, 148)

            draw.line(
                [((x + 0.5) * scale, (y + 0.5) * scale), ((rx + 0.5) * scale, (ry + 0.5) * scale)],
                fill=col,
                width=lw,
            )
            n_links += 1

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    meta = {
        "n_px_red": int(np.count_nonzero(st_mask)),
        "n_links_d8": n_links,
        "umbral_celdas": res_d8["umbral_celdas"],
        "area_drenaje_umbral_ha": res_d8.get("area_drenaje_umbral_ha"),
        "orden_strahler_d8": horton_d8.get("orden_strahler_max"),
        "conteo_ordenes_d8": horton_d8.get("conteo_ordenes_strahler"),
        "longitud_red_d8_km": horton_d8.get("longitud_red_d8_km"),
        "out_size": (out_w, out_h),
        "scale_render": round(scale, 2),
    }
    return buf.getvalue(), meta


def renderizar_capa_relieve_png(
    dem_arr: np.ndarray,
    valid_mask: np.ndarray,
    pixel_size_m: float = 30.0,
    estilo: str = "lineamientos_crestas",
    target_max_dim: int = 512,
) -> Tuple[bytes, Dict[str, Any]]:
    """
    Renderiza el relieve del territorio desde el DEM (escalando microcuencas a ~512 px):
      - 'lineamientos_crestas': extrae crestas topográficas y curvas de nivel equidistantes.
      - 'sombreado_hillshade': mapa de sombreado analítico clásico (azimut 315°, alt 45°).
    """
    h, w = dem_arr.shape
    mask = valid_mask & np.isfinite(dem_arr)
    if np.count_nonzero(mask) < 64:
        img_empty = Image.fromarray(np.full((h, w, 3), 246, dtype=np.uint8))
        buf = io.BytesIO()
        img_empty.save(buf, format="PNG")
        return buf.getvalue(), {"z_min_m": None, "z_max_m": None}

    z_min = float(np.nanmin(dem_arr[mask]))
    z_max = float(np.nanmax(dem_arr[mask]))
    dem_s = _suavizar_dem_con_mascara(dem_arr, mask, sigma=0.9)

    # Remuestreo bilineal suave para microcuencas pequeñas (< 380 px)
    scale = max(1.0, float(target_max_dim) / float(max(h, w, 1)))
    if scale > 1.15:
        out_w = max(w, int(round(w * scale)))
        out_h = max(h, int(round(h * scale)))
        dem_f32 = np.where(mask, dem_s, z_min).astype(np.float32)
        dem_hi = np.asarray(Image.fromarray(dem_f32).resize((out_w, out_h), Image.BILINEAR), dtype=np.float64)
        mask_hi = np.asarray(Image.fromarray((mask.astype(np.uint8) * 255)).resize((out_w, out_h), Image.NEAREST)) > 127
        px_eff = max(1.0, float(pixel_size_m) / scale)
    else:
        out_h, out_w = h, w
        dem_hi = dem_s
        mask_hi = mask
        px_eff = max(1.0, float(pixel_size_m))

    gy, gx = np.gradient(dem_hi, px_eff)
    slope_rad = np.arctan(np.hypot(gx, gy))
    img_rgb = np.full((out_h, out_w, 3), 248, dtype=np.uint8)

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
            img_rgb[:, :, ch] = np.where(mask_hi, hs_u8, 248)
    else:
        img_rgb[mask_hi] = [242, 239, 232]
        interior = morphology.binary_erosion(mask_hi, morphology.disk(2))
        lap = ndimage.laplace(dem_hi)
        abs_lap = np.abs(lap)
        thr_lap = float(np.percentile(abs_lap[interior], 89)) if np.any(interior) else 1.0
        crestas = interior & (abs_lap >= max(1e-4, thr_lap))
        crestas = morphology.remove_small_objects(crestas, min_size=12, connectivity=2)

        rango_z = max(10.0, z_max - z_min)
        paso_c = rango_z / 12.0
        niveles = np.floor((dem_hi - z_min) / paso_c)
        curvas = interior & (
            (niveles != np.roll(niveles, 1, axis=0)) | (niveles != np.roll(niveles, 1, axis=1))
        )
        curvas = morphology.binary_dilation(curvas, morphology.disk(1)) & interior

        img_rgb[curvas] = [110, 82, 52]
        img_rgb[crestas] = [48, 32, 18]

    buf = io.BytesIO()
    Image.fromarray(img_rgb).save(buf, format="PNG", optimize=True)
    return buf.getvalue(), {
        "z_min_m": round(z_min, 1),
        "z_max_m": round(z_max, 1),
        "pendiente_media_pct": round(float(np.nanmean(np.tan(slope_rad[mask_hi]) * 100.0)), 1),
        "out_size": (out_w, out_h),
    }


def renderizar_capa_cobertura_png(
    cov_arr: np.ndarray,
    valid_mask: np.ndarray,
    objetivo_mask: np.ndarray,
    color_objetivo: Tuple[int, int, int] = (22, 92, 52),
    color_fondo_poligono: Tuple[int, int, int] = (238, 242, 236),
    min_target_dim: int = 256,
) -> Tuple[bytes, Dict[str, Any]]:
    """Renderiza una capa binaria nítida de cobertura (bosque o huella urbana) sobre fondo claro."""
    h, w = cov_arr.shape
    img_rgb = np.full((h, w, 3), 248, dtype=np.uint8)
    img_rgb[valid_mask] = list(color_fondo_poligono)
    obj = valid_mask & objetivo_mask
    img_rgb[obj] = list(color_objetivo)

    img = Image.fromarray(img_rgb)
    out_w, out_h = w, h
    if max(h, w) < min_target_dim and max(h, w) > 0:
        sc = float(min_target_dim) / float(max(h, w))
        out_w = max(w, int(round(w * sc)))
        out_h = max(h, int(round(h * sc)))
        img = img.resize((out_w, out_h), Image.NEAREST)

    pct_obj = float(np.count_nonzero(obj) / max(1, int(np.count_nonzero(valid_mask))) * 100.0)
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue(), {
        "pct_objetivo_uea": round(pct_obj, 2),
        "n_px_objetivo": int(np.count_nonzero(obj)),
        "native_size": (w, h),
        "out_size": (out_w, out_h),
    }


# ==============================================================================
# 3. ORQUESTADOR DE RECORTE RASTER SOBRE POLÍGONO ALEPH (CON BBOX WGS84 EXACTO)
# ==============================================================================
# Definiciones PROJ4 explícitas (inmunes a versiones de proj.db y a headers ArcGIS LOCAL_CS)
_PROJ4_WGS84 = "+proj=longlat +datum=WGS84 +no_defs"
_PROJ4_CANDIDATOS_COLOMBIA: List[Tuple[str, str, Tuple[str, ...]]] = [
    (
        "MAGNA_SIRGAS_Origen_Nacional (EPSG:9377 / CTM12)",
        "+proj=tmerc +lat_0=4.0 +lon_0=-73.0 +k=0.9992 +x_0=5000000 +y_0=2000000 +ellps=GRS80 +towgs84=0,0,0,0,0,0,0 +units=m +no_defs",
        ("origen_nacional", "origen-nacional", "ctm12", "9377"),
    ),
    (
        "MAGNA_SIRGAS_Colombia_Bogota (EPSG:3116)",
        "+proj=tmerc +lat_0=4.596200416666666 +lon_0=-74.07750791666666 +k=1.0 +x_0=1000000 +y_0=1000000 +ellps=GRS80 +towgs84=0,0,0,0,0,0,0 +units=m +no_defs",
        ("bogota", "3116", "colombia_bogota"),
    ),
    (
        "MAGNA_SIRGAS_Colombia_West (EPSG:3115)",
        "+proj=tmerc +lat_0=4.596200416666666 +lon_0=-77.07750791666666 +k=1.0 +x_0=1000000 +y_0=1000000 +ellps=GRS80 +towgs84=0,0,0,0,0,0,0 +units=m +no_defs",
        ("west", "oeste", "3115"),
    ),
    (
        "WGS84_UTM_18N (EPSG:32618)",
        "+proj=utm +zone=18 +datum=WGS84 +units=m +no_defs",
        ("utm", "32618", "18n"),
    ),
    (
        "WGS84_Web_Mercator (EPSG:3857)",
        "+proj=merc +a=6378137 +b=6378137 +lat_ts=0 +lon_0=0 +x_0=0 +y_0=0 +k=1 +units=m +no_defs",
        ("3857", "pseudo-mercator", "web_mercator", "mercator"),
    ),
    (
        "WGS84_Geografico (EPSG:4326)",
        _PROJ4_WGS84,
        ("4326", "wgs 84", "wgs84"),
    ),
]


def _bounds_se_intersectan(b1: Tuple[float, float, float, float], b2: Tuple[float, float, float, float]) -> bool:
    """Verifica si dos bounding boxes (xmin, ymin, xmax, ymax) se solapan."""
    return not (b1[2] < b2[0] or b1[0] > b2[2] or b1[3] < b2[1] or b1[1] > b2[3])


def _extraer_crs_2d_seguro(crs_obj: Any) -> Any:
    """
    Normaliza un CRS (rasterio, pyproj o texto) a un pyproj.CRS 2D limpio.
    Resuelve explícitamente headers rotos tipo ArcGIS `LOCAL_CS["MAGNA_SIRGAS_Origen_Nacional", ...]`
    y elimina datums verticales en CRS compuestos (3D -> 2D).
    """
    import pyproj

    if crs_obj is None:
        return None

    def _strip_compound(c_in: Any) -> Any:
        if getattr(c_in, "is_compound", False) and getattr(c_in, "sub_crs_list", None):
            return c_in.sub_crs_list[0]
        if hasattr(c_in, "to_2d"):
            try:
                return c_in.to_2d()
            except Exception:
                pass
        return c_in

    # 0. Detectar CRS de ingeniería / LOCAL_CS rotos (típico de GeoTIFFs ArcGIS en Colombia)
    try:
        crs_txt = (crs_obj.to_wkt() if hasattr(crs_obj, "to_wkt") else str(crs_obj)).lower()
    except Exception:
        crs_txt = str(crs_obj).lower()

    es_local_roto = (
        "local_cs" in crs_txt
        or "engcrs" in crs_txt
        or "unknown engineering datum" in crs_txt
    )
    if es_local_roto:
        for _, p4, kws in _PROJ4_CANDIDATOS_COLOMBIA:
            if any(kw in crs_txt for kw in kws):
                return pyproj.CRS.from_proj4(p4)
        return None

    # 1. Si ya es un CRS compuesto, tomar su componente horizontal 2D primero
    if getattr(crs_obj, "is_compound", False) and getattr(crs_obj, "sub_crs_list", None):
        crs_obj = crs_obj.sub_crs_list[0]

    # 2. Código EPSG directo (el más estable entre proj.db de rasterio y pyproj)
    try:
        epsg = crs_obj.to_epsg()
        if epsg:
            return _strip_compound(pyproj.CRS.from_epsg(int(epsg)))
    except Exception:
        pass

    # 3. WKT + extracción horizontal 2D
    try:
        wkt = crs_obj.to_wkt() if hasattr(crs_obj, "to_wkt") else str(crs_obj)
        c = _strip_compound(pyproj.CRS.from_user_input(wkt))
        if c is not None and not getattr(c, "is_engineering", False):
            return c
    except Exception:
        pass

    # 4. String PROJ4
    try:
        p4 = crs_obj.to_proj4()
        if p4 and str(p4).strip():
            return _strip_compound(pyproj.CRS.from_proj4(str(p4)))
    except Exception:
        pass

    # 5. Coincidencia por nombre oficial colombiano si todo lo anterior falló
    for _, p4, kws in _PROJ4_CANDIDATOS_COLOMBIA:
        if any(kw in crs_txt for kw in kws):
            return pyproj.CRS.from_proj4(p4)

    return None


def _inferir_epsg_por_coordenadas(bounds: Tuple[float, float, float, float]) -> int:
    """Inferencia defensiva para Colombia cuando un GeoDataFrame/raster carece de CRS válido."""
    xmin, ymin, xmax, ymax = bounds
    if -85.0 <= xmin <= -65.0 and -6.0 <= ymin <= 16.0 and -85.0 <= xmax <= -65.0 and -6.0 <= ymax <= 16.0:
        return 4326
    if 3_500_000.0 <= xmin <= 6_000_000.0 and 800_000.0 <= ymin <= 3_500_000.0:
        return 9377
    if 300_000.0 <= xmin <= 2_000_000.0 and 0.0 <= ymin <= 2_100_000.0:
        return 3116
    return 4326


def _reproyectar_geometrias_a_raster(gdf_poligono: Any, src: Any) -> Tuple[List[Any], Any, Tuple[float, float, float, float]]:
    """
    Reproyecta las geometrías del polígono al CRS del raster con respaldo total para:
      - Headers ArcGIS `LOCAL_CS["MAGNA_SIRGAS_Origen_Nacional", ...]` (CTM12 / EPSG:9377).
      - CRS compuestos (3D/verticales en DEMs).
      - Diferencias de versión entre proj.db de rasterio y pyproj.

    Retorna: (lista_geometrias_en_crs_raster, pyproj_crs_efectivo, bounds_wgs84_poligono).
    """
    import pyproj
    from rasterio.warp import transform_geom
    from shapely.geometry import mapping, shape

    crs_wgs84 = pyproj.CRS.from_proj4(_PROJ4_WGS84)

    z = gdf_poligono.copy()
    z["geometry"] = z.geometry.buffer(0)

    # Normalizar CRS del polígono de entrada
    z_bounds_raw = tuple(float(v) for v in z.total_bounds)
    if z.crs is None:
        z = z.set_crs(epsg=_inferir_epsg_por_coordenadas(z_bounds_raw))
    else:
        c_z = _extraer_crs_2d_seguro(z.crs)
        if c_z is not None:
            z = z.set_crs(c_z, allow_override=True)
        else:
            z = z.set_crs(epsg=_inferir_epsg_por_coordenadas(z_bounds_raw), allow_override=True)

    # Bounds del polígono en WGS84 como respaldo exacto para BBox
    try:
        z_wgs = z.to_crs(crs_wgs84)
        bounds_wgs84_poly = tuple(float(v) for v in z_wgs.total_bounds)
    except Exception:
        bounds_wgs84_poly = z_bounds_raw

    crs_src = src.crs
    src_bounds = (float(src.bounds.left), float(src.bounds.bottom), float(src.bounds.right), float(src.bounds.top))
    try:
        crs_src_txt = (crs_src.to_wkt() if hasattr(crs_src, "to_wkt") else str(crs_src or "")).lower()
    except Exception:
        crs_src_txt = str(crs_src or "").lower()

    # Capa 0: si ambos comparten EPSG o ambos son geográficos y se solapan, usar directo
    if crs_src is not None:
        try:
            epsg_z = z.crs.to_epsg()
            epsg_s = crs_src.to_epsg()
            if (epsg_z and epsg_s and int(epsg_z) == int(epsg_s)) or (
                getattr(z.crs, "is_geographic", False)
                and getattr(crs_src, "is_geographic", False)
                and _bounds_se_intersectan(z_bounds_raw, src_bounds)
            ):
                return list(z.geometry), _extraer_crs_2d_seguro(crs_src) or crs_wgs84, bounds_wgs84_poly
        except Exception:
            pass

    # Capa 1: CRS 2D limpio (ya mapea `LOCAL_CS["MAGNA_SIRGAS_Origen_Nacional"]` -> CTM12 PROJ4)
    crs_2d = _extraer_crs_2d_seguro(crs_src)
    if crs_2d is not None:
        try:
            z_out = z.to_crs(crs_2d)
            if _bounds_se_intersectan(tuple(float(v) for v in z_out.total_bounds), src_bounds):
                return list(z_out.geometry), crs_2d, bounds_wgs84_poly
        except Exception:
            pass

    # Capa 2: probar la lista completa de proyecciones PROJ4 de Colombia verificando solapamiento real con src.bounds
    candidatos_ordenados = sorted(
        _PROJ4_CANDIDATOS_COLOMBIA,
        key=lambda item: (0 if any(kw in crs_src_txt for kw in item[2]) else 1),
    )
    for _, p4_cand, _ in candidatos_ordenados:
        try:
            c_cand = pyproj.CRS.from_proj4(p4_cand)
            z_cand = z.to_crs(c_cand)
            if _bounds_se_intersectan(tuple(float(v) for v in z_cand.total_bounds), src_bounds):
                return list(z_cand.geometry), c_cand, bounds_wgs84_poly
        except Exception:
            continue

    # Capa 3: reproyección directa con GDAL/rasterio (omite pyproj.Transformer)
    if crs_src is not None:
        try:
            src_crs_in = f"EPSG:{z.crs.to_epsg()}" if z.crs.to_epsg() else z.crs.to_proj4()
            geoms_tr = [
                shape(transform_geom(src_crs_in, crs_src, mapping(g)))
                for g in z.geometry
                if g is not None and not g.is_empty
            ]
            if geoms_tr:
                return geoms_tr, crs_2d or crs_src, bounds_wgs84_poly
        except Exception:
            pass

    # Último recurso si ya solapaban en coordenadas crudas
    if _bounds_se_intersectan(z_bounds_raw, src_bounds):
        return list(z.geometry), crs_2d or crs_wgs84, bounds_wgs84_poly

    raise RuntimeError(
        f"El polígono (WGS84={tuple(round(v, 4) for v in bounds_wgs84_poly)}) no solapa "
        f"el raster (bounds={tuple(round(v, 2) for v in src_bounds)}, CRS={crs_src})."
    )


def _leer_y_recortar_raster_a_poligono(
    path_raster: str,
    gdf_poligono: Any,
    max_dim: int = 512,
    es_cobertura: bool = False,
) -> Dict[str, Any]:
    """
    Abre un GeoTIFF y lee ÚNICAMENTE la ventana del polígono Aleph directamente a
    resolución controlada (`out_shape <= max_dim`), evitando cargar en RAM rasters
    departamentales completos (p. ej. Antioquia 62,754 km²) antes de submuestrear.

    Garantías:
      - Consumo de RAM acotado (< 5 MB incluso para departamentos, CARs o subregiones).
      - Para microcuencas pequeñas (ventana nativa <= max_dim), lee a resolución 100% nativa
        y aplica rescate bilineal automático si tiene 12–63 píxeles válidos.
      - Para polígonos grandes (ventana nativa > max_dim), delega la decimación a GDAL
        (`src.read(..., window=win, out_shape=(out_h, out_w))`) y rasteriza la máscara
        del polígono directamente sobre la grilla reducida.
    """
    import pyproj
    import rasterio
    from rasterio.enums import Resampling
    from rasterio.features import geometry_mask
    from rasterio.transform import Affine
    from rasterio.windows import Window, from_bounds, transform as win_transform

    with rasterio.open(path_raster) as src:
        geoms_src, crs_eff, bounds_wgs84_poly = _reproyectar_geometrias_a_raster(gdf_poligono, src)
        geoms_valid = [g for g in geoms_src if g is not None and not g.is_empty]
        if not geoms_valid:
            raise ValueError("El polígono proyectado al CRS del raster está vacío.")

        nodata_raw = src.nodata
        nodata_src = nodata_raw if nodata_raw is not None else (255 if es_cobertura else -9999.0)

        # 1. Calcular ventana de intersección exacta con el raster (sin leer píxeles aún)
        g_xmin = min(float(g.bounds[0]) for g in geoms_valid)
        g_ymin = min(float(g.bounds[1]) for g in geoms_valid)
        g_xmax = max(float(g.bounds[2]) for g in geoms_valid)
        g_ymax = max(float(g.bounds[3]) for g in geoms_valid)

        ix0 = max(float(src.bounds.left), g_xmin)
        iy0 = max(float(src.bounds.bottom), g_ymin)
        ix1 = min(float(src.bounds.right), g_xmax)
        iy1 = min(float(src.bounds.top), g_ymax)

        if ix1 <= ix0 or iy1 <= iy0:
            raise ValueError("El polígono no intersecta la extensión del raster.")

        win_raw = from_bounds(ix0, iy0, ix1, iy1, transform=src.transform)
        c0 = max(0, int(math.floor(win_raw.col_off)))
        r0 = max(0, int(math.floor(win_raw.row_off)))
        c1 = min(int(src.width), int(math.ceil(win_raw.col_off + win_raw.width)))
        r1 = min(int(src.height), int(math.ceil(win_raw.row_off + win_raw.height)))
        w_nat = max(1, c1 - c0)
        h_nat = max(1, r1 - r0)
        win = Window(col_off=c0, row_off=r0, width=w_nat, height=h_nat)
        win_tf = win_transform(win, src.transform)

        # 2. Definir grilla objetivo (out_h, out_w) <= max_dim ANTES de leer de disco
        max_lado_nat = max(h_nat, w_nat)
        if max_lado_nat > max_dim:
            escala_red = float(max_dim) / float(max_lado_nat)
            out_h = max(16, int(round(h_nat * escala_red)))
            out_w = max(16, int(round(w_nat * escala_red)))
            lectura_decimada = True
        else:
            out_h = h_nat
            out_w = w_nat
            lectura_decimada = False

        # Elegir remuestreo seguro para GDAL (nunca interpolar clases categóricas ni NoData sin declarar)
        if not lectura_decimada or es_cobertura or (nodata_raw is None):
            resamp_gdal = Resampling.nearest
        elif max_lado_nat > max_dim * 3:
            resamp_gdal = Resampling.average
        else:
            resamp_gdal = Resampling.bilinear

        arr_work = src.read(
            1,
            window=win,
            out_shape=(out_h, out_w),
            resampling=resamp_gdal,
            masked=False,
        )
        out_tf = win_tf * Affine.scale(float(w_nat) / float(out_w), float(h_nat) / float(out_h))

        # 3. Rasterizar máscara exacta del polígono directamente sobre la grilla (out_h, out_w)
        poly_mask = ~geometry_mask(
            geoms_valid,
            out_shape=(out_h, out_w),
            transform=out_tf,
            invert=False,
            all_touched=False,
        )
        if int(np.count_nonzero(poly_mask)) < 64:
            poly_mask_at = ~geometry_mask(
                geoms_valid,
                out_shape=(out_h, out_w),
                transform=out_tf,
                invert=False,
                all_touched=True,
            )
            if int(np.count_nonzero(poly_mask_at)) > int(np.count_nonzero(poly_mask)):
                poly_mask = poly_mask_at

        if np.isnan(nodata_src):
            valid_work = poly_mask & np.isfinite(arr_work)
        else:
            valid_work = poly_mask & np.isfinite(arr_work) & (arr_work != nodata_src)

        if not es_cobertura:
            # Descartar posibles sentinels no declarados en el header del DEM (p. ej. -32768 o -9999)
            valid_work = valid_work & (arr_work > -500.0) & (arr_work < 9000.0)
        else:
            try:
                from modules import land_cover as lc
                arr_work = lc.homologar_leyenda_satelite(arr_work, nodata_val=nodata_src)
            except Exception:
                pass
            arr_work = np.where(valid_work, arr_work, 0)

        # 4. Calcular bounds exactos de la ventana en WGS84 usando pyproj PROJ4 (inmune a LOCAL_CS)
        left = float(out_tf[2])
        top = float(out_tf[5])
        right = left + float(out_tf[0]) * out_w
        bottom = top + float(out_tf[4]) * out_h
        b_win = (min(left, right), min(bottom, top), max(left, right), max(bottom, top))

        es_geo = bool(getattr(crs_eff, "is_geographic", False))
        if es_geo:
            lon_min, lat_min, lon_max, lat_max = b_win
        else:
            try:
                crs_wgs84 = pyproj.CRS.from_proj4(_PROJ4_WGS84)
                tr = pyproj.Transformer.from_crs(crs_eff, crs_wgs84, always_xy=True)
                lon_min, lat_min, lon_max, lat_max = tr.transform_bounds(*b_win)
            except Exception:
                lon_min, lat_min, lon_max, lat_max = bounds_wgs84_poly

        # Tamaño de píxel efectivo en metros sobre la grilla (out_h, out_w)
        res_x = abs(float(out_tf[0]))
        res_y = abs(float(out_tf[4]))
        if es_geo or res_x < 0.1:
            lat_mid = 0.5 * (lat_min + lat_max)
            px_work_m = math.sqrt((res_x * 111320.0 * max(0.2, math.cos(math.radians(lat_mid)))) * (res_y * 110574.0))
        else:
            px_work_m = math.sqrt(res_x * res_y)

    # 5. Rescate automático por remuestreo bilineal para microcuencas DEM pequeñas (12–63 px nativos)
    remuestreado_info = {
        "remuestreado_bilineal": False,
        "factor_remuestreo": 1,
        "n_valid_nativos": int(np.count_nonzero(valid_work)),
        "lectura_decimada_baja_ram": bool(lectura_decimada),
    }
    if (not es_cobertura) and (12 <= int(np.count_nonzero(valid_work)) < 64):
        rm_micro = remuestrear_dem_microcuenca(arr_work, valid_work, pixel_size_m=px_work_m)
        arr_work = rm_micro["dem_arr"]
        valid_work = rm_micro["valid_mask"]
        px_work_m = rm_micro["pixel_size_m"]
        remuestreado_info.update({
            "remuestreado_bilineal": rm_micro["remuestreado"],
            "factor_remuestreo": rm_micro["factor_remuestreo"],
            "n_valid_nativos": rm_micro["n_valid_nativos"],
        })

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
        **remuestreado_info,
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


# ==============================================================================
# 3B. INGESTA DIRECTA REST/WMS ALTA RESOLUCIÓN — DISTRITO DE MEDELLÍN (2024 10cm / LiDAR)
# ==============================================================================
MEDELLIN_BBOX_WGS84 = (-75.78, 6.12, -75.43, 6.42)
WMS_MEDELLIN_ORTOFOTO_2024 = (
    "https://www.medellin.gov.co/servidormapas/services/ServiciosImagen/"
    "Ortofoto_Medellin_2024/ImageServer/WMSServer"
)
REST_MEDELLIN_ORTOFOTO_2024 = (
    "https://www.medellin.gov.co/servidormapas/rest/services/ServiciosImagen/"
    "Ortofoto_Medellin_2024/ImageServer/exportImage"
)
WMS_MEDELLIN_RELIEVE_LIDAR = (
    "https://www.medellin.gov.co/servidormapas/services/ServiciosImagen/"
    "Modelo_digital_de_iluminacion_Medellin/ImageServer/WMSServer"
)
REST_MEDELLIN_RELIEVE_LIDAR = (
    "https://www.medellin.gov.co/servidormapas/rest/services/ServiciosImagen/"
    "Modelo_digital_de_iluminacion_Medellin/ImageServer/exportImage"
)
_HEADERS_NAVEGADOR_MEDELLIN = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Referer": "https://www.medellin.gov.co/",
    "Accept": "image/png,image/jpeg,image/*,*/*;q=0.8",
}
_CACHE_WMS_LAYER_NAMES: Dict[str, List[str]] = {}


def poligono_en_cobertura_medellin(gdf_poligono: Any) -> bool:
    """Devuelve True si el polígono activo de Aleph intersecta la cobertura WMS de Medellín."""
    if gdf_poligono is None or getattr(gdf_poligono, "empty", True):
        return False
    try:
        import pyproj
        z = gdf_poligono.copy()
        b_raw = tuple(float(v) for v in z.total_bounds)
        if z.crs is None:
            z = z.set_crs(epsg=_inferir_epsg_por_coordenadas(b_raw))
        else:
            c2d = _extraer_crs_2d_seguro(z.crs)
            if c2d is not None:
                z = z.set_crs(c2d, allow_override=True)
        z_wgs = z.to_crs(pyproj.CRS.from_proj4(_PROJ4_WGS84))
        bw = tuple(float(v) for v in z_wgs.total_bounds)
        return _bounds_se_intersectan(bw, MEDELLIN_BBOX_WGS84)
    except Exception:
        return False


def descubrir_capas_wms_medellin(wms_url: str, timeout: int = 12) -> List[str]:
    """
    Consulta GetCapabilities del servicio WMS de ArcGIS ImageServer y extrae el/los `<Name>`
    reales de las capas (p.ej. `Ortofoto_Medellin_2024:None` o `Ortofoto_Medellin_2024`),
    evitando el error OGC `application/vnd.ogc.se_xml` al pedir `LAYERS=0`.
    """
    if wms_url in _CACHE_WMS_LAYER_NAMES:
        return _CACHE_WMS_LAYER_NAMES[wms_url]

    nombres: List[str] = []
    # Nombre inferido desde la URL del servicio (fallback inmediato)
    partes = [p for p in wms_url.split("/") if p]
    svc_name = ""
    for i, p in enumerate(partes):
        if p.lower() in ("imageserver", "mapserver") and i > 0:
            svc_name = partes[i - 1]
            break

    try:
        import xml.etree.ElementTree as ET
        import requests

        r = requests.get(
            wms_url,
            params={"SERVICE": "WMS", "REQUEST": "GetCapabilities"},
            headers=_HEADERS_NAVEGADOR_MEDELLIN,
            timeout=timeout,
        )
        if r.status_code == 200 and b"Capabilities" in r.content:
            root = ET.fromstring(r.content)
            for elem in root.iter():
                tag = elem.tag.split("}")[-1]
                if tag == "Layer":
                    for ch in elem:
                        if ch.tag.split("}")[-1] == "Name" and ch.text and ch.text.strip():
                            nm = ch.text.strip()
                            if nm not in nombres:
                                nombres.append(nm)
    except Exception:
        pass

    # Priorizar capas hoja (con ':' o sin ser '0') y completar con respaldos
    for cand in (svc_name, f"{svc_name}:None" if svc_name else "", "0"):
        if cand and cand not in nombres:
            nombres.append(cand)

    _CACHE_WMS_LAYER_NAMES[wms_url] = nombres
    return nombres


def _rasterizar_mascara_poligono_wgs84(
    gdf_wgs84: Any,
    bbox_wgs84: Tuple[float, float, float, float],
    out_w: int,
    out_h: int,
) -> np.ndarray:
    """Rasteriza el polígono WGS84 (soportando MultiPolygon y huecos) con PIL puro."""
    lon_min, lat_min, lon_max, lat_max = bbox_wgs84
    dlon = max(1e-9, lon_max - lon_min)
    dlat = max(1e-9, lat_max - lat_min)

    def _ring_a_px(coords: Any) -> List[Tuple[float, float]]:
        return [
            ((float(x) - lon_min) / dlon * (out_w - 1), (lat_max - float(y)) / dlat * (out_h - 1))
            for x, y in coords
        ]

    mask_img = Image.new("L", (out_w, out_h), 0)
    draw = ImageDraw.Draw(mask_img)

    for geom in gdf_wgs84.geometry:
        if geom is None or geom.is_empty:
            continue
        polys = list(geom.geoms) if hasattr(geom, "geoms") else [geom]
        for poly in polys:
            if getattr(poly, "geom_type", "") != "Polygon":
                continue
            ext_pts = _ring_a_px(poly.exterior.coords)
            if len(ext_pts) >= 3:
                draw.polygon(ext_pts, fill=255)
            for hole in poly.interiors:
                h_pts = _ring_a_px(hole.coords)
                if len(h_pts) >= 3:
                    draw.polygon(h_pts, fill=0)

    return np.asarray(mask_img, dtype=np.uint8) > 127


def _descargar_wms_medellin_y_recortar(
    wms_url: str,
    gdf_poligono: Any,
    max_dim: int = 512,
    timeout: int = 25,
    rest_export_url: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Descarga un recorte PNG georreferenciado desde GeoMedellín intentando:
      1. ArcGIS ImageServer REST `exportImage` (directo por BBox WGS84, sin ambigüedad de capas).
      2. WMS 1.3.0 / 1.1.1 usando los `<Layer><Name>` reales descubiertos por GetCapabilities.
    Recorta al polígono Aleph y calibra BBox WGS84 exacto.
    """
    import pyproj
    import requests

    z = gdf_poligono.copy()
    z["geometry"] = z.geometry.buffer(0)
    b_raw = tuple(float(v) for v in z.total_bounds)
    if z.crs is None:
        z = z.set_crs(epsg=_inferir_epsg_por_coordenadas(b_raw))
    else:
        c2d = _extraer_crs_2d_seguro(z.crs)
        if c2d is not None:
            z = z.set_crs(c2d, allow_override=True)
    z_wgs = z.to_crs(pyproj.CRS.from_proj4(_PROJ4_WGS84))

    lon_min, lat_min, lon_max, lat_max = (float(v) for v in z_wgs.total_bounds)
    lat_mid = 0.5 * (lat_min + lat_max)
    ancho_km = max(1e-4, abs(lon_max - lon_min) * 111.32 * max(0.2, math.cos(math.radians(lat_mid))))
    alto_km = max(1e-4, abs(lat_max - lat_min) * 110.574)

    if ancho_km >= alto_km:
        out_w = int(max_dim)
        out_h = max(64, int(round(max_dim * (alto_km / ancho_km))))
    else:
        out_h = int(max_dim)
        out_w = max(64, int(round(max_dim * (ancho_km / alto_km))))

    def _es_imagen_valida(resp: Any) -> bool:
        if resp.status_code != 200 or not resp.content or len(resp.content) < 200:
            return False
        ctype = (resp.headers.get("Content-Type") or "").lower()
        return (
            "image" in ctype
            or resp.content[:8] == b"\x89PNG\r\n\x1a\n"
            or resp.content[:3] == b"\xff\xd8\xff"
        )

    img_wms: Optional[Image.Image] = None
    ultimo_err = "Sin respuesta"
    origen_usado = wms_url

    # 1) Intento primario: ArcGIS ImageServer REST exportImage (más rápido y exacto)
    if rest_export_url:
        for fmt in ("png", "jpgpng"):
            try:
                r = requests.get(
                    rest_export_url,
                    params={
                        "bbox": f"{lon_min:.6f},{lat_min:.6f},{lon_max:.6f},{lat_max:.6f}",
                        "bboxSR": "4326",
                        "imageSR": "4326",
                        "size": f"{out_w},{out_h}",
                        "format": fmt,
                        "f": "image",
                    },
                    headers=_HEADERS_NAVEGADOR_MEDELLIN,
                    timeout=timeout,
                )
                if _es_imagen_valida(r):
                    img_wms = Image.open(io.BytesIO(r.content)).convert("RGB")
                    origen_usado = rest_export_url
                    break
                ultimo_err = f"REST HTTP {r.status_code} ({(r.headers.get('Content-Type') or '')[:35]})"
            except Exception as exc:
                ultimo_err = f"REST: {exc}"

    # 2) Intento WMS con nombres de capa reales descubiertos desde GetCapabilities
    if img_wms is None:
        capas_wms = descubrir_capas_wms_medellin(wms_url, timeout=min(12, timeout))
        for layer_name in capas_wms:
            intentos = [
                {
                    "SERVICE": "WMS",
                    "VERSION": "1.3.0",
                    "REQUEST": "GetMap",
                    "LAYERS": layer_name,
                    "STYLES": "",
                    "CRS": "EPSG:4326",
                    "BBOX": f"{lat_min:.6f},{lon_min:.6f},{lat_max:.6f},{lon_max:.6f}",
                    "WIDTH": str(out_w),
                    "HEIGHT": str(out_h),
                    "FORMAT": "image/png",
                    "TRANSPARENT": "TRUE",
                },
                {
                    "SERVICE": "WMS",
                    "VERSION": "1.1.1",
                    "REQUEST": "GetMap",
                    "LAYERS": layer_name,
                    "STYLES": "",
                    "SRS": "EPSG:4326",
                    "BBOX": f"{lon_min:.6f},{lat_min:.6f},{lon_max:.6f},{lat_max:.6f}",
                    "WIDTH": str(out_w),
                    "HEIGHT": str(out_h),
                    "FORMAT": "image/png",
                    "TRANSPARENT": "TRUE",
                },
            ]
            for params in intentos:
                try:
                    r = requests.get(
                        wms_url,
                        params=params,
                        headers=_HEADERS_NAVEGADOR_MEDELLIN,
                        timeout=timeout,
                    )
                    if _es_imagen_valida(r):
                        img_wms = Image.open(io.BytesIO(r.content)).convert("RGB")
                        origen_usado = f"{wms_url} (LAYERS={layer_name})"
                        break
                    txt_err = r.text[:140].replace("\n", " ") if "xml" in (r.headers.get("Content-Type") or "").lower() else ""
                    ultimo_err = f"WMS({layer_name}) HTTP {r.status_code} {txt_err}".strip()
                except Exception as exc:
                    ultimo_err = str(exc)
            if img_wms is not None:
                break

    if img_wms is None:
        raise RuntimeError(
            f"GeoMedellín no entregó imagen ({ultimo_err}). "
            "Verifica conectividad o si el territorio está dentro del Distrito de Medellín."
        )

    if img_wms.size != (out_w, out_h):
        img_wms = img_wms.resize((out_w, out_h), Image.BILINEAR)

    arr_rgb = np.asarray(img_wms, dtype=np.uint8).copy()
    mask_poly = _rasterizar_mascara_poligono_wgs84(
        z_wgs, (lon_min, lat_min, lon_max, lat_max), out_w, out_h
    )
    if np.any(mask_poly):
        arr_rgb[~mask_poly] = [248, 250, 252]

    buf = io.BytesIO()
    Image.fromarray(arr_rgb).save(buf, format="PNG", optimize=True)
    px_m = round((ancho_km * 1000.0) / max(1, out_w), 2)

    return {
        "image_bytes": buf.getvalue(),
        "bbox_wgs84": (round(lon_min, 6), round(lat_min, 6), round(lon_max, 6), round(lat_max, 6)),
        "centroide_latlon": (round(lat_mid, 6), round(0.5 * (lon_min + lon_max), 6)),
        "ancho_km": round(ancho_km, 3),
        "alto_km": round(alto_km, 3),
        "pixel_size_m": px_m,
        "dimensiones_px": (out_w, out_h),
        "origen_usado": origen_usado,
    }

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
    elif tipo_extraccion in ("ortofoto_medellin_2024", "relieve_lidar_medellin"):
        if tipo_extraccion == "ortofoto_medellin_2024":
            wms_url = WMS_MEDELLIN_ORTOFOTO_2024
            rest_url = REST_MEDELLIN_ORTOFOTO_2024
        else:
            wms_url = WMS_MEDELLIN_RELIEVE_LIDAR
            rest_url = REST_MEDELLIN_RELIEVE_LIDAR
        rec_wms = _descargar_wms_medellin_y_recortar(
            wms_url, gdf_poligono, max_dim=max_dim, rest_export_url=rest_url
        )
        if tipo_extraccion == "ortofoto_medellin_2024":
            cfg = {
                "tipologia": "paisaje",
                "subtipo": "mosaico_bosque_pasto",
                "modo_seg": "campo_vegetacion",
                "nombre_archivo": f"Aleph_Ortofoto2024_{slug_terr}.png",
                "etiqueta_sugerida": f"Ortofoto 2024 (10 cm) — {nombre_territorio}",
                "fuente_captura": "dron",
            }
        else:
            cfg = {
                "tipologia": "relieve",
                "subtipo": "geoforma_relieve",
                "modo_seg": "bordes_estructurales",
                "nombre_archivo": f"Aleph_RelieveLiDAR_{slug_terr}.png",
                "etiqueta_sugerida": f"Relieve LiDAR — {nombre_territorio}",
                "fuente_captura": "mapa_sig",
            }
        return {
            "image_bytes": rec_wms["image_bytes"],
            "bbox_wgs84": rec_wms["bbox_wgs84"],
            "centroide_latlon": rec_wms["centroide_latlon"],
            "ancho_km": rec_wms["ancho_km"],
            "alto_km": rec_wms["alto_km"],
            "pixel_size_m": rec_wms["pixel_size_m"],
            "dimensiones_px": rec_wms["dimensiones_px"],
            "meta_extraccion": {"origen_wms": wms_url},
            **cfg,
        }
    else:
        raise ValueError(f"Tipo de extracción no soportado: {tipo_extraccion}")

    out_dims = meta_ext.get("out_size") or rec["dimensiones_px"]
    px_m_out = round(float(rec["ancho_km"]) * 1000.0 / max(1, int(out_dims[0])), 2) if rec["ancho_km"] > 0 else rec["pixel_size_m"]

    return {
        "image_bytes": png_bytes,
        "bbox_wgs84": rec["bbox_wgs84"],
        "centroide_latlon": rec["centroide_latlon"],
        "ancho_km": rec["ancho_km"],
        "alto_km": rec["alto_km"],
        "pixel_size_m": px_m_out,
        "dimensiones_px": out_dims,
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