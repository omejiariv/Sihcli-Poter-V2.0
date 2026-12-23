# frontend/modules/biomimesis_ai.py
"""
Fase 3B — Capa híbrida de lectura científica y biomimética multitipología
(Visión Multimodal + Morfometría Determinística + Escala Física) para la
Fractaloteca Territorial y Natural de SIHCLI-POTER.

Características:
- Sin dependencia directa de Streamlit (testeable desde CLI y reusable).
- Soporta las 9 tipologías: vegetacion, hidrologia, urbano, relieve, suelos,
  atmosfera, paisaje, biologia y calibracion.
- 100% retrocompatible con el contrato JSON de `fractal_ui.py` (mantiene las
  llaves existentes y añade `tipologia`, `subtipo` y `etiquetas_ui`).
- Inyecta métricas determinísticas y escala física real (mm, cm, m, km) como
  hechos inmutables; prohíbe inventar unidades cuando la escala no está calibrada.
- Degradación elegante y reintentos automáticos ante picos temporales (503 / 429).
"""

from __future__ import annotations

import io
import json
import os
from typing import Any, Dict, List, Optional, Tuple, Union

from PIL import Image

try:
    from modules import fractal_taxonomy as ft
except ImportError:
    import fractal_taxonomy as ft


MODELO_DEFAULT = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")

# Llaves canónicas del contrato JSON (retrocompatibles con fractal_ui.py)
CLAVES_ESTRATEGIAS = (
    "fotosintesis",
    "gestion_agua",
    "adaptacion_viento",
    "microclima_e_intercepcion",
)

