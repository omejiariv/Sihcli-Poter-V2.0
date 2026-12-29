# frontend/modules/fractal_library_ui.py
"""
Fase 7A + 7B — Interfaz Estructural de la Biblioteca de Alejandría
(Catálogo Fractal Clasificado de Doble Eje + Publicador Masivo de Redes Hídricas
+ Enrutador Multi-Fuente + Correspondencia Fractal de Coberturas Cob2026).

Ofrece 6 vistas integradas en una sola arquitectura modular:
  1. 🏛️ Salas por Tipología (100–900) — Estantería completa sin cortes, galería
     deduplicada con miniaturas heredadas del Laboratorio y Biblioteca, filtro por
     escala/nivel de unidad y descargas Excel / Cuaderno HTML→PDF / CSV.
  2. 🌳 Árbol Territorial e IDEAM (Expedientes) — Cascada completa administrativa
     (`Subregión → CAR → Municipio → Comuna → Barrio/Vereda`) e hidrográfica IDEAM
     (`AH → ZH → SZH → NSS1 → NSS2 → NSS3`) con expediente multi-tipología imprimible.
  3. ⚠️ Sala de Riesgos Naturales (900 · RIE) — Filtro por escala territorial y
     sub-amenaza (Torrencialidad, Inundación TWI, Movimientos en Masa), gráfico
     Melton vs. I_TMF con opción de enfoque para cuencas y Dossier de Riesgos.
  4. 📥 Archivar y Autoclasificar (PostGIS) — Selectores reactivos fuera del form
     (`Sala` → `Sub-colección`) + autoclasificación espacial `ST_Intersects`.
  5. 🏭 Generador Masivo de Redes (7B) — Enrutador automático Multi-Fuente (GeoMedellín
     LiDAR / DEM Local / FABDEM / MERIT), generación incremental de láminas PNG HD,
     publicación en Supabase Storage + PostGIS y descarga en paquete `.zip`.
  6. 🗺️ Fractales de Coberturas Cob2026 (7B) — Firmas fractales ($D_{2D}$, $D_{borde}$,
     Lacunaridad $\Lambda$, parches) por cobertura (Bosques, Pastos, Cultivos, Minería,
     Urbano, Agua) con archivado 1-clic en la Sala `500 · PAI`.
"""

from __future__ import annotations

import base64
import html
import math
import os
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

try:
    from modules import fractal_aleph_ingest as fai
    from modules import fractal_batch_publisher as fbp
    from modules import fractal_geo_extremes as fgeo
    from modules import fractal_hydro_groundwater as fhgw
    from modules import fractal_hydro_risk_ui as fhr_ui
    from modules import fractal_library_db as flib
except ImportError:
    import fractal_aleph_ingest as fai
    import fractal_batch_publisher as fbp
    import fractal_geo_extremes as fgeo
    import fractal_hydro_groundwater as fhgw
    import fractal_library_db as flib
    fhr_ui = None


@st.cache_data(show_spinner=False, ttl=300)
def _cargar_catalogo_cacheado(
    incluir_matriz: bool = True,
    incluir_lab: bool = True,
) -> Tuple[pd.DataFrame, Dict[str, int], Optional[str]]:
    return flib.cargar_catalogo_unificado_biblioteca(
        incluir_matriz_maestra=incluir_matriz,
        incluir_fichas_lab=incluir_lab,
    )


@st.cache_data(show_spinner=False, ttl=1800)
def _cargar_atributos_cuencas_cache(
    attr_cols: Tuple[str, ...],
    col_filtro: Optional[str] = None,
    valor_filtro: Optional[str] = None,
) -> Tuple[pd.DataFrame, Optional[str]]:
    """Carga solo atributos de `public.cuencas` (sin geometrías) en <150 ms sin saturar SSL."""
    try:
        from modules import fractal_matriz_db as fmdb
    except ImportError:
        import fractal_matriz_db as fmdb
    return fmdb.cargar_atributos_tabla_postgis(
        tabla="cuencas",
        attr_cols=list(attr_cols),
        col_filtro=col_filtro,
        valor_filtro=valor_filtro,
        limit=5000,
    )


def _resolver_columna_sql_y_valores_lote(
    df_attrs: pd.DataFrame,
    col_nom_pub: str,
    lista_lote: List[str],
) -> Tuple[str, List[str]]:
    """
    Traduce las etiquetas del lote (p. ej. `cuenca_nss3_unica`: `Q. La Honda (2308-01-04-24)`)
    a la columna física real en `public.cuencas` (`nss3`) y sus valores exactos para traer
    ÚNICAMENTE las 10–40 geometrías del lote mediante `WHERE col IN (...)`.
    """
    col_map_l = {c.lower(): c for c in df_attrs.columns}
    pares_comp = {
        "cuenca_nss3_unica": "nss3",
        "cuenca_nss2_unica": "nss2",
        "cuenca_nss1_unica": "nss1",
        "cuenca_unica": "id_cuenca",
    }
    sub_df = df_attrs[df_attrs[col_nom_pub].fillna("Sin nombre").astype(str).str.strip().isin(set(lista_lote))]

    if col_nom_pub in pares_comp and pares_comp[col_nom_pub] in col_map_l:
        col_sql = col_map_l[pares_comp[col_nom_pub]]
        vals = sorted(sub_df[col_sql].dropna().astype(str).str.strip().replace("", pd.NA).dropna().unique().tolist())
        return col_sql, vals

    col_sql = col_nom_pub
    vals = sorted(sub_df[col_sql].dropna().astype(str).str.strip().replace("", pd.NA).dropna().unique().tolist())
    return col_sql, vals


def _resolver_rasters_biblioteca(
    path_dem: Optional[str] = None,
    path_cov: Optional[str] = None,
    necesita_dem: bool = True,
    necesita_cov: bool = True,
) -> Tuple[Optional[str], Optional[str]]:
    """Localiza DEM y Cob2026 usando caché local, sesión o Smart Cache Cloud Native."""
    rasters = fai.localizar_rasters_sihcli(
        path_cov_hint=path_cov or st.session_state.get("path_cov_fractal_cache"),
        path_dem_hint=path_dem or st.session_state.get("path_dem_fractal_cache"),
        session_state=dict(st.session_state),
    )
    p_dem = rasters.get("path_dem")
    p_cov = rasters.get("path_cov")

    url_dem_cfg, url_cov_cfg = None, None
    try:
        from modules.config import Config
        url_dem_cfg = getattr(Config, "DEM_FILE_PATH", None)
        url_cov_cfg = getattr(Config, "LAND_COVER_RASTER_PATH", None) or getattr(Config, "COB_FILE_PATH", None)
    except Exception:
        pass

    try:
        from modules.hydro_physics import download_raster_secure
    except Exception:
        download_raster_secure = None

    if necesita_dem and not p_dem and download_raster_secure is not None and url_dem_cfg:
        p_dem = download_raster_secure(url_dem_cfg)
        if p_dem:
            st.session_state["path_dem_fractal_cache"] = p_dem

    if necesita_cov and not p_cov and download_raster_secure is not None and url_cov_cfg:
        p_cov = download_raster_secure(url_cov_cfg)
        if p_cov:
            st.session_state["path_cov_fractal_cache"] = p_cov

    return p_dem, p_cov


def _centroide_poligono_seguro(gdf_aleph: Any) -> Tuple[float, float]:
    """Extrae `(lat, lon)` WGS84 aproximado del polígono activo de Aleph."""
    if gdf_aleph is not None and not getattr(gdf_aleph, "empty", True):
        try:
            z = gdf_aleph.copy()
            if z.crs is None:
                z = z.set_crs(epsg=4326)
            elif z.crs.to_epsg() != 4326:
                z = z.to_crs("+proj=longlat +datum=WGS84 +no_defs")
            b = z.total_bounds
            return round(0.5 * (float(b[1]) + float(b[3])), 6), round(0.5 * (float(b[0]) + float(b[2])), 6)
        except Exception:
            pass
    return 6.251840, -75.563590


def _b64_png(png_bytes: bytes) -> str:
    return base64.b64encode(png_bytes).decode("ascii")


def _calcular_zoom_mercator_fit(
    lats: pd.Series,
    lons: pd.Series,
    width_px: int = 560,
    height_px: int = 440,
    padding: float = 1.32,
) -> Tuple[float, float, float]:
    """Calcula `(center_lat, center_lon, zoom)` exactos en Web Mercator para encuadrar 100% de puntos sin recortes."""
    lat_min, lat_max = float(lats.min()), float(lats.max())
    lon_min, lon_max = float(lons.min()), float(lons.max())
    c_lat = 0.5 * (lat_min + lat_max)
    c_lon = 0.5 * (lon_min + lon_max)

    lat_span = max(0.004, (lat_max - lat_min) * padding)
    lon_span = max(0.004, (lon_max - lon_min) * padding)
    cos_lat = max(0.2, math.cos(math.radians(c_lat)))

    # Fórmula estándar MapLibre/Mapbox (tile 512 px en Scattermap / 256 px efectivo en Plotly)
    z_lon = math.log2(max(1.0, (360.0 * float(width_px)) / (256.0 * lon_span)))
    z_lat = math.log2(max(1.0, (360.0 * cos_lat * float(height_px)) / (256.0 * lat_span)))
    z = min(z_lon, z_lat) - 0.35
    return c_lat, c_lon, round(float(max(4.5, min(14.0, z))), 2)


def _extraer_titulos_seleccion_plotly(
    ev_obj: Any,
    trace_titulos: List[List[str]],
    df_sc: pd.DataFrame,
) -> List[str]:
    """
    Extrae de forma 100% robusta los títulos seleccionados en `st.plotly_chart(..., on_select='rerun')`
    combinando `customdata`, `(curve_number, point_index/point_number)` y emparejamiento `(x, y)`.
    """
    if ev_obj is None:
        return []
    try:
        sel = ev_obj.get("selection") if isinstance(ev_obj, dict) else getattr(ev_obj, "selection", None)
        if not sel:
            return []
        pts = sel.get("points", []) if isinstance(sel, dict) else getattr(sel, "points", [])
    except Exception:
        return []

    out: List[str] = []
    seen = set()
    for pt in pts or []:
        if not isinstance(pt, dict):
            try:
                pt = dict(pt)
            except Exception:
                continue
        hit: Optional[str] = None
        cd = pt.get("customdata")
        if isinstance(cd, (list, tuple)) and cd:
            hit = str(cd[0])
        elif isinstance(cd, str) and cd.strip():
            hit = cd.strip()

        if not hit:
            cnum = pt.get("curve_number")
            if cnum is None:
                cnum = pt.get("curveNumber")
            pidx = pt.get("point_index")
            if pidx is None:
                pidx = pt.get("point_number")
            if pidx is None:
                pidx = pt.get("pointIndex")
            if pidx is None:
                pidx = pt.get("pointNumber")
            if cnum is not None and pidx is not None:
                try:
                    ci, pi = int(cnum), int(pidx)
                    if 0 <= ci < len(trace_titulos) and 0 <= pi < len(trace_titulos[ci]):
                        hit = trace_titulos[ci][pi]
                except Exception:
                    pass

        if not hit and ("x" in pt and "y" in pt) and not df_sc.empty:
            try:
                px_v, py_v = float(pt["x"]), float(pt["y"])
                dist = (df_sc["Melton"].astype(float) - px_v).abs() * 100.0 + (df_sc["I_TMF"].astype(float) - py_v).abs()
                idx_min = dist.idxmin()
                if float(dist.loc[idx_min]) < 0.8:
                    hit = str(df_sc.loc[idx_min, "Titulo"])
            except Exception:
                pass

        if hit and hit not in seen:
            seen.add(hit)
            out.append(hit)
    return out


def _clasificar_cuadrante_sala900(melton: float, itmf: float) -> Tuple[str, str, str, str]:
    """
    Clasifica un punto `(Melton, I_TMF)` en uno de los 4 cuadrantes físicos del
    Diagrama de Riesgos de la Sala 900 · RIE.
    Retorna `(nombre_cuadrante, color_hex, bg_hex, resumen_corto)`.
    """
    if melton >= 0.30 and itmf >= 55.0:
        return (
            "Cuadrante Superior Derecho · Zona Crítica Torrencial y Flujos de Detritos",
            "#dc2626",
            "#fef2f2",
            "Relieve muy empinado (M ≥ 0.30) + alta torrencialidad (I_TMF ≥ 55): alta energía gravitacional y rápida concentración de crecientes con arrastre de sedimentos.",
        )
    if melton < 0.30 and itmf >= 55.0:
        return (
            "Cuadrante Superior Izquierdo · Crecientes Súbitas por Red Densa / Impermeabilización",
            "#ea580c",
            "#fff7ed",
            "Relieve moderado (M < 0.30), pero I_TMF ≥ 55 impulsado por alta densidad de drenaje, encajonamiento estructural o urbanización/impermeabilización.",
        )
    if melton >= 0.30 and itmf < 55.0:
        return (
            "Cuadrante Inferior Derecho · Ladera Empinada Amortiguada",
            "#b45309",
            "#fffbeb",
            "Alta energía potencial de relieve (M ≥ 0.30), pero torrencialidad contenida (I_TMF < 55) por cobertura natural o menor densidad de red; sensible a deforestación.",
        )
    return (
        "Cuadrante Inferior Izquierdo · Planicie Fluvial / Zona de Inundación Lenta",
        "#0284c7",
        "#f0f9ff",
        "Baja energía de relieve (M < 0.30) y baja torrencialidad súbita (I_TMF < 55): el peligro dominante aquí no es flujo de detritos sino anegamiento o inundación lenta (TWI).",
    )


