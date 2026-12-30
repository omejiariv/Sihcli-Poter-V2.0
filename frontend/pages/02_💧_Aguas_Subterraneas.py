# pages/02_💧_Aguas_Subterraneas.py

import hashlib
import io
import os
import re
import tempfile
import unicodedata

import geopandas as gpd
import numpy as np
import pandas as pd
import streamlit as st
from sqlalchemy import text

# --- IMPORTACIÓN DE MÓDULOS (BLINDADA) ---
try:
    from modules import aguas_subterraneas_pro as subt_pro
    from modules import db_manager, hydrogeo_utils, selectors
    from modules.config import Config

    try:
        from modules import land_cover
    except (ImportError, KeyError):
        land_cover = None

    try:
        from modules import analysis
    except (ImportError, KeyError):
        analysis = None
except ImportError as e:
    st.error(f"Error importando módulos del sistema: {e}")
    st.stop()

st.set_page_config(page_title="Aguas Subterráneas", page_icon="💧", layout="wide")

# ==============================================================================
# 📂 NAVEGACIÓN Y CONEXIÓN ALEPH (SIN BLOQUEO DE MATRICES DEMOGRÁFICA/PECUARIA)
# ==============================================================================
selectors.renderizar_menu_navegacion("Aguas Subterráneas")

nivel_norm = str(st.session_state.get("aleph_escala", "")).upper().strip()
es_nacional = "NACION" in nivel_norm
es_departamento = "DEPARTAMENTO" in nivel_norm or "DEPARTAMENTAL" in nivel_norm
es_municipio = "MUNICIPAL" in nivel_norm or "MUNICIPIO" in nivel_norm
es_region = "REGION" in nivel_norm or "SUBREGION" in nivel_norm
es_car = "CAR" in nivel_norm or "AUTORIDAD" in nivel_norm
es_cuenca = "CUENCA" in nivel_norm or "NSS" in nivel_norm or "SZH" in nivel_norm

try:
    ids_estaciones, nombre_zona_raw, altitud_ref, _gdf_dummy, nivel_jerarquico_raw = selectors.render_selector_espacial()
except Exception as e:
    st.error(f"Error en selector espacial: {e}")
    st.stop()

engine = db_manager.get_engine()
nombre_zona = st.session_state.get("aleph_lugar", nombre_zona_raw)
nivel_jerarquico = st.session_state.get("aleph_escala", nivel_jerarquico_raw)

if not nombre_zona or str(nombre_zona).strip() in ("", "None"):
    st.info("👈 Selecciona un territorio en **El Aleph** (menú lateral) para iniciar el análisis hidrogeológico.")
    st.stop()

# ==============================================================================
# 🗺️ SINCRONIZACIÓN RÁPIDA DE POLÍGONO (ALEPH FAST LOADER + PARACAÍDAS)
# ==============================================================================
gdf_zona = st.session_state.get("aleph_poligono")
try:
    from modules.aleph_fast_loader import sincronizar_poligono_rapido_en_sesion as _sync_aleph_fast
    gdf_zona = _sync_aleph_fast(
        st.session_state,
        gdf_actual=gdf_zona,
        nombre_fallback=str(nombre_zona or ""),
        nivel_fallback=str(nivel_jerarquico or ""),
    )
except Exception:
    pass


def _norm_ascii(t):
    if not isinstance(t, str) or pd.isna(t):
        return ""
    return unicodedata.normalize("NFKD", t.lower().strip()).encode("ascii", "ignore").decode("utf-8")


@st.cache_data(ttl=86400, show_spinner=False)
def _cargar_tm_subt():
    import requests
    url_tm = "https://ldunpssoxvifemoyeuac.supabase.co/storage/v1/object/public/geojson/TerritorioMaestro.geojson"
    res = requests.get(url_tm, timeout=60, verify=False)
    return gpd.read_file(io.BytesIO(res.content)) if res.status_code == 200 else gpd.GeoDataFrame()


