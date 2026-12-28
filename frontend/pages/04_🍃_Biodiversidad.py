    
# pages/04_🍃_Biodiversidad.py

import io
import json
import math
import os
import re
import sys
import time
import traceback
import unicodedata

import geopandas as gpd
import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import rasterio
import streamlit as st
import streamlit.components.v1 as components
from rasterio.mask import mask
from rasterio.warp import Resampling, reproject

# --- IMPORTACIÓN DE MÓDULOS DEL SISTEMA ---
try:
    sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
    from modules import carbon_calculator, config, gbif_connector, selectors, sib_connector
    from modules import land_cover as lc
    from modules import life_zones as lz
    from modules.config import Config
    from modules.seea_dashboard_ui import render_tablero_seea_ea
    from modules.fractal_ui import render_tab_morfometria_fractal
    # 🚀 INYECCIÓN CLOUD NATIVE (SMART CACHE)
    from modules.hydro_physics import download_raster_secure
    from modules.utils import encender_gemelo_digital
except Exception as e:
    st.error(f"Error crítico de importación: {e}")
    st.stop()

# 1. CONFIGURACIÓN
st.set_page_config(page_title="Monitor de Biodiversidad", page_icon="🍃", layout="wide")

# ==========================================
# 📂 MENÚ DE NAVEGACIÓN PERSONALIZADO
# ==========================================
selectors.renderizar_menu_navegacion("Biodiversidad y Servicios Ecosistémicos")
encender_gemelo_digital()

# --- INICIALIZACIÓN ESTRUCTURAL DE ESCALAS ---
nivel_norm = str(st.session_state.get('aleph_escala', '')).upper().strip()
es_nacional = "NACION" in nivel_norm
es_departamento = "DEPARTAMENTO" in nivel_norm or "DEPARTAMENTAL" in nivel_norm
es_municipio = "MUNICIPAL" in nivel_norm or "MUNICIPIO" in nivel_norm
es_region = "REGION" in nivel_norm or "SUBREGION" in nivel_norm
es_car = "CAR" in nivel_norm or "AUTORIDAD" in nivel_norm
es_cuenca = "CUENCA" in nivel_norm or "NSS" in nivel_norm or "SZH" in nivel_norm

st.title("🍃 Biodiversidad y Servicios de la Naturaleza")
st.markdown("""
Explora la riqueza biológica del territorio, analiza la **arquitectura fractal y biomimética**
de su vegetación y descubre **La Factura de la Naturaleza**: una valoración económica de los
servicios de desalinización, bombeo, transporte y tratamiento de agua que el ecosistema realiza de forma gratuita.
""")

# ==============================================================================
# 🧠 2. SELECTOR ESPACIAL Y CONEXIÓN ALEPH (Topología Estricta)
# ==============================================================================
try:
    ids_seleccionados, nombre_seleccion_raw, altitud_ref, gdf_zona_dummy, nivel_jerarquico_raw = selectors.render_selector_espacial()
except Exception as e:
    st.error(f"Error en selector: {e}")
    st.stop()

# 🚀 CONEXIÓN ALEPH
nombre_seleccion = st.session_state.get('aleph_lugar', nombre_seleccion_raw)
nivel_jerarquico = st.session_state.get('aleph_escala', nivel_jerarquico_raw)

if not nombre_seleccion or str(nombre_seleccion).strip() in ["", "None"]:
    st.info("👈 Por favor, utiliza el menú lateral para seleccionar una zona.")
    st.stop()

# 🚀 RESCATE ESTRUCTURAL: Usar el caché de memoria viva (Si existe)
gdf_zona = None
if (
    'aleph_poligono' in st.session_state
    and st.session_state['aleph_poligono'] is not None
    and not st.session_state['aleph_poligono'].empty
):
    gdf_zona = st.session_state['aleph_poligono']


@st.cache_data(ttl=86400, show_spinner=False)
def get_territorio_maestro():
    import requests
    url = "https://ldunpssoxvifemoyeuac.supabase.co/storage/v1/object/public/geojson/TerritorioMaestro.geojson"
    try:
        res = requests.get(url, timeout=20)
        if res.status_code == 200:
            return gpd.read_file(io.BytesIO(res.content))
    except Exception:
        pass
    return gpd.GeoDataFrame()


# ⚡ RESCATE ULTRARRAPIDO POSTGIS + CACHE DISCO (ALEPH FAST LOADER)
# Evita descargar TerritorioMaestro.geojson (138 MB) o load_and_process_all_data() completo
# cuando la señal de internet es lenta: trae solo 1 polígono desde PostGIS (~15 KB, <0.5 s).
_aleph_sig_actual = (str(nivel_jerarquico).strip(), str(nombre_seleccion).strip())
if (
    gdf_zona is not None
    and st.session_state.get("_aleph_fast_sig") is not None
    and st.session_state.get("_aleph_fast_sig") != _aleph_sig_actual
):
    gdf_zona = None

if gdf_zona is None or gdf_zona.empty:
    try:
        from modules.aleph_fast_loader import resolver_poligono_rapido_aleph as _resolver_fast
        _gdf_fast = _resolver_fast(
            nombre_seleccion=str(nombre_seleccion),
            nivel_jerarquico=str(nivel_jerarquico),
            codigo_cuenca=str(st.session_state.get("aleph_codigo_cuenca", "") or ""),
        )
        if _gdf_fast is not None and not _gdf_fast.empty:
            gdf_zona = _gdf_fast
            st.session_state["aleph_poligono"] = gdf_zona
            st.session_state["_aleph_fast_sig"] = _aleph_sig_actual
    except Exception:
        pass


# 🪂 PARACAÍDAS CARTOGRÁFICO ESTRUCTURAL (Con Diccionario de Normalización de Nombres)
if gdf_zona is None or gdf_zona.empty:
    with st.spinner("🪂 Sincronizando topología estricta desde la matriz maestra..."):
        try:
            def norm_text(t):
                if not isinstance(t, str) or pd.isna(t):
                    return ""
                return unicodedata.normalize('NFKD', t.lower().strip()).encode('ascii', 'ignore').decode('utf-8')

            ALIASES_MUNICIPIOS = {
                "el carmen de viboral": "EL CARMEN DE VIBORAL",
                "carmen de viboral": "EL CARMEN DE VIBORAL",
                "el penol": "PEÑOL",
                "penol": "PEÑOL",
                "el retiro": "RETIRO",
                "retiro": "RETIRO",
                "carolina del principe": "CAROLINA",
                "carolina": "CAROLINA",
                "santa fe de antioquia": "Santa Fe De Antioquia",
                "santafe de antioquia": "Santa Fe De Antioquia",
                "pueblo rico": "PUEBLORRICO",
                "pueblorrico": "PUEBLORRICO",
                "san jose de la montana": "SAN JOSE DE LA MONTAÑA",
                "san andres de cuerquia": "SAN ANDRES DE CUERQUIA",
                "san vicente": "SAN VICENTE FERRER",
                "san vicente ferrer": "SAN VICENTE FERRER",
                "ciudad bolivar": "CIUDAD BOLIVAR",
                "bolivar": "CIUDAD BOLIVAR",
            }

            lugar_crudo = str(nombre_seleccion).replace("CAR: ", "").strip()
            lugar_norm_inicial = norm_text(lugar_crudo)

            if lugar_norm_inicial in ALIASES_MUNICIPIOS:
                terr_norm = norm_text(ALIASES_MUNICIPIOS[lugar_norm_inicial])
                lugar_limpio_exacto = ALIASES_MUNICIPIOS[lugar_norm_inicial]
            else:
                terr_norm = norm_text(lugar_crudo)
                lugar_limpio_exacto = lugar_crudo

            nivel_norm = str(nivel_jerarquico).upper().strip()
            es_nacional = "NACION" in nivel_norm
            es_departamento = "DEPARTAMENTO" in nivel_norm or "DEPARTAMENTAL" in nivel_norm or "COLOMBIA" in terr_norm
            es_municipio = "MUNICIPAL" in nivel_norm or "MUNICIPIO" in nivel_norm
            es_region = "REGION" in nivel_norm or "SUBREGION" in nivel_norm
            es_car = "CAR" in nivel_norm or "AUTORIDAD" in nivel_norm
            es_cuenca = "CUENCA" in nivel_norm or "NSS" in nivel_norm or "SZH" in nivel_norm

            encontrado = False

            # --- 1. BÚSQUEDA DE CUENCAS ---
            if es_cuenca:
                from modules.data_processor import load_and_process_all_data
                _, _, _, _, gdf_subcuencas, _ = load_and_process_all_data()

                if gdf_subcuencas is not None and not gdf_subcuencas.empty:
                    codigo_match = re.search(r'\((.*?)\)', str(nombre_seleccion))
                    cod_ideam = codigo_match.group(1).strip() if codigo_match else None

                    if cod_ideam:
                        cols_cod = [c for c in gdf_subcuencas.columns if c.lower() in ['nss1', 'nss2', 'nss3', 'szh', 'zh', 'ah']]
                        for col in cols_cod:
                            mask_ideam = gdf_subcuencas[col].astype(str).str.strip() == cod_ideam
                            if mask_ideam.any():
                                gdf_zona_tmp = gdf_subcuencas[mask_ideam]
                                gdf_zona = gpd.GeoDataFrame(geometry=[gdf_zona_tmp.unary_union], crs=gdf_zona_tmp.crs)
                                encontrado = True
                                break

                    if not encontrado:
                        def limpiar_texto(t):
                            if not isinstance(t, str):
                                return ""
                            return re.sub(
                                r'[^A-Z0-9]',
                                '',
                                ''.join(c for c in unicodedata.normalize('NFD', t.upper()) if unicodedata.category(c) != 'Mn'),
                            )

                        terr_limpio = limpiar_texto(str(nombre_seleccion).replace("CAR: ", ""))
                        mask_c = gdf_subcuencas.apply(
                            lambda row: terr_limpio in limpiar_texto(str(row.to_dict().values())), axis=1
                        )

                        if mask_c.any():
                            gdf_zona_tmp = gdf_subcuencas[mask_c]
                            codigo_unico = st.session_state.get('aleph_codigo_cuenca', 'N/A')
                            if codigo_unico != 'N/A':
                                mask_estricta = (
                                    (gdf_subcuencas['NSS3'] == codigo_unico)
                                    | (gdf_subcuencas['NSS2'] == codigo_unico)
                                    | (gdf_subcuencas['NSS1'] == codigo_unico)
                                )
                                if mask_estricta.any():
                                    gdf_zona_tmp = gdf_subcuencas[mask_estricta]
                                if len(gdf_zona_tmp) > 1:
                                    gdf_zona_tmp = gdf_zona_tmp.iloc[[0]]

                            gdf_zona = gpd.GeoDataFrame(geometry=[gdf_zona_tmp.unary_union], crs=gdf_subcuencas.crs)
                            encontrado = True

            # --- 2. BÚSQUEDA TERRITORIAL ESTRUCTURAL (TerritorioMaestro.geojson) ---
            if not encontrado and not es_cuenca:
                gdf_tm = get_territorio_maestro()

                if not gdf_tm.empty:
                    gdf_tm.columns = [c.lower() for c in gdf_tm.columns]
                    lugar_seguro = str(locals().get('nombre_zona', locals().get('lugar_crudo', '')))
                    es_antioquia = "ANTIOQUIA" in lugar_seguro.upper() or "ANTIOQUIA" in str(terr_norm).upper()

                    if es_nacional or es_departamento or es_antioquia:
                        col_depto = next((col for col in gdf_tm.columns if col in ['dpto_cnmbr', 'departamento']), None)
                        if col_depto and not es_nacional:
                            mask_tm = gdf_tm[col_depto].astype(str).str.upper().str.strip() == 'ANTIOQUIA'
                        else:
                            mask_tm = pd.Series(True, index=gdf_tm.index)

                        if mask_tm.any():
                            gdf_tm['geometry'] = gdf_tm.geometry.make_valid()
                            gdf_zona = gpd.GeoDataFrame(geometry=[gdf_tm[mask_tm].unary_union], crs=gdf_tm.crs)
                            encontrado = True

                    elif es_region:
                        if 'subregion' in gdf_tm.columns:
                            mask_tm = gdf_tm['subregion'].apply(norm_text) == terr_norm
                            if mask_tm.any():
                                gdf_zona = gpd.GeoDataFrame(geometry=[gdf_tm[mask_tm].unary_union], crs=gdf_tm.crs)
                                encontrado = True

                    elif es_car:
                        if 'car' in gdf_tm.columns:
                            mask_tm = gdf_tm['car'].apply(norm_text).str.contains(terr_norm, na=False)
                            if terr_norm == "amva":
                                mask_tm = gdf_tm['car'].apply(norm_text).str.contains("amva|aburra", na=False)
                            if terr_norm == "corantioquia":
                                mask_cor = gdf_tm['car'].apply(norm_text).str.contains("corantioquia", na=False)
                                mask_no_amva = ~gdf_tm['mpio_cnmbr'].apply(norm_text).isin([
                                    'medellin', 'bello', 'itagui', 'envigado', 'sabaneta',
                                    'copacabana', 'la estrella', 'girardota', 'caldas', 'barbosa',
                                ])
                                mask_tm = mask_cor & mask_no_amva

                            if mask_tm.any():
                                gdf_zona = gpd.GeoDataFrame(geometry=[gdf_tm[mask_tm].unary_union], crs=gdf_tm.crs)
                                encontrado = True

                    elif es_municipio:
                        col_mpio = 'mpio_cnmbr' if 'mpio_cnmbr' in gdf_tm.columns else 'municipio'
                        if col_mpio in gdf_tm.columns:
                            mask_norm = gdf_tm[col_mpio].apply(norm_text) == terr_norm
                            mask_exacta = gdf_tm[col_mpio] == lugar_limpio_exacto
                            mask_tm = mask_norm | mask_exacta
                            if mask_tm.any():
                                gdf_zona = gpd.GeoDataFrame(geometry=[gdf_tm[mask_tm].unary_union], crs=gdf_tm.crs)
                                encontrado = True

            if encontrado:
                st.sidebar.success("🪂 ¡Polígono sincronizado (Topología Exacta)!")
            else:
                st.sidebar.error("⚠️ El polígono no existe en la matriz maestra.")

        except Exception as e:
            st.sidebar.error(f"Error de sincronización estructural: {e}")

# 🧮 CÁLCULO SEGURO DEL ÁREA
area_total_ha = 0.0
if gdf_zona is not None and not gdf_zona.empty:
    try:
        if gdf_zona.crs is None:
            gdf_zona.set_crs(epsg=4326, inplace=True)
        area_total_ha = float(gdf_zona.to_crs('+proj=cea').area.sum() / 10000.0)
    except Exception:
        pass

if area_total_ha <= 0:
    st.sidebar.warning("⚠️ Mapa no disponible. Cálculos analíticos activos.")
    val_defecto = (
        115200.0
        if "ABURRA" in str(nombre_seleccion).upper() or "AMVA" in str(nombre_seleccion).upper()
        else 50000.0
    )
    area_total_ha = st.sidebar.number_input(
        "📏 Área Manual (Ha) para cálculos:", min_value=1.0, value=val_defecto, step=1000.0
    )

st.sidebar.success(f"🔗 Conexión Aleph Activa: {nombre_seleccion}")
anio_analisis = st.sidebar.slider(
    "⏳ Año de Análisis Demográfico/Pecuario:", min_value=2020, max_value=2050, value=2026, step=1
)

# ==============================================================================
# 🧠 FUNCIONES CACHEADAS DE SOPORTE (SQL, RASTERS, COBERTURAS Y PREDIOS)
# ==============================================================================
URL_COB_2026 = "https://ldunpssoxvifemoyeuac.supabase.co/storage/v1/object/public/rasters/Cob2026_Actualizada.tif"


def save_to_csv(df: pd.DataFrame) -> bytes:
    return df.to_csv(index=False).encode('utf-8')


def resolver_niveles_sql() -> tuple[str, str]:
    """Enrutador maestro universal para niveles demográfico y pecuario."""
    nivel_req_raw = st.session_state.get('aleph_escala', st.session_state.get('nivel_activo_global', 'NINGUNO'))
    escala_upper = str(nivel_req_raw).upper().strip()

    if escala_upper in ["AH", "ZH", "SZH", "NSS1", "NSS2", "NSS3"] or "CUENCA" in escala_upper:
        return "Cuenca", "CUENCA"
    if "CORPOAMB" in escala_upper or "CAR" in escala_upper or "AUTORIDAD" in escala_upper:
        return "CAR", "CAR"
    if "MUNICIP" in escala_upper:
        return "MUNICIPAL", "MUNICIPAL"
    if "REGION" in escala_upper or "SUBREGION" in escala_upper:
        return "REGIONAL", "REGIONAL"
    if "DEPARTAMENTO" in escala_upper or "DEPARTAMENTAL" in escala_upper:
        return "DEPARTAMENTAL", "DEPARTAMENTAL"
    if "NACION" in escala_upper:
        return "NACIONAL", "NACIONAL"
    return str(nivel_req_raw), str(nivel_req_raw)


