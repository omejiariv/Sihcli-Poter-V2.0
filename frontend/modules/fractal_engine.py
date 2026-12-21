# modules/fractal_engine.py
"""
Motor determinístico de morfometría fractal, topología de ramificación
y diagnóstico ecofisiológico / biomimético vegetal para SIHCLI-POTER.

Diseñado sin dependencias de Streamlit para permitir:
- Pruebas unitarias locales (CLI / PowerShell / WSL).
- Caché eficiente desde la capa UI (@st.cache_data).
- Inyección de métricas exactas hacia la capa multimodal (Paso 2)
  y hacia el simulador ecohidrológico Bosque a PTAP.
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Tuple

import networkx as nx
import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage, stats
from skimage import color, filters, morphology


# ==============================================================================
# 1. PREPROCESAMIENTO Y SEGMENTACIÓN DUAL (CONTRALUZ Y CAMPO)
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
) -> Dict[str, Any]:
    """
    Aísla la silueta vegetal de la fotografía mediante dos modos:
      - 'contraluz': Otsu o umbral manual sobre luminancia perceptual (Rec. 709).
      - 'campo_vegetacion': Índice Excess Green (ExG) + filtro HSV + corteza oscura.

    Parámetros:
        recorte_relativo: tupla opcional (x0, y0, x1, y1) en [0.0, 1.0] para ROI.
    """
    img_rgb = image_pil.convert("RGB")

    # Recorte opcional de región de interés (ROI)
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

        # Follaje verde-amarillento a verde oscuro (rango estándar en HSV)
        mask_verde = (
            (exg > sensibilidad_verde)
            & (sat >= saturacion_min)
            & (hue >= 0.14)
            & (hue <= 0.49)
        )

        if incluir_tronco_oscuro:
            # Exclusión de tonos azulados de cielo/neblina y captura de fuste/ramas leñosas
            no_cielo = ~((hue >= 0.50) & (hue <= 0.73) & (val > 0.30))
            mask_madera = no_cielo & (val < 0.42) & (val > 0.02) & (r >= b * 0.92)
            mask = mask_verde | mask_madera
        else:
            mask = mask_verde

        mask = morphology.binary_closing(mask, morphology.disk(1))
        umbral_usado = float(sensibilidad_verde)
    else:
        umbral_usado = (
            float(filters.threshold_otsu(gray)) if usar_otsu else float(umbral_manual)
        )
        mask = (gray < umbral_usado) if invertir_mascara else (gray > umbral_usado)

    # Limpieza morfológica de artefactos diminutos
    mask = morphology.remove_small_objects(
        mask.astype(bool), min_size=max(16, int(min_tamano_objeto))
    )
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


# ==============================================================================
# 2. DIMENSIÓN FRACTAL (BOX-COUNTING) Y LACUNARIDAD EN CAJA AJUSTADA
# ==============================================================================
def calcular_box_counting_y_lacunaridad(mask: np.ndarray) -> Dict[str, Any]:
    """
    Calcula la dimensión fractal proyectada (D_2D), el R^2 del ajuste log-log,
    el error estándar y la lacunaridad multiescala (Lambda) sobre el bounding box
    estricto de la silueta vegetal (invariante al margen de fondo).
    """
    ys, xs = np.where(mask)
    if len(ys) < 64:
        return _resultado_fractal_vacio()

    # Recorte estricto a la silueta para evitar sesgo por cielo vacío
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
# 3. ESQUELETO, GRAFO TOPOLÓGICO, HORTON-STRAHLER, DA VINCI Y AERODINÁMICA
# ==============================================================================
def _construir_grafo_esqueleto_limpio(
    skel: np.ndarray, min_espolon_px: int = 5
) -> nx.Graph:
    """Construye el grafo 8-conexo del esqueleto principal y poda espolones de ruido."""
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

    comp_mayor = max(nx.connected_components(G), key=len)
    G_main = G.subgraph(comp_mayor).copy()

    # Poda iterativa de ramas terminales diminutas causadas por pixelación de borde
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
        comp_mayor = max(nx.connected_components(G_main), key=len)
        G_main = G_main.subgraph(comp_mayor).copy()

    return G_main


def _reducir_a_grafo_topologico(
    G_pix: nx.Graph, dist_map: np.ndarray
) -> nx.Graph:
    """
    Contrae grupos adyacentes de píxeles de bifurcación (grado >= 3) en un único
    supernodo topológico y almacena longitud, radio y trazado de cada rama real.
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
                        longitud=float(
                            math.hypot(sn_end[0] - sn_start[0], sn_end[1] - sn_start[1])
                        ),
                        radio=float(
                            0.5
                            * (
                                dist_map[sn_start[0], sn_start[1]]
                                + dist_map[sn_end[0], sn_end[1]]
                            )
                        ),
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
                    radios_seg = [
                        float(dist_map[p[0], p[1]]) for p in camino[i0:i1]
                    ] or [float(dist_map[p[0], p[1]]) for p in camino]
                    r_med = float(np.median(radios_seg))
                    long_px = sum(
                        math.hypot(
                            camino[i + 1][0] - camino[i][0],
                            camino[i + 1][1] - camino[i][1],
                        )
                        for i in range(n_c - 1)
                    )
                    if (
                        not G_topo.has_edge(sn_start, sn_end)
                        or long_px < G_topo[sn_start][sn_end]["longitud"]
                    ):
                        G_topo.add_edge(
                            sn_start,
                            sn_end,
                            camino=camino,
                            longitud=float(long_px),
                            radio=r_med,
                        )

    if G_topo.number_of_nodes() == 0:
        return G_topo

    comp_t = max(nx.connected_components(G_topo), key=len)
    return G_topo.subgraph(comp_t).copy()