if gdf_zona is None or gdf_zona.empty:
    with st.spinner("🪂 Sincronizando polígono territorial desde la matriz maestra..."):
        try:
            ALIASES = {
                "el carmen de viboral": "EL CARMEN DE VIBORAL",
                "carmen de viboral": "EL CARMEN DE VIBORAL",
                "el penol": "PEÑOL", "penol": "PEÑOL",
                "el retiro": "RETIRO", "retiro": "RETIRO",
                "carolina del principe": "CAROLINA", "carolina": "CAROLINA",
                "santa fe de antioquia": "Santa Fe De Antioquia",
                "santafe de antioquia": "Santa Fe De Antioquia",
                "pueblo rico": "PUEBLORRICO", "pueblorrico": "PUEBLORRICO",
                "san jose de la montana": "SAN JOSE DE LA MONTAÑA",
                "san andres de cuerquia": "SAN ANDRES DE CUERQUIA",
                "san vicente": "SAN VICENTE FERRER", "san vicente ferrer": "SAN VICENTE FERRER",
                "ciudad bolivar": "CIUDAD BOLIVAR", "bolivar": "CIUDAD BOLIVAR",
            }
            lugar_crudo = str(nombre_zona).replace("CAR: ", "").strip()
            lugar_norm = _norm_ascii(lugar_crudo)
            lugar_exacto = ALIASES.get(lugar_norm, lugar_crudo)
            terr_norm = _norm_ascii(lugar_exacto)

            nivel_u = str(nivel_jerarquico).upper().strip()
            es_cuenca_l = "CUENCA" in nivel_u or "NSS" in nivel_u or "SZH" in nivel_u
            if es_cuenca_l:
                from modules.data_processor import load_and_process_all_data
                _, _, _, _, gdf_subc, _ = load_and_process_all_data()
                if gdf_subc is not None and not gdf_subc.empty:
                    m_cod = re.search(r"\((.*?)\)", str(nombre_zona))
                    cod_id = m_cod.group(1).strip() if m_cod else None
                    if cod_id:
                        for col in [c for c in gdf_subc.columns if c.lower() in ("nss1", "nss2", "nss3", "szh", "zh", "ah")]:
                            mk = gdf_subc[col].astype(str).str.strip() == cod_id
                            if mk.any():
                                geom_u = gdf_subc[mk].geometry.union_all() if hasattr(gdf_subc.geometry, "union_all") else gdf_subc[mk].unary_union
                                gdf_zona = gpd.GeoDataFrame(geometry=[geom_u], crs=gdf_subc.crs)
                                break
            else:
                gdf_tm = _cargar_tm_subt()
                if not gdf_tm.empty:
                    mask = pd.Series(False, index=gdf_tm.index)
                    if "DEPARTAMENT" in nivel_u or "NACION" in nivel_u or "antioquia" in terr_norm:
                        col_d = next((c for c in gdf_tm.columns if c.lower() in ("dpto_cnmbr", "departamento")), None)
                        if col_d:
                            mask = gdf_tm[col_d].astype(str).str.upper().str.strip() == "ANTIOQUIA"
                    elif "REGION" in nivel_u or "SUBREGION" in nivel_u:
                        if "subregion" in gdf_tm.columns:
                            mask = gdf_tm["subregion"].apply(_norm_ascii) == terr_norm
                    elif "CAR" in nivel_u or "AUTORIDAD" in nivel_u:
                        if "car" in gdf_tm.columns:
                            mask = gdf_tm["car"].apply(_norm_ascii).str.contains(terr_norm, na=False)
                    else:
                        col_m = "mpio_cnmbr" if "mpio_cnmbr" in gdf_tm.columns else "municipio"
                        if col_m in gdf_tm.columns:
                            mask = (gdf_tm[col_m].apply(_norm_ascii) == terr_norm) | (gdf_tm[col_m] == lugar_exacto)
                    if mask.any():
                        sub_g = gdf_tm[mask]
                        geom_u = sub_g.geometry.make_valid().union_all() if hasattr(sub_g.geometry, "union_all") else sub_g.geometry.make_valid().unary_union
                        gdf_zona = gpd.GeoDataFrame(geometry=[geom_u], crs=gdf_tm.crs)
        except Exception as exc_p:
            st.sidebar.warning(f"Sincronización alterna de polígono: {exc_p}")

if gdf_zona is None or gdf_zona.empty:
    st.warning("⚠️ No se encontró la geometría para este territorio. Selecciona otra unidad en El Aleph.")
    st.stop()

if gdf_zona.crs is None:
    gdf_zona = gdf_zona.set_crs(epsg=4326)
gdf_limite_original = gdf_zona.copy()

# ==============================================================================
# 🎛️ SIDEBAR: PARÁMETROS ECO-HIDROLÓGICOS Y FORZAMIENTO CLIMÁTICO
# ==============================================================================
st.sidebar.success(f"🔗 Conexión Aleph Activa: {nombre_zona}")
buffer_km = st.sidebar.slider(
    "🎯 Radio de Búsqueda Estaciones (km):",
    min_value=0.0, max_value=50.0, value=25.0, step=1.0,
    help="Expande el área de captura de estaciones pluviométricas sin alterar el área real de balance.",
)

gdf_busqueda = gdf_limite_original.copy()
if buffer_km > 0:
    gp_b = gdf_limite_original.to_crs(epsg=3116)
    gp_b["geometry"] = gp_b.geometry.buffer(buffer_km * 1000.0)
    gdf_busqueda = gp_b.to_crs(epsg=4326)

st.sidebar.header("🎛️ Parámetros del Acuífero")
URL_RASTER_SUPABASE = "https://ldunpssoxvifemoyeuac.supabase.co/storage/v1/object/public/rasters/Cob2026_Actualizada.tif"
modo_params = st.sidebar.radio("Fuente de Coberturas:", ["Automático (Satélite)", "Manual (Simulación)"], index=0, horizontal=True)

pct_bosque, pct_agricola, pct_pecuario, pct_agua, pct_urbano = 40.0, 20.0, 30.0, 5.0, 5.0
ruta_temporal = None


@st.cache_data(ttl=86400, show_spinner=False)
def _asegurar_raster_coberturas(url_tif: str) -> str:
    import requests
    ruta = os.path.join(tempfile.gettempdir(), "Cob2026_Actualizada_cache.tif")
    if os.path.exists(ruta) and os.path.getsize(ruta) > 1000:
        return ruta
    resp = requests.get(url_tif, stream=True, verify=False, timeout=120)
    if resp.status_code == 200:
        with open(ruta, "wb") as fp:
            for chunk in resp.iter_content(chunk_size=65536):
                fp.write(chunk)
        return ruta
    return ""


