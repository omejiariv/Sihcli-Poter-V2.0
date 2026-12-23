# frontend/modules/fractal_engine.py
"""
Fase 2 — Motor Multitipología de Morfometría Fractal, Redes Topológicas,
Orientación Direccional y Diagnóstico Científico/Biomimético para la
Fractaloteca Territorial y Natural de SIHCLI-POTER.

Soporta 9 tipologías (vegetacion, hidrologia, urbano, relieve, suelos,
atmosfera, paisaje, biologia, calibracion), 4 modos de extracción
(contraluz, campo_vegetacion, red_lineal/Sato-Frangi, bordes_estructurales/Canny),
calibración física de escala (mm, cm, m, km) y vectorización directa de redes.

Retrocompatible al 100% con `fractal_ui.py` y `fractal_db.py`.
Sin dependencias de Streamlit.
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Tuple

import networkx as nx
import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage, stats
from skimage import color, feature, filters, morphology

try:
    from modules import fractal_taxonomy as ft
except ImportError:
    import fractal_taxonomy as ft


# ==============================================================================
# 1. PREPROCESAMIENTO Y SEGMENTACIÓN MULTITIPOLOGÍA (4 MODOS)
# ==============================================================================
def segmentar_imagen_vegetal(
    image_pil: Image.Image,
    modo: str = "contraluz",
    max_dim: int = 512,
    usar_otsu: bool = True,
    umbral_manual: float = 0.50,
    invertir_mascara: bool = True,
    sensibilidad_verde: float = 0.06,
    saturacion_min: float = 0.14,
    incluir_tronco_oscuro: bool = True,
    min_tamano_objeto: int = 64,
    recorte_relativo: Optional[Tuple[float, float, float, float]] = None,
    sigma_ridge_max: float = 4.0,
    canny_sigma: float = 1.6,
) -> Dict[str, Any]:
    """
    Extrae la máscara binaria de la estructura de interés mediante 4 modos:
      - 'contraluz'           : Otsu o umbral manual sobre luminancia perceptual (Rec. 709).
      - 'campo_vegetacion'    : Índice Excess Green (ExG) + filtro HSV + corteza oscura.
      - 'red_lineal'          : Filtro multiescala Sato/Ridge (ideal para nervaduras foliares,
                                redes de drenaje, tramas viales, diaclasas, grietas y micelio).
      - 'bordes_estructurales': Detector de bordes Canny suavizado (ideal para fallas,
                                lineamientos geológicos, geoformas, deslizamientos y bordes).
    """
    img_rgb = image_pil.convert("RGB")

    if recorte_relativo is not None:
        x0, y0, x1, y1 = recorte_relativo
        w0, h0 = img_rgb.size
        box = (
            max(0, int(round(w0 * min(x0, x1)))),
            max(0, int(round(h0 * min(y0, y1)))),
            min(w0, int(round(w0 * max(x0, x1)))),
            min(h0, int(round(h0 * max(y0, y1)))),
        )
        if (box[2] - box[0]) >= 32 and (box[3] - box[1]) >= 32:
            img_rgb = img_rgb.crop(box)

    img_rgb.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
    arr_rgb = np.asarray(img_rgb, dtype=np.uint8)
    arr_f = arr_rgb.astype(np.float32) / 255.0

    # Luminancia perceptual Rec. 709
    gray = (
        0.2126 * arr_f[:, :, 0]
        + 0.7152 * arr_f[:, :, 1]
        + 0.0722 * arr_f[:, :, 2]
    )

    if modo == "campo_vegetacion":
        r, g, b = arr_f[:, :, 0], arr_f[:, :, 1], arr_f[:, :, 2]
        suma = r + g + b + 1e-6
        exg = (2.0 * g - r - b) / suma

        hsv = color.rgb2hsv(arr_f)
        hue, sat, val = hsv[:, :, 0], hsv[:, :, 1], hsv[:, :, 2]

        mask_verde = (
            (exg > sensibilidad_verde)
            & (sat >= saturacion_min)
            & (hue >= 0.14)
            & (hue <= 0.49)
        )

        if incluir_tronco_oscuro:
            no_cielo = ~((hue >= 0.50) & (hue <= 0.73) & (val > 0.30))
            mask_madera = no_cielo & (val < 0.42) & (val > 0.02) & (r >= b * 0.92)
            mask = mask_verde | mask_madera
        else:
            mask = mask_verde

        mask = morphology.binary_closing(mask, morphology.disk(1))
        umbral_usado = float(sensibilidad_verde)

    elif modo == "red_lineal":
        # Filtro multiescala de crestas/filamentos (Sato) — captura redes finas oscuras o claras
        s_max = max(2.0, min(8.0, float(sigma_ridge_max)))
        sigmas = np.linspace(1.0, s_max, 4)
        ridge = filters.sato(gray, sigmas=sigmas, black_ridges=bool(invertir_mascara))
        r_max = float(np.max(ridge))
        if r_max > 1e-8:
            ridge_norm = ridge / r_max
        else:
            ridge_norm = np.zeros_like(gray)

        if usar_otsu:
            vals_pos = ridge_norm[ridge_norm > 0.01]
            umbral_usado = float(filters.threshold_otsu(vals_pos)) if vals_pos.size > 64 else 0.18
            umbral_usado = max(0.06, min(0.55, umbral_usado * 0.80))
        else:
            umbral_usado = float(np.clip(umbral_manual, 0.03, 0.90))

        mask = ridge_norm >= umbral_usado
        mask = morphology.binary_closing(mask, morphology.disk(1))

    elif modo == "bordes_estructurales":
        # Detector Canny para lineamientos geológicos, fallas, curvas y bordes urbano-rurales
        sig_c = max(0.6, min(4.0, float(canny_sigma)))
        if usar_otsu:
            edges = feature.canny(gray, sigma=sig_c)
            umbral_usado = round(sig_c, 3)
        else:
            hi = float(np.clip(umbral_manual, 0.05, 0.90))
            lo = max(0.02, hi * 0.45)
            edges = feature.canny(gray, sigma=sig_c, low_threshold=lo, high_threshold=hi)
            umbral_usado = hi
        # Engrosamiento ligero (1 px) para continuidad topológica y Box-Counting robusto
        mask = morphology.binary_dilation(edges, morphology.disk(1))

    else:
        umbral_usado = (
            float(filters.threshold_otsu(gray)) if usar_otsu else float(umbral_manual)
        )
        mask = (gray < umbral_usado) if invertir_mascara else (gray > umbral_usado)

    # Limpieza morfológica adaptada (en redes finas permitimos trazos menores)
    min_sz = max(8, int(min_tamano_objeto) // 2) if modo in ("red_lineal", "bordes_estructurales") else max(16, int(min_tamano_objeto))
    mask = morphology.remove_small_objects(mask.astype(bool), min_size=min_sz)
    if modo not in ("red_lineal", "bordes_estructurales"):
        mask = morphology.remove_small_holes(mask, area_threshold=32)

    cobertura_pct = float(np.mean(mask) * 100.0)
    return {
        "arr_rgb": arr_rgb,
        "mask": mask.astype(bool),
        "umbral_usado": round(umbral_usado, 4),
        "modo_usado": modo,
        "cobertura_mascara_pct": round(cobertura_pct, 2),
        "dimensiones_px": (int(mask.shape[1]), int(mask.shape[0])),
    }


segmentar_imagen_multitipologia = segmentar_imagen_vegetal


# ==============================================================================
# 2. DIMENSIÓN FRACTAL (BOX-COUNTING) Y LACUNARIDAD EN CAJA AJUSTADA
# ==============================================================================
def calcular_box_counting_y_lacunaridad(mask: np.ndarray) -> Dict[str, Any]:
    """
    Calcula la dimensión fractal proyectada (D_2D), el R^2 del ajuste log-log,
    el error estándar y la lacunaridad multiescala (Lambda) sobre el bounding box
    estricto de la estructura (invariante al margen de fondo).
    """
    ys, xs = np.where(mask)
    if len(ys) < 64:
        return _resultado_fractal_vacio()

    mask_tight = mask[int(ys.min()) : int(ys.max()) + 1, int(xs.min()) : int(xs.max()) + 1]
    h, w = mask_tight.shape
    min_side = min(h, w)
    if min_side < 16:
        return _resultado_fractal_vacio()

    max_box = max(4, min_side // 4)
    raw_scales = np.unique(np.round(np.geomspace(2, max_box, num=14)).astype(int))
    tamanos = [int(s) for s in raw_scales if s >= 2 and (h // s) >= 2 and (w // s) >= 2]

    escalas_validas: List[int] = []
    conteos: List[int] = []
    lacunaridades: List[float] = []

    for s in tamanos:
        nh, nw = h // s, w // s
        recorte = mask_tight[: nh * s, : nw * s]
        masas = recorte.reshape(nh, s, nw, s).sum(axis=(1, 3))
        n_occ = int(np.count_nonzero(masas > 0))
        if n_occ > 0:
            escalas_validas.append(s)
            conteos.append(n_occ)
            media = float(np.mean(masas))
            varianza = float(np.var(masas))
            lac = (varianza / (media**2) + 1.0) if media > 0 else np.nan
            lacunaridades.append(round(float(lac), 4))

    if len(escalas_validas) < 4:
        return _resultado_fractal_vacio()

    inv_eps = np.log(1.0 / np.array(escalas_validas, dtype=float))
    log_n = np.log(np.array(conteos, dtype=float))
    reg = stats.linregress(inv_eps, log_n)

    return {
        "dimension_fractal_2d": round(float(reg.slope), 4),
        "r2_ajuste": round(float(reg.rvalue**2), 4),
        "error_estandar_df": round(float(reg.stderr), 4),
        "lacunaridad_media": round(float(np.nanmean(lacunaridades)), 4),
        "escalas": escalas_validas,
        "conteos": conteos,
        "lacunaridades": lacunaridades,
        "log_inv_eps": [round(float(x), 5) for x in inv_eps],
        "log_n": [round(float(y), 5) for y in log_n],
        "pendiente": float(reg.slope),
        "intercepto": float(reg.intercept),
    }


def _resultado_fractal_vacio() -> Dict[str, Any]:
    return {
        "dimension_fractal_2d": None,
        "r2_ajuste": None,
        "error_estandar_df": None,
        "lacunaridad_media": None,
        "escalas": [],
        "conteos": [],
        "lacunaridades": [],
        "log_inv_eps": [],
        "log_n": [],
        "pendiente": None,
        "intercepto": None,
    }


# ==============================================================================
# 3. ESQUELETO, GRAFO TOPOLÓGICO, ORIENTACIÓN, SINUOSIDAD, BUCLES Y STRAHLER
# ==============================================================================
def _construir_grafo_esqueleto_limpio(
    skel: np.ndarray,
    min_espolon_px: int = 5,
    conservar_multicomponentes: bool = False,
    min_nodos_componente: int = 12,
) -> nx.Graph:
    """
    Construye el grafo 8-conexo del esqueleto y poda espolones de ruido.
    En redes discontinuas (fallas, diaclasas, parques urbanos) puede conservar
    todas las componentes significativas en lugar de solo la mayor.
    """
    coords = np.argwhere(skel)
    G = nx.Graph()
    h, w = skel.shape

    for y, x in coords:
        u = (int(y), int(x))
        G.add_node(u)
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                if dy == 0 and dx == 0:
                    continue
                ny, nx_ = int(y) + dy, int(x) + dx
                if 0 <= ny < h and 0 <= nx_ < w and skel[ny, nx_]:
                    G.add_edge(u, (ny, nx_))

    if G.number_of_nodes() == 0:
        return G

    if conservar_multicomponentes:
        nodos_keep = set()
        for comp in nx.connected_components(G):
            if len(comp) >= min_nodos_componente:
                nodos_keep.update(comp)
        if not nodos_keep:
            comp_mayor = max(nx.connected_components(G), key=len)
            nodos_keep.update(comp_mayor)
        G_main = G.subgraph(nodos_keep).copy()
    else:
        comp_mayor = max(nx.connected_components(G), key=len)
        G_main = G.subgraph(comp_mayor).copy()

    for _ in range(3):
        extremos = [n for n, d in list(G_main.degree()) if d == 1]
        a_eliminar: List[Tuple[int, int]] = []
        for ext in extremos:
            if ext not in G_main:
                continue
            camino = [ext]
            prev, curr = None, ext
            while len(camino) <= min_espolon_px:
                vec = [v for v in G_main.neighbors(curr) if v != prev]
                if len(vec) != 1:
                    break
                nxt = vec[0]
                if G_main.degree(nxt) >= 3:
                    a_eliminar.extend(camino)
                    break
                camino.append(nxt)
                prev, curr = curr, nxt

        if not a_eliminar:
            break
        G_main.remove_nodes_from(set(a_eliminar))
        if G_main.number_of_nodes() == 0:
            break
        if not conservar_multicomponentes:
            comp_mayor = max(nx.connected_components(G_main), key=len)
            G_main = G_main.subgraph(comp_mayor).copy()

    return G_main


def _reducir_a_grafo_topologico(
    G_pix: nx.Graph,
    dist_map: np.ndarray,
    solo_componente_principal: bool = True,
) -> nx.Graph:
    """
    Contrae grupos adyacentes de píxeles de bifurcación (grado >= 3) en supernodos
    topológicos y almacena longitud, radio y trazado de cada segmento real.
    """
    deg_dict = dict(G_pix.degree())
    pix_bif = [n for n, d in deg_dict.items() if d >= 3]
    pix_ext = [n for n, d in deg_dict.items() if d == 1]

    bif_sub = G_pix.subgraph(pix_bif)
    pixel_to_super: Dict[Tuple[int, int], Tuple[int, int]] = {}
    super_nodes = set()

    for comp in nx.connected_components(bif_sub):
        pts = list(comp)
        cy = float(np.mean([p[0] for p in pts]))
        cx = float(np.mean([p[1] for p in pts]))
        rep = min(pts, key=lambda p: (p[0] - cy) ** 2 + (p[1] - cx) ** 2)
        super_nodes.add(rep)
        for p in pts:
            pixel_to_super[p] = rep

    for p in pix_ext:
        pixel_to_super[p] = p
        super_nodes.add(p)

    # Si una componente es un anillo cerrado puro (todos los grados == 2), elegir 2 anclas
    for comp in nx.connected_components(G_pix):
        if not any(p in pixel_to_super for p in comp) and len(comp) >= 8:
            pts = sorted(comp)
            p_a, p_b = pts[0], pts[len(pts) // 2]
            pixel_to_super[p_a] = p_a
            pixel_to_super[p_b] = p_b
            super_nodes.add(p_a)
            super_nodes.add(p_b)

    G_topo = nx.Graph()
    for sn in super_nodes:
        G_topo.add_node(sn, radio=float(dist_map[sn[0], sn[1]]))

    visitadas = set()
    for p_start, sn_start in pixel_to_super.items():
        for nb in G_pix.neighbors(p_start):
            if nb in pixel_to_super:
                sn_end = pixel_to_super[nb]
                if sn_end != sn_start and not G_topo.has_edge(sn_start, sn_end):
                    G_topo.add_edge(
                        sn_start,
                        sn_end,
                        camino=[sn_start, sn_end],
                        longitud=float(math.hypot(sn_end[0] - sn_start[0], sn_end[1] - sn_start[1])),
                        radio=float(0.5 * (dist_map[sn_start[0], sn_start[1]] + dist_map[sn_end[0], sn_end[1]])),
                    )
                continue

            edge_key = (min(p_start, nb), max(p_start, nb))
            if edge_key in visitadas:
                continue

            camino = [p_start, nb]
            visitadas.add(edge_key)
            prev, curr = p_start, nb

            while curr not in pixel_to_super:
                cands = [v for v in G_pix.neighbors(curr) if v != prev]
                if not cands:
                    break
                nxt = cands[0]
                visitadas.add((min(curr, nxt), max(curr, nxt)))
                camino.append(nxt)
                prev, curr = curr, nxt
                if len(camino) > 4000:
                    break

            if curr in pixel_to_super:
                sn_end = pixel_to_super[curr]
                if sn_end != sn_start:
                    n_c = len(camino)
                    i0, i1 = max(1, n_c // 4), max(2, (3 * n_c) // 4)
                    radios_seg = [float(dist_map[p[0], p[1]]) for p in camino[i0:i1]] or [
                        float(dist_map[p[0], p[1]]) for p in camino
                    ]
                    r_med = float(np.median(radios_seg))
                    long_px = sum(
                        math.hypot(camino[i + 1][0] - camino[i][0], camino[i + 1][1] - camino[i][1])
                        for i in range(n_c - 1)
                    )
                    if not G_topo.has_edge(sn_start, sn_end) or long_px < G_topo[sn_start][sn_end]["longitud"]:
                        G_topo.add_edge(
                            sn_start,
                            sn_end,
                            camino=camino,
                            longitud=float(long_px),
                            radio=r_med,
                        )

    if G_topo.number_of_nodes() == 0:
        return G_topo

    if solo_componente_principal:
        comp_t = max(nx.connected_components(G_topo), key=len)
        return G_topo.subgraph(comp_t).copy()
    return G_topo


def _encontrar_raiz_y_asimetria(
    G_topo: nx.Graph,
    mask: np.ndarray,
    tipologia: str = "vegetacion",
) -> Tuple[Tuple[int, int], float]:
    """
    Ubica la base/desembocadura y calcula la asimetría lateral.
    En `hidrologia`, la desembocadura puede orientarse hacia cualquier punto cardinal,
    por lo que se prioriza el extremo terminal (grado 1) del cauce de mayor ancho (radio).
    """
    ys_m, xs_m = np.where(mask)
    if len(ys_m) == 0 or G_topo.number_of_nodes() == 0:
        return (0, 0), 0.0

    y_max, y_min = int(ys_m.max()), int(ys_m.min())
    x_max, x_min = int(xs_m.max()), int(xs_m.min())
    x_span = max(1, x_max - x_min)
    altura = max(1, y_max - y_min)

    franja_base = ys_m >= (y_max - 0.12 * altura)
    x_eje_tronco = float(np.median(xs_m[franja_base]))

    comp_mayor = max(nx.connected_components(G_topo), key=len)

    if str(tipologia).lower() == "hidrologia":
        terminales = [n for n in comp_mayor if G_topo.degree(n) == 1]
        if terminales:
            def _score_desembocadura(n: Tuple[int, int]) -> Tuple[float, float]:
                r_nod = float(G_topo.nodes[n].get("radio", 0.0))
                r_aristas = [float(G_topo[n][nb].get("radio", 0.0)) for nb in G_topo.neighbors(n)]
                r_eff = max([r_nod] + r_aristas)
                dist_cent = math.hypot((n[0] - 0.5 * (y_min + y_max)) / altura, (n[1] - 0.5 * (x_min + x_max)) / x_span)
                return (round(r_eff, 3), dist_cent)

            raiz = max(terminales, key=_score_desembocadura)
        else:
            raiz = max(comp_mayor, key=lambda n: float(G_topo.nodes[n].get("radio", 0.0)))
    else:
        raiz = min(
            comp_mayor,
            key=lambda p: ((y_max - p[0]) / altura) * 2.0 + (abs(p[1] - x_eje_tronco) / x_span),
        )

    en_copa = ys_m <= (y_min + 0.75 * altura)
    xs_copa = xs_m[en_copa] if np.any(en_copa) else xs_m
    izq = int(np.count_nonzero(xs_copa < x_eje_tronco))
    der = int(np.count_nonzero(xs_copa > x_eje_tronco))
    asimetria = round(abs(izq - der) / max(1, izq + der), 3)
    return raiz, asimetria


def _calcular_horton_strahler(
    arbol: nx.DiGraph,
) -> Tuple[int, Optional[float], Dict[int, int], Dict[Tuple[int, int], int]]:
    """Aplica el ordenamiento de Horton-Strahler y devuelve también el diccionario por nodo."""
    ordenes: Dict[Tuple[int, int], int] = {}
    for nodo in reversed(list(nx.topological_sort(arbol))):
        hijos = list(arbol.successors(nodo))
        if not hijos:
            ordenes[nodo] = 1
        else:
            ord_hijos = [ordenes[h] for h in hijos]
            m = max(ord_hijos)
            ordenes[nodo] = (m + 1) if ord_hijos.count(m) >= 2 else m

    orden_max = max(ordenes.values()) if ordenes else 1
    conteo_ord: Dict[int, int] = {k: 0 for k in range(1, orden_max + 1)}

    for u, v in arbol.edges():
        if ordenes[u] != ordenes[v]:
            conteo_ord[ordenes[v]] += 1
    conteo_ord[orden_max] = max(1, conteo_ord[orden_max])

    razones = [
        conteo_ord[k] / conteo_ord[k + 1]
        for k in range(1, orden_max)
        if conteo_ord.get(k + 1, 0) > 0 and conteo_ord.get(k, 0) > 0
    ]
    rb = round(float(np.mean(razones)), 3) if razones else None
    return orden_max, rb, conteo_ord, ordenes


def _calcular_orientacion_y_sinuosidad_grafo(G_topo: nx.Graph) -> Dict[str, Any]:
    """
    Calcula estadística direccional axial (0°–180° respecto al Norte) ponderada por
    longitud de segmento:
      - rosa_orientaciones: 12 bins de 15° (ideal para fallas, diaclasas y calles).
      - azimut_dominante_deg: orientación principal de la red/lineamientos.
      - anisotropia_direccional (R ∈ [0, 1]): 0 = isotrópico, 1 = unidireccional puro.
      - entropia_orientacion (H_norm ∈ [0, 1], Boeing 2019): 0 = trama muy ordenada, 1 = caótica.
      - sinuosidad_media / mediana: relación L_curva / L_recta de todos los segmentos.
    """
    n_bins = 12  # Bins de 15° cubriendo [0°, 180°)
    bins_pesos = np.zeros(n_bins, dtype=float)
    sinuosidades: List[float] = []
    azimuts: List[float] = []
    pesos: List[float] = []

    for u, v, data in G_topo.edges(data=True):
        cam = data.get("camino") or [u, v]
        long_px = float(data.get("longitud", 0.0))
        if len(cam) < 2 or long_px < 2.0:
            continue
        y0, x0 = cam[0]
        y1, x1 = cam[-1]
        dx = float(x1 - x0)
        dy_norte = float(y0 - y1)
        dist_recta = math.hypot(dx, dy_norte)
        if dist_recta > 1e-6:
            sinu = max(1.0, long_px / dist_recta)
            sinuosidades.append(float(sinu))
            az = (math.degrees(math.atan2(dx, dy_norte)) + 180.0) % 180.0
            azimuts.append(float(az))
            pesos.append(long_px)
            b_idx = min(n_bins - 1, int(az // (180.0 / n_bins)))
            bins_pesos[b_idx] += long_px

    total_w = float(np.sum(bins_pesos))
    if total_w <= 0.0:
        return {
            "sinuosidad_media": None,
            "sinuosidad_mediana": None,
            "azimut_dominante_deg": None,
            "anisotropia_direccional": None,
            "entropia_orientacion": None,
            "rosa_orientaciones": [],
        }

    # Estadística circular axial (doble ángulo 2*theta)
    ang_rad2 = np.radians(np.array(azimuts) * 2.0)
    w_arr = np.array(pesos)
    c_sum = float(np.sum(w_arr * np.cos(ang_rad2)))
    s_sum = float(np.sum(w_arr * np.sin(ang_rad2)))
    anisotropia = math.hypot(c_sum, s_sum) / total_w
    az_dom = (math.degrees(0.5 * math.atan2(s_sum, c_sum)) + 180.0) % 180.0

    # Entropía normalizada de Shannon sobre los 12 bins (0 = orden máximo, 1 = uniforme)
    probs = bins_pesos / total_w
    probs_pos = probs[probs > 0]
    h_shannon = float(-np.sum(probs_pos * np.log(probs_pos)))
    h_norm = h_shannon / math.log(float(n_bins))

    rosa = [
        {
            "bin_inicio_deg": int(i * 15),
            "bin_fin_deg": int((i + 1) * 15),
            "bin_centro_deg": float(i * 15 + 7.5),
            "pct_longitud": round(float(probs[i] * 100.0), 2),
        }
        for i in range(n_bins)
    ]

    return {
        "sinuosidad_media": round(float(np.mean(sinuosidades)), 3) if sinuosidades else None,
        "sinuosidad_mediana": round(float(np.median(sinuosidades)), 3) if sinuosidades else None,
        "azimut_dominante_deg": round(float(az_dom), 1),
        "anisotropia_direccional": round(float(anisotropia), 3),
        "entropia_orientacion": round(float(h_norm), 3),
        "rosa_orientaciones": rosa,
    }


def analizar_topologia_ramificacion(
    mask: np.ndarray,
    min_espolon_px: int = 5,
    conservar_multicomponentes: bool = False,
    tipologia: str = "vegetacion",
) -> Tuple[np.ndarray, List[Tuple[int, int]], Dict[str, Any]]:
    """
    Extrae esqueleto medial, grafo topológico, porosidad, rugosidad, asimetría,
    Horton-Strahler, Da Vinci, orientación direccional, sinuosidad y bucles cerrados.
    Incluye en el dict de retorno `_grafo_data` para exportación directa a GIS/GraphML.
    """
    area_veg = int(np.count_nonzero(mask))
    if area_veg < 64:
        return np.zeros_like(mask, dtype=bool), [], _resultado_topologia_vacio()

    hull = morphology.convex_hull_image(mask)
    area_hull = int(np.count_nonzero(hull))
    porosidad_optica = round((1.0 - (area_veg / area_hull)) * 100.0, 2) if area_hull > 0 else 0.0

    borde = mask ^ morphology.binary_erosion(mask)
    perimetro_px = int(np.count_nonzero(borde))
    rugosidad_borde = round(float(perimetro_px / (2.0 * math.sqrt(math.pi * area_veg))), 3)

    dist_map = ndimage.distance_transform_edt(mask)
    skel = morphology.skeletonize(mask)

    G_pix = _construir_grafo_esqueleto_limpio(
        skel,
        min_espolon_px=min_espolon_px,
        conservar_multicomponentes=conservar_multicomponentes,
    )
    if G_pix.number_of_nodes() < 10:
        return skel, [], {
            **_resultado_topologia_vacio(),
            "porosidad_optica_pct": porosidad_optica,
            "rugosidad_borde": rugosidad_borde,
            "area_mascara_px": area_veg,
            "area_hull_px": area_hull,
            "perimetro_px": perimetro_px,
        }

    G_topo = _reducir_a_grafo_topologico(
        G_pix,
        dist_map,
        solo_componente_principal=not conservar_multicomponentes,
    )
    if G_topo.number_of_nodes() < 2:
        return skel, [], {
            **_resultado_topologia_vacio(),
            "porosidad_optica_pct": porosidad_optica,
            "rugosidad_borde": rugosidad_borde,
            "area_mascara_px": area_veg,
            "area_hull_px": area_hull,
            "perimetro_px": perimetro_px,
        }

    raiz, asimetria_copa = _encontrar_raiz_y_asimetria(G_topo, mask, tipologia=tipologia)
    arbol = nx.bfs_tree(G_topo, source=raiz)
    orden_max, rb, conteo_ordenes, ordenes_nodos = _calcular_horton_strahler(arbol)

    # Métricas de red general: ciclos cerrados (anastomosis / manzanas), grado medio y longitud
    n_v = G_topo.number_of_nodes()
    n_e = G_topo.number_of_edges()
    n_comp = nx.number_connected_components(G_topo)
    n_ciclos = max(0, n_e - n_v + n_comp)
    indice_anastomosis = round(float(n_ciclos) / max(1.0, float(n_e)), 3)
    grado_medio = round(float(2.0 * n_e) / max(1.0, float(n_v)), 3)
    longitud_red_px = float(sum(float(d.get("longitud", 0.0)) for _, _, d in G_topo.edges(data=True)))
    radio_basal_px = float(G_topo.nodes[raiz].get("radio", 0.0)) if raiz in G_topo else None

    # Orientación direccional (Rosa de Orientaciones) y Sinuosidad
    orient_res = _calcular_orientacion_y_sinuosidad_grafo(G_topo)

    # Ángulos de bifurcación y razón de Da Vinci
    angulos: List[float] = []
    razones_dv: List[float] = []
    nodos_bif_coords: List[Tuple[int, int]] = []
    nodos_metricas: Dict[Tuple[int, int], Dict[str, Any]] = {}

    for nodo in arbol.nodes():
        padres = list(arbol.predecessors(nodo))
        hijos = list(arbol.successors(nodo))
        if len(hijos) >= 2:
            nodos_bif_coords.append(nodo)

        ang_n: Optional[float] = None
        dv_n: Optional[float] = None

        if len(padres) == 1 and len(hijos) >= 2:
            p = padres[0]
            r0 = G_topo[p][nodo]["radio"]
            r_hijos = [G_topo[nodo][h]["radio"] for h in hijos]

            if r0 > 1.2:
                rho_dv = sum(r**2 for r in r_hijos) / (r0**2)
                if 0.25 <= rho_dv <= 2.5:
                    dv_n = round(float(rho_dv), 3)
                    razones_dv.append(float(rho_dv))

            es_hidro = str(tipologia).lower() == "hidrologia"
            if es_hidro:
                # En hidrología, en toda confluencia (grado >= 3) los dos tributarios entrantes
                # forman el ángulo agudo de confluencia (Seybold/Howard <= 90°), excluyendo los
                # ángulos suplementarios obtusos con el cauce saliente aguas abajo.
                vecinos_inc = list(G_topo.neighbors(nodo))
                vecs_inc = []
                for nb in vecinos_inc:
                    cam = G_topo[nodo][nb]["camino"]
                    d_ini = math.hypot(cam[0][0] - nodo[0], cam[0][1] - nodo[1])
                    d_fin = math.hypot(cam[-1][0] - nodo[0], cam[-1][1] - nodo[1])
                    pts = cam if d_ini <= d_fin else list(reversed(cam))
                    if len(pts) >= 4:
                        i_start = min(2, len(pts) - 2)
                        i_end = min(len(pts) - 1, max(i_start + 3, int(len(pts) * 0.65)))
                        v = np.array(
                            [pts[i_end][1] - pts[i_start][1], pts[i_end][0] - pts[i_start][0]],
                            dtype=float,
                        )
                        nm = np.linalg.norm(v)
                        if nm > 0:
                            vecs_inc.append(v / nm)
                if len(vecs_inc) >= 2:
                    pares_deg = []
                    for i_v in range(len(vecs_inc)):
                        for j_v in range(i_v + 1, len(vecs_inc)):
                            cos_t = float(np.clip(np.dot(vecs_inc[i_v], vecs_inc[j_v]), -1.0, 1.0))
                            pares_deg.append(math.degrees(math.acos(cos_t)))
                    if pares_deg:
                        theta_agudo = min(pares_deg)
                        if theta_agudo > 90.0:
                            theta_agudo = 180.0 - theta_agudo
                        if 5.0 <= theta_agudo <= 90.0:
                            ang_n = round(float(theta_agudo), 1)
                            angulos.append(theta_agudo)
            elif len(hijos) == 2:
                vecs = []
                for h in hijos:
                    cam = G_topo[nodo][h]["camino"]
                    d_ini = math.hypot(cam[0][0] - nodo[0], cam[0][1] - nodo[1])
                    d_fin = math.hypot(cam[-1][0] - nodo[0], cam[-1][1] - nodo[1])
                    pts = cam if d_ini <= d_fin else list(reversed(cam))
                    if len(pts) >= 4:
                        i_start = min(2, len(pts) - 2)
                        i_end = min(len(pts) - 1, max(i_start + 3, int(len(pts) * 0.75)))
                        v = np.array(
                            [pts[i_end][1] - pts[i_start][1], pts[i_end][0] - pts[i_start][0]],
                            dtype=float,
                        )
                        nm = np.linalg.norm(v)
                        if nm > 0:
                            vecs.append(v / nm)
                if len(vecs) == 2:
                    cos_t = float(np.clip(np.dot(vecs[0], vecs[1]), -1.0, 1.0))
                    theta_deg = math.degrees(math.acos(cos_t))
                    if 5.0 <= theta_deg <= 170.0:
                        ang_n = round(float(theta_deg), 1)
                        angulos.append(theta_deg)

        if ang_n is not None or dv_n is not None:
            nodos_metricas[nodo] = {"angulo_bif_deg": ang_n, "razon_davinci": dv_n}

    skel_limpio = np.zeros_like(mask, dtype=bool)
    for y, x in G_pix.nodes():
        skel_limpio[y, x] = True

    return skel_limpio, nodos_bif_coords, {
        "porosidad_optica_pct": porosidad_optica,
        "rugosidad_borde": rugosidad_borde,
        "asimetria_copa": asimetria_copa,
        "nodos_bifurcacion": int(len(nodos_bif_coords)),
        "extremos_terminales": int(sum(1 for _, d in G_topo.degree() if d == 1)),
        "n_segmentos_red": int(n_e),
        "n_componentes_red": int(n_comp),
        "n_ciclos_cerrados": int(n_ciclos),
        "indice_anastomosis": indice_anastomosis,
        "grado_medio_nodos": grado_medio,
        "orden_strahler_max": int(orden_max),
        "relacion_bifurcacion_rb": rb,
        "conteo_ordenes_strahler": conteo_ordenes,
        "angulo_mediano_deg": round(float(np.median(angulos)), 1) if angulos else None,
        "angulo_medio_deg": round(float(np.mean(angulos)), 1) if angulos else None,
        "angulos_lista": [round(a, 1) for a in angulos],
        "razon_davinci_mediana": round(float(np.median(razones_dv)), 3) if razones_dv else None,
        "n_mediciones_dv": int(len(razones_dv)),
        "longitud_esqueleto_px": int(G_pix.number_of_nodes()),
        "longitud_red_px": round(longitud_red_px, 2),
        "area_mascara_px": area_veg,
        "area_hull_px": area_hull,
        "perimetro_px": perimetro_px,
        "radio_basal_px": round(radio_basal_px, 2) if radio_basal_px is not None else None,
        "raiz_detectada_yx": raiz,
        **orient_res,
        "_grafo_data": {
            "G_topo": G_topo,
            "arbol_dir": arbol,
            "ordenes_nodos": ordenes_nodos,
            "nodos_metricas": nodos_metricas,
        },
    }


def _resultado_topologia_vacio() -> Dict[str, Any]:
    return {
        "porosidad_optica_pct": 0.0,
        "rugosidad_borde": 0.0,
        "asimetria_copa": 0.0,
        "nodos_bifurcacion": 0,
        "extremos_terminales": 0,
        "n_segmentos_red": 0,
        "n_componentes_red": 0,
        "n_ciclos_cerrados": 0,
        "indice_anastomosis": 0.0,
        "grado_medio_nodos": 0.0,
        "orden_strahler_max": 0,
        "relacion_bifurcacion_rb": None,
        "conteo_ordenes_strahler": {},
        "angulo_mediano_deg": None,
        "angulo_medio_deg": None,
        "angulos_lista": [],
        "razon_davinci_mediana": None,
        "n_mediciones_dv": 0,
        "longitud_esqueleto_px": 0,
        "longitud_red_px": 0.0,
        "area_mascara_px": 0,
        "area_hull_px": 0,
        "perimetro_px": 0,
        "radio_basal_px": None,
        "raiz_detectada_yx": None,
        "sinuosidad_media": None,
        "sinuosidad_mediana": None,
        "azimut_dominante_deg": None,
        "anisotropia_direccional": None,
        "entropia_orientacion": None,
        "rosa_orientaciones": [],
        "_grafo_data": None,
    }


# ==============================================================================
# 4. MATRIZ DE DIAGNÓSTICO DETERMINÍSTICO MULTITIPOLOGÍA (9 DOMINIOS)
# ==============================================================================
def _evaluar_alertas_comunes(metricas: Dict[str, Any], tipologia: str) -> Tuple[str, List[str]]:
    r2 = metricas.get("r2_ajuste")
    cob = metricas.get("cobertura_mascara_pct", 0.0)
    n_bif = metricas.get("nodos_bifurcacion", 0)
    dv = metricas.get("razon_davinci_mediana")
    n_dv = metricas.get("n_mediciones_dv", 0)

    alertas: List[str] = []
    if r2 is None or r2 < 0.96:
        alertas.append(
            f"Ajuste fractal limitado (R² = {r2 if r2 is not None else 'N/D'}). "
            "Ajusta el umbral, cambia el modo de segmentación o recorta el fondo."
        )
    if cob < 1.5 or cob > 85.0:
        alertas.append(
            f"Cobertura de máscara extrema ({cob:.1f}% del encuadre). "
            "Verifica si la silueta está invertida o contaminada por el fondo."
        )
    if tipologia in ("vegetacion", "hidrologia") and n_bif < 3:
        alertas.append(
            f"Se detectaron solo {n_bif} nodos de bifurcación limpios; "
            "Horton-Strahler y ángulos tienen baja potencia estadística."
        )
    if tipologia == "vegetacion" and n_dv < 3 and dv is not None:
        alertas.append(
            f"La razón de Da Vinci se estimó con solo {n_dv} nodos visibles; "
            "puede existir solapamiento foliar sobre las bifurcaciones."
        )
    calidad = "alta" if not alertas else ("media" if len(alertas) <= 2 else "baja")
    return calidad, alertas


def evaluar_matriz_ecofisiologica(
    metricas: Dict[str, Any],
    tipologia: str = "vegetacion",
    subtipo: Optional[str] = None,
    metricas_escaladas: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Traduce las métricas medidas en un diagnóstico científico/biomimético
    adaptado a cada una de las 9 tipologías de la Fractaloteca.
    Para 'vegetacion' preserva las 4 llaves clásicas (fotosintesis, agua, viento, niebla).
    """
    tip = str(tipologia or "vegetacion").lower()
    calidad_global, alertas = _evaluar_alertas_comunes(metricas, tip)

    df = metricas.get("dimension_fractal_2d")
    lac = metricas.get("lacunaridad_media")
    por = metricas.get("porosidad_optica_pct", 0.0)
    rug = metricas.get("rugosidad_borde", 0.0)
    asim = metricas.get("asimetria_copa", 0.0)
    ang = metricas.get("angulo_mediano_deg")
    dv = metricas.get("razon_davinci_mediana")
    rb = metricas.get("relacion_bifurcacion_rb")
    orden = metricas.get("orden_strahler_max", 0)
    sinu = metricas.get("sinuosidad_media")
    az = metricas.get("azimut_dominante_deg")
    aniso = metricas.get("anisotropia_direccional")
    entrop = metricas.get("entropia_orientacion")
    anast = metricas.get("indice_anastomosis", 0.0)
    n_ciclos = metricas.get("n_ciclos_cerrados", 0)
    grado_m = metricas.get("grado_medio_nodos", 0.0)

    me = metricas_escaladas or {}
    esc_ok = bool(me.get("escala_calibrada"))
    dens_str = (
        f"{me['densidad_red_dominio']:.2f} {me['unidad_densidad']} (L={me['longitud_total_red']:.2f} {me['unidad']} en {me['area_dominio_hull']:.2f} {me['unidad_area']})"
        if esc_ok
        else "sin calibración física (activar escala para densidad real)"
    )

    # ------------------------------------------------------------------
    # DOMINIO 1: VEGETACIÓN Y BOTÁNICA (retrocompatible 100%)
    # ------------------------------------------------------------------
    if tip == "vegetacion":
        if df is None:
            foto_cat, foto_txt = "Indeterminada", "No fue posible estimar la dimensión fractal proyectada."
        elif df >= 1.71:
            foto_cat = "Captura intensiva (alta ocupación espacial)"
            foto_txt = (
                f"Dimensión fractal alta (D₂D = {df:.3f}). Maximiza la superficie proyectada "
                "para interceptar radiación difusa (característico de doseles maduros o bosques de niebla andinos)."
            )
        elif df >= 1.46:
            foto_cat = "Balance luz-autosombreado"
            foto_txt = (
                f"Dimensión fractal intermedia (D₂D = {df:.3f}). Equilibra captación solar "
                "periférica con penetración de luz hacia estratos internos de la copa."
            )
        else:
            foto_cat = "Arquitectura abierta / entramado leñoso"
            foto_txt = (
                f"Dimensión fractal baja (D₂D = {df:.3f}). Minimiza el autosombreado bajo "
                "radiación directa intensa o corresponde a una estructura ramificada/nervadura abierta."
            )
        if esc_ok:
            foto_txt += f" Escala física calibrada: densidad = {dens_str}."

        partes_agua: List[str] = []
        if dv is not None:
            if 0.85 <= dv <= 1.15:
                partes_agua.append(f"Conservación de área transversal coherente con la regla de Da Vinci (ρ_DV = {dv:.2f}), consistente con conductancia hidráulica continua del xilema.")
            elif dv < 0.85:
                partes_agua.append(f"Fuste o rama madre hiperreforzada respecto a las hijas (ρ_DV = {dv:.2f}), típico de soporte mecánico alto.")
            else:
                partes_agua.append(f"Expansión aparente hacia ramas distales (ρ_DV = {dv:.2f}), posible efecto de agrupamiento foliar.")
        if ang is not None:
            if ang < 48.0:
                partes_agua.append(f"Ángulo mediano agudo ({ang:.1f}°): favorece flujo cortical (stemflow) hacia la rizosfera.")
            elif ang <= 75.0:
                partes_agua.append(f"Ángulo mediano intermedio ({ang:.1f}°): reparte equilibradamente escurrimiento cortical y goteo periférico.")
            else:
                partes_agua.append(f"Ángulo mediano abierto ({ang:.1f}°): promueve distribución lateral tipo paraguas.")
        if rb is not None:
            partes_agua.append(f"Relación de bifurcación Horton-Strahler R_b = {rb:.2f} (Orden {orden}).")
        if n_ciclos >= 3 and subtipo == "hoja_nervaduras":
            partes_agua.append(f"Se detectan {n_ciclos} bucles cerrados (anastomosis = {anast:.2f}), característica clave de redundancia hidráulica frente a herbivoría/embolismo foliar.")

        agua_cat = "Red redundante (anastomosis)" if (n_ciclos >= 5 and subtipo == "hoja_nervaduras") else (
            "Embudo hidráulico (stemflow)" if (ang is not None and ang < 48.0) else (
                "Hidráulica balanceada" if (dv is not None and 0.85 <= dv <= 1.15) else "Distribución periférica / dosel"
            )
        )
        agua_txt = " ".join(partes_agua) if partes_agua else "No se aislaron suficientes bifurcaciones visibles para inferir la hidráulica interna."

        partes_viento: List[str] = []
        if por >= 45.0:
            viento_cat = "Alta permeabilidad aerodinámica"
            partes_viento.append(f"Porosidad óptica elevada ({por:.1f}%): paso fluido del aire con bajo coeficiente de arrastre.")
        elif por >= 20.0:
            viento_cat = "Cortavientos semipermeable óptimo"
            partes_viento.append(f"Porosidad óptica intermedia ({por:.1f}%): rango óptimo para disipar viento sin vórtices severos.")
        else:
            viento_cat = "Copa compacta de alta resistencia frontal"
            partes_viento.append(f"Copa densa (porosidad {por:.1f}%): mayor área frontal frente a ráfagas.")
        if lac is not None:
            partes_viento.append(f"Lacunaridad Λ = {lac:.2f}.")
        partes_viento.append(
            f"Asimetría lateral marcada ({asim:.2f})." if asim >= 0.25 else f"Silueta balanceada respecto al eje (asimetría = {asim:.2f})."
        )
        viento_txt = " ".join(partes_viento)

        if df is not None and df >= 1.60 and 20.0 <= por <= 50.0:
            niebla_cat = "Alto potencial de intercepción de niebla"
            niebla_txt = f"Alta complejidad fractal (D₂D = {df:.2f}), porosidad intermedia ({por:.1f}%) y rugosidad ({rug:.2f}): perfil sobresaliente para precipitación horizontal."
        elif rug >= 3.5:
            niebla_cat = "Alta rugosidad perimetral de captura"
            niebla_txt = f"Borde muy recortado (rugosidad = {rug:.2f}): incrementa contacto aire-vegetación para condensación y enfriamiento."
        else:
            niebla_cat = "Regulación microclimática moderada"
            niebla_txt = f"Rugosidad ({rug:.2f}) y porosidad ({por:.1f}%) sugieren intercepción moderada en proyección 2D."

        reglas, principios = [], []
        if df is not None and df >= 1.65 and 20.0 <= por <= 48.0:
            reglas.append("Sinergia Niebla-Aerodinámica (D₂D ≥ 1.65 y Porosidad 20–48%): óptimo para atrapanieblas y amortiguación pluvial.")
            principios.append({"principio": "Malla fractal semipermeable de captura hídrica", "aplicacion": "Colectores de niebla andinos y barreras rompevientos de baja turbulencia."})
        if dv is not None and 0.85 <= dv <= 1.15:
            reglas.append("Conservación Hidráulico-Mecánica de Da Vinci (0.85 ≤ ρ_DV ≤ 1.15): mínimo costo energético en transporte.")
            principios.append({"principio": "Red jerárquica de conservación de sección (Da Vinci / Murray)", "aplicacion": "Redes de distribución hídrica, drenaje urbano sostenible (SUDS) y estructuras ramificadas ligeras."})
        if ang is not None and ang < 48.0 and (rb is not None and 2.5 <= rb <= 4.5):
            reglas.append("Embudo de Recarga Localizada (Ángulo < 48° y R_b 2.5–4.5): canalización preferencial de stemflow.")
            principios.append({"principio": "Colector dendrítico de flujo cortical", "aplicacion": "Cosecha pasiva de agua lluvia hacia zanjas de infiltración y recarga local."})
        if not principios:
            principios.append({"principio": "Ramificación fractal jerárquica", "aplicacion": "Disipación multiescala de energía de viento y precipitación."})

        return {
            "tipologia": tip,
            "calidad_global": calidad_global,
            "alertas_calidad": alertas,
            "dimensiones": {
                "fotosintesis": {"titulo": "Eficiencia fotosintética", "acento": "#15803d", "categoria": foto_cat, "interpretacion": foto_txt},
                "agua": {"titulo": "Hidráulica y economía del agua", "acento": "#0369a1", "categoria": agua_cat, "interpretacion": agua_txt},
                "viento": {"titulo": "Adaptación al viento y aerodinámica", "acento": "#b45309", "categoria": viento_cat, "interpretacion": viento_txt},
                "niebla": {"titulo": "Intercepción de niebla y microclima", "acento": "#0f766e", "categoria": niebla_cat, "interpretacion": niebla_txt},
            },
            "reglas_combinatorias": reglas,
            "principios_biomimeticos": principios,
        }

    # ------------------------------------------------------------------
    # DOMINIO 2: HIDROLOGÍA Y REDES FLUVIALES
    # ------------------------------------------------------------------
    if tip == "hidrologia":
        pat_cat = "Red dendrítica ramificada"
        if aniso is not None and aniso >= 0.45:
            pat_cat = "Red con fuerte control estructural (paralela / enrejada)"
        elif df is not None and df >= 1.75:
            pat_cat = "Red de drenaje muy densa (alta disección)"
        d1_txt = (
            f"Dimensión fractal de red D₂D = {df if df is not None else 'N/D'} y lacunaridad Λ = {lac if lac is not None else 'N/D'}. "
            f"Jerarquía Horton–Strahler de Orden {orden} con relación de bifurcación R_b = {rb if rb is not None else 'N/D'} "
            "(valores entre 3.0 y 5.0 son típicos de cuencas naturales sin control estructural extremo)."
        )
        d2_cat = "Respuesta hidrológica rápida" if (esc_ok and me["densidad_red_dominio"] >= 2.5) else "Densidad de drenaje y escala"
        d2_txt = f"Densidad de drenaje D_d: {dens_str}. "
        if esc_ok:
            dd = me["densidad_red_dominio"]
            d2_txt += (
                "Textura fina (alta disección, suelos menos permeables o pendientes fuertes, picos de crecida rápidos)."
                if dd >= 3.0 else (
                    "Textura media (equilibrio entre infiltración y escorrentía superficial)."
                    if dd >= 1.2 else "Textura gruesa (alta infiltración / baja disección superficial)."
                )
            )
        d3_cat = "Alta sinuosidad / meandros" if (sinu and sinu >= 1.35) else ("Sinuosidad moderada" if (sinu and sinu >= 1.12) else "Cauces rectilíneos / encajonados")
        d3_txt = (
            f"Sinuosidad media = {sinu if sinu is not None else 'N/D'}; ángulo mediano de confluencia = {ang if ang is not None else 'N/D'}° "
            "(ángulos cercanos a 60°–75° indican equilibrio energético tipo Howard; ángulos ~90° sugieren control por fracturas)."
        )
        d4_cat = "Alineamiento tectónico marcado" if (aniso and aniso >= 0.40) else "Drenaje isotrópico (litología homogénea)"
        d4_txt = (
            f"Azimut dominante = {az if az is not None else 'N/D'}°, anisotropía R = {aniso if aniso is not None else 'N/D'}, "
            f"entropía direccional H = {entrop if entrop is not None else 'N/D'}."
        )

        reglas = []
        if rb is not None and 3.0 <= rb <= 5.0:
            reglas.append(f"Ley de Horton-Strahler verificada (R_b = {rb:.2f}): red fluvial en equilibrio dinámico (Optimal Channel Network).")
        if aniso is not None and aniso >= 0.40:
            reglas.append(f"Control Estructural del Drenaje (R = {aniso:.2f}, Azimut {az}°): los cauces siguen lineamientos o fracturas preferenciales.")
        principios = [
            {"principio": "Red Óptima de Canales (Rodríguez-Iturbe & Rinaldo)", "aplicacion": "Diseño de sistemas de drenaje urbano sostenible (SUDS) y recolección pluvial con mínima disipación de energía."},
            {"principio": "Jerarquía de amortiguación multiescala", "aplicacion": "Zonificación de restauración riparia priorizando cauces de Orden 1 y 2 (cabeceras de mayor densidad de aporte)."},
        ]
        return {
            "tipologia": tip,
            "calidad_global": calidad_global,
            "alertas_calidad": alertas,
            "dimensiones": {
                "patron_drenaje": {"titulo": "Patrón de drenaje y jerarquía Horton", "acento": "#0284c7", "categoria": pat_cat, "interpretacion": d1_txt},
                "densidad_respuesta": {"titulo": "Densidad de drenaje y respuesta hídrica", "acento": "#0f766e", "categoria": d2_cat, "interpretacion": d2_txt},
                "geometria_cauces": {"titulo": "Sinuosidad y ángulos de confluencia", "acento": "#2563eb", "categoria": d3_cat, "interpretacion": d3_txt},
                "control_estructural": {"titulo": "Control estructural y anisotropía", "acento": "#b45309", "categoria": d4_cat, "interpretacion": d4_txt},
            },
            "reglas_combinatorias": reglas,
            "principios_biomimeticos": principios,
        }

    # ------------------------------------------------------------------
    # DOMINIO 3: MORFOLOGÍA URBANA E INFRAESTRUCTURA
    # ------------------------------------------------------------------
    if tip == "urbano":
        d1_cat = "Tejido urbano compacto" if (df and df >= 1.72) else ("Tejido urbano intermedio" if (df and df >= 1.48) else "Tejido disperso / corredores")
        d1_txt = f"Dimensión fractal urbana D₂D = {df if df is not None else 'N/D'} (Batty & Longley: ciudades consolidadas ~1.65–1.85), lacunaridad Λ = {lac if lac is not None else 'N/D'} y porosidad de vacíos/espacio abierto = {por:.1f}%."
        d2_cat = "Retícula ortogonal ordenada" if (entrop is not None and entrop <= 0.65) else ("Trama semiorgánica / ladera" if (entrop is not None and entrop <= 0.85) else "Trama orgánica / alta entropía")
        d2_txt = f"Entropía direccional vial H = {entrop if entrop is not None else 'N/D'} (0 = damero perfecto, 1 = orientaciones aleatorias), azimut dominante = {az if az is not None else 'N/D'}°, anisotropía R = {aniso if aniso is not None else 'N/D'}."
        d3_cat = "Alta conectividad / malla cerrada" if (n_ciclos >= 5 or grado_m >= 2.6) else "Estructura dendrítica / cul-de-sac"
        d3_txt = f"Grado medio de intersecciones k = {grado_m:.2f}, ciclos/manzanas cerradas detectadas = {n_ciclos} (índice de conectividad cíclica = {anast:.2f})."
        d4_cat = "Densidad de infraestructura y permeabilidad"
        d4_txt = f"Densidad vial/infraestructura: {dens_str}. Rugosidad de borde = {rug:.2f} (mide la complejidad de la interfase urbano-verde o urbano-rural)."

        reglas = []
        if entrop is not None and entrop <= 0.65:
            reglas.append(f"Alta Ortogonalidad Vial (H = {entrop:.2f}): patrón planificado tipo cuadrícula (fácil orientación y trazado de corredores verdes lineales).")
        if por < 25.0 and df is not None and df >= 1.72:
            reglas.append("Alta Impermeabilización / Baja Porosidad (<25%): riesgo elevado de isla de calor urbana y escorrentía pico; priorizar acupuntura verde y SUDS.")
        principios = [
            {"principio": "Ciudad Esponja Fractal (Frankhauser / Batty)", "aplicacion": "Insertar parques de bolsillo y corredores verdes multiescala para elevar la lacunaridad verde sin romper la compacidad urbana."},
            {"principio": "Conectividad multimodal redundante", "aplicacion": "Evaluar intersecciones y ciclos cerrados para optimizar rutas peatonales, ciclorrutas y drenaje pluvial."},
        ]
        return {
            "tipologia": tip,
            "calidad_global": calidad_global,
            "alertas_calidad": alertas,
            "dimensiones": {
                "compacidad_urbana": {"titulo": "Compacidad y ocupación espacial", "acento": "#7c3aed", "categoria": d1_cat, "interpretacion": d1_txt},
                "orden_vial": {"titulo": "Orden direccional (Entropía de Boeing)", "acento": "#2563eb", "categoria": d2_cat, "interpretacion": d2_txt},
                "conectividad_malla": {"titulo": "Conectividad de nodos y manzanas", "acento": "#0f766e", "categoria": d3_cat, "interpretacion": d3_txt},
                "escala_permeabilidad": {"titulo": "Densidad vial e interfase verde-gris", "acento": "#15803d", "categoria": d4_cat, "interpretacion": d4_txt},
            },
            "reglas_combinatorias": reglas,
            "principios_biomimeticos": principios,
        }

    # ------------------------------------------------------------------
    # DOMINIO 4: RELIEVE, GEOMORFOLOGÍA Y GEOLOGÍA ESTRUCTURAL
    # ------------------------------------------------------------------
    if tip == "relieve":
        d1_cat = "Fracturamiento / relieve altamente complejo" if (df and df >= 1.60) else "Trazas estructurales definidas"
        d1_txt = f"Dimensión fractal estructural D₂D = {df if df is not None else 'N/D'} (Turcotte: redes de fallas suelen variar entre 1.2 y 1.7), lacunaridad Λ = {lac if lac is not None else 'N/D'}."
        d2_cat = "Fuerte familia direccional preferente" if (aniso and aniso >= 0.45) else "Familias conjugadas / multidireccionales"
        d2_txt = f"Azimut principal = {az if az is not None else 'N/D'}° (N-E), anisotropía R = {aniso if aniso is not None else 'N/D'}, entropía direccional H = {entrop if entrop is not None else 'N/D'}."
        d3_cat = "Alta intensidad de fracturamiento (P21)" if (esc_ok and me["densidad_red_dominio"] >= 1.5) else "Intensidad lineal P21 y conectividad"
        d3_txt = f"Intensidad lineal P21: {dens_str}. Intersecciones/cruces detectados = {metricas.get('nodos_bifurcacion', 0)}, bucles/bloques cerrados = {n_ciclos}."
        d4_cat = "Implicaciones hidrogeológicas y geotécnicas"
        d4_txt = (
            f"Ángulo mediano de intersección = {ang if ang is not None else 'N/D'}°, sinuosidad = {sinu if sinu is not None else 'N/D'}. "
            "Mayor intersección de diaclasas (grado medio = "
            f"{grado_m:.2f}) incrementa la permeabilidad secundaria en macizos fracturados y controla planos potenciales de deslizamiento."
        )
        reglas = []
        if aniso is not None and aniso >= 0.45:
            reglas.append(f"Anisotropía Estructural Dominante (Azimut {az}°, R={aniso:.2f}): dirección preferencial de esfuerzo tectónico o conductividad hidráulica fracturada.")
        if n_ciclos >= 3:
            reglas.append(f"Red Percolante de Bloques ({n_ciclos} polígonos/ciclos cerrados): alta conectividad hidráulica en roca fracturada.")
        principios = [
            {"principio": "Caracterización de Acuíferos Fracturados (P21 + Rosa)", "aplicacion": "Parametrizar anisotropía de transmisividad en modelos hidrogeológicos de laderas y rocas cristalinas andinas."},
            {"principio": "Geotecnia y estabilidad de macizos", "aplicacion": "Identificar familias de diaclasas y lineamientos para priorizar monitoreo de movimientos en masa."},
        ]
        return {
            "tipologia": tip,
            "calidad_global": calidad_global,
            "alertas_calidad": alertas,
            "dimensiones": {
                "complejidad_geologica": {"titulo": "Complejidad fractal estructural", "acento": "#b45309", "categoria": d1_cat, "interpretacion": d1_txt},
                "orientacion_tectonica": {"titulo": "Rosa de orientaciones y anisotropía", "acento": "#dc2626", "categoria": d2_cat, "interpretacion": d2_txt},
                "intensidad_p21": {"titulo": "Intensidad de fracturamiento (P21)", "acento": "#0f766e", "categoria": d3_cat, "interpretacion": d3_txt},
                "hidrogeologia_geotecnia": {"titulo": "Permeabilidad secundaria y geotecnia", "acento": "#0369a1", "categoria": d4_cat, "interpretacion": d4_txt},
            },
            "reglas_combinatorias": reglas,
            "principios_biomimeticos": principios,
        }

    # ------------------------------------------------------------------
    # DOMINIOS 5–9: SUELOS, ATMÓSFERA, PAISAJE, BIOLOGÍA Y CALIBRACIÓN
    # ------------------------------------------------------------------
    tip_info = ft.obtener_tipologia(tip)
    c_acc = tip_info["color_hex"]

    d1_txt = f"Dimensión fractal D₂D = {df if df is not None else 'N/D'} (R² = {metricas.get('r2_ajuste')}), lacunaridad Λ = {lac if lac is not None else 'N/D'} y porosidad de vacíos = {por:.1f}%."
    d2_txt = f"Métrica física ({tip_info['metrica_densidad_nombre']}): {dens_str}. Rugosidad de contorno = {rug:.2f}."
    d3_txt = f"Topología de red: Orden Strahler {orden} (R_b = {rb if rb is not None else 'N/D'}), {metricas.get('nodos_bifurcacion', 0)} nodos, {n_ciclos} bucles cerrados (anastomosis = {anast:.2f}), grado medio k = {grado_m:.2f}."
    d4_txt = f"Direccionalidad y forma: azimut dominante = {az if az is not None else 'N/D'}°, anisotropía R = {aniso if aniso is not None else 'N/D'}, entropía H = {entrop if entrop is not None else 'N/D'}, sinuosidad = {sinu if sinu is not None else 'N/D'}."

    titulos_dom = {
        "suelos": ("Estructura porosa / agrietamiento", "Densidad de fisuras e infiltración", "Conectividad de percolación (bucles)", "Anisotropía del medio poroso"),
        "atmosfera": ("Geometría fractal de nubes / lluvia", "Escala y densidad de filamentos", "Jerarquía de celdas y vórtices", "Alineamiento y turbulencia"),
        "paisaje": ("Complejidad del mosaico espacial", "Densidad de borde y corredores", "Continuidad y parches (red)", "Orientación de gradientes del paisaje"),
        "biologia": ("Arquitectura orgánica / crecimiento", "Densidad de hifas o venación", "Anastomosis y redundancia biológica", "Simetría y orientación estructural"),
        "calibracion": ("Exactitud fractal (Box-Counting)", "Verificación de escala física", "Topología teórica vs. medida", "Simetría y direccionalidad patrón"),
    }.get(tip, ("Dimensión fractal", "Escala física", "Topología de red", "Orientación y forma"))

    principios_dom = {
        "suelos": [{"principio": "Percolación y flujo preferencial multiescala", "aplicacion": "Evaluar capacidad de infiltración, estabilidad estructural de suelos restaurados y manejo de biosólidos."}],
        "atmosfera": [{"principio": "Cascada multifractal de energía y lluvia", "aplicacion": "Interpretar organización espacial de tormentas (SIATA / PIRAGUA) y turbulencia en canales."}],
        "paisaje": [{"principio": "Geometría de bordes y conectividad ecológica", "aplicacion": "Complementar las cuentas SEEA-EA (Pilar 5) con lacunaridad y complejidad perimetral de hábitats."}],
        "biologia": [{"principio": "Redes resilientes con anastomosis (Micelio / Murray)", "aplicacion": "Diseño de redes descentralizadas tolerantes a fallos y bioinspiración en transporte de nutrientes."}],
        "calibracion": [{"principio": "Auditoría determinística de instrumentos", "aplicacion": "Control de calidad del motor morfométrico y demostración pedagógica en Escuela Taller del Agua."}],
    }.get(tip, [{"principio": "Autosimilitud multiescala", "aplicacion": "Transferencia biomimética general."}])

    return {
        "tipologia": tip,
        "calidad_global": calidad_global,
        "alertas_calidad": alertas,
        "dimensiones": {
            "dim_1": {"titulo": titulos_dom[0], "acento": c_acc, "categoria": f"D₂D = {df:.3f}" if df is not None else "N/D", "interpretacion": d1_txt},
            "dim_2": {"titulo": titulos_dom[1], "acento": "#0f766e", "categoria": "Escala calibrada" if esc_ok else "Escala en píxeles", "interpretacion": d2_txt},
            "dim_3": {"titulo": titulos_dom[2], "acento": "#2563eb", "categoria": f"Orden {orden} · {n_ciclos} ciclos", "interpretacion": d3_txt},
            "dim_4": {"titulo": titulos_dom[3], "acento": "#b45309", "categoria": f"Azimut {az}°" if az is not None else "Isotrópico", "interpretacion": d4_txt},
        },
        "reglas_combinatorias": [],
        "principios_biomimeticos": principios_dom,
    }