def _encontrar_raiz_y_asimetria(
    G_topo: nx.Graph, mask: np.ndarray
) -> Tuple[Tuple[int, int], float]:
    """
    Ubica la base del tronco a partir del 12% inferior de la silueta vegetal
    y calcula la asimetría lateral de la copa (indicador de efecto bandera por viento).
    """
    ys_m, xs_m = np.where(mask)
    if len(ys_m) == 0 or G_topo.number_of_nodes() == 0:
        return (0, 0), 0.0

    y_max, y_min = int(ys_m.max()), int(ys_m.min())
    x_span = max(1, int(xs_m.max() - xs_m.min()))
    altura = max(1, y_max - y_min)

    franja_base = ys_m >= (y_max - 0.12 * altura)
    x_eje_tronco = float(np.median(xs_m[franja_base]))

    raiz = min(
        G_topo.nodes(),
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
) -> Tuple[int, Optional[float], Dict[int, int]]:
    """Aplica el ordenamiento fluvial de Horton-Strahler al árbol de ramificación."""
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
    return orden_max, rb, conteo_ord


def analizar_topologia_ramificacion(
    mask: np.ndarray, min_espolon_px: int = 5
) -> Tuple[np.ndarray, List[Tuple[int, int]], Dict[str, Any]]:
    """
    Extrae esqueleto medial, nodos de bifurcación, porosidad óptica, rugosidad de borde,
    asimetría de copa, Horton-Strahler (Rb), ángulos entre ramas y regla de Da Vinci.
    """
    area_veg = int(np.count_nonzero(mask))
    if area_veg < 64:
        return np.zeros_like(mask, dtype=bool), [], _resultado_topologia_vacio()

    # Porosidad óptica dentro de la envolvente convexa
    hull = morphology.convex_hull_image(mask)
    area_hull = int(np.count_nonzero(hull))
    porosidad_optica = (
        round((1.0 - (area_veg / area_hull)) * 100.0, 2) if area_hull > 0 else 0.0
    )

    # Rugosidad perimetral normalizada (indicador de intercepción de niebla y contorno)
    borde = mask ^ morphology.binary_erosion(mask)
    perimetro_px = int(np.count_nonzero(borde))
    rugosidad_borde = round(
        float(perimetro_px / (2.0 * math.sqrt(math.pi * area_veg))), 3
    )

    # Transformada de distancia euclidiana (radio local de cada rama en px)
    dist_map = ndimage.distance_transform_edt(mask)
    skel = morphology.skeletonize(mask)

    G_pix = _construir_grafo_esqueleto_limpio(skel, min_espolon_px=min_espolon_px)
    if G_pix.number_of_nodes() < 10:
        return skel, [], {
            **_resultado_topologia_vacio(),
            "porosidad_optica_pct": porosidad_optica,
            "rugosidad_borde": rugosidad_borde,
        }

    G_topo = _reducir_a_grafo_topologico(G_pix, dist_map)
    if G_topo.number_of_nodes() < 2:
        return skel, [], {
            **_resultado_topologia_vacio(),
            "porosidad_optica_pct": porosidad_optica,
            "rugosidad_borde": rugosidad_borde,
        }

    raiz, asimetria_copa = _encontrar_raiz_y_asimetria(G_topo, mask)
    arbol = nx.bfs_tree(G_topo, source=raiz)

    orden_max, rb, conteo_ordenes = _calcular_horton_strahler(arbol)

    # Ángulos de bifurcación y razón de Da Vinci en nodos bifurcados
    angulos: List[float] = []
    razones_dv: List[float] = []
    nodos_bif_coords: List[Tuple[int, int]] = []

    for nodo in arbol.nodes():
        padres = list(arbol.predecessors(nodo))
        hijos = list(arbol.successors(nodo))
        if len(hijos) >= 2:
            nodos_bif_coords.append(nodo)

        if len(padres) == 1 and len(hijos) >= 2:
            p = padres[0]
            r0 = G_topo[p][nodo]["radio"]
            r_hijos = [G_topo[nodo][h]["radio"] for h in hijos]

            if r0 > 1.2:
                rho_dv = sum(r**2 for r in r_hijos) / (r0**2)
                if 0.25 <= rho_dv <= 2.5:
                    razones_dv.append(float(rho_dv))

            if len(hijos) == 2:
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
                            [
                                pts[i_end][1] - pts[i_start][1],
                                pts[i_end][0] - pts[i_start][0],
                            ],
                            dtype=float,
                        )
                        nm = np.linalg.norm(v)
                        if nm > 0:
                            vecs.append(v / nm)
                if len(vecs) == 2:
                    cos_t = float(np.clip(np.dot(vecs[0], vecs[1]), -1.0, 1.0))
                    theta_deg = math.degrees(math.acos(cos_t))
                    if 5.0 <= theta_deg <= 170.0:
                        angulos.append(theta_deg)

    # Reconstruir máscara del esqueleto limpio tras poda
    skel_limpio = np.zeros_like(mask, dtype=bool)
    for y, x in G_pix.nodes():
        skel_limpio[y, x] = True

    return skel_limpio, nodos_bif_coords, {
        "porosidad_optica_pct": porosidad_optica,
        "rugosidad_borde": rugosidad_borde,
        "asimetria_copa": asimetria_copa,
        "nodos_bifurcacion": int(len(nodos_bif_coords)),
        "extremos_terminales": int(sum(1 for _, d in G_topo.degree() if d == 1)),
        "orden_strahler_max": int(orden_max),
        "relacion_bifurcacion_rb": rb,
        "conteo_ordenes_strahler": conteo_ordenes,
        "angulo_mediano_deg": round(float(np.median(angulos)), 1) if angulos else None,
        "angulo_medio_deg": round(float(np.mean(angulos)), 1) if angulos else None,
        "angulos_lista": [round(a, 1) for a in angulos],
        "razon_davinci_mediana": (
            round(float(np.median(razones_dv)), 3) if razones_dv else None
        ),
        "n_mediciones_dv": int(len(razones_dv)),
        "longitud_esqueleto_px": int(G_pix.number_of_nodes()),
        "raiz_detectada_yx": raiz,
    }