def _construir_guia_diagrama_sala900_html() -> str:
    """Genera una guía compacta visual para leer los ejes y los 4 cuadrantes del diagrama Melton vs. I_TMF."""
    return (
        '<div style="border:1px solid #cbd5e1;border-left:5px solid #0f766e;border-radius:10px;'
        'padding:11px 14px;background:#f8fafc;margin:6px 0 12px 0;font-size:0.80rem;color:#1e293b;">'
        '<div style="font-weight:700;font-size:0.88rem;color:#0f172a;margin-bottom:6px;">'
        '🧭 ¿Cómo leer el Diagrama de Riesgos (Melton vs. I<sub>TMF</sub>)?</div>'
        '<div style="display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-bottom:8px;line-height:1.45;">'
        '<div style="background:#ffffff;border:1px solid #e2e8f0;border-radius:7px;padding:7px 10px;">'
        '<b>↔️ Eje Horizontal — Número de Melton (M = ΔZ<sub>km</sub> / √A<sub>km²</sub>):</b><br>'
        'Mide la <b>energía gravitacional / empinamiento relativo</b> de la cuenca.<br>'
        '• <b>M &lt; 0.15:</b> planicie o valle fluvial lento (propenso a encharcamiento/inundación).<br>'
        '• <b>0.15 – 0.30:</b> régimen transicional de crecientes rápidas.<br>'
        '• <b>M ≥ 0.30 (línea roja):</b> umbral clásico de <b>avenidas torrenciales y flujos de detritos</b>.'
        '</div>'
        '<div style="background:#ffffff;border:1px solid #e2e8f0;border-radius:7px;padding:7px 10px;">'
        '<b>↕️ Eje Vertical — Índice de Torrencialidad I<sub>TMF</sub> (0–100):</b><br>'
        'Integra <b>C<sub>t</sub></b>, relieve/Melton, fractalidad <b>D<sub>2D</sub></b>, encajonamiento e impermeabilización.<br>'
        '• <b>&lt; 30:</b> Baja (flujo amortiguado) · <b>30 – 55:</b> Moderada (vigilancia).<br>'
        '• <b>55 – 75 (línea naranja):</b> Alta (respuesta súbita).<br>'
        '• <b>≥ 75:</b> Muy Alta / Crítica (prioridad máxima de gestión).'
        '</div></div>'
        '<div style="display:grid;grid-template-columns:1fr 1fr;gap:6px;font-size:0.76rem;line-height:1.40;">'
        '<div style="background:#fff7ed;border-left:4px solid #ea580c;border-radius:6px;padding:6px 9px;">'
        '<b style="color:#c2410c;">↖️ Superior Izquierdo (M &lt; 0.30 · I<sub>TMF</sub> ≥ 55):</b> '
        'Crecientes súbitas impulsadas por red densa, encajonamiento o impermeabilización urbana.</div>'
        '<div style="background:#fef2f2;border-left:4px solid #dc2626;border-radius:6px;padding:6px 9px;">'
        '<b style="color:#b91c1c;">↗️ Superior Derecho (M ≥ 0.30 · I<sub>TMF</sub> ≥ 55):</b> '
        'Zona crítica de <b>avenidas torrenciales y flujos de detritos</b> (alta pendiente + respuesta rápida).</div>'
        '<div style="background:#f0f9ff;border-left:4px solid #0284c7;border-radius:6px;padding:6px 9px;">'
        '<b style="color:#0369a1;">↙️ Inferior Izquierdo (M &lt; 0.30 · I<sub>TMF</sub> &lt; 55):</b> '
        'Planicies fluviales y humedales; los puntos azules indican <b>inundación lenta / anegamiento (TWI alto)</b>.</div>'
        '<div style="background:#fffbeb;border-left:4px solid #b45309;border-radius:6px;padding:6px 9px;">'
        '<b style="color:#92400e;">↘️ Inferior Derecho (M ≥ 0.30 · I<sub>TMF</sub> &lt; 55):</b> '
        'Laderas empinadas hoy amortiguadas por vegetación o menor densidad de red (sensibles a pérdida de bosque).</div>'
        '</div></div>'
    )


def _construir_interpretacion_seleccion_sala900_html(
    df_sel: pd.DataFrame,
    niv_r_sel: str = "",
) -> str:
    """
    Genera una interpretación física personalizada para los puntos seleccionados en el
    diagrama/selector/tabla de la Sala 900 · RIE, desglosando el eje horizontal (Melton),
    el eje vertical (I_TMF), el cuadrante, la huella TWI/SPI y la acción recomendada.
    """
    if df_sel is None or df_sel.empty:
        return ""

    # Consolidar 1 ficha por unidad única (sumando sus subtipos multi-amenaza si figura en varias filas)
    df_u = df_sel.drop_duplicates(subset=["Titulo"]).copy()
    n_u = len(df_u)
    bloques: List[str] = []

    if n_u > 5:
        # Resumen agregado por cuadrante si seleccionaron un grupo grande con lazo/recuadro
        cont_q: Dict[str, int] = {}
        for _, r in df_u.iterrows():
            m_v = float(r["Melton"]) if pd.notna(r.get("Melton")) else 0.0
            i_v = float(r["I_TMF"]) if pd.notna(r.get("I_TMF")) else 0.0
            q_nom, _, _, _ = _clasificar_cuadrante_sala900(m_v, i_v)
            cont_q[q_nom] = cont_q.get(q_nom, 0) + 1
        res_q = " · ".join(f"<b>{html.escape(k.split('·')[1].strip())}</b>: {v}" for k, v in sorted(cont_q.items(), key=lambda kv: -kv[1]))
        bloques.append(
            f'<div style="border:1px solid #cbd5e1;border-left:5px solid #ca8a04;border-radius:9px;'
            f'padding:9px 13px;background:#fefce8;margin-bottom:8px;font-size:0.81rem;color:#1e293b;">'
            f'<b>🔎 Resumen del grupo seleccionado ({n_u} unidades):</b> {res_q}. '
            f'A continuación se detalla la lectura individual de las <b>4 unidades principales</b>:</div>'
        )
        df_iter = df_u.sort_values("I_TMF", ascending=False, na_position="last").head(4)
    else:
        df_iter = df_u

    es_micro_urb = niv_r_sel in ("barrio_med", "comuna_med")

    for _, r in df_iter.iterrows():
        tit = html.escape(str(r.get("Titulo") or "Unidad"))
        m_v = float(r["Melton"]) if pd.notna(r.get("Melton")) else 0.0
        i_v = float(r["I_TMF"]) if pd.notna(r.get("I_TMF")) else 0.0
        twi_v = float(r["TWI_pct"]) if pd.notna(r.get("TWI_pct")) else None
        spi_v = float(r["SPI_pct"]) if pd.notna(r.get("SPI_pct")) else None
        area_v = float(r["Area_km2"]) if pd.notna(r.get("Area_km2")) else None
        d2_v = float(r["D2D"]) if pd.notna(r.get("D2D")) else None
        multi_am = html.escape(str(r.get("Multi_Amenaza") or r.get("Subtipo") or "Riesgo"))

        q_nom, q_col, q_bg, _ = _clasificar_cuadrante_sala900(m_v, i_v)

        # Lectura del eje horizontal (Melton)
        if m_v < 0.05:
            lec_m = f"<b>M = {m_v:.3f}</b> (relieve prácticamente plano / llanura aluvial o cenagosa; sin potencial de flujos de detritos, domina retención y flujo lento)."
        elif m_v < 0.15:
            lec_m = f"<b>M = {m_v:.3f}</b> (valle suave de baja energía gravitacional; predominan procesos fluviales graduales o acumulación en zonas bajas)."
        elif m_v < 0.30:
            lec_m = f"<b>M = {m_v:.3f}</b> (régimen transicional por debajo de 0.30; puede generar crecientes rápidas en aguaceros intensos, con arrastre moderado)."
        else:
            lec_m = f"<b>M = {m_v:.3f} ≥ 0.30</b> (supera el umbral clásico de Melton: alta energía gravitacional con susceptibilidad a <b>avenidas torrenciales y flujos de detritos</b>)."

        # Lectura del eje vertical (I_TMF)
        if i_v >= 75.0:
            lec_i = f"<b>I<sub>TMF</sub> = {i_v:.1f}/100 (Muy Alta / Crítica)</b>: respuesta hidrológica súbita y tiempo de concentración muy corto; máxima prioridad de intervención."
        elif i_v >= 55.0:
            lec_i = f"<b>I<sub>TMF</sub> = {i_v:.1f}/100 (Alta)</b>: alta eficiencia de concentración de escorrentía con picos de caudal pronunciados."
        elif i_v >= 30.0:
            lec_i = f"<b>I<sub>TMF</sub> = {i_v:.1f}/100 (Moderada)</b>: respuesta intermedia; vigilar eventos extremos o cambios de uso del suelo."
        else:
            lec_i = f"<b>I<sub>TMF</sub> = {i_v:.1f}/100 (Baja)</b>: baja propensión a torrencialidad súbita; el riesgo aquí está gobernado por acumulación/inundación lenta y no por pendiente."

        # Lectura combinada TWI / SPI / contexto
        det_extra = []
        if area_v is not None:
            det_extra.append(f"Área = <b>{area_v:,.2f} km²</b>")
        if twi_v is not None:
            det_extra.append(f"Inundación TWI = <b>{twi_v:.2f}%</b>")
        if spi_v is not None:
            det_extra.append(f"Potencia erosiva SPI = <b>{spi_v:.2f}%</b>")
        if d2_v is not None:
            det_extra.append(f"D<sub>2D</sub> = <b>{d2_v:.3f}</b>")
        txt_extra = " · ".join(det_extra)

        # Recomendación operativa según cuadrante y TWI
        if m_v < 0.30 and i_v < 55.0 and (twi_v is not None and twi_v >= 5.0):
            rec_op = (
                "Aunque M e I<sub>TMF</sub> son bajos, su <b>TWI elevado</b> revela alta propensión a <b>inundación lenta / anegamiento</b>: "
                "priorizar conservación de llanuras de inundación, humedales y drenajes naturales (evitar rellenos y ocupación de rondas)."
            )
        elif m_v >= 0.30 and i_v >= 55.0:
            rec_op = (
                "Priorizar <b>SATC (alertas tempranas en cabeceras)</b>, restauración boscosa en partes altas (SbN), "
                "bioingeniería en corredores SPI y control de ocupación sobre abanicos torrenciales."
            )
        elif m_v < 0.30 and i_v >= 55.0:
            rec_op = (
                "Priorizar <b>SUDS (drenaje urbano sostenible)</b>, desacople de superficies impermeables, "
                "ampliación de secciones hidráulicas y recuperación de retiros de quebrada."
            )
        else:
            rec_op = (
                "Proteger la cobertura vegetal existente en laderas empinadas (PSA / acuerdos de conservación) para evitar "
                "que la deforestación eleve el I<sub>TMF</sub> hacia la zona crítica."
            )

        nota_micro = (
            " <i>(Nota micro-urbana: en polígonos pequeños de barrio, contrastar siempre con la cuenca NSS3 completa para evaluar crecientes externas.)</i>"
            if (es_micro_urb and area_v is not None and area_v < 0.25)
            else ""
        )

        bloques.append(
            f'<div style="border:1px solid #cbd5e1;border-left:5px solid {q_col};border-radius:10px;'
            f'padding:10px 14px;background:{q_bg};margin-bottom:8px;">'
            f'<div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:6px;margin-bottom:5px;">'
            f'<span style="font-weight:700;font-size:0.88rem;color:#0f172a;">⭐ Lectura del Punto: {tit}</span>'
            f'<span style="font-size:0.72rem;font-weight:700;color:{q_col};background:#ffffff;padding:2px 9px;border-radius:999px;border:1px solid {q_col}55;">'
            f'{html.escape(q_nom)} · {multi_am}</span></div>'
            f'<ul style="margin:0;padding-left:18px;font-size:0.80rem;color:#1e293b;line-height:1.50;">'
            f'<li><b>↔️ Eje Horizontal (Melton):</b> {lec_m}</li>'
            f'<li><b>↕️ Eje Vertical (I<sub>TMF</sub>):</b> {lec_i}</li>'
            + (f'<li><b>📊 Perfil complementario:</b> {txt_extra}.</li>' if txt_extra else '')
            + f'<li><b>🌈 Orientación de gestión:</b> {rec_op}{nota_micro}</li>'
            f'</ul></div>'
        )

    return "".join(bloques)


