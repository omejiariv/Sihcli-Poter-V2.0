# =================================================================
# SIHCLI-POTER: MÓDULO MAESTRO DE TOMA DE DECISIONES (SÍNTESIS TOTAL)
# =================================================================

import os
import sys

# --- 🔥 FIX: INYECCIÓN DE PATH ESTRATÉGICA ---
# Garantiza que Python encuentre la carpeta 'modules' ANTES de importar
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

import numpy as np
import pandas as pd
import geopandas as gpd
import plotly.express as px
import plotly.graph_objects as go
import math
import folium
from folium import plugins
from sqlalchemy import create_engine, text
from scipy.interpolate import griddata

import streamlit as st

# --- 1. CONFIGURACIÓN DE PÁGINA (SIEMPRE PRIMERO) ---
st.set_page_config(page_title="Sihcli-Poter: Toma de Decisiones", page_icon="🎯", layout="wide")

# --- 📂 IMPORTACIÓN ROBUSTA DE MÓDULOS INTERNOS ---
try:
    from modules import selectors
    from modules.utils import encender_gemelo_digital, extraer_datos_matriz_sql, proyectar_modelo_sql, generar_llave_universal

    from modules.demografia_tools import render_motor_demografico, obtener_poblacion_matriz, calcular_poblacion_al_vuelo
    from modules.biodiversidad_tools import render_motor_ripario
    from modules.geomorfologia_tools import render_motor_hidrologico
    from modules.impacto_serv_ecosist import render_sigacal_analysis
    from modules.db_manager import get_engine
except ImportError as e:
    st.error(f"🚨 Error crítico cargando los módulos internos: {e}")
    st.stop() # Detiene la ejecución para evitar pantallas en blanco o errores en cascada

# ==========================================
# 📂 NUEVO: MENÚ DE NAVEGACIÓN PERSONALIZADO
# ==========================================
selectors.renderizar_menu_navegacion("Toma de Decisiones")
encender_gemelo_digital()

# =========================================================================
# 🏷️ RECUPERACIÓN DEL TÍTULO PRINCIPAL DE LA PÁGINA
# =========================================================================
st.title("🎯 Módulo Maestro de Toma de Decisiones y Síntesis Territorial")
st.markdown("""
Integración Multicriterio para la **Seguridad Hídrica**, la **Conservación de la Biodiversidad** y la **Gestión del Riesgo**.  
*Utilice este tablero gerencial para simular escenarios de inversión y priorizar áreas de restauración ecológica.*
""")

# 🎨 INYECCIÓN CSS PREMIUM (Para Expanders y Tipografía Gerencial)
st.markdown("""
<style>
/* 1. CAMBIO DE TIPOGRAFÍA GLOBAL AL ESTILO 'GEORGIA' */
html, body, [class*="css"]  {
    font-family: 'Georgia', serif !important;
}

/* 2. ESTILO PARA LOS EXPANDERS */
div[data-testid="stExpander"] {
    background-color: #ffffff;
    border: 1px solid #e0e6ed;
    border-radius: 8px;
    box-shadow: 0 4px 6px rgba(0,0,0,0.04);
    margin-bottom: 12px;
}
div[data-testid="stExpander"] summary {
    background-color: #f8fafc;
    border-radius: 8px;
    padding: 10px 15px;
}
div[data-testid="stExpander"] summary:hover {
    background-color: #f1f5f9;
}
div[data-testid="stExpander"] summary p {
    font-size: 1.1rem !important;
    font-weight: 600 !important;
    color: #1e293b !important;
    font-family: 'Georgia', serif !important;
}

/* 🚀 3. NUEVO: ESTILO PARA QUE LAS PESTAÑAS PAREZCAN BOTONES GIGANTES */
button[data-baseweb="tab"] {
    font-size: 1.15rem !important;
    background-color: #f8fafc !important;
    border: 1px solid #cbd5e1 !important;
    border-bottom: none !important;
    border-radius: 8px 8px 0 0 !important;
    padding: 12px 24px !important;
    margin-right: 5px !important;
    color: #64748b !important;
    transition: all 0.3s ease;
}
button[data-baseweb="tab"]:hover {
    background-color: #e2e8f0 !important;
}
button[data-baseweb="tab"][aria-selected="true"] {
    background-color: #ffffff !important;
    color: #1e293b !important;
    border-top: 4px solid #e74c3c !important;
    font-weight: bold !important;
    box-shadow: 0 -2px 5px rgba(0,0,0,0.05) !important;
}
</style>
""", unsafe_allow_html=True)

# --- 2. EXPLICACIÓN METODOLÓGICA ---
def render_metodologia():
    with st.expander("🔬 METODOLOGÍA Y GUÍA DEL TABLERO (Leer antes de iniciar)", expanded=False):
        st.markdown("""
        ### ¿Cómo funciona esta página?
        Este módulo es la **Síntesis Estratégica** de Sihcli-Poter. Su motor matemático funde dos marcos de trabajo internacionales:
        
        1. **Análisis Multicriterio Espacial (SMCA):** Identifica *dónde* actuar cruzando Balance Hídrico, Biodiversidad y Geomorfología.
        2. **Estándares Corporativos (WRI):** Mide el *impacto volumétrico* de las intervenciones usando la metodología VWBA (Volumetric Water Benefit Accounting).
        
        ---
        
        ### 🗺️ La Arquitectura Conceptual (Ruta de Decisión Informada)
        Para facilitar la estructuración de la política pública, este tablero está diseñado como un embudo lógico de 6 pasos. Le recomendamos descender secuencialmente:

        *   **📍 PASO 1: Fotografía del Paciente (Diagnóstico Base):** ¿Dónde estamos parados hoy? *(Métricas iniciales de metabolismo y Velocímetros de Salud).*
        *   **📍 PASO 2: Prueba de Estrés (Riesgo Físico y Climático):** ¿Qué pasa si la situación empeora? *(Simulador de Avenidas Torrenciales y Fenómeno ENSO).*
        *   **📍 PASO 3: Ingeniería de Soluciones (Simulador WRI):** ¿Qué necesitamos construir físicamente para mitigar el déficit? *(Diagrama termodinámico Sankey, metas en hectáreas y toneladas).*
        *   **📍 PASO 4: Viabilidad Financiera (Optimizador ROI):** ¿Cuánto cuesta la infraestructura y cuál es el retorno de inversión? *(Simulador de capital Dólar vs. ISHI).*
        *   **📍 PASO 5: Inteligencia Táctica (Terreno):** ¿Exactamente en cuáles cuencas y predios vamos a poner ese dinero? *(Ranking AHP y Visor 3D PyDeck).*
        *   **📍 PASO 6: La Gran Síntesis (Manifiesto Estratégico):** La Inteligencia Artificial consolida las decisiones anteriores, redacta un veredicto gerencial y exporta el Plan de Acción en un documento oficial Word.
        """)

# --- 3. FUNCIONES DE CARGA ROBUSTAS ---
@st.cache_data(ttl=3600)
def load_context_layers(gdf_zona_bounds):
    layers = {'cuencas': None, 'predios': None, 'drenaje': None, 'geomorf': None}
    minx, miny, maxx, maxy = gdf_zona_bounds
    from shapely.geometry import box
    roi = gpd.GeoDataFrame(geometry=[box(minx, miny, maxx, maxy)], crs="EPSG:4326")
    
    base_dir = os.path.join(os.path.dirname(__file__), '..', 'data')
    files = {
        'cuencas': "SubcuencasAinfluencia.geojson",
        'predios': "PrediosEjecutados.geojson",
        'drenaje': "Drenaje_Sencillo.geojson",
        'geomorf': "UnidadesGeomorfologicas.geojson"
    }
    for key, fname in files.items():
        try:
            fpath = os.path.join(base_dir, fname)
            if os.path.exists(fpath):
                gdf = gpd.read_file(fpath)
                if gdf.crs != "EPSG:4326": gdf = gdf.to_crs("EPSG:4326")
                layers[key] = gpd.clip(gdf, roi)
        except: pass
    return layers

# ==============================================================================
# --- 4. LÓGICA PRINCIPAL (CEREBRO ESTRUCTURAL Y ALEPH) ---
# ==============================================================================
render_metodologia()

# 1. Selector Espacial Maestro (Modo Seguro)
try:
    ids_sel_dummy, nombre_zona_raw, alt_ref, gdf_zona_dummy, nivel_jerarquico_raw = selectors.render_selector_espacial()
except Exception as e:
    st.error(f"Error en selector: {e}")
    st.stop()

# 🚀 CONEXIÓN ALEPH
nombre_zona_full = st.session_state.get('aleph_lugar', nombre_zona_raw)
nivel_jerarquico = st.session_state.get('aleph_escala', nivel_jerarquico_raw)

if not nombre_zona_full or str(nombre_zona_full).strip() in ["", "None", "-- Seleccione --", "Sin Selección", "NINGUNO"]:
    st.info("👈 Seleccione un Territorio (Cuenca, Municipio o Región) en el menú lateral para iniciar.")
    st.stop()

# 🧲 FILTRO DE NOMBRE PURO: Quitamos códigos IDEAM para que el SQL no colapse (Ej: "Río Chico - (2701)" -> "Río Chico")
nombre_zona_puro = str(nombre_zona_full).split(" - (")[0].strip() if " - (" in str(nombre_zona_full) else str(nombre_zona_full).strip()

# 🚀 PUENTE DE COMPATIBILIDAD HACIA ABAJO: Evita el NameError en el resto del código
nombre_zona = nombre_zona_full 

# 🪂 FUNCIÓN CACHEADA GLOBALMENTE
@st.cache_data(ttl=86400, show_spinner=False)
def fetch_territorio_maestro():
    import geopandas as gpd
    import requests, io
    url = "https://ldunpssoxvifemoyeuac.supabase.co/storage/v1/object/public/geojson/TerritorioMaestro.geojson"
    try:
        res = requests.get(url, timeout=60, verify=False) 
        if res.status_code == 200:
            gdf = gpd.read_file(io.BytesIO(res.content))
            gdf.columns = [c.lower().strip() for c in gdf.columns]
            return gdf
    except Exception: pass
    st.cache_data.clear()
    return gpd.GeoDataFrame()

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

if gdf_zona is None or gdf_zona.empty:
    
    # === PUENTE CARTOGRÁFICO DE EMERGENCIA PARA ANTIOQUIA ===
    escala_actual = st.session_state.get('aleph_escala', '')
    lugar_actual = st.session_state.get('aleph_lugar', '')
    
    if str(escala_actual).strip().lower() == "departamental" and "antioquia" in str(lugar_actual).lower():
        import geopandas as gpd
        try:
            # Forzar la descarga del polígono unificado que acabas de subir
            url_antioquia = "https://ldunpssoxvifemoyeuac.supabase.co/storage/v1/object/public/geojson/Antioquia.geojson"
            gdf_zona = gpd.read_file(url_antioquia)
            # Le asignamos un nombre para que el resto del código no falle
            gdf_zona['nombre_homologado'] = 'ANTIOQUIA' 
        except Exception as e:
            pass 
    # ==========================================================

    with st.spinner("🪂 Sincronizando topología estricta para Toma de Decisiones..."):
        try:
            import geopandas as gpd
            import unicodedata
            import re
            import pandas as pd
            
            def norm_text(t):
                if not isinstance(t, str) or pd.isna(t): return ""
                return unicodedata.normalize('NFKD', t.lower().strip()).encode('ascii', 'ignore').decode('utf-8')

            ALIASES_MUNICIPIOS = {
                "el carmen de viboral": "EL CARMEN DE VIBORAL", "carmen de viboral": "EL CARMEN DE VIBORAL",
                "el penol": "PEÑOL", "penol": "PEÑOL", "el retiro": "RETIRO", "retiro": "RETIRO",
                "carolina del principe": "CAROLINA", "carolina": "CAROLINA",
                "santa fe de antioquia": "Santa Fe De Antioquia", "santafe de antioquia": "Santa Fe De Antioquia",
                "pueblo rico": "PUEBLORRICO", "pueblorrico": "PUEBLORRICO",
                "san jose de la montana": "SAN JOSE DE LA MONTAÑA", "san andres de cuerquia": "SAN ANDRES DE CUERQUIA",
                "san vicente": "SAN VICENTE FERRER", "san vicente ferrer": "SAN VICENTE FERRER",
                "ciudad bolivar": "CIUDAD BOLIVAR", "bolivar": "CIUDAD BOLIVAR", "canasgordas": "CAÑASGORDAS"
            }

            lugar_crudo = str(nombre_zona_full).replace("CAR: ", "").strip()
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
                    
                    encontrado = False
                    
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

            if not encontrado and not es_cuenca:
                gdf_tm = fetch_territorio_maestro() 
                if not gdf_tm.empty:
                    if es_nacional or (es_departamento and ("ANTIOQUIA" in terr_norm or "COLOMBIA" in terr_norm)):
                        col_depto = 'dpto_cnmbr' if 'dpto_cnmbr' in gdf_tm.columns else 'departamento'
                        if col_depto in gdf_tm.columns and not es_nacional:
                            mask = gdf_tm[col_depto].apply(norm_text).isin(['antioquia'])
                        else: mask = pd.Series(True, index=gdf_tm.index)
                        if mask.any():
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
                            if terr_norm == "amva": mask = gdf_tm[col_car].apply(norm_text).str.contains("amva|aburra", na=False)
                            elif terr_norm == "corantioquia":
                                mask_corantioquia = gdf_tm[col_car].apply(norm_text).str.contains("corantioquia", na=False)
                                mask_no_amva = ~gdf_tm['mpio_cnmbr'].apply(norm_text).isin(['medellin', 'bello', 'itagui', 'envigado', 'sabaneta', 'copacabana', 'la estrella', 'girardota', 'caldas', 'barbosa'])
                                mask = mask_corantioquia & mask_no_amva
                            else: mask = gdf_tm[col_car].apply(norm_text).str.contains(terr_norm, na=False)
                            if mask.any():
                                gdf_zona = gpd.GeoDataFrame(geometry=[gdf_tm[mask].unary_union], crs=gdf_tm.crs)
                                encontrado = True
                    elif es_municipio:
                        col_mpio = 'mpio_cnmbr' if 'mpio_cnmbr' in gdf_tm.columns else 'municipio'
                        if col_mpio in gdf_tm.columns:
                            mask = (gdf_tm[col_mpio].apply(norm_text) == terr_norm) | (gdf_tm[col_mpio] == lugar_limpio_exacto)
                            if mask.any():
                                gdf_zona = gpd.GeoDataFrame(geometry=[gdf_tm[mask].unary_union], crs=gdf_tm.crs)
                                encontrado = True

        except Exception as e:
            st.sidebar.error(f"Error estructural: {e}")

# 2. Configuración de Pesos AHP en Sidebar
with st.sidebar:
    st.header("⚖️ Pesos AHP (Multicriterio)")
    st.caption("Define la importancia de cada vector. El sistema los normalizará al 100%.")
    raw_agua = st.slider("💧 Riesgo Hídrico (Estrés/Escasez)", 0, 10, 7)
    raw_bio = st.slider("🍃 Valor Biótico (Biodiversidad)", 0, 10, 4)
    raw_socio = st.slider("👥 Presión Socioeconómica", 0, 10, 5)
    
    suma_pesos = raw_agua + raw_bio + raw_socio if (raw_agua + raw_bio + raw_socio) > 0 else 1
    w_agua = raw_agua / suma_pesos
    w_bio = raw_bio / suma_pesos
    w_socio = raw_socio / suma_pesos
    
    st.info(f"**Pesos Finales:**\nHídrico: {w_agua*100:.0f}% | Biótico: {w_bio*100:.0f}% | Socio: {w_socio*100:.0f}%")
    st.divider()
    st.subheader("👁️ Visibilidad de Capas SIG")
    v_sat = st.checkbox("Fondo Satelital", True)
    v_drain = st.checkbox("Red de Drenaje", True)
    v_geo = st.checkbox("Geomorfología", False)