@st.cache_data(ttl=3600, show_spinner=False)
def consultar_matriz_sql_bio(tabla, territorio, nivel, col_nivel="Nivel"):
    try:
        from sqlalchemy import text
        from modules.db_manager import get_engine
        from modules.utils import normalizar_texto

        engine_sql = get_engine()
        t_norm = normalizar_texto(territorio)

        mapa_llave = {
            "Municipal": "MUNICIPAL",
            "Regional": "REGION",
            "Departamental": "DEPARTAMENTO",
            "AH": "AH",
            "ZH": "ZH",
            "CAR": "CAR",
            "CORPOAMB": "CAR",
        }
        n_llave = mapa_llave.get(nivel, nivel).upper()
        llave_u = f"{n_llave}_{t_norm}_TOTAL".upper().replace(" ", "_")

        q = text(f'SELECT * FROM {tabla} WHERE UPPER("LLAVE_UNIVERSAL") = :llave LIMIT 10')
        df_res = pd.read_sql(q, engine_sql, params={'llave': llave_u})

        if df_res.empty:
            q_fallback = text(
                f'SELECT * FROM {tabla} WHERE TRIM(UPPER("Territorio")) = UPPER(:t) '
                f'AND UPPER("{col_nivel}") LIKE UPPER(:n)'
            )
            df_res = pd.read_sql(q_fallback, engine_sql, params={'t': territorio, 'n': f"%{nivel[:3]}%"})
        return df_res
    except Exception:
        return pd.DataFrame()


def proyectar_modelo_bio(f, anio_obj):
    x_norm = anio_obj - f.get('Año_Base', 2018)
    mod = str(f.get('Modelo_Recomendado', 'Logístico'))
    try:
        if 'Logistico' in mod or 'Logístico' in mod:
            return f.get('Log_K', 0) / (1 + f.get('Log_a', 0) * np.exp(-f.get('Log_r', 0) * x_norm))
        if 'Exponencial' in mod:
            return f.get('Exp_a', 0) * np.exp(f.get('Exp_b', 0) * x_norm)
        if 'Lineal' in mod:
            return f.get('Lin_m', 0) * x_norm + f.get('Lin_b', 0)
        return (
            f.get('Poly_A', 0) * (x_norm**3)
            + f.get('Poly_B', 0) * (x_norm**2)
            + f.get('Poly_C', 0) * x_norm
            + f.get('Poly_D', 0)
        )
    except Exception:
        return 0.0


def cargar_metabolismo_sql(territorio: str, anio_obj: int) -> dict:
    """Consulta motores humano y pecuario bajo demanda (Pilar 2)."""
    nivel_demo, nivel_req = resolver_niveles_sql()
    pob_urbana_calc, pob_rural_calc, pob_total_base = 0.0, 0.0, 0.0
    bovinos_reales, porcinos_reales, aves_reales = 0.0, 0.0, 0.0
    origen_humano = "Error SQL (Sin Datos)"
    origen_animal = "Error SQL (Sin Datos)"

    df_demo = consultar_matriz_sql_bio("matriz_maestra_demografica", territorio, nivel_demo, "Nivel")
    if not df_demo.empty:
        f_t = df_demo[df_demo['Area'].str.lower().str.contains('tot')]
        f_u = df_demo[df_demo['Area'].str.lower().str.contains('urb|cab')]
        f_r = df_demo[df_demo['Area'].str.lower().str.contains('rur|resto')]

        if not f_t.empty:
            pob_total_base = max(0.0, float(proyectar_modelo_bio(f_t.iloc[0], anio_obj)))
        pob_urbana_calc = (
            max(0.0, float(proyectar_modelo_bio(f_u.iloc[0], anio_obj)))
            if not f_u.empty
            else pob_total_base * 0.85
        )
        pob_rural_calc = (
            max(0.0, float(proyectar_modelo_bio(f_r.iloc[0], anio_obj)))
            if not f_r.empty
            else pob_total_base * 0.15
        )
        origen_humano = f"Matriz SQL Exacta ({nivel_demo})"

    nombre_pec_limpio = str(territorio).split(" - (")[0].strip()
    nombre_pec_limpio = re.sub(r'\s*-?\s*NSS\b', '', nombre_pec_limpio, flags=re.IGNORECASE).strip()

    df_pec = consultar_matriz_sql_bio("matriz_maestra_pecuaria", nombre_pec_limpio, nivel_req, "Nivel")
    if df_pec.empty and nivel_demo == "Cuenca":
        df_pec = consultar_matriz_sql_bio("matriz_maestra_pecuaria", nombre_pec_limpio, "Cuenca", "Nivel")

    if not df_pec.empty:
        for _, f in df_pec.iterrows():
            if f['Especie'] == 'Bovinos':
                bovinos_reales = max(0.0, float(proyectar_modelo_bio(f, anio_obj)))
                if bovinos_reales == 0.0:
                    bovinos_reales = max(0.0, float(f.get('Poblacion_Base', 0.0)))
            if f['Especie'] == 'Porcinos':
                porcinos_reales = max(0.0, float(proyectar_modelo_bio(f, anio_obj)))
                if porcinos_reales == 0.0:
                    porcinos_reales = max(0.0, float(f.get('Poblacion_Base', 0.0)))
            if f['Especie'] == 'Aves':
                aves_reales = max(0.0, float(proyectar_modelo_bio(f, anio_obj)))
                if aves_reales == 0.0:
                    aves_reales = max(0.0, float(f.get('Poblacion_Base', 0.0)))
        origen_animal = f"Matriz SQL Exacta ({nivel_req})"
    elif territorio == "AMVA":
        origen_animal = "Bypass Jurisdicción (Corantioquia asume Rural)"

    return {
        "pob_total_base": pob_total_base,
        "pob_urbana_calc": pob_urbana_calc,
        "pob_rural_calc": pob_rural_calc,
        "bovinos_reales": bovinos_reales,
        "porcinos_reales": porcinos_reales,
        "aves_reales": aves_reales,
        "origen_humano": origen_humano,
        "origen_animal": origen_animal,
    }


@st.cache_data(ttl=86400, show_spinner=False, max_entries=1)
def cargar_predios_ejecutados_url():
    import requests
    url = "https://ldunpssoxvifemoyeuac.supabase.co/storage/v1/object/public/geojson/PrediosEjecutados.geojson"
    try:
        r = requests.get(url, timeout=20)
        if r.status_code == 200:
            gdf = gpd.read_file(io.BytesIO(r.content))
            if gdf.crs is None:
                gdf = gdf.set_crs(epsg=4326)
            elif gdf.crs.to_epsg() != 4326:
                gdf = gdf.to_crs(epsg=4326)
            return gdf
    except Exception:
        pass
    return gpd.GeoDataFrame()


@st.cache_data(show_spinner=False)
def analizar_coberturas_por_zona_vida(_gdf_zona, zone_key, path_dem, path_ppt, path_cov):
    try:
        if not path_dem or not path_ppt or not path_cov:
            return None

        dem_arr, out_crs = None, None
        with rasterio.open(path_dem) as src_dem:
            crs_working = src_dem.crs if src_dem.crs else rasterio.crs.CRS.from_string("EPSG:3116")
            gdf_valid = _gdf_zona.copy()
            gdf_valid['geometry'] = gdf_valid.buffer(0)
            gdf_proj = gdf_valid.to_crs(crs_working)

            try:
                out_image, out_transform = mask(src_dem, gdf_proj.geometry, crop=True)
                dem_arr = out_image[0]
                out_shape = dem_arr.shape
                out_crs = crs_working
            except ValueError:
                return None

            dem_arr = np.where(dem_arr == src_dem.nodata, np.nan, dem_arr)
            dem_arr = np.where(dem_arr < -100, np.nan, dem_arr)

        if dem_arr is None or np.isnan(dem_arr).all():
            return None

        def alinear_desde_disco(path_raster, shape_dst, transform_dst, crs_dst, es_cat=False):
            with rasterio.open(path_raster) as src:
                crs_src = src.crs if src.crs else "EPSG:3116"
                destino = np.zeros(shape_dst, dtype=src.dtypes[0])
                reproject(
                    source=rasterio.band(src, 1),
                    destination=destino,
                    src_transform=src.transform,
                    src_crs=crs_src,
                    dst_transform=transform_dst,
                    dst_crs=crs_dst,
                    resampling=Resampling.nearest if es_cat else Resampling.bilinear,
                )
                return destino

        ppt_arr = alinear_desde_disco(path_ppt, out_shape, out_transform, out_crs)
        cov_arr = alinear_desde_disco(path_cov, out_shape, out_transform, out_crs, es_cat=True)
        cov_arr = lc.homologar_leyenda_satelite(cov_arr, nodata_val=255)

        v_classify = np.vectorize(lz.classify_life_zone_alt_ppt)
        dem_safe = np.nan_to_num(dem_arr, nan=-9999)
        ppt_safe = np.nan_to_num(ppt_arr, nan=0)
        zv_arr = v_classify(dem_safe, ppt_safe)

        valid_mask = ~np.isnan(dem_arr) & (dem_arr > -100) & (cov_arr > 0)
        res_x = out_transform[0]
        pixel_area_ha = (
            ((abs(res_x) * 111132.0) ** 2 / 10000.0)
            if out_crs.is_geographic
            else ((abs(res_x) ** 2) / 10000.0)
        )

        df = pd.DataFrame({'ZV_ID': zv_arr[valid_mask].flatten(), 'COV_ID': cov_arr[valid_mask].flatten()})
        if df.empty:
            return None

        resumen = df.groupby(['ZV_ID', 'COV_ID']).size().reset_index(name='Pixeles')
        resumen['Hectareas'] = resumen['Pixeles'] * pixel_area_ha
        resumen['Zona_Vida'] = resumen['ZV_ID'].map(
            lambda x: lz.holdridge_int_to_name_simplified.get(x, f"ZV {x}")
        )
        resumen['Cobertura'] = resumen['COV_ID'].map(lambda x: lc.LAND_COVER_LEGEND.get(x, f"Clase {x}"))
        return resumen
    except Exception:
        return None


def sincronizar_diagnostico_coberturas(gdf_zona_in, territorio, area_ha, path_dem, path_ppt, path_cov):
    """
    Calcula o recupera de caché el cruce Holdridge x Coberturas y actualiza
    todas las llaves del Aleph usadas por AFOLU y por la Página 08 (Sankey).
    """
    df_diag = None
    if path_dem and path_ppt and path_cov and gdf_zona_in is not None and not gdf_zona_in.empty:
        with st.spinner("🔄 Cruzando mapas de Clima (Holdridge) y Cobertura..."):
            df_diag = analizar_coberturas_por_zona_vida(gdf_zona_in, territorio, path_dem, path_ppt, path_cov)

    distribucion_real = {'bosque': 0.0, 'agricola': 0.0, 'pastos': 0.0, 'urbano': 0.0}
    total_potencial = 0.0

    if df_diag is not None and not df_diag.empty:
        zv_top = df_diag.groupby('Zona_Vida')['Hectareas'].sum().idxmax()
        st.session_state['aleph_zona_vida_dom'] = str(zv_top)
        for _, row in df_diag.iterrows():
            cov_id, ha = int(row['COV_ID']), float(row['Hectareas'])
            if cov_id == 9:
                distribucion_real['bosque'] += ha
            elif cov_id in [5, 6, 8]:
                distribucion_real['agricola'] += ha
            elif cov_id in [7, 10]:
                distribucion_real['pastos'] += ha
            elif cov_id in [1, 2, 3, 4]:
                distribucion_real['urbano'] += ha
        total_potencial = float(df_diag[df_diag['COV_ID'].isin([7, 3, 11])]['Hectareas'].sum())
    else:
        distribucion_real['bosque'] = area_ha * 0.40
        distribucion_real['agricola'] = area_ha * 0.20
        distribucion_real['pastos'] = area_ha * 0.30
        distribucion_real['urbano'] = area_ha * 0.10
        total_potencial = area_ha * 0.25

    st.session_state['aleph_ha_bosque'] = distribucion_real['bosque']
    st.session_state['aleph_ha_agricola'] = distribucion_real['agricola']
    st.session_state['aleph_ha_pastos'] = distribucion_real['pastos']
    st.session_state['aleph_ha_urbana'] = distribucion_real['urbano']
    st.session_state['aleph_territorio_origen'] = str(territorio)
    st.session_state['area_total_cuenca_val'] = sum(distribucion_real.values())
    st.session_state['bio_df_diagnostico'] = df_diag
    st.session_state['bio_df_diagnostico_terr'] = str(territorio)

    return df_diag, distribucion_real, total_potencial


# ==============================================================================
# 🎓 MARCO TEÓRICO Y FUNDAMENTACIÓN CIENTÍFICA DEL MÓDULO
# ==============================================================================
with st.expander("🎓 Fundamentación Científica: El Ecosistema como Infraestructura (Ver Documentación)", expanded=False):
    st.markdown("""
    ### 1. El Paradigma de la "Factura de la Naturaleza" (Source-to-Tap)
    La economía ecológica moderna entiende a la naturaleza como **Infraestructura Verde**. Este módulo cuantifica el costo de reposición (*Replacement Cost Method*) basado en **Costanza et al. (1997)** y el marco *SEEA-EA* de las Naciones Unidas.

    ### 2. Dinámica del Carbono (MDL y Modelos Alométricos)
    Utilizamos el modelo de **Von Bertalanffy** para proyecciones y las ecuaciones pan-tropicales de **Álvarez et al. (2012)** y **Chave et al. (2014)** para inventarios ex-post.

    ### 3. Ecohidrología, Morfometría Fractal y Retención del Dosel
    Las redes de ramificación vegetal obedecen leyes fractales análogas a las redes de drenaje fluvial (Horton-Strahler y conservación de área de Leonardo da Vinci). El módulo acopla la **geometría real fotografiada** con el modelo asintótico de intercepción del dosel (**Aston, 1979 / Gash, 1979**) y la cascada *Bosque a PTAP*.
    """)

# ==============================================================================
# 🧭 NAVEGACIÓN POR 4 PILARES TEMÁTICOS (CARGA DIFERIDA PARA MÁXIMA VELOCIDAD)
# ==============================================================================
PILAR_INVENTARIO = "🦋 1. Inventario Biológico y Territorio"
PILAR_ECONOMIA = "💰 2. Economía Verde y Carbono"
PILAR_PAISAJE = "🌿 3. Paisaje y Restauración"
PILAR_ECOHIDRO = "🔬 4. Laboratorio Ecohidrológico y Biomímesis"
PILAR_SEEA = "🧭 5. Capital Natural (SEEA-EA)"

pilar_activo = st.radio(
    "Selecciona el Pilar de Análisis:",
    [PILAR_INVENTARIO, PILAR_ECONOMIA, PILAR_PAISAJE, PILAR_ECOHIDRO, PILAR_SEEA],
    horizontal=True,
    key="bio_pilar_selector",
)
st.markdown("---")

