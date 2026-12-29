# frontend/modules/fractaloteca_ui.py
"""
Fase 4A — Vistas de Exploración, Atlas Comparativo y Cuadernos de Sesión
de la Fractaloteca Territorial y Natural (SIHCLI-POTER).

Incluye:
  - Explorador visual con filtros multidimensionales (tipología, subtipo, región,
    cuenca, territorio, sesión, fuente de captura y escala calibrada), mapa
    interactivo coloreado por tipología, galería de tarjetas con miniaturas Base64
    y reclasificación de metadatos en Supabase PostGIS.
  - Atlas comparativo (espacio morfométrico D₂D vs. Λ, escala física logarítmica
    vs. D₂D, distribuciones por tipología y comparador lado a lado de 2 a 4 fichas
    con radar estructural y rosa de orientaciones superpuesta).
  - Cuadernos de Sesión exportables a un archivo HTML autocontenido imprimible en
    PDF (con CSS @media print, SVG inline y miniaturas Base64 — sin CDN externos),
    más GeoJSON de puntos (EPSG:4326) y CSV.
"""

from __future__ import annotations

import base64
import html
import json
import math
from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd
import plotly.graph_objects as go

try:
    from modules import fractal_db as fdb
    from modules import fractal_taxonomy as ft
except ImportError:
    import fractal_db as fdb
    import fractal_taxonomy as ft


# ==============================================================================
# 1. UTILIDADES DE FORMATO, JSON, SVG INLINE Y ROSA DE ORIENTACIONES
# ==============================================================================
def _esc(texto: Any) -> str:
    return html.escape(str("" if texto is None else texto))


def _fmt(val: Any, dec: int = 2, suf: str = "") -> str:
    if val is None:
        return "N/D"
    try:
        f = float(val)
        if math.isnan(f) or math.isinf(f):
            return "N/D"
        return f"{f:,.{dec}f}{suf}"
    except Exception:
        return str(val)


def _parse_json_obj(val: Any) -> Dict[str, Any]:
    if isinstance(val, dict):
        return val
    if isinstance(val, str) and val.strip():
        try:
            parsed = json.loads(val)
            return parsed if isinstance(parsed, dict) else {}
        except Exception:
            return {}
    return {}


def _color_tip(tip_id: Any) -> str:
    return ft.obtener_tipologia(str(tip_id or "vegetacion")).get("color_hex", "#0f766e")


def _etiqueta_tip(tip_id: Any) -> str:
    t = ft.obtener_tipologia(str(tip_id or "vegetacion"))
    return f"{t['icono']} {t['nombre']}"


def _etiqueta_corta_tip(tip_id: Any) -> str:
    t = ft.obtener_tipologia(str(tip_id or "vegetacion"))
    return f"{t['icono']} {t['nombre'].split(' ')[0]}"


def _extraer_rosa(row_or_dict: Any) -> List[Dict[str, Any]]:
    esp = _parse_json_obj(row_or_dict.get("metricas_especificas") if isinstance(row_or_dict, dict) else getattr(row_or_dict, "get", lambda *_: None)("metricas_especificas"))
    rosa = esp.get("rosa_orientaciones")
    return rosa if isinstance(rosa, list) else []


def construir_fig_rosa_orientaciones(
    rosa: List[Dict[str, Any]],
    titulo: str = "Rosa de Orientaciones (Azimut Axial)",
    color: str = "#0f766e",
    height: int = 340,
) -> go.Figure:
    """
    Construye una Rosa de Orientaciones axial simétrica (0°–180° reflejada a 180°–360°)
    usando Plotly Barpolar con Norte (0°) arriba y giro horario.
    """
    fig = go.Figure()
    if rosa:
        thetas = [float(b["bin_centro_deg"]) for b in rosa] + [float(b["bin_centro_deg"]) + 180.0 for b in rosa]
        rs = [float(b["pct_longitud"]) for b in rosa] + [float(b["pct_longitud"]) for b in rosa]
        fig.add_trace(
            go.Barpolar(
                r=rs,
                theta=thetas,
                width=[13.5] * len(thetas),
                marker_color=color,
                marker_line_color="#ffffff",
                marker_line_width=1.0,
                opacity=0.82,
                name="% longitud",
                hovertemplate="Azimut %{theta:.1f}°<br>%{r:.1f}% longitud<extra></extra>",
            )
        )
    fig.update_layout(
        title=titulo,
        height=height,
        margin=dict(l=28, r=28, t=48, b=24),
        polar=dict(
            angularaxis=dict(
                direction="clockwise",
                rotation=90,
                tickmode="array",
                tickvals=[0, 45, 90, 135, 180, 225, 270, 315],
                ticktext=["N (0°)", "NE", "E (90°)", "SE", "S", "SO", "O", "NO"],
            ),
            radialaxis=dict(ticksuffix="%", angle=45),
        ),
        showlegend=False,
    )
    return fig


def construir_svg_rosa_orientaciones(
    rosa: List[Dict[str, Any]],
    color: str = "#0f766e",
    size: int = 150,
) -> str:
    """Genera una rosa de orientaciones axial en SVG puro (sin JS ni CDN) para reportes HTML->PDF."""
    cx = cy = size / 2.0
    r_max = size * 0.38
    if not rosa:
        return (
            f'<svg width="{size}" height="{size}" viewBox="0 0 {size} {size}" '
            f'xmlns="http://www.w3.org/2000/svg">'
            f'<circle cx="{cx}" cy="{cy}" r="{r_max}" fill="#f8fafc" stroke="#cbd5e1" stroke-width="1"/>'
            f'<text x="{cx}" y="{cy+4}" text-anchor="middle" font-size="10" fill="#64748b">Sin datos</text></svg>'
        )

    max_pct = max([float(b.get("pct_longitud", 0.0)) for b in rosa] + [1.0])
    partes = [
        f'<svg width="{size}" height="{size}" viewBox="0 0 {size} {size}" xmlns="http://www.w3.org/2000/svg">',
        f'<circle cx="{cx}" cy="{cy}" r="{r_max:.1f}" fill="#f8fafc" stroke="#cbd5e1" stroke-width="1"/>',
        f'<circle cx="{cx}" cy="{cy}" r="{r_max*0.5:.1f}" fill="none" stroke="#e2e8f0" stroke-dasharray="2,2"/>',
        f'<line x1="{cx}" y1="{cy-r_max:.1f}" x2="{cx}" y2="{cy+r_max:.1f}" stroke="#e2e8f0" stroke-width="0.8"/>',
        f'<line x1="{cx-r_max:.1f}" y1="{cy}" x2="{cx+r_max:.1f}" y2="{cy}" stroke="#e2e8f0" stroke-width="0.8"/>',
    ]

    for b in rosa:
        pct = float(b.get("pct_longitud", 0.0))
        if pct <= 0:
            continue
        r = (pct / max_pct) * r_max
        a0 = float(b["bin_inicio_deg"])
        a1 = float(b["bin_fin_deg"])
        for offset in (0.0, 180.0):
            # 0° = Norte (-90° en SVG), sentido horario
            th0 = math.radians(a0 + offset - 90.0)
            th1 = math.radians(a1 + offset - 90.0)
            x1 = cx + r * math.cos(th0)
            y1 = cy + r * math.sin(th0)
            x2 = cx + r * math.cos(th1)
            y2 = cy + r * math.sin(th1)
            partes.append(
                f'<path d="M {cx:.1f} {cy:.1f} L {x1:.1f} {y1:.1f} A {r:.1f} {r:.1f} 0 0 1 {x2:.1f} {y2:.1f} Z" '
                f'fill="{color}" fill-opacity="0.72" stroke="#ffffff" stroke-width="0.6"/>'
            )

    partes.extend([
        f'<text x="{cx}" y="11" text-anchor="middle" font-size="9" font-weight="700" fill="#334155">N</text>',
        f'<text x="{size-7}" y="{cy+3}" text-anchor="middle" font-size="9" font-weight="700" fill="#334155">E</text>',
        f'<text x="{cx}" y="{size-4}" text-anchor="middle" font-size="9" font-weight="700" fill="#334155">S</text>',
        f'<text x="8" y="{cy+3}" text-anchor="middle" font-size="9" font-weight="700" fill="#334155">O</text>',
        "</svg>",
    ])
    return "".join(partes)


