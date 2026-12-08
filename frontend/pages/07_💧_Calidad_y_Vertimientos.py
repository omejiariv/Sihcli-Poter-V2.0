# pages/07_💧_Calidad_y_Vertimientos.py

import os
import sys
import io
import unicodedata
import warnings
import requests

import pandas as pd
import numpy as np
import plotly.express as px
import plotly.graph_objects as go
import geopandas as gpd

import streamlit as st
from sqlalchemy import text

# --- 1. CONFIGURACIÓN DE PÁGINA (SIEMPRE PRIMERO) ---
st.set_page_config(page_title="Calidad y Vertimientos", page_icon="💧", layout="wide")
warnings.filterwarnings("ignore")

# --- 📂 IMPORTACIÓN ROBUSTA DE MÓDULOS ---
try:
    from modules import selectors
    from modules.config import Config
    from modules.utils import encender_gemelo_digital
    from modules.db_manager import get_engine
except ImportError:
    sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
    from modules import selectors
    from modules.config import Config
    from modules.utils import encender_gemelo_digital
    from modules.db_manager import get_engine

try:
    import modules.water_quality as wq
except ImportError:
    import water_quality as wq

# ==========================================
# 📂 NUEVO: MENÚ DE NAVEGACIÓN PERSONALIZADO
# ==========================================
selectors.renderizar_menu_navegacion("Calidad y Vertimientos")
encender_gemelo_digital()

st.title("💧 Demanda, Calidad del Agua y Metabolismo Hídrico")
st.markdown("Modelo integral del ciclo hidrosocial: Desde la captación y uso del recurso, hasta el análisis de vertimientos y la autodepuración de los cuerpos de agua receptores.")

# ====================================================================
# 🛡️ ESTRUCTURA RAÍZ: PREVENCIÓN DE VARIABLES HUÉRFANAS
# ====================================================================
carga_total_anual_ton = 0.0
max_dbo = 0.0
od_minimo = 0.0
max_od_sat = 0.0
oxigeno_salud_pct = 0.0
demanda_m3s = st.session_state.get('demanda_total_m3s', 0.0)

# Valores por defecto para Escenarios
cobertura_ptar = 15.0
eficiencia_ptar = 80.0
vol_suero = 2000.0
trat_porc = 20.0
trat_ave = 75.0

def normalizar_texto(texto):
    if pd.isna(texto): return ""
    texto_str = str(texto).lower().strip()
    return unicodedata.normalize('NFKD', texto_str).encode('ascii', 'ignore').decode('utf-8')

# ==============================================================================
# 🔌 CONECTORES A BASES DE DATOS MAESTRAS (CLOUD NATIVE)
# ==============================================================================
@st.cache_data(show_spinner=False, ttl=3600)
def cargar_maestros_nube(tipo="vertimientos"):
    """
    Descarga archivos públicos de Supabase aislando a GeoPandas de la red 
    para evitar el colapso del driver psycopg2 (PostgreSQL).
    """
    if tipo == "vertimientos": 
        archivo = "Vertimientos_Antioquia_Maestro.geojson"
    else: 
        archivo = "Metabolismo_Hidrico_Antioquia_Maestro.geojson"
        
    url_publica = f"https://ldunpssoxvifemoyeuac.supabase.co/storage/v1/object/public/sihcli_maestros/{archivo}"
    
    try:
        headers = {'User-Agent': 'Mozilla/5.0'}
        response = requests.get(url_publica, headers=headers, timeout=30)
        
        if response.status_code == 200:
            gdf_maestro = gpd.read_file(io.BytesIO(response.content))
            if not gdf_maestro.empty and gdf_maestro.crs != "EPSG:3116":
                gdf_maestro = gdf_maestro.to_crs(epsg=3116)
            return gdf_maestro
        else:
            return gpd.GeoDataFrame()
    except Exception as e:
        st.error(f"❌ Error descargando capa {tipo}: {e}")
        return gpd.GeoDataFrame()

@st.cache_data(show_spinner=False, ttl=3600)
def cargar_municipios():
    try:
        df = pd.read_parquet(Config.POBLACION_MAESTRA_URL)
        if 'departamento' in df.columns: df.rename(columns={'departamento': 'depto_nom'}, inplace=True)
        if not df.empty and 'municipio' in df.columns:
            df.dropna(subset=['municipio'], inplace=True)
            df['municipio'] = df['municipio'].astype(str).str.strip().str.title()
            df['municipio_norm'] = df['municipio'].apply(normalizar_texto)
            return df
    except: pass
    return pd.DataFrame()

@st.cache_data(show_spinner=False, ttl=3600)
def cargar_vertimientos():
    engine = get_engine()
    if engine is not None:
        try:
            with engine.connect() as conn:
                df = pd.read_sql(text("SELECT * FROM public.vw_sihcli_rurh_vertimientos"), conn)
            if not df.empty:
                df['caudal_vert_lps'] = pd.to_numeric(df.get('q_vert_lps', 0.0), errors='coerce').fillna(0.0)
                df['municipio_norm'] = df.get('municipio', '').apply(normalizar_texto)
                df['tipo_vertimiento'] = df.get('tipo_vertimiento', 'No Registrado').fillna('No Registrado')
                df['car_norm'] = df.get('autoridad', '').apply(normalizar_texto)
                df['Altitud_m'] = pd.to_numeric(df.get('altitud_m', np.nan), errors='coerce')
                df['coordenada_x'] = pd.to_numeric(df.get('lon', 0.0), errors='coerce').fillna(0.0)
                df['coordenada_y'] = pd.to_numeric(df.get('lat', 0.0), errors='coerce').fillna(0.0)
                ct = next((c for c in df.columns if c.lower() == 'territorio'), None)
                df['Territorio'] = df[ct].fillna('').astype(str).str.strip() if ct else ''
                return df
        except Exception as e:
            st.warning(f"⚠️ Error leyendo vw_sihcli_rurh_vertimientos ({e}).")
    return pd.DataFrame()

@st.cache_data(show_spinner=False, ttl=3600)
def cargar_concesiones():
    engine = get_engine()
    if engine is None: return pd.DataFrame()
    try:
        with engine.connect() as conn:
            df = pd.read_sql(text("SELECT * FROM public.vw_sihcli_rurh_concesiones"), conn)
        if df.empty: return pd.DataFrame()
        df['caudal_bruto_lps'] = pd.to_numeric(df.get('q_lps', 0.0), errors='coerce').fillna(0.0)
        df['caudal_lps'] = pd.to_numeric(df.get('q_consuntivo_lps', df['caudal_bruto_lps']), errors='coerce').fillna(0.0)
        df['coordenada_x'] = pd.to_numeric(df.get('lon', 0.0), errors='coerce').fillna(0.0)
        df['coordenada_y'] = pd.to_numeric(df.get('lat', 0.0), errors='coerce').fillna(0.0)
        ct = next((c for c in df.columns if c.lower() == 'territorio'), None)
        df['Territorio'] = df[ct].fillna('').astype(str).str.strip() if ct else ''
        df['municipio_norm'] = df.get('municipio', '').apply(normalizar_texto)
        df['car_norm'] = df.get('autoridad', '').apply(normalizar_texto)
        df['tipo_agua'] = df.get('tipo_recurso', 'Superficial').apply(lambda v: 'Subterránea' if 'subterr' in normalizar_texto(v) else 'Superficial')
        df['uso_detalle'] = df.get('uso_principal', 'No especificado').fillna('No especificado')
        df['estado'] = df.get('estado', 'Activo').fillna('Activo')
        df['es_vigente'] = df.get('es_vigente', True).fillna(True).astype(bool)
        df['qa_clase'] = df.get('qa_clase', 'consuntivo').fillna('consuntivo')
        def cls_uso(row):
            qa = str(row.get('qa_clase', '')).lower()
            u = normalizar_texto(row.get('uso_detalle', ''))
            if qa == 'no_consuntivo' or any(x in u for x in ['generaci', 'energ', 'hidroel', 'acuic', 'piscic']): return 'No Consuntivo (Energía/Acuíc.)'
            if any(x in u for x in ['domest', 'consumo humano', 'abastec']): return 'Doméstico'
            if any(x in u for x in ['agric', 'pecuar', 'riego']): return 'Agrícola/Pecuario'
            if any(x in u for x in ['industr', 'miner']): return 'Industrial'
            return 'Consuntivo General (SIRH)'
        df['Sector_Sihcli'] = df.apply(cls_uso, axis=1)
        return df
    except Exception as e:
        st.error(f"Error cargando vw_sihcli_rurh_concesiones: {e}")
        return pd.DataFrame()

df_rurh_global = cargar_concesiones()
if not df_rurh_global.empty:
    mv = df_rurh_global['es_vigente'] & df_rurh_global['qa_clase'].isin(['consuntivo', 'no_consuntivo'])
    st.session_state['aleph_concesiones_m3s'] = float(df_rurh_global.loc[mv, 'caudal_lps'].sum() / 1000.0)
    st.session_state['aleph_rurh_puntos'] = int(len(df_rurh_global))
        
@st.cache_data(show_spinner=False, ttl=3600)
def cargar_maestros_pecuarios():
    """Descarga los archivos maestros pecuarios desde Supabase a la memoria RAM"""
    import unicodedata
    urls = {
        "bovinos": f"{Config.BUCKET_MAESTROS}/Censo_Maestro_Bovinos.csv",
        "porcinos": f"{Config.BUCKET_MAESTROS}/Censo_Maestro_Porcinos.csv",
        "aves": f"{Config.BUCKET_MAESTROS}/Censo_Maestro_Aves.csv"
    }
    dfs = {}
    for key, url in urls.items():
        try:
            df_temp = pd.read_csv(url, encoding='utf-8-sig', sep=None, engine='python')
            df_temp.columns = df_temp.columns.str.upper().str.replace(' ', '_').str.strip()
            if 'MUNICIPIO' in df_temp.columns:
                df_temp['MUNICIPIO_NORM'] = df_temp['MUNICIPIO'].astype(str).str.upper().apply(
                    lambda x: unicodedata.normalize('NFKD', x).encode('ascii', 'ignore').decode('utf-8')
                )
            dfs[key] = df_temp
        except Exception:
            dfs[key] = pd.DataFrame()
    return dfs

@st.cache_data(show_spinner=False, ttl=86400)
def cargar_territorio_maestro():
    from supabase import create_client
    import io
    import unicodedata
    
    url_sb = st.secrets.get("SUPABASE_URL") or st.secrets.get("supabase", {}).get("url") or st.secrets.get("connections", {}).get("supabase", {}).get("SUPABASE_URL")
    key_sb = st.secrets.get("SUPABASE_KEY") or st.secrets.get("supabase", {}).get("key") or st.secrets.get("connections", {}).get("supabase", {}).get("SUPABASE_KEY")
        
    if not url_sb or not key_sb: return pd.DataFrame()
        
    try:
        cliente = create_client(url_sb, key_sb)
        res = cliente.storage.from_("sihcli_maestros").download("territorio_maestro.xlsx")
        df_territorio = pd.read_excel(io.BytesIO(res))
        
        def normalizar(texto):
            if pd.isna(texto): return ""
            return unicodedata.normalize('NFKD', str(texto).lower().strip()).encode('ascii', 'ignore').decode('utf-8')
            
        df_territorio.columns = df_territorio.columns.str.lower().str.strip()
        if 'municipio' in df_territorio.columns: df_territorio['municipio_norm'] = df_territorio['municipio'].apply(normalizar)
        if 'region' in df_territorio.columns: df_territorio['region'] = df_territorio['region'].astype(str).str.title()
        if 'car' in df_territorio.columns: df_territorio['car'] = df_territorio['car'].astype(str).str.upper()
        return df_territorio
    except Exception as e:
        return pd.DataFrame()

# ---------------------------------------------------------------------
# 🚀 INICIALIZACIÓN DE DATOS MAESTROS (LAZY LOADING)
# ---------------------------------------------------------------------
# No descargamos nada pesado todavía. Declaramos variables vacías o None.
df_mpios = None
df_concesiones = None
df_vertimientos = None
df_territorio = None
dict_pecuarios = None
df_bovinos, df_porcinos, df_aves = None, None, None

# Solo cargamos las concesiones si realmente lo necesitamos para la telemetría global rápida
df_concesiones_raw = df_rurh_global if not df_rurh_global.empty else cargar_concesiones()
if not df_concesiones_raw.empty:
    st.sidebar.info(f"📍 RURH Maestro Activo: {len(df_concesiones_raw):,} concesiones.")

# ==============================================================================
# 🌍 1. SELECTOR ESPACIAL Y RECEPTOR DE CONTEXTO (SÍNTESIS UNIFICADA)
# ==============================================================================
import modules.selectors as selectors
# Renderizamos la interfaz. Si el backend no envía el polígono, no importa.
ids_seleccionados, nombre_seleccion_raw, altitud_ref, gdf_zona, nivel_jerarquico_raw = selectors.render_selector_espacial()

# 🚀 LA VERDADERA CONEXIÓN ALEPH (Bypass de Geometría)
# Extraemos la orden directa de la memoria global del usuario
nombre_seleccion = st.session_state.get('aleph_lugar', nombre_seleccion_raw)
nivel_jerarquico = st.session_state.get('aleph_escala', nivel_jerarquico_raw)

# Solo detenemos la página si literalmente no hay ningún texto seleccionado
if not nombre_seleccion or str(nombre_seleccion).strip() in ["", "None"]:
    st.info("👈 Por favor, utiliza el menú lateral para seleccionar una zona.")
    st.stop()
    
# Mensaje silencioso de conexión exitosa
st.sidebar.success(f"🔗 Conexión Aleph Activa: {nombre_seleccion}")

# ==============================================================================
# 🧠 2. NÚCLEO DE METABOLISMO UNIFICADO (Sincronía con Llave Universal)
# ==============================================================================
import numpy as np

# 📅 SELECTOR DE HORIZONTE TEMPORAL (Sincronizado con Toma de Decisiones y Demografía)
anio_default = int(st.session_state.get('anio_proyeccion_global', 2025))
anio_analisis = st.slider(
    "📅 Año de Análisis y Proyección (Simulación del Ciclo Hidrosocial):",
    min_value=1985,
    max_value=2060,
    value=anio_default,
    step=1,
    help="Desliza para proyectar la población humana, el hato pecuario, la demanda hídrica y las cargas contaminantes en el tiempo."
)
st.session_state['anio_proyeccion_global'] = anio_analisis

pob_urb_base, pob_rur_base, pob_total = 0.0, 0.0, 0.0
bovinos, porcinos, aves = 0.0, 0.0, 0.0
origen_dato = "No Identificado"
metodo_animal = "Sin Datos"

# 1. ENRUTADOR MAESTRO UNIVERSAL (El Fin de la Amnesia de Escala)
nivel_req_raw = st.session_state.get('aleph_escala', st.session_state.get('nivel_activo_global', 'NINGUNO'))
escala_upper = str(nivel_req_raw).upper().strip()

if escala_upper in ["AH", "ZH", "SZH", "NSS1", "NSS2", "NSS3"] or "CUENCA" in escala_upper:
    nivel_demo = "Cuenca"
    nivel_req = "CUENCA"  # Crucial para cruzar con la Forja Pecuaria
elif "CORPOAMB" in escala_upper or "CAR" in escala_upper or "AUTORIDAD" in escala_upper:
    nivel_demo = "CAR"
    nivel_req = "CAR"
elif "MUNICIP" in escala_upper:
    nivel_demo = "MUNICIPAL"
    nivel_req = "MUNICIPAL"
elif "REGION" in escala_upper or "SUBREGION" in escala_upper:
    nivel_demo = "REGIONAL"
    nivel_req = "REGIONAL"
elif "DEPARTAMENTO" in escala_upper or "DEPARTAMENTAL" in escala_upper:
    nivel_demo = "DEPARTAMENTAL"
    nivel_req = "DEPARTAMENTAL"
elif "NACION" in escala_upper:
    nivel_demo = "NACIONAL"
    nivel_req = "NACIONAL"
else:
    nivel_demo = nivel_req_raw
    nivel_req = nivel_req_raw
    
nivel_sel_interno = nivel_demo 
nivel_sel_visual = nivel_demo

@st.cache_data(ttl=3600)
def consultar_matriz_sql_calidad(tabla, territorio, nivel, col_nivel="Nivel"):
    try:
        from sqlalchemy import text
        from modules.db_manager import get_engine
        import pandas as pd
        import unicodedata, re
        
        engine_sql = get_engine()
        
        # Limpiamos tildes y caracteres especiales para búsqueda infalible via LLAVE_UNIVERSAL
        t_clean = str(territorio).split(" - (")[0].strip()
        t_clean = unicodedata.normalize('NFKD', t_clean).encode('ascii', 'ignore').decode('utf-8').upper()
        t_key = re.sub(r'[^A-Z0-9]', '', t_clean)
        
        n_clean = str(nivel).strip().upper()
        prefijo_n = "MUNICIPIO" if "MUNICIP" in n_clean else n_clean
        
        # 1. Intento directo o por coincidencia de LLAVE_UNIVERSAL (inmune a tildes)
        q = text(f'''
            SELECT * FROM {tabla} 
            WHERE (
                UPPER(TRIM("Territorio")) = UPPER(:t)
                OR UPPER("LLAVE_UNIVERSAL") LIKE :llave_pat
            )
            AND UPPER(TRIM("{col_nivel}")) LIKE UPPER(:n)
        ''')
        
        with engine_sql.connect() as conn:
            df_res = pd.read_sql(q, conn, params={
                't': str(territorio).strip(),
                'llave_pat': f"{prefijo_n}_{t_key}_%",
                'n': f"%{n_clean[:5]}%"
            })
            
        return df_res
    except Exception as e: 
        import streamlit as st
        st.error(f"🚨 Error crítico consultando {tabla}: {str(e)}")
        return pd.DataFrame()

def proyectar_modelo_calidad(f, anio_obj):
    from modules.utils import proyectar_modelo_sql
    return proyectar_modelo_sql(f, anio_obj)

# --- 2. CONEXIÓN AL MOTOR HUMANO ---
df_demo = consultar_matriz_sql_calidad("matriz_maestra_demografica", nombre_seleccion, nivel_demo, "Nivel")

pob_total, pob_urb_base, pob_rur_base = 0.0, 0.0, 0.0

