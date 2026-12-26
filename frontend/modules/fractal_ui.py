# frontend/modules/fractal_ui.py
"""
Fase 4B — Interfaz Integral de la Fractaloteca Territorial y Natural (SIHCLI-POTER)
para la pestaña '4. Laboratorio Ecohidrológico y Biomímesis' de 04_🍃_Biodiversidad.py.

Retrocompatible al 100% con la firma:
    render_tab_morfometria_fractal(nombre_territorio=..., zona_vida_dominante=...)

Incluye 4 vistas aisladas en @st.fragment:
  1. Laboratorio de Análisis (9 tipologías, 4 modos de segmentación, calibración de
     escala física en 3 modos, Rosa de Orientaciones, lectura multimodal adaptativa,
     puente ecohidrológico, exportación HTML->PDF, JSON y paquete GIS/GraphML .ZIP).
  2. Explorador Fractaloteca (filtros multidimensionales, mapa por tipología,
     galería con miniaturas Base64 y reclasificación en Supabase PostGIS).
  3. Atlas Comparativo (D₂D vs. Λ, escala física logarítmica vs. D₂D, boxplots y
     comparador lado a lado de 2 a 4 fichas con radar y rosa superpuesta).
  4. Cuadernos de Sesión (agrupación y exportación consolidada HTML->PDF / GeoJSON).
"""

from __future__ import annotations

import base64
import hashlib
import html
import io
import json
import os
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import plotly.graph_objects as go
import streamlit as st
from PIL import Image

from modules.biomimesis_ai import (
    MODELO_DEFAULT,
    construir_etiquetas_ui,
    ejecutar_lectura_biomimetica,
    verificar_disponibilidad_ia,
)
from modules.fractal_engine import (
    _crear_arbol_sintetico_benchmark,
    crear_patron_calibracion,
    ejecutar_analisis_fractal_completo,
    generar_lectura_cientifica_integrada,
)
from modules import fractal_exporter as fx
from modules import fractal_taxonomy as ft
from modules import fractaloteca_ui as ft_ui
from modules import fractal_aleph_ingest as fai
from modules import fractal_manual_ui as fman
from modules import fractal_map_viewer as fmv
from modules import fractal_hydro_risk_ui as fhr_ui
from modules import fractal_library_ui as flib_ui

# Compatibilidad segura con versiones de Streamlit anteriores a 1.37
_fragment_compat = getattr(st, "fragment", lambda fn: fn)

PATRONES_DEMO = {
    "arbol_davinci": {
        "label": "🌳 Árbol de Da Vinci (ρ=1.00)",
        "archivo": "Arbol_Calibracion_DaVinci.png",
        "tipologia": "vegetacion",
        "subtipo": "arbol_completo",
        "modo_seg": "contraluz",
        "unidad": "m",
        "ancho": 15.0,
    },
    "red_drenaje_sintetica": {
        "label": "🌊 Cuenca / Red Fluvial (OCN)",
        "archivo": "Cuenca_Sintetica_OCN.png",
        "tipologia": "hidrologia",
        "subtipo": "cuenca_dendritica",
        "modo_seg": "red_lineal",
        "unidad": "km",
        "ancho": 12.0,
    },
    "malla_urbana_sintetica": {
        "label": "🏙️ Trama Urbana + Parque",
        "archivo": "Trama_Urbana_Sintetica.png",
        "tipologia": "urbano",
        "subtipo": "trama_vial",
        "modo_seg": "contraluz",
        "unidad": "km",
        "ancho": 2.0,
    },
    "red_fracturas_sintetica": {
        "label": "🏔️ Sistema Conjugado Diaclasas",
        "archivo": "Diaclasas_Sinteticas.png",
        "tipologia": "relieve",
        "subtipo": "diaclasas_afloramiento",
        "modo_seg": "contraluz",
        "unidad": "m",
        "ancho": 6.0,
    },
}

MODOS_SEG_OPCIONES = [
    ("contraluz", "Contraluz / Fondo uniforme (Otsu)"),
    ("campo_vegetacion", "Campo / Bosque (ExG + HSV)"),
    ("red_lineal", "Red lineal / Filamentos (Sato-Ridge)"),
    ("bordes_estructurales", "Bordes / Lineamientos (Canny)"),
]

FUENTES_CAPTURA = [
    "campo_foto",
    "dron",
    "satelite",
    "mapa_sig",
    "microscopio",
    "sintetico",
]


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
    try:
        st.rerun(scope="app")
    except TypeError:
        st.rerun()


def _array_a_base64_png(arr_rgb: np.ndarray) -> str:
    img = Image.fromarray(arr_rgb.astype(np.uint8))
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def _array_a_bytes_png(arr_rgb: np.ndarray) -> bytes:
    img = Image.fromarray(arr_rgb.astype(np.uint8))
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def _pil_a_bytes_png(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _obtener_tamano_imagen(image_bytes: bytes) -> Tuple[int, int]:
    """Devuelve (ancho_px, alto_px) escalado a max_dim=512 para calibración previa."""
    img = Image.open(io.BytesIO(image_bytes))
    w, h = img.size
    escala = min(1.0, 512.0 / float(max(w, h, 1)))
    return max(1, int(round(w * escala))), max(1, int(round(h * escala)))


@st.cache_data(show_spinner=False, max_entries=16)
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
    tipologia: str,
    subtipo: str,
    sigma_ridge_max: float,
    canny_sigma: float,
    cal_unidad: str,
    cal_modo: str,
    cal_ancho_val: Optional[float],
    cal_ref_val: Optional[float],
    cal_ref_frac: Optional[float],
    cal_bbox_wgs84: Optional[Tuple[float, float, float, float]],
) -> Dict[str, Any]:
    """Ejecuta el motor multitipología con caché estrictamente hasheable."""
    img_pil = Image.open(io.BytesIO(image_bytes))
    w_est, h_est = _obtener_tamano_imagen(image_bytes)
    if recorte_relativo is not None:
        rx0, ry0, rx1, ry1 = recorte_relativo
        w0, h0 = img_pil.size
        rw = max(32.0, w0 * abs(rx1 - rx0))
        rh = max(32.0, h0 * abs(ry1 - ry0))
        sc = min(1.0, 512.0 / max(rw, rh))
        w_est, h_est = max(1, int(round(rw * sc))), max(1, int(round(rh * sc)))

    cal = ft.construir_calibracion_escala(
        dimensiones_px=(w_est, h_est),
        unidad=cal_unidad,
        modo_calibracion=cal_modo,
        ancho_escena_val=cal_ancho_val,
        referencia_val=cal_ref_val,
        referencia_fraccion_ancho=cal_ref_frac,
        bbox_wgs84=cal_bbox_wgs84,
    )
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
        tipologia=tipologia,
        subtipo=subtipo,
        calibracion_escala=cal,
        sigma_ridge_max=sigma_ridge_max,
        canny_sigma=canny_sigma,
    )


def _esc(texto: Any) -> str:
    return html.escape(str(texto if texto is not None else ""))


def _fmt_val(val: Any, dec: int = 2, suf: str = "") -> str:
    if val is None:
        return "N/D"
    try:
        f = float(val)
        if np.isnan(f) or np.isinf(f):
            return "N/D"
        return f"{f:,.{dec}f}{suf}"
    except Exception:
        return str(val)


def _tarjeta_html(titulo: str, subtitulo: str, cuerpo: str = "", acento: str = "#1f7a5c") -> str:
    cuerpo_html = (
        f'<div style="font-size:0.89rem;color:#334155;line-height:1.5;margin-top:6px;">{_esc(cuerpo)}</div>'
        if str(cuerpo or "").strip()
        else ""
    )
    return (
        f'<div style="border:1px solid #e2e8f0;border-left:4px solid {acento};border-radius:8px;'
        f'padding:12px 15px;background-color:#ffffff;margin-bottom:10px;'
        f'box-shadow:0 1px 3px rgba(15,23,42,0.05);">'
        f'<div style="font-size:0.73rem;text-transform:uppercase;letter-spacing:0.04em;color:{acento};font-weight:700;">'
        f'{_esc(titulo)}</div>'
        f'<div style="font-size:0.97rem;font-weight:600;color:#0f172a;margin-top:3px;">'
        f'{_esc(subtitulo)}</div>'
        f'{cuerpo_html}</div>'
    )


def _obtener_kpi_especifico_tipologia(tip_id: str, m: Dict[str, Any]) -> Tuple[str, str, str]:
    """Devuelve (titulo, valor, subtexto) para el 5° KPI según la tipología."""
    if tip_id == "vegetacion":
        val = f"ρ = {m['razon_davinci_mediana']:.2f}" if m.get("razon_davinci_mediana") is not None else "N/D"
        sub = f"Ángulo ≈ {m['angulo_mediano_deg']:.1f}°" if m.get("angulo_mediano_deg") is not None else "Sin ángulo"
        return "Regla Da Vinci (ρ)", val, sub
    if tip_id == "hidrologia":
        val = _fmt_val(m.get("sinuosidad_media"), 3)
        sub = f"Azimut {m['azimut_dominante_deg']:.1f}°" if m.get("azimut_dominante_deg") is not None else "Isotrópica"
        return "Sinuosidad media", val, sub
    if tip_id == "urbano":
        val = _fmt_val(m.get("entropia_orientacion"), 3)
        sub = f"{m.get('n_ciclos_cerrados', 0)} manzanas/ciclos"
        return "Entropía vial (H)", val, sub
    if tip_id == "relieve":
        val = _fmt_val(m.get("anisotropia_direccional"), 3)
        sub = f"Azimut {m['azimut_dominante_deg']:.1f}°" if m.get("azimut_dominante_deg") is not None else "Sin azimut"
        return "Anisotropía (R)", val, sub
    if tip_id in ("suelos", "biologia"):
        val = _fmt_val(m.get("indice_anastomosis"), 3)
        sub = f"{m.get('n_ciclos_cerrados', 0)} bucles cerrados"
        return "Anastomosis / Bucles", val, sub
    if tip_id == "atmosfera":
        val = _fmt_val(m.get("rugosidad_borde"), 2)
        sub = f"Porosidad {m.get('porosidad_optica_pct', 0.0):.1f}%"
        return "Complejidad (P/√A)", val, sub
    if tip_id == "paisaje":
        val = _fmt_val(m.get("anisotropia_direccional"), 3)
        sub = f"Rugosidad {m.get('rugosidad_borde', 0.0):.2f}"
        return "Orientación paisaje", val, sub
    val = _fmt_val(m.get("r2_ajuste"), 4)
    return "Exactitud R²", val, f"Error std: {_fmt_val(m.get('error_estandar_df'), 4)}"