def _render_galeria_tarjetas(
    df_sub: pd.DataFrame,
    max_cards: int = 9,
    deduplicar_riesgo: bool = False,
) -> None:
    """
    Renderiza una galería visual en 3 columnas de tarjetas bibliotecológicas.
    Cuando `deduplicar_riesgo=True` (vista `(Todas las Salas)`), evita mostrar duplicada
    la misma unidad territorial y coloca un badge `⚠️ 900·RIE` sobre su tarjeta principal.
    """
    if df_sub.empty:
        return

    df_ord = df_sub.copy()
    df_ord["__has_img"] = (
        df_ord["Miniatura_B64"].fillna("").astype(str).str.startswith("data:image/")
        | df_ord["URL_Imagen"].fillna("").astype(str).str.startswith("http")
    ).astype(int)
    df_ord["__es_alerta"] = (df_ord["Origen_Catalogo"].astype(str) == "Alerta Riesgos (Matriz SQL)").astype(int)

    if deduplicar_riesgo:
        # Priorizar tarjeta principal (no alerta duplicada) y registros con imagen
        df_ord = df_ord.sort_values(
            ["__has_img", "__es_alerta", "I_TMF", "D2D"],
            ascending=[False, True, False, False],
            na_position="last",
        )
        df_ord = df_ord.drop_duplicates(subset=["Titulo", "Nivel_Unidad"], keep="first")
    else:
        df_ord = df_ord.sort_values(
            ["__has_img", "I_TMF", "D2D"],
            ascending=[False, False, False],
            na_position="last",
        )

    df_ord = df_ord.head(max_cards)
    cols = st.columns(3)
    for idx_i, (_, r) in enumerate(df_ord.iterrows()):
        sala_k = str(r.get("Sala") or "100 · HID")
        s_inf = flib.SALAS_BIBLIOTECA.get(sala_k, flib.SALAS_BIBLIOTECA["100 · HID"])
        mini = str(r.get("Miniatura_B64") or "")
        url_hd = str(r.get("URL_Imagen") or "")
        img_src = mini if mini.startswith("data:image/") else (url_hd if url_hd.startswith("http") else "")
        img_html = (
            f'<div style="width:100%;height:155px;display:flex;align-items:center;justify-content:center;'
            f'background:#f8fafc;border-radius:6px;overflow:hidden;margin:6px 0;">'
            f'<img src="{img_src}" style="max-width:100%;max-height:155px;width:auto;height:auto;object-fit:contain;" /></div>'
            if img_src
            else ""
        )
        link_hd = (
            f' · <a href="{html.escape(url_hd)}" target="_blank" style="color:#0284c7;text-decoration:none;font-weight:700;">📥 HD</a>'
            if url_hd.startswith("http")
            else ""
        )
        badge_rie = (
            '<span style="font-size:0.65rem;font-weight:700;color:#dc2626;background:#fef2f2;'
            'padding:1px 6px;border-radius:999px;border:1px solid #fecaca;">⚠️ 900·RIE</span>'
            if (deduplicar_riesgo and bool(r.get("Tiene_Alerta_Riesgo")) and sala_k != "900 · RIE")
            else ""
        )

        m_parts = []
        if pd.notna(r.get("D2D")):
            m_parts.append(f"D₂D=<b>{float(r['D2D']):.3f}</b>")
        if pd.notna(r.get("Orden_Strahler")):
            m_parts.append(f"Ord=<b>{int(r['Orden_Strahler'])}</b>")
        if pd.notna(r.get("I_TMF")):
            m_parts.append(f"I_TMF=<b>{float(r['I_TMF']):.1f}</b>")
        if pd.notna(r.get("Melton")):
            m_parts.append(f"M=<b>{float(r['Melton']):.3f}</b>")
        if pd.notna(r.get("Area_km2")):
            m_parts.append(f"A=<b>{float(r['Area_km2']):,.1f} km²</b>")

        ubi_parts = [str(r.get(c) or "").strip() for c in ("Subregion", "Municipio", "Barrio_Vereda", "SZH", "Cod_NSS3") if str(r.get(c) or "").strip()]
        ubi_txt = " · ".join(ubi_parts[:3]) if ubi_parts else str(r.get("Nivel_Unidad") or "Antioquia")

        with cols[idx_i % 3]:
            st.markdown(
                f'<div style="border:1px solid #cbd5e1;border-top:4px solid {s_inf["color"]};border-radius:10px;'
                f'padding:9px 11px;background:#ffffff;margin-bottom:10px;box-shadow:0 1px 4px rgba(15,23,42,0.05);">'
                f'<div style="display:flex;justify-content:space-between;align-items:center;gap:4px;flex-wrap:wrap;">'
                f'<span><span style="font-size:0.70rem;font-weight:700;color:{s_inf["color"]};background:{s_inf["bg"]};'
                f'padding:2px 7px;border-radius:999px;">{s_inf["emoji"]} {html.escape(sala_k)}</span> {badge_rie}</span>'
                f'<span style="font-size:0.66rem;color:#64748b;">{html.escape(str(r.get("Origen_Catalogo", "")))}</span></div>'
                f'<div style="font-family:monospace;font-size:0.68rem;color:#334155;margin-top:4px;word-break:break-all;">'
                f'{html.escape(str(r.get("Signatura", "")))}</div>'
                f'<div style="font-weight:700;font-size:0.84rem;color:#0f172a;margin-top:2px;">'
                f'{html.escape(str(r.get("Titulo", ""))[:72])}</div>'
                f'{img_html}'
                f'<div style="font-size:0.74rem;color:#334155;margin-top:4px;">{" · ".join(m_parts) if m_parts else "Métricas en ficha"}{link_hd}</div>'
                f'<div style="font-size:0.70rem;color:#64748b;margin-top:3px;">📍 {html.escape(ubi_txt[:85])}</div>'
                f'</div>',
                unsafe_allow_html=True,
            )


# ==============================================================================
# 1. BARRA 1-CLIC PARA ARCHIVAR EL PANEL 2×2 DESDE HIDRORRIESGO
# ==============================================================================
def render_barra_archivar_panel_2x2(res_hr: Dict[str, Any]) -> None:
    """
    Barra compacta para incrustar debajo del Panel Comparativo 2×2 en `fractal_hydro_risk_ui.py`:
    archiva en 1 clic Calles (200·URB), Geología (400·GEO), Drenaje D8 (100·HID) y
    Red Integrada (900·RIE) con miniaturas y autoclasificación PostGIS.
    """
    nom = str(res_hr.get("nombre_territorio") or "Territorio")
    slug = "".join(ch if ch.isalnum() else "_" for ch in nom).strip("_")[:28] or "Cuenca"

    with st.expander("🏛️ Archivar estas 4 capas en la Biblioteca de Alejandría (Salas 100 · 200 · 400 · 900)", expanded=False):
        st.caption(
            "Archiva en 1 clic las capas generadas con su miniatura, métricas fractales/hidromorfológicas, "
            "signatura bibliotecológica oficial y autoclasificación espacial PostGIS (Rama Administrativa + Rama IDEAM)."
        )
        a1, a2, a3 = st.columns([1.4, 1.0, 1.3], vertical_alignment="bottom")
        ses_lbl = a1.text_input(
            "Sesión / Colección de la Biblioteca:",
            value=f"Diagnóstico {nom[:40]}",
            key=f"flib_arc_ses_{slug}",
            help="Nombre de la campaña o colección temática bajo la cual se agruparán estas 4 láminas en la Biblioteca.",
        )
        obs_lbl = a2.text_input(
            "Autor / Equipo:",
            value="SIHCLI-POTER",
            key=f"flib_arc_obs_{slug}",
            help="Responsable o equipo técnico que archiva el expediente.",
        )
        capas_map = {
            "🌊 100 · HID (Drenaje D8)": "mapa_drenaje",
            "🛣️ 200 · URB (Calles OSM)": "mapa_calles",
            "🏔️ 400 · GEO (Geología)": "mapa_geologia",
            "⚠️ 900 · RIE (Red Integrada TWI/SPI)": "mapa_integrado",
        }
        sel_capas = st.multiselect(
            "Capas a archivar en sus respectivas Salas:",
            options=list(capas_map.keys()),
            default=list(capas_map.keys()),
            key=f"flib_arc_capas_{slug}",
            help="Cada capa se archiva automáticamente en su Sala Tipológica correspondiente.",
        )
        if a3.button(
            "📚 Archivar en Biblioteca (1 Clic)",
            type="primary",
            disabled=not sel_capas,
            key=f"flib_arc_btn_{slug}",
            width="stretch",
            help="Autoclasifica el centroide contra PostGIS y realiza UPSERT en `public.fractaloteca_biblioteca` con miniaturas.",
        ):
            with st.spinner("Autoclasificando en PostGIS y archivando láminas en `public.fractaloteca_biblioteca`..."):
                n_ok, sigs, errs = flib.archivar_panel_2x2_en_biblioteca(
                    res_hr=res_hr,
                    sesion_coleccion=ses_lbl,
                    observador=obs_lbl,
                    capas=[capas_map[k] for k in sel_capas],
                )
            if n_ok > 0:
                _cargar_catalogo_cacheado.clear()
                st.success(f"✅ **{n_ok} ejemplares archivados** en la Biblioteca de Alejandría: " + " · ".join(sigs))
            if errs:
                for e in errs:
                    st.warning(e)