if not df_demo.empty:
    # astype(str) evita colapsos si la columna llega a tener números
    f_t = df_demo[df_demo['Area'].astype(str).str.lower().str.contains('tot')]
    f_u = df_demo[df_demo['Area'].astype(str).str.lower().str.contains('urb|cab')]
    f_r = df_demo[df_demo['Area'].astype(str).str.lower().str.contains('rur|resto')]
    
    es_escala_cuenca = str(nivel_demo).upper().strip() in ["CUENCA", "NSS1", "NSS2", "NSS3", "SZH", "ZH", "AH"]

    if not f_t.empty: 
        pob_total = max(0.0, proyectar_modelo_calidad(f_t.iloc[0], anio_analisis))
        if pob_total == 0.0:
            pob_total = max(0.0, float(f_t.iloc[0].get('Pob_Base', f_t.iloc[0].get('Poblacion_Base', 0.0)) or 0.0))
        
    if not f_u.empty:
        pob_urb_base = max(0.0, proyectar_modelo_calidad(f_u.iloc[0], anio_analisis))
        if pob_urb_base == 0.0:
            pob_urb_base = max(0.0, float(f_u.iloc[0].get('Pob_Base', f_u.iloc[0].get('Poblacion_Base', 0.0)) or 0.0))
    else:
        # En cuencas sin fila urbana se asume 0% urbana; en otras escalas 85% por defecto
        pob_urb_base = 0.0 if es_escala_cuenca else (pob_total * 0.85)
        
    if not f_r.empty:
        pob_rur_base = max(0.0, proyectar_modelo_calidad(f_r.iloc[0], anio_analisis))
        if pob_rur_base == 0.0:
            pob_rur_base = max(0.0, float(f_r.iloc[0].get('Pob_Base', f_r.iloc[0].get('Poblacion_Base', 0.0)) or 0.0))
    else:
        # En cuencas sin fila rural se asume 100% rural; en otras escalas 15% por defecto
        pob_rur_base = pob_total if es_escala_cuenca else (pob_total * 0.15)

    origen_dato = f"Matriz SQL Exacta ({nivel_demo})"
    if pob_total == 0:
        pob_total = pob_urb_base + pob_rur_base
    elif (pob_urb_base + pob_rur_base) > 0:
        # Reconciliación proporcional exacta para que Urb + Rur sume siempre igual a pob_total
        factor_ajuste = pob_total / (pob_urb_base + pob_rur_base)
        pob_urb_base *= factor_ajuste
        pob_rur_base *= factor_ajuste
else:
    origen_dato = "Error SQL (Sin Datos)"

# --- 3. CONEXIÓN AL MOTOR PECUARIO (Sincronizado 1:1 con Toma de Decisiones y Modelo Pecuario) ---
import re
import unicodedata

def norm_alfanumerico(texto):
    # Quitamos el código final entre paréntesis y limpiamos el sufijo '- NSS -' o '- NSS'
    t = re.split(r'\s*-\s*\([\d\-]+\)', str(texto))[0]
    t = t.replace("- NSS -", "").replace("- NSS", "").strip()
    t = unicodedata.normalize('NFKD', t).encode('ascii', 'ignore').decode('utf-8').upper()
    return re.sub(r'[^A-Z0-9]', '', t)

def generar_llave_maestra(escala, territorio):
    e = str(escala).upper().strip()
    if "NACION" in e: e = "NACIONAL"
    elif "DEPARTAMENTO" in e or "DEPARTAMENTAL" in e: e = "DEPARTAMENTAL"
    elif "MUNICIP" in e: e = "MUNICIPIO"
    elif "REGION" in e or "SUBREGION" in e: e = "SUBREGION"
    elif "CAR" in e or "AUTORIDAD" in e: e = "CAR"
    elif "CUENCA" in e or "NSS" in e or "SZH" in e or "ZH" in e or "AH" in e: e = "CUENCA"
    
    t = re.split(r'\s*-\s*\([\d\-]+\)', str(territorio))[0]
    t = t.replace("- NSS -", "").replace("- NSS", "").strip()
    t = unicodedata.normalize('NFKD', t).encode('ascii', 'ignore').decode('utf-8').upper()
    t = re.sub(r'[^A-Z0-9]', '_', t) 
    t = re.sub(r'_+', '_', t).strip('_') 
    
    return f"{e}_{t}_TOTAL"

llave_busqueda = generar_llave_maestra(nivel_req, nombre_seleccion)
terr_limpio = norm_alfanumerico(nombre_seleccion)
es_amva_pec = (str(nombre_seleccion).upper().strip() == "AMVA") or ("AMVA" in str(nombre_seleccion).upper() and "CAR" in str(nivel_req).upper())

# Inicializamos las variables que usará el ciclo
bovinos, porcinos, aves = 0.0, 0.0, 0.0
lugar_original = str(nombre_seleccion)

if es_amva_pec:
    metodo_animal = "Jurisdicción Urbana AMVA (0 Animales - Centralizados en Corantioquia)"
else:
    try:
        from sqlalchemy import text
        from modules.db_manager import get_engine
        import pandas as pd
        engine_sql = get_engine()
        
        df_pec_full = st.session_state.get('df_matriz_pecuaria', pd.DataFrame())
        if df_pec_full.empty:
            q_pec = text('SELECT * FROM matriz_maestra_pecuaria')
            with engine_sql.connect() as conn:
                df_pec_full = pd.read_sql(q_pec, conn)
                st.session_state['df_matriz_pecuaria'] = df_pec_full
        
        if not df_pec_full.empty and 'LLAVE_UNIVERSAL' in df_pec_full.columns:
            col_terr_p = next((c for c in df_pec_full.columns if c.lower() in ['territorio', 'municipio', 'nombre']), 'Territorio')
            
            # 1. Intento exacto por LLAVE_UNIVERSAL
            df_pec = df_pec_full[df_pec_full['LLAVE_UNIVERSAL'].astype(str).str.upper() == llave_busqueda]
            
            # 2. Rescate por código IDEAM de cuenca entre paréntesis
            if df_pec.empty and col_terr_p in df_pec_full.columns:
                m_cod_p = re.search(r'\(([\d\-]+)\)\s*$', str(nombre_seleccion).strip())
                if m_cod_p:
                    cod_p = m_cod_p.group(1).strip()
                    df_pec = df_pec_full[df_pec_full[col_terr_p].astype(str).str.contains(rf"\({re.escape(cod_p)}\)", case=False, na=False, regex=True)]

            # 3. Fallback elástico por nombre alfanumérico limpio
            if df_pec.empty and col_terr_p in df_pec_full.columns and terr_limpio:
                mask_t = df_pec_full[col_terr_p].apply(norm_alfanumerico) == terr_limpio
                df_pec = df_pec_full[mask_t]

            # 4. Último recurso: coincidencia limpia en LLAVE_UNIVERSAL
            if df_pec.empty and terr_limpio:
                df_pec = df_pec_full[df_pec_full['LLAVE_UNIVERSAL'].apply(norm_alfanumerico).str.contains(terr_limpio, na=False)]
        else:
            df_pec = pd.DataFrame()
    except Exception as e:
        import streamlit as st
        st.error(f"🚨 Error en BD Pecuaria: {str(e)}")
        df_pec = pd.DataFrame()

    # BLOQUE DE EXTRACCIÓN Y SUMATORIA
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
        # 🚀 FIX: Importamos tu función centralizada desde utils
        from modules.utils import proyectar_modelo_sql 
        
        for _, f in df_pec.iterrows():
            esp = str(f.get('Especie', '')).upper()
            
            # Aseguramos que la proyección reciba el año 
            anio_eval = anio_analisis if 'anio_analisis' in locals() else 2025 
            val_final = max(0.0, proyectar_modelo_sql(f, anio_eval))
            
            if 'BOVINO' in esp: bovinos += val_final
            if 'PORCINO' in esp: porcinos += val_final
            if 'AVE' in esp: aves += val_final
            
        origen_pecu = True
        metodo_animal = f"Matriz SQL Exacta ({llave_busqueda})"
    else:
        st.warning(f" ⚠️  La llave '{llave_busqueda}' no generó cruce en la Matriz Pecuaria.")
        origen_pecu = False
        metodo_animal = f"Error: No hay animales para la llave ({llave_busqueda})"

st.session_state['ica_bovinos_calc_met'] = bovinos
st.session_state['ica_porcinos_calc_met'] = porcinos
st.session_state['ica_aves_calc_met'] = aves

# ==============================================================================
# 🎨 3. INTERFAZ DE SÍNTESIS Y CALIBRACIÓN DE CAMPO
# ==============================================================================

with st.expander(f"📍 Contexto Demográfico Base ({anio_analisis}): {nombre_seleccion}", expanded=False):
    
    if "SQL" in origen_dato:
        st.success(f"🧠 **Humanos:** Datos extraídos de la Matriz Maestra. Escala: **{origen_dato.split('(')[1].replace(')','')}**.")
    elif "Aleph" in origen_dato:
        st.info(f"🌐 **Humanos:** Datos inyectados desde la sesión actual.")
    else:
        st.warning(f"⚠️ **Atención:** No se halló modelo matemático humano.")
        
    st.info(f"🐄 **Animales:** {metodo_animal}")
    
    st.markdown("⚙️ **Ajuste Manual de Población (Calibración)**")
    col_p1, col_p2 = st.columns(2)
    with col_p1: 
        pob_urbana = st.number_input(
            "Pob. Urbana (Conectada a Alcantarillado):", 
            min_value=0.0, 
            value=float(pob_urb_base), 
            step=1.0, 
            key=f"pob_u_{nombre_seleccion}_{anio_analisis}_{int(pob_urb_base)}"
        )
        st.caption(f"Bovinos base ({anio_analisis}): {bovinos:,.0f}")
    with col_p2: 
        pob_rural = st.number_input(
            "Pob. Rural (Sistemas Individuales/Sépticos):", 
            min_value=0.0, 
            value=float(pob_rur_base), 
            step=1.0, 
            key=f"pob_r_{nombre_seleccion}_{anio_analisis}_{int(pob_rur_base)}"
        )
        st.caption(f"Porcinos base ({anio_analisis}): {porcinos:,.0f} | Aves base ({anio_analisis}): {aves:,.0f}")
    
    pob_total = pob_urbana + pob_rural

st.success(
    f"📌 **SÍNTESIS ACTIVA |** 📍 Territorio: **{nombre_seleccion}** | "
    f"👥 Humanos: **{pob_total:,.0f}** *(🏙️ Urb: {pob_urbana:,.0f} | 🏡 Rur: {pob_rural:,.0f})* | "
    f"🐄 Bov: **{bovinos:,.0f}** | 🐖 Porc: **{porcinos:,.0f}** | 🐔 Aves: **{aves:,.0f}**"
)

# --- 🌉 ALIAS DE COMPATIBILIDAD ---
lugar_sel = nombre_seleccion
MAPA_ETIQUETAS_NIVEL = {
    "MUNICIPAL": "Municipal",
    "DEPARTAMENTAL": "Departamental",
    "REGIONAL": "Subregión",
    "CAR": "Autoridad Ambiental (CAR)",
    "CUENCA": "Cuenca Hidrográfica",
    "Cuenca": "Cuenca Hidrográfica",
    "NACIONAL": "Nacional"
}
nivel_sel_interno = MAPA_ETIQUETAS_NIVEL.get(str(nivel_demo).strip(), str(nivel_demo))
nivel_sel_visual = nivel_sel_interno

# ==============================================================================
# 🚀 FILTRO GEOGRÁFICO AVANZADO (Motor Maestro A Prueba de Balas)
# ==============================================================================
with st.spinner(f"Cruzando datos espacialmente con {nombre_seleccion}..."):
    from shapely.geometry import Point
    from shapely.prepared import prep
    import geopandas as gpd
    import re

    es_todo_antioquia = ("antioquia" in str(nombre_seleccion).lower() or nivel_sel_interno == "Departamental")
    poligono_preparado = None
    
    if not es_todo_antioquia and gdf_zona is not None and not gdf_zona.empty:
        gdf_limpio = gdf_zona.to_crs(epsg=3116).copy()
        gdf_limpio['geometry'] = gdf_limpio.geometry.buffer(0) 
        try:
            poligono_zona = gdf_limpio.unary_union.simplify(50)
        except Exception:
            import shapely
            gdf_limpio['geometry'] = gdf_limpio.geometry.apply(lambda g: shapely.validation.make_valid(g) if not g.is_valid else g)
            poligono_zona = gdf_limpio.unary_union.simplify(50)
        poligono_preparado = prep(poligono_zona)

    # --- 1. FUNCIÓN DE CRUCE ESPACIAL ---
    def filtrar_puntos_por_poligono(df_puntos, prep_poly):
        if df_puntos.empty or prep_poly is None: return pd.DataFrame()
        gdf_pts = gpd.GeoDataFrame(df_puntos, geometry=gpd.points_from_xy(df_puntos['coordenada_x'], df_puntos['coordenada_y']))
        
        mask_wgs = df_puntos['coordenada_x'] < 0
        if mask_wgs.any():
            gdf_wgs = gdf_pts[mask_wgs].set_crs(epsg=4326).to_crs(epsg=3116)
            gdf_pts.loc[mask_wgs, 'geometry'] = gdf_wgs['geometry']
            
        mask_magna = ~mask_wgs
        if mask_magna.any():
            gdf_pts.loc[mask_magna, 'geometry'] = gdf_pts[mask_magna].set_crs(epsg=3116)['geometry']

        mask_dentro = gdf_pts.geometry.apply(lambda geom: prep_poly.contains(geom))
        return df_puntos[mask_dentro].copy()

    # --- 2. MOTOR MAESTRO DE FILTRADO (El Cerebro Definitivo) ---
    def aplicar_filtro_maestro(df_in, nombre_zona, poly_prep, es_todo):
        if df_in.empty: return pd.DataFrame()
        if es_todo: return df_in.copy()
        
        # PLAN A: Filtro Infalible por Código IDEAM (Para Cuencas)
        import re
        codigo_match = re.search(r'\((.*?)\)', str(nombre_zona))
        if codigo_match and 'Territorio' in df_in.columns:
            codigo = codigo_match.group(1).strip()
            mask = df_in['Territorio'].astype(str).str.contains(codigo, regex=False, na=False)
            df_out = df_in[mask].copy()
            if not df_out.empty: return df_out

        # PLAN B: Filtro Espacial Matemático (Si el mapa se dibujó)
        if poly_prep is not None:
            df_out = filtrar_puntos_por_poligono(df_in, poly_prep)
            if not df_out.empty: return df_out

        # PLAN C: Filtro Semántico Exacto (Para Municipios, CARs y Subregiones)
        lugar_norm = normalizar_texto(str(nombre_zona).replace("CAR: ", ""))
        lugar_key = re.sub(r'[^a-z0-9]', '', lugar_norm.lower())

        GRUPOS_TERRITORIALES = {
            "amva": ["medellin", "bello", "itagui", "envigado", "sabaneta", "la estrella", "caldas", "copacabana", "girardota", "barbosa"],
            "valledeaburra": ["medellin", "bello", "itagui", "envigado", "sabaneta", "la estrella", "caldas", "copacabana", "girardota", "barbosa"],
            "cornare": ["abejorral", "alejandria", "argelia", "el carmen de viboral", "carmen de viboral", "cocorna", "concepcion", "el penol", "penol", "el retiro", "retiro", "el santuario", "santuario", "granada", "guarne", "guatape", "la ceja", "la union", "marinilla", "narino", "rionegro", "san carlos", "san francisco", "san luis", "san rafael", "san vicente", "san vicente ferrer", "sonson", "san roque", "santo domingo", "puerto nare", "puerto triunfo"],
            "corpouraba": ["apartado", "arboletes", "carepa", "chigorodo", "murindo", "mutata", "necocli", "san juan de uraba", "san pedro de uraba", "turbo", "vigia del fuerte", "dabeiba", "frontino", "caicedo", "uramita", "peque", "abriaqui", "canasgordas", "giraldo", "urrao"],
            "corantioquia": ["caceres", "caucasia", "el bagre", "nechi", "taraza", "zaragoza", "caracoli", "maceo", "puerto berrio", "yondo", "amalfi", "anori", "cisneros", "remedios", "segovia", "vegachi", "yali", "yolombo", "angostura", "belmira", "briceno", "campamento", "carolina", "carolina del principe", "donmatias", "entrerrios", "gomez plata", "guadalupe", "ituango", "san andres de cuerquia", "san jose de la montana", "san pedro de los milagros", "santa rosa de osos", "toledo", "valdivia", "yarumal", "anza", "armenia", "buritica", "ebejico", "heliconia", "liborina", "olaya", "sabanalarga", "san jeronimo", "santafe de antioquia", "santa fe de antioquia", "sopetran", "amaga", "andes", "angelopolis", "betania", "betulia", "caramanta", "ciudad bolivar", "bolivar", "concordia", "fredonia", "hispania", "jardin", "jerico", "la pintada", "montebello", "pueblorrico", "pueblo rico", "salgar", "santa barbara", "tamesis", "tarso", "titiribi", "valparaiso", "venecia", "medellin", "bello", "itagui", "envigado", "sabaneta", "la estrella", "caldas", "copacabana", "girardota", "barbosa"],
            "bajocauca": ["caucasia", "el bagre", "bagre", "nechi", "nech", "taraza", "taraz", "caceres", "cceres", "zaragoza"],
            "magdalenamedio": ["puerto berrio", "puerto nare", "puerto triunfo", "yondo", "caracoli", "maceo"],
            "nordeste": ["amalfi", "anori", "cisneros", "remedios", "san roque", "santo domingo", "segovia", "vegachi", "yali", "yolombo"],
            "norte": ["angostura", "belmira", "briceno", "campamento", "carolina", "carolina del principe", "donmatias", "entrerrios", "gomez plata", "guadalupe", "ituango", "san andres de cuerquia", "san jose de la montana", "san pedro de los milagros", "santa rosa de osos", "toledo", "valdivia", "yarumal"],
            "occidente": ["abriaqui", "anza", "armenia", "buritica", "canasgordas", "dabeiba", "ebejico", "frontino", "giraldo", "heliconia", "liborina", "olaya", "peque", "sabanalarga", "san jeronimo", "santafe de antioquia", "santa fe de antioquia", "sopetran", "uramita"],
            "oriente": ["abejorral", "alejandria", "argelia", "el carmen de viboral", "carmen de viboral", "cocorna", "concepcion", "el penol", "penol", "el retiro", "retiro", "el santuario", "santuario", "granada", "guarne", "guatape", "la ceja", "la union", "marinilla", "narino", "rionegro", "san carlos", "san francisco", "san luis", "san rafael", "san vicente", "san vicente ferrer", "sonson"],
            "suroeste": ["amaga", "andes", "angelopolis", "betania", "betulia", "caicedo", "caramanta", "ciudad bolivar", "bolivar", "concordia", "fredonia", "hispania", "jardin", "jerico", "la pintada", "montebello", "pueblorrico", "pueblo rico", "salgar", "santa barbara", "tamesis", "tarso", "titiribi", "urrao", "valparaiso", "venecia"],
            "uraba": ["apartado", "arboletes", "carepa", "chigorodo", "murindo", "mutata", "necocli", "san juan de uraba", "san pedro de uraba", "turbo", "vigia del fuerte"]
        }

        if 'municipio_norm' in df_in.columns:
            serie_mpio = df_in['municipio_norm'].astype(str).apply(normalizar_texto)
            if lugar_key in GRUPOS_TERRITORIALES:
                mpios_grupo = [normalizar_texto(m) for m in GRUPOS_TERRITORIALES[lugar_key]]
                patron_grp = '|'.join([re.escape(m) for m in mpios_grupo if m])
                mask_grp = serie_mpio.isin(mpios_grupo) | serie_mpio.str.contains(patron_grp, case=False, na=False)
                if 'Territorio' in df_in.columns:
                    mask_grp = mask_grp | df_in['Territorio'].astype(str).apply(normalizar_texto).str.contains(patron_grp, case=False, na=False)
                df_out = df_in[mask_grp].copy()
                if not df_out.empty: return df_out
            else:
                df_out = df_in[serie_mpio == lugar_norm].copy()
                if not df_out.empty: return df_out

        if 'car_norm' in df_in.columns:
            mask = df_in['car_norm'].apply(normalizar_texto) == lugar_norm
            df_out = df_in[mask].copy()
            if not df_out.empty: return df_out
            
        # 🚀 PLAN D: Bypass Semántico Agresivo (Ignora "Alto", "Bajo", etc.)
        if "Cuenca" in str(nivel_sel_interno) or "NSS" in str(nivel_sel_interno):
            if 'Territorio' in df_in.columns or 'municipio_norm' in df_in.columns:
                palabras_basura = ["rio", "quebrada", "nss", "alto", "bajo", "medio", "san", "santa"]
                palabras = re.sub(r'[^a-zA-Z\s]', ' ', lugar_norm).split()
                palabras_clave = [p for p in palabras if p.lower() not in palabras_basura and len(p) > 2]
                
                if palabras_clave:
                    # Busca CUALQUIER coincidencia en la columna Territorio
                    patron_busqueda = '|'.join(palabras_clave)
                    mask_terr = df_in['Territorio'].astype(str).str.contains(patron_busqueda, case=False, na=False) if 'Territorio' in df_in.columns else pd.Series(False, index=df_in.index)
                    
                    df_out = df_in[mask_terr].copy()
                    if not df_out.empty: return df_out

            # 🚀 PLAN E: Rescate por Coordenadas Brutas (Bounding Box Ampliado)
            # Si el polígono no existe, pero tenemos el bounding box de la zona desde el selector
            if 'minx' in locals() and 'maxx' in locals() and (maxx > minx):
                # Aplicamos un buffer imaginario del 10% para atrapar los puntos cercanos
                dx = (maxx - minx) * 0.1
                dy = (maxy - miny) * 0.1
                mask_box = (df_in['coordenada_x'] >= (minx - dx)) & (df_in['coordenada_x'] <= (maxx + dx)) & \
                           (df_in['coordenada_y'] >= (miny - dy)) & (df_in['coordenada_y'] <= (maxy + dy))
                df_out = df_in[mask_box].copy()
                if not df_out.empty: return df_out
                
        return pd.DataFrame()

    # ---------------------------------------------------------
    # 3. VERTIMIENTOS Y CONCESIONES (Ejecutando el Motor)
    # ---------------------------------------------------------
    if df_vertimientos is None: df_vertimientos = cargar_vertimientos()
    if df_vertimientos is not None and not df_vertimientos.empty:
        cv = [c for c in df_vertimientos.columns if c in ['autoridad','expediente','estado','es_vigente','vigencia_fin','municipio','municipio_norm','fuente_receptora','tipo_vertimiento','caudal_vert_lps','qa_clase','qa_motivo','Altitud_m','coordenada_x','coordenada_y','car_norm','Territorio','lote_sync']]
        df_v = aplicar_filtro_maestro(df_vertimientos[cv], nombre_seleccion, poligono_preparado, es_todo_antioquia)
    else: df_v = pd.DataFrame()
    if df_concesiones is None: df_concesiones = df_concesiones_raw if 'df_concesiones_raw' in locals() else cargar_concesiones()
    if df_concesiones is not None and not df_concesiones.empty:
        cc = [c for c in df_concesiones.columns if c in ['autoridad','expediente','estado','es_vigente','vigencia_fin','municipio','municipio_norm','fuente','tipo_agua','Sector_Sihcli','uso_detalle','caudal_lps','caudal_bruto_lps','qa_clase','qa_motivo','coordenada_x','coordenada_y','Territorio','car_norm','lote_sync']]
        df_c = aplicar_filtro_maestro(df_concesiones[cc], nombre_seleccion, poligono_preparado, es_todo_antioquia)
        if not df_c.empty: df_c['caudal_lps'] = pd.to_numeric(df_c['caudal_lps'], errors='coerce').fillna(0.0)
    else: df_c = pd.DataFrame()

    if not es_todo_antioquia:
        if 'poligono_zona' in locals(): del poligono_zona
        if 'poligono_preparado' in locals(): del poligono_preparado
    import gc; gc.collect()
    
