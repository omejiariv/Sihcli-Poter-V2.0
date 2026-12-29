# frontend/modules/fractal_hydro_groundwater.py
"""
Fase 7D — Módulo Hidro-Subterráneo: Identificación de Humedales y Criptohumedales
(HAND + TWI) y Zonificación de Potencial de Acuíferos / Recarga Hídrica (GWP con
Densidad de Lineamientos Estructurales, Inverso de Drenaje y Suelo Esponja).

Capacidades científicas:
  1. HAND exacto (Height Above Nearest Drainage — Rennó et al. 2008 / Nobre et al. 2011)
     calculado en O(N) sobre el árbol topológico D8 (`recv_idx` + `stream_mask`).
  2. Delimitación de Humedales de Alta Probabilidad (`HAND <= umbral` + `TWI` alto +
     pendiente baja) y Criptohumedales / Suelos Hidromórficos Riparios (clave en
     altiplanos andinos y valles), con vectorización GeoJSON y firma fractal ($D_{2D}, \Lambda$).
  3. Índice de Potencial de Acuíferos y Zonas de Recarga (GWP ∈ [0, 100] por AHP):
       - Densidad e intersección de lineamientos estructurales del DEM (30%).
       - Inverso de densidad local de drenaje superficial 1/Dd (25%).
       - Pendiente topográfica inversa (20%).
       - Índice de Humedad Topográfica TWI (10%).
       - Cobertura vegetal / Suelo Esponja desde `Cob2026` (15%, renormalizado si falta).
  4. Detección de Puntos Candidatos de Descarga / Manantiales (convergencia de
     lineamientos + cambio de pendiente + TWI alto en pie de ladera).
  5. Mapas HD sincronizados (320 px compactos + modal Pantalla Completa), Visor
     Interactivo Folium con overlays RGBA + GeoJSON + marcadores de manantiales,
     Receta Google Earth Engine de validación satelital (MNDWI + NDMI en estiaje /
     El Niño + Radar Sentinel-1 VV/VH), Archivado 1-Clic en Biblioteca de Alejandría
     (`100 · HID` y `400 · GEO`) y exportación Excel / GeoJSON / HTML→PDF.

El núcleo físico NO importa Streamlit para pruebas CLI y reutilización.
"""

from __future__ import annotations

import base64
import html
import io
import json
import math
import os
import re
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
from PIL import Image, ImageDraw
from scipy import ndimage
from skimage import measure, morphology

try:
    from modules import fractal_aleph_ingest as fai
    from modules import fractal_batch_publisher as fbp
    from modules import fractal_hydro_risk as fhr
    from modules import fractal_library_db as flib
except ImportError:
    import fractal_aleph_ingest as fai
    import fractal_batch_publisher as fbp
    import fractal_hydro_risk as fhr
    import fractal_library_db as flib


def _esc(val: Any) -> str:
    return html.escape(str("" if val is None else val))


def _b64_png(png_bytes: bytes) -> str:
    return base64.b64encode(png_bytes).decode("ascii")


def _suavizado_gauss_normalizado(arr_f: np.ndarray, valid_mask: np.ndarray, sigma: float) -> np.ndarray:
    """Convolución Gaussiana normalizada dentro de la máscara para evitar sesgo en bordes del polígono."""
    vm_f = valid_mask.astype(np.float32)
    num = ndimage.gaussian_filter(np.where(valid_mask, arr_f, 0.0).astype(np.float32), sigma=sigma)
    den = ndimage.gaussian_filter(vm_f, sigma=sigma)
    out = np.where(valid_mask & (den > 1e-4), num / np.maximum(1e-4, den), np.nan)
    return out


def _normalizar_percentil_0_100(arr: np.ndarray, valid_mask: np.ndarray, p_lo: float = 5.0, p_hi: float = 97.0) -> np.ndarray:
    vals = arr[valid_mask & np.isfinite(arr)]
    if vals.size < 10:
        return np.where(valid_mask, 50.0, np.nan)
    v0 = float(np.percentile(vals, p_lo))
    v1 = float(np.percentile(vals, p_hi))
    if v1 - v0 < 1e-6:
        return np.where(valid_mask, 50.0, np.nan)
    norm = (arr - v0) / (v1 - v0) * 100.0
    return np.where(valid_mask, np.clip(norm, 0.0, 100.0), np.nan)


# ==============================================================================
# 1. CÁLCULO EXACTO DE HAND (HEIGHT ABOVE NEAREST DRAINAGE — RENNÓ / NOBRE)
# ==============================================================================
def calcular_hand_desde_d8(
    dem_fill: np.ndarray,
    valid_mask: np.ndarray,
    recv_idx: np.ndarray,
    stream_mask: np.ndarray,
) -> Tuple[np.ndarray, np.ndarray]:
    """
    Calcula HAND (metros sobre el drenaje más cercano) recorriendo exactamente la
    trayectoria topológica D8 (`recv_idx`) hasta la primera celda de red (`stream_mask`).
    Complejidad estrictamente O(N) por compresión iterativa de caminos (sin recursión).
    Retorna `(hand_m, z_drain_m)`.
    """
    h, w = dem_fill.shape
    n_tot = h * w
    z_flat = dem_fill.ravel().astype(np.float64)
    recv_flat = recv_idx.ravel().astype(np.int32)
    st_flat = stream_mask.ravel()
    vm_flat = valid_mask.ravel()

    z_drain = np.full(n_tot, np.nan, dtype=np.float64)
    st_valid = st_flat & vm_flat
    z_drain[st_valid] = z_flat[st_valid]

    pendientes = np.flatnonzero(vm_flat & (~st_valid))
    for u0 in pendientes.tolist():
        if not math.isnan(z_drain[u0]):
            continue
        camino: List[int] = []
        vistos = set()
        curr = u0
        val_dest = z_flat[u0]
        while True:
            if not math.isnan(z_drain[curr]):
                val_dest = z_drain[curr]
                break
            camino.append(curr)
            vistos.add(curr)
            nxt = int(recv_flat[curr])
            if nxt < 0 or nxt >= n_tot or (not vm_flat[nxt]) or (nxt in vistos):
                val_dest = z_flat[curr]
                break
            curr = nxt
        for nd in camino:
            z_drain[nd] = val_dest

    z_dr_2d = z_drain.reshape(h, w)
    hand_m = np.where(valid_mask, np.maximum(0.0, dem_fill.astype(np.float64) - z_dr_2d), np.nan)
    return hand_m, z_dr_2d


SGC_WMS_MGC_2023 = (
    "https://srvags.sgc.gov.co/arcgis/services/Mapa_Geologico_Colombia/"
    "Mapa_Geologico_Colombia_V2023/MapServer/WMSServer"
)