# ==============================================================================
# 2. GENERADOR DE FICHA EJECUTIVA AUTOCONTENIDA (HTML -> PDF MULTITIPOLOGÍA)
# ==============================================================================
def construir_reporte_html_imprimible(
    resultado: Dict[str, Any],
    nombre_muestra: str,
    territorio: str,
    zona_vida: str,
    lectura_ia: Optional[Dict[str, Any]] = None,
    tipologia: Optional[str] = None,
    subtipo: Optional[str] = None,
    sesion_coleccion: str = "",
    lectura_dfi: Optional[Dict[str, Any]] = None,
) -> str:
    """Genera un archivo HTML autocontenido (@media print A4, Base64 + SVG inline)."""
    m_full = resultado.get("metricas", {})
    m = resultado["metricas_compactas"]
    me = resultado.get("metricas_escaladas") or m.get("metricas_escaladas") or {}
    diag = resultado["diagnostico"]
    puente = resultado["puente_ecohidrologico"]

    tip_eff = str(tipologia or m.get("tipologia") or diag.get("tipologia") or "vegetacion").lower()
    tip_info = ft.obtener_tipologia(tip_eff)
    sub_eff = subtipo or m.get("subtipo") or ft.obtener_subtipo(tip_eff)["id"]
    sub_info = ft.obtener_subtipo(tip_eff, sub_eff)
    color_dom = tip_info["color_hex"]

    b64_orig = _array_a_base64_png(resultado["arr_rgb"])
    b64_over = _array_a_base64_png(resultado["overlay"])
    svg_rosa = ft_ui.construir_svg_rosa_orientaciones(
        m_full.get("rosa_orientaciones") or [], color=color_dom, size=145
    )
    fecha_str = datetime.now().strftime("%Y-%m-%d %H:%M")

    k5_lbl, k5_val, k5_sub = _obtener_kpi_especifico_tipologia(tip_eff, m)

    dims = diag.get("dimensiones", {})
    filas_dim = ""
    titulos_legacy = {
        "fotosintesis": ("Eficiencia Fotosintética", "#15803d"),
        "agua": ("Hidráulica y Economía del Agua", "#0369a1"),
        "viento": ("Aerodinámica y Viento", "#b45309"),
        "niebla": ("Intercepción de Niebla y Microclima", "#0f766e"),
    }
    for k, d in dims.items():
        if not isinstance(d, dict):
            continue
        leg = titulos_legacy.get(k, (k.replace("_", " ").capitalize(), color_dom))
        tit = d.get("titulo") or leg[0]
        col = d.get("acento") or leg[1]
        filas_dim += f"""
        <div class="card" style="border-left-color:{col};">
            <div class="card-kicker" style="color:{col};">{_esc(tit)}</div>
            <div class="card-title">{_esc(d.get('categoria', ''))}</div>
            <p>{_esc(d.get('interpretacion', ''))}</p>
        </div>
        """

    if me.get("escala_calibrada"):
        bloque_escala_html = f"""
        <div class="meta-strip" style="margin-top:10px;border-left:4px solid {color_dom};">
            <div><strong>{_esc(me['nombre_metrica_densidad'])}:</strong> {me['densidad_red_dominio']:.3f} {_esc(me['unidad_densidad'])}</div>
            <div><strong>Longitud total de red:</strong> {me['longitud_total_red']:.3f} {_esc(me['unidad'])}</div>
            <div><strong>Área envolvente (dominio):</strong> {me['area_dominio_hull']:.3f} {_esc(me['unidad_area'])}</div>
            <div><strong>Ancho escena calibrado:</strong> {me['ancho_escena_u']:.3f} {_esc(me['unidad'])} · {m.get('n_segmentos_red', 0)} segmentos / {m.get('n_ciclos_cerrados', 0)} ciclos</div>
        </div>
        """
    else:
        bloque_escala_html = (
            f"<div class='meta-strip' style='margin-top:10px;'>"
            f"<div><strong>Escala física:</strong> Sin calibrar (métricas adimensionales y en píxeles)</div>"
            f"<div><strong>Topología:</strong> {m.get('n_segmentos_red', 0)} segmentos · {m.get('n_ciclos_cerrados', 0)} ciclos cerrados · Azimut {_fmt_val(m.get('azimut_dominante_deg'), 1, '°')}</div>"
            f"</div>"
        )

    bloque_alertas = ""
    if diag.get("alertas_calidad"):
        items_a = "".join(f"<li>{_esc(a)}</li>" for a in diag["alertas_calidad"])
        bloque_alertas = f"""
        <div class="alert-box">
            <strong>Observaciones de calidad morfométrica ({_esc(diag['calidad_global'].upper())}):</strong>
            <ul>{items_a}</ul>
        </div>
        """

    bloque_principios = "".join(
        f"<li><strong>{_esc(p.get('principio'))}:</strong> {_esc(p.get('aplicacion') or p.get('aplicacion_potencial'))}</li>"
        for p in diag.get("principios_biomimeticos", [])
    )

    puente_html = ""
    if tip_eff == "vegetacion":
        puente_html = f"""
        <div class="meta-strip" style="margin-top:12px;">
            <div><strong>Densidad dosel sugerida:</strong> {puente['densidad_dosel_pct']}%</div>
            <div><strong>LAI proxy estimado:</strong> {puente['lai_proxy_estimado']}</div>
            <div><strong>Complejidad de ramas (PTAP):</strong> {puente['iteraciones_ramas_sugeridas']} niveles</div>
            <div><strong>Ángulo equivalente (PTAP):</strong> {_esc(puente['angulo_ramas_label'])}</div>
        </div>
        """

    bloque_ia_html = ""
    if lectura_ia:
        etq_ui = lectura_ia.get("etiquetas_ui") or construir_etiquetas_ui(tip_eff)
        li_i = etq_ui["labels_ident"]
        li_d = etq_ui["labels_dim"]
        ident = lectura_ia["identificacion_visual"]
        rasgos_li = "".join(
            f"<li><strong>{_esc(r['rasgo'])}</strong> ({_esc(r['confianza'])}): {_esc(r['evidencia_visual'])}</li>"
            for r in lectura_ia.get("rasgos_botanicos_observados", [])
        )
        est = lectura_ia.get("estrategias_evolutivas", {})
        est_cards = ""
        for clave_ia in ("fotosintesis", "gestion_agua", "adaptacion_viento", "microclima_e_intercepcion"):
            tit_d, col_d = li_d.get(clave_ia, (clave_ia, color_dom))
            bl = est.get(clave_ia, {})
            est_cards += f"""
            <div class="card" style="border-left-color:{col_d};">
                <div class="card-kicker" style="color:{col_d};">{_esc(tit_d)}</div>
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
        <h2>3. Síntesis Híbrida Multimodal ({_esc(lectura_ia.get('origen_analisis'))})</h2>
        <div class="meta-strip">
            <div><strong>{_esc(li_i['tipo_estructura'])}:</strong> {_esc(ident['tipo_estructura'])}</div>
            <div><strong>{_esc(li_i['arquitectura_copa'])}:</strong> {_esc(ident['arquitectura_copa'])}</div>
            <div><strong>{_esc(li_i['posible_grupo_funcional'])}:</strong> {_esc(ident['posible_grupo_funcional'])}</div>
            <div><strong>{_esc(li_i['taxonomia_tentativa'])}:</strong> {_esc(ident['taxonomia_tentativa'])}</div>
        </div>
        <h3>{_esc(etq_ui['titulo_rasgos'])}</h3>
        <ul>{rasgos_li}</ul>
        <h3>{_esc(etq_ui['titulo_estrategias'])}</h3>
        <div class="grid-2">{est_cards}</div>
        <h3>{_esc(etq_ui['titulo_biomimesis'])}</h3>
        <ul>{princ_ia}</ul>
        """

    bloque_dfi_html = ""
    if lectura_dfi and lectura_dfi.get("bloques"):
        items_dfi = "".join(
            f"<div style='margin-bottom:7px;font-size:0.84rem;color:#1e293b;'>"
            f"<strong style='color:{b.get('acento', color_dom)};'>{_esc(b.get('icono', ''))} {_esc(b.get('titulo', ''))}:</strong> "
            f"{_esc(b.get('texto', ''))}</div>"
            for b in lectura_dfi["bloques"]
        )
        bloque_dfi_html = (
            f"<div style='background:#f0fdfa;border:1px solid #99f6e4;border-left:5px solid {color_dom};"
            f"border-radius:8px;padding:12px 15px;margin:10px 0 14px 0;break-inside:avoid;'>"
            f"<div style='font-size:0.78rem;font-weight:700;text-transform:uppercase;color:{color_dom};margin-bottom:6px;'>"
            f"🧠 {_esc(lectura_dfi.get('titulo', 'Lectura Científica Integrada (DFI)'))}</div>"
            f"{items_dfi}</div>"
        )

    ses_txt = f" · Sesión: <strong>{_esc(sesion_coleccion)}</strong>" if sesion_coleccion.strip() else ""

    return f"""<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="utf-8" />
<title>Ficha Fractaloteca ({_esc(tip_info['nombre'])}) — SIHCLI-POTER</title>
<style>
  @page {{ size: A4 portrait; margin: 13mm; }}
  * {{ box-sizing: border-box; }}
  body {{
    font-family: 'Segoe UI', -apple-system, BlinkMacSystemFont, Roboto, Arial, sans-serif;
    color: #0f172a; background: #f8fafc; margin: 0; padding: 24px; line-height: 1.46;
  }}
  .sheet {{
    max-width: 980px; margin: 0 auto; background: #ffffff; padding: 26px 30px;
    border-radius: 10px; box-shadow: 0 2px 12px rgba(15, 23, 42, 0.08);
  }}
  header {{
    border-bottom: 3px solid {color_dom}; padding-bottom: 12px; margin-bottom: 16px;
    display: flex; justify-content: space-between; align-items: flex-end; gap: 16px;
  }}
  h1 {{ margin: 0; font-size: 1.38rem; color: #0f172a; }}
  .subtitle {{ color: #475569; font-size: 0.87rem; margin-top: 4px; }}
  .badge {{ background: {color_dom}16; color: {color_dom}; border: 1px solid {color_dom}55; padding: 4px 10px; border-radius: 999px; font-size: 0.76rem; font-weight: 700; white-space: nowrap; }}
  h2 {{ font-size: 1.08rem; color: {color_dom}; border-bottom: 1px solid #e2e8f0; padding-bottom: 4px; margin-top: 20px; }}
  h3 {{ font-size: 0.96rem; color: #1e293b; margin-top: 14px; margin-bottom: 6px; }}
  .img-grid {{ display: grid; grid-template-columns: 1.15fr 1.15fr 0.7fr; gap: 12px; margin: 12px 0; align-items: stretch; }}
  .img-box {{ border: 1px solid #e2e8f0; border-radius: 8px; padding: 8px; text-align: center; background: #f8fafc; display: flex; flex-direction: column; justify-content: center; align-items: center; }}
  .img-box img {{ max-width: 100%; max-height: 230px; object-fit: contain; border-radius: 4px; }}
  .caption {{ font-size: 0.76rem; color: #475569; margin-top: 6px; }}
  .kpi-grid {{ display: grid; grid-template-columns: repeat(5, 1fr); gap: 9px; margin: 12px 0; }}
  .kpi {{ border: 1px solid #e2e8f0; border-radius: 8px; padding: 9px; background: #f8fafc; text-align: center; }}
  .kpi-lbl {{ font-size: 0.69rem; text-transform: uppercase; color: #64748b; font-weight: 700; }}
  .kpi-val {{ font-size: 1.10rem; font-weight: 700; color: #0f172a; margin-top: 3px; }}
  .kpi-sub {{ font-size: 0.72rem; color: {color_dom}; margin-top: 2px; }}
  .grid-2 {{ display: grid; grid-template-columns: 1fr 1fr; gap: 11px; }}
  .card {{ border: 1px solid #e2e8f0; border-left: 4px solid {color_dom}; border-radius: 6px; padding: 11px; background: #fff; break-inside: avoid; }}
  .card-kicker {{ font-size: 0.70rem; text-transform: uppercase; font-weight: 700; letter-spacing: 0.04em; }}
  .card-title {{ font-size: 0.93rem; font-weight: 600; margin: 3px 0 5px 0; }}
  .card p {{ margin: 0 0 5px 0; font-size: 0.84rem; color: #334155; }}
  .muted {{ color: #64748b !important; font-size: 0.80rem !important; }}
  .alert-box {{ background: #fffbeb; border: 1px solid #fde68a; border-left: 4px solid #d97706; border-radius: 6px; padding: 9px 13px; font-size: 0.83rem; margin: 10px 0; }}
  .meta-strip {{ display: grid; grid-template-columns: repeat(2, 1fr); gap: 8px; background: #f1f5f9; padding: 9px 13px; border-radius: 6px; font-size: 0.84rem; }}
  ul {{ margin: 6px 0 10px 0; padding-left: 20px; font-size: 0.86rem; }}
  li {{ margin-bottom: 4px; }}
  footer {{ margin-top: 20px; border-top: 1px solid #e2e8f0; padding-top: 9px; font-size: 0.74rem; color: #64748b; display: flex; justify-content: space-between; gap: 10px; }}
  .print-btn {{ margin-bottom: 10px; text-align: right; }}
  .print-btn button {{ background: {color_dom}; color: #fff; border: none; padding: 8px 16px; border-radius: 6px; cursor: pointer; font-weight: 600; }}
  .page-break {{ page-break-before: always; }}
  @media print {{ body {{ background: #fff; padding: 0; }} .sheet {{ box-shadow: none; padding: 0; max-width: none; }} .print-btn {{ display: none; }} }}
</style>
</head>
<body>
<div class="sheet">
  <div class="print-btn"><button onclick="window.print()">🖨️ Imprimir / Guardar como PDF</button></div>
  <header>
    <div>
      <h1>{_esc(tip_info['icono'])} Ficha Fractaloteca — {_esc(tip_info['nombre'])}</h1>
      <div class="subtitle">Subtipo: <strong>{_esc(sub_info['nombre'])}</strong> · Muestra: <strong>{_esc(nombre_muestra)}</strong> · Territorio: <strong>{_esc(territorio)}</strong> ({_esc(zona_vida)}){ses_txt}</div>
    </div>
    <div class="badge">SIHCLI-POTER · {_esc(fecha_str)}</div>
  </header>

  <div class="img-grid">
    <div class="img-box">
      <img src="data:image/png;base64,{b64_orig}" alt="Imagen original" />
      <div class="caption">Imagen analizada ({m['dimensiones_px'][0]}×{m['dimensiones_px'][1]} px)</div>
    </div>
    <div class="img-box">
      <img src="data:image/png;base64,{b64_over}" alt="Esqueleto topológico" />
      <div class="caption">Esqueleto (cian) y bifurcaciones (ámbar) · {_esc(m['modo_segmentacion'])}</div>
    </div>
    <div class="img-box">
      {svg_rosa}
      <div class="caption">Rosa axial · Az {_fmt_val(m.get('azimut_dominante_deg'), 1, '°')}</div>
    </div>
  </div>

  <h2>1. Morfometría, Topología y Escala Física (Capa Determinística 2D)</h2>
  <div class="kpi-grid">
    <div class="kpi"><div class="kpi-lbl">Dimensión Fractal</div><div class="kpi-val">{_fmt_val(m.get('dimension_fractal_2d'), 4)}</div><div class="kpi-sub">R² = {_fmt_val(m.get('r2_ajuste'), 4)}</div></div>
    <div class="kpi"><div class="kpi-lbl">Lacunaridad (Λ)</div><div class="kpi-val">{_fmt_val(m.get('lacunaridad_media'), 3)}</div><div class="kpi-sub">Rugosidad = {_fmt_val(m.get('rugosidad_borde'), 2)}</div></div>
    <div class="kpi"><div class="kpi-lbl">Porosidad Óptica</div><div class="kpi-val">{_fmt_val(m.get('porosidad_optica_pct'), 1, '%')}</div><div class="kpi-sub">Asimetría = {_fmt_val(m.get('asimetria_copa'), 3)}</div></div>
    <div class="kpi"><div class="kpi-lbl">Horton–Strahler</div><div class="kpi-val">Orden {_fmt_val(m.get('orden_strahler_max'), 0)}</div><div class="kpi-sub">Rb = {_fmt_val(m.get('relacion_bifurcacion_rb'), 3)}</div></div>
    <div class="kpi"><div class="kpi-lbl">{_esc(k5_lbl)}</div><div class="kpi-val">{_esc(k5_val)}</div><div class="kpi-sub">{_esc(k5_sub)}</div></div>
  </div>
  {bloque_escala_html}
  {bloque_alertas}

  <h2>2. Interpretación Científica y Transferencia Biomimética</h2>
  {bloque_dfi_html}
  <div class="grid-2">{filas_dim}</div>
  <h3>Principios y Aplicaciones Identificadas</h3>
  <ul>{bloque_principios}</ul>
  {puente_html}
  {bloque_ia_html}

  <footer>
    <span>SIHCLI-POTER · Referentes: {_esc(tip_info['referentes'])}</span>
    <span>Proyección 2D (D₂D ∈ [1.0, 2.0])</span>
  </footer>
</div>
</body>
</html>"""