# ==============================================================================
# 5. PUENTE ECOHIDROLÓGICO (CONEXIÓN CON RETENCIÓN DEL DOSEL Y BOSQUE A PTAP)
# ==============================================================================
def estimar_puente_ecohidrologico(metricas: Dict[str, Any]) -> Dict[str, Any]:
    df = metricas.get("dimension_fractal_2d") or 1.55
    por = metricas.get("porosidad_optica_pct", 35.0)
    ang = metricas.get("angulo_mediano_deg")
    orden = metricas.get("orden_strahler_max", 4)

    densidad_dosel_pct = float(np.clip(round((100.0 - por) / 5.0) * 5.0, 15.0, 100.0))
    norm_df = np.clip((df - 1.15) / (1.90 - 1.15), 0.0, 1.0)
    iteraciones_ramas = int(np.clip(round(3 + norm_df * 8 + min(orden, 6) * 0.5), 2, 15))

    if ang is None:
        angulo_label = "Medio (60° - Copa Redonda)"
    elif ang < 45.0:
        angulo_label = "Agudo (30° - Forma V)"
    elif ang < 78.0:
        angulo_label = "Medio (60° - Copa Redonda)"
    elif ang < 108.0:
        angulo_label = "Horizontal (90°)"
    else:
        angulo_label = "Llorón (120° - Hacia abajo)"

    lai_proxy = round(float(np.clip(1.2 + norm_df * 3.8 + (densidad_dosel_pct / 100.0) * 1.5, 1.0, 6.5)), 2)

    return {
        "densidad_dosel_pct": densidad_dosel_pct,
        "iteraciones_ramas_sugeridas": iteraciones_ramas,
        "angulo_ramas_label": angulo_label,
        "lai_proxy_estimado": lai_proxy,
    }


