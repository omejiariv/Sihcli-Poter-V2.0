import streamlit as st
import pyeto
import plotly.graph_objects as go
import plotly.express as px
import pandas as pd
import numpy as np
import os
import sys

# -----------------------------------------
# Configuración de Página y Modo Independiente (?modo=solo)
# -----------------------------------------
st.set_page_config(
    page_title="Evaporación de Embalses",
    page_icon="💧",
    layout="wide",
    initial_sidebar_state="collapsed"  # Arranca limpio; el usuario abre el panel si usa el Simulador
)

# Detecta si se abrió con ?modo=solo (se mantiene activo al interactuar con sliders y pestañas)
MODO_SOLO = str(st.query_params.get("modo", "")).lower().strip() == "solo"

# True: oculta el selector de páginas SIEMPRE en Evaporación (incluso sin ?modo=solo)
# False: muestra tu menú de páginas solo en acceso normal y lo oculta al compartir ?modo=solo
OCULTAR_MENU_SIEMPRE = True

# En esta página se retiran 👁️ El Aleph (Selector Universal) y encender_gemelo_digital()
if MODO_SOLO or OCULTAR_MENU_SIEMPRE:
    st.markdown("""
    <style>
        /* Oculta selector nativo de páginas */
        [data-testid="stSidebarNav"],
        [data-testid="stSidebarNavSeparator"] {
            display: none !important;
        }

        /* Oculta SOLO los controles de la derecha (Deploy, Share, GitHub, menú ⋮) y el footer nativo */
        [data-testid="stToolbarActions"],
        [data-testid="stDeployButton"],
        [data-testid="stAppDeployButton"],
        .stAppDeployButton,
        #MainMenu,
        [data-testid="stMainMenu"],
        [data-testid="stDecoration"],
        footer {
            display: none !important;
            visibility: hidden !important;
        }

        /* Garantiza visibilidad del botón para abrir/cerrar el sidebar */
        [data-testid="stExpandSidebarButton"],
        [data-testid="collapsedControl"],
        [data-testid="stSidebarCollapseButton"] {
            display: flex !important;
            visibility: visible !important;
            opacity: 1 !important;
        }

        /* Mantiene limpio el encabezado superior */
        [data-testid="stHeader"] {
            background: rgba(0, 0, 0, 0) !important;
        }
    </style>
    """, unsafe_allow_html=True)
else:
    try:
        from modules import selectors
    except ImportError:
        sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
        from modules import selectors

    selectors.renderizar_menu_navegacion("Evaporación")

# -----------------------------------------
# Estilos CSS Ejecutivos (Piloto Piedras Blancas)
# -----------------------------------------
st.markdown("""
<style>
    .exec-card {
        background: linear-gradient(145deg, #0f172a, #1e293b);
        color: #f8fafc;
        padding: 18px 20px;
        border-radius: 12px;
        border: 1px solid rgba(148, 163, 184, 0.22);
        margin-bottom: 12px;
        box-shadow: 0 10px 25px -5px rgba(0, 0, 0, 0.25);
    }
    .exec-card h4 { color: #ffffff !important; margin-top: 0; margin-bottom: 6px; font-size: 1.05rem; }
    .exec-card p { color: #cbd5e1; font-size: 0.88rem; margin-bottom: 0; line-height: 1.45; }
    .border-sky { border-left: 5px solid #38bdf8 !important; }
    .border-amber { border-left: 5px solid #f59e0b !important; }
    .border-rose { border-left: 5px solid #f43f5e !important; }
    .border-emerald { border-left: 5px solid #10b981 !important; }
    .border-purple { border-left: 5px solid #a855f7 !important; }
    .formula-box { background-color: #020617; color: #38bdf8; font-family: monospace; padding: 10px; border-radius: 8px; text-align: center; border: 1px solid #1e293b; margin-top: 8px; font-size: 0.86rem; }
    .badge-exec { display: inline-block; padding: 4px 12px; border-radius: 999px; background: rgba(245, 158, 11, 0.15); border: 1px solid rgba(245, 158, 11, 0.45); color: #d97706; font-weight: 700; font-size: 0.78rem; letter-spacing: 0.04em; }
</style>
""", unsafe_allow_html=True)

# -----------------------------------------
# Motor de Datos: Carga desde Supabase (CSV Oficial)
# -----------------------------------------
@st.cache_data
def cargar_datos_embalses():
    import pandas as pd
    try:
        # 🚀 Asegúrate de usar el enlace al nuevo archivo CSV
        url_csv = "https://ldunpssoxvifemoyeuac.supabase.co/storage/v1/object/public/sihcli_maestros/Area_Volumen_Embalses_Antioquia.csv"
        df = pd.read_csv(url_csv, sep=None, engine='python', encoding='utf-8-sig')
        
        # 🚀 FIX: Limpieza dinámica de TODAS las columnas numéricas que tengan comas
        # Excluimos columnas que sabemos que son de texto
        cols_texto = ['Embalse', 'Lugar de Captación', 'Notas / Estado', 'Notas Técnicas / Afluentes Principales']
        
        for col in df.columns:
            if col not in cols_texto:
                # Reemplazamos las comas por puntos y forzamos a numérico
                df[col] = df[col].astype(str).str.replace(',', '.', regex=False)
                df[col] = pd.to_numeric(df[col], errors='coerce')
                
        return df
    except Exception as e:
        st.error(f"Error crítico cargando la base de datos CSV de embalses: {e}")
        return pd.DataFrame()

df_embalses = cargar_datos_embalses()

# Mapeo de Latitudes y Longitudes de alta precisión (Centro del espejo de agua)
coords_embalses = {
    "Guatapé (El Peñol)": (6.2385, -75.1632),
    "Hidroituango": (7.1344, -75.6620),
    "Jaguas": (6.3685, -75.0135),
    "La Fe": (6.1035, -75.4982),
    "Piedras Blancas": (6.2922, -75.5018),
    "Playas": (6.2975, -74.9380),
    "Porce II": (6.7720, -75.1480),
    "Porce III": (6.9425, -75.1385),
    "Riogrande II": (6.5160, -75.4835),
    "San Carlos": (6.2235, -74.8640),
    "San Carlos (Punchiná)": (6.2235, -74.8640),
    "Chingaza": (4.5380, -73.7420)
}

# -----------------------------------------
# Interfaz Principal
# -----------------------------------------
st.markdown("""
<div style="display: flex; align-items: center; gap: 16px; margin-bottom: 6px; flex-wrap: wrap;">
    <img src="https://ldunpssoxvifemoyeuac.supabase.co/storage/v1/object/public/imagenes/CuencaVerdeLogo_V1.JPG"
         alt="Corporación CuencaVerde"
         style="height: 54px; width: auto; object-fit: contain; background: #ffffff; padding: 4px 8px; border-radius: 8px;">
    <h1 style="margin: 0; padding: 0; font-size: 2.25rem; font-weight: 700; line-height: 1.2;">
        Dinámicas de Evaporación en Cuerpos de Agua Libre
    </h1>
</div>
""", unsafe_allow_html=True)
st.markdown("Plataforma interactiva para el análisis hidrológico, evaluación de impactos climáticos, restricciones operativas y simulación termodinámica en la red de embalses de Antioquia.")

st.markdown("""
<div style="display: inline-block; margin-top: -6px; margin-bottom: 12px; padding: 5px 12px;
            background: rgba(2, 132, 199, 0.08); border-left: 3px solid #0284c7;
            border-radius: 6px; font-size: 0.86rem; color: #334155;">
    💡 <b>¿Primera vez aquí?</b> Revisa la pestaña <b>📖 Guía de Uso</b> (al final de la barra superior) para recorrer paso a paso cada módulo y el panel lateral (<code>&gt;&gt;</code>).
</div>
""", unsafe_allow_html=True)

tab_epm, tab1, tab2, tab3, tab4, tab5, tab6, tab7, tab_guia = st.tabs([
    "🔥 Presentación EPM: Gestión del Calor",
    "📚 Marco Operativo y Climático", 
    "🛡️ Tecnologías de Mitigación", 
    "📊 Base de Datos Maestra",
    "🧮 Simulador Interactivo",
    "📡 Telemetría XM",
    "🗺️ Explorador Satelital",
    "🚨 Caso Estudio: Piedras Blancas",
    "📖 Guía de Uso"
])

# -----------------------------------------
# PESTAÑA EJECUTIVA EPM: GESTIÓN DEL CALOR EN LA SEGURIDAD HÍDRICA (10 MIN)
# -----------------------------------------
with tab_epm:
    def _penman_libre_exacto(alt, lat_deg, dia, tmax, tmin, rh, u2, rs_mj, albedo=0.08):
        # Penman / Shuttleworth (1993) para lámina de agua libre con Rnl exacto en Kelvin
        lat_r = pyeto.deg2rad(lat_deg)
        t_med = (tmax + tmin) / 2.0
        p_atm = pyeto.atm_pressure(alt)
        gam = pyeto.psy_const(p_atm)
        delt = pyeto.delta_svp(t_med)
        es_x = pyeto.svp_from_t(tmax)
        es_n = pyeto.svp_from_t(tmin)
        es_v = (es_x + es_n) / 2.0
        ea_v = pyeto.avp_from_rhmean(es_n, es_x, rh)
        vpd_v = max(0.0, es_v - ea_v)
        rns_v = pyeto.net_in_sol_rad(rs_mj, albedo=albedo)
        sdec = pyeto.sol_dec(dia)
        sha_v = pyeto.sunset_hour_angle(lat_r, sdec)
        ird_v = pyeto.inv_rel_dist_earth_sun(dia)
        ra_v = pyeto.et_rad(lat_r, sdec, sha_v, ird_v)
        rso_v = pyeto.cs_rad(alt, ra_v)
        rnl_v = pyeto.net_out_lw_rad(tmin + 273.16, tmax + 273.16, rs_mj, rso_v, ea_v)
        rn_v = rns_v - rnl_v
        t_rad = (0.408 * delt * rn_v) / (delt + gam)
        ea_aer = 2.626 * (1.0 + 0.536 * u2) * vpd_v
        t_aer = (gam * ea_aer) / (delt + gam)
        return max(0.0, t_rad + t_aer), max(0.0, t_rad), max(0.0, t_aer)

    _URL_LOGOS_EPM = "https://ldunpssoxvifemoyeuac.supabase.co/storage/v1/object/public/imagenes"
    _ce1, _ce2 = st.columns([1.4, 1.6])
    with _ce1:
        st.markdown(f'''
        <div style="display: inline-flex; align-items: center; gap: 16px; background: rgba(255,255,255,0.96); padding: 8px 18px; border-radius: 12px; box-shadow: 0 4px 12px rgba(0,0,0,0.12); border: 1px solid #e2e8f0;">
            <img src="{_URL_LOGOS_EPM}/CuencaVerdeLogo_V1.JPG" alt="CuencaVerde" style="height: 40px; width: auto; object-fit: contain;">
            <div style="height: 24px; width: 1px; background-color: #cbd5e1;"></div>
            <img src="{_URL_LOGOS_EPM}/logo_epm.png" alt="EPM" style="height: 34px; width: auto; object-fit: contain;">
            <div style="height: 24px; width: 1px; background-color: #cbd5e1;"></div>
            <img src="{_URL_LOGOS_EPM}/logo_distritoMedellin.png" alt="Alcaldía de Medellín" style="height: 40px; width: auto; object-fit: contain;">
        </div>
        ''', unsafe_allow_html=True)
    with _ce2:
        st.markdown('''
        <div style="text-align: right; padding-top: 12px;">
            <span class="badge-exec">🔥 PRESENTACIÓN EJECUTIVA EPM • SEGURIDAD HÍDRICA Y GESTIÓN DEL CALOR • DICIEMBRE 2026</span>
        </div>
        ''', unsafe_allow_html=True)

    st.markdown('''
    <div class="exec-card border-amber" style="margin-top: 10px;">
        <h4 style="font-size: 1.25rem; margin-bottom: 6px;">☀️ La Seguridad Hídrica hoy no es solo almacenar lluvia: es <u>Gestionar el Calor</u></h4>
        <p style="font-size: 0.96rem;">
            Durante décadas gestionamos el agua como un reto de almacenamiento. En un clima más cálido, el enemigo silencioso es la <b>sed atmosférica</b> (radiación solar + viento + déficit de presión de vapor):
            de cada <b>100 litros de lluvia</b> que caen en nuestras cuencas, el calor se lleva entre <b>55 y 60 litros</b> antes de que lleguen al río, y en los embalses a cielo abierto puede evaporar <b>más del 100 % de la lluvia directa</b> durante El Niño.
        </p>
    </div>
    ''', unsafe_allow_html=True)

    _p1, _p2, _p3, _p4 = st.columns([1.25, 1.15, 1.35, 1.15])
    with _p1:
        _esc_epm = st.selectbox(
            "🌦️ Escenario Hidroclimático:",
            ["🔥 El Niño (Estiaje Crítico)", "🌤️ Año Normal (Línea Base)", "🌋 El Niño Severo + CC 2050"],
            index=0,
            key="epm_esc"
        )
    with _p2:
        _cob_epm = st.slider("🛡️ Cobertura Espejo Embalse (%):", 10, 80, 40, 5, key="epm_cob")
    with _p3:
        _tec_epm = st.selectbox(
            "⚙️ Tecnología de Blindaje:",
            [
                "⭐ Piloto Híbrido (FPV + HexaCovers · 75%)",
                "⬡ Módulos Hexagonales / Esferas (85%)",
                "☀️ 100% Solares Flotantes FPV (60%)"
            ],
            index=0,
            key="epm_tec"
        )
    with _p4:
        _sbn_epm = st.slider(
            "🌲 Restauración SbN en Cuenca (%):", 0, 40, 25, 5, key="epm_sbn",
            help="Efecto de cobertura boscosa, restauración riparia y sombreo térmico sobre la infiltración y recarga subterránea."
        )

    if "Híbrido" in _tec_epm:
        _ef_local, _capex_ha_usd, _frac_fpv = 0.75, 0.356, 0.50
    elif "Hexagonales" in _tec_epm:
        _ef_local, _capex_ha_usd, _frac_fpv = 0.85, 0.190, 0.00
    else:
        _ef_local, _capex_ha_usd, _frac_fpv = 0.60, 0.562, 1.00
    _red_global_epm = (_cob_epm / 100.0) * _ef_local

    if "Severo" in _esc_epm:
        _dt_x, _dt_n, _drh, _du, _drs, _f_lluvia, _precio_kwh_epm = 3.5, 1.5, -14.0, 0.6, 3.2, 0.62, 950.0
    elif "El Niño" in _esc_epm:
        _dt_x, _dt_n, _drh, _du, _drs, _f_lluvia, _precio_kwh_epm = 2.0, 0.5, -10.0, 0.4, 2.5, 0.70, 850.0
    else:
        _dt_x, _dt_n, _drh, _du, _drs, _f_lluvia, _precio_kwh_epm = 0.0, 0.0, 0.0, 0.0, 0.0, 1.00, 380.0

    _CATALOGO_EPM = [
        ("Piedras Blancas",    2350, 6.29,   20.0,    0.50, 1950, 19.5, 10.5, 80, 2.0, 16.0, "Acueducto", "🔴 AISLADO (sin red)", 0.00, 0.00, "Acueducto exclusivo"),
        ("La Fe",              2155, 6.10,  145.0,   11.10, 2100, 21.0, 11.5, 78, 2.0, 16.5, "Acueducto", "🟢 Interconectado",    0.00, 0.00, "Acueducto Sur/Centro"),
        ("Riogrande II",       2270, 6.52, 1100.0,  138.80, 2050, 20.5, 11.0, 78, 2.2, 17.0, "Mixto",     "🟢 Interconectado",    2.15, 3.48, "Tasajera + Porce II + III"),
        ("Guatapé (El Peñol)", 1887, 6.24, 6340.0, 1071.00, 2600, 22.5, 13.0, 76, 2.4, 17.5, "Energía",   "⚡ SIN Antioquia",     1.85, 3.65, "Guatapé + Playas + San Carlos"),
        ("Hidroituango",        420, 7.13, 3800.0, 1400.00, 2200, 31.5, 21.0, 72, 3.2, 19.5, "Energía",   "⚡ SIN Nacional",      0.42, 0.42, "Casa Máquinas Ituango"),
    ]

    _rows_epm = []
    for _nom, _alt, _lat, _area, _volu, _pb, _tx, _tn, _rh, _u2, _rs, _uso, _red, _fcd, _fcc, _cad in _CATALOGO_EPM:
        _ed, _tr, _ta = _penman_libre_exacto(
            _alt, _lat, 45, _tx + _dt_x, _tn + _dt_n, max(35.0, _rh + _drh), _u2 + _du, _rs + _drs
        )
        _e_anual = _ed * 365.0
        _p_esc = _pb * _f_lluvia
        _pct_evap_sin = (_e_anual / _p_esc) * 100.0
        _pct_evap_con = _pct_evap_sin * (1.0 - _red_global_epm)
        _pct_lluvia_salvada = _pct_evap_sin - _pct_evap_con
        _v_evap_anual_m3 = _e_anual * _area * 10.0
        _v_evap_90d_m3 = _ed * 90.0 * _area * 10.0
        _pct_volu_90d = (_v_evap_90d_m3 / (_volu * 1e6)) * 100.0 if _volu > 0 else 0.0
        _v_salv_anual_m3 = _v_evap_anual_m3 * _red_global_epm
        _v_salv_90d_m3 = _v_evap_90d_m3 * _red_global_epm
        _f_ener = 0.65 if _uso == "Mixto" else (1.0 if _uso == "Energía" else 0.0)
        _gwh_dir = (_v_salv_anual_m3 * _f_ener * _fcd) / 1e6
        _gwh_casc = (_v_salv_anual_m3 * _f_ener * _fcc) / 1e6
        _area_cub_ha = _area * (_cob_epm / 100.0)
        _mwp_fpv = _area_cub_ha * _frac_fpv * 0.85
        _gwh_fpv = _mwp_fpv * 1.45 * 1.10
        _capex_musd = _area_cub_ha * _capex_ha_usd
        _rows_epm.append({
            "Embalse": _nom, "Area_ha": _area, "VolUtil_Mm3": _volu, "Red": _red, "Uso": _uso,
            "E_mm_d": _ed, "E_mm_a": _e_anual, "P_mm_a": _p_esc,
            "Pct_Evap_Sin": _pct_evap_sin, "Pct_Evap_Con": _pct_evap_con,
            "Pct_Lluvia_Salvada": _pct_lluvia_salvada,
            "V_Evap_Anual_Mm3": _v_evap_anual_m3 / 1e6, "V_Salv_Anual_m3": _v_salv_anual_m3,
            "V_Evap_90d_m3": _v_evap_90d_m3, "V_Salv_90d_m3": _v_salv_90d_m3,
            "Pct_VolUtil_90d": _pct_volu_90d,
            "GWh_Dir": _gwh_dir, "GWh_Casc": _gwh_casc, "GWh_FPV": _gwh_fpv,
            "MWp_FPV": _mwp_fpv, "CAPEX_MUSD": _capex_musd, "Cadena": _cad,
            "FC_Dir": _fcd, "FC_Casc": _fcc
        })
    _df_epm = pd.DataFrame(_rows_epm)
    _pb = _df_epm[_df_epm["Embalse"] == "Piedras Blancas"].iloc[0]

    # Clima y precipitación base (P_mm_a, tmax, tmin, rh, u2, rs) para embalses adicionales de Antioquia
    _CLIMA_EXTRA_EPM = {
        "Jaguas":                (2900.0, 25.0, 15.5, 78.0, 2.2, 17.5),
        "Playas":                (3200.0, 25.5, 16.0, 78.0, 2.2, 17.5),
        "Porce II":              (2300.0, 27.5, 18.0, 74.0, 2.6, 18.5),
        "Porce III":             (2400.0, 29.5, 19.5, 73.0, 3.0, 19.0),
        "San Carlos":            (3300.0, 26.5, 17.0, 76.0, 2.4, 18.0),
        "San Carlos (Punchiná)": (3300.0, 26.5, 17.0, 76.0, 2.4, 18.0),
    }

    _sb_sel = st.session_state.get("sb_embalse_sel", "Piedras Blancas")
    _df_esp_plot = _df_epm.copy()

    if _sb_sel in _df_epm["Embalse"].values:
        _foco_nom = _sb_sel
        _foco = _df_epm[_df_epm["Embalse"] == _foco_nom].iloc[0]
    elif (
        _sb_sel
        and _sb_sel != "Personalizado"
        and not df_embalses.empty
        and "Embalse" in df_embalses.columns
        and _sb_sel in df_embalses["Embalse"].values
    ):
        def _num_seguro(val, default):
            v = pd.to_numeric(val, errors="coerce")
            return float(v) if pd.notna(v) else float(default)

        _foco_nom = _sb_sel
        _fila_sel = df_embalses[df_embalses["Embalse"] == _foco_nom].iloc[0]
        _alt_s = _num_seguro(_fila_sel.get("Altura Promedio Cota Máx (msnm)", 1500.0), 1500.0)
        _area_s = _num_seguro(_fila_sel.get("Área Máxima (ha)", 100.0), 100.0)
        _lat_def = coords_embalses.get(_foco_nom, (6.30, -75.20))[0]
        _lat_s = _num_seguro(_fila_sel.get("Latitud", _lat_def), _lat_def)

        if _foco_nom in _CLIMA_EXTRA_EPM:
            _pb_s, _tx_s, _tn_s, _rh_s, _u2_s, _rs_s = _CLIMA_EXTRA_EPM[_foco_nom]
        else:
            _tm_s = max(10.0, min(30.0, 29.0 - 0.006 * _alt_s))
            _pb_s, _tx_s, _tn_s, _rh_s, _u2_s, _rs_s = 2200.0, _tm_s + 4.5, _tm_s - 4.5, 76.0, 2.2, 17.5

        _ed_s, _, _ = _penman_libre_exacto(
            _alt_s, _lat_s, 45,
            _tx_s + _dt_x, _tn_s + _dt_n, max(35.0, _rh_s + _drh), _u2_s + _du, _rs_s + _drs
        )
        _e_anual_s = _ed_s * 365.0
        _p_esc_s = _pb_s * _f_lluvia
        _pct_sin_s = (_e_anual_s / _p_esc_s) * 100.0
        _pct_con_s = _pct_sin_s * (1.0 - _red_global_epm)
        _v_evap_anual_s = _e_anual_s * _area_s * 10.0
        _v_salv_anual_s = _v_evap_anual_s * _red_global_epm

        _foco = {
            "Embalse": _foco_nom,
            "E_mm_a": _e_anual_s,
            "P_mm_a": _p_esc_s,
            "Pct_Evap_Sin": _pct_sin_s,
            "Pct_Evap_Con": _pct_con_s,
            "Pct_Lluvia_Salvada": _pct_sin_s - _pct_con_s,
            "V_Salv_Anual_m3": _v_salv_anual_s,
        }
        # Suma el embalse seleccionado a la gráfica de barras del Frente 1 para compararlo en vivo
        _df_esp_plot = pd.concat([_df_epm, pd.DataFrame([_foco])], ignore_index=True)
    else:
        _foco_nom = "Piedras Blancas"
        _foco = _pb

    # FRENTE 1 (BALANCE DE LLUVIA): ¿DÓNDE VAN CADA 100 LITROS QUE CAEN?
    st.markdown(f"### 🌧️ Frente 1 (Balance de Lluvia — {_foco_nom}): ¿Dónde van cada 100 litros que caen?")

    # Partición física en cuenca por Budyko–Turc–Pike (n = 2.0) a partir de Penman (E_mm_a) y Lluvia (P_mm_a)
    _etp_cuenca = float(_foco["E_mm_a"]) * 0.68
    _p_cuenca = max(1.0, float(_foco["P_mm_a"]))
    _phi_aridez = _etp_cuenca / _p_cuenca

    _etr_base_pct = (1.0 / ((1.0 + (1.0 / max(_phi_aridez, 1e-6)) ** 2.0) ** 0.5)) * 100.0
    _remanente_base = max(0.0, 100.0 - _etr_base_pct)
    _rec_base_pct = _remanente_base * 0.26
    _esc_base_pct = 100.0 - _etr_base_pct - _rec_base_pct

    # Efecto combinado: infiltración SbN (crece en cuencas más secas) + rescate del espejo ponderado al embalse
    _delta_rec_sbn = round((_sbn_epm / 40.0) * min(8.5, 4.5 + 2.5 * _phi_aridez), 1)
    _pct_rescate_espejo_foco = float(_foco["Pct_Lluvia_Salvada"])
    _delta_evap_emb_cuenca = round(min(12.0, _pct_rescate_espejo_foco * 0.085), 1)

    _etr_con_pct = max(25.0, _etr_base_pct - (_delta_rec_sbn * 0.55) - (_delta_evap_emb_cuenca * 0.35))
    _esc_con_pct = 100.0 - _etr_con_pct - _rec_base_pct - _delta_rec_sbn - _delta_evap_emb_cuenca
    if _esc_con_pct < 2.0:
        _deficit = 2.0 - _esc_con_pct
        _etr_con_pct = max(20.0, _etr_con_pct - _deficit)
        _esc_con_pct = max(0.0, 100.0 - _etr_con_pct - _rec_base_pct - _delta_rec_sbn - _delta_evap_emb_cuenca)

    _total_lluvia_rescatada_cuenca = _delta_rec_sbn + _delta_evap_emb_cuenca

    _v_salv_txt = (
        f"{_foco['V_Salv_Anual_m3']/1e6:,.2f} Mm³/año"
        if _foco["V_Salv_Anual_m3"] >= 1e6
        else f"{_foco['V_Salv_Anual_m3']:,.0f} m³/año"
    )

    _m1, _m2, _m3, _m4 = st.columns(4)

    _m1.metric(
        f"☀️ Evap. Sin Control ({_foco_nom})",
        f"{_foco['Pct_Evap_Sin']:,.0f} % de la lluvia",
        f"{_foco['E_mm_a']:,.0f} mm/a vs {_foco['P_mm_a']:,.0f} mm/a de lluvia",
        delta_color="inverse"
    )
    _m2.metric(
        "🛡️ Rescatado en Espejo (Anti-Evap.)",
        f"+{_pct_rescate_espejo_foco:,.1f} % de la lluvia",
        f"{_v_salv_txt} salvados en {_foco_nom}",
        delta_color="normal"
    )
    _m3.metric(
        "🌲 Ganado en Cuenca (Infiltración SbN)",
        f"+{_delta_rec_sbn:,.1f} % de la lluvia",
        f"Recarga sube de {_rec_base_pct:.1f}% → {_rec_base_pct + _delta_rec_sbn:.1f}%",
        delta_color="normal"
    )
    _m4.metric(
        "🎯 Agua Neta Rescatada (Evap + Recarga)",
        f"+{_total_lluvia_rescatada_cuenca:,.1f} % de P cuenca",
        "Doble reloj: Embalse (semanas) + Cuenca (años)",
        delta_color="normal"
    )

    _g1, _g2 = st.columns([1.05, 1.25])
    with _g1:
        _fig_100 = go.Figure()
        _cats_100 = ["1. SIN Gestión del Calor<br>(Cuenca cálida + Vaso abierto)", "2. CON Gestión del Calor<br>(SbN + Blindaje Embalse)"]
        _fig_100.add_trace(go.Bar(
            y=_cats_100, x=[_etr_base_pct, _etr_con_pct], name="Evapotranspiración (Calor)", orientation="h",
            marker_color="#ef4444", text=[f"{_etr_base_pct:.1f}%", f"{_etr_con_pct:.1f}%"], textposition="inside"
        ))
        _fig_100.add_trace(go.Bar(
            y=_cats_100, x=[_esc_base_pct, _esc_con_pct], name="Escorrentía", orientation="h",
            marker_color="#94a3b8", text=[f"{_esc_base_pct:.1f}%", f"{_esc_con_pct:.1f}%"], textposition="inside"
        ))
        _fig_100.add_trace(go.Bar(
            y=_cats_100, x=[_rec_base_pct, _rec_base_pct], name="Recarga base", orientation="h",
            marker_color="#0284c7", text=[f"{_rec_base_pct:.1f}%", f"{_rec_base_pct:.1f}%"], textposition="inside"
        ))
        _fig_100.add_trace(go.Bar(
            y=_cats_100, x=[0.0, _delta_rec_sbn], name="🌲 +Recarga SbN", orientation="h",
            marker_color="#10b981", text=["", f"+{_delta_rec_sbn:.1f}%"], textposition="inside"
        ))
        _fig_100.add_trace(go.Bar(
            y=_cats_100, x=[0.0, _delta_evap_emb_cuenca], name="🛡️ +Espejo Anti-Evap.", orientation="h",
            marker_color="#f59e0b", text=["", f"+{_delta_evap_emb_cuenca:.1f}%"], textposition="inside"
        ))
        _estado_aridez = (
            "Estrés térmico / Seca" if _phi_aridez >= 1.0
            else ("Transición / Subhúmeda" if _phi_aridez >= 0.75 else "Húmeda")
        )
        _fig_100.update_layout(
            barmode="stack",
            height=400,
            title=dict(
                text=(
                    f"Destino de cada 100 L de lluvia ({_foco_nom}): Calor vs. Agua Utilizable"
                    f"<br><sup style='color:#475569;'>Cuenca {_foco_nom} · Índice de aridez Φ = {_phi_aridez:.2f} (ETP/P · {_estado_aridez})</sup>"
                ),
                y=0.96, yanchor="top"
            ),
            xaxis=dict(title=dict(text="% de la Precipitación Total", standoff=10), range=[0, 100]),
            margin=dict(t=60, b=125, l=10, r=15),
            legend=dict(
                orientation="h",
                yanchor="top", y=-0.34,
                xanchor="center", x=0.5,
                font=dict(size=10)
            )
        )
        st.plotly_chart(_fig_100, width="stretch")

    with _g2:
        _fig_esp = go.Figure()
        _fig_esp.add_trace(go.Bar(
            x=_df_esp_plot["Embalse"], y=_df_esp_plot["Pct_Evap_Sin"],
            name="Sin control (% de lluvia directa)",
            marker_color="#ef4444",
            text=_df_esp_plot["Pct_Evap_Sin"].apply(lambda v: f"{v:.0f}%"), textposition="outside"
        ))
        _fig_esp.add_trace(go.Bar(
            x=_df_esp_plot["Embalse"], y=_df_esp_plot["Pct_Evap_Con"],
            name=f"Con blindaje {_cob_epm}% ({_red_global_epm*100:.0f}% menos evap.)",
            marker_color="#10b981",
            text=_df_esp_plot["Pct_Evap_Con"].apply(lambda v: f"{v:.0f}%"), textposition="outside"
        ))
        _fig_esp.add_hline(y=100, line_dash="dash", line_color="#f59e0b", line_width=2)
        _fig_esp.update_layout(
            barmode="group",
            height=400,
            title=dict(
                text=(
                    "Espejo de Embalses EPM: Evaporación vs. Lluvia Directa (%)"
                    "<br><sup style='color:#d97706;'>--- Línea punteada (100%): la atmósfera evapora TODA la lluvia directa del espejo</sup>"
                ),
                y=0.96, yanchor="top"
            ),
            yaxis=dict(
                title="% de la lluvia directa sobre el espejo",
                range=[0, max(210, float(_df_esp_plot["Pct_Evap_Sin"].max()) * 1.18)]
            ),
            margin=dict(t=60, b=125, l=10, r=15),
            legend=dict(
                orientation="h",
                yanchor="top", y=-0.34,
                xanchor="center", x=0.5,
                font=dict(size=10)
            )
        )
        st.plotly_chart(_fig_esp, width="stretch")

    st.markdown("---")

    # FRENTE 2A: RIESGO EXISTENCIAL — PIEDRAS BLANCAS (ISLA HIDRÁULICA)
    st.markdown("### 🚨 Frente 2A (Gestión del Riesgo Existencial): ¿Por qué empezar por Piedras Blancas?")

    _trm_epm = 4200.0
    _capex_pb_mcop = _pb["CAPEX_MUSD"] * _trm_epm
    _suds_pb_anual = _pb["V_Salv_Anual_m3"] / 1200.0
    _costo_suds_pb_mcop = _suds_pb_anual * 4342.0
    _ventaja_pb_x = (_costo_suds_pb_mcop / _capex_pb_mcop) if _capex_pb_mcop > 0 else 0.0
    _hab_15d_pb = _pb["V_Salv_90d_m3"] / (0.100 * 15.0)

    _r_izq, _r_der = st.columns([1.2, 1.1])
    with _r_izq:
        st.markdown(f'''
        <div class="exec-card border-rose">
            <h4>🏝️ Piedras Blancas es una <u>Isla Hidráulica</u>: NO está conectado a la red metropolitana</h4>
            <p>
                Mientras <b>Riogrande II (138,8 Mm³)</b> y <b>La Fe (11,1 Mm³)</b> operan con respaldo de red interconectada,
                <b>Piedras Blancas (0,50 Mm³ en 20 ha)</b> abastece de forma autónoma y expone una morfología tipo <i>"bandeja"</i> (<b>0,025 Mm³/ha</b>).<br><br>
                • En <b>90 días de {_esc_epm}</b>, el sol y el viento evaporan <b>{_pb['V_Evap_90d_m3']:,.0f} m³</b> —el <b>{_pb['Pct_VolUtil_90d']:.1f} % de TODO su volumen útil</b>.<br>
                • Aquí el blindaje no es un simple ahorro: es un <b>seguro contra una crisis existencial</b> (racionamiento + floración de cianobacterias en PTAP).
            </p>
        </div>
        ''', unsafe_allow_html=True)
    with _r_der:
        st.markdown(f'''
        <div class="exec-card border-emerald">
            <h4>💰 Costo-Eficiencia Extrema (Sin comprar 1 m² de tierra ni tocar el Parque Arví)</h4>
            <p>
                • <b>Inversión piloto ({_cob_epm}% = {20*_cob_epm/100:.0f} ha):</b> ~<b>${_pb['CAPEX_MUSD']:,.2f}M USD</b> (~<b>${_capex_pb_mcop:,.0f}M COP</b>).<br>
                • <b>Agua protegida/año:</b> <b>{_pb['V_Salv_Anual_m3']:,.0f} m³/año</b> (equivale a <b>{_suds_pb_anual:,.0f} tanques SUDS</b> tipo Villa Niza de 1.200 m³ cada año).<br>
                • <b>Ventaja de capital vs. obra civil SUDS:</b> <b>{_ventaja_pb_x:,.1f}x más costo-eficiente</b> por m³ de reserva.<br>
                • <b>Reserva social en estiaje (90 d):</b> salva <b>{_pb['V_Salv_90d_m3']:,.0f} m³</b> (15 días de agua para <b>{_hab_15d_pb:,.0f} habitantes</b>).
            </p>
        </div>
        ''', unsafe_allow_html=True)

    st.markdown("---")

    # FRENTE 2B: DIVIDENDO ENERGÉTICO EPM (CASCADA HIDROELÉCTRICA + FPV)
    st.markdown("### ⚡ Frente 2B (Dividendo Energético EPM): Agua salvada que turbina en cascada + Energía Solar Flotante")

    _df_ener = _df_epm[_df_epm["FC_Dir"] > 0].copy()
    _sel_ener = st.radio(
        "Seleccionar alcance del portafolio de generación EPM:",
        ["⚡ Portafolio Consolidado (Riogrande II + Guatapé + Hidroituango)", "Riogrande II", "Guatapé (El Peñol)", "Hidroituango"],
        horizontal=True,
        key="epm_sel_ener"
    )
    _sub_e = _df_ener if "Portafolio" in _sel_ener else _df_ener[_df_ener["Embalse"] == _sel_ener]

    _tot_v_salv_mm3 = float(_sub_e["V_Salv_Anual_m3"].sum()) / 1e6
    _tot_gwh_dir = float(_sub_e["GWh_Dir"].sum())
    _tot_gwh_casc = float(_sub_e["GWh_Casc"].sum())
    _tot_gwh_fpv = float(_sub_e["GWh_FPV"].sum())
    _tot_gwh_nexo = _tot_gwh_casc + _tot_gwh_fpv
    _ing_hidro_musd = (_tot_gwh_casc * 1e6 * _precio_kwh_epm) / (_trm_epm * 1e6)
    _ing_nexo_musd = (_tot_gwh_nexo * 1e6 * _precio_kwh_epm) / (_trm_epm * 1e6)
    _capex_e_musd = float(_sub_e["CAPEX_MUSD"].sum())
    _payback_e = (_capex_e_musd / _ing_nexo_musd) if _ing_nexo_musd > 0 else 0.0
    _hogares_e = (_tot_gwh_nexo * 1e6) / (160.0 * 12.0)

    _k1, _k2, _k3, _k4, _k5 = st.columns(5)
    _k1.metric("💧 Agua Salvada/Año", f"{_tot_v_salv_mm3:,.2f} Mm³", f"Cobertura {_cob_epm}%")
    _k2.metric("🌊 Hidro Extra (Cascada)", f"{_tot_gwh_casc:,.1f} GWh/a", f"Directa: {_tot_gwh_dir:,.1f} GWh/a")
    _k3.metric("☀️ Solar Flotante (FPV)", f"{_tot_gwh_fpv:,.1f} GWh/a", "+10% enfriamiento agua" if _tot_gwh_fpv > 0 else "Activa Híbrido/FPV")
    _k4.metric("💵 Valor Generado/Año", f"${_ing_nexo_musd:,.1f}M USD", f"Hidro sola: ${_ing_hidro_musd:,.1f}M USD")
    _k5.metric("⏱️ Payback Energético", f"{_payback_e:,.1f} años" if _payback_e > 0 else "N/A", f"≈ {_hogares_e:,.0f} hogares/año")

    _fig_casc = go.Figure()
    _fig_casc.add_trace(go.Bar(
        x=_df_ener["Embalse"], y=_df_ener["GWh_Dir"], name="Hidro Extra (Salto Directo)",
        marker_color="#38bdf8", text=_df_ener["GWh_Dir"].apply(lambda v: f"{v:.1f} GWh"), textposition="outside"
    ))
    _fig_casc.add_trace(go.Bar(
        x=_df_ener["Embalse"], y=_df_ener["GWh_Casc"], name="Hidro Extra en Cascada EPM (agua turbina 2–3 veces)",
        marker_color="#0284c7", text=_df_ener["GWh_Casc"].apply(lambda v: f"{v:.1f} GWh"), textposition="outside"
    ))
    _max_casc = float(max(_df_ener["GWh_Dir"].max(), _df_ener["GWh_Casc"].max()))
    _fig_casc.update_layout(
        barmode="group",
        height=350,
        title=dict(
            text=f"Dividendo Hidroeléctrico por Agua Salvada (Cobertura {_cob_epm}% · {_esc_epm} · Precio ${_precio_kwh_epm:,.0f} COP/kWh)",
            y=0.96, yanchor="top"
        ),
        yaxis=dict(title="Energía Recuperada (GWh / año)", range=[0, _max_casc * 1.22]),
        margin=dict(t=60, b=80, l=10, r=15),
        legend=dict(
            orientation="h",
            yanchor="top", y=-0.22,
            xanchor="center", x=0.5,
            font=dict(size=10)
        )
    )
    st.plotly_chart(_fig_casc, width="stretch")

    # CIERRE DE DECISIÓN (60 SEGUNDOS FINALES)
    st.markdown("### 🚀 Propuesta de Decisión Inmediata (Diciembre 2026 – 1T 2027)")
    _d1, _d2, _d3 = st.columns(3)
    with _d1:
        st.markdown('''<div class="exec-card border-sky"><h4>1. Piloto Laboratorio Vivo</h4><p>Aprobar blindaje híbrido (4–8 ha) en <b>Piedras Blancas</b>: protege el punto más vulnerable y aislado del sistema en el estiaje 2027.</p></div>''', unsafe_allow_html=True)
    with _d2:
        st.markdown('''<div class="exec-card border-emerald"><h4>2. Calibración Agua–Energía</h4><p>Medir en casa reducción evaporativa, control algal en PTAP y ganancia fotovoltaica (+10%) con incentivos <b>Leyes 1715 / 2099</b>.</p></div>''', unsafe_allow_html=True)
    with _d3:
        st.markdown('''<div class="exec-card border-purple"><h4>3. Escalamiento Estratégico</h4><p>Escalar el modelo validado a <b>La Fe</b>, <b>Riogrande II</b> (cascada Porce) y <b>Guatapé</b>, integrando SbN en cuencas + sellado en vasos.</p></div>''', unsafe_allow_html=True)


