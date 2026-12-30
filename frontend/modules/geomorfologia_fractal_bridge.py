# frontend/modules/geomorfologia_fractal_bridge.py
"""
Salto Evolutivo para `05_🏔️_Geomorfologia.py` (v2 — Pestaña `🔬 Fractal, Geoformas & SGC`).

Integra en la página de Geomorfología los motores consolidados en `🔬 Morfometría Fractal (Foto Real)`,
`public.matriz_maestra_fractal`, `fractal_sbn_bridge` (Fases 7C/7D) y `fractal_wms_legend` v4 (SGC):
  1. **Firma Oficial en `public.matriz_maestra_fractal` + Percentiles vs. Antioquia** (< 0.2 s,
     con caché en memoria de Streamlit para cambios de pestaña instantáneos).
  2. **Clasificación de Geoformas TPI (Weiss, 2001) + Índice de Rugosidad TRI (Riley et al., 1999)**
     calculada en RAM (< 0.5 s) directamente sobre el `arr_elevacion` ya recortado en la página.
  3. **Puente Tectónico e Hidrogeológico (Fases 7C/7D) + Visor Geológico SGC Oficial (WMS v4)**
     con `Mapa Geológico V2023`, `Geología Antioquia` y `Amenaza Mov. en Masa 100K (Capa 3)`
     y leyenda dinámica Leaflet nativa (`GetLegendGraphic` perezoso).
  4. **Exportación Ejecutiva Autocontenida:** Ficha Geomorfológica HTML -> PDF A4 (SVG nativo,
     `@media print`), Excel multihojas (`.xlsx`) y GeoTIFFs de Geoformas TPI y Rugosidad TRI.
"""

from __future__ import annotations

import html
import io
import math
import re
import unicodedata
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd


GEOFORMA_META: List[Tuple[int, str, str, str]] = [
    (1, "Fondo de Valle / Cañón", "#1d4ed8", "TPI_z ≤ -1.0 · Convergencia de flujo y acumulación"),
    (2, "Ladera Baja / Piedemonte", "#0d9488", "-1.0 < TPI_z ≤ -0.5 · Transición coluvio-aluvial"),
    (3, "Planicie / Terraza", "#84cc16", "-0.5 < TPI_z < 0.5 y Pend. < 6° · Baja energía"),
    (4, "Ladera Media", "#eab308", "-0.5 < TPI_z < 0.5 y Pend. ≥ 6° · Transporte activo"),
    (5, "Ladera Alta / Hombrera", "#f97316", "0.5 ≤ TPI_z < 1.0 · Zona de arranque erosivo"),
    (6, "Filo / Cresta / Divisoria", "#b91c1c", "TPI_z ≥ 1.0 · Divisoria de aguas y recarga alta"),
]


def _esc(val: Any) -> str:
    return html.escape(str("" if val is None else val))


def _safe_float(val: Any, default: float = float("nan")) -> float:
    try:
        fv = float(val)
        return default if (math.isnan(fv) or math.isinf(fv)) else fv
    except Exception:
        return default


def _norm_txt(val: Any) -> str:
    s = str(val or "").strip().lower()
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("utf-8")
    return re.sub(r"\s+", " ", s).strip()


# ==============================================================================
# 1. CONSULTA RÁPIDA A `public.matriz_maestra_fractal` + PERCENTILES ANTIOQUIA
# ==============================================================================
def _cargar_tabla_matriz_maestra_df() -> pd.DataFrame:
    """Lee columnas morfométricas y fractales de `public.matriz_maestra_fractal`."""
    try:
        from sqlalchemy import text
        from modules.db_manager import get_engine

        engine = get_engine()
        if engine is None:
            return pd.DataFrame()
        with engine.begin() as conn:
            return pd.read_sql(
                text(
                    "SELECT nivel_analisis, unidad_analisis, area_km2, relieve_m, "
                    "pendiente_media_pct, numero_melton, d2d_fractal, r2_fractal, "
                    "lacunaridad, orden_strahler, rb_horton, dd_km_km2, longitud_red_km, "
                    "indice_torrencialidad_itmf, categoria_torrencialidad, "
                    "area_critica_inundacion_twi_pct, area_critica_torrencial_spi_pct "
                    "FROM public.matriz_maestra_fractal"
                ),
                conn,
            )
    except Exception:
        return pd.DataFrame()


def _cargar_tabla_matriz_cached() -> pd.DataFrame:
    try:
        import streamlit as st

        @st.cache_data(ttl=600, show_spinner=False)
        def _inner() -> pd.DataFrame:
            return _cargar_tabla_matriz_maestra_df()

        return _inner()
    except Exception:
        return _cargar_tabla_matriz_maestra_df()


def consultar_perfil_fractal_unidad(
    nombre_unidad: str,
    df_matriz: Optional[pd.DataFrame] = None,
) -> Dict[str, Any]:
    """
    Localiza la unidad activa en `public.matriz_maestra_fractal` y calcula sus percentiles
    (P0–P100) frente a todas las unidades pares del mismo `nivel_analisis`.
    """
    out: Dict[str, Any] = {"encontrado": False, "fila": {}, "percentiles": {}, "n_pares": 0}
    if not nombre_unidad:
        return out

    df = df_matriz.copy() if (df_matriz is not None) else _cargar_tabla_matriz_cached()
    if df is None or df.empty:
        return out

    clave = _norm_txt(nombre_unidad)
    m_cod = re.search(r"\(([^()]+)\)", str(nombre_unidad))
    cod_clave = _norm_txt(m_cod.group(1)) if m_cod else ""
    base_clave = _norm_txt(re.sub(r"\s*\([^()]+\)\s*$", "", str(nombre_unidad)))

    df["_norm"] = df["unidad_analisis"].map(_norm_txt)
    hits = df[df["_norm"] == clave]
    if hits.empty and cod_clave:
        hits = df[df["_norm"].str.contains(re.escape(f"({cod_clave})"), na=False)]
    if hits.empty and base_clave:
        hits = df[df["_norm"] == base_clave]
    if hits.empty and base_clave:
        hits = df[df["_norm"].str.contains(re.escape(base_clave), na=False)]
    if hits.empty:
        return out

    # Priorizar coincidencia exacta con d2d_fractal no nulo
    if "d2d_fractal" in hits.columns and hits["d2d_fractal"].notna().any():
        hits = hits[hits["d2d_fractal"].notna()]
    row = hits.iloc[0]
    nivel_ref = str(row["nivel_analisis"])
    sub = df[df["nivel_analisis"] == nivel_ref]

    pcts: Dict[str, float] = {}
    metric_cols = (
        "d2d_fractal",
        "pendiente_media_pct",
        "dd_km_km2",
        "numero_melton",
        "indice_torrencialidad_itmf",
        "area_critica_inundacion_twi_pct",
        "area_critica_torrencial_spi_pct",
    )
    for col in metric_cols:
        if col not in sub.columns:
            continue
        val = _safe_float(row.get(col))
        serie = pd.to_numeric(sub[col], errors="coerce").dropna()
        if not math.isnan(val) and not serie.empty:
            pcts[col] = round(float((serie <= val).mean() * 100.0), 1)

    fila_dict = {k: (None if pd.isna(v) else v) for k, v in row.drop(labels=["_norm"]).items()}
    return {
        "encontrado": True,
        "fila": fila_dict,
        "percentiles": pcts,
        "n_pares": int(len(sub)),
    }


