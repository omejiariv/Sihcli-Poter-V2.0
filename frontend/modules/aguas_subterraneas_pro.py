# frontend/modules/aguas_subterraneas_pro.py
"""
Suite Visual, Analítica y de Gobernanza Pro para `02_💧_Aguas_Subterraneas.py` (v1.0).

Homogeneiza el módulo de Aguas Subterráneas bajo la identidad visual ejecutiva de
SIHCLI-POTER (`#0f172a` / `#0c4a6e` / `#0f766e`), optimiza el rendimiento mediante
navegación perezosa por píldoras (solo ejecuta la vista activa) e incorpora:
  1. **Encabezado Ejecutivo Pro + Cinta de 6 KPIs + El Latido del Río + Manifiesto**.
  2. **📈 Balance & Pronóstico**: Serie multivariable Prophet + partición del balance
     anual ($P = ETR + E_s + R$) + régimen estacional mensual (recarga vs. caudal base).
  3. **🗺️ Contexto Hidrogeológico**: Mapa Folium 100% estable con `st.iframe` +
     `ResizeObserver` (auto-encuadre perfecto), Hidrogeología PostGIS, Coberturas 2026,
     Geología Oficial SGC (WMS opcional), Estaciones y Red de Pozos (RURH + CAR).
  4. **💧 Mapa de Recarga & Zonas Críticas**: Superficie interpolada continua (PNG Base64)
     + Red de Pozos + integración con Puente Fase 7D (si existe en sesión).
  5. **⚖️ Gobernanza & Presión (IPA)**: Semáforo IPA, simulador de estrés climático y
     restauración SbN, desagregación de demanda por uso y autoridad ambiental, Top 15
     municipal de Antioquia e inventario filtrable de captaciones.
  6. **📘 Metodología & Ecuaciones** y **📥 Centro de Descargas Pro** (Ficha HTML→PDF A4
     autocontenida con SVG, Libro Excel `.xlsx`, GeoJSON y Matriz XYZ `.csv`).
"""

from __future__ import annotations

import base64
import hashlib
import html
import io
import json
import math
import os
import re
import unicodedata
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd


COL_AUTORIDAD: Dict[str, Tuple[str, str]] = {
    "AMVA": ("#9333ea", "AMVA"),
    "CORANTIOQUIA": ("#0284c7", "Corantioquia"),
    "CORPOURABA": ("#ea580c", "Corpourabá"),
    "CORNARE": ("#16a34a", "Cornare"),
    "ANLA": ("#dc2626", "ANLA"),
}

MESES_ES: Dict[int, str] = {
    1: "Ene", 2: "Feb", 3: "Mar", 4: "Abr", 5: "May", 6: "Jun",
    7: "Jul", 8: "Ago", 9: "Sep", 10: "Oct", 11: "Nov", 12: "Dic",
}


def _esc(val: Any) -> str:
    return html.escape(str("" if val is None else val))


def _safe_float(val: Any, default: float = 0.0) -> float:
    try:
        fv = float(val)
        return default if (math.isnan(fv) or math.isinf(fv)) else fv
    except Exception:
        return default


def _slug(val: Any) -> str:
    s = unicodedata.normalize("NFKD", str(val or "Territorio")).encode("ascii", "ignore").decode("utf-8")
    return re.sub(r"[^A-Za-z0-9_]", "_", s).strip("_")[:30] or "Territorio"


def fmt_caudal(q_m3s: float) -> str:
    fv = _safe_float(q_m3s, 0.0)
    if abs(fv) < 0.05:
        ls = fv * 1000.0
        return f"{ls:,.1f} L/s" if abs(ls) >= 10.0 else f"{ls:,.2f} L/s"
    return f"{fv:,.2f} m³/s"


def clasificar_ipa(ipa_pct: float) -> Tuple[str, str, str]:
    """Devuelve `(etiqueta, color_hex, descripcion)` según Índice de Presión Acuífera (IPA %)."""
    if ipa_pct < 10.0:
        return "Subexplotado (Sostenible)", "#0d9488", "Presión baja sobre la recarga natural."
    if ipa_pct < 40.0:
        return "Alerta Temprana (Moderado)", "#d97706", "Requiere seguimiento a pozos y estiajes."
    return "Sobreexplotado (Crítico)", "#dc2626", "Demanda compromete el caudal base ecológico."


# ==============================================================================
# 1. RENDERIZADOR FOLIUM SEGURO (`st.iframe` + `ResizeObserver`)
# ==============================================================================
def render_folium_subt_seguro(
    mapa_folium: Any,
    height: int = 580,
    bounds_fit: Optional[List[List[float]]] = None,
) -> None:
    """Renderiza un mapa Folium sin warnings de deprecación y con auto-encuadre exacto."""
    import streamlit as st
    import streamlit.components.v1 as components

    raw_html = mapa_folium.get_root().render()
    css_fix = (
        "<style>"
        "html, body { width: 100% !important; height: 100% !important; margin: 0 !important; padding: 0 !important; overflow: hidden !important; }"
        ".folium-map { width: 100% !important; height: 100% !important; min-height: " + str(int(height)) + "px !important; }"
        ".leaflet-tooltip { white-space: normal !important; max-width: 300px; }"
        "</style>"
    )
    raw_html = raw_html.replace("</head>", css_fix + "</head>", 1) if "</head>" in raw_html else (css_fix + raw_html)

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
            "    mp.fitBounds(_b, {padding:[20,20], animate:false});"
            "    _fitted = true;"
            "  }"
            "}"
            "window.addEventListener('load', function(){ setTimeout(_applyFit, 120); setTimeout(_applyFit, 420); });"
            "if (typeof ResizeObserver !== 'undefined'){"
            "  var ro = new ResizeObserver(function(){ _applyFit(); });"
            "  ro.observe(document.documentElement);"
            "}"
            "})();"
            "</script>"
        )
        raw_html = raw_html.replace("</body>", js_fit + "</body>", 1) if "</body>" in raw_html else (raw_html + js_fit)

    if hasattr(st, "iframe"):
        st.iframe(raw_html, height=int(height))
    else:
        components.html(raw_html, height=int(height), scrolling=False)


