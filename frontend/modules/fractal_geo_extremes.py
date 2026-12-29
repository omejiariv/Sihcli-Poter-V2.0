# frontend/modules/fractal_geo_extremes.py
"""
Fase 7C — Módulo Geo-Fractal: Correlación Geología (SGC / INGEOMINAS) vs. Red Hídrica,
Detección de Discordancias Morfo-Litológicas y Firmas Fractales de Eventos Extremos
(Empinamiento Fluvial k_sn, Knickpoints, Espectro Multifractal Δα y Ley Frecuencia–Magnitud).

Opera al 100% en dos regímenes complementarios:
  - Régimen A (Solo DEM — sin requerir SGC completo): calcula k_sn exacto sobre D8,
    perfil longitudinal del cauce principal, detección automática de knickpoints,
    espectro multifractal f(α) (Chhabra–Jensen, Δα, asimetría), ley de potencia de
    parches extremos (exponente β de Malamud y dimensión de contorno D_p) e Índice
    Sintético de Eventos Extremos (I_EXT 0–100).
  - Régimen B (Con capa geológica parcial o total — PostGIS, archivo local o URL):
    cruza la litología disponible (reportando explícitamente el % de cobertura sobre
    el polígono), calcula entropía litológica de Shannon, firma fractal (D2D, Dd, k_sn,
    lineamientos) por cada unidad de roca y detecta automáticamente zonas de
    **Discordancia Morfo-Litológica** (knickpoints sin contacto litológico,
    fracturamiento anómalo en rocas masivas o anomalías de densidad de drenaje).

El núcleo matemático NO importa Streamlit para facilitar pruebas CLI y reutilización.
"""

from __future__ import annotations

import base64
import html
import io
import json
import math
import os
import re
import tempfile
import zipfile
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import geopandas as gpd
import numpy as np
import pandas as pd
from PIL import Image, ImageDraw
from scipy import ndimage
from shapely.geometry import Point, Polygon, mapping, shape
from shapely.ops import unary_union
from skimage import measure, morphology

try:
    from modules import fractal_aleph_ingest as fai
    from modules import fractal_batch_publisher as fbp
    from modules import fractal_hydro_risk as fhr
    from modules import fractal_library_db as flib
except ImportError:
    import fractal_aleph_ingest as fai
    import fractal_batch_publisher as fbp
    import fractal_hydro_risk as fhr
    import fractal_library_db as flib


def _esc(val: Any) -> str:
    return html.escape(str("" if val is None else val))


def _b64_png(png_bytes: bytes) -> str:
    return base64.b64encode(png_bytes).decode("ascii")