# ==============================================================================
# 1. PERFILES CIENTÍFICOS Y ETIQUETAS UI POR TIPOLOGÍA (9 DOMINIOS)
# ==============================================================================
PERFILES_IA_DOMINIO: Dict[str, Dict[str, Any]] = {
    "vegetacion": {
        "rol": (
            "botánico ecofisiólogo, ecohidrólogo y especialista en biomímesis "
            "de ecosistemas andinos y tropicales"
        ),
        "objeto": "fotografía vegetal (dosel, árbol, arbusto, hoja/nervaduras o raíces)",
        "titulo_rasgos": "Rasgos Botánicos Observados en la Imagen",
        "titulo_estrategias": "Estrategias Evolutivas Integradas (Imagen + Morfometría)",
        "titulo_biomimesis": "Transferencia Biomimética a Ingeniería y Gestión Hídrica",
        "labels_ident": {
            "tipo_estructura": "Tipo de estructura",
            "arquitectura_copa": "Arquitectura de copa / forma",
            "posible_grupo_funcional": "Grupo funcional",
            "taxonomia_tentativa": "Taxonomía tentativa",
        },
        "labels_dim": {
            "fotosintesis": ("Eficiencia fotosintética y luz", "#15803d"),
            "gestion_agua": ("Hidráulica y economía del agua", "#0369a1"),
            "adaptacion_viento": ("Adaptación al viento y aerodinámica", "#b45309"),
            "microclima_e_intercepcion": ("Intercepción de niebla y microclima", "#0f766e"),
        },
        "instruccion_rasgos": (
            "filotaxis, forma/tamaño foliar, ápices goteadores, textura cortical, "
            "presencia de epífitas, espinas, nervadura anastomosada o flexibilidad de ramillas"
        ),
        "ejemplos_tipo": "arbol_completo, dosel_bosque, rama_o_entramado, hoja_y_nervadura, sistema_radicular, arbusto_o_roseta",
    },
    "hidrologia": {
        "rol": (
            "geomorfólogo fluvial, hidrólogo físico y especialista en redes óptimas "
            "de drenaje (Horton, Strahler, Hack, Rodríguez-Iturbe y Rinaldo)"
        ),
        "objeto": "imagen o mapa de red de drenaje, cuenca hidrográfica, meandro, delta o humedal",
        "titulo_rasgos": "Rasgos Hidrogeomorfológicos Observados",
        "titulo_estrategias": "Dinámica Fluvial e Hidrológica Integrada",
        "titulo_biomimesis": "Principios Aplicables a Gestión Hídrica y SUDS",
        "labels_ident": {
            "tipo_estructura": "Tipo de red fluvial",
            "arquitectura_copa": "Patrón de drenaje",
            "posible_grupo_funcional": "Régimen / respuesta hidrológica",
            "taxonomia_tentativa": "Control geológico / litológico inferido",
        },
        "labels_dim": {
            "fotosintesis": ("Patrón y jerarquía Horton–Strahler", "#0284c7"),
            "gestion_agua": ("Densidad de drenaje y respuesta hídrica", "#0f766e"),
            "adaptacion_viento": ("Sinuosidad y ángulos de confluencia", "#2563eb"),
            "microclima_e_intercepcion": ("Control estructural y anisotropía", "#b45309"),
        },
        "instruccion_rasgos": (
            "forma de la cuenca (alargada vs. redondeada), tipo de patrón (dendrítico, paralelo, enrejado, "
            "rectangular, radial, trenzado), presencia de gargantas, barras de sedimento, abanicos aluviales, "
            "capturas fluviales o llanuras de inundación"
        ),
        "ejemplos_tipo": "cuenca_dendritica, red_paralela, red_enrejada, cauce_meandrico, delta_o_humedal, microcuenca_andina",
    },
    "urbano": {
        "rol": (
            "urbanista cuantitativo, geógrafo urbano y especialista en morfología "
            "fractal de ciudades y ciudad esponja (Batty, Longley, Frankhauser, Boeing)"
        ),
        "objeto": "imagen aérea, mapa o esquema de morfología urbana, trama vial o red de parques",
        "titulo_rasgos": "Rasgos de Morfología Urbana Observados",
        "titulo_estrategias": "Diagnóstico Urbano y Resiliencia Climática Integrada",
        "titulo_biomimesis": "Criterios de Diseño Urbano Sensible al Agua y Ciudad Esponja",
        "labels_ident": {
            "tipo_estructura": "Tipología urbana",
            "arquitectura_copa": "Patrón de trama / retícula",
            "posible_grupo_funcional": "Régimen de compacidad y permeabilidad",
            "taxonomia_tentativa": "Etapa / lógica de crecimiento urbano",
        },
        "labels_dim": {
            "fotosintesis": ("Compacidad y ocupación espacial", "#7c3aed"),
            "gestion_agua": ("Orden direccional (entropía vial)", "#2563eb"),
            "adaptacion_viento": ("Conectividad de nodos y manzanas", "#0f766e"),
            "microclima_e_intercepcion": ("Densidad vial e interfase verde–gris", "#15803d"),
        },
        "instruccion_rasgos": (
            "tipo de trazado (damero colonial, ensanche moderno, ladera orgánica, cul-de-sac), "
            "tamaño relativo de manzanas, ejes arteriales, presencia de quebradas urbanas, "
            "parques de bolsillo, vacíos urbanos y densidad aparente de cubiertas impermeables"
        ),
        "ejemplos_tipo": "trama_ortogonal, trama_organica_ladera, manzana_compacta, red_parques_verdes, borde_urbano_rural",
    },
    "relieve": {
        "rol": (
            "geólogo estructural, geomorfólogo e hidrogeólogo especialista en "
            "sistemas de fracturas, lineamientos y estabilidad de macizos (Turcotte, Barton, Dershowitz)"
        ),
        "objeto": "imagen de afloramiento rocoso, mapa de lineamientos/fallas, curvas de nivel o cicatrices de ladera",
        "titulo_rasgos": "Rasgos Estructurales y Geomorfológicos Observados",
        "titulo_estrategias": "Interpretación Estructural, Hidrogeológica y Geotécnica",
        "titulo_biomimesis": "Aplicaciones a Hidrogeología Fracturada y Gestión del Riesgo",
        "labels_ident": {
            "tipo_estructura": "Tipo de estructura geológica",
            "arquitectura_copa": "Arreglo de familias estructurales",
            "posible_grupo_funcional": "Comportamiento hidrogeológico probable",
            "taxonomia_tentativa": "Ambiente morfodinámico / litología tentativa",
        },
        "labels_dim": {
            "fotosintesis": ("Complejidad fractal estructural", "#b45309"),
            "gestion_agua": ("Rosa de orientaciones y anisotropía", "#dc2626"),
            "adaptacion_viento": ("Intensidad de fracturamiento (P21)", "#0f766e"),
            "microclima_e_intercepcion": ("Permeabilidad secundaria y geotecnia", "#0369a1"),
        },
        "instruccion_rasgos": (
            "familias de diaclasas conjugadas, trazas rectilíneas vs. curvas, escalonamientos, "
            "cruce o terminación en T (abutting), espejos de falla, meteorización diferencial, "
            "coronas de deslizamiento, cárcavas o escarpes"
        ),
        "ejemplos_tipo": "fallas_y_lineamientos, diaclasas_afloramiento, geoforma_y_divisorias, cicatriz_deslizamiento, red_carcavas",
    },
    "suelos": {
        "rol": (
            "físico de suelos, edafólogo e hidrogeólogo especialista en medios "
            "porosos fractales, grietas de desecación y teoría de percolación"
        ),
        "objeto": "imagen de grietas de desecación, macroporos, corte de suelo o lámina delgada edáfica/rocosa",
        "titulo_rasgos": "Rasgos Edáficos y de Porosidad Observados",
        "titulo_estrategias": "Hidráulica del Medio Poroso y Percolación",
        "titulo_biomimesis": "Aplicaciones a Restauración de Suelos y Recarga Hídrica",
        "labels_ident": {
            "tipo_estructura": "Estructura edáfica / porosa",
            "arquitectura_copa": "Patrón de agregación o fisuración",
            "posible_grupo_funcional": "Clase de infiltración / percolación",
            "taxonomia_tentativa": "Textura o proceso formador tentativo",
        },
        "labels_dim": {
            "fotosintesis": ("Estructura porosa / agrietamiento", "#92400e"),
            "gestion_agua": ("Densidad de fisuras e infiltración", "#0f766e"),
            "adaptacion_viento": ("Conectividad de percolación (bucles)", "#2563eb"),
            "microclima_e_intercepcion": ("Anisotropía del medio poroso", "#b45309"),
        },
        "instruccion_rasgos": (
            "polígonos de desecación (triangulares, pentagonales, hexagonales), ancho relativo de grietas "
            "primarias y secundarias, distribución de vacíos/macroporos, raíces finas o materia orgánica visible"
        ),
        "ejemplos_tipo": "grietas_desecacion, macroporos_suelo, lamina_roca_fracturada, frente_infiltracion",
    },
    "atmosfera": {
        "rol": (
            "físico atmosférico, hidrometeorólogo y especialista en turbulencia "
            "y campos geofísicos multifractales (Lovejoy, Schertzer, Kolmogorov)"
        ),
        "objeto": "fotografía de nubes, eco de radar meteorológico, vórtice fluvial o patrón de turbulencia",
        "titulo_rasgos": "Rasgos Convectivos y de Fluido Observados",
        "titulo_estrategias": "Dinámica Atmosférica / de Fluidos Integrada",
        "titulo_biomimesis": "Aplicaciones a Monitoreo Hidrometeorológico y Diseño Fluídico",
        "labels_ident": {
            "tipo_estructura": "Tipo de formación fluida",
            "arquitectura_copa": "Morfología convectiva / turbulenta",
            "posible_grupo_funcional": "Régimen energético probable",
            "taxonomia_tentativa": "Género nuboso / fenómeno tentativo",
        },
        "labels_dim": {
            "fotosintesis": ("Geometría fractal de nubes / lluvia", "#0369a1"),
            "gestion_agua": ("Escala y densidad de filamentos", "#0f766e"),
            "adaptacion_viento": ("Jerarquía de celdas y vórtices", "#2563eb"),
            "microclima_e_intercepcion": ("Alineamiento y turbulencia", "#b45309"),
        },
        "instruccion_rasgos": (
            "contornos cumuliformes vs. estratiformes, bandas organizadas, bordes filamentosos o difusos, "
            "núcleos de máxima reflectividad/luminancia, espirales o remolinos en cascada de escalas"
        ),
        "ejemplos_tipo": "nube_convectiva, sistema_estratiforme, campo_radar_lluvia, vortice_fluvial",
    },
    "paisaje": {
        "rol": (
            "ecólogo del paisaje especialista en mosaicos de coberturas, bordes "
            "fractales, fragmentación y contabilidad ecosistémica (FRAGSTATS / SEEA-EA)"
        ),
        "objeto": "imagen satelital, dron o mapa de mosaico de coberturas y corredores riparios",
        "titulo_rasgos": "Rasgos del Mosaico del Paisaje Observados",
        "titulo_estrategias": "Conectividad, Bordes y Dinámica de Fragmentación",
        "titulo_biomimesis": "Lineamientos de Restauración y Corredores Ecológicos",
        "labels_ident": {
            "tipo_estructura": "Tipo de mosaico paisajístico",
            "arquitectura_copa": "Configuración espacial (parches/corredores)",
            "posible_grupo_funcional": "Estado de integridad / transición",
            "taxonomia_tentativa": "Contexto ecológico / bioma tentativo",
        },
        "labels_dim": {
            "fotosintesis": ("Complejidad del mosaico espacial", "#0f766e"),
            "gestion_agua": ("Densidad de borde y corredores", "#15803d"),
            "adaptacion_viento": ("Continuidad y conectividad de red", "#2563eb"),
            "microclima_e_intercepcion": ("Orientación de gradientes del paisaje", "#b45309"),
        },
        "instruccion_rasgos": (
            "matriz dominante (bosque, pasto, páramo, cultivo), grado de borde abrupto vs. ecotono gradual, "
            "franjas riparias continuas o interrumpidas, stepping stones y frentes de transformación"
        ),
        "ejemplos_tipo": "mosaico_bosque_pasto, corredor_ripario, complejo_paramo_humedal, frente_deforestacion",
    },
    "biologia": {
        "rol": (
            "biólogo estructural, micólogo y especialista en morfogénesis y "
            "biomímesis de redes orgánicas (D'Arcy Thompson, Murray, Boddy)"
        ),
        "objeto": "fotografía o micrografía de micelio fúngico, liquen, musgo, venación alar o coral",
        "titulo_rasgos": "Rasgos Biológicos y Estructurales Observados",
        "titulo_estrategias": "Estrategia de Crecimiento y Transporte en Redes Orgánicas",
        "titulo_biomimesis": "Principios Bioinspirados para Redes Resilientes",
        "labels_ident": {
            "tipo_estructura": "Estructura biológica",
            "arquitectura_copa": "Patrón de crecimiento / simetría",
            "posible_grupo_funcional": "Estrategia de exploración / soporte",
            "taxonomia_tentativa": "Grupo biológico tentativo",
        },
        "labels_dim": {
            "fotosintesis": ("Arquitectura orgánica / crecimiento", "#db2777"),
            "gestion_agua": ("Densidad de hifas / filamentos", "#0f766e"),
            "adaptacion_viento": ("Anastomosis y redundancia biológica", "#2563eb"),
            "microclima_e_intercepcion": ("Simetría y orientación estructural", "#b45309"),
        },
        "instruccion_rasgos": (
            "crecimiento radial vs. polarizado, presencia de hifas gruesas (rizomorfos), anastomosis/mallas "
            "cerradas, lóbulos talinos, esporofitos o simetría espiral/bilateral"
        ),
        "ejemplos_tipo": "red_micelio, liquen_folioso, musgo_paramo, venacion_alar, coral_ramificado",
    },
    "calibracion": {
        "rol": (
            "matemático aplicado y auditor científico de algoritmos de geometría "
            "fractal computacional y análisis de redes"
        ),
        "objeto": "patrón geométrico sintético de calibración matemática",
        "titulo_rasgos": "Rasgos Geométricos del Patrón de Calibración",
        "titulo_estrategias": "Auditoría de Exactitud Algorítmica y Pedagógica",
        "titulo_biomimesis": "Referencia de Transferencia Didáctica y Control de Calidad",
        "labels_ident": {
            "tipo_estructura": "Patrón matemático",
            "arquitectura_copa": "Regla de generación / simetría",
            "posible_grupo_funcional": "Uso en calibración / docencia",
            "taxonomia_tentativa": "Familia fractal teórica",
        },
        "labels_dim": {
            "fotosintesis": ("Exactitud fractal (Box-Counting)", "#475569"),
            "gestion_agua": ("Verificación de escala física", "#0f766e"),
            "adaptacion_viento": ("Topología teórica vs. medida", "#2563eb"),
            "microclima_e_intercepcion": ("Simetría y direccionalidad patrón", "#b45309"),
        },
        "instruccion_rasgos": (
            "autosimilitud exacta, regularidad de ángulos de bifurcación, uniformidad de trazos, "
            "presencia de ciclos/mallas cerradas y posibles artefactos de discretización en píxel"
        ),
        "ejemplos_tipo": "arbol_davinci_sintetico, red_drenaje_sintetica, malla_urbana_sintetica, diaclasas_sinteticas",
    },
}


