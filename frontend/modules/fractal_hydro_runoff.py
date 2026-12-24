# frontend/modules/fractal_hydro_runoff.py
"""
Fase 6D — Modelación Hidrológica en Redes Antropizadas (Caudales Máximos Q_max,
Tiempos de Concentración Tc Natural vs. Urbano e Hidrogramas de Diseño Q(t)).

Integra la morfometría real extraída del DEM + Red D8 (Horton-Strahler) + Red Vial OSM +
Coberturas Cob2026 para simular:
  1. Tiempo de Concentración Natural (Kirpich, Témez, Giandotti y SCS Lag) y su
     acortamiento físico en ambientes antropizados (impermeabilización + densidad/pendiente vial).
  2. Curvas IDF regionales de Antioquia (o desagregación desde lluvia diaria P24h)
     con escenarios de cambio climático / La Niña (0% a +50%).
  3. Caudales Máximos Q_max (m³/s) para Tr = 2, 5, 10, 25, 50 y 100 años mediante ensamble:
       - SCS–Número de Curva (CN espacial con ajuste por humedad AMC I/II/III y pendiente).
       - Método Racional Modificado (óptimo para microcuencas y barrios urbanos <= 25 km²).
       - GIUH Fractal (Rodríguez-Iturbe & Valdés, 1979) alimentado con Rb y L_Ω reales de D8.
       - Factor de Abultamiento Torrencial (Bulking Factor) cuando Melton >= 0.25.
  4. Simulación comparativa "Antes (Actual) vs. Después (Portafolio Arcoíris: SUDS + SbN)"
     mostrando reducción de Q_max (%), volumen retenido (m³) y ganancia de Tc (min).

El núcleo matemático NO importa Streamlit para facilitar pruebas CLI y reutilización.
"""

from __future__ import annotations

import html
import io
import math
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd


# ==============================================================================
# 1. CURVAS IDF REGIONALES DE ANTIOQUIA / TRÓPICO ANDINO (MODELO BERNARD-IDEAM)
#    I(Tr, d_min) = a * (Tr ** m) / ((d_min + b) ** c)  [mm/h]
# ==============================================================================
PERFILES_IDF_ANTIOQUIA: Dict[str, Dict[str, Any]] = {
    "Valle de Aburrá / Medellín (Andino Urbano)": {
        "a": 940.0,
        "m": 0.19,
        "b": 11.0,
        "c": 0.73,
        "p24_tr10_ref_mm": 98.0,
        "descripcion": "Gradiente convectivo típico de Medellín y laderas del Valle de Aburrá (estaciones Olaya Herrera / SIATA).",
    },
    "Oriente Antioqueño / Altiplano (Rionegro–Guarne)": {
        "a": 820.0,
        "m": 0.18,
        "b": 10.5,
        "c": 0.72,
        "p24_tr10_ref_mm": 88.0,
        "descripcion": "Altiplano de San Nicolás (>2,100 m s.n.m.): aguaceros frecuentes de intensidad moderada-alta.",
    },
    "Vertiente Cafetera / Suroeste y Occidente": {
        "a": 1060.0,
        "m": 0.20,
        "b": 11.5,
        "c": 0.74,
        "p24_tr10_ref_mm": 112.0,
        "descripcion": "Vertientes andinas húmedas con fuerte efecto orográfico y tormentas de alta intensidad.",
    },
    "Bajo Cauca / Urabá / Magdalena Medio (Tierras Bajas)": {
        "a": 1290.0,
        "m": 0.21,
        "b": 12.0,
        "c": 0.71,
        "p24_tr10_ref_mm": 148.0,
        "descripcion": "Lluvias convectivas tropicales muy intensas típicas de zonas bajas y húmedas de Antioquia.",
    },
    "Personalizado por P₂₄h (Desagregación IDEAM)": {
        "a": 940.0,
        "m": 0.19,
        "b": 11.0,
        "c": 0.73,
        "p24_tr10_ref_mm": 100.0,
        "descripcion": "Escala la curva IDF automáticamente a partir de la precipitación máxima diaria P₂₄h (Tr=10 años) que ingreses.",
    },
}

PERIODOS_RETORNO_DEF: List[int] = [2, 5, 10, 25, 50, 100]

ESCENARIOS_CLIMA: Dict[str, float] = {
    "Histórico Base (0%)": 0.0,
    "La Niña Moderada (+15%)": 15.0,
    "Cambio Climático SSP2-4.5 (+20%)": 20.0,
    "Extremo La Niña + SSP5-8.5 (+35%)": 35.0,
}


def calcular_intensidad_idf_mm_h(
    tr_anos: float,
    duracion_min: float,
    perfil_idf: str = "Valle de Aburrá / Medellín (Andino Urbano)",
    factor_clima_pct: float = 0.0,
    p24_tr10_custom_mm: Optional[float] = None,
) -> float:
    """Calcula la intensidad de lluvia I(Tr, d) en mm/h según perfil IDF regional."""
    cfg = PERFILES_IDF_ANTIOQUIA.get(perfil_idf) or list(PERFILES_IDF_ANTIOQUIA.values())[0]
    tr = max(1.01, float(tr_anos))
    d = max(5.0, float(duracion_min))
    i_base = cfg["a"] * (tr ** cfg["m"]) / ((d + cfg["b"]) ** cfg["c"])

    escala_p24 = 1.0
    if p24_tr10_custom_mm is not None and float(p24_tr10_custom_mm) > 10.0:
        escala_p24 = float(p24_tr10_custom_mm) / max(10.0, float(cfg["p24_tr10_ref_mm"]))

    f_clima = 1.0 + max(-30.0, min(100.0, float(factor_clima_pct))) / 100.0
    return round(float(i_base * escala_p24 * f_clima), 2)