@st.cache_data(ttl=3600, show_spinner=False)
def _stats_cobertura_cached(zona_key: str, _gdf_obj, ruta_tif: str):
    if not land_cover or not ruta_tif or not os.path.exists(ruta_tif):
        return None
    raw = land_cover.calcular_estadisticas_zona(_gdf_obj, ruta_tif)
    return land_cover.agrupar_coberturas_turc(raw) if raw else None


if modo_params == "Automático (Satélite)" and land_cover:
    try:
        ruta_temporal = _asegurar_raster_coberturas(URL_RASTER_SUPABASE)
        b_key = tuple(round(float(x), 4) for x in gdf_limite_original.to_crs(epsg=4326).total_bounds)
        res_cob = _stats_cobertura_cached(f"{nombre_zona}|{b_key}", gdf_limite_original, ruta_temporal)
        if res_cob:
            pct_bosque, pct_agricola, pct_pecuario, pct_agua, pct_urbano = res_cob
            st.sidebar.caption(f"🛰️ **Coberturas 2026:** Bosque {pct_bosque:.0f}% · Agro {pct_agricola + pct_pecuario:.0f}% · Urbano {pct_urbano:.0f}%")
        else:
            st.sidebar.warning("Sin cobertura satelital en esta zona; usando valores base.")
    except Exception as exc_c:
        st.sidebar.warning(f"Coberturas satelitales no disponibles: {exc_c}")
else:
    pct_bosque = st.sidebar.number_input("% Bosque", 0, 100, 40)
    pct_agricola = st.sidebar.number_input("% Agrícola", 0, 100, 20)
    pct_pecuario = st.sidebar.number_input("% Pecuario", 0, 100, 30)
    pct_agua = st.sidebar.number_input("% Agua/Humedal", 0, 100, 5)
    pct_urbano = max(0, 100 - (pct_bosque + pct_agricola + pct_pecuario + pct_agua))

tipo_suelo = st.sidebar.select_slider(
    "🌱 Textura Suelo (Infiltración):",
    options=["Arcilloso (Baja)", "Franco-Arcilloso", "Franco (Media)", "Franco-Arenoso", "Arenoso (Alta)"],
    value="Franco (Media)",
)
factor_suelo = {"Arcilloso (Baja)": 0.6, "Franco-Arcilloso": 0.8, "Franco (Media)": 1.0, "Franco-Arenoso": 1.2, "Arenoso (Alta)": 1.35}[tipo_suelo]

tipo_geo = st.sidebar.select_slider(
    "🪨 Permeabilidad Acuífero (Kg):",
    options=["Muy Baja (Granitos)", "Baja", "Media (Sedimentarias)", "Alta", "Muy Alta (Aluvial/Kárstico)"],
    value="Media (Sedimentarias)",
)
kg_factor = {"Muy Baja (Granitos)": 0.3, "Baja": 0.5, "Media (Sedimentarias)": 0.7, "Alta": 0.85, "Muy Alta (Aluvial/Kárstico)": 0.95}[tipo_geo]

kc_ponderado = ((pct_bosque * 1.0) + (pct_agricola * 0.85) + (pct_pecuario * 0.80) + (pct_agua * 1.05) + (pct_urbano * 0.40)) / 100.0
ki_cobertura = ((pct_bosque * 0.50) + (pct_agricola * 0.30) + (pct_pecuario * 0.30) + (pct_agua * 0.90) + (pct_urbano * 0.05)) / 100.0
ki_final = max(0.01, min(0.95, ki_cobertura * factor_suelo))

c_s1, c_s2 = st.sidebar.columns(2)
c_s1.metric("Infiltración Ki", f"{ki_final * 100:.0f}%")
c_s2.metric("Recarga Kg", f"{kg_factor * 100:.0f}%")

meses_futuros = st.sidebar.slider("Horizonte Pronóstico (meses)", 12, 60, 24)
ruido = st.sidebar.slider("Factor Incertidumbre", 0.0, 1.0, 0.1)

escenario_subt = st.sidebar.selectbox(
    "🌍 Forzamiento Climático del Acuífero:",
    [
        "📡 Sincronizado con el Aleph (NOAA CPC)",
        "🟢 Línea Base Histórica (Sin Anomalía)",
        "🔴 El Niño Severo (-35% Lluvia | +1.5°C)",
        "🟠 El Niño Moderado (-20% Lluvia | +0.8°C)",
        "🔵 La Niña (+25% Lluvia | -0.5°C)",
        "🟡 CMIP6 SSP2-4.5 2050 (-5% Lluvia | +1.5°C)",
        "🔥 CMIP6 SSP5-8.5 2050 (-15% Lluvia | +2.8°C)",
    ],
    index=0,
)