# ==============================================================================
# 1. CÁLCULO DE k_sn (FLINT / WOBUS), PERFIL LONGITUDINAL Y KNICKPOINTS
# ==============================================================================
def calcular_ksn_y_knickpoints(
    hidro: Dict[str, Any],
    bbox_wgs84: Tuple[float, float, float, float],
    pixel_size_m: float,
    theta_ref: float = 0.45,
    percentil_knickpoint: float = 92.0,
) -> Dict[str, Any]:
    """
    Calcula el Índice de Empinamiento Fluvial Normalizado (k_sn = S * A^theta_ref)
    sobre la red D8, extrae el perfil longitudinal del cauce principal y detecta
    knickpoints (saltos anómalos de energía / neotectónica / contactos / represamientos).
    """
    h, w = hidro["shape"]
    vm = hidro["valid_mask"]
    dem_fill = hidro["dem_fill"].astype(np.float64)
    acc = hidro["acc"].astype(np.float64)
    recv_idx = hidro["recv_idx"]
    st_mask = hidro["stream_mask"] & vm
    px_m = max(1.0, float(pixel_size_m))
    theta = float(np.clip(theta_ref, 0.25, 0.70))

    ksn_grid = np.full((h, w), np.nan, dtype=np.float64)
    slope_ch = np.full((h, w), np.nan, dtype=np.float64)

    ys, xs = np.nonzero(st_mask)
    if ys.size < 5:
        return {
            "ksn_grid": ksn_grid,
            "knickpoints": [],
            "perfil_principal": pd.DataFrame(),
            "stats_ksn": {
                "ksn_mediano": 0.0,
                "ksn_p90": 0.0,
                "ksn_max": 0.0,
                "ratio_p95_p50": 1.0,
                "n_knickpoints": 0,
                "theta_ref": theta,
            },
        }

    # Pendiente de canal suavizada por ventana longitudinal (criterio Wobus et al.:
    # caída vertical >= 15 m o recorrido >= max(240 m, 6 px), hasta 14 pasos D8) para eliminar
    # el efecto diente de sierra causado por escalones planos del Priority-Flood sobre el DEM.
    area_m2 = np.maximum(1.0, acc) * (px_m ** 2)
    dist_min_w = max(240.0, px_m * 6.0)
    dz_min_w = 15.0
    max_pasos_w = 14
    for y, x in zip(ys.tolist(), xs.tolist()):
        cy, cx = y, x
        z0 = dem_fill[y, x]
        z_end = z0
        d_tot = 0.0
        acc_path = [area_m2[y, x]]
        for _ in range(max_pasos_w):
            rn = int(recv_idx[cy, cx])
            if rn < 0:
                break
            ny, nx_ = divmod(rn, w)
            if not vm[ny, nx_]:
                break
            d_tot += math.hypot(nx_ - cx, ny - cy) * px_m
            cy, cx = ny, nx_
            z_end = dem_fill[cy, cx]
            acc_path.append(area_m2[cy, cx])
            if d_tot >= dist_min_w and (z0 - z_end) >= dz_min_w:
                break
        if d_tot < 1.0:
            continue
        slp = max(0.0005, (z0 - z_end) / d_tot)
        a_mid = acc_path[len(acc_path) // 2]
        slope_ch[y, x] = slp
        ksn_grid[y, x] = slp * (a_mid ** theta)

    ksn_vals = ksn_grid[st_mask & np.isfinite(ksn_grid)]
    if ksn_vals.size < 5:
        ksn_med, ksn_p90, ksn_p95, ksn_max = 0.0, 0.0, 0.0, 0.0
    else:
        ksn_med = float(np.median(ksn_vals))
        ksn_p90 = float(np.percentile(ksn_vals, 90))
        ksn_p95 = float(np.percentile(ksn_vals, 95))
        ksn_max = float(np.max(ksn_vals))
    ratio_conc = ksn_p95 / max(1e-3, ksn_med)

    # Detectar Knickpoints: celdas con k_sn >= percentil umbral y separación espacial mínima
    thr_kp = float(np.percentile(ksn_vals, np.clip(percentil_knickpoint, 80.0, 99.0))) if ksn_vals.size else 9999.0
    thr_kp = max(thr_kp, ksn_med * 1.65)
    kp_ys, kp_xs = np.nonzero(st_mask & np.isfinite(ksn_grid) & (ksn_grid >= thr_kp))
    knickpoints: List[Dict[str, Any]] = []
    if kp_ys.size > 0:
        ord_kp = np.argsort(ksn_grid[kp_ys, kp_xs])[::-1]
        min_sep_px = max(4.0, min(h, w) / 22.0)
        usados: List[Tuple[int, int]] = []
        ksn_std = max(1e-3, float(np.std(ksn_vals)))
        for idx_k in ord_kp:
            if len(knickpoints) >= 25:
                break
            yk, xk = int(kp_ys[idx_k]), int(kp_xs[idx_k])
            if any(math.hypot(yk - uy, xk - ux) < min_sep_px for uy, ux in usados):
                continue
            usados.append((yk, xk))
            lo_k, la_k = fhr._px_a_lonlat(xk, yk, bbox_wgs84, w, h)
            kv = float(ksn_grid[yk, xk])
            z_sc = (kv - ksn_med) / ksn_std
            a_km2 = float(area_m2[yk, xk]) / 1e6
            slp_p = float(slope_ch[yk, xk]) * 100.0
            sev = "Crítico (Z≥3)" if z_sc >= 3.0 else ("Fuerte (Z≥2)" if z_sc >= 2.0 else "Moderado")
            knickpoints.append({
                "id": len(knickpoints) + 1,
                "lat": la_k,
                "lon": lo_k,
                "px_x": xk,
                "px_y": yk,
                "z_msnm": round(float(dem_fill[yk, xk]), 1),
                "ksn": round(kv, 1),
                "z_score_ksn": round(z_sc, 2),
                "pendiente_canal_pct": round(slp_p, 1),
                "area_drenada_km2": round(a_km2, 3),
                "severidad": sev,
            })

    # Trazar perfil longitudinal del cauce principal (desde la salida con mayor acc hacia arriba)
    perfil_rows: List[Dict[str, Any]] = []
    # Construir lista de aportantes inversos sobre `st_mask`
    padres: Dict[int, List[int]] = {}
    for y, x in zip(ys.tolist(), xs.tolist()):
        u = y * w + x
        r = int(recv_idx[y, x])
        if r >= 0:
            ry, rx = divmod(r, w)
            if st_mask[ry, rx]:
                padres.setdefault(r, []).append(u)

    # Salida principal = celda de `st_mask` con máxima acumulación
    idx_out = int(np.argmax(acc[ys, xs]))
    curr = int(ys[idx_out]) * w + int(xs[idx_out])
    camino_rev = [curr]
    visit_p = {curr}
    while True:
        aps = [p_u for p_u in padres.get(curr, []) if p_u not in visit_p]
        if not aps:
            break
        # Seguir el afluente con mayor área acumulada
        nxt_up = max(aps, key=lambda u_i: float(acc[u_i // w, u_i % w]))
        visit_p.add(nxt_up)
        camino_rev.append(nxt_up)
        curr = nxt_up
        if len(camino_rev) > h * w:
            break

    camino_cab_a_sal = list(reversed(camino_rev))
    dist_km = 0.0
    prev_xy = None
    for nd in camino_cab_a_sal:
        yn, xn = divmod(nd, w)
        if prev_xy is not None:
            dist_km += math.hypot(xn - prev_xy[0], yn - prev_xy[1]) * px_m / 1000.0
        prev_xy = (xn, yn)
        kv_n = float(ksn_grid[yn, xn]) if np.isfinite(ksn_grid[yn, xn]) else 0.0
        perfil_rows.append({
            "dist_km": round(dist_km, 3),
            "z_msnm": round(float(dem_fill[yn, xn]), 1),
            "ksn": round(kv_n, 1),
            "es_knickpoint": bool(kv_n >= thr_kp and thr_kp > 0),
        })

    df_perf = pd.DataFrame(perfil_rows)
    if not df_perf.empty and len(df_perf) >= 5:
        df_perf["ksn"] = (
            df_perf["ksn"].rolling(window=5, center=True, min_periods=1).median().round(1)
        )
        df_perf["es_knickpoint"] = df_perf["ksn"] >= thr_kp

    return {
        "ksn_grid": ksn_grid,
        "knickpoints": knickpoints,
        "perfil_principal": df_perf,
        "stats_ksn": {
            "ksn_mediano": round(ksn_med, 1),
            "ksn_p90": round(ksn_p90, 1),
            "ksn_p95": round(ksn_p95, 1),
            "ksn_max": round(ksn_max, 1),
            "ratio_p95_p50": round(ratio_conc, 2),
            "n_knickpoints": len(knickpoints),
            "umbral_knickpoint_ksn": round(thr_kp, 1),
            "theta_ref": theta,
        },
    }


# ==============================================================================
# 2. ESPECTRO MULTIFRACTAL f(α) (CHHABRA & JENSEN 1989) Y LEY FRECUENCIA–MAGNITUD
# ==============================================================================
def calcular_espectro_multifractal_energia(
    campo_positivo: np.ndarray,
    valid_mask: np.ndarray,
    occ_min: float = 0.50,
    q_min: float = -2.0,
    q_max: float = 4.0,
    n_q: int = 25,
) -> Dict[str, Any]:
    """
    Calcula el espectro multifractal f(α) vs. α y las dimensiones generalizadas D_q
    (Chhabra & Jensen, 1989) sobre un campo energético positivo (SPI / potencia erosiva)
    restringido a **cajas interiores anidadas con ocupación ≥ 50%** y momentos
    `q ∈ [-2.0, 4.0]`.

    Al construir un soporte diádico estrictamente anidado a partir de las cajas padre
    interiores (`occ >= 0.50`), la masa ∑μ_i(ε) = 1 se conserva de forma exacta entre
    escalas sin ruido de bordes irregulares, garantizando una campana f(α) suave,
    unimodal y cóncava con D₀ ≥ D₁ ≥ D₂.
    """
    vm = np.asarray(valid_mask, dtype=bool)
    raw = np.where(vm & np.isfinite(campo_positivo), np.maximum(0.0, campo_positivo), 0.0).astype(np.float64)
    vals_v = raw[vm]
    if vals_v.size < 64 or float(np.sum(vals_v)) <= 1e-6:
        return {
            "delta_alpha": 0.0, "alpha_min": 0.0, "alpha_max": 0.0, "alpha_0": 0.0,
            "asimetria": 1.0, "d0": 0.0, "d1": 0.0, "d2": 0.0,
            "n_cajas_padre": 0, "escalas_px": [], "curva": pd.DataFrame(),
        }

    # Medida energética positiva con piso basal suave (evita divergencia de q < 0 en fondos planos)
    pos_v = vals_v[vals_v > 0]
    p10 = float(np.percentile(pos_v, 10)) if pos_v.size > 0 else 0.1
    base_floor = max(0.15, p10 * 0.5)
    arr_val_e = base_floor + np.power(raw, 1.35)
    med_e = float(np.median(arr_val_e[vm]))
    arr_e = np.where(vm, arr_val_e, med_e)

    # Recortar al bounding box efectivo del polígono
    ys, xs = np.nonzero(vm)
    y0, y1 = int(ys.min()), int(ys.max()) + 1
    x0, x1 = int(xs.min()), int(xs.max()) + 1
    arr_c = arr_e[y0:y1, x0:x1]
    vm_c = vm[y0:y1, x0:x1]
    hc, wc = arr_c.shape
    min_c = min(hc, wc)

    # Elegir la mayor escala diádica s_max que conserve >= 6 cajas padre interiores (occ >= 50%)
    s_max = None
    for k in range(6, 2, -1):
        cand = 2 ** k
        if cand > min_c // 2:
            continue
        nh, nw = hc // cand, wc // cand
        if nh < 2 or nw < 2:
            continue
        occ_max = vm_c[: nh * cand, : nw * cand].reshape(nh, cand, nw, cand).mean(axis=(1, 3))
        if int(np.count_nonzero(occ_max >= occ_min)) >= 6:
            s_max = cand
            break

    if s_max is None:
        for cand in (16, 8):
            nh, nw = hc // cand, wc // cand
            if nh >= 2 and nw >= 2:
                occ_max = vm_c[: nh * cand, : nw * cand].reshape(nh, cand, nw, cand).mean(axis=(1, 3))
                if int(np.count_nonzero(occ_max >= occ_min)) >= 3:
                    s_max = cand
                    break

    if s_max is None:
        return {
            "delta_alpha": 0.0, "alpha_min": 0.0, "alpha_max": 0.0, "alpha_0": 0.0,
            "asimetria": 1.0, "d0": 0.0, "d1": 0.0, "d2": 0.0,
            "n_cajas_padre": 0, "escalas_px": [], "curva": pd.DataFrame(),
        }

    nh_max, nw_max = hc // s_max, wc // s_max
    arr_trim = arr_c[: nh_max * s_max, : nw_max * s_max].copy()
    vm_trim = vm_c[: nh_max * s_max, : nw_max * s_max]

    occ_coarse = vm_trim.reshape(nh_max, s_max, nw_max, s_max).mean(axis=(1, 3))
    parent_keep = occ_coarse >= occ_min
    n_parents = int(np.count_nonzero(parent_keep))

    # Soporte diádico estrictamente anidado dentro de las cajas padre interiores
    support_px = np.repeat(np.repeat(parent_keep, s_max, axis=0), s_max, axis=1)
    arr_nested = np.where(support_px, arr_trim, 0.0)

    # Imputar subpíxeles de borde (<50% fuera del polígono dentro de una caja padre aceptada)
    # con la media válida de su propia caja padre para conservar aditividad sin sesgos artificiales
    for py in range(nh_max):
        for px in range(nw_max):
            if not parent_keep[py, px]:
                continue
            r0, r1 = py * s_max, (py + 1) * s_max
            c0, c1 = px * s_max, (px + 1) * s_max
            sub_v = vm_trim[r0:r1, c0:c1]
            if not np.all(sub_v) and np.any(sub_v):
                sub_a = arr_nested[r0:r1, c0:c1]
                sub_a[~sub_v] = float(np.mean(sub_a[sub_v]))

    scales: List[int] = []
    sc_cur = 2
    while sc_cur <= s_max:
        scales.append(sc_cur)
        sc_cur *= 2
    if len(scales) < 3:
        scales = [1] + scales

    hp, wp = arr_nested.shape
    L_ref = float(max(hp, wp))
    log_eps: List[float] = []
    mu_por_escala: List[np.ndarray] = []

    for sc in scales:
        nh, nw = hp // sc, wp // sc
        m_sub = arr_nested.reshape(nh, sc, nw, sc).sum(axis=(1, 3))
        s_sub = support_px.reshape(nh, sc, nw, sc).all(axis=(1, 3))
        vals_m = m_sub[s_sub]
        if vals_m.size < 4:
            continue
        mu = vals_m / max(1e-15, float(np.sum(vals_m)))
        log_eps.append(math.log(float(sc) / L_ref))
        mu_por_escala.append(mu)

    if len(log_eps) < 3:
        return {
            "delta_alpha": 0.0, "alpha_min": 0.0, "alpha_max": 0.0, "alpha_0": 0.0,
            "asimetria": 1.0, "d0": 0.0, "d1": 0.0, "d2": 0.0,
            "n_cajas_padre": n_parents, "escalas_px": scales, "curva": pd.DataFrame(),
        }

    x_le = np.array(log_eps, dtype=np.float64)
    qs = np.linspace(float(q_min), float(q_max), int(n_q))
    filas_q: List[Dict[str, Any]] = []
    d_q_map: Dict[float, float] = {}

    for q in qs:
        num_alpha = []
        num_f = []
        log_tau = []
        for mu in mu_por_escala:
            log_mu = np.log(np.maximum(1e-15, mu))
            lw = q * log_mu
            lw_shift = lw - np.max(lw)
            w_q = np.exp(lw_shift)
            s_w = float(np.sum(w_q))
            p_q = w_q / max(1e-30, s_w)
            log_pq = np.log(np.maximum(1e-30, p_q))

            num_alpha.append(float(np.sum(p_q * log_mu)))
            num_f.append(float(np.sum(p_q * log_pq)))
            log_tau.append(math.log(max(1e-30, s_w)) + float(np.max(lw)))

        alpha_q = float(np.polyfit(x_le, np.array(num_alpha), 1)[0])
        f_q = float(np.polyfit(x_le, np.array(num_f), 1)[0])
        if abs(q - 1.0) < 1e-6:
            d_q = alpha_q
        else:
            tau_q = float(np.polyfit(x_le, np.array(log_tau), 1)[0])
            d_q = tau_q / (q - 1.0)

        d_q_map[round(float(q), 2)] = float(np.clip(d_q, 0.0, 2.0))
        filas_q.append({
            "q": round(float(q), 2),
            "alpha": round(float(np.clip(alpha_q, 0.2, 4.5)), 4),
            "f_alpha": round(float(np.clip(f_q, 0.0, 2.0)), 4),
            "Dq": round(float(np.clip(d_q, 0.0, 2.0)), 4),
        })

    # Ordenar por alpha ascendente (q de +4 a -2) para trazado limpio de izquierda a derecha en la campana
    df_mf = pd.DataFrame(filas_q).sort_values("q", ascending=False).reset_index(drop=True)
    a_min = float(df_mf["alpha"].min())
    a_max = float(df_mf["alpha"].max())
    row_q0 = df_mf[df_mf["q"] == 0.0]
    a_0 = float(row_q0["alpha"].iloc[0]) if not row_q0.empty else 0.5 * (a_min + a_max)
    delta_a = max(0.0, a_max - a_min)
    lado_izq = max(1e-4, a_0 - a_min)
    lado_der = max(1e-4, a_max - a_0)
    asimetria = lado_izq / lado_der

    return {
        "delta_alpha": round(delta_a, 3),
        "alpha_min": round(a_min, 3),
        "alpha_max": round(a_max, 3),
        "alpha_0": round(a_0, 3),
        "asimetria": round(float(np.clip(asimetria, 0.1, 10.0)), 2),
        "d0": round(d_q_map.get(0.0, 0.0), 3),
        "d1": round(d_q_map.get(1.0, 0.0), 3),
        "d2": round(d_q_map.get(2.0, 0.0), 3),
        "n_cajas_padre": n_parents,
        "escalas_px": scales,
        "curva": df_mf,
    }


def calcular_ley_potencia_cicatrices(
    mask_extremo: np.ndarray,
    pixel_size_m: float,
) -> Dict[str, Any]:
    """
    Estima la ley de potencia Frecuencia–Magnitud p(A) ∝ A^(-β) (Malamud et al. 2004 /
    Clauset-Shalizi-Newman MLE) y la Dimensión Fractal de Contorno D_p (P ∝ A^(D_p/2))
    sobre los parches de alta energía erosiva / escarpes críticos.
    """
    m = np.asarray(mask_extremo, dtype=bool)
    lbl = measure.label(m, connectivity=2)
    n_tot = int(lbl.max())
    if n_tot < 5:
        return {
            "n_parches": n_tot, "beta_malamud": None, "d_contorno_dp": None,
            "area_max_ha": 0.0, "lacunaridad_extrema": None,
        }

    px_ha = (float(pixel_size_m) ** 2) / 10000.0
    props = measure.regionprops(lbl)
    areas_px = np.array([float(pr.area) for pr in props if pr.area >= 2], dtype=np.float64)
    perims_px = np.array([max(4.0, float(pr.perimeter)) for pr in props if pr.area >= 2], dtype=np.float64)

    if areas_px.size < 5:
        return {
            "n_parches": n_tot, "beta_malamud": None, "d_contorno_dp": None,
            "area_max_ha": round(float(np.max(areas_px)) * px_ha, 2) if areas_px.size else 0.0,
            "lacunaridad_extrema": None,
        }

    # Exponente de cola β (MLE de Clauset sobre cola superior >= percentil 35)
    a_min = max(2.0, float(np.percentile(areas_px, 35)))
    cola = areas_px[areas_px >= a_min]
    if cola.size >= 5:
        denom = float(np.sum(np.log(cola / a_min)))
        beta_mle = 1.0 + (float(cola.size) / max(1e-6, denom))
        beta_out = round(float(np.clip(beta_mle, 1.1, 4.5)), 2)
    else:
        beta_out = None

    # Dimensión fractal de contorno D_p (log P = (D_p/2) * log A + c)
    sel_dp = (areas_px >= 4.0) & (perims_px > 0)
    if int(np.count_nonzero(sel_dp)) >= 5:
        slp_pa = float(np.polyfit(np.log(areas_px[sel_dp]), np.log(perims_px[sel_dp]), 1)[0])
        dp_out = round(float(np.clip(2.0 * slp_pa, 1.0, 1.95)), 3)
    else:
        dp_out = None

    _, _, lac_e = fbp.calcular_boxcounting_y_lacunaridad_rapido(m)
    return {
        "n_parches": n_tot,
        "beta_malamud": beta_out,
        "d_contorno_dp": dp_out,
        "area_max_ha": round(float(np.max(areas_px)) * px_ha, 2),
        "lacunaridad_extrema": lac_e,
    }


# ==============================================================================
# 3. INGESTA FLEXIBLE DE GEOLOGÍA (POSTGIS / ARCHIVO LOCAL / URL) Y CORRELACIÓN
# ==============================================================================
def autodescubrir_tablas_geologia_supabase() -> List[Dict[str, Any]]:
    """Busca en Supabase `public` cualquier tabla vectorial que represente geología/litología SGC."""
    try:
        from sqlalchemy import text
        from modules.db_manager import get_engine

        engine = get_engine()
        with engine.begin() as conn:
            conn.execute(text("SET LOCAL statement_timeout = '8s'"))
            rows = conn.execute(
                text(
                    "SELECT table_name, column_name, data_type, udt_name "
                    "FROM information_schema.columns "
                    "WHERE table_schema = 'public' "
                    "ORDER BY table_name, ordinal_position"
                )
            ).fetchall()

        por_tb: Dict[str, Dict[str, Any]] = {}
        for tb, col, dt, udt in rows:
            tl = str(tb).lower()
            if not any(kw in tl for kw in ("hidrogeol", "geolog", "litolog", "sgc", "ingeom", "roca", "unidad_geo", "falla", "acuifer")):
                continue
            d = por_tb.setdefault(str(tb), {"tabla": str(tb), "geom_col": None, "cols": []})
            if str(udt).lower() == "geometry" or str(dt).lower() == "user-defined":
                if d["geom_col"] is None or "geom" in str(col).lower():
                    d["geom_col"] = str(col)
            else:
                d["cols"].append(str(col))

        return sorted(
            [v for v in por_tb.values() if v["geom_col"]],
            key=lambda x: (0 if "zonas_hidrogeologicas" in x["tabla"].lower() else (1 if "geolog" in x["tabla"].lower() else 2), x["tabla"]),
        )
    except Exception:
        return []


def cargar_geologia_desde_postgis_bbox(
    tabla: str,
    geom_col: str,
    attr_cols: List[str],
    bbox_wgs84: Tuple[float, float, float, float],
) -> Tuple[Optional[gpd.GeoDataFrame], Optional[str]]:
    """Recorta desde Supabase PostGIS solo los polígonos geológicos que intersectan el bbox del territorio."""
    if not tabla.replace("_", "").isalnum() or not geom_col.replace("_", "").isalnum():
        return None, "Nombre de tabla o geometría no válido."
    try:
        from sqlalchemy import text
        from modules.db_manager import get_engine

        cols_safe = [c for c in attr_cols if c.replace("_", "").isalnum()][:16]
        lon0, lat0, lon1, lat1 = [float(v) for v in bbox_wgs84]
        engine = get_engine()
        with engine.begin() as conn:
            conn.execute(text("SET LOCAL statement_timeout = '25s'"))
            p = ""
            for sch in ("public", "extensions"):
                ok = conn.execute(
                    text(
                        "SELECT 1 FROM pg_proc pr JOIN pg_namespace n ON pr.pronamespace=n.oid "
                        "WHERE n.nspname=:s AND pr.proname='st_asgeojson' LIMIT 1"
                    ),
                    {"s": sch},
                ).scalar()
                if ok:
                    p = f"{sch}."
                    break

            g_id = f'"{geom_col}"'
            g_4326 = (
                f"CASE WHEN {p}ST_SRID({g_id}) IN (0, 4326) "
                f"THEN {p}ST_SetSRID({g_id}, 4326) "
                f"ELSE {p}ST_Transform({g_id}, 4326) END"
            )
            env = f"{p}ST_MakeEnvelope(:x0, :y0, :x1, :y1, 4326)"
            sel = ", ".join(f'"{c}"' for c in cols_safe)
            sel_expr = f"{sel}, {p}ST_AsGeoJSON({g_4326}, 6) AS __gjson" if sel else f"{p}ST_AsGeoJSON({g_4326}, 6) AS __gjson"
            q = text(
                f'SELECT {sel_expr} FROM public."{tabla}" '
                f"WHERE {g_id} IS NOT NULL AND {p}ST_Intersects({g_4326}, {env}) LIMIT 1500"
            )
            rows = conn.execute(q, {"x0": lon0, "y0": lat0, "x1": lon1, "y1": lat1}).fetchall()

        if not rows:
            return gpd.GeoDataFrame(), None
        recs, geoms = [], []
        for r in rows:
            if not r[-1]:
                continue
            try:
                gm = shape(json.loads(r[-1]))
                if gm.is_empty:
                    continue
            except Exception:
                continue
            recs.append({cols_safe[i]: r[i] for i in range(len(cols_safe))})
            geoms.append(gm)
        if not geoms:
            return gpd.GeoDataFrame(), None
        gdf_pg = gpd.GeoDataFrame(recs, geometry=geoms, crs="EPSG:4326")
        cm = {c.lower(): c for c in gdf_pg.columns if c != "geometry"}
        if "unidad_geo" in cm:
            c_ug = cm["unidad_geo"]
            c_sg = cm.get("sigla") or cm.get("cod")
            c_pot = cm.get("potencial")
            etqs = []
            for _, rw in gdf_pg.iterrows():
                ug = str(rw.get(c_ug) or "").strip()
                sg = str(rw.get(c_sg) or "").strip() if c_sg else ""
                pt = str(rw.get(c_pot) or "").strip() if c_pot else ""
                base = f"{sg} — {ug}" if (sg and ug and sg.lower() not in ug.lower()) else (ug or sg or "Sin clasificar")
                if pt:
                    base = f"{base} [Pot: {pt}]"
                etqs.append(base)
            gdf_pg["unidad_geo_completa"] = etqs
        return gdf_pg, None
    except Exception as exc:
        return None, str(exc)


SGC_REST_ANTIOQUIA_UCG = (
    "https://srvags.sgc.gov.co/arcgis/rest/services/Geologia/"
    "Geologia_Por_Departamentos/MapServer/5/query"
)
SGC_REST_MGC_2023_UC = (
    "https://srvags.sgc.gov.co/arcgis/rest/services/Mapa_Geologico_Colombia/"
    "Mapa_Geologico_Colombia_V2023/MapServer/733/query"
)
SGC_REST_MGC_2020_UC = (
    "https://srvags.sgc.gov.co/arcpro/rest/services/Geologia/"
    "Mapa_Geologico_Colombiano_2020/MapServer/21/query"
)
SGC_WMS_MGC_2023 = (
    "https://srvags.sgc.gov.co/arcgis/services/Mapa_Geologico_Colombia/"
    "Mapa_Geologico_Colombia_V2023/MapServer/WMSServer"
)
SGC_WMS_MOV_MASA_100K = (
    "https://srvags.sgc.gov.co/arcgis/services/Mapa_Nacional_Amenaza_Mov_Masa_100K/"
    "Mapa_Nacional_Amenaza_Movimientos_Masa_100K/MapServer/WMSServer"
)


def _esri_rings_a_shapely(geom_esri: Dict[str, Any]) -> Optional[Any]:
    """Convierte una geometría poligonal Esri JSON (`rings`) a Shapely Polygon/MultiPolygon."""
    rings = geom_esri.get("rings") if isinstance(geom_esri, dict) else None
    if not rings:
        return None
    polys: List[Any] = []
    for ring in rings:
        if len(ring) >= 4:
            try:
                p = Polygon([(float(pt[0]), float(pt[1])) for pt in ring]).buffer(0)
                if not p.is_empty and p.area > 0:
                    polys.append(p)
            except Exception:
                continue
    if not polys:
        return None
    return unary_union(polys)


def cargar_geologia_desde_sgc_rest(
    bbox_wgs84: Tuple[float, float, float, float],
    servicio: str = "sgc_antioquia_ucg",
    timeout: int = 25,
) -> Tuple[Optional[gpd.GeoDataFrame], Optional[str], str]:
    """
    Consulta en vivo las unidades geológicas oficiales del Servicio Geológico Colombiano (SGC)
    vía ArcGIS REST API para el `bbox_wgs84` del territorio activo (sin descargar archivos pesados).

    Servicios soportados (con respaldo automático en cascada):
      - `sgc_antioquia_ucg`: Geología por Departamentos — Antioquia (`Geología_UCG`, Layer 5).
      - `sgc_mgc_2023`: Mapa Geológico de Colombia V2023 (`Unidades Cronoestratigráficas`, Layer 733).
    Retorna `(gdf_4326, error_msg, etiqueta_fuente_usada)`.
    """
    import requests

    lon0, lat0, lon1, lat1 = [round(float(v), 5) for v in bbox_wgs84]
    env_str = f"{lon0},{lat0},{lon1},{lat1}"

    if servicio == "sgc_mgc_2023":
        candidatos = [
            ("SGC Mapa Geológico de Colombia V2023 (Layer 733)", SGC_REST_MGC_2023_UC),
            ("SGC Geología Antioquia UCG (Layer 5)", SGC_REST_ANTIOQUIA_UCG),
            ("SGC Mapa Geológico Colombiano 2020 (Layer 21)", SGC_REST_MGC_2020_UC),
        ]
    else:
        candidatos = [
            ("SGC Geología Antioquia UCG (Layer 5)", SGC_REST_ANTIOQUIA_UCG),
            ("SGC Mapa Geológico de Colombia V2023 (Layer 733)", SGC_REST_MGC_2023_UC),
            ("SGC Mapa Geológico Colombiano 2020 (Layer 21)", SGC_REST_MGC_2020_UC),
        ]

    headers = {
        "User-Agent": "Mozilla/5.0 (SIHCLI-POTER-Fractaloteca/2.4; Geo-Fractal SGC)",
        "Accept": "application/json, application/geo+json, */*",
    }
    errores_red: List[str] = []

    for nombre_srv, url_q in candidatos:
        for fmt in ("geojson", "json"):
            params = {
                "where": "1=1",
                "geometry": env_str,
                "geometryType": "esriGeometryEnvelope",
                "inSR": "4326",
                "spatialRel": "esriSpatialRelIntersects",
                "outFields": "*",
                "returnGeometry": "true",
                "outSR": "4326",
                "resultRecordCount": "800",
                "f": fmt,
            }
            try:
                resp = requests.get(url_q, params=params, headers=headers, timeout=timeout)
                if resp.status_code != 200:
                    errores_red.append(f"{nombre_srv} ({fmt}): HTTP {resp.status_code}")
                    continue
                payload = resp.json()
                if isinstance(payload, dict) and payload.get("error"):
                    errores_red.append(f"{nombre_srv} ({fmt}): {payload['error'].get('message', 'Error REST')}")
                    continue

                feats = payload.get("features") or []
                if not feats:
                    continue

                recs: List[Dict[str, Any]] = []
                geoms: List[Any] = []
                for ft in feats:
                    if fmt == "geojson":
                        gm_raw = ft.get("geometry")
                        props = ft.get("properties") or {}
                        if not gm_raw:
                            continue
                        try:
                            gm = shape(gm_raw).buffer(0)
                        except Exception:
                            continue
                    else:
                        gm = _esri_rings_a_shapely(ft.get("geometry") or {})
                        props = ft.get("attributes") or {}
                    if gm is None or gm.is_empty:
                        continue
                    recs.append(dict(props))
                    geoms.append(gm)

                if not geoms:
                    continue

                gdf_sgc = gpd.GeoDataFrame(recs, geometry=geoms, crs="EPSG:4326")
                # Construir columna descriptiva unificada `unidad_sgc` (ej. "K2-Pi — Batolito Antioqueño")
                cm = {c.lower(): c for c in gdf_sgc.columns if c != "geometry"}
                c_simb = next((cm[k] for k in ("simbolouc", "simb_uc", "simb_ugc", "cod", "simbolo", "codigo", "uc") if k in cm), None)
                c_desc = next(
                    (
                        cm[k]
                        for k in ("descripcion", "desc_lito", "litologia", "nombre", "nom_unidad", "unidad_geo", "edad", "ambiente")
                        if k in cm
                    ),
                    None,
                )
                if c_simb or c_desc:
                    etqs = []
                    for _, rw in gdf_sgc.iterrows():
                        s_v = str(rw.get(c_simb) or "").strip() if c_simb else ""
                        d_v = str(rw.get(c_desc) or "").strip() if c_desc else ""
                        if s_v and d_v and s_v.lower() not in d_v.lower():
                            etqs.append(f"{s_v} — {d_v[:90]}")
                        else:
                            etqs.append((d_v or s_v or "Unidad SGC")[:100])
                    gdf_sgc["unidad_sgc"] = etqs
                return gdf_sgc, None, nombre_srv
            except Exception as exc:
                errores_red.append(f"{nombre_srv} ({fmt}): {exc}")
                continue

    return (
        None,
        "No se pudo descargar geometrías en vivo del SGC (" + " | ".join(errores_red[:2]) + "). "
        "Puedes usar `public.zonas_hidrogeologicas` en Supabase o subir tu archivo local.",
        "",
    )


def leer_geologia_desde_archivo_bytes(filename: str, file_bytes: bytes) -> Tuple[Optional[gpd.GeoDataFrame], Optional[str]]:
    """Lee una capa geológica subida en `.geojson`, `.json`, `.gpkg` o `.zip` (Shapefile)."""
    try:
        fn_l = str(filename or "").lower()
        if fn_l.endswith(".zip"):
            with tempfile.TemporaryDirectory() as td:
                zp = os.path.join(td, "geo.zip")
                with open(zp, "wb") as f:
                    f.write(file_bytes)
                with zipfile.ZipFile(zp, "r") as zf:
                    zf.extractall(td)
                shp_hit = None
                for root_d, _, files_d in os.walk(td):
                    for fn_i in files_d:
                        if fn_i.lower().endswith(".shp"):
                            shp_hit = os.path.join(root_d, fn_i)
                            break
                if not shp_hit:
                    return None, "El archivo .zip no contiene ningún `.shp` válido."
                gdf = gpd.read_file(shp_hit)
        else:
            gdf = gpd.read_file(io.BytesIO(file_bytes))

        if gdf is None or gdf.empty:
            return None, "La capa geológica cargada no contiene geometrías."
        gdf = gdf[gdf.geometry.notna() & (~gdf.geometry.is_empty)].copy()
        if gdf.crs is None:
            b = gdf.total_bounds
            if abs(b[0]) <= 180 and abs(b[2]) <= 180 and abs(b[1]) <= 90 and abs(b[3]) <= 90:
                gdf = gdf.set_crs(epsg=4326)
            else:
                gdf = gdf.set_crs(epsg=3116).to_crs(epsg=4326)
        elif gdf.crs.to_epsg() != 4326:
            gdf = gdf.to_crs("+proj=longlat +datum=WGS84 +no_defs")
        return gdf, None
    except Exception as exc:
        return None, f"Error leyendo capa geológica: {exc}"


def detectar_columna_litologia(gdf_geo: gpd.GeoDataFrame) -> str:
    """Detecta automáticamente la columna descriptiva de unidad litológica / SGC."""
    cols = [c for c in gdf_geo.columns if c != "geometry"]
    if not cols:
        return "index"
    prioridad = (
        "unidad_geo_completa", "unidad_sgc", "unidad_geo", "litologia", "desc_lito", "descripcion",
        "unidad", "nom_unidad", "nombre_uni", "simbolouc", "simbolo", "simb_ugc", "sigla", "cod",
        "uc", "ugc", "formacion", "roca", "tipo_roca", "clase", "nombre", "name",
    )
    cmap = {c.lower(): c for c in cols}
    for kw in prioridad:
        if kw in cmap:
            return cmap[kw]
    for kw in prioridad:
        for cl, cr in cmap.items():
            if kw in cl:
                return cr
    # Evitar columnas puramente numéricas / IDs
    for c in cols:
        if gdf_geo[c].dtype == object and c.lower() not in ("id", "fid", "objectid", "gid"):
            return c
    return cols[0]


def _clasificar_familia_roca(texto_lito: str) -> Tuple[str, str]:
    """Clasifica una descripción litológica SGC/Antioquia en familias mecánicas y comportamiento de drenaje esperado."""
    tl = str(texto_lito or "").lower()
    if any(k in tl for k in ("batolito", "granit", "granodior", "tonalit", "cuarzodior", "diorit", "gabro", "pluton", "intrusiv", "stock", "sabanalarga", "antioqueño", "antioqueno", "ovejas", "altavista", "buriticá", "buritica", "monzogran")):
        return "Ígnea Plutónica (Masiva)", "Dendrítica homogénea; baja anisotropía si no está fallada"
    if any(k in tl for k in ("esquist", "gneis", "neis", "anfibol", "migmat", "filit", "metamor", "serpentin", "dunita", "cajamarca", "ayurá", "ayura", "montebello", "arquía", "arquia", "milónit", "milonit")):
        return "Metamórfica (Foliada)", "Sub-paralela / enrejada guiada por foliación y fracturas"
    if any(k in tl for k in ("barroso", "kvb", "quebradagrande", "basalt", "andesit", "volcan", "volcán", "toba", "diabas", "piroclast", "porfid", "pórfid", "ofiolit", "espilit", "dacit", "riolit")):
        return "Volcánica / Ofiolítica (Básica)", "Alta resistencia; knickpoints frecuentes en contactos y zonas falladas"
    if any(k in tl for k in ("lleno", "antrop", "antróp", "escombrera")):
        return "Lleno Antrópico / Intervenido", "Material no consolidado de alta vulnerabilidad geotécnica e infiltración irregular"
    if any(k in tl for k in ("deslizamiento", "vertiente", "escombros", "lodos", "flujo", "coluv", "qd", "q2v")):
        return "Depósito de Vertiente / Deslizamiento (Cuaternario)", "Depósito heterogéneo de ladera; alta susceptibilidad a remoción y recarga local"
    if any(k in tl for k in ("aluv", "depósito", "deposito", "terraza", "cuatern", "fluvio", "llanura", "abanico", "qal", "qat", "q2al")):
        return "Depósito Cuaternario (Aluvial/Terraza)", "Alta permeabilidad, potencial acuífero elevado y menor pendiente"
    if any(k in tl for k in ("penderisco", "cañasgordas", "canasgordas", "urrao", "ksu", "kch", "chert", "amagá", "amaga", "clástic", "clastic", "turbidit", "arenisc", "lutit", "lodolit", "conglomer", "caliz", "sediment", "shale", "arcillolit", "limolit", "interestratif")):
        return "Sedimentaria / Metasedimentaria", "Contraste alternante duro–blando; drenaje enrejado/subdendrítico"
    return "Unidad Geológica General", "Comportamiento estructural de referencia"


def cruzar_geologia_con_red_y_discordancias(
    gdf_poligono: Any,
    gdf_geologia: Optional[gpd.GeoDataFrame],
    col_litologia: Optional[str],
    hidro: Dict[str, Any],
    res_ksn: Dict[str, Any],
    bbox_wgs84: Tuple[float, float, float, float],
    pixel_size_m: float,
) -> Dict[str, Any]:
    """
    Cruza la capa geológica (parcial o total) contra la grilla DEM/D8 del polígono:
      - Reporta % de cobertura geológica real dentro del polígono (soporta cobertura parcial).
      - Calcula para cada unidad litológica: % área, D2D de la red D8, Dd (km/km²),
        k_sn medio, densidad de lineamientos y pendiente media.
      - Identifica **Discordancias Morfo-Litológicas** (knickpoints sin contacto litológico,
        fracturamiento anómalo en roca masiva y anomalías de Dd).
    """
    h, w = hidro["shape"]
    vm = hidro["valid_mask"]
    n_valid = max(1, int(np.count_nonzero(vm)))
    px_m = float(pixel_size_m)
    px_ha = (px_m ** 2) / 10000.0

    if gdf_geologia is None or getattr(gdf_geologia, "empty", True):
        return {
            "tiene_geologia": False,
            "pct_cobertura_geologia": 0.0,
            "regimen_litologico": "Sin capa geológica SGC cargada (modo 100% DEM + Eventos Extremos)",
            "shannon_litologico_h": 0.0,
            "df_correlacion": pd.DataFrame(),
            "df_discordancias": pd.DataFrame(),
            "lito_id_grid": None,
            "lito_labels": {},
            "mask_contactos": np.zeros((h, w), dtype=bool),
            "mask_discordancia": np.zeros((h, w), dtype=bool),
        }

    # Recortar geología al polígono en EPSG:4326
    z_poly = gdf_poligono.copy()
    if z_poly.crs is None:
        z_poly = z_poly.set_crs(epsg=4326)
    elif z_poly.crs.to_epsg() != 4326:
        z_poly = z_poly.to_crs("+proj=longlat +datum=WGS84 +no_defs")
    poly_u = unary_union(z_poly.geometry.buffer(0))

    z_geo = gdf_geologia.copy()
    if z_geo.crs is None:
        z_geo = z_geo.set_crs(epsg=4326)
    elif z_geo.crs.to_epsg() != 4326:
        z_geo = z_geo.to_crs("+proj=longlat +datum=WGS84 +no_defs")

    col_l = col_litologia if (col_litologia and col_litologia in z_geo.columns) else detectar_columna_litologia(z_geo)
    z_geo = z_geo[z_geo.geometry.intersects(poly_u)].copy()
    if z_geo.empty:
        return {
            "tiene_geologia": False,
            "pct_cobertura_geologia": 0.0,
            "regimen_litologico": "La capa geológica cargada no intersecta este polígono (cobertura 0%).",
            "shannon_litologico_h": 0.0,
            "df_correlacion": pd.DataFrame(),
            "df_discordancias": pd.DataFrame(),
            "lito_id_grid": None,
            "lito_labels": {},
            "mask_contactos": np.zeros((h, w), dtype=bool),
            "mask_discordancia": np.zeros((h, w), dtype=bool),
        }

    # Rasterizar polígonos litológicos sobre la grilla exacta (h, w) del DEM usando PIL ImageDraw (cero deps extra)
    z_geo["__lito_lbl"] = (
        z_geo[col_l].fillna("Sin clasificar").astype(str).str.strip().replace("", "Sin clasificar")
        if col_l in z_geo.columns
        else "Unidad Geológica"
    )
    unidades_unicas = sorted(z_geo["__lito_lbl"].unique().tolist())
    lbl_to_id = {lbl: idx + 1 for idx, lbl in enumerate(unidades_unicas)}
    id_to_lbl = {idx + 1: lbl for idx, lbl in enumerate(unidades_unicas)}

    im_id = Image.new("I", (w, h), 0)
    dr_id = ImageDraw.Draw(im_id)

    def _dibujar_poly(poly_g: Any, val_id: int) -> None:
        if poly_g is None or poly_g.is_empty:
            return
        if poly_g.geom_type == "Polygon":
            pts = [fhr._lonlat_a_px(x, y, bbox_wgs84, w, h) for x, y in poly_g.exterior.coords]
            if len(pts) >= 3:
                dr_id.polygon(pts, fill=int(val_id))
        elif poly_g.geom_type in ("MultiPolygon", "GeometryCollection"):
            for sub_g in poly_g.geoms:
                _dibujar_poly(sub_g, val_id)

    feats_geo_clip: List[Dict[str, Any]] = []
    for _, row_g in z_geo.iterrows():
        try:
            inter_g = row_g.geometry.buffer(0).intersection(poly_u)
            lbl_i = row_g["__lito_lbl"]
            uid_i = lbl_to_id[lbl_i]
            _dibujar_poly(inter_g, uid_i)
            if not inter_g.is_empty and len(feats_geo_clip) < 400:
                fam_i, _ = _clasificar_familia_roca(lbl_i)
                feats_geo_clip.append({
                    "type": "Feature",
                    "geometry": mapping(inter_g.simplify(0.00009, preserve_topology=True)),
                    "properties": {
                        "uid": int(uid_i),
                        "unidad_litologica": lbl_i,
                        "familia_roca": fam_i,
                    },
                })
        except Exception:
            continue

    lito_grid = np.asarray(im_id, dtype=np.int32)
    lito_grid = np.where(vm, lito_grid, 0)
    mask_cubierta = vm & (lito_grid > 0)
    n_cub = int(np.count_nonzero(mask_cubierta))
    pct_cob = round(n_cub / float(n_valid) * 100.0, 1)

    if n_cub < 20:
        return {
            "tiene_geologia": False,
            "pct_cobertura_geologia": pct_cob,
            "regimen_litologico": f"Cobertura geológica insuficiente ({pct_cob}%).",
            "shannon_litologico_h": 0.0,
            "df_correlacion": pd.DataFrame(),
            "df_discordancias": pd.DataFrame(),
            "lito_id_grid": None,
            "lito_labels": {},
            "mask_contactos": np.zeros((h, w), dtype=bool),
            "mask_discordancia": np.zeros((h, w), dtype=bool),
        }

    # Detectar contactos litológicos (fronteras entre dos unidades de roca diferentes > 0)
    c_x = (lito_grid[:, 1:] != lito_grid[:, :-1]) & (lito_grid[:, 1:] > 0) & (lito_grid[:, :-1] > 0)
    c_y = (lito_grid[1:, :] != lito_grid[:-1, :]) & (lito_grid[1:, :] > 0) & (lito_grid[:-1, :] > 0)
    mask_contactos = np.zeros((h, w), dtype=bool)
    mask_contactos[:, 1:] |= c_x
    mask_contactos[1:, :] |= c_y
    mask_contactos &= vm

    st_mask = hidro["stream_mask"] & vm
    mask_lin = (hidro["mask_crestas"] | hidro["mask_escarpes"]) & vm
    slp = hidro["slope_pct"]
    ksn_grid = res_ksn["ksn_grid"]

    # Estadísticas globales sobre la porción cubierta para detectar anomalías (Z-score)
    dd_global = (float(np.count_nonzero(st_mask & mask_cubierta)) * px_m / 1000.0) / max(0.01, (n_cub * (px_m ** 2) / 1e6))
    lin_global = float(np.count_nonzero(mask_lin & mask_cubierta)) / float(max(1, n_cub)) * 100.0
    ksn_cub_vals = ksn_grid[st_mask & mask_cubierta & np.isfinite(ksn_grid)]
    ksn_global_med = float(np.median(ksn_cub_vals)) if ksn_cub_vals.size else 0.0

    filas_corr: List[Dict[str, Any]] = []
    discordancias: List[Dict[str, Any]] = []
    mask_disc = np.zeros((h, w), dtype=bool)

    for uid, ulbl in id_to_lbl.items():
        m_u = mask_cubierta & (lito_grid == uid)
        n_u = int(np.count_nonzero(m_u))
        if n_u < 12:
            continue
        pct_u_poly = round(n_u / float(n_valid) * 100.0, 2)
        pct_u_cub = round(n_u / float(n_cub) * 100.0, 2)
        area_u_ha = round(n_u * px_ha, 1)
        area_u_km2 = max(0.005, area_u_ha / 100.0)

        m_st_u = st_mask & m_u
        dd_u = round((float(np.count_nonzero(m_st_u)) * px_m / 1000.0) / area_u_km2, 2)
        d2d_u, _, _ = fbp.calcular_boxcounting_y_lacunaridad_rapido(m_st_u)
        lin_pct_u = round(float(np.count_nonzero(mask_lin & m_u)) / float(n_u) * 100.0, 2)
        pend_u = round(float(np.nanmean(slp[m_u])), 1)
        kv_u = ksn_grid[m_st_u & np.isfinite(ksn_grid)]
        ksn_u = round(float(np.median(kv_u)), 1) if kv_u.size else None

        fam_roca, comp_esp = _clasificar_familia_roca(ulbl)

        # Evaluar concordancia vs. discordancia morfo-litológica por unidad
        alertas_u: List[str] = []
        if "Ígnea Plutónica" in fam_roca and lin_pct_u > max(18.0, lin_global * 1.45):
            alertas_u.append("Alta densidad de lineamientos en roca masiva (posible fracturamiento/falla no mapeada)")
            mask_disc |= (m_u & mask_lin)
        if "Depósito Cuaternario" in fam_roca and (dd_u > max(2.8, dd_global * 1.45) or (ksn_u is not None and ksn_u > ksn_global_med * 1.5)):
            alertas_u.append("Incisión/energía elevada en depósito aluvial-coluvial (posible neotectónica o intervención antrópica)")
            mask_disc |= (m_u & m_st_u)
        if dd_u < max(0.35, dd_global * 0.42) and "Depósito Cuaternario" not in fam_roca and area_u_ha >= 25.0:
            alertas_u.append("Densidad de drenaje anormalmente baja (posible saprolito profundo, coluvión o infiltración preferencial)")
            mask_disc |= m_u
        if ksn_u is not None and ksn_global_med > 0 and ksn_u > ksn_global_med * 1.65:
            alertas_u.append(f"Empinamiento fluvial anómalo (k_sn={ksn_u} vs mediana {ksn_global_med:.1f})")
            mask_disc |= (m_u & m_st_u)

        estado_c = "⚠️ Discordancia" if alertas_u else "✅ Concordante"
        filas_corr.append({
            "Unidad_Litologica": ulbl,
            "Familia_Roca": fam_roca,
            "Pct_Poligono": pct_u_poly,
            "Pct_Cubierto": pct_u_cub,
            "Area_ha": area_u_ha,
            "D2D_Red_en_Roca": d2d_u,
            "Dd_km_km2": dd_u,
            "ksn_Mediano": ksn_u,
            "Lineamientos_pct": lin_pct_u,
            "Pendiente_Media_pct": pend_u,
            "Estado_GeoFractal": estado_c,
            "Detalle": " · ".join(alertas_u) if alertas_u else comp_esp,
        })
        if alertas_u:
            discordancias.append({
                "Tipo_Discordancia": "Anomalía Litología–Drenaje",
                "Unidad_o_Punto": ulbl,
                "Familia_Roca": fam_roca,
                "Evidencia_Cuantitativa": f"Dd={dd_u} km/km² · Lin={lin_pct_u}% · k_sn={ksn_u}",
                "Interpretacion": " · ".join(alertas_u),
            })

    # Verificar Knickpoints alejados de contactos litológicos (> 150 m) dentro de la zona con geología
    dist_contacto_m = (
        ndimage.distance_transform_edt(~mask_contactos) * px_m
        if np.any(mask_contactos)
        else np.full((h, w), 9999.0, dtype=np.float64)
    )
    for kp in res_ksn.get("knickpoints") or []:
        xk, yk = int(kp["px_x"]), int(kp["px_y"])
        if not mask_cubierta[yk, xk]:
            continue
        dc_m = float(dist_contacto_m[yk, xk])
        roca_kp = id_to_lbl.get(int(lito_grid[yk, xk]), "Sin clasificar")
        if dc_m > max(150.0, px_m * 3.0):
            discordancias.append({
                "Tipo_Discordancia": "Knickpoint sin contacto litológico",
                "Unidad_o_Punto": f"KP #{kp['id']} ({kp['z_msnm']} m s.n.m.) sobre {roca_kp}",
                "Familia_Roca": _clasificar_familia_roca(roca_kp)[0],
                "Evidencia_Cuantitativa": f"k_sn={kp['ksn']} (Z={kp['z_score_ksn']}) · Dist. a contacto={dc_m:.0f} m",
                "Interpretacion": "Ruptura fuerte del perfil dentro de una misma litología SGC: posible falla oculta, dique, neotectónica o represamiento antiguo.",
            })
            rr0, rr1 = max(0, yk - 2), min(h, yk + 3)
            cc0, cc1 = max(0, xk - 2), min(w, xk + 3)
            mask_disc[rr0:rr1, cc0:cc1] = True

    df_corr = pd.DataFrame(filas_corr).sort_values("Pct_Poligono", ascending=False).reset_index(drop=True) if filas_corr else pd.DataFrame()
    df_disc = pd.DataFrame(discordancias)

    shannon_l = 0.0
    regimen = "Mosaico litológico"
    if not df_corr.empty:
        ps = df_corr["Pct_Cubierto"].values / max(1e-6, float(df_corr["Pct_Cubierto"].sum()))
        shannon_l = round(float(-np.sum(ps * np.log(np.maximum(1e-9, ps)))), 3)
        top_p = float(df_corr.iloc[0]["Pct_Cubierto"])
        top_u = str(df_corr.iloc[0]["Unidad_Litologica"])
        if top_p >= 80.0:
            regimen = f"Litología Única / Dominante ({top_u}: {top_p:.1f}%)"
        elif len(df_corr) >= 2 and (top_p + float(df_corr.iloc[1]["Pct_Cubierto"])) >= 80.0:
            regimen = f"Combinación Bimodal ({top_u} + {df_corr.iloc[1]['Unidad_Litologica']})"
        else:
            regimen = f"Mosaico Litológico Complejo ({len(df_corr)} unidades · H={shannon_l:.2f})"

    return {
        "tiene_geologia": True,
        "pct_cobertura_geologia": pct_cob,
        "regimen_litologico": regimen,
        "shannon_litologico_h": shannon_l,
        "n_unidades_litologicas": len(df_corr),
        "n_discordancias": len(df_disc),
        "df_correlacion": df_corr,
        "df_discordancias": df_disc,
        "lito_id_grid": lito_grid,
        "lito_labels": id_to_lbl,
        "mask_contactos": mask_contactos,
        "mask_discordancia": mask_disc & vm,
        "geojson_geologia": {"type": "FeatureCollection", "metadata": {"crs": "EPSG:4326"}, "features": feats_geo_clip},
    }


# ==============================================================================
# 4. ORQUESTADOR COMPLETO FASE 7C + RENDERIZADO DE 2 MAPAS HD + FOLIUM + EXPORTS
# ==============================================================================
def ejecutar_analisis_geofractal_y_extremos(
    gdf_poligono: Any,
    nombre_territorio: str,
    path_dem: str,
    gdf_geologia: Optional[gpd.GeoDataFrame] = None,
    col_litologia: Optional[str] = None,
    max_dim: int = 448,
    percentil_drenaje: float = 94.0,
    theta_ref: float = 0.45,
    percentil_knickpoint: float = 92.0,
) -> Dict[str, Any]:
    """Ejecuta el paquete completo Fase 7C (k_sn, Knickpoints, Multifractal Δα, Malamud β y Geología/Discordancias)."""
    rec_dem = fai._leer_y_recortar_raster_a_poligono(path_dem, gdf_poligono, max_dim=max_dim, es_cobertura=False)
    bbox = rec_dem["bbox_wgs84"]
    px_m = float(rec_dem["pixel_size_m"])
    lat_c, lon_c = rec_dem["centroide_latlon"]

    hidro = fhr.analizar_hidromorfologia_dem(
        dem_arr=rec_dem["arr"],
        valid_mask=rec_dem["valid_mask"],
        bbox_wgs84=bbox,
        pixel_size_m=px_m,
        percentil_drenaje=percentil_drenaje,
    )

    res_ksn = calcular_ksn_y_knickpoints(
        hidro=hidro,
        bbox_wgs84=bbox,
        pixel_size_m=px_m,
        theta_ref=theta_ref,
        percentil_knickpoint=percentil_knickpoint,
    )

    # Espectro multifractal sobre energía erosiva positiva (SPI)
    res_mf = calcular_espectro_multifractal_energia(hidro["spi"], hidro["valid_mask"])

    # Parches extremos (corredores SPI o escarpes con pendiente extrema)
    vm = hidro["valid_mask"]
    slp = hidro["slope_pct"]
    p90_slp = float(np.nanpercentile(slp[vm], 90)) if np.any(vm) else 35.0
    mask_extremo = vm & (hidro["mask_torrencial"] | (hidro["mask_escarpes"] & (slp >= p90_slp)))
    res_cic = calcular_ley_potencia_cicatrices(mask_extremo, px_m)

    # Índice Sintético de Firma de Eventos Extremos I_EXT (0–100)
    s_da = float(np.clip((res_mf["delta_alpha"] / 0.75) * 100.0, 0.0, 100.0))
    s_ksn_r = float(np.clip(((res_ksn["stats_ksn"]["ratio_p95_p50"] - 1.2) / 3.5) * 100.0, 0.0, 100.0))
    s_kp = float(np.clip((res_ksn["stats_ksn"]["n_knickpoints"] / 14.0) * 100.0, 0.0, 100.0))
    s_dp = float(np.clip(((float(res_cic["d_contorno_dp"] or 1.2) - 1.05) / 0.55) * 100.0, 0.0, 100.0))
    i_ext = round(float(np.clip(0.32 * s_da + 0.30 * s_ksn_r + 0.23 * s_kp + 0.15 * s_dp, 0.0, 100.0)), 1)
    cat_ext = (
        "Muy Alta / Evidencia Fuerte de Eventos Extremos" if i_ext >= 70.0
        else ("Alta / Morfología Activa" if i_ext >= 50.0 else ("Moderada" if i_ext >= 30.0 else "Baja / Relieve Equilibrado"))
    )

    # Correlación Geológica + Detección de Discordancias (soporta cobertura 0% a 100%)
    res_geo = cruzar_geologia_con_red_y_discordancias(
        gdf_poligono=gdf_poligono,
        gdf_geologia=gdf_geologia,
        col_litologia=col_litologia,
        hidro=hidro,
        res_ksn=res_ksn,
        bbox_wgs84=bbox,
        pixel_size_m=px_m,
    )

    # Renderizar los 2 mapas HD + overlays RGBA para Folium
    mapas = _renderizar_mapas_geofractal(
        hidro=hidro,
        res_ksn=res_ksn,
        res_geo=res_geo,
        mask_extremo=mask_extremo,
        bbox_wgs84=bbox,
        target_max_dim=max(560, min(920, int(max_dim) + 140)),
    )

    gj_disc = fhr._vectorizar_mascara_zonas_geojson(res_geo["mask_discordancia"], bbox, px_m, "discordancia_geologica", max_polys=60)
    gj_ext = fhr._vectorizar_mascara_zonas_geojson(mask_extremo, bbox, px_m, "cicatriz_energia_extrema", max_polys=80)

    return {
        "nombre_territorio": nombre_territorio,
        "bbox_wgs84": bbox,
        "centroide_latlon": (lat_c, lon_c),
        "pixel_size_m": round(px_m, 1),
        "area_km2": hidro["stats_dem"]["area_km2"],
        "i_extremos_0_100": i_ext,
        "categoria_extremos": cat_ext,
        "ksn": res_ksn,
        "multifractal": res_mf,
        "cicatrices": res_cic,
        "geologia": res_geo,
        "geojson_discordancias": gj_disc,
        "geojson_zonas_extremas": gj_ext,
        "mapas_png": mapas,
    }


def _renderizar_mapas_geofractal(
    hidro: Dict[str, Any],
    res_ksn: Dict[str, Any],
    res_geo: Dict[str, Any],
    mask_extremo: np.ndarray,
    bbox_wgs84: Tuple[float, float, float, float],
    target_max_dim: int = 620,
) -> Dict[str, bytes]:
    h, w = hidro["shape"]
    vm = hidro["valid_mask"]
    hs_u8 = hidro["hillshade_u8"]
    st_mask = hidro["stream_mask"] & vm
    recv_idx = hidro["recv_idx"]
    ksn_grid = res_ksn["ksn_grid"]

    scale = max(1.0, float(target_max_dim) / float(max(h, w, 1)))
    out_w = max(w, int(round(w * scale)))
    out_h = max(h, int(round(h * scale)))

    borde = vm ^ morphology.binary_erosion(vm, morphology.disk(1))
    b_hi = np.asarray(Image.fromarray((borde.astype(np.uint8) * 255)).resize((out_w, out_h), Image.NEAREST)) > 127
    vm_hi = np.asarray(Image.fromarray((vm.astype(np.uint8) * 255)).resize((out_w, out_h), Image.NEAREST)) > 127
    hs_hi = np.asarray(Image.fromarray(hs_u8).resize((out_w, out_h), Image.BILINEAR), dtype=np.float32)
    ext_hi = np.asarray(Image.fromarray((mask_extremo.astype(np.uint8) * 255)).resize((out_w, out_h), Image.NEAREST)) > 127

    # --- MAPA 1: EMPINAMIENTO FLUVIAL k_sn + KNICKPOINTS + ENERGÍA EXTREMA ---
    arr1 = np.full((out_h, out_w, 3), 248.0, dtype=np.float32)
    for ch in range(3):
        arr1[:, :, ch] = np.where(vm_hi, 0.70 * 244.0 + 0.30 * hs_hi, 248.0)
    arr1[ext_hi] = 0.55 * arr1[ext_hi] + 0.45 * np.array([249, 115, 22])
    arr1[b_hi] = np.array([15, 118, 110])
    img_ksn = Image.fromarray(np.clip(arr1, 0, 255).astype(np.uint8))
    dr1 = ImageDraw.Draw(img_ksn)

    ov_ksn = Image.new("RGBA", (out_w, out_h), (0, 0, 0, 0))
    dr_ov1 = ImageDraw.Draw(ov_ksn)

    ksn_vals = ksn_grid[st_mask & np.isfinite(ksn_grid)]
    q40 = float(np.percentile(ksn_vals, 40)) if ksn_vals.size else 20.0
    q75 = float(np.percentile(ksn_vals, 75)) if ksn_vals.size else 50.0
    q92 = float(np.percentile(ksn_vals, 92)) if ksn_vals.size else 90.0

    ys, xs = np.nonzero(st_mask)
    for y, x in zip(ys.tolist(), xs.tolist()):
        r = int(recv_idx[y, x])
        if r < 0:
            continue
        ry, rx = divmod(r, w)
        kv = float(ksn_grid[y, x]) if np.isfinite(ksn_grid[y, x]) else 0.0
        if kv >= q92:
            col, lw = (220, 38, 38), max(3, int(round(2.4 * scale)))
        elif kv >= q75:
            col, lw = (234, 88, 12), max(2, int(round(1.8 * scale)))
        elif kv >= q40:
            col, lw = (217, 119, 6), max(2, int(round(1.3 * scale)))
        else:
            col, lw = (14, 165, 233), max(1, int(round(1.0 * scale)))
        seg_p = [((x + 0.5) * scale, (y + 0.5) * scale), ((rx + 0.5) * scale, (ry + 0.5) * scale)]
        dr1.line(seg_p, fill=col, width=lw)
        dr_ov1.line(seg_p, fill=(*col, 235), width=lw)

    # Triángulos amarillos/negros en los Knickpoints
    for kp in res_ksn.get("knickpoints") or []:
        cx = (kp["px_x"] + 0.5) * scale
        cy = (kp["px_y"] + 0.5) * scale
        rad = max(5.0, min(out_w, out_h) / 78.0)
        tri = [(cx, cy - rad), (cx - rad * 0.9, cy + rad * 0.75), (cx + rad * 0.9, cy + rad * 0.75)]
        dr1.polygon(tri, fill=(250, 204, 21), outline=(15, 23, 42))

    # --- MAPA 2: GEOLOGÍA (SI EXISTE) O LINEAMIENTOS ESTRUCTURALES + DISCORDANCIAS ---
    arr2 = np.full((out_h, out_w, 3), 248.0, dtype=np.float32)
    for ch in range(3):
        arr2[:, :, ch] = np.where(vm_hi, 0.52 * 242.0 + 0.48 * hs_hi, 248.0)

    paleta_geo = [
        (253, 186, 116), (147, 197, 253), (134, 239, 172), (216, 180, 254),
        (253, 224, 71), (252, 165, 165), (94, 234, 212), (203, 213, 225),
        (249, 168, 212), (165, 180, 252), (190, 242, 100), (251, 146, 60),
    ]
    if res_geo.get("tiene_geologia") and res_geo.get("lito_id_grid") is not None:
        lg = res_geo["lito_id_grid"]
        lg_hi = np.asarray(Image.fromarray(lg.astype(np.int32)).resize((out_w, out_h), Image.NEAREST))
        for uid in sorted(res_geo["lito_labels"].keys()):
            col_u = np.array(paleta_geo[(uid - 1) % len(paleta_geo)], dtype=np.float32)
            m_u = vm_hi & (lg_hi == uid)
            arr2[m_u] = 0.35 * arr2[m_u] + 0.65 * col_u
        ct_hi = np.asarray(Image.fromarray((res_geo["mask_contactos"].astype(np.uint8) * 255)).resize((out_w, out_h), Image.NEAREST)) > 127
        arr2[ct_hi] = np.array([30, 41, 59])
        disc_hi = np.asarray(Image.fromarray((res_geo["mask_discordancia"].astype(np.uint8) * 255)).resize((out_w, out_h), Image.NEAREST)) > 127
        arr2[disc_hi] = 0.25 * arr2[disc_hi] + 0.75 * np.array([219, 39, 119])
    else:
        e_hi = np.asarray(Image.fromarray((hidro["mask_escarpes"].astype(np.uint8) * 255)).resize((out_w, out_h), Image.NEAREST)) > 127
        c_hi = np.asarray(Image.fromarray((hidro["mask_crestas"].astype(np.uint8) * 255)).resize((out_w, out_h), Image.NEAREST)) > 127
        arr2[e_hi] = np.array([180, 83, 9])
        arr2[c_hi] = np.array([78, 42, 18])
        arr2[ext_hi] = 0.35 * arr2[ext_hi] + 0.65 * np.array([220, 38, 38])

    st_hi = np.asarray(Image.fromarray((st_mask.astype(np.uint8) * 255)).resize((out_w, out_h), Image.NEAREST)) > 127
    arr2[st_hi] = np.array([12, 74, 110])
    arr2[b_hi] = np.array([15, 23, 42])
    img_geo = Image.fromarray(np.clip(arr2, 0, 255).astype(np.uint8))

    def _to_png(im: Image.Image) -> bytes:
        b = io.BytesIO()
        im.save(b, format="PNG", optimize=True)
        return b.getvalue()

    return {
        "mapa_ksn_knickpoints": _to_png(img_ksn),
        "mapa_geo_discordancias": _to_png(img_geo),
        "overlay_ksn_rgba": _to_png(ov_ksn),
    }


def construir_mapa_geofractal_folium(
    res_7c: Dict[str, Any],
    gdf_poligono: Any = None,
    en_medellin: bool = False,
) -> Any:
    """Construye visor Folium en Pantalla Completa con red k_sn, Knickpoints y Discordancias."""
    import folium
    from folium import plugins

    bbox = res_7c["bbox_wgs84"]
    lon_min, lat_min, lon_max, lat_max = bbox
    lat_c, lon_c = 0.5 * (lat_min + lat_max), 0.5 * (lon_min + lon_max)

    m = folium.Map(location=[lat_c, lon_c], zoom_start=13, tiles=None, control_scale=True, prefer_canvas=True)
    folium.TileLayer(
        tiles="https://tile.opentopomap.org/{z}/{x}/{y}.png",
        attr="© OpenTopoMap", name="⛰️ Topográfico (OpenTopoMap)", overlay=False, control=True, show=True, max_zoom=17,
    ).add_to(m)
    folium.TileLayer(
        tiles="https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
        attr="Esri World Imagery", name="🛰️ Satelital (Esri)", overlay=False, control=True, show=False, max_zoom=19,
    ).add_to(m)
    folium.TileLayer(tiles="OpenStreetMap", name="🗺️ OpenStreetMap", overlay=False, control=True, show=False).add_to(m)

    if gdf_poligono is not None and not getattr(gdf_poligono, "empty", True):
        try:
            z = gdf_poligono.copy()
            if z.crs is None:
                z = z.set_crs(epsg=4326)
            elif z.crs.to_epsg() != 4326:
                z = z.to_crs("+proj=longlat +datum=WGS84 +no_defs")
            fg_p = folium.FeatureGroup(name=f"🔷 Polígono ({res_7c['nombre_territorio']})", show=True)
            folium.GeoJson(
                data=json.loads(z[["geometry"]].to_json()),
                style_function=lambda _: {"color": "#0f766e", "weight": 2.6, "fillOpacity": 0.03, "dashArray": "6,4"},
            ).add_to(fg_p)
            fg_p.add_to(m)
        except Exception:
            pass

    mp = res_7c.get("mapas_png") or {}
    if mp.get("overlay_ksn_rgba"):
        folium.raster_layers.ImageOverlay(
            image="data:image/png;base64," + _b64_png(mp["overlay_ksn_rgba"]),
            bounds=[[lat_min, lon_min], [lat_max, lon_max]],
            opacity=0.92,
            name="⚡ Red Fluvial Coloreada por Empinamiento k_sn",
            overlay=True, control=True, show=True,
        ).add_to(m)

    gj_e = res_7c.get("geojson_zonas_extremas") or {}
    if gj_e.get("features"):
        fg_e = folium.FeatureGroup(name=f"🔥 Parches de Alta Energía / Cicatrices ({len(gj_e['features'])})", show=False)
        folium.GeoJson(
            data=gj_e,
            style_function=lambda _: {"color": "#ea580c", "weight": 1.4, "fillColor": "#f97316", "fillOpacity": 0.38},
            tooltip=folium.GeoJsonTooltip(fields=["zona_id", "area_ha"], aliases=["Parche #", "Área (ha):"]),
        ).add_to(fg_e)
        fg_e.add_to(m)

    gj_d = res_7c.get("geojson_discordancias") or {}
    if gj_d.get("features"):
        fg_d = folium.FeatureGroup(name=f"🟣 Zonas de Discordancia Geo-Fractal ({len(gj_d['features'])})", show=True)
        folium.GeoJson(
            data=gj_d,
            style_function=lambda _: {"color": "#be185d", "weight": 1.8, "fillColor": "#ec4899", "fillOpacity": 0.45},
            tooltip=folium.GeoJsonTooltip(fields=["zona_id", "area_ha"], aliases=["Discordancia #", "Área (ha):"]),
        ).add_to(fg_d)
        fg_d.add_to(m)

    kps = (res_7c.get("ksn") or {}).get("knickpoints") or []
    if kps:
        fg_k = folium.FeatureGroup(name=f"🔺 Knickpoints Anómalos k_sn ({len(kps)})", show=True)
        for kp in kps:
            col_kp = "#dc2626" if kp["z_score_ksn"] >= 3.0 else ("#ea580c" if kp["z_score_ksn"] >= 2.0 else "#facc15")
            folium.CircleMarker(
                location=[kp["lat"], kp["lon"]],
                radius=6,
                color="#0f172a",
                weight=1.5,
                fill=True,
                fill_color=col_kp,
                fill_opacity=0.95,
                tooltip=(
                    f"🔺 Knickpoint #{kp['id']} ({kp['severidad']}) · k_sn={kp['ksn']} (Z={kp['z_score_ksn']}) · "
                    f"Z={kp['z_msnm']} m · Pend={kp['pendiente_canal_pct']}% · A={kp['area_drenada_km2']} km²"
                ),
            ).add_to(fg_k)
        fg_k.add_to(m)

    # Capa vectorial directa de la geología recortada (Supabase zonas_hidrogeologicas / SGC REST / local)
    gg_d = res_7c.get("geologia") or {}
    gj_geo_v = gg_d.get("geojson_geologia") or {}
    if gj_geo_v.get("features"):
        _pal_hex = [
            "#fdba74", "#93c5fd", "#86efac", "#d8b4fe", "#fde047", "#fca5a5",
            "#5eead4", "#cbd5e1", "#f9a8d4", "#a5b4fc", "#bef264", "#fb923c",
        ]
        fg_gv = folium.FeatureGroup(
            name=f"🪨 Litología Recortada ({len(gj_geo_v['features'])} políg. · {gg_d.get('pct_cobertura_geologia', 0):.0f}%)",
            show=False,
        )
        folium.GeoJson(
            data=gj_geo_v,
            style_function=lambda ft: {
                "color": "#1e293b",
                "weight": 0.9,
                "fillColor": _pal_hex[(int((ft.get("properties") or {}).get("uid", 1)) - 1) % len(_pal_hex)],
                "fillOpacity": 0.50,
            },
            tooltip=folium.GeoJsonTooltip(
                fields=["unidad_litologica", "familia_roca"],
                aliases=["Unidad Geológica:", "Familia de Roca:"],
            ),
        ).add_to(fg_gv)
        fg_gv.add_to(m)

    try:
        from modules import fractal_wms_legend as fwl
    except ImportError:
        import fractal_wms_legend as fwl

    fwl.agregar_capas_sgc_wms_a_mapa(m, incluir_mov_masa=True, opacidad_geo=0.65, opacidad_mm=0.58)

    plugins.Fullscreen(position="topleft", title="Pantalla Completa", title_cancel="Salir", force_separate_button=True).add_to(m)
    plugins.MeasureControl(position="topleft", primary_length_unit="meters", secondary_length_unit="kilometers", primary_area_unit="hectares").add_to(m)
    plugins.MousePosition(position="bottomright", separator=" , ", prefix="WGS84:", num_digits=5).add_to(m)
    folium.LayerControl(collapsed=False, position="topright").add_to(m)
    m.fit_bounds([[lat_min, lon_min], [lat_max, lon_max]], padding=(14, 14))

    sk_l = (res_7c.get("ksn") or {}).get("stats_ksn") or {}
    secciones_7c = [
        {
            "titulo": "⚡ Empinamiento Fluvial (k_sn)",
            "match": "Empinamiento k_sn",
            "visible_inicial": True,
            "items": [
                {"color": "#dc2626", "forma": "line", "label": f"Crítico ≥ P92 (k_sn ≥ {sk_l.get('umbral_knickpoint_ksn', '—')})"},
                {"color": "#ea580c", "forma": "line", "label": "Alto (P75 – P92)"},
                {"color": "#d97706", "forma": "line", "label": f"Moderado (mediana ≈ {sk_l.get('ksn_mediano', '—')})"},
                {"color": "#0ea5e9", "forma": "line", "label": "Bajo / Fluvial suave (< P40)"},
            ],
        },
        {
            "titulo": "🔺 Knickpoints Anómalos (k_sn)",
            "match": "Knickpoints",
            "visible_inicial": bool(kps),
            "items": [
                {"color": "#dc2626", "borde": "#0f172a", "forma": "circle", "label": "Knickpoint Crítico (Z ≥ 3)"},
                {"color": "#ea580c", "borde": "#0f172a", "forma": "circle", "label": "Knickpoint Fuerte (2 ≤ Z < 3)"},
                {"color": "#facc15", "borde": "#0f172a", "forma": "circle", "label": "Knickpoint Moderado (Z < 2)"},
            ],
        },
        {
            "titulo": "🟣 Discordancias Morfo-Litológicas",
            "match": "Discordancia",
            "visible_inicial": bool(gj_d.get("features")),
            "items": [
                {"color": "#ec4899", "borde": "#be185d", "forma": "box", "label": "Anomalía red/knickpoint vs. litología"},
            ],
        },
        {
            "titulo": "🔥 Parches de Alta Energía (SPI)",
            "match": "Alta Energía",
            "visible_inicial": False,
            "items": [
                {"color": "#f97316", "borde": "#ea580c", "forma": "box", "label": "Cicatriz / corredor erosivo extremo"},
            ],
        },
        {
            "titulo": "🪨 Geología / Amenaza SGC",
            "match": "SGC",
            "visible_inicial": False,
            "items": [
                {"color": "#f59e0b", "borde": "#78350f", "forma": "box", "label": "Unidades Geológicas SGC (WMS)"},
                {"color": "#dc2626", "borde": "#7f1d1d", "forma": "box", "label": "Amenaza Alta/Muy Alta Mov. Masa 100K"},
            ],
        },
    ]
    fwl.agregar_leyenda_dinamica_folium(
        m,
        titulo="Convenciones — Geo-Fractal (7C)",
        subtitulo=f"{res_7c.get('nombre_territorio', '')} · Dinámica según capas activas",
        secciones=secciones_7c,
    )
    return m


def construir_caja_diagnostico_geofractal_html(res_7c: Dict[str, Any]) -> str:
    """Genera una caja ejecutiva interpretando k_sn, Δα multifractal, β de Malamud y Geología/Discordancias."""
    nom = _esc(res_7c["nombre_territorio"])
    sk = res_7c["ksn"]["stats_ksn"]
    mf = res_7c["multifractal"]
    cc = res_7c["cicatrices"]
    gg = res_7c["geologia"]
    i_ext = float(res_7c["i_extremos_0_100"])
    col_b = "#dc2626" if i_ext >= 70 else ("#ea580c" if i_ext >= 50 else ("#b45309" if i_ext >= 30 else "#0f766e"))

    as_txt = (
        f"asimetría izquierda (A<sub>s</sub>={mf['asimetria']:.2f} &gt; 1.15: dominio de eventos extremos de energía localizada)"
        if mf["asimetria"] > 1.15
        else (
            f"asimetría derecha (A<sub>s</sub>={mf['asimetria']:.2f}: heterogeneidad dominada por zonas de baja energía)"
            if mf["asimetria"] < 0.85
            else f"espectro equilibrado (A<sub>s</sub>={mf['asimetria']:.2f})"
        )
    )
    beta_txt = f"exponente frecuencia–magnitud <b>β = {cc['beta_malamud']}</b> (referencia eventos extremos Malamud ≈ 2.3–2.5)" if cc["beta_malamud"] else "muestra pequeña de parches para β"
    dp_txt = f" · dimensión de contorno <b>D<sub>p</sub> = {cc['d_contorno_dp']}</b>" if cc["d_contorno_dp"] else ""

    if gg["tiene_geologia"]:
        geo_li = (
            f"<li><b>🪨 Correlación Geológica ({gg['pct_cobertura_geologia']:.1f}% del polígono cubierto):</b> "
            f"{_esc(gg['regimen_litologico'])} · <b>{gg['n_discordancias']} discordancias morfo-litológicas</b> detectadas "
            "(knickpoints sin contacto o anomalías de fracturamiento/Dd respecto a la litología cartografiada).</li>"
        )
    else:
        geo_li = (
            "<li><b>🪨 Geología SGC (opcional):</b> análisis ejecutado 100% sobre DEM. Carga cualquier GeoJSON/GPKG/Shapefile "
            "(aunque cubra parcialmente la cuenca) para activar el cruce litológico y el detector de discordancias.</li>"
        )

    return (
        f'<div style="border:1px solid #cbd5e1;border-left:5px solid {col_b};border-radius:10px;'
        f'padding:11px 15px;background:#f8fafc;margin:8px 0 14px 0;">'
        f'<div style="font-weight:700;font-size:0.90rem;color:#0f172a;margin-bottom:5px;">'
        f'🧠 Diagnóstico Geo-Fractal y Eventos Extremos (I<sub>EXT</sub> = {i_ext:.1f}/100 · {_esc(res_7c["categoria_extremos"])}) — {nom}</div>'
        f'<ul style="margin:0;padding-left:18px;font-size:0.82rem;color:#334155;line-height:1.54;">'
        f'<li><b>🔺 Empinamiento fluvial y rupturas (k<sub>sn</sub>):</b> k<sub>sn</sub> mediano = <b>{sk["ksn_mediano"]}</b> '
        f'(P95 = <b>{sk["ksn_p95"]}</b>, razón P95/P50 = <b>{sk["ratio_p95_p50"]}×</b>), identificando '
        f'<b>{sk["n_knickpoints"]} knickpoints anómalos</b> asociados a incisiones súbitas, fallas o antiguos represamientos.</li>'
        f'<li><b>🌌 Firma Multifractal y Cicatrices:</b> ancho <b>Δα = {mf["delta_alpha"]:.3f}</b> (D₀={mf["d0"]}, D₁={mf["d1"]}, D₂={mf["d2"]}) '
        f'con {as_txt}; {beta_txt}{dp_txt}.</li>'
        f'{geo_li}'
        f'</ul></div>'
    )


def exportar_geofractal_excel_bytes(res_7c: Dict[str, Any]) -> bytes:
    """Exporta resumen, espectro multifractal, knickpoints, correlación litológica y discordancias a Excel (.xlsx)."""
    import openpyxl
    from openpyxl.styles import Font, PatternFill

    wb = openpyxl.Workbook()
    fill_hdr = PatternFill(start_color="0F766E", end_color="0F766E", fill_type="solid")
    font_hdr = Font(color="FFFFFF", bold=True, size=10)

    def _write_df(ws: Any, df: pd.DataFrame) -> None:
        ws.append(list(df.columns))
        for i in range(1, len(df.columns) + 1):
            ws.cell(row=1, column=i).fill, ws.cell(row=1, column=i).font = fill_hdr, font_hdr
        for _, r in df.iterrows():
            ws.append([None if pd.isna(v) else v for v in r.tolist()])
        ws.freeze_panes = "A2"

    ws1 = wb.active
    ws1.title = "Resumen_GeoFractal"
    ws1.append(["Indicador", "Valor"])
    for i in (1, 2):
        ws1.cell(row=1, column=i).fill, ws1.cell(row=1, column=i).font = fill_hdr, font_hdr
    sk, mf, cc, gg = res_7c["ksn"]["stats_ksn"], res_7c["multifractal"], res_7c["cicatrices"], res_7c["geologia"]
    for k, v in [
        ("Territorio", res_7c["nombre_territorio"]),
        ("Área (km²)", res_7c["area_km2"]),
        ("Índice de Eventos Extremos I_EXT (0-100)", res_7c["i_extremos_0_100"]),
        ("Categoría Eventos Extremos", res_7c["categoria_extremos"]),
        ("k_sn Mediano", sk["ksn_mediano"]),
        ("k_sn P95", sk["ksn_p95"]),
        ("Razón k_sn P95/P50", sk["ratio_p95_p50"]),
        ("Knickpoints Detectados", sk["n_knickpoints"]),
        ("Ancho Multifractal Δα", mf["delta_alpha"]),
        ("Asimetría Multifractal As", mf["asimetria"]),
        ("D0 / D1 / D2", f"{mf['d0']} / {mf['d1']} / {mf['d2']}"),
        ("Exponente Malamud β", cc["beta_malamud"]),
        ("Dimensión Contorno Cicatrices D_p", cc["d_contorno_dp"]),
        ("Cobertura Geológica (%)", gg["pct_cobertura_geologia"]),
        ("Régimen Litológico", gg["regimen_litologico"]),
        ("Entropía Litológica Shannon H", gg["shannon_litologico_h"]),
        ("Discordancias Morfo-Litológicas", gg.get("n_discordancias", 0)),
    ]:
        ws1.append([k, v])
    ws1.column_dimensions["A"].width = 40
    ws1.column_dimensions["B"].width = 42

    if res_7c["ksn"]["knickpoints"]:
        _write_df(wb.create_sheet("Knickpoints_ksn"), pd.DataFrame(res_7c["ksn"]["knickpoints"]))
    if not mf["curva"].empty:
        _write_df(wb.create_sheet("Espectro_Multifractal"), mf["curva"])
    if not gg["df_correlacion"].empty:
        _write_df(wb.create_sheet("Correlacion_Litologia"), gg["df_correlacion"])
    if not gg["df_discordancias"].empty:
        _write_df(wb.create_sheet("Discordancias_Geo"), gg["df_discordancias"])

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ==============================================================================
# 5. INTERFAZ STREAMLIT INTEGRADA (FASE 7C — LAZY IMPORT PARA CERO ACOPLAMIENTO)
# ==============================================================================
def render_geofractal_y_extremos_ui(
    nombre_territorio: str,
    gdf_aleph: Any,
    path_dem: Optional[str] = None,
) -> None:
    """Renderiza la pestaña 🪨 Geo-Fractal y Eventos Extremos (Fase 7C) en la Biblioteca de Alejandría."""
    import plotly.graph_objects as go
    from plotly.subplots import make_subplots
    import streamlit as st

    st.markdown("#### 🪨 Geo-Fractal, Discordancias Geológicas y Firmas de Eventos Extremos ($k_{sn}$, $\\Delta\\alpha$, $\\beta$)")
    st.caption(
        "Funciona **100% con el DEM** (calculando **empinamiento fluvial $k_{sn}$**, **knickpoints**, **espectro multifractal $\\Delta\\alpha$** "
        "y **ley de potencia $\\beta$** de parches extremos) y cruza automáticamente tu **capa geológica disponible** "
        "(aunque cubra parcialmente el territorio) para correlacionar litología vs. red hídrica y detectar **discordancias morfo-litológicas**."
    )

    gdf_act = (
        gdf_aleph
        if (gdf_aleph is not None and not getattr(gdf_aleph, "empty", True))
        else st.session_state.get("aleph_poligono")
    )
    if gdf_act is None or getattr(gdf_act, "empty", True):
        st.info("Selecciona una cuenca, municipio, vereda o barrio en **El Aleph** para ejecutar el análisis Geo-Fractal y de Eventos Extremos.")
        return

    # Selector opcional de fuente geológica (PostGIS autodescubierto, archivo local parcial o Solo DEM)
    tablas_geo_pg = st.session_state.get("f7c_tablas_geo_pg")
    if tablas_geo_pg is None:
        tablas_geo_pg = autodescubrir_tablas_geologia_supabase()
        st.session_state["f7c_tablas_geo_pg"] = tablas_geo_pg

    opc_geo = (
        [f"🗄️ PostGIS: public.{t['tabla']} ({t['geom_col']})" for t in tablas_geo_pg]
        + [
            "🌐 SGC Oficial en Vivo — Geología Antioquia (Geología_UCG · REST)",
            "🌐 SGC Oficial en Vivo — Mapa Geológico de Colombia V2023 (REST)",
            "🏔️ Solo DEM (sin capa geológica — Eventos Extremos k_sn + Δα)",
            "📂 Subir mi capa geológica local (.geojson / .gpkg / .zip Shapefile)",
        ]
    )

    g1, g2 = st.columns([1.45, 1.55])
    fuente_geo = g1.selectbox(
        "Capa geológica SGC / INGEOMINAS (opcional — soporta cobertura parcial):",
        options=opc_geo,
        key="f7c_fuente_geo",
        help="Puedes correr el análisis solo con DEM o cargar tu capa geológica actual (parcial o total) para correlacionar litología y detectar discordancias.",
    )

    gdf_geo_in: Optional[gpd.GeoDataFrame] = None
    col_lito_in: Optional[str] = None
    if fuente_geo.startswith("📂"):
        up_geo = g2.file_uploader(
            "Sube tu capa geológica (.geojson, .gpkg o .zip con .shp):",
            type=["geojson", "json", "gpkg", "zip"],
            key="f7c_up_geo",
            help="Acepta cualquier capa parcial de geología; el motor calcula el % cubierto sobre el polígono sin requerir todo Antioquia.",
        )
        if up_geo is not None:
            gdf_geo_in, err_up = leer_geologia_desde_archivo_bytes(up_geo.name, up_geo.getvalue())
            if err_up:
                st.error(err_up)
            elif gdf_geo_in is not None:
                cols_g = [c for c in gdf_geo_in.columns if c != "geometry"]
                col_def_g = detectar_columna_litologia(gdf_geo_in)
                idx_cg = cols_g.index(col_def_g) if col_def_g in cols_g else 0
                col_lito_in = st.selectbox(
                    "Columna de unidad litológica / símbolo SGC:",
                    options=cols_g,
                    index=idx_cg,
                    key="f7c_col_lito_up",
                )
    elif fuente_geo.startswith("🗄️"):
        tb_nom = fuente_geo.split("public.", 1)[1].split(" ", 1)[0]
        tb_info = next((t for t in tablas_geo_pg if t["tabla"] == tb_nom), None)
        if tb_info:
            extra_zh = " (`unidad_geo`, `sigla`, `potencial`)" if "zonas_hidrogeologicas" in tb_nom.lower() else ""
            g2.caption(f"🗄️ Se recortará en vivo `public.{tb_nom}`{extra_zh} al polígono activo al ejecutar.")
    elif fuente_geo.startswith("🌐"):
        g2.caption("🌐 Consultará en vivo el geoservicio REST oficial del **Servicio Geológico Colombiano (SGC)** para el polígono activo (sin descargar archivos).")
    else:
        g2.caption("ℹ️ Calculará $k_{sn}$, *knickpoints*, perfil longitudinal, espectro multifractal $\\Delta\\alpha$ y exponente $\\beta$ directo del DEM.")

    p1, p2, p3, p4 = st.columns([0.95, 0.95, 0.85, 1.25], vertical_alignment="bottom")
    theta_in = p1.slider(
        "Concavidad ref. (θ_ref):",
        min_value=0.35, max_value=0.55, value=0.45, step=0.05,
        key="f7c_theta",
        help="Concavidad de referencia de Flint (0.45 estándar mundial en ríos de montaña) para calcular k_sn = S · A^θ_ref.",
    )
    pct_kp = p2.slider(
        "Umbral Knickpoints (P%):",
        min_value=85.0, max_value=98.0, value=92.0, step=1.0,
        key="f7c_pct_kp",
        help="Percentil de k_sn sobre la red D8 para aislar rupturas anómalas del perfil longitudinal.",
    )
    res_px = p3.selectbox(
        "Resolución DEM:",
        options=[256, 384, 448, 512, 768],
        index=2,
        key="f7c_res_px",
    )
    btn_run = p4.button(
        "🚀 Analizar Geo-Fractal y Eventos Extremos",
        type="primary",
        key="f7c_btn_run",
        width="stretch",
        help="Calcula k_sn, knickpoints, perfil longitudinal, espectro multifractal f(α) y correlación/discordancias con la capa geológica.",
    )

    ck = f"f7c_res_{nombre_territorio}"
    if btn_run:
        with st.spinner(f"Calculando k_sn, knickpoints, espectro multifractal Δα y cruce geológico para {nombre_territorio}..."):
            try:
                from modules import fractal_library_ui as flib_ui_mod
                p_dem_eff, _ = flib_ui_mod._resolver_rasters_biblioteca(path_dem=path_dem, necesita_dem=True, necesita_cov=False)
            except Exception:
                ras = fai.localizar_rasters_sihcli(path_dem_hint=path_dem, session_state=dict(st.session_state))
                p_dem_eff = ras.get("path_dem")

            if not p_dem_eff or not os.path.isfile(p_dem_eff):
                st.error("No se localizó el DEM local ni en Smart Cache.")
            else:
                if fuente_geo.startswith("🗄️"):
                    tb_nom = fuente_geo.split("public.", 1)[1].split(" ", 1)[0]
                    tb_info = next((t for t in tablas_geo_pg if t["tabla"] == tb_nom), None)
                    if tb_info:
                        z_b = gdf_act.copy()
                        if z_b.crs is None:
                            z_b = z_b.set_crs(epsg=4326)
                        elif z_b.crs.to_epsg() != 4326:
                            z_b = z_b.to_crs("+proj=longlat +datum=WGS84 +no_defs")
                        gdf_geo_in, err_pg = cargar_geologia_desde_postgis_bbox(
                            tb_info["tabla"], tb_info["geom_col"], tb_info["cols"], tuple(float(v) for v in z_b.total_bounds)
                        )
                        if err_pg:
                            st.warning(f"No se pudo recortar `public.{tb_nom}`: {err_pg}")
                elif fuente_geo.startswith("🌐"):
                    z_b = gdf_act.copy()
                    if z_b.crs is None:
                        z_b = z_b.set_crs(epsg=4326)
                    elif z_b.crs.to_epsg() != 4326:
                        z_b = z_b.to_crs("+proj=longlat +datum=WGS84 +no_defs")
                    srv_k = "sgc_mgc_2023" if "V2023" in fuente_geo else "sgc_antioquia_ucg"
                    gdf_geo_in, err_sgc, nom_srv_ok = cargar_geologia_desde_sgc_rest(
                        tuple(float(v) for v in z_b.total_bounds), servicio=srv_k
                    )
                    if err_sgc:
                        st.warning(err_sgc)
                    elif nom_srv_ok and gdf_geo_in is not None and not gdf_geo_in.empty:
                        st.caption(f"✅ Geología cargada en vivo desde **{nom_srv_ok}** ({len(gdf_geo_in)} polígonos).")
                try:
                    res_7c = ejecutar_analisis_geofractal_y_extremos(
                        gdf_poligono=gdf_act,
                        nombre_territorio=nombre_territorio,
                        path_dem=p_dem_eff,
                        gdf_geologia=gdf_geo_in,
                        col_litologia=col_lito_in,
                        max_dim=int(res_px),
                        theta_ref=float(theta_in),
                        percentil_knickpoint=float(pct_kp),
                    )
                    st.session_state[ck] = res_7c
                    # 🔗 PUENTE SBN/PSA: PUBLICAR FASE 7C
                    try:
                        from modules.fractal_sbn_bridge import publicar_en_puente_7c as _pub_7c
                        _pub_7c(st.session_state, res_7c, nombre_territorio)
                    except Exception:
                        pass
                except Exception as exc:
                    st.error(f"Error en el motor Geo-Fractal: {exc}")

    res_7c = st.session_state.get(ck)
    if not res_7c:
        st.info(
            f"Territorio listo: **{nombre_territorio}**. Pulsa **🚀 Analizar Geo-Fractal y Eventos Extremos** "
            "para calcular $k_{sn}$, *knickpoints*, perfil longitudinal, espectro multifractal $\\Delta\\alpha$ "
            "y (si subes o conectas geología) el detector de discordancias morfo-litológicas."
        )
        return

    sk = res_7c["ksn"]["stats_ksn"]
    mf = res_7c["multifractal"]
    cc = res_7c["cicatrices"]
    gg = res_7c["geologia"]
    slug = "".join(ch if ch.isalnum() else "_" for ch in str(nombre_territorio)).strip("_")[:28] or "Cuenca"

    k1, k2, k3, k4, k5, k6 = st.columns(6)
    k1.metric("🔥 Índice Eventos I_EXT", f"{res_7c['i_extremos_0_100']:.1f} / 100", res_7c["categoria_extremos"].split("/")[0].strip(), help="Índice sintético (0–100) que integra Δα multifractal, concentración de k_sn, densidad de knickpoints y rugosidad de cicatrices.")
    k2.metric("🔺 Knickpoints k_sn", f"{sk['n_knickpoints']}", f"k_sn med={sk['ksn_mediano']} · P95={sk['ksn_p95']}", help="Rupturas anómalas del perfil longitudinal (k_sn = S · A^θ_ref) asociadas a fallas, contactos o represamientos/incisiones súbitas.")
    k3.metric("🌌 Multifractal Δα", f"{mf['delta_alpha']:.3f}", f"As={mf['asimetria']:.2f} · D₀={mf['d0']}", help="Ancho del espectro multifractal de energía SPI (Δα = α_max - α_min). Valores altos (>0.65) y As>1.15 delatan eventos extremos localizados.")
    k4.metric("📐 Ley Malamud (β)", f"{cc['beta_malamud'] if cc['beta_malamud'] is not None else 'N/D'}", f"D_p={cc['d_contorno_dp'] or 'N/D'} · {cc['n_parches']} parches", help="Exponente de cola frecuencia–magnitud p(A) ∝ A^(-β) (referencia deslizamientos/eventos extremos ≈ 2.3–2.5) y dimensión fractal de contorno D_p.")
    k5.metric("🪨 Cobertura Geológica", f"{gg['pct_cobertura_geologia']:.1f}%", f"{gg.get('n_unidades_litologicas', 0)} litologías" if gg["tiene_geologia"] else "Solo DEM", help="Porcentaje del polígono cubierto por la capa geológica SGC / local cargada (soporta cobertura parcial).")
    k6.metric("⚠️ Discordancias Geo", f"{gg.get('n_discordancias', 0)}", "Anomalías" if gg["tiene_geologia"] else "Requiere SGC", help="Zonas donde el drenaje o los knickpoints contradicen la litología reportada (fallas ocultas, fracturamiento o anomalías de Dd).")

    st.markdown(construir_caja_diagnostico_geofractal_html(res_7c), unsafe_allow_html=True)

    # 2 Mapas HD compactos (320 px + Pantalla Completa + PNG HD)
    mp = res_7c["mapas_png"]

    def _modal_7c(titulo_m: str, png_b: bytes, ley_m: str) -> None:
        if hasattr(st, "dialog"):
            @st.dialog(titulo_m, width="large")
            def _dlg_7c() -> None:
                st.image(png_b, width="stretch")
                st.markdown(ley_m, unsafe_allow_html=True)
            _dlg_7c()

    mc1, mc2 = st.columns(2)
    ley_k = (
        '<b style="color:#0ea5e9;">Azul:</b> k_sn bajo · <b style="color:#d97706;">Ámbar/Naranja:</b> alto · '
        '<b style="color:#dc2626;">Rojo:</b> k_sn crítico (≥P92) · <b style="color:#ca8a04;">Triángulos:</b> '
        f'<b>{sk["n_knickpoints"]} knickpoints</b> · Naranja translúcido: parches de energía extrema.'
    )
    ley_g = (
        f'Unidades litológicas (<b>{gg["pct_cobertura_geologia"]:.1f}% cubierto</b>) · Negro: contactos · '
        f'<b style="color:#be185d;">Magenta:</b> zonas de discordancia ({gg.get("n_discordancias", 0)} alertas).'
        if gg["tiene_geologia"]
        else 'Modo Solo-DEM: <b style="color:#4e2a12;">Crestas/Lineamientos</b> + <b style="color:#b45309;">Escarpes</b> + <b style="color:#dc2626;">Zonas de alta energía erosiva</b>.'
    )

    with mc1:
        with st.container(border=True):
            st.markdown("**🔺 1. Empinamiento Fluvial ($k_{sn}$) y Knickpoints**")
            st.markdown(
                f'<div style="width:100%;height:320px;display:flex;align-items:center;justify-content:center;'
                f'background:#f8fafc;border-radius:6px;overflow:hidden;margin-bottom:6px;">'
                f'<img src="data:image/png;base64,{_b64_png(mp["mapa_ksn_knickpoints"])}" '
                f'style="max-width:100%;max-height:320px;width:auto;height:auto;object-fit:contain;display:block;" /></div>',
                unsafe_allow_html=True,
            )
            st.markdown(f'<div style="font-size:0.77rem;color:#475569;margin-bottom:8px;">{ley_k}</div>', unsafe_allow_html=True)
            b1, b2 = st.columns([1.05, 0.95])
            if b1.button("🔍 Pantalla Completa", key=f"f7c_z_ksn_{slug}", width="stretch"):
                _modal_7c(f"Mapa k_sn y Knickpoints — {nombre_territorio}", mp["mapa_ksn_knickpoints"], ley_k)
            b2.download_button("📥 PNG HD", data=mp["mapa_ksn_knickpoints"], file_name=f"GeoFractal_ksn_{slug}.png", mime="image/png", key=f"f7c_dl_ksn_{slug}", width="stretch")

    with mc2:
        with st.container(border=True):
            st.markdown("**🪨 2. Geología / Lineamientos y Zonas de Discordancia**")
            st.markdown(
                f'<div style="width:100%;height:320px;display:flex;align-items:center;justify-content:center;'
                f'background:#f8fafc;border-radius:6px;overflow:hidden;margin-bottom:6px;">'
                f'<img src="data:image/png;base64,{_b64_png(mp["mapa_geo_discordancias"])}" '
                f'style="max-width:100%;max-height:320px;width:auto;height:auto;object-fit:contain;display:block;" /></div>',
                unsafe_allow_html=True,
            )
            st.markdown(f'<div style="font-size:0.77rem;color:#475569;margin-bottom:8px;">{ley_g}</div>', unsafe_allow_html=True)
            b3, b4 = st.columns([1.05, 0.95])
            if b3.button("🔍 Pantalla Completa", key=f"f7c_z_geo_{slug}", width="stretch"):
                _modal_7c(f"Geología y Discordancias — {nombre_territorio}", mp["mapa_geo_discordancias"], ley_g)
            b4.download_button("📥 PNG HD", data=mp["mapa_geo_discordancias"], file_name=f"GeoFractal_Discordancias_{slug}.png", mime="image/png", key=f"f7c_dl_geo_{slug}", width="stretch")

    # Gráficos científicos: Perfil Longitudinal (Z + k_sn) y Espectro Multifractal f(α)
    ch1, ch2 = st.columns(2)
    with ch1:
        df_pf = res_7c["ksn"]["perfil_principal"]
        if not df_pf.empty:
            fig_pf = make_subplots(specs=[[{"secondary_y": True}]])
            fig_pf.add_trace(
                go.Scatter(x=df_pf["dist_km"], y=df_pf["z_msnm"], name="Elevación cauce (m s.n.m.)", line=dict(color="#0284c7", width=2.6), fill="tozeroy", fillcolor="rgba(2,132,199,0.08)"),
                secondary_y=False,
            )
            fig_pf.add_trace(
                go.Scatter(x=df_pf["dist_km"], y=df_pf["ksn"], name="k_sn local", line=dict(color="#dc2626", width=1.6, dash="dot")),
                secondary_y=True,
            )
            df_kp_pf = df_pf[df_pf["es_knickpoint"]]
            if not df_kp_pf.empty:
                fig_pf.add_trace(
                    go.Scatter(x=df_kp_pf["dist_km"], y=df_kp_pf["z_msnm"], mode="markers", name="Knickpoints", marker=dict(symbol="triangle-up", size=10, color="#facc15", line=dict(width=1.2, color="#0f172a"))),
                    secondary_y=False,
                )
            fig_pf.update_layout(
                title="Perfil Longitudinal del Cauce Principal: Elevación Z vs. k_sn",
                xaxis_title="Distancia desde cabecera (km)",
                height=340,
                legend=dict(orientation="h", yanchor="bottom", y=-0.32, xanchor="center", x=0.5),
                margin=dict(l=15, r=15, t=40, b=55),
            )
            fig_pf.update_yaxes(title_text="Elevación (m s.n.m.)", secondary_y=False)
            fig_pf.update_yaxes(title_text="k_sn", secondary_y=True)
            st.plotly_chart(fig_pf, width="stretch")

    with ch2:
        df_mf = mf["curva"]
        if not df_mf.empty:
            df_plot_mf = df_mf.sort_values("q", ascending=False).reset_index(drop=True)
            fig_mf = go.Figure()
            fig_mf.add_trace(go.Scatter(
                x=df_plot_mf["alpha"], y=df_plot_mf["f_alpha"], mode="lines+markers",
                name="Campana f(α) · q ∈ [-2, 4]",
                line=dict(color="#7c3aed", width=2.8),
                marker=dict(size=7, color=df_plot_mf["q"], colorscale="RdBu", cmin=-2.0, cmax=4.0, showscale=True, colorbar=dict(title="q")),
                text=[f"q={q:+.2f} · α={a:.3f} · f(α)={f:.3f} · Dq={d:.3f}" for q, a, f, d in zip(df_plot_mf["q"], df_plot_mf["alpha"], df_plot_mf["f_alpha"], df_plot_mf["Dq"])],
                hoverinfo="text",
            ))
            # Recta tangente de referencia f(α) = α (tangente exacta en q = 1, α₁ = D₁)
            a_ref0 = max(0.0, float(df_plot_mf["alpha"].min()) - 0.04)
            a_ref1 = min(2.05, float(df_plot_mf["alpha"].max()) + 0.04)
            if a_ref1 > a_ref0:
                fig_mf.add_trace(go.Scatter(
                    x=[a_ref0, a_ref1], y=[a_ref0, a_ref1], mode="lines",
                    name="Tangente f(α) = α (q=1)",
                    line=dict(color="#94a3b8", width=1.3, dash="dot"),
                ))
            fig_mf.add_vline(x=mf["alpha_0"], line_dash="dash", line_color="#64748b", annotation_text=f"α₀={mf['alpha_0']:.3f}")
            y_lo = max(0.0, float(df_plot_mf["f_alpha"].min()) - 0.12)
            fig_mf.update_layout(
                title=f"Espectro Multifractal SPI (cajas ≥50% · q∈[-2,4]): Δα={mf['delta_alpha']:.3f} · As={mf['asimetria']:.2f}",
                xaxis_title="Exponente de singularidad α (izq: picos extremos q>0 · der: zonas suaves q<0)",
                yaxis=dict(title="Dimensión de singularidad f(α)", range=[y_lo, 2.08]),
                height=340,
                legend=dict(orientation="h", yanchor="bottom", y=-0.34, xanchor="center", x=0.5),
                margin=dict(l=15, r=15, t=40, b=58),
            )
            st.plotly_chart(fig_mf, width="stretch")

    # Tablas de Correlación Geológica, Discordancias y Knickpoints
    if gg["tiene_geologia"]:
        st.markdown(f"##### 🪨 Correlación Litología vs. Red Hídrica ({gg['pct_cobertura_geologia']:.1f}% cubierto · {gg['regimen_litologico']})")
        st.dataframe(gg["df_correlacion"], width="stretch", hide_index=True)
        if not gg["df_discordancias"].empty:
            st.warning(f"⚠️ Se detectaron **{len(gg['df_discordancias'])} discordancias morfo-litológicas** (zonas donde la red/estructuras no coinciden con la litología SGC):")
            st.dataframe(gg["df_discordancias"], width="stretch", hide_index=True)
        else:
            st.success("✅ Concordancia morfo-litológica: no se detectaron anomalías fuertes respecto a las unidades litológicas cubiertas.")

    if res_7c["ksn"]["knickpoints"]:
        with st.expander(f"🔺 Ver inventario de {len(res_7c['ksn']['knickpoints'])} Knickpoints detectados (coordenadas WGS84 + k_sn)", expanded=False):
            st.dataframe(pd.DataFrame(res_7c["ksn"]["knickpoints"]), width="stretch", hide_index=True)

    # Archivado 1-Clic en Biblioteca + Exportaciones
    a1, a2, a3, a4 = st.columns(4)
    if a1.button(
        "📚 Archivar en Biblioteca (400·GEO + 900·RIE)",
        type="primary",
        key=f"f7c_arc_bib_{slug}",
        width="stretch",
    ):
        lat_c, lon_c = res_7c["centroide_latlon"]
        gen = flib.autoclasificar_coordenada_postgis(lat_c, lon_c)
        ok1, _, s1 = flib.archivar_ejemplar_biblioteca(
            titulo=f"🔺 Mapa k_sn y Knickpoints ({sk['n_knickpoints']} KP) — {nombre_territorio}",
            sala_codigo="900 · RIE",
            subtipo="movimiento_masa",
            sesion_coleccion=f"Geo-Fractal 7C — {nombre_territorio[:34]}",
            nivel_unidad="Eventos Extremos k_sn",
            lat=lat_c, lon=lon_c, genealogia=gen,
            metricas={"area_km2": res_7c["area_km2"], "d2d_fractal": mf["d0"], "itmf": res_7c["i_extremos_0_100"]},
            fuente_datos="DEM SIHCLI (k_sn + Multifractal Δα)",
            resolucion_m=res_7c["pixel_size_m"],
            png_bytes_miniatura=mp["mapa_ksn_knickpoints"],
            observador="Motor 7C",
            notas=f"I_EXT={res_7c['i_extremos_0_100']}/100 · Δα={mf['delta_alpha']} · β={cc['beta_malamud']} · {sk['n_knickpoints']} KP",
            autoclasificar_si_falta=False,
        )
        ok2, _, s2 = flib.archivar_ejemplar_biblioteca(
            titulo=f"🪨 Correlación Geo-Fractal ({gg['pct_cobertura_geologia']:.0f}% SGC) — {nombre_territorio}",
            sala_codigo="400 · GEO",
            subtipo="escarpes_fallas",
            sesion_coleccion=f"Geo-Fractal 7C — {nombre_territorio[:34]}",
            nivel_unidad="Geo-Fractal SGC",
            lat=lat_c, lon=lon_c, genealogia=gen,
            metricas={"area_km2": res_7c["area_km2"], "d2d_fractal": mf["d0"]},
            fuente_datos="DEM + Geología SGC" if gg["tiene_geologia"] else "DEM SIHCLI (Lineamientos)",
            resolucion_m=res_7c["pixel_size_m"],
            png_bytes_miniatura=mp["mapa_geo_discordancias"],
            observador="Motor 7C",
            notas=f"{gg['regimen_litologico']} · {gg.get('n_discordancias', 0)} discordancias",
            autoclasificar_si_falta=False,
        )
        try:
            from modules import fractal_library_ui as flib_ui_mod
            flib_ui_mod._cargar_catalogo_cacheado.clear()
        except Exception:
            pass
        if ok1 or ok2:
            st.success(f"✅ Archivado en Biblioteca: `900·RIE → {s1}` · `400·GEO → {s2}`")

    a2.download_button(
        "📊 Excel Geo-Fractal (.xlsx)",
        data=exportar_geofractal_excel_bytes(res_7c),
        file_name=f"GeoFractal_EventosExtremos_{slug}.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        key=f"f7c_dl_xl_{slug}",
        width="stretch",
    )
    a3.download_button(
        "🔥 GeoJSON Zonas Extremas",
        data=json.dumps(res_7c["geojson_zonas_extremas"], ensure_ascii=False).encode("utf-8"),
        file_name=f"Zonas_Extremas_SPI_{slug}.geojson",
        mime="application/geo+json",
        key=f"f7c_dl_gje_{slug}",
        width="stretch",
    )
    a4.download_button(
        "🟣 GeoJSON Discordancias",
        data=json.dumps(res_7c["geojson_discordancias"], ensure_ascii=False).encode("utf-8"),
        file_name=f"Discordancias_GeoFractal_{slug}.geojson",
        mime="application/geo+json",
        key=f"f7c_dl_gjd_{slug}",
        width="stretch",
    )

    # Visor Folium interactivo
    st.markdown("##### 🛰️ Visor Interactivo Geo-Fractal ($k_{sn}$ · Knickpoints · Discordancias)")
    from streamlit_folium import st_folium

    m_7c = construir_mapa_geofractal_folium(res_7c, gdf_poligono=gdf_act, en_medellin=fai.poligono_en_cobertura_medellin(gdf_act))
    st.download_button(
        "🖥️ Descargar Visor Geo-Fractal Pantalla Completa (.HTML)",
        data=m_7c.get_root().render().encode("utf-8"),
        file_name=f"Visor_GeoFractal_{slug}.html",
        mime="text/html",
        key=f"f7c_dl_html_{slug}",
    )
    st_folium(m_7c, width=None, height=560, returned_objects=[], key=f"f7c_folium_{slug}")


if __name__ == "__main__":
    print("Ejecutando autodiagnóstico de fractal_geo_extremes.py (Fase 7C — k_sn + Δα + Geología Parcial + Discordancias)...")
    h, w = 180, 220
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float64)
    valid = (((xx - w * 0.5) / (w * 0.44)) ** 2 + ((yy - h * 0.5) / (h * 0.44)) ** 2) <= 1.0
    x_n = xx / float(w)
    # Inyectar un escalón tectónico marcado en x_n = 0.55 para validar detección de knickpoints!
    escalon = 120.0 / (1.0 + np.exp(-(x_n - 0.55) / 0.025))
    dem_syn = 1400.0 + 380.0 * (x_n ** 1.3) + escalon + 24.0 * np.abs(yy - h * 0.5) / (h * 0.5) + 14.0 * np.abs(np.sin(yy / 11.0 + xx / 18.0))
    bbox_t = (-75.46, 6.25, -75.41, 6.31)

    hidro = fhr.analizar_hidromorfologia_dem(dem_syn, valid, bbox_t, pixel_size_m=25.0, percentil_drenaje=93.5)
    res_ksn = calcular_ksn_y_knickpoints(hidro, bbox_t, 25.0, theta_ref=0.45, percentil_knickpoint=90.0)
    res_mf = calcular_espectro_multifractal_energia(hidro["spi"], hidro["valid_mask"])
    res_cic = calcular_ley_potencia_cicatrices(hidro["mask_torrencial"] | hidro["mask_escarpes"], 25.0)
    print(f"  [k_sn + Knickpoints] med={res_ksn['stats_ksn']['ksn_mediano']} | P95={res_ksn['stats_ksn']['ksn_p95']} | KP={res_ksn['stats_ksn']['n_knickpoints']} | Perfil={len(res_ksn['perfil_principal'])} pts")
    print(f"  [Multifractal SPI]   Δα={res_mf['delta_alpha']} | α0={res_mf['alpha_0']} | As={res_mf['asimetria']} | D0={res_mf['d0']}, D1={res_mf['d1']}, D2={res_mf['d2']}")
    print(f"  [Malamud β & D_p]    n_parches={res_cic['n_parches']} | β={res_cic['beta_malamud']} | D_p={res_cic['d_contorno_dp']}")
    assert res_ksn["stats_ksn"]["n_knickpoints"] >= 1 and res_mf["delta_alpha"] > 0.05 and len(res_ksn["perfil_principal"]) > 15

    # Probar cruce geológico PARCIAL (2 polígonos que cubren ~70% del polígono de prueba, dejando 30% sin SGC!)
    gdf_poly = gpd.GeoDataFrame([{"nombre": "Cuenca Test"}], geometry=[Polygon([(-75.46, 6.25), (-75.41, 6.25), (-75.41, 6.31), (-75.46, 6.31)])], crs="EPSG:4326")
    gdf_geo_parcial = gpd.GeoDataFrame([
        {"litologia": "Batolito Antioqueño (Granodiorita)", "geometry": Polygon([(-75.46, 6.25), (-75.425, 6.25), (-75.425, 6.31), (-75.46, 6.31)])},
        {"litologia": "Depósitos Aluviales Cuaternarios (Qal)", "geometry": Polygon([(-75.425, 6.25), (-75.418, 6.25), (-75.418, 6.29), (-75.425, 6.29)])},
    ], crs="EPSG:4326")

    res_geo = cruzar_geologia_con_red_y_discordancias(gdf_poly, gdf_geo_parcial, "litologia", hidro, res_ksn, bbox_t, 25.0)
    print(f"  [Geología Parcial]   Cobertura={res_geo['pct_cobertura_geologia']}% | Régimen={res_geo['regimen_litologico']} | Discordancias={res_geo['n_discordancias']}")
    assert res_geo["tiene_geologia"] is True and 30.0 < res_geo["pct_cobertura_geologia"] < 98.0 and not res_geo["df_correlacion"].empty

    # Probar modo SIN geología (0% SGC)
    res_geo0 = cruzar_geologia_con_red_y_discordancias(gdf_poly, None, None, hidro, res_ksn, bbox_t, 25.0)
    assert res_geo0["tiene_geologia"] is False and res_geo0["pct_cobertura_geologia"] == 0.0

    # Probar renderizado de mapas + Excel + caja diagnóstica
    mps = _renderizar_mapas_geofractal(hidro, res_ksn, res_geo, hidro["mask_torrencial"], bbox_t, 520)
    for k_m, b_m in mps.items():
        assert len(b_m) > 800
    res_full_m = {
        "nombre_territorio": "Cuenca Test 7C", "area_km2": 18.4, "i_extremos_0_100": 68.5,
        "categoria_extremos": "Alta / Morfología Activa", "ksn": res_ksn, "multifractal": res_mf,
        "cicatrices": res_cic, "geologia": res_geo,
    }
    xl = exportar_geofractal_excel_bytes(res_full_m)
    bx = construir_caja_diagnostico_geofractal_html(res_full_m)
    assert len(xl) > 5000 and "Diagnóstico Geo-Fractal" in bx
    print(f"  [Mapas + Excel]      Mapas={ {k: len(v) for k, v in mps.items()} } | Excel={len(xl):,} bytes OK")
    print("Autodiagnóstico Fase 7C completado con éxito.")
