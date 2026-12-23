# frontend/modules/fractal_taxonomy.py
"""
Fase 1A — Taxonomía Maestra de la Fractaloteca Territorial y Natural (SIHCLI-POTER)
y Sistema de Calibración de Escala Física Real (mm, cm, m, km).

Centraliza los 8 grupos temáticos + colección de calibración matemática:
  1. vegetacion  : Bosques, árboles, arbustos, herbáceas, hojas (nervaduras) y raíces.
  2. hidrologia  : Cuencas, patrones de drenaje, meandros, deltas y humedales.
  3. urbano      : Manzanas, barrios, tramas viales, parques y bordes urbano-rurales.
  4. relieve     : Geoformas, litologías, fallas, diaclasas, lineamientos y deslizamientos.
  5. suelos      : Grietas de desecación, macroporos, agregados y fisuras hidrogeológicas.
  6. atmosfera   : Nubes, campos de precipitación/radar, vórtices y turbulencia.
  7. paisaje     : Mosaicos de coberturas, interfases bosque-pasto y franjas riparias.
  8. biologia    : Micelio fúngico, líquenes, musgos, venación alar y corales.
  9. calibracion : Patrones matemáticos exactos (Da Vinci, Koch, Sierpiński, OCN).

Sin dependencias de Streamlit para uso directo desde motor, CLI y UI.
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Tuple


# ==============================================================================
# 1. FACTORES DE CONVERSIÓN DE UNIDADES FÍSICAS
# ==============================================================================
UNIDAD_A_METROS: Dict[str, float] = {
    "mm": 1e-3,
    "cm": 1e-2,
    "m": 1.0,
    "km": 1e3,
}

UNIDAD_AREA_LABEL: Dict[str, str] = {
    "mm": "mm²",
    "cm": "cm²",
    "m": "m²",
    "km": "km²",
}

UNIDAD_DENSIDAD_LABEL: Dict[str, str] = {
    "mm": "mm/mm²",
    "cm": "cm/cm²",
    "m": "m/m²",
    "km": "km/km²",
}


def convertir_longitud(valor: float, desde: str, hacia: str) -> float:
    """Convierte una longitud entre mm, cm, m y km."""
    f_in = UNIDAD_A_METROS.get(str(desde).lower(), 1.0)
    f_out = UNIDAD_A_METROS.get(str(hacia).lower(), 1.0)
    return float(valor) * (f_in / f_out)


# ==============================================================================
# 2. TAXONOMÍA MAESTRA (8 GRUPOS + CALIBRACIÓN)
# ==============================================================================
FRACTAL_TAXONOMY: Dict[str, Dict[str, Any]] = {
    "vegetacion": {
        "nombre": "Vegetación y Botánica",
        "icono": "🌳",
        "color_hex": "#15803d",
        "descripcion": "Doseles, árboles completos, arbustos, herbáceas, nervaduras foliares y sistemas radiculares.",
        "subtipos": [
            {"id": "dosel_bosque", "nombre": "Dosel / Bosque (foto aérea o cenital)", "unidad_default": "m", "ancho_tipico": 50.0, "segmentacion_sugerida": "campo_vegetacion"},
            {"id": "arbol_completo", "nombre": "Árbol completo / Fuste y copa", "unidad_default": "m", "ancho_tipico": 15.0, "segmentacion_sugerida": "contraluz"},
            {"id": "arbusto_planta", "nombre": "Arbusto / Planta menor", "unidad_default": "m", "ancho_tipico": 2.5, "segmentacion_sugerida": "campo_vegetacion"},
            {"id": "hoja_nervaduras", "nombre": "Hoja y red de nervaduras", "unidad_default": "cm", "ancho_tipico": 12.0, "segmentacion_sugerida": "red_lineal"},
            {"id": "sistema_radicular", "nombre": "Sistema radicular / Raíces", "unidad_default": "cm", "ancho_tipico": 40.0, "segmentacion_sugerida": "contraluz"},
        ],
        "metrica_densidad_nombre": "Densidad de ramificación / nervaduras",
        "metrica_especifica_clave": "razon_davinci_mediana",
        "metrica_especifica_label": "Regla de Da Vinci (ρ)",
        "referentes": "Leonardo da Vinci, West-Brown-Enquist (1999), Aston (1979), Gash (1979).",
        "alimenta_seea_ea": True,
    },
    "hidrologia": {
        "nombre": "Hidrología y Redes Fluviales",
        "icono": "🌊",
        "color_hex": "#0284c7",
        "descripcion": "Cuencas hidrográficas, patrones de drenaje (dendrítico, paralelo, enrejado, radial), meandros y deltas.",
        "subtipos": [
            {"id": "cuenca_dendritica", "nombre": "Cuenca / Red de drenaje dendrítica", "unidad_default": "km", "ancho_tipico": 15.0, "segmentacion_sugerida": "red_lineal"},
            {"id": "red_paralela_enrejada", "nombre": "Red paralela / Enrejada / Rectangular", "unidad_default": "km", "ancho_tipico": 10.0, "segmentacion_sugerida": "red_lineal"},
            {"id": "microcuenca_quebrada", "nombre": "Microcuenca / Quebrada andina", "unidad_default": "km", "ancho_tipico": 4.0, "segmentacion_sugerida": "red_lineal"},
            {"id": "meandro_cauce", "nombre": "Cauce meándrico / Trenzado", "unidad_default": "km", "ancho_tipico": 3.0, "segmentacion_sugerida": "contraluz"},
            {"id": "delta_humedal", "nombre": "Delta / Complejo de humedales", "unidad_default": "km", "ancho_tipico": 8.0, "segmentacion_sugerida": "contraluz"},
        ],
        "metrica_densidad_nombre": "Densidad de drenaje (Dd)",
        "metrica_especifica_clave": "sinuosidad_media",
        "metrica_especifica_label": "Sinuosidad media",
        "referentes": "Horton (1945), Strahler (1957), Hack (1957), Rodríguez-Iturbe & Rinaldo (1997).",
        "alimenta_seea_ea": False,
    },
    "urbano": {
        "nombre": "Morfología Urbana e Infraestructura",
        "icono": "🏙️",
        "color_hex": "#7c3aed",
        "descripcion": "Manzanas, barrios, comunas, tramas viales (calles y carreras), corredores verdes y huella impermeable.",
        "subtipos": [
            {"id": "trama_vial", "nombre": "Entramado vial (calles y carreras)", "unidad_default": "km", "ancho_tipico": 2.5, "segmentacion_sugerida": "red_lineal"},
            {"id": "manzana_barrio", "nombre": "Manzanas y huella construida de barrio", "unidad_default": "m", "ancho_tipico": 800.0, "segmentacion_sugerida": "contraluz"},
            {"id": "red_parques_verde", "nombre": "Entramado de parques y corredores verdes", "unidad_default": "km", "ancho_tipico": 3.0, "segmentacion_sugerida": "campo_vegetacion"},
            {"id": "borde_urbano_rural", "nombre": "Interfase / Borde urbano-rural", "unidad_default": "km", "ancho_tipico": 5.0, "segmentacion_sugerida": "bordes_estructurales"},
        ],
        "metrica_densidad_nombre": "Densidad vial / de infraestructura",
        "metrica_especifica_clave": "entropia_orientacion",
        "metrica_especifica_label": "Entropía direccional (orden vial)",
        "referentes": "Batty & Longley (1994), Frankhauser (1998), Boeing (2019, Urban Street Orientation).",
        "alimenta_seea_ea": False,
    },
    "relieve": {
        "nombre": "Relieve, Geomorfología y Geología",
        "icono": "🏔️",
        "color_hex": "#b45309",
        "descripcion": "Geoformas, litologías, fallas, diaclasas, lineamientos estructurales, afloramientos y cicatrices.",
        "subtipos": [
            {"id": "fallas_lineamientos", "nombre": "Fallas y lineamientos regionales", "unidad_default": "km", "ancho_tipico": 25.0, "segmentacion_sugerida": "bordes_estructurales"},
            {"id": "diaclasas_afloramiento", "nombre": "Diaclasas y fracturas en afloramiento", "unidad_default": "m", "ancho_tipico": 4.0, "segmentacion_sugerida": "red_lineal"},
            {"id": "geoforma_relieve", "nombre": "Geoformas / Curvas de nivel / Divisorias", "unidad_default": "km", "ancho_tipico": 12.0, "segmentacion_sugerida": "bordes_estructurales"},
            {"id": "deslizamiento_carcava", "nombre": "Cicatrices de deslizamiento / Cárcavas", "unidad_default": "m", "ancho_tipico": 250.0, "segmentacion_sugerida": "bordes_estructurales"},
        ],
        "metrica_densidad_nombre": "Intensidad de fracturamiento / lineamientos (P21)",
        "metrica_especifica_clave": "anisotropia_direccional",
        "metrica_especifica_label": "Anisotropía estructural (R)",
        "referentes": "Turcotte (1997), Mandelbrot (1982), Barton & La Pointe (1995), Dershowitz (P21).",
        "alimenta_seea_ea": False,
    },
    "suelos": {
        "nombre": "Suelos, Porosidad e Hidrogeología",
        "icono": "🪨",
        "color_hex": "#92400e",
        "descripcion": "Grietas de desecación, agregados edáficos, macroporos, cortes de suelo y fisuras en medios fracturados.",
        "subtipos": [
            {"id": "grietas_desecacion", "nombre": "Red de grietas de desecación", "unidad_default": "cm", "ancho_tipico": 60.0, "segmentacion_sugerida": "red_lineal"},
            {"id": "porosidad_suelo", "nombre": "Macroporos / Lámina de suelo o roca", "unidad_default": "mm", "ancho_tipico": 30.0, "segmentacion_sugerida": "contraluz"},
            {"id": "perfil_infiltracion", "nombre": "Frente de infiltración / Flujo preferencial", "unidad_default": "cm", "ancho_tipico": 50.0, "segmentacion_sugerida": "contraluz"},
        ],
        "metrica_densidad_nombre": "Densidad de grietas / fisuras",
        "metrica_especifica_clave": "indice_anastomosis",
        "metrica_especifica_label": "Índice de bucles / percolación",
        "referentes": "Perrier, Bird & Rieutord (1999), Perfect & Kay (1995), Teoría de Percolación.",
        "alimenta_seea_ea": False,
    },
    "atmosfera": {
        "nombre": "Atmósfera, Nubes y Fluidos",
        "icono": "⛈️",
        "color_hex": "#0369a1",
        "descripcion": "Nubes convectivas/estratiformes, campos de lluvia radar (SIATA), vórtices fluviales y turbulencia.",
        "subtipos": [
            {"id": "nubes_convectivas", "nombre": "Formaciones nubosas / Cielo", "unidad_default": "km", "ancho_tipico": 20.0, "segmentacion_sugerida": "contraluz"},
            {"id": "campo_radar_lluvia", "nombre": "Eco de radar meteorológico / Lluvia", "unidad_default": "km", "ancho_tipico": 60.0, "segmentacion_sugerida": "contraluz"},
            {"id": "vortice_turbulencia", "nombre": "Vórtices fluviales / Turbulencia", "unidad_default": "m", "ancho_tipico": 10.0, "segmentacion_sugerida": "bordes_estructurales"},
        ],
        "metrica_densidad_nombre": "Densidad de filamentos / frentes",
        "metrica_especifica_clave": "rugosidad_borde",
        "metrica_especifica_label": "Complejidad perimetral (P/√A)",
        "referentes": "Lovejoy (1982), Schertzer & Lovejoy (1987), Kolmogorov (1941), Leonardo da Vinci.",
        "alimenta_seea_ea": False,
    },
    "paisaje": {
        "nombre": "Paisaje y Coberturas (Macro-escala)",
        "icono": "🗺️",
        "color_hex": "#0f766e",
        "descripcion": "Mosaicos bosque-pasto-páramo, franjas riparias, frentes de deforestación y humedales altoandinos.",
        "subtipos": [
            {"id": "mosaico_bosque_pasto", "nombre": "Mosaico bosque-pasto (satélite / dron)", "unidad_default": "km", "ancho_tipico": 10.0, "segmentacion_sugerida": "campo_vegetacion"},
            {"id": "corredor_ripario", "nombre": "Franja y red riparia", "unidad_default": "km", "ancho_tipico": 4.0, "segmentacion_sugerida": "campo_vegetacion"},
            {"id": "paramo_humedal", "nombre": "Complejo de páramo / Turberas", "unidad_default": "km", "ancho_tipico": 8.0, "segmentacion_sugerida": "campo_vegetacion"},
        ],
        "metrica_densidad_nombre": "Densidad de borde / corredores",
        "metrica_especifica_clave": "lacunaridad_media",
        "metrica_especifica_label": "Lacunaridad de paisaje (Λ)",
        "referentes": "Milne (1991), McGarigal / FRAGSTATS (2012), Krummel et al. (1987).",
        "alimenta_seea_ea": False,
    },
    "biologia": {
        "nombre": "Biología Estructural y Micología",
        "icono": "🍄",
        "color_hex": "#db2777",
        "descripcion": "Redes de micelio fúngico, líquenes, musgos de páramo, venación alar de insectos y corales.",
        "subtipos": [
            {"id": "red_micelio", "nombre": "Red de micelio / Hifas fúngicas", "unidad_default": "cm", "ancho_tipico": 10.0, "segmentacion_sugerida": "red_lineal"},
            {"id": "liquen_musgo", "nombre": "Líquenes y briófitos (páramo/bosque)", "unidad_default": "cm", "ancho_tipico": 15.0, "segmentacion_sugerida": "contraluz"},
            {"id": "venacion_organica", "nombre": "Venación alar / Coral / Concha", "unidad_default": "mm", "ancho_tipico": 40.0, "segmentacion_sugerida": "red_lineal"},
        ],
        "metrica_densidad_nombre": "Densidad de hifas / filamentos",
        "metrica_especifica_clave": "indice_anastomosis",
        "metrica_especifica_label": "Anastomosis (bucles cerrados)",
        "referentes": "D'Arcy Thompson (1917), Boddy et al. (2009), Ley de Murray (1926).",
        "alimenta_seea_ea": False,
    },
    "calibracion": {
        "nombre": "Calibración Matemática (Patrones Exactos)",
        "icono": "📐",
        "color_hex": "#475569",
        "descripcion": "Patrones sintéticos con solución analítica conocida para auditoría y talleres pedagógicos.",
        "subtipos": [
            {"id": "arbol_davinci", "nombre": "Árbol de Da Vinci (ρ = 1.00)", "unidad_default": "m", "ancho_tipico": 10.0, "segmentacion_sugerida": "contraluz"},
            {"id": "red_drenaje_sintetica", "nombre": "Red de drenaje sintética (OCN)", "unidad_default": "km", "ancho_tipico": 10.0, "segmentacion_sugerida": "contraluz"},
            {"id": "malla_urbana_sintetica", "nombre": "Trama urbana + parques sintética", "unidad_default": "km", "ancho_tipico": 2.0, "segmentacion_sugerida": "contraluz"},
            {"id": "red_fracturas_sintetica", "nombre": "Sistema conjugado de diaclasas", "unidad_default": "m", "ancho_tipico": 5.0, "segmentacion_sugerida": "contraluz"},
        ],
        "metrica_densidad_nombre": "Densidad lineal de referencia",
        "metrica_especifica_clave": "r2_ajuste",
        "metrica_especifica_label": "Bondad de ajuste (R²)",
        "referentes": "Mandelbrot (1982), Barnsley (1988), Falconer (2003).",
        "alimenta_seea_ea": False,
    },
}


def listar_tipologias() -> List[Dict[str, Any]]:
    """Devuelve lista ordenada de tipologías para selectores UI."""
    return [
        {
            "id": k,
            "label": f"{v['icono']} {v['nombre']}",
            "nombre": v["nombre"],
            "icono": v["icono"],
            "color_hex": v["color_hex"],
            "descripcion": v["descripcion"],
        }
        for k, v in FRACTAL_TAXONOMY.items()
    ]


def obtener_tipologia(tipologia_id: str) -> Dict[str, Any]:
    return FRACTAL_TAXONOMY.get(str(tipologia_id or "vegetacion").lower(), FRACTAL_TAXONOMY["vegetacion"])


def obtener_subtipo(tipologia_id: str, subtipo_id: Optional[str] = None) -> Dict[str, Any]:
    tip = obtener_tipologia(tipologia_id)
    subs = tip["subtipos"]
    if subtipo_id:
        for s in subs:
            if s["id"] == subtipo_id:
                return s
    return subs[0]


# ==============================================================================
# 3. CALIBRACIÓN DE ESCALA FÍSICA REAL (PÍXELES -> mm / cm / m / km)
# ==============================================================================
def construir_calibracion_escala(
    dimensiones_px: Tuple[int, int],
    unidad: str = "m",
    modo_calibracion: str = "ancho_escena",
    ancho_escena_val: Optional[float] = None,
    referencia_val: Optional[float] = None,
    referencia_fraccion_ancho: Optional[float] = None,
    bbox_wgs84: Optional[Tuple[float, float, float, float]] = None,
    centroide_latlon: Optional[Tuple[float, float]] = None,
) -> Dict[str, Any]:
    """
    Construye el objeto de calibración métrica que conecta píxeles con unidades físicas reales.

    Soporta 3 modos de calibración:
      1. 'ancho_escena': El usuario indica el ancho real total de la imagen (ej. 12 cm, 15 m, 18 km).
      2. 'barra_referencia': El usuario indica cuánto mide un objeto/barra conocida y qué fracción
         del ancho ocupa en la fotografía (ej. una regla de 10 cm ocupa el 25% del ancho).
      3. 'georreferencia_bbox': A partir de (lon_min, lat_min, lon_max, lat_max) de un recorte SIG/GeoTIFF.

    Si no se provee escala física, retorna `calibrada=False` y trabaja en píxeles sin inventar magnitudes.
    """
    w_px, h_px = max(1, int(dimensiones_px[0])), max(1, int(dimensiones_px[1]))
    u = str(unidad or "m").lower()
    if u not in UNIDAD_A_METROS:
        u = "m"

    px_size_u: Optional[float] = None
    ancho_real_u: Optional[float] = None
    alto_real_u: Optional[float] = None
    georref_info: Optional[Dict[str, Any]] = None

    if modo_calibracion == "georreferencia_bbox" and bbox_wgs84 is not None:
        lon_min, lat_min, lon_max, lat_max = [float(v) for v in bbox_wgs84]
        lat_mid = 0.5 * (lat_min + lat_max)
        ancho_m = abs(lon_max - lon_min) * 111320.0 * max(0.2, math.cos(math.radians(lat_mid)))
        alto_m = abs(lat_max - lat_min) * 110574.0
        if ancho_m > 0 and alto_m > 0:
            ancho_real_u = convertir_longitud(ancho_m, "m", u)
            alto_real_u = convertir_longitud(alto_m, "m", u)
            px_size_u = math.sqrt((ancho_real_u / w_px) * (alto_real_u / h_px))
            georref_info = {
                "tipo": "bbox_wgs84",
                "crs": "EPSG:4326",
                "bbox_wgs84": [lon_min, lat_min, lon_max, lat_max],
                "centroide_latlon": [lat_mid, 0.5 * (lon_min + lon_max)],
            }
    elif modo_calibracion == "barra_referencia" and referencia_val and referencia_val > 0 and referencia_fraccion_ancho and referencia_fraccion_ancho > 0:
        ancho_real_u = float(referencia_val) / max(0.01, min(1.0, float(referencia_fraccion_ancho)))
        px_size_u = ancho_real_u / float(w_px)
        alto_real_u = px_size_u * float(h_px)
    elif ancho_escena_val is not None and float(ancho_escena_val) > 0:
        ancho_real_u = float(ancho_escena_val)
        px_size_u = ancho_real_u / float(w_px)
        alto_real_u = px_size_u * float(h_px)

    if px_size_u is None or ancho_real_u is None or alto_real_u is None:
        return {
            "calibrada": False,
            "modo": "sin_escala",
            "unidad": "px",
            "unidad_area": "px²",
            "unidad_densidad": "px/px²",
            "px_size_u": 1.0,
            "px_size_m": None,
            "ancho_real_u": float(w_px),
            "alto_real_u": float(h_px),
            "ancho_real_m": None,
            "area_escena_u2": float(w_px * h_px),
            "georref": None,
        }

    px_size_m = convertir_longitud(px_size_u, u, "m")
    ancho_m = convertir_longitud(ancho_real_u, u, "m")

    # Si tenemos centroide GPS + ancho en metros, construimos un bbox WGS84 aproximado para exportar en GIS
    if georref_info is None and centroide_latlon is not None:
        lat_c, lon_c = float(centroide_latlon[0]), float(centroide_latlon[1])
        alto_m = convertir_longitud(alto_real_u, u, "m")
        d_lat = (alto_m / 2.0) / 110574.0
        d_lon = (ancho_m / 2.0) / (111320.0 * max(0.2, math.cos(math.radians(lat_c))))
        georref_info = {
            "tipo": "centroide_y_escala",
            "crs": "EPSG:4326",
            "bbox_wgs84": [lon_c - d_lon, lat_c - d_lat, lon_c + d_lon, lat_c + d_lat],
            "centroide_latlon": [lat_c, lon_c],
        }

    return {
        "calibrada": True,
        "modo": modo_calibracion,
        "unidad": u,
        "unidad_area": UNIDAD_AREA_LABEL[u],
        "unidad_densidad": UNIDAD_DENSIDAD_LABEL[u],
        "px_size_u": round(float(px_size_u), 6),
        "px_size_m": round(float(px_size_m), 6),
        "ancho_real_u": round(float(ancho_real_u), 4),
        "alto_real_u": round(float(alto_real_u), 4),
        "ancho_real_m": round(float(ancho_m), 4),
        "area_escena_u2": round(float(ancho_real_u * alto_real_u), 4),
        "georref": georref_info,
    }


def calcular_metricas_escaladas(
    calibracion: Dict[str, Any],
    longitud_red_px: float,
    area_mascara_px: int,
    area_hull_px: int,
    perimetro_px: int,
    n_segmentos: int,
    n_nodos_bif: int,
    radio_basal_px: Optional[float] = None,
    tipologia_id: str = "vegetacion",
) -> Dict[str, Any]:
    """
    Traduce las magnitudes topológicas en píxeles a métricas físicas reales:
      - Longitud total de red (cm, m, km)
      - Área ocupada real y área de envolvente convexa (dominio de la cuenca/hoja/barrio)
      - Densidad de red sobre envolvente convexa (ej. Dd en km/km², densidad de nervaduras en cm/cm²,
        densidad vial en km/km², intensidad de fracturamiento P21 en m/m²)
      - Frecuencia de nodos/bifurcaciones por unidad de área (Fs = N / A)
      - Perímetro real y diámetro basal estimado.
    """
    tip = obtener_tipologia(tipologia_id)
    if not calibracion.get("calibrada"):
        return {
            "escala_calibrada": False,
            "unidad": "px",
            "unidad_area": "px²",
            "unidad_densidad": "px/px²",
            "nombre_metrica_densidad": tip["metrica_densidad_nombre"],
            "longitud_total_red": round(float(longitud_red_px), 1),
            "area_estructura": float(area_mascara_px),
            "area_dominio_hull": float(area_hull_px),
            "densidad_red_dominio": round(float(longitud_red_px) / max(1.0, float(area_hull_px)), 5),
            "densidad_red_escena": round(float(longitud_red_px) / max(1.0, float(calibracion["area_escena_u2"])), 5),
            "frecuencia_nodos_dominio": round(float(n_nodos_bif) / max(1.0, float(area_hull_px)), 6),
            "longitud_media_segmento": round(float(longitud_red_px) / max(1, int(n_segmentos)), 2),
            "perimetro_real": float(perimetro_px),
            "diametro_basal_real": round(float(radio_basal_px) * 2.0, 2) if radio_basal_px else None,
        }

    s = float(calibracion["px_size_u"])
    a_px = s * s

    long_real = float(longitud_red_px) * s
    area_struct = float(area_mascara_px) * a_px
    area_hull = max(a_px, float(area_hull_px) * a_px)
    area_escena = max(a_px, float(calibracion["area_escena_u2"]))
    perim_real = float(perimetro_px) * s

    # Densidad de red (km/km², cm/cm², m/m²): L_total / A_dominio
    dens_dominio = long_real / area_hull
    dens_escena = long_real / area_escena
    freq_nodos = float(n_nodos_bif) / area_hull
    long_seg_media = long_real / max(1, int(n_segmentos))
    diam_basal = (float(radio_basal_px) * 2.0 * s) if radio_basal_px else None

    return {
        "escala_calibrada": True,
        "unidad": calibracion["unidad"],
        "unidad_area": calibracion["unidad_area"],
        "unidad_densidad": calibracion["unidad_densidad"],
        "nombre_metrica_densidad": tip["metrica_densidad_nombre"],
        "px_size_u": calibracion["px_size_u"],
        "ancho_escena_u": calibracion["ancho_real_u"],
        "longitud_total_red": round(long_real, 4),
        "area_estructura": round(area_struct, 4),
        "area_dominio_hull": round(area_hull, 4),
        "densidad_red_dominio": round(dens_dominio, 4),
        "densidad_red_escena": round(dens_escena, 4),
        "frecuencia_nodos_dominio": round(freq_nodos, 4),
        "longitud_media_segmento": round(long_seg_media, 4),
        "perimetro_real": round(perim_real, 4),
        "diametro_basal_real": round(diam_basal, 4) if diam_basal is not None else None,
    }


if __name__ == "__main__":
    print("Verificando fractal_taxonomy.py...")
    tips = listar_tipologias()
    print(f"  Tipologías registradas: {len(tips)} -> {[t['id'] for t in tips]}")
    # Ejemplo 1: Cuenca hidrográfica de 12 km de ancho (512x512 px)
    cal_hidro = construir_calibracion_escala((512, 512), unidad="km", ancho_escena_val=12.0, centroide_latlon=(6.25, -75.56))
    m_hidro = calcular_metricas_escaladas(
        cal_hidro,
        longitud_red_px=8500.0,
        area_mascara_px=45000,
        area_hull_px=180000,
        perimetro_px=12000,
        n_segmentos=240,
        n_nodos_bif=115,
        tipologia_id="hidrologia",
    )
    print(f"  [Test Hidrología 12 km] L_red={m_hidro['longitud_total_red']:.1f} km | A_cuenca={m_hidro['area_dominio_hull']:.1f} km² | Dd={m_hidro['densidad_red_dominio']:.2f} {m_hidro['unidad_densidad']}")

    # Ejemplo 2: Hoja botánica de 10 cm de ancho
    cal_hoja = construir_calibracion_escala((512, 512), unidad="cm", ancho_escena_val=10.0)
    m_hoja = calcular_metricas_escaladas(
        cal_hoja,
        longitud_red_px=3400.0,
        area_mascara_px=78000,
        area_hull_px=110000,
        perimetro_px=2100,
        n_segmentos=95,
        n_nodos_bif=42,
        tipologia_id="vegetacion",
    )
    print(f"  [Test Hoja 10 cm]       L_venas={m_hoja['longitud_total_red']:.1f} cm | A_hoja={m_hoja['area_dominio_hull']:.1f} cm² | Dens={m_hoja['densidad_red_dominio']:.2f} {m_hoja['unidad_densidad']}")
    print("fractal_taxonomy.py verificado con éxito.")