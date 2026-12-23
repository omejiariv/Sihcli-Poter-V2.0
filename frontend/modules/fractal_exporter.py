# frontend/modules/fractal_exporter.py
"""
Fase 1B — Motor de Vectorización y Exportación Geoespacial / Analítica de Redes Fractales.

Convierte el grafo topológico (G_topo), el árbol dirigido (Horton-Strahler),
los ángulos/Da Vinci y la curva de Box-Counting en archivos estándar para:
  - SIG (QGIS / ArcGIS / PostGIS): GeoJSON de aristas (LineString) y nodos (Point),
    georreferenciados en WGS84 (EPSG:4326) cuando existe BBox o centroide+escala,
    o en plano métrico local (unidad real / px) con eje Y hacia arriba.
  - Análisis de Grafos (NetworkX / Gephi / Cytoscape / R-igraph): GraphML (.graphml).
  - Ciencia de Datos (Python / Excel / Power BI): CSV de segmentos, nodos y espectro log-log.
  - Paquete integral descargable (.zip) listo para `st.download_button`.

Sin dependencias de Streamlit.
"""

from __future__ import annotations

import io
import json
import math
import zipfile
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import networkx as nx
import numpy as np
import pandas as pd


# ==============================================================================
# 1. PROYECCIÓN DE PÍXELES (y, x) A COORDENADAS GEORREFERENCIADAS O MÉTRICAS
# ==============================================================================
def _proyectar_punto(
    y_px: float,
    x_px: float,
    alto_px: int,
    ancho_px: int,
    calibracion: Dict[str, Any],
) -> Tuple[float, float]:
    """
    Convierte un píxel (fila y, columna x) a:
      - (lon, lat) en WGS84 si `calibracion['georref']['bbox_wgs84']` está presente.
      - (X_real, Y_real) en plano cartesiano métrico (origen abajo-izquierda) en caso contrario.
    """
    georref = calibracion.get("georref")
    if isinstance(georref, dict) and georref.get("bbox_wgs84"):
        lon_min, lat_min, lon_max, lat_max = [float(v) for v in georref["bbox_wgs84"]]
        u_x = float(x_px) / max(1.0, float(ancho_px - 1))
        u_y = float(y_px) / max(1.0, float(alto_px - 1))
        lon = lon_min + u_x * (lon_max - lon_min)
        lat = lat_max - u_y * (lat_max - lat_min)
        return round(lon, 7), round(lat, 7)

    s = float(calibracion.get("px_size_u", 1.0) or 1.0)
    x_m = float(x_px) * s
    y_m = float(max(0, alto_px - 1) - y_px) * s
    return round(x_m, 5), round(y_m, 5)


def _calcular_azimut_y_sinuosidad(camino_yx: List[Tuple[int, int]]) -> Tuple[float, float]:
    """
    Calcula:
      - Azimut axial en [0°, 180°) respecto al Norte (eje Y arriba = 0°, Este = 90°).
      - Sinuosidad = L_real_curva / L_euclidiana_extremos (>= 1.0).
    """
    if len(camino_yx) < 2:
        return 0.0, 1.0

    y0, x0 = camino_yx[0]
    y1, x1 = camino_yx[-1]
    dx = float(x1 - x0)
    dy_norte = float(y0 - y1)  # En imagen, Y crece hacia abajo; hacia arriba es Norte
    dist_recta = math.hypot(dx, dy_norte)
    long_curva = sum(
        math.hypot(camino_yx[i + 1][0] - camino_yx[i][0], camino_yx[i + 1][1] - camino_yx[i][1])
        for i in range(len(camino_yx) - 1)
    )
    sinuosidad = round(long_curva / dist_recta, 4) if dist_recta > 1e-6 else 1.0
    azimut = (math.degrees(math.atan2(dx, dy_norte)) + 180.0) % 180.0
    return round(float(azimut), 2), float(max(1.0, sinuosidad))


# ==============================================================================
# 2. EXTRACCIÓN ESTRUCTURADA DE SEGMENTOS, NODOS Y TABLAS ANALÍTICAS
# ==============================================================================
def construir_tablas_y_geometrias_red(
    G_topo: nx.Graph,
    arbol_dir: Optional[nx.DiGraph],
    ordenes_nodos: Optional[Dict[Tuple[int, int], int]],
    dimensiones_px: Tuple[int, int],
    calibracion: Dict[str, Any],
    nodos_metricas: Optional[Dict[Tuple[int, int], Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    Construye de manera unificada:
      - DataFrame de segmentos/ramas (con longitud real, radio real, orden Strahler,
        azimut, sinuosidad y coordenadas proyectadas).
      - DataFrame de nodos topológicos (raíz, bifurcación, extremo, grado, ángulo, Da Vinci).
      - GeoJSON FeatureCollection de segmentos (LineString) y de nodos (Point).
      - Grafo limpio en NetworkX listo para serializar a GraphML.
    """
    ancho_px, alto_px = int(dimensiones_px[0]), int(dimensiones_px[1])
    s = float(calibracion.get("px_size_u", 1.0) or 1.0)
    unidad = str(calibracion.get("unidad", "px"))
    es_wgs84 = bool(isinstance(calibracion.get("georref"), dict) and calibracion["georref"].get("bbox_wgs84"))
    crs_nombre = "EPSG:4326" if es_wgs84 else f"LOCAL_CARTESIAN_{unidad.upper()}"

    node_id_map: Dict[Tuple[int, int], int] = {
        n: idx + 1 for idx, n in enumerate(sorted(G_topo.nodes()))
    }
    nodos_meta_ext = nodos_metricas or {}

    # --- A. Nodos ---
    filas_nodos: List[Dict[str, Any]] = []
    feats_nodos: List[Dict[str, Any]] = []
    G_export = nx.DiGraph() if (arbol_dir is not None and arbol_dir.number_of_edges() > 0) else nx.Graph()

    raiz_nodo = None
    if arbol_dir is not None and arbol_dir.number_of_nodes() > 0:
        raices = [n for n, d in arbol_dir.in_degree() if d == 0]
        if raices:
            raiz_nodo = raices[0]

    for n, attrs in G_topo.nodes(data=True):
        nid = node_id_map[n]
        deg = int(G_topo.degree(n))
        if n == raiz_nodo:
            tipo_n = "raiz_salida"
        elif deg >= 3:
            tipo_n = "bifurcacion"
        elif deg == 1:
            tipo_n = "extremo_terminal"
        else:
            tipo_n = "paso"

        x_proj, y_proj = _proyectar_punto(n[0], n[1], alto_px, ancho_px, calibracion)
        rad_px = float(attrs.get("radio", 0.0))
        extra_n = nodos_meta_ext.get(n, {})
        ord_n = int((ordenes_nodos or {}).get(n, 0))

        props_n = {
            "node_id": nid,
            "tipo_nodo": tipo_n,
            "grado": deg,
            "orden_strahler": ord_n,
            "y_px": int(n[0]),
            "x_px": int(n[1]),
            "coord_x": x_proj,
            "coord_y": y_proj,
            "radio_px": round(rad_px, 3),
            f"radio_{unidad}": round(rad_px * s, 5),
            "angulo_bif_deg": extra_n.get("angulo_bif_deg"),
            "razon_davinci": extra_n.get("razon_davinci"),
        }
        filas_nodos.append(props_n)
        feats_nodos.append(
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [x_proj, y_proj]},
                "properties": props_n,
            }
        )
        # GraphML no admite valores None
        attrs_gml = {k: (v if v is not None else -1.0) for k, v in props_n.items()}
        G_export.add_node(nid, **attrs_gml)

    # --- B. Aristas / Segmentos ---
    filas_segs: List[Dict[str, Any]] = []
    feats_segs: List[Dict[str, Any]] = []

    aristas_iter = list(arbol_dir.edges()) if (arbol_dir is not None and arbol_dir.number_of_edges() > 0) else list(G_topo.edges())

    for seg_idx, (u, v) in enumerate(aristas_iter, start=1):
        if not G_topo.has_edge(u, v):
            continue
        edata = G_topo[u][v]
        cam = edata.get("camino") or [u, v]
        # Orientar el camino desde u hacia v
        if len(cam) >= 2:
            d_u0 = math.hypot(cam[0][0] - u[0], cam[0][1] - u[1])
            d_u1 = math.hypot(cam[-1][0] - u[0], cam[-1][1] - u[1])
            if d_u1 < d_u0:
                cam = list(reversed(cam))

        # Simplificación suave si el camino tiene demasiados vértices (conservando extremos)
        if len(cam) > 40:
            paso = max(1, len(cam) // 35)
            cam_vis = cam[::paso]
            if cam_vis[-1] != cam[-1]:
                cam_vis.append(cam[-1])
        else:
            cam_vis = cam

        coords_line = [
            list(_proyectar_punto(pt[0], pt[1], alto_px, ancho_px, calibracion))
            for pt in cam_vis
        ]
        if len(coords_line) < 2:
            continue

        long_px = float(edata.get("longitud", 0.0))
        rad_px = float(edata.get("radio", 0.0))
        azimut_deg, sinuosidad = _calcular_azimut_y_sinuosidad(cam)
        ord_seg = int((ordenes_nodos or {}).get(v, (ordenes_nodos or {}).get(u, 0)))

        props_e = {
            "segment_id": seg_idx,
            "nodo_u": node_id_map[u],
            "nodo_v": node_id_map[v],
            "orden_strahler": ord_seg,
            "longitud_px": round(long_px, 3),
            f"longitud_{unidad}": round(long_px * s, 5),
            "radio_px": round(rad_px, 3),
            f"diametro_{unidad}": round(rad_px * 2.0 * s, 5),
            "azimut_deg": azimut_deg,
            "sinuosidad": sinuosidad,
            "n_vertices": len(cam),
        }
        filas_segs.append(props_e)
        feats_segs.append(
            {
                "type": "Feature",
                "geometry": {"type": "LineString", "coordinates": coords_line},
                "properties": props_e,
            }
        )
        attrs_e_gml = {k: (val if val is not None else -1.0) for k, val in props_e.items()}
        G_export.add_edge(node_id_map[u], node_id_map[v], **attrs_e_gml)

    geojson_segmentos = {
        "type": "FeatureCollection",
        "name": "red_fractal_segmentos",
        "metadata": {
            "crs": crs_nombre,
            "es_georreferenciado_wgs84": es_wgs84,
            "unidad_metrica": unidad,
            "generado_en": datetime.now().isoformat(),
        },
        "features": feats_segs,
    }
    geojson_nodos = {
        "type": "FeatureCollection",
        "name": "red_fractal_nodos",
        "metadata": {
            "crs": crs_nombre,
            "es_georreferenciado_wgs84": es_wgs84,
            "unidad_metrica": unidad,
            "generado_en": datetime.now().isoformat(),
        },
        "features": feats_nodos,
    }

    return {
        "crs": crs_nombre,
        "es_wgs84": es_wgs84,
        "df_segmentos": pd.DataFrame(filas_segs),
        "df_nodos": pd.DataFrame(filas_nodos),
        "geojson_segmentos": geojson_segmentos,
        "geojson_nodos": geojson_nodos,
        "grafo_export": G_export,
    }


def serializar_graphml_bytes(grafo_export: nx.Graph) -> bytes:
    """Serializa el grafo topológico a GraphML (compatible con NetworkX, Gephi, igraph)."""
    buf = io.BytesIO()
    nx.write_graphml(grafo_export, buf)
    return buf.getvalue()


def construir_df_boxcounting(metricas: Dict[str, Any], calibracion: Dict[str, Any]) -> pd.DataFrame:
    """Construye tabla analítica del espectro Box-Counting + Lacunaridad en px y unidades reales."""
    escalas = metricas.get("escalas") or []
    conteos = metricas.get("conteos") or []
    lacs = metricas.get("lacunaridades") or []
    s = float(calibracion.get("px_size_u", 1.0) or 1.0)
    unidad = str(calibracion.get("unidad", "px"))
    filas = []
    for i, eps in enumerate(escalas):
        n_val = conteos[i] if i < len(conteos) else None
        lac_val = lacs[i] if i < len(lacs) else None
        filas.append(
            {
                "caja_px": int(eps),
                f"caja_{unidad}": round(float(eps) * s, 5),
                "cajas_ocupadas_N": int(n_val) if n_val is not None else None,
                "ln_inv_eps": round(math.log(1.0 / float(eps)), 5) if eps > 0 else None,
                "ln_N": round(math.log(float(n_val)), 5) if (n_val and n_val > 0) else None,
                "lacunaridad": lac_val,
            }
        )
    return pd.DataFrame(filas)


def construir_paquete_zip_analitico(
    nombre_base: str,
    paquete_red: Dict[str, Any],
    df_boxcounting: pd.DataFrame,
    resumen_json: Dict[str, Any],
    overlay_png_bytes: Optional[bytes] = None,
    mascara_png_bytes: Optional[bytes] = None,
) -> bytes:
    """
    Empaqueta en un único archivo .ZIP listo para descargar todos los insumos
    geoespaciales y analíticos de la estructura fractal evaluada:
      - red_segmentos.geojson (LineString con atributos Strahler/longitud/azimut/sinuosidad)
      - red_nodos.geojson (Point con bifurcaciones, ángulos y Da Vinci)
      - red_topologica.graphml (grafo completo para NetworkX / Gephi / igraph)
      - segmentos_red.csv, nodos_red.csv, espectro_boxcounting.csv
      - perfil_completo.json
      - overlay_esqueleto.png y mascara_binaria.png (si se proveen)
      - README_ESCALA_Y_CRS.txt
    """
    slug = "".join(c if c.isalnum() or c in ("_", "-") else "_" for c in str(nombre_base)).strip("_")[:48] or "fractal"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            f"{slug}_segmentos.geojson",
            json.dumps(paquete_red["geojson_segmentos"], ensure_ascii=False, indent=2),
        )
        zf.writestr(
            f"{slug}_nodos.geojson",
            json.dumps(paquete_red["geojson_nodos"], ensure_ascii=False, indent=2),
        )
        zf.writestr(
            f"{slug}_grafo.graphml",
            serializar_graphml_bytes(paquete_red["grafo_export"]),
        )
        zf.writestr(
            f"{slug}_segmentos.csv",
            paquete_red["df_segmentos"].to_csv(index=False),
        )
        zf.writestr(
            f"{slug}_nodos.csv",
            paquete_red["df_nodos"].to_csv(index=False),
        )
        zf.writestr(
            f"{slug}_espectro_boxcounting.csv",
            df_boxcounting.to_csv(index=False),
        )
        zf.writestr(
            f"{slug}_perfil_completo.json",
            json.dumps(resumen_json, ensure_ascii=False, indent=2, default=str),
        )
        if overlay_png_bytes:
            zf.writestr(f"{slug}_overlay_esqueleto.png", overlay_png_bytes)
        if mascara_png_bytes:
            zf.writestr(f"{slug}_mascara_binaria.png", mascara_png_bytes)

        readme = (
            f"PAQUETE GEOESPACIAL Y ANALÍTICO — FRACTALOTECA SIHCLI-POTER\n"
            f"Muestra: {nombre_base}\n"
            f"CRS de capas GeoJSON: {paquete_red['crs']}\n"
            f"Georreferenciado en WGS84: {'Sí' if paquete_red['es_wgs84'] else 'No (plano métrico local)'}\n"
            f"Segmentos exportados: {len(paquete_red['df_segmentos'])}\n"
            f"Nodos topológicos exportados: {len(paquete_red['df_nodos'])}\n\n"
            f"Contenido:\n"
            f" - *_segmentos.geojson : Líneas vectoriales (QGIS / ArcGIS / GeoPandas)\n"
            f" - *_nodos.geojson     : Puntos de bifurcación, raíz y extremos\n"
            f" - *_grafo.graphml     : Grafo topológico (NetworkX / Gephi / R-igraph)\n"
            f" - *_segmentos.csv     : Tabla de aristas (Strahler, longitud, azimut, sinuosidad)\n"
            f" - *_nodos.csv         : Tabla de nodos (grado, ángulos, Da Vinci)\n"
            f" - *_espectro_boxcounting.csv : Curva Log-Log y Lacunaridad multiescala\n"
            f" - *_perfil_completo.json     : Metadatos, escala y diagnóstico completo\n"
        )
        zf.writestr("README_ESCALA_Y_CRS.txt", readme)

    return buf.getvalue()


if __name__ == "__main__":
    print("Ejecutando autodiagnóstico de fractal_exporter.py contra fractal_engine.py...")
    try:
        from modules import fractal_engine as fe
        from modules import fractal_taxonomy as ft
    except ImportError:
        import fractal_engine as fe
        import fractal_taxonomy as ft
    from scipy import ndimage
    from skimage import morphology

    img_demo = fe._crear_arbol_sintetico_benchmark(size=512, depth=6, angle_deg=28.0)
    res = fe.ejecutar_analisis_fractal_completo(img_demo, modo_segmentacion="contraluz")
    mask = res["mask"]
    dist_map = ndimage.distance_transform_edt(mask)
    skel = morphology.skeletonize(mask)
    G_pix = fe._construir_grafo_esqueleto_limpio(skel)
    G_topo = fe._reducir_a_grafo_topologico(G_pix, dist_map)
    raiz, _ = fe._encontrar_raiz_y_asimetria(G_topo, mask)
    arbol = nx.bfs_tree(G_topo, source=raiz)

    # Calcular ordenes por nodo
    ordenes: Dict[Tuple[int, int], int] = {}
    for nodo in reversed(list(nx.topological_sort(arbol))):
        hijos = list(arbol.successors(nodo))
        if not hijos:
            ordenes[nodo] = 1
        else:
            oh = [ordenes[h] for h in hijos]
            m_o = max(oh)
            ordenes[nodo] = (m_o + 1) if oh.count(m_o) >= 2 else m_o

    cal = ft.construir_calibracion_escala((512, 512), unidad="m", ancho_escena_val=15.0, centroide_latlon=(6.25, -75.56))
    paq = construir_tablas_y_geometrias_red(G_topo, arbol, ordenes, (512, 512), cal)
    df_bc = construir_df_boxcounting(res["metricas"], cal)
    zip_bytes = construir_paquete_zip_analitico("Arbol_DaVinci_15m", paq, df_bc, res["metricas_compactas"])

    assert len(paq["df_segmentos"]) > 20
    assert len(paq["df_nodos"]) > 20
    assert paq["es_wgs84"] is True
    assert len(zip_bytes) > 2000

    # Verificar que GeoPandas lee directamente el GeoJSON exportado
    import geopandas as gpd
    gdf_lines = gpd.GeoDataFrame.from_features(paq["geojson_segmentos"]["features"], crs="EPSG:4326")
    assert len(gdf_lines) == len(paq["df_segmentos"])
    print(f"  [Test GeoJSON/GeoPandas] OK -> {len(gdf_lines)} LineStrings en {paq['crs']} | Columnas: {list(gdf_lines.columns)[:7]}")
    print(f"  [Test GraphML + ZIP]     OK -> ZIP completo de {len(zip_bytes):,} bytes con {len(paq['df_nodos'])} nodos y {len(df_bc)} escalas Box-Counting")
    print("fractal_exporter.py verificado con éxito.")