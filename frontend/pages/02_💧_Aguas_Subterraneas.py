# pages/02_💧_Aguas_Subterraneas.py

import streamlit as st
import pandas as pd
import streamlit.components.v1 as components
import numpy as np
import plotly.graph_objects as go
from sqlalchemy import text
import geopandas as gpd
import os
import sys

import folium
from folium.features import DivIcon
from folium import plugins
from streamlit_folium import st_folium
import matplotlib.pyplot as plt
import matplotlib.cm as cm
from scipy.interpolate import griddata
# ----------------------------------------

# --- IMPORTACIÓN DE MÓDULOS (BLINDADA) ---
try:
    from modules import db_manager, hydrogeo_utils, selectors
    from modules.config import Config
    
    # Módulos opcionales con manejo de fallo y blindaje anti-caché de Streamlit                          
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

# Configuración de Página
st.set_page_config(page_title="Aguas Subterráneas", page_icon="💧", layout="wide")

# ==========================================
# 📂 NUEVO: MENÚ DE NAVEGACIÓN PERSONALIZADO
# ==========================================
# Llama al menú expandible y resalta la página actual
selectors.renderizar_menu_navegacion("Aguas Subterráneas")

# --- INICIALIZACIÓN ESTRUCTURAL DE ESCALAS ---
nivel_norm = str(st.session_state.get('aleph_escala', '')).upper().strip()
es_nacional = "NACION" in nivel_norm
es_departamento = "DEPARTAMENTO" in nivel_norm or "DEPARTAMENTAL" in nivel_norm
es_municipio = "MUNICIPAL" in nivel_norm or "MUNICIPIO" in nivel_norm
es_region = "REGION" in nivel_norm or "SUBREGION" in nivel_norm
es_car = "CAR" in nivel_norm or "AUTORIDAD" in nivel_norm
es_cuenca = "CUENCA" in nivel_norm or "NSS" in nivel_norm or "SZH" in nivel_norm
# ---------------------------------------------

# 🧠 Encendido automático del Gemelo Digital (Lectura de matrices maestras)
try:
    from modules.utils import encender_gemelo_digital
    encender_gemelo_digital()
except: pass

# (Botón duplicado de purga unificado en El Aleph)
st.title("💧 Aguas Subterráneas: El Corazón Invisible")
with st.expander("🌊 Manifiesto de las Aguas Ocultas", expanded=False):
    st.markdown("""
    <div style="border-left: 5px solid #2980b9; padding: 15px; background-color: rgba(52, 152, 219, 0.1); border-radius: 5px;">
        <b style="font-size: 0.95em;">El agua subterránea es el agua dulce líquida más abundante del planeta. Es la memoria milenaria de la lluvia. De ella dependen los bosques en la sequía, el caudal base de los ríos que vemos fluir, y la vida de miles de personas en las zonas más apartadas y frágiles. Es invisible, y por ello a menudo ignorada y sobreexplotada. Aquí la hacemos visible, para tratarla con el respeto, la gratitud y el amor que merece el recurso que hoy salva vidas y que será nuestro mayor escudo ante la crisis climática.</b>
    </div>
    """, unsafe_allow_html=True)
st.divider()

# --- 1. SELECTOR ESPACIAL Y CONEXIÓN ALEPH (Cerebro Estructural) ---       
try:
    ids_estaciones, nombre_zona_raw, altitud_ref, gdf_zona_dummy, nivel_jerarquico_raw = selectors.render_selector_espacial()
except Exception as e:
    st.error(f"Error en selector: {e}")
    st.stop()

engine = db_manager.get_engine()                                       

# 🚀 CONEXIÓN ALEPH
nombre_zona = st.session_state.get('aleph_lugar', nombre_zona_raw)
nivel_jerarquico = st.session_state.get('aleph_escala', nivel_jerarquico_raw)

if not nombre_zona or str(nombre_zona).strip() in ["", "None"]:
    st.info("👈 Por favor, utiliza el menú lateral para seleccionar una zona.")
    st.stop()

# 🚀 RESCATE ESTRUCTURAL: Usar el caché de memoria viva (Si existe)
gdf_zona = None
if 'aleph_poligono' in st.session_state and st.session_state['aleph_poligono'] is not None and not st.session_state['aleph_poligono'].empty:
    gdf_zona = st.session_state['aleph_poligono']

# ⚡ RESCATE ULTRARRAPIDO POSTGIS + CACHE DISCO (ALEPH FAST LOADER)
# Evita descargar TerritorioMaestro.geojson (138 MB) o load_and_process_all_data() completo
# con señal baja: resuelve 1 solo polígono desde caché en disco o PostGIS (~15 KB, <0.5 s).
try:
    from modules.aleph_fast_loader import sincronizar_poligono_rapido_en_sesion as _sync_aleph_fast
    gdf_zona = _sync_aleph_fast(
        st.session_state,
        gdf_actual=gdf_zona,
        nombre_fallback=str(locals().get('nombre_seleccion') or locals().get('nombre_zona') or locals().get('lugar_actual') or locals().get('lugar_sel') or ''),
        nivel_fallback=str(locals().get('nivel_jerarquico') or locals().get('escala_actual') or locals().get('escala_sel') or ''),
    )
except Exception:
    pass

# 🪂 PARACAÍDAS CARTOGRÁFICO ESTRUCTURAL
if gdf_zona is None or gdf_zona.empty:
    with st.spinner("🪂 Sincronizando topología estricta desde la matriz maestra..."):
        try:
            import geopandas as gpd
            import unicodedata
            import re
            import pandas as pd
            
            def norm_text(t):
                if not isinstance(t, str) or pd.isna(t): return ""
                return unicodedata.normalize('NFKD', t.lower().strip()).encode('ascii', 'ignore').decode('utf-8')

            # 🗺️ DICCIONARIO DE TRADUCCIÓN (Súper-Blindado)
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
                "bolivar": "CIUDAD BOLIVAR"
            }

            lugar_crudo = str(nombre_zona).replace("CAR: ", "").strip()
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
                    codigo_match = re.search(r'\((.*?)\)', str(nombre_zona))
                    cod_ideam = codigo_match.group(1).strip() if codigo_match else None
                    
                    if cod_ideam:
                        cols_cod = [c for c in gdf_subcuencas.columns if c.lower() in ['nss1', 'nss2', 'nss3', 'szh', 'zh', 'ah']]
                        for col in cols_cod:
                            mask_ideam = gdf_subcuencas[col].astype(str).str.strip() == cod_ideam
                            if mask_ideam.any():
                                gdf_zona_tmp = gdf_subcuencas[mask_ideam]
                                gdf_zona = gpd.GeoDataFrame(geometry=[gdf_zona_tmp.unary_union], crs=gdf_subcuencas.crs)
                                encontrado = True
                                break
                                
                    if not encontrado:
                        def limpiar_texto(t):
                            if not isinstance(t, str): return ""
                            return re.sub(r'[^A-Z0-9]', '', ''.join(c for c in unicodedata.normalize('NFD', t.upper()) if unicodedata.category(c) != 'Mn'))
                        
                        terr_limpio = limpiar_texto(lugar_crudo)
                        mask_c = gdf_subcuencas.apply(lambda row: terr_limpio in limpiar_texto(str(row.to_dict().values())), axis=1)
                        
                        if mask_c.any():
                            gdf_zona_tmp = gdf_subcuencas[mask_c]
                            
                            # =========================================================================
                            # 🛡️ INTERCEPTOR ESPACIAL ESTRICTO (MATA CLONES)
                            # =========================================================================
                            codigo_unico = st.session_state.get('aleph_codigo_cuenca', 'N/A')
                            
                            if codigo_unico != 'N/A':
                                mask_estricta = (gdf_subcuencas['NSS3'] == codigo_unico) | \
                                                (gdf_subcuencas['NSS2'] == codigo_unico) | \
                                                (gdf_subcuencas['NSS1'] == codigo_unico)
                                
                                if mask_estricta.any():
                                    gdf_zona_tmp = gdf_subcuencas[mask_estricta]
                                    
                            # 🔪 SEGURO ANTI-FRANKENSTEIN
                            if len(gdf_zona_tmp) > 1:
                                gdf_zona_tmp = gdf_zona_tmp.iloc[[0]]
                            # =========================================================================
                            
                            gdf_zona = gpd.GeoDataFrame(geometry=[gdf_zona_tmp.unary_union], crs=gdf_subcuencas.crs)
                            encontrado = True

            # --- 2. BÚSQUEDA TERRITORIAL ESTRUCTURAL (TerritorioMaestro.geojson Cacheado) ---
            if not encontrado and not es_cuenca:
                @st.cache_data(ttl=86400, show_spinner=False)
                def _cargar_tm_subt():
                    import requests, io
                    url_tm = "https://ldunpssoxvifemoyeuac.supabase.co/storage/v1/object/public/geojson/TerritorioMaestro.geojson"
                    res = requests.get(url_tm, timeout=60, verify=False)
                    if res.status_code == 200:
                        return gpd.read_file(io.BytesIO(res.content))
                    return gpd.GeoDataFrame()

                try:
                    gdf_tm = _cargar_tm_subt()
                    if not gdf_tm.empty:
                        es_antioquia = "ANTIOQUIA" in str(nombre_zona).upper() or "ANTIOQUIA" in str(terr_norm).upper()
                        if es_nacional or es_departamento or es_antioquia:
                            col_depto = next((col for col in gdf_tm.columns if col.lower() in ['dpto_cnmbr', 'departamento']), None)
                            if col_depto:
                                mask = gdf_tm[col_depto].astype(str).str.upper().str.strip() == 'ANTIOQUIA'
                                if mask.any():
                                    gdf_tm['geometry'] = gdf_tm.geometry.make_valid()
                                    gdf_zona = gpd.GeoDataFrame(geometry=[gdf_tm[mask].unary_union], crs=gdf_tm.crs)
                                    encontrado = True
                                        
                        elif es_region:
                            col_sub = 'subregion'
                            if col_sub in gdf_tm.columns:
                                mask = gdf_tm[col_sub].apply(norm_text) == terr_norm
                                if mask.any():
                                    gdf_zona = gpd.GeoDataFrame(geometry=[gdf_tm[mask].unary_union], crs=gdf_tm.crs)
                                    encontrado = True
                                    
                        elif es_car:
                            col_car = 'car'
                            if col_car in gdf_tm.columns:
                                if terr_norm == "amva":
                                    mask = gdf_tm[col_car].apply(norm_text).str.contains("amva|aburra", na=False)
                                elif terr_norm == "corantioquia":
                                    mask_corantioquia = gdf_tm[col_car].apply(norm_text).str.contains("corantioquia", na=False)
                                    mask_no_amva = ~gdf_tm['mpio_cnmbr'].apply(norm_text).isin(['medellin', 'bello', 'itagui', 'envigado', 'sabaneta', 'copacabana', 'la estrella', 'girardota', 'caldas', 'barbosa'])
                                    mask = mask_corantioquia & mask_no_amva
                                else:
                                    mask = gdf_tm[col_car].apply(norm_text).str.contains(terr_norm, na=False)

                                if mask.any():
                                    gdf_zona = gpd.GeoDataFrame(geometry=[gdf_tm[mask].unary_union], crs=gdf_tm.crs)
                                    encontrado = True
                                    
                        elif es_municipio:
                            col_mpio = 'mpio_cnmbr' if 'mpio_cnmbr' in gdf_tm.columns else 'municipio'
                            if col_mpio in gdf_tm.columns:
                                mask_norm = gdf_tm[col_mpio].apply(norm_text) == terr_norm
                                mask_exacta = gdf_tm[col_mpio] == lugar_limpio_exacto
                                mask = mask_norm | mask_exacta
                                
                                if mask.any():
                                    gdf_zona = gpd.GeoDataFrame(geometry=[gdf_tm[mask].unary_union], crs=gdf_tm.crs)
                                    encontrado = True

                except Exception as e:
                    st.sidebar.error(f"Error de sincronización estructural: {e}")

            # --- 3. VERIFICACIÓN FINAL ---
            if encontrado:
                st.sidebar.success("🪂 ¡Polígono sincronizado (Topología Exacta)!")
            else:
                st.sidebar.error("⚠️ El polígono no existe en la matriz maestra.")
                
        except Exception as e:
            st.sidebar.error(f"Error general procesando zona: {e}")

