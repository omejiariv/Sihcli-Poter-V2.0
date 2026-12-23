# frontend/modules/seea_condition_engine.py
"""
Fase 2 — Motor Científico SEEA-EA de Extensión, Condición/Salud Ecosistémica
y Conectividad Funcional por Grafos (PC / ECA / dPC) para SIHCLI-POTER.

Fundamento metodológico:
- ONU SEEA-EA (2021): Cuentas de Extensión (ha) y Condición Ecosistémica (0–100).
- Saura & Pascual-Hortal (2007); Saura & Torné (2009): Índice de Probabilidad
  de Conectividad (PC), Área Conectada Equivalente (ECA) y descomposición exacta
  de importancia marginal dPC = dPC_intra + dPC_flux + dPC_connector.
- Laurance et al. (2007): Efecto de borde y proporción de área núcleo.
- Integración opcional con Google Earth Engine (Sentinel-2 NDVI y Landsat LST),
  GBIF/SiB y fichas fractales geolocalizadas en Supabase PostGIS.

Módulo determinístico puro (sin dependencia de Streamlit) para pruebas locales,
caché eficiente y acoplamiento directo con la Fase 3 (Valoración Contrafactual).
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd
from scipy import ndimage
from scipy.sparse.csgraph import dijkstra
from scipy.spatial import cKDTree


# ==============================================================================
# 1. DETECCIÓN DE RÉGIMEN TERRITORIAL Y PARÁMETROS POR ESCALA
# ==============================================================================
PALABRAS_NATURALES_DEFAULT = (
    "bosque",
    "vegetaci",
    "arbust",
    "paramo",
    "páramo",
    "humedal",
    "manglar",
    "herbazal",
    "natural",
    "secundari",
    "ripari",
)

PALABRAS_URBANAS_DEFAULT = (
    "urban",
    "construid",
    "artificial",
    "tejido",
    "infraestructura",
    "zonas industriales",
)


def detectar_regimen_territorial(
    nivel_escala: str,
    pct_urbano: float,
    area_total_ha: float,
) -> Dict[str, Any]:
    """
    Clasifica la Unidad Espacial de Análisis (UEA) en régimen urbano, periurbano
    o rural y define parámetros ecológicos adaptativos (profundidad de borde,
    distancia de dispersión base, tamaño mínimo de parche y buffer de paisaje).
    """
    esc = str(nivel_escala or "").upper().strip()
    es_escala_urbana = any(k in esc for k in ("BARRIO", "COMUNA", "CABECERA"))
    es_predial = any(k in esc for k in ("PREDIO", "PORTAFOLIO", "LOTE"))

    if es_escala_urbana or pct_urbano >= 45.0:
        regimen = "urbano"
        borde_m = 15.0
        d_disp_m = 300.0
        min_parche_ha = 0.15
        buffer_paisaje_m = 1000.0
    elif pct_urbano >= 15.0 or "CORREGIMIENTO" in esc:
        regimen = "periurbano"
        borde_m = 35.0
        d_disp_m = 600.0
        min_parche_ha = 0.50
        buffer_paisaje_m = 2000.0
    else:
        regimen = "rural"
        borde_m = 60.0
        if es_predial or area_total_ha <= 500.0:
            d_disp_m = 500.0
            min_parche_ha = 0.25
            buffer_paisaje_m = 2000.0
        elif area_total_ha <= 25000.0:
            d_disp_m = 800.0
            min_parche_ha = 1.0
            buffer_paisaje_m = 2500.0
        else:
            d_disp_m = 1200.0
            min_parche_ha = 5.0
            buffer_paisaje_m = 3000.0

    return {
        "regimen": regimen,
        "profundidad_borde_m": borde_m,
        "distancia_dispersion_m": d_disp_m,
        "min_parche_ha": min_parche_ha,
        "buffer_paisaje_m": buffer_paisaje_m,
    }


def identificar_ids_por_leyenda(
    leyenda: Optional[Dict[int, str]] = None,
    natural_fallback: Sequence[int] = (9,),
    urbano_fallback: Sequence[int] = (1, 2, 3, 4),
) -> Tuple[Tuple[int, ...], Tuple[int, ...]]:
    """Identifica IDs de coberturas naturales y urbanas desde LAND_COVER_LEGEND."""
    if not leyenda:
        return tuple(natural_fallback), tuple(urbano_fallback)

    nat_ids: List[int] = []
    urb_ids: List[int] = []
    for cid, nombre in leyenda.items():
        low = str(nombre).lower()
        if any(p in low for p in PALABRAS_NATURALES_DEFAULT) and "pasto" not in low:
            nat_ids.append(int(cid))
        if any(p in low for p in PALABRAS_URBANAS_DEFAULT):
            urb_ids.append(int(cid))

    return (
        tuple(sorted(set(nat_ids))) if nat_ids else tuple(natural_fallback),
        tuple(sorted(set(urb_ids))) if urb_ids else tuple(urbano_fallback),
    )


# ==============================================================================
# 2. CUENTA 1 (SEEA-EA): EXTENSIÓN, FRAGMENTACIÓN Y ESTRUCTURA DE PARCHES
# ==============================================================================
def analizar_extension_y_fragmentacion(
    cov_arr: np.ndarray,
    valid_mask: np.ndarray,
    pixel_size_m: float,
    natural_ids: Sequence[int] = (9,),
    urbano_ids: Sequence[int] = (1, 2, 3, 4),
    leyenda: Optional[Dict[int, str]] = None,
    profundidad_borde_m: float = 60.0,
    min_parche_ha: float = 0.5,
    max_parches_grafo: int = 60,
    uea_mask: Optional[np.ndarray] = None,
) -> Dict[str, Any]:
    """
    Calcula la Cuenta 1 SEEA-EA (extensión por clase, cobertura natural, área núcleo,
    efecto de borde, LPI, diversidad de Shannon del paisaje) y extrae los parches
    naturales principales con sus coordenadas de contorno para el grafo de conectividad.

    Si `uea_mask` se suministra (subconjunto de `valid_mask`), las estadísticas de
    extensión se reportan para la UEA exacta y cada parche se etiqueta con la fracción
    de área que cae dentro de la UEA (clave para evaluar predios dentro de un buffer).
    """
    px_area_m2 = float(pixel_size_m) ** 2
    px_area_ha = px_area_m2 / 10000.0
    mask_eval = (valid_mask & uea_mask) if uea_mask is not None else valid_mask

    n_valid_eval = int(np.count_nonzero(mask_eval))
    n_valid_paisaje = int(np.count_nonzero(valid_mask))
    if n_valid_eval == 0:
        return _resultado_extension_vacio()

    area_eval_ha = n_valid_eval * px_area_ha
    area_paisaje_ha = n_valid_paisaje * px_area_ha

    # Matriz de extensión por clase dentro de la UEA
    vals_eval = cov_arr[mask_eval]
    clases, conteos = np.unique(vals_eval[vals_eval > 0], return_counts=True)
    filas_ext: List[Dict[str, Any]] = []
    tot_clasif = int(conteos.sum()) if len(conteos) > 0 else 0

    for cid, cnt in zip(clases, conteos):
        ha = float(cnt * px_area_ha)
        pct = (float(cnt) / n_valid_eval) * 100.0
        nombre_c = leyenda.get(int(cid), f"Clase {int(cid)}") if leyenda else f"Clase {int(cid)}"
        es_nat = int(cid) in natural_ids
        es_urb = int(cid) in urbano_ids
        filas_ext.append(
            {
                "cov_id": int(cid),
                "cobertura": nombre_c,
                "hectareas": round(ha, 3),
                "porcentaje": round(pct, 2),
                "es_natural": es_nat,
                "es_urbano": es_urb,
            }
        )
    filas_ext.sort(key=lambda r: r["hectareas"], reverse=True)

    # Diversidad paisajística de Shannon (H_paisaje)
    if tot_clasif > 0 and len(conteos) > 1:
        p_c = conteos / float(tot_clasif)
        shannon_paisaje = float(-np.sum(p_c * np.log(p_c)))
        shannon_paisaje_norm = float(shannon_paisaje / math.log(len(conteos)))
    else:
        shannon_paisaje = 0.0
        shannon_paisaje_norm = 0.0

    # Máscaras binarias de hábitat natural y urbano
    mask_nat_paisaje = valid_mask & np.isin(cov_arr, list(natural_ids))
    mask_nat_eval = mask_eval & np.isin(cov_arr, list(natural_ids))
    mask_urb_eval = mask_eval & np.isin(cov_arr, list(urbano_ids))

    area_nat_eval_ha = float(np.count_nonzero(mask_nat_eval) * px_area_ha)
    area_nat_paisaje_ha = float(np.count_nonzero(mask_nat_paisaje) * px_area_ha)
    pct_nat_eval = (area_nat_eval_ha / area_eval_ha * 100.0) if area_eval_ha > 0 else 0.0
    pct_urb_eval = (float(np.count_nonzero(mask_urb_eval) * px_area_ha) / area_eval_ha * 100.0) if area_eval_ha > 0 else 0.0

    # Área núcleo (distancia euclidiana al borde >= profundidad_borde_m)
    dist_px = ndimage.distance_transform_edt(mask_nat_paisaje)
    dist_interno_m = np.maximum(0.0, dist_px - 0.5) * float(pixel_size_m)
    mask_nucleo_eval = mask_nat_eval & (dist_px > 1.0) & (dist_interno_m >= float(profundidad_borde_m))
    area_nucleo_ha = float(np.count_nonzero(mask_nucleo_eval) * px_area_ha)
    ratio_nucleo_pct = (area_nucleo_ha / area_nat_eval_ha * 100.0) if area_nat_eval_ha > 0 else 0.0

    # Densidad de borde de bosque dentro de la UEA (m/ha)
    borde_nat = mask_nat_eval & (~ndimage.binary_erosion(mask_nat_eval))
    perimetro_m = float(np.count_nonzero(borde_nat) * float(pixel_size_m))
    densidad_borde_m_ha = (perimetro_m / area_eval_ha) if area_eval_ha > 0 else 0.0

    # Etiquetado de parches conectados (8-conectividad sobre el paisaje completo)
    labeled, n_raw = ndimage.label(mask_nat_paisaje, structure=np.ones((3, 3), dtype=int))
    if n_raw == 0:
        return {
            "area_uea_ha": round(area_eval_ha, 2),
            "area_paisaje_ha": round(area_paisaje_ha, 2),
            "area_natural_uea_ha": round(area_nat_eval_ha, 2),
            "area_natural_paisaje_ha": round(area_nat_paisaje_ha, 2),
            "pct_natural_uea": round(pct_nat_eval, 2),
            "pct_urbano_uea": round(pct_urb_eval, 2),
            "area_nucleo_ha": round(area_nucleo_ha, 2),
            "ratio_nucleo_pct": round(ratio_nucleo_pct, 2),
            "densidad_borde_m_ha": round(densidad_borde_m_ha, 2),
            "shannon_paisaje": round(shannon_paisaje, 3),
            "shannon_paisaje_norm": round(shannon_paisaje_norm, 3),
            "n_parches_totales": 0,
            "n_parches_significativos": 0,
            "tamano_medio_parche_ha": 0.0,
            "lpi_pct": 0.0,
            "tabla_extension": filas_ext,
            "parches_grafo": [],
        }

    # Estadísticas vectorizadas por parche
    counts_all = np.bincount(labeled.ravel())[1:]  # índice 0 es fondo
    areas_all_ha = counts_all * px_area_ha

    n_parches_totales = int(len(areas_all_ha))
    min_px = max(1, int(math.floor(min_parche_ha / px_area_ha)))
    ids_sig = np.where(counts_all >= min_px)[0] + 1
    n_parches_sig = int(len(ids_sig))

    # LPI (Largest Patch Index) sobre la UEA
    if uea_mask is not None:
        labeled_uea = labeled * mask_eval
        counts_uea = np.bincount(labeled_uea.ravel())[1:]
        areas_uea_ha = counts_uea * px_area_ha
        max_parche_uea = float(areas_uea_ha.max()) if len(areas_uea_ha) > 0 else 0.0
    else:
        max_parche_uea = float(areas_all_ha.max()) if len(areas_all_ha) > 0 else 0.0

    lpi_pct = (max_parche_uea / area_eval_ha * 100.0) if area_eval_ha > 0 else 0.0
    tamano_medio_ha = float(np.mean(areas_all_ha[counts_all >= min_px])) if n_parches_sig > 0 else float(np.mean(areas_all_ha))

    # Seleccionar top `max_parches_grafo` parches más grandes para conectividad exacta
    if n_parches_sig > 0:
        cand_ids = ids_sig
    else:
        cand_ids = np.arange(1, n_parches_totales + 1)

    orden_desc = cand_ids[np.argsort(areas_all_ha[cand_ids - 1])[::-1]]
    top_ids = orden_desc[:max_parches_grafo]

    # Extraer atributos geométricos y puntos de borde por cada parche seleccionado
    objetos_slices = ndimage.find_objects(labeled)
    parches_grafo: List[Dict[str, Any]] = []

    for rank_idx, pid in enumerate(top_ids):
        sl = objetos_slices[int(pid) - 1]
        if sl is None:
            continue
        sub_mask = labeled[sl] == int(pid)
        area_p_ha = float(counts_all[int(pid) - 1] * px_area_ha)

        # Área núcleo interna del parche
        sub_dist = dist_interno_m[sl]
        n_core_p = int(np.count_nonzero(sub_mask & (sub_dist >= float(profundidad_borde_m))))
        core_ratio_p = float(n_core_p / max(1, int(counts_all[int(pid) - 1])))

        # Compacidad / índice de forma (1.0 = círculo perfecto, menor = alargado/recortado)
        sub_borde = sub_mask & (~ndimage.binary_erosion(sub_mask))
        perim_p_px = int(np.count_nonzero(sub_borde))
        area_p_px = int(counts_all[int(pid) - 1])
        compacidad = min(1.0, (2.0 * math.sqrt(math.pi * area_p_px)) / max(1.0, float(perim_p_px)))

        # Calidad estructural intrínseca q_i in [0.35, 1.0]
        calidad_q = float(np.clip(0.35 + 0.45 * core_ratio_p + 0.20 * compacidad, 0.35, 1.0))

        # Fracción del parche que pertenece a la UEA (1.0 si no hay buffer externo)
        if uea_mask is not None:
            sub_uea = uea_mask[sl]
            n_en_uea = int(np.count_nonzero(sub_mask & sub_uea))
            frac_uea = float(n_en_uea / max(1, area_p_px))
        else:
            frac_uea = 1.0

        # Coordenadas de contorno en metros (submuestreadas a máx 200 puntos para cKDTree rápido)
        by, bx = np.where(sub_borde)
        if len(by) == 0:
            by, bx = np.where(sub_mask)
        y_off, x_off = sl[0].start, sl[1].start
        pts_m = np.column_stack(((by + y_off) * float(pixel_size_m), (bx + x_off) * float(pixel_size_m)))
        if len(pts_m) > 200:
            step = max(1, len(pts_m) // 200)
            pts_m = pts_m[::step]

        cy_px = float(np.mean(by + y_off))
        cx_px = float(np.mean(bx + x_off))

        parches_grafo.append(
            {
                "parche_id": rank_idx + 1,
                "label_raw": int(pid),
                "area_ha": round(area_p_ha, 3),
                "core_ratio": round(core_ratio_p, 3),
                "compacidad": round(compacidad, 3),
                "calidad_q": round(calidad_q, 3),
                "fraccion_en_uea": round(frac_uea, 3),
                "pertenece_uea": frac_uea >= 0.25,
                "centroide_yx_px": (round(cy_px, 1), round(cx_px, 1)),
                "borde_pts_m": pts_m,
            }
        )

    cobertura_grafo_pct = (
        sum(p["area_ha"] for p in parches_grafo) / area_nat_paisaje_ha * 100.0
        if area_nat_paisaje_ha > 0
        else 0.0
    )

    return {
        "area_uea_ha": round(area_eval_ha, 2),
        "area_paisaje_ha": round(area_paisaje_ha, 2),
        "area_natural_uea_ha": round(area_nat_eval_ha, 2),
        "area_natural_paisaje_ha": round(area_nat_paisaje_ha, 2),
        "pct_natural_uea": round(pct_nat_eval, 2),
        "pct_urbano_uea": round(pct_urb_eval, 2),
        "area_nucleo_ha": round(area_nucleo_ha, 2),
        "ratio_nucleo_pct": round(ratio_nucleo_pct, 2),
        "densidad_borde_m_ha": round(densidad_borde_m_ha, 2),
        "shannon_paisaje": round(shannon_paisaje, 3),
        "shannon_paisaje_norm": round(shannon_paisaje_norm, 3),
        "n_parches_totales": n_parches_totales,
        "n_parches_significativos": n_parches_sig,
        "tamano_medio_parche_ha": round(tamano_medio_ha, 2),
        "lpi_pct": round(lpi_pct, 2),
        "cobertura_parches_grafo_pct": round(min(100.0, cobertura_grafo_pct), 1),
        "tabla_extension": filas_ext,
        "parches_grafo": parches_grafo,
    }


def _resultado_extension_vacio() -> Dict[str, Any]:
    return {
        "area_uea_ha": 0.0,
        "area_paisaje_ha": 0.0,
        "area_natural_uea_ha": 0.0,
        "area_natural_paisaje_ha": 0.0,
        "pct_natural_uea": 0.0,
        "pct_urbano_uea": 0.0,
        "area_nucleo_ha": 0.0,
        "ratio_nucleo_pct": 0.0,
        "densidad_borde_m_ha": 0.0,
        "shannon_paisaje": 0.0,
        "shannon_paisaje_norm": 0.0,
        "n_parches_totales": 0,
        "n_parches_significativos": 0,
        "tamano_medio_parche_ha": 0.0,
        "lpi_pct": 0.0,
        "cobertura_parches_grafo_pct": 0.0,
        "tabla_extension": [],
        "parches_grafo": [],
    }


# ==============================================================================
# 3. CONECTIVIDAD FUNCIONAL POR GRAFOS (SAURA & PASCUAL-HORTAL / SAURA & TORNÉ)
# ==============================================================================
def calcular_matriz_distancias_borde(parches_grafo: List[Dict[str, Any]]) -> np.ndarray:
    """Calcula matriz simétrica de distancias euclidianas borde-a-borde (m) vía cKDTree."""
    n = len(parches_grafo)
    dist_mat = np.zeros((n, n), dtype=float)
    if n <= 1:
        return dist_mat

    trees = [cKDTree(p["borde_pts_m"]) for p in parches_grafo]
    for i in range(n):
        pts_i = parches_grafo[i]["borde_pts_m"]
        for j in range(i + 1, n):
            dists, _ = trees[j].query(pts_i, k=1)
            d_min = float(np.min(dists))
            dist_mat[i, j] = d_min
            dist_mat[j, i] = d_min
    return dist_mat


def _calcular_pc_numerador(
    areas_eff: np.ndarray,
    dist_matrix_m: np.ndarray,
    d_disp_m: float,
    p_disp: float = 0.5,
) -> Tuple[float, np.ndarray]:
    """
    Calcula PC_num = a^T · P* · a usando caminos más probables exactos
    (Dijkstra con pesos aditivos w_ij = -ln(p_ij) = alpha · d_ij).
    """
    n = len(areas_eff)
    if n == 0:
        return 0.0, np.zeros((0, 0), dtype=float)
    if n == 1:
        return float(areas_eff[0] ** 2), np.array([[1.0]])

    alpha = -math.log(p_disp) / max(1.0, float(d_disp_m))
    d_cutoff = -math.log(1e-4) / alpha

    W = np.where(
        (dist_matrix_m <= d_cutoff) & (~np.eye(n, dtype=bool)),
        np.maximum(dist_matrix_m * alpha, 1e-9),
        0.0,
    )
    sp = dijkstra(W, directed=False)
    p_star = np.where(np.isfinite(sp), np.exp(-sp), 0.0)
    np.fill_diagonal(p_star, 1.0)
    pc_num = float(areas_eff @ p_star @ areas_eff)
    return pc_num, p_star


def analizar_conectividad_funcional(
    parches_grafo: List[Dict[str, Any]],
    area_paisaje_ha: float,
    d_disp_m: float = 600.0,
    p_disp: float = 0.5,
    dist_matrix_m: Optional[np.ndarray] = None,
    evaluar_perdida_uea: bool = False,
) -> Dict[str, Any]:
    """
    Calcula:
      - PC (Probability of Connectivity) y ECA (Equivalent Connected Area, ha).
      - Razón de cohesión ECA / Área_natural_efectiva (0 a 1).
      - Descomposición exacta por parche: dPC_k = dPC_intra + dPC_flux + dPC_connector.
      - Opcionalmente (`evaluar_perdida_uea=True`), el impacto marginal exacto de perder
        todos los parches pertenecientes a la UEA dentro del paisaje circundante.
    """
    n = len(parches_grafo)
    if n == 0 or area_paisaje_ha <= 0:
        return {
            "PC": 0.0,
            "ECA_ha": 0.0,
            "area_efectiva_total_ha": 0.0,
            "cohesion_eca_ratio": 0.0,
            "d_disp_m": float(d_disp_m),
            "n_nodos_grafo": 0,
            "n_enlaces_funcionales": 0,
            "ranking_parches_dpc": [],
            "contribucion_uea_paisaje": None,
        }

    D = dist_matrix_m if dist_matrix_m is not None else calcular_matriz_distancias_borde(parches_grafo)
    areas = np.array([float(p["area_ha"]) for p in parches_grafo], dtype=float)
    calidades = np.array([float(p["calidad_q"]) for p in parches_grafo], dtype=float)
    areas_eff = areas * calidades

    pc_num, p_star = _calcular_pc_numerador(areas_eff, D, d_disp_m, p_disp)
    a_l2 = max(1e-9, float(area_paisaje_ha) ** 2)
    pc = pc_num / a_l2
    eca_ha = math.sqrt(max(0.0, pc_num))
    area_eff_tot = float(np.sum(areas_eff))
    cohesion = float(np.clip(eca_ha / max(1e-9, area_eff_tot), 0.0, 1.0))

    # Conteo de enlaces directos con probabilidad >= 0.1
    d_enlaces = -math.log(0.1) * float(d_disp_m) / (-math.log(p_disp))
    n_enlaces = int(np.count_nonzero((D <= d_enlaces) & np.triu(np.ones((n, n), dtype=bool), k=1)))

    # Descomposición exacta dPC por parche
    ranking: List[Dict[str, Any]] = []
    if pc_num > 0:
        for k in range(n):
            dpc_intra = (areas_eff[k] ** 2) / pc_num * 100.0
            sum_flux = float(np.sum(areas_eff * p_star[k, :]) - areas_eff[k])
            dpc_flux = (2.0 * areas_eff[k] * sum_flux) / pc_num * 100.0

            if n == 1:
                pc_sin_k = 0.0
            else:
                idx = [i for i in range(n) if i != k]
                pc_sin_k, _ = _calcular_pc_numerador(areas_eff[idx], D[np.ix_(idx, idx)], d_disp_m, p_disp)

            dpc_total = (pc_num - pc_sin_k) / pc_num * 100.0
            dpc_connector = max(0.0, dpc_total - dpc_intra - dpc_flux)

            rol = (
                "Puente estratégico (Stepping stone)"
                if dpc_connector >= max(dpc_intra, dpc_flux) and dpc_connector >= 1.0
                else ("Núcleo reservorio (Intra)" if dpc_intra >= dpc_flux else "Nodo conector de flujo (Flux)")
            )

            ranking.append(
                {
                    "parche_id": parches_grafo[k]["parche_id"],
                    "area_ha": parches_grafo[k]["area_ha"],
                    "calidad_q": parches_grafo[k]["calidad_q"],
                    "pertenece_uea": parches_grafo[k].get("pertenece_uea", True),
                    "dPC_total_pct": round(dpc_total, 3),
                    "dPC_intra_pct": round(dpc_intra, 3),
                    "dPC_flux_pct": round(dpc_flux, 3),
                    "dPC_connector_pct": round(dpc_connector, 3),
                    "rol_ecologico": rol,
                }
            )
        ranking.sort(key=lambda r: r["dPC_total_pct"], reverse=True)

    # Contribución marginal de la UEA completa al paisaje (cuando hay buffer externo)
    contrib_uea = None
    if evaluar_perdida_uea and pc_num > 0:
        idx_uea = [i for i, p in enumerate(parches_grafo) if p.get("pertenece_uea", False)]
        idx_ext = [i for i in range(n) if i not in idx_uea]
        if idx_uea and idx_ext:
            pc_sin_uea, _ = _calcular_pc_numerador(
                areas_eff[idx_ext], D[np.ix_(idx_ext, idx_ext)], d_disp_m, p_disp
            )
            eca_sin_uea = math.sqrt(max(0.0, pc_sin_uea))
            dpc_uea_tot = (pc_num - pc_sin_uea) / pc_num * 100.0

            # Intra (pares ambos en UEA), Flux (un extremo en UEA y otro fuera) y Connector (pares externos que pasaban por UEA)
            a_u = areas_eff[idx_uea]
            a_e = areas_eff[idx_ext]
            pc_intra_uea = float(a_u @ p_star[np.ix_(idx_uea, idx_uea)] @ a_u)
            pc_flux_uea = float(2.0 * (a_u @ p_star[np.ix_(idx_uea, idx_ext)] @ a_e))

            dpc_u_intra = (pc_intra_uea / pc_num) * 100.0
            dpc_u_flux = (pc_flux_uea / pc_num) * 100.0
            dpc_u_conn = max(0.0, dpc_uea_tot - dpc_u_intra - dpc_u_flux)

            contrib_uea = {
                "n_parches_uea": len(idx_uea),
                "n_parches_entorno": len(idx_ext),
                "ECA_con_uea_ha": round(eca_ha, 2),
                "ECA_sin_uea_ha": round(eca_sin_uea, 2),
                "perdida_ECA_ha": round(max(0.0, eca_ha - eca_sin_uea), 2),
                "dPC_uea_total_pct": round(dpc_uea_tot, 2),
                "dPC_uea_intra_pct": round(dpc_u_intra, 2),
                "dPC_uea_flux_pct": round(dpc_u_flux, 2),
                "dPC_uea_connector_pct": round(dpc_u_conn, 2),
            }

    return {
        "PC": round(pc, 6),
        "ECA_ha": round(eca_ha, 2),
        "area_efectiva_total_ha": round(area_eff_tot, 2),
        "cohesion_eca_ratio": round(cohesion, 4),
        "d_disp_m": float(d_disp_m),
        "n_nodos_grafo": n,
        "n_enlaces_funcionales": n_enlaces,
        "ranking_parches_dpc": ranking,
        "contribucion_uea_paisaje": contrib_uea,
    }


# ==============================================================================
# 4. CUENTA 2 (SEEA-EA): ÍNDICE COMPUESTO DE SALUD ECOSISTÉMICA (0 – 100)
# ==============================================================================
def calcular_indice_salud_seea(
    ext_res: Dict[str, Any],
    conn_res: Dict[str, Any],
    regimen: str = "rural",
    integridad_riparia_pct: Optional[float] = None,
    metricas_fractales_uea: Optional[Dict[str, Any]] = None,
    metricas_biodiv_gbif: Optional[Dict[str, Any]] = None,
    metricas_satelitales_gee: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Calcula el Índice Compuesto de Condición / Salud Ecosistémica SEEA-EA (0–100)
    a partir de 5 subíndices auditables con redistribución transparente de pesos
    cuando alguna fuente auxiliar (riparia, fractal, GBIF o GEE) aún no está disponible.
    """
    subindices: Dict[str, Dict[str, Any]] = {}

    # 1. Integridad Estructural y Núcleo (siempre disponible desde cobertura)
    pct_nat = float(ext_res.get("pct_natural_uea", 0.0))
    ratio_nuc = float(ext_res.get("ratio_nucleo_pct", 0.0))
    lpi = float(ext_res.get("lpi_pct", 0.0))

    # Referencia de cobertura natural óptima según régimen (rural 70%, periurbano 45%, urbano 30%)
    meta_nat = 30.0 if regimen == "urbano" else (45.0 if regimen == "periurbano" else 70.0)
    score_cobertura = float(np.clip((pct_nat / meta_nat) * 100.0, 0.0, 100.0))
    score_nucleo = float(np.clip(ratio_nuc * 1.25, 0.0, 100.0))
    score_lpi = float(np.clip((lpi / (meta_nat * 0.7)) * 100.0, 0.0, 100.0))
    s_estructural = 0.45 * score_cobertura + 0.35 * score_nucleo + 0.20 * score_lpi

    subindices["integridad_estructural"] = {
        "nombre": "Integridad Estructural y Núcleo",
        "puntaje": round(s_estructural, 1),
        "peso_base": 0.30,
        "disponible": True,
        "detalle": f"Cobertura natural {pct_nat:.1f}% (ref. {meta_nat:.0f}%), área núcleo {ratio_nuc:.1f}%, LPI {lpi:.1f}%.",
    }

    # 2. Conectividad Funcional (siempre disponible desde grafo Saura)
    cohesion = float(conn_res.get("cohesion_eca_ratio", 0.0))
    eca_rel_uea = (
        float(conn_res.get("ECA_ha", 0.0)) / max(1.0, float(ext_res.get("area_uea_ha", 1.0)))
    )
    score_cohesion = float(np.clip(cohesion * 100.0, 0.0, 100.0))
    score_eca = float(np.clip((eca_rel_uea / (meta_nat / 100.0)) * 100.0, 0.0, 100.0))
    s_conectividad = 0.55 * score_cohesion + 0.45 * score_eca

    subindices["conectividad_funcional"] = {
        "nombre": "Conectividad Funcional (PC / ECA)",
        "puntaje": round(s_conectividad, 1),
        "peso_base": 0.25,
        "disponible": True,
        "detalle": f"ECA = {conn_res.get('ECA_ha', 0.0):,.1f} ha, cohesión ECA/Á_eff = {cohesion:.2f}, PC = {conn_res.get('PC', 0.0):.4f}.",
    }

    # 3. Integridad Riparia (opcional, si se calculó la red hídrica en Ecología del Paisaje)
    if integridad_riparia_pct is not None and not np.isnan(integridad_riparia_pct):
        s_rip = float(np.clip(integridad_riparia_pct, 0.0, 100.0))
        subindices["integridad_riparia"] = {
            "nombre": "Integridad de Franjas Riparias",
            "puntaje": round(s_rip, 1),
            "peso_base": 0.15,
            "disponible": True,
            "detalle": f"{s_rip:.1f}% del corredor ripario cuenta con cobertura natural protectora.",
        }
    else:
        subindices["integridad_riparia"] = {
            "nombre": "Integridad de Franjas Riparias",
            "puntaje": None,
            "peso_base": 0.15,
            "disponible": False,
            "detalle": "Sin red riparia activa en sesión (peso redistribuido entre dimensiones disponibles).",
        }

    # 4. Arquitectura Biofísica Real (opcional, desde fichas fractales en Supabase PostGIS)
    if metricas_fractales_uea and metricas_fractales_uea.get("n_fichas", 0) > 0:
        df_m = float(metricas_fractales_uea.get("d2d_promedio", 1.55))
        lai_m = float(metricas_fractales_uea.get("lai_promedio", 3.5))
        dv_m = float(metricas_fractales_uea.get("davinci_promedio", 1.0))
        # Óptimos biofísicos: D2D ~ 1.65-1.90, LAI ~ 4.5-6.0, Da Vinci cercano a 1.0
        sc_df = float(np.clip(((df_m - 1.15) / (1.85 - 1.15)) * 100.0, 0.0, 100.0))
        sc_lai = float(np.clip((lai_m / 5.5) * 100.0, 0.0, 100.0))
        sc_dv = float(np.clip((1.0 - abs(dv_m - 1.0) / 0.5) * 100.0, 20.0, 100.0))
        s_arq = 0.40 * sc_df + 0.40 * sc_lai + 0.20 * sc_dv
        subindices["arquitectura_biofisica"] = {
            "nombre": "Arquitectura Biofísica (Fichas Fractales)",
            "puntaje": round(s_arq, 1),
            "peso_base": 0.10,
            "disponible": True,
            "detalle": f"{metricas_fractales_uea['n_fichas']} fichas PostGIS (D₂D={df_m:.2f}, LAI={lai_m:.2f}, ρ={dv_m:.2f}).",
        }
    else:
        subindices["arquitectura_biofisica"] = {
            "nombre": "Arquitectura Biofísica (Fichas Fractales)",
            "puntaje": None,
            "peso_base": 0.10,
            "disponible": False,
            "detalle": "Sin fichas fractales geolocalizadas aún en esta UEA.",
        }

    # 5. Vigor Funcional (NDVI GEE) e Integridad Biológica (GBIF)
    componentes_bio: List[float] = []
    notas_bio: List[str] = []

    if metricas_satelitales_gee and metricas_satelitales_gee.get("disponible"):
        ndvi_m = metricas_satelitales_gee.get("ndvi_medio")
        ndvi_tend = metricas_satelitales_gee.get("ndvi_tendencia_anual", 0.0)
        if ndvi_m is not None:
            sc_ndvi = float(np.clip(((float(ndvi_m) - 0.15) / 0.65) * 100.0, 0.0, 100.0))
            ajuste_tend = float(np.clip(float(ndvi_tend or 0.0) * 400.0, -10.0, 10.0))
            componentes_bio.append(float(np.clip(sc_ndvi + ajuste_tend, 0.0, 100.0)))
            notas_bio.append(f"NDVI Sentinel-2={ndvi_m:.2f} (tend. {ndvi_tend:+.3f}/año)")

    if metricas_biodiv_gbif and metricas_biodiv_gbif.get("riqueza_s", 0) > 0:
        sh_h = float(metricas_biodiv_gbif.get("shannon_h", 0.0))
        pie_j = float(metricas_biodiv_gbif.get("pielou_j", 0.0))
        comp_chao = float(metricas_biodiv_gbif.get("completitud_chao1_pct", 50.0))
        sc_gbif = 0.45 * float(np.clip((sh_h / 4.5) * 100.0, 0.0, 100.0)) + 0.35 * (pie_j * 100.0) + 0.20 * comp_chao
        componentes_bio.append(sc_gbif)
        notas_bio.append(f"GBIF S={metricas_biodiv_gbif['riqueza_s']}, H'={sh_h:.2f}")

    if componentes_bio:
        s_bio_vig = float(np.mean(componentes_bio))
        subindices["vigor_y_biodiversidad"] = {
            "nombre": "Vigor Satelital (NDVI) y Biodiversidad",
            "puntaje": round(s_bio_vig, 1),
            "peso_base": 0.20,
            "disponible": True,
            "detalle": " · ".join(notas_bio),
        }
    else:
        subindices["vigor_y_biodiversidad"] = {
            "nombre": "Vigor Satelital (NDVI) y Biodiversidad",
            "puntaje": None,
            "peso_base": 0.20,
            "disponible": False,
            "detalle": "Sin consulta activa de NDVI (GEE) ni escaneo GBIF.",
        }

    # Agregación ponderada con renormalización exacta sobre subíndices disponibles
    peso_disp = sum(v["peso_base"] for v in subindices.values() if v["disponible"])
    indice_total = 0.0
    for v in subindices.values():
        if v["disponible"] and peso_disp > 0:
            peso_eff = v["peso_base"] / peso_disp
            v["peso_efectivo"] = round(peso_eff, 3)
            indice_total += v["puntaje"] * peso_eff
        else:
            v["peso_efectivo"] = 0.0

    indice_total = round(float(np.clip(indice_total, 0.0, 100.0)), 1)
    completitud_datos_pct = round(peso_disp * 100.0, 1)

    if indice_total >= 80.0:
        categoria = "Óptima (Referencia)"
        color_hex = "#15803d"
    elif indice_total >= 60.0:
        categoria = "Buena (Funcional)"
        color_hex = "#0f766e"
    elif indice_total >= 40.0:
        categoria = "Moderada (Vulnerable)"
        color_hex = "#d97706"
    else:
        categoria = "Crítica (Degradada / Fragmentada)"
        color_hex = "#dc2626"

    return {
        "indice_salud_0_100": indice_total,
        "factor_salud_0_1": round(indice_total / 100.0, 3),
        "categoria_salud": categoria,
        "color_categoria": color_hex,
        "completitud_datos_pct": completitud_datos_pct,
        "subindices": subindices,
    }