# ==============================================================================
# 3. RENDERIZADO DE TARJETAS MULTIMODAL ADAPTATIVAS (9 DOMINIOS)
# ==============================================================================
def _render_tarjetas_biomimesis_ia(lectura_ia: Dict[str, Any], tip_id: str) -> None:
    ident = lectura_ia["identificacion_visual"]
    cal = lectura_ia["calidad_y_limitaciones"]
    origen = lectura_ia.get("origen_analisis", "analisis_hibrido")
    etq_ui = lectura_ia.get("etiquetas_ui") or construir_etiquetas_ui(tip_id)
    li_i = etq_ui["labels_ident"]
    li_d = etq_ui["labels_dim"]
    color_dom = ft.obtener_tipologia(tip_id)["color_hex"]

    st.caption(
        f"Origen de lectura: `{origen}` · Confianza global: **{cal['nivel_confianza_global'].upper()}**"
    )

    c1, c2, c3, c4 = st.columns(4)
    c1.markdown(_tarjeta_html(li_i["tipo_estructura"], ident["tipo_estructura"].replace("_", " ").capitalize(), "", color_dom), unsafe_allow_html=True)
    c2.markdown(_tarjeta_html(li_i["arquitectura_copa"], ident["arquitectura_copa"], "", color_dom), unsafe_allow_html=True)
    c3.markdown(_tarjeta_html(li_i["posible_grupo_funcional"], ident["posible_grupo_funcional"], "", color_dom), unsafe_allow_html=True)
    c4.markdown(_tarjeta_html(li_i["taxonomia_tentativa"], ident["taxonomia_tentativa"], "", color_dom), unsafe_allow_html=True)

    rasgos = lectura_ia.get("rasgos_botanicos_observados", [])
    if rasgos:
        st.markdown(f"##### 🔍 {etq_ui['titulo_rasgos']}")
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
    st.markdown(f"##### 🧬 {etq_ui['titulo_estrategias']}")
    e_col1, e_col2 = st.columns(2)
    for idx, clave in enumerate(("fotosintesis", "gestion_agua", "adaptacion_viento", "microclima_e_intercepcion")):
        titulo, acento = li_d.get(clave, (clave, color_dom))
        bl = est.get(clave, {})
        cuerpo = f"{bl.get('estrategia', '')} — Vínculo medido: {bl.get('vinculo_morfometrico', '')}"
        with (e_col1 if idx % 2 == 0 else e_col2):
            st.markdown(_tarjeta_html(titulo, "Síntesis integrada", cuerpo, acento=acento), unsafe_allow_html=True)

    principios = lectura_ia.get("principios_biomimeticos", [])
    if principios:
        st.markdown(f"##### 🛠️ {etq_ui['titulo_biomimesis']}")
        for p in principios:
            st.markdown(
                _tarjeta_html(
                    "Principio / Aplicación",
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
# 4. APLICACIÓN DE PATRÓN DEMO ANTES DE INSTANCIAR WIDGETS
# ==============================================================================
def _activar_patron_demo(pat_key: str) -> None:
    cfg = PATRONES_DEMO[pat_key]
    img_demo = crear_patron_calibracion(pat_key, size=512)
    st.session_state["fractal_demo_bytes"] = _pil_a_bytes_png(img_demo)
    st.session_state["fractal_demo_name"] = cfg["archivo"]
    st.session_state["fractal_active_source"] = "demo"
    st.session_state["ft_lab_tipologia"] = cfg["tipologia"]
    st.session_state[f"ft_lab_subtipo_{cfg['tipologia']}"] = cfg["subtipo"]
    st.session_state["fractal_modo_sel"] = cfg["modo_seg"]
    st.session_state["ft_cal_modo"] = "Ancho real de la escena"
    st.session_state["ft_cal_unidad"] = cfg["unidad"]
    st.session_state["ft_cal_ancho"] = float(cfg["ancho"])
    st.session_state["ft_last_fuente"] = "sintetico"
    st.session_state["ft_etiqueta_sugerida_ingesta"] = ""
    st.session_state["fractal_roi_chk"] = False


def _activar_patron_desde_taller(pat_key: str) -> None:
    _activar_patron_demo(pat_key)
    st.session_state["fractaloteca_vista_activa"] = "🔬 Laboratorio de Análisis"


def _cambiar_vista_fractaloteca(nombre_vista: str) -> None:
    st.session_state["fractaloteca_vista_activa"] = nombre_vista


def _aplicar_sugerencia_subtipo(tip_id: str, sub_id: str) -> None:
    """Aplica el modo de segmentación y escala típica sugeridos para la sub-escala elegida."""
    sub_info = ft.obtener_subtipo(tip_id, sub_id)
    st.session_state["fractal_modo_sel"] = sub_info["segmentacion_sugerida"]
    if st.session_state.get("ft_cal_modo") != "BBox georreferenciado (WGS84)":
        st.session_state["ft_cal_modo"] = "Ancho real de la escena"
        st.session_state["ft_cal_unidad"] = sub_info["unidad_default"]
        st.session_state["ft_cal_ancho"] = float(sub_info["ancho_tipico"])


def _construir_nota_subescala(tip_id: str, sub_info: Dict[str, Any], m: Dict[str, Any], me: Dict[str, Any]) -> str:
    """Genera una síntesis determinística contextualizada específicamente a la Sub-escala elegida."""
    sub_id = sub_info["id"]
    d2 = m.get("dimension_fractal_2d")
    sinu = m.get("sinuosidad_media")
    rb = m.get("relacion_bifurcacion_rb")
    cic = int(m.get("n_ciclos_cerrados", 0) or 0)
    aniso = m.get("anisotropia_direccional")
    ent = m.get("entropia_orientacion")
    dd = me.get("densidad_red_dominio") if me.get("escala_calibrada") else None
    u_dd = me.get("unidad_densidad", "")

    notas = {
        "cuenca_dendritica": (
            f"En cuencas dendríticas típicas (litología homogénea) se espera anisotropía baja (R<0.30; medida: {_fmt_val(aniso, 2)}) "
            f"y Rb entre 3.0 y 5.0 (medido: {_fmt_val(rb, 2)})."
        ),
        "red_paralela_enrejada": (
            f"En redes paralelas o enrejadas por control estructural/pendiente fuerte se espera anisotropía elevada (R>0.35; medida: {_fmt_val(aniso, 2)}), "
            f"entropía direccional baja (H={_fmt_val(ent, 2)}) y cauces rectilíneos (sinuosidad={_fmt_val(sinu, 3)})."
        ),
        "microcuenca_quebrada": (
            f"En microcuencas y quebradas andinas de alta pendiente predominan cauces encajonados de baja sinuosidad (<1.15; medida: {_fmt_val(sinu, 3)}) "
            f"y respuesta torrencial rápida"
            + (f" (Dd medida: {dd:.2f} {u_dd})." if dd is not None else ".")
        ),
        "meandro_cauce": (
            f"En cauces meándricos o trenzados el indicador diagnóstico clave es la sinuosidad (>1.25; medida: {_fmt_val(sinu, 3)}) "
            f"y la presencia de islas/barras cerradas ({cic} ciclos detectados)."
        ),
        "delta_humedal": (
            f"En deltas y complejos de humedales destacan los canales distributarios anastomosados (ciclos cerrados={cic}) "
            f"y alta ocupación fractal del plano (D₂D={_fmt_val(d2, 3)})."
        ),
    }
    if sub_id in notas:
        return notas[sub_id]

    dens_txt = f" · {me.get('nombre_metrica_densidad', 'Densidad')}: {dd:.2f} {u_dd}" if dd is not None else ""
    return (
        f"Contexto activo: {sub_info['nombre']} (escala típica {sub_info['ancho_tipico']} {sub_info['unidad_default']}, "
        f"modo sugerido `{sub_info['segmentacion_sugerida']}`). Métricas medidas sobre la imagen actual: "
        f"D₂D={_fmt_val(d2, 3)}, R={_fmt_val(aniso, 2)}, H={_fmt_val(ent, 2)}, ciclos={cic}{dens_txt}. "
        "Nota: los índices geométricos son invariantes de los píxeles; la sub-escala ajusta este encuadre científico, "
        "la ficha PDF/PostGIS y el rol especialista de Gemini Vision."
    )


def _aplicar_ingesta_aleph_a_estado(res_ing: Dict[str, Any]) -> None:
    """Inyecta el PNG recortado y el BBox WGS84 exacto de Aleph en el estado del Laboratorio."""
    st.session_state["fractal_aleph_bytes"] = res_ing["image_bytes"]
    st.session_state["fractal_aleph_name"] = res_ing["nombre_archivo"]
    st.session_state["fractal_active_source"] = "aleph"
    st.session_state["ft_lab_tipologia"] = res_ing["tipologia"]
    st.session_state[f"ft_lab_subtipo_{res_ing['tipologia']}"] = res_ing["subtipo"]
    st.session_state["fractal_modo_sel"] = res_ing["modo_seg"]
    st.session_state["fractal_otsu_chk"] = True
    st.session_state["fractal_inv_chk"] = True
    st.session_state["fractal_roi_chk"] = False
    st.session_state["fractal_min_obj"] = 16
    es_ortofoto_aerea = (
        res_ing.get("modo_seg") == "campo_vegetacion"
        and ("ortofoto" in str(res_ing.get("nombre_archivo", "")).lower() or res_ing.get("fuente_captura") == "dron")
    )
    st.session_state["fractal_tronco_chk"] = not es_ortofoto_aerea
    if es_ortofoto_aerea:
        st.session_state["fractal_min_obj_campo"] = 32
    st.session_state["ft_cal_modo"] = "BBox georreferenciado (WGS84)"
    st.session_state["ft_cal_unidad"] = "km"
    lon_min, lat_min, lon_max, lat_max = res_ing["bbox_wgs84"]
    st.session_state["ft_bb_xmin"] = float(lon_min)
    st.session_state["ft_bb_ymin"] = float(lat_min)
    st.session_state["ft_bb_xmax"] = float(lon_max)
    st.session_state["ft_bb_ymax"] = float(lat_max)
    st.session_state["ft_last_fuente"] = res_ing.get("fuente_captura", "mapa_sig")
    st.session_state["ft_etiqueta_sugerida_ingesta"] = res_ing.get("etiqueta_sugerida", "")
    st.session_state["ft_aleph_last_meta"] = {
        "ancho_km": res_ing["ancho_km"],
        "alto_km": res_ing["alto_km"],
        "pixel_size_m": res_ing["pixel_size_m"],
        "bbox_wgs84": res_ing["bbox_wgs84"],
        "meta_extraccion": res_ing.get("meta_extraccion", {}),
    }


# ==============================================================================
# 5. COMPONENTE PRINCIPAL DE LA PESTAÑA (4 VISTAS + @st.fragment)
# ==============================================================================
@_fragment_compat
def render_tab_morfometria_fractal(
    nombre_territorio: str = "Territorio Activo",
    zona_vida_dominante: str = "No determinada",
    gdf_aleph: Any = None,
    path_cov: Optional[str] = None,
    path_dem: Optional[str] = None,
    url_cov: Optional[str] = None,
    url_dem: Optional[str] = None,
    gdf_predios: Any = None,
) -> None:
    """
    Renderiza la Fractaloteca Territorial y Natural completa en 4 sub-vistas:
      1. Laboratorio de Análisis (9 tipologías + escala + export GIS/GraphML/ZIP).
      2. Explorador Visual (PostGIS con filtros, mapa y galería de miniaturas).
      3. Atlas Comparativo (D₂D vs. Λ, escala física y comparador lado a lado).
      4. Cuadernos de Sesión (compendios imprimibles HTML->PDF).
    """
    vista = st.radio(
        "Módulo de la Fractaloteca:",
        [
            "🔬 Laboratorio de Análisis",
            "⚡ Redes, Torrencialidad y Matriz Maestra",
            "🏛️ Biblioteca de Alejandría",
            "🗂️ Explorador Fractaloteca",
            "📊 Atlas Comparativo",
            "📓 Cuadernos de Sesión",
            "📚 Manual y Taller (8 Pasos)",
        ],
        horizontal=True,
        key="fractaloteca_vista_activa",
        label_visibility="collapsed",
    )

    if vista.startswith("⚡"):
        fhr_ui.render_hidrorriesgo_y_matriz_maestra(
            nombre_territorio=nombre_territorio,
            gdf_aleph=gdf_aleph,
            path_cov=path_cov,
            path_dem=path_dem,
            url_cov=url_cov,
            url_dem=url_dem,
        )
        return
    if vista.startswith("🏛️"):
        flib_ui.render_biblioteca_alejandria(
            nombre_territorio=nombre_territorio,
            gdf_aleph=gdf_aleph,
        )
        return
    if vista.startswith("🗂️"):
        ft_ui.render_explorador_fractaloteca(nombre_territorio=nombre_territorio)
        return
    if vista.startswith("📊"):
        ft_ui.render_atlas_comparativo(nombre_territorio=nombre_territorio)
        return
    if vista.startswith("📓"):
        ft_ui.render_cuadernos_sesion(nombre_territorio=nombre_territorio)
        return
    if vista.startswith("📚"):
        fman.render_manual_y_taller(
            on_cargar_patron_fn=_activar_patron_desde_taller,
            on_cambiar_vista_fn=_cambiar_vista_fractaloteca,
        )
        return

    # ------------------------------------------------------------------
    # VISTA 1: LABORATORIO DE ANÁLISIS MULTITIPOLOGÍA
    # ------------------------------------------------------------------
    st.subheader("🔬 Laboratorio de Morfometría Fractal y Fractaloteca Multitipología")
    st.caption(
        "Analiza 9 familias de estructuras (vegetación, redes fluviales, tramas urbanas, fallas/relieve, "
        "suelos, nubes, paisaje y biología), calibra su escala física real (mm, cm, m, km) y exporta las "
        "redes vectorizadas en GeoJSON, GraphML y CSV."
    )

    col_up, col_pat, col_btn = st.columns([2.2, 1.35, 1.05], vertical_alignment="bottom")
    with col_up:
        archivo = st.file_uploader(
            "Carga una fotografía, mapa o recorte (JPG, PNG, WEBP)",
            type=["jpg", "jpeg", "png", "webp"],
            key="fractal_lab_uploader",
        )
    with col_pat:
        pat_ids = list(PATRONES_DEMO.keys())
        pat_sel = st.selectbox(
            "Patrón de calibración rápida:",
            options=pat_ids,
            format_func=lambda k: PATRONES_DEMO[k]["label"],
            key="ft_demo_selector",
        )
    with col_btn:
        st.button(
            "📐 Cargar patrón",
            key="fractal_btn_demo",
            on_click=_activar_patron_demo,
            args=(pat_sel,),
            width="stretch",
        )

    # --- Panel de Ingesta Directa en 1 Clic desde el Polígono Activo de Aleph ---
    gdf_aleph_act = (
        gdf_aleph
        if (gdf_aleph is not None and not getattr(gdf_aleph, "empty", True))
        else st.session_state.get("aleph_poligono")
    )
    rasters_det = fai.localizar_rasters_sihcli(
        path_cov_hint=path_cov or st.session_state.get("path_cov_fractal_cache"),
        path_dem_hint=path_dem or st.session_state.get("path_dem_fractal_cache"),
        session_state=dict(st.session_state),
    )
    url_dem_eff = url_dem
    if not url_dem_eff:
        try:
            from modules.config import Config
            url_dem_eff = getattr(Config, "DEM_FILE_PATH", None)
        except Exception:
            url_dem_eff = None

    puede_cloud_cache = False
    try:
        from modules.hydro_physics import download_raster_secure  # noqa: F401
        puede_cloud_cache = True
    except Exception:
        puede_cloud_cache = False

    tiene_poly = gdf_aleph_act is not None and not getattr(gdf_aleph_act, "empty", True)
    en_medellin_poly = fai.poligono_en_cobertura_medellin(gdf_aleph_act) if tiene_poly else False
    tiene_dem = bool(rasters_det.get("path_dem")) or (puede_cloud_cache and bool(url_dem_eff))
    tiene_cov = bool(rasters_det.get("path_cov")) or (puede_cloud_cache and bool(url_cov))

    lbl_dem = (
        "Caché local (" + os.path.basename(rasters_det["path_dem"]) + ")"
        if rasters_det.get("path_dem")
        else ("Smart Cache Cloud listo" if (puede_cloud_cache and url_dem_eff) else "No encontrado")
    )
    lbl_cov = (
        "Caché local (" + os.path.basename(rasters_det["path_cov"]) + ")"
        if rasters_det.get("path_cov")
        else ("Smart Cache Cloud listo" if (puede_cloud_cache and url_cov) else "No encontrado")
    )

    with st.expander(
        f"🛰️ Ingesta Directa desde Aleph en 1 Clic — Territorio activo: {nombre_territorio}",
        expanded=tiene_poly,
    ):
        if not tiene_poly:
            st.info("Selecciona un municipio, cuenca, vereda o barrio en la barra lateral de **El Aleph** para habilitar la extracción directa.")
        else:
            st.caption(
                f"Fuentes raster: **DEM:** `{lbl_dem}` · **Coberturas:** `{lbl_cov}`. "
                "La capa se recorta al polígono exacto y se calibra automáticamente en **km** con **BBox WGS84 (EPSG:4326)**."
            )
            opc_aleph = [
                ("hidrologia_dem", "🌊 Red Hídrica D8 (desde DEM)"),
                ("relieve_dem", "🏔️ Relieve, Curvas y Lineamientos (desde DEM)"),
                ("mosaico_bosque", "🗺️ Mosaico Bosque / Natural (desde Cob2026)"),
                ("huella_urbana", "🏙️ Huella Urbana / Construida (desde Cob2026)"),
            ]
            if en_medellin_poly:
                opc_aleph.extend([
                    ("ortofoto_medellin_2024", "📸 Ortofoto Medellín 2024 (10 cm — WMS GeoMedellín)"),
                    ("relieve_lidar_medellin", "🗻 Relieve LiDAR Medellín (Iluminación — WMS GeoMedellín)"),
                ])

            if st.session_state.get("ft_aleph_capa_sel") not in [o[0] for o in opc_aleph]:
                st.session_state["ft_aleph_capa_sel"] = opc_aleph[0][0]

            ia1, ia2, ia3 = st.columns([1.8, 1.1, 1.0], vertical_alignment="bottom")
            capa_al = ia1.selectbox(
                "Capa territorial a extraer:",
                options=[o[0] for o in opc_aleph],
                format_func=lambda k: dict(opc_aleph)[k],
                key="ft_aleph_capa_sel",
            )
            pct_dren = 95.0
            if capa_al == "hidrologia_dem":
                pct_dren = ia2.slider(
                    "Densidad red D8 (percentil umbral):",
                    min_value=88.0,
                    max_value=98.5,
                    value=95.0,
                    step=0.5,
                    key="ft_aleph_d8_pct",
                    help="Menor percentil = red más densa (incluye quebradas de orden menor).",
                )
            elif capa_al in ("ortofoto_medellin_2024", "relieve_lidar_medellin"):
                ia2.caption("Descarga en vivo vía WMS oficial (10 cm / LiDAR) recortada al polígono.")
            else:
                ia2.caption("Recorte directo a 512 px con máscara vectorial exacta.")

            deshab = (
                (capa_al in ("hidrologia_dem", "relieve_dem") and not tiene_dem)
                or (capa_al in ("mosaico_bosque", "huella_urbana") and not tiene_cov)
            )
            if ia3.button(
                "🚀 Extraer y analizar",
                key="ft_btn_aleph_ingest",
                type="primary",
                disabled=deshab,
                width="stretch",
            ):
                with st.spinner(f"☁️ Sincronizando raster y procesando capa de {nombre_territorio}..."):
                    try:
                        p_dem_use = rasters_det.get("path_dem")
                        p_cov_use = rasters_det.get("path_cov")
                        if capa_al in ("hidrologia_dem", "relieve_dem") and not p_dem_use and puede_cloud_cache and url_dem_eff:
                            from modules.hydro_physics import download_raster_secure
                            p_dem_use = download_raster_secure(url_dem_eff)
                            if p_dem_use:
                                st.session_state["path_dem_fractal_cache"] = p_dem_use
                        if capa_al in ("mosaico_bosque", "huella_urbana") and not p_cov_use and puede_cloud_cache and url_cov:
                            from modules.hydro_physics import download_raster_secure
                            p_cov_use = download_raster_secure(url_cov)
                            if p_cov_use:
                                st.session_state["path_cov_fractal_cache"] = p_cov_use

                        res_ing = fai.extraer_capa_aleph_para_fractal(
                            gdf_poligono=gdf_aleph_act,
                            nombre_territorio=nombre_territorio,
                            tipo_extraccion=capa_al,
                            path_cov=p_cov_use,
                            path_dem=p_dem_use,
                            percentil_drenaje=float(pct_dren),
                            max_dim=512,
                        )
                        _aplicar_ingesta_aleph_a_estado(res_ing)
                        st.success(
                            f"✅ Capa **{res_ing['etiqueta_sugerida']}** extraída "
                            f"({res_ing['ancho_km']:.2f} × {res_ing['alto_km']:.2f} km · "
                            f"1 px ≈ {res_ing['pixel_size_m']:.0f} m · BBox WGS84 calibrado)."
                        )
                    except Exception as exc:
                        st.error(f"No se pudo extraer la capa desde Aleph: {exc}")

    # Arbitraje limpio de fuente activa (Upload nuevo vs Ingesta Aleph vs Patrón Demo)
    if archivo is not None:
        up_bytes = archivo.getvalue()
        up_hash = hashlib.md5(up_bytes).hexdigest()[:12]
        if st.session_state.get("ft_last_upload_hash") != up_hash:
            prev_src = st.session_state.get("fractal_active_source")
            st.session_state["ft_last_upload_hash"] = up_hash
            st.session_state["fractal_active_source"] = "upload"
            st.session_state["ft_etiqueta_sugerida_ingesta"] = ""
            # Evitar heredar escala artificial (ej. 15 m de un demo) al subir una foto/mapa nuevo
            if prev_src in ("demo", "aleph"):
                st.session_state["ft_cal_modo"] = "Sin escala (solo píxeles)"
                st.session_state["ft_last_fuente"] = "campo_foto"

    fuente_act = st.session_state.get("fractal_active_source")
    if fuente_act == "aleph" and st.session_state.get("fractal_aleph_bytes"):
        image_bytes = st.session_state["fractal_aleph_bytes"]
        nombre_muestra = st.session_state.get("fractal_aleph_name", "Aleph_Capa.png")
    elif fuente_act == "demo" and st.session_state.get("fractal_demo_bytes"):
        image_bytes = st.session_state["fractal_demo_bytes"]
        nombre_muestra = st.session_state.get("fractal_demo_name", "Muestra_Calibracion.png")
    elif archivo is not None:
        image_bytes = archivo.getvalue()
        nombre_muestra = archivo.name
    elif st.session_state.get("fractal_aleph_bytes"):
        image_bytes = st.session_state["fractal_aleph_bytes"]
        nombre_muestra = st.session_state.get("fractal_aleph_name", "Aleph_Capa.png")
    elif st.session_state.get("fractal_demo_bytes"):
        image_bytes = st.session_state["fractal_demo_bytes"]
        nombre_muestra = st.session_state.get("fractal_demo_name", "Muestra_Calibracion.png")
    else:
        st.info(
            "Sube una fotografía/mapa, usa **🛰️ Ingesta Directa desde Aleph (1 Clic)** o elige un "
            "**Patrón de calibración rápida** y pulsa **Cargar patrón** para comenzar. "
            "También puedes abrir **📚 Manual y Taller (8 Pasos)** para una guía interactiva."
        )
        return

    img_hash = hashlib.md5(image_bytes).hexdigest()[:12]

    # --- Selector de Tipología (9 grupos) y Subtipo ---
    tips_list = ft.listar_tipologias()
    tip_ids = [t["id"] for t in tips_list]
    tip_lbls = {t["id"]: t["label"] for t in tips_list}

    c_t1, c_t2, c_t3 = st.columns([1.15, 1.25, 0.85], vertical_alignment="bottom")
    with c_t1:
        tip_sel = st.selectbox(
            "Tipología de la Fractaloteca:",
            options=tip_ids,
            format_func=lambda k: tip_lbls[k],
            key="ft_lab_tipologia",
        )
    tip_info = ft.obtener_tipologia(tip_sel)
    subs = tip_info["subtipos"]
    sub_ids = [s["id"] for s in subs]
    sub_key_state = f"ft_lab_subtipo_{tip_sel}"
    if st.session_state.get(sub_key_state) not in sub_ids:
        st.session_state[sub_key_state] = sub_ids[0]
    with c_t2:
        sub_sel = st.selectbox(
            "Sub-escala / Objeto de análisis:",
            options=sub_ids,
            format_func=lambda sid: next((s["nombre"] for s in subs if s["id"] == sid), sid),
            key=sub_key_state,
            help="Define el encuadre científico, el rol de Gemini Vision y la etiqueta de la Fractaloteca (las métricas D₂D/Λ miden la imagen sin alterarla).",
        )
    sub_info = ft.obtener_subtipo(tip_sel, sub_sel)
    with c_t3:
        st.button(
            "🎯 Aplicar sugerencia",
            key="ft_btn_apply_subtipo",
            on_click=_aplicar_sugerencia_subtipo,
            args=(tip_sel, sub_sel),
            help=f"Aplica modo `{sub_info['segmentacion_sugerida']}` y escala típica ({sub_info['ancho_tipico']} {sub_info['unidad_default']}) si no hay BBox WGS84.",
            width="stretch",
        )

    badge_seea = " · 🧭 *Alimenta SEEA-EA (Pilar 5)*" if tip_info.get("alimenta_seea_ea") else ""
    st.caption(
        f"{tip_info['icono']} **{tip_info['descripcion']}** "
        f"*(Sugerencia: modo `{sub_info['segmentacion_sugerida']}` · escala típica `{sub_info['ancho_tipico']} {sub_info['unidad_default']}`)*{badge_seea}"
    )

    # --- Calibración de Segmentación (4 modos) + ROI ---
    st.markdown("##### ⚙️ Calibración de Segmentación")
    modo_ids = [m[0] for m in MODOS_SEG_OPCIONES]
    modo_lbls = dict(MODOS_SEG_OPCIONES)
    if st.session_state.get("fractal_modo_sel") not in modo_ids:
        st.session_state["fractal_modo_sel"] = sub_info["segmentacion_sugerida"]

    c_mod1, c_mod2, c_mod3 = st.columns([1.45, 1.35, 1.15])
    with c_mod1:
        modo_seg = st.selectbox(
            "Modo de extracción de máscara:",
            options=modo_ids,
            format_func=lambda k: modo_lbls[k],
            key="fractal_modo_sel",
        )

    usar_otsu = True
    umbral_manual = 0.50
    invertir_mascara = True
    sensibilidad_verde = 0.06
    saturacion_min = 0.14
    incluir_tronco_oscuro = True
    sigma_ridge_max = 4.0
    canny_sigma = 1.6
    min_obj = 64

    if modo_seg == "contraluz":
        st.session_state.setdefault("fractal_otsu_chk", True)
        st.session_state.setdefault("fractal_umbral_sld", 0.50)
        st.session_state.setdefault("fractal_inv_chk", True)
        st.session_state.setdefault("fractal_min_obj", 32)
        with c_mod2:
            usar_otsu = st.checkbox("Umbral automático (Otsu)", key="fractal_otsu_chk")
            umbral_manual = st.slider("Umbral manual", 0.05, 0.95, step=0.01, disabled=usar_otsu, key="fractal_umbral_sld")
        with c_mod3:
            invertir_mascara = st.checkbox("Trazos oscuros / fondo claro", key="fractal_inv_chk")
            min_obj = st.slider("Filtro ruido (px mín.)", 16, 256, step=16, key="fractal_min_obj")
    elif modo_seg == "campo_vegetacion":
        st.session_state.setdefault("fractal_exg_sld", 0.06)
        st.session_state.setdefault("fractal_sat_sld", 0.14)
        st.session_state.setdefault("fractal_tronco_chk", True)
        st.session_state.setdefault("fractal_min_obj_campo", 64)
        with c_mod2:
            sensibilidad_verde = st.slider("Sensibilidad verde (ExG)", -0.05, 0.25, step=0.01, key="fractal_exg_sld")
            saturacion_min = st.slider("Saturación mínima (HSV)", 0.05, 0.50, step=0.02, key="fractal_sat_sld")
        with c_mod3:
            incluir_tronco_oscuro = st.checkbox(
                "Incluir fuste / ramas oscuras",
                key="fractal_tronco_chk",
                help="Activado para árboles de perfil; se desactiva automáticamente en Ortofoto aérea para evitar sombras de edificios y asfalto.",
            )
            min_obj = st.slider("Filtro ruido (px mín.)", 16, 256, step=16, key="fractal_min_obj_campo")
    elif modo_seg == "red_lineal":
        with c_mod2:
            sigma_ridge_max = st.slider("Grosor máx. de trazo (σ Sato)", 2.0, 8.0, 4.0, 0.5, key="fractal_ridge_sigma")
            usar_otsu = st.checkbox("Umbral automático (Otsu)", value=True, key="fractal_ridge_otsu")
            umbral_manual = st.slider("Umbral respuesta lineal", 0.05, 0.85, 0.20, 0.02, disabled=usar_otsu, key="fractal_ridge_thr")
        with c_mod3:
            invertir_mascara = st.checkbox("Líneas oscuras (vs. claras)", value=True, key="fractal_ridge_dark")
            min_obj = st.slider("Filtro ruido (px mín.)", 16, 256, 32, 16, key="fractal_min_obj_ridge")
    else:
        with c_mod2:
            canny_sigma = st.slider("Suavizado Canny (σ)", 0.6, 4.0, 1.6, 0.2, key="fractal_canny_sigma")
            usar_otsu = st.checkbox("Histéresis automática", value=True, key="fractal_canny_auto")
            umbral_manual = st.slider("Umbral alto manual", 0.05, 0.85, 0.28, 0.02, disabled=usar_otsu, key="fractal_canny_thr")
        with c_mod3:
            min_obj = st.slider("Filtro ruido (px mín.)", 16, 256, 32, 16, key="fractal_min_obj_canny")

    # --- Calibrador de Escala Física Real (3 modos + sin escala) ---
    cal_modo_id = "sin_escala"
    cal_unidad = sub_info["unidad_default"]
    cal_ancho_val: Optional[float] = None
    cal_ref_val: Optional[float] = None
    cal_ref_frac: Optional[float] = None
    cal_bbox_wgs84: Optional[Tuple[float, float, float, float]] = None

    with st.expander("📏 Calibración de Escala Física Real (desbloquea km/km², cm/cm², P21 y GeoJSON)", expanded=False):
        cs1, cs2 = st.columns([1.8, 0.9])
        cal_modo_lbl = cs1.radio(
            "Modo de calibración:",
            [
                "Sin escala (solo píxeles)",
                "Ancho real de la escena",
                "Barra / objeto de referencia",
                "BBox georreferenciado (WGS84)",
            ],
            horizontal=True,
            key="ft_cal_modo",
        )
        if st.session_state.get("ft_cal_unidad") not in ("mm", "cm", "m", "km"):
            st.session_state["ft_cal_unidad"] = sub_info["unidad_default"]
        cal_unidad = cs2.selectbox(
            "Unidad física:",
            options=["mm", "cm", "m", "km"],
            key="ft_cal_unidad",
        )

        if cal_modo_lbl == "Ancho real de la escena":
            cal_modo_id = "ancho_escena"
            st.session_state.setdefault("ft_cal_ancho", float(sub_info["ancho_tipico"]))
            cal_ancho_val = st.number_input(
                f"Ancho físico total que cubre la imagen ({cal_unidad}):",
                min_value=0.001,
                max_value=100000.0,
                step=0.5,
                key="ft_cal_ancho",
            )
        elif cal_modo_lbl == "Barra / objeto de referencia":
            cal_modo_id = "barra_referencia"
            br1, br2 = st.columns(2)
            cal_ref_val = br1.number_input(f"Longitud conocida de la barra ({cal_unidad}):", min_value=0.01, max_value=10000.0, value=10.0, step=0.5, key="ft_cal_ref_v")
            frac_pct = br2.slider("% del ancho de la imagen que ocupa la barra:", 2, 100, 20, step=1, key="ft_cal_ref_pct")
            cal_ref_frac = float(frac_pct) / 100.0
        elif cal_modo_lbl == "BBox georreferenciado (WGS84)":
            cal_modo_id = "georreferencia_bbox"
            st.session_state.setdefault("ft_bb_xmin", -75.6500)
            st.session_state.setdefault("ft_bb_ymin", 6.2000)
            st.session_state.setdefault("ft_bb_xmax", -75.5500)
            st.session_state.setdefault("ft_bb_ymax", 6.3000)
            b1, b2, b3, b4 = st.columns(4)
            lon_min = b1.number_input("Lon mín. (Oeste):", format="%.5f", key="ft_bb_xmin")
            lat_min = b2.number_input("Lat mín. (Sur):", format="%.5f", key="ft_bb_ymin")
            lon_max = b3.number_input("Lon máx. (Este):", format="%.5f", key="ft_bb_xmax")
            lat_max = b4.number_input("Lat máx. (Norte):", format="%.5f", key="ft_bb_ymax")
            if lon_max > lon_min and lat_max > lat_min:
                cal_bbox_wgs84 = (float(lon_min), float(lat_min), float(lon_max), float(lat_max))
            else:
                st.warning("Verifica que Lon máx > Lon mín y Lat máx > Lat mín.")

    # --- Recorte opcional (ROI) ---
    recorte_rel: Optional[Tuple[float, float, float, float]] = None
    with st.expander("✂️ Recorte de encuadre opcional (ROI)", expanded=False):
        st.session_state.setdefault("fractal_roi_chk", False)
        usar_roi = st.checkbox("Activar recorte de región de interés", key="fractal_roi_chk")
        if usar_roi:
            r1, r2 = st.columns(2)
            rx = r1.slider("Rango horizontal (izq → der)", 0.0, 1.0, (0.05, 0.95), 0.02, key="fractal_roi_x")
            ry = r2.slider("Rango vertical (arriba → abajo)", 0.0, 1.0, (0.05, 0.95), 0.02, key="fractal_roi_y")
            recorte_rel = (float(rx[0]), float(ry[0]), float(rx[1]), float(ry[1]))

    # --- Ejecución cacheada del motor multitipología ---
    with st.spinner("Extrayendo máscara, esqueleto topológico, Box-Counting, rosa direccional y escala..."):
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
            tipologia=tip_sel,
            subtipo=sub_sel,
            sigma_ridge_max=sigma_ridge_max,
            canny_sigma=canny_sigma,
            cal_unidad=cal_unidad,
            cal_modo=cal_modo_id,
            cal_ancho_val=cal_ancho_val,
            cal_ref_val=cal_ref_val,
            cal_ref_frac=cal_ref_frac,
            cal_bbox_wgs84=cal_bbox_wgs84,
        )

    m = res["metricas"]
    m_comp = res["metricas_compactas"]
    me = res["metricas_escaladas"]
    cal_eff = res["calibracion_escala"]
    diag = res["diagnostico"]
    puente = res["puente_ecohidrologico"]
    color_dom = tip_info["color_hex"]

    # --- Comparativa visual compacta Original vs Esqueleto ---
    b64_orig = _array_a_base64_png(res["arr_rgb"])
    b64_over = _array_a_base64_png(res["overlay"])
    cap_orig = f"Original ({m['dimensiones_px'][0]}×{m['dimensiones_px'][1]} px)"
    cap_over = (
        f"Esqueleto (cian) y {m['nodos_bifurcacion']} bifurcaciones (ámbar) · "
        f"Máscara: {m['cobertura_mascara_pct']}%"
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

    if diag.get("alertas_calidad"):
        st.warning("**Observaciones de calibración:** " + " | ".join(diag["alertas_calidad"]))

    # ==========================================================================
    # BLOQUE 1: MORFOMETRÍA, ESCALA FÍSICA Y GRÁFICOS (INCL. ROSA DE ORIENTACIONES)
    # ==========================================================================
    st.markdown(f"### 1. Morfometría Medida — {tip_info['icono']} {tip_info['nombre']}")
    k5_lbl, k5_val, k5_sub = _obtener_kpi_especifico_tipologia(tip_sel, m)

    k1, k2, k3, k4, k5 = st.columns(5)
    k1.metric("Dimensión Fractal (D₂D)", _fmt_val(m.get("dimension_fractal_2d"), 3), f"R² = {_fmt_val(m.get('r2_ajuste'), 4)}")
    k2.metric("Lacunaridad (Λ)", _fmt_val(m.get("lacunaridad_media"), 2), f"Rugosidad {_fmt_val(m.get('rugosidad_borde'), 2)}")
    k3.metric("Porosidad óptica", f"{m['porosidad_optica_pct']:.1f}%", f"Asimetría {_fmt_val(m.get('asimetria_copa'), 2)}")
    k4.metric("Horton–Strahler", f"Orden {m['orden_strahler_max']}", f"Rb = {_fmt_val(m.get('relacion_bifurcacion_rb'), 2)}" if m.get("relacion_bifurcacion_rb") is not None else "Sin Rb")
    k5.metric(k5_lbl, k5_val, k5_sub)

    s1, s2, s3, s4, s5 = st.columns(5)
    if me.get("escala_calibrada"):
        s1.metric(me["nombre_metrica_densidad"], f"{me['densidad_red_dominio']:.2f} {me['unidad_densidad']}", f"Escena: {cal_eff['ancho_real_u']:.1f} {cal_eff['unidad']}")
        s2.metric("Longitud total red", f"{me['longitud_total_red']:.2f} {me['unidad']}", f"Seg. medio: {me['longitud_media_segmento']:.2f} {me['unidad']}")
        s3.metric("Área envolvente", f"{me['area_dominio_hull']:.2f} {me['unidad_area']}", f"1 px = {cal_eff['px_size_u']:.4f} {cal_eff['unidad']}")
    else:
        s1.metric(me["nombre_metrica_densidad"], "Sin escala", "Activa 📏 arriba")
        s2.metric("Longitud total red", f"{m.get('longitud_red_px', 0):.0f} px", f"{m.get('n_segmentos_red', 0)} segmentos")
        s3.metric("Área envolvente", f"{m.get('area_hull_px', 0):,} px²", f"{m.get('n_componentes_red', 1)} comp.")
    s4.metric("Ciclos / Manzanas", f"{m.get('n_ciclos_cerrados', 0)}", f"Anastomosis {_fmt_val(m.get('indice_anastomosis'), 2)}")
    s5.metric("Grado medio nodos", _fmt_val(m.get("grado_medio_nodos"), 2), f"{m.get('n_segmentos_red', 0)} aristas")

    g1, g2 = st.columns(2)
    with g1:
        if m.get("escalas"):
            x_vals = np.array(m["log_inv_eps"])
            y_vals = np.array(m["log_n"])
            y_fit = m["pendiente"] * x_vals + m["intercepto"]
            fig_bc = go.Figure()
            fig_bc.add_trace(go.Scatter(x=x_vals, y=y_vals, mode="markers", name="Observado", marker=dict(size=8, color=color_dom)))
            fig_bc.add_trace(go.Scatter(x=x_vals, y=y_fit, mode="lines", name=f"Ajuste (D₂D={m['dimension_fractal_2d']:.3f})", line=dict(color="#f59e0b", width=2.5, dash="dash")))
            fig_bc.update_layout(
                title=f"Curva Log-Log Box-Counting (R² = {m['r2_ajuste']:.4f})",
                xaxis_title="ln(1 / ε)", yaxis_title="ln N(ε)",
                height=340, margin=dict(l=20, r=20, t=42, b=20),
                legend=dict(orientation="h", y=-0.22),
            )
            st.plotly_chart(fig_bc, width="stretch")

    with g2:
        rosa = m.get("rosa_orientaciones") or []
        az_lbl = (
            f"Az={m['azimut_dominante_deg']:.1f}° · R={m['anisotropia_direccional']:.2f} · H={m['entropia_orientacion']:.2f}"
            if m.get("azimut_dominante_deg") is not None
            else "Sin segmentos"
        )
        fig_rosa = ft_ui.construir_fig_rosa_orientaciones(
            rosa=rosa,
            titulo=f"Rosa de Orientaciones ({az_lbl})",
            color=color_dom,
            height=340,
        )
        st.plotly_chart(fig_rosa, width="stretch")

    g3, g4 = st.columns(2)
    with g3:
        if m.get("angulos_lista"):
            fig_ang = go.Figure(data=[go.Histogram(x=m["angulos_lista"], nbinsx=14, marker_color="#0284c7")])
            if m.get("angulo_mediano_deg") is not None:
                fig_ang.add_vline(x=m["angulo_mediano_deg"], line_dash="dot", line_color="#dc2626", annotation_text=f"Mediana {m['angulo_mediano_deg']}°")
            fig_ang.update_layout(
                title=f"Ángulos Agudos de Confluencia (≤90°, {len(m['angulos_lista'])} nodos)" if tip_sel == "hidrologia" else f"Ángulos de Bifurcación / Intersección ({len(m['angulos_lista'])} nodos)",
                xaxis_title="Ángulo interno (°)", yaxis_title="Frecuencia",
                height=300, margin=dict(l=20, r=20, t=40, b=20),
            )
            st.plotly_chart(fig_ang, width="stretch")
    with g4:
        if m.get("conteo_ordenes_strahler"):
            ord_items = sorted(m["conteo_ordenes_strahler"].items())
            fig_ord = go.Figure(data=[go.Bar(x=[f"Orden {k}" for k, _ in ord_items], y=[v for _, v in ord_items], marker_color=color_dom)])
            fig_ord.update_layout(
                title=f"Jerarquía Horton–Strahler (Rb = {_fmt_val(m.get('relacion_bifurcacion_rb'), 2)})",
                xaxis_title="Orden", yaxis_title="Segmentos",
                height=300, margin=dict(l=20, r=20, t=40, b=20),
            )
            st.plotly_chart(fig_ord, width="stretch")

    # ==========================================================================
    # BLOQUE 2: LECTURA CIENTÍFICA INTEGRADA DINÁMICA (DFI) + MATRIZ DETERMINÍSTICA
    # ==========================================================================
    st.markdown("### 2. Lectura Científica Integrada (DFI) y Matriz Determinística")

    # 2A. Registrar resumen de esta capa en la memoria multicapa del territorio activo
    dfi_cache_all = st.session_state.setdefault("ft_dfi_territorio_cache", {})
    dfi_terr = dfi_cache_all.setdefault(str(nombre_territorio), {})
    dfi_terr[tip_sel] = {
        "d2": m.get("dimension_fractal_2d"),
        "r2": m.get("r2_ajuste"),
        "lac": m.get("lacunaridad_media"),
        "por": m.get("porosidad_optica_pct"),
        "orden": m.get("orden_strahler_max"),
        "rb": m.get("relacion_bifurcacion_rb"),
        "az": m.get("azimut_dominante_deg"),
        "ent": m.get("entropia_orientacion"),
        "n_seg": m.get("n_segmentos_red", 0),
        "n_bif": m.get("nodos_bifurcacion", 0),
        "n_cic": m.get("n_ciclos_cerrados", 0),
        "dv": m.get("razon_davinci_mediana"),
    }

    # 2B. Contexto territorial de conservación (SIDAP, Art. 111 y Predios Conservación SIHCLI)
    bbox_dfi = cal_eff.get("bbox_wgs84")
    if isinstance(bbox_dfi, list) and len(bbox_dfi) == 4:
        bbox_dfi = tuple(float(v) for v in bbox_dfi)
    elif not (isinstance(bbox_dfi, tuple) and len(bbox_dfi) == 4):
        bbox_dfi = None

    ctx_cons_dfi = fmv.resumir_contexto_conservacion_territorio(
        gdf_poligono=gdf_aleph_act,
        bbox_wgs84=bbox_dfi,
        gdf_predios_externo=gdf_predios,
    )

    lectura_dfi = generar_lectura_cientifica_integrada(
        nombre_territorio=nombre_territorio,
        tipologia=tip_sel,
        subtipo=sub_sel,
        metricas=m,
        metricas_escaladas=me,
        diagnostico=diag,
        zona_vida=zona_vida_dominante,
        contexto_conservacion=ctx_cons_dfi,
        historial_multicapa=dfi_terr,
    )

    capas_integradas = list(dfi_terr.keys())
    badges_mc = " · ".join(
        f"{ft.obtener_tipologia(cid)['icono']} {ft.obtener_tipologia(cid)['nombre'].split(' ')[0]}"
        for cid in capas_integradas
    )
    bloques_dfi_html = "".join(
        f'<div style="margin-top:8px;padding:9px 12px;background:#ffffff;border:1px solid #e2e8f0;'
        f'border-left:4px solid {b["acento"]};border-radius:6px;font-size:0.89rem;color:#1e293b;line-height:1.52;">'
        f'<strong style="color:{b["acento"]};">{_esc(b["icono"])} {_esc(b["titulo"])}:</strong> '
        f'{_esc(b["texto"])}</div>'
        for b in lectura_dfi["bloques"]
    )
    st.markdown(
        f'<div style="background:linear-gradient(135deg,#f0fdfa 0%,#f8fafc 100%);'
        f'border:1px solid #99f6e4;border-left:5px solid {color_dom};border-radius:10px;'
        f'padding:14px 16px;margin:6px 0 14px 0;box-shadow:0 2px 8px rgba(15,23,42,0.05);">'
        f'<div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;">'
        f'<div style="font-size:1.02rem;font-weight:700;color:#0f172a;">🧠 {_esc(lectura_dfi["titulo"])}</div>'
        f'<div style="font-size:0.74rem;font-weight:700;color:#0f766e;background:#ccfbf1;padding:3px 9px;border-radius:999px;">'
        f'Capas integradas ({len(capas_integradas)}): {_esc(badges_mc)}</div>'
        f'</div>'
        f'<div style="font-size:0.80rem;color:#475569;margin-top:2px;margin-bottom:6px;">{_esc(lectura_dfi["subtitulo"])}</div>'
        f'{bloques_dfi_html}'
        f'</div>',
        unsafe_allow_html=True,
    )
    with st.expander("📋 Copiar texto de la Lectura Científica Integrada (DFI) / Reiniciar memoria multicapa", expanded=False):
        st.code(lectura_dfi["texto_markdown"], language="markdown")
        if len(capas_integradas) > 1:
            if st.button("🧹 Limpiar memoria multicapa de este territorio", key=f"ft_clear_dfi_{img_hash}"):
                dfi_cache_all.pop(str(nombre_territorio), None)
                _rerun_app_safe()
    nota_sub = _construir_nota_subescala(tip_sel, sub_info, m, me)
    st.markdown(
        _tarjeta_html(
            f"Encuadre de Sub-escala — {sub_info['nombre']}",
            f"{tip_info['icono']} {tip_info['nombre']} · {sub_info['nombre']}",
            nota_sub,
            acento=color_dom,
        ),
        unsafe_allow_html=True,
    )
    dims = diag.get("dimensiones", {})
    d_c1, d_c2 = st.columns(2)
    titulos_leg = {
        "fotosintesis": ("Eficiencia fotosintética", "#15803d"),
        "agua": ("Hidráulica y economía del agua", "#0369a1"),
        "viento": ("Adaptación al viento y aerodinámica", "#b45309"),
        "niebla": ("Intercepción de niebla y microclima", "#0f766e"),
    }
    for idx, (dk, dval) in enumerate(dims.items()):
        leg = titulos_leg.get(dk, (dk.replace("_", " ").capitalize(), color_dom))
        with (d_c1 if idx % 2 == 0 else d_c2):
            st.markdown(
                _tarjeta_html(
                    dval.get("titulo") or leg[0],
                    dval.get("categoria", ""),
                    dval.get("interpretacion", ""),
                    acento=dval.get("acento") or leg[1],
                ),
                unsafe_allow_html=True,
            )

    if diag.get("reglas_combinatorias"):
        st.markdown("**Reglas combinatorias activadas:**")
        for r_txt in diag["reglas_combinatorias"]:
            r_safe = str(r_txt).replace("$", r"\$")
            st.markdown(f"- {r_safe}")

    # ==========================================================================
    # BLOQUE 3: CAPA HÍBRIDA MULTIMODAL (GEMINI VISION + MÉTRICAS + ESCALA)
    # ==========================================================================
    st.divider()
    st.markdown(f"### 3. Diagnóstico Profundo Multimodal — {tip_info['icono']} {tip_info['nombre']}")

    api_key = _obtener_gemini_api_key()
    estado_ia = verificar_disponibilidad_ia(api_key)
    esc_tag = f"{cal_modo_id}_{cal_unidad}_{cal_ancho_val or cal_ref_val or cal_bbox_wgs84}"
    clave_cache_ia = f"fractal_ia_res_{img_hash}_{tip_sel}_{sub_sel}_{hashlib.md5(esc_tag.encode()).hexdigest()[:6]}"

    c_ia_btn, c_ia_info = st.columns([1.45, 2.55], vertical_alignment="center")
    with c_ia_btn:
        ejecutar_ia = st.button(
            f"✨ Ejecutar lectura multimodal ({tip_info['nombre'].split(' ')[0]})",
            type="primary",
            key="fractal_btn_ia_hibrida",
            width="stretch",
        )
    with c_ia_info:
        if estado_ia["disponible"]:
            st.caption(f"Motor listo: `{MODELO_DEFAULT}` (anclado a métricas 2D y escala física de **{tip_info['nombre']}**).")
        else:
            st.caption(f"Modo respaldo local disponible: {estado_ia['detalle']}")

    if ejecutar_ia:
        with st.spinner(f"Integrando rasgos visuales con morfometría de {tip_info['nombre']}..."):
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
                tipologia=tip_sel,
                subtipo=sub_sel,
            )
            st.session_state[clave_cache_ia] = lectura_ia
            if meta_ia["exito_ia"]:
                st.success(f"Lectura multimodal completada y validada ({tip_info['nombre']}).")
            else:
                st.info(f"Se generó síntesis en modo respaldo determinístico ({meta_ia['mensaje']}).")

    lectura_guardada = st.session_state.get(clave_cache_ia)
    if lectura_guardada:
        _render_tarjetas_biomimesis_ia(lectura_guardada, tip_sel)

    # ==========================================================================
    # BLOQUE 4: PUENTE ECOHIDROLÓGICO + EXPORTACIÓN GIS / GRAPHML / CSV / ZIP
    # ==========================================================================
    st.divider()
    st.markdown("### 4. Exportación Ejecutiva, Redes SIG (GeoJSON / GraphML) y Puente")

    if tip_sel == "vegetacion":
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
                f"ramificación={puente_activo['iteraciones_ramas_sugeridas']})."
            )
        if st.button("🔌 Enviar arquitectura a Retención del Dosel y Bosque a PTAP", key="fractal_btn_puente_eco", width="stretch"):
            st.session_state["bio_fractal_bridge"] = {
                "muestra": nombre_muestra,
                "dimension_fractal_2d": m_comp["dimension_fractal_2d"],
                "porosidad_optica_pct": m_comp["porosidad_optica_pct"],
                "angulo_mediano_deg": m_comp["angulo_mediano_deg"],
                **puente,
            }
            _rerun_app_safe()

    from modules.fractal_db import extraer_gps_exif, obtener_centroide_territorio

    gps_exif = extraer_gps_exif(image_bytes)
    lat_cent, lon_cent = obtener_centroide_territorio(gdf_aleph_act)
    cal_export = dict(cal_eff)

    if cal_eff.get("calibrada") and not cal_eff.get("georref") and cal_eff.get("unidad") in ("m", "km"):
        chk_geo_def = bool(gps_exif["encontrado"])
        georref_auto = st.checkbox(
            "Proyectar GeoJSON exportados en WGS84 (EPSG:4326) usando GPS/centroide + escala física",
            value=chk_geo_def,
            key=f"ft_exp_georref_{img_hash}",
        )
        if georref_auto:
            lat_ref = float(gps_exif["lat"]) if gps_exif["encontrado"] else float(lat_cent)
            lon_ref = float(gps_exif["lon"]) if gps_exif["encontrado"] else float(lon_cent)
            cal_export = ft.construir_calibracion_escala(
                dimensiones_px=m["dimensiones_px"],
                unidad=cal_eff["unidad"],
                modo_calibracion="ancho_escena",
                ancho_escena_val=cal_eff["ancho_real_u"],
                centroide_latlon=(lat_ref, lon_ref),
            )

    html_report = construir_reporte_html_imprimible(
        resultado=res,
        nombre_muestra=nombre_muestra,
        territorio=nombre_territorio,
        zona_vida=zona_vida_dominante,
        lectura_ia=lectura_guardada,
        tipologia=tip_sel,
        subtipo=sub_sel,
        sesion_coleccion=str(st.session_state.get(f"ft_pg_ses_txt_{img_hash}", "")),
        lectura_dfi=lectura_dfi,
    )
    payload_json = {
        "muestra": nombre_muestra,
        "tipologia": tip_sel,
        "subtipo": sub_sel,
        "territorio": nombre_territorio,
        "zona_vida_holdridge": zona_vida_dominante,
        "calibracion_escala": cal_export,
        "metricas_escaladas": me,
        "morfometria": m_comp,
        "rosa_orientaciones": m.get("rosa_orientaciones") or [],
        "lectura_cientifica_integrada_dfi": lectura_dfi,
        "diagnostico_deterministico": diag,
        "puente_ecohidrologico": puente if tip_sel == "vegetacion" else None,
        "lectura_multimodal": lectura_guardada,
    }
    base_name = f"{tip_sel}_{os.path.splitext(nombre_muestra)[0].replace(' ', '_')}"

    paquete_red = None
    zip_bytes = None
    gd = res.get("grafo_data")
    if gd and gd.get("G_topo") is not None and gd["G_topo"].number_of_nodes() >= 2:
        paquete_red = fx.construir_tablas_y_geometrias_red(
            G_topo=gd["G_topo"],
            arbol_dir=gd.get("arbol_dir"),
            ordenes_nodos=gd.get("ordenes_nodos"),
            dimensiones_px=m["dimensiones_px"],
            calibracion=cal_export,
            nodos_metricas=gd.get("nodos_metricas"),
        )
        df_bc = fx.construir_df_boxcounting(m, cal_export)
        zip_bytes = fx.construir_paquete_zip_analitico(
            nombre_base=base_name,
            paquete_red=paquete_red,
            df_boxcounting=df_bc,
            resumen_json=payload_json,
            overlay_png_bytes=_array_a_bytes_png(res["overlay"]),
            mascara_png_bytes=_array_a_bytes_png((res["mask"].astype(np.uint8) * 255)),
        )

    c_act1, c_act2, c_act3 = st.columns(3)
    c_act1.download_button(
        label="🖨️ Ficha Imprimible (HTML → PDF)",
        data=html_report.encode("utf-8"),
        file_name=f"Ficha_{base_name}.html",
        mime="text/html",
        key="fractal_dl_html",
        width="stretch",
    )
    c_act2.download_button(
        label="💾 Perfil Morfométrico (JSON)",
        data=json.dumps(payload_json, ensure_ascii=False, indent=2, default=str).encode("utf-8"),
        file_name=f"Morfometria_{base_name}.json",
        mime="application/json",
        key="fractal_dl_json",
        width="stretch",
    )
    if zip_bytes is not None:
        c_act3.download_button(
            label="📦 Paquete SIG + GraphML + CSV (.ZIP)",
            data=zip_bytes,
            file_name=f"RedFractal_{base_name}.zip",
            mime="application/zip",
            key="fractal_dl_zip",
            type="primary",
            width="stretch",
        )
    else:
        c_act3.button("📦 Paquete .ZIP (sin red extraída)", disabled=True, width="stretch", key="fractal_dl_zip_dis")

    if paquete_red is not None:
        with st.expander(f"🌐 Descargas individuales de red ({len(paquete_red['df_segmentos'])} segmentos · {len(paquete_red['df_nodos'])} nodos · CRS: {paquete_red['crs']})", expanded=False):
            e1, e2, e3, e4 = st.columns(4)
            e1.download_button(
                "Segmentos GeoJSON",
                data=json.dumps(paquete_red["geojson_segmentos"], ensure_ascii=False, indent=2).encode("utf-8"),
                file_name=f"{base_name}_segmentos.geojson",
                mime="application/geo+json",
                key="ft_dl_seg_gj",
                width="stretch",
            )
            e2.download_button(
                "Nodos GeoJSON",
                data=json.dumps(paquete_red["geojson_nodos"], ensure_ascii=False, indent=2).encode("utf-8"),
                file_name=f"{base_name}_nodos.geojson",
                mime="application/geo+json",
                key="ft_dl_nod_gj",
                width="stretch",
            )
            e3.download_button(
                "Grafo GraphML",
                data=fx.serializar_graphml_bytes(paquete_red["grafo_export"]),
                file_name=f"{base_name}_grafo.graphml",
                mime="application/graphml+xml",
                key="ft_dl_gml",
                width="stretch",
            )
            e4.download_button(
                "Segmentos CSV",
                data=paquete_red["df_segmentos"].to_csv(index=False).encode("utf-8"),
                file_name=f"{base_name}_segmentos.csv",
                mime="text/csv",
                key="ft_dl_seg_csv",
                width="stretch",
            )
            st.caption("Vista previa de los primeros segmentos vectorizados (con orden Strahler, longitud, azimut y sinuosidad):")
            st.dataframe(paquete_red["df_segmentos"].head(12), width="stretch", hide_index=True)

    # ==========================================================================
    # BLOQUE 4B: VISOR CARTOGRÁFICO INTERACTIVO (SATÉLITE, OSM, ORTOFOTO, PREDIOS Y PANTALLA COMPLETA)
    # ==========================================================================
    bbox_visor = cal_export.get("bbox_wgs84")
    if isinstance(bbox_visor, list) and len(bbox_visor) == 4:
        bbox_visor = tuple(float(v) for v in bbox_visor)
    elif not (isinstance(bbox_visor, tuple) and len(bbox_visor) == 4):
        bbox_visor = None

    fmv.render_visor_cartografico_fractal(
        nombre_territorio=nombre_territorio,
        gdf_poligono=gdf_aleph_act,
        paquete_red=paquete_red,
        bbox_wgs84=bbox_visor,
        gdf_predios_externo=gdf_predios,
        en_medellin=bool(
            en_medellin_poly
            or (bbox_visor is not None and fai._bounds_se_intersectan(bbox_visor, fai.MEDELLIN_BBOX_WGS84))
        ),
        color_acento=color_dom,
        key_prefix=f"ft_map_{img_hash}",
    )

    # ==========================================================================
    # BLOQUE 5: GUARDADO ENRIQUECIDO EN LA FRACTALOTECA (SUPABASE POSTGIS)
    # ==========================================================================
    _render_bloque_supabase_postgis(
        resultado=res,
        image_bytes=image_bytes,
        img_hash=img_hash,
        nombre_muestra=nombre_muestra,
        nombre_territorio=nombre_territorio,
        zona_vida_dominante=zona_vida_dominante,
        lectura_ia=lectura_guardada,
        tipologia=tip_sel,
        subtipo=sub_sel,
        gps_exif=gps_exif,
        lat_cent=lat_cent,
        lon_cent=lon_cent,
    )