# ==============================================================================
# ⚡ CONSULTAS SQL & PROPHET CACHEADAS (RESPUESTA INSTANTÁNEA AL CAMBIAR DE VISTA)
# ==============================================================================
@st.cache_data(ttl=1200, show_spinner=False)
def _cargar_estaciones_y_lluvia_cached(ids_tuple, bbox_tuple):
    if ids_tuple:
        ids_fmt = ",".join(f"'{x}'" for x in ids_tuple)
        q_est = text(f"SELECT id_estacion, nombre, latitud, longitud, altitud, municipio FROM estaciones WHERE id_estacion IN ({ids_fmt})")
        with engine.connect() as conn:
            df_pts = pd.read_sql(q_est, conn)
    else:
        x1, y1, x2, y2 = bbox_tuple
        q_geo = text("SELECT id_estacion, nombre, latitud, longitud, altitud, municipio FROM estaciones WHERE longitud BETWEEN :x1 AND :x2 AND latitud BETWEEN :y1 AND :y2")
        with engine.connect() as conn:
            df_pts = pd.read_sql(q_geo, conn, params={"x1": x1, "x2": x2, "y1": y1, "y2": y2})

    if df_pts.empty:
        return df_pts, pd.DataFrame()

    ids_ok = df_pts["id_estacion"].astype(str).tolist()
    ids_fmt = ",".join(f"'{x}'" for x in ids_ok)
    q_rain = text(f"SELECT id_estacion, fecha, valor FROM precipitacion WHERE id_estacion IN ({ids_fmt}) ORDER BY fecha ASC")
    with engine.connect() as conn:
        df_r = pd.read_sql(q_rain, conn)
    return df_pts, df_r


@st.cache_data(ttl=1200, show_spinner=False)
def _ejecutar_prophet_cached(ids_hash: str, _df_raw: pd.DataFrame, meses_f: int, alt_c: float, ki_f: float, ruido_f: float, kg_f: float, kc_f: float):
    if _df_raw is None or _df_raw.empty:
        return pd.DataFrame()
    d = _df_raw.copy()
    d["id_estacion"] = d["id_estacion"].astype(str)
    d["fecha"] = pd.to_datetime(d["fecha"])
    return hydrogeo_utils.ejecutar_pronostico_prophet(d, meses_f, alt_c, ki_f, ruido_f, kg=kg_f, kc=kc_f)


@st.cache_data(ttl=900, show_spinner=False)
def _cargar_matriz_hidrologica_sql():
    try:
        with engine.connect() as conn:
            return pd.read_sql(text("SELECT * FROM matriz_hidrologica_maestra"), conn)
    except Exception:
        return pd.DataFrame()


@st.cache_data(show_spinner=False, ttl=1200)
def cargar_concesiones_subterraneas_unificadas(_rev=3):
    import requests
    frames = []
    try:
        q_sub = text('SELECT autoridad, expediente, estado, es_vigente, usuario, municipio, fuente, uso_principal, q_lps, q_consuntivo_lps, lon, lat, "Territorio", lote_sync FROM public.vw_sihcli_rurh_concesiones WHERE LOWER(COALESCE(tipo_recurso, \'\')) LIKE \'%subterr%\'')
        with engine.connect() as conn:
            df_s = pd.read_sql(q_sub, conn)
        if not df_s.empty:
            df_s["lon"] = pd.to_numeric(df_s["lon"], errors="coerce")
            df_s["lat"] = pd.to_numeric(df_s["lat"], errors="coerce")
            df_s = df_s.dropna(subset=["lon", "lat"])
            df_s["Caudal_Lps"] = pd.to_numeric(df_s["q_consuntivo_lps"], errors="coerce").fillna(pd.to_numeric(df_s["q_lps"], errors="coerce").fillna(0.0))
            df_s["Autoridad"] = df_s["autoridad"].fillna("CORANTIOQUIA").astype(str).str.upper()
            df_s["Municipio"] = df_s["municipio"].fillna("No Registrado").astype(str)
            df_s["Uso_Agua"] = df_s["uso_principal"].fillna("No especificado").astype(str)
            df_s["Fuente"] = df_s["fuente"].fillna("Acuífero / Pozo").astype(str)
            df_s["Expediente"] = df_s["expediente"].fillna("").astype(str)
            df_s["Estado"] = df_s["estado"].fillna("Vigente").astype(str)
            df_s["Es_Vigente"] = df_s["es_vigente"].fillna(True).astype(bool) & (~df_s["Estado"].str.lower().str.contains("archiv|vencid|inactiv|abandon|sellad", na=False))
            df_s["Usuario"] = df_s["usuario"].fillna("Titular RURH").astype(str)
            df_s["Origen"] = "RURH Maestro SQL (" + df_s["lote_sync"].fillna("SIRH/CAR").astype(str) + ")"
            frames.append(gpd.GeoDataFrame(df_s[["Autoridad", "Expediente", "Estado", "Es_Vigente", "Usuario", "Municipio", "Fuente", "Uso_Agua", "Caudal_Lps", "Territorio", "Origen", "lon", "lat"]], geometry=gpd.points_from_xy(df_s["lon"], df_s["lat"]), crs="EPSG:4326"))
    except Exception:
        pass
    try:
        r = requests.get("https://ldunpssoxvifemoyeuac.supabase.co/storage/v1/object/public/sihcli_maestros/Metabolismo_Hidrico_Antioquia_Maestro.geojson", timeout=30)
        if r.status_code == 200:
            gm = gpd.read_file(io.BytesIO(r.content))
            if not gm.empty and "Tipo_Fuente" in gm.columns:
                gh = gm[gm["Tipo_Fuente"].astype(str).apply(_norm_ascii).str.contains("subterr", na=False)].copy()
                if not gh.empty:
                    gh = gh.set_crs(epsg=4326) if gh.crs is None else gh.to_crs(epsg=4326)
                    gh["lon"] = gh.geometry.centroid.x
                    gh["lat"] = gh.geometry.centroid.y
                    gh = gh[gh["lon"].between(-77.5, -73.5) & gh["lat"].between(5.0, 9.2)].copy()
                    gh["Autoridad"] = gh.get("Autoridad", "CAR").fillna("CAR").astype(str).str.upper()
                    col_ex = next((c for c in gh.columns if "exped" in c.lower()), None)
                    gh["Expediente"] = gh[col_ex].fillna("").astype(str) if col_ex else ""
                    if frames:
                        exps_sql = set(frames[0]["Expediente"].str.upper().str.strip()) - {""}
                        gh = gh[~gh["Expediente"].str.upper().str.strip().isin(exps_sql)]
                        auts_sql = set(frames[0]["Autoridad"].str.upper().str.strip().unique())
                        gh = gh[~gh["Autoridad"].str.upper().str.strip().isin(auts_sql)]
                    gh["Caudal_Lps"] = pd.to_numeric(gh.get("Caudal_Lps", 0.0), errors="coerce").fillna(0.0)
                    gh["Municipio"] = gh.get("Municipio", "No Registrado").fillna("No Registrado").astype(str)
                    gh["Uso_Agua"] = gh.get("Uso_Agua", gh.get("Uso", "No especificado")).fillna("No especificado").astype(str)
                    gh["Fuente"] = gh.get("Fuente", "Acuífero / Pozo").fillna("Acuífero / Pozo").astype(str)
                    gh["Estado"] = gh.get("Estado", "Activo").fillna("Activo").astype(str)
                    gh["Es_Vigente"] = ~gh["Estado"].str.lower().str.contains("archiv|vencid", na=False)
                    gh["Usuario"] = gh.get("Usuario", "Titular Histórico").fillna("Titular Histórico").astype(str)
                    gh["Territorio"] = ""
                    gh["Origen"] = "Complemento Subterráneo CAR"
                    frames.append(gh[["Autoridad", "Expediente", "Estado", "Es_Vigente", "Usuario", "Municipio", "Fuente", "Uso_Agua", "Caudal_Lps", "Territorio", "Origen", "lon", "lat", "geometry"]])
    except Exception:
        pass
    if not frames:
        return gpd.GeoDataFrame(crs="EPSG:4326")
    gall = gpd.GeoDataFrame(pd.concat(frames, ignore_index=True), geometry="geometry", crs="EPSG:4326")
    gall["municipio_norm"] = gall["Municipio"].apply(_norm_ascii)
    return gall