# ==============================================================================
# 6. VISUALIZACIÓN OVERLAY Y ORQUESTADOR PRINCIPAL MULTITIPOLOGÍA
# ==============================================================================
def generar_overlay_esqueleto(
    arr_rgb: np.ndarray,
    mask: np.ndarray,
    skel: np.ndarray,
    nodos_bif: List[Tuple[int, int]],
) -> np.ndarray:
    overlay = arr_rgb.copy()
    overlay[~mask] = (overlay[~mask] * 0.18).astype(np.uint8)

    skel_vis = morphology.binary_dilation(skel, morphology.disk(1))
    overlay[skel_vis] = [0, 235, 210]

    h, w = mask.shape
    for y, x in nodos_bif:
        y0, y1 = max(0, y - 2), min(h, y + 3)
        x0, x1 = max(0, x - 2), min(w, x + 3)
        overlay[y0:y1, x0:x1] = [255, 175, 0]

    return overlay


def ejecutar_analisis_fractal_completo(
    image_pil: Image.Image,
    modo_segmentacion: str = "contraluz",
    max_dim: int = 512,
    usar_otsu: bool = True,
    umbral_manual: float = 0.50,
    invertir_mascara: bool = True,
    sensibilidad_verde: float = 0.06,
    saturacion_min: float = 0.14,
    incluir_tronco_oscuro: bool = True,
    min_tamano_objeto: int = 64,
    min_espolon_px: int = 5,
    recorte_relativo: Optional[Tuple[float, float, float, float]] = None,
    tipologia: str = "vegetacion",
    subtipo: Optional[str] = None,
    calibracion_escala: Optional[Dict[str, Any]] = None,
    sigma_ridge_max: float = 4.0,
    canny_sigma: float = 1.6,
) -> Dict[str, Any]:
    """
    Orquestador multitipología: ejecuta segmentación (4 modos), Box-Counting,
    topología completa (Strahler, Da Vinci, orientación, sinuosidad, bucles),
    calibración física de escala, diagnóstico específico por dominio y overlay visual.
    """
    seg = segmentar_imagen_vegetal(
        image_pil=image_pil,
        modo=modo_segmentacion,
        max_dim=max_dim,
        usar_otsu=usar_otsu,
        umbral_manual=umbral_manual,
        invertir_mascara=invertir_mascara,
        sensibilidad_verde=sensibilidad_verde,
        saturacion_min=saturacion_min,
        incluir_tronco_oscuro=incluir_tronco_oscuro,
        min_tamano_objeto=min_tamano_objeto,
        recorte_relativo=recorte_relativo,
        sigma_ridge_max=sigma_ridge_max,
        canny_sigma=canny_sigma,
    )

    res_fractal = calcular_box_counting_y_lacunaridad(seg["mask"])
    conservar_multi = str(tipologia).lower() in ("relieve", "urbano", "suelos", "paisaje") or modo_segmentacion == "bordes_estructurales"
    skel, nodos_bif, res_topo = analizar_topologia_ramificacion(
        seg["mask"],
        min_espolon_px=min_espolon_px,
        conservar_multicomponentes=conservar_multi,
        tipologia=tipologia,
    )
    grafo_data = res_topo.pop("_grafo_data", None)

    cal_eff = calibracion_escala or ft.construir_calibracion_escala(seg["dimensiones_px"], modo_calibracion="sin_escala")
    metricas_escaladas = ft.calcular_metricas_escaladas(
        calibracion=cal_eff,
        longitud_red_px=float(res_topo.get("longitud_red_px", 0.0)),
        area_mascara_px=int(res_topo.get("area_mascara_px", 0)),
        area_hull_px=int(res_topo.get("area_hull_px", 0)),
        perimetro_px=int(res_topo.get("perimetro_px", 0)),
        n_segmentos=int(res_topo.get("n_segmentos_red", 0)),
        n_nodos_bif=int(res_topo.get("nodos_bifurcacion", 0)),
        radio_basal_px=res_topo.get("radio_basal_px"),
        tipologia_id=tipologia,
    )

    metricas: Dict[str, Any] = {
        "tipologia": str(tipologia),
        "subtipo": subtipo or ft.obtener_subtipo(tipologia)["id"],
        "modo_segmentacion": seg["modo_usado"],
        "umbral_segmentacion": seg["umbral_usado"],
        "cobertura_mascara_pct": seg["cobertura_mascara_pct"],
        "dimensiones_px": seg["dimensiones_px"],
        **res_fractal,
        **res_topo,
        "metricas_escaladas": metricas_escaladas,
    }

    diagnostico = evaluar_matriz_ecofisiologica(
        metricas,
        tipologia=tipologia,
        subtipo=subtipo,
        metricas_escaladas=metricas_escaladas,
    )
    puente_eco = estimar_puente_ecohidrologico(metricas)
    overlay = generar_overlay_esqueleto(seg["arr_rgb"], seg["mask"], skel, nodos_bif)

    claves_largas = {
        "escalas",
        "conteos",
        "lacunaridades",
        "log_inv_eps",
        "log_n",
        "angulos_lista",
        "pendiente",
        "intercepto",
        "raiz_detectada_yx",
        "rosa_orientaciones",
    }
    metricas_compactas = {k: v for k, v in metricas.items() if k not in claves_largas}

    return {
        "arr_rgb": seg["arr_rgb"],
        "mask": seg["mask"],
        "skel": skel,
        "overlay": overlay,
        "metricas": metricas,
        "metricas_compactas": metricas_compactas,
        "metricas_escaladas": metricas_escaladas,
        "calibracion_escala": cal_eff,
        "diagnostico": diagnostico,
        "puente_ecohidrologico": puente_eco,
        "grafo_data": grafo_data,
    }