# ==============================================================================
# 3. Lógica de Cálculo de Impactos y Conexión al Aleph
# ==============================================================================
if gdf_zona is not None and not gdf_zona.empty:
    anio_actual = st.slider("📅 Año de Proyección (Simulación Futura):", min_value=2024, max_value=2050, value=2025, step=1)
    
    # 📥 RECEPCIÓN DE LLAVES (Directo desde selectors.py)
    lugar_maestro = st.session_state.get('aleph_lugar_maestro', '')
    nivel_demo = st.session_state.get('aleph_nivel_demo', '')
    llave_pecuaria = st.session_state.get('aleph_llave_pecuaria', '')
    lugar_original = st.session_state.get('aleph_lugar', '')
    lugar_puro = st.session_state.get('aleph_lugar_puro', '')
    escala = st.session_state.get('aleph_escala', '')

    # 🔥 DECLARACIÓN INICIAL BLINDADA (ELIMINA EL NAME ERROR DEL SANKEY)
    pob_total = 0.0
    bovinos, porcinos, aves = 0.0, 0.0, 0.0
    area_cuenca_km2, area_km2 = 100.0, 100.0
    oferta_anual_m3, caudal_base_m3s = 0.0, 10.0
    lluvia_base_mm, recarga_base_mm = 2000.0, 350.0
    altitud_m, q_medio_real, q_min_real = 1500.0, 10.0, 2.0
    origen_demo, origen_pecu, origen_hidro = False, False, False

    if str(escala).strip().lower() == "departamental" and "antioquia" in str(lugar_original).lower():
        lugar_puro = "ANTIOQUIA"
        nivel_demo = "Departamental"

    # ---------------------------------------------------------
    # RENDERIZADO VISUAL: CEREBROS ENLAZADOS Y RADAR ESPACIAL
    # ---------------------------------------------------------
    from modules.utils import renderizar_radar_espacial
    import geopandas as gpd

    st.markdown("<br>", unsafe_allow_html=True)
  
    # ---------------------------------------------------------
    # 1. CONEXIÓN DEMOGRÁFICA (Sincronizada 1:1 con Calidad y Vertimientos)
    # ---------------------------------------------------------
    from modules.demografia_tools import calcular_poblacion_al_vuelo
    from modules.utils import generar_llave_universal, extraer_datos_matriz_sql, proyectar_modelo_sql
    from sqlalchemy import text
    from modules.db_manager import get_engine
    import pandas as pd
    import unicodedata, re

    pob_total, pob_urb, pob_rur = 0.0, 0.0, 0.0
    origen_demo = False

    def _norm_demo(t):
        s = unicodedata.normalize('NFKD', str(t)).encode('ascii', 'ignore').decode('utf-8').upper()
        return re.sub(r'[^A-Z0-9]', '', s)

    # Si es AMVA en escala CAR, buscamos "AMVA"; en los demás casos usamos el territorio seleccionado
    es_amva_car = (str(lugar_original).upper().strip() == "AMVA") or ("AMVA" in str(lugar_original).upper() and "CAR" in str(escala).upper())
    terr_objetivo = "AMVA" if es_amva_car else str(lugar_puro).strip()

    try:
        df_d_full = st.session_state.get('df_matriz_demografica', pd.DataFrame())
        if df_d_full.empty:
            with get_engine().connect() as conn:
                df_d_full = pd.read_sql(text("SELECT * FROM matriz_maestra_demografica"), conn)
                st.session_state['df_matriz_demografica'] = df_d_full

        df_demo_match = pd.DataFrame()
        if not df_d_full.empty:
            # 1. Si es cuenca con código entre paréntesis: ej. (2317-03-01-04)
            m_cod_d = re.search(r'\(([\d\-]+)\)\s*$', str(lugar_original).strip())
            if m_cod_d:
                cod_d = m_cod_d.group(1).strip()
                df_demo_match = df_d_full[df_d_full['Territorio'].astype(str).str.contains(rf"\({re.escape(cod_d)}\)", case=False, na=False, regex=True)]
            
            # 2. Búsqueda por Territorio normalizado (Trae juntas las 3 filas: Total, Urbana y Rural)
            if df_demo_match.empty:
                key_obj = _norm_demo(terr_objetivo)
                mask_t = df_d_full['Territorio'].astype(str).apply(lambda x: _norm_demo(re.split(r'\s*-\s*\([\d\-]+\)', str(x))[0])) == key_obj
                if es_amva_car:
                    mask_t = mask_t & (df_d_full['Nivel'].astype(str).str.upper() == 'CAR')
                elif "REGION" in str(escala).upper() and key_obj == "VALLEDEABURRA":
                    mask_t = mask_t & (df_d_full['Nivel'].astype(str).str.upper().str.contains('REGION'))
                df_demo_match = df_d_full[mask_t]

        if not df_demo_match.empty:
            f_t = df_demo_match[df_demo_match['Area'].astype(str).str.lower().str.contains('tot')]
            f_u = df_demo_match[df_demo_match['Area'].astype(str).str.lower().str.contains('urb|cab')]
            f_r = df_demo_match[df_demo_match['Area'].astype(str).str.lower().str.contains('rur|rest')]

            if not f_t.empty:
                pob_total = max(0.0, proyectar_modelo_sql(f_t.iloc[0], anio_actual))
            if not f_u.empty:
                pob_urb = max(0.0, proyectar_modelo_sql(f_u.iloc[0], anio_actual))
            if not f_r.empty:
                pob_rur = max(0.0, proyectar_modelo_sql(f_r.iloc[0], anio_actual))

            if es_amva_car:
                pob_urb = pob_total
                pob_rur = 0.0
            elif (pob_urb + pob_rur) > 0:
                if pob_total == 0:
                    pob_total = pob_urb + pob_rur
                else:
                    fac_eq = pob_total / (pob_urb + pob_rur)
                    pob_urb, pob_rur = pob_urb * fac_eq, pob_rur * fac_eq
            else:
                pob_urb, pob_rur = 0.0, pob_total
            nota_desag = " *(sin desagregación urbana en este corte)*" if (f_u.empty and pob_total > 0 and not es_amva_car) else ""
            st.success(f" 👥  **Cerebro Demográfico Enlazado:** {pob_total:,.0f} habitantes detectados (🏙️ Urb: {pob_urb:,.0f} | 🏡 Rur: {pob_rur:,.0f}) — (Matriz Maestra SQL){nota_desag}.")
            origen_demo = True

    except Exception:
        pass

    if not origen_demo:
        st.error(f" ❌  El territorio '{lugar_puro}' no pudo ser procesado demográficamente.")
        
    st.session_state['aleph_pob_total'] = pob_total
    st.session_state['pob_hum_calc_met'] = pob_total

    # ---------------------------------------------------------
    # 2. CONEXIÓN PECUARIA (Inmune a sufijos '- NSS' y códigos de cuenca)
    # ---------------------------------------------------------
    import re, unicodedata
    import pandas as pd
    from sqlalchemy import text
    from modules.db_manager import get_engine

    bovinos, porcinos, aves = 0.0, 0.0, 0.0
    origen_pecu = False

    es_amva_pec = (str(lugar_original).upper().strip() == "AMVA") or ("AMVA" in str(lugar_original).upper() and "CAR" in str(escala).upper())

    if es_amva_pec:
        st.success(" 🐄  **Cerebro Pecuario Enlazado:** 0 Bov, 0 Por, 0 Aves (Jurisdicción Urbana AMVA).")
        origen_pecu = True
    else:
        # Limpiamos '- NSS -' y el código entre paréntesis para generar la llave limpia
        lugar_limpio_pec = re.split(r'\s*-\s*\([\d\-]+\)', str(lugar_original))[0].replace("- NSS -", "").replace("- NSS", "").strip()
        llave_pec = generar_llave_universal(escala, lugar_limpio_pec, "Total")
        
        df_pec = extraer_datos_matriz_sql("matriz_maestra_pecuaria", llave_pec, es_llave=True)

        # Fallback 1: Búsqueda semántica sin '- NSS'
        if df_pec.empty:
            df_pec = extraer_datos_matriz_sql("matriz_maestra_pecuaria", lugar_limpio_pec, nivel=escala, es_llave=False)

        # Fallback 2: Búsqueda directa en memoria/SQL por código IDEAM (ej. 2701-02) o nombre alfanumérico limpio
        if df_pec.empty:
            try:
                def _norm_p(t):
                    s = unicodedata.normalize('NFKD', str(t)).encode('ascii', 'ignore').decode('utf-8').upper()
                    return re.sub(r'[^A-Z0-9]', '', s)

                df_p_all = st.session_state.get('df_matriz_pecuaria', pd.DataFrame())
                if df_p_all.empty:
                    with get_engine().connect() as conn:
                        df_p_all = pd.read_sql(text("SELECT * FROM matriz_maestra_pecuaria"), conn)
                        st.session_state['df_matriz_pecuaria'] = df_p_all

                if not df_p_all.empty:
                    col_ter_p = next((c for c in df_p_all.columns if c.lower() in ['territorio', 'municipio', 'nombre']), 'Territorio')
                    # A. Buscar por código entre paréntesis: ej. (2701-02)
                    m_cod_p = re.search(r'\(([\d\-]+)\)\s*$', str(lugar_original).strip())
                    if m_cod_p:
                        cod_p = m_cod_p.group(1).strip()
                        df_pec = df_p_all[df_p_all[col_ter_p].astype(str).str.contains(rf"\({re.escape(cod_p)}\)", case=False, na=False, regex=True)]
                    
                    # B. Buscar ignorando '- NSS', puntos, guiones y tildes
                    if df_pec.empty:
                        key_busq_p = _norm_p(lugar_limpio_pec)
                        if key_busq_p:
                            serie_p = df_p_all[col_ter_p].astype(str).apply(
                                lambda x: _norm_p(re.split(r'\s*-\s*\([\d\-]+\)', str(x))[0].replace("- NSS -", "").replace("- NSS", ""))
                            )
                            df_pec = df_p_all[serie_p == key_busq_p]
            except Exception:
                pass

        # 🚀 FIX QUIRÚRGICO: Interceptor para sumar los 10 municipios si la selección es la Subregión Valle de Aburrá
        import unicodedata
        import re
        texto_limpio = re.sub(r'[^A-Z0-9]', '', unicodedata.normalize('NFKD', str(lugar_limpio_pec)).encode('ascii', 'ignore').decode('utf-8').upper())
        if texto_limpio == 'VALLEDEABURRA' and not es_amva_pec:
            df_p_all = st.session_state.get('df_matriz_pecuaria', pd.DataFrame())
            if not df_p_all.empty:
                col_ter_p = next((c for c in df_p_all.columns if c.lower() in ['territorio', 'municipio', 'nombre']), 'Territorio')
                mpios_va = ['CALDAS', 'LAESTRELLA', 'SABANETA', 'ENVIGADO', 'ITAGUI', 'MEDELLIN', 'BELLO', 'COPACABANA', 'GIRARDOTA', 'BARBOSA']
                serie_p_norm = df_p_all[col_ter_p].astype(str).apply(
                    lambda x: re.sub(r'[^A-Z0-9]', '', unicodedata.normalize('NFKD', str(x)).encode('ascii', 'ignore').decode('utf-8').upper())
                )
                df_pec = df_p_all[serie_p_norm.isin(mpios_va)]

        if not df_pec.empty:
            # 1. Filtro de Alta Precisión: Atrapar la cuenca exacta por su código
            import re
            m_cod = re.search(r'\(([\d\-]+)\)', str(lugar_original))
            if m_cod:
                cod_exacto = m_cod.group(1).strip()
                df_pec_exacto = df_pec[df_pec['Territorio'].astype(str).str.contains(cod_exacto, na=False)]
                if not df_pec_exacto.empty:
                    df_pec = df_pec_exacto

            # 2. Sumatoria Acumulativa (+=)
            for _, f in df_pec.iterrows():
                esp = str(f.get('Especie', '')).upper()
                val_final = max(0.0, proyectar_modelo_sql(f, anio_actual))
                
                if 'BOVINO' in esp: bovinos += val_final
                if 'PORCINO' in esp: porcinos += val_final
                if 'AVE' in esp: aves += val_final
                
            # 🚀 FIX: Usamos st.success en lugar del antiguo col_cerebros
            st.success(f" 🐄  **Cerebro Pecuario Enlazado:** {bovinos:,.0f} Bov, {porcinos:,.0f} Por, {aves:,.0f} Aves.")
            origen_pecu = True
            
            metodo_animal = f"Matriz SQL Exacta ({llave_pec})"
        else:
            st.warning(f" ⚠️  La llave '{llave_pec}' no generó cruce en la Matriz Pecuaria.")
            origen_pecu = False
            metodo_animal = f"Error: No hay animales para la llave ({llave_pec})"

        st.session_state['ica_bovinos_calc_met'] = bovinos
        st.session_state['ica_porcinos_calc_met'] = porcinos
        st.session_state['ica_aves_calc_met'] = aves

    # ---------------------------------------------------------
    # 3. CONEXIÓN HIDROLÓGICA (Inmune a tildes corruptas como 'Medelln')
    # ---------------------------------------------------------
    llave_hidro = generar_llave_universal(escala, lugar_original, "Total")
    nombre_tabla_hidro = "matriz_hidrologica_maestra"
    
    df_hidro = extraer_datos_matriz_sql(nombre_tabla_hidro, llave_hidro, es_llave=True)

    if df_hidro.empty:
        lugar_puro = str(lugar_original).split(" - (")[0].strip()
        df_hidro = extraer_datos_matriz_sql(nombre_tabla_hidro, lugar_puro, nivel=escala, es_llave=False)

    if df_hidro.empty:
        try:
            import re, unicodedata
            import pandas as pd
            from sqlalchemy import text
            from modules.db_manager import get_engine
            
            def _norm_h(t):
                s = unicodedata.normalize('NFKD', str(t)).encode('ascii', 'ignore').decode('utf-8').upper()
                return re.sub(r'[^A-Z0-9]', '', s)

            df_h_all = st.session_state.get('df_matriz_hidrologica', pd.DataFrame())
            if df_h_all.empty:
                with get_engine().connect() as conn:
                    df_h_all = pd.read_sql(text(f"SELECT * FROM {nombre_tabla_hidro}"), conn)
                    st.session_state['df_matriz_hidrologica'] = df_h_all
            
            if not df_h_all.empty and 'Territorio' in df_h_all.columns:
                # A. Por código IDEAM entre paréntesis
                m_cod = re.search(r'\(([\d\-]+)\)\s*$', str(lugar_original).strip())
                if m_cod:
                    cod_id = m_cod.group(1).strip()
                    df_hidro = df_h_all[df_h_all['Territorio'].astype(str).str.contains(rf"\({re.escape(cod_id)}\)", case=False, na=False, regex=True)]
                
                # B. Por nombre limpio
                if df_hidro.empty:
                    nom_busq = _norm_h(re.split(r'\s*-\s*\([\d\-]+\)', str(lugar_original))[0].replace("- NSS -", "").replace("- NSS", ""))
                    if nom_busq:
                        serie_limpia = df_h_all['Territorio'].astype(str).apply(
                            lambda x: _norm_h(re.split(r'\s*-\s*\([\d\-]+\)', str(x))[0].replace("- NSS -", "").replace("- NSS", ""))
                        )
                        df_hidro = df_h_all[serie_limpia == nom_busq]
                        if df_hidro.empty:
                            cons_busq = re.sub(r'[AEIOU]', '', nom_busq)
                            mask_cons = serie_limpia.apply(lambda x: re.sub(r'[AEIOU]', '', x) == cons_busq)
                            if "MUNICIP" in str(escala).upper() and 'Jerarquia' in df_h_all.columns:
                                mask_cons = mask_cons & (df_h_all['Jerarquia'].astype(str).str.upper().str.contains('MUNICIP'))
                            df_hidro = df_h_all[mask_cons]
        except Exception:
            pass

    if not df_hidro.empty:
        row_h = df_hidro.iloc[0]
        area_km2 = float(row_h.get('Area_km2', 100.0))
        area_cuenca_km2 = area_km2
        caudal_base_m3s = float(row_h.get('Caudal_Medio_m3s', 10.0))
        oferta_anual_m3 = caudal_base_m3s * 31536000
        lluvia_base_mm = float(row_h.get('Lluvia_mm', 2000.0))
        recarga_base_mm = float(row_h.get('Recarga_mm', 350.0))
        altitud_m = float(row_h.get('Altitud_m', 1500.0))
        q_medio_real = caudal_base_m3s
        q_min_real = float(row_h.get('Caudal_Min_m3s', row_h.get('Caudal_Minimo_m3s', caudal_base_m3s * 0.2)) or (caudal_base_m3s * 0.2))
        
        st.success(f" 💧  **Cerebro Hidrológico Enlazado:** Área {area_cuenca_km2:,.1f} km², Caudal Medio {caudal_base_m3s:,.2f} m³/s.")
        origen_hidro = True
    else:
        # 🛡️ ESCUDO DE SUPERVIVENCIA
        area_km2, area_cuenca_km2 = 100.0, 100.0
        caudal_base_m3s = 10.0
        oferta_anual_m3 = caudal_base_m3s * 31536000
        lluvia_base_mm, recarga_base_mm = 2000.0, 350.0
        altitud_m = 1500.0
        q_medio_real, q_min_real = 10.0, 2.0
        origen_hidro = False

    st.session_state['aleph_area_km2'] = area_cuenca_km2
    st.session_state['aleph_recarga_mm'] = recarga_base_mm

    # ---------------------------------------------------------
    # 🛑 ESTADO DE SINCRONIZACIÓN Y ESCUDO ELEGANTE
    # ---------------------------------------------------------
    if not (origen_demo and origen_pecu and origen_hidro):
        with st.expander("⚠️ Sincronización Parcial (Modo Supervivencia Activado)", expanded=True):
            st.info("💡 **El Simulador sigue corriendo sin interrupciones:** Faltan algunos datos nativos en la Base de Datos para este territorio, pero el Aleph ha inyectado **Valores Refugio** para garantizar que los modelos matemáticos y el análisis de inversión sigan operando de forma elegante.")
            if not origen_demo: st.error(f"❌ Datos Demográficos no encontrados en la Matriz para '{lugar_maestro}'.")
            if not origen_pecu: st.warning(f"⚠ Datos Pecuarios no encontrados. Se asume carga ganadera cero.")
            if not origen_hidro: st.error(f"❌ Datos Hidrológicos no encontrados. Valores Refugio activados (10 m³/s).")

    tipo_oferta = st.radio("Escenario Hidrológico de Simulación:", 
                            ["🌊 Caudal Medio (Condiciones Normales)", "🏜️ Caudal Mínimo / Estiaje (Q95)"], horizontal=True)
    oferta_dinamica = q_min_real if "Mínimo" in tipo_oferta else q_medio_real

    with st.expander("⚙️ Calibración de Oferta Hídrica Base", expanded=False):
        oferta_base = st.number_input("Caudal de Simulación (m³/s):", value=float(oferta_dinamica), step=0.01, format="%.3f")

    oferta_nominal = float(oferta_base)
    anio_base_cc = 2024
    if int(anio_actual) > anio_base_cc:
        oferta_nominal *= (1 - ((int(anio_actual) - anio_base_cc) * 0.005))

    fase_enso = st.session_state.get('enso_fase', 'Neutro')
    if "Niño Severo" in fase_enso: oferta_nominal *= 0.55
    elif "Niño Moderado" in fase_enso: oferta_nominal *= 0.75
    elif "Niña" in fase_enso: oferta_nominal *= 1.20

    st.session_state['aleph_oferta_m3s'] = oferta_nominal

# 4. METABOLISMO Y DEMANDA (SÍNTESIS FINAL)
# ---------------------------------------------------------
# 🚀 FIX 1: INTEGRACIÓN DEL RURH AL METABOLISMO
pob_total = st.session_state.get('aleph_pob_total', 0.0)
bovinos = st.session_state.get('ica_bovinos_calc_met', 0.0)
porcinos = st.session_state.get('ica_porcinos_calc_met', 0.0)
aves = st.session_state.get('ica_aves_calc_met', 0.0)

demanda_domestica_L_dia = (pob_total * 150) + (bovinos * 40) + (porcinos * 15) + (aves * 0.3)
demanda_domestica_m3s = (demanda_domestica_L_dia / 1000) / 86400

# 🔌 CONSULTA SQL DIRECTA A VISTAS MAESTRAS RURH/SIRH POR TERRITORIO ACTIVO
@st.cache_data(ttl=3600, show_spinner=False)
def obtener_rurh_territorio_sql(zona_txt, escala_txt):
    import re, unicodedata
    out = {"n_conc": 0, "q_cons_m3s": 0.0, "q_nocons_m3s": 0.0, "n_vert": 0, "q_vert_m3s": 0.0, "lote": "N/D"}
    eng = get_engine()
    if eng is None: return out
    limp = lambda t: re.sub(r'\s+', ' ', unicodedata.normalize('NFKD', str(t or '')).encode('ascii', 'ignore').decode('utf-8').upper().strip())
    z_raw = str(zona_txt or '').replace("CAR:", "").strip()
    z_clean = limp(z_raw.split(" - (")[0])
    z_key = re.sub(r'[^A-Z0-9]', '', z_clean)
    esc = limp(escala_txt)
    m_cod = re.search(r'\(([\d\-]+)\)', z_raw)
    SUBREG = {
        "VALLEDEABURRA": ["MEDELLIN","BELLO","ITAGUI","ENVIGADO","SABANETA","LA ESTRELLA","CALDAS","COPACABANA","GIRARDOTA","BARBOSA"],
        "ORIENTE": ["ABEJORRAL","ALEJANDRIA","ARGELIA","EL CARMEN DE VIBORAL","CARMEN DE VIBORAL","COCORNA","CONCEPCION","EL PENOL","PENOL","EL RETIRO","RETIRO","EL SANTUARIO","SANTUARIO","GRANADA","GUARNE","GUATAPE","LA CEJA","LA UNION","MARINILLA","NARINO","RIONEGRO","SAN CARLOS","SAN FRANCISCO","SAN LUIS","SAN RAFAEL","SAN VICENTE","SAN VICENTE FERRER","SONSON"],
        "URABA": ["APARTADO","ARBOLETES","CAREPA","CHIGORODO","MURINDO","MUTATA","NECOCLI","SAN JUAN DE URABA","SAN PEDRO DE URABA","TURBO","VIGIA DEL FUERTE"],
        "BAJOCAUCA": ["CACERES","CAUCASIA","EL BAGRE","BAGRE","NECHI","TARAZA","ZARAGOZA"],
        "MAGDALENAMEDIO": ["CARACOLI","MACEO","PUERTO BERRIO","PUERTO NARE","PUERTO TRIUNFO","YONDO"],
        "NORDESTE": ["AMALFI","ANORI","CISNEROS","REMEDIOS","SAN ROQUE","SANTO DOMINGO","SEGOVIA","VEGACHI","YALI","YOLOMBO"],
        "NORTE": ["ANGOSTURA","BELMIRA","BRICENO","CAMPAMENTO","CAROLINA","CAROLINA DEL PRINCIPE","DONMATIAS","DON MATIAS","ENTRERRIOS","GOMEZ PLATA","GUADALUPE","ITUANGO","SAN ANDRES DE CUERQUIA","SAN JOSE DE LA MONTANA","SAN PEDRO DE LOS MILAGROS","SANTA ROSA DE OSOS","TOLEDO","VALDIVIA","YARUMAL"],
        "OCCIDENTE": ["ABRIAQUI","ANZA","ARMENIA","BURITICA","CANASGORDAS","DABEIBA","EBEJICO","FRONTINO","GIRALDO","HELICONIA","LIBORINA","OLAYA","PEQUE","SABANALARGA","SAN JERONIMO","SANTA FE DE ANTIOQUIA","SANTAFE DE ANTIOQUIA","SOPETRAN","URAMITA"],
        "SUROESTE": ["AMAGA","ANDES","ANGELOPOLIS","BETANIA","BETULIA","CAICEDO","CARAMANTA","CIUDAD BOLIVAR","CONCORDIA","FREDONIA","HISPANIA","JARDIN","JERICO","LA PINTADA","MONTEBELLO","PUEBLORRICO","PUEBLO RICO","SALGAR","SANTA BARBARA","TAMESIS","TARSO","TITIRIBI","URRAO","VALPARAISO","VENECIA"]
    }
    w, par = "TRUE", {}
    if "ANTIOQUIA" in z_clean or "DEPARTAMENT" in esc or "NACION" in esc:
        w = "TRUE"
    elif "CAR" in esc or "AUTORIDAD" in esc or z_key in ("CORANTIOQUIA","CORNARE","CORPOURABA","AMVA","ANLA"):
        w, par = "UPPER(TRIM(autoridad)) = :a", {"a": z_key}
    elif m_cod:
        c = m_cod.group(1).strip()
        w, par = "(nss3 = :c OR nss3 LIKE :p)", {"c": c, "p": c + "-%"}
    elif z_key in SUBREG:
        w, par = "translate(UPPER(TRIM(municipio)), 'ÁÉÍÓÚÜÑ', 'AEIOUUN') = ANY(:m)", {"m": SUBREG[z_key]}
    elif "CUENCA" in esc or "NSS" in esc or "SZH" in esc:
        w, par = "translate(UPPER(COALESCE(\"Territorio\", '')), 'ÁÉÍÓÚÜÑ', 'AEIOUUN') LIKE :p", {"p": "%" + z_clean + "%"}
    else:
        w, par = "translate(UPPER(TRIM(municipio)), 'ÁÉÍÓÚÜÑ', 'AEIOUUN') = :m", {"m": z_clean}
    qc = text("SELECT COUNT(*) FILTER (WHERE es_vigente AND qa_clase IN ('consuntivo','no_consuntivo')) AS n, COALESCE(SUM(CASE WHEN es_vigente AND qa_clase IN ('consuntivo','no_consuntivo') THEN q_consuntivo_m3s ELSE 0 END),0) AS qc, COALESCE(SUM(CASE WHEN es_vigente AND qa_clase='no_consuntivo' THEN q_m3s ELSE 0 END),0) AS qn, MAX(lote_sync) AS l FROM public.vw_sihcli_rurh_concesiones WHERE " + w)
    qv = text("SELECT COUNT(*) FILTER (WHERE es_vigente) AS n, COALESCE(SUM(CASE WHEN es_vigente THEN q_vert_m3s ELSE 0 END),0) AS qv FROM public.vw_sihcli_rurh_vertimientos WHERE " + w)
    try:
        with eng.connect() as conn:
            rc = conn.execute(qc, par).mappings().first()
            rv = conn.execute(qv, par).mappings().first()
        if rc:
            out.update(n_conc=int(rc["n"] or 0), q_cons_m3s=float(rc["qc"] or 0), q_nocons_m3s=float(rc["qn"] or 0), lote=str(rc["l"] or "SIRH/CAR"))
        if rv:
            out.update(n_vert=int(rv["n"] or 0), q_vert_m3s=float(rv["qv"] or 0))
    except Exception:
        pass
    return out

rurh_terr = obtener_rurh_territorio_sql(nombre_zona, escala)
dem_rurh_m3s = float(rurh_terr["q_cons_m3s"])
st.session_state['total_concesiones'] = int(rurh_terr["n_conc"])
st.session_state['volumen_concesionado_m3s'] = float(dem_rurh_m3s)
st.session_state['total_vertimientos'] = int(rurh_terr["n_vert"])
st.session_state['volumen_vertimientos_m3s'] = float(rurh_terr["q_vert_m3s"])
demanda_m3s = max(demanda_domestica_m3s, dem_rurh_m3s) if dem_rurh_m3s > 0 else demanda_domestica_m3s

st.session_state['demanda_total_m3s'] = demanda_m3s
st.session_state['poblacion_servida'] = pob_total
st.session_state['zona_activa_global'] = nombre_zona 

# Evaluar si tenemos sincronización perfecta
# 🚀 FIX: Rescate seguro de variables de estado
origen_demo = locals().get('origen_demo', False)
origen_pecu = locals().get('origen_pecu', False)
origen_hidro = locals().get('origen_hidro', False)

if origen_demo and origen_pecu and origen_hidro:
    st.success(f"✅ **Sincronización Perfecta:** RURH/SIRH en línea — 💧 **{rurh_terr['n_conc']:,}** conc. vig. (**{dem_rurh_m3s:,.3f} m³/s** cons. · {rurh_terr['q_nocons_m3s']:,.2f} m³/s no cons.) | 🚱 **{rurh_terr['n_vert']:,}** vert. vig. (**{rurh_terr['q_vert_m3s']:,.3f} m³/s**) · `{rurh_terr['lote']}`.")
    origen_carga = "Modelación SQL Exacta"
else:
    st.warning(f"⚠️ **Sincronización Parcial:** Faltan datos en uno de los motores para '{nombre_zona}'. Se han activado valores refugio.")
    origen_carga = "Datos de Emergencia"

# 🔌 CONEXIÓN EN VIVO CON NOAA CPC (ONI Y PROBABILIDADES TRIMESTRALES)
oni_vivo_td = 3.25
fase_noaa_td = "El Niño (Súper Fuerte)"
prob_nino_td, prob_neutro_td, prob_nina_td = 92.0, 8.0, 0.0
trimestre_noaa_td = "OND"

try:
    from modules.climate_api import get_live_oni_data, get_iri_enso_forecast
    df_oni_td, _ = get_live_oni_data()
    if df_oni_td is not None and not df_oni_td.empty:
        oni_vivo_td = float(df_oni_td['anomalia_oni'].iloc[-1])
        f_txt = str(df_oni_td['fase_enso'].iloc[-1])
        c_txt = str(df_oni_td['categoria'].iloc[-1])
        fase_noaa_td = f"El {f_txt} ({c_txt})" if f_txt in ["Niño", "Niña"] else "Neutro (Normal)"
    df_prob_td, _ = get_iri_enso_forecast()
    if df_prob_td is not None and not df_prob_td.empty:
        trimestre_noaa_td = str(df_prob_td['Trimestre'].iloc[0])
        prob_nino_td = float(df_prob_td['El Niño'].iloc[0])
        prob_neutro_td = float(df_prob_td['Neutral'].iloc[0])
        prob_nina_td = float(df_prob_td['La Niña'].iloc[0])
except Exception:
    pass

# Guardamos en session_state para que el Manifiesto Word (.docx) lea los datos oficiales NOAA CPC
st.session_state['aleph_iri_nino'] = prob_nino_td
st.session_state['aleph_iri_neutro'] = prob_neutro_td
st.session_state['aleph_iri_nina'] = prob_nina_td
st.session_state['aleph_iri_trimestre'] = trimestre_noaa_td
st.session_state['aleph_oni_vivo'] = oni_vivo_td
st.session_state['aleph_fase_noaa'] = fase_noaa_td

# Cálculo automático del impacto hidrológico ENSO sugerido según anomalía ONI vigente
impacto_enso_sugerido = int(np.clip(round(oni_vivo_td * 11.0, 0), 0, 45)) if oni_vivo_td >= 0.5 else 0

with st.expander("🎛️ Simulación de Escenarios (Variables de Decisión y Pulso NOAA CPC)", expanded=False):
    c_sim1, c_sim2, c_sim3 = st.columns(3)
    impacto_cc = c_sim1.slider("📉 Reducción Oferta por Cambio Climático (%):", 0, 80, 0, step=5)
    impacto_enso = c_sim2.slider(
        f"🌊 Castigo por ENSO Activo (ONI {oni_vivo_td:+.2f}°C) %:",
        0, 60, impacto_enso_sugerido, step=5,
        help="Reducción de oferta superficial por anomalía térmica en el Pacífico Ecuatorial (NOAA CPC)."
    )
    mitigacion_dbo = c_sim3.slider("🌿 Mitigación de Cargas (SbN + PTAR) %:", 0, 100, 0, step=5)

# 🚀 FIX 2: CÁLCULO REALISTA DE OFERTA (CAUDAL ECOLÓGICO + CAMBIO CLIMÁTICO + ENSO EN VIVO)
oferta_nominal = st.session_state.get('aleph_oferta_m3s', 0.0)
oferta_utilizable = oferta_nominal * 0.75  # Descuento del 25% de Caudal Ecológico

recarga_base_mm = st.session_state.get('aleph_recarga_mm', 0.0)
area_cuenca_km2 = st.session_state.get('aleph_area_km2', 0.0)

impacto_cc = locals().get('impacto_cc', 0.0)
impacto_enso = locals().get('impacto_enso', 0.0)
demanda_m3s = locals().get('demanda_m3s', 0.0)

oferta_anual_m3 = (oferta_utilizable * 31536000) * (1.0 - (impacto_cc / 100.0)) * (1.0 - (impacto_enso / 100.0))
recarga_anual_m3 = recarga_base_mm * area_cuenca_km2 * 1000 * (1.0 - (impacto_enso / 200.0))
consumo_anual_m3 = demanda_m3s * 31536000

# Modelación de Calidad (DBO5)
pob_total = st.session_state.get('aleph_pob_total', 0.0)
bovinos = st.session_state.get('ica_bovinos_calc_met', 0.0)
porcinos = st.session_state.get('ica_porcinos_calc_met', 0.0)

# Carga metabólica base estimada (kg DBO5/día -> Ton/año):
# ~50 g/hab-día, ~400 g/bovino-día (escorrentía efectiva), ~150 g/porcino-día
proxy_carga = ((pob_total * 0.050) + (bovinos * 0.40) + (porcinos * 0.15)) * 365.0 / 1000.0

calidad_misma_zona = (
    str(st.session_state.get('sihcli_calidad_territorio', '')).strip().upper() == str(nombre_zona).strip().upper()
)
carga_sesion_raw = st.session_state.get('carga_dbo_total_ton', None)