def cargar_y_cruzar_zonas_hidrogeologicas_supabase(
    gdf_poligono: Any,
    gwp_grid: np.ndarray,
    valid_mask: np.ndarray,
    bbox_wgs84: Tuple[float, float, float, float],
    pixel_size_m: float,
) -> Dict[str, Any]:
    """
    Consulta `public.zonas_hidrogeologicas` en Supabase PostGIS (`cod`, `sigla`, `unidad_geo`,
    `potencial`, `geom`) dentro del polígono activo y valida/cruza el Índice GWP modelado
    contra las clases reales de `potencial` hidrogeológico (`Muy alto`, `Alto`, `Moderado`, `Bajo`).
    """
    vacio = {
        "disponible": False,
        "n_poligonos": 0,
        "pct_cobertura": 0.0,
        "df_validacion_potencial": pd.DataFrame(),
        "df_unidades_geo": pd.DataFrame(),
        "geojson_zh": {"type": "FeatureCollection", "metadata": {"crs": "EPSG:4326"}, "features": []},
    }
    try:
        from shapely.geometry import mapping, shape
        from shapely.ops import unary_union
        from sqlalchemy import text
        from modules.db_manager import get_engine

        lon0, lat0, lon1, lat1 = [float(v) for v in bbox_wgs84]
        engine = get_engine()
        with engine.begin() as conn:
            conn.execute(text("SET LOCAL statement_timeout = '15s'"))
            if not bool(conn.execute(text("SELECT to_regclass('public.zonas_hidrogeologicas') IS NOT NULL")).scalar()):
                return vacio

            cols_info = conn.execute(
                text(
                    "SELECT column_name, data_type, udt_name FROM information_schema.columns "
                    "WHERE table_schema = 'public' AND table_name = 'zonas_hidrogeologicas'"
                )
            ).fetchall()
            gcol = None
            cmap: Dict[str, str] = {}
            for cname, dt, udt in cols_info:
                if str(udt).lower() == "geometry" or str(dt).lower() == "user-defined":
                    if gcol is None or "geom" in str(cname).lower():
                        gcol = str(cname)
                else:
                    cmap[str(cname).lower()] = str(cname)
            if not gcol or not gcol.replace("_", "").isalnum():
                return vacio

            p = ""
            for sch in ("public", "extensions"):
                if conn.execute(
                    text(
                        "SELECT 1 FROM pg_proc pr JOIN pg_namespace n ON pr.pronamespace=n.oid "
                        "WHERE n.nspname=:s AND pr.proname='st_asgeojson' LIMIT 1"
                    ),
                    {"s": sch},
                ).scalar():
                    p = f"{sch}."
                    break

            def _c(k: str) -> str:
                return f'CAST("{cmap[k]}" AS TEXT)' if k in cmap else "''::text"

            g_id = f'"{gcol}"'
            g_4326 = (
                f"CASE WHEN {p}ST_SRID({g_id}) IN (0, 4326) "
                f"THEN {p}ST_SetSRID({g_id}, 4326) "
                f"ELSE {p}ST_Transform({g_id}, 4326) END"
            )
            env = f"{p}ST_MakeEnvelope(:x0, :y0, :x1, :y1, 4326)"
            q = text(
                f"SELECT {_c('cod')}, {_c('sigla')}, {_c('unidad_geo')}, {_c('potencial')}, "
                f"{p}ST_AsGeoJSON({g_4326}, 6) AS __gjson "
                f"FROM public.zonas_hidrogeologicas "
                f"WHERE {g_id} IS NOT NULL AND {p}ST_Intersects({g_4326}, {env}) LIMIT 1500"
            )
            rows = conn.execute(q, {"x0": lon0, "y0": lat0, "x1": lon1, "y1": lat1}).fetchall()

        if not rows:
            return vacio

        z_poly = gdf_poligono.copy()
        if z_poly.crs is None:
            z_poly = z_poly.set_crs(epsg=4326)
        elif z_poly.crs.to_epsg() != 4326:
            z_poly = z_poly.to_crs("+proj=longlat +datum=WGS84 +no_defs")
        poly_u = unary_union(z_poly.geometry.buffer(0))

        h, w = valid_mask.shape
        n_valid = max(1, int(np.count_nonzero(valid_mask)))
        px_ha = (float(pixel_size_m) ** 2) / 10000.0

        # Rasterizar `potencial` y `unidad_geo` sobre la grilla GWP exacta (h, w)
        pot_labels: List[str] = []
        pot_to_id: Dict[str, int] = {}
        ug_to_id: Dict[str, int] = {}
        id_to_ug: Dict[int, str] = {}
        im_pot = Image.new("I", (w, h), 0)
        dr_pot = ImageDraw.Draw(im_pot)
        im_ug = Image.new("I", (w, h), 0)
        dr_ug = ImageDraw.Draw(im_ug)
        feats_zh: List[Dict[str, Any]] = []

        def _draw_g(pg: Any, dr_a: Any, val_a: int, dr_b: Any, val_b: int) -> None:
            if pg is None or pg.is_empty:
                return
            if pg.geom_type == "Polygon":
                pts = [fhr._lonlat_a_px(x, y, bbox_wgs84, w, h) for x, y in pg.exterior.coords]
                if len(pts) >= 3:
                    dr_a.polygon(pts, fill=val_a)
                    dr_b.polygon(pts, fill=val_b)
            elif pg.geom_type in ("MultiPolygon", "GeometryCollection"):
                for sg in pg.geoms:
                    _draw_g(sg, dr_a, val_a, dr_b, val_b)

        for cod_v, sig_v, ug_v, pot_v, g_txt in rows:
            if not g_txt:
                continue
            try:
                gm = shape(json.loads(g_txt)).buffer(0)
                if gm.is_empty or not gm.intersects(poly_u):
                    continue
                gm_clip = gm.intersection(poly_u)
                if gm_clip.is_empty:
                    continue
            except Exception:
                continue

            pot_s = str(pot_v or "Sin clasificar").strip() or "Sin clasificar"
            ug_s = str(ug_v or sig_v or cod_v or "Sin clasificar").strip()
            sig_s = str(sig_v or cod_v or "").strip()
            if pot_s not in pot_to_id:
                pot_labels.append(pot_s)
                pot_to_id[pot_s] = len(pot_labels)
            ug_key = f"{sig_s} — {ug_s}" if (sig_s and sig_s.lower() not in ug_s.lower()) else ug_s
            if ug_key not in ug_to_id:
                nid = len(ug_to_id) + 1
                ug_to_id[ug_key] = nid
                id_to_ug[nid] = ug_key

            _draw_g(gm_clip, dr_pot, pot_to_id[pot_s], dr_ug, ug_to_id[ug_key])

            if len(feats_zh) < 450:
                try:
                    gm_s = gm_clip.simplify(0.00008, preserve_topology=True)
                    feats_zh.append({
                        "type": "Feature",
                        "geometry": mapping(gm_s),
                        "properties": {
                            "sigla": sig_s or "—",
                            "unidad_geo": ug_s,
                            "potencial": pot_s,
                        },
                    })
                except Exception:
                    pass

        if not feats_zh:
            return vacio

        arr_pot = np.where(valid_mask, np.asarray(im_pot, dtype=np.int32), 0)
        arr_ug = np.where(valid_mask, np.asarray(im_ug, dtype=np.int32), 0)
        m_cub = valid_mask & (arr_pot > 0)
        n_cub = int(np.count_nonzero(m_cub))
        pct_cob = round(n_cub / float(n_valid) * 100.0, 1)

        if n_cub < 10:
            return vacio

        orden_pot = {"muy alto": 1, "alto": 2, "moderado": 3, "medio": 3, "bajo": 4, "muy bajo": 5}
        filas_pot: List[Dict[str, Any]] = []
        for idx_p, plbl in enumerate(pot_labels, 1):
            mp_i = m_cub & (arr_pot == idx_p)
            cnt_p = int(np.count_nonzero(mp_i))
            if cnt_p < 4:
                continue
            gvals = gwp_grid[mp_i & np.isfinite(gwp_grid)]
            filas_pot.append({
                "Potencial_Hidrogeologico": plbl,
                "Area_ha": round(cnt_p * px_ha, 1),
                "Pct_Poligono": round(cnt_p / float(n_valid) * 100.0, 1),
                "GWP_Modelado_Medio": round(float(np.mean(gvals)), 1) if gvals.size else None,
                "GWP_Modelado_P90": round(float(np.percentile(gvals, 90)), 1) if gvals.size else None,
                "_ord": orden_pot.get(plbl.lower(), 9),
            })

        df_pot = pd.DataFrame(filas_pot).sort_values(["_ord", "Area_ha"], ascending=[True, False]).drop(columns=["_ord"]).reset_index(drop=True) if filas_pot else pd.DataFrame()

        filas_ug: List[Dict[str, Any]] = []
        for uid, ukey in id_to_ug.items():
            mu_i = m_cub & (arr_ug == uid)
            cnt_u = int(np.count_nonzero(mu_i))
            if cnt_u < 6:
                continue
            gvals = gwp_grid[mu_i & np.isfinite(gwp_grid)]
            # Potencial modal dentro de esta unidad geológica
            pots_u = arr_pot[mu_i]
            p_mode_id = int(np.bincount(pots_u[pots_u > 0]).argmax()) if np.any(pots_u > 0) else 0
            p_mode = pot_labels[p_mode_id - 1] if 1 <= p_mode_id <= len(pot_labels) else "—"
            filas_ug.append({
                "Unidad_Geologica_Hidro": ukey,
                "Potencial_Supabase": p_mode,
                "Area_ha": round(cnt_u * px_ha, 1),
                "Pct_Poligono": round(cnt_u / float(n_valid) * 100.0, 1),
                "GWP_Medio": round(float(np.mean(gvals)), 1) if gvals.size else None,
            })

        df_ug = pd.DataFrame(filas_ug).sort_values("Area_ha", ascending=False).reset_index(drop=True) if filas_ug else pd.DataFrame()

        return {
            "disponible": True,
            "n_poligonos": len(feats_zh),
            "pct_cobertura": pct_cob,
            "df_validacion_potencial": df_pot,
            "df_unidades_geo": df_ug,
            "geojson_zh": {
                "type": "FeatureCollection",
                "metadata": {"crs": "EPSG:4326", "source": "public.zonas_hidrogeologicas"},
                "features": feats_zh,
            },
        }
    except Exception:
        return vacio