# ==============================================================================
# 6B. MOTOR DE LECTURA CIENTÍFICA INTEGRADA DINÁMICA (DFI TERRITORIAL)
# ==============================================================================
def azimut_a_eje_cardinal(az_deg: Optional[float]) -> str:
    """Convierte un azimut axial [0°, 180°) a su eje cardinal (p. ej. 109.2° -> ESE–ONO)."""
    if az_deg is None:
        return "sin eje dominante"
    try:
        a = float(az_deg) % 180.0
    except Exception:
        return "sin eje dominante"
    sectores = [
        (11.25, "N–S"),
        (33.75, "NNE–SSO"),
        (56.25, "NE–SO"),
        (78.75, "ENE–OSO"),
        (101.25, "E–O"),
        (123.75, "ESE–ONO"),
        (146.25, "SE–NO"),
        (168.75, "SSE–NNO"),
        (180.1, "N–S"),
    ]
    for lim, nombre in sectores:
        if a < lim:
            return nombre
    return "N–S"


def generar_lectura_cientifica_integrada(
    nombre_territorio: str,
    tipologia: str,
    subtipo: str,
    metricas: Dict[str, Any],
    metricas_escaladas: Optional[Dict[str, Any]] = None,
    diagnostico: Optional[Dict[str, Any]] = None,
    zona_vida: str = "No determinada",
    contexto_conservacion: Optional[Dict[str, Any]] = None,
    historial_multicapa: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    Sintetiza dinámicamente una Lectura Científica Integrada (DFI) cruzando:
      1. Morfometría y estructura del dominio activo (D2D, Λ, R, azimut cardinal, H, Rb,
         ángulo agudo de confluencia/ramificación, sinuosidad, Da Vinci y densidad física).
      2. Integración multicapa con otras capas analizadas del mismo territorio en la sesión
         (p. ej. Red D8 + Relieve LiDAR + Ortofoto 2024 / Bosque / Huella Urbana).
      3. Contexto territorial de conservación (Áreas Protegidas SIDAP, Predios Art. 111
         Ley 99/1993 y Predios Conservación SIHCLI en el entorno inmediato).
      4. Implicación operativa para gestión hídrica y ordenamiento territorial.
    """
    tip_id = str(tipologia or "vegetacion").lower().strip()
    tip_info = ft.obtener_tipologia(tip_id)
    sub_info = ft.obtener_subtipo(tip_id, subtipo)
    me = metricas_escaladas or metricas.get("metricas_escaladas") or {}
    ctx = contexto_conservacion or {}
    hist = historial_multicapa or {}

    def _f(v: Any, dec: int = 2) -> str:
        if v is None:
            return "N/D"
        try:
            fv = float(v)
            if math.isnan(fv) or math.isinf(fv):
                return "N/D"
            return f"{fv:.{dec}f}"
        except Exception:
            return str(v)

    d2 = metricas.get("dimension_fractal_2d")
    r2 = metricas.get("r2_ajuste")
    lac = metricas.get("lacunaridad_media")
    por = metricas.get("porosidad_optica_pct")
    ord_m = metricas.get("orden_strahler_max", 1)
    rb = metricas.get("relacion_bifurcacion_rb")
    ang = metricas.get("angulo_mediano_deg")
    dv = metricas.get("razon_davinci_mediana")
    sinu = metricas.get("sinuosidad_media")
    aniso = metricas.get("anisotropia_direccional")
    az = metricas.get("azimut_dominante_deg")
    eje = azimut_a_eje_cardinal(az)
    ent = metricas.get("entropia_orientacion")
    n_seg = int(metricas.get("n_segmentos_red", 0) or 0)
    n_bif = int(metricas.get("nodos_bifurcacion", 0) or 0)
    n_cic = int(metricas.get("n_ciclos_cerrados", 0) or 0)
    k_med = metricas.get("grado_medio_nodos")

    calibrada = bool(me.get("escala_calibrada"))
    dens = me.get("densidad_red_dominio") if calibrada else None
    u_dens = me.get("unidad_densidad", "")
    nom_dens = me.get("nombre_metrica_densidad", "Densidad de red")
    l_tot = me.get("longitud_total_red") if calibrada else None
    u_len = me.get("unidad", "")
    a_hull = me.get("area_dominio_hull") if calibrada else None
    u_area = me.get("unidad_area", "")

    bloques: List[Dict[str, str]] = []

    # 1. Lectura Morfométrica y Estructural del Dominio Activo
    if tip_id == "hidrologia":
        nivel_r = (
            "muy alta" if (aniso is not None and aniso >= 0.55)
            else ("marcada" if (aniso is not None and aniso >= 0.35) else "baja (patrón dendrítico libre)")
        )
        nivel_h = (
            "baja" if (ent is not None and ent < 0.55)
            else ("moderada-baja" if (ent is not None and ent < 0.72) else "alta (distribución omnidireccional)")
        )
        tipo_cauce = (
            "encajonada y rectilínea siguiendo el gradiente fuerte"
            if (sinu is not None and sinu < 1.15)
            else ("transicional con curvas moderadas" if (sinu is not None and sinu < 1.30) else "meándrica de baja pendiente")
        )
        rb_txt = f"jerarquía de Orden {ord_m}"
        if rb is not None:
            if 3.0 <= rb <= 5.0:
                rb_txt = f"cumpliendo la ley de Horton–Strahler (Orden {ord_m}, Rb = {_f(rb, 2)}, dentro del rango de equilibrio fluvial OCN 3.0–5.0)"
            elif rb < 3.0:
                rb_txt = f"con relación de bifurcación compacta (Orden {ord_m}, Rb = {_f(rb, 2)}), típica de cuencas alargadas o tributarios de cabecera"
            else:
                rb_txt = f"con relación de bifurcación elevada (Orden {ord_m}, Rb = {_f(rb, 2)}), indicativa de fuerte control estructural o elongación"
        ang_txt = (
            f" Los ángulos agudos de confluencia (mediana {_f(ang, 1)}°) "
            + (
                "evidencian confluencias cerradas de fuerte gradiente topográfico (régimen torrencial)."
                if ang < 50.0
                else ("concuerdan con cuencas húmedas en equilibrio erosivo (Seybold/Howard 45°–72°)." if ang <= 75.0 else "sugieren intersecciones casi ortogonales controladas por fracturamiento.")
            )
            if ang is not None
            else ""
        )
        dd_txt = (
            f" A escala real se cuantifican {_f(l_tot, 2)} {u_len} de cauces en {_f(a_hull, 2)} {u_area} "
            f"({nom_dens} = {_f(dens, 2)} {u_dens})."
            if calibrada
            else ""
        )
        txt_b1 = (
            f"La combinación de anisotropía {nivel_r} (R = {_f(aniso, 2)}), azimut dominante {_f(az, 1)}° "
            f"(eje {eje}), entropía direccional {nivel_h} (H = {_f(ent, 2)}) y sinuosidad {_f(sinu, 3)} "
            f"indica que la red de {nombre_territorio} desciende {tipo_cauce}, con complejidad fractal "
            f"D₂D = {_f(d2, 3)} (R² = {_f(r2, 4)}) y lacunaridad Λ = {_f(lac, 2)}, {rb_txt}.{ang_txt}{dd_txt}"
        )
        bloques.append({
            "titulo": "Control estructural del drenaje y dinámica fluvial",
            "icono": "🌊",
            "acento": "#0284c7",
            "texto": txt_b1,
        })

    elif tip_id == "relieve":
        nivel_r = "fuerte alineamiento tectónico/estructural" if (aniso is not None and aniso >= 0.35) else "disección multidireccional del terreno"
        p21_txt = f" con intensidad estructural {nom_dens} = {_f(dens, 2)} {u_dens} ({_f(l_tot, 2)} {u_len} en {_f(a_hull, 2)} {u_area})" if calibrada else ""
        txt_b1 = (
            f"El relieve de {nombre_territorio} exhibe {nivel_r} (D₂D = {_f(d2, 3)}, R² = {_f(r2, 4)}, "
            f"anisotropía R = {_f(aniso, 2)}, azimut dominante {_f(az, 1)}° en eje {eje}, entropía H = {_f(ent, 2)}), "
            f"con {n_seg:,} segmentos topográficos y {n_bif:,} nodos de intersección{p21_txt}. "
            f"La presencia de {n_cic:,} bucles/bloques cerrados y lacunaridad Λ = {_f(lac, 2)} refleja "
            f"{'una alta densidad de quiebres de pendiente, filos y micro-valles incisos' if (n_seg >= 150 or (d2 is not None and d2 >= 1.50)) else 'formas de vertiente más amplias y continuas'}."
        )
        bloques.append({
            "titulo": "Disección topográfica y control morfoestructural",
            "icono": "🏔️",
            "acento": "#b45309",
            "texto": txt_b1,
        })

    elif tip_id == "paisaje":
        estado_frag = (
            "matriz boscosa/natural altamente continua y compacta"
            if (por is not None and por < 35.0 and (lac is not None and lac < 2.2))
            else (
                "mosaico heterogéneo en transición con corredores y claros intermedios"
                if (por is not None and por < 65.0)
                else "paisaje altamente fragmentado con parches dispersos y alta exposición de borde"
            )
        )
        dens_txt = f" La densidad de corredores/bordes alcanza {_f(dens, 2)} {u_dens} ({_f(l_tot, 2)} {u_len} sobre {_f(a_hull, 2)} {u_area})." if calibrada else ""
        txt_b1 = (
            f"En {nombre_territorio} se identifica una {estado_frag}: D₂D = {_f(d2, 3)} (R² = {_f(r2, 4)}), "
            f"lacunaridad Λ = {_f(lac, 2)} y porosidad óptica de {_f(por, 1)}%. La red ecológica de cobertura "
            f"alcanza Orden {ord_m} (Rb = {_f(rb, 2)}), con {n_cic:,} circuitos cerrados de conectividad y "
            f"orientación dominante {_f(az, 1)}° (eje {eje}, R = {_f(aniso, 2)}).{dens_txt}"
        )
        bloques.append({
            "titulo": "Estructura del mosaico natural y conectividad ecológica",
            "icono": "🗺️",
            "acento": "#0f766e",
            "texto": txt_b1,
        })

    elif tip_id == "urbano":
        trama = (
            "trama altamente ortogonal/planificada"
            if (ent is not None and ent < 0.58)
            else ("trama mixta (ejes estructurantes con adaptación a ladera)" if (ent is not None and ent < 0.80) else "trama orgánica de ladera con alta dispersión direccional")
        )
        dens_txt = f" Densidad vial/construida: {_f(dens, 2)} {u_dens} ({_f(l_tot, 2)} {u_len} en {_f(a_hull, 2)} {u_area})." if calibrada else ""
        txt_b1 = (
            f"La morfología urbana de {nombre_territorio} muestra una {trama} según la entropía de Boeing "
            f"(H = {_f(ent, 2)}, eje dominante {eje} a {_f(az, 1)}°), con compacidad fractal D₂D = {_f(d2, 3)} "
            f"(R² = {_f(r2, 4)}), porosidad verde/libre de {_f(por, 1)}%, {n_cic:,} ciclos/manzanas y grado medio "
            f"de intersección k = {_f(k_med, 2)}.{dens_txt}"
        )
        bloques.append({
            "titulo": "Morfología urbana, ordenamiento vial e impermeabilidad",
            "icono": "🏙️",
            "acento": "#7c3aed",
            "texto": txt_b1,
        })

    elif tip_id == "vegetacion":
        dv_txt = (
            f"con razón de Da Vinci ρ = {_f(dv, 2)} "
            + ("(conservación óptima del área vascular, mínima resistencia hidráulica)" if (0.85 <= dv <= 1.18) else "(desviación adaptativa por poda, viento o solapamiento 2D)")
            if dv is not None
            else "sin estimación concluyente de Da Vinci"
        )
        txt_b1 = (
            f"La arquitectura vegetal analizada en {nombre_territorio} ({sub_info['nombre']}) presenta "
            f"D₂D = {_f(d2, 3)} (R² = {_f(r2, 4)}), lacunaridad Λ = {_f(lac, 2)} y porosidad óptica de {_f(por, 1)}%, "
            f"jerarquía Horton–Strahler Orden {ord_m} (Rb = {_f(rb, 2)}), ángulo mediano de ramificación "
            f"{_f(ang, 1)}° y {dv_txt}."
        )
        bloques.append({
            "titulo": "Arquitectura del dosel, eficiencia hidráulica y biomecánica",
            "icono": "🌳",
            "acento": "#15803d",
            "texto": txt_b1,
        })

    else:
        dens_txt = f" ({nom_dens}: {_f(dens, 2)} {u_dens})." if calibrada else "."
        txt_b1 = (
            f"El análisis morfométrico de {nombre_territorio} ({tip_info['nombre']} — {sub_info['nombre']}) "
            f"registra D₂D = {_f(d2, 3)} (R² = {_f(r2, 4)}), lacunaridad Λ = {_f(lac, 2)}, porosidad {_f(por, 1)}%, "
            f"Orden {ord_m} (Rb = {_f(rb, 2)}), eje dominante {eje} ({_f(az, 1)}°, R = {_f(aniso, 2)}, H = {_f(ent, 2)}) "
            f"y {n_cic:,} ciclos cerrados{dens_txt}"
        )
        bloques.append({
            "titulo": f"Síntesis morfométrica — {tip_info['nombre']}",
            "icono": tip_info["icono"],
            "acento": tip_info["color_hex"],
            "texto": txt_b1,
        })

    # 2. Integración Multicapa del Territorio (sesión activa)
    otras_capas = {k: v for k, v in hist.items() if k != tip_id and isinstance(v, dict)}
    if otras_capas:
        partes_mc: List[str] = []
        if "hidrologia" in otras_capas:
            ch = otras_capas["hidrologia"]
            partes_mc.append(
                f"drenaje D8 (D₂D={_f(ch.get('d2'), 3)}, Orden {ch.get('orden', '?')}, Rb={_f(ch.get('rb'), 2)}, "
                f"eje {azimut_a_eje_cardinal(ch.get('az'))})"
            )
        if "relieve" in otras_capas:
            cr = otras_capas["relieve"]
            partes_mc.append(
                f"relieve/LiDAR ({cr.get('n_seg', 0):,} segmentos y {cr.get('n_bif', 0):,} nodos, "
                f"D₂D={_f(cr.get('d2'), 3)}, eje {azimut_a_eje_cardinal(cr.get('az'))})"
            )
        if "paisaje" in otras_capas:
            cp = otras_capas["paisaje"]
            partes_mc.append(
                f"cobertura natural/ortofoto (D₂D={_f(cp.get('d2'), 3)}, Λ={_f(cp.get('lac'), 2)}, "
                f"porosidad {_f(cp.get('por'), 1)}%)"
            )
        if "urbano" in otras_capas:
            cu = otras_capas["urbano"]
            partes_mc.append(
                f"huella urbana (D₂D={_f(cu.get('d2'), 3)}, entropía H={_f(cu.get('ent'), 2)}, "
                f"{cu.get('n_cic', 0)} ciclos)"
            )
        if "vegetacion" in otras_capas:
            cv = otras_capas["vegetacion"]
            partes_mc.append(
                f"dosel vegetal (D₂D={_f(cv.get('d2'), 3)}, ρ_DV={_f(cv.get('dv'), 2)})"
            )
        if partes_mc:
            bloques.append({
                "titulo": "Integración multicapa en el territorio activo",
                "icono": "🧩",
                "acento": "#4f46e5",
                "texto": (
                    f"Al cruzar la capa actual ({tip_info['nombre']}) con las capas previas analizadas en esta sesión "
                    f"para {nombre_territorio} —{'; '.join(partes_mc)}— se consolida una lectura tridimensional "
                    f"que vincula forma topográfica, red de escorrentía y matriz de coberturas bajo una misma referencia WGS84."
                ),
            })

    # 3. Contexto de Conservación (SIDAP + Art. 111 + CuencaVerde)
    n_sidap = int(ctx.get("n_areas_sidap", 0) or 0)
    noms_sidap = [str(x) for x in (ctx.get("nombres_sidap") or []) if str(x).strip()][:3]
    n_art111 = int(ctx.get("n_predios_art111", 0) or 0)
    n_cv = int(ctx.get("n_predios_cuencaverde", 0) or 0)
    n_ext = int(ctx.get("n_predios_extra", 0) or 0)

    if any(v > 0 for v in (n_sidap, n_art111, n_cv, n_ext)) or ctx.get("disponible"):
        frases_cons: List[str] = []
        if n_sidap > 0:
            det_s = f" ({', '.join(noms_sidap)})" if noms_sidap else ""
            frases_cons.append(
                f"{n_sidap} área{'s' if n_sidap != 1 else ''} protegida{'s' if n_sidap != 1 else ''} SIDAP{det_s}"
            )
        if n_cv > 0:
            frases_cons.append(f"{n_cv} predio{'s' if n_cv != 1 else ''} de conservación/ejecutados (SIHCLI)")
        if n_art111 > 0:
            frases_cons.append(f"{n_art111} predio{'s' if n_art111 != 1 else ''} adquirido{'s' if n_art111 != 1 else ''} bajo Art. 111 Ley 99/1993")
        if n_ext > 0:
            frases_cons.append(f"{n_ext} predio{'s' if n_ext != 1 else ''} adicionales del Distrito cargados")

        if frases_cons:
            txt_cons = (
                f"El territorio analizado ({nombre_territorio}; zona de vida: {zona_vida}) se articula espacialmente "
                f"con {', '.join(frases_cons)} en su área de influencia inmediata, configurando nodos clave "
                f"para recarga hídrica, regulación de crecientes y conectividad ecológica."
            )
        else:
            txt_cons = (
                f"En el entorno inmediato de {nombre_territorio} (zona de vida: {zona_vida}) no se registran "
                f"traslapes directos con polígonos SIDAP, Art. 111 departamental ni predios ejecutados en la base actual; "
                f"esto resalta la prioridad de estrategias complementarias de infraestructura verde-azul, retiros de quebrada y acuerdos voluntarios."
            )
        bloques.append({
            "titulo": "Recarga hídrica y gobernanza de conservación (SIDAP · Art. 111)",
            "icono": "🛡️",
            "acento": "#059669",
            "texto": txt_cons,
        })

    # 4. Implicación Operativa para Gestión Hídrica / Ordenamiento
    if tip_id == "hidrologia":
        if (aniso is not None and aniso >= 0.45) and (sinu is not None and sinu < 1.20):
            imp_txt = (
                "Priorizar protección de cabeceras, restauración de rondas hídricas en el eje dominante "
                f"{eje} y monitoreo de crecientes súbitas (tiempos de concentración cortos por encajonamiento estructural)."
            )
        else:
            imp_txt = (
                "Conservar la continuidad lateral de las planicies/retiros de cauce y fortalecer la cobertura "
                "vegetal en tributarios de Orden 1–2 para amortiguar picos de escorrentía y carga de sedimentos."
            )
    elif tip_id == "relieve":
        imp_txt = (
            "Integrar los lineamientos y quiebres de pendiente vectorizados en la zonificación de recarga "
            "hídrica y susceptibilidad a movimientos en masa, protegiendo filos divisores y zonas de nacimiento."
        )
    elif tip_id == "urbano":
        if por is not None and por < 35.0:
            imp_txt = (
                "Baja porosidad permeable: priorizar Sistemas Urbanos de Drenaje Sostenible (SUDS), "
                "parques esponja y corredores arbóreos transversales para reducir escorrentía pico e isla de calor."
            )
        else:
            imp_txt = (
                "Aprovechar los vacíos permeables existentes para consolidar corredores verde-azules "
                "continuos conectados a la red de quebradas y retiros urbanos."
            )
    elif tip_id == "paisaje":
        imp_txt = (
            "Priorizar corredores riparios y conectores biológicos que reduzcan la lacunaridad (Λ) "
            "entre remanentes boscosos y enlacen los fragmentos de cabecera con áreas protegidas SIDAP/Art. 111."
        )
    else:
        imp_txt = (
            "Transferir los parámetros arquitectónicos medidos hacia los modelos ecohidrológicos (Dosel/PTAP) "
            "y registrar la ficha en la Fractaloteca PostGIS para seguimiento multitemporal y cuentas SEEA-EA."
        )

    bloques.append({
        "titulo": "Implicación para gestión hídrica y ordenamiento territorial",
        "icono": "🧭",
        "acento": "#0f766e",
        "texto": imp_txt,
    })

    sintesis_md = "\n\n".join(f"**{b['icono']} {b['titulo']}:** {b['texto']}" for b in bloques)
    sintesis_plana = " ".join(f"{b['titulo']}: {b['texto']}" for b in bloques)

    return {
        "titulo": f"Lectura Científica Integrada (DFI) — {nombre_territorio}",
        "subtitulo": f"{tip_info['icono']} {tip_info['nombre']} · {sub_info['nombre']} · Zona de vida: {zona_vida}",
        "bloques": bloques,
        "sintesis_ejecutiva": sintesis_plana,
        "texto_markdown": sintesis_md,
    }


# ==============================================================================
# 7. PATRONES SINTÉTICOS DE CALIBRACIÓN (4 DOMINIOS) + BENCHMARK CLI
# ==============================================================================
def _crear_arbol_sintetico_benchmark(
    size: int = 512, depth: int = 6, angle_deg: float = 28.0
) -> Image.Image:
    """Patrón 1: Árbol de Da Vinci exacto (r1² + r2² = r0²)."""
    img = Image.new("RGB", (size, size), (242, 248, 255))
    draw = ImageDraw.Draw(img)

    def _rama(x: float, y: float, length: float, ang: float, width: float, lvl: int) -> None:
        if lvl == 0 or length < 4:
            return
        x2 = x + length * math.cos(ang)
        y2 = y - length * math.sin(ang)
        draw.line([(x, y), (x2, y2)], fill=(30, 50, 28), width=max(1, int(round(width))))
        rad = math.radians(angle_deg)
        _rama(x2, y2, length * 0.72, ang - rad, width / math.sqrt(2.0), lvl - 1)
        _rama(x2, y2, length * 0.72, ang + rad, width / math.sqrt(2.0), lvl - 1)

    _rama(size / 2, size - 20, size * 0.24, math.pi / 2, 22.0, depth)
    return img


def crear_patron_calibracion(tipo: str = "arbol_davinci", size: int = 512) -> Image.Image:
    """Genera 4 patrones de calibración sintéticos: árbol, cuenca fluvial, malla urbana y diaclasas."""
    t = str(tipo or "arbol_davinci").lower()
    if t == "red_drenaje_sintetica":
        img = Image.new("RGB", (size, size), (245, 247, 250))
        draw = ImageDraw.Draw(img)
        rng = np.random.default_rng(42)

        def _cauce(x: float, y: float, length: float, ang: float, width: float, lvl: int) -> None:
            if lvl == 0 or length < 6:
                return
            xm = x + length * 0.5 * math.cos(ang + float(rng.uniform(-0.18, 0.18)))
            ym = y - length * 0.5 * math.sin(ang + float(rng.uniform(-0.18, 0.18)))
            x2 = x + length * math.cos(ang)
            y2 = y - length * math.sin(ang)
            w_i = max(2, int(round(width)))
            draw.line([(x, y), (xm, ym), (x2, y2)], fill=(12, 74, 110), width=w_i)
            _cauce(x2, y2, length * 0.74, ang - math.radians(31.0), width * 0.74, lvl - 1)
            _cauce(x2, y2, length * 0.68, ang + math.radians(34.0), width * 0.70, lvl - 1)
            if lvl >= 3:
                _cauce(xm, ym, length * 0.52, ang + math.radians(52.0 if lvl % 2 == 0 else -52.0), width * 0.58, lvl - 2)

        _cauce(size * 0.50, size - 18, size * 0.20, math.pi / 2, 12.0, 5)
        return img

    if t == "malla_urbana_sintetica":
        img = Image.new("RGB", (size, size), (248, 250, 252))
        draw = ImageDraw.Draw(img)
        # Calles y carreras ortogonales con una diagonal (parque central vacío)
        for x in range(44, size - 36, 48):
            draw.line([(x, 36), (x, size - 36)], fill=(30, 41, 59), width=5)
        for y in range(44, size - 36, 56):
            draw.line([(36, y), (size - 36, y)], fill=(30, 41, 59), width=5)
        # Avenida diagonal
        draw.line([(44, size - 44), (size - 44, 44)], fill=(30, 41, 59), width=6)
        # Parque central (vacío en la malla)
        draw.rectangle([size // 2 - 42, size // 2 - 42, size // 2 + 42, size // 2 + 42], fill=(248, 250, 252))
        return img

    if t == "red_fracturas_sintetica":
        img = Image.new("RGB", (size, size), (246, 244, 238))
        draw = ImageDraw.Draw(img)
        # Dos familias conjugadas de diaclasas (~30° y ~115°)
        for offset in range(-size, size * 2, 54):
            x0, y0 = offset, size - 10
            x1 = x0 + int((size - 20) * math.tan(math.radians(30.0)))
            draw.line([(x0, y0), (x1, 10)], fill=(68, 52, 38), width=4)
        for offset in range(-size, size * 2, 78):
            x0, y0 = 10, offset
            y1 = y0 + int((size - 20) * math.tan(math.radians(25.0)))
            draw.line([(x0, y0), (size - 10, y1)], fill=(68, 52, 38), width=3)
        return img

    return _crear_arbol_sintetico_benchmark(size=size, depth=6, angle_deg=28.0)


def _ejecutar_benchmark_multitipologia() -> None:
    print("Ejecutando benchmark multitipología de fractal_engine.py (Fase 2)...")
    pruebas = [
        ("vegetacion", "arbol_completo", "arbol_davinci", "contraluz", "m", 15.0),
        ("hidrologia", "cuenca_dendritica", "red_drenaje_sintetica", "red_lineal", "km", 12.0),
        ("urbano", "trama_vial", "malla_urbana_sintetica", "contraluz", "km", 2.0),
        ("relieve", "diaclasas_afloramiento", "red_fracturas_sintetica", "contraluz", "m", 6.0),
    ]
    for tip, sub, pat, modo, u, ancho in pruebas:
        img = crear_patron_calibracion(pat, size=512)
        cal = ft.construir_calibracion_escala((512, 512), unidad=u, ancho_escena_val=ancho)
        res = ejecutar_analisis_fractal_completo(
            img,
            modo_segmentacion=modo,
            tipologia=tip,
            subtipo=sub,
            calibracion_escala=cal,
        )
        m = res["metricas_compactas"]
        me = res["metricas_escaladas"]
        assert m["dimension_fractal_2d"] is not None and m["r2_ajuste"] >= 0.95
        assert res["grafo_data"] is not None
        print(
            f"  [{tip.upper():10s} · {modo:10s}] D2D={m['dimension_fractal_2d']:.3f} (R²={m['r2_ajuste']:.4f}) | "
            f"Ord={m['orden_strahler_max']} | Ciclos={m['n_ciclos_cerrados']} | "
            f"Az={m['azimut_dominante_deg']}° (H={m['entropia_orientacion']}) | "
            f"Dens={me['densidad_red_dominio']:.2f} {me['unidad_densidad']}"
        )
    print("Benchmark Fase 2 completado y verificado con éxito.")


if __name__ == "__main__":
    _ejecutar_benchmark_multitipologia()