# ==============================================================================
# 2. CSS PRO + HERO + CINTA DE 6 KPIS + EL LATIDO DEL RÍO
# ==============================================================================
def inyectar_estilos_subterraneas_pro() -> None:
    import streamlit as st

    st.markdown(
        """
        <style>
        .subt-hero {
            background: linear-gradient(135deg, #0f172a 0%, #0c4a6e 52%, #0f766e 100%);
            color: #f8fafc;
            border-radius: 12px;
            padding: 16px 20px;
            margin-bottom: 12px;
            box-shadow: 0 4px 14px rgba(15, 23, 42, 0.14);
        }
        .subt-hero-title {
            font-size: 1.46rem;
            font-weight: 800;
            letter-spacing: -0.01em;
            margin: 0 0 4px 0;
            color: #ffffff;
        }
        .subt-hero-sub {
            font-size: 0.87rem;
            color: #cffafe;
            margin: 0;
            line-height: 1.44;
        }
        .subt-pill-row {
            display: flex;
            flex-wrap: wrap;
            gap: 8px;
            margin-top: 9px;
        }
        .subt-pill {
            background: rgba(255, 255, 255, 0.14);
            border: 1px solid rgba(255, 255, 255, 0.24);
            border-radius: 999px;
            padding: 2px 10px;
            font-size: 0.76rem;
            font-weight: 600;
            color: #f0fdfa;
        }
        .subt-kpi-grid {
            display: grid;
            grid-template-columns: repeat(6, minmax(0, 1fr));
            gap: 10px;
            margin: 8px 0 12px 0;
        }
        @media (max-width: 1100px) {
            .subt-kpi-grid { grid-template-columns: repeat(3, minmax(0, 1fr)); }
        }
        .subt-kpi-card {
            background: #ffffff;
            border: 1px solid #e2e8f0;
            border-top: 3.5px solid var(--accent, #0284c7);
            border-radius: 10px;
            padding: 10px 12px;
            box-shadow: 0 1px 4px rgba(15, 23, 42, 0.05);
        }
        .subt-kpi-lbl {
            font-size: 0.69rem;
            text-transform: uppercase;
            letter-spacing: 0.04em;
            color: #64748b;
            font-weight: 700;
        }
        .subt-kpi-val {
            font-size: 1.18rem;
            font-weight: 800;
            color: #0f172a;
            margin-top: 2px;
            line-height: 1.2;
        }
        .subt-kpi-sub {
            font-size: 0.73rem;
            color: #0f766e;
            margin-top: 3px;
            font-weight: 600;
        }
        .subt-latido {
            background: linear-gradient(90deg, #f0f9ff 0%, #f0fdfa 100%);
            border: 1px solid #bae6fd;
            border-left: 4.5px solid #0284c7;
            border-radius: 9px;
            padding: 11px 15px;
            font-size: 0.87rem;
            color: #0c4a6e;
            margin: 4px 0 12px 0;
            line-height: 1.48;
        }
        .subt-banner-diag {
            background: #f0fdfa;
            border: 1px solid #99f6e4;
            border-left: 4.5px solid #0d9488;
            border-radius: 9px;
            padding: 10px 14px;
            font-size: 0.86rem;
            color: #134e4a;
            margin: 6px 0 12px 0;
        }
        .subt-sec-hdr {
            font-size: 1.05rem;
            font-weight: 800;
            color: #0f172a;
            border-bottom: 2px solid #e2e8f0;
            padding-bottom: 5px;
            margin: 12px 0 10px 0;
            letter-spacing: -0.01em;
        }
        .subt-panel-card {
            background: #f8fafc;
            border: 1px solid #e2e8f0;
            border-top: 3px solid var(--accent, #0284c7);
            border-radius: 10px;
            padding: 12px 14px;
            margin-bottom: 10px;
        }
        .subt-panel-title {
            font-size: 0.90rem;
            font-weight: 800;
            color: #0f172a;
            margin-bottom: 4px;
        }
        .subt-panel-desc {
            font-size: 0.79rem;
            color: #475569;
            margin-bottom: 6px;
        }
        /* Barra de navegación perezosa por píldoras (misma línea visual que Geomorfología Pro) */
        div[data-testid="stRadio"]:has(div[aria-label="Navegación Aguas Subterráneas"]) div[role="radiogroup"] {
            display: flex;
            flex-wrap: wrap;
            gap: 6px;
            border-bottom: 2px solid #e2e8f0;
            padding: 4px 0 8px 0;
            margin-bottom: 10px;
        }
        div[data-testid="stRadio"]:has(div[aria-label="Navegación Aguas Subterráneas"]) label {
            background: #f8fafc;
            border: 1px solid #cbd5e1;
            border-radius: 999px;
            padding: 5px 14px !important;
            font-size: 0.82rem;
            font-weight: 600;
            color: #334155;
            cursor: pointer;
            transition: all 0.15s ease;
        }
        div[data-testid="stRadio"]:has(div[aria-label="Navegación Aguas Subterráneas"]) label:has(input:checked) {
            background: #0c4a6e !important;
            border-color: #0c4a6e !important;
            color: #ffffff !important;
        }
        div[data-testid="stRadio"]:has(div[aria-label="Navegación Aguas Subterráneas"]) label:has(input:checked) p {
            color: #ffffff !important;
        }
        div[data-testid="stRadio"]:has(div[aria-label="Navegación Aguas Subterráneas"]) label > div:first-child {
            display: none !important;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def render_hero_y_kpis_subterraneas(
    nombre_zona: str,
    nivel_jerarquico: str,
    bal: Dict[str, Any],
    escenario_subt: str,
    n_pozos_vig: int,
    q_dem_vig_lps: float,
) -> None:
    import streamlit as st

    inyectar_estilos_subterraneas_pro()

    area_km2 = _safe_float(bal.get("area_km2"), 10.0)
    p_med = _safe_float(bal.get("p_med"), 0.0)
    etr_med = _safe_float(bal.get("etr_med"), 0.0)
    inf_med = _safe_float(bal.get("inf_med"), 0.0)
    rec_med = _safe_float(bal.get("rec_med"), 0.0)
    esc_med = _safe_float(bal.get("esc_med"), 0.0)
    q_med = _safe_float(bal.get("q_medio_m3s"), 0.0)
    q_min50 = _safe_float(bal.get("q_min_50a"), 0.0)
    q_eco = _safe_float(bal.get("q_eco"), 0.0)
    q_base_lps = _safe_float(bal.get("q_base_lps"), 0.0)
    vol_mm3 = _safe_float(bal.get("vol_recarga_m3"), 0.0) / 1e6
    n_est = int(bal.get("n_estaciones", 0))
    f_ll = _safe_float(bal.get("factor_lluvia"), 1.0)
    d_temp = _safe_float(bal.get("delta_temp_sim"), 0.0)
    fuente_bal = str(bal.get("fuente_balance") or "Modelo Estocástico Local")

    ipa = (q_dem_vig_lps / q_base_lps * 100.0) if q_base_lps > 0 else 0.0
    ipa_lbl, ipa_col, _ = clasificar_ipa(ipa)
    pct_rec_p = (rec_med / p_med * 100.0) if p_med > 0 else 0.0

    st.markdown(
        f"""
        <div class="subt-hero">
          <div class="subt-hero-title">💧 Aguas Subterráneas: El Corazón Invisible — {_esc(nombre_zona)}</div>
          <p class="subt-hero-sub">
            Balance hidrogeológico de recarga (Turc Modificado + Coberturas 2026), pronóstico estocástico Prophet,
            cartografía hidrogeológica SGC/PostGIS y gobernanza de concesiones subterráneas (RURH + CAR).
          </p>
          <div class="subt-pill-row">
            <span class="subt-pill">📍 Escala: {_esc(nivel_jerarquico)}</span>
            <span class="subt-pill">📐 Área: {area_km2:,.1f} km²</span>
            <span class="subt-pill">🌍 Escenario: {_esc(escenario_subt)} ({f_ll*100:.0f}% lluvia · ΔT {d_temp:+.1f}°C)</span>
            <span class="subt-pill">📡 {n_est:,} estaciones · 🚰 {n_pozos_vig:,} pozos vigentes</span>
            <span class="subt-pill">🌐 {_esc(fuente_bal)}</span>
          </div>
        </div>
        <div class="subt-kpi-grid">
          <div class="subt-kpi-card" style="--accent:#0284c7;">
            <div class="subt-kpi-lbl">Lluvia / ETR Anual</div>
            <div class="subt-kpi-val">{p_med:,.0f} mm</div>
            <div class="subt-kpi-sub">ETR: {etr_med:,.0f} mm · Esc: {esc_med:,.0f} mm</div>
          </div>
          <div class="subt-kpi-card" style="--accent:#0d9488;">
            <div class="subt-kpi-lbl">Recarga Natural (R)</div>
            <div class="subt-kpi-val">{rec_med:,.0f} mm/a</div>
            <div class="subt-kpi-sub">{pct_rec_p:.1f}% de P · Infilt: {inf_med:,.0f} mm</div>
          </div>
          <div class="subt-kpi-card" style="--accent:#0369a1;">
            <div class="subt-kpi-lbl">Oferta Base (Latido)</div>
            <div class="subt-kpi-val">{q_base_lps:,.1f} L/s</div>
            <div class="subt-kpi-sub">{vol_mm3:,.2f} Mm³/año al acuífero</div>
          </div>
          <div class="subt-kpi-card" style="--accent:#7c3aed;">
            <div class="subt-kpi-lbl">Caudal Medio / Eco (Q₉₅)</div>
            <div class="subt-kpi-val">{fmt_caudal(q_med)}</div>
            <div class="subt-kpi-sub" style="color:#6d28d9;">Q₉₅: {fmt_caudal(q_eco)} · Qₘᵢₙ₅₀: {fmt_caudal(q_min50)}</div>
          </div>
          <div class="subt-kpi-card" style="--accent:#ea580c;">
            <div class="subt-kpi-lbl">Demanda Subterránea</div>
            <div class="subt-kpi-val">{q_dem_vig_lps:,.1f} L/s</div>
            <div class="subt-kpi-sub" style="color:#c2410c;">{n_pozos_vig:,} captaciones vigentes</div>
          </div>
          <div class="subt-kpi-card" style="--accent:{ipa_col};">
            <div class="subt-kpi-lbl">Presión Acuífera (IPA)</div>
            <div class="subt-kpi-val">{ipa:,.1f} %</div>
            <div class="subt-kpi-sub" style="color:{ipa_col};">{_esc(ipa_lbl)}</div>
          </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    st.markdown(
        f"""
        <div class="subt-latido">
          <b>💧 El Latido del Río:</b> Esta recarga invisible no se queda estática; viaja lentamente por la roca durante meses.
          En el estiaje más severo, emerge en los nacimientos aportando <b>{q_base_lps:,.1f} L/s</b>
          (<b>{vol_mm3:,.2f} Mm³/año</b>) al cauce — la sangre que mantiene vivo al ecosistema.
          <span style="float:right;color:#475569;font-size:0.79rem;font-style:italic;">
            Tip: cambia el forzamiento climático (El Niño / CMIP6) en la barra lateral para sentir la respuesta del acuífero.
          </span>
        </div>
        """,
        unsafe_allow_html=True,
    )

    with st.expander("🌊 Manifiesto de las Aguas Ocultas", expanded=False):
        st.markdown(
            """
            <div style="border-left: 4.5px solid #0284c7; padding: 12px 15px; background: #f0f9ff; border-radius: 6px; color: #0f172a; font-size: 0.89rem; line-height: 1.55;">
              <b>El agua subterránea es el agua dulce líquida más abundante del planeta.</b> Es la memoria milenaria de la lluvia.
              De ella dependen los bosques en la sequía, el caudal base de los ríos que vemos fluir, y la vida de miles de personas
              en las zonas más apartadas y frágiles. Es invisible, y por ello a menudo ignorada y sobreexplotada.
              Aquí la hacemos visible, para tratarla con el respeto, la gratitud y el rigor que merece el recurso que será nuestro
              mayor escudo ante la crisis climática.
            </div>
            """,
            unsafe_allow_html=True,
        )


# ==============================================================================
# 3. VISTA 1: BALANCE HÍDRICO, PARTICIÓN ANUAL, RÉGIMEN ESTACIONAL Y PROPHET
# ==============================================================================
def render_vista_balance_pronostico(
    nombre_zona: str,
    df_res: pd.DataFrame,
    bal: Dict[str, Any],
) -> None:
    import plotly.graph_objects as go
    import streamlit as st

    st.markdown(f'<div class="subt-sec-hdr">📈 Dinámica Hidrológica, Pronóstico Prophet y Partición del Balance — {_esc(nombre_zona)}</div>', unsafe_allow_html=True)

    if df_res is None or df_res.empty:
        st.info("Sin registros de precipitación suficientes en la zona para construir el balance temporal.")
        return

    df_avg = (
        df_res.groupby(["fecha", "tipo"])[[
            "p_final", "etr_mm", "infiltracion_mm", "recarga_mm",
            "escorrentia_mm", "yhat_upper", "yhat_lower",
        ]]
        .mean()
        .reset_index()
        .sort_values("fecha")
    )
    df_avg["rendimiento_m3ha"] = ((df_avg["escorrentia_mm"] + df_avg["recarga_mm"]) * 10.0).clip(lower=0.0)

    df_hist = df_avg[df_avg["tipo"] == "Histórico"]
    df_fut = df_avg[df_avg["tipo"] == "Proyección"]

    # 1) Gráfica multivariable principal
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=df_hist["fecha"], y=df_hist["p_final"], name="🌧️ Lluvia Histórica", line=dict(color="#94a3b8", width=1.1), visible="legendonly"))
    fig.add_trace(go.Scatter(x=df_hist["fecha"], y=df_hist["etr_mm"], name="☀️ ETR", line=dict(color="#ea580c", width=1.3, dash="dot")))
    fig.add_trace(go.Scatter(x=df_hist["fecha"], y=df_hist["infiltracion_mm"], name="🌱 Infiltración Pot.", line=dict(color="#10b981", width=1.6)))
    fig.add_trace(go.Scatter(x=df_hist["fecha"], y=df_hist["escorrentia_mm"], name="🌊 Escorrentía", line=dict(color="#16a34a", width=1.6)))
    fig.add_trace(go.Scatter(x=df_hist["fecha"], y=df_hist["recarga_mm"], name="💧 Recarga Real", line=dict(color="#0284c7", width=3.0), fill="tozeroy", fillcolor="rgba(2, 132, 199, 0.18)"))

    if not df_fut.empty:
        fig.add_trace(go.Scatter(x=df_fut["fecha"], y=df_fut["p_final"], name="🌧️ Lluvia Proyectada", line=dict(color="#cbd5e1", width=1.1, dash="dot"), visible="legendonly"))
        fig.add_trace(go.Scatter(x=df_fut["fecha"], y=df_fut["recarga_mm"], name="🔮 Recarga Proyectada", line=dict(color="#06b6d4", width=2.4, dash="dot")))
        fig.add_trace(go.Scatter(x=df_fut["fecha"], y=df_fut["yhat_upper"], showlegend=False, line=dict(width=0), hoverinfo="skip"))
        fig.add_trace(go.Scatter(x=df_fut["fecha"], y=df_fut["yhat_lower"], name="Banda Incertidumbre", fill="tonexty", line=dict(width=0), fillcolor="rgba(6, 182, 212, 0.14)", hoverinfo="skip"))

    fig.add_trace(go.Scatter(
        x=df_hist["fecha"], y=df_hist["rendimiento_m3ha"],
        name="🚜 Rendimiento (m³/ha)", line=dict(color="#7c3aed", width=1.2),
        yaxis="y2", opacity=0.38,
    ))
    fig.update_layout(
        title=f"Serie Histórica y Pronóstico de Recarga Acuífera — {nombre_zona}",
        height=470,
        hovermode="x unified",
        legend=dict(orientation="h", yanchor="bottom", y=1.02, x=0),
        yaxis=dict(title="Lámina de Agua (mm/mes)"),
        yaxis2=dict(title="Rendimiento (m³/ha)", overlaying="y", side="right", showgrid=False),
        margin=dict(l=10, r=12, t=64, b=28),
    )
    st.plotly_chart(fig, width="stretch", config={"scrollZoom": True})

    # 2) Partición Anual del Balance + Régimen Estacional Mensual (Ciclo Bimodal Andino)
    c_b1, c_b2 = st.columns([1.0, 1.35])
    with c_b1:
        p_m = max(1e-6, _safe_float(bal.get("p_med"), 0.0))
        etr_m = _safe_float(bal.get("etr_med"), 0.0)
        esc_m = _safe_float(bal.get("esc_med"), 0.0)
        rec_m = _safe_float(bal.get("rec_med"), 0.0)
        df_part = pd.DataFrame([
            {"Componente": "☀️ Evapotranspiración (ETR)", "mm_anio": etr_m, "Pct": etr_m / p_m * 100.0, "Color": "#ea580c"},
            {"Componente": "🌊 Escorrentía Superficial", "mm_anio": esc_m, "Pct": esc_m / p_m * 100.0, "Color": "#16a34a"},
            {"Componente": "💧 Recarga Acuífera (Base)", "mm_anio": rec_m, "Pct": rec_m / p_m * 100.0, "Color": "#0284c7"},
        ])
        fig_p = go.Figure(go.Bar(
            x=df_part["mm_anio"], y=df_part["Componente"], orientation="h",
            marker_color=df_part["Color"],
            text=[f"{m:,.0f} mm ({p:.1f}%)" for m, p in zip(df_part["mm_anio"], df_part["Pct"])],
            textposition="auto",
        ))
        fig_p.update_layout(
            title=f"Partición del Balance Anual (P = {p_m:,.0f} mm/año)",
            xaxis=dict(title="Lámina anual (mm/año)", range=[0, max(100.0, float(df_part["mm_anio"].max()) * 1.30)]),
            yaxis=dict(autorange="reversed"),
            height=290, margin=dict(l=8, r=12, t=38, b=28),
        )
        st.plotly_chart(fig_p, width="stretch")

    with c_b2:
        if not df_hist.empty:
            dh = df_hist.copy()
            dh["mes"] = pd.to_datetime(dh["fecha"]).dt.month
            reg = dh.groupby("mes")[["p_final", "etr_mm", "recarga_mm", "escorrentia_mm"]].mean().reset_index()
            reg["mes_lbl"] = reg["mes"].map(MESES_ES)
            fig_r = go.Figure()
            fig_r.add_trace(go.Bar(x=reg["mes_lbl"], y=reg["p_final"], name="🌧️ Lluvia (mm)", marker_color="#cbd5e1", opacity=0.75))
            fig_r.add_trace(go.Bar(x=reg["mes_lbl"], y=reg["recarga_mm"], name="💧 Recarga (mm)", marker_color="#0284c7"))
            fig_r.add_trace(go.Scatter(x=reg["mes_lbl"], y=reg["etr_mm"], name="☀️ ETR (mm)", mode="lines+markers", line=dict(color="#ea580c", width=2.2)))
            fig_r.update_layout(
                title="Régimen Estacional Medio (Recarga vs. Lluvia y ETR por Mes)",
                barmode="overlay",
                yaxis=dict(title="Lámina media (mm/mes)"),
                legend=dict(orientation="h", yanchor="bottom", y=-0.26, x=0),
                height=290, margin=dict(l=8, r=12, t=38, b=52),
            )
            st.plotly_chart(fig_r, width="stretch")

    with st.expander("📅 Ver Tabla Mensual Completa (Histórico + Proyección Prophet)", expanded=False):
        st.dataframe(df_avg.round(2), width="stretch", hide_index=True)


