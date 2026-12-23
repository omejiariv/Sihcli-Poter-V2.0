# frontend/modules/fractal_map_viewer.py
"""
Fase 5C+ — Visor Cartográfico Interactivo con Pantalla Completa para la Fractaloteca
Territorial y Natural (SIHCLI-POTER).

Capacidades:
  - Fondos cartográficos intercambiables (100% gratuitos, sin API Key):
      * Satelital (Esri World Imagery)
      * OpenStreetMap (toponimia urbana y quebradas)
      * Mapa Claro (Esri World Gray Canvas — resalta redes fractales sin marcas de agua)
      * Topográfico (OpenTopoMap — curvas de nivel y relieve)
      * Ortofoto Medellín 2024 (10 cm — WMS oficial GeoMedellín con autodescubrimiento de capa)
      * Relieve LiDAR Medellín (Iluminación — WMS oficial GeoMedellín)
  - Capas territoriales y ambientales superpuestas (Supabase + GeoMedellín):
      * Polígono Activo de Aleph (cuenca, barrio, vereda o municipio)
      * Red Fractal Vectorizada (segmentos coloreados por Orden Horton-Strahler + nodos)
      * Predios Conservación / Ejecutados (Supabase `PrediosEjecutados.geojson`)
      * Predios Adquiridos Antioquia Art. 111 Ley 99/1993 (`PREDIOS_ADQUIRIDOS_ANTIOQUIA_optimizado.geojson`)
      * Áreas Protegidas de Antioquia — SIDAP (`AreasProtegidasSIDAP.json`)
      * Capas WMS oficiales del Distrito de Medellín (Restauración/Protección Ambiental,
        Predios con Beneficio Tributario e Intervenciones Recurso Hídrico)
      * Capa opcional de GeoJSON propio (p. ej. predios adquiridos del Distrito)
  - Pantalla Completa real:
      * Plugin nativo Folium Fullscreen `[ ⛶ ]` dentro del visor
      * Selector de altura ampliada (560 px / 820 px)
      * Descarga de Mapa Interactivo Pantalla Completa (`.HTML`)
"""

from __future__ import annotations

import html
import io
import json
import os
from typing import Any, Dict, List, Optional, Tuple

import geopandas as gpd
import numpy as np


# ==============================================================================
# 1. URLs OFICIALES DE SERVICIOS BASE Y CAPAS TERRITORIALES (SUPABASE / GEOMEDELLÍN)
# ==============================================================================
URL_PREDIOS_EJECUTADOS_SUPABASE = (
    "https://ldunpssoxvifemoyeuac.supabase.co/storage/v1/object/public/geojson/"
    "PrediosEjecutados.geojson"
)
URL_PREDIOS_ART111_ANTIOQUIA = (
    "https://ldunpssoxvifemoyeuac.supabase.co/storage/v1/object/public/geojson/"
    "Predios_Adquiridos_Antioquia_art111_L99.geojson"
)
URL_AREAS_PROTEGIDAS_SIDAP = (
    "https://ldunpssoxvifemoyeuac.supabase.co/storage/v1/object/public/geojson/"
    "AreasProtegidasSIDAP.json"
)

WMS_MEDELLIN_ORTOFOTO_2024 = (
    "https://www.medellin.gov.co/servidormapas/services/ServiciosImagen/"
    "Ortofoto_Medellin_2024/ImageServer/WMSServer"
)
WMS_MEDELLIN_RELIEVE_LIDAR = (
    "https://www.medellin.gov.co/servidormapas/services/ServiciosImagen/"
    "Modelo_digital_de_iluminacion_Medellin/ImageServer/WMSServer"
)
WMS_MEDELLIN_RESTAURACION = (
    "https://www.medellin.gov.co/servidormapas/services/ambiente_dllo_sost/"
    "VC_Restauracion_proteccion_ambiental/MapServer/WMSServer"
)
WMS_MEDELLIN_PREDIOS_BENEFICIO = (
    "https://www.medellin.gov.co/servidormapas/services/ambiente_dllo_sost/"
    "VC_Predios_catastrales_beneficio_tirbutario/MapServer/WMSServer"
)
WMS_MEDELLIN_INTERV_HIDRICO = (
    "https://www.medellin.gov.co/servidormapas/services/ambiente_dllo_sost/"
    "VA_Interv_Rec_Hidrico/MapServer/WMSServer"
)

COLORES_STRAHLER = {
    1: "#38bdf8",
    2: "#0284c7",
    3: "#1d4ed8",
    4: "#1e3a8a",
    5: "#0f172a",
}


def _esc(val: Any) -> str:
    return html.escape(str("" if val is None else val))


def _resolver_nombre_capa_wms(wms_url: str, default_name: str) -> str:
    """Obtiene el `<Layer><Name>` real del servicio WMS (evita pantallas grises con `layers='0'`)."""
    try:
        try:
            from modules import fractal_aleph_ingest as fai
        except ImportError:
            import fractal_aleph_ingest as fai
        nombres = fai.descubrir_capas_wms_medellin(wms_url, timeout=8)
        for nm in nombres:
            if nm and nm != "0":
                return nm
    except Exception:
        pass
    return default_name