# ==============================================================================
# 🐄 MOTOR MATEMÁTICO PECUARIO (Conectado a la Nube - Censo ICA Maestro)
# ==============================================================================
@st.cache_data(show_spinner=False, ttl=3600)
def cargar_maestros_pecuarios():
    """Descarga los 3 archivos maestros desde Supabase a la memoria RAM"""
    import pandas as pd
    import unicodedata
    urls = {
        "bovinos": "https://ldunpssoxvifemoyeuac.supabase.co/storage/v1/object/public/sihcli_maestros/Censo_Maestro_Bovinos.csv",
        "porcinos": "https://ldunpssoxvifemoyeuac.supabase.co/storage/v1/object/public/sihcli_maestros/Censo_Maestro_Porcinos.csv",
        "aves": "https://ldunpssoxvifemoyeuac.supabase.co/storage/v1/object/public/sihcli_maestros/Censo_Maestro_Aves.csv"
    }
    dfs = {}
    for key, url in urls.items():
        try:
            dfs[key] = pd.read_csv(url, encoding='utf-8-sig', sep=None, engine='python')
            if 'MUNICIPIO' in dfs[key].columns:
                dfs[key]['MUNICIPIO_NORM'] = dfs[key]['MUNICIPIO'].astype(str).str.upper().apply(
                    lambda x: unicodedata.normalize('NFKD', x).encode('ascii', 'ignore').decode('utf-8')
                )
        except Exception as e:
            dfs[key] = pd.DataFrame()
    return dfs

@st.cache_data(show_spinner=False, ttl=60)
def obtener_censo_pecuario(nombre_seleccion, nivel_sel_interno, anio_analisis=None):
    """
    Motor Pecuario Inmortal de Respaldo: Conecta a Supabase forzando la actualización en vivo,
    y utiliza un radar global si la escala de búsqueda falla.
    """
    try:
        import unicodedata
        import pandas as pd
        import time
        
        # 🛡️ ESCUDO 1: URL actualizada al nuevo archivo HISTÓRICO
        url_supabase = f"https://ldunpssoxvifemoyeuac.supabase.co/storage/v1/object/public/sihcli_maestros/Censo_Pecuario_Historico_Cuencas.csv?t={int(time.time())}"
        df_censo = pd.read_csv(url_supabase)
        
        # 🔥 FILTRO TEMPORAL CLAVE: Relajamos el filtro para evitar DataFrames vacíos si el año no coincide exacto
        if anio_analisis is not None and 'Anio' in df_censo.columns:
            anio_max = df_censo['Anio'].max()
            anio_filtro = min(anio_analisis, anio_max)
            # Buscamos el año más cercano disponible
            anios_disponibles = df_censo['Anio'].unique()
            if anio_filtro not in anios_disponibles:
                anio_filtro = max([a for a in anios_disponibles if a <= anio_filtro] or [min(anios_disponibles)])
            df_censo = df_censo[df_censo['Anio'] == anio_filtro]
        
        # 🛡️ ESCUDO 2: Traductor Universal de Escalas
        mapa_escala = {
            "zona hidrográfica": "Zona_Hidrografica",
            "zona hidrografica": "Zona_Hidrografica",
            "cuenca": "Subcuenca",       
            "subcuenca": "Subcuenca",
            "sistema": "Sistema",
            "municipio": "Municipio_Norm",
            "mpio": "Municipio_Norm"
        }
        
        col_limpia = str(nivel_sel_interno).lower().strip()
        columna_escala = mapa_escala.get(col_limpia, "Subcuenca") 
        
        def normalizar(texto):
            if pd.isna(texto): return ""
            t = str(texto).lower().strip()
            import re
            t = unicodedata.normalize('NFKD', t).encode('ascii', 'ignore').decode('utf-8')
            t = re.sub(r'[^a-z0-9]', ' ', t)
            return " ".join(t.split())
        
        busqueda = normalizar(nombre_seleccion)
        df_filtrado = pd.DataFrame()
        
        # Intento 1: Búsqueda Inteligente en la columna seleccionada
        if columna_escala in df_censo.columns:
            nombres_csv = df_censo[columna_escala].apply(normalizar)
            df_filtrado = df_censo[nombres_csv == busqueda]
            
            if df_filtrado.empty:
                palabra_clave = busqueda.replace("rio", "").replace("quebrada", "").replace("q", "").replace("r", "").strip()
                if palabra_clave:
                    mask = nombres_csv.str.contains(palabra_clave, na=False)
                    df_filtrado = df_censo[mask]
                    
        # 🛡️ ESCUDO 3: RADAR GLOBAL. Si falló todo, buscamos en TODO el mapa.
        if df_filtrado.empty:
            palabra_clave = busqueda.replace("rio", "").replace("quebrada", "").replace("q", "").replace("r", "").strip()
            for col in ['Subcuenca', 'Sistema', 'Zona_Hidrografica', 'Municipio_Norm']:
                if col in df_censo.columns:
                    nombres_csv = df_censo[col].apply(normalizar)
                    mask = nombres_csv.str.contains(palabra_clave, na=False)
                    if mask.any():
                        df_filtrado = df_censo[mask]
                        break 
                        
        if df_filtrado.empty:
            return 0, 0, 0
            
        bov = df_filtrado['Bovinos'].sum()
        por = df_filtrado['Porcinos'].sum()
        ave = df_filtrado['Aves'].sum()
        
        return int(bov), int(por), int(ave)
        
    except Exception as e:
        return 0, 0, 0
        
# Arrays para gráficas de tendencias a futuro (DBO)
anios_evo = np.arange(anio_analisis, anio_analisis + 31)
factor_evo = (1 + 0.015) ** (anios_evo - anio_analisis) # Crecimiento proxy 1.5%
pob_evo = pob_total * factor_evo

tab_demanda, tab_fuentes, tab_dilucion, tab_mitigacion, tab_mapa, tab_sirena, tab_extern, tab_lactosuero = st.tabs([
    "🚰 2. Demanda y Eficiencia",
    "🏭 3. Inventario de Cargas", 
    "🌊 4. Asimilación y Dilución", 
    "🛡️ 5. Escenarios de Mitigación",
    "🗺️ 6. Mapa de Calor (Visor)",
    "📊 7. Explorador Ambiental",
    "⚠️ 8. Externalidades",
    "🥛 9. Economía Circular" 
])

# =====================================================================
# 🧠 EXTRACCIÓN UNIFICADA DEL CEREBRO PECUARIO (Cero Duplicados)
# =====================================================================
# Consultamos la memoria viva una sola vez para toda la página
bov_proj = st.session_state.get('ica_bovinos_calc_met')
por_proj = st.session_state.get('ica_porcinos_calc_met')
ave_proj = st.session_state.get('ica_aves_calc_met')

if bov_proj is not None and por_proj is not None and ave_proj is not None:
    bov_base, por_base, ave_base = bov_proj, por_proj, ave_proj
    mensaje_pecuario = "🧬 **Sincronización Activa:** Usando proyecciones del Modelo Pecuario (Pág 06)."
else:
    # Fallback: Si no hay proyecciones, consultamos la BD una sola vez
    bov_base, por_base, ave_base = obtener_censo_pecuario(nombre_seleccion, nivel_sel_interno, anio_analisis)
    mensaje_pecuario = "📊 **Fallback de Datos:** Usando histórico de la base de datos oficial."

# 🛡️ ESCUDO ANTI-NONE DEFINITIVO (Aplica para todas las pestañas)
bov_base = 0 if bov_base is None else bov_base
por_base = 0 if por_base is None else por_base
ave_base = 0 if ave_base is None else ave_base

# ------------------------------------------------------------------------------
# TAB 1: DEMANDA HÍDRICA Y EFICIENCIA
# ------------------------------------------------------------------------------
with tab_demanda:
    # =====================================================================
    # 🎨 REDISEÑO PREMIUM DE DEMANDA Y EFICIENCIA (ESTILO GERENCIAL)
    # =====================================================================
    st.markdown("### 🚰 Demanda Hídrica, Eficiencia y Formalización")
    st.markdown(f"Modelo de requerimientos hídricos sectoriales y análisis de brechas legales para **{nombre_seleccion}**.")
    
    # --- CONEXIÓN CON DEMOGRAFÍA (MEMORIA GLOBAL) ---
    if 'poblacion_total' in st.session_state:
        pob_total = st.session_state['poblacion_total']
        st.info(f"👥 Población base inyectada desde el Modelo Demográfico: **{pob_total:,.0f} habitantes**.")
    
    st.info(mensaje_pecuario)
    st.divider()

    # 1. RECUPERACIÓN DE VALORES POR DEFECTO PARA LOS INPUTS
    dotacion_def = st.session_state.get('td_dotacion', 120.0)
    perd_dom_def = st.session_state.get('td_perd_dom', 25.0)
    
    # Consumo calculado con las variables unificadas y blindadas
    consumo_animales_lpd = (bov_base * 40) + (por_base * 15) + (ave_base * 0.3)
    q_animales_ls = consumo_animales_lpd / 86400
    
    q_agr_def = st.session_state.get('td_q_agr', float(q_animales_ls + 45.0))
    perd_agr_def = st.session_state.get('td_perd_agr', 30.0)
    
    q_ind_def = st.session_state.get('td_q_ind', 20.0)
    perd_ind_def = st.session_state.get('td_perd_ind', 10.0)
    
    # ⚙️ 2. PANEL DE CALIBRACIÓN (EXPANDER PRINCIPAL)
    with st.expander("⚙️ Calibración de Demandas Sectoriales y Eficiencia", expanded=True):
        col_c1, col_c2, col_c3 = st.columns(3)
        
        with col_c1:
            st.markdown("##### 🏘️ Uso Doméstico")
            dotacion = st.number_input("Dotación Neta (L/hab/d):", value=dotacion_def, step=5.0, key="td_dotacion")
            perd_dom = st.slider("Pérdidas Acueducto (%):", 0.0, 100.0, perd_dom_def, step=1.0, key="td_perd_dom")
            
        with col_c2:
            st.markdown("##### 🌾 Uso Agrícola/Pecuario")
            q_necesario_agr = st.number_input("Demanda Neta Agrícola (L/s):", value=q_agr_def, step=5.0, key="td_q_agr")
            perd_agr = st.slider("Pérdidas Sist. Riego (%):", 0.0, 100.0, perd_agr_def, step=1.0, key="td_perd_agr")
            
        with col_c3:
            st.markdown("##### 🏭 Uso Industrial")
            q_necesario_ind = st.number_input("Demanda Neta Ind. (L/s):", value=q_ind_def, step=2.0, key="td_q_ind")
            perd_ind = st.slider("Pérdidas Industria (%):", 0.0, 100.0, perd_ind_def, step=1.0, key="td_perd_ind")

    # 3. EJECUCIÓN MATEMÁTICA (SILENCIOSA)
    # Doméstico
    q_necesario_dom = (pob_total * dotacion) / 86400
    q_efectivo_dom = q_necesario_dom / (1 - (perd_dom/100)) if perd_dom < 100 else q_necesario_dom
    # Agrícola e Industrial
    q_efectivo_agr = q_necesario_agr / (1 - (perd_agr/100)) if perd_agr < 100 else q_necesario_agr
    q_efectivo_ind = q_necesario_ind / (1 - (perd_ind/100)) if perd_ind < 100 else q_necesario_ind
    
    # Análisis Legal (Matriz Maestra RURH/SIRH — solo vigentes consuntivos)
    q_sup, q_sub, q_legal_agr, q_legal_ind, q_legal_sirh_gen, q_no_consuntivo_lps = 0.0, 0.0, 0.0, 0.0, 0.0, 0.0
    df_usos_detalle = pd.DataFrame()
    if 'df_c' in locals() and not df_c.empty:
        df_vig = df_c[df_c['es_vigente'] == True].copy() if 'es_vigente' in df_c.columns else df_c.copy()
        df_dom = df_vig[df_vig['Sector_Sihcli'] == 'Doméstico']
        q_sup = float(df_dom[df_dom['tipo_agua'] == 'Superficial']['caudal_lps'].sum())
        q_sub = float(df_dom[df_dom['tipo_agua'] == 'Subterránea']['caudal_lps'].sum())
        q_legal_agr = float(df_vig[df_vig['Sector_Sihcli'] == 'Agrícola/Pecuario']['caudal_lps'].sum())
        q_legal_ind = float(df_vig[df_vig['Sector_Sihcli'] == 'Industrial']['caudal_lps'].sum())
        q_legal_sirh_gen = float(df_vig[df_vig['Sector_Sihcli'] == 'Consuntivo General (SIRH)']['caudal_lps'].sum())
        if 'qa_clase' in df_vig.columns and 'caudal_bruto_lps' in df_vig.columns:
            q_no_consuntivo_lps = float(df_vig[df_vig['qa_clase'] == 'no_consuntivo']['caudal_bruto_lps'].sum())
        if 'uso_detalle' in df_vig.columns:
            gc = [c for c in ['autoridad', 'uso_detalle', 'tipo_agua', 'qa_clase'] if c in df_vig.columns]
            df_usos_detalle = df_vig.groupby(gc)['caudal_lps'].sum().reset_index()
            df_usos_detalle.rename(columns={'autoridad':'Autoridad','uso_detalle':'Uso Específico','tipo_agua':'Fuente','qa_clase':'QA/QC','caudal_lps':'Caudal Consuntivo (L/s)'}, inplace=True)
            df_usos_detalle = df_usos_detalle.sort_values(by='Caudal Consuntivo (L/s)', ascending=False)
    q_concesionado_dom = q_sup + q_sub

    # 🚀 4. KPIs GLOBALES DE DEMANDA (OUTPUTS PROMINENTES)
    st.markdown("### 📊 Tablero de Demandas y Presión Hídrica (Extracción Bruta)")
    k1, k2, k3, k4 = st.columns(4)
    
    k1.metric("Demanda Doméstica", f"{q_efectivo_dom:,.1f} L/s", f"Pérdidas: {(q_efectivo_dom - q_necesario_dom):.1f} L/s", delta_color="inverse")
    k2.metric("Demanda Agropecuaria", f"{q_efectivo_agr:,.1f} L/s")
    k3.metric("Demanda Industrial", f"{q_efectivo_ind:,.1f} L/s")
    
    margen = 0.05 
    estado_dom = "Equilibrio"
    color_estado = "off"
    if q_concesionado_dom > q_efectivo_dom * (1 + margen): 
        estado_dom = "Sobreconcesión"
        color_estado = "inverse"
    elif q_concesionado_dom < q_efectivo_dom * (1 - margen): 
        estado_dom = "Riesgo Subregistro"
        color_estado = "inverse"
        
    k4.metric("Concesión Legal Doméstica", f"{q_concesionado_dom:,.1f} L/s", estado_dom, delta_color=color_estado)

    # ⚖️ 5. ANÁLISIS DE FORMALIZACIÓN (EXPANDER)
    with st.expander("⚖️ Análisis de Formalización y Legalidad", expanded=False):
        c_form1, c_form2 = st.columns([1.5, 1])
        
        with c_form1:
            df_chart = pd.DataFrame([
                {"Categoría": "Demanda Efectiva (Bruta)", "Componente": "Consumo Neto", "Caudal (L/s)": q_necesario_dom},
                {"Categoría": "Demanda Efectiva (Bruta)", "Componente": "Pérdidas de Acueducto", "Caudal (L/s)": (q_efectivo_dom - q_necesario_dom)},
                {"Categoría": "Registro Oficial (Legal)", "Componente": "Concesión Superficial", "Caudal (L/s)": q_sup},
                {"Categoría": "Registro Oficial (Legal)", "Componente": "Concesión Subterránea", "Caudal (L/s)": q_sub}
            ])
            fig_sub = px.bar(df_chart, x="Categoría", y="Caudal (L/s)", color="Componente", color_discrete_map={"Consumo Neto": "#2980b9", "Pérdidas de Acueducto": "#e67e22", "Concesión Superficial": "#3498db", "Concesión Subterránea": "#2ecc71"}, title="Demanda Bruta vs Permisos Otorgados (Sector Doméstico)")
            fig_sub.update_layout(height=350, margin=dict(t=40, b=0, l=0, r=0))
            fig_sub.add_hline(y=q_efectivo_dom, line_dash="dash", line_color="red", annotation_text="Límite Extracción Bruta")
            st.plotly_chart(fig_sub, width="stretch")
            
        with c_form2:
            st.markdown("<br>", unsafe_allow_html=True)
            if q_concesionado_dom > q_efectivo_dom * (1 + margen): 
                st.error(f"🔴 **Sobreconcesión:** Otorgado {q_concesionado_dom - q_efectivo_dom:,.1f} L/s por encima de la extracción bruta requerida.")
            elif q_concesionado_dom < q_efectivo_dom * (1 - margen): 
                st.warning(f"⚠️ **Riesgo de Subregistro:** Se requiere evaluar el estado de legalidad de por lo menos {q_efectivo_dom - q_concesionado_dom:,.1f} L/s adicionales que no aparecen formalizados en la corporación.")
            else: 
                st.success(f"✅ **Equilibrio Hídrico:** La concesión ({q_concesionado_dom:,.1f} L/s) cubre perfectamente la demanda y las pérdidas del sistema.")
            
            st.markdown("##### Desglose Oficial")
            st.write(f"- **Superficial Doméstico:** {q_sup:,.2f} L/s")
            st.write(f"- **Subterráneo Doméstico:** {q_sub:,.2f} L/s")
            st.write(f"- **Total Legal Doméstico:** {q_concesionado_dom:,.2f} L/s")

        st.divider()
        st.markdown(f"#### 📋 Consolidado de Todos los Usos Registrados en {nombre_seleccion}")
        if not df_usos_detalle.empty:
            c1, c2 = st.columns([2,1])
            with c1: 
                if len(df_usos_detalle) > 1000:
                    st.caption(f"⚠️ Mostrando muestra de 1,000 registros de un total de {len(df_usos_detalle):,}.")
                    df_view_usos = df_usos_detalle.head(1000).astype(str)
                else:
                    df_view_usos = df_usos_detalle.astype(str)
                st.dataframe(df_view_usos, width="stretch")
            with c2:
                csv = df_usos_detalle.to_csv(index=False).encode('utf-8')
                st.download_button("📥 Descargar Desglose Completo (CSV)", data=csv, file_name=f'Usos_{nombre_seleccion}.csv', mime='text/csv')
        else: 
            st.warning(f"⚠️ El territorio **{nombre_seleccion}** no registra datos formales.")

    # 👣 6. HUELLA HÍDRICA TERRITORIAL (EXPANDER WRI)
    with st.expander(f"👣 Huella Hídrica Territorial (Metabolismo de Extracción) en {nombre_seleccion}", expanded=False):
        st.markdown("Consolidación de las demandas brutas efectivas (Doméstica + Agrícola + Industrial) para evaluar el nivel de estrés del territorio.")
        
        caudal_total_efectivo_L_s = q_efectivo_dom + q_efectivo_agr + q_efectivo_ind
        caudal_total_m3_s = caudal_total_efectivo_L_s / 1000
        
        c_h1, c_h2, c_h3, c_h4 = st.columns(4)
        c_h1.metric("💧 Doméstica", f"{q_efectivo_dom:,.1f} L/s")
        c_h2.metric("🌾 Agrícola/Pecuaria", f"{q_efectivo_agr:,.1f} L/s")
        c_h3.metric("🏭 Industrial", f"{q_efectivo_ind:,.1f} L/s")
        c_h4.metric("🌊 Extracción Total Continua", f"{caudal_total_m3_s:,.3f} m³/s", delta_color="inverse")
        
        col_btn1, col_btn2 = st.columns([1, 2])
        with col_btn1:
            if st.button("🚀 Exportar Huella Total al Modelo WRI", width="stretch"):
                st.session_state['demanda_total_m3s'] = caudal_total_m3_s
                st.success("✅ ¡Dato inyectado en la Memoria Global! Dirígete a 'Sistemas Hídricos' o 'Toma de Decisiones'.")
        with col_btn2:
            st.caption("Al hacer clic, el valor de extracción se convierte en la variable de 'Demanda' en los cálculos de Estrés Hídrico y Resiliencia del sistema.")