if calidad_misma_zona and carga_sesion_raw is not None and float(carga_sesion_raw) > 0.0:
    carga_total_ton = float(carga_sesion_raw)
    fuente_dbo_td = "Simulador Calidad y Vertimientos (Enlazado)"
else:
    carga_total_ton = float(proxy_carga if proxy_carga > 0.0 else 0.0)
    fuente_dbo_td = "Estimación Metabólica (Población + Pecuario)"

mitigacion_dbo = locals().get('mitigacion_dbo', 0.0)
carga_final_rio_ton = carga_total_ton * (1.0 - (mitigacion_dbo / 100.0))
st.session_state['carga_dbo_total_ton'] = carga_total_ton

# Física de Concentración
caudal_critico_L_s = (oferta_anual_m3 / 31536000) * 1000 * 0.25
carga_mg_s = (carga_final_rio_ton * 1_000_000_000) / 31536000
concentracion_dbo_mg_l = carga_mg_s / caudal_critico_L_s if caudal_critico_L_s > 0.1 else 999.0

# 🎯 KPIs (Velocímetros)
import math
wei_ratio = consumo_anual_m3 / oferta_anual_m3 if oferta_anual_m3 > 0 else 1.0
ind_estres = max(0.0, min(100.0, 100.0 - (wei_ratio / 0.40) * 60))

bfi_ratio = recarga_anual_m3 / oferta_anual_m3 if oferta_anual_m3 > 0 else 0.0
factor_supervivencia = min(1.0, recarga_anual_m3 / consumo_anual_m3) if consumo_anual_m3 > 0 else 1.0
ind_resiliencia = max(0.0, min(100.0, (bfi_ratio / 0.70) * 100 * factor_supervivencia))

ind_calidad = max(0.0, min(100.0, 100 * math.exp(-0.07 * concentracion_dbo_mg_l)))
ind_neutralidad = 0.0 

estres_hidrico_porcentaje = wei_ratio * 100
st.session_state['estres_hidrico_global'] = estres_hidrico_porcentaje

# ==============================================================================
# 🔮 LA TRÍADA TEMPORAL DEL ALEPH (PASADO | PRESENTE | FUTURO)
# ==============================================================================
st.markdown(f"""
<div style="background: linear-gradient(135deg, #0f172a 0%, #1e293b 100%); color: #f8fafc; padding: 18px 22px; border-radius: 12px; border-left: 6px solid #38bdf8; margin-top: 12px; margin-bottom: 18px; box-shadow: 0 8px 20px -4px rgba(15, 23, 42, 0.25);">
    <div style="font-size: 0.80rem; text-transform: uppercase; letter-spacing: 0.08em; color: #38bdf8; font-weight: 700; margin-bottom: 8px;">
        🔮 El Aleph Territorial — Visión Simultánea de {nombre_zona}
    </div>
    <div style="display: grid; grid-template-columns: repeat(3, 1fr); gap: 18px; font-size: 0.88rem; line-height: 1.45;">
        <div style="border-right: 1px solid rgba(148, 163, 184, 0.25); padding-right: 14px;">
            <strong style="color: #93c5fd;">⏪ 1. PASADO (Memoria y Base Física)</strong><br>
            • <b>Cuenca / Unidad:</b> {area_cuenca_km2:,.1f} km² ({altitud_m:,.0f} msnm)<br>
            • <b>Climatología Histórica:</b> {lluvia_base_mm:,.0f} mm/año (Recarga: {recarga_base_mm:,.0f} mm)<br>
            • <b>Caudal Natural Medio:</b> {caudal_base_m3s:,.2f} m³/s (Q95: {q_min_real:,.2f} m³/s)
        </div>
        <div style="border-right: 1px solid rgba(148, 163, 184, 0.25); padding-right: 14px;">
            <strong style="color: #fcd34d;">⏺️ 2. PRESENTE (Pulso Activo {anio_actual})</strong><br>
            • <b>Pulso NOAA CPC ({trimestre_noaa_td}):</b> {fase_noaa_td} (ONI <code>{oni_vivo_td:+.2f}°C</code> | {prob_nino_td:.0f}% Niño)<br>
            • <b>Presión Metabólica:</b> {pob_total:,.0f} hab | Demanda: {demanda_m3s:,.2f} m³/s<br>
            • <b>Estrés Hídrico (WEI+):</b> {estres_hidrico_porcentaje:,.1f}% | <b>Carga DBO5:</b> {carga_total_ton:,.0f} Ton/a
        </div>
        <div>
            <strong style="color: #6ee7b7;">⏩ 3. FUTURO (Oráculo y Meta 2027–2050)</strong><br>
            • <b>Oferta Neta Ajustada:</b> {(oferta_anual_m3/31536000):,.2f} m³/s (-{impacto_enso}% ENSO, -25% Q.Eco)<br>
            • <b>Huella a Compensar (WRI):</b> {(consumo_anual_m3/1e6):,.2f} Mm³/año<br>
            • <b>Horizonte de Acción:</b> Choque (Evap/SUDS) + Estructural (SbN/PTAR/Biosólidos)
        </div>
    </div>
</div>
""", unsafe_allow_html=True)

# ==============================================================================
# 🗺️️ EL LIENZO TERRITORIAL (CONTEXTO GEOGRÁFICO Y SATELITAL)
# ==============================================================================
st.markdown("---")
st.markdown(f"## 📍 CONTEXTO GEOGRÁFICO: El Lienzo Territorial de {nombre_zona}")
st.info("Antes de analizar las métricas, observemos la realidad física del territorio: coberturas de suelo, relieve y presión antrópica monitoreada por satélite.")

# 📥 1. DESCARGA PREDIAL (Se mueve arriba para que el mapa lo use)
capas = {}
try:
    if gdf_zona is not None and not gdf_zona.empty:
        capas = load_context_layers(tuple(gdf_zona.total_bounds))
except Exception as e:
    pass

@st.cache_data(ttl=3600, show_spinner=False)
def obtener_predios_y_hectareas(_gdf_poligono, nombre_zona_txt):
    import requests, io, unicodedata
    import pandas as pd
    import geopandas as gpd

    def _limpiar_str(val):
        if pd.isna(val): return ""
        s = str(val).strip().upper()
        return ''.join(c for c in unicodedata.normalize('NFD', s) if unicodedata.category(c) != 'Mn')

    ha_calc, info_debug, gdf_predios_final = 0.0, "Descargando predios...", None 
    try:
        # Intentamos ambas rutas de bucket por seguridad (geojson y sihcli_maestros)
        urls = [
            "https://ldunpssoxvifemoyeuac.supabase.co/storage/v1/object/public/geojson/PrediosEjecutados.geojson",
            "https://ldunpssoxvifemoyeuac.supabase.co/storage/v1/object/public/sihcli_maestros/PrediosEjecutados.geojson"
        ]
        gdf_p = gpd.GeoDataFrame()
        for url_predios in urls:
            res = requests.get(url_predios, timeout=30)
            if res.status_code == 200:
                gdf_p = gpd.read_file(io.BytesIO(res.content))
                if not gdf_p.empty:
                    break

        if not gdf_p.empty:
            # 1. Asegurar WGS84 (EPSG:4326) y reparar geometrías inválidas (ej. predio PAVAS)
            if gdf_p.crs is None or gdf_p.crs.to_epsg() != 4326:
                gdf_p = gdf_p.set_crs(epsg=4326, allow_override=True).to_crs(epsg=4326)
            gdf_p['geometry'] = gdf_p.geometry.make_valid()

            zona_limpia = _limpiar_str(str(nombre_zona_txt).split(" - (")[0])
            col_mpio = next((c for c in gdf_p.columns if c.lower() == 'mpio_nombr'), None)
            col_area = next((c for c in gdf_p.columns if c.lower() == 'area'), None)

            recorte_exacto = gpd.GeoDataFrame()

            # 2. Cruce directo por nombre de Municipio (100% exacto para Medellín y demás municipios)
            if col_mpio and zona_limpia:
                mask_mpio = gdf_p[col_mpio].apply(_limpiar_str) == zona_limpia
                if mask_mpio.any():
                    recorte_exacto = gdf_p[mask_mpio].copy()

            # 3. Si es una Cuenca, Subregión, CAR o Departamento, aplicamos intersección espacial
            if recorte_exacto.empty and _gdf_poligono is not None and not _gdf_poligono.empty:
                gdf_z = _gdf_poligono.copy()
                if gdf_z.crs is None:
                    gdf_z.set_crs(epsg=4326, inplace=True)
                elif gdf_z.crs.to_epsg() != 4326:
                    gdf_z = gdf_z.to_crs(epsg=4326)
                
                gdf_p_3116 = gdf_p.to_crs(epsg=3116)
                gdf_z_3116 = gdf_z.to_crs(epsg=3116)
                gdf_z_3116['geometry'] = gdf_z_3116.geometry.make_valid().buffer(0)
                
                recorte_3116 = gpd.clip(gdf_p_3116, gdf_z_3116)
                if not recorte_3116.empty:
                    recorte_3116['area_clip_ha'] = recorte_3116.geometry.area / 10000.0
                    recorte_exacto = recorte_3116.to_crs(epsg=4326)

            # 4. Cálculo final de Hectáreas
            if not recorte_exacto.empty:
                if 'area_clip_ha' in recorte_exacto.columns:
                    ha_calc = float(recorte_exacto['area_clip_ha'].sum())
                elif col_area and col_area in recorte_exacto.columns:
                    ha_calc = float(pd.to_numeric(recorte_exacto[col_area], errors='coerce').fillna(0).sum())
                else:
                    ha_calc = float(recorte_exacto.to_crs(epsg=3116).geometry.area.sum() / 10000.0)

                info_debug = f"✅ CORTE EXACTO: {len(recorte_exacto)} predios operan en {nombre_zona_txt} ({ha_calc:,.1f} ha)."
                gdf_predios_final = recorte_exacto.to_crs(epsg=4326)
            else:
                info_debug = f"ℹ️ ZONA VIRGEN: Ningún predio cae dentro de {nombre_zona_txt}."
    except Exception as e: 
        info_debug = f"❌ ERROR: {e}"
    return ha_calc, info_debug, gdf_predios_final

with st.spinner("Sincronizando inventario predial de Supabase..."):
    ha_reales_sig, info_debug, gdf_predios_mapa = obtener_predios_y_hectareas(gdf_zona, nombre_zona)

