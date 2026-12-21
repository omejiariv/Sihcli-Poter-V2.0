# frontend/modules/fractal_ui.py
"""
Interfaz modular del Laboratorio de Morfometría Fractal y Biomímesis Vegetal
para la página de Biodiversidad y Servicios Ecosistémicos de SIHCLI-POTER.

Incluye:
- Aislamiento de reruns mediante @st.fragment (no recarga mapas ni rasters).
- Segmentación dual (Contraluz Otsu/Manual y Campo ExG+HSV) + recorte ROI.
- Visualización de esqueleto medial, curva Log-Log y distribución de ángulos.
- Tarjetas ejecutivas para el diagnóstico determinístico y multimodal (Gemini).
- Puente ecohidrológico hacia Retención del Dosel y Bosque a PTAP.
- Exportación a Ficha HTML autocontenida imprimible en PDF y a JSON.
"""

from __future__ import annotations

import base64
import hashlib
import html
import io
import json
import os
from datetime import datetime
from typing import Any, Dict, Optional, Tuple

import numpy as np
import plotly.graph_objects as go
import streamlit as st
from PIL import Image

from modules.biomimesis_ai import (
    MODELO_DEFAULT,
    ejecutar_lectura_biomimetica,
    verificar_disponibilidad_ia,
)
from modules.fractal_engine import (
    _crear_arbol_sintetico_benchmark,
    ejecutar_analisis_fractal_completo,
)

# Compatibilidad segura con versiones de Streamlit anteriores a 1.37
_fragment_compat = getattr(st, "fragment", lambda fn: fn)


# ==============================================================================
# 1. UTILIDADES DE CACHÉ, SECRETOS Y CONVERSIÓN DE IMÁGENES
# ==============================================================================
def _obtener_gemini_api_key() -> str:
    """Busca GEMINI_API_KEY o GOOGLE_API_KEY en st.secrets y variables de entorno."""
    for key_name in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
        try:
            if key_name in st.secrets:
                val = str(st.secrets[key_name]).strip()
                if val:
                    return val
        except Exception:
            pass
        val_env = os.environ.get(key_name, "").strip()
        if val_env:
            return val_env
    return ""


def _rerun_app_safe() -> None:
    """Dispara rerun de página completa incluso desde dentro de @st.fragment."""
    try:
        st.rerun(scope="app")
    except TypeError:
        st.rerun()