# ------------------------------------------------------------------------------
# TAB 2: INVENTARIO DE CARGAS (INTEGRACIÓN CIENTÍFICA CON MÓDULO WQ)
# ------------------------------------------------------------------------------
with tab_fuentes:
    st.header(f"Inventario de Cargas Contaminantes ({anio_analisis})")
    
    # 1. SINCRONIZACIÓN GEOGRÁFICA (ALEPH)
    aleph_activo = False
    if 'aleph_ha_pastos' in st.session_state and 'aleph_territorio_origen' in st.session_state:
        # Usamos normalización para evitar fallos por tildes o mayúsculas
        origen = normalizar_texto(st.session_state['aleph_territorio_origen'])
        destino = normalizar_texto(nombre_seleccion)
        if origen == destino:
            aleph_activo = True

    if aleph_activo:
        st.success(f"🌐 **Conexión Aleph Activa:** Coberturas vegetales para **{nombre_seleccion}** sincronizadas con el satélite.")
    
    # 2. CÁLCULO DINÁMICO DE CARGA DOMÉSTICA (LÍNEA BASE)
    # Extraemos población del Aleph de forma segura
    pob_urbana = st.session_state.get('aleph_pob_urbana', 0)
    pob_rural = st.session_state.get('aleph_pob_rural', 0)
    
    # Usamos las constantes de tu módulo (Convertimos gramos a kg dividiendo por 1000)
    factor_urbano_kg = wq.DBO_HAB_URBANO / 1000.0
    factor_rural_kg = wq.DBO_HAB_RURAL / 1000.0
    
    # --- INPUTS DE USUARIO ---
    col1, col2, col3 = st.columns(3)
    with col1:
        st.markdown("### 🏘️ Saneamiento")
        cobertura_ptar = st.slider("Cobertura de Tratamiento PTAR Urbana %:", 0, 100, 15)
        eficiencia_ptar = st.slider("Remoción DBO en PTAR %:", 0, 100, 80)
        
    with col2:
        st.markdown("### 🏭 Agroindustria")
        vol_suero = st.number_input("Sueros Lácteos Vertidos (L/día):", min_value=0, value=2000, step=500)
        factor_suero_kg = wq.DBO_SUERO_LACTEO / 1000000.0 # g/m3 a kg/L
        
    with col3:
        st.markdown("### 🍓 Agricultura")
        val_def_papa = float(st.session_state.get('aleph_ha_agricola', 50.0)) if aleph_activo else 50.0
        val_def_pastos = float(st.session_state.get('aleph_ha_pastos', 200.0)) if aleph_activo else 200.0
        ha_papa = st.number_input("Cultivos / Mosaico [Ha]:", min_value=0.0, value=val_def_papa, step=5.0, disabled=aleph_activo)
        ha_pastos = st.number_input("Pastos [Ha]:", min_value=0.0, value=val_def_pastos, step=10.0, disabled=aleph_activo)

    st.markdown("---")
    st.markdown(f"### 🐄🚜 Censo Pecuario Calibrado: **{nombre_seleccion}**")
    
    # Extracción segura de bases pecuarias
    bov_base = st.session_state.get('ica_bovinos_calc_met', 0)
    por_base = st.session_state.get('ica_porcinos_calc_met', 0)
    ave_base = st.session_state.get('ica_aves_calc_met', 0)
    
    # 3. CENSO PECUARIO (Conectado a la Base de Datos)
    col_pec1, col_pec2, col_pec3 = st.columns(3)
    with col_pec1:
        st.subheader("Bovinos")
        cab_bov = st.number_input("Cabezas:", min_value=0, value=int(bovinos), step=100, key=f"bov_{nombre_seleccion}")
        sistema_bov = st.radio("Sistema Bovino:", ["Extensivo", "Estabulado"])
        f_vert_bov = 0.8 if "Estabulado" in sistema_bov else 0.15 
        factor_dbo_bov = (wq.DBO_VACA_ORDENO / 1000.0) * f_vert_bov
        
    with col_pec2:
        st.subheader("Porcinos")
        cab_por = st.number_input("Cabezas:", min_value=0, value=int(porcinos), step=100, key=f"por_{nombre_seleccion}")
        trat_porc = st.slider("Eficiencia Biodigestor %:", 0, 100, 20)
        factor_dbo_porc = (wq.DBO_CERDO_CONFINADO / 1000.0) * (1 - (trat_porc/100))
        
    with col_pec3:
        st.subheader("Aves")
        cab_ave = st.number_input("Aves (Cabezas):", min_value=0, value=int(aves), step=1000, key=f"ave_{nombre_seleccion}")
        trat_ave = st.slider("Manejo Gallinaza %:", 0, 100, 75)
        factor_dbo_aves = 0.015 * (1 - (trat_ave/100))

    # 4. MOTOR DE CÁLCULO VECTORIAL (Cargas diarias en kg DBO5/día)
    dbo_urbana = pob_urbana * factor_urbano_kg * (1 - (cobertura_ptar/100 * eficiencia_ptar/100))
    dbo_rural = pob_rural * factor_rural_kg
    dbo_suero = vol_suero * factor_suero_kg
    dbo_agricola = (ha_papa + ha_pastos) * 0.8 
    dbo_bovinos = cab_bov * factor_dbo_bov
    dbo_porcinos = cab_por * factor_dbo_porc
    dbo_aves = cab_ave * factor_dbo_aves
    
    carga_total_dbo_dia = dbo_urbana + dbo_rural + dbo_suero + dbo_bovinos + dbo_porcinos + dbo_aves + dbo_agricola
    
    # 5. SINCRONIZACIÓN CON EL ALEPH (Para Tablero Gerencial)
    carga_total_anual_ton = (carga_total_dbo_dia * 365) / 1000.0
    st.session_state['carga_dbo_total_ton'] = float(carga_total_anual_ton)
    
    # Cálculo de concentración de efluente usando variables seguras
    coef_retorno = 0.85
    q_necesario_dom = st.session_state.get('demanda_domestica_lps', 0)
    q_necesario_ind = st.session_state.get('demanda_industrial_lps', 0)
    
    q_efluente_lps = (q_necesario_dom * coef_retorno) + (q_necesario_ind * 0.8) + (vol_suero / 86400) + ((cab_por * 40)/86400)
    conc_efluente_mg_l = (carga_total_dbo_dia * 1_000_000) / (q_efluente_lps * 86400) if q_efluente_lps > 0 else 0
    
    # =====================================================================
    # 🔮 SIMULADOR DINÁMICO DE METABOLISMO (Conectado a Supabase)
    # =====================================================================
    st.markdown("---")
    st.subheader("📈 Evolución de la Presión Ambiental (Gemelo Digital)")
    
    @st.cache_data(ttl=3600)
    def cargar_matriz_maestra_sql(tabla):
        from modules.db_manager import get_engine
        import pandas as pd
        try:
            # 🛠️ FIX SUPREMO Dinámico
            with get_engine().connect() as conn:
                return pd.read_sql(f"SELECT * FROM {tabla}", conn)
        except Exception as e:
            st.error(f"🚨 Error crítico cargando matriz completa {tabla}: {str(e)}")
            return pd.DataFrame()

    df_demo_full = st.session_state.get('df_matriz_demografica', cargar_matriz_maestra_sql("matriz_maestra_demografica"))
    df_pecu_full = st.session_state.get('df_matriz_pecuaria', cargar_matriz_maestra_sql("matriz_maestra_pecuaria"))
    
    if not df_demo_full.empty and not df_pecu_full.empty:
        df_demo = df_demo_full
        df_pecu = df_pecu_full
        
        def calcular_curva_v2(fila, anios):
            import pandas as pd
            import numpy as np
            
            def extraer_num(columna):
                val = fila.get(columna, 0.0)
                if pd.isna(val) or val == "" or val == "None" or val is None: return 0.0
                try: return float(val)
                except: return 0.0

            try:
                anio_base = extraer_num('Año_Base')
                if anio_base == 0: anio_base = 2018
                x_norm = anios - int(anio_base)
                
                mod = str(fila.get('Modelo_Recomendado', 'Logistico')).lower().strip()
                if mod in ['nan', 'none', 'null', '']: mod = 'logistico'
                    
                col_pob = next((c for c in fila.keys() if 'Pob_Base' in str(c) or 'Poblacion_Base' in str(c)), None)
                pob_base = extraer_num(col_pob) if col_pob else 0.0

                resultado = np.full(len(anios), pob_base)

                # Ejecución matemática vectorial
                if 'logist' in mod or 'logíst' in mod: 
                    k = extraer_num('Log_K')
                    if k > 0: resultado = k / (1 + extraer_num('Log_a') * np.exp(-extraer_num('Log_r') * x_norm))
                elif 'exp' in mod: 
                    a = extraer_num('Exp_a')
                    if a > 0: resultado = a * np.exp(extraer_num('Exp_b') * x_norm)
                elif 'lin' in mod: 
                    resultado = extraer_num('Lin_m') * x_norm + extraer_num('Lin_b')
                elif 'poli' in mod or 'poly' in mod: 
                    resultado = extraer_num('Poly_A')*(x_norm**3) + extraer_num('Poly_B')*(x_norm**2) + extraer_num('Poly_C')*x_norm + extraer_num('Poly_D')

                # 🛡️ ESCUDO ANTI-COLAPSO VECTORIAL
                mask_bad = (resultado <= 0) | (resultado > (pob_base * 5))
                if np.any(mask_bad):
                    k = extraer_num('Log_K')
                    if k > 0: 
                        resultado_seguro = k / (1 + extraer_num('Log_a') * np.exp(-extraer_num('Log_r') * x_norm))
                        resultado = np.where(mask_bad, resultado_seguro, resultado)
                    else:
                        resultado = np.where(mask_bad, pob_base, resultado)

                return np.maximum(pob_base, resultado)
                    
            except Exception as e: 
                return np.full(len(anios), pob_base) if 'pob_base' in locals() else np.zeros(len(anios))

        def obtener_vector_v2(df, territorio, nivel_exacto, categoria, col_cat, anios, val_fallback):
            mask = (df['Territorio'].str.strip().str.upper() == str(territorio).strip().upper()) & \
                   (df[col_cat].str.strip().str.lower() == str(categoria).lower())
            
            # Sincronización flexible del nivel
            nivel_puro = str(nivel_exacto).strip().upper()
            if "MUNICIP" in nivel_puro: nivel_puro = "MUNICIPAL"
            if "DEPARTAMENT" in nivel_puro: nivel_puro = "DEPARTAMENTAL"

            mask_nivel = df['Nivel'].str.strip().str.upper() == nivel_puro
            if not mask_nivel.any() and nivel_puro in ["AH", "ZH", "SZH", "CUENCA"]:
                mask_nivel = df['Nivel'].str.strip().str.upper() == "CUENCA"
                
            filtro = df[mask & mask_nivel]
            if filtro.empty: return np.full(len(anios), val_fallback)
            return np.maximum(0, calcular_curva_v2(filtro.iloc[0], anios))
            
        anio_limite = st.slider("⏳ Horizonte de Simulación:", min_value=2025, max_value=2050, value=2035, step=1)
        anios_vector = np.arange(anio_analisis, anio_limite + 1)
        
        # 🚀 Extracción Vectorial de las Poblaciones
        v_pob_urbana = obtener_vector_v2(df_demo, nombre_seleccion, nivel_req, 'urbana', 'Area', anios_vector, pob_urbana)
        v_pob_rural = obtener_vector_v2(df_demo, nombre_seleccion, nivel_req, 'rural', 'Area', anios_vector, pob_rural)
        
        # 🚀 FIX: Usar el nombre limpio para que la gráfica encuentre los animales
        import re
        nom_puro_vec = re.sub(r'\s*-?\s*NSS\b', '', str(nombre_seleccion).split(" - (")[0], flags=re.IGNORECASE).strip()
        
        v_bovinos = obtener_vector_v2(df_pecu, nom_puro_vec, nivel_req, 'bovinos', 'Especie', anios_vector, cab_bov)
        v_porcinos = obtener_vector_v2(df_pecu, nom_puro_vec, nivel_req, 'porcinos', 'Especie', anios_vector, cab_por)
        v_aves = obtener_vector_v2(df_pecu, nom_puro_vec, nivel_req, 'aves', 'Especie', anios_vector, cab_ave)

        # 🧪 Motor Bioquímico (Conversión de cabezas a Contaminación Orgánica DBO5)
        v_dbo_urbana = v_pob_urbana * factor_urbano_kg * (1 - (cobertura_ptar/100 * eficiencia_ptar/100))
        v_dbo_rural = v_pob_rural * factor_rural_kg
        v_dbo_bovinos = v_bovinos * factor_dbo_bov
        v_dbo_porcinos = v_porcinos * factor_dbo_porc
        v_dbo_aves = v_aves * factor_dbo_aves
        v_dbo_agricola = np.full(len(anios_vector), dbo_agricola)
        v_dbo_suero = np.full(len(anios_vector), dbo_suero)
        
        # 📊 Renderizado de Gráficas de Impacto
        col_g1, col_g2 = st.columns(2)
        with col_g1:
            st.caption(f"**Instantánea Actual ({anio_analisis})**")
            df_cargas_hoy = pd.DataFrame({
                "Fuente": ["Urbana", "Rural", "Agroindustria", "Agricultura", "Bovinos", "Porcinos", "Avicultura"], 
                "DBO_kg_dia": [v_dbo_urbana[0], v_dbo_rural[0], v_dbo_suero[0], v_dbo_agricola[0], v_dbo_bovinos[0], v_dbo_porcinos[0], v_dbo_aves[0]]
            })
            carga_hoy_total = df_cargas_hoy['DBO_kg_dia'].sum()
            fig_bar = px.bar(df_cargas_hoy, x="DBO_kg_dia", y="Fuente", orientation='h', title=f"Aportes de DBO5 ({carga_hoy_total:,.1f} kg/día)", color="Fuente", color_discrete_sequence=px.colors.qualitative.Bold)
            st.plotly_chart(fig_bar, width="stretch")
            
        with col_g2:
            st.caption(f"**Metabolismo Futuro Dinámico (hasta {anio_limite})**")
            fig_stack = go.Figure()
            fig_stack.add_trace(go.Scatter(x=anios_vector, y=v_dbo_urbana, mode='lines', stackgroup='one', name='Urbana (Afectada por PTAR)', fillcolor='#3498db', line=dict(color='#2980b9')))
            fig_stack.add_trace(go.Scatter(x=anios_vector, y=v_dbo_rural, mode='lines', stackgroup='one', name='Rural', fillcolor='#95a5a6', line=dict(color='#7f8c8d')))
            fig_stack.add_trace(go.Scatter(x=anios_vector, y=v_dbo_suero, mode='lines', stackgroup='one', name='Agroindustria (Suero)', fillcolor='#f1c40f', line=dict(color='#f39c12')))
            fig_stack.add_trace(go.Scatter(x=anios_vector, y=v_dbo_porcinos, mode='lines', stackgroup='one', name='Porcicultura', fillcolor='#e74c3c', line=dict(color='#c0392b')))
            fig_stack.add_trace(go.Scatter(x=anios_vector, y=v_dbo_aves, mode='lines', stackgroup='one', name='Avicultura', fillcolor='#f39c12', line=dict(color='#d35400')))
            fig_stack.add_trace(go.Scatter(x=anios_vector, y=v_dbo_bovinos, mode='lines', stackgroup='one', name='Bovinos', fillcolor='#2ecc71', line=dict(color='#27ae60')))
            fig_stack.add_trace(go.Scatter(x=anios_vector, y=v_dbo_agricola, mode='lines', stackgroup='one', name='Agricultura', fillcolor='#16a085', line=dict(color='#1abc9c')))

            fig_stack.update_layout(
                title=f"Crecimiento Multimodelo de Cargas Contaminantes ({anio_analisis} - {anio_limite})",
                xaxis_title="Año", yaxis_title="DBO5 (kg/día)", hovermode="x unified",
                legend=dict(orientation="h", yanchor="bottom", y=-0.2, xanchor="center", x=0.5)
            )
            st.plotly_chart(fig_stack, width="stretch")
            
    else:
        st.warning("⚠️ **Base de Datos Vacía:** Las tablas maestras no tienen datos en Supabase. Forja los modelos en el módulo 06.")
        st.info("Mostrando proyecciones estáticas (Crecimiento lineal básico). Para ver la simulación avanzada, entrena los modelos matemáticos primero.")
        
        # 🔥 EL DATAFRAME RESCATADO: Necesario para el modo estático
        df_cargas = pd.DataFrame({
            "Fuente": ["Urbana", "Rural", "Agroindustria", "Agricultura", "Bovinos", "Porcinos", "Avicultura"], 
            "DBO_kg_dia": [dbo_urbana, dbo_rural, dbo_suero, dbo_agricola, dbo_bovinos, dbo_porcinos, dbo_aves]
        })
        
        col_g1, col_g2 = st.columns(2)
        with col_g1:
            fig_cargas = px.bar(df_cargas, x="DBO_kg_dia", y="Fuente", orientation='h', title=f"Aportes de DBO5 ({carga_total_dbo_dia:,.1f} kg/día)", color="Fuente", color_discrete_sequence=px.colors.qualitative.Bold)
            st.plotly_chart(fig_cargas, width="stretch")
        with col_g2:
            st.subheader("📈 Evolución de Carga Orgánica (Proyectada)")
            # Fallback seguro por si anios_evo y factor_evo no vienen de arriba
            factor_evo_seguro = 1.015 # 1.5% crecimiento lineal manual como fallback
            anios_evo_seguros = np.arange(anio_analisis, 2036)
            
            # Vectorizando el fallback lineal
            crecimiento_pob = pob_urbana * (factor_evo_seguro ** (anios_evo_seguros - anio_analisis))
            dbo_evo = (crecimiento_pob * factor_urbano_kg * (1 - (cobertura_ptar/100 * eficiencia_ptar/100))) + dbo_rural + dbo_suero + dbo_bovinos + dbo_porcinos + dbo_aves + dbo_agricola
            
            fig_dbo_evo = go.Figure()
            fig_dbo_evo.add_trace(go.Scatter(x=anios_evo_seguros, y=dbo_evo, mode='lines', fill='tozeroy', name='Carga DBO (kg/d)', line=dict(color='#e74c3c', width=3)))
            st.plotly_chart(fig_dbo_evo, width="stretch")
        