def filtrar_concesiones_subt_zona(gall, glim, zona_txt, nivel_txt):
    if gall is None or gall.empty:
        return gpd.GeoDataFrame(crs="EPSG:4326")
    niv_u = str(nivel_txt or "").upper()
    z_norm = _norm_ascii(str(zona_txt).replace("CAR:", "").split(" - (")[0])
    if "DEPARTAMENT" in niv_u or "NACION" in niv_u or z_norm == "antioquia":
        return gall.copy()
    if "CAR" in niv_u or "AUTORIDAD" in niv_u:
        m = gall["Autoridad"].astype(str).apply(_norm_ascii).str.contains(z_norm, na=False)
        if m.any():
            return gall[m].copy()
    if glim is not None and not glim.empty:
        try:
            gp = (glim.set_crs(epsg=4326) if glim.crs is None else glim.to_crs(epsg=4326)).copy()
            gp["geometry"] = gp.geometry.make_valid().buffer(0)
            sub = gpd.sjoin(gall, gp[["geometry"]], how="inner", predicate="intersects")
            sub = sub[~sub.index.duplicated(keep="first")].drop(columns=["index_right"], errors="ignore")
            if not sub.empty:
                return sub
        except Exception:
            pass
    if "MUNICIP" in niv_u:
        m = gall["municipio_norm"] == z_norm
        if m.any():
            return gall[m].copy()
    return gpd.GeoDataFrame(columns=gall.columns, geometry="geometry", crs="EPSG:4326")


# --- EJECUCIÓN DEL BALANCE HIDROGEOLÓGICO PRINCIPAL ---
g_b4326 = gdf_busqueda.to_crs(epsg=4326)
minx, miny, maxx, maxy = [float(x) for x in g_b4326.total_bounds]
bbox_q = (round(minx - 0.05, 4), round(miny - 0.05, 4), round(maxx + 0.05, 4), round(maxy + 0.05, 4))
ids_tup = tuple(sorted(str(x) for x in (ids_estaciones or [])))

with st.spinner("💧 Cargando balance hidrogeológico y red subterránea..."):
    df_puntos, df_raw = _cargar_estaciones_y_lluvia_cached(ids_tup, bbox_q)

if df_puntos.empty:
    st.warning("❌ No se encontraron estaciones de precipitación en esta zona. Aumenta el *Radio de Búsqueda* en la barra lateral.")
    st.stop()

alt_calc = float(altitud_ref) if altitud_ref else float(df_puntos["altitud"].mean() or 1500.0)
ids_h = hashlib.md5(f"{nombre_zona}|{len(df_raw)}|{ids_tup[:20]}".encode("utf-8")).hexdigest()[:12]
df_res = _ejecutar_prophet_cached(ids_h, df_raw, int(meses_futuros), round(alt_calc, 1), round(ki_final, 3), round(ruido, 2), round(kg_factor, 3), round(kc_ponderado, 3))

# Área estricta territorial
area_km2 = float(gdf_limite_original.to_crs(epsg=3116).area.sum()) / 1e6