def generar_diagnostico_geomorfologico_texto(
    perfil_fractal: Dict[str, Any],
    res_geoformas: Optional[Dict[str, Any]] = None,
) -> str:
    """Sintetiza un diagnóstico geomorfológico integrado a partir de D2D, Melton, ITMF, TPI y TRI."""
    partes: List[str] = []
    f = (perfil_fractal or {}).get("fila") or {}
    pcts = (perfil_fractal or {}).get("percentiles") or {}

    d2d = _safe_float(f.get("d2d_fractal"))
    itmf = _safe_float(f.get("indice_torrencialidad_itmf"))
    melton = _safe_float(f.get("numero_melton"))
    if not math.isnan(d2d):
        p_d2d = _safe_float(pcts.get("d2d_fractal"), 50.0)
        if d2d >= 1.35:
            partes.append(f"Red hidrográfica altamente disectada y ramificada (D2D={d2d:.4f}, percentil P{p_d2d:.0f} de su escala).")
        elif d2d >= 1.18:
            partes.append(f"Disección fluvial dendrítica moderada a consolidada (D2D={d2d:.4f}, percentil P{p_d2d:.0f}).")
        else:
            partes.append(f"Red lineal o estructuralmente controlada de baja ramificación (D2D={d2d:.4f}, percentil P{p_d2d:.0f}).")

    if not math.isnan(itmf):
        cat = str(f.get("categoria_torrencialidad") or "").strip()
        txt_m = f", Melton={melton:.3f}" if not math.isnan(melton) else ""
        partes.append(f"Respuesta torrencial I_TMF={itmf:.1f}/100 ({cat or 'evaluada'}{txt_m}).")

    if res_geoformas and res_geoformas.get("ok"):
        dom = res_geoformas.get("geoforma_dominante", "")
        dom_pct = _safe_float(res_geoformas.get("geoforma_dominante_pct"), 0.0)
        tri_med = _safe_float(res_geoformas.get("tri_medio"), 0.0)
        tri_cls = res_geoformas.get("tri_clase_riley", "")
        partes.append(
            f"Morfología local dominada por **{dom}** ({dom_pct:.1f}% del área) con rugosidad TRI media de "
            f"**{tri_med:.1f} m** (relieve *{tri_cls}* según Riley)."
        )

    return " ".join(partes) if partes else "Ejecuta el recorte DEM o selecciona una unidad indexada para obtener el diagnóstico integrado."


# ==============================================================================
# 2. MOTOR TPI (GEOFORMAS WEISS 2001) + TRI (RUGOSIDAD RILEY 1999) EN RAM
# ==============================================================================
def _estimar_tamano_pixel_m(meta: Optional[Dict[str, Any]], arr_shape: Tuple[int, int]) -> float:
    """Estima el tamaño medio de píxel en metros desde `meta['transform']` y `meta['crs']`."""
    try:
        if not meta or "transform" not in meta:
            return 30.0
        tf = meta["transform"]
        dx = abs(float(tf.a))
        dy = abs(float(tf.e))
        px_raw = 0.5 * (dx + dy)
        crs = meta.get("crs")
        is_geo = False
        if crs is not None:
            is_geo = bool(getattr(crs, "is_geographic", False)) or ("4326" in str(crs))
        elif px_raw < 0.05:
            is_geo = True
        if is_geo:
            return max(5.0, px_raw * 110900.0)
        return max(1.0, px_raw)
    except Exception:
        return 30.0


def _nan_uniform_filter(arr: np.ndarray, size: int) -> Tuple[np.ndarray, np.ndarray]:
    """Media y desviación estándar locales exactas ignorando NaN (convolución normalizada)."""
    from scipy.ndimage import uniform_filter

    valid = np.isfinite(arr)
    w = valid.astype(np.float64)
    z0 = np.where(valid, arr.astype(np.float64), 0.0)

    w_sum = uniform_filter(w, size=size, mode="nearest")
    z_sum = uniform_filter(z0, size=size, mode="nearest")
    z2_sum = uniform_filter(z0 * z0, size=size, mode="nearest")

    with np.errstate(divide="ignore", invalid="ignore"):
        mean = np.where(w_sum > 1e-6, z_sum / w_sum, np.nan)
        var = np.where(w_sum > 1e-6, np.maximum(0.0, (z2_sum / w_sum) - mean * mean), np.nan)
        std = np.sqrt(var)
    return mean, std


def _clasificar_tri_riley(tri_m: float) -> str:
    """Escala clásica de Riley et al. (1999) en metros de desnivel RMS."""
    if tri_m < 8.0:
        return "Nivelado / Muy suave"
    if tri_m < 16.0:
        return "Casi nivelado"
    if tri_m < 24.0:
        return "Ligeramente rugoso"
    if tri_m < 40.0:
        return "Moderadamente rugoso"
    if tri_m < 65.0:
        return "Intermediamente escarpado"
    if tri_m < 95.0:
        return "Altamente escarpado"
    return "Extremadamente escarpado"