# ==============================================================================
# 2. EXTRACCIÓN DE PARÁMETROS FÍSICOS DESDE `res_hr` Y CÁLCULO DE Tc DUAL
# ==============================================================================
def extraer_parametros_fisicos_cuenca(res_hr: Dict[str, Any]) -> Dict[str, Any]:
    """Consolida todos los parámetros geomorfológicos, viales y de cobertura desde `res_hr`."""
    sd = (res_hr.get("hidro") or {}).get("stats_dem") or {}
    sc = (res_hr.get("calles") or {}).get("stats_calles") or {}
    frac = res_hr.get("fractal") or {}
    torr = res_hr.get("torrencialidad") or {}

    area_km2 = max(0.05, float(sd.get("area_km2") or 1.0))
    relieve_m = max(1.0, float(sd.get("relieve_m") or 50.0))
    pend_media_pct = max(0.3, float(sd.get("pendiente_media_pct") or 5.0))
    pend_p90_pct = max(pend_media_pct, float(sd.get("pendiente_p90_pct") or pend_media_pct))

    ancho_km = float(res_hr.get("ancho_km") or math.sqrt(area_km2))
    alto_km = float(res_hr.get("alto_km") or math.sqrt(area_km2))
    sinu = float(frac.get("sinuosidad_media") or 1.15)
    sinu = float(np.clip(sinu, 1.02, 1.85))

    # Longitud del cauce principal Lc (km): Ley de Hack (1.4 * A^0.6) calibrada con eje del polígono
    lc_hack = 1.40 * (area_km2 ** 0.60)
    lc_geom = max(ancho_km, alto_km) * 0.88 * sinu
    lc_km = max(0.25, 0.55 * lc_hack + 0.45 * lc_geom)

    # Pendiente del cauce principal Sc (m/m) — siempre más suave que la pendiente media de laderas
    sc_rel = (relieve_m * 0.72) / (lc_km * 1000.0)
    sc_dem = (pend_media_pct / 100.0) * 0.45
    pend_cauce_m_m = float(np.clip(0.65 * sc_rel + 0.35 * sc_dem, 0.0015, 0.45))

    pct_bosque = res_hr.get("pct_bosque")
    pct_urbano = res_hr.get("pct_urbano")
    bosque_eff = float(np.clip(pct_bosque, 0.0, 100.0)) if pct_bosque is not None else 40.0
    urbano_eff = float(np.clip(pct_urbano, 0.0, 100.0)) if pct_urbano is not None else 10.0
    if bosque_eff + urbano_eff > 100.0:
        tot_bu = bosque_eff + urbano_eff
        bosque_eff = bosque_eff / tot_bu * 100.0
        urbano_eff = urbano_eff / tot_bu * 100.0
    mixto_eff = max(0.0, 100.0 - bosque_eff - urbano_eff)

    long_vial_km = max(0.0, float(sc.get("longitud_vial_km") or 0.0))
    dens_vial_km_km2 = long_vial_km / area_km2
    pend_vial_pct = float(sc.get("pendiente_vial_media_pct") or (pend_media_pct * 0.55))
    n_vias_torr = int(sc.get("n_tramos_torrenciales") or 0)

    orden_s = max(1, int(frac.get("orden_strahler_max") or sd.get("orden_strahler_d8") or 3))
    rb = float(frac.get("relacion_bifurcacion_rb") or sd.get("rb_horton_d8") or 3.8)
    rb = float(np.clip(rb, 2.0, 6.5))
    d2d = float(frac.get("dimension_fractal_2d") or 1.35)
    long_red_km = max(lc_km, float(sd.get("longitud_red_d8_km") or lc_km * 2.5))
    dd = long_red_km / area_km2
    melton = float(torr.get("numero_melton") or ((relieve_m / 1000.0) / math.sqrt(area_km2)))
    itmf = float(torr.get("indice_torrencialidad_tmf") or 35.0)

    return {
        "nombre_territorio": str(res_hr.get("nombre_territorio") or "Cuenca"),
        "area_km2": round(area_km2, 3),
        "relieve_m": round(relieve_m, 1),
        "pendiente_media_pct": round(pend_media_pct, 2),
        "pendiente_p90_pct": round(pend_p90_pct, 2),
        "lc_km": round(lc_km, 3),
        "pendiente_cauce_m_m": round(pend_cauce_m_m, 5),
        "sinuosidad": round(sinu, 3),
        "pct_bosque": round(bosque_eff, 2),
        "pct_urbano": round(urbano_eff, 2),
        "pct_mixto_agro": round(mixto_eff, 2),
        "cobertura_medida": (pct_bosque is not None and pct_urbano is not None),
        "longitud_vial_km": round(long_vial_km, 2),
        "densidad_vial_km_km2": round(dens_vial_km_km2, 2),
        "pendiente_vial_pct": round(pend_vial_pct, 2),
        "n_vias_torrenciales": n_vias_torr,
        "orden_strahler": orden_s,
        "rb_horton": round(rb, 3),
        "d2d_fractal": round(d2d, 3),
        "longitud_red_km": round(long_red_km, 2),
        "dd_km_km2": round(dd, 3),
        "numero_melton": round(melton, 3),
        "itmf": round(itmf, 1),
        "twi_pct": float(sd.get("pct_area_inundacion_twi") or 0.0),
        "spi_pct": float(sd.get("pct_area_torrencial_spi") or 0.0),
    }


def _ajustar_cn_amc(cn_ii: float, amc: str = "AMC II (Normal)") -> float:
    """Convierte CN(II) a condición seca AMC I o húmeda/saturada AMC III (Chow et al. 1988)."""
    cn = float(np.clip(cn_ii, 30.0, 98.0))
    amc_u = str(amc or "II").upper()
    if "III" in amc_u or "HUMED" in amc_u or "SATUR" in amc_u:
        cn_out = (23.0 * cn) / (10.0 + 0.13 * cn)
    elif " I " in f" {amc_u} " or amc_u.endswith(" I") or "SEC" in amc_u:
        cn_out = (4.2 * cn) / (10.0 - 0.058 * cn)
    else:
        cn_out = cn
    return round(float(np.clip(cn_out, 30.0, 98.5)), 2)


def calcular_cn_compuesto(
    pct_bosque: float,
    pct_urbano: float,
    pct_mixto: float,
    pendiente_media_pct: float,
    grupo_suelo: str = "B (Franco-arcilloso andino)",
    amc: str = "AMC II (Normal)",
    pct_suds_urbano: float = 0.0,
    pct_restauracion_bosque: float = 0.0,
) -> Dict[str, Any]:
    """
    Estima el Número de Curva (CN) compuesto NRCS TR-55 ajustado por grupo hidrológico
    de suelo (A/B/C/D), pendiente (Huang et al. 2006), humedad antecedente (AMC) y
    posibles intervenciones Arcoíris (SUDS urbano + Restauración SbN).
    """
    tabla_cn = {
        "A": {"bosque": 36.0, "mixto": 58.0, "urbano": 89.0, "suds": 70.0},
        "B": {"bosque": 58.0, "mixto": 74.0, "urbano": 92.0, "suds": 75.0},
        "C": {"bosque": 72.0, "mixto": 82.0, "urbano": 94.0, "suds": 80.0},
        "D": {"bosque": 79.0, "mixto": 86.0, "urbano": 95.0, "suds": 84.0},
    }
    letra = str(grupo_suelo or "B").strip()[:1].upper()
    cns = tabla_cn.get(letra, tabla_cn["B"])

    # Aplicar intervenciones Arcoíris sobre las fracciones de uso del suelo
    f_rest = float(np.clip(pct_restauracion_bosque, 0.0, 100.0)) / 100.0
    delta_bosq = pct_mixto * f_rest
    bosq_fin = pct_bosque + delta_bosq
    mix_fin = max(0.0, pct_mixto - delta_bosq)

    f_suds = float(np.clip(pct_suds_urbano, 0.0, 100.0)) / 100.0
    urb_suds = pct_urbano * f_suds
    urb_conv = max(0.0, pct_urbano - urb_suds)

    tot = max(1e-6, bosq_fin + mix_fin + urb_conv + urb_suds)
    cn_ii_base = (
        bosq_fin * cns["bosque"]
        + mix_fin * cns["mixto"]
        + urb_conv * cns["urbano"]
        + urb_suds * cns["suds"]
    ) / tot

    # Ajuste por pendiente de Huang et al. (2006): CN_s = CN_II * (322.79 + 15.63*S) / (S + 323.52)
    s_dec = float(np.clip(pendiente_media_pct / 100.0, 0.005, 0.80))
    cn_ii_pend = cn_ii_base * (322.79 + 15.63 * s_dec) / (s_dec + 323.52)
    cn_ii_pend = float(np.clip(cn_ii_pend, 32.0, 98.0))

    cn_eff = _ajustar_cn_amc(cn_ii_pend, amc)
    s_mm = (25400.0 / cn_eff) - 254.0
    ia_mm = 0.2 * s_mm

    # Coeficiente de escorrentía compuesto C (Método Racional) consistente con coberturas + pendiente
    f_pend_c = float(np.clip((pendiente_media_pct - 5.0) / 80.0, 0.0, 0.14))
    c_comp = (
        bosq_fin * (0.18 + 0.5 * f_pend_c)
        + mix_fin * (0.38 + 0.7 * f_pend_c)
        + urb_conv * (0.82 + 0.3 * f_pend_c)
        + urb_suds * (0.48 + 0.4 * f_pend_c)
    ) / tot
    if "III" in str(amc).upper():
        c_comp = min(0.95, c_comp * 1.12)
    elif " I " in f" {str(amc).upper()} " or str(amc).upper().endswith(" I"):
        c_comp = max(0.10, c_comp * 0.86)

    return {
        "cn_ii_base": round(cn_ii_base, 2),
        "cn_ii_pend": round(cn_ii_pend, 2),
        "cn_efectivo": round(cn_eff, 2),
        "s_retencion_mm": round(s_mm, 2),
        "ia_abstraccion_mm": round(ia_mm, 2),
        "c_racional": round(float(np.clip(c_comp, 0.10, 0.95)), 3),
        "pct_bosque_esc": round(bosq_fin, 2),
        "pct_urbano_suds_esc": round(urb_suds, 2),
    }