# ==============================================================================
# 2. VISTA PRINCIPAL — 🏛️ BIBLIOTECA DE ALEJANDRÍA (FASE 7A + 7B)
# ==============================================================================
def render_biblioteca_alejandria(
    nombre_territorio: str = "Territorio Activo",
    gdf_aleph: Any = None,
    path_cov: Optional[str] = None,
    path_dem: Optional[str] = None,
) -> None:
    """Renderiza la Biblioteca Fractal Clasificada de Doble Eje + Fase 7B."""
    st.subheader("🏛️ Biblioteca de Alejandría — Catálogo Fractal Clasificado (Doble Eje)")

    h1, h2, h3 = st.columns([2.9, 0.9, 0.85], vertical_alignment="center")
    h1.caption(
        "Sistema bibliotecológico de doble eje que ordena todas las estructuras fractales del territorio "
        "por **Salas Tipológicas (`100 · HID` a `900 · RIE`)** y por **Unidades de Análisis** "
        "(Rama Político–Administrativa y Rama Hidrográfica IDEAM `AH → ZH → SZH → NSS1 → NSS2 → NSS3`), "
        "ahora integrado con el **Publicador Masivo de Redes Hídricas** y **Firmas Fractales de Coberturas `Cob2026`** (Fase 7B)."
    )
    with h2:
        if st.button(
            "🔄 Refrescar Catálogo",
            key="flib_btn_refresh",
            width="stretch",
            help="Recarga desde Supabase las tablas `fractaloteca_biblioteca`, `matriz_maestra_fractal` y `fichas_fractales_vegetales`.",
        ):
            _cargar_catalogo_cacheado.clear()
            st.rerun()
    with h3:
        with st.popover("❓ Guía Biblioteca", width="stretch"):
            st.markdown(
                "**Arquitectura de Doble Eje (CDU–Fractaloteca):**\n"
                "* **Eje A (Salas `100–900`):** `100 · HID` (Cuencas/D8), `200 · URB` (Calles/Barrios), `300 · VEG` (Bosques/Árboles/Hojas), `400 · GEO` (Geología/Lineamientos), `500 · PAI` (Paisaje/`Cob2026`), `600–800` (Suelos/Atmósfera/Biología) y **`900 · RIE` (Riesgos Naturales)**.\n"
                "* **Eje B (Árbol Territorial e IDEAM):** cruza automáticamente cada ejemplar con su genealogía administrativa (`Subregión → CAR → Municipio → Barrio/Vereda`) e hidrográfica IDEAM (`AH → ZH → SZH → NSS1 → NSS2 → NSS3`).\n"
                "* **Fase 7B integrada:** genera en lote láminas PNG descargables de redes hídricas (con enrutador multi-fuente) y analiza la huella fractal ($D_{2D}$, $D_{borde}$, $\\Lambda$) de las coberturas `Cob2026`."
            )

    s1, s2 = st.columns([1.35, 2.05], vertical_alignment="center")
    with s1:
        if st.button(
            "🔧 Inicializar / Verificar Tabla SQL Biblioteca",
            key="flib_btn_ensure_sql",
            type="primary",
            width="stretch",
            help="Crea o verifica de forma idempotente `public.fractaloteca_biblioteca` en Supabase PostGIS con sus índices espaciales y bibliotecológicos.",
        ):
            ok_t, msg_t = flib.asegurar_tabla_biblioteca()
            if ok_t:
                st.success(f"✅ {msg_t}")
                _cargar_catalogo_cacheado.clear()
            else:
                st.error(msg_t)
    with s2:
        with st.expander("📋 Ver / Copiar SQL DDL de `public.fractaloteca_biblioteca`"):
            st.code(flib.obtener_ddl_biblioteca_sql("extensions"), language="sql")

    with st.spinner("Consultando el catálogo unificado de la Biblioteca de Alejandría en Supabase..."):
        df_cat, conteos, err_cat = _cargar_catalogo_cacheado(incluir_matriz=True, incluir_lab=True)

    if err_cat:
        st.error(f"Error consultando el catálogo en Supabase: {err_cat}")
        return

    n_unicos = int(conteos.get("ejemplares_unicos", 0))
    n_salas_act = int(df_cat["Sala"].nunique()) if not df_cat.empty else 0
    k1, k2, k3, k4, k5 = st.columns(5)
    k1.metric(
        "📚 Ejemplares Únicos",
        f"{n_unicos:,}",
        f"+{conteos['riesgos_derivados']:,} en 900·RIE ({n_salas_act}/9 salas)",
        help="Unidades y muestras únicas (Biblioteca + Matriz Maestra + Laboratorio), más sus proyecciones de alerta en la Sala 900 · RIE.",
    )
    k2.metric(
        "🖼️ Con Lámina / Miniatura",
        f"{conteos.get('con_imagen', 0):,}",
        f"{conteos['biblioteca_sql']:,} archivadas",
        help="Ejemplares que ya cuentan con imagen visual descargable o miniatura (Biblioteca Archivada + Fichas de Laboratorio).",
    )
    k3.metric(
        "🌊 Matriz Maestra SQL",
        f"{conteos['matriz_maestra']:,}",
        "Cuencas y territorios",
        help="Unidades departamentales de `public.matriz_maestra_fractal` integradas con su cascada IDEAM completa.",
    )
    k4.metric(
        "⚠️ Alertas Sala 900 · RIE",
        f"{conteos['riesgos_derivados']:,}",
        "Torrencial / TWI / MM",
        help="Unidades que superan umbrales objetivos de amenaza (I_TMF≥55, Melton≥0.30, TWI≥10% o Pend≥38%+SPI≥2.5%).",
    )
    k5.metric(
        "🔬 Fichas Laboratorio",
        f"{conteos['fichas_lab']:,}",
        "Con fotos de campo",
        help="Muestras guardadas en `public.fichas_fractales_vegetales`, heredando sus miniaturas reales en la Biblioteca.",
    )

    tab_salas, tab_arbol, tab_riesgos, tab_archivar, tab_gen_redes, tab_cov_frac, tab_geo_ext, tab_gw = st.tabs([
        "🏛️ Salas (100–900)",
        "🌳 Árbol Territorial e IDEAM",
        "⚠️ Sala Riesgos (900 · RIE)",
        "📥 Archivar y Autoclasificar",
        "🏭 Generador de Redes (7B)",
        "🗺️ Fractales Cob2026 (7B)",
        "🪨 Geo-Fractal y Extremos (7C)",
        "💧 Humedales y Acuíferos (7D)",
    ])

    # ==========================================================================
    # TAB 1: ESTANTERÍA DE SALAS TIPOLÓGICAS (SERIES 100–900)
    # ==========================================================================
    with tab_salas:
        st.markdown("#### 🏛️ Estantería General por Tipología Estructural (Series 100–900)")
        salas_keys = list(flib.SALAS_BIBLIOTECA.keys())

        for row_i in range(0, len(salas_keys), 3):
            cols_s = st.columns(3)
            for j, sala_k in enumerate(salas_keys[row_i : row_i + 3]):
                s_inf = flib.SALAS_BIBLIOTECA[sala_k]
                sub_s = df_cat[df_cat["Sala"] == sala_k] if not df_cat.empty else pd.DataFrame()
                cnt_s = len(sub_s)
                d2_mean = float(sub_s["D2D"].dropna().mean()) if (not sub_s.empty and sub_s["D2D"].notna().any()) else None
                d2_txt = f"D₂D medio: <b>{d2_mean:.3f}</b>" if d2_mean is not None else "Lista para poblar"
                with cols_s[j]:
                    st.markdown(
                        f'<div style="border:1px solid #cbd5e1;border-left:5px solid {s_inf["color"]};border-radius:10px;'
                        f'padding:9px 12px;background:{s_inf["bg"]};margin-bottom:8px;min-height:102px;">'
                        f'<div style="display:flex;justify-content:space-between;align-items:center;">'
                        f'<span style="font-weight:700;font-size:0.86rem;color:{s_inf["color"]};">{s_inf["emoji"]} {html.escape(sala_k)}</span>'
                        f'<span style="font-size:0.75rem;font-weight:700;color:#0f172a;background:#fff;padding:1px 8px;border-radius:999px;border:1px solid #cbd5e1;">{cnt_s:,}</span></div>'
                        f'<div style="font-weight:700;font-size:0.80rem;color:#0f172a;margin-top:2px;">{html.escape(s_inf["nombre"])}</div>'
                        f'<div style="font-size:0.72rem;color:#475569;margin-top:2px;line-height:1.38;">{html.escape(s_inf["descripcion"])}</div>'
                        f'<div style="font-size:0.72rem;color:#334155;margin-top:4px;">{d2_txt}</div></div>',
                        unsafe_allow_html=True,
                    )

        st.divider()
        f1, f2, f3, f4, f5 = st.columns([1.2, 0.95, 0.95, 0.95, 1.25])
        sala_sel = f1.selectbox(
            "Entrar a la Sala:",
            options=["(Todas las Salas)"] + salas_keys,
            index=0,
            key="flib_sala_sel",
            help="Filtra la biblioteca por sala tipológica (ej. 100 · HID, 200 · URB, 300 · VEG, 500 · PAI, 900 · RIE).",
        )
        df_s_filt = df_cat.copy() if sala_sel == "(Todas las Salas)" else df_cat[df_cat["Sala"] == sala_sel].copy()

        # ⚡ DFI FIX: ESCALA VEREDAS ANTIOQUIA Y ETIQUETAS LEGIBLES EN SALAS
        _raw_nivs = sorted(df_s_filt['Nivel_Unidad'].dropna().astype(str).replace('', pd.NA).dropna().unique().tolist()) if not df_s_filt.empty else []
        if 'vereda' not in _raw_nivs:
            _raw_nivs = sorted(_raw_nivs + ['vereda'])
        nivs_disp = ['(Todas las escalas)'] + _raw_nivs
        _etiq_niv_salas = {
            '(Todas las escalas)': '(Todas las escalas)',
            'vereda': '🏡 Veredas (Antioquia)',
            'vereda_med': '🌿 Veredas (Medellín)',
            'barrio_med': '🏘️ Barrios (Medellín)',
            'comuna_med': '🏙️ Comunas (Medellín)',
            'correg_med': '🌾 Corregimientos (Medellín)',
            'mpio': '🏢 Municipios',
            'subregion': '🧩 Subregiones',
            'car': '🦅 Autoridades Ambientales (CAR)',
            'depto': '🏛️ Departamental',
            'cuenca_nss3_unica': '💧 Cuencas NSS3',
            'cuenca_nss2_unica': '💧 Cuencas NSS2',
            'cuenca_nss1_unica': '💧 Cuencas NSS1',
        }
        niv_sel = f2.selectbox(
            "Escala / Nivel de unidad:",
            options=nivs_disp,
            format_func=lambda _k: _etiq_niv_salas.get(_k, _k),
            key="flib_niv_sel",
            help="Separa cuencas NSS3, municipios, barrios de Medellín, veredas de Antioquia/Medellín o muestras de campo/laboratorio.",
        )
        if niv_sel != "(Todas las escalas)":
            df_s_filt = df_s_filt[df_s_filt["Nivel_Unidad"] == niv_sel]

        subtipos_disp = ["(Todos)"] + sorted(df_s_filt["Subtipo"].dropna().astype(str).replace("", pd.NA).dropna().unique().tolist()) if not df_s_filt.empty else ["(Todos)"]
        sub_sel = f3.selectbox(
            "Sub-colección:",
            options=subtipos_disp,
            key="flib_sub_sel",
            help="Refina por subtipo estructural dentro de la sala seleccionada.",
        )
        if sub_sel != "(Todos)":
            df_s_filt = df_s_filt[df_s_filt["Subtipo"] == sub_sel]

        origs_disp = ["(Todos)"] + sorted(df_s_filt["Origen_Catalogo"].dropna().astype(str).unique().tolist()) if not df_s_filt.empty else ["(Todos)"]
        orig_sel = f4.selectbox(
            "Origen del registro:",
            options=origs_disp,
            key="flib_orig_sel",
            help="Filtra entre Biblioteca Archivada (con lámina), Fichas Laboratorio, Matriz Maestra SQL o Alertas de Riesgos.",
        )
        if orig_sel != "(Todos)":
            df_s_filt = df_s_filt[df_s_filt["Origen_Catalogo"] == orig_sel]

        q_txt = f5.text_input(
            "Buscar signatura, cuenca o mpio:",
            value="",
            placeholder="Ej. La Honda, 2308, Guarne...",
            key="flib_search_txt",
            help="Búsqueda instantánea sobre Signatura, Título, Municipio, Subregión, SZH, Código IDEAM y Notas.",
        )
        if q_txt.strip() and not df_s_filt.empty:
            ql = q_txt.strip().lower()
            cols_busq = ["Signatura", "Titulo", "Sesion", "Municipio", "Subregion", "SZH", "NSS3", "Cod_NSS3", "Notas"]
            mask_q = pd.Series(False, index=df_s_filt.index)
            for cb in cols_busq:
                if cb in df_s_filt.columns:
                    mask_q |= df_s_filt[cb].fillna("").astype(str).str.lower().str.contains(ql, regex=False)
            df_s_filt = df_s_filt[mask_q]

        st.markdown(f"**Entradas encontradas:** `{len(df_s_filt):,}`")
        if df_s_filt.empty:
            st.info("No hay ejemplares para esa combinación de filtros. Puedes poblar imágenes en **🏭 Generador de Redes (7B)** o **🗺️ Fractales Cob2026 (7B)**.")
        else:
            _render_galeria_tarjetas(
                df_s_filt,
                max_cards=9,
                deduplicar_riesgo=(sala_sel == "(Todas las Salas)"),
            )

            cols_tab = [
                "Signatura", "Sala", "Subtipo", "Titulo", "Origen_Catalogo", "Nivel_Unidad",
                "Subregion", "Municipio", "SZH", "Cod_NSS3", "Area_km2", "D2D",
                "Orden_Strahler", "I_TMF", "Melton", "TWI_pct", "SPI_pct", "Notas",
            ]
            cols_ok = [c for c in cols_tab if c in df_s_filt.columns]
            st.dataframe(df_s_filt[cols_ok], width="stretch", hide_index=True, height=380)

            d1, d2, d3 = st.columns(3)
            slug_s = sala_sel.replace(" ", "_").replace("·", "").replace("(", "").replace(")", "")
            d1.download_button(
                "📊 Exportar Catálogo Excel (.xlsx)",
                data=flib.exportar_catalogo_biblioteca_excel_bytes(df_s_filt, f"Sala_{slug_s}"),
                file_name=f"Biblioteca_Alejandria_{slug_s}.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                type="primary",
                key=f"flib_dl_xl_{slug_s}",
                width="stretch",
                help="Descarga los ejemplares filtrados con todas sus signaturas, jerarquías y métricas en Excel (.xlsx).",
            )
            d2.download_button(
                "🖨️ Cuaderno de Sala (HTML → PDF)",
                data=flib.construir_cuaderno_expediente_html(df_s_filt, f"Biblioteca de Alejandría — {sala_sel}").encode("utf-8"),
                file_name=f"Cuaderno_Biblioteca_{slug_s}.html",
                mime="text/html",
                key=f"flib_dl_ht_{slug_s}",
                width="stretch",
                help="Genera un cuaderno imprimible (HTML → PDF horizontal) con miniaturas, signaturas y métricas.",
            )
            d3.download_button(
                "📄 Exportar CSV (.csv)",
                data=df_s_filt[cols_ok].to_csv(index=False).encode("utf-8"),
                file_name=f"Biblioteca_Alejandria_{slug_s}.csv",
                mime="text/csv",
                key=f"flib_dl_csv_{slug_s}",
                width="stretch",
                help="Descarga la selección actual en CSV UTF-8.",
            )

    # ==========================================================================
    # TAB 2: ÁRBOL TERRITORIAL E IDEAM (EXPEDIENTES MULTI-TIPOLOGÍA)
    # ==========================================================================
    with tab_arbol:
        st.markdown("#### 🌳 Navegador de Expedientes por Unidad de Análisis (Doble Rama)")
        st.caption(
            "Navega en cascada por la **Rama Hidrográfica IDEAM** (`AH → ZH → SZH → NSS1 → NSS2 → NSS3`) "
            "o por la **Rama Político–Administrativa** (`Subregión → CAR → Municipio → Comuna → Barrio/Vereda`) "
            "para reunir en un solo **Expediente Territorial** todas las estructuras fractales catalogadas en esa unidad."
        )

        rama = st.radio(
            "Eje de navegación del árbol:",
            options=[
                "🌊 Rama Hidrográfica IDEAM (AH → ZH → SZH → NSS1 → NSS2 → NSS3)",
                "🏛️ Rama Político–Administrativa (Subregión → CAR → Municipio → Barrio/Vereda)",
            ],
            horizontal=True,
            key="flib_rama_arbol",
            help="Cambia entre el árbol oficial de cuencas IDEAM y el árbol de divisiones político-administrativas.",
        )

        df_exp = df_cat.copy()
        ruta_crumbs: List[str] = []

        def _filtrar_nivel(col_df: str, label_ui: str, key_ui: str, container: Any) -> str:
            nonlocal df_exp
            vals = sorted(df_exp[col_df].dropna().astype(str).replace("", pd.NA).dropna().unique().tolist()) if (not df_exp.empty and col_df in df_exp.columns) else []
            sel = container.selectbox(
                label_ui,
                options=["(Todos)"] + vals,
                key=key_ui,
                help=f"Filtra el expediente por {label_ui} ({len(vals)} opciones disponibles en esta rama).",
            )
            if sel != "(Todos)":
                df_exp = df_exp[df_exp[col_df].astype(str) == sel]
                ruta_crumbs.append(f"{label_ui.split(':')[0]}: {sel}")
            return sel

        if rama.startswith("🌊"):
            a1, a2, a3 = st.columns(3)
            _filtrar_nivel("AH", "1. Área Hidrográfica (AH):", "flib_ideam_ah", a1)
            _filtrar_nivel("ZH", "2. Zona Hidrográfica (ZH):", "flib_ideam_zh", a2)
            _filtrar_nivel("SZH", "3. Subzona Hidrográfica (SZH):", "flib_ideam_szh", a3)
            a4, a5, a6 = st.columns(3)
            _filtrar_nivel("NSS1", "4. Nivel Subsiguiente 1 (NSS1):", "flib_ideam_n1", a4)
            _filtrar_nivel("NSS2", "5. Nivel Subsiguiente 2 (NSS2):", "flib_ideam_n2", a5)
            _filtrar_nivel("NSS3", "6. Microcuenca (NSS3):", "flib_ideam_n3", a6)
        else:
            p1, p2, p3 = st.columns(3)
            _filtrar_nivel("Subregion", "1. Subregión:", "flib_adm_sub", p1)
            _filtrar_nivel("CAR", "2. Autoridad Ambiental (CAR):", "flib_adm_car", p2)
            _filtrar_nivel("Municipio", "3. Municipio:", "flib_adm_mpio", p3)
            p4, p5, p6 = st.columns(3)
            _filtrar_nivel("Comuna_Correg", "4. Comuna / Corregimiento:", "flib_adm_com", p4)
            _filtrar_nivel("Barrio_Vereda", "5. Barrio / Vereda:", "flib_adm_bar", p5)
            _filtrar_nivel("Nivel_Unidad", "Nivel de unidad (opcional):", "flib_adm_niv", p6)

        tit_exp = " → ".join(ruta_crumbs) if ruta_crumbs else "Antioquia (Expediente Departamental Completo)"
        st.success(f"📂 **Expediente activo:** **{tit_exp}** · **{len(df_exp):,} entradas** en **{df_exp['Sala'].nunique() if not df_exp.empty else 0} Salas Tipológicas**")

        if not df_exp.empty:
            ec1, ec2 = st.columns([1.2, 1.2])
            with ec1:
                g_salas = df_exp.groupby("Sala", as_index=False).agg(
                    Ejemplares=("Signatura", "count"),
                    D2D_Medio=("D2D", "mean"),
                ).sort_values("Ejemplares", ascending=False)
                fig_es = go.Figure(data=[go.Bar(
                    x=g_salas["Ejemplares"],
                    y=g_salas["Sala"],
                    orientation="h",
                    marker_color=[flib.SALAS_BIBLIOTECA.get(s, {}).get("color", "#0f766e") for s in g_salas["Sala"]],
                    text=[f"{int(n):,}" for n in g_salas["Ejemplares"]],
                    textposition="auto",
                )])
                fig_es.update_layout(
                    title="Distribución del Expediente por Sala Tipológica",
                    xaxis_title="Número de entradas",
                    yaxis=dict(type="category", autorange="reversed"),
                    height=290,
                    margin=dict(l=10, r=18, t=38, b=20),
                )
                st.plotly_chart(fig_es, width="stretch")

            with ec2:
                g_d2 = g_salas.dropna(subset=["D2D_Medio"])
                if not g_d2.empty:
                    fig_d2 = go.Figure(data=[go.Bar(
                        x=g_d2["D2D_Medio"].round(3),
                        y=g_d2["Sala"],
                        orientation="h",
                        marker_color=[flib.SALAS_BIBLIOTECA.get(s, {}).get("color", "#0284c7") for s in g_d2["Sala"]],
                        text=[f"{v:.3f}" for v in g_d2["D2D_Medio"]],
                        textposition="auto",
                    )])
                    fig_d2.update_layout(
                        title="Firma Fractal Media (D₂D) por Sala en este Territorio",
                        xaxis=dict(title="Dimensión Fractal D₂D media", range=[1.0, 2.05]),
                        yaxis=dict(type="category", autorange="reversed"),
                        height=290,
                        margin=dict(l=10, r=18, t=38, b=20),
                    )
                    st.plotly_chart(fig_d2, width="stretch")
                else:
                    st.info("Sin métricas D₂D numéricas en los registros filtrados.")

            _render_galeria_tarjetas(df_exp, max_cards=6, deduplicar_riesgo=True)
            cols_e = [c for c in ("Signatura", "Sala", "Subtipo", "Titulo", "Municipio", "SZH", "Cod_NSS3", "Area_km2", "D2D", "I_TMF", "Melton", "Notas") if c in df_exp.columns]
            st.dataframe(df_exp[cols_e], width="stretch", hide_index=True, height=340)

            slug_e = "".join(ch if ch.isalnum() else "_" for ch in tit_exp)[:36] or "Expediente"
            xe1, xe2 = st.columns(2)
            xe1.download_button(
                "🖨️ Descargar Cuaderno de Expediente Territorial (HTML → PDF)",
                data=flib.construir_cuaderno_expediente_html(df_exp, f"Expediente Territorial: {tit_exp}").encode("utf-8"),
                file_name=f"Expediente_{slug_e}.html",
                mime="text/html",
                type="primary",
                key=f"flib_exp_ht_{slug_e}",
                width="stretch",
                help="Genera el expediente ejecutivo imprimible con todas las tipologías fractales de la unidad territorial o cuenca seleccionada.",
            )
            xe2.download_button(
                "📊 Exportar Expediente a Excel (.xlsx)",
                data=flib.exportar_catalogo_biblioteca_excel_bytes(df_exp, "Expediente"),
                file_name=f"Expediente_{slug_e}.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                key=f"flib_exp_xl_{slug_e}",
                width="stretch",
                help="Exporta todas las filas y signaturas del expediente territorial en Excel (.xlsx).",
            )

    # ==========================================================================
    # TAB 3: SALA ESPECIALIZADA EN RIESGOS NATURALES (`900 · RIE`)
    #        Clasificación Multi-Amenaza + Mapa Interactivo Sincronizado
    # ==========================================================================
    with tab_riesgos:
        st.markdown("#### ⚠️ Sala 900 · RIE — Catálogo Multi-Amenaza (Inundación · Torrencialidad · Movimientos en Masa)")
        st.caption(
            "Clasificación **multi-amenaza independiente** (una misma cuenca o barrio puede figurar simultáneamente en varias sub-estanterías): "
            "**🪨 Avenidas Torrenciales** (`Melton ≥ 0.30` o `I_TMF ≥ 55`), "
            "**💧 Inundación TWI** (`TWI ≥ 10%` en cuencas/municipios, `≥ 5%` en escala urbana `barrio_med`/`comuna_med` o `≥ 6.5%` en planicies `Pend ≤ 15%`) "
            "y **⛰️ Movimientos en Masa** (`Pendiente ≥ 38%` y `SPI ≥ 2.5%`, o `Pendiente ≥ 42%`)."
        )
        df_rie_all = df_cat[df_cat["Sala"] == "900 · RIE"].copy() if not df_cat.empty else pd.DataFrame()
        if df_rie_all.empty:
            st.info("Aún no hay registros en la Sala `900 · RIE`. Archiva el Mapa 4 desde el Panel 2×2 o carga cuencas en la Matriz Maestra.")
        else:
            fr1, fr2, fr3, fr4, fr5 = st.columns([1.1, 1.3, 0.85, 0.90, 0.85], vertical_alignment="bottom")
            nivs_r = ["(Todas las escalas)"] + sorted(df_rie_all["Nivel_Unidad"].dropna().astype(str).replace("", pd.NA).dropna().unique().tolist())
            idx_def_nr = nivs_r.index("cuenca_nss3_unica") if "cuenca_nss3_unica" in nivs_r else 0
            niv_r_sel = fr1.selectbox(
                "Escala / nivel de unidad:",
                options=nivs_r,
                index=idx_def_nr,
                key="flib_rie_niv_sel",
                help="Filtra por cuencas NSS3, municipios o barrios urbanos para comparar unidades de escala equivalente.",
            )
            df_rie = df_rie_all if niv_r_sel == "(Todas las escalas)" else df_rie_all[df_rie_all["Nivel_Unidad"] == niv_r_sel]

            sub_r_sel = fr2.selectbox(
                "Sub-estantería de amenaza natural:",
                options=["(Todas)", "avenida_torrencial", "inundacion_twi", "movimiento_masa", "red_integrada_riesgo"],
                format_func=lambda k: {
                    "(Todas)": "📋 Todas las amenazas",
                    "avenida_torrencial": "🪨 900.TOR — Avenidas Torrenciales",
                    "inundacion_twi": "💧 900.INU — Inundación TWI",
                    "movimiento_masa": "⛰️ 900.MVM — Movimientos en Masa",
                    "red_integrada_riesgo": "⚡ 900.INT — Redes Integradas",
                }.get(k, k),
                key="flib_rie_sub",
                help="Selecciona el tipo de amenaza natural a inspeccionar dentro de la Sala 900.",
            )
            acotar_mel = fr3.checkbox(
                "Melton ≤ 0.65",
                value=True,
                key="flib_rie_cap_mel",
                help="Evita que polígonos diminutos de ladera (Melton > 0.7) compriman la dispersión de las cuencas hidrográficas.",
            )
            mapa_base_r = fr4.selectbox(
                "Fondo del mapa:",
                options=["🗺️ OpenStreetMap", "🛰️ Satelital (Esri)"],
                index=0,
                key="flib_rie_map_base",
                help="Cambia el mapa base del visor sincronizado de la Sala 900.",
            )
            mapa_ancho_full = fr5.checkbox(
                "🗺️ Mapa ancho",
                value=False,
                key="flib_rie_map_wide",
                help="Coloca el mapa a ancho completo debajo del diagrama para máxima comodidad de desplazamiento y zoom.",
            )

            if niv_r_sel in ("barrio_med", "comuna_med"):
                st.info(
                    "ℹ️ **Lectura física a escala `barrio_med` / `comuna_med`:** el índice `TWI` en la Matriz Maestra "
                    "mide encharcamiento/acumulación topográfica interna del barrio (umbral urbano `TWI ≥ 5%`). Para evaluar "
                    "desbordamientos de quebradas que bajan desde la ladera hacia el Río Medellín, complementa siempre "
                    "con la escala **`cuenca_nss3_unica`** y con **`💧 Humedales y Acuíferos (7D)` (`HAND + TWI`)**."
                )

            r1, r2, r3, r4 = st.columns(4)
            r1.metric("🪨 Avenidas Torrenciales", f"{int((df_rie['Subtipo'] == 'avenida_torrencial').sum()):,}", "900.TOR", help="Unidades con Melton ≥ 0.30 o I_TMF ≥ 55/100.")
            r2.metric("💧 Inundación TWI", f"{int((df_rie['Subtipo'] == 'inundacion_twi').sum()):,}", "900.INU", help="Unidades con TWI ≥ 10% (cuencas), ≥ 5% (barrios/comunas) o ≥ 6.5% en planicies.")
            r3.metric("⛰️ Movimientos en Masa", f"{int((df_rie['Subtipo'] == 'movimiento_masa').sum()):,}", "900.MVM", help="Unidades con pendiente ≥ 38% + SPI ≥ 2.5% o pendiente ≥ 42%.")
            r4.metric("⚡ Redes Integradas", f"{int((df_rie['Subtipo'] == 'red_integrada_riesgo').sum()):,}", "900.INT", help="Mapas integrados de escorrentía real archivados desde el Panel 2×2.")

            df_rv = df_rie if sub_r_sel == "(Todas)" else df_rie[df_rie["Subtipo"] == sub_r_sel]
            df_rv_ord = df_rv.sort_values("I_TMF", ascending=False, na_position="last").reset_index(drop=True)
            df_sc = df_rv_ord.dropna(subset=["Melton", "I_TMF"]).copy()

            titulos_disp_r = sorted(df_rv_ord["Titulo"].dropna().astype(str).unique().tolist())
            sel_manual_r = st.multiselect(
                "🎯 Resaltar unidad(es) en amarillo en el diagrama y el mapa (también puedes hacer clic / lazo en el diagrama o clic en filas de la tabla):",
                options=titulos_disp_r,
                default=[],
                key=f"flib_rie_sel_man_{niv_r_sel}_{sub_r_sel}",
                help="Combina libremente selección por nombre, clic/lazo sobre el diagrama Melton vs. I_TMF o selección de filas en la tabla inferior.",
            )

            col_map_r = {
                "avenida_torrencial": "#dc2626",
                "inundacion_twi": "#0284c7",
                "movimiento_masa": "#b45309",
                "red_integrada_riesgo": "#7c3aed",
            }
            lbl_map_r = {
                "avenida_torrencial": "🪨 Torrencial (900.TOR)",
                "inundacion_twi": "💧 Inundación TWI (900.INU)",
                "movimiento_masa": "⛰️ Mov. en Masa (900.MVM)",
                "red_integrada_riesgo": "⚡ Red Integrada (900.INT)",
            }

            ev_key_diag = f"flib_rie_scatter_v7_{niv_r_sel}_{sub_r_sel}"
            ev_key_tbl = f"flib_rie_tbl_v7_{niv_r_sel}_{sub_r_sel}"

            # Leer selección previa de la tabla (filas marcadas por el usuario)
            sel_desde_tabla: List[str] = []
            try:
                st_tbl = st.session_state.get(ev_key_tbl)
                rows_idx = (st_tbl.get("selection") or {}).get("rows", []) if isinstance(st_tbl, dict) else getattr(getattr(st_tbl, "selection", None), "rows", [])
                for ri in rows_idx or []:
                    if 0 <= int(ri) < len(df_rv_ord):
                        sel_desde_tabla.append(str(df_rv_ord.iloc[int(ri)]["Titulo"]))
            except Exception:
                pass

            sel_externa = set(sel_manual_r) | set(sel_desde_tabla)

            if not df_sc.empty:
                # Construir listas deterministas por traza (NUNCA alterar el número de trazas del scatter
                # para que Streamlit conserve intacta la selección interactiva al hacer clic/lazo)
                grupos_sc = [(str(st_k), grp.reset_index(drop=True)) for st_k, grp in df_sc.groupby("Subtipo", sort=True)]
                trace_titulos: List[List[str]] = [grp["Titulo"].astype(str).tolist() for _, grp in grupos_sc]

                # Recuperar selección activa previa del diagrama para mantener sincronía
                sel_desde_diag = _extraer_titulos_seleccion_plotly(st.session_state.get(ev_key_diag), trace_titulos, df_sc)
                sel_titulos: set = sel_externa | set(sel_desde_diag)

                if mapa_ancho_full:
                    cont_diag = st.container()
                    cont_mapa = st.container()
                else:
                    cont_diag, cont_mapa = st.columns([1.05, 1.05])

                # --- PANEL 1: DIAGRAMA INTERACTIVO MELTON vs. I_TMF ---
                with cont_diag:
                    fig_r = go.Figure()
                    for st_k, grp in grupos_sc:
                        tits_g = grp["Titulo"].astype(str).tolist()
                        base_c = col_map_r.get(st_k, "#dc2626")
                        # Si hay selección manual/tabla, destacar visualmente sin cambiar número de trazas
                        if sel_externa:
                            sizes_g = [18 if t in sel_titulos else 8 for t in tits_g]
                            cols_g = ["#facc15" if t in sel_titulos else base_c for t in tits_g]
                            lw_g = [2.8 if t in sel_titulos else 0.6 for t in tits_g]
                            lc_g = ["#0f172a" if t in sel_titulos else "#0f172a" for t in tits_g]
                        else:
                            sizes_g = 9
                            cols_g = base_c
                            lw_g = 0.7
                            lc_g = "#0f172a"

                        fig_r.add_trace(go.Scatter(
                            x=grp["Melton"],
                            y=grp["I_TMF"],
                            mode="markers",
                            name=lbl_map_r.get(st_k, st_k),
                            customdata=[[t] for t in tits_g],
                            text=[
                                f"<b>{t}</b><br>{s}<br>Amenaza: {ma or st_k}<br>Área={a} km² · Melton={m:.3f} · I_TMF={i:.1f} · TWI={tw}%"
                                for t, s, ma, a, m, i, tw in zip(
                                    grp["Titulo"], grp["Signatura"], grp.get("Multi_Amenaza", pd.Series([""] * len(grp))),
                                    grp["Area_km2"], grp["Melton"], grp["I_TMF"], grp["TWI_pct"],
                                )
                            ],
                            hoverinfo="text",
                            marker=dict(size=sizes_g, color=cols_g, opacity=0.84, line=dict(width=lw_g, color=lc_g)),
                            selected=dict(marker=dict(size=15, opacity=1.0, color="#facc15")),
                            unselected=dict(marker=dict(opacity=0.28)),
                        ))

                    fig_r.add_vline(x=0.30, line_dash="dash", line_color="#dc2626", annotation_text="Melton = 0.30")
                    fig_r.add_hline(y=55.0, line_dash="dot", line_color="#ea580c", annotation_text="I_TMF = 55")
                    xaxis_cfg = dict(title="Número de Melton (M)", range=[0.0, 0.65]) if acotar_mel else dict(title="Número de Melton (M)")
                    fig_r.update_layout(
                        title=f"Diagrama Melton vs. I_TMF ({niv_r_sel})",
                        xaxis=xaxis_cfg,
                        yaxis_title="Índice de Torrencialidad I_TMF (0–100)",
                        clickmode="event+select",
                        dragmode="select",
                        height=450,
                        legend=dict(orientation="h", yanchor="bottom", y=-0.26, xanchor="center", x=0.5),
                        margin=dict(l=14, r=14, t=48, b=52),
                    )
                    try:
                        ev_diag = st.plotly_chart(
                            fig_r,
                            width="stretch",
                            on_select="rerun",
                            selection_mode=("points", "box", "lasso"),
                            key=ev_key_diag,
                            config={"displayModeBar": True, "displaylogo": False},
                        )
                    except TypeError:
                        ev_diag = None
                        st.plotly_chart(fig_r, width="stretch", key=ev_key_diag)

                    # Capturar de inmediato los puntos recién clicados en este mismo ciclo
                    sel_now = _extraer_titulos_seleccion_plotly(ev_diag, trace_titulos, df_sc)
                    if sel_now:
                        sel_titulos = sel_externa | set(sel_now)

                # --- PANEL 2: MAPA GEOGRÁFICO SINCRONIZADO (PAN + SCROLL ZOOM + ZERO CROPPING) ---
                with cont_mapa:
                    df_geo_r = df_rv_ord.dropna(subset=["Lat", "Lon"]).copy()
                    df_geo_r = df_geo_r[(df_geo_r["Lat"].abs() > 0.01) & (df_geo_r["Lon"].abs() > 0.01)]
                    if df_geo_r.empty:
                        st.info("Los registros filtrados aún no tienen coordenadas `(Lat, Lon)` para mapear.")
                    else:
                        use_smap = hasattr(go, "Scattermap")
                        TraceCls = go.Scattermap if use_smap else go.Scattermapbox
                        layout_key = "map" if use_smap else "mapbox"

                        fig_m = go.Figure()
                        for st_k, grp in df_geo_r.groupby("Subtipo", sort=True):
                            fig_m.add_trace(TraceCls(
                                lat=grp["Lat"],
                                lon=grp["Lon"],
                                mode="markers",
                                name=lbl_map_r.get(str(st_k), str(st_k)),
                                text=[
                                    f"<b>{t}</b><br>{lbl_map_r.get(str(st_k), str(st_k))}<br>I_TMF={i} · Melton={m} · TWI={tw}% · SPI={sp}%"
                                    for t, i, m, tw, sp in zip(grp["Titulo"], grp["I_TMF"], grp["Melton"], grp["TWI_pct"], grp["SPI_pct"])
                                ],
                                hoverinfo="text",
                                marker=dict(size=8, color=col_map_r.get(str(st_k), "#dc2626"), opacity=0.82 if not sel_titulos else 0.34),
                            ))

                        # Capa iluminada de altísimo contraste (borde oscuro + relleno amarillo luminoso + centro claro)
                        df_hi_m = df_geo_r[df_geo_r["Titulo"].astype(str).isin(sel_titulos)].drop_duplicates(subset=["Titulo"]) if sel_titulos else pd.DataFrame()
                        map_w_est = 1050 if mapa_ancho_full else 520
                        map_h_px = 520 if mapa_ancho_full else 450

                        if not df_hi_m.empty:
                            # Aro exterior oscuro de contraste (para que el amarillo destaque sobre OSM claro y Satelital)
                            fig_m.add_trace(TraceCls(
                                lat=df_hi_m["Lat"],
                                lon=df_hi_m["Lon"],
                                mode="markers",
                                name="⭐ Iluminados (Selección)",
                                hoverinfo="skip",
                                marker=dict(size=24, color="#0f172a", opacity=0.90),
                            ))
                            # Disco amarillo luminoso + etiqueta legible
                            txt_col = "#ffffff" if mapa_base_r.startswith("🛰️") else "#0f172a"
                            fig_m.add_trace(TraceCls(
                                lat=df_hi_m["Lat"],
                                lon=df_hi_m["Lon"],
                                mode="markers+text" if len(df_hi_m) <= 25 else "markers",
                                name="📍 Foco Activo",
                                showlegend=False,
                                text=df_hi_m["Titulo"].astype(str).str.slice(0, 30).tolist(),
                                textposition="top center",
                                textfont=dict(size=12, color=txt_col),
                                hovertext=[
                                    f"⭐ <b>{t}</b><br>Amenazas: {ma or st}<br>I_TMF={i} · Melton={m} · TWI={tw}% · Área={a} km²"
                                    for t, ma, st, i, m, tw, a in zip(
                                        df_hi_m["Titulo"],
                                        df_hi_m.get("Multi_Amenaza", pd.Series([""] * len(df_hi_m))),
                                        df_hi_m["Subtipo"], df_hi_m["I_TMF"], df_hi_m["Melton"], df_hi_m["TWI_pct"], df_hi_m["Area_km2"],
                                    )
                                ],
                                hoverinfo="text",
                                marker=dict(size=17, color="#facc15", opacity=1.0),
                            ))
                            c_lat, c_lon, z_lvl = _calcular_zoom_mercator_fit(
                                df_hi_m["Lat"], df_hi_m["Lon"], width_px=map_w_est, height_px=map_h_px, padding=1.8
                            )
                            if len(df_hi_m) == 1:
                                z_lvl = 13.0 if niv_r_sel in ("barrio_med", "comuna_med") else 11.2
                        else:
                            c_lat, c_lon, z_lvl = _calcular_zoom_mercator_fit(
                                df_geo_r["Lat"], df_geo_r["Lon"], width_px=map_w_est, height_px=map_h_px, padding=1.35
                            )

                        if mapa_base_r.startswith("🛰️"):
                            map_cfg = dict(
                                style="white-bg",
                                center=dict(lat=c_lat, lon=c_lon),
                                zoom=z_lvl,
                                layers=[{
                                    "below": "traces",
                                    "sourcetype": "raster",
                                    "sourceattribution": "Esri World Imagery",
                                    "source": ["https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"],
                                }],
                            )
                        else:
                            map_cfg = dict(
                                style="open-street-map",
                                center=dict(lat=c_lat, lon=c_lon),
                                zoom=z_lvl,
                            )

                        tit_m = (
                            f"Mapa Sincronizado — ⭐ {len(df_hi_m)} unidad(es) iluminada(s) en amarillo"
                            if not df_hi_m.empty
                            else f"Mapa Sincronizado ({len(df_geo_r):,} pts · arrastra para mover · rueda para zoom)"
                        )
                        fig_m.update_layout(
                            title=tit_m,
                            dragmode="pan",
                            height=map_h_px,
                            legend=dict(orientation="h", yanchor="bottom", y=-0.13, xanchor="center", x=0.5),
                            margin=dict(l=6, r=6, t=42, b=10),
                            **{layout_key: map_cfg},
                        )
                        st.plotly_chart(
                            fig_m,
                            width="stretch",
                            key=f"flib_rie_map_v7_{niv_r_sel}_{sub_r_sel}_{len(sel_titulos)}_{hash(tuple(sorted(sel_titulos))) & 0xFFFF}",
                            config={"scrollZoom": True, "displayModeBar": True, "displaylogo": False},
                        )

                if sel_titulos:
                    df_sel_show = df_rv_ord[df_rv_ord["Titulo"].astype(str).isin(sel_titulos)]
                    cols_s9 = [c for c in ("Titulo", "Subtipo", "Multi_Amenaza", "Area_km2", "I_TMF", "Melton", "TWI_pct", "SPI_pct", "Lat", "Lon", "Notas") if c in df_sel_show.columns]
                    st.markdown(
                        _construir_interpretacion_seleccion_sala900_html(df_sel_show, niv_r_sel=niv_r_sel),
                        unsafe_allow_html=True,
                    )
                    st.success(f"⭐ **{len(df_sel_show)} registro(s) iluminados** en amarillo en el mapa y el diagrama:")
                    st.dataframe(df_sel_show[cols_s9], width="stretch", hide_index=True, height=min(240, 48 + 35 * len(df_sel_show)))
                else:
                    st.info("💡 **Selecciona un punto** en el diagrama, en el selector superior o en la tabla inferior para obtener su **interpretación física automática** del Número de Melton (eje horizontal) y del Índice $I_{TMF}$ (eje vertical).")

                with st.expander("🧭 Guía de interpretación del diagrama: ¿Qué significa cada eje y cada cuadrante?", expanded=(not bool(sel_titulos))):
                    st.markdown(_construir_guia_diagrama_sala900_html(), unsafe_allow_html=True)

            st.caption("💡 También puedes marcar una o varias filas en la tabla de abajo para iluminarlas al instante en amarillo sobre el mapa.")
            cols_r = [c for c in ("Signatura", "Subtipo", "Multi_Amenaza", "Titulo", "Nivel_Unidad", "SZH", "Cod_NSS3", "Area_km2", "I_TMF", "Melton", "TWI_pct", "SPI_pct", "D2D", "Notas") if c in df_rv_ord.columns]
            try:
                st.dataframe(
                    df_rv_ord[cols_r],
                    width="stretch",
                    hide_index=True,
                    height=360,
                    on_select="rerun",
                    selection_mode="multi-row",
                    key=ev_key_tbl,
                )
            except TypeError:
                st.dataframe(df_rv_ord[cols_r], width="stretch", hide_index=True, height=360)

            dr1, dr2 = st.columns(2)
            dr1.download_button(
                "🖨️ Dossier de Riesgos Naturales — Sala 900 (HTML → PDF)",
                data=flib.construir_cuaderno_expediente_html(df_rv_ord, f"Sala 900 · RIE ({niv_r_sel})").encode("utf-8"),
                file_name="Biblioteca_Sala900_Riesgos.html",
                mime="text/html",
                type="primary",
                key="flib_rie_dl_ht",
                width="stretch",
                help="Genera el dossier ejecutivo imprimible con las unidades críticas filtradas.",
            )
            dr2.download_button(
                "📊 Exportar Sala 900 a Excel (.xlsx)",
                data=flib.exportar_catalogo_biblioteca_excel_bytes(df_rv_ord, "Sala900_Riesgos"),
                file_name="Biblioteca_Sala900_Riesgos.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                key="flib_rie_dl_xl",
                width="stretch",
                help="Exporta el inventario de unidades críticas de la Sala 900 en Excel (.xlsx).",
            )

    # ==========================================================================
    # TAB 4: ARCHIVAR Y AUTOCLASIFICAR NUEVO EJEMPLAR (SELECTORES REACTIVOS)
    # ==========================================================================
    with tab_archivar:
        st.markdown("#### 📥 Archivar y Autoclasificar Nuevo Ejemplar en la Biblioteca de Alejandría")
        st.caption(
            "Ingresa cualquier coordenada (o usa automáticamente el centroide del territorio activo en **El Aleph**) "
            "para que **PostGIS (`ST_Intersects`)** resuelva toda su genealogía Administrativa e IDEAM y genere su "
            "signatura oficial antes de archivarla."
        )

        lat_def, lon_def = _centroide_poligono_seguro(gdf_aleph)
        ac1, ac2, ac3 = st.columns([1.0, 1.0, 1.3], vertical_alignment="bottom")
        lat_in = ac1.number_input("Latitud (WGS84):", value=lat_def, format="%.6f", step=0.001, key="flib_new_lat", help="Latitud del punto o centroide de la muestra en EPSG:4326.")
        lon_in = ac2.number_input("Longitud (WGS84):", value=lon_def, format="%.6f", step=0.001, key="flib_new_lon", help="Longitud del punto o centroide de la muestra en EPSG:4326.")
        if ac3.button(
            "🧭 Autoclasificar Coordenada en PostGIS",
            type="primary",
            key="flib_btn_autoclas",
            width="stretch",
            help="Ejecuta `ST_Intersects` contra `public.territorio_unidades` y `public.cuencas` para completar Subregión, CAR, Municipio, Barrio/Vereda y AH→NSS3.",
        ):
            with st.spinner("Ejecutando cruce espacial PostGIS (`territorio_unidades` + `cuencas`)..."):
                gen_auto = flib.autoclasificar_coordenada_postgis(lat_in, lon_in)
            st.session_state["flib_last_gen_auto"] = gen_auto

        gen_act = st.session_state.get("flib_last_gen_auto") or {}
        if gen_act:
            st.success(
                f"📍 **Genealogía PostGIS resuelta:** "
                f"🏛️ `{gen_act.get('subregion') or '—'}` · CAR `{gen_act.get('car') or '—'}` · "
                f"Mpio `{gen_act.get('municipio') or '—'}` · Barrio/Vereda `{gen_act.get('barrio_vereda') or '—'}`  \n"
                f"🌊 IDEAM: AH `{gen_act.get('ah') or '—'}` → ZH `{gen_act.get('zh') or '—'}` → "
                f"SZH `{gen_act.get('szh') or '—'}` → NSS3 `{gen_act.get('nss3') or '—'}` (`{gen_act.get('cod_nss3') or '—'}`)"
            )

        # Selectores reactivos FUERA de st.form para que Sub-colección cambie en vivo al elegir Sala
        ra1, ra2 = st.columns([1.15, 1.25])
        sala_in = ra1.selectbox(
            "Sala Tipológica (100–900):",
            options=list(flib.SALAS_BIBLIOTECA.keys()),
            key="flib_f_sala_reactiva",
            help="Al cambiar la Sala, el listado de Sub-colecciones a la derecha se actualiza automáticamente.",
        )
        subs_dict = flib.SALAS_BIBLIOTECA[sala_in]["subtipos"]
        sub_in = ra2.selectbox(
            "Sub-colección / Subtipo:",
            options=list(subs_dict.keys()),
            format_func=lambda k: f"{subs_dict[k][0]} — {subs_dict[k][1]}",
            key=f"flib_f_sub_reactiva_{sala_in}",
            help="Subclasificación decimal específica de la sala elegida.",
        )

        with st.form("flib_form_archivar", clear_on_submit=False):
            fa1, fa2 = st.columns([1.5, 1.1])
            tit_in = fa1.text_input(
                "Título / Nombre del ejemplar:",
                value=f"{subs_dict[sub_in][1]} — {nombre_territorio}",
                key="flib_f_tit",
                help="Nombre descriptivo del registro (especie, quebrada, barrio, afloramiento o evento).",
            )
            ses_in = fa2.text_input("Sesión / Campaña:", value="Campaña Antioquia 2026", key="flib_f_ses", help="Agrupación temática o proyecto.")

            fb1, fb2, fb3 = st.columns([0.9, 0.9, 1.2])
            d2_in = fb1.number_input("D₂D (opcional, 0=N/D):", min_value=0.0, max_value=2.0, value=0.0, step=0.01, key="flib_f_d2", help="Dimensión fractal 2D si ya fue calculada.")
            itmf_in = fb2.number_input("I_TMF (0=N/D):", min_value=0.0, max_value=100.0, value=0.0, step=1.0, key="flib_f_itmf", help="Índice de torrencialidad si aplica.")
            obs_in = fb3.text_input("Autor / Equipo:", value="SIHCLI-POTER", key="flib_f_obs", help="Persona o equipo responsable.")

            img_up = st.file_uploader(
                "Imagen / Mapa / Fotografía del ejemplar (opcional — se guarda miniatura optimizada):",
                type=["png", "jpg", "jpeg", "webp"],
                key="flib_f_img",
                help="Adjunta una fotografía de campo, mapa o captura para mostrarla en la galería visual de la biblioteca.",
            )
            not_in = st.text_input("Notas técnicas / observaciones:", value="", placeholder="Ej. Afloramiento fracturado, cicatriz de deslizamiento o copa de roble", key="flib_f_not")

            sub_ok = st.form_submit_button(
                f"💾 Archivar Ejemplar en {sala_in} (`public.fractaloteca_biblioteca`)",
                type="primary",
                width="stretch",
            )

        if sub_ok:
            met_in = {}
            if d2_in > 0:
                met_in["d2d_fractal"] = float(d2_in)
            if itmf_in > 0:
                met_in["itmf"] = float(itmf_in)
            ok_a, msg_a, sig_a = flib.archivar_ejemplar_biblioteca(
                titulo=tit_in,
                sala_codigo=sala_in,
                subtipo=sub_in,
                sesion_coleccion=ses_in,
                lat=lat_in,
                lon=lon_in,
                genealogia=gen_act,
                metricas=met_in,
                fuente_datos="Archivo Manual / Campo",
                png_bytes_miniatura=img_up.getvalue() if img_up is not None else None,
                observador=obs_in,
                notas=not_in,
                autoclasificar_si_falta=True,
            )
            if ok_a:
                _cargar_catalogo_cacheado.clear()
                st.success(f"✅ {msg_a} Pulsa **🔄 Refrescar Catálogo** para verlo al instante en las Salas.")
            else:
                st.error(msg_a)

    # ==========================================================================
    # TAB 5 (FASE 7B): GENERADOR MASIVO DE LÁMINAS DE REDES + ENRUTADOR MULTI-FUENTE
    # ==========================================================================
    with tab_gen_redes:
        st.markdown("#### 🏭 Publicador Masivo de Láminas de Redes Hídricas y Enrutador Multi-Fuente (Fase 7B)")
        st.caption(
            "Evalúa automáticamente la **mejor fuente de elevación disponible** según escala y ubicación "
            "(GeoMedellín LiDAR / AMVA → DEM Local SIHCLI → FABDEM / MERIT Hydro en GEE), genera láminas PNG "
            "descargables en lote con su signatura oficial, las archiva en la **Sala `100 · HID`** (+ Supabase Storage) "
            "y empaqueta todo en un **`.zip` descargable**."
        )

        p_dem_eff, p_cov_eff = _resolver_rasters_biblioteca(path_dem=path_dem, path_cov=path_cov, necesita_dem=False, necesita_cov=False)

        # Bloque 1: Diagnóstico en vivo del Enrutador Multi-Fuente para el territorio activo de El Aleph
        gdf_act = (
            gdf_aleph
            if (gdf_aleph is not None and not getattr(gdf_aleph, "empty", True))
            else st.session_state.get("aleph_poligono")
        )
        if gdf_act is not None and not getattr(gdf_act, "empty", True):
            ruta_act = fbp.seleccionar_fuente_optima_unidad(
                gdf_unidad=gdf_act,
                path_dem_local=p_dem_eff,
                path_cov_local=p_cov_eff,
            )
            st.markdown(
                f'<div style="border:1px solid #cbd5e1;border-left:5px solid #0284c7;border-radius:10px;'
                f'padding:10px 14px;background:#f0f9ff;margin-bottom:12px;font-size:0.82rem;color:#0f172a;">'
                f'<b>🧭 Enrutador Multi-Fuente para <i>{html.escape(nombre_territorio)}</i> (~{ruta_act["area_km2_est"]:,.1f} km²):</b> '
                f'<span style="color:#0369a1;font-weight:700;">{html.escape(ruta_act["tier"])}</span><br>'
                f'<b>Fuente seleccionada en la app:</b> {html.escape(ruta_act["fuente_dem_activa"])} · '
                f'<b>Grilla óptima:</b> <code>{ruta_act["max_dim_recomendado"]} px</code> · '
                f'<b>Umbral cabecera:</b> <code>{ruta_act["umbral_area_km2_recomendado"] or "Auto (" + str(ruta_act["percentil_d8_recomendado"]) + "%)"}</code><br>'
                f'<b>Respaldo / contraste GEE:</b> {html.escape(ruta_act["fuente_gee_alterna"])} — '
                f'<span style="color:#334155;">{html.escape(ruta_act["justificacion"])}</span></div>',
                unsafe_allow_html=True,
            )
            with st.expander(f"🛰️ Ver receta Google Earth Engine (FABDEM / MERIT Hydro) para {nombre_territorio}"):
                st.code(
                    fbp.generar_receta_gee_contraste(nombre_territorio, ruta_act["bbox_wgs84"], ruta_act["area_km2_est"]),
                    language="javascript",
                )

        # Bloque 2: Generador Masivo Incremental de Láminas PNG de Redes Hídricas
        st.markdown("##### 📦 Generación Automática en Lote de Imágenes de Redes Hídricas (`Sala 100 · HID`)")
        if fhr_ui is None:
            st.warning("No se encontró `fractal_hydro_risk_ui` para precargar los catálogos PostGIS.")
        else:
            cat_opc = [
                "🌊 Cuencas Hidrográficas (public.cuencas — NSS3 / NSS2 / NSS1 / SZH)",
                "🏛️ Unidades Territoriales Pre-Disueltas (public.territorio_unidades)",
            ]
            c_src = st.selectbox(
                "Catálogo geográfico origen:",
                options=cat_opc,
                key="flib7b_cat_src",
                help="Elige si deseas generar láminas de redes hídricas para cuencas IDEAM o para municipios/subregiones/CARs/veredas.",
            )

            gdf_pub = None
            df_attrs_cuencas = None
            cuencas_meta_sql: Optional[Dict[str, Any]] = None
            col_nom_pub = "etiqueta_unidad"
            niv_pub_lbl = "cuenca_nss3_unica"

            if c_src.startswith("🌊"):
                info_c, err_c = fhr_ui._inspeccionar_cuencas_postgis_cache()
                if err_c or not info_c.get("geom_col"):
                    st.warning(f"No se pudo leer `public.cuencas`: {err_c}")
                else:
                    cols_ord, _ = fhr_ui._ordenar_columnas_semanticas(info_c["attr_cols"])
                    p1, p2 = st.columns([1.2, 1.4])
                    col_f = p1.selectbox(
                        "Acotar por subzona/zona (opcional):",
                        options=["(Todas)"] + cols_ord,
                        key="flib7b_cu_colf",
                        help="Acota el lote a una SZH, ZH o NSS1 específica si deseas publicar por cuenca mayor.",
                    )
                    val_f = "(Todas)"
                    if col_f != "(Todas)":
                        from modules import fractal_matriz_db as fmdb
                        vals_f = ["(Todas)"] + fmdb.listar_valores_distintos_columna_postgis("cuencas", col_f)
                        val_f = p2.selectbox(f"Valor de `{col_f}`:", options=vals_f, key=f"flib7b_cu_valf_{col_f}")
                    else:
                        p2.caption("⚡ Carga instantánea en 2 etapas: solo lee atributos aquí y descarga geometrías del lote activo al ejecutar.")

                    # ETAPA 1 (instantánea, 0 geometrías): cargar solo atributos para listar unidades y progreso sin saturar SSL
                    with st.spinner("Consultando índice ligero de `public.cuencas` (solo atributos, sin saturar SSL)..."):
                        df_raw_c, err_lc = _cargar_atributos_cuencas_cache(
                            tuple(info_c["attr_cols"]),
                            col_filtro=None if col_f == "(Todas)" else col_f,
                            valor_filtro=val_f,
                        )
                    if err_lc:
                        st.error(err_lc)
                    elif df_raw_c is not None and not df_raw_c.empty:
                        df_attrs_cuencas = fhr_ui._enriquecer_claves_unicas_cuencas(df_raw_c)
                        cols_p, _ = fhr_ui._ordenar_columnas_semanticas(list(df_attrs_cuencas.columns))
                        col_nom_pub = st.selectbox(
                            "Escala de cuencas a publicar:",
                            options=cols_p,
                            index=0,
                            key="flib7b_cu_colnom",
                            help="Elige `cuenca_nss3_unica` (microcuencas), `cuenca_nss2_unica`, `cuenca_nss1_unica`, `nom_szh`, `nomzh` o `nomah`.",
                        )
                        niv_pub_lbl = str(col_nom_pub)
                        cuencas_meta_sql = {
                            "geom_col": info_c["geom_col"],
                            "attr_cols": info_c["attr_cols"],
                            "col_filtro": None if col_f == "(Todas)" else col_f,
                            "valor_filtro": val_f,
                        }
            else:
                df_nivs, err_n = fhr_ui._listar_niveles_territorio_unidades_postgis()
                if err_n or df_nivs.empty:
                    st.warning(f"No se pudo leer `public.territorio_unidades`: {err_n}")
                else:
                    nivs_l = df_nivs["nivel"].astype(str).tolist()
                    u1, u2 = st.columns([1.2, 1.3])
                    niv_sel_u = u1.selectbox("Nivel territorial:", options=nivs_l, key="flib7b_tu_niv")
                    padres_u = fhr_ui._listar_padres_por_nivel_postgis(niv_sel_u)
                    pad_sel_u = u2.selectbox("Filtrar por padre (opcional):", options=["(Todos)"] + padres_u, key=f"flib7b_tu_pad_{niv_sel_u}")
                    with st.spinner(f"Cargando `{niv_sel_u}` desde `public.territorio_unidades`..."):
                        gdf_pub, err_gu = fhr_ui._cargar_territorio_unidades_postgis(niv_sel_u, pad_sel_u)
                    if err_gu:
                        st.error(err_gu)
                    col_nom_pub = "etiqueta_unidad"
                    niv_pub_lbl = str(niv_sel_u)

            df_ref_nombres = df_attrs_cuencas if df_attrs_cuencas is not None else gdf_pub
            if df_ref_nombres is not None and not df_ref_nombres.empty:
                nombres_u = sorted(df_ref_nombres[col_nom_pub].fillna("Sin nombre").astype(str).str.strip().unique().tolist())
                ya_lam = flib.listar_unidades_con_lamina_biblioteca(sala_codigo="100 · HID", nivel_unidad=niv_pub_lbl)
                pend_lam = [u for u in nombres_u if u not in ya_lam and u.lower() not in ya_lam]
                n_ya = len(nombres_u) - len(pend_lam)
                st.progress(
                    n_ya / float(max(1, len(nombres_u))),
                    text=f"🖼️ Láminas de redes publicadas en Sala `100 · HID` (`{niv_pub_lbl}`): **{n_ya:,} / {len(nombres_u):,}** · **{len(pend_lam):,} pendientes**",
                )

                o1, o2, o3, o4 = st.columns([1.15, 1.0, 1.15, 1.0])
                n_lote_pub = o1.slider(
                    "Tamaño del lote de láminas:",
                    min_value=1,
                    max_value=min(40, max(1, len(pend_lam) if pend_lam else len(nombres_u))),
                    value=min(10, max(1, len(pend_lam) if pend_lam else len(nombres_u))),
                    key=f"flib7b_nlote_{niv_pub_lbl}_{len(pend_lam)}",
                    help="Genera láminas PNG de alta nitidez en bloques seguros de 10–40 unidades y acumula tu avance en PostGIS.",
                )
                enrut_auto = o2.checkbox(
                    "🧭 Enrutador Auto",
                    value=True,
                    key="flib7b_enrut_auto",
                    help="Elige automáticamente resolución y umbral según el área y ubicación de cada unidad.",
                )
                subir_st = o3.checkbox(
                    "☁️ Subir PNG a Supabase Storage",
                    value=True,
                    key="flib7b_up_storage",
                    help="Sube cada PNG HD al bucket `fractaloteca` (si hay clave configurada) y además guarda siempre miniatura en PostGIS + paquete ZIP.",
                )
                bucket_in = o4.text_input("Bucket Storage:", value="fractaloteca", key="flib7b_bucket", help="Nombre del bucket público en Supabase Storage.")

                ses_pub = st.text_input(
                    "Colección / Sesión en Biblioteca:",
                    value=f"Atlas Redes Hídricas ({niv_pub_lbl})",
                    key=f"flib7b_ses_{niv_pub_lbl}",
                )

                lista_lote = pend_lam[:n_lote_pub] if pend_lam else nombres_u[:n_lote_pub]
                if st.button(
                    f"🚀 Generar y Publicar {len(lista_lote)} Láminas de Redes Hídricas (Sala 100 · HID)",
                    type="primary",
                    key="flib7b_btn_run",
                    width="stretch",
                    help="Descarga únicamente las geometrías del lote seleccionado, extrae el DEM, genera láminas PNG HD con signatura oficial, archiva en la Biblioteca y crea paquete ZIP.",
                ):
                    p_dem_run, p_cov_run = _resolver_rasters_biblioteca(path_dem=path_dem, path_cov=path_cov, necesita_dem=True, necesita_cov=False)
                    if not p_dem_run or not os.path.isfile(p_dem_run):
                        st.error("No se encontró el DEM local ni en Smart Cache para generar las láminas.")
                    else:
                        gdf_sub = None
                        if cuencas_meta_sql is not None and df_attrs_cuencas is not None:
                            # ETAPA 2: descargar ÚNICAMENTE las 10–40 geometrías del lote activo (rápido y a prueba de SSL)
                            from modules import fractal_matriz_db as fmdb

                            col_sql_k, vals_k = _resolver_columna_sql_y_valores_lote(df_attrs_cuencas, col_nom_pub, lista_lote)
                            with st.spinner(f"Descargando solo {len(vals_k)} geometrías del lote desde `public.cuencas`..."):
                                gdf_lote_raw, err_gl = fmdb.cargar_geometrias_lote_postgis(
                                    tabla="cuencas",
                                    geom_col=cuencas_meta_sql["geom_col"],
                                    attr_cols=cuencas_meta_sql["attr_cols"],
                                    col_clave_sql=col_sql_k,
                                    valores_clave=vals_k,
                                    col_filtro=cuencas_meta_sql["col_filtro"],
                                    valor_filtro=cuencas_meta_sql["valor_filtro"],
                                    simplify_tol=0.00005,
                                )
                            if err_gl:
                                st.error(f"Error descargando geometrías del lote: {err_gl}")
                            elif gdf_lote_raw is not None and not gdf_lote_raw.empty:
                                gdf_lote_enr = fhr_ui._enriquecer_claves_unicas_cuencas(gdf_lote_raw)
                                gdf_sub = gdf_lote_enr[gdf_lote_enr[col_nom_pub].fillna("Sin nombre").astype(str).str.strip().isin(set(lista_lote))].copy()
                        elif gdf_pub is not None:
                            gdf_sub = gdf_pub[gdf_pub[col_nom_pub].fillna("Sin nombre").astype(str).str.strip().isin(set(lista_lote))].copy()

                        if gdf_sub is not None and not gdf_sub.empty:
                            gdf_dis, _ = fhr_ui._disolver_unidades_por_columna(gdf_sub, col_nom_pub)
                            prog = st.progress(0.0, text="Iniciando publicación masiva de redes hídricas...")

                            def _cb_p(i_c: int, tot_c: int, nom_c: str) -> None:
                                prog.progress(i_c / float(max(1, tot_c)), text=f"Generando lámina ({i_c}/{tot_c}): **{nom_c}**")

                            res_pub = fbp.ejecutar_lote_publicacion_redes(
                                gdf_unidades=gdf_dis,
                                col_nombre=col_nom_pub,
                                nivel_unidad=niv_pub_lbl,
                                path_dem=p_dem_run,
                                path_cov=p_cov_run,
                                sesion_coleccion=ses_pub,
                                bucket_storage=bucket_in.strip() or "fractaloteca",
                                subir_storage=bool(subir_st),
                                guardar_biblioteca_sql=True,
                                modo_enrutador_auto=bool(enrut_auto),
                                progress_cb=_cb_p,
                            )
                            prog.empty()
                            _cargar_catalogo_cacheado.clear()
                            st.session_state["flib7b_last_pub"] = res_pub
                        elif cuencas_meta_sql is not None:
                            st.warning("No se encontraron geometrías válidas para este lote en `public.cuencas`.")

                res_pub = st.session_state.get("flib7b_last_pub")
                if res_pub and res_pub.get("n_generadas", 0) > 0:
                    st.success(
                        f"✅ **{res_pub['n_generadas']} láminas PNG HD generadas** · "
                        f"🏛️ **{res_pub['n_sql_ok']} archivadas en Biblioteca PostGIS** · "
                        f"☁️ **{res_pub['n_storage_ok']} subidas a Supabase Storage**"
                    )
                    if res_pub.get("nota_storage") and res_pub.get("n_storage_ok", 0) == 0:
                        st.info(f"ℹ️ Storage: {res_pub['nota_storage']}")
                    if res_pub.get("errores"):
                        with st.expander(f"⚠️ {len(res_pub['errores'])} unidades omitidas"):
                            for e_i in res_pub["errores"]:
                                st.markdown(f"- {e_i}")

                    st.download_button(
                        f"📦 Descargar Paquete Completo de {res_pub['n_generadas']} Láminas HD (.ZIP)",
                        data=res_pub["zip_bytes"],
                        file_name=f"Laminas_Redes_Hidricas_{niv_pub_lbl}.zip",
                        mime="application/zip",
                        type="primary",
                        key="flib7b_dl_zip",
                        width="stretch",
                        help="Descarga todas las imágenes PNG de alta definición nombradas con su signatura bibliotecológica + catálogo CSV.",
                    )

                    # Vista previa compacta de hasta 6 láminas generadas
                    muestra = res_pub.get("muestra_pngs") or []
                    if muestra:
                        cols_m = st.columns(3)
                        for idx_m, (fn_m, b_m) in enumerate(muestra):
                            with cols_m[idx_m % 3]:
                                st.markdown(
                                    f'<div style="border:1px solid #cbd5e1;border-radius:8px;padding:6px;background:#fff;margin-bottom:8px;">'
                                    f'<div style="width:100%;height:220px;display:flex;align-items:center;justify-content:center;background:#f8fafc;border-radius:5px;overflow:hidden;">'
                                    f'<img src="data:image/png;base64,{_b64_png(b_m)}" style="max-width:100%;max-height:220px;width:auto;height:auto;object-fit:contain;" /></div>'
                                    f'<div style="font-family:monospace;font-size:0.66rem;color:#475569;margin-top:4px;word-break:break-all;">{html.escape(fn_m)}</div></div>',
                                    unsafe_allow_html=True,
                                )
                    st.dataframe(res_pub["df_resumen"], width="stretch", hide_index=True)

    # ==========================================================================
    # TAB 6 (FASE 7B): CORRESPONDENCIA FRACTAL DE COBERTURAS DEL SUELO (Cob2026 -> SALA 500·PAI)
    # ==========================================================================
    with tab_cov_frac:
        st.markdown("#### 🗺️ Correspondencia Fractal de Coberturas del Suelo (`Cob2026` → Sala `500 · PAI`)")
        st.caption(
            "Calcula las firmas fractales reales (**Dimensión de Masa $D_{2D}$**, **Dimensión de Borde $D_{\\text{borde}}$**, "
            "**Lacunaridad $\\Lambda$** y **Fragmentación**) para **Bosques**, **Pastos**, **Cultivos**, **Minería / Suelos Desnudos**, "
            "**Zonas Urbanas** y **Cuerpos de Agua** dentro del territorio activo de *El Aleph*, y archiva el expediente en la **Sala `500 · PAI`**."
        )

        gdf_act_c = (
            gdf_aleph
            if (gdf_aleph is not None and not getattr(gdf_aleph, "empty", True))
            else st.session_state.get("aleph_poligono")
        )
        if gdf_act_c is None or getattr(gdf_act_c, "empty", True):
            st.info("Selecciona una cuenca, municipio, barrio o vereda en **El Aleph** para calcular las firmas fractales de sus coberturas `Cob2026`.")
        else:
            cc1, cc2, cc3 = st.columns([1.0, 1.0, 1.3], vertical_alignment="bottom")
            res_cov_px = cc1.selectbox(
                "Resolución análisis Cob2026:",
                options=[256, 384, 512, 768],
                index=2,
                key="flib7b_cov_res",
                help="512 px ofrece excelente precisión para Box-Counting de masa y borde en microcuencas y municipios.",
            )
            pct_min_c = cc2.slider(
                "Presencia mínima (%):",
                min_value=0.1,
                max_value=5.0,
                value=0.4,
                step=0.1,
                key="flib7b_cov_minpct",
                help="Umbral mínimo de área para incluir una macro-cobertura en el análisis fractal.",
            )
            btn_cov = cc3.button(
                f"🔬 Calcular Firmas Fractales Cob2026 ({nombre_territorio})",
                type="primary",
                key="flib7b_btn_cov",
                width="stretch",
                help="Recorta `Cob2026_Actualizada.tif` al polígono activo y calcula D₂D, D_borde, Lacunaridad y parches por macro-cobertura.",
            )

            ck_cov = f"flib7b_cov_res_{nombre_territorio}"
            if btn_cov:
                with st.spinner(f"Calculando firmas fractales de coberturas `Cob2026` para {nombre_territorio}..."):
                    _, p_cov_run = _resolver_rasters_biblioteca(path_dem=path_dem, path_cov=path_cov, necesita_dem=False, necesita_cov=True)
                    if not p_cov_run or not os.path.isfile(p_cov_run):
                        st.error("No se localizó el raster `Cob2026_Actualizada.tif` en caché local ni Smart Cache.")
                    else:
                        try:
                            res_c = fbp.analizar_correspondencia_fractal_coberturas(
                                gdf_poligono=gdf_act_c,
                                nombre_territorio=nombre_territorio,
                                path_cov=p_cov_run,
                                max_dim=int(res_cov_px),
                                pct_minimo=float(pct_min_c),
                            )
                            st.session_state[ck_cov] = res_c
                        except Exception as exc:
                            st.error(f"Error analizando coberturas Cob2026: {exc}")

            res_c = st.session_state.get(ck_cov)
            if res_c:
                df_cf = res_c["df_coberturas_fractal"]
                if df_cf.empty:
                    st.warning("No se encontraron coberturas por encima del umbral mínimo en este polígono.")
                else:
                    mc1, mc2, mc3, mc4 = st.columns(4)
                    mc1.metric("Área Cob2026", f"{res_c['area_total_ha']:,.1f} ha", f"px ≈ {res_c['pixel_size_m']:.0f} m")
                    mc2.metric("Macro-coberturas", f"{len(df_cf)}", "Evaluadas")
                    mc3.metric("Diversidad Shannon (H)", f"{res_c['shannon_paisaje_h']:.3f}", "Heterogeneidad", help="Índice de Shannon del mosaico de coberturas: 0 = monocobertura, >1.2 = paisaje muy heterogéneo.")
                    dom_r = df_cf.iloc[0]
                    mc4.metric("Cobertura Dominante", f"{dom_r['Icono']} {dom_r['Porcentaje_Area']:.1f}%", str(dom_r["Cobertura_Macro"])[:26])

                    # Mapa + Gráfico comparativo D2D Masa vs D_Borde + Lacunaridad
                    v1, v2 = st.columns([1.0, 1.35])
                    with v1:
                        st.markdown(
                            f'<div style="border:1px solid #cbd5e1;border-radius:10px;padding:8px;background:#fff;">'
                            f'<div style="font-weight:700;font-size:0.84rem;color:#0f172a;margin-bottom:5px;">🗺️ Mosaico Cob2026 — {html.escape(nombre_territorio)}</div>'
                            f'<div style="width:100%;height:310px;display:flex;align-items:center;justify-content:center;background:#f8fafc;border-radius:6px;overflow:hidden;">'
                            f'<img src="data:image/png;base64,{_b64_png(res_c["mapa_coberturas_png"])}" style="max-width:100%;max-height:310px;width:auto;height:auto;object-fit:contain;" />'
                            f'</div></div>',
                            unsafe_allow_html=True,
                        )
                    with v2:
                        fig_cf = go.Figure()
                        fig_cf.add_trace(go.Bar(
                            x=df_cf["Cobertura_Macro"],
                            y=df_cf["D2D_Masa"],
                            name="D₂D Masa (ocupación)",
                            marker_color=df_cf["Color_Hex"].tolist(),
                            text=[f"{v:.2f}" if pd.notna(v) else "" for v in df_cf["D2D_Masa"]],
                            textposition="outside",
                        ))
                        fig_cf.add_trace(go.Bar(
                            x=df_cf["Cobertura_Macro"],
                            y=df_cf["D_Borde"],
                            name="D_borde (complejidad de borde)",
                            marker_color="#0f172a",
                            opacity=0.65,
                            text=[f"{v:.2f}" if pd.notna(v) else "" for v in df_cf["D_Borde"]],
                            textposition="outside",
                        ))
                        fig_cf.update_layout(
                            title="Firma Fractal por Cobertura: D₂D Masa vs. D_borde",
                            yaxis=dict(title="Dimensión Fractal", range=[0.8, 2.15]),
                            barmode="group",
                            height=345,
                            legend=dict(orientation="h", yanchor="bottom", y=-0.34, xanchor="center", x=0.5),
                            margin=dict(l=15, r=15, t=40, b=60),
                        )
                        st.plotly_chart(fig_cf, width="stretch")

                    cols_sh = ["Icono", "Cobertura_Macro", "Porcentaje_Area", "Area_ha", "D2D_Masa", "R2_Masa", "D_Borde", "Lacunaridad", "N_Parches", "Compacidad", "Lectura_Ecologica_Fractal"]
                    st.dataframe(df_cf[cols_sh], width="stretch", hide_index=True)

                    ac_1, ac_2 = st.columns([1.3, 1.0])
                    if ac_1.button(
                        f"📚 Archivar Firmas de Coberturas en Sala 500 · PAI ({len(df_cf)} láminas)",
                        type="primary",
                        key=f"flib7b_arc_cov_{nombre_territorio}",
                        width="stretch",
                        help="Archiva cada macro-cobertura y el mosaico global Cob2026 con su miniatura y métricas fractales en la Sala `500 · PAI` de la Biblioteca de Alejandría.",
                    ):
                        lat_c, lon_c = res_c["centroide_latlon"]
                        gen_c = flib.autoclasificar_coordenada_postgis(lat_c, lon_c)
                        n_arc = 0
                        for _, row_c in df_cf.iterrows():
                            mac_n = str(row_c["Cobertura_Macro"])
                            ok_c, _, _ = flib.archivar_ejemplar_biblioteca(
                                titulo=f"{row_c['Icono']} {mac_n} ({row_c['Porcentaje_Area']:.1f}%) — {nombre_territorio}",
                                sala_codigo="500 · PAI",
                                subtipo=str(row_c["Subtipo_Biblioteca"]),
                                sesion_coleccion=f"Coberturas Cob2026 — {nombre_territorio[:36]}",
                                nivel_unidad="Cobertura Cob2026",
                                lat=lat_c,
                                lon=lon_c,
                                genealogia=gen_c,
                                metricas={
                                    "area_km2": round(float(row_c["Area_ha"]) / 100.0, 3),
                                    "d2d_fractal": row_c["D2D_Masa"],
                                    "r2_fractal": row_c["R2_Masa"],
                                    "lacunaridad": row_c["Lacunaridad"],
                                },
                                fuente_datos="Cob2026_Actualizada.tif (SIHCLI)",
                                resolucion_m=res_c["pixel_size_m"],
                                png_bytes_miniatura=res_c["miniaturas_por_macro"].get(mac_n),
                                observador="Motor Coberturas 7B",
                                notas=f"D_borde={row_c['D_Borde']} · Parches={row_c['N_Parches']} · {row_c['Lectura_Ecologica_Fractal']}",
                                autoclasificar_si_falta=False,
                            )
                            if ok_c:
                                n_arc += 1
                        _cargar_catalogo_cacheado.clear()
                        st.success(f"✅ **{n_arc} ejemplares de coberturas archivados** en la **Sala `500 · PAI`**! Pulsa **🔄 Refrescar Catálogo** para verlos en la Estantería.")

                    slug_c = "".join(ch if ch.isalnum() else "_" for ch in str(nombre_territorio)).strip("_")[:28] or "Cuenca"
                    ac_2.download_button(
                        "📊 Descargar Firmas Coberturas (.xlsx)",
                        data=fbp.exportar_coberturas_fractal_excel_bytes(res_c),
                        file_name=f"Fractales_Coberturas_Cob2026_{slug_c}.xlsx",
                        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        key=f"flib7b_dl_cov_xl_{slug_c}",
                        width="stretch",
                        help="Exporta a Excel el perfil fractal completo (D₂D masa, D_borde, Lacunaridad, parches y lectura ecológica) de todas las coberturas.",
                    )

    # ==========================================================================
    # TAB 7C: GEO-FRACTAL, DISCORDANCIAS SGC Y EVENTOS EXTREMOS (k_sn, Δα, β)
    # ==========================================================================
    with tab_geo_ext:
        fgeo.render_geofractal_y_extremos_ui(
            nombre_territorio=nombre_territorio,
            gdf_aleph=gdf_aleph,
            path_dem=path_dem,
        )

    # ==========================================================================
    # TAB 7 (FASE 7D): HUMEDALES (HAND + TWI) Y POTENCIAL DE ACUÍFEROS (GWP)
    # ==========================================================================
    with tab_gw:
        fhgw.render_humedales_y_acuiferos_ui(
            nombre_territorio=nombre_territorio,
            gdf_aleph=gdf_aleph,
            path_dem=path_dem,
            path_cov=path_cov,
        )

