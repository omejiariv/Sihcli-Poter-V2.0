# frontend/modules/biomimesis_ai.py
"""
Capa híbrida de lectura botánica y biomimética (Visión Multimodal + Morfometría)
para la página de Biodiversidad y Servicios Ecosistémicos de SIHCLI-POTER.

Características:
- Sin dependencia directa de Streamlit (testeable desde CLI y reusable).
- Inyecta métricas determinísticas de fractal_engine.py como hechos inmutables.
- Contrato JSON validado (OpenAPI / response_schema + normalizador defensivo).
- Degradación elegante si falta google-genai, la API key o hay fallo de red.
"""

from __future__ import annotations

import io
import json
import os
from typing import Any, Dict, List, Optional, Tuple, Union

from PIL import Image


MODELO_DEFAULT = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")

# ==============================================================================
# 1. ESQUEMA JSON ESTRICTO (COMPATIBLE CON google-genai response_schema)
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
                    "enum": [
                        "arbol_completo",
                        "rama_o_entramado",
                        "hoja_y_nervadura",
                        "planta_herbacea_o_roseta",
                        "otro",
                    ],
                },
                "arquitectura_copa": {
                    "type": "STRING",
                    "description": "Ej. aparasolada, columnar, estratificada, irregular, en embudo",
                },
                "posible_grupo_funcional": {
                    "type": "STRING",
                    "description": "Ej. pionera heliófita, especie de dosel húmedo andino, xerófita, epífita",
                },
                "taxonomia_tentativa": {
                    "type": "STRING",
                    "description": "Familia o género probable solo si hay rasgos claros; si no, indicar 'No concluyente desde silueta/foto'.",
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
            "required": [
                "fotosintesis",
                "gestion_agua",
                "adaptacion_viento",
                "microclima_e_intercepcion",
            ],
            "properties": {
                "fotosintesis": {
                    "type": "OBJECT",
                    "required": ["estrategia", "vinculo_morfometrico"],
                    "properties": {
                        "estrategia": {"type": "STRING"},
                        "vinculo_morfometrico": {"type": "STRING"},
                    },
                },
                "gestion_agua": {
                    "type": "OBJECT",
                    "required": ["estrategia", "vinculo_morfometrico"],
                    "properties": {
                        "estrategia": {"type": "STRING"},
                        "vinculo_morfometrico": {"type": "STRING"},
                    },
                },
                "adaptacion_viento": {
                    "type": "OBJECT",
                    "required": ["estrategia", "vinculo_morfometrico"],
                    "properties": {
                        "estrategia": {"type": "STRING"},
                        "vinculo_morfometrico": {"type": "STRING"},
                    },
                },
                "microclima_e_intercepcion": {
                    "type": "OBJECT",
                    "required": ["estrategia", "vinculo_morfometrico"],
                    "properties": {
                        "estrategia": {"type": "STRING"},
                        "vinculo_morfometrico": {"type": "STRING"},
                    },
                },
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
# 2. UTILIDADES DE ESTADO, IMAGEN Y CONSTRUCCIÓN DE PROMPT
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
) -> str:
    """
    Construye un prompt científico anclado a las métricas reales calculadas por
    fractal_engine.py y al contexto territorial de SIHCLI-POTER.
    """
    contexto = contexto_territorial or {}
    territorio = contexto.get("territorio") or "No especificado"
    zona_vida = contexto.get("zona_vida") or "No especificada"

    reglas = diagnostico_deterministico.get("reglas_combinatorias", [])
    alertas = diagnostico_deterministico.get("alertas_calidad", [])

    payload_evidencia = {
        "contexto_territorial": {
            "territorio": territorio,
            "zona_vida_holdridge": zona_vida,
        },
        "metricas_morfometricas_medidas": metricas_compactas,
        "reglas_combinatorias_activadas": reglas,
        "alertas_de_segmentacion": alertas,
    }

    return (
        "Eres un botánico ecofisiólogo, ecohidrólogo y especialista en biomímesis "
        "de ecosistemas andinos y tropicales. Analiza la fotografía vegetal adjunta "
        "integrando OBLIGATORIAMENTE los siguientes datos morfométricos medidos sobre "
        "la imagen (son hechos determinísticos; NO inventes cifras distintas ni contradigas "
        "los valores entregados):\n\n"
        f"{json.dumps(payload_evidencia, ensure_ascii=False, indent=2)}\n\n"
        "Instrucciones estrictas:\n"
        "1. En 'identificacion_visual', clasifica el tipo de estructura, la arquitectura "
        "de copa, el posible grupo funcional y una taxonomía tentativa SOLO si los rasgos "
        "visibles lo sustentan (de lo contrario escribe 'No concluyente desde la imagen').\n"
        "2. En 'rasgos_botanicos_observados', reporta entre 3 y 6 rasgos visibles que la "
        "máscara binaria 2D no captura por sí sola (ej. filotaxis, forma/tamaño foliar, "
        "ápices goteadores, textura cortical, presencia de epífitas, espinas, nervadura "
        "o flexibilidad de ramillas). No inventes rasgos que no sean visibles.\n"
        "3. En 'estrategias_evolutivas', explica las adaptaciones de fotosíntesis, gestión "
        "del agua, resistencia al viento y microclima/intercepción de niebla, citando de "
        "forma explícita las métricas medidas en el campo 'vinculo_morfometrico'.\n"
        "4. En 'principios_biomimeticos', propón de 2 a 3 soluciones de diseño natural "
        "transferibles a ingeniería hídrica, restauración ecológica o infraestructura verde.\n"
        "5. En 'calidad_y_limitaciones', incorpora cualquier limitación visual (contraluz, "
        "oclusión foliar, falta de escala física, fondo complejo) junto con las alertas "
        "de segmentación.\n"
        "Responde estrictamente en español y exclusivamente en JSON válido siguiendo el esquema."
    )


# ==============================================================================
# 3. NORMALIZACIÓN DEFENSIVA Y RESPALDO DETERMINÍSTICO (OFFLINE)
# ==============================================================================
def normalizar_respuesta_biomimetica(
    raw_data: Dict[str, Any],
    origen: str = "gemini_multimodal",
    advertencias_extra: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Garantiza un contrato JSON completo y seguro para renderizar en UI."""
    data = raw_data if isinstance(raw_data, dict) else {}

    ident_raw = data.get("identificacion_visual") or {}
    ident = {
        "tipo_estructura": str(ident_raw.get("tipo_estructura") or "otro"),
        "arquitectura_copa": str(ident_raw.get("arquitectura_copa") or "No determinada"),
        "posible_grupo_funcional": str(
            ident_raw.get("posible_grupo_funcional") or "No determinado"
        ),
        "taxonomia_tentativa": str(
            ident_raw.get("taxonomia_tentativa") or "No concluyente desde la imagen"
        ),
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
    for clave in (
        "fotosintesis",
        "gestion_agua",
        "adaptacion_viento",
        "microclima_e_intercepcion",
    ):
        bloque = est_raw.get(clave) or {}
        estrategias[clave] = {
            "estrategia": str(bloque.get("estrategia") or "Sin síntesis disponible."),
            "vinculo_morfometrico": str(
                bloque.get("vinculo_morfometrico") or "Basado en geometría 2D proyectada."
            ),
        }

    principios_limpios: List[Dict[str, str]] = []
    for item in data.get("principios_biomimeticos") or []:
        if isinstance(item, dict) and item.get("principio"):
            principios_limpios.append(
                {
                    "principio": str(item.get("principio", "")),
                    "aplicacion_potencial": str(
                        item.get("aplicacion_potencial")
                        or item.get("aplicacion")
                        or ""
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
) -> Dict[str, Any]:
    """
    Construye una respuesta válida bajo el mismo esquema JSON usando solo el
    motor determinístico (Paso 1) cuando la capa multimodal no está activa.
    """
    dims = diagnostico_deterministico.get("dimensiones", {})
    df = metricas_compactas.get("dimension_fractal_2d")
    por = metricas_compactas.get("porosidad_optica_pct")
    dv = metricas_compactas.get("razon_davinci_mediana")
    ang = metricas_compactas.get("angulo_mediano_deg")
    rb = metricas_compactas.get("relacion_bifurcacion_rb")

    principios = [
        {
            "principio": p.get("principio", ""),
            "aplicacion_potencial": p.get("aplicacion", ""),
        }
        for p in diagnostico_deterministico.get("principios_biomimeticos", [])
    ]

    cal_map = {"alta": "alto", "media": "medio", "baja": "bajo"}
    conf_det = cal_map.get(
        str(diagnostico_deterministico.get("calidad_global", "media")).lower(), "medio"
    )

    raw = {
        "identificacion_visual": {
            "tipo_estructura": "arbol_completo",
            "arquitectura_copa": dims.get("viento", {}).get("categoria", "No determinada"),
            "posible_grupo_funcional": dims.get("fotosintesis", {}).get(
                "categoria", "No determinado"
            ),
            "taxonomia_tentativa": "Requiere capa de visión multimodal activa.",
        },
        "rasgos_botanicos_observados": [
            {
                "rasgo": "Morfometría proyectada 2D (solo silueta)",
                "evidencia_visual": (
                    f"D₂D={df}, porosidad={por}%, ángulo mediano={ang}°, "
                    f"Da Vinci ρ={dv}, Horton-Strahler Rb={rb}."
                ),
                "confianza": "media",
            }
        ],
        "estrategias_evolutivas": {
            "fotosintesis": {
                "estrategia": dims.get("fotosintesis", {}).get("interpretacion", ""),
                "vinculo_morfometrico": f"Dimensión fractal proyectada D₂D = {df}.",
            },
            "gestion_agua": {
                "estrategia": dims.get("agua", {}).get("interpretacion", ""),
                "vinculo_morfometrico": f"Da Vinci ρ = {dv}, ángulo = {ang}°, Rb = {rb}.",
            },
            "adaptacion_viento": {
                "estrategia": dims.get("viento", {}).get("interpretacion", ""),
                "vinculo_morfometrico": (
                    f"Porosidad óptica = {por}%, lacunaridad = "
                    f"{metricas_compactas.get('lacunaridad_media')}."
                ),
            },
            "microclima_e_intercepcion": {
                "estrategia": dims.get("niebla", {}).get("interpretacion", ""),
                "vinculo_morfometrico": (
                    f"Rugosidad de borde = {metricas_compactas.get('rugosidad_borde')}, "
                    f"porosidad = {por}%."
                ),
            },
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
    )


# ==============================================================================
# 4. EJECUTOR PRINCIPAL MULTIMODAL (GEMINI + FALLBACK SEGURO)
# ==============================================================================
def ejecutar_lectura_biomimetica(
    image_input: Union[bytes, Image.Image],
    metricas_compactas: Dict[str, Any],
    diagnostico_deterministico: Dict[str, Any],
    api_key: Optional[str] = None,
    contexto_territorial: Optional[Dict[str, Any]] = None,
    modelo: str = MODELO_DEFAULT,
    permitir_respaldo_local: bool = True,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """
    Ejecuta el análisis híbrido (fotografía + métricas exactas de fractal_engine)
    con reintentos automáticos ante picos temporales (503 / 429).
    Retorna (resultado_normalizado, metadata_ejecucion).
    """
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
            "estado": disp["estado"],
            "mensaje": disp["detalle"],
        }
        if permitir_respaldo_local:
            return (
                construir_respaldo_deterministico(
                    metricas_compactas, diagnostico_deterministico, disp["detalle"]
                ),
                meta,
            )
        raise RuntimeError(disp["detalle"])

    import time
    from google import genai
    from google.genai import types

    img_jpeg = preparar_imagen_para_vision(image_input, max_dim=1024, quality=85)
    prompt = construir_prompt_biomimesis(
        metricas_compactas, diagnostico_deterministico, contexto_territorial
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
                    # Si es saturación temporal del servidor, reintenta manteniendo el esquema estricto
                    if _es_error_transitorio(err_schema):
                        raise
                    # Reintento compatible si una versión del SDK/modelo rechaza algún campo de schema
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
        )
        return normalizado, {
            "exito_ia": True,
            "modelo": modelo,
            "esquema_estricto": esquema_estricto_usado,
            "intentos": intentos_realizados,
            "bytes_enviados": len(img_jpeg),
            "estado": "ok",
            "mensaje": "Lectura botánica multimodal completada.",
        }

    except Exception as exc:
        err_msg = f"Error consultando {modelo}: {exc}"
        meta_err = {
            "exito_ia": False,
            "modelo": modelo,
            "intentos": intentos_realizados,
            "estado": "error_api",
            "mensaje": err_msg,
        }
        if permitir_respaldo_local:
            return (
                construir_respaldo_deterministico(
                    metricas_compactas, diagnostico_deterministico, err_msg
                ),
                meta_err,
            )
        raise RuntimeError(err_msg) from exc

# ==============================================================================
# 5. AUTODIAGNÓSTICO INTEGRADO (PASO 1 + PASO 2)
# ==============================================================================
if __name__ == "__main__":
    from modules.fractal_engine import (
        _crear_arbol_sintetico_benchmark,
        ejecutar_analisis_fractal_completo,
    )

    print("Ejecutando autodiagnóstico integrado (fractal_engine + biomimesis_ai)...")
    img_demo = _crear_arbol_sintetico_benchmark(size=512, depth=6, angle_deg=28.0)
    res_f = ejecutar_analisis_fractal_completo(img_demo, modo_segmentacion="contraluz")

    disp = verificar_disponibilidad_ia()
    print(f"  Estado IA      : {disp['estado']} ({disp['detalle']})")

    res_bio, meta = ejecutar_lectura_biomimetica(
        image_input=img_demo,
        metricas_compactas=res_f["metricas_compactas"],
        diagnostico_deterministico=res_f["diagnostico"],
        contexto_territorial={
            "territorio": "Guarne / Oriente Antioqueño",
            "zona_vida": "bh-MB (Bosque Húmedo Montano Bajo)",
        },
        permitir_respaldo_local=True,
    )

    print(f"  Origen salida  : {res_bio['origen_analisis']}")
    print(f"  Llaves contrato: {list(res_bio.keys())}")
    print(f"  Principios biom: {len(res_bio['principios_biomimeticos'])}")
    print(f"  Confianza      : {res_bio['calidad_y_limitaciones']['nivel_confianza_global']}")
    print(f"  Metadata       : {meta}")