def _construir_svg_dispersion_d2d_lac(df: pd.DataFrame, width: int = 620, height: int = 260) -> str:
    """Gráfico SVG autocontenido D₂D vs. Lacunaridad para Cuadernos de Sesión HTML->PDF."""
    df_p = df.dropna(subset=["dimension_fractal_2d", "lacunaridad_media"]).copy()
    if df_p.empty:
        return "<p style='color:#64748b;font-size:0.84rem;'>No hay suficientes fichas con D₂D y Λ para graficar.</p>"

    ml, mr, mt, mb = 52, 24, 20, 42
    pw, ph = width - ml - mr, height - mt - mb
    x_min, x_max = 1.0, 2.0
    y_vals = df_p["lacunaridad_media"].astype(float).values
    y_min = max(0.8, float(np.nanmin(y_vals)) * 0.90)
    y_max = max(y_min + 0.5, float(np.nanmax(y_vals)) * 1.10)

    def sx(v: float) -> float:
        return ml + (max(x_min, min(x_max, v)) - x_min) / (x_max - x_min) * pw

    def sy(v: float) -> float:
        return mt + ph - (max(y_min, min(y_max, v)) - y_min) / (y_max - y_min) * ph

    partes = [
        f'<svg width="100%" viewBox="0 0 {width} {height}" style="max-width:{width}px;background:#ffffff;border:1px solid #e2e8f0;border-radius:8px;" xmlns="http://www.w3.org/2000/svg">',
        f'<rect x="{ml}" y="{mt}" width="{pw}" height="{ph}" fill="#f8fafc" stroke="#cbd5e1" stroke-width="0.8"/>',
    ]
    for xv in (1.2, 1.4, 1.6, 1.8):
        px = sx(xv)
        partes.append(f'<line x1="{px:.1f}" y1="{mt}" x2="{px:.1f}" y2="{mt+ph}" stroke="#e2e8f0" stroke-dasharray="3,3"/>')
        partes.append(f'<text x="{px:.1f}" y="{mt+ph+14}" text-anchor="middle" font-size="10" fill="#475569">{xv:.1f}</text>')
    for i in range(5):
        yv = y_min + (y_max - y_min) * (i / 4.0)
        py = sy(yv)
        partes.append(f'<line x1="{ml}" y1="{py:.1f}" x2="{ml+pw}" y2="{py:.1f}" stroke="#e2e8f0" stroke-dasharray="3,3"/>')
        partes.append(f'<text x="{ml-6}" y="{py+3:.1f}" text-anchor="end" font-size="10" fill="#475569">{yv:.2f}</text>')

    for _, row in df_p.iterrows():
        px = sx(float(row["dimension_fractal_2d"]))
        py = sy(float(row["lacunaridad_media"]))
        col = _color_tip(row.get("tipologia"))
        partes.append(f'<circle cx="{px:.1f}" cy="{py:.1f}" r="5.5" fill="{col}" fill-opacity="0.85" stroke="#ffffff" stroke-width="1"/>')

    partes.extend([
        f'<text x="{ml+pw/2:.1f}" y="{height-8}" text-anchor="middle" font-size="11" font-weight="600" fill="#334155">Dimensión Fractal Proyectada (D₂D)</text>',
        f'<text x="14" y="{mt+ph/2:.1f}" text-anchor="middle" font-size="11" font-weight="600" fill="#334155" transform="rotate(-90 14 {mt+ph/2:.1f})">Lacunaridad (Λ)</text>',
        "</svg>",
    ])
    return "".join(partes)


def _limpiar_para_json(val: Any) -> Any:
    if isinstance(val, (np.integer,)):
        return int(val)
    if isinstance(val, (np.floating, float)):
        return None if (math.isnan(float(val)) or math.isinf(float(val))) else float(val)
    if isinstance(val, (np.bool_,)):
        return bool(val)
    if isinstance(val, pd.Timestamp):
        return val.isoformat()
    try:
        if pd.isna(val):
            return None
    except Exception:
        pass
    return val


def construir_geojson_catalogo_puntos(df: pd.DataFrame) -> Dict[str, Any]:
    """Exporta todas las fichas filtradas como GeoJSON FeatureCollection de puntos WGS84."""
    feats: List[Dict[str, Any]] = []
    if df is not None and not df.empty:
        df_geo = df.dropna(subset=["latitud", "longitud"])
        for _, row in df_geo.iterrows():
            props = {
                c: _limpiar_para_json(row[c])
                for c in df_geo.columns
                if c not in ("thumbnail_b64", "metricas_especificas")
            }
            feats.append(
                {
                    "type": "Feature",
                    "geometry": {
                        "type": "Point",
                        "coordinates": [float(row["longitud"]), float(row["latitud"])],
                    },
                    "properties": props,
                }
            )
    return {
        "type": "FeatureCollection",
        "name": "fractaloteca_fichas_sihcli_poter",
        "metadata": {
            "crs": "EPSG:4326",
            "n_fichas": len(feats),
            "generado_en": datetime.now().isoformat(),
        },
        "features": feats,
    }


def _dibujar_mapa_fractaloteca(df_map: pd.DataFrame, height: int = 390) -> go.Figure:
    """Mapa interactivo coloreado por tipología con soporte Scattermap / Scattermapbox."""
    fig = go.Figure()
    if df_map.empty:
        return fig

    c_lat = float(df_map["latitud"].mean())
    c_lon = float(df_map["longitud"].mean())
    usa_scattermap = hasattr(go, "Scattermap")

    for tip_id, grp in df_map.groupby("tipologia"):
        t_info = ft.obtener_tipologia(str(tip_id))
        textos = []
        for _, r in grp.iterrows():
            etq = r.get("especie_o_etiqueta") or r.get("nombre_muestra") or f"ID #{r.get('id')}"
            dens_txt = ""
            if r.get("densidad_red") is not None and pd.notna(r.get("densidad_red")) and r.get("unidad_densidad"):
                dens_txt = f" | Dens={float(r['densidad_red']):.2f} {r['unidad_densidad']}"
            textos.append(
                f"<b>{_esc(etq)}</b> (ID #{r.get('id')})<br>"
                f"{t_info['icono']} {t_info['nombre']}<br>"
                f"D₂D={_fmt(r.get('dimension_fractal_2d'), 3)} | Λ={_fmt(r.get('lacunaridad_media'), 2)}{dens_txt}<br>"
                f"Territorio: {_esc(r.get('territorio'))}"
                + (f" · Sesión: {_esc(r.get('sesion_coleccion'))}" if r.get("sesion_coleccion") else "")
            )
        trace_cls = go.Scattermap if usa_scattermap else go.Scattermapbox
        fig.add_trace(
            trace_cls(
                lat=grp["latitud"],
                lon=grp["longitud"],
                mode="markers",
                name=f"{t_info['icono']} {t_info['nombre']} ({len(grp)})",
                marker=dict(size=13, color=t_info["color_hex"], opacity=0.92),
                hovertext=textos,
                hoverinfo="text",
            )
        )

    mapa_cfg = dict(style="open-street-map", center=dict(lat=c_lat, lon=c_lon), zoom=10)
    if usa_scattermap:
        fig.update_layout(map=mapa_cfg)
    else:
        fig.update_layout(mapbox=mapa_cfg)
    fig.update_layout(
        height=height,
        margin=dict(l=0, r=0, t=10, b=0),
        legend=dict(orientation="h", yanchor="bottom", y=1.01, xanchor="left", x=0.0),
    )
    return fig