# =====================================================================
# 🌊 MÓDULO AVANZADO: ASIMILACIÓN Y CURVA DE OXÍGENO (STREETER-PHELPS)
# =====================================================================
st.markdown("---")
with st.expander(f"🌊 4. Capacidad de Asimilación del Río Receptor: {nombre_seleccion}", expanded=True):
    st.info("Modelo de Streeter-Phelps: Simula la caída y recuperación del Oxígeno Disuelto (OD) aguas abajo del vertimiento principal de la zona seleccionada.")

import modules.water_quality as wq
from modules.water_quality import calcular_streeter_phelps_multipunto

# -------------------------------------------------------------------------
# 🏔️ MOTOR HIPSOMÉTRICO DINÁMICO (Conexión Aleph Geomorfológica)
# -------------------------------------------------------------------------
def calcular_area_inversa(altitud_vertimiento, coeficientes_hipso, alt_min, alt_max):
    import numpy as np
    
    # 1. Conexión Aleph Activa: Usamos los coeficientes forjados en SQL
    if coeficientes_hipso and coeficientes_hipso.get('c3') != 0:
        c3 = coeficientes_hipso['c3']
        c2 = coeficientes_hipso['c2']
        c1 = coeficientes_hipso['c1']
        c0 = coeficientes_hipso['c0']
        
        # Ecuación polinómica A(H) extraída del Gemelo Digital
        pct_area = (c3 * (altitud_vertimiento**3)) + (c2 * (altitud_vertimiento**2)) + (c1 * altitud_vertimiento) + c0
        pct_area = np.clip(pct_area, 0.0, 100.0) 
        
        ecuacion_latex = rf"A(H) = {c3:.2e}H^3 {c2:+.2e}H^2 {c1:+.2e}H {c0:+.2f}"
        fuente = "🧠 Conexión Aleph (Matriz Geomorfológica SQL)"
        return pct_area / 100.0, fuente, ecuacion_latex

    # 2. Fallback Analítico si el territorio aún no ha sido forjado
    alt_segura = np.clip(altitud_vertimiento, alt_min, alt_max)
    if alt_max > alt_min:
        fraccion_area = (alt_max - alt_segura) / (alt_max - alt_min)
    else:
        fraccion_area = 1.0
        
    ecuacion = r"A(H) = \frac{H_{max} - H}{H_{max} - H_{min}}"
    return fraccion_area, "📐 Fallback Analítico (Lineal)", ecuacion

# =========================================================================
# 1. Parámetros Físicos del Río (Interactivos y Visibles)
# =========================================================================
with st.expander("⚙️ Características Físicas y Climáticas del Río", expanded=True):
    # ==============================================================================
    # 🚀 LECTURA TOPOGRÁFICA DESDE LA MATRIZ GEOMORFOLÓGICA (Sincronización)
    # ==============================================================================
    df_geomorfo = consultar_matriz_sql_calidad("matriz_hidrogeomorfologica_maestra", nombre_seleccion, nivel_req, "Nivel")
    
    if not df_geomorfo.empty:
        h_min_cuenca = float(df_geomorfo.iloc[0].get('H_Minima', 1000))
        h_max_cuenca = float(df_geomorfo.iloc[0].get('H_Maxima', 3000))
        h_med_cuenca = float(df_geomorfo.iloc[0].get('H_Media', 2000))
        res_hipso_actual = {
            'c3': float(df_geomorfo.iloc[0].get('Coef_C3', 0)),
            'c2': float(df_geomorfo.iloc[0].get('Coef_C2', 0)),
            'c1': float(df_geomorfo.iloc[0].get('Coef_C1', 0)),
            'c0': float(df_geomorfo.iloc[0].get('Coef_C0', 0))
        }
    else:
        h_min_cuenca, h_max_cuenca, h_med_cuenca = 1000.0, 3000.0, 2000.0
        res_hipso_actual = None

    cr1, cr2, cr3 = st.columns(3)
    
    with cr1:
        st.markdown("##### 📍 Posición y Clima del Vertimiento")
        st.caption(f"**Topografía ({nombre_seleccion}):** Mín: {h_min_cuenca:.0f} m | Med: {h_med_cuenca:.0f} m | Máx: {h_max_cuenca:.0f} m")
        
        # Detección del tubo de descarga
        h_real_vert = None
        caudal_real_lps = 0
        if nivel_sel_interno == "Municipal" and df_vertimientos is not None and not df_vertimientos.empty:
            v_cabecera = df_vertimientos[
                (df_vertimientos['municipio_norm'] == normalizar_texto(nombre_seleccion)) & 
                (df_vertimientos['tipo_vertimiento'].str.contains('Domestico|Municipal', case=False, na=False))
            ].sort_values(by='caudal_vert_lps', ascending=False)

            if not v_cabecera.empty:
                h_real_vert = float(v_cabecera.iloc[0].get('Altitud_m', h_med_cuenca))
                caudal_real_lps = float(v_cabecera.iloc[0].get('caudal_vert_lps', 0))
                st.success(f"📍 **Tubo de Descarga Detectado:** {caudal_real_lps:.1f} L/s a **{h_real_vert:.0f} msnm**.")

        h_defecto = h_real_vert if h_real_vert else h_med_cuenca
        
        # Evitar errores de Streamlit si max <= min
        if h_max_cuenca <= h_min_cuenca: h_max_cuenca = h_min_cuenca + 1.0
        h_defecto = np.clip(h_defecto, h_min_cuenca, h_max_cuenca)
        
        h_descarga = st.number_input(
            "Altitud de Descarga (H):", 
            min_value=float(h_min_cuenca), 
            max_value=float(h_max_cuenca), 
            value=float(h_defecto), 
            step=10.0,
            help="Sincronizado con el modelo digital de elevación."
        )
        
        # 🌊 MOTOR HÍDRICO (CONEXIÓN A MATRIZ HIDROLÓGICA)
        df_hidro = consultar_matriz_sql_calidad("matriz_hidrologica_maestra", nombre_seleccion, nivel_req, "Jerarquia")
        q_medio_matriz, q_min_matriz = 0.0, 0.0
        if not df_hidro.empty:
            q_medio_matriz = float(df_hidro.iloc[0].get('Caudal_Medio_m3s', 0.0))
            q_min_matriz = float(df_hidro.iloc[0].get('Caudal_Minimo_m3s', 0.0))
            
        aleph_q_medio = q_medio_matriz if q_medio_matriz > 0 else st.session_state.get('aleph_q_rio_m3s', 0.0)
        aleph_q_min = q_min_matriz if q_min_matriz > 0 else st.session_state.get('aleph_q_min_m3s', 0.0)
        
        st.markdown("---")
        tipo_escenario = st.radio(
            "🌊 Escenario Hidrológico para Dilución:", 
            ["🏜️ Peor Escenario: Caudal de Estiaje / Mínimo", "🌊 Escenario Promedio: Caudal Medio"], 
            horizontal=True
        )
        
        q_base_cuenca = float(aleph_q_min) if "Estiaje" in tipo_escenario else float(aleph_q_medio)
        if q_base_cuenca <= 0: q_base_cuenca = 1.25 # Fallback
            
        # 🧮 CÁLCULO DE CAUDAL POR ALTITUD (MATEMÁTICA HIPSOMÉTRICA)
        frac_area, fuente_hipso, eq_hipso = calcular_area_inversa(h_descarga, res_hipso_actual, h_min_cuenca, h_max_cuenca)
        q_rio = max(0.01, q_base_cuenca * frac_area)
        
        # 🌡️ MOTOR TÉRMICO (GRADIENTE)
        t_sugerida = 28.0 - (0.006 * h_descarga)
        piso_termico = "Cálido" if h_descarga < 1000 else "Templado" if h_descarga < 2000 else "Frío" if h_descarga < 3000 else "Páramo"
        
        # --- EXHIBICIÓN DE LA CIENCIA ---
        c_m1, c_m2 = st.columns(2)
        with c_m1:
            st.caption(f"📉 {fuente_hipso}")
            st.latex(eq_hipso)
            st.metric("Caudal Local (Q)", f"{q_rio:.2f} m³/s", f"-{100-(frac_area*100):.1f}% vs Salida")
            
        with c_m2:
            st.caption("🌡️ Gradiente Térmico")
            st.latex(r"T = 28 - 0.006 \cdot H")
            st.metric("Temp. Natural", f"{t_sugerida:.1f} °C", f"Piso: {piso_termico}", delta_color="off")
            
        t_agua = st.slider("Temperatura del Agua (°C):", 
                          value=float(t_sugerida), 
                          min_value=float(t_sugerida-5), 
                          max_value=float(t_sugerida+5), step=0.5)
        
    with cr2:
        st.markdown("##### 🌊 Hidráulica")
        v_rio = st.slider("Velocidad del Flujo (m/s):", 0.1, 3.0, 0.5, 0.1)
        h_rio = st.slider("Profundidad Media (m):", 0.2, 5.0, 1.0, 0.2)
        
    with cr3:
        st.markdown("##### 🧪 Condición Inicial")
        od_rio_arriba = st.slider("OD Aguas Arriba (mg/L):", 0.0, 12.0, 7.5, 0.5)
        dist_sim = st.slider("Distancia a Simular (km):", 5, 150, 50, 5)
        
# =========================================================================
# 2. Balance de Masas (Mezcla Río + Vertimiento) y Vertimiento Hipotético
# =========================================================================

# 2.1 Calcular Carga Difusa Base (El "Fondo" del Río)
# 🚀 FIX ALEPH: Usamos las variables en vivo de la interfaz, NO la memoria global atrasada
pob_u = pob_urbana
pob_r = pob_rural
bov = cab_bov if 'cab_bov' in locals() else bovinos
por = cab_por if 'cab_por' in locals() else porcinos
ave = cab_ave if 'cab_ave' in locals() else aves

# Sincronización oficial con las constantes de wq (Convertido a kg/día)
dbo_hab_u = pob_u * (wq.DBO_HAB_URBANO / 1000.0)
dbo_hab_r = pob_r * (wq.DBO_HAB_RURAL / 1000.0)
dbo_bov = bov * (wq.DBO_VACA_ORDENO / 1000.0)
dbo_por = por * (wq.DBO_CERDO_CONFINADO / 1000.0)
dbo_ave = ave * 0.015  # Constante estándar avícola

# Carga Pecuaria Total y Carga Total de Fondo
dbo_hab_total = dbo_hab_u + dbo_hab_r
dbo_gan = dbo_bov + dbo_por + dbo_ave
carga_difusa_total_kg = dbo_hab_total + dbo_gan