# ==============================================================================
# 5. HOOK OPCIONAL DE VIGOR Y TEMPERATURA EN GOOGLE EARTH ENGINE (GEE)
# ==============================================================================
def consultar_salud_satelital_gee(
    gdf_zona: Any,
    anio_fin: int = 2026,
    anios_ventana: int = 5,
) -> Dict[str, Any]:
    """
    Consulta Sentinel-2 SR (NDVI medio y tendencia interanual) y Landsat 8/9
    (temperatura superficial LST en °C) sobre la UEA vía Google Earth Engine.
    Degrada limpiamente si GEE no está autenticado o sin conexión.
    """
    vacio = {
        "disponible": False,
        "ndvi_medio": None,
        "ndvi_tendencia_anual": None,
        "lst_media_c": None,
        "mensaje": "",
    }
    try:
        import ee
        import json as _json

        try:
            ee.Number(1).getInfo()
        except Exception:
            ee.Initialize()

        if gdf_zona is None or gdf_zona.empty:
            vacio["mensaje"] = "Sin geometría válida para consulta GEE."
            return vacio

        z4326 = gdf_zona.to_crs(epsg=4326) if gdf_zona.crs else gdf_zona.set_crs(epsg=4326)
        geom_simp = z4326.geometry.unary_union.simplify(0.001, preserve_topology=True)
        ee_geom = ee.Geometry(_json.loads(pd.Series([geom_simp]).to_json())["features"][0]["geometry"])

        # 1. Sentinel-2 NDVI último año completo
        s2_actual = (
            ee.ImageCollection("COPERNICUS/S2_SR_HARMONIZED")
            .filterBounds(ee_geom)
            .filterDate(f"{anio_fin - 1}-01-01", f"{anio_fin}-12-31")
            .filter(ee.Filter.lt("CLOUDY_PIXEL_PERCENTAGE", 35))
            .map(lambda img: img.normalizedDifference(["B8", "B4"]).rename("NDVI"))
            .median()
        )
        ndvi_now = s2_actual.reduceRegion(
            reducer=ee.Reducer.mean(), geometry=ee_geom, scale=30, maxPixels=1e8, bestEffort=True
        ).get("NDVI").getInfo()

        # 2. Sentinel-2 NDVI hace `anios_ventana` años para tendencia
        anio_ini = max(2019, anio_fin - anios_ventana)
        s2_pasado = (
            ee.ImageCollection("COPERNICUS/S2_SR_HARMONIZED")
            .filterBounds(ee_geom)
            .filterDate(f"{anio_ini}-01-01", f"{anio_ini}-12-31")
            .filter(ee.Filter.lt("CLOUDY_PIXEL_PERCENTAGE", 35))
            .map(lambda img: img.normalizedDifference(["B8", "B4"]).rename("NDVI"))
            .median()
        )
        ndvi_past = s2_pasado.reduceRegion(
            reducer=ee.Reducer.mean(), geometry=ee_geom, scale=30, maxPixels=1e8, bestEffort=True
        ).get("NDVI").getInfo()

        tendencia = None
        if ndvi_now is not None and ndvi_past is not None and (anio_fin - anio_ini) > 0:
            tendencia = round((float(ndvi_now) - float(ndvi_past)) / float(anio_fin - anio_ini), 4)

        # 3. Landsat 8/9 Temperatura superficial (°C) — clave para barrios/comunas
        l89 = (
            ee.ImageCollection("LANDSAT/LC08/C02/T1_L2")
            .merge(ee.ImageCollection("LANDSAT/LC09/C02/T1_L2"))
            .filterBounds(ee_geom)
            .filterDate(f"{anio_fin - 1}-01-01", f"{anio_fin}-12-31")
            .filter(ee.Filter.lt("CLOUD_COVER", 35))
            .map(lambda img: img.select("ST_B10").multiply(0.00341802).add(149.0 - 273.15).rename("LST_C"))
            .median()
        )
        lst_c = l89.reduceRegion(
            reducer=ee.Reducer.mean(), geometry=ee_geom, scale=60, maxPixels=1e8, bestEffort=True
        ).get("LST_C").getInfo()

        return {
            "disponible": ndvi_now is not None or lst_c is not None,
            "ndvi_medio": round(float(ndvi_now), 3) if ndvi_now is not None else None,
            "ndvi_tendencia_anual": tendencia,
            "lst_media_c": round(float(lst_c), 1) if lst_c is not None else None,
            "mensaje": "Sentinel-2 y Landsat sincronizados vía GEE.",
        }
    except Exception as exc:
        vacio["mensaje"] = f"GEE no disponible en esta sesión: {exc}"
        return vacio