# ==============================================================================
# 2. GENERADOR DE CUADERNO DE SESIÓN AUTOCONTENIDO (HTML -> PDF)
# ==============================================================================
def construir_cuaderno_sesion_html(
    titulo_sesion: str,
    df_sesion: pd.DataFrame,
    descripcion: str = "",
) -> str:
    """
    Genera un Cuaderno Fractal consolidado autocontenido HTML/CSS optimizado para
    impresión a PDF (@media print, A4), con miniaturas Base64, SVG inline de dispersión
    D₂D vs. Λ y tabla resumen por tipología. Sin dependencias externas ni CDN.
    """
    fecha_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    n_tot = len(df_sesion)
    n_tips = int(df_sesion["tipologia"].nunique()) if (not df_sesion.empty and "tipologia" in df_sesion.columns) else 0
    d_prom = df_sesion["dimension_fractal_2d"].dropna().mean() if ("dimension_fractal_2d" in df_sesion.columns and not df_sesion.empty) else np.nan
    l_prom = df_sesion["lacunaridad_media"].dropna().mean() if ("lacunaridad_media" in df_sesion.columns and not df_sesion.empty) else np.nan
    n_esc = int(df_sesion["escala_calibrada"].fillna(False).sum()) if ("escala_calibrada" in df_sesion.columns and not df_sesion.empty) else 0

    # Tabla resumen por tipología
    filas_res = ""
    if not df_sesion.empty and "tipologia" in df_sesion.columns:
        for tip_id, grp in df_sesion.groupby("tipologia"):
            t_info = ft.obtener_tipologia(str(tip_id))
            d_m = grp["dimension_fractal_2d"].dropna().mean()
            l_m = grp["lacunaridad_media"].dropna().mean()
            rb_m = grp["relacion_bifurcacion_rb"].dropna().mean() if "relacion_bifurcacion_rb" in grp.columns else np.nan
            o_m = grp["orden_strahler_max"].dropna().mean() if "orden_strahler_max" in grp.columns else np.nan
            filas_res += (
                f"<tr>"
                f"<td style='border-left:4px solid {t_info['color_hex']};font-weight:600;'>{_esc(t_info['icono'])} {_esc(t_info['nombre'])}</td>"
                f"<td class='num'>{len(grp)}</td>"
                f"<td class='num'>{_fmt(d_m, 3)}</td>"
                f"<td class='num'>{_fmt(l_m, 2)}</td>"
                f"<td class='num'>{_fmt(o_m, 1)}</td>"
                f"<td class='num'>{_fmt(rb_m, 2)}</td>"
                f"</tr>"
            )

    svg_scatter = _construir_svg_dispersion_d2d_lac(df_sesion)

    # Tarjetas individuales con miniatura
    cards_html = ""
    if not df_sesion.empty:
        for _, r in df_sesion.iterrows():
            tip_id = str(r.get("tipologia") or "vegetacion")
            t_info = ft.obtener_tipologia(tip_id)
            etq = r.get("especie_o_etiqueta") or r.get("nombre_muestra") or f"Ficha #{r.get('id')}"
            thumb = r.get("thumbnail_b64")
            if isinstance(thumb, str) and len(thumb) > 40:
                img_html = f'<img src="data:image/jpeg;base64,{thumb}" alt="miniatura" />'
            else:
                img_html = '<div class="no-img">Sin miniatura</div>'

            dens_html = ""
            if r.get("densidad_red") is not None and pd.notna(r.get("densidad_red")) and r.get("unidad_densidad"):
                dens_html = f"<div><b>Densidad:</b> {float(r['densidad_red']):.2f} {_esc(r['unidad_densidad'])}</div>"
            az_html = ""
            if r.get("azimut_dominante_deg") is not None and pd.notna(r.get("azimut_dominante_deg")):
                az_html = f"<div><b>Azimut:</b> {float(r['azimut_dominante_deg']):.1f}° · <b>H:</b> {_fmt(r.get('entropia_orientacion'), 2)}</div>"

            cards_html += (
                f"<div class='fcard' style='border-top:3px solid {t_info['color_hex']};'>"
                f"<div class='fcard-head'>"
                f"<span class='pill' style='background:{t_info['color_hex']}18;color:{t_info['color_hex']};'>{_esc(t_info['icono'])} {_esc(t_info['nombre'].split(' ')[0])}</span>"
                f"<span class='fid'>ID #{_esc(r.get('id'))}</span>"
                f"</div>"
                f"<div class='fimg'>{img_html}</div>"
                f"<div class='ftitle'>{_esc(etq)}</div>"
                f"<div class='fmeta'>{_esc(r.get('territorio'))}"
                + (f" · {_esc(r.get('subtipo'))}" if r.get("subtipo") else "")
                + f"</div>"
                f"<div class='fstats'>"
                f"<div><b>D₂D:</b> {_fmt(r.get('dimension_fractal_2d'), 3)} (R²={_fmt(r.get('r2_ajuste'), 3)})</div>"
                f"<div><b>Λ:</b> {_fmt(r.get('lacunaridad_media'), 2)} · <b>Poros:</b> {_fmt(r.get('porosidad_optica_pct'), 1, '%')}</div>"
                f"<div><b>Strahler:</b> Ord {_fmt(r.get('orden_strahler_max'), 0)} · <b>Rb:</b> {_fmt(r.get('relacion_bifurcacion_rb'), 2)}</div>"
                f"{dens_html}{az_html}"
                f"</div></div>"
            )

    return f"""<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="utf-8" />
<title>Cuaderno Fractaloteca — {_esc(titulo_sesion)}</title>
<style>
  @page {{ size: A4; margin: 13mm; }}
  * {{ box-sizing: border-box; }}
  body {{ font-family: 'Segoe UI', Roboto, Arial, sans-serif; color: #0f172a; margin: 0; padding: 20px; background: #f8fafc; }}
  .sheet {{ max-width: 1020px; margin: 0 auto; background: #fff; padding: 28px 32px; border-radius: 10px; box-shadow: 0 2px 12px rgba(15,23,42,0.08); }}
  header {{ display: flex; justify-content: space-between; align-items: flex-start; border-bottom: 3px solid #0f766e; padding-bottom: 12px; margin-bottom: 18px; gap: 16px; }}
  h1 {{ margin: 0; font-size: 1.45rem; color: #0f172a; }}
  .sub {{ color: #475569; font-size: 0.88rem; margin-top: 4px; }}
  .badge {{ background: #ecfdf5; color: #065f46; border: 1px solid #a7f3d0; padding: 5px 10px; border-radius: 6px; font-size: 0.78rem; font-weight: 700; text-align: right; white-space: nowrap; }}
  .kpi4 {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 10px; margin-bottom: 16px; }}
  .kpi {{ border: 1px solid #e2e8f0; border-left: 4px solid #0f766e; border-radius: 7px; padding: 10px 12px; background: #f8fafc; }}
  .kpi .k {{ font-size: 0.70rem; text-transform: uppercase; color: #64748b; font-weight: 700; }}
  .kpi .v {{ font-size: 1.24rem; font-weight: 700; color: #0f172a; margin-top: 2px; }}
  h2 {{ font-size: 1.06rem; color: #0f766e; border-bottom: 1px solid #e2e8f0; padding-bottom: 4px; margin: 20px 0 10px 0; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 0.82rem; margin-bottom: 14px; }}
  th, td {{ border: 1px solid #e2e8f0; padding: 6px 8px; text-align: left; }}
  th {{ background: #f1f5f9; color: #1e293b; font-weight: 700; }}
  td.num, th.num {{ text-align: right; font-variant-numeric: tabular-nums; }}
  .cgrid {{ display: grid; grid-template-columns: repeat(3, 1fr); gap: 12px; margin-top: 10px; }}
  .fcard {{ border: 1px solid #e2e8f0; border-radius: 8px; padding: 10px; background: #ffffff; break-inside: avoid; }}
  .fcard-head {{ display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px; }}
  .pill {{ padding: 2px 7px; border-radius: 999px; font-size: 0.70rem; font-weight: 700; }}
  .fid {{ font-size: 0.70rem; color: #64748b; }}
  .fimg {{ height: 125px; background: #f1f5f9; border-radius: 6px; display: flex; align-items: center; justify-content: center; overflow: hidden; margin-bottom: 6px; }}
  .fimg img {{ max-width: 100%; max-height: 100%; object-fit: contain; }}
  .no-img {{ font-size: 0.75rem; color: #94a3b8; }}
  .ftitle {{ font-size: 0.86rem; font-weight: 700; color: #0f172a; line-height: 1.25; }}
  .fmeta {{ font-size: 0.73rem; color: #64748b; margin: 2px 0 6px 0; }}
  .fstats {{ font-size: 0.74rem; color: #334155; line-height: 1.4; border-top: 1px solid #f1f5f9; padding-top: 5px; }}
  .btn-print {{ background: #0f766e; color: #fff; border: none; padding: 8px 16px; border-radius: 6px; cursor: pointer; font-weight: 600; margin-bottom: 12px; }}
  footer {{ margin-top: 22px; border-top: 1px solid #e2e8f0; padding-top: 8px; font-size: 0.74rem; color: #64748b; display: flex; justify-content: space-between; }}
  @media print {{ body {{ background: #fff; padding: 0; }} .sheet {{ box-shadow: none; padding: 0; }} .btn-print {{ display: none; }} .cgrid {{ grid-template-columns: repeat(3, 1fr); }} }}
</style>
</head>
<body>
<div class="sheet">
  <button class="btn-print" onclick="window.print()">🖨️ Imprimir / Guardar como PDF</button>
  <header>
    <div>
      <h1>Cuaderno Fractaloteca — {_esc(titulo_sesion)}</h1>
      <div class="sub">{_esc(descripcion or 'Compendio comparativo de geometría fractal, topología de redes y escala física en SIHCLI-POTER.')}</div>
    </div>
    <div class="badge">SIHCLI-POTER · Fractaloteca<br/>Generado: {_esc(fecha_str)}</div>
  </header>

  <div class="kpi4">
    <div class="kpi"><div class="k">Fichas en Cuaderno</div><div class="v">{n_tot}</div></div>
    <div class="kpi"><div class="k">Tipologías Representadas</div><div class="v">{n_tips}</div></div>
    <div class="kpi"><div class="k">D₂D Promedio (Λ)</div><div class="v">{_fmt(d_prom, 3)} ({_fmt(l_prom, 2)})</div></div>
    <div class="kpi"><div class="k">Con Escala Calibrada</div><div class="v">{n_esc} / {n_tot}</div></div>
  </div>

  <h2>1. Resumen Estadístico por Tipología</h2>
  <table>
    <thead><tr><th>Tipología</th><th class="num">Fichas</th><th class="num">D₂D prom.</th><th class="num">Λ prom.</th><th class="num">Ord. Strahler</th><th class="num">Rb prom.</th></tr></thead>
    <tbody>{filas_res}</tbody>
  </table>

  <h2>2. Espacio Morfométrico (D₂D vs. Lacunaridad Λ)</h2>
  <div style="text-align:center;">{svg_scatter}</div>

  <h2>3. Catálogo de Fichas de la Sesión ({n_tot})</h2>
  <div class="cgrid">{cards_html}</div>

  <footer>
    <span>SIHCLI-POTER · Laboratorio Ecohidrológico y Fractaloteca Territorial</span>
    <span>Métricas adimensionales (D₂D ∈ [1.0, 2.0], Λ) y físicas escaladas</span>
  </footer>
</div>
</body>
</html>"""