with st.expander(f"🏭 Presión Antrópica y Vertimiento Hipotético en {nombre_seleccion}", expanded=True):
    st.markdown(f"##### 🐄🐖🐔 1. Carga Difusa Base (Cuenca Aguas Arriba de {nombre_seleccion})")
    
    # 🛡️ BISTURÍ: Slider de Calibración de Escorrentía
    factor_escorrentia = st.slider(
        "Atenuación Natural (% de carga difusa que llega al cauce):", 
        min_value=0.5, max_value=30.0, value=5.0, step=0.5,
        help="Los bosques y el suelo actúan como filtro. Ajusta este valor para calibrar la 'DBO de Fondo'."
    ) / 100.0
    
    # Calculamos la DBO de fondo en mg/L. Protegemos contra división por cero y fijamos mínimo 1.0 mg/L
    if q_rio > 0:
        dbo_rio_arriba_fondo = max(1.0, ((carga_difusa_total_kg * factor_escorrentia) * 1000) / (q_rio * 86400))
    else:
        dbo_rio_arriba_fondo = 1.0

    st.markdown("---")
    st.markdown(f"##### 🧪 2. Portafolio Espacial de Vertimientos en {nombre_seleccion}")
    st.caption("Añade descargas a diferentes altitudes. El simulador modelará la cascada de impactos a lo largo del perfil del río.")
    
    # -------------------------------------------------------------------------
    # 🔗 INYECCIÓN MATEMÁTICA: DEMOGRAFÍA -> CAUDAL -> PTAR
    # -------------------------------------------------------------------------
    q_ini_defecto = caudal_real_lps / 1000 if 'caudal_real_lps' in locals() and caudal_real_lps > 0 else 0.150
    h_defecto = h_real_vert if 'h_real_vert' in locals() and h_real_vert else h_med_cuenca
    
    # Control gerencial de la Planta de Tratamiento
    eficiencia_ptar = st.slider(
        "⚙️ Eficiencia de la PTAR Principal (% de remoción DBO):",
        min_value=0.0, max_value=99.0, value=0.0, step=1.0,
        help="Simula el impacto de construir o mejorar la planta de tratamiento urbana."
    )

    # 1. Calcular Caudal de Alcantarillado Real (Sincronizado con la población)
    dotacion_l_hab_dia = 150.0
    coef_retorno = 0.8
    caudal_vert_urbano_m3s = (pob_u * dotacion_l_hab_dia * coef_retorno) / (86400 * 1000)
    
    q_ptar_final = caudal_vert_urbano_m3s if caudal_vert_urbano_m3s > 0.001 else q_ini_defecto
    
    # 2. Calcular Concentración Cruda (Masa Urbana [kg/día] a Concentración [mg/L])
    if q_ptar_final > 0 and dbo_hab_u > 0:
        # Fórmula: (kg/día * 1000 g/kg) / (m3/s * 86400 s/día) = g/m3 = mg/L
        dbo_colector_cruda_mgl = (dbo_hab_u * 1000) / (q_ptar_final * 86400)
    else:
        dbo_colector_cruda_mgl = 250.0
        
    # 3. Aplicar Tratamiento
    dbo_ptar_final_mgl = dbo_colector_cruda_mgl * (1.0 - (eficiencia_ptar / 100.0))

    # Aseguramos que la tabla inicie con la telemetría viva de la cuenca
    df_descargas_base = pd.DataFrame([
        {
            "Activo": True, 
            "Fuente": f"PTAR Urbana (Efic: {eficiencia_ptar:.0f}%)", 
            "Altitud (m)": float(h_defecto), 
            "Caudal (m3/s)": round(q_ptar_final, 4), 
            "DBO (mg/L)": round(dbo_ptar_final_mgl, 1), 
            "Temp (°C)": 24.0
        },
        {
            "Activo": False, 
            "Fuente": "Industria Textil Hipotética", 
            "Altitud (m)": float(max(h_min_cuenca, h_defecto - 50)), 
            "Caudal (m3/s)": 0.050, 
            "DBO (mg/L)": 600.0, 
            "Temp (°C)": 30.0
        }
    ])
    
    # 🎛️ TABLA EDITABLE CON DIMENSIÓN ALTITUDINAL
    df_portafolio = st.data_editor(
        df_descargas_base, 
        num_rows="dynamic", 
        width="stretch",
        hide_index=True,
        column_config={
            "Activo": st.column_config.CheckboxColumn("Activo", default=True),
            "Fuente": st.column_config.TextColumn("Nombre de la Fuente"),
            "Altitud (m)": st.column_config.NumberColumn("Altitud (m)", min_value=float(h_min_cuenca), max_value=float(h_max_cuenca), format="%.0f"),
            "Caudal (m3/s)": st.column_config.NumberColumn("Caudal (m³/s)", min_value=0.0, format="%.3f"),
            "DBO (mg/L)": st.column_config.NumberColumn("DBO (mg/L)", min_value=0.0),
            "Temp (°C)": st.column_config.NumberColumn("Temp (°C)", min_value=0.0)
        }
    )
    
    # 🧠 PRE-PROCESAMIENTO ESPACIAL PARA STREETER-PHELPS
    df_activas = df_portafolio[df_portafolio["Activo"] == True].copy()
    
    # FORZAMOS VALORES NUMÉRICOS (Seguro contra NaNs)
    if not df_activas.empty:
        df_activas["Altitud (m)"] = pd.to_numeric(df_activas["Altitud (m)"], errors='coerce').fillna(h_med_cuenca)
        df_activas["Caudal (m3/s)"] = pd.to_numeric(df_activas["Caudal (m3/s)"], errors='coerce').fillna(0)
        df_activas["DBO (mg/L)"] = pd.to_numeric(df_activas["DBO (mg/L)"], errors='coerce').fillna(0)
        df_activas["Temp (°C)"] = pd.to_numeric(df_activas["Temp (°C)"], errors='coerce').fillna(20)
        
        # Ordenamos las descargas desde la montaña hacia el valle (Mayor a Menor Altitud)
        df_activas = df_activas.sort_values(by="Altitud (m)", ascending=False)
        
        q_vert_total = df_activas["Caudal (m3/s)"].sum()
        carga_puntual_kg = (df_activas["Caudal (m3/s)"] * df_activas["DBO (mg/L)"]).sum() * 86.4
        
        st.info(f"🏔️ **Cascada Topográfica:** {len(df_activas)} descargas ordenadas | Caudal Total: **{q_vert_total:.3f} m³/s** | Carga: **{carga_puntual_kg:,.1f} kg DBO/día**")
        
        # Variables legado por seguridad de compatibilidad
        q_vertimiento = q_vert_total
        t_vertimiento = (df_activas["Caudal (m3/s)"] * df_activas["Temp (°C)"]).sum() / q_vert_total if q_vert_total > 0 else 20
        dbo_vert_mgL = (df_activas["Caudal (m3/s)"] * df_activas["DBO (mg/L)"]).sum() / q_vert_total if q_vert_total > 0 else 0
    else:
        q_vertimiento, t_vertimiento, dbo_vert_mgL, carga_puntual_kg = 0.0, 20.0, 0.0, 0.0
        st.warning("No hay descargas activas o caudales válidos en el portafolio.")
        
# =========================================================================
# 3. Ejecución del Motor Streeter-Phelps en Cascada (Multipunto)
# =========================================================================
paso_simulacion = 0.5  # Resolución de la gráfica en km

# El nuevo motor realiza los balances de masa automáticamente en cada tramo
# Pasamos dbo_rio_arriba_fondo que ahora es coherente con el módulo WQ
df_sag = calcular_streeter_phelps_multipunto(
    q_rio=q_rio, 
    t_rio=t_agua, 
    dbo_rio=dbo_rio_arriba_fondo, 
    od_rio=od_rio_arriba, 
    v_ms=v_rio, 
    H_m=h_rio, 
    dist_max_km=dist_sim, 
    paso_km=paso_simulacion, 
    df_descargas=df_activas, 
    eq_hipso_res=res_hipso_actual
)

# 4. Encontrar el Punto Crítico Global (Seguro contra NaN)
if not df_sag.empty and not df_sag['Oxigeno_Disuelto_mgL'].isna().all():
    idx_min = df_sag['Oxigeno_Disuelto_mgL'].idxmin()
    punto_critico = df_sag.loc[idx_min]
    od_minimo = float(punto_critico['Oxigeno_Disuelto_mgL'])
    km_critico = float(punto_critico['Distancia_km'])
    
    if q_vertimiento > 0:
        st.info(f"🧬 **Física de la Cascada:** El simulador procesó la caída topográfica inyectando {len(df_activas)} vertimientos. El punto más crítico de oxígeno (**{od_minimo:.1f} mg/L**) ocurre en el **Km {km_critico:.1f}**.")
else:
    od_minimo = float(od_rio_arriba)
    km_critico = 0.0
    st.warning("No se pudo calcular la curva de oxígeno. Verifique los datos de la tabla de vertimientos.")

# 5. Dibujar la Curva de Oxígeno
import plotly.graph_objects as go

fig_sag = go.Figure()

fig_sag.add_trace(go.Scatter(
    x=df_sag['Distancia_km'], 
    y=df_sag['Oxigeno_Disuelto_mgL'], 
    mode='lines', 
    name='Oxígeno Disuelto (OD)', 
    line=dict(color='#3498db', width=4)
))

fig_sag.add_trace(go.Scatter(
    x=df_sag['Distancia_km'], 
    y=df_sag['OD_Saturacion'], 
    mode='lines', 
    name='Saturación Ideal', 
    line=dict(color='rgba(52, 152, 219, 0.3)', width=2, dash='dash')
))

fig_sag.add_trace(go.Scatter(
    x=df_sag['Distancia_km'], 
    y=df_sag['Limite_Critico'], 
    mode='lines', 
    name='Límite Fauna Acuática (4 mg/L)', 
    line=dict(color='#e74c3c', width=2, dash='dot')
))

fig_sag.add_trace(go.Scatter(
    x=[km_critico], 
    y=[od_minimo], 
    mode='markers+text', 
    name='Punto Crítico',
    marker=dict(color='red', size=12, symbol='x'),
    text=[f"{od_minimo:.1f} mg/L"],
    textposition="bottom center"
))

# Usamos el valor máximo de saturación calculado por el nuevo motor
max_od_sat = float(df_sag['OD_Saturacion'].max()) if not df_sag.empty else 10.0

fig_sag.update_layout(
    title=f"Perfil Topográfico de Oxígeno Disuelto en Cascada (Streeter-Phelps)",
    xaxis_title="Distancia Aguas Abajo (km)",
    yaxis_title="Concentración (mg/L)",
    hovermode="x unified",
    height=450,
    yaxis=dict(range=[0, max_od_sat + 1])
)

# Mostrar métricas y gráfica de la Cascada
m_r1, m_r2, m_r3 = st.columns(3)

# Buscamos el pico máximo de contaminación en toda la simulación
max_dbo = float(df_sag['DBO_Remanente_mgL'].max()) if not df_sag.empty else 0.0

m_r1.metric("Pico Máx. Contaminación (DBO)", f"{max_dbo:.1f} mg/L")
estado_rio = "⚠️ Riesgo Ecológico" if od_minimo < 4.0 else "✅ Saludable"
m_r2.metric("OD Mínimo Crítico", f"{od_minimo:.1f} mg/L", delta=estado_rio, delta_color="inverse" if od_minimo < 4.0 else "normal")
m_r3.metric("Ubicación del Impacto", f"Km {km_critico:.1f}")

st.plotly_chart(fig_sag, width="stretch")

# ==========================================================
# 🧠 ACTUALIZACIÓN DEL ALEPH (Sincronización Total)
# ==========================================================
if 'max_od_sat' in locals() and max_od_sat > 0:
    oxigeno_salud_pct = (od_minimo / max_od_sat) * 100
else:
    oxigeno_salud_pct = 0.0

# Inyección al torrente sanguíneo de la aplicación con recuperación segura 
# para demanda_m3s en caso de que no venga del bloque superior
dem_total = st.session_state.get('demanda_total_m3s', 0.0)

st.session_state['carga_dbo_total_ton'] = float(carga_total_anual_ton) if 'carga_total_anual_ton' in locals() else st.session_state.get('carga_dbo_total_ton', 0.0)
st.session_state['calidad_oxigeno_pct'] = float(oxigeno_salud_pct)
st.session_state['calidad_dbo_salida_mgL'] = float(max_dbo) if 'max_dbo' in locals() else 0.0
st.session_state['demanda_total_m3s'] = float(dem_total)

# 3. Sincronizamos también la contaminación de pozos (Acuíferos)
if 'concentracion_acuifero' in locals():
    st.session_state['calidad_acuifero_mgL'] = float(concentracion_acuifero)

# Mensaje de confirmación silencioso para el usuario
st.toast(f"🧪 Calidad Sincronizada: OD {oxigeno_salud_pct:.1f}% | DBO {st.session_state['calidad_dbo_salida_mgL']:.1f} mg/L", icon="🔄")

st.session_state['sihcli_calidad_territorio'] = str(nombre_seleccion)
st.session_state['sihcli_contexto_calidad'] = {
    "territorio": str(nombre_seleccion),
    "anio": int(anio_analisis),
    "carga_dbo_ton_anual": float(st.session_state.get('carga_dbo_total_ton', 0.0)),
    "oxigeno_salud_pct": float(oxigeno_salud_pct),
    "dbo_max_mg_l": float(max_dbo),
    "demanda_total_m3s": float(st.session_state.get('demanda_total_m3s', 0.0)),
    "acuifero_mg_l": float(st.session_state.get('calidad_acuifero_mg_l', 0.0))
}

# ------------------------------------------------------------------------------
# TAB 4: ESCENARIOS DE MITIGACIÓN (HOLÍSTICOS)
# ------------------------------------------------------------------------------
with tab_mitigacion:
    st.header("🛡️ Simulador de Escenarios de Intervención (CuencaVerde)")
    st.markdown("Combina infraestructura gris (PTAR) con soluciones basadas en la naturaleza y agroecología.")
    
    # --- 🛡️ EXTRACCIÓN SEGURA DE VARIABLES BASE ---
    _perd_dom = perd_dom if 'perd_dom' in locals() else 30.0
    _cob_ptar = cobertura_ptar if 'cobertura_ptar' in locals() else 15.0
    _efi_ptar = eficiencia_ptar if 'eficiencia_ptar' in locals() else 80.0
    _trat_porc = trat_porc if 'trat_porc' in locals() else 20.0
    _trat_ave = trat_ave if 'trat_ave' in locals() else 75.0
    
    _q_nec_dom = q_necesario_dom if 'q_necesario_dom' in locals() else st.session_state.get('demanda_domestica_lps', 100.0)
    _q_efec_dom = q_efectivo_dom if 'q_efectivo_dom' in locals() else (_q_nec_dom / (1 - (_perd_dom/100.0)) if _perd_dom < 100 else _q_nec_dom)
    
    _pob_u = pob_urbana if 'pob_urbana' in locals() else st.session_state.get('aleph_pob_urbana', 0)
    _cab_por = cab_por if 'cab_por' in locals() else st.session_state.get('ica_porcinos_calc_met', 0)
    _cab_ave = cab_ave if 'cab_ave' in locals() else st.session_state.get('ica_aves_calc_met', 0)
    _vol_suero = vol_suero if 'vol_suero' in locals() else 2000.0

    st.subheader("A. Saneamiento Urbano")
    col_e1, col_e2, col_e3 = st.columns(3)
    with col_e1: esc_perdidas = st.slider("Fugas Acueducto (%):", 0.0, 100.0, float(max(0, _perd_dom - 10)))
    with col_e2: esc_cobertura = st.slider("Cobertura PTAR Urbana (%):", 0.0, 100.0, float(min(100, _cob_ptar + 30)))
    with col_e3: esc_eficiencia = st.slider("Remoción DBO PTAR (%):", 0.0, 100.0, float(min(100, _efi_ptar + 10)))
        
    st.subheader("B. Intervención Rural y Agroindustrial")
    col_e4, col_e5, col_e6 = st.columns(3)
    with col_e4: esc_biodigestores = st.slider("Cerdos con Biodigestor (%):", 0.0, 100.0, float(min(100.0, _trat_porc + 40.0)))
    with col_e5: esc_gallinaza = st.slider("Manejo de Gallinaza (%):", 0.0, 100.0, float(min(100.0, _trat_ave + 20.0)))
    with col_e6: esc_suero = st.slider("Suero Recuperado (Economía Circular) %:", 0.0, 100.0, 50.0)

    st.divider()
    
    # ====================================================================
    # 🧮 CÁLCULOS DEL ESCENARIO (Integración Científica Módulo WQ)
    # ====================================================================
    q_efectivo_esc = _q_nec_dom / (1 - (esc_perdidas/100.0)) if esc_perdidas < 100 else _q_nec_dom
    
    # Motor Bioquímico (kilogramos diarios)
    dbo_urbana_esc = _pob_u * (wq.DBO_HAB_URBANO / 1000.0) * (1 - (esc_cobertura/100.0 * esc_eficiencia/100.0))
    dbo_porcinos_esc = _cab_por * (wq.DBO_CERDO_CONFINADO / 1000.0) * (1 - (esc_biodigestores/100.0))
    dbo_aves_esc = _cab_ave * 0.015 * (1 - (esc_gallinaza/100.0)) # Factor avícola estándar
    dbo_suero_esc = _vol_suero * (1 - (esc_suero/100.0)) * (wq.DBO_SUERO_LACTEO / 1000000.0)
    
    # Rescatamos las cargas inalteradas
    _dbo_rural = dbo_rural if 'dbo_rural' in locals() else (_pob_u * wq.DBO_HAB_RURAL / 1000.0) # Fallback estimado
    _dbo_bovinos = dbo_bovinos if 'dbo_bovinos' in locals() else 0.0
    _dbo_agricola = dbo_agricola if 'dbo_agricola' in locals() else 0.0
    _carga_base_dia = carga_total_dbo_dia if 'carga_total_dbo_dia' in locals() else (_dbo_rural + dbo_urbana_esc + _dbo_bovinos)
    
    carga_total_esc = dbo_urbana_esc + _dbo_rural + dbo_suero_esc + _dbo_bovinos + dbo_porcinos_esc + dbo_aves_esc + _dbo_agricola
    
    col_er1, col_er2 = st.columns([1, 1.5])
    with col_er1:
        st.metric("Agua extraída de la fuente", f"{q_efectivo_esc:,.1f} L/s", delta=f"{q_efectivo_esc - _q_efec_dom:,.1f} L/s (Agua conservada)", delta_color="inverse")
        st.metric("Materia Orgánica Total al Río", f"{carga_total_esc:,.1f} kg/día", delta=f"{carga_total_esc - _carga_base_dia:,.1f} kg/día (Contaminación evitada)", delta_color="inverse")
    
    with col_er2:
        df_esc = pd.DataFrame({
            "Escenario": ["1. Situación Actual", "1. Situación Actual", "2. Con Proyecto CuencaVerde", "2. Con Proyecto CuencaVerde"],
            "Variable": ["Extracción de Agua (L/s)", "Carga DBO (kg/día)", "Extracción de Agua (L/s)", "Carga DBO (kg/día)"],
            "Valor": [_q_efec_dom, _carga_base_dia, q_efectivo_esc, carga_total_esc]
        })
        fig_esc = px.bar(df_esc, x="Variable", y="Valor", color="Escenario", barmode="group", title="Impacto Integral del Proyecto", color_discrete_sequence=["#e74c3c", "#2ecc71"])
        st.plotly_chart(fig_esc, width="stretch")

    # -------------------------------------------------------------------------
    # PORTAFOLIO DE INVERSIÓN (SANEAMIENTO Y SbN) EN CALIDAD
    # -------------------------------------------------------------------------
    st.markdown("---")
    with st.expander("🎯 Portafolio de Inversión Financiera (Mitigación)", expanded=False):
        st.markdown("Simula el costo de alcanzar tus metas de reducción de carga contaminante (DBO/SST) combinando infraestructura gris (PTAR) e infraestructura verde (SbN).")
        
        col_m1, col_m2 = st.columns([1, 2.5])
        with col_m1:
            meta_remocion = st.slider("🎯 Meta de Remoción de Carga (%)", 10.0, 100.0, 85.0, 5.0)
            st.markdown("**Costos Unitarios (Millones COP):**")
            costo_ptar = st.number_input("PTAR Centralizada (por Ton/año removida):", value=150.0, step=10.0)
            costo_stam_calidad = st.number_input("STAM Rural (por Ton/año removida):", value=45.0, step=5.0)
            costo_sbn = st.number_input("SbN/Filtros Verdes (por Ton/año removida):", value=12.0, step=2.0)
        
        with col_m2:
            # 🚀 FIX: Leemos la llave correcta del Aleph para la carga actual
            carga_actual = st.session_state.get('carga_dbo_total_ton', 0.0)
            if carga_actual == 0.0: 
                carga_actual = 1000.0 # Fallback visual si no hay cálculos previos
                
            carga_a_remover = carga_actual * (meta_remocion / 100.0)
            
            st.info(f"⚖️ Para cumplir la meta del {meta_remocion}%, debes remover **{carga_a_remover:,.1f} Toneladas/año** del sistema hídrico.")
            
            st.markdown("🎚️ **Mix de Mitigación (% de aporte por estrategia):**")
            c_mix1, c_mix2, c_mix3 = st.columns(3)
            pct_ptar = c_mix1.number_input("% PTAR Urbana", 0, 100, 50)
            pct_stam = c_mix2.number_input("% STAM Rural", 0, 100, 30)
            pct_sbn = c_mix3.number_input("% SbN (Humedales/Riparios)", 0, 100, 20)
            
            if (pct_ptar + pct_stam + pct_sbn) != 100:
                st.error("La suma debe ser exactamente 100%.")
            else:
                ton_ptar = carga_a_remover * (pct_ptar / 100.0)
                ton_stam = carga_a_remover * (pct_stam / 100.0)
                ton_sbn = carga_a_remover * (pct_sbn / 100.0)
                
                inv_ptar = ton_ptar * costo_ptar
                inv_stam = ton_stam * costo_stam_calidad
                inv_sbn = ton_sbn * costo_sbn
                
                c_op1, c_op2, c_op3, c_op4 = st.columns(4)
                c_op1.metric("🏙️ PTAR Urbana", f"{ton_ptar:,.0f} Ton", f"${inv_ptar:,.0f} M")
                c_op2.metric("🏡 STAM Rural", f"{ton_stam:,.0f} Ton", f"${inv_stam:,.0f} M")
                c_op3.metric("🌿 SbN / Humedales", f"{ton_sbn:,.0f} Ton", f"${inv_sbn:,.0f} M")
                c_op4.metric("💰 INVERSIÓN TOTAL", f"${(inv_ptar+inv_stam+inv_sbn):,.0f} M", "Millones COP", delta_color="off")
                