# ==============================================================================
# 4. VISTA 2: MAPA DE CONTEXTO HIDROGEOLÓGICO (ESTABLE + SGC OPCIONAL)
# ==============================================================================
def render_vista_mapa_contexto(
    nombre_zona: str,
    gdf_limite: Optional[Any],
    df_mapa_stats: pd.DataFrame,
    gdf_subt_locales: Any,
    engine: Any,
    hydrogeo_utils_mod: Any,
    land_cover_mod: Optional[Any] = None,
    ruta_cob_tif: Optional[str] = None,
) -> None:
    import folium
    from folium import plugins
    import streamlit as st

    slug = _slug(nombre_zona)
    st.markdown(f'<div class="subt-sec-hdr">🗺️ Contexto Hidrogeológico, Coberturas y Red de Pozos — {_esc(nombre_zona)}</div>', unsafe_allow_html=True)

    c1, c2, c3, c4 = st.columns([1.25, 1.0, 1.25, 1.1])
    mostrar_pozos = c1.toggle("🚰 Concesiones Subterráneas", value=True, key=f"subt_ctx_pozos_{slug}")
    solo_vig = c2.toggle("✅ Solo vigentes", value=True, key=f"subt_ctx_vig_{slug}")
    activar_sgc = c3.toggle("🪨 Capas Geológicas SGC (WMS)", value=False, key=f"subt_ctx_sgc_{slug}")

    gdf_p = gdf_subt_locales.copy() if (gdf_subt_locales is not None and not gdf_subt_locales.empty) else pd.DataFrame()
    if solo_vig and not gdf_p.empty and "Es_Vigente" in gdf_p.columns:
        gdf_p = gdf_p[gdf_p["Es_Vigente"] == True].copy()
    q_sum = float(gdf_p["Caudal_Lps"].sum()) if (not gdf_p.empty and "Caudal_Lps" in gdf_p.columns) else 0.0
    c4.metric("🚰 Pozos en vista", f"{len(gdf_p):,}", f"{q_sum:,.1f} L/s")

    pad = 0.02
    bounds_fit = None
    if gdf_limite is not None and not gdf_limite.empty:
        g4 = gdf_limite.to_crs(epsg=4326) if (gdf_limite.crs and gdf_limite.crs.to_epsg() != 4326) else gdf_limite.set_crs(epsg=4326, allow_override=True)
        min_lon, min_lat, max_lon, max_lat = [float(x) for x in g4.total_bounds]
        bounds_fit = [[min_lat, min_lon], [max_lat, max_lon]]
    else:
        g4 = None
        df_ok = df_mapa_stats[df_mapa_stats["latitud"].between(-5, 15) & df_mapa_stats["longitud"].between(-82, -66)]
        if not df_ok.empty:
            min_lat, max_lat = float(df_ok["latitud"].min()), float(df_ok["latitud"].max())
            min_lon, max_lon = float(df_ok["longitud"].min()), float(df_ok["longitud"].max())
            bounds_fit = [[min_lat, min_lon], [max_lat, max_lon]]
        else:
            min_lat, max_lat, min_lon, max_lon = 6.15, 6.35, -75.65, -75.45

    m = folium.Map(location=[0.5 * (min_lat + max_lat), 0.5 * (min_lon + max_lon)], zoom_start=11, tiles=None, control_scale=True)
    folium.TileLayer("OpenStreetMap", name="🗺️ Callejero (OSM)", overlay=False, control=True, show=True).add_to(m)
    folium.TileLayer("https://tile.opentopomap.org/{z}/{x}/{y}.png", attr="© OpenTopoMap", name="⛰️ Topográfico", overlay=False, control=True, show=False, max_zoom=17).add_to(m)
    folium.TileLayer("https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}", attr="Esri", name="🛰️ Satélite", overlay=False, control=True, show=False).add_to(m)

    # 1) Hidrogeología PostGIS
    hidro_legend_items: List[Tuple[str, str]] = []
    if hydrogeo_utils_mod and hasattr(hydrogeo_utils_mod, "cargar_capas_gis_optimizadas"):
        try:
            layers = hydrogeo_utils_mod.cargar_capas_gis_optimizadas(engine, [min_lon - pad, min_lat - pad, max_lon + pad, max_lat + pad])
            gdf_h = (layers or {}).get("hidro")
            if gdf_h is not None and not gdf_h.empty:
                cols_tt = [c for c in gdf_h.columns if c.lower() not in ("geometry", "geom", "shape", "id", "objectid", "index")][:4]
                col_lbl = cols_tt[0] if cols_tt else None
                _ch = lambda v: "#" + hashlib.md5(str(v or "default").encode("utf-8")).hexdigest()[:6]
                if col_lbl and col_lbl in gdf_h.columns:
                    seen = set()
                    for v_r in gdf_h[col_lbl].dropna().astype(str):
                        vc = v_r.strip()
                        if vc and vc not in seen:
                            seen.add(vc)
                            hidro_legend_items.append((vc, _ch(vc)))
                folium.GeoJson(
                    gdf_h,
                    name="🪨 Zonas Hidrogeológicas (PostGIS)",
                    style_function=lambda feat, _cl=col_lbl: {
                        "fillColor": _ch((feat.get("properties") or {}).get(_cl, "default")),
                        "color": "#1e293b", "weight": 1.0, "fillOpacity": 0.48,
                    },
                    tooltip=folium.GeoJsonTooltip(fields=cols_tt) if cols_tt else None,
                ).add_to(m)
        except Exception:
            pass

    # 2) Geología Oficial SGC (WMS opcional)
    if activar_sgc:
        try:
            from modules.fractal_wms_legend import agregar_capas_sgc_wms_a_mapa
            agregar_capas_sgc_wms_a_mapa(m, incluir_mov_masa=False, opacidad_geo=0.55)
            for ch in m._children.values():
                if "Mapa Geológico Oficial SGC" in getattr(ch, "layer_name", ""):
                    ch.show = True
        except Exception:
            pass

    # 3) Coberturas 2026 vectoriales (cacheadas en sesión por territorio)
    if land_cover_mod and ruta_cob_tif and os.path.exists(ruta_cob_tif) and g4 is not None:
        try:
            k_cv = f"subt_cob_vec_{slug}"
            gdf_cv = st.session_state.get(k_cv)
            if gdf_cv is None:
                gdf_cv = land_cover_mod.obtener_vector_coberturas_ligero(g4, ruta_cob_tif, max_dim=160)
                st.session_state[k_cv] = gdf_cv
            if gdf_cv is not None and not gdf_cv.empty:
                folium.GeoJson(
                    gdf_cv,
                    name="🌿 Coberturas 2026",
                    style_function=lambda feat: {"fillColor": feat["properties"].get("Color", "#808080"), "color": "none", "weight": 0, "fillOpacity": 0.55},
                    tooltip=folium.GeoJsonTooltip(fields=["Cobertura"], aliases=["🌿 Cobertura:"], localize=True),
                    show=True,
                ).add_to(m)
        except Exception:
            pass

    # 4) Límite territorial
    if g4 is not None:
        folium.GeoJson(
            g4[["geometry"]].__geo_interface__,
            name=f"📐 Límite {nombre_zona}",
            style_function=lambda _: {"fillColor": "none", "color": "#dc2626", "weight": 2.8},
        ).add_to(m)

    # 5) Estaciones de control
    fg_est = folium.FeatureGroup(name=f"📡 Estaciones de Control ({len(df_mapa_stats)})", show=True)
    for _, r in df_mapa_stats.iterrows():
        if pd.notnull(r.get("latitud")) and pd.notnull(r.get("longitud")):
            pop_e = (
                f"<div style='font-size:12px;'><b>📡 {_esc(r.get('nombre'))}</b><br>"
                f"ID: {_esc(r.get('id_estacion'))}<br>"
                f"🌧️ Lluvia: {_safe_float(r.get('p_media')):,.0f} mm/año<br>"
                f"💧 Recarga: {_safe_float(r.get('recarga_calc')):,.0f} mm/año</div>"
            )
            folium.CircleMarker(
                location=[float(r["latitud"]), float(r["longitud"])],
                radius=6, color="#0f172a", weight=1.5, fill=True, fill_color="#2563eb", fill_opacity=0.92,
                tooltip=f"📡 {r.get('nombre')} · Recarga {_safe_float(r.get('recarga_calc')):,.0f} mm/a",
                popup=folium.Popup(pop_e, max_width=240),
            ).add_to(fg_est)
    fg_est.add_to(m)

    # 6) Concesiones Subterráneas (Pozos)
    if mostrar_pozos and not gdf_p.empty:
        fg_p = folium.FeatureGroup(name=f"🚰 Pozos Subterráneos ({len(gdf_p):,})", show=True)
        dest_p = plugins.MarkerCluster(name="Pozos").add_to(fg_p) if len(gdf_p) > 140 else fg_p
        for _, rp in gdf_p.iterrows():
            la, lo = rp.get("lat"), rp.get("lon")
            if pd.notnull(la) and pd.notnull(lo):
                qp = _safe_float(rp.get("Caudal_Lps"), 0.0)
                ap = str(rp.get("Autoridad", "CAR")).upper().strip()
                c_hex = COL_AUTORIDAD.get(ap, ("#0f766e", ap))[0]
                rad = float(np.clip(4.5 + np.log1p(max(0.0, qp)) * 2.1, 4.8, 13.0))
                pop = (
                    f"<div style='font-size:12px;'><b>🚰 Concesión Subterránea</b><br>"
                    f"<b>Autoridad:</b> {_esc(ap)}<br><b>Expediente:</b> {_esc(rp.get('Expediente') or 'S/D')}<br>"
                    f"<b>Caudal:</b> {qp:,.2f} L/s<br><b>Uso:</b> {_esc(rp.get('Uso_Agua', ''))}<br>"
                    f"<b>Fuente:</b> {_esc(rp.get('Fuente', ''))}<br><b>Municipio:</b> {_esc(rp.get('Municipio', ''))}<br>"
                    f"<b>Estado:</b> {_esc(rp.get('Estado', ''))}</div>"
                )
                folium.CircleMarker(
                    location=[float(la), float(lo)], radius=rad, color="#ffffff", weight=1.2,
                    fill=True, fill_color=c_hex, fill_opacity=0.88,
                    tooltip=f"🚰 {ap} · {qp:,.2f} L/s ({rp.get('Uso_Agua', '')})",
                    popup=folium.Popup(pop, max_width=270),
                ).add_to(dest_p)
        fg_p.add_to(m)

    # Leyenda flotante limpia y colapsable
    pozos_rows = ""
    if mostrar_pozos and not gdf_p.empty and "Autoridad" in gdf_p.columns:
        for ak, an in gdf_p["Autoridad"].astype(str).str.upper().str.strip().value_counts().items():
            hx, lbl = COL_AUTORIDAD.get(ak, ("#0f766e", ak.title()))
            pozos_rows += f"<div style='display:flex;align-items:center;gap:6px;margin:2px 0;'><span style='background:{hx};border:1px solid #fff;box-shadow:0 0 0 1px #475569;border-radius:50%;width:10px;height:10px;display:inline-block;'></span><span>{_esc(lbl)} <b>({an:,})</b></span></div>"
    else:
        pozos_rows = "<div style='color:#64748b;font-style:italic;'>Sin pozos activos en vista</div>"

    hidro_rows = ""
    if hidro_legend_items:
        for hl, hc in hidro_legend_items[:7]:
            sh = hl if len(hl) <= 27 else hl[:25] + "…"
            hidro_rows += f"<div style='display:flex;align-items:center;gap:6px;margin:2px 0;' title='{_esc(hl)}'><span style='background:{hc};border:1px solid #334155;width:12px;height:10px;display:inline-block;opacity:0.75;'></span><span>{_esc(sh)}</span></div>"
        hidro_rows = f"<hr style='margin:6px 0;border:none;border-top:1px solid #cbd5e1;'><div style='font-weight:700;color:#0f172a;margin-bottom:2px;'>🪨 Hidrogeología</div>{hidro_rows}"

    leg_html = f"""
    <div style="position:fixed;bottom:18px;left:12px;width:232px;max-height:340px;overflow-y:auto;
        background:rgba(255,255,255,0.94);z-index:99999;font-family:system-ui,-apple-system,sans-serif;
        font-size:11px;line-height:1.35;color:#1e293b;border:1.5px solid #94a3b8;padding:8px 10px;
        border-radius:8px;box-shadow:0 4px 12px rgba(15,23,42,0.18);">
      <details open>
        <summary style="cursor:pointer;font-weight:800;font-size:12px;color:#0f172a;margin-bottom:4px;">🗺️ Leyenda Hidrogeológica</summary>
        <div style="display:flex;align-items:center;gap:6px;margin:2px 0;"><span style="border:2px solid #dc2626;width:12px;height:10px;display:inline-block;"></span><span>Límite: <b>{_esc(nombre_zona)}</b></span></div>
        <div style="display:flex;align-items:center;gap:6px;margin:2px 0;"><span style="background:#2563eb;border-radius:50%;width:9px;height:9px;display:inline-block;"></span><span>Estaciones control <b>({len(df_mapa_stats)})</b></span></div>
        <hr style="margin:6px 0;border:none;border-top:1px solid #cbd5e1;">
        <div style="font-weight:700;color:#0f172a;margin-bottom:2px;">🚰 Pozos Subterráneos</div>
        {pozos_rows}
        {hidro_rows}
      </details>
    </div>
    """
    m.get_root().html.add_child(folium.Element(leg_html))
    plugins.Fullscreen(position="topright", title="Pantalla Completa", title_cancel="Salir").add_to(m)
    folium.LayerControl(collapsed=False).add_to(m)
    if bounds_fit:
        m.fit_bounds(bounds_fit, padding=(20, 20))

    render_folium_subt_seguro(m, height=600, bounds_fit=bounds_fit)


