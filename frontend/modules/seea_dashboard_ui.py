# frontend/modules/seea_dashboard_ui.py
"""
Fase 4 — Tablero Ejecutivo de Contabilidad de Capital Natural (SEEA-EA)
y Valoración Contrafactual Multiescala (E0–E3) para SIHCLI-POTER.

Integra de extremo a extremo:
  - Fase 1 (`modules.uea_selector`): Selector Universal de UEA (Territorio Aleph,
    1 Predio, Portafolio de Predios, Archivo cargado o Polígono dibujado).
  - Fase 2 (`modules.seea_condition_engine`): Cuentas 1 y 2 SEEA-EA (Extensión,
    Fragmentación, Conectividad funcional PC / ECA / dPC y Salud I_salud 0-100),
    cruzado con fichas fractales PostGIS, GBIF, integridad riparia y GEE opcional.
  - Fase 3 (`modules.seea_valuation_engine`): Cuentas 3, 4 y 5 SEEA-EA (Flujos
    biofísicos, Valoración plural en 3 bandas, VAN, BCR, Payback y Contrafactual E0–E3).
  - Exportación ejecutiva: Ficha Imprimible autocontenida (HTML -> PDF) y JSON auditable.
"""

from __future__ import annotations

import hashlib
import html
import inspect
import json
import math
import os
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
import plotly.graph_objects as go


# ==============================================================================
# 1. NORMALIZADORES DEFENSIVOS (COMPATIBILIDAD CON FASE 2 Y FASE 3)
# ==============================================================================
def _esc(texto: Any) -> str:
    return html.escape(str("" if texto is None else texto))


def _fmt_usd(val: float) -> str:
    v = float(val or 0.0)
    if abs(v) >= 1e6:
        return f"${v / 1e6:,.2f} M"
    return f"${v:,.0f}"


def _tarjeta_kpi_html(titulo: str, valor: str, detalle: str = "", acento: str = "#0f766e") -> str:
    det_html = (
        f'<div style="font-size:0.80rem;color:#475569;margin-top:4px;line-height:1.35;">{_esc(detalle)}</div>'
        if str(detalle or "").strip()
        else ""
    )
    return (
        f'<div style="border:1px solid #e2e8f0;border-left:4px solid {acento};border-radius:8px;'
        f'padding:12px 14px;background:#ffffff;margin-bottom:8px;box-shadow:0 1px 3px rgba(15,23,42,0.05);">'
        f'<div style="font-size:0.72rem;text-transform:uppercase;letter-spacing:0.04em;color:{acento};font-weight:700;">'
        f'{_esc(titulo)}</div>'
        f'<div style="font-size:1.32rem;font-weight:700;color:#0f172a;margin-top:3px;">{_esc(valor)}</div>'
        f'{det_html}</div>'
    )


def _extraer_bloques_fase2(diag: Dict[str, Any]) -> Tuple[Dict[str, Any], Dict[str, Any], Dict[str, Any]]:
    """Extrae de forma tolerante (ext, conn, salud) desde el retorno de Fase 2."""
    ext = diag.get("cuenta_extension") or diag.get("extension") or diag.get("ext_res") or {}
    conn = diag.get("conectividad_funcional") or diag.get("conectividad") or diag.get("conn_res") or {}
    salud = diag.get("cuenta_condicion_salud") or diag.get("salud") or diag.get("salud_res") or diag.get("cuenta_condicion") or {}
    return (
        ext if isinstance(ext, dict) else {},
        conn if isinstance(conn, dict) else {},
        salud if isinstance(salud, dict) else {},
    )