# -----------------------------------------
# PESTAÑA 1: Marco Conceptual y Operativo
# -----------------------------------------
with tab1:
    st.header("El Ciclo Invisible: Termodinámica y Operación de Embalses")
    st.markdown("La gestión de embalses en Antioquia obedece a un delicado equilibrio entre la física atmosférica, la topografía del territorio, la demanda hídrica y las estrictas reglas de seguridad electromecánica.")
    
    with st.expander("🎬 Exploración Audiovisual: Dinámicas del Agua", expanded=False):
        st.video("https://youtu.be/1rPL-wr4osE")
        st.caption("Ver https://wrp.beg.utexas.edu/episode/reservoir-evaporation-monitoring-drought-index-texas-to-global-scales sobre el comportamiento y las dinámicas del recurso hídrico a escala global.")
    
    st.markdown("### 1. Fundamentos Físicos y Contexto Territorial")
    col_fisica, col_antioquia = st.columns(2)
    
    with col_fisica:
        st.info("💧 **Evaporación (Lámina Libre) vs. Transpiración (Plantas)**")
        st.markdown("""
        Aunque a menudo se agrupan como **Evapotranspiración**, los procesos son físicamente distintos:
        * **Evaporación (Lámina Libre):** En los embalses, el agua se evapora a una tasa gobernada por el **Déficit de Presión de Vapor (VPD)** (la "sed" del aire) y la velocidad del viento, que arrastra la capa límite de humedad. No hay barreras biológicas.
        * **Transpiración (Cobertura Vegetal):** En los bosques circundantes, el agua es extraída por las raíces y liberada por los **estomas**. Las plantas regulan activamente esta pérdida cerrando los estomas bajo estrés hídrico.
        
        > 🔬 *El modelo de Penman-Monteith integra el balance de energía (Radiación Neta) con la aerodinámica (Viento y VPD) para calcular ambas tasas con precisión termodinámica.*
        """)
        
    with col_antioquia:
        st.success("⛰️ **El Contexto de Antioquia: Cañones y Zonas de Vida**")
        st.markdown("""
        Los embalses antioqueños no están en llanuras abiertas; interactúan directamente con la compleja orografía andina:
        * **Efecto de Cañón (Viento):** En embalses como **Hidroituango** o **Porce III**, los estrechos cañones canalizan y aceleran los vientos (efecto Venturi), incrementando drásticamente el componente aerodinámico de la evaporación, incluso en días nublados.
        * **Zonas de Vida de Holdridge:** Un *Bosque Húmedo Tropical* (baja altitud, alta temperatura, como Porce) sufre dinámicas muy distintas a **La Fe** o **Piedras Blancas**, ubicados en *Bosque Muy Húmedo Montano Bajo*, donde las bajas temperaturas y alta nubosidad actúan como una manta natural.
        """)

    st.markdown("---")
    st.markdown("### 2. Dinámicas del Espejo de Agua y Restricciones Operativas")
    col_a, col_b = st.columns(2)
    
    with col_a:
        st.subheader("📉 Fluctuación del Espejo de Agua")
        st.markdown("""
        Los embalses con mayor fluctuación superficial son Guatapé e Hidroituango. Debido a la topografía de vertientes y valles en Antioquia, cuando Guatapé desciende a su nivel mínimo operacional (cota 1,860 msnm), **su espejo de agua se reduce en 2,100 hectáreas**. 
        
        Esto deja expuestas grandes playas de tierra, un fenómeno crítico que altera radicalmente el ecosistema local, el albedo superficial y la economía turística de la región.
        """)
        
        st.subheader("⚙️ Regla de Operación Segura (Niveles Mínimos)")
        st.markdown("""
        El nivel mínimo de operación es la cota crítica intocable por tres razones de ingeniería:
        * **Vórtices y Cavitación:** Evita que la baja columna de agua genere remolinos que introduzcan aire destructivo a los álabes mecánicos de las turbinas.
        * **Sedimentación:** Previene la succión de lodos y arenas densas acumuladas en el fondo del embalse hacia los túneles de carga.
        * **Caso Hidroituango:** Aunque se autorizó transitoriamente su operación hacia la cota 420 msnm para robustecer el SIN, su regla de seguridad estricta prohíbe turbinar por debajo de la cota 405 para garantizar la integridad estructural de la casa de máquinas subterránea.
        """)
        
    with col_b:
        st.subheader("🎛️ Flexibilidad en Captación de Acueductos")
        st.markdown("""
        El área metropolitana del Valle de Aburrá depende de reservas críticas como **Río Grande II (138.8 Millones de m³)**, **La Fe (11.1 Millones de m³)** y **Piedras Blancas (0.5 Millones de m³)**.
        
        En estos sistemas multipropósito, las torres de captación no absorben agua de un solo punto fijo. **EPM renovó las compuertas de La Fe para permitir extracciones selectivas a 5, 12 o 17 metros de profundidad**. 
        * Si el agua superficial sufre sobrepoblación de algas por alta temperatura y radiación (potenciada por eventos de alta evaporación), se capta de las compuertas profundas.
        * Si el "fondo técnico" presenta excesos de hierro o manganeso, se capta de los niveles superiores, garantizando así la calidad del agua cruda antes de la potabilización.
        """)