# ==============================================================================
# 5. VISTA 3: MAPA DE RECARGA CONTINUA + RED DE POZOS + PUENTE FASE 7D
# ==============================================================================
def render_vista_mapa_recarga(
    nombre_zona: str,
    gdf_limite: Optional[Any],
    df_mapa_stats: pd.DataFrame,
    gdf_subt_locales: Any,
) -> None:
    import branca.colormap as cm_branca
    import folium
    from folium import plugins
    import matplotlib.cm as cm
    from matplotlib.colors import Normalize
    from PIL import Image
    from scipy.interpolate import griddata
    import streamlit as st

    slug = _slug(nombre_zona)
    st.markdown(f'<div class="subt-sec-hdr">💧 Distribución Espacial de la Recarga Acuífera y Zonas de Extracción — {_esc(nombre_zona)}</div>', unsafe_allow_html=True)

    # Tarjeta puente Fase 7D si el usuario corrió Biodiversidad 7D
    try:
        from modules.fractal_sbn_bridge import cargar_estado_puente_7cd, construir_tarjeta_puente_arcoiris_html
        puente = cargar_estado_puente_7cd(st.session_state, nombre_territorio_actual=nombre_zona)
        if puente and puente.get("fase_7d"):
            st.markdown(construir_tarjeta_puente_arcoiris_html(puente, nombre_territorio=nombre_zona), unsafe_allow_html=True)
    except Exception:
        pass

    cr1, cr2, cr3 = st.columns([1.4, 1.1, 1.1])
    mostrar_pozos = cr1.toggle("🚰 Superponer Red de Pozos Subterráneos", value=True, key=f"subt_rec_pozos_{slug}")
    solo_vig = cr2.toggle("✅ Solo pozos vigentes", value=True, key=f"subt_rec_vig_{slug}")

    gdf_p = gdf_subt_locales.copy() if (gdf_subt_locales is not None and not gdf_subt_locales.empty) else pd.DataFrame()
    if solo_vig and not gdf_p.empty and "Es_Vigente" in gdf_p.columns:
        gdf_p = gdf_p[gdf_p["Es_Vigente"] == True].copy()
    q_pr = float(gdf_p["Caudal_Lps"].sum()) if (not gdf_p.empty and "Caudal_Lps" in gdf_p.columns) else 0.0
    cr3.metric("🚰 Pozos sobre recarga", f"{len(gdf_p):,}", f"{q_pr:,.1f} L/s")

    if df_mapa_stats is None or df_mapa_stats.empty or "recarga_calc" not in df_mapa_stats.columns:
        st.warning("⚠️ No hay datos de recarga puntual suficientes para generar la superficie continua.")
        return

    df_valid = df_mapa_stats.dropna(subset=["latitud", "longitud", "recarga_calc"]).copy()
    if df_valid.empty:
        st.warning("⚠️ Sin estaciones con coordenadas válidas en el radio seleccionado.")
        return

    bounds_fit = None
    g4 = None
    if gdf_limite is not None and not gdf_limite.empty:
        g4 = gdf_limite.to_crs(epsg=4326) if (gdf_limite.crs and gdf_limite.crs.to_epsg() != 4326) else gdf_limite.set_crs(epsg=4326, allow_override=True)
        b = g4.total_bounds
        bounds_fit = [[float(b[1]), float(b[0])], [float(b[3]), float(b[2])]]
        c_lat, c_lon = 0.5 * (float(b[1]) + float(b[3])), 0.5 * (float(b[0]) + float(b[2]))
    else:
        c_lat, c_lon = float(df_valid["latitud"].mean()), float(df_valid["longitud"].mean())

    m_rec = folium.Map(location=[c_lat, c_lon], zoom_start=11, tiles=None, control_scale=True)
    folium.TileLayer("OpenStreetMap", name="🗺️ Callejero (OSM)", overlay=False, control=True, show=True).add_to(m_rec)
    folium.TileLayer("https://tile.opentopomap.org/{z}/{x}/{y}.png", attr="© OpenTopoMap", name="⛰️ Topográfico", overlay=False, control=True, show=False, max_zoom=17).add_to(m_rec)

    if len(df_valid) >= 3:
        margen = 0.08
        min_lon = float(df_valid["longitud"].min()) - margen
        max_lon = float(df_valid["longitud"].max()) + margen
        min_lat = float(df_valid["latitud"].min()) - margen
        max_lat = float(df_valid["latitud"].max()) + margen

        grid_lon, grid_lat = np.mgrid[min_lon:max_lon:100j, min_lat:max_lat:100j]
        puntos = df_valid[["longitud", "latitud"]].values
        valores = df_valid["recarga_calc"].values
        try:
            grid_z = griddata(puntos, valores, (grid_lon, grid_lat), method="cubic")
        except Exception:
            grid_z = griddata(puntos, valores, (grid_lon, grid_lat), method="linear")
        grid_z = np.nan_to_num(grid_z, nan=float(np.nanmean(valores)))

        vmin_r, vmax_r = float(np.nanmin(valores)), float(np.nanmax(valores))
        if abs(vmax_r - vmin_r) < 1e-3:
            vmax_r = vmin_r + 1.0
        rgba = cm.get_cmap("YlGnBu")(Normalize(vmin=vmin_r, vmax=vmax_r)(np.flipud(grid_z.T)))
        buf = io.BytesIO()
        Image.fromarray((rgba * 255).astype(np.uint8), mode="RGBA").save(buf, format="PNG")
        url_png = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")

        folium.raster_layers.ImageOverlay(
            image=url_png,
            bounds=[[min_lat, min_lon], [max_lat, max_lon]],
            opacity=0.64,
            name="💧 Superficie de Recarga Continua",
        ).add_to(m_rec)

        cmap_b = cm_branca.LinearColormap(colors=["#ffffcc", "#a1dab4", "#41b6c4", "#2c7fb8", "#253494"], vmin=vmin_r, vmax=vmax_r)
        cmap_b.caption = "Recarga Potencial (mm/año)"
        cmap_b.add_to(m_rec)
    else:
        st.warning(f"⚠️ Solo hay {len(df_valid)} estación(es) válida(s); aumenta el *Radio de Búsqueda (Buffer)* en la barra lateral a ≥ 3 estaciones para interpolar la superficie continua.")

    if g4 is not None:
        folium.GeoJson(
            g4[["geometry"]].__geo_interface__,
            name=f"📐 Límite {nombre_zona}",
            style_function=lambda _: {"fillColor": "none", "color": "#0f172a", "weight": 2.8, "dashArray": "6, 4"},
        ).add_to(m_rec)

    fg_e = folium.FeatureGroup(name=f"🔴 Estaciones de Control ({len(df_valid)})", show=True)
    for _, row in df_valid.iterrows():
        folium.CircleMarker(
            location=[float(row["latitud"]), float(row["longitud"])],
            radius=5.2, color="#0f172a", weight=1.2, fill=True, fill_color="#ef4444", fill_opacity=0.95,
            tooltip=f"{row['nombre']} · Recarga {row['recarga_calc']:,.0f} mm/año",
            popup=f"<b>{_esc(row['nombre'])}</b><br>Recarga: {row['recarga_calc']:,.1f} mm/año",
        ).add_to(fg_e)
    fg_e.add_to(m_rec)

    if mostrar_pozos and not gdf_p.empty:
        fg_p = folium.FeatureGroup(name=f"🚰 Red de Pozos ({len(gdf_p):,})", show=True)
        cont_p = plugins.MarkerCluster(name="Pozos").add_to(fg_p) if len(gdf_p) > 100 else fg_p
        for _, rw in gdf_p.iterrows():
            la, lo = rw.get("lat"), rw.get("lon")
            if pd.notnull(la) and pd.notnull(lo):
                aut = str(rw.get("Autoridad", "CAR")).upper().strip()
                hx = COL_AUTORIDAD.get(aut, ("#0f766e", aut))[0]
                qv = _safe_float(rw.get("Caudal_Lps"), 0.0)
                rad = float(np.clip(4.2 + (qv ** 0.35), 4.2, 10.5)) if qv > 0 else 4.2
                folium.CircleMarker(
                    location=[float(la), float(lo)], radius=rad, color="#ffffff", weight=1.2,
                    fill=True, fill_color=hx, fill_opacity=0.90,
                    tooltip=f"🚰 {aut} · {rw.get('Fuente', 'Pozo')} ({qv:,.2f} L/s)",
                ).add_to(cont_p)
        fg_p.add_to(m_rec)

    plugins.Fullscreen(position="topright", title="Pantalla Completa", title_cancel="Salir").add_to(m_rec)
    folium.LayerControl(collapsed=False).add_to(m_rec)
    if bounds_fit:
        m_rec.fit_bounds(bounds_fit, padding=(20, 20))

    render_folium_subt_seguro(m_rec, height=600, bounds_fit=bounds_fit)
    st.caption("🗺️ Los tonos azul profundo señalan las mayores tasas de recarga potencial; contrasta su ubicación con la densidad de pozos concesionados.")