# Sincronización con Matriz Hidrológica Maestra (1:1 con Clima e Hidrología)
lluvia_aleph = etr_aleph = esc_aleph = inf_aleph = rec_aleph = 0.0
q_med_aleph = q_min_aleph = q_eco_aleph = 0.0
fuente_balance = "Serie Estaciones + Turc Modificado"

try:
    df_hm = st.session_state.get("df_matriz_hidrologica")
    if df_hm is None or df_hm.empty:
        df_hm = _cargar_matriz_hidrologica_sql()
        st.session_state["df_matriz_hidrologica"] = df_hm
    if not df_hm.empty:
        _cl = lambda txt: re.sub(r"[^A-Z0-9]", "", unicodedata.normalize("NFKD", str(txt)).encode("ascii", "ignore").decode("utf-8").upper())
        m_cod = re.search(r"\(([\d\-]+)\)\s*$", str(nombre_zona).strip())
        cod_c = m_cod.group(1).strip() if m_cod else ""
        nom_s = re.split(r"\s*-\s*\([\d\-]+\)", str(nombre_zona))[0].replace("- NSS -", "").replace("- NSS", "")
        nom_l = _cl(nom_s)
        col_th = next((c for c in df_hm.columns if c.lower() in ("territorio", "nombre", "unidad", "municipio", "cuenca")), None)
        col_kh = next((c for c in df_hm.columns if "llave" in c.lower()), None)
        mh = pd.DataFrame()
        if cod_c and col_th:
            mh = df_hm[df_hm[col_th].astype(str).str.contains(rf"\({re.escape(cod_c)}\)", case=False, na=False, regex=True)]
        if mh.empty and col_th and nom_l:
            ser = df_hm[col_th].astype(str).apply(lambda x: _cl(re.split(r"\s*-\s*\([\d\-]+\)", str(x))[0].replace("- NSS -", "").replace("- NSS", "")))
            cand = df_hm[ser == nom_l]
            col_jh = next((c for c in cand.columns if c.lower() in ("jerarquia", "nivel")), None)
            if not cand.empty and col_jh and len(cand) > 1:
                pat_j = "MUNICIP" if es_municipio else ("DEPARTAMENT" if es_departamento else ("REGION|SUBREG" if es_region else ("CAR|AUTORIDAD" if es_car else "")))
                if pat_j:
                    sub_c = cand[cand[col_jh].astype(str).str.upper().str.contains(pat_j, na=False)]
                    if not sub_c.empty:
                        cand = sub_c
            mh = cand
        if mh.empty and col_kh and nom_l:
            mh = df_hm[df_hm[col_kh].astype(str).apply(_cl).str.contains(nom_l, na=False)]
        if not mh.empty:
            rh = mh.iloc[0]
            lluvia_aleph = float(rh.get("Lluvia_mm", rh.get("Precipitacion_mm", rh.get("precipitacion_mm", rh.get("ppt_mm", 0.0)))) or 0.0)
            etr_aleph = float(rh.get("ETR_mm", rh.get("etr_mm", 0.0)) or 0.0)
            esc_aleph = float(rh.get("Escorrentia_mm", rh.get("escorrentia_mm", 0.0)) or 0.0)
            inf_aleph = float(rh.get("Infiltracion_mm", rh.get("infiltracion_mm", 0.0)) or 0.0)
            rec_aleph = float(rh.get("Recarga_mm", rh.get("recarga_mm", rh.get("recarga_real_mm", 0.0))) or 0.0)
            q_med_aleph = float(rh.get("Caudal_Medio_m3s", rh.get("Q_Medio_m3s", rh.get("caudal_medio_m3s", rh.get("q_medio_m3s", rh.get("Caudal_Medio", 0.0))))) or 0.0)
            q_min_aleph = float(rh.get("Caudal_Min_m3s", rh.get("Q_Min_m3s", rh.get("caudal_min_m3s", rh.get("q_min_m3s", rh.get("Caudal_Minimo", 0.0))))) or 0.0)
            q_eco_aleph = float(rh.get("Caudal_Eco_m3s", rh.get("Q_Eco_m3s", rh.get("caudal_eco_m3s", rh.get("q_eco_m3s", 0.0)))) or 0.0)
            if lluvia_aleph > 0:
                fuente_balance = "Gemelo Digital (Matriz Hidrológica Maestra)"
except Exception:
    pass

if lluvia_aleph <= 0:
    lluvia_aleph = float(st.session_state.get("aleph_ppt_anual", 0.0) or 0.0)
    etr_aleph = float(st.session_state.get("aleph_etr_anual", 0.0) or 0.0)
    esc_aleph = float(st.session_state.get("aleph_esc_anual", 0.0) or 0.0)
    inf_aleph = float(st.session_state.get("aleph_inf_anual", 0.0) or 0.0)
    rec_aleph = float(st.session_state.get("aleph_recarga_mm", 0.0) or 0.0)
    q_med_aleph = float(st.session_state.get("aleph_q_rio_m3s", 0.0) or 0.0)
    q_min_aleph = float(st.session_state.get("aleph_q_min_m3s", 0.0) or 0.0)
    q_eco_aleph = float(st.session_state.get("aleph_q_eco_m3s", 0.0) or 0.0)
    if lluvia_aleph > 0:
        fuente_balance = "Gemelo Digital (Simulación en Vivo Pág 01)"