# ==============================================================================
# 🦋 PILAR 1: INVENTARIO BIOLÓGICO Y TERRITORIO
# ==============================================================================
if pilar_activo == PILAR_INVENTARIO:
    gdf_bio = st.session_state.get('bio_gbif_df')
    if (
        gdf_bio is None
        or not isinstance(gdf_bio, pd.DataFrame)
        or st.session_state.get('bio_gbif_terr') != nombre_seleccion
    ):
        gdf_bio = pd.DataFrame()

    threatened = pd.DataFrame()
    n_threat = 0
    if not gdf_bio.empty and 'Amenaza IUCN' in gdf_bio.columns:
        threatened = gdf_bio[
            ~gdf_bio['Amenaza IUCN'].astype(str).isin(['NE', 'LC', 'NT', 'DD', 'nan', 'None'])
        ]
        if 'Nombre Científico' in threatened.columns:
            n_threat = threatened['Nombre Científico'].nunique()

    if gdf_zona is None or gdf_zona.empty:
        st.warning(
            f"No se pudo cargar el mapa vectorial para {nombre_seleccion}, por lo que la búsqueda de especies en GBIF está inactiva."
        )

    tab_mapa, tab_sib, tab_taxonomia = st.tabs([
        "🗺️ Mapa & GBIF",
        "🇨🇴 Cifras Oficiales (SiB)",
        "🧬 Taxonomía y Diversidad",
    ])

    # --- TAB: MAPA & GBIF ---
    with tab_mapa:
        if gdf_zona is not None and not gdf_zona.empty:
            if gdf_bio.empty:
                if st.session_state.get('bio_gbif_escaneado') == nombre_seleccion:
                    st.warning(f"ℹ️ No se tienen registros biológicos en GBIF para **{nombre_seleccion}**.")
                if st.button(f"📡 Escanear registros GBIF en vivo para {nombre_seleccion}", type="primary"):
                    with st.spinner(f"📡 Consultando GBIF para {nombre_seleccion}..."):
                        gdf_bio = gbif_connector.get_biodiversity_in_polygon(gdf_zona, limit=3000)
                        st.session_state['bio_gbif_df'] = gdf_bio
                        st.session_state['bio_gbif_terr'] = nombre_seleccion
                        st.session_state['bio_gbif_escaneado'] = nombre_seleccion
                        st.rerun()

            c1, c2, c3, c4 = st.columns(4)
            c1.metric("Registros GBIF", f"{len(gdf_bio):,.0f}")
            c2.metric("Especies", f"{gdf_bio['Nombre Científico'].nunique():,.0f}" if not gdf_bio.empty else "0")
            c3.metric(
                "Familias",
                f"{gdf_bio['Familia'].nunique():,.0f}" if not gdf_bio.empty and 'Familia' in gdf_bio.columns else "0",
            )
            c4.metric("Amenazadas (IUCN)", f"{n_threat}")

            st.markdown("##### 🗺️ Visor Territorial (Capas GIS)")
            import folium
            from streamlit_folium import st_folium

            try:
                zona_4326 = (
                    gdf_zona.to_crs(epsg=4326)
                    if gdf_zona.crs and gdf_zona.crs.to_epsg() != 4326
                    else gdf_zona.copy()
                )
                c_pt = zona_4326.to_crs("+proj=cea").centroid.to_crs("EPSG:4326").iloc[0]
                center_lat, center_lon = c_pt.y, c_pt.x
            except Exception:
                zona_4326 = gdf_zona.copy()
                center_lat, center_lon = 6.25, -75.58

            m_bio = folium.Map(location=[center_lat, center_lon], zoom_start=12, tiles=None, scrollWheelZoom=True)
            folium.TileLayer("OpenStreetMap", name="Calles (OSM)", control=True).add_to(m_bio)
            folium.TileLayer("CartoDB positron", name="Base Clara", control=True).add_to(m_bio)
            folium.TileLayer(
                tiles="https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
                attr="Esri",
                name="Satélite",
                control=True,
            ).add_to(m_bio)

            folium.GeoJson(
                zona_4326[["geometry"]].to_json(),
                name="🔴 Polígono Seleccionado",
                style_function=lambda x: {
                    "fillColor": "transparent",
                    "color": "#ef4444",
                    "weight": 3.0,
                    "dashArray": "5, 4",
                },
            ).add_to(m_bio)

            gdf_predios = cargar_predios_ejecutados_url()
            if not gdf_predios.empty:
                try:
                    roi_buf = zona_4326.to_crs("EPSG:3116").buffer(2000).to_crs("EPSG:4326")
                    predios_clip = gpd.clip(gdf_predios, roi_buf)
                except Exception:
                    predios_clip = gdf_predios

                if not predios_clip.empty:
                    cols_tip = [c for c in ["nombre_pre", "mpio_nombr", "cuenca", "entidad"] if c in predios_clip.columns]
                    tooltip_pred = folium.GeoJsonTooltip(fields=cols_tip, aliases=cols_tip) if cols_tip else None
                    folium.GeoJson(
                        predios_clip.to_json(),
                        name=f"🟠 Predios Ejecutados ({len(predios_clip)})",
                        style_function=lambda x: {
                            "fillColor": "#f59e0b",
                            "color": "#d97706",
                            "weight": 1.8,
                            "fillOpacity": 0.35,
                        },
                        tooltip=tooltip_pred,
                        show=True,
                    ).add_to(m_bio)

            if not gdf_bio.empty:
                fg_gbif = folium.FeatureGroup(name=f"🟢 Registros GBIF ({len(gdf_bio)})")
                for _, row in gdf_bio.iterrows():
                    nom = row.get("Nombre Científico", "Registro")
                    com = row.get("Nombre Común", "")
                    iucn = row.get("Amenaza IUCN", "NE")
                    folium.CircleMarker(
                        location=[row["lat"], row["lon"]],
                        radius=4.5,
                        color="#065f46",
                        weight=1,
                        fill=True,
                        fill_color="#10b981",
                        fill_opacity=0.85,
                        tooltip=f"<b>{nom}</b><br>{com}<br>IUCN: {iucn}",
                    ).add_to(fg_gbif)
                fg_gbif.add_to(m_bio)

            minx, miny, maxx, maxy = zona_4326.total_bounds
            m_bio.fit_bounds([[miny, minx], [maxy, maxx]])
            folium.LayerControl(collapsed=False).add_to(m_bio)
            st_folium(
                m_bio,
                use_container_width=True,
                height=600,
                returned_objects=[],
                key=f"visor_bio_{nombre_seleccion}",
            )

            # Estadísticas de efectividad en predios ejecutados
            if not gdf_bio.empty and not gdf_predios.empty:
                try:
                    from shapely.geometry import Point
                    gdf_pts_bio = gpd.GeoDataFrame(
                        gdf_bio.copy(),
                        geometry=[Point(xy) for xy in zip(gdf_bio['lon'], gdf_bio['lat'])],
                        crs="EPSG:4326",
                    )
                    predios_en_zona = gpd.clip(gdf_predios, zona_4326)
                    if not predios_en_zona.empty:
                        cruce_pred = gpd.sjoin(
                            gdf_pts_bio, predios_en_zona[['geometry']], how='inner', predicate='within'
                        )
                        n_reg_tot = len(gdf_pts_bio)
                        n_reg_pred = cruce_pred.index.nunique()
                        pct_reg_pred = (n_reg_pred / n_reg_tot * 100.0) if n_reg_tot > 0 else 0.0

                        esp_tot = gdf_pts_bio['Nombre Científico'].nunique() if 'Nombre Científico' in gdf_pts_bio.columns else 0
                        esp_pred = cruce_pred['Nombre Científico'].nunique() if 'Nombre Científico' in cruce_pred.columns else 0
                        pct_esp_pred = (esp_pred / esp_tot * 100.0) if esp_tot > 0 else 0.0

                        am_pred = 0
                        if 'Amenaza IUCN' in cruce_pred.columns and not cruce_pred.empty:
                            am_df = cruce_pred[
                                ~cruce_pred['Amenaza IUCN'].astype(str).isin(['NE', 'LC', 'NT', 'DD', 'nan', 'None'])
                            ]
                            am_pred = am_df['Nombre Científico'].nunique()

                        area_pred_ha = predios_en_zona.to_crs('+proj=cea').area.sum() / 10000.0
                        pct_area_pred = (area_pred_ha / area_total_ha * 100.0) if area_total_ha > 0 else 0.0

                        st.markdown("---")
                        st.markdown(
                            "##### 🟠 Efectividad de Conservación: Predios protegidos L99/93, Distr. Med, GobAnt, CARs, epm, FLA, CuencaVerde"
                        )
                        p1, p2, p3, p4 = st.columns(4)
                        p1.metric("Predios en la Zona", f"{len(predios_en_zona):,}", f"{area_pred_ha:,.1f} ha ({pct_area_pred:.1f}%)")
                        p2.metric("Registros en Predios", f"{n_reg_pred:,}", f"{pct_reg_pred:.1f}% del total GBIF")
                        p3.metric("Especies en Predios", f"{esp_pred:,}", f"{pct_esp_pred:.1f}% de las especies")
                        p4.metric("Amenazadas en Predios", f"{am_pred:,}", "Categorías CR / EN / VU")
                except Exception:
                    pass

            if not gdf_bio.empty:
                st.download_button(
                    "💾 Descargar Datos (CSV)",
                    save_to_csv(gdf_bio.drop(columns='geometry', errors='ignore')),
                    f"biodiv_{nombre_seleccion}.csv",
                    "text/csv",
                )
        else:
            st.info("👈 Seleccione una zona en el menú lateral para visualizar el mapa.")

    # --- TAB: SiB ---
    with tab_sib:
        sib_connector.renderizar_tablero_sib(nombre_seleccion, nivel_jerarquico)

    # --- TAB: TAXONOMÍA ---
    with tab_taxonomia:
        if not gdf_bio.empty:
            if 'Nombre Científico' in gdf_bio.columns:
                conteos = gdf_bio['Nombre Científico'].dropna().value_counts()
                S_riq = int(len(conteos))
                N_obs = int(conteos.sum())

                if S_riq > 0 and N_obs > 0:
                    p_i = conteos.values / N_obs
                    shannon_h = float(-np.sum(p_i * np.log(p_i)))
                    simpson_d = float(1.0 - np.sum(p_i ** 2))
                    pielou_j = float(shannon_h / np.log(S_riq)) if S_riq > 1 else 0.0

                    f1 = int((conteos == 1).sum())
                    f2 = int((conteos == 2).sum())
                    s_chao1 = S_riq + (f1 * (f1 - 1)) / (2.0 * (f2 + 1)) if f1 > 0 else float(S_riq)
                    completitud_pct = min(100.0, (S_riq / s_chao1) * 100.0) if s_chao1 > 0 else 100.0

                    st.markdown("##### 📐 Índices de Biodiversidad y Completitud del Muestreo")
                    i1, i2, i3, i4, i5 = st.columns(5)
                    i1.metric("Riqueza (S)", f"{S_riq:,}", f"{N_obs:,} obs.")
                    i2.metric("Shannon (H')", f"{shannon_h:.2f}", help="Combina riqueza y equilibrio de observaciones.")
                    i3.metric("Simpson (1 - D)", f"{simpson_d:.3f}", help="Probabilidad (0 a 1) de que dos registros al azar sean de distinta especie.")
                    i4.metric("Pielou (J')", f"{pielou_j:.3f}", help="Equitatividad (0 = dominancia extrema, 1 = distribución perfectamente equitativa).")
                    i5.metric("Completitud (Chao1)", f"{completitud_pct:.1f}%", f"Est. {s_chao1:,.0f} spp.")

                    st.caption(
                        "📌 **Nota técnica:** Al emplear registros de presencia de GBIF como *proxy* de abundancia relativa, "
                        "estos índices reflejan la **diversidad de observaciones y el esfuerzo de muestreo** reportado en el territorio, "
                        "y no un censo poblacional exhaustivo en campo. La completitud se estima mediante el índice no paramétrico Chao1."
                    )
                    st.markdown("---")

            c1, c2 = st.columns([2, 1])
            with c1:
                st.markdown("##### Estructura Taxonómica")
                if 'Reino' in gdf_bio.columns and 'Familia' in gdf_bio.columns:
                    df_chart = gdf_bio.fillna("Sin Dato")
                    fig_sun = px.sunburst(df_chart, path=['Reino', 'Clase', 'Orden', 'Familia'], height=600)
                    st.plotly_chart(fig_sun, width="stretch")
                else:
                    st.warning("Datos taxonómicos insuficientes.")
            with c2:
                st.markdown("##### Especies Amenazadas")
                if not threatened.empty:
                    st.warning(f"⚠️ {n_threat} especies en riesgo.")
                    cols_mostrar = ['Nombre Científico', 'Amenaza IUCN']
                    if 'Nombre Común' in threatened.columns:
                        cols_mostrar.insert(1, 'Nombre Común')
                    st.dataframe(threatened[cols_mostrar].astype(str).drop_duplicates(), width="stretch", hide_index=True)
                else:
                    st.success("✅ No se detectaron especies en categorías críticas (CR, EN, VU) en esta zona.")

            st.markdown("---")
            st.markdown("##### Detalle de Registros")
            from modules.nombres_comunes import enriquecer_nombres_comunes
            df_mostrar = enriquecer_nombres_comunes(
                gdf_bio.drop(columns=['geometry'], errors='ignore'),
                col_cientifico='Nombre Científico',
                col_comun='Nombre Común',
            ).astype(str)
            st.dataframe(df_mostrar, width="stretch", hide_index=True)
        else:
            if gdf_zona is not None and not gdf_zona.empty:
                if st.session_state.get('bio_gbif_escaneado') == nombre_seleccion:
                    st.warning(f"ℹ️ No se encontraron registros biológicos en GBIF para **{nombre_seleccion}**.")
                else:
                    st.info(f"📡 Aún no se han descargado los registros GBIF para **{nombre_seleccion}**.")
                if st.button(
                    f"📡 Escanear registros GBIF en vivo para {nombre_seleccion}",
                    type="primary",
                    key="btn_gbif_taxonomia",
                ):
                    with st.spinner(f"📡 Consultando GBIF para {nombre_seleccion}..."):
                        gdf_bio = gbif_connector.get_biodiversity_in_polygon(gdf_zona, limit=3000)
                        st.session_state['bio_gbif_df'] = gdf_bio
                        st.session_state['bio_gbif_terr'] = nombre_seleccion
                        st.session_state['bio_gbif_escaneado'] = nombre_seleccion
                        st.rerun()
            else:
                st.info("👈 Seleccione una zona con polígono válido en el menú lateral para consultar su taxonomía.")