# ==============================================================================
# 6. VISTA 4: GOBERNANZA, ESTRÉS CLIMÁTICO IPA, DESAGREGACIÓN Y TOP 15
# ==============================================================================
def render_vista_gobernanza(
    nombre_zona: str,
    gdf_subt_global: Any,
    gdf_subt_locales: Any,
    bal: Dict[str, Any],
) -> None:
    import plotly.graph_objects as go
    from plotly.subplots import make_subplots
    import streamlit as st

    slug = _slug(nombre_zona)
    st.markdown(f'<div class="subt-sec-hdr">⚖️ Gobernanza Hídrica Subterránea: Oferta vs. Demanda (IPA) — {_esc(nombre_zona)}</div>', unsafe_allow_html=True)

    c_g1, c_g2 = st.columns([2.2, 1.0])
    n_ant = len(gdf_subt_global) if (gdf_subt_global is not None and not gdf_subt_global.empty) else 0
    c_g1.markdown(
        f'<div class="subt-banner-diag">✅ <b>Enlace Unificado Activo:</b> <b>{n_ant:,}</b> captaciones subterráneas en Antioquia (PostGIS RURH + Complemento CAR).</div>',
        unsafe_allow_html=True,
    )
    solo_vig = c_g2.toggle("✅ Solo concesiones vigentes", value=True, key=f"subt_gov_vig_{slug}")

    gdf_gov = gdf_subt_global[gdf_subt_global["Es_Vigente"] == True].copy() if (solo_vig and gdf_subt_global is not None and not gdf_subt_global.empty and "Es_Vigente" in gdf_subt_global.columns) else (gdf_subt_global.copy() if gdf_subt_global is not None else pd.DataFrame())
    loc = gdf_subt_locales[gdf_subt_locales["Es_Vigente"] == True].copy() if (solo_vig and gdf_subt_locales is not None and not gdf_subt_locales.empty and "Es_Vigente" in gdf_subt_locales.columns) else (gdf_subt_locales.copy() if gdf_subt_locales is not None else pd.DataFrame())

    q_of_lps = _safe_float(bal.get("q_base_lps"), 0.0)
    q_dem_lps = float(loc["Caudal_Lps"].sum()) if (not loc.empty and "Caudal_Lps" in loc.columns) else 0.0
    n_cap = len(loc)
    ipa = (q_dem_lps / q_of_lps * 100.0) if q_of_lps > 0 else 0.0
    ipa_lbl, ipa_col, ipa_desc = clasificar_ipa(ipa)
    margen_lps = q_of_lps - q_dem_lps

    b1, b2, b3, b4 = st.columns(4)
    b1.metric("💧 Oferta (Recarga Natural)", f"{q_of_lps:,.1f} L/s", f"{_safe_float(bal.get('rec_med')):,.0f} mm/año")
    b2.metric("🚰 Demanda Subterránea", f"{q_dem_lps:,.1f} L/s", f"{n_cap:,} captaciones")
    b3.metric("⚖️ Índice de Presión (IPA)", f"{ipa:,.1f} %", ipa_lbl)
    b4.metric("🌊 Margen de Seguridad", f"{margen_lps:,.1f} L/s", "Aporte neto al caudal base")

    # 1) Pruebas de Estrés IPA (Escenario Actual vs. El Niño Severo vs. Restauración SbN) + Desagregación por Uso
    cs1, cs2 = st.columns([1.15, 1.15])
    with cs1:
        q_nino = max(1e-6, q_of_lps * 0.65)
        q_sbn = max(1e-6, q_of_lps * 1.18)
        ipa_nino = (q_dem_lps / q_nino * 100.0) if q_of_lps > 0 else 0.0
        ipa_sbn = (q_dem_lps / q_sbn * 100.0) if q_of_lps > 0 else 0.0
        df_st = pd.DataFrame([
            {"Escenario": "🌿 Restauración SbN (+18% Recarga)", "IPA": ipa_sbn, "Color": "#0d9488"},
            {"Escenario": "💧 Situación Actual", "IPA": ipa, "Color": "#0284c7"},
            {"Escenario": "🔴 Estrés El Niño Severo (-35% Recarga)", "IPA": ipa_nino, "Color": "#dc2626"},
        ])
        fig_st = go.Figure(go.Bar(
            x=df_st["Escenario"], y=df_st["IPA"], marker_color=df_st["Color"],
            text=[f"{v:.1f}%" for v in df_st["IPA"]], textposition="outside",
        ))
        fig_st.add_hline(y=40.0, line_dash="dot", line_color="#dc2626", annotation_text="Umbral Crítico (40%)")
        fig_st.add_hline(y=10.0, line_dash="dot", line_color="#d97706", annotation_text="Alerta Temprana (10%)")
        fig_st.update_layout(
            title="Prueba de Estrés del Acuífero (IPA % ante Clima y SbN)",
            yaxis=dict(title="Índice de Presión Acuífera (%)", range=[0, max(48.0, float(df_st["IPA"].max()) * 1.28)]),
            height=300, margin=dict(l=8, r=10, t=38, b=26),
        )
        st.plotly_chart(fig_st, width="stretch")

    with cs2:
        if not loc.empty and "Uso_Agua" in loc.columns:
            df_u = (
                loc.groupby("Uso_Agua", as_index=False)["Caudal_Lps"]
                .sum()
                .sort_values("Caudal_Lps", ascending=False)
                .head(8)
            )
            fig_u = go.Figure(go.Bar(
                x=df_u["Caudal_Lps"], y=df_u["Uso_Agua"], orientation="h",
                marker_color="#0c4a6e",
                text=[f"{v:,.1f} L/s" for v in df_u["Caudal_Lps"]], textposition="auto",
            ))
            fig_u.update_layout(
                title=f"Demanda Subterránea por Uso del Agua en {nombre_zona}",
                xaxis=dict(title="Caudal Concesionado (L/s)", range=[0, max(1.0, float(df_u["Caudal_Lps"].max()) * 1.28)]),
                yaxis=dict(autorange="reversed"),
                height=300, margin=dict(l=8, r=12, t=38, b=26),
            )
            st.plotly_chart(fig_u, width="stretch")
        else:
            st.info(f"No se registran captaciones subterráneas activas dentro de **{nombre_zona}** ({ipa_desc}).")

    # 2) Tabla filtrable del inventario local
    if not loc.empty:
        with st.expander(f"📋 Detalle de Captaciones Subterráneas en {nombre_zona} ({n_cap:,} registros)", expanded=False):
            cols_s = [c for c in ["Autoridad", "Expediente", "Usuario", "Municipio", "Fuente", "Uso_Agua", "Caudal_Lps", "Estado", "Origen"] if c in loc.columns]
            st.dataframe(loc[cols_s].sort_values("Caudal_Lps", ascending=False).head(600), width="stretch", hide_index=True)

    # 3) Ranking departamental Top 15
    if not gdf_gov.empty and "Municipio" in gdf_gov.columns:
        st.markdown('<div class="subt-sec-hdr">🏆 Ranking Departamental de Extracción Subterránea (Antioquia)</div>', unsafe_allow_html=True)
        g_r = gdf_gov.copy()
        g_r["_m"] = g_r["Municipio"].astype(str).apply(
            lambda s: "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c)).strip().upper()
        )
        dfr = g_r.groupby("_m", as_index=False)["Caudal_Lps"].sum().rename(columns={"_m": "Municipio"})
        dfr = dfr[(dfr["Caudal_Lps"] > 0) & (~dfr["Municipio"].isin(["NO REGISTRADO", "SIN INFORMACION", "N/D", "NONE", "NAN", ""]))].sort_values("Caudal_Lps", ascending=False)
        if not dfr.empty:
            t15 = dfr.head(15).sort_values("Caudal_Lps", ascending=True)
            b15 = dfr.tail(15).sort_values("Caudal_Lps", ascending=False)
            fig_r = make_subplots(rows=1, cols=2, subplot_titles=("🔴 Top 15: Mayor Extracción (L/s)", "🟢 Top 15: Menor Extracción (L/s)"))
            fig_r.add_trace(go.Bar(x=t15["Caudal_Lps"], y=t15["Municipio"], orientation="h", marker_color="#dc2626", text=[f"{x:,.1f} L/s" for x in t15["Caudal_Lps"]], textposition="auto"), row=1, col=1)
            fig_r.add_trace(go.Bar(x=b15["Caudal_Lps"], y=b15["Municipio"], orientation="h", marker_color="#0d9488", text=[f"{x:,.1f} L/s" for x in b15["Caudal_Lps"]], textposition="auto"), row=1, col=2)
            fig_r.update_layout(height=480, showlegend=False, template="plotly_white", margin=dict(l=8, r=8, t=38, b=24))
            fig_r.update_xaxes(title_text="Caudal Concesionado (L/s)")
            st.plotly_chart(fig_r, width="stretch")


