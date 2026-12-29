# frontend/modules/fractal_batch_publisher.py
"""
Fase 7B — Motor Estructural de Publicación Masiva de Redes Hídricas, Enrutador
Inteligente Multi-Fuente y Correspondencia Fractal de Coberturas del Suelo (Cob2026).

Tres motores científicos desacoplados de Streamlit:
  1. Enrutador Multi-Fuente ("Cascada de Resolución"): selecciona automáticamente
     la mejor fuente de elevación/imagen disponible según ubicación (Medellín / AMVA /
     Antioquia) y escala espacial (microcuenca, municipio, subregión, departamento),
     fijando `max_dim`, `umbral_area_km2` y receta GEE de contraste (FABDEM / MERIT).
  2. Publicador Masivo de Láminas de Redes Hídricas: genera láminas PNG de alta
     nitidez (Horton–Strahler exacto + flechas de flujo + hillshade), las publica en
     Supabase Storage (si hay clave configurada) + `public.fractaloteca_biblioteca`
     (Sala `100 · HID` con signatura y autoclasificación PostGIS) y arma un `.zip`
     descargable con todas las imágenes HD del lote.
  3. Correspondencia Fractal por Coberturas del Suelo (`Cob2026` — Sala `500 · PAI`):
     calcula para Bosques, Pastos, Cultivos, Minería/Suelos Desnudos, Zonas Urbanas y
     Cuerpos de Agua sus firmas fractales reales ($D_{2D}$ de masa, $D_{\text{borde}}$,
     $R^2$, Lacunaridad $\Lambda$, # parches y lectura ecológica), con mapa temático,
     archivado 1-clic en Sala `500 · PAI` y exportación Excel / HTML→PDF.
"""

from __future__ import annotations

import gc
import html
import io
import math
import os
import re
import zipfile
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Tuple

import geopandas as gpd
import numpy as np
import pandas as pd
from PIL import Image, ImageDraw
from scipy import ndimage
from skimage import measure, morphology

try:
    from modules import fractal_aleph_ingest as fai
    from modules import fractal_hydro_risk as fhr
    from modules import fractal_library_db as flib
except ImportError:
    import fractal_aleph_ingest as fai
    import fractal_hydro_risk as fhr
    import fractal_library_db as flib


# ==============================================================================
# 1. ENRUTADOR AUTOMÁTICO DE MEJOR FUENTE DISPONIBLE ("CASCADA DE RESOLUCIÓN")
# ==============================================================================
VALLE_ABURRA_BBOX_WGS84 = (-75.78, 6.02, -75.28, 6.50)


def _area_aprox_km2_gdf(gdf: Any) -> float:
    """Estima el área en km² de un GeoDataFrame."""
    if gdf is None or getattr(gdf, "empty", True):
        return 10.0
    try:
        z = gdf.copy()
        if z.crs is None:
            z = z.set_crs(epsg=4326)
        elif z.crs.to_epsg() != 4326:
            z = z.to_crs("+proj=longlat +datum=WGS84 +no_defs")
        b = z.total_bounds
        lat_m = 0.5 * (float(b[1]) + float(b[3]))
        try:
            a_m2 = float(z.to_crs(epsg=3116).geometry.area.sum())
            if a_m2 > 0:
                return round(a_m2 / 1e6, 3)
        except Exception:
            pass
        w_km = abs(float(b[2]) - float(b[0])) * 111.32 * max(0.2, math.cos(math.radians(lat_m)))
        h_km = abs(float(b[3]) - float(b[1])) * 110.574
        return round(max(0.05, w_km * h_km * 0.65), 3)
    except Exception:
        return 10.0


def _intersecta_bbox(b1: Tuple[float, float, float, float], b2: Tuple[float, float, float, float]) -> bool:
    return not (b1[2] < b2[0] or b1[0] > b2[2] or b1[3] < b2[1] or b1[1] > b2[3])