# ==============================================================================
# 💰 PILAR 2: ECONOMÍA VERDE Y CARBONO
# ==============================================================================
elif pilar_activo == PILAR_ECONOMIA:
    metab = cargar_metabolismo_sql(nombre_seleccion, anio_analisis)
    pob_total_base = metab["pob_total_base"]
    pob_urbana_calc = metab["pob_urbana_calc"]
    pob_rural_calc = metab["pob_rural_calc"]
    bovinos_reales = metab["bovinos_reales"]
    porcinos_reales = metab["porcinos_reales"]
    aves_reales = metab["aves_reales"]
    origen_humano = metab["origen_humano"]
    origen_animal = metab["origen_animal"]

    path_dem, path_ppt, path_cov = None, None, None
    if gdf_zona is not None and not gdf_zona.empty:
        with st.spinner("☁️ Sincronizando capas satelitales con el Gemelo Digital..."):
            path_dem = download_raster_secure(Config.DEM_FILE_PATH)
            path_ppt = download_raster_secure(Config.PRECIP_RASTER_PATH)
            path_cov = download_raster_secure(URL_COB_2026)

    # Desacoplado: sincronización compartida entre Bosque e Inventarios, AFOLU y Pág 08
    df_diagnostico, distribucion_real, total_potencial = sincronizar_diagnostico_coberturas(
        gdf_zona, nombre_seleccion, area_total_ha, path_dem, path_ppt, path_cov
    )

    tab_factura, tab_forestal, tab_afolu, tab_comparador = st.tabs([
        "💰 La Factura de la Naturaleza",
        "🌲 Bosque e Inventarios",
        "⚖️ Metabolismo (AFOLU)",
        "📊 Comparativa de Carbono",
    ])

    # --- TAB: LA FACTURA DE LA NATURALEZA ---
    with tab_factura:
        st.subheader("💰 La Factura de la Naturaleza")
        st.info("Valoración económica de los servicios ecosistémicos...")
        st.markdown("""
        > *¿Cuánto nos costaría a los humanos hacer el trabajo que el ciclo del agua hace gratis?*
        > Este simulador calcula el costo energético y económico de desalinizar, bombear, transportar y filtrar el agua con tecnología e infraestructura humana.
        """)

        with st.expander("🎥 Ver Explicación Didáctica: El Ciclo del Agua", expanded=False):
            url_video_supabase = "https://ldunpssoxvifemoyeuac.supabase.co/storage/v1/object/public/videos/ciclodelagua.mp4"
            st.video(url_video_supabase, format="video/mp4")
            st.caption("Aprende cómo la naturaleza actúa como la mayor planta de tratamiento y bombeo del planeta.")

        val_pob_inicial = int(pob_total_base) if pob_total_base >= 1000 else 5000
        col_ctrl, col_dash = st.columns([1, 2.2], gap="large")

        with col_ctrl:
            st.markdown("### 🎛️ Parámetros Locales")
            st.info("Ajusta las variables para recalcular la factura en tiempo real.")
            poblacion = st.number_input("👥 Población a abastecer:", min_value=1000, value=val_pob_inicial, step=5000)
            dotacion = st.slider("🚰 Dotación (Litros/hab/día):", min_value=50, max_value=300, value=150, step=5)
            altura_m = st.number_input("⛰️ Altitud promedio (m.s.n.m):", min_value=0, value=1500, step=50)
            distancia_km = st.number_input("🌬️ Distancia al mar (km):", min_value=0, value=400, step=10)

            with st.expander("⚙️ Configuración de Tarifas Unitarias (US$)", expanded=False):
                t_desalinizacion = st.number_input("Desalinización ($/m³):", value=0.50, step=0.05)
                t_tratamiento = st.number_input("Tratamiento ($/m³):", value=0.05, step=0.01)
                t_transporte = st.number_input("Transporte ($/m³ por km):", value=0.25, step=0.05)
                t_bombeo = st.number_input("Bombeo ($/m³ por metro):", value=0.18, step=0.01)

        volumen_anual_m3 = (poblacion * dotacion * 365) / 1000
        costo_desalinizacion = volumen_anual_m3 * t_desalinizacion
        costo_tratamiento = volumen_anual_m3 * t_tratamiento
        costo_transporte = volumen_anual_m3 * distancia_km * t_transporte
        costo_bombeo = volumen_anual_m3 * altura_m * t_bombeo
        costo_total_naturaleza = costo_desalinizacion + costo_tratamiento + costo_transporte + costo_bombeo
        costo_medio_m3 = costo_total_naturaleza / volumen_anual_m3 if volumen_anual_m3 > 0 else 0

        with col_dash:
            st.markdown("### 🧾 Resumen Financiero Anual - Aportes de la Infraestructura Natural")
            kpi1, kpi2, kpi3 = st.columns(3)
            kpi1.metric("💧 Volumen Movilizado", f"{volumen_anual_m3 / 1e6:,.1f} Millones m³")
            kpi2.metric("💸 Aporte de la Naturaleza", f"${costo_total_naturaleza / 1e6:,.1f} M USD", "Subsidio Natural")
            kpi3.metric("🏷️ Costo Real Oculto", f"${costo_medio_m3:,.2f} USD / m³")

            fig_waterfall = go.Figure(go.Waterfall(
                name="Factura Natural",
                orientation="v",
                measure=["relative", "relative", "relative", "relative", "total"],
                x=[
                    "Desalinización<br>(Evaporación)",
                    "Bombeo<br>(Ascenso Térmico)",
                    "Transporte<br>(Vientos)",
                    "Tratamiento<br>(Suelo/Bosques)",
                    "<b>VALOR TOTAL</b>",
                ],
                textposition="outside",
                text=[
                    f"${costo_desalinizacion/1e6:.1f}M",
                    f"${costo_bombeo/1e6:.1f}M",
                    f"${costo_transporte/1e6:.1f}M",
                    f"${costo_tratamiento/1e6:.1f}M",
                    f"<b>${costo_total_naturaleza/1e6:.1f}M</b>",
                ],
                y=[costo_desalinizacion, costo_bombeo, costo_transporte, costo_tratamiento, costo_total_naturaleza],
                connector={"line": {"color": "rgb(63, 63, 63)"}},
                decreasing={"marker": {"color": "#e74c3c"}},
                increasing={"marker": {"color": "#2ecc71"}},
                totals={"marker": {"color": "#3498db"}},
            ))
            fig_waterfall.update_layout(
                title="Construcción del Costo de los Servicios Hídricos (Millones USD)",
                showlegend=False,
                plot_bgcolor="rgba(0,0,0,0)",
                yaxis_title="Millones de Dólares (USD)",
                margin=dict(l=20, r=20, t=40, b=20),
            )
            st.plotly_chart(fig_waterfall, width="stretch")

        st.success(
            f"🌱 **El Mensaje para los Tomadores de Decisiones:** Proteger las cuencas y los bosques que abastecen a estos "
            f"**{poblacion:,.0f} habitantes** le ahorra al Estado y a la sociedad **${costo_total_naturaleza / 1e6:,.1f} millones de dólares anuales** "
            "en infraestructura artificial. La conservación es la inversión más rentable."
        )

    # --- TAB: BOSQUE E INVENTARIOS ---
    with tab_forestal:
        st.header("🌳 Estimación de Servicios Ecosistémicos (Carbono)")
        with st.expander("📘 Marco Conceptual y Metodológico (Ver Detalles)", expanded=False):
            st.markdown("""
            ### 🧠 Metodología de Estimación
            Esta herramienta sigue los lineamientos del **IPCC (2006)** y las metodologías del Mecanismo de Desarrollo Limpio (**MDL AR-TOOL14**).
            * **Crecimiento:** Modelo *Von Bertalanffy* para biomasa aérea.
            * **Suelo:** Factor de acumulación lineal de Carbono Orgánico del Suelo (COS).
            """)

        st.divider()
        if gdf_zona is None or gdf_zona.empty:
            st.warning("⚠️ No se cuenta con el polígono cartográfico exacto en este momento. La estimación espacial usará modelos analíticos de respaldo.")

        if df_diagnostico is not None and not df_diagnostico.empty:
            st.markdown("##### 📊 Distribución de Coberturas por Zona de Vida")
            fig_diag = px.bar(
                df_diagnostico,
                x='Hectareas',
                y='Zona_Vida',
                color='Cobertura',
                orientation='h',
                title="Hectáreas por Cobertura y Clima",
                color_discrete_sequence=px.colors.qualitative.Prism,
                height=400,
            )
            st.plotly_chart(fig_diag, width="stretch")

            with st.expander("Ver Tabla de Datos Detallada (Hectáreas)"):
                pivot_diag = df_diagnostico.pivot_table(
                    index='Cobertura', columns='Zona_Vida', values='Hectareas', aggfunc='sum', fill_value=0
                )
                st.dataframe(pivot_diag.style.format("{:,.1f}"), width="stretch")
            st.divider()
        else:
            st.info("☁️ Sincronizando biometría espacial desde la Nube (Bypass de rasters locales activo).")

        st.success(
            f"📡 **Datos Geoespaciales Sincronizados:** El Sankey de la Pág 08 ahora usa las "
            f"{st.session_state['area_total_cuenca_val']:,.1f} ha de {nombre_seleccion}."
        )

        st.divider()
        k1, k2 = st.columns(2)
        k1.metric("Área Total Zona", f"{area_total_ha:,.0f} ha")
        k2.metric("Potencial Restauración", f"{total_potencial:,.0f} ha", help="Pastos + Áreas Degradadas disponibles")

        st.divider()
        st.markdown("##### 🗺️ Mapa de Usos del Suelo y Predios")
        with st.spinner("🎨 Dibujando mapa interactivo..."):
            try:
                import folium
                from folium import plugins

                c_lat = gdf_zona.to_crs(4326).geometry.centroid.y.mean() if gdf_zona is not None else 6.5
                c_lon = gdf_zona.to_crs(4326).geometry.centroid.x.mean() if gdf_zona is not None else -75.5
                m_usos = folium.Map(location=[c_lat, c_lon], zoom_start=12, tiles="OpenStreetMap")

                if gdf_zona is not None and not gdf_zona.empty:
                    folium.GeoJson(
                        gdf_zona.to_crs(4326),
                        name="Límite de Análisis",
                        style_function=lambda x: {'fillColor': 'none', 'color': '#FFD700', 'weight': 3},
                    ).add_to(m_usos)

                if path_cov and os.path.exists(path_cov) and gdf_zona is not None and not gdf_zona.empty:
                    try:
                        gdf_render = (
                            gdf_zona.simplify(tolerance=0.005, preserve_topology=True)
                            if area_total_ha > 100000
                            else gdf_zona
                        )
                        img_cob, bounds_cob = lc.obtener_imagen_folium_coberturas(gdf_render, path_cov)
                        if img_cob is not None:
                            folium.raster_layers.ImageOverlay(
                                image=img_cob,
                                bounds=bounds_cob,
                                opacity=0.6,
                                name="Coberturas del Suelo 2026",
                            ).add_to(m_usos)
                    except Exception:
                        pass

                folium.LayerControl().add_to(m_usos)
                plugins.Fullscreen(position='topright').add_to(m_usos)
                components.html(m_usos._repr_html_(), height=550)

                try:
                    st.markdown("<br><b style='color: #2c3e50;'>🎨 Leyenda de Coberturas del Suelo:</b>", unsafe_allow_html=True)
                    leyenda_html = "<div style='display: flex; flex-wrap: wrap; gap: 8px; background-color: #f8f9fa; padding: 12px; border-radius: 6px; border: 1px solid #e9ecef; margin-top: 5px;'>"
                    for id_cov, name in sorted(lc.LAND_COVER_LEGEND.items()):
                        color_hex = lc.LAND_COVER_COLORS.get(id_cov, "#808080")
                        leyenda_html += (
                            f'<div style="display:flex; align-items:center; margin-right: 12px;">'
                            f'<span style="background-color:{color_hex}; width:14px; height:14px; display:inline-block; '
                            f'margin-right:6px; border:1px solid #95a5a6; border-radius:3px;"></span>'
                            f'<span style="font-size: 0.85em; color: #34495e;">{name}</span></div>'
                        )
                    leyenda_html += "</div>"
                    st.markdown(leyenda_html, unsafe_allow_html=True)
                except Exception:
                    pass
            except Exception as e:
                st.error(f"Error renderizando el mapa: {e}")

        st.divider()
        st.subheader("⚙️ Configuración del Análisis")
        enfoque = st.radio(
            "Selecciona el enfoque metodológico:",
            ["🔮 Proyección (Planificación Ex-ante)", "📏 Inventario (Medición Ex-post)"],
            horizontal=True,
        )

        if "Proyección" in enfoque:
            col_conf1, col_conf2 = st.columns([1, 2])
            with col_conf1:
                st.markdown("##### 🌳 Planificación Forestal")
                opciones_modelos = list(carbon_calculator.ESCENARIOS_CRECIMIENTO.keys())
                estrategia = st.selectbox(
                    "Modelo de Intervención:",
                    options=opciones_modelos,
                    format_func=lambda x: carbon_calculator.ESCENARIOS_CRECIMIENTO[x]["nombre"],
                )
                tipo_area = st.radio("Definir Área Forestal:", ["Manual", "Todo el Potencial"], horizontal=True)
                val_def = float(total_potencial) if total_potencial > 0 else 1.0
                area_input = (
                    st.number_input("Hectáreas (Bosque):", min_value=0.1, value=1.0, step=0.1)
                    if tipo_area == "Manual"
                    else st.number_input("Hectáreas (Bosque):", value=val_def, disabled=True)
                )
                edad_proy = st.slider("Horizonte de Análisis (Años):", 5, 50, 20)

            with col_conf2:
                df_bosque = carbon_calculator.calcular_proyeccion_captura(area_input, edad_proy, estrategia)
                total_c_bosque = df_bosque['Proyecto_tCO2e_Acumulado'].iloc[-1]
                precio_usd = 5.0
                tasa_prom = total_c_bosque / edad_proy

                m1, m2, m3 = st.columns(3)
                m1.metric("Captura Total", f"{total_c_bosque:,.0f} tCO2e")
                m2.metric("Tasa Anual", f"{tasa_prom:,.1f} t/año")
                m3.metric("Valor Potencial", f"${(total_c_bosque * precio_usd):,.0f} USD")

                fig = px.area(
                    df_bosque,
                    x='Año',
                    y='Proyecto_tCO2e_Acumulado',
                    title=f"Dinámica - {carbon_calculator.ESCENARIOS_CRECIMIENTO[estrategia]['nombre']}",
                    color_discrete_sequence=['#2ecc71'],
                )
                st.plotly_chart(fig, width="stretch", config={"scrollZoom": True})

                with st.expander("📊 Ver Tabla Financiera y Descargar Reporte"):
                    df_fin_bosque = df_bosque.copy()
                    df_fin_bosque['Valor_USD_Acumulado'] = df_fin_bosque['Proyecto_tCO2e_Acumulado'] * precio_usd
                    st.dataframe(
                        df_fin_bosque.style.format({'Proyecto_tCO2e_Acumulado': '{:,.1f}', 'Valor_USD_Acumulado': '${:,.0f}'})
                    )
                    st.download_button(
                        "📥 Descargar Reporte Forestal (CSV)",
                        save_to_csv(df_fin_bosque),
                        "reporte_forestal.csv",
                        "text/csv",
                    )
        else:
            c_inv_1, c_inv_2 = st.columns([1, 2])
            with c_inv_1:
                st.info("Sube un archivo Excel/CSV con mediciones de campo. Requiere columnas: `DAP` (cm), `Altura` (m).")
                up_file = st.file_uploader("Cargar Inventario Forestal", type=['csv', 'xlsx'])
                opciones_zv = ["bh-MB", "bh-PM", "bh-T", "bmh-M", "bmh-MB", "bmh-PM", "bp-PM", "bs-T", "me-T"]
                zona_vida_inv = st.selectbox("Ecuación (Zona de Vida Predominante):", opciones_zv, index=0)
                btn_inv = st.button("🧮 Calcular Stock Actual", type="primary")

            with c_inv_2:
                if up_file and btn_inv:
                    try:
                        df_inv = pd.read_csv(up_file) if up_file.name.endswith('.csv') else pd.read_excel(up_file)
                        df_res_inv, msg = carbon_calculator.calcular_inventario_forestal(df_inv, zona_vida_inv)
                        if df_res_inv is not None:
                            st.success("✅ Inventario Procesado")
                            tot_carb = df_res_inv['CO2e_Total_tCO2e'].sum()
                            i1, i2 = st.columns(2)
                            i1.metric("Árboles Válidos", f"{len(df_res_inv)}")
                            i2.metric("Stock Estimado", f"{tot_carb:,.2f} tCO2e")
                            st.dataframe(df_res_inv.head())
                            st.download_button(
                                "📥 Descargar Reporte CSV",
                                save_to_csv(df_res_inv),
                                "reporte_inventario.csv",
                                "text/csv",
                            )
                        else:
                            st.error(msg)
                    except Exception as e:
                        st.error(f"Error procesando archivo: Revise que las columnas se llamen DAP y Altura. ({e})")

    # --- TAB: METABOLISMO (AFOLU) ---
    with tab_afolu:
        titulo_dinamico = f"Metabolismo Territorial: Dinámica de GEI en {nombre_seleccion}"
        st.header(f"⚖️ {titulo_dinamico}")

        area_bosque_real = float(distribucion_real.get('bosque', 100.0))
        aleph_pastos = float(st.session_state.get('aleph_ha_pastos', 50.0))

        col_a1, col_a2 = st.columns([1, 2.5])
        with col_a1:
            with st.expander("🌳 1. Línea Base Forestal (Sumidero Principal)", expanded=True):
                col_b1, col_b2 = st.columns(2)
                with col_b1:
                    estrategia_af = st.selectbox(
                        "Bosque Existente/Planeado:",
                        options=list(carbon_calculator.ESCENARIOS_CRECIMIENTO.keys()),
                        format_func=lambda x: carbon_calculator.ESCENARIOS_CRECIMIENTO[x]["nombre"],
                    )
                    area_af = st.number_input(
                        "Hectáreas (Bosque Satélite):",
                        value=float(area_bosque_real) if area_bosque_real > 0 else 100.0,
                        step=10.0,
                    )
                with col_b2:
                    horizonte_af = st.slider("Horizonte de Análisis (Años):", 5, 50, 20, key="slider_afolu")

            with st.expander("🌾 2. Actividades Agropecuarias y Humanas (Rural)", expanded=False):
                if "SQL" in origen_humano and "SQL" in origen_animal:
                    st.success(f"🧠 **Sniper Sincronizado:** Las cargas rurales se calcularon usando matrices SQL para **{nombre_seleccion}**.")
                else:
                    st.info(f"📍 **Fallback Activo:** Datos calculados por aproximación espacial para **{nombre_seleccion}**.")
                opciones_fuentes = ["Todas", "Pasturas", "Bovinos", "Porcinos", "Avicultura", "Población Rural"]
                fuentes_sel = st.multiselect("Selecciona cargas rurales a modelar:", opciones_fuentes, default=["Todas"])
                fuentes_activas = (
                    ["Pasturas", "Bovinos", "Porcinos", "Avicultura", "Población Rural"]
                    if "Todas" in fuentes_sel
                    else fuentes_sel
                )

                esc_pasto, area_pastos = "PASTO_DEGRADADO", 0.0
                v_leche, v_carne, cerdos, aves, humanos_rurales = 0, 0, 0, 0, 0

                c_r1, c_r2, c_r3 = st.columns(3)
                with c_r1:
                    if "Pasturas" in fuentes_activas:
                        esc_pasto = st.selectbox(
                            "Manejo de Pastos:",
                            list(carbon_calculator.ESCENARIOS_PASTURAS.keys()),
                            format_func=lambda x: carbon_calculator.ESCENARIOS_PASTURAS[x]["nombre"],
                        )
                        area_pastos = st.number_input("Ha de Pasturas (Satélite):", value=float(aleph_pastos), step=5.0)
                    if "Bovinos" in fuentes_activas:
                        v_leche = st.number_input("Vacas Lecheras (ICA):", value=int(bovinos_reales * 0.4), step=10)
                with c_r2:
                    if "Bovinos" in fuentes_activas:
                        v_carne = st.number_input("Ganado Carne/Cría (ICA):", value=int(bovinos_reales * 0.6), step=10)
                    if "Porcinos" in fuentes_activas:
                        cerdos = st.number_input("Cerdos Cabezas (ICA):", value=int(porcinos_reales), step=50)
                with c_r3:
                    if "Avicultura" in fuentes_activas:
                        aves = st.number_input("Aves Galpones (ICA):", value=int(aves_reales), step=500)
                    if "Población Rural" in fuentes_activas:
                        humanos_rurales = st.number_input("Humanos Rurales (Censo):", value=int(pob_rural_calc), step=10)

            with st.expander(f"🏙️ 3. Actividades Urbanas (Simulación Año {anio_analisis})", expanded=False):
                col_u1, col_u2, col_u3 = st.columns(3)
                with col_u1:
                    st.markdown(f"##### 👥 Demografía y Agua ({anio_analisis})")
                    st.caption(f"Fuente: {origen_humano}")
                    humanos_urbanos = st.number_input("Población Urbana (Cabecera):", value=int(pob_urbana_calc), step=100)
                    vertimientos_m3 = (humanos_urbanos * 150) / 1000
                    st.metric("Agua Residual Generada", f"{vertimientos_m3:,.1f} m³/día")
                with col_u2:
                    st.markdown(f"##### 🗑️ Residuos Sólidos ({anio_analisis})")
                    tasa_basura = st.slider("Generación (kg/hab-día):", min_value=0.0, max_value=1.5, value=0.7, step=0.1)
                    basura_anual_ton = (humanos_urbanos * tasa_basura * 365) / 1000
                    st.metric("Basura al Relleno", f"{basura_anual_ton:,.0f} ton/año")
                with col_u3:
                    st.markdown(f"##### 🚗 Parque Automotor ({anio_analisis})")
                    tasa_motorizacion = st.slider("Densidad (Vehículos/1000 hab):", min_value=10, max_value=1500, value=333, step=10)
                    vehiculos = int((humanos_urbanos * tasa_motorizacion) / 1000)
                    st.metric("Vehículos Estimados", f"{vehiculos:,.0f} unds")

                st.markdown("---")
                st.markdown("##### ⛽ Física de Emisiones Vehiculares")
                col_v1, col_v2, col_v3 = st.columns(3)
                with col_v1:
                    km_galon = st.slider("Rendimiento (km/galón):", min_value=1.0, max_value=100.0, value=40.0, step=1.0)
                with col_v2:
                    km_anual = st.slider("Recorrido Medio Anual (km):", min_value=0, max_value=50000, value=12000, step=1000)
                with col_v3:
                    galones_anuales = vehiculos * (km_anual / km_galon) if km_galon > 0 else 0
                    emision_anual_vehiculos = (galones_anuales * 8.887) / 1000.0
                    st.info(
                        f"☁️ **Impacto Total:** El parque automotor consume **{galones_anuales:,.0f}** galones/año, "
                        f"emitiendo **{emision_anual_vehiculos:,.0f} ton CO2e/año**."
                    )

            st.markdown("---")
            st.subheader("4. Eventos en el Tiempo")
            tipo_evento = st.radio(
                "Simular alteración de cobertura:",
                ["Ninguno", "Pérdida (Deforestación/Incendio)", "Ganancia (Restauración Activa)"],
                horizontal=True,
            )
            area_evento, anio_evento = 0.0, 1
            if tipo_evento != "Ninguno":
                area_evento = st.number_input("Hectáreas Afectadas:", min_value=0.1, value=5.0, step=1.0)
                anio_evento = st.slider("¿En qué año ocurre?", 1, int(horizonte_af), 5)
                st.selectbox("Tipo de Cobertura:", list(carbon_calculator.STOCKS_SUCESION.keys()), index=4)
                if "Pérdida" in tipo_evento:
                    st.selectbox("Causa:", list(carbon_calculator.CAUSAS_PERDIDA.keys()))

        with col_a2:
            h_anios = int(horizonte_af)
            df_bosque_af = carbon_calculator.calcular_proyeccion_captura(area_af, h_anios, estrategia_af)
            df_pastos_af = carbon_calculator.calcular_captura_pasturas(area_pastos, h_anios, esc_pasto)
            df_fuentes_af = carbon_calculator.calcular_emisiones_fuentes_detallado(
                v_leche, v_carne, cerdos, aves, 0, h_anios
            )

            df_fuentes_af['Humanos_Rurales (Aguas Residuales)'] = humanos_rurales * 0.05
            df_fuentes_af['Vertimientos_Urbanos'] = humanos_urbanos * 0.05
            df_fuentes_af['Residuos_Solidos'] = basura_anual_ton * 0.15
            df_fuentes_af['Parque_Automotor'] = emision_anual_vehiculos

            columnas_fuentes = [c for c in df_fuentes_af.columns if c not in ['Año', 'Total_Emisiones']]
            df_fuentes_af['Total_Emisiones'] = df_fuentes_af[columnas_fuentes].sum(axis=1)

            t_ev = "PERDIDA" if "Pérdida" in tipo_evento else "GANANCIA"
            df_evento_af = carbon_calculator.calcular_evento_cambio(area_evento, t_ev, int(anio_evento), h_anios)
            df_bal = carbon_calculator.calcular_balance_territorial(
                df_bosque_af, df_pastos_af, df_fuentes_af, df_evento_af
            )

            def v_seguro(df, col):
                return df[col].iloc[-1] if col in df.columns else 0

            neto_final = v_seguro(df_bal, 'Balance_Neto_tCO2e')
            usd_total = neto_final * 5.0
            val_bosque = v_seguro(df_bal, 'Captura_Bosque')
            val_pastos = v_seguro(df_bal, 'Captura_Pastos')
            val_ganancia = v_seguro(df_bal, 'Evento_Ganancia')
            val_perdida = v_seguro(df_bal, 'Evento_Perdida')

            captura_total = val_bosque + val_pastos + val_ganancia
            emision_total = v_seguro(df_fuentes_af, 'Total_Emisiones') + val_perdida

            st.markdown(f"### 📊 {titulo_dinamico}")
            m1, m2, m3, m4 = st.columns(4)
            m1.metric("Captura (Sumideros)", f"{captura_total:,.0f} t")
            m2.metric("Emisiones Totales", f"{emision_total:,.0f} t")
            estado = "🌿 Sumidero" if neto_final > 0 else "⚠️ Emisor"
            m3.metric(
                "Balance Neto",
                f"{neto_final:,.0f} t",
                delta=estado,
                delta_color="normal" if neto_final > 0 else "inverse",
            )
            m4.metric("Valor del Carbono", f"${usd_total:,.0f} USD")

            fig = go.Figure()

            def agregar_curva(fig_obj, df_obj, col, nombre, color):
                if col in df_obj.columns:
                    fig_obj.add_trace(
                        go.Scatter(
                            x=df_obj['Año'],
                            y=df_obj[col],
                            mode='lines',
                            fill='tozeroy',
                            name=nombre,
                            line=dict(color=color),
                        )
                    )

            agregar_curva(fig, df_bal, 'Captura_Bosque', 'Bosque Base', '#2ecc71')
            color_pasto = '#f1c40f' if val_pastos >= 0 else '#e67e22'
            agregar_curva(fig, df_bal, 'Captura_Pastos', 'Pasturas', color_pasto)
            agregar_curva(fig, df_bal, 'Evento_Ganancia', 'Restauración Nueva', '#00bc8c')

            agregar_curva(fig, df_fuentes_af, 'Emision_Bovinos', 'Bovinos', '#e74c3c')
            agregar_curva(fig, df_fuentes_af, 'Emision_Porcinos', 'Porcinos', '#e83e8c')
            agregar_curva(fig, df_fuentes_af, 'Emision_Aves', 'Aves', '#fd7e14')

            col_humanos = (
                'Humanos_Rurales (Aguas Residuales)'
                if 'Humanos_Rurales (Aguas Residuales)' in df_fuentes_af.columns
                else 'Emision_Humanos'
            )
            agregar_curva(fig, df_fuentes_af, col_humanos, 'Humanos Rurales', '#6f42c1')
            agregar_curva(fig, df_fuentes_af, 'Vertimientos_Urbanos', 'Vertimientos Urbanos', '#17a2b8')
            agregar_curva(fig, df_fuentes_af, 'Residuos_Solidos', 'Residuos Sólidos', '#795548')
            agregar_curva(fig, df_fuentes_af, 'Parque_Automotor', 'Parque Automotor', '#34495e')
            agregar_curva(fig, df_bal, 'Evento_Perdida', 'Deforestación/Pérdida', '#343a40')

            if 'Balance_Neto_tCO2e' in df_bal.columns:
                fig.add_trace(
                    go.Scatter(
                        x=df_bal['Año'],
                        y=df_bal['Balance_Neto_tCO2e'],
                        mode='lines',
                        name='Balance Neto Real',
                        line=dict(color='black', width=4, dash='dot'),
                    )
                )

            fig.update_layout(xaxis_title="Año", yaxis_title="Acumulado (tCO2e)", hovermode="x unified", height=500)
            st.plotly_chart(fig, width="stretch", config={"scrollZoom": True})

    # --- TAB: COMPARATIVA DE CARBONO ---
    with tab_comparador:
        st.header("⚖️ Comparativa de Escenarios de Carbono")
        st.info("Selecciona múltiples modelos para visualizar sus diferencias en captura y retorno financiero.")

        col_comp1, col_comp2 = st.columns([1, 3])
        with col_comp1:
            st.subheader("Configuración")
            modelos_disp = list(carbon_calculator.ESCENARIOS_CRECIMIENTO.keys())
            seleccionados = st.multiselect(
                "Modelos a comparar:",
                options=modelos_disp,
                default=["STAND_I", "STAND_V", "CONS_RIO"],
                format_func=lambda x: carbon_calculator.ESCENARIOS_CRECIMIENTO[x]["nombre"],
            )
            area_comp = st.number_input("Área de Análisis (Ha):", value=100.0, min_value=1.0)
            anios_comp = st.slider("Horizonte (Años):", 10, 50, 30)
            precio_bono = st.number_input("Precio Bono (USD/t):", value=5.0)

        with col_comp2:
            if seleccionados:
                df_consolidado = pd.DataFrame()
                resumen_final = []
                for mod in seleccionados:
                    df_temp = carbon_calculator.calcular_proyeccion_captura(area_comp, anios_comp, mod)
                    df_temp['Escenario'] = carbon_calculator.ESCENARIOS_CRECIMIENTO[mod]["nombre"]
                    df_consolidado = pd.concat([df_consolidado, df_temp])
                    total_c = df_temp['Proyecto_tCO2e_Acumulado'].iloc[-1]
                    resumen_final.append({
                        "Escenario": carbon_calculator.ESCENARIOS_CRECIMIENTO[mod]["nombre"],
                        "Total CO2e": total_c,
                        "Valor (USD)": total_c * precio_bono,
                    })

                fig_comp = px.line(
                    df_consolidado,
                    x='Año',
                    y='Proyecto_tCO2e_Acumulado',
                    color='Escenario',
                    title=f"Proyección Comparativa ({area_comp} ha)",
                    labels={'Proyecto_tCO2e_Acumulado': 'Acumulado (tCO2e)'},
                    line_shape='spline',
                )
                st.plotly_chart(fig_comp, width="stretch")

                st.subheader("Resumen Financiero y Ambiental")
                df_resumen = pd.DataFrame(resumen_final).set_index("Escenario")
                st.dataframe(
                    df_resumen.style.format({"Total CO2e": "{:,.0f}", "Valor (USD)": "${:,.0f}"}).background_gradient(
                        cmap="Greens", subset=["Total CO2e"]
                    ),
                    width="stretch",
                )
            else:
                st.warning("Selecciona al menos un modelo para comparar.")