# -----------------------------------------
# PESTAÑA 2: Tecnologías de Mitigación
# -----------------------------------------
with tab2:
    st.header("Tecnologías de Control y Viabilidad Financiera")
    st.markdown("Desde barreras físicas tradicionales hasta infraestructuras de generación eléctrica que protegen el recurso hídrico, existen múltiples tecnologías para frenar la pérdida por evaporación.")
    
    st.markdown("### 1. Espectro de Tecnologías Base")
    col_t1, col_t2 = st.columns(2)
    with col_t1:
        st.subheader("Cubiertas y Mantas Físicas")
        st.markdown("""
        Método altamente eficaz a pequeña y mediana escala al bloquear el contacto directo agua-aire.
        * **Mantas Térmicas (Burbujas):** Reducen la evaporación casi por completo y retienen el calor nocturno.
        * **Cubiertas Automáticas (Lamas):** Rígidas (PVC/policarbonato), duraderas y brindan seguridad física.
        * **Cubiertas Solares:** Filtran rayos solares para reducir la brecha térmica entre el agua y el ambiente.
        """)
        
        st.subheader("Cobertores Líquidos (Mantas Químicas)")
        st.markdown("""
        Productos biodegradables que crean una **capa monomolecular invisible**. Frenan la salida del vapor sin alterar la potabilidad. A pequeña escala son económicos, pero a gran escala requieren dosificación "upwind" constante, perdiendo viabilidad.
        """)
    with col_t2:
        st.subheader("Sistemas de Esferas Flotantes (Barrier Balls)")
        st.markdown("""
        Esferas de plástico con protección UV que cubren la superficie bloqueando más del 90% de la interfaz agua-aire. Minimizan la radiación directa, reducen el crecimiento de algas y se apartan fácilmente ante intrusiones físicas.
        """)
        
        st.subheader("⬡ Módulos Hexagonales Autoconectables")
        st.markdown("""
        Alternativa mecánica modular (HexaCovers). Paneles de plástico que flotan y se autoensamblan geométricamente. Se adaptan dinámicamente al nivel del agua; si el embalse baja, se apilan en las orillas sin sufrir daños.
        """)

    st.markdown("---")
    st.markdown("### 2. Análisis Financiero y Evaluación Comparativa Dinámica")
    st.markdown("Ajuste el tamaño del embalse y seleccione una tecnología para proyectar su viabilidad a escala industrial (Cálculo basado en una cobertura del 40% de la superficie).")

    col_area, col_tech = st.columns([1, 2])
    with col_area:
        area_eval_ha = st.number_input("📐 Área total del embalse a evaluar (Hectáreas):", min_value=1.0, value=20.0, step=5.0)
    with col_tech:
        tech_eval = st.selectbox("🔍 Seleccionar Tecnología a Evaluar:", [
            "☀️ Paneles Solares Flotantes (Floatovoltaics - FPV)",
            "⬡ Módulos Hexagonales Autoconectables",
            "🌑 Sistemas de Esferas Flotantes (Barrier Balls)",
            "🛡️ Cubiertas y Mantas Físicas (Burbujas, Lamas, Solares)"
        ])

    tab_fin, tab_sin = st.tabs(["💰 Modelo Financiero y Viabilidad", "📊 Síntesis Comparativa Global"])

    with tab_fin:
        col_info, col_galeria = st.columns([1.6, 1.4])
        def obtener_galeria(prefijos):
            url_base = "https://ldunpssoxvifemoyeuac.supabase.co/storage/v1/object/public/imagenes"
            catalogo_fotos = [
                "Esferas_flotantes1.jfif",
                "Esferas_flotantes2.jfif",
                "Esferas_flotantes3.jfif",
                "Esferas_flotantes4.jfif",
                "Esferas_flotantes5.jfif",
                "Esferas_flotantes6.jfif",
                "Floating_Solar_Island_in_India.jpg",
                "Hexa-Cover_Paneles.jpg",
                "Hexa-Cover_Paneles1.jfif",
                "Hexa-Cover_Paneles2.jfif",
                "Hexa-Cover_Paneles3.jfif",
                "mantas_flotantes.jfif",
                "mantas_flotantes1.jfif",
                "Paneles_solares_flotantes.png",
                "Paneles_solares_flotantes1.jfif",
                "Paneles_solares_flotantes2.jfif",
                "Paneles_solares_flotantes3.jfif",
                "Paneles_solares_flotantes4.jfif",
                "Paneles_solares_flotantes5.jfif",
            ]
            imgs = [
                f"{url_base}/{f}"
                for f in catalogo_fotos
                if any(p.lower() in f.lower() for p in prefijos)
            ]
            return sorted(imgs, key=str.lower)

        with col_info:
            # --- CÁLCULOS DINÁMICOS BASADOS EN EL ÁREA SELECCIONADA ---
            area_cubierta_m2 = area_eval_ha * 10000 * 0.40 # 40% de cobertura
            factor_escala = area_eval_ha / 20.0
            mwp_instalado = 10.0 * factor_escala
            
            if "Paneles Solares" in tech_eval:
                st.success("**Tecnología Líder en Costo-Efectividad a Gran Escala:** Genera sinergia Agua-Energía.")
                tab_f1, tab_f2, tab_f3 = st.tabs(["Desglose Inversión", "Beneficios Fiscales", "Retorno (ROI)"])
                with tab_f1:
                    st.markdown(f"El CAPEX solar flotante oscila entre **$0.55 y $0.80 USD por vatio**. Cubrir el 40% del embalse ({area_cubierta_m2:,.0f} m²) permite instalar unos **{mwp_instalado:,.1f} MWp**. Inversión bruta: **${(6.70 * factor_escala):,.2f}M a ${(8.05 * factor_escala):,.2f}M USD**.")
                    df_capex = pd.DataFrame({
                        "Componente": ["Módulos Fotovoltaicos", "Flotadores HDPE y Pasarelas", "Inversores y Equipos", "Anclaje y Amarre", "BOP Eléctrico", "Ingeniería y Permisos"],
                        "Participación": ["35%", "22%", "16%", "12%", "8%", "7%"]
                    })
                    st.table(df_capex)
                with tab_f2:
                    st.markdown(f"""
                    Bajo las **Leyes 1715 y 2099**, el desembolso se reduce a **${(4.5 * factor_escala):,.2f}M - ${(5.5 * factor_escala):,.2f}M USD**:
                    * **Exclusión IVA (19%) y Exención Arancelaria** para equipos importados.
                    * **Deducción de Renta:** Hasta el 50% de la inversión en 15 años.
                    * **Depreciación Acelerada:** Amortización en 3 a 5 años.
                    """)
                with tab_f3:
                    st.markdown(f"""
                    Al generar {(13.5 * factor_escala):,.1f} GWh/año para autoconsumo en bombeo, desplazando tarifas de EPM ($700-$900 COP/kWh):
                    * **Ahorro Bruto Anual:** ${(2.5 * factor_escala):,.2f} - ${(3.0 * factor_escala):,.2f} Millones USD.
                    * **Payback:** **2.5 a 4 años**. Vida útil restante (20+ años) como flujo de caja positivo.
                    """)

            elif "Hexagonales" in tech_eval:
                st.info("**Alternativa Mecánica de Alta Durabilidad:** Ideal si la interconexión eléctrica no es viable.")
                st.markdown(f"""
                * **CAPEX (Inversión Inicial):** Moderada-Alta. Cubrir {area_cubierta_m2:,.0f} m² (40% de {area_eval_ha} Ha) cuesta aprox. **${(1.2 * factor_escala):,.2f}M - ${(2.0 * factor_escala):,.2f}M USD** ($15 - $25 USD/m²).
                * **OPEX (Gasto Recurrente):** Casi nulo. No requieren limpieza constante ni consumen energía.
                * **Retorno Financiero:** Indirecto. Se amortiza en 7 a 10 años basándose exclusivamente en el valor del agua cruda salvada.
                * **Viabilidad Técnica:** Excelente en topografías complejas; soportan fluctuaciones severas de cota sin tensión estructural.
                """)

            elif "Esferas" in tech_eval:
                st.warning("**Control Dinámico:** Famosas por su uso en el Embalse de Los Ángeles.")
                st.markdown(f"""
                * **CAPEX (Inversión Inicial):** Moderada. Aprox. **${(800 * factor_escala):,.0f}k - ${(1.2 * factor_escala):,.2f}M USD** para {area_cubierta_m2:,.0f} m² ($10 - $15 USD/m²).
                * **OPEX (Gasto Recurrente):** Bajo, pero superior a los hexágonos. Las esferas pueden acumular biopelículas o ser expulsadas a las orillas.
                * **Retorno Financiero:** 5 a 8 años por retención hídrica. 
                * **Limitación en Antioquia:** En cañones con efecto Venturi (vientos acelerados), las esferas tienden a apilarse en un solo extremo del embalse, perdiendo efectividad de cobertura.
                """)

            elif "Mantas" in tech_eval:
                st.error("**Descarte a Gran Escala:** Eficaces en piscinas y acueductos veredales, inviables en embalses.")
                st.markdown(f"""
                * **Mantas de Burbujas / Solares:** Extremadamente vulnerables al desgarro por fatiga mecánica (viento y oleaje en {area_eval_ha} Hectáreas). Vida útil reducida a 1-2 años a la intemperie total.
                * **Cubiertas de Lamas:** Costo prohibitivo a escala industrial (supera los $100 USD/m²), requiriendo infraestructuras de enrollado masivas imposibles de anclar en riberas irregulares.
                * **Veredicto:** Su uso debe restringirse a tanques de almacenamiento, plantas de tratamiento (PTAP) o reservorios menores a 1 Hectárea.
                """)

        # --- COLUMNA DE LA GALERÍA VISUAL INTERACTIVA ---
        with col_galeria:
            st.markdown("#### 📸 Explorador Visual y Casos de Estudio")
            
            # 1. GALERÍA DE FOTOS (CON EL FIX APLICADO)
            prefijos_busqueda = []
            if "Paneles Solares" in tech_eval:
                prefijos_busqueda = ["paneles_solares", "floating_solar"]
            elif "Hexagonales" in tech_eval:
                prefijos_busqueda = ["hexa-cover"]
            elif "Esferas" in tech_eval:
                prefijos_busqueda = ["esferas_flotantes"]
            elif "Mantas" in tech_eval:
                prefijos_busqueda = ["mantas_flotantes"]
            
            galeria = obtener_galeria(prefijos_busqueda)
            
            if galeria:
                if len(galeria) > 1:
                    idx = st.slider(
                        "Desliza para ver más fotografías:",
                        1,
                        len(galeria),
                        1,
                        key=f"slider_gal_{tech_eval}"
                    ) - 1
                    st.image(galeria[idx], width="stretch", caption=f"Fotografía {idx+1} de {len(galeria)}")
                else:
                    st.image(galeria[0], width="stretch", caption="Fotografía de referencia")
            else:
                st.info("💡 No hay fotografías disponibles para esta tecnología en el repositorio de Supabase.")
            
            st.markdown("---")
            
            # 2. SECCIÓN DE VIDEOS PEDAGÓGICOS
            st.markdown("#### 🎬 Referencias Documentales")
            st.markdown("---")
            if "Esferas" in tech_eval:
                st.video("https://www.youtube.com/watch?v=x7GWPTZBJd0")
            elif "Hexagonales" in tech_eval:
                st.video("https://www.youtube.com/watch?v=37mrElHtc8E")
            elif "Paneles" in tech_eval:
                st.markdown("**El Nexo Agua-Energía (Floatovoltaics)**")
                st.info("📺 **Ver Documental:** [El Gran Proyecto Solar Hídrico (Facebook Watch)](https://www.facebook.com/unboxfactory/videos/a-major-river-system-supplying-water-to-around-40-million-americans-is-now-testi/1475959924012973/)")
                st.caption("Haz clic en el enlace superior para ver la cobertura de los megaproyectos sobre canales y reservas de agua.")
            else:
                st.caption("Selecciona 'Paneles Solares' o 'Sistemas de Esferas' para desbloquear los documentales en video asociados a estas tecnologías.")
            
    # --- PESTAÑA SÍNTESIS GLOBAL ---
    with tab_sin:
        st.markdown("#### Matriz de Decisión: Costo-Efectividad para Embalses (Escala > 10 Hectáreas)")
        df_sintesis = pd.DataFrame({
            "Tecnología": [
                "Solares Flotantes (FPV)", 
                "Módulos Hexagonales", 
                "Barrier Balls (Esferas)", 
                "Mantas Físicas (Burbujas/Lamas)", 
                "Cobertor Líquido (Químico)"
            ],
            "Inversión Inicial (CAPEX)": ["Muy Alta", "Moderada - Alta", "Moderada", "Alta (Lamas) / Baja (Burbujas)", "Muy Baja"],
            "Costo Operativo (OPEX)": ["Bajo (Mantenimiento eléctrico)", "Casi Nulo", "Bajo", "Alto (Reemplazos frecuentes)", "Muy Alto (Dosis perpetuas)"],
            "Retorno de Inversión": ["2.5 - 4 Años (Ahorro Agua, Genera Energía, Mejora la Calidad)", "7 - 10 Años (Ahorra Agua, Mejora Calidad)", "5 - 8 Años (Ahorra Agua, Mejora Calidad)", "Inviable a gran escala", "No se amortiza (Gasto fijo)"],
            "Viabilidad en Antioquia": ["⭐⭐⭐⭐⭐ (Excelente)", "⭐⭐⭐⭐ (Muy Buena)", "⭐⭐ (Riesgo por vientos)", "⭐ (Útil en áreas pequeñas o crisis)", "⭐ (Áreas pequeñas o crisis)"]
        })
        st.dataframe(df_sintesis, width="stretch", hide_index=True)
        st.caption("Nota: La viabilidad en Antioquia considera la topografía de cañones (vientos fuertes) y la necesidad de mantener la potabilidad del agua libre de aditivos constantes.")

# -----------------------------------------
# PESTAÑA 3: Base de Datos Maestra
# -----------------------------------------
with tab3:
    st.header("🗄️ Parámetros Físicos y Batimétricos de Antioquia")
    st.markdown("Inventario técnico consolidado extraído del archivo `Area Volumen embalses Antioquia.xlsx`.")
    
    if not df_embalses.empty:
        import plotly.express as px
        
        st.markdown("### 📊 Analítica Comparativa de Embalses")
        
        # 1. Identificar dinámicamente qué columnas se pueden graficar
        cols_numericas = []
        for c in df_embalses.columns:
            if c != 'Embalse' and pd.to_numeric(df_embalses[c], errors='coerce').notnull().any():
                cols_numericas.append(c)
                
        df_grafico = df_embalses.copy()
        for c in cols_numericas:
            df_grafico[c] = pd.to_numeric(df_grafico[c], errors='coerce')
            
        # 2. Controles Dinámicos
        col_ctrl1, col_ctrl2 = st.columns(2)
        with col_ctrl1:
            metrica_sel = st.selectbox("📏 Seleccionar Métrica a Comparar:", cols_numericas, index=0)
        with col_ctrl2:
            orden_sel = st.radio("⬇️ Ordenar por:", ["De Mayor a Menor", "De Menor a Mayor"], horizontal=True)
            
        ascendente = True if orden_sel == "De Menor a Mayor" else False
        df_grafico = df_grafico.dropna(subset=[metrica_sel]).sort_values(by=metrica_sel, ascending=ascendente)
        
        # 3. Panel de Indicadores Top
        st.markdown("#### 🏆 Topologías Destacadas")
        ind1, ind2, ind3, ind4 = st.columns(4)
        
        def obtener_top(df, col):
            if col in df.columns and not df[col].isnull().all():
                return df.loc[df[col].idxmax()]['Embalse']
            return "N/A"
            
        ind1.metric("🌊 Mayor Espejo de Agua", obtener_top(df_grafico, 'Área Máxima (ha)'), "Por Área Máxima")
        ind2.metric("📦 Mayor Almacenamiento", obtener_top(df_grafico, 'Volumen Máximo (Mm³)'), "Por Vol. Máximo")
        ind3.metric("🕳️ Mayor Profundidad", obtener_top(df_grafico, 'Profundidad Máxima (m)'), "Por Prof. Máxima")
        ind4.metric("⛰️ Mayor Altitud", obtener_top(df_grafico, 'Altura Promedio Cota Máx (msnm)'), "Por Cota msnm")
        
        # 4. Gráfico de Barras Interactivo
        fig_comp = px.bar(
            df_grafico, 
            x='Embalse', 
            y=metrica_sel, 
            text_auto='.2s',
            color=metrica_sel,
            color_continuous_scale='Teal' if ascendente else 'Blues',
            title=f"Comparativa Global: {metrica_sel}"
        )
        fig_comp.update_layout(margin=dict(t=40, b=0, l=0, r=0), coloraxis_showscale=False)
        st.plotly_chart(fig_comp, width="stretch")
        
        st.markdown("---")
        
        # 5. Gráfico Fijo: Eficiencia Morfológica (Relación Volumen / Área)
        st.markdown("#### 📐 Eficiencia Morfológica: Relación Volumen / Área")
        st.info('💡 **Nota Técnica:** La relación Volumen / Área (Mm³/ha) es una métrica de "eficiencia morfológica" que permite entender qué embalses son similares a una "bandeja" (mucha área, poca profundidad = alta evaporación) y cuáles son como un "vaso" (poca área, mucha profundidad = baja evaporación relativa).')
        st.caption("🔍 **Cómo leer el gráfico:** Los embalses a la izquierda (valores altos) tienen una morfología tipo 'vaso' y minimizan las pérdidas por evaporación respecto a su volumen almacenado. Los embalses a la derecha (valores bajos) tienen una morfología tipo 'bandeja', exponiendo una gran superficie térmica y siendo más vulnerables a la evaporación masiva.")
        
        # Cálculo seguro del Ratio
        df_ratio = df_embalses.copy()
        df_ratio['Vol_num'] = pd.to_numeric(df_ratio['Volumen Máximo (Mm³)'], errors='coerce')
        df_ratio['Area_num'] = pd.to_numeric(df_ratio['Área Máxima (ha)'], errors='coerce')
        df_ratio = df_ratio.dropna(subset=['Vol_num', 'Area_num'])
        df_ratio = df_ratio[df_ratio['Area_num'] > 0] # Evitar divisiones por cero
        
        df_ratio['Ratio (Mm³/ha)'] = df_ratio['Vol_num'] / df_ratio['Area_num']
        df_ratio = df_ratio.sort_values(by='Ratio (Mm³/ha)', ascending=False)
        
        fig_ratio = px.bar(
            df_ratio, 
            x='Embalse', 
            y='Ratio (Mm³/ha)', 
            text_auto='.4f',
            color='Ratio (Mm³/ha)',
            color_continuous_scale='Emrld',
            title="Relación Volumen / Área (Mm³/ha)"
        )
        fig_ratio.update_layout(margin=dict(t=40, b=0, l=0, r=0), coloraxis_showscale=False)
        st.plotly_chart(fig_ratio, width="stretch")

        st.markdown("---")
        st.markdown("#### 📋 Matriz de Datos Crudos")

        # FIX: Convertir a string para visualización segura sin corromper Arrow
        df_display = df_embalses.astype(str).copy()
        st.dataframe(df_display, width="stretch", hide_index=True, height=300)
        
        csv_export = df_embalses.to_csv(index=False).encode('utf-8-sig')
        st.download_button(
            label="📥 Descargar Base de Datos (CSV)",
            data=csv_export,
            file_name="Parametros_Embalses_Antioquia.csv",
            mime="text/csv",
            type="primary"
        )
    else:
        st.warning("⚠️ No se encontró la base de datos maestra.")