def calcular_tiempos_concentracion(
    params: Dict[str, Any],
    cn_info: Dict[str, Any],
    pct_suds_urbano: float = 0.0,
    pct_restauracion_bosque: float = 0.0,
) -> Dict[str, Any]:
    """
    Calcula el Tiempo de Concentración Natural (4 fórmulas clásicas + mediana robusta) y
    el Tiempo de Concentración Antropizado (integrando impermeabilización + red vial OSM).
    """
    area_km2 = params["area_km2"]
    lc_km = params["lc_km"]
    lc_m = lc_km * 1000.0
    sc = params["pendiente_cauce_m_m"]
    relieve_m = params["relieve_m"]
    pend_pct = params["pendiente_media_pct"]

    # 1. Kirpich (1940) [min]
    tc_kirpich = 0.0195 * (lc_m ** 0.77) * (sc ** -0.385)

    # 2. Témez (1978) [min] = 0.3 * (L_km / Sc^0.25)^0.76 horas -> * 60 min
    tc_temez = 18.0 * ((lc_km / (sc ** 0.25)) ** 0.76)

    # 3. Giandotti (1934) [min] (alta montaña / andino)
    h_med = max(5.0, relieve_m * 0.48)
    tc_giandotti = 60.0 * (4.0 * math.sqrt(area_km2) + 1.5 * lc_km) / (0.8 * math.sqrt(h_med))

    # 4. SCS Lag (NRCS) [min]
    lc_ft = lc_m * 3.28084
    s_in = max(0.15, cn_info["s_retencion_mm"] / 25.4)
    tc_scs = (1.0 / 0.6) * ((lc_ft ** 0.8) * ((s_in + 1.0) ** 0.7) / (1900.0 * (max(0.5, pend_pct) ** 0.5))) * 60.0

    # Acotar rangos físicamente razonables y tomar mediana robusta
    vals_nat = [max(5.0, float(v)) for v in (tc_kirpich, tc_temez, tc_giandotti, tc_scs)]
    tc_natural_min = float(np.median(vals_nat))

    # Factor de aceleración por red antropizada (calles + impermeabilización + canalización)
    f_imp_efectivo = max(0.0, (params["pct_urbano"] / 100.0) * (1.0 - 0.55 * float(np.clip(pct_suds_urbano, 0.0, 100.0)) / 100.0))
    dens_vial = params["densidad_vial_km_km2"]
    pend_vial = params["pendiente_vial_pct"]

    red_imp = 0.48 * (f_imp_efectivo ** 0.75)
    red_vial = 0.16 * min(1.0, dens_vial / 12.0) * min(1.25, max(0.35, pend_vial / 9.0)) * (1.0 - 0.45 * float(np.clip(pct_suds_urbano, 0.0, 100.0)) / 100.0)
    k_urb = float(np.clip(1.0 - red_imp - red_vial, 0.32, 1.0))

    # Ganancia de rugosidad / retardo por restauración ecológica SbN en cabeceras
    f_rest_retardo = 1.0 + 0.14 * (float(np.clip(pct_restauracion_bosque, 0.0, 100.0)) / 100.0) * (params["pct_mixto_agro"] / 100.0)

    tc_antrop_min = max(5.0, tc_natural_min * k_urb * f_rest_retardo)
    delta_tc_pct = ((tc_antrop_min - tc_natural_min) / max(1e-6, tc_natural_min)) * 100.0

    return {
        "tc_kirpich_min": round(tc_kirpich, 1),
        "tc_temez_min": round(tc_temez, 1),
        "tc_giandotti_min": round(tc_giandotti, 1),
        "tc_scs_lag_min": round(tc_scs, 1),
        "tc_natural_min": round(tc_natural_min, 1),
        "tc_antropizado_min": round(tc_antrop_min, 1),
        "factor_aceleracion_k_urb": round(k_urb, 3),
        "delta_tc_pct": round(delta_tc_pct, 1),
    }