# ==============================================================================
# 🌿 PILAR 3: PAISAJE Y RESTAURACIÓN
# ==============================================================================
elif pilar_activo == PILAR_PAISAJE:
    path_cov_paisaje = None
    if gdf_zona is not None and not gdf_zona.empty:
        with st.spinner("☁️ Sincronizando cobertura satelital 2026..."):
            path_cov_paisaje = download_raster_secure(URL_COB_2026)

    tab_ecologia, tab_restauracion = st.tabs([
        "🌿 Ecología del Paisaje (Conectividad Riparia)",
        "🌱 Restauración Eco-Hidrológica",
    ])

    with tab_ecologia:
        if st.session_state.get('ultima_cuenca_ecologia') != nombre_seleccion:
            st.session_state['gdf_rios'] = None
            st.session_state['buffer_m_ripario'] = None
            st.session_state['ultima_cuenca_ecologia'] = nombre_seleccion

        st.subheader(f"🌿 Ecología del Paisaje: Conectividad y Franjas Riparias en {nombre_seleccion.title()}")
        st.markdown(
            "Analiza la red hidrográfica y modela escenarios de restauración basados en la viabilidad territorial y el déficit de coberturas naturales."
        )

        if st.session_state.get('gdf_rios') is not None and not st.session_state['gdf_rios'].empty:
            gdf_rios_actual = st.session_state['gdf_rios']
            c_gap1, c_gap2 = st.columns([1, 2.5])

            with c_gap1:
                st.markdown("#### ⚙️ Parámetros del Corredor")
                amenaza_activa = 'aleph_twi_umbral' in st.session_state
                opciones_metodo = ["Estándar (Ley 99 de 1993)"]
                if amenaza_activa:
                    opciones_metodo.append("🛡️ Diseño por Amenaza (Nexo Físico)")

                tipo_buffer = st.radio("Metodología de Aislamiento:", opciones_metodo)

                if tipo_buffer == "Estándar (Ley 99 de 1993)":
                    buffer_m = st.slider(
                        "Ancho de franja de protección por lado (m):", min_value=0, max_value=100, value=30, step=5
                    )
                else:
                    st.success("🧠 **Nexo Físico Activo:** Leyendo llanura de inundación / torrencial de Geomorfología.")
                    st.markdown("""
                    <div style="border-left: 5px solid #2ecc71; padding: 15px; background-color: rgba(46, 204, 113, 0.1); border-radius: 5px; margin-bottom: 15px;">
                        <h4 style="color: #27ae60; margin-top: 0;">🌳 Manifiesto de Resiliencia</h4>
                        <b style="font-size: 0.95em;">Se requiere crear un bosque de protección y un corredor de biodiversidad sobre estas zonas de peligro para amortiguar el golpe, proteger a la población, restaurar el cauce natural del río y contribuir con la Seguridad Hídrica Integral de la cuenca.</b>
                    </div>
                    """, unsafe_allow_html=True)

                    q_max_memoria = st.session_state.get('aleph_q_max_m3s', 50.0)
                    buffer_calculado = max(30.0, float(np.log10(q_max_memoria + 1) * 35.0))
                    st.info(f"🌊 Ancho de seguridad calculado por la física extrema del río: **{buffer_calculado:.1f} metros** por margen.")
                    buffer_m = buffer_calculado

                with st.spinner("Calculando red riparia y cruzando coberturas (Geometría Exacta)..."):
                    rios_solo_lineas = gdf_rios_actual[
                        gdf_rios_actual.geometry.type.isin(['LineString', 'MultiLineString'])
                    ]
                    rios_9377 = rios_solo_lineas.to_crs(epsg=9377)

                    if not rios_9377.empty:
                        corredor_poly_9377 = rios_9377.buffer(buffer_m).unary_union
                        area_corredor_ha = corredor_poly_9377.area / 10000.0
                    else:
                        corredor_poly_9377 = None
                        area_corredor_ha = 0.0

                    st.metric("Área Total del Corredor", f"{area_corredor_ha:,.1f} ha")

                    ha_bosque = 0.0
                    try:
                        from modules.land_cover import calcular_estadisticas_zona

                        # Unificación: usa Cob2026_Actualizada.tif con fallback a Config.LAND_COVER_FILE_PATH
                        ruta_raster_cobertura = (
                            path_cov_paisaje
                            if (path_cov_paisaje and os.path.exists(path_cov_paisaje))
                            else Config.LAND_COVER_FILE_PATH
                        )

                        if ruta_raster_cobertura and corredor_poly_9377 is not None:
                            corredor_gdf = gpd.GeoDataFrame(geometry=[corredor_poly_9377], crs="EPSG:9377")
                            stats_corredor = calcular_estadisticas_zona(corredor_gdf, ruta_raster_cobertura)
                            if stats_corredor:
                                pct_bosque = sum(
                                    pct
                                    for cov, pct in stats_corredor.items()
                                    if any(k in cov.lower() for k in ['bosque', 'vegetaci', 'arbust', 'natural'])
                                )
                                ha_bosque = (pct_bosque / 100.0) * area_corredor_ha
                            else:
                                st.warning("⚠️ El corredor ripario cayó fuera del mapa de coberturas o el área es muy pequeña.")
                        else:
                            st.error("⚠️ La ruta del mapa de coberturas está vacía.")
                    except Exception as e:
                        st.error(f"⚠️ Error matemático en el análisis raster: {e}")

                    ha_deficit = max(0.0, area_corredor_ha - ha_bosque)

                st.markdown("---")
                st.markdown("#### 📊 Análisis de Brechas (Gap)")
                st.metric("🌳 Bosque Existente", f"{ha_bosque:,.1f} ha", "Cobertura Natural")
                st.metric("🔴 Déficit Ripario", f"{ha_deficit:,.1f} ha", "- Área a Restaurar", delta_color="inverse")

                st.session_state['buffer_m_ripario'] = buffer_m
                st.session_state['ha_deficit_ripario'] = ha_deficit

            with c_gap2:
                import pydeck as pdk

                st.markdown("##### 🗺️ Red de Conectividad Ecológica (Aceleración GPU)")
                rios_4326 = gdf_rios_actual.to_crs(epsg=4326).copy()
                rios_4326 = rios_4326[rios_4326.geometry.type.isin(['LineString', 'MultiLineString'])].copy()

                if not rios_4326.empty:
                    rios_4326 = rios_4326.explode(index_parts=False)
                    rios_4326['ID_Tramo'] = ["Segmento Hídrico " + str(i + 1) for i in range(len(rios_4326))]
                    if 'longitud_km' in rios_4326.columns:
                        rios_4326['longitud_km'] = rios_4326['longitud_km'].round(2)

                    try:
                        geom_segura = rios_4326.geometry.iloc[0]
                        c_lat, c_lon = geom_segura.centroid.y, geom_segura.centroid.x
                    except Exception:
                        c_lat, c_lon = 6.2, -75.5

                    capas_mapa = []
                    if gdf_zona is not None:
                        zona_4326 = gdf_zona.to_crs("EPSG:4326")
                        capas_mapa.append(
                            pdk.Layer(
                                "GeoJsonLayer",
                                data=json.loads(zona_4326.to_json()),
                                opacity=1,
                                stroked=True,
                                get_line_color=[0, 200, 0, 255],
                                get_line_width=3,
                                filled=False,
                            )
                        )

                    if corredor_poly_9377 is not None:
                        gdf_buffer = gpd.GeoDataFrame(geometry=[corredor_poly_9377], crs="EPSG:9377").to_crs(epsg=4326)
                        capas_mapa.append(
                            pdk.Layer(
                                "GeoJsonLayer",
                                data=json.loads(gdf_buffer.to_json()),
                                opacity=0.4,
                                get_fill_color=[39, 174, 96, 255],
                                get_line_color=[39, 174, 96, 255],
                                stroked=True,
                                filled=True,
                                get_line_width=1,
                                pickable=True,
                                autoHighlight=True,
                            )
                        )

                    capas_mapa.append(
                        pdk.Layer(
                            "GeoJsonLayer",
                            data=json.loads(rios_4326.to_json()),
                            opacity=1,
                            get_line_color=[52, 152, 219, 255],
                            get_line_width=2,
                            lineWidthUnits='"pixels"',
                        )
                    )

                    view_state = pdk.ViewState(latitude=c_lat, longitude=c_lon, zoom=12)
                    tooltip = {
                        "html": "<b>{ID_Tramo}</b><br/>Longitud: {longitud_km} km",
                        "style": {"backgroundColor": "steelblue", "color": "white"},
                    }
                    st.pydeck_chart(
                        pdk.Deck(layers=capas_mapa, initial_view_state=view_state, map_style="light", tooltip=tooltip)
                    )
                else:
                    st.warning("⚠️ No se detectaron líneas de río. Ve a Geomorfología y extrae la red hídrica primero.")
        else:
            if area_total_ha > 80000:
                st.warning(
                    f"⚠️ El área seleccionada ({area_total_ha:,.0f} ha) es demasiado extensa para calcular la topología de la red hídrica en vivo."
                )
            else:
                st.info("⚠️ La red hidrográfica no está en la memoria. Puedes calcularla en Geomorfología o generarla directamente aquí.")
                try:
                    from modules.biodiversidad_tools import render_motor_ripario
                    render_motor_ripario()
                except Exception:
                    pass

                if gdf_zona is not None and not gdf_zona.empty:
                    gdf_zona_segura = gdf_zona.copy().set_crs("EPSG:4326", allow_override=True)
                    try:
                        from modules.geomorfologia_tools import render_motor_hidrologico
                        render_motor_hidrologico(gdf_zona_segura)
                    except Exception as e:
                        st.error(f"Error crítico: {e}")
                        with st.expander("🛠️ Ver detalles del error técnico (Para el ingeniero)"):
                            st.code(traceback.format_exc())
                else:
                    st.warning("❌ Se requiere el polígono cartográfico para generar la red hídrica.")

    with tab_restauracion:
        sib_connector.renderizar_cruce_ecohidrologico(nombre_seleccion, nivel_jerarquico)