# -----------------------------------------
# PESTAÑA 4: Simulador Termodinámico (Dashboard de Control)
# -----------------------------------------
with tab4:
    import plotly.express as px
    from plotly.subplots import make_subplots
    
    st.header("🎛️ Centro de Simulación y Control de Escenarios")
    
    # 1. Definición del Motor Termodinámico Reutilizable
    def calcular_penman(alt, lat, dia, tmax, tmin, rh, viento, rad_sol, albedo):
        lat_rad = pyeto.deg2rad(lat)
        t_media = (tmax + tmin) / 2.0
        P_atm = pyeto.atm_pressure(alt)
        gamma_const = pyeto.psy_const(P_atm)
        delta_svp = pyeto.delta_svp(t_media)
        
        es_tmax = pyeto.svp_from_t(tmax)
        es_tmin = pyeto.svp_from_t(tmin)
        es_val = (es_tmax + es_tmin) / 2.0
        ea_val = pyeto.avp_from_rhmean(es_tmin, es_tmax, rh)
        vpd_val = es_val - ea_val

        rns_val = pyeto.net_in_sol_rad(rad_sol, albedo=albedo)
        sol_dec_val = pyeto.sol_dec(dia)
        sha_val = pyeto.sunset_hour_angle(lat_rad, sol_dec_val)
        ird_val = pyeto.inv_rel_dist_earth_sun(dia)
        ra_val = pyeto.et_rad(lat_rad, sol_dec_val, sha_val, ird_val)
        rso_val = pyeto.cs_rad(alt, ra_val)
        
        rnl_val = pyeto.net_out_lw_rad(tmin + 273.16, tmax + 273.16, rad_sol, rso_val, ea_val)
        rn_val = rns_val - rnl_val

        term_rad = (0.408 * delta_svp * rn_val) / (delta_svp + gamma_const)
        E_a_val = 2.626 * (1 + 0.536 * viento) * vpd_val
        term_aero = (gamma_const * E_a_val) / (delta_svp + gamma_const)
        evap_total_dia = max(0.0, term_rad + term_aero)
        
        return evap_total_dia, term_rad, term_aero, vpd_val, rn_val, P_atm

    # Mapeo de Latitudes base aproximadas
    latitudes = {
        "Guatapé (El Peñol)": 6.26, "Hidroituango": 7.13, "Jaguas": 6.31,
        "La Fe": 6.11, "Piedras Blancas": 6.29, "Playas": 6.27,
        "Porce II": 6.75, "Porce III": 6.80, "Riogrande II": 6.55, "San Carlos": 6.21
    }

    # --- PANEL LATERAL DE CONTROL (CON EXPANDERS) ---
    with st.sidebar:
        with st.expander("⚙️ Geometría y Batimetría (CAV)", expanded=True):
            if not df_embalses.empty and 'Embalse' in df_embalses.columns:
                lista_embalses = ["Personalizado"] + df_embalses['Embalse'].dropna().tolist()
                embalse_sel = st.selectbox("🌊 Seleccionar Embalse", lista_embalses, key="sb_embalse_sel")
                if embalse_sel != "Personalizado":
                    fila = df_embalses[df_embalses['Embalse'] == embalse_sel].iloc[0]
                    def_alt = float(fila.get('Altura Promedio Cota Máx (msnm)', 2150.0))
                    def_area = float(fila.get('Área Máxima (ha)', 100.0))
                    # Usamos el Volumen Máximo Total para la precisión del polinomio CAV
                    def_vol_max = float(fila.get('Volumen Máximo (Mm³)', 10.0))
                    def_min_op = float(fila.get('Nivel Mínimo Operación / Regla Segura (msnm)', 0.0))
                    def_lat = latitudes.get(embalse_sel, 6.28)
                else:
                    def_alt, def_lat, def_area, def_vol_max, def_min_op = 2150.0, 6.28, 100.0, 10.0, 0.0
            else:
                embalse_sel = "Personalizado"
                def_alt, def_lat, def_area, def_vol_max, def_min_op = 2150.0, 6.28, 100.0, 10.0, 0.0

            # Límites Matemáticos (Sin bloquear la UI)
            cota_min_val = round(float(def_min_op), 1) if (def_min_op > 0 and def_min_op < def_alt) else 0.0
            cota_max_val = round(float(def_alt), 1) if def_alt > 0 else 0.0

            # 🔥 FIX: Se agregaron llaves (keys) dinámicas para que los valores se reseteen al cambiar de embalse.
            # 1. Ajuste de Cota Máxima
            altitud = st.number_input(
                "Cota Máxima (msnm)", 
                value=float(def_alt), step=50.0, key=f"alt_{embalse_sel}",
                help="Nivel máximo de llenado del embalse (cota de vertedero o corona). Define el 100% de la capacidad operativa."
            )
            
            # 2. Extracción Dinámica (Desde la Matriz Limpia)
            lat_bd = def_lat
            def_q_medio = 0.0; def_q_max = 0.0; def_q_min = 0.0
            
            if not df_embalses.empty and embalse_sel != "Personalizado":
                fila_bd = df_embalses[df_embalses['Embalse'] == embalse_sel].iloc[0]
                lat_bd = float(fila_bd.get('Latitud', def_lat))
                
                # 🚀 Búsqueda dinámica de las tres columnas de Caudales
                col_q_medio = next((c for c in df_embalses.columns if 'caudal' in c.lower() and 'medio' in c.lower()), None)
                col_q_max = next((c for c in df_embalses.columns if 'caudal' in c.lower() and 'máx' in c.lower()), None)
                col_q_min = next((c for c in df_embalses.columns if 'caudal' in c.lower() and 'mín' in c.lower()), None)
                
                def procesar_caudal(columna):
                    if not columna: return 0.0
                    val = float(fila_bd.get(columna, 0.0))
                    return val * 1000.0 if (val < 10000 and val > 0) else val # Conversión automática a L/s
                    
                def_q_medio = procesar_caudal(col_q_medio)
                def_q_max = procesar_caudal(col_q_max)
                def_q_min = procesar_caudal(col_q_min)
                
            latitud = st.number_input(
                "Latitud (°)", value=float(lat_bd), step=0.1, key=f"lat_{embalse_sel}",
                help="Coordenada geográfica utilizada para el balance de radiación."
            )
            
            # 3. Cálculo Topológico: Cota de Inicio al 90% de Volumen
            vol_90_m3 = (def_vol_max * 0.90) * 1_000_000
            h_max_def = 3.0 * (def_vol_max * 1_000_000) / (def_area * 10_000) if def_area > 0 else 10.0
            cota_fondo_def = altitud - h_max_def
            
            cota_90_defecto = altitud
            if def_vol_max > 0 and h_max_def > 0:
                cota_90_defecto = cota_fondo_def + (h_max_def * (0.90 ** (1/3)))

            # 4. Input Limpio y Realista para la Cota de Simulación
            cota_input = st.number_input(
                "📡 Cota Actual", 
                value=float(cota_90_defecto), step=1.0, key=f"cot_{embalse_sel}",
                help="Nivel actual del espejo de agua. Por defecto se inicializa al 90% de su capacidad para modelar estiaje."
            )
            
            # Autoajuste de Seguridad (Evita el StreamlitValueBelowMinError)
            cota_actual = cota_input
            if cota_min_val > 0 and cota_actual < cota_min_val:
                st.warning(f"⚠️ Autoajuste: La Regla Segura impide operar por debajo de {cota_min_val:,.1f} msnm.")
                cota_actual = cota_min_val
            if cota_max_val > 0 and cota_actual > cota_max_val:
                st.warning(f"⚠️ Autoajuste: El nivel no puede superar la Cota Máxima de {cota_max_val:,.1f} msnm.")
                cota_actual = cota_max_val

            if embalse_sel != "Personalizado":
                st.info(f"📏 **Límites Aceptables:** Mín: **{cota_min_val:,.0f} msnm** | Máx: **{cota_max_val:,.0f} msnm**")

            # 🚀 FIX: Se eliminó el bloque viejo de "latitud" que causaba el error de duplicado.
            
            area_ha = st.number_input(
                "Área Máxima (ha)", 
                value=float(def_area), step=10.0, key=f"are_{embalse_sel}",
                help="Superficie del espejo de agua en hectáreas cuando el embalse alcanza la cota máxima."
            )
            
            volumen_max_mm3 = st.number_input(
                "Volumen Máximo Total (Mm³)", 
                value=float(def_vol_max), step=1.0, key=f"vol_{embalse_sel}",
                help="Capacidad volumétrica total (Útil + Muerto) del embalse. Este es el ancla matemática del Polinomio CAV."
            )
            
        with st.expander("🌤️ Clima Diario (Línea Base calibrada por altitud)", expanded=False):
            import datetime
            dia_actual = datetime.datetime.now().timetuple().tm_yday
            CLIMA_EMBALSES = {
                "Piedras Blancas":       (19.5, 10.5, 80.0, 2.0, 16.0),
                "La Fe":                 (21.0, 11.5, 78.0, 2.0, 16.5),
                "Riogrande II":          (20.5, 11.0, 78.0, 2.2, 17.0),
                "Guatapé (El Peñol)":    (22.5, 13.0, 76.0, 2.4, 17.5),
                "Hidroituango":          (31.5, 21.0, 72.0, 3.2, 19.5),
                "Porce II":              (27.5, 18.0, 74.0, 2.6, 18.5),
                "Porce III":             (29.5, 19.5, 73.0, 3.0, 19.0),
                "Playas":                (25.5, 16.0, 78.0, 2.2, 17.5),
                "Jaguas":                (25.0, 15.5, 78.0, 2.2, 17.5),
                "San Carlos":            (26.5, 17.0, 76.0, 2.4, 18.0),
                "San Carlos (Punchiná)": (26.5, 17.0, 76.0, 2.4, 18.0),
            }
            if embalse_sel in CLIMA_EMBALSES:
                _tx_def, _tn_def, _rh_def, _u2_def, _rs_def = CLIMA_EMBALSES[embalse_sel]
            else:
                _tm_est = max(10.0, min(30.0, 29.0 - 0.006 * float(altitud)))
                _tx_def, _tn_def, _rh_def, _u2_def, _rs_def = round(_tm_est + 4.5, 1), round(_tm_est - 4.5, 1), 76.0, 2.2, 17.5

            dia_ano = st.slider("Día del año", 1, 365, int(dia_actual))
            t_max = st.slider("Temp. Máxima (°C)", 12.0, 45.0, float(_tx_def), key=f"tmax_{embalse_sel}")
            t_min = st.slider("Temp. Mínima (°C)", 2.0, 30.0, float(_tn_def), key=f"tmin_{embalse_sel}")
            rh_media = st.slider("Humedad Relativa (%)", 30.0, 100.0, float(_rh_def), key=f"rh_{embalse_sel}")
            viento_2m = st.slider("Viento a 2m (m/s)", 0.0, 10.0, float(_u2_def), key=f"u2_{embalse_sel}")
            rs = st.slider("Radiación Solar (MJ/m²/día)", 5.0, 30.0, float(_rs_def), key=f"rs_{embalse_sel}")
            
        with st.expander("🔬 Laboratorio de Escenarios", expanded=False):
            # 🚀 FIX: Inclusión de Escenarios Compuestos (ENSO + CC)
            lista_escenarios = [
                "Línea Base", 
                "🔥 El Niño (Cálido/Seco)", 
                "🌧️ La Niña (Húmedo/Nublado)", 
                "🌍 Cambio Climático 2050",
                "🌋 El Niño Severo + CC 2050",
                "🌊 La Niña Extrema + CC 2050"
            ]
            escenario_climatico = st.selectbox("🌦️ Escenario Climático", lista_escenarios)
            calidad_agua = st.selectbox("🧪 Estado de Calidad", ["Óptima (Albedo 0.08)", "🦠 Eutrofización/Algas (Albedo 0.12)", "🟤 Alta Turbidez (Albedo 0.10)"])
            mitigacion = st.selectbox("🛡️ Intervención Tecnológica", ["Ninguna", "Bolas de Sombra (85% red.)", "Solares Flotantes FPV (50% red.)", "Mallas de Sombreo (75% red.)", "Monocapas Químicas (25% red.)"])
            pct_cobertura = st.slider("🛡️ Área de Cobertura Tecnológica (%)", 0, 100, 40, 5)

        with st.expander("👥 Demanda Hídrica Poblacional", expanded=False):
            poblacion_analisis = st.number_input("Población a Abastecer (Hab)", value=50000, step=10000)
            consumo_per_capita = st.slider("Consumo Per Cápita (L/hab-día)", 50, 300, 100)
            escala_temporal = st.selectbox("Escala Temporal de Análisis", ["Día", "Semana", "Mes", "Año"], index=3)
            dias_simulacion = st.slider("⏳ Horizonte de Crisis (Días de Estiaje Severo)", 15, 365, 90, 15)
            
            # 🚀 ENRUTADOR HIDROLÓGICO: Sincronización Escenario <-> Caudal
            q_sugerido = def_q_medio if 'def_q_medio' in locals() else 0.0
            
            if "El Niño" in escenario_climatico:
                q_sugerido = def_q_min if 'def_q_min' in locals() else 0.0
                if "Severo" in escenario_climatico: q_sugerido *= 0.85 # -15% estrés extremo
            elif "La Niña" in escenario_climatico:
                q_sugerido = def_q_max if 'def_q_max' in locals() else 0.0
                if "Extrema" in escenario_climatico: q_sugerido *= 1.15 # +15% lluvias atípicas
            elif "Cambio Climático 2050" in escenario_climatico:
                q_sugerido *= 0.90 # -10% de reducción estructural en fuentes base
                
            st.markdown("---")
            st.caption("💧 **Oferta Hídrica Remanente (Sincronizada al Escenario)**")
            caudal_afluente_ls = st.number_input(
                "Afluentes Naturales + Manantiales (L/s)", 
                value=float(q_sugerido), 
                step=100.0, 
                help="El valor se auto-asigna leyendo el Caudal Medio, Máximo o Mínimo de la base de datos según el escenario climático seleccionado. Puedes sobrescribirlo manualmente."
            )

        with st.expander("⚡💰 Nexo Energía y Ventas Evitadas", expanded=False):
            # Catálogo base: (Tipo de Uso, Factor Conversión kWh/m3, % Uso Acueducto)
            PERFIL_EMBALSES = {
                "Piedras Blancas": ("Acueducto", 0.00, 100),
                "La Fe": ("Acueducto", 0.00, 100),
                "Riogrande II": ("Mixto", 2.15, 35),
                "Guatapé (El Peñol)": ("Energía", 1.85, 0),
                "Hidroituango": ("Energía", 0.42, 0),
                "Porce II": ("Energía", 0.55, 0),
                "Porce III": ("Energía", 0.78, 0),
                "Playas": ("Energía", 0.45, 0),
                "Jaguas": ("Energía", 0.62, 0),
                "San Carlos": ("Energía", 1.35, 0),
                "San Carlos (Punchiná)": ("Energía", 1.35, 0),
            }
            uso_def, fc_def, pct_agua_def = PERFIL_EMBALSES.get(embalse_sel, ("Mixto", 1.00, 50))
            opciones_uso = ["Acueducto", "Energía", "Mixto"]

            tipo_uso_embalse = st.selectbox(
                "🏷️ Uso Principal del Embalse",
                opciones_uso,
                index=opciones_uso.index(uso_def),
                key=f"uso_{embalse_sel}",
                help="Define si la evaporación impacta ventas de agua potable, generación eléctrica o ambas."
            )

            if tipo_uso_embalse == "Mixto":
                pct_uso_agua = st.slider(
                    "⚖️ Distribución del Recurso (% Acueducto vs. Energía)",
                    0, 100, int(pct_agua_def), 5,
                    key=f"pct_agua_{embalse_sel}"
                )
            elif tipo_uso_embalse == "Acueducto":
                pct_uso_agua = 100
            else:
                pct_uso_agua = 0
            pct_uso_energia = 100 - pct_uso_agua

            FC_CASCADA_EPM = {
                "Riogrande II": 3.48,
                "Guatapé (El Peñol)": 3.65,
                "Playas": 1.80,
                "Porce II": 1.33,
            }
            usar_cascada = st.checkbox(
                "🌊 Incluir Generación en Cascada EPM",
                value=True,
                key=f"casc_{embalse_sel}",
                disabled=(embalse_sel not in FC_CASCADA_EPM),
                help="En sistemas en serie (Riogrande II -> Tasajera+Porce II/III o Guatapé -> Playas+San Carlos), cada m³ salvado turbina varias centrales aguas abajo."
            )
            fc_sug_val = FC_CASCADA_EPM.get(embalse_sel, fc_def) if usar_cascada else fc_def
            fc_energia = st.number_input(
                "⚡ Factor de Conversión (kWh/m³)",
                min_value=0.0, max_value=5.0, value=float(fc_sug_val), step=0.05,
                key=f"fc_{embalse_sel}_{int(usar_cascada)}",
                disabled=(tipo_uso_embalse == "Acueducto"),
                help="Energía producida por cada m³ turbinado (salto directo o acumulado en cascada)."
            )

            # Sugerencia automática de precio en bolsa según escenario climático
            precio_kwh_sug = 850.0 if "El Niño" in escenario_climatico else 350.0
            precio_energia_cop = st.number_input(
                "💵 Precio Energía (COP/kWh)",
                min_value=50.0, max_value=2500.0, value=float(precio_kwh_sug), step=50.0,
                disabled=(tipo_uso_embalse == "Acueducto"),
                help="Precio de bolsa o contrato XM (en El Niño suele escalar hacia precio de escasez)."
            )

            tarifa_agua_cop = st.number_input(
                "🚰 Tarifa Agua Potable (COP/m³)",
                min_value=500.0, max_value=15000.0, value=3800.0, step=100.0,
                disabled=(tipo_uso_embalse == "Energía"),
                help="Tarifa media facturada por m³ de agua potable (incluye captación, potabilización y distribución)."
            )            
    
    # --- APLICACIÓN DE MODIFICADORES CLIMÁTICOS (Penman-Monteith) ---
    mod_tmax, mod_tmin, mod_rh, mod_rs = t_max, t_min, rh_media, rs
    
    if escenario_climatico == "🔥 El Niño (Cálido/Seco)":
        mod_tmax += 2.0; mod_rh = max(30.0, mod_rh - 10.0); mod_rs += 2.0
    elif escenario_climatico == "🌧️ La Niña (Húmedo/Nublado)":
        mod_tmax -= 1.0; mod_rh = min(100.0, mod_rh + 10.0); mod_rs -= 2.0
    elif escenario_climatico == "🌍 Cambio Climático 2050":
        mod_tmax += 2.5; mod_tmin += 1.5; mod_rs += 1.0
    elif escenario_climatico == "🌋 El Niño Severo + CC 2050":
        mod_tmax += 4.0; mod_tmin += 1.5; mod_rh = max(30.0, mod_rh - 15.0); mod_rs += 3.0
    elif escenario_climatico == "🌊 La Niña Extrema + CC 2050":
        mod_tmax += 1.5; mod_tmin += 1.5; mod_rh = min(100.0, mod_rh + 15.0); mod_rs -= 1.5

    if "Eutrofización" in calidad_agua: albedo_final = 0.12
    elif "Turbidez" in calidad_agua: albedo_final = 0.10
    else: albedo_final = 0.08

    factor_mit_base = 0.0
    if "Bolas" in mitigacion: factor_mit_base = 0.85
    elif "Solares" in mitigacion: factor_mit_base = 0.50
    elif "Mallas" in mitigacion: factor_mit_base = 0.75
    elif "Monocapas" in mitigacion: factor_mit_base = 0.25
    
    factor_mit = factor_mit_base * (pct_cobertura / 100.0)

    # --- CÁLCULOS TERMODINÁMICOS Y DE BATIMETRÍA ---
    coef_alfa = volumen_max_mm3 / (altitud**3) if altitud > 0 else 0
    volumen_xm_calculado = coef_alfa * (cota_actual**3)
    eq_cav_str = f"V(z) = {coef_alfa:.2e}·z³"

    # =========================================================================
    # 🚀 MOTOR DIFERENCIAL DE ACUMULACIÓN Y DÍA CERO (ITERACIÓN DIARIA)
    # =========================================================================
    
    # 1. Extracción de Parámetros Reales desde la Matriz (Si existe)
    vol_util_bd_m3 = 0
    if not df_embalses.empty and embalse_sel != "Personalizado":
        fila = df_embalses[df_embalses['Embalse'] == embalse_sel].iloc[0]
        vol_util_bd_m3 = float(fila.get('Volumen Útil (Mm³)', 0)) * 1_000_000
    
    vol_max_m3 = volumen_max_mm3 * 1_000_000
    area_max_m2 = area_ha * 10_000
    
    # 2. Calibración Topológica (Cota Fondo y Volumen Muerto)
    # Si tenemos Volumen Útil reportado en la BD, calculamos el volumen muerto real.
    if vol_util_bd_m3 > 0 and vol_util_bd_m3 < vol_max_m3:
        vol_muerto_m3_real = vol_max_m3 - vol_util_bd_m3
    else:
        # Fallback si no hay dato: Asumimos un 20% de volumen muerto
        vol_muerto_m3_real = vol_max_m3 * 0.20
        
    # Profundidad total del cono asumiendo V = 1/3 * A * h
    h_max_efectiva = 3.0 * (vol_max_m3 / area_max_m2) if area_max_m2 > 0 else 10.0
    cota_fondo = altitud - h_max_efectiva
    
    # Ecuaciones Dinámicas (Trasladadas al fondo local)
    def calcular_volumen_total(cota):
        h = max(0.0, cota - cota_fondo)
        return vol_max_m3 * ((h / h_max_efectiva)**3) if h_max_efectiva > 0 else 0
        
    def calcular_area_ha(cota):
        h = max(0.0, cota - cota_fondo)
        return (area_max_m2 * ((h / h_max_efectiva)**2)) / 10_000 if h_max_efectiva > 0 else 0

    def cota_desde_volumen(v_tot_m3):
        if vol_max_m3 == 0: return cota_fondo
        h = h_max_efectiva * ((max(0.0, v_tot_m3) / vol_max_m3) ** (1/3))
        return cota_fondo + h

    # Ecuaciones para mostrar en el Dashboard
    coef_v = vol_max_m3 / (h_max_efectiva**3) if h_max_efectiva > 0 else 0
    coef_a = area_max_m2 / (h_max_efectiva**2) if h_max_efectiva > 0 else 0
    eq_cav_vol = f"{coef_v:.1f}·h³"
    eq_cav_area = f"{coef_a:.1f}·h²"

    area_dinamica_ha = calcular_area_ha(cota_actual)
    
    # 3. Definición del Volumen Inicial Útil 
    volumen_total_inicial_m3 = calcular_volumen_total(cota_actual)
    
    # El volumen muerto (intocable) se fija por la Regla Segura (cota mínima)
    volumen_muerto_operativo_m3 = calcular_volumen_total(def_min_op)
    
    # Ajuste de calibración fina: Si el volumen muerto operativo difiere del de la BD, priorizamos la Cota Mínima.
    volumen_util_m3 = max(0.0, volumen_total_inicial_m3 - volumen_muerto_operativo_m3)
    
    area_cubierta_fija_ha = area_dinamica_ha * (pct_cobertura / 100.0)

    # 4. Flujos Fijos Diarios y Cálculo Termodinámico Base (Penman-Monteith)
    evap_dia, term_rad, term_aero, vpd, rn, P = calcular_penman(
        altitud, latitud, dia_ano, mod_tmax, mod_tmin, mod_rh, viento_2m, mod_rs, albedo_final
    )
    
    demanda_diaria_m3 = (poblacion_analisis * consumo_per_capita) / 1000.0
    escorrentia_diaria_m3 = (caudal_afluente_ls * 86400) / 1000.0
    
    evap_vol_dia_1_sin = evap_dia * area_dinamica_ha * 10
    factor_mit_real_dia_1 = factor_mit_base * min(1.0, area_cubierta_fija_ha / area_dinamica_ha) if area_dinamica_ha > 0 else 0
    evap_vol_dia_1_con = evap_vol_dia_1_sin * (1 - factor_mit_real_dia_1)
    
    perdida_vol_dia = evap_vol_dia_1_con 
    vol_salvado_dia = evap_vol_dia_1_sin - evap_vol_dia_1_con

    # ==============================================================
    # 🌀 BUCLE ITERATIVO (Vaciado del Volumen Útil)
    # ==============================================================
    max_dias_simulacion = max(365, dias_simulacion + 30)
    
    vol_util_iter_sin = volumen_util_m3
    vol_util_iter_con = volumen_util_m3
    
    serie_vol_sin = [vol_util_iter_sin]
    serie_vol_con = [vol_util_iter_con]
    
    dia_cero_sin = 9999
    dia_cero_con = 9999
    agua_salvada_acumulada = 0.0

    for dia in range(1, max_dias_simulacion + 1):
        # --- RUTA 1: SIN PROYECTO ---
        if vol_util_iter_sin > 0:
            # Se suma el volumen muerto para encontrar la cota real y calcular el área
            vol_tot_actual_sin = vol_util_iter_sin + volumen_muerto_operativo_m3
            cota_actual_sin = cota_desde_volumen(vol_tot_actual_sin)
            area_actual_sin = calcular_area_ha(cota_actual_sin)
            
            evap_vol_hoy_sin = evap_dia * area_actual_sin * 10
            flujo_neto_sin = escorrentia_diaria_m3 - (evap_vol_hoy_sin + demanda_diaria_m3)
            
            # 🚀 FIX: Se le pone un techo al llenado (El agua que sobra se vierte)
            vol_util_iter_sin = min((vol_max_m3 - volumen_muerto_operativo_m3), max(0.0, vol_util_iter_sin + flujo_neto_sin))
            if vol_util_iter_sin == 0 and dia_cero_sin == 9999:
                dia_cero_sin = dia
        
        serie_vol_sin.append(vol_util_iter_sin)

        # --- RUTA 2: CON PROYECTO ---
        if vol_util_iter_con > 0:
            vol_tot_actual_con = vol_util_iter_con + volumen_muerto_operativo_m3
            cota_actual_con = cota_desde_volumen(vol_tot_actual_con)
            area_actual_con = calcular_area_ha(cota_actual_con)
            
            fraccion_cubierta = min(1.0, area_cubierta_fija_ha / area_actual_con) if area_actual_con > 0 else 1.0
            mitigacion_efectiva = factor_mit_base * fraccion_cubierta
            
            evap_vol_hoy_base = evap_dia * area_actual_con * 10
            evap_vol_hoy_con = evap_vol_hoy_base * (1 - mitigacion_efectiva)
            flujo_neto_con = escorrentia_diaria_m3 - (evap_vol_hoy_con + demanda_diaria_m3)
            
            # 🚀 FIX: Techo de volumen máximo útil
            vol_util_iter_con = min((vol_max_m3 - volumen_muerto_operativo_m3), max(0.0, vol_util_iter_con + flujo_neto_con))
            if vol_util_iter_con == 0 and dia_cero_con == 9999:
                dia_cero_con = dia
                
            if dia <= dias_simulacion:
                agua_salvada_acumulada += (evap_vol_hoy_base - evap_vol_hoy_con)
                
        serie_vol_con.append(vol_util_iter_con)

    # 4. Métricas de Cierre
    dias_ganados = max(0, dia_cero_con - dia_cero_sin) if dia_cero_sin != 9999 else 0
    pob_15_dias = agua_salvada_acumulada / (consumo_per_capita * 15 / 1000.0) if consumo_per_capita > 0 else 0
    
    # 5. Métricas para el Dashboard Estático Superior
    evap_mitigada_dia = evap_dia * (1 - factor_mit_real_dia_1)
    piscinas_dia = perdida_vol_dia / 2500.0
    
    dias_escala = {"Día": 1, "Semana": 7, "Mes": 30, "Año": 365}[escala_temporal]
    demanda_litros_escala = poblacion_analisis * consumo_per_capita * dias_escala
    demanda_m3_escala = demanda_litros_escala / 1000.0
    piscinas_demanda = demanda_m3_escala / 2500.0
    carrotanques_demanda = demanda_m3_escala / 10.0
    
    evap_vol_escala = perdida_vol_dia * dias_escala
    caudal_evap_ls = (evap_vol_escala * 1000.0) / (dias_escala * 86400)
    pct_evap_vs_demanda = (evap_vol_escala / demanda_m3_escala) * 100 if demanda_m3_escala > 0 else 0

    # 🌧️ NUEVA MÉTRICA: Equivalencia en Megatanques SUDS de Crecidas (EDU / Alcaldía de Medellín)
    # Referencia técnica: Megatanque subterráneo tipo Primavera Norte / Gran Parque Medellín (~20,000 m³)
    cap_megatanque_suds_m3 = 20000.0
    megatanques_evap = evap_vol_escala / cap_megatanque_suds_m3
    megatanques_demanda = demanda_m3_escala / cap_megatanque_suds_m3

    # =========================================================================
    # 📍 CONTEXTO FÍSICO Y FINANCIERO DINÁMICO (Conectado a Supabase)
    # =========================================================================
    ubicacion_str = "Antioquia, Colombia"
    lat_str, lon_str = "6.25", "-75.50"
    ratio_bandeja = 0.0
    capex_neto = 0.0
    payback_str = "N/A"
    zona_vida = "N/A"
    
    if not df_embalses.empty and embalse_sel != "Personalizado":
        fila_ctx = df_embalses[df_embalses['Embalse'] == embalse_sel].iloc[0]
        ubicacion_str = str(fila_ctx.get('Ubicación', embalse_sel))
        lat_str = str(fila_ctx.get('Latitud', def_lat)).replace(',', '.')
        lon_str = str(fila_ctx.get('Longitud', -75.50)).replace(',', '.')
        
        v_max = float(fila_ctx.get('Volumen Máximo (Mm³)', 0))
        a_max = float(fila_ctx.get('Área Máxima (ha)', 1))
        ratio_bandeja = v_max / a_max if a_max > 0 else 0
        
        if altitud > 2000: zona_vida = "Bosque Húmedo Montano Bajo (bh-MB)"
        elif altitud > 1000: zona_vida = "Bosque Húmedo Premontano (bh-PM)"
        else: zona_vida = "Bosque Seco/Húmedo Tropical (bs-T / bh-T)"
        
        # 🚀 FIX: Calibración estricta de CAPEX basada en el Piloto Piedras Blancas
        mitigacion_str = str(mitigacion).lower() if 'mitigacion' in locals() else ""
        
        if "solar" in mitigacion_str or "fpv" in mitigacion_str:
            capex_neto = area_cubierta_fija_ha * 0.562 # $562k USD/ha (Fórmula Solar)
            payback_str = "3.1 - 4.5 Años"
        elif "bolas" in mitigacion_str:
            capex_neto = area_cubierta_fija_ha * 0.150 # $150k USD/ha (Retorna a ~$1M USD para 7-8 ha)
            payback_str = "6.5 - 7.5 Años (Hídrico)"
        elif "mallas" in mitigacion_str or "hexagonal" in mitigacion_str:
            capex_neto = area_cubierta_fija_ha * 0.190 # $190k USD/ha
            payback_str = "7.8 Años (Hídrico)"
        elif "monocapa" in mitigacion_str or "química" in mitigacion_str:
            capex_neto = area_cubierta_fija_ha * 0.050 
            payback_str = "Gasto Recurrente"
        else:
            capex_neto = 0.0
            payback_str = "N/A"
            
        # 🚀 FIX: Helper Tooltip HTML integrado en el div de Morfología
        st.markdown(f"""
        <div style='display: flex; justify-content: space-between; background-color: #f8f9fa; padding: 15px; border-radius: 8px; border-left: 5px solid #3498db; margin-bottom: 20px; font-size: 0.95em;'>
            <div><b>📍 Ubicación:</b> {ubicacion_str} ({float(lat_str):.2f}° N, {float(lon_str):.2f}° W)</div>
            <div><b>⛰️ Altitud / Zona:</b> {altitud:,.0f} msnm | {zona_vida}</div>
            <div title="Nota Técnica: Métrica de 'eficiencia morfológica' que permite entender qué embalses son similares a una 'bandeja' (mucha área, poca profundidad = alta evaporación) y cuáles son como un 'vaso' (poca área, mucha profundidad = baja evaporación relativa).">
                <b style="cursor: help; border-bottom: 1px dotted #3498db;">📐 Morfología:</b> Ratio {ratio_bandeja:.3f} Mm³/ha ℹ️
            </div>
            <div><b>💰 CAPEX Neto:</b> ${capex_neto:,.2f}M USD | Payback: {payback_str}</div>
        </div>
        """, unsafe_allow_html=True)

    k1, k2, k_piscina, k3, k4, k5, k6, k7 = st.columns(8)
    k1.metric("💧 Evap. Neta", f"{evap_mitigada_dia:.2f} mm/d", f"Base: {evap_dia:.2f}" if factor_mit > 0 else None, delta_color="inverse")
    k2.metric("📉 Pérdida Vol.", f"{perdida_vol_dia:,.0f} m³/d", "Diario", delta_color="off")
    k_piscina.metric("🏊‍♂ Escala Física", f"{piscinas_dia:,.1f}", "Pisc. Olímp/día (2500m³)", delta_color="off")
    k3.metric("🛡️ Agua Salvada", f"{vol_salvado_dia:,.0f} m³/d", f"{(factor_mit*100):.0f}% global" if factor_mit > 0 else "Sin mitigar")
    k4.metric("📦 Volumen Útil", f"{volumen_util_m3/1e6:,.2f} Mm³", f"Muerto: {volumen_muerto_operativo_m3/1e6:,.2f} Mm³", delta_color="off")
    k5.metric("📐 Área Dinámica", f"{area_dinamica_ha:,.0f} ha", f"Cota XM: {cota_actual:.0f}m", delta_color="off")
    k6.metric("📊 Curva V(z)", eq_cav_vol, "Volumen", delta_color="off")
    k7.metric("📊 Curva A(z)", eq_cav_area, "Área Espejo", delta_color="off")
    
    st.markdown("---")
    
    # --- DASHBOARD DE DEMANDA SOCIAL Y CONTRASTE FINANCIERO SUDS (8 Columnas) ---
    # Parámetros oficiales SUDS Primavera Norte (EDU / Alcaldía de Medellín):
    # Megatanque Villa Niza + complementarios = 1,200 m³ por $4,342 millones COP
    vol_tanque_suds_m3 = 1200.0
    costo_tanque_suds_mcop = 4342.0
    trm_ref = 4200.0
    
    tanques_suds_evap = evap_vol_escala / vol_tanque_suds_m3
    vol_salvado_escala = vol_salvado_dia * dias_escala
    tanques_suds_salvados = vol_salvado_escala / vol_tanque_suds_m3
    
    # FIX FORENSE: comparar siempre sobre el mismo horizonte temporal (volumen salvado en escala_temporal)
    vol_ref_comparacion = vol_salvado_escala if vol_salvado_escala > 0 else (evap_vol_escala * 0.30)
    tanques_ref_fin = vol_ref_comparacion / vol_tanque_suds_m3
    costo_equiv_suds_mcop = tanques_ref_fin * costo_tanque_suds_mcop
    capex_proy_mcop = capex_neto * trm_ref if capex_neto > 0 else (area_dinamica_ha * 0.40 * 0.150 * trm_ref)
    factor_ventaja_fin = (costo_equiv_suds_mcop / capex_proy_mcop) if capex_proy_mcop > 0 else 0.0

    st.markdown(f"#### 👥 Tensión Hídrica: Evaporación vs. Demanda y Contraste SUDS ({escala_temporal})")
    d1, d2, d_carro, d3, d_suds, d_fin_suds, d_caudal, d4 = st.columns(8)
    
    d1.metric("🚰 Demanda m³", f"{demanda_m3_escala:,.0f}", f"Pop: {poblacion_analisis:,} hab", delta_color="off")
    d2.metric("🏊‍♂️ Equivalencia", f"{piscinas_demanda:,.1f}", "Piscinas Olímpicas", delta_color="off")
    d_carro.metric("🚛 Equivalencia", f"{carrotanques_demanda:,.0f}", "Carrotanques 10 m³", delta_color="off")
    d3.metric("🌤️ Pérdida Evap.m³", f"{evap_vol_escala:,.0f}", f"Acumulado {escala_temporal}", delta_color="inverse")
    d_suds.metric(
        "🏟️ Tanques SUDS",
        f"{tanques_suds_evap:,.0f}",
        "Ref. Villa Niza (1.200 m³)",
        delta_color="off",
        help=(
            f"La pérdida por evaporación ({evap_vol_escala:,.0f} m³) equivale a vaciar {tanques_suds_evap:,.1f} veces "
            f"el megatanque subterráneo de Primavera Norte / Villa Niza (1,200 m³). "
            f"Con la mitigación actual se salvan {tanques_suds_salvados:,.1f} tanques en este período."
        )
    )
    d_fin_suds.metric(
        "💰 Ventaja vs. SUDS",
        f"{factor_ventaja_fin:,.1f}x <Costo",
        f"CAPEX ${capex_proy_mcop:,.0f}M vs ${costo_equiv_suds_mcop:,.0f}M",
        delta_color="normal",
        help=(
            f"El sistema de tanques SUDS de Primavera Norte (1,200 m³) cuesta ~$4,342 millones COP ($3.61M COP/m³). "
            f"Construir en tanques subterráneos los {vol_ref_comparacion:,.0f} m³ de reserva protegida costaría "
            f"~${costo_equiv_suds_mcop:,.0f} millones COP, frente a ~${capex_proy_mcop:,.0f} millones COP "
            f"(${capex_neto:,.2f}M USD) de este proyecto anti-evaporación."
        )
    )
    d_caudal.metric("💧 Caudal Fuga L/s", f"{caudal_evap_ls:,.1f}", "Continuo", delta_color="inverse")
    d4.metric("⚠️ Peso Evap. %", f"{pct_evap_vs_demanda:,.1f}", "% De la provisión", delta_color="inverse")

    with st.expander("💰 Evaluación Financiera Comparativa: Blindaje Anti-Evaporación vs. Infraestructura SUDS de Crecidas (Medellín - EDU)", expanded=False):
        st.markdown(f"""
        **Análisis de Costo-Efectividad por Metro Cúbico de Reserva Hídrica:**
        * **Referencia Oficial SUDS (Primavera Norte - Villa Niza):** El sistema de tanques subterráneos (**1.200 m³** de capacidad) tiene un costo directo de **~$4.342 millones COP** (**~$3,62 millones COP por cada m³ instalado**), dentro de una inversión urbana integral superior a **$216.000 millones COP**.
        * **Contraste con el Proyecto Anti-Evaporación ({embalse_sel}):** Con una inversión de **~${capex_proy_mcop:,.0f} millones COP** (`${capex_neto:,.2f}M USD`, prácticamente equivalente al costo de **un solo tanque SUDS de 1.200 m³**), el sellado evaporativo protege **{agua_salvada_acumulada:,.0f} m³** durante los **{dias_simulacion} días de estiaje** (**{agua_salvada_acumulada/vol_tanque_suds_m3:,.1f} megatanques de Villa Niza**) y **{vol_salvado_dia*365:,.0f} m³/año** (**{(vol_salvado_dia*365)/vol_tanque_suds_m3:,.1f} megatanques/año**).
        * **Ahorro de Capital (CAPEX Evitado):** Almacenar ese mismo volumen de estiaje mediante obra civil subterránea tipo SUDS exigiría invertir **~${costo_equiv_suds_mcop:,.0f} millones COP**, lo que hace al control de evaporación **{factor_ventaja_fin:,.1f} veces más eficiente en costo de capital por m³**.
        """)
        df_presupuestos_suds = pd.DataFrame({
            "Proyecto / Intervención": [
                f"🛡️ Blindaje Anti-Evaporación ({embalse_sel})",
                "🏟️ SUDS Primavera Norte (Cancha Villa Niza)",
                "🌳 Gran Parque Medellín (210.000 m²)",
                "✈️ Aeroparque Juan Pablo II (14.000 m²)",
                "🌊 Red de Parques Inundables y Tanques Menores"
            ],
            "Costo Específico Sistema Hidráulico / Tanques": [
                f"~${capex_proy_mcop:,.0f} millones COP (${capex_neto:,.2f}M USD)",
                "~$4.342 millones COP",
                "Integrado en obra civil del megaparque",
                "Integrado en complejo acuático y drenaje",
                "En etapa de planeación por punto crítico"
            ],
            "Inversión Total del Proyecto Integral": [
                f"~${capex_proy_mcop:,.0f} millones COP (0 predios requeridos)",
                ">$216.000 millones COP (hasta $258.000M con predios/diseños)",
                ">$195.000 millones COP",
                "~$100.000 millones COP (incluidos en Gran Parque)",
                "Sin cifra global asignada (EDU / SIF)"
            ],
            "Alcance Hidrológico y Detalles de la Inversión": [
                f"Salva {agua_salvada_acumulada:,.0f} m³ en estiaje ({dias_simulacion} d) y {vol_salvado_dia*365:,.0f} m³/año sobre vaso existente.",
                "Cubre el megatanque subterráneo de 1.200 m³ bajo la cancha Villa Niza y tanques complementarios.",
                "Integra el corredor deportivo y uno de los dos megatanques de retención pluvial más grandes de Medellín (21 ha).",
                "Intervención hidráulica de 14.000 m² para amortiguar escorrentía en la zona aledaña al aeropuerto Olaya Herrera.",
                "Retención de crecientes súbitas en La Alpujarra y corredores del río Medellín antes de saturar colectores."
            ]
        })
        st.dataframe(df_presupuestos_suds, width="stretch", hide_index=True)

    # =========================================================================
    # ⚡💰 NEXO AGUA-ENERGÍA: ENERGÍA NO GENERADA Y VENTAS EVITADAS
    # =========================================================================
    st.markdown("---")
    st.markdown(f"#### ⚡💰 Impacto Energético y Ventas Evitadas — Perfil: **{tipo_uso_embalse}** ({escala_temporal})")

    # 1. Fracciones de volumen evaporado y salvado según uso
    vol_evap_agua = evap_vol_escala * (pct_uso_agua / 100.0)
    vol_evap_ener = evap_vol_escala * (pct_uso_energia / 100.0)

    vol_salv_agua = vol_salvado_escala * (pct_uso_agua / 100.0)
    vol_salv_ener = vol_salvado_escala * (pct_uso_energia / 100.0)

    # 2. Energía dejada de producir (MWh) y hogares equivalentes (160 kWh/mes por hogar)
    energia_perdida_mwh = (vol_evap_ener * fc_energia) / 1000.0
    energia_salvada_mwh = (vol_salv_ener * fc_energia) / 1000.0
    hogares_sin_energia = (energia_perdida_mwh * 1000.0) / (160.0 * (dias_escala / 30.0)) if dias_escala > 0 else 0.0

    # 3. Ventas evitadas (Lucro Cesante) en Millones de COP y USD
    ventas_evitadas_agua_mcop = (vol_evap_agua * tarifa_agua_cop) / 1e6
    ventas_evitadas_ener_mcop = (energia_perdida_mwh * 1000.0 * precio_energia_cop) / 1e6
    lucro_cesante_total_mcop = ventas_evitadas_agua_mcop + ventas_evitadas_ener_mcop
    lucro_cesante_total_musd = lucro_cesante_total_mcop / trm_ref

    # 4. Ingresos recuperados gracias a la mitigación seleccionada (+ generación solar FPV si aplica)
    energia_fpv_mwh = 0.0
    if "solar" in str(mitigacion).lower() or "fpv" in str(mitigacion).lower():
        mwp_sim = area_cubierta_fija_ha * 0.85
        energia_fpv_mwh = (mwp_sim * 1450.0 * 1.10) * (dias_escala / 365.0)
    ingresos_recup_agua_mcop = (vol_salv_agua * tarifa_agua_cop) / 1e6
    ingresos_recup_ener_mcop = ((energia_salvada_mwh + energia_fpv_mwh) * 1000.0 * precio_energia_cop) / 1e6
    ingresos_recup_total_mcop = ingresos_recup_agua_mcop + ingresos_recup_ener_mcop

    # Payback financiero directo (anualizado)
    ingresos_recup_anual_mcop = ingresos_recup_total_mcop * (365.0 / dias_escala) if dias_escala > 0 else 0.0
    payback_comercial = (capex_proy_mcop / ingresos_recup_anual_mcop) if (capex_proy_mcop > 0 and ingresos_recup_anual_mcop > 0) else 0.0

    e1, e2, e3, e4, e5 = st.columns(5)
    e1.metric(
        "⚡ Energía No Generada",
        f"{energia_perdida_mwh:,.1f} MWh",
        f"≈ {hogares_sin_energia:,.0f} hogares ({escala_temporal})" if energia_perdida_mwh > 0 else "Uso exclusivo acueducto",
        delta_color="inverse" if energia_perdida_mwh > 0 else "off"
    )
    e2.metric(
        "💸 Ventas Evitadas (Energía)",
        f"${ventas_evitadas_ener_mcop:,.0f}M COP",
        f"FC: {fc_energia:.2f} kWh/m³" if pct_uso_energia > 0 else "N/A",
        delta_color="inverse" if ventas_evitadas_ener_mcop > 0 else "off"
    )
    e3.metric(
        "🚰 Ventas Evitadas (Agua)",
        f"${ventas_evitadas_agua_mcop:,.0f}M COP",
        f"{pct_uso_agua}% Acueducto" if pct_uso_agua > 0 else "N/A",
        delta_color="inverse" if ventas_evitadas_agua_mcop > 0 else "off"
    )
    e4.metric(
        "📉 Lucro Cesante Total",
        f"${lucro_cesante_total_mcop:,.0f}M COP",
        f"USD ${lucro_cesante_total_musd:,.2f}M",
        delta_color="inverse"
    )
    e5.metric(
        "🛡️ Ingresos Recuperados",
        f"${ingresos_recup_total_mcop:,.0f}M COP",
        f"Payback: {payback_comercial:.1f} años" if payback_comercial > 0 else "Activa una mitigación",
        delta_color="normal" if ingresos_recup_total_mcop > 0 else "off"
    )    
    
    # =========================================================================
    # 🚨 DASHBOARD ALERTA TEMPRANA Y CURVAS DE AGOTAMIENTO (BASE ÚTIL)
    # =========================================================================
    st.markdown("#### 🚨 Alerta Temprana: Proyección de Agotamiento y Resiliencia Social")
    c_zero1, c_zero2, c_zero3, c_zero4 = st.columns(4)
    
    txt_cero_sin = f"{dia_cero_sin:,.0f} Días" if dia_cero_sin != 9999 else "Estable ⚖️"
    txt_cero_con = f"{dia_cero_con:,.0f} Días" if dia_cero_con != 9999 else "Estable ⚖️"
    txt_delta = f"+{dias_ganados:,.0f} Días Extra" if dias_ganados > 0 else "Equilibrio"
    
    c_zero1.metric("⏳ Día Cero (Sin Proyecto)", txt_cero_sin, "Agotamiento Vol Útil", delta_color="inverse" if dia_cero_sin != 9999 else "normal")
    c_zero2.metric("🛡️ Día Cero (Con Mitigación)", txt_cero_con, txt_delta, delta_color="normal")
    
    # 🚀 FIX APLICADO: Usamos 'agua_salvada_acumulada' que proviene del bucle iterativo
    c_zero3.metric(f"💧 Agua Salvada ({dias_simulacion} días)", f"{agua_salvada_acumulada:,.0f} m³", f"+ Escorrentía {caudal_afluente_ls} L/s", delta_color="off")
    
    c_zero4.metric("👥 Impacto Social (Reserva)", f"{pob_15_dias:,.0f} Hab", "Abastecidos por 15 días extra", delta_color="normal")
    
    # --- Gráfico Interactivo de Caída (Curva Diferencial de Agotamiento) ---
    limite_visual_dias = min(max_dias_simulacion, max(dias_simulacion, (dia_cero_con if dia_cero_con != 9999 else 180) + 15))
    
    df_agotamiento = pd.DataFrame({
        "Día": list(range(limite_visual_dias + 1)) * 2,
        "Volumen Útil (m³)": serie_vol_sin[:limite_visual_dias + 1] + serie_vol_con[:limite_visual_dias + 1],
        "Escenario": ["1. Sin Intervención"] * (limite_visual_dias + 1) + ["2. Con Proyecto (Mitigado)"] * (limite_visual_dias + 1)
    })
    
    fig_agotamiento = px.line(
        df_agotamiento, x="Día", y="Volumen Útil (m³)", color="Escenario", 
        color_discrete_map={"1. Sin Intervención": "#e74c3c", "2. Con Proyecto (Mitigado)": "#10b981"},
        title=f"Curvas de Agotamiento No Lineal (Modelado Iterativo de Contracción de Área)"
    )
    fig_agotamiento.add_hline(
        y=0, line_dash="dash", line_color="#333333",
        annotation_text="Límite Vol. Útil (Día Cero)",
        annotation_position="top right"
    )
    fig_agotamiento.update_layout(
        height=420,
        title=dict(y=0.96, yanchor="top"),
        xaxis=dict(title=dict(text="Día", standoff=8)),
        margin=dict(t=55, b=95, l=10, r=15),
        legend=dict(orientation="h", yanchor="top", y=-0.23, xanchor="center", x=0.5, font=dict(size=10))
    )
    
    st.plotly_chart(fig_agotamiento, width="stretch")
    st.markdown("---")

    # =========================================================================
    # 📐 CURVAS BATIMÉTRICAS TEÓRICAS (CAV)
    # =========================================================================
    st.markdown("#### 📐 Curvas Batimétricas Teóricas (Área y Volumen vs. Cota)")
    
    import numpy as np
    import plotly.express as px
    import pandas as pd
    
    # Generamos 50 puntos desde el fondo del embalse hasta la cota máxima
    cotas_plot = np.linspace(cota_fondo, altitud, 50)
    vol_tot_plot = [calcular_volumen_total(c) for c in cotas_plot]
    vol_util_plot = [max(0.0, v - volumen_muerto_operativo_m3) for v in vol_tot_plot]
    area_plot_m2 = [calcular_area_ha(c) * 10000 for c in cotas_plot]
    
    df_cav = pd.DataFrame({
        "Cota (msnm)": cotas_plot,
        "Volumen Total (m³)": vol_tot_plot,
        "Volumen Útil (m³)": vol_util_plot,
        "Área (m²)": area_plot_m2
    })
    
    col_cav1, col_cav2 = st.columns(2)
    
    with col_cav1:
        fig_v = px.line(df_cav, x="Cota (msnm)", y=["Volumen Total (m³)", "Volumen Útil (m³)"], 
                        title=f"Curva Volumen-Cota<br><sup>{eq_cav_vol}</sup>")
        fig_v.add_vline(x=def_min_op, line_dash="dash", line_color="#e74c3c", annotation_text="Nivel Mín. Op.", annotation_position="top left")
        fig_v.add_vline(x=cota_actual, line_dash="dot", line_color="#2ecc71", annotation_text="Nivel Actual", annotation_position="top right")
        fig_v.update_traces(line_width=3)
        fig_v.update_layout(
            height=380,
            margin=dict(t=70, b=95, l=10, r=15),
            xaxis=dict(title=dict(text="Cota (msnm)", standoff=8)),
            legend=dict(orientation="h", yanchor="top", y=-0.30, xanchor="center", x=0.5, title_text="", font=dict(size=10))
        )

        st.plotly_chart(fig_v, width="stretch")
        
    with col_cav2:
        fig_a = px.line(df_cav, x="Cota (msnm)", y="Área (m²)", 
                        title=f"Curva Área-Cota<br><sup>{eq_cav_area}</sup>")
        fig_a.add_vline(x=def_min_op, line_dash="dash", line_color="#e74c3c", annotation_text="Nivel Mín. Op.", annotation_position="top left")
        fig_a.add_vline(x=cota_actual, line_dash="dot", line_color="#2ecc71", annotation_text="Nivel Actual", annotation_position="top right")
        fig_a.update_traces(line_color="#e67e22", line_width=3)
        fig_a.update_layout(
            height=380,
            margin=dict(t=70, b=95, l=10, r=15),
            xaxis=dict(title=dict(text="Cota (msnm)", standoff=8))
        )

        st.plotly_chart(fig_a, width="stretch")

    col_izq, col_der = st.columns(2)
    with col_izq:
        st.markdown("#### 1. Motores del Flujo Evaporativo")
        
        # Cálculos de traducción anual para la gráfica
        suma_terms = term_rad + term_aero
        pct_rad = term_rad / suma_terms if suma_terms > 0 else 0
        pct_aero = term_aero / suma_terms if suma_terms > 0 else 0
        
        vol_anual_litros = perdida_vol_dia * 365 * 1000
        litros_rad = vol_anual_litros * pct_rad
        litros_aero = vol_anual_litros * pct_aero
        
        consumo_anual_pc = consumo_per_capita * 365
        personas_rad = litros_rad / consumo_anual_pc if consumo_anual_pc > 0 else 0
        personas_aero = litros_aero / consumo_anual_pc if consumo_anual_pc > 0 else 0

        fig_pie = go.Figure(data=[go.Pie(
            labels=['Motor Radiativo (Solar)', 'Motor Aerodinámico (Viento/VPD)'],
            values=[max(0, term_rad), max(0, term_aero)],
            hole=.4, marker_colors=['#FF9900', '#3399FF'],
            # Agregamos los datos customizados para mostrarlos al pasar el ratón
            customdata=[
                [f"{litros_rad:,.0f} L/Año", f"{personas_rad:,.0f} Hab"],
                [f"{litros_aero:,.0f} L/Año", f"{personas_aero:,.0f} Hab"]
            ],
            hovertemplate="<b>%{label}</b><br>Impacto: %{percent}<br>Equivale a: %{customdata[0]}<br>Abastecería a: %{customdata[1]}<extra></extra>"
        )])
        fig_pie.update_layout(margin=dict(t=10, b=10, l=0, r=0), height=300)
        st.plotly_chart(fig_pie, width="stretch")
        st.caption(f"💡 **Costo Social Anual:** La evaporación impulsada por radiación equivaldría al abastecimiento anual de **{personas_rad:,.0f} personas**. La evaporación por viento al de **{personas_aero:,.0f} personas**.")

    with col_der:
        st.markdown("#### 2. Radiografía Regional de Pérdidas")
        tipo_grafico = st.radio(
            "Métrica de Análisis",
            [
                "Pérdidas Absolutas (m³/día)",
                "Impacto Relativo (% del Volumen Útil/día)",
                f"💸 Lucro Cesante (M COP / {escala_temporal})"
            ],
            horizontal=True
        )
        
        if not df_embalses.empty:
            nombres, valores = [], []
            for _, row in df_embalses.iterrows():
                e_nom = row['Embalse']
                e_alt = float(row.get('Altura Promedio Cota Máx (msnm)', 2150.0))
                e_area = float(row.get('Área Máxima (ha)', 100.0))
                e_vol = float(row.get('Volumen Útil (Mm³)', 1.0))
                if e_vol == 0: e_vol = 1.0 
                e_lat = latitudes.get(e_nom, 6.28)
                
                e_evap, _, _, _, _, _ = calcular_penman(e_alt, e_lat, dia_ano, mod_tmax, mod_tmin, mod_rh, viento_2m, mod_rs, albedo_final)
                e_perdida = (e_evap * (1 - factor_mit)) * e_area * 10
                
                nombres.append(e_nom)
                if "Absolutas" in tipo_grafico:
                    valores.append(e_perdida)
                elif "Relativo" in tipo_grafico:
                    impacto_pct = (e_perdida / (e_vol * 1_000_000)) * 100
                    valores.append(impacto_pct)
                else:
                    # Lucro Cesante por embalse según su perfil (Acueducto / Energía / Mixto)
                    _, e_fc, e_pct_agua = PERFIL_EMBALSES.get(e_nom, ("Mixto", 1.00, 50))
                    e_vol_escala = e_perdida * dias_escala
                    e_v_agua = e_vol_escala * (e_pct_agua / 100.0)
                    e_v_ener = e_vol_escala * ((100 - e_pct_agua) / 100.0)
                    lucro_mcop = ((e_v_agua * tarifa_agua_cop) + (e_v_ener * e_fc * precio_energia_cop)) / 1e6
                    valores.append(lucro_mcop)
                
            if "Absolutas" in tipo_grafico:
                eje_x_title, formato_texto, escala_color = 'Pérdida (m³/día)', '.2s', 'Reds'
            elif "Relativo" in tipo_grafico:
                eje_x_title, formato_texto, escala_color = 'Pérdida (% Vol. Útil)', '.3f', 'Reds'
            else:
                eje_x_title, formato_texto, escala_color = f'Lucro Cesante (M COP / {escala_temporal})', ',.0f', 'OrRd'

            df_reg = pd.DataFrame({'Embalse': nombres, eje_x_title: valores}).sort_values(eje_x_title, ascending=True)
            
            fig_bar = px.bar(
                df_reg, x=eje_x_title, y='Embalse', orientation='h',
                text_auto=formato_texto, color=eje_x_title, color_continuous_scale=escala_color
            )
            fig_bar.update_layout(margin=dict(t=10, b=0, l=0, r=0), height=310, coloraxis_showscale=False)
            st.plotly_chart(fig_bar, width="stretch")
        else:
            st.info("Carga la base de datos para ver la comparativa regional.")

    st.markdown("---")
    
    c_anual, c_mitig = st.columns(2)
    with c_anual:
        st.markdown(f"#### 3. Ciclo Hidrológico Anual: {embalse_sel}")
        st.caption("Proyección asumiendo el clima base sostenido, modulado por la declinación solar.")
        
        dias_mes = [15, 45, 74, 105, 135, 166, 196, 227, 258, 288, 319, 349]
        meses = ['Ene', 'Feb', 'Mar', 'Abr', 'May', 'Jun', 'Jul', 'Ago', 'Sep', 'Oct', 'Nov', 'Dic']
        dias_por_mes = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
        
        vols_mensuales, vols_acumulados, acum = [], [], 0
        
        for d, d_mes in zip(dias_mes, dias_por_mes):
            ev, _, _, _, _, _ = calcular_penman(altitud, latitud, d, mod_tmax, mod_tmin, mod_rh, viento_2m, mod_rs, albedo_final)
            vol_m = (ev * (1 - factor_mit)) * area_dinamica_ha * 10 * d_mes
            vols_mensuales.append(vol_m)
            acum += vol_m
            vols_acumulados.append(acum)
            
        fig_anual = make_subplots(specs=[[{"secondary_y": True}]])
        fig_anual.add_trace(go.Bar(x=meses, y=vols_mensuales, name="Pérdida Mes", marker_color='#3498db'), secondary_y=False)
        fig_anual.add_trace(go.Scatter(x=meses, y=vols_acumulados, name="Acumulado", line=dict(color='#e74c3c', width=3)), secondary_y=True)
        
        fig_anual.update_layout(
            height=370,
            margin=dict(t=45, b=75, l=10, r=15),
            legend=dict(orientation="h", yanchor="top", y=-0.20, xanchor="center", x=0.5, font=dict(size=10))
        )

        st.plotly_chart(fig_anual, width="stretch")

    with c_mitig:
        st.markdown("#### 4. Evaluación de Alternativas de Mitigación")
        st.caption("Comparativa de agua salvada (m³/día) vs. Índice de costo relativo para cada tecnología.")
        
        evap_base, _, _, _, _, _ = calcular_penman(altitud, latitud, dia_ano, mod_tmax, mod_tmin, mod_rh, viento_2m, mod_rs, albedo_final)
        vol_perdida_base = evap_base * area_dinamica_ha * 10
        
        techs = ["Bolas de Sombra", "Solares Flotantes", "Mallas de Sombreo", "Monocapas Químicas"]
        reds = [0.85, 0.50, 0.75, 0.25]
        costos = [4.0, 5.0, 3.5, 1.0] 
        agua_salvada = [vol_perdida_base * r for r in reds]
        
        df_mit = pd.DataFrame({'Tecnología': techs, 'Agua Salvada (m³)': agua_salvada, 'Índice de Costo': costos})
        df_mit = df_mit.sort_values('Agua Salvada (m³)', ascending=True)
        
        fig_scatter = px.scatter(df_mit, x='Índice de Costo', y='Agua Salvada (m³)', color='Tecnología', size='Agua Salvada (m³)', text='Tecnología', size_max=40)
        fig_scatter.update_traces(textposition='bottom center')
        fig_scatter.update_layout(height=320, margin=dict(t=30, b=10, l=0, r=0), showlegend=False, xaxis=dict(range=[0, 6], title="Costo Relativo (1=Bajo, 5=Muy Alto)"))
        st.plotly_chart(fig_scatter, width="stretch")