def calcular_geoformas_tpi_y_tri(
    arr_elevacion: np.ndarray,
    meta: Optional[Dict[str, Any]] = None,
    radio_celdas: int = 7,
) -> Dict[str, Any]:
    """
    Calcula TPI estandarizado (6 Geoformas de Weiss, 2001) y TRI (Riley et al., 1999)
    en menos de 0.5 s sobre el DEM en RAM (con diezmado automático si excede 900 px).
    """
    if arr_elevacion is None or arr_elevacion.size < 25:
        return {"ok": False, "nota": "DEM insuficiente para clasificación TPI/TRI."}

    arr_in = np.asarray(arr_elevacion, dtype=np.float32)
    h0, w0 = arr_in.shape
    step = max(1, int(math.ceil(max(h0, w0) / 900.0)))
    arr = arr_in[::step, ::step].copy()
    valid = np.isfinite(arr) & (arr > -500.0) & (arr < 9000.0)
    n_val = int(np.count_nonzero(valid))
    if n_val < 25:
        return {"ok": False, "nota": "Sin píxeles válidos de elevación."}

    arr = np.where(valid, arr, np.nan)
    px_m = _estimar_tamano_pixel_m(meta, (h0, w0)) * float(step)
    ha_px = (px_m * px_m) / 10000.0

    # Pendiente en grados (llenando bordes NaN con la media local para evitar artefactos)
    z_fill = np.where(valid, arr, float(np.nanmedian(arr)))
    gy, gx = np.gradient(z_fill, px_m)
    slope_deg = np.degrees(np.arctan(np.hypot(gx, gy)))
    slope_deg = np.where(valid, slope_deg, np.nan)

    # TPI estandarizado (Weiss 2001)
    win = max(3, int(radio_celdas) * 2 + 1)
    z_mean, z_std = _nan_uniform_filter(arr, size=win)
    tpi_raw = arr - z_mean
    std_global = float(np.nanstd(tpi_raw))
    denom = np.where(np.isfinite(z_std) & (z_std > max(0.5, 0.15 * std_global)), z_std, max(1.0, std_global))
    tpi_z = np.where(valid, tpi_raw / denom, np.nan)

    # Clasificación en 6 Geoformas (1..6, 0 = nodata)
    geo_cls = np.zeros(arr.shape, dtype=np.uint8)
    geo_cls[valid & (tpi_z <= -1.0)] = 1
    geo_cls[valid & (tpi_z > -1.0) & (tpi_z <= -0.5)] = 2
    geo_cls[valid & (tpi_z > -0.5) & (tpi_z < 0.5) & (slope_deg < 6.0)] = 3
    geo_cls[valid & (tpi_z > -0.5) & (tpi_z < 0.5) & (slope_deg >= 6.0)] = 4
    geo_cls[valid & (tpi_z >= 0.5) & (tpi_z < 1.0)] = 5
    geo_cls[valid & (tpi_z >= 1.0)] = 6

    # TRI (Riley et al. 1999): raíz de la media de diferencias al cuadrado con 8 vecinos
    pad = np.pad(z_fill.astype(np.float64), 1, mode="edge")
    sum_sq = np.zeros_like(z_fill, dtype=np.float64)
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            if dy == 0 and dx == 0:
                continue
            nb = pad[1 + dy : 1 + dy + arr.shape[0], 1 + dx : 1 + dx + arr.shape[1]]
            diff = z_fill - nb
            sum_sq += diff * diff
    tri_arr = np.where(valid, np.sqrt(sum_sq / 8.0), np.nan).astype(np.float32)

    # Tabla resumen de geoformas
    filas_gf: List[Dict[str, Any]] = []
    for cid, nombre, color_hex, criterio in GEOFORMA_META:
        m_c = geo_cls == cid
        cnt = int(np.count_nonzero(m_c))
        pct = (cnt / float(n_val)) * 100.0
        area_ha = cnt * ha_px
        pend_m = float(np.nanmean(slope_deg[m_c])) if cnt > 0 else float("nan")
        elev_m = float(np.nanmean(arr[m_c])) if cnt > 0 else float("nan")
        filas_gf.append({
            "ID": cid,
            "Geoforma": nombre,
            "Color": color_hex,
            "Area_ha": round(area_ha, 2),
            "Porcentaje": round(pct, 1),
            "Pendiente_Media_deg": None if math.isnan(pend_m) else round(pend_m, 1),
            "Elevacion_Media_m": None if math.isnan(elev_m) else round(elev_m, 0),
            "Criterio_TPI": criterio,
        })
    df_gf = pd.DataFrame(filas_gf)
    row_dom = df_gf.sort_values("Porcentaje", ascending=False).iloc[0]

    tri_vals = tri_arr[valid]
    tri_med = float(np.nanmean(tri_vals))
    tri_p90 = float(np.nanpercentile(tri_vals, 90))
    tri_max = float(np.nanmax(tri_vals))

    return {
        "ok": True,
        "geo_cls": geo_cls,
        "tpi_z": tpi_z.astype(np.float32),
        "tri_arr": tri_arr,
        "df_geoformas": df_gf,
        "geoforma_dominante": str(row_dom["Geoforma"]),
        "geoforma_dominante_pct": float(row_dom["Porcentaje"]),
        "tri_medio": round(tri_med, 2),
        "tri_p90": round(tri_p90, 2),
        "tri_max": round(tri_max, 2),
        "tri_clase_riley": _clasificar_tri_riley(tri_med),
        "pixel_size_m": round(px_m, 1),
        "step_diezmado": int(step),
        "radio_celdas": int(radio_celdas),
    }


def _array_a_geotiff_bytes(
    arr: np.ndarray,
    meta: Optional[Dict[str, Any]],
    step: int = 1,
    nodata: float = 0.0,
) -> bytes:
    """Serializa una matriz 2D (geoformas o TRI) a GeoTIFF comprimido en memoria."""
    import rasterio
    from rasterio.io import MemoryFile
    from rasterio.transform import Affine

    m_out = dict(meta or {})
    h, w = arr.shape
    tf_orig = m_out.get("transform")
    if tf_orig is not None and step > 1:
        tf_new = Affine(tf_orig.a * step, tf_orig.b, tf_orig.c, tf_orig.d, tf_orig.e * step, tf_orig.f)
    else:
        tf_new = tf_orig
    m_out.update({
        "driver": "GTiff",
        "height": int(h),
        "width": int(w),
        "count": 1,
        "dtype": str(arr.dtype),
        "nodata": nodata,
        "compress": "deflate",
    })
    if tf_new is not None:
        m_out["transform"] = tf_new
    with MemoryFile() as memfile:
        with memfile.open(**m_out) as dst:
            dst.write(arr, 1)
        return memfile.read()


