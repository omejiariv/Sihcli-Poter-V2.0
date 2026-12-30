# frontend/modules/geomorfologia_geologia_engine.py
"""
Motor de Geología Dinámica y Morfoestructura para `05_🏔️_Geomorfologia.py` (v5).

Conecta los servicios oficiales del Servicio Geológico Colombiano (SGC) — tanto REST
vectorial (Antioquia UCG Layer 5 y Mapa Geológico de Colombia V2023 Layer 733) como
WMS (`GetMap`) — y `public.zonas_hidrogeologicas` (PostGIS) con el DEM en memoria:

  1. **Carga Vectorial SGC + Caché SSD (`.cache_aleph_poligonos/_geo_sgc_v5/`)**:
     Descarga una sola vez las unidades geológicas recortadas al territorio activo,
     normaliza símbolo, litología, edad y grupo de roca (Ígnea, Metamórfica,
     Sedimentaria, Depósitos Cuaternarios) y asigna una paleta geológica determinista.
  2. **Drapeado Geológico en 3D (`rasterizar_geologia_en_dem` + `obtener_textura_wms_sgc_en_dem`)**:
     Rasteriza polígonos SGC sobre la malla del DEM en <0.05 s para pintar `go.Surface`
     con colores litológicos reales y tooltip interactivo (Símbolo + Roca + Edad), con
     respaldo WMS `GetMap` RGB para Amenaza Mov. en Masa 100K y Mapa Geológico V2023.
  3. **Corte Topográfico-Geológico Vivo (`calcular_corte_topografico_geologico`)**:
     Sección transversal interactiva (W–E, N–S, SW–NE, NW–SE) que colorea el perfil
     de elevación según la formación geológica aflorante y marca los contactos litológicos.
  4. **Matriz Morfo-Litológica y Competencia de la Roca (`calcular_matriz_morfolitologica`)**:
     Cruza Litología × DEM × Pendiente real × Rugosidad TRI × Geoformas TPI para evaluar
     competencia geomorfológica y aptitud hidrogeológica por unidad rocosa.
  5. **Pestaña `🪨 Geología Dinámica` (`render_tab_geologia_dinamica_pro`)** y
     **Visor Hidro-Geológico (`render_visor_hidro_geologia_sgc`)** para `🌊 Hidrología`.
"""

from __future__ import annotations

import hashlib
import html
import io
import json
import math
import os
import re
import unicodedata
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd


SGC_REST_ENDPOINTS: Dict[str, Dict[str, str]] = {
    "sgc_antioquia_ucg": {
        "nombre": "Geología Antioquia SGC (1:100K · UCG)",
        "url": "https://srvags.sgc.gov.co/arcgis/rest/services/Geologia/Geologia_Por_Departamentos/MapServer/5/query",
    },
    "sgc_mgc_2023": {
        "nombre": "Mapa Geológico de Colombia SGC V2023 (1:500K)",
        "url": "https://srvags.sgc.gov.co/arcgis/rest/services/Mapa_Geologico_Colombia/Mapa_Geologico_Colombia_V2023/MapServer/733/query",
    },
    "sgc_mgc_2020": {
        "nombre": "Mapa Geológico Colombiano SGC 2020 (Respaldo)",
        "url": "https://srvags.sgc.gov.co/arcpro/rest/services/Geologia/Mapa_Geologico_Colombiano_2020/MapServer/21/query",
    },
}

SGC_WMS_MGC_2023 = (
    "https://srvags.sgc.gov.co/arcgis/services/Mapa_Geologico_Colombia/"
    "Mapa_Geologico_Colombia_V2023/MapServer/WMSServer"
)
SGC_WMS_MOV_MASA_100K = (
    "https://srvags.sgc.gov.co/arcgis/services/Mapa_Nacional_Amenaza_Mov_Masa_100K/"
    "Mapa_Nacional_Amenaza_Movimientos_Masa_100K/MapServer/WMSServer"
)

CACHE_DIR_GEO = os.path.join(".cache_aleph_poligonos", "_geo_sgc_v5")

PALETA_GRUPOS_ROCA: Dict[str, List[str]] = {
    "Depósitos Cuaternarios": ["#fde047", "#facc15", "#eab308", "#bef264", "#d9f99d", "#fef08a"],
    "Ígnea Plutónica": ["#ef4444", "#dc2626", "#f87171", "#fb7185", "#e11d48", "#b91c1c"],
    "Ígnea Volcánica / Ultramáfica": ["#9333ea", "#7e22ce", "#a855f7", "#c026d3", "#6b21a8", "#db2777"],
    "Metamórfica": ["#10b981", "#059669", "#14b8a6", "#0d9488", "#34d399", "#047857"],
    "Sedimentaria": ["#3b82f6", "#2563eb", "#0284c7", "#38bdf8", "#60a5fa", "#1d4ed8"],
    "Otra / Sin clasificar": ["#94a3b8", "#64748b", "#cbd5e1", "#a1a1aa", "#78716c"],
}

COLOR_GRUPO_BASE: Dict[str, str] = {
    "Depósitos Cuaternarios": "#eab308",
    "Ígnea Plutónica": "#dc2626",
    "Ígnea Volcánica / Ultramáfica": "#9333ea",
    "Metamórfica": "#0d9488",
    "Sedimentaria": "#2563eb",
    "Otra / Sin clasificar": "#64748b",
}


def _esc(val: Any) -> str:
    return html.escape(str("" if val is None else val))


def _safe_float(val: Any, default: float = float("nan")) -> float:
    try:
        fv = float(val)
        return default if (math.isnan(fv) or math.isinf(fv)) else fv
    except Exception:
        return default


def _norm_txt(val: Any) -> str:
    s = str(val or "").strip().lower()
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("utf-8")
    return re.sub(r"\s+", " ", s).strip()


def _clasificar_grupo_roca(simbolo: str, descripcion: str, edad: str = "") -> str:
    txt = _norm_txt(f"{simbolo} {descripcion} {edad}")
    sim_u = str(simbolo or "").strip()
    if any(k in txt for k in (
        "aluvial", "coluvial", "fluviolacustre", "fluvio", "deposito", "terraza",
        "llanura", "cuaternario", "holoceno", "pleistoceno", "ceniza", "abanico",
        "vertiente", "escombros", "turba", "cono",
    )) or sim_u.startswith(("Q", "q")):
        return "Depósitos Cuaternarios"
    if any(k in txt for k in (
        "diorit", "granodiorit", "tonalit", "batolito", "stock", "granit", "monzonit",
        "pluton", "intrusiv", "gabro", "cuarzodiorit", "cuarzomonzonit", "pegmatit",
    )):
        return "Ígnea Plutónica"
    if any(k in txt for k in (
        "dunit", "serpentin", "peridot", "basalt", "andesit", "dacit", "riolit",
        "toba", "volcan", "diabasa", "espilita", "porfido", "ultramaf", "ofiolit", "piroclast",
    )):
        return "Ígnea Volcánica / Ultramáfica"
    if any(k in txt for k in (
        "esquist", "anfibolit", "neis", "gneis", "filit", "pizarr", "migmatit",
        "metamor", "marmol", "cuarcit", "granulit", "milonit", "hornfel", "metasediment", "metabasalt",
    )):
        return "Metamórfica"
    if any(k in txt for k in (
        "arenisc", "lutit", "lodolit", "arcillolit", "conglomerad", "caliz", "limolit",
        "sediment", "formacion", "shale", "chert", "carbon", "marga", "brecha sediment",
    )):
        return "Sedimentaria"
    return "Otra / Sin clasificar"


def _aptitud_hidrogeologica(grupo: str, descripcion: str) -> str:
    txt = _norm_txt(descripcion)
    if grupo == "Depósitos Cuaternarios":
        if any(k in txt for k in ("aluvial", "terraza", "grava", "arena", "abanico")):
            return "Porosidad primaria (Acuífero libre / recarga alta)"
        return "Porosidad primaria variable (Coluvio / acuitardo local)"
    if grupo == "Sedimentaria":
        if any(k in txt for k in ("arenisc", "conglomerad", "caliz")):
            return "Porosidad primaria/secundaria (Acuífero moderado)"
        return "Baja permeabilidad (Lutitas/lodolitas — acuitardo)"
    if grupo in ("Ígnea Plutónica", "Ígnea Volcánica / Ultramáfica", "Metamórfica"):
        return "Permeabilidad secundaria (Fisuras, fallas y saprolito)"
    return "Hidrogeología mixta / por verificar"


def _competencia_geomorfologica(grupo: str, pend_med: float, tri_med: float) -> str:
    if grupo == "Depósitos Cuaternarios":
        return "Baja (Material no consolidado / erodable)"
    if not math.isnan(pend_med) and (pend_med >= 22.0 or (not math.isnan(tri_med) and tri_med >= 42.0)):
        return "Alta (Roca competente formadora de escarpes)"
    if not math.isnan(pend_med) and pend_med >= 12.0:
        return "Media-Alta (Relieve colinado / vertientes activas)"
    return "Media (Meteorización avanzada / altiplano)"


def _asignar_colores_unidades(unidades: List[Tuple[str, str]]) -> Dict[str, str]:
    """Asigna un color determinista y bien diferenciado a cada unidad según su grupo de roca."""
    contadores: Dict[str, int] = {}
    mapa: Dict[str, str] = {}
    for etiq, grp in unidades:
        pal = PALETA_GRUPOS_ROCA.get(grp, PALETA_GRUPOS_ROCA["Otra / Sin clasificar"])
        idx = contadores.get(grp, 0)
        mapa[etiq] = pal[idx % len(pal)]
        contadores[grp] = idx + 1
    return mapa


def _extraer_campos_sgc(props: Dict[str, Any]) -> Tuple[str, str, str, str]:
    """Extrae `(simbolo, unidad_lito, descripcion, edad)` de atributos heterogéneos del SGC."""
    pl = {str(k).lower(): v for k, v in (props or {}).items()}

    def _pick(keys: Tuple[str, ...]) -> str:
        for k in keys:
            for pk, pv in pl.items():
                if pk == k or k in pk:
                    s = str(pv or "").strip()
                    if s and s.lower() not in ("none", "null", "nan", "n/a", "<null>"):
                        return s
        return ""

    sim = _pick(("simboloucg", "simbolo", "simb", "ucg", "codigo", "cod_ucg", "cod_geo", "sigla"))
    nom = _pick(("nombreucg", "nombre_ucg", "nombre", "unidad", "formacion", "crono", "nom_ucg"))
    desc = _pick(("descripcion", "descrip", "litologia", "lito", "composicion", "roca"))
    edad = _pick(("edad", "era", "periodo", "epoca", "cronoestrat", "tiempo"))

    if not sim and nom:
        sim = nom[:12].strip()
    if not nom:
        nom = desc[:64] if desc else (sim or "Unidad SGC")
    if not desc:
        desc = nom
    if not sim:
        sim = "SGC"
    return sim, nom, desc, edad or "No especificada"


def _rings_arcgis_a_polygon(geom_json: Dict[str, Any]) -> Optional[Any]:
    from shapely.geometry import Polygon, MultiPolygon
    from shapely.validation import make_valid

    rings = geom_json.get("rings")
    if not rings:
        return None
    polys = []
    # Clasificar anillos por área con signo (en ArcGIS rings horarios = exterior, antihorarios = hueco)
    ext_rings = []
    hole_rings = []
    for r in rings:
        if not r or len(r) < 4:
            continue
        pts = [(float(p[0]), float(p[1])) for p in r]
        # Shoelace signed area
        area2 = 0.0
        for i in range(len(pts) - 1):
            area2 += (pts[i][0] * pts[i + 1][1] - pts[i + 1][0] * pts[i][1])
        if area2 <= 0:
            ext_rings.append(pts)
        else:
            hole_rings.append(pts)
    if not ext_rings and hole_rings:
        ext_rings, hole_rings = hole_rings, []

    for ext in ext_rings:
        try:
            p = Polygon(ext)
            if not p.is_valid:
                p = make_valid(p)
            if not p.is_empty:
                polys.append(p)
        except Exception:
            continue
    if not polys:
        return None
    geom_u = polys[0] if len(polys) == 1 else MultiPolygon([p for p in polys if p.geom_type == "Polygon"])
    if hole_rings:
        for h in hole_rings:
            try:
                hp = Polygon(h)
                if hp.is_valid and not hp.is_empty:
                    geom_u = geom_u.difference(hp)
            except Exception:
                continue
    return geom_u if (geom_u is not None and not geom_u.is_empty) else None


def normalizar_geodataframe_geologia(
    gdf_raw: Any,
    gdf_zona: Optional[Any] = None,
) -> Any:
    """Normaliza columnas litológicas, recorta al territorio y calcula área (ha y %) y colores."""
    import geopandas as gpd

    if gdf_raw is None or gdf_raw.empty:
        return gpd.GeoDataFrame(columns=["simbolo", "unidad_lito", "descripcion", "edad", "grupo_roca", "etiqueta", "color_hex", "area_ha", "pct_area", "geometry"], crs="EPSG:4326")

    g = gdf_raw.copy()
    if g.crs is None:
        g = g.set_crs(epsg=4326, allow_override=True)
    elif g.crs.to_epsg() != 4326:
        g = g.to_crs(epsg=4326)

    if gdf_zona is not None and not gdf_zona.empty:
        gz = gdf_zona.to_crs(epsg=4326) if (gdf_zona.crs and gdf_zona.crs.to_epsg() != 4326) else gdf_zona.set_crs(epsg=4326, allow_override=True)
        try:
            g = gpd.clip(g, gz[["geometry"]])
        except Exception:
            try:
                g["geometry"] = g.geometry.buffer(0)
                g = gpd.clip(g, gz[["geometry"]])
            except Exception:
                pass

    if g.empty:
        return g

    # Extraer atributos normalizados
    if not {"simbolo", "unidad_lito", "descripcion", "edad", "grupo_roca"}.issubset(set(g.columns)):
        sims, noms, descs, edades, grps = [], [], [], [], []
        for _, row in g.iterrows():
            props = {k: row[k] for k in g.columns if k != "geometry"}
            sim, nom, desc, edad = _extraer_campos_sgc(props)
            grp = _clasificar_grupo_roca(sim, f"{nom} {desc}", edad)
            sims.append(sim)
            noms.append(nom)
            descs.append(desc)
            edades.append(edad)
            grps.append(grp)
        g["simbolo"] = sims
        g["unidad_lito"] = noms
        g["descripcion"] = descs
        g["edad"] = edades
        g["grupo_roca"] = grps

    g["etiqueta"] = g.apply(
        lambda r: f"{r['simbolo']} · {str(r['unidad_lito'])[:44]}" if str(r["simbolo"]) not in str(r["unidad_lito"])[:14] else str(r["unidad_lito"])[:54],
        axis=1,
    )

    # Disolver por etiqueta para que cada unidad tenga un registro limpio con su área real en ha
    g_m = g.to_crs(epsg=3116)
    g["area_ha_raw"] = g_m.geometry.area / 10000.0
    g = g[g["area_ha_raw"] > 0.05].copy()
    if g.empty:
        return g

    g_diss = g.dissolve(
        by="etiqueta",
        aggfunc={
            "simbolo": "first",
            "unidad_lito": "first",
            "descripcion": "first",
            "edad": "first",
            "grupo_roca": "first",
            "area_ha_raw": "sum",
        },
    ).reset_index()
    g_diss = g_diss.rename(columns={"area_ha_raw": "area_ha"})
    tot_ha = max(1e-6, float(g_diss["area_ha"].sum()))
    g_diss["area_ha"] = g_diss["area_ha"].round(1)
    g_diss["pct_area"] = (g_diss["area_ha"] / tot_ha * 100.0).round(2)
    g_diss = g_diss.sort_values("area_ha", ascending=False).reset_index(drop=True)

    color_map = _asignar_colores_unidades(list(zip(g_diss["etiqueta"], g_diss["grupo_roca"])))
    g_diss["color_hex"] = g_diss["etiqueta"].map(color_map)
    return g_diss.set_crs(epsg=4326, allow_override=True)


def _consultar_sgc_rest_directo(
    bbox_4326: Tuple[float, float, float, float],
    servicio: str = "sgc_antioquia_ucg",
    timeout_s: int = 28,
) -> Tuple[Any, str]:
    """Descarga polígonos geológicos del SGC ArcGIS REST acotados al bbox con paginación."""
    import geopandas as gpd
    import requests

    cfg = SGC_REST_ENDPOINTS.get(servicio) or SGC_REST_ENDPOINTS["sgc_mgc_2023"]
    url = cfg["url"]
    minx, miny, maxx, maxy = bbox_4326
    geom_filter = json.dumps({
        "xmin": minx, "ymin": miny, "xmax": maxx, "ymax": maxy,
        "spatialReference": {"wkid": 4326},
    })

    # Primero solicitar GeoJSON nativo (más rápido) y, si no lo soporta, JSON Esri
    for fmt in ("geojson", "json"):
        try:
            params = {
                "where": "1=1",
                "geometry": geom_filter,
                "geometryType": "esriGeometryEnvelope",
                "inSR": "4326",
                "spatialRel": "esriSpatialRelIntersects",
                "outFields": "*",
                "returnGeometry": "true",
                "outSR": "4326",
                "resultRecordCount": "500",
                "f": fmt,
            }
            resp = requests.get(url, params=params, timeout=timeout_s)
            resp.raise_for_status()
            data = resp.json()
            if "error" in data:
                continue

            if fmt == "geojson" and data.get("features"):
                gdf = gpd.GeoDataFrame.from_features(data["features"], crs="EPSG:4326")
                if not gdf.empty:
                    return gdf, cfg["nombre"]

            if fmt == "json" and data.get("features"):
                recs, geoms = [], []
                for feat in data["features"]:
                    gm = _rings_arcgis_a_polygon(feat.get("geometry") or {})
                    if gm is not None:
                        recs.append(feat.get("attributes") or {})
                        geoms.append(gm)
                if geoms:
                    gdf = gpd.GeoDataFrame(recs, geometry=geoms, crs="EPSG:4326")
                    return gdf, cfg["nombre"]
        except Exception:
            continue

    return gpd.GeoDataFrame(geometry=[], crs="EPSG:4326"), f"{cfg['nombre']} (sin respuesta)"


def cargar_geologia_sgc_territorio(
    gdf_zona: Any,
    nombre_zona: str,
    servicio: str = "sgc_antioquia_ucg",
    usar_cache_ssd: bool = True,
) -> Tuple[Any, str]:
    """
    Carga y recorta las unidades geológicas oficiales del SGC para el territorio activo,
    usando caché SSD local (`.cache_aleph_poligonos/_geo_sgc_v5/`) y respaldo automático
    entre `sgc_antioquia_ucg` (1:100K), `sgc_mgc_2023` (1:500K) y `sgc_mgc_2020`.
    """
    import geopandas as gpd

    if gdf_zona is None or gdf_zona.empty:
        return gpd.GeoDataFrame(geometry=[], crs="EPSG:4326"), "Sin polígono territorial"

    gz = gdf_zona.to_crs(epsg=4326) if (gdf_zona.crs and gdf_zona.crs.to_epsg() != 4326) else gdf_zona.set_crs(epsg=4326, allow_override=True)
    b = tuple(round(float(x), 4) for x in gz.total_bounds)
    key_hash = hashlib.md5(f"{servicio}|{b}".encode("utf-8")).hexdigest()[:12]
    slug = re.sub(r"[^a-z0-9_]", "_", _norm_txt(nombre_zona))[:28] or "zona"

    os.makedirs(CACHE_DIR_GEO, exist_ok=True)
    cache_path = os.path.join(CACHE_DIR_GEO, f"geo_{slug}_{servicio}_{key_hash}.geojson")
    meta_path = cache_path + ".meta.json"

    if usar_cache_ssd and os.path.isfile(cache_path) and os.path.getsize(cache_path) > 64:
        try:
            g_cached = gpd.read_file(cache_path).set_crs(epsg=4326, allow_override=True)
            fuente_txt = SGC_REST_ENDPOINTS.get(servicio, {}).get("nombre", servicio) + " (caché SSD)"
            if os.path.isfile(meta_path):
                fuente_txt = json.load(open(meta_path, "r", encoding="utf-8")).get("fuente", fuente_txt) + " (caché SSD)"
            if not g_cached.empty:
                return g_cached, fuente_txt
        except Exception:
            pass

    # Orden de consulta: servicio elegido + respaldos SGC
    orden = [servicio] + [k for k in ("sgc_antioquia_ucg", "sgc_mgc_2023", "sgc_mgc_2020") if k != servicio]
    gdf_ok = gpd.GeoDataFrame(geometry=[], crs="EPSG:4326")
    fuente_ok = "SGC no disponible"

    for srv in orden:
        g_raw, f_nom = _consultar_sgc_rest_directo(b, servicio=srv)
        if g_raw is not None and not g_raw.empty:
            g_norm = normalizar_geodataframe_geologia(g_raw, gz)
            if not g_norm.empty:
                gdf_ok, fuente_ok = g_norm, f_nom
                break

    if usar_cache_ssd and not gdf_ok.empty:
        try:
            gdf_ok.to_file(cache_path, driver="GeoJSON")
            with open(meta_path, "w", encoding="utf-8") as fm:
                json.dump({"fuente": fuente_ok, "territorio": nombre_zona, "fecha": datetime.now().isoformat()}, fm)
        except Exception:
            pass

    return gdf_ok, fuente_ok


def cargar_zonas_hidrogeologicas_postgis(gdf_zona: Any, engine: Optional[Any] = None) -> Any:
    """Consulta `public.zonas_hidrogeologicas` en PostGIS recortada al bbox del territorio."""
    import geopandas as gpd

    if gdf_zona is None or gdf_zona.empty:
        return gpd.GeoDataFrame(geometry=[], crs="EPSG:4326")
    try:
        from sqlalchemy import text
        if engine is None:
            from modules.db_manager import get_engine
            engine = get_engine()
        if engine is None:
            return gpd.GeoDataFrame(geometry=[], crs="EPSG:4326")

        gz = gdf_zona.to_crs(epsg=4326) if (gdf_zona.crs and gdf_zona.crs.to_epsg() != 4326) else gdf_zona.set_crs(epsg=4326, allow_override=True)
        minx, miny, maxx, maxy = [float(x) for x in gz.total_bounds]

        with engine.begin() as conn:
            conn.execute(text("SET LOCAL statement_timeout = '5000'"))
            cols = conn.execute(text(
                "SELECT column_name, udt_name FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name = 'zonas_hidrogeologicas'"
            )).fetchall()
            if not cols:
                return gpd.GeoDataFrame(geometry=[], crs="EPSG:4326")
            gcol = next((c for c, u in cols if str(u).lower() == "geometry" or c.lower() in ("geom", "geometry")), None)
            if not gcol:
                return gpd.GeoDataFrame(geometry=[], crs="EPSG:4326")
            attrs = [c for c, _ in cols if c != gcol][:10]
            srid = conn.execute(text(f'SELECT ST_SRID("{gcol}") FROM public.zonas_hidrogeologicas WHERE "{gcol}" IS NOT NULL LIMIT 1')).scalar() or 4326
            env = f"ST_MakeEnvelope({minx}, {miny}, {maxx}, {maxy}, 4326)"
            if int(srid) not in (0, 4326):
                env = f"ST_Transform({env}, {int(srid)})"
            g_out = f'ST_Transform("{gcol}", 4326)' if int(srid) not in (0, 4326) else f'ST_SetSRID("{gcol}", 4326)'
            sel = ", ".join(f'"{c}"' for c in attrs)
            sel_all = f'{sel}, {g_out} AS geometry' if sel else f'{g_out} AS geometry'
            q = text(f'SELECT {sel_all} FROM public.zonas_hidrogeologicas WHERE "{gcol}" && {env} AND ST_Intersects("{gcol}", {env}) LIMIT 100')
            g_h = gpd.read_postgis(q, conn, geom_col="geometry")
            if g_h is not None and not g_h.empty:
                g_h = g_h.set_crs(epsg=4326, allow_override=True)
                try:
                    g_h = gpd.clip(g_h, gz[["geometry"]])
                except Exception:
                    pass
                return g_h
    except Exception:
        pass
    return gpd.GeoDataFrame(geometry=[], crs="EPSG:4326")


# ==============================================================================
# 2. DRAPEADO GEOLÓGICO EN 3D (VECTORIAL RASTERIZADO + RESPALDO WMS GETMAP)
# ==============================================================================
def rasterizar_geologia_en_dem(
    gdf_geo: Any,
    out_shape: Tuple[int, int],
    transform: Any,
    crs_dem: Any = "EPSG:4326",
) -> Dict[str, Any]:
    """
    Rasteriza las unidades geológicas de `gdf_geo` sobre la grilla `(H, W)` del DEM.
    Devuelve:
      - `idx_grid`: matriz int16 (`0..N-1`, `-1` fuera de unidad)
      - `colorscale`: colorscale discreta lista para `go.Surface` / `go.Heatmap`
      - `hover_text`: matriz de strings con Símbolo, Unidad, Grupo y Edad por píxel
      - `unidades`: lista de dicts de leyenda
    """
    from rasterio import features

    if gdf_geo is None or gdf_geo.empty or transform is None:
        return {"ok": False}

    h, w = int(out_shape[0]), int(out_shape[1])
    g = gdf_geo.copy()
    try:
        crs_s = str(crs_dem or "EPSG:4326")
        if "longlat" not in crs_s.lower() and "4326" not in crs_s:
            g = g.to_crs(crs_dem)
    except Exception:
        pass

    g = g.reset_index(drop=True)
    n_u = len(g)
    shapes = [(geom, idx + 1) for idx, geom in enumerate(g.geometry) if geom is not None and not geom.is_empty]
    if not shapes:
        return {"ok": False}

    burned = features.rasterize(
        shapes=shapes,
        out_shape=(h, w),
        transform=transform,
        fill=0,
        dtype=np.int16,
        all_touched=True,
    )
    idx_grid = burned - 1  # -1 = sin unidad, 0..n_u-1 = unidad

    # Colorscale discreta Plotly [0..n_u-1]
    colorscale: List[List[Any]] = []
    unidades_meta: List[Dict[str, Any]] = []
    hover_lookup = ["Sin unidad SGC"]
    for i, row in g.iterrows():
        col_h = str(row.get("color_hex") or "#94a3b8")
        if n_u == 1:
            colorscale = [[0.0, col_h], [1.0, col_h]]
        else:
            t0 = 0.0 if i == 0 else round(i / float(n_u), 6)
            t1 = 1.0 if i == (n_u - 1) else round((i + 1) / float(n_u) - 1e-6, 6)
            colorscale.append([t0, col_h])
            colorscale.append([t1, col_h])
        sim = str(row.get("simbolo") or "SGC")
        uni = str(row.get("unidad_lito") or "")
        grp = str(row.get("grupo_roca") or "")
        edad = str(row.get("edad") or "")
        unidades_meta.append({
            "id": int(i),
            "simbolo": sim,
            "etiqueta": str(row.get("etiqueta") or sim),
            "unidad_lito": uni,
            "descripcion": str(row.get("descripcion") or uni),
            "grupo_roca": grp,
            "edad": edad,
            "color_hex": col_h,
            "area_ha": float(row.get("area_ha", 0.0)),
            "pct_area": float(row.get("pct_area", 0.0)),
        })
        hover_lookup.append(f"{sim} · {uni[:42]}<br>Grupo: {grp} | Edad: {edad}")

    arr_lookup = np.array(hover_lookup, dtype=object)
    hover_grid = arr_lookup[np.clip(burned, 0, n_u)]

    return {
        "ok": True,
        "idx_grid": idx_grid,
        "surfacecolor": np.where(idx_grid >= 0, idx_grid.astype(np.float32), np.nan),
        "colorscale": colorscale,
        "cmin": -0.5,
        "cmax": float(max(0.5, n_u - 0.5)),
        "hover_grid": hover_grid,
        "unidades": unidades_meta,
    }


def obtener_textura_wms_sgc_para_3d(
    bbox_4326: Tuple[float, float, float, float],
    out_shape: Tuple[int, int],
    tipo: str = "mov_masa",
    n_colores: int = 24,
) -> Dict[str, Any]:
    """
    Descarga y cachea en SSD un PNG georreferenciado del SGC para drapeado 3D:
      1) Prioriza el endpoint nativo ArcGIS REST `MapServer/export` (respeta exactamente
         la simbología oficial de capas SGC, ej. `layers=show:3` en Amenaza Mov. Masa 100K).
      2) Respaldo automático vía WMS `GetMap` 1.1.1.
      3) Verifica diversidad cromática real (`>= 2` colores distintos no transparentes)
         para evitar drapeados monocromos planos.
    """
    import requests
    from PIL import Image

    os.makedirs(CACHE_DIR_GEO, exist_ok=True)
    h, w = int(out_shape[0]), int(out_shape[1])
    minx, miny, maxx, maxy = [float(v) for v in bbox_4326]
    kh = hashlib.md5(
        f"wms3d_v2|{tipo}|{round(minx,4)}|{round(miny,4)}|{round(maxx,4)}|{round(maxy,4)}|{w}x{h}".encode("utf-8")
    ).hexdigest()[:12]
    png_path = os.path.join(CACHE_DIR_GEO, f"wms3d_v2_{tipo}_{kh}.png")

    img = None
    if os.path.isfile(png_path) and os.path.getsize(png_path) > 300:
        try:
            img = Image.open(png_path).convert("RGBA")
        except Exception:
            img = None

    req_w = max(96, min(640, w))
    req_h = max(96, min(640, h))

    if img is None:
        # 1) Intento principal: ArcGIS REST MapServer/export (simbología oficial intacta)
        if tipo == "mov_masa":
            export_url = (
                "https://srvags.sgc.gov.co/arcgis/rest/services/"
                "Mapa_Nacional_Amenaza_Mov_Masa_100K/"
                "Mapa_Nacional_Amenaza_Movimientos_Masa_100K/MapServer/export"
            )
            export_layers = "show:3"
            wms_url = SGC_WMS_MOV_MASA_100K
            wms_layers_fb = "3"
        else:
            export_url = (
                "https://srvags.sgc.gov.co/arcgis/rest/services/"
                "Mapa_Geologico_Colombia/"
                "Mapa_Geologico_Colombia_V2023/MapServer/export"
            )
            export_layers = "show:733"
            wms_url = SGC_WMS_MGC_2023
            wms_layers_fb = "0"

        try:
            r_exp = requests.get(
                export_url,
                params={
                    "bbox": f"{minx},{miny},{maxx},{maxy}",
                    "bboxSR": "4326",
                    "imageSR": "4326",
                    "size": f"{req_w},{req_h}",
                    "layers": export_layers,
                    "format": "png32",
                    "transparent": "true",
                    "dpi": "96",
                    "f": "image",
                },
                timeout=22,
            )
            if r_exp.status_code == 200 and r_exp.content[:4] == b"\x89PNG":
                img_cand = Image.open(io.BytesIO(r_exp.content)).convert("RGBA")
                rgba_c = np.asarray(img_cand)
                if int(np.count_nonzero(rgba_c[:, :, 3] > 20)) > 20:
                    with open(png_path, "wb") as fp:
                        fp.write(r_exp.content)
                    img = img_cand
        except Exception:
            img = None

        # 2) Respaldo WMS GetMap si export no respondió o vino vacío
        if img is None:
            layers = wms_layers_fb
            try:
                from modules.fractal_wms_legend import resolver_capas_wms_capabilities
                kw = ["amenaza", "departamento", "municipio", "mov"] if tipo == "mov_masa" else ["crono", "unidad", "geolog"]
                l_res, _ = resolver_capas_wms_capabilities(wms_url, prefer_keywords=kw, fallback_layers=wms_layers_fb)
                layers = l_res or wms_layers_fb
            except Exception:
                pass
            try:
                r = requests.get(
                    wms_url,
                    params={
                        "service": "WMS",
                        "request": "GetMap",
                        "version": "1.1.1",
                        "layers": layers,
                        "styles": "",
                        "format": "image/png",
                        "transparent": "true",
                        "srs": "EPSG:4326",
                        "bbox": f"{minx},{miny},{maxx},{maxy}",
                        "width": str(req_w),
                        "height": str(req_h),
                    },
                    timeout=22,
                )
                if r.status_code == 200 and r.content[:4] == b"\x89PNG":
                    with open(png_path, "wb") as fp:
                        fp.write(r.content)
                    img = Image.open(io.BytesIO(r.content)).convert("RGBA")
            except Exception:
                return {"ok": False, "motivo": "Sin respuesta SGC"}

    if img is None:
        return {"ok": False, "motivo": "Imagen nula"}

    img_res = img.resize((w, h), resample=Image.NEAREST)
    rgba = np.asarray(img_res)
    alpha_mask = rgba[:, :, 3] > 20
    if int(np.count_nonzero(alpha_mask)) < 20:
        return {"ok": False, "motivo": "Capa transparente en esta zona"}

    # Cuantizar solo píxeles visibles para evitar que el negro transparente domine la paleta
    rgb = rgba[:, :, :3].copy()
    rgb_vis = rgb[alpha_mask]
    # Agrupar colores aproximados (paso de 8 en cada canal) para detectar diversidad cromática real
    q_vis = (rgb_vis // 8) * 8
    uniq_colors, inv_idx = np.unique(q_vis, axis=0, return_inverse=True)
    if len(uniq_colors) < 2:
        return {"ok": False, "motivo": "Capa SGC monocroma en este encuadre"}

    if len(uniq_colors) > max(8, int(n_colores)):
        # Si hay muchos colores (anti-aliasing), usar FASTOCTREE sobre los píxeles visibles
        flat_img = Image.fromarray(rgb_vis.reshape(1, -1, 3), mode="RGB").quantize(
            colors=max(6, min(32, int(n_colores))), method=Image.FASTOCTREE
        )
        pal_raw = flat_img.getpalette() or []
        idx_vis = np.asarray(flat_img, dtype=np.int32).ravel()
        n_c = int(np.max(idx_vis)) + 1
        col_list = [
            f"#{pal_raw[3*i]:02x}{pal_raw[3*i+1]:02x}{pal_raw[3*i+2]:02x}"
            for i in range(n_c)
            if 3 * i + 2 < len(pal_raw)
        ]
    else:
        idx_vis = inv_idx.astype(np.int32)
        n_c = len(uniq_colors)
        col_list = [f"#{int(c[0]):02x}{int(c[1]):02x}{int(c[2]):02x}" for c in uniq_colors]

    idx_arr = np.full((h, w), np.nan, dtype=np.float32)
    idx_arr[alpha_mask] = idx_vis.astype(np.float32)

    colorscale = []
    for i, hx in enumerate(col_list):
        if len(col_list) == 1:
            colorscale = [[0.0, hx], [1.0, hx]]
        else:
            t0 = 0.0 if i == 0 else round(i / float(len(col_list)), 6)
            t1 = 1.0 if i == (len(col_list) - 1) else round((i + 1) / float(len(col_list)) - 1e-6, 6)
            colorscale.append([t0, hx])
            colorscale.append([t1, hx])

    return {
        "ok": True,
        "surfacecolor": idx_arr,
        "colorscale": colorscale,
        "cmin": -0.5,
        "cmax": float(max(0.5, len(col_list) - 0.5)),
        "n_colores": len(col_list),
    }



# ==============================================================================
# 2B. AMENAZA OFICIAL MOVIMIENTOS EN MASA 100K SGC (VECTORIAL REST LAYER 3)
# ==============================================================================
SGC_MM100K_REST_URLS: Tuple[str, ...] = (
    "https://srvags.sgc.gov.co/arcgis/rest/services/Mapa_Nacional_Amenaza_Mov_Masa_100K/"
    "Mapa_Nacional_Amenaza_Movimientos_Masa_100K/MapServer/3/query",
    "https://srvags.sgc.gov.co/arcgis/rest/services/Mapa_Nacional_Amenaza_Mov_Masa_100K/"
    "Mapa_Nacional_Amenaza_Movimientos_Masa_100K/FeatureServer/3/query",
)

CLASES_AMENAZA_MM_SGC: List[Tuple[int, str, str]] = [
    (5, "Muy Alta", "#b91c1c"),
    (4, "Alta", "#f97316"),
    (3, "Media", "#facc15"),
    (2, "Baja", "#84cc16"),
    (1, "Muy Baja", "#15803d"),
]








def _normalizar_categoria_mm_sgc(val: Any) -> Tuple[int, str, str]:
    """Normaliza el campo `CATEGORIA` (texto o sigla: MB/B/M/A/MA) de SGC 100K."""
    t = _norm_txt(val)
    if "muy alta" in t or t in ("5", "ma"):
        return 5, "Muy Alta", "#b91c1c"
    if "alta" in t or t in ("4", "a"):
        return 4, "Alta", "#f97316"
    if "media" in t or "moderad" in t or t in ("3", "m"):
        return 3, "Media", "#facc15"
    if "muy baja" in t or t in ("1", "mb"):
        return 1, "Muy Baja", "#15803d"
    if "baja" in t or t in ("2", "b"):
        return 2, "Baja", "#84cc16"
    if any(k in t for k in ("cuerpo", "agua", "urbano", "sin", "n/a")):
        return 0, "Sin amenaza / Urbano / Agua", "#94a3b8"
    return 3, str(val or "Media").strip()[:28] or "Media", "#facc15"


def _col_ci(df: Any, *candidates: str) -> Optional[str]:
    low_map = {str(c).lower(): c for c in df.columns if str(c).lower() != "geometry"}
    for cand in candidates:
        cl = cand.lower()
        if cl in low_map:
            return low_map[cl]
    for cand in candidates:
        cl = cand.lower()
        for k, orig in low_map.items():
            if cl in k:
                return orig
    return None


def _extraer_distribucion_oficial_sgc_mm(gdf_mm: Any) -> Dict[str, float]:
    """
    Calcula los porcentajes oficiales ponderados por área (`pct_baja`, `pct_media`,
    `pct_alta`, `pct_muy_alta`) desde `SUM_BAJA`, `SUM_MEDIA`, `SUM_ALTA`, `SUM_MUY_AL`
    del Layer 3 del SGC 100K (`Amenaza_Departamento_Municipios`).
    """
    out = {"pct_baja": 0.0, "pct_media": 0.0, "pct_alta": 0.0, "pct_muy_alta": 0.0, "tiene_sum_oficial": False}
    if gdf_mm is None or gdf_mm.empty:
        return out
    c_b = _col_ci(gdf_mm, "sum_baja")
    c_m = _col_ci(gdf_mm, "sum_media")
    c_a = _col_ci(gdf_mm, "sum_alta")
    c_ma = _col_ci(gdf_mm, "sum_muy_al", "sum_muy_alta")
    if not any((c_b, c_m, c_a, c_ma)):
        return out

    w = pd.to_numeric(gdf_mm.get("area_ha", pd.Series(1.0, index=gdf_mm.index)), errors="coerce").fillna(1.0).clip(lower=0.01)
    w_sum = float(w.sum())
    if w_sum <= 0:
        return out

    def _wavg(col: Optional[str]) -> float:
        if not col:
            return 0.0
        v = pd.to_numeric(gdf_mm[col], errors="coerce").fillna(0.0).clip(lower=0.0)
        return float((v * w).sum() / w_sum)

    pb, pm, pa, pma = _wavg(c_b), _wavg(c_m), _wavg(c_a), _wavg(c_ma)
    tot = pb + pm + pa + pma
    if tot <= 0.01:
        return out
    scale = 100.0 / tot
    return {
        "pct_baja": round(pb * scale, 2),
        "pct_media": round(pm * scale, 2),
        "pct_alta": round(pa * scale, 2),
        "pct_muy_alta": round(pma * scale, 2),
        "tiene_sum_oficial": True,
    }


def normalizar_geodataframe_amenaza_mm(gdf_raw: Any, gdf_zona: Optional[Any] = None) -> Any:
    """
    Normaliza polígonos de Amenaza Mov. Masa SGC 100K preservando los atributos
    oficiales `MUNICIPIO`, `SUM_BAJA`, `SUM_MEDIA`, `SUM_ALTA`, `SUM_MUY_AL` cuando existen.
    """
    import geopandas as gpd

    cols_empty = [
        "orden_mm", "categoria_mm", "color_hex", "area_ha", "pct_area",
        "municipio", "sum_baja", "sum_media", "sum_alta", "sum_muy_al", "geometry",
    ]
    if gdf_raw is None or gdf_raw.empty:
        return gpd.GeoDataFrame(columns=cols_empty, crs="EPSG:4326")

    g = gdf_raw.copy()
    if g.crs is None:
        g = g.set_crs(epsg=4326, allow_override=True)
    elif g.crs.to_epsg() != 4326:
        g = g.to_crs(epsg=4326)

    if gdf_zona is not None and not gdf_zona.empty:
        gz = gdf_zona.to_crs(epsg=4326) if (gdf_zona.crs and gdf_zona.crs.to_epsg() != 4326) else gdf_zona.set_crs(epsg=4326, allow_override=True)
        try:
            g = gpd.clip(g, gz[["geometry"]])
        except Exception:
            try:
                g["geometry"] = g.geometry.buffer(0)
                g = gpd.clip(g, gz[["geometry"]])
            except Exception:
                pass
    if g.empty:
        return gpd.GeoDataFrame(columns=cols_empty, crs="EPSG:4326")

    col_cat = _col_ci(g, "categoria", "catame", "amenaza", "nivel", "grado", "clase", "descrip")
    col_mun = _col_ci(g, "municipio", "nomb_mpio", "mpio")
    c_b = _col_ci(g, "sum_baja")
    c_m = _col_ci(g, "sum_media")
    c_a = _col_ci(g, "sum_alta")
    c_ma = _col_ci(g, "sum_muy_al", "sum_muy_alta")

    tiene_sum = any((c_b, c_m, c_a, c_ma))

    ords, cats, cols_h = [], [], []
    for _, row in g.iterrows():
        ov, cv, hv = _normalizar_categoria_mm_sgc(row[col_cat] if col_cat else "Media")
        ords.append(ov)
        cats.append(cv)
        cols_h.append(hv)
    g["orden_mm"] = ords
    g["categoria_mm"] = cats
    g["color_hex"] = cols_h
    g["municipio"] = g[col_mun].astype(str) if col_mun else ""
    g["sum_baja"] = pd.to_numeric(g[c_b], errors="coerce").fillna(0.0) if c_b else 0.0
    g["sum_media"] = pd.to_numeric(g[c_m], errors="coerce").fillna(0.0) if c_m else 0.0
    g["sum_alta"] = pd.to_numeric(g[c_a], errors="coerce").fillna(0.0) if c_a else 0.0
    g["sum_muy_al"] = pd.to_numeric(g[c_ma], errors="coerce").fillna(0.0) if c_ma else 0.0

    g_m = g.to_crs(epsg=3116)
    g["area_ha_raw"] = g_m.geometry.area / 10000.0
    g = g[g["area_ha_raw"] > 0.05].copy()
    if g.empty:
        return gpd.GeoDataFrame(columns=cols_empty, crs="EPSG:4326")

    if tiene_sum:
        # Preservar filas por municipio para ponderar correctamente cuencas multi-municipales
        tot_ha = max(1e-6, float(g["area_ha_raw"].sum()))
        g["area_ha"] = g["area_ha_raw"].round(1)
        g["pct_area"] = (g["area_ha_raw"] / tot_ha * 100.0).round(2)
        keep_cols = [
            "orden_mm", "categoria_mm", "color_hex", "area_ha", "pct_area",
            "municipio", "sum_baja", "sum_media", "sum_alta", "sum_muy_al", "geometry",
        ]
        return g[keep_cols].sort_values("area_ha", ascending=False).reset_index(drop=True).set_crs(epsg=4326, allow_override=True)

    g_diss = g.dissolve(
        by="categoria_mm",
        aggfunc={"orden_mm": "first", "color_hex": "first", "area_ha_raw": "sum"},
    ).reset_index()
    g_diss = g_diss.rename(columns={"area_ha_raw": "area_ha"})
    tot_ha = max(1e-6, float(g_diss["area_ha"].sum()))
    g_diss["area_ha"] = g_diss["area_ha"].round(1)
    g_diss["pct_area"] = (g_diss["area_ha"] / tot_ha * 100.0).round(2)
    g_diss["municipio"] = ""
    g_diss["sum_baja"] = 0.0
    g_diss["sum_media"] = 0.0
    g_diss["sum_alta"] = 0.0
    g_diss["sum_muy_al"] = 0.0
    return g_diss.sort_values("orden_mm", ascending=False).reset_index(drop=True).set_crs(epsg=4326, allow_override=True)


def cargar_amenaza_mov_masa_sgc_100k(
    gdf_zona: Any,
    nombre_zona: str,
    usar_cache_ssd: bool = True,
) -> Tuple[Any, str]:
    """
    Descarga registros oficiales SGC 100K (`Layer 3: Amenaza_Departamento_Municipios`)
    con `SUM_BAJA`, `SUM_MEDIA`, `SUM_ALTA`, `SUM_MUY_AL` (caché SSD `mm100k_v2_*.geojson`).
    """
    import geopandas as gpd
    import requests

    if gdf_zona is None or gdf_zona.empty:
        return gpd.GeoDataFrame(geometry=[], crs="EPSG:4326"), "Sin polígono territorial"

    gz = gdf_zona.to_crs(epsg=4326) if (gdf_zona.crs and gdf_zona.crs.to_epsg() != 4326) else gdf_zona.set_crs(epsg=4326, allow_override=True)
    b = tuple(round(float(x), 4) for x in gz.total_bounds)
    key_hash = hashlib.md5(f"mm100k_v2|{b}".encode("utf-8")).hexdigest()[:12]
    slug = re.sub(r"[^a-z0-9_]", "_", _norm_txt(nombre_zona))[:28] or "zona"

    os.makedirs(CACHE_DIR_GEO, exist_ok=True)
    cache_path = os.path.join(CACHE_DIR_GEO, f"mm100k_v2_{slug}_{key_hash}.geojson")
    if usar_cache_ssd and os.path.isfile(cache_path) and os.path.getsize(cache_path) > 64:
        try:
            g_c = gpd.read_file(cache_path).set_crs(epsg=4326, allow_override=True)
            if not g_c.empty and "sum_alta" in g_c.columns:
                return g_c, "SGC 100K Layer 3 (caché SSD)"
        except Exception:
            pass

    minx, miny, maxx, maxy = b
    geom_filter = json.dumps({
        "xmin": minx, "ymin": miny, "xmax": maxx, "ymax": maxy,
        "spatialReference": {"wkid": 4326},
    })

    for url in SGC_MM100K_REST_URLS:
        for fmt in ("geojson", "json"):
            try:
                params = {
                    "where": "1=1",
                    "geometry": geom_filter,
                    "geometryType": "esriGeometryEnvelope",
                    "inSR": "4326",
                    "spatialRel": "esriSpatialRelIntersects",
                    "outFields": "*",
                    "returnGeometry": "true",
                    "outSR": "4326",
                    "resultRecordCount": "500",
                    "f": fmt,
                }
                resp = requests.get(url, params=params, timeout=16)
                resp.raise_for_status()
                data = resp.json()
                if "error" in data or not data.get("features"):
                    continue
                if fmt == "geojson":
                    g_raw = gpd.GeoDataFrame.from_features(data["features"], crs="EPSG:4326")
                else:
                    recs, geoms = [], []
                    for feat in data["features"]:
                        gm = _rings_arcgis_a_polygon(feat.get("geometry") or {})
                        if gm is not None:
                            recs.append(feat.get("attributes") or {})
                            geoms.append(gm)
                    g_raw = gpd.GeoDataFrame(recs, geometry=geoms, crs="EPSG:4326") if geoms else gpd.GeoDataFrame(geometry=[], crs="EPSG:4326")
                if g_raw is not None and not g_raw.empty:
                    g_norm = normalizar_geodataframe_amenaza_mm(g_raw, gz)
                    if not g_norm.empty:
                        if usar_cache_ssd:
                            try:
                                g_norm.to_file(cache_path, driver="GeoJSON")
                            except Exception:
                                pass
                        return g_norm, "SGC 100K Layer 3 (Oficial REST)"
            except Exception:
                continue

    return gpd.GeoDataFrame(geometry=[], crs="EPSG:4326"), "SGC 100K (sin respuesta)"


def generar_grilla_amenaza_mm_calibrada(
    arr_elevacion: np.ndarray,
    meta: Optional[Dict[str, Any]],
    transform: Any = None,
    gdf_mm: Optional[Any] = None,
    gdf_geo: Optional[Any] = None,
) -> Dict[str, Any]:
    """
    Construye un ráster de 4 categorías de amenaza por movimientos en masa (`1=Baja`,
    `2=Media`, `3=Alta`, `4=Muy Alta`) combinando:
      - Pendiente topográfica real (°),
      - Rugosidad del terreno TRI (Riley), y
      - Factor litológico de susceptibilidad (depósitos coluvio-aluviales / saprolitos
        en laderas vs. roca masiva competente) cuando `gdf_geo` está disponible.

    Cuando existen porcentajes oficiales SGC 100K (`SUM_BAJA`, `SUM_MEDIA`, `SUM_ALTA`,
    `SUM_MUY_AL`), **calibra los umbrales por cuantiles** para que el área espacial
    de cada categoría coincida exactamente con la estadística oficial SGC del territorio.
    """
    from modules.geomorfologia_fractal_bridge import (
        _estimar_tamano_pixel_xy_m,
        calcular_pendiente_real_deg,
    )

    arr = np.asarray(arr_elevacion, dtype=np.float32)
    h, w = arr.shape
    valid = np.isfinite(arr) & (arr > -500.0) & (arr < 9000.0)
    n_val = int(np.count_nonzero(valid))
    if n_val < 20:
        return {"ok": False}

    slope_deg, dx_m, dy_m = calcular_pendiente_real_deg(arr, meta=meta)
    ha_px = (dx_m * dy_m) / 10000.0
    z_fill = np.where(valid, arr, float(np.nanmedian(arr[valid]))).astype(np.float64)

    # TRI (Riley et al., 1999)
    pad = np.pad(z_fill, 1, mode="edge")
    sum_sq = np.zeros_like(z_fill, dtype=np.float64)
    for dy_i in (-1, 0, 1):
        for dx_i in (-1, 0, 1):
            if dy_i == 0 and dx_i == 0:
                continue
            nb = pad[1 + dy_i : 1 + dy_i + h, 1 + dx_i : 1 + dx_i + w]
            diff = z_fill - nb
            sum_sq += diff * diff
    tri = np.sqrt(sum_sq / 8.0).astype(np.float32)

    # Normalización robusta P5–P95
    s_v = slope_deg[valid]
    t_v = tri[valid]
    s_p95 = max(8.0, float(np.nanpercentile(s_v, 95)))
    t_p95 = max(5.0, float(np.nanpercentile(t_v, 95)))
    s_n = np.clip(np.nan_to_num(slope_deg, nan=0.0) / s_p95, 0.0, 1.35)
    t_n = np.clip(np.nan_to_num(tri, nan=0.0) / t_p95, 0.0, 1.35)

    # Factor litológico sutil si está en sesión
    lito_fac = np.zeros((h, w), dtype=np.float32)
    tf_use = transform if transform is not None else ((meta or {}).get("transform"))
    if gdf_geo is not None and not gdf_geo.empty and tf_use is not None:
        try:
            rast = rasterizar_geologia_en_dem(gdf_geo, (h, w), tf_use, crs_dem=(meta or {}).get("crs", "EPSG:4326"))
            if rast.get("ok"):
                pesos_grp = {
                    "Metamórfica": 0.14,
                    "Ígnea Volcánica / Ultramáfica": 0.12,
                    "Sedimentaria": 0.10,
                    "Ígnea Plutónica": 0.06,
                    "Depósitos Cuaternarios": -0.06,
                    "Otra / Sin clasificar": 0.0,
                }
                lut = np.array([0.0] + [pesos_grp.get(str(u.get("grupo_roca")), 0.0) for u in rast["unidades"]], dtype=np.float32)
                lito_fac = lut[np.clip(rast["idx_grid"] + 1, 0, len(lut) - 1)]
        except Exception:
            pass

    score = np.where(valid, np.clip(0.62 * s_n + 0.30 * t_n + lito_fac, 0.0, 1.5), np.nan).astype(np.float32)
    sc_v = score[valid]

    dist_of = _extraer_distribucion_oficial_sgc_mm(gdf_mm)
    cls_grid = np.zeros((h, w), dtype=np.uint8)
    # Asignación exacta por rangos (evita colapsos por empates en pendientes homogéneas)
    order_idx = np.argsort(sc_v, kind="mergesort")
    cls_flat = np.ones(n_val, dtype=np.uint8)
    if dist_of.get("tiene_sum_oficial"):
        pb = dist_of["pct_baja"]
        pm = dist_of["pct_media"]
        pa = dist_of["pct_alta"]
        n_b = int(round(n_val * pb / 100.0))
        n_m = int(round(n_val * pm / 100.0))
        n_a = int(round(n_val * pa / 100.0))
        cls_flat[:n_b] = 1
        cls_flat[n_b : min(n_val, n_b + n_m)] = 2
        cls_flat[min(n_val, n_b + n_m) : min(n_val, n_b + n_m + n_a)] = 3
        if dist_of["pct_muy_alta"] > 0.05 and (n_b + n_m + n_a) < n_val:
            cls_flat[n_b + n_m + n_a :] = 4
        elif (n_b + n_m + n_a) < n_val:
            cls_flat[n_b + n_m + n_a :] = 3
        modo_txt = "Desagregación calibrada a % oficiales SGC 100K (Layer 3)"
    else:
        n_b = int(round(n_val * 0.25))
        n_m = int(round(n_val * 0.37))
        n_a = int(round(n_val * 0.28))
        cls_flat[:n_b] = 1
        cls_flat[n_b : n_b + n_m] = 2
        cls_flat[n_b + n_m : n_b + n_m + n_a] = 3
        cls_flat[n_b + n_m + n_a :] = 4
        modo_txt = "Susceptibilidad morfométrica (Pendiente + TRI)"

    cls_assigned = np.ones(n_val, dtype=np.uint8)
    cls_assigned[order_idx] = cls_flat
    cls_grid[valid] = cls_assigned

    meta_clases = [
        (1, "Baja", "#16a34a"),
        (2, "Media", "#facc15"),
        (3, "Alta", "#f97316"),
        (4, "Muy Alta", "#b91c1c"),
    ]
    filas_res = []
    colorscale = []
    hover_lookup = ["Fuera de zona"]
    n_act = 0
    remap = np.full((h, w), np.nan, dtype=np.float32)
    presentes = [(cid, nom, hx) for cid, nom, hx in meta_clases if int(np.count_nonzero(cls_grid == cid)) > 0]
    n_c = max(1, len(presentes))
    for i, (cid, nom, hx) in enumerate(presentes):
        m_c = cls_grid == cid
        cnt = int(np.count_nonzero(m_c))
        pct_r = round(cnt / float(n_val) * 100.0, 1)
        ha_r = round(cnt * ha_px, 1)
        remap[m_c] = float(i)
        if n_c == 1:
            colorscale = [[0.0, hx], [1.0, hx]]
        else:
            t0 = 0.0 if i == 0 else round(i / float(n_c), 6)
            t1 = 1.0 if i == (n_c - 1) else round((i + 1) / float(n_c) - 1e-6, 6)
            colorscale.append([t0, hx])
            colorscale.append([t1, hx])
        hover_lookup.append(f"Amenaza {nom} ({pct_r:.1f}% · {ha_r:,.0f} ha)")
        filas_res.append({
            "orden_mm": cid,
            "categoria_mm": nom,
            "simbolo": nom,
            "unidad_lito": "SGC 100K cal." if dist_of.get("tiene_sum_oficial") else "Morfométrica",
            "color_hex": hx,
            "area_ha": ha_r,
            "pct_area": pct_r,
        })
        n_act += 1

    # Construir matriz lookup para hover en 3D
    cid_to_idx = {cid: idx + 1 for idx, (cid, _, _) in enumerate(presentes)}
    lut_idx = np.zeros(5, dtype=np.int16)
    for cid, idx1 in cid_to_idx.items():
        lut_idx[cid] = idx1
    hover_grid = np.array(hover_lookup, dtype=object)[lut_idx[np.clip(cls_grid, 0, 4)]]

    return {
        "ok": n_act > 0,
        "cls_grid": cls_grid,
        "surfacecolor": remap,
        "colorscale": colorscale,
        "cmin": -0.5,
        "cmax": float(max(0.5, n_c - 0.5)),
        "hover_grid": hover_grid,
        "clases": filas_res,
        "df_resumen": pd.DataFrame(filas_res).sort_values("orden_mm", ascending=False).reset_index(drop=True),
        "dist_oficial_sgc": dist_of,
        "modo_txt": modo_txt,
        "pixel_ha": ha_px,
    }


def _vectorizar_grilla_amenaza_mm_geojson(
    cls_grid: np.ndarray,
    transform: Any,
    meta: Dict[str, Any],
    clases_meta: List[Dict[str, Any]],
) -> Any:
    """Convierte el ráster calibrado de 4 clases a polígonos simplificados EPSG:4326 para Folium."""
    import geopandas as gpd
    from rasterio import features
    from shapely.geometry import shape

    if cls_grid is None or transform is None:
        return gpd.GeoDataFrame(geometry=[], crs="EPSG:4326")

    crs_in = (meta or {}).get("crs") or "EPSG:4326"
    col_map = {int(c["orden_mm"]): (str(c["categoria_mm"]), str(c["color_hex"]), float(c["area_ha"]), float(c["pct_area"])) for c in clases_meta}
    recs = []
    for geom_j, val in features.shapes(np.ascontiguousarray(cls_grid, dtype=np.uint8), transform=transform):
        iv = int(val)
        if iv not in col_map:
            continue
        nom, hx, ha_c, pct_c = col_map[iv]
        recs.append({"orden_mm": iv, "categoria_mm": nom, "color_hex": hx, "area_ha": ha_c, "pct_area": pct_c, "geometry": shape(geom_j)})
    if not recs:
        return gpd.GeoDataFrame(geometry=[], crs="EPSG:4326")
    g = gpd.GeoDataFrame(recs, crs=crs_in).to_crs(epsg=3116)
    g = g[g.geometry.area > 900].copy()
    if g.empty:
        return gpd.GeoDataFrame(geometry=[], crs="EPSG:4326")
    g["geometry"] = g.geometry.simplify(28, preserve_topology=True)
    return g.dissolve(by="categoria_mm", aggfunc={"orden_mm": "first", "color_hex": "first", "area_ha": "first", "pct_area": "first"}).reset_index().sort_values("orden_mm", ascending=False).to_crs(epsg=4326)


def rasterizar_amenaza_mm_en_dem(
    gdf_mm: Any,
    out_shape: Tuple[int, int],
    transform: Any,
    crs_dem: Any = "EPSG:4326",
) -> Dict[str, Any]:
    """Rasteriza las categorías oficiales de Amenaza Mov. Masa 100K SGC sobre la malla del DEM para 3D."""
    from rasterio import features

    if gdf_mm is None or gdf_mm.empty or transform is None:
        return {"ok": False}

    h, w = int(out_shape[0]), int(out_shape[1])
    g = gdf_mm.copy().reset_index(drop=True)
    try:
        crs_s = str(crs_dem or "EPSG:4326")
        if "longlat" not in crs_s.lower() and "4326" not in crs_s:
            g = g.to_crs(crs_dem)
    except Exception:
        pass

    n_c = len(g)
    shapes = [(geom, idx + 1) for idx, geom in enumerate(g.geometry) if geom is not None and not geom.is_empty]
    if not shapes:
        return {"ok": False}

    burned = features.rasterize(shapes=shapes, out_shape=(h, w), transform=transform, fill=0, dtype=np.int16, all_touched=True)
    idx_grid = burned - 1
    if int(np.count_nonzero(idx_grid >= 0)) < 15:
        return {"ok": False}

    colorscale: List[List[Any]] = []
    clases_meta: List[Dict[str, Any]] = []
    hover_lookup = ["Sin dato SGC 100K"]
    for i, row in g.iterrows():
        hx = str(row.get("color_hex") or "#facc15")
        if n_c == 1:
            colorscale = [[0.0, hx], [1.0, hx]]
        else:
            t0 = 0.0 if i == 0 else round(i / float(n_c), 6)
            t1 = 1.0 if i == (n_c - 1) else round((i + 1) / float(n_c) - 1e-6, 6)
            colorscale.append([t0, hx])
            colorscale.append([t1, hx])
        cat_nom = str(row.get("categoria_mm") or "Media")
        clases_meta.append({
            "simbolo": cat_nom,
            "unidad_lito": "Amenaza SGC 100K",
            "color_hex": hx,
            "area_ha": float(row.get("area_ha", 0.0)),
            "pct_area": float(row.get("pct_area", 0.0)),
        })
        hover_lookup.append(f"Amenaza SGC 100K: {cat_nom} ({float(row.get('pct_area', 0.0)):.1f}% del territorio)")

    hover_grid = np.array(hover_lookup, dtype=object)[np.clip(burned, 0, n_c)]
    return {
        "ok": True,
        "surfacecolor": np.where(idx_grid >= 0, idx_grid.astype(np.float32), np.nan),
        "colorscale": colorscale,
        "cmin": -0.5,
        "cmax": float(max(0.5, n_c - 0.5)),
        "hover_grid": hover_grid,
        "clases": clases_meta,
    }


def agregar_capa_amenaza_mm_sgc_a_mapa(
    mapa: Any,
    gdf_zona: Any,
    nombre_zona: str,
    show: bool = False,
    opacidad: float = 0.58,
    arr_elevacion: Optional[np.ndarray] = None,
    meta: Optional[Dict[str, Any]] = None,
    transform: Optional[Any] = None,
) -> Tuple[Optional[Dict[str, Any]], Any]:
    """
    Añade al mapa Folium la capa multicolor de **Amenaza por Movimientos en Masa SGC 100K**:
      - Lee `SUM_BAJA`, `SUM_MEDIA`, `SUM_ALTA`, `SUM_MUY_AL` oficiales de SGC Layer 3.
      - Si el DEM está disponible y Layer 3 solo trae el resumen municipal, desagrega espacialmente
        en 4 categorías (Baja/Media/Alta/Muy Alta) calibradas por cuantiles exactos sobre
        Pendiente + TRI + Litología SGC, mostrando en la leyenda que está calibrado a SGC 100K.
    """
    import folium
    import streamlit as st

    slug = re.sub(r"[^A-Za-z0-9_]", "_", str(nombre_zona or "Territorio")).strip("_")[:28] or "Territorio"
    k_mm = f"sihcli_mm100k_v2_{slug}"
    gdf_mm = st.session_state.get(k_mm)
    if gdf_mm is None:
        gdf_mm, _ = cargar_amenaza_mov_masa_sgc_100k(gdf_zona, nombre_zona)
        st.session_state[k_mm] = gdf_mm

    g_plot = None
    df_leg_rows = None
    titulo_leg = "⚠️ Amenaza Mov. Masa 100K (SGC)"
    dist_of = _extraer_distribucion_oficial_sgc_mm(gdf_mm)

    # Si tenemos DEM en RAM y los polígonos SGC vienen como resumen municipal (o 1 sola categoría), desagregar espacialmente!
    if arr_elevacion is not None and (dist_of.get("tiene_sum_oficial") or gdf_mm is None or len(gdf_mm) <= 1):
        try:
            k_vec = f"sihcli_mm_cal_vec_{slug}_{arr_elevacion.shape[0]}x{arr_elevacion.shape[1]}"
            k_df = f"sihcli_mm_cal_df_{slug}_{arr_elevacion.shape[0]}x{arr_elevacion.shape[1]}"
            if st.session_state.get(k_vec) is not None and st.session_state.get(k_df) is not None:
                g_plot = st.session_state[k_vec]
                df_leg_rows = st.session_state[k_df]
            else:
                tf_u = transform if transform is not None else ((meta or {}).get("transform"))
                # Diezmar si es muy grande para vectorización rápida (<0.4s)
                h0, w0 = arr_elevacion.shape
                step = max(1, int(math.ceil(max(h0, w0) / 260.0)))
                arr_s = arr_elevacion[::step, ::step]
                from rasterio.transform import Affine
                tf_s = Affine(tf_u.a * step, tf_u.b, tf_u.c, tf_u.d, tf_u.e * step, tf_u.f) if (tf_u is not None and step > 1) else tf_u
                gdf_geo_s = st.session_state.get(f"sihcli_geo_sgc_{slug}")
                res_cal = generar_grilla_amenaza_mm_calibrada(arr_s, {**(meta or {}), "transform": tf_s}, transform=tf_s, gdf_mm=gdf_mm, gdf_geo=gdf_geo_s)
                if res_cal.get("ok"):
                    g_plot = _vectorizar_grilla_amenaza_mm_geojson(res_cal["cls_grid"], tf_s, meta or {}, res_cal["clases"])
                    df_leg_rows = res_cal["df_resumen"]
                    st.session_state[k_vec] = g_plot
                    st.session_state[k_df] = df_leg_rows
            if dist_of.get("tiene_sum_oficial"):
                titulo_leg = "⚠️ Mov. Masa (calibrado SGC 100K)"
            else:
                titulo_leg = "⚠️ Mov. Masa (Pend.+TRI)"
        except Exception:
            g_plot = None

    if (g_plot is None or g_plot.empty) and gdf_mm is not None and not gdf_mm.empty:
        g_plot = gdf_mm.copy()
        df_leg_rows = gdf_mm.copy()

    if g_plot is None or g_plot.empty:
        return None, gdf_mm

    capa_nom = "⚠️ Amenaza Mov. Masa 100K (SGC Calibrado)"
    fg_mm = folium.FeatureGroup(name=capa_nom, show=show)
    folium.GeoJson(
        g_plot[["categoria_mm", "area_ha", "pct_area", "color_hex", "geometry"]].__geo_interface__,
        style_function=lambda feat, op=opacidad: {
            "fillColor": feat["properties"].get("color_hex", "#facc15"),
            "color": "#334155",
            "weight": 0.45,
            "fillOpacity": op,
        },
        highlight_function=lambda _: {"weight": 2.0, "color": "#0f172a", "fillOpacity": 0.78},
        tooltip=folium.GeoJsonTooltip(
            fields=["categoria_mm", "area_ha", "pct_area"],
            aliases=["Amenaza:", "Área (ha):", "% Territorio:"],
            localize=True,
        ),
    ).add_to(fg_mm)
    fg_mm.add_to(mapa)

    src_df = df_leg_rows if (df_leg_rows is not None and not df_leg_rows.empty) else g_plot
    sec_leg = {
        "titulo": titulo_leg,
        "match": "Amenaza Mov. Masa 100K",
        "visible_inicial": bool(show),
        "items": [
            {
                "color": str(r["color_hex"]),
                "borde": "#334155",
                "forma": "box",
                "label": f"{r['categoria_mm']} ({float(r['pct_area']):.1f}% · {float(r['area_ha']):,.0f} ha)",
            }
            for _, r in src_df.iterrows()
        ],
    }
    return sec_leg, (df_leg_rows if df_leg_rows is not None else gdf_mm)



def construir_leyenda_geologia_local_para_mapa(
    gdf_zona: Any,
    nombre_zona: str,
    visible_inicial: bool = False,
) -> Optional[Dict[str, Any]]:
    """
    Construye una sección de leyenda HTML nítida (cero imágenes rotas) con las unidades
    geológicas reales del territorio activo (cargadas desde caché SSD / sesión SGC) y
    símbolos estructurales (fallas), vinculada al encendido de cualquier capa de Geología SGC.
    """
    import streamlit as st

    slug = re.sub(r"[^A-Za-z0-9_]", "_", str(nombre_zona or "Territorio")).strip("_")[:28] or "Territorio"
    k_g = f"sihcli_geo_sgc_{slug}"
    gdf_geo = st.session_state.get(k_g)
    if gdf_geo is None or (hasattr(gdf_geo, "empty") and gdf_geo.empty):
        try:
            gdf_geo, f_nom = cargar_geologia_sgc_territorio(gdf_zona, nombre_zona)
            if gdf_geo is not None and not gdf_geo.empty:
                st.session_state[k_g] = gdf_geo
                st.session_state[f"sihcli_geo_fuente_{slug}"] = f_nom
        except Exception:
            gdf_geo = None

    if gdf_geo is not None and not gdf_geo.empty:
        items = [
            {
                "color": str(r["color_hex"]),
                "borde": "#1e293b",
                "forma": "box",
                "label": f"{r['simbolo']} · {str(r['unidad_lito'])[:24]} ({r['pct_area']:.1f}%)",
            }
            for _, r in gdf_geo.head(9).iterrows()
        ]
        items.append({"color": "#0f172a", "forma": "dashed", "label": "Fallas / contactos estructurales (SGC)"})
        return {
            "titulo": "🪨 Geología Oficial SGC (Unidades)",
            "match": "Geol",
            "visible_inicial": bool(visible_inicial),
            "items": items,
        }

    return {
        "titulo": "🪨 Geología Oficial SGC (Grupos)",
        "match": "Geol",
        "visible_inicial": bool(visible_inicial),
        "items": [
            {"color": "#eab308", "borde": "#334155", "forma": "box", "label": "Depósitos Cuaternarios (Aluvial/Coluvial)"},
            {"color": "#dc2626", "borde": "#334155", "forma": "box", "label": "Rocas Ígneas Plutónicas (Batolitos/Stocks)"},
            {"color": "#9333ea", "borde": "#334155", "forma": "box", "label": "Ígneas Volcánicas / Ultramáficas"},
            {"color": "#0d9488", "borde": "#334155", "forma": "box", "label": "Rocas Metamórficas (Esquistos/Anfibolitas)"},
            {"color": "#2563eb", "borde": "#334155", "forma": "box", "label": "Rocas Sedimentarias"},
            {"color": "#0f172a", "forma": "dashed", "label": "Fallas y lineamientos geológicos"},
        ],
    }


# ==============================================================================
# 3. CORTE TOPOGRÁFICO-GEOLÓGICO VIVO (PERFIL TRANSVERSAL INTERACTIVO)
# ==============================================================================
def _construir_diccionario_corte(
    ri: np.ndarray,
    ci: np.ndarray,
    arr_elevacion: np.ndarray,
    transform: Any,
    meta: Dict[str, Any],
    gdf_geo: Any,
    modo_label: str,
) -> Dict[str, Any]:
    """Ensambla el perfil topográfico-geológico completo (con coordenadas exactas de cada contacto)."""
    import rasterio.transform
    from modules.geomorfologia_fractal_bridge import _estimar_tamano_pixel_xy_m

    h, w = arr_elevacion.shape
    dx_m, dy_m = _estimar_tamano_pixel_xy_m(meta, (h, w))

    z_prof = arr_elevacion[ri, ci].astype(np.float64)
    valid = np.isfinite(z_prof) & (z_prof > -500.0) & (z_prof < 9000.0)
    if int(np.count_nonzero(valid)) < 6:
        return {"ok": False}

    idx_v = np.where(valid)[0]
    i_ini, i_fin = int(idx_v[0]), int(idx_v[-1])
    ri = ri[i_ini : i_fin + 1]
    ci = ci[i_ini : i_fin + 1]
    z_prof = z_prof[i_ini : i_fin + 1]

    dr = np.diff(ri) * dy_m
    dc = np.diff(ci) * dx_m
    dist_km = np.concatenate([[0.0], np.cumsum(np.hypot(dr, dc)) / 1000.0])

    xs_geo, ys_geo = rasterio.transform.xy(transform, ri, ci)
    lons = np.asarray(xs_geo, dtype=float)
    lats = np.asarray(ys_geo, dtype=float)

    # Azimut geográfico A -> A' (0° = Norte, 90° = Este)
    dlon_m = (lons[-1] - lons[0]) * 111320.0 * math.cos(math.radians(0.5 * (lats[0] + lats[-1])))
    dlat_m = (lats[-1] - lats[0]) * 110574.0
    azimut = (math.degrees(math.atan2(dlon_m, dlat_m)) + 360.0) % 360.0

    rast = rasterizar_geologia_en_dem(gdf_geo, (h, w), transform, crs_dem=meta.get("crs", "EPSG:4326"))
    idx_u = np.full(len(ri), -1, dtype=np.int16)
    unidades_meta: List[Dict[str, Any]] = []
    if rast.get("ok"):
        idx_u = rast["idx_grid"][ri, ci]
        unidades_meta = rast["unidades"]

    contactos = []
    for k in range(1, len(idx_u)):
        if idx_u[k] != idx_u[k - 1] and idx_u[k] >= 0 and idx_u[k - 1] >= 0 and np.isfinite(z_prof[k]):
            u_prev = unidades_meta[int(idx_u[k - 1])]["simbolo"]
            u_curr = unidades_meta[int(idx_u[k])]["simbolo"]
            contactos.append({
                "dist_km": round(float(dist_km[k]), 2),
                "elev_m": round(float(z_prof[k]), 0),
                "lat": float(lats[k]),
                "lon": float(lons[k]),
                "transicion": f"{u_prev} / {u_curr}",
            })

    return {
        "ok": True,
        "modo_label": modo_label,
        "dist_km": dist_km,
        "elev_m": z_prof,
        "idx_u": idx_u,
        "unidades": unidades_meta,
        "contactos": contactos,
        "lons": lons,
        "lats": lats,
        "punto_a": (float(lats[0]), float(lons[0])),
        "punto_b": (float(lats[-1]), float(lons[-1])),
        "azimut_deg": round(azimut, 1),
        "longitud_km": float(dist_km[-1]),
        "z_min": float(np.nanmin(z_prof)),
        "z_max": float(np.nanmax(z_prof)),
    }


def calcular_corte_desde_puntos_geo(
    arr_elevacion: np.ndarray,
    transform: Any,
    meta: Dict[str, Any],
    gdf_geo: Any,
    punto_a: Tuple[float, float],
    punto_b: Tuple[float, float],
    n_muestras: int = 240,
) -> Dict[str, Any]:
    """Calcula un perfil topográfico-geológico exacto entre dos puntos libres `(lat_a, lon_a)` y `(lat_b, lon_b)`."""
    h, w = arr_elevacion.shape
    if h < 5 or w < 5 or transform is None:
        return {"ok": False}

    inv_tf = ~transform
    lat_a, lon_a = float(punto_a[0]), float(punto_a[1])
    lat_b, lon_b = float(punto_b[0]), float(punto_b[1])
    c0, r0 = inv_tf * (lon_a, lat_a)
    c1, r1 = inv_tf * (lon_b, lat_b)

    rows = np.linspace(r0, r1, int(n_muestras))
    cols = np.linspace(c0, c1, int(n_muestras))
    in_bounds = (rows >= 0) & (rows <= h - 1) & (cols >= 0) & (cols <= w - 1)
    if int(np.count_nonzero(in_bounds)) < 6:
        return {"ok": False}

    ri = np.clip(np.round(rows[in_bounds]).astype(int), 0, h - 1)
    ci = np.clip(np.round(cols[in_bounds]).astype(int), 0, w - 1)
    return _construir_diccionario_corte(
        ri, ci, arr_elevacion, transform, meta, gdf_geo,
        modo_label=f"Corte Libre ({lat_a:.4f}, {lon_a:.4f} → {lat_b:.4f}, {lon_b:.4f})",
    )


def calcular_corte_topografico_geologico(
    arr_elevacion: np.ndarray,
    transform: Any,
    meta: Dict[str, Any],
    gdf_geo: Any,
    direccion: str = "Oeste → Este (W–E)",
    posicion_pct: float = 50.0,
    n_muestras: int = 240,
) -> Dict[str, Any]:
    """Extrae un perfil topográfico-geológico en 4 orientaciones automáticas (`W–E`, `N–S`, `SW–NE`, `NW–SE`)."""
    h, w = arr_elevacion.shape
    if h < 5 or w < 5 or transform is None:
        return {"ok": False}

    frac = max(0.10, min(0.90, float(posicion_pct) / 100.0))
    if "Oeste" in direccion:
        r0 = r1 = int(round(frac * (h - 1)))
        c0, c1 = 0, w - 1
    elif "Norte" in direccion:
        c0 = c1 = int(round(frac * (w - 1)))
        r0, r1 = 0, h - 1
    elif "Suroeste" in direccion:
        shift = (frac - 0.5) * 0.5
        r0 = int(np.clip((1.0 - max(0.0, shift)) * (h - 1), 0, h - 1))
        c0 = int(np.clip(max(0.0, -shift) * (w - 1), 0, w - 1))
        r1 = int(np.clip(max(0.0, -shift) * (h - 1), 0, h - 1))
        c1 = int(np.clip((1.0 - max(0.0, shift)) * (w - 1), 0, w - 1))
    else:
        shift = (frac - 0.5) * 0.5
        r0 = int(np.clip(max(0.0, shift) * (h - 1), 0, h - 1))
        c0 = int(np.clip(max(0.0, -shift) * (w - 1), 0, w - 1))
        r1 = int(np.clip((1.0 - max(0.0, -shift)) * (h - 1), 0, h - 1))
        c1 = int(np.clip((1.0 - max(0.0, shift)) * (w - 1), 0, w - 1))

    rows = np.linspace(r0, r1, int(n_muestras))
    cols = np.linspace(c0, c1, int(n_muestras))
    ri = np.clip(np.round(rows).astype(int), 0, h - 1)
    ci = np.clip(np.round(cols).astype(int), 0, w - 1)
    return _construir_diccionario_corte(
        ri, ci, arr_elevacion, transform, meta, gdf_geo,
        modo_label=f"{direccion} ({int(round(posicion_pct))}%)",
    )



# ==============================================================================
# 4. MATRIZ MORFO-LITOLÓGICA (LITOLOGÍA × DEM × PENDIENTE × TRI × GEOFORMAS TPI)
# ==============================================================================
def calcular_matriz_morfolitologica(
    gdf_geo: Any,
    arr_elevacion: np.ndarray,
    transform: Any,
    meta: Dict[str, Any],
) -> Dict[str, Any]:
    """Cruza cada unidad geológica con Elevación, Pendiente real, Rugosidad TRI y Geoformas TPI."""
    from rasterio.transform import Affine
    from modules.geomorfologia_fractal_bridge import (
        GEOFORMA_META,
        calcular_geoformas_tpi_y_tri,
    )

    if gdf_geo is None or gdf_geo.empty or arr_elevacion is None:
        return {"ok": False, "df": pd.DataFrame()}

    res_gf = calcular_geoformas_tpi_y_tri(arr_elevacion, meta=meta, radio_celdas=7, umbral_planicie_deg=6.0)
    if not res_gf.get("ok"):
        return {"ok": False, "df": pd.DataFrame()}

    step = int(res_gf["step_diezmado"])
    arr_s = np.asarray(arr_elevacion, dtype=np.float32)[::step, ::step]
    h_s, w_s = arr_s.shape
    tf_s = Affine(transform.a * step, transform.b, transform.c, transform.d, transform.e * step, transform.f) if (transform is not None and step > 1) else transform

    rast = rasterizar_geologia_en_dem(gdf_geo, (h_s, w_s), tf_s, crs_dem=meta.get("crs", "EPSG:4326"))
    if not rast.get("ok"):
        return {"ok": False, "df": pd.DataFrame()}

    idx_g = rast["idx_grid"]
    slope_g = res_gf["slope_deg"]
    tri_g = res_gf["tri_arr"]
    geo_cls = res_gf["geo_cls"]
    valid = np.isfinite(arr_s) & (arr_s > -500.0) & (arr_s < 9000.0)
    gf_nom = {cid: nom for cid, nom, _, _ in GEOFORMA_META}

    filas = []
    for u in rast["unidades"]:
        uid = int(u["id"])
        m = valid & (idx_g == uid)
        cnt = int(np.count_nonzero(m))
        if cnt < 2:
            continue
        z_v = arr_s[m]
        s_v = slope_g[m]
        t_v = tri_g[m]
        g_v = geo_cls[m]
        g_v = g_v[g_v > 0]

        cota_med = float(np.nanmean(z_v))
        rel_u = float(np.nanmax(z_v) - np.nanmin(z_v))
        pend_med = float(np.nanmean(s_v))
        pend_p90 = float(np.nanpercentile(s_v[np.isfinite(s_v)], 90)) if np.isfinite(s_v).any() else float("nan")
        tri_med = float(np.nanmean(t_v))
        pct_escarpe = float(np.mean(s_v[np.isfinite(s_v)] >= 25.0) * 100.0) if np.isfinite(s_v).any() else 0.0
        pct_plan = float(np.mean(g_v == 3) * 100.0) if g_v.size else 0.0

        dom_gf = "—"
        if g_v.size:
            vals_u, cnts_u = np.unique(g_v, return_counts=True)
            dom_gf = gf_nom.get(int(vals_u[int(np.argmax(cnts_u))]), "—")

        filas.append({
            "Simbolo": u["simbolo"],
            "Unidad_Geologica": u["unidad_lito"],
            "Grupo_Roca": u["grupo_roca"],
            "Edad": u["edad"],
            "Color": u["color_hex"],
            "Area_ha": round(u["area_ha"], 1),
            "Porcentaje": round(u["pct_area"], 1),
            "Cota_Media_m": round(cota_med, 0),
            "Relieve_m": round(rel_u, 0),
            "Pendiente_Media_deg": round(pend_med, 1),
            "Pendiente_P90_deg": None if math.isnan(pend_p90) else round(pend_p90, 1),
            "Escarpe_gt25_pct": round(pct_escarpe, 1),
            "Planicie_pct": round(pct_plan, 1),
            "TRI_Medio_m": round(tri_med, 1),
            "Geoforma_Dominante": dom_gf,
            "Competencia": _competencia_geomorfologica(u["grupo_roca"], pend_med, tri_med),
            "Hidrogeologia_Prelim": _aptitud_hidrogeologica(u["grupo_roca"], u["descripcion"]),
        })

    df_m = pd.DataFrame(filas).sort_values("Area_ha", ascending=False).reset_index(drop=True) if filas else pd.DataFrame()
    return {"ok": not df_m.empty, "df": df_m}


# ==============================================================================
# 5. EXPORTACIONES: FICHA HTML -> PDF A4 + LIBRO EXCEL GEOLOGÍA DINÁMICA
# ==============================================================================
def construir_ficha_geologia_dinamica_html(
    nombre_zona: str,
    fuente_sgc: str,
    df_matriz: pd.DataFrame,
    corte: Optional[Dict[str, Any]] = None,
) -> str:
    fecha = datetime.now().strftime("%Y-%m-%d %H:%M")
    n_u = int(len(df_matriz))
    dom_row = df_matriz.iloc[0] if not df_matriz.empty else None
    dom_txt = f"{dom_row['Simbolo']} · {dom_row['Unidad_Geologica']} ({dom_row['Porcentaje']:.1f}%)" if dom_row is not None else "—"
    grp_dom = df_matriz.groupby("Grupo_Roca")["Porcentaje"].sum().sort_values(ascending=False).index[0] if not df_matriz.empty else "—"

    # SVG de barras litológicas
    bars = []
    y = 14
    for _, r in df_matriz.head(10).iterrows():
        p = _safe_float(r["Porcentaje"], 0.0)
        w_b = max(4.0, min(280.0, (p / 100.0) * 280.0))
        lbl = f"{r['Simbolo']} · {str(r['Unidad_Geologica'])[:26]}"
        bars.append(
            f'<text x="4" y="{y+11}" font-size="10" fill="#1e293b">{_esc(lbl)}</text>'
            f'<rect x="215" y="{y}" width="{w_b:.1f}" height="13" rx="3" fill="{_esc(r["Color"])}"/>'
            f'<text x="{222+w_b:.1f}" y="{y+11}" font-size="10" font-weight="700" fill="#0f172a">{p:.1f}% ({r["Area_ha"]:,.0f} ha)</text>'
        )
        y += 20
    svg_lito = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="100%" viewBox="0 0 600 {max(60, 18+len(bars)*20)}" '
        f'style="background:#fff;border:1px solid #e2e8f0;border-radius:8px;padding:6px;">' + "".join(bars) + "</svg>"
    )

    rows_html = ""
    for _, r in df_matriz.iterrows():
        rows_html += (
            f"<tr>"
            f"<td><span style='display:inline-block;width:10px;height:10px;background:{_esc(r['Color'])};border-radius:2px;margin-right:5px;'></span><b>{_esc(r['Simbolo'])}</b></td>"
            f"<td>{_esc(r['Unidad_Geologica'])}</td><td>{_esc(r['Grupo_Roca'])}</td><td>{_esc(r['Edad'])}</td>"
            f"<td>{r['Area_ha']:,.1f}</td><td>{r['Porcentaje']:.1f}%</td>"
            f"<td>{r['Cota_Media_m']:,.0f} m</td><td>{r['Pendiente_Media_deg']:.1f}°</td><td>{r['TRI_Medio_m']:.1f} m</td>"
            f"<td>{_esc(r['Geoforma_Dominante'])}</td><td>{_esc(r['Competencia'])}</td></tr>"
        )

    return f"""<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="utf-8"/>
<title>Ficha de Geología Dinámica y Morfoestructura — {_esc(nombre_zona)}</title>
<style>
  @page {{ size: A4 landscape; margin: 10mm; }}
  body {{ font-family: "Segoe UI", Arial, sans-serif; color: #0f172a; margin: 0; padding: 14px; background: #fff; }}
  .hdr {{ border-bottom: 3px solid #0f766e; padding-bottom: 8px; margin-bottom: 10px; display: flex; justify-content: space-between; }}
  h1 {{ margin: 0; font-size: 1.24rem; }}
  h2 {{ font-size: 0.94rem; color: #0f766e; margin: 12px 0 6px 0; }}
  .kpis {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 8px; margin: 8px 0 12px 0; }}
  .kpi {{ border: 1px solid #cbd5e1; border-top: 3px solid #0f766e; border-radius: 7px; padding: 7px 9px; background: #f8fafc; }}
  .lbl {{ font-size: 0.68rem; color: #475569; text-transform: uppercase; }}
  .val {{ font-size: 0.98rem; font-weight: 700; margin-top: 2px; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 0.72rem; margin-top: 6px; }}
  th, td {{ border: 1px solid #e2e8f0; padding: 4px 6px; text-align: left; }}
  th {{ background: #0f172a; color: #fff; }}
  tr:nth-child(even) {{ background: #f8fafc; }}
  @media print {{ body {{ padding: 0; }} }}
</style>
</head>
<body>
  <div class="hdr">
    <div>
      <h1>🪨 Ficha de Geología Dinámica y Morfoestructura — {_esc(nombre_zona)}</h1>
      <div style="font-size:0.78rem;color:#475569;">Fuente: {_esc(fuente_sgc)} · SIHCLI-POTER v5</div>
    </div>
    <div style="font-size:0.74rem;color:#475569;text-align:right;">Generado: {_esc(fecha)}</div>
  </div>
  <div class="kpis">
    <div class="kpi"><div class="lbl">Unidades Geológicas</div><div class="val">{n_u} unidades</div></div>
    <div class="kpi"><div class="lbl">Unidad Dominante</div><div class="val">{_esc(dom_txt)}</div></div>
    <div class="kpi"><div class="lbl">Grupo Litológico Dominante</div><div class="val">{_esc(grp_dom)}</div></div>
    <div class="kpi"><div class="lbl">Perfil Transversal</div><div class="val">{f"{corte['longitud_km']:.1f} km · {len(corte['contactos'])} contactos" if (corte and corte.get('ok')) else "—"}</div></div>
  </div>
  <h2>1. Composición Litológica Principal (Top 10)</h2>
  {svg_lito}
  <h2>2. Matriz Morfo-Litológica Completa (Roca × Relieve × Pendiente × TRI × Geoformas)</h2>
  <table>
    <thead><tr><th>Símb.</th><th>Unidad Geológica</th><th>Grupo</th><th>Edad</th><th>Área ha</th><th>%</th><th>Cota Med.</th><th>Pend.</th><th>TRI</th><th>Geoforma Dom.</th><th>Competencia</th></tr></thead>
    <tbody>{rows_html}</tbody>
  </table>
</body>
</html>"""


def exportar_morfolitologia_excel_bytes(df_matriz: pd.DataFrame, gdf_hidro: Optional[Any] = None) -> bytes:
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        df_out = df_matriz.drop(columns=["Color"], errors="ignore") if not df_matriz.empty else pd.DataFrame([{"nota": "Sin unidades"}])
        df_out.to_excel(writer, sheet_name="Matriz_Morfolitologica", index=False)
        if not df_matriz.empty:
            df_grp = df_matriz.groupby("Grupo_Roca", as_index=False).agg(
                Unidades=("Simbolo", "count"),
                Area_ha=("Area_ha", "sum"),
                Porcentaje=("Porcentaje", "sum"),
                Pendiente_Media_deg=("Pendiente_Media_deg", "mean"),
                TRI_Medio_m=("TRI_Medio_m", "mean"),
            ).sort_values("Area_ha", ascending=False)
            df_grp.to_excel(writer, sheet_name="Resumen_Grupos_Roca", index=False)
        if gdf_hidro is not None and not gdf_hidro.empty:
            pd.DataFrame(gdf_hidro.drop(columns=["geometry"], errors="ignore")).to_excel(
                writer, sheet_name="Zonas_Hidrogeologicas", index=False
            )
    return buf.getvalue()


# ==============================================================================
# 6. VISOR HIDRO-GEOLÓGICO PARA TAB 4 (`🌊 Hidrología`)
# ==============================================================================
def render_visor_hidro_geologia_sgc(
    nombre_zona: str,
    gdf_zona: Any,
    gdf_rios: Optional[Any] = None,
    height: int = 470,
) -> None:
    """Muestra la red de drenaje Horton-Strahler sobre Geología SGC + Amenaza Mov. Masa 100K con leyendas nítidas."""
    import folium
    import streamlit as st
    from modules.fractal_wms_legend import agregar_capas_sgc_wms_a_mapa, agregar_leyenda_dinamica_folium
    from modules.geomorfologia_fractal_bridge import _render_folium_html_seguro

    if gdf_zona is None or gdf_zona.empty:
        return

    g4326 = gdf_zona.to_crs(epsg=4326) if (gdf_zona.crs and gdf_zona.crs.to_epsg() != 4326) else gdf_zona.set_crs(epsg=4326, allow_override=True)
    b = g4326.total_bounds
    m = folium.Map(location=[0.5 * (b[1] + b[3]), 0.5 * (b[0] + b[2])], zoom_start=12, tiles=None, control_scale=True)
    folium.TileLayer(tiles="OpenStreetMap", name="🗺️ Callejero (OpenStreetMap)", overlay=False, control=True, show=True).add_to(m)
    folium.TileLayer(tiles="https://tile.opentopomap.org/{z}/{x}/{y}.png", attr="© OpenTopoMap", name="⛰️ Topográfico (OpenTopoMap)", overlay=False, control=True, show=False, max_zoom=17).add_to(m)
    folium.TileLayer(tiles="https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}", attr="Esri", name="🛰️ Satélite (Esri)", overlay=False, control=True, show=False).add_to(m)

    agregar_capas_sgc_wms_a_mapa(m, incluir_mov_masa=False, opacidad_geo=0.62, opacidad_mm=0.55)
    for ch in m._children.values():
        if "Mapa Geológico Oficial SGC" in getattr(ch, "layer_name", ""):
            ch.show = True

    sec_mm, _ = agregar_capa_amenaza_mm_sgc_a_mapa(m, gdf_zona, nombre_zona, show=False, opacidad=0.56, arr_elevacion=st.session_state.get('_sihcli_dem_activo'), meta=st.session_state.get('_sihcli_meta_activo'), transform=st.session_state.get('_sihcli_tf_activo'))

    folium.GeoJson(
        g4326[["geometry"]].__geo_interface__,
        name=f"📐 Límite {nombre_zona}",
        style_function=lambda _: {"fillColor": "none", "color": "#0f172a", "weight": 2.4},
    ).add_to(m)

    secciones: List[Dict[str, Any]] = [{
        "titulo": "Control Estructural del Drenaje",
        "match": f"Límite {nombre_zona}",
        "visible_inicial": True,
        "items": [{"color": "#0f172a", "forma": "line", "label": f"Límite {nombre_zona}"}],
    }]

    if gdf_rios is not None and not gdf_rios.empty:
        r4326 = gdf_rios.to_crs(epsg=4326) if (gdf_rios.crs and gdf_rios.crs.to_epsg() != 4326) else gdf_rios.set_crs(epsg=4326, allow_override=True)
        colores_ord = {1: "#38bdf8", 2: "#0284c7", 3: "#1d4ed8", 4: "#1e3a8a", 5: "#0f172a"}
        fg_r = folium.FeatureGroup(name="🌊 Red de Drenaje (Horton-Strahler)", show=True)
        for _, row in r4326.iterrows():
            ord_v = int(row.get("Orden_Strahler", 1) or 1)
            col_r = colores_ord.get(min(5, ord_v), "#1e3a8a")
            folium.GeoJson(
                row.geometry.__geo_interface__,
                style_function=lambda _, c=col_r, w=1.2 + 0.7 * ord_v: {"color": c, "weight": w, "opacity": 0.92},
                tooltip=f"Cauce Orden {ord_v} · {float(row.get('longitud_km', 0)):.2f} km",
            ).add_to(fg_r)
        fg_r.add_to(m)
        secciones.append({
            "titulo": "Red Horton-Strahler",
            "match": "Red de Drenaje",
            "visible_inicial": True,
            "items": [
                {"color": "#38bdf8", "forma": "line", "label": "Orden 1–2 (Cabeceras)"},
                {"color": "#1d4ed8", "forma": "line", "label": "Orden 3–4+ (Cauces principales)"},
            ],
        })

    sec_geo = construir_leyenda_geologia_local_para_mapa(gdf_zona, nombre_zona, visible_inicial=True)
    if sec_geo:
        secciones.append(sec_geo)
    if sec_mm:
        secciones.append(sec_mm)

    _bf_h = [[float(b[1]), float(b[0])], [float(b[3]), float(b[2])]]
    m.fit_bounds(_bf_h, padding=(18, 18))
    try:
        setattr(m, "_sihcli_sgc_legends", [])
    except Exception:
        pass
    agregar_leyenda_dinamica_folium(m, titulo="Hidrología & Geología SGC", subtitulo="Compara el drenaje con la roca base y SGC 100K", secciones=secciones)
    folium.LayerControl(collapsed=False).add_to(m)
    _render_folium_html_seguro(m, height=height, bounds_fit=_bf_h)



# ==============================================================================
# 7. NUEVA PESTAÑA ESTRELLA: `🪨 Geología Dinámica`
# ==============================================================================
def _agregar_linea_corte_a_mapa_folium(
    mapa: Any,
    corte: Optional[Dict[str, Any]],
    punto_a_parcial: Optional[Tuple[float, float]] = None,
) -> Optional[Dict[str, Any]]:
    """Dibuja la línea de corte `A ━━━ A'`, pines etiquetados `A`/`A'` y contactos litológicos en Folium."""
    import folium
    from folium.features import DivIcon

    fg_corte = folium.FeatureGroup(name="✂️ Línea de Corte Geológico A — A'", show=True)

    if corte and corte.get("ok"):
        lats = corte["lats"]
        lons = corte["lons"]
        coords = [[float(la), float(lo)] for la, lo in zip(lats, lons)]
        # Doble trazo (halo blanco + línea carmesí discontinua) para contraste máximo sobre cualquier mapa
        folium.PolyLine(coords, color="#ffffff", weight=6.0, opacity=0.92).add_to(fg_corte)
        folium.PolyLine(
            coords,
            color="#dc2626",
            weight=3.2,
            opacity=0.98,
            dash_array="8, 6",
            tooltip=f"Corte A — A' ({corte['longitud_km']:.1f} km · Az {corte['azimut_deg']:.0f}° · {len(corte['contactos'])} contactos)",
        ).add_to(fg_corte)

        # Pines con etiqueta A y A'
        pa = corte["punto_a"]
        pb = corte["punto_b"]
        for pt, lbl, bg in ((pa, "A", "#059669"), (pb, "A'", "#dc2626")):
            folium.Marker(
                location=[pt[0], pt[1]],
                icon=DivIcon(
                    icon_size=(26, 26),
                    icon_anchor=(13, 13),
                    html=(
                        f'<div style="width:26px;height:26px;border-radius:50%;background:{bg};'
                        f'border:2.5px solid #ffffff;color:#ffffff;font-weight:800;font-size:12px;'
                        f'display:flex;align-items:center;justify-content:center;'
                        f'box-shadow:0 2px 6px rgba(0,0,0,0.45);">{lbl}</div>'
                    ),
                ),
                tooltip=f"Extremo {lbl} ({pt[0]:.4f}, {pt[1]:.4f})",
            ).add_to(fg_corte)

        # Contactos litológicos sobre la línea
        for ct in (corte.get("contactos") or [])[:25]:
            if "lat" in ct and "lon" in ct:
                folium.CircleMarker(
                    location=[float(ct["lat"]), float(ct["lon"])],
                    radius=4.5,
                    color="#0f172a",
                    weight=2.0,
                    fill=True,
                    fill_color="#ffffff",
                    fill_opacity=0.95,
                    tooltip=f"Contacto {ct['transicion']} · km {ct['dist_km']:.2f} · Z={ct['elev_m']:.0f} m",
                ).add_to(fg_corte)

        fg_corte.add_to(mapa)
        return {
            "titulo": "Perfil Transversal A — A'",
            "match": "Línea de Corte Geológico",
            "visible_inicial": True,
            "items": [
                {"color": "#dc2626", "forma": "line", "label": f"Corte A — A' ({corte['longitud_km']:.1f} km)"},
                {"color": "#ffffff", "borde": "#0f172a", "forma": "circle", "label": f"Contactos litológicos ({len(corte['contactos'])})"},
            ],
        }

    if punto_a_parcial is not None:
        folium.Marker(
            location=[float(punto_a_parcial[0]), float(punto_a_parcial[1])],
            icon=DivIcon(
                icon_size=(26, 26),
                icon_anchor=(13, 13),
                html=(
                    '<div style="width:26px;height:26px;border-radius:50%;background:#059669;'
                    'border:2.5px solid #ffffff;color:#ffffff;font-weight:800;font-size:12px;'
                    'display:flex;align-items:center;justify-content:center;'
                    'box-shadow:0 2px 6px rgba(0,0,0,0.45);">A</div>'
                ),
            ),
            tooltip=f"Punto A fijado ({punto_a_parcial[0]:.4f}, {punto_a_parcial[1]:.4f}) — Haz clic en A'",
        ).add_to(fg_corte)
        fg_corte.add_to(mapa)
    return None


def render_tab_geologia_dinamica_pro(
    nombre_zona: str,
    arr_elevacion: np.ndarray,
    transform: Any,
    meta: Dict[str, Any],
    gdf_zona: Any,
    engine: Optional[Any] = None,
) -> None:
    """
    Renderiza la pestaña `🪨 Geología Dinámica` (v5.1):
      - Selector de modo de corte (`Orientación automática` o `📍 Corte libre con 2 clics A → A'`).
      - La línea `A ━━━ A'`, pines `A`/`A'` y contactos litológicos se dibujan **en vivo sobre el mapa geológico**.
      - Perfil Topográfico-Geológico A–A' sincronizado y listo para proyectarse también sobre el Terreno 3D.
    """
    import folium
    import plotly.graph_objects as go
    import streamlit as st
    from modules.fractal_wms_legend import agregar_capas_sgc_wms_a_mapa, agregar_leyenda_dinamica_folium
    from modules.geomorfologia_fractal_bridge import _render_folium_html_seguro

    slug = re.sub(r"[^A-Za-z0-9_]", "_", str(nombre_zona or "Territorio")).strip("_")[:28] or "Territorio"
    st.markdown(f'<div class="geo-sec-hdr">🪨 Geología Dinámica, Litología SGC y Morfoestructura — {_esc(nombre_zona)}</div>', unsafe_allow_html=True)
    st.caption(
        "Conecta la roca viva del Servicio Geológico Colombiano (SGC) con el relieve del DEM: "
        "unidades litológicas, **corte topográfico-geológico A–A' visible y trazable en el mapa**, "
        "competencia de vertientes y lectura hidrogeológica."
    )

    c_src1, c_src2 = st.columns([2.2, 1.0])
    srv_sel = c_src1.radio(
        "Fuente Cartográfica SGC:",
        options=["sgc_antioquia_ucg", "sgc_mgc_2023"],
        format_func=lambda k: SGC_REST_ENDPOINTS[k]["nombre"],
        horizontal=True,
        key=f"geo_dyn_srv_{slug}",
    )
    activar_wms_base = c_src2.toggle("🗺️ Encender capa WMS SGC en el visor", value=False, key=f"geo_dyn_wms_{slug}")

    with st.spinner("Consultando unidades geológicas oficiales del SGC (con caché SSD)..."):
        gdf_geo, fuente_sgc = cargar_geologia_sgc_territorio(gdf_zona, nombre_zona, servicio=srv_sel)

    if gdf_geo is None or gdf_geo.empty:
        st.warning(
            "No fue posible descargar los polígonos vectoriales del SGC en este momento (latencia en `srvags.sgc.gov.co`). "
            "Puedes explorar las capas WMS oficiales directamente en el visor inferior."
        )
        if gdf_zona is not None and not gdf_zona.empty:
            render_visor_hidro_geologia_sgc(nombre_zona, gdf_zona, gdf_rios=st.session_state.get("gdf_rios"), height=480)
        return

    st.session_state[f"sihcli_geo_sgc_{slug}"] = gdf_geo
    st.session_state[f"sihcli_geo_fuente_{slug}"] = fuente_sgc

    res_ml = calcular_matriz_morfolitologica(gdf_geo, arr_elevacion, transform, meta)
    df_ml = res_ml.get("df") if res_ml.get("ok") else pd.DataFrame()

    # KPIs Litológicos
    n_unid = len(gdf_geo)
    dom_u = gdf_geo.iloc[0]
    grp_res = gdf_geo.groupby("grupo_roca")["pct_area"].sum().sort_values(ascending=False)
    grp_dom = str(grp_res.index[0])
    grp_dom_pct = float(grp_res.iloc[0])
    p_vec = np.clip(gdf_geo["pct_area"].to_numpy(dtype=float) / 100.0, 1e-9, 1.0)
    shannon_h = float(-np.sum(p_vec * np.log(p_vec)))

    k1, k2, k3, k4 = st.columns(4)
    k1.metric("🪨 Unidades Aflorantes", f"{n_unid}", fuente_sgc.split("(")[0].strip()[:26])
    k2.metric("🏔️ Unidad Dominante", str(dom_u["simbolo"]), f"{dom_u['pct_area']:.1f}% ({dom_u['area_ha']:,.0f} ha)")
    k3.metric("🧬 Grupo Litológico", grp_dom, f"{grp_dom_pct:.1f}% del territorio")
    k4.metric("🌈 Geodiversidad (Shannon H')", f"{shannon_h:.2f}", "Alta complejidad" if shannon_h >= 1.5 else ("Moderada" if shannon_h >= 0.8 else "Homogénea"))

    # =========================================================================
    # 1. CONTROLES DEL CORTE A — A' (SINCRONIZADO EN VIVO CON EL MAPA GEOLÓGICO)
    # =========================================================================
    st.markdown('<div class="geo-sec-hdr">✂️ Trazado del Corte Geológico A — A\' y Visor Interactivo en Planta</div>', unsafe_allow_html=True)

    k_pts = f"sihcli_corte_libre_pts_{slug}"
    k_last_click = f"sihcli_corte_last_click_{slug}"
    if k_pts not in st.session_state:
        st.session_state[k_pts] = []

    cm1, cm2 = st.columns([2.2, 1.0])
    modo_corte = cm1.radio(
        "Modo de definición de la sección A — A':",
        options=[
            "🧭 Orientación automática (ver línea A–A' en el mapa)",
            "📍 Corte libre con 2 clics sobre el mapa (A → A')",
        ],
        horizontal=True,
        key=f"modo_corte_geo_{slug}",
    )

    corte: Dict[str, Any] = {"ok": False}
    pts_libre: List[Tuple[float, float]] = list(st.session_state.get(k_pts) or [])

    if "Orientación automática" in modo_corte:
        cc1, cc2 = st.columns([1.5, 1.0])
        dir_corte = cc1.radio(
            "Orientación del perfil transversal:",
            options=["Oeste → Este (W–E)", "Norte → Sur (N–S)", "Suroeste → Noreste (SW–NE)", "Noroeste → Sureste (NW–SE)"],
            horizontal=True,
            key=f"corte_dir_{slug}",
        )
        pos_corte = cc2.slider("Desplazar línea de corte (%):", 15, 85, 50, 5, key=f"corte_pos_{slug}")
        corte = calcular_corte_topografico_geologico(
            arr_elevacion, transform, meta, gdf_geo, direccion=dir_corte, posicion_pct=float(pos_corte)
        )
    else:
        if cm2.button("🔄 Reiniciar puntos A / A'", width="stretch", key=f"btn_reset_corte_{slug}"):
            st.session_state[k_pts] = []
            st.session_state.pop(k_last_click, None)
            pts_libre = []
        if len(pts_libre) == 0:
            st.info("👆 **Paso 1 de 2:** Haz clic en el mapa geológico para fijar el inicio **`A`** del corte.")
        elif len(pts_libre) == 1:
            st.warning(f"👆 **Paso 2 de 2:** Punto **`A`** fijado en `({pts_libre[0][0]:.4f}, {pts_libre[0][1]:.4f})`. Haz un segundo clic para fijar **`A'`**.")
        else:
            corte = calcular_corte_desde_puntos_geo(
                arr_elevacion, transform, meta, gdf_geo, punto_a=pts_libre[0], punto_b=pts_libre[1]
            )
            if corte.get("ok"):
                st.success(
                    f"✂️ **Corte libre activo:** `A ({pts_libre[0][0]:.4f}, {pts_libre[0][1]:.4f})` → "
                    f"`A' ({pts_libre[1][0]:.4f}, {pts_libre[1][1]:.4f})` · "
                    f"**{corte['longitud_km']:.2f} km** · Azimut **{corte['azimut_deg']:.0f}°** · "
                    f"**{len(corte['contactos'])} contactos litológicos**."
                )
            else:
                st.warning("Los puntos seleccionados no intersectan suficientes píxeles válidos del DEM. Pulsa **Reiniciar puntos A / A'** e intenta dentro del polígono.")

    # Guardar corte activo en sesión para proyectarlo también en el mapa 3D
    if corte.get("ok"):
        st.session_state[f"sihcli_corte_activo_{slug}"] = corte

    # --- CONSTRUCCIÓN DEL MAPA GEOLÓGICO CON LA LÍNEA A — A' SUPERPUESTA ---
    g4326 = gdf_zona.to_crs(epsg=4326) if (gdf_zona.crs and gdf_zona.crs.to_epsg() != 4326) else gdf_zona.set_crs(epsg=4326, allow_override=True)
    b = g4326.total_bounds
    bounds_fit = [[float(b[1]), float(b[0])], [float(b[3]), float(b[2])]]

    m = folium.Map(location=[0.5 * (b[1] + b[3]), 0.5 * (b[0] + b[2])], zoom_start=12, tiles=None, control_scale=True)
    folium.TileLayer(tiles="OpenStreetMap", name="🗺️ Callejero (OpenStreetMap)", overlay=False, control=True, show=True).add_to(m)
    folium.TileLayer(tiles="https://tile.opentopomap.org/{z}/{x}/{y}.png", attr="© OpenTopoMap", name="⛰️ Topográfico (OpenTopoMap)", overlay=False, control=True, show=False, max_zoom=17).add_to(m)
    folium.TileLayer(tiles="https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}", attr="Esri", name="🛰️ Satélite (Esri)", overlay=False, control=True, show=False).add_to(m)

    g_vis = gdf_geo.copy()
    try:
        g_vis["geometry"] = g_vis.geometry.simplify(0.00018, preserve_topology=True)
    except Exception:
        pass
    fg_geo = folium.FeatureGroup(name="🪨 Unidades Geológicas SGC (Vector)", show=True)
    folium.GeoJson(
        g_vis[["simbolo", "unidad_lito", "grupo_roca", "edad", "area_ha", "pct_area", "color_hex", "geometry"]].__geo_interface__,
        style_function=lambda feat: {
            "fillColor": feat["properties"].get("color_hex", "#94a3b8"),
            "color": "#1e293b",
            "weight": 1.1,
            "fillOpacity": 0.62,
        },
        highlight_function=lambda _: {"weight": 2.8, "color": "#0f172a", "fillOpacity": 0.80},
        tooltip=folium.GeoJsonTooltip(
            fields=["simbolo", "unidad_lito", "grupo_roca", "edad", "area_ha", "pct_area"],
            aliases=["Símbolo:", "Unidad:", "Grupo:", "Edad:", "Área (ha):", "% Territorio:"],
            localize=True,
        ),
    ).add_to(fg_geo)
    fg_geo.add_to(m)

    folium.GeoJson(
        g4326[["geometry"]].__geo_interface__,
        name=f"📐 Límite {nombre_zona}",
        style_function=lambda _: {"fillColor": "none", "color": "#0f172a", "weight": 2.5},
    ).add_to(m)

    agregar_capas_sgc_wms_a_mapa(m, incluir_mov_masa=False, opacidad_geo=0.60, opacidad_mm=0.58)
    _sec_mm_gd, _ = agregar_capa_amenaza_mm_sgc_a_mapa(m, gdf_zona, nombre_zona, show=False, opacidad=0.56, arr_elevacion=st.session_state.get('_sihcli_dem_activo'), meta=st.session_state.get('_sihcli_meta_activo'), transform=st.session_state.get('_sihcli_tf_activo'))
    if activar_wms_base:
        for ch in m._children.values():
            if "Mapa Geológico Oficial SGC" in getattr(ch, "layer_name", ""):
                ch.show = True

    gdf_r = st.session_state.get("gdf_rios")
    if gdf_r is not None and not gdf_r.empty:
        try:
            r4 = gdf_r.to_crs(epsg=4326)[["geometry"]].copy()
            r4["geometry"] = r4.geometry.simplify(0.00018)
            folium.GeoJson(r4.__geo_interface__, name="🌊 Red de Drenaje", style_function=lambda _: {"color": "#0369a1", "weight": 1.4, "opacity": 0.85}, show=False).add_to(m)
        except Exception:
            pass

    secciones_leg: List[Dict[str, Any]] = [{
        "titulo": "Unidades Litológicas (Top)",
        "match": "Unidades Geológicas SGC",
        "visible_inicial": True,
        "items": [
            {"color": str(r["color_hex"]), "borde": "#1e293b", "forma": "box", "label": f"{r['simbolo']} ({r['pct_area']:.1f}%)"}
            for _, r in gdf_geo.head(8).iterrows()
        ],
    }]

    # Dibujar la línea del corte A — A' (o el punto A parcial en modo libre) sobre el mapa
    pa_parcial = pts_libre[0] if (len(pts_libre) == 1 and "Corte libre" in modo_corte) else None
    sec_corte = _agregar_linea_corte_a_mapa_folium(m, corte if corte.get("ok") else None, punto_a_parcial=pa_parcial)
    if sec_corte:
        secciones_leg.insert(0, sec_corte)

    try:
        from modules.fractal_sbn_bridge import cargar_estado_puente_7cd
        puente = cargar_estado_puente_7cd(st.session_state, nombre_territorio_actual=nombre_zona)
        kps = ((puente or {}).get("fase_7c") or {}).get("knickpoints") or []
        if kps and puente.get("coincide_territorio", True):
            fg_kp = folium.FeatureGroup(name="🔺 Knickpoints Tectónicos / Litológicos (7C)", show=True)
            for kp in kps[:80]:
                folium.CircleMarker(
                    location=[float(kp["lat"]), float(kp["lon"])],
                    radius=4.8, color="#7f1d1d", fill=True, fill_color="#facc15", fill_opacity=0.92,
                    tooltip=f"Knickpoint 7C · k_sn={kp.get('ksn', 0):.1f} · Z={kp.get('elev_m', 0):.0f} m",
                ).add_to(fg_kp)
            fg_kp.add_to(m)
            secciones_leg.append({
                "titulo": "Tectónica Fluvial 7C",
                "match": "Knickpoints",
                "visible_inicial": True,
                "items": [{"color": "#facc15", "borde": "#7f1d1d", "forma": "circle", "label": f"Knickpoints 7C ({len(kps)})"}],
            })
    except Exception:
        pass

    if _sec_mm_gd:
        secciones_leg.append(_sec_mm_gd)
    try:
        setattr(m, '_sihcli_sgc_legends', [])
    except Exception:
        pass
    m.fit_bounds(bounds_fit, padding=(18, 18))
    agregar_leyenda_dinamica_folium(m, titulo="Geología & Corte A–A'", subtitulo="Pasa el cursor sobre roca o contactos", secciones=secciones_leg)
    folium.LayerControl(collapsed=False).add_to(m)

    if "Corte libre" in modo_corte:
        from streamlit_folium import st_folium
        ret_click = st_folium(
            m,
            height=470,
            use_container_width=True,
            returned_objects=["last_clicked"],
            key=f"map_corte_libre_{slug}_{len(pts_libre)}",
        )
        lc = (ret_click or {}).get("last_clicked")
        if lc and lc.get("lat") is not None and lc.get("lng") is not None:
            pt_new = (round(float(lc["lat"]), 6), round(float(lc["lng"]), 6))
            if st.session_state.get(k_last_click) != pt_new:
                st.session_state[k_last_click] = pt_new
                if len(pts_libre) >= 2:
                    st.session_state[k_pts] = [pt_new]
                else:
                    st.session_state[k_pts] = pts_libre + [pt_new]
                st.rerun()
    else:
        _render_folium_html_seguro(m, height=470, bounds_fit=bounds_fit)

    # --- 2. GRÁFICO DEL PERFIL TOPOGRÁFICO-GEOLÓGICO A — A' ---
    if corte.get("ok"):
        dist = corte["dist_km"]
        elev = corte["elev_m"]
        idx_u = corte["idx_u"]
        u_meta = corte["unidades"]
        z_base = float(corte["z_min"]) - max(40.0, 0.08 * (corte["z_max"] - corte["z_min"]))

        fig_sec = go.Figure()
        legend_shown = set()
        k = 0
        n_pts = len(dist)
        while k < n_pts:
            u_cur = int(idx_u[k])
            j = k + 1
            while j < n_pts and int(idx_u[j]) == u_cur:
                j += 1
            j_end = min(n_pts, j + 1)
            xs_seg = np.concatenate([dist[k:j_end], dist[k:j_end][::-1]])
            ys_seg = np.concatenate([elev[k:j_end], np.full(j_end - k, z_base)])
            if 0 <= u_cur < len(u_meta):
                um = u_meta[u_cur]
                col_u = um["color_hex"]
                nom_leg = f"{um['simbolo']} · {um['unidad_lito'][:28]}"
                show_l = um["simbolo"] not in legend_shown
                legend_shown.add(um["simbolo"])
            else:
                col_u = "#cbd5e1"
                nom_leg = "Sin unidad SGC"
                show_l = "Sin unidad" not in legend_shown
                legend_shown.add("Sin unidad")

            fig_sec.add_trace(go.Scatter(
                x=xs_seg, y=ys_seg, fill="toself", fillcolor=col_u,
                line=dict(width=0), opacity=0.78, name=nom_leg, showlegend=show_l, hoverinfo="skip",
            ))
            k = j

        hover_u = [
            f"{u_meta[int(u)]['simbolo']} ({u_meta[int(u)]['grupo_roca']})" if 0 <= int(u) < len(u_meta) else "Sin unidad"
            for u in idx_u
        ]
        fig_sec.add_trace(go.Scatter(
            x=dist, y=elev, mode="lines", line=dict(color="#0f172a", width=2.5),
            name="Superficie DEM", customdata=hover_u,
            hovertemplate="Distancia: %{x:.2f} km<br>Altitud: %{y:,.0f} msnm<br>Roca: %{customdata}<extra></extra>",
        ))

        for ct in corte["contactos"][:18]:
            fig_sec.add_vline(x=ct["dist_km"], line_dash="dot", line_color="rgba(15,23,42,0.55)", line_width=1.2)

        # Etiquetas A y A' en los extremos del perfil
        z_top = corte["z_max"] + max(60.0, 0.12 * (corte["z_max"] - corte["z_min"]))
        fig_sec.add_annotation(x=float(dist[0]), y=float(elev[0]), text="<b>A</b>", showarrow=True, arrowhead=2, ay=-26, bgcolor="#059669", font=dict(color="#ffffff", size=12))
        fig_sec.add_annotation(x=float(dist[-1]), y=float(elev[-1]), text="<b>A'</b>", showarrow=True, arrowhead=2, ay=-26, bgcolor="#dc2626", font=dict(color="#ffffff", size=12))

        fig_sec.update_layout(
            title=f"Sección Geológico-Topográfica A — A' ({corte.get('modo_label', '')} · {corte['longitud_km']:.1f} km · Az {corte['azimut_deg']:.0f}° · {len(corte['contactos'])} contactos)",
            xaxis_title="Distancia desde A hasta A' (km)",
            yaxis_title="Altitud (msnm)",
            yaxis=dict(range=[z_base, z_top]),
            legend=dict(orientation="h", yanchor="top", y=-0.22, x=0),
            height=410,
            margin=dict(l=10, r=12, t=42, b=82),
        )
        st.plotly_chart(fig_sec, use_container_width=True, config={"scrollZoom": True})

    # --- 3. INVENTARIO LITOLÓGICO Y COMPOSICIÓN POR GRUPO DE ROCA ---
    st.markdown('<div class="geo-sec-hdr">📊 Composición Litológica y Cronoestratigráfica</div>', unsafe_allow_html=True)
    cg1, cg2 = st.columns([1.45, 1.0])
    with cg1:
        top_g = gdf_geo.head(12)
        fig_u = go.Figure(go.Bar(
            x=top_g["pct_area"], y=top_g["etiqueta"], orientation="h",
            marker_color=top_g["color_hex"],
            text=[f"{p:.1f}% ({a:,.0f} ha)" for p, a in zip(top_g["pct_area"], top_g["area_ha"])],
            textposition="auto",
        ))
        fig_u.update_layout(
            title="Principales Unidades Geológicas (% y ha)",
            xaxis=dict(title="% del territorio", range=[0, max(35.0, float(top_g["pct_area"].max()) * 1.28)]),
            yaxis=dict(autorange="reversed"),
            height=340, margin=dict(l=6, r=12, t=36, b=28),
        )
        st.plotly_chart(fig_u, use_container_width=True)

    with cg2:
        df_grp = gdf_geo.groupby("grupo_roca", as_index=False)["area_ha"].sum().sort_values("area_ha", ascending=False)
        fig_pie = go.Figure(go.Pie(
            labels=df_grp["grupo_roca"], values=df_grp["area_ha"], hole=0.46,
            marker=dict(colors=[COLOR_GRUPO_BASE.get(g, "#64748b") for g in df_grp["grupo_roca"]]),
            textinfo="percent+label",
            hovertemplate="%{label}<br>%{value:,.0f} ha (%{percent})<extra></extra>",
        ))
        fig_pie.update_layout(title="Distribución por Grupo Litológico", showlegend=False, height=340, margin=dict(l=10, r=10, t=36, b=10))
        st.plotly_chart(fig_pie, use_container_width=True)

    # --- 4. MATRIZ DE GEOLOGÍA DINÁMICA ---
    if not df_ml.empty:
        st.markdown('<div class="geo-sec-hdr">⚖️ Matriz de Geología Dinámica (Competencia de la Roca × Relieve × Hidrogeología)</div>', unsafe_allow_html=True)
        fig_sc = go.Figure()
        for grp_name, sub_g in df_ml.groupby("Grupo_Roca"):
            fig_sc.add_trace(go.Scatter(
                x=sub_g["Pendiente_Media_deg"], y=sub_g["TRI_Medio_m"],
                mode="markers+text", name=grp_name, text=sub_g["Simbolo"], textposition="top center",
                marker=dict(
                    size=np.clip(np.sqrt(sub_g["Area_ha"].to_numpy(dtype=float)) * 1.15, 10, 44),
                    color=COLOR_GRUPO_BASE.get(grp_name, "#64748b"),
                    line=dict(color="#0f172a", width=1.2), opacity=0.84,
                ),
                customdata=np.stack([sub_g["Unidad_Geologica"], sub_g["Area_ha"], sub_g["Geoforma_Dominante"], sub_g["Competencia"]], axis=-1),
                hovertemplate=(
                    "<b>%{text}</b> · %{customdata[0]}<br>"
                    "Pendiente media: %{x:.1f}° | TRI medio: %{y:.1f} m<br>"
                    "Área: %{customdata[1]:,.0f} ha | Geoforma: %{customdata[2]}<br>"
                    "Competencia: %{customdata[3]}<extra></extra>"
                ),
            ))
        fig_sc.update_layout(
            title="Diagrama de Competencia Geomorfológica (Pendiente Media vs. Rugosidad TRI · tamaño = Área ha)",
            xaxis_title="Pendiente Media (°)", yaxis_title="Rugosidad Topográfica Media TRI (m)",
            height=360, margin=dict(l=10, r=12, t=38, b=32),
        )
        st.plotly_chart(fig_sc, use_container_width=True)

        st.dataframe(
            df_ml[[
                "Simbolo", "Unidad_Geologica", "Grupo_Roca", "Edad", "Area_ha", "Porcentaje",
                "Cota_Media_m", "Pendiente_Media_deg", "TRI_Medio_m", "Geoforma_Dominante",
                "Competencia", "Hidrogeologia_Prelim",
            ]],
            width="stretch", hide_index=True,
        )

    gdf_hz = cargar_zonas_hidrogeologicas_postgis(gdf_zona, engine=engine)
    if gdf_hz is not None and not gdf_hz.empty:
        with st.expander(f"💧 Zonas Hidrogeológicas PostGIS intersectadas ({len(gdf_hz)} registros)", expanded=False):
            st.dataframe(pd.DataFrame(gdf_hz.drop(columns=["geometry"], errors="ignore")), width="stretch", hide_index=True)

    # --- 5. EXPORTACIONES GEOLÓGICAS ---
    st.markdown('<div class="geo-sec-hdr">📥 Exportación de Geología Dinámica</div>', unsafe_allow_html=True)
    d1, d2, d3 = st.columns(3)
    d1.download_button(
        "🖨️ Ficha Geología Dinámica (HTML → PDF)",
        data=construir_ficha_geologia_dinamica_html(nombre_zona, fuente_sgc, df_ml, corte=corte if corte.get("ok") else None).encode("utf-8"),
        file_name=f"Ficha_Geologia_Dinamica_{slug}.html",
        mime="text/html", type="primary", width="stretch", key=f"dl_geodyn_html_{slug}",
    )
    d2.download_button(
        "📊 Matriz Morfo-Litológica (.xlsx)",
        data=exportar_morfolitologia_excel_bytes(df_ml, gdf_hidro=gdf_hz),
        file_name=f"Matriz_Morfolitologica_{slug}.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        width="stretch", key=f"dl_geodyn_xlsx_{slug}",
    )
    d3.download_button(
        "🪨 Unidades Geológicas SGC (.geojson)",
        data=gdf_geo.to_json(),
        file_name=f"Geologia_SGC_{slug}.geojson",
        mime="application/json", width="stretch", key=f"dl_geodyn_gjson_{slug}",
    )