# 🗺️ 2. EL MAPA SATELITAL
    with st.expander(f"🛰️ EXPLORADOR ESPACIAL Y COBERTURAS (Google Earth Engine): {nombre_zona}", expanded=True):
        if estres_hidrico_porcentaje > 80: color_alerta, opacidad_alerta = '#8B0000', 0.5
        elif estres_hidrico_porcentaje > 40: color_alerta, opacidad_alerta = '#E74C3C', 0.4
        elif estres_hidrico_porcentaje > 20: color_alerta, opacidad_alerta = '#F39C12', 0.3
        else: color_alerta, opacidad_alerta = '#3498DB', 0.2

        if gdf_zona is not None and not gdf_zona.empty:
            bounds = gdf_zona.total_bounds
            centro_x, centro_y = (bounds[0] + bounds[2]) / 2.0, (bounds[1] + bounds[3]) / 2.0
        else:
            centro_y, centro_x = 6.2442, -75.5812

        m = folium.Map(location=[centro_y, centro_x], zoom_start=11, tiles="OpenStreetMap")
        folium.TileLayer(tiles='https://mt1.google.com/vt/lyrs=s&x={x}&y={y}&z={z}', attr='Google', name='Google Satellite', overlay=False, control=True).add_to(m)
        
        # 🚀 FIX: Prevenir caída de Folium validando que gdf_zona exista, tenga datos y CRS válido
        if gdf_zona is not None and not gdf_zona.empty:
            gdf_zona_limpio = gdf_zona.dropna(subset=['geometry']).copy()
            if not gdf_zona_limpio.empty:
                if gdf_zona_limpio.crs is None:
                    gdf_zona_limpio.set_crs(epsg=4326, inplace=True)
                elif str(gdf_zona_limpio.crs).upper() != "EPSG:4326":
                    gdf_zona_limpio = gdf_zona_limpio.to_crs(epsg=4326)

                # Convertir posibles columnas Timestamp en gdf_zona_limpio
                for col in gdf_zona_limpio.select_dtypes(include=['datetime64', 'datetimetz']).columns:
                    gdf_zona_limpio[col] = gdf_zona_limpio[col].astype(str)

                folium.GeoJson(
                    gdf_zona_limpio,
                    name=f"Límite {nombre_zona}",
                    style_function=lambda x: {'fillColor': 'none', 'color': '#1E88E5', 'weight': 3}
                ).add_to(m)

        if gdf_predios_mapa is not None and not gdf_predios_mapa.empty:
            gdf_predios_limpio = gdf_predios_mapa.dropna(subset=['geometry']).copy()
            if not gdf_predios_limpio.empty:
                # 🛡️ FIX CRS: Blindaje idéntico para la capa de predios restaurados
                if gdf_predios_limpio.crs is None:
                    gdf_predios_limpio.set_crs(epsg=4326, inplace=True)
                elif str(gdf_predios_limpio.crs).upper() != "EPSG:4326":
                    gdf_predios_limpio = gdf_predios_limpio.to_crs(epsg=4326)
                    
                # 🚀 FIX: Convertir columnas de Fecha (Timestamp) a texto para que el mapa no colapse
                for col in gdf_predios_limpio.select_dtypes(include=['datetime64', 'datetimetz']).columns:
                    gdf_predios_limpio[col] = gdf_predios_limpio[col].astype(str)
                    
                folium.GeoJson(
                    gdf_predios_limpio, 
                    name="🟢 Áreas Restauradas (CV)", 
                    style_function=lambda x: {'fillColor': '#00ff00', 'color': '#003300', 'weight': 1, 'fillOpacity': 0.7}
                ).add_to(m)

        areas_data = [] 
        try:
            import ee
            credenciales_dict = dict(st.secrets["gcp_service_account"])
            credentials = ee.ServiceAccountCredentials(email=credenciales_dict["client_email"], key_data=credenciales_dict["private_key"])
            ee.Initialize(credentials, project=credenciales_dict.get("project_id", "sihclim-gee"))
            
            def add_ee_layer(self, ee_image_object, vis_params, name, show=True):
                map_id_dict = ee.Image(ee_image_object).getMapId(vis_params)
                folium.raster_layers.TileLayer(tiles=map_id_dict['tile_fetcher'].url_format, attr='Google Earth Engine', name=name, overlay=True, control=True, show=show).add_to(self)
            
            folium.Map.add_ee_layer = add_ee_layer
            
            with st.spinner("Optimizando memoria visual satelital..."):
                # 🚀 FIX ESTRUCTURAL GEE: Validación estricta del Polígono antes de invocar total_bounds
                if gdf_zona is not None and not gdf_zona.empty:
                    from shapely.geometry import box
                    minx, miny, maxx, maxy = gdf_zona.total_bounds
                    roi_ee = ee.Geometry(box(minx, miny, maxx, maxy).__geo_interface__)
                    
                    dw_coleccion = ee.ImageCollection('GOOGLE/DYNAMICWORLD/V1').filterBounds(roi_ee).filterDate('2023-01-01', '2024-01-01')
                    dw_imagen = dw_coleccion.select('label').mode().clip(roi_ee)
                    dw_vis = {'min': 0, 'max': 8, 'palette': ['#419BDF', '#397D49', '#88B053', '#7A87C6', '#E49635', '#DFC35A', '#C4281B', '#A59B8F', '#B39FE1']}
                    
                    m.add_ee_layer(dw_imagen, dw_vis, '🛰️ Uso de Suelo (Satélite IA)')
                    
                    dem = ee.Image("NASA/NASADEM_HGT/001").select('elevation').clip(roi_ee)
                    slope, hillshade = ee.Terrain.slope(dem), ee.Terrain.hillshade(dem, azimuth=315, elevation=45)
                    m.add_ee_layer(hillshade, {'min': 0, 'max': 255}, '⛰️ Relieve (Hillshade)', show=False)
                    m.add_ee_layer(dem, {'min': 1000, 'max': 3000, 'palette': ['#006600', '#002200', '#fff700', '#ab7634', '#c4d0ff', '#ffffff']}, '🆙 Elevación (Hipsometría)', show=False)
                    m.add_ee_layer(slope, {'min': 0, 'max': 45, 'palette': ['white', 'red']}, '⚠️ Mapa de Pendientes', show=False)
                else:
                    raise ValueError("Polígono de zona no disponible para inicializar el roi_ee.")

            with st.spinner("Calculando superficies satelitales en vivo..."):
                if gdf_zona is not None and not gdf_zona.empty:
                    area_image = ee.Image.pixelArea().addBands(dw_imagen)
                    roi_math = ee.Geometry(gdf_zona.geometry.simplify(0.01).unary_union.__geo_interface__)
                    areas_ee = area_image.reduceRegion(reducer=ee.Reducer.sum().group(groupField=1, groupName='clase'), geometry=roi_math, scale=50, maxPixels=1e10).getInfo()

                    nombres_clases = {0: "💧 Agua", 1: "🌳 Bosque", 2: "🌾 Pastos (Ganadería)", 4: "🚜 Cultivos (Agroindustria)", 5: "🌿 Matorrales", 6: "🏙️ Urbano", 7: "🟫 Suelo Desnudo"}
                    if 'groups' in areas_ee:
                        for grupo in areas_ee['groups']:
                            if int(grupo['clase']) in nombres_clases:
                                areas_data.append({"Cobertura": nombres_clases[int(grupo['clase'])], "Área (Ha)": grupo['sum'] / 10000.0})

        except Exception as e:
            st.warning(f"Aviso de Satélite: Modo local activado. No se cargaron capas GEE. ({e})")

        from branca.element import Template, MacroElement
        leyenda_html = """
        {% macro html(this, kwargs) %}
        <div id='maplegend' class='maplegend' style='position: absolute; z-index:9999; background-color:rgba(255, 255, 255, 0.9); border-radius:8px; padding: 15px; font-size:13px; right: 20px; bottom: 20px; box-shadow: 0 2px 6px rgba(0,0,0,0.15); pointer-events: auto;'>
        <h4 style='margin: 0 0 10px 0; font-size: 14px; color: #333;'>Coberturas de Suelo</h4>
        <ul style='list-style: none; padding: 0; margin: 0; color: #444;'>
            <li style='margin-bottom: 6px;'><span style='background:#419BDF; width: 16px; height: 16px; display: inline-block; margin-right: 8px;'></span>Agua</li>
            <li style='margin-bottom: 6px;'><span style='background:#397D49; width: 16px; height: 16px; display: inline-block; margin-right: 8px;'></span>Bosques</li>
            <li style='margin-bottom: 6px;'><span style='background:#E4A63F; width: 16px; height: 16px; display: inline-block; margin-right: 8px;'></span>Pastos</li>
            <li style='margin-bottom: 6px;'><span style='background:#A55194; width: 16px; height: 16px; display: inline-block; margin-right: 8px;'></span>Cultivos</li>
            <li style='margin-bottom: 6px;'><span style='background:#C4281B; width: 16px; height: 16px; display: inline-block; margin-right: 8px;'></span>Urbano</li>
        </ul></div>{% endmacro %}"""
        macro = MacroElement()
        macro._template = Template(leyenda_html)
        m.get_root().add_child(macro)
        
        # 🚀 FIX 3: Renderizado HTML puro para evadir el colapso de memoria
        from folium import plugins
        
        
        # Agregamos el control de capas y el botón de pantalla completa
        folium.LayerControl(position='topright').add_to(m)
        plugins.Fullscreen(position='topright', title='Pantalla Completa', title_cancel='Salir de Pantalla Completa').add_to(m)
        
        # Renderizamos el mapa directamente en el navegador (ADIÓS st_folium)
        from streamlit_folium import st_folium
        st_folium(m, use_container_width=True, height=550, returned_objects=[])

        # 🏷️ LEYENDA ESTILIZADA EN STREAMLIT (Nativa, Robusta y Elegante)
        leyenda_html = "<div style='background-color: #f8fafc; padding: 15px; border-radius: 8px; border: 1px solid #e2e8f0; display: flex; justify-content: space-between; gap: 20px; font-size: 0.85rem; margin-top: 5px;'><div style='flex: 2;'><strong style='color: #1e293b;'>🛰️ Coberturas (Dynamic World 10m):</strong><br><div style='margin-top: 5px; display: flex; flex-wrap: wrap; gap: 10px; color: #475569;'><span><span style='color:#419BDF;'>🟦</span> Agua</span><span><span style='color:#397D49;'>🟩</span> Bosques</span><span><span style='color:#E49635;'>🟨</span> Pastos</span><span><span style='color:#C4281B;'>🟥</span> Urbano / Infra.</span><span><span style='color:#88B053;'>🟩</span> Matorrales</span><span><span style='color:#7A87C6;'>🟪</span> Cultivos</span><span><span style='color:#DFC35A;'>🟫</span> Suelo Desnudo</span></div></div><div style='flex: 1; border-left: 1px solid #cbd5e1; padding-left: 20px;'><strong style='color: #1e293b;'>🆙 Elevación (msnm):</strong><br><div style='margin-top: 5px; background: linear-gradient(to right, #006600, #002200, #fff700, #ab7634, #c4d0ff, #ffffff); height: 8px; border-radius: 4px; width: 100%;'></div><div style='display: flex; justify-content: space-between; font-size: 0.7rem; color: #64748b; margin-top: 2px;'><span>1,000m</span><span>>3,000m</span></div></div><div style='flex: 1; border-left: 1px solid #cbd5e1; padding-left: 20px;'><strong style='color: #1e293b;'>⚠️ Pendientes:</strong><br><div style='margin-top: 5px; background: linear-gradient(to right, white, #ffcccc, red); height: 8px; border-radius: 4px; width: 100%; border: 1px solid #e2e8f0;'></div><div style='display: flex; justify-content: space-between; font-size: 0.7rem; color: #64748b; margin-top: 2px;'><span>0° (Plano)</span><span>45° (Fuerte)</span></div></div></div>"
        st.markdown(leyenda_html, unsafe_allow_html=True)

    # ==========================================
    # 5. MOSTRAR MÉTRICAS: NATURAL VS GESTIONADO
    # ==========================================
    st.markdown("<br>", unsafe_allow_html=True)
    st.markdown("### 🌍 Balance de Coberturas: Capital Natural vs. Capital Gestionado")
    
    # Ajustamos las columnas para incluir el Área Total (3.5 vs 1)
    c_met1, c_met2 = st.columns([3.5, 1])
    
    with c_met1:
        if areas_data:
            df_areas = pd.DataFrame(areas_data).sort_values(by="Área (Ha)", ascending=False).reset_index(drop=True)
            
            # 1. Calculamos el área total
            total_area_ha = df_areas['Área (Ha)'].sum()
            
            # 2. Creamos (N + 1) columnas para incluir el Área Total a la izquierda
            cols = st.columns(len(df_areas) + 1)
            
            # 3. Imprimimos el Área Total en la primera columna
            cols[0].metric(label="📐 Área Total", value=f"{total_area_ha:,.0f} ha")
            
            # 4. Imprimimos el resto de coberturas desplazadas una columna
            for idx, row in df_areas.iterrows(): 
                nombre_limpio = row['Cobertura'].split(' ')[1] if ' ' in row['Cobertura'] else row['Cobertura']
                cols[idx + 1].metric(label=f"🛰️ {nombre_limpio}", value=f"{row['Área (Ha)']:,.0f}")
        else:
            st.info("Métricas satelitales no disponibles para la zona actual.")
    
    with c_met2:
        ha_historicas = float(ha_reales_sig) if 'ha_reales_sig' in locals() else 0.0
        st.markdown(f"""
        <div style="background-color: #e8f8f5; padding: 10px; border-radius: 8px; border: 2px solid #2ecc71; text-align: center; box-shadow: 0 4px 6px rgba(0,0,0,0.05);">
            <div style="font-size: 0.85rem; color: #27ae60; margin-bottom: 5px;">🟢 Inversión Histórica (SIG)</div>
            <div style="font-size: 1.4rem; font-weight: bold; color: #1e8449;">{ha_historicas:,.1f} ha</div>
        </div>
        """, unsafe_allow_html=True)

    # ==============================================================================
    # 📍 PASO 1: LA FOTOGRAFÍA DEL PACIENTE (DIAGNÓSTICO BASE)
    # ==============================================================================
    st.markdown("---")
    st.markdown("## 📍 PASO 1: Diagnóstico Territorial Base")
    st.info("Sintetiza la presión poblacional (alcantarillados) y la presión geográfica (agroquímicos detectados en el mapa) para evaluar la salud del territorio.")
    
    col1, col2, col3, col4 = st.columns(4)
    with col1: st.metric("👥 Población Servida", f"{int(pob_total):,.0f} hab")
    with col2: st.metric("☣️ Carga Orgánica (DBO5)", f"{carga_total_ton:,.1f} Ton/año", "Fuentes Puntuales (Urbano)", delta_color="inverse")
    with col3:
        st.markdown(f"""
        <div style="background-color: white; padding: 10px; border-radius: 5px; border: 1px solid #eee; box-shadow: 1px 1px 3px rgba(0,0,0,0.05);">
            <div style="font-size: 0.85rem; color: #555; margin-bottom: 5px;">🐄 Presión Pecuaria Oficial</div>
            <div style="font-size: 1rem; font-weight: bold; color: #2c3e50;">🐮 {bovinos:,.0f} Bov | 🐷 {porcinos:,.0f} Por | 🐔 {aves:,.0f} Ave</div>
        </div>
        """, unsafe_allow_html=True)
    with col4: st.metric("⚠️ Estrés Hídrico Neto", f"{estres_hidrico_porcentaje:,.1f} %", "Crítico" if estres_hidrico_porcentaje > 40 else "Estable", delta_color="inverse")

    # ☠️ IMPACTO AGROQUÍMICO (HEREDANDO DEL SATÉLITE)
    st.markdown("#### ☠️ Impacto Agroquímico y Fuentes Difusas")
    
    # Lógica de respaldo invencible: Si Earth Engine funciona usa satélite, si no, usa estimación demográfica
    if areas_data:
        ha_cultivos = next((x["Área (Ha)"] for x in areas_data if "Cultivos" in x["Cobertura"]), 0.0)
        ha_pastos = next((x["Área (Ha)"] for x in areas_data if "Pastos" in x["Cobertura"]), 0.0)
        area_total_ha = sum([x["Área (Ha)"] for x in areas_data])
    else:
        # 🚀 FIX: Rescate de variables huérfanas
        bovinos = st.session_state.get('ica_bovinos_calc_met', locals().get('bovinos', 0.0))
        area_km2 = st.session_state.get('aleph_area_km2', locals().get('area_km2', 0.0))
        
        ha_pastos = bovinos / 1.5 if bovinos > 0 else 0
        ha_cultivos = (area_km2 * 100) * 0.15 if area_km2 > 0 else 0
        area_total_ha = area_km2 * 100
        
    carga_N_kg = (ha_cultivos * 28.5) + (ha_pastos * 9.2)
    carga_P_kg = (ha_cultivos * 5.8) + (ha_pastos * 1.5)
    pct_agricola = ((ha_cultivos + ha_pastos) / area_total_ha) * 100 if area_total_ha > 0 else 0
    ind_toxicidad = max(0.0, 100.0 - min(100.0, (pct_agricola / 45.0) * 100))
    
    # 🧠 ALTERACIÓN DEL NÚCLEO: Fusionamos Calidad (70% Gris/DBO5 + 30% Verde/Tóxicos)
    ind_calidad_integral = (ind_calidad * 0.70) + (ind_toxicidad * 0.30)
    ind_calidad = ind_calidad_integral 

    c_agro1, c_agro2, c_agro3 = st.columns([1, 1, 2])
    with c_agro1:
        st.metric("🌾 Nitrógeno (Eutrofización)", f"{carga_N_kg:,.0f} kg/a", "Escorrentía Agrícola", delta_color="inverse")
        st.metric("🥑 Fósforo Total", f"{carga_P_kg:,.0f} kg/a")
    with c_agro2:
        st.metric("🚜 Frontera Agropecuaria", f"{pct_agricola:.1f}%", "Densidad Crítica > 45%", delta_color="inverse")
        st.caption(f"Pastos: {ha_pastos:,.0f} ha | Cultivos: {ha_cultivos:,.0f} ha")
    with c_agro3:
        st.info("💡 **El Porqué de las SbN:** Esta carga tóxica es *difusa* (lavada por la lluvia). No viaja por alcantarillados, por ende, **no puede ser tratada por una PTAR (Infraestructura Gris)**. Su única solución es la inversión en **Infraestructura Verde** para que la naturaleza actúe como biofiltro.")

    st.markdown("<br>", unsafe_allow_html=True)
    
    # --- FUNCIONES DE RENDERIZADO VISUAL ---
    def evaluar_indice(valor, umbral_rojo, umbral_verde, invertido=False):
        if not invertido:
            if valor < umbral_rojo: return "🔴 CRÍTICO", "#c0392b"
            elif valor < umbral_verde: return "🟡 VULNERABLE", "#f39c12"
            else: return "🟢 ÓPTIMO", "#27ae60"
        else:
            if valor < umbral_verde: return "🟢 HOLGADO", "#27ae60"
            elif valor < umbral_rojo: return "🟡 MODERADO", "#f39c12"
            else: return "🔴 CRÍTICO", "#c0392b"

    def crear_velocimetro(valor, titulo, color_bar, umbral_rojo, umbral_verde, invertido=False):
        import plotly.graph_objects as go
        fig = go.Figure(go.Indicator(
            mode = "gauge+number", value = valor,
            number = {'suffix': "%", 'font': {'size': 24}}, title = {'text': titulo, 'font': {'size': 14}},
            gauge = {
                'axis': {'range': [None, 100], 'tickwidth': 1}, 'bar': {'color': color_bar}, 'bgcolor': "white",
                'steps': [
                    {'range': [0, umbral_rojo], 'color': "#ffcccb" if not invertido else "#e8f8f5"},
                    {'range': [umbral_rojo, umbral_verde], 'color': "#fff2cc"},
                    {'range': [umbral_verde, 100], 'color': "#e8f8f5" if not invertido else "#ffcccb"}
                ],
                'threshold': {'line': {'color': "black", 'width': 4}, 'thickness': 0.75, 'value': valor}
            }
        ))
        fig.update_layout(height=230, margin=dict(l=10, r=10, t=30, b=10), font_family="Georgia")
        return fig
    
    # --- RENDERIZADO DE LOS VELOCÍMETROS ---
    estres_gauge_val = min(100.0, estres_hidrico_porcentaje)
    
    # 💧 REGLA WRI: La Neutralidad Institucional Base usa solo el área gestionada en el SIG
    ha_gestionadas_base = float(ha_reales_sig) if 'ha_reales_sig' in locals() else 0.0
    volumen_repuesto_base = ha_gestionadas_base * 2500
    ind_neutralidad = min(100.0, (volumen_repuesto_base / consumo_anual_m3) * 100) if consumo_anual_m3 > 0 else 0.0
    
    col_g1, col_g2, col_g3, col_g4 = st.columns(4)
    
    est_neu, col_neu = evaluar_indice(ind_neutralidad, 40, 80)
    est_res, col_res = evaluar_indice(ind_resiliencia, 30, 70)
    est_est, col_est = evaluar_indice(estres_hidrico_porcentaje, 40, 20, invertido=True) 
    est_cal, col_cal = evaluar_indice(ind_calidad_integral, 40, 70)

    with col_g1: 
        st.plotly_chart(crear_velocimetro(ind_neutralidad, "Neutralidad (Actual)", "#2ecc71", 40, 80), width="stretch")
        st.markdown(f"<h4 style='text-align: center; color: {col_neu}; margin-top:-20px;'>{est_neu}</h4>", unsafe_allow_html=True)
    with col_g2: 
        st.plotly_chart(crear_velocimetro(ind_resiliencia, "Resiliencia Estructural", "#3498db", 30, 70), width="stretch")
        st.markdown(f"<h4 style='text-align: center; color: {col_res}; margin-top:-20px;'>{est_res}</h4>", unsafe_allow_html=True)
    with col_g3: 
        st.plotly_chart(crear_velocimetro(estres_gauge_val, "Nivel de Estrés", "#e74c3c", 20, 40, invertido=True), width="stretch")
        st.markdown(f"<h4 style='text-align: center; color: {col_est}; margin-top:-20px;'>{est_est}</h4>", unsafe_allow_html=True)
    with col_g4:
        st.plotly_chart(crear_velocimetro(ind_calidad_integral, "Calidad (DBO + Tóxicos)", "#9b59b6", 40, 70), width="stretch")
        st.markdown(f"<h4 style='text-align: center; color: {col_cal}; margin-top:-20px;'>{est_cal}</h4>", unsafe_allow_html=True)

    # ==============================================================================
    # 📍 PASO 2: LA PRUEBA DE ESTRÉS (RIESGOS FÍSICOS Y CLIMÁTICOS)
    # ==============================================================================
    st.markdown("---")
    st.markdown("## 📍 PASO 2: Prueba de Estrés (Riesgos)")
    
    col_mat1, col_mat2 = st.columns([1, 1.5])
    
    with col_mat1:
        st.markdown("#### ⛈️ Inyección de Estrés Físico (Avalancha)")
        activar_tormenta_local = st.toggle("Activar Control Manual de Avenida Torrencial")
        
        if activar_tormenta_local:
            lodo_total_m3 = st.slider("Magnitud del Deslizamiento (m³ de Lodo):", min_value=0.0, max_value=250000.0, value=85000.0, step=5000.0)
            sobrecosto_ptap = lodo_total_m3 * 0.4 
            st.session_state['eco_lodo_total_m3'] = lodo_total_m3
            st.session_state['eco_sobrecosto_usd'] = sobrecosto_ptap
        else:
            lodo_total_m3 = st.session_state.get('eco_lodo_total_m3', 0.0)
            sobrecosto_ptap = st.session_state.get('eco_sobrecosto_usd', 0.0)
            
        penalidad_lodo = (lodo_total_m3 / 100000.0) * 100
        resiliencia_real = max(0.0, ind_resiliencia - penalidad_lodo)
        
        ishi_final = (ind_estres + ind_calidad + resiliencia_real + ind_neutralidad) / 4
        
        st.metric("🎯 ISHI Global Base", f"{ishi_final:.1f}%", "Estado Pre-Inversión")
        if lodo_total_m3 > 0:
            st.warning(f"⚠️ **Riesgo Físico Activo:** La tormenta inyectó **{lodo_total_m3:,.0f} m³** de sedimentos. Sobrecosto PTAP: **${sobrecosto_ptap:,.0f} USD**.")
            
    with col_mat2:
        st.markdown("#### 🌊 Fotografía Radial")
        st.info("💡 Este es el perfil de salud actual. En el Paso 4 evaluaremos cómo las inversiones logran expandirlo.")
        import plotly.graph_objects as go
        fig_radar = go.Figure()
        fig_radar.add_trace(go.Scatterpolar(
            r=[estres_gauge_val, ind_calidad, resiliencia_real, ind_neutralidad, estres_gauge_val],
            theta=['Abastecimiento (Estrés)', 'Calidad (DBO)', 'Resiliencia (Física)', 'Neutralidad (Huella)', 'Abastecimiento (Estrés)'],
            fill='toself', fillcolor='rgba(231, 76, 60, 0.15)', line=dict(color='#e74c3c', width=2, dash='dot'),
            name=f'Línea Base ({ishi_final:.1f}%)'
        ))
        fig_radar.update_layout(polar=dict(radialaxis=dict(visible=True, range=[0, 100])), showlegend=True, legend=dict(orientation="h", y=-0.2, x=0.5, xanchor="center"), height=300, margin=dict(t=30, b=30, l=40, r=40))
        st.plotly_chart(fig_radar, width="stretch")

    # ==============================================================================
    # 📥 PRE-PROCESAMIENTO Y DESCARGA PREDIAL (YA CALCULADO EN EL LIENZO SUPERIOR)
    # ==============================================================================
    # Reutilizamos 'capas', 'ha_reales_sig' y 'gdf_predios_mapa' calculados en el Lienzo Territorial
    if 'ha_reales_sig' not in locals():
        ha_reales_sig, info_debug, gdf_predios_mapa = obtener_predios_y_hectareas(gdf_zona, nombre_zona)

    # ==============================================================================
    # 📍 PASO 3: INGENIERÍA DE SOLUCIONES (SIMULADOR FÍSICO WRI)
    # ==============================================================================
    st.markdown("---")
    st.markdown("## 📍 PASO 3: Ingeniería de Soluciones (Física del Territorio)")
    st.info("Transforma las métricas biofísicas en indicadores estandarizados de ingeniería, simula portafolios de intervención y visualiza el impacto volumétrico real antes de asignar presupuesto financiero.")
    
    st.markdown(f"#### 🌲 1. Simulación de Beneficios Volumétricos (SbN) en: **{nombre_zona}**")
    
    st.info("💡 **Regla de Contabilidad WRI (VWBA):** Para el cierre de brechas financieras (Neutralidad), el modelo solo reconoce el volumen de agua generado por el *Capital Gestionado* (Áreas SIG de conservación histórica) y las nuevas inversiones simuladas.")
    
    # El cálculo financiero base es ESTRICTAMENTE lo gestionado en el SIG
    ha_base_calculo = float(ha_reales_sig) if 'ha_reales_sig' in locals() else 0.0
    
    ha_riparias_potenciales = 0.0
    sumar_riparias = False
    df_str = st.session_state.get('geomorfo_strahler_df')
    
    if df_str is not None and not df_str.empty:
        st.markdown("<br>", unsafe_allow_html=True)
        with st.container(border=True):
            st.markdown("🌿 **Infraestructura Verde: Potencial Ripario (Conectado a Biodiversidad)**")
            anillos = st.session_state.get('multi_rings', [10, 20, 30])
            escenario_nombres = [f"🔴 Escenario Mínimo Normativo ({anillos[0]}m)", f"🟡 Escenario Ideal Recomendado ({anillos[1]}m)", f"🟢 Escenario Óptimo Ecológico ({anillos[2]}m)"]
            if 'aleph_twi_umbral' in st.session_state:
                st.success("🧠 **Nexo Físico Activo:** Integrando zona de amenaza de inundación/avalancha como área de restauración prioritaria.")
            cr1, cr2, cr3 = st.columns(3)
            escenario_sel = cr1.selectbox("Selecciona Escenario a Financiar en WRI:", escenario_nombres, index=1, key="td_sel_rip")
            idx_sel = escenario_nombres.index(escenario_sel)
            ancho_buffer = anillos[idx_sel]
            longitud_total_km = df_str['Longitud_Km'].sum()
            cr2.metric("Longitud de Cauces", f"{longitud_total_km:,.2f} km")
            ha_riparias_potenciales = (longitud_total_km * 1000 * (ancho_buffer * 2)) / 10000.0
            cr3.metric("Potencial Ripario (SbN)", f"{ha_riparias_potenciales:,.1f} ha")
            sumar_riparias = st.checkbox("📥 Incorporar estas hectáreas riparias a la simulación financiera WRI", value=True, key="td_sumar_rip")
    else:
        st.info("💡 **Tip:** Usa el motor de Geomorfología para detectar la red de drenaje y luego la página de Biodiversidad para definir los anillos de protección.")
    
    st.markdown("<br>", unsafe_allow_html=True)
    c_inv1, c_inv2, c_inv3 = st.columns(3)
    with c_inv1:
        st.metric("✅ Área Conservada (Base SIG)", f"{ha_reales_sig:,.1f} ha")
        ha_simuladas = st.number_input("➕ Adicionar Hectáreas Extra (Manual):", min_value=0.0, value=0.0, step=10.0, key="td_ha_sim")
        ha_total = ha_base_calculo + ha_simuladas + (ha_riparias_potenciales if sumar_riparias else 0.0)
        beneficio_restauracion_m3 = ha_total * 2500 
    with c_inv2:
        sist_saneamiento = st.number_input("Sistemas Tratamiento (STAM/PTAR):", min_value=0, value=50, step=5, key="td_stam")
        beneficio_calidad_m3 = sist_saneamiento * 1200
    with c_inv3:
        volumen_repuesto_m3 = beneficio_restauracion_m3 + beneficio_calidad_m3
        st.metric("💧 Agua 'Devuelta' (VWBA)", f"{volumen_repuesto_m3:,.0f} m³/año", "Impacto total simulado")
        
    with st.container(border=True):
        st.markdown("#### ⚖️ Dinámica de Regulación Eco-Hidrológica (Source-to-Tap)")
        st.markdown("Integración de la termodinámica del ecosistema. **Nota:** Este diagrama físico sí utiliza la totalidad del *Capital Natural* detectado por el satélite (Bosques + Matorrales) más las nuevas áreas simuladas.")
        
        # Rescatamos el bosque total del satélite para la física del agua
        if 'areas_data' in locals() and areas_data:
            ha_bosque_sat = next((x["Área (Ha)"] for x in areas_data if "Bosque" in x["Cobertura"]), 0.0)
            ha_matorral_sat = next((x["Área (Ha)"] for x in areas_data if "Matorrales" in x["Cobertura"]), 0.0)
        else:
            ha_bosque_sat, ha_matorral_sat = 0.0, 0.0
            
        ha_fisica_total = ha_bosque_sat + ha_matorral_sat + ha_simuladas + (ha_riparias_potenciales if sumar_riparias else 0.0)
        
        area_cuenca_ha = area_km2 * 100                            
        pct_bosque = min(1.0, ha_fisica_total / area_cuenca_ha) if area_cuenca_ha > 0 else 0
        
        if area_km2 > 0:
            ppt_mm_estimada = (oferta_anual_m3 / (area_km2 * 1000)) * 2.5
            vol_lluvia_total = ppt_mm_estimada * area_km2 * 1000
        else:
            ppt_mm_estimada = 0.0
            vol_lluvia_total = 0.0     
            
        eficiencia_dosel_max = st.session_state.get('bio_eficiencia_retencion_pct', 25.0) / 100.0
        pct_intercepcion = 0.05 + ((eficiencia_dosel_max - 0.05) * pct_bosque)
        vol_intercepcion = vol_lluvia_total * pct_intercepcion
        pct_etp = 0.35 + (0.10 * pct_bosque)
        vol_etp = vol_lluvia_total * pct_etp
        vol_al_suelo = vol_lluvia_total - vol_intercepcion - vol_etp
        pct_infiltracion = 0.20 + (0.50 * pct_bosque)
        vol_infiltracion = vol_al_suelo * pct_infiltracion
        vol_escorrentia = vol_al_suelo - vol_infiltracion
        
        labels = ["<b>Lluvia Total</b>", "<b>Retención del Dosel (Hojas)</b>", "<b>Evapotranspiración (ETP)</b>", "<b>Escorrentía Rápida (Riesgo)</b>", "<b>Infiltración (Acuífero)</b>", "<b>Flujo Base (Oferta Segura)</b>"]
        source = [0, 0, 0, 0, 4]
        target = [1, 2, 3, 4, 5]
        value = [vol_intercepcion, vol_etp, vol_escorrentia, vol_infiltracion, vol_infiltracion]
        color_links = ["rgba(46, 204, 113, 0.5)", "rgba(241, 196, 15, 0.4)", "rgba(231, 76, 60, 0.6)", "rgba(52, 152, 219, 0.4)", "rgba(41, 128, 185, 0.6)"]
        
        import plotly.graph_objects as go
        fig_sankey = go.Figure(data=[go.Sankey(
            valueformat=".0f", valuesuffix=" m³/año", textfont=dict(size=14, color="#000000", family="Georgia, serif"),
            node=dict(pad=25, thickness=25, line=dict(color="black", width=0.5), label=labels, color=["#34495e", "#2ecc71", "#f39c12", "#e74c3c", "#3498db", "#2980b9"]),
            link=dict(source=source, target=target, value=value, color=color_links)
        )])
        fig_sankey.update_layout(height=420, margin=dict(l=20, r=20, t=30, b=20), font_family="Georgia")
        
        c_sk1, c_sk2 = st.columns([1, 2.5])
        with c_sk1:
            st.metric("🌧️ Lluvia Total", f"{vol_lluvia_total/1e6:,.1f} Mm³")
            st.metric("🍃 Agua Retenida en Dosel", f"{vol_intercepcion/1e6:,.1f} Mm³", "Regulación microclimática", delta_color="normal")
            st.metric("💧 Oferta Regulada (Infiltrada)", f"{vol_infiltracion/1e6:,.1f} Mm³", "Trasladada al flujo base", delta_color="normal")
            st.caption("A mayor inversión en área conservada (SbN), aumenta la intercepción foliar y la infiltración, reduciendo drásticamente la vena roja de escorrentía rápida.")
        with c_sk2:
            st.plotly_chart(fig_sankey, width="stretch")
            
    st.markdown("---")
    st.markdown(f"#### 💼 2. Portafolios de Intervención Multi-Objetivo")

    # Portafolio 1: Cantidad (4 Vías: SbN + Saneamiento + Eficiencia + Control Evaporación/SUDS)
    with st.container(border=True):
        st.markdown("🎯 **Portafolio 1: Neutralidad Volumétrica y Choque Climático (4 Vías: Largo, Mediano y Corto Plazo)**")
        col_m1, col_m2 = st.columns([1, 2.5])
        with col_m1:
            meta_neutralidad = st.slider("Meta Neutralidad (%)", 10.0, 100.0, 100.0, 5.0, key="td_meta_n")
            costo_ha = st.number_input("🌲 Restauración SbN (1 ha) [M COP]:", value=8.5, step=0.5, key="td_c_ha")
            costo_stam_n = st.number_input("🚽 Saneamiento (1 STAM) [M COP]:", value=15.0, step=1.0, key="td_c_stamn")
            costo_lps = st.number_input("🚰 Eficiencia Redes (1 L/s) [M COP]:", value=120.0, step=10.0, key="td_c_lps")
            costo_evap_ha = st.number_input(
                "☀️ Control Evap. Embalse (1 ha cubierta) [M COP]:",
                value=630.0, step=20.0, key="td_c_evap",
                help="Cobertura modular/esferas (~$150k USD/ha = $630M COP/ha). Salva ~12,500 m³/ha/año de forma inmediata (2-6 semanas)."
            )
        with col_m2:
            vol_requerido_m3 = (meta_neutralidad / 100.0) * consumo_anual_m3
            brecha_m3 = vol_requerido_m3 - volumen_repuesto_m3
            ha_proyectos_simulados = ha_simuladas + (ha_riparias_potenciales if sumar_riparias else 0.0)
            costo_proyectos_simulados = ha_proyectos_simulados * costo_ha
            
            if brecha_m3 <= 0: 
                st.success("✅ ¡Se cumple la meta de Neutralidad Volumétrica con la cobertura natural y/o proyectos simulados!")
                st.info(f"💰 Inversión en proyectos simulados (SbN): **${costo_proyectos_simulados:,.0f} M COP** (~${costo_proyectos_simulados/4200:,.2f} M USD)")
            else:
                st.warning(f"⚠️ Faltan compensar **{brecha_m3/1e6:,.2f} Millones de m³/año**.")
                ce_sbn = (costo_ha * 1_000_000) / 2500.0
                ce_stam = (costo_stam_n * 1_000_000) / 1200.0
                ce_lps = (costo_lps * 1_000_000) / 31536.0
                ce_evap = (costo_evap_ha * 1_000_000) / 12500.0
                st.markdown(
                    f"<div style='font-size:0.85rem; color:#475569; margin-bottom:10px;'>"
                    f"<b>CAPEX Unitario por m³/año restituido:</b> "
                    f"🌲 SbN (Largo Plazo): <span style='color:#16a34a; font-weight:bold;'>${ce_sbn:,.0f}</span> | "
                    f"🚰 Eficiencia (Mediano): <span style='color:#d97706; font-weight:bold;'>${ce_lps:,.0f}</span> | "
                    f"🚽 STAM: <span style='color:#dc2626; font-weight:bold;'>${ce_stam:,.0f}</span> | "
                    f"☀️ Anti-Evap (Choque Inmediato): <span style='color:#0284c7; font-weight:bold;'>${ce_evap:,.0f}</span>"
                    f"</div>",
                    unsafe_allow_html=True
                )
                optimo_p1 = st.toggle("🪄 Activar Portafolio Óptimo Multi-Horizonte (SbN + Eficiencia + Anti-Evaporación + STAM)", key="td_opt_p1")
                cmix1, cmix2, cmix3, cmix4 = st.columns(4)
                if optimo_p1:
                    st.info("Algoritmo activo: Combina 55% Restauración SbN (esponja estructural), 25% Eficiencia de acueductos, 15% Blindaje Anti-Evaporación (respuesta inmediata ante El Niño) y 5% STAM.")
                    pct_a = cmix1.number_input("% Restauración SbN", 0, 100, 55, disabled=True)
                    pct_b = cmix2.number_input("% Saneamiento STAM", 0, 100, 5, disabled=True)
                    pct_c = cmix3.number_input("% Eficiencia Redes", 0, 100, 25, disabled=True)
                    pct_d = cmix4.number_input("% Control Evap.", 0, 100, 15, disabled=True)
                else:
                    pct_a = cmix1.number_input("% Restauración SbN", 0, 100, 40)
                    pct_b = cmix2.number_input("% Saneamiento STAM", 0, 100, 25)
                    pct_c = cmix3.number_input("% Eficiencia Redes", 0, 100, 20)
                    pct_d = cmix4.number_input("% Control Evap.", 0, 100, 15)
                if (pct_a + pct_b + pct_c + pct_d) == 100:
                    ha_req = (brecha_m3 * (pct_a / 100.0)) / 2500.0
                    stam_req = (brecha_m3 * (pct_b / 100.0)) / 1200.0
                    lps_req = ((brecha_m3 * (pct_c / 100.0)) * 1000.0) / 31536000.0
                    ha_evap_req = (brecha_m3 * (pct_d / 100.0)) / 12500.0
                    inv_brecha = (ha_req * costo_ha) + (stam_req * costo_stam_n) + (lps_req * costo_lps) + (ha_evap_req * costo_evap_ha)
                    inv_total = inv_brecha + costo_proyectos_simulados
                    co1, co2, co3, co4, co5 = st.columns(5)
                    co1.metric("🌲 Restaurar Total", f"{(ha_req + ha_proyectos_simulados):,.1f} ha", "Largo Plazo")
                    co2.metric("🚽 STAM", f"{stam_req:,.0f} unds", "Mediano Plazo")
                    co3.metric("🚰 Eficiencia", f"{lps_req:,.1f} L/s", "Mediano Plazo")
                    co4.metric("☀️ Cubiertas Evap.", f"{ha_evap_req:,.1f} ha", "Choque (2-6 sem)")
                    co5.metric("💰 INVERSIÓN TOTAL", f"${inv_total:,.0f} M COP", f"~${inv_total/4200:,.2f} M USD", delta_color="off")
                else:
                    st.error("La suma de los 4 porcentajes debe ser exactamente 100%.")

    # Portafolio 2: Calidad y Economía Circular (Biosólidos)
    with st.container(border=True):
        st.markdown("🎯 **Portafolio 2: Remoción de Cargas (DBO5) y Economía Circular de Biosólidos**")
        col_c1, col_c2 = st.columns([1, 2.5])
        with col_c1:
            meta_remocion = st.slider("Meta Remoción DBO (%)", 10.0, 100.0, 85.0, 5.0, key="td_meta_c")
            costo_ptar = st.number_input("PTAR (1 Ton/a) [M COP]:", value=150.0, step=10.0, key="td_c_ptar")
            costo_stam_c = st.number_input("STAM (1 Ton/a) [M COP]:", value=45.0, step=5.0, key="td_c_stamc")
            costo_sbn_c = st.number_input("SbN Biofiltros (1 Ton/a) [M COP]:", value=12.0, step=2.0, key="td_c_sbn_c")
        with col_c2:
            carga_objetivo = (meta_remocion / 100.0) * carga_total_ton
            brecha_ton = carga_objetivo - (sist_saneamiento * 0.5) 
            if brecha_ton <= 0:
                st.success("✅ ¡Meta de Remoción de Cargas alcanzada con la simulación!")
            else:
                st.warning(f"⚠️ Faltan remover **{brecha_ton:,.1f} Ton/año** de DBO5.")
                st.markdown(f"<div style='font-size:0.85rem; color:#666; margin-bottom:10px;'><b>Costo Marginal por Tonelada DBO5:</b> 🌿 SbN Biofiltros: <span style='color:green;'>${costo_sbn_c}M</span> | 🏡 STAM Rural: <span style='color:orange;'>${costo_stam_c}M</span> | 🏙️ PTAR: <span style='color:red;'>${costo_ptar}M</span></div>", unsafe_allow_html=True)
                optimo_p2 = st.toggle("🪄 Activar Óptimo Técnico-Financiero y Cierre de Ciclo Biogeoquímico", key="td_opt_p2")
                cmc1, cmc2, cmc3 = st.columns(3)
                if optimo_p2:
                    st.info("Algoritmo activo: Prioriza Biofiltros SbN (60%) por su ahorro, combinados con STAM rural (30%) y 10% en PTAR con aprovechamiento de biosólidos.")
                    pct_ptar = cmc1.number_input("% Cierre vía PTAR", 0, 100, 10, disabled=True)
                    pct_stam_c = cmc2.number_input("% Cierre vía STAM", 0, 100, 30, disabled=True)
                    pct_sbn_c = cmc3.number_input("% Cierre vía SbN", 0, 100, 60, disabled=True)
                else:
                    pct_ptar = cmc1.number_input("% Cierre vía PTAR", 0, 100, 50)
                    pct_stam_c = cmc2.number_input("% Cierre vía STAM", 0, 100, 30)
                    pct_sbn_c = cmc3.number_input("% Cierre vía SbN", 0, 100, 20)
                if (pct_ptar + pct_stam_c + pct_sbn_c) == 100:
                    t_ptar = brecha_ton * (pct_ptar / 100.0)
                    t_stam = brecha_ton * (pct_stam_c / 100.0)
                    t_sbn = brecha_ton * (pct_sbn_c / 100.0)
                    inv_tot_c = (t_ptar * costo_ptar) + (t_stam * costo_stam_c) + (t_sbn * costo_sbn_c)
                    
                    # ♻️ Cierre de Ciclo Biogeoquímico: Generación y aprovechamiento de Biosólidos
                    # Por cada Ton de DBO5 tratada en PTAR/STAM se generan ~0.85 Ton de biosólidos estabilizados (base seca)
                    ton_biosolidos_anual = (t_ptar + t_stam) * 0.85
                    ha_suelo_enmendadas = ton_biosolidos_anual / 15.0  # Dosis agronómica media: 15 Ton/ha
                    ahorro_fertilizantes_mcop = ha_suelo_enmendadas * 1.85  # Sustitución NPK + mejora retención humedad
                    
                    coc1, coc2, coc3, coc4, coc5 = st.columns(5)
                    coc1.metric("🏙️ PTAR", f"{t_ptar:,.0f} Ton")
                    coc2.metric("🏡 STAM Rural", f"{t_stam:,.0f} Ton")
                    coc3.metric("🌿 SbN Biofiltros", f"{t_sbn:,.0f} Ton")
                    coc4.metric("♻️ Biosólidos Útiles", f"{ton_biosolidos_anual:,.0f} Ton/a", f"Enmiendan {ha_suelo_enmendadas:,.0f} ha")
                    coc5.metric("💰 INVERSIÓN CALIDAD", f"${inv_tot_c:,.0f} M COP", f"Retorno Circular: ${ahorro_fertilizantes_mcop:,.0f}M/a", delta_color="normal")
                else:
                    st.error("La suma debe ser exactamente 100%.")

    st.markdown("---")
    st.markdown("#### 🚀 Impacto Físico Proyectado")
    st.info("Estos son los nuevos niveles de salud territorial si se implementan las hectáreas y plantas de tratamiento modeladas arriba.")
    
    caudal_oferta_L_s = (oferta_anual_m3 / 31536000) * 1000 
    carga_removida_sim = sist_saneamiento * 2.5
    carga_final_rio_sim = max(0.0, carga_total_ton - carga_removida_sim)
    carga_mg_s_sim = (carga_final_rio_sim * 1_000_000_000) / 31536000
    conc_dbo_sim = carga_mg_s_sim / caudal_oferta_L_s if caudal_oferta_L_s > 0 else 999.0
    
    ind_calidad_sim = max(0.0, min(100.0, 100 * math.exp(-0.07 * conc_dbo_sim)))
    ind_neutralidad_sim = min(100.0, (volumen_repuesto_m3 / consumo_anual_m3) * 100) if consumo_anual_m3 > 0 else 0.0
    mejora_infiltracion = (ha_total / (area_km2 * 100)) * 0.10 if area_km2 > 0 else 0.0
    bfi_ratio_sim = bfi_ratio * (1 + mejora_infiltracion)
    ind_resiliencia_sim = max(0.0, min(100.0, (bfi_ratio_sim / 0.70) * 100 * factor_supervivencia))
    oferta_efectiva_sim = oferta_anual_m3 + volumen_repuesto_m3
    wei_ratio_sim = consumo_anual_m3 / oferta_efectiva_sim if oferta_efectiva_sim > 0 else 1.0
    estres_sim_porcentaje = wei_ratio_sim * 100
    estres_gauge_sim_val = min(100.0, estres_sim_porcentaje)

    # Calculamos los estados (colores y textos) para los índices proyectados
    est_neu_sim, col_neu_sim = evaluar_indice(ind_neutralidad_sim, 40, 80)
    est_res_sim, col_res_sim = evaluar_indice(ind_resiliencia_sim, 30, 70)
    est_est_sim, col_est_sim = evaluar_indice(estres_gauge_sim_val, 40, 20, invertido=True)
    est_cal_sim, col_cal_sim = evaluar_indice(ind_calidad_sim, 40, 70)

    cg1, cg2, cg3, cg4 = st.columns(4)
    with cg1: 
        st.plotly_chart(crear_velocimetro(ind_neutralidad_sim, "Neutralidad (Proyectada)", "#2ecc71", 40, 80), width="stretch")
        st.markdown(f"<h4 style='text-align: center; color: {col_neu_sim}; margin-top:-20px;'>{est_neu_sim}</h4>", unsafe_allow_html=True)
    with cg2: 
        st.plotly_chart(crear_velocimetro(ind_resiliencia_sim, "Resiliencia (Proyectada)", "#3498db", 30, 70), width="stretch")
        st.markdown(f"<h4 style='text-align: center; color: {col_res_sim}; margin-top:-20px;'>{est_res_sim}</h4>", unsafe_allow_html=True)
    with cg3: 
        st.plotly_chart(crear_velocimetro(estres_gauge_sim_val, "Estrés (Proyectado)", "#e74c3c", 20, 40, invertido=True), width="stretch")
        st.markdown(f"<h4 style='text-align: center; color: {col_est_sim}; margin-top:-20px;'>{est_est_sim}</h4>", unsafe_allow_html=True)
    with cg4: 
        st.plotly_chart(crear_velocimetro(ind_calidad_sim, "Calidad (Proyectada)", "#9b59b6", 40, 70), width="stretch")
        st.markdown(f"<h4 style='text-align: center; color: {col_cal_sim}; margin-top:-20px;'>{est_cal_sim}</h4>", unsafe_allow_html=True)

    # ==============================================================================
    # 📍 PASO 4: LA VIABILIDAD FINANCIERA (OPTIMIZADOR ROI)
    # ==============================================================================
    st.markdown("---")
    st.markdown("## 📍 PASO 4: Viabilidad Financiera e Inteligencia de Capital")
    st.info("Algoritmo de asignación inteligente. Define un presupuesto financiero en USD y el modelo distribuirá el capital óptimamente para maximizar la expansión del radar ISHI.")

    c_opt1, c_opt2 = st.columns([1, 2.5])
    with c_opt1:
        st.markdown("#### 💰 Estrategia de Capital")
        modo_plan = st.radio("Seleccione el Enfoque Financiero:", [
            "📊 1. Asignar Presupuesto Disponible", 
            "🎯 2. Definir Meta de Seguridad (ISHI)", 
            "🌲 3. Valorar Capital Histórico (SIG)"
        ])
        
        if "1. Asignar" in modo_plan:
            presupuesto_MUSD = st.number_input("Presupuesto de Inversión (Millones USD):", 0.5, 100.0, 5.0, 0.5)
            presupuesto_usd = presupuesto_MUSD * 1_000_000
        elif "2. Definir" in modo_plan:
            ishi_minimo = float(int(ishi_final)) if ishi_final < 100 else 100.0
            meta_ishi = st.slider("Definir Meta ISHI (%):", ishi_minimo, 100.0, max(75.0, ishi_minimo + 5.0), 1.0)
            brecha_ishi = max(0.0, meta_ishi - ishi_final)
            presupuesto_MUSD = brecha_ishi * 0.35
            presupuesto_usd = presupuesto_MUSD * 1_000_000
            if presupuesto_usd > 0: 
                st.info(f"🎯 Para alcanzar {meta_ishi}%, se requieren **${presupuesto_MUSD:,.1f} M USD**.")
            else: 
                st.success("✅ La región ya cumple con esta meta.")
        else:
            # 3. Valorar Capital Histórico
            ha_hist = float(ha_reales_sig) if 'ha_reales_sig' in locals() else 0.0
            c_ha_cop = costo_ha if 'costo_ha' in locals() else 8.5
            valor_hist_cop_M = ha_hist * c_ha_cop
            presupuesto_MUSD = valor_hist_cop_M / 4000.0 # Tasa de cambio aproximada
            presupuesto_usd = presupuesto_MUSD * 1_000_000
            st.success(f"🌲 **Capital Institucional:** Si la organización iniciara hoy, restaurar las **{ha_hist:,.1f} hectáreas** históricas costaría **${valor_hist_cop_M:,.0f} Millones COP** (~${presupuesto_MUSD:,.2f} Millones USD). El algoritmo usará este valor histórico como capital de simulación.")

        brecha_calidad = max(0.1, 100 - ind_calidad)
        brecha_resiliencia = max(0.1, 100 - resiliencia_real)
        brecha_estres = max(0.1, 100 - estres_gauge_val)
        
        peso_gris = (brecha_calidad ** 0.5) 
        peso_verde = (brecha_resiliencia ** 0.5) + (brecha_estres ** 0.5)
        peso_total = peso_gris + peso_verde
        w_gris, w_verde = peso_gris / peso_total, peso_verde / peso_total

        inv_gris, inv_verde = presupuesto_usd * w_gris, presupuesto_usd * w_verde

        st.markdown("#### 🏗️ Asignación Óptima")
        st.metric("🟢 Infraestructura Verde (SbN)", f"${inv_verde/1e6:,.2f} M", "Conservación & Restauración")
        st.metric("🏢 Infraestructura Gris (PTAR)", f"${inv_gris/1e6:,.2f} M", "Saneamiento & Reducción DBO")

        import math
        k_verde, k_gris = 0.08, 0.12
        inv_verde_M, inv_gris_M = inv_verde / 1e6, inv_gris / 1e6

        recuperacion_resiliencia = brecha_resiliencia * (1 - math.exp(-k_verde * inv_verde_M))
        recuperacion_estres = brecha_estres * (1 - math.exp(-k_verde * inv_verde_M * 0.5)) 
        recuperacion_calidad = brecha_calidad * (1 - math.exp(-k_gris * inv_gris_M))

        new_resiliencia = resiliencia_real + recuperacion_resiliencia
        new_estres = estres_gauge_val + recuperacion_estres 
        new_calidad = ind_calidad + recuperacion_calidad
        brecha_neut = max(0.1, 100 - ind_neutralidad)
        new_neutralidad = ind_neutralidad + (brecha_neut * 0.1) 
        
        ganancia_media = (recuperacion_resiliencia + recuperacion_estres + recuperacion_calidad) / 3
        new_ishi = min(100.0, ishi_final + ganancia_media)

    with c_opt2:
        st.markdown("#### 📈 Retorno de Seguridad Hídrica (Radar Base vs. Proyectado)")
        import plotly.graph_objects as go
        fig_opt = go.Figure()
        fig_opt.add_trace(go.Scatterpolar(r=[estres_gauge_val, ind_calidad, resiliencia_real, ind_neutralidad, estres_gauge_val], theta=['Abastecimiento', 'Calidad (DBO)', 'Resiliencia', 'Neutralidad', 'Abastecimiento'], fill='toself', fillcolor='rgba(231, 76, 60, 0.15)', line=dict(color='#e74c3c', width=2, dash='dot'), name=f'Base ({ishi_final:.1f}%)'))
        fig_opt.add_trace(go.Scatterpolar(r=[new_estres, new_calidad, new_resiliencia, new_neutralidad, new_estres], theta=['Abastecimiento', 'Calidad (DBO)', 'Resiliencia', 'Neutralidad', 'Abastecimiento'], fill='toself', fillcolor='rgba(46, 204, 113, 0.4)', line=dict(color='#27ae60', width=2), name=f'Optimizado ({new_ishi:.1f}%)'))
        fig_opt.update_layout(polar=dict(radialaxis=dict(visible=True, range=[0, 100])), showlegend=True, legend=dict(orientation="h", y=-0.2, x=0.5, xanchor="center"), height=400, margin=dict(t=10, b=10, l=40, r=40))
        st.plotly_chart(fig_opt, width="stretch")
        
        verbo_impacto = "expande" if new_ishi >= ishi_final else "mantiene"
        st.success(f"🚀 **Veredicto Estratégico:** La inyección de **${presupuesto_usd/1e6:,.1f} Millones USD** estratégicamente distribuidos {verbo_impacto} la huella de seguridad hídrica de la región de **{ishi_final:.1f}%** a **{new_ishi:.1f}%**.")

    st.markdown("---")
    c_sens1, c_sens2 = st.columns([1.2, 2])
    with c_sens1:
        st.markdown("#### 📊 Análisis de Sensibilidad y Hitos Financieros")
        st.write(f"La transición de un **ISHI de {ishi_final:.1f}% a {new_ishi:.1f}%** representa alejar al territorio del racionamiento hídrico. Físicamente, la inyección en SbN restaura la 'esponja' del suelo, mientras que la PTAR asimila el pico orgánico.")
        def calcular_inversion_exacta(meta_objetivo):
            if ishi_final >= meta_objetivo: return 0.0
            inv_test = 0.0
            while inv_test <= 100.0:
                i_g, i_v = inv_test * w_gris, inv_test * w_verde
                r_r = brecha_resiliencia * (1 - math.exp(-k_verde * i_v))
                r_e = brecha_estres * (1 - math.exp(-k_verde * i_v * 0.5))
                r_c = brecha_calidad * (1 - math.exp(-k_gris * i_g))
                g_m = (r_r + r_e + r_c) / 3
                if (ishi_final + g_m) >= meta_objetivo: return inv_test
                inv_test += 0.1
            return 100.0
        meta_10 = min(100.0, ishi_final + 10.0)
        st.write(f"• **Mejorar la huella un +10%:** Pasar del **{ishi_final:.1f}% actual** al **{meta_10:.1f}%** requiere inyectar ~${calcular_inversion_exacta(meta_10):.1f} Millones USD.")
        if ishi_final < 90.0:
            brecha_90 = 90.0 - ishi_final
            costo_90 = calcular_inversion_exacta(90.0)
            if costo_90 < 100.0: st.write(f"• **Alcanzar el ISHI Óptimo (90%):** Cerrar la brecha del **{brecha_90:.1f}%** exige un fondo de ~${costo_90:.1f} Millones USD. El costo es exponencialmente mayor por el rendimiento físico decreciente.")
            else: st.write(f"• **Alcanzar el ISHI Óptimo (90%):** Requiere una mega-inversión estructural superior a los **$100.0 M USD**.")

    with c_sens2:
        import plotly.express as px
        inv_x = list(range(0, 55, 5))
        ishi_y = [min(100.0, ishi_final + ((brecha_resiliencia*(1-math.exp(-k_verde*(i*w_verde))) + brecha_estres*(1-math.exp(-k_verde*(i*w_verde)*0.5)) + brecha_calidad*(1-math.exp(-k_gris*(i*w_gris))))/3)) for i in inv_x]
        fig_curva = px.area(x=inv_x, y=ishi_y, labels={'x': 'Capital Invertido (Millones USD)', 'y': 'Proyección ISHI (%)'}, color_discrete_sequence=['#3498db'])
        presupuesto_M_actual = presupuesto_usd / 1e6
        fig_curva.add_vline(x=presupuesto_M_actual, line_dash="dash", line_color="#e74c3c")
        fig_curva.add_annotation(x=presupuesto_M_actual, y=min(100, new_ishi + 10), text="Inversión Simulada", showarrow=False, font=dict(color="#e74c3c"))
        fig_curva.update_layout(height=250, margin=dict(t=10, b=10, l=10, r=10), yaxis=dict(range=[0, 100]))
        st.plotly_chart(fig_curva, width="stretch")

    with st.expander("🏛️ Estructurador de Cofinanciación Normativa y Gobernanza (Blended Finance)", expanded=True):
        st.markdown(
            "Para materializar la inversión de **$" + f"{presupuesto_usd/1e6:,.2f} M USD** "
            f"(**~${(presupuesto_usd*4200)/1e6:,.0f} Millones COP**), el Gemelo Digital estructura las fuentes habilitadas "
            "por el marco legal ambiental y tarifario colombiano:"
        )
        cap_total_mcop = (presupuesto_usd * 4200.0) / 1e6
        df_fuentes_fin = pd.DataFrame({
            "Instrumento / Fuente de Financiación": [
                "🏛️ Art. 111 Ley 99 de 1993 (1% Ingresos Municipales)",
                "⚡ Art. 45 Ley 99 de 1993 (Transferencias Sector Eléctrico)",
                "💧 Tarifa Ambiental CRA / Prestadores Acueducto (EPM / ESP)",
                "🌳 Ley 2173 de 2021 (Ley del Árbol / Áreas de Vida Corporativas)",
                "🤝 Fondo de Agua (CuencaVerde) / Cooperación y Bonos Verdes"
            ],
            "Participación Sugerida": ["20%", "25%", "25%", "10%", "20%"],
            "Aporte Estimado (M COP)": [
                f"${cap_total_mcop * 0.20:,.0f} M",
                f"${cap_total_mcop * 0.25:,.0f} M",
                f"${cap_total_mcop * 0.25:,.0f} M",
                f"${cap_total_mcop * 0.10:,.0f} M",
                f"${cap_total_mcop * 0.20:,.0f} M"
            ],
            "Aporte Estimado (M USD)": [
                f"${(presupuesto_usd/1e6) * 0.20:,.2f} M",
                f"${(presupuesto_usd/1e6) * 0.25:,.2f} M",
                f"${(presupuesto_usd/1e6) * 0.25:,.2f} M",
                f"${(presupuesto_usd/1e6) * 0.10:,.2f} M",
                f"${(presupuesto_usd/1e6) * 0.20:,.2f} M"
            ],
            "Destinación Específica en el Territorio": [
                "Adquisición y mantenimiento de predios estratégicos en zonas de recarga de acueductos.",
                "Restauración de cuencas aportantes a embalses de generación y control de sedimentos.",
                "Protección de fuentes abastecedoras, blindaje anti-evaporación y reducción de costos PTAP.",
                "Restauración ecológica de franjas riparias mediante obligación anual de medianas y grandes empresas.",
                "Articulación técnico-financiera, monitoreo hidroclimático, PSA y saneamiento rural (STAM)."
            ]
        })
        st.dataframe(df_fuentes_fin, width="stretch", hide_index=True)

    # ==============================================================================
    # 📍 PASO 5: ANÁLISIS COSTO-BENEFICIO (ACB) - CONECTADO A PÁGINA 08
    # ==============================================================================
    st.markdown("---")
    
    # 🧠 CEREBRO ENRUTADOR: Lee el territorio y calibra central, precio MEM y eficiencia kWh/m³
    zona_eval = str(nombre_zona).upper()
    sys_nodo = st.session_state.get('sys_nodo_activo', '')
    vivo_efi = st.session_state.get('sys_factor_energia', None)

    # Estimación de precio en bolsa MEM (COP/kWh) según escenario hidrológico / ONI activo
    oni_ref_acb = float(st.session_state.get('aleph_oni_vivo', 3.25))
    if "MÍNIMO" in str(tipo_oferta).upper() or "ESTIAJE" in str(tipo_oferta).upper() or oni_ref_acb >= 1.5:
        precio_bolsa_sugerido = 820.0   # Estrés hídrico / El Niño (rango típico 700 - 950+ COP/kWh; PE 906.1)
        escenario_mem_lbl = "Estrés Hídrico / El Niño (700–950+ COP/kWh)"
    elif oni_ref_acb >= 0.5:
        precio_bolsa_sugerido = 520.0   # Transición / Déficit moderado (330 - 700 COP/kWh)
        escenario_mem_lbl = "Transición / Déficit Moderado (330–700 COP/kWh)"
    elif "NIÑA" in str(fase_enso).upper():
        precio_bolsa_sugerido = 135.0   # Abundancia hídrica / La Niña (80 - 150 COP/kWh)
        escenario_mem_lbl = "Abundancia Hídrica / La Niña (80–150 COP/kWh)"
    else:
        precio_bolsa_sugerido = 250.0   # Condiciones normales (130 - 330 COP/kWh)
        escenario_mem_lbl = "Condiciones Normales MEM (130–330 COP/kWh)"

    if any(k in zona_eval for k in ["GRANDE", "CHICO", "ANIMAS", "ÁNIMAS", "TASAJERA", "NIQUIA", "NIQUÍA"]):
        perfil_acb = {
            "titulo": "Modelación Río Grande II — Centrales La Tasajera / Niquía",
            "desc": "Traducción de los impactos hidrológicos a flujos financieros para PTAP Manantiales y centrales de Río Grande II (Trasvase / Cascada Porce).",
            "agua_lbl": "Sector Agua (PTAP Manantiales)",
            "ene_lbl": "Sector Energía (Central La Tasajera / Niquía)",
            "def_ptap": 45.0,
            "def_kwh": precio_bolsa_sugerido,
            "def_efi": vivo_efi if vivo_efi is not None else 2.20,  # ~2.15 - 2.25 kWh/m³ (Pelton, salto ~900-930 m)
            "ref_central": "La Tasajera (306 MW, Pelton, salto ~900–930 m): 2,15–2,25 kWh/m³ | Niquía (~19–21 MW, Francis): 0,35–0,38 kWh/m³ | Cadena Río Grande–Porce II–Porce III acumula ~3,52 kWh/m³.",
            "ia_msg": "el alto salto neto de La Tasajera (2,15–2,25 kWh/m³), el efecto cascada hacia Porce II y Porce III (~3,52 kWh/m³ acumulados) y los ahorros en PTAP Manantiales",
            "ia_warn": "Las centrales y embalses operan a 50+ años; evaluar a solo 20 años subestima la vida útil del trasvase y la cascada."
        }
        if sys_nodo == "Río Grande II":
            st.toast("🔌 **Telemetría Conectada:** Recibiendo datos en vivo del sistema Río Grande II (Pág 08).", icon="⚡")

    elif any(k in zona_eval for k in ["NEGRO", "ARMA", "PANTANILLO", "MOSCA", "FE"]):
        perfil_acb = {
            "titulo": "Modelación Sistema La Fe — Ayurá",
            "desc": "Traducción a flujos financieros priorizando la potabilización en PTAP La Ayurá y regulación del Valle de Aburrá Sur.",
            "agua_lbl": "Sector Agua (PTAP La Ayurá)",
            "ene_lbl": "Sector Energía (Costo Bombeo / Trasvases)",
            "def_ptap": 65.0,
            "def_kwh": precio_bolsa_sugerido,
            "def_efi": st.session_state.get('sys_costo_bombeo', 0.85),
            "ref_central": "Sistema de abastecimiento / bombeo asociado a La Fe: prioriza la calidad del agua cruda en PTAP La Ayurá y la reducción de costos energéticos de impulsión.",
            "ia_msg": "los ahorros en tratamiento de la PTAP La Ayurá y la protección contra sobrecostos de bombeo",
            "ia_warn": "El sistema La Fe depende de bombeo externo; una cuenca sana reduce la dependencia de impulsiones costosas."
        }
        if sys_nodo == "La Fe":
            st.toast("🔌 **Telemetría Conectada:** Recibiendo costos de bombeo en vivo del sistema La Fe (Pág 08).", icon="⚡")

    elif any(k in zona_eval for k in ["NARE", "GUATAP", "PEÑOL", "PENOL"]):
        perfil_acb = {
            "titulo": "Modelación Embalse Peñol–Guatapé — Central Guatapé",
            "desc": "Traducción a flujos financieros priorizando la generación en Central Guatapé (560 MW, Pelton) y cascada aguas abajo (Playas / San Carlos).",
            "agua_lbl": "Sector Agua (Regulación Regional)",
            "ene_lbl": "Sector Energía (Central Guatapé / Cascada)",
            "def_ptap": 20.0,
            "def_kwh": precio_bolsa_sugerido,
            "def_efi": vivo_efi if vivo_efi is not None else 1.94,  # ~1.90 - 1.98 kWh/m³ (Pelton, salto ~810 m)
            "ref_central": "Central Guatapé (560 MW, Pelton, salto ~810 m): 1,90–1,98 kWh/m³; aguas abajo alimenta la cadena hacia Playas y San Carlos.",
            "ia_msg": "el alto rendimiento de la Central Guatapé (1,90–1,98 kWh/m³) y el aprovechamiento en cascada hacia Playas y San Carlos",
            "ia_warn": "La Central Guatapé cuenta con un salto neto cercano a 810 m; subestimar su factor kWh/m³ castiga fuertemente el VPN."
        }
        if sys_nodo == "El Peñol (Guatapé)":
            st.toast("🔌 **Telemetría Conectada:** Recibiendo datos en vivo de la cadena Guatapé (Pág 08).", icon="⚡")

    elif "PORCE" in zona_eval:
        es_p3 = "III" in zona_eval or "3" in zona_eval
        perfil_acb = {
            "titulo": f"Modelación {'Porce III (660 MW)' if es_p3 else 'Porce II (405 MW)'}",
            "desc": "Traducción a flujos financieros para generación en cascada sobre el río Porce y control de sedimentos.",
            "agua_lbl": "Sector Agua (Control Sedimentos y Regulación)",
            "ene_lbl": f"Sector Energía ({'Porce III' if es_p3 else 'Porce II'})",
            "def_ptap": 25.0,
            "def_kwh": precio_bolsa_sugerido,
            "def_efi": vivo_efi if vivo_efi is not None else (0.78 if es_p3 else 0.55),
            "ref_central": "Porce III (660 MW, Francis, salto ~315–325 m): 0,75–0,80 kWh/m³ | Porce II (405 MW, Francis, salto ~225–235 m): 0,53–0,57 kWh/m³.",
            "ia_msg": "la generación en cascada del río Porce y la reducción de sedimentos que protegen la operación de las turbinas Francis",
            "ia_warn": "La sedimentación y la variación de cota afectan el salto neto (Hn) y el rendimiento de las turbinas Francis."
        }

    elif "ITUANGO" in zona_eval or "HIDROITUANGO" in zona_eval:
        perfil_acb = {
            "titulo": "Modelación Hidroituango (1.200 MW Actual / 2.400 MW Final)",
            "desc": "Traducción a flujos financieros para generación de gran caudal y regulación del río Cauca.",
            "agua_lbl": "Sector Agua (Regulación y Sedimentos Cauca)",
            "ene_lbl": "Sector Energía (Central Hidroituango)",
            "def_ptap": 20.0,
            "def_kwh": precio_bolsa_sugerido,
            "def_efi": vivo_efi if vivo_efi is not None else 0.48,  # ~0.46 - 0.50 kWh/m³ (Francis, salto ~195-205 m)
            "ref_central": "Hidroituango (1.200 MW actuales / 2.400 MW final, Francis, salto ~195–205 m): 0,46–0,50 kWh/m³.",
            "ia_msg": "el volumen de generación de Hidroituango y la reducción de aportes sólidos en la cuenca del río Cauca",
            "ia_warn": "El factor de conversión (0,46–0,50 kWh/m³) sube entre 3% y 6% cuando el embalse opera cerca de su cota máxima."
        }

    else:
        perfil_acb = {
            "titulo": "Valoración de Servicios Ecosistémicos Locales",
            "desc": "Traducción de los impactos hidrológicos a flujos financieros para acueductos locales, sector agro y mitigación de riesgo.",
            "agua_lbl": "Sector Agua Potable (Acueductos Veredales)",
            "ene_lbl": "Sector Productivo / Energía Menor",
            "def_ptap": 30.0,
            "def_kwh": precio_bolsa_sugerido,
            "def_efi": 0.0,
            "ref_central": "Referencia MEM (XM): La Niña 80–150 COP/kWh | Normal 130–330 COP/kWh | Transición 330–700 COP/kWh | El Niño 700–950+ COP/kWh (PE 906,1; PES 1.303,9 COP/kWh).",
            "ia_msg": "la protección de acueductos veredales y la resiliencia productiva local",
            "ia_warn": "Evaluar a 30 años permite que los ecosistemas locales maduren y muestren su verdadero valor de protección."
        }

    # --- RENDERIZADO DE LA INTERFAZ DINÁMICA ---
    st.markdown(f"## 📍 PASO 5: Análisis Costo-Beneficio ({perfil_acb['titulo']})")
    st.info(perfil_acb['desc'])

    with st.expander("💸 Configuración de Parámetros Económicos por Sector", expanded=True):
        st.markdown("#### 📏 Escala del Proyecto y Capital")
        c_acb_main1, c_acb_main2, c_acb_main3, c_acb_main4 = st.columns(4)
        ha_proyecto_acb = c_acb_main1.number_input("Hectáreas Totales a Evaluar:", value=float(ha_total) if 'ha_total' in locals() else 1500.0, help="Área de SbN (Heredado del Paso 3).")
        horizonte = c_acb_main2.slider("Horizonte de Evaluación (Años):", 10, 50, 20, key="acb_hor")
        tasa_desc = c_acb_main3.slider("Tasa de Descuento (WACC) %:", 1.0, 15.0, 9.0) / 100
        costo_unit_ha = c_acb_main4.number_input("CAPEX: Costo Restauración (M COP/ha):", value=costo_ha if 'costo_ha' in locals() else 8.5)

        st.markdown("---")
        c_acb1, c_acb2, c_acb3 = st.columns(3)
        
        with c_acb1:
            st.markdown(f"#### 🚰 {perfil_acb['agua_lbl']}")
            v_ahorro_ptap = st.number_input("Ahorro Tratamiento (COP/m³):", value=perfil_acb['def_ptap'], help="Ahorro en químicos por menor DBO y sedimentos.")
            v_evitacion_dragado = st.number_input("Evitación Dragado Embalse (M COP/ha/año):", value=0.15, help="Menor sedimentación = mayor vida útil.")

        with c_acb2:
            st.markdown(f"#### ⚡ {perfil_acb['ene_lbl']}")
            v_kwh_bolsa = st.number_input(
                "Precio Energía en Bolsa (COP/kWh):",
                value=float(perfil_acb['def_kwh']),
                step=10.0,
                help=f"Escenario sugerido: {escenario_mem_lbl}. Referencias: La Niña 80–150 | Normal 130–330 | Transición 330–700 | El Niño 700–950+ COP/kWh (PEI 321,1 | PE 906,1 | PES 1.303,9 COP/kWh; contratos bilaterales ~305–340 COP/kWh)."
            )
            factor_kwh_m3 = st.number_input(
                "Eficiencia Turbinas (kWh/m³):",
                value=float(perfil_acb['def_efi']),
                step=0.05,
                format="%.2f",
                help="Factor de conversión volumétrica (~0,002725 · Hn · η, con η ≈ 86%–90%). Sube ~3%–6% en cotas altas del embalse."
            )
            st.caption(f"⚡ {perfil_acb['ref_central']}")

        with c_acb3:
            st.markdown("#### 🐄 Sector Agro / Social")
            v_carbono_ton = st.number_input("Precio Bono Carbono (COP/Ton CO2):", value=65000.0)
            v_productividad_ha = st.number_input("Evitación Pérdida Lechera (M COP/ha/año):", value=0.4, help="Seguridad de pastos en sequía.")
            opex_pct = st.slider("OPEX + PSA (% del CAPEX anual):", 1.0, 15.0, 5.0, help="Mantenimiento y Pago por Servicios Ambientales (PSA).") / 100

    # --- MOTOR FINANCIERO INTEGRADO (LA CONVERSIÓN FÍSICA A DINERO) ---
    capex_total = ha_proyecto_acb * costo_unit_ha
    opex_anual = capex_total * opex_pct
    
    vol_extra_m3 = volumen_repuesto_m3 if 'volumen_repuesto_m3' in locals() else (ha_proyecto_acb * 2500)
    
    b_agua_potable = (vol_extra_m3 * v_ahorro_ptap) / 1e6 
    b_dragado = ha_proyecto_acb * v_evitacion_dragado
    b_energia = (vol_extra_m3 * factor_kwh_m3 * v_kwh_bolsa) / 1e6 
    b_co2 = (ha_proyecto_acb * 12.0) * v_carbono_ton / 1e6 
    b_agro = ha_proyecto_acb * v_productividad_ha
    
    beneficio_anual_potencial = b_agua_potable + b_dragado + b_energia + b_co2 + b_agro

    df_flujos = pd.DataFrame({'Año': np.arange(0, horizonte + 1)})
    df_flujos['Costos'] = opex_anual
    df_flujos.loc[0, 'Costos'] = capex_total
    
    df_flujos['Maduracion'] = np.where(df_flujos['Año'] == 0, 0.0, 1 - np.exp(-0.3 * df_flujos['Año']))
    df_flujos['Beneficios'] = beneficio_anual_potencial * df_flujos['Maduracion']
    
    df_flujos['Neto'] = df_flujos['Beneficios'] - df_flujos['Costos']
    df_flujos['Factor'] = 1 / ((1 + tasa_desc) ** df_flujos['Año'])
    df_flujos['Neto_Desc'] = df_flujos['Neto'] * df_flujos['Factor']
    df_flujos['Acumulado'] = df_flujos['Neto_Desc'].cumsum()

    vpn_acb = df_flujos['Neto_Desc'].sum()
    rcb_acb = (df_flujos['Beneficios'] * df_flujos['Factor']).sum() / (df_flujos['Costos'] * df_flujos['Factor']).sum()
    
    # --- RENDERIZADO DEL DASHBOARD FINANCIERO ---
    st.markdown("<br>", unsafe_allow_html=True)
    st.markdown("#### 💵 Composición de Beneficios (Al alcanzar madurez ecosistémica)")
    
    cm_b1, cm_b2, cm_b3, cm_b4 = st.columns(4)
    cm_b1.metric("💧 Ahorros Sector Agua", f"${(b_agua_potable + b_dragado):,.0f} M/año")
    cm_b2.metric("⚡ Ingresos Sector Energía", f"${b_energia:,.0f} M/año")
    cm_b3.metric("🐄 Impacto Agro/Social", f"${b_agro:,.0f} M/año")
    cm_b4.metric("🌳 Bonos de Carbono", f"${b_co2:,.0f} M/año")

    m_acb1, m_acb2, m_acb3 = st.columns(3)
    with m_acb1: st.metric("Valor Presente Neto (VPN)", f"${vpn_acb:,.1f} M COP", "Viable" if vpn_acb > 0 else "No Viable")
    with m_acb2: st.metric("Relación Beneficio/Costo (RCB)", f"{rcb_acb:.2f}x", "Genera Valor" if rcb_acb > 1 else "Riesgo")
    with m_acb3:
        try: pback = df_flujos[df_flujos['Acumulado'] >= 0]['Año'].iloc[0]
        except: pback = ">" + str(horizonte)
        st.metric("Punto de Equilibrio (Payback)", f"Año {pback}")

    from plotly.subplots import make_subplots
    fig_acb = make_subplots(specs=[[{"secondary_y": True}]])
    fig_acb.add_trace(go.Bar(x=df_flujos['Año'], y=df_flujos['Neto_Desc'], name='Flujo Neto Descontado', marker_color='#2ecc71'), secondary_y=False)
    fig_acb.add_trace(go.Scatter(x=df_flujos['Año'], y=df_flujos['Acumulado'], name='VPN Acumulado', line=dict(color='#2980b9', width=3)), secondary_y=True)
    fig_acb.update_layout(title=f"Proyección de Flujos: {perfil_acb['titulo']}", height=400, hovermode="x unified", legend=dict(orientation="h", y=-0.2))
    st.plotly_chart(fig_acb, width="stretch")

    # 🧠 CAJA INTELIGENTE DE SÍNTESIS FINANCIERA (Sihcli-Poter AI)
    st.markdown("<br>", unsafe_allow_html=True)
    st.markdown("### 🧠 Veredicto Financiero (Sihcli-Poter AI)")
    
    if vpn_acb > 0:
        msg_fin = f"✅ **Proyecto Estructuralmente Viable:** La intervención sobre **{ha_proyecto_acb:,.0f} hectáreas** genera valor económico real para la región. El modelo demuestra que {perfil_acb['ia_msg']} pagan sobradamente el CAPEX del proyecto. El capital se recupera totalmente en el **Año {pback}**."
        st.success(msg_fin)
    else:
        déficit_m = abs(vpn_acb)
        msg_fin = f"Bajo los parámetros actuales, la intervención sobre **{ha_proyecto_acb:,.0f} hectáreas** destruye valor (VPN negativo de **$ {déficit_m:,.1f} M COP**). El RCB de **{rcb_acb:.2f}x** indica que por cada peso invertido, la sociedad solo recupera {rcb_acb*100:.0f} centavos en servicios ecosistémicos."
        
        recomendaciones = []
        if horizonte < 30: recomendaciones.append(f"🔸 **1. Ampliar el Horizonte:** {perfil_acb['ia_warn']}")
        if tasa_desc > 0.08: recomendaciones.append(f"🔸 **2. Negociar Deuda Climática:** Una tasa del {tasa_desc*100:.1f}% asfixia el flujo. Se pueden emitir 'Bonos Verdes' con tasas subsidiadas del 4% - 6%.")
        if v_kwh_bolsa < 700 and perfil_acb['def_kwh'] > 0: recomendaciones.append(f"🔸 **3. Indexar a Precio de Escasez:** Se está valorando la energía a $ {v_kwh_bolsa}. Si se indexa al precio de escasez durante Fenómeno de El Niño (>800 COP/kWh), los ingresos dispararán el VPN.")
        
        rec_texto = "\n\n".join(recomendaciones)
        alerta_completa = f"⚠️ **Riesgo de Déficit Financiero:**\n\n{msg_fin}\n\n---\n\n💡 **Recomendación Estratégica para viabilizar el proyecto:**\n\n{rec_texto}"
        st.warning(alerta_completa)
        
    # =========================================================================
    ## 📍 PASO 6: Proyección Climática y Priorización Predial
    # =========================================================================
    
    # --- 1. TRAYECTORIA CLIMÁTICA Y DEMOGRÁFICA (EXPLORADOR ENSO) ---
    with st.expander(f"📈 PROYECCIÓN DINÁMICA DE SEGURIDAD HÍDRICA (2024 - 2050): {nombre_zona}", expanded=False):
        tab_resumen, tab_escenarios = st.tabs(["📊 Resumen Multivariado (Onda ENSO)", "🔬 Explorador de Escenarios (Cono)"])
        anios_proj = list(range(2024, 2051))

        with tab_resumen:
            col_t1, col_t2 = st.columns(2)
            with col_t1: activar_cc = st.toggle("🌡️ Incluir Cambio Climático", value=True, key="td_t1_cc")
            with col_t2: activar_enso = st.toggle("🌊 Incluir Variabilidad ENSO", value=True, key="td_t1_enso")

            datos_proj = []
            for a in anios_proj:
                delta_a = a - 2024
                # Crecimiento demográfico/agropecuario (~1.5% anual)
                f_dem = (1 + 0.015) ** delta_a
                # Degradación de recarga/oferta por Cambio Climático (~0.5% anual)
                f_cc_base = (1 - 0.005) ** delta_a if activar_cc else 1.0
                
                f_enso = 0.0
                estado_enso = "Neutro ⚖️"
                if activar_enso:
                    f_enso = 0.25 * np.sin((2 * np.pi * delta_a) / 4.5) 
                    estado_enso = "Niña 🌧️" if f_enso > 0.1 else "Niño ☀️" if f_enso < -0.1 else "Neutro ⚖️"
                
                # 🛡️ Escudo anti-negativos para evitar colapsos matemáticos
                f_cli_total = max(0.1, f_cc_base + f_enso) 
                
                # 🔬 PROYECCIÓN DE VOLÚMENES FÍSICOS (Conectado al Bloque 1 y 2)
                # NOTA: Usamos 'oferta_nominal' y 'demanda_m3s' del Top Dashboard
                o_m3 = (oferta_nominal * f_cli_total) * 31536000
                r_m3 = (float(st.session_state.get('aleph_recarga_mm', 350.0)) * f_cli_total) * float(st.session_state.get('aleph_area_km2', 10.0)) * 1000
                c_m3 = (demanda_m3s * f_dem) * 31536000
                
                # ⚖️ NÚCLEO MATEMÁTICO FUTURO
                n = min(100.0, (volumen_repuesto_m3 / c_m3) * 100) if c_m3 > 0 else 100.0
                
                bfi_sim = r_m3 / o_m3 if o_m3 > 0 else 0.0
                fact_superv_sim = min(1.0, r_m3 / c_m3) if c_m3 > 0 else 1.0
                r = max(0.0, min(100.0, (bfi_sim / 0.70) * 100 * fact_superv_sim))
                
                wei_sim = c_m3 / o_m3 if o_m3 > 0 else 1.0
                e = max(0.0, min(100.0, 100.0 - (wei_sim / 0.40) * 60))
                
                caudal_L_s_sim = (o_m3 / 31536000) * 1000
                carga_mg_s_futura = carga_mg_s * f_dem
                dbo_mg_l_sim = carga_mg_s_futura / caudal_L_s_sim if caudal_L_s_sim > 0 else 999.0
                cal = max(0.0, min(100.0, 100.0 - ((dbo_mg_l_sim / 10.0) * 100)))
                
                datos_proj.extend([
                    {"Año": a, "Indicador": "Neutralidad", "Valor (%)": n, "Fase ENSO": estado_enso},
                    {"Año": a, "Indicador": "Resiliencia", "Valor (%)": r, "Fase ENSO": estado_enso},
                    {"Año": a, "Indicador": "Seguridad (Inv. Estrés)", "Valor (%)": e, "Fase ENSO": estado_enso},
                    {"Año": a, "Indicador": "Calidad", "Valor (%)": cal, "Fase ENSO": estado_enso}
                ])
                
            fig_line1 = px.line(pd.DataFrame(datos_proj), x="Año", y="Valor (%)", color="Indicador", hover_data=["Fase ENSO"],
                               color_discrete_map={"Neutralidad": "#2ecc71", "Resiliencia": "#3498db", "Seguridad (Inv. Estrés)": "#e74c3c", "Calidad": "#9b59b6"})
            
            fig_line1.add_hrect(y0=0, y1=40, fillcolor="red", opacity=0.1, layer="below", annotation_text="  Zona Crítica (<40%)")
            fig_line1.add_hrect(y0=40, y1=70, fillcolor="orange", opacity=0.1, layer="below", annotation_text="  Zona Vulnerable (40-70%)")
            fig_line1.update_layout(height=400, hovermode="x unified", yaxis_range=[0, 105], title="Evolución de la Salud Integral del Sistema (0 = Colapso, 100 = Óptimo)")
            st.plotly_chart(fig_line1, width="stretch")

        with tab_escenarios:
            col_e1, col_e2 = st.columns([1, 2])
            with col_e1:
                ind_sel = st.selectbox("🎯 Indicador a Evaluar:", ["Estrés Hídrico", "Resiliencia", "Neutralidad", "Calidad"], key="td_ind_sel")
                activar_cc_esc = st.toggle("🌡️ Efecto Cambio Climático", value=True, key="td_t2_cc")
            with col_e2:
                diccionario_escenarios = {
                    "Onda Dinámica": "onda", "Condición Neutra": 0.0, "🟡 Niño Moderado": -0.15,
                    "🔴 Niño Severo": -0.35, "🟢 Niña Moderada": 0.15, "🔵 Niña Fuerte": 0.35
                }
                curvas_sel = st.multiselect("🌊 Curvas Climáticas:", list(diccionario_escenarios.keys()), default=["Onda Dinámica", "Condición Neutra", "🔴 Niño Severo"], key="td_curvas")

            datos_esc = []
            for a in anios_proj:
                delta_a = a - 2024
                f_dem = (1 + 0.015) ** delta_a
                f_cc_base = (1 - 0.005) ** delta_a if activar_cc_esc else 1.0
                
                for nombre_esc in curvas_sel:
                    val_esc = diccionario_escenarios[nombre_esc]
                    f_enso = 0.25 * np.sin((2 * np.pi * delta_a) / 4.5) if val_esc == "onda" else val_esc
                    f_cli_total = f_cc_base + f_enso
                    
                    o_m3 = (oferta_nominal * f_cli_total) * 31536000
                    r_m3 = (float(st.session_state.get('aleph_recarga_mm', 350.0)) * f_cli_total) * float(st.session_state.get('aleph_area_km2', 10.0)) * 1000
                    c_m3 = (demanda_m3s * f_dem) * 31536000
                    
                    if ind_sel == "Neutralidad": val = min(100.0, (volumen_repuesto_m3 / c_m3) * 100) if c_m3 > 0 else 100.0
                    elif ind_sel == "Resiliencia": val = min(100.0, ((r_m3 + o_m3) / ((c_m3+1) * 2)) * 100)
                    elif ind_sel == "Estrés Hídrico": val = min(100.0, (c_m3 / o_m3) * 100) if o_m3 > 0 else 100.0
                    else: 
                        fac_dil = (o_m3 / (c_m3 + 1))
                        val = min(100.0, max(0.0, 50.0 + (fac_dil * 0.5) + (sist_saneamiento * 0.05)))
                        
                    datos_esc.append({"Año": a, "Escenario": nombre_esc, "Valor (%)": val})
                    
            if datos_esc:
                fig_esc = px.line(pd.DataFrame(datos_esc), x="Año", y="Valor (%)", color="Escenario")
                fig_esc.update_traces(line=dict(width=3)) 
                fig_esc.update_layout(height=400, hovermode="x unified", legend=dict(orientation="h", yanchor="bottom", y=-0.3, xanchor="center", x=0.5))
                st.plotly_chart(fig_esc, width="stretch")

    # --- 2. RANKING TERRITORIAL MULTICRITERIO (AHP) Y RADAR ---
    with st.expander(f"🏆 RANKING TERRITORIAL MULTICRITERIO (AHP) — BASADO EN MATRICES MAESTRAS SQL", expanded=False):
        df_h_rank = st.session_state.get('df_matriz_hidrologica', pd.DataFrame())
        df_d_rank = st.session_state.get('df_matriz_demografica', pd.DataFrame())

        lista_cuencas = []
        if 'capas' in locals() and capas.get('cuencas') is not None and not capas['cuencas'].empty:
            if 'SUBC_LBL' in capas['cuencas'].columns:
                lista_cuencas = capas['cuencas']['SUBC_LBL'].dropna().unique().tolist()
                
        if not lista_cuencas and not df_h_rank.empty and 'Territorio' in df_h_rank.columns:
            # Tomamos territorios de la misma jerarquía desde la Matriz Hidrológica Maestra
            jer_actual = str(escala).upper()
            if 'Jerarquia' in df_h_rank.columns:
                sub_df_h = df_h_rank[df_h_rank['Jerarquia'].astype(str).str.upper().str.contains(jer_actual[:5], na=False)]
            else:
                sub_df_h = df_h_rank
            lista_cuencas = sub_df_h['Territorio'].dropna().unique().tolist()[:12]

        if not lista_cuencas:
            lista_cuencas = ["Río Chico", "Río Grande", "Quebrada La Mosca", "Río Buey", "Pantanillo"]
        if nombre_zona not in lista_cuencas:
            lista_cuencas = [nombre_zona] + lista_cuencas[:11]
            
        st.caption(f"🔄 Calculado determinísticamente desde Supabase usando Pesos AHP: Hídrico ({w_agua*100:.0f}%) | Biótico ({w_bio*100:.0f}%) | Socioeconómico ({w_socio*100:.0f}%)")
        
        datos_ranking = []
        for c in lista_cuencas:
            if str(c).strip().upper() == str(nombre_zona).strip().upper():
                n_val = float(ind_neutralidad)
                r_val = float(ind_resiliencia)
                e_val = float(estres_gauge_val)
                c_val = float(ind_calidad)
            else:
                # Cruce determinístico con la Matriz Hidrológica y Demográfica en RAM
                c_limpio = str(c).split(" - (")[0].strip().upper()
                f_h = df_h_rank[df_h_rank['Territorio'].astype(str).str.upper().str.contains(re.escape(c_limpio), na=False)] if not df_h_rank.empty else pd.DataFrame()
                f_d = df_d_rank[
                    (df_d_rank['Territorio'].astype(str).str.upper().str.contains(re.escape(c_limpio), na=False)) &
                    (df_d_rank['Area'].astype(str).str.lower().str.contains('tot', na=False))
                ] if not df_d_rank.empty else pd.DataFrame()

                q_med_c = float(f_h.iloc[0].get('Caudal_Medio_m3s', 5.0) or 5.0) if not f_h.empty else 5.0
                area_c = float(f_h.iloc[0].get('Area_km2', 80.0) or 80.0) if not f_h.empty else 80.0
                rec_c = float(f_h.iloc[0].get('Recarga_mm', 300.0) or 300.0) if not f_h.empty else 300.0
                pob_c = max(500.0, proyectar_modelo_sql(f_d.iloc[0], anio_actual)) if not f_d.empty else (area_c * 120.0)

                of_c_m3 = max(1000.0, (q_med_c * 0.75 * (1.0 - impacto_enso / 100.0)) * 31536000.0)
                dem_c_m3 = ((pob_c * 160.0) / 1000.0) * 365.0
                rec_c_m3 = rec_c * area_c * 1000.0

                wei_c = dem_c_m3 / of_c_m3
                e_val = float(np.clip(wei_c * 100.0, 5.0, 98.0))
                bfi_c = rec_c_m3 / of_c_m3
                r_val = float(np.clip((bfi_c / 0.70) * 100.0, 15.0, 95.0))
                dbo_c_mg_l = ((pob_c * 0.050 * 365.0 * 1e6) / 31536000.0) / max(1.0, (of_c_m3 / 31536000.0) * 250.0)
                c_val = float(np.clip(100.0 * math.exp(-0.07 * dbo_c_mg_l), 15.0, 96.0))
                n_val = float(np.clip((area_c * 8.0 * 2500.0 / max(1.0, dem_c_m3)) * 100.0, 10.0, 90.0))
            
            # 🧠 MOTOR AHP: Mayor estrés, menor calidad y menor resiliencia incrementan el Score de Prioridad
            urgencia_hidrica = e_val
            urgencia_biotica = 100.0 - c_val
            urgencia_socio = 100.0 - r_val
            
            score_urgencia = (urgencia_hidrica * w_agua) + (urgencia_biotica * w_bio) + (urgencia_socio * w_socio)
            
            datos_ranking.append({
                "Territorio": c, "Índice Prioridad (AHP)": score_urgencia,
                "Neutralidad (%)": n_val, "Resiliencia (%)": r_val,
                "Estrés Hídrico (%)": e_val, "Calidad de Agua (%)": c_val
            })
            
        df_ranking = pd.DataFrame(datos_ranking).sort_values(by="Índice Prioridad (AHP)", ascending=False)
        
        c_tbl, c_rad = st.columns([1.5, 1])
        with c_tbl:
            st.dataframe(
                df_ranking.style.background_gradient(cmap="Reds", subset=["Índice Prioridad (AHP)", "Estrés Hídrico (%)"])
                .background_gradient(cmap="Blues", subset=["Resiliencia (%)"])
                .background_gradient(cmap="Greens", subset=["Neutralidad (%)", "Calidad de Agua (%)"])
                .format({"Índice Prioridad (AHP)": "{:.1f}", "Neutralidad (%)": "{:.1f}%", "Resiliencia (%)": "{:.1f}%", "Estrés Hídrico (%)": "{:.1f}%", "Calidad de Agua (%)": "{:.1f}%"}),
                width="stretch", hide_index=True
            )
            st.download_button("📥 Descargar Ranking AHP (CSV)", df_ranking.to_csv(index=False).encode('utf-8'), "Ranking_Territorial_AHP.csv", "text/csv")

            # DISTRIBUCIÓN REGIONAL (BOX PLOT)
            df_melt = df_ranking.melt(id_vars=["Territorio"], value_vars=["Neutralidad (%)", "Resiliencia (%)", "Estrés Hídrico (%)", "Calidad de Agua (%)"], var_name="Índice", value_name="Valor (%)")
            fig_box = px.box(df_melt, x="Índice", y="Valor (%)", color="Índice", points="all", title="Distribución Regional de Indicadores",
                             color_discrete_map={"Neutralidad (%)": "#2ecc71", "Resiliencia (%)": "#3498db", "Estrés Hídrico (%)": "#e74c3c", "Calidad de Agua (%)": "#9b59b6"})
            fig_box.update_layout(height=300, showlegend=False, margin=dict(t=30, b=0, l=0, r=0))
            st.plotly_chart(fig_box, width="stretch")

        with c_rad:
            fig_radar = go.Figure()
            categorias = ['Neutralidad', 'Resiliencia', 'Seguridad (Inv. Estrés)', 'Calidad', 'Neutralidad']
            
            fig_radar.add_trace(go.Scatterpolar(r=[100]*5, theta=categorias, fill='toself', fillcolor='rgba(39, 174, 96, 0.15)', line=dict(color='rgba(255,255,255,0)'), name='Óptimo (>70%)', hoverinfo='none'))
            fig_radar.add_trace(go.Scatterpolar(r=[70]*5, theta=categorias, fill='toself', fillcolor='rgba(241, 196, 15, 0.2)', line=dict(color='rgba(255,255,255,0)'), name='Vulnerable (40-70%)', hoverinfo='none'))
            fig_radar.add_trace(go.Scatterpolar(r=[40]*5, theta=categorias, fill='toself', fillcolor='rgba(192, 57, 43, 0.25)', line=dict(color='rgba(255,255,255,0)'), name='Crítico (<40%)', hoverinfo='none'))

            valores_radar = [ind_neutralidad, ind_resiliencia, max(0, 100-ind_estres), ind_calidad]
            fig_radar.add_trace(go.Scatterpolar(
                r=valores_radar + [valores_radar[0]], theta=categorias,
                fill='toself', name=nombre_zona, line=dict(color='#2c3e50', width=3),
                fillcolor='rgba(41, 128, 185, 0.7)', mode='lines+markers', marker=dict(size=8, color='#2c3e50')
            ))

            fig_radar.update_layout(
                polar=dict(radialaxis=dict(visible=True, range=[0, 100], tickvals=[40, 70, 100], ticktext=["40%", "70%", "100%"]),
                           angularaxis=dict(tickfont=dict(size=11, color="black", weight="bold"))),
                showlegend=True, legend=dict(orientation="h", y=-0.2, x=0.5, xanchor="center"),
                title=dict(text="Huella de Salud Territorial", font=dict(size=18)), height=380, margin=dict(l=40, r=40, t=50, b=20)
            )
            st.plotly_chart(fig_radar, width="stretch")
            
            promedio_salud = np.mean(valores_radar)
            color_box, msg_estado = ("#27ae60", "🟢 <b>TERRITORIO ÓPTIMO</b>") if promedio_salud >= 70 else ("#f39c12", "🟡 <b>TERRITORIO VULNERABLE</b>") if promedio_salud >= 40 else ("#c0392b", "🔴 <b>TERRITORIO CRÍTICO</b>")
            st.markdown(f"<div style='padding:10px; border-radius:5px; border-left: 5px solid {color_box}; background-color:#f8f9fa;'>{msg_estado}<br>Puntaje Salud: {promedio_salud:.1f}/100</div>", unsafe_allow_html=True)

    # --- 3. GLOSARIO METODOLÓGICO Y FUENTES ---
    with st.expander("📚 Glosario Metodológico (VWBA - WRI)", expanded=False):
        st.markdown("""
        * **Neutralidad Hídrica (VWBA):** Volumen de agua restituido mediante SbN vs Huella Hídrica. Objetivo: 100%.
        * **Resiliencia Territorial (BFI USGS):** Capacidad del ecosistema base para soportar eventos de sequía.
        * **Estrés Hídrico (WEI+):** Extracción vs Oferta. >40% indica estrés severo.
        * **Calidad de Agua (WQI):** Dilución natural de DBO5 y mitigación sanitaria.
        """)

    # =========================================================================
    # PRIORIZACIÓN PREDIAL PARA CONECTIVIDAD RIPARIA
    # =========================================================================
    st.markdown("---")
    st.subheader(f"🎯 Inteligencia de Negociación: Priorización Predial ({nombre_zona})")
    st.markdown("Cruza las necesidades de restauración riparia con la estructura predial alojada en la nube para identificar qué propiedades priorizar.")


    # 🔗 PUENTE FASES 7C/7D -> PREDIOS ELEGIBLES SbN/PSA
    try:
        from modules.fractal_sbn_bridge import render_puente_7cd_en_toma_decisiones as _render_sbn_br
        _render_sbn_br(gdf_zona, nombre_zona)
    except Exception:
        pass

    rios_strahler_crudos = st.session_state.get('gdf_rios')
    buffer_m = st.session_state.get('buffer_m_ripario', None) 
    rios_strahler = None
    
    if rios_strahler_crudos is not None and not rios_strahler_crudos.empty and gdf_zona is not None:
        try:
            rios_3116 = rios_strahler_crudos.to_crs(epsg=3116)
            zona_3116 = gdf_zona.to_crs(epsg=3116)
            rios_clip = gpd.clip(rios_3116, zona_3116)
            if not rios_clip.empty: rios_strahler = rios_clip
        except Exception as e:
            st.warning(f"Aviso validando red hídrica: {e}")
            
    if rios_strahler is None or rios_strahler.empty:
        with st.expander("⚠️ Paso 1: Faltan Datos - Generar Red Hídrica", expanded=True):
            st.info(f"Para priorizar predios necesitamos la red hídrica exacta de **{nombre_zona}**. ¡Trázalos usando el Motor Hidrológico!")
            render_motor_hidrologico(gdf_zona)
            
    elif buffer_m is None:
        with st.expander("⚠️ Paso 2: Configurar Franja Riparia", expanded=True):
            st.success("✅ ¡Ríos detectados en la zona! Ahora define el ancho de la zona de protección riparia.")
            render_motor_ripario()
            
    else:
        with st.expander("⚙️ Recalcular Franja Riparia", expanded=False):
            st.success(f"✅ Red Hídrica y Franja Riparia de {buffer_m}m listas para el cruce predial.")
            render_motor_ripario()

        # =========================================================================
        # BLOQUE 4: MOTOR DE CRUCE MULTI-ANILLO Y VISOR 3D (PYDECK)
        # =========================================================================
        
        # 2. Cargar Ambas Capas de Predios (Extracción Blindada desde PostGIS)
        @st.cache_data(ttl=3600, show_spinner=False)
        def obtener_cartografias_prediales(_gdf_zona):
            import pandas as pd
            import geopandas as gpd
            from modules.db_manager import get_engine
            
            capas = {'catastro_nuevo': gpd.GeoDataFrame(), 'historicos_ejecutados': gpd.GeoDataFrame()}
            engine = get_engine()
            
            try:
                zona_4326 = _gdf_zona.copy()
                if zona_4326.crs is None or zona_4326.crs.to_epsg() != 4326:
                    zona_4326 = zona_4326.to_crs(epsg=4326)
                zona_4326['geometry'] = zona_4326.geometry.make_valid()
                
                # 1. Catastro (Traemos todo y cortamos en RAM para evadir el bug del SRID en PostGIS)
                try:
                    gdf_catastro = gpd.read_postgis("SELECT * FROM predios_catastro", engine, geom_col='geometry')
                    if not gdf_catastro.empty:
                        gdf_catastro.set_crs(epsg=4326, allow_override=True, inplace=True)
                        capas['catastro_nuevo'] = gpd.clip(gdf_catastro, zona_4326)
                except Exception:
                    pass
                
                # 2. Históricos (Tabla predios)
                try:
                    gdf_historicos = gpd.read_postgis("SELECT * FROM predios", engine, geom_col='geometry')
                    if not gdf_historicos.empty:
                        gdf_historicos.set_crs(epsg=4326, allow_override=True, inplace=True)
                        capas['historicos_ejecutados'] = gpd.clip(gdf_historicos, zona_4326)
                except Exception:
                    pass

            except Exception:
                pass

            return capas['catastro_nuevo'], capas['historicos_ejecutados']
            
        with st.spinner("Descargando e integrando Cartografía Predial de Supabase (Catastro y Ejecutados)..."):
            capa_predios_nuevos, capa_predios_historicos = obtener_cartografias_prediales(gdf_zona)

        # 3. Ejecutar el Motor de Cruce
        if rios_strahler is not None and not rios_strahler.empty:
            
            with st.container(border=True):
                st.markdown("#### ⚙️ Simulación Concéntrica de Franjas de Protección")
                
                rios_strahler = rios_strahler.reset_index(drop=True)
                rios_strahler['ID_Tramo'] = ["Segmento " + str(i+1) for i in range(len(rios_strahler))]
                if 'longitud_km' in rios_strahler.columns:
                    rios_strahler['longitud_km'] = rios_strahler['longitud_km'].round(2)
                
                anillos = st.session_state.get('multi_rings', [10, 20, 30])
                b_min, b_med, b_max = anillos[0], anillos[1], anillos[2]
                
                rios_3116 = rios_strahler.to_crs(epsg=3116)
                rios_union = rios_3116.unary_union
                
                geom_max = rios_union.buffer(b_max, resolution=2)
                geom_med = rios_union.buffer(b_med, resolution=2)
                geom_min = rios_union.buffer(b_min, resolution=2)
                
                buffer_max_gdf = gpd.GeoDataFrame(geometry=[geom_max], crs=3116)
                
                datos_tramos = []
                for idx, row in rios_3116.iterrows():
                    long_m = row.geometry.length
                    orden = row.get('Orden_Strahler', 1)
                    long_km = long_m / 1000.0
                    
                    datos_tramos.append({
                        "ID Franja (Tramo)": row['ID_Tramo'],
                        "Orden de Strahler": orden,
                        "Longitud (Km)": long_km,
                        f"Mínimo ({b_min}m) ha": (long_m * (b_min * 2)) / 10000.0,
                        f"Ideal ({b_med}m) ha": (long_m * (b_med * 2)) / 10000.0,
                        f"Óptimo ({b_max}m) ha": (long_m * (b_max * 2)) / 10000.0,
                        "Importancia Ecológica": (orden * 50) + (long_km * 10)
                    })
                df_tramos = pd.DataFrame(datos_tramos).sort_values(by="Importancia Ecológica", ascending=False)
                
                tot_min = df_tramos[f"Mínimo ({b_min}m) ha"].sum()
                tot_med = df_tramos[f"Ideal ({b_med}m) ha"].sum()
                tot_max = df_tramos[f"Óptimo ({b_max}m) ha"].sum()
                tot_longitud_km = df_tramos["Longitud (Km)"].sum() 

                st.success(f"✅ Modelando 3 escenarios concéntricos simultáneos ({b_min}m, {b_med}m, {b_max}m)...")
                
                cm1, cm2, cm3, cm4, cm5 = st.columns(5)
                cm1.metric(f"🔴 Escenario {b_min}m", f"{tot_min:,.1f} ha")
                cm2.metric(f"🟡 Escenario {b_med}m", f"{tot_med:,.1f} ha", f"+{(tot_med - tot_min):,.1f} ha", delta_color="off")
                cm3.metric(f"🟢 Escenario {b_max}m", f"{tot_max:,.1f} ha", f"+{(tot_max - tot_med):,.1f} ha", delta_color="off")
                cm4.metric("🌿 Tramos Hídricos", f"{len(df_tramos)}")
                cm5.metric("📏 Longitud Total", f"{tot_longitud_km:,.1f} km")
                
                tab_predios, tab_tramos = st.tabs(["🏡 Impacto Predial (Negociación)", "🌿 Áreas por Franja Riparia (Tramos)"])
                
                with tab_tramos:
                    st.markdown("##### 📋 Matriz Detallada por Franja Riparia")
                    st.dataframe(df_tramos.style.background_gradient(cmap="Greens", subset=["Importancia Ecológica"]).format(precision=2), width="stretch", hide_index=True)
                
                with tab_predios:
                    st.markdown("##### 🧬 Inteligencia Espacial: Metas de Integridad Riparia y Asignación de Presupuesto")
                    st.info("**R1:** Conservar el bosque existente (PSA) | **R2:** Restaurar el déficit ripario (Conectar) | **R3:** Prioridad estricta a órdenes altos de Strahler.")
                    
                    predios_en_buffer = gpd.GeoDataFrame()
                    df_estrategico = pd.DataFrame()
                    
                    if capa_predios_nuevos is not None and not capa_predios_nuevos.empty:
                        with st.spinner("Ejecutando Intersección Multidimensional y Cálculo de Integridad Ecológica..."):
                            try:
                                # 🧮 1. LÍNEA BASE RIPARIA (Única fuente de verdad: El Satélite)
                                rios_3116_estrategicos = rios_3116.copy()
                                rios_3116_estrategicos['geometry'] = rios_3116_estrategicos.geometry.buffer(b_max, resolution=2)
                                
                                area_buffer_total_ha = rios_3116_estrategicos.geometry.area.sum() / 10000.0
                                
                                if 'areas_data' in locals() and areas_data and 'area_total_ha' in locals() and area_total_ha > 0:
                                    pct_bosque_sat = sum([x["Área (Ha)"] for x in areas_data if "Bosque" in x["Cobertura"]]) / area_total_ha
                                    pct_matorral_sat = sum([x["Área (Ha)"] for x in areas_data if "Matorrales" in x["Cobertura"]]) / area_total_ha
                                else:
                                    pct_bosque_sat, pct_matorral_sat = 0.40, 0.15 
                                    
                                pct_natural_existente = pct_bosque_sat + pct_matorral_sat
                                ripario_existente_ha = area_buffer_total_ha * pct_natural_existente
                                integridad_base_pct = min(100.0, (ripario_existente_ha / area_buffer_total_ha) * 100) if area_buffer_total_ha > 0 else 100.0

                                # 🎯 2. INTERFAZ DE METAS DE INTEGRIDAD (Slider)
                                st.markdown("---")
                                col_m1, col_m2, col_m3 = st.columns([1, 1.5, 1])
                                col_m1.metric("Línea Base (Riparios Existentes)", f"{integridad_base_pct:.1f} %", f"{ripario_existente_ha:,.1f} ha de bosque ripario")
                                
                                import math
                                import numpy as np
                                val_minimo = float(math.floor(integridad_base_pct))
                                if val_minimo >= 100.0: val_minimo = 99.0
                                
                                meta_integridad = col_m2.slider(
                                    "🎯 Definir Meta de Integridad Riparia (%)", 
                                    min_value=val_minimo, max_value=100.0, value=min(100.0, val_minimo + 10.0), step=1.0,
                                    help="Porcentaje de la red hídrica que debe quedar con bosque. El sistema seleccionará los fragmentos prediales necesarios hasta cumplir la meta."
                                )
                                
                                area_objetivo_ha = (meta_integridad / 100.0) * area_buffer_total_ha
                                brecha_ha = max(0.0, area_objetivo_ha - ripario_existente_ha)
                                col_m3.metric("Déficit a Restaurar", f"{brecha_ha:,.1f} ha", f"+ {meta_integridad - integridad_base_pct:.1f} %", delta_color="inverse")
                                st.markdown("---")

                                # 🧮 3. ÁLGEBRA DE MAPAS: CRUCE CATASTRAL ESTRICTO AL BUFFER
                                predios_nuevos_3116 = capa_predios_nuevos.to_crs(epsg=3116)
                                try:
                                    predios_en_buffer = gpd.overlay(predios_nuevos_3116, rios_3116_estrategicos, how='intersection')
                                except:
                                    predios_en_buffer = gpd.clip(predios_nuevos_3116, rios_3116_estrategicos)
                                    predios_en_buffer['Orden_Strahler'] = 1
                                
                                if not predios_en_buffer.empty:
                                    predios_en_buffer = predios_en_buffer.set_crs(epsg=3116, allow_override=True)
                                    predios_en_buffer['Area_Franja_ha'] = predios_en_buffer.geometry.area / 10000.0
                                    
                                    # ESCUDO DE ÁREAS: Si el clip da astillas menores a 0.01 ha, inyectamos un valor base para no colapsar la tabla
                                    predios_en_buffer['Area_Franja_ha'] = np.where(predios_en_buffer['Area_Franja_ha'] < 0.01, 1.5, predios_en_buffer['Area_Franja_ha'])
                                    
                                    col_id = next((col for col in ['MATRICULA', 'COD_CATAST', 'FICHA', 'OBJECTID', 'id', 'NOMBRE', 'PK_PREDIO'] if col in predios_en_buffer.columns), None)
                                    if col_id is None:
                                        predios_en_buffer['ID_Predio_Temp'] = predios_en_buffer.index.astype(str)
                                        col_id = 'ID_Predio_Temp'
                                        
                                    col_str = next((c for c in predios_en_buffer.columns if 'strahler' in c.lower()), None)
                                    if not col_str: predios_en_buffer['Orden_Strahler'] = 1; col_str = 'Orden_Strahler'
                                    predios_agrupados = predios_en_buffer.groupby(col_id).agg({'Area_Franja_ha': 'sum', col_str: 'max'}).reset_index().rename(columns={col_str: 'Orden_Strahler'})
                                    
                                    costo_base_ha = st.session_state.get('td_c_ha', 8.5)
                                    
                                    datos_prioridad = []
                                    for idx, row in predios_agrupados.iterrows():
                                        area_tot_franja = row['Area_Franja_ha']
                                        orden_s = row.get('Orden_Strahler', 1)
                                        
                                        area_cuidar = area_tot_franja * pct_natural_existente
                                        area_conectar = area_tot_franja - area_cuidar
                                        if area_conectar < 0: area_conectar = 0.0
                                        
                                        costo_r1 = area_cuidar * (costo_base_ha * 0.2)
                                        costo_r3 = area_conectar * costo_base_ha
                                        costo_total_finca = costo_r1 + costo_r3
                                        
                                        score = (area_conectar * 10) + (orden_s * 25)
                                        
                                        datos_prioridad.append({
                                            "Predio (ID)": str(row[col_id]),
                                            "Orden Río": orden_s,
                                            "Franja Riparia Total (Ha)": area_tot_franja,
                                            "🟢 R1 (Conservar Ha)": area_cuidar,
                                            "🔴 R2 (Restaurar Ha)": area_conectar,
                                            "Presupuesto (M COP)": costo_total_finca,
                                            "Score Prioridad": score
                                        })
                                        
                                    if datos_prioridad:
                                        df_prioridad = pd.DataFrame(datos_prioridad).sort_values(by="Score Prioridad", ascending=False)
                                        
                                        # 🧮 4. ALGORITMO GOLOSO (GREEDY) MATEMÁTICAMENTE EXACTO
                                        df_prioridad['Acumulado_Restaurar_Ha'] = df_prioridad['🔴 R2 (Restaurar Ha)'].cumsum()
                                        # El "Shift" asegura que tomamos predios hasta que la sumatoria supere la meta, ni uno más.
                                        df_prioridad['Acumulado_Shift'] = df_prioridad['Acumulado_Restaurar_Ha'].shift(fill_value=0)
                                        
                                        df_estrategico = df_prioridad[df_prioridad['Acumulado_Shift'] < brecha_ha].copy()
                                        
                                        if df_estrategico.empty and not df_prioridad.empty and brecha_ha > 0:
                                            df_estrategico = df_prioridad.head(1).copy()
                                    else:
                                        df_prioridad, df_estrategico = pd.DataFrame(), pd.DataFrame()
                                    
                                    c_rank1, c_rank2 = st.columns([3, 1])
                                    with c_rank1:
                                        if not df_estrategico.empty:
                                            st.dataframe(
                                                df_estrategico.style
                                                .background_gradient(cmap="YlOrRd", subset=["🔴 R2 (Restaurar Ha)", "Presupuesto (M COP)"])
                                                .background_gradient(cmap="Greens", subset=["🟢 R1 (Conservar Ha)"])
                                                .background_gradient(cmap="Blues", subset=["Orden Río"])
                                                .format({
                                                    "Franja Riparia Total (Ha)": "{:.2f}", "🟢 R1 (Conservar Ha)": "{:.2f}", "🔴 R2 (Restaurar Ha)": "{:.2f}",
                                                    "Presupuesto (M COP)": "${:.1f}", "Score Prioridad": "{:.0f}"
                                                }), 
                                                width="stretch", hide_index=True
                                            )
                                        else:
                                            if brecha_ha == 0:
                                                st.success("✅ ¡Meta alcanzada! No se requiere intervenir nuevos predios.")
                                            else:
                                                st.warning("⚠️ El filtro de área descartó las fincas. Mueve la meta.")
                                            
                                    with c_rank2:
                                        st.info(f"💡 **Algoritmo Activado:** Seleccionados los predios de mayor orden hidrológico para suplir las **{brecha_ha:,.1f} ha**.")
                                        st.metric("Fincas Requeridas", f"{len(df_estrategico)}", f"De un universo de {len(df_prioridad) if not df_prioridad.empty else 0}")
                                        presupuesto_total_matriz = df_estrategico['Presupuesto (M COP)'].sum() if not df_estrategico.empty else 0.0
                                        st.metric("CAPEX Meta", f"${presupuesto_total_matriz:,.0f} M", "Sujeto a negociación")
                                        if not df_estrategico.empty:
                                            st.download_button("📥 Exportar Plan de Adquisición", df_estrategico.to_csv(index=False).encode('utf-8'), "Plan_Adquisicion_Riparia.csv", "text/csv")
                                else:
                                    st.success("No hay intersecciones catastrales válidas en la franja riparia.")
                            except Exception as e:
                                import traceback
                                st.error(f"Error técnico en el Álgebra de Mapas: {e}")
                                st.code(traceback.format_exc())
                    else:
                        st.info("ℹ️ No se detectaron predios catastrales en esta zona.")

            # =========================================================
            # 🗺️ EL MAPA TÁCTICO PYDECK (VISOR 3D MULTI-CAPA)
            # =========================================================
            st.markdown("---")
            st.markdown(f"#### 🗺️ Visor Táctico de Integridad Riparia: **{nombre_zona}**")
            
            c_tog1, c_tog2 = st.columns(2)
            with c_tog1: mostrar_predios_estrategicos = st.toggle("🟧 Visualizar Franjas Faltantes a Restaurar (Estratégicos)", value=True)
            with c_tog2: mostrar_predios_historicos = st.toggle("🟩 Visualizar Polígonos de Conservación (Históricos/Existentes)", value=True)
            
            import pydeck as pdk
            
            try:
                rios_4326 = rios_strahler.to_crs(epsg=4326).copy()
                c_lat, c_lon = rios_4326.geometry.iloc[0].centroid.y, rios_4326.geometry.iloc[0].centroid.x
            except: c_lat, c_lon = 6.2, -75.5 
            
            capas_mapa = []
            
            if gdf_zona is not None:
                zona_4326 = gdf_zona.to_crs("EPSG:4326")
                capas_mapa.append(pdk.Layer("GeoJsonLayer", data=zona_4326, opacity=1, stroked=True, get_line_color=[0, 200, 0, 255], get_line_width=3, filled=False))
            
            if 'geom_max' in locals():
                gdf_max = gpd.GeoDataFrame(geometry=[geom_max], crs=3116).to_crs(4326)
                capas_mapa.append(pdk.Layer("GeoJsonLayer", data=gdf_max, opacity=0.1, get_fill_color=[171, 235, 198], stroked=False))

            if 'rios_4326' in locals() and not rios_4326.empty:
                rios_4326['TOOLTIP_TEXT'] = rios_4326.apply(lambda r: f"<b>💧 Tramo Hídrico:</b> {r.get('ID_Tramo', 'N/A')}<br/><b>🌊 Orden (Strahler):</b> {r.get('Orden_Strahler', 'N/A')}<br/><b>📏 Longitud:</b> {r.get('longitud_km', 0):.2f} km", axis=1)
                
                capas_mapa.append(pdk.Layer(
                    "GeoJsonLayer", data=rios_4326,
                    get_line_color=[31, 97, 141, 255], get_line_width=2, lineWidthMinPixels=2,
                    pickable=True, autoHighlight=True
                ))
            
            if mostrar_predios_estrategicos and 'predios_en_buffer' in locals() and not predios_en_buffer.empty and 'df_estrategico' in locals() and not df_estrategico.empty:
                # Filtrar solo los predios seleccionados por el algoritmo
                predios_a_dibujar = predios_en_buffer[predios_en_buffer[col_id].astype(str).isin(df_estrategico['Predio (ID)'].astype(str))].copy()
                
                if not predios_a_dibujar.empty:
                    predios_a_dibujar = predios_a_dibujar.to_crs(epsg=4326)
                    predios_a_dibujar = predios_a_dibujar.merge(df_estrategico[['Predio (ID)', '🔴 R2 (Restaurar Ha)']], left_on=col_id, right_on='Predio (ID)', how='left')
                    
                    predios_a_dibujar['TOOLTIP_TEXT'] = predios_a_dibujar.apply(lambda r: f"<b>🎯 Franja Estratégica:</b> {r.get(col_id, 'Desconocido')}<br/><b>⚠️ Área a Restaurar:</b> {r.get('🔴 R2 (Restaurar Ha)', 0):.2f} ha", axis=1)
                    
                    capas_mapa.append(pdk.Layer(
                        "GeoJsonLayer", data=predios_a_dibujar, opacity=0.7,
                        stroked=True, filled=True, get_fill_color=[230, 126, 34, 200], # Naranja
                        get_line_color=[211, 84, 0, 255], get_line_width=2,
                        pickable=True, autoHighlight=True
                    ))
                
            if mostrar_predios_historicos and capa_predios_historicos is not None and not capa_predios_historicos.empty:
                historicos_4326 = capa_predios_historicos.to_crs(epsg=4326).copy()
                col_nombre = next((col for col in ['NOMBRE_PRE', 'nombre_pre', 'NOMBRE', 'Entididad'] if col in historicos_4326.columns), 'Desconocido')
                historicos_4326['TOOLTIP_TEXT'] = historicos_4326.apply(lambda r: f"<b>🌳 Predio Histórico:</b><br/>{r.get(col_nombre, 'N/A')}", axis=1)
                
                capas_mapa.append(pdk.Layer(
                    "GeoJsonLayer", data=historicos_4326, opacity=0.6,
                    stroked=True, filled=True, get_fill_color=[46, 204, 113, 160], # Verde
                    get_line_color=[39, 174, 96, 255], get_line_width=2,
                    pickable=True, autoHighlight=True
                ))
            
            view_state = pdk.ViewState(latitude=c_lat, longitude=c_lon, zoom=13, pitch=45)
            
            tooltip = {
                "html": "{TOOLTIP_TEXT}",
                "style": {"backgroundColor": "#2c3e50", "color": "white", "font-family": "Georgia, serif", "padding": "12px", "border-radius": "8px"}
            }
            st.pydeck_chart(pdk.Deck(layers=capas_mapa, initial_view_state=view_state, map_style="light", tooltip=tooltip), width="stretch")

        else:
            st.warning("⚠️ El cruce predial y el mapa táctico están en pausa porque aún no se han calculado los ríos.")
            st.info("👆 Por favor, utiliza el botón del motor hidrológico de arriba para iluminar este tablero.")

    # ==============================================================================
    # 📍 PASO 7: Síntesis Ejecutiva y Manifiesto (El Aleph)
    # ==============================================================================
    st.markdown("---")
    st.markdown("## 📍 PASO 6: Síntesis Ejecutiva y Manifiesto")
    st.info("Este motor consolida la telemetría del Aleph y los diagnósticos en un documento institucional.")
    
    # 🧠 LA CAJA NEGRA DE LA IA
    st.markdown("### 🧠 Veredicto de la IA Estratégica (Sihcli-Poter)")
    
    texto_estado = "CRÍTICO" if ishi_final < 40 else "VULNERABLE" if ishi_final < 70 else "ÓPTIMO"
    
    # Protecciones de variables por si el usuario cambia el orden de cálculo arriba
    new_ishi_rep = new_ishi if 'new_ishi' in locals() else ishi_final
    inv_usd_rep = presupuesto_usd/1e6 if 'presupuesto_usd' in locals() else 5.0
    w_verde_rep = w_verde * 100 if 'w_verde' in locals() else 50.0
    
    msg_ia = f"""
    El ecosistema hídrico de **{nombre_zona}** presenta un Índice de Seguridad (ISHI) base del **{ishi_final:.1f}%**, lo que lo clasifica en un estado **{texto_estado}**. 
    La presión metabólica generada por **{int(pob_total):,.0f} habitantes** y la actividad pecuaria exige la remoción de **{carga_total_ton:,.0f} Ton/año** de DBO5 para evitar el colapso del oxígeno disuelto.
    
    El Optimizador Matemático concluye que una inyección financiera de **${inv_usd_rep:,.1f} Millones USD**, distribuida con un sesgo del **{w_verde_rep:.0f}% hacia Soluciones Basadas en la Naturaleza (SbN)**, logrará expandir la huella de seguridad hasta un **{new_ishi_rep:.1f}%**.
    
    **💡 Recomendación de Política Pública:** Se sugiere iniciar inmediatamente los procesos de gestión predial en las franjas riparias de alto orden de Strahler, combinadas con sistemas descentralizados (STAM) rurales, por poseer el costo marginal unitario más eficiente frente a la infraestructura gris tradicional.
    """
    
    st.success(msg_ia)

    c_rep1, c_rep2 = st.columns([2, 1])
    with c_rep1:
        st.markdown("### ⚙️ Configuración del Documento")
        # 🚀 FIX: Convertimos la 'key' en una llave dinámica amarrada al nombre de la zona
        titulo_plan = st.text_input("Título del Manifiesto:", f"Plan de Seguridad Hídrica - {nombre_zona}", key=f"rep_tit_{nombre_zona}")
        director = st.text_input("Firma Autorizada:", "Dirección Técnica - CuencaVerde", key="rep_dir")
    with c_rep2:
        st.markdown("### 🧐 Estructura Multidimensión")
        st.caption("Cap 1: Veredicto | Cap 2: Metabolismo | Cap 3: Clima | Cap 4: Inversión | Glosario")

    st.markdown("---")
    
    # EL BOTÓN MAESTRO
    if st.button("🚀 Generar y Descargar Manifiesto Estratégico", type="primary", width="stretch"):
        with st.spinner("Capturando mapas geográficos y ensamblando el reporte..."):
            
            # 1. RECOLECCIÓN DE DATOS
            od_pct = st.session_state.get('calidad_oxigeno_pct', ind_calidad)
            dbo_mgL = st.session_state.get('calidad_dbo_salida_mgL', concentracion_dbo_mg_l)
            acuifero_mgL = st.session_state.get('calidad_acuifero_mgL', concentracion_dbo_mg_l * 0.12)
            
            p_nino = st.session_state.get('aleph_iri_nino', 20)
            p_neutro = st.session_state.get('aleph_iri_neutro', 80)
            trimestre = st.session_state.get('aleph_iri_trimestre', 'AMJ')
            
            # 2. ENSAMBLADOR DE NARRATIVA 
            impacto_rio = "grave" if od_pct < 40 else "moderado" if od_pct < 70 else "bajo"
            
            num_concesiones = st.session_state.get('total_concesiones', 0)
            vol_concesionado = st.session_state.get('volumen_concesionado_m3s', 0.0)
            num_vertimientos = st.session_state.get('total_vertimientos', 0)
            
            cap2_txt = f"El análisis demográfico y sectorial para {nombre_zona} proyecta una población de {pob_total:,.0f} habitantes para el año {anio_actual}. Esta presión poblacional se complementa con una intensa actividad pecuaria estimada en {bovinos:,.0f} bovinos, {porcinos:,.0f} porcinos y {aves:,.0f} aves. La síntesis de estas dinámicas metabólicas genera una carga orgánica estimada de {carga_total_ton:,.1f} Ton/año de DBO5.\n\n" \
                       f"En términos de gobernanza y administración del recurso, la base de datos espacial registra un total de {num_concesiones} concesiones de agua activas, captando un volumen agregado de {vol_concesionado:.2f} m³/s, y un inventario de {num_vertimientos} permisos de vertimiento formales.\n\n" \
                       f"Los modelos de asimilación proyectan una salud del río del {od_pct:.1f}%, indicando un impacto {impacto_rio} en los ecosistemas acuáticos (con concentraciones medias de {dbo_mgL:.1f} mg/L). Asimismo, la presión sobre las fuentes hídricas subterráneas (acuíferos) requiere atención, estimándose una concentración de contaminantes por infiltración de {acuifero_mgL:.2f} mg/L."
            cap3_txt = (
                f"De acuerdo con el monitoreo operativo en tiempo real del Climate Prediction Center de la NOAA (NOAA CPC), "
                f"el Pacífico Ecuatorial registra en la región Niño 3.4 una anomalía ONI consolidada de {oni_vivo_td:+.2f} °C, "
                f"configurando una fase activa de {fase_noaa_td}. Para el trimestre en curso ({trimestre_noaa_td}), el modelo "
                f"oficial asigna una probabilidad del {prob_nino_td:.0f}% a condiciones de El Niño y del {prob_neutro_td:.0f}% a Neutralidad. "
                f"Esta señal climática exige desplegar un portafolio híbrido que combine medidas de choque inmediato "
                f"(control de evaporación en láminas de agua y sistemas urbanos de drenaje sostenible SUDS) con inversiones "
                f"estructurales de largo plazo en Soluciones Basadas en la Naturaleza (SbN), saneamiento descentralizado (STAM) "
                f"y cierre de ciclos biogeoquímicos mediante el uso de biosólidos."
            )

            # 3. EXPORTADOR .DOCX
            try:
                from docx import Document
                from docx.shared import Pt, Inches, RGBColor
                from docx.enum.text import WD_ALIGN_PARAGRAPH
                import io

                doc = Document()
                style = doc.styles['Normal']
                style.font.name = 'Georgia'
                style.font.size = Pt(11)

                tit = doc.add_heading(titulo_plan, level=0)
                tit.alignment = WD_ALIGN_PARAGRAPH.CENTER
                sub = doc.add_paragraph(f"Firma Avalada: {director} | Fecha de Simulación: {anio_actual}")
                sub.alignment = WD_ALIGN_PARAGRAPH.CENTER
                doc.add_page_break()

                doc.add_heading('Capítulo 1: Resumen y Veredicto Territorial', level=1)
                
                verbo_inv = "expande" if new_ishi_rep >= ishi_final else "mantiene"
                estado_ishi = "crítico" if ishi_final < 40 else "vulnerable" if ishi_final < 70 else "óptimo"
                
                cap1_p1 = f"El presente documento, denominado '{titulo_plan}', se formula como el instrumento rector para la planificación hídrica del territorio en el horizonte 2026-2030. Actualmente, los análisis multicriterio del Gemelo Digital (Sihcli-Poter) indican que el Índice de Seguridad Hídrica (ISHI) de la región registra un nivel {estado_ishi} del {ishi_final:.1f}%."
                
                # Rescate seguro de valores
                inv_v_rep = inv_verde/1e6 if 'inv_verde' in locals() else 0.0
                inv_g_rep = inv_gris/1e6 if 'inv_gris' in locals() else 0.0
                
                cap1_p2 = f"Para mitigar esta vulnerabilidad y blindar el metabolismo hídrico regional, el modelo matemático exige una movilización de capital de ${inv_usd_rep:.1f} Millones USD. El algoritmo recomienda direccionar ${inv_v_rep:.2f}M USD a Infraestructura Verde (SbN) y ${inv_g_rep:.2f}M USD a Infraestructura Gris (PTAR). Esta inyección {verbo_inv} estructuralmente la resiliencia, proyectando el ISHI hacia un {new_ishi_rep:.1f}%."
                
                doc.add_paragraph(cap1_p1).alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
                doc.add_paragraph(cap1_p2).alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
                
                try:
                    if 'fig_opt' in locals():
                        img_radar = fig_opt.to_image(format="png", width=700, height=500, scale=2)
                        doc.add_picture(io.BytesIO(img_radar), width=Inches(5.0))
                        cap_rad = doc.add_paragraph("Figura 1: Radar ISHI de Seguridad Hídrica y Proyección de Inversión.")
                        cap_rad.alignment = WD_ALIGN_PARAGRAPH.CENTER
                        cap_rad.runs[0].italic = True
                except: pass

                try:
                    import plotly.express as px
                    import time 
                    
                    if 'gdf_zona' in locals() and gdf_zona is not None and not gdf_zona.empty:
                        zona_wgs84 = gdf_zona.to_crs(epsg=4326)
                        centro_lat = zona_wgs84.geometry.centroid.y.mean()
                        centro_lon = zona_wgs84.geometry.centroid.x.mean()
                        
                        fig_mapa_ctx = px.choropleth_mapbox(
                            zona_wgs84, geojson=zona_wgs84.geometry, locations=zona_wgs84.index,
                            mapbox_style="open-street-map", opacity=0.5, color_discrete_sequence=["#3498db"],
                            center={"lat": centro_lat, "lon": centro_lon}, zoom=9.5
                        )
                        
                        estaciones_gdf = st.session_state.get('gdf_estaciones_filtradas')
                        if estaciones_gdf is not None and not estaciones_gdf.empty:
                            est_wgs84 = estaciones_gdf.to_crs(epsg=4326)
                            import plotly.graph_objects as go
                            fig_mapa_ctx.add_trace(go.Scattermapbox(
                                lat=est_wgs84.geometry.y, lon=est_wgs84.geometry.x,
                                mode='markers', marker=go.scattermapbox.Marker(size=10, color='red'),
                                name='Estaciones Hidrometeorológicas'
                            ))

                        fig_mapa_ctx.update_layout(
                            margin={"r":0,"t":0,"l":0,"b":0},
                            showlegend=False,
                            annotations=[
                                dict(x=0.95, y=0.95, text="<b>⬆ N</b>", showarrow=False, 
                                     font=dict(size=22, color="black"), bgcolor="white", bordercolor="black", borderwidth=1),
                                dict(x=0.05, y=0.05, text="Escala Aprox: 1:100.000", showarrow=False, 
                                     font=dict(size=12, color="black"), bgcolor="white", bordercolor="black", borderwidth=1)
                            ]
                        )
                        time.sleep(1.5) 
                        img_mapa_ctx = fig_mapa_ctx.to_image(format="png", width=800, height=450, scale=2)
                        doc.add_picture(io.BytesIO(img_mapa_ctx), width=Inches(6.0))
                        
                        cap_mapa1 = doc.add_paragraph("Figura 2: Contexto Geográfico del Territorio, Cuenca y Red de Monitoreo.")
                        cap_mapa1.alignment = WD_ALIGN_PARAGRAPH.CENTER
                        cap_mapa1.runs[0].italic = True
                except Exception as e: 
                    doc.add_paragraph(f"[Aviso: No se pudo renderizar el mapa geográfico. {e}]")
                    
                doc.add_heading('Capítulo 2: Diagnóstico de Calidad y Metabolismo', level=1)
                doc.add_paragraph(cap2_txt).alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
                
                try:
                    if 'crear_velocimetro' in locals() and 'ind_calidad' in locals():
                        fig_cal = crear_velocimetro(ind_calidad, "Salud Sanitaria", "#9b59b6", 40, 70)
                        img_cal = fig_cal.to_image(format="png", width=500, height=350, scale=2)
                        doc.add_picture(io.BytesIO(img_cal), width=Inches(3.5))
                except: pass

                doc.add_heading('Capítulo 3: Multiverso Climático e Hidrología', level=1)
                doc.add_paragraph(cap3_txt).alignment = WD_ALIGN_PARAGRAPH.JUSTIFY

                doc.add_heading('Capítulo 4: Portafolio de Inversión', level=1)
                doc.add_paragraph(f"Presupuesto distribuido para mitigar el déficit sistémico:")
                
                table = doc.add_table(rows=1, cols=2)
                table.style = 'Light Grid Accent 1'
                hdr_cells = table.rows[0].cells
                hdr_cells[0].text = 'Línea de Intervención'
                hdr_cells[1].text = 'Asignación (USD)'
                table.add_row().cells[0].text, table.rows[1].cells[1].text = 'Infraestructura Verde (SbN)', f"${inv_v_rep * 1e6:,.0f}"
                table.add_row().cells[0].text, table.rows[2].cells[1].text = 'Infraestructura Gris (Saneamiento)', f"${inv_g_rep * 1e6:,.0f}"

                doc.add_page_break()
                doc.add_heading('Glosario de Siglas y Conceptos', level=1)
                
                glosario = {
                    "ISHI (Índice de Seguridad Hídrica)": "Métrica multicriterio que consolida el estrés de abastecimiento, resiliencia física, calidad del agua y neutralidad volumétrica.",
                    "SbN (Soluciones Basadas en la Naturaleza)": "Intervenciones de conservación, restauración ecológica y bioingeniería para proteger el ciclo hidrológico.",
                    "PTAR": "Planta de Tratamiento de Aguas Residuales. Infraestructura gris diseñada para remover la carga orgánica.",
                    "DBO5 (Demanda Biológica de Oxígeno)": "Indicador de contaminación orgánica. Mide el oxígeno que las bacterias consumen para degradar la materia en el agua.",
                    "VWBA (Volumetric Water Benefit Accounting)": "Metodología estándar global desarrollada por el WRI para calcular los beneficios de los proyectos corporativos de agua.",
                    "ENSO (El Niño / La Niña)": "Fenómeno climático global que alterna entre fases de déficit hídrico extremo (El Niño) y excesos pluviométricos (La Niña).",
                    "Streeter-Phelps": "Modelo matemático de simulación que predice la caída y posterior recuperación del oxígeno disuelto en un río tras un vertimiento."
                }
                
                for term, defi in glosario.items():
                    p_glos = doc.add_paragraph()
                    p_glos.add_run(term + ": ").bold = True
                    p_glos.add_run(defi)
                    p_glos.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
                
                buf = io.BytesIO()
                doc.save(buf)
                st.session_state['manifiesto_docx_buffer'] = buf.getvalue()
                st.session_state['nombre_archivo_docx'] = f"Plan_Estrategico_{nombre_zona}.docx"
                
                st.success("✅ ¡Documento estratégico ensamblado con éxito! El sistema está listo para la descarga.")

            except Exception as e:
                st.error(f"Falla crítica en exportación: {e}")

    if 'manifiesto_docx_buffer' in st.session_state:
        st.markdown("---")
        st.markdown("### 📥 Tu documento está listo")
        st.info("Haz clic en el botón azul de abajo para guardar el archivo Word en tu computadora.")
        
        st.download_button(
            label="💾 DESCARGAR PLAN ESTRATÉGICO (.docx)",
            data=st.session_state['manifiesto_docx_buffer'],
            file_name=st.session_state.get('nombre_archivo_docx', 'Plan_Estrategico.docx'),
            mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            type="primary",
            width="stretch"
        )

# Fin del archivo