def obtener_perfil_dominio_ia(tipologia: Optional[str] = None) -> Dict[str, Any]:
    k = str(tipologia or "vegetacion").strip().lower()
    return PERFILES_IA_DOMINIO.get(k, PERFILES_IA_DOMINIO["vegetacion"])


def construir_etiquetas_ui(tipologia: Optional[str] = None) -> Dict[str, Any]:
    p = obtener_perfil_dominio_ia(tipologia)
    return {
        "titulo_rasgos": p["titulo_rasgos"],
        "titulo_estrategias": p["titulo_estrategias"],
        "titulo_biomimesis": p["titulo_biomimesis"],
        "labels_ident": dict(p["labels_ident"]),
        "labels_dim": dict(p["labels_dim"]),
    }


# ==============================================================================
# 2. ESQUEMA JSON ESTRICTO (RETROCOMPATIBLE Y MULTITIPOLOGÍA)
# ==============================================================================
SCHEMA_BIOMIMESIS: Dict[str, Any] = {
    "type": "OBJECT",
    "required": [
        "identificacion_visual",
        "rasgos_botanicos_observados",
        "estrategias_evolutivas",
        "principios_biomimeticos",
        "calidad_y_limitaciones",
    ],
    "properties": {
        "identificacion_visual": {
            "type": "OBJECT",
            "required": [
                "tipo_estructura",
                "arquitectura_copa",
                "posible_grupo_funcional",
                "taxonomia_tentativa",
            ],
            "properties": {
                "tipo_estructura": {
                    "type": "STRING",
                    "description": "Clasificación concisa de la estructura según el dominio analizado (sin espacios si es posible o frase breve).",
                },
                "arquitectura_copa": {
                    "type": "STRING",
                    "description": "Patrón geométrico/morfológico principal (ej. aparasolada, dendrítico, damero ortogonal, familias conjugadas).",
                },
                "posible_grupo_funcional": {
                    "type": "STRING",
                    "description": "Rol funcional, régimen hidrológico, compacidad urbana o comportamiento estructural probable.",
                },
                "taxonomia_tentativa": {
                    "type": "STRING",
                    "description": "Clasificación específica (taxonomía, litología, control tectónico o proceso formador) solo si la imagen lo sustenta; de lo contrario 'No concluyente desde la imagen'.",
                },
            },
        },
        "rasgos_botanicos_observados": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "required": ["rasgo", "evidencia_visual", "confianza"],
                "properties": {
                    "rasgo": {"type": "STRING"},
                    "evidencia_visual": {"type": "STRING"},
                    "confianza": {"type": "STRING", "enum": ["alta", "media", "baja"]},
                },
            },
        },
        "estrategias_evolutivas": {
            "type": "OBJECT",
            "required": list(CLAVES_ESTRATEGIAS),
            "properties": {
                k: {
                    "type": "OBJECT",
                    "required": ["estrategia", "vinculo_morfometrico"],
                    "properties": {
                        "estrategia": {"type": "STRING"},
                        "vinculo_morfometrico": {"type": "STRING"},
                    },
                }
                for k in CLAVES_ESTRATEGIAS
            },
        },
        "principios_biomimeticos": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "required": ["principio", "aplicacion_potencial"],
                "properties": {
                    "principio": {"type": "STRING"},
                    "aplicacion_potencial": {"type": "STRING"},
                },
            },
        },
        "calidad_y_limitaciones": {
            "type": "OBJECT",
            "required": ["nivel_confianza_global", "advertencias"],
            "properties": {
                "nivel_confianza_global": {
                    "type": "STRING",
                    "enum": ["alto", "medio", "bajo"],
                },
                "advertencias": {
                    "type": "ARRAY",
                    "items": {"type": "STRING"},
                },
            },
        },
    },
}