# ==============================================================================
# 3. REPORTE EJECUTIVO HTML -> PDF (SVG NATIVO, @MEDIA PRINT A4) Y EXCEL
# ==============================================================================
def construir_reporte_geomorfologia_html(
    nombre_territorio: str,
    perfil_fractal: Dict[str, Any],
    puente_7cd: Dict[str, Any],
    res_geoformas: Optional[Dict[str, Any]] = None,
    stats_dem: Optional[Dict[str, Any]] = None,
) -> str:
    """Genera una Ficha Geomorfológica y Fractal autocontenida lista para imprimir a PDF."""
    f_mat = (perfil_fractal or {}).get("fila") or {}
    pcts = (perfil_fractal or {}).get("percentiles") or {}
    f7c = (puente_7cd or {}).get("fase_7c") or {}
    f7d = (puente_7cd or {}).get("fase_7d") or {}
    st_d = stats_dem or {}
    fecha = datetime.now().strftime("%Y-%m-%d %H:%M")

    def _fmt(v: Any, dec: int = 2, suf: str = "") -> str:
        fv = _safe_float(v)
        return "—" if math.isnan(fv) else f"{fv:,.{dec}f}{suf}"

    # SVG 1: Percentiles frente a pares de la misma escala en Antioquia
    bars_pct = []
    y = 16
    for lbl, col in (
        ("Dimensión Fractal D2D", "d2d_fractal"),
        ("Pendiente media (%)", "pendiente_media_pct"),
        ("Densidad de drenaje Dd", "dd_km_km2"),
        ("Número de Melton", "numero_melton"),
        ("Torrencialidad I_TMF", "indice_torrencialidad_itmf"),
        ("Área crítica TWI (%)", "area_critica_inundacion_twi_pct"),
        ("Área crítica SPI (%)", "area_critica_torrencial_spi_pct"),
    ):
        if col not in pcts:
            continue
        p = _safe_float(pcts.get(col), 0.0)
        w = max(4.0, min(290.0, (p / 100.0) * 290.0))
        color = "#dc2626" if p >= 80 else ("#ea580c" if p >= 60 else ("#0f766e" if p >= 35 else "#0284c7"))
        bars_pct.append(
            f'<text x="4" y="{y+11}" font-size="10.5" fill="#1e293b">{_esc(lbl)}</text>'
            f'<rect x="190" y="{y}" width="{w:.1f}" height="14" rx="3" fill="{color}"/>'
            f'<text x="{197+w:.1f}" y="{y+11}" font-size="10.5" font-weight="700" fill="#0f172a">P{p:.0f}</text>'
        )
        y += 22
    svg_pct = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="100%" viewBox="0 0 540 {max(54, 18+len(bars_pct)*22)}" '
        f'style="background:#fff;border:1px solid #e2e8f0;border-radius:8px;padding:6px;">'
        + "".join(bars_pct)
        + "</svg>"
    ) if bars_pct else "<p style='font-size:0.82rem;color:#64748b;'>Unidad sin registro pareado en Matriz Maestra.</p>"

    # SVG 2 + Tabla de Geoformas TPI
    svg_gf = ""
    gf_rows_html = ""
    if res_geoformas and res_geoformas.get("ok"):
        df_gf = res_geoformas["df_geoformas"]
        bars_gf = []
        yg = 16
        for _, r in df_gf.iterrows():
            pct_v = _safe_float(r["Porcentaje"], 0.0)
            wg = max(3.0, min(290.0, (pct_v / 100.0) * 290.0))
            bars_gf.append(
                f'<text x="4" y="{yg+11}" font-size="10.5" fill="#1e293b">{_esc(r["Geoforma"])}</text>'
                f'<rect x="190" y="{yg}" width="{wg:.1f}" height="14" rx="3" fill="{_esc(r["Color"])}"/>'
                f'<text x="{197+wg:.1f}" y="{yg+11}" font-size="10.5" font-weight="700" fill="#0f172a">{pct_v:.1f}% ({_fmt(r["Area_ha"], 1, " ha")})</text>'
            )
            yg += 22
            gf_rows_html += (
                f"<tr><td><span style='display:inline-block;width:10px;height:10px;background:{_esc(r['Color'])};border-radius:2px;margin-right:6px;'></span>"
                f"<b>{_esc(r['Geoforma'])}</b></td>"
                f"<td>{_fmt(r['Area_ha'], 1)}</td><td>{pct_v:.1f}%</td>"
                f"<td>{_fmt(r['Pendiente_Media_deg'], 1, '°')}</td>"
                f"<td>{_fmt(r['Elevacion_Media_m'], 0, ' m')}</td>"
                f"<td>{_esc(r['Criterio_TPI'])}</td></tr>"
            )
        svg_gf = (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="100%" viewBox="0 0 600 {max(54, 18+len(bars_gf)*22)}" '
            f'style="background:#fff;border:1px solid #e2e8f0;border-radius:8px;padding:6px;">'
            + "".join(bars_gf)
            + "</svg>"
        )

    diag_txt = re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", generar_diagnostico_geomorfologico_texto(perfil_fractal, res_geoformas))
    diag_txt = re.sub(r"\*([^*]+)\*", r"<i>\1</i>", diag_txt)

    tri_line = (
        f"TRI medio: <b>{_fmt(res_geoformas.get('tri_medio'), 1, ' m')}</b> · "
        f"P90: <b>{_fmt(res_geoformas.get('tri_p90'), 1, ' m')}</b> · "
        f"Clasificación Riley: <b>{_esc(res_geoformas.get('tri_clase_riley'))}</b>"
    ) if (res_geoformas and res_geoformas.get("ok")) else "TRI no calculado."

    return f"""<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="utf-8"/>
<title>Ficha Geomorfológica y Fractal — {_esc(nombre_territorio)}</title>
<style>
  @page {{ size: A4 landscape; margin: 11mm; }}
  * {{ box-sizing: border-box; }}
  body {{ font-family: "Segoe UI", Arial, sans-serif; color: #0f172a; margin: 0; padding: 16px; background: #fff; line-height: 1.4; }}
  .hdr {{ border-bottom: 3px solid #0f766e; padding-bottom: 8px; margin-bottom: 12px; display: flex; justify-content: space-between; align-items: flex-end; }}
  h1 {{ margin: 0; font-size: 1.28rem; }}
  h2 {{ font-size: 0.96rem; color: #0f766e; margin: 12px 0 6px 0; border-bottom: 1px solid #e2e8f0; padding-bottom: 2px; }}
  .kpis {{ display: grid; grid-template-columns: repeat(5, 1fr); gap: 8px; margin: 10px 0; }}
  .kpi {{ border: 1px solid #cbd5e1; border-top: 3px solid #0f766e; border-radius: 7px; padding: 7px 9px; background: #f8fafc; }}
  .lbl {{ font-size: 0.69rem; color: #475569; text-transform: uppercase; }}
  .val {{ font-size: 1.08rem; font-weight: 700; margin-top: 2px; }}
  .diag {{ background: #f0fdfa; border: 1px solid #99f6e4; border-left: 4px solid #0d9488; border-radius: 7px; padding: 8px 11px; font-size: 0.82rem; margin: 8px 0; }}
  .two {{ display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 0.75rem; margin-top: 6px; }}
  th, td {{ border: 1px solid #e2e8f0; padding: 5px 7px; text-align: left; }}
  th {{ background: #0f172a; color: #fff; }}
  tr:nth-child(even) {{ background: #f8fafc; }}
  .foot {{ margin-top: 12px; font-size: 0.7rem; color: #64748b; border-top: 1px solid #e2e8f0; padding-top: 5px; display: flex; justify-content: space-between; }}
  @media print {{ body {{ padding: 0; }} tr {{ page-break-inside: avoid; }} }}
</style>
</head>
<body>
  <div class="hdr">
    <div>
      <h1>🏔️ Ficha Geomorfológica, Fractal y Geoformas — {_esc(nombre_territorio)}</h1>
      <div style="font-size:0.8rem;color:#475569;">SIHCLI-POTER · Matriz Maestra Fractal + Geoformas TPI/TRI + Puente Fases 7C/7D</div>
    </div>
    <div style="font-size:0.75rem;color:#475569;text-align:right;">
      <b>Generado:</b> {_esc(fecha)}<br/>
      <b>Escala ref.:</b> {_esc(f_mat.get("nivel_analisis") or "DEM Local")} ({int(perfil_fractal.get("n_pares", 0))} pares)
    </div>
  </div>

  <div class="kpis">
    <div class="kpi"><div class="lbl">Dimensión Fractal D2D</div><div class="val">{_fmt(f_mat.get("d2d_fractal"), 4)}</div></div>
    <div class="kpi"><div class="lbl">Ajuste R² / Strahler</div><div class="val">{_fmt(f_mat.get("r2_fractal"), 4)} · Ord. {_esc(f_mat.get("orden_strahler") or "—")}</div></div>
    <div class="kpi"><div class="lbl">Relieve / Pendiente</div><div class="val">{_fmt(f_mat.get("relieve_m") or st_d.get("relieve_m"), 0, " m")} · {_fmt(f_mat.get("pendiente_media_pct"), 1, "%")}</div></div>
    <div class="kpi"><div class="lbl">Índice Torrencial I_TMF</div><div class="val">{_fmt(f_mat.get("indice_torrencialidad_itmf"), 1, "/100")}</div></div>
    <div class="kpi"><div class="lbl">Rugosidad TRI (Riley)</div><div class="val">{_fmt((res_geoformas or {}).get("tri_medio"), 1, " m")}</div></div>
  </div>

  <div class="diag">{diag_txt}<br/>{tri_line}</div>

  <div class="two">
    <div>
      <h2>1. Percentiles frente a Antioquia ({_esc(f_mat.get("nivel_analisis") or "escala")})</h2>
      {svg_pct}
    </div>
    <div>
      <h2>2. Distribución de Geoformas TPI (Weiss, 2001)</h2>
      {svg_gf}
    </div>
  </div>

  <h2>3. Tabla de Unidades Geomorfológicas (TPI) y Síntesis Tectónica 7C/7D</h2>
  <table>
    <thead><tr><th>Geoforma</th><th>Área (ha)</th><th>% Área</th><th>Pend. Media</th><th>Elev. Media</th><th>Criterio Morfométrico</th></tr></thead>
    <tbody>{gf_rows_html}</tbody>
  </table>

  <table>
    <thead><tr><th>Indicador Integrado</th><th>Valor</th><th>Interpretación Técnica</th></tr></thead>
    <tbody>
      <tr><td>Densidad de Drenaje Dd / Horton Rb</td><td>{_fmt(f_mat.get("dd_km_km2"), 2, " km/km²")} · Rb={_fmt(f_mat.get("rb_horton"), 2)}</td><td>Eficiencia de evacuación y bifurcación de la red</td></tr>
      <tr><td>Número de Melton / TWI / SPI Crítico</td><td>{_fmt(f_mat.get("numero_melton"), 3)} · TWI={_fmt(f_mat.get("area_critica_inundacion_twi_pct"), 1, "%")} · SPI={_fmt(f_mat.get("area_critica_torrencial_spi_pct"), 1, "%")}</td><td>Potencial de avenidas torrenciales y saturación</td></tr>
      <tr><td>Fase 7C (Knickpoints / k_sn P90 / Δα)</td><td>{_esc(f7c.get("n_knickpoints", "—"))} / {_fmt(f7c.get("ksn_p90"), 1)} / {_fmt(f7c.get("delta_alpha"), 3)}</td><td>Anomalías de perfil fluvial y discordancias ({_esc(f7c.get("n_discordancias", "—"))})</td></tr>
      <tr><td>Fase 7D (Recarga GWP / Humedales HAND)</td><td>{_fmt(f7d.get("area_recarga_prioritaria_ha"), 1, " ha")} / {_fmt(f7d.get("area_humedal_total_ha"), 1, " ha")}</td><td>Infraestructura azul y recarga acuífera prioritaria</td></tr>
    </tbody>
  </table>

  <div class="foot">
    <span>SIHCLI-POTER v2 · Geomorfología Cuantitativa, Fractal y Tectónica</span>
    <span>Cota DEM: {_fmt(st_d.get("min_el"), 0)}–{_fmt(st_d.get("max_el"), 0)} msnm (media {_fmt(st_d.get("mean_el"), 0)} m)</span>
  </div>
</body>
</html>"""