# ==============================================================================
# 3. ENSAYO MULTI-MÉTODO DE CAUDALES MÁXIMOS (SCS + RACIONAL + GIUH FRACTAL)
#    Y CONSTRUCCIÓN DE HIDROGRAMA Q(t)
# ==============================================================================
def _evaluar_tormenta_un_tr(
    params: Dict[str, Any],
    cn_info: Dict[str, Any],
    tc_info: Dict[str, Any],
    tr_anos: int,
    perfil_idf: str,
    factor_clima_pct: float,
    p24_tr10_custom_mm: Optional[float],
    usar_tc_antropizado: bool = True,
) -> Dict[str, Any]:
    """Evalúa un periodo de retorno Tr entregando SCS-CN, Racional, GIUH Fractal, Bulking y Q(t)."""
    area_km2 = params["area_km2"]
    tc_min = tc_info["tc_antropizado_min"] if usar_tc_antropizado else tc_info["tc_natural_min"]

    # Duración crítica de tormenta: >= Tc (y >= 15 min) con leve margen para máxima respuesta
    dur_min = max(15.0, tc_min * 1.15)
    dur_h = dur_min / 60.0
    tc_h = tc_min / 60.0

    intens_mm_h = calcular_intensidad_idf_mm_h(
        tr_anos=tr_anos,
        duracion_min=dur_min,
        perfil_idf=perfil_idf,
        factor_clima_pct=factor_clima_pct,
        p24_tr10_custom_mm=p24_tr10_custom_mm,
    )
    # Factor de reducción areal (ARF) para tormentas convectivas en cuencas extensas (>15 km²)
    arf = 1.0 / (1.0 + 0.012 * math.sqrt(max(0.0, area_km2 - 10.0))) if area_km2 > 10.0 else 1.0
    p_bruta_mm = intens_mm_h * dur_h * arf

    # Lluvia efectiva Pe (SCS-CN)
    s_mm = cn_info["s_retencion_mm"]
    ia_mm = cn_info["ia_abstraccion_mm"]
    if p_bruta_mm > ia_mm:
        pe_mm = ((p_bruta_mm - ia_mm) ** 2) / (p_bruta_mm - ia_mm + s_mm)
    else:
        # Escorrentía mínima directa sobre fracción impermeable conectada
        pe_mm = p_bruta_mm * (params["pct_urbano"] / 100.0) * 0.65

    # 1) Método SCS-CN Hidrograma Unitario Sintético (NRCS)
    # Tiempo al pico Tp (h) = D/2 + 0.6*Tc
    tp_h = max(0.08, 0.5 * dur_h + 0.6 * tc_h)
    qp_scs = (0.208 * area_km2 * pe_mm) / tp_h

    # 2) Método Racional Modificado (CIA): usa intensidad a duración = Tc
    i_tc = calcular_intensidad_idf_mm_h(
        tr_anos=tr_anos,
        duracion_min=tc_min,
        perfil_idf=perfil_idf,
        factor_clima_pct=factor_clima_pct,
        p24_tr10_custom_mm=p24_tr10_custom_mm,
    )
    qp_racional = (cn_info["c_racional"] * i_tc * arf * area_km2) / 3.6

    # 3) GIUH Fractal (Rodríguez-Iturbe & Valdés, 1979) acoplado con Rb y L_Ω de la red D8
    # Velocidad característica de onda cinemática v (m/s) desde Lc / Tc
    v_m_s = float(np.clip((params["lc_km"] * 1000.0) / max(180.0, tc_min * 60.0), 0.35, 4.8))
    rb = params["rb_horton"]
    rl = 2.15  # Relación de longitudes media andina (Horton)
    ra = min(6.5, rb * 1.08)
    # Longitud del cauce de mayor orden L_Omega (km)
    l_omega_km = max(0.15, params["lc_km"] / (1.0 + 0.35 * max(0, params["orden_strahler"] - 1)))
    # Pico del GIUH (h^-1): qp_giuh_h = 1.31 * (R_l^0.43) * (v_km_h / L_omega_km)
    v_km_h = v_m_s * 3.6
    u_p_h = min(4.5, 1.31 * (rl ** 0.43) * (v_km_h / max(0.15, l_omega_km)) * 0.28)
    # Caudal pico GIUH (m³/s): Qp = (A_km2 * Pe_mm / 3.6) * u_p_h
    qp_giuh = (area_km2 * pe_mm / 3.6) * u_p_h

    # Ensamble robusto según escala de cuenca
    if area_km2 <= 25.0:
        qp_ensamble = 0.45 * qp_scs + 0.35 * qp_racional + 0.20 * qp_giuh
    else:
        qp_ensamble = 0.65 * qp_scs + 0.35 * qp_giuh

    # Factor de Abultamiento Torrencial (Bulking Factor) por transporte de sedimentos / detritos
    melton = params["numero_melton"]
    if melton >= 0.30:
        f_bulking = float(np.clip(1.20 + 1.15 * (melton - 0.30), 1.20, 1.60))
    elif melton >= 0.22:
        f_bulking = float(np.clip(1.05 + 1.8 * (melton - 0.22), 1.05, 1.20))
    else:
        f_bulking = 1.0
    qp_torrencial = qp_ensamble * f_bulking

    # Volumen total de escorrentía directa (m³) y caudal específico (m³/s/km²)
    vol_esc_m3 = pe_mm * area_km2 * 1000.0
    q_esp = qp_ensamble / area_km2

    # Construir hidrograma sintético continuo Q(t) (curva Gamma NRCS m = 3.77)
    t_max_min = max(90.0, tp_h * 60.0 * 4.5)
    t_grid_min = np.linspace(0.0, t_max_min, 90)
    tp_min = tp_h * 60.0
    ratio = t_grid_min / max(1.0, tp_min)
    m_gamma = 3.77
    q_norm = np.where(ratio > 0, (ratio ** m_gamma) * np.exp(m_gamma * (1.0 - ratio)), 0.0)
    q_hydro = qp_ensamble * q_norm
    q_hydro_torr = qp_torrencial * q_norm

    return {
        "Tr_anos": int(tr_anos),
        "Duracion_critica_min": round(dur_min, 1),
        "Intensidad_mm_h": round(intens_mm_h, 1),
        "P_bruta_mm": round(p_bruta_mm, 1),
        "Pe_efectiva_mm": round(pe_mm, 1),
        "Q_SCS_m3s": round(qp_scs, 2),
        "Q_Racional_m3s": round(qp_racional, 2),
        "Q_GIUH_Fractal_m3s": round(qp_giuh, 2),
        "Q_Diseno_Liquido_m3s": round(qp_ensamble, 2),
        "Factor_Bulking": round(f_bulking, 2),
        "Q_Torrencial_Detritos_m3s": round(qp_torrencial, 2),
        "Caudal_Especifico_m3s_km2": round(q_esp, 2),
        "Volumen_Escorrentia_m3": round(vol_esc_m3, 0),
        "Tp_min": round(tp_min, 1),
        "t_min": t_grid_min.tolist(),
        "q_m3s": [round(float(v), 3) for v in q_hydro],
        "q_torr_m3s": [round(float(v), 3) for v in q_hydro_torr],
    }


