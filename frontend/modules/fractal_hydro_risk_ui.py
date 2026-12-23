# frontend/modules/fractal_hydro_risk_ui.py
"""
Fase 6B — Interfaz Streamlit para:
  1. Panel Comparativo 2×2 (Calles · Estructuras Geológicas · Red de Drenaje · Red Real Integrada)
     con flechas de sentido del agua / pendiente, zonas críticas de inundación (TWI) y
     corredores de torrencialidad (SPI), Índice de Torrencialidad (Ct, Melton M, I_TMF) y
     Visor Interactivo en Pantalla Completa.
  2. Matriz Maestra Multi-Cuenca (Unidades de Análisis) con ejecución por lote,
     ranking visual y exportación a Excel (.xlsx), CSV, GeoJSON temático y HTML -> PDF.
"""

from __future__ import annotations

import base64
import io
import json
import os
from typing import Any, Dict, List, Optional, Tuple

import geopandas as gpd
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

try:
    from modules import fractal_aleph_ingest as fai
    from modules import fractal_hydro_risk as fhr
except ImportError:
    import fractal_aleph_ingest as fai
    import fractal_hydro_risk as fhr


def _b64_png(png_bytes: bytes) -> str:
    return base64.b64encode(png_bytes).decode("ascii")


def _resolver_rasters_cloud_o_local(
    path_dem: Optional[str],
    path_cov: Optional[str],
    url_dem: Optional[str],
    url_cov: Optional[str],
    necesita_cov: bool = True,
) -> Tuple[Optional[str], Optional[str]]:
    """Obtiene rutas locales de DEM y Cob2026 usando caché local o Smart Cache Cloud Native."""
    rasters = fai.localizar_rasters_sihcli(
        path_cov_hint=path_cov or st.session_state.get("path_cov_fractal_cache"),
        path_dem_hint=path_dem or st.session_state.get("path_dem_fractal_cache"),
        session_state=dict(st.session_state),
    )
    p_dem = rasters.get("path_dem")
    p_cov = rasters.get("path_cov")

    url_dem_eff = url_dem
    if not url_dem_eff:
        try:
            from modules.config import Config
            url_dem_eff = getattr(Config, "DEM_FILE_PATH", None)
        except Exception:
            url_dem_eff = None

    try:
        from modules.hydro_physics import download_raster_secure
    except Exception:
        download_raster_secure = None

    if not p_dem and download_raster_secure is not None and url_dem_eff:
        p_dem = download_raster_secure(url_dem_eff)
        if p_dem:
            st.session_state["path_dem_fractal_cache"] = p_dem

    if necesita_cov and not p_cov and download_raster_secure is not None and url_cov:
        p_cov = download_raster_secure(url_cov)
        if p_cov:
            st.session_state["path_cov_fractal_cache"] = p_cov

    return p_dem, p_cov


def _descubrir_catalogos_unidades_sihcli() -> Dict[str, Any]:
    """
    Detecta automáticamente capas de unidades de análisis (cuencas, NSS3, municipios,
    veredas, barrios) ya presentes en `st.session_state` o en `modules.config.Config`.
    """
    encontrados: Dict[str, Any] = {}

    # 1. Buscar GeoDataFrames ya cargados en st.session_state con >= 2 polígonos
    for k, val in list(st.session_state.items()):
        if isinstance(val, gpd.GeoDataFrame) and len(val) >= 2 and "geometry" in val.columns:
            encontrados[f"Sesión activa: {k} ({len(val)} unidades)"] = ("gdf", val)

    # 2. Buscar URLs o rutas geoespaciales declaradas en Config (cuencas, subcuencas, municipios, veredas, barrios)
    try:
        from modules.config import Config
        for attr in sorted(dir(Config)):
            if attr.startswith("_"):
                continue
            val = getattr(Config, attr, None)
            if isinstance(val, str) and any(
                val.lower().endswith(ext) for ext in (".geojson", ".json", ".gpkg", ".parquet", ".shp")
            ):
                if any(
                    kw in attr.lower()
                    for kw in ("cuenca", "subcuenca", "nss", "muni", "vereda", "barrio", "comuna", "subreg", "car")
                ):
                    encontrados[f"Catálogo Config: {attr}"] = ("url_or_path", val)
    except Exception:
        pass

    return encontrados


@st.cache_data(show_spinner=False, ttl=3600)
def _cargar_gdf_desde_fuente(fuente: str) -> gpd.GeoDataFrame:
    """Carga un GeoDataFrame desde URL HTTP o ruta local (GeoJSON, GPKG, Parquet)."""
    import requests

    if fuente.lower().startswith(("http://", "https://")):
        r = requests.get(fuente, timeout=30)
        r.raise_for_status()
        if fuente.lower().endswith(".parquet"):
            return gpd.read_parquet(io.BytesIO(r.content))
        return gpd.read_file(io.BytesIO(r.content))
    if fuente.lower().endswith(".parquet"):
        return gpd.read_parquet(fuente)
    return gpd.read_file(fuente)