# ==============================================================================
# 2. MOTOR INTEGRADO FASE 7D: HUMEDALES (HAND+TWI) + ACUÍFEROS (GWP+LINEAMIENTOS)
# ==============================================================================
def analizar_humedales_y_acuiferos(
    gdf_poligono: Any,
    nombre_territorio: str,
    path_dem: str,
    path_cov: Optional[str] = None,
    max_dim: int = 448,
    percentil_drenaje: float = 94.0,
    umbral_hand_humedal_m: float = 2.5,
    umbral_pend_humedal_pct: float = 6.0,
    percentil_twi_humedal: float = 85.0,
    umbral_gwp_alto: float = 65.0,
) -> Dict[str, Any]:
    """
    Ejecuta el análisis hidro-subterráneo completo sobre un polígono de El Aleph:
      - Recorta DEM + ejecuta Priority-Flood D8 + TWI + lineamientos estructurales.
      - Calcula HAND exacto (m) y delimita Humedales de Alta Probabilidad + Criptohumedales.
      - Calcula Índice de Potencial de Acuíferos / Recarga (GWP 0–100) combinando
        densidad de lineamientos, inverso de densidad de drenaje, pendiente, TWI y Cob2026.
      - Detecta puntos candidatos de descarga / manantiales y vectoriza zonas a GeoJSON.
      - Renderiza 2 láminas HD + 2 overlays RGBA transparentes para Folium.
    """
    rec_dem = fai._leer_y_recortar_raster_a_poligono(path_dem, gdf_poligono, max_dim=max_dim, es_cobertura=False)
    bbox = rec_dem["bbox_wgs84"]
    px_m = float(rec_dem["pixel_size_m"])
    lat_c, lon_c = rec_dem["centroide_latlon"]

    hidro = fhr.analizar_hidromorfologia_dem(
        dem_arr=rec_dem["arr"],
        valid_mask=rec_dem["valid_mask"],
        bbox_wgs84=bbox,
        pixel_size_m=px_m,
        percentil_drenaje=percentil_drenaje,
    )

    h, w = hidro["shape"]
    vm = hidro["valid_mask"]
    n_valid = max(1, int(np.count_nonzero(vm)))
    px_ha = (px_m ** 2) / 10000.0
    area_tot_ha = n_valid * px_ha

    dem_fill = hidro["dem_fill"]
    slope_pct = hidro["slope_pct"]
    twi = hidro["twi"]
    st_mask = hidro["stream_mask"]
    recv_idx = hidro["recv_idx"]
    mask_crestas = hidro["mask_crestas"]
    mask_escarpes = hidro["mask_escarpes"]
    mask_lin = mask_crestas | mask_escarpes

    # 1) HAND exacto
    hand_m, _ = calcular_hand_desde_d8(dem_fill, vm, recv_idx, st_mask)
    hand_vals = hand_m[vm & np.isfinite(hand_m)]
    hand_med = float(np.nanmedian(hand_vals)) if hand_vals.size else 0.0
    hand_p10 = float(np.nanpercentile(hand_vals, 10)) if hand_vals.size else 0.0
    hand_p90 = float(np.nanpercentile(hand_vals, 90)) if hand_vals.size else 0.0

    # 2) Cobertura Cob2026 alineada (suelo esponja + cuerpos de agua existentes)
    tiene_cov = False
    s_cov_0_100 = np.full((h, w), np.nan, dtype=np.float32)
    mask_agua_cob = np.zeros((h, w), dtype=bool)
    pct_bosque_rec = None
    pct_urbano_rec = None
    if path_cov and os.path.isfile(path_cov):
        try:
            rec_cov = fai._leer_y_recortar_raster_a_poligono(path_cov, gdf_poligono, max_dim=max_dim, es_cobertura=True)
            arr_c = rec_cov["arr"]
            vm_c = rec_cov["valid_mask"]
            cod_to_mac, _ = fbp._clasificar_leyenda_cob2026_a_macro()
            peso_mac = {
                "Bosques y Vegetación Natural": 95.0,
                "Cuerpos de Agua y Humedales": 82.0,
                "Pastos y Herbazales": 58.0,
                "Cultivos y Mosaicos Agrícolas": 52.0,
                "Minería y Suelos Desnudos": 28.0,
                "Zonas Urbanas e Infraestructura": 12.0,
            }
            sc_raw = np.full(arr_c.shape, 55.0, dtype=np.float32)
            m_ag_raw = np.zeros(arr_c.shape, dtype=bool)
            n_bosq, n_urb = 0, 0
            n_vc = max(1, int(np.count_nonzero(vm_c)))
            for cid in [int(v) for v in np.unique(arr_c[vm_c]) if np.isfinite(v)]:
                mac = cod_to_mac.get(cid, "Cultivos y Mosaicos Agrícolas")
                mc = vm_c & (arr_c == cid)
                sc_raw[mc] = peso_mac.get(mac, 55.0)
                if mac == "Cuerpos de Agua y Humedales":
                    m_ag_raw |= mc
                elif mac == "Bosques y Vegetación Natural":
                    n_bosq += int(np.count_nonzero(mc))
                elif mac == "Zonas Urbanas e Infraestructura":
                    n_urb += int(np.count_nonzero(mc))

            pct_bosque_rec = round(n_bosq / float(n_vc) * 100.0, 1)
            pct_urbano_rec = round(n_urb / float(n_vc) * 100.0, 1)
            sc_al = np.asarray(Image.fromarray(sc_raw).resize((w, h), Image.BILINEAR), dtype=np.float32)
            s_cov_0_100 = _suavizado_gauss_normalizado(sc_al, vm, sigma=1.2)
            mask_agua_cob = (
                np.asarray(Image.fromarray((m_ag_raw.astype(np.uint8) * 255)).resize((w, h), Image.NEAREST)) > 127
            ) & vm
            tiene_cov = True
        except Exception:
            tiene_cov = False

    # 3) Delimitación de Humedales (Alta Probabilidad) y Criptohumedales / Zonas Riparias Saturadas
    twi_v = twi[vm & np.isfinite(twi)]
    thr_twi_alta = float(np.percentile(twi_v, percentil_twi_humedal)) if twi_v.size else 8.0
    thr_twi_cripto = float(np.percentile(twi_v, max(72.0, percentil_twi_humedal - 6.0))) if twi_v.size else 7.0

    u_hand = max(0.5, float(umbral_hand_humedal_m))
    u_pend = max(1.5, float(umbral_pend_humedal_pct))

    # Control topográfico sobre cuerpos de agua/humedales de Cob2026: impide que ruido
    # de clasificación o bordes de mosaico pinten laderas empinadas de montaña como humedal.
    mask_agua_cob_valida = (
        mask_agua_cob
        & (hand_m <= max(12.0, u_hand * 4.0))
        & (slope_pct <= max(18.0, u_pend * 2.5))
    )
    mask_hum_alta = (
        vm
        & (
            ((hand_m <= u_hand) & (twi >= thr_twi_alta) & (slope_pct <= u_pend))
            | mask_agua_cob_valida
        )
    )
    mask_hum_alta = morphology.remove_small_objects(mask_hum_alta, min_size=4, connectivity=2)
    mask_hum_alta = morphology.binary_closing(mask_hum_alta, morphology.disk(1)) & vm

    mask_cripto = (
        vm
        & (~mask_hum_alta)
        & (hand_m <= u_hand * 2.1)
        & (twi >= thr_twi_cripto)
        & (slope_pct <= max(u_pend * 1.65, 10.5))
    )
    mask_cripto = morphology.remove_small_objects(mask_cripto, min_size=4, connectivity=2)
    mask_hum_total = mask_hum_alta | mask_cripto

    area_hum_alta_ha = round(float(np.count_nonzero(mask_hum_alta)) * px_ha, 2)
    area_cripto_ha = round(float(np.count_nonzero(mask_cripto)) * px_ha, 2)
    area_hum_tot_ha = round(float(np.count_nonzero(mask_hum_total)) * px_ha, 2)
    pct_hum_alta = round(float(np.count_nonzero(mask_hum_alta)) / float(n_valid) * 100.0, 2)
    pct_cripto = round(float(np.count_nonzero(mask_cripto)) / float(n_valid) * 100.0, 2)
    pct_hum_tot = round(float(np.count_nonzero(mask_hum_total)) / float(n_valid) * 100.0, 2)

    d2d_hum, r2_hum, lac_hum = fbp.calcular_boxcounting_y_lacunaridad_rapido(mask_hum_total)
    n_parches_hum = int(measure.label(mask_hum_total, connectivity=2).max()) if np.any(mask_hum_total) else 0

    # 4) Índice de Potencial de Acuíferos y Zonas de Recarga (GWP 0–100 — AHP)
    sig_lin = max(2.2, min(h, w) / 42.0)
    dens_lin = _suavizado_gauss_normalizado(mask_lin.astype(np.float32), vm, sigma=sig_lin)
    s_lin = _normalizar_percentil_0_100(dens_lin, vm, p_lo=5.0, p_hi=98.0)

    # Bonificación en zonas de convergencia/intersección entre crestas y escarpes (alta permeabilidad secundaria)
    c_dil = morphology.binary_dilation(mask_crestas, morphology.disk(2))
    e_dil = morphology.binary_dilation(mask_escarpes, morphology.disk(2))
    nodos_fract = vm & c_dil & e_dil
    dens_nodos = _suavizado_gauss_normalizado(nodos_fract.astype(np.float32), vm, sigma=max(2.0, sig_lin * 0.85))
    s_nodos = _normalizar_percentil_0_100(dens_nodos, vm, p_lo=10.0, p_hi=98.0)
    s_lineamientos_comp = np.where(vm, np.clip(0.70 * s_lin + 0.30 * s_nodos, 0.0, 100.0), np.nan)

    # Inverso de densidad local de drenaje superficial (1/Dd)
    sig_dd = max(3.0, min(h, w) / 34.0)
    dens_dd = _suavizado_gauss_normalizado(st_mask.astype(np.float32), vm, sigma=sig_dd)
    s_dd_norm = _normalizar_percentil_0_100(dens_dd, vm, p_lo=5.0, p_hi=97.0)
    s_dd_inv = np.where(vm, np.clip(100.0 - s_dd_norm, 0.0, 100.0), np.nan)

    # Pendiente topográfica inversa (suave = mayor tiempo de infiltración)
    s_pend_inv = np.where(vm, np.clip(100.0 * np.exp(-np.nan_to_num(slope_pct, nan=20.0) / 22.0), 0.0, 100.0), np.nan)

    # Humedad topográfica TWI
    s_twi = _normalizar_percentil_0_100(twi, vm, p_lo=5.0, p_hi=95.0)

    # Modelo Hidrogeológico Dual:
    #   A) Recarga en Acuíferos de Roca Fracturada de Montaña (lineamientos + 1/Dd + pendiente + TWI + Cob2026)
    #   B) Acuíferos Porosos Aluviales y Terrazas (`Qal` / `Qt` en fondos de valle: HAND bajo + pendiente suave + TWI)
    s_hand_aluv = np.where(vm, np.clip(100.0 * np.exp(-np.nan_to_num(hand_m, nan=60.0) / 18.0), 0.0, 100.0), np.nan)
    s_pend_aluv = np.where(vm, np.clip(100.0 * np.exp(-np.nan_to_num(slope_pct, nan=25.0) / 12.0), 0.0, 100.0), np.nan)

    if tiene_cov:
        gwp_fract = (
            0.30 * s_lineamientos_comp
            + 0.25 * s_dd_inv
            + 0.20 * s_pend_inv
            + 0.10 * s_twi
            + 0.15 * s_cov_0_100
        )
        gwp_aluvial = (
            0.45 * s_hand_aluv
            + 0.30 * s_pend_aluv
            + 0.15 * s_twi
            + 0.10 * s_cov_0_100
        )
        pesos_ahp = {
            "Lineamientos e Intersecciones (Fract.)": 30,
            "Inverso Densidad Drenaje (1/Dd)": 25,
            "Pendiente Inversa (Infiltración)": 20,
            "Suelo Esponja / Cobertura Cob2026": 15,
            "Convergencia de Humedad (TWI)": 10,
            "Acuífero Poroso Aluvial (HAND+Pend)": 100,
        }
    else:
        gwp_fract = (
            0.35 * s_lineamientos_comp
            + 0.30 * s_dd_inv
            + 0.23 * s_pend_inv
            + 0.12 * s_twi
        )
        gwp_aluvial = (
            0.50 * s_hand_aluv
            + 0.35 * s_pend_aluv
            + 0.15 * s_twi
        )
        pesos_ahp = {
            "Lineamientos e Intersecciones (Fract.)": 35,
            "Inverso Densidad Drenaje (1/Dd)": 30,
            "Pendiente Inversa (Infiltración)": 23,
            "Convergencia de Humedad (TWI)": 12,
            "Acuífero Poroso Aluvial (HAND+Pend)": 100,
        }

    # Integración Dual: en terrazas/aluviones planos (HAND bajo) domina el potencial poroso aluvial;
    # en laderas/divisorias fracturadas domina el potencial estructural de recarga profunda.
    gwp = np.maximum(gwp_fract, 0.95 * gwp_aluvial)
    gwp = np.where(vm, np.clip(gwp, 0.0, 100.0), np.nan)
    gwp_vals = gwp[vm & np.isfinite(gwp)]
    gwp_medio = round(float(np.nanmean(gwp_vals)), 1) if gwp_vals.size else 0.0
    gwp_p90 = round(float(np.nanpercentile(gwp_vals, 90)), 1) if gwp_vals.size else 0.0

    # Clasificación de zonas de potencial de acuíferos / recarga
    u_gwp = float(np.clip(umbral_gwp_alto, 45.0, 85.0))
    mask_gwp_muy_alto = vm & (gwp >= max(72.0, u_gwp + 7.0))
    mask_gwp_alto = vm & (gwp >= u_gwp) & (~mask_gwp_muy_alto)
    mask_gwp_recarga_prio = morphology.remove_small_objects(mask_gwp_muy_alto | mask_gwp_alto, min_size=6, connectivity=2)
    mask_gwp_recarga_prio = morphology.binary_closing(mask_gwp_recarga_prio, morphology.disk(1)) & vm

    area_gwp_muy_alto_ha = round(float(np.count_nonzero(mask_gwp_muy_alto)) * px_ha, 2)
    area_gwp_alto_ha = round(float(np.count_nonzero(mask_gwp_alto)) * px_ha, 2)
    area_recarga_prio_ha = round(float(np.count_nonzero(mask_gwp_recarga_prio)) * px_ha, 2)
    pct_recarga_prio = round(float(np.count_nonzero(mask_gwp_recarga_prio)) / float(n_valid) * 100.0, 2)

    # 5) Detección de Puntos Candidatos de Descarga / Manantiales (pie de ladera + fracturamiento + TWI alto)
    s_lin_v = s_lineamientos_comp[vm & np.isfinite(s_lineamientos_comp)]
    thr_lin_m = float(np.percentile(s_lin_v, 75)) if s_lin_v.size else 65.0
    thr_twi_m = float(np.percentile(twi_v, 78)) if twi_v.size else 7.5

    mask_man = (
        vm
        & (s_lineamientos_comp >= thr_lin_m)
        & (twi >= thr_twi_m)
        & (hand_m >= 0.5)
        & (hand_m <= max(18.0, u_hand * 6.0))
        & (gwp >= max(52.0, u_gwp - 10.0))
    )
    lbl_man = measure.label(mask_man, connectivity=2)
    manantiales: List[Dict[str, Any]] = []
    if lbl_man.max() > 0:
        props_m = measure.regionprops(lbl_man, intensity_image=np.nan_to_num(gwp, nan=0.0))
        props_ord = sorted(props_m, key=lambda pr: (pr.mean_intensity * math.log1p(pr.area)), reverse=True)
        for pr in props_ord[:22]:
            cy, cx = pr.centroid
            iy, ix = int(np.clip(round(cy), 0, h - 1)), int(np.clip(round(cx), 0, w - 1))
            lo_m, la_m = fhr._px_a_lonlat(cx, cy, bbox, w, h)
            manantiales.append({
                "id": len(manantiales) + 1,
                "lat": la_m,
                "lon": lo_m,
                "z_msnm": round(float(dem_fill[iy, ix]), 1),
                "hand_m": round(float(hand_m[iy, ix]), 1) if np.isfinite(hand_m[iy, ix]) else None,
                "twi": round(float(twi[iy, ix]), 2) if np.isfinite(twi[iy, ix]) else None,
                "gwp_score": round(float(pr.mean_intensity), 1),
                "area_influencia_ha": round(float(pr.area) * px_ha, 2),
            })

    # 6) Vectorización GeoJSON de Humedales y Zonas Prioritarias de Recarga Acuífera
    gj_hum = fhr._vectorizar_mascara_zonas_geojson(mask_hum_total, bbox, px_m, "humedal_hand_twi", max_polys=90)
    gj_rec = fhr._vectorizar_mascara_zonas_geojson(mask_gwp_recarga_prio, bbox, px_m, "recarga_acuifero_gwp", max_polys=90)

    # 7) Renderizado de 2 láminas HD + 2 overlays RGBA transparentes para Folium
    mapas = _renderizar_mapas_humedales_y_acuiferos(
        hidro=hidro,
        hand_m=hand_m,
        mask_hum_alta=mask_hum_alta,
        mask_cripto=mask_cripto,
        gwp=gwp,
        mask_lin=mask_lin,
        manantiales=manantiales,
        bbox_wgs84=bbox,
        target_max_dim=max(560, min(920, int(max_dim) + 140)),
    )

    # Desglose de medias de los factores GWP Dual (Fracturado + Poroso Aluvial)
    factores_medios = {
        "Potencial Poroso Aluvial (HAND+Pend)": round(float(np.nanmean(gwp_aluvial[vm])), 1),
        "Lineamientos e Intersecciones": round(float(np.nanmean(s_lineamientos_comp[vm])), 1),
        "Inverso Drenaje (1/Dd)": round(float(np.nanmean(s_dd_inv[vm])), 1),
        "Pendiente Inversa (Infiltración)": round(float(np.nanmean(s_pend_inv[vm])), 1),
        "Humedad Topográfica (TWI)": round(float(np.nanmean(s_twi[vm])), 1),
    }
    if tiene_cov:
        factores_medios["Suelo Esponja (Cob2026)"] = round(float(np.nanmean(s_cov_0_100[vm])), 1)

    return {
        "nombre_territorio": nombre_territorio,
        "bbox_wgs84": bbox,
        "centroide_latlon": (lat_c, lon_c),
        "pixel_size_m": round(px_m, 1),
        "area_total_ha": round(area_tot_ha, 1),
        "area_total_km2": round(area_tot_ha / 100.0, 2),
        "tiene_cob2026": tiene_cov,
        "pct_bosque": pct_bosque_rec,
        "pct_urbano": pct_urbano_rec,
        "stats_hand_humedales": {
            "hand_mediana_m": round(hand_med, 1),
            "hand_p10_m": round(hand_p10, 1),
            "hand_p90_m": round(hand_p90, 1),
            "umbral_hand_m": u_hand,
            "umbral_pend_pct": u_pend,
            "area_humedal_alta_ha": area_hum_alta_ha,
            "pct_humedal_alta": pct_hum_alta,
            "area_criptohumedal_ha": area_cripto_ha,
            "pct_criptohumedal": pct_cripto,
            "area_humedal_total_ha": area_hum_tot_ha,
            "pct_humedal_total": pct_hum_tot,
            "n_parches_humedal": n_parches_hum,
            "d2d_humedales": d2d_hum,
            "r2_humedales": r2_hum,
            "lacunaridad_humedales": lac_hum,
        },
        "stats_acuiferos_gwp": {
            "gwp_medio": gwp_medio,
            "gwp_p90": gwp_p90,
            "umbral_gwp_alto": u_gwp,
            "area_muy_alto_ha": area_gwp_muy_alto_ha,
            "area_alto_ha": area_gwp_alto_ha,
            "area_recarga_prioritaria_ha": area_recarga_prio_ha,
            "pct_recarga_prioritaria": pct_recarga_prio,
            "n_manantiales_candidatos": len(manantiales),
            "pesos_ahp": pesos_ahp,
            "factores_medios_0_100": factores_medios,
        },
        "manantiales": manantiales,
        "geojson_humedales": gj_hum,
        "geojson_recarga_acuiferos": gj_rec,
        "zonas_hidrogeologicas": cargar_y_cruzar_zonas_hidrogeologicas_supabase(
            gdf_poligono=gdf_poligono,
            gwp_grid=gwp,
            valid_mask=vm,
            bbox_wgs84=bbox,
            pixel_size_m=px_m,
        ),
        "mapas_png": mapas,
    }