def simular_escenarios_hidrologicos(
    res_hr: Dict[str, Any],
    perfil_idf: str = "Valle de Aburrá / Medellín (Andino Urbano)",
    grupo_suelo: str = "B (Franco-arcilloso andino)",
    amc: str = "AMC II (Normal)",
    factor_clima_pct: float = 0.0,
    p24_tr10_custom_mm: Optional[float] = None,
    pct_suds_urbano: float = 0.0,
    pct_restauracion_bosque: float = 0.0,
    tr_enfoque: int = 25,
) -> Dict[str, Any]:
    """
    Ejecuta la simulación completa de Fase 6D sobre un territorio analizado (`res_hr`):
      - Escenario Base Actual (red antropizada tal como existe hoy).
      - Escenario Natural de Referencia (sin aceleración vial/urbana, para cuantificar el impacto urbano).
      - Escenario Con Intervenciones Arcoíris (si `pct_suds_urbano > 0` o `pct_restauracion_bosque > 0`).
    """
    params = extraer_parametros_fisicos_cuenca(res_hr)

    # 1) Condición Actual (Antropizada)
    cn_actual = calcular_cn_compuesto(
        params["pct_bosque"], params["pct_urbano"], params["pct_mixto_agro"],
        params["pendiente_media_pct"], grupo_suelo=grupo_suelo, amc=amc,
        pct_suds_urbano=0.0, pct_restauracion_bosque=0.0,
    )
    tc_actual = calcular_tiempos_concentracion(params, cn_actual, 0.0, 0.0)

    # 2) Condición con Intervenciones Arcoíris (SUDS + SbN)
    tiene_interv = (float(pct_suds_urbano) > 0.0) or (float(pct_restauracion_bosque) > 0.0)
    cn_interv = calcular_cn_compuesto(
        params["pct_bosque"], params["pct_urbano"], params["pct_mixto_agro"],
        params["pendiente_media_pct"], grupo_suelo=grupo_suelo, amc=amc,
        pct_suds_urbano=pct_suds_urbano, pct_restauracion_bosque=pct_restauracion_bosque,
    )
    tc_interv = calcular_tiempos_concentracion(params, cn_interv, pct_suds_urbano, pct_restauracion_bosque)

    filas_actual: List[Dict[str, Any]] = []
    filas_interv: List[Dict[str, Any]] = []
    hidros_actual: Dict[int, Dict[str, Any]] = {}
    hidros_interv: Dict[int, Dict[str, Any]] = {}
    hidro_natural_enfoque: Optional[Dict[str, Any]] = None

    for tr in PERIODOS_RETORNO_DEF:
        ev_a = _evaluar_tormenta_un_tr(
            params, cn_actual, tc_actual, tr, perfil_idf, factor_clima_pct, p24_tr10_custom_mm,
            usar_tc_antropizado=True,
        )
        hidros_actual[tr] = ev_a
        filas_actual.append({k: v for k, v in ev_a.items() if k not in ("t_min", "q_m3s", "q_torr_m3s")})

        ev_i = _evaluar_tormenta_un_tr(
            params, cn_interv, tc_interv, tr, perfil_idf, factor_clima_pct, p24_tr10_custom_mm,
            usar_tc_antropizado=True,
        )
        hidros_interv[tr] = ev_i
        filas_interv.append({k: v for k, v in ev_i.items() if k not in ("t_min", "q_m3s", "q_torr_m3s")})

        if tr == int(tr_enfoque):
            hidro_natural_enfoque = _evaluar_tormenta_un_tr(
                params, cn_actual, tc_actual, tr, perfil_idf, factor_clima_pct, p24_tr10_custom_mm,
                usar_tc_antropizado=False,
            )

    df_actual = pd.DataFrame(filas_actual)
    df_interv = pd.DataFrame(filas_interv)

    tr_key = int(tr_enfoque) if int(tr_enfoque) in hidros_actual else 25
    ev_enf_a = hidros_actual[tr_key]
    ev_enf_i = hidros_interv[tr_key]

    red_q_pct = (
        ((ev_enf_a["Q_Diseno_Liquido_m3s"] - ev_enf_i["Q_Diseno_Liquido_m3s"]) / max(1e-6, ev_enf_a["Q_Diseno_Liquido_m3s"])) * 100.0
        if tiene_interv
        else 0.0
    )
    vol_ret_m3 = max(0.0, ev_enf_a["Volumen_Escorrentia_m3"] - ev_enf_i["Volumen_Escorrentia_m3"]) if tiene_interv else 0.0
    gan_tc_min = max(0.0, tc_interv["tc_antropizado_min"] - tc_actual["tc_antropizado_min"]) if tiene_interv else 0.0

    return {
        "params": params,
        "config": {
            "perfil_idf": perfil_idf,
            "grupo_suelo": grupo_suelo,
            "amc": amc,
            "factor_clima_pct": float(factor_clima_pct),
            "p24_tr10_custom_mm": p24_tr10_custom_mm,
            "pct_suds_urbano": float(pct_suds_urbano),
            "pct_restauracion_bosque": float(pct_restauracion_bosque),
            "tr_enfoque": tr_key,
            "tiene_intervencion": tiene_interv,
        },
        "cn_actual": cn_actual,
        "cn_interv": cn_interv,
        "tc_actual": tc_actual,
        "tc_interv": tc_interv,
        "df_escenarios_actual": df_actual,
        "df_escenarios_interv": df_interv,
        "hidros_actual": hidros_actual,
        "hidros_interv": hidros_interv,
        "hidro_natural_enfoque": hidro_natural_enfoque,
        "resumen_enfoque": {
            "tr_anos": tr_key,
            "q_actual_m3s": ev_enf_a["Q_Diseno_Liquido_m3s"],
            "q_torr_actual_m3s": ev_enf_a["Q_Torrencial_Detritos_m3s"],
            "q_interv_m3s": ev_enf_i["Q_Diseno_Liquido_m3s"],
            "reduccion_q_pct": round(red_q_pct, 1),
            "volumen_retenido_m3": round(vol_ret_m3, 0),
            "ganancia_tc_min": round(gan_tc_min, 1),
        },
    }