# -----------------------------------------
# PESTAÑA 5: Telemetría XM (Últimos 6 Meses)
# -----------------------------------------
with tab5:
    st.header("📡 Telemetría XM: Dinámica Real del Embalse (Últimos 180 Días)")
    st.markdown("Conexión en vivo al portal de datos del Sistema Interconectado Nacional (XM S.A. E.S.P.) para extraer la curva real histórica.")
    
    if st.button("📡 Conectar con Servidores XM y Descargar Curva Real", type="primary"):
        
        if "Personalizado" in embalse_sel:
            st.warning("⚠️ XM no tiene registros para un embalse 'Personalizado'. Selecciona un embalse en el menú lateral.")
            
        elif any(acueducto in embalse_sel.upper() for acueducto in ["LA FE", "PIEDRAS BLANCAS"]):
            st.info(f"ℹ️ **{embalse_sel}** es un embalse de uso exclusivo para acueducto y potabilización (EPM). Al no generar energía para el Sistema Interconectado Nacional, no reporta telemetría a XM.")
            
        else:
            with st.spinner("Descargando catálogo y estableciendo conexión segura con XM..."):
                try:
                    import datetime as dt
                    from pydataxm import *
                    import plotly.express as px
                    import re
                    
                    api_xm = pydataxm.ReadDB()
                    end_date = dt.date.today() - dt.timedelta(days=5)
                    # 🚀 MODIFICADO: Retrocedemos 180 días en la consulta
                    start_date = end_date - dt.timedelta(days=180) 
                    
                    cat = api_xm.get_collections()
                    metric_id_volumen = "VolUtil"
                    
                    if not cat.empty:
                        filtro = cat[cat['MetricName'].str.contains('Volumen', case=False, na=False) & 
                                     cat['MetricName'].str.contains('til', case=False, na=False)]
                        if not filtro.empty:
                            metric_id_volumen = filtro.iloc[0]['MetricId']
                    
                    df_xm = api_xm.request_data(metric_id_volumen, "Embalse", start_date, end_date)
                    
                    if not df_xm.empty:
                        col_name = next((c for c in df_xm.columns if 'NAME' in c.upper() or 'SISTEMA' in c.upper()), None)
                        col_date = next((c for c in df_xm.columns if 'DATE' in c.upper() or 'FECHA' in c.upper()), None)
                        col_value = next((c for c in df_xm.columns if 'VALUE' in c.upper() or 'VALOR' in c.upper()), None)
                        
                        if col_name and col_date and col_value:
                            nombre_sel_limpio = embalse_sel.upper().strip()
                            homologacion_xm = {
                                "GUATAPÉ (EL PEÑOL)": "PENOL",
                                "GUATAPE (EL PEÑOL)": "PENOL",
                                "HIDROITUANGO": "ITUANGO",
                                "SAN CARLOS": "PUNCHINA",
                                "RIOGRANDE II": "RIOGRANDE2",
                                "JAGUAS": "SAN LORENZO",
                                "PLAYAS": "PLAYAS",
                                "PORCE II": "PORCE II",
                                "PORCE III": "PORCE III",
                                "MIRAFLORES": "MIRAFLORES",
                                "TRONERAS": "TRONERAS"
                            }
                            
                            nombre_buscar = homologacion_xm.get(nombre_sel_limpio, nombre_sel_limpio)
                            df_filtrado = df_xm[df_xm[col_name].str.strip().str.upper() == nombre_buscar].copy()
                            if df_filtrado.empty:
                                df_filtrado = df_xm[df_xm[col_name].str.contains(nombre_buscar, na=False, case=False)].copy()
                            
                            if not df_filtrado.empty:
                                df_filtrado[col_date] = pd.to_datetime(df_filtrado[col_date])
                                df_filtrado = df_filtrado.sort_values(col_date)
                                
                                # 🚀 CÁLCULOS CAV (Sincronización Total de Escalas a Metros Cúbicos)
                                fila_tech = df_embalses[df_embalses['Embalse'] == embalse_sel].iloc[0]
                                v_max_m3 = float(fila_tech.get('Volumen Máximo (Mm³)', 0)) * 1_000_000
                                cota_max = float(fila_tech.get('Altura Promedio Cota Máx (msnm)', 1))
                                cota_min = float(fila_tech.get('Nivel Mínimo Operación / Regla Segura (msnm)', 0))
                                
                                # Polinomio CAV calibrado al fondo local: V(h) = Vmax * (h / h_max)^3
                                area_max_xm_m2 = float(fila_tech.get('Área Máxima (ha)', 100.0)) * 10_000.0
                                h_max_xm = 3.0 * (v_max_m3 / area_max_xm_m2) if area_max_xm_m2 > 0 else 30.0
                                cota_fondo_xm = cota_max - h_max_xm
                                def _vol_cav_xm(z_cota):
                                    h_loc = max(0.0, float(z_cota) - cota_fondo_xm)
                                    return v_max_m3 * ((h_loc / h_max_xm) ** 3) if h_max_xm > 0 else 0.0

                                vol_regla_segura = _vol_cav_xm(cota_min) if cota_min > 0 else (v_max_m3 * 0.15)

                                cota_cap, vol_captacion = None, None
                                raw_cap = str(fila_tech.get('Altura / Cota de Captación (msnm o Niveles)', ''))
                                match_cap = re.search(r'\d+(\.\d+)?', raw_cap)
                                if match_cap:
                                    val_num = float(match_cap.group())
                                    if val_num > 200:
                                        cota_cap = val_num
                                        vol_captacion = _vol_cav_xm(cota_cap)

                                vol_actual_total = _vol_cav_xm(cota_actual)
                                vol_actual_util = max(0.0, vol_actual_total - vol_regla_segura)
                                ultimo_vol_xm = float(df_filtrado[col_value].iloc[-1])

                                if ultimo_vol_xm > 0 and vol_actual_util > 0:
                                    factor = vol_actual_util / ultimo_vol_xm
                                else:
                                    v_util_m3 = float(fila_tech.get('Volumen Útil (Mm³)', 10)) * 1_000_000
                                    max_xm = float(df_filtrado[col_value].max())
                                    factor = (v_util_m3 / max_xm) if max_xm > 0 else 1.0

                                df_filtrado['Vol_Total_m3'] = vol_regla_segura + (df_filtrado[col_value] * factor)
                                df_filtrado['Cota_m'] = cota_fondo_xm + h_max_xm * ((df_filtrado['Vol_Total_m3'].clip(lower=0.0) / v_max_m3) ** (1.0 / 3.0)) if v_max_m3 > 0 else cota_fondo_xm
                                
                                # Renderizar Gráfico con Doble Eje (Subplots)
                                from plotly.subplots import make_subplots
                                fig_xm = make_subplots(specs=[[{"secondary_y": True}]])
                                
                                # Trazo 1: Volumen (Eje Y Primario - Izquierda)
                                fig_xm.add_trace(
                                    go.Scatter(x=df_filtrado[col_date], y=df_filtrado['Vol_Total_m3'], 
                                               fill='tozeroy', name='Volumen (m³)',
                                               line=dict(color='#3498db', width=3), fillcolor='rgba(52, 152, 219, 0.2)'),
                                    secondary_y=False
                                )
                                
                                # Trazo 2: Cota (Eje Y Secundario - Derecha)
                                fig_xm.add_trace(
                                    go.Scatter(x=df_filtrado[col_date], y=df_filtrado['Cota_m'], 
                                               name='Cota (msnm)',
                                               line=dict(color='#2ecc71', width=2, dash='dot')),
                                    secondary_y=True
                                )
                                
                                # Configuración de Ejes y Leyendas (con margen limpio para evitar choques)
                                fig_xm.update_layout(
                                    title=dict(text=f"Evolución del Volumen y Cota Operativa: {embalse_sel}", y=0.96, yanchor="top"),
                                    height=530,
                                    margin=dict(t=105, b=95, l=10, r=15),
                                    legend=dict(orientation="h", yanchor="top", y=-0.16, xanchor="center", x=0.5, font=dict(size=10))
                                )
                                fig_xm.update_yaxes(title_text="Volumen Calculado (m³)", secondary_y=False)
                                fig_xm.update_yaxes(title_text="Cota Equivalente (msnm)", secondary_y=True)
                                
                                # Selector de Meses despejado arriba a la izquierda
                                fig_xm.update_xaxes(
                                    rangeselector=dict(
                                        buttons=list([
                                            dict(count=1, label="1 Mes", step="month", stepmode="backward"),
                                            dict(count=2, label="2 Meses", step="month", stepmode="backward"),
                                            dict(count=3, label="3 Meses", step="month", stepmode="backward"),
                                            dict(count=4, label="4 Meses", step="month", stepmode="backward"),
                                            dict(count=5, label="5 Meses", step="month", stepmode="backward"),
                                            dict(step="all", label="6 Meses (Todo)")
                                        ]),
                                        y=1.02, yanchor="bottom",
                                        x=0.0, xanchor="left",
                                        bgcolor="#f8f9fa",
                                        activecolor="#3498db",
                                        bordercolor="#d3d3d3",
                                        borderwidth=1
                                    ),
                                    type="date"
                                )

                                
                                # Líneas de Referencia directamente sobre el eje de Cotas (secondary_y=True)
                                x_extremos = [df_filtrado[col_date].min(), df_filtrado[col_date].max()]
                                if cota_min > 0:
                                    fig_xm.add_trace(
                                        go.Scatter(
                                            x=x_extremos,
                                            y=[cota_min, cota_min],
                                            mode="lines",
                                            name=f"Regla Segura / Mín. Op. ({cota_min:,.0f} msnm)",
                                            line=dict(color="#e74c3c", width=2, dash="dash")
                                        ),
                                        secondary_y=True
                                    )
                                if cota_cap is not None and cota_cap > 0:
                                    fig_xm.add_trace(
                                        go.Scatter(
                                            x=x_extremos,
                                            y=[cota_cap, cota_cap],
                                            mode="lines",
                                            name=f"Cota de Captación ({cota_cap:,.0f} msnm)",
                                            line=dict(color="#f39c12", width=2, dash="dot")
                                        ),
                                        secondary_y=True
                                    )

                                st.plotly_chart(fig_xm, width="stretch")
                                
                                ultimo_vol_final = df_filtrado['Vol_Total_m3'].iloc[-1]
                                ultima_fecha = df_filtrado[col_date].iloc[-1].strftime('%Y-%m-%d')
                                st.success(f"✅ ¡Sincronización Exitosa! Volumen Total proyectado al {ultima_fecha}: **{ultimo_vol_final/1e6:,.1f} Millones de m³**.")
                                
                                # 📋 Ficha Técnica Oficial (6 Columnas)
                                st.markdown("---")
                                st.markdown(f"#### 📋 Ficha Técnica Oficial: {embalse_sel}")
                                
                                f1, f2, f3, f4, f5, f6 = st.columns(6)
                                f1.metric("📐 Área Máxima", f"{float(fila_tech.get('Área Máxima (ha)', 0)):,.0f} ha")
                                f2.metric("📉 Var. Espejo", f"{float(fila_tech.get('Variación Espejo (ha)', 0)):,.0f} ha")
                                f3.metric("📦 Vol. Máx Total", f"{float(fila_tech.get('Volumen Máximo (Mm³)', 0)):,.1f} Mm³")
                                f4.metric("⚓ Mín. Operativo", f"{cota_min:,.0f} msnm")
                                f5.metric("📏 Prof. Máxima", f"{float(fila_tech.get('Profundidad Máxima (m)', 0)):,.1f} m")
                                
                                captacion_txt = str(fila_tech.get('Lugar de Captación', 'N/A'))
                                if captacion_txt.lower() == 'nan': captacion_txt = 'N/A'
                                f6.metric("🚰 Estructura", captacion_txt[:25] + ("..." if len(captacion_txt)>25 else ""))

                            else:
                                st.warning(f"⚠️ No se encontraron registros bajo el identificador '{nombre_buscar}'.")
                        else:
                            st.error("No se pudo interpretar el formato de XM.")
                    else:
                        st.error(f"El servidor XM no devolvió datos para la métrica.")
                        
                except Exception as e:
                    st.error(f"❌ Error de conexión o procesamiento: {e}")

    st.markdown("---")
    st.markdown("#### 🏞️ Pulso Regional de Reservas y Aportes (Sinergox / XM — Antioquia y SIN)")
    st.caption(
        "Indicadores de contexto del Sistema Interconectado Nacional (SIN) y región Antioquia "
        "(volumen útil energético en GWh, % de reserva y aportes hídricos frente a la media histórica)."
    )

    @st.cache_data(ttl=14400, show_spinner=False)
    def obtener_pulso_sinergox_xm():
        """
        Consulta de forma resiliente las reservas útiles energéticas y aportes hídricos
        en XM vía pydataxm usando búsqueda dinámica en el catálogo oficial.
        """
        import datetime as dt
        resumen = {
            "disponible": False,
            "reserva_sin_gwh": None,
            "aporte_sin_gwh_dia": None,
            "embalses_ant": [],
            "fecha_corte": None
        }
        try:
            from pydataxm import pydataxm
            api_xm = pydataxm.ReadDB()
            fecha_fin = dt.date.today() - dt.timedelta(days=2)
            fecha_ini = fecha_fin - dt.timedelta(days=20)

            cat = api_xm.get_collections()
            if cat is None or cat.empty:
                return resumen

            col_metric_id = next((c for c in cat.columns if "METRICID" in c.upper() or "ID" in c.upper()), "MetricId")
            col_metric_name = next((c for c in cat.columns if "METRICNAME" in c.upper() or "NAME" in c.upper()), "MetricName")
            col_entity = next((c for c in cat.columns if "ENTITY" in c.upper()), None)

            # 1. Buscar métrica de Volumen Útil Energético por Embalse
            mask_vol = cat[col_metric_name].astype(str).str.contains("Volumen", case=False, na=False) & cat[col_metric_name].astype(str).str.contains("til", case=False, na=False)
            if col_entity:
                mask_vol_ent = mask_vol & cat[col_entity].astype(str).str.contains("Embalse", case=False, na=False)
                df_m_vol = cat[mask_vol_ent] if mask_vol_ent.any() else cat[mask_vol]
            else:
                df_m_vol = cat[mask_vol]

            if not df_m_vol.empty:
                metric_vol = str(df_m_vol.iloc[0][col_metric_id]).strip()
                ent_vol = str(df_m_vol.iloc[0][col_entity]).strip() if col_entity and pd.notna(df_m_vol.iloc[0][col_entity]) else "Embalse"
                df_res = api_xm.request_data(metric_vol, ent_vol, fecha_ini, fecha_fin)

                if df_res is not None and not df_res.empty:
                    col_f = next((c for c in df_res.columns if "DATE" in c.upper() or "FECHA" in c.upper()), None)
                    col_n = next((c for c in df_res.columns if "NAME" in c.upper() or "NOMBRE" in c.upper() or "SISTEMA" in c.upper() or "RESOURCE" in c.upper()), None)
                    col_v = next((c for c in df_res.columns if "VALUE" in c.upper() or "VALOR" in c.upper()), None)
                    if col_f and col_v:
                        df_res[col_f] = pd.to_datetime(df_res[col_f], errors="coerce")
                        df_res[col_v] = pd.to_numeric(df_res[col_v], errors="coerce")
                        df_res = df_res.dropna(subset=[col_f, col_v]).sort_values(col_f)
                        if not df_res.empty:
                            ult_f = df_res[col_f].max()
                            df_ult = df_res[df_res[col_f] == ult_f]
                            tot_raw = float(df_ult[col_v].sum())
                            tot_gwh = (tot_raw / 1e6) if tot_raw > 50000 else tot_raw

                            obj_ant = ["PENOL", "ITUANGO", "PORCE II", "PORCE III", "PLAYAS", "RIOGRANDE2", "SAN LORENZO", "PUNCHINA", "TRONERAS", "MIRAFLORES"]
                            if col_n:
                                df_ant = df_ult[df_ult[col_n].astype(str).str.upper().str.strip().isin(obj_ant)].copy()
                                for _, r_a in df_ant.iterrows():
                                    val_r = float(r_a[col_v])
                                    val_g = (val_r / 1e6) if val_r > 50000 else val_r
                                    resumen["embalses_ant"].append({
                                        "Embalse XM": str(r_a[col_n]).strip(),
                                        "Volumen Útil (GWh)": round(val_g, 2)
                                    })

                            resumen["disponible"] = True
                            resumen["reserva_sin_gwh"] = round(tot_gwh, 1)
                            resumen["fecha_corte"] = ult_f.strftime("%Y-%m-%d")

            # 2. Buscar métrica de Aportes Hídricos / Energéticos
            mask_ap = cat[col_metric_name].astype(str).str.contains("Aporte", case=False, na=False)
            df_m_ap = cat[mask_ap]
            if not df_m_ap.empty:
                metric_ap = str(df_m_ap.iloc[0][col_metric_id]).strip()
                ent_ap = str(df_m_ap.iloc[0][col_entity]).strip() if col_entity and pd.notna(df_m_ap.iloc[0][col_entity]) else "Sistema"
                df_ap = api_xm.request_data(metric_ap, ent_ap, fecha_ini, fecha_fin)
                if df_ap is not None and not df_ap.empty:
                    col_af = next((c for c in df_ap.columns if "DATE" in c.upper() or "FECHA" in c.upper()), None)
                    col_av = next((c for c in df_ap.columns if "VALUE" in c.upper() or "VALOR" in c.upper()), None)
                    if col_af and col_av:
                        df_ap[col_af] = pd.to_datetime(df_ap[col_af], errors="coerce")
                        df_ap[col_av] = pd.to_numeric(df_ap[col_av], errors="coerce")
                        df_ap = df_ap.dropna(subset=[col_af, col_av]).sort_values(col_af)
                        if not df_ap.empty:
                            ult_af = df_ap[col_af].max()
                            val_ap = float(df_ap[df_ap[col_af] == ult_af][col_av].sum())
                            resumen["aporte_sin_gwh_dia"] = round((val_ap / 1e6) if val_ap > 50000 else val_ap, 2)
        except Exception:
            pass
        return resumen

    cargar_pulso_xm = st.toggle(
        "⚡ Consultar Pulso Regional en vivo (Sinergox / XM)",
        value=False,
        key="toggle_pulso_xm",
        help="Actívalo cuando desees consultar las reservas y aportes del SIN en vivo sin afectar el tiempo de carga inicial."
    )

    if cargar_pulso_xm:
        with st.spinner("Consultando pulso regional en servidores XM..."):
            pulso_xm = obtener_pulso_sinergox_xm()

        sx1, sx2, sx3 = st.columns(3)
        if pulso_xm.get("disponible") and pulso_xm.get("reserva_sin_gwh") is not None:
            sx1.metric("⚡ Reserva Útil Agregada (XM)", f"{pulso_xm['reserva_sin_gwh']:,.1f} GWh", f"Corte: {pulso_xm.get('fecha_corte', 'Reciente')}")
            if pulso_xm.get("aporte_sin_gwh_dia") is not None:
                sx2.metric("🌊 Aportes Energéticos Diarios", f"{pulso_xm['aporte_sin_gwh_dia']:,.2f} GWh/día", "Sistema SIN")
            else:
                sx2.metric("🌊 Aportes Energéticos", "Consultar Sinergox", "AportesEner")
            sx3.metric("🏭 Embalses Antioquia Monitoreados", f"{len(pulso_xm.get('embalses_ant', []))}", "Catálogo XM")
            if pulso_xm.get("embalses_ant"):
                with st.expander("📋 Detalle Energético por Embalse de Antioquia (XM)", expanded=False):
                    st.dataframe(pd.DataFrame(pulso_xm["embalses_ant"]), width="stretch", hide_index=True)
        else:
            sx1.info("💡 No fue posible obtener respuesta inmediata de XM. Puedes usar el botón superior o consultar `sinergox.xm.com.co`.")
            sx2.caption("Regiones Sinergox: Antioquia, Oriente, Caldas, Centro y Valle.")
            sx3.caption("Complementa el balance de evaporación en lámina libre con la reserva energética.")
    else:
        st.info("💡 Activa el interruptor superior para consultar en vivo las reservas y aportes del SIN (Sinergox / XM).")            