st.sidebar.success(f"🔗 Conexión Aleph Activa: {nombre_zona}")

# 🚀 FIX: AÑADIR EL BUFFER ESPACIAL AL SIDEBAR
buffer_km = st.sidebar.slider(
    "🎯 Radio de Búsqueda (Buffer en km):", 
    min_value=0.0, max_value=50.0, value=25.0, step=1.0, 
    help="Expande la zona para capturar estaciones vecinas."
)

# 🌍 EXPANSIÓN GEOMÉTRICA DE LA ZONA DE BÚSQUEDA
gdf_limite_original = None
if gdf_zona is not None and not gdf_zona.empty:
    # Fijar el sistema de coordenadas base antes de cualquier transformación
    if gdf_zona.crs is None:
        gdf_zona.set_crs(epsg=4326, inplace=True)
    gdf_limite_original = gdf_zona.copy()

    if buffer_km > 0:
        gdf_zona_proj = gdf_zona.to_crs(epsg=3116)
        gdf_zona_proj['geometry'] = gdf_zona_proj.geometry.buffer(buffer_km * 1000)
        gdf_zona = gdf_zona_proj.to_crs(gdf_zona.crs)
        
# --- 2. PARÁMETROS ECO-HIDROLÓGICOS ---
st.sidebar.header("🎛️ Parámetros del Modelo")

URL_RASTER_SUPABASE = "https://ldunpssoxvifemoyeuac.supabase.co/storage/v1/object/public/rasters/Cob2026_Actualizada.tif"

modo_params = st.sidebar.radio(
    "Fuente de Coberturas:",
    ["Automático (Satélite)", "Manual (Simulación)"],
    index=0,
    horizontal=True
)

# Valores de respaldo
pct_bosque, pct_agricola, pct_pecuario, pct_agua, pct_urbano = 40.0, 20.0, 30.0, 5.0, 5.0
ruta_temporal = None

# Usamos el límite estricto del territorio (sin el buffer de 25 km de estaciones)
gdf_cobertura_obj = gdf_limite_original if (gdf_limite_original is not None and not gdf_limite_original.empty) else gdf_zona

if modo_params == "Automático (Satélite)" and gdf_cobertura_obj is not None and land_cover:
    with st.sidebar.status("🛰️ Conectando con Coberturas 2026 (Supabase)...", expanded=False) as status:
        try:
            import requests
            import tempfile

            ruta_temporal = os.path.join(tempfile.gettempdir(), "Cob2026_Actualizada_cache.tif")

            if not os.path.exists(ruta_temporal) or os.path.getsize(ruta_temporal) < 1000:
                status.update(label="Descargando Cob2026_Actualizada.tif...", state="running")
                response = requests.get(URL_RASTER_SUPABASE, stream=True, verify=False, timeout=120)
                if response.status_code == 200:
                    with open(ruta_temporal, 'wb') as f:
                        for chunk in response.iter_content(chunk_size=65536):
                            f.write(chunk)
                else:
                    st.sidebar.error(f"Error de conexión raster: Status {response.status_code}")
                    ruta_temporal = None

            if ruta_temporal and os.path.exists(ruta_temporal):
                status.update(label=f"Analizando coberturas exactas en {nombre_zona}...", state="running")
                stats_raw = land_cover.calcular_estadisticas_zona(gdf_cobertura_obj, ruta_temporal)

                if stats_raw:
                    p_bosque, p_agricola, p_pecuario, p_agua, p_urbano = land_cover.agrupar_coberturas_turc(stats_raw)
                    pct_bosque, pct_agricola, pct_pecuario, pct_agua, pct_urbano = p_bosque, p_agricola, p_pecuario, p_agua, p_urbano

                    st.sidebar.success(f"✅ Coberturas 2026 extraídas para {nombre_zona}")
                    st.sidebar.progress(min(100, int(pct_bosque)), text=f"Bosque: {pct_bosque:.1f}%")
                    st.sidebar.progress(min(100, int(pct_pecuario + pct_agricola)), text=f"Agro: {(pct_pecuario + pct_agricola):.1f}%")
                    st.sidebar.progress(min(100, int(pct_urbano)), text=f"Urbano/Otro: {pct_urbano:.1f}%")
                    status.update(label="Análisis completado", state="complete")
                else:
                    status.update(label="⚠️ Sin datos raster en la zona.", state="error")
                    st.sidebar.warning("Usando valores manuales por defecto.")
        except Exception as e:
            st.sidebar.error(f"Error procesando raster: {e}")
            status.update(label="Error en el motor espacial", state="error")
else:
    if modo_params == "Automático (Satélite)" and not land_cover:
        st.sidebar.warning("Módulo land_cover no disponible.")

    pct_bosque = st.sidebar.number_input("% Bosque", 0, 100, 40)
    pct_agricola = st.sidebar.number_input("% Agrícola", 0, 100, 20)
    pct_pecuario = st.sidebar.number_input("% Pecuario", 0, 100, 30)
    pct_agua = st.sidebar.number_input("% Agua/Humedal", 0, 100, 5)
    pct_urbano = max(0, 100 - (pct_bosque + pct_agricola + pct_pecuario + pct_agua))
    st.sidebar.metric("% Urbano / Otro", f"{pct_urbano}%")

# --- FACTORES HIDROGEOLÓGICOS ---
st.sidebar.subheader("🌱 Suelo (Infiltración)")
tipo_suelo = st.sidebar.select_slider(
    "Textura Dominante:",
    options=["Arcilloso (Baja)", "Franco-Arcilloso", "Franco (Media)", "Franco-Arenoso", "Arenoso (Alta)"],
    value="Franco (Media)"
)
mapa_factores_suelo = {
    "Arcilloso (Baja)": 0.6, 
    "Franco-Arcilloso": 0.8, 
    "Franco (Media)": 1.0, 
    "Franco-Arenoso": 1.2, 
    "Arenoso (Alta)": 1.35
}
factor_suelo = mapa_factores_suelo[tipo_suelo]

st.sidebar.subheader("🪨 Geología (Recarga)")
tipo_geo = st.sidebar.select_slider(
    "Permeabilidad del Acuífero:",
    options=["Muy Baja (Granitos)", "Baja", "Media (Sedimentarias)", "Alta", "Muy Alta (Aluvial/Kárstico)"],
    value="Media (Sedimentarias)"
)
mapa_kg = {"Muy Baja (Granitos)": 0.3, "Baja": 0.5, "Media (Sedimentarias)": 0.7, "Alta": 0.85, "Muy Alta (Aluvial/Kárstico)": 0.95}
kg_factor = mapa_kg[tipo_geo]

# Cálculo de Coeficientes Ponderados
kc_ponderado = ((pct_bosque * 1.0) + (pct_agricola * 0.85) + (pct_pecuario * 0.80) + (pct_agua * 1.05) + (pct_urbano * 0.40)) / 100.0
ki_cobertura = ((pct_bosque * 0.50) + (pct_agricola * 0.30) + (pct_pecuario * 0.30) + (pct_agua * 0.90) + (pct_urbano * 0.05)) / 100.0
ki_final = max(0.01, min(0.95, ki_cobertura * factor_suelo))

c1, c2 = st.sidebar.columns(2)
c1.metric("Infiltración Est.", f"{(ki_final*100):.0f}%")
c2.metric("Recarga Potencial", f"{(kg_factor*100):.0f}%")

meses_futuros = st.sidebar.slider("Horizonte Pronóstico", 12, 60, 24)
ruido = st.sidebar.slider("Factor Incertidumbre", 0.0, 1.0, 0.1)

st.sidebar.subheader("🌍 Escenario Climático Local")
escenario_subt = st.sidebar.selectbox(
    "Forzamiento Climático del Acuífero:",
    [
        "📡 Sincronizado con el Aleph (NOAA CPC)",
        "🟢 Línea Base Histórica (Sin Anomalía)",
        "🔴 El Niño Severo (-35% Lluvia | +1.5°C)",
        "🟠 El Niño Moderado (-20% Lluvia | +0.8°C)",
        "🔵 La Niña (+25% Lluvia | -0.5°C)",
        "🟡 CMIP6 SSP2-4.5 2050 (-5% Lluvia | +1.5°C)",
        "🔥 CMIP6 SSP5-8.5 2050 (-15% Lluvia | +2.8°C)"
    ],
    index=0
)

# --- LÓGICA DE DATOS ---
if gdf_zona is not None:
    
    # 1. Recuperar Estaciones (Consulta Geoespacial si faltan IDs)
    if not ids_estaciones:
        if gdf_zona.crs and gdf_zona.crs.to_string() != "EPSG:4326":
            gdf_zona = gdf_zona.to_crs("EPSG:4326")
            
        minx, miny, maxx, maxy = gdf_zona.total_bounds
        buff = 0.05
        
        # Consulta usando columnas corregidas (latitud/longitud)
        q_geo = text("SELECT id_estacion, nombre, latitud, longitud, altitud, municipio FROM estaciones WHERE longitud BETWEEN :x1 AND :x2 AND latitud BETWEEN :y1 AND :y2")
        with engine.connect() as conn:
            df_puntos = pd.read_sql(q_geo, conn, params={"x1": float(minx-buff), "x2": float(maxx+buff), "y1": float(miny-buff), "y2": float(maxy+buff)})
        
        if not df_puntos.empty:
            ids_estaciones = df_puntos['id_estacion'].astype(str).tolist()
    else:
        ids_fmt = ",".join([f"'{x}'" for x in ids_estaciones])
        q = text(f"SELECT id_estacion, nombre, latitud, longitud, altitud, municipio FROM estaciones WHERE id_estacion IN ({ids_fmt})")
        with engine.connect() as conn:
            df_puntos = pd.read_sql(q, conn)

    if df_puntos.empty:
        st.warning("❌ No se encontraron estaciones en esta zona.")
        st.stop()

    # 2. Procesamiento Hidrológico
    with st.spinner("Procesando balance hídrico y recarga..."):
        ids_fmt = ",".join([f"'{x}'" for x in ids_estaciones])
        q_rain = text(f"""
            SELECT id_estacion, fecha, valor 
            FROM precipitacion 
            WHERE id_estacion IN ({ids_fmt})
            ORDER BY fecha ASC
        """)
        with engine.connect() as conn:
            df_raw = pd.read_sql(q_rain, conn)
        
        # Ejecutar Modelo Prophet (Pronóstico)
        df_res = pd.DataFrame()
        if not df_raw.empty:
            # Asegurar tipos
            df_raw['id_estacion'] = df_raw['id_estacion'].astype(str)
            df_raw['fecha'] = pd.to_datetime(df_raw['fecha'])
            
            alt_calc = altitud_ref if altitud_ref else df_puntos['altitud'].mean()
            
            # Llamada al núcleo hidrogeológico
            df_res = hydrogeo_utils.ejecutar_pronostico_prophet(
                df_raw, meses_futuros, alt_calc, ki_final, ruido, kg=kg_factor, kc=kc_ponderado
            )

    st.markdown(f"### Análisis: {nombre_zona}")