def _renderizar_mapas_humedales_y_acuiferos(
    hidro: Dict[str, Any],
    hand_m: np.ndarray,
    mask_hum_alta: np.ndarray,
    mask_cripto: np.ndarray,
    gwp: np.ndarray,
    mask_lin: np.ndarray,
    manantiales: List[Dict[str, Any]],
    bbox_wgs84: Tuple[float, float, float, float],
    target_max_dim: int = 620,
) -> Dict[str, bytes]:
    """Genera 2 mapas HD RGB (`mapa_humedales_hand`, `mapa_acuiferos_gwp`) y 2 overlays RGBA transparentes."""
    h, w = hidro["shape"]
    vm = hidro["valid_mask"]
    hs_u8 = hidro["hillshade_u8"]
    st_mask = hidro["stream_mask"]

    scale = max(1.0, float(target_max_dim) / float(max(h, w, 1)))
    out_w = max(w, int(round(w * scale)))
    out_h = max(h, int(round(h * scale)))

    borde = vm ^ morphology.binary_erosion(vm, morphology.disk(1))
    b_hi = np.asarray(Image.fromarray((borde.astype(np.uint8) * 255)).resize((out_w, out_h), Image.NEAREST)) > 127
    vm_hi = np.asarray(Image.fromarray((vm.astype(np.uint8) * 255)).resize((out_w, out_h), Image.NEAREST)) > 127
    st_hi = np.asarray(Image.fromarray((st_mask.astype(np.uint8) * 255)).resize((out_w, out_h), Image.NEAREST)) > 127
    lin_hi = np.asarray(Image.fromarray((mask_lin.astype(np.uint8) * 255)).resize((out_w, out_h), Image.NEAREST)) > 127
    ha_hi = np.asarray(Image.fromarray((mask_hum_alta.astype(np.uint8) * 255)).resize((out_w, out_h), Image.NEAREST)) > 127
    cr_hi = np.asarray(Image.fromarray((mask_cripto.astype(np.uint8) * 255)).resize((out_w, out_h), Image.NEAREST)) > 127

    hs_hi = np.asarray(Image.fromarray(hs_u8).resize((out_w, out_h), Image.BILINEAR), dtype=np.float32)

    # --- MAPA A: HAND + HUMEDALES Y CRIPTOHUMEDALES ---
    hand_clip = np.where(vm, np.clip(np.nan_to_num(hand_m, nan=50.0) / 30.0, 0.0, 1.0), 1.0)
    hand_hi = np.asarray(Image.fromarray((hand_clip * 255.0).astype(np.uint8)).resize((out_w, out_h), Image.BILINEAR), dtype=np.float32) / 255.0

    # Paleta suave HAND: verde agua claro (bajo) -> crema/gris (alto) mezclado con hillshade
    arr_h = np.full((out_h, out_w, 3), 248.0, dtype=np.float32)
    r_hand = 190.0 + 58.0 * hand_hi
    g_hand = 235.0 + 10.0 * hand_hi
    b_hand = 232.0 + 10.0 * hand_hi
    arr_h[:, :, 0] = np.where(vm_hi, 0.76 * r_hand + 0.24 * hs_hi, 248.0)
    arr_h[:, :, 1] = np.where(vm_hi, 0.76 * g_hand + 0.24 * hs_hi, 250.0)
    arr_h[:, :, 2] = np.where(vm_hi, 0.76 * b_hand + 0.24 * hs_hi, 252.0)

    # Criptohumedales (verde esmeralda translúcido) y Humedales alta prob. (azul profundo / turquesa)
    arr_h[cr_hi] = 0.25 * arr_h[cr_hi] + 0.75 * np.array([16, 185, 129])
    arr_h[ha_hi] = 0.18 * arr_h[ha_hi] + 0.82 * np.array([2, 132, 199])
    arr_h[st_hi] = np.array([12, 74, 110])
    arr_h[b_hi] = np.array([15, 118, 110])
    img_hum = Image.fromarray(np.clip(arr_h, 0, 255).astype(np.uint8))

    # Overlay RGBA transparente de Humedales para Folium
    ov_hum = np.zeros((out_h, out_w, 4), dtype=np.uint8)
    ov_hum[cr_hi] = [16, 185, 129, 175]
    ov_hum[ha_hi] = [2, 132, 199, 215]
    ov_hum[st_hi] = [12, 74, 110, 225]
    img_ov_hum = Image.fromarray(ov_hum, mode="RGBA")

    # --- MAPA B: POTENCIAL DE ACUÍFEROS (GWP 0–100) + LINEAMIENTOS + MANANTIALES ---
    gwp_u8 = np.where(vm, np.clip(np.nan_to_num(gwp, nan=0.0) / 100.0 * 255.0, 0, 255), 0).astype(np.uint8)
    gwp_hi = np.asarray(Image.fromarray(gwp_u8).resize((out_w, out_h), Image.BILINEAR), dtype=np.float32) / 255.0 * 100.0

    # Rampa cromática GWP: Bajo (<38) arena cálida -> Moderado (38-55) amarillo-verde -> Alto (55-72) turquesa -> Muy Alto (>=72) azul índigo profundo
    col_g = np.full((out_h, out_w, 3), 248.0, dtype=np.float32)
    m_bajo = vm_hi & (gwp_hi < 38.0)
    m_mod = vm_hi & (gwp_hi >= 38.0) & (gwp_hi < 55.0)
    m_alt = vm_hi & (gwp_hi >= 55.0) & (gwp_hi < 72.0)
    m_muy = vm_hi & (gwp_hi >= 72.0)

    col_g[m_bajo] = [231, 218, 198]
    col_g[m_mod] = [163, 217, 165]
    col_g[m_alt] = [14, 165, 233]
    col_g[m_muy] = [29, 78, 216]

    for ch in range(3):
        col_g[:, :, ch] = np.where(vm_hi, 0.78 * col_g[:, :, ch] + 0.22 * hs_hi, 248.0)

    # Superponer lineamientos estructurales en sepia oscuro
    col_g[lin_hi] = 0.40 * col_g[lin_hi] + 0.60 * np.array([120, 53, 15])
    col_g[b_hi] = np.array([15, 23, 42])
    img_gwp = Image.fromarray(np.clip(col_g, 0, 255).astype(np.uint8))

    # Dibujar puntos candidatos de descarga / manantiales sobre el mapa GWP
    dr_g = ImageDraw.Draw(img_gwp)
    for m_pt in manantiales:
        px_m, py_m = fhr._lonlat_a_px(m_pt["lon"], m_pt["lat"], bbox_wgs84, out_w, out_h)
        r_dot = max(4.0, min(out_w, out_h) / 95.0)
        dr_g.ellipse([(px_m - r_dot - 1, py_m - r_dot - 1), (px_m + r_dot + 1, py_m + r_dot + 1)], fill=(15, 23, 42))
        dr_g.ellipse([(px_m - r_dot, py_m - r_dot), (px_m + r_dot, py_m + r_dot)], fill=(250, 204, 21))

    # Overlay RGBA transparente de Potencial Acuífero GWP para Folium
    ov_gwp = np.zeros((out_h, out_w, 4), dtype=np.uint8)
    ov_gwp[m_mod] = [134, 239, 172, 115]
    ov_gwp[m_alt] = [14, 165, 233, 165]
    ov_gwp[m_muy] = [29, 78, 216, 205]
    ov_gwp[lin_hi] = [120, 53, 15, 195]
    img_ov_gwp = Image.fromarray(ov_gwp, mode="RGBA")

    def _to_png(im: Image.Image) -> bytes:
        b = io.BytesIO()
        im.save(b, format="PNG", optimize=True)
        return b.getvalue()

    return {
        "mapa_humedales_hand": _to_png(img_hum),
        "mapa_acuiferos_gwp": _to_png(img_gwp),
        "overlay_humedales_rgba": _to_png(img_ov_hum),
        "overlay_acuiferos_rgba": _to_png(img_ov_gwp),
    }