def exportar_geomorfologia_excel_bytes(
    perfil_fractal: Dict[str, Any],
    puente_7cd: Dict[str, Any],
    res_geoformas: Optional[Dict[str, Any]] = None,
) -> bytes:
    buf = io.BytesIO()
    f_mat = (perfil_fractal or {}).get("fila") or {}
    pcts = (perfil_fractal or {}).get("percentiles") or {}
    f7c = (puente_7cd or {}).get("fase_7c") or {}
    f7d = (puente_7cd or {}).get("fase_7d") or {}

    fila_mat = {**f_mat, **{f"percentil_{k}": v for k, v in pcts.items()}}
    fila_7cd = {
        **{f"7c_{k}": v for k, v in f7c.items() if not isinstance(v, (list, dict))},
        **{f"7d_{k}": v for k, v in f7d.items() if not isinstance(v, (list, dict))},
    }
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        pd.DataFrame([fila_mat] if fila_mat else [{"nota": "Sin registro"}]).to_excel(
            writer, sheet_name="Perfil_Fractal_Matriz", index=False
        )
        if res_geoformas and res_geoformas.get("ok"):
            res_geoformas["df_geoformas"].drop(columns=["Color"], errors="ignore").to_excel(
                writer, sheet_name="Geoformas_TPI_TRI", index=False
            )
        pd.DataFrame([fila_7cd] if fila_7cd else [{"nota": "Sin puente 7C/7D activo"}]).to_excel(
            writer, sheet_name="Puente_7CD", index=False
        )
    return buf.getvalue()


