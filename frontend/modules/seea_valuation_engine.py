# frontend/modules/seea_valuation_engine.py
"""
Fase 3 — Motor Biofísico Contrafactual (E0–E3) y Valoración Plural de Servicios
Ecosistémicos (SEEA-EA / InVEST / IPBES / TNFD-LEAP) para SIHCLI-POTER.

Referentes científicos y metodológicos:
- UN SEEA-EA (2021): Cuentas de Flujos Físicos (Cuenta 3), Valoración Monetaria
  (Cuenta 4) y Valor Presente del Activo Ecosistémico / VAN (Cuenta 5).
- InVEST / Natural Capital Project (Sharp et al.):
  * Retención de Sedimentos (RUSLE + SDR dependiente de cobertura, pendiente y salud).
  * Regulación Hídrica (intercepción del dosel Aston 1979 / Gash 1979 + recarga base).
  * Almacenamiento y Secuestro de Carbono (IPCC 2006; Álvarez et al. 2012; Chave et al. 2014).
  * Enfriamiento Urbano y Retención Pluvial (InVEST Urban Cooling / SCS-CN) para barrios/comunas.
- IPBES (2022) & TNFD-LEAP (2023): Valoración plural en 3 bandas transparentes
  (Conservador / Central / Social-Climático) + indicadores no monetarios obligatorios.
- Rennert et al. (2022, Nature): Referente de Costo Social del Carbono (SCC).

Calibrado para rangos biofísicos y económicos reales de cuencas andinas y Fondos de Agua
(Antioquia / Colombia): exportación de sedimentos ~1-3 t/ha/año en bosque y ~15-30 t/ha/año
en pastos de ladera; valoración central del orden de USD 600–1,900/ha/año y BCR 1.5x–4.0x.

Diseñado sin dependencias de Streamlit para permitir ejecución CLI, pruebas
determinísticas y consumo directo desde el tablero ejecutivo (Fase 4).
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional


# ==============================================================================
# 1. PARÁMETROS BIOFÍSICOS DE REFERENCIA (COLOMBIA / ANDES TROPICALES)
# ==============================================================================
# Stocks totales de carbono (biomasa aérea + subterránea + hojarasca + COS 30cm)
# en tCO2e/ha y tasas de captura neta (tCO2e/ha/año) por Zona de Vida Holdridge
# Referentes: IDEAM / Álvarez et al. (2012) / Chave et al. (2014) / IPCC (2006)
CARBONO_ZONA_VIDA: Dict[str, Dict[str, float]] = {
    "bh-MB": {"stock_bosque_tco2_ha": 520.0, "captura_sano_tco2_ha_yr": 8.5, "captura_rest_tco2_ha_yr": 13.5},
    "bmh-MB": {"stock_bosque_tco2_ha": 580.0, "captura_sano_tco2_ha_yr": 9.2, "captura_rest_tco2_ha_yr": 14.5},
    "bh-PM": {"stock_bosque_tco2_ha": 490.0, "captura_sano_tco2_ha_yr": 9.8, "captura_rest_tco2_ha_yr": 15.5},
    "bmh-PM": {"stock_bosque_tco2_ha": 540.0, "captura_sano_tco2_ha_yr": 10.5, "captura_rest_tco2_ha_yr": 16.0},
    "bp-PM": {"stock_bosque_tco2_ha": 610.0, "captura_sano_tco2_ha_yr": 9.0, "captura_rest_tco2_ha_yr": 14.0},
    "bh-T": {"stock_bosque_tco2_ha": 640.0, "captura_sano_tco2_ha_yr": 11.0, "captura_rest_tco2_ha_yr": 17.0},
    "bs-T": {"stock_bosque_tco2_ha": 310.0, "captura_sano_tco2_ha_yr": 6.0, "captura_rest_tco2_ha_yr": 10.5},
    "bmh-M": {"stock_bosque_tco2_ha": 440.0, "captura_sano_tco2_ha_yr": 6.5, "captura_rest_tco2_ha_yr": 10.0},
    "default": {"stock_bosque_tco2_ha": 510.0, "captura_sano_tco2_ha_yr": 8.8, "captura_rest_tco2_ha_yr": 14.0},
}

# Stock de referencia para usos no naturales (tCO2e/ha, principalmente COS + biomasa baja)
STOCK_CARBONO_OTROS: Dict[str, float] = {
    "agricola": 135.0,
    "pastos": 95.0,
    "degradado": 45.0,
    "urbano": 25.0,
}

# Parámetros hidrológicos y erosivos por macro-cobertura
PARAMS_COBERTURA: Dict[str, Dict[str, float]] = {
    "natural": {"C_rusle": 0.008, "coef_inf": 0.34, "frac_intercep": 0.22, "cn_scs": 55.0},
    "agricola": {"C_rusle": 0.140, "coef_inf": 0.18, "frac_intercep": 0.10, "cn_scs": 74.0},
    "pastos": {"C_rusle": 0.095, "coef_inf": 0.14, "frac_intercep": 0.06, "cn_scs": 79.0},
    "degradado": {"C_rusle": 0.420, "coef_inf": 0.05, "frac_intercep": 0.02, "cn_scs": 88.0},
    "urbano": {"C_rusle": 0.040, "coef_inf": 0.03, "frac_intercep": 0.01, "cn_scs": 93.0},
}

# Tarifas unitarias plurales (USD) en 3 bandas auditables (Fondos de Agua / SEEA-EA / IPBES)
TARIFAS_BANDAS_DEFAULT: Dict[str, Dict[str, float]] = {
    "conservador": {
        "agua_regulada_usd_m3": 0.03,            # Valor sombra conservador agua regulada en cuenca
        "sedimento_evitado_usd_ton": 3.50,       # Ahorro directo coagulantes PTAP + dragado básico
        "carbono_usd_tco2": 10.0,                # Mercado voluntario conservador
        "enfriamiento_urbano_usd_ha_yr": 380.0,  # Ahorro energético directo AC/ventilación
        "escorrentia_urbana_usd_m3": 0.30,       # Daño evitado drenaje pluvial / SUDS
        "conectividad_prima_usd_eca_ha_yr": 0.0, # En banda conservadora, solo flujo físico directo
    },
    "central": {
        "agua_regulada_usd_m3": 0.07,            # Costo de reposición regulación estacional / estiaje
        "sedimento_evitado_usd_ton": 7.50,       # PTAP (alumbre/cloro/lodos) + vida útil embalse
        "carbono_usd_tco2": 25.0,                # Mercado de alta integridad / precio sombra
        "enfriamiento_urbano_usd_ha_yr": 850.0,  # Ahorro energético + confort térmico urbano
        "escorrentia_urbana_usd_m3": 0.70,       # Costo de reposición retención pluvial urbana
        "conectividad_prima_usd_eca_ha_yr": 35.0,# Prima de resiliencia funcional sobre ECA (ha)
    },
    "social_climatico": {
        "agua_regulada_usd_m3": 0.14,            # Valor económico total seguridad hídrica en estiaje
        "sedimento_evitado_usd_ton": 14.00,      # PTAP + embalse + daño evitado avenidas/deslizamientos
        "carbono_usd_tco2": 100.0,               # Costo Social del Carbono (rango Rennert et al. 2022)
        "enfriamiento_urbano_usd_ha_yr": 1650.0, # Energía + salud pública (estrés térmico)
        "escorrentia_urbana_usd_m3": 1.35,       # Daño evitado por inundaciones urbanas
        "conectividad_prima_usd_eca_ha_yr": 75.0,# Seguro ecológico / persistencia de biodiversidad
    },
}

COSTOS_INTERVENCION_DEFAULT: Dict[str, float] = {
    "capex_restauracion_activa_usd_ha": 2500.0,   # Siembra nativa + aislamiento + mantenimiento inicial
    "capex_mejora_salud_usd_ha": 650.0,           # Enriquecimiento, cercamiento y control de tensionantes
    "opex_conservacion_usd_ha_yr": 120.0,         # PSA / monitoreo / guardabosques anual
}


# ==============================================================================
# 2. ADAPTADOR DEFENSIVO DESDE FASE 1 (UEA) Y FASE 2 (SEEA_CONDITION_ENGINE)
# ==============================================================================
def _buscar_zona_vida(zona_vida_str: str) -> Dict[str, float]:
    zv = str(zona_vida_str or "").strip()
    if zv in CARBONO_ZONA_VIDA:
        return CARBONO_ZONA_VIDA[zv]
    zv_low = zv.lower()
    for clave, vals in CARBONO_ZONA_VIDA.items():
        if clave != "default" and clave.lower() in zv_low:
            return vals
    if "montano bajo" in zv_low and "muy" in zv_low:
        return CARBONO_ZONA_VIDA["bmh-MB"]
    if "montano bajo" in zv_low:
        return CARBONO_ZONA_VIDA["bh-MB"]
    if "premontano" in zv_low and "muy" in zv_low:
        return CARBONO_ZONA_VIDA["bmh-PM"]
    if "premontano" in zv_low:
        return CARBONO_ZONA_VIDA["bh-PM"]
    if "seco" in zv_low:
        return CARBONO_ZONA_VIDA["bs-T"]
    if "tropical" in zv_low:
        return CARBONO_ZONA_VIDA["bh-T"]
    return CARBONO_ZONA_VIDA["default"]


def extraer_insumos_desde_fase2(
    diagnostico_fase2: Dict[str, Any],
    uea_ctx: Optional[Dict[str, Any]] = None,
    precip_anual_mm: float = 2200.0,
    pendiente_media_pct: float = 18.0,
    zona_vida: str = "bh-MB",
    poblacion_beneficiaria: Optional[float] = None,
) -> Dict[str, Any]:
    """
    Normaliza las salidas de `seea_condition_engine.py` (soportando tanto la salida
    completa de `ejecutar_diagnostico_seea_desde_raster` como diccionarios individuales
    `ext_res` / `conn_res` / `salud_res`) en un perfil biofísico uniforme para E0–E3.
    """
    ext = (
        diagnostico_fase2.get("extension")
        or diagnostico_fase2.get("ext_res")
        or diagnostico_fase2.get("cuenta_extension")
        or {}
    )
    conn = (
        diagnostico_fase2.get("conectividad_funcional")
        or diagnostico_fase2.get("conectividad")
        or diagnostico_fase2.get("conn_res")
        or {}
    )
    salud = (
        diagnostico_fase2.get("cuenta_condicion_salud")
        or diagnostico_fase2.get("salud")
        or diagnostico_fase2.get("salud_res")
        or diagnostico_fase2.get("cuenta_condicion")
        or {}
    )

    area_uea_ha = float(
        ext.get("area_uea_ha")
        or ext.get("area_total_ha")
        or (uea_ctx or {}).get("area_ha")
        or 0.0
    )

    grupos_ha = ext.get("resumen_grupos_ha") or {}
    area_natural_ha = float(
        grupos_ha.get("natural")
        if "natural" in grupos_ha
        else ext.get("area_natural_uea_ha")
        or ext.get("area_natural_ha")
        or (area_uea_ha * float(ext.get("pct_natural_uea", ext.get("pct_natural", 0.0))) / 100.0)
    )
    area_urbano_ha = float(
        grupos_ha.get("urbano")
        if "urbano" in grupos_ha
        else ext.get("area_urbana_uea_ha")
        or (area_uea_ha * float(ext.get("pct_urbano_uea", ext.get("pct_urbano", 0.0))) / 100.0)
    )

    area_restante = max(0.0, area_uea_ha - area_natural_ha - area_urbano_ha)
    if "pastos" in grupos_ha or "agricola" in grupos_ha or "degradado" in grupos_ha:
        area_pastos_ha = float(grupos_ha.get("pastos", 0.0))
        area_agricola_ha = float(grupos_ha.get("agricola", 0.0))
        area_degradado_ha = float(grupos_ha.get("degradado", 0.0))
    else:
        area_pastos_ha = area_restante * 0.55
        area_agricola_ha = area_restante * 0.30
        area_degradado_ha = area_restante * 0.15

    suma_ha = area_natural_ha + area_urbano_ha + area_pastos_ha + area_agricola_ha + area_degradado_ha
    if suma_ha > 0 and area_uea_ha > 0 and abs(suma_ha - area_uea_ha) > 0.05:
        esc = area_uea_ha / suma_ha
        area_natural_ha *= esc
        area_urbano_ha *= esc
        area_pastos_ha *= esc
        area_agricola_ha *= esc
        area_degradado_ha *= esc

    area_restaurable_ha = float(
        ext.get("area_restaurable_ha")
        if ext.get("area_restaurable_ha") is not None
        else (area_pastos_ha + area_degradado_ha)
    )

    pct_urb = (area_urbano_ha / area_uea_ha * 100.0) if area_uea_ha > 0 else 0.0
    reg_raw = diagnostico_fase2.get("regimen")
    reg_str = reg_raw.get("regimen") if isinstance(reg_raw, dict) else reg_raw
    regimen = str(
        reg_str
        or salud.get("regimen_calibracion")
        or salud.get("regimen")
        or (uea_ctx or {}).get("regimen_sugerido")
        or ("urbano" if pct_urb >= 45.0 else "periurbano" if pct_urb >= 15.0 else "rural")
    ).lower()

    i_salud_0_100 = float(salud.get("indice_salud_0_100", 60.0))

    eca_actual_ha = float(conn.get("ECA_ha", area_natural_ha * 0.65))
    pc_actual = float(conn.get("PC", 0.0))

    perdida_uea = conn.get("impacto_perdida_uea") or conn.get("perdida_uea") or {}
    if not (isinstance(perdida_uea, dict) and perdida_uea.get("perdida_ECA_ha") is not None):
        for _v_c in conn.values():
            if isinstance(_v_c, dict) and _v_c.get("perdida_ECA_ha") is not None:
                perdida_uea = _v_c
                break
    if isinstance(perdida_uea, dict) and perdida_uea.get("perdida_ECA_ha") is not None:
        perdida_eca_e1_ha = float(perdida_uea["perdida_ECA_ha"])
        dpc_uea_total = float(perdida_uea.get("dPC_uea_total_pct", 0.0))
        dpc_uea_connector = float(perdida_uea.get("dPC_uea_connector_pct", 0.0))
    else:
        perdida_eca_e1_ha = min(eca_actual_ha, area_natural_ha * 0.90)
        dpc_uea_total = 100.0 if eca_actual_ha > 0 else 0.0
        dpc_uea_connector = 0.0

    fractal_info = diagnostico_fase2.get("fractales_postgis") or diagnostico_fase2.get("metricas_fractales_uea") or {}
    lai_empirico = fractal_info.get("lai_promedio") if isinstance(fractal_info, dict) else None

    return {
        "nombre_uea": str((uea_ctx or {}).get("nombre") or diagnostico_fase2.get("nombre_uea") or "UEA"),
        "nivel_escala": str((uea_ctx or {}).get("nivel_escala") or diagnostico_fase2.get("nivel_escala") or ""),
        "regimen": regimen,
        "zona_vida": str(zona_vida or "bh-MB"),
        "area_uea_ha": round(area_uea_ha, 3),
        "areas_ha": {
            "natural": round(area_natural_ha, 3),
            "agricola": round(area_agricola_ha, 3),
            "pastos": round(area_pastos_ha, 3),
            "degradado": round(area_degradado_ha, 3),
            "urbano": round(area_urbano_ha, 3),
        },
        "area_restaurable_ha": round(max(0.0, area_restaurable_ha), 3),
        "indice_salud_0_100": round(i_salud_0_100, 1),
        "ECA_actual_ha": round(eca_actual_ha, 3),
        "PC_actual": round(pc_actual, 6),
        "perdida_ECA_E1_ha": round(perdida_eca_e1_ha, 3),
        "dPC_uea_total_pct": round(dpc_uea_total, 2),
        "dPC_uea_connector_pct": round(dpc_uea_connector, 2),
        "precip_anual_mm": float(max(300.0, precip_anual_mm)),
        "pendiente_media_pct": float(max(0.5, min(70.0, pendiente_media_pct))),
        "lai_empirico": float(lai_empirico) if lai_empirico is not None else None,
        "poblacion_beneficiaria": float(poblacion_beneficiaria) if poblacion_beneficiaria is not None else None,
    }


# ==============================================================================
# 3. MODELO BIOFÍSICO INTEGRADO POR ESCENARIO (AGUA, SEDIMENTOS, CARBONO, CLIMA)
# ==============================================================================
def _calcular_ls_rusle(pendiente_pct: float, longitud_ladera_m: float = 35.0) -> float:
    """Factor topográfico LS de RUSLE (McCool et al. / Renard et al.), acotado para ladera media."""
    theta = math.atan(max(0.005, float(pendiente_pct) / 100.0))
    sin_t = math.sin(theta)
    if pendiente_pct < 9.0:
        s_fac = 10.8 * sin_t + 0.03
    else:
        s_fac = 16.8 * sin_t - 0.50
    m_exp = 0.5 if pendiente_pct >= 5.0 else 0.3
    l_fac = (float(longitud_ladera_m) / 22.13) ** m_exp
    return max(0.15, min(12.0, l_fac * max(0.1, s_fac)))


def _calcular_escorrentia_scs_mm(ppt_evento_mm: float, cn: float) -> float:
    """Escorrentía directa (mm) por método SCS-Curve Number ante aguacero extremo."""
    cn_c = max(30.0, min(98.0, float(cn)))
    s_mm = (25400.0 / cn_c) - 254.0
    ia_mm = 0.2 * s_mm
    if ppt_evento_mm <= ia_mm:
        return 0.0
    return ((ppt_evento_mm - ia_mm) ** 2) / (ppt_evento_mm - ia_mm + s_mm)


def simular_estado_biofisico(
    areas_ha: Dict[str, float],
    indice_salud_0_100: float,
    eca_ha: float,
    regimen: str,
    precip_anual_mm: float,
    pendiente_media_pct: float,
    zona_vida: str,
    lai_empirico: Optional[float] = None,
    area_restaurada_nueva_ha: float = 0.0,
    factor_k_suelo: float = 0.028,
) -> Dict[str, Any]:
    """
    Calcula las cuentas físicas (SEEA-EA Cuenta 3) de un escenario dado:
      1. Regulación hídrica anual (intercepción dosel + recarga de flujo base, m³/año).
      2. Erosión y retención de sedimentos (RUSLE + SDR, ton/año).
      3. Stock y flujo anual de carbono (tCO2e y tCO2e/año).
      4. Enfriamiento urbano y retención de tormenta extrema (para régimen urbano/periurbano).
    """
    area_tot = sum(max(0.0, float(v)) for v in areas_ha.values())
    if area_tot <= 0:
        return {
            "area_total_ha": 0.0,
            "area_natural_ha": 0.0,
            "indice_salud_0_100": 0.0,
            "ECA_ha": 0.0,
            "agua_regulada_m3_yr": 0.0,
            "agua_interceptada_dosel_m3_yr": 0.0,
            "recarga_flujo_base_m3_yr": 0.0,
            "sedimento_exportado_ton_yr": 0.0,
            "sedimento_retenido_ton_yr": 0.0,
            "carbono_stock_tco2": 0.0,
            "carbono_captura_tco2_yr": 0.0,
            "escorrentia_tormenta_m3": 0.0,
            "enfriamiento_urbano_delta_c": 0.0,
            "area_verde_enfriamiento_ha": 0.0,
        }

    h_frac = max(0.0, min(1.0, float(indice_salud_0_100) / 100.0))
    f_salud_hidro = 0.52 + 0.56 * h_frac
    f_salud_carb = 0.55 + 0.50 * h_frac
    f_salud_erosion = 1.0 + 2.2 * ((1.0 - h_frac) ** 1.4)

    f_lai = 1.0
    if lai_empirico is not None and lai_empirico > 0:
        f_lai = max(0.75, min(1.25, float(lai_empirico) / 4.5))

    # --- 1. REGULACIÓN HÍDRICA (m³/año) ---
    vol_lluvia_ha_m3 = float(precip_anual_mm) * 10.0
    intercep_m3 = 0.0
    recarga_m3 = 0.0
    cn_ponderado = 0.0

    for cob, ha in areas_ha.items():
        ha_v = max(0.0, float(ha))
        p_c = PARAMS_COBERTURA.get(cob, PARAMS_COBERTURA["pastos"])
        if cob == "natural":
            frac_i = min(0.35, p_c["frac_intercep"] * f_salud_hidro * f_lai)
            coef_inf = min(0.48, p_c["coef_inf"] * f_salud_hidro)
            cn_c = max(48.0, p_c["cn_scs"] + (1.0 - h_frac) * 12.0)
        else:
            frac_i = p_c["frac_intercep"]
            coef_inf = p_c["coef_inf"]
            cn_c = p_c["cn_scs"]

        intercep_m3 += ha_v * vol_lluvia_ha_m3 * frac_i
        lluvia_neta_m3 = ha_v * vol_lluvia_ha_m3 * (1.0 - frac_i)
        recarga_m3 += lluvia_neta_m3 * coef_inf
        cn_ponderado += (ha_v / area_tot) * cn_c

    agua_regulada_m3 = intercep_m3 + recarga_m3

    ppt_tormenta_mm = 75.0
    q_esc_mm = _calcular_escorrentia_scs_mm(ppt_tormenta_mm, cn_ponderado)
    escorrentia_tormenta_m3 = q_esc_mm * area_tot * 10.0

    # --- 2. SEDIMENTOS: RUSLE + SDR (ton/año) ---
    # Erosividad R (MJ·mm / (ha·h·año)) escalada a rangos andinos observados
    r_factor = max(1400.0, 0.085 * (float(precip_anual_mm) ** 1.35))
    ls_factor = _calcular_ls_rusle(pendiente_media_pct)
    sdr_base = max(0.08, min(0.45, 0.34 * ((max(1.0, area_tot) / 100.0) ** -0.11)))

    # Referencia de suelo desnudo (C = 0.45) para medir el servicio real de retención
    erosion_potencial_desnudo_ton = area_tot * r_factor * factor_k_suelo * ls_factor * 0.45 * sdr_base

    sed_exportado_ton = 0.0
    for cob, ha in areas_ha.items():
        ha_v = max(0.0, float(ha))
        p_c = PARAMS_COBERTURA.get(cob, PARAMS_COBERTURA["pastos"])
        c_eff = p_c["C_rusle"] * f_salud_erosion if cob == "natural" else p_c["C_rusle"]
        sdr_c = sdr_base * (0.72 if cob == "natural" else 1.0)
        sed_exportado_ton += ha_v * r_factor * factor_k_suelo * ls_factor * c_eff * sdr_c

    sed_retenido_ton = max(0.0, erosion_potencial_desnudo_ton - sed_exportado_ton)

    # --- 3. CARBONO (STOCK tCO2e Y CAPTURA ANUAL tCO2e/año) ---
    zv_cfg = _buscar_zona_vida(zona_vida)
    ha_nat = max(0.0, float(areas_ha.get("natural", 0.0)))
    ha_nat_previo = max(0.0, ha_nat - max(0.0, float(area_restaurada_nueva_ha)))
    ha_rest_nueva = min(ha_nat, max(0.0, float(area_restaurada_nueva_ha)))

    stock_nat = (ha_nat_previo * zv_cfg["stock_bosque_tco2_ha"] * f_salud_carb) + (
        ha_rest_nueva * zv_cfg["stock_bosque_tco2_ha"] * 0.35
    )
    stock_otros = sum(
        max(0.0, float(areas_ha.get(k, 0.0))) * v for k, v in STOCK_CARBONO_OTROS.items()
    )
    carbono_stock_tco2 = stock_nat + stock_otros

    captura_anual_tco2 = (
        ha_nat_previo * zv_cfg["captura_sano_tco2_ha_yr"] * (0.45 + 0.55 * h_frac)
        + ha_rest_nueva * zv_cfg["captura_rest_tco2_ha_yr"]
    )

    # --- 4. ENFRIAMIENTO URBANO (InVEST Urban Cooling proxy para barrios/comunas/periurbano) ---
    frac_nat = ha_nat / area_tot
    frac_urb = max(0.0, float(areas_ha.get("urbano", 0.0))) / area_tot
    if regimen == "urbano":
        enfriamiento_c = min(4.8, (frac_nat * 5.8) * (0.65 + 0.35 * h_frac) * f_lai)
        area_verde_enfr_ha = ha_nat
    elif regimen == "periurbano":
        # En municipios periurbanos solo la interfaz verde-urbana genera enfriamiento urbano
        enfriamiento_c = min(3.8, (frac_nat * 4.5) * (0.65 + 0.35 * h_frac) * f_lai * min(1.0, max(0.25, frac_urb * 1.4)))
        area_verde_enfr_ha = ha_nat * min(0.55, max(0.15, frac_urb))
    else:
        enfriamiento_c = 0.0
        area_verde_enfr_ha = 0.0

    return {
        "area_total_ha": round(area_tot, 3),
        "fraccion_urbana": round(frac_urb, 4),
        "area_natural_ha": round(ha_nat, 3),
        "indice_salud_0_100": round(float(indice_salud_0_100), 1),
        "ECA_ha": round(max(0.0, float(eca_ha)), 3),
        "agua_regulada_m3_yr": round(agua_regulada_m3, 1),
        "agua_interceptada_dosel_m3_yr": round(intercep_m3, 1),
        "recarga_flujo_base_m3_yr": round(recarga_m3, 1),
        "sedimento_exportado_ton_yr": round(sed_exportado_ton, 2),
        "sedimento_retenido_ton_yr": round(sed_retenido_ton, 2),
        "carbono_stock_tco2": round(carbono_stock_tco2, 1),
        "carbono_captura_tco2_yr": round(captura_anual_tco2, 2),
        "escorrentia_tormenta_m3": round(escorrentia_tormenta_m3, 1),
        "enfriamiento_urbano_delta_c": round(enfriamiento_c, 2),
        "area_verde_enfriamiento_ha": round(area_verde_enfr_ha, 3),
    }


# ==============================================================================
# 4. VALORACIÓN ECONÓMICA PLURAL (CUENTAS 4 Y 5 SEEA-EA: FLUJOS + VAN)
# ==============================================================================
def _factor_anualidad_van(tasa_descuento: float, horizonte_anios: int) -> float:
    r = max(0.0, float(tasa_descuento))
    n = max(1, int(horizonte_anios))
    if r == 0.0:
        return float(n)
    return (1.0 - ((1.0 + r) ** (-n))) / r


def valorar_escenario_banda(
    biofisico: Dict[str, Any],
    regimen: str,
    tarifas: Dict[str, float],
    horizonte_anios: int = 20,
    tasa_descuento: float = 0.04,
) -> Dict[str, float]:
    """Calcula el valor anual por servicio (USD/año) y el VAN del activo (USD) en una banda."""
    v_agua = biofisico["agua_regulada_m3_yr"] * tarifas["agua_regulada_usd_m3"]
    v_sed = biofisico["sedimento_retenido_ton_yr"] * tarifas["sedimento_evitado_usd_ton"]
    v_carb_flujo = biofisico["carbono_captura_tco2_yr"] * tarifas["carbono_usd_tco2"]
    v_conect = biofisico["ECA_ha"] * tarifas["conectividad_prima_usd_eca_ha_yr"]

    if regimen in ("urbano", "periurbano"):
        v_enfr = biofisico["area_verde_enfriamiento_ha"] * tarifas["enfriamiento_urbano_usd_ha_yr"]
        esc_gris_m3 = _calcular_escorrentia_scs_mm(75.0, 93.0) * biofisico["area_total_ha"] * 10.0
        vol_pluvial_ret_yr = max(0.0, esc_gris_m3 - biofisico["escorrentia_tormenta_m3"]) * 6.0
        # En régimen periurbano pondera retención pluvial por la huella urbana real (evita doble conteo rural)
        peso_pluvial_urb = 1.0 if regimen == "urbano" else min(0.50, max(0.10, float(biofisico.get("fraccion_urbana", 0.25))))
        v_pluvial = vol_pluvial_ret_yr * tarifas["escorrentia_urbana_usd_m3"] * peso_pluvial_urb
    else:
        v_enfr = 0.0
        v_pluvial = 0.0

    flujo_anual_total = v_agua + v_sed + v_carb_flujo + v_enfr + v_pluvial + v_conect
    van_activo = flujo_anual_total * _factor_anualidad_van(tasa_descuento, horizonte_anios)
    valor_stock_carbono = biofisico["carbono_stock_tco2"] * tarifas["carbono_usd_tco2"]

    return {
        "regulacion_hidrica_usd_yr": round(v_agua, 2),
        "retencion_sedimentos_usd_yr": round(v_sed, 2),
        "captura_carbono_usd_yr": round(v_carb_flujo, 2),
        "enfriamiento_urbano_usd_yr": round(v_enfr, 2),
        "control_escorrentia_urbana_usd_yr": round(v_pluvial, 2),
        "conectividad_funcional_usd_yr": round(v_conect, 2),
        "flujo_anual_total_usd_yr": round(flujo_anual_total, 2),
        "van_activo_usd": round(van_activo, 2),
        "valor_stock_carbono_usd": round(valor_stock_carbono, 2),
    }


# ==============================================================================
# 5. ORQUESTADOR CONTRAFACTUAL E0–E3 (CON ANÁLISIS COSTO-BENEFICIO Y ROI)
# ==============================================================================
def ejecutar_valoracion_contrafactual_seea(
    insumos: Dict[str, Any],
    pct_perdida_e1: float = 100.0,
    mejora_salud_e2_pts: float = 20.0,
    pct_restauracion_e3: float = 50.0,
    horizonte_anios: int = 20,
    tasa_descuento: float = 0.04,
    tarifas_personalizadas: Optional[Dict[str, Dict[str, float]]] = None,
    costos_intervencion: Optional[Dict[str, float]] = None,
) -> Dict[str, Any]:
    """
    Ejecuta la evaluación completa de los 4 escenarios SEEA-EA (E0, E1, E2, E3):
      - E0: Estado Actual (Línea Base).
      - E1: Contrafactual de Pérdida / Degradación (mide el daño evitado por conservar).
      - E2: Mejora de Salud sin aumentar área (mide el dividendo de calidad ecológica).
      - E3: Expansión + Conectividad (restauración de áreas degradadas/pastos + mejora de salud).
    """
    tarifas_all = tarifas_personalizadas or TARIFAS_BANDAS_DEFAULT
    costos = {**COSTOS_INTERVENCION_DEFAULT, **(costos_intervencion or {})}

    regimen = insumos["regimen"]
    areas_0 = dict(insumos["areas_ha"])
    ha_nat_0 = areas_0["natural"]
    salud_0 = float(insumos["indice_salud_0_100"])
    eca_0 = float(insumos["ECA_actual_ha"])
    ppt = float(insumos["precip_anual_mm"])
    pend = float(insumos["pendiente_media_pct"])
    zv = insumos["zona_vida"]
    lai_emp = insumos.get("lai_empirico")

    # E0 — Línea base actual
    bio_e0 = simular_estado_biofisico(
        areas_ha=areas_0,
        indice_salud_0_100=salud_0,
        eca_ha=eca_0,
        regimen=regimen,
        precip_anual_mm=ppt,
        pendiente_media_pct=pend,
        zona_vida=zv,
        lai_empirico=lai_emp,
    )

    # E1 — Pérdida de cobertura natural hacia uso sustituto dominante del régimen
    frac_perd = max(0.0, min(1.0, float(pct_perdida_e1) / 100.0))
    ha_perdidas = ha_nat_0 * frac_perd
    areas_1 = dict(areas_0)
    areas_1["natural"] = max(0.0, ha_nat_0 - ha_perdidas)
    if regimen == "urbano":
        areas_1["urbano"] += ha_perdidas * 0.85
        areas_1["degradado"] += ha_perdidas * 0.15
    elif regimen == "periurbano":
        areas_1["urbano"] += ha_perdidas * 0.45
        areas_1["pastos"] += ha_perdidas * 0.40
        areas_1["degradado"] += ha_perdidas * 0.15
    else:
        areas_1["pastos"] += ha_perdidas * 0.70
        areas_1["degradado"] += ha_perdidas * 0.30

    salud_e1 = max(5.0, salud_0 * (1.0 - 0.70 * frac_perd))
    eca_e1 = max(0.0, eca_0 - float(insumos["perdida_ECA_E1_ha"]) * frac_perd)

    bio_e1 = simular_estado_biofisico(
        areas_ha=areas_1,
        indice_salud_0_100=salud_e1,
        eca_ha=eca_e1,
        regimen=regimen,
        precip_anual_mm=ppt,
        pendiente_media_pct=pend,
        zona_vida=zv,
        lai_empirico=None,
    )

    # E2 — Mejora de salud / integridad en el bosque existente (sin ampliar área)
    salud_e2 = max(salud_0, min(98.0, salud_0 + float(mejora_salud_e2_pts)))
    ganancia_q_rel = (salud_e2 - salud_0) / max(30.0, salud_0) if salud_0 > 0 else 0.0
    eca_e2 = eca_0 * (1.0 + 0.45 * max(0.0, ganancia_q_rel))

    bio_e2 = simular_estado_biofisico(
        areas_ha=areas_0,
        indice_salud_0_100=salud_e2,
        eca_ha=eca_e2,
        regimen=regimen,
        precip_anual_mm=ppt,
        pendiente_media_pct=pend,
        zona_vida=zv,
        lai_empirico=lai_emp * (1.0 + 0.12 * max(0.0, ganancia_q_rel)) if lai_emp else None,
    )

    # E3 — Expansión y Conectividad (restauración de pastos/degradados + mejora de salud)
    frac_rest = max(0.0, min(1.0, float(pct_restauracion_e3) / 100.0))
    ha_disp_rest = areas_0["pastos"] + areas_0["degradado"]
    ha_restaurar = ha_disp_rest * frac_rest
    areas_3 = dict(areas_0)
    if ha_disp_rest > 0 and ha_restaurar > 0:
        de_deg = min(areas_0["degradado"], ha_restaurar)
        de_pas = min(areas_0["pastos"], max(0.0, ha_restaurar - de_deg))
        areas_3["degradado"] = max(0.0, areas_0["degradado"] - de_deg)
        areas_3["pastos"] = max(0.0, areas_0["pastos"] - de_pas)
        areas_3["natural"] = ha_nat_0 + de_deg + de_pas
        ha_restaurada_efectiva = de_deg + de_pas
    else:
        ha_restaurada_efectiva = 0.0

    salud_e3 = max(salud_e2, min(99.5, salud_e2 + (3.0 if ha_restaurada_efectiva > 0 else 0.0)))
    eca_e3 = eca_e2 + (ha_restaurada_efectiva * 1.18 if ha_restaurada_efectiva > 0 else 0.0)

    bio_e3 = simular_estado_biofisico(
        areas_ha=areas_3,
        indice_salud_0_100=salud_e3,
        eca_ha=eca_e3,
        regimen=regimen,
        precip_anual_mm=ppt,
        pendiente_media_pct=pend,
        zona_vida=zv,
        lai_empirico=lai_emp * 1.15 if lai_emp else None,
        area_restaurada_nueva_ha=ha_restaurada_efectiva,
    )

    escenarios_bio = {
        "E0_actual": bio_e0,
        "E1_perdida": bio_e1,
        "E2_mejora_salud": bio_e2,
        "E3_expansion_conectividad": bio_e3,
    }

    valoracion_por_banda: Dict[str, Dict[str, Dict[str, float]]] = {}
    for banda, t_cfg in tarifas_all.items():
        valoracion_por_banda[banda] = {
            esc_k: valorar_escenario_banda(
                bio_v,
                regimen=regimen,
                tarifas=t_cfg,
                horizonte_anios=horizonte_anios,
                tasa_descuento=tasa_descuento,
            )
            for esc_k, bio_v in escenarios_bio.items()
        }

    f_anualidad = _factor_anualidad_van(tasa_descuento, horizonte_anios)
    carbono_emitido_e1_tco2 = max(0.0, bio_e0["carbono_stock_tco2"] - bio_e1["carbono_stock_tco2"])

    impactos_por_banda: Dict[str, Dict[str, Any]] = {}
    for banda, val_esc in valoracion_por_banda.items():
        t_cfg = tarifas_all[banda]
        v0 = val_esc["E0_actual"]
        v1 = val_esc["E1_perdida"]
        v2 = val_esc["E2_mejora_salud"]
        v3 = val_esc["E3_expansion_conectividad"]

        dano_flujo_yr = max(0.0, v0["flujo_anual_total_usd_yr"] - v1["flujo_anual_total_usd_yr"])
        shock_emision_usd = carbono_emitido_e1_tco2 * t_cfg["carbono_usd_tco2"]
        dano_total_van = max(0.0, v0["van_activo_usd"] - v1["van_activo_usd"]) + shock_emision_usd

        gan_e2_yr = max(0.0, v2["flujo_anual_total_usd_yr"] - v0["flujo_anual_total_usd_yr"])
        gan_e2_van = max(0.0, v2["van_activo_usd"] - v0["van_activo_usd"])
        costo_e2_capex = ha_nat_0 * costos["capex_mejora_salud_usd_ha"]
        costo_e2_opex_van = (ha_nat_0 * costos["opex_conservacion_usd_ha_yr"] * 0.5) * f_anualidad
        costo_e2_total_van = costo_e2_capex + costo_e2_opex_van
        bcr_e2 = (gan_e2_van / costo_e2_total_van) if costo_e2_total_van > 0 else 0.0

        gan_e3_yr = max(0.0, v3["flujo_anual_total_usd_yr"] - v0["flujo_anual_total_usd_yr"])
        gan_e3_van = max(0.0, v3["van_activo_usd"] - v0["van_activo_usd"])
        costo_e3_capex = (ha_restaurada_efectiva * costos["capex_restauracion_activa_usd_ha"]) + (
            ha_nat_0 * costos["capex_mejora_salud_usd_ha"]
        )
        costo_e3_opex_van = ((ha_nat_0 + ha_restaurada_efectiva) * costos["opex_conservacion_usd_ha_yr"]) * f_anualidad
        costo_e3_total_van = costo_e3_capex + costo_e3_opex_van
        bcr_e3 = (gan_e3_van / costo_e3_total_van) if costo_e3_total_van > 0 else 0.0
        payback_e3 = (costo_e3_capex / gan_e3_yr) if gan_e3_yr > 0 else None

        impactos_por_banda[banda] = {
            "E1_costo_perdida_flujo_usd_yr": round(dano_flujo_yr, 2),
            "E1_shock_carbono_deforestacion_usd": round(shock_emision_usd, 2),
            "E1_dano_total_van_usd": round(dano_total_van, 2),
            "E2_ganancia_flujo_usd_yr": round(gan_e2_yr, 2),
            "E2_ganancia_van_usd": round(gan_e2_van, 2),
            "E2_inversion_van_usd": round(costo_e2_total_van, 2),
            "E2_bcr": round(bcr_e2, 2),
            "E3_ganancia_flujo_usd_yr": round(gan_e3_yr, 2),
            "E3_ganancia_van_usd": round(gan_e3_van, 2),
            "E3_inversion_capex_usd": round(costo_e3_capex, 2),
            "E3_inversion_van_usd": round(costo_e3_total_van, 2),
            "E3_bcr": round(bcr_e3, 2),
            "E3_payback_anios": round(payback_e3, 1) if payback_e3 is not None else None,
        }

    deltas_fisicos = {
        "E1_vs_E0": {
            "delta_bosque_ha": round(bio_e1["area_natural_ha"] - bio_e0["area_natural_ha"], 2),
            "delta_ECA_ha": round(bio_e1["ECA_ha"] - bio_e0["ECA_ha"], 2),
            "delta_agua_regulada_m3_yr": round(bio_e1["agua_regulada_m3_yr"] - bio_e0["agua_regulada_m3_yr"], 1),
            "delta_sedimento_exportado_ton_yr": round(bio_e1["sedimento_exportado_ton_yr"] - bio_e0["sedimento_exportado_ton_yr"], 2),
            "emision_carbono_shock_tco2": round(carbono_emitido_e1_tco2, 1),
            "delta_captura_tco2_yr": round(bio_e1["carbono_captura_tco2_yr"] - bio_e0["carbono_captura_tco2_yr"], 2),
            "delta_enfriamiento_c": round(bio_e1["enfriamiento_urbano_delta_c"] - bio_e0["enfriamiento_urbano_delta_c"], 2),
            "delta_escorrentia_tormenta_m3": round(bio_e1["escorrentia_tormenta_m3"] - bio_e0["escorrentia_tormenta_m3"], 1),
        },
        "E2_vs_E0": {
            "delta_salud_pts": round(salud_e2 - salud_0, 1),
            "delta_ECA_ha": round(bio_e2["ECA_ha"] - bio_e0["ECA_ha"], 2),
            "delta_agua_regulada_m3_yr": round(bio_e2["agua_regulada_m3_yr"] - bio_e0["agua_regulada_m3_yr"], 1),
            "delta_sedimento_evitado_ton_yr": round(bio_e0["sedimento_exportado_ton_yr"] - bio_e2["sedimento_exportado_ton_yr"], 2),
            "delta_captura_tco2_yr": round(bio_e2["carbono_captura_tco2_yr"] - bio_e0["carbono_captura_tco2_yr"], 2),
            "delta_enfriamiento_c": round(bio_e2["enfriamiento_urbano_delta_c"] - bio_e0["enfriamiento_urbano_delta_c"], 2),
        },
        "E3_vs_E0": {
            "ha_restauradas": round(ha_restaurada_efectiva, 2),
            "delta_ECA_ha": round(bio_e3["ECA_ha"] - bio_e0["ECA_ha"], 2),
            "delta_agua_regulada_m3_yr": round(bio_e3["agua_regulada_m3_yr"] - bio_e0["agua_regulada_m3_yr"], 1),
            "delta_sedimento_evitado_ton_yr": round(bio_e0["sedimento_exportado_ton_yr"] - bio_e3["sedimento_exportado_ton_yr"], 2),
            "delta_captura_tco2_yr": round(bio_e3["carbono_captura_tco2_yr"] - bio_e0["carbono_captura_tco2_yr"], 2),
            "delta_enfriamiento_c": round(bio_e3["enfriamiento_urbano_delta_c"] - bio_e0["enfriamiento_urbano_delta_c"], 2),
            "delta_escorrentia_tormenta_m3": round(bio_e3["escorrentia_tormenta_m3"] - bio_e0["escorrentia_tormenta_m3"], 1),
        },
    }

    c_val = valoracion_por_banda["central"]
    c_imp = impactos_por_banda["central"]
    area_tot_safe = max(0.01, bio_e0["area_total_ha"])

    return {
        "metadatos": {
            "nombre_uea": insumos["nombre_uea"],
            "nivel_escala": insumos["nivel_escala"],
            "regimen": regimen,
            "zona_vida": zv,
            "horizonte_anios": int(horizonte_anios),
            "tasa_descuento_pct": round(float(tasa_descuento) * 100.0, 2),
            "parametros_escenarios": {
                "pct_perdida_e1": float(pct_perdida_e1),
                "mejora_salud_e2_pts": float(mejora_salud_e2_pts),
                "pct_restauracion_e3": float(pct_restauracion_e3),
                "ha_restauradas_e3": round(ha_restaurada_efectiva, 2),
            },
        },
        "escenarios_biofisicos": escenarios_bio,
        "deltas_fisicos": deltas_fisicos,
        "valoracion_por_banda": valoracion_por_banda,
        "impactos_por_banda": impactos_por_banda,
        "resumen_ejecutivo_central": {
            "valor_anual_actual_usd_yr": c_val["E0_actual"]["flujo_anual_total_usd_yr"],
            "valor_anual_por_ha_usd": round(c_val["E0_actual"]["flujo_anual_total_usd_yr"] / area_tot_safe, 2),
            "van_activo_actual_usd": c_val["E0_actual"]["van_activo_usd"],
            "dano_evitado_anual_e1_usd_yr": c_imp["E1_costo_perdida_flujo_usd_yr"],
            "dano_total_van_e1_usd": c_imp["E1_dano_total_van_usd"],
            "ganancia_anual_mejora_salud_e2_usd_yr": c_imp["E2_ganancia_flujo_usd_yr"],
            "bcr_mejora_salud_e2": c_imp["E2_bcr"],
            "ganancia_anual_expansion_e3_usd_yr": c_imp["E3_ganancia_flujo_usd_yr"],
            "bcr_expansion_e3": c_imp["E3_bcr"],
            "payback_expansion_e3_anios": c_imp["E3_payback_anios"],
            "rango_valor_anual_usd_yr": {
                "conservador": valoracion_por_banda["conservador"]["E0_actual"]["flujo_anual_total_usd_yr"],
                "central": c_val["E0_actual"]["flujo_anual_total_usd_yr"],
                "social_climatico": valoracion_por_banda["social_climatico"]["E0_actual"]["flujo_anual_total_usd_yr"],
            },
        },
    }


# ==============================================================================
# 6. BENCHMARK DE VALIDACIÓN CIENTÍFICA (3 ESCALAS: PREDIO, CUENCA, BARRIO)
# ==============================================================================
def _ejecutar_benchmark_fase3() -> None:
    print("Ejecutando benchmark científico de seea_valuation_engine.py (Fase 3)...")

    casos = [
        {
            "titulo": "Caso 1 — Predio Puente Rural (80 ha, Guarne bh-MB)",
            "insumos": {
                "nombre_uea": "Predio El Puente",
                "nivel_escala": "Predio",
                "regimen": "rural",
                "zona_vida": "bh-MB",
                "area_uea_ha": 80.0,
                "areas_ha": {"natural": 35.0, "agricola": 5.0, "pastos": 30.0, "degradado": 10.0, "urbano": 0.0},
                "area_restaurable_ha": 40.0,
                "indice_salud_0_100": 68.0,
                "ECA_actual_ha": 161.3,
                "PC_actual": 0.0074,
                "perdida_ECA_E1_ha": 42.0,
                "dPC_uea_total_pct": 16.4,
                "dPC_uea_connector_pct": 12.4,
                "precip_anual_mm": 2300.0,
                "pendiente_media_pct": 24.0,
                "lai_empirico": 4.8,
                "poblacion_beneficiaria": 12000.0,
            },
        },
        {
            "titulo": "Caso 2 — Subcuenca Andina (12.000 ha, bmh-MB)",
            "insumos": {
                "nombre_uea": "Subcuenca Río Grande (NSS3)",
                "nivel_escala": "Cuenca NSS3",
                "regimen": "rural",
                "zona_vida": "bmh-MB",
                "area_uea_ha": 12000.0,
                "areas_ha": {"natural": 5400.0, "agricola": 1800.0, "pastos": 4200.0, "degradado": 400.0, "urbano": 200.0},
                "area_restaurable_ha": 4600.0,
                "indice_salud_0_100": 62.0,
                "ECA_actual_ha": 3850.0,
                "PC_actual": 0.103,
                "perdida_ECA_E1_ha": 3850.0,
                "dPC_uea_total_pct": 100.0,
                "dPC_uea_connector_pct": 0.0,
                "precip_anual_mm": 2450.0,
                "pendiente_media_pct": 21.0,
                "lai_empirico": None,
                "poblacion_beneficiaria": 850000.0,
            },
        },
        {
            "titulo": "Caso 3 — Barrio Urbano (144 ha, Medellín bh-PM)",
            "insumos": {
                "nombre_uea": "Barrio Laureles - Estadio",
                "nivel_escala": "Barrio",
                "regimen": "urbano",
                "zona_vida": "bh-PM",
                "area_uea_ha": 144.0,
                "areas_ha": {"natural": 16.0, "agricola": 0.0, "pastos": 12.0, "degradado": 4.0, "urbano": 112.0},
                "area_restaurable_ha": 16.0,
                "indice_salud_0_100": 52.0,
                "ECA_actual_ha": 11.2,
                "PC_actual": 0.006,
                "perdida_ECA_E1_ha": 11.2,
                "dPC_uea_total_pct": 100.0,
                "dPC_uea_connector_pct": 0.0,
                "precip_anual_mm": 1750.0,
                "pendiente_media_pct": 4.0,
                "lai_empirico": 4.2,
                "poblacion_beneficiaria": 38000.0,
            },
        },
    ]

    for c in casos:
        res = ejecutar_valoracion_contrafactual_seea(c["insumos"])
        eb = res["escenarios_biofisicos"]
        vc = res["valoracion_por_banda"]["central"]
        rc = res["resumen_ejecutivo_central"]

        assert eb["E1_perdida"]["agua_regulada_m3_yr"] < eb["E0_actual"]["agua_regulada_m3_yr"]
        assert eb["E0_actual"]["agua_regulada_m3_yr"] < eb["E2_mejora_salud"]["agua_regulada_m3_yr"]
        assert eb["E2_mejora_salud"]["agua_regulada_m3_yr"] < eb["E3_expansion_conectividad"]["agua_regulada_m3_yr"]
        assert eb["E1_perdida"]["sedimento_exportado_ton_yr"] > eb["E0_actual"]["sedimento_exportado_ton_yr"]
        assert vc["E1_perdida"]["flujo_anual_total_usd_yr"] < vc["E0_actual"]["flujo_anual_total_usd_yr"]
        assert vc["E0_actual"]["flujo_anual_total_usd_yr"] < vc["E2_mejora_salud"]["flujo_anual_total_usd_yr"]
        assert vc["E2_mejora_salud"]["flujo_anual_total_usd_yr"] < vc["E3_expansion_conectividad"]["flujo_anual_total_usd_yr"]

        print(f"\n[{c['titulo']}]")
        print(
            f"  Sedimento E0/E1   : {eb['E0_actual']['sedimento_exportado_ton_yr']/eb['E0_actual']['area_total_ha']:.1f} vs "
            f"{eb['E1_perdida']['sedimento_exportado_ton_yr']/eb['E1_perdida']['area_total_ha']:.1f} ton/ha/año"
        )
        print(
            f"  Flujo E0 (USD/año): Conservador=${rc['rango_valor_anual_usd_yr']['conservador']:,.0f} | "
            f"Central=${rc['valor_anual_actual_usd_yr']:,.0f} (${rc['valor_anual_por_ha_usd']:,.0f}/ha) | "
            f"Social=${rc['rango_valor_anual_usd_yr']['social_climatico']:,.0f}"
        )
        print(
            f"  Pérdida E1        : Daño flujo=${rc['dano_evitado_anual_e1_usd_yr']:,.0f}/año | "
            f"Daño total VAN 20a (incl. carbono)=${rc['dano_total_van_e1_usd']:,.0f}"
        )
        print(
            f"  Mejora Salud E2   : +${rc['ganancia_anual_mejora_salud_e2_usd_yr']:,.0f}/año | BCR={rc['bcr_mejora_salud_e2']}x"
        )
        print(
            f"  Expansión+Con E3  : +${rc['ganancia_anual_expansion_e3_usd_yr']:,.0f}/año | "
            f"BCR={rc['bcr_expansion_e3']}x | Payback={rc['payback_expansion_e3_anios']} años"
        )
        if c["insumos"]["regimen"] == "urbano":
            d_t1 = res["deltas_fisicos"]["E1_vs_E0"]["delta_enfriamiento_c"]
            d_t3 = res["deltas_fisicos"]["E3_vs_E0"]["delta_enfriamiento_c"]
            print(f"  Clima Urbano      : E1 pierde {d_t1:+.2f} °C de enfriamiento | E3 gana {d_t3:+.2f} °C")

    print("\nBenchmark Fase 3 completado y verificado con éxito.")


if __name__ == "__main__":
    _ejecutar_benchmark_fase3()