# ==============================================================================
# 7. VISTA 5: METODOLOGÍA Y ECUACIONES (DEDICADA Y LIMPIA)
# ==============================================================================
def render_vista_metodologia() -> None:
    import streamlit as st

    st.markdown('<div class="subt-sec-hdr">📘 Metodología Hidrogeológica, Ecuaciones e Interpretación Técnica</div>', unsafe_allow_html=True)
    m1, m2 = st.columns(2)
    with m1:
        st.markdown('<div class="subt-panel-card" style="--accent:#0284c7;"><div class="subt-panel-title">🧮 1. Balance Hídrico de Largo Plazo (Turc Modificado)</div></div>', unsafe_allow_html=True)
        st.markdown(r"""
        $$P = ETR + E_s + R + \Delta S$$

        * **$P$ (Precipitación):** Entrada total anual al territorio ($\text{mm/año}$).
        * **$ETR$ (Evapotranspiración Real):** función de la temperatura media ($T$, estimada por gradiente altitudinal) y $P$:
          $$ETR = \frac{P}{\sqrt{0.9 + \left(\frac{P}{L}\right)^2}}, \qquad L = 300 + 25T + 0.05T^3$$
        * **$R$ (Recarga Potencial):** fracción infiltrada que alcanza la zona saturada:
          $$R = \max\!\big(0,\; (P - ETR)\cdot K_i \cdot K_g\big)$$
          donde $K_i$ combina cobertura vegetal 2026 y textura del suelo, y $K_g$ representa la permeabilidad geológica del acuífero.
        * **El Latido del Río ($Q_{\text{base}}$):**
          $$Q_{\text{base}}\;[\text{L/s}] = \frac{R\;[\text{mm/año}] \times A\;[\text{km}^2] \times 10^6}{31\,536\,000}$$
        """)
    with m2:
        st.markdown('<div class="subt-panel-card" style="--accent:#0f766e;"><div class="subt-panel-title">⚖️ 2. Extremos Hidrológicos y Presión Acuífera (IPA)</div></div>', unsafe_allow_html=True)
        st.markdown(r"""
        * **📉 Caudales Mínimos (Log-Normal 2P):** estima **$Q_{\min}^{50a}$** (sequía crítica de diseño) y **$Q_{95}$** (caudal ambiental de sostenibilidad biótica).
        * **🔮 Pronóstico Estocástico (Prophet):** proyecta la serie mensual de recarga con estacionalidad bimodal andina y bandas de incertidumbre configurables.
        * **⚖️ Índice de Presión Acuífera (IPA):**
          $$\text{IPA}\;[\%] = \frac{\sum Q_{\text{concesionado}}\;[\text{L/s}]}{Q_{\text{base}}\;[\text{L/s}]} \times 100$$
          * **$< 10\%$ (🟢 Subexplotado):** aprovechamiento seguro con amplio margen de caudal base.
          * **$10\% - 40\%$ (🟡 Alerta Temprana):** monitoreo de niveles piezométricos y regulación en estiaje.
          * **$> 40\%$ (🔴 Sobreexplotado):** riesgo de abatimiento del acuífero y desecamiento de quebradas.
        """)