def _normalizar_gdf_wgs84(gdf: Any) -> gpd.GeoDataFrame:
    """Normaliza cualquier GeoDataFrame a EPSG:4326 limpiando geometrías vacías."""
    if gdf is None or getattr(gdf, "empty", True):
        return gpd.GeoDataFrame()
    z = gdf.copy()
    z = z[z.geometry.notna() & (~z.geometry.is_empty)].copy()
    if z.empty:
        return gpd.GeoDataFrame()
    try:
        if z.crs is None:
            b = z.total_bounds
            if -85.0 <= b[0] <= -65.0 and -6.0 <= b[1] <= 16.0:
                z = z.set_crs(epsg=4326)
            elif b[0] > 3_500_000:
                z = z.set_crs(
                    "+proj=tmerc +lat_0=4.0 +lon_0=-73.0 +k=0.9992 +x_0=5000000 "
                    "+y_0=2000000 +ellps=GRS80 +units=m +no_defs"
                )
            else:
                z = z.set_crs(epsg=3116)
        if z.crs.to_epsg() != 4326:
            z = z.to_crs("+proj=longlat +datum=WGS84 +no_defs")
    except Exception:
        pass
    return z


def filtrar_predios_en_entorno(
    gdf_predios: Any,
    bbox_wgs84: Optional[Tuple[float, float, float, float]] = None,
    gdf_poligono: Any = None,
    margen_deg: float = 0.012,
    max_features: int = 350,
) -> gpd.GeoDataFrame:
    """
    Filtra una capa vectorial al entorno del polígono o BBox activo (+ ~1.3 km de margen)
    para mantener el mapa Folium ágil en Streamlit Cloud.
    """
    gp = _normalizar_gdf_wgs84(gdf_predios)
    if gp.empty:
        return gp

    if bbox_wgs84 is None and gdf_poligono is not None:
        g_poly = _normalizar_gdf_wgs84(gdf_poligono)
        if not g_poly.empty:
            b = g_poly.total_bounds
            bbox_wgs84 = (float(b[0]), float(b[1]), float(b[2]), float(b[3]))

    if bbox_wgs84 is not None:
        lon_min, lat_min, lon_max, lat_max = bbox_wgs84
        try:
            rec = gp.cx[
                lon_min - margen_deg : lon_max + margen_deg,
                lat_min - margen_deg : lat_max + margen_deg,
            ]
            if not rec.empty:
                gp = rec.copy()
            else:
                return gpd.GeoDataFrame()
        except Exception:
            pass

    if len(gp) > max_features:
        gp = gp.head(max_features).copy()
    return gp


def _construir_popup_atributos_html(row: Any, titulo_capa: str, color_hdr: str = "#065f46") -> str:
    """Construye una tabla compacta HTML con los atributos más informativos de la entidad."""
    campos_prio = [
        "nombre", "NOMBRE", "NOMBRE_AP", "NOM_AP", "categoria", "CATEGORIA", "CATEG_MAN",
        "predio", "PREDIO", "NOM_PREDIO", "NOMBRE_PREDIO", "NOM_PRE",
        "municipio", "MUNICIPIO", "MPIO", "vereda", "VEREDA", "barrio", "BARRIO",
        "propietario", "PROPIETARIO", "entidad", "ENTIDAD", "AUTORIDAD", "CAR", "programa", "PROGRAMA",
        "area_ha", "AREA_HA", "HECTAREAS", "hectareas", "area", "AREA", "AREA_OFIC",
        "cbml", "CBML", "matricula", "MATRICULA", "anio", "ANIO", "AÑO", "ACTO_ADM",
    ]
    cols_disp = [c for c in row.index if c != "geometry"]
    elegidas = [c for c in campos_prio if c in cols_disp]
    if len(elegidas) < 4:
        for c in cols_disp:
            if c not in elegidas:
                elegidas.append(c)
            if len(elegidas) >= 6:
                break

    filas = ""
    for col in elegidas[:8]:
        val = row.get(col)
        if val is None or str(val).strip() in ("", "nan", "None", "NaT"):
            continue
        filas += (
            f"<tr><td style='padding:2px 6px;color:#475569;font-weight:600;'>{_esc(col)}</td>"
            f"<td style='padding:2px 6px;color:#0f172a;'>{_esc(val)}</td></tr>"
        )
    if not filas:
        filas = "<tr><td style='padding:3px 6px;'>Entidad georreferenciada</td></tr>"
    return (
        f"<div style='font-family:Segoe UI,Arial,sans-serif;font-size:12px;min-width:200px;'>"
        f"<div style='font-weight:700;color:{color_hdr};border-bottom:1px solid #cbd5e1;padding-bottom:3px;margin-bottom:4px;'>"
        f"{_esc(titulo_capa)}</div>"
        f"<table style='border-collapse:collapse;'>{filas}</table></div>"
    )