# ==============================================================================
# 3. UTILIDADES DE ESTADO, IMAGEN Y CONSTRUCCIÓN DE PROMPT MULTITIPOLOGÍA
# ==============================================================================
def verificar_disponibilidad_ia(api_key: Optional[str] = None) -> Dict[str, Any]:
    """Verifica si el SDK google-genai y una clave válida están disponibles."""
    sdk_ok = False
    try:
        from google import genai  # noqa: F401
        sdk_ok = True
    except Exception:
        sdk_ok = False

    clave_efectiva = (
        (api_key or "").strip()
        or os.environ.get("GEMINI_API_KEY", "").strip()
        or os.environ.get("GOOGLE_API_KEY", "").strip()
    )
    key_ok = bool(clave_efectiva)

    if sdk_ok and key_ok:
        estado = "listo"
        detalle = "SDK google-genai y clave API activos."
    elif not sdk_ok:
        estado = "sin_sdk"
        detalle = "Falta instalar el paquete 'google-genai' en el entorno."
    else:
        estado = "sin_api_key"
        detalle = "Configura GEMINI_API_KEY en .streamlit/secrets.toml o variable de entorno."

    return {
        "disponible": sdk_ok and key_ok,
        "sdk_instalado": sdk_ok,
        "api_key_presente": key_ok,
        "estado": estado,
        "detalle": detalle,
    }


def preparar_imagen_para_vision(
    image_input: Union[bytes, Image.Image],
    max_dim: int = 1024,
    quality: int = 85,
) -> bytes:
    """Normaliza y comprime la fotografía a JPEG ligero (máx. 1024 px) para la API."""
    if isinstance(image_input, bytes):
        img = Image.open(io.BytesIO(image_input))
    else:
        img = image_input

    img_rgb = img.convert("RGB")
    img_rgb.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)

    buf = io.BytesIO()
    img_rgb.save(buf, format="JPEG", quality=quality, optimize=True)
    return buf.getvalue()