# ==============================================================================
    # 1. PANEL SUPERIOR DE INDICADORES
    # ==============================================================================
    if not df_res.empty:
        df_hist = df_res[df_res['tipo'] == 'Histórico']
        
        if not df_hist.empty:
            # --- 🗺️ A. CÁLCULO DE ÁREA EXACTA (GEOMETRÍA VIVA) ---
            # Calculamos el área del límite político ESTRICTO (sin el buffer de estaciones)
            if 'gdf_limite_original' in locals() and gdf_limite_original is not None and not gdf_limite_original.empty:
                area_km2 = gdf_limite_original.to_crs(epsg=3116).area.sum() / 1_000_000.0
            elif gdf_zona is not None and not gdf_zona.empty:
                # Respaldo por si gdf_limite_original no existe en este contexto
                area_km2 = gdf_zona.to_crs(epsg=3116).area.sum() / 1_000_000.0
            else:
                area_km2 = 10.0

            # --- 🌍 B. NEXO CLIMÁTICO Y SINCRONIZACIÓN CON MATRIZ HIDROLÓGICA MAESTRA ---
            lluvia_aleph, etr_aleph, esc_aleph, inf_aleph, rec_aleph = 0.0, 0.0, 0.0, 0.0, 0.0
            q_med_aleph, q_min_aleph, q_eco_aleph = 0.0, 0.0, 0.0

            # 1. Consultamos primero la Matriz Hidrológica Maestra en Supabase para el territorio exacto seleccionado
            try:
                import unicodedata, re
                def _limpiar_ascii(txt):
                    t = unicodedata.normalize('NFKD', str(txt)).encode('ascii', 'ignore').decode('utf-8').upper()
                    return re.sub(r'[^A-Z0-9]', '', t)

                df_hm = st.session_state.get('df_matriz_hidrologica', pd.DataFrame())
                if df_hm.empty:
                    with engine.connect() as conn:
                        df_hm = pd.read_sql(text("SELECT * FROM matriz_hidrologica_maestra"), conn)
                        st.session_state['df_matriz_hidrologica'] = df_hm

                if not df_hm.empty:
                    # Extraemos el código final entre paréntesis (ej. 2317-03-01-04 o 2702), ignorando (mi) o (md)
                    m_cod = re.search(r'\(([\d\-]+)\)\s*$', str(nombre_zona).strip())
                    cod_cuenca = m_cod.group(1).strip() if m_cod else ""
                    
                    # Cortamos solo en " - (" final para NO truncar nombres con (mi) o (md)
                    nom_sin_cod = re.split(r'\s*-\s*\([\d\-]+\)', str(nombre_zona))[0].replace("- NSS -", "").replace("- NSS", "")
                    nom_limpio = _limpiar_ascii(nom_sin_cod)

                    col_th = next((c for c in df_hm.columns if c.lower() in ['territorio', 'nombre', 'unidad', 'municipio', 'cuenca']), None)
                    col_kh = next((c for c in df_hm.columns if 'llave' in c.lower()), None)

                    match_h = pd.DataFrame()
                    # Prioridad 1: Código único de cuenca (Infalible para NSS1, NSS2, NSS3, SZH)
                    if cod_cuenca and col_th:
                        match_h = df_hm[df_hm[col_th].astype(str).str.contains(rf"\({re.escape(cod_cuenca)}\)", case=False, na=False, regex=True)]
                    # Prioridad 2: Nombre exacto normalizado (preservando mi/md)
                    if match_h.empty and col_th and nom_limpio:
                        serie_t = df_hm[col_th].astype(str).apply(
                            lambda x: _limpiar_ascii(re.split(r'\s*-\s*\([\d\-]+\)', str(x))[0].replace("- NSS -", "").replace("- NSS", ""))
                        )
                        cand = df_hm[serie_t == nom_limpio]
                        col_jh = next((c for c in cand.columns if c.lower() in ["jerarquia", "nivel"]), None)
                        if not cand.empty and col_jh and len(cand) > 1:
                            pat_j = "MUNICIP" if es_municipio else ("DEPARTAMENT" if es_departamento else ("REGION|SUBREG" if es_region else ("CAR|AUTORIDAD" if es_car else "")))
                            if pat_j:
                                sub_c = cand[cand[col_jh].astype(str).str.upper().str.contains(pat_j, na=False)]
                                if not sub_c.empty: cand = sub_c
                        match_h = cand
                    # Prioridad 3: Búsqueda en LLAVE_UNIVERSAL
                    if match_h.empty and col_kh and nom_limpio:
                        match_h = df_hm[df_hm[col_kh].astype(str).apply(_limpiar_ascii).str.contains(nom_limpio, na=False)]

                    if not match_h.empty:
                        r_h = match_h.iloc[0]
                        lluvia_aleph = float(r_h.get('Lluvia_mm', r_h.get('Precipitacion_mm', r_h.get('precipitacion_mm', r_h.get('ppt_mm', 0.0)))) or 0.0)
                        etr_aleph = float(r_h.get('ETR_mm', r_h.get('etr_mm', 0.0)) or 0.0)
                        esc_aleph = float(r_h.get('Escorrentia_mm', r_h.get('escorrentia_mm', 0.0)) or 0.0)
                        inf_aleph = float(r_h.get('Infiltracion_mm', r_h.get('infiltracion_mm', 0.0)) or 0.0)
                        rec_aleph = float(r_h.get('Recarga_mm', r_h.get('recarga_mm', r_h.get('recarga_real_mm', 0.0))) or 0.0)
                        q_med_aleph = float(r_h.get('Caudal_Medio_m3s', r_h.get('Q_Medio_m3s', r_h.get('caudal_medio_m3s', r_h.get('q_medio_m3s', r_h.get('Caudal_Medio', 0.0))))) or 0.0)
                        q_min_aleph = float(r_h.get('Caudal_Min_m3s', r_h.get('Q_Min_m3s', r_h.get('caudal_min_m3s', r_h.get('q_min_m3s', r_h.get('Caudal_Minimo', 0.0))))) or 0.0)
                        q_eco_aleph = float(r_h.get('Caudal_Eco_m3s', r_h.get('Q_Eco_m3s', r_h.get('caudal_eco_m3s', r_h.get('q_eco_m3s', 0.0)))) or 0.0)
            except Exception:
                pass

            # 2. Si el usuario acaba de correr el Modelo Distribuido en vivo (Pág 01) para esta misma zona, usamos esa simulación en vivo
            if lluvia_aleph <= 0:
                lluvia_aleph = float(st.session_state.get('aleph_ppt_anual', 0.0) or 0.0)
                etr_aleph = float(st.session_state.get('aleph_etr_anual', 0.0) or 0.0)
                esc_aleph = float(st.session_state.get('aleph_esc_anual', 0.0) or 0.0)
                inf_aleph = float(st.session_state.get('aleph_inf_anual', 0.0) or 0.0)
                rec_aleph = float(st.session_state.get('aleph_recarga_mm', 0.0) or 0.0)
                q_med_aleph = float(st.session_state.get('aleph_q_rio_m3s', 0.0) or 0.0)
                q_min_aleph = float(st.session_state.get('aleph_q_min_m3s', 0.0) or 0.0)
                q_eco_aleph = float(st.session_state.get('aleph_q_eco_m3s', 0.0) or 0.0)

            delta_ppt_sim = float(st.session_state.get('sim_delta_ppt', 0.0))
            delta_temp_sim = float(st.session_state.get('sim_delta_temp', 0.0))
            enso_estado = str(st.session_state.get('enso_fase', 'Neutro ⚖️'))
            factor_lluvia = 1.0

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
                # Modo sincronizado con Aleph / NOAA CPC
                factor_lluvia = 1.0 + (delta_ppt_sim / 100.0)
                if "Niño" in enso_estado:
                    factor_lluvia *= 0.70
                elif "Niña" in enso_estado:
                    factor_lluvia *= 1.20

            st.success(f"🧠 **Escenario Activo ({escenario_subt}):** Lluvia al **{factor_lluvia*100:.0f}%** | ΔTemp: **+{delta_temp_sim:.1f}°C**")
            
            # 🧠 Lógica Maestra Unificada: Si la Pág 01 o la Matriz Hidrológica Maestra tienen datos, garantizamos simetría 1:1
            if lluvia_aleph > 0:
                st.caption("🌐 **Gemelo Digital Sincronizado:** Lluvia, ETR, Recarga y Caudales heredados con precisión espacial desde el Modelo Distribuido / Matriz Maestra.")
                p_med = lluvia_aleph * factor_lluvia
                etr_med = etr_aleph * (1 + (delta_temp_sim * 0.03))
                rec_med = rec_aleph * factor_lluvia if rec_aleph > 0 else max(0.0, (p_med - etr_med) * (ki_final * kg_factor))
                inf_med = inf_aleph * factor_lluvia if inf_aleph > 0 else max(0.0, (p_med - etr_med) * ki_final)
                esc_med = esc_aleph * factor_lluvia if esc_aleph > 0 else max(0.0, (p_med - etr_med) - rec_med)
            else:
                p_med = (df_hist['p_final'].mean() * 12) * factor_lluvia
                etr_med = (df_hist['etr_mm'].mean() * 12) * (1 + (delta_temp_sim * 0.03)) 
                rec_med = max(0.0, (p_med - etr_med) * (ki_final * kg_factor))
                inf_med = max(0.0, (p_med - etr_med) * ki_final)
                esc_med = max(0.0, (p_med - etr_med) - rec_med)
            
            # Caudales Extremos y Medios (Fórmula Física Unificada: Oferta Total = Escorrentía Superficial + Recarga Base)
            segundos_anio = 31536000.0
            q_base_m3s = (rec_med * area_km2 * 1000.0) / segundos_anio
            q_fisico_m3s = ((esc_med + rec_med) * area_km2 * 1000.0) / segundos_anio
            q_medio_m3s = (q_med_aleph * factor_lluvia) if (q_med_aleph > 0 and (q_med_aleph * factor_lluvia) >= q_base_m3s) else q_fisico_m3s
            
            q_min_50a, q_eco = 0.0, 0.0
            if q_min_aleph > 0:
                q_min_50a = q_min_aleph * factor_lluvia
                q_eco = (q_eco_aleph * factor_lluvia) if q_eco_aleph > 0 else (q_medio_m3s * 0.25)
            elif analysis:
                try:
                    serie_p = df_hist.set_index('fecha')['p_final'] * factor_lluvia
                    c_dir = (esc_med - rec_med) / p_med if p_med > 0 else 0.3
                    stats = analysis.calculate_hydrological_statistics(serie_p, runoff_coeff=c_dir, area_km2=area_km2, q_base_m3s=q_base_m3s)
                    q_min_50a = stats.get("Q_Min_50a", q_base_m3s)
                    q_eco = stats.get("Q_Ecologico_Q95", q_medio_m3s * 0.25)
                except Exception:
                    q_min_50a = q_base_m3s
                    q_eco = q_medio_m3s * 0.25
            else:
                q_min_50a = q_base_m3s
                q_eco = q_medio_m3s * 0.25

            # Sincronizamos el volumen de recarga para que la Pestaña 4 (Gobernanza) use exactamente la misma oferta
            st.session_state['recarga_total_m3'] = float(rec_med * area_km2 * 1000.0)

            # --- C. VISUALIZACIÓN DE MÉTRICAS (10 COLUMNAS) ---
            st.markdown("##### 💧 Balance Hídrico y Oferta Subterránea (Simulación Activa)")
            cols = st.columns(10)
            
            def fmt(v, u=""): return f"{v:,.0f} {u}"
            
            cols[0].metric("📏 Área", f"{area_km2:,.1f} km²")
            cols[1].metric("🌧️ Lluvia", fmt(p_med, "mm/a"), delta=f"{delta_ppt_sim}%" if delta_ppt_sim!=0 else None)
            cols[2].metric("☀️ ETR", fmt(etr_med, "mm/a"))
            cols[3].metric("🌱 Infilt.", fmt(inf_med, "mm/a"))
            cols[4].metric("💧 Recarga", fmt(rec_med, "mm/a"), help="Oferta hídrica subterránea")
            cols[5].metric("🌊 Escorrentía", fmt(esc_med, "mm/a"))
            # ⚡ DFI FIX: UNIDADES DINAMICAS L/s VS m3/s
            def _fmt_q_sub(_qv):
                try:
                    _f = float(_qv)
                    if abs(_f) < 0.05:
                        _ls = _f * 1000.0
                        return f'{_ls:.1f} L/s' if abs(_ls) >= 10.0 else f'{_ls:.2f} L/s'
                    return f'{_f:.2f} m³/s'
                except Exception:
                    return '0.00 L/s'
            cols[6].metric("⚖️ Q. Medio", _fmt_q_sub(q_medio_m3s))
            cols[7].metric("📉 Q. Min 50a", _fmt_q_sub(q_min_50a), delta_color="inverse", help="Caudal mínimo (Tr=50a)")
            cols[8].metric("🐟 Q. Eco.", _fmt_q_sub(q_eco), help="Caudal ambiental (Q95)")
            cols[9].metric("📡 Ests.", len(df_puntos))
            
            # --- ❤️ BISTURÍ 2: EL LATIDO DEL RÍO (Conexión de Salida) ---
            volumen_recarga_m3_año = rec_med * area_km2 * 1000
            caudal_base_emergente_lps = (volumen_recarga_m3_año * 1000) / 31536000 # de m3/año a L/s
            
            st.info(f"💧 **El Latido del Río:** Esta recarga invisible no se queda estática; viaja lentamente por la roca durante meses. En la sequía más dura, emergerá en los nacimientos aportando **{caudal_base_emergente_lps:,.1f} Litros por segundo** al cauce. Es la sangre que mantiene vivo al ecosistema.")
            
            # 📜 EL MENSAJE DEL ARQUITECTO
            st.markdown("""
            <div style="text-align: right; padding-right: 10px;">
                <i style="color: #7f8c8d; font-size: 0.9em;">✨ <b>Instrucción del Modelo:</b> Si vas a 'Clima e Hidrología', prendes 'El Niño Severo', y regresas a Aguas Subterráneas, sentirás el 'Latido del Río'.</i>
            </div>
            """, unsafe_allow_html=True)
            
            # INYECTAR A LA MEMORIA CENTRAL PARA CALIDAD Y TOMA DE DECISIONES
            # 🛡️ BISTURÍ ANTI-BUCLES DE MEMORIA: Redondear a 2 decimales para evitar oscilaciones
            recarga_float = round(float(rec_med), 2)
            if st.session_state.get('aleph_recarga_mm') != recarga_float:
                st.session_state['aleph_recarga_mm'] = recarga_float

    st.divider()

    # ==============================================================================
    # 2. PREPARACIÓN DE DATOS ESPACIALES (CRÍTICO: Define df_mapa_stats)
    # ==============================================================================
    # Inicializamos df_mapa_stats con los metadatos básicos
    df_mapa_stats = df_puntos.copy()
    
    # Si hay datos de lluvia, enriquecemos los puntos
    if 'df_raw' in locals() and not df_raw.empty:
        try:
            # 1. Agrupar lluvia histórica por estación (Convertida a mm/año para Turc)
            grp = df_raw.groupby('id_estacion')['valor'].agg(['mean', 'std']).reset_index()
            grp.columns = ['id_estacion', 'p_media_mes', 'std_lluvia']
            grp['p_media'] = grp['p_media_mes'] * 12.0  # Escala anual (mm/año)
            
            # 2. Unir con df_mapa_stats
            df_mapa_stats['id_estacion'] = df_mapa_stats['id_estacion'].astype(str)
            grp['id_estacion'] = grp['id_estacion'].astype(str)
            df_mapa_stats = pd.merge(df_mapa_stats, grp, on='id_estacion', how='left')
            
            # 3. Calcular Balance Puntual Anual (Turc) para el mapa
            df_mapa_stats['temp'] = 28.0 - (0.006 * df_mapa_stats['altitud'])
            df_mapa_stats['L_turc'] = 300.0 + 25.0*df_mapa_stats['temp'] + 0.05*(df_mapa_stats['temp']**3)
            
            def calc_etr(row):
                if pd.isna(row['p_media']) or row['L_turc'] == 0: return 0.0
                return row['p_media'] / np.sqrt(0.9 + (row['p_media']/row['L_turc'])**2)

            df_mapa_stats['etr_media'] = df_mapa_stats.apply(calc_etr, axis=1)
            
            factor_recarga = ki_final * kg_factor
            df_mapa_stats['recarga_calc'] = np.maximum(0.0, (df_mapa_stats['p_media'] - df_mapa_stats['etr_media']) * factor_recarga)
            df_mapa_stats['escorrentia_media'] = np.maximum(0.0, df_mapa_stats['p_media'] - df_mapa_stats['etr_media'] - df_mapa_stats['recarga_calc'])
            
        except Exception as e:
            st.warning(f"Advertencia calculando mapa: {e}")

    # ==============================================================================
    # 3. PESTAÑAS DE ANÁLISIS
    # ==============================================================================
    @st.cache_data(show_spinner=False, ttl=900)
    def cargar_concesiones_subterraneas_unificadas(_rev=2):
        import unicodedata, requests, io
        _ns = lambda t: "" if pd.isna(t) else unicodedata.normalize('NFKD', str(t).lower().strip()).encode('ascii', 'ignore').decode('utf-8')
        frames = []
        try:
            q_sub = text('SELECT autoridad, expediente, estado, es_vigente, usuario, municipio, fuente, uso_principal, q_lps, q_consuntivo_lps, lon, lat, "Territorio", lote_sync FROM public.vw_sihcli_rurh_concesiones WHERE LOWER(COALESCE(tipo_recurso, \'\')) LIKE \'%subterr%\'')
            with engine.connect() as conn:
                df_s = pd.read_sql(q_sub, conn)
            if not df_s.empty:
                df_s['lon'] = pd.to_numeric(df_s['lon'], errors='coerce')
                df_s['lat'] = pd.to_numeric(df_s['lat'], errors='coerce')
                df_s = df_s.dropna(subset=['lon', 'lat'])
                df_s['Caudal_Lps'] = pd.to_numeric(df_s['q_consuntivo_lps'], errors='coerce').fillna(pd.to_numeric(df_s['q_lps'], errors='coerce').fillna(0.0))
                df_s['Autoridad'] = df_s['autoridad'].fillna('CORANTIOQUIA').astype(str).str.upper()
                df_s['Municipio'] = df_s['municipio'].fillna('No Registrado').astype(str)
                df_s['Uso_Agua'] = df_s['uso_principal'].fillna('No especificado').astype(str)
                df_s['Fuente'] = df_s['fuente'].fillna('Acuífero / Pozo').astype(str)
                df_s['Expediente'] = df_s['expediente'].fillna('').astype(str)
                df_s['Estado'] = df_s['estado'].fillna('Vigente').astype(str)
                df_s['Es_Vigente'] = df_s['es_vigente'].fillna(True).astype(bool) & (~df_s['Estado'].str.lower().str.contains('archiv|vencid|inactiv|abandon|sellad', na=False))
                df_s['Usuario'] = df_s['usuario'].fillna('Titular RURH').astype(str)
                df_s['Origen'] = 'RURH Maestro SQL (' + df_s['lote_sync'].fillna('SIRH/CAR').astype(str) + ')'
                frames.append(gpd.GeoDataFrame(df_s[['Autoridad','Expediente','Estado','Es_Vigente','Usuario','Municipio','Fuente','Uso_Agua','Caudal_Lps','Territorio','Origen','lon','lat']], geometry=gpd.points_from_xy(df_s['lon'], df_s['lat']), crs="EPSG:4326"))
        except Exception:
            pass
        try:
            r = requests.get("https://ldunpssoxvifemoyeuac.supabase.co/storage/v1/object/public/sihcli_maestros/Metabolismo_Hidrico_Antioquia_Maestro.geojson", timeout=30)
            if r.status_code == 200:
                gm = gpd.read_file(io.BytesIO(r.content))
                if not gm.empty and 'Tipo_Fuente' in gm.columns:
                    gh = gm[gm['Tipo_Fuente'].astype(str).apply(_ns).str.contains('subterr', na=False)].copy()
                    if not gh.empty:
                        gh = gh.set_crs(epsg=4326) if gh.crs is None else gh.to_crs(epsg=4326)
                        gh['lon'] = gh.geometry.centroid.x
                        gh['lat'] = gh.geometry.centroid.y
                        gh = gh[gh['lon'].between(-77.5, -73.5) & gh['lat'].between(5.0, 9.2)].copy()
                        gh['Autoridad'] = gh.get('Autoridad', 'CAR').fillna('CAR').astype(str).str.upper()
                        col_ex = next((c for c in gh.columns if 'exped' in c.lower()), None)
                        gh['Expediente'] = gh[col_ex].fillna('').astype(str) if col_ex else ''
                        if frames:
                            exps_sql = set(frames[0]['Expediente'].str.upper().str.strip()) - {''}
                            gh = gh[~gh['Expediente'].str.upper().str.strip().isin(exps_sql)]
                            auts_sql = set(frames[0]['Autoridad'].str.upper().str.strip().unique())
                            gh = gh[~gh['Autoridad'].str.upper().str.strip().isin(auts_sql)]
                        gh['Caudal_Lps'] = pd.to_numeric(gh.get('Caudal_Lps', 0.0), errors='coerce').fillna(0.0)
                        gh['Municipio'] = gh.get('Municipio', 'No Registrado').fillna('No Registrado').astype(str)
                        gh['Uso_Agua'] = gh.get('Uso_Agua', gh.get('Uso', 'No especificado')).fillna('No especificado').astype(str)
                        gh['Fuente'] = gh.get('Fuente', 'Acuífero / Pozo').fillna('Acuífero / Pozo').astype(str)
                        gh['Estado'] = gh.get('Estado', 'Activo').fillna('Activo').astype(str)
                        gh['Es_Vigente'] = ~gh['Estado'].str.lower().str.contains('archiv|vencid', na=False)
                        gh['Usuario'] = gh.get('Usuario', 'Titular Histórico').fillna('Titular Histórico').astype(str)
                        gh['Territorio'] = ''
                        gh['Origen'] = 'Complemento Subterráneo CAR'
                        frames.append(gh[['Autoridad','Expediente','Estado','Es_Vigente','Usuario','Municipio','Fuente','Uso_Agua','Caudal_Lps','Territorio','Origen','lon','lat','geometry']])
        except Exception:
            pass
        if not frames:
            return gpd.GeoDataFrame(crs="EPSG:4326")
        gall = gpd.GeoDataFrame(pd.concat(frames, ignore_index=True), geometry='geometry', crs="EPSG:4326")
        gall['municipio_norm'] = gall['Municipio'].apply(_ns)
        return gall

    def filtrar_concesiones_subt_zona(gall, glim, zona_txt, nivel_txt):
        import unicodedata
        if gall is None or gall.empty: return gpd.GeoDataFrame(crs="EPSG:4326")
        _ns = lambda t: unicodedata.normalize('NFKD', str(t or '').lower().strip()).encode('ascii', 'ignore').decode('utf-8')
        niv_u = str(nivel_txt or '').upper()
        z_norm = _ns(str(zona_txt).replace("CAR:", "").split(" - (")[0])
        if "DEPARTAMENT" in niv_u or "NACION" in niv_u or z_norm == "antioquia": return gall.copy()
        if "CAR" in niv_u or "AUTORIDAD" in niv_u:
            m = gall['Autoridad'].astype(str).apply(_ns).str.contains(z_norm, na=False)
            if m.any(): return gall[m].copy()
        if glim is not None and not glim.empty:
            try:
                gp = (glim.set_crs(epsg=4326) if glim.crs is None else glim.to_crs(epsg=4326)).copy()
                gp['geometry'] = gp.geometry.make_valid().buffer(0)
                sub = gpd.sjoin(gall, gp[['geometry']], how='inner', predicate='intersects')
                sub = sub[~sub.index.duplicated(keep='first')].drop(columns=['index_right'], errors='ignore')
                if not sub.empty: return sub
            except Exception:
                pass
        if "MUNICIP" in niv_u:
            m = gall['municipio_norm'] == z_norm
            if m.any(): return gall[m].copy()
        return gpd.GeoDataFrame(columns=gall.columns, geometry='geometry', crs="EPSG:4326")

    gdf_subt_global = cargar_concesiones_subterraneas_unificadas()
    gdf_subt_locales = filtrar_concesiones_subt_zona(gdf_subt_global, gdf_limite_original if (gdf_limite_original is not None and not gdf_limite_original.empty) else gdf_zona, nombre_zona, nivel_jerarquico)

    tab1, tab2, tab3, tab4, tab5 = st.tabs(["📈 Serie Completa", "🗺️ Mapa Contexto", "💧 Mapa Recarga", "⚖️ Gobernanza", "📥 Descargas"])

    # --- GUÍA TÉCNICA ENRIQUECIDA ---
    with st.expander("📘 Guía Técnica: Metodología, Ecuaciones e Interpretación", expanded=False):
        t1, t2, t3 = st.tabs(["🧮 Ecuaciones", "⚙️ Modelo Estocástico", "📖 Interpretación"])
        
        with t1:
            st.markdown(r"""
            #### 1. Balance Hídrico de Largo Plazo
            Se utiliza el método de **Turc Modificado** para estimar la oferta hídrica en cuencas tropicales.
            **Ecuación Fundamental:**
            $$P = ETR + E_s + R + \Delta S$$
            
            Donde:
            * **$P$ (Precipitación):** Entrada total de agua al sistema (mm/año).
            * **$ETR$ (Evapotranspiración Real):** Agua que retorna a la atmósfera por evaporación del suelo y transpiración de plantas. Se calcula en función de la Temperatura ($T$) y la Lluvia ($P$):
                $$ETR = \frac{P}{\sqrt{0.9 + (\frac{P}{L})^2}} \quad \text{donde} \quad L = 300 + 25T + 0.05T^3$$
            * **$R$ (Recarga Potencial):** Fracción del agua que se infiltra profundamente y alimenta el acuífero.
            * **$E_s$ (Escorrentía):** Flujo superficial rápido hacia los cauces.
            """)            
                        
        with t2:
            st.markdown(r"""
            #### 2. Análisis de Extremos (Caudales)
            Para la gestión del riesgo y concesiones, no basta con el promedio. Analizamos los extremos usando distribuciones de probabilidad:
            
            * **📉 Caudales Mínimos (Sequías):** Se ajustan a una distribución **Log-Normal de 2 Parámetros**.
                * **$Q_{Min}^{50a}$:** El caudal mínimo esperado una vez cada 50 años (crítico para abastecimiento).
                * **$Q_{95}$ (Ecológico):** El caudal que es superado el 95% del tiempo (garantía de sostenibilidad biótica).
            
            * **📈 Caudales Máximos (Crecientes):** Se ajustan a una distribución de **Gumbel (Valores Extremos Tipo I)**.
                * Permite estimar cotas de inundación para periodos de retorno de 2.33, 5, 10, 50 y 100 años.
            """)
            
        with t3:
            st.info("""
            **Interpretación de Resultados:**
            * **Rendimiento Hídrico ($m^3/ha-año$):** Indica cuánta agua produce cada hectárea de la cuenca. Zonas boscosas suelen tener mayor rendimiento de regulación (Recarga).
            * **Recarga vs. Escorrentía:** Una cuenca sana busca maximizar la Recarga (línea azul oscura en la gráfica) y moderar la Escorrentía superficial, reduciendo el riesgo de erosión e inundaciones.
            """)

    # --- TAB 1: SERIE TEMPORAL DETALLADA ---
    with tab1:
        if not df_res.empty:
            # 1. Agrupar promedio regional (Mes a Mes)
            df_avg = df_res.groupby(['fecha', 'tipo'])[[
                'p_final', 'etr_mm', 'infiltracion_mm', 'recarga_mm', 
                'escorrentia_mm', 'yhat_upper', 'yhat_lower'
            ]].mean().reset_index().sort_values('fecha')

            # 2. Cálculo de Rendimiento Hídrico (m³/ha)
            # Factor 10: 1 mm = 10 m3/ha
            # .clip(lower=0) asegura que no haya rendimientos negativos (físicamente imposibles)
            df_avg['rendimiento_m3ha'] = ((df_avg['escorrentia_mm'] + df_avg['recarga_mm']) * 10).clip(lower=0)

            # 3. Gráfica Multivariable
            fig = go.Figure()
            df_hist = df_avg[df_avg['tipo'] == 'Histórico']
            df_fut = df_avg[df_avg['tipo'] == 'Proyección']
            
            # --- Variables de Entrada/Salida ---
            fig.add_trace(go.Scatter(x=df_hist['fecha'], y=df_hist['p_final'], name='🌧️ Lluvia Histórica', line=dict(color='#95a5a6', width=1), visible='legendonly'))
            fig.add_trace(go.Scatter(x=df_hist['fecha'], y=df_hist['etr_mm'], name='☀️ ETR', line=dict(color='#e67e22', width=1, dash='dot')))
            
            # --- Variables del Suelo ---
            fig.add_trace(go.Scatter(x=df_hist['fecha'], y=df_hist['infiltracion_mm'], name='🌱 Infiltración Pot.', line=dict(color='#2ecc71', width=1.5)))
            fig.add_trace(go.Scatter(x=df_hist['fecha'], y=df_hist['escorrentia_mm'], name='🌊 Escorrentía', line=dict(color='#27ae60', width=1.5)))
            
            # --- Variables Objetivo (Recarga) ---
            # Recarga Real (Histórica)
            fig.add_trace(go.Scatter(x=df_hist['fecha'], y=df_hist['recarga_mm'], name='💧 Recarga Real', line=dict(color='#2980b9', width=3), fill='tozeroy'))
            
            # PROYECCIONES (Futuro)
            if not df_fut.empty:
                # Lluvia Proyectada (Nueva)
                fig.add_trace(go.Scatter(x=df_fut['fecha'], y=df_fut['p_final'], name='🌧️ Lluvia Proyectada', line=dict(color='#bdc3c7', width=1, dash='dot')))
                
                # Recarga Proyectada
                fig.add_trace(go.Scatter(x=df_fut['fecha'], y=df_fut['recarga_mm'], name='🔮 Recarga Proy.', line=dict(color='#00d2d3', width=2, dash='dot')))
                
                # Incertidumbre
                fig.add_trace(go.Scatter(x=df_fut['fecha'], y=df_fut['yhat_upper'], showlegend=False, line=dict(width=0), hoverinfo='skip'))
                fig.add_trace(go.Scatter(x=df_fut['fecha'], y=df_fut['yhat_lower'], name='Incertidumbre', fill='tonexty', line=dict(width=0), fillcolor='rgba(0,210,211,0.1)', hoverinfo='skip'))

            # --- Eje Secundario: Rendimiento Hídrico ---
            fig.add_trace(go.Scatter(
                x=df_hist['fecha'], y=df_hist['rendimiento_m3ha'], 
                name='🚜 Rendimiento (m³/ha)', 
                line=dict(color='#8e44ad', width=1),
                yaxis='y2', opacity=0.3
            ))

            # Layout con doble eje
            fig.update_layout(
                title=f"Dinámica Hidrológica Completa: {nombre_zona}",
                height=550, 
                hovermode="x unified",
                legend=dict(orientation="h", y=1.1),
                yaxis=dict(title="Lámina de Agua (mm/mes)"),
                yaxis2=dict(title="Rendimiento (m³/ha)", overlaying='y', side='right', showgrid=False)
            )
            st.plotly_chart(fig, width="stretch")
            
            with st.expander("📅 Ver Tabla de Datos Completa"):
                st.dataframe(df_avg, width="stretch")
        else:
            st.info("Sin datos suficientes para el balance.")


    # =========================================================================
    # --- TAB 2: MAPA DE CONTEXTO ---
    # =========================================================================
    with tab2:
        c_ctx1, c_ctx2, c_ctx3, c_ctx4 = st.columns([1.1, 1.4, 1.2, 1.1])
        with c_ctx1:
            if st.button("🔄 Recargar Mapa Contexto", key="btn_ctx_uniq"): st.rerun()
        with c_ctx2:
            mostrar_pozos_ctx = st.checkbox("💧 Concesiones Subterráneas (Pozos)", value=True, key="chk_pozos_ctx")
        with c_ctx3:
            solo_vig_ctx = st.checkbox("✅ Solo vigentes", value=True, key="chk_vig_ctx")
        gdf_pozos_map = gdf_subt_locales.copy()
        if solo_vig_ctx and not gdf_pozos_map.empty and 'Es_Vigente' in gdf_pozos_map.columns:
            gdf_pozos_map = gdf_pozos_map[gdf_pozos_map['Es_Vigente'] == True].copy()
        with c_ctx4:
            q_subt_ctx = float(gdf_pozos_map['Caudal_Lps'].sum()) if not gdf_pozos_map.empty else 0.0
            st.metric("Pozos en zona", f"{len(gdf_pozos_map):,}", f"{q_subt_ctx:,.1f} L/s")
        
        try:
            pad = 0.02
            if gdf_limite_original is not None and not gdf_limite_original.empty:
                gdf_lim_4326 = gdf_limite_original.to_crs(epsg=4326)
                min_lon, min_lat, max_lon, max_lat = gdf_lim_4326.total_bounds
            else:
                df_p_ok = df_puntos[
                    df_puntos['latitud'].between(-5, 15) & df_puntos['longitud'].between(-82, -66)
                ]
                if not df_p_ok.empty:
                    min_lat, max_lat = df_p_ok['latitud'].min(), df_p_ok['latitud'].max()
                    min_lon, max_lon = df_p_ok['longitud'].min(), df_p_ok['longitud'].max()
                else:
                    min_lat, max_lat, min_lon, max_lon = 6.15, 6.35, -75.65, -75.45

            span = max(max_lat - min_lat, max_lon - min_lon)
            if span < 0.02: zoom_calc = 15
            elif span < 0.08: zoom_calc = 13
            elif span < 0.25: zoom_calc = 11
            elif span < 1.0: zoom_calc = 9
            else: zoom_calc = 8

            m = folium.Map(
                location=[(min_lat + max_lat) / 2, (min_lon + max_lon) / 2],
                zoom_start=zoom_calc,
                tiles="OpenStreetMap"
            )

            # Dibujar el polígono exacto del territorio (Barrio / Vereda / Municipio / Cuenca)
            if gdf_limite_original is not None and not gdf_limite_original.empty:
                folium.GeoJson(
                    gdf_limite_original.to_crs(epsg=4326),
                    name=f"Límite: {nombre_zona}",
                    style_function=lambda x: {
                        'fillColor': '#e74c3c',
                        'color': '#c0392b',
                        'weight': 3,
                        'fillOpacity': 0.12
                    }
                ).add_to(m)

            st.markdown("<style>.leaflet-tooltip {white-space: normal !important; max-width: 300px;}</style>", unsafe_allow_html=True)

            # --- 1. CAPAS HIDROGEOLÓGICAS (VECTOR CON COLORES Y HOVER) ---
            hidro_legend_items = []
            if hasattr(hydrogeo_utils, 'cargar_capas_gis_optimizadas'):
                try:
                    layers = hydrogeo_utils.cargar_capas_gis_optimizadas(engine, [min_lon-pad, min_lat-pad, max_lon+pad, max_lat+pad])
                    
                    if 'hidro' in layers and layers['hidro'] is not None and not layers['hidro'].empty:
                        gdf_hidro = layers['hidro']
                        cols_tooltip = [c for c in gdf_hidro.columns if c.lower() not in ['geometry', 'geom', 'shape', 'id', 'objectid', 'index']][:4]
                        col_hidro_lbl = cols_tooltip[0] if cols_tooltip else next((c for c in gdf_hidro.columns if c.lower() not in ['geometry', 'geom']), None)
                        
                        import hashlib
                        def _color_hidro_val(val_txt):
                            return '#' + hashlib.md5(str(val_txt or 'default').encode()).hexdigest()[:6]

                        def obtener_color_unico(feature, _col=col_hidro_lbl):
                            props = feature.get('properties', {})
                            if _col and _col in props:
                                val = props.get(_col)
                            else:
                                vals = list(props.values())
                                val = vals[0] if vals else 'default'
                            return _color_hidro_val(val)

                        if col_hidro_lbl and col_hidro_lbl in gdf_hidro.columns:
                            seen_h = set()
                            for v_raw in gdf_hidro[col_hidro_lbl].dropna().astype(str):
                                v_clean = v_raw.strip()
                                if v_clean and v_clean not in seen_h:
                                    seen_h.add(v_clean)
                                    hidro_legend_items.append((v_clean, _color_hidro_val(v_clean)))

                        folium.GeoJson(
                            gdf_hidro, 
                            name="Hidrogeología", 
                            style_function=lambda feature: {
                                'fillColor': obtener_color_unico(feature), 
                                'color': '#2c3e50', 
                                'weight': 1, 
                                'fillOpacity': 0.5
                            },
                            tooltip=folium.GeoJsonTooltip(fields=cols_tooltip) if cols_tooltip else None
                        ).add_to(m)
                except Exception as e:
                    pass

            # --- 2. CAPA DE COBERTURAS (VECTORIAL CON HOVER INTERACTIVO) ---
            if land_cover and ruta_temporal and os.path.exists(ruta_temporal) and gdf_cobertura_obj is not None:
                try:
                    gdf_cob_vec = land_cover.obtener_vector_coberturas_ligero(gdf_cobertura_obj, ruta_temporal, max_dim=180)
                    if gdf_cob_vec is not None and not gdf_cob_vec.empty:
                        folium.GeoJson(
                            gdf_cob_vec,
                            name="Coberturas (Hover)",
                            style_function=lambda feature: {
                                'fillColor': feature['properties'].get('Color', '#808080'),
                                'color': 'none',
                                'weight': 0,
                                'fillOpacity': 0.65
                            },
                            tooltip=folium.GeoJsonTooltip(
                                fields=['Cobertura'],
                                aliases=['🌿 Cobertura:'],
                                localize=True
                            )
                        ).add_to(m)
                    else:
                        img_cob, bounds_cob = land_cover.obtener_imagen_folium_coberturas(gdf_cobertura_obj, ruta_temporal)
                        if img_cob is not None:
                            folium.raster_layers.ImageOverlay(img_cob, bounds_cob, opacity=0.6, name="Coberturas").add_to(m)
                except Exception as e:
                    st.warning(f"No se pudo cargar la capa de coberturas en el mapa: {e}")

            # --- 3. LEYENDA CARTOGRÁFICA INTEGRAL Y DINÁMICA (FIJA Y COLAPSABLE) ---
            from branca.element import Template, MacroElement
            import html as _html

            _COL_AUT_LEG = {
                'AMVA': ('#9333ea', 'AMVA'),
                'CORANTIOQUIA': ('#0284c7', 'Corantioquia'),
                'CORPOURABA': ('#ea580c', 'Corpourabá'),
                'CORNARE': ('#16a34a', 'Cornare'),
                'ANLA': ('#dc2626', 'ANLA'),
            }
            _pozos_leg_rows = ""
            if mostrar_pozos_ctx and gdf_pozos_map is not None and not gdf_pozos_map.empty and 'Autoridad' in gdf_pozos_map.columns:
                _vc_aut = gdf_pozos_map['Autoridad'].astype(str).str.upper().str.strip().value_counts()
                for _aut_k, _aut_n in _vc_aut.items():
                    _c_hex, _c_lbl = _COL_AUT_LEG.get(_aut_k, ('#0f766e', _aut_k.title()))
                    _pozos_leg_rows += (
                        f"<div style='display:flex;align-items:center;gap:6px;margin:2px 0;'>"
                        f"<span style='background:{_c_hex};border:1px solid #fff;box-shadow:0 0 0 1px #475569;border-radius:50%;width:10px;height:10px;display:inline-block;flex-shrink:0;'></span>"
                        f"<span>{_html.escape(_c_lbl)} <b>({_aut_n:,})</b></span></div>"
                    )
            else:
                _pozos_leg_rows = "<div style='color:#64748b;font-style:italic;'>Sin pozos activos en vista</div>"

            _hidro_leg_rows = ""
            if hidro_legend_items:
                for _h_lbl, _h_col in hidro_legend_items[:8]:
                    _short_h = _h_lbl if len(_h_lbl) <= 28 else _h_lbl[:26] + "…"
                    _hidro_leg_rows += (
                        f"<div style='display:flex;align-items:center;gap:6px;margin:2px 0;' title='{_html.escape(_h_lbl)}'>"
                        f"<span style='background:{_h_col};border:1px solid #334155;width:12px;height:10px;display:inline-block;opacity:0.75;flex-shrink:0;'></span>"
                        f"<span style='white-space:nowrap;overflow:hidden;text-overflow:ellipsis;'>{_html.escape(_short_h)}</span></div>"
                    )
                if len(hidro_legend_items) > 8:
                    _hidro_leg_rows += f"<div style='color:#64748b;font-size:10px;margin-top:2px;'>+{len(hidro_legend_items)-8} unidades más (ver hover)</div>"

            _hidro_sec = (
                f"<hr style='margin:6px 0;border:none;border-top:1px solid #cbd5e1;'>"
                f"<div style='font-weight:700;color:#0f172a;margin-bottom:2px;'>Hidrogeología (unidades)</div>"
                f"{_hidro_leg_rows}"
            ) if _hidro_leg_rows else ""

            _zona_esc = _html.escape(str(nombre_zona))
            _n_est_leg = int(df_mapa_stats[['latitud', 'longitud']].dropna().shape[0]) if 'df_mapa_stats' in locals() and not df_mapa_stats.empty else 0

            leyenda_body = f"""
            <div style="position: fixed; top: 12px; left: 54px; width: 230px; max-height: 420px; overflow-y: auto;
                background: rgba(255,255,255,0.94); backdrop-filter: blur(4px); z-index: 99999; font-family: system-ui, -apple-system, sans-serif;
                font-size: 11px; line-height: 1.35; color: #1e293b; border: 1.5px solid #94a3b8;
                padding: 8px 10px; border-radius: 7px; box-shadow: 0 4px 12px rgba(15,23,42,0.22); pointer-events: auto;">
                <details open>
                    <summary style="cursor:pointer;font-weight:800;font-size:12px;color:#0f172a;outline:none;margin-bottom:4px;">🗺️ Leyenda Cartográfica</summary>
                    <div style="display:flex;align-items:center;gap:6px;margin:3px 0;">
                        <span style="background:rgba(231,76,60,0.18);border:2px solid #c0392b;width:12px;height:10px;display:inline-block;flex-shrink:0;"></span>
                        <span>Límite: <b>{_zona_esc}</b></span>
                    </div>
                    <div style="display:flex;align-items:center;gap:6px;margin:3px 0;">
                        <span style="background:#2563eb;border-radius:50%;width:9px;height:9px;display:inline-block;flex-shrink:0;margin-left:1px;"></span>
                        <span>Estaciones control <b>({_n_est_leg})</b></span>
                    </div>
                    <hr style="margin:6px 0;border:none;border-top:1px solid #cbd5e1;">
                    <div style="font-weight:700;color:#0f172a;margin-bottom:2px;">🚰 Pozos Subterráneos</div>
                    {_pozos_leg_rows}
                    {_hidro_sec}
                    <hr style="margin:6px 0;border:none;border-top:1px solid #cbd5e1;">
                    <div style="font-weight:700;color:#0f172a;margin-bottom:2px;">🌿 Coberturas 2026</div>
                    <div style="display:grid;grid-template-columns:1fr 1fr;gap:2px 6px;">
                        <div><span style="background:#228B22;width:10px;height:10px;display:inline-block;margin-right:4px;vertical-align:middle;"></span>Bosque</div>
                        <div><span style="background:#9ACD32;width:10px;height:10px;display:inline-block;margin-right:4px;vertical-align:middle;"></span>Arbustiva</div>
                        <div><span style="background:#F4A460;width:10px;height:10px;display:inline-block;margin-right:4px;vertical-align:middle;"></span>Pastos</div>
                        <div><span style="background:#006400;width:10px;height:10px;display:inline-block;margin-right:4px;vertical-align:middle;"></span>Cultivos</div>
                        <div><span style="background:#A9A9A9;width:10px;height:10px;display:inline-block;margin-right:4px;vertical-align:middle;"></span>Urbano</div>
                        <div><span style="background:#8B4513;width:10px;height:10px;display:inline-block;margin-right:4px;vertical-align:middle;"></span>S. Desnudo</div>
                        <div style="grid-column:span 2;"><span style="background:#0000FF;width:10px;height:10px;display:inline-block;margin-right:4px;vertical-align:middle;"></span>Agua / Humedal</div>
                    </div>
                </details>
            </div>
            """
            m.get_root().html.add_child(folium.Element(leyenda_body))
            
            # Marcadores Estaciones
            fg = folium.FeatureGroup(name="Estaciones", show=True)
            for _, r in df_mapa_stats.iterrows():
                if pd.notnull(r.get('latitud')) and pd.notnull(r.get('longitud')):
                    p_val = r.get('p_media', 0)
                    r_val = r.get('recarga_calc', 0)
                    
                    html = f"""
                    <b>{r.get('nombre')}</b><br>
                    ID: {r.get('id_estacion')}<br>
                    🌧️ Lluvia: {p_val:,.0f} mm<br>
                    💧 Recarga: {r_val:,.0f} mm
                    """
                    folium.Marker(
                        [r['latitud'], r['longitud']], 
                        popup=folium.Popup(html, max_width=200),
                        icon=folium.Icon(color='blue', icon='tint')
                    ).add_to(fg)
            
            fg.add_to(m)
            if mostrar_pozos_ctx and gdf_pozos_map is not None and not gdf_pozos_map.empty:
                fg_p = folium.FeatureGroup(name=f"💧 Concesiones Subterráneas ({len(gdf_pozos_map):,})", show=True)
                dest_p = plugins.MarkerCluster(name="Pozos").add_to(fg_p) if len(gdf_pozos_map) > 150 else fg_p
                COL_A = {'CORANTIOQUIA':'#0284c7','CORNARE':'#16a34a','CORPOURABA':'#ea580c','AMVA':'#9333ea','ANLA':'#dc2626'}
                for _, rp in gdf_pozos_map.iterrows():
                    la, lo = rp.get('lat'), rp.get('lon')
                    if pd.notnull(la) and pd.notnull(lo):
                        qp = float(rp.get('Caudal_Lps', 0.0) or 0.0)
                        ap = str(rp.get('Autoridad', 'CAR')).upper()
                        rad = float(np.clip(4.5 + np.log1p(max(0.0, qp)) * 2.2, 5.0, 14.0))
                        pop = f"<div style='font-size:12px;'><b>💧 Concesión Subterránea</b><br><b>Autoridad:</b> {ap}<br><b>Exp:</b> {rp.get('Expediente') or 'S/D'}<br><b>Caudal:</b> {qp:,.2f} L/s<br><b>Uso:</b> {rp.get('Uso_Agua','')}<br><b>Fuente:</b> {rp.get('Fuente','')}<br><b>Mpio:</b> {rp.get('Municipio','')}<br><b>Estado:</b> {rp.get('Estado','')}<br><small>{rp.get('Origen','')}</small></div>"
                        folium.CircleMarker([float(la), float(lo)], radius=rad, color='#fff', weight=1.2, fill=True, fill_color=COL_A.get(ap, '#0f766e'), fill_opacity=0.88, tooltip=f"💧 {ap} · {qp:,.2f} L/s ({rp.get('Uso_Agua','')})", popup=folium.Popup(pop, max_width=270)).add_to(dest_p)
                fg_p.add_to(m)
            folium.LayerControl().add_to(m)
            
            # 🚀 ADD: Botón de Pantalla Completa (Fullscreen)
            from folium import plugins
            plugins.Fullscreen(position='topright', title='Pantalla Completa', title_cancel='Salir de Pantalla Completa').add_to(m)
            
            
            html_ctx = m._repr_html_()
            if hasattr(st, "iframe"):
                st.iframe(html_ctx, height=650)
            else:
                components.html(html_ctx, height=650)
            
        except Exception as e:
            st.error(f"Error renderizando mapa de contexto: {e}")

    # =========================================================================
    # --- TAB 3: MAPA DE RECARGA (SUPERFICIE CONTINUA Y SEGURA) ---
    # =========================================================================
    with tab3:
        cr1, cr2, cr3, cr4 = st.columns([1.2, 1.4, 1.0, 1.0])
        with cr1:
            if st.button("🔄 Renderizar / Actualizar Mapa de Recarga", key="btn_rec_uniq"): st.rerun()
        with cr2:
            mostrar_pozos_rec = st.checkbox("🚰 Red de Pozos (Subterráneas)", value=True, key="chk_pozos_recarga")
        with cr3:
            solo_vig_rec = st.checkbox("✅ Solo vigentes", value=True, key="chk_pozos_vig_recarga")
        st.markdown("##### 💧 Distribución Espacial de la Oferta Subterránea")

        # Preparar red de pozos filtrada al territorio exacto para superponerla sobre la superficie de recarga
        gdf_pozos_rec = gpd.GeoDataFrame()
        if mostrar_pozos_rec:
            try:
                _gp_all = cargar_concesiones_subterraneas_unificadas()
                if _gp_all is not None and not _gp_all.empty:
                    _gp_all = _gp_all.copy()
                    if solo_vig_rec and 'Es_Vigente' in _gp_all.columns:
                        _gp_all = _gp_all[_gp_all['Es_Vigente'] == True]
                    _lim_r = gdf_limite_original if (gdf_limite_original is not None and not gdf_limite_original.empty) else gdf_zona
                    if _lim_r is not None and not _lim_r.empty and not _gp_all.empty:
                        _lim_4326 = (_lim_r.set_crs(epsg=4326) if _lim_r.crs is None else _lim_r.to_crs(epsg=4326)).copy()
                        if _gp_all.crs is None:
                            _gp_all = _gp_all.set_crs(epsg=4326)
                        elif _gp_all.crs.to_epsg() != 4326:
                            _gp_all = _gp_all.to_crs(epsg=4326)
                        try:
                            gdf_pozos_rec = gpd.sjoin(_gp_all, _lim_4326[['geometry']], how='inner', predicate='within').drop(columns=['index_right'], errors='ignore')
                        except Exception:
                            _u = _lim_4326.unary_union
                            gdf_pozos_rec = _gp_all[_gp_all.geometry.within(_u)].copy()
                    else:
                        gdf_pozos_rec = _gp_all
            except Exception:
                gdf_pozos_rec = gpd.GeoDataFrame()
        with cr4:
            if mostrar_pozos_rec:
                _n_pr = len(gdf_pozos_rec)
                _q_pr = float(gdf_pozos_rec['Caudal_Lps'].sum()) if (_n_pr > 0 and 'Caudal_Lps' in gdf_pozos_rec.columns) else 0.0
                st.metric("Pozos en zona", f"{_n_pr:,}", f"{_q_pr:,.1f} L/s")


        def _agregar_leyenda_pozos_recarga(m_dest, gdf_p, n_est=0):
            from branca.element import Template, MacroElement
            import html as _html
            _COL_AUT_REC = {
                'AMVA': ('#9333ea', 'AMVA'),
                'CORANTIOQUIA': ('#0284c7', 'Corantioquia'),
                'CORPOURABA': ('#ea580c', 'Corpourabá'),
                'CORNARE': ('#16a34a', 'Cornare'),
                'ANLA': ('#dc2626', 'ANLA'),
            }
            _rows_html = ""
            if mostrar_pozos_rec and gdf_p is not None and not gdf_p.empty and 'Autoridad' in gdf_p.columns:
                _vc = gdf_p['Autoridad'].astype(str).str.upper().str.strip().value_counts()
                for _ak, _an in _vc.items():
                    _chex, _clbl = _COL_AUT_REC.get(_ak, ('#0f766e', _ak.title()))
                    _rows_html += (
                        f"<div style='display:flex;align-items:center;gap:6px;margin:2px 0;'>"
                        f"<span style='background:{_chex};border:1px solid #fff;box-shadow:0 0 0 1px #475569;border-radius:50%;width:10px;height:10px;display:inline-block;flex-shrink:0;'></span>"
                        f"<span>{_html.escape(_clbl)} <b>({_an:,})</b></span></div>"
                    )
            else:
                _rows_html = "<div style='color:#64748b;font-style:italic;'>Sin pozos activos en vista</div>"

            _est_row = (
                f"<div style='display:flex;align-items:center;gap:6px;margin:3px 0;'>"
                f"<span style='background:#e74c3c;border:1px solid #000;border-radius:50%;width:9px;height:9px;display:inline-block;flex-shrink:0;margin-left:1px;'></span>"
                f"<span>Estaciones control <b>({int(n_est)})</b></span></div>"
            ) if n_est > 0 else ""

            _zona_e = _html.escape(str(nombre_zona))
            _rec_grad = (
                "<hr style='margin:6px 0;border:none;border-top:1px solid #cbd5e1;'>"
                "<div style='font-weight:700;color:#0f172a;margin-bottom:2px;'>💧 Recarga Potencial</div>"
                "<div style='height:8px;border-radius:3px;background:linear-gradient(90deg,#ffffcc,#a1dab4,#41b6c4,#2c7fb8,#253494);border:1px solid #94a3b8;margin:3px 0;'></div>"
                "<div style='display:flex;justify-content:space-between;font-size:10px;color:#475569;'><span>Baja</span><span>Media</span><span>Alta</span></div>"
            ) if n_est >= 3 else ""

            _body = f"""
            <div style="position: fixed; top: 12px; left: 54px; width: 220px; max-height: 360px; overflow-y: auto;
                background: rgba(255,255,255,0.94); backdrop-filter: blur(4px); z-index: 99999; font-family: system-ui, -apple-system, sans-serif;
                font-size: 11px; line-height: 1.35; color: #1e293b; border: 1.5px solid #94a3b8;
                padding: 8px 10px; border-radius: 7px; box-shadow: 0 4px 12px rgba(15,23,42,0.22); pointer-events: auto;">
                <details open>
                    <summary style="cursor:pointer;font-weight:800;font-size:12px;color:#0f172a;outline:none;margin-bottom:4px;">🗺️ Leyenda · Oferta y Pozos</summary>
                    <div style="display:flex;align-items:center;gap:6px;margin:3px 0;">
                        <span style="background:transparent;border:2px dashed #2c3e50;width:12px;height:10px;display:inline-block;flex-shrink:0;"></span>
                        <span>Límite: <b>{_zona_e}</b></span>
                    </div>
                    {_est_row}
                    <hr style="margin:6px 0;border:none;border-top:1px solid #cbd5e1;">
                    <div style="font-weight:700;color:#0f172a;margin-bottom:2px;">🚰 Pozos Subterráneos</div>
                    {_rows_html}
                    {_rec_grad}
                </details>
            </div>
            """
            m_dest.get_root().html.add_child(folium.Element(_body))

        def _dibujar_pozos_en_mapa_recarga(m_dest, gdf_p):
            if gdf_p is None or gdf_p.empty:
                return
            from folium.plugins import MarkerCluster
            fg_p = folium.FeatureGroup(name=f"🚰 Red de Pozos Subterráneos ({len(gdf_p):,})", show=True)
            cont_p = MarkerCluster(name="Pozos (Agrupados)").add_to(fg_p) if len(gdf_p) > 80 else fg_p
            col_aut_map = {
                'AMVA': '#9333ea',
                'CORPOURABA': '#ea580c',
                'CORANTIOQUIA': '#0284c7',
                'CORNARE': '#16a34a',
            }
            for _, rw in gdf_p.iterrows():
                try:
                    la = float(rw['lat']) if ('lat' in rw and pd.notna(rw['lat'])) else float(rw.geometry.y)
                    lo = float(rw['lon']) if ('lon' in rw and pd.notna(rw['lon'])) else float(rw.geometry.x)
                except Exception:
                    continue
                aut = str(rw.get('Autoridad', 'CAR')).upper().strip()
                c_hex = col_aut_map.get(aut, '#0f766e')
                q_v = float(rw.get('Caudal_Lps', 0) or 0)
                rad = min(9.0, max(4.0, 4.0 + (q_v ** 0.35))) if q_v > 0 else 4.0
                pop_html = (
                    f"<div style='font-family:sans-serif;font-size:12px;min-width:190px;'>"
                    f"<b>🚰 Captación Subterránea</b><br>"
                    f"<b>Autoridad:</b> {aut}<br>"
                    f"<b>Expediente:</b> {rw.get('Expediente', 'N/D')}<br>"
                    f"<b>Caudal:</b> {q_v:,.2f} L/s<br>"
                    f"<b>Uso:</b> {rw.get('Uso_Agua', 'N/D')}<br>"
                    f"<b>Fuente:</b> {rw.get('Fuente', 'N/D')}<br>"
                    f"<b>Municipio:</b> {rw.get('Municipio', 'N/D')}<br>"
                    f"<b>Estado:</b> {rw.get('Estado', 'N/D')}</div>"
                )
                folium.CircleMarker(
                    location=[la, lo],
                    radius=rad,
                    color="#ffffff",
                    weight=1.2,
                    fill=True,
                    fill_color=c_hex,
                    fill_opacity=0.90,
                    popup=folium.Popup(pop_html, max_width=280),
                    tooltip=f"{aut} · {rw.get('Fuente', 'Pozo')} ({q_v:,.2f} L/s)"
                ).add_to(cont_p)
            fg_p.add_to(m_dest)
        
        if 'df_mapa_stats' not in locals() or df_mapa_stats.empty or 'recarga_calc' not in df_mapa_stats.columns:
            st.warning("⚠️ No hay datos suficientes para generar el mapa. Verifica las estaciones.")
        else:
            df_valid = df_mapa_stats.dropna(subset=['latitud', 'longitud', 'recarga_calc']).copy()
            
            if len(df_valid) < 3:
                st.warning(f"⚠️ **Faltan Puntos de Control:** Se encontraron {len(df_valid)} estación(es) válida(s). Para generar la interpolación se requieren mínimo 3 estaciones.")
                st.info("💡 **Solución:** Aumenta el 'Radio de Búsqueda (Buffer)' en el panel lateral.")
                
                # Fallback: Solo puntos
                if len(df_valid) > 0:
                    c_lat, c_lon = df_valid['latitud'].mean(), df_valid['longitud'].mean()
                    m_recarga_fallback = folium.Map(location=[c_lat, c_lon], zoom_start=10, tiles='openstreetmap')

                    if gdf_zona is not None and not gdf_zona.empty:
                        folium.GeoJson(
                            gdf_zona.to_crs(epsg=4326),
                            style_function=lambda x: {'fillColor': 'none', 'color': '#2c3e50', 'weight': 3, 'dashArray': '5, 5'}
                        ).add_to(m_recarga_fallback)

                    for idx, row in df_valid.iterrows():
                        folium.CircleMarker(
                            location=[row['latitud'], row['longitud']], radius=8, color="black", weight=1, fill=True, fill_color="#3498db", fill_opacity=0.8,
                            popup=f"<b>Estación:</b> {row['nombre']}<br><b>Recarga:</b> {row['recarga_calc']:.1f} mm/año"
                        ).add_to(m_recarga_fallback)

                    
                    if mostrar_pozos_rec and not gdf_pozos_rec.empty:
                        _dibujar_pozos_en_mapa_recarga(m_recarga_fallback, gdf_pozos_rec)
                    _agregar_leyenda_pozos_recarga(m_recarga_fallback, gdf_pozos_rec, n_est=len(df_valid))
                    folium.LayerControl().add_to(m_recarga_fallback)
                    html_fb = m_recarga_fallback._repr_html_()
                    if hasattr(st, "iframe"):
                        st.iframe(html_fb, height=550)
                    else:
                        components.html(html_fb, height=550)
            else:
                with st.spinner("Calculando superficie de recarga (PNG Base64)..."):
                    try:
                        c_lat, c_lon = df_valid['latitud'].mean(), df_valid['longitud'].mean()
                        m_recarga = folium.Map(location=[c_lat, c_lon], zoom_start=10, tiles='openstreetmap')

                        # Dibujar el Límite EXACTO de la Cuenca
                        if gdf_limite_original is not None and not gdf_limite_original.empty:
                            folium.GeoJson(
                                gdf_limite_original.to_crs(epsg=4326),
                                name="Límite de Análisis",
                                style_function=lambda x: {'fillColor': 'none', 'color': '#2c3e50', 'weight': 3, 'dashArray': '5, 5'}
                            ).add_to(m_recarga)

                        # Interpolación Matemática
                        import numpy as np
                        from scipy.interpolate import griddata
                        import matplotlib.cm as cm
                        from matplotlib.colors import Normalize
                        
                        margen = 0.1
                        min_lon, max_lon = df_valid['longitud'].min() - margen, df_valid['longitud'].max() + margen
                        min_lat, max_lat = df_valid['latitud'].min() - margen, df_valid['latitud'].max() + margen
                        
                        grid_lon, grid_lat = np.mgrid[min_lon:max_lon:100j, min_lat:max_lat:100j]
                        puntos = df_valid[['longitud', 'latitud']].values
                        valores = df_valid['recarga_calc'].values
                        
                        try:
                            grid_z = griddata(puntos, valores, (grid_lon, grid_lat), method='cubic')
                        except:
                            grid_z = griddata(puntos, valores, (grid_lon, grid_lat), method='linear')
                            
                        grid_z = np.nan_to_num(grid_z, nan=np.nanmean(valores))

                        # 🚀 FIX 3: Traducción de Matriz a Imagen PNG Codificada (Base64)
                        grid_z_img = np.flipud(grid_z.T)

                        vmin_r = float(np.nanmin(valores))
                        vmax_r = float(np.nanmax(valores))
                        if abs(vmax_r - vmin_r) < 1e-3:
                            vmax_r = vmin_r + 1.0

                        norm = Normalize(vmin=vmin_r, vmax=vmax_r)
                        cmap = cm.get_cmap('YlGnBu')
                        rgba_img = cmap(norm(grid_z_img))
                        colored_grid_uint8 = (rgba_img * 255).astype(np.uint8)

                        from PIL import Image
                        import base64
                        from io import BytesIO

                        img_pil = Image.fromarray(colored_grid_uint8, mode='RGBA')
                        buffered = BytesIO()
                        img_pil.save(buffered, format="PNG")
                        img_base64 = base64.b64encode(buffered.getvalue()).decode()
                        url_imagen_segura = f"data:image/png;base64,{img_base64}"

                        folium.raster_layers.ImageOverlay(
                            image=url_imagen_segura,
                            bounds=[[min_lat, min_lon], [max_lat, max_lon]],
                            opacity=0.65,
                            name="Superficie de Recarga Continua"
                        ).add_to(m_recarga)

                        # Estaciones (capa controlable)
                        fg_est_rec = folium.FeatureGroup(name=f"🔴 Estaciones de Control ({len(df_valid)})", show=True)
                        for idx, row in df_valid.iterrows():
                            folium.CircleMarker(
                                location=[row['latitud'], row['longitud']], radius=5, color="black", weight=1, fill=True, fill_color="#e74c3c", fill_opacity=1,
                                popup=f"<b>Estación:</b> {row['nombre']}<br><b>Recarga:</b> {row['recarga_calc']:.1f} mm/año"
                            ).add_to(fg_est_rec)
                        fg_est_rec.add_to(m_recarga)

                        # Red de Pozos Subterráneos sobre la superficie de recarga
                        if mostrar_pozos_rec and not gdf_pozos_rec.empty:
                            _dibujar_pozos_en_mapa_recarga(m_recarga, gdf_pozos_rec)

                        _agregar_leyenda_pozos_recarga(m_recarga, gdf_pozos_rec, n_est=len(df_valid))
                        folium.LayerControl().add_to(m_recarga)

                        # 🚀 ADD: Leyenda Dinámica (Colormap) para la Recarga
                        import branca.colormap as cm_branca
                        colormap = cm_branca.LinearColormap(
                            colors=['#ffffcc', '#a1dab4', '#41b6c4', '#2c7fb8', '#253494'],
                            vmin=vmin_r,
                            vmax=vmax_r
                        )
                        colormap.caption = 'Recarga Potencial (mm/año)'
                        colormap.add_to(m_recarga)

                        # 🚀 ADD: Botón de Pantalla Completa (Fullscreen)
                        from folium import plugins
                        plugins.Fullscreen(position='topright', title='Pantalla Completa', title_cancel='Salir de Pantalla Completa').add_to(m_recarga)

                        html_rec = m_recarga._repr_html_()
                        if hasattr(st, "iframe"):
                            st.iframe(html_rec, height=650)
                        else:
                            components.html(html_rec, height=650)

                        st.caption("🗺️ Superficie interpolada a partir de los puntos de control. Las zonas más oscuras indican mayor recarga potencial al acuífero.")

                    except Exception as e:
                        st.error(f"Error generando la superficie continua: {e}")
                        
    # =========================================================================
    # ⚖️ TAB 4: ADMINISTRACIÓN SOSTENIBLE Y GOBERNANZA HÍDRICA
    # =========================================================================
    with tab4:
        st.markdown("---")
        st.markdown(f"### ⚖️ Administración Sostenible: Oferta vs Demanda Subterránea: {nombre_zona}")
        st.markdown("Compara la recarga natural del acuífero con las concesiones subterráneas vigentes (PostGIS RURH + Complemento CAR).")
        if gdf_zona is not None and not gdf_zona.empty:
            c_g1, c_g2 = st.columns([2, 1])
            c_g1.success(f"✅ Enlace unificado activo: **{len(gdf_subt_global):,}** captaciones subterráneas en Antioquia (PostGIS RURH + Complemento CAR).")
            solo_vig_gov = c_g2.checkbox("✅ Solo concesiones vigentes", value=True, key="chk_vig_gov")
            gdf_gov = gdf_subt_global[gdf_subt_global['Es_Vigente'] == True].copy() if (solo_vig_gov and 'Es_Vigente' in gdf_subt_global.columns) else gdf_subt_global.copy()
            concesiones_locales = gdf_subt_locales[gdf_subt_locales['Es_Vigente'] == True].copy() if (solo_vig_gov and 'Es_Vigente' in gdf_subt_locales.columns) else gdf_subt_locales.copy()
            nombre_zona_as = str(nombre_zona)
            q_dem_lps = float(concesiones_locales['Caudal_Lps'].sum()) if not concesiones_locales.empty else 0.0
            n_cap = len(concesiones_locales)
            vol_rec = st.session_state.get('recarga_total_m3', 0.0)
            if vol_rec == 0.0:
                g_ar = gdf_limite_original if (gdf_limite_original is not None and not gdf_limite_original.empty) else gdf_zona
                vol_rec = g_ar.to_crs(epsg=3116).area.sum() * 0.25
            q_of_lps = (vol_rec * 1000.0) / 31536000.0
            ipa = (q_dem_lps / q_of_lps) * 100.0 if q_of_lps > 0 else 0.0
            st.markdown(f"#### 📊 Balance Acuífero en: {nombre_zona}")
            b1, b2, b3, b4 = st.columns(4)
            b1.metric("💧 Oferta (Recarga Natural)", f"{q_of_lps:,.1f} L/s")
            b2.metric("🚰 Demanda Subterránea", f"{q_dem_lps:,.1f} L/s", f"{n_cap:,} captaciones", delta_color="inverse")
            col_i, est_i = ("🟢", "Subexplotado") if ipa < 10 else (("🟡", "Alerta Temprana") if ipa < 40 else ("🔴", "Sobreexplotado"))
            b3.metric("⚖️ Índice de Presión (IPA)", f"{ipa:,.1f} %", f"{col_i} {est_i}", delta_color="off")
            b4.metric("🌊 Margen de Seguridad", f"{(q_of_lps - q_dem_lps):,.1f} L/s", "Aporte a caudal base")
            if not concesiones_locales.empty:
                with st.expander(f"📋 Detalle de Captaciones Subterráneas en {nombre_zona} ({n_cap:,})", expanded=False):
                    cs = [c for c in ['Autoridad','Expediente','Municipio','Fuente','Uso_Agua','Caudal_Lps','Estado','Territorio','Origen'] if c in concesiones_locales.columns]
                    st.dataframe(concesiones_locales[cs].sort_values('Caudal_Lps', ascending=False).head(500), width="stretch", hide_index=True)
            st.markdown("---")
            st.markdown("### 🏆 Top 15: Ranking de Explotación Subterránea")
            if not gdf_gov.empty:
                from plotly.subplots import make_subplots
                import unicodedata as _ud
                _g_t15 = gdf_gov.copy()
                _g_t15['_mpio_clean'] = _g_t15['Municipio'].astype(str).apply(
                    lambda s: ''.join(c for c in _ud.normalize('NFKD', s) if not _ud.combining(c)).strip().upper()
                )
                dfr = _g_t15.groupby('_mpio_clean')['Caudal_Lps'].sum().reset_index().rename(columns={'_mpio_clean': 'Municipio'})
                dfr = dfr[(dfr['Caudal_Lps'] > 0) & (~dfr['Municipio'].isin(['NO REGISTRADO', 'SIN INFORMACION', 'N/D', 'NONE', 'NAN', '']))].sort_values('Caudal_Lps', ascending=False)
                if len(dfr) > 0:
                    t15, b15 = dfr.head(15).sort_values('Caudal_Lps', ascending=True), dfr.tail(15).sort_values('Caudal_Lps', ascending=False)
                    fig = make_subplots(rows=1, cols=2, subplot_titles=("🔴 Top 15: Mayor Extracción", "🟢 Top 15: Menor Extracción"))
                    fig.add_trace(go.Bar(x=t15['Caudal_Lps'], y=t15['Municipio'], orientation='h', marker=dict(color='#ef4444'), text=t15['Caudal_Lps'].apply(lambda x: f"{x:,.1f} L/s"), textposition='inside', insidetextanchor='end'), row=1, col=1)
                    fig.add_trace(go.Bar(x=b15['Caudal_Lps'], y=b15['Municipio'], orientation='h', marker=dict(color='#10b981'), text=b15['Caudal_Lps'].apply(lambda x: f"{x:,.1f} L/s"), textposition='inside', insidetextanchor='start'), row=1, col=2)
                    fig.update_layout(height=600, showlegend=False, template="plotly_white", margin=dict(l=0, r=0, t=40, b=0))
                    fig.update_xaxes(title_text="Caudal Concesionado (L/s)")
                    st.plotly_chart(fig, width="stretch")
            st.markdown(f"### 📥 Exportar Inventario Subterráneo - {nombre_zona}")
            if not concesiones_locales.empty:
                dfd = pd.DataFrame(concesiones_locales.drop(columns=['geometry', 'municipio_norm'], errors='ignore')).rename(columns={'lon': 'Longitud_WGS84', 'lat': 'Latitud_WGS84'})
                st.download_button(label=f"💾 Descargar Inventario Subterráneo de {nombre_zona_as.title()} (CSV)", data=dfd.to_csv(index=False, sep=';').encode('utf-8-sig'), file_name=f"Inventario_Pozos_{nombre_zona_as}.csv", mime="text/csv", width="stretch")
            else:
                st.warning("No hay captaciones subterráneas registradas dentro de esta selección.")
        else:
            st.info("👈 Selecciona un municipio o cuenca en el panel lateral para calcular el balance hídrico subterráneo.")

    # =========================================================================
    # 📥 TAB 5: DESCARGAS GENERALES
    # =========================================================================
    with tab5:
        st.markdown("### 💾 Exportación de Datos y Mapas (Formatos SIG)")
        st.info("💡 **Nota SIG:** Los polígonos se exportan en formato **GeoJSON** (estándar web equivalente al Shapefile, legible nativamente por ArcGIS y QGIS). La superficie de recarga se exporta como **Matriz XYZ (CSV)** para que tu software SIG genere el Raster mediante interpolación limpia y sin colapsar la memoria de la nube.")
        
        col1, col2 = st.columns(2)
        
        # 1. Datos Tabulares Originales
        if 'df_res' in locals() and not df_res.empty:
            col1.download_button("📊 1. Descargar Balance Hídrico (.csv)", df_res.to_csv(index=False).encode('utf-8'), f"balance_{nombre_zona}.csv", "text/csv")
        
        # 2. Exportación Vectorial (Alternativa a Shapefile)
        if 'df_mapa_stats' in locals() and not df_mapa_stats.empty and 'recarga_calc' in df_mapa_stats.columns:
            df_valid = df_mapa_stats.dropna(subset=['latitud', 'longitud', 'recarga_calc']).copy()
            
            # Convertimos las estaciones a GeoDataFrame para exportar como GeoJSON
            gdf_export = gpd.GeoDataFrame(df_valid, geometry=gpd.points_from_xy(df_valid.longitud, df_valid.latitud), crs="EPSG:4326")
            geojson_data = gdf_export.to_json().encode('utf-8')
            
            col2.download_button("🗺️ 2. Puntos de Control y Recarga (Vectorial GeoJSON)", geojson_data, f"Estaciones_Recarga_{nombre_zona}.geojson", "application/geo+json")
            
            # 3. Exportación de Matriz Raster a CSV (Formato XYZ)
            st.markdown("---")
            if len(df_valid) >= 3:
                # Preparamos una matriz XYZ básica con los puntos de control para fácil interpolación en QGIS
                xyz_csv = df_valid[['longitud', 'latitud', 'recarga_calc']].to_csv(index=False, header=['X_Longitud', 'Y_Latitud', 'Z_Recarga_mm']).encode('utf-8')
                st.download_button("🔲 3. Matriz de Recarga para generar Raster (CSV XYZ)", xyz_csv, f"Matriz_Recarga_XYZ_{nombre_zona}.csv", "text/csv")