# ==============================================================================
# 8. EXPORTACIONES PRO: FICHA HTML -> PDF A4 + EXCEL MULTIHOJAS + HUB DESCARGAS
# ==============================================================================
def construir_ficha_subterranea_html(
    nombre_zona: str,
    nivel_jerarquico: str,
    bal: Dict[str, Any],
    escenario_subt: str,
    gdf_pozos_vig: Optional[Any] = None,
) -> str:
    fecha = datetime.now().strftime("%Y-%m-%d %H:%M")
    p_m = max(1e-6, _safe_float(bal.get("p_med"), 0.0))
    etr_m = _safe_float(bal.get("etr_med"), 0.0)
    esc_m = _safe_float(bal.get("esc_med"), 0.0)
    rec_m = _safe_float(bal.get("rec_med"), 0.0)
    inf_m = _safe_float(bal.get("inf_med"), 0.0)
    area_km2 = _safe_float(bal.get("area_km2"), 0.0)
    q_of = _safe_float(bal.get("q_base_lps"), 0.0)
    q_dem = float(gdf_pozos_vig["Caudal_Lps"].sum()) if (gdf_pozos_vig is not None and not gdf_pozos_vig.empty and "Caudal_Lps" in gdf_pozos_vig.columns) else 0.0
    n_p = len(gdf_pozos_vig) if (gdf_pozos_vig is not None and not gdf_pozos_vig.empty) else 0
    ipa = (q_dem / q_of * 100.0) if q_of > 0 else 0.0
    ipa_lbl, ipa_col, _ = clasificar_ipa(ipa)

    bars = []
    y = 14
    for lbl, val, col in (
        ("Evapotranspiración Real (ETR)", etr_m, "#ea580c"),
        ("Escorrentía Superficial (Es)", esc_m, "#16a34a"),
        ("Infiltración Potencial", inf_m, "#10b981"),
        ("Recarga Acuífera Real (R)", rec_m, "#0284c7"),
    ):
        pct = (val / p_m) * 100.0
        wb = max(4.0, min(280.0, (val / p_m) * 280.0))
        bars.append(
            f'<text x="4" y="{y+11}" font-size="10.5" fill="#1e293b">{_esc(lbl)}</text>'
            f'<rect x="200" y="{y}" width="{wb:.1f}" height="14" rx="3" fill="{col}"/>'
            f'<text x="{208+wb:.1f}" y="{y+11}" font-size="10.5" font-weight="700" fill="#0f172a">{val:,.0f} mm/a ({pct:.1f}%)</text>'
        )
        y += 22
    svg_bal = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="100%" viewBox="0 0 600 {max(70, 18+len(bars)*22)}" '
        f'style="background:#fff;border:1px solid #e2e8f0;border-radius:8px;padding:6px;">' + "".join(bars) + "</svg>"
    )

    rows_pozos = ""
    if gdf_pozos_vig is not None and not gdf_pozos_vig.empty:
        for _, r in gdf_pozos_vig.sort_values("Caudal_Lps", ascending=False).head(15).iterrows():
            rows_pozos += (
                f"<tr><td>{_esc(r.get('Autoridad'))}</td><td>{_esc(r.get('Expediente') or 'S/D')}</td>"
                f"<td>{_esc(r.get('Fuente'))}</td><td>{_esc(r.get('Uso_Agua'))}</td>"
                f"<td>{_safe_float(r.get('Caudal_Lps')):,.2f}</td><td>{_esc(r.get('Estado'))}</td></tr>"
            )
    else:
        rows_pozos = "<tr><td colspan='6' style='color:#64748b;'>Sin captaciones subterráneas vigentes registradas en esta selección.</td></tr>"

    return f"""<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="utf-8"/>
<title>Ficha Hidrogeológica y Gobernanza — {_esc(nombre_zona)}</title>
<style>
  @page {{ size: A4 landscape; margin: 11mm; }}
  * {{ box-sizing: border-box; }}
  body {{ font-family: "Segoe UI", Arial, sans-serif; color: #0f172a; margin: 0; padding: 14px; background: #fff; line-height: 1.4; }}
  .hdr {{ border-bottom: 3px solid #0c4a6e; padding-bottom: 8px; margin-bottom: 10px; display: flex; justify-content: space-between; }}
  h1 {{ margin: 0; font-size: 1.24rem; }}
  h2 {{ font-size: 0.94rem; color: #0c4a6e; margin: 12px 0 6px 0; }}
  .kpis {{ display: grid; grid-template-columns: repeat(5, 1fr); gap: 8px; margin: 8px 0 12px 0; }}
  .kpi {{ border: 1px solid #cbd5e1; border-top: 3px solid #0284c7; border-radius: 7px; padding: 7px 9px; background: #f8fafc; }}
  .lbl {{ font-size: 0.68rem; color: #475569; text-transform: uppercase; }}
  .val {{ font-size: 1.04rem; font-weight: 700; margin-top: 2px; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 0.74rem; margin-top: 6px; }}
  th, td {{ border: 1px solid #e2e8f0; padding: 4px 6px; text-align: left; }}
  th {{ background: #0f172a; color: #fff; }}
  tr:nth-child(even) {{ background: #f8fafc; }}
  @media print {{ body {{ padding: 0; }} }}
</style>
</head>
<body>
  <div class="hdr">
    <div>
      <h1>💧 Ficha de Aguas Subterráneas y Gobernanza Acuífera — {_esc(nombre_zona)}</h1>
      <div style="font-size:0.78rem;color:#475569;">Escala: {_esc(nivel_jerarquico)} · Área: {area_km2:,.1f} km² · Escenario: {_esc(escenario_subt)}</div>
    </div>
    <div style="font-size:0.74rem;color:#475569;text-align:right;">SIHCLI-POTER · {_esc(fecha)}</div>
  </div>
  <div class="kpis">
    <div class="kpi"><div class="lbl">Precipitación Anual</div><div class="val">{p_m:,.0f} mm/año</div></div>
    <div class="kpi"><div class="lbl">Recarga Acuífera</div><div class="val">{rec_m:,.0f} mm/año</div></div>
    <div class="kpi"><div class="lbl">Oferta Base (Latido)</div><div class="val">{q_of:,.1f} L/s</div></div>
    <div class="kpi"><div class="lbl">Demanda Pozos ({n_p})</div><div class="val">{q_dem:,.1f} L/s</div></div>
    <div class="kpi" style="border-top-color:{ipa_col};"><div class="lbl">Presión Acuífera (IPA)</div><div class="val" style="color:{ipa_col};">{ipa:,.1f}% ({_esc(ipa_lbl.split('(')[0].strip())})</div></div>
  </div>
  <h2>1. Partición del Balance Hídrico Subterráneo</h2>
  {svg_bal}
  <h2>2. Principales Captaciones Subterráneas Vigentes (Top 15 por Caudal)</h2>
  <table>
    <thead><tr><th>Autoridad</th><th>Expediente</th><th>Fuente</th><th>Uso del Agua</th><th>Caudal (L/s)</th><th>Estado</th></tr></thead>
    <tbody>{rows_pozos}</tbody>
  </table>
</body>
</html>"""