# Escenario climático
delta_ppt_sim = float(st.session_state.get("sim_delta_ppt", 0.0))
delta_temp_sim = float(st.session_state.get("sim_delta_temp", 0.0))
enso_estado = str(st.session_state.get("enso_fase", "Neutro ⚖️"))

if "Línea Base" in escenario_subt:
    delta_ppt_sim, delta_temp_sim, factor_lluvia = 0.0, 0.0, 1.0
elif "Niño Severo" in escenario_subt:
    delta_ppt_sim, delta_temp_sim, factor_lluvia = -35.0, 1.5, 0.65
elif "Niño Moderado" in escenario_subt:
    delta_ppt_sim, delta_temp_sim, factor_lluvia = -20.0, 0.8, 0.80
elif "La Niña" in escenario_subt:
    delta_ppt_sim, delta_temp_sim, factor_lluvia = 25.0, -0.5, 1.25
elif "SSP2-4.5" in escenario_subt:
    delta_ppt_sim, delta_temp_sim, factor_lluvia = -5.0, 1.5, 0.95
elif "SSP5-8.5" in escenario_subt:
    delta_ppt_sim, delta_temp_sim, factor_lluvia = -15.0, 2.8, 0.85
else:
    factor_lluvia = 1.0 + (delta_ppt_sim / 100.0)
    if "Niño" in enso_estado:
        factor_lluvia *= 0.70
    elif "Niña" in enso_estado:
        factor_lluvia *= 1.20

df_hist_all = df_res[df_res["tipo"] == "Histórico"] if (df_res is not None and not df_res.empty) else pd.DataFrame()
if lluvia_aleph > 0:
    p_med = lluvia_aleph * factor_lluvia
    etr_med = etr_aleph * (1.0 + delta_temp_sim * 0.03)
    rec_med = rec_aleph * factor_lluvia if rec_aleph > 0 else max(0.0, (p_med - etr_med) * (ki_final * kg_factor))
    inf_med = inf_aleph * factor_lluvia if inf_aleph > 0 else max(0.0, (p_med - etr_med) * ki_final)
    esc_med = esc_aleph * factor_lluvia if esc_aleph > 0 else max(0.0, (p_med - etr_med) - rec_med)
elif not df_hist_all.empty:
    p_med = float(df_hist_all["p_final"].mean() * 12.0) * factor_lluvia
    etr_med = float(df_hist_all["etr_mm"].mean() * 12.0) * (1.0 + delta_temp_sim * 0.03)
    rec_med = max(0.0, (p_med - etr_med) * (ki_final * kg_factor))
    inf_med = max(0.0, (p_med - etr_med) * ki_final)
    esc_med = max(0.0, (p_med - etr_med) - rec_med)
else:
    p_med = etr_med = rec_med = inf_med = esc_med = 0.0

segundos_anio = 31536000.0
vol_recarga_m3 = rec_med * area_km2 * 1000.0
q_base_m3s = vol_recarga_m3 / segundos_anio
q_base_lps = q_base_m3s * 1000.0
q_fisico_m3s = ((esc_med + rec_med) * area_km2 * 1000.0) / segundos_anio
q_medio_m3s = (q_med_aleph * factor_lluvia) if (q_med_aleph > 0 and (q_med_aleph * factor_lluvia) >= q_base_m3s) else q_fisico_m3s

if q_min_aleph > 0:
    q_min_50a = q_min_aleph * factor_lluvia
    q_eco = (q_eco_aleph * factor_lluvia) if q_eco_aleph > 0 else (q_medio_m3s * 0.25)
elif analysis and not df_hist_all.empty:
    try:
        serie_p = df_hist_all.set_index("fecha")["p_final"] * factor_lluvia
        c_dir = (esc_med - rec_med) / p_med if p_med > 0 else 0.3
        stats = analysis.calculate_hydrological_statistics(serie_p, runoff_coeff=c_dir, area_km2=area_km2, q_base_m3s=q_base_m3s)
        q_min_50a = float(stats.get("Q_Min_50a", q_base_m3s))
        q_eco = float(stats.get("Q_Ecologico_Q95", q_medio_m3s * 0.25))
    except Exception:
        q_min_50a, q_eco = q_base_m3s, q_medio_m3s * 0.25
else:
    q_min_50a, q_eco = q_base_m3s, q_medio_m3s * 0.25

# Sincronización global con otras páginas (antibucles)
st.session_state["recarga_total_m3"] = float(vol_recarga_m3)
rec_round = round(float(rec_med), 2)
if st.session_state.get("aleph_recarga_mm") != rec_round:
    st.session_state["aleph_recarga_mm"] = rec_round