def _resultado_topologia_vacio() -> Dict[str, Any]:
    return {
        "porosidad_optica_pct": 0.0,
        "rugosidad_borde": 0.0,
        "asimetria_copa": 0.0,
        "nodos_bifurcacion": 0,
        "extremos_terminales": 0,
        "orden_strahler_max": 0,
        "relacion_bifurcacion_rb": None,
        "conteo_ordenes_strahler": {},
        "angulo_mediano_deg": None,
        "angulo_medio_deg": None,
        "angulos_lista": [],
        "razon_davinci_mediana": None,
        "n_mediciones_dv": 0,
        "longitud_esqueleto_px": 0,
        "raiz_detectada_yx": None,
    }


# ==============================================================================
# 4. MATRIZ ECOFISIOLÓGICA Y BIOMIMÉTICA (ANDINA / TROPICAL)
# ==============================================================================
def evaluar_matriz_ecofisiologica(metricas: Dict[str, Any]) -> Dict[str, Any]:
    """
    Traduce las métricas geométricas medidas en un diagnóstico ecofisiológico
    estructurado con reglas combinatorias, principios biomiméticos y alertas de calidad.
    """
    df = metricas.get("dimension_fractal_2d")
    r2 = metricas.get("r2_ajuste")
    lac = metricas.get("lacunaridad_media")
    por = metricas.get("porosidad_optica_pct", 0.0)
    rug = metricas.get("rugosidad_borde", 0.0)
    asim = metricas.get("asimetria_copa", 0.0)
    ang = metricas.get("angulo_mediano_deg")
    dv = metricas.get("razon_davinci_mediana")
    n_dv = metricas.get("n_mediciones_dv", 0)
    rb = metricas.get("relacion_bifurcacion_rb")
    cob = metricas.get("cobertura_mascara_pct", 0.0)
    n_bif = metricas.get("nodos_bifurcacion", 0)

    # --- A. Alertas de calidad metodológica ---
    alertas: List[str] = []
    if r2 is None or r2 < 0.96:
        alertas.append(
            f"Ajuste fractal limitado (R² = {r2 if r2 is not None else 'N/D'}). "
            "Ajusta el umbral, cambia el modo de segmentación o recorta el fondo."
        )
    if cob < 2.0 or cob > 85.0:
        alertas.append(
            f"Cobertura de máscara extrema ({cob:.1f}% del encuadre). "
            "Verifica si la silueta está invertida o contaminada por el fondo."
        )
    if n_bif < 3:
        alertas.append(
            f"Se detectaron solo {n_bif} nodos de bifurcación limpios. "
            "Las métricas de Horton-Strahler y ángulos tienen baja potencia estadística "
            "(habitual en copas muy cerradas que ocultan las ramas internas)."
        )
    if n_dv < 3 and dv is not None:
        alertas.append(
            f"La razón de Da Vinci se estimó con solo {n_dv} nodos visibles; "
            "puede existir solapamiento foliar sobre los diámetros de las ramas."
        )

    calidad_global = "alta" if not alertas else ("media" if len(alertas) <= 2 else "baja")

    # --- B. Evaluación por dimensión evolutiva ---
    # 1. Fotosíntesis y arquitectura lumínica
    if df is None:
        foto_cat = "Indeterminada"
        foto_txt = "No fue posible estimar la dimensión fractal proyectada."
    elif df >= 1.71:
        foto_cat = "Captura intensiva (alta ocupación espacial)"
        foto_txt = (
            f"Dimensión fractal alta (D₂D = {df:.3f}). Maximiza la superficie proyectada "
            "para interceptar radiación difusa (característico de doseles maduros o "
            "bosques de niebla andinos como Quercus humboldtii o Ficus)."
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
            "radiación directa intensa (p. ej. pioneras heliófitas como Cecropia) o "
            "corresponde a una estructura de ramas sin follaje denso."
        )

    # 2. Hidráulica y economía del agua
    partes_agua: List[str] = []
    if dv is not None:
        if 0.85 <= dv <= 1.15:
            partes_agua.append(
                f"Conservación de área transversal coherente con la regla de Da Vinci "
                f"(ρ_DV = {dv:.2f}), consistente con conductancia hidráulica continua del xilema."
            )
        elif dv < 0.85:
            partes_agua.append(
                f"Fuste o rama madre hiperreforzada respecto a las hijas (ρ_DV = {dv:.2f}), "
                "típico de árboles en crestas ventosas o especies con alto soporte mecánico."
            )
        else:
            partes_agua.append(
                f"Expansión aparente de área hacia ramas distales (ρ_DV = {dv:.2f}), "
                "posiblemente influenciada por agrupamiento foliar sobre las bifurcaciones."
            )
    if ang is not None:
        if ang < 48.0:
            partes_agua.append(
                f"Ángulo mediano agudo ({ang:.1f}°): favorece la arquitectura en embudo "
                "y el flujo cortical (stemflow), concentrando lluvia hacia la rizosfera."
            )
        elif ang <= 75.0:
            partes_agua.append(
                f"Ángulo mediano intermedio ({ang:.1f}°): reparte equilibradamente el "
                "escurrimiento cortical y el goteo periférico (throughfall)."
            )
        else:
            partes_agua.append(
                f"Ángulo mediano abierto ({ang:.1f}°): promueve copa extendida y "
                "distribución lateral del agua lluvia (efecto paraguas)."
            )
    if rb is not None:
        partes_agua.append(
            f"Relación de bifurcación Horton-Strahler R_b = {rb:.2f} "
            "(análogo topológico a la eficiencia de redes fluviales de drenaje)."
        )

    agua_cat = (
        "Embudo hidráulico (stemflow)"
        if (ang is not None and ang < 48.0)
        else ("Hidráulica balanceada" if (dv is not None and 0.85 <= dv <= 1.15) else "Distribución periférica / dosel")
    )
    agua_txt = (
        " ".join(partes_agua)
        if partes_agua
        else "No se aislaron suficientes bifurcaciones leñosas visibles para inferir la hidráulica interna."
    )

    # 3. Adaptación al viento y aerodinámica
    partes_viento: List[str] = []
    if por >= 45.0:
        viento_cat = "Alta permeabilidad aerodinámica"
        partes_viento.append(
            f"Porosidad óptica elevada ({por:.1f}%): permite el paso fluido del aire "
            "reduciendo drásticamente el coeficiente de arrastre ante ráfagas."
        )
    elif por >= 20.0:
        viento_cat = "Cortavientos semipermeable óptimo"
        partes_viento.append(
            f"Porosidad óptica intermedia ({por:.1f}%): rango óptimo para disipar "
            "energía del viento sin generar vórtices severos a sotavento."
        )
    else:
        viento_cat = "Copa compacta de alta resistencia frontal"
        partes_viento.append(
            f"Copa densa (porosidad {por:.1f}%): presenta mayor área frontal al viento; "
            "su resiliencia depende de la flexibilidad de ramas/peciolos o anclaje radicular."
        )

    if lac is not None:
        if lac <= 1.35:
            partes_viento.append(f"Lacunaridad baja (Λ = {lac:.2f}): distribución muy homogénea de masa.")
        elif lac <= 2.20:
            partes_viento.append(f"Lacunaridad media (Λ = {lac:.2f}): claros internos que ventilan la copa.")
        else:
            partes_viento.append(f"Lacunaridad alta (Λ = {lac:.2f}): estructura muy abierta con grandes vacíos.")

    if asim >= 0.25:
        partes_viento.append(
            f"Asimetría lateral marcada ({asim:.2f}): sugiere posible efecto bandera "
            "por vientos dominantes, pendiente pronunciada o fototropismo lateral."
        )
    else:
        partes_viento.append(f"Silueta balanceada respecto al eje del fuste (asimetría = {asim:.2f}).")

    viento_txt = " ".join(partes_viento)

    # 4. Intercepción de niebla y amortiguación microclimática
    if df is not None and df >= 1.60 and 20.0 <= por <= 50.0:
        niebla_cat = "Alto potencial de intercepción de niebla"
        niebla_txt = (
            f"Combinación de alta complejidad fractal (D₂D = {df:.2f}), porosidad "
            f"intermedia ({por:.1f}%) y rugosidad perimetral ({rug:.2f}): perfil "
            "sobresaliente para capturar precipitación horizontal en bosques de niebla "
            "y amortiguar la energía cinética de la lluvia."
        )
    elif rug >= 3.5:
        niebla_cat = "Alta rugosidad perimetral de captura"
        niebla_txt = (
            f"Borde muy recortado (rugosidad = {rug:.2f}): incrementa la superficie "
            "de contacto aire-vegetación para condensación de neblina y enfriamiento microclimático."
        )
    else:
        niebla_cat = "Regulación microclimática moderada"
        niebla_txt = (
            f"Rugosidad de contorno ({rug:.2f}) y porosidad ({por:.1f}%) sugieren "
            "intercepción moderada en proyección 2D; la retención real dependerá de "
            "la microtextura foliar (pubescencia, cera y acúmenes)."
        )

    # --- C. Reglas combinatorias y principios biomiméticos ---
    reglas_activadas: List[str] = []
    principios_biomimeticos: List[Dict[str, str]] = []

    if df is not None and df >= 1.65 and 20.0 <= por <= 48.0:
        reglas_activadas.append(
            "Sinergia Niebla-Aerodinámica (D₂D ≥ 1.65 y Porosidad 20–48%): "
            "estructura ideal para atrapanieblas y barreras de amortiguación pluvial."
        )
        principios_biomimeticos.append(
            {
                "principio": "Malla fractal semipermeable de captura hídrica",
                "aplicacion": (
                    "Diseño de colectores de niebla (atrapanieblas) en cuencas altas "
                    "andinas y barreras vivas rompevientos de mínima turbulencia."
                ),
            }
        )

    if dv is not None and 0.85 <= dv <= 1.15:
        reglas_activadas.append(
            "Conservación Hidráulico-Mecánica de Da Vinci (0.85 ≤ ρ_DV ≤ 1.15): "
            "mínimo costo energético en transporte de fluido y esfuerzos cortantes uniformes."
        )
        principios_biomimeticos.append(
            {
                "principio": "Red jerárquica de conservación de sección (Ley de Murray / Da Vinci)",
                "aplicacion": (
                    "Optimización de redes de distribución hídrica, drenaje urbano "
                    "sostenible (SUDS) y estructuras ramificadas ligeras."
                ),
            }
        )

    if ang is not None and ang < 48.0 and (rb is not None and 2.5 <= rb <= 4.5):
        reglas_activadas.append(
            "Embudo de Recarga Localizada (Ángulo < 48° y R_b 2.5–4.5): "
            "canalización preferencial de lluvia hacia el tronco y recarga de humedad edáfica."
        )
        principios_biomimeticos.append(
            {
                "principio": "Colector dendrítico de flujo cortical (Stemflow)",
                "aplicacion": (
                    "Sistemas pasivos de cosecha de agua lluvia hacia zanjas de "
                    "infiltración y recarga de acuíferos locales."
                ),
            }
        )

    if df is not None and df >= 1.70 and (lac is not None and lac <= 1.35):
        reglas_activadas.append(
            "Dosel Sombrilla Compacto (D₂D ≥ 1.70 y Λ ≤ 1.35): "
            "máxima intercepción solar y sombra térmica, pero mayor carga de viento."
        )
        principios_biomimeticos.append(
            {
                "principio": "Cubierta bioclimática de máxima sombra",
                "aplicacion": (
                    "Sombreado pasivo en infraestructura urbana y reducción de "
                    "evaporación en cuerpos de agua o reservorios."
                ),
            }
        )

    if not principios_biomimeticos:
        principios_biomimeticos.append(
            {
                "principio": "Ramificación fractal jerárquica",
                "aplicacion": (
                    "Disipación gradual de energía de viento y lluvia mediante "
                    "múltiples escalas de bifurcación."
                ),
            }
        )

    return {
        "calidad_global": calidad_global,
        "alertas_calidad": alertas,
        "dimensiones": {
            "fotosintesis": {"categoria": foto_cat, "interpretacion": foto_txt},
            "agua": {"categoria": agua_cat, "interpretacion": agua_txt},
            "viento": {"categoria": viento_cat, "interpretacion": viento_txt},
            "niebla": {"categoria": niebla_cat, "interpretacion": niebla_txt},
        },
        "reglas_combinatorias": reglas_activadas,
        "principios_biomimeticos": principios_biomimeticos,
    }