def construir_prompt_biomimesis(
    metricas_compactas: Dict[str, Any],
    diagnostico_deterministico: Dict[str, Any],
    contexto_territorial: Optional[Dict[str, Any]] = None,
    tipologia: Optional[str] = None,
    subtipo: Optional[str] = None,
) -> str:
    """
    Construye un prompt científico adaptado a cualquiera de las 9 tipologías de la
    Fractaloteca, anclado a las métricas medidas y a la escala física calibrada.
    """
    tip_eff = str(
        tipologia
        or metricas_compactas.get("tipologia")
        or diagnostico_deterministico.get("tipologia")
        or "vegetacion"
    ).strip().lower()
    sub_eff = str(subtipo or metricas_compactas.get("subtipo") or "").strip() or None

    perfil = obtener_perfil_dominio_ia(tip_eff)
    tip_meta = ft.obtener_tipologia(tip_eff)
    contexto = contexto_territorial or {}
    territorio = contexto.get("territorio") or "No especificado"
    zona_vida = contexto.get("zona_vida") or "No especificada"
    region = contexto.get("region_subregion") or ""
    cuenca = contexto.get("cuenca") or ""
    sesion = contexto.get("sesion_coleccion") or ""

    me = metricas_compactas.get("metricas_escaladas") or {}
    escala_ok = bool(me.get("escala_calibrada"))
    if escala_ok:
        regla_escala = (
            f"La imagen SÍ tiene escala física calibrada (ancho escena = {me.get('ancho_escena_u')} {me.get('unidad')}; "
            f"{me.get('nombre_metrica_densidad')} = {me.get('densidad_red_dominio')} {me.get('unidad_densidad')}; "
            f"longitud total = {me.get('longitud_total_red')} {me.get('unidad')}; "
            f"área envolvente = {me.get('area_dominio_hull')} {me.get('unidad_area')}). "
            "Cita explícitamente estas unidades físicas reales en tu análisis."
        )
    else:
        regla_escala = (
            "La imagen NO tiene escala física calibrada (trabaja solo en píxeles y métricas adimensionales). "
            "PROHIBIDO inventar tamaños en cm, m, km o km²; adviértelo en 'calidad_y_limitaciones'."
        )

    payload_evidencia = {
        "tipologia_fractaloteca": {
            "id": tip_eff,
            "nombre": tip_meta["nombre"],
            "subtipo": sub_eff,
            "referentes": tip_meta["referentes"],
        },
        "contexto_territorial": {
            "territorio": territorio,
            "region_subregion": region or "No especificada",
            "cuenca": cuenca or "No especificada",
            "zona_vida_holdridge": zona_vida,
            "sesion_coleccion": sesion or "No especificada",
        },
        "metricas_morfometricas_medidas": metricas_compactas,
        "reglas_combinatorias_activadas": diagnostico_deterministico.get("reglas_combinatorias", []),
        "alertas_de_segmentacion": diagnostico_deterministico.get("alertas_calidad", []),
    }

    lbls_d = perfil["labels_dim"]
    lbls_i = perfil["labels_ident"]

    return (
        f"Eres un {perfil['rol']}. Analiza la {perfil['objeto']} adjunta "
        "integrando OBLIGATORIAMENTE los siguientes datos morfométricos y topológicos "
        "medidos sobre la imagen (son hechos determinísticos; NO inventes cifras distintas "
        "ni contradigas los valores entregados):\n\n"
        f"{json.dumps(payload_evidencia, ensure_ascii=False, indent=2, default=str)}\n\n"
        f"Regla de escala física: {regla_escala}\n\n"
        "Instrucciones estrictas (usa terminología 100% propia de la tipología "
        f"'{tip_meta['nombre']}', sin emplear vocabulario ajeno como 'copa' o 'hojas' "
        "cuando la imagen no sea vegetación):\n"
        f"1. En 'identificacion_visual', llena cada llave con este significado exacto:\n"
        f"   - 'tipo_estructura' -> {lbls_i['tipo_estructura']} (ejemplos: {perfil['ejemplos_tipo']}).\n"
        f"   - 'arquitectura_copa' -> {lbls_i['arquitectura_copa']}.\n"
        f"   - 'posible_grupo_funcional' -> {lbls_i['posible_grupo_funcional']}.\n"
        f"   - 'taxonomia_tentativa' -> {lbls_i['taxonomia_tentativa']} (solo si la imagen lo sustenta; si no, 'No concluyente desde la imagen').\n"
        f"2. En 'rasgos_botanicos_observados', reporta entre 3 y 6 rasgos visibles que una máscara binaria 2D "
        f"no captura por sí sola ({perfil['instruccion_rasgos']}). No inventes rasgos ausentes.\n"
        "3. En 'estrategias_evolutivas', conserva exactamente las 4 llaves JSON pero redáctalas con este significado:\n"
        f"   - 'fotosintesis' -> {lbls_d['fotosintesis'][0]}.\n"
        f"   - 'gestion_agua' -> {lbls_d['gestion_agua'][0]}.\n"
        f"   - 'adaptacion_viento' -> {lbls_d['adaptacion_viento'][0]}.\n"
        f"   - 'microclima_e_intercepcion' -> {lbls_d['microclima_e_intercepcion'][0]}.\n"
        "   Cita explícitamente las métricas medidas (D₂D, Λ, Horton–Strahler Rb, azimut, entropía H, sinuosidad, ciclos o densidad escalada) en 'vinculo_morfometrico'.\n"
        "4. En 'principios_biomimeticos', propón de 2 a 3 aprendizajes o soluciones de ingeniería, "
        "ordenamiento territorial, gestión hídrica, hidrogeología o restauración ecológica aplicables en Antioquia/Colombia.\n"
        "5. En 'calidad_y_limitaciones', reporta limitaciones de la imagen (resolución, oclusión, distorsión, "
        "falta de escala física o fondo complejo) junto con las alertas de segmentación.\n"
        "Responde estrictamente en español y exclusivamente en JSON válido siguiendo el esquema."
    )


# ==============================================================================
# 4. NORMALIZACIÓN DEFENSIVA Y RESPALDO DETERMINÍSTICO MULTITIPOLOGÍA
# ==============================================================================
def normalizar_respuesta_biomimetica(
    raw_data: Dict[str, Any],
    origen: str = "gemini_multimodal",
    advertencias_extra: Optional[List[str]] = None,
    tipologia: Optional[str] = None,
    subtipo: Optional[str] = None,
) -> Dict[str, Any]:
    """Garantiza un contrato JSON completo, retrocompatible y etiquetado por dominio."""
    data = raw_data if isinstance(raw_data, dict) else {}
    tip_eff = str(tipologia or data.get("tipologia") or "vegetacion").strip().lower()
    sub_eff = str(subtipo or data.get("subtipo") or "").strip() or None

    ident_raw = data.get("identificacion_visual") or {}
    ident = {
        "tipo_estructura": str(ident_raw.get("tipo_estructura") or sub_eff or "no_determinado"),
        "arquitectura_copa": str(ident_raw.get("arquitectura_copa") or "No determinada"),
        "posible_grupo_funcional": str(ident_raw.get("posible_grupo_funcional") or "No determinado"),
        "taxonomia_tentativa": str(ident_raw.get("taxonomia_tentativa") or "No concluyente desde la imagen"),
    }

    rasgos_limpios: List[Dict[str, str]] = []
    for item in data.get("rasgos_botanicos_observados") or []:
        if isinstance(item, dict) and item.get("rasgo"):
            conf = str(item.get("confianza") or "media").lower()
            if conf not in ("alta", "media", "baja"):
                conf = "media"
            rasgos_limpios.append(
                {
                    "rasgo": str(item.get("rasgo", "")),
                    "evidencia_visual": str(item.get("evidencia_visual", "")),
                    "confianza": conf,
                }
            )

    est_raw = data.get("estrategias_evolutivas") or {}
    estrategias: Dict[str, Dict[str, str]] = {}
    for clave in CLAVES_ESTRATEGIAS:
        bloque = est_raw.get(clave) or {}
        estrategias[clave] = {
            "estrategia": str(bloque.get("estrategia") or "Sin síntesis disponible."),
            "vinculo_morfometrico": str(bloque.get("vinculo_morfometrico") or "Basado en geometría 2D proyectada."),
        }

    principios_limpios: List[Dict[str, str]] = []
    for item in data.get("principios_biomimeticos") or []:
        if isinstance(item, dict) and item.get("principio"):
            principios_limpios.append(
                {
                    "principio": str(item.get("principio", "")),
                    "aplicacion_potencial": str(
                        item.get("aplicacion_potencial") or item.get("aplicacion") or ""
                    ),
                }
            )

    cal_raw = data.get("calidad_y_limitaciones") or {}
    conf_global = str(cal_raw.get("nivel_confianza_global") or "medio").lower()
    if conf_global not in ("alto", "medio", "bajo"):
        conf_global = "medio"

    advertencias = [str(a) for a in (cal_raw.get("advertencias") or []) if str(a).strip()]
    for adv in advertencias_extra or []:
        if adv and adv not in advertencias:
            advertencias.append(adv)

    return {
        "origen_analisis": origen,
        "tipologia": tip_eff,
        "subtipo": sub_eff,
        "etiquetas_ui": construir_etiquetas_ui(tip_eff),
        "identificacion_visual": ident,
        "rasgos_botanicos_observados": rasgos_limpios,
        "estrategias_evolutivas": estrategias,
        "principios_biomimeticos": principios_limpios,
        "calidad_y_limitaciones": {
            "nivel_confianza_global": conf_global,
            "advertencias": advertencias,
        },
    }


def construir_respaldo_deterministico(
    metricas_compactas: Dict[str, Any],
    diagnostico_deterministico: Dict[str, Any],
    motivo: str,
    tipologia: Optional[str] = None,
    subtipo: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Construye una respuesta válida bajo el mismo esquema JSON para cualquiera de las
    9 tipologías usando el diagnóstico determinístico de fractal_engine.py.
    """
    tip_eff = str(
        tipologia
        or metricas_compactas.get("tipologia")
        or diagnostico_deterministico.get("tipologia")
        or "vegetacion"
    ).strip().lower()
    sub_eff = str(subtipo or metricas_compactas.get("subtipo") or "").strip() or None
    dims_dict = diagnostico_deterministico.get("dimensiones", {})
    dims_list = list(dims_dict.values())

    def _dim_at(idx: int) -> Dict[str, Any]:
        return dims_list[idx] if idx < len(dims_list) and isinstance(dims_list[idx], dict) else {}

    df = metricas_compactas.get("dimension_fractal_2d")
    lac = metricas_compactas.get("lacunaridad_media")
    por = metricas_compactas.get("porosidad_optica_pct")
    dv = metricas_compactas.get("razon_davinci_mediana")
    ang = metricas_compactas.get("angulo_mediano_deg")
    rb = metricas_compactas.get("relacion_bifurcacion_rb")
    az = metricas_compactas.get("azimut_dominante_deg")
    ent = metricas_compactas.get("entropia_orientacion")
    sinu = metricas_compactas.get("sinuosidad_media")
    cic = metricas_compactas.get("n_ciclos_cerrados")
    me = metricas_compactas.get("metricas_escaladas") or {}

    if me.get("escala_calibrada"):
        evid_escala = (
            f" | {me.get('nombre_metrica_densidad')}: "
            f"{me.get('densidad_red_dominio')} {me.get('unidad_densidad')}"
        )
    else:
        evid_escala = " | Sin escala física calibrada"

    if tip_eff == "vegetacion":
        evid_txt = f"D₂D={df}, Λ={lac}, porosidad={por}%, ángulo={ang}°, Da Vinci ρ={dv}, Rb={rb}{evid_escala}."
        vinc = [
            f"D₂D = {df}, Λ = {lac}.",
            f"Da Vinci ρ = {dv}, ángulo = {ang}°, Rb = {rb}.",
            f"Porosidad = {por}%, Λ = {lac}.",
            f"Rugosidad = {metricas_compactas.get('rugosidad_borde')}, porosidad = {por}%.",
        ]
    else:
        evid_txt = (
            f"D₂D={df}, Λ={lac}, Rb={rb}, ciclos={cic}, azimut={az}°, "
            f"entropía H={ent}, sinuosidad={sinu}{evid_escala}."
        )
        vinc = [
            f"D₂D = {df}, Λ = {lac}, R² = {metricas_compactas.get('r2_ajuste')}.",
            f"Azimut = {az}°, H = {ent}{evid_escala}.",
            f"Orden = {metricas_compactas.get('orden_strahler_max')}, ciclos = {cic}, sinuosidad = {sinu}.",
            f"Anisotropía = {metricas_compactas.get('anisotropia_direccional')}, porosidad = {por}%.",
        ]

    # Mapeo seguro a las 4 llaves canónicas según orden del motor determinístico
    if tip_eff == "vegetacion" and "fotosintesis" in dims_dict:
        d0, d1, d2, d3 = (
            dims_dict.get("fotosintesis", {}),
            dims_dict.get("agua", {}),
            dims_dict.get("viento", {}),
            dims_dict.get("niebla", {}),
        )
    else:
        d0, d1, d2, d3 = _dim_at(0), _dim_at(1), _dim_at(2), _dim_at(3)

    principios = [
        {
            "principio": p.get("principio", ""),
            "aplicacion_potencial": p.get("aplicacion", ""),
        }
        for p in diagnostico_deterministico.get("principios_biomimeticos", [])
    ]

    cal_map = {"alta": "alto", "media": "medio", "baja": "bajo"}
    conf_det = cal_map.get(str(diagnostico_deterministico.get("calidad_global", "media")).lower(), "medio")

    raw = {
        "identificacion_visual": {
            "tipo_estructura": sub_eff or tip_eff,
            "arquitectura_copa": d0.get("categoria", "No determinada"),
            "posible_grupo_funcional": d1.get("categoria", "No determinado"),
            "taxonomia_tentativa": "Requiere capa de visión multimodal activa.",
        },
        "rasgos_botanicos_observados": [
            {
                "rasgo": f"Morfometría proyectada 2D — {ft.obtener_tipologia(tip_eff)['nombre']}",
                "evidencia_visual": evid_txt,
                "confianza": "media",
            }
        ],
        "estrategias_evolutivas": {
            "fotosintesis": {"estrategia": d0.get("interpretacion", ""), "vinculo_morfometrico": vinc[0]},
            "gestion_agua": {"estrategia": d1.get("interpretacion", ""), "vinculo_morfometrico": vinc[1]},
            "adaptacion_viento": {"estrategia": d2.get("interpretacion", ""), "vinculo_morfometrico": vinc[2]},
            "microclima_e_intercepcion": {"estrategia": d3.get("interpretacion", ""), "vinculo_morfometrico": vinc[3]},
        },
        "principios_biomimeticos": principios,
        "calidad_y_limitaciones": {
            "nivel_confianza_global": conf_det,
            "advertencias": list(diagnostico_deterministico.get("alertas_calidad", [])),
        },
    }

    return normalizar_respuesta_biomimetica(
        raw,
        origen="respaldo_deterministico",
        advertencias_extra=[f"Modo respaldo local activo: {motivo}"],
        tipologia=tip_eff,
        subtipo=sub_eff,
    )


# ==============================================================================
# 5. EJECUTOR PRINCIPAL MULTIMODAL (GEMINI + FALLBACK SEGURO)
# ==============================================================================
def ejecutar_lectura_biomimetica(
    image_input: Union[bytes, Image.Image],
    metricas_compactas: Dict[str, Any],
    diagnostico_deterministico: Dict[str, Any],
    api_key: Optional[str] = None,
    contexto_territorial: Optional[Dict[str, Any]] = None,
    modelo: str = MODELO_DEFAULT,
    permitir_respaldo_local: bool = True,
    tipologia: Optional[str] = None,
    subtipo: Optional[str] = None,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """
    Ejecuta el análisis híbrido multitipología (imagen + métricas exactas + escala física)
    con reintentos automáticos ante picos temporales (503 / 429).
    """
    tip_eff = str(
        tipologia
        or metricas_compactas.get("tipologia")
        or diagnostico_deterministico.get("tipologia")
        or "vegetacion"
    ).strip().lower()
    sub_eff = str(subtipo or metricas_compactas.get("subtipo") or "").strip() or None

    disp = verificar_disponibilidad_ia(api_key)
    clave_efectiva = (
        (api_key or "").strip()
        or os.environ.get("GEMINI_API_KEY", "").strip()
        or os.environ.get("GOOGLE_API_KEY", "").strip()
    )

    if not disp["disponible"]:
        meta = {
            "exito_ia": False,
            "modelo": modelo,
            "tipologia": tip_eff,
            "estado": disp["estado"],
            "mensaje": disp["detalle"],
        }
        if permitir_respaldo_local:
            return (
                construir_respaldo_deterministico(
                    metricas_compactas,
                    diagnostico_deterministico,
                    disp["detalle"],
                    tipologia=tip_eff,
                    subtipo=sub_eff,
                ),
                meta,
            )
        raise RuntimeError(disp["detalle"])

    import time
    from google import genai
    from google.genai import types

    img_jpeg = preparar_imagen_para_vision(image_input, max_dim=1024, quality=85)
    prompt = construir_prompt_biomimesis(
        metricas_compactas,
        diagnostico_deterministico,
        contexto_territorial,
        tipologia=tip_eff,
        subtipo=sub_eff,
    )

    client = genai.Client(api_key=clave_efectiva)
    parte_imagen = types.Part.from_bytes(data=img_jpeg, mime_type="image/jpeg")

    texto_json = ""
    esquema_estricto_usado = True
    intentos_realizados = 0

    def _es_error_transitorio(err: Exception) -> bool:
        msg = str(err).upper()
        return any(
            tok in msg
            for tok in ("503", "429", "UNAVAILABLE", "RESOURCE_EXHAUSTED", "HIGH DEMAND", "OVERLOADED")
        )

    try:
        for intento in range(3):
            intentos_realizados = intento + 1
            try:
                try:
                    response = client.models.generate_content(
                        model=modelo,
                        contents=[parte_imagen, prompt],
                        config=types.GenerateContentConfig(
                            response_mime_type="application/json",
                            response_schema=SCHEMA_BIOMIMESIS,
                            temperature=0.2,
                        ),
                    )
                    texto_json = response.text or ""
                except Exception as err_schema:
                    if _es_error_transitorio(err_schema):
                        raise
                    esquema_estricto_usado = False
                    response = client.models.generate_content(
                        model=modelo,
                        contents=[parte_imagen, prompt],
                        config=types.GenerateContentConfig(
                            response_mime_type="application/json",
                            temperature=0.2,
                        ),
                    )
                    texto_json = response.text or ""
                break
            except Exception as err_try:
                if intento < 2 and _es_error_transitorio(err_try):
                    time.sleep(1.5 * (intento + 1))
                    continue
                raise

        texto_limpio = texto_json.strip()
        if texto_limpio.startswith("```"):
            texto_limpio = texto_limpio.strip("`").lstrip("json").strip()

        parsed = json.loads(texto_limpio)
        normalizado = normalizar_respuesta_biomimetica(
            parsed,
            origen=f"gemini_multimodal ({modelo})",
            advertencias_extra=diagnostico_deterministico.get("alertas_calidad", []),
            tipologia=tip_eff,
            subtipo=sub_eff,
        )
        return normalizado, {
            "exito_ia": True,
            "modelo": modelo,
            "tipologia": tip_eff,
            "esquema_estricto": esquema_estricto_usado,
            "intentos": intentos_realizados,
            "bytes_enviados": len(img_jpeg),
            "estado": "ok",
            "mensaje": f"Lectura multimodal completada ({tip_eff}).",
        }

    except Exception as exc:
        err_msg = f"Error consultando {modelo}: {exc}"
        meta_err = {
            "exito_ia": False,
            "modelo": modelo,
            "tipologia": tip_eff,
            "intentos": intentos_realizados,
            "estado": "error_api",
            "mensaje": err_msg,
        }
        if permitir_respaldo_local:
            return (
                construir_respaldo_deterministico(
                    metricas_compactas,
                    diagnostico_deterministico,
                    err_msg,
                    tipologia=tip_eff,
                    subtipo=sub_eff,
                ),
                meta_err,
            )
        raise RuntimeError(err_msg) from exc


# ==============================================================================
# 6. AUTODIAGNÓSTICO INTEGRADO MULTITIPOLOGÍA (9 DOMINIOS)
# ==============================================================================
if __name__ == "__main__":
    try:
        from modules import fractal_engine as fe
    except ImportError:
        import fractal_engine as fe

    print("Ejecutando autodiagnóstico multitipología de biomimesis_ai.py (Fase 3B)...")
    disp = verificar_disponibilidad_ia()
    print(f"  Estado IA      : {disp['estado']} ({disp['detalle']})")

    pruebas = [
        ("vegetacion", "arbol_completo", "arbol_davinci", "contraluz", "m", 15.0),
        ("hidrologia", "cuenca_dendritica", "red_drenaje_sintetica", "red_lineal", "km", 12.0),
        ("urbano", "trama_vial", "malla_urbana_sintetica", "contraluz", "km", 2.0),
        ("relieve", "diaclasas_afloramiento", "red_fracturas_sintetica", "contraluz", "m", 6.0),
    ]
    for tip, sub, pat, modo, u, ancho in pruebas:
        img = fe.crear_patron_calibracion(pat, size=512)
        cal = ft.construir_calibracion_escala((512, 512), unidad=u, ancho_escena_val=ancho)
        res_f = fe.ejecutar_analisis_fractal_completo(
            img, modo_segmentacion=modo, tipologia=tip, subtipo=sub, calibracion_escala=cal
        )
        prompt = construir_prompt_biomimesis(
            res_f["metricas_compactas"],
            res_f["diagnostico"],
            {"territorio": "MEDELLIN", "zona_vida": "bh-MB"},
            tipologia=tip,
            subtipo=sub,
        )
        assert f"{u}/" in prompt or f"{u}²" in prompt, f"Falta escala en prompt {tip}"
        resp_loc = construir_respaldo_deterministico(
            res_f["metricas_compactas"],
            res_f["diagnostico"],
            "autodiagnóstico offline",
            tipologia=tip,
            subtipo=sub,
        )
        assert resp_loc["tipologia"] == tip
        assert all(resp_loc["estrategias_evolutivas"][k]["estrategia"] for k in CLAVES_ESTRATEGIAS)
        assert "etiquetas_ui" in resp_loc
        print(
            f"  [{tip.upper():10s}] OK | título_rasgos='{resp_loc['etiquetas_ui']['titulo_rasgos']}' | "
            f"D1='{resp_loc['etiquetas_ui']['labels_dim']['fotosintesis'][0]}' | "
            f"escala en prompt: SÍ"
        )

    # Validar que los 9 dominios tengan perfil IA definido
    for tip_id in ft.FRACTAL_TAXONOMY.keys():
        p = obtener_perfil_dominio_ia(tip_id)
        assert set(p["labels_dim"].keys()) == set(CLAVES_ESTRATEGIAS)
        assert p["rol"] and p["objeto"]
    print(f"  Todos los {len(ft.FRACTAL_TAXONOMY)} dominios de FRACTAL_TAXONOMY cubiertos en biomimesis_ai.py.")
    print("Autodiagnóstico Fase 3B completado con éxito.")