# -----------------------------------------
# PESTAÑA 6: Explorador Satelital
# -----------------------------------------
@st.cache_data(ttl=3600, max_entries=2, show_spinner=False)
def _construir_mapa_satelital_html(df_datos: pd.DataFrame, incluir_capas_sig: bool) -> str:
    import folium
    from folium import plugins

    m = folium.Map(location=[6.45, -75.25], zoom_start=8, tiles="OpenStreetMap", control_scale=True)

    plugins.Fullscreen(
        position='topright',
        title='Expandir Mapa',
        title_cancel='Salir Pantalla Completa',
        force_separate_button=True
    ).add_to(m)

    tile_url = 'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}'
    folium.TileLayer(
        tiles=tile_url,
        attr='Esri',
        name='Satélite Esri',
        overlay=False,
        control=True,
        show=True
    ).add_to(m)

    if incluir_capas_sig:
        import requests
        urls_geojson = {
            "Antioquia": ("https://ldunpssoxvifemoyeuac.supabase.co/storage/v1/object/public/geojson/Antioquia.geojson", "#9b59b6"),
            "Predios Ejecutados": ("https://ldunpssoxvifemoyeuac.supabase.co/storage/v1/object/public/geojson/PrediosEjecutados.geojson", "#f1c40f")
        }
        for nombre_capa, (url_g, color_hex) in urls_geojson.items():
            try:
                r_geo = requests.get(url_g, timeout=8)
                if r_geo.status_code == 200:
                    folium.GeoJson(
                        r_geo.json(),
                        name=nombre_capa,
                        style_function=lambda feature, c=color_hex: {
                            'fillColor': c,
                            'color': c,
                            'weight': 2,
                            'fillOpacity': 0.20
                        }
                    ).add_to(m)
            except Exception:
                pass

    if not df_datos.empty:
        for _, row in df_datos.iterrows():
            nombre = str(row.get('Embalse', 'Embalse')).strip()

            coord_exacta = coords_embalses.get(nombre)
            if not coord_exacta:
                coord_exacta = next(
                    (v for k, v in coords_embalses.items() if k.lower() in nombre.lower() or nombre.lower() in k.lower()),
                    None
                )

            if coord_exacta:
                lat_val, lon_val = coord_exacta
            else:
                lat_val = pd.to_numeric(row.get('Latitud', None), errors='coerce')
                lon_val = pd.to_numeric(row.get('Longitud', None), errors='coerce')

            if pd.notna(lat_val) and pd.notna(lon_val):
                vol = row.get('Volumen Máximo (Mm³)', 'N/A')
                vol_util = row.get('Volumen Útil (Mm³)', 'N/A')
                area = row.get('Área Máxima (ha)', 'N/A')

                html_popup = (
                    f"<div style='font-family:sans-serif; font-size:12px; min-width:160px;'>"
                    f"<b style='font-size:13px; color:#1e40af;'>💧 {nombre}</b><hr style='margin:4px 0;'>"
                    f"<b>Área Máx:</b> {area} ha<br>"
                    f"<b>Vol. Máx:</b> {vol} Mm³<br>"
                    f"<b>Vol. Útil:</b> {vol_util} Mm³</div>"
                )

                folium.Marker(
                    [float(lat_val), float(lon_val)],
                    popup=folium.Popup(html_popup, max_width=260),
                    icon=folium.Icon(color='blue', icon='tint')
                ).add_to(m)

                folium.Marker(
                    [float(lat_val), float(lon_val)],
                    icon=folium.DivIcon(
                        icon_size=(160, 24),
                        icon_anchor=(-14, 12),
                        html=(
                            f"<div style='display:inline-block; white-space:nowrap; font-family:sans-serif; "
                            f"font-size:11px; font-weight:700; background:rgba(255,255,255,0.92); "
                            f"color:#0f172a; border:1.5px solid #0284c7; padding:2px 6px; "
                            f"border-radius:4px; box-shadow:0 1px 3px rgba(0,0,0,0.25);'>{nombre}</div>"
                        )
                    )
                ).add_to(m)

    folium.LayerControl(position='topright', collapsed=False).add_to(m)
    return m._repr_html_()


with tab6:
    st.header("🗺️ Explorador Satelital y Base Batimétrica")
    st.markdown("Visualización en vivo del anillo de embalses de Antioquia. Usa el ratón para explorar.")

    cargar_capas_sig = st.checkbox(
        "🛰️ Superponer capas territoriales de Supabase (Antioquia y Predios Ejecutados)",
        value=False,
        help="Activa esta casilla si deseas descargar y superponer los polígonos GeoJSON de la nube sobre el mapa satelital."
    )

    col_mapa, col_datos = st.columns([1.3, 1])
    with col_mapa:
        html_mapa = _construir_mapa_satelital_html(df_embalses, cargar_capas_sig)
        if hasattr(st, "iframe"):
            st.iframe(html_mapa, height=500, alt="Mapa satelital de embalses de Antioquia")
        else:
            import streamlit.components.v1 as components
            components.html(html_mapa, height=500)

    with col_datos:
        if not df_embalses.empty:
            st.dataframe(df_embalses.astype(str), width="stretch", hide_index=True, height=500)
        else:
            st.warning("⚠️ Base de datos maestra no encontrada.")