# ==============================================================================
# 4. INTERFAZ PRINCIPAL DE LA 9.ª PESTAÑA EN `05_🏔️_Geomorfologia.py`
# ==============================================================================
def render_tab_geomorfologia_fractal(
    nombre_zona: str,
    arr_elevacion: np.ndarray,
    meta: Optional[Dict[str, Any]] = None,
    gdf_zona: Optional[Any] = None,
    min_el: Optional[float] = None,
    max_el: Optional[float] = None,
    mean_el: Optional[float] = None,
) -> None:
    """Renderiza la pestaña completa `🔬 Fractal, Geoformas & SGC` dentro de `05_🏔️_Geomorfologia.py`."""
    import plotly.graph_objects as go
    import streamlit as st

    slug = re.sub(r"[^A-Za-z0-9_]", "_", str(nombre_zona or "Territorio")).strip("_")[:28] or "Territorio"
    stats_dem = {
        "min_el": min_el,
        "max_el": max_el,
        "mean_el": mean_el,
        "relieve_m": (float(max_el) - float(min_el)) if (min_el is not None and max_el is not None) else None,
    }

    st.subheader(f"🔬 Geomorfología Cuantitativa, Fractal y Geoformas — {nombre_zona}")
    st.caption(
        "Conecta el DEM en memoria con `public.matriz_maestra_fractal` (cobertura 100% cuencas/mpios), "
        "clasificación de geoformas TPI + rugosidad TRI, puente tectónico Fases 7C/7D y cartografía oficial SGC."
    )

    # --- A. FIRMA OFICIAL EN MATRIZ MAESTRA FRACTAL + PERCENTILES ANTIOQUIA ---
    perfil = consultar_perfil_fractal_unidad(nombre_zona)
    if perfil.get("encontrado"):
        f_mat = perfil["fila"]
        pcts = perfil["percentiles"]
        n_pares = int(perfil.get("n_pares", 0))
        niv_lbl = str(f_mat.get("nivel_analisis") or "")

        k1, k2, k3, k4, k5, k6 = st.columns(6)
        k1.metric(
            "📐 D2D Fractal",
            f"{_safe_float(f_mat.get('d2d_fractal'), 0.0):.4f}" if f_mat.get("d2d_fractal") is not None else "—",
            f"P{pcts['d2d_fractal']:.0f} vs {niv_lbl}" if "d2d_fractal" in pcts else None,
        )
        k2.metric(
            "📈 Ajuste R²",
            f"{_safe_float(f_mat.get('r2_fractal'), 0.0):.4f}" if f_mat.get("r2_fractal") is not None else "—",
            f"Lac. {_safe_float(f_mat.get('lacunaridad'), 0.0):.2f}" if f_mat.get("lacunaridad") is not None else None,
        )
        k3.metric(
            "🌊 Strahler / Rb",
            f"Ord. {f_mat.get('orden_strahler') or '—'}",
            f"Rb={_safe_float(f_mat.get('rb_horton'), 0.0):.2f}" if f_mat.get("rb_horton") is not None else None,
        )
        k4.metric(
            "🕸️ Dd (km/km²)",
            f"{_safe_float(f_mat.get('dd_km_km2'), 0.0):.2f}" if f_mat.get("dd_km_km2") is not None else "—",
            f"P{pcts['dd_km_km2']:.0f}" if "dd_km_km2" in pcts else None,
        )
        k5.metric(
            "⚡ I_TMF",
            f"{_safe_float(f_mat.get('indice_torrencialidad_itmf'), 0.0):.1f}/100" if f_mat.get("indice_torrencialidad_itmf") is not None else "—",
            str(f_mat.get("categoria_torrencialidad") or "")[:18] or None,
        )
        k6.metric(
            "💧 TWI / SPI Crít.",
            f"{_safe_float(f_mat.get('area_critica_inundacion_twi_pct'), 0.0):.1f}% / {_safe_float(f_mat.get('area_critica_torrencial_spi_pct'), 0.0):.1f}%",
            f"Melton {_safe_float(f_mat.get('numero_melton'), 0.0):.3f}" if f_mat.get("numero_melton") is not None else None,
        )

        if pcts:
            lbl_map = [
                ("D2D Fractal", "d2d_fractal"),
                ("Pendiente media", "pendiente_media_pct"),
                ("Densidad drenaje Dd", "dd_km_km2"),
                ("Número de Melton", "numero_melton"),
                ("Torrencialidad I_TMF", "indice_torrencialidad_itmf"),
                ("Inundación TWI (%)", "area_critica_inundacion_twi_pct"),
                ("Torrencialidad SPI (%)", "area_critica_torrencial_spi_pct"),
            ]
            xs, ys, cols_b = [], [], []
            for lb, k_c in lbl_map:
                if k_c in pcts:
                    pv = pcts[k_c]
                    xs.append(pv)
                    ys.append(lb)
                    cols_b.append("#dc2626" if pv >= 80 else ("#ea580c" if pv >= 60 else ("#0f766e" if pv >= 35 else "#0284c7")))
            fig_pct = go.Figure(go.Bar(
                x=xs,
                y=ys,
                orientation="h",
                marker_color=cols_b,
                text=[f"P{v:.0f}" for v in xs],
                textposition="outside",
            ))
            fig_pct.update_layout(
                title=f"Posición Percentil de {f_mat.get('unidad_analisis')} frente a {n_pares:,} pares ({niv_lbl})",
                xaxis=dict(range=[0, 110], title="Percentil en Antioquia (0–100)"),
                yaxis=dict(autorange="reversed"),
                height=265,
                margin=dict(l=10, r=20, t=38, b=30),
            )
            st.plotly_chart(fig_pct, use_container_width=True)
    else:
        st.info(
            f"ℹ️ **{nombre_zona}** no tiene aún una fila exacta en `public.matriz_maestra_fractal`, "
            "pero el análisis local de Geoformas TPI, Rugosidad TRI y SGC se calcula directamente sobre tu DEM activo."
        )

    st.markdown("---")

    # --- B. GEOFORMAS TPI (WEISS 2001) + RUGOSIDAD TRI (RILEY 1999) ---
    st.markdown("#### ⛰️ Clasificación Automática de Geoformas (TPI) y Rugosidad del Terreno (TRI)")
    c_sl1, c_sl2 = st.columns([1.4, 2.6])
    radio_tpi = c_sl1.slider(
        "Escala de vecindad TPI (celdas DEM):",
        min_value=3,
        max_value=21,
        value=7,
        step=2,
        key=f"geo_tpi_rad_{slug}",
        help="Radios pequeños (3–5) resaltan micro-geoformas y quebradas; radios amplios (11–21) resaltan divisorias y grandes valles.",
    )
    res_gf = calcular_geoformas_tpi_y_tri(arr_elevacion, meta=meta, radio_celdas=int(radio_tpi))
    c_sl2.info(generar_diagnostico_geomorfologico_texto(perfil, res_gf))

    if res_gf.get("ok"):
        df_gf = res_gf["df_geoformas"]
        g1, g2, g3, g4 = st.columns(4)
        g1.metric("Geoforma Dominante", res_gf["geoforma_dominante"], f"{res_gf['geoforma_dominante_pct']:.1f}% del área")
        g2.metric("TRI Medio (Riley)", f"{res_gf['tri_medio']:.1f} m", res_gf["tri_clase_riley"])
        g3.metric("TRI Percentil 90", f"{res_gf['tri_p90']:.1f} m", f"Máx. {res_gf['tri_max']:.1f} m")
        g4.metric("Resolución efectiva", f"{res_gf['pixel_size_m']:.0f} m/px", f"Ventana {2*radio_tpi+1}×{2*radio_tpi+1}")

        col_m1, col_m2 = st.columns([1.35, 1.0])
        with col_m1:
            geo_vis = np.where(res_gf["geo_cls"] == 0, np.nan, res_gf["geo_cls"].astype(float))
            # Diezmar solo para visualización rápida Plotly (<= 350 px)
            h_g, w_g = geo_vis.shape
            st_v = max(1, int(math.ceil(max(h_g, w_g) / 350.0)))
            colorscale_gf = [
                [0.00, "#1d4ed8"], [0.16, "#1d4ed8"],
                [0.17, "#0d9488"], [0.33, "#0d9488"],
                [0.34, "#84cc16"], [0.50, "#84cc16"],
                [0.51, "#eab308"], [0.66, "#eab308"],
                [0.67, "#f97316"], [0.83, "#f97316"],
                [0.84, "#b91c1c"], [1.00, "#b91c1c"],
            ]
            fig_gf = go.Figure(go.Heatmap(
                z=geo_vis[::st_v, ::st_v][::-1, :],
                zmin=1,
                zmax=6,
                colorscale=colorscale_gf,
                colorbar=dict(
                    title="Geoforma",
                    tickvals=[1.4, 2.2, 3.0, 3.9, 4.7, 5.6],
                    ticktext=["Valle", "Lad. Baja", "Planicie", "Lad. Media", "Lad. Alta", "Filo/Cresta"],
                ),
                hovertemplate="Clase TPI: %{z:.0f}<extra></extra>",
            ))
            fig_gf.update_layout(
                title="Mapa de Unidades Geomorfológicas (TPI Weiss)",
                xaxis=dict(visible=False),
                yaxis=dict(visible=False, scaleanchor="x", scaleratio=1),
                height=390,
                margin=dict(l=6, r=6, t=36, b=6),
            )
            st.plotly_chart(fig_gf, use_container_width=True)

        with col_m2:
            fig_bar = go.Figure(go.Bar(
                x=df_gf["Porcentaje"],
                y=df_gf["Geoforma"],
                orientation="h",
                marker_color=df_gf["Color"],
                text=[f"{p:.1f}% ({a:,.0f} ha)" for p, a in zip(df_gf["Porcentaje"], df_gf["Area_ha"])],
                textposition="auto",
            ))
            fig_bar.update_layout(
                title="Distribución Superficial (% y ha)",
                xaxis=dict(title="% del territorio", range=[0, max(35.0, float(df_gf["Porcentaje"].max()) * 1.25)]),
                yaxis=dict(autorange="reversed"),
                height=220,
                margin=dict(l=6, r=10, t=34, b=24),
            )
            st.plotly_chart(fig_bar, use_container_width=True)
            st.dataframe(
                df_gf[["Geoforma", "Area_ha", "Porcentaje", "Pendiente_Media_deg", "Elevacion_Media_m"]],
                width="stretch",
                hide_index=True,
            )

    st.markdown("---")

    # --- C. PUENTE TECTÓNICO 7C/7D + VISOR GEOLÓGICO SGC OFICIAL (WMS v4) ---
    st.markdown("#### 🪨 Geología SGC (V2023 · Antioquia · Amenaza Mov. Masa 100K) y Puente Tectónico 7C/7D")
    puente: Dict[str, Any] = {}
    try:
        from modules.fractal_sbn_bridge import cargar_estado_puente_7cd, construir_tarjeta_puente_arcoiris_html
        puente = cargar_estado_puente_7cd(st.session_state, nombre_territorio_actual=nombre_zona)
        if puente and (puente.get("fase_7c") or puente.get("fase_7d")):
            st.markdown(construir_tarjeta_puente_arcoiris_html(puente, nombre_territorio=nombre_zona), unsafe_allow_html=True)
        else:
            st.caption(
                "💡 Si ejecutas **Fase 7C (Geo-Fractal)** o **Fase 7D (Humedales y Acuíferos)** en `🍃 Biodiversidad`, "
                "los *knickpoints*, discordancias litológicas y zonas de recarga GWP aparecerán automáticamente sobre este mapa."
            )
    except Exception:
        pass

    if gdf_zona is not None and not gdf_zona.empty:
        try:
            import folium
            from streamlit_folium import st_folium
            from modules.fractal_wms_legend import agregar_capas_sgc_wms_a_mapa, agregar_leyenda_dinamica_folium

            g4326 = gdf_zona.to_crs(epsg=4326) if (gdf_zona.crs and gdf_zona.crs.to_epsg() != 4326) else gdf_zona.set_crs(epsg=4326, allow_override=True)
            b = g4326.total_bounds
            lat_c = 0.5 * (b[1] + b[3])
            lon_c = 0.5 * (b[0] + b[2])

            m = folium.Map(location=[lat_c, lon_c], zoom_start=12, tiles=None, control_scale=True)
            folium.TileLayer(tiles="OpenStreetMap", name="🗺️ Callejero (OpenStreetMap)", overlay=False, control=True, show=False).add_to(m)
            folium.TileLayer(
                tiles="https://tile.opentopomap.org/{z}/{x}/{y}.png",
                attr="© OpenTopoMap",
                name="⛰️ Topográfico (OpenTopoMap)",
                overlay=False,
                control=True,
                show=True,
                max_zoom=17,
            ).add_to(m)
            folium.TileLayer(
                tiles="https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
                attr="Esri",
                name="🛰️ Satélite (Esri)",
                overlay=False,
                control=True,
                show=False,
            ).add_to(m)

            # Límite territorial
            g_lim = g4326[["geometry"]].copy()
            folium.GeoJson(
                g_lim.__geo_interface__,
                name=f"📐 Límite {nombre_zona}",
                style_function=lambda _: {"fillColor": "#0f766e", "color": "#0f172a", "weight": 2.4, "fillOpacity": 0.06},
            ).add_to(m)

            # Capas WMS oficiales SGC (V2023 + Geología Antioquia + Amenaza Mov. Masa 100K Capa 3)
            agregar_capas_sgc_wms_a_mapa(m, incluir_mov_masa=True, opacidad_geo=0.62, opacidad_mm=0.58)

            secciones_leg: List[Dict[str, Any]] = [{
                "titulo": "Contexto Geomorfológico",
                "match": f"Límite {nombre_zona}",
                "visible_inicial": True,
                "items": [{"color": "#0f172a", "forma": "line", "label": f"Límite {nombre_zona}"}],
            }]

            # Superponer Knickpoints 7C si existen en el puente y coinciden con la zona
            f7c = (puente or {}).get("fase_7c") or {}
            kps = f7c.get("knickpoints") or []
            if kps and puente.get("coincide_territorio", True):
                fg_kp = folium.FeatureGroup(name="🔺 Knickpoints Tectónicos / Litológicos (7C)", show=True)
                for kp in kps[:80]:
                    folium.CircleMarker(
                        location=[float(kp["lat"]), float(kp["lon"])],
                        radius=5,
                        color="#7f1d1d",
                        fill=True,
                        fill_color="#ef4444",
                        fill_opacity=0.88,
                        tooltip=f"Knickpoint 7C · k_sn={kp.get('ksn', 0):.1f} · Z={kp.get('elev_m', 0):.0f} m",
                    ).add_to(fg_kp)
                fg_kp.add_to(m)
                secciones_leg.append({
                    "titulo": "Alertas Tectónicas 7C",
                    "match": "Knickpoints",
                    "visible_inicial": True,
                    "items": [{"color": "#ef4444", "borde": "#7f1d1d", "forma": "circle", "label": f"Knickpoints 7C ({len(kps)})"}],
                })

            agregar_leyenda_dinamica_folium(
                m,
                titulo="Geomorfología & SGC",
                subtitulo="Activa capas WMS SGC arriba a la derecha",
                secciones=secciones_leg,
            )
            folium.LayerControl(collapsed=False).add_to(m)
            st_folium(m, height=450, width=None, returned_objects=[], key=f"map_geo_sgc_{slug}")
        except Exception as exc_m:
            st.caption(f"Visor geológico SGC no disponible en esta sesión ({exc_m}).")

    st.markdown("---")

    # --- D. EXPORTACIÓN EJECUTIVA (HTML -> PDF, EXCEL, GEOTIFFS TPI/TRI) ---
    st.markdown("#### 📥 Exportación Ejecutiva de Geomorfología Cuantitativa")
    e1, e2, e3, e4 = st.columns(4)
    e1.download_button(
        "🖨️ Ficha Geomorfológica (HTML → PDF)",
        data=construir_reporte_geomorfologia_html(
            nombre_territorio=nombre_zona,
            perfil_fractal=perfil,
            puente_7cd=puente,
            res_geoformas=res_gf,
            stats_dem=stats_dem,
        ).encode("utf-8"),
        file_name=f"Ficha_Geomorfologia_Fractal_{slug}.html",
        mime="text/html",
        type="primary",
        width="stretch",
        key=f"dl_geo9_html_{slug}",
    )
    e2.download_button(
        "📊 Libro Geomorfológico (.xlsx)",
        data=exportar_geomorfologia_excel_bytes(perfil, puente, res_geoformas=res_gf),
        file_name=f"Geomorfologia_Fractal_{slug}.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        width="stretch",
        key=f"dl_geo9_xlsx_{slug}",
    )
    if res_gf.get("ok") and meta:
        try:
            tif_gf = _array_a_geotiff_bytes(res_gf["geo_cls"], meta, step=res_gf["step_diezmado"], nodata=0)
            e3.download_button(
                "🗺️ Geoformas TPI (.tif)",
                data=tif_gf,
                file_name=f"Geoformas_TPI_{slug}.tif",
                mime="image/tiff",
                width="stretch",
                key=f"dl_geo9_tpi_{slug}",
            )
            tri_clean = np.where(np.isfinite(res_gf["tri_arr"]), res_gf["tri_arr"], -9999.0).astype(np.float32)
            tif_tri = _array_a_geotiff_bytes(tri_clean, meta, step=res_gf["step_diezmado"], nodata=-9999.0)
            e4.download_button(
                "⛰️ Rugosidad TRI (.tif)",
                data=tif_tri,
                file_name=f"Rugosidad_TRI_{slug}.tif",
                mime="image/tiff",
                width="stretch",
                key=f"dl_geo9_tri_{slug}",
            )
        except Exception:
            e3.caption("GeoTIFF TPI no disponible")
            e4.caption("GeoTIFF TRI no disponible")