# ==============================================================================
# 5. PUENTE ECOHIDROLÓGICO (CONEXIÓN CON RETENCIÓN DEL DOSEL Y BOSQUE A PTAP)
# ==============================================================================
def estimar_puente_ecohidrologico(metricas: Dict[str, Any]) -> Dict[str, Any]:
    """
    Convierte las métricas medidas de la fotografía en parámetros sugeridos
    compatibles con los controles de 'Retención del Dosel' y 'Bosque a PTAP'
    en 04_🍃_Biodiversidad.py.
    """
    df = metricas.get("dimension_fractal_2d") or 1.55
    por = metricas.get("porosidad_optica_pct", 35.0)
    ang = metricas.get("angulo_mediano_deg")
    orden = metricas.get("orden_strahler_max", 4)

    # Densidad efectiva del dosel (10% a 100%) inversamente ligada a porosidad
    densidad_dosel_pct = float(np.clip(round((100.0 - por) / 5.0) * 5.0, 15.0, 100.0))

    # Nivel de ramificación equivalente (slider 2..15 en Bosque a PTAP)
    norm_df = np.clip((df - 1.15) / (1.90 - 1.15), 0.0, 1.0)
    iteraciones_ramas = int(np.clip(round(3 + norm_df * 8 + min(orden, 6) * 0.5), 2, 15))

    # Etiqueta exacta del select_slider de ángulo en tab_micro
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

    # Proxy de LAI efectivo (1.0 a 6.5) combinando D_2D y llenado de copa
    lai_proxy = round(float(np.clip(1.2 + norm_df * 3.8 + (densidad_dosel_pct / 100.0) * 1.5, 1.0, 6.5)), 2)

    return {
        "densidad_dosel_pct": densidad_dosel_pct,
        "iteraciones_ramas_sugeridas": iteraciones_ramas,
        "angulo_ramas_label": angulo_label,
        "lai_proxy_estimado": lai_proxy,
    }


# ==============================================================================
# 6. VISUALIZACIÓN OVERLAY Y ORQUESTADOR PRINCIPAL
# ==============================================================================
def generar_overlay_esqueleto(
    arr_rgb: np.ndarray,
    mask: np.ndarray,
    skel: np.ndarray,
    nodos_bif: List[Tuple[int, int]],
) -> np.ndarray:
    """
    Genera imagen compuesta: fondo atenuado, silueta vegetal real,
    esqueleto medial en cian y nodos de bifurcación resaltados en ámbar.
    """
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
) -> Dict[str, Any]:
    """
    Orquestador de alto nivel: ejecuta segmentación, Box-Counting, topología,
    matriz ecofisiológica, puente ecohidrológico y genera el overlay visual.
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
    )

    res_fractal = calcular_box_counting_y_lacunaridad(seg["mask"])
    skel, nodos_bif, res_topo = analizar_topologia_ramificacion(
        seg["mask"], min_espolon_px=min_espolon_px
    )

    metricas: Dict[str, Any] = {
        "modo_segmentacion": seg["modo_usado"],
        "umbral_segmentacion": seg["umbral_usado"],
        "cobertura_mascara_pct": seg["cobertura_mascara_pct"],
        "dimensiones_px": seg["dimensiones_px"],
        **res_fractal,
        **res_topo,
    }

    diagnostico = evaluar_matriz_ecofisiologica(metricas)
    puente_eco = estimar_puente_ecohidrologico(metricas)
    overlay = generar_overlay_esqueleto(seg["arr_rgb"], seg["mask"], skel, nodos_bif)

    # Resumen compacto sin vectores largos (ideal para JSON e inyección a IA en Paso 2)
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
    }
    metricas_compactas = {k: v for k, v in metricas.items() if k not in claves_largas}

    return {
        "arr_rgb": seg["arr_rgb"],
        "mask": seg["mask"],
        "skel": skel,
        "overlay": overlay,
        "metricas": metricas,
        "metricas_compactas": metricas_compactas,
        "diagnostico": diagnostico,
        "puente_ecohidrologico": puente_eco,
    }


# ==============================================================================
# 7. AUTODIAGNÓSTICO LOCAL (BENCHMARK CON ÁRBOL SINTÉTICO DE DA VINCI)
# ==============================================================================
def _crear_arbol_sintetico_benchmark(
    size: int = 512, depth: int = 6, angle_deg: float = 28.0
) -> Image.Image:
    """Genera un árbol fractal sintético que cumple exactamente r1² + r2² = r0²."""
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


if __name__ == "__main__":
    print("Ejecutando benchmark matemático de fractal_engine.py...")
    img_demo = _crear_arbol_sintetico_benchmark(size=512, depth=6, angle_deg=28.0)
    res = ejecutar_analisis_fractal_completo(img_demo, modo_segmentacion="contraluz")

    m = res["metricas_compactas"]
    print(f"  D_2D           : {m['dimension_fractal_2d']} (R² = {m['r2_ajuste']})")
    print(f"  Lacunaridad    : {m['lacunaridad_media']}")
    print(f"  Porosidad      : {m['porosidad_optica_pct']}%")
    print(f"  Asimetría copa : {m['asimetria_copa']} (esperado ≈ 0.00)")
    print(f"  Horton-Strahler: Orden {m['orden_strahler_max']} | Rb = {m['relacion_bifurcacion_rb']}")
    print(f"  Ángulo mediano : {m['angulo_mediano_deg']}° (teórico = 56.0°)")
    print(f"  Regla Da Vinci : ρ = {m['razon_davinci_mediana']} (teórico = 1.00)")
    print(f"  Puente Ecohidr.: {res['puente_ecohidrologico']}")
    print(f"  Calidad global : {res['diagnostico']['calidad_global']}")