# -----------------------------------------
# PESTAÑA 7: Caso de Estudio - Piloto Piedras Blancas
# -----------------------------------------
with tab7:
    URL_BASE_LOGOS = "https://ldunpssoxvifemoyeuac.supabase.co/storage/v1/object/public/imagenes"

    col_logos, col_espacio = st.columns([1.4, 1.6])
    with col_logos:
        st.markdown(f"""
        <div style="display: inline-flex; align-items: center; gap: 18px; background: rgba(255, 255, 255, 0.96); padding: 8px 20px; border-radius: 12px; box-shadow: 0 4px 12px rgba(0, 0, 0, 0.12); border: 1px solid #e2e8f0;">
            <img src="{URL_BASE_LOGOS}/CuencaVerdeLogo_V1.JPG" alt="CuencaVerde" style="height: 44px; width: auto; object-fit: contain;">
            <div style="height: 28px; width: 1px; background-color: #cbd5e1;"></div>
            <img src="{URL_BASE_LOGOS}/logo_epm.png" alt="EPM" style="height: 36px; width: auto; object-fit: contain;">
            <div style="height: 28px; width: 1px; background-color: #cbd5e1;"></div>
            <img src="{URL_BASE_LOGOS}/logo_distritoMedellin.png" alt="Alcaldía de Medellín" style="height: 44px; width: auto; object-fit: contain;">
        </div>
        """, unsafe_allow_html=True)

    with col_espacio:
        st.markdown("""
        <div style="text-align: right; padding-top: 14px;">
            <span class="badge-exec">🛡️ ALIANZA POR LA SEGURIDAD HÍDRICA • DOCUMENTO DE DECISIÓN EJECUTIVA (DICIEMBRE 2026)</span>
        </div>
        """, unsafe_allow_html=True)

    # Encabezado Ejecutivo
    st.title("🚨 Blindaje Evaporativo del Embalse Piedras Blancas ante El Niño (2026–2027)")
    st.markdown("""
    **Proyecto Piloto de Gestión del Riesgo Existencial:** A diferencia de **La Fe** y **Riogrande II**, el embalse de **Piedras Blancas** **no está conectado a la red metropolitana de respaldo**. Sellar su lámina de agua con tecnologías flotantes desde **diciembre de 2026 y el 1T 2027** protege su volumen útil frente al estiaje seco, evita la eutrofización algal en PTAP y valida el escalamiento para todo el sistema EPM.
    """)

    # Métricas
    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("📍 Ubicación", "Santa Elena, Medellín", "6.29° N, -75.49° W")
    c2.metric("📦 Volumen Reserva", "0.50 Mm³ (500,000 m³)", "Acueducto EPM", delta_color="inverse")
    c3.metric("🌊 Espejo de Agua", "~20.0 ha", "Ratio: 0.025 Mm³/ha ('Bandeja')")
    c4.metric("⛰️ Altitud y Zona Vida", "2,350 msnm", "bmh-MB (~76.5 kPa)")
    c5.metric("⏳ Ventana de Acción", "Dic 2026 - 1T 2027", "Blindaje Estiaje")
    st.markdown("---")

    # Sub-Pestañas internas del Piloto
    sub_diag, sub_fisica, sub_cobeneficios, sub_ruta = st.tabs([
        "🏔️ 1. Diagnóstico Territorial y Gobernabilidad",
        "☀️ 2. Física Penman-Monteith y Tecnologías",
        "💎 3. Co-Beneficios Multidimensionales (PTAP / Arví)",
        "🚀 4. Hoja de Ruta Crítica"
    ])

    with sub_diag:
        st.subheader("1.1 La Vulnerabilidad de Piedras Blancas: Asimetría en el Sistema de Reservas (EPM)")
        col_asim, col_fact = st.columns([1.05, 1.35])
        with col_asim:
            st.markdown("A diferencia de los grandes embalses del sistema interconectado, **Piedras Blancas** posee una capacidad volumétrica reducida y una geometría altamente expuesta:")
            df_emb_pb = pd.DataFrame({
                "Embalse": ["Río Grande II", "La Fe (El Retiro)", "Piedras Blancas (Medellín)"],
                "Volumen Útil (Mm³)": [138.8, 11.1, 0.5],
                "Espejo de Agua (ha)": [1100.0, 145.0, 20.0],
                "Ratio Profundidad (Mm³/ha)": [0.126, 0.077, 0.025]
            })
            fig_emb = px.bar(df_emb_pb, x="Volumen Útil (Mm³)", y="Embalse", orientation="h", text="Volumen Útil (Mm³)", color="Embalse", color_discrete_sequence=["#38bdf8", "#10b981", "#f59e0b"], title="Comparativa Volumétrica del Sistema (Mm³)")
            fig_emb.update_traces(texttemplate='%{text} Mm³', textposition='outside')
            fig_emb.update_layout(height=270, showlegend=False, margin=dict(t=45, b=10, l=10, r=50), xaxis_range=[0, 178])
            st.plotly_chart(fig_emb, width="stretch")
        with col_fact:
            st.markdown("""
            <div class="exec-card border-amber">
                <h4>☀️ 1. Pérdida de la "Manta Natural" bajo El Niño</h4>
                <p>Ubicado en <i>bmh-MB</i> a ~2,350 msnm, sus bajas temperaturas suelen protegerlo. Con <b>El Niño</b>, se rompe la cobertura nubosa, aumentando la radiación y la temperatura (+2°C).</p>
            </div>
            <div class="exec-card border-rose">
                <h4>📐 2. Morfología Tipo "Bandeja" (Baja Relación Volumen/Área)</h4>
                <p>Con ~0.5 Mm³ distribuidos en <b>20 hectáreas</b>, su ratio morfológico lo hace comportarse como una "bandeja": expone una gran superficie térmica por cada metro cúbico.</p>
            </div>
            <div class="exec-card border-purple">
                <h4>🧪 3. Presión Social y Riesgo de Eutrofización</h4>
                <p>En diciembre y 1T aumenta la demanda en Santa Elena, mientras que la mayor radiación acelera floraciones de cianobacterias que comprometen la calidad del agua cruda.</p>
            </div>
            """, unsafe_allow_html=True)
        st.markdown("---")
        st.subheader("1.2 El Ciclo Hidrológico: ¿Qué Variable Podemos Controlar Realmente Hoy?")
        col_p, col_q, col_e = st.columns(3)
        with col_p:
            st.error("🌧️ **1. Precipitación (P) — Control: NULO (~0%)**\n\nNaturaleza gobernada por anomalías ENSO. Rol actual: Capturar gotas remanentes.")
        with col_q:
            st.warning("🌲 **2. Caudales Base (Qb) — Control: LARGO PLAZO (5-15 años)**\n\nSoluciones Basadas en la Naturaleza (SbN). No aportará litros nuevos inmediatos.")
        with col_e:
            st.success("☀️ **3. Evaporación (E) — Control: INMEDIATO (50% - 85%)**\n\nCapacidad de maniobra directa en 2-6 semanas sellando la lámina de agua.")

    with sub_fisica:
        st.subheader("Termodinámica Atmosférica (Penman-Monteith) a 2,350 msnm")
        col_rad, col_vie = st.columns(2)
        with col_rad:
            st.markdown("""
            <div class="exec-card border-amber">
                <h4>☀️ 1. Motor Radiativo (Balance Energético — ~68%)</h4>
                <p>• <b>Trampa de Bajo Albedo:</b> El agua absorbe el 92% de la energía radiante.<br>
                • <b>Sinergia Algas:</b> La luz activa floraciones, exigiendo gasto en PTAP.</p>
                <div class="formula-box">E_rad = [ 0.408 · Δ · (Rns - Rnl) ] / [ Δ + γ ]</div>
            </div>
            """, unsafe_allow_html=True)
        with col_vie:
            st.markdown("""
            <div class="exec-card border-sky">
                <h4>💨 2. Motor Aerodinámico (Viento y VPD — ~32%)</h4>
                <p>• <b>Barrido de Capa Límite:</b> Gobernado por VPD y viento.<br>
                • <b>Efecto Altitud:</b> La menor presión facilita físicamente el escape.</p>
                <div class="formula-box">E_aero = [ γ · 2.626 · (1 + 0.536 · u2) · VPD ] / [ Δ + γ ]</div>
            </div>
            """, unsafe_allow_html=True)
        st.markdown("---")
        st.subheader("Matriz Científica y Tecnológica (Piedras Blancas)")
        df_tech_pb = pd.DataFrame({
            "Tecnología": ["⭐ Piloto Híbrido (FPV + HexaCovers)", "☀️ 100% Solares Flotantes (FPV)", "⬡ 100% Módulos Hexagonales", "🌑 Esferas de Sombra"],
            "Eficacia Local": ["70% - 80%", "60% - 70%", "80% - 90%", "80% - 85%"],
            "Viabilidad Piedras Blancas": ["⭐⭐⭐⭐⭐ Óptima (Rapidez + Flujo de Caja)", "⭐⭐⭐⭐⭐ Excelente (Sinergia)", "⭐⭐⭐⭐⭐ Excelente (Despliegue express)", "⭐⭐⭐ Media-Buena (Requiere confinamiento)"]
        })
        st.dataframe(df_tech_pb, width="stretch", hide_index=True)

    with sub_cobeneficios:
        st.subheader("💎 Creación de Valor Público y Ambiental")
        cb1, cb2 = st.columns(2)
        with cb1:
            st.markdown("""
            <div class="exec-card border-sky">
                <h4>🧪 1. Mejora Calidad del Agua (PTAP)</h4>
                <p>Reducir la temperatura <b>~2.5°C</b> frena la eutrofización, reduciendo entre 20%-30% el consumo de alguicidas.</p>
            </div>
            <div class="exec-card border-amber">
                <h4>🌲 3. Cero Conflicto Suelo (Parque Arví)</h4>
                <p>Impacto cero sobre el bosque nativo altoandino al usar la lámina artificial existente.</p>
            </div>
            """, unsafe_allow_html=True)
        with cb2:
            st.markdown("""
            <div class="exec-card border-emerald">
                <h4>⚡ 2. Simbiosis Termo-Eléctrica (+10%)</h4>
                <p>El enfriamiento convectivo del agua incrementa la producción eléctrica vs instalaciones terrestres.</p>
            </div>
            <div class="exec-card border-purple">
                <h4>🧭 4. Escalabilidad Regional</h4>
                <p>Laboratorio vivo ideal para calibrar anclajes y protocolos antes de escalar a La Fe y Río Grande II.</p>
            </div>
            """, unsafe_allow_html=True)
        st.success("🏛️ **Alineación:** Cumple las metas del Pacto por la Seguridad Hídrica Territorial y los ODS 6 y 7.")

    with sub_ruta:
        st.subheader("🚀 Ruta Crítica de Acción: Diciembre 2026 – 1T 2027")
        st.error("⚠️ **Decisión HOY (Dic 2026):** Activar el piloto de sellado evaporativo en Piedras Blancas para proteger el volumen útil durante el pico seco del **1T 2027 (Ene–Mar)** y calibrar el escalamiento al sistema interconectado EPM.")
        r1, r2, r3, r4 = st.columns(4)
        with r1:
            st.markdown("""<div class="exec-card border-sky"><h4>DICIEMBRE 2026</h4><p><b>Decisión y Diseño</b><br>• Aprobación piloto EPM–CV.<br><b style="color:#38bdf8;">Hito: Alcance y compra.</b></p></div>""", unsafe_allow_html=True)
        with r2:
            st.markdown("""<div class="exec-card border-emerald"><h4>ENERO 2027</h4><p><b>Sellado Express</b><br>• Despliegue módulos y booms.<br><b style="color:#10b981;">Hito: 4 ha protegidas.</b></p></div>""", unsafe_allow_html=True)
        with r3:
            st.markdown("""<div class="exec-card border-amber"><h4>FEBRERO 2027</h4><p><b>Defensa Híbrida</b><br>• Montaje isla solar FPV.<br><b style="color:#f59e0b;">Hito: Mitigación pico.</b></p></div>""", unsafe_allow_html=True)
        with r4:
            st.markdown("""<div class="exec-card border-purple"><h4>MAR - JUN 2027</h4><p><b>Escalamiento EPM</b><br>• Balance PTAP y energía.<br><b style="color:#a855f7;">Hito: Escala La Fe / RGII.</b></p></div>""", unsafe_allow_html=True)