# ------------------------------------------------------------------------------
# TAB 5: MAPA DE CALOR (VISOR ESPACIAL CON FONDO MAPBOX)
# ------------------------------------------------------------------------------
with tab_mapa:
    st.header("🗺️ Mapa de Calor y Análisis Espacial")
    st.info(f"📍 **Enfoque Espacial:** Mostrando datos para **{nivel_sel_interno} - {nombre_seleccion}**.")
    
    var_mapa = st.selectbox("Variable a cartografiar:", [
        "1. Densidad de Puntos de Concesión (Coordenadas)", 
        "2. Densidad de Puntos de Vertimiento (Coordenadas)",
        "3. Cargas Contaminantes DBO Teóricas (Topología por Municipio)",
        "4. Caudal Requerido Teórico (Topología por Municipio)"
    ])
    
    if "Teórica" in var_mapa:
        st.caption("Mapa de calor jerárquico (Treemap) basado en cálculos poblacionales.")
        
        # 🚀 FIX DEFINITIVO: Carga Obligatoria de Demografía desde PostgreSQL
        try:
            from sqlalchemy import text
            from modules.db_manager import get_engine
            import pandas as pd
            import unicodedata
            
            with get_engine().connect() as conn:
                # Traemos solo los municipios de la base de datos maestra
                df_mpios = pd.read_sql(text("SELECT * FROM matriz_maestra_demografica WHERE UPPER(TRIM(\"Nivel\")) IN ('MUNICIPAL', 'MUNICIPIO')"), conn)
            
            # Mapeamos columnas para que el mapa Treemap las entienda
            col_terr = next((c for c in df_mpios.columns if c.lower() in ['territorio', 'municipio', 'nombre']), 'Territorio')
            df_mpios['municipio'] = df_mpios[col_terr]
            
            def norm_muni(x):
                if pd.isna(x): return ""
                return unicodedata.normalize('NFKD', str(x)).encode('ascii', 'ignore').decode('utf-8').upper().strip()
            df_mpios['municipio_norm'] = df_mpios['municipio'].apply(norm_muni)
            
            col_pob = next((c for c in df_mpios.columns if c.lower() in ['pob_base', 'poblacion_base', 'poblacion', 'pob_total']), None)
            if col_pob: 
                df_mpios['Poblacion'] = pd.to_numeric(df_mpios[col_pob], errors='coerce').fillna(0)
            else:
                df_mpios['Poblacion'] = 0
                
        except Exception as e:
            df_mpios = None
            st.error(f"Error interno cargando demografía: {e}")
            
        if df_mpios is not None and not df_mpios.empty and 'Poblacion' in df_mpios.columns:
            df_agg = pd.DataFrame()
            col_anio = next((c for c in ['año', 'Año', 'anio', 'Anio', 'year', 'Year'] if c in df_mpios.columns), None)
            anio_mapa = anio_analisis if 'anio_analisis' in locals() else 2025
            
            if col_anio:
                if anio_mapa not in df_mpios[col_anio].unique():
                    anio_mapa = df_mpios[col_anio].max() 
                df_filtro_anio = df_mpios[df_mpios[col_anio] == anio_mapa]
            else:
                df_filtro_anio = df_mpios 
                
            # Lógica de interconexión con el mapa de puntos
            if es_todo_antioquia:
                df_m = df_filtro_anio.copy()
            elif nivel_sel_interno == "Municipal":
                df_m = df_filtro_anio[df_filtro_anio['municipio_norm'] == normalizar_texto(nombre_seleccion)].copy()
            elif nivel_sel_interno == "Departamental":
                df_m = df_filtro_anio[df_filtro_anio['depto_nom'] == nombre_seleccion].copy()
            else:
                # 🚀 EL TRUCO MAESTRO: Usar los municipios que el filtro espacial/semántico ya atrapó
                mpios_cuenca = set()
                if 'df_c' in locals() and not df_c.empty and 'municipio_norm' in df_c.columns:
                    mpios_cuenca.update(df_c['municipio_norm'].dropna().unique())
                if 'df_v' in locals() and not df_v.empty and 'municipio_norm' in df_v.columns:
                    mpios_cuenca.update(df_v['municipio_norm'].dropna().unique())
                    
                if mpios_cuenca:
                    df_m = df_filtro_anio[df_filtro_anio['municipio_norm'].isin(mpios_cuenca)].copy()
                else:
                    df_m = pd.DataFrame()
            
            if not df_m.empty:
                df_agg = df_m.groupby('municipio')['Poblacion'].sum().reset_index()
                df_agg['Poblacion_Proy'] = df_agg['Poblacion'] * 1.15 
                
                if "Caudal" in var_mapa:
                    dot_segura = dotacion if 'dotacion' in locals() else st.session_state.get('td_dotacion', 120.0)
                    df_agg['Valor'] = (df_agg['Poblacion_Proy'] * dot_segura) / 86400
                    fig_tree = px.treemap(df_agg, path=[px.Constant(nombre_seleccion), 'municipio'], values='Valor', color='Valor', color_continuous_scale='Blues', title="Caudal Doméstico Requerido (L/s)")
                else:
                    cob_segura = cobertura_ptar if 'cobertura_ptar' in locals() else 15.0
                    efi_segura = eficiencia_ptar if 'eficiencia_ptar' in locals() else 80.0
                    df_agg['Valor'] = df_agg['Poblacion_Proy'] * 0.050 * (1 - (cob_segura/100 * efi_segura/100))
                    fig_tree = px.treemap(df_agg, path=[px.Constant(nombre_seleccion), 'municipio'], values='Valor', color='Valor', color_continuous_scale='Reds', title="Carga Orgánica DBO (kg/día) aportada por Municipio")
                    
                fig_tree.update_traces(textinfo="label+value")
                st.plotly_chart(fig_tree, width="stretch")
            else:
                st.warning("⚠️ No hay intersección poblacional calculable. (Los registros están vacíos o fuera del alcance).")
        else:
            st.error("❌ Error interno: No se pudo cargar la base de datos demográfica (df_mpios).")

    else:
        st.caption("Mapa analítico multicapa (Densidad, Puntos Individuales y Polígonos WGS84).")
        
        # 🚀 RESTAURACIÓN DEL MAPA DE PUNTOS (Corte Espacial "Point-in-Polygon")
        import geopandas as gpd
        from shapely.geometry import Point
        from sqlalchemy import text
        from modules.db_manager import get_engine
        
        tabla_obj = "public.vw_sihcli_rurh_concesiones" if "Concesión" in var_mapa else "public.vw_sihcli_rurh_vertimientos"
        col_z = 'q_consuntivo_lps' if "Concesión" in var_mapa else 'q_vert_lps'
        col_x = 'lon'
        col_y = 'lat'
        
        # 1. Intentar leer desde PostgreSQL
        df_map = pd.DataFrame()
        try:
            with get_engine().connect() as conn:
                df_map = pd.read_sql(text(f"SELECT * FROM {tabla_obj}"), conn)
        except Exception:
            pass # Si la tabla no existe, seguimos en silencio
            
        # 2. Fallback a la memoria si PostgreSQL falla (Asegura que Vertimientos siga funcionando)
        if df_map.empty:
            if "Concesión" in var_mapa and 'df_c' in locals() and not df_c.empty:
                df_map = df_c.copy()
            elif "Vertimiento" in var_mapa and 'df_v' in locals() and not df_v.empty:
                df_map = df_v.copy()
        
        # Compatibilidad hacia atrás (nombres de columnas antiguos)
        if col_x not in df_map.columns and 'coordenada_x' in df_map.columns:
            col_x, col_y = 'coordenada_x', 'coordenada_y'
        if col_z not in df_map.columns:
            col_z = next((c for c in df_map.columns if str(c).upper() == col_z.upper()), None)
        
        if not df_map.empty and col_x in df_map.columns and col_z in df_map.columns:
            df_map[col_x] = pd.to_numeric(df_map[col_x], errors='coerce')
            df_map[col_y] = pd.to_numeric(df_map[col_y], errors='coerce')
            df_map[col_z] = pd.to_numeric(df_map[col_z], errors='coerce')
            df_map = df_map.dropna(subset=[col_x, col_y, col_z])
            
            # --- INTERCEPTOR Y TRANSFORMADOR MAGNA-SIRGAS ---
            mask_magna = (df_map[col_x].abs() > 10000)
            
            gdf_wgs84 = gpd.GeoDataFrame(df_map[~mask_magna], geometry=gpd.points_from_xy(df_map[~mask_magna][col_x], df_map[~mask_magna][col_y]), crs="EPSG:4326")
            gdf_magna = gpd.GeoDataFrame(df_map[mask_magna], geometry=gpd.points_from_xy(df_map[mask_magna][col_x], df_map[mask_magna][col_y]), crs="EPSG:3116")
            
            # 🚀 FIX: Forzamos la conversión a WGS84 siempre, incluso si está vacío, para unificar etiquetas CRS
            gdf_magna = gdf_magna.to_crs(epsg=4326)
            
            import pandas as pd
            df_unido = pd.concat([gdf_wgs84, gdf_magna], ignore_index=True)
            gdf_puntos_global = gpd.GeoDataFrame(df_unido, geometry='geometry', crs="EPSG:4326")
            
            # --- MAGIA GEOESPACIAL: RECORTAR PUNTOS DENTRO DEL POLÍGONO DE LA ZONA ---
            if 'gdf_zona' in locals() and gdf_zona is not None and not gdf_zona.empty:
                # Nos aseguramos de que el polígono esté en WGS84
                if gdf_zona.crs is None or gdf_zona.crs != "EPSG:4326":
                    gdf_z_4326 = gdf_zona.to_crs(epsg=4326)
                else:
                    gdf_z_4326 = gdf_zona
                
                # Curación topológica preventiva
                gdf_z_4326['geometry'] = gdf_z_4326.geometry.make_valid().buffer(0)
                
                with st.spinner(f"Cruzando {len(gdf_puntos_global)} puntos espaciales contra la geometría de {nombre_seleccion}..."):
                    # El sjoin (Spatial Join) captura solo los puntos que caen dentro del polígono
                    df_plot = gpd.sjoin(gdf_puntos_global, gdf_z_4326, how="inner", predicate="intersects")
            else:
                df_plot = gdf_puntos_global # Si no hay polígono, asume que es el departamento completo
            
            if not df_plot.empty and df_plot[col_z].sum() > 0:
                # Extraemos coordenadas finales para Plotly
                df_plot['lon'] = df_plot.geometry.x
                df_plot['lat'] = df_plot.geometry.y
                
                # Optimización para navegadores
                LIMITE_PUNTOS = 2000
                total_puntos_reales = len(df_plot)
                if total_puntos_reales > LIMITE_PUNTOS:
                    df_plot = df_plot.sample(n=LIMITE_PUNTOS, random_state=42)
                    st.warning(f"🗺️ Optimización Visual Activada: Muestra de {LIMITE_PUNTOS} puntos de {total_puntos_reales}.")

                c_capa1, c_capa2, c_capa3 = st.columns(3)
                mostrar_calor = c_capa1.checkbox("🔥 Mapa de Calor", value=True)
                mostrar_puntos = c_capa2.checkbox("📍 Puntos Individuales", value=True)
                mostrar_poli = c_capa3.checkbox("🗺️ Límite Geográfico", value=True)
                
                mapbox_layers = []
                if mostrar_poli and 'gdf_zona' in locals() and gdf_zona is not None and not gdf_zona.empty:
                    try:
                        import json
                        geojson_poly = json.loads(gdf_z_4326.to_json())
                        mapbox_layers.append({"sourcetype": "geojson", "source": geojson_poly, "type": "fill", "color": "rgba(41, 128, 185, 0.15)"})
                        mapbox_layers.append({"sourcetype": "geojson", "source": geojson_poly, "type": "line", "color": "#2980b9", "line": {"width": 2}})
                    except Exception:
                        pass

                import plotly.graph_objects as go
                fig_dens = go.Figure()

                if mostrar_calor:
                    fig_dens.add_trace(go.Densitymapbox(
                        lat=df_plot['lat'], lon=df_plot['lon'], z=df_plot[col_z],
                        radius=15, colorscale="Viridis", name="Densidad", showscale=True
                    ))

                if mostrar_puntos:
                    col_info = 'uso_principal' if 'uso_principal' in df_plot.columns else ('tipo_vertimiento' if 'tipo_vertimiento' in df_plot.columns else None)
                    if not col_info: col_info = df_plot.columns[0] # Fallback
                    etiquetas = df_plot[col_info].fillna("Desconocido").astype(str) + "<br>Caudal: " + df_plot[col_z].round(2).astype(str) + " L/s"
                    fig_dens.add_trace(go.Scattermapbox(
                        lat=df_plot['lat'], lon=df_plot['lon'], mode='markers',
                        marker=dict(size=8, color='#e74c3c', opacity=0.8),
                        text=etiquetas, hoverinfo="text", name="Registros"
                    ))

                fig_dens.update_layout(
                    mapbox=dict(
                        style="open-street-map",
                        center=dict(lat=df_plot['lat'].mean(), lon=df_plot['lon'].mean()),
                        zoom=9 if total_puntos_reales > 500 else 10.5,
                        layers=mapbox_layers
                    ),
                    margin={"r":0,"t":40,"l":0,"b":0},
                    title=f"Distribución Espacial en {nombre_seleccion}",
                    hovermode="closest"
                )
                st.plotly_chart(fig_dens, width="stretch", config={'scrollZoom': True})
            else:
                st.warning(f"⚠️ No hay registros de concesiones RURH (o cayeron fuera) dentro del polígono de {nombre_seleccion}.")
        else:
            tipo_bd = "Concesiones" if "Concesión" in var_mapa else "Vertimientos"
            st.warning(f"⚠️ La base de datos de {tipo_bd} aún no ha sido inyectada o no tiene coordenadas válidas.")

# ------------------------------------------------------------------------------
# TAB 6: EXPLORADOR SIRENA Y VERTIMIENTOS
# ------------------------------------------------------------------------------
with tab_sirena:
    st.header("📊 Explorador Ambiental Avanzado (Matrices Maestras SIRH / CAR)")
    st.info(f"📍 **Contexto Global Activo:** **{nivel_sel_interno} - {nombre_seleccion}**.")
    c1, c2 = st.columns([2, 1])
    mat = c1.radio("Matriz:", ["💧 Concesiones RURH (Maestra)", "🚱 Vertimientos SIRH (Maestra)"], horizontal=True)
    vig = c2.checkbox("✅ Solo vigentes", value=True)
    if "Concesiones" in mat:
        df_exp = df_c.copy() if ('df_c' in locals() and not df_c.empty) else pd.DataFrame()
        cq = 'caudal_lps'
        og = [c for c in ["autoridad","qa_clase","Sector_Sihcli","uso_detalle","tipo_agua","estado"] if c in df_exp.columns]
    else:
        df_exp = df_v.copy() if ('df_v' in locals() and not df_v.empty) else pd.DataFrame()
        cq = 'caudal_vert_lps'
        og = [c for c in ["autoridad","tipo_vertimiento","estado","qa_clase"] if c in df_exp.columns]
    if not df_exp.empty and vig and 'es_vigente' in df_exp.columns:
        df_exp = df_exp[df_exp['es_vigente'] == True].copy()
    if not df_exp.empty:
        e1, e2 = st.columns([2, 1.5])
        with e1:
            st.subheader(f"Registros Encontrados: {len(df_exp):,}")
            st.dataframe(df_exp.head(1000).astype(str), width="stretch", hide_index=True)
        with e2:
            if cq in df_exp.columns and df_exp[cq].sum() > 0 and og:
                agr = st.selectbox("Agrupar caudal por:", og, index=0)
                da = df_exp.groupby(agr)[cq].sum().reset_index()
                fig_exp = px.pie(da[da[cq] > 0], values=cq, names=agr, hole=0.4, title=f"Total: {da[cq].sum():,.1f} L/s ({da[cq].sum()/1000.0:,.3f} m³/s)")
                fig_exp.update_traces(textposition='inside', textinfo='value+label')
                st.plotly_chart(fig_exp, width="stretch")
    else:
        st.warning("⚠️ No hay registros válidos en la zona seleccionada.")