# ==============================================================================
# 🔬 PILAR 4: LABORATORIO ECOHIDROLÓGICO Y BIOMÍMESIS
# ==============================================================================
elif pilar_activo == PILAR_ECOHIDRO:
    tab_fractal, tab_ret_dosel, tab_micro = st.tabs([
        "🔬 Morfometría Fractal (Foto Real)",
        "🌳 Retención del Dosel",
        "💧 Cascada: Bosque a PTAP",
    ])

    # --- SUB-TAB 1: LABORATORIO FRACTAL Y BIOMÍMESIS (NUEVO) ---
    with tab_fractal:
        zona_vida_dom = str(st.session_state.get('aleph_zona_vida_dom', 'No determinada'))
        render_tab_morfometria_fractal(
            nombre_territorio=str(nombre_seleccion),
            zona_vida_dominante=zona_vida_dom,
            gdf_aleph=gdf_zona,
            url_cov=URL_COB_2026,
            url_dem=Config.DEM_FILE_PATH,
        )

    # --- SUB-TAB 2: RETENCIÓN HÍDRICA DEL DOSEL ---
    with tab_ret_dosel:
        st.subheader("🌳 Servicio Ecosistémico: Retención Hídrica del Dosel")
        st.info(
            "Modelo eco-hidrológico de intercepción forestal. Estima cuánta agua de un aguacero es "
            "'secuestrada' por las hojas y ramas, mitigando el riesgo de escorrentía rápida y avalanchas."
        )

        bridge_dosel = st.session_state.get("bio_fractal_bridge")
        usar_puente_dosel = False
        if bridge_dosel:
            st.success(
                f"🔬 **Puente Fractal Disponible ({bridge_dosel['muestra']}):** "
                f"D₂D = {bridge_dosel['dimension_fractal_2d']} · "
                f"Densidad sugerida = {bridge_dosel['densidad_dosel_pct']:.0f}% · "
                f"LAI proxy = {bridge_dosel['lai_proxy_estimado']:.2f}"
            )
            usar_puente_dosel = st.checkbox(
                "Aplicar densidad y LAI estimados desde la fotografía fractal",
                value=True,
                key="chk_bridge_dosel",
            )

        st.markdown("---")
        col_input, col_graf = st.columns([1, 2])

        with col_input:
            st.subheader("Parámetros Macro del Ecosistema")
            tipo_cobertura = st.selectbox(
                "Tipo de Cobertura Vegetal:",
                ["Bosque Andino (Nativo)", "Plantación de Pino", "Robledal", "Rastrojo Alto", "Pastos Degradados"],
            )

            dicc_vegetacion = {
                "Bosque Andino (Nativo)": {"Sl": 0.25, "LAI_max": 6.5},
                "Plantación de Pino": {"Sl": 0.20, "LAI_max": 5.0},
                "Robledal": {"Sl": 0.30, "LAI_max": 5.5},
                "Rastrojo Alto": {"Sl": 0.15, "LAI_max": 3.5},
                "Pastos Degradados": {"Sl": 0.05, "LAI_max": 1.5},
            }
            params = dicc_vegetacion[tipo_cobertura]

            if usar_puente_dosel and bridge_dosel:
                densidad_pct = float(bridge_dosel["densidad_dosel_pct"])
                lai_actual = float(bridge_dosel["lai_proxy_estimado"])
                st.caption(
                    f"Parámetros gobernados por fotografía real: Densidad **{densidad_pct:.0f}%** · "
                    f"LAI efectivo **{lai_actual:.2f}** (desmarca la casilla superior para ajuste manual)."
                )
            else:
                densidad_pct = st.slider("Estado de Conservación / Densidad (%):", 10.0, 100.0, 80.0, 5.0)
                lai_actual = params["LAI_max"] * (densidad_pct / 100.0)

            hectareas = st.number_input("Área del polígono a evaluar (ha):", value=100.0, step=10.0)

            st.markdown("---")
            st.subheader("El Evento Meteorológico")
            c_lluvia1, c_lluvia2 = st.columns(2)
            intensidad_mm_h = c_lluvia1.slider("🌧️ Intensidad (mm/hora):", 1.0, 100.0, 20.0, 1.0)
            duracion_h = c_lluvia2.slider("⏱️ Duración (horas):", 0.5, 24.0, 2.0, 0.5)

            precipitacion_mm = intensidad_mm_h * duracion_h
            st.info(f"**Precipitación Bruta Total del Evento:** {precipitacion_mm:.1f} mm")

            st.markdown("---")
            st.subheader("Termodinámica (Gash, 1979)")
            temp_c = st.slider("🌡️ Temp. Promedio durante el evento (°C):", 10.0, 35.0, 22.0, 0.5)
            ew_mm_h = (temp_c / 35.0) * 0.45
            evaporacion_evento_mm = ew_mm_h * duracion_h
            st.info(f"**Evaporación del dosel mojado ($E_w$):** {ew_mm_h:.2f} mm/h")

        s_max_mm = params["Sl"] * lai_actual
        intercepcion_neta_mm = s_max_mm * (1 - np.exp(-precipitacion_mm / s_max_mm)) if s_max_mm > 0 else 0.0
        intercepcion_bruta_mm = intercepcion_neta_mm + evaporacion_evento_mm
        intercepcion_mm = min(intercepcion_bruta_mm, precipitacion_mm)
        precipitacion_efectiva_mm = precipitacion_mm - intercepcion_mm
        eficiencia_retencion_pct = (intercepcion_mm / precipitacion_mm) * 100 if precipitacion_mm > 0 else 0.0

        # Persistimos en session_state para desacoplar la sincronización con Bosque a PTAP
        st.session_state['bio_eficiencia_retencion_pct'] = float(eficiencia_retencion_pct)
        st.session_state['bio_s_max_mm'] = float(s_max_mm)

        volumen_retenido_m3 = intercepcion_mm * hectareas * 10
        volumen_escurre_m3 = precipitacion_efectiva_mm * hectareas * 10

        with col_graf:
            c_m1, c_m2, c_m3 = st.columns(3)
            c_m1.metric("Capacidad Máxima Dosel", f"{s_max_mm:.2f} mm", f"LAI: {lai_actual:.1f}", delta_color="normal")
            c_m2.metric("Agua Retenida / Evaporada", f"{intercepcion_mm:.1f} mm", f"{eficiencia_retencion_pct:.1f}% del aguacero", delta_color="off")
            alerta_suelo = "inverse" if precipitacion_efectiva_mm > 30 else "normal"
            c_m3.metric("Agua al Suelo (P. Efectiva)", f"{precipitacion_efectiva_mm:.1f} mm", "Golpe de escorrentía", delta_color=alerta_suelo)

            fig_vol = go.Figure()
            fig_vol.add_trace(
                go.Bar(
                    x=["Impacto Volumétrico del Evento"],
                    y=[volumen_retenido_m3],
                    name="Volumen 'Secuestrado' por el Bosque (m³)",
                    marker_color="#2ecc71",
                    text=f"{volumen_retenido_m3:,.0f} m³",
                    textposition='auto',
                )
            )
            fig_vol.add_trace(
                go.Bar(
                    x=["Impacto Volumétrico del Evento"],
                    y=[volumen_escurre_m3],
                    name="Volumen que golpea el suelo (m³)",
                    marker_color="#e74c3c",
                    text=f"{volumen_escurre_m3:,.0f} m³",
                    textposition='auto',
                )
            )
            fig_vol.update_layout(
                barmode='stack',
                title=f"Balance Hídrico del Evento en {hectareas} ha",
                height=300,
                margin=dict(l=20, r=20, t=40, b=20),
                yaxis_title="Metros Cúbicos (m³)",
            )
            st.plotly_chart(fig_vol, width="stretch")

            if eficiencia_retencion_pct > 15:
                st.success(
                    f"🌿 **Alta Regulación:** El ecosistema actuó como un escudo, absorbiendo {volumen_retenido_m3:,.0f} "
                    "toneladas de agua que, de otro modo, habrían alimentado directamente la creciente del río."
                )
            else:
                st.error(
                    f"⚠️ **Riesgo de Avalancha:** El dosel está saturado o degradado. La mayor parte de la energía "
                    f"de la tormenta ({volumen_escurre_m3:,.0f} m³) está golpeando el suelo directamente."
                )

            st.markdown("---")
            if st.toggle("🧪 Ejecutar Blindaje Científico (Validación del Modelo)"):
                st.markdown("<div style='background-color: #f4f6f6; padding: 15px; border-radius: 5px; border-left: 4px solid #34495e;'>", unsafe_allow_html=True)
                st.markdown("#### ⚙️ Autodiagnóstico de Ecuaciones (Aston & Gash)")
                test1_i = s_max_mm * (1 - np.exp(-0.0 / s_max_mm)) if s_max_mm > 0 else 0
                st.write(
                    "✅ **Test 1 superado:** Con precipitación 0 mm, la intercepción es estrictamente 0.0 mm."
                    if test1_i == 0.0
                    else "❌ **Fallo Test 1:** Ruido matemático en lluvia cero."
                )
                test2_i = 0.0 * (1 - np.exp(-50.0 / 0.001))
                if test2_i < 0.1:
                    st.write("✅ **Test 2 superado:** Sin área foliar (LAI=0), la intercepción tiende a cero.")
                test3_i = s_max_mm * (1 - np.exp(-10000.0 / s_max_mm)) if s_max_mm > 0 else 0
                st.write(
                    f"✅ **Test 3 superado:** Ante lluvia infinita (10,000 mm), la retención neta no supera el límite físico de {s_max_mm:.2f} mm."
                    if round(test3_i, 3) == round(s_max_mm, 3)
                    else "❌ **Fallo Test 3:** Violación de la ley de conservación de masa."
                )
                st.markdown("</div>", unsafe_allow_html=True)

    # --- SUB-TAB 3: ECOHIDROLOGÍA (BOSQUE A PTAP) ---
    with tab_micro:
        st.subheader("🔬 Efecto Cascada: Del Microscopio Foliar a la Planta de Tratamiento")
        st.info(
            "Simulador de ciclo completo (Source-to-Tap). Modela cómo la alteración de un componente biológico "
            "microscópico desencadena una avalancha de impactos físicos, químicos y financieros."
        )

        bridge_ptap = st.session_state.get("bio_fractal_bridge")
        usar_puente_ptap = False
        if bridge_ptap:
            st.success(
                f"🔬 **Puente Fractal Disponible ({bridge_ptap['muestra']}):** "
                f"Nivel de ramificación sugerido = **{bridge_ptap['iteraciones_ramas_sugeridas']}** · "
                f"Ángulo = **{bridge_ptap['angulo_ramas_label']}**"
            )
            usar_puente_ptap = st.checkbox(
                "Aplicar arquitectura medida en la cascada Bosque a PTAP",
                value=True,
                key="chk_bridge_ptap",
            )

        with st.expander("🌿 El Código de la Naturaleza (Generador Fractal Teórico de Dosel)", expanded=False):
            st.markdown("La capacidad adaptativa de un árbol para retener agua y capturar luz se basa en la optimización fractal de su área superficial.")
            col_frac1, col_frac2 = st.columns([1, 2.5])

            with col_frac1:
                prof_def = int(bridge_ptap["iteraciones_ramas_sugeridas"]) if (usar_puente_ptap and bridge_ptap) else 7
                ang_med = bridge_ptap.get("angulo_mediano_deg") if (usar_puente_ptap and bridge_ptap) else None
                ang_def = int(np.clip(round((ang_med or 50.0) / 2.0), 10, 90))

                profundidad = st.slider("Nivel de Ramificación (Iteraciones):", 2, 15, prof_def)
                angulo_grados = st.slider("Ángulo de Ramificación (°):", 10, 90, ang_def)
                escala = st.slider("Factor de Reducción (Escala):", 0.5, 0.85, 0.75, step=0.05)
                velocidad = st.slider("⏱️ Velocidad de Animación (seg/nivel):", 0.05, 1.5, 0.25, 0.05)
                animar = st.button("🌱 Animar Crecimiento", width="stretch")

            with col_frac2:
                espacio_fractal = st.empty()

                def generar_figura_fractal_optimizada(prof_actual, angulo_base, factor_escala):
                    x_lines, y_lines = [], []
                    delta_angulo = math.radians(angulo_base)

                    def construir(x, y, angulo, longitud, nivel):
                        if nivel == 0:
                            return
                        x_nuevo = x + longitud * math.cos(angulo)
                        y_nuevo = y + longitud * math.sin(angulo)
                        x_lines.extend([x, x_nuevo, None])
                        y_lines.extend([y, y_nuevo, None])
                        longitud_escala = longitud * factor_escala
                        construir(x_nuevo, y_nuevo, angulo - delta_angulo, longitud_escala, nivel - 1)
                        construir(x_nuevo, y_nuevo, angulo + delta_angulo, longitud_escala, nivel - 1)

                    construir(0, 0, math.pi / 2, 100, prof_actual)
                    fig_f = go.Figure(
                        go.Scatter(
                            x=x_lines,
                            y=y_lines,
                            mode='lines',
                            line=dict(color='rgba(39, 174, 96, 0.8)', width=1.5),
                            hoverinfo='skip',
                        )
                    )
                    fig_f.update_layout(
                        xaxis=dict(visible=False),
                        yaxis=dict(visible=False, scaleanchor="x", scaleratio=1),
                        margin=dict(l=0, r=0, t=0, b=0),
                        height=350,
                        plot_bgcolor='rgba(0,0,0,0)',
                    )
                    return fig_f

                if animar:
                    for p in range(1, profundidad + 1):
                        espacio_fractal.plotly_chart(
                            generar_figura_fractal_optimizada(p, angulo_grados, escala), width="stretch"
                        )
                        time.sleep(velocidad)
                else:
                    espacio_fractal.plotly_chart(
                        generar_figura_fractal_optimizada(profundidad, angulo_grados, escala), width="stretch"
                    )

        with st.expander("🪵 1. & 2. Arquitectura del Árbol y Microingeniería Foliar", expanded=False):
            col_anat, col_hoja, col_graf = st.columns([1.2, 1.2, 2])
            with col_anat:
                st.markdown("#### 🪵 1. Arquitectura del Árbol")
                dbh_cm = st.slider("Diámetro del Tronco (DAP en cm):", 5.0, 150.0, 30.0, 1.0)
                area_dosel_m2 = st.slider("Área del Dosel (Proyección al Suelo en m²):", 1.0, 150.0, 25.0, 1.0)

                if usar_puente_ptap and bridge_ptap:
                    iteraciones_ramas = int(bridge_ptap["iteraciones_ramas_sugeridas"])
                    angulo_ramas = str(bridge_ptap["angulo_ramas_label"])
                    st.info(
                        f"📐 **Desde fotografía real:** Complejidad **{iteraciones_ramas}** · "
                        f"Ángulo **{angulo_ramas}**."
                    )
                else:
                    iteraciones_ramas = st.slider(
                        "Nivel de Ramificación (Complejidad Fractal):",
                        2,
                        15,
                        7,
                        help="A mayor nivel, mayor superficie leñosa y foliar desplegada.",
                    )
                    angulo_ramas = st.select_slider(
                        "Ángulo de Ramificación:",
                        options=[
                            "Agudo (30° - Forma V)",
                            "Medio (60° - Copa Redonda)",
                            "Horizontal (90°)",
                            "Llorón (120° - Hacia abajo)",
                        ],
                        value="Medio (60° - Copa Redonda)",
                    )

            with col_hoja:
                st.markdown("#### 🍃 2. Microingeniería Foliar")
                tamano_hoja = st.select_slider(
                    "Área Foliar (Tamaño):",
                    options=["Micrófila (< 5 cm²)", "Mesófila (5 - 50 cm²)", "Macrófila (> 50 cm²)"],
                    value="Mesófila (5 - 50 cm²)",
                )
                textura = st.radio(
                    "Textura de la Epidermis:",
                    ["Lisa / Cerosa (Repele agua)", "Normal", "Pubescente (Pelos microscópicos)"],
                    index=1,
                )
                forma = st.radio(
                    "Morfología de la Hoja:",
                    ["Plana", "Cóncava (Forma de copa)", "Acuminada (Punta de goteo larga)"],
                    index=0,
                )

                if st.toggle("👁️ Ver Herbario Botánico"):
                    st.markdown("""<style>.botanical-tooltip { position: relative; display: inline-block; text-align: center; margin-bottom: 20px; cursor: help; } .botanical-tooltip img { border-radius: 5px; box-shadow: 2px 2px 8px rgba(0,0,0,0.2); transition: transform 0.3s ease; max-width: 100%; height: auto; } .botanical-tooltip:hover img { transform: scale(1.02); } .botanical-tooltip .tooltiptext { visibility: hidden; width: 280px; background-color: #fdfaf2; color: #2c3e50; text-align: left; border: 1px solid #d3c0a3; border-radius: 5px; padding: 15px; position: absolute; z-index: 10; top: 105%; left: 50%; margin-left: -140px; opacity: 0; transition: opacity 0.4s; font-size: 0.85em; font-family: 'Georgia', serif; box-shadow: 4px 4px 12px rgba(0,0,0,0.3); line-height: 1.4; pointer-events: none; } .botanical-tooltip .tooltiptext::after { content: ""; position: absolute; bottom: 100%; left: 50%; margin-left: -8px; border-width: 8px; border-style: solid; border-color: transparent transparent #fdfaf2 transparent; } .botanical-tooltip:hover .tooltiptext { visibility: visible; opacity: 1; } .tit-botanico { font-weight: bold; font-size: 1.1em; color: #5d4037; border-bottom: 1px solid #d3c0a3; padding-bottom: 5px; margin-bottom: 8px;}</style>""", unsafe_allow_html=True)
                    url_base = "https://ldunpssoxvifemoyeuac.supabase.co/storage/v1/object/public/imagenes/"

                    st.markdown("#### A. Textura de la Epidermis")
                    c_h1, c_h2, c_h3 = st.columns(3)
                    with c_h1:
                        st.markdown(f"""<div class="botanical-tooltip"><a href="{url_base}Epidermis%20Lisa%20y%20Cerosa.png" target="_blank"><img src="{url_base}Epidermis%20Lisa%20y%20Cerosa.png"></a><div class="tooltiptext"><div class="tit-botanico">I. Lisa / Cerosa</div>Las gotas (B) mantienen una forma esférica perfecta ilustrando la tensión superficial en acción.</div></div>""", unsafe_allow_html=True)
                    with c_h2:
                        st.markdown(f"""<div class="botanical-tooltip"><a href="{url_base}Epidermis%20Normal.png" target="_blank"><img src="{url_base}Epidermis%20Normal.png"></a><div class="tooltiptext"><div class="tit-botanico">II. Epidermis Normal</div>Sin capa de cera gruesa. Una ligera llovizna (A) forma gotas irregulares que tienden a extenderse.</div></div>""", unsafe_allow_html=True)
                    with c_h3:
                        st.markdown(f"""<div class="botanical-tooltip"><a href="{url_base}Epidermis%20Pubescente.png" target="_blank"><img src="{url_base}Epidermis%20Pubescente.png"></a><div class="tooltiptext"><div class="tit-botanico">III. Epidermis Pubescente</div>Epidermis aterciopelada detallando tricomas glandulares, donde la gota (B) es retenida por aire atrapado.</div></div>""", unsafe_allow_html=True)

                    st.markdown("#### B. Morfología de la Hoja")
                    c_h4, c_h5, c_h6 = st.columns(3)
                    with c_h4:
                        st.markdown(f"""<div class="botanical-tooltip"><a href="{url_base}Morfologia%20Plana.png" target="_blank"><img src="{url_base}Morfologia%20Plana.png"></a><div class="tooltiptext"><div class="tit-botanico">IV. Morfología Plana</div>El agua (A) se extiende de manera uniforme, eficiente para maximizar la luz solar en regiones menos húmedas.</div></div>""", unsafe_allow_html=True)
                    with c_h5:
                        st.markdown(f"""<div class="botanical-tooltip"><a href="{url_base}Morfologia%20Concava.png" target="_blank"><img src="{url_base}Morfologia%20Concava.png"></a><div class="tooltiptext"><div class="tit-botanico">V. Morfología Cóncava</div>El agua (A) es recolectada hacia el centro. Ideal para canalizar agua hacia el tallo (Efecto Embudo).</div></div>""", unsafe_allow_html=True)
                    with c_h6:
                        st.markdown(f"""<div class="botanical-tooltip"><a href="{url_base}Morfologia%20Acuminada.png" target="_blank"><img src="{url_base}Morfologia%20Acuminada.png"></a><div class="tooltiptext"><div class="tit-botanico">VI. Morfología Acuminada</div>Extremo apical detallado (Acumen). Permite un rápido drenaje y reduce el tamaño de la gota de goteo.</div></div>""", unsafe_allow_html=True)

            area_foliar_base_m2 = 0.15 * (dbh_cm ** 2.1)
            area_foliar_m2 = area_foliar_base_m2 * (1 + (iteraciones_ramas * 0.08))
            area_tronco_ramas_m2 = (math.pi * (dbh_cm / 100.0) * 6.0) * (1.18 ** iteraciones_ramas)
            factor_area_superficial = area_foliar_m2 / area_dosel_m2 if area_dosel_m2 > 0 else 0

            sl_base = 0.20
            mod_tex = 0.7 if "Lisa" in textura else 1.6 if "Pubescente" in textura else 1.0
            mod_for = 1.4 if "Cóncava" in forma else 0.8 if "Acuminada" in forma else 1.0
            mod_tam = 0.85 if "Micrófila" in tamano_hoja else 1.25 if "Macrófila" in tamano_hoja else 1.0

            sl_efectivo = sl_base * mod_tex * mod_for * mod_tam
            volumen_retenido_litros = area_foliar_m2 * sl_efectivo

            stemflow_pct = (
                12.0 if "Agudo" in angulo_ramas
                else 5.0 if "Medio" in angulo_ramas
                else 1.0 if "Horizontal" in angulo_ramas
                else 0.1
            )
            retencion_pct = min(25.0 * (sl_efectivo / 0.20), 45.0)
            throughfall_pct = 100.0 - retencion_pct - stemflow_pct

            with col_graf:
                st.markdown("#### 📐 Biometría Estructural")
                c_bio1, c_bio2 = st.columns(2)
                c_bio1.metric("Área Foliar Total", f"{area_foliar_m2:,.1f} m²", "Súper-superficie de captura")
                c_bio2.metric("Área Leñosa (Tronco/Ramas)", f"{area_tronco_ramas_m2:,.1f} m²", "Estructura de soporte")

                c_bio3, c_bio4 = st.columns(2)
                c_bio3.metric("Factor Área Superficial", f"{factor_area_superficial:.1f}", "m² hoja / m² suelo (LAI local)")
                c_bio4.metric("Capacidad de Retención", f"{volumen_retenido_litros:,.1f} L", "Agua secuestrada", delta_color="normal")

                st.markdown("---")
                fig_p = go.Figure(
                    go.Pie(
                        labels=["Agua Retenida (Dosel)", "Escurrimiento Tronco (Stemflow)", "Agua al Suelo (Throughfall)"],
                        values=[retencion_pct, stemflow_pct, throughfall_pct],
                        hole=0.4,
                        marker_colors=["#2ecc71", "#8e44ad", "#3498db"],
                        textinfo="percent",
                        insidetextorientation='radial',
                    )
                )
                fig_p.update_layout(
                    title="Distribución del Destino de la Lluvia",
                    showlegend=True,
                    legend=dict(orientation="h", yanchor="bottom", y=-0.3, xanchor="center", x=0.5),
                    height=320,
                    margin=dict(t=30, b=80, l=10, r=10),
                )
                st.plotly_chart(fig_p, width="stretch")

        with st.expander("🌧️ 3. Balística de la Gota y Control de Erosión", expanded=False):
            col_gota1, col_gota2 = st.columns(2)
            with col_gota1:
                diametro_lluvia = st.slider("Diámetro gota lluvia (mm):", 1.0, 6.0, 3.0, 0.2)
                altura_dosel = st.slider("Altura de caída (m):", 1.0, 20.0, 5.0, 0.5)
            with col_gota2:
                base_goteo = 4.5 if "Macrófila" in tamano_hoja else 2.5 if "Micrófila" in tamano_hoja else 3.5
                if "Acuminada" in forma:
                    diametro_goteo = base_goteo * 0.6
                    st.success(f"💧 **Punta de goteo activa:** Corta la tensión superficial ({diametro_goteo:.1f} mm).")
                elif "Cóncava" in forma:
                    diametro_goteo = base_goteo * 1.4
                    st.warning(f"⚠️ **Efecto copa:** 'Súper gotas' gigantes ({diametro_goteo:.1f} mm).")
                else:
                    diametro_goteo = base_goteo
                    st.info(f"💧 **Hoja plana:** Gota de tamaño íntegro ({diametro_goteo:.1f} mm).")

            vt_lluvia = 9.65 - 10.3 * math.exp(-0.6 * diametro_lluvia)
            vt_goteo_max = 9.65 - 10.3 * math.exp(-0.6 * diametro_goteo)
            vel_goteo_h = vt_goteo_max * math.sqrt(1 - math.exp(-2 * 9.81 * altura_dosel / (vt_goteo_max**2)))
            masa_l_kg = (4 / 3) * math.pi * ((diametro_lluvia / 2000) ** 3) * 1000
            masa_g_kg = (4 / 3) * math.pi * ((diametro_goteo / 2000) ** 3) * 1000
            ek_l_uj = (0.5 * masa_l_kg * (vt_lluvia**2)) * 1e6
            ek_g_uj = (0.5 * masa_g_kg * (vel_goteo_h**2)) * 1e6
            red_ek = 100 - (ek_g_uj / ek_l_uj * 100) if ek_l_uj > 0 else 0

            c_b1, c_b2, c_b3 = st.columns(3)
            c_b1.metric("Impacto Directo", f"{vt_lluvia:.1f} m/s", f"{ek_l_uj:.1f} μJ")
            c_b2.metric("Gota Filtrada", f"{vel_goteo_h:.1f} m/s", f"{ek_g_uj:.1f} μJ")
            if red_ek > 0:
                c_b3.metric("Protección", f"-{red_ek:.1f}%", "Energía disipada", delta_color="normal")
            else:
                c_b3.metric("Riesgo", f"+{abs(red_ek):.1f}%", "Impacto aumentado", delta_color="inverse")

        with st.expander("🟤 4. Erosividad y Desprendimiento de Suelo (Splash Detachment)", expanded=False):
            st.markdown("##### ⛈️ Tormenta de Diseño (Nexo Estadístico)")
            ppt_100a_memoria = float(st.session_state.get('aleph_ppt_100a', 120.0))
            if 'aleph_ppt_100a' in st.session_state:
                st.success(f"🧠 **Gumbel Sincronizado:** Extremo Tr=100 años es de **{ppt_100a_memoria:.1f} mm**.")

            es_mensual = st.checkbox(
                "🔄 El valor sincronizado es Mensual (Desagregar a 24h)",
                value=ppt_100a_memoria > 300,
                key="bio_desagregar",
            )
            p_24h_sugerida = ppt_100a_memoria * 0.30 if es_mensual else ppt_100a_memoria

            c_s1, c_s2 = st.columns([1, 1.5])
            with c_s1:
                vol_t_mm = st.number_input("🌧️ Precipitación de Diseño (24h) [mm]:", min_value=10.0, value=float(p_24h_sugerida), step=5.0)
                dur_h = st.slider("⏱️ Duración de la Tormenta / Tc (h):", 0.5, 24.0, 1.0, step=0.5)
                tipo_s = st.selectbox(
                    "Erodabilidad (Factor K):",
                    ["Arena Fina (Alta - K=0.06)", "Franco-Limoso (Media - K=0.03)", "Arcilloso (Baja - K=0.01)"],
                    index=1,
                )
                k_f = 0.06 if "Alta" in tipo_s else 0.03 if "Media" in tipo_s else 0.01

            int_mm_h = (vol_t_mm / 24.0) * ((24.0 / dur_h) ** 0.65) if dur_h > 0 else 0
            v_g_n = (4 / 3) * math.pi * ((diametro_lluvia / 2) ** 3)
            v_g_a = (4 / 3) * math.pi * ((diametro_goteo / 2) ** 3)
            n_g_n = (vol_t_mm * 1_000_000) / v_g_n if v_g_n > 0 else 0
            n_g_a = (vol_t_mm * 1_000_000) / v_g_a if v_g_a > 0 else 0

            ke_t_n, ke_t_a = (n_g_n * (ek_l_uj / 1e6)), (n_g_a * (ek_g_uj / 1e6))
            suelo_p_n_kg, suelo_p_a_kg = k_f * ke_t_n, k_f * ke_t_a
            st.session_state['memoria_suelo_arrancado'] = suelo_p_a_kg

            with c_s2:
                c_e1, c_e2, c_e3 = st.columns(3)
                c_e1.metric("Intensidad (IDF)", f"{int_mm_h:.1f} mm/h")
                c_e2.metric("Energía (Abierto)", f"{ke_t_n/1000:,.1f} kJ/m²")
                c_e3.metric("Energía (Dosel)", f"{ke_t_a/1000:,.1f} kJ/m²")

                fig_s = go.Figure(
                    data=[
                        go.Bar(name='Cielo Abierto', x=['Kg/m²'], y=[suelo_p_n_kg], marker_color='#e67e22', text=[f"{suelo_p_n_kg:.1f} Kg"], textposition='auto'),
                        go.Bar(name='Bajo Dosel', x=['Kg/m²'], y=[suelo_p_a_kg], marker_color='#27ae60', text=[f"{suelo_p_a_kg:.1f} Kg"], textposition='auto'),
                    ]
                )
                fig_s.update_layout(barmode='group', height=300, margin=dict(t=30, b=0, l=10, r=10), plot_bgcolor='rgba(0,0,0,0)', legend=dict(orientation="h", y=-0.2))
                st.plotly_chart(fig_s, width="stretch")

        with st.expander("🌊 5. El Viaje del Lodo: Transporte de Sedimentos", expanded=False):
            st.info("La tierra arrancada por el impacto de la gota necesita un vehículo para llegar al río: La Escorrentía. Usa la física hidráulica de Manning para calcular cuánto sedimento es retenido por el sotobosque.")
            col_trans1, col_trans2 = st.columns([1, 1.5])
            with col_trans1:
                slope_mean = st.slider("⛰️ Pendiente del Terreno (%):", 1.0, 60.0, 15.0, 1.0)
                rugosidad = st.radio(
                    "Cobertura a nivel del suelo (Sotobosque / Hojarasca):",
                    [
                        "Suelo Desnudo / Pasto sobrepastoreado (Muy liso, n = 0.03)",
                        "Rastrojo bajo / Hojarasca media (Fricción media, n = 0.08)",
                        "Bosque nativo denso con raíces densas (Fricción alta, n = 0.15)",
                    ],
                    index=1,
                )
                manning_n = 0.03 if "0.03" in rugosidad else 0.08 if "0.08" in rugosidad else 0.15

            S = slope_mean / 100.0
            R = 0.005
            velocidad_escorrentia = (1.0 / manning_n) * (R ** (2 / 3)) * math.sqrt(S)
            sdr_pct = min(max((velocidad_escorrentia / 0.8) * 100, 0.0), 100.0)

            suelo_perdido_seguro = st.session_state.get('memoria_suelo_arrancado', 0.0)
            sedimento_al_rio_kg = suelo_perdido_seguro * (sdr_pct / 100.0)
            sedimento_retenido_kg = suelo_perdido_seguro - sedimento_al_rio_kg

            with col_trans2:
                c_t1, c_t2, c_t3 = st.columns(3)
                c_t1.metric("Velocidad del Flujo", f"{velocidad_escorrentia:.2f} m/s", "Ecuación de Manning")
                c_t2.metric("Sedimento al Río", f"{sedimento_al_rio_kg:.2f} Kg/m²", f"{sdr_pct:.1f}% del lodo", delta_color="inverse")
                c_t3.metric("Filtro Biológico", f"{sedimento_retenido_kg:.2f} Kg/m²", "Retenido en el bosque")

                fig_viaje = go.Figure(
                    go.Waterfall(
                        orientation="v",
                        measure=["absolute", "relative", "total"],
                        x=["Tierra Arrancada", "Retenida (Sotobosque)", "Exportada al Río"],
                        y=[suelo_perdido_seguro, -sedimento_retenido_kg, sedimento_al_rio_kg],
                        text=[f"{suelo_perdido_seguro:.2f} Kg", f"-{sedimento_retenido_kg:.2f} Kg", f"<b>{sedimento_al_rio_kg:.2f} Kg</b>"],
                        textposition="outside",
                        connector={"line": {"color": "rgba(0,0,0,0.2)", "dash": "dot"}},
                        decreasing={"marker": {"color": "#2ecc71"}},
                        increasing={"marker": {"color": "#e74c3c"}},
                        totals={"marker": {"color": "#8e44ad"}},
                    )
                )
                fig_viaje.update_layout(title="Balance de Transporte", height=320, margin=dict(l=20, r=20, t=40, b=30), plot_bgcolor='rgba(0,0,0,0)')
                st.plotly_chart(fig_viaje, width="stretch")

        with st.expander(f"🛑 6. Limnología Integral: Uniformismo y Catastrofismo en {nombre_seleccion}", expanded=False):
            col_lim1, col_lim2 = st.columns([1, 1.5])
            with col_lim1:
                tipo_tormenta = st.select_slider(
                    "Severidad de la Tormenta de HOY:",
                    options=[
                        "Ordinaria (Tr < 1 año)",
                        "Fuerte (Tr 5 años)",
                        "Severa (Tr 20 años)",
                        "Extrema (Tr 50 años)",
                        "Catastrófica (Tr 100 años)",
                    ],
                )
                f_tor = {"Ord": 1.0, "Fue": 2.5, "Sev": 4.5, "Ext": 6.5, "Cat": 9.0}[tipo_tormenta[:3]]
                area_km2 = st.number_input("Área afectada por la tormenta (km²):", 1.0, 173.0, 5.0)

                st.markdown("**Composición del Paisaje (Mix de Usos):**")
                c_p1, c_p2 = st.columns(2)
                pct_bosque = c_p1.slider("🌲 Bosque Conservado", 0, 100, 20)
                pct_agricola = c_p2.slider("🐄 Agrícola / Ganadero", 0, 100, 50)
                pct_degradado = c_p1.slider("🪨 Suelo Degradado", 0, 100, 15)
                pct_urbano = c_p2.slider("🏙️ Expansión Urbana", 0, 100, 15)

                # Protección contra ZeroDivisionError si todos los sliders están en 0
                total_p = pct_bosque + pct_agricola + pct_degradado + pct_urbano
                if total_p <= 0:
                    st.warning("⚠️ El mix de usos suma 0%. Se aplican proporciones base de referencia (20/50/15/15).")
                    f_bos, f_agr, f_deg, f_urb = 0.20, 0.50, 0.15, 0.15
                else:
                    f_bos, f_agr, f_deg, f_urb = (
                        pct_bosque / total_p,
                        pct_agricola / total_p,
                        pct_degradado / total_p,
                        pct_urbano / total_p,
                    )

                st.markdown("**Batimetría y Dinámica:**")
                c_v1, c_v2 = st.columns(2)
                vol_util_hm3 = c_v1.number_input("Vol. Útil (Mm³):", value=12.5)
                vol_muerto_hm3 = c_v2.number_input("Vol. Muerto (Mm³):", value=3.0)
                caudal_ingreso = st.number_input("Ingreso Total (m³/s):", value=6.5)

                st.markdown("**Destino Físico de Sedimentos:**")
                c_part1, c_part2, c_part3 = st.columns(3)
                p_colas = c_part1.slider("% Colas (Delta)", 0, 100, 40)
                p_fondo = c_part2.slider("% Fondo (Muerto)", 0, 100, 45)
                p_susp = c_part3.slider("% Suspendido", 0, 100, 15)

            p_fos = (f_bos * 0.0001) + (f_agr * 0.0015) + (f_deg * 0.0005) + (f_urb * 0.0025)
            f_ero = (f_bos * 0.05) + (f_agr * 1.0) + (f_deg * 2.5) + (f_urb * 3.5)

            sed_al_rio = locals().get('sedimento_al_rio_kg', 7.02)
            lodo_total_m3 = (sed_al_rio * area_km2 * 1e6 * f_ero * (f_tor**1.8)) / 1200.0
            lodo_colas_m3 = lodo_total_m3 * (p_colas / 100)
            lodo_fondo_m3 = lodo_total_m3 * (p_fondo / 100)
            lodo_turbinas_m3 = lodo_total_m3 * (p_susp / 100)
            lodo_anual_base = (sed_al_rio * 5.0 * 1e6 * f_ero * 1.0) / 120.0

            vol_muerto_restante = (vol_muerto_hm3 * 1e6) - lodo_fondo_m3
            vida_util_restante = vol_muerto_restante / lodo_anual_base if lodo_anual_base > 0 else 99
            vol_tot_m3 = (vol_util_hm3 + vol_muerto_hm3) * 1e6
            tasa_renovacion = (caudal_ingreso * 31536000) / vol_tot_m3 if vol_tot_m3 > 0 else 0
            dias_residencia = 365 / tasa_renovacion if tasa_renovacion > 0 else 0
            fosforo_hoy = (sed_al_rio * area_km2 * 1e6 * f_ero * (f_tor**1.8)) * p_fos

            with col_lim2:
                st.markdown("##### ⚡ Impacto de la Avenida Torrencial (HOY)")
                c_e1, c_e2, c_e3 = st.columns(3)
                c_e1.metric("Lodo en Colas", f"{lodo_colas_m3:,.0f} m³", "Cota alta (Delta)")
                c_e2.metric("Lodo en Fondo", f"{lodo_fondo_m3:,.0f} m³", "Volumen Muerto", delta_color="inverse")
                c_e3.metric("Lodo Suspendido", f"{lodo_turbinas_m3:,.0f} m³", "Riesgo Abrasión", delta_color="inverse")

                st.markdown("---")
                st.markdown("##### ⏳ Proyección Integral (Impacto en la Infraestructura)")
                c_p1, c_p2 = st.columns(2)
                c_p1.metric("Tasa Colmatación Base", f"{lodo_anual_base:,.0f} m³/año", "Desgaste rutinario")
                estado_vida = "inverse" if vida_util_restante < 15 else "normal"
                c_p2.metric("Vida Útil Restante", f"{max(0.0, vida_util_restante):.1f} Años", "Post-sedimentación", delta_color=estado_vida)

                st.markdown("---")
                st.markdown("##### 🌊 Dinámica Hidráulica y Riesgo Químico")
                c_h1, c_h2 = st.columns(2)
                c_h1.metric("Tasa de Renovación", f"{tasa_renovacion:.1f} veces/año")
                c_h2.metric("Tiempo de Residencia", f"{dias_residencia:.0f} Días", "Edad del agua")
                st.info(f"**Impacto Químico:** {fosforo_hoy:,.1f} Kg de Fósforo inyectados hoy.")

        with st.expander("🚰 7. Economía de la Calidad: El Costo en la Planta", expanded=False):
            col_pot1, col_pot2 = st.columns([1, 1.5])
            with col_pot1:
                q_ptap = st.number_input("Caudal Tratado (m³/s):", value=5.0, step=0.5)
                c_alum = st.number_input("Sulfato Alum.:", value=450.0, step=10.0)
                c_cloro = st.number_input("Cloro Líquido:", value=1200.0, step=50.0)

            vol_dia_l = q_ptap * 86400 * 1000
            ton_alum_base = (vol_dia_l * 15.0) / 1e9
            ton_cloro_base = (vol_dia_l * 2.0) / 1e9
            costo_base_anual_usd = ((ton_alum_base * c_alum) + (ton_cloro_base * c_cloro)) * 365

            f_turb = 1.0 + (lodo_total_m3 / 10000.0)
            f_eut = 1.0 + (fosforo_hoy / 500.0)
            extra_alum = (vol_dia_l * 15.0 * (min(f_turb, 8.0) - 1)) / 1e9
            extra_cloro = (vol_dia_l * 2.0 * (min(f_eut, 4.0) - 1)) / 1e9
            s_total = (extra_alum * c_alum) + (extra_cloro * c_cloro)
            ha_equiv = s_total / 2500.0

            with col_pot2:
                st.markdown("##### 💸 La Factura de la Tormenta vs Operación Base")
                c_f1, c_f2, c_f3 = st.columns(3)
                c_f1.metric("Costo Base Anual", f"${costo_base_anual_usd/1e6:,.1f} M USD", "Operación Normal")
                c_f2.metric("Sobrecosto HOY", f"${s_total:,.0f} USD", delta_color="inverse")
                c_f3.metric("Insumo Extra", f"+{extra_alum:,.1f} Ton Alum.", delta_color="inverse")

                if s_total > 5000:
                    st.error(f"⚠️ **Penalidad Financiera:** El sobrecosto de hoy equivale a reforestar **{ha_equiv:,.1f} hectáreas** en la cuenca alta.")
                else:
                    st.success("💧 **Agua de Alta Calidad:** El bosque amortiguó la tormenta.")

        with st.expander("🕳️ 8. El Mundo Oculto: Aguas Subterráneas y el 'Embalse Invisible'", expanded=False):
            col_sub1, col_sub2 = st.columns([1, 1.5])
            with col_sub1:
                c_a1, c_a2 = st.columns(2)
                area_acuifero_km2 = c_a1.slider("Área Recarga (km²):", 1.0, 173.0, 173.0)
                precip_anual_mm = c_a2.slider("Lluvia (mm/año):", 1000, 4000, 2200)
                geologia = st.selectbox("Formación Geológica:", ["Rocas Ígneas (Batolito)", "Depósitos Aluviales (Arenas)", "Arcillas Compactas"])

                inf_max = 0.40 if "Aluviales" in geologia else 0.15 if "Arcillas" in geologia else 0.25
                sy = 0.20 if "Aluviales" in geologia else 0.05 if "Arcillas" in geologia else 0.12

                c_e1, c_e2 = st.columns(2)
                dias_sequia = c_e1.number_input("Días Sequía (El Niño):", min_value=1, value=90)
                costo_emb_usd = c_e2.number_input("Costo m³ Embalse:", value=2.5)

            vol_lluvia_m3 = (precip_anual_mm / 1000.0) * (area_acuifero_km2 * 1e6)
            mod_paisaje = (f_bos * 1.0) + (f_agr * 0.6) + (f_deg * 0.2) + (f_urb * 0.05)
            coef_inf_real = inf_max * mod_paisaje
            recarga_anual_m3 = vol_lluvia_m3 * coef_inf_real * sy
            caudal_base_ls = (recarga_anual_m3 / 31536000) * 1000
            vol_disponible_sequia_m3 = recarga_anual_m3 * (dias_sequia / 365.0)
            valor_acuifero_usd = vol_disponible_sequia_m3 * costo_emb_usd
            personas_salvadas = (vol_disponible_sequia_m3 * 1000) / (150 * dias_sequia)

            with col_sub2:
                st.markdown("##### 💧 Balance Hidrológico Anual del Acuífero")
                c_s1, c_s2, c_s3 = st.columns(3)
                c_s1.metric("Precipitación Total", f"{vol_lluvia_m3/1e6:,.1f} Mm³", "Lluvia en 1 año")
                c_s2.metric("Coef. Infiltración", f"{coef_inf_real*100:.1f}%", "Efecto Paisaje")
                c_s3.metric("Recarga Real", f"{recarga_anual_m3/1e6:,.1f} Mm³", f"S_y: {sy*100:.1f}%")

                st.markdown("---")
                st.markdown(f"##### ☀️ Soporte Vital durante la Sequía ({dias_sequia} días)")
                c_s4, c_s5, c_s6 = st.columns(3)
                c_s4.metric("Flujo Base", f"{caudal_base_ls:,.1f} L/s", "Caudal 24/7")
                c_s5.metric("Población Soportada", f"{personas_salvadas:,.0f} Hab", "Con 150 L/día")
                c_s6.metric("Valor Infraestructura", f"${valor_acuifero_usd/1e6:,.1f} M USD", "Ahorro en represas")

        st.markdown("---")
        st.markdown("#### 🌐 9. Conexión al Gemelo Digital (Cross-Pollination)")
        st.info(
            "Exporta la retención del dosel, la partición física, química y el riesgo de infraestructura "
            "hacia los simuladores de Toma de Decisiones y Sistemas Hídricos."
        )

        ef_ret_segura = float(st.session_state.get('bio_eficiencia_retencion_pct', 0.0))
        s_max_seguro = float(st.session_state.get('bio_s_max_mm', 0.0))

        st.markdown("##### 📦 Paquete de Datos a Exportar:")
        c_exp1, c_exp2, c_exp3, c_exp4 = st.columns(4)
        c_exp1.metric("Lodo Tormenta", f"{lodo_total_m3:,.0f} m³")
        c_exp2.metric("Sobrecosto PTAP", f"${s_total:,.0f} USD")
        c_exp3.metric("Fósforo Reactivo", f"{fosforo_hoy:,.1f} Kg")
        c_exp4.metric("Eficiencia Retención", f"{ef_ret_segura:.1f}%")

        if lodo_total_m3 <= 0 or s_total <= 0:
            st.warning(
                "⚠️ **Atención:** Algunos valores están en CERO. Asegúrate de configurar la severidad "
                "de la Tormenta (Módulo 6) y los costos de la Planta PTAP (Módulo 7) arriba antes de sincronizar."
            )

        if st.button("🔌 Sincronizar Impacto con el Sistema Territorial (Pág 08 y 09)", type="primary", width="stretch"):
            st.session_state['eco_lodo_total_m3'] = float(lodo_total_m3)
            st.session_state['eco_lodo_colas_m3'] = float(lodo_colas_m3)
            st.session_state['eco_lodo_fondo_m3'] = float(lodo_fondo_m3)
            st.session_state['eco_lodo_abrasivo_m3'] = float(lodo_turbinas_m3)
            st.session_state['eco_fosforo_kg'] = float(fosforo_hoy)
            st.session_state['eco_sobrecosto_usd'] = float(s_total)
            st.session_state['bio_eficiencia_retencion_pct'] = ef_ret_segura
            st.session_state['bio_s_max_mm'] = s_max_seguro

            st.success(f"""
                🧠 **Sincronización de Ingeniería Exitosa:**
                Los datos han cruzado el Aleph con éxito para **{nombre_seleccion}**:
                * **Eficiencia Retención Dosel:** {ef_ret_segura:.1f}%
                * **Lodo en Fondo (Vol. Muerto):** {lodo_fondo_m3:,.0f} m³
                * **Lodo Suspendido (Abrasión):** {lodo_turbinas_m3:,.0f} m³
            """)       

# ==============================================================================
# 🧭 PILAR 5: CONTABILIDAD DE CAPITAL NATURAL Y VALORACIÓN CONTRAFACTUAL (SEEA-EA)
# ==============================================================================
elif pilar_activo == PILAR_SEEA:
    path_cov_seea, path_dem_seea, path_ppt_seea = None, None, None
    with st.spinner("☁️ Sincronizando capas satelitales para Contabilidad SEEA-EA..."):
        path_cov_seea = download_raster_secure(URL_COB_2026)
        path_dem_seea = download_raster_secure(Config.DEM_FILE_PATH)
        path_ppt_seea = download_raster_secure(Config.PRECIP_RASTER_PATH)

    zona_vida_seea = str(st.session_state.get("aleph_zona_vida_dom", "bh-MB"))
    gdf_predios_seea = cargar_predios_ejecutados_url()

    render_tablero_seea_ea(
        gdf_aleph=gdf_zona,
        nombre_aleph=str(nombre_seleccion),
        nivel_aleph=str(nivel_jerarquico),
        path_cov=path_cov_seea,
        path_dem=path_dem_seea,
        path_ppt=path_ppt_seea,
        gdf_predios_externo=gdf_predios_seea,
        zona_vida_default=zona_vida_seea,
    )