def seleccionar_fuente_optima_unidad(
    gdf_unidad: Any = None,
    area_km2: Optional[float] = None,
    path_dem_local: Optional[str] = None,
    path_cov_local: Optional[str] = None,
    en_medellin: Optional[bool] = None,
) -> Dict[str, Any]:
    """
    Evalúa la cobertura geográfica y el tamaño de la unidad para recomendar y fijar
    automáticamente la mejor fuente de elevación e imagen disponible en SIHCLI-POTER.
    """
    a_km2 = float(area_km2) if (area_km2 is not None and float(area_km2) > 0) else _area_aprox_km2_gdf(gdf_unidad)
    dem_ok = bool(path_dem_local and os.path.isfile(str(path_dem_local)))
    cov_ok = bool(path_cov_local and os.path.isfile(str(path_cov_local)))

    en_med = bool(en_medellin) if en_medellin is not None else False
    en_amva = en_med
    bbox_w = (-75.56, 6.20, -75.50, 6.26)
    if gdf_unidad is not None and not getattr(gdf_unidad, "empty", True):
        try:
            en_med = fai.poligono_en_cobertura_medellin(gdf_unidad)
            z = gdf_unidad.copy()
            if z.crs is None:
                z = z.set_crs(epsg=4326)
            elif z.crs.to_epsg() != 4326:
                z = z.to_crs("+proj=longlat +datum=WGS84 +no_defs")
            bbox_w = tuple(float(v) for v in z.total_bounds)
            en_amva = en_med or _intersecta_bbox(bbox_w, VALLE_ABURRA_BBOX_WGS84)
        except Exception:
            pass

    if en_med and a_km2 <= 25.0:
        tier = "Nivel 1 · Ultra-Detalle Urbano (Distrito de Medellín)"
        fuente_dem = "DEM Local SIHCLI + GeoMedellín LiDAR / Ortofoto 2024 (10 cm)" if dem_ok else "GeoMedellín LiDAR / Ortofoto 2024 (WMS/REST)"
        fuente_gee = "FABDEM 30m (sin edificios/dosel) + GeoMedellín LiDAR 1–5m"
        res_nom = 5.0
        max_dim = 512
        umbral_km2 = None
        pct_d8 = 93.0
        justif = "Polígono urbano/periurbano dentro de Medellín (≤25 km²): prioriza máximo detalle topográfico + contraste con Ortofoto 10 cm y LiDAR GeoMedellín."
    elif en_amva and a_km2 <= 120.0:
        tier = "Nivel 2 · Detalle Metropolitano (Valle de Aburrá / AMVA)"
        fuente_dem = "DEM Local SIHCLI (Smart Cache) + Red Vial OSM / AMVA" if dem_ok else "FABDEM 30m (GEE) / AMVA"
        fuente_gee = "FABDEM 30m (GEE) · sin sesgo de copa arbórea ni edificaciones"
        res_nom = 12.5
        max_dim = 448
        umbral_km2 = None
        pct_d8 = 94.0
        justif = "Microcuenca metropolitana en el Valle de Aburrá (≤120 km²): balance óptimo entre nitidez de cauces Orden 1–4 y conectividad con trama vial."
    elif a_km2 <= 180.0:
        tier = "Nivel 3 · Cuencas Locales / Microcuencas NSS3 (Antioquia)"
        fuente_dem = "DEM Local SIHCLI-POTER (Alta Nitidez D8)" if dem_ok else "Copernicus GLO-30 / FABDEM (GEE)"
        fuente_gee = "FABDEM 30m (GEE) / Copernicus GLO-30"
        res_nom = 25.0
        max_dim = 384
        umbral_km2 = None
        pct_d8 = 94.5
        justif = "Microcuenca o vereda andina (≤180 km²): el DEM local recortado con Priority-Flood D8 captura con fidelidad la red dendrítica y cabeceras Orden 1."
    elif a_km2 <= 2500.0:
        tier = "Nivel 4 · Cuencas Intermedias / Municipios / SZH"
        fuente_dem = "DEM Local SIHCLI-POTER (Resolución Intermedia 512–640 px)" if dem_ok else "Copernicus GLO-30 / MERIT Hydro (GEE)"
        fuente_gee = "MERIT Hydro 90m / Copernicus GLO-30 (GEE)"
        res_nom = 30.0
        max_dim = 512
        umbral_km2 = 1.5
        pct_d8 = 92.0
        justif = "Escala municipal o subzona hidrográfica (180–2,500 km²): fija umbral físico de cabecera en 1.5 km² para estabilizar la jerarquía Horton–Strahler (Orden 4–5)."
    else:
        tier = "Nivel 5 · Escala Macro (Subregiones · CARs · Departamento)"
        fuente_dem = "DEM Local SIHCLI-POTER (Alta Resolución Macro 1024 px · Orden 6–7)" if dem_ok else "MERIT Hydro 90m (GEE)"
        fuente_gee = "MERIT Hydro 90m (GEE) — hidro-acondicionado de fábrica"
        res_nom = 90.0
        max_dim = 1024
        umbral_km2 = 3.0
        pct_d8 = 84.0
        justif = "Territorio extenso (>2,500 km²): requiere grilla de 1024 px con umbral físico de 3.0 km² para preservar la conectividad de grandes ríos hasta Orden 6–7."

    return {
        "tier": tier,
        "fuente_dem_activa": fuente_dem,
        "fuente_gee_alterna": fuente_gee,
        "area_km2_est": round(a_km2, 2),
        "resolucion_nominal_m": res_nom,
        "max_dim_recomendado": max_dim,
        "umbral_area_km2_recomendado": umbral_km2,
        "percentil_d8_recomendado": pct_d8,
        "en_medellin": en_med,
        "en_valle_aburra": en_amva,
        "dem_local_disponible": dem_ok,
        "cov_local_disponible": cov_ok,
        "bbox_wgs84": bbox_w,
        "justificacion": justif,
    }


def generar_receta_gee_contraste(nombre_unidad: str, bbox_wgs84: Tuple[float, float, float, float], area_km2: float) -> str:
    """Genera un snippet listo para pegar en Google Earth Engine (FABDEM / MERIT Hydro) para la unidad."""
    lon0, lat0, lon1, lat1 = [round(float(v), 5) for v in bbox_wgs84]
    slug_g = re.sub(r"[^A-Za-z0-9]", "_", str(nombre_unidad))[:24]
    if area_km2 > 1500.0:
        src_expr = 'ee.Image("MERIT/Hydro/v1_0_1").select("elv")'
        sc = 90
        zoom_lvl = 9
    else:
        src_expr = 'ee.ImageCollection("projects/sat-io/open-datasets/FABDEM").mosaic()'
        sc = 30
        zoom_lvl = 12
    return (
        f"// Receta Google Earth Engine — Contraste DEM para {nombre_unidad}\n"
        f"var roi = ee.Geometry.Rectangle([{lon0}, {lat0}, {lon1}, {lat1}]);\n"
        f"var dem = {src_expr}.clip(roi);\n"
        f"Map.centerObject(roi, {zoom_lvl});\n"
        f"Map.addLayer(ee.Terrain.hillshade(dem), {{}}, 'Hillshade {slug_g}');\n"
        f"Export.image.toDrive({{image: dem, description: 'DEM_{slug_g}', region: roi, scale: {sc}, maxPixels: 1e10}});\n"
    )