def _limpiar_gdf_para_geojson(gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Convierte columnas no serializables (fechas, objetos) a texto para GeoJson limpio."""
    out = gdf.copy()
    for col in list(out.columns):
        if col == "geometry":
            continue
        if str(out[col].dtype).startswith(("datetime", "period", "category")):
            out[col] = out[col].astype(str)
    return out


# ==============================================================================
# 2. CONSTRUCTOR PRINCIPAL DEL MAPA FOLIUM INTERACTIVO (PANTALLA COMPLETA)
# ==============================================================================
def construir_mapa_fractal_folium(
    nombre_territorio: str = "Territorio Activo",
    gdf_poligono: Any = None,
    geojson_segmentos: Optional[Dict[str, Any]] = None,
    geojson_nodos: Optional[Dict[str, Any]] = None,
    bbox_wgs84: Optional[Tuple[float, float, float, float]] = None,
    gdf_predios_cuencaverde: Any = None,
    gdf_predios_art111: Any = None,
    gdf_areas_sidap: Any = None,
    gdf_predios_distrito_extra: Any = None,
    fondo_inicial: str = "Satelital (Esri)",
    incluir_wms_medellin: bool = True,
    color_acento: str = "#0f766e",
) -> Tuple[Any, Dict[str, Any]]:
    """
    Construye un mapa `folium.Map` completamente interactivo con fondos sin API Key,
    WMS oficiales de Medellín (autodescubrimiento de capas), Áreas Protegidas SIDAP,
    Predios Art. 111 Antioquia, Predios Conservación SIHCLI, Red Fractal y Fullscreen.
    """
    import folium
    from folium import plugins

    g_poly = _normalizar_gdf_wgs84(gdf_poligono)
    if bbox_wgs84 is None and not g_poly.empty:
        b = g_poly.total_bounds
        bbox_wgs84 = (float(b[0]), float(b[1]), float(b[2]), float(b[3]))

    if bbox_wgs84 is not None:
        lon_min, lat_min, lon_max, lat_max = bbox_wgs84
        lat_c = 0.5 * (lat_min + lat_max)
        lon_c = 0.5 * (lon_min + lon_max)
    else:
        lat_c, lon_c = 6.2442, -75.5812

    m = folium.Map(
        location=[lat_c, lon_c],
        zoom_start=13,
        tiles=None,
        control_scale=True,
        prefer_canvas=True,
    )

    # --- 1. Fondos Cartográficos Base (100% libres, sin API Key) ---
    folium.TileLayer(
        tiles="https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
        attr="Esri World Imagery",
        name="🛰️ Satelital (Esri World Imagery)",
        overlay=False,
        control=True,
        show=(fondo_inicial == "Satelital (Esri)"),
        max_zoom=19,
    ).add_to(m)

    folium.TileLayer(
        tiles="OpenStreetMap",
        name="🗺️ OpenStreetMap",
        overlay=False,
        control=True,
        show=(fondo_inicial == "OpenStreetMap"),
    ).add_to(m)

    folium.TileLayer(
        tiles="https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Light_Gray_Base/MapServer/tile/{z}/{y}/{x}",
        attr="Esri World Gray Canvas",
        name="⬜ Mapa Claro (Esri Gray Canvas)",
        overlay=False,
        control=True,
        show=(fondo_inicial == "Mapa Claro (Esri)"),
        max_zoom=16,
    ).add_to(m)

    folium.TileLayer(
        tiles="https://tile.opentopomap.org/{z}/{x}/{y}.png",
        attr="© OpenTopoMap (CC-BY-SA) · © OpenStreetMap",
        name="⛰️ Topográfico (OpenTopoMap)",
        overlay=False,
        control=True,
        show=(fondo_inicial == "Topográfico (OpenTopoMap)"),
        max_zoom=17,
    ).add_to(m)

    if incluir_wms_medellin:
        layer_orto = _resolver_nombre_capa_wms(WMS_MEDELLIN_ORTOFOTO_2024, "Ortofoto_Medellin_2024")
        layer_lidar = _resolver_nombre_capa_wms(WMS_MEDELLIN_RELIEVE_LIDAR, "Modelo_digital_de_iluminacion_Medellin")

        folium.WmsTileLayer(
            url=WMS_MEDELLIN_ORTOFOTO_2024,
            name="📸 Ortofoto Medellín 2024 (10 cm — GeoMedellín)",
            layers=layer_orto,
            fmt="image/png",
            transparent=False,
            version="1.3.0",
            attr="Alcaldía de Medellín — Ortofoto 2024 (CC BY-SA 4.0)",
            overlay=False,
            control=True,
            show=(fondo_inicial == "Ortofoto Medellín 2024 (10 cm)"),
        ).add_to(m)

        folium.WmsTileLayer(
            url=WMS_MEDELLIN_RELIEVE_LIDAR,
            name="🏔️ Relieve LiDAR Medellín (Iluminación — GeoMedellín)",
            layers=layer_lidar,
            fmt="image/png",
            transparent=False,
            version="1.3.0",
            attr="Alcaldía de Medellín — Modelo Digital de Iluminación LiDAR",
            overlay=False,
            control=True,
            show=(fondo_inicial == "Relieve LiDAR Medellín"),
        ).add_to(m)

    stats = {
        "disponible": True,
        "n_segmentos": 0,
        "n_nodos": 0,
        "n_predios_cuencaverde": 0,
        "n_predios_art111": 0,
        "n_areas_sidap": 0,
        "nombres_sidap": [],
        "n_predios_extra": 0,
    }

    # --- 2. Polígono Activo de Aleph ---
    if not g_poly.empty:
        fg_poly = folium.FeatureGroup(name=f"🔷 Polígono Aleph ({nombre_territorio})", show=True)
        folium.GeoJson(
            data=json.loads(_limpiar_gdf_para_geojson(g_poly).to_json()),
            style_function=lambda _: {
                "color": "#14b8a6",
                "weight": 3.0,
                "fillColor": "#14b8a6",
                "fillOpacity": 0.08,
                "dashArray": "6, 4",
            },
            tooltip=f"Territorio Activo: {nombre_territorio}",
        ).add_to(fg_poly)
        fg_poly.add_to(m)

    # --- 3. Áreas Protegidas de Antioquia (SIDAP — Supabase) ---
    g_sidap = filtrar_predios_en_entorno(
        gdf_areas_sidap, bbox_wgs84=bbox_wgs84, gdf_poligono=g_poly, margen_deg=0.025, max_features=120
    )
    if not g_sidap.empty:
        stats["n_areas_sidap"] = len(g_sidap)
        fg_sidap = folium.FeatureGroup(name=f"🛡️ Áreas Protegidas SIDAP ({len(g_sidap)})", show=True)
        for _, row in _limpiar_gdf_para_geojson(g_sidap).iterrows():
            geom = row.geometry
            if geom is None or geom.is_empty:
                continue
            popup_html = _construir_popup_atributos_html(row, "Área Protegida — SIDAP Antioquia", color_hdr="#047857")
            nom_ap = next(
                (str(row[c]) for c in ("NOMBRE", "nombre", "NOMBRE_AP", "NOM_AP") if c in row.index and str(row[c]).strip() not in ("", "nan", "None")),
                "Área Protegida SIDAP",
            )
            if nom_ap and nom_ap != "Área Protegida SIDAP" and nom_ap not in stats["nombres_sidap"]:
                stats["nombres_sidap"].append(nom_ap)
            folium.GeoJson(
                data={"type": "Feature", "geometry": geom.__geo_interface__, "properties": {}},
                style_function=lambda _: {
                    "color": "#059669",
                    "weight": 2.4,
                    "fillColor": "#10b981",
                    "fillOpacity": 0.16,
                    "dashArray": "8, 4",
                },
                popup=folium.Popup(popup_html, max_width=340),
                tooltip=f"🛡️ {nom_ap}",
            ).add_to(fg_sidap)
        fg_sidap.add_to(m)

    # --- 4. Predios Adquiridos Antioquia — Art. 111 Ley 99/1993 (Supabase) ---
    g_art111 = filtrar_predios_en_entorno(
        gdf_predios_art111, bbox_wgs84=bbox_wgs84, gdf_poligono=g_poly, margen_deg=0.015, max_features=350
    )
    if not g_art111.empty:
        stats["n_predios_art111"] = len(g_art111)
        fg_111 = folium.FeatureGroup(name=f"🏛️ Predios Art. 111 Antioquia ({len(g_art111)})", show=True)
        for _, row in _limpiar_gdf_para_geojson(g_art111).iterrows():
            geom = row.geometry
            if geom is None or geom.is_empty:
                continue
            popup_html = _construir_popup_atributos_html(row, "Predio Adquirido — Art. 111 (Antioquia)", color_hdr="#b45309")
            folium.GeoJson(
                data={"type": "Feature", "geometry": geom.__geo_interface__, "properties": {}},
                style_function=lambda _: {
                    "color": "#d97706",
                    "weight": 2.0,
                    "fillColor": "#f59e0b",
                    "fillOpacity": 0.32,
                },
                popup=folium.Popup(popup_html, max_width=320),
                tooltip="🏛️ Predio Art. 111 Antioquia (clic para detalles)",
            ).add_to(fg_111)
        fg_111.add_to(m)

    # --- 5. Predios Conservación / Ejecutados (Supabase PrediosEjecutados.geojson) ---
    gp_cv = filtrar_predios_en_entorno(gdf_predios_cuencaverde, bbox_wgs84=bbox_wgs84, gdf_poligono=g_poly)
    if not gp_cv.empty:
        stats["n_predios_cuencaverde"] = len(gp_cv)
        fg_cv = folium.FeatureGroup(name=f"🌿 Predios Conservación / Ejecutados ({len(gp_cv)})", show=True)
        for _, row in _limpiar_gdf_para_geojson(gp_cv).iterrows():
            geom = row.geometry
            if geom is None or geom.is_empty:
                continue
            popup_html = _construir_popup_atributos_html(row, "Predio de Conservación / Ejecutado", color_hdr="#15803d")
            folium.GeoJson(
                data={"type": "Feature", "geometry": geom.__geo_interface__, "properties": {}},
                style_function=lambda _: {
                    "color": "#15803d",
                    "weight": 2.0,
                    "fillColor": "#22c55e",
                    "fillOpacity": 0.34,
                },
                popup=folium.Popup(popup_html, max_width=320),
                tooltip="🌿 Predio de conservación (clic para detalles)",
            ).add_to(fg_cv)
        fg_cv.add_to(m)

    # --- 6. Predios Adquiridos Distrito (GeoJSON propio opcional) ---
    gp_ext = filtrar_predios_en_entorno(gdf_predios_distrito_extra, bbox_wgs84=bbox_wgs84, gdf_poligono=g_poly, margen_deg=0.03)
    if not gp_ext.empty:
        stats["n_predios_extra"] = len(gp_ext)
        fg_ext = folium.FeatureGroup(name=f"📌 Predios Adquiridos Distrito (GeoJSON: {len(gp_ext)})", show=True)
        for _, row in _limpiar_gdf_para_geojson(gp_ext).iterrows():
            geom = row.geometry
            if geom is None or geom.is_empty:
                continue
            popup_html = _construir_popup_atributos_html(row, "Predio Adquirido — Distrito", color_hdr="#7c3aed")
            folium.GeoJson(
                data={"type": "Feature", "geometry": geom.__geo_interface__, "properties": {}},
                style_function=lambda _: {
                    "color": "#7c3aed",
                    "weight": 2.2,
                    "fillColor": "#a855f7",
                    "fillOpacity": 0.35,
                },
                popup=folium.Popup(popup_html, max_width=320),
                tooltip="📌 Predio adquirido del Distrito (clic para detalles)",
            ).add_to(fg_ext)
        fg_ext.add_to(m)

    # --- 7. Capas WMS Ambientales del Distrito de Medellín (encendibles en LayerControl) ---
    if incluir_wms_medellin:
        folium.WmsTileLayer(
            url=WMS_MEDELLIN_RESTAURACION,
            name="🏛️ Restauración y Protección Ambiental (WMS Medellín)",
            layers="0,1,2,3,4,5",
            fmt="image/png",
            transparent=True,
            version="1.3.0",
            attr="Alcaldía de Medellín — Secretaría de Medio Ambiente",
            overlay=True,
            control=True,
            show=False,
            opacity=0.65,
        ).add_to(m)

        folium.WmsTileLayer(
            url=WMS_MEDELLIN_PREDIOS_BENEFICIO,
            name="🏛️ Predios Beneficio Tributario (WMS Medellín)",
            layers="0,1,2,3,4",
            fmt="image/png",
            transparent=True,
            version="1.3.0",
            attr="Alcaldía de Medellín — Predios Conservación",
            overlay=True,
            control=True,
            show=False,
            opacity=0.70,
        ).add_to(m)

        folium.WmsTileLayer(
            url=WMS_MEDELLIN_INTERV_HIDRICO,
            name="💧 Intervenciones Recurso Hídrico (WMS Medellín)",
            layers="0,1,2,3",
            fmt="image/png",
            transparent=True,
            version="1.3.0",
            attr="Alcaldía de Medellín — Recurso Hídrico",
            overlay=True,
            control=True,
            show=False,
            opacity=0.75,
        ).add_to(m)

    # --- 8. Red Fractal Vectorizada (Segmentos por Orden Horton-Strahler) ---
    if (
        geojson_segmentos
        and str((geojson_segmentos.get("metadata") or {}).get("crs", "")).upper() == "EPSG:4326"
        and geojson_segmentos.get("features")
    ):
        feats_seg = geojson_segmentos["features"]
        stats["n_segmentos"] = len(feats_seg)
        fg_seg = folium.FeatureGroup(name=f"🌊 Red Fractal Vectorizada ({len(feats_seg)} segmentos)", show=True)

        def _estilo_segmento(feat: Dict[str, Any]) -> Dict[str, Any]:
            props = feat.get("properties") or {}
            ord_s = int(props.get("orden_strahler") or 1)
            col = COLORES_STRAHLER.get(min(5, max(1, ord_s)), color_acento)
            w_line = min(5.5, 1.6 + 0.85 * max(0, ord_s - 1))
            return {"color": col, "weight": w_line, "opacity": 0.92}

        props_ej = (feats_seg[0].get("properties") or {})
        campos_tt = [
            c for c in ("segment_id", "orden_strahler", "longitud_km", "longitud_m", "azimut_deg", "sinuosidad")
            if c in props_ej
        ]
        tooltip_seg = folium.GeoJsonTooltip(fields=campos_tt, sticky=True) if campos_tt else None
        folium.GeoJson(
            data=geojson_segmentos,
            style_function=_estilo_segmento,
            tooltip=tooltip_seg,
        ).add_to(fg_seg)
        fg_seg.add_to(m)

    # --- 9. Nodos de Bifurcación / Raíz ---
    if (
        geojson_nodos
        and str((geojson_nodos.get("metadata") or {}).get("crs", "")).upper() == "EPSG:4326"
        and geojson_nodos.get("features")
    ):
        feats_nod = [
            ft_n for ft_n in geojson_nodos["features"]
            if (ft_n.get("properties") or {}).get("tipo_nodo") in ("bifurcacion", "raiz", "interseccion")
            or int((ft_n.get("properties") or {}).get("grado") or 0) >= 3
        ]
        if feats_nod:
            stats["n_nodos"] = len(feats_nod)
            fg_nod = folium.FeatureGroup(name=f"🟠 Nodos de Bifurcación ({len(feats_nod)})", show=False)
            for fn in feats_nod[:400]:
                coords = (fn.get("geometry") or {}).get("coordinates") or []
                if len(coords) < 2:
                    continue
                props = fn.get("properties") or {}
                es_raiz = props.get("tipo_nodo") == "raiz"
                tt_txt = (
                    f"Nodo #{props.get('node_id', '')} ({props.get('tipo_nodo', 'bifurcacion')}) · "
                    f"Grado {props.get('grado', '')}"
                )
                if props.get("angulo_deg") is not None:
                    tt_txt += f" · Áng {props['angulo_deg']}°"
                folium.CircleMarker(
                    location=[float(coords[1]), float(coords[0])],
                    radius=5.5 if es_raiz else 3.8,
                    color="#dc2626" if es_raiz else "#d97706",
                    fill=True,
                    fill_color="#ef4444" if es_raiz else "#fbbf24",
                    fill_opacity=0.9,
                    tooltip=tt_txt,
                ).add_to(fg_nod)
            fg_nod.add_to(m)

    # --- 10. Plugins de Pantalla Completa, Medición, Coordenadas y Leyenda ---
    plugins.Fullscreen(
        position="topleft",
        title="Ver mapa en Pantalla Completa",
        title_cancel="Salir de Pantalla Completa",
        force_separate_button=True,
    ).add_to(m)

    plugins.MeasureControl(
        position="topleft",
        primary_length_unit="meters",
        secondary_length_unit="kilometers",
        primary_area_unit="hectares",
        secondary_area_unit="sqmeters",
    ).add_to(m)

    plugins.MousePosition(
        position="bottomright",
        separator=" , ",
        prefix="WGS84:",
        num_digits=5,
    ).add_to(m)

    folium.LayerControl(collapsed=True, position="topright").add_to(m)

    if bbox_wgs84 is not None:
        lon_min, lat_min, lon_max, lat_max = bbox_wgs84
        if lon_max > lon_min and lat_max > lat_min:
            m.fit_bounds([[lat_min, lon_min], [lat_max, lon_max]], padding=(18, 18))

    filas_ley = [
        f"<div style='font-weight:700;margin-bottom:3px;color:#0f766e;'>{_esc(nombre_territorio)}</div>",
        "<div><span style='display:inline-block;width:12px;height:3px;background:#38bdf8;vertical-align:middle;margin-right:5px;'></span>Ord 1 &nbsp;"
        "<span style='display:inline-block;width:12px;height:3px;background:#0284c7;vertical-align:middle;margin-right:5px;'></span>Ord 2 &nbsp;"
        "<span style='display:inline-block;width:12px;height:3px;background:#1d4ed8;vertical-align:middle;margin-right:5px;'></span>Ord 3+</div>",
    ]
    if stats["n_predios_cuencaverde"] > 0:
        filas_ley.append(
            f"<div><span style='display:inline-block;width:10px;height:10px;background:#22c55e;border:1px solid #15803d;vertical-align:middle;margin-right:5px;'></span>Predios conservación ({stats['n_predios_cuencaverde']})</div>"
        )
    if stats["n_predios_art111"] > 0:
        filas_ley.append(
            f"<div><span style='display:inline-block;width:10px;height:10px;background:#f59e0b;border:1px solid #d97706;vertical-align:middle;margin-right:5px;'></span>Predios Art. 111 Antioquia ({stats['n_predios_art111']})</div>"
        )
    if stats["n_areas_sidap"] > 0:
        filas_ley.append(
            f"<div><span style='display:inline-block;width:10px;height:10px;background:#10b98133;border:1.5px dashed #059669;vertical-align:middle;margin-right:5px;'></span>Áreas Protegidas SIDAP ({stats['n_areas_sidap']})</div>"
        )
    if stats["n_predios_extra"] > 0:
        filas_ley.append(
            f"<div><span style='display:inline-block;width:10px;height:10px;background:#a855f7;border:1px solid #7c3aed;vertical-align:middle;margin-right:5px;'></span>Predios Distrito GeoJSON ({stats['n_predios_extra']})</div>"
        )

    leyenda_html = (
        '<div style="position:fixed;bottom:22px;left:14px;z-index:999;background:rgba(255,255,255,0.93);'
        'border:1px solid #cbd5e1;border-radius:8px;padding:8px 11px;font-family:Segoe UI,Arial,sans-serif;'
        'font-size:11px;color:#0f172a;box-shadow:0 2px 6px rgba(15,23,42,0.16);line-height:1.45;">'
        + "".join(filas_ley)
        + "</div>"
    )
    m.get_root().html.add_child(folium.Element(leyenda_html))

    return m, stats


# ==============================================================================
# 3. CARGA CACHEADA DE CAPAS VECTORIALES SUPABASE + RENDERIZADOR STREAMLIT
# ==============================================================================
def _cargar_geojson_url_cacheado(url: str) -> gpd.GeoDataFrame:
    """Descarga y cachea una capa GeoJSON/JSON desde Supabase Storage bajo demanda (TTL 1 h)."""
    import requests
    import streamlit as st

    @st.cache_data(show_spinner=False, ttl=3600)
    def _fetch(u: str) -> bytes:
        r = requests.get(u, timeout=25)
        if r.status_code == 200:
            return r.content
        return b""

    try:
        raw = _fetch(url)
        if not raw:
            return gpd.GeoDataFrame()
        return _normalizar_gdf_wgs84(gpd.read_file(io.BytesIO(raw)))
    except Exception:
        return gpd.GeoDataFrame()


def resumir_contexto_conservacion_territorio(
    gdf_poligono: Any = None,
    bbox_wgs84: Optional[Tuple[float, float, float, float]] = None,
    gdf_predios_externo: Any = None,
) -> Dict[str, Any]:
    """
    Calcula de forma ligera y cacheada el contexto territorial de conservación (Áreas SIDAP,
    Predios Art. 111 Antioquia y Predios Ejecutados SIHCLI) alrededor del territorio activo
    para nutrir la Lectura Científica Integrada (DFI).
    """
    res = {
        "disponible": False,
        "n_areas_sidap": 0,
        "nombres_sidap": [],
        "n_predios_art111": 0,
        "n_predios_cuencaverde": 0,
        "n_predios_extra": 0,
    }
    g_poly = _normalizar_gdf_wgs84(gdf_poligono)
    if g_poly.empty and bbox_wgs84 is None:
        return res

    res["disponible"] = True
    try:
        g_sid_all = _cargar_geojson_url_cacheado(URL_AREAS_PROTEGIDAS_SIDAP)
        g_sid = filtrar_predios_en_entorno(g_sid_all, bbox_wgs84=bbox_wgs84, gdf_poligono=g_poly, margen_deg=0.025, max_features=120)
        res["n_areas_sidap"] = len(g_sid)
        noms = []
        for _, row in g_sid.iterrows():
            nm = next(
                (str(row[c]).strip() for c in ("NOMBRE", "nombre", "NOMBRE_AP", "NOM_AP") if c in row.index and str(row[c]).strip() not in ("", "nan", "None")),
                "",
            )
            if nm and nm not in noms:
                noms.append(nm)
        res["nombres_sidap"] = noms[:5]
    except Exception:
        pass

    try:
        g_111_all = _cargar_geojson_url_cacheado(URL_PREDIOS_ART111_ANTIOQUIA)
        g_111 = filtrar_predios_en_entorno(g_111_all, bbox_wgs84=bbox_wgs84, gdf_poligono=g_poly, margen_deg=0.015, max_features=350)
        res["n_predios_art111"] = len(g_111)
    except Exception:
        pass

    try:
        g_cv_all = (
            gdf_predios_externo
            if (gdf_predios_externo is not None and not getattr(gdf_predios_externo, "empty", True))
            else _cargar_geojson_url_cacheado(URL_PREDIOS_EJECUTADOS_SUPABASE)
        )
        g_cv = filtrar_predios_en_entorno(g_cv_all, bbox_wgs84=bbox_wgs84, gdf_poligono=g_poly)
        res["n_predios_cuencaverde"] = len(g_cv)
    except Exception:
        pass

    return res


def render_visor_cartografico_fractal(
    nombre_territorio: str,
    gdf_poligono: Any = None,
    paquete_red: Optional[Dict[str, Any]] = None,
    bbox_wgs84: Optional[Tuple[float, float, float, float]] = None,
    gdf_predios_externo: Any = None,
    en_medellin: bool = True,
    color_acento: str = "#0f766e",
    key_prefix: str = "ft_map",
) -> Dict[str, Any]:
    """
    Renderiza el Visor Cartográfico Interactivo (Satélite, OSM, Esri Claro, Topográfico,
    Ortofoto 2024, Relieve LiDAR, SIDAP, Predios Art. 111, Predios Conservación y Fullscreen).
    """
    import streamlit as st
    from streamlit_folium import st_folium

    tiene_poly = gdf_poligono is not None and not getattr(gdf_poligono, "empty", True)
    gj_seg = (paquete_red or {}).get("geojson_segmentos")
    gj_nod = (paquete_red or {}).get("geojson_nodos")
    tiene_red_wgs = bool(
        gj_seg and str((gj_seg.get("metadata") or {}).get("crs", "")).upper() == "EPSG:4326"
    )

    if not tiene_poly and not tiene_red_wgs and bbox_wgs84 is None:
        return {}

    st.divider()
    st.markdown("### 🗺️ Visor Cartográfico Interactivo (Satélite, OSM, Áreas SIDAP y Predios Art. 111)")
    st.caption(
        "Superpone la red fractal vectorizada y el polígono activo sobre **Satélite**, **OpenStreetMap**, "
        "**Mapa Claro**, **Topográfico**, **Ortofoto Medellín 2024**, **Áreas Protegidas SIDAP** y **Predios Art. 111**. "
        "Usa **`[ ⛶ ]`** en la esquina superior izquierda del mapa para **Pantalla Completa** "
        "(o descarga el archivo `.HTML` para abrirlo al 100 % en una pestaña dedicada)."
    )

    opciones_fondo = [
        "Satelital (Esri)",
        "OpenStreetMap",
        "Mapa Claro (Esri)",
        "Topográfico (OpenTopoMap)",
    ]
    if en_medellin:
        opciones_fondo.extend([
            "Ortofoto Medellín 2024 (10 cm)",
            "Relieve LiDAR Medellín",
        ])

    c1, c2, c3 = st.columns([1.45, 0.95, 1.15], vertical_alignment="bottom")
    fondo_sel = c1.selectbox(
        "Fondo cartográfico inicial:",
        options=opciones_fondo,
        key=f"{key_prefix}_fondo",
    )
    tam_sel = c2.selectbox(
        "Tamaño del visor:",
        options=["Normal (560 px)", "Ampliado (820 px)"],
        key=f"{key_prefix}_altura",
    )
    altura_px = 820 if "820" in tam_sel else 560

    l1, l2, l3 = st.columns(3)
    ver_predios_cv = l1.checkbox("🌿 Predios Conservación / Ejecutados", value=True, key=f"{key_prefix}_chk_pred_cv")
    ver_predios_111 = l2.checkbox("🏛️ Predios Art. 111 Antioquia", value=True, key=f"{key_prefix}_chk_pred_111")
    ver_areas_sidap = l3.checkbox("🛡️ Áreas Protegidas SIDAP", value=True, key=f"{key_prefix}_chk_sidap")

    gdf_pred_extra = None
    with st.expander("📌 Cargar capa adicional de Predios Adquiridos del Distrito (GeoJSON opcional)", expanded=False):
        st.caption(
            "Las capas **Predios Ejecutados**, **Predios Art. 111 Antioquia** y **Áreas Protegidas SIDAP** "
            "se cargan automáticamente desde Supabase Storage. Si deseas superponer además un `.geojson` "
            "específico de predios del Distrito de Medellín, súbelo aquí:"
        )
        up_pred = st.file_uploader(
            "Archivo GeoJSON adicional de predios:",
            type=["geojson", "json"],
            key=f"{key_prefix}_up_predios_distrito",
        )
        if up_pred is not None:
            try:
                gdf_pred_extra = _normalizar_gdf_wgs84(gpd.read_file(io.BytesIO(up_pred.getvalue())))
                st.success(f"Capa cargada: {len(gdf_pred_extra)} predios listos para superponer.")
            except Exception as exc:
                st.error(f"No se pudo leer el GeoJSON de predios: {exc}")

    gdf_pred_cv = None
    if ver_predios_cv:
        if gdf_predios_externo is not None and not getattr(gdf_predios_externo, "empty", True):
            gdf_pred_cv = gdf_predios_externo
        else:
            gdf_pred_cv = _cargar_geojson_url_cacheado(URL_PREDIOS_EJECUTADOS_SUPABASE)

    gdf_111 = _cargar_geojson_url_cacheado(URL_PREDIOS_ART111_ANTIOQUIA) if ver_predios_111 else None
    gdf_sidap = _cargar_geojson_url_cacheado(URL_AREAS_PROTEGIDAS_SIDAP) if ver_areas_sidap else None

    m_folium, stats = construir_mapa_fractal_folium(
        nombre_territorio=nombre_territorio,
        gdf_poligono=gdf_poligono,
        geojson_segmentos=gj_seg if tiene_red_wgs else None,
        geojson_nodos=gj_nod if tiene_red_wgs else None,
        bbox_wgs84=bbox_wgs84,
        gdf_predios_cuencaverde=gdf_pred_cv,
        gdf_predios_art111=gdf_111,
        gdf_areas_sidap=gdf_sidap,
        gdf_predios_distrito_extra=gdf_pred_extra,
        fondo_inicial=fondo_sel,
        incluir_wms_medellin=en_medellin,
        color_acento=color_acento,
    )

    html_mapa = m_folium.get_root().render()
    slug_m = "".join(ch if ch.isalnum() else "_" for ch in str(nombre_territorio)).strip("_")[:35] or "Territorio"
    c3.download_button(
        "🖥️ Mapa Pantalla Completa (.HTML)",
        data=html_mapa.encode("utf-8"),
        file_name=f"Mapa_Fractal_{slug_m}.html",
        mime="text/html",
        key=f"{key_prefix}_dl_html_full",
        width="stretch",
    )

    st_folium(
        m_folium,
        width=None,
        height=altura_px,
        returned_objects=[],
        key=f"{key_prefix}_folium_widget",
    )

    resumen_capas = [
        f"Segmentos WGS84: **{stats['n_segmentos']}**",
        f"Nodos: **{stats['n_nodos']}**",
        f"Predios conservación: **{stats['n_predios_cuencaverde']}**",
        f"Predios Art. 111: **{stats['n_predios_art111']}**",
        f"Áreas SIDAP: **{stats['n_areas_sidap']}**",
    ]
    if stats["n_predios_extra"] > 0:
        resumen_capas.append(f"Predios GeoJSON extra: **{stats['n_predios_extra']}**")
    st.caption(" · ".join(resumen_capas) + " · Usa el ícono de capas (`↗`) para alternar fondos y capas WMS.")
    return stats