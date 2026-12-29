# frontend/modules/fractal_rainbow_portfolio.py
"""
Fase 6E — Portafolio Prescriptivo de Infraestructura "Arcoíris" (Verde · Azul ·
Híbrida/SbE · Gris Estratégica · Amarilla/Gobernanza) para Inundación, Torrencialidad
(Crecientes) y Sequía (Regulación Hídrica).

Traduce automáticamente los diagnósticos morfométricos-fractales (`res_hr`) y los
resultados hidrológicos de Fase 6D (`sim_runoff`, opcional) en un portafolio priorizado
de soluciones cuantificadas en metas físicas indicativas (hectáreas TWI/SPI/Orden 1,
kilómetros de vías torrenciales, número de estaciones SATC), con exportación a Excel
(.xlsx) y Reporte Ejecutivo autocontenido (HTML -> PDF).

El núcleo prescriptivo NO importa Streamlit para facilitar pruebas CLI y reutilización.
"""

from __future__ import annotations

import html
import io
import math
from datetime import datetime
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd


FAMILIAS_ARCOIRIS: Dict[str, Dict[str, str]] = {
    "Verde (SbN)": {
        "emoji": "🟢",
        "color": "#15803d",
        "bg": "#f0fdf4",
        "enfoque": "Soluciones basadas en la Naturaleza, restauración ecológica y suelos esponja",
    },
    "Azul (SUDS)": {
        "emoji": "🔵",
        "color": "#0284c7",
        "bg": "#f0f9ff",
        "enfoque": "Infraestructura azul, drenaje urbano sostenible y almacenamiento/recarga pluvial",
    },
    "Híbrida (SbE / Bioingeniería)": {
        "emoji": "🟣",
        "color": "#7c3aed",
        "bg": "#faf5ff",
        "enfoque": "Soluciones basadas en Ecosistemas e ingeniería verde–gris para control de energía",
    },
    "Gris Estratégica": {
        "emoji": "⚫",
        "color": "#334155",
        "bg": "#f8fafc",
        "enfoque": "Ingeniería hidráulica convencional focalizada en puntos críticos de alta energía",
    },
    "Amarilla (Gobernanza y SATC)": {
        "emoji": "🟡",
        "color": "#ca8a04",
        "bg": "#fefce8",
        "enfoque": "Alerta temprana comunitaria, ordenamiento del retiro hídrico, PSA y cultura del agua",
    },
}


def _esc(val: Any) -> str:
    return html.escape(str("" if val is None else val))