def _elegir_columna_nombre(gdf: gpd.GeoDataFrame) -> str:
    cols = [c for c in gdf.columns if c != "geometry"]
    if not cols:
        return "index"
    prioridad = [
        "NOM_CUENCA", "NOMBRE_CUENCA", "NOMBRE", "nombre", "SUBCUENCA", "CUENCA",
        "NOM_MPIO", "MUNICIPIO", "NOM_VEREDA", "VEREDA", "NOMBRE_BARRIO", "BARRIO",
        "NOM_SUBREG", "NAME", "name", "ETIQUETA",
    ]
    for p in prioridad:
        if p in cols:
            return p
    # Preferir columnas de texto
    for c in cols:
        if gdf[c].dtype == object:
            return c
    return cols[0]


# ==============================================================================
# VISTA PRINCIPAL (6ª VISTA DE LA FRACTALOTECA)
# ==============================================================================
def render_hidrorriesgo_y_matriz_maestra(
    nombre_territorio: str = "Territorio Activo",
    gdf_aleph: Any = None,
    path_cov: Optional[str] = None,
    path_dem: Optional[str] = None,
    url_cov: Optional[str] = None,
    url_dem: Optional[str] = None,
) -> None:
    """Renderiza la 6ª vista: Redes 2×2 con Sentido del Agua, Torrencialidad y Matriz Maestra."""
    st.subheader("⚡ Hidromorfología Integrada, Sentido del Agua, Torrencialidad y Matriz Maestra")
    st.caption(
        "Separa visualmente **Calles**, **Estructuras Geológicas**, **Red de Drenaje D8** y **Red Real Integrada** "
        "con flechas de sentido de la pendiente, identifica **zonas críticas de inundación (TWI)** y "
        "**corredores de creciente/torrencialidad (SPI)**, calcula el **Índice de Torrencialidad ($C_t$, Melton $M$, $I_{TMF}$)** "
        "y genera la **Matriz Maestra** para múltiples cuencas o unidades de análisis."
    )

    tab_mapas, tab_matriz = st.tabs([
        "🗺️ Mapas 2×2 (Calles · Geología · Drenaje · Red Real) y Torrencialidad",
        "📊 Matriz Maestra Multi-Cuenca (Unidades de Análisis)",
    ])

    # ==========================================================================
    # TAB A: PANEL 2×2 + SENTIDO DEL AGUA + ZONAS TWI/SPI + TORRENCIALIDAD
    # ==========================================================================
    with tab_mapas:
        gdf_act = (
            gdf_aleph
            if (gdf_aleph is not None and not getattr(gdf_aleph, "empty", True))
            else st.session_state.get("aleph_poligono")
        )
        tiene_poly = gdf_act is not None and not getattr(gdf_act, "empty", True)

        if not tiene_poly:
            st.info(
                "Selecciona una cuenca, microcuenca, barrio, vereda o municipio en la barra lateral de "
                "**El Aleph** para ejecutar el análisis hidromorfológico integrado."
            )
        else:
            en_med = fai.poligono_en_cobertura_medellin(gdf_act)
            c1, c2, c3, c4 = st.columns([1.3, 1.0, 0.9, 1.1], vertical_alignment="bottom")
            pct_d8 = c1.slider(
                "Sensibilidad red D8 (percentil umbral):",
                min_value=88.0,
                max_value=98.0,
                value=94.5,
                step=0.5,
                key="fhr_pct_d8",
                help="Menor percentil = incluye más tributarios de Orden 1.",
            )
            inc_osm = c2.checkbox(
                "🛣️ Descargar calles OSM con pendiente DEM",
                value=True,
                key="fhr_inc_osm",
            )
            res_px = c3.selectbox(
                "Resolución DEM:",
                options=[256, 384, 512],
                index=1,
                key="fhr_max_dim",
            )
            lanzar = c4.button(
                "🚀 Generar 4 Mapas y Riesgo",
                type="primary",
                key="fhr_btn_run",
                width="stretch",
            )

            cache_key = f"fhr_last_res_{nombre_territorio}"
            if lanzar:
                with st.spinner(f"☁️ Procesando DEM, D8, TWI/SPI, calles OSM y torrencialidad para {nombre_territorio}..."):
                    try:
                        p_dem, p_cov = _resolver_rasters_cloud_o_local(path_dem, path_cov, url_dem, url_cov, necesita_cov=True)
                        if not p_dem or not os.path.isfile(p_dem):
                            st.error("No se encontró el DEM local ni en Smart Cache para ejecutar el análisis.")
                        else:
                            res_hr = fhr.ejecutar_analisis_hidrorriesgo_poligono(
                                gdf_poligono=gdf_act,
                                nombre_territorio=nombre_territorio,
                                path_dem=p_dem,
                                path_cov=p_cov,
                                percentil_drenaje=float(pct_d8),
                                incluir_calles_osm=bool(inc_osm),
                                max_dim=int(res_px),
                            )
                            st.session_state[cache_key] = res_hr
                            st.success(
                                f"✅ Análisis completado para **{nombre_territorio}** "
                                f"({res_hr['ancho_km']:.2f} × {res_hr['alto_km']:.2f} km · "
                                f"{res_hr['hidro']['stats_dem']['n_flechas_drenaje']} flechas D8 · "
                                f"{res_hr['calles']['stats_calles']['n_tramos']} tramos viales orientados)."
                            )
                    except Exception as exc:
                        st.error(f"Error durante el análisis hidromorfológico: {exc}")

            res_hr = st.session_state.get(cache_key)
            if not res_hr:
                st.info(
                    f"Territorio listo: **{nombre_territorio}**. Pulsa **🚀 Generar 4 Mapas y Riesgo** "
                    "para construir las 2 columnas de mapas (Calles, Geología, Drenaje D8 y Red Real Integrada) "
                    "con sentido del agua, zonas críticas de inundación/creciente y el Índice de Torrencialidad."
                )
            else:
                torr = res_hr["torrencialidad"]
                sd = res_hr["hidro"]["stats_dem"]
                sc = res_hr["calles"]["stats_calles"]
                col_t = torr["color_hex"]

                # --- BANNER DE ÍNDICE DE TORRENCIALIDAD Y RIESGO ---
                st.markdown(
                    f'<div style="border:1px solid #e2e8f0;border-left:6px solid {col_t};border-radius:10px;'
                    f'padding:12px 16px;background:#ffffff;margin:6px 0 12px 0;box-shadow:0 2px 6px rgba(15,23,42,0.05);">'
                    f'<div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;">'
                    f'<div style="font-size:1.05rem;font-weight:700;color:#0f172a;">⚡ Índice de Torrencialidad Morfométrica–Fractal (I_TMF): '
                    f'<span style="color:{col_t};">{torr["indice_torrencialidad_tmf"]:.1f} / 100 — {torr["categoria_torrencialidad"]}</span></div>'
                    f'<div style="font-size:0.78rem;font-weight:700;color:{col_t};background:{col_t}18;padding:3px 10px;border-radius:999px;">'
                    f'{torr["tipo_amenaza_dominante"]}</div>'
                    f'</div>'
                    f'<div style="font-size:0.83rem;color:#475569;margin-top:4px;">'
                    f'Territorio: <b>{res_hr["nombre_territorio"]}</b> · Área DEM: <b>{sd["area_km2"]:.2f} km²</b> · '
                    f'Relieve: <b>{sd["relieve_m"]:.0f} m</b> ({sd["z_min_m"]:.0f}–{sd["z_max_m"]:.0f} m s.n.m.) · '
                    f'Bosque natural: <b>{res_hr["pct_bosque"] if res_hr["pct_bosque"] is not None else "N/D"}%</b> · '
                    f'Urbano/impermeable: <b>{res_hr["pct_urbano"] if res_hr["pct_urbano"] is not None else "N/D"}%</b>'
                    f'</div></div>',
                    unsafe_allow_html=True,
                )

                k1, k2, k3, k4, k5, k6 = st.columns(6)
                k1.metric("I_TMF (0–100)", f"{torr['indice_torrencialidad_tmf']:.1f}", torr["categoria_torrencialidad"])
                k2.metric("Coef. Ct (Gravelius)", f"{torr['coef_torrencialidad_ct']:.3f}", f"D₁={torr['densidad_orden1_d1']:.2f} · Dd={torr['densidad_drenaje_dd']:.2f}")
                k3.metric("Número de Melton", f"{torr['numero_melton']:.3f}", "≥0.30 = Detritos" if torr["numero_melton"] >= 0.30 else "<0.30 = Fluvial")
                k4.metric("Pendiente Media", f"{sd['pendiente_media_pct']:.1f}%", f"P90: {sd['pendiente_p90_pct']:.1f}%")
                k5.metric("💧 Zona Inundación (TWI)", f"{sd['pct_area_inundacion_twi']:.1f}%", f"{sd['area_inundacion_ha']:.1f} ha ({sd['n_zonas_inundacion']} zonas)")
                k6.metric("⚡ Corredor Creciente (SPI)", f"{sd['pct_area_torrencial_spi']:.1f}%", f"{sd['area_torrencial_ha']:.1f} ha ({sd['n_zonas_torrencialidad']} corr.)")

                # --- PANEL 2×2 DE MAPAS SINCRONIZADOS (2 COLUMNAS × 2 FILAS) ---
                st.markdown("#### 🗺️ Panel Comparativo (2 Columnas): Calles · Geología · Drenaje · Red Real Integrada")
                mp = res_hr["mapas_png"]

                col_l1, col_r1 = st.columns(2)
                with col_l1:
                    st.markdown(
                        f'<div style="border:1px solid #cbd5e1;border-radius:8px;padding:10px;background:#ffffff;">'
                        f'<div style="font-weight:700;font-size:0.92rem;color:#0f172a;margin-bottom:6px;">🛣️ 1. Red Vial / Calles con Sentido del Agua</div>'
                        f'<img src="data:image/png;base64,{_b64_png(mp["mapa_calles"])}" style="width:100%;height:330px;object-fit:contain;border-radius:4px;background:#f8fafc;" />'
                        f'<div style="font-size:0.77rem;color:#475569;margin-top:6px;">'
                        f'Flechas indican descenso de cota (z alta → z baja). Color por pendiente: '
                        f'<b style="color:#0284c7;">&lt;3% suave</b> · <b style="color:#d97706;">3–8% mod.</b> · '
                        f'<b style="color:#ea580c;">8–15% alta</b> · <b style="color:#b91c1c;">&gt;15% torrencial</b>. '
                        f'Tramos: <b>{sc["n_tramos"]}</b> ({sc["longitud_vial_km"]} km) · Torrenciales: <b>{sc["n_tramos_torrenciales"]}</b>.</div>'
                        f'</div>',
                        unsafe_allow_html=True,
                    )
                with col_r1:
                    st.markdown(
                        f'<div style="border:1px solid #cbd5e1;border-radius:8px;padding:10px;background:#ffffff;">'
                        f'<div style="font-weight:700;font-size:0.92rem;color:#0f172a;margin-bottom:6px;">🏔️ 2. Estructuras Geológicas y Lineamientos</div>'
                        f'<img src="data:image/png;base64,{_b64_png(mp["mapa_geologia"])}" style="width:100%;height:330px;object-fit:contain;border-radius:4px;background:#f8fafc;" />'
                        f'<div style="font-size:0.77rem;color:#475569;margin-top:6px;">'
                        f'Sobre sombreado topográfico (hillshade): <b style="color:#4e2a12;">crestas / lineamientos estructurales</b> (curvatura Laplaciana) '
                        f'y <b style="color:#b45309;">escarpes / quiebres fuertes de pendiente</b> que controlan la dirección del drenaje.</div>'
                        f'</div>',
                        unsafe_allow_html=True,
                    )

                st.write("")
                col_l2, col_r2 = st.columns(2)
                with col_l2:
                    st.markdown(
                        f'<div style="border:1px solid #cbd5e1;border-radius:8px;padding:10px;background:#ffffff;">'
                        f'<div style="font-weight:700;font-size:0.92rem;color:#0f172a;margin-bottom:6px;">🌊 3. Red de Drenaje Natural (D8) con Sentido del Agua</div>'
                        f'<img src="data:image/png;base64,{_b64_png(mp["mapa_drenaje"])}" style="width:100%;height:330px;object-fit:contain;border-radius:4px;background:#f8fafc;" />'
                        f'<div style="font-size:0.77rem;color:#475569;margin-top:6px;">'
                        f'Flujo continuo Priority-Flood D8 con grosor por acumulación y <b>{sd["n_flechas_drenaje"]} flechas aguas abajo</b>. '
                        f'D₂D = <b>{res_hr["fractal"].get("dimension_fractal_2d")}</b> · Orden <b>{res_hr["fractal"].get("orden_strahler_max")}</b> · '
                        f'Rb = <b>{res_hr["fractal"].get("relacion_bifurcacion_rb")}</b> · Ángulo agudo = <b>{res_hr["fractal"].get("angulo_mediano_deg")}°</b>.</div>'
                        f'</div>',
                        unsafe_allow_html=True,
                    )
                with col_r2:
                    st.markdown(
                        f'<div style="border:1px solid #cbd5e1;border-radius:8px;padding:10px;background:#ffffff;">'
                        f'<div style="font-weight:700;font-size:0.92rem;color:#0f172a;margin-bottom:6px;">⚡ 4. Red Real Integrada y Zonas Críticas (TWI / SPI)</div>'
                        f'<img src="data:image/png;base64,{_b64_png(mp["mapa_integrado"])}" style="width:100%;height:330px;object-fit:contain;border-radius:4px;background:#f8fafc;" />'
                        f'<div style="font-size:0.77rem;color:#475569;margin-top:6px;">'
                        f'Integra <b>Drenaje D8 + Calles orientadas + Geología</b> + '
                        f'<b style="color:#0891b2;">Zonas de Acumulación/Inundación TWI ({sd["area_inundacion_ha"]} ha)</b> + '
                        f'<b style="color:#dc2626;">Corredores de Creciente/Torrencialidad SPI ({sd["area_torrencial_ha"]} ha)</b>.</div>'
                        f'</div>',
                        unsafe_allow_html=True,
                    )

                # --- DESGLOSE DEL ÍNDICE DE TORRENCIALIDAD ---
                st.divider()
                st.markdown("#### 📈 Desglose del Índice de Torrencialidad Morfométrica–Fractal ($I_{TMF}$)")
                g_c1, g_c2 = st.columns([1.4, 1.0])
                with g_c1:
                    comp_d = torr["componentes_0_100"]
                    fig_t = go.Figure(data=[go.Bar(
                        x=list(comp_d.values()),
                        y=list(comp_d.keys()),
                        orientation="h",
                        marker_color=[col_t if v >= 65 else ("#d97706" if v >= 40 else "#0f766e") for v in comp_d.values()],
                        text=[f"{v:.1f}" for v in comp_d.values()],
                        textposition="auto",
                    )])
                    fig_t.update_layout(
                        title=f"Aporte de cada componente a I_TMF = {torr['indice_torrencialidad_tmf']:.1f} / 100",
                        xaxis=dict(title="Sub-índice normalizado (0–100)", range=[0, 105]),
                        height=280,
                        margin=dict(l=10, r=20, t=38, b=20),
                    )
                    st.plotly_chart(fig_t, width="stretch")
                with g_c2:
                    st.markdown("**Formulación Hidromorfológica Aplicada:**")
                    st.latex(r"C_t = D_1 \cdot D_d = \frac{N_1}{A} \cdot \frac{L_{\text{tot}}}{A}")
                    st.latex(r"M = \frac{(Z_{\max} - Z_{\min})_{\text{km}}}{\sqrt{A_{\text{km}^2}}}")
                    st.latex(r"\text{TWI} = \ln\!\left(\frac{a}{\tan\beta + 0.005}\right), \quad \text{SPI} = \ln(a\cdot\tan\beta + 1)")

                # --- VISOR INTERACTIVO PANTALLA COMPLETA (FOLIUM CON FLECHAS SVG Y TWI/SPI) ---
                st.divider()
                st.markdown("#### 🛰️ Visor Interactivo de Escorrentía Real (Flechas de Sentido del Agua + Zonas TWI/SPI)")
                from streamlit_folium import st_folium

                m_hr = fhr.construir_mapa_hidrorriesgo_folium(res_hr, gdf_poligono=gdf_act, en_medellin=en_med)
                html_hr = m_hr.get_root().render()
                slug_t = "".join(ch if ch.isalnum() else "_" for ch in str(nombre_territorio)).strip("_")[:32] or "Cuenca"

                d1, d2, d3, d4 = st.columns(4)
                d1.download_button(
                    "🖥️ Mapa Pantalla Completa (.HTML)",
                    data=html_hr.encode("utf-8"),
                    file_name=f"Hidrorriesgo_{slug_t}.html",
                    mime="text/html",
                    key="fhr_dl_html",
                    type="primary",
                    width="stretch",
                )
                d2.download_button(
                    "🛣️ Calles con Pendiente (GeoJSON)",
                    data=json.dumps(res_hr["calles"]["geojson_calles"], ensure_ascii=False).encode("utf-8"),
                    file_name=f"Calles_Pendiente_{slug_t}.geojson",
                    mime="application/geo+json",
                    key="fhr_dl_calles_gj",
                    width="stretch",
                )
                d3.download_button(
                    "💧 Zonas Inundación TWI (GeoJSON)",
                    data=json.dumps(res_hr["hidro"]["geojson_inundacion_twi"], ensure_ascii=False).encode("utf-8"),
                    file_name=f"Zonas_Inundacion_TWI_{slug_t}.geojson",
                    mime="application/geo+json",
                    key="fhr_dl_twi_gj",
                    width="stretch",
                )
                d4.download_button(
                    "⚡ Corredores SPI (GeoJSON)",
                    data=json.dumps(res_hr["hidro"]["geojson_torrencialidad_spi"], ensure_ascii=False).encode("utf-8"),
                    file_name=f"Corredores_Torrencialidad_SPI_{slug_t}.geojson",
                    mime="application/geo+json",
                    key="fhr_dl_spi_gj",
                    width="stretch",
                )

                st_folium(m_hr, width=None, height=620, returned_objects=[], key=f"fhr_folium_{slug_t}")

    # ==========================================================================
    # TAB B: MATRIZ MAESTRA MULTI-CUENCA / TODAS LAS UNIDADES DE ANÁLISIS
    # ==========================================================================
    with tab_matriz:
        st.markdown("#### 📊 Generador de Matriz Maestra para Múltiples Cuencas / Unidades de Análisis")
        st.caption(
            "Calcula en lote los indicadores fractales ($D_{2D}$, $R^2$, $\\Lambda$, $R_b$, $D_d$, azimut, $R$, $H$), "
            "coberturas (`Cob2026`), zonas críticas (`TWI`/`SPI`) y el **Índice de Torrencialidad ($C_t$, Melton $M$, $I_{TMF}$)** "
            "para un conjunto completo de cuencas, microcuencas, veredas, barrios o municipios."
        )

        catalogos = _descubrir_catalogos_unidades_sihcli()
        fuentes_opc = list(catalogos.keys()) + [
            "📂 Subir GeoJSON / GPKG de unidades de análisis",
            "🔗 Cargar catálogo desde URL (Supabase Storage / GeoJSON)",
            "🗄️ Consolidar todas las fichas guardadas en Fractaloteca PostGIS",
        ]

        f_sel = st.selectbox("Fuente de las unidades de análisis:", options=fuentes_opc, key="fhr_mm_fuente")

        gdf_lote: Optional[gpd.GeoDataFrame] = None
        if f_sel in catalogos:
            tipo_c, val_c = catalogos[f_sel]
            if tipo_c == "gdf":
                gdf_lote = val_c
            else:
                try:
                    gdf_lote = _cargar_gdf_desde_fuente(str(val_c))
                except Exception as exc:
                    st.error(f"No se pudo cargar el catálogo `{val_c}`: {exc}")
        elif f_sel.startswith("📂"):
            up_u = st.file_uploader(
                "Sube un archivo `.geojson`, `.json` o `.gpkg` con los polígonos de tus cuencas/unidades:",
                type=["geojson", "json", "gpkg"],
                key="fhr_mm_upload",
            )
            if up_u is not None:
                try:
                    gdf_lote = gpd.read_file(io.BytesIO(up_u.getvalue()))
                except Exception as exc:
                    st.error(f"Error leyendo archivo espacial: {exc}")
        elif f_sel.startswith("🔗"):
            url_u = st.text_input(
                "URL pública del GeoJSON / Parquet de cuencas o unidades (Supabase Storage):",
                value="",
                placeholder="https://.../storage/v1/object/public/geojson/subcuencas_nss3.geojson",
                key="fhr_mm_url",
            )
            if url_u.strip():
                try:
                    gdf_lote = _cargar_gdf_desde_fuente(url_u.strip())
                except Exception as exc:
                    st.error(f"No se pudo leer la URL: {exc}")
        else:
            # Consolidado instantáneo de la Fractaloteca PostGIS
            from modules.fractal_db import cargar_fractaloteca_completa

            df_pg = cargar_fractaloteca_completa(limit=1000)
            if df_pg.empty:
                st.info("Aún no hay fichas guardadas en la Fractaloteca PostGIS.")
            else:
                st.success(f"Consolidado instantáneo desde Supabase PostGIS: **{len(df_pg)}** registros.")
                cols_pg = [
                    c for c in (
                        "territorio", "especie_o_etiqueta", "tipologia", "subtipo",
                        "dimension_fractal_2d", "r2_ajuste", "lacunaridad_media",
                        "porosidad_optica_pct", "orden_strahler_max", "relacion_bifurcacion_rb",
                        "angulo_mediano_deg", "sinuosidad_media", "azimut_dominante_deg",
                        "anisotropia_direccional", "entropia_orientacion",
                        "densidad_red_escalada", "unidad_escala", "latitud", "longitud",
                    )
                    if c in df_pg.columns
                ]
                df_pg_m = df_pg[cols_pg].copy()
                st.dataframe(df_pg_m, width="stretch", hide_index=True)
                cp1, cp2 = st.columns(2)
                cp1.download_button(
                    "📊 Descargar Matriz PostGIS (.xlsx)",
                    data=fhr.exportar_matriz_maestra_excel_bytes(df_pg_m),
                    file_name="Matriz_Maestra_PostGIS_Fractaloteca.xlsx",
                    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    key="fhr_dl_pg_xlsx",
                    width="stretch",
                )
                cp2.download_button(
                    "📄 Descargar Matriz PostGIS (.csv)",
                    data=df_pg_m.to_csv(index=False).encode("utf-8"),
                    file_name="Matriz_Maestra_PostGIS_Fractaloteca.csv",
                    mime="text/csv",
                    key="fhr_dl_pg_csv",
                    width="stretch",
                )
            return

        # --- CONFIGURACIÓN Y EJECUCIÓN DEL LOTE MULTI-CUENCA ---
        if gdf_lote is not None and not gdf_lote.empty:
            st.success(f"Catálogo cargado: **{len(gdf_lote)} unidades espaciales** disponibles.")
            cols_attr = [c for c in gdf_lote.columns if c != "geometry"]
            col_def = _elegir_columna_nombre(gdf_lote)

            b1, b2, b3, b4 = st.columns([1.1, 1.4, 0.85, 0.85])
            col_nom = b1.selectbox(
                "Columna de nombre de unidad:",
                options=cols_attr if cols_attr else ["index"],
                index=cols_attr.index(col_def) if col_def in cols_attr else 0,
                key="fhr_mm_col_nom",
            )
            if col_nom == "index":
                nombres_disp = [f"Unidad_{i+1}" for i in range(len(gdf_lote))]
            else:
                nombres_disp = [str(v) for v in gdf_lote[col_nom].fillna("Sin nombre").tolist()]

            modo_sel_u = b2.radio(
                "Alcance del lote:",
                ["Seleccionar unidades específicas", "Primeras N unidades del catálogo"],
                horizontal=True,
                key="fhr_mm_alcance",
            )
            res_batch = b3.selectbox("Resolución lote:", options=[192, 256, 320], index=1, key="fhr_mm_res")
            pct_batch = b4.slider("Umbral D8 (%):", 90.0, 97.5, 94.5, 0.5, key="fhr_mm_pct")

            if modo_sel_u == "Seleccionar unidades específicas":
                elegidas = st.multiselect(
                    "Elige las cuencas / unidades a procesar en la Matriz Maestra:",
                    options=sorted(set(nombres_disp)),
                    default=sorted(set(nombres_disp))[: min(8, len(set(nombres_disp)))],
                    key="fhr_mm_multi",
                )
                if col_nom == "index":
                    gdf_run = gdf_lote.iloc[[int(e.split("_")[-1]) - 1 for e in elegidas]].copy()
                    gdf_run["Unidad_Nombre"] = elegidas
                    col_nom_run = "Unidad_Nombre"
                else:
                    gdf_run = gdf_lote[gdf_lote[col_nom].astype(str).isin(elegidas)].drop_duplicates(subset=[col_nom]).copy()
                    col_nom_run = col_nom
            else:
                n_top = st.slider(
                    "Número máximo de unidades a procesar en este lote (protege memoria en Streamlit Cloud):",
                    min_value=1,
                    max_value=min(120, len(gdf_lote)),
                    value=min(15, len(gdf_lote)),
                    key="fhr_mm_ntop",
                )
                gdf_run = gdf_lote.head(n_top).copy()
                if col_nom == "index":
                    gdf_run["Unidad_Nombre"] = [f"Unidad_{i+1}" for i in range(len(gdf_run))]
                    col_nom_run = "Unidad_Nombre"
                else:
                    col_nom_run = col_nom

            inc_cov_lote = st.checkbox(
                "Incluir % Bosque natural y % Urbano desde Cob2026_Actualizada.tif (recomendado para I_TMF completo)",
                value=True,
                key="fhr_mm_inc_cov",
            )

            if st.button(
                f"🚀 Ejecutar Matriz Maestra sobre {len(gdf_run)} unidades",
                type="primary",
                disabled=len(gdf_run) == 0,
                key="fhr_mm_run_btn",
                width="stretch",
            ):
                p_dem, p_cov = _resolver_rasters_cloud_o_local(path_dem, path_cov, url_dem, url_cov, necesita_cov=inc_cov_lote)
                if not p_dem or not os.path.isfile(p_dem):
                    st.error("No se pudo localizar el raster DEM para procesar el lote.")
                else:
                    prog = st.progress(0.0, text="Iniciando cálculo morfométrico en lote...")

                    def _cb(i_cur: int, tot: int, nom_u: str) -> None:
                        prog.progress(i_cur / float(max(1, tot)), text=f"Procesando ({i_cur}/{tot}): **{nom_u}**")

                    df_m, gdf_m, errs = fhr.ejecutar_matriz_maestra_lote(
                        gdf_unidades=gdf_run,
                        col_nombre=col_nom_run,
                        path_dem=p_dem,
                        path_cov=p_cov if inc_cov_lote else None,
                        percentil_drenaje=float(pct_batch),
                        max_dim=int(res_batch),
                        progress_cb=_cb,
                    )
                    prog.empty()
                    st.session_state["fhr_matriz_maestra_df"] = df_m
                    st.session_state["fhr_matriz_maestra_gdf"] = gdf_m
                    st.session_state["fhr_matriz_maestra_errs"] = errs

            df_m_res = st.session_state.get("fhr_matriz_maestra_df")
            gdf_m_res = st.session_state.get("fhr_matriz_maestra_gdf")
            errs_res = st.session_state.get("fhr_matriz_maestra_errs") or []

            if df_m_res is not None and not df_m_res.empty:
                st.success(f"✅ Matriz Maestra generada con **{len(df_m_res)} unidades** (ordenadas por Índice de Torrencialidad $I_{{TMF}}$).")
                if errs_res:
                    with st.expander(f"⚠️ {len(errs_res)} unidades omitidas (fuera del DEM o polígono muy pequeño)"):
                        for e in errs_res[:25]:
                            st.markdown(f"- {e}")

                st.dataframe(df_m_res, width="stretch", hide_index=True)

                # Gráficos comparativos del ranking multi-cuenca
                ch1, ch2 = st.columns(2)
                with ch1:
                    top_df = df_m_res.head(20)
                    colores_bar = [
                        "#dc2626" if v >= 75 else ("#ea580c" if v >= 55 else ("#d97706" if v >= 30 else "#15803d"))
                        for v in top_df["Indice_Torrencialidad_ITMF"]
                    ]
                    fig_rk = go.Figure(data=[go.Bar(
                        x=top_df["Indice_Torrencialidad_ITMF"],
                        y=top_df["Unidad_Analisis"],
                        orientation="h",
                        marker_color=colores_bar,
                        text=[f"{v:.1f}" for v in top_df["Indice_Torrencialidad_ITMF"]],
                        textposition="auto",
                    )])
                    fig_rk.update_layout(
                        title="Ranking de Torrencialidad I_TMF (Top 20 unidades)",
                        xaxis=dict(title="I_TMF (0–100)", range=[0, 105]),
                        yaxis=dict(autorange="reversed"),
                        height=380,
                        margin=dict(l=10, r=20, t=40, b=20),
                    )
                    st.plotly_chart(fig_rk, width="stretch")

                with ch2:
                    fig_sc = go.Figure(data=[go.Scatter(
                        x=df_m_res["Numero_Melton"],
                        y=df_m_res["D2D_Fractal"],
                        mode="markers+text" if len(df_m_res) <= 15 else "markers",
                        text=df_m_res["Unidad_Analisis"] if len(df_m_res) <= 15 else None,
                        textposition="top center",
                        hovertext=[
                            f"{r['Unidad_Analisis']}<br>I_TMF={r['Indice_Torrencialidad_ITMF']} ({r['Categoria_Torrencialidad']})<br>Ct={r['Coef_Torrencialidad_Ct']} | Melton={r['Numero_Melton']}<br>TWI={r['Area_Critica_Inundacion_TWI_pct']}% | SPI={r['Area_Critica_Torrencial_SPI_pct']}%"
                            for _, r in df_m_res.iterrows()
                        ],
                        marker=dict(
                            size=11,
                            color=df_m_res["Indice_Torrencialidad_ITMF"],
                            colorscale="YlOrRd",
                            cmin=0, cmax=100,
                            showscale=True,
                            colorbar=dict(title="I_TMF"),
                            line=dict(width=1, color="#0f172a"),
                        ),
                    )])
                    fig_sc.add_vline(x=0.30, line_dash="dash", line_color="#dc2626", annotation_text="Melton = 0.30 (Detritos)")
                    fig_sc.update_layout(
                        title="Plano Torrencialidad: Número de Melton (M) vs. Dimensión Fractal (D₂D)",
                        xaxis_title="Número de Melton (M)",
                        yaxis_title="Dimensión Fractal de Red (D₂D)",
                        height=380,
                        margin=dict(l=20, r=20, t=40, b=20),
                    )
                    st.plotly_chart(fig_sc, width="stretch")

                # Exportaciones de la Matriz Maestra
                ex1, ex2, ex3, ex4 = st.columns(4)
                ex1.download_button(
                    "📊 Excel Matriz Maestra (.xlsx)",
                    data=fhr.exportar_matriz_maestra_excel_bytes(df_m_res),
                    file_name="Matriz_Maestra_Fractal_Torrencialidad.xlsx",
                    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    type="primary",
                    key="fhr_dl_mm_xlsx",
                    width="stretch",
                )
                ex2.download_button(
                    "📄 CSV Matriz Maestra (.csv)",
                    data=df_m_res.to_csv(index=False).encode("utf-8"),
                    file_name="Matriz_Maestra_Fractal_Torrencialidad.csv",
                    mime="text/csv",
                    key="fhr_dl_mm_csv",
                    width="stretch",
                )
                if gdf_m_res is not None and not gdf_m_res.empty:
                    ex3.download_button(
                        "🌐 GeoJSON Temático (QGIS)",
                        data=gdf_m_res.to_json().encode("utf-8"),
                        file_name="Matriz_Maestra_Fractal_Torrencialidad.geojson",
                        mime="application/geo+json",
                        key="fhr_dl_mm_gj",
                        width="stretch",
                    )
                ex4.download_button(
                    "🖨️ Reporte Ejecutivo (HTML → PDF)",
                    data=fhr.construir_reporte_html_matriz_maestra(df_m_res).encode("utf-8"),
                    file_name="Reporte_Matriz_Maestra_Torrencialidad.html",
                    mime="text/html",
                    key="fhr_dl_mm_html",
                    width="stretch",
                )