# -----------------------------------------
# PESTAÑA 8: Guía Didáctica de Uso e Interpretación
# -----------------------------------------
with tab_guia:
    st.header("📖 Guía Interactiva de Uso e Interpretación")
    @st.cache_data(ttl=86400, show_spinner=False)
    def _generar_pdf_guia(texto_md: str) -> bytes:
        """Genera un PDF multipágina con encabezado (logo CuencaVerde) y pie 'omejia, CV-2026'."""
        import io
        import re
        import textwrap
        import urllib.request

        def _limpiar(txt: str) -> str:
            reemplazos = {
                "—": "-", "–": "-", "→": "->", "·": "-", "×": "x",
                "≥": ">=", "≤": "<=", "∝": "~", "\u00a0": " "
            }
            for k, v in reemplazos.items():
                txt = txt.replace(k, v)
            txt = re.sub(r"\*\*(.*?)\*\*", r"\1", txt)
            return txt.encode("cp1252", errors="ignore").decode("cp1252")

        def _esc_pdf(txt: str) -> str:
            return txt.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

        # Descargar y normalizar el logo de CuencaVerde a JPEG baseline RGB para PDF (/DCTDecode)
        url_logo_cv = "https://ldunpssoxvifemoyeuac.supabase.co/storage/v1/object/public/imagenes/CuencaVerdeLogo_V1.JPG"
        logo_jpg, logo_px_w, logo_px_h = None, 0, 0
        try:
            from PIL import Image
            req = urllib.request.Request(url_logo_cv, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=6) as resp:
                raw_logo = resp.read()
            im = Image.open(io.BytesIO(raw_logo)).convert("RGB")
            logo_px_w, logo_px_h = im.size
            b_jpg = io.BytesIO()
            im.save(b_jpg, format="JPEG", quality=92, optimize=False, progressive=False)
            logo_jpg = b_jpg.getvalue()
        except Exception:
            logo_jpg = None

        bloques = []
        for raw in texto_md.strip().splitlines():
            linea = raw.strip()
            if not linea:
                bloques.append(("SP", 0, None, "", 0, 4, 0))
            elif linea == "---":
                bloques.append(("HR", 0, None, "", 0, 5, 5))
            elif linea.startswith("# "):
                bloques.append(("F2", 14.0, "0.06 0.19 0.38", _limpiar(linea[2:]), 0, 4, 5))
            elif linea.startswith("## "):
                bloques.append(("F2", 11.2, "0.01 0.45 0.68", _limpiar(linea[3:]), 0, 9, 4))
            elif linea.startswith("- "):
                ind = 22 if raw.startswith("  ") else 10
                bloques.append(("F1", 9.3, "0.12 0.16 0.22", "• " + _limpiar(linea[2:]), ind, 1, 2))
            elif re.match(r"^\d+\.\s+", linea):
                bloques.append(("F1", 9.3, "0.12 0.16 0.22", _limpiar(linea), 10, 1, 2))
            else:
                fuente = "F2" if raw.strip().startswith("**") and raw.strip().endswith("**") else "F1"
                bloques.append((fuente, 9.3, "0.18 0.22 0.28", _limpiar(linea), 0, 1, 2))

        # Tamaño Carta (612 x 792 pt) reservando franja superior para encabezado con logo
        W, H = 612, 792
        M_IZQ, M_DER, M_INF = 50, 50, 56
        Y_INICIO_CONTENIDO = H - 102
        paginas, comandos = [], []
        y = Y_INICIO_CONTENIDO

        def _nueva_pagina():
            nonlocal comandos, y
            if comandos:
                paginas.append("\n".join(comandos))
            comandos = []
            y = Y_INICIO_CONTENIDO

        for tipo, size, color, texto, indent, esp_pre, esp_post in bloques:
            if tipo == "SP":
                y -= esp_pre
                continue
            if tipo == "HR":
                y -= esp_pre
                if y < M_INF + 25:
                    _nueva_pagina()
                comandos.append(f"0.80 0.84 0.89 RG 0.6 w {M_IZQ} {y:.1f} m {W - M_DER} {y:.1f} l S")
                y -= esp_post
                continue

            if tipo == "F2" and size >= 11.0 and y < M_INF + 65:
                _nueva_pagina()

            y -= esp_pre
            factor_ancho = 0.58 if tipo == "F2" else 0.54
            ancho_chars = max(35, int((W - M_IZQ - M_DER - indent) / (size * factor_ancho)))
            envueltas = textwrap.wrap(texto, width=ancho_chars) or [""]
            interlineado = size * 1.38

            for i, seg in enumerate(envueltas):
                if y - interlineado < M_INF:
                    _nueva_pagina()
                x_pos = M_IZQ + indent + (8 if i > 0 and texto.startswith("• ") else 0)
                comandos.append(
                    f"BT /{tipo} {size} Tf {color} rg 1 0 0 1 {x_pos:.1f} {y:.1f} Tm ({_esc_pdf(seg)}) Tj ET"
                )
                y -= interlineado
            y -= esp_post

        if comandos:
            paginas.append("\n".join(comandos))

        # Encabezado institucional con logo de CuencaVerde (se repite limpio en todas las páginas)
        encabezado_cmds = []
        if logo_jpg and logo_px_w > 0 and logo_px_h > 0:
            logo_h_pt = 32.0
            logo_w_pt = min(135.0, logo_h_pt * (logo_px_w / logo_px_h))
            logo_h_pt = logo_w_pt * (logo_px_h / logo_px_w)
            logo_y = H - 32.0 - logo_h_pt
            encabezado_cmds.append(f"q {logo_w_pt:.1f} 0 0 {logo_h_pt:.1f} {M_IZQ:.1f} {logo_y:.1f} cm /Im1 Do Q")
            txt_x = M_IZQ + logo_w_pt + 14.0
        else:
            txt_x = M_IZQ

        encabezado_cmds.append(
            f"BT /F2 9.5 Tf 0.06 0.19 0.38 rg 1 0 0 1 {txt_x:.1f} {H - 46:.1f} Tm ({_esc_pdf(_limpiar('CORPORACIÓN CUENCAVERDE'))}) Tj ET"
        )
        encabezado_cmds.append(
            f"BT /F1 8.2 Tf 0.35 0.42 0.50 rg 1 0 0 1 {txt_x:.1f} {H - 58:.1f} Tm ({_esc_pdf(_limpiar('Dinámicas de Evaporación en Cuerpos de Agua Libre · Guía de Uso'))}) Tj ET"
        )
        encabezado_cmds.append(f"0.01 0.52 0.78 RG 1.1 w {M_IZQ} {H - 76:.1f} m {W - M_DER} {H - 76:.1f} l S")
        encabezado_str = "\n".join(encabezado_cmds) + "\n"

        # Pie de página con 'omejia, CV-2026' a la izquierda y paginación a la derecha
        total_pags = len(paginas)
        streams_finales = []
        for idx, cuerpo in enumerate(paginas, 1):
            pie_izq = _limpiar("omejia, CV-2026")
            pie_der = _limpiar(f"Página {idx} de {total_pags}")
            linea_pie = (
                f"\n0.82 0.85 0.90 RG 0.6 w {M_IZQ} 38 m {W - M_DER} 38 l S\n"
                f"BT /F2 8.2 Tf 0.35 0.42 0.50 rg 1 0 0 1 {M_IZQ} 24 Tm ({_esc_pdf(pie_izq)}) Tj ET\n"
                f"BT /F1 8.2 Tf 0.42 0.47 0.55 rg 1 0 0 1 {W - M_DER - 52} 24 Tm ({_esc_pdf(pie_der)}) Tj ET"
            )
            streams_finales.append((encabezado_str + cuerpo + linea_pie).encode("cp1252"))

        # Ensamblaje de objetos PDF 1.4
        has_img = logo_jpg is not None
        base_page_obj = 6 if has_img else 5

        objetos = []
        kids_refs = " ".join(f"{base_page_obj + 2 * i} 0 R" for i in range(total_pags))
        objetos.append(b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n")
        objetos.append(f"2 0 obj\n<< /Type /Pages /Kids [{kids_refs}] /Count {total_pags} >>\nendobj\n".encode("ascii"))
        objetos.append(b"3 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>\nendobj\n")
        objetos.append(b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>\nendobj\n")

        if has_img:
            objetos.append(
                f"5 0 obj\n<< /Type /XObject /Subtype /Image /Width {logo_px_w} /Height {logo_px_h} "
                f"/ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode /Length {len(logo_jpg)} >>\nstream\n".encode("ascii")
                + logo_jpg
                + b"\nendstream\nendobj\n"
            )

        res_xobj = " /XObject << /Im1 5 0 R >>" if has_img else ""
        for i, strm in enumerate(streams_finales):
            p_id = base_page_obj + 2 * i
            c_id = p_id + 1
            objetos.append(
                f"{p_id} 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {W} {H}] "
                f"/Resources << /Font << /F1 3 0 R /F2 4 0 R >>{res_xobj} >> /Contents {c_id} 0 R >>\nendobj\n".encode("ascii")
            )
            objetos.append(
                f"{c_id} 0 obj\n<< /Length {len(strm)} >>\nstream\n".encode("ascii")
                + strm
                + b"\nendstream\nendobj\n"
            )

        buf = io.BytesIO()
        buf.write(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offsets = [0]
        for obj in objetos:
            offsets.append(buf.tell())
            buf.write(obj)

        xref_pos = buf.tell()
        buf.write(f"xref\n0 {len(offsets)}\n".encode("ascii"))
        buf.write(b"0000000000 65535 f \n")
        for off in offsets[1:]:
            buf.write(f"{off:010d} 00000 n \n".encode("ascii"))

        buf.write(f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii"))
        return buf.getvalue()

    GUIA_MARKDOWN = """# Guía de Uso: Dinámicas de Evaporación en Cuerpos de Agua Libre
**Plataforma interactiva de análisis hidrológico, climático y termodinámico para los embalses de Antioquia**
Corporación CuencaVerde · omejia, CV-2026

---

## 1. Dos Modos de Trabajo
- **Modo Ejecutivo (panel lateral cerrado):** las pestañas Presentación EPM, Marco Operativo, Tecnologías, Base de Datos, Explorador Satelital y Caso Estudio: Piedras Blancas operan con controles internos propios.
- **Modo Laboratorio (panel lateral abierto):** haz clic en el botón >> en la esquina superior izquierda para desplegar el Sidebar y controlar en tiempo real el Simulador Interactivo y el embalse consultado en Telemetría XM.

---

## 2. Recorrido Pestaña por Pestaña
1. **Presentación EPM: Gestión del Calor:** síntesis ejecutiva de 10 minutos. Ajusta Escenario Hidroclimático, % Cobertura, Tecnología, % Restauración SbN y portafolio energético para ver el balance de cada 100 L de lluvia, el riesgo de isla hidráulica en Piedras Blancas y el dividendo hidroeléctrico en cascada + solar flotante (FPV).
2. **Marco Operativo y Climático:** fundamentos físicos (evaporación en lámina libre vs. transpiración vegetal), efecto Venturi en cañones andinos, fluctuación del espejo de agua, reglas seguras de operación (niveles mínimos) y captación selectiva por compuertas.
3. **Tecnologías de Mitigación:** evaluación financiera (CAPEX, OPEX, beneficios Leyes 1715/2099 y ROI) para Solares Flotantes (FPV), Módulos Hexagonales, Esferas de Sombra y Mantas Físicas, con galería fotográfica y documentales.
4. **Base de Datos Maestra:** inventario batimétrico oficial de Antioquia, comparativa dinámica por variable, gráfica fija de Eficiencia Morfológica (Volumen/Área) y descarga en CSV.
5. **Simulador Interactivo:** motor termodinámico Penman-Monteith acoplado a curvas CAV dinámicas y balance diario de agotamiento (Día Cero), contraste financiero frente a tanques SUDS, lucro cesante (agua y energía) y radiografía regional.
6. **Telemetría XM:** descarga en vivo (últimos 180 días) de la curva real de volumen y cota operativa para embalses hidroeléctricos del SIN, más interruptor bajo demanda para el pulso regional Sinergox/XM.
7. **Explorador Satelital:** mapa satelital Esri interactivo del anillo de embalses de Antioquia, con fichas emergentes, pantalla completa y opción para superponer capas GeoJSON (Antioquia y Predios Ejecutados).
8. **Caso Estudio: Piedras Blancas:** documento ejecutivo de decisión para el piloto de blindaje evaporativo (diagnóstico territorial, física a 2.350 msnm, co-beneficios PTAP/Arví y hoja de ruta crítica).

---

## 3. Tutorial Paso a Paso del Panel Lateral (Sidebar)
Abre el panel con el botón >> en la esquina superior izquierda (y ciérralo con <<):
- **Paso 1 - Geometría y Batimetría (CAV):** selecciona un embalse oficial (o Personalizado) para precargar cota máxima, latitud, área, volumen, nivel mínimo operativo y caudales. La Cota Actual arranca al 90% de la capacidad y se autoajusta dentro de los límites seguros.
- **Paso 2 - Clima Diario:** línea base calibrada automáticamente por piso térmico (Temp. Máx/Mín, Humedad Relativa, Viento a 2 m, Radiación Solar y Día del año). Ajusta cualquier slider para pruebas de sensibilidad.
- **Paso 3 - Laboratorio de Escenarios:** aplica perturbaciones climáticas (hasta El Niño Severo + CC 2050), estado de calidad del agua (albedo) e intervención tecnológica con % de cobertura.
- **Paso 4 - Demanda Hídrica Poblacional:** configura población, consumo per cápita, escala temporal (Día, Semana, Mes, Año), horizonte de estiaje (días) y caudal afluente (sincronizado automáticamente al escenario climático).
- **Paso 5 - Nexo Energía y Ventas Evitadas:** define el uso principal (Acueducto, Energía o Mixto), activa Generación en Cascada EPM (Riogrande II, Guatapé, Playas, Porce II) y ajusta precio de energía (COP/kWh) y tarifa de agua potable (COP/m³).

---

## 4. Cómo Interpretar los Resultados Clave
- **Evaporación vs. Lluvia Directa (>100%):** la atmósfera extrae más agua del espejo que toda la lluvia que cae sobre él; el embalse depende 100% de sus afluentes.
- **Ratio Morfológico (Mm³/ha):** valores altos (ej. Riogrande II: 0,126) indican morfología tipo 'vaso' (menor pérdida relativa); valores bajos (ej. Piedras Blancas: 0,025) indican forma de 'bandeja' (alta vulnerabilidad).
- **Motor Radiativo vs. Aerodinámico:** muestra qué porcentaje de la evaporación proviene del sol/albedo y cuál del viento y déficit de presión de vapor (VPD).
- **Curva de Agotamiento No Lineal y Día Cero:** modela día a día el vaciado del Volumen Útil (encima de la Regla Segura) contrayendo el área del espejo (A ~ h²). 'Estable' indica que los aportes cubren las salidas.
- **Tanques SUDS y Ventaja vs. SUDS:** compara el agua evaporada o protegida frente al megatanque SUDS Villa Niza (1.200 m³ por ~$4.342M COP) para medir la costo-eficiencia de capital por m³.
- **Lucro Cesante e Ingresos Recuperados:** cuantifica ventas evitadas de agua/energía y el retorno generado por el agua salvada + generación solar FPV (+10% por enfriamiento del agua).
- **Fórmulas de referencia:**
  - Volumen Evaporado (m³/día) = E (mm/día) x Área (ha) x 10
  - Batimetría CAV local: V(h) = V_max * (h / h_max)³  |  A(h) = A_max * (h / h_max)²
- **Nota sobre Telemetría XM:** los embalses exclusivos de acueducto (La Fe y Piedras Blancas) no reportan a XM por no generar energía para el SIN.

---

## 5. Tres Ejercicios Guiados Recomendados
1. **Reunión Ejecutiva (5 min):** con el Sidebar cerrado, abre Presentación EPM, selecciona El Niño (Estiaje Crítico), 40% de cobertura y Piloto Híbrido; recorre Frente 1, Frente 2A y cierra en Caso Estudio: Piedras Blancas.
2. **Estrés y Día Cero (Piedras Blancas):** abre el Sidebar, ve a Simulador Interactivo, elige Piedras Blancas, activa El Niño Severo + CC 2050 con Mallas de Sombreo al 40% y compara las curvas de Día Cero y la Ventaja vs. SUDS.
3. **Dividendo Energético + XM:** en el Sidebar elige Riogrande II o Guatapé (El Peñol), activa Solares Flotantes FPV al 30-40% bajo El Niño, alterna Generación en Cascada EPM y valida la curva real de 180 días en Telemetría XM.
"""

    _dl1, _dl2, _dl_sp = st.columns([1.1, 1.1, 1.8])
    with _dl1:
        st.download_button(
            label="📄 Descargar Guía (PDF)",
            data=_generar_pdf_guia(GUIA_MARKDOWN),
            file_name="Guia_Uso_Evaporacion_Embalses_Antioquia.pdf",
            mime="application/pdf",
            type="primary",
            width="stretch"
        )
    with _dl2:
        st.download_button(
            label="📝 Descargar Guía (Markdown)",
            data=GUIA_MARKDOWN.encode("utf-8"),
            file_name="Guia_Uso_Evaporacion_Embalses_Antioquia.md",
            mime="text/markdown",
            width="stretch"
        )
    st.markdown("""
    <div class="exec-card border-sky">
        <h4>🧭 Cómo está organizada esta plataforma (Dos Modos de Trabajo)</h4>
        <p>
            Esta aplicación integra en un solo espacio la <b>narrativa ejecutiva</b> y el <b>laboratorio termodinámico</b> de los embalses de Antioquia:<br>
            • <b>Modo Ejecutivo (sin abrir el panel lateral):</b> las pestañas <b>Presentación EPM</b>, <b>Marco Operativo</b>, <b>Tecnologías</b>, <b>Base de Datos</b>, <b>Explorador Satelital</b> y <b>Caso Piedras Blancas</b> tienen sus propios controles internos.<br>
            • <b>Modo Laboratorio (con el panel lateral abierto):</b> el botón <b><code>&gt;&gt;</code></b> en la esquina superior izquierda despliega el <b>Sidebar</b>, que controla en tiempo real el <b>🧮 Simulador Interactivo</b> y el embalse consultado en <b>📡 Telemetría XM</b>.
        </p>
    </div>
    """, unsafe_allow_html=True)

    g_tabs, g_sidebar, g_interp, g_casos = st.tabs([
        "🗺️ 1. Recorrido Pestaña por Pestaña",
        "🎛️ 2. Paso a Paso del Sidebar",
        "🧠 3. Cómo Interpretar los Resultados",
        "🧪 4. Ejercicios Guiados"
    ])

    # ---------------------------------------------------------
    # SUB-PESTAÑA 1: RECORRIDO PESTAÑA POR PESTAÑA
    # ---------------------------------------------------------
    with g_tabs:
        st.subheader("🗺️ Mapa Completo de las 8 Pestañas Analíticas")
        st.caption("Recorre cada pestaña de izquierda a derecha según el nivel de profundidad que necesites: desde la síntesis gerencial hasta la simulación física y satelital.")

        _gc1, _gc2 = st.columns(2)
        with _gc1:
            st.markdown("""
            <div class="exec-card border-amber">
                <h4>1. 🔥 Presentación EPM: Gestión del Calor</h4>
                <p>
                    <b>¿Para qué sirve?</b> Síntesis ejecutiva de 10 minutos para toma de decisiones.<br>
                    <b>Qué hacer aquí:</b> Ajusta los 4 controles superiores (<i>Escenario Hidroclimático</i>, <i>% Cobertura</i>, <i>Tecnología</i> y <i>% Restauración SbN</i>) y el selector de portafolio energético.<br>
                    <b>Qué entrega:</b> Balance de cada 100 litros de lluvia, riesgo de isla hidráulica en Piedras Blancas y dividendo hidroeléctrico en cascada + solar flotante (FPV).
                </p>
            </div>
            <div class="exec-card border-emerald">
                <h4>3. 🛡️ Tecnologías de Mitigación</h4>
                <p>
                    <b>¿Para qué sirve?</b> Comparar viabilidad técnica, costos (CAPEX/OPEX) y retorno (ROI) de cada barrera anti-evaporación.<br>
                    <b>Qué hacer aquí:</b> Ingresa el <i>Área del embalse (ha)</i>, elige una tecnología y revisa las pestañas internas (<i>Modelo Financiero</i> y <i>Síntesis Comparativa</i>), la galería fotográfica y los documentales.
                </p>
            </div>
            <div class="exec-card border-purple">
                <h4>5. 🧮 Simulador Interactivo</h4>
                <p>
                    <b>¿Para qué sirve?</b> Es el motor científico central (Penman-Monteith + Curvas CAV + Balance Diario).<br>
                    <b>Qué hacer aquí:</b> Abre el <b>panel lateral (<code>&gt;&gt;</code>)</b> y configura los 5 bloques paso a paso.<br>
                    <b>Qué entrega:</b> Pérdida diaria/anual, contraste financiero frente a tanques SUDS, lucro cesante (agua y energía), proyección del <b>Día Cero</b> y radiografía comparativa regional.
                </p>
            </div>
            <div class="exec-card border-sky">
                <h4>7. 🗺️ Explorador Satelital</h4>
                <p>
                    <b>¿Para qué sirve?</b> Ubicar espacialmente el anillo de embalses sobre imagen satelital Esri y consultar su ficha rápida.<br>
                    <b>Qué hacer aquí:</b> Haz clic en cualquier marcador azul para abrir su ventana emergente, usa el botón de pantalla completa o activa la casilla superior para superponer capas GeoJSON (<i>Antioquia</i> y <i>Predios Ejecutados</i>).
                </p>
            </div>
            """, unsafe_allow_html=True)

        with _gc2:
            st.markdown("""
            <div class="exec-card border-sky">
                <h4>2. 📚 Marco Operativo y Climático</h4>
                <p>
                    <b>¿Para qué sirve?</b> Dar contexto físico y operativo antes de entrar a las cifras.<br>
                    <b>Qué contiene:</b> Diferencia entre evaporación en lámina libre y transpiración vegetal, efecto de cañones andinos (viento/Venturi), fluctuación del espejo de agua, reglas seguras de operación (niveles mínimos) y captación selectiva por compuertas.
                </p>
            </div>
            <div class="exec-card border-amber">
                <h4>4. 📊 Base de Datos Maestra</h4>
                <p>
                    <b>¿Para qué sirve?</b> Explorar y descargar los parámetros oficiales batimétricos de los embalses de Antioquia.<br>
                    <b>Qué hacer aquí:</b> Elige cualquier variable en <i>Seleccionar Métrica a Comparar</i>, ordénala de mayor a menor, inspecciona la gráfica fija de <b>Eficiencia Morfológica (Volumen / Área)</b> y descarga el CSV oficial.
                </p>
            </div>
            <div class="exec-card border-emerald">
                <h4>6. 📡 Telemetría XM</h4>
                <p>
                    <b>¿Para qué sirve?</b> Contrastar el modelo teórico con datos reales del Sistema Interconectado Nacional (XM).<br>
                    <b>Qué hacer aquí:</b> Selecciona un embalse hidroeléctrico en el <b>Sidebar</b> y pulsa <i>Conectar con Servidores XM</i> para ver la curva real de 180 días (Volumen y Cota). Usa el interruptor inferior para ver el pulso agregado del SIN.
                </p>
            </div>
            <div class="exec-card border-rose">
                <h4>8. 🚨 Caso Estudio: Piedras Blancas</h4>
                <p>
                    <b>¿Para qué sirve?</b> Documento ejecutivo enfocado en el piloto de blindaje evaporativo del embalse más vulnerable y aislado.<br>
                    <b>Qué contiene:</b> 4 sub-pestañas: diagnóstico territorial, física Penman-Monteith a 2.350 msnm, co-beneficios (calidad PTAP, Parque Arví, +10% solar) y hoja de ruta crítica.
                </p>
            </div>
            """, unsafe_allow_html=True)

    # ---------------------------------------------------------
    # SUB-PESTAÑA 2: PASO A PASO DEL SIDEBAR
    # ---------------------------------------------------------
    with g_sidebar:
        st.subheader("🎛️ Tutorial Paso a Paso del Panel Lateral (Sidebar)")
        st.info(
            "👉 **Cómo abrir y cerrar el Sidebar:** haz clic en la flecha **`>>`** en la esquina superior izquierda de la pantalla para desplegar los 5 paneles de control, y en **`<<`** para volver a ocultar el panel y ver los gráficos a pantalla completa. "
            "Los cambios que hagas aquí actualizan instantáneamente **🧮 Simulador Interactivo** y el embalse activo en **📡 Telemetría XM**."
        )

        with st.expander("Paso 1 · ⚙️ Geometría y Batimetría (CAV)", expanded=True):
            st.markdown("""
            Define la "forma física" del embalse que vas a modelar:
            1. **🌊 Seleccionar Embalse:** elige uno de los embalses oficiales de Antioquia para precargar automáticamente su cota máxima, latitud, área, volumen, nivel mínimo operativo y caudales; o elige **`Personalizado`** para simular un reservorio nuevo.
            2. **📡 Cota Actual:** arranca automáticamente al **90 % de la capacidad** para modelar un escenario realista de inicio de estiaje. Si escribes un valor fuera de los límites seguros, el sistema lo **autoajusta** entre la *Regla Segura* (mínimo) y la *Cota Máxima*.
            3. **Cota Máxima, Latitud, Área Máxima y Volumen Máximo Total:** son las anclas matemáticas del polinomio batimétrico **CAV** (Cota–Área–Volumen). Solo modifícalos si deseas hacer análisis de sensibilidad o simular un embalse hipotético.
            """)

        with st.expander("Paso 2 · 🌤️ Clima Diario (Línea Base calibrada por altitud)", expanded=True):
            st.markdown("""
            Define la atmósfera base antes de aplicar anomalías climáticas:
            * **Calibración automática:** al cambiar de embalse, el sistema ajusta automáticamente *Temperatura Máxima/Mínima*, *Humedad Relativa*, *Viento a 2 m* y *Radiación Solar* según su piso térmico (por ejemplo, ~19,5 °C en Piedras Blancas vs. ~31,5 °C en Hidroituango).
            * **Día del año (1–365):** ajusta la declinación solar y la radiación extraterrestre.
            * **Experimentación libre:** puedes mover manualmente cualquiera de los sliders (ej. subir el **Viento a 2 m** para simular efecto de cañón o bajar la **Humedad Relativa** en días muy secos) y ver en vivo cómo cambia la evaporación en `mm/día`.
            """)

        with st.expander("Paso 3 · 🔬 Laboratorio de Escenarios", expanded=True):
            st.markdown("""
            Aplica perturbaciones climáticas, cambios de calidad del agua e intervenciones tecnológicas sobre la línea base:
            1. **🌦️ Escenario Climático:** aplica modificadores automáticos sobre temperatura, humedad y radiación (desde *Línea Base* hasta escenarios extremos compuestos como **🌋 El Niño Severo + CC 2050**). Además, sincroniza automáticamente el caudal afluente en el Paso 4.
            2. **🧪 Estado de Calidad:** ajusta el **albedo** del espejo de agua: *Óptima (0.08)* absorbe el 92 % de la energía solar; *Alta Turbidez (0.10)* y *Eutrofización/Algas (0.12)* reflejan ligeramente más radiación, pero degradan la potabilidad.
            3. **🛡️ Intervención Tecnológica + Área de Cobertura (%):** elige la barrera (*Bolas de Sombra*, *Solares Flotantes FPV*, *Mallas/Hexágonos* o *Monocapas*) y el porcentaje del espejo a cubrir (0–100 %). El simulador calcula automáticamente la reducción efectiva, el **CAPEX estimado** y el **Payback**.
            """)

        with st.expander("Paso 4 · 👥 Demanda Hídrica Poblacional", expanded=True):
            st.markdown("""
            Traduce los metros cúbicos evaporados a tensión social y tiempo hasta el agotamiento:
            1. **Población a Abastecer (Hab) y Consumo Per Cápita (L/hab-día):** determinan la demanda humana diaria que compite con la evaporación.
            2. **Escala Temporal de Análisis (`Día`, `Semana`, `Mes`, `Año`):** escala todos los KPIs de volumen, tanques SUDS, lucro cesante y peso de la evaporación frente a la demanda.
            3. **⏳ Horizonte de Crisis (Días de Estiaje Severo):** define cuántos días dura la sequía evaluada (por defecto **90 días**) para calcular el agua salvada acumulada y la curva de vaciado.
            4. **Afluentes Naturales + Manantiales (L/s):** se autoasigna leyendo el caudal medio, mínimo o máximo del embalse según el escenario del Paso 3, pero puedes sobrescribirlo (por ejemplo, poner `0 L/s` para probar una sequía absoluta sin aportes).
            """)

        with st.expander("Paso 5 · ⚡💰 Nexo Energía y Ventas Evitadas", expanded=True):
            st.markdown("""
            Valora económicamente cada metro cúbico perdido o rescatado según la vocación del embalse:
            1. **🏷️ Uso Principal (`Acueducto`, `Energía` o `Mixto`):** se asigna automáticamente por embalse (ej. *Piedras Blancas* = Acueducto; *Guatapé* = Energía; *Riogrande II* = Mixto 35 % agua / 65 % energía).
            2. **🌊 Incluir Generación en Cascada EPM:** cuando está activo en sistemas en serie (*Riogrande II*, *Guatapé*, *Playas*, *Porce II*), cada m³ salvado se contabiliza turbinando en todas las centrales aguas abajo (ej. hasta **3,48 kWh/m³** en Riogrande II y **3,65 kWh/m³** en Guatapé).
            3. **💵 Precio Energía (COP/kWh) y 🚰 Tarifa Agua Potable (COP/m³):** el precio de energía se sugiere automáticamente según el escenario (**$850 COP/kWh** en El Niño vs. **$350 COP/kWh** en año normal) y puede ajustarse libremente para recalcular **Lucro Cesante** y **Payback**.
            """)

    # ---------------------------------------------------------
    # SUB-PESTAÑA 3: CÓMO INTERPRETAR LOS RESULTADOS
    # ---------------------------------------------------------
    with g_interp:
        st.subheader("🧠 Diccionario Práctico para Interpretar Gráficos e Indicadores")

        _df_glosario = pd.DataFrame({
            "Indicador / Gráfica": [
                "Evaporación vs. Lluvia Directa (>100 %)",
                "Ratio Morfológico (Mm³/ha): 'Vaso' vs. 'Bandeja'",
                "Motor Radiativo vs. Aerodinámico (Gráfico Donut)",
                "Curva de Agotamiento No Lineal y Día Cero",
                "Volumen Útil vs. Volumen Muerto (Regla Segura)",
                "Tanques SUDS y Ventaja vs. SUDS (x <Costo)",
                "Lucro Cesante e Ingresos Recuperados",
                "Telemetría XM (Sin datos en La Fe / Piedras Blancas)"
            ],
            "Cómo leerlo correctamente": [
                "Si supera el 100 %, la atmósfera extrae más agua del espejo que toda la lluvia que cae directamente sobre él; el embalse depende 100 % de sus afluentes para no vaciarse.",
                "Valores altos (ej. Riogrande II: ~0,126) indican un embalse profundo tipo 'vaso' (menor pérdida relativa). Valores bajos (ej. Piedras Blancas: ~0,025) indican forma de 'bandeja' (muy vulnerable al sol y viento).",
                "Muestra qué impulsa la evaporación: el Radiativo (naranja) responde al sol/albedo; el Aerodinámico (azul) responde al viento y sequedad del aire (VPD). Si domina el sol, sombrear con FPV/mallas es muy efectivo.",
                "Simula día a día cómo el embalse se vacía. A medida que baja la cota, el espejo se contrae (A ∝ h²), por eso la curva no es recta. 'Día Cero' es el día en que el Volumen Útil llega a 0 m³; 'Estable ⚖️' indica que los afluentes cubren las salidas.",
                "El Volumen Útil es la reserva realmente aprovechable por encima de la Cota Mínima Operativa. El Volumen Muerto (bajo la Regla Segura) no puede extraerse sin dañar turbinas o succionar sedimentos.",
                "Compara el agua evaporada o salvada contra la capacidad del megatanque SUDS de Villa Niza (1.200 m³ por ~$4.342M COP). Una ventaja de '20x <Costo' significa que proteger 1 m³ evitando evaporación cuesta 20 veces menos capital que construir tanques subterráneos equivalentes.",
                "Lucro Cesante es el valor económico del agua y/o energía dejada de vender por evaporación. Ingresos Recuperados suma el agua salvada, la hidroenergía recuperada (en cascada si aplica) y la generación solar FPV (+10 % por enfriamiento del agua).",
                "Solo los embalses conectados a generación eléctrica del SIN reportan a XM. Los embalses exclusivos de acueducto (La Fe y Piedras Blancas) muestran un aviso informativo por diseño."
            ]
        })
        st.dataframe(_df_glosario, width="stretch", hide_index=True)

        st.markdown("---")
        _fi1, _fi2 = st.columns(2)
        with _fi1:
            st.markdown("""
            <div class="exec-card border-amber">
                <h4>🔬 Lectura Rápida de la Física (Penman-Monteith)</h4>
                <p>
                    • <b>1 mm/día de evaporación</b> equivale exactamente a perder <b>10 m³ de agua por cada hectárea</b> de espejo cada día.<br>
                    • Ejemplo: una tasa de <b>4,0 mm/día</b> sobre un espejo de <b>100 ha</b> equivale a perder <b>4.000 m³/día</b> (~1,6 piscinas olímpicas diarias).
                </p>
                <div class="formula-box">Volumen Evaporado (m³/día) = E (mm/día) × Área (ha) × 10</div>
            </div>
            """, unsafe_allow_html=True)
        with _fi2:
            st.markdown("""
            <div class="exec-card border-emerald">
                <h4>📐 Lectura Rápida de la Batimetría Dinámica (CAV)</h4>
                <p>
                    • El simulador modela el vaso con una ley topológica calibrada al fondo local (<i>h = cota − cota_fondo</i>): el volumen crece con el cubo de la altura y el espejo con el cuadrado.<br>
                    • Por eso, en las gráficas <b>Curva V(z)</b> y <b>Curva A(z)</b>, la línea roja punteada marca la <b>Regla Segura</b> y la verde el <b>Nivel Actual</b>.
                </p>
                <div class="formula-box">V(h) = V_max · (h / h_max)³ &nbsp;|&nbsp; A(h) = A_max · (h / h_max)²</div>
            </div>
            """, unsafe_allow_html=True)

    # ---------------------------------------------------------
    # SUB-PESTAÑA 4: EJERCICIOS GUIADOS (CASOS PRÁCTICOS)
    # ---------------------------------------------------------
    with g_casos:
        st.subheader("🧪 3 Recorridos Prácticos Recomendados")
        st.caption("Sigue cualquiera de estas rutas paso a paso para dominar todas las capacidades de la herramienta.")

        _e1, _e2, _e3 = st.columns(3)
        with _e1:
            st.markdown("""
            <div class="exec-card border-amber">
                <h4>Receta 1 · Reunión Ejecutiva (5 min)</h4>
                <p>
                    <b>Objetivo:</b> Presentar el caso de negocio sin entrar en parámetros técnicos.<br><br>
                    1. Mantén el <b>Sidebar cerrado</b>.<br>
                    2. En <b>🔥 Presentación EPM</b>, selecciona <i>🔥 El Niño (Estiaje Crítico)</i>, cobertura <b>40 %</b> y <i>⭐ Piloto Híbrido</i>.<br>
                    3. Muestra los dos gráficos del <b>Frente 1</b> (100 L de lluvia) y el bloque de <b>Piedras Blancas (Frente 2A)</b>.<br>
                    4. Cierra en <b>🚨 Caso Estudio: Piedras Blancas</b> mostrando la hoja de ruta.
                </p>
            </div>
            """, unsafe_allow_html=True)

        with _e2:
            st.markdown("""
            <div class="exec-card border-rose">
                <h4>Receta 2 · Estrés y Día Cero (Piedras Blancas)</h4>
                <p>
                    <b>Objetivo:</b> Medir cuántos días extra de abastecimiento se ganan ante sequía.<br><br>
                    1. Abre el <b>Sidebar (<code>&gt;&gt;</code>)</b> y ve a <b>🧮 Simulador Interactivo</b>.<br>
                    2. En <b>⚙️ Geometría</b>, elige <b>Piedras Blancas</b>.<br>
                    3. En <b>🔬 Escenarios</b>, selecciona <i>🌋 El Niño Severo + CC 2050</i> y prueba <i>Mallas de Sombreo</i> al <b>40 %</b>.<br>
                    4. En <b>👥 Demanda</b>, ajusta población y observa la curva <b>Día Cero (Sin vs. Con Mitigación)</b> y la tarjeta <b>Ventaja vs. SUDS</b>.
                </p>
            </div>
            """, unsafe_allow_html=True)

        with _e3:
            st.markdown("""
            <div class="exec-card border-emerald">
                <h4>Receta 3 · Dividendo Energético + XM</h4>
                <p>
                    <b>Objetivo:</b> Cuantificar energía en cascada y validar con telemetría real.<br><br>
                    1. En el <b>Sidebar → ⚙️ Geometría</b>, elige <b>Riogrande II</b> o <b>Guatapé (El Peñol)</b>.<br>
                    2. En <b>🔬 Escenarios</b>, activa <i>Solares Flotantes FPV</i> al <b>30–40 %</b> bajo <i>El Niño</i>.<br>
                    3. En <b>⚡💰 Nexo Energía</b>, alterna la casilla <b>Generación en Cascada EPM</b> para ver el salto en <i>Ingresos Recuperados</i> y <i>Payback</i>.<br>
                    4. Pasa a <b>📡 Telemetría XM</b> y pulsa el botón azul para descargar la curva real de 180 días.
                </p>
            </div>
            """, unsafe_allow_html=True)

# -----------------------------------------
# Pie de Página Institucional
# -----------------------------------------
st.markdown("""
<div style="margin-top: 40px; padding: 14px 0 6px 0; border-top: 1px solid rgba(148, 163, 184, 0.35); text-align: center; color: #64748b; font-size: 0.85rem; letter-spacing: 0.02em;">
    omejia, CV-2026
</div>
""", unsafe_allow_html=True)