def _evaluar_tres_ejes_amenaza(
    res_hr: Dict[str, Any],
    sim_runoff: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Calcula tres puntajes normalizados (0–100) a partir de los índices físicos del polígono:
      1. Torrencialidad / Crecientes súbitas.
      2. Inundación / Anegamiento lento.
      3. Vulnerabilidad a Sequía / Baja regulación hídrica.
    """
    sd = (res_hr.get("hidro") or {}).get("stats_dem") or {}
    sc = (res_hr.get("calles") or {}).get("stats_calles") or {}
    torr = res_hr.get("torrencialidad") or {}
    frac = res_hr.get("fractal") or {}

    area_km2 = max(0.05, float(sd.get("area_km2") or 1.0))
    itmf = float(torr.get("indice_torrencialidad_tmf") or 30.0)
    melton = float(torr.get("numero_melton") or 0.10)
    ct = float(torr.get("coef_torrencialidad_ct") or 0.5)
    dd = float(torr.get("densidad_drenaje_dd") or 1.0)
    n1 = int(torr.get("n_cauces_orden1") or 10)

    pend_m = float(sd.get("pendiente_media_pct") or 12.0)
    pend_p90 = float(sd.get("pendiente_p90_pct") or 25.0)
    twi_pct = float(sd.get("pct_area_inundacion_twi") or 5.0)
    twi_ha = float(sd.get("area_inundacion_ha") or 0.0)
    spi_pct = float(sd.get("pct_area_torrencial_spi") or 1.5)
    spi_ha = float(sd.get("area_torrencial_ha") or 0.0)

    pct_bosq = float(res_hr["pct_bosque"]) if res_hr.get("pct_bosque") is not None else 40.0
    pct_urb = float(res_hr["pct_urbano"]) if res_hr.get("pct_urbano") is not None else 10.0
    pct_agro = max(0.0, 100.0 - pct_bosq - pct_urb)

    n_vias_torr = int(sc.get("n_tramos_torrenciales") or 0)
    n_vias_aneg = int(sc.get("n_tramos_anegamiento") or 0)
    long_vial_km = float(sc.get("longitud_vial_km") or 0.0)
    sinu = float(frac.get("sinuosidad_media") or 1.15)
    d2d = float(frac.get("dimension_fractal_2d") or 1.35)

    # 1) Eje Torrencialidad / Crecientes (0–100)
    s_mel = min(100.0, (melton / 0.45) * 100.0)
    s_spi = min(100.0, (spi_pct / 6.5) * 100.0)
    s_p90 = min(100.0, (pend_p90 / 55.0) * 100.0)
    s_vtor = min(100.0, (n_vias_torr / 20.0) * 100.0)
    score_torr = float(np.clip(0.45 * itmf + 0.22 * s_mel + 0.18 * s_spi + 0.10 * s_p90 + 0.05 * s_vtor, 5.0, 100.0))

    # 2) Eje Inundación / Anegamiento (0–100)
    s_twi = min(100.0, (twi_pct / 13.0) * 100.0)
    s_urb = min(100.0, (pct_urb / 55.0) * 100.0)
    s_llano = float(np.clip(((22.0 - pend_m) / 20.0) * 100.0, 0.0, 100.0))
    s_vaneg = min(100.0, (n_vias_aneg / 12.0) * 100.0)
    score_inund = float(np.clip(0.45 * s_twi + 0.28 * s_urb + 0.17 * s_llano + 0.10 * s_vaneg, 5.0, 100.0))

    # 3) Eje Sequía / Baja Regulación Hídrica (0–100)
    # Mayor vulnerabilidad cuando falta bosque regulador, hay impermeabilización o suelo expuesto,
    # y la red evacúa rápido (baja sinuosidad / alta pendiente / poco almacenamiento en valles)
    s_def_bosq = float(np.clip((100.0 - pct_bosq), 0.0, 100.0))
    s_evac_rap = float(np.clip(0.55 * min(100.0, (dd / 3.2) * 100.0) + 0.45 * ((1.45 - sinu) / 0.45) * 100.0, 0.0, 100.0))
    s_imp_recarga = min(100.0, (pct_urb / 45.0) * 100.0)
    score_sequia = float(np.clip(0.50 * s_def_bosq + 0.28 * s_evac_rap + 0.22 * s_imp_recarga, 8.0, 100.0))

    # Refuerzo desde Fase 6D si existe simulación de caudales
    tc_antrop_min = None
    delta_tc_pct = 0.0
    q25_m3s = None
    if sim_runoff:
        tc_antrop_min = float((sim_runoff.get("tc_actual") or {}).get("tc_antropizado_min") or 0.0)
        delta_tc_pct = abs(float((sim_runoff.get("tc_actual") or {}).get("delta_tc_pct") or 0.0))
        q25_m3s = float((sim_runoff.get("resumen_enfoque") or {}).get("q_actual_m3s") or 0.0)
        if delta_tc_pct >= 20.0:
            score_inund = min(100.0, score_inund + 8.0)
            score_torr = min(100.0, score_torr + 5.0)

    def _nivel_txt(sc_val: float) -> str:
        if sc_val >= 70.0:
            return "Crítica"
        if sc_val >= 50.0:
            return "Alta"
        if sc_val >= 30.0:
            return "Moderada"
        return "Baja"

    return {
        "scores": {
            "Torrencialidad / Crecientes": round(score_torr, 1),
            "Inundación / Anegamiento": round(score_inund, 1),
            "Sequía / Regulación Hídrica": round(score_sequia, 1),
        },
        "niveles": {
            "Torrencialidad / Crecientes": _nivel_txt(score_torr),
            "Inundación / Anegamiento": _nivel_txt(score_inund),
            "Sequía / Regulación Hídrica": _nivel_txt(score_sequia),
        },
        "contexto": {
            "area_km2": area_km2,
            "area_ha": area_km2 * 100.0,
            "itmf": itmf,
            "melton": melton,
            "ct": ct,
            "dd": dd,
            "n1": n1,
            "pend_m": pend_m,
            "pend_p90": pend_p90,
            "twi_pct": twi_pct,
            "twi_ha": twi_ha,
            "spi_pct": spi_pct,
            "spi_ha": spi_ha,
            "pct_bosq": pct_bosq,
            "pct_urb": pct_urb,
            "pct_agro": pct_agro,
            "n_vias_torr": n_vias_torr,
            "n_vias_aneg": n_vias_aneg,
            "long_vial_km": long_vial_km,
            "d2d": d2d,
            "tc_antrop_min": tc_antrop_min,
            "delta_tc_pct": delta_tc_pct,
            "q_enfoque_m3s": q25_m3s,
        },
    }


def generar_portafolio_arcoiris(
    res_hr: Dict[str, Any],
    sim_runoff: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Genera el Portafolio Multicriterio de Soluciones de Infraestructura Arcoíris
    personalizado a las métricas reales del polígono analizado.
    """
    diag = _evaluar_tres_ejes_amenaza(res_hr, sim_runoff=sim_runoff)
    sc = diag["scores"]
    ctx = diag["contexto"]

    st_torr = sc["Torrencialidad / Crecientes"]
    st_inund = sc["Inundación / Anegamiento"]
    st_seq = sc["Sequía / Regulación Hídrica"]

    area_ha = ctx["area_ha"]
    ha_agro = max(1.0, area_ha * (ctx["pct_agro"] / 100.0))
    ha_urb = area_ha * (ctx["pct_urb"] / 100.0)
    ha_twi = max(0.5, ctx["twi_ha"])
    ha_spi = max(0.5, ctx["spi_ha"])
    n1 = max(1, ctx["n1"])
    km_vias_torr = max(0.3, round(ctx["long_vial_km"] * 0.18, 1)) if ctx["n_vias_torr"] > 0 else round(ctx["area_km2"] * 0.15, 1)
    n_est_satc = max(2, min(18, int(round(math.sqrt(ctx["area_km2"]) * 0.85)) + 1))

    medidas_raw: List[Dict[str, Any]] = [
        # --- 🟢 VERDE (SbN) ---
        {
            "Codigo": "V-01",
            "Familia": "Verde (SbN)",
            "Solucion": "Restauración de Bosques Ribereños y Nacimientos de Orden 1",
            "Amenaza_Principal": "Torrencialidad / Crecientes",
            "Cobeneficios": "Sequía / Regulación Hídrica · Calidad del agua",
            "Puntaje": float(np.clip(0.45 * st_torr + 0.45 * st_seq + (12.0 if ctx["pct_bosq"] < 50 else 0.0), 25.0, 99.0)),
            "Meta_Fisica": f"{max(2.0, round(min(ha_agro * 0.25, n1 * 1.4), 1)):,.1f} ha en franjas ribereñas (N₁ = {n1:,} cabeceras)",
            "Efecto_Hidrologico": "Reduce escorrentía directa (-8% a -18% Q_max), retarda Tc (+10–20%) y sostiene caudal base en estiaje.",
            "Disparador": f"Bosque actual {ctx['pct_bosq']:.1f}% · N₁={n1:,} · Dd={ctx['dd']:.2f} km/km²",
            "Horizonte": "Mediano (2–5 años)",
            "Inversion": "$$",
        },
        {
            "Codigo": "V-02",
            "Familia": "Verde (SbN)",
            "Solucion": "Sistemas Silvopastoriles y Corredores de Conectividad (Ley del Árbol)",
            "Amenaza_Principal": "Sequía / Regulación Hídrica",
            "Cobeneficios": "Torrencialidad / Crecientes · Captura de carbono",
            "Puntaje": float(np.clip(0.55 * st_seq + 0.25 * st_torr + (15.0 if ctx["pct_agro"] >= 35 else -12.0), 15.0, 98.0)),
            "Meta_Fisica": f"{max(3.0, round(ha_agro * 0.20, 1)):,.1f} ha de reconversión agropecuaria/ganadera ({ctx['pct_agro']:.1f}% área mixta)",
            "Efecto_Hidrologico": "Incrementa infiltración en suelos compactados (+25–40%), recarga acuíferos someros y amortigua picos de lluvia.",
            "Disparador": f"Área agro/pastos {ctx['pct_agro']:.1f}% · Pendiente media {ctx['pend_m']:.1f}%",
            "Horizonte": "Mediano (2–5 años)",
            "Inversion": "$$",
        },
        {
            "Codigo": "V-03",
            "Familia": "Verde (SbN)",
            "Solucion": "Zanjas de Infiltración, Terrazas Vivas y Suelos Esponja (Enmiendas Orgánicas / Biosólidos Estabilizados)",
            "Amenaza_Principal": "Sequía / Regulación Hídrica",
            "Cobeneficios": "Torrencialidad / Crecientes · Control erosión",
            "Puntaje": float(np.clip(0.50 * st_seq + 0.35 * st_torr + (8.0 if ctx["pend_m"] >= 15 else 0.0), 20.0, 96.0)),
            "Meta_Fisica": f"{max(2.0, round(ha_agro * 0.12, 1)):,.1f} ha en laderas degradadas de media/alta pendiente",
            "Efecto_Hidrologico": "Eleva retención de humedad edáfica (+15–30%), reduce CN efectivo en 4–8 puntos y mitiga erosión laminar.",
            "Disparador": f"Pendiente media {ctx['pend_m']:.1f}% · Regulación hídrica {st_seq:.0f}/100",
            "Horizonte": "Corto–Mediano (1–3 años)",
            "Inversion": "$",
        },
        # --- 🔵 AZUL (SUDS) ---
        {
            "Codigo": "A-01",
            "Familia": "Azul (SUDS)",
            "Solucion": "Parques Inundables, Humedales de Biorretención y Lagunas de Laminación sobre Zonas TWI",
            "Amenaza_Principal": "Inundación / Anegamiento",
            "Cobeneficios": "Sequía / Regulación Hídrica · Espacio público",
            "Puntaje": float(np.clip(0.68 * st_inund + 0.22 * st_seq + (10.0 if ctx["twi_pct"] >= 6.0 else 0.0), 20.0, 99.0)),
            "Meta_Fisica": f"{max(0.5, round(ha_twi * 0.15, 1)):,.1f} ha estratégicas dentro de las {ha_twi:,.1f} ha críticas TWI",
            "Efecto_Hidrologico": "Lamina hidrogramas de creciente (-15% a -35% Q_max) y almacena agua pluvial para recarga en época seca.",
            "Disparador": f"Huella crítica TWI = {ctx['twi_pct']:.1f}% ({ha_twi:,.1f} ha)",
            "Horizonte": "Mediano (2–4 años)",
            "Inversion": "$$",
        },
        {
            "Codigo": "A-02",
            "Familia": "Azul (SUDS)",
            "Solucion": "Jardines de Lluvia, Cunetas Vegetadas y Pavimentos Permeables (Desconexión Vial/Techos)",
            "Amenaza_Principal": "Inundación / Anegamiento",
            "Cobeneficios": "Torrencialidad / Crecientes · Isla de calor",
            "Puntaje": float(np.clip(0.50 * st_inund + 0.35 * min(100.0, ctx["pct_urb"] * 2.2) + (12.0 if ctx["delta_tc_pct"] >= 15 else 0.0), 12.0, 99.0)),
            "Meta_Fisica": f"{max(0.3, round(ha_urb * 0.25, 1)):,.1f} ha urbanas reconvertidas ({ctx['pct_urb']:.1f}% impermeable actual)",
            "Efecto_Hidrologico": "Recupera parte del Tc perdido por urbanización (+10–25% Tc) y retiene primeros 25–40 mm de tormenta.",
            "Disparador": f"Impermeabilización urbana {ctx['pct_urb']:.1f}% · Acortamiento Tc {ctx['delta_tc_pct']:.1f}%",
            "Horizonte": "Corto–Mediano (1–3 años)",
            "Inversion": "$$",
        },
        {
            "Codigo": "A-03",
            "Familia": "Azul (SUDS)",
            "Solucion": "Cosecha Comunitaria y Urbana de Agua Lluvia (Reservorios Prediales / Escuelas / Huertas)",
            "Amenaza_Principal": "Sequía / Regulación Hídrica",
            "Cobeneficios": "Inundación / Anegamiento · Seguridad alimentaria",
            "Puntaje": float(np.clip(0.50 * st_seq + 0.32 * st_inund + (10.0 if ctx["pct_urb"] >= 35.0 else 0.0), 22.0, 96.0)),
            "Meta_Fisica": f"Capacidad sugerida: {max(500, int(round(ctx['area_km2'] * 250))):,} m³ distribuidos en cabeceras/centros poblados",
            "Efecto_Hidrologico": "Asegura reserva durante déficits ENSO (El Niño) y desconecta picos de techos hacia el alcantarillado.",
            "Disparador": f"Vulnerabilidad a sequía {st_seq:.0f}/100 · Cobertura natural {ctx['pct_bosq']:.1f}%",
            "Horizonte": "Corto (6–18 meses)",
            "Inversion": "$",
        },
        # --- 🟣 HÍBRIDA (SbE / BIOINGENIERÍA) ---
        {
            "Codigo": "H-01",
            "Familia": "Híbrida (SbE / Bioingeniería)",
            "Solucion": "Trinchos Vivos, Gaviones Vegetados y Disipadores Escalonados en Corredores SPI",
            "Amenaza_Principal": "Torrencialidad / Crecientes",
            "Cobeneficios": "Control de sedimentos · Estabilidad geotécnica",
            "Puntaje": float(np.clip(0.65 * st_torr + 0.25 * min(100.0, ctx["spi_pct"] * 18.0), 18.0, 99.0)),
            "Meta_Fisica": f"{max(0.5, round(ha_spi * 0.22, 1)):,.1f} ha intervenidas en los {ha_spi:,.1f} ha de corredores SPI críticos",
            "Efecto_Hidrologico": "Disipa energía cinética del flujo en cauces de alta pendiente, atrapa sedimentos y frena socavación de fondo.",
            "Disparador": f"Corredores SPI = {ctx['spi_pct']:.1f}% ({ha_spi:,.1f} ha) · P90 pend {ctx['pend_p90']:.1f}%",
            "Horizonte": "Corto–Mediano (1–3 años)",
            "Inversion": "$$",
        },
        {
            "Codigo": "H-02",
            "Familia": "Híbrida (SbE / Bioingeniería)",
            "Solucion": "Drenaje Vial Bio-Ingenieril y Cunetas Disipadoras en Calles de Alta Pendiente (>15%)",
            "Amenaza_Principal": "Torrencialidad / Crecientes",
            "Cobeneficios": "Inundación / Anegamiento · Seguridad vial",
            "Puntaje": float(np.clip(0.50 * st_torr + 0.35 * min(100.0, ctx["n_vias_torr"] * 6.5 + ctx["pct_urb"] * 0.9), 15.0, 97.0)),
            "Meta_Fisica": f"{km_vias_torr:,.1f} km de vías críticas ({ctx['n_vias_torr']} tramos OSM >15% detectados)",
            "Efecto_Hidrologico": "Corta la velocidad de la escorrentía sobre la calzada y deriva caudales hacia sumideros filtrantes escalonados.",
            "Disparador": f"{ctx['n_vias_torr']} tramos viales torrenciales · Red vial {ctx['long_vial_km']:.1f} km",
            "Horizonte": "Corto (1–2 años)",
            "Inversion": "$$",
        },
        {
            "Codigo": "H-03",
            "Familia": "Híbrida (SbE / Bioingeniería)",
            "Solucion": "Renaturalización de Cauces y Reconexión de Llanuras Aluviales (Bio-enrocados / Vetiver)",
            "Amenaza_Principal": "Inundación / Anegamiento",
            "Cobeneficios": "Torrencialidad / Crecientes · Biodiversidad acuática",
            "Puntaje": float(np.clip(0.45 * st_inund + 0.38 * st_torr, 20.0, 95.0)),
            "Meta_Fisica": f"{max(0.5, round(min(25.0, ctx['area_km2'] * 0.25), 1)):,.1f} km de tramos prioritarios en zona baja/media",
            "Efecto_Hidrologico": "Aumenta la sección hidráulica viva y la rugosidad controlada, reduciendo picos aguas abajo.",
            "Disparador": f"TWI {ctx['twi_pct']:.1f}% · I_TMF {ctx['itmf']:.1f}/100",
            "Horizonte": "Mediano–Largo (3–6 años)",
            "Inversion": "$$$",
        },
        # --- ⚫ GRIS ESTRATÉGICA ---
        {
            "Codigo": "G-01",
            "Familia": "Gris Estratégica",
            "Solucion": "Presas Rompepicos, Trampas de Detritos y Obras de Retención de Bloques",
            "Amenaza_Principal": "Torrencialidad / Crecientes",
            "Cobeneficios": "Protección de infraestructura vital aguas abajo",
            "Puntaje": float(np.clip(0.50 * st_torr + (32.0 if ctx["melton"] >= 0.30 else (12.0 if ctx["melton"] >= 0.20 else -10.0)), 10.0, 99.0)),
            "Meta_Fisica": f"1–{max(2, min(6, int(round(ctx['area_km2'] / 8.0)) + 1))} estructuras focalizadas en ápices de abanicos / cuellos SPI",
            "Efecto_Hidrologico": "Intercepta la fracción sólida de avenidas torrenciales (reduce Bulking Factor) protegiendo puentes y viviendas.",
            "Disparador": f"Número de Melton = {ctx['melton']:.3f} ({'≥0.30 Detritos' if ctx['melton'] >= 0.30 else '<0.30 Fluvial'}) · I_TMF={ctx['itmf']:.1f}",
            "Horizonte": "Mediano–Largo (2–5 años)",
            "Inversion": "$$$",
        },
        {
            "Codigo": "G-02",
            "Familia": "Gris Estratégica",
            "Solucion": "Ampliación Hidráulica de Pasos Críticos (Box-Culverts / Puentes) y Tanques de Tormenta",
            "Amenaza_Principal": "Inundación / Anegamiento",
            "Cobeneficios": "Torrencialidad / Crecientes · Movilidad segura",
            "Puntaje": float(np.clip(0.52 * st_inund + 0.35 * min(100.0, ctx["pct_urb"] * 1.8) + (10.0 if ctx["itmf"] >= 55 else 0.0), 15.0, 97.0)),
            "Meta_Fisica": (
                f"Diseño verificado para Q_diseño ≈ {ctx['q_enfoque_m3s']:,.1f} m³/s en cruces viales críticos"
                if ctx["q_enfoque_m3s"]
                else f"Diagnóstico hidráulico en cruces viales sobre zonas TWI ({ctx['n_vias_aneg']} tramos anegables)"
            ),
            "Efecto_Hidrologico": "Elimina estrangulamientos que generan represamientos súbitos y desbordamientos en tormentas Tr ≥ 25–50 años.",
            "Disparador": f"Inundación TWI {ctx['twi_pct']:.1f}% · Urbano {ctx['pct_urb']:.1f}%",
            "Horizonte": "Mediano (2–4 años)",
            "Inversion": "$$$",
        },
        {
            "Codigo": "G-03",
            "Familia": "Gris Estratégica",
            "Solucion": "Reservorios de Regulación Multipropósito y Mitigación de Evaporación en Estiaje",
            "Amenaza_Principal": "Sequía / Regulación Hídrica",
            "Cobeneficios": "Inundación / Anegamiento · Seguridad hídrica",
            "Puntaje": float(np.clip(0.58 * st_seq + 0.15 * st_inund, 18.0, 92.0)),
            "Meta_Fisica": f"Almacenamiento estratégico regional (~{max(1500, int(round(ctx['area_km2'] * 650))):,} m³) con cobertura solar/vegetal anti-evaporación",
            "Efecto_Hidrologico": "Amortigua déficits estacionales críticos (El Niño) reduciendo pérdidas por evaporación superficial hasta 40–70%.",
            "Disparador": f"Riesgo de sequía {st_seq:.0f}/100 · Área {ctx['area_km2']:.1f} km²",
            "Horizonte": "Mediano–Largo (3–6 años)",
            "Inversion": "$$$",
        },
        # --- 🟡 AMARILLA (GOBERNANZA, SATC Y CULTURA DEL AGUA) ---
        {
            "Codigo": "Y-01",
            "Familia": "Amarilla (Gobernanza y SATC)",
            "Solucion": "Sistema de Alerta Temprana Comunitaria (Red Pluviométrica/Limnimétrica Participativa)",
            "Amenaza_Principal": "Torrencialidad / Crecientes",
            "Cobeneficios": "Inundación / Anegamiento · Monitoreo de sequía",
            "Puntaje": float(np.clip(0.55 * max(st_torr, st_inund) + 0.30 * st_torr + 12.0, 35.0, 99.0)),
            "Meta_Fisica": (
                f"{n_est_satc} estaciones comunitarias con umbrales calibrados a Tc ≈ {ctx['tc_antrop_min']:.0f} min"
                if ctx["tc_antrop_min"]
                else f"{n_est_satc} estaciones pluviométricas/limnimétricas comunitarias en cabeceras y zona baja"
            ),
            "Efecto_Hidrologico": "Reduce drásticamente la pérdida de vidas mediante alertas en tiempo real ajustadas al tiempo de concentración real.",
            "Disparador": f"I_TMF={ctx['itmf']:.1f}/100 · {'Tc=' + str(round(ctx['tc_antrop_min'], 1)) + ' min' if ctx['tc_antrop_min'] else 'Monitoreo continuo'}",
            "Horizonte": "Corto (3–12 meses)",
            "Inversion": "$",
        },
        {
            "Codigo": "Y-02",
            "Familia": "Amarilla (Gobernanza y SATC)",
            "Solucion": "Ordenamiento de Retiros Hídricos (POT / POMCA) y Restricción sobre Polígonos TWI / SPI",
            "Amenaza_Principal": "Inundación / Anegamiento",
            "Cobeneficios": "Torrencialidad / Crecientes · Prevención de nueva exposición",
            "Puntaje": float(np.clip(0.50 * max(st_inund, st_torr) + 0.35 * st_inund + 8.0, 30.0, 98.0)),
            "Meta_Fisica": f"Incorporar {ha_twi + ha_spi:,.1f} ha críticas (TWI + SPI) en zonificación de amenaza y retiros de quebrada",
            "Efecto_Hidrologico": "Evita nueva ocupación en llanuras inundables y corredores torrenciales, reduciendo el riesgo futuro a costo mínimo.",
            "Disparador": f"Zonas críticas cartografiadas: {ha_twi:,.1f} ha TWI + {ha_spi:,.1f} ha SPI",
            "Horizonte": "Corto–Mediano (6–24 meses)",
            "Inversion": "$",
        },
        {
            "Codigo": "Y-03",
            "Familia": "Amarilla (Gobernanza y SATC)",
            "Solucion": "Esquemas de Pago por Servicios Ambientales (PSA), Fondos de Agua y Escuela Taller del Agua",
            "Amenaza_Principal": "Sequía / Regulación Hídrica",
            "Cobeneficios": "Torrencialidad / Crecientes · Sostenibilidad financiera",
            "Puntaje": float(np.clip(0.55 * st_seq + 0.30 * st_torr + 8.0, 30.0, 96.0)),
            "Meta_Fisica": f"Acuerdos de conservación con propietarios en {max(5.0, round(area_ha * 0.12, 1)):,.1f} ha de recarga + formación comunitaria",
            "Efecto_Hidrologico": "Garantiza mantenimiento de largo plazo de las obras SbN/Verde y promueve uso eficiente del agua en estiaje.",
            "Disparador": f"Bosque actual {ctx['pct_bosq']:.1f}% · Área agro/mixta {ctx['pct_agro']:.1f}%",
            "Horizonte": "Corto–Largo (permanente)",
            "Inversion": "$",
        },
    ]

    for m in medidas_raw:
        pts = round(float(m["Puntaje"]), 1)
        m["Puntaje"] = pts
        m["Prioridad"] = (
            "🔴 Prioridad Inmediata" if pts >= 70.0 else ("🟠 Alta" if pts >= 50.0 else "🟡 Complementaria")
        )
        m["Icono"] = FAMILIAS_ARCOIRIS[m["Familia"]]["emoji"]

    df_port = pd.DataFrame(medidas_raw).sort_values("Puntaje", ascending=False).reset_index(drop=True)

    # Mix Arcoíris recomendado (% de peso relativo por familia según puntajes promedio)
    mix_df = (
        df_port.groupby("Familia", as_index=False)["Puntaje"]
        .mean()
        .rename(columns={"Puntaje": "Pertinencia_Media"})
    )
    tot_p = max(1e-6, float(mix_df["Pertinencia_Media"].sum()))
    mix_df["Peso_Recomendado_pct"] = (mix_df["Pertinencia_Media"] / tot_p * 100.0).round(1)
    mix_df["Pertinencia_Media"] = mix_df["Pertinencia_Media"].round(1)
    mix_df = mix_df.sort_values("Pertinencia_Media", ascending=False).reset_index(drop=True)

    return {
        "nombre_territorio": str(res_hr.get("nombre_territorio") or "Territorio"),
        "diagnostico_amenazas": diag,
        "df_portafolio": df_port,
        "df_mix_arcoiris": mix_df,
        "n_inmediatas": int((df_port["Puntaje"] >= 70.0).sum()),
        "n_altas": int(((df_port["Puntaje"] >= 50.0) & (df_port["Puntaje"] < 70.0)).sum()),
    }


def exportar_portafolio_excel_bytes(port: Dict[str, Any]) -> bytes:
    """Exporta el Portafolio Arcoíris priorizado y el mix por familia a Excel (.xlsx)."""
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill

    wb = openpyxl.Workbook()
    fill_hdr = PatternFill(start_color="0F766E", end_color="0F766E", fill_type="solid")
    font_hdr = Font(color="FFFFFF", bold=True, size=10)

    ws1 = wb.active
    ws1.title = "Portafolio_Arcoiris"
    df_p = port["df_portafolio"][[
        "Codigo", "Familia", "Prioridad", "Puntaje", "Solucion",
        "Amenaza_Principal", "Cobeneficios", "Meta_Fisica",
        "Efecto_Hidrologico", "Disparador", "Horizonte", "Inversion",
    ]]
    ws1.append(list(df_p.columns))
    for i in range(1, len(df_p.columns) + 1):
        c = ws1.cell(row=1, column=i)
        c.fill, c.font = fill_hdr, font_hdr
        c.alignment = Alignment(horizontal="center", wrap_text=True)
    for _, r in df_p.iterrows():
        ws1.append(r.tolist())
    ws1.freeze_panes = "B2"
    for i, col in enumerate(df_p.columns, 1):
        ws1.column_dimensions[openpyxl.utils.get_column_letter(i)].width = 28 if col in ("Solucion", "Meta_Fisica", "Efecto_Hidrologico", "Disparador") else 18

    ws2 = wb.create_sheet("Mix_Arcoiris_y_Amenazas")
    ws2.append(["Eje de Amenaza", "Puntaje (0-100)", "Nivel"])
    for i in (1, 2, 3):
        ws2.cell(row=1, column=i).fill = fill_hdr
        ws2.cell(row=1, column=i).font = font_hdr
    diag = port["diagnostico_amenazas"]
    for k, v in diag["scores"].items():
        ws2.append([k, v, diag["niveles"][k]])
    ws2.append([])
    ws2.append(["Familia Arcoíris", "Pertinencia Media (0-100)", "Peso Recomendado (%)"])
    row_hdr2 = ws2.max_row
    for i in (1, 2, 3):
        ws2.cell(row=row_hdr2, column=i).fill = fill_hdr
        ws2.cell(row=row_hdr2, column=i).font = font_hdr
    for _, r in port["df_mix_arcoiris"].iterrows():
        ws2.append([r["Familia"], r["Pertinencia_Media"], r["Peso_Recomendado_pct"]])
    ws2.column_dimensions["A"].width = 34
    ws2.column_dimensions["B"].width = 24
    ws2.column_dimensions["C"].width = 24

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def construir_caja_sintesis_ejecutiva_html(
    port: Dict[str, Any],
    sim_runoff: Optional[Dict[str, Any]] = None,
) -> str:
    """
    Genera la Caja de Diagnóstico y Síntesis Ejecutiva Integrada (Fase 6D + Fase 6E)
    con lectura territorial automática (rural / periurbana / urbana), ranking de
    amenazas, familia rectora Arcoíris con sus medidas clave y sensibilidad hidrológica AMC.
    """
    nom = _esc(port["nombre_territorio"])
    diag = port["diagnostico_amenazas"]
    ctx = diag["contexto"]
    df_p = port["df_portafolio"]
    df_mix = port["df_mix_arcoiris"]

    # 1) Carácter territorial
    pct_urb = float(ctx["pct_urb"])
    pct_bosq = float(ctx["pct_bosq"])
    if pct_urb >= 45.0:
        caracter = f"altamente urbanizada ({pct_urb:.1f}% impermeable · {pct_bosq:.1f}% cobertura natural)"
    elif pct_urb >= 20.0:
        caracter = f"urbano–rural mixta ({pct_urb:.1f}% urbana · {pct_bosq:.1f}% cobertura natural)"
    elif pct_urb >= 8.0:
        caracter = f"rural–periurbana en transición ({pct_urb:.1f}% urbana · {pct_bosq:.1f}% cobertura natural)"
    else:
        caracter = f"predominantemente rural ({pct_bosq:.1f}% cobertura natural · {pct_urb:.1f}% urbana)"

    # 2) Ranking de los 3 ejes de amenaza
    ejes_ord = sorted(diag["scores"].items(), key=lambda kv: float(kv[1]), reverse=True)
    e1_k, e1_v = ejes_ord[0]
    e2_k, e2_v = ejes_ord[1]
    e3_k, e3_v = ejes_ord[2]
    n1_l, n2_l, n3_l = diag["niveles"][e1_k], diag["niveles"][e2_k], diag["niveles"][e3_k]

    # 3) Familia rectora + top soluciones concretas de esa familia + complementarias
    fam1 = str(df_mix.iloc[0]["Familia"])
    f1_inf = FAMILIAS_ARCOIRIS[fam1]
    peso1 = float(df_mix.iloc[0]["Peso_Recomendado_pct"])

    sols_f1 = df_p[df_p["Familia"] == fam1]["Solucion"].head(3).tolist()
    sols_short = []
    for s in sols_f1:
        s_clean = s.split("(")[0].strip()
        if len(s_clean) > 58:
            s_clean = s_clean[:55].rsplit(" ", 1)[0] + "…"
        sols_short.append(s_clean)
    sols_txt = ", ".join(_esc(s) for s in sols_short)

    comp_txt = ""
    if len(df_mix) >= 3:
        fam2 = str(df_mix.iloc[1]["Familia"])
        fam3 = str(df_mix.iloc[2]["Familia"])
        f2_inf, f3_inf = FAMILIAS_ARCOIRIS[fam2], FAMILIAS_ARCOIRIS[fam3]
        comp_txt = (
            f" complementada con <b>{f2_inf['emoji']} {_esc(fam2)}</b> ({df_mix.iloc[1]['Peso_Recomendado_pct']:.1f}%) "
            f"y <b>{f3_inf['emoji']} {_esc(fam3)}</b> ({df_mix.iloc[2]['Peso_Recomendado_pct']:.1f}%)"
        )
    elif len(df_mix) == 2:
        fam2 = str(df_mix.iloc[1]["Familia"])
        f2_inf = FAMILIAS_ARCOIRIS[fam2]
        comp_txt = f" complementada con <b>{f2_inf['emoji']} {_esc(fam2)}</b> ({df_mix.iloc[1]['Peso_Recomendado_pct']:.1f}%)"

    # 4) Bloque de sensibilidad hidrológica acoplado desde Fase 6D (si está disponible)
    bloque_6d = ""
    if sim_runoff:
        cfg6 = sim_runoff.get("config") or {}
        res6 = sim_runoff.get("resumen_enfoque") or {}
        s_amc = sim_runoff.get("sensibilidad_amc") or {}
        s1 = s_amc.get("AMC_I") or {}
        s2 = s_amc.get("AMC_II") or {}
        s3 = s_amc.get("AMC_III") or {}
        tr_n = res6.get("tr_anos", 25)
        clim_lbl = _esc(str(cfg6.get("clima_etiqueta") or f"{cfg6.get('factor_clima_pct', 0):+.0f}%"))
        est = sim_runoff.get("estacion_ideam")
        est_txt = (
            f" (calibrado con estación <b>[{_esc(est.get('entidad') or 'Red Regional')}] {_esc(est['nombre'])}</b> a {est['distancia_km']:.1f} km)"
            if est
            else ""
        )
        if s1 and s2 and s3:
            reds = [v for v in (s1.get("reduccion_arcoiris_pct", 0.0), s2.get("reduccion_arcoiris_pct", 0.0), s3.get("reduccion_arcoiris_pct", 0.0)) if v > 0]
            if reds:
                arc_txt = f", mientras el escenario Arcoíris amortigua entre <b>-{min(reds):.1f}%</b> y <b>-{max(reds):.1f}%</b> de Q<sub>max</sub> en toda la curva Tr = 2–100 años"
            else:
                arc_txt = ""
            bulk_txt = (
                f"; por su rugosidad (Melton M = {ctx['melton']:.3f}), el <b>Bulking Factor ×{res6['factor_bulking']:.2f}</b> eleva el caudal de diseño a <b>{res6['q_torr_actual_m3s']:,.1f} m³/s</b>"
                if float(res6.get("factor_bulking") or 1.0) > 1.01
                else ""
            )
            bloque_6d = (
                f"<li><b>🌧️ Sensibilidad hidrológica (Fase 6D):</b> bajo escenario <b>{clim_lbl}</b> y <b>Tr = {tr_n} años</b>{est_txt}, "
                f"el paso de <b>AMC II (Normal)</b> a <b>AMC I (Seco)</b> reduce la Curva Número de <b>{s2['cn']:.1f}</b> a <b>{s1['cn']:.1f}</b>, "
                f"desplaza T<sub>c</sub> antropizado de <b>{s2['tc_antrop_min']:.1f} min</b> a <b>{s1['tc_antrop_min']:.1f} min</b> y ajusta el caudal pico "
                f"de <b>{s2['q_liquido_m3s']:,.1f} m³/s</b> a <b>{s1['q_liquido_m3s']:,.1f} m³/s</b> (escalando a <b>{s3['q_liquido_m3s']:,.1f} m³/s</b> en saturación AMC III)"
                f"{bulk_txt}{arc_txt}.</li>"
            )

    bloque_6e = (
        f"<li><b>🌈 Lectura territorial (Fase 6E — Portafolio Arcoíris):</b> en esta cuenca de carácter <b>{caracter}</b>, "
        f"el diagnóstico multi-amenaza detecta que el mayor reto es <b>{_esc(e1_k)} ({e1_v:.1f} / 100 — {_esc(n1_l)})</b>, "
        f"seguido de <b>{_esc(e2_k)} ({e2_v:.1f} / 100 — {_esc(n2_l)})</b> y <b>{_esc(e3_k)} ({e3_v:.1f} / 100 — {_esc(n3_l)})</b>; "
        f"esto posiciona automáticamente a la familia <b style='color:{f1_inf['color']};'>{f1_inf['emoji']} {_esc(fam1)} ({peso1:.1f}%)</b> "
        f"como rectora del portafolio ({sols_txt}),{comp_txt}.</li>"
    )

    return (
        f'<div style="border:1px solid #cbd5e1;border-left:6px solid {f1_inf["color"]};border-radius:10px;'
        f'padding:12px 16px;background:linear-gradient(90deg, {f1_inf["bg"]} 0%, #ffffff 32%);'
        f'margin:8px 0 14px 0;box-shadow:0 2px 6px rgba(15,23,42,0.05);">'
        f'<div style="font-weight:700;font-size:0.93rem;color:#0f172a;margin-bottom:6px;">'
        f'✨ Síntesis Ejecutiva Integrada (Hidrología + Portafolio Arcoíris) — {nom}</div>'
        f'<ul style="margin:0;padding-left:18px;font-size:0.825rem;color:#1e293b;line-height:1.56;">'
        f'{bloque_6d}{bloque_6e}'
        f'</ul></div>'
    )


def construir_reporte_html_portafolio(port: Dict[str, Any], sim_runoff: Optional[Dict[str, Any]] = None) -> str:
    """Genera una ficha ejecutiva autocontenida HTML -> PDF del Portafolio Arcoíris."""
    nom = _esc(port["nombre_territorio"])
    fecha = datetime.now().strftime("%Y-%m-%d %H:%M")
    diag = port["diagnostico_amenazas"]
    df_p = port["df_portafolio"]

    cards_ejes = ""
    for eje, val in diag["scores"].items():
        niv = diag["niveles"][eje]
        col = "#dc2626" if val >= 70 else ("#ea580c" if val >= 50 else ("#d97706" if val >= 30 else "#15803d"))
        cards_ejes += (
            f"<div style='flex:1;min-width:190px;border:1px solid #cbd5e1;border-top:4px solid {col};"
            f"border-radius:8px;padding:10px 12px;background:#fff;'>"
            f"<div style='font-size:0.78rem;color:#475569;'>{_esc(eje)}</div>"
            f"<div style='font-size:1.35rem;font-weight:700;color:{col};'>{val:.1f} / 100</div>"
            f"<div style='font-size:0.78rem;font-weight:600;color:#0f172a;'>Nivel: {_esc(niv)}</div></div>"
        )

    trs = ""
    for _, r in df_p.iterrows():
        col_f = FAMILIAS_ARCOIRIS[r["Familia"]]["color"]
        trs += (
            f"<tr>"
            f"<td style='font-weight:700;color:{col_f};'>{_esc(r['Icono'])} {_esc(r['Familia'])}</td>"
            f"<td><b>{_esc(r['Solucion'])}</b><br><span style='color:#475569;font-size:0.70rem;'>{_esc(r['Disparador'])}</span></td>"
            f"<td>{_esc(r['Prioridad'])} ({r['Puntaje']:.0f})</td>"
            f"<td>{_esc(r['Amenaza_Principal'])}</td>"
            f"<td>{_esc(r['Meta_Fisica'])}</td>"
            f"<td>{_esc(r['Efecto_Hidrologico'])}</td>"
            f"<td>{_esc(r['Horizonte'])} · {_esc(r['Inversion'])}</td>"
            f"</tr>"
        )

    _bloque_puente_7cd_html = ''
    try:
        from modules.fractal_sbn_bridge import cargar_estado_puente_7cd as _c_p7, construir_tarjeta_puente_arcoiris_html as _h_p7
        _p7_st = _c_p7(None, nombre_territorio_actual=str(port.get('territorio') or ''))
        _bloque_puente_7cd_html = _h_p7(_p7_st, nombre_territorio=str(port.get('territorio') or ''))
    except Exception:
        _bloque_puente_7cd_html = ''
    return f"""<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="utf-8" />
<title>Portafolio de Infraestructura Arcoíris — {nom}</title>
<style>
  @page {{ size: A4 landscape; margin: 12mm; }}
  body {{ font-family: 'Segoe UI', Arial, sans-serif; color: #0f172a; margin: 0; padding: 18px; background: #f8fafc; }}
  .sheet {{ background: #fff; padding: 20px 24px; border-radius: 10px; box-shadow: 0 2px 10px rgba(15,23,42,0.08); }}
  h1 {{ margin: 0; font-size: 1.32rem; color: #0f172a; }}
  .sub {{ font-size: 0.84rem; color: #475569; margin: 4px 0 14px 0; }}
  .ejes {{ display: flex; gap: 12px; flex-wrap: wrap; margin-bottom: 16px; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 0.74rem; }}
  th, td {{ border: 1px solid #cbd5e1; padding: 6px 7px; text-align: left; vertical-align: top; }}
  th {{ background: #0f766e; color: #fff; font-weight: 700; }}
  tr:nth-child(even) {{ background: #f8fafc; }}
  .btn {{ background: #0f766e; color: #fff; border: none; padding: 7px 14px; border-radius: 6px; cursor: pointer; font-weight: 600; margin-bottom: 10px; }}
  @media print {{ body {{ background: #fff; padding: 0; }} .sheet {{ box-shadow: none; padding: 0; }} .btn {{ display: none; }} }}
</style>
</head>
<body>
<div class="sheet">
  <button class="btn" onclick="window.print()">🖨️ Imprimir / Guardar PDF</button>
  <h1>🌈 Portafolio de Infraestructura Arcoíris — {nom}</h1>
  <div class="sub">SIHCLI-POTER · Soluciones Verdes (SbN), Azules (SUDS), Híbridas (SbE), Grises Estratégicas y Amarillas (Gobernanza/SATC) · {_esc(fecha)}</div>
  <div class="ejes">{cards_ejes}</div>
  {construir_caja_sintesis_ejecutiva_html(port, sim_runoff=sim_runoff)}
  {_bloque_puente_7cd_html}
  <table>
    <thead><tr><th>Familia Arcoíris</th><th>Solución y Disparador Territorial</th><th>Prioridad</th><th>Amenaza Principal</th><th>Meta Física Indicativa</th><th>Efecto Hidrológico Esperado</th><th>Horizonte · Costo</th></tr></thead>
    <tbody>{trs}</tbody>
  </table>
</div>
</body>
</html>"""


# ==============================================================================
# INTERFAZ STREAMLIT INTEGRADA (FASE 6E — LAZY IMPORT PARA CERO ACOPLAMIENTO)
# ==============================================================================
def render_portafolio_arcoiris_ui(
    res_hr: Dict[str, Any],
    sim_runoff: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Renderiza el Portafolio de Soluciones de Infraestructura Arcoíris (Fase 6E)."""
    import plotly.graph_objects as go
    import streamlit as st

    nom_t = str(res_hr.get("nombre_territorio") or "Territorio")
    slug = "".join(ch if ch.isalnum() else "_" for ch in nom_t).strip("_")[:28] or "Cuenca"

    st.markdown("#### 🌈 Portafolio de Soluciones de Infraestructura Arcoíris (Inundación · Torrencialidad · Sequía)")
    st.caption(
        "Prescripción multicriterio generada directamente desde tus índices reales ($I_{TMF}$, Melton, TWI, SPI, "
        "Coberturas `Cob2026`, Red Vial OSM y $Q_{\\max}/T_c$), combinando infraestructura **🟢 Verde (SbN)**, "
        "**🔵 Azul (SUDS)**, **🟣 Híbrida (SbE/Bioingeniería)**, **⚫ Gris Estratégica** y **🟡 Amarilla (Gobernanza/SATC)**."
    )

    port = generar_portafolio_arcoiris(res_hr, sim_runoff=sim_runoff)
    diag = port["diagnostico_amenazas"]
    df_p = port["df_portafolio"]
    df_mix = port["df_mix_arcoiris"]

    # KPIs de los 3 ejes de amenaza + conteo de prioridades
    m1, m2, m3, m4, m5 = st.columns(5)
    m1.metric(
        "⚡ Torrencialidad / Crecientes",
        f"{diag['scores']['Torrencialidad / Crecientes']:.1f} / 100",
        diag["niveles"]["Torrencialidad / Crecientes"],
        help="Puntaje compuesto (0–100) a partir de I_TMF, Número de Melton, corredores SPI, pendiente P90 y calles torrenciales (>15%).",
    )
    m2.metric(
        "💧 Inundación / Anegamiento",
        f"{diag['scores']['Inundación / Anegamiento']:.1f} / 100",
        diag["niveles"]["Inundación / Anegamiento"],
        help="Puntaje compuesto (0–100) derivado de zonas planas de convergencia TWI, fracción urbana impermeable, calles anegables y acortamiento de Tc.",
    )
    m3.metric(
        "☀️ Sequía / Regulación Hídrica",
        f"{diag['scores']['Sequía / Regulación Hídrica']:.1f} / 100",
        diag["niveles"]["Sequía / Regulación Hídrica"],
        help="Vulnerabilidad hídrica en estiaje según déficit de bosque regulador, impermeabilización (baja recarga) y rapidez de evacuación de la red.",
    )
    m4.metric(
        "🔴 Prioridad Inmediata",
        f"{port['n_inmediatas']} soluciones",
        f"de {len(df_p)} evaluadas",
        help="Soluciones con puntaje de pertinencia ≥ 70/100 recomendadas para primera fase de inversión.",
    )
    top_fam = str(df_mix.iloc[0]["Familia"])
    m5.metric(
        "🌈 Familia Rectora",
        f"{FAMILIAS_ARCOIRIS[top_fam]['emoji']} {top_fam.split(' ')[0]}",
        f"{df_mix.iloc[0]['Peso_Recomendado_pct']:.1f}% del mix",
        help="Familia de infraestructura Arcoíris con mayor pertinencia técnica promedio para el perfil de riesgo de este territorio.",
    )

    # Caja de Síntesis Ejecutiva Integrada (Fase 6D + Fase 6E — "cereza del pastel")
    st.markdown(construir_caja_sintesis_ejecutiva_html(port, sim_runoff=sim_runoff), unsafe_allow_html=True)

    # 🔗 PUENTE SBN/PSA: TARJETA 7C/7D EN PORTAFOLIO ARCOIRIS
    try:
        from modules.fractal_sbn_bridge import cargar_estado_puente_7cd as _c_p7u, construir_tarjeta_puente_arcoiris_html as _h_p7u
        _p7_ui = _c_p7u(st.session_state, nombre_territorio_actual=nom_t)
        _html_p7_ui = _h_p7u(_p7_ui, nombre_territorio=nom_t)
        if _html_p7_ui:
            st.markdown(_html_p7_ui, unsafe_allow_html=True)
    except Exception:
        pass
    # Gráficos: Perfil de Amenazas (3 ejes) + Mix Arcoíris recomendado
    c_g1, c_g2 = st.columns([1.05, 1.35])
    with c_g1:
        ejes_k = list(diag["scores"].keys())
        ejes_v = list(diag["scores"].values())
        cols_e = ["#dc2626" if v >= 70 else ("#ea580c" if v >= 50 else ("#d97706" if v >= 30 else "#15803d")) for v in ejes_v]
        fig_ej = go.Figure(data=[go.Bar(
            x=ejes_v,
            y=ejes_k,
            orientation="h",
            marker_color=cols_e,
            text=[f"{v:.1f}" for v in ejes_v],
            textposition="auto",
        )])
        fig_ej.update_layout(
            title="Perfil Multi-Amenaza del Territorio (0–100)",
            xaxis=dict(title="Intensidad de amenaza / vulnerabilidad", range=[0, 108]),
            yaxis=dict(type="category"),
            height=290,
            margin=dict(l=10, r=18, t=38, b=20),
        )
        st.plotly_chart(fig_ej, width="stretch")

    with c_g2:
        fig_mx = go.Figure(data=[go.Bar(
            x=df_mix["Peso_Recomendado_pct"],
            y=[f"{FAMILIAS_ARCOIRIS[f]['emoji']} {f}" for f in df_mix["Familia"]],
            orientation="h",
            marker_color=[FAMILIAS_ARCOIRIS[f]["color"] for f in df_mix["Familia"]],
            text=[f"{p_w:.1f}% (pert. {pm:.0f}/100)" for p_w, pm in zip(df_mix["Peso_Recomendado_pct"], df_mix["Pertinencia_Media"])],
            textposition="auto",
        )])
        fig_mx.update_layout(
            title="Mix de Infraestructura Arcoíris Recomendado (% del Portafolio)",
            xaxis=dict(title="Participación sugerida en el portafolio (%)", range=[0, max(35, float(df_mix["Peso_Recomendado_pct"].max()) + 14)]),
            yaxis=dict(type="category", autorange="reversed"),
            height=290,
            margin=dict(l=10, r=20, t=38, b=20),
        )
        st.plotly_chart(fig_mx, width="stretch")

    # Filtros interactivos del portafolio
    f1, f2, f3 = st.columns([1.2, 1.3, 1.0])
    filt_am = f1.selectbox(
        "Filtrar por amenaza atendida:",
        options=["(Todas las amenazas)", "Torrencialidad / Crecientes", "Inundación / Anegamiento", "Sequía / Regulación Hídrica"],
        key=f"fhr6e_am_{slug}",
        help="Muestra las soluciones cuyo objetivo principal (o cobeneficio directo) atiende la amenaza seleccionada.",
    )
    filt_fam = f2.multiselect(
        "Filtrar por color / familia Arcoíris:",
        options=list(FAMILIAS_ARCOIRIS.keys()),
        default=list(FAMILIAS_ARCOIRIS.keys()),
        key=f"fhr6e_fam_{slug}",
        help="Activa o desactiva familias específicas (Verde/SbN, Azul/SUDS, Híbrida/SbE, Gris Estratégica, Amarilla/Gobernanza).",
    )
    solo_top = f3.checkbox(
        "Solo Prioridad Inmediata / Alta (≥50)",
        value=False,
        key=f"fhr6e_top_{slug}",
        help="Oculta medidas complementarias (<50/100) para enfocar el portafolio en intervenciones de mayor impacto.",
    )

    df_view = df_p[df_p["Familia"].isin(filt_fam)].copy()
    if filt_am != "(Todas las amenazas)":
        df_view = df_view[
            (df_view["Amenaza_Principal"] == filt_am)
            | (df_view["Cobeneficios"].str.contains(filt_am.split(" /")[0], case=False, na=False))
        ]
    if solo_top:
        df_view = df_view[df_view["Puntaje"] >= 50.0]

    # Tarjetas ejecutivas de las Top 6 soluciones filtradas
    if df_view.empty:
        st.info("No hay soluciones con esa combinación de filtros. Amplía la selección de familias o desactiva el filtro de prioridad.")
    else:
        top_cards = df_view.head(6)
        cols_card = st.columns(2)
        for idx_c, (_, row) in enumerate(top_cards.iterrows()):
            fam_info = FAMILIAS_ARCOIRIS[row["Familia"]]
            with cols_card[idx_c % 2]:
                st.markdown(
                    f'<div style="border:1px solid #cbd5e1;border-left:5px solid {fam_info["color"]};'
                    f'border-radius:10px;padding:10px 13px;background:{fam_info["bg"]};margin-bottom:10px;">'
                    f'<div style="display:flex;justify-content:space-between;align-items:center;gap:6px;flex-wrap:wrap;">'
                    f'<span style="font-size:0.75rem;font-weight:700;color:{fam_info["color"]};">'
                    f'{fam_info["emoji"]} {_esc(row["Familia"])} · {_esc(row["Codigo"])}</span>'
                    f'<span style="font-size:0.73rem;font-weight:700;color:#0f172a;background:#ffffff;padding:2px 8px;border-radius:999px;border:1px solid #cbd5e1;">'
                    f'{_esc(row["Prioridad"])} ({row["Puntaje"]:.0f}/100)</span></div>'
                    f'<div style="font-weight:700;font-size:0.88rem;color:#0f172a;margin:4px 0;">{_esc(row["Solucion"])}</div>'
                    f'<div style="font-size:0.77rem;color:#334155;line-height:1.45;">'
                    f'<b>🎯 Meta física:</b> {_esc(row["Meta_Fisica"])}<br>'
                    f'<b>💧 Efecto:</b> {_esc(row["Efecto_Hidrologico"])}<br>'
                    f'<b>📌 Disparador:</b> {_esc(row["Disparador"])} · <b>⏱️</b> {_esc(row["Horizonte"])} · <b>💰</b> {_esc(row["Inversion"])}'
                    f'</div></div>',
                    unsafe_allow_html=True,
                )

        with st.expander(f"📋 Ver matriz completa del Portafolio Arcoíris ({len(df_view)} soluciones)", expanded=False):
            st.dataframe(
                df_view[["Codigo", "Familia", "Prioridad", "Puntaje", "Solucion", "Amenaza_Principal", "Meta_Fisica", "Horizonte", "Inversion"]],
                width="stretch",
                hide_index=True,
            )

    # Exportaciones ejecutivas del Portafolio Arcoíris
    e1, e2, e3 = st.columns(3)
    e1.download_button(
        "📊 Excel Portafolio Arcoíris (.xlsx)",
        data=exportar_portafolio_excel_bytes(port),
        file_name=f"Portafolio_Arcoiris_{slug}.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        type="primary",
        key=f"fhr6e_dl_xlsx_{slug}",
        width="stretch",
        help="Descarga el portafolio priorizado con metas físicas, disparadores territoriales y el mix Arcoíris en Excel (.xlsx).",
    )
    e2.download_button(
        "🖨️ Ficha Ejecutiva Arcoíris (HTML → PDF)",
        data=construir_reporte_html_portafolio(port, sim_runoff=sim_runoff).encode("utf-8"),
        file_name=f"Portafolio_Arcoiris_{slug}.html",
        mime="text/html",
        key=f"fhr6e_dl_html_{slug}",
        width="stretch",
        help="Descarga el reporte ejecutivo autocontenido del Portafolio Arcoíris listo para imprimir o guardar como PDF A4 horizontal.",
    )
    e3.download_button(
        "📄 Tabla Portafolio (.csv)",
        data=df_p.to_csv(index=False).encode("utf-8"),
        file_name=f"Portafolio_Arcoiris_{slug}.csv",
        mime="text/csv",
        key=f"fhr6e_dl_csv_{slug}",
        width="stretch",
        help="Exporta todas las medidas prescritas y sus puntajes en formato CSV UTF-8.",
    )

    return port


if __name__ == "__main__":
    print("Ejecutando autodiagnóstico de fractal_rainbow_portfolio.py (Fase 6E v2 — Rural vs. Urbana Empinada)...")
    try:
        from modules import fractal_hydro_runoff as fhr_run
    except ImportError:
        try:
            import fractal_hydro_runoff as fhr_run
        except ImportError:
            import fractal_hydro_runoff_v2 as fhr_run

    # Caso 1: Cuenca rural de montaña (Q. La Honda)
    res_rural = {
        "nombre_territorio": "Q. La Honda (2308-01-04-24)",
        "bbox_wgs84": (-75.46, 6.25, -75.41, 6.31),
        "ancho_km": 4.8, "alto_km": 7.6,
        "pct_bosque": 41.1, "pct_urbano": 4.9,
        "fractal": {"dimension_fractal_2d": 1.224, "orden_strahler_max": 4, "relacion_bifurcacion_rb": 4.30, "sinuosidad_media": 1.18},
        "torrencialidad": {"indice_torrencialidad_tmf": 52.1, "numero_melton": 0.129, "coef_torrencialidad_ct": 9.0, "densidad_drenaje_dd": 2.56, "n_cauces_orden1": 84},
        "hidro": {"stats_dem": {
            "area_km2": 23.86, "relieve_m": 625.0, "pendiente_media_pct": 42.7, "pendiente_p90_pct": 62.2,
            "pct_area_inundacion_twi": 6.8, "area_inundacion_ha": 162.2,
            "pct_area_torrencial_spi": 1.5, "area_torrencial_ha": 35.8,
            "orden_strahler_d8": 4, "longitud_red_d8_km": 61.0,
        }},
        "calles": {"stats_calles": {"longitud_vial_km": 18.5, "pendiente_vial_media_pct": 11.4, "n_tramos_torrenciales": 8, "n_tramos_anegamiento": 3}},
    }
    sim_r = fhr_run.simular_escenarios_hidrologicos(
        res_rural, perfil_idf=fhr_run.OPCION_IDF_IDEAM_AUTO, factor_clima_pct=20.0,
        clima_etiqueta="Cambio Climático SSP2-4.5 (+20%)", pct_suds_urbano=25.0, pct_restauracion_bosque=20.0, tr_enfoque=50,
    )
    port_r = generar_portafolio_arcoiris(res_rural, sim_runoff=sim_r)
    box_r = construir_caja_sintesis_ejecutiva_html(port_r, sim_runoff=sim_r)
    print(f"  [Caso 1 — Rural Q. La Honda] Amenazas={port_r['diagnostico_amenazas']['scores']} | Rectora={port_r['df_mix_arcoiris'].iloc[0]['Familia']} ({port_r['df_mix_arcoiris'].iloc[0]['Peso_Recomendado_pct']}%)")
    assert port_r["df_mix_arcoiris"].iloc[0]["Familia"] == "Verde (SbN)"
    assert "predominantemente rural" in box_r and "Sensibilidad hidrológica" in box_r

    # Caso 2: Microcuenca urbana empinada (Q. La Presidenta / El Poblado — Melton 0.36, 58% urbano)
    res_urb = {
        "nombre_territorio": "Q. La Presidenta / El Poblado (Urbana Empinada)",
        "bbox_wgs84": (-75.58, 6.19, -75.53, 6.22),
        "ancho_km": 3.4, "alto_km": 2.6,
        "pct_bosque": 20.0, "pct_urbano": 58.0,
        "fractal": {"dimension_fractal_2d": 1.48, "orden_strahler_max": 4, "relacion_bifurcacion_rb": 4.2, "sinuosidad_media": 1.11},
        "torrencialidad": {"indice_torrencialidad_tmf": 79.4, "numero_melton": 0.36, "coef_torrencialidad_ct": 6.2, "densidad_drenaje_dd": 3.15, "n_cauces_orden1": 42},
        "hidro": {"stats_dem": {
            "area_km2": 6.8, "relieve_m": 940.0, "pendiente_media_pct": 31.5, "pendiente_p90_pct": 54.0,
            "pct_area_inundacion_twi": 9.8, "area_inundacion_ha": 66.6,
            "pct_area_torrencial_spi": 6.2, "area_torrencial_ha": 42.2,
            "orden_strahler_d8": 4, "longitud_red_d8_km": 21.4,
        }},
        "calles": {"stats_calles": {"longitud_vial_km": 74.0, "pendiente_vial_media_pct": 14.2, "n_tramos_torrenciales": 52, "n_tramos_anegamiento": 14}},
    }
    sim_u = fhr_run.simular_escenarios_hidrologicos(
        res_urb, perfil_idf=fhr_run.OPCION_IDF_IDEAM_AUTO, factor_clima_pct=20.0,
        clima_etiqueta="Cambio Climático SSP2-4.5 (+20%)", pct_suds_urbano=40.0, pct_restauracion_bosque=25.0, tr_enfoque=50,
    )
    port_u = generar_portafolio_arcoiris(res_urb, sim_runoff=sim_u)
    box_u = construir_caja_sintesis_ejecutiva_html(port_u, sim_runoff=sim_u)
    print(f"  [Caso 2 — Urbana Empinada]   Amenazas={port_u['diagnostico_amenazas']['scores']}")
    print("  [Mix Urbano Empinado]\n", port_u["df_mix_arcoiris"].to_string(index=False))
    print("  [Top 4 Medidas Urbanas]", port_u["df_portafolio"][["Codigo", "Familia", "Puntaje", "Solucion"]].head(4).to_dict("records"))
    assert "altamente urbanizada" in box_u and "Bulking Factor" in box_u
    assert "Azul (SUDS)" in port_u["df_mix_arcoiris"]["Familia"].head(3).tolist()

    xlsx_b = exportar_portafolio_excel_bytes(port_u)
    html_s = construir_reporte_html_portafolio(port_u, sim_runoff=sim_u)
    assert len(xlsx_b) > 4500 and "Síntesis Ejecutiva Integrada" in html_s
    print(f"  [Exports con Síntesis Ejecutiva] Excel={len(xlsx_b):,} bytes | HTML={len(html_s):,} chars OK")
    print("Autodiagnóstico Fase 6E v2 completado con éxito.")