def _normalizar_subindices_salud(salud: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Convierte el campo `subindices` de Fase 2 a una lista uniforme de filas."""
    raw = salud.get("subindices") or salud.get("componentes") or {}
    filas: List[Dict[str, Any]] = []

    if isinstance(raw, dict):
        for k, v in raw.items():
            if isinstance(v, dict):
                val = v.get("puntaje", v.get("valor_0_100", v.get("valor", v.get("score"))))
                filas.append(
                    {
                        "clave": str(k),
                        "nombre": str(v.get("nombre") or str(k).replace("_", " ").capitalize()),
                        "valor_0_100": float(val) if val is not None else None,
                        "peso": float(v.get("peso_efectivo", v.get("peso", v.get("peso_base", 0.0))) or 0.0),
                        "fuente": str(v.get("fuente") or v.get("detalle") or v.get("origen") or "calculado"),
                        "disponible": bool(v.get("disponible", val is not None)),
                    }
                )
            elif isinstance(v, (int, float)):
                filas.append(
                    {
                        "clave": str(k),
                        "nombre": str(k).replace("_", " ").capitalize(),
                        "valor_0_100": float(v),
                        "peso": 0.20,
                        "fuente": "calculado",
                        "disponible": True,
                    }
                )
    elif isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict):
                val = item.get("valor_0_100", item.get("valor", item.get("score")))
                filas.append(
                    {
                        "clave": str(item.get("clave") or item.get("nombre") or "subindice"),
                        "nombre": str(item.get("nombre") or item.get("clave") or "Subíndice"),
                        "valor_0_100": float(val) if val is not None else None,
                        "peso": float(item.get("peso_efectivo", item.get("peso", 0.0)) or 0.0),
                        "fuente": str(item.get("fuente") or "calculado"),
                        "disponible": bool(item.get("disponible", val is not None)),
                    }
                )
    return filas


def _normalizar_tabla_coberturas(ext: Dict[str, Any]) -> pd.DataFrame:
    """Extrae tabla de coberturas en DataFrame desde distintas estructuras de Fase 2."""
    for clave in ("tabla_extension", "por_clase", "tabla_coberturas", "coberturas", "desglose_coberturas"):
        val = ext.get(clave)
        if isinstance(val, pd.DataFrame) and not val.empty:
            return val.copy()
        if isinstance(val, list) and val and isinstance(val[0], dict):
            return pd.DataFrame(val)
    grupos_ha = ext.get("resumen_grupos_ha") or {}
    grupos_pct = ext.get("resumen_grupos_pct") or {}
    if isinstance(grupos_ha, dict) and grupos_ha:
        rows = [
            {
                "cobertura": k.capitalize(),
                "hectareas": round(float(v), 2),
                "porcentaje": round(float(grupos_pct.get(k, 0.0)), 2),
            }
            for k, v in grupos_ha.items()
            if float(v or 0.0) > 0
        ]
        if rows:
            return pd.DataFrame(rows).sort_values("hectareas", ascending=False)
    return pd.DataFrame()


def _normalizar_tabla_dpc(conn: Dict[str, Any]) -> pd.DataFrame:
    """Extrae ranking de parches (dPC_intra / flux / connector) desde Fase 2."""
    for clave in ("ranking_parches_dpc", "dPC_top_parches", "ranking_parches", "parches_dpc", "tabla_dpc", "parches"):
        val = conn.get(clave)
        if isinstance(val, pd.DataFrame) and not val.empty:
            return val.copy()
        if isinstance(val, list) and val and isinstance(val[0], dict):
            df = pd.DataFrame(val)
            cols_drop = [c for c in df.columns if "coords" in c.lower() or "geometry" in c.lower()]
            return df.drop(columns=cols_drop, errors="ignore")
    return pd.DataFrame()


def _estimar_ppt_y_pendiente_raster(
    gdf_uea: Any,
    path_ppt: Optional[str],
    path_dem: Optional[str],
) -> Tuple[float, float, str]:
    """
    Estima precipitación media anual (mm) y pendiente media (%) desde rasters
    locales si existen, usando muestreo seguro y rápido.
    """
    ppt_val = 2200.0
    pend_val = 18.0
    fuentes: List[str] = []

    if gdf_uea is None or gdf_uea.empty:
        return ppt_val, pend_val, "referencia andina"

    try:
        import rasterio
        from rasterio.mask import mask as rio_mask

        if path_ppt and os.path.exists(path_ppt):
            try:
                with rasterio.open(path_ppt) as src:
                    crs_s = src.crs or rasterio.crs.CRS.from_string("EPSG:3116")
                    g_p = gdf_uea.to_crs(crs_s)
                    arr, _ = rio_mask(src, g_p.geometry, crop=True)
                    a = arr[0].astype(float)
                    if src.nodata is not None:
                        a = np.where(a == src.nodata, np.nan, a)
                    a = np.where((a <= 0) | (a > 12000), np.nan, a)
                    if not np.isnan(a).all():
                        ppt_val = round(float(np.nanmean(a)), 0)
                        fuentes.append("raster precipitación")
            except Exception:
                pass

        if path_dem and os.path.exists(path_dem):
            try:
                with rasterio.open(path_dem) as src:
                    crs_s = src.crs or rasterio.crs.CRS.from_string("EPSG:3116")
                    g_d = gdf_uea.to_crs(crs_s)
                    arr, tf = rio_mask(src, g_d.geometry, crop=True)
                    dem = arr[0].astype(float)
                    if src.nodata is not None:
                        dem = np.where(dem == src.nodata, np.nan, dem)
                    dem = np.where((dem < -100) | (dem > 6000), np.nan, dem)
                    if dem.shape[0] >= 3 and dem.shape[1] >= 3 and not np.isnan(dem).all():
                        # Control de memoria si el recorte es muy grande
                        stride = max(1, int(math.ceil(max(dem.shape) / 350.0)))
                        dem_s = dem[::stride, ::stride]
                        res_x = abs(float(tf[0])) * stride
                        if crs_s.is_geographic:
                            res_m = max(10.0, res_x * 111132.0)
                        else:
                            res_m = max(5.0, res_x)
                        gy, gx = np.gradient(dem_s, res_m)
                        slope_pct = np.sqrt(gx ** 2 + gy ** 2) * 100.0
                        slope_pct = np.where((slope_pct < 0) | (slope_pct > 120), np.nan, slope_pct)
                        if not np.isnan(slope_pct).all():
                            pend_val = round(float(np.clip(np.nanmean(slope_pct), 1.0, 55.0)), 1)
                            fuentes.append("DEM")
            except Exception:
                pass
    except Exception:
        pass

    origen = " + ".join(fuentes) if fuentes else "referencia andina (editable)"
    return ppt_val, pend_val, origen


def _extraer_metricas_gbif_sesion(st_state: Any, nombre_uea: str) -> Optional[Dict[str, Any]]:
    """Convierte `bio_gbif_df` de session_state (Pilar 1) a métricas de integridad biológica."""
    df_gbif = st_state.get("bio_gbif_df")
    if df_gbif is None or not isinstance(df_gbif, pd.DataFrame) or df_gbif.empty:
        return None
    if "Nombre Científico" not in df_gbif.columns:
        return None
    conteos = df_gbif["Nombre Científico"].dropna().value_counts()
    s_riq = int(len(conteos))
    n_obs = int(conteos.sum())
    if s_riq == 0 or n_obs == 0:
        return None
    p_i = conteos.values / float(n_obs)
    shannon_h = float(-np.sum(p_i * np.log(p_i)))
    pielou_j = float(shannon_h / np.log(s_riq)) if s_riq > 1 else 0.0
    f1 = int((conteos == 1).sum())
    f2 = int((conteos == 2).sum())
    s_chao1 = s_riq + (f1 * (f1 - 1)) / (2.0 * (f2 + 1)) if f1 > 0 else float(s_riq)
    comp_pct = min(100.0, (s_riq / s_chao1) * 100.0) if s_chao1 > 0 else 100.0
    n_am = 0
    if "Amenaza IUCN" in df_gbif.columns:
        am = df_gbif[~df_gbif["Amenaza IUCN"].astype(str).isin(["NE", "LC", "NT", "DD", "nan", "None"])]
        n_am = int(am["Nombre Científico"].nunique())
    return {
        "n_registros": n_obs,
        "riqueza_especies": s_riq,
        "shannon_h": round(shannon_h, 3),
        "pielou_j": round(pielou_j, 3),
        "completitud_chao1_pct": round(comp_pct, 1),
        "especies_amenazadas": n_am,
    }


def _llamar_gee_seguro(gdf_uea: Any) -> Optional[Dict[str, Any]]:
    """Invoca `consultar_salud_satelital_gee` respetando su firma exacta."""
    try:
        from modules import seea_condition_engine as sce
        fn = getattr(sce, "consultar_salud_satelital_gee", None)
        if fn is None:
            return None
        sig = inspect.signature(fn)
        params = list(sig.parameters.keys())
        if not params:
            return None
        return fn(gdf_uea)
    except Exception:
        return None



# ==============================================================================
# 1B. MOTOR DE ANÁLISIS EJECUTIVO Y AUDITORÍA TÉCNICA EN VIVO (ADAPTATIVO)
# ==============================================================================
def _buscar_perdida_uea_conn(conn: Dict[str, Any]) -> Dict[str, Any]:
    perd_uea = conn.get("impacto_perdida_uea") or conn.get("perdida_uea") or conn.get("contribucion_uea_paisaje") or {}
    if isinstance(perd_uea, dict) and perd_uea.get("dPC_uea_total_pct") is not None:
        return perd_uea
    for _v_conn in conn.values():
        if isinstance(_v_conn, dict) and _v_conn.get("dPC_uea_total_pct") is not None:
            return _v_conn
    return {}


def generar_analisis_ejecutivo_seea(
    uea_ctx: Dict[str, Any],
    diag_fase2: Dict[str, Any],
    val_fase3: Dict[str, Any],
    banda_activa: str = "central",
) -> Dict[str, Any]:
    """
    Genera en vivo una lectura ejecutiva, veredicto estratégico de inversión,
    auditoría técnica de consistencia y minuta copiable adaptada a cualquier UEA
    (predio, portafolio, barrio, vereda, municipio o cuenca) y escenario activo.
    """
    ext, conn, salud = _extraer_bloques_fase2(diag_fase2)
    meta = val_fase3["metadatos"]
    eb = val_fase3["escenarios_biofisicos"]
    vb_all = val_fase3["valoracion_por_banda"]
    imp_all = val_fase3["impactos_por_banda"]
    vb = vb_all[banda_activa]
    imp = imp_all[banda_activa]
    deltas = val_fase3["deltas_fisicos"]
    params_esc = meta["parametros_escenarios"]

    nombre_uea = str(meta.get("nombre_uea") or uea_ctx.get("nombre") or "UEA")
    escala = str(meta.get("nivel_escala") or uea_ctx.get("nivel_escala") or "Territorial")
    regimen = str(meta.get("regimen") or "rural").lower()
    zv = str(meta.get("zona_vida") or "bh-MB")
    horizonte = int(meta.get("horizonte_anios", 20))
    tasa_desc = float(meta.get("tasa_descuento_pct", 4.0))

    banda_lbl = {
        "conservador": "Conservador (Operativo / PSA)",
        "central": "Central (Reposición + Alta Integridad)",
        "social_climatico": "Social-Climático (Costo Social del Carbono)",
    }.get(banda_activa, banda_activa)

    # Métricas clave
    area_vec = float(uea_ctx.get("area_ha") or 0.0)
    area_ras = float(ext.get("area_uea_ha") or ext.get("area_total_ha") or eb["E0_actual"]["area_total_ha"] or 0.0)
    area_ref = max(0.01, area_ras if area_ras > 0 else area_vec)
    diff_area_pct = (abs(area_vec - area_ras) / area_vec * 100.0) if (area_vec > 0 and area_ras > 0) else 0.0

    area_nat = float(eb["E0_actual"]["area_natural_ha"])
    pct_nat = float(ext.get("pct_natural_uea", ext.get("pct_natural", (area_nat / area_ref * 100.0))))
    nucleo_pct = float(ext.get("ratio_nucleo_pct", ext.get("indice_area_nucleo_cai_pct", 0.0)))
    salud_val = float(salud.get("indice_salud_0_100", eb["E0_actual"]["indice_salud_0_100"]))
    salud_cat = str(salud.get("categoria_salud") or salud.get("categoria_estado") or "Evaluada")
    comp_pct = salud.get("completitud_datos_pct")
    if comp_pct is None:
        comp_pct = float(salud.get("capas_empiricas_activas", 2)) * 20.0

    eca_ha = float(conn.get("ECA_ha", eb["E0_actual"]["ECA_ha"]))
    pc_val = float(conn.get("PC", 0.0))
    n_parches = int(conn.get("n_nodos_grafo", conn.get("n_parches_evaluados", ext.get("n_parches_significativos", 0))))
    area_nat_ref_coh = float(
        ext.get("area_natural_paisaje_ha") or ext.get("area_natural_total_ha") or area_nat
    ) if diag_fase2.get("buffer_paisaje_activo") else area_nat
    coh_pct = float(conn.get("ECA_sobre_natural_pct")) if conn.get("ECA_sobre_natural_pct") is not None else (
        min(100.0, eca_ha / area_nat_ref_coh * 100.0) if area_nat_ref_coh > 0 else 0.0
    )

    perd_uea = _buscar_perdida_uea_conn(conn)
    dpc_tot = float(perd_uea.get("dPC_uea_total_pct", 0.0)) if perd_uea else None
    dpc_conn = float(perd_uea.get("dPC_uea_connector_pct", 0.0)) if perd_uea else None
    dpc_intra = float(perd_uea.get("dPC_uea_intra_pct", 0.0)) if perd_uea else None
    perd_eca_uea = float(perd_uea.get("perdida_ECA_ha", 0.0)) if perd_uea else None

    # Biofísica y finanzas
    e0_b, e1_b, e2_b, e3_b = eb["E0_actual"], eb["E1_perdida"], eb["E2_mejora_salud"], eb["E3_expansion_conectividad"]
    e0_v = vb["E0_actual"]
    flujo_e0 = float(e0_v["flujo_anual_total_usd_yr"])
    flujo_ha = flujo_e0 / area_ref
    van_e0 = float(e0_v["van_activo_usd"])

    dano_flujo_e1 = float(imp["E1_costo_perdida_flujo_usd_yr"])
    dano_van_e1 = float(imp["E1_dano_total_van_usd"])
    shock_carb_t = float(deltas["E1_vs_E0"]["emision_carbono_shock_tco2"])
    shock_carb_usd = float(imp["E1_shock_carbono_deforestacion_usd"])

    gan_e2_yr = float(imp["E2_ganancia_flujo_usd_yr"])
    bcr_e2 = float(imp["E2_bcr"])
    gan_e3_yr = float(imp["E3_ganancia_flujo_usd_yr"])
    bcr_e3 = float(imp["E3_bcr"])
    payback_e3 = imp.get("E3_payback_anios")
    ha_rest_e3 = float(params_esc.get("ha_restauradas_e3", 0.0))

    sed_e0_ha = e0_b["sedimento_exportado_ton_yr"] / area_ref
    sed_e1_ha = e1_b["sedimento_exportado_ton_yr"] / area_ref
    sed_evit_e1 = max(0.0, e1_b["sedimento_exportado_ton_yr"] - e0_b["sedimento_exportado_ton_yr"])
    agua_perd_e1 = abs(float(deltas["E1_vs_E0"]["delta_agua_regulada_m3_yr"]))
    agua_gan_e3 = float(deltas["E3_vs_E0"]["delta_agua_regulada_m3_yr"])

    bcr_e3_soc = float(imp_all["social_climatico"]["E3_bcr"])
    bcr_e2_soc = float(imp_all["social_climatico"]["E2_bcr"])
    pb_e3_soc = imp_all["social_climatico"].get("E3_payback_anios")

    # ------------------------------------------------------------------
    # 1. VEREDICTO ESTRATÉGICO ADAPTATIVO (6 ARQUETIPOS DE DECISIÓN)
    # ------------------------------------------------------------------
    if dpc_conn is not None and (dpc_conn >= 2.0 or (dpc_intra is not None and dpc_conn > dpc_intra and (dpc_tot or 0) >= 5.0)):
        veredicto = {
            "titulo": "Prioridad Crítica: Nodo Puente de Conectividad (Stepping Stone)",
            "acento": "#2563eb",
            "bg": "#eff6ff",
            "icono": "🌉",
            "resumen": (
                f"Esta UEA cumple un rol estratégico de puente en el paisaje circundante "
                f"(dPC_connector = {dpc_conn:.2f}% de un aporte marginal total de {dpc_tot:.2f}%). "
                f"Perderla reduciría el Área Conectada Equivalente externa en {perd_eca_uea:,.1f} ha y generaría un daño "
                f"total de {_fmt_usd(dano_van_e1)} (VAN {horizonte}a). Su adquisición, blindaje jurídico o PSA es prioritario "
                f"incluso por encima de su tamaño individual."
            ),
        }
    elif pct_nat >= 70.0 and salud_val >= 65.0 and bcr_e3 < 1.0:
        nota_soc = (
            f" Bajo valoración Social-Climática (Costo Social del Carbono), el BCR de E3 sube a {bcr_e3_soc:.2f}x"
            + (f" (payback {pb_e3_soc} años)." if pb_e3_soc else ".")
            if bcr_e3_soc >= 1.0
            else ""
        )
        veredicto = {
            "titulo": "Prioridad: Blindaje de Conservación y PSA (Activo Consolidado de Alto Valor)",
            "acento": "#15803d",
            "bg": "#f0fdf4",
            "icono": "🛡️",
            "resumen": (
                f"La UEA ya está conservada en un {pct_nat:.1f}% con salud {salud_cat.lower()} ({salud_val:.1f}/100), "
                f"por lo que queda poca área degradada disponible ({ha_rest_e3:,.1f} ha proyectadas en E3). "
                f"Por eso el BCR de siembra masiva luce conservador ({bcr_e3:.2f}x en banda {banda_activa}), "
                f"mientras el costo de perder el activo asciende a {_fmt_usd(dano_van_e1)} (VAN {horizonte}a). "
                f"El caso financiero ganador aquí es sostener la conservación, vigilancia y PSA para defender "
                f"un flujo activo de {_fmt_usd(flujo_e0)}/año.{nota_soc}"
            ),
        }
    elif regimen == "urbano":
        enfr_e0 = float(e0_b["enfriamiento_urbano_delta_c"])
        enfr_e3 = float(deltas["E3_vs_E0"]["delta_enfriamiento_c"])
        esc_evit_e3 = abs(float(deltas["E3_vs_E0"]["delta_escorrentia_tormenta_m3"]))
        veredicto = {
            "titulo": "Prioridad: Infraestructura Verde Urbana, Enfriamiento y Drenaje SUDS",
            "acento": "#0d9488",
            "bg": "#f0fdfa",
            "icono": "🌆",
            "resumen": (
                f"En régimen urbano ({pct_nat:.1f}% verde natural), el arbolado y parques mitigan hoy la isla de calor "
                f"en {enfr_e0:.2f} °C y entregan {_fmt_usd(flujo_e0)}/año. Expandir y conectar áreas verdes (E3: +{ha_rest_e3:,.1f} ha) "
                f"añade +{enfr_e3:.2f} °C de enfriamiento, retiene {esc_evit_e3:,.0f} m³ extra por aguacero extremo y alcanza "
                f"un BCR de {bcr_e3:.2f}x" + (f" (retorno en {payback_e3} años)." if payback_e3 else ".")
            ),
        }
    elif bcr_e3 >= 1.2 and ha_rest_e3 > 0:
        veredicto = {
            "titulo": "Prioridad: Restauración Activa y Corredores Biológicos (Alto Retorno Económico)",
            "acento": "#0f766e",
            "bg": "#ecfdf5",
            "icono": "🌱",
            "resumen": (
                f"Existe un margen alto de recuperación ({ha_rest_e3:,.1f} ha restauradas en E3) con retorno financiero "
                f"sólido: BCR de {bcr_e3:.2f}x"
                + (f", payback de {payback_e3} años" if payback_e3 else "")
                + f", +{_fmt_usd(gan_e3_yr)}/año adicionales y +{deltas['E3_vs_E0']['delta_ECA_ha']:,.1f} ha de Área Conectada Equivalente. "
                f"Invertir en corredores riparios y enriquecimiento maximiza tanto agua regulada como control de sedimentos."
            ),
        }
    elif salud_val < 65.0 and (bcr_e2 >= 1.1 or bcr_e2 >= bcr_e3):
        veredicto = {
            "titulo": "Prioridad: Rehabilitación de Calidad Ecológica (Dividendo de Salud E2)",
            "acento": "#d97706",
            "bg": "#fffbeb",
            "icono": "🩺",
            "resumen": (
                f"Con una salud actual de {salud_val:.1f}/100 ({salud_cat}), mejorar la integridad del bosque existente "
                f"sin comprar ni ampliar área (+{deltas['E2_vs_E0']['delta_salud_pts']:.1f} pts en E2) genera "
                f"+{_fmt_usd(gan_e2_yr)}/año (BCR {bcr_e2:.2f}x) y reduce la vulnerabilidad erosiva. "
                f"Aislamiento de ganado, manejo de bordes y enriquecimiento nativo son la palanca más costo-efectiva."
            ),
        }
    else:
        veredicto = {
            "titulo": "Estrategia Híbrida: Protección del Núcleo + Restauración Focalizada",
            "acento": "#0f766e",
            "bg": "#f8fafc",
            "icono": "⚖️",
            "resumen": (
                f"Territorio en régimen {regimen} con {pct_nat:.1f}% de cobertura natural y salud {salud_val:.1f}/100. "
                f"Conservar el stock presente evita pérdidas por {_fmt_usd(dano_van_e1)} (VAN {horizonte}a), "
                f"mientras la expansión focalizada (E3: {ha_rest_e3:,.1f} ha) aporta +{_fmt_usd(gan_e3_yr)}/año "
                f"(BCR {bcr_e3:.2f}x en banda {banda_activa} y {bcr_e3_soc:.2f}x en banda Social-Climática)."
            ),
        }

    # ------------------------------------------------------------------
    # 2. LOS 4 BLOQUES NARRATIVOS CON NÚMEROS VIVOS
    # ------------------------------------------------------------------
    sub_list = _normalizar_subindices_salud(salud)
    subs_activos = [s for s in sub_list if s["valor_0_100"] is not None]
    subs_faltantes = [s["nombre"] for s in sub_list if s["valor_0_100"] is None]
    sub_fuerte = max(subs_activos, key=lambda x: x["valor_0_100"]) if subs_activos else None
    sub_debil = min(subs_activos, key=lambda x: x["valor_0_100"]) if subs_activos else None

    txt_salud = (
        f"La UEA **{nombre_uea}** ({escala}, régimen **{regimen}**, zona de vida **{zv}**) abarca **{area_ras:,.1f} ha**, "
        f"con **{area_nat:,.1f} ha ({pct_nat:.1f}%)** de cobertura natural y **{nucleo_pct:.1f}%** de área núcleo interior. "
        f"Su Índice de Salud SEEA-EA es **{salud_val:.1f}/100** (*{salud_cat}*), calculado con **{comp_pct:.0f}%** de completitud empírica."
    )
    if sub_fuerte and sub_debil and sub_fuerte["clave"] != sub_debil["clave"]:
        txt_salud += (
            f" La dimensión más sólida es **{sub_fuerte['nombre']}** ({sub_fuerte['valor_0_100']:.1f}) "
            f"y la principal brecha actual está en **{sub_debil['nombre']}** ({sub_debil['valor_0_100']:.1f})."
        )
    m_frac = diag_fase2.get("metricas_fractales_uea") or {}
    if isinstance(m_frac, dict) and int(m_frac.get("n_fichas") or 0) > 0:
        txt_salud += (
            f" Calibrado con **{m_frac['n_fichas']} fichas fractales reales en PostGIS** "
            f"(D₂D={float(m_frac.get('d2d_promedio') or 0):.3f}, LAI={float(m_frac.get('lai_promedio') or 0):.2f})."
        )

    # Bloque Conectividad
    df_dpc = _normalizar_tabla_dpc(conn)
    extra_parche = ""
    if not df_dpc.empty:
        col_tot = next((c for c in ("dPC_total_pct", "dPC_total") if c in df_dpc.columns), None)
        col_id = next((c for c in ("parche_id", "patch_id") if c in df_dpc.columns), None)
        col_area = "area_ha" if "area_ha" in df_dpc.columns else None
        col_conn = next((c for c in ("dPC_connector_pct", "dPC_connector") if c in df_dpc.columns), None)
        if col_tot and col_id:
            top_row = df_dpc.sort_values(col_tot, ascending=False).iloc[0]
            extra_parche = (
                f" El nodo dominante (Parche #{int(top_row[col_id])}"
                + (f", {float(top_row[col_area]):,.1f} ha" if col_area else "")
                + f") concentra el **{float(top_row[col_tot]):.1f}%** de la conectividad total."
            )
            if col_conn:
                top_conn = df_dpc.sort_values(col_conn, ascending=False).iloc[0]
                if float(top_conn[col_conn]) >= 0.25:
                    extra_parche += (
                        f" El principal puente interno es el Parche #{int(top_conn[col_id])} "
                        f"(dPC_connector = **{float(top_conn[col_conn]):.2f}%**)."
                    )

    txt_conect = (
        f"El grafo funcional (Saura & Torné, {n_parches} parches) arroja **ECA = {eca_ha:,.1f} ha** "
        f"(**PC = {pc_val:.5f}**), equivalente a una cohesión funcional del **{coh_pct:.1f}%**."
    )
    if dpc_tot is not None:
        txt_conect += (
            f" Evaluada dentro del anillo paisajístico ({uea_ctx.get('buffer_paisaje_m', 0):,.0f} m), "
            f"la UEA aporta **{dpc_tot:.2f}%** del PC del entorno (**dPC_connector = {dpc_conn:.2f}%**); "
            f"su pérdida restaría **{perd_eca_uea:,.1f} ha** de ECA al paisaje."
        )
    txt_conect += extra_parche

    # Bloque Biofísico y Contrafactual
    txt_bio = (
        f"**Sin el ecosistema (E1, pérdida {params_esc['pct_perdida_e1']:.0f}%):** se dejarían de regular "
        f"**{agua_perd_e1:,.0f} m³/año** de agua, la erosión exportada saltaría de **{sed_e0_ha:.2f}** a "
        f"**{sed_e1_ha:.2f} ton/ha/año** (+{sed_evit_e1:,.0f} ton/año de carga adicional hacia acueductos/embalses) "
        f"y se emitiría un *shock* de **{shock_carb_t:,.0f} tCO₂e**. "
        f"**Con expansión y corredores (E3, +{ha_rest_e3:,.1f} ha):** se ganan **+{agua_gan_e3:,.0f} m³/año** regulados, "
        f"se evitan **{deltas['E3_vs_E0']['delta_sedimento_evitado_ton_yr']:,.1f} ton/año** de sedimentos y la captura "
        f"sube a **{e3_b['carbono_captura_tco2_yr']:,.1f} tCO₂e/año**."
    )
    if regimen in ("urbano", "periurbano"):
        txt_bio += (
            f" En microclima urbano, la cobertura actual aporta **-{e0_b['enfriamiento_urbano_delta_c']:.2f} °C** "
            f"frente a superficie impermeable (subiendo hasta **-{e3_b['enfriamiento_urbano_delta_c']:.2f} °C** en E3)."
        )

    # Bloque Financiero Plural
    flujo_cons = float(vb_all["conservador"]["E0_actual"]["flujo_anual_total_usd_yr"])
    flujo_cent = float(vb_all["central"]["E0_actual"]["flujo_anual_total_usd_yr"])
    flujo_soc = float(vb_all["social_climatico"]["E0_actual"]["flujo_anual_total_usd_yr"])
    txt_fin = (
        f"En banda **{banda_lbl}**, el activo produce **{_fmt_usd(flujo_e0)}/año** (**${flujo_ha:,.0f}/ha/año**) "
        f"con un **VAN a {horizonte} años ({tasa_desc:.1f}%) de {_fmt_usd(van_e0)}**. "
        f"El rango plural IPBES va de **{_fmt_usd(flujo_cons)}/año** (Conservador) a **{_fmt_usd(flujo_soc)}/año** (Social-Climático). "
        f"El daño evitado por conservar (E1) alcanza **{_fmt_usd(dano_van_e1)}** (incluyendo {_fmt_usd(shock_carb_usd)} por emisión de carbono). "
        f"En intervención: **E2 (Salud)** rinde **+{_fmt_usd(gan_e2_yr)}/año** (BCR **{bcr_e2:.2f}x**) y "
        f"**E3 (Expansión+Conectividad)** rinde **+{_fmt_usd(gan_e3_yr)}/año** (BCR **{bcr_e3:.2f}x**"
        + (f", payback **{payback_e3} años**" if payback_e3 is not None else "")
        + ")."
    )
    if bcr_e3 < 1.0 and bcr_e3_soc >= 1.0:
        txt_fin += (
            f" *Nota de sensibilidad:* aunque en banda {banda_activa} el BCR de E3 es < 1.0x, "
            f"al incorporar el Costo Social del Carbono (banda Social-Climática) el proyecto es rentable "
            f"(BCR **{bcr_e3_soc:.2f}x**, payback **{pb_e3_soc} años**)."
        )

    # ------------------------------------------------------------------
    # 3. AUDITORÍA TÉCNICA Y ALERTAS CONTEXTUALES EN VIVO
    # ------------------------------------------------------------------
    mono_ok = (
        e1_b["agua_regulada_m3_yr"] <= e0_b["agua_regulada_m3_yr"] <= e2_b["agua_regulada_m3_yr"] <= e3_b["agua_regulada_m3_yr"]
        and e1_b["indice_salud_0_100"] <= e0_b["indice_salud_0_100"] <= e2_b["indice_salud_0_100"] <= e3_b["indice_salud_0_100"]
        and vb["E1_perdida"]["flujo_anual_total_usd_yr"] <= vb["E0_actual"]["flujo_anual_total_usd_yr"] <= vb["E2_mejora_salud"]["flujo_anual_total_usd_yr"] <= vb["E3_expansion_conectividad"]["flujo_anual_total_usd_yr"]
    )
    auditoria_filas = [
        {
            "Verificación": "Fidelidad espacial (Vector UEA vs. Raster)",
            "Resultado": f"{area_vec:,.2f} ha vs. {area_ras:,.2f} ha (Δ {diff_area_pct:.2f}%)",
            "Estado": "✅ Exacta" if diff_area_pct <= 2.0 else ("⚠️ Moderada" if diff_area_pct <= 8.0 else "❗ Revisar máscara"),
        },
        {
            "Verificación": "Monotonicidad física y económica (E1 ≤ E0 ≤ E2 ≤ E3)",
            "Resultado": f"Salud {e1_b['indice_salud_0_100']:.1f} → {e0_b['indice_salud_0_100']:.1f} → {e2_b['indice_salud_0_100']:.1f} → {e3_b['indice_salud_0_100']:.1f}",
            "Estado": "✅ Consistente" if mono_ok else "⚠️ Revisar parámetros",
        },
        {
            "Verificación": "Exportación de sedimentos (realismo andino)",
            "Resultado": f"E0: {sed_e0_ha:.2f} t/ha/a · E1: {sed_e1_ha:.2f} t/ha/a",
            "Estado": "✅ En rango" if (sed_e0_ha <= 40.0 and sed_e1_ha >= sed_e0_ha) else "⚠️ Atípico",
        },
        {
            "Verificación": "Completitud empírica de capas (SEEA-EA Cuenta 2)",
            "Resultado": f"{comp_pct:.0f}% ({len(subs_activos)}/{max(1, len(sub_list))} subíndices activos)",
            "Estado": "✅ Alta" if comp_pct >= 75.0 else ("ℹ️ Media" if comp_pct >= 50.0 else "⚠️ Referencial"),
        },
    ]

    recomendaciones: List[str] = []
    if subs_faltantes:
        recomendaciones.append(
            f"Para elevar la completitud empírica por encima de {comp_pct:.0f}%, falta activar: {', '.join(subs_faltantes)}."
        )
    if uea_ctx.get("tipo_uea") in ("predio_individual", "portafolio_predios") and float(uea_ctx.get("buffer_paisaje_m") or 0.0) <= 0.0:
        recomendaciones.append(
            "Activa un Anillo de Contexto Paisajístico de 1.500–2.000 m en el selector UEA superior para cuantificar "
            "el papel puente (dPC_connector) de estos predios frente a los bosques vecinos."
        )
    # Detectar cuerpos de agua en tabla_extension si existen
    tabla_ext = ext.get("tabla_extension") or ext.get("por_clase") or []
    if isinstance(tabla_ext, list):
        ha_agua_cuerpo = sum(
            float(r.get("hectareas", 0.0))
            for r in tabla_ext
            if isinstance(r, dict) and "agua" in str(r.get("cobertura", "")).lower()
        )
        if ha_agua_cuerpo > 0.5 and "resumen_grupos_ha" not in ext:
            recomendaciones.append(
                f"La UEA contiene {ha_agua_cuerpo:,.1f} ha de cuerpos de agua; ten en cuenta que el área restaurable "
                f"efectiva de tierra firme se concentra en pastos y suelos degradados."
            )
    if pct_nat >= 80.0 and salud_val >= 80.0:
        recomendaciones.append(
            "Al estar cerca del óptimo ecológico, la mayor rentabilidad social proviene de asegurar la permanencia "
            "del bosque (PSA / conservación preventiva) más que de expansión de área."
        )

    minuta_md = (
        f"### Síntesis Ejecutiva SEEA-EA — {nombre_uea}\n"
        f"- **Veredicto ({veredicto['titulo']}):** {veredicto['resumen']}\n"
        f"- **Estado y Salud:** {txt_salud.replace('**', '')}\n"
        f"- **Conectividad Funcional:** {txt_conect.replace('**', '')}\n"
        f"- **Balance Biofísico:** {txt_bio.replace('**', '')}\n"
        f"- **Valoración Plural ({banda_lbl}):** {txt_fin.replace('**', '')}\n"
    )

    return {
        "veredicto": veredicto,
        "bloques": [
            {"titulo": "1. Estado del Activo y Salud Ecosistémica", "texto": txt_salud, "acento": "#15803d"},
            {"titulo": "2. Conectividad Funcional y Rol en el Paisaje", "texto": txt_conect, "acento": "#2563eb"},
            {"titulo": "3. Balance Biofísico y Costo de la Inacción", "texto": txt_bio, "acento": "#d97706"},
            {"titulo": "4. Lectura Financiera Plural (IPBES / VAN / BCR)", "texto": txt_fin, "acento": "#0f766e"},
        ],
        "auditoria_filas": auditoria_filas,
        "recomendaciones": recomendaciones,
        "minuta_markdown": minuta_md,
    }


def _render_panel_analisis_ejecutivo(analisis: Dict[str, Any]) -> None:
    """Renderiza en Streamlit la caja interactiva de lectura ejecutiva y auditoría en vivo."""
    import streamlit as st

    ver = analisis["veredicto"]
    st.markdown("---")
    st.markdown("### 🧠 Análisis Ejecutivo e Interpretación Estratégica (En Vivo)")
    st.caption(
        "Lectura determinística generada automáticamente a partir de los números, escenarios y palancas activas "
        "(se recalcula al instante al cambiar de territorio, predio, banda IPBES o sliders E1–E3)."
    )

    # Banner de Veredicto Estratégico siempre visible
    st.markdown(
        f'<div style="background:{ver["bg"]};border:1px solid {ver["acento"]}44;border-left:5px solid {ver["acento"]};'
        f'border-radius:8px;padding:14px 16px;margin-bottom:12px;">'
        f'<div style="font-size:0.95rem;font-weight:700;color:{ver["acento"]};margin-bottom:5px;">'
        f'{ver["icono"]} {_esc(ver["titulo"])}</div>'
        f'<div style="font-size:0.89rem;color:#0f172a;line-height:1.5;">{_esc(ver["resumen"])}</div>'
        f'</div>',
        unsafe_allow_html=True,
    )

    tab_sint, tab_aud, tab_copy = st.tabs([
        "📌 Síntesis Estratégica (4 Pilares)",
        "⚖️ Auditoría Técnica y Recomendaciones",
        "📋 Texto Copiable para Informes / Actas",
    ])

    with tab_sint:
        b = analisis["bloques"]
        c_b1, c_b2 = st.columns(2)
        for idx, blk in enumerate(b):
            col_dest = c_b1 if idx % 2 == 0 else c_b2
            with col_dest:
                st.markdown(
                    f'<div style="border:1px solid #e2e8f0;border-top:3px solid {blk["acento"]};border-radius:8px;'
                    f'padding:12px 14px;background:#ffffff;margin-bottom:10px;">'
                    f'<div style="font-size:0.86rem;font-weight:700;color:{blk["acento"]};margin-bottom:6px;">'
                    f'{_esc(blk["titulo"])}</div></div>',
                    unsafe_allow_html=True,
                )
                st.markdown(blk["texto"].replace("$", r"\$"))

    with tab_aud:
        st.dataframe(pd.DataFrame(analisis["auditoria_filas"]), width="stretch", hide_index=True)
        if analisis["recomendaciones"]:
            st.markdown("**Acciones sugeridas para fortalecer el diagnóstico:**")
            for rec in analisis["recomendaciones"]:
                st.markdown(f"- {rec}")

    with tab_copy:
        st.caption("Usa el ícono de copiar en la esquina superior derecha para pegar este resumen en informes, correos o actas.")
        st.code(analisis["minuta_markdown"], language="markdown")


# ==============================================================================
# 2. GENERADOR DE FICHA EJECUTIVA IMPRIMIBLE (HTML AUTOCONTENIDO -> PDF)
# ==============================================================================
def construir_ficha_html_seea(
    uea_ctx: Dict[str, Any],
    diag_fase2: Dict[str, Any],
    val_fase3: Dict[str, Any],
    banda_activa: str = "central",
) -> str:
    """
    Genera un informe ejecutivo autocontenido HTML/CSS optimizado para
    impresión a PDF (`@media print`), con las 5 Cuentas SEEA-EA y escenarios E0–E3.
    """
    ext, conn, salud = _extraer_bloques_fase2(diag_fase2)
    meta = val_fase3["metadatos"]
    eb = val_fase3["escenarios_biofisicos"]
    vb = val_fase3["valoracion_por_banda"][banda_activa]
    imp = val_fase3["impactos_por_banda"][banda_activa]
    deltas = val_fase3["deltas_fisicos"]
    rc = val_fase3["resumen_ejecutivo_central"]

    fecha_hoy = datetime.now().strftime("%Y-%m-%d %H:%M")
    salud_val = float(salud.get("indice_salud_0_100", 0.0))
    salud_cat = str(salud.get("categoria_salud") or salud.get("categoria_estado") or "Evaluada")
    salud_col = str(salud.get("color_categoria") or salud.get("color_hex") or "#0f766e")
    comp_pct = salud.get("completitud_datos_pct")
    if comp_pct is None:
        comp_pct = float(salud.get("capas_empiricas_activas", 2)) * 20.0

    banda_lbl = {
        "conservador": "Conservador (Operativo / Mercado Base)",
        "central": "Central (Reposición + Alta Integridad)",
        "social_climatico": "Social-Climático (Costo Social del Carbono)",
    }.get(banda_activa, banda_activa)

    # Filas de subíndices de salud
    sub_rows_html = ""
    for s in _normalizar_subindices_salud(salud):
        v_str = f"{s['valor_0_100']:.1f} / 100" if s["valor_0_100"] is not None else "No disponible"
        sub_rows_html += (
            f"<tr><td>{_esc(s['nombre'])}</td><td><b>{v_str}</b></td>"
            f"<td>{s['peso']*100:.1f}%</td><td>{_esc(s['fuente'])}</td></tr>"
        )

    # Filas de la tabla comparativa E1 - E0 - E2 - E3
    esc_defs = [
        ("E1 — Pérdida / Degradación", "E1_perdida", "#b91c1c"),
        ("E0 — Estado Actual (Línea Base)", "E0_actual", "#0f766e"),
        ("E2 — Mejora de Salud", "E2_mejora_salud", "#2563eb"),
        ("E3 — Expansión y Conectividad", "E3_expansion_conectividad", "#15803d"),
    ]
    esc_rows_html = ""
    for lbl, k_esc, col_e in esc_defs:
        b = eb[k_esc]
        v = vb[k_esc]
        esc_rows_html += (
            f"<tr>"
            f"<td style='border-left:4px solid {col_e};font-weight:600;'>{_esc(lbl)}</td>"
            f"<td class='num'>{b['area_natural_ha']:,.1f} ha</td>"
            f"<td class='num'>{b['indice_salud_0_100']:.1f}</td>"
            f"<td class='num'>{b['ECA_ha']:,.1f} ha</td>"
            f"<td class='num'>{b['agua_regulada_m3_yr']:,.0f}</td>"
            f"<td class='num'>{b['sedimento_exportado_ton_yr']:,.1f}</td>"
            f"<td class='num'>{b['carbono_captura_tco2_yr']:,.1f}</td>"
            f"<td class='num'><b>${v['flujo_anual_total_usd_yr']:,.0f}</b></td>"
            f"<td class='num'><b>${v['van_activo_usd']:,.0f}</b></td>"
            f"</tr>"
        )

    # Filas de valoración plural (3 bandas)
    bandas_rows = ""
    for b_key, b_nom in [
        ("conservador", "Conservador (Operativo / PSA)"),
        ("central", "Central (Reposición + Integridad)"),
        ("social_climatico", "Social-Climático (SCC Rennert et al.)"),
    ]:
        v_b = val_fase3["valoracion_por_banda"][b_key]["E0_actual"]
        i_b = val_fase3["impactos_por_banda"][b_key]
        bandas_rows += (
            f"<tr>"
            f"<td><b>{_esc(b_nom)}</b></td>"
            f"<td class='num'>${v_b['flujo_anual_total_usd_yr']:,.0f}/año</td>"
            f"<td class='num'>${v_b['van_activo_usd']:,.0f}</td>"
            f"<td class='num'>${i_b['E1_dano_total_van_usd']:,.0f}</td>"
            f"<td class='num'>{i_b['E2_bcr']:.2f}x</td>"
            f"<td class='num'>{i_b['E3_bcr']:.2f}x</td>"
            f"</tr>"
        )

    analisis_live = generar_analisis_ejecutivo_seea(
        uea_ctx=uea_ctx,
        diag_fase2=diag_fase2,
        val_fase3=val_fase3,
        banda_activa=banda_activa,
    )
    ver_html = analisis_live["veredicto"]
    veredicto_box_html = (
        f"<div class='callout' style='background:{ver_html['bg']};border-left-color:{ver_html['acento']};'>"
        f"<b>{_esc(ver_html['icono'])} {_esc(ver_html['titulo'])}:</b> {_esc(ver_html['resumen'])}</div>"
    )
    bloques_html = "".join(
        f"<li><b>{_esc(bl['titulo'])}:</b> {_esc(bl['texto'].replace('**', '').replace('*', ''))}</li>"
        for bl in analisis_live["bloques"]
    )
    enfr_note = ""
    if meta["regimen"] in ("urbano", "periurbano"):
        enfr_note = (
            f"<div class='callout'><b>Regulación Térmica Urbana (InVEST Urban Cooling):</b> "
            f"La cobertura verde actual mitiga la isla de calor en <b>{eb['E0_actual']['enfriamiento_urbano_delta_c']:.2f} °C</b>. "
            f"Perderla (E1) elevaría la temperatura local en <b>{abs(deltas['E1_vs_E0']['delta_enfriamiento_c']):.2f} °C</b>; "
            f"expandirla (E3) aporta <b>+{deltas['E3_vs_E0']['delta_enfriamiento_c']:.2f} °C</b> adicionales de enfriamiento.</div>"
        )

    return f"""<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="utf-8" />
<title>Ficha Ejecutiva SEEA-EA — {_esc(meta['nombre_uea'])}</title>
<style>
  @page {{ size: A4; margin: 14mm; }}
  body {{ font-family: 'Segoe UI', Roboto, Arial, sans-serif; color: #0f172a; margin: 0; padding: 20px; background: #f8fafc; }}
  .sheet {{ max-width: 1020px; margin: 0 auto; background: #fff; padding: 28px 34px; border-radius: 10px; box-shadow: 0 2px 12px rgba(15,23,42,0.08); }}
  .hdr {{ display: flex; justify-content: space-between; align-items: flex-start; border-bottom: 3px solid #0f766e; padding-bottom: 14px; margin-bottom: 18px; }}
  .hdr h1 {{ margin: 0; font-size: 1.45rem; color: #0f172a; }}
  .hdr .sub {{ color: #475569; font-size: 0.88rem; margin-top: 4px; }}
  .badge {{ background: #ecfdf5; color: #065f46; border: 1px solid #a7f3d0; padding: 5px 10px; border-radius: 6px; font-size: 0.78rem; font-weight: 700; text-align: right; }}
  .grid4 {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 12px; margin-bottom: 18px; }}
  .card {{ border: 1px solid #e2e8f0; border-left: 4px solid #0f766e; border-radius: 7px; padding: 10px 12px; background: #ffffff; }}
  .card .k {{ font-size: 0.70rem; text-transform: uppercase; letter-spacing: 0.04em; color: #475569; font-weight: 700; }}
  .card .v {{ font-size: 1.22rem; font-weight: 700; color: #0f172a; margin-top: 3px; }}
  .card .d {{ font-size: 0.76rem; color: #64748b; margin-top: 2px; }}
  h2 {{ font-size: 1.05rem; color: #0f766e; border-bottom: 1px solid #e2e8f0; padding-bottom: 4px; margin: 20px 0 10px 0; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 0.82rem; margin-bottom: 14px; }}
  th, td {{ border: 1px solid #e2e8f0; padding: 6px 8px; text-align: left; }}
  th {{ background: #f1f5f9; color: #1e293b; font-weight: 700; }}
  td.num, th.num {{ text-align: right; font-variant-numeric: tabular-nums; }}
  .callout {{ background: #f0fdf4; border: 1px solid #bbf7d0; border-left: 4px solid #15803d; padding: 10px 12px; border-radius: 6px; font-size: 0.84rem; margin: 10px 0; }}
  .refs {{ font-size: 0.74rem; color: #475569; line-height: 1.5; border-top: 1px solid #e2e8f0; padding-top: 10px; margin-top: 18px; }}
  .btn-print {{ background: #0f766e; color: #fff; border: none; padding: 8px 16px; border-radius: 6px; cursor: pointer; font-weight: 600; margin-bottom: 14px; }}
  @media print {{ body {{ background: #fff; padding: 0; }} .sheet {{ box-shadow: none; padding: 0; }} .btn-print {{ display: none; }} }}
</style>
</head>
<body>
<div class="sheet">
  <button class="btn-print" onclick="window.print()">🖨️ Imprimir / Guardar como PDF</button>
  <div class="hdr">
    <div>
      <h1>Cuenta de Capital Natural y Valoración Contrafactual (SEEA-EA)</h1>
      <div class="sub"><b>UEA:</b> {_esc(meta['nombre_uea'])} · <b>Escala:</b> {_esc(meta['nivel_escala'])} · <b>Régimen:</b> {_esc(meta['regimen'].capitalize())} · <b>Zona de Vida:</b> {_esc(meta['zona_vida'])}</div>
      <div class="sub"><b>Área UEA:</b> {uea_ctx.get('area_ha', 0.0):,.2f} ha · <b>Banda seleccionada:</b> {_esc(banda_lbl)} · <b>Horizonte VAN:</b> {meta['horizonte_anios']} años ({meta['tasa_descuento_pct']}% desc.)</div>
    </div>
    <div class="badge">SIHCLI-POTER · CuencaVerde<br/>Generado: {_esc(fecha_hoy)}</div>
  </div>

  <div class="grid4">
    <div class="card" style="border-left-color:{salud_col};">
      <div class="k">Salud Ecosistémica (I_salud)</div>
      <div class="v">{salud_val:.1f} / 100</div>
      <div class="d">{_esc(salud_cat)} · Completitud {comp_pct:.0f}%</div>
    </div>
    <div class="card" style="border-left-color:#0f766e;">
      <div class="k">Valor Anual Actual (E0)</div>
      <div class="v">${vb['E0_actual']['flujo_anual_total_usd_yr']:,.0f}/año</div>
      <div class="d">VAN {meta['horizonte_anios']}a: ${vb['E0_actual']['van_activo_usd']:,.0f} USD</div>
    </div>
    <div class="card" style="border-left-color:#b91c1c;">
      <div class="k">Costo de Perderlo (E1 vs E0)</div>
      <div class="v">${imp['E1_dano_total_van_usd']:,.0f}</div>
      <div class="d">Daño VAN incl. {deltas['E1_vs_E0']['emision_carbono_shock_tco2']:,.0f} tCO₂e emitidas</div>
    </div>
    <div class="card" style="border-left-color:#15803d;">
      <div class="k">Retorno Expansión+Con. (E3)</div>
      <div class="v">+${imp['E3_ganancia_flujo_usd_yr']:,.0f}/año</div>
      <div class="d">BCR: {imp['E3_bcr']:.2f}x · Restaura {meta['parametros_escenarios']['ha_restauradas_e3']:,.1f} ha</div>
    </div>
  </div>

  {veredicto_box_html}
  {enfr_note}

  <h2>1. Cuenta de Condición y Conectividad Funcional (SEEA-EA Cuenta 2 · Saura &amp; Torné)</h2>
  <table>
    <thead><tr><th>Subíndice de Condición</th><th>Puntaje</th><th>Peso</th><th>Fuente de Datos</th></tr></thead>
    <tbody>{sub_rows_html}</tbody>
  </table>

  <h2>2. Comparativa Contrafactual E1 ← E0 → E2 → E3 (Flujos Físicos y Valoración)</h2>
  <table>
    <thead>
      <tr>
        <th>Escenario</th>
        <th class="num">Bosque/Verde</th>
        <th class="num">I_salud</th>
        <th class="num">ECA (ha)</th>
        <th class="num">Agua Reg. (m³/a)</th>
        <th class="num">Sed. Exp. (t/a)</th>
        <th class="num">Captura (tCO₂/a)</th>
        <th class="num">Flujo (USD/a)</th>
        <th class="num">VAN {meta['horizonte_anios']}a (USD)</th>
      </tr>
    </thead>
    <tbody>{esc_rows_html}</tbody>
  </table>

  <h2>3. Análisis de Sensibilidad Plural en 3 Bandas (Estándar IPBES / TNFD-LEAP)</h2>
  <table>
    <thead>
      <tr>
        <th>Banda de Valoración</th>
        <th class="num">Valor Actual E0</th>
        <th class="num">VAN Activo E0</th>
        <th class="num">Daño Total E1 (VAN)</th>
        <th class="num">BCR Salud (E2)</th>
        <th class="num">BCR Expansión (E3)</th>
      </tr>
    </thead>
    <tbody>{bandas_rows}</tbody>
  </table>

  <h2>4. Lectura Ejecutiva Integrada (Generada en Vivo)</h2>
  <ul style='font-size:0.82rem;line-height:1.5;padding-left:18px;margin-top:6px;'>{bloques_html}</ul>

  <div class="refs">
    <b>Marco Científico y Referencias Metodológicas:</b>
    UN SEEA-EA (2021) <i>System of Environmental-Economic Accounting — Ecosystem Accounting</i>;
    Saura &amp; Pascual-Hortal (2007) / Saura &amp; Torné (2009) / Saura &amp; Rubio (2010) <i>Probabilidad de Conectividad (PC, ECA, dPC)</i>;
    Jaeger (2000) <i>Effective Mesh Size</i>;
    Natural Capital Project <i>InVEST (SDR, Seasonal Water Yield, Urban Cooling)</i>;
    Aston (1979) &amp; Gash (1979) <i>Intercepción del dosel</i>;
    Álvarez et al. (2012) &amp; Chave et al. (2014) <i>Biomasa y Carbono tropical</i>;
    IPBES (2022) <i>Methodological Assessment on Diverse Values of Nature</i>;
    Rennert et al. (2022, Nature) <i>Social Cost of Carbon</i>;
    TNFD-LEAP (2023) <i>Nature-Related Risk Assessment</i>.
  </div>
</div>
</body>
</html>"""


# ==============================================================================
# 3. RENDERIZADOR PRINCIPAL EN STREAMLIT (PILAR EJECUTIVO SEEA-EA)
# ==============================================================================
def render_tablero_seea_ea(
    gdf_aleph: Any,
    nombre_aleph: str,
    nivel_aleph: str,
    path_cov: Optional[str],
    path_dem: Optional[str] = None,
    path_ppt: Optional[str] = None,
    gdf_predios_externo: Any = None,
    zona_vida_default: str = "bh-MB",
) -> None:
    """
    Orquesta la interfaz completa del Pilar Ejecutivo SEEA-EA en 04_🍃_Biodiversidad.py:
      1. Selector Universal de UEA (Fase 1).
      2. Diagnóstico de Extensión, Salud y Conectividad PC/ECA/dPC (Fase 2).
      3. Simulador Contrafactual E0–E3 y Valoración Plural en 3 bandas (Fase 3).
      4. Ficha Imprimible HTML -> PDF y exportación JSON.
    """
    import streamlit as st
    from modules import land_cover as lc
    from modules import seea_condition_engine as sce
    from modules import seea_valuation_engine as sve
    from modules.uea_selector import render_selector_uea

    st.subheader("🧭 Contabilidad de Capital Natural y Evaluación Contrafactual (SEEA-EA)")
    st.caption(
        "Marco científico integrado: **UN SEEA-EA (2021)** · **Conectividad Funcional Saura & Torné (PC / ECA / dPC)** · "
        "**InVEST (Agua, Sedimentos, Carbono y Clima Urbano)** · **Valoración Plural IPBES & TNFD-LEAP**."
    )

    # ------------------------------------------------------------------
    # PASO 1: SELECTOR UNIVERSAL DE UEA (FASE 1)
    # ------------------------------------------------------------------
    uea_ctx = render_selector_uea(
        gdf_aleph=gdf_aleph,
        nombre_aleph=nombre_aleph,
        nivel_aleph=nivel_aleph,
        gdf_predios_externo=gdf_predios_externo,
        key_prefix="seea_uea",
    )

    if not uea_ctx or not uea_ctx.get("valido"):
        st.info("Selecciona o delimita una Unidad Espacial de Análisis (UEA) arriba para iniciar la Contabilidad SEEA-EA.")
        return

    if not path_cov or not os.path.exists(path_cov):
        st.error("⚠️ No se encuentra disponible el raster de coberturas (`Cob2026_Actualizada.tif`) para ejecutar el motor SEEA-EA.")
        return

    st.markdown("---")

    # ------------------------------------------------------------------
    # PASO 2: CALIBRACIÓN DE CAPAS EMPÍRICAS Y EJECUCIÓN DE FASE 2
    # ------------------------------------------------------------------
    gdf_uea = uea_ctx["gdf_uea"]
    uea_sig_str = f"{uea_ctx['nombre']}|{uea_ctx['area_ha']}|{uea_ctx['buffer_paisaje_m']}|{uea_ctx['n_unidades']}"
    uea_hash = hashlib.md5(uea_sig_str.encode("utf-8")).hexdigest()[:12]

    with st.expander("🔬 Calibración Empírica (PostGIS Fractal, GBIF, Ripario y Sentinel-2 GEE)", expanded=False):
        c_cal1, c_cal2, c_cal3, c_cal4 = st.columns(4)
        usar_postgis_fractal = c_cal1.checkbox(
            "Cruzar fichas fractales PostGIS",
            value=True,
            key="seea_chk_fractal",
            help="Lee D₂D, Da Vinci y LAI reales de fichas_fractales_vegetales dentro de la UEA.",
        )
        usar_gbif_mem = c_cal2.checkbox(
            "Inyectar diversidad GBIF (Pilar 1)",
            value=True,
            key="seea_chk_gbif",
            help="Si ya escaneaste GBIF en el Pilar 1, incorpora Shannon, Pielou y Chao1.",
        )
        usar_ripario_mem = c_cal3.checkbox(
            "Inyectar integridad riparia (Pilar 3)",
            value=True,
            key="seea_chk_ripario",
            help="Usa el porcentaje de bosque ripario calculado en Ecología del Paisaje si está disponible.",
        )
        usar_gee = c_cal4.checkbox(
            "Consultar NDVI Sentinel-2 (GEE)",
            value=False,
            key="seea_chk_gee",
            help="Consulta perezosa a Google Earth Engine (puede tardar 5-15 segundos).",
        )

        # Estimar clima y topografía desde rasters si existen (cacheado por hash UEA)
        clim_key = f"seea_clim_{uea_hash}"
        if clim_key not in st.session_state:
            st.session_state[clim_key] = _estimar_ppt_y_pendiente_raster(gdf_uea, path_ppt, path_dem)
        ppt_est, pend_est, origen_clim = st.session_state[clim_key]

        c_geo1, c_geo2, c_geo3 = st.columns(3)
        opciones_zv = ["bh-MB", "bmh-MB", "bh-PM", "bmh-PM", "bp-PM", "bh-T", "bs-T", "bmh-M"]
        idx_zv = next((i for i, z in enumerate(opciones_zv) if z.lower() in str(zona_vida_default).lower()), 0)
        zv_sel = c_geo1.selectbox("Zona de Vida (Holdridge):", opciones_zv, index=idx_zv, key="seea_zv_sel")
        ppt_in = c_geo2.number_input(
            f"Precipitación media (mm/año · {origen_clim}):",
            min_value=400.0,
            max_value=8000.0,
            value=float(ppt_est),
            step=50.0,
            key=f"seea_ppt_{uea_hash}",
        )
        pend_in = c_geo3.slider(
            "Pendiente media del terreno (%):",
            min_value=1.0,
            max_value=55.0,
            value=float(pend_est),
            step=0.5,
            key=f"seea_pend_{uea_hash}",
        )

    cache_key = f"{uea_hash}|{usar_postgis_fractal}|{usar_gbif_mem}|{usar_ripario_mem}|{usar_gee}"
    recalcular = st.button(
        "🚀 Ejecutar / Actualizar Diagnóstico SEEA-EA (Extensión, Salud y Conectividad)",
        type="primary",
        key="seea_btn_run",
        width="stretch",
    )

    if recalcular or st.session_state.get("seea_diag_cache_key") != cache_key:
        with st.spinner("Calculando Cuentas SEEA-EA (fragmentación, grafo Saura & Torné y salud ecosistémica)..."):
            m_frac = None
            if usar_postgis_fractal:
                try:
                    m_frac = sce.resumir_fichas_fractales_en_uea(
                        gdf_uea=gdf_uea,
                        nombre_territorio=nombre_aleph if uea_ctx["tipo_uea"] == "territorio_aleph" else None,
                    )
                except Exception:
                    m_frac = None

            m_gbif = _extraer_metricas_gbif_sesion(st.session_state, uea_ctx["nombre"]) if usar_gbif_mem else None

            rip_pct = None
            if usar_ripario_mem and st.session_state.get("buffer_m_ripario") is not None:
                ha_def = float(st.session_state.get("ha_deficit_ripario", 0.0))
                area_u = max(1.0, float(uea_ctx["area_ha"]))
                rip_pct = float(np.clip(100.0 - (ha_def / (area_u * 0.15) * 100.0), 5.0, 98.0))

            m_gee = _llamar_gee_seguro(gdf_uea) if usar_gee else None

            try:
                diag = sce.ejecutar_diagnostico_seea_desde_raster(
                    gdf_uea=gdf_uea,
                    path_cov=path_cov,
                    nivel_escala=uea_ctx["nivel_escala"],
                    leyenda=lc.LAND_COVER_LEGEND,
                    homologar_fn=lc.homologar_leyenda_satelite,
                    incluir_buffer_paisaje=bool(uea_ctx["buffer_paisaje_m"] > 0),
                    buffer_paisaje_m=float(uea_ctx["buffer_paisaje_m"]),
                    max_dim_px=650,
                    integridad_riparia_pct=rip_pct,
                    metricas_fractales_uea=m_frac,
                    metricas_biodiv_gbif=m_gbif,
                    metricas_satelitales_gee=m_gee,
                )
                # Conservar explícitamente el resumen fractal para Fase 3
                if m_frac and "metricas_fractales_uea" not in diag:
                    diag["metricas_fractales_uea"] = m_frac
                st.session_state["seea_diag_cache"] = diag
                st.session_state["seea_diag_cache_key"] = cache_key
            except Exception as exc:
                st.error(f"Error ejecutando el motor SEEA-EA sobre la UEA: {exc}")
                return

    diag = st.session_state.get("seea_diag_cache")
    if not diag:
        st.info("Haz clic en el botón superior para ejecutar el diagnóstico SEEA-EA.")
        return

    ext, conn, salud = _extraer_bloques_fase2(diag)

    # ------------------------------------------------------------------
    # PASO 3: VISUALIZACIÓN DE CUENTAS 1 Y 2 (EXTENSIÓN, SALUD Y CONECTIVIDAD)
    # ------------------------------------------------------------------
    st.markdown("### 1. Cuentas de Extensión, Salud ($I_{\\text{salud}}$) y Conectividad Funcional ($PC / ECA$)")

    salud_score = float(salud.get("indice_salud_0_100", 0.0))
    salud_cat = str(salud.get("categoria_salud") or salud.get("categoria_estado") or "Evaluada")
    salud_color = str(salud.get("color_categoria") or salud.get("color_hex") or ("#15803d" if salud_score >= 80 else "#0f766e" if salud_score >= 60 else "#d97706" if salud_score >= 40 else "#b91c1c"))
    comp_pct = salud.get("completitud_datos_pct")
    if comp_pct is None:
        comp_pct = float(salud.get("capas_empiricas_activas", 2)) * 20.0

    col_g1, col_g2 = st.columns([1.05, 1.95])
    with col_g1:
        fig_gauge = go.Figure(
            go.Indicator(
                mode="gauge+number",
                value=salud_score,
                number={"suffix": " / 100", "font": {"size": 30}},
                title={"text": f"<b>Índice de Salud SEEA-EA</b><br><span style='font-size:12px;color:#475569'>{salud_cat}</span>"},
                gauge={
                    "axis": {"range": [0, 100], "tickwidth": 1},
                    "bar": {"color": salud_color},
                    "steps": [
                        {"range": [0, 20], "color": "#fee2e2"},
                        {"range": [20, 40], "color": "#ffedd5"},
                        {"range": [40, 60], "color": "#fef3c7"},
                        {"range": [60, 80], "color": "#ccfbf1"},
                        {"range": [80, 100], "color": "#dcfce7"},
                    ],
                },
            )
        )
        fig_gauge.update_layout(height=250, margin=dict(l=18, r=18, t=55, b=10))
        st.plotly_chart(fig_gauge, width="stretch")
        reg_raw = diag.get("regimen")
        reg_lbl = reg_raw.get("regimen") if isinstance(reg_raw, dict) else (reg_raw or uea_ctx["regimen_sugerido"])
        st.caption(f"Completitud empírica de capas: **{comp_pct:.0f}%** · Régimen: **{reg_lbl}**.")

    with col_g2:
        sub_list = _normalizar_subindices_salud(salud)
        if sub_list:
            df_sub = pd.DataFrame(sub_list)
            df_sub_plot = df_sub.copy()
            df_sub_plot["val_plot"] = df_sub_plot["valor_0_100"].fillna(0.0)
            df_sub_plot["etq"] = df_sub_plot.apply(
                lambda r: f"{r['valor_0_100']:.1f}" if pd.notna(r["valor_0_100"]) else "N/D", axis=1
            )
            colores_bar = [
                "#0f766e" if (pd.notna(v) and v >= 60) else ("#d97706" if (pd.notna(v) and v >= 40) else ("#cbd5e1" if pd.isna(v) else "#dc2626"))
                for v in df_sub_plot["valor_0_100"]
            ]
            fig_sub = go.Figure(
                go.Bar(
                    y=df_sub_plot["nombre"],
                    x=df_sub_plot["val_plot"],
                    orientation="h",
                    marker_color=colores_bar,
                    text=df_sub_plot["etq"],
                    textposition="outside",
                    hovertext=df_sub_plot["fuente"],
                )
            )
            fig_sub.update_layout(
                title="Desglose Auditable de los 5 Subíndices de Salud (0–100)",
                xaxis=dict(range=[0, 112], title="Puntaje"),
                yaxis=dict(autorange="reversed"),
                height=280,
                margin=dict(l=10, r=25, t=40, b=20),
                plot_bgcolor="rgba(0,0,0,0)",
            )
            st.plotly_chart(fig_sub, width="stretch")

    # KPIs de Extensión y Conectividad
    pct_nat = float(ext.get("pct_natural_uea", ext.get("pct_natural", 0.0)))
    area_nat = float(ext.get("area_natural_uea_ha", ext.get("area_natural_ha", uea_ctx["area_ha"] * pct_nat / 100.0)))
    nucleo_pct = float(ext.get("ratio_nucleo_pct", ext.get("indice_area_nucleo_cai_pct", 0.0)))
    eca_ha = float(conn.get("ECA_ha", 0.0))
    pc_val = float(conn.get("PC", 0.0))
    n_parches = int(conn.get("n_nodos_grafo", conn.get("n_parches_evaluados", ext.get("num_parches_np", 0))))
    perd_uea = conn.get("impacto_perdida_uea") or conn.get("perdida_uea") or {}
    if not (isinstance(perd_uea, dict) and perd_uea.get("dPC_uea_total_pct") is not None):
        for _v_conn in conn.values():
            if isinstance(_v_conn, dict) and _v_conn.get("dPC_uea_total_pct") is not None:
                perd_uea = _v_conn
                break

    m1, m2, m3, m4 = st.columns(4)
    m1.markdown(
        _tarjeta_kpi_html(
            "Cobertura Natural (UEA)",
            f"{area_nat:,.1f} ha ({pct_nat:.1f}%)",
            f"Área núcleo interior: {nucleo_pct:.1f}%",
            "#15803d",
        ),
        unsafe_allow_html=True,
    )
    m2.markdown(
        _tarjeta_kpi_html(
            "Conectividad Funcional (ECA)",
            f"{eca_ha:,.1f} ha",
            f"PC = {pc_val:.5f} · {n_parches} parches en grafo",
            "#0f766e",
        ),
        unsafe_allow_html=True,
    )
    if isinstance(perd_uea, dict) and perd_uea.get("dPC_uea_total_pct") is not None:
        m3.markdown(
            _tarjeta_kpi_html(
                "Aporte Marginal de la UEA (dPC)",
                f"{float(perd_uea['dPC_uea_total_pct']):.2f}%",
                (
                    f"Puente (dPC_connector): {float(perd_uea.get('dPC_uea_connector_pct', 0.0)):.2f}% · "
                    f"Flujo: {float(perd_uea.get('dPC_uea_flux_pct', 0.0)):.2f}% · "
                    f"Pérdida ECA: -{float(perd_uea.get('perdida_ECA_ha', 0.0)):,.1f} ha"
                ),
                "#2563eb",
            ),
            unsafe_allow_html=True,
        )
    else:
        area_nat_ref = float(
            ext.get("area_natural_paisaje_ha")
            or ext.get("area_natural_total_ha")
            or area_nat
        ) if diag.get("buffer_paisaje_activo") else area_nat
        coh_pct = conn.get("ECA_sobre_natural_pct")
        if coh_pct is None:
            coh_pct = min(100.0, (eca_ha / area_nat_ref * 100.0)) if area_nat_ref > 0 else 0.0
        sub_coh = (
            "Cohesión en ventana ampliada (bosque continuo en borde de UEA)"
            if diag.get("buffer_paisaje_activo")
            else "Fracción del bosque conectada funcionalmente (ECA / Bosque)"
        )
        m3.markdown(
            _tarjeta_kpi_html(
                "Cohesión del Hábitat",
                f"{float(coh_pct):.1f}%",
                sub_coh,
                "#2563eb",
            ),
            unsafe_allow_html=True,
        )

    m_frac_act = diag.get("metricas_fractales_uea") or {}
    if isinstance(m_frac_act, dict) and int(m_frac_act.get("n_fichas") or 0) > 0:
        m4.markdown(
            _tarjeta_kpi_html(
                "Calibración Fractal (PostGIS)",
                f"D₂D = {float(m_frac_act.get('d2d_promedio') or 0.0):.3f}",
                f"{m_frac_act['n_fichas']} fichas reales · LAI = {float(m_frac_act.get('lai_promedio') or 0.0):.2f}",
                "#7c3aed",
            ),
            unsafe_allow_html=True,
        )
    else:
        m4.markdown(
            _tarjeta_kpi_html(
                "Calibración Biofísica",
                "Proxy Satelital",
                "Registra fichas fractales en Pilar 4 para calibrar LAI/D₂D",
                "#64748b",
            ),
            unsafe_allow_html=True,
        )

    # Detalles expandibles de coberturas y parches puente dPC
    df_cob = _normalizar_tabla_coberturas(ext)
    df_dpc = _normalizar_tabla_dpc(conn)
    if not df_cob.empty or not df_dpc.empty:
        c_det1, c_det2 = st.columns(2)
        with c_det1:
            if not df_cob.empty:
                with st.expander("📊 Ver Cuenta 1: Desglose de Coberturas (Hectáreas)", expanded=False):
                    st.dataframe(df_cob, width="stretch", hide_index=True)
        with c_det2:
            if not df_dpc.empty:
                with st.expander("🕸️ Ver Ranking de Parches Críticos y Puentes (dPC)", expanded=False):
                    st.dataframe(df_dpc.head(15), width="stretch", hide_index=True)

    st.markdown("---")

    # ------------------------------------------------------------------
    # PASO 4: MOTOR CONTRAFACTUAL E0–E3 Y VALORACIÓN PLURAL (FASE 3)
    # ------------------------------------------------------------------
    st.markdown("### 2. Simulador Contrafactual (E1 Pérdida ← E0 Actual → E2 Salud → E3 Expansión)")
    st.caption(
        "Mueve las palancas para medir instantáneamente el **costo de perder el ecosistema**, "
        "el **dividendo de mejorar su salud** y el **retorno financiero (BCR / Payback)** de restaurar y conectar."
    )

    p_c1, p_c2, p_c3 = st.columns([1.3, 1.1, 1.1])
    banda_sel_lbl = p_c1.radio(
        "Banda de Valoración Plural (IPBES):",
        ["Conservador", "Central (Recomendado)", "Social-Climático (SCC)"],
        index=1,
        horizontal=True,
        key="seea_banda_radio",
    )
    banda_key = (
        "conservador"
        if banda_sel_lbl.startswith("Conservador")
        else ("social_climatico" if banda_sel_lbl.startswith("Social") else "central")
    )
    horizonte_in = p_c2.slider("Horizonte VAN (años):", 5, 30, 20, step=5, key="seea_horizonte")
    tasa_desc_pct = p_c3.slider("Tasa de descuento anual (%):", 1.0, 10.0, 4.0, step=0.5, key="seea_tasa_desc")

    s_c1, s_c2, s_c3 = st.columns(3)
    pct_perd_e1 = s_c1.slider("📉 E1 — % Pérdida / conversión del hábitat:", 10, 100, 100, step=10, key="seea_e1_perd")
    mejora_e2_pts = s_c2.slider("🌿 E2 — Mejora de salud (+pts en I_salud):", 5, 40, 20, step=5, key="seea_e2_pts")
    pct_rest_e3 = s_c3.slider("🌳 E3 — % Área degradada/pastos a restaurar:", 0, 100, 50, step=10, key="seea_e3_rest")

    insumos_f3 = sve.extraer_insumos_desde_fase2(
        diagnostico_fase2=diag,
        uea_ctx=uea_ctx,
        precip_anual_mm=float(ppt_in),
        pendiente_media_pct=float(pend_in),
        zona_vida=zv_sel,
    )
    val_res = sve.ejecutar_valoracion_contrafactual_seea(
        insumos=insumos_f3,
        pct_perdida_e1=float(pct_perd_e1),
        mejora_salud_e2_pts=float(mejora_e2_pts),
        pct_restauracion_e3=float(pct_rest_e3),
        horizonte_anios=int(horizonte_in),
        tasa_descuento=float(tasa_desc_pct) / 100.0,
    )

    vb = val_res["valoracion_por_banda"][banda_key]
    imp = val_res["impactos_por_banda"][banda_key]
    eb = val_res["escenarios_biofisicos"]
    deltas = val_res["deltas_fisicos"]
    area_safe = max(0.01, eb["E0_actual"]["area_total_ha"])

    # 4 Tarjetas Ejecutivas de Valoración Contrafactual
    v1, v2, v3, v4 = st.columns(4)
    v1.markdown(
        _tarjeta_kpi_html(
            "Valor Anual Actual (E0)",
            f"{_fmt_usd(vb['E0_actual']['flujo_anual_total_usd_yr'])}/año",
            f"${vb['E0_actual']['flujo_anual_total_usd_yr']/area_safe:,.0f}/ha · VAN {horizonte_in}a: {_fmt_usd(vb['E0_actual']['van_activo_usd'])}",
            "#0f766e",
        ),
        unsafe_allow_html=True,
    )
    v2.markdown(
        _tarjeta_kpi_html(
            "Costo de NO Tenerlo (E1)",
            f"-{_fmt_usd(imp['E1_dano_total_van_usd'])}",
            f"Daño flujo: -{_fmt_usd(imp['E1_costo_perdida_flujo_usd_yr'])}/año + shock carbono ({deltas['E1_vs_E0']['emision_carbono_shock_tco2']:,.0f} tCO₂e)",
            "#b91c1c",
        ),
        unsafe_allow_html=True,
    )
    v3.markdown(
        _tarjeta_kpi_html(
            "Dividendo de Salud (E2)",
            f"+{_fmt_usd(imp['E2_ganancia_flujo_usd_yr'])}/año",
            f"Sin ampliar área · BCR: {imp['E2_bcr']:.2f}x (VAN +{_fmt_usd(imp['E2_ganancia_van_usd'])})",
            "#2563eb",
        ),
        unsafe_allow_html=True,
    )
    pb_txt = f"{imp['E3_payback_anios']} años" if imp["E3_payback_anios"] is not None else "N/D"
    v4.markdown(
        _tarjeta_kpi_html(
            "Expansión + Conectividad (E3)",
            f"+{_fmt_usd(imp['E3_ganancia_flujo_usd_yr'])}/año",
            f"Restaura {val_res['metadatos']['parametros_escenarios']['ha_restauradas_e3']:,.1f} ha · BCR: {imp['E3_bcr']:.2f}x · Payback: {pb_txt}",
            "#15803d",
        ),
        unsafe_allow_html=True,
    )

    # Gráficos comparativos: Desglose por servicio E1-E0-E2-E3 + Bandas Plurales IPBES
    cg1, cg2 = st.columns([1.45, 1.0])
    with cg1:
        esc_orden = [
            ("E1: Pérdida", "E1_perdida"),
            ("E0: Actual", "E0_actual"),
            ("E2: +Salud", "E2_mejora_salud"),
            ("E3: +Área y Con.", "E3_expansion_conectividad"),
        ]
        servicios_def = [
            ("Regulación Hídrica", "regulacion_hidrica_usd_yr", "#0284c7"),
            ("Retención de Sedimentos", "retencion_sedimentos_usd_yr", "#d97706"),
            ("Captura de Carbono", "captura_carbono_usd_yr", "#15803d"),
            ("Conectividad Funcional", "conectividad_funcional_usd_yr", "#7c3aed"),
        ]
        if val_res["metadatos"]["regimen"] in ("urbano", "periurbano"):
            servicios_def.extend([
                ("Enfriamiento Urbano", "enfriamiento_urbano_usd_yr", "#0d9488"),
                ("Control Pluvial Urbano", "control_escorrentia_urbana_usd_yr", "#4f46e5"),
            ])

        fig_esc = go.Figure()
        x_labels = [e[0] for e in esc_orden]
        for s_lbl, s_key, s_col in servicios_def:
            y_vals = [vb[e[1]][s_key] for e in esc_orden]
            if any(v > 0 for v in y_vals):
                fig_esc.add_trace(go.Bar(name=s_lbl, x=x_labels, y=y_vals, marker_color=s_col))

        fig_esc.update_layout(
            barmode="stack",
            title=f"Flujo Anual de Servicios Ecosistémicos por Escenario (USD/año · {banda_sel_lbl})",
            yaxis_title="USD / año",
            height=380,
            margin=dict(l=15, r=15, t=45, b=20),
            legend=dict(orientation="h", yanchor="bottom", y=-0.28, xanchor="center", x=0.5),
            plot_bgcolor="rgba(0,0,0,0)",
        )
        st.plotly_chart(fig_esc, width="stretch")

    with cg2:
        bandas_x = ["Conservador", "Central", "Social-Climático"]
        bandas_keys = ["conservador", "central", "social_climatico"]
        y_e0 = [val_res["valoracion_por_banda"][k]["E0_actual"]["flujo_anual_total_usd_yr"] for k in bandas_keys]
        y_e3 = [val_res["valoracion_por_banda"][k]["E3_expansion_conectividad"]["flujo_anual_total_usd_yr"] for k in bandas_keys]
        y_e1 = [val_res["valoracion_por_banda"][k]["E1_perdida"]["flujo_anual_total_usd_yr"] for k in bandas_keys]

        fig_bandas = go.Figure()
        fig_bandas.add_trace(go.Bar(name="E1 Pérdida", x=bandas_x, y=y_e1, marker_color="#ef4444"))
        fig_bandas.add_trace(go.Bar(name="E0 Actual", x=bandas_x, y=y_e0, marker_color="#0f766e"))
        fig_bandas.add_trace(go.Bar(name="E3 Expansión", x=bandas_x, y=y_e3, marker_color="#16a34a"))
        fig_bandas.update_layout(
            barmode="group",
            title="Rango Plural de Valoración IPBES (USD/año)",
            yaxis_title="USD / año",
            height=380,
            margin=dict(l=15, r=15, t=45, b=20),
            legend=dict(orientation="h", yanchor="bottom", y=-0.28, xanchor="center", x=0.5),
            plot_bgcolor="rgba(0,0,0,0)",
        )
        st.plotly_chart(fig_bandas, width="stretch")

    # Matriz Biofísica No Monetaria (Obligatoria bajo estándar IPBES)
    st.markdown("#### 📋 Cuenta Física Integrada (Indicadores Biofísicos No Monetarios — IPBES / SEEA-EA Cuenta 3)")
    filas_bio = []
    for lbl, k_esc in esc_orden:
        b = eb[k_esc]
        v = vb[k_esc]
        fila = {
            "Escenario": lbl,
            "Bosque/Verde (ha)": round(b["area_natural_ha"], 1),
            "Salud (0-100)": round(b["indice_salud_0_100"], 1),
            "ECA Conectado (ha)": round(b["ECA_ha"], 1),
            "Agua Regulada (m³/año)": round(b["agua_regulada_m3_yr"], 0),
            "Sedimento Exportado (t/año)": round(b["sedimento_exportado_ton_yr"], 1),
            "Stock Carbono (tCO₂e)": round(b["carbono_stock_tco2"], 0),
            "Captura (tCO₂e/año)": round(b["carbono_captura_tco2_yr"], 1),
            "Flujo (USD/año)": round(v["flujo_anual_total_usd_yr"], 0),
            f"VAN {horizonte_in}a (USD)": round(v["van_activo_usd"], 0),
        }
        if val_res["metadatos"]["regimen"] in ("urbano", "periurbano"):
            fila["Enfriamiento (°C)"] = round(b["enfriamiento_urbano_delta_c"], 2)
        filas_bio.append(fila)
    st.dataframe(pd.DataFrame(filas_bio), width="stretch", hide_index=True)

    # ------------------------------------------------------------------
    # PASO 4B: ANÁLISIS EJECUTIVO Y AUDITORÍA TÉCNICA EN VIVO
    # ------------------------------------------------------------------
    analisis_live = generar_analisis_ejecutivo_seea(
        uea_ctx=uea_ctx,
        diag_fase2=diag,
        val_fase3=val_res,
        banda_activa=banda_key,
    )
    _render_panel_analisis_ejecutivo(analisis_live)

    # ------------------------------------------------------------------
    # PASO 5: EXPORTACIÓN EJECUTIVA (HTML -> PDF + JSON AUDITABLE)
    # ------------------------------------------------------------------
    st.markdown("---")
    st.markdown("### 3. Exportación Ejecutiva (Ficha SEEA-EA Imprimible y Respaldo Auditable)")

    html_ficha = construir_ficha_html_seea(
        uea_ctx=uea_ctx,
        diag_fase2=diag,
        val_fase3=val_res,
        banda_activa=banda_key,
    )
    slug = "".join(ch if ch.isalnum() else "_" for ch in str(uea_ctx["nombre"])).strip("_")[:45] or "UEA"
    payload_export = {
        "generado_en": datetime.now().isoformat(),
        "uea": {
            k: v
            for k, v in uea_ctx.items()
            if k not in ("gdf_uea", "gdf_unidades", "gdf_buffer_paisaje")
        },
        "cuentas_condicion_fase2": {
            "extension": {k: v for k, v in ext.items() if k != "parches_grafo"},
            "conectividad": {k: v for k, v in conn.items() if not str(k).startswith("_")},
            "salud": salud,
        },
        "valoracion_contrafactual_fase3": val_res,
        "analisis_ejecutivo_en_vivo": analisis_live,
    }

    c_ex1, c_ex2 = st.columns(2)
    with c_ex1:
        st.download_button(
            "🖨️ Descargar Ficha Ejecutiva SEEA-EA (HTML → PDF)",
            data=html_ficha.encode("utf-8"),
            file_name=f"Ficha_SEEA_EA_{slug}.html",
            mime="text/html",
            key="seea_dl_html",
            width="stretch",
        )
    with c_ex2:
        st.download_button(
            "💾 Descargar Cuentas SEEA-EA Completas (JSON)",
            data=json.dumps(payload_export, ensure_ascii=False, indent=2, default=str).encode("utf-8"),
            file_name=f"Cuentas_SEEA_EA_{slug}.json",
            mime="application/json",
            key="seea_dl_json",
            width="stretch",
        )


# ==============================================================================
# 4. AUTODIAGNÓSTICO LOCAL (VALIDACIÓN HTML + NORMALIZADORES DEFENSIVOS)
# ==============================================================================
def _ejecutar_autodiagnostico_fase4() -> None:
    print("Ejecutando autodiagnóstico de seea_dashboard_ui.py (Fase 4)...")
    import sys
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    try:
        from modules import seea_valuation_engine as sve
    except ImportError:
        import seea_valuation_engine as sve

    diag_mock = {
        "regimen": "rural",
        "ext_res": {
            "area_uea_ha": 156.25,
            "pct_natural_uea": 42.0,
            "pct_urbano_uea": 1.5,
            "ratio_nucleo_pct": 74.2,
        },
        "conn_res": {
            "PC": 0.039216,
            "ECA_ha": 495.07,
            "n_nodos_grafo": 4,
            "perdida_uea": {
                "perdida_ECA_ha": 24.5,
                "dPC_uea_total_pct": 16.36,
                "dPC_uea_connector_pct": 12.42,
            },
        },
        "salud_res": {
            "indice_salud_0_100": 71.4,
            "categoria_salud": "Buena (Funcional)",
            "completitud_datos_pct": 80.0,
            "subindices": {
                "integridad_estructural": {"nombre": "Integridad Estructural", "valor_0_100": 74.0, "peso": 0.30, "fuente": "Cob2026"},
                "conectividad_funcional": {"nombre": "Conectividad (PC/ECA)", "valor_0_100": 68.5, "peso": 0.25, "fuente": "Saura & Torné"},
                "arquitectura_biofisica": {"nombre": "Arquitectura Fractal", "valor_0_100": 78.2, "peso": 0.15, "fuente": "PostGIS (n=3)"},
            },
        },
    }
    uea_mock = {"nombre": "Predio Puente Guarne", "nivel_escala": "Predio", "area_ha": 156.25, "regimen_sugerido": "rural"}
    ins = sve.extraer_insumos_desde_fase2(diag_mock, uea_ctx=uea_mock, precip_anual_mm=2300.0, pendiente_media_pct=22.0, zona_vida="bh-MB")
    val = sve.ejecutar_valoracion_contrafactual_seea(ins)
    html_out = construir_ficha_html_seea(uea_mock, diag_mock, val, banda_activa="central")

    assert "<!DOCTYPE html>" in html_out and "@media print" in html_out
    assert "Predio Puente Guarne" in html_out
    assert "71.4 / 100" in html_out
    print(f"  [Test 1 - Normalizador + HTML PDF] OK ({len(html_out):,} caracteres HTML)")
    print("Autodiagnóstico Fase 4 completado con éxito.")


if __name__ == "__main__":
    _ejecutar_autodiagnostico_fase4()