# ==============================================================================
# 6. GUARDADO ENRIQUECIDO EN SUPABASE POSTGIS (FRACTALOTECA)
# ==============================================================================
def _render_bloque_supabase_postgis(
    resultado: Dict[str, Any],
    image_bytes: bytes,
    img_hash: str,
    nombre_muestra: str,
    nombre_territorio: str,
    zona_vida_dominante: str,
    lectura_ia: Optional[Dict[str, Any]] = None,
    tipologia: str = "vegetacion",
    subtipo: Optional[str] = None,
    gps_exif: Optional[Dict[str, Any]] = None,
    lat_cent: float = 6.251840,
    lon_cent: float = -75.563590,
) -> None:
    from modules.fractal_db import (
        guardar_ficha_fractal_postgis,
        listar_facetas_fractaloteca,
        obtener_ddl_sql_postgis,
    )

    st.divider()
    tip_info = ft.obtener_tipologia(tipologia)
    st.markdown(f"### 5. Guardar en la Fractaloteca PostGIS — {tip_info['icono']} {tip_info['nombre']}")

    gps_info = gps_exif or {"encontrado": False, "lat": None, "lon": None, "altitud_msnm": None}
    if gps_info["encontrado"]:
        lat_init = float(gps_info["lat"])
        lon_init = float(gps_info["lon"])
        alt_init = float(gps_info["altitud_msnm"]) if gps_info["altitud_msnm"] is not None else 0.0
        origen_def = "EXIF_GPS"
        st.success(f"📍 **GPS detectado en la imagen (EXIF):** `{lat_init:.6f}, {lon_init:.6f}`" + (f" · Alt `{alt_init:.1f} m`" if alt_init > 0 else ""))
    else:
        lat_init, lon_init, alt_init = float(lat_cent), float(lon_cent), 0.0
        origen_def = "Centroide_Territorio"
        st.caption(f"Sin EXIF GPS. Se precargó el centroide de **{nombre_territorio}** (`{lat_init:.5f}, {lon_init:.5f}`); puedes ajustarlo manualmente.")

    facetas = listar_facetas_fractaloteca()
    tax_sugerida = ""
    if lectura_ia:
        t_ia = str(lectura_ia.get("identificacion_visual", {}).get("taxonomia_tentativa", "")).strip()
        if t_ia and "no concluyente" not in t_ia.lower() and "requiere capa" not in t_ia.lower():
            tax_sugerida = t_ia

    with st.form(key=f"form_guardar_postgis_{img_hash}_{tipologia}", clear_on_submit=False):
        f1, f2, f3 = st.columns([1.4, 1.0, 1.0])
        especie_lbl = f1.text_input(
            "Etiqueta / Especie / Lugar:",
            value=st.session_state.get("ft_etiqueta_sugerida_ingesta") or tax_sugerida or os.path.splitext(nombre_muestra)[0],
            placeholder="Ej. Quercus humboldtii | Quebrada La Honda | Laureles",
        )
        lat_in = f2.number_input("Latitud (WGS84):", value=lat_init, format="%.6f", step=0.0005)
        lon_in = f3.number_input("Longitud (WGS84):", value=lon_init, format="%.6f", step=0.0005)

        m1, m2, m3, m4 = st.columns([1.2, 1.0, 1.0, 0.9])
        ses_in = m1.text_input(
            "Sesión / Colección:",
            value="",
            placeholder=("Ej. " + facetas["sesiones"][0]) if facetas["sesiones"] else "Ej. Campaña Páramo 2026",
            key=f"ft_pg_ses_txt_{img_hash}",
        )
        reg_in = m2.text_input("Región / Subregión:", value="", placeholder="Ej. Valle de Aburrá / Oriente")
        cuenca_in = m3.text_input("Cuenca:", value="", placeholder="Ej. Quebrada La Honda")
        def_fnt = st.session_state.get("ft_last_fuente", "campo_foto")
        fuente_in = m4.selectbox(
            "Fuente de captura:",
            options=FUENTES_CAPTURA,
            index=FUENTES_CAPTURA.index(def_fnt) if def_fnt in FUENTES_CAPTURA else 0,
        )

        f4, f5, f6 = st.columns([0.9, 1.1, 1.8])
        alt_in = f4.number_input("Altitud (m.s.n.m., 0=N/D):", min_value=0.0, max_value=6000.0, value=alt_init, step=10.0)
        observador_in = f5.text_input("Observador / Equipo:", value="", placeholder="Ej. CuencaVerde / PIRAGUA")
        notas_in = f6.text_input("Notas técnicas / campo:", value="", placeholder="Ej. Patrón dendrítico sobre batolito")

        enviar_pg = st.form_submit_button(
            f"💾 Guardar ficha en Fractaloteca PostGIS ({tip_info['icono']} {tip_info['nombre'].split(' ')[0]})",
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
        with st.spinner("Guardando registro espacial en la Fractaloteca PostGIS..."):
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
                tipologia=tipologia,
                subtipo=subtipo,
                sesion_coleccion=ses_in,
                region_subregion=reg_in,
                cuenca=cuenca_in,
                fuente_captura=fuente_in,
            )
        if ok:
            st.success(f"✅ {msg} Puedes verla al instante en **🗂️ Explorador Fractaloteca**, **📊 Atlas Comparativo** y **📓 Cuadernos de Sesión**.")
        else:
            st.error(msg)
            with st.expander("📋 Script SQL DDL para ejecutar en Supabase SQL Editor"):
                st.code(obtener_ddl_sql_postgis("public"), language="sql")