def _array_a_base64_png(arr_rgb: np.ndarray) -> str:
    img = Image.fromarray(arr_rgb.astype(np.uint8))
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def _pil_a_bytes_png(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


@st.cache_data(show_spinner=False, max_entries=12)
def _ejecutar_motor_cacheado(
    image_bytes: bytes,
    modo_segmentacion: str,
    usar_otsu: bool,
    umbral_manual: float,
    invertir_mascara: bool,
    sensibilidad_verde: float,
    saturacion_min: float,
    incluir_tronco_oscuro: bool,
    min_tamano_objeto: int,
    recorte_relativo: Optional[Tuple[float, float, float, float]],
) -> Dict[str, Any]:
    """Ejecuta el motor determinístico con caché por contenido + parámetros."""
    img_pil = Image.open(io.BytesIO(image_bytes))
    return ejecutar_analisis_fractal_completo(
        image_pil=img_pil,
        modo_segmentacion=modo_segmentacion,
        max_dim=512,
        usar_otsu=usar_otsu,
        umbral_manual=umbral_manual,
        invertir_mascara=invertir_mascara,
        sensibilidad_verde=sensibilidad_verde,
        saturacion_min=saturacion_min,
        incluir_tronco_oscuro=incluir_tronco_oscuro,
        min_tamano_objeto=min_tamano_objeto,
        recorte_relativo=recorte_relativo,
    )


def _esc(texto: Any) -> str:
    return html.escape(str(texto if texto is not None else ""))


def _tarjeta_html(titulo: str, subtitulo: str, cuerpo: str = "", acento: str = "#1f7a5c") -> str:
    cuerpo_html = (
        f'<div style="font-size:0.90rem;color:#334155;line-height:1.5;margin-top:6px;">{_esc(cuerpo)}</div>'
        if str(cuerpo or "").strip()
        else ""
    )
    return (
        f'<div style="border:1px solid #e2e8f0;border-left:4px solid {acento};border-radius:8px;'
        f'padding:12px 15px;background-color:#ffffff;margin-bottom:10px;'
        f'box-shadow:0 1px 3px rgba(15,23,42,0.05);">'
        f'<div style="font-size:0.74rem;text-transform:uppercase;letter-spacing:0.04em;color:{acento};font-weight:700;">'
        f'{_esc(titulo)}</div>'
        f'<div style="font-size:0.98rem;font-weight:600;color:#0f172a;margin-top:3px;">'
        f'{_esc(subtitulo)}</div>'
        f'{cuerpo_html}</div>'
    )

# ==============================================================================
# 2. GENERADOR DE FICHA EJECUTIVA AUTOCONTENIDA (HTML IMPRIMIBLE A PDF)
# ==============================================================================
def construir_reporte_html_imprimible(
    resultado: Dict[str, Any],
    nombre_muestra: str,
    territorio: str,
    zona_vida: str,
    lectura_ia: Optional[Dict[str, Any]] = None,
) -> str:
    """Genera un archivo HTML autocontenido con estilos @media print listo para PDF."""
    m = resultado["metricas_compactas"]
    diag = resultado["diagnostico"]
    puente = resultado["puente_ecohidrologico"]
    b64_orig = _array_a_base64_png(resultado["arr_rgb"])
    b64_over = _array_a_base64_png(resultado["overlay"])
    fecha_str = datetime.now().strftime("%Y-%m-%d %H:%M")

    def _fmt(val: Any, suf: str = "") -> str:
        return f"{val}{suf}" if val is not None else "N/D"

    dims = diag["dimensiones"]
    filas_dim = ""
    titulos_dim = {
        "fotosintesis": ("Eficiencia Fotosintética", "#15803d"),
        "agua": ("Hidráulica y Economía del Agua", "#0369a1"),
        "viento": ("Aerodinámica y Viento", "#b45309"),
        "niebla": ("Intercepción de Niebla y Microclima", "#0f766e"),
    }
    for k, (tit, col) in titulos_dim.items():
        d = dims[k]
        filas_dim += f"""
        <div class="card" style="border-left-color:{col};">
            <div class="card-kicker" style="color:{col};">{_esc(tit)}</div>
            <div class="card-title">{_esc(d['categoria'])}</div>
            <p>{_esc(d['interpretacion'])}</p>
        </div>
        """

    bloque_alertas = ""
    if diag["alertas_calidad"]:
        items_a = "".join(f"<li>{_esc(a)}</li>" for a in diag["alertas_calidad"])
        bloque_alertas = f"""
        <div class="alert-box">
            <strong>Observaciones de calidad morfométrica ({_esc(diag['calidad_global'].upper())}):</strong>
            <ul>{items_a}</ul>
        </div>
        """

    bloque_principios = "".join(
        f"<li><strong>{_esc(p.get('principio'))}:</strong> {_esc(p.get('aplicacion') or p.get('aplicacion_potencial'))}</li>"
        for p in diag["principios_biomimeticos"]
    )

    bloque_ia_html = ""
    if lectura_ia:
        ident = lectura_ia["identificacion_visual"]
        rasgos_li = "".join(
            f"<li><strong>{_esc(r['rasgo'])}</strong> ({_esc(r['confianza'])}): {_esc(r['evidencia_visual'])}</li>"
            for r in lectura_ia.get("rasgos_botanicos_observados", [])
        )
        est = lectura_ia.get("estrategias_evolutivas", {})
        est_cards = ""
        for k, (tit, col) in titulos_dim.items():
            clave_ia = {
                "fotosintesis": "fotosintesis",
                "agua": "gestion_agua",
                "viento": "adaptacion_viento",
                "niebla": "microclima_e_intercepcion",
            }[k]
            bl = est.get(clave_ia, {})
            est_cards += f"""
            <div class="card" style="border-left-color:{col};">
                <div class="card-kicker" style="color:{col};">{_esc(tit)}</div>
                <p>{_esc(bl.get('estrategia', ''))}</p>
                <p class="muted"><strong>Vínculo morfométrico:</strong> {_esc(bl.get('vinculo_morfometrico', ''))}</p>
            </div>
            """
        princ_ia = "".join(
            f"<li><strong>{_esc(p['principio'])}:</strong> {_esc(p['aplicacion_potencial'])}</li>"
            for p in lectura_ia.get("principios_biomimeticos", [])
        )
        bloque_ia_html = f"""
        <div class="page-break"></div>
        <h2>3. Síntesis Botánica y Biomimética Híbrida ({_esc(lectura_ia.get('origen_analisis'))})</h2>
        <div class="meta-strip">
            <div><strong>Estructura:</strong> {_esc(ident['tipo_estructura'])}</div>
            <div><strong>Arquitectura:</strong> {_esc(ident['arquitectura_copa'])}</div>
            <div><strong>Grupo funcional:</strong> {_esc(ident['posible_grupo_funcional'])}</div>
            <div><strong>Taxonomía tentativa:</strong> {_esc(ident['taxonomia_tentativa'])}</div>
        </div>
        <h3>Rasgos Botánicos Observados en Imagen</h3>
        <ul>{rasgos_li}</ul>
        <h3>Estrategias Evolutivas Integradas</h3>
        <div class="grid-2">{est_cards}</div>
        <h3>Transferencia Biomimética a Ingeniería y Gestión Hídrica</h3>
        <ul>{princ_ia}</ul>
        """

    return f"""<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="utf-8" />
<title>Ficha Morfométrica y Biomimética — SIHCLI-POTER</title>
<style>
  @page {{ size: A4 portrait; margin: 14mm; }}
  * {{ box-sizing: border-box; }}
  body {{
    font-family: 'Segoe UI', -apple-system, BlinkMacSystemFont, Roboto, Arial, sans-serif;
    color: #0f172a; background: #f8fafc; margin: 0; padding: 24px; line-height: 1.48;
  }}
  .sheet {{
    max-width: 960px; margin: 0 auto; background: #ffffff; padding: 28px 32px;
    border-radius: 10px; box-shadow: 0 2px 12px rgba(15, 23, 42, 0.08);
  }}
  header {{
    border-bottom: 2px solid #0f766e; padding-bottom: 12px; margin-bottom: 18px;
    display: flex; justify-content: space-between; align-items: flex-end; gap: 16px;
  }}
  h1 {{ margin: 0; font-size: 1.45rem; color: #0f172a; }}
  .subtitle {{ color: #475569; font-size: 0.9rem; margin-top: 4px; }}
  .badge {{ background: #ecfdf5; color: #065f46; border: 1px solid #a7f3d0; padding: 4px 10px; border-radius: 999px; font-size: 0.78rem; font-weight: 600; }}
  h2 {{ font-size: 1.12rem; color: #0f766e; border-bottom: 1px solid #e2e8f0; padding-bottom: 5px; margin-top: 22px; }}
  h3 {{ font-size: 0.98rem; color: #1e293b; margin-top: 14px; margin-bottom: 6px; }}
  .img-grid {{ display: grid; grid-template-columns: 1fr 1fr; gap: 16px; margin: 14px 0; }}
  .img-box {{ border: 1px solid #e2e8f0; border-radius: 8px; padding: 8px; text-align: center; background: #f8fafc; }}
  .img-box img {{ max-width: 100%; max-height: 280px; object-fit: contain; border-radius: 4px; }}
  .caption {{ font-size: 0.8rem; color: #475569; margin-top: 6px; }}
  .kpi-grid {{ display: grid; grid-template-columns: repeat(5, 1fr); gap: 10px; margin: 14px 0; }}
  .kpi {{ border: 1px solid #e2e8f0; border-radius: 8px; padding: 10px; background: #f8fafc; text-align: center; }}
  .kpi-lbl {{ font-size: 0.72rem; text-transform: uppercase; color: #64748b; font-weight: 600; }}
  .kpi-val {{ font-size: 1.15rem; font-weight: 700; color: #0f172a; margin-top: 4px; }}
  .kpi-sub {{ font-size: 0.74rem; color: #0f766e; margin-top: 2px; }}
  .grid-2 {{ display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }}
  .card {{ border: 1px solid #e2e8f0; border-left: 4px solid #0f766e; border-radius: 6px; padding: 12px; background: #fff; break-inside: avoid; }}
  .card-kicker {{ font-size: 0.72rem; text-transform: uppercase; font-weight: 700; letter-spacing: 0.04em; }}
  .card-title {{ font-size: 0.95rem; font-weight: 600; margin: 3px 0 6px 0; }}
  .card p {{ margin: 0 0 6px 0; font-size: 0.86rem; color: #334155; }}
  .muted {{ color: #64748b !important; font-size: 0.82rem !important; }}
  .alert-box {{ background: #fffbeb; border: 1px solid #fde68a; border-left: 4px solid #d97706; border-radius: 6px; padding: 10px 14px; font-size: 0.85rem; margin: 12px 0; }}
  .meta-strip {{ display: grid; grid-template-columns: repeat(2, 1fr); gap: 8px; background: #f1f5f9; padding: 10px 14px; border-radius: 6px; font-size: 0.86rem; }}
  ul {{ margin: 6px 0 12px 0; padding-left: 20px; font-size: 0.88rem; }}
  li {{ margin-bottom: 5px; }}
  footer {{ margin-top: 24px; border-top: 1px solid #e2e8f0; padding-top: 10px; font-size: 0.78rem; color: #64748b; display: flex; justify-content: space-between; }}
  .print-btn {{ margin-bottom: 12px; text-align: right; }}
  .print-btn button {{ background: #0f766e; color: #fff; border: none; padding: 8px 16px; border-radius: 6px; cursor: pointer; font-weight: 600; }}
  .page-break {{ page-break-before: always; }}
  @media print {{
    body {{ background: #fff; padding: 0; }}
    .sheet {{ box-shadow: none; padding: 0; max-width: none; }}
    .print-btn {{ display: none; }}
  }}
</style>
</head>
<body>
<div class="sheet">
  <div class="print-btn"><button onclick="window.print()">Imprimir / Guardar como PDF</button></div>
  <header>
    <div>
      <h1>Ficha de Morfometría Fractal y Biomímesis Vegetal</h1>
      <div class="subtitle">SIHCLI-POTER · Muestra: <strong>{_esc(nombre_muestra)}</strong> · Territorio: <strong>{_esc(territorio)}</strong> ({_esc(zona_vida)})</div>
    </div>
    <div class="badge">Generado: {_esc(fecha_str)}</div>
  </header>

  <div class="img-grid">
    <div class="img-box">
      <img src="data:image/png;base64,{b64_orig}" alt="Imagen original" />
      <div class="caption">Fotografía analizada ({m['dimensiones_px'][0]}×{m['dimensiones_px'][1]} px)</div>
    </div>
    <div class="img-box">
      <img src="data:image/png;base64,{b64_over}" alt="Esqueleto topológico" />
      <div class="caption">Silueta, eje medial (cian) y nodos de bifurcación (ámbar) · Modo: {_esc(m['modo_segmentacion'])}</div>
    </div>
  </div>

  <h2>1. Morfometría Medida (Capa Determinística 2D)</h2>
  <div class="kpi-grid">
    <div class="kpi"><div class="kpi-lbl">Dimensión Fractal</div><div class="kpi-val">{_fmt(m['dimension_fractal_2d'])}</div><div class="kpi-sub">R² = {_fmt(m['r2_ajuste'])}</div></div>
    <div class="kpi"><div class="kpi-lbl">Lacunaridad (Λ)</div><div class="kpi-val">{_fmt(m['lacunaridad_media'])}</div><div class="kpi-sub">Rugosidad = {_fmt(m['rugosidad_borde'])}</div></div>
    <div class="kpi"><div class="kpi-lbl">Porosidad Óptica</div><div class="kpi-val">{_fmt(m['porosidad_optica_pct'], '%')}</div><div class="kpi-sub">Asimetría = {_fmt(m['asimetria_copa'])}</div></div>
    <div class="kpi"><div class="kpi-lbl">Horton-Strahler</div><div class="kpi-val">Orden {_fmt(m['orden_strahler_max'])}</div><div class="kpi-sub">Rb = {_fmt(m['relacion_bifurcacion_rb'])}</div></div>
    <div class="kpi"><div class="kpi-lbl">Regla Da Vinci</div><div class="kpi-val">ρ = {_fmt(m['razon_davinci_mediana'])}</div><div class="kpi-sub">Ángulo ≈ {_fmt(m['angulo_mediano_deg'], '°')}</div></div>
  </div>
  {bloque_alertas}

  <h2>2. Lectura Evolutiva y Puente Ecohidrológico</h2>
  <div class="grid-2">{filas_dim}</div>
  <h3>Principios Biomiméticos Identificados</h3>
  <ul>{bloque_principios}</ul>
  <div class="meta-strip">
    <div><strong>Densidad dosel sugerida:</strong> {puente['densidad_dosel_pct']}%</div>
    <div><strong>LAI proxy estimado:</strong> {puente['lai_proxy_estimado']}</div>
    <div><strong>Complejidad de ramas (PTAP):</strong> {puente['iteraciones_ramas_sugeridas']} niveles</div>
    <div><strong>Ángulo equivalente (PTAP):</strong> {_esc(puente['angulo_ramas_label'])}</div>
  </div>

  {bloque_ia_html}

  <footer>
    <span>SIHCLI-POTER · Biodiversidad y Servicios Ecosistémicos</span>
    <span>Métricas calculadas sobre proyección 2D (D₂D ∈ [1.0, 2.0])</span>
  </footer>
</div>
</body>
</html>"""


# ==============================================================================
# 3. RENDERIZADO DE TARJETAS EJECUTIVAS DE LA CAPA MULTIMODAL
# ==============================================================================
def _render_tarjetas_biomimesis_ia(lectura_ia: Dict[str, Any]) -> None:
    ident = lectura_ia["identificacion_visual"]
    cal = lectura_ia["calidad_y_limitaciones"]
    origen = lectura_ia.get("origen_analisis", "analisis_hibrido")

    st.caption(
        f"Origen de lectura: `{origen}` · Confianza global: **{cal['nivel_confianza_global'].upper()}**"
    )

    c1, c2, c3, c4 = st.columns(4)
    c1.markdown(_tarjeta_html("Estructura", ident["tipo_estructura"].replace("_", " ").capitalize(), "", "#0f766e"), unsafe_allow_html=True)
    c2.markdown(_tarjeta_html("Arquitectura de copa", ident["arquitectura_copa"], "", "#0f766e"), unsafe_allow_html=True)
    c3.markdown(_tarjeta_html("Grupo funcional", ident["posible_grupo_funcional"], "", "#0f766e"), unsafe_allow_html=True)
    c4.markdown(_tarjeta_html("Taxonomía tentativa", ident["taxonomia_tentativa"], "", "#0f766e"), unsafe_allow_html=True)


    rasgos = lectura_ia.get("rasgos_botanicos_observados", [])
    if rasgos:
        st.markdown("##### 🔍 Rasgos Botánicos Observados en la Fotografía")
        colores_conf = {"alta": "#15803d", "media": "#b45309", "baja": "#64748b"}
        cols_r = st.columns(2)
        for idx, r in enumerate(rasgos):
            col_badge = colores_conf.get(r["confianza"], "#475569")
            with cols_r[idx % 2]:
                st.markdown(
                    _tarjeta_html(
                        f"Rasgo · Confianza {r['confianza']}",
                        r["rasgo"],
                        r["evidencia_visual"],
                        acento=col_badge,
                    ),
                    unsafe_allow_html=True,
                )

    est = lectura_ia.get("estrategias_evolutivas", {})
    st.markdown("##### 🧬 Estrategias Evolutivas Integradas (Imagen + Morfometría)")
    e_col1, e_col2 = st.columns(2)
    bloques = [
        ("fotosintesis", "Fotosíntesis y Luz", "#15803d", e_col1),
        ("gestion_agua", "Hidráulica y Gestión del Agua", "#0369a1", e_col2),
        ("adaptacion_viento", "Adaptación al Viento", "#b45309", e_col1),
        ("microclima_e_intercepcion", "Niebla y Microclima", "#0f766e", e_col2),
    ]
    for clave, titulo, acento, contenedor in bloques:
        bl = est.get(clave, {})
        cuerpo = f"{bl.get('estrategia', '')} — Vínculo medido: {bl.get('vinculo_morfometrico', '')}"
        with contenedor:
            st.markdown(
                _tarjeta_html(titulo, "Síntesis evolutiva", cuerpo, acento=acento),
                unsafe_allow_html=True,
            )

    principios = lectura_ia.get("principios_biomimeticos", [])
    if principios:
        st.markdown("##### 🛠️ Soluciones Naturales y Biomímesis Aplicable")
        for p in principios:
            st.markdown(
                _tarjeta_html(
                    "Principio biomimético",
                    p["principio"],
                    p["aplicacion_potencial"],
                    acento="#4f46e5",
                ),
                unsafe_allow_html=True,
            )

    if cal.get("advertencias"):
        with st.expander("Notas de incertidumbre y límites de lectura 2D", expanded=False):
            for adv in cal["advertencias"]:
                st.markdown(f"- {adv}")


# ==============================================================================
# 4. COMPONENTE PRINCIPAL DE LA PESTAÑA (AISLADO EN @st.fragment)
# ==============================================================================
@_fragment_compat
def render_tab_morfometria_fractal(
    nombre_territorio: str = "Territorio Activo",
    zona_vida_dominante: str = "No determinada",
) -> None:
    """
    Renderiza el Laboratorio de Morfometría Fractal, Ramificación y Biomímesis.
    Encapsulado en @st.fragment para interacciones instantáneas sin recargar
    rasters ni mapas Folium de la página principal.
    """
    st.subheader("🔬 Laboratorio de Morfometría Fractal, Ramificación y Biomímesis")
    st.caption(
        "Mide la dimensión fractal proyectada (D₂D), lacunaridad, red de Horton-Strahler y regla "
        "de Da Vinci a partir de una fotografía vegetal, e integra visión multimodal para traducir "
        "su arquitectura en estrategias evolutivas y parámetros ecohidrológicos."
    )

    with st.expander("📘 Guía rápida para tomar y calibrar la fotografía", expanded=False):
        st.markdown(
            "- **Modo Contraluz (recomendado para ramificación):** Fotografía el árbol o rama contra "
            "el cielo claro o sobre un fondo uniforme para maximizar la precisión de Horton-Strahler y Da Vinci.\n"
            "- **Modo Campo / Bosque (ExG + HSV):** Úsalo si detrás del árbol hay vegetación, suelos o edificaciones; "
            "combínalo con el **Recorte de encuadre (ROI)** para aislar el ejemplar objetivo.\n"
            "- **Rigor 2D:** Una fotografía proyecta un volumen 3D sobre un plano, por lo que $D_{2D}$ oscila "
            "entre **1.0** (línea) y **2.0** (plano completamente ocupado)."
        )

    # --- Entrada de fotografía o muestra sintética de calibración ---
    col_up, col_demo = st.columns([3, 1.2], vertical_alignment="bottom")
    with col_up:
        archivo = st.file_uploader(
            "Carga una fotografía de árbol, rama, hoja o planta (JPG, PNG, WEBP)",
            type=["jpg", "jpeg", "png", "webp"],
            key="fractal_lab_uploader",
        )
    with col_demo:
        if st.button("🌳 Cargar árbol de prueba (Da Vinci)", key="fractal_btn_demo", width="stretch"):
            img_demo = _crear_arbol_sintetico_benchmark(size=512, depth=6, angle_deg=28.0)
            st.session_state["fractal_demo_bytes"] = _pil_a_bytes_png(img_demo)
            st.session_state["fractal_demo_name"] = "Arbol_Calibracion_DaVinci.png"

    if archivo is not None:
        image_bytes = archivo.getvalue()
        nombre_muestra = archivo.name
    elif st.session_state.get("fractal_demo_bytes"):
        image_bytes = st.session_state["fractal_demo_bytes"]
        nombre_muestra = st.session_state.get("fractal_demo_name", "Muestra_Demo.png")
    else:
        st.info(
            "Sube una fotografía vegetal o haz clic en **Cargar árbol de prueba (Da Vinci)** "
            "para probar el motor morfométrico de inmediato."
        )
        return

    img_hash = hashlib.md5(image_bytes).hexdigest()[:12]

    # --- Panel de controles de segmentación y recorte ---
    st.markdown("##### ⚙️ Calibración de Segmentación")
    c_mod1, c_mod2, c_mod3 = st.columns([1.4, 1.4, 1.2])
    with c_mod1:
        modo_label = st.radio(
            "Modo de extracción de silueta:",
            ["Contraluz / Fondo uniforme", "Campo / Bosque (ExG + HSV)"],
            horizontal=True,
            key="fractal_modo_radio",
        )
    modo_seg = "campo_vegetacion" if "Campo" in modo_label else "contraluz"

    usar_otsu = True
    umbral_manual = 0.50
    invertir_mascara = True
    sensibilidad_verde = 0.06
    saturacion_min = 0.14
    incluir_tronco_oscuro = True

    if modo_seg == "contraluz":
        with c_mod2:
            usar_otsu = st.checkbox("Umbral automático (Otsu)", value=True, key="fractal_otsu_chk")
            umbral_manual = st.slider(
                "Umbral manual de luminancia",
                0.05,
                0.95,
                0.50,
                0.01,
                disabled=usar_otsu,
                key="fractal_umbral_sld",
            )
        with c_mod3:
            invertir_mascara = st.checkbox(
                "Silueta oscura sobre fondo claro",
                value=True,
                key="fractal_inv_chk",
            )
            min_obj = st.slider(
                "Filtro de ruido (px mín.)",
                16,
                256,
                64,
                16,
                key="fractal_min_obj",
            )
    else:
        with c_mod2:
            sensibilidad_verde = st.slider(
                "Sensibilidad índice verde (ExG)",
                -0.05,
                0.25,
                0.06,
                0.01,
                key="fractal_exg_sld",
            )
            saturacion_min = st.slider(
                "Saturación mínima (HSV)",
                0.05,
                0.50,
                0.14,
                0.02,
                key="fractal_sat_sld",
            )
        with c_mod3:
            incluir_tronco_oscuro = st.checkbox(
                "Incluir fuste / ramas leñosas oscuras",
                value=True,
                key="fractal_tronco_chk",
            )
            min_obj = st.slider(
                "Filtro de ruido (px mín.)",
                16,
                256,
                64,
                16,
                key="fractal_min_obj_campo",
            )

    recorte_rel: Optional[Tuple[float, float, float, float]] = None
    with st.expander("✂️ Recorte de encuadre opcional (ROI)", expanded=False):
        usar_roi = st.checkbox("Activar recorte de región de interés", value=False, key="fractal_roi_chk")
        if usar_roi:
            r1, r2 = st.columns(2)
            rx = r1.slider("Rango horizontal (izq → der)", 0.0, 1.0, (0.05, 0.95), 0.02, key="fractal_roi_x")
            ry = r2.slider("Rango vertical (arriba → abajo)", 0.0, 1.0, (0.05, 0.95), 0.02, key="fractal_roi_y")
            recorte_rel = (float(rx[0]), float(ry[0]), float(rx[1]), float(ry[1]))

    # --- Ejecución cacheada del motor determinístico ---
    with st.spinner("Extrayendo silueta, esqueleto topológico, Box-Counting y red de ramificación..."):
        res = _ejecutar_motor_cacheado(
            image_bytes=image_bytes,
            modo_segmentacion=modo_seg,
            usar_otsu=usar_otsu,
            umbral_manual=umbral_manual,
            invertir_mascara=invertir_mascara,
            sensibilidad_verde=sensibilidad_verde,
            saturacion_min=saturacion_min,
            incluir_tronco_oscuro=incluir_tronco_oscuro,
            min_tamano_objeto=min_obj,
            recorte_relativo=recorte_rel,
        )

    m = res["metricas"]
    m_comp = res["metricas_compactas"]
    diag = res["diagnostico"]
    puente = res["puente_ecohidrologico"]

    # --- Comparativa visual Original vs Esqueleto (tamaño compacto y estable ante cualquier zoom) ---
    b64_orig = _array_a_base64_png(res["arr_rgb"])
    b64_over = _array_a_base64_png(res["overlay"])
    cap_orig = f"Original ({m['dimensiones_px'][0]}×{m['dimensiones_px'][1]} px)"
    cap_over = (
        f"Esqueleto medial (cian) y {m['nodos_bifurcacion']} bifurcaciones (ámbar) · "
        f"Cobertura máscara: {m['cobertura_mascara_pct']}%"
    )
    st.markdown(
        f'<div style="display:grid;grid-template-columns:1fr 1fr;gap:14px;max-width:780px;margin:6px auto 14px auto;">'
        f'<div style="border:1px solid #e2e8f0;border-radius:8px;padding:8px;background:#f8fafc;text-align:center;">'
        f'<img src="data:image/png;base64,{b64_orig}" style="height:260px;max-width:100%;width:auto;object-fit:contain;border-radius:4px;" />'
        f'<div style="font-size:0.78rem;color:#475569;margin-top:6px;">{_esc(cap_orig)}</div></div>'
        f'<div style="border:1px solid #e2e8f0;border-radius:8px;padding:8px;background:#f8fafc;text-align:center;">'
        f'<img src="data:image/png;base64,{b64_over}" style="height:260px;max-width:100%;width:auto;object-fit:contain;border-radius:4px;" />'
        f'<div style="font-size:0.78rem;color:#475569;margin-top:6px;">{_esc(cap_over)}</div></div>'
        f'</div>',
        unsafe_allow_html=True,
    )

    if diag["alertas_calidad"]:
        st.warning(
            "**Observaciones de calibración:** " + " | ".join(diag["alertas_calidad"])
        )

    # ==========================================================================
    # BLOQUE 1: MORFOMETRÍA MEDIDA (KPIs + GRÁFICOS)
    # ==========================================================================
    st.markdown("### 1. Morfometría Medida (Capa Determinística 2D)")
    k1, k2, k3, k4, k5 = st.columns(5)
    k1.metric(
        "Dimensión Fractal (D₂D)",
        f"{m['dimension_fractal_2d']:.3f}" if m["dimension_fractal_2d"] is not None else "N/D",
        f"R² = {m['r2_ajuste']:.4f}" if m["r2_ajuste"] is not None else None,
    )
    k2.metric(
        "Lacunaridad (Λ)",
        f"{m['lacunaridad_media']:.2f}" if m["lacunaridad_media"] is not None else "N/D",
        f"Rugosidad {m['rugosidad_borde']:.2f}",
    )
    k3.metric(
        "Porosidad óptica",
        f"{m['porosidad_optica_pct']:.1f}%",
        f"Asimetría {m['asimetria_copa']:.2f}",
    )
    k4.metric(
        "Horton-Strahler",
        f"Orden {m['orden_strahler_max']}",
        f"Rb = {m['relacion_bifurcacion_rb']:.2f}" if m["relacion_bifurcacion_rb"] is not None else "Sin Rb",
    )
    k5.metric(
        "Regla Da Vinci (ρ)",
        f"{m['razon_davinci_mediana']:.2f}" if m["razon_davinci_mediana"] is not None else "N/D",
        f"Ángulo ≈ {m['angulo_mediano_deg']:.1f}°" if m["angulo_mediano_deg"] is not None else None,
    )

    g1, g2 = st.columns(2)
    with g1:
        if m["escalas"]:
            x_vals = np.array(m["log_inv_eps"])
            y_vals = np.array(m["log_n"])
            y_fit = m["pendiente"] * x_vals + m["intercepto"]

            fig_bc = go.Figure()
            fig_bc.add_trace(
                go.Scatter(
                    x=x_vals,
                    y=y_vals,
                    mode="markers",
                    name="Conteo observado",
                    marker=dict(size=8, color="#0f766e"),
                )
            )
            fig_bc.add_trace(
                go.Scatter(
                    x=x_vals,
                    y=y_fit,
                    mode="lines",
                    name=f"Ajuste lineal (D₂D = {m['dimension_fractal_2d']:.3f})",
                    line=dict(color="#f59e0b", width=2.5, dash="dash"),
                )
            )
            fig_bc.update_layout(
                title=f"Curva Log-Log de Box-Counting (R² = {m['r2_ajuste']:.4f})",
                xaxis_title="ln(1 / ε)",
                yaxis_title="ln N(ε)",
                height=340,
                margin=dict(l=20, r=20, t=42, b=20),
                legend=dict(orientation="h", y=-0.22),
            )
            st.plotly_chart(fig_bc, width="stretch")

    with g2:
        if m["angulos_lista"]:
            fig_ang = go.Figure(
                data=[
                    go.Histogram(
                        x=m["angulos_lista"],
                        nbinsx=14,
                        marker_color="#0284c7",
                        name="Ángulos (°)",
                    )
                ]
            )
            if m["angulo_mediano_deg"] is not None:
                fig_ang.add_vline(
                    x=m["angulo_mediano_deg"],
                    line_dash="dot",
                    line_color="#dc2626",
                    annotation_text=f"Mediana {m['angulo_mediano_deg']}°",
                )
            fig_ang.update_layout(
                title=f"Distribución de Ángulos de Bifurcación ({len(m['angulos_lista'])} nodos)",
                xaxis_title="Ángulo interno entre ramas hijas (°)",
                yaxis_title="Frecuencia",
                height=340,
                margin=dict(l=20, r=20, t=42, b=20),
            )
            st.plotly_chart(fig_ang, width="stretch")
        elif m.get("conteo_ordenes_strahler"):
            ord_items = sorted(m["conteo_ordenes_strahler"].items())
            fig_ord = go.Figure(
                data=[
                    go.Bar(
                        x=[f"Orden {k}" for k, _ in ord_items],
                        y=[v for _, v in ord_items],
                        marker_color="#0f766e",
                    )
                ]
            )
            fig_ord.update_layout(
                title="Jerarquía de Ramas (Horton-Strahler)",
                xaxis_title="Orden",
                yaxis_title="Segmentos",
                height=340,
                margin=dict(l=20, r=20, t=42, b=20),
            )
            st.plotly_chart(fig_ord, width="stretch")
        else:
            st.info("No se detectaron suficientes bifurcaciones limpias para graficar ángulos.")

    # ==========================================================================
    # BLOQUE 2: MATRIZ ECOFISIOLÓGICA DETERMINÍSTICA
    # ==========================================================================
    st.markdown("### 2. Lectura Evolutiva y Biomimética (Matriz Determinística)")
    dims = diag["dimensiones"]
    d_c1, d_c2 = st.columns(2)
    with d_c1:
        st.markdown(
            _tarjeta_html(
                "Eficiencia fotosintética",
                dims["fotosintesis"]["categoria"],
                dims["fotosintesis"]["interpretacion"],
                acento="#15803d",
            ),
            unsafe_allow_html=True,
        )
        st.markdown(
            _tarjeta_html(
                "Adaptación al viento y aerodinámica",
                dims["viento"]["categoria"],
                dims["viento"]["interpretacion"],
                acento="#b45309",
            ),
            unsafe_allow_html=True,
        )
    with d_c2:
        st.markdown(
            _tarjeta_html(
                "Hidráulica y economía del agua",
                dims["agua"]["categoria"],
                dims["agua"]["interpretacion"],
                acento="#0369a1",
            ),
            unsafe_allow_html=True,
        )
        st.markdown(
            _tarjeta_html(
                "Intercepción de niebla y microclima",
                dims["niebla"]["categoria"],
                dims["niebla"]["interpretacion"],
                acento="#0f766e",
            ),
            unsafe_allow_html=True,
        )

    if diag["reglas_combinatorias"]:
        st.markdown("**Reglas combinatorias activadas:**")
        for r_txt in diag["reglas_combinatorias"]:
            st.markdown(f"- {r_txt}")

    # ==========================================================================
    # BLOQUE 3: CAPA HÍBRIDA MULTIMODAL (GEMINI VISION + MÉTRICAS)
    # ==========================================================================
    st.divider()
    st.markdown("### 3. Diagnóstico Botánico Profundo (Visión Multimodal + Métricas)")

    api_key = _obtener_gemini_api_key()
    estado_ia = verificar_disponibilidad_ia(api_key)
    clave_cache_ia = f"fractal_ia_res_{img_hash}"

    c_ia_btn, c_ia_info = st.columns([1.4, 2.6], vertical_alignment="center")
    with c_ia_btn:
        ejecutar_ia = st.button(
            "✨ Ejecutar lectura botánica híbrida",
            type="primary",
            key="fractal_btn_ia_hibrida",
            width="stretch",
        )
    with c_ia_info:
        if estado_ia["disponible"]:
            st.caption(
                f"Motor listo: `{MODELO_DEFAULT}` (inyecta las métricas medidas como hechos inmutables)."
            )
        else:
            st.caption(f"Modo local disponible: {estado_ia['detalle']}")

    if ejecutar_ia:
        with st.spinner("Integrando rasgos visuales botánicos con la morfometría calculada..."):
            lectura_ia, meta_ia = ejecutar_lectura_biomimetica(
                image_input=image_bytes,
                metricas_compactas=m_comp,
                diagnostico_deterministico=diag,
                api_key=api_key,
                contexto_territorial={
                    "territorio": nombre_territorio,
                    "zona_vida": zona_vida_dominante,
                },
                permitir_respaldo_local=True,
            )
            st.session_state[clave_cache_ia] = lectura_ia
            if meta_ia["exito_ia"]:
                st.success("Lectura botánica multimodal completada y validada contra métricas 2D.")
            else:
                st.info(f"Se generó síntesis en modo respaldo determinístico ({meta_ia['mensaje']}).")

    lectura_guardada = st.session_state.get(clave_cache_ia)
    if lectura_guardada:
        _render_tarjetas_biomimesis_ia(lectura_guardada)

    # ==========================================================================
    # BLOQUE 4: PUENTE ECOHIDROLÓGICO Y EXPORTACIÓN (HTML-PDF + JSON)
    # ==========================================================================
    st.divider()
    st.markdown("### 4. Puente Ecohidrológico y Exportación")

    p1, p2, p3, p4 = st.columns(4)
    p1.metric("Densidad dosel sugerida", f"{puente['densidad_dosel_pct']:.0f}%")
    p2.metric("LAI proxy estimado", f"{puente['lai_proxy_estimado']:.2f}")
    p3.metric("Ramificación (PTAP)", f"Nivel {puente['iteraciones_ramas_sugeridas']}")
    p4.metric("Ángulo (PTAP)", puente["angulo_ramas_label"].split(" ")[0])

    puente_activo = st.session_state.get("bio_fractal_bridge")
    if puente_activo:
        st.success(
            f"Puente activo con **{puente_activo['muestra']}** "
            f"(D₂D={puente_activo['dimension_fractal_2d']}, densidad={puente_activo['densidad_dosel_pct']:.0f}%, "
            f"ramificación={puente_activo['iteraciones_ramas_sugeridas']}). "
            "Los simuladores *Retención del Dosel* y *Bosque a PTAP* ya pueden aplicar esta arquitectura."
        )

    c_act1, c_act2, c_act3 = st.columns(3)
    with c_act1:
        if st.button(
            "🔌 Enviar arquitectura a Retención del Dosel y Bosque a PTAP",
            key="fractal_btn_puente_eco",
            width="stretch",
        ):
            st.session_state["bio_fractal_bridge"] = {
                "muestra": nombre_muestra,
                "dimension_fractal_2d": m_comp["dimension_fractal_2d"],
                "porosidad_optica_pct": m_comp["porosidad_optica_pct"],
                "angulo_mediano_deg": m_comp["angulo_mediano_deg"],
                **puente,
            }
            _rerun_app_safe()

    html_report = construir_reporte_html_imprimible(
        resultado=res,
        nombre_muestra=nombre_muestra,
        territorio=nombre_territorio,
        zona_vida=zona_vida_dominante,
        lectura_ia=lectura_guardada,
    )
    payload_json = {
        "muestra": nombre_muestra,
        "territorio": nombre_territorio,
        "zona_vida_holdridge": zona_vida_dominante,
        "morfometria": m_comp,
        "diagnostico_deterministico": diag,
        "puente_ecohidrologico": puente,
        "lectura_multimodal": lectura_guardada,
    }
    base_name = os.path.splitext(nombre_muestra)[0].replace(" ", "_")

    with c_act2:
        st.download_button(
            label="🖨️ Descargar Ficha Imprimible (HTML → PDF)",
            data=html_report.encode("utf-8"),
            file_name=f"Ficha_Fractal_{base_name}.html",
            mime="text/html",
            key="fractal_dl_html",
            width="stretch",
        )
    with c_act3:
        st.download_button(
            label="💾 Descargar Perfil Morfométrico (JSON)",
            data=json.dumps(payload_json, ensure_ascii=False, indent=2).encode("utf-8"),
            file_name=f"Morfometria_{base_name}.json",
            mime="application/json",
            key="fractal_dl_json",
            width="stretch",
        )

    # ==========================================================================
    # BLOQUE 5: REGISTRO GEOLOCALIZADO Y CATÁLOGO EN SUPABASE POSTGIS
    # ==========================================================================
    _render_bloque_supabase_postgis(
        resultado=res,
        image_bytes=image_bytes,
        img_hash=img_hash,
        nombre_muestra=nombre_muestra,
        nombre_territorio=nombre_territorio,
        zona_vida_dominante=zona_vida_dominante,
        lectura_ia=lectura_guardada,
    )


# ==============================================================================
# 5. REGISTRO GEOLOCALIZADO Y CATÁLOGO EN SUPABASE POSTGIS
# ==============================================================================
def _render_bloque_supabase_postgis(
    resultado: Dict[str, Any],
    image_bytes: bytes,
    img_hash: str,
    nombre_muestra: str,
    nombre_territorio: str,
    zona_vida_dominante: str,
    lectura_ia: Optional[Dict[str, Any]] = None,
) -> None:
    """Renderiza el formulario de guardado PostGIS (con EXIF GPS) y el mapa catálogo."""
    from modules.fractal_db import (
        eliminar_ficha_fractal_postgis,
        extraer_gps_exif,
        guardar_ficha_fractal_postgis,
        listar_fichas_fractales_postgis,
        obtener_centroide_territorio,
        obtener_ddl_sql_postgis,
    )

    st.divider()
    st.markdown("### 5. Registro Geolocalizado en Supabase PostGIS")

    gps_exif = extraer_gps_exif(image_bytes)
    lat_cent, lon_cent = obtener_centroide_territorio(st.session_state.get("aleph_poligono"))

    if gps_exif["encontrado"]:
        lat_init = float(gps_exif["lat"])
        lon_init = float(gps_exif["lon"])
        alt_init = float(gps_exif["altitud_msnm"]) if gps_exif["altitud_msnm"] is not None else 0.0
        origen_def = "EXIF_GPS"
        st.success(
            f"📍 **GPS detectado en la fotografía (EXIF):** Lat `{lat_init:.6f}`, Lon `{lon_init:.6f}`"
            + (f", Alt `{alt_init:.1f} m`" if alt_init > 0 else "")
        )
    else:
        lat_init = float(lat_cent)
        lon_init = float(lon_cent)
        alt_init = 0.0
        origen_def = "Centroide_Territorio"
        st.caption(
            f"La imagen no incluye coordenadas EXIF GPS. Se precargó el centroide de **{nombre_territorio}** "
            f"(`{lat_init:.5f}, {lon_init:.5f}`); puedes ajustar latitud y longitud manualmente."
        )

    tax_sugerida = ""
    if lectura_ia:
        t_ia = str(lectura_ia.get("identificacion_visual", {}).get("taxonomia_tentativa", "")).strip()
        if t_ia and "no concluyente" not in t_ia.lower() and "requiere capa" not in t_ia.lower():
            tax_sugerida = t_ia

    with st.form(key=f"form_guardar_postgis_{img_hash}", clear_on_submit=False):
        f1, f2, f3 = st.columns([1.4, 1.0, 1.0])
        especie_lbl = f1.text_input(
            "Especie o etiqueta de campo:",
            value=tax_sugerida or os.path.splitext(nombre_muestra)[0],
            placeholder="Ej. Quercus humboldtii (Roble andino)",
        )
        lat_in = f2.number_input("Latitud (WGS84):", value=lat_init, format="%.6f", step=0.0005)
        lon_in = f3.number_input("Longitud (WGS84):", value=lon_init, format="%.6f", step=0.0005)

        f4, f5, f6 = st.columns([0.9, 1.1, 1.8])
        alt_in = f4.number_input("Altitud (m.s.n.m., 0=N/D):", min_value=0.0, max_value=6000.0, value=alt_init, step=10.0)
        observador_in = f5.text_input("Observador / Equipo:", value="", placeholder="Ej. CuencaVerde / PIRAGUA")
        notas_in = f6.text_input("Notas de campo:", value="", placeholder="Ej. Borde de quebrada, dosel sano")

        enviar_pg = st.form_submit_button(
            "💾 Guardar ficha geolocalizada en Supabase PostGIS",
            type="primary",
            width="stretch",
        )

    if enviar_pg:
        origen_final = (
            origen_def
            if (abs(lat_in - lat_init) < 1e-5 and abs(lon_in - lon_init) < 1e-5)
            else "Manual"
        )
        nivel_escala = str(st.session_state.get("aleph_escala", ""))
        with st.spinner("Guardando registro espacial en Supabase PostGIS..."):
            ok, msg, _ = guardar_ficha_fractal_postgis(
                resultado=resultado,
                nombre_muestra=nombre_muestra,
                territorio=nombre_territorio,
                nivel_escala=nivel_escala,
                zona_vida=zona_vida_dominante,
                latitud=lat_in,
                longitud=lon_in,
                altitud_msnm=alt_in if alt_in > 0 else None,
                origen_coordenadas=origen_final,
                especie_o_etiqueta=especie_lbl,
                observador=observador_in,
                notas_campo=notas_in,
                lectura_ia=lectura_ia,
            )
        if ok:
            st.success(f"✅ {msg}")
        else:
            st.error(msg)
            with st.expander("📋 Script SQL DDL para ejecutar en Supabase SQL Editor"):
                st.code(obtener_ddl_sql_postgis("extensions"), language="sql")

    # --- Catálogo territorial de fichas guardadas ---
    with st.expander("🗺️ Catálogo Georreferenciado de Fichas Fractales (Supabase PostGIS)", expanded=False):
        c_cat1, c_cat2 = st.columns([2, 1])
        with c_cat1:
            alcance = st.radio(
                "Alcance de consulta:",
                [f"Solo {nombre_territorio}", "Todos los territorios"],
                horizontal=True,
                key="fractal_cat_alcance",
            )
        with c_cat2:
            st.button("🔄 Actualizar catálogo", key="fractal_cat_refresh", width="stretch")

        filtro_terr = nombre_territorio if alcance.startswith("Solo ") else None
        df_cat, err_cat = listar_fichas_fractales_postgis(territorio=filtro_terr, limite=200)

        if err_cat:
            st.warning(f"No fue posible consultar el catálogo en Supabase: {err_cat}")
        elif df_cat.empty:
            st.info("Aún no hay fichas fractales registradas para este filtro. Guarda la primera arriba.")
        else:
            m_c1, m_c2, m_c3, m_c4 = st.columns(4)
            m_c1.metric("Fichas guardadas", f"{len(df_cat):,}")
            d_prom = df_cat["dimension_fractal_2d"].dropna().mean()
            m_c2.metric("D₂D promedio", f"{d_prom:.3f}" if not np.isnan(d_prom) else "N/D")
            p_prom = df_cat["porosidad_optica_pct"].dropna().mean()
            m_c3.metric("Porosidad promedio", f"{p_prom:.1f}%" if not np.isnan(p_prom) else "N/D")
            dv_prom = df_cat["razon_davinci_mediana"].dropna().mean()
            m_c4.metric("Da Vinci (ρ) promedio", f"{dv_prom:.2f}" if not np.isnan(dv_prom) else "N/D")

            df_map = df_cat.dropna(subset=["latitud", "longitud"]).copy()
            if not df_map.empty:
                df_map["etiqueta_mapa"] = (
                    df_map["especie_o_etiqueta"].fillna(df_map["nombre_muestra"]).astype(str)
                    + " | D₂D="
                    + df_map["dimension_fractal_2d"].round(3).astype(str)
                    + " | Poros="
                    + df_map["porosidad_optica_pct"].round(1).astype(str)
                    + "%"
                )
                c_lat_m = float(df_map["latitud"].mean())
                c_lon_m = float(df_map["longitud"].mean())

                if hasattr(go, "Scattermap"):
                    fig_m = go.Figure(
                        go.Scattermap(
                            lat=df_map["latitud"],
                            lon=df_map["longitud"],
                            mode="markers",
                            marker=dict(
                                size=12,
                                color=df_map["dimension_fractal_2d"].fillna(1.5),
                                colorscale="Viridis",
                                showscale=True,
                                colorbar=dict(title="D₂D"),
                            ),
                            text=df_map["etiqueta_mapa"],
                            hoverinfo="text",
                        )
                    )
                    fig_m.update_layout(
                        map=dict(style="open-street-map", center=dict(lat=c_lat_m, lon=c_lon_m), zoom=10),
                        height=360,
                        margin=dict(l=0, r=0, t=10, b=0),
                    )
                else:
                    fig_m = go.Figure(
                        go.Scattermapbox(
                            lat=df_map["latitud"],
                            lon=df_map["longitud"],
                            mode="markers",
                            marker=dict(
                                size=12,
                                color=df_map["dimension_fractal_2d"].fillna(1.5),
                                colorscale="Viridis",
                                showscale=True,
                                colorbar=dict(title="D₂D"),
                            ),
                            text=df_map["etiqueta_mapa"],
                            hoverinfo="text",
                        )
                    )
                    fig_m.update_layout(
                        mapbox=dict(style="open-street-map", center=dict(lat=c_lat_m, lon=c_lon_m), zoom=10),
                        height=360,
                        margin=dict(l=0, r=0, t=10, b=0),
                    )
                st.plotly_chart(fig_m, width="stretch")

            cols_vista = [
                c
                for c in [
                    "id",
                    "creado_en",
                    "territorio",
                    "especie_o_etiqueta",
                    "dimension_fractal_2d",
                    "r2_ajuste",
                    "porosidad_optica_pct",
                    "orden_strahler_max",
                    "razon_davinci_mediana",
                    "lai_proxy_estimado",
                    "taxonomia_tentativa",
                    "latitud",
                    "longitud",
                    "observador",
                ]
                if c in df_cat.columns
            ]
            st.dataframe(df_cat[cols_vista], width="stretch", hide_index=True)

            c_dl, c_del = st.columns([1.5, 1.5], vertical_alignment="bottom")
            with c_dl:
                st.download_button(
                    "📥 Exportar catálogo PostGIS (CSV)",
                    data=df_cat.to_csv(index=False).encode("utf-8"),
                    file_name="catalogo_fichas_fractales_postgis.csv",
                    mime="text/csv",
                    key="fractal_cat_csv",
                    width="stretch",
                )
            with c_del:
                ids_disp = df_cat["id"].tolist()
                id_sel = st.selectbox("Eliminar registro de prueba (ID):", options=ids_disp, key="fractal_del_id")
                if st.button("🗑️ Eliminar ficha seleccionada", key="fractal_btn_del", width="stretch"):
                    ok_d, msg_d = eliminar_ficha_fractal_postgis(int(id_sel))
                    if ok_d:
                        st.success(msg_d)
                    else:
                        st.error(msg_d)