def exportar_runoff_excel_bytes(sim: Dict[str, Any]) -> bytes:
    """Exporta la tabla de caudales máximos Tr=2..100 años y parámetros físicos a Excel (.xlsx)."""
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill

    wb = openpyxl.Workbook()
    fill_hdr = PatternFill(start_color="0F766E", end_color="0F766E", fill_type="solid")
    font_hdr = Font(color="FFFFFF", bold=True, size=10)

    ws1 = wb.active
    ws1.title = "Caudales_Actual_Tr"
    df_a = sim["df_escenarios_actual"]
    ws1.append(list(df_a.columns))
    for i in range(1, len(df_a.columns) + 1):
        c = ws1.cell(row=1, column=i)
        c.fill, c.font = fill_hdr, font_hdr
        c.alignment = Alignment(horizontal="center", wrap_text=True)
    for _, r in df_a.iterrows():
        ws1.append(r.tolist())
    ws1.freeze_panes = "B2"

    if sim["config"]["tiene_intervencion"]:
        ws2 = wb.create_sheet("Caudales_Con_Arcoiris")
        df_i = sim["df_escenarios_interv"]
        ws2.append(list(df_i.columns))
        for i in range(1, len(df_i.columns) + 1):
            c = ws2.cell(row=1, column=i)
            c.fill, c.font = fill_hdr, font_hdr
            c.alignment = Alignment(horizontal="center", wrap_text=True)
        for _, r in df_i.iterrows():
            ws2.append(r.tolist())
        ws2.freeze_panes = "B2"

    ws3 = wb.create_sheet("Parametros_Tc_CN")
    ws3.append(["Parámetro", "Valor"])
    for i in (1, 2):
        ws3.cell(row=1, column=i).fill = fill_hdr
        ws3.cell(row=1, column=i).font = font_hdr
    p = sim["params"]
    tc = sim["tc_actual"]
    cn = sim["cn_actual"]
    for k, v in [
        ("Territorio", p["nombre_territorio"]),
        ("Área DEM (km²)", p["area_km2"]),
        ("Longitud cauce principal Lc (km)", p["lc_km"]),
        ("Pendiente cauce Sc (m/m)", p["pendiente_cauce_m_m"]),
        ("Bosque natural (%)", p["pct_bosque"]),
        ("Urbano impermeable (%)", p["pct_urbano"]),
        ("Densidad vial OSM (km/km²)", p["densidad_vial_km_km2"]),
        ("CN efectivo actual", cn["cn_efectivo"]),
        ("Coeficiente Racional C", cn["c_racional"]),
        ("Tc Natural — Kirpich (min)", tc["tc_kirpich_min"]),
        ("Tc Natural — Témez (min)", tc["tc_temez_min"]),
        ("Tc Natural — Giandotti (min)", tc["tc_giandotti_min"]),
        ("Tc Natural — SCS Lag (min)", tc["tc_scs_lag_min"]),
        ("Tc Natural Mediano (min)", tc["tc_natural_min"]),
        ("Tc Antropizado Real (min)", tc["tc_antropizado_min"]),
        ("Acortamiento urbano ΔTc (%)", tc["delta_tc_pct"]),
        ("Perfil IDF", sim["config"]["perfil_idf"]),
        ("Escenario climático (%)", sim["config"]["factor_clima_pct"]),
    ]:
        ws3.append([k, v])
    ws3.column_dimensions["A"].width = 36
    ws3.column_dimensions["B"].width = 32

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ==============================================================================
# 4. INTERFAZ STREAMLIT INTEGRADA (FASE 6D — LAZY IMPORT PARA CERO ACOPLAMIENTO)
# ==============================================================================
def render_simulador_caudales_ui(res_hr: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """
    Renderiza el Simulador Hidrológico Antropizado (Fase 6D) para el territorio ya
    calculado en `res_hr` y retorna el diccionario `sim` para acoplarlo con Fase 6E.
    """
    import plotly.graph_objects as go
    import streamlit as st

    nom_t = str(res_hr.get("nombre_territorio") or "Territorio")
    slug = "".join(ch if ch.isalnum() else "_" for ch in nom_t).strip("_")[:28] or "Cuenca"

    st.markdown("#### 🌧️ Modelación Hidrológica en Red Antropizada: Caudales Máximos ($Q_{\\max}$) y Tiempos de Concentración ($T_c$)")
    st.caption(
        "Combina la **red natural D8** (Horton–Strahler, $L_c$, $R_b$), la **red vial OSM** (aceleración por calles y pendientes) "
        "y las **coberturas `Cob2026`** (Curva Número $CN$) para estimar $T_c$ natural vs. antropizado, caudales pico $Q_{\\max}$ "
        "($T_r = 2\\text{–}100$ años) e hidrogramas $Q(t)$, incluyendo el **efecto amortiguador de soluciones Arcoíris**."
    )

    c1, c2, c3, c4 = st.columns([1.45, 1.1, 0.95, 0.95])
    perfil_idf = c1.selectbox(
        "Perfil de curvas IDF regionales:",
        options=list(PERFILES_IDF_ANTIOQUIA.keys()),
        index=0,
        key=f"fhr6d_idf_{slug}",
        help="Selecciona la curva Intensidad–Duración–Frecuencia representativa de tu región en Antioquia o elige Personalizado por P₂₄h.",
    )
    grupo_suelo = c2.selectbox(
        "Grupo hidrológico de suelo (NRCS):",
        options=[
            "A (Arenoso / muy permeable)",
            "B (Franco-arcilloso andino)",
            "C (Arcilloso / baja infiltración)",
            "D (Muy arcilloso / saturable)",
        ],
        index=1,
        key=f"fhr6d_suelo_{slug}",
        help="Controla el Número de Curva (CN) base: Grupo B representa bien suelos volcánicos/andinos de Antioquia; Grupo C/D suelos más compactados o húmedos.",
    )
    amc = c3.selectbox(
        "Humedad antecedente (AMC):",
        options=["AMC I (Seco)", "AMC II (Normal)", "AMC III (Saturado / La Niña)"],
        index=1,
        key=f"fhr6d_amc_{slug}",
        help="Condición previa del suelo antes del aguacero. AMC III refleja suelos saturados tras varios días de lluvia (escenario crítico La Niña).",
    )
    tr_enf = c4.selectbox(
        "Periodo de retorno enfoque ($T_r$):",
        options=PERIODOS_RETORNO_DEF,
        index=3,
        format_func=lambda x: f"Tr = {x} años",
        key=f"fhr6d_tr_{slug}",
        help="Periodo de retorno principal para graficar el hidrograma comparativo Q(t) y calcular los volúmenes retenidos.",
    )

    s1, s2, s3, s4 = st.columns([1.2, 1.0, 1.0, 1.0])
    clima_lbl = s1.selectbox(
        "Escenario climático / ENSO:",
        options=list(ESCENARIOS_CLIMA.keys()) + ["Ajuste manual (%)"],
        index=0,
        key=f"fhr6d_clima_{slug}",
        help="Aplica un factor de intensificación a las curvas IDF por fenómenos La Niña o proyecciones de cambio climático.",
    )
    if clima_lbl == "Ajuste manual (%)":
        f_clima = s2.slider(
            "Intensificación lluvia (%):",
            min_value=-15,
            max_value=50,
            value=15,
            step=5,
            key=f"fhr6d_fclim_{slug}",
            help="Incremento porcentual aplicado sobre la intensidad IDF base.",
        )
    else:
        f_clima = ESCENARIOS_CLIMA[clima_lbl]
        if perfil_idf.startswith("Personalizado"):
            p24_val = s2.number_input(
                "Lluvia diaria P₂₄h Tr=10 (mm):",
                min_value=30.0,
                max_value=350.0,
                value=105.0,
                step=5.0,
                key=f"fhr6d_p24_{slug}",
                help="Precipitación máxima en 24 horas para Tr = 10 años (desde estación IDEAM / SIATA más cercana).",
            )
        else:
            p24_val = None
            s2.caption(f"ℹ️ {PERFILES_IDF_ANTIOQUIA[perfil_idf]['descripcion']}")
    if clima_lbl == "Ajuste manual (%)":
        p24_val = 105.0 if perfil_idf.startswith("Personalizado") else None

    pct_suds = s3.slider(
        "🔵 Escenario SUDS en área urbana (%):",
        min_value=0,
        max_value=80,
        value=25,
        step=5,
        key=f"fhr6d_suds_{slug}",
        help="Simula reconvertir este porcentaje de la huella urbana con infraestructura Azul/SUDS (jardines de lluvia, pavimentos permeables, parques inundables).",
    )
    pct_rest = s4.slider(
        "🟢 Restauración SbN en área agro/pasto (%):",
        min_value=0,
        max_value=80,
        value=20,
        step=5,
        key=f"fhr6d_rest_{slug}",
        help="Simula restaurar este porcentaje de áreas no boscosas con corredores ribereños, bosque protector y sistemas silvopastoriles (Ley del Árbol).",
    )

    sim = simular_escenarios_hidrologicos(
        res_hr=res_hr,
        perfil_idf=perfil_idf,
        grupo_suelo=grupo_suelo,
        amc=amc,
        factor_clima_pct=float(f_clima),
        p24_tr10_custom_mm=p24_val,
        pct_suds_urbano=float(pct_suds),
        pct_restauracion_bosque=float(pct_rest),
        tr_enfoque=int(tr_enf),
    )

    p = sim["params"]
    tc_a = sim["tc_actual"]
    cn_a = sim["cn_actual"]
    res_e = sim["resumen_enfoque"]

    # KPIs principales
    k1, k2, k3, k4, k5, k6 = st.columns(6)
    k1.metric(
        "⏱️ Tc Natural (Mediana)",
        f"{tc_a['tc_natural_min']:.1f} min",
        f"Lc={p['lc_km']:.2f} km",
        help=f"Mediana de 4 fórmulas: Kirpich ({tc_a['tc_kirpich_min']} min), Témez ({tc_a['tc_temez_min']} min), Giandotti ({tc_a['tc_giandotti_min']} min) y SCS Lag ({tc_a['tc_scs_lag_min']} min).",
    )
    k2.metric(
        "🏙️ Tc Antropizado Real",
        f"{tc_a['tc_antropizado_min']:.1f} min",
        f"{tc_a['delta_tc_pct']:+.1f}% vs natural",
        delta_color="inverse",
        help="Tiempo de concentración efectivo incorporando la aceleración por impermeabilización urbana y conectividad/pendiente de la red vial OSM.",
    )
    k3.metric(
        "🧱 Curva Número (CN)",
        f"{cn_a['cn_efectivo']:.1f}",
        f"C={cn_a['c_racional']:.2f} · S={cn_a['s_retencion_mm']:.0f} mm",
        help="Número de Curva NRCS compuesto según Cob2026, ajustado por pendiente (Huang) y condición de humedad antecedente (AMC).",
    )
    k4.metric(
        f"🌊 Q_max Líquido (Tr={res_e['tr_anos']})",
        f"{res_e['q_actual_m3s']:,.1f} m³/s",
        f"{sim['hidros_actual'][res_e['tr_anos']]['Caudal_Especifico_m3s_km2']:.2f} m³/s·km²",
        help="Caudal máximo líquido de diseño (ensamble SCS-CN + Racional + GIUH Fractal) bajo la condición antropizada actual.",
    )
    k5.metric(
        f"🪨 Q_max Torrencial (Tr={res_e['tr_anos']})",
        f"{res_e['q_torr_actual_m3s']:,.1f} m³/s",
        f"Bulking ×{sim['hidros_actual'][res_e['tr_anos']]['Factor_Bulking']:.2f}",
        help="Caudal pico abultado por carga sólida/detritos cuando el Número de Melton supera 0.22–0.30.",
    )
    k6.metric(
        "🌈 Atenuación Arcoíris",
        f"-{res_e['reduccion_q_pct']:.1f}% Q_max",
        f"+{res_e['ganancia_tc_min']:.1f} min Tc · {res_e['volumen_retenido_m3']:,.0f} m³",
        help="Reducción estimada del caudal pico, ganancia en tiempo de concentración y volumen de escorrentía retenido aplicando el escenario SUDS + SbN configurado.",
    )

    # Interpretación ejecutiva de Fase 6D
    aviso_escala = (
        " <b>Nota de escala:</b> al superar 25 km², el ensamble prioriza <b>SCS–CN (65%) + GIUH Fractal (35%)</b> "
        "y usa el Método Racional solo como referencia ilustrativa."
        if p["area_km2"] > 25.0
        else " Al ser una microcuenca/barrio ≤ 25 km², el ensamble integra <b>SCS–CN (45%) + Racional Modificado (35%) + GIUH Fractal (20%)</b>."
    )
    st.markdown(
        f'<div style="border:1px solid #cbd5e1;border-left:5px solid #0284c7;border-radius:10px;'
        f'padding:10px 14px;background:#f8fafc;margin:6px 0 12px 0;font-size:0.82rem;color:#334155;line-height:1.5;">'
        f'<b>🧠 Diagnóstico Hidrológico ({html.escape(nom_t)}):</b> '
        f'La red antropizada (<b>{p["pct_urbano"]:.1f}%</b> urbano · densidad vial <b>{p["densidad_vial_km_km2"]:.1f} km/km²</b>) '
        f'acorta el tiempo de concentración en <b>{abs(tc_a["delta_tc_pct"]):.1f}%</b> '
        f'(de <b>{tc_a["tc_natural_min"]:.1f} min</b> a <b>{tc_a["tc_antropizado_min"]:.1f} min</b>), '
        f'generando para <b>Tr = {res_e["tr_anos"]} años</b> un pico líquido de <b>{res_e["q_actual_m3s"]:,.1f} m³/s</b> '
        f'(torrencial: <b>{res_e["q_torr_actual_m3s"]:,.1f} m³/s</b>). '
        f'Con el escenario Arcoíris (<b>{pct_suds}% SUDS + {pct_rest}% SbN</b>), el pico baja a '
        f'<b>{res_e["q_interv_m3s"]:,.1f} m³/s</b> (<b>-{res_e["reduccion_q_pct"]:.1f}%</b>), reteniendo '
        f'<b>{res_e["volumen_retenido_m3"]:,.0f} m³</b>.{aviso_escala}</div>',
        unsafe_allow_html=True,
    )

    # Gráficos lado a lado: 1) Hidrograma Q(t) comparativo | 2) Curva Q_max vs Tr
    g1, g2 = st.columns(2)
    with g1:
        ha = sim["hidros_actual"][res_e["tr_anos"]]
        hi = sim["hidros_interv"][res_e["tr_anos"]]
        hn = sim["hidro_natural_enfoque"]

        fig_h = go.Figure()
        if ha["Factor_Bulking"] > 1.01:
            fig_h.add_trace(go.Scatter(
                x=ha["t_min"], y=ha["q_torr_m3s"], name=f"Torrencial/Detritos Actual (×{ha['Factor_Bulking']:.2f})",
                line=dict(color="#dc2626", width=2.2, dash="dot"),
            ))
        fig_h.add_trace(go.Scatter(
            x=ha["t_min"], y=ha["q_m3s"], name="Actual Antropizado (Líquido)",
            line=dict(color="#ea580c", width=3.0), fill="tozeroy", fillcolor="rgba(234,88,12,0.12)",
        ))
        if sim["config"]["tiene_intervencion"]:
            fig_h.add_trace(go.Scatter(
                x=hi["t_min"], y=hi["q_m3s"], name=f"Con Arcoíris ({pct_suds}% SUDS + {pct_rest}% SbN)",
                line=dict(color="#0f766e", width=2.8), fill="tozeroy", fillcolor="rgba(15,118,110,0.14)",
            ))
        if hn is not None:
            fig_h.add_trace(go.Scatter(
                x=hn["t_min"], y=hn["q_m3s"], name="Referencia sin aceleración vial",
                line=dict(color="#64748b", width=1.8, dash="dash"),
            ))
        fig_h.update_layout(
            title=f"Hidrograma Sintético Q(t) — Tr = {res_e['tr_anos']} años (P = {ha['P_bruta_mm']} mm · Pe = {ha['Pe_efectiva_mm']} mm)",
            xaxis_title="Tiempo desde inicio de tormenta (min)",
            yaxis_title="Caudal Q (m³/s)",
            height=360,
            legend=dict(orientation="h", yanchor="bottom", y=-0.32, xanchor="center", x=0.5),
            margin=dict(l=15, r=15, t=42, b=55),
        )
        st.plotly_chart(fig_h, width="stretch")

    with g2:
        df_a = sim["df_escenarios_actual"]
        df_i = sim["df_escenarios_interv"]
        fig_tr = go.Figure()
        fig_tr.add_trace(go.Bar(
            x=[f"Tr {t}" for t in df_a["Tr_anos"]],
            y=df_a["Q_Diseno_Liquido_m3s"],
            name="Q_max Actual Antropizado",
            marker_color="#ea580c",
            text=[f"{v:,.1f}" for v in df_a["Q_Diseno_Liquido_m3s"]],
            textposition="outside",
        ))
        if sim["config"]["tiene_intervencion"]:
            fig_tr.add_trace(go.Bar(
                x=[f"Tr {t}" for t in df_i["Tr_anos"]],
                y=df_i["Q_Diseno_Liquido_m3s"],
                name="Q_max Con Portafolio Arcoíris",
                marker_color="#0f766e",
                text=[f"{v:,.1f}" for v in df_i["Q_Diseno_Liquido_m3s"]],
                textposition="outside",
            ))
        if float(df_a["Factor_Bulking"].max()) > 1.01:
            fig_tr.add_trace(go.Scatter(
                x=[f"Tr {t}" for t in df_a["Tr_anos"]],
                y=df_a["Q_Torrencial_Detritos_m3s"],
                name="Q_max Torrencial (Detritos)",
                mode="lines+markers",
                line=dict(color="#b91c1c", width=2.2, dash="dot"),
            ))
        fig_tr.update_layout(
            title="Caudales Máximos por Periodo de Retorno (Tr = 2 a 100 años)",
            xaxis_title="Periodo de Retorno",
            yaxis_title="Caudal Pico Q_max (m³/s)",
            barmode="group",
            height=360,
            legend=dict(orientation="h", yanchor="bottom", y=-0.30, xanchor="center", x=0.5),
            margin=dict(l=15, r=15, t=42, b=55),
        )
        st.plotly_chart(fig_tr, width="stretch")

    with st.expander("📋 Ver tabla completa de escenarios (SCS-CN · Racional · GIUH Fractal · Bulking) y exportar Excel", expanded=False):
        st.dataframe(sim["df_escenarios_actual"], width="stretch", hide_index=True)
        e1, e2 = st.columns(2)
        e1.download_button(
            "📊 Descargar Modelación Q_max y Tc (.xlsx)",
            data=exportar_runoff_excel_bytes(sim),
            file_name=f"Modelacion_Qmax_Tc_{slug}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            type="primary",
            key=f"fhr6d_dl_xlsx_{slug}",
            width="stretch",
            help="Exporta a Excel los escenarios Tr=2..100 años (actual y con Arcoíris) junto con el desglose completo de Tc y CN.",
        )
        e2.download_button(
            "📄 Descargar Tabla Escenarios (.csv)",
            data=sim["df_escenarios_actual"].to_csv(index=False).encode("utf-8"),
            file_name=f"Modelacion_Qmax_Tc_{slug}.csv",
            mime="text/csv",
            key=f"fhr6d_dl_csv_{slug}",
            width="stretch",
            help="Exporta la tabla de caudales máximos y volúmenes de escorrentía en formato CSV UTF-8.",
        )

    return sim


if __name__ == "__main__":
    print("Ejecutando autodiagnóstico de fractal_hydro_runoff.py (Fase 6D)...")
    res_mock_honda = {
        "nombre_territorio": "Q. La Honda (2308-01-04-24)",
        "ancho_km": 4.8,
        "alto_km": 7.6,
        "pct_bosque": 41.1,
        "pct_urbano": 4.9,
        "fractal": {"dimension_fractal_2d": 1.224, "orden_strahler_max": 4, "relacion_bifurcacion_rb": 4.30, "sinuosidad_media": 1.18},
        "torrencialidad": {"indice_torrencialidad_tmf": 52.1, "numero_melton": 0.129},
        "hidro": {"stats_dem": {
            "area_km2": 23.86, "relieve_m": 625.0, "pendiente_media_pct": 42.7, "pendiente_p90_pct": 62.2,
            "pct_area_inundacion_twi": 6.8, "pct_area_torrencial_spi": 1.5,
            "orden_strahler_d8": 4, "rb_horton_d8": 4.30, "longitud_red_d8_km": 61.0,
        }},
        "calles": {"stats_calles": {"n_tramos": 42, "longitud_vial_km": 18.5, "pendiente_vial_media_pct": 11.4, "n_tramos_torrenciales": 8}},
    }
    sim1 = simular_escenarios_hidrologicos(
        res_mock_honda,
        perfil_idf="Oriente Antioqueño / Altiplano (Rionegro–Guarne)",
        pct_suds_urbano=30.0,
        pct_restauracion_bosque=25.0,
        tr_enfoque=25,
    )
    print(f"  [Q. La Honda 23.86 km²] Tc_nat={sim1['tc_actual']['tc_natural_min']} min -> Tc_antrop={sim1['tc_actual']['tc_antropizado_min']} min | CN={sim1['cn_actual']['cn_efectivo']}")
    print(f"  [Q. La Honda Tr=25]     Q_act={sim1['resumen_enfoque']['q_actual_m3s']} m³/s -> Q_arcoiris={sim1['resumen_enfoque']['q_interv_m3s']} m³/s (-{sim1['resumen_enfoque']['reduccion_q_pct']}%)")
    assert sim1["tc_actual"]["tc_antropizado_min"] <= sim1["tc_actual"]["tc_natural_min"]
    assert sim1["resumen_enfoque"]["q_interv_m3s"] < sim1["resumen_enfoque"]["q_actual_m3s"]

    # Test 2: Steep urban creek with Melton >= 0.30 (triggers Bulking Factor!)
    res_mock_urb = {
        "nombre_territorio": "Q. La Iguaná Alta (Test)",
        "ancho_km": 2.9, "alto_km": 3.2, "pct_bosque": 22.0, "pct_urbano": 52.0,
        "fractal": {"dimension_fractal_2d": 1.46, "orden_strahler_max": 4, "relacion_bifurcacion_rb": 4.1, "sinuosidad_media": 1.12},
        "torrencialidad": {"indice_torrencialidad_tmf": 78.0, "numero_melton": 0.38},
        "hidro": {"stats_dem": {
            "area_km2": 6.4, "relieve_m": 960.0, "pendiente_media_pct": 34.0, "pendiente_p90_pct": 55.0,
            "pct_area_inundacion_twi": 5.1, "pct_area_torrencial_spi": 6.4, "orden_strahler_d8": 4, "longitud_red_d8_km": 19.5,
        }},
        "calles": {"stats_calles": {"n_tramos": 240, "longitud_vial_km": 68.0, "pendiente_vial_media_pct": 14.5, "n_tramos_torrenciales": 45}},
    }
    sim2 = simular_escenarios_hidrologicos(res_mock_urb, pct_suds_urbano=40.0, pct_restauracion_bosque=30.0, tr_enfoque=50)
    print(f"  [Quebrada Urbana 6.4 km²] Tc_nat={sim2['tc_actual']['tc_natural_min']} -> Tc_antrop={sim2['tc_actual']['tc_antropizado_min']} min ({sim2['tc_actual']['delta_tc_pct']}%)")
    print(f"  [Quebrada Urbana Tr=50]   Q_liq={sim2['resumen_enfoque']['q_actual_m3s']} m³/s | Q_torr={sim2['resumen_enfoque']['q_torr_actual_m3s']} m³/s | Red Arcoíris=-{sim2['resumen_enfoque']['reduccion_q_pct']}%")
    assert sim2["resumen_enfoque"]["q_torr_actual_m3s"] > sim2["resumen_enfoque"]["q_actual_m3s"] * 1.25
    xlsx_b = exportar_runoff_excel_bytes(sim2)
    assert len(xlsx_b) > 4000
    print(f"  [Export Excel] OK ({len(xlsx_b):,} bytes)")
    print("Autodiagnóstico Fase 6D completado con éxito.")