# ------------------------------------------------------------------------------
# TAB 7: ANÁLISIS SECTORIAL DE EXTERNALIDADES (NIVEL AVANZADO)
# ------------------------------------------------------------------------------
with tab_extern:
    st.header("⚠️ Análisis Sectorial de Externalidades Ambientales")
    st.markdown(f"Evaluación avanzada de Huella de Carbono y Balance de Nutrientes (NPK) en **{nombre_seleccion}**.")
    
    # ==============================================================================
    # 1. ESCUDO DE EXTRACCIÓN Y RE-CÁLCULO (Sincronizado con Aleph y WQ)
    # ==============================================================================
    _pob_u = pob_urbana if 'pob_urbana' in locals() else st.session_state.get('aleph_pob_urbana', 0)
    _pob_r = pob_rural if 'pob_rural' in locals() else st.session_state.get('aleph_pob_rural', 0)
    _cab_bov = cab_bov if 'cab_bov' in locals() else st.session_state.get('ica_bovinos_calc_met', 0)
    _cab_por = cab_por if 'cab_por' in locals() else st.session_state.get('ica_porcinos_calc_met', 0)
    _cab_ave = cab_ave if 'cab_ave' in locals() else st.session_state.get('ica_aves_calc_met', 0)
    _ha_papa = ha_papa if 'ha_papa' in locals() else st.session_state.get('aleph_ha_agricola', 50.0)
    _ha_pastos = ha_pastos if 'ha_pastos' in locals() else st.session_state.get('aleph_ha_pastos', 200.0)
    _vol_suero = vol_suero if 'vol_suero' in locals() else 2000.0

    _cob_ptar = cobertura_ptar if 'cobertura_ptar' in locals() else 15.0
    _efi_ptar = eficiencia_ptar if 'eficiencia_ptar' in locals() else 80.0
    _trat_porc = trat_porc if 'trat_porc' in locals() else 20.0
    _trat_ave = trat_ave if 'trat_ave' in locals() else 75.0
    _f_vert_bov = f_vert_bov if 'f_vert_bov' in locals() else 0.15

    # 🧮 CÁLCULO SINCRONIZADO CON EL MÓDULO WQ
    dbo_domestica = _pob_u * (wq.DBO_HAB_URBANO/1000.0) * (1 - (_cob_ptar/100.0 * _efi_ptar/100.0)) + (_pob_r * (wq.DBO_HAB_RURAL/1000.0))
    dbo_bovinos_ext = _cab_bov * (wq.DBO_VACA_ORDENO/1000.0) * _f_vert_bov
    dbo_porcinos_ext = _cab_por * (wq.DBO_CERDO_CONFINADO/1000.0) * (1 - (_trat_porc/100.0))
    dbo_aves_ext = _cab_ave * 0.015 * (1 - (_trat_ave/100.0))
    dbo_agricola_ext = (_ha_papa + _ha_pastos) * 0.8
    dbo_agroind_ext = _vol_suero * (wq.DBO_SUERO_LACTEO/1000000.0)
    
    # 2. MODELO DE NUTRIENTES (Nitrógeno, Fósforo, Potasio)
    # Factores de excreción y escorrentía aproximados (kg/día)
    n_dom = _pob_u * 0.012 * (1 - (_cob_ptar/100.0 * 0.3)) + (_pob_r * 0.012)
    p_dom = _pob_u * 0.003 * (1 - (_cob_ptar/100.0 * 0.2)) + (_pob_r * 0.003)
    k_dom = _pob_u * 0.005 + (_pob_r * 0.005)
    
    n_bov = _cab_bov * 0.15 * 0.2 # Solo el 20% llega a cuerpos de agua (escorrentía)
    p_bov = _cab_bov * 0.04 * 0.2
    k_bov = _cab_bov * 0.12 * 0.2
    
    n_porc = _cab_por * 0.08 * (1 - (_trat_porc/100.0 * 0.5))
    p_porc = _cab_por * 0.02 * (1 - (_trat_porc/100.0 * 0.4))
    k_porc = _cab_por * 0.05 * (1 - (_trat_porc/100.0 * 0.2))

    n_aves = _cab_ave * 0.0015 * (1 - (_trat_ave/100.0 * 0.6))
    p_aves = _cab_ave * 0.0005 * (1 - (_trat_ave/100.0 * 0.6))
    k_aves = _cab_ave * 0.0006 * (1 - (_trat_ave/100.0 * 0.6))    
    
    n_agr = (_ha_papa * 1.5) + (_ha_pastos * 0.5)
    p_agr = (_ha_papa * 0.3) + (_ha_pastos * 0.1)
    k_agr = (_ha_papa * 1.2) + (_ha_pastos * 0.4)

    col_ext1, col_ext2 = st.columns([1, 1.2])
    
    with col_ext1:
        st.subheader("Huella de Carbono (Gases Efecto Invernadero)")
        st.caption("Conversión de Metano (CH4) y Óxido Nitroso (N2O) a Toneladas de CO2 equivalente (tCO2e/año).")
        
        # Factores IPCC: CH4 a CO2e (x 28), N2O a CO2e (x 265)
        # Doméstico: Principalmente CH4 de fosas sépticas y PTAR sin captura.
        co2e_dom = (dbo_domestica * 0.25 * 28 * 365) / 1000 
        # Bovinos: Fermentación entérica (muy alta) + estiércol
        co2e_bov = (_cab_bov * 0.16 * 28 * 365) / 1000 # ~60kg CH4/vaca/año
        # Porcinos: Manejo de estiércol (Lagunas anaerobias generan mucho CH4)
        co2e_porc = (dbo_porcinos_ext * 0.25 * 28 * 365) / 1000
        # Aves: Manejo de Gallinaza (Compost)
        co2e_aves = (dbo_aves_ext * 0.25 * 28 * 365) / 1000
        
        # Agrícola: Emisiones de N2O por fertilización nitrogenada
        co2e_agr = (n_agr * 0.01 * 265 * 365) / 1000 
        
        df_co2e = pd.DataFrame({
        "Sector": ["Saneamiento Doméstico", "Ganadería Bovina", "Porcicultura", "Avicultura", "Agricultura"],
        "tCO2e_año": [co2e_dom, co2e_bov, co2e_porc, co2e_aves, co2e_agr]
        })
        
        st.metric("Emisiones Totales del Territorio", f"{df_co2e['tCO2e_año'].sum():,.0f} Ton CO2e/año", help="Toneladas de Dióxido de Carbono equivalente al año.")
        
        fig_co2 = px.pie(df_co2e, values="tCO2e_año", names="Sector", hole=0.4, title="Distribución de la Huella de Carbono")
        fig_co2.update_traces(textposition='inside', textinfo='percent+label')
        st.plotly_chart(fig_co2, width="stretch")
        
    with col_ext2:
        st.subheader("Balance de Nutrientes (Eutrofización)")
        st.caption("Cargas diarias de N-P-K aportadas por cada sector a la cuenca.") 
        
        df_nutrientes = pd.DataFrame([
            {"Sector": "Doméstico", "Nutriente": "Nitrógeno (N)", "Carga_kg_dia": n_dom},
            {"Sector": "Doméstico", "Nutriente": "Fósforo (P)", "Carga_kg_dia": p_dom},
            {"Sector": "Doméstico", "Nutriente": "Potasio (K)", "Carga_kg_dia": k_dom},
            {"Sector": "Bovinos", "Nutriente": "Nitrógeno (N)", "Carga_kg_dia": n_bov},
            {"Sector": "Bovinos", "Nutriente": "Fósforo (P)", "Carga_kg_dia": p_bov},
            {"Sector": "Bovinos", "Nutriente": "Potasio (K)", "Carga_kg_dia": k_bov},
            {"Sector": "Porcinos", "Nutriente": "Nitrógeno (N)", "Carga_kg_dia": n_porc},
            {"Sector": "Porcinos", "Nutriente": "Fósforo (P)", "Carga_kg_dia": p_porc},
            {"Sector": "Porcinos", "Nutriente": "Potasio (K)", "Carga_kg_dia": k_porc},
            {"Sector": "Agrícola", "Nutriente": "Nitrógeno (N)", "Carga_kg_dia": n_agr},
            {"Sector": "Agrícola", "Nutriente": "Fósforo (P)", "Carga_kg_dia": p_agr},
            {"Sector": "Agrícola", "Nutriente": "Potasio (K)", "Carga_kg_dia": k_agr},
            {"Sector": "Avicultura", "Nutriente": "Nitrógeno (N)", "Carga_kg_dia": n_aves},
            {"Sector": "Avicultura", "Nutriente": "Fósforo (P)", "Carga_kg_dia": p_aves},
            {"Sector": "Avicultura", "Nutriente": "Potasio (K)", "Carga_kg_dia": k_aves}
        ])
    
        n_total = n_dom + n_bov + n_porc + n_aves + n_agr
        if n_total > 1000:
            st.error(f"🔴 **Riesgo Severo de Eutrofización:** Carga de Nitrógeno crítica ({n_total:,.0f} kg/día). Alta probabilidad de blooms algales e hipoxia en el cuerpo receptor.")
        elif n_total > 300:
            st.warning(f"⚠️ **Riesgo Moderado:** Carga de Nitrógeno de {n_total:,.0f} kg/día. Se requiere monitoreo de calidad del agua.")
        else:
            st.success(f"✅ **Carga Estable:** El aporte de nutrientes ({n_total:,.0f} kg N/día) está dentro de límites asimilables.")

    st.divider()
    st.subheader("📋 Consolidado de Externalidades")
    
    col_t1, col_t2 = st.columns([2, 1])
    with col_t1:
        # Pivot table para una visualización elegante
        df_pivot = df_nutrientes.pivot(index='Sector', columns='Nutriente', values='Carga_kg_dia').reset_index()
        df_pivot = pd.merge(df_pivot, df_co2e, on='Sector', how='left')
        df_pivot.rename(columns={'tCO2e_año': 'Huella_Carbono (tCO2e/año)'}, inplace=True)
        df_pivot.fillna(0, inplace=True)
        
        # 🛡️ ESCUDO DE TABLA 3
        df_view_pivot = df_pivot.head(1000) if len(df_pivot) > 1000 else df_pivot
        
        st.dataframe(df_view_pivot.style.format({
            "Nitrógeno (N)": "{:,.1f}", "Fósforo (P)": "{:,.1f}", "Potasio (K)": "{:,.1f}", "Huella_Carbono (tCO2e/año)": "{:,.0f}"
        }), width="stretch")
        
    with col_t2:
        csv_ext = df_pivot.to_csv(index=False).encode('utf-8')
        st.download_button("📥 Descargar Reporte de Externalidades (CSV)", data=csv_ext, file_name=f"Externalidades_NPK_CO2_{nombre_seleccion}.csv", mime='text/csv')

# ------------------------------------------------------------------------------
# TAB 9: ECONOMÍA CIRCULAR (VALORIZACIÓN DE LACTOSUERO)
# ------------------------------------------------------------------------------
with tab_lactosuero:
    st.header("🥛 Economía Circular: Valorización Industrial de Lactosueros")
    st.markdown(f"Evaluación del potencial tecnológico y mitigación ambiental para la cuenca lechera de **{nombre_seleccion}**.")
    
    # Extraer específicamente las vacas en edad de producción del censo ICA
    vacas_adultas = 0
    _mpios_activos = mpios_activos if 'mpios_activos' in locals() else []
    if 'df_bovinos' in locals() and df_bovinos is not None and not df_bovinos.empty and 'HEMBRAS>3AÑOS' in df_bovinos.columns:
        vacas_adultas = int(df_bovinos[df_bovinos['MUNICIPIO_NORM'].isin(_mpios_activos)]['HEMBRAS>3AÑOS'].sum())
    if vacas_adultas == 0: vacas_adultas = int(_cab_bov * 0.45) # Estimado si no hay datos
    
    col_l1, col_l2 = st.columns([1, 1.3])
    with col_l1:
        st.subheader("⚙️ Parámetros de la Industria Quesera")
        vacas_ordeno = st.number_input("Vacas en Ordeño (Hembras > 3 años - ICA):", min_value=0, value=int(vacas_adultas * 0.6), step=100, help="Asume un 60% de hembras adultas en lactancia activa.")
        litros_vaca = st.slider("Producción Media (L/vaca/día):", 5.0, 30.0, 12.0, step=0.5)
        pct_queso = st.slider("% de Leche destinada a Quesería Local:", 0.0, 100.0, 30.0, step=1.0)
        
        leche_total = vacas_ordeno * litros_vaca
        leche_queso = leche_total * (pct_queso / 100.0)
        # La regla de oro: 100L leche -> 10kg queso + 90L suero
        suero_generado = leche_queso * 0.90 
        
        st.markdown("---")
        st.metric("🥛 Leche Acopiada Estimada", f"{leche_total:,.0f} L/día")
        st.metric("🧀 Leche hacia Queserías", f"{leche_queso:,.0f} L/día")
        st.metric("⚠️ Lactosuero Generado", f"{suero_generado:,.0f} L/día", delta="Residuo Altamente Contaminante", delta_color="inverse")
        
        df_suero = pd.DataFrame({
            "Destino": ["Queso (Producto Útil)", "Lactosuero (Residuo/Subproducto)"],
            "Volumen (L/día)": [leche_queso * 0.10, suero_generado]
        })
        fig_suero = px.pie(df_suero, values="Volumen (L/día)", names="Destino", hole=0.5, color_discrete_sequence=["#f1c40f", "#e67e22"])
        fig_suero.update_traces(textposition='inside', textinfo='percent+label')
        st.plotly_chart(fig_suero, width="stretch")

    with col_l2:
        st.subheader("🔄 Potencial Tecnológico (Transformación a WPC)")
        st.info("El suero contiene proteínas y lactosa de altísimo valor. Mediante plantas de **Ultrafiltración (UF)** y secado, se obtiene Proteína de Suero Concentrada (WPC) comercial.")
        
        # Rendimiento tecnológico: 1000 L de suero generan aprox. 6.5 a 7 kg de WPC al 80%
        kg_proteina = (suero_generado / 1000.0) * 6.8 
        precio_kg_wpc = 8.5 # Precio internacional USD/kg aprox
        ingresos_anuales = (kg_proteina * precio_kg_wpc) * 365
        
        # Impacto Ambiental Evitado (Sincronizado con Módulo WQ)
        dbo_suero_evitada = suero_generado * (wq.DBO_SUERO_LACTEO/1000000.0) # kg/día
        
        c_res1, c_res2 = st.columns(2)
        c_res1.metric("Proteína Extraíble (WPC 80%)", f"{kg_proteina:,.1f} kg/día")
        c_res2.metric("Nuevos Ingresos Potenciales", f"${ingresos_anuales:,.0f} USD/año")
        
        st.success(f"🌱 **Impacto Hídrico Evitado:** Si este suero se procesa en lugar de arrojarse al campo o alcantarillado, el territorio evita la contaminación equivalente a **{dbo_suero_evitada:,.0f} kg de DBO/día**. ¡Esto equivale a las aguas residuales de una ciudad de {(dbo_suero_evitada/(wq.DBO_HAB_URBANO/1000.0)):,.0f} habitantes!")
        
        # Integración con el Aleph: Sincroniza el dato si quieren usarlo en la pestaña de inventario
        if st.button("🔌 Sincronizar suero con el Inventario General (Aleph)"):
            st.session_state['aleph_vol_suero'] = float(suero_generado)
            st.toast("✅ ¡Volumen de suero inyectado en la memoria global de Sihcli-Poter!")

# =========================================================================
# 5. VIAJE AL SUBSUELO: CALIDAD DEL AGUA SUBTERRÁNEA (LIXIVIACIÓN)
# =========================================================================
st.markdown("---")
with st.expander(f"⏬ 5. Vulnerabilidad y Calidad del Acuífero en {nombre_seleccion}", expanded=False):
    st.info("Simula el viaje de la contaminación difusa que escapa de la escorrentía superficial, se infiltra a través del perfil del suelo y llega al nivel freático, afectando eventualmente los nacimientos y el caudal base del río.")

with st.expander("🪨 Filtro del Suelo y Termodinámica de Recarga", expanded=True):
    cg1, cg2, cg3 = st.columns(3)
    
    with cg1:
        st.markdown("##### 🌧️ Recarga Hídrica (El Vehículo)")
        
        # 1. Recuperar datos del Aleph (Mapas Avanzados) o usar default regional
        recarga_mm_default = 350.0 
        if 'aleph_recarga_mm' in st.session_state:
            recarga_mm_default = float(st.session_state['aleph_recarga_mm'])
            
        recarga_anual_mm = st.number_input(
            "Recarga Real (mm/año):", 
            min_value=10.0, max_value=5000.0, value=recarga_mm_default, step=50.0,
            help="Lámina de agua que logra infiltrarse hasta el acuífero."
        )
        
        # 2. Calcular Área Aferente con Geometría Espacial Pura (A prueba de balas)
        if 'gdf_zona' in locals() and gdf_zona is not None and not gdf_zona.empty:
            area_km2 = gdf_zona.to_crs(epsg=3116).area.sum() / 1_000_000.0 # Metros cuadrados a km²
        else:
            area_km2 = 100.0 # Default
            
        st.caption(f"Área aferente de recarga (Cálculo Espacial): **{area_km2:,.1f} km²**")
        volumen_recarga_m3 = recarga_anual_mm * area_km2 * 1000.0
        st.metric("Volumen de Infiltración Anual", f"{volumen_recarga_m3:,.0f} m³")

    with cg2:
        st.markdown("##### 💩 Fracción de Lixiviación")
        factor_lixiviacion = st.slider(
            "% de Carga que llega al Acuífero:", 
            min_value=0.0, max_value=50.0, value=15.0, step=1.0,
            help="El suelo actúa como filtro natural. Arcillas retienen más, suelos arenosos y kársticos dejan pasar más contaminantes."
        ) / 100.0
        
        # 3. Recálculo Seguro de la Carga Difusa
        if 'carga_difusa_total_kg' in locals():
            carga_difusa_dia = carga_difusa_total_kg
        else:
            carga_difusa_dia = dbo_domestica + dbo_bovinos_ext + dbo_porcinos_ext + dbo_aves_ext
            
        carga_difusa_anual_kg = carga_difusa_dia * 365.0
        masa_lixiviada_kg = carga_difusa_anual_kg * factor_lixiviacion
        
        st.metric(
            "Masa Contaminante Infiltrada", 
            f"{masa_lixiviada_kg:,.0f} kg/año", 
            f"Filtro retuvo {(carga_difusa_anual_kg - masa_lixiviada_kg):,.0f} kg", 
            delta_color="normal"
        )

    with cg3:
        st.markdown("##### 🧪 Concentración Freática")
        
        # 4. Mezcla Subterránea: C = Masa / Volumen
        # Convertimos: (kg * 1,000,000 mg/kg) / (m3 * 1000 L/m3) = mg/L
        if volumen_recarga_m3 > 0:
            concentracion_acuifero = (masa_lixiviada_kg * 1000.0) / volumen_recarga_m3
        else:
            concentracion_acuifero = 0.0
            
        # Alertas de Calidad
        if concentracion_acuifero < 3.0:
            estado_pozos = "✅ Seguro / Base Limpia"
            color_alerta = "normal"
        elif concentracion_acuifero < 10.0:
            estado_pozos = "⚠️ Riesgo Moderado"
            color_alerta = "off"
        else:
            estado_pozos = "🚨 Acuífero Contaminado"
            color_alerta = "inverse"
            
        st.metric(
            "Impacto en Pozos/Nacimientos", 
            f"{concentracion_acuifero:.2f} mg/L", 
            estado_pozos, 
            delta_color=color_alerta
        )
        st.caption("Esta concentración es la que emergerá como **Caudal Base** en las épocas de estiaje, afectando el río de forma retardada.")