# Balance puntual por estación (para mapas y descargas)
df_mapa_stats = df_puntos.copy()
if not df_raw.empty:
    grp = df_raw.groupby("id_estacion")["valor"].agg(["mean", "std"]).reset_index()
    grp.columns = ["id_estacion", "p_media_mes", "std_lluvia"]
    grp["p_media"] = grp["p_media_mes"] * 12.0
    df_mapa_stats["id_estacion"] = df_mapa_stats["id_estacion"].astype(str)
    grp["id_estacion"] = grp["id_estacion"].astype(str)
    df_mapa_stats = pd.merge(df_mapa_stats, grp, on="id_estacion", how="left")
    df_mapa_stats["temp"] = 28.0 - (0.006 * pd.to_numeric(df_mapa_stats["altitud"], errors="coerce").fillna(alt_calc))
    df_mapa_stats["L_turc"] = 300.0 + 25.0 * df_mapa_stats["temp"] + 0.05 * (df_mapa_stats["temp"] ** 3)
    df_mapa_stats["etr_media"] = np.where(
        df_mapa_stats["p_media"].notna() & (df_mapa_stats["L_turc"] > 0),
        df_mapa_stats["p_media"] / np.sqrt(0.9 + (df_mapa_stats["p_media"] / df_mapa_stats["L_turc"]) ** 2),
        0.0,
    )
    df_mapa_stats["recarga_calc"] = np.maximum(0.0, (df_mapa_stats["p_media"] - df_mapa_stats["etr_media"]) * (ki_final * kg_factor))
    df_mapa_stats["escorrentia_media"] = np.maximum(0.0, df_mapa_stats["p_media"] - df_mapa_stats["etr_media"] - df_mapa_stats["recarga_calc"])

# Concesiones subterráneas (1 sola vez, filtradas al límite exacto)
gdf_subt_global = cargar_concesiones_subterraneas_unificadas()
gdf_subt_locales = filtrar_concesiones_subt_zona(gdf_subt_global, gdf_limite_original, nombre_zona, nivel_jerarquico)
gdf_vig_kpi = gdf_subt_locales[gdf_subt_locales["Es_Vigente"] == True] if (not gdf_subt_locales.empty and "Es_Vigente" in gdf_subt_locales.columns) else gdf_subt_locales
n_pozos_vig = int(len(gdf_vig_kpi))
q_dem_vig_lps = float(gdf_vig_kpi["Caudal_Lps"].sum()) if (n_pozos_vig > 0 and "Caudal_Lps" in gdf_vig_kpi.columns) else 0.0

bal_resumen = {
    "territorio": nombre_zona,
    "nivel": nivel_jerarquico,
    "area_km2": round(area_km2, 2),
    "p_med": round(p_med, 1),
    "etr_med": round(etr_med, 1),
    "inf_med": round(inf_med, 1),
    "rec_med": round(rec_med, 1),
    "esc_med": round(esc_med, 1),
    "q_medio_m3s": round(q_medio_m3s, 3),
    "q_min_50a": round(q_min_50a, 3),
    "q_eco": round(q_eco, 3),
    "q_base_lps": round(q_base_lps, 2),
    "vol_recarga_m3": round(vol_recarga_m3, 1),
    "n_estaciones": int(len(df_puntos)),
    "factor_lluvia": factor_lluvia,
    "delta_temp_sim": delta_temp_sim,
    "fuente_balance": fuente_balance,
}

# ==============================================================================
# 🏆 HERO EJECUTIVO + CINTA KPI + NAVEGACIÓN PEREZOSA POR PÍLDORAS
# ==============================================================================
subt_pro.render_hero_y_kpis_subterraneas(
    nombre_zona=nombre_zona,
    nivel_jerarquico=nivel_jerarquico,
    bal=bal_resumen,
    escenario_subt=escenario_subt,
    n_pozos_vig=n_pozos_vig,
    q_dem_vig_lps=q_dem_vig_lps,
)

VISTAS_SUBT = [
    "📈 Balance & Pronóstico",
    "🗺️ Contexto Hidrogeológico",
    "💧 Mapa de Recarga",
    "⚖️ Gobernanza (IPA)",
    "📘 Metodología",
    "📥 Descargas",
]
vista_activa = st.radio(
    "Navegación Aguas Subterráneas",
    options=VISTAS_SUBT,
    horizontal=True,
    label_visibility="collapsed",
    key="subt_nav_pill_v1",
)

if vista_activa == "📈 Balance & Pronóstico":
    subt_pro.render_vista_balance_pronostico(nombre_zona, df_res, bal_resumen)
elif vista_activa == "🗺️ Contexto Hidrogeológico":
    subt_pro.render_vista_mapa_contexto(
        nombre_zona=nombre_zona,
        gdf_limite=gdf_limite_original,
        df_mapa_stats=df_mapa_stats,
        gdf_subt_locales=gdf_subt_locales,
        engine=engine,
        hydrogeo_utils_mod=hydrogeo_utils,
        land_cover_mod=land_cover,
        ruta_cob_tif=ruta_temporal,
    )
elif vista_activa == "💧 Mapa de Recarga":
    subt_pro.render_vista_mapa_recarga(
        nombre_zona=nombre_zona,
        gdf_limite=gdf_limite_original,
        df_mapa_stats=df_mapa_stats,
        gdf_subt_locales=gdf_subt_locales,
    )
elif vista_activa == "⚖️ Gobernanza (IPA)":
    subt_pro.render_vista_gobernanza(
        nombre_zona=nombre_zona,
        gdf_subt_global=gdf_subt_global,
        gdf_subt_locales=gdf_subt_locales,
        bal=bal_resumen,
    )
elif vista_activa == "📘 Metodología":
    subt_pro.render_vista_metodologia()
elif vista_activa == "📥 Descargas":
    subt_pro.render_vista_descargas(
        nombre_zona=nombre_zona,
        nivel_jerarquico=nivel_jerarquico,
        escenario_subt=escenario_subt,
        bal=bal_resumen,
        df_res=df_res,
        df_mapa_stats=df_mapa_stats,
        gdf_subt_locales=gdf_subt_locales,
    )