# ==============================================================================
# 3. VISTA 1: EXPLORADOR VISUAL DE LA FRACTALOTECA
# ==============================================================================
def render_explorador_fractaloteca(nombre_territorio: str = "Territorio Activo") -> None:
    import streamlit as st

    st.subheader("🗂️ Explorador Visual de la Fractaloteca (Supabase PostGIS)")
    st.caption(
        "Filtra tus muestras por tipología, sub-escala, región, cuenca, territorio o sesión temática; "
        "visualízalas en el mapa espacial, inspecciona miniaturas y reclasifica colecciones."
    )

    facetas = fdb.listar_facetas_fractaloteca()
    tips_disp = ft.listar_tipologias()
    tip_map_lbl = {t["id"]: t["label"] for t in tips_disp}
    tip_ids_todos = [t["id"] for t in tips_disp]

    with st.expander("🔎 Filtros Multidimensionales", expanded=True):
        fc1, fc2, fc3, fc4 = st.columns([1.6, 1.0, 1.0, 1.0])
        tips_sel = fc1.multiselect(
            "Tipologías:",
            options=tip_ids_todos,
            default=[],
            format_func=lambda k: tip_map_lbl.get(k, k),
            placeholder="Todas las tipologías",
            key="ft_exp_tips",
        )
        opc_terr = ["Todos los territorios", f"Solo {nombre_territorio}"] + [
            t for t in facetas["territorios"] if t.upper() != str(nombre_territorio).upper()
        ]
        terr_choice = fc2.selectbox("Territorio:", options=opc_terr, key="ft_exp_terr")
        terr_filtro = (
            nombre_territorio if terr_choice == f"Solo {nombre_territorio}"
            else (None if terr_choice == "Todos los territorios" else terr_choice)
        )
        opc_ses = ["Todas"] + facetas["sesiones"]
        ses_sel = fc3.selectbox("Sesión / Colección:", options=opc_ses, key="ft_exp_ses")
        opc_reg = ["Todas"] + facetas["regiones"]
        reg_sel = fc4.selectbox("Región / Subregión:", options=opc_reg, key="ft_exp_reg")

        fc5, fc6, fc7, fc8 = st.columns([1.1, 1.0, 0.9, 1.0])
        cuenca_sel = fc5.selectbox("Cuenca:", options=["Todas"] + facetas["cuencas"], key="ft_exp_cuenca")
        fuente_sel = fc6.selectbox("Fuente captura:", options=["Todas"] + facetas["fuentes"], key="ft_exp_fuente")
        solo_esc = fc7.checkbox("Solo con escala física", value=False, key="ft_exp_esc")
        if fc8.button("🔄 Refrescar catálogo", key="ft_exp_refresh", width="stretch"):
            pass

    df_cat, err_cat = fdb.listar_fichas_fractales_postgis(
        territorio=terr_filtro,
        limite=300,
        tipologia=tips_sel if tips_sel else None,
        sesion_coleccion=None if ses_sel == "Todas" else ses_sel,
        region_subregion=None if reg_sel == "Todas" else reg_sel,
        cuenca=None if cuenca_sel == "Todas" else cuenca_sel,
        fuente_captura=None if fuente_sel == "Todas" else fuente_sel,
        solo_con_escala=solo_esc,
        incluir_miniatura=True,
        incluir_metricas_json=True,
    )

    if err_cat:
        st.error(f"No fue posible consultar Supabase PostGIS: {err_cat}")
        return
    if df_cat.empty:
        st.info("No se encontraron fichas para los filtros activos. Analiza y guarda una estructura en el **Laboratorio**.")
        return

    # KPIs del subconjunto filtrado
    k1, k2, k3, k4, k5 = st.columns(5)
    k1.metric("Fichas filtradas", f"{len(df_cat):,}")
    k2.metric("Tipologías", f"{df_cat['tipologia'].nunique()}")
    k3.metric("D₂D promedio", _fmt(df_cat["dimension_fractal_2d"].dropna().mean(), 3))
    k4.metric("Λ promedio", _fmt(df_cat["lacunaridad_media"].dropna().mean(), 2))
    n_cal = int(df_cat["escala_calibrada"].fillna(False).sum()) if "escala_calibrada" in df_cat.columns else 0
    k5.metric("Escala calibrada", f"{n_cal} / {len(df_cat)}")

    # Mapa interactivo coloreado por tipología
    df_map = df_cat.dropna(subset=["latitud", "longitud"]).copy()
    if not df_map.empty:
        st.plotly_chart(_dibujar_mapa_fractaloteca(df_map, height=380), width="stretch")

    # Galería de tarjetas visuales con miniatura
    st.markdown("#### 🖼️ Galería de Fichas")
    n_mostrar = min(len(df_cat), 30)
    if len(df_cat) > 30:
        n_mostrar = st.slider("Fichas a mostrar en galería:", 6, min(len(df_cat), 90), 30, step=6, key="ft_exp_nshow")

    cols_gal = st.columns(3)
    for idx, (_, row) in enumerate(df_cat.head(n_mostrar).iterrows()):
        tip_id = str(row.get("tipologia") or "vegetacion")
        t_info = ft.obtener_tipologia(tip_id)
        etq = row.get("especie_o_etiqueta") or row.get("nombre_muestra") or f"ID #{row.get('id')}"
        thumb = row.get("thumbnail_b64")
        img_block = (
            f'<img src="data:image/jpeg;base64,{thumb}" style="max-height:130px;max-width:100%;object-fit:contain;border-radius:4px;" />'
            if (isinstance(thumb, str) and len(thumb) > 40)
            else '<span style="color:#94a3b8;font-size:0.78rem;">Sin miniatura</span>'
        )
        dens_line = ""
        if row.get("densidad_red") is not None and pd.notna(row.get("densidad_red")) and row.get("unidad_densidad"):
            dens_line = f"<br/><b>Densidad:</b> {float(row['densidad_red']):.2f} {_esc(row['unidad_densidad'])}"
        az_line = ""
        if row.get("azimut_dominante_deg") is not None and pd.notna(row.get("azimut_dominante_deg")):
            az_line = f" · <b>Az:</b> {float(row['azimut_dominante_deg']):.1f}°"
        ses_badge = (
            f'<span style="background:#f1f5f9;color:#334155;padding:1px 6px;border-radius:4px;font-size:0.70rem;">📓 {_esc(row["sesion_coleccion"])}</span>'
            if row.get("sesion_coleccion") else ""
        )
        card_html = (
            f'<div style="border:1px solid #e2e8f0;border-top:3px solid {t_info["color_hex"]};border-radius:8px;'
            f'padding:10px;background:#ffffff;margin-bottom:12px;box-shadow:0 1px 2px rgba(15,23,42,0.04);">'
            f'<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;">'
            f'<span style="background:{t_info["color_hex"]}1A;color:{t_info["color_hex"]};padding:2px 8px;border-radius:999px;font-size:0.72rem;font-weight:700;">'
            f'{_esc(_etiqueta_corta_tip(tip_id))}</span>'
            f'<span style="font-size:0.72rem;color:#64748b;">ID #{row.get("id")}</span></div>'
            f'<div style="height:138px;background:#f8fafc;border-radius:6px;display:flex;align-items:center;justify-content:center;margin-bottom:6px;">{img_block}</div>'
            f'<div style="font-size:0.88rem;font-weight:700;color:#0f172a;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">{_esc(etq)}</div>'
            f'<div style="font-size:0.74rem;color:#64748b;margin:2px 0 6px 0;">{_esc(row.get("territorio"))}'
            + (f" · {_esc(row.get('subtipo'))}" if row.get("subtipo") else "")
            + f" {ses_badge}</div>"
            f'<div style="font-size:0.76rem;color:#334155;line-height:1.45;border-top:1px solid #f1f5f9;padding-top:5px;">'
            f'<b>D₂D:</b> {_fmt(row.get("dimension_fractal_2d"), 3)} · <b>Λ:</b> {_fmt(row.get("lacunaridad_media"), 2)} · <b>Ord:</b> {_fmt(row.get("orden_strahler_max"), 0)}{az_line}'
            f'{dens_line}</div></div>'
        )
        cols_gal[idx % 3].markdown(card_html, unsafe_allow_html=True)

    # Tabla completa + descargas
    with st.expander("📋 Tabla Completa y Exportación del Subconjunto (CSV / GeoJSON)", expanded=False):
        cols_vista = [
            c for c in [
                "id", "creado_en", "tipologia", "subtipo", "sesion_coleccion", "territorio",
                "region_subregion", "cuenca", "especie_o_etiqueta", "dimension_fractal_2d",
                "r2_ajuste", "lacunaridad_media", "porosidad_optica_pct", "orden_strahler_max",
                "relacion_bifurcacion_rb", "razon_davinci_mediana", "densidad_red", "unidad_densidad",
                "sinuosidad_media", "azimut_dominante_deg", "entropia_orientacion",
                "n_ciclos_cerrados", "fuente_captura", "latitud", "longitud",
            ] if c in df_cat.columns
        ]
        st.dataframe(df_cat[cols_vista], width="stretch", hide_index=True)

        d1, d2 = st.columns(2)
        df_csv = df_cat.drop(columns=["thumbnail_b64", "metricas_especificas"], errors="ignore")
        d1.download_button(
            "📥 Descargar Catálogo Filtrado (CSV)",
            data=df_csv.to_csv(index=False).encode("utf-8"),
            file_name="fractaloteca_catalogo.csv",
            mime="text/csv",
            key="ft_exp_dl_csv",
            width="stretch",
        )
        gj_pts = construir_geojson_catalogo_puntos(df_cat)
        d2.download_button(
            "🌍 Descargar Puntos Georreferenciados (GeoJSON WGS84)",
            data=json.dumps(gj_pts, ensure_ascii=False, indent=2).encode("utf-8"),
            file_name="fractaloteca_puntos_wgs84.geojson",
            mime="application/geo+json",
            key="ft_exp_dl_gj",
            width="stretch",
        )

    # Gestión / reclasificación / inspección detallada
    with st.expander("🛠️ Gestionar Ficha (Inspeccionar, Reclasificar en Sesión o Eliminar)", expanded=False):
        opciones_ids = {
            int(r["id"]): f"#{r['id']} · {_etiqueta_corta_tip(r['tipologia'])} · {r.get('especie_o_etiqueta') or r.get('nombre_muestra')}"
            for _, r in df_cat.iterrows()
        }
        id_sel = st.selectbox(
            "Selecciona una ficha:",
            options=list(opciones_ids.keys()),
            format_func=lambda i: opciones_ids[i],
            key="ft_exp_mgr_id",
        )
        row_sel = df_cat[df_cat["id"] == id_sel].iloc[0]

        g1, g2, g3 = st.columns(3)
        new_tip = g1.selectbox(
            "Tipología:",
            options=tip_ids_todos,
            index=tip_ids_todos.index(str(row_sel.get("tipologia"))) if str(row_sel.get("tipologia")) in tip_ids_todos else 0,
            format_func=lambda k: tip_map_lbl.get(k, k),
            key=f"ft_mgr_tip_{id_sel}",
        )
        subs_nt = ft.obtener_tipologia(new_tip)["subtipos"]
        sub_ids_nt = [s["id"] for s in subs_nt]
        cur_sub = str(row_sel.get("subtipo") or "")
        new_sub = g2.selectbox(
            "Subtipo:",
            options=sub_ids_nt,
            index=sub_ids_nt.index(cur_sub) if cur_sub in sub_ids_nt else 0,
            format_func=lambda sid: next((s["nombre"] for s in subs_nt if s["id"] == sid), sid),
            key=f"ft_mgr_sub_{id_sel}_{new_tip}",
        )
        new_ses = g3.text_input(
            "Sesión / Colección:",
            value=str(row_sel.get("sesion_coleccion") or ""),
            placeholder="Ej. Campaña Páramo Santa Inés 2026",
            key=f"ft_mgr_ses_{id_sel}",
        )

        g4, g5, g6 = st.columns(3)
        new_reg = g4.text_input("Región / Subregión:", value=str(row_sel.get("region_subregion") or ""), key=f"ft_mgr_reg_{id_sel}")
        new_cue = g5.text_input("Cuenca:", value=str(row_sel.get("cuenca") or ""), key=f"ft_mgr_cue_{id_sel}")
        new_etq = g6.text_input("Etiqueta / Especie:", value=str(row_sel.get("especie_o_etiqueta") or ""), key=f"ft_mgr_etq_{id_sel}")

        btn_c1, btn_c2, btn_c3 = st.columns([1.4, 1.2, 1.0])
        if btn_c1.button("💾 Actualizar metadatos", key=f"ft_mgr_save_{id_sel}", type="primary", width="stretch"):
            ok_u, msg_u = fdb.actualizar_metadatos_ficha_postgis(
                ficha_id=int(id_sel),
                tipologia=new_tip,
                subtipo=new_sub,
                sesion_coleccion=new_ses,
                region_subregion=new_reg,
                cuenca=new_cue,
                especie_o_etiqueta=new_etq,
            )
            if ok_u:
                st.success(msg_u)
            else:
                st.error(msg_u)
        if btn_c2.button("🔍 Ver detalle JSONB", key=f"ft_mgr_view_{id_sel}", width="stretch"):
            det, err_d = fdb.obtener_ficha_fractal_por_id(int(id_sel))
            if err_d:
                st.error(err_d)
            elif det:
                det_show = {k: v for k, v in det.items() if k != "thumbnail_b64"}
                st.json(det_show)
        if btn_c3.button("🗑️ Eliminar", key=f"ft_mgr_del_{id_sel}", width="stretch"):
            ok_d, msg_d = fdb.eliminar_ficha_fractal_postgis(int(id_sel))
            if ok_d:
                st.success(msg_d)
            else:
                st.error(msg_d)