# ==============================================================================
# 2. GENERADOR MASIVO DE LÁMINAS DE REDES HÍDRICAS -> BIBLIOTECA + STORAGE + ZIP
# ==============================================================================
def renderizar_lamina_red_hidrica_hd(
    hidro: Dict[str, Any],
    nombre_unidad: str,
    signatura: str,
    fuente_etiqueta: str,
    target_max_dim: int = 720,
) -> bytes:
    """
    Renderiza una lámina cartográfica PNG de alta nitidez para la Biblioteca de Alejandría:
      - Hillshade suave recortado al polígono con borde institucional verde petróleo.
      - Red de drenaje D8 coloreada por Orden exacto de Horton–Strahler (1 a 6+).
      - Flechas de sentido del agua aguas abajo.
      - Encabezado/pie técnico minimalista incrustado para descarga lista para informes.
    """
    h, w = hidro["shape"]
    mask = hidro["valid_mask"]
    hs_u8 = hidro["hillshade_u8"]
    acc = hidro["acc"]
    recv_idx = hidro["recv_idx"]
    st_mask = hidro["stream_mask"]
    sd = hidro.get("stats_dem") or {}
    hd8 = hidro.get("horton_d8") or {}

    eff_dim = max(480, min(1100, int(target_max_dim)))
    scale = max(1.0, float(eff_dim) / float(max(h, w, 1)))
    out_w = max(w, int(round(w * scale)))
    out_h = max(h, int(round(h * scale)))

    base = np.full((h, w, 3), (248, 250, 252), dtype=np.float32)
    hs_f = hs_u8.astype(np.float32)
    for ch in range(3):
        base[:, :, ch] = np.where(mask, 0.72 * 246.0 + 0.28 * hs_f, 248.0)
    img_map = Image.fromarray(np.clip(base, 0, 255).astype(np.uint8)).resize((out_w, out_h), Image.BILINEAR)

    borde = mask ^ morphology.binary_erosion(mask, morphology.disk(1))
    b_hi = np.asarray(Image.fromarray((borde.astype(np.uint8) * 255)).resize((out_w, out_h), Image.NEAREST)) > 127
    arr = np.asarray(img_map, dtype=np.uint8).copy()
    arr[b_hi] = [15, 118, 110]
    img_map = Image.fromarray(arr)
    draw = ImageDraw.Draw(img_map)

    if np.any(st_mask):
        ord_grid = hd8.get("order_grid")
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
                    lw, col = max(4, int(round(3.0 * scale))), (4, 24, 72)
                elif o_c == 5:
                    lw, col = max(3, int(round(2.4 * scale))), (7, 46, 108)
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
                    lw, col = max(3, int(round(2.3 * scale))), (7, 52, 110)
                elif la >= q55:
                    lw, col = max(2, int(round(1.5 * scale))), (2, 108, 176)
                else:
                    lw, col = 1, (14, 148, 210)
            draw.line([((x + 0.5) * scale, (y + 0.5) * scale), ((rx + 0.5) * scale, (ry + 0.5) * scale)], fill=col, width=lw)

    for fl in hidro.get("flechas_drenaje") or []:
        x0, y0 = fl["px0"]
        x1, y1 = fl["px1"]
        sx0, sy0 = (x0 + 0.5) * scale, (y0 + 0.5) * scale
        sx1, sy1 = (x1 + 0.5) * scale, (y1 + 0.5) * scale
        fhr._dibujar_flecha_pil(draw, sx0, sy0, sx1, sy1, (14, 165, 233), head_len=9.5, head_ang_deg=29.0)
        fhr._dibujar_flecha_pil(draw, sx0, sy0, sx1, sy1, (2, 44, 88), head_len=7.0, head_ang_deg=25.0)

    hdr_h = 42
    ftr_h = 28
    canvas_w = max(out_w + 16, 520)
    canvas_h = out_h + hdr_h + ftr_h + 12
    canvas = Image.new("RGB", (canvas_w, canvas_h), (255, 255, 255))
    dr_c = ImageDraw.Draw(canvas)

    dr_c.rectangle([(0, 0), (canvas_w, hdr_h)], fill=(15, 118, 110))
    dr_c.text((12, 8), f"{nombre_unidad[:64]}", fill=(255, 255, 255))
    dr_c.text((12, 24), f"Signatura: {signatura[:72]}", fill=(204, 251, 241))

    ox = (canvas_w - out_w) // 2
    canvas.paste(img_map, (ox, hdr_h + 6))

    dr_c.rectangle([(0, canvas_h - ftr_h), (canvas_w, canvas_h)], fill=(241, 245, 249))
    ord_m = sd.get("orden_strahler_d8") or hd8.get("orden_strahler_max") or "—"
    l_km = float(sd.get("longitud_red_d8_km") or 0.0)
    a_km2 = float(sd.get("area_km2") or 0.0)
    pie_txt = f"Area: {a_km2:,.2f} km2 | Ord. Strahler: {ord_m} | L_red: {l_km:,.1f} km | Fuente: {fuente_etiqueta[:44]}"
    dr_c.text((12, canvas_h - ftr_h + 8), pie_txt, fill=(51, 65, 85))

    buf = io.BytesIO()
    canvas.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def ejecutar_lote_publicacion_redes(
    gdf_unidades: gpd.GeoDataFrame,
    col_nombre: str,
    nivel_unidad: str,
    path_dem: str,
    path_cov: Optional[str] = None,
    sesion_coleccion: str = "Atlas Redes Hídricas 2026",
    bucket_storage: str = "fractaloteca",
    subir_storage: bool = True,
    guardar_biblioteca_sql: bool = True,
    modo_enrutador_auto: bool = True,
    max_dim_manual: int = 384,
    percentil_manual: float = 94.5,
    progress_cb: Optional[Callable[[int, int, str], None]] = None,
) -> Dict[str, Any]:
    """
    Genera en lote láminas PNG descargables de redes hídricas, aplica el Enrutador
    Multi-Fuente, publica en Supabase Storage + `public.fractaloteca_biblioteca` y
    devuelve un paquete `.zip` con todas las imágenes HD generadas + tabla resumen.
    """
    filas: List[Dict[str, Any]] = []
    imagenes_zip: List[Tuple[str, bytes]] = []
    errores: List[str] = []
    n_storage_ok = 0
    n_sql_ok = 0
    nota_storage_global = ""

    total = len(gdf_unidades)
    for idx_i, (_, row) in enumerate(gdf_unidades.iterrows(), 1):
        nom = str(row.get(col_nombre) or f"Unidad_{idx_i}").strip()
        if progress_cb is not None:
            progress_cb(idx_i, total, nom)
        try:
            g_one = gpd.GeoDataFrame([row], crs=gdf_unidades.crs)
            ruta_f = seleccionar_fuente_optima_unidad(
                gdf_unidad=g_one,
                path_dem_local=path_dem,
                path_cov_local=path_cov,
            )
            max_dim_eff = int(ruta_f["max_dim_recomendado"]) if modo_enrutador_auto else int(max_dim_manual)
            if total > 5 and max_dim_eff > 640:
                max_dim_eff = 640
            pct_eff = float(ruta_f["percentil_d8_recomendado"]) if modo_enrutador_auto else float(percentil_manual)
            umb_eff = ruta_f["umbral_area_km2_recomendado"] if modo_enrutador_auto else None

            rec_dem = fai._leer_y_recortar_raster_a_poligono(path_dem, g_one, max_dim=max_dim_eff, es_cobertura=False)
            bbox = rec_dem["bbox_wgs84"]
            lat_c, lon_c = rec_dem["centroide_latlon"]

            hidro = fhr.analizar_hidromorfologia_dem(
                dem_arr=rec_dem["arr"],
                valid_mask=rec_dem["valid_mask"],
                bbox_wgs84=bbox,
                pixel_size_m=rec_dem["pixel_size_m"],
                percentil_drenaje=pct_eff,
                umbral_area_km2=umb_eff,
            )
            sd = hidro["stats_dem"]

            d2d_val, r2_val, lac_val = calcular_boxcounting_y_lacunaridad_rapido(hidro["stream_mask"])

            gen = flib.autoclasificar_coordenada_postgis(lat_c, lon_c)
            cod_par = flib._extraer_codigo_parentesis(nom)
            if not gen.get("cod_nss3") and cod_par:
                gen["cod_nss3"] = cod_par

            sig = flib.generar_signatura_bibliotecologica(
                sala_codigo="100 · HID",
                subtipo="red_d8",
                subregion=gen.get("subregion") or nivel_unidad,
                municipio=gen.get("municipio") or nom,
                cod_nss3=gen.get("cod_nss3") or cod_par or nivel_unidad.upper(),
                d2d=d2d_val,
            )

            png_hd = renderizar_lamina_red_hidrica_hd(
                hidro=hidro,
                nombre_unidad=nom,
                signatura=sig,
                fuente_etiqueta=ruta_f["fuente_dem_activa"],
                target_max_dim=max(560, min(880, max_dim_eff + 160)),
            )

            slug_arch = re.sub(r"[^A-Za-z0-9_-]+", "_", f"{sig}_{nom}")[:90].strip("_")
            niv_clean = re.sub(r"[^A-Za-z0-9_-]+", "_", str(nivel_unidad))
            ruta_obj = f"redes/{niv_clean}/{slug_arch}.png"
            imagenes_zip.append((f"{slug_arch}.png", png_hd))

            url_pub = ""
            if subir_storage:
                ok_st, u_p, msg_st = flib.subir_imagen_supabase_storage(png_hd, ruta_obj, bucket=bucket_storage)
                if ok_st:
                    url_pub = u_p
                    n_storage_ok += 1
                elif not nota_storage_global:
                    nota_storage_global = msg_st

            if guardar_biblioteca_sql:
                met_save = {
                    "area_km2": sd["area_km2"],
                    "d2d_fractal": d2d_val,
                    "r2_fractal": r2_val,
                    "lacunaridad": lac_val,
                    "orden_strahler": sd.get("orden_strahler_d8"),
                    "rb_horton": sd.get("rb_horton_d8"),
                    "dd_km_km2": round(float(sd.get("longitud_red_d8_km") or 0.0) / max(0.01, float(sd["area_km2"])), 3),
                    "twi_pct": sd.get("pct_area_inundacion_twi"),
                    "spi_pct": sd.get("pct_area_torrencial_spi"),
                }
                ok_sq, _, _ = flib.archivar_ejemplar_biblioteca(
                    titulo=f"Red de Drenaje D8 — {nom}",
                    sala_codigo="100 · HID",
                    subtipo="red_d8",
                    sesion_coleccion=sesion_coleccion,
                    nivel_unidad=nivel_unidad,
                    lat=lat_c,
                    lon=lon_c,
                    genealogia=gen,
                    metricas=met_save,
                    fuente_datos=ruta_f["fuente_dem_activa"],
                    resolucion_m=rec_dem["pixel_size_m"],
                    url_imagen=url_pub,
                    png_bytes_miniatura=png_hd,
                    observador="Publicador Masivo 7B",
                    notas=f"{ruta_f['tier']} · Ord {sd.get('orden_strahler_d8')} · L={sd.get('longitud_red_d8_km', 0):,.1f} km · D₂D={d2d_val}",
                    signatura_forzada=sig,
                    autoclasificar_si_falta=False,
                )
                if ok_sq:
                    n_sql_ok += 1

            filas.append({
                "Unidad": nom,
                "Signatura": sig,
                "Nivel_Fuente": ruta_f["tier"],
                "Fuente_Seleccionada": ruta_f["fuente_dem_activa"],
                "Resolucion_px": max_dim_eff,
                "Pixel_m": round(float(rec_dem["pixel_size_m"]), 1),
                "Area_km2": sd["area_km2"],
                "Orden_Strahler": sd.get("orden_strahler_d8"),
                "Longitud_Red_km": sd.get("longitud_red_d8_km"),
                "D2D_Red": d2d_val,
                "Lacunaridad": lac_val,
                "PNG_KB": round(len(png_hd) / 1024.0, 1),
                "URL_Storage": url_pub or "(Miniatura en PostGIS + ZIP)",
            })
        except Exception as exc:
            errores.append(f"{nom}: {exc}")
        if idx_i % 5 == 0:
            gc.collect()

    zip_buf = io.BytesIO()
    df_res = pd.DataFrame(filas)
    with zipfile.ZipFile(zip_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for fname, b_png in imagenes_zip:
            zf.writestr(f"laminas_redes/{fname}", b_png)
        if not df_res.empty:
            zf.writestr("catalogo_lote_redes.csv", df_res.to_csv(index=False).encode("utf-8"))

    return {
        "df_resumen": df_res,
        "zip_bytes": zip_buf.getvalue(),
        "n_generadas": len(imagenes_zip),
        "n_storage_ok": n_storage_ok,
        "n_sql_ok": n_sql_ok,
        "nota_storage": nota_storage_global,
        "errores": errores,
        "muestra_pngs": imagenes_zip[:6],
    }


# ==============================================================================
# 3. MOTOR DE CORRESPONDENCIA FRACTAL POR COBERTURAS DEL SUELO (Cob2026 — SALA 500·PAI)
# ==============================================================================
MACRO_COBERTURAS_META: Dict[str, Dict[str, Any]] = {
    "Bosques y Vegetación Natural": {"emoji": "🌳", "color": "#15803d", "rgb": (21, 128, 61), "subtipo": "bosque_dosel"},
    "Pastos y Herbazales": {"emoji": "🌾", "color": "#84cc16", "rgb": (132, 204, 22), "subtipo": "mosaico_bosque_pasto"},
    "Cultivos y Mosaicos Agrícolas": {"emoji": "🌱", "color": "#eab308", "rgb": (234, 179, 8), "subtipo": "mosaico_bosque_pasto"},
    "Minería y Suelos Desnudos": {"emoji": "⛏️", "color": "#b45309", "rgb": (180, 83, 9), "subtipo": "fragmentacion"},
    "Zonas Urbanas e Infraestructura": {"emoji": "🏙️", "color": "#7c3aed", "rgb": (124, 58, 237), "subtipo": "cobertura_cob2026"},
    "Cuerpos de Agua y Humedales": {"emoji": "💧", "color": "#0284c7", "rgb": (2, 132, 199), "subtipo": "corredor_ripario"},
}


def _clasificar_leyenda_cob2026_a_macro() -> Tuple[Dict[int, str], Dict[int, str]]:
    """
    Lee `modules.land_cover.LAND_COVER_LEGEND` si está disponible y asigna cada código
    entero de `Cob2026_Actualizada.tif` a una de las 6 macro-clases ecológicas.
    """
    mapa_codigo_macro: Dict[int, str] = {}
    mapa_codigo_nombre: Dict[int, str] = {}

    legend = None
    try:
        from modules import land_cover as lc
        legend = getattr(lc, "LAND_COVER_LEGEND", None)
    except Exception:
        legend = None

    if isinstance(legend, dict) and legend:
        for k_raw, info in legend.items():
            try:
                cid = int(k_raw)
            except Exception:
                continue
            nom = str(info.get("name") or info.get("label") or info.get("nombre") or info if isinstance(info, dict) else info)
            mapa_codigo_nombre[cid] = nom
            nl = nom.lower()
            # DFI Fix: usar límite de palabra `\br[ií]o(s)?\b` para que "transitorios",
            # "secundario" o "agropecuario" NUNCA coincidan con "rio" ni se clasifiquen como agua/humedal.
            es_agua_real = (
                any(w in nl for w in ("agua", "humedal", "pantano", "embalse", "laguna", "ciénaga", "cienaga", "lago", "cauce", "quebrada"))
                or bool(re.search(r"\br[ií]o(s)?\b", nl))
            )
            if any(w in nl for w in ("urban", "tejido", "construid", "infraest", "vial", "indus", "artificial")):
                mapa_codigo_macro[cid] = "Zonas Urbanas e Infraestructura"
            elif any(w in nl for w in ("miner", "extrac", "desnud", "degrad", "quema", "tierras sin", "arena", "roca", "afloram")):
                mapa_codigo_macro[cid] = "Minería y Suelos Desnudos"
            elif es_agua_real:
                mapa_codigo_macro[cid] = "Cuerpos de Agua y Humedales"
            elif any(w in nl for w in ("bosque", "selva", "vegetación secundaria", "vegetacion secundaria", "páramo", "paramo", "arbust", "natural")):
                mapa_codigo_macro[cid] = "Bosques y Vegetación Natural"
            elif any(w in nl for w in ("cultiv", "agríc", "agric", "café", "cafe", "mosaico", "permanente", "transitorio")):
                mapa_codigo_macro[cid] = "Cultivos y Mosaicos Agrícolas"
            elif any(w in nl for w in ("pasto", "herbaz", "pradera", "ganad")):
                mapa_codigo_macro[cid] = "Pastos y Herbazales"
            else:
                mapa_codigo_macro[cid] = "Cultivos y Mosaicos Agrícolas"
        return mapa_codigo_macro, mapa_codigo_nombre

    respaldo = {
        1: ("Zonas Urbanas e Infraestructura", "Tejido Urbano / Infraestructura"),
        2: ("Minería y Suelos Desnudos", "Minería / Áreas Degradadas / Suelos Desnudos"),
        3: ("Cultivos y Mosaicos Agrícolas", "Cultivos Transitorios"),
        4: ("Cultivos y Mosaicos Agrícolas", "Cultivos Permanentes / Café"),
        5: ("Pastos y Herbazales", "Pastos Limpios / Ganadería"),
        6: ("Cultivos y Mosaicos Agrícolas", "Mosaico de Pastos y Cultivos"),
        7: ("Pastos y Herbazales", "Pastos Arbolados / Enmalezados"),
        8: ("Bosques y Vegetación Natural", "Vegetación Secundaria / Rastrojo"),
        9: ("Bosques y Vegetación Natural", "Bosque Natural Denso"),
        10: ("Bosques y Vegetación Natural", "Arbustales / Vegetación de Alta Montaña"),
        11: ("Cuerpos de Agua y Humedales", "Aguas Continentales / Embalses"),
        12: ("Cuerpos de Agua y Humedales", "Humedales / Zonas Pantanosas"),
    }
    for cid, (mac, nom) in respaldo.items():
        mapa_codigo_macro[cid] = mac
        mapa_codigo_nombre[cid] = nom
    return mapa_codigo_macro, mapa_codigo_nombre


def calcular_boxcounting_y_lacunaridad_rapido(mask_bin: np.ndarray) -> Tuple[Optional[float], Optional[float], Optional[float]]:
    """
    Calcula con rapidez y rigor matemático sobre una máscara booleana 2D:
      - Dimensión Fractal Box-Counting ($D_{2D}$) y $R^2$ del ajuste log-log.
      - Lacunaridad Media ($\Lambda = 1 + \mathrm{Var}(M)/\mathrm{E}[M]^2$) multi-escala.
    """
    m = np.asarray(mask_bin, dtype=bool)
    n_on = int(np.count_nonzero(m))
    if n_on < 20:
        return None, None, None

    h, w = m.shape
    min_side = min(h, w)
    if min_side < 12:
        return None, None, None

    s_max = max(8, min_side // 3)
    scales = sorted({int(round(s)) for s in np.geomspace(2, s_max, num=9) if 2 <= int(round(s)) <= s_max})
    if len(scales) < 4:
        scales = [2, 3, 4, 6, 8]

    log_inv_s: List[float] = []
    log_n: List[float] = []
    lacs: List[float] = []

    m_u32 = m.astype(np.uint32)
    for s in scales:
        nh = h // s
        nw = w // s
        if nh < 2 or nw < 2:
            continue
        sub = m_u32[: nh * s, : nw * s].reshape(nh, s, nw, s).sum(axis=(1, 3))
        n_boxes = int(np.count_nonzero(sub > 0))
        if n_boxes > 0:
            log_inv_s.append(math.log(1.0 / float(s)))
            log_n.append(math.log(float(n_boxes)))
            mean_m = float(np.mean(sub))
            if mean_m > 1e-6:
                var_m = float(np.var(sub))
                lacs.append(1.0 + (var_m / (mean_m ** 2)))

    if len(log_inv_s) < 3:
        return None, None, None

    x = np.array(log_inv_s, dtype=np.float64)
    y = np.array(log_n, dtype=np.float64)
    slope, intercept = np.polyfit(x, y, 1)
    y_hat = slope * x + intercept
    ss_res = float(np.sum((y - y_hat) ** 2))
    ss_tot = float(np.sum((y - np.mean(y)) ** 2))
    r2 = 1.0 - (ss_res / ss_tot) if ss_tot > 1e-12 else 0.0

    d2d = round(float(np.clip(slope, 0.5, 2.0)), 3)
    r2_o = round(float(np.clip(r2, 0.0, 1.0)), 4)
    lac_o = round(float(np.mean(lacs)), 3) if lacs else None
    return d2d, r2_o, lac_o


def _diagnosticar_firma_cobertura(macro: str, d2d: Optional[float], d_borde: Optional[float], lac: Optional[float], pct: float) -> str:
    """Interpreta automáticamente el estado estructural de una cobertura a partir de D2D, D_borde y Lacunaridad."""
    d2 = float(d2d or 0.0)
    db = float(d_borde or 0.0)
    la = float(lac or 0.0)

    if macro == "Bosques y Vegetación Natural":
        if d2 >= 1.65 and la <= 3.0:
            return "Matriz boscosa consolidada y continua (alta regulación hídrica y conectividad)."
        if la >= 4.5 or d2 < 1.45:
            return "Bosque fragmentado bajo presión de borde: priorizar corredores ribereños y restauración (Verde SbN)."
        return "Cobertura natural intermedia con parches conectables mediante restauración estratégica."
    if macro == "Zonas Urbanas e Infraestructura":
        if d2 >= 1.65 and la <= 3.5:
            return "Tejido urbano consolidado y compacto (impermeabilización concentrada; ideal para SUDS y parques inundables)."
        return "Expansión urbana/periurbana dispersa o lineal sobre laderas (vigilar acortamiento de Tc y drenaje vial)."
    if macro == "Minería y Suelos Desnudos":
        return "Huella de suelo expuesto / posible minería o cicatrices erosivas: alto potencial de aporte de sedimentos."
    if macro == "Cultivos y Mosaicos Agrícolas":
        if db > 0 and db < 1.25:
            return "Parcelación agrícola geométrica regular (bordes rectilíneos de baja rugosidad hidrológica)."
        return "Mosaico agrícola heterogéneo con oportunidad para sistemas agroforestales y cercas vivas."
    if macro == "Pastos y Herbazales":
        return "Matriz ganadera/pastizal: alta oportunidad de reconversión silvopastoril (Ley del Árbol) para mejorar infiltración."
    return "Cuerpos de agua / humedales: elementos clave de amortiguamiento y conectividad azul."


def analizar_correspondencia_fractal_coberturas(
    gdf_poligono: Any,
    nombre_territorio: str,
    path_cov: str,
    max_dim: int = 512,
    pct_minimo: float = 0.4,
) -> Dict[str, Any]:
    """
    Calcula la firma fractal completa ($D_{2D}$ de masa, $D_{\text{borde}}$, $R^2$,
    Lacunaridad $\Lambda$, número de parches y diagnóstico ecológico) para cada
    macro-cobertura presente en `Cob2026` dentro del polígono activo.
    """
    rec_cov = fai._leer_y_recortar_raster_a_poligono(path_cov, gdf_poligono, max_dim=max_dim, es_cobertura=True)
    arr = rec_cov["arr"]
    vm = rec_cov["valid_mask"]
    px_m = float(rec_cov["pixel_size_m"])
    bbox = rec_cov["bbox_wgs84"]
    lat_c, lon_c = rec_cov["centroide_latlon"]

    h, w = arr.shape
    n_valid = max(1, int(np.count_nonzero(vm)))
    px_ha = (px_m ** 2) / 10000.0
    area_tot_ha = n_valid * px_ha

    cod_to_macro, cod_to_nom = _clasificar_leyenda_cob2026_a_macro()

    img_rgb = np.full((h, w, 3), (248, 250, 252), dtype=np.uint8)
    borde_poly = vm ^ morphology.binary_erosion(vm, morphology.disk(1))

    cods_presentes = [int(c) for c in np.unique(arr[vm]) if np.isfinite(c)]
    mascaras_macro: Dict[str, np.ndarray] = {}
    codigos_por_macro: Dict[str, List[str]] = {}

    for cid in cods_presentes:
        mac = cod_to_macro.get(cid, "Cultivos y Mosaicos Agrícolas")
        m_c = vm & (arr == cid)
        if mac not in mascaras_macro:
            mascaras_macro[mac] = m_c.copy()
            codigos_por_macro[mac] = []
        else:
            mascaras_macro[mac] |= m_c
        codigos_por_macro[mac].append(f"{cid}:{cod_to_nom.get(cid, f'Clase {cid}')}")

    filas: List[Dict[str, Any]] = []
    miniaturas_por_macro: Dict[str, bytes] = {}

    for mac, m_mac in mascaras_macro.items():
        n_px = int(np.count_nonzero(m_mac))
        pct_area = (n_px / float(n_valid)) * 100.0
        meta = MACRO_COBERTURAS_META.get(mac, {"emoji": "🗺️", "color": "#0f766e", "rgb": (15, 118, 110), "subtipo": "cobertura_cob2026"})
        img_rgb[m_mac] = meta["rgb"]

        if pct_area < float(pct_minimo) or n_px < 20:
            continue

        d2d, r2, lac = calcular_boxcounting_y_lacunaridad_rapido(m_mac)
        borde_mac = m_mac ^ morphology.binary_erosion(m_mac, morphology.disk(1))
        d_borde, _, _ = calcular_boxcounting_y_lacunaridad_rapido(borde_mac)

        lbl_m = measure.label(m_mac, connectivity=2)
        n_parches = int(lbl_m.max())
        area_ha = n_px * px_ha
        perim_px = int(np.count_nonzero(borde_mac))
        compacidad = min(1.0, (2.0 * math.sqrt(math.pi * n_px)) / max(1.0, float(perim_px)))

        diag_txt = _diagnosticar_firma_cobertura(mac, d2d, d_borde, lac, pct_area)

        mini_arr = np.full((h, w, 3), (248, 250, 252), dtype=np.uint8)
        mini_arr[vm] = (232, 238, 244)
        mini_arr[m_mac] = meta["rgb"]
        mini_arr[borde_poly] = (15, 23, 42)
        im_m = Image.fromarray(mini_arr)
        im_m.thumbnail((420, 420), Image.Resampling.NEAREST)
        b_m = io.BytesIO()
        im_m.save(b_m, format="PNG", optimize=True)
        miniaturas_por_macro[mac] = b_m.getvalue()

        filas.append({
            "Cobertura_Macro": mac,
            "Icono": meta["emoji"],
            "Color_Hex": meta["color"],
            "Subtipo_Biblioteca": meta["subtipo"],
            "Porcentaje_Area": round(pct_area, 2),
            "Area_ha": round(area_ha, 1),
            "D2D_Masa": d2d,
            "R2_Masa": r2,
            "D_Borde": d_borde,
            "Lacunaridad": lac,
            "N_Parches": n_parches,
            "Compacidad": round(compacidad, 3),
            "Codigos_Cob2026": " · ".join(codigos_por_macro.get(mac, [])[:4]),
            "Lectura_Ecologica_Fractal": diag_txt,
        })

    img_rgb[borde_poly] = (15, 23, 42)
    im_tot = Image.fromarray(img_rgb)
    scale_t = max(1.0, 560.0 / float(max(h, w, 1)))
    im_tot = im_tot.resize((int(round(w * scale_t)), int(round(h * scale_t))), Image.Resampling.NEAREST)
    b_tot = io.BytesIO()
    im_tot.save(b_tot, format="PNG", optimize=True)

    df_cov = pd.DataFrame(filas)
    if not df_cov.empty:
        df_cov = df_cov.sort_values("Porcentaje_Area", ascending=False).reset_index(drop=True)

    shannon_h = 0.0
    if not df_cov.empty:
        ps = df_cov["Porcentaje_Area"].values / max(1e-6, float(df_cov["Porcentaje_Area"].sum()))
        shannon_h = round(float(-np.sum(ps * np.log(np.maximum(1e-9, ps)))), 3)

    return {
        "nombre_territorio": nombre_territorio,
        "area_total_ha": round(area_tot_ha, 1),
        "pixel_size_m": round(px_m, 1),
        "bbox_wgs84": bbox,
        "centroide_latlon": (lat_c, lon_c),
        "shannon_paisaje_h": shannon_h,
        "df_coberturas_fractal": df_cov,
        "mapa_coberturas_png": b_tot.getvalue(),
        "miniaturas_por_macro": miniaturas_por_macro,
    }


def exportar_coberturas_fractal_excel_bytes(res_cov: Dict[str, Any]) -> bytes:
    """Exporta la tabla de correspondencia fractal de coberturas Cob2026 a Excel (.xlsx)."""
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Fractales_Coberturas_Cob2026"
    df_c = res_cov["df_coberturas_fractal"][[
        "Cobertura_Macro", "Porcentaje_Area", "Area_ha", "D2D_Masa", "R2_Masa",
        "D_Borde", "Lacunaridad", "N_Parches", "Compacidad", "Codigos_Cob2026", "Lectura_Ecologica_Fractal",
    ]]
    ws.append(list(df_c.columns))
    fill_hdr = PatternFill(start_color="0F766E", end_color="0F766E", fill_type="solid")
    font_hdr = Font(color="FFFFFF", bold=True, size=10)
    for i in range(1, len(df_c.columns) + 1):
        c = ws.cell(row=1, column=i)
        c.fill, c.font = fill_hdr, font_hdr
        c.alignment = Alignment(horizontal="center", wrap_text=True)
    for _, r in df_c.iterrows():
        ws.append([None if pd.isna(v) else v for v in r.tolist()])
    ws.freeze_panes = "B2"
    for i, cn in enumerate(df_c.columns, 1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(i)].width = 36 if cn in ("Cobertura_Macro", "Lectura_Ecologica_Fractal", "Codigos_Cob2026") else 15

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


if __name__ == "__main__":
    print("Ejecutando autodiagnóstico de fractal_batch_publisher.py (Fase 7B)...")
    r_med = seleccionar_fuente_optima_unidad(area_km2=6.8, en_medellin=True)
    r_nss3 = seleccionar_fuente_optima_unidad(area_km2=23.9, en_medellin=False)
    r_dep = seleccionar_fuente_optima_unidad(area_km2=63600.0, en_medellin=False)
    print(f"  [Enrutador 6.8 km² Med]   -> {r_med['tier']} | max_dim={r_med['max_dim_recomendado']} | res={r_med['resolucion_nominal_m']} m")
    print(f"  [Enrutador 23.9 km² NSS3] -> {r_nss3['tier']} | max_dim={r_nss3['max_dim_recomendado']} | res={r_nss3['resolucion_nominal_m']} m")
    print(f"  [Enrutador 63,600 km²]    -> {r_dep['tier']} | max_dim={r_dep['max_dim_recomendado']} | umb={r_dep['umbral_area_km2_recomendado']} km²")
    assert r_med["max_dim_recomendado"] == 512 and r_dep["max_dim_recomendado"] == 1024 and r_dep["umbral_area_km2_recomendado"] == 3.0

    gee_txt = generar_receta_gee_contraste("Q. La Honda", (-75.46, 6.25, -75.41, 6.31), 23.9)
    assert "FABDEM" in gee_txt

    yy, xx = np.mgrid[0:200, 0:200]
    m_comp = ((xx - 100) ** 2 + (yy - 100) ** 2) <= 65 ** 2
    m_frag = ((xx % 18) < 7) & ((yy % 18) < 7)
    d_c, r2_c, lac_c = calcular_boxcounting_y_lacunaridad_rapido(m_comp)
    d_f, r2_f, lac_f = calcular_boxcounting_y_lacunaridad_rapido(m_frag)
    print(f"  [Fractal Coberturas] Compacta: D2D={d_c}, R²={r2_c}, Λ={lac_c} | Fragmentada: D2D={d_f}, R²={r2_f}, Λ={lac_f}")
    assert d_c is not None and d_f is not None and lac_f > lac_c

    valid = (((xx - 100) / 85.0) ** 2 + ((yy - 100) / 85.0) ** 2) <= 1.0
    dem_syn = 1500.0 + 600.0 * (xx / 200.0) ** 1.4 + 35.0 * np.abs(yy - 100) / 100.0
    hidro = fhr.analizar_hidromorfologia_dem(dem_syn, valid, (-75.58, 6.18, -75.52, 6.23), pixel_size_m=25.0)
    png_hd = renderizar_lamina_red_hidrica_hd(hidro, "Q. La Honda (Test 7B)", "FRAC·100.D8·ORI-GUA·2308·D1.25", "DEM SIHCLI-POTER")
    assert len(png_hd) > 5000
    print(f"  [Lámina HD Biblioteca] PNG={len(png_hd):,} bytes OK")
    print("Autodiagnóstico Fase 7B completado con éxito.")