# ==============================================================================
# 5B. CONECTOR ESPACIAL CON FICHAS FRACTALES EN SUPABASE POSTGIS
# ==============================================================================
def resumir_fichas_fractales_en_uea(
    gdf_uea: Any = None,
    nombre_territorio: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """
    Consulta las fichas fractales geolocalizadas en `public.fichas_fractales_vegetales`
    y resume las que caen espacialmente dentro de `gdf_uea` (o del territorio activo)
    para alimentar el subíndice 4 (Arquitectura Biofísica Real) del índice SEEA-EA.
    """
    try:
        import geopandas as gpd
        from shapely.geometry import Point
        from modules.fractal_db import listar_fichas_fractales_postgis

        try:
            df_cat, err = listar_fichas_fractales_postgis(
                territorio=None, limite=500, tipologia="vegetacion"
            )
        except TypeError:
            df_cat, err = listar_fichas_fractales_postgis(territorio=None, limite=500)
        if err or df_cat.empty:
            return None
        if "tipologia" in df_cat.columns:
            tip_s = df_cat["tipologia"].fillna("vegetacion").astype(str).str.strip().str.lower()
            df_cat = df_cat[(tip_s == "") | (tip_s == "vegetacion")].copy()
            if df_cat.empty:
                return None

        df_val = df_cat.dropna(subset=["latitud", "longitud"]).copy()
        if df_val.empty:
            return None

        df_sel = pd.DataFrame()
        if gdf_uea is not None and not gdf_uea.empty:
            z = gdf_uea.copy()
            if z.crs is None:
                z = z.set_crs(epsg=4326)
            elif z.crs.to_epsg() != 4326:
                z = z.to_crs(epsg=4326)
            gdf_pts = gpd.GeoDataFrame(
                df_val,
                geometry=[Point(xy) for xy in zip(df_val["longitud"], df_val["latitud"])],
                crs="EPSG:4326",
            )
            cruce = gpd.sjoin(gdf_pts, z[["geometry"]], how="inner", predicate="within")
            if not cruce.empty:
                df_sel = cruce.drop(columns=["geometry", "index_right"], errors="ignore")

        # Fallback por nombre de territorio si no hubo intersección geométrica exacta
        if df_sel.empty and nombre_territorio:
            df_sel = df_val[
                df_val["territorio"].astype(str).str.upper().str.strip()
                == str(nombre_territorio).upper().strip()
            ]

        if df_sel.empty:
            return None

        return {
            "n_fichas": int(len(df_sel)),
            "d2d_promedio": round(float(df_sel["dimension_fractal_2d"].dropna().mean()), 3)
            if df_sel["dimension_fractal_2d"].notna().any()
            else 1.55,
            "porosidad_promedio": round(float(df_sel["porosidad_optica_pct"].dropna().mean()), 2)
            if df_sel["porosidad_optica_pct"].notna().any()
            else 35.0,
            "lai_promedio": round(float(df_sel["lai_proxy_estimado"].dropna().mean()), 2)
            if df_sel["lai_proxy_estimado"].notna().any()
            else 3.5,
            "davinci_promedio": round(float(df_sel["razon_davinci_mediana"].dropna().mean()), 3)
            if df_sel["razon_davinci_mediana"].notna().any()
            else 1.0,
        }
    except Exception:
        return None


# ==============================================================================
# 6. ORQUESTADOR DESDE RASTER REAL (RASTERIO + BUFFER DE PAISAJE + POSTGIS)
# ==============================================================================
def ejecutar_diagnostico_seea_desde_raster(
    gdf_uea: Any,
    path_cov: str,
    nivel_escala: str = "Municipal",
    leyenda: Optional[Dict[int, str]] = None,
    homologar_fn: Optional[Any] = None,
    incluir_buffer_paisaje: bool = True,
    buffer_paisaje_m: Optional[float] = None,
    max_dim_px: int = 800,
    integridad_riparia_pct: Optional[float] = None,
    metricas_fractales_uea: Optional[Dict[str, Any]] = None,
    metricas_biodiv_gbif: Optional[Dict[str, Any]] = None,
    metricas_satelitales_gee: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Orquestador principal de la Fase 2 sobre una geometría real (`gdf_uea`) y un
    raster de coberturas (`Cob2026_Actualizada.tif`).

    - Reproyecta a CRS métrico (EPSG:9377 si el raster es geográfico o usa CRS del raster).
    - Aplica decimation automática si la ventana excede `max_dim_px` para cuidar RAM en la nube.
    - Calcula Cuenta 1 (Extensión/Fragmentación), Conectividad Funcional (PC/ECA/dPC) y
      Cuenta 2 (Índice de Salud SEEA-EA 0–100).
    """
    import rasterio
    from rasterio.features import geometry_mask
    from rasterio.mask import mask as rio_mask

    if gdf_uea is None or gdf_uea.empty or not path_cov:
        raise ValueError("Se requiere un polígono válido y la ruta del raster de coberturas.")

    z = gdf_uea.copy()
    if z.crs is None:
        z = z.set_crs(epsg=4326)
    z["geometry"] = z.geometry.buffer(0)
    area_uea_geom_ha = float(z.to_crs("+proj=cea").area.sum() / 10000.0)

    # Estimación preliminar del régimen para definir buffer de paisaje
    reg_pre = detectar_regimen_territorial(nivel_escala, pct_urbano=0.0, area_total_ha=area_uea_geom_ha)
    if buffer_paisaje_m is not None:
        usar_buffer = bool(incluir_buffer_paisaje and float(buffer_paisaje_m) > 0.0)
    else:
        usar_buffer = bool(incluir_buffer_paisaje and area_uea_geom_ha <= 50000.0)

    with rasterio.open(path_cov) as src:
        crs_src = src.crs if src.crs else rasterio.crs.CRS.from_string("EPSG:3116")
        z_src = z.to_crs(crs_src)

        if usar_buffer:
            buf_m = float(buffer_paisaje_m) if (buffer_paisaje_m is not None and float(buffer_paisaje_m) > 0.0) else float(reg_pre["buffer_paisaje_m"])
            geom_paisaje = z.to_crs(epsg=9377).buffer(buf_m).to_crs(crs_src)
        else:
            geom_paisaje = z_src.geometry

        nodata_src = src.nodata if src.nodata is not None else 255
        out_img, out_transform = rio_mask(src, geom_paisaje, crop=True, filled=True, nodata=nodata_src)
        cov_raw = out_img[0]
        mask_nodata_orig = (cov_raw == nodata_src)

        # Máscara exacta del polígono de paisaje y de la UEA (inmune al remapeo de nodata)
        paisaje_mask_full = ~geometry_mask(
            geom_paisaje,
            out_shape=cov_raw.shape,
            transform=out_transform,
            invert=False,
        )
        if usar_buffer:
            uea_mask_full = ~geometry_mask(
                z_src.geometry,
                out_shape=cov_raw.shape,
                transform=out_transform,
                invert=False,
            )
        else:
            uea_mask_full = paisaje_mask_full.copy()

        if homologar_fn is not None:
            cov_raw = homologar_fn(cov_raw, nodata_val=nodata_src)
        cov_raw = np.where(paisaje_mask_full & (~mask_nodata_orig), cov_raw, 0)

        res_x = abs(float(out_transform[0]))
        res_y = abs(float(out_transform[4]))
        if crs_src.is_geographic:
            lat_ref = float(z.to_crs(epsg=4326).geometry.centroid.y.mean())
            pixel_size_m = math.sqrt(
                (res_x * 111320.0 * max(0.2, math.cos(math.radians(lat_ref))))
                * (res_y * 110574.0)
            )
        else:
            pixel_size_m = math.sqrt(res_x * res_y)

    # Submuestreo seguro para áreas extensas (protege RAM y tiempo en Streamlit Cloud)
    h, w = cov_raw.shape
    factor = max(1, int(math.ceil(max(h, w) / float(max_dim_px))))
    if factor > 1:
        cov_work = cov_raw[::factor, ::factor]
        uea_work = uea_mask_full[::factor, ::factor]
        pixel_size_work = pixel_size_m * factor
    else:
        cov_work = cov_raw
        uea_work = uea_mask_full
        pixel_size_work = pixel_size_m

    valid_work = cov_work > 0
    nat_ids, urb_ids = identificar_ids_por_leyenda(leyenda)

    # Detección final del régimen usando el % urbano real
    n_uea_px = int(np.count_nonzero(valid_work & uea_work))
    pct_urb_real = (
        float(np.count_nonzero(valid_work & uea_work & np.isin(cov_work, list(urb_ids))) / max(1, n_uea_px) * 100.0)
    )
    regimen_info = detectar_regimen_territorial(nivel_escala, pct_urb_real, area_uea_geom_ha)

    ext_res = analizar_extension_y_fragmentacion(
        cov_arr=cov_work,
        valid_mask=valid_work,
        pixel_size_m=pixel_size_work,
        natural_ids=nat_ids,
        urbano_ids=urb_ids,
        leyenda=leyenda,
        profundidad_borde_m=regimen_info["profundidad_borde_m"],
        min_parche_ha=regimen_info["min_parche_ha"],
        max_parches_grafo=60,
        uea_mask=uea_work if usar_buffer else None,
    )

    conn_res = analizar_conectividad_funcional(
        parches_grafo=ext_res["parches_grafo"],
        area_paisaje_ha=ext_res["area_paisaje_ha"],
        d_disp_m=regimen_info["distancia_dispersion_m"],
        evaluar_perdida_uea=usar_buffer,
    )

    salud_res = calcular_indice_salud_seea(
        ext_res=ext_res,
        conn_res=conn_res,
        regimen=regimen_info["regimen"],
        integridad_riparia_pct=integridad_riparia_pct,
        metricas_fractales_uea=metricas_fractales_uea,
        metricas_biodiv_gbif=metricas_biodiv_gbif,
        metricas_satelitales_gee=metricas_satelitales_gee,
    )

    # Limpiar arrays de contorno pesados del dict de retorno (mantener salida liviana y serializable)
    parches_resumen = [
        {k: v for k, v in p.items() if k != "borde_pts_m"} for p in ext_res["parches_grafo"]
    ]
    ext_limpio = {**ext_res, "parches_grafo": parches_resumen}

    return {
        "regimen": regimen_info,
        "factor_submuestreo": factor,
        "pixel_size_efectivo_m": round(pixel_size_work, 1),
        "buffer_paisaje_activo": usar_buffer,
        "buffer_paisaje_m_usado": round(float(buf_m), 1) if usar_buffer else 0.0,
        "cuenta_extension": ext_limpio,
        "conectividad_funcional": conn_res,
        "cuenta_condicion_salud": salud_res,
    }


# ==============================================================================
# 7. BENCHMARK Y VERIFICACIÓN MATEMÁTICA LOCAL (CLI)
# ==============================================================================
def _ejecutar_benchmark_local() -> None:
    print("Ejecutando benchmark científico de seea_condition_engine.py (Fase 2)...")

    # 1. Prueba exacta de identidad matemática Saura & Torné (2009):
    #    Dos grandes bosques (100 ha) separados 1400 m, unidos por un predio puente de 5 ha en el medio.
    parches_demo = [
        {"parche_id": 1, "area_ha": 100.0, "calidad_q": 1.0, "pertenece_uea": False},
        {"parche_id": 2, "area_ha": 5.0, "calidad_q": 1.0, "pertenece_uea": True},
        {"parche_id": 3, "area_ha": 100.0, "calidad_q": 1.0, "pertenece_uea": False},
    ]
    dist_demo = np.array(
        [[0.0, 400.0, 1400.0], [400.0, 0.0, 400.0], [1400.0, 400.0, 0.0]],
        dtype=float,
    )
    c_demo = analizar_conectividad_funcional(
        parches_demo,
        area_paisaje_ha=500.0,
        d_disp_m=400.0,
        dist_matrix_m=dist_demo,
        evaluar_perdida_uea=True,
    )
    p_puente = next(r for r in c_demo["ranking_parches_dpc"] if r["parche_id"] == 2)
    suma_id = round(p_puente["dPC_intra_pct"] + p_puente["dPC_flux_pct"] + p_puente["dPC_connector_pct"], 3)
    assert abs(suma_id - p_puente["dPC_total_pct"]) < 0.02, "Error en identidad dPC!"
    print(f"  [Test 1 - Predio Puente 5 ha] ECA={c_demo['ECA_ha']} ha | dPC={p_puente['dPC_total_pct']}% "
          f"= intra({p_puente['dPC_intra_pct']}%) + flux({p_puente['dPC_flux_pct']}%) + conn({p_puente['dPC_connector_pct']}%)")
    print(f"  [Test 1 - Rol detectado]      {p_puente['rol_ecologico']}")
    print(f"  [Test 1 - Pérdida UEA]        {c_demo['contribucion_uea_paisaje']}")

    # 2. Prueba end-to-end sobre raster sintético (200x200 px a 25 m = 2500 ha)
    cov = np.full((200, 200), 7, dtype=np.uint8)  # Matriz de pastos (clase 7)
    cov[15:85, 15:85] = 9    # Gran bosque norte (306 ha)
    cov[92:108, 92:108] = 9  # Predio puente central dentro de UEA (16 ha)
    cov[115:185, 115:185] = 9  # Gran bosque sur (306 ha)
    cov[10:30, 160:190] = 1  # Núcleo urbano pequeño

    valid = np.ones_like(cov, dtype=bool)
    uea = np.zeros_like(cov, dtype=bool)
    uea[75:125, 75:125] = True  # UEA central enfocada en el corredor

    leyenda_demo = {1: "Tejido Urbano", 7: "Pastos", 9: "Bosque Denso"}
    ext = analizar_extension_y_fragmentacion(
        cov_arr=cov,
        valid_mask=valid,
        pixel_size_m=25.0,
        natural_ids=(9,),
        urbano_ids=(1,),
        leyenda=leyenda_demo,
        profundidad_borde_m=50.0,
        min_parche_ha=1.0,
        uea_mask=uea,
    )
    conn = analizar_conectividad_funcional(
        ext["parches_grafo"],
        area_paisaje_ha=ext["area_paisaje_ha"],
        d_disp_m=400.0,
        evaluar_perdida_uea=True,
    )
    salud = calcular_indice_salud_seea(
        ext_res=ext,
        conn_res=conn,
        regimen="rural",
        integridad_riparia_pct=68.0,
        metricas_fractales_uea={"n_fichas": 3, "d2d_promedio": 1.816, "lai_promedio": 4.8, "davinci_promedio": 1.02},
    )
    print(f"  [Test 2 - Raster 2500 ha]     UEA={ext['area_uea_ha']} ha | Bosque UEA={ext['pct_natural_uea']}% | Núcleo={ext['ratio_nucleo_pct']}%")
    print(f"  [Test 2 - Conectividad]       PC={conn['PC']} | ECA={conn['ECA_ha']} ha | Parches={conn['n_nodos_grafo']}")
    print(f"  [Test 2 - Salud SEEA-EA]      {salud['indice_salud_0_100']}/100 ({salud['categoria_salud']}) | Completitud={salud['completitud_datos_pct']}%")
    print("Benchmark Fase 2 completado con éxito.")


if __name__ == "__main__":
    _ejecutar_benchmark_local()