# ==============================================================================
# 4. VISTA 2: ATLAS COMPARATIVO Y LEYES UNIVERSALES
# ==============================================================================
def render_atlas_comparativo(nombre_territorio: str = "Territorio Activo") -> None:
    import streamlit as st

    st.subheader("📊 Atlas Comparativo y Leyes de Escala Universales")
    st.caption(
        "Contrasta bosques, ríos, ciudades, fallas y redes biológicas en un mismo espacio morfométrico "
        "($D_{2D}$ vs. $\\Lambda$, escala física logarítmica y firmas direccionales)."
    )

    df_all, err_a = fdb.listar_fichas_fractales_postgis(
        limite=500, incluir_miniatura=True, incluir_metricas_json=True
    )
    if err_a:
        st.error(f"Error consultando la Fractaloteca: {err_a}")
        return
    if df_all.empty:
        st.info("Guarda al menos 2 fichas en el Laboratorio para explorar el Atlas Comparativo.")
        return

    # 📖 GUIA DE INTERPRETACION DEL ATLAS COMPARATIVO
    try:
        from modules.fractal_atlas_guide import render_guia_interpretacion_atlas as _render_guia_atlas
        _render_guia_atlas(df_all)
    except Exception:
        pass

    # 1. Espacio Morfométrico (D₂D vs Lacunaridad) + Escala Física vs D₂D
    cg1, cg2 = st.columns(2)
    with cg1:
        df_sc = df_all.dropna(subset=["dimension_fractal_2d", "lacunaridad_media"]).copy()
        fig_sp = go.Figure()
        if not df_sc.empty:
            for tip_id, grp in df_sc.groupby("tipologia"):
                t_info = ft.obtener_tipologia(str(tip_id))
                txt = [
                    f"<b>{_esc(r.get('especie_o_etiqueta') or r.get('nombre_muestra'))}</b><br>"
                    f"ID #{r['id']} · {r['territorio']}<br>"
                    f"D₂D={_fmt(r['dimension_fractal_2d'], 3)} | Λ={_fmt(r['lacunaridad_media'], 2)}<br>"
                    f"Orden Strahler: {_fmt(r.get('orden_strahler_max'), 0)}"
                    for _, r in grp.iterrows()
                ]
                fig_sp.add_trace(
                    go.Scatter(
                        x=grp["dimension_fractal_2d"],
                        y=grp["lacunaridad_media"],
                        mode="markers",
                        name=f"{t_info['icono']} {t_info['nombre'].split(' ')[0].rstrip(',;:')}",
                        marker=dict(
                            size=12,
                            color=t_info["color_hex"],
                            line=dict(color="#ffffff", width=1.2),
                        ),
                        hovertext=txt,
                        hoverinfo="text",
                    )
                )
        fig_sp.add_vrect(x0=1.0, x1=1.35, fillcolor="#e2e8f0", opacity=0.22, line_width=0, annotation_text="Lineal", annotation_position="top left")
        fig_sp.add_vrect(x0=1.35, x1=1.70, fillcolor="#ccfbf1", opacity=0.22, line_width=0, annotation_text="Ramificado", annotation_position="top left")
        fig_sp.add_vrect(x0=1.70, x1=2.0, fillcolor="#dcfce7", opacity=0.22, line_width=0, annotation_text="Compacto", annotation_position="top left")
        fig_sp.update_layout(
            title="Espacio Morfométrico Universal (D₂D vs. Lacunaridad Λ)",
            xaxis=dict(title="Dimensión Fractal Proyectada (D₂D)", range=[1.0, 2.02]),
            yaxis=dict(title="Lacunaridad (Λ)"),
            height=390,
            margin=dict(l=18, r=18, t=45, b=20),
            legend=dict(orientation="h", yanchor="bottom", y=-0.28, xanchor="center", x=0.5),
            plot_bgcolor="rgba(0,0,0,0)",
        )
        st.plotly_chart(fig_sp, width="stretch")

    with cg2:
        if "escala_fisica_m" in df_all.columns:
            df_esc = df_all.dropna(subset=["escala_fisica_m", "dimension_fractal_2d"]).copy()
            df_esc = df_esc[df_esc["escala_fisica_m"] > 0]
        else:
            df_esc = pd.DataFrame()

        if not df_esc.empty:
            fig_es = go.Figure()
            for tip_id, grp in df_esc.groupby("tipologia"):
                t_info = ft.obtener_tipologia(str(tip_id))
                fig_es.add_trace(
                    go.Scatter(
                        x=grp["escala_fisica_m"],
                        y=grp["dimension_fractal_2d"],
                        mode="markers",
                        name=f"{t_info['icono']} {t_info['nombre'].split(' ')[0].rstrip(',;:')}",
                        marker=dict(size=12, color=t_info["color_hex"], line=dict(color="#fff", width=1.2)),
                        hovertext=[
                            f"<b>{_esc(r.get('especie_o_etiqueta') or r.get('nombre_muestra'))}</b><br>"
                            f"Escala: {float(r['escala_fisica_m']):,.2f} m · D₂D={_fmt(r['dimension_fractal_2d'], 3)}"
                            for _, r in grp.iterrows()
                        ],
                        hoverinfo="text",
                    )
                )
            fig_es.update_layout(
                title="Invarianza Multiescala (Ancho Físico en metros vs. D₂D)",
                xaxis=dict(title="Ancho real de escena (m · escala log)", type="log"),
                yaxis=dict(title="D₂D", range=[1.0, 2.02]),
                height=390,
                margin=dict(l=18, r=18, t=45, b=20),
                legend=dict(orientation="h", yanchor="bottom", y=-0.28, xanchor="center", x=0.5),
                plot_bgcolor="rgba(0,0,0,0)",
            )
            st.plotly_chart(fig_es, width="stretch")
        else:
            st.info(
                "📏 Activa la **calibración de escala física** (mm, cm, m o km) al guardar nuevas fichas "
                "en el Laboratorio para comparar estructuras a lo largo de 6 órdenes de magnitud "
                "(desde una hoja de `0.1 m` hasta una cuenca de `50,000 m`)."
            )

    # 2. Distribuciones comparativas por tipología
    metricas_opc = {
        "Dimensión Fractal (D₂D)": "dimension_fractal_2d",
        "Lacunaridad (Λ)": "lacunaridad_media",
        "Porosidad óptica (%)": "porosidad_optica_pct",
        "Relación de bifurcación (Rb)": "relacion_bifurcacion_rb",
        "Entropía direccional (H)": "entropia_orientacion",
        "Anisotropía estructural (R)": "anisotropia_direccional",
        "Sinuosidad media": "sinuosidad_media",
        "Índice de anastomosis": "indice_anastomosis",
    }
    opc_disp = {lbl: col for lbl, col in metricas_opc.items() if col in df_all.columns and df_all[col].notna().any()}
    if opc_disp:
        m_lbl = st.selectbox("Distribución comparativa por tipología:", options=list(opc_disp.keys()), key="ft_atlas_dist_m")
        col_m = opc_disp[m_lbl]
        fig_box = go.Figure()
        for tip_id, grp in df_all.dropna(subset=[col_m]).groupby("tipologia"):
            t_info = ft.obtener_tipologia(str(tip_id))
            fig_box.add_trace(
                go.Box(
                    y=grp[col_m],
                    name=f"{t_info['icono']} {t_info['nombre'].split(' ')[0].rstrip(',;:')}",
                    marker_color=t_info["color_hex"],
                    boxpoints="all",
                    jitter=0.25,
                )
            )
        fig_box.update_layout(
            title=f"Comparación entre Tipologías — {m_lbl}",
            yaxis_title=m_lbl,
            height=330,
            margin=dict(l=18, r=18, t=42, b=20),
            plot_bgcolor="rgba(0,0,0,0)",
            showlegend=False,
        )
        st.plotly_chart(fig_box, width="stretch")

    # 3. Comparador lado a lado (2 a 4 fichas)
    st.markdown("---")
    st.markdown("#### ⚖️ Comparador Lado a Lado (2 a 4 Fichas)")
    opc_cmp = {
        int(r["id"]): f"#{r['id']} · {_etiqueta_corta_tip(r['tipologia'])} · {r.get('especie_o_etiqueta') or r.get('nombre_muestra')} (D₂D={_fmt(r.get('dimension_fractal_2d'), 2)})"
        for _, r in df_all.iterrows()
    }
    ids_all = list(opc_cmp.keys())
    default_cmp = ids_all[: min(2, len(ids_all))]
    ids_cmp = st.multiselect(
        "Elige entre 2 y 4 fichas para contrastar sus leyes estructurales:",
        options=ids_all,
        default=default_cmp,
        max_selections=4,
        format_func=lambda i: opc_cmp[i],
        key="ft_atlas_cmp_ids",
    )

    if len(ids_cmp) < 2:
        st.caption("Selecciona al menos 2 fichas arriba para activar el comparador.")
        return

    df_cmp = df_all[df_all["id"].isin(ids_cmp)].copy()
    cols_c = st.columns(len(df_cmp))
    for i, (_, r) in enumerate(df_cmp.iterrows()):
        t_info = ft.obtener_tipologia(str(r.get("tipologia")))
        thumb = r.get("thumbnail_b64")
        img_h = (
            f'<img src="data:image/jpeg;base64,{thumb}" style="max-height:130px;max-width:100%;object-fit:contain;border-radius:4px;"/>'
            if (isinstance(thumb, str) and len(thumb) > 40) else "Sin miniatura"
        )
        cols_c[i].markdown(
            f'<div style="border:1px solid #e2e8f0;border-top:3px solid {t_info["color_hex"]};border-radius:8px;padding:8px;text-align:center;background:#fff;">'
            f'<div style="font-size:0.74rem;font-weight:700;color:{t_info["color_hex"]};">{_esc(_etiqueta_corta_tip(r.get("tipologia")))} · #{r["id"]}</div>'
            f'<div style="height:135px;display:flex;align-items:center;justify-content:center;background:#f8fafc;border-radius:6px;margin:5px 0;">{img_h}</div>'
            f'<div style="font-size:0.82rem;font-weight:700;">{_esc(r.get("especie_o_etiqueta") or r.get("nombre_muestra"))}</div>'
            f'<div style="font-size:0.72rem;color:#64748b;">{_esc(r.get("territorio"))}</div></div>',
            unsafe_allow_html=True,
        )

    # Tabla comparativa transpuesta
    filas_t = []
    specs_t = [
        ("Tipología", lambda r: _etiqueta_tip(r.get("tipologia"))),
        ("Subtipo", lambda r: r.get("subtipo") or "—"),
        ("Dimensión Fractal (D₂D)", lambda r: _fmt(r.get("dimension_fractal_2d"), 4)),
        ("Bondad ajuste (R²)", lambda r: _fmt(r.get("r2_ajuste"), 4)),
        ("Lacunaridad (Λ)", lambda r: _fmt(r.get("lacunaridad_media"), 3)),
        ("Porosidad óptica (%)", lambda r: _fmt(r.get("porosidad_optica_pct"), 1, "%")),
        ("Orden Horton–Strahler", lambda r: _fmt(r.get("orden_strahler_max"), 0)),
        ("Bifurcación (Rb)", lambda r: _fmt(r.get("relacion_bifurcacion_rb"), 3)),
        ("Ángulo mediano (°)", lambda r: _fmt(r.get("angulo_mediano_deg"), 1, "°")),
        ("Da Vinci (ρ)", lambda r: _fmt(r.get("razon_davinci_mediana"), 3)),
        ("Ciclos / Anastomosis", lambda r: f"{_fmt(r.get('n_ciclos_cerrados'), 0)} ({_fmt(r.get('indice_anastomosis'), 2)})"),
        ("Sinuosidad media", lambda r: _fmt(r.get("sinuosidad_media"), 3)),
        ("Azimut / Entropía H", lambda r: f"{_fmt(r.get('azimut_dominante_deg'), 1, '°')} / {_fmt(r.get('entropia_orientacion'), 2)}"),
        ("Escala física (ancho)", lambda r: f"{float(r['escala_fisica_m']):,.2f} m" if (r.get("escala_fisica_m") and pd.notna(r.get("escala_fisica_m"))) else "Sin escala"),
        ("Densidad escalada", lambda r: f"{float(r['densidad_red']):.2f} {r.get('unidad_densidad') or ''}" if (r.get("densidad_red") is not None and pd.notna(r.get("densidad_red"))) else "N/D"),
    ]
    for lbl, fn in specs_t:
        d_row = {"Indicador": lbl}
        for _, r in df_cmp.iterrows():
            col_name = f"#{r['id']} · {str(r.get('especie_o_etiqueta') or r.get('nombre_muestra'))[:18]}"
            d_row[col_name] = fn(r)
        filas_t.append(d_row)
    st.dataframe(pd.DataFrame(filas_t), width="stretch", hide_index=True)

    # 🧠 SINTESIS AUTOMATICA DEL COMPARADOR LADO A LADO
    try:
        from modules.fractal_atlas_guide import render_sintesis_comparador_atlas as _render_sint_cmp
        _render_sint_cmp(df_cmp)
    except Exception:
        pass

    # Radar de firma estructural + Rosa superpuesta
    rc1, rc2 = st.columns(2)
    with rc1:
        ejes_r = ["Ocupación (D₂D)", "Rugosidad", "Porosidad", "Jerarquía (Ord.)", "Anisotropía"]
        fig_rad = go.Figure()
        for _, r in df_cmp.iterrows():
            d_n = min(1.0, max(0.0, (float(r.get("dimension_fractal_2d") or 1.0) - 1.0)))
            rug_n = min(1.0, float(r.get("rugosidad_borde") or 1.0) / 10.0)
            por_n = min(1.0, float(r.get("porosidad_optica_pct") or 0.0) / 100.0)
            ord_n = min(1.0, float(r.get("orden_strahler_max") or 0.0) / 8.0)
            ani_n = min(1.0, float(r.get("anisotropia_direccional") or 0.0))
            vals = [d_n, rug_n, por_n, ord_n, ani_n, d_n]
            fig_rad.add_trace(
                go.Scatterpolar(
                    r=vals,
                    theta=ejes_r + [ejes_r[0]],
                    fill="toself",
                    opacity=0.65,
                    name=f"#{r['id']} {_etiqueta_corta_tip(r.get('tipologia'))}",
                    line_color=_color_tip(r.get("tipologia")),
                )
            )
        fig_rad.update_layout(
            title="Firma Estructural Normalizada (0–1)",
            polar=dict(radialaxis=dict(visible=True, range=[0, 1])),
            height=340,
            margin=dict(l=30, r=30, t=45, b=24),
            legend=dict(orientation="h", y=-0.20),
        )
        st.plotly_chart(fig_rad, width="stretch")

    with rc2:
        fig_ro = go.Figure()
        hay_rosa = False
        for _, r in df_cmp.iterrows():
            rosa = _extraer_rosa(r.to_dict())
            if rosa:
                hay_rosa = True
                thetas = [float(b["bin_centro_deg"]) for b in rosa] + [float(b["bin_centro_deg"]) + 180.0 for b in rosa]
                rs = [float(b["pct_longitud"]) for b in rosa] + [float(b["pct_longitud"]) for b in rosa]
                fig_ro.add_trace(
                    go.Scatterpolar(
                        r=rs + [rs[0]],
                        theta=thetas + [thetas[0]],
                        mode="lines",
                        fill="toself",
                        opacity=0.45,
                        name=f"#{r['id']} {_etiqueta_corta_tip(r.get('tipologia'))}",
                        line=dict(color=_color_tip(r.get("tipologia")), width=2.2),
                    )
                )
        if hay_rosa:
            fig_ro.update_layout(
                title="Comparativa Direccional (Rosa de Orientaciones)",
                polar=dict(
                    angularaxis=dict(
                        direction="clockwise",
                        rotation=90,
                        tickmode="array",
                        tickvals=[0, 45, 90, 135, 180, 225, 270, 315],
                        ticktext=["N", "NE", "E", "SE", "S", "SO", "O", "NO"],
                    ),
                    radialaxis=dict(ticksuffix="%"),
                ),
                height=340,
                margin=dict(l=30, r=30, t=45, b=24),
                legend=dict(orientation="h", y=-0.20),
            )
            st.plotly_chart(fig_ro, width="stretch")
        else:
            st.info("Las fichas seleccionadas aún no tienen rosa de orientaciones (guarda nuevas muestras con el motor Fase 2+).")


# ==============================================================================
# 5. VISTA 3: CUADERNOS / SESIONES TEMÁTICAS EXPORTABLES
# ==============================================================================
def render_cuadernos_sesion(nombre_territorio: str = "Territorio Activo") -> None:
    import streamlit as st

    st.subheader("📓 Cuadernos y Sesiones Temáticas (Exportables HTML → PDF)")
    st.caption(
        "Agrupa campañas de campo, aulas de la Escuela Taller del Agua o portafolios de cuencas "
        "y descarga un cuaderno consolidado autocontenido listo para imprimir o compartir."
    )

    df_all, err = fdb.listar_fichas_fractales_postgis(
        limite=500, incluir_miniatura=True, incluir_metricas_json=True
    )
    if err:
        st.error(f"Error consultando Supabase PostGIS: {err}")
        return
    if df_all.empty:
        st.info("Aún no existen fichas guardadas en la Fractaloteca.")
        return

    if "sesion_coleccion" not in df_all.columns:
        df_all["sesion_coleccion"] = None

    ses_unicas = sorted({str(v).strip() for v in df_all["sesion_coleccion"].dropna() if str(v).strip()})
    opc_ses = ["Todas las fichas (Atlas General)", "Sin sesión asignada"] + ses_unicas
    ses_activa = st.selectbox("Selecciona el Cuaderno / Sesión:", options=opc_ses, key="ft_ses_sel")

    if ses_activa == "Todas las fichas (Atlas General)":
        df_s = df_all.copy()
        titulo_out = f"Atlas General ({len(df_s)} fichas)"
    elif ses_activa == "Sin sesión asignada":
        df_s = df_all[df_all["sesion_coleccion"].isna() | (df_all["sesion_coleccion"].astype(str).str.strip() == "")].copy()
        titulo_out = "Fichas sin sesión asignada"
    else:
        df_s = df_all[df_all["sesion_coleccion"].astype(str).str.strip() == ses_activa].copy()
        titulo_out = ses_activa

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Fichas en cuaderno", f"{len(df_s)}")
    c2.metric("Tipologías", f"{df_s['tipologia'].nunique()}" if not df_s.empty else "0")
    c3.metric("D₂D promedio", _fmt(df_s["dimension_fractal_2d"].dropna().mean(), 3) if not df_s.empty else "N/D")
    c4.metric("Territorios", f"{df_s['territorio'].nunique()}" if not df_s.empty else "0")

    if not df_s.empty:
        desc_in = st.text_input(
            "Nota introductoria para la portada del cuaderno:",
            value=f"Compendio morfométrico y biomimético — {titulo_out} · SIHCLI-POTER.",
            key="ft_ses_desc",
        )
        html_cuad = construir_cuaderno_sesion_html(titulo_out, df_s, descripcion=desc_in)
        slug = "".join(ch if ch.isalnum() else "_" for ch in titulo_out).strip("_")[:45] or "cuaderno"

        d1, d2, d3 = st.columns(3)
        d1.download_button(
            "🖨️ Descargar Cuaderno Completo (HTML → PDF)",
            data=html_cuad.encode("utf-8"),
            file_name=f"Cuaderno_Fractaloteca_{slug}.html",
            mime="text/html",
            key="ft_ses_dl_html",
            type="primary",
            width="stretch",
        )
        d2.download_button(
            "🌍 Exportar Puntos Sesión (GeoJSON WGS84)",
            data=json.dumps(construir_geojson_catalogo_puntos(df_s), ensure_ascii=False, indent=2).encode("utf-8"),
            file_name=f"Sesion_Fractaloteca_{slug}.geojson",
            mime="application/geo+json",
            key="ft_ses_dl_gj",
            width="stretch",
        )
        d3.download_button(
            "📥 Exportar Tabla Sesión (CSV)",
            data=df_s.drop(columns=["thumbnail_b64", "metricas_especificas"], errors="ignore").to_csv(index=False).encode("utf-8"),
            file_name=f"Sesion_Fractaloteca_{slug}.csv",
            mime="text/csv",
            key="ft_ses_dl_csv",
            width="stretch",
        )

        # Vista previa compacta
        cols_prev = [
            c for c in [
                "id", "tipologia", "subtipo", "especie_o_etiqueta", "territorio",
                "dimension_fractal_2d", "lacunaridad_media", "orden_strahler_max",
                "densidad_red", "unidad_densidad",
            ] if c in df_s.columns
        ]
        st.dataframe(df_s[cols_prev], width="stretch", hide_index=True)

    # Asignación en lote a una sesión
    with st.expander("➕ Asignar fichas existentes a una Sesión / Colección", expanded=False):
        opc_lote = {
            int(r["id"]): f"#{r['id']} · {_etiqueta_corta_tip(r['tipologia'])} · {r.get('especie_o_etiqueta') or r.get('nombre_muestra')}"
            for _, r in df_all.iterrows()
        }
        ids_lote = st.multiselect("Selecciona las fichas:", options=list(opc_lote.keys()), format_func=lambda i: opc_lote[i], key="ft_ses_lote_ids")
        destino_ses = st.text_input("Nombre de la sesión destino:", placeholder="Ej. Campaña Páramo de Santa Inés 2026", key="ft_ses_lote_nom")
        if st.button("📌 Asignar fichas seleccionadas", key="ft_ses_lote_btn", width="stretch"):
            if ids_lote and destino_ses.strip():
                ok_cnt = 0
                for fid in ids_lote:
                    ok_u, _ = fdb.actualizar_metadatos_ficha_postgis(ficha_id=int(fid), sesion_coleccion=destino_ses.strip())
                    if ok_u:
                        ok_cnt += 1
                st.success(f"Se asignaron {ok_cnt}/{len(ids_lote)} fichas a la sesión **{destino_ses.strip()}**.")
            else:
                st.warning("Selecciona al menos una ficha y escribe el nombre de la sesión.")


if __name__ == "__main__":
    print("Ejecutando autodiagnóstico de fractaloteca_ui.py...")
    df_mock = pd.DataFrame([
        {
            "id": 1, "tipologia": "vegetacion", "subtipo": "arbol_completo",
            "especie_o_etiqueta": "Roble andino (Quercus)", "nombre_muestra": "roble.jpg",
            "territorio": "MEDELLIN", "sesion_coleccion": "Campaña 2026",
            "latitud": 6.25, "longitud": -75.56,
            "dimension_fractal_2d": 1.749, "r2_ajuste": 0.996, "lacunaridad_media": 1.42,
            "porosidad_optica_pct": 38.5, "orden_strahler_max": 5, "relacion_bifurcacion_rb": 2.9,
            "densidad_red": 0.85, "unidad_densidad": "m/m²", "escala_calibrada": True,
            "azimut_dominante_deg": 12.0, "entropia_orientacion": 0.88, "thumbnail_b64": None,
            "metricas_especificas": {"rosa_orientaciones": [{"bin_inicio_deg": 0, "bin_fin_deg": 15, "bin_centro_deg": 7.5, "pct_longitud": 25.0}]},
        },
        {
            "id": 2, "tipologia": "hidrologia", "subtipo": "cuenca_dendritica",
            "especie_o_etiqueta": "Quebrada La Honda", "nombre_muestra": "honda.png",
            "territorio": "GUARNE", "sesion_coleccion": "Campaña 2026",
            "latitud": 6.28, "longitud": -75.44,
            "dimension_fractal_2d": 1.489, "r2_ajuste": 0.999, "lacunaridad_media": 3.21,
            "porosidad_optica_pct": 81.2, "orden_strahler_max": 4, "relacion_bifurcacion_rb": 3.4,
            "densidad_red": 1.30, "unidad_densidad": "km/km²", "escala_calibrada": True,
            "azimut_dominante_deg": 45.0, "entropia_orientacion": 0.91, "thumbnail_b64": None,
            "metricas_especificas": {},
        },
    ])
    html_nb = construir_cuaderno_sesion_html("Campaña 2026", df_mock)
    assert "<!DOCTYPE html>" in html_nb and "@media print" in html_nb and "<svg" in html_nb
    gj = construir_geojson_catalogo_puntos(df_mock)
    assert gj["type"] == "FeatureCollection" and len(gj["features"]) == 2
    fig_r = construir_fig_rosa_orientaciones(df_mock.iloc[0]["metricas_especificas"]["rosa_orientaciones"])
    assert fig_r is not None
    svg_r = construir_svg_rosa_orientaciones(df_mock.iloc[0]["metricas_especificas"]["rosa_orientaciones"])
    assert "<svg" in svg_r and "<path" in svg_r
    fig_m = _dibujar_mapa_fractaloteca(df_mock)
    assert len(fig_m.data) == 2
    print(f"  [Cuaderno HTML] OK ({len(html_nb):,} chars) | [GeoJSON] OK (2 pts) | [Rosa SVG+Plotly] OK | [Mapa] OK")
    print("fractaloteca_ui.py verificado con éxito.")