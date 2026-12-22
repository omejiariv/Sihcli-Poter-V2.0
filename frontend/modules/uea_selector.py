# frontend/modules/uea_selector.py
"""
Fase 1 — Selector Universal de Unidad Espacial de Análisis (UEA)
para SIHCLI-POTER (Página de Biodiversidad y Servicios Ecosistémicos).

Unifica en un contrato estándar (`UEAContext`) todas las escalas posibles:
  1. Territorio Aleph activo (Departamento, Región, CAR, Municipio, AH/ZH/SZH/NSS1-3,
     Vereda, Corregimiento, Comuna, Barrio).
  2. Predio específico o Portafolio de Predios sobre `PrediosEjecutados.geojson`.
  3. Polígono propio cargado por el usuario (.geojson, .json, .kml, .gpkg, .zip Shapefile).
  4. Polígono dibujado interactivamente en el mapa (Folium Draw).

Incluye núcleo geométrico puro (sin dependencias de Streamlit) para pruebas CLI
y reutilización directa en los motores SEEA-EA (Fases 2 y 3).
"""

from __future__ import annotations

import io
import json
import os
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from typing import Any, Dict, List, Optional, Tuple

import geopandas as gpd
import pandas as pd
from shapely.geometry import MultiPolygon, Polygon, shape

URL_PREDIOS_EJECUTADOS = (
    "https://ldunpssoxvifemoyeuac.supabase.co/storage/v1/object/public/geojson/PrediosEjecutados.geojson"
)


# ==============================================================================
# 1. UTILIDADES GEOMÉTRICAS PURAS (REPARACIÓN, ÁREA, PERÍMETRO, BUFFER, KML/ZIP)
# ==============================================================================
def asegurar_gdf_poligonal_4326(gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """
    Limpia un GeoDataFrame: asigna/reproyecta a EPSG:4326, repara geometrías
    inválidas y conserva únicamente polígonos/multipolígonos con área positiva.
    """
    if gdf is None or gdf.empty:
        return gpd.GeoDataFrame(columns=["geometry"], geometry="geometry", crs="EPSG:4326")

    out = gdf.copy()
    if out.crs is None:
        out = out.set_crs(epsg=4326)
    elif out.crs.to_epsg() != 4326:
        out = out.to_crs(epsg=4326)

    out = out[out.geometry.notnull() & (~out.geometry.is_empty)].copy()
    if out.empty:
        return gpd.GeoDataFrame(columns=["geometry"], geometry="geometry", crs="EPSG:4326")

    def _reparar_geom(geom: Any) -> Any:
        try:
            if not geom.is_valid:
                try:
                    from shapely import make_valid
                    geom = make_valid(geom)
                except Exception:
                    geom = geom.buffer(0)
            if geom.geom_type in ("Polygon", "MultiPolygon"):
                return geom
            if geom.geom_type == "GeometryCollection":
                polys = [g for g in geom.geoms if g.geom_type in ("Polygon", "MultiPolygon") and not g.is_empty]
                if len(polys) == 1:
                    return polys[0]
                if len(polys) > 1:
                    flat = []
                    for p in polys:
                        if p.geom_type == "Polygon":
                            flat.append(p)
                        else:
                            flat.extend(list(p.geoms))
                    return MultiPolygon(flat)
            return None
        except Exception:
            return None

    out["geometry"] = out.geometry.apply(_reparar_geom)
    out = out[out.geometry.notnull() & (~out.geometry.is_empty)].copy()
    return out.reset_index(drop=True)


def calcular_metricas_geometria(gdf_4326: gpd.GeoDataFrame) -> Dict[str, float]:
    """Calcula área (ha), perímetro (km) y centroide (lat, lon) en proyección métrica."""
    if gdf_4326 is None or gdf_4326.empty:
        return {"area_ha": 0.0, "perimetro_km": 0.0, "lat": 6.25184, "lon": -75.56359}

    try:
        # Proyección oficial Colombia MAGNA-SIRGAS Origen Nacional (EPSG:9377) con fallback CEA
        try:
            g_metric = gdf_4326.to_crs(epsg=9377)
        except Exception:
            g_metric = gdf_4326.to_crs("+proj=cea")

        union_m = g_metric.geometry.union_all()
        area_ha = float(union_m.area / 10000.0)
        perimetro_km = float(union_m.length / 1000.0)

        pt_wgs = gpd.GeoSeries([union_m.centroid], crs=g_metric.crs).to_crs(epsg=4326).iloc[0]
        return {
            "area_ha": round(area_ha, 3),
            "perimetro_km": round(perimetro_km, 3),
            "lat": round(float(pt_wgs.y), 6),
            "lon": round(float(pt_wgs.x), 6),
        }
    except Exception:
        return {"area_ha": 0.0, "perimetro_km": 0.0, "lat": 6.25184, "lon": -75.56359}


def construir_buffer_paisaje(
    gdf_4326: gpd.GeoDataFrame,
    buffer_m: float,
) -> Optional[gpd.GeoDataFrame]:
    """Construye el anillo de contexto paisajístico en EPSG:4326 (para conectividad dPC)."""
    if gdf_4326 is None or gdf_4326.empty or buffer_m <= 0:
        return None
    try:
        g_9377 = gdf_4326.to_crs(epsg=9377)
        poly_buf = g_9377.geometry.union_all().buffer(float(buffer_m))
        return gpd.GeoDataFrame(geometry=[poly_buf], crs="EPSG:9377").to_crs(epsg=4326)
    except Exception:
        return None


def sugerir_buffer_paisaje_m(tipo_uea: str, nivel_escala: str, area_ha: float) -> float:
    """Sugiere el radio del anillo de paisaje circundante según la escala de la UEA."""
    esc = str(nivel_escala or "").upper()
    if tipo_uea in ("predio_individual", "portafolio_predios", "archivo_cargado", "poligono_dibujado"):
        if area_ha <= 500.0:
            return 2000.0
        if area_ha <= 3000.0:
            return 3000.0
        return 0.0
    if any(k in esc for k in ("BARRIO", "VEREDA", "CORREGIMIENTO", "COMUNA")) or (0 < area_ha <= 2500.0):
        return 2000.0
    return 0.0


def inferir_regimen_preliminar(tipo_uea: str, nivel_escala: str, area_ha: float) -> str:
    """Clasificación preliminar del régimen (Fase 2 lo refina con % urbano real del raster)."""
    esc = str(nivel_escala or "").upper()
    if any(k in esc for k in ("BARRIO", "COMUNA")):
        return "urbano"
    if any(k in esc for k in ("CORREGIMIENTO",)):
        return "periurbano"
    if tipo_uea in ("predio_individual", "portafolio_predios"):
        return "rural"
    return "rural"


def _parsear_kml_fallback(kml_bytes: bytes) -> gpd.GeoDataFrame:
    """Parser XML ligero para polígonos KML si GDAL/Fiona no tiene habilitado el driver KML."""
    root = ET.fromstring(kml_bytes)
    geoms: List[Polygon] = []
    nombres: List[str] = []

    def _local_tag(tag: str) -> str:
        return tag.split("}", 1)[-1] if "}" in tag else tag

    for elem in root.iter():
        if _local_tag(elem.tag) == "Placemark":
            nom = ""
            for child in elem:
                if _local_tag(child.tag) == "name" and child.text:
                    nom = child.text.strip()
                    break
            for sub in elem.iter():
                if _local_tag(sub.tag) == "Polygon":
                    outer_coords = None
                    for c_el in sub.iter():
                        if _local_tag(c_el.tag) == "coordinates" and c_el.text:
                            pts = []
                            for tok in c_el.text.strip().split():
                                partes = tok.split(",")
                                if len(partes) >= 2:
                                    pts.append((float(partes[0]), float(partes[1])))
                            if len(pts) >= 3:
                                outer_coords = pts
                                break
                    if outer_coords:
                        geoms.append(Polygon(outer_coords))
                        nombres.append(nom or f"Poligono_KML_{len(geoms)}")

    if not geoms:
        return gpd.GeoDataFrame(columns=["nombre", "geometry"], geometry="geometry", crs="EPSG:4326")
    return gpd.GeoDataFrame({"nombre": nombres, "geometry": geoms}, geometry="geometry", crs="EPSG:4326")


def cargar_poligono_desde_archivo(
    file_bytes: bytes,
    filename: str,
) -> Tuple[gpd.GeoDataFrame, Optional[str]]:
    """
    Carga un polígono o conjunto de polígonos desde:
      - .geojson / .json
      - .kml
      - .gpkg
      - .zip (Shapefile comprimido con .shp/.dbf/.shx/.prj)
    Retorna (gdf_limpio_4326, error_msg).
    """
    ext = os.path.splitext(filename.lower())[1]
    try:
        if ext in (".geojson", ".json"):
            gdf = gpd.read_file(io.BytesIO(file_bytes))
        elif ext == ".gpkg":
            with tempfile.TemporaryDirectory() as tmpdir:
                p = os.path.join(tmpdir, "uea.gpkg")
                with open(p, "wb") as f:
                    f.write(file_bytes)
                gdf = gpd.read_file(p)
        elif ext == ".zip":
            with tempfile.TemporaryDirectory() as tmpdir:
                with zipfile.ZipFile(io.BytesIO(file_bytes)) as zf:
                    zf.extractall(tmpdir)
                shp_files = []
                for root_dir, _, files in os.walk(tmpdir):
                    for fn in files:
                        if fn.lower().endswith(".shp") and not fn.startswith("._"):
                            shp_files.append(os.path.join(root_dir, fn))
                if not shp_files:
                    return gpd.GeoDataFrame(), "El archivo .zip no contiene ningún archivo .shp válido."
                gdf = gpd.read_file(shp_files[0])
        elif ext == ".kml":
            try:
                gdf = gpd.read_file(io.BytesIO(file_bytes), driver="KML")
            except Exception:
                gdf = _parsear_kml_fallback(file_bytes)
        else:
            return gpd.GeoDataFrame(), f"Formato '{ext}' no soportado. Usa .geojson, .kml, .gpkg o .zip (Shapefile)."

        gdf_ok = asegurar_gdf_poligonal_4326(gdf)
        if gdf_ok.empty:
            return gdf_ok, "El archivo se leyó correctamente pero no contiene polígonos válidos."
        return gdf_ok, None
    except Exception as exc:
        return gpd.GeoDataFrame(), f"Error leyendo '{filename}': {exc}"


def parsear_dibujos_folium(all_drawings: Optional[List[Dict[str, Any]]]) -> gpd.GeoDataFrame:
    """Convierte la lista `all_drawings` de `st_folium` (Folium Draw) a GeoDataFrame EPSG:4326."""
    if not all_drawings:
        return gpd.GeoDataFrame(columns=["nombre", "geometry"], geometry="geometry", crs="EPSG:4326")

    geoms = []
    nombres = []
    for idx, feat in enumerate(all_drawings, start=1):
        geom_dict = feat.get("geometry") if isinstance(feat, dict) else None
        if not geom_dict:
            continue
        try:
            g = shape(geom_dict)
            if g.geom_type in ("Polygon", "MultiPolygon") and not g.is_empty:
                geoms.append(g)
                nombres.append(f"Polígono dibujado #{idx}")
        except Exception:
            continue

    if not geoms:
        return gpd.GeoDataFrame(columns=["nombre", "geometry"], geometry="geometry", crs="EPSG:4326")

    gdf = gpd.GeoDataFrame({"nombre": nombres, "geometry": geoms}, geometry="geometry", crs="EPSG:4326")
    return asegurar_gdf_poligonal_4326(gdf)


def construir_contexto_uea(
    gdf_unidades: gpd.GeoDataFrame,
    nombre: str,
    tipo_uea: str,
    nivel_escala: str,
    buffer_paisaje_m: Optional[float] = None,
    metadatos: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Construye el objeto contractual `UEAContext` que consumen las Fases 2, 3 y 4.
    """
    gdf_u = asegurar_gdf_poligonal_4326(gdf_unidades)
    if gdf_u.empty:
        return {
            "valido": False,
            "nombre": str(nombre),
            "tipo_uea": tipo_uea,
            "nivel_escala": str(nivel_escala),
            "regimen_sugerido": "rural",
            "area_ha": 0.0,
            "perimetro_km": 0.0,
            "centroide_lat": 6.25184,
            "centroide_lon": -75.56359,
            "n_unidades": 0,
            "buffer_paisaje_m": 0.0,
            "gdf_uea": gdf_u,
            "gdf_unidades": gdf_u,
            "gdf_buffer_paisaje": None,
            "metadatos": metadatos or {},
        }

    # Calcular área individual de cada unidad (clave para portafolios de predios)
    try:
        gdf_u["area_unidad_ha"] = (gdf_u.to_crs(epsg=9377).geometry.area / 10000.0).round(3)
    except Exception:
        gdf_u["area_unidad_ha"] = (gdf_u.to_crs("+proj=cea").geometry.area / 10000.0).round(3)

    union_geom = gdf_u.geometry.union_all()
    gdf_union = gpd.GeoDataFrame({"nombre": [str(nombre)], "geometry": [union_geom]}, crs="EPSG:4326")
    metricas = calcular_metricas_geometria(gdf_union)

    buf_m = (
        float(buffer_paisaje_m)
        if buffer_paisaje_m is not None
        else sugerir_buffer_paisaje_m(tipo_uea, nivel_escala, metricas["area_ha"])
    )
    gdf_buf = construir_buffer_paisaje(gdf_union, buf_m) if buf_m > 0 else None

    return {
        "valido": True,
        "nombre": str(nombre),
        "tipo_uea": tipo_uea,
        "nivel_escala": str(nivel_escala),
        "regimen_sugerido": inferir_regimen_preliminar(tipo_uea, nivel_escala, metricas["area_ha"]),
        "area_ha": metricas["area_ha"],
        "perimetro_km": metricas["perimetro_km"],
        "centroide_lat": metricas["lat"],
        "centroide_lon": metricas["lon"],
        "n_unidades": int(len(gdf_u)),
        "buffer_paisaje_m": float(buf_m),
        "gdf_uea": gdf_union,
        "gdf_unidades": gdf_u,
        "gdf_buffer_paisaje": gdf_buf,
        "metadatos": metadatos or {},
    }


def preparar_catalogo_predios(gdf_predios: gpd.GeoDataFrame) -> Tuple[gpd.GeoDataFrame, Dict[str, Optional[str]]]:
    """
    Normaliza el catálogo de `PrediosEjecutados.geojson` detectando dinámicamente
    las columnas de nombre, municipio, cuenca y entidad, y genera etiquetas únicas.
    """
    gdf_p = asegurar_gdf_poligonal_4326(gdf_predios)
    cols_map: Dict[str, Optional[str]] = {"nombre": None, "municipio": None, "cuenca": None, "entidad": None}
    if gdf_p.empty:
        return gdf_p, cols_map

    cols_lower = {c.lower(): c for c in gdf_p.columns}
    for cand in ("nombre_pre", "predio", "nombre", "nom_predio", "finca"):
        if cand in cols_lower:
            cols_map["nombre"] = cols_lower[cand]
            break
    for cand in ("mpio_nombr", "municipio", "mpio_cnmbr", "mpio"):
        if cand in cols_lower:
            cols_map["municipio"] = cols_lower[cand]
            break
    for cand in ("cuenca", "subcuenca", "microcuenca", "szh"):
        if cand in cols_lower:
            cols_map["cuenca"] = cols_lower[cand]
            break
    for cand in ("entidad", "aliado", "propietario", "convenio"):
        if cand in cols_lower:
            cols_map["entidad"] = cols_lower[cand]
            break

    try:
        gdf_p["_area_ha"] = (gdf_p.to_crs(epsg=9377).geometry.area / 10000.0).round(2)
    except Exception:
        gdf_p["_area_ha"] = (gdf_p.to_crs("+proj=cea").geometry.area / 10000.0).round(2)

    etiquetas: List[str] = []
    for idx, row in gdf_p.iterrows():
        nom = str(row[cols_map["nombre"]]).strip() if cols_map["nombre"] and pd.notna(row[cols_map["nombre"]]) else f"Predio #{idx + 1}"
        mpio = str(row[cols_map["municipio"]]).strip() if cols_map["municipio"] and pd.notna(row[cols_map["municipio"]]) else ""
        ha_val = row["_area_ha"]
        etq = f"#{idx + 1} · {nom}"
        if mpio:
            etq += f" ({mpio})"
        etq += f" — {ha_val:,.1f} ha"
        etiquetas.append(etq)

    gdf_p["_etiqueta_uea"] = etiquetas
    return gdf_p, cols_map


# ==============================================================================
# 2. COMPONENTE INTERACTIVO EN STREAMLIT (`render_selector_uea`)
# ==============================================================================
def _cargar_predios_supabase_cached() -> gpd.GeoDataFrame:
    import requests
    import streamlit as st

    @st.cache_data(ttl=86400, show_spinner=False, max_entries=1)
    def _fetch() -> gpd.GeoDataFrame:
        try:
            r = requests.get(URL_PREDIOS_EJECUTADOS, timeout=25)
            if r.status_code == 200:
                return asegurar_gdf_poligonal_4326(gpd.read_file(io.BytesIO(r.content)))
        except Exception:
            pass
        return gpd.GeoDataFrame(columns=["geometry"], geometry="geometry", crs="EPSG:4326")

    return _fetch()


def render_selector_uea(
    gdf_aleph: Optional[gpd.GeoDataFrame],
    nombre_aleph: str,
    nivel_aleph: str,
    gdf_predios_externo: Optional[gpd.GeoDataFrame] = None,
    key_prefix: str = "uea",
) -> Dict[str, Any]:
    """
    Renderiza el Selector Universal de Unidad Espacial de Análisis (UEA) y
    guarda el resultado contractual en `st.session_state['bio_uea_context']`.
    """
    import streamlit as st

    st.markdown("#### 🎯 Unidad Espacial de Análisis (UEA Multiescala)")
    modos = [
        f"🗺️ Territorio Aleph ({nombre_aleph})",
        "🏡 Predio o Portafolio (Catálogo)",
        "📂 Cargar Polígono (.geojson / .kml / .zip)",
        "✏️ Dibujar Polígono en Mapa",
    ]
    modo_sel = st.radio(
        "Define qué unidad territorial o predial deseas diagnosticar y valorar:",
        modos,
        horizontal=True,
        key=f"{key_prefix}_modo_radio",
    )

    uea_ctx: Optional[Dict[str, Any]] = None

    # --------------------------------------------------------------------------
    # MODO 1: TERRITORIO ALEPH ACTIVO (MUNICIPIO, CUENCA, VEREDA, BARRIO, ETC.)
    # --------------------------------------------------------------------------
    if modo_sel == modos[0]:
        if gdf_aleph is not None and not gdf_aleph.empty:
            uea_ctx = construir_contexto_uea(
                gdf_unidades=gdf_aleph,
                nombre=str(nombre_aleph),
                tipo_uea="territorio_aleph",
                nivel_escala=str(nivel_aleph),
                metadatos={"origen": "Aleph"},
            )
        else:
            st.warning(f"⚠️ No se encontró el polígono activo de Aleph para **{nombre_aleph}**.")

    # --------------------------------------------------------------------------
    # MODO 2: 1 PREDIO O CONJUNTO / PORTAFOLIO DE PREDIOS (PrediosEjecutados)
    # --------------------------------------------------------------------------
    elif modo_sel == modos[1]:
        gdf_raw = (
            gdf_predios_externo
            if (gdf_predios_externo is not None and not gdf_predios_externo.empty)
            else _cargar_predios_supabase_cached()
        )
        gdf_cat, cols_map = preparar_catalogo_predios(gdf_raw)

        if gdf_cat.empty:
            st.warning("⚠️ No se pudo cargar el catálogo de predios desde Supabase.")
        else:
            c_f1, c_f2, c_f3 = st.columns([1.2, 1.2, 1.2])
            gdf_filtrado = gdf_cat.copy()

            with c_f1:
                solo_en_aleph = st.checkbox(
                    f"Filtrar predios dentro de {nombre_aleph}",
                    value=bool(gdf_aleph is not None and not gdf_aleph.empty),
                    key=f"{key_prefix}_pred_en_aleph",
                )
            if solo_en_aleph and gdf_aleph is not None and not gdf_aleph.empty:
                try:
                    z_4326 = asegurar_gdf_poligonal_4326(gdf_aleph)
                    union_z = z_4326.geometry.union_all()
                    gdf_filtrado = gdf_filtrado[gdf_filtrado.geometry.intersects(union_z)].copy()
                except Exception:
                    pass

            with c_f2:
                if cols_map["municipio"] and not gdf_filtrado.empty:
                    mpios = sorted(gdf_filtrado[cols_map["municipio"]].dropna().astype(str).unique().tolist())
                    mpio_sel = st.selectbox(
                        "Filtrar por municipio:",
                        ["Todos"] + mpios,
                        key=f"{key_prefix}_pred_mpio",
                    )
                    if mpio_sel != "Todos":
                        gdf_filtrado = gdf_filtrado[
                            gdf_filtrado[cols_map["municipio"]].astype(str) == mpio_sel
                        ].copy()

            with c_f3:
                if cols_map["entidad"] and not gdf_filtrado.empty:
                    ents = sorted(gdf_filtrado[cols_map["entidad"]].dropna().astype(str).unique().tolist())
                    ent_sel = st.selectbox(
                        "Filtrar por entidad / aliado:",
                        ["Todas"] + ents,
                        key=f"{key_prefix}_pred_ent",
                    )
                    if ent_sel != "Todas":
                        gdf_filtrado = gdf_filtrado[
                            gdf_filtrado[cols_map["entidad"]].astype(str) == ent_sel
                        ].copy()

            if gdf_filtrado.empty:
                st.info("No hay predios que coincidan con el filtro actual. Desmarca el filtro espacial o amplía el municipio.")
            else:
                alcance_pred = st.radio(
                    "Modo de selección predial:",
                    [
                        "Seleccionar 1 predio o varios manualmente",
                        f"Analizar el portafolio completo filtrado ({len(gdf_filtrado)} predios)",
                    ],
                    horizontal=True,
                    key=f"{key_prefix}_pred_alcance",
                )

                if alcance_pred.startswith("Analizar el portafolio"):
                    gdf_sel = gdf_filtrado.copy()
                else:
                    opciones = gdf_filtrado["_etiqueta_uea"].tolist()
                    defecto = opciones[:1] if opciones else []
                    sel_etqs = st.multiselect(
                        f"Elige 1 predio o un conjunto de predios ({len(opciones)} disponibles):",
                        options=opciones,
                        default=defecto,
                        key=f"{key_prefix}_pred_multi",
                    )
                    gdf_sel = gdf_filtrado[gdf_filtrado["_etiqueta_uea"].isin(sel_etqs)].copy()

                if not gdf_sel.empty:
                    n_p = len(gdf_sel)
                    if n_p == 1:
                        nom_col = cols_map["nombre"]
                        nom_u = (
                            str(gdf_sel[nom_col].iloc[0]).strip()
                            if nom_col and pd.notna(gdf_sel[nom_col].iloc[0])
                            else gdf_sel["_etiqueta_uea"].iloc[0]
                        )
                        tipo_u = "predio_individual"
                        esc_u = "Predio"
                        nombre_u = f"Predio: {nom_u}"
                    else:
                        tipo_u = "portafolio_predios"
                        esc_u = "Portafolio Predial"
                        nombre_u = f"Portafolio ({n_p} predios · {nombre_aleph})"

                    uea_ctx = construir_contexto_uea(
                        gdf_unidades=gdf_sel,
                        nombre=nombre_u,
                        tipo_uea=tipo_u,
                        nivel_escala=esc_u,
                        metadatos={
                            "origen": "PrediosEjecutados.geojson",
                            "n_predios": n_p,
                            "predios_lista": gdf_sel["_etiqueta_uea"].tolist()[:25],
                        },
                    )
                else:
                    st.info("Selecciona al menos un predio para construir la UEA.")

    # --------------------------------------------------------------------------
    # MODO 3: CARGAR POLÍGONO PROPIO (.geojson, .kml, .gpkg, .zip Shapefile)
    # --------------------------------------------------------------------------
    elif modo_sel == modos[2]:
        c_up1, c_up2 = st.columns([2, 1.2])
        with c_up1:
            up_geo = st.file_uploader(
                "Sube un predio, conjunto de predios o microcuenca:",
                type=["geojson", "json", "kml", "gpkg", "zip"],
                key=f"{key_prefix}_file_uploader",
            )
        with c_up2:
            nom_custom = st.text_input(
                "Nombre de la UEA (opcional):",
                value="",
                placeholder="Ej. Finca La Pradera / Corredor Sur",
                key=f"{key_prefix}_custom_name",
            )

        if up_geo is not None:
            gdf_up, err_up = cargar_poligono_desde_archivo(up_geo.getvalue(), up_geo.name)
            if err_up:
                st.error(err_up)
            else:
                nombre_final = nom_custom.strip() or os.path.splitext(up_geo.name)[0]
                esc_up = "Predio" if len(gdf_up) == 1 else "Portafolio Predial"
                uea_ctx = construir_contexto_uea(
                    gdf_unidades=gdf_up,
                    nombre=nombre_final,
                    tipo_uea="archivo_cargado",
                    nivel_escala=esc_up,
                    metadatos={"origen": f"Archivo cargado ({up_geo.name})"},
                )
        else:
            st.info("Carga un archivo geoespacial para evaluar cualquier predio, finca, vereda o polígono propio.")

    # --------------------------------------------------------------------------
    # MODO 4: DIBUJAR POLÍGONO INTERACTIVAMENTE EN MAPA (FOLIUM DRAW)
    # --------------------------------------------------------------------------
    else:
        import folium
        from folium.plugins import Draw
        from streamlit_folium import st_folium

        c_lat, c_lon = 6.25184, -75.56359
        if gdf_aleph is not None and not gdf_aleph.empty:
            m_al = calcular_metricas_geometria(asegurar_gdf_poligonal_4326(gdf_aleph))
            c_lat, c_lon = m_al["lat"], m_al["lon"]

        st.caption(
            "Usa las herramientas de polígono o rectángulo en la esquina superior izquierda del mapa "
            "para delimitar uno o varios predios/parches."
        )
        m_draw = folium.Map(location=[c_lat, c_lon], zoom_start=13, tiles=None)
        folium.TileLayer(
            tiles="https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
            attr="Esri",
            name="Satélite",
            control=True,
        ).add_to(m_draw)
        folium.TileLayer("OpenStreetMap", name="Calles (OSM)", control=True).add_to(m_draw)

        if gdf_aleph is not None and not gdf_aleph.empty:
            z_al = asegurar_gdf_poligonal_4326(gdf_aleph)
            folium.GeoJson(
                z_al[["geometry"]].to_json(),
                name=f"Referencia: {nombre_aleph}",
                style_function=lambda x: {
                    "fillColor": "transparent",
                    "color": "#f59e0b",
                    "weight": 2.0,
                    "dashArray": "5, 4",
                },
            ).add_to(m_draw)

        Draw(
            export=False,
            draw_options={
                "polyline": False,
                "circle": False,
                "circlemarker": False,
                "marker": False,
                "polygon": {"allowIntersection": False, "showArea": True},
                "rectangle": True,
            },
            edit_options={"edit": True, "remove": True},
        ).add_to(m_draw)
        folium.LayerControl(collapsed=True).add_to(m_draw)

        out_draw = st_folium(
            m_draw,
            width=None,
            use_container_width=True,
            height=430,
            returned_objects=["all_drawings"],
            key=f"{key_prefix}_folium_draw",
        )

        drawings = (out_draw or {}).get("all_drawings") or []
        if drawings:
            st.session_state[f"{key_prefix}_saved_drawings"] = drawings
        drawings_activos = st.session_state.get(f"{key_prefix}_saved_drawings", [])

        nom_draw = st.text_input(
            "Nombre del polígono dibujado:",
            value=f"Polígono en {nombre_aleph}",
            key=f"{key_prefix}_draw_name",
        )

        gdf_draw = parsear_dibujos_folium(drawings_activos)
        if not gdf_draw.empty:
            uea_ctx = construir_contexto_uea(
                gdf_unidades=gdf_draw,
                nombre=nom_draw.strip() or "Polígono dibujado",
                tipo_uea="poligono_dibujado",
                nivel_escala="Predio" if len(gdf_draw) == 1 else "Portafolio Predial",
                metadatos={"origen": "Dibujo interactivo en mapa"},
            )
        else:
            st.info("Dibuja al menos un polígono o rectángulo en el mapa para activar la UEA.")

    # --------------------------------------------------------------------------
    # BARRA DE RESUMEN Y AJUSTE DE ANILLO PAISAJÍSTICO (CONECTIVIDAD dPC)
    # --------------------------------------------------------------------------
    if uea_ctx and uea_ctx["valido"]:
        with st.expander("⚙️ Configuración del Anillo de Contexto Paisajístico (para Conectividad dPC)", expanded=False):
            buf_def = int(uea_ctx["buffer_paisaje_m"])
            buf_user = st.slider(
                "Radio de contexto paisajístico alrededor de la UEA (metros, 0 = solo interior UEA):",
                min_value=0,
                max_value=5000,
                value=buf_def,
                step=500,
                help=(
                    "Para predios, barrios o veredas, un buffer de 2.000 m permite medir "
                    "el papel puente (dPC_connector) de la UEA respecto a los bosques vecinos."
                ),
                key=f"{key_prefix}_buffer_slider_{uea_ctx['tipo_uea']}",
            )
            if float(buf_user) != float(uea_ctx["buffer_paisaje_m"]):
                uea_ctx = construir_contexto_uea(
                    gdf_unidades=uea_ctx["gdf_unidades"],
                    nombre=uea_ctx["nombre"],
                    tipo_uea=uea_ctx["tipo_uea"],
                    nivel_escala=uea_ctx["nivel_escala"],
                    buffer_paisaje_m=float(buf_user),
                    metadatos=uea_ctx["metadatos"],
                )

        k1, k2, k3, k4, k5 = st.columns(5)
        k1.metric("UEA Activa", uea_ctx["nivel_escala"], f"{uea_ctx['n_unidades']} unidad(es)")
        k2.metric("Área Exacta", f"{uea_ctx['area_ha']:,.2f} ha")
        k3.metric("Perímetro", f"{uea_ctx['perimetro_km']:,.2f} km")
        k4.metric("Anillo Paisaje (dPC)", f"{uea_ctx['buffer_paisaje_m']:,.0f} m" if uea_ctx["buffer_paisaje_m"] > 0 else "Solo UEA")
        k5.metric("Centroide WGS84", f"{uea_ctx['centroide_lat']:.4f}", f"Lon {uea_ctx['centroide_lon']:.4f}")

        st.session_state["bio_uea_context"] = uea_ctx
        return uea_ctx

    return construir_contexto_uea(
        gdf_unidades=gpd.GeoDataFrame(columns=["geometry"], geometry="geometry", crs="EPSG:4326"),
        nombre=str(nombre_aleph),
        tipo_uea="invalido",
        nivel_escala=str(nivel_aleph),
    )


# ==============================================================================
# 3. AUTODIAGNÓSTICO LOCAL (GEOJSON, KML, DIBUJO FOLIUM Y PORTAFOLIO PREDIAL)
# ==============================================================================
def _ejecutar_benchmark_uea() -> None:
    print("Ejecutando autodiagnóstico de uea_selector.py (Fase 1)...")

    # 1. Portafolio sintético de 2 predios en Guarne / Oriente Antioqueño
    p1 = Polygon([(-75.445, 6.280), (-75.440, 6.280), (-75.440, 6.285), (-75.445, 6.285)])
    p2 = Polygon([(-75.435, 6.282), (-75.431, 6.282), (-75.431, 6.286), (-75.435, 6.286)])
    gdf_pred = gpd.GeoDataFrame(
        {
            "nombre_pre": ["Finca La Honda", "Reserva El Robledal"],
            "mpio_nombr": ["Guarne", "Guarne"],
            "entidad": ["CuencaVerde", "CuencaVerde"],
            "geometry": [p1, p2],
        },
        crs="EPSG:4326",
    )

    cat, cmap = preparar_catalogo_predios(gdf_pred)
    ctx_port = construir_contexto_uea(
        gdf_unidades=cat,
        nombre="Portafolio Guarne (2 predios)",
        tipo_uea="portafolio_predios",
        nivel_escala="Portafolio Predial",
    )
    print(
        f"  [Test 1 - Portafolio]  Válido={ctx_port['valido']} | Unidades={ctx_port['n_unidades']} "
        f"| Área={ctx_port['area_ha']} ha | Buffer={ctx_port['buffer_paisaje_m']} m | Cols={cmap}"
    )

    # 2. Carga desde GeoJSON en bytes
    gj_bytes = gdf_pred.iloc[[0]].to_json().encode("utf-8")
    gdf_gj, err_gj = cargar_poligono_desde_archivo(gj_bytes, "predio_test.geojson")
    assert err_gj is None and len(gdf_gj) == 1
    print(f"  [Test 2 - GeoJSON]     Leído OK ({len(gdf_gj)} polígono)")

    # 3. Carga desde KML en bytes (parser fallback XML)
    kml_demo = b"""<?xml version="1.0" encoding="UTF-8"?>
    <kml xmlns="http://www.opengis.net/kml/2.2">
      <Document><Placemark><name>Predio KML</name>
        <Polygon><outerBoundaryIs><LinearRing><coordinates>
          -75.56,6.25,0 -75.55,6.25,0 -75.55,6.26,0 -75.56,6.26,0 -75.56,6.25,0
        </coordinates></LinearRing></outerBoundaryIs></Polygon>
      </Placemark></Document>
    </kml>"""
    gdf_kml, err_kml = cargar_poligono_desde_archivo(kml_demo, "finca.kml")
    assert err_kml is None and len(gdf_kml) == 1
    m_kml = calcular_metricas_geometria(gdf_kml)
    print(f"  [Test 3 - KML]         Leído OK | Área={m_kml['area_ha']} ha | Centroide=({m_kml['lat']}, {m_kml['lon']})")

    # 4. Conversión de dibujos Folium Draw
    draw_demo = [
        {
            "type": "Feature",
            "geometry": {
                "type": "Polygon",
                "coordinates": [[[-75.58, 6.24], [-75.575, 6.24], [-75.575, 6.245], [-75.58, 6.245], [-75.58, 6.24]]],
            },
        }
    ]
    gdf_dr = parsear_dibujos_folium(draw_demo)
    assert len(gdf_dr) == 1
    print(f"  [Test 4 - Folium Draw] Convertido OK | Área={calcular_metricas_geometria(gdf_dr)['area_ha']} ha")
    print("Autodiagnóstico Fase 1 completado con éxito.")


if __name__ == "__main__":
    _ejecutar_benchmark_uea()