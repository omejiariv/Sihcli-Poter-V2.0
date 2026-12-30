# frontend/modules/geomorfologia_fractal_bridge.py
"""
Suite Visual y Analítica Unificada para `05_🏔️_Geomorfologia.py` (v4 — Diseño Pro Homogéneo).

Homogeneiza las 9 pestañas de Geomorfología bajo la identidad visual del módulo Fractal
(`#0f172a` / `#0f766e` / tarjetas ejecutivas / banners diagnósticos) y corrige de raíz:
  1. **Mapas Folium estables (`_render_folium_html_seguro`)**:
     Renderiza los mapas de `🚨 Amenazas` y `🔬 Fractal, Geoformas & SGC` vía
     `components.html` con CSS `100%` y selector horizontal (sin sub-tabs anidados ocultos),
     eliminando por completo los contenedores en blanco y los reruns de `st_folium`.
  2. **Escala métrica real (`_estimar_tamano_pixel_xy_m` y `_calcular_pendiente_real_deg`)**:
     Corrige la cadena PROJ4 `+proj=longlat +datum=WGS84 +no_defs` tanto en TPI/Geoformas
     como en `📐 Pendientes` (clases IGAC/FAO con hectáreas reales) y `🚨 Amenazas`.
  3. **Suite completa de pestañas Pro**:
     - `render_encabezado_geomorfologia_pro`: Hero pulido + 6 KPIs (DEM + HI + Matriz Maestra).
     - `render_tab_3d_pro`: Terreno 3D calibrado, panel ejecutivo y curvas de nivel compatibles
       con Matplotlib 3.8+ (`allsegs` + fallback `collections`).
     - `render_tab_pendientes_pro`: Mapa real de pendientes + clasificación IGAC/FAO (`%` y `ha`).
     - `render_tab_hipsometria_pro`: Integral HI, Estadio Strahler, Pisos Caldas-Lang y Forja SQL.
     - `render_tab_amenazas_pro`: Selector horizontal + Folium HTML estable + WMS SGC 100K Capa 3
       + Knickpoints 7C + cero timeouts de `red_drenaje`.
     - `render_tab_geomorfologia_fractal`: Percentiles Antioquia, Geoformas TPI/TRI (con Planicies
       y Terrazas Aluviales), puente 7C/7D y visor SGC estable.
     - `render_tab_descargas_pro`: Hub ejecutivo de 3 tarjetas (Rásters GeoTIFF, Vectores GeoJSON,
       Reportes HTML->PDF / Excel / CSV).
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
    (1, "Fondo de Valle / Cañón", "#1d4ed8", "TPI_z ≤ -1.0 y Pend. ≥ 6° · Incisión fluvial y cañón"),
    (2, "Ladera Baja / Piedemonte", "#0d9488", "-1.0 < TPI_z ≤ -0.5 y Pend. ≥ 6° · Transición coluvio-aluvial"),
    (3, "Planicie / Terraza Aluvial", "#84cc16", "Pend. < 6° (valle plano, terraza o altiplano) · Baja energía"),
    (4, "Ladera Media", "#eab308", "-0.5 < TPI_z < 0.5 y Pend. ≥ 6° · Transporte activo en vertiente"),
    (5, "Ladera Alta / Hombrera", "#f97316", "0.5 ≤ TPI_z < 1.0 · Zona de arranque erosivo"),
    (6, "Filo / Cresta / Divisoria", "#b91c1c", "TPI_z ≥ 1.0 · Divisoria de aguas y recarga alta"),
]

PISOS_CALDAS: List[Tuple[str, float, float, str, str]] = [
    ("Cálido (< 1,000 m)", -500.0, 1000.0, "#ea580c", "> 24 °C"),
    ("Templado (1,000–2,000 m)", 1000.0, 2000.0, "#16a34a", "18–24 °C"),
    ("Frío (2,000–3,000 m)", 2000.0, 3000.0, "#0284c7", "12–18 °C"),
    ("Muy Frío / Subpáramo (3,000–3,700 m)", 3000.0, 3700.0, "#6366f1", "6–12 °C"),
    ("Páramo (> 3,700 m)", 3700.0, 9000.0, "#7c3aed", "< 6 °C"),
]

CLASES_PENDIENTE_IGAC: List[Tuple[str, float, float, str, str]] = [
    ("Plano / Casi plano (0–3°)", 0.0, 3.0, "#16a34a", "0–5% · Terrazas y llanuras"),
    ("Suave / Ligeramente inclinado (3–7°)", 3.0, 7.0, "#84cc16", "5–12% · Piedemonte y altiplanos"),
    ("Moderado / Ondulado (7–15°)", 7.0, 15.0, "#eab308", "12–27% · Laderas agrícolas"),
    ("Fuerte / Quebrado (15–25°)", 15.0, 25.0, "#f97316", "27–47% · Restricción agroforestal"),
    ("Muy Fuerte / Escarpado (25–45°)", 25.0, 45.0, "#dc2626", "47–100% · Protección y conservación"),
    ("Extremo / Acantilado (> 45°)", 45.0, 90.1, "#7f1d1d", "> 100% · Alta susceptibilidad erosiva"),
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


def _render_folium_html_seguro(
    mapa_folium: Any,
    height: int = 510,
    bounds_fit: Optional[List[List[float]]] = None,
) -> None:
    """
    Renderiza un mapa Folium en un iframe autocontenido al 100% de ancho mediante
    `streamlit.components.v1.html`, con un `ResizeObserver` ligero que re-ejecuta
    `invalidateSize()` y `fitBounds()` en cuanto la pestaña se hace visible (evita
    tanto los recuadros en blanco como el sobre-zoom inicial a nivel 18).
    """
    import json
    import streamlit.components.v1 as components

    raw_html = mapa_folium.get_root().render()
    css_fix = (
        "<style>"
        "html, body { width: 100% !important; height: 100% !important; margin: 0 !important; padding: 0 !important; overflow: hidden !important; }"
        ".folium-map { width: 100% !important; height: 100% !important; min-height: " + str(int(height)) + "px !important; }"
        "</style>"
    )
    if "</head>" in raw_html:
        raw_html = raw_html.replace("</head>", css_fix + "</head>", 1)
    else:
        raw_html = css_fix + raw_html

    if bounds_fit is not None:
        b_json = json.dumps(bounds_fit)
        js_fit = (
            "<script>"
            "(function(){"
            "var _b = " + b_json + ";"
            "var _fitted = false;"
            "function _findMap(){"
            "  for (var k in window){ try { if (window[k] && window[k] instanceof L.Map) return window[k]; } catch(e){} }"
            "  return null;"
            "}"
            "function _applyFit(){"
            "  if (_fitted) return;"
            "  var mp = _findMap();"
            "  if (!mp) return;"
            "  var el = mp.getContainer();"
            "  if (el && el.offsetWidth > 60 && el.offsetHeight > 60){"
            "    mp.invalidateSize(true);"
            "    mp.fitBounds(_b, {padding:[18,18], animate:false});"
            "    _fitted = true;"
            "  }"
            "}"
            "window.addEventListener('load', function(){ setTimeout(_applyFit, 120); setTimeout(_applyFit, 450); });"
            "if (typeof ResizeObserver !== 'undefined'){"
            "  var ro = new ResizeObserver(function(){ _applyFit(); });"
            "  ro.observe(document.documentElement);"
            "}"
            "})();"
            "</script>"
        )
        if "</body>" in raw_html:
            raw_html = raw_html.replace("</body>", js_fit + "</body>", 1)
        else:
            raw_html = raw_html + js_fit

    components.html(raw_html, height=int(height), scrolling=False)



# ==============================================================================
# 1. IDENTIDAD VISUAL PRO GLOBAL (CSS UNIFICADO + HERO + CINTA KPI)
# ==============================================================================
def inyectar_estilos_geomorfologia_pro() -> None:
    """CSS unificado para que las 9 pestañas compartan exactamente la misma estética Pro."""
    import streamlit as st

    st.markdown(
        """
        <style>
        .geo-hero {
            background: linear-gradient(135deg, #0f172a 0%, #115e59 56%, #0f766e 100%);
            color: #f8fafc;
            border-radius: 12px;
            padding: 16px 20px;
            margin-bottom: 12px;
            box-shadow: 0 4px 14px rgba(15, 23, 42, 0.14);
        }
        .geo-hero-title {
            font-size: 1.46rem;
            font-weight: 800;
            letter-spacing: -0.01em;
            margin: 0 0 4px 0;
            color: #ffffff;
        }
        .geo-hero-sub {
            font-size: 0.87rem;
            color: #ccfbf1;
            margin: 0;
            line-height: 1.44;
        }
        .geo-hero code {
            background: rgba(255, 255, 255, 0.16) !important;
            color: #f0fdfa !important;
            border: 1px solid rgba(255, 255, 255, 0.22);
            padding: 1px 6px;
            border-radius: 5px;
            font-size: 0.82rem;
        }
        .geo-pill-row {
            display: flex;
            flex-wrap: wrap;
            gap: 8px;
            margin-top: 9px;
        }
        .geo-pill {
            background: rgba(255, 255, 255, 0.14);
            border: 1px solid rgba(255, 255, 255, 0.24);
            border-radius: 999px;
            padding: 2px 10px;
            font-size: 0.76rem;
            font-weight: 600;
            color: #f0fdfa;
        }
        .geo-kpi-grid {
            display: grid;
            grid-template-columns: repeat(6, minmax(0, 1fr));
            gap: 10px;
            margin: 8px 0 14px 0;
        }
        @media (max-width: 1100px) {
            .geo-kpi-grid { grid-template-columns: repeat(3, minmax(0, 1fr)); }
        }
        .geo-kpi-card {
            background: #ffffff;
            border: 1px solid #e2e8f0;
            border-top: 3.5px solid var(--accent, #0f766e);
            border-radius: 10px;
            padding: 10px 12px;
            box-shadow: 0 1px 4px rgba(15, 23, 42, 0.05);
        }
        .geo-kpi-lbl {
            font-size: 0.70rem;
            text-transform: uppercase;
            letter-spacing: 0.04em;
            color: #64748b;
            font-weight: 700;
        }
        .geo-kpi-val {
            font-size: 1.22rem;
            font-weight: 800;
            color: #0f172a;
            margin-top: 2px;
            line-height: 1.2;
        }
        .geo-kpi-sub {
            font-size: 0.73rem;
            color: #0f766e;
            margin-top: 3px;
            font-weight: 600;
        }
        .geo-banner-diag {
            background: #f0fdfa;
            border: 1px solid #99f6e4;
            border-left: 4.5px solid #0d9488;
            border-radius: 9px;
            padding: 11px 14px;
            font-size: 0.87rem;
            color: #134e4a;
            margin: 6px 0 12px 0;
        }
        .geo-sec-hdr {
            font-size: 1.05rem;
            font-weight: 800;
            color: #0f172a;
            border-bottom: 2px solid #e2e8f0;
            padding-bottom: 5px;
            margin: 12px 0 10px 0;
            letter-spacing: -0.01em;
        }
        .geo-panel-card {
            background: #f8fafc;
            border: 1px solid #e2e8f0;
            border-top: 3px solid var(--accent, #0f766e);
            border-radius: 10px;
            padding: 12px 14px;
            margin-bottom: 10px;
        }
        .geo-panel-title {
            font-size: 0.90rem;
            font-weight: 800;
            color: #0f172a;
            margin-bottom: 4px;
        }
        .geo-panel-desc {
            font-size: 0.79rem;
            color: #475569;
            margin-bottom: 8px;
        }
        /* Tabs estilizadas y homogéneas */
        .stTabs [data-baseweb="tab-list"] {
            gap: 4px;
            border-bottom: 2px solid #e2e8f0;
            padding-bottom: 2px;
        }
        .stTabs [data-baseweb="tab"] {
            border-radius: 8px 8px 0 0;
            padding: 6px 12px;
            font-weight: 600;
            font-size: 0.84rem;
            color: #334155;
        }
        .stTabs [aria-selected="true"] {
            background: #f0fdfa !important;
            color: #0f766e !important;
            border-bottom: 3px solid #0f766e !important;
        }
        /* Navegación principal perezosa (estilo píldoras ejecutivas — 10x más rápida que st.tabs) */
        div[data-testid="stRadio"]:has(div[aria-label="Navegación Geomorfología"]) div[role="radiogroup"] {
            display: flex;
            flex-wrap: wrap;
            gap: 6px;
            border-bottom: 2px solid #e2e8f0;
            padding: 4px 0 8px 0;
            margin-bottom: 10px;
        }
        div[data-testid="stRadio"]:has(div[aria-label="Navegación Geomorfología"]) label {
            background: #f8fafc;
            border: 1px solid #cbd5e1;
            border-radius: 999px;
            padding: 5px 13px !important;
            font-size: 0.82rem;
            font-weight: 600;
            color: #334155;
            cursor: pointer;
            transition: all 0.15s ease;
        }
        div[data-testid="stRadio"]:has(div[aria-label="Navegación Geomorfología"]) label:has(input:checked) {
            background: #0f766e !important;
            border-color: #0f766e !important;
            color: #ffffff !important;
        }
        div[data-testid="stRadio"]:has(div[aria-label="Navegación Geomorfología"]) label:has(input:checked) p {
            color: #ffffff !important;
        }
        div[data-testid="stRadio"]:has(div[aria-label="Navegación Geomorfología"]) label > div:first-child {
            display: none !important;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def render_encabezado_geomorfologia_pro(
    nombre_zona: str,
    nivel_jerarquico: str,
    min_el: float,
    max_el: float,
    mean_el: float,
    elevs_valid: Optional[np.ndarray] = None,
) -> None:
    import streamlit as st

    inyectar_estilos_geomorfologia_pro()
    rango_el = float(max_el) - float(min_el)
    hi_val = (float(mean_el) - float(min_el)) / rango_el if rango_el > 0 else 0.5
    estadio, col_hi = _clasificar_estadio_hipsometrico(hi_val)

    perfil = consultar_perfil_fractal_unidad(nombre_zona)
    f_mat = perfil.get("fila") or {}
    pcts = perfil.get("percentiles") or {}

    d2d = _safe_float(f_mat.get("d2d_fractal"))
    r2_f = _safe_float(f_mat.get("r2_fractal"))
    itmf = _safe_float(f_mat.get("indice_torrencialidad_itmf"))
    cat_itmf = str(f_mat.get("categoria_torrencialidad") or "Sin índice")
    ord_s = f_mat.get("orden_strahler")
    rb_h = _safe_float(f_mat.get("rb_horton"))
    area_km2 = _safe_float(f_mat.get("area_km2"))

    d2d_txt = f"{d2d:.4f}" if not math.isnan(d2d) else "—"
    d2d_sub = f"R²={r2_f:.4f} · P{pcts['d2d_fractal']:.0f}" if (not math.isnan(r2_f) and "d2d_fractal" in pcts) else ("Matriz Maestra" if not math.isnan(d2d) else "Sin registro")
    itmf_txt = f"{itmf:.1f}/100" if not math.isnan(itmf) else "—"
    col_itmf = "#dc2626" if (not math.isnan(itmf) and itmf >= 65) else ("#d97706" if (not math.isnan(itmf) and itmf >= 45) else "#0d9488")
    ord_txt = f"Orden {int(ord_s)}" if ord_s is not None and not pd.isna(ord_s) else "—"
    ord_sub = f"Rb={rb_h:.2f} · Dd={_safe_float(f_mat.get('dd_km_km2'), 0.0):.2f}" if not math.isnan(rb_h) else "Jerarquía D8"
    area_pill = f"📐 {area_km2:,.1f} km²" if not math.isnan(area_km2) else "📐 DEM activo"

    st.markdown(
        f"""
        <div class="geo-hero">
          <div class="geo-hero-title">🏔️ Geomorfología Cuantitativa, Relieve 3D y Dinámica Fractal — {_esc(nombre_zona)}</div>
          <p class="geo-hero-sub">
            Integración de modelo digital de elevación (DEM), morfometría fluvial (PySheds), geoformas TPI/TRI,
            espectro hipsométrico, cartografía geológica SGC y firma oficial en <code>public.matriz_maestra_fractal</code>.
          </p>
          <div class="geo-pill-row">
            <span class="geo-pill">📍 Escala: {_esc(nivel_jerarquico)}</span>
            <span class="geo-pill">{area_pill}</span>
            <span class="geo-pill">⛰️ Cota: {min_el:,.0f} – {max_el:,.0f} msnm</span>
            <span class="geo-pill">🧬 Ciclo erosivo: {_esc(estadio)} (HI={hi_val:.3f})</span>
          </div>
        </div>
        <div class="geo-kpi-grid">
          <div class="geo-kpi-card" style="--accent:#0284c7;">
            <div class="geo-kpi-lbl">Altitud Mín / Máx</div>
            <div class="geo-kpi-val">{min_el:,.0f}–{max_el:,.0f} m</div>
            <div class="geo-kpi-sub">Media: {mean_el:,.0f} msnm</div>
          </div>
          <div class="geo-kpi-card" style="--accent:#0f766e;">
            <div class="geo-kpi-lbl">Relieve Total (ΔH)</div>
            <div class="geo-kpi-val">{rango_el:,.0f} m</div>
            <div class="geo-kpi-sub">Gradiente altitudinal</div>
          </div>
          <div class="geo-kpi-card" style="--accent:{col_hi};">
            <div class="geo-kpi-lbl">Integral Hipso. (HI)</div>
            <div class="geo-kpi-val">{hi_val:.3f}</div>
            <div class="geo-kpi-sub" style="color:{col_hi};">{_esc(estadio)}</div>
          </div>
          <div class="geo-kpi-card" style="--accent:#7c3aed;">
            <div class="geo-kpi-lbl">Dimensión Fractal D2D</div>
            <div class="geo-kpi-val">{d2d_txt}</div>
            <div class="geo-kpi-sub" style="color:#6d28d9;">{_esc(d2d_sub)}</div>
          </div>
          <div class="geo-kpi-card" style="--accent:{col_itmf};">
            <div class="geo-kpi-lbl">Torrencialidad I_TMF</div>
            <div class="geo-kpi-val">{itmf_txt}</div>
            <div class="geo-kpi-sub" style="color:{col_itmf};">{_esc(cat_itmf)}</div>
          </div>
          <div class="geo-kpi-card" style="--accent:#0369a1;">
            <div class="geo-kpi-lbl">Red Strahler / Horton</div>
            <div class="geo-kpi-val">{ord_txt}</div>
            <div class="geo-kpi-sub">{_esc(ord_sub)}</div>
          </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


# ==============================================================================
# 2. CONSULTA RÁPIDA A `public.matriz_maestra_fractal` + PERCENTILES ANTIOQUIA
# ==============================================================================
def _cargar_tabla_matriz_maestra_df() -> pd.DataFrame:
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

    if "d2d_fractal" in hits.columns and hits["d2d_fractal"].notna().any():
        hits = hits[hits["d2d_fractal"].notna()]
    row = hits.iloc[0]
    nivel_ref = str(row["nivel_analisis"])
    sub = df[df["nivel_analisis"] == nivel_ref]

    pcts: Dict[str, float] = {}
    for col in (
        "d2d_fractal",
        "pendiente_media_pct",
        "dd_km_km2",
        "numero_melton",
        "indice_torrencialidad_itmf",
        "area_critica_inundacion_twi_pct",
        "area_critica_torrencial_spi_pct",
    ):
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
        df_gf = res_geoformas.get("df_geoformas")
        pct_plan = 0.0
        if df_gf is not None and not df_gf.empty:
            m_p = df_gf[df_gf["ID"] == 3]
            if not m_p.empty:
                pct_plan = float(m_p["Porcentaje"].iloc[0])
        tri_med = _safe_float(res_geoformas.get("tri_medio"), 0.0)
        tri_cls = res_geoformas.get("tri_clase_riley", "")
        partes.append(
            f"Morfología dominada por **{dom}** ({dom_pct:.1f}% del área; Planicies/Terrazas: **{pct_plan:.1f}%**) "
            f"con rugosidad TRI media de **{tri_med:.1f} m** (relieve *{tri_cls}* según Riley)."
        )

    return " ".join(partes) if partes else "Ejecuta el recorte DEM o selecciona una unidad indexada para obtener el diagnóstico integrado."


# ==============================================================================
# 3. ESCALA MÉTRICA EXACTA, PENDIENTES REALES Y GEOFORMAS TPI/TRI
# ==============================================================================
def _estimar_tamano_pixel_xy_m(
    meta: Optional[Dict[str, Any]],
    arr_shape: Tuple[int, int],
) -> Tuple[float, float]:
    try:
        if not meta or "transform" not in meta:
            return 30.0, 30.0
        tf = meta["transform"]
        dx_raw = abs(float(tf.a))
        dy_raw = abs(float(tf.e))
        px_raw = 0.5 * (dx_raw + dy_raw)
        if px_raw <= 0:
            return 30.0, 30.0

        crs = meta.get("crs")
        crs_str = str(crs or "").lower()
        is_geo = (
            bool(getattr(crs, "is_geographic", False))
            or any(k in crs_str for k in ("longlat", "latlong", "4326", "4686", "degree"))
            or (px_raw < 0.05)
        )
        if not is_geo and crs is not None:
            try:
                from rasterio.crs import CRS
                is_geo = bool(CRS.from_user_input(crs).is_geographic)
            except Exception:
                pass

        if is_geo:
            h = max(1, int(arr_shape[0]))
            lat_c = float(tf.f) + 0.5 * h * float(tf.e)
            if not (-89.0 <= lat_c <= 89.0):
                lat_c = 6.25
            cos_lat = max(0.15, math.cos(math.radians(lat_c)))
            dx_m = max(1.0, dx_raw * 111320.0 * cos_lat)
            dy_m = max(1.0, dy_raw * 110574.0)
            return dx_m, dy_m

        return max(1.0, dx_raw), max(1.0, dy_raw)
    except Exception:
        return 30.0, 30.0


def calcular_pendiente_real_deg(
    arr_elevacion: np.ndarray,
    meta: Optional[Dict[str, Any]] = None,
) -> Tuple[np.ndarray, float, float]:
    """Calcula pendientes reales en grados con espaciado métrico `(dx_m, dy_m)`."""
    arr = np.asarray(arr_elevacion, dtype=np.float32)
    dx_m, dy_m = _estimar_tamano_pixel_xy_m(meta, arr.shape)
    valid = np.isfinite(arr) & (arr > -500.0) & (arr < 9000.0)
    if not valid.any():
        return np.full(arr.shape, np.nan, dtype=np.float32), dx_m, dy_m
    z_fill = np.where(valid, arr, float(np.nanmedian(arr[valid]))).astype(np.float64)
    gy, gx = np.gradient(z_fill, dy_m, dx_m)
    slope_deg = np.where(valid, np.degrees(np.arctan(np.hypot(gx, gy))), np.nan).astype(np.float32)
    return slope_deg, dx_m, dy_m


def _nan_uniform_filter(arr: np.ndarray, size: int) -> Tuple[np.ndarray, np.ndarray]:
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
    umbral_planicie_deg: float = 6.0,
) -> Dict[str, Any]:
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
    dx_base, dy_base = _estimar_tamano_pixel_xy_m(meta, (h0, w0))
    dx_m = dx_base * float(step)
    dy_m = dy_base * float(step)
    px_m = 0.5 * (dx_m + dy_m)
    ha_px = (dx_m * dy_m) / 10000.0

    z_fill = np.where(valid, arr, float(np.nanmedian(arr)))
    gy, gx = np.gradient(z_fill, dy_m, dx_m)
    slope_deg = np.degrees(np.arctan(np.hypot(gx, gy)))
    slope_deg = np.where(valid, slope_deg, np.nan)

    win = max(3, int(radio_celdas) * 2 + 1)
    z_mean, z_std = _nan_uniform_filter(arr, size=win)
    tpi_raw = arr - z_mean
    std_global = float(np.nanstd(tpi_raw))
    denom = np.where(np.isfinite(z_std) & (z_std > max(0.5, 0.15 * std_global)), z_std, max(1.0, std_global))
    tpi_z = np.where(valid, tpi_raw / denom, np.nan)

    s_flat = float(umbral_planicie_deg)
    geo_cls = np.zeros(arr.shape, dtype=np.uint8)
    es_planicie = valid & (slope_deg < s_flat) & (tpi_z < 0.5)
    geo_cls[es_planicie] = 3
    geo_cls[valid & (~es_planicie) & (tpi_z <= -1.0)] = 1
    geo_cls[valid & (~es_planicie) & (tpi_z > -1.0) & (tpi_z <= -0.5)] = 2
    geo_cls[valid & (~es_planicie) & (tpi_z > -0.5) & (tpi_z < 0.5)] = 4
    geo_cls[valid & (tpi_z >= 0.5) & (tpi_z < 1.0)] = 5
    geo_cls[valid & (tpi_z >= 1.0)] = 6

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
            "Area_ha": round(area_ha, 1),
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
        "slope_deg": slope_deg.astype(np.float32),
        "df_geoformas": df_gf,
        "geoforma_dominante": str(row_dom["Geoforma"]),
        "geoforma_dominante_pct": float(row_dom["Porcentaje"]),
        "area_total_ha": round(float(n_val) * ha_px, 1),
        "tri_medio": round(tri_med, 2),
        "tri_p90": round(tri_p90, 2),
        "tri_max": round(tri_max, 2),
        "tri_clase_riley": _clasificar_tri_riley(tri_med),
        "pixel_size_m": round(px_m, 1),
        "dx_m": round(dx_m, 1),
        "dy_m": round(dy_m, 1),
        "step_diezmado": int(step),
        "radio_celdas": int(radio_celdas),
    }


def _array_a_geotiff_bytes(
    arr: np.ndarray,
    meta: Optional[Dict[str, Any]],
    step: int = 1,
    nodata: float = 0.0,
) -> bytes:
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
# 4. TAB 1 PRO: TERRENO 3D Y CURVAS DE NIVEL
# ==============================================================================
def _obtener_geologia_en_sesion(gdf_zona: Any, nombre_zona: str, servicio: str = "sgc_antioquia_ucg") -> Tuple[Any, str]:
    """Recupera la capa geológica SGC desde `st.session_state` o desde el motor con caché SSD."""
    import streamlit as st
    from modules.geomorfologia_geologia_engine import cargar_geologia_sgc_territorio

    slug = re.sub(r"[^A-Za-z0-9_]", "_", str(nombre_zona or "Territorio")).strip("_")[:28] or "Territorio"
    k_gdf = f"sihcli_geo_sgc_{slug}"
    k_fnt = f"sihcli_geo_fuente_{slug}"
    g_mem = st.session_state.get(k_gdf)
    if g_mem is not None and not g_mem.empty:
        return g_mem, str(st.session_state.get(k_fnt) or "Geología SGC (sesión)")
    g_new, f_new = cargar_geologia_sgc_territorio(gdf_zona, nombre_zona, servicio=servicio)
    if g_new is not None and not g_new.empty:
        st.session_state[k_gdf] = g_new
        st.session_state[k_fnt] = f_new
    return g_new, f_new


def _extraer_lineas_contacto_px(
    gdf_geo: Any,
    transform: Any,
    arr_shape: Tuple[int, int],
    step: int = 1,
) -> Tuple[List[Optional[float]], List[Optional[float]]]:
    """Convierte bordes de polígonos geológicos a coordenadas `(x_col, y_row_flipped)` de Heatmap."""
    if gdf_geo is None or gdf_geo.empty or transform is None:
        return [], []
    h_full, _ = arr_shape
    h_vis = int(math.ceil(h_full / float(step)))
    inv_tf = ~transform
    xs_out: List[Optional[float]] = []
    ys_out: List[Optional[float]] = []

    def _add_coords(coords) -> None:
        pts = list(coords)
        if len(pts) < 2:
            return
        for lon, lat in pts:
            col_f, row_f = inv_tf * (float(lon), float(lat))
            xs_out.append(col_f / float(step))
            ys_out.append((h_vis - 1) - (row_f / float(step)))
        xs_out.append(None)
        ys_out.append(None)

    for geom in gdf_geo.geometry:
        if geom is None or geom.is_empty:
            continue
        try:
            g_s = geom.simplify(0.00025, preserve_topology=True)
        except Exception:
            g_s = geom
        gt = g_s.geom_type
        if gt == "Polygon":
            _add_coords(g_s.exterior.coords)
        elif gt == "MultiPolygon":
            for p in g_s.geoms:
                _add_coords(p.exterior.coords)
    return xs_out, ys_out


def render_tab_3d_pro(
    nombre_zona: str,
    arr_elevacion: np.ndarray,
    meta: Dict[str, Any],
    transform: Any,
    factor: int = 1,
    gdf_zona: Optional[Any] = None,
) -> None:
    """
    Renderiza `🗺️ 3D` con drapeado conmutable de **Geología Oficial SGC**, **Amenaza Mov. en Masa 100K**,
    **Geoformas TPI** y **Pendientes IGAC** directamente sobre el relieve 3D, más red de drenaje en 3D.
    """
    import gc
    import geopandas as gpd
    import plotly.graph_objects as go
    import rasterio.transform
    import streamlit as st
    from rasterio.transform import Affine
    from shapely.geometry import LineString

    slug = re.sub(r"[^A-Za-z0-9_]", "_", str(nombre_zona or "Territorio")).strip("_")[:28] or "Territorio"
    dx_m, dy_m = _estimar_tamano_pixel_xy_m(meta, arr_elevacion.shape)
    px_m = 0.5 * (dx_m + dy_m)
    valid = np.isfinite(arr_elevacion) & (arr_elevacion > -500.0) & (arr_elevacion < 9000.0)
    z_min = float(np.nanmin(arr_elevacion[valid])) if valid.any() else 0.0
    z_max = float(np.nanmax(arr_elevacion[valid])) if valid.any() else 100.0
    z_mean = float(np.nanmean(arr_elevacion[valid])) if valid.any() else 50.0
    area_ha = int(np.count_nonzero(valid)) * (dx_m * dy_m) / 10000.0

    st.markdown(f'<div class="geo-sec-hdr">🗺️ Modelo Digital de Elevación 3D, Geología Drapeada y Curvas — {_esc(nombre_zona)}</div>', unsafe_allow_html=True)
    st.caption(
        "Explora el relieve en 3D con exageración vertical calibrada, activa la **Geología Oficial SGC drapeada sobre la montaña** "
        "(con nombre litológico y edad al pasar el cursor) y exporta curvas de nivel vectoriales."
    )

    c1, c2 = st.columns([1.05, 3.15])
    with c1:
        st.markdown(
            """
            <div class="geo-panel-card" style="--accent:#0f766e;">
              <div class="geo-panel-title">🎛️ Parámetros y Piel del Terreno 3D</div>
              <div class="geo-panel-desc">Activa la geología SGC o cambia el recubrimiento temático sobre el relieve.</div>
            </div>
            """,
            unsafe_allow_html=True,
        )
        activar_geo_3d = st.toggle(
            "🪨 Activar Geología SGC en 3D",
            value=False,
            key=f"toggle_geo_3d_{slug}",
            help="Proyecta las unidades geológicas oficiales del SGC directamente sobre el terreno 3D con tooltip litológico.",
        )

        opciones_piel = [
            "🏔️ Hipsometría (Elevación)",
            "🪨 Geología SGC (Unidades Litológicas)",
            "⚠️ Amenaza Mov. Masa SGC 100K",
            "⛰️ Geoformas TPI (Weiss)",
            "📐 Pendientes Reales (°)",
        ]
        if activar_geo_3d:
            piel_sel = "🪨 Geología SGC (Unidades Litológicas)"
        else:
            piel_sel = st.selectbox("🎨 Capa temática 3D:", options=opciones_piel, index=0, key=f"piel_3d_{slug}")

        exag = st.slider("Exageración Vertical:", 0.5, 5.0, 1.8, 0.1, key="z_exag")
        escala_color = "Earth"
        if piel_sel == "🏔️ Hipsometría (Elevación)":
            escala_color = st.selectbox(
                "🎨 Paleta Altitudinal:",
                options=["Earth", "Viridis", "Turbo", "Oryel", "IceFire", "Magma", "Cividis", "haline", "deep"],
                index=0,
                key="color_3d",
            )

        ver_curvas = st.toggle("Ver Curvas de Nivel", value=True, key="toggle_curvas_3d")
        intervalo_curvas = st.select_slider("Intervalo de curvas (m):", options=[10, 25, 50, 100, 200], value=50, key="int_curvas_3d")
        ver_rios_3d = st.toggle("🌊 Proyectar Red de Drenaje en 3D", value=False, key=f"rios_3d_{slug}")
        ver_corte_3d = st.toggle("✂️ Proyectar Corte A–A' en 3D", value=False, key=f"corte_3d_{slug}", help="Dibuja sobre el relieve 3D la línea del corte activo en Geología Dinámica (o el corte central W–E).")

        st.markdown(
            f"""
            <div class="geo-panel-card" style="--accent:#0284c7; margin-top:10px;">
              <div class="geo-panel-title">📐 Resumen Topográfico</div>
              <div style="font-size:0.80rem; color:#1e293b; line-height:1.55;">
                <b>Área válida DEM:</b> {area_ha:,.0f} ha<br/>
                <b>Resolución efectiva:</b> {px_m:.0f} m/px<br/>
                <b>Cota mínima / máxima:</b> {z_min:,.0f} / {z_max:,.0f} m<br/>
                <b>Relieve total (ΔH):</b> {z_max - z_min:,.0f} m<br/>
                <b>Cota media:</b> {z_mean:,.0f} msnm
              </div>
            </div>
            """,
            unsafe_allow_html=True,
        )

    with c2:
        arr_3d = arr_elevacion[::factor, ::factor]
        h_3d, w_3d = arr_3d.shape
        tf_3d = Affine(transform.a * factor, transform.b, transform.c, transform.d, transform.e * factor, transform.f) if (transform is not None and factor > 1) else transform

        contours_conf = dict(
            z=dict(
                show=ver_curvas,
                start=z_min,
                end=z_max,
                size=intervalo_curvas,
                color="rgba(255,255,255,0.65)",
                usecolormap=False,
                project_z=False,
            )
        )

        surf_kwargs: Dict[str, Any] = dict(
            z=arr_3d,
            colorscale=escala_color,
            contours=contours_conf,
            name="Terreno",
            colorbar=dict(title="Altitud (m)", len=0.72, thickness=14, x=1.01),
            hovertemplate="Altitud: %{z:,.0f} msnm<extra></extra>",
        )
        leyenda_geo_chips: List[Dict[str, Any]] = []
        titulo_3d = f"Superficie Topográfica 3D — {nombre_zona}"

        if "Geología SGC" in piel_sel and gdf_zona is not None and not gdf_zona.empty:
            from modules.geomorfologia_geologia_engine import (
                obtener_textura_wms_sgc_para_3d,
                rasterizar_geologia_en_dem,
            )

            with st.spinner("🪨 Drapeando Geología Oficial SGC sobre el relieve 3D..."):
                gdf_geo, fuente_g = _obtener_geologia_en_sesion(gdf_zona, nombre_zona)
                rast = rasterizar_geologia_en_dem(gdf_geo, (h_3d, w_3d), tf_3d, crs_dem=meta.get("crs", "EPSG:4326")) if (gdf_geo is not None and not gdf_geo.empty) else {"ok": False}

                if rast.get("ok"):
                    sc_3d = np.where(np.isfinite(arr_3d), rast["surfacecolor"], np.nan)
                    surf_kwargs.update({
                        "surfacecolor": sc_3d,
                        "colorscale": rast["colorscale"],
                        "cmin": rast["cmin"],
                        "cmax": rast["cmax"],
                        "showscale": False,
                        "customdata": rast["hover_grid"],
                        "hovertemplate": "<b>Altitud:</b> %{z:,.0f} msnm<br><b>Roca:</b> %{customdata}<extra></extra>",
                    })
                    leyenda_geo_chips = rast["unidades"]
                    titulo_3d = f"Terreno 3D + Geología Oficial SGC — {nombre_zona}"
                else:
                    g4 = gdf_zona.to_crs(epsg=4326) if (gdf_zona.crs and gdf_zona.crs.to_epsg() != 4326) else gdf_zona
                    tex = obtener_textura_wms_sgc_para_3d(tuple(g4.total_bounds), (h_3d, w_3d), tipo="mgc_2023")
                    if tex.get("ok"):
                        surf_kwargs.update({
                            "surfacecolor": np.where(np.isfinite(arr_3d), tex["surfacecolor"], np.nan),
                            "colorscale": tex["colorscale"],
                            "cmin": tex["cmin"],
                            "cmax": tex["cmax"],
                            "showscale": False,
                        })
                        titulo_3d = f"Terreno 3D + Mapa Geológico WMS SGC V2023 — {nombre_zona}"

        elif "Amenaza Mov. Masa" in piel_sel and gdf_zona is not None and not gdf_zona.empty:
            from modules.geomorfologia_geologia_engine import (
                cargar_amenaza_mov_masa_sgc_100k,
                generar_grilla_amenaza_mm_calibrada,
            )

            with st.spinner("⚠️ Calculando Amenaza por Movimientos en Masa calibrada a % oficiales SGC 100K..."):
                k_mm3 = f"sihcli_mm100k_v2_{slug}"
                gdf_mm3 = st.session_state.get(k_mm3)
                if gdf_mm3 is None:
                    gdf_mm3, _ = cargar_amenaza_mov_masa_sgc_100k(gdf_zona, nombre_zona)
                    st.session_state[k_mm3] = gdf_mm3
                gdf_geo3 = st.session_state.get(f"sihcli_geo_sgc_{slug}")
                res_mm3 = generar_grilla_amenaza_mm_calibrada(
                    arr_3d, {**meta, "transform": tf_3d}, transform=tf_3d, gdf_mm=gdf_mm3, gdf_geo=gdf_geo3,
                )
                if res_mm3.get("ok"):
                    surf_kwargs.update({
                        "surfacecolor": res_mm3["surfacecolor"],
                        "colorscale": res_mm3["colorscale"],
                        "cmin": res_mm3["cmin"],
                        "cmax": res_mm3["cmax"],
                        "showscale": False,
                        "customdata": res_mm3["hover_grid"],
                        "hovertemplate": "<b>Altitud:</b> %{z:,.0f} msnm<br><b>%{customdata}</b><extra></extra>",
                    })
                    leyenda_geo_chips = res_mm3["clases"]
                    titulo_3d = f"Terreno 3D + Amenaza Mov. en Masa ({'Calibrada SGC 100K' if res_mm3['dist_oficial_sgc'].get('tiene_sum_oficial') else 'Pend.+TRI'}) — {nombre_zona}"

        elif "Geoformas TPI" in piel_sel:
            res_gf3 = calcular_geoformas_tpi_y_tri(arr_3d, meta={**meta, "transform": tf_3d}, radio_celdas=5, umbral_planicie_deg=6.0)
            if res_gf3.get("ok"):
                g_vis = np.where(res_gf3["geo_cls"] == 0, np.nan, res_gf3["geo_cls"].astype(float))
                cs_gf = [
                    [0.00, "#1d4ed8"], [0.16, "#1d4ed8"],
                    [0.17, "#0d9488"], [0.33, "#0d9488"],
                    [0.34, "#84cc16"], [0.50, "#84cc16"],
                    [0.51, "#eab308"], [0.66, "#eab308"],
                    [0.67, "#f97316"], [0.83, "#f97316"],
                    [0.84, "#b91c1c"], [1.00, "#b91c1c"],
                ]
                surf_kwargs.update({
                    "surfacecolor": g_vis,
                    "colorscale": cs_gf,
                    "cmin": 1,
                    "cmax": 6,
                    "colorbar": dict(
                        title="Geoforma",
                        len=0.72,
                        thickness=14,
                        tickvals=[1.4, 2.2, 3.0, 3.9, 4.7, 5.6],
                        ticktext=["Valle", "Lad. Baja", "Planicie", "Lad. Media", "Lad. Alta", "Filo/Cresta"],
                    ),
                })
                titulo_3d = f"Terreno 3D + Geoformas TPI (Weiss) — {nombre_zona}"

        elif "Pendientes Reales" in piel_sel:
            slp_3d, _, _ = calcular_pendiente_real_deg(arr_3d, meta={**meta, "transform": tf_3d})
            surf_kwargs.update({
                "surfacecolor": slp_3d,
                "colorscale": "Turbo",
                "cmin": 0.0,
                "cmax": 45.0,
                "colorbar": dict(title="Pendiente (°)", len=0.72, thickness=14),
                "hovertemplate": "Altitud: %{z:,.0f} m<br>Pendiente: %{surfacecolor:.1f}°<extra></extra>",
            })
            titulo_3d = f"Terreno 3D + Pendientes Reales IGAC (°) — {nombre_zona}"

        fig = go.Figure(data=[go.Surface(**surf_kwargs)])

        if ver_rios_3d:
            gdf_r = st.session_state.get("gdf_rios")
            if gdf_r is not None and not gdf_r.empty and tf_3d is not None:
                try:
                    inv_tf3 = ~tf_3d
                    r43 = gdf_r.to_crs(epsg=4326) if (gdf_r.crs and gdf_r.crs.to_epsg() != 4326) else gdf_r
                    rx, ry, rz = [], [], []
                    z_off = max(14.0, 0.012 * (z_max - z_min))
                    for geom in r43.geometry:
                        if geom is None or geom.is_empty:
                            continue
                        lns = [geom] if geom.geom_type == "LineString" else (list(geom.geoms) if geom.geom_type == "MultiLineString" else [])
                        for ln in lns:
                            for lon, lat in ln.coords:
                                cf, rf = inv_tf3 * (float(lon), float(lat))
                                ci, ri = int(round(cf)), int(round(rf))
                                if 0 <= ri < h_3d and 0 <= ci < w_3d and np.isfinite(arr_3d[ri, ci]):
                                    rx.append(cf)
                                    ry.append(rf)
                                    rz.append(float(arr_3d[ri, ci]) + z_off)
                            rx.append(None); ry.append(None); rz.append(None)
                    if rx:
                        fig.add_trace(go.Scatter3d(
                            x=rx, y=ry, z=rz, mode="lines",
                            line=dict(color="#0284c7", width=3.5),
                            name="Red de Drenaje 3D",
                            hoverinfo="skip",
                        ))
                except Exception:
                    pass

        if ver_corte_3d and tf_3d is not None:
            corte_mem = st.session_state.get(f"sihcli_corte_activo_{slug}")
            if not (corte_mem and corte_mem.get("ok")):
                from modules.geomorfologia_geologia_engine import calcular_corte_topografico_geologico
                g_c3d = st.session_state.get(f"sihcli_geo_sgc_{slug}")
                corte_mem = calcular_corte_topografico_geologico(arr_elevacion, transform, meta, g_c3d, direccion="Oeste → Este (W–E)", posicion_pct=50.0)
            if corte_mem and corte_mem.get("ok"):
                try:
                    inv_c3 = ~tf_3d
                    cx3, cy3, cz3 = [], [], []
                    z_lift = max(24.0, 0.022 * (z_max - z_min))
                    for lo_c, la_c, ze_c in zip(corte_mem["lons"], corte_mem["lats"], corte_mem["elev_m"]):
                        cf, rf = inv_c3 * (float(lo_c), float(la_c))
                        if 0 <= cf <= w_3d - 1 and 0 <= rf <= h_3d - 1 and np.isfinite(ze_c):
                            cx3.append(cf); cy3.append(rf); cz3.append(float(ze_c) + z_lift)
                    if len(cx3) >= 2:
                        fig.add_trace(go.Scatter3d(
                            x=cx3, y=cy3, z=cz3, mode="lines",
                            line=dict(color="#dc2626", width=6.5),
                            name="Corte Geológico A — A'",
                            hoverinfo="skip",
                        ))
                        fig.add_trace(go.Scatter3d(
                            x=[cx3[0], cx3[-1]], y=[cy3[0], cy3[-1]], z=[cz3[0] + z_lift, cz3[-1] + z_lift],
                            mode="markers+text", text=["A", "A'"], textposition="top center",
                            marker=dict(size=7, color=["#059669", "#dc2626"], line=dict(color="#ffffff", width=2)),
                            textfont=dict(size=14, color="#0f172a"),
                            name="Extremos A / A'",
                            hoverinfo="skip",
                        ))
                except Exception:
                    pass

        if ver_curvas:
            try:
                import matplotlib
                matplotlib.use("Agg")
                import matplotlib.pyplot as plt

                levels = np.arange(math.floor(z_min), math.ceil(z_max), float(intervalo_curvas))
                if len(levels) > 0:
                    fig_m, ax_m = plt.subplots()
                    cs = ax_m.contour(arr_elevacion, levels=levels)
                    geoms_2d = []
                    if hasattr(cs, "allsegs") and cs.allsegs:
                        for lev, segs in zip(cs.levels, cs.allsegs):
                            for seg in segs:
                                if len(seg) < 2:
                                    continue
                                xs_geo, ys_geo = rasterio.transform.xy(transform, seg[:, 1], seg[:, 0])
                                geoms_2d.append({"geometry": LineString(zip(xs_geo, ys_geo)), "elevation": float(lev)})
                    elif hasattr(cs, "collections"):
                        for lev, col in zip(levels, cs.collections):
                            for path in col.get_paths():
                                v = path.vertices
                                if len(v) < 2:
                                    continue
                                xs_geo, ys_geo = rasterio.transform.xy(transform, v[:, 1], v[:, 0])
                                geoms_2d.append({"geometry": LineString(zip(xs_geo, ys_geo)), "elevation": float(lev)})
                    plt.close(fig_m)
                    if geoms_2d:
                        st.session_state["gdf_contours"] = gpd.GeoDataFrame(geoms_2d, crs=meta.get("crs") or "EPSG:4326")
            except Exception:
                pass

        ratio_xy = max(0.55, min(1.8, float(w_3d) / max(1.0, float(h_3d))))
        fig.update_layout(
            title=titulo_3d,
            autosize=True,
            height=640,
            scene=dict(
                aspectmode="manual",
                aspectratio=dict(x=ratio_xy, y=1.0, z=0.22 * exag),
                camera=dict(eye=dict(x=1.45, y=1.45, z=1.15)),
                xaxis=dict(title="", showticklabels=False, autorange="reversed"),
                yaxis=dict(title="", showticklabels=False),
                zaxis=dict(title="Altitud (m)"),
                bgcolor="#f8fafc",
            ),
            margin=dict(l=0, r=10, b=0, t=38),
        )
        st.plotly_chart(fig, use_container_width=True, config={"scrollZoom": True})

        if leyenda_geo_chips:
            chips_html = "".join(
                f"<span style='display:inline-flex;align-items:center;gap:5px;background:#f8fafc;"
                f"border:1px solid #cbd5e1;border-radius:999px;padding:2px 9px;font-size:0.75rem;margin:2px;'>"
                f"<span style='width:10px;height:10px;border-radius:2px;background:{_esc(u['color_hex'])};display:inline-block;border:1px solid #334155;'></span>"
                f"<b>{_esc(u['simbolo'])}</b> · {_esc(u['unidad_lito'][:26])} ({u['pct_area']:.1f}%)</span>"
                for u in leyenda_geo_chips[:14]
            )
            st.markdown(
                f"<div style='padding:8px 10px;background:#ffffff;border:1px solid #e2e8f0;border-radius:9px;margin-top:4px;'>"
                f"<div style='font-size:0.76rem;font-weight:700;color:#0f172a;margin-bottom:4px;'>{_esc('⚠️ Amenaza Mov. Masa Drapeada en 3D (calibrada SGC 100K):' if 'Amenaza Mov. Masa' in piel_sel else '🪨 Leyenda Geológica Drapeada en 3D (SGC):')}</div>"
                f"<div style='display:flex;flex-wrap:wrap;'>{chips_html}</div></div>",
                unsafe_allow_html=True,
            )

        del fig, arr_3d
        gc.collect()



# ==============================================================================
# 5. TAB 2 PRO: PENDIENTES REALES (CLASES IGAC / FAO + HECTÁREAS EXACTAS)
# ==============================================================================
def clasificar_pendientes_igac(
    arr_elevacion: np.ndarray,
    meta: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    slope_real, dx_m, dy_m = calcular_pendiente_real_deg(arr_elevacion, meta=meta)
    valid = np.isfinite(slope_real)
    n_val = int(np.count_nonzero(valid))
    if n_val < 10:
        return {"ok": False}

    ha_px = (dx_m * dy_m) / 10000.0
    s_vals = slope_real[valid]
    s_mean = float(np.nanmean(s_vals))
    s_med = float(np.nanmedian(s_vals))
    s_p90 = float(np.nanpercentile(s_vals, 90))
    s_mean_pct = math.tan(math.radians(min(85.0, s_mean))) * 100.0

    filas = []
    for nombre, lo, hi, color_hex, desc in CLASES_PENDIENTE_IGAC:
        cnt = int(np.count_nonzero((s_vals >= lo) & (s_vals < hi)))
        filas.append({
            "Clase_IGAC": nombre,
            "Area_ha": round(cnt * ha_px, 1),
            "Porcentaje": round((cnt / float(n_val)) * 100.0, 1),
            "Equivalencia": desc,
            "Color": color_hex,
        })
    df_p = pd.DataFrame(filas)
    pct_plano_suave = float(df_p.iloc[0]["Porcentaje"] + df_p.iloc[1]["Porcentaje"])
    pct_critico = float(df_p.iloc[4]["Porcentaje"] + df_p.iloc[5]["Porcentaje"])

    return {
        "ok": True,
        "slope_real": slope_real,
        "df_clases": df_p,
        "s_mean_deg": round(s_mean, 1),
        "s_mean_pct": round(s_mean_pct, 1),
        "s_med_deg": round(s_med, 1),
        "s_p90_deg": round(s_p90, 1),
        "pct_plano_suave": round(pct_plano_suave, 1),
        "pct_critico_25": round(pct_critico, 1),
        "area_total_ha": round(n_val * ha_px, 1),
        "pixel_size_m": round(0.5 * (dx_m + dy_m), 1),
    }


def render_tab_pendientes_pro(
    nombre_zona: str,
    arr_elevacion: np.ndarray,
    meta: Dict[str, Any],
    factor: int = 1,
    gdf_zona: Optional[Any] = None,
    transform: Optional[Any] = None,
) -> None:
    """Renderiza `📐 Pendientes` con escala métrica exacta, clases IGAC/FAO y switch de Geología SGC."""
    import plotly.graph_objects as go
    import streamlit as st

    slug = re.sub(r"[^A-Za-z0-9_]", "_", str(nombre_zona or "Territorio")).strip("_")[:28] or "Territorio"
    res = clasificar_pendientes_igac(arr_elevacion, meta=meta)
    if not res.get("ok"):
        st.warning("No se pudieron calcular las pendientes reales sobre este DEM.")
        return

    st.session_state["slope_real_deg"] = res["slope_real"]
    tf_use = transform if transform is not None else (meta.get("transform") if meta else None)

    c_hdr1, c_hdr2 = st.columns([2.4, 1.0])
    c_hdr1.markdown(f'<div class="geo-sec-hdr">📐 Análisis de Pendientes y Clasificación IGAC/FAO — {_esc(nombre_zona)}</div>', unsafe_allow_html=True)
    ver_geo_pend = c_hdr2.toggle("🪨 Superponer Geología SGC", value=False, key=f"toggle_geo_pend_{slug}")
    st.caption(f"Cálculo topográfico con resolución métrica calibrada ({res['pixel_size_m']:.0f} m/px · área total {res['area_total_ha']:,.0f} ha).")

    k1, k2, k3, k4 = st.columns(4)
    k1.metric("📐 Pendiente Media", f"{res['s_mean_deg']:.1f}°", f"{res['s_mean_pct']:.1f}% · Mediana {res['s_med_deg']:.1f}°")
    k2.metric("⛰️ Percentil 90 (P90)", f"{res['s_p90_deg']:.1f}°", "Laderas de mayor gradiente")
    k3.metric("🟢 Terreno Plano / Suave (<7°)", f"{res['pct_plano_suave']:.1f}%", "Terrazas, valles y altiplanos")
    k4.metric("🔴 Ladera Escarpada (>25°)", f"{res['pct_critico_25']:.1f}%", "Vocación forestal protectora")

    if res["s_mean_deg"] >= 20.0:
        diag = f"Territorio fuertemente quebrado a escarpado (pendiente media <b>{res['s_mean_deg']:.1f}° / {res['s_mean_pct']:.1f}%</b>) con <b>{res['pct_critico_25']:.1f}%</b> de su área sobre 25°: prioritario para restauración protectora y control de erosión."
    elif res["s_mean_deg"] >= 10.0:
        diag = f"Relieve andino de transición (pendiente media <b>{res['s_mean_deg']:.1f}° / {res['s_mean_pct']:.1f}%</b>), combinando <b>{res['pct_plano_suave']:.1f}%</b> de zonas planas/suaves con <b>{res['pct_critico_25']:.1f}%</b> de vertientes escarpadas (>25°)."
    else:
        diag = f"Territorio predominantemente suave a plano (pendiente media <b>{res['s_mean_deg']:.1f}° / {res['s_mean_pct']:.1f}%</b>) con <b>{res['pct_plano_suave']:.1f}%</b> por debajo de 7°: propicio para regulación hídrica y atención a encharcamiento/TWI."
    st.markdown(f'<div class="geo-banner-diag"><b>Diagnóstico Topográfico:</b> {diag}</div>', unsafe_allow_html=True)

    gdf_geo_p = None
    if ver_geo_pend and gdf_zona is not None and not gdf_zona.empty:
        with st.spinner("🪨 Cargando contactos geológicos SGC..."):
            gdf_geo_p, _ = _obtener_geologia_en_sesion(gdf_zona, nombre_zona)

    col_p1, col_p2 = st.columns([1.3, 1.0])
    with col_p1:
        s_vis = res["slope_real"][::factor, ::factor]
        fig_s = go.Figure(
            go.Heatmap(
                z=s_vis[::-1, :],
                zmin=0,
                zmax=min(55.0, max(30.0, float(res["s_p90_deg"]) * 1.3)),
                colorscale="Turbo",
                colorbar=dict(title="Pendiente (°)", len=0.82, thickness=14),
                hovertemplate="Pendiente: %{z:.1f}°<extra></extra>",
            )
        )
        if gdf_geo_p is not None and not gdf_geo_p.empty and tf_use is not None:
            cx, cy = _extraer_lineas_contacto_px(gdf_geo_p, tf_use, arr_elevacion.shape, step=factor)
            if cx:
                fig_s.add_trace(go.Scatter(
                    x=cx, y=cy, mode="lines",
                    line=dict(color="rgba(255,255,255,0.92)", width=1.6),
                    name="Contactos Geología SGC",
                    hoverinfo="skip",
                ))
        fig_s.update_layout(
            title=f"Mapa de Pendientes Reales (°){' + Contactos Geología SGC' if (gdf_geo_p is not None and not gdf_geo_p.empty) else ''} — {nombre_zona}",
            xaxis=dict(visible=False),
            yaxis=dict(visible=False, scaleanchor="x", scaleratio=1),
            height=450,
            margin=dict(l=6, r=6, t=38, b=6),
        )
        st.plotly_chart(fig_s, use_container_width=True, config={"scrollZoom": True})

    with col_p2:
        df_p = res["df_clases"]
        fig_b = go.Figure(
            go.Bar(
                x=df_p["Porcentaje"],
                y=df_p["Clase_IGAC"],
                orientation="h",
                marker_color=df_p["Color"],
                text=[f"{p:.1f}% ({a:,.0f} ha)" for p, a in zip(df_p["Porcentaje"], df_p["Area_ha"])],
                textposition="auto",
            )
        )
        fig_b.update_layout(
            title="Distribución por Clases IGAC / FAO (% y ha)",
            xaxis=dict(title="% del territorio", range=[0, max(35.0, float(df_p["Porcentaje"].max()) * 1.28)]),
            yaxis=dict(autorange="reversed"),
            height=240,
            margin=dict(l=6, r=10, t=36, b=24),
        )
        st.plotly_chart(fig_b, use_container_width=True)
        st.dataframe(
            df_p[["Clase_IGAC", "Area_ha", "Porcentaje", "Equivalencia"]],
            width="stretch",
            hide_index=True,
        )

    if gdf_geo_p is not None and not gdf_geo_p.empty and tf_use is not None:
        from modules.geomorfologia_geologia_engine import calcular_matriz_morfolitologica

        res_ml = calcular_matriz_morfolitologica(gdf_geo_p, arr_elevacion, tf_use, meta)
        if res_ml.get("ok"):
            df_ml = res_ml["df"].sort_values("Pendiente_Media_deg", ascending=False)
            st.markdown('<div class="geo-sec-hdr">🪨 Cruce Pendiente × Litología SGC (¿Qué rocas sostienen los escarpes?)</div>', unsafe_allow_html=True)
            st.dataframe(
                df_ml[["Simbolo", "Unidad_Geologica", "Grupo_Roca", "Area_ha", "Pendiente_Media_deg", "Escarpe_gt25_pct", "Planicie_pct", "Competencia"]],
                width="stretch",
                hide_index=True,
            )



# ==============================================================================
# 6. TAB 3 PRO: HIPSOMETRÍA CUANTITATIVA + PISOS TÉRMICOS CALDAS-LANG
# ==============================================================================
def _clasificar_estadio_hipsometrico(hi: float) -> Tuple[str, str]:
    if hi > 0.60:
        return "Cuenca Joven (Inequilibrio / Incisión)", "#dc2626"
    if hi >= 0.35:
        return "Cuenca Madura (Equilibrio Dinámico)", "#0d9488"
    return "Cuenca Senil (Monadnock / Penillanura)", "#0284c7"


def _formatear_termino_latex(coef: float, potencia: int, primero: bool = False) -> str:
    if not np.isfinite(coef) or abs(coef) == 0.0:
        return ""
    signo = ("-" if coef < 0 else "") if primero else (" - " if coef < 0 else " + ")
    val = abs(coef)
    exp = int(math.floor(math.log10(val)))
    mant = val / (10.0 ** exp)
    if -2 <= exp <= 3:
        num_str = f"{val:.3f}"
    else:
        num_str = f"{mant:.3f} \\times 10^{{{exp}}}"
    if potencia == 0:
        return f"{signo}{num_str}"
    if potencia == 1:
        return f"{signo}{num_str}\\,h"
    return f"{signo}{num_str}\\,h^{potencia}"


def construir_ecuacion_hipsometrica_latex(z_poly: np.ndarray) -> str:
    partes = [
        _formatear_termino_latex(float(z_poly[0]), 3, primero=True),
        _formatear_termino_latex(float(z_poly[1]), 2, primero=False),
        _formatear_termino_latex(float(z_poly[2]), 1, primero=False),
        _formatear_termino_latex(float(z_poly[3]), 0, primero=False),
    ]
    cuerpo = "".join(p for p in partes if p) or "0"
    return f"A(h) = {cuerpo}"


def calcular_hipsometria_y_pisos_termicos(
    elevs_valid: np.ndarray,
    arr_shape: Tuple[int, int],
    meta: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    ev = np.asarray(elevs_valid, dtype=np.float64)
    ev = ev[np.isfinite(ev)]
    if ev.size < 10:
        return {"ok": False}

    elevs_sorted = np.sort(ev)[::-1]
    n_tot = int(elevs_sorted.size)
    min_el = float(elevs_sorted[-1])
    max_el = float(elevs_sorted[0])
    mean_el = float(np.mean(elevs_sorted))
    h50 = float(np.median(elevs_sorted))
    h25 = float(np.percentile(elevs_sorted, 75))
    h75 = float(np.percentile(elevs_sorted, 25))
    rango = max(1e-6, max_el - min_el)

    x_pct = np.linspace(0.0, 100.0, n_tot)
    idx = np.linspace(0, n_tot - 1, min(500, n_tot), dtype=int)
    x_s = x_pct[idx]
    y_s = elevs_sorted[idx]
    a_rel = x_s / 100.0
    h_rel = (y_s - min_el) / rango

    hi_trap = float(np.trapz(h_rel, a_rel)) if hasattr(np, "trapz") else float(np.trapezoid(h_rel, a_rel))
    estadio, col_est = _clasificar_estadio_hipsometrico(hi_trap)

    z_poly = np.polyfit(y_s, x_s, 3)
    p_func = np.poly1d(z_poly)
    y_pred = p_func(y_s)
    ss_res = float(np.sum((x_s - y_pred) ** 2))
    ss_tot = float(np.sum((x_s - np.mean(x_s)) ** 2)) + 1e-9
    r2 = 1.0 - (ss_res / ss_tot)

    dx_m, dy_m = _estimar_tamano_pixel_xy_m(meta, arr_shape)
    ha_px = (dx_m * dy_m) / 10000.0
    filas_pisos: List[Dict[str, Any]] = []
    for nombre, z0, z1, col_p, temp_txt in PISOS_CALDAS:
        cnt = int(np.count_nonzero((ev >= z0) & (ev < z1)))
        if cnt == 0:
            continue
        filas_pisos.append({
            "Piso_Termico": nombre,
            "Temperatura_Ref": temp_txt,
            "Area_ha": round(cnt * ha_px, 1),
            "Porcentaje": round((cnt / float(n_tot)) * 100.0, 1),
            "Color": col_p,
        })
    df_pisos = pd.DataFrame(filas_pisos)

    return {
        "ok": True,
        "x_pct": x_s,
        "elevs_s": y_s,
        "a_rel": a_rel,
        "h_rel": h_rel,
        "hi": round(hi_trap, 4),
        "estadio": estadio,
        "color_estadio": col_est,
        "min_el": min_el,
        "max_el": max_el,
        "mean_el": mean_el,
        "h50": h50,
        "h25": h25,
        "h75": h75,
        "z_poly": z_poly,
        "r2": round(r2, 4),
        "latex_eq": construir_ecuacion_hipsometrica_latex(z_poly),
        "df_pisos": df_pisos,
        "area_total_ha": round(n_tot * ha_px, 1),
    }


def render_tab_hipsometria_pro(
    nombre_zona: str,
    nivel_jerarquico: str,
    elevs_valid: np.ndarray,
    arr_elevacion: np.ndarray,
    meta: Optional[Dict[str, Any]] = None,
    get_engine_fn: Optional[Any] = None,
) -> None:
    import plotly.graph_objects as go
    import streamlit as st

    res = calcular_hipsometria_y_pisos_termicos(elevs_valid, arr_elevacion.shape, meta=meta)
    if not res.get("ok"):
        st.warning("No hay suficientes píxeles válidos de elevación para el análisis hipsométrico.")
        return

    slug = re.sub(r"[^A-Za-z0-9_]", "_", str(nombre_zona or "Territorio")).strip("_")[:28] or "Territorio"

    st.markdown(f'<div class="geo-sec-hdr">📈 Análisis Hipsométrico y Pisos Térmicos — {_esc(nombre_zona)}</div>', unsafe_allow_html=True)
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("🧬 Integral Hipsométrica (HI)", f"{res['hi']:.3f}", res["estadio"].split("(")[0].strip())
    c2.metric("⛰️ Altitud Mediana (H50)", f"{res['h50']:,.0f} m", f"Q25–Q75: {res['h75']:,.0f}–{res['h25']:,.0f} m")
    c3.metric("🌡️ Pisos Térmicos Activos", f"{len(res['df_pisos'])}", f"Área DEM: {res['area_total_ha']:,.0f} ha")
    c4.metric("📈 Ajuste Polinómico R²", f"{res['r2']:.4f}", "Grado 3 · A(h)")

    st.markdown(
        f"""
        <div class="geo-banner-diag" style="border-left-color:{res['color_estadio']};">
          <b>Diagnóstico Evolutivo (Strahler, 1952):</b> Con una integral <b>HI = {res['hi']:.3f}</b>,
          <b>{_esc(nombre_zona)}</b> clasifica como <b>{_esc(res['estadio'])}</b>.
          La mitad de su superficie se ubica por encima de los <b>{res['h50']:,.0f} msnm</b>
          (rango total: {res['min_el']:,.0f} – {res['max_el']:,.0f} msnm).
        </div>
        """,
        unsafe_allow_html=True,
    )

    col_h1, col_h2 = st.columns(2)
    with col_h1:
        fig_hyp = go.Figure()
        for nom_p, z0, z1, col_p, _ in PISOS_CALDAS:
            lo = max(res["min_el"], z0)
            hi_b = min(res["max_el"], z1)
            if hi_b > lo + 20:
                fig_hyp.add_hrect(
                    y0=lo, y1=hi_b, fillcolor=col_p, opacity=0.08, line_width=0,
                    annotation_text=nom_p.split("(")[0].strip(),
                    annotation_position="top right", annotation_font_size=10,
                )
        fig_hyp.add_trace(go.Scatter(
            x=res["x_pct"], y=res["elevs_s"], fill="tozeroy",
            fillcolor="rgba(14, 116, 144, 0.22)", line=dict(color="#0e7490", width=2.8),
            name="Curva Real",
            hovertemplate="Área acumulada: %{x:.1f}%<br>Altitud: %{y:,.0f} m<extra></extra>",
        ))
        fig_hyp.add_hline(y=res["h50"], line_dash="dot", line_color="#475569", annotation_text=f"H50={res['h50']:,.0f}m")
        fig_hyp.update_layout(
            title="Curva Hipsométrica Absoluta y Pisos Térmicos",
            xaxis_title="% Área Acumulada por Encima de la Cota",
            yaxis_title="Altitud (msnm)",
            height=410, margin=dict(l=10, r=10, t=42, b=30),
        )
        st.plotly_chart(fig_hyp, use_container_width=True, config={"scrollZoom": True})

    with col_h2:
        fig_ad = go.Figure()
        a_ref = np.linspace(0.0, 1.0, 100)
        fig_ad.add_trace(go.Scatter(x=a_ref, y=1.0 - a_ref**2, name="Ref. Joven (HI≈0.67)", line=dict(color="#fca5a5", dash="dot", width=1.4)))
        fig_ad.add_trace(go.Scatter(x=[0, 1], y=[1, 0], name="Equilibrio Lineal (HI=0.50)", line=dict(color="#64748b", dash="dash", width=1.5)))
        fig_ad.add_trace(go.Scatter(x=a_ref, y=(1.0 - a_ref) ** 2, name="Ref. Senil (HI≈0.33)", line=dict(color="#93c5fd", dash="dot", width=1.4)))
        fig_ad.add_trace(go.Scatter(
            x=res["a_rel"], y=res["h_rel"],
            name=f"{nombre_zona} (HI={res['hi']:.3f})",
            fill="tozeroy", fillcolor="rgba(220, 38, 38, 0.12)",
            line=dict(color=res["color_estadio"], width=3.2),
            hovertemplate="a/A: %{x:.2f}<br>h/H: %{y:.2f}<extra></extra>",
        ))
        fig_ad.update_layout(
            title=f"Curva Adimensional — Ciclo de Erosión (HI = {res['hi']:.3f})",
            xaxis_title="Área Relativa (a/A)",
            yaxis_title="Altura Relativa (h/H)",
            legend=dict(orientation="h", yanchor="bottom", y=-0.26, x=0),
            height=410, margin=dict(l=10, r=10, t=42, b=55),
        )
        st.plotly_chart(fig_ad, use_container_width=True, config={"scrollZoom": True})

    if not res["df_pisos"].empty:
        st.markdown('<div class="geo-sec-hdr">🌡️ Distribución por Pisos Térmicos (Caldas-Lang)</div>', unsafe_allow_html=True)
        cp1, cp2 = st.columns([1.3, 1.0])
        with cp1:
            df_p = res["df_pisos"]
            fig_p = go.Figure(go.Bar(
                x=df_p["Porcentaje"], y=df_p["Piso_Termico"], orientation="h",
                marker_color=df_p["Color"],
                text=[f"{p:.1f}% ({a:,.0f} ha)" for p, a in zip(df_p["Porcentaje"], df_p["Area_ha"])],
                textposition="auto",
            ))
            fig_p.update_layout(
                xaxis=dict(title="% del territorio", range=[0, max(35.0, float(df_p["Porcentaje"].max()) * 1.25)]),
                yaxis=dict(autorange="reversed"),
                height=215, margin=dict(l=6, r=10, t=12, b=24),
            )
            st.plotly_chart(fig_p, use_container_width=True)
        with cp2:
            st.dataframe(
                res["df_pisos"][["Piso_Termico", "Temperatura_Ref", "Area_ha", "Porcentaje"]],
                width="stretch", hide_index=True,
            )

    st.markdown('<div class="geo-sec-hdr">🧮 Ecuación Hipsométrica A(h) y Forja SQL (Matriz Maestra)</div>', unsafe_allow_html=True)
    ce1, ce2 = st.columns([2.2, 1.2])
    with ce1:
        st.latex(res["latex_eq"])
    with ce2:
        h_query = st.slider(
            "Consultar % de área por encima de cota (msnm):",
            min_value=int(math.floor(res["min_el"])),
            max_value=int(math.ceil(res["max_el"])),
            value=int(round(res["h50"])),
            key=f"hipso_q_{slug}",
        )
        pct_encima = float(np.mean(elevs_valid >= h_query) * 100.0)
        ha_encima = (pct_encima / 100.0) * res["area_total_ha"]
        st.caption(f"Por encima de **{h_query:,} msnm**: **{pct_encima:.1f}%** (~**{ha_encima:,.0f} ha**)")

    st.info("Guarda esta ecuación polinómica en SQL (`matriz_maestra_hipsometrica`). El módulo de **Calidad y Vertimientos** usa estos coeficientes para estimar caudales por altitud.")
    if st.button("🚀 Inyectar Ecuación a Base de Datos", type="primary", key=f"btn_forja_hipso_{slug}"):
        try:
            from sqlalchemy import text
            from modules.utils import normalizar_texto

            z_poly = res["z_poly"]
            niv_low = str(nivel_jerarquico or "").lower()
            nivel_llave = "MUNICIPAL" if ("municip" in niv_low or "municipio" in str(nombre_zona).lower()) else "CUENCA"
            t_norm = normalizar_texto(nombre_zona).upper().replace(" ", "_")
            llave_u = f"{nivel_llave}_{t_norm}_TOTAL"

            df_hipso_db = pd.DataFrame([{
                "LLAVE_UNIVERSAL": llave_u,
                "Territorio": nombre_zona,
                "Nivel": nivel_llave,
                "Coef_C3": float(z_poly[0]),
                "Coef_C2": float(z_poly[1]),
                "Coef_C1": float(z_poly[2]),
                "Coef_C0": float(z_poly[3]),
                "R2_Ajuste": float(res["r2"]),
                "H_Minima": float(res["min_el"]),
                "H_Maxima": float(res["max_el"]),
            }])

            engine_sql = get_engine_fn() if callable(get_engine_fn) else None
            if engine_sql is None:
                from modules.db_manager import get_engine
                engine_sql = get_engine()

            ddl_hip = (
                'CREATE TABLE IF NOT EXISTS matriz_maestra_hipsometrica ('
                '"LLAVE_UNIVERSAL" TEXT PRIMARY KEY, "Territorio" TEXT, "Nivel" TEXT, '
                '"Coef_C3" FLOAT, "Coef_C2" FLOAT, "Coef_C1" FLOAT, "Coef_C0" FLOAT, '
                '"R2_Ajuste" FLOAT, "H_Minima" FLOAT, "H_Maxima" FLOAT);'
            )
            with engine_sql.begin() as conn:
                conn.execute(text(ddl_hip))
                conn.execute(text('DELETE FROM matriz_maestra_hipsometrica WHERE "LLAVE_UNIVERSAL" = :ll'), {"ll": llave_u})
                df_hipso_db.to_sql("matriz_maestra_hipsometrica", conn, if_exists="append", index=False)

            st.success(f"✅ Ecuación A(h) para **{nombre_zona}** (`{llave_u}`) guardada en el Gemelo Digital.")
        except Exception as exc_sql:
            st.error(f"🚨 Error inyectando a SQL: {exc_sql}")


# ==============================================================================
# 7. TAB 7 PRO: AMENAZAS CON MAPAS FOLIUM ESTABLES (SIN SUB-TABS OCULTOS NI TIMEOUT)
# ==============================================================================
def _cargar_red_drenaje_rapida_bbox(
    gdf_oficial: Optional[Any],
    engine: Optional[Any] = None,
    gdf_rios_fallback: Optional[Any] = None,
) -> Optional[Any]:
    import geopandas as gpd

    if gdf_rios_fallback is not None and not gdf_rios_fallback.empty:
        try:
            g4326 = gdf_rios_fallback.to_crs(epsg=4326) if (gdf_rios_fallback.crs and gdf_rios_fallback.crs.to_epsg() != 4326) else gdf_rios_fallback.set_crs(epsg=4326, allow_override=True)
            return g4326
        except Exception:
            pass

    if engine is None or gdf_oficial is None or gdf_oficial.empty:
        return None

    try:
        from sqlalchemy import text

        g4326 = gdf_oficial.to_crs(epsg=4326) if (gdf_oficial.crs and gdf_oficial.crs.to_epsg() != 4326) else gdf_oficial.set_crs(epsg=4326, allow_override=True)
        minx, miny, maxx, maxy = [float(x) for x in g4326.total_bounds]

        with engine.begin() as conn:
            conn.execute(text("SET LOCAL statement_timeout = '5000'"))
            gcol_row = conn.execute(text(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name = 'red_drenaje' "
                "AND (udt_name = 'geometry' OR column_name IN ('geometry', 'geom')) LIMIT 1"
            )).fetchone()
            if not gcol_row:
                return None
            gcol = str(gcol_row[0])
            srid = conn.execute(text(f'SELECT ST_SRID("{gcol}") FROM public.red_drenaje WHERE "{gcol}" IS NOT NULL LIMIT 1')).scalar() or 4326
            env_expr = f"ST_MakeEnvelope({minx}, {miny}, {maxx}, {maxy}, 4326)"
            if int(srid) not in (0, 4326):
                env_expr = f"ST_Transform({env_expr}, {int(srid)})"
            g_out = f'ST_Transform("{gcol}", 4326)' if int(srid) not in (0, 4326) else f'ST_SetSRID("{gcol}", 4326)'
            q = text(
                f'SELECT {g_out} AS geometry FROM public.red_drenaje '
                f'WHERE "{gcol}" && {env_expr} AND ST_Intersects("{gcol}", {env_expr}) LIMIT 500'
            )
            r_gdf = gpd.read_postgis(q, conn, geom_col="geometry")
            if r_gdf is not None and not r_gdf.empty:
                return r_gdf.set_crs(epsg=4326, allow_override=True)
    except Exception:
        return None
    return None


def _construir_y_renderizar_mapa_amenaza(
    mask_binaria: np.ndarray,
    transform: Any,
    meta: Dict[str, Any],
    color_amenaza: str,
    etiqueta_capa: str,
    nombre_zona: str,
    gdf_oficial: Optional[Any],
    gdf_red: Optional[Any],
    puente_7cd: Optional[Dict[str, Any]],
    mostrar_sgc_mm_inicial: bool = False,
    mostrar_geo_sgc_inicial: bool = False,
    height: int = 520,
) -> float:
    import folium
    import geopandas as gpd
    from rasterio import features
    from shapely.geometry import shape
    from modules.fractal_wms_legend import agregar_capas_sgc_wms_a_mapa, agregar_leyenda_dinamica_folium

    g4326 = None
    bounds_fit = None
    if gdf_oficial is not None and not gdf_oficial.empty:
        g4326 = gdf_oficial.to_crs(epsg=4326) if (gdf_oficial.crs and gdf_oficial.crs.to_epsg() != 4326) else gdf_oficial.set_crs(epsg=4326, allow_override=True)
        b = g4326.total_bounds
        c_lat, c_lon = 0.5 * (b[1] + b[3]), 0.5 * (b[0] + b[2])
        bounds_fit = [[float(b[1]), float(b[0])], [float(b[3]), float(b[2])]]
    else:
        c_lat, c_lon = 6.25, -75.56

    m = folium.Map(location=[c_lat, c_lon], zoom_start=12, tiles=None, control_scale=True)
    folium.TileLayer(tiles="OpenStreetMap", name="🗺️ Callejero (OpenStreetMap)", overlay=False, control=True, show=True).add_to(m)
    folium.TileLayer(tiles="https://tile.opentopomap.org/{z}/{x}/{y}.png", attr="© OpenTopoMap", name="⛰️ Topográfico (OpenTopoMap)", overlay=False, control=True, show=False, max_zoom=17).add_to(m)
    folium.TileLayer(tiles="https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}", attr="Esri", name="🛰️ Satélite (Esri)", overlay=False, control=True, show=False).add_to(m)

    secciones_leg: List[Dict[str, Any]] = []

    if g4326 is not None:
        folium.GeoJson(
            g4326[["geometry"]].__geo_interface__,
            name=f"📐 Límite {nombre_zona}",
            style_function=lambda _: {"fillColor": "none", "color": "#16a34a", "weight": 2.4},
        ).add_to(m)
        secciones_leg.append({
            "titulo": "Territorio",
            "match": f"Límite {nombre_zona}",
            "visible_inicial": True,
            "items": [{"color": "#16a34a", "forma": "line", "label": f"Límite {nombre_zona}"}],
        })

    if gdf_red is not None and not gdf_red.empty:
        try:
            r_sim = gdf_red[["geometry"]].copy()
            r_sim["geometry"] = r_sim.geometry.simplify(0.00015)
            folium.GeoJson(
                r_sim.__geo_interface__,
                name="🌊 Red de Drenaje",
                style_function=lambda _: {"color": "#0284c7", "weight": 1.4, "opacity": 0.8},
                show=True,
            ).add_to(m)
            secciones_leg.append({
                "titulo": "Hidrografía",
                "match": "Red de Drenaje",
                "visible_inicial": True,
                "items": [{"color": "#0284c7", "forma": "line", "label": "Red de Drenaje"}],
            })
        except Exception:
            pass

    area_amenaza_ha = 0.0
    try:
        geoms = [shape(g) for g, v in features.shapes(np.ascontiguousarray(mask_binaria, dtype=np.uint8), transform=transform) if v == 1]
        if geoms:
            crs_in = meta.get("crs") or "EPSG:4326"
            gdf_t = gpd.GeoDataFrame({"geometry": geoms}, crs=crs_in).to_crs(epsg=3116)
            gdf_t = gdf_t[gdf_t.geometry.area > 900]
            if not gdf_t.empty:
                area_amenaza_ha = float(gdf_t.geometry.area.sum()) / 10000.0
                gdf_t["geometry"] = gdf_t.geometry.simplify(18)
                gdf_t4326 = gdf_t.to_crs(epsg=4326)
                folium.GeoJson(
                    gdf_t4326[["geometry"]].__geo_interface__,
                    name=etiqueta_capa,
                    style_function=lambda _, col=color_amenaza: {
                        "fillColor": col, "color": col, "weight": 1.2, "fillOpacity": 0.56,
                    },
                    show=True,
                ).add_to(m)
                secciones_leg.append({
                    "titulo": "Zonificación Activa",
                    "match": etiqueta_capa,
                    "visible_inicial": True,
                    "items": [{"color": color_amenaza, "borde": color_amenaza, "forma": "box", "label": f"{etiqueta_capa} ({area_amenaza_ha:,.1f} ha)"}],
                })
    except Exception:
        pass

    import streamlit as st
    from modules.geomorfologia_geologia_engine import (
        agregar_capa_amenaza_mm_sgc_a_mapa,
        construir_leyenda_geologia_local_para_mapa,
    )

    agregar_capas_sgc_wms_a_mapa(m, incluir_mov_masa=False, opacidad_geo=0.58, opacidad_mm=0.60)
    if mostrar_geo_sgc_inicial:
        for ch in m._children.values():
            if "Mapa Geológico Oficial SGC" in getattr(ch, "layer_name", ""):
                ch.show = True

    _sec_mm_am, _ = agregar_capa_amenaza_mm_sgc_a_mapa(
        m, gdf_oficial, nombre_zona, show=mostrar_sgc_mm_inicial, opacidad=0.58,
        arr_elevacion=st.session_state.get('_sihcli_dem_activo'), meta=meta, transform=transform,
    )
    if _sec_mm_am:
        secciones_leg.append(_sec_mm_am)

    _sec_geo_am = construir_leyenda_geologia_local_para_mapa(
        gdf_oficial, nombre_zona, visible_inicial=mostrar_geo_sgc_inicial
    )
    if _sec_geo_am:
        secciones_leg.append(_sec_geo_am)

    try:
        setattr(m, "_sihcli_sgc_legends", [])
    except Exception:
        pass

    f7c = (puente_7cd or {}).get("fase_7c") or {}
    kps = f7c.get("knickpoints") or []
    if kps and (puente_7cd or {}).get("coincide_territorio", True):
        fg_kp = folium.FeatureGroup(name="🔺 Knickpoints Tectónicos (7C)", show=True)
        for kp in kps[:80]:
            folium.CircleMarker(
                location=[float(kp["lat"]), float(kp["lon"])],
                radius=4.5, color="#7f1d1d", fill=True, fill_color="#facc15", fill_opacity=0.9,
                tooltip=f"Knickpoint 7C · k_sn={kp.get('ksn', 0):.1f} · Z={kp.get('elev_m', 0):.0f} m",
            ).add_to(fg_kp)
        fg_kp.add_to(m)
        secciones_leg.append({
            "titulo": "Puente Tectónico 7C",
            "match": "Knickpoints",
            "visible_inicial": True,
            "items": [{"color": "#facc15", "borde": "#7f1d1d", "forma": "circle", "label": f"Knickpoints 7C ({len(kps)})"}],
        })

    if bounds_fit is not None:
        m.fit_bounds(bounds_fit, padding=(18, 18))

    agregar_leyenda_dinamica_folium(m, titulo="Amenazas & SGC", subtitulo="Activa capas SGC arriba a la derecha", secciones=secciones_leg)
    folium.LayerControl(collapsed=False).add_to(m)
    _render_folium_html_seguro(m, height=height, bounds_fit=bounds_fit)
    return area_amenaza_ha


def render_tab_amenazas_pro(
    nombre_zona: str,
    arr_elevacion: np.ndarray,
    slope_deg: Optional[np.ndarray],
    acc: Optional[np.ndarray],
    transform: Any,
    meta: Dict[str, Any],
    gdf_zona_seleccionada: Optional[Any],
    engine: Optional[Any] = None,
) -> None:
    import streamlit as st

    slug = re.sub(r"[^A-Za-z0-9_]", "_", str(nombre_zona or "Territorio")).strip("_")[:28] or "Territorio"
    st.markdown(f'<div class="geo-sec-hdr">🚨 Zonificación Integrada de Amenazas Hidrológicas y Geomorfológicas — {_esc(nombre_zona)}</div>', unsafe_allow_html=True)
    st.caption(
        "Combina energía del flujo (PySheds), llanura aluvial (Manning-TWI), susceptibilidad morfométrica (Pendiente + TRI), "
        "indicadores de `public.matriz_maestra_fractal` y capas oficiales del Servicio Geológico Colombiano (SGC 100K)."
    )

    perfil = consultar_perfil_fractal_unidad(nombre_zona)
    f_mat = perfil.get("fila") or {}
    puente: Dict[str, Any] = {}
    try:
        from modules.fractal_sbn_bridge import cargar_estado_puente_7cd
        puente = cargar_estado_puente_7cd(st.session_state, nombre_territorio_actual=nombre_zona)
    except Exception:
        pass

    slope_real, dx_m, dy_m = calcular_pendiente_real_deg(arr_elevacion, meta=meta)
    px_m = 0.5 * (dx_m + dy_m)
    ha_px = (dx_m * dy_m) / 10000.0
    valid_dem = np.isfinite(arr_elevacion) & (arr_elevacion > -500.0) & (arr_elevacion < 9000.0)
    z_fill = np.where(valid_dem, arr_elevacion, float(np.nanmedian(arr_elevacion[valid_dem])) if valid_dem.any() else 0.0)

    gdf_red = _cargar_red_drenaje_rapida_bbox(
        gdf_zona_seleccionada,
        engine=engine,
        gdf_rios_fallback=st.session_state.get("gdf_rios"),
    )

    # Selector horizontal (renderiza solo el mapa activo -> 3x más rápido y 100% visible siempre)
    modo = st.radio(
        "Seleccione el escenario de amenaza:",
        options=[
            "🔴 Avenida Torrencial (Energía / SPI)",
            "🔵 Inundación Aluvial (Manning-TWI)",
            "⛰️ Movimientos en Masa (SGC 100K + TRI)",
        ],
        horizontal=True,
        label_visibility="collapsed",
        key=f"am_modo_{slug}",
    )
    activar_geo_am = st.toggle("🪨 Activar capa Geología SGC sobre el mapa de amenaza", value=False, key=f"am_geo_sgc_{slug}")

    def _caja_diag(pct: float, ha_afect: float, tipo: str, color: str) -> None:
        nivel = "CRÍTICO" if pct > 5 else ("MODERADO" if pct > 1.2 else "BAJO")
        st.markdown(
            f"""
            <div style="border:1px solid #e2e8f0; border-left:5px solid {color}; padding:11px 14px;
                        background:#f8fafc; border-radius:8px; margin-bottom:10px;">
              <div style="font-weight:800; color:{color}; font-size:0.98rem;">📊 Diagnóstico: {_esc(tipo)}</div>
              <div style="font-size:0.84rem; color:#1e293b; margin-top:4px;">
                <b>Área crítica:</b> {pct:.2f}% del territorio (~<b>{ha_afect:,.1f} ha</b>) &nbsp;·&nbsp;
                <b>Nivel de alerta:</b> <b>{nivel}</b>
              </div>
            </div>
            """,
            unsafe_allow_html=True,
        )

    has_hydro = acc is not None

    if "Avenida Torrencial" in modo:
        if not has_hydro:
            st.warning("⚠️ Calcula la Hidrología en el Tab 4 para habilitar la acumulación D8 de Avenida Torrencial.")
            return
        min_h, min_w = min(slope_real.shape[0], acc.shape[0]), min(slope_real.shape[1], acc.shape[1])
        s_core = slope_real[:min_h, :min_w]
        acc_raw = acc[:min_h, :min_w]
        v_core = valid_dem[:min_h, :min_w]
        a_core_log = np.log1p(np.maximum(0.0, acc_raw))

        c_t1, c_t2 = st.columns([1.0, 2.7])
        with c_t1:
            st.markdown('<div class="geo-panel-card" style="--accent:#dc2626;"><div class="geo-panel-title">⚙️ Parámetros Físicos y Energía</div><div class="geo-panel-desc">Calibra el rango de pendiente y la acumulación crítica D8.</div></div>', unsafe_allow_html=True)
            q_max_aleph = float(st.session_state.get("aleph_q_max_m3s", 0.0) or 0.0)
            s_range = st.slider("Rango de Pendiente Crítica (°)", 0.0, 60.0, (12.0, 45.0), key="s_torrencial")
            if q_max_aleph > 0:
                st.success(f"🧠 **Caudal Pico Sincronizado:** {q_max_aleph:,.1f} m³/s")
                a_sugerido = max(4.0, min(8.5, 8.5 - math.log10(q_max_aleph + 1.0)))
            else:
                st.info("ℹ️ Usando energía teórica base (ejecuta el Aleph en Pág 01 para sincronizar caudal pico).")
                a_sugerido = 5.8

            a_umb = st.slider("Umbral de Energía (Acumulación Log):", 3.5, 9.0, float(round(a_sugerido, 1)), 0.1, key="a_torrencial")
            itmf_v = _safe_float(f_mat.get("indice_torrencialidad_itmf"))
            melton_v = _safe_float(f_mat.get("numero_melton"))
            if not math.isnan(itmf_v):
                st.metric("⚡ I_TMF (Matriz Maestra)", f"{itmf_v:.1f}/100", f"Melton={melton_v:.3f}" if not math.isnan(melton_v) else None)

            if st.button("🚀 Guardar Zona Torrencial (Para Biodiversidad)", width="stretch", key=f"btn_save_torr_{slug}"):
                st.session_state["aleph_twi_umbral"] = a_umb
                st.session_state["aleph_pendiente_max"] = s_range[1]
                st.session_state["aleph_pendiente_min"] = s_range[0]
                st.toast("✅ Zona torrencial guardada para diseño de bosques de protección.", icon="🪨")

        with c_t2:
            mask_t = v_core & (s_core >= s_range[0]) & (s_core <= s_range[1]) & (a_core_log >= a_umb)
            n_v = max(1, int(np.count_nonzero(v_core)))
            n_m = int(np.count_nonzero(mask_t))
            _caja_diag((n_m / float(n_v)) * 100.0, n_m * ha_px, "Avenida Torrencial (Flujo de Detritos)", "#dc2626")
            _construir_y_renderizar_mapa_amenaza(
                mask_t, transform, meta, "#dc2626", "🔴 Susceptibilidad Torrencial",
                nombre_zona, gdf_zona_seleccionada, gdf_red, puente,
                mostrar_geo_sgc_inicial=activar_geo_am,
            )

    elif "Inundación Aluvial" in modo:
        if not has_hydro:
            st.warning("⚠️ Calcula la Hidrología en el Tab 4 para habilitar la acumulación D8 de Inundación TWI.")
            return
        min_h, min_w = min(slope_real.shape[0], acc.shape[0]), min(slope_real.shape[1], acc.shape[1])
        s_core = slope_real[:min_h, :min_w]
        acc_raw = acc[:min_h, :min_w]
        v_core = valid_dem[:min_h, :min_w]

        c_in1, c_in2 = st.columns([1.0, 2.7])
        with c_in1:
            st.markdown('<div class="geo-panel-card" style="--accent:#0284c7;"><div class="geo-panel-title">🌊 Motor Hidráulico (Manning-TWI)</div><div class="geo-panel-desc">Identifica la llanura aluvial y zonas de saturación topográfica.</div></div>', unsafe_allow_html=True)
            q_max_aleph = float(st.session_state.get("aleph_q_max_m3s", 0.0) or 0.0)
            if q_max_aleph > 0:
                st.success(f"🧠 **Caudal Pico Sincronizado:** {q_max_aleph:,.1f} m³/s")
                q_diseno = q_max_aleph
            else:
                st.info("ℹ️ Usando caudal teórico de referencia (50 m³/s).")
                q_diseno = 50.0

            twi_sugerido = max(6.0, min(18.0, 16.0 - math.log1p(q_diseno)))
            twi_val = st.slider("Umbral de Desbordamiento (TWI):", 5.0, 25.0, float(round(twi_sugerido, 1)), 0.5, key="twi_slider")

            s_rad = np.deg2rad(np.where(np.isfinite(s_core), s_core, 1.0))
            tan_s = np.maximum(0.002, np.tan(s_rad))
            twi = np.log((np.maximum(0.0, acc_raw) * px_m + px_m) / tan_s)

            strict = st.checkbox("Restringir a llanuras y valles (< 6°)", value=True, key=f"twi_strict_{slug}")
            twi_mm = _safe_float(f_mat.get("area_critica_inundacion_twi_pct"))
            if not math.isnan(twi_mm):
                st.metric("💧 TWI Crítico (Matriz Maestra)", f"{twi_mm:.1f}%", "Referencia departamental")

            if st.button("🚀 Guardar Zona de Riesgo (Para Corredores Riparios)", width="stretch", key=f"btn_save_twi_{slug}"):
                st.session_state["aleph_twi_umbral"] = twi_val
                st.session_state["aleph_pendiente_max"] = 6 if strict else 90
                st.toast("✅ Zona de inundación guardada en Memoria Global.", icon="🌊")

        with c_in2:
            mask_i = v_core & (twi >= twi_val) & (s_core <= 6.0) if strict else (v_core & (twi >= twi_val))
            n_v = max(1, int(np.count_nonzero(v_core)))
            n_m = int(np.count_nonzero(mask_i))
            _caja_diag((n_m / float(n_v)) * 100.0, n_m * ha_px, f"Inundación Aluvial (Q = {q_diseno:,.1f} m³/s)", "#0284c7")
            _construir_y_renderizar_mapa_amenaza(
                mask_i, transform, meta, "#0284c7", "🔵 Llanura de Inundación TWI",
                nombre_zona, gdf_zona_seleccionada, gdf_red, puente,
                mostrar_geo_sgc_inicial=activar_geo_am,
            )

    else:
        c_m1, c_m2 = st.columns([1.0, 2.7])
        with c_m1:
            st.markdown('<div class="geo-panel-card" style="--accent:#ea580c;"><div class="geo-panel-title">⛰️ Susceptibilidad Morfométrica + SGC 100K</div><div class="geo-panel-desc">Contrasta laderas escarpadas (Pendiente + TRI) con la zonificación oficial del SGC.</div></div>', unsafe_allow_html=True)
            umb_pend = st.slider("Pendiente crítica de ladera (°):", 15.0, 50.0, 28.0, 1.0, key=f"mm_pend_{slug}")
            umb_tri = st.slider("Rugosidad crítica TRI (m):", 10.0, 90.0, 35.0, 2.5, key=f"mm_tri_{slug}")
            st.caption("La capa vectorial oficial **⚠️ Amenaza Mov. Masa 100K SGC** (`CATEGORIA`: Muy Alta → Muy Baja) se activa automáticamente sobre el mapa para contraste directo con la susceptibilidad topográfica.")
            from modules.geomorfologia_geologia_engine import (
                _extraer_distribucion_oficial_sgc_mm,
                cargar_amenaza_mov_masa_sgc_100k,
            )
            _k_mm_v2 = f"sihcli_mm100k_v2_{slug}"
            _gdf_mm_tab = st.session_state.get(_k_mm_v2)
            if _gdf_mm_tab is None and gdf_zona_seleccionada is not None and not gdf_zona_seleccionada.empty:
                try:
                    _gdf_mm_tab, _ = cargar_amenaza_mov_masa_sgc_100k(gdf_zona_seleccionada, nombre_zona)
                    st.session_state[_k_mm_v2] = _gdf_mm_tab
                except Exception:
                    _gdf_mm_tab = None
            _dist_of = _extraer_distribucion_oficial_sgc_mm(_gdf_mm_tab)
            if _dist_of.get("tiene_sum_oficial"):
                st.markdown("**📊 Distribución Oficial SGC 100K (Layer 3 `SUM_*`):**")
                _df_of = pd.DataFrame([
                    {"Nivel": "Muy Alta", "% Oficial SGC": _dist_of["pct_muy_alta"]},
                    {"Nivel": "Alta", "% Oficial SGC": _dist_of["pct_alta"]},
                    {"Nivel": "Media", "% Oficial SGC": _dist_of["pct_media"]},
                    {"Nivel": "Baja", "% Oficial SGC": _dist_of["pct_baja"]},
                ])
                st.dataframe(_df_of, width="stretch", hide_index=True)

        pad = np.pad(z_fill.astype(np.float64), 1, mode="edge")
        sum_sq = np.zeros_like(z_fill, dtype=np.float64)
        for dy_i in (-1, 0, 1):
            for dx_i in (-1, 0, 1):
                if dy_i == 0 and dx_i == 0:
                    continue
                nb = pad[1 + dy_i : 1 + dy_i + z_fill.shape[0], 1 + dx_i : 1 + dx_i + z_fill.shape[1]]
                diff = z_fill - nb
                sum_sq += diff * diff
        tri_full = np.where(valid_dem, np.sqrt(sum_sq / 8.0), np.nan)
        mask_mm = valid_dem & (slope_real >= umb_pend) & (tri_full >= umb_tri)

        with c_m2:
            n_v = max(1, int(np.count_nonzero(valid_dem)))
            n_m = int(np.count_nonzero(mask_mm))
            _caja_diag((n_m / float(n_v)) * 100.0, n_m * ha_px, "Susceptibilidad a Movimientos en Masa (Pendiente + TRI + SGC 100K)", "#d97706")
            _construir_y_renderizar_mapa_amenaza(
                mask_mm, transform, meta, "#ea580c", "🟠 Ladera Crítica (Pend.+TRI)",
                nombre_zona, gdf_zona_seleccionada, gdf_red, puente,
                mostrar_sgc_mm_inicial=True,
                mostrar_geo_sgc_inicial=activar_geo_am,
            )


# ==============================================================================
# 8. REPORTE EJECUTIVO HTML -> PDF A4 Y EXCEL MULTIOJAS
# ==============================================================================
def construir_reporte_geomorfologia_html(
    nombre_territorio: str,
    perfil_fractal: Dict[str, Any],
    puente_7cd: Dict[str, Any],
    res_geoformas: Optional[Dict[str, Any]] = None,
    stats_dem: Optional[Dict[str, Any]] = None,
) -> str:
    f_mat = (perfil_fractal or {}).get("fila") or {}
    pcts = (perfil_fractal or {}).get("percentiles") or {}
    f7c = (puente_7cd or {}).get("fase_7c") or {}
    f7d = (puente_7cd or {}).get("fase_7d") or {}
    st_d = stats_dem or {}
    fecha = datetime.now().strftime("%Y-%m-%d %H:%M")

    def _fmt(v: Any, dec: int = 2, suf: str = "") -> str:
        fv = _safe_float(v)
        return "—" if math.isnan(fv) else f"{fv:,.{dec}f}{suf}"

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
    <div><h2>1. Percentiles frente a Antioquia ({_esc(f_mat.get("nivel_analisis") or "escala")})</h2>{svg_pct}</div>
    <div><h2>2. Distribución de Geoformas TPI (Weiss, 2001)</h2>{svg_gf}</div>
  </div>
  <h2>3. Unidades Geomorfológicas (TPI) y Síntesis Tectónica 7C/7D</h2>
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
    <span>SIHCLI-POTER v4 · Geomorfología Cuantitativa, Fractal y Tectónica</span>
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
# 9. TAB 9 PRO: `🔬 Fractal, Geoformas & SGC` (VISOR SGC ESTABLE)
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
    import plotly.graph_objects as go
    import streamlit as st

    slug = re.sub(r"[^A-Za-z0-9_]", "_", str(nombre_zona or "Territorio")).strip("_")[:28] or "Territorio"
    stats_dem = {
        "min_el": min_el,
        "max_el": max_el,
        "mean_el": mean_el,
        "relieve_m": (float(max_el) - float(min_el)) if (min_el is not None and max_el is not None) else None,
    }

    st.markdown(f'<div class="geo-sec-hdr">🔬 Geomorfología Cuantitativa, Fractal y Geoformas — {_esc(nombre_zona)}</div>', unsafe_allow_html=True)
    st.caption(
        "Conecta el DEM en memoria con `public.matriz_maestra_fractal` (cobertura 100% — 2,736 unidades), "
        "clasificación de geoformas TPI (Weiss) + rugosidad TRI (Riley) con escala métrica exacta, puente 7C/7D y SGC."
    )

    perfil = consultar_perfil_fractal_unidad(nombre_zona)
    if perfil.get("encontrado"):
        f_mat = perfil["fila"]
        pcts = perfil["percentiles"]
        n_pares = int(perfil.get("n_pares", 0))
        niv_lbl = str(f_mat.get("nivel_analisis") or "")

        k1, k2, k3, k4, k5, k6 = st.columns(6)
        k1.metric("📐 D2D Fractal", f"{_safe_float(f_mat.get('d2d_fractal'), 0.0):.4f}" if f_mat.get("d2d_fractal") is not None else "—", f"P{pcts['d2d_fractal']:.0f} vs {niv_lbl}" if "d2d_fractal" in pcts else None)
        k2.metric("📈 Ajuste R²", f"{_safe_float(f_mat.get('r2_fractal'), 0.0):.4f}" if f_mat.get("r2_fractal") is not None else "—", f"Lac. {_safe_float(f_mat.get('lacunaridad'), 0.0):.2f}" if f_mat.get("lacunaridad") is not None else None)
        k3.metric("🌊 Strahler / Rb", f"Ord. {f_mat.get('orden_strahler') or '—'}", f"Rb={_safe_float(f_mat.get('rb_horton'), 0.0):.2f}" if f_mat.get("rb_horton") is not None else None)
        k4.metric("🕸️ Dd (km/km²)", f"{_safe_float(f_mat.get('dd_km_km2'), 0.0):.2f}" if f_mat.get("dd_km_km2") is not None else "—", f"P{pcts['dd_km_km2']:.0f}" if "dd_km_km2" in pcts else None)
        k5.metric("⚡ I_TMF", f"{_safe_float(f_mat.get('indice_torrencialidad_itmf'), 0.0):.1f}/100" if f_mat.get("indice_torrencialidad_itmf") is not None else "—", str(f_mat.get("categoria_torrencialidad") or "")[:18] or None)
        k6.metric("💧 TWI / SPI Crít.", f"{_safe_float(f_mat.get('area_critica_inundacion_twi_pct'), 0.0):.1f}% / {_safe_float(f_mat.get('area_critica_torrencial_spi_pct'), 0.0):.1f}%", f"Melton {_safe_float(f_mat.get('numero_melton'), 0.0):.3f}" if f_mat.get("numero_melton") is not None else None)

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
                x=xs, y=ys, orientation="h", marker_color=cols_b,
                text=[f"P{v:.0f}" for v in xs], textposition="outside",
            ))
            fig_pct.update_layout(
                title=f"Posición Percentil de {f_mat.get('unidad_analisis')} frente a {n_pares:,} pares ({niv_lbl})",
                xaxis=dict(range=[0, 110], title="Percentil en Antioquia (0–100)"),
                yaxis=dict(autorange="reversed"),
                height=260, margin=dict(l=10, r=20, t=36, b=28),
            )
            st.plotly_chart(fig_pct, use_container_width=True)

    st.markdown('<div class="geo-sec-hdr">⛰️ Clasificación Automática de Geoformas (TPI Weiss) y Rugosidad (TRI Riley)</div>', unsafe_allow_html=True)
    c_sl1, c_sl2, c_sl3 = st.columns([1.05, 1.05, 0.9])
    radio_tpi = c_sl1.slider(
        "Escala de vecindad TPI (celdas DEM):", 3, 21, 7, 2, key=f"geo_tpi_rad_{slug}",
        help="Radios pequeños (3–5) resaltan quebradas y micro-terrazas; radios amplios (11–21) resaltan divisorias y grandes valles.",
    )
    umbral_plan = c_sl2.slider(
        "Umbral de pendiente para Planicie / Terraza Aluvial (°):", 3.0, 12.0, 6.0, 0.5, key=f"geo_plan_deg_{slug}",
        help="Estándar Weiss = 6° (~10.5%). En valles andinos, 6°–8° delimita con nitidez el fondo aluvial y terrazas urbanas.",
    )
    ver_geo_tpi = c_sl3.toggle("🪨 Contactos Geología SGC", value=False, key=f"geo_tpi_sgc_{slug}")
    res_gf = calcular_geoformas_tpi_y_tri(
        arr_elevacion, meta=meta, radio_celdas=int(radio_tpi), umbral_planicie_deg=float(umbral_plan),
    )

    diag_html = re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", generar_diagnostico_geomorfologico_texto(perfil, res_gf))
    diag_html = re.sub(r"\*([^*]+)\*", r"<i>\1</i>", diag_html)
    st.markdown(f'<div class="geo-banner-diag">{diag_html}</div>', unsafe_allow_html=True)

    if res_gf.get("ok"):
        df_gf = res_gf["df_geoformas"]
        g1, g2, g3, g4 = st.columns(4)
        g1.metric("Geoforma Dominante", res_gf["geoforma_dominante"], f"{res_gf['geoforma_dominante_pct']:.1f}% · Total {res_gf['area_total_ha']:,.0f} ha")
        g2.metric("TRI Medio (Riley)", f"{res_gf['tri_medio']:.1f} m", res_gf["tri_clase_riley"])
        g3.metric("TRI Percentil 90", f"{res_gf['tri_p90']:.1f} m", f"Máx. {res_gf['tri_max']:.1f} m")
        g4.metric("Resolución real DEM", f"{res_gf['pixel_size_m']:.0f} m/px", f"Ventana {2*radio_tpi+1}×{2*radio_tpi+1}")

        col_m1, col_m2 = st.columns([1.3, 1.0])
        with col_m1:
            geo_vis = np.where(res_gf["geo_cls"] == 0, np.nan, res_gf["geo_cls"].astype(float))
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
                zmin=1, zmax=6, colorscale=colorscale_gf,
                colorbar=dict(
                    title="Geoforma",
                    tickvals=[1.4, 2.2, 3.0, 3.9, 4.7, 5.6],
                    ticktext=["Valle/Cañón", "Lad. Baja", "Planicie/Terr.", "Lad. Media", "Lad. Alta", "Filo/Cresta"],
                ),
                hovertemplate="Clase TPI: %{z:.0f}<extra></extra>",
            ))
            if ver_geo_tpi and gdf_zona is not None and not gdf_zona.empty and meta and meta.get("transform") is not None:
                g_tpi_sgc, _ = _obtener_geologia_en_sesion(gdf_zona, nombre_zona)
                if g_tpi_sgc is not None and not g_tpi_sgc.empty:
                    cx_t, cy_t = _extraer_lineas_contacto_px(g_tpi_sgc, meta["transform"], arr_elevacion.shape, step=int(res_gf["step_diezmado"]) * int(st_v))
                    if cx_t:
                        fig_gf.add_trace(go.Scatter(x=cx_t, y=cy_t, mode="lines", line=dict(color="rgba(15,23,42,0.88)", width=1.6), name="Contactos Geología SGC", hoverinfo="skip"))
            fig_gf.update_layout(
                title="Mapa de Unidades Geomorfológicas (TPI Weiss)",
                xaxis=dict(visible=False),
                yaxis=dict(visible=False, scaleanchor="x", scaleratio=1),
                height=400, margin=dict(l=6, r=6, t=36, b=6),
            )
            st.plotly_chart(fig_gf, use_container_width=True)

        with col_m2:
            fig_bar = go.Figure(go.Bar(
                x=df_gf["Porcentaje"], y=df_gf["Geoforma"], orientation="h",
                marker_color=df_gf["Color"],
                text=[f"{p:.1f}% ({a:,.0f} ha)" for p, a in zip(df_gf["Porcentaje"], df_gf["Area_ha"])],
                textposition="auto",
            ))
            fig_bar.update_layout(
                title="Distribución Superficial (% y ha reales)",
                xaxis=dict(title="% del territorio", range=[0, max(35.0, float(df_gf["Porcentaje"].max()) * 1.28)]),
                yaxis=dict(autorange="reversed"),
                height=225, margin=dict(l=6, r=10, t=34, b=24),
            )
            st.plotly_chart(fig_bar, use_container_width=True)
            st.dataframe(
                df_gf[["Geoforma", "Area_ha", "Porcentaje", "Pendiente_Media_deg", "Elevacion_Media_m"]],
                width="stretch", hide_index=True,
            )

    c_g9a, c_g9b = st.columns([2.4, 1.0])
    c_g9a.markdown('<div class="geo-sec-hdr">🪨 Geología SGC (V2023 · Antioquia · Amenaza Mov. Masa 100K) y Puente Tectónico 7C/7D</div>', unsafe_allow_html=True)
    encender_geo_t9 = c_g9b.toggle("🪨 Encender Geología SGC al cargar", value=True, key=f"geo9_on_{slug}")
    puente: Dict[str, Any] = {}
    try:
        from modules.fractal_sbn_bridge import cargar_estado_puente_7cd, construir_tarjeta_puente_arcoiris_html
        puente = cargar_estado_puente_7cd(st.session_state, nombre_territorio_actual=nombre_zona)
        if puente and (puente.get("fase_7c") or puente.get("fase_7d")):
            st.markdown(construir_tarjeta_puente_arcoiris_html(puente, nombre_territorio=nombre_zona), unsafe_allow_html=True)
        else:
            st.caption("💡 Ejecuta **Fase 7C (Geo-Fractal)** o **Fase 7D (Humedales y Acuíferos)** en `🍃 Biodiversidad` para proyectar *knickpoints* y recarga GWP aquí.")
    except Exception:
        pass

    if gdf_zona is not None and not gdf_zona.empty:
        try:
            import folium
            from modules.fractal_wms_legend import agregar_capas_sgc_wms_a_mapa, agregar_leyenda_dinamica_folium

            g4326 = gdf_zona.to_crs(epsg=4326) if (gdf_zona.crs and gdf_zona.crs.to_epsg() != 4326) else gdf_zona.set_crs(epsg=4326, allow_override=True)
            b = g4326.total_bounds
            m = folium.Map(location=[0.5 * (b[1] + b[3]), 0.5 * (b[0] + b[2])], zoom_start=12, tiles=None, control_scale=True)
            folium.TileLayer(tiles="OpenStreetMap", name="🗺️ Callejero (OpenStreetMap)", overlay=False, control=True, show=False).add_to(m)
            folium.TileLayer(tiles="https://tile.opentopomap.org/{z}/{x}/{y}.png", attr="© OpenTopoMap", name="⛰️ Topográfico (OpenTopoMap)", overlay=False, control=True, show=True, max_zoom=17).add_to(m)
            folium.TileLayer(tiles="https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}", attr="Esri", name="🛰️ Satélite (Esri)", overlay=False, control=True, show=False).add_to(m)

            folium.GeoJson(
                g4326[["geometry"]].__geo_interface__,
                name=f"📐 Límite {nombre_zona}",
                style_function=lambda _: {"fillColor": "#0f766e", "color": "#0f172a", "weight": 2.4, "fillOpacity": 0.06},
            ).add_to(m)
            from modules.geomorfologia_geologia_engine import (
                agregar_capa_amenaza_mm_sgc_a_mapa,
                construir_leyenda_geologia_local_para_mapa,
            )
            agregar_capas_sgc_wms_a_mapa(m, incluir_mov_masa=False, opacidad_geo=0.62, opacidad_mm=0.58)
            if encender_geo_t9:
                for ch in m._children.values():
                    if "Mapa Geológico Oficial SGC" in getattr(ch, "layer_name", ""):
                        ch.show = True
            _sec_mm_t9, _ = agregar_capa_amenaza_mm_sgc_a_mapa(m, gdf_zona, nombre_zona, show=False, opacidad=0.58, arr_elevacion=arr_elevacion, meta=meta, transform=(meta or {}).get('transform'))

            secciones_leg: List[Dict[str, Any]] = [{
                "titulo": "Contexto Geomorfológico",
                "match": f"Límite {nombre_zona}",
                "visible_inicial": True,
                "items": [{"color": "#0f172a", "forma": "line", "label": f"Límite {nombre_zona}"}],
            }]

            f7c = (puente or {}).get("fase_7c") or {}
            kps = f7c.get("knickpoints") or []
            if kps and puente.get("coincide_territorio", True):
                fg_kp = folium.FeatureGroup(name="🔺 Knickpoints Tectónicos / Litológicos (7C)", show=True)
                for kp in kps[:80]:
                    folium.CircleMarker(
                        location=[float(kp["lat"]), float(kp["lon"])],
                        radius=5, color="#7f1d1d", fill=True, fill_color="#ef4444", fill_opacity=0.88,
                        tooltip=f"Knickpoint 7C · k_sn={kp.get('ksn', 0):.1f} · Z={kp.get('elev_m', 0):.0f} m",
                    ).add_to(fg_kp)
                fg_kp.add_to(m)
                secciones_leg.append({
                    "titulo": "Alertas Tectónicas 7C",
                    "match": "Knickpoints",
                    "visible_inicial": True,
                    "items": [{"color": "#ef4444", "borde": "#7f1d1d", "forma": "circle", "label": f"Knickpoints 7C ({len(kps)})"}],
                })

            _sec_geo_t9 = construir_leyenda_geologia_local_para_mapa(gdf_zona, nombre_zona, visible_inicial=encender_geo_t9)
            if _sec_geo_t9:
                secciones_leg.append(_sec_geo_t9)
            if _sec_mm_t9:
                secciones_leg.append(_sec_mm_t9)
            try:
                setattr(m, "_sihcli_sgc_legends", [])
            except Exception:
                pass
            _bf9 = [[float(b[1]), float(b[0])], [float(b[3]), float(b[2])]]
            m.fit_bounds(_bf9, padding=(18, 18))
            agregar_leyenda_dinamica_folium(m, titulo="Geomorfología & SGC", subtitulo="Activa capas SGC y Mov. Masa 100K arriba a la derecha", secciones=secciones_leg)
            folium.LayerControl(collapsed=False).add_to(m)
            _render_folium_html_seguro(m, height=480, bounds_fit=_bf9)
        except Exception as exc_m:
            st.caption(f"Visor geológico SGC no disponible en esta sesión ({exc_m}).")

    st.markdown('<div class="geo-sec-hdr">📥 Exportación Ejecutiva de Geomorfología Cuantitativa</div>', unsafe_allow_html=True)
    e1, e2, e3, e4 = st.columns(4)
    e1.download_button(
        "🖨️ Ficha Geomorfológica (HTML → PDF)",
        data=construir_reporte_geomorfologia_html(nombre_zona, perfil, puente, res_geoformas=res_gf, stats_dem=stats_dem).encode("utf-8"),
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
            e3.download_button("🗺️ Geoformas TPI (.tif)", data=tif_gf, file_name=f"Geoformas_TPI_{slug}.tif", mime="image/tiff", width="stretch", key=f"dl_geo9_tpi_{slug}")
            tri_clean = np.where(np.isfinite(res_gf["tri_arr"]), res_gf["tri_arr"], -9999.0).astype(np.float32)
            tif_tri = _array_a_geotiff_bytes(tri_clean, meta, step=res_gf["step_diezmado"], nodata=-9999.0)
            e4.download_button("⛰️ Rugosidad TRI (.tif)", data=tif_tri, file_name=f"Rugosidad_TRI_{slug}.tif", mime="image/tiff", width="stretch", key=f"dl_geo9_tri_{slug}")
        except Exception:
            e3.caption("GeoTIFF TPI no disponible")
            e4.caption("GeoTIFF TRI no disponible")


# ==============================================================================
# 10. TAB 5 PRO: CENTRO DE DESCARGAS EJECUTIVO (3 TARJETAS CATEGORIZADAS)
# ==============================================================================
def render_tab_descargas_pro(
    nombre_zona: str,
    arr_elevacion: np.ndarray,
    meta: Dict[str, Any],
    elevs_valid: np.ndarray,
    min_el: float,
    max_el: float,
    mean_el: float,
    to_tif_fn: Optional[Any] = None,
) -> None:
    """Centro de Descargas organizado en 3 tarjetas: Rásters GeoTIFF, Vectores GeoJSON y Reportes."""
    import streamlit as st

    slug = re.sub(r"[^A-Za-z0-9_]", "_", str(nombre_zona or "Territorio")).strip("_")[:28] or "Territorio"
    st.markdown(f'<div class="geo-sec-hdr">📥 Centro de Descargas Geomorfológicas — {_esc(nombre_zona)}</div>', unsafe_allow_html=True)
    st.caption("Descarga los rásters calibrados, vectores hidrológicos y reportes ejecutivos generados en esta sesión.")

    slope_real = st.session_state.get("slope_real_deg")
    if slope_real is None:
        slope_real, _, _ = calcular_pendiente_real_deg(arr_elevacion, meta=meta)
    res_gf = calcular_geoformas_tpi_y_tri(arr_elevacion, meta=meta, radio_celdas=7, umbral_planicie_deg=6.0)
    perfil = consultar_perfil_fractal_unidad(nombre_zona)
    puente = {}
    try:
        from modules.fractal_sbn_bridge import cargar_estado_puente_7cd
        puente = cargar_estado_puente_7cd(st.session_state, nombre_territorio_actual=nombre_zona)
    except Exception:
        pass
    stats_dem = {"min_el": min_el, "max_el": max_el, "mean_el": mean_el, "relieve_m": max_el - min_el}

    c_ras, c_vec, c_rep = st.columns(3)

    with c_ras:
        st.markdown(
            '<div class="geo-panel-card" style="--accent:#0f766e;"><div class="geo-panel-title">🗺️ Rásters Georreferenciados (GeoTIFF)</div>'
            '<div class="geo-panel-desc">Capas listas para abrir en QGIS / ArcGIS con georreferenciación del territorio.</div></div>',
            unsafe_allow_html=True,
        )
        dem_bytes = to_tif_fn(arr_elevacion, meta) if callable(to_tif_fn) else _array_a_geotiff_bytes(arr_elevacion.astype(np.float32), meta, nodata=-9999.0)
        st.download_button("🏔️ DEM Recortado (.tif)", data=dem_bytes, file_name=f"DEM_{slug}.tif", mime="image/tiff", width="stretch", key=f"dl5_dem_{slug}")

        slope_clean = np.where(np.isfinite(slope_real), slope_real, -9999.0).astype(np.float32)
        st.download_button("📐 Pendientes Reales en ° (.tif)", data=_array_a_geotiff_bytes(slope_clean, meta, nodata=-9999.0), file_name=f"Pendientes_Deg_{slug}.tif", mime="image/tiff", width="stretch", key=f"dl5_slp_{slug}")

        if res_gf.get("ok"):
            st.download_button("⛰️ Geoformas TPI Weiss (.tif)", data=_array_a_geotiff_bytes(res_gf["geo_cls"], meta, step=res_gf["step_diezmado"], nodata=0), file_name=f"Geoformas_TPI_{slug}.tif", mime="image/tiff", width="stretch", key=f"dl5_tpi_{slug}")
            tri_c = np.where(np.isfinite(res_gf["tri_arr"]), res_gf["tri_arr"], -9999.0).astype(np.float32)
            st.download_button("🪨 Rugosidad TRI Riley (.tif)", data=_array_a_geotiff_bytes(tri_c, meta, step=res_gf["step_diezmado"], nodata=-9999.0), file_name=f"Rugosidad_TRI_{slug}.tif", mime="image/tiff", width="stretch", key=f"dl5_tri_{slug}")

    with c_vec:
        st.markdown(
            '<div class="geo-panel-card" style="--accent:#0284c7;"><div class="geo-panel-title">📐 Vectores Espaciales (GeoJSON)</div>'
            '<div class="geo-panel-desc">Curvas de nivel, red de drenaje Horton-Strahler y cuenca delimitada por punto de cierre.</div></div>',
            unsafe_allow_html=True,
        )
        gdf_cont = st.session_state.get("gdf_contours")
        if gdf_cont is not None and not gdf_cont.empty:
            st.download_button("〰️ Curvas de Nivel (.geojson)", data=gdf_cont.to_json(), file_name=f"Curvas_{slug}.geojson", mime="application/json", width="stretch", key=f"dl5_curv_{slug}")
        else:
            st.caption("〰️ Curvas de Nivel: abre el Tab `🗺️ 3D` con curvas activas para generarlas.")

        gdf_rios = st.session_state.get("gdf_rios")
        if gdf_rios is not None and not gdf_rios.empty:
            st.download_button("🌊 Red de Drenaje Strahler (.geojson)", data=gdf_rios.to_crs("EPSG:4326").to_json(), file_name=f"Red_Drenaje_{slug}.geojson", mime="application/json", width="stretch", key=f"dl5_rios_{slug}")
        else:
            st.caption("🌊 Red de Drenaje: abre el Tab `🌊 Hidrología` para extraer la red.")

        gdf_cdel = st.session_state.get("cuenca_delimitada")
        if gdf_cdel is not None and not gdf_cdel.empty:
            st.download_button("💧 Microcuenca Delimitada (.geojson)", data=gdf_cdel.to_crs("EPSG:4326").to_json(), file_name=f"Microcuenca_{slug}.geojson", mime="application/json", width="stretch", key=f"dl5_cdel_{slug}")
        else:
            st.caption("💧 Microcuenca: delimita un punto de cierre en `💧 Delimitación de Cuencas`.")

        gdf_geo_dl = st.session_state.get(f"sihcli_geo_sgc_{slug}")
        if gdf_geo_dl is not None and not gdf_geo_dl.empty:
            st.download_button("🪨 Unidades Geológicas SGC (.geojson)", data=gdf_geo_dl.to_json(), file_name=f"Geologia_SGC_{slug}.geojson", mime="application/json", width="stretch", key=f"dl5_geo_{slug}")
        else:
            st.caption("🪨 Geología SGC: abre `🪨 Geología Dinámica` o activa Geología en 3D para habilitar su descarga.")

    with c_rep:
        st.markdown(
            '<div class="geo-panel-card" style="--accent:#7c3aed;"><div class="geo-panel-title">📑 Reportes Ejecutivos y Tablas</div>'
            '<div class="geo-panel-desc">Ficha lista para imprimir a PDF A4, libro Excel multihojas y series hipsométricas.</div></div>',
            unsafe_allow_html=True,
        )
        st.download_button(
            "🖨️ Ficha Geomorfológica (HTML → PDF)",
            data=construir_reporte_geomorfologia_html(nombre_zona, perfil, puente, res_geoformas=res_gf, stats_dem=stats_dem).encode("utf-8"),
            file_name=f"Ficha_Geomorfologia_Fractal_{slug}.html",
            mime="text/html",
            type="primary",
            width="stretch",
            key=f"dl5_html_{slug}",
        )
        st.download_button(
            "📊 Libro Geomorfológico (.xlsx)",
            data=exportar_geomorfologia_excel_bytes(perfil, puente, res_geoformas=res_gf),
            file_name=f"Geomorfologia_Fractal_{slug}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            width="stretch",
            key=f"dl5_xlsx_{slug}",
        )
        if elevs_valid is not None and len(elevs_valid) > 10:
            ev_s = np.sort(elevs_valid)[::-1]
            idx_h = np.linspace(0, len(ev_s) - 1, min(200, len(ev_s)), dtype=int)
            df_hcsv = pd.DataFrame({
                "Porcentaje_Area_Acumulada": np.round(np.linspace(0, 100, len(ev_s))[idx_h], 2),
                "Altitud_msnm": np.round(ev_s[idx_h], 2),
            })
            st.download_button("📈 Curva Hipsométrica (.csv)", data=df_hcsv.to_csv(index=False).encode("utf-8"), file_name=f"Curva_Hipsometrica_{slug}.csv", mime="text/csv", width="stretch", key=f"dl5_hip_{slug}")

        df_idx = st.session_state.get("df_indices")
        if df_idx is not None and isinstance(df_idx, pd.DataFrame) and not df_idx.empty:
            st.download_button("📐 Índices Morfométricos (.csv)", data=df_idx.to_csv(index=False).encode("utf-8"), file_name=f"Indices_Morfometricos_{slug}.csv", mime="text/csv", width="stretch", key=f"dl5_idx_{slug}")

# ==============================================================================
# 11. TAB 6 PRO: ÍNDICES MORFOMÉTRICOS, HORTON-STRAHLER, Tc (4 MÉTODOS) Y Q PICO
# ==============================================================================
def _calcular_tiempos_concentracion(
    area_km2: float,
    longitud_axial_km: float,
    desnivel_m: float,
    h_media_rel_m: float,
) -> Dict[str, float]:
    """Calcula 4 tiempos de concentración estándar en minutos (Kirpich, California, Giandotti, Témez)."""
    L_m = max(10.0, float(longitud_axial_km) * 1000.0)
    L_km = max(0.01, float(longitud_axial_km))
    H_m = max(0.1, float(desnivel_m))
    S_mm = H_m / L_m

    tc_kirpich_min = 0.01947 * (L_m ** 0.77) * (S_mm ** -0.385)
    tc_calif_min = 0.87 * ((L_km ** 3) / H_m) ** 0.385 * 60.0
    # Giandotti (1934) — excelente en cuencas andinas de montaña
    h_med_g = max(1.0, float(h_media_rel_m))
    tc_giandotti_min = ((4.0 * math.sqrt(max(0.01, area_km2)) + 1.5 * L_km) / (0.8 * math.sqrt(h_med_g))) * 60.0
    # Témez (1978) — estándar en hidrología aplicada iberoamericana / Colombia
    tc_temez_min = 0.3 * ((L_km / (S_mm ** 0.25)) ** 0.76) * 60.0

    vals = [tc_kirpich_min, tc_calif_min, tc_giandotti_min, tc_temez_min]
    return {
        "kirpich_min": round(float(tc_kirpich_min), 1),
        "california_min": round(float(tc_calif_min), 1),
        "giandotti_min": round(float(tc_giandotti_min), 1),
        "temez_min": round(float(tc_temez_min), 1),
        "mediana_min": round(float(np.median(vals)), 1),
    }


def render_tab_indices_morfometricos_pro(
    nombre_zona: str,
    gdf_zona: Any,
    arr_elevacion: np.ndarray,
    meta: Dict[str, Any],
    min_el: float,
    max_el: float,
    mean_el: float,
    land_cover_mod: Optional[Any] = None,
    land_cover_path: Optional[str] = None,
) -> None:
    """
    Panel Ejecutivo `📊 Índices Morfo-métricos` (v5.3):
      - Cinta de 6 KPIs con semáforos interpretativos (Área/Perímetro, Gravelius Kc,
        Factor Forma Kf, Elongación Re / Melton, Densidad Dd, Pendiente Real).
      - Cruce instantáneo con `public.matriz_maestra_fractal` (D2D, R², I_TMF, percentiles).
      - Leyes de Horton–Strahler (regresión log10 Nu vs. Orden + longitud acumulada).
      - Comparador visual de 4 fórmulas de Tiempo de Concentración (Kirpich, California,
        Giandotti, Témez) + Consenso.
      - Motor Racional Integrado con curva IDF de sensibilidad Q vs. escenario de cobertura.
      - Preserva intactas las claves de sesión (`df_indices`, `sihcli_contexto_geomorfo`,
        `geomorfo_q_pico_racional`, `aleph_q_max_m3s`).
    """
    import plotly.graph_objects as go
    import streamlit as st

    slug = re.sub(r"[^A-Za-z0-9_]", "_", str(nombre_zona or "Territorio")).strip("_")[:28] or "Territorio"
    st.markdown(
        f'<div class="geo-sec-hdr">📊 Índices Morfométricos, Leyes de Horton y Caudal Pico de Diseño — {_esc(nombre_zona)}</div>',
        unsafe_allow_html=True,
    )
    st.caption(
        "Caracterización cuantitativa de la forma, disección fluvial, respuesta torrencial y tiempos de concentración, "
        "contrastada con la firma oficial de `public.matriz_maestra_fractal`."
    )

    if gdf_zona is None or gdf_zona.empty:
        st.warning("Selecciona un territorio válido en *El Aleph* para calcular sus índices morfométricos.")
        return

    # 1) Cálculos morfométricos exactos en EPSG:3116
    gdf_m = gdf_zona.to_crs("EPSG:3116")
    geom = gdf_m.geometry.union_all() if hasattr(gdf_m.geometry, "union_all") else gdf_m.geometry.unary_union
    area_km2 = max(1e-4, float(geom.area) / 1e6)
    perimetro_km = max(1e-3, float(geom.length) / 1000.0)
    b = geom.bounds
    longitud_axial_km = max(0.05, max(b[2] - b[0], b[3] - b[1]) / 1000.0)

    kc = 0.282 * perimetro_km / math.sqrt(area_km2)
    kf = area_km2 / (longitud_axial_km ** 2)
    re_elong = (2.0 * math.sqrt(area_km2 / math.pi)) / longitud_axial_km
    desnivel_m = max(0.0, float(max_el) - float(min_el))
    melton = (desnivel_m / 1000.0) / math.sqrt(area_km2)
    pend_cauce_pct = (desnivel_m / (longitud_axial_km * 1000.0)) * 100.0
    hi_val = (float(mean_el) - float(min_el)) / max(1e-6, desnivel_m) if desnivel_m > 0 else 0.5

    # Pendiente media real (corregida métricamente)
    slope_real = st.session_state.get("slope_real_deg")
    if slope_real is None or slope_real.shape != arr_elevacion.shape:
        slope_real, _, _ = calcular_pendiente_real_deg(arr_elevacion, meta=meta)
    slope_mean_deg = float(np.nanmean(slope_real)) if np.isfinite(slope_real).any() else 0.0

    # Densidad de drenaje (PySheds local o respaldo Matriz Maestra)
    perfil = consultar_perfil_fractal_unidad(nombre_zona)
    f_mat = perfil.get("fila") or {}
    pcts = perfil.get("percentiles") or {}

    gdf_rios = st.session_state.get("gdf_rios")
    if gdf_rios is not None and not gdf_rios.empty and "longitud_km" in gdf_rios.columns:
        long_rios_km = float(gdf_rios["longitud_km"].sum())
        dd_val = long_rios_km / area_km2
        dd_fuente = "Red PySheds local"
    elif f_mat.get("dd_km_km2") is not None:
        dd_val = float(f_mat["dd_km_km2"])
        long_rios_km = float(f_mat.get("longitud_red_km") or dd_val * area_km2)
        dd_fuente = "Matriz Maestra Fractal"
    else:
        long_rios_km = 0.0
        dd_val = float("nan")
        dd_fuente = "Ejecuta Tab Hidrología"

    # Interpretaciones ejecutivas con colores
    if kc <= 1.25:
        kc_txt, kc_col = "Casi redonda · Pico alto", "#dc2626"
    elif kc <= 1.50:
        kc_txt, kc_col = "Oval-oblonga · Moderada", "#d97706"
    else:
        kc_txt, kc_col = "Alargada · Crecida atenuada", "#0d9488"

    if kf >= 0.65:
        kf_txt, kf_col = "Compacta · Crecida súbita", "#dc2626"
    elif kf >= 0.40:
        kf_txt, kf_col = "Intermedia · Equilibrada", "#d97706"
    else:
        kf_txt, kf_col = "Elongada · Regulación alta", "#0d9488"

    if melton >= 0.50:
        m_txt, m_col = "Torrencial / Flujo detritos", "#dc2626"
    elif melton >= 0.30:
        m_txt, m_col = "Transición torrencial", "#d97706"
    else:
        m_txt, m_col = "Fluvial / Pred. crecidas", "#0d9488"

    escala_h = "Cuenca Grande" if area_km2 >= 500 else ("Mediana" if area_km2 >= 50 else ("Pequeña" if area_km2 >= 5 else "Microcuenca"))
    dd_txt = f"{dd_val:.2f} km/km²" if not math.isnan(dd_val) else "—"

    # 2) Cinta Ejecutiva de 6 KPIs con semáforo
    st.markdown(
        f"""
        <div class="geo-kpi-grid">
          <div class="geo-kpi-card" style="--accent:#0284c7;">
            <div class="geo-kpi-lbl">Área (A) / Perímetro</div>
            <div class="geo-kpi-val">{area_km2:,.1f} km²</div>
            <div class="geo-kpi-sub">P={perimetro_km:,.1f} km · {escala_h}</div>
          </div>
          <div class="geo-kpi-card" style="--accent:{kc_col};">
            <div class="geo-kpi-lbl">Gravelius (Kc)</div>
            <div class="geo-kpi-val">{kc:.3f}</div>
            <div class="geo-kpi-sub" style="color:{kc_col};">{kc_txt}</div>
          </div>
          <div class="geo-kpi-card" style="--accent:{kf_col};">
            <div class="geo-kpi-lbl">Factor Forma (Kf)</div>
            <div class="geo-kpi-val">{kf:.3f}</div>
            <div class="geo-kpi-sub" style="color:{kf_col};">{kf_txt}</div>
          </div>
          <div class="geo-kpi-card" style="--accent:{m_col};">
            <div class="geo-kpi-lbl">Melton (M) / Elong. (Re)</div>
            <div class="geo-kpi-val">{melton:.3f}</div>
            <div class="geo-kpi-sub" style="color:{m_col};">Re={re_elong:.2f} · {m_txt.split('·')[0].strip()}</div>
          </div>
          <div class="geo-kpi-card" style="--accent:#0f766e;">
            <div class="geo-kpi-lbl">Densidad Drenaje (Dd)</div>
            <div class="geo-kpi-val">{dd_txt}</div>
            <div class="geo-kpi-sub">{_esc(dd_fuente)}</div>
          </div>
          <div class="geo-kpi-card" style="--accent:#7c3aed;">
            <div class="geo-kpi-lbl">Pendiente Media Real</div>
            <div class="geo-kpi-val">{slope_mean_deg:.1f}°</div>
            <div class="geo-kpi-sub" style="color:#6d28d9;">Cauce: {pend_cauce_pct:.1f}% · ΔH={desnivel_m:,.0f}m</div>
          </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    st.markdown(
        f"""
        <div class="geo-banner-diag">
          <b>Síntesis Morfométrica:</b> Con <b>Kc = {kc:.2f}</b> (<i>{kc_txt.lower()}</i>), <b>Kf = {kf:.2f}</b> y
          <b>Melton = {melton:.3f}</b> (<i>{m_txt.lower()}</i>), <b>{_esc(nombre_zona)}</b> presenta un gradiente altitudinal de
          <b>{desnivel_m:,.0f} m</b> y una pendiente media real de <b>{slope_mean_deg:.1f}°</b>.
          {f"Su firma en Matriz Maestra reporta <b>D2D = {_safe_float(f_mat.get('d2d_fractal'), 0.0):.4f}</b> (R²={_safe_float(f_mat.get('r2_fractal'), 0.0):.4f}) e índice torrencial <b>I_TMF = {_safe_float(f_mat.get('indice_torrencialidad_itmf'), 0.0):.1f}/100</b>." if f_mat.get("d2d_fractal") is not None else ""}
        </div>
        """,
        unsafe_allow_html=True,
    )

    # 3) Panel de Forma + Tabla Morfométrica y Benchmark Departamental
    c_m1, c_m2 = st.columns([1.15, 1.15])
    with c_m1:
        st.markdown('<div class="geo-sec-hdr">📐 Perfil Normalizado de Forma y Torrencialidad</div>', unsafe_allow_html=True)
        norm_vals = [
            ("Compacidad (Kc/2.2)", min(100.0, kc / 2.2 * 100.0), f"Kc={kc:.3f}", "#0284c7"),
            ("Factor Forma (Kf)", min(100.0, kf * 100.0), f"Kf={kf:.3f}", kf_col),
            ("Elongación (Re)", min(100.0, re_elong * 100.0), f"Re={re_elong:.3f}", "#0f766e"),
            ("Melton (M/0.7)", min(100.0, melton / 0.7 * 100.0), f"M={melton:.3f}", m_col),
            ("Pendiente (/40°)", min(100.0, slope_mean_deg / 40.0 * 100.0), f"{slope_mean_deg:.1f}°", "#7c3aed"),
        ]
        fig_norm = go.Figure(go.Bar(
            x=[v[1] for v in norm_vals],
            y=[v[0] for v in norm_vals],
            orientation="h",
            marker_color=[v[3] for v in norm_vals],
            text=[v[2] for v in norm_vals],
            textposition="outside",
        ))
        fig_norm.update_layout(
            xaxis=dict(range=[0, 122], title="Escala relativa (0–100%)"),
            yaxis=dict(autorange="reversed"),
            height=240, margin=dict(l=6, r=18, t=10, b=26),
        )
        st.plotly_chart(fig_norm, use_container_width=True)

    with c_m2:
        st.markdown('<div class="geo-sec-hdr">📋 Tabla Oficial de Parámetros Morfométricos</div>', unsafe_allow_html=True)
        df_morfo = pd.DataFrame([
            {"Parámetro": "Área (A)", "Valor": round(area_km2, 2), "Unidad": "km²", "Interpretación": escala_h},
            {"Parámetro": "Perímetro (P)", "Valor": round(perimetro_km, 2), "Unidad": "km", "Interpretación": "Contorno territorial"},
            {"Parámetro": "Longitud Axial (L)", "Valor": round(longitud_axial_km, 2), "Unidad": "km", "Interpretación": "Eje principal"},
            {"Parámetro": "Longitud Total Red", "Valor": round(long_rios_km, 2), "Unidad": "km", "Interpretación": dd_fuente},
            {"Parámetro": "Desnivel (ΔH)", "Valor": round(desnivel_m, 1), "Unidad": "m", "Interpretación": f"{min_el:,.0f}–{max_el:,.0f} msnm"},
            {"Parámetro": "Pendiente Media Real", "Valor": round(slope_mean_deg, 2), "Unidad": "°", "Interpretación": "Escala métrica corregida"},
            {"Parámetro": "Pendiente Media Cauce", "Valor": round(pend_cauce_pct, 2), "Unidad": "%", "Interpretación": "ΔH / L_axial"},
            {"Parámetro": "Gravelius (Kc) / Kf / Re", "Valor": round(kc, 3), "Unidad": "adim.", "Interpretación": f"Kf={kf:.2f} · Re={re_elong:.2f}"},
        ])
        st.dataframe(df_morfo, width="stretch", hide_index=True, height=240)
        st.session_state["df_indices"] = df_morfo[["Parámetro", "Valor", "Unidad"]].copy()

    # 4) Leyes de Horton–Strahler (con regresión log10 Nu!)
    df_str = st.session_state.get("geomorfo_strahler_df")
    if df_str is not None and not df_str.empty:
        st.markdown('<div class="geo-sec-hdr">🌊 Leyes de Horton–Strahler (Jerarquía y Estabilidad Fluvial)</div>', unsafe_allow_html=True)
        rb_list = [
            float(df_str["Num_Segmentos"].iloc[i]) / float(df_str["Num_Segmentos"].iloc[i + 1])
            for i in range(len(df_str) - 1)
            if float(df_str["Num_Segmentos"].iloc[i + 1]) > 0
        ]
        rb_mean = sum(rb_list) / len(rb_list) if rb_list else 0.0
        ord_max = int(df_str["Orden_Strahler"].max())
        rb_estado = "Estable (3–5)" if (3.0 <= rb_mean <= 5.0) else ("Alta energía / súbita" if rb_mean > 5.0 else "Controlada / baja")

        cs1, cs2, cs3 = st.columns([1.0, 1.0, 1.0])
        with cs1:
            st.metric("Relación de Bifurcación (Rb)", f"{rb_mean:.2f}", rb_estado)
            st.metric("Orden Máximo Strahler", f"Orden {ord_max}", f"{int(df_str['Num_Segmentos'].sum())} segmentos")
            st.dataframe(df_str.style.format({"Longitud_Km": "{:.2f}"}), width="stretch", hide_index=True, height=150)

        with cs2:
            fig_len = go.Figure(go.Bar(
                x=df_str["Orden_Strahler"],
                y=df_str["Longitud_Km"],
                marker_color="#0284c7",
                text=[f"{v:.1f} km" for v in df_str["Longitud_Km"]],
                textposition="outside",
            ))
            fig_len.update_layout(
                title="Longitud Total por Orden Strahler",
                xaxis=dict(title="Orden", dtick=1),
                yaxis=dict(title="Longitud (km)"),
                height=280, margin=dict(l=8, r=8, t=34, b=28),
            )
            st.plotly_chart(fig_len, use_container_width=True)

        with cs3:
            # Ley de Horton: log10(Nu) vs u
            ord_u = df_str["Orden_Strahler"].to_numpy(dtype=float)
            nu_v = np.maximum(1.0, df_str["Num_Segmentos"].to_numpy(dtype=float))
            log_nu = np.log10(nu_v)
            fig_h = go.Figure()
            fig_h.add_trace(go.Scatter(
                x=ord_u, y=log_nu, mode="markers+lines", name="Observado",
                marker=dict(size=9, color="#0f766e"), line=dict(color="#0f766e", width=2.2),
            ))
            r2_h = float("nan")
            if len(ord_u) >= 2:
                slp_h, int_h = np.polyfit(ord_u, log_nu, 1)
                yh = slp_h * ord_u + int_h
                ss_r = float(np.sum((log_nu - yh) ** 2))
                ss_t = float(np.sum((log_nu - np.mean(log_nu)) ** 2)) + 1e-9
                r2_h = 1.0 - ss_r / ss_t
                fig_h.add_trace(go.Scatter(
                    x=ord_u, y=yh, mode="lines", name=f"Regresión (R²={r2_h:.3f})",
                    line=dict(color="#dc2626", dash="dash", width=1.8),
                ))
            fig_h.update_layout(
                title="Ley de Horton: log₁₀(Nᵤ) vs. Orden",
                xaxis=dict(title="Orden Strahler (u)", dtick=1),
                yaxis=dict(title="log₁₀(Número de Cauces)"),
                legend=dict(orientation="h", y=-0.26, x=0),
                height=280, margin=dict(l=8, r=8, t=34, b=52),
            )
            st.plotly_chart(fig_h, use_container_width=True)
    else:
        st.info("💡 Abre la pestaña **`🌊 Hidrología`** para extraer la red Horton–Strahler local y desbloquear las curvas de regresión de Horton.")

    # 5) Tiempo de Concentración (4 métodos) y Caudal Pico Racional + Curva de Sensibilidad
    st.markdown('<div class="geo-sec-hdr">⏱️ Tiempo de Concentración (4 Métodos) y Caudal Pico de Diseño (Q)</div>', unsafe_allow_html=True)
    h_med_rel = max(5.0, float(mean_el) - float(min_el))
    tcs = _calcular_tiempos_concentracion(area_km2, longitud_axial_km, desnivel_m, h_med_rel)
    tc_kirpich_min = tcs["kirpich_min"]

    col_tc, col_q = st.columns([1.05, 1.25])
    with col_tc:
        df_tc = pd.DataFrame([
            {"Método": "Kirpich", "Minutos": tcs["kirpich_min"], "Horas": round(tcs["kirpich_min"] / 60.0, 2), "Color": "#0284c7"},
            {"Método": "California / USBR", "Minutos": tcs["california_min"], "Horas": round(tcs["california_min"] / 60.0, 2), "Color": "#0f766e"},
            {"Método": "Giandotti (Andino)", "Minutos": tcs["giandotti_min"], "Horas": round(tcs["giandotti_min"] / 60.0, 2), "Color": "#7c3aed"},
            {"Método": "Témez (Colombia)", "Minutos": tcs["temez_min"], "Horas": round(tcs["temez_min"] / 60.0, 2), "Color": "#d97706"},
        ])
        fig_tc = go.Figure(go.Bar(
            x=df_tc["Minutos"], y=df_tc["Método"], orientation="h",
            marker_color=df_tc["Color"],
            text=[f"{m:.0f} min ({h:.2f} h)" for m, h in zip(df_tc["Minutos"], df_tc["Horas"])],
            textposition="auto",
        ))
        fig_tc.add_vline(x=tcs["mediana_min"], line_dash="dot", line_color="#0f172a", annotation_text=f"Consenso: {tcs['mediana_min']:.0f} min")
        fig_tc.update_layout(
            title="Comparativa de Tiempo de Concentración (Tc)",
            xaxis=dict(title="Tiempo de concentración (minutos)", range=[0, max(60.0, float(df_tc["Minutos"].max()) * 1.32)]),
            yaxis=dict(autorange="reversed"),
            height=265, margin=dict(l=8, r=14, t=36, b=28),
        )
        st.plotly_chart(fig_tc, use_container_width=True)
        tc_metodo_sel = st.selectbox(
            "Usar Tc para el cálculo de Intensidad (IDF):",
            options=["Mediana de Consenso (Recomendado)", "Kirpich", "California / USBR", "Giandotti (Andino)", "Témez (Colombia)"],
            index=1,
            key=f"tc_sel_{slug}",
        )
        tc_use_min = {
            "Mediana de Consenso (Recomendado)": tcs["mediana_min"],
            "Kirpich": tcs["kirpich_min"],
            "California / USBR": tcs["california_min"],
            "Giandotti (Andino)": tcs["giandotti_min"],
            "Témez (Colombia)": tcs["temez_min"],
        }[tc_metodo_sel]
        st.metric("⏱️ Tc Activo de Diseño", f"{tc_use_min:.1f} min", f"{tc_use_min/60.0:.2f} horas · {tc_metodo_sel.split('(')[0].strip()}")

    with col_q:
        st.markdown('<div class="geo-panel-card" style="--accent:#0f766e;"><div class="geo-panel-title">⛈️ Caudal Pico Extremo — Método Racional Integrado (IDF Sintética)</div><div class="geo-panel-desc">Sincronizado con coberturas satelitales y tormenta Gumbel (Tr=100 años).</div></div>', unsafe_allow_html=True)
        c_sugerido = 0.50
        detalle_cob = "Sin cálculo de cobertura en caché."
        if land_cover_mod and land_cover_path:
            try:
                stats_cob = land_cover_mod.calcular_estadisticas_zona(gdf_zona, land_cover_path)
                if stats_cob:
                    c_sugerido = float(sum(
                        (0.85 if ("Urbano" in cob or "Industrial" in cob) else 0.60 if "Cultivo" in cob else 0.45 if ("Pasto" in cob or "Herbácea" in cob) else 0.30 if "Bosque" in cob else 1.0 if "Agua" in cob else 0.50) * (pct / 100.0)
                        for cob, pct in stats_cob.items()
                    ))
                    detalle_cob = ", ".join(f"{k} ({v:.0f}%)" for k, v in sorted(stats_cob.items(), key=lambda x: x[1], reverse=True)[:3])
            except Exception:
                pass

        c_runoff = st.slider(
            "Coeficiente de Escorrentía (C):", 0.1, 1.0, float(round(c_sugerido, 2)), 0.05,
            help=f"Sugerido por cobertura: {c_sugerido:.2f} ({detalle_cob})",
            key=f"c_runoff_{slug}",
        )
        ppt_100a_mem = float(st.session_state.get("aleph_ppt_100a", 120.0))
        if "aleph_ppt_100a" in st.session_state:
            st.success(f"🧠 **Gumbel Sincronizado (Tr=100 años):** {ppt_100a_mem:.1f} mm")
        es_mensual = st.checkbox("🔄 Valor mensual (desagregar a 24h)", value=ppt_100a_mem > 300.0, key=f"chk_mes_{slug}")
        if es_mensual:
            f_24h = st.slider("Factor mes → 24h:", 0.1, 0.5, 0.30, 0.05, key=f"f24_{slug}")
            p_sug = ppt_100a_mem * f_24h
        else:
            p_sug = ppt_100a_mem

        p_diseno = st.number_input("Precipitación Extrema 24h (P₂₄) [mm]:", min_value=10.0, value=float(round(p_sug, 1)), step=5.0, key=f"p24_{slug}")
        tc_horas = max(0.05, tc_use_min / 60.0)
        i_rain = (p_diseno / 24.0) * ((24.0 / tc_horas) ** 0.65)
        q_peak = 0.278 * c_runoff * i_rain * area_km2

        st.session_state["geomorfo_q_pico_racional"] = float(q_peak)
        origen_q = "Modelo Racional (Geomorfología)"
        if "aleph_q_max_m3s" not in st.session_state or float(st.session_state["aleph_q_max_m3s"] or 0.0) == 0.0:
            st.session_state["aleph_q_max_m3s"] = float(q_peak)
        else:
            origen_q = "Aleph Distribuido (Pág 01 - Preservado)"

        q1, q2 = st.columns(2)
        q1.metric("⚡ Intensidad IDF (I)", f"{i_rain:.1f} mm/h", f"Tc={tc_horas:.2f} h")
        q2.metric("🌊 Caudal Pico (Q)", f"{q_peak:,.1f} m³/s", origen_q[:28])

        # Escenarios de restauración SbN sobre el caudal pico
        c_sbn = max(0.15, c_runoff - 0.15)
        c_deg = min(0.95, c_runoff + 0.15)
        df_esc = pd.DataFrame([
            {"Escenario": f"Restaurado / Bosque (C={c_sbn:.2f})", "Q_m3s": 0.278 * c_sbn * i_rain * area_km2, "Color": "#0d9488"},
            {"Escenario": f"Actual (C={c_runoff:.2f})", "Q_m3s": q_peak, "Color": "#0284c7"},
            {"Escenario": f"Degradado / Impermeable (C={c_deg:.2f})", "Q_m3s": 0.278 * c_deg * i_rain * area_km2, "Color": "#dc2626"},
        ])
        fig_esc = go.Figure(go.Bar(
            x=df_esc["Escenario"], y=df_esc["Q_m3s"], marker_color=df_esc["Color"],
            text=[f"{v:,.0f} m³/s" for v in df_esc["Q_m3s"]], textposition="outside",
        ))
        fig_esc.update_layout(
            title="Sensibilidad de Q Pico ante Restauración vs. Degradación",
            yaxis=dict(title="Q pico (m³/s)", range=[0, max(10.0, float(df_esc["Q_m3s"].max()) * 1.25)]),
            height=210, margin=dict(l=8, r=8, t=34, b=24),
        )
        st.plotly_chart(fig_esc, use_container_width=True)

    # Guardar contexto geomorfológico global actualizado (corrige el bug de orden de la v1!)
    st.session_state["sihcli_geomorfo_territorio"] = str(nombre_zona)
    st.session_state["sihcli_contexto_geomorfo"] = {
        "territorio": str(nombre_zona),
        "area_km2": float(area_km2),
        "perimetro_km": float(perimetro_km),
        "pendiente_media_deg": float(slope_mean_deg),
        "hi_global": float(hi_val),
        "h_min_m": float(min_el),
        "h_max_m": float(max_el),
        "tc_kirpich_min": float(tc_kirpich_min),
        "q_pico_racional_m3s": float(q_peak),
    }

    st.download_button(
        "📥 Descargar Índices Morfométricos (.csv)",
        data=df_morfo.to_csv(index=False).encode("utf-8"),
        file_name=f"Indices_Morfometricos_{slug}.csv",
        mime="text/csv",
        key=f"dl_idx_pro_{slug}",
    )

# ==============================================================================
# 12. TAB 4 PRO: HIDROLOGÍA, RED HORTON–STRAHLER Y ACUMULACIÓN D8
# ==============================================================================
def _estimar_zoom_mapbox_desde_bounds(bounds_4326: Tuple[float, float, float, float]) -> float:
    """Estima un zoom inicial limpio para Mapbox a partir del ancho/alto del territorio en grados."""
    try:
        span = max(abs(float(bounds_4326[2]) - float(bounds_4326[0])), abs(float(bounds_4326[3]) - float(bounds_4326[1])))
        if span <= 0.02:
            return 13.4
        if span <= 0.06:
            return 12.4
        if span <= 0.14:
            return 11.4
        if span <= 0.30:
            return 10.5
        if span <= 0.70:
            return 9.4
        return 8.2
    except Exception:
        return 10.8


def render_tab_hidrologia_pro(
    nombre_zona: str,
    arr_elevacion: np.ndarray,
    transform: Any,
    meta: Dict[str, Any],
    crs_actual: Any,
    gdf_zona: Optional[Any],
    grid: Optional[Any],
    acc: Optional[Any],
    fdir: Optional[Any],
) -> None:
    """
    Pestaña `🌊 Hidrología` (v5.4 Pro):
      - Identidad visual unificada (cinta KPI de 6 tarjetas, banner diagnóstico, panel
        de control limpio, visor hidro-geológico conmutable sin duplicar mapas, y
        síntesis Horton–Strahler con gráfico y exportación GeoJSON).
      - Preserva intactas las variables de sesión: `gdf_rios`, `geomorfo_strahler_df`,
        `x_pour_calib`, `y_pour_calib` y `fig_mapa_hidro`.
    """
    import geopandas as gpd
    import plotly.express as px
    import plotly.graph_objects as go
    import streamlit as st
    from rasterio import features
    from shapely.geometry import shape

    slug = re.sub(r"[^A-Za-z0-9_]", "_", str(nombre_zona or "Territorio")).strip("_")[:28] or "Territorio"

    c_hdr1, c_hdr2 = st.columns([2.25, 1.15])
    c_hdr1.markdown(
        f'<div class="geo-sec-hdr">🌊 Hidrología: Red de Drenaje Horton–Strahler y Acumulación D8 — {_esc(nombre_zona)}</div>',
        unsafe_allow_html=True,
    )
    ver_geo_hidro = c_hdr2.toggle(
        "🪨 Superponer Geología SGC (Visor Hidro-Geológico)",
        value=False,
        key=f"toggle_hidro_geo_sgc_{slug}",
        help="Reemplaza el mapa base por el visor interactivo Folium con Geología Oficial SGC, fallas y Amenaza Mov. Masa 100K bajo la red de drenaje.",
    )
    st.caption(
        "Extracción topológica de la red hídrica (algoritmo D8 / PySheds), jerarquización de cauces por Leyes de Horton–Strahler, "
        "detección automática del punto de cierre y contraste estructural con la geología SGC."
    )

    if grid is None or acc is None or fdir is None:
        st.info("⏳ El motor hidrológico (PySheds) aún está inicializando para este territorio. Recarga o verifica que PySheds esté activo.")
        return

    # 1) Área territorial + punto clave de salida
    area_km2 = 0.0
    lat_c, lon_c = 6.25, -75.56
    zoom_auto = 11.0
    g4326 = None
    if gdf_zona is not None and not gdf_zona.empty:
        g4326 = gdf_zona.to_crs(epsg=4326) if (gdf_zona.crs and gdf_zona.crs.to_epsg() != 4326) else gdf_zona.set_crs(epsg=4326, allow_override=True)
        b4 = g4326.total_bounds
        lat_c, lon_c = 0.5 * (float(b4[1]) + float(b4[3])), 0.5 * (float(b4[0]) + float(b4[2]))
        zoom_auto = _estimar_zoom_mapbox_desde_bounds(tuple(b4))
        try:
            area_km2 = float(gdf_zona.to_crs("EPSG:3116").geometry.area.sum()) / 1e6
        except Exception:
            area_km2 = 0.0

    dx_m, dy_m = _estimar_tamano_pixel_xy_m(meta, acc.shape)
    km2_px = (dx_m * dy_m) / 1e6

    idx_max = int(np.nanargmax(acc))
    r_smart, c_smart = np.unravel_index(idx_max, acc.shape)
    acc_max_val = float(acc[r_smart, c_smart])
    try:
        if gdf_zona is not None and not gdf_zona.empty:
            mask_poly = features.rasterize(
                ((g, 1) for g in gdf_zona.to_crs(meta["crs"]).geometry),
                out_shape=acc.shape, transform=transform, fill=0, dtype="uint8",
            )
            acc_masked = np.where(mask_poly == 1, acc, -1.0)
            r_smart, c_smart = np.unravel_index(int(np.argmax(acc_masked)), acc_masked.shape)
            acc_max_val = float(acc[r_smart, c_smart])
    except Exception:
        pass

    # 2) Controles principales en columna izquierda, resultados + mapa en columna derecha
    c_conf, c_map = st.columns([1.0, 2.85])
    with c_conf:
        st.markdown(
            '<div class="geo-panel-card" style="--accent:#0284c7;">'
            '<div class="geo-panel-title">🎛️ Configuración de Red D8</div>'
            '<div class="geo-panel-desc">Ajusta el umbral de acumulación para afinar cabeceras o cauces troncales.</div>'
            '</div>',
            unsafe_allow_html=True,
        )
        modo_viz = st.radio(
            "Modo de visualización:",
            options=["Vectores (Líneas)", "Raster (Acumulación)", "Catchment (Mascara)", "Divisoria (Línea)"],
            key=f"hidro_modo_{slug}",
        )
        umbral = st.slider("Umbral Acumulación (celdas):", 5, 5000, 100, 5, key=f"hidro_umb_{slug}")

        st.markdown(
            f"""
            <div class="geo-panel-card" style="--accent:#0f766e; margin-top:8px;">
              <div class="geo-panel-title">📍 Puntos Clave Detectados</div>
              <div style="font-size:0.80rem; color:#1e293b; line-height:1.55;">
                <b>Centroide:</b> {lat_c:.4f}, {lon_c:.4f}<br/>
                <b>Salida D8 (máx. acc):</b> <code>X:{int(c_smart)} · Y:{int(r_smart)}</code><br/>
                <b>Resolución malla:</b> {0.5 * (dx_m + dy_m):.0f} m/px
              </div>
            </div>
            """,
            unsafe_allow_html=True,
        )
        if st.button("🎯 Fijar Salida Detectada", type="primary", width="stretch", key=f"btn_hidro_sal_{slug}"):
            st.session_state["x_pour_calib"] = int(c_smart)
            st.session_state["y_pour_calib"] = int(r_smart)
            st.toast(f"🎯 Salida fijada en X:{int(c_smart)}, Y:{int(r_smart)}", icon="💧")

        xp_val = int(st.session_state.get("x_pour_calib", int(c_smart)))
        yp_val = int(st.session_state.get("y_pour_calib", int(r_smart)))
        if modo_viz in ("Catchment (Mascara)", "Divisoria (Línea)"):
            st.markdown('<div style="font-size:0.80rem;font-weight:700;color:#0f172a;margin-top:6px;">🔧 Ajuste Manual de Salida</div>', unsafe_allow_html=True)
            cx1, cx2 = st.columns(2)
            xp_val = int(cx1.number_input("X:", value=xp_val, step=1, key=f"hidro_xp_{slug}"))
            yp_val = int(cx2.number_input("Y:", value=yp_val, step=1, key=f"hidro_yp_{slug}"))
            st.session_state["x_pour_calib"] = xp_val
            st.session_state["y_pour_calib"] = yp_val

    # 3) Extracción de red + Leyes de Horton (cacheada en sesión por territorio + umbral)
    dirmap = (64, 128, 1, 2, 4, 8, 16, 32)
    cache_key_red = f"{nombre_zona}|{int(umbral)}"
    if st.session_state.get("_hidro_red_cache_key") != cache_key_red or st.session_state.get("gdf_rios") is None:
        with st.spinner("⚡ Extrayendo red de drenaje y calculando órdenes Horton–Strahler..."):
            branches = grid.extract_river_network(fdir, acc > umbral, dirmap=dirmap)
            gdf_streams = None
            if branches and len(branches.get("features") or []) > 0:
                gdf_raw = gpd.GeoDataFrame.from_features(branches["features"], crs=crs_actual)
                if gdf_zona is not None and not gdf_zona.empty:
                    gdf_streams = gpd.clip(gdf_raw, gdf_zona.to_crs(crs_actual))
                else:
                    gdf_streams = gdf_raw

                if gdf_streams is not None and not gdf_streams.empty:
                    gdf_streams["longitud_km"] = gdf_streams.to_crs(epsg=3116).length / 1000.0
                    try:
                        inv_affine = ~grid.affine
                        orden_list = []
                        Ra = 4.5
                        for geom in gdf_streams.geometry:
                            acc_vals = []
                            lineas = [geom] if geom.geom_type == "LineString" else (list(geom.geoms) if geom.geom_type == "MultiLineString" else [])
                            for linea in lineas:
                                if linea.is_empty:
                                    continue
                                pts = list(linea.coords)
                                muestra = [pts[0], pts[len(pts) // 2], pts[-1]] if len(pts) > 2 else pts
                                for pt in muestra:
                                    try:
                                        cf, rf = inv_affine * pt
                                        ci, ri = int(round(cf)), int(round(rf))
                                        win = acc[max(0, ri - 1) : min(acc.shape[0], ri + 2), max(0, ci - 1) : min(acc.shape[1], ci + 2)]
                                        if win.size > 0:
                                            acc_vals.append(float(np.max(win)))
                                    except Exception:
                                        pass
                            if acc_vals:
                                acc_m = max(acc_vals)
                                ord_i = int(math.floor(math.log(acc_m / float(umbral), Ra))) + 1 if acc_m >= umbral else 1
                            else:
                                ord_i = 1
                            orden_list.append(max(1, ord_i))
                        gdf_streams["Orden_Strahler"] = orden_list
                    except Exception:
                        gdf_streams["Orden_Strahler"] = 1

                    st.session_state["gdf_rios"] = gdf_streams
                    st.session_state["geomorfo_strahler_df"] = (
                        gdf_streams.groupby("Orden_Strahler")
                        .agg(Num_Segmentos=("geometry", "count"), Longitud_Km=("longitud_km", "sum"))
                        .reset_index()
                    )
                else:
                    st.session_state["gdf_rios"] = None
                    st.session_state["geomorfo_strahler_df"] = None
            else:
                st.session_state["gdf_rios"] = None
                st.session_state["geomorfo_strahler_df"] = None
            st.session_state["_hidro_red_cache_key"] = cache_key_red

    gdf_rios = st.session_state.get("gdf_rios")
    df_str = st.session_state.get("geomorfo_strahler_df")

    n_seg = int(len(gdf_rios)) if (gdf_rios is not None and not gdf_rios.empty) else 0
    long_tot_km = float(gdf_rios["longitud_km"].sum()) if n_seg > 0 else 0.0
    dd_val = (long_tot_km / area_km2) if (area_km2 > 0 and n_seg > 0) else 0.0
    ord_max = int(df_str["Orden_Strahler"].max()) if (df_str is not None and not df_str.empty) else 0
    rb_list = (
        [
            float(df_str["Num_Segmentos"].iloc[i]) / float(df_str["Num_Segmentos"].iloc[i + 1])
            for i in range(len(df_str) - 1)
            if float(df_str["Num_Segmentos"].iloc[i + 1]) > 0
        ]
        if (df_str is not None and len(df_str) >= 2)
        else []
    )
    rb_mean = sum(rb_list) / len(rb_list) if rb_list else 0.0
    rb_col = "#0d9488" if (3.0 <= rb_mean <= 5.0) else ("#dc2626" if rb_mean > 5.0 else "#d97706")
    rb_lbl = "Estable (3–5)" if (3.0 <= rb_mean <= 5.0) else ("Crecida súbita" if rb_mean > 5.0 else ("Controlada" if rb_mean > 0 else "—"))
    area_aport_km2 = acc_max_val * km2_px

    with c_map:
        # 4) Cinta Ejecutiva de KPIs de Hidrología (4 tarjetas compactas sobre el mapa)
        st.markdown(
            f"""
            <div style="display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:8px;margin-bottom:10px;">
              <div class="geo-kpi-card" style="--accent:#0284c7;">
                <div class="geo-kpi-lbl">Red Extraída</div>
                <div class="geo-kpi-val">{n_seg:,} seg.</div>
                <div class="geo-kpi-sub">{long_tot_km:,.1f} km · Umb. {int(umbral)}</div>
              </div>
              <div class="geo-kpi-card" style="--accent:#0f766e;">
                <div class="geo-kpi-lbl">Densidad Drenaje (Dd)</div>
                <div class="geo-kpi-val">{dd_val:.2f} km/km²</div>
                <div class="geo-kpi-sub">Área: {area_km2:,.1f} km²</div>
              </div>
              <div class="geo-kpi-card" style="--accent:{rb_col};">
                <div class="geo-kpi-lbl">Strahler / Horton Rb</div>
                <div class="geo-kpi-val">Ord. {ord_max} · Rb {rb_mean:.2f}</div>
                <div class="geo-kpi-sub" style="color:{rb_col};">{rb_lbl}</div>
              </div>
              <div class="geo-kpi-card" style="--accent:#7c3aed;">
                <div class="geo-kpi-lbl">Acumulación Máx. D8</div>
                <div class="geo-kpi-val">{acc_max_val:,.0f} px</div>
                <div class="geo-kpi-sub" style="color:#6d28d9;">~{area_aport_km2:,.1f} km² aportantes</div>
              </div>
            </div>
            """,
            unsafe_allow_html=True,
        )

        # 5) Visor Principal (Hidro-Geológico SGC si toggle ON, o modo D8 seleccionado)
        if ver_geo_hidro and gdf_zona is not None and not gdf_zona.empty:
            try:
                from modules.geomorfologia_geologia_engine import render_visor_hidro_geologia_sgc
                render_visor_hidro_geologia_sgc(nombre_zona, gdf_zona, gdf_rios=gdf_rios, height=540)
            except Exception as exc_hg:
                st.warning(f"Visor hidro-geológico no disponible: {exc_hg}")
        elif modo_viz == "Raster (Acumulación)":
            acc_viz = acc.copy().astype(np.float32)
            try:
                if gdf_zona is not None and not gdf_zona.empty:
                    mask_poly = features.rasterize(
                        ((g, 1) for g in gdf_zona.to_crs(meta["crs"]).geometry),
                        out_shape=acc.shape, transform=transform, fill=0, dtype="uint8",
                    )
                    acc_viz = np.where(mask_poly == 1, acc_viz, np.nan)
            except Exception:
                pass
            h_a, w_a = acc_viz.shape
            fac_a = max(1, int(max(h_a, w_a) / 480) + 1)
            fig_acc = px.imshow(
                np.log1p(np.maximum(0.0, acc_viz[::fac_a, ::fac_a])),
                color_continuous_scale="Blues",
                title=f"Acumulación de Flujo D8 (log₁₊ₐ) — {nombre_zona}",
                labels={"color": "log(1 + acc)"},
            )
            fig_acc.update_layout(height=540, margin=dict(l=8, r=8, t=38, b=8), xaxis=dict(visible=False), yaxis=dict(visible=False))
            st.plotly_chart(fig_acc, use_container_width=True, config={"scrollZoom": True})
        else:
            fig = go.Figure()
            if g4326 is not None and not g4326.empty:
                poly = g4326.geometry.iloc[0]
                ext_p = poly if poly.geom_type == "Polygon" else max(poly.geoms, key=lambda a: a.area)
                xx, yy = ext_p.exterior.coords.xy
                fig.add_trace(go.Scattermapbox(
                    mode="lines", lon=list(xx), lat=list(yy),
                    line={"width": 2.4, "color": "#0f766e"},
                    name=f"Límite {nombre_zona}",
                ))

            if modo_viz == "Vectores (Líneas)":
                if gdf_rios is not None and not gdf_rios.empty:
                    r43 = gdf_rios.to_crs("EPSG:4326")
                    colores_ord = {1: "#38bdf8", 2: "#0284c7", 3: "#1d4ed8", 4: "#1e3a8a", 5: "#0f172a"}
                    for ord_v in sorted(r43["Orden_Strahler"].unique()):
                        lo_l, la_l, tx_l = [], [], []
                        for _, row in r43[r43["Orden_Strahler"] == ord_v].iterrows():
                            gm = row.geometry
                            lns = [gm] if gm.geom_type == "LineString" else (list(gm.geoms) if gm.geom_type == "MultiLineString" else [])
                            for sg in lns:
                                xs_l, ys_l = sg.xy
                                lo_l.extend(list(xs_l) + [None])
                                la_l.extend(list(ys_l) + [None])
                                tx_l.extend([f"Cauce Orden {int(ord_v)} ({float(row['longitud_km']):.2f} km)"] * (len(xs_l) + 1))
                        fig.add_trace(go.Scattermapbox(
                            mode="lines", lon=lo_l, lat=la_l, text=tx_l, hoverinfo="text",
                            line={"width": 1.2 + (int(ord_v) * 0.85), "color": colores_ord.get(min(5, int(ord_v)), "#0f172a")},
                            name=f"Orden {int(ord_v)}",
                        ))
                else:
                    st.warning("No se detectaron cauces con este umbral. Reduce el *Umbral Acumulación* a la izquierda.")
            else:
                try:
                    with st.spinner("Calculando cuenca aportante / divisoria..."):
                        catch = grid.catchment(x=xp_val, y=yp_val, fdir=fdir, dirmap=dirmap, xytype="index")
                        geoms = [shape(g) for g, v in features.shapes(np.ascontiguousarray(catch, dtype=np.uint8), transform=transform) if v > 0]
                        if geoms:
                            gdf_c = gpd.GeoDataFrame({"geometry": geoms}, crs=crs_actual).dissolve().to_crs("EPSG:4326")
                            area_c_km2 = float(gdf_c.to_crs("EPSG:3116").area.sum()) / 1e6
                            if modo_viz == "Catchment (Mascara)":
                                fig.add_trace(go.Choroplethmapbox(
                                    geojson=gdf_c.geometry.__geo_interface__,
                                    locations=gdf_c.index, z=[1] * len(gdf_c),
                                    colorscale=[[0, "#0284c7"], [1, "#0284c7"]],
                                    showscale=False, marker_opacity=0.42, name=f"Cuenca ({area_c_km2:.1f} km²)",
                                ))
                            else:
                                g_ext = gdf_c.geometry.iloc[0]
                                g_ext = g_ext if g_ext.geom_type == "Polygon" else max(g_ext.geoms, key=lambda a: a.area)
                                xc, yc = g_ext.exterior.coords.xy
                                fig.add_trace(go.Scattermapbox(
                                    mode="lines", lon=list(xc), lat=list(yc),
                                    line={"width": 3.0, "color": "#dc2626"},
                                    name=f"Divisoria ({area_c_km2:.1f} km²)",
                                ))
                            st.markdown(f'<div class="geo-banner-diag"><b>Cuenca delimitada desde X:{xp_val}, Y:{yp_val}:</b> área aportante calculada = <b>{area_c_km2:,.2f} km²</b>.</div>', unsafe_allow_html=True)
                except Exception as exc_c:
                    st.warning(f"No fue posible delimitar el catchment en ({xp_val}, {yp_val}): {exc_c}")

            fig.update_layout(
                mapbox_style="open-street-map",
                mapbox_zoom=zoom_auto,
                mapbox_center={"lat": lat_c, "lon": lon_c},
                legend=dict(orientation="h", yanchor="bottom", y=1.01, x=0),
                height=540,
                margin=dict(l=0, r=0, t=30, b=0),
            )
            st.session_state["fig_mapa_hidro"] = fig
            st.plotly_chart(fig, use_container_width=True, config={"scrollZoom": True})

    # 6) Resumen Horton–Strahler y descarga directa bajo el mapa
    if df_str is not None and not df_str.empty:
        st.markdown('<div class="geo-sec-hdr">📊 Jerarquía Fluvial Horton–Strahler y Descarga</div>', unsafe_allow_html=True)
        ch1, ch2 = st.columns([1.35, 1.0])
        with ch1:
            fig_sb = go.Figure(go.Bar(
                x=[f"Orden {int(o)}" for o in df_str["Orden_Strahler"]],
                y=df_str["Longitud_Km"],
                marker_color=["#38bdf8", "#0284c7", "#1d4ed8", "#1e3a8a", "#0f172a"][: len(df_str)],
                text=[f"{l:.1f} km ({int(n)} seg.)" for l, n in zip(df_str["Longitud_Km"], df_str["Num_Segmentos"])],
                textposition="outside",
            ))
            fig_sb.update_layout(
                title="Longitud y Número de Cauces por Orden Strahler",
                yaxis=dict(title="Longitud (km)", range=[0, max(5.0, float(df_str["Longitud_Km"].max()) * 1.25)]),
                height=240, margin=dict(l=8, r=8, t=34, b=24),
            )
            st.plotly_chart(fig_sb, use_container_width=True)
        with ch2:
            df_show = df_str.rename(columns={"Orden_Strahler": "Orden", "Num_Segmentos": "Segmentos", "Longitud_Km": "Longitud (km)"}).copy()
            df_show["% Red"] = (df_show["Longitud (km)"] / max(1e-6, long_tot_km) * 100.0).round(1)
            df_show["Longitud (km)"] = df_show["Longitud (km)"].round(2)
            st.dataframe(df_show, width="stretch", hide_index=True, height=185)
            if gdf_rios is not None and not gdf_rios.empty:
                st.download_button(
                    "🌊 Descargar Red Horton–Strahler (.geojson)",
                    data=gdf_rios.to_crs("EPSG:4326").to_json(),
                    file_name=f"Red_Horton_Strahler_{slug}.geojson",
                    mime="application/json",
                    width="stretch",
                    key=f"dl_hidro_gj_{slug}",
                )