# ==============================================================================
# 3. VISOR FOLIUM INTERACTIVO + RECETA GEE SATELITAL + DIAGNÓSTICO + EXPORTS
# ==============================================================================
def construir_mapa_subterraneo_folium(
    res_gw: Dict[str, Any],
    gdf_poligono: Any = None,
    en_medellin: bool = False,
) -> Any:
    """Construye visor Folium en Pantalla Completa para Humedales (HAND+TWI), GWP y Manantiales."""
    import folium
    from folium import plugins

    bbox = res_gw["bbox_wgs84"]
    lon_min, lat_min, lon_max, lat_max = bbox
    lat_c, lon_c = 0.5 * (lat_min + lat_max), 0.5 * (lon_min + lon_max)

    m = folium.Map(location=[lat_c, lon_c], zoom_start=13, tiles=None, control_scale=True, prefer_canvas=True)
    folium.TileLayer(
        tiles="https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
        attr="Esri World Imagery", name="🛰️ Satelital (Esri)", overlay=False, control=True, show=True, max_zoom=19,
    ).add_to(m)
    folium.TileLayer(
        tiles="https://tile.opentopomap.org/{z}/{x}/{y}.png",
        attr="© OpenTopoMap", name="⛰️ Topográfico (OpenTopoMap)", overlay=False, control=True, show=False, max_zoom=17,
    ).add_to(m)
    folium.TileLayer(tiles="OpenStreetMap", name="🗺️ OpenStreetMap", overlay=False, control=True, show=False).add_to(m)

    if en_medellin:
        try:
            from modules import fractal_map_viewer as fmv
            l_o = fmv._resolver_nombre_capa_wms(fmv.WMS_MEDELLIN_ORTOFOTO_2024, "Ortofoto_Medellin_2024")
            folium.WmsTileLayer(
                url=fmv.WMS_MEDELLIN_ORTOFOTO_2024, name="📸 Ortofoto Medellín 2024 (10 cm)",
                layers=l_o, fmt="image/png", transparent=False, version="1.3.0",
                attr="Alcaldía de Medellín", overlay=False, control=True, show=False,
            ).add_to(m)
        except Exception:
            pass

    if gdf_poligono is not None and not getattr(gdf_poligono, "empty", True):
        try:
            z = gdf_poligono.copy()
            if z.crs is None:
                z = z.set_crs(epsg=4326)
            elif z.crs.to_epsg() != 4326:
                z = z.to_crs("+proj=longlat +datum=WGS84 +no_defs")
            fg_p = folium.FeatureGroup(name=f"🔷 Polígono ({res_gw['nombre_territorio']})", show=True)
            folium.GeoJson(
                data=json.loads(z[["geometry"]].to_json()),
                style_function=lambda _: {"color": "#14b8a6", "weight": 2.6, "fillOpacity": 0.03, "dashArray": "6,4"},
            ).add_to(fg_p)
            fg_p.add_to(m)
        except Exception:
            pass

    mp = res_gw.get("mapas_png") or {}
    if mp.get("overlay_acuiferos_rgba"):
        folium.raster_layers.ImageOverlay(
            image="data:image/png;base64," + _b64_png(mp["overlay_acuiferos_rgba"]),
            bounds=[[lat_min, lon_min], [lat_max, lon_max]],
            opacity=0.78,
            name="🪨 Potencial Acuíferos GWP + Lineamientos (Raster)",
            overlay=True, control=True, show=True,
        ).add_to(m)

    if mp.get("overlay_humedales_rgba"):
        folium.raster_layers.ImageOverlay(
            image="data:image/png;base64," + _b64_png(mp["overlay_humedales_rgba"]),
            bounds=[[lat_min, lon_min], [lat_max, lon_max]],
            opacity=0.84,
            name="💧 Humedales y Criptohumedales HAND+TWI (Raster)",
            overlay=True, control=True, show=True,
        ).add_to(m)

    gj_h = res_gw.get("geojson_humedales") or {}
    if gj_h.get("features"):
        fg_h = folium.FeatureGroup(name=f"🌿 Polígonos Humedales HAND+TWI ({len(gj_h['features'])})", show=False)
        folium.GeoJson(
            data=gj_h,
            style_function=lambda _: {"color": "#0369a1", "weight": 1.6, "fillColor": "#0ea5e9", "fillOpacity": 0.42},
            tooltip=folium.GeoJsonTooltip(fields=["zona_id", "area_ha"], aliases=["Humedal #", "Área (ha):"]),
        ).add_to(fg_h)
        fg_h.add_to(m)

    gj_r = res_gw.get("geojson_recarga_acuiferos") or {}
    if gj_r.get("features"):
        fg_r = folium.FeatureGroup(name=f"🔵 Zonas Prioritarias Recarga Acuífera ({len(gj_r['features'])})", show=False)
        folium.GeoJson(
            data=gj_r,
            style_function=lambda _: {"color": "#1d4ed8", "weight": 1.6, "fillColor": "#3b82f6", "fillOpacity": 0.35},
            tooltip=folium.GeoJsonTooltip(fields=["zona_id", "area_ha"], aliases=["Zona Recarga #", "Área (ha):"]),
        ).add_to(fg_r)
        fg_r.add_to(m)

    mans = res_gw.get("manantiales") or []
    if mans:
        fg_m = folium.FeatureGroup(name=f"✨ Puntos Candidatos Descarga / Manantiales ({len(mans)})", show=True)
        for pt in mans:
            folium.CircleMarker(
                location=[pt["lat"], pt["lon"]],
                radius=6,
                color="#0f172a",
                weight=1.5,
                fill=True,
                fill_color="#facc15",
                fill_opacity=0.95,
                tooltip=(
                    f"✨ Manantial / Descarga #{pt['id']} · GWP={pt['gwp_score']}/100 · "
                    f"Z={pt['z_msnm']} m · HAND={pt['hand_m']} m · TWI={pt['twi']}"
                ),
            ).add_to(fg_m)
        fg_m.add_to(m)

    zh_info = res_gw.get("zonas_hidrogeologicas") or {}
    gj_zh = zh_info.get("geojson_zh") or {}
    if gj_zh.get("features"):
        _col_pot_zh = {
            "muy alto": "#1d4ed8",
            "alto": "#0284c7",
            "moderado": "#10b981",
            "medio": "#10b981",
            "bajo": "#d97706",
            "muy bajo": "#9ca3af",
        }
        fg_zh = folium.FeatureGroup(
            name=f"🪨 Zonas Hidrogeológicas Supabase ({len(gj_zh['features'])} · {zh_info.get('pct_cobertura', 0):.0f}%)",
            show=False,
        )
        folium.GeoJson(
            data=gj_zh,
            style_function=lambda ft: {
                "color": "#0f172a",
                "weight": 0.85,
                "fillColor": _col_pot_zh.get(str((ft.get("properties") or {}).get("potencial", "")).strip().lower(), "#64748b"),
                "fillOpacity": 0.48,
            },
            tooltip=folium.GeoJsonTooltip(
                fields=["sigla", "unidad_geo", "potencial"],
                aliases=["Sigla:", "Unidad Geológica:", "Potencial Hidrogeológico:"],
            ),
        ).add_to(fg_zh)
        fg_zh.add_to(m)

    try:
        from modules import fractal_wms_legend as fwl
    except ImportError:
        import fractal_wms_legend as fwl

    fwl.agregar_capas_sgc_wms_a_mapa(m, incluir_mov_masa=False, opacidad_geo=0.62)

    plugins.Fullscreen(position="topleft", title="Pantalla Completa", title_cancel="Salir", force_separate_button=True).add_to(m)
    plugins.MeasureControl(position="topleft", primary_length_unit="meters", secondary_length_unit="kilometers", primary_area_unit="hectares").add_to(m)
    plugins.MousePosition(position="bottomright", separator=" , ", prefix="WGS84:", num_digits=5).add_to(m)
    folium.LayerControl(collapsed=False, position="topright").add_to(m)
    m.fit_bounds([[lat_min, lon_min], [lat_max, lon_max]], padding=(14, 14))

    # Leyenda Cartográfica Dinámica y Plegable (Convenciones por Capa)
    secciones_leg = [
        {
            "titulo": "💧 Humedales y Criptohumedales (HAND+TWI)",
            "match": "Humedales",
            "visible_inicial": True,
            "items": [
                {"color": "#0284c7", "borde": "#0369a1", "forma": "box", "label": "Humedal Alta Probabilidad (HAND bajo + TWI)"},
                {"color": "#10b981", "borde": "#047857", "forma": "box", "label": "Criptohumedal / Zona Riparia Saturada"},
                {"color": "#0c4a6e", "forma": "line", "label": "Red de Drenaje Natural D8"},
            ],
        },
        {
            "titulo": "🪨 Acuíferos GWP Dual (Poroso Aluvial + Fracturado)",
            "match": "Acuíferos",
            "visible_inicial": True,
            "items": [
                {"color": "#1d4ed8", "borde": "#1e3a8a", "forma": "box", "label": "Recarga Muy Alta (GWP ≥ 72)"},
                {"color": "#0ea5e9", "borde": "#0369a1", "forma": "box", "label": "Recarga Alta (GWP 55 – 72)"},
                {"color": "#86efac", "borde": "#15803d", "forma": "box", "label": "Recarga Moderada (GWP 38 – 55)"},
                {"color": "#78350f", "forma": "line", "label": "Lineamientos / Fracturas DEM"},
            ],
        },
        {
            "titulo": "✨ Descargas Subterráneas",
            "match": "Manantiales",
            "visible_inicial": bool(mans),
            "items": [
                {"color": "#facc15", "borde": "#0f172a", "forma": "circle", "label": "Manantial / Descarga Candidata (pie de ladera)"},
            ],
        },
        {
            "titulo": "🪨 Zonas Hidrogeológicas (Supabase)",
            "match": "Zonas Hidrogeológicas",
            "visible_inicial": False,
            "items": [
                {"color": "#1d4ed8", "borde": "#0f172a", "forma": "box", "label": "Potencial Muy Alto (Aluviones / Terrazas)"},
                {"color": "#0284c7", "borde": "#0f172a", "forma": "box", "label": "Potencial Alto"},
                {"color": "#10b981", "borde": "#0f172a", "forma": "box", "label": "Potencial Medio / Moderado"},
                {"color": "#d97706", "borde": "#0f172a", "forma": "box", "label": "Potencial Bajo (Roca consolidada)"},
            ],
        },
        {
            "titulo": "🗺️ Geología Oficial SGC (WMS)",
            "match": "SGC",
            "visible_inicial": False,
            "items": [
                {"color": "#f59e0b", "borde": "#78350f", "forma": "box", "label": "Tramas SGC: (+) Plutónica · (v) Volcánica · (x) Metamórfica"},
                {"color": "#dc2626", "forma": "line", "label": "Fallas y Contactos Geológicos SGC"},
            ],
        },
    ]
    fwl.agregar_leyenda_dinamica_folium(
        m,
        titulo="Convenciones — Hidro-Subterráneo",
        subtitulo=f"{res_gw.get('nombre_territorio', '')} · Se actualiza al activar/desactivar capas",
        secciones=secciones_leg,
    )
    return m


def generar_receta_gee_humedales_acuiferos(nombre_territorio: str, bbox_wgs84: Tuple[float, float, float, float]) -> str:
    """Receta GEE lista para validar humedales bajo dosel (Sentinel-1) y recarga/estiaje (MNDWI + NDMI El Niño)."""
    lon0, lat0, lon1, lat1 = [round(float(v), 5) for v in bbox_wgs84]
    slug_g = re.sub(r"[^A-Za-z0-9]", "_", str(nombre_territorio))[:24]
    return (
        f"// Validación Satelital GEE (Fase 7D) — Humedales y Descarga Subterránea: {nombre_territorio}\n"
        f"// Cruza MNDWI (agua libre) + NDMI en época seca / El Niño (humedad persistente) + Radar Sentinel-1 VV/VH\n"
        f"var roi = ee.Geometry.Rectangle([{lon0}, {lat0}, {lon1}, {lat1}]);\n"
        f"var s2 = ee.ImageCollection('COPERNICUS/S2_SR_HARMONIZED')\n"
        f"  .filterBounds(roi).filterDate('2023-12-01', '2024-04-30') // Estiaje / El Niño\n"
        f"  .filter(ee.Filter.lt('CLOUDY_PIXEL_PERCENTAGE', 25)).median().clip(roi);\n"
        f"var mndwi = s2.normalizedDifference(['B3', 'B11']).rename('MNDWI');\n"
        f"var ndmi  = s2.normalizedDifference(['B8', 'B11']).rename('NDMI_Estiaje');\n"
        f"var s1 = ee.ImageCollection('COPERNICUS/S1_GRD')\n"
        f"  .filterBounds(roi).filterDate('2024-01-01', '2024-12-31')\n"
        f"  .filter(ee.Filter.eq('instrumentMode', 'IW')).select(['VV', 'VH']).median().clip(roi);\n"
        f"var humedales_sat = mndwi.gt(0.05).or(ndmi.gt(0.32).and(s1.select('VV').lt(-11.5)));\n"
        f"Map.centerObject(roi, 12);\n"
        f"Map.addLayer(ndmi, {{min: -0.2, max: 0.55, palette: ['#d97706','#fef08a','#10b981','#0284c7']}}, 'NDMI Estiaje (Descarga/Humedad)');\n"
        f"Map.addLayer(humedales_sat.selfMask(), {{palette: ['#0369a1']}}, 'Humedales / Criptohumedales Satelitales {slug_g}');\n"
    )


def construir_caja_diagnostico_subterraneo_html(res_gw: Dict[str, Any]) -> str:
    """Genera una caja ejecutiva de interpretación hidrogeológica y recomendación de conservación."""
    nom = _esc(res_gw["nombre_territorio"])
    sh = res_gw["stats_hand_humedales"]
    sg = res_gw["stats_acuiferos_gwp"]

    gwp_m = float(sg["gwp_medio"])
    cat_gwp = "Muy Alto" if gwp_m >= 68 else ("Alto" if gwp_m >= 55 else ("Moderado" if gwp_m >= 40 else "Limitado"))
    col_b = "#1d4ed8" if gwp_m >= 55 else ("#0f766e" if gwp_m >= 40 else "#b45309")

    facs_ord = sorted((sg.get("factores_medios_0_100") or {}).items(), key=lambda kv: float(kv[1]), reverse=True)
    top_f = f"<b>{_esc(facs_ord[0][0])}</b> ({facs_ord[0][1]:.1f}/100)" if facs_ord else "lineamientos y relieve"

    if sh["pct_humedal_total"] >= 8.0:
        lec_hum = (
            f"Huella hídrica superficial/riparias sobresaliente (<b>{sh['pct_humedal_total']:.1f}%</b> · "
            f"<b>{sh['area_humedal_total_ha']:,.1f} ha</b>: {sh['area_humedal_alta_ha']:,.1f} ha humedales de alta probabilidad + "
            f"{sh['area_criptohumedal_ha']:,.1f} ha criptohumedales/suelos saturados; HAND mediano = {sh['hand_mediana_m']} m)."
        )
    else:
        lec_hum = (
            f"Se delimitan <b>{sh['area_humedal_total_ha']:,.1f} ha</b> ({sh['pct_humedal_total']:.1f}%) de humedales y zonas riparias saturadas "
            f"({sh['area_humedal_alta_ha']:,.1f} ha alta prob. + {sh['area_criptohumedal_ha']:,.1f} ha criptohumedales) "
            f"distribuidas en <b>{sh['n_parches_humedal']:,} parches</b> (D<sub>2D</sub>={sh['d2d_humedales'] or 'N/D'})."
        )

    lec_rec = (
        f"Potencial hidrogeológico medio <b>{gwp_m:.1f}/100 ({cat_gwp})</b> (P90: {sg['gwp_p90']:.1f}/100), impulsado por {top_f}. "
        f"Se identifican <b>{sg['area_recarga_prioritaria_ha']:,.1f} ha ({sg['pct_recarga_prioritaria']:.1f}%)</b> de zonas prioritarias "
        f"de recarga acuífera y <b>{sg['n_manantiales_candidatos']} puntos candidatos de descarga / manantiales</b> en convergencias estructurales."
    )

    accion = (
        "Priorizar acuerdos de <b>PSA / compra de predios</b> y restauración de bosques en las zonas de recarga GWP ≥ 65 "
        "(especialmente sobre intersecciones de lineamientos), proteger los polígonos de humedales HAND+TWI de rellenos/drenajes "
        "y contrastar los manantiales candidatos con la receta <b>GEE (NDMI en estiaje + Sentinel-1)</b> y la capa litológica del SGC (Fase 7C)."
    )

    return (
        f'<div style="border:1px solid #cbd5e1;border-left:5px solid {col_b};border-radius:10px;'
        f'padding:11px 15px;background:#f8fafc;margin:8px 0 14px 0;">'
        f'<div style="font-weight:700;font-size:0.90rem;color:#0f172a;margin-bottom:5px;">'
        f'🧠 Diagnóstico Hidro-Subterráneo (HAND + TWI + Acuíferos GWP) — {nom}</div>'
        f'<ul style="margin:0;padding-left:18px;font-size:0.82rem;color:#334155;line-height:1.54;">'
        f'<li><b>💧 Humedales y Criptohumedales (HAND + TWI):</b> {lec_hum}</li>'
        f'<li><b>🪨 Potencial de Acuíferos y Recarga (GWP + Lineamientos):</b> {lec_rec}</li>'
        f'<li><b>🌈 Conexión con Portafolio Arcoíris / Gestión:</b> {accion}</li>'
        f'</ul></div>'
    )


def exportar_subterraneo_excel_bytes(res_gw: Dict[str, Any]) -> bytes:
    """Exporta resumen HAND+Humedales, factores GWP y tabla de manantiales candidatos a Excel (.xlsx)."""
    import openpyxl
    from openpyxl.styles import Font, PatternFill

    wb = openpyxl.Workbook()
    fill_hdr = PatternFill(start_color="0F766E", end_color="0F766E", fill_type="solid")
    font_hdr = Font(color="FFFFFF", bold=True, size=10)

    ws1 = wb.active
    ws1.title = "Resumen_Humedales_Acuiferos"
    ws1.append(["Indicador", "Valor"])
    for i in (1, 2):
        ws1.cell(row=1, column=i).fill, ws1.cell(row=1, column=i).font = fill_hdr, font_hdr

    sh = res_gw["stats_hand_humedales"]
    sg = res_gw["stats_acuiferos_gwp"]
    for k, v in [
        ("Territorio", res_gw["nombre_territorio"]),
        ("Área total evaluada (ha)", res_gw["area_total_ha"]),
        ("Resolución de píxel (m)", res_gw["pixel_size_m"]),
        ("HAND mediano (m)", sh["hand_mediana_m"]),
        ("Humedales Alta Probabilidad (ha)", sh["area_humedal_alta_ha"]),
        ("Humedales Alta Probabilidad (%)", sh["pct_humedal_alta"]),
        ("Criptohumedales / Zonas Riparias Saturadas (ha)", sh["area_criptohumedal_ha"]),
        ("Huella Total Humedales HAND+TWI (ha)", sh["area_humedal_total_ha"]),
        ("Huella Total Humedales (%)", sh["pct_humedal_total"]),
        ("D2D Fractal de Humedales", sh["d2d_humedales"]),
        ("Lacunaridad de Humedales", sh["lacunaridad_humedales"]),
        ("Índice GWP Medio (0-100)", sg["gwp_medio"]),
        ("Índice GWP P90 (0-100)", sg["gwp_p90"]),
        ("Zonas Prioritarias de Recarga Acuífera (ha)", sg["area_recarga_prioritaria_ha"]),
        ("Zonas Prioritarias de Recarga (%)", sg["pct_recarga_prioritaria"]),
        ("Puntos Candidatos Descarga / Manantiales", sg["n_manantiales_candidatos"]),
    ]:
        ws1.append([k, v])
    ws1.column_dimensions["A"].width = 44
    ws1.column_dimensions["B"].width = 24

    ws2 = wb.create_sheet("Manantiales_Candidatos")
    mans = res_gw.get("manantiales") or []
    cols_m = ["id", "lat", "lon", "z_msnm", "hand_m", "twi", "gwp_score", "area_influencia_ha"]
    ws2.append(cols_m)
    for i in range(1, len(cols_m) + 1):
        ws2.cell(row=1, column=i).fill, ws2.cell(row=1, column=i).font = fill_hdr, font_hdr
    for pt in mans:
        ws2.append([pt.get(c) for c in cols_m])
    ws2.freeze_panes = "A2"

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ==============================================================================
# 4. INTERFAZ STREAMLIT INTEGRADA (FASE 7D — LAZY IMPORT PARA CERO ACOPLAMIENTO)
# ==============================================================================
def render_humedales_y_acuiferos_ui(
    nombre_territorio: str,
    gdf_aleph: Any,
    path_dem: Optional[str] = None,
    path_cov: Optional[str] = None,
) -> None:
    """Renderiza la pestaña 💧 Humedales y Acuíferos (Fase 7D) dentro de la Biblioteca de Alejandría."""
    import plotly.graph_objects as go
    import streamlit as st

    st.markdown("#### 💧 Humedales (`HAND + TWI`) y Potencial de Acuíferos / Recarga Hídrica (`GWP` + Lineamientos)")
    st.caption(
        "Calcula la **Altura sobre el Drenaje más Cercano (`HAND`)** sobre el árbol D8 para delimitar **humedales y "
        "criptohumedales riparios**, y combina **densidad e intersección de lineamientos estructurales**, inverso de "
        "densidad de drenaje ($1/D_d$), pendiente, $TWI$ y cobertura `Cob2026` para cartografiar **zonas prioritarias "
        "de recarga acuífera** y **manantiales candidatos**."
    )

    gdf_act = (
        gdf_aleph
        if (gdf_aleph is not None and not getattr(gdf_aleph, "empty", True))
        else st.session_state.get("aleph_poligono")
    )
    if gdf_act is None or getattr(gdf_act, "empty", True):
        st.info("Selecciona una cuenca, municipio, vereda o barrio en **El Aleph** para ejecutar el análisis hidro-subterráneo.")
        return

    c1, c2, c3, c4, c5 = st.columns([0.95, 0.95, 0.90, 0.85, 1.15], vertical_alignment="bottom")
    u_hand = c1.slider(
        "Umbral HAND humedal (m):",
        min_value=1.0, max_value=8.0, value=2.5, step=0.5,
        key="f7d_u_hand",
        help="Altura vertical máxima (m) sobre el cauce más cercano para delimitar humedales de alta probabilidad (criptohumedales usan hasta 2× este umbral).",
    )
    u_pend = c2.slider(
        "Pendiente máx. humedal (%):",
        min_value=2.0, max_value=14.0, value=6.0, step=0.5,
        key="f7d_u_pend",
        help="Pendiente máxima aceptada para humedales y planicies saturadas (en altiplanos andinos 5–8% captura humedales de fondo de valle).",
    )
    u_gwp = c3.slider(
        "Umbral Recarga GWP:",
        min_value=50, max_value=80, value=65, step=5,
        key="f7d_u_gwp",
        help="Puntaje mínimo (0–100) del Índice de Potencial Acuífero para delimitar las zonas prioritarias de recarga hídrica.",
    )
    res_px = c4.selectbox(
        "Resolución:",
        options=[256, 384, 448, 512, 768],
        index=2,
        key="f7d_res_px",
        help="448–512 px para cuencas locales/municipios; 768 px para territorios extensos.",
    )
    btn_run = c5.button(
        f"🚀 Analizar Humedales y Acuíferos",
        type="primary",
        key="f7d_btn_run",
        width="stretch",
        help="Ejecuta HAND exacto sobre D8, TWI, densidad de lineamientos estructurales, Índice GWP (0–100) y detección de manantiales candidatos.",
    )

    ck = f"f7d_res_{nombre_territorio}"
    if btn_run:
        with st.spinner(f"Calculando HAND exacto, Humedales, Potencial de Acuíferos GWP y manantiales para {nombre_territorio}..."):
            try:
                from modules import fractal_library_ui as flib_ui_mod
                p_dem_eff, p_cov_eff = flib_ui_mod._resolver_rasters_biblioteca(
                    path_dem=path_dem, path_cov=path_cov, necesita_dem=True, necesita_cov=True
                )
            except Exception:
                ras = fai.localizar_rasters_sihcli(path_cov_hint=path_cov, path_dem_hint=path_dem, session_state=dict(st.session_state))
                p_dem_eff, p_cov_eff = ras.get("path_dem"), ras.get("path_cov")

            if not p_dem_eff or not os.path.isfile(p_dem_eff):
                st.error("No se encontró el DEM local ni en Smart Cache para ejecutar el análisis HAND + GWP.")
            else:
                try:
                    res_gw = analizar_humedales_y_acuiferos(
                        gdf_poligono=gdf_act,
                        nombre_territorio=nombre_territorio,
                        path_dem=p_dem_eff,
                        path_cov=p_cov_eff,
                        max_dim=int(res_px),
                        umbral_hand_humedal_m=float(u_hand),
                        umbral_pend_humedal_pct=float(u_pend),
                        umbral_gwp_alto=float(u_gwp),
                    )
                    st.session_state[ck] = res_gw
                    # 🔗 PUENTE SBN/PSA: PUBLICAR FASE 7D
                    try:
                        from modules.fractal_sbn_bridge import publicar_en_puente_7d as _pub_7d
                        _pub_7d(st.session_state, res_gw, nombre_territorio)
                    except Exception:
                        pass
                except Exception as exc:
                    st.error(f"Error durante el análisis hidro-subterráneo: {exc}")

    res_gw = st.session_state.get(ck)
    if not res_gw:
        st.info(
            f"Territorio listo: **{nombre_territorio}**. Pulsa **🚀 Analizar Humedales y Acuíferos** para calcular "
            "HAND + TWI, delimitar humedales/criptohumedales y cartografiar el Potencial de Acuíferos (GWP) con lineamientos."
        )
        return

    sh = res_gw["stats_hand_humedales"]
    sg = res_gw["stats_acuiferos_gwp"]
    slug = "".join(ch if ch.isalnum() else "_" for ch in str(nombre_territorio)).strip("_")[:28] or "Cuenca"

    # KPIs principales
    k1, k2, k3, k4, k5, k6 = st.columns(6)
    k1.metric("📏 HAND Mediano", f"{sh['hand_mediana_m']:.1f} m", f"P10: {sh['hand_p10_m']:.1f} m", help="Altura vertical mediana sobre el drenaje más cercano (m). P10 indica el grado de cercanía topográfica al nivel freático ripario.")
    k2.metric("💧 Humedales Alta Prob.", f"{sh['area_humedal_alta_ha']:,.1f} ha", f"{sh['pct_humedal_alta']:.1f}% del área", help=f"Zonas llanas con HAND ≤ {sh['umbral_hand_m']} m, TWI alto y pendiente ≤ {sh['umbral_pend_pct']}% (+ agua Cob2026).")
    k3.metric("🌿 Criptohumedales", f"{sh['area_criptohumedal_ha']:,.1f} ha", f"{sh['pct_criptohumedal']:.1f}% · {sh['n_parches_humedal']} parches", help="Suelos hidromórficos, turberas y terrazas riparias saturadas contiguas a la red de drenaje.")
    k4.metric("🪨 GWP Acuíferos Medio", f"{sg['gwp_medio']:.1f} / 100", f"P90: {sg['gwp_p90']:.1f}", help="Índice AHP de Potencial Hidrogeológico (0–100) ponderando lineamientos estructurales, 1/Dd, pendiente inversa, TWI y Cob2026.")
    k5.metric("🔵 Recarga Prioritaria", f"{sg['area_recarga_prioritaria_ha']:,.1f} ha", f"{sg['pct_recarga_prioritaria']:.1f}% (GWP ≥ {int(sg['umbral_gwp_alto'])})", help="Superficie de mayor potencial de infiltración profunda y recarga de acuíferos prioritaria para PSA y conservación.")
    k6.metric("✨ Manantiales Cand.", f"{sg['n_manantiales_candidatos']}", "Descargas / fracturas", help="Puntos candidatos de descarga subterránea o nacimientos en intersección de lineamientos + cambio de pendiente + TWI alto.")

    # Caja de Diagnóstico Hidro-Subterráneo
    st.markdown(construir_caja_diagnostico_subterraneo_html(res_gw), unsafe_allow_html=True)

    # Panel Comparativo 2 columnas compacto (320 px) con modal HD Pantalla Completa + descarga PNG
    mp = res_gw["mapas_png"]

    def _modal_7d(titulo_m: str, png_b: bytes, ley_m: str) -> None:
        if hasattr(st, "dialog"):
            @st.dialog(titulo_m, width="large")
            def _dlg_7d() -> None:
                st.image(png_b, width="stretch")
                st.markdown(ley_m, unsafe_allow_html=True)
            _dlg_7d()

    m_col1, m_col2 = st.columns(2)
    ley_hum = (
        '<b style="color:#0284c7;">Azul:</b> Humedales Alta Probabilidad (HAND + TWI) · '
        '<b style="color:#10b981;">Verde Esmeralda:</b> Criptohumedales / Zonas Riparias Saturadas · '
        f'<b style="color:#0c4a6e;">Azul Oscuro:</b> Red D8. Huella total: <b>{sh["area_humedal_total_ha"]:,.1f} ha ({sh["pct_humedal_total"]:.1f}%)</b> · '
        f'D₂D = <b>{sh["d2d_humedales"] or "N/D"}</b>.'
    )
    ley_gwp = (
        '<b style="color:#1d4ed8;">Azul Índigo (≥72):</b> Recarga Muy Alta · '
        '<b style="color:#0ea5e9;">Cian (55–72):</b> Alta · <b style="color:#16a34a;">Verde (38–55):</b> Moderada · '
        '<b style="color:#78350f;">Sepia:</b> Lineamientos · <b style="color:#ca8a04;">Puntos Amarillos:</b> '
        f'<b>{sg["n_manantiales_candidatos"]}</b> manantiales candidatos.'
    )

    with m_col1:
        with st.container(border=True):
            st.markdown("**💧 1. Mapa HAND + Humedales y Criptohumedales**")
            st.markdown(
                f'<div style="width:100%;height:320px;display:flex;align-items:center;justify-content:center;'
                f'background:#f8fafc;border-radius:6px;overflow:hidden;margin-bottom:6px;">'
                f'<img src="data:image/png;base64,{_b64_png(mp["mapa_humedales_hand"])}" '
                f'style="max-width:100%;max-height:320px;width:auto;height:auto;object-fit:contain;display:block;" /></div>',
                unsafe_allow_html=True,
            )
            st.markdown(f'<div style="font-size:0.77rem;color:#475569;margin-bottom:8px;">{ley_hum}</div>', unsafe_allow_html=True)
            b1, b2 = st.columns([1.05, 0.95])
            if b1.button("🔍 Pantalla Completa", key=f"f7d_z_hum_{slug}", width="stretch"):
                _modal_7d(f"Humedales HAND+TWI — {nombre_territorio}", mp["mapa_humedales_hand"], ley_hum)
            b2.download_button(
                "📥 PNG HD", data=mp["mapa_humedales_hand"],
                file_name=f"Humedales_HAND_TWI_{slug}.png", mime="image/png",
                key=f"f7d_dl_hum_png_{slug}", width="stretch",
            )

    with m_col2:
        with st.container(border=True):
            st.markdown("**🪨 2. Mapa Potencial de Acuíferos (GWP 0–100) + Lineamientos**")
            st.markdown(
                f'<div style="width:100%;height:320px;display:flex;align-items:center;justify-content:center;'
                f'background:#f8fafc;border-radius:6px;overflow:hidden;margin-bottom:6px;">'
                f'<img src="data:image/png;base64,{_b64_png(mp["mapa_acuiferos_gwp"])}" '
                f'style="max-width:100%;max-height:320px;width:auto;height:auto;object-fit:contain;display:block;" /></div>',
                unsafe_allow_html=True,
            )
            st.markdown(f'<div style="font-size:0.77rem;color:#475569;margin-bottom:8px;">{ley_gwp}</div>', unsafe_allow_html=True)
            b3, b4 = st.columns([1.05, 0.95])
            if b3.button("🔍 Pantalla Completa", key=f"f7d_z_gwp_{slug}", width="stretch"):
                _modal_7d(f"Potencial Acuíferos GWP — {nombre_territorio}", mp["mapa_acuiferos_gwp"], ley_gwp)
            b4.download_button(
                "📥 PNG HD", data=mp["mapa_acuiferos_gwp"],
                file_name=f"Potencial_Acuiferos_GWP_{slug}.png", mime="image/png",
                key=f"f7d_dl_gwp_png_{slug}", width="stretch",
            )

    # Archivado 1-Clic en la Biblioteca de Alejandría (Salas 100 · HID y 400 · GEO)
    ar1, ar2, ar3, ar4 = st.columns(4)
    if ar1.button(
        "📚 Archivar en Biblioteca (100·HID + 400·GEO)",
        type="primary",
        key=f"f7d_arc_bib_{slug}",
        width="stretch",
        help="Archiva ambas láminas con su miniatura, métricas HAND/GWP y autoclasificación PostGIS en la Biblioteca de Alejandría.",
    ):
        lat_c, lon_c = res_gw["centroide_latlon"]
        gen = flib.autoclasificar_coordenada_postgis(lat_c, lon_c)
        ok1, _, s1 = flib.archivar_ejemplar_biblioteca(
            titulo=f"💧 Humedales HAND+TWI ({sh['pct_humedal_total']:.1f}%) — {nombre_territorio}",
            sala_codigo="100 · HID",
            subtipo="abanico_aluvial",
            sesion_coleccion=f"Hidro-Subterráneo 7D — {nombre_territorio[:34]}",
            nivel_unidad="Humedales HAND+TWI",
            lat=lat_c, lon=lon_c, genealogia=gen,
            metricas={"area_km2": round(sh["area_humedal_total_ha"] / 100.0, 3), "d2d_fractal": sh["d2d_humedales"], "lacunaridad": sh["lacunaridad_humedales"]},
            fuente_datos="DEM SIHCLI (HAND+TWI) + Cob2026",
            resolucion_m=res_gw["pixel_size_m"],
            png_bytes_miniatura=mp["mapa_humedales_hand"],
            observador="Motor 7D",
            notas=f"Humedales={sh['area_humedal_alta_ha']} ha · Criptohumedales={sh['area_criptohumedal_ha']} ha · HAND med={sh['hand_mediana_m']} m",
            autoclasificar_si_falta=False,
        )
        ok2, _, s2 = flib.archivar_ejemplar_biblioteca(
            titulo=f"🪨 Potencial Acuíferos GWP ({sg['gwp_medio']:.0f}/100) — {nombre_territorio}",
            sala_codigo="400 · GEO",
            subtipo="lineamientos_crestas",
            sesion_coleccion=f"Hidro-Subterráneo 7D — {nombre_territorio[:34]}",
            nivel_unidad="Acuíferos GWP",
            lat=lat_c, lon=lon_c, genealogia=gen,
            metricas={"area_km2": round(sg["area_recarga_prioritaria_ha"] / 100.0, 3)},
            fuente_datos="DEM (Lineamientos+1/Dd) + Cob2026",
            resolucion_m=res_gw["pixel_size_m"],
            png_bytes_miniatura=mp["mapa_acuiferos_gwp"],
            observador="Motor 7D",
            notas=f"GWP={sg['gwp_medio']}/100 (P90 {sg['gwp_p90']}) · Recarga prio={sg['area_recarga_prioritaria_ha']} ha · {sg['n_manantiales_candidatos']} manantiales",
            autoclasificar_si_falta=False,
        )
        try:
            from modules import fractal_library_ui as flib_ui_mod
            flib_ui_mod._cargar_catalogo_cacheado.clear()
        except Exception:
            pass
        if ok1 or ok2:
            st.success(f"✅ Archivado en Biblioteca: `100·HID → {s1}` · `400·GEO → {s2}`")

    ar2.download_button(
        "📊 Excel HAND + GWP (.xlsx)",
        data=exportar_subterraneo_excel_bytes(res_gw),
        file_name=f"Humedales_Acuiferos_{slug}.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        key=f"f7d_dl_xl_{slug}",
        width="stretch",
    )
    ar3.download_button(
        "💧 GeoJSON Humedales (QGIS)",
        data=json.dumps(res_gw["geojson_humedales"], ensure_ascii=False).encode("utf-8"),
        file_name=f"Humedales_HAND_TWI_{slug}.geojson",
        mime="application/geo+json",
        key=f"f7d_dl_gjh_{slug}",
        width="stretch",
    )
    ar4.download_button(
        "🪨 GeoJSON Recarga GWP (QGIS)",
        data=json.dumps(res_gw["geojson_recarga_acuiferos"], ensure_ascii=False).encode("utf-8"),
        file_name=f"Recarga_Acuiferos_GWP_{slug}.geojson",
        mime="application/geo+json",
        key=f"f7d_dl_gjr_{slug}",
        width="stretch",
    )

    # Gráfico de factores GWP + Tabla de Manantiales Candidatos
    fg1, fg2 = st.columns([1.15, 1.25])
    with fg1:
        facs = sg.get("factores_medios_0_100") or {}
        if facs:
            fig_f = go.Figure(data=[go.Bar(
                x=list(facs.values()),
                y=list(facs.keys()),
                orientation="h",
                marker_color=["#1d4ed8", "#b45309", "#0284c7", "#0f766e", "#0ea5e9", "#15803d"][: len(facs)],
                text=[f"{v:.1f}" for v in facs.values()],
                textposition="auto",
            )])
            fig_f.update_layout(
                title=f"Desglose de Factores Hidrogeológicos AHP (GWP Medio = {sg['gwp_medio']:.1f}/100)",
                xaxis=dict(title="Sub-índice medio (0–100)", range=[0, 106]),
                yaxis=dict(type="category"),
                height=290,
                margin=dict(l=10, r=18, t=38, b=20),
            )
            st.plotly_chart(fig_f, width="stretch")

    with fg2:
        mans = res_gw.get("manantiales") or []
        if mans:
            st.markdown("**✨ Top Puntos Candidatos de Descarga / Manantiales (verificación de campo y GEE):**")
            st.dataframe(pd.DataFrame(mans), width="stretch", hide_index=True, height=250)
        else:
            st.info("No se detectaron convergencias fuertes de manantiales con los umbrales actuales.")

    # Validación Cruzada contra `public.zonas_hidrogeologicas` (Supabase) si hay cobertura
    zh_res = res_gw.get("zonas_hidrogeologicas") or {}
    if zh_res.get("disponible"):
        st.divider()
        st.markdown(
            f"##### 🪨 Validación Cruzada: Índice GWP Modelado vs. `public.zonas_hidrogeologicas` "
            f"(Supabase · **{zh_res['pct_cobertura']:.1f}% cubierto** · {zh_res['n_poligonos']} polígonos)"
        )
        st.caption(
            "Contrasta el Índice de Potencial Acuífero modelado desde el DEM (`GWP 0–100`) contra la clasificación "
            "hidrogeológica oficial almacenada en tu tabla `public.zonas_hidrogeologicas` (`potencial` y `unidad_geo`). "
            "También puedes activar esta capa en el selector derecho del Visor Interactivo inferior."
        )
        zc1, zc2 = st.columns([1.0, 1.35])
        with zc1:
            df_vp = zh_res.get("df_validacion_potencial")
            if df_vp is not None and not df_vp.empty:
                st.markdown("**Resumen por Potencial Hidrogeológico (`potencial`):**")
                st.dataframe(df_vp, width="stretch", hide_index=True)
        with zc2:
            df_ug = zh_res.get("df_unidades_geo")
            if df_ug is not None and not df_ug.empty:
                st.markdown("**Desglose por Unidad Geológica (`sigla` · `unidad_geo`):**")
                st.dataframe(df_ug.head(15), width="stretch", hide_index=True, height=250)

    # Receta GEE de validación satelital
    with st.expander("🛰️ Receta Google Earth Engine — Validación Satelital (MNDWI + NDMI Estiaje/El Niño + Radar Sentinel-1)"):
        st.code(generar_receta_gee_humedales_acuiferos(nombre_territorio, res_gw["bbox_wgs84"]), language="javascript")

    # Visor Interactivo Folium en Pantalla Completa
    st.markdown("##### 🛰️ Visor Interactivo Hidro-Subterráneo (Humedales HAND+TWI · Acuíferos GWP · Manantiales)")
    from streamlit_folium import st_folium

    en_med = fai.poligono_en_cobertura_medellin(gdf_act)
    m_gw = construir_mapa_subterraneo_folium(res_gw, gdf_poligono=gdf_act, en_medellin=en_med)
    st.download_button(
        "🖥️ Descargar Visor Hidro-Subterráneo Pantalla Completa (.HTML)",
        data=m_gw.get_root().render().encode("utf-8"),
        file_name=f"Visor_Humedales_Acuiferos_{slug}.html",
        mime="text/html",
        key=f"f7d_dl_html_{slug}",
        help="Descarga el mapa interactivo Folium autocontenido con las capas de humedales, recarga acuífera y manantiales.",
    )
    st_folium(m_gw, width=None, height=580, returned_objects=[], key=f"f7d_folium_{slug}")


if __name__ == "__main__":
    print("Ejecutando autodiagnóstico de fractal_hydro_groundwater.py (Fase 7D — HAND + Humedales + Acuíferos GWP)...")
    h, w = 180, 220
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float64)
    valid = (((xx - w * 0.5) / (w * 0.44)) ** 2 + ((yy - h * 0.5) / (h * 0.44)) ** 2) <= 1.0
    # Valle con planicie húmeda al Oeste y laderas fracturadas al Este
    x_n = xx / float(w)
    dem_syn = (
        1500.0
        + 550.0 * (np.maximum(0.0, x_n - 0.32) ** 1.6)
        + 18.0 * np.abs(yy - h * 0.5) / (h * 0.5) * (0.15 + x_n)
        + 16.0 * np.abs(np.sin(yy / 13.0 + xx / 20.0))
    )
    bbox_t = (-75.46, 6.25, -75.41, 6.31)
    hidro = fhr.analizar_hidromorfologia_dem(dem_syn, valid, bbox_t, pixel_size_m=25.0, percentil_drenaje=93.5)
    hand_m, z_dr = calcular_hand_desde_d8(hidro["dem_fill"], hidro["valid_mask"], hidro["recv_idx"], hidro["stream_mask"])

    assert np.all(hand_m[hidro["stream_mask"]] == 0.0), "HAND sobre cauces debe ser exactamente 0.0 m"
    hv = hand_m[hidro["valid_mask"]]
    print(f"  [HAND O(N) exacto] min={hv.min():.2f} m | mediana={np.median(hv):.2f} m | P90={np.percentile(hv, 90):.2f} m | max={hv.max():.2f} m")
    assert hv.min() == 0.0 and hv.max() > 50.0

    # Probar mapas, diagnóstico, GEE y Excel usando `hidro`
    twi = hidro["twi"]
    slp = hidro["slope_pct"]
    vm = hidro["valid_mask"]
    m_ha = vm & (hand_m <= 3.0) & (twi >= np.percentile(twi[vm], 82)) & (slp <= 7.0)
    m_cr = vm & (~m_ha) & (hand_m <= 6.0) & (twi >= np.percentile(twi[vm], 76))
    gwp_syn = np.where(vm, np.clip(45.0 + 35.0 * (1.0 - x_n) + 15.0 * (hidro["mask_crestas"] | hidro["mask_escarpes"]).astype(float), 0, 100), np.nan)
    mans_syn = [{"id": 1, "lat": 6.28, "lon": -75.44, "z_msnm": 1545.0, "hand_m": 4.2, "twi": 10.4, "gwp_score": 74.5, "area_influencia_ha": 1.2}]
    mps = _renderizar_mapas_humedales_y_acuiferos(hidro, hand_m, m_ha, m_cr, gwp_syn, hidro["mask_crestas"] | hidro["mask_escarpes"], mans_syn, bbox_t, 520)
    for k_m, b_m in mps.items():
        assert len(b_m) > 800, f"Mapa vacío: {k_m}"
    print(f"  [Mapas HD + Overlays RGBA] { {k: len(v) for k, v in mps.items()} }")

    res_mock = {
        "nombre_territorio": "Q. La Honda (Test 7D)",
        "bbox_wgs84": bbox_t,
        "pixel_size_m": 25.0,
        "area_total_ha": 1850.0,
        "stats_hand_humedales": {
            "hand_mediana_m": round(float(np.median(hv)), 1), "hand_p10_m": 1.2, "hand_p90_m": 120.0,
            "umbral_hand_m": 2.5, "umbral_pend_pct": 6.0, "area_humedal_alta_ha": 64.5, "pct_humedal_alta": 3.5,
            "area_criptohumedal_ha": 112.0, "pct_criptohumedal": 6.1, "area_humedal_total_ha": 176.5, "pct_humedal_total": 9.6,
            "n_parches_humedal": 18, "d2d_humedales": 1.48, "r2_humedales": 0.985, "lacunaridad_humedales": 3.4,
        },
        "stats_acuiferos_gwp": {
            "gwp_medio": 58.4, "gwp_p90": 76.2, "umbral_gwp_alto": 65.0, "area_muy_alto_ha": 140.0, "area_alto_ha": 290.0,
            "area_recarga_prioritaria_ha": 430.0, "pct_recarga_prioritaria": 23.2, "n_manantiales_candidatos": 1,
            "factores_medios_0_100": {"Lineamientos e Intersecciones": 62.0, "Inverso Drenaje (1/Dd)": 58.0},
        },
        "manantiales": mans_syn,
    }
    box_h = construir_caja_diagnostico_subterraneo_html(res_mock)
    gee_s = generar_receta_gee_humedales_acuiferos("Q. La Honda", bbox_t)
    xl_b = exportar_subterraneo_excel_bytes(res_mock)
    assert "Diagnóstico Hidro-Subterráneo" in box_h and "NDMI_Estiaje" in gee_s and len(xl_b) > 4500
    print(f"  [Diagnóstico + GEE + Excel] Excel={len(xl_b):,} bytes | GEE={len(gee_s):,} chars OK")
    print("Autodiagnóstico Fase 7D completado con éxito.")