def exportar_subterranea_excel_bytes(
    bal: Dict[str, Any],
    df_res: Optional[pd.DataFrame],
    df_mapa_stats: Optional[pd.DataFrame],
    gdf_pozos: Optional[Any],
) -> bytes:
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        pd.DataFrame([bal]).to_excel(writer, sheet_name="Resumen_Hidrogeologico", index=False)
        if df_res is not None and not df_res.empty:
            df_res.to_excel(writer, sheet_name="Serie_Balance_Prophet", index=False)
        if df_mapa_stats is not None and not df_mapa_stats.empty:
            df_mapa_stats.to_excel(writer, sheet_name="Estaciones_Recarga", index=False)
        if gdf_pozos is not None and not gdf_pozos.empty:
            pd.DataFrame(gdf_pozos.drop(columns=["geometry", "municipio_norm"], errors="ignore")).to_excel(
                writer, sheet_name="Pozos_Concesiones", index=False
            )
    return buf.getvalue()


def render_vista_descargas(
    nombre_zona: str,
    nivel_jerarquico: str,
    escenario_subt: str,
    bal: Dict[str, Any],
    df_res: pd.DataFrame,
    df_mapa_stats: pd.DataFrame,
    gdf_subt_locales: Any,
) -> None:
    import geopandas as gpd
    import streamlit as st

    slug = _slug(nombre_zona)
    st.markdown(f'<div class="subt-sec-hdr">📥 Centro de Descargas Hidrogeológicas y SIG — {_esc(nombre_zona)}</div>', unsafe_allow_html=True)
    st.caption("Exporta fichas ejecutivas listas para PDF A4, libros Excel multihojas, capas GeoJSON compatibles con QGIS/ArcGIS y matrices XYZ.")

    gdf_vig = gdf_subt_locales[gdf_subt_locales["Es_Vigente"] == True].copy() if (gdf_subt_locales is not None and not gdf_subt_locales.empty and "Es_Vigente" in gdf_subt_locales.columns) else gdf_subt_locales

    c_rep, c_vec, c_tab = st.columns(3)
    with c_rep:
        st.markdown(
            '<div class="subt-panel-card" style="--accent:#0c4a6e;"><div class="subt-panel-title">📑 Reportes Ejecutivos</div>'
            '<div class="subt-panel-desc">Ficha A4 autocontenida (Ctrl+P → PDF) y libro Excel completo.</div></div>',
            unsafe_allow_html=True,
        )
        st.download_button(
            "🖨️ Ficha Hidrogeológica (HTML → PDF)",
            data=construir_ficha_subterranea_html(nombre_zona, nivel_jerarquico, bal, escenario_subt, gdf_pozos_vig=gdf_vig).encode("utf-8"),
            file_name=f"Ficha_Aguas_Subterraneas_{slug}.html",
            mime="text/html",
            type="primary",
            width="stretch",
            key=f"dl_subt_html_{slug}",
        )
        st.download_button(
            "📊 Libro Hidrogeológico Multihojas (.xlsx)",
            data=exportar_subterranea_excel_bytes(bal, df_res, df_mapa_stats, gdf_subt_locales),
            file_name=f"Aguas_Subterraneas_{slug}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            width="stretch",
            key=f"dl_subt_xlsx_{slug}",
        )

    with c_vec:
        st.markdown(
            '<div class="subt-panel-card" style="--accent:#0f766e;"><div class="subt-panel-title">🗺️ Vectores SIG (GeoJSON)</div>'
            '<div class="subt-panel-desc">Capas georreferenciadas WGS84 listas para QGIS / ArcGIS.</div></div>',
            unsafe_allow_html=True,
        )
        df_val = df_mapa_stats.dropna(subset=["latitud", "longitud", "recarga_calc"]).copy() if (df_mapa_stats is not None and not df_mapa_stats.empty and "recarga_calc" in df_mapa_stats.columns) else pd.DataFrame()
        if not df_val.empty:
            g_est = gpd.GeoDataFrame(df_val, geometry=gpd.points_from_xy(df_val["longitud"], df_val["latitud"]), crs="EPSG:4326")
            st.download_button(
                "📡 Estaciones y Recarga (.geojson)",
                data=g_est.to_json().encode("utf-8"),
                file_name=f"Estaciones_Recarga_{slug}.geojson",
                mime="application/geo+json",
                width="stretch",
                key=f"dl_subt_est_gj_{slug}",
            )
        if gdf_subt_locales is not None and not gdf_subt_locales.empty:
            st.download_button(
                "🚰 Pozos Subterráneos Locales (.geojson)",
                data=gdf_subt_locales.drop(columns=["municipio_norm"], errors="ignore").to_json().encode("utf-8"),
                file_name=f"Pozos_Subterraneos_{slug}.geojson",
                mime="application/geo+json",
                width="stretch",
                key=f"dl_subt_poz_gj_{slug}",
            )
        else:
            st.caption("🚰 Sin pozos subterráneos en esta selección.")

    with c_tab:
        st.markdown(
            '<div class="subt-panel-card" style="--accent:#7c3aed;"><div class="subt-panel-title">📈 Series y Matrices CSV / XYZ</div>'
            '<div class="subt-panel-desc">Datos crudos para modelación e interpolación raster externa.</div></div>',
            unsafe_allow_html=True,
        )
        if df_res is not None and not df_res.empty:
            st.download_button(
                "📈 Balance Mensual + Prophet (.csv)",
                data=df_res.to_csv(index=False).encode("utf-8"),
                file_name=f"Balance_Subterraneo_{slug}.csv",
                mime="text/csv",
                width="stretch",
                key=f"dl_subt_bal_csv_{slug}",
            )
        if not df_val.empty and len(df_val) >= 3:
            xyz_csv = df_val[["longitud", "latitud", "recarga_calc"]].to_csv(index=False, header=["X_Longitud", "Y_Latitud", "Z_Recarga_mm"]).encode("utf-8")
            st.download_button(
                "🔲 Matriz XYZ para Raster (.csv)",
                data=xyz_csv,
                file_name=f"Matriz_Recarga_XYZ_{slug}.csv",
                mime="text/csv",
                width="stretch",
                key=f"dl_subt_xyz_{slug}",
            )
        if gdf_subt_locales is not None and not gdf_subt_locales.empty:
            dfd = pd.DataFrame(gdf_subt_locales.drop(columns=["geometry", "municipio_norm"], errors="ignore")).rename(columns={"lon": "Longitud_WGS84", "lat": "Latitud_WGS84"})
            st.download_button(
                "🚰 Inventario de Pozos (; UTF-8-SIG .csv)",
                data=dfd.to_csv(index=False, sep=";").encode("utf-8-sig"),
                file_name=f"Inventario_Pozos_{slug}.csv",
                mime="text/csv",
                width="stretch",
                key=f"dl_subt_poz_csv_{slug}",
            )
