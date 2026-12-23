# frontend/modules/fractal_db.py
"""
Fase 3A — Persistencia geoespacial en Supabase (PostgreSQL + PostGIS) para la
Fractaloteca Territorial y Natural (9 tipologías) de SIHCLI-POTER.

Características:
- 100% retrocompatible con `public.fichas_fractales_vegetales` y sus registros previos
  (las filas existentes heredan automáticamente `tipologia = 'vegetacion'`).
- Migración idempotente automática (`ALTER TABLE ... ADD COLUMN IF NOT EXISTS`).
- Soporta 9 tipologías, subtipos, sesiones/colecciones, región/subregión, cuenca,
  fuente de captura, calibración física de escala y métricas direccionales/topológicas.
- Mantiene intacto el puente con SEEA-EA (Pilar 5) mediante filtro `tipologia='vegetacion'`.
- Extrae coordenadas GPS y altitud desde EXIF y reutiliza `modules.db_manager.get_engine()`.
"""

from __future__ import annotations

import base64
import io
import json
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

import numpy as np
import pandas as pd
from PIL import ExifTags, Image

TABLA_FICHAS_FRACTALES = "fichas_fractales_vegetales"

# Definición centralizada de columnas añadidas por la migración Fractaloteca
COLUMNAS_MIGRACION_FRACTALOTECA: List[Tuple[str, str]] = [
    ("tipologia", "TEXT NOT NULL DEFAULT 'vegetacion'"),
    ("subtipo", "TEXT"),
    ("sesion_coleccion", "TEXT"),
    ("region_subregion", "TEXT"),
    ("cuenca", "TEXT"),
    ("fuente_captura", "TEXT DEFAULT 'campo_foto'"),
    ("escala_calibrada", "BOOLEAN DEFAULT FALSE"),
    ("escala_fisica_m", "DOUBLE PRECISION"),
    ("unidad_escala", "TEXT"),
    ("ancho_escena_u", "DOUBLE PRECISION"),
    ("densidad_red", "DOUBLE PRECISION"),
    ("unidad_densidad", "TEXT"),
    ("longitud_total_red", "DOUBLE PRECISION"),
    ("area_dominio_hull", "DOUBLE PRECISION"),
    ("n_segmentos_red", "INTEGER"),
    ("n_ciclos_cerrados", "INTEGER"),
    ("indice_anastomosis", "DOUBLE PRECISION"),
    ("grado_medio_nodos", "DOUBLE PRECISION"),
    ("sinuosidad_media", "DOUBLE PRECISION"),
    ("azimut_dominante_deg", "DOUBLE PRECISION"),
    ("anisotropia_direccional", "DOUBLE PRECISION"),
    ("entropia_orientacion", "DOUBLE PRECISION"),
    ("metricas_especificas", "JSONB"),
]

NOMBRES_COLUMNAS_MIGRACION = {c[0] for c in COLUMNAS_MIGRACION_FRACTALOTECA}


def obtener_ddl_sql_postgis(postgis_schema: str = "extensions") -> str:
    """Genera el script SQL DDL completo (tabla nueva + columnas Fractaloteca + índices)."""
    geom_type = f"{postgis_schema}.geometry(Point, 4326)" if postgis_schema else "geometry(Point, 4326)"
    cols_extra_sql = ",\n    ".join(f"{col} {ctype}" for col, ctype in COLUMNAS_MIGRACION_FRACTALOTECA)
    return f"""
CREATE EXTENSION IF NOT EXISTS postgis;

CREATE TABLE IF NOT EXISTS public.{TABLA_FICHAS_FRACTALES} (
    id BIGSERIAL PRIMARY KEY,
    creado_en TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    territorio TEXT NOT NULL,
    nivel_escala TEXT,
    zona_vida TEXT,
    nombre_muestra TEXT NOT NULL,
    especie_o_etiqueta TEXT,
    observador TEXT,
    notas_campo TEXT,

    latitud DOUBLE PRECISION NOT NULL,
    longitud DOUBLE PRECISION NOT NULL,
    altitud_msnm DOUBLE PRECISION,
    origen_coordenadas TEXT DEFAULT 'Manual',
    geom {geom_type},

    modo_segmentacion TEXT,
    dimension_fractal_2d DOUBLE PRECISION,
    r2_ajuste DOUBLE PRECISION,
    lacunaridad_media DOUBLE PRECISION,
    porosidad_optica_pct DOUBLE PRECISION,
    rugosidad_borde DOUBLE PRECISION,
    asimetria_copa DOUBLE PRECISION,
    orden_strahler_max INTEGER,
    relacion_bifurcacion_rb DOUBLE PRECISION,
    angulo_mediano_deg DOUBLE PRECISION,
    razon_davinci_mediana DOUBLE PRECISION,
    nodos_bifurcacion INTEGER,
    calidad_global TEXT,

    densidad_dosel_pct DOUBLE PRECISION,
    lai_proxy_estimado DOUBLE PRECISION,
    iteraciones_ramas_sugeridas INTEGER,
    angulo_ramas_label TEXT,

    estructura_visual TEXT,
    arquitectura_copa TEXT,
    grupo_funcional TEXT,
    taxonomia_tentativa TEXT,
    origen_lectura_ia TEXT,

    {cols_extra_sql},

    payload_morfometria JSONB,
    payload_diagnostico JSONB,
    payload_multimodal JSONB,
    thumbnail_b64 TEXT
);

CREATE INDEX IF NOT EXISTS idx_{TABLA_FICHAS_FRACTALES}_geom
    ON public.{TABLA_FICHAS_FRACTALES} USING GIST (geom);

CREATE INDEX IF NOT EXISTS idx_{TABLA_FICHAS_FRACTALES}_territorio
    ON public.{TABLA_FICHAS_FRACTALES} (territorio);

CREATE INDEX IF NOT EXISTS idx_{TABLA_FICHAS_FRACTALES}_creado_en
    ON public.{TABLA_FICHAS_FRACTALES} (creado_en DESC);

CREATE INDEX IF NOT EXISTS idx_{TABLA_FICHAS_FRACTALES}_tipologia
    ON public.{TABLA_FICHAS_FRACTALES} (tipologia);

CREATE INDEX IF NOT EXISTS idx_{TABLA_FICHAS_FRACTALES}_subtipo
    ON public.{TABLA_FICHAS_FRACTALES} (subtipo);

CREATE INDEX IF NOT EXISTS idx_{TABLA_FICHAS_FRACTALES}_sesion
    ON public.{TABLA_FICHAS_FRACTALES} (sesion_coleccion);

CREATE INDEX IF NOT EXISTS idx_{TABLA_FICHAS_FRACTALES}_region
    ON public.{TABLA_FICHAS_FRACTALES} (region_subregion);
""".strip()


def obtener_ddl_migracion_sql() -> str:
    """
    Genera el script SQL idempotente para evolucionar una tabla existente en Supabase
    hacia el esquema completo de la Fractaloteca sin perder ni alterar registros previos.
    """
    alters = "\n".join(
        f"ALTER TABLE public.{TABLA_FICHAS_FRACTALES} ADD COLUMN IF NOT EXISTS {col} {ctype};"
        for col, ctype in COLUMNAS_MIGRACION_FRACTALOTECA
    )
    return f"""-- Migración idempotente Fractaloteca (SIHCLI-POTER)
-- Preserva el 100% de las fichas existentes y las etiqueta como 'vegetacion'.

{alters}

UPDATE public.{TABLA_FICHAS_FRACTALES}
SET tipologia = 'vegetacion'
WHERE tipologia IS NULL OR BTRIM(tipologia) = '';

UPDATE public.{TABLA_FICHAS_FRACTALES}
SET fuente_captura = 'campo_foto'
WHERE fuente_captura IS NULL OR BTRIM(fuente_captura) = '';

CREATE INDEX IF NOT EXISTS idx_{TABLA_FICHAS_FRACTALES}_tipologia
    ON public.{TABLA_FICHAS_FRACTALES} (tipologia);

CREATE INDEX IF NOT EXISTS idx_{TABLA_FICHAS_FRACTALES}_subtipo
    ON public.{TABLA_FICHAS_FRACTALES} (subtipo);

CREATE INDEX IF NOT EXISTS idx_{TABLA_FICHAS_FRACTALES}_sesion
    ON public.{TABLA_FICHAS_FRACTALES} (sesion_coleccion);

CREATE INDEX IF NOT EXISTS idx_{TABLA_FICHAS_FRACTALES}_region
    ON public.{TABLA_FICHAS_FRACTALES} (region_subregion);

CREATE INDEX IF NOT EXISTS idx_{TABLA_FICHAS_FRACTALES}_cuenca
    ON public.{TABLA_FICHAS_FRACTALES} (cuenca);

-- Verificación rápida
SELECT COALESCE(tipologia, 'vegetacion') AS tipologia, COUNT(*) AS n_fichas
FROM public.{TABLA_FICHAS_FRACTALES}
GROUP BY 1
ORDER BY 2 DESC;
""".strip()


# ==============================================================================
# 1. EXTRACCIÓN DE GPS DESDE EXIF, CENTROIDE Y CONVERSORES SEGUROS
# ==============================================================================
def _rational_a_float(val: Any) -> float:
    try:
        if isinstance(val, tuple) and len(val) == 2:
            return float(val[0]) / float(val[1]) if val[1] else 0.0
        return float(val)
    except Exception:
        return 0.0


def _dms_a_decimal(dms: Any, ref: str) -> Optional[float]:
    try:
        if not dms or len(dms) != 3:
            return None
        grados = _rational_a_float(dms[0])
        minutos = _rational_a_float(dms[1])
        segundos = _rational_a_float(dms[2])
        dec = grados + (minutos / 60.0) + (segundos / 3600.0)
        if str(ref).upper().strip() in ("S", "W"):
            dec = -abs(dec)
        return round(dec, 6)
    except Exception:
        return None


def extraer_gps_exif(image_bytes: bytes) -> Dict[str, Any]:
    """Lee latitud, longitud y altitud desde el bloque EXIF de una fotografía."""
    vacio = {"encontrado": False, "lat": None, "lon": None, "altitud_msnm": None}
    try:
        img = Image.open(io.BytesIO(image_bytes))
        exif = img.getexif()
        if not exif:
            return vacio

        gps_ifd = None
        try:
            gps_ifd = exif.get_ifd(0x8825)
        except Exception:
            gps_ifd = None

        if not gps_ifd:
            for tag_id, val in exif.items():
                if ExifTags.TAGS.get(tag_id) == "GPSInfo" and isinstance(val, dict):
                    gps_ifd = val
                    break

        if not gps_ifd:
            return vacio

        gps_named = {ExifTags.GPSTAGS.get(k, k): v for k, v in gps_ifd.items()}
        lat = _dms_a_decimal(gps_named.get("GPSLatitude"), gps_named.get("GPSLatitudeRef", "N"))
        lon = _dms_a_decimal(gps_named.get("GPSLongitude"), gps_named.get("GPSLongitudeRef", "W"))

        if lat is None or lon is None or not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
            return vacio

        alt = None
        if "GPSAltitude" in gps_named:
            alt_val = _rational_a_float(gps_named["GPSAltitude"])
            alt_ref = gps_named.get("GPSAltitudeRef", 0)
            if isinstance(alt_ref, (bytes, bytearray)):
                alt_ref = int.from_bytes(alt_ref, "big")
            alt = round(-alt_val if alt_ref == 1 else alt_val, 1)

        return {"encontrado": True, "lat": lat, "lon": lon, "altitud_msnm": alt}
    except Exception:
        return vacio


def obtener_centroide_territorio(gdf_zona: Any) -> Tuple[float, float]:
    """Devuelve (lat, lon) del centroide de gdf_zona en WGS84 o respaldo Antioquia."""
    try:
        if gdf_zona is not None and not gdf_zona.empty:
            z = gdf_zona.copy()
            if z.crs is None:
                z = z.set_crs(epsg=4326)
            pt = z.to_crs("+proj=cea").centroid.to_crs("EPSG:4326").iloc[0]
            return round(float(pt.y), 6), round(float(pt.x), 6)
    except Exception:
        pass
    return 6.251840, -75.563590


def generar_miniatura_b64(arr_rgb: np.ndarray, max_dim: int = 180, quality: int = 72) -> str:
    """Genera una miniatura JPEG compacta (~5-10 KB) en Base64 para el catálogo visual."""
    img = Image.fromarray(arr_rgb.astype(np.uint8)).convert("RGB")
    img.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality, optimize=True)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def _to_float_or_none(val: Any) -> Optional[float]:
    if val is None:
        return None
    if isinstance(val, (float, np.floating)) and np.isnan(val):
        return None
    try:
        f = float(val)
        return None if np.isnan(f) or np.isinf(f) else f
    except Exception:
        return None


def _to_int_or_none(val: Any) -> Optional[int]:
    if val is None:
        return None
    if isinstance(val, (float, np.floating)) and np.isnan(val):
        return None
    try:
        return int(val)
    except Exception:
        return None


def _limpiar_texto_opcional(val: Any) -> Optional[str]:
    if val is None:
        return None
    s = str(val).strip()
    return s if s else None


# ==============================================================================
# 2. INSPECCIÓN DE ESQUEMA, MIGRACIÓN IDEMPOTENTE Y OPERACIONES POSTGIS
# ==============================================================================
def _detectar_esquema_postgis(conn: Any) -> Optional[str]:
    """Retorna el esquema donde está instalado PostGIS (ej. 'extensions' o 'public')."""
    from sqlalchemy import text

    return conn.execute(
        text(
            "SELECT n.nspname "
            "FROM pg_extension e "
            "JOIN pg_namespace n ON n.oid = e.extnamespace "
            "WHERE e.extname = 'postgis' LIMIT 1"
        )
    ).scalar()


def _obtener_columnas_existentes(conn: Any) -> set:
    """Devuelve el conjunto de columnas existentes en public.fichas_fractales_vegetales."""
    from sqlalchemy import text

    rows = conn.execute(
        text(
            "SELECT column_name "
            "FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = :tname"
        ),
        {"tname": TABLA_FICHAS_FRACTALES},
    ).fetchall()
    return {str(r[0]) for r in rows}


def _ejecutar_migracion_en_conn(conn: Any) -> int:
    """Aplica ADD COLUMN IF NOT EXISTS e índices faltantes sobre una conexión abierta."""
    from sqlalchemy import text

    cols_actuales = _obtener_columnas_existentes(conn)
    añadidas = 0
    for col, ctype in COLUMNAS_MIGRACION_FRACTALOTECA:
        if col not in cols_actuales:
            conn.execute(
                text(f"ALTER TABLE public.{TABLA_FICHAS_FRACTALES} ADD COLUMN IF NOT EXISTS {col} {ctype}")
            )
            añadidas += 1

    if añadidas > 0:
        conn.execute(
            text(
                f"UPDATE public.{TABLA_FICHAS_FRACTALES} "
                "SET tipologia = 'vegetacion' WHERE tipologia IS NULL OR BTRIM(tipologia) = ''"
            )
        )
        conn.execute(
            text(
                f"UPDATE public.{TABLA_FICHAS_FRACTALES} "
                "SET fuente_captura = 'campo_foto' WHERE fuente_captura IS NULL OR BTRIM(fuente_captura) = ''"
            )
        )

    for idx_suffix, col_idx in [
        ("tipologia", "tipologia"),
        ("subtipo", "subtipo"),
        ("sesion", "sesion_coleccion"),
        ("region", "region_subregion"),
        ("cuenca", "cuenca"),
    ]:
        conn.execute(
            text(
                f"CREATE INDEX IF NOT EXISTS idx_{TABLA_FICHAS_FRACTALES}_{idx_suffix} "
                f"ON public.{TABLA_FICHAS_FRACTALES} ({col_idx})"
            )
        )
    return añadidas


def asegurar_tabla_fichas_fractales(migrar_columnas: bool = True) -> Tuple[bool, str, Optional[str]]:
    """
    Verifica si la tabla PostGIS existe; si no existe la crea completa, y si ya existe
    aplica de forma idempotente la migración de columnas de la Fractaloteca.
    """
    try:
        from sqlalchemy import text
        from modules.db_manager import get_engine

        engine = get_engine()
        with engine.begin() as conn:
            pgis_schema = _detectar_esquema_postgis(conn)
            if not pgis_schema:
                conn.execute(text("CREATE EXTENSION IF NOT EXISTS postgis"))
                pgis_schema = _detectar_esquema_postgis(conn) or "public"

            existe = conn.execute(
                text("SELECT to_regclass(:tname) IS NOT NULL"),
                {"tname": f"public.{TABLA_FICHAS_FRACTALES}"},
            ).scalar()

            if existe:
                n_add = _ejecutar_migracion_en_conn(conn) if migrar_columnas else 0
                extra_msg = f" · Migradas {n_add} columnas nuevas." if n_add > 0 else " · Esquema Fractaloteca al día."
                return True, f"Tabla public.{TABLA_FICHAS_FRACTALES} lista (PostGIS en '{pgis_schema}'){extra_msg}", pgis_schema

            ddl = obtener_ddl_sql_postgis(pgis_schema)
            for stmt in [s.strip() for s in ddl.split(";") if s.strip()]:
                if stmt.upper().startswith("CREATE EXTENSION"):
                    continue
                conn.execute(text(stmt))

        return True, f"Tabla PostGIS public.{TABLA_FICHAS_FRACTALES} creada con esquema Fractaloteca ('{pgis_schema}').", pgis_schema
    except Exception as exc:
        return False, f"No se pudo inicializar/migrar la tabla automáticamente: {exc}", None


def _empaquetar_metricas_especificas(
    resultado: Dict[str, Any],
    metricas_especificas_extra: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Consolida métricas propias de cada dominio (rosa de orientaciones, escala, bucles, etc.)."""
    m_full = resultado.get("metricas") or {}
    m_comp = resultado.get("metricas_compactas") or {}
    me = resultado.get("metricas_escaladas") or m_comp.get("metricas_escaladas") or {}
    cal = resultado.get("calibracion_escala") or {}

    esp: Dict[str, Any] = {
        "nombre_metrica_densidad": me.get("nombre_metrica_densidad"),
        "densidad_red_dominio": _to_float_or_none(me.get("densidad_red_dominio")),
        "densidad_red_escena": _to_float_or_none(me.get("densidad_red_escena")),
        "frecuencia_nodos_dominio": _to_float_or_none(me.get("frecuencia_nodos_dominio")),
        "longitud_media_segmento": _to_float_or_none(me.get("longitud_media_segmento")),
        "diametro_basal_real": _to_float_or_none(me.get("diametro_basal_real")),
        "unidad": me.get("unidad") or cal.get("unidad"),
        "unidad_area": me.get("unidad_area") or cal.get("unidad_area"),
        "unidad_densidad": me.get("unidad_densidad") or cal.get("unidad_densidad"),
        "modo_calibracion_escala": cal.get("modo"),
        "px_size_m": _to_float_or_none(cal.get("px_size_m")),
        "georref": cal.get("georref"),
        "n_componentes_red": _to_int_or_none(m_comp.get("n_componentes_red")),
        "sinuosidad_mediana": _to_float_or_none(m_comp.get("sinuosidad_mediana")),
        "rosa_orientaciones": m_full.get("rosa_orientaciones") or [],
    }
    if metricas_especificas_extra and isinstance(metricas_especificas_extra, dict):
        esp.update(metricas_especificas_extra)
    return esp


def guardar_ficha_fractal_postgis(
    resultado: Dict[str, Any],
    nombre_muestra: str,
    territorio: str,
    nivel_escala: str,
    zona_vida: str,
    latitud: float,
    longitud: float,
    altitud_msnm: Optional[float] = None,
    origen_coordenadas: str = "Manual",
    especie_o_etiqueta: str = "",
    observador: str = "",
    notas_campo: str = "",
    lectura_ia: Optional[Dict[str, Any]] = None,
    # Parámetros opcionales de la Fractaloteca (100% retrocompatible)
    tipologia: Optional[str] = None,
    subtipo: Optional[str] = None,
    sesion_coleccion: Optional[str] = None,
    region_subregion: Optional[str] = None,
    cuenca: Optional[str] = None,
    fuente_captura: str = "campo_foto",
    metricas_especificas_extra: Optional[Dict[str, Any]] = None,
) -> Tuple[bool, str, Optional[int]]:
    """
    Inserta una ficha fractal geolocalizada de cualquiera de las 9 tipologías en
    public.fichas_fractales_vegetales con geometría PostGIS Point(lon, lat) SRID 4326.
    """
    ok_tbl, msg_tbl, pgis_schema = asegurar_tabla_fichas_fractales(migrar_columnas=True)
    if not ok_tbl:
        return False, msg_tbl, None

    try:
        from sqlalchemy import text
        from modules.db_manager import get_engine

        schema_fn = pgis_schema or "public"
        m = resultado.get("metricas_compactas", {})
        me = resultado.get("metricas_escaladas") or m.get("metricas_escaladas") or {}
        cal = resultado.get("calibracion_escala") or {}
        diag = resultado.get("diagnostico", {})
        puente = resultado.get("puente_ecohidrologico", {})
        ident = (lectura_ia or {}).get("identificacion_visual", {})

        tip_eff = str(tipologia or m.get("tipologia") or diag.get("tipologia") or "vegetacion").strip().lower()
        sub_eff = _limpiar_texto_opcional(subtipo or m.get("subtipo"))

        thumb_b64 = ""
        if resultado.get("overlay") is not None:
            thumb_b64 = generar_miniatura_b64(resultado["overlay"])

        met_esp = _empaquetar_metricas_especificas(resultado, metricas_especificas_extra)

        params = {
            "territorio": str(territorio or "No especificado").strip(),
            "nivel_escala": _limpiar_texto_opcional(nivel_escala),
            "zona_vida": _limpiar_texto_opcional(zona_vida),
            "nombre_muestra": str(nombre_muestra or "muestra.jpg").strip(),
            "especie_o_etiqueta": _limpiar_texto_opcional(especie_o_etiqueta),
            "observador": _limpiar_texto_opcional(observador),
            "notas_campo": _limpiar_texto_opcional(notas_campo),
            "latitud": float(latitud),
            "longitud": float(longitud),
            "altitud_msnm": _to_float_or_none(altitud_msnm),
            "origen_coordenadas": str(origen_coordenadas or "Manual"),
            "modo_segmentacion": m.get("modo_segmentacion"),
            "dimension_fractal_2d": _to_float_or_none(m.get("dimension_fractal_2d")),
            "r2_ajuste": _to_float_or_none(m.get("r2_ajuste")),
            "lacunaridad_media": _to_float_or_none(m.get("lacunaridad_media")),
            "porosidad_optica_pct": _to_float_or_none(m.get("porosidad_optica_pct")),
            "rugosidad_borde": _to_float_or_none(m.get("rugosidad_borde")),
            "asimetria_copa": _to_float_or_none(m.get("asimetria_copa")),
            "orden_strahler_max": _to_int_or_none(m.get("orden_strahler_max")),
            "relacion_bifurcacion_rb": _to_float_or_none(m.get("relacion_bifurcacion_rb")),
            "angulo_mediano_deg": _to_float_or_none(m.get("angulo_mediano_deg")),
            "razon_davinci_mediana": _to_float_or_none(m.get("razon_davinci_mediana")),
            "nodos_bifurcacion": _to_int_or_none(m.get("nodos_bifurcacion")),
            "calidad_global": diag.get("calidad_global"),
            "densidad_dosel_pct": _to_float_or_none(puente.get("densidad_dosel_pct")),
            "lai_proxy_estimado": _to_float_or_none(puente.get("lai_proxy_estimado")),
            "iteraciones_ramas_sugeridas": _to_int_or_none(puente.get("iteraciones_ramas_sugeridas")),
            "angulo_ramas_label": puente.get("angulo_ramas_label"),
            "estructura_visual": ident.get("tipo_estructura"),
            "arquitectura_copa": ident.get("arquitectura_copa"),
            "grupo_funcional": ident.get("posible_grupo_funcional"),
            "taxonomia_tentativa": ident.get("taxonomia_tentativa"),
            "origen_lectura_ia": (lectura_ia or {}).get("origen_analisis"),
            # Campos Fractaloteca
            "tipologia": tip_eff,
            "subtipo": sub_eff,
            "sesion_coleccion": _limpiar_texto_opcional(sesion_coleccion),
            "region_subregion": _limpiar_texto_opcional(region_subregion),
            "cuenca": _limpiar_texto_opcional(cuenca),
            "fuente_captura": str(fuente_captura or "campo_foto").strip(),
            "escala_calibrada": bool(me.get("escala_calibrada") or cal.get("calibrada")),
            "escala_fisica_m": _to_float_or_none(cal.get("ancho_real_m")),
            "unidad_escala": _limpiar_texto_opcional(me.get("unidad") or cal.get("unidad")),
            "ancho_escena_u": _to_float_or_none(me.get("ancho_escena_u") or cal.get("ancho_real_u")),
            "densidad_red": _to_float_or_none(me.get("densidad_red_dominio")),
            "unidad_densidad": _limpiar_texto_opcional(me.get("unidad_densidad")),
            "longitud_total_red": _to_float_or_none(me.get("longitud_total_red")),
            "area_dominio_hull": _to_float_or_none(me.get("area_dominio_hull")),
            "n_segmentos_red": _to_int_or_none(m.get("n_segmentos_red")),
            "n_ciclos_cerrados": _to_int_or_none(m.get("n_ciclos_cerrados")),
            "indice_anastomosis": _to_float_or_none(m.get("indice_anastomosis")),
            "grado_medio_nodos": _to_float_or_none(m.get("grado_medio_nodos")),
            "sinuosidad_media": _to_float_or_none(m.get("sinuosidad_media")),
            "azimut_dominante_deg": _to_float_or_none(m.get("azimut_dominante_deg")),
            "anisotropia_direccional": _to_float_or_none(m.get("anisotropia_direccional")),
            "entropia_orientacion": _to_float_or_none(m.get("entropia_orientacion")),
            "metricas_especificas": json.dumps(met_esp, ensure_ascii=False, default=str),
            "payload_morfometria": json.dumps(m, ensure_ascii=False, default=str),
            "payload_diagnostico": json.dumps(diag, ensure_ascii=False, default=str),
            "payload_multimodal": json.dumps(lectura_ia, ensure_ascii=False, default=str) if lectura_ia else None,
            "thumbnail_b64": thumb_b64 or None,
        }

        sql_insert = text(f"""
            INSERT INTO public.{TABLA_FICHAS_FRACTALES} (
                territorio, nivel_escala, zona_vida, nombre_muestra,
                especie_o_etiqueta, observador, notas_campo,
                latitud, longitud, altitud_msnm, origen_coordenadas, geom,
                modo_segmentacion, dimension_fractal_2d, r2_ajuste,
                lacunaridad_media, porosidad_optica_pct, rugosidad_borde,
                asimetria_copa, orden_strahler_max, relacion_bifurcacion_rb,
                angulo_mediano_deg, razon_davinci_mediana, nodos_bifurcacion,
                calidad_global, densidad_dosel_pct, lai_proxy_estimado,
                iteraciones_ramas_sugeridas, angulo_ramas_label,
                estructura_visual, arquitectura_copa, grupo_funcional,
                taxonomia_tentativa, origen_lectura_ia,
                tipologia, subtipo, sesion_coleccion, region_subregion, cuenca,
                fuente_captura, escala_calibrada, escala_fisica_m, unidad_escala,
                ancho_escena_u, densidad_red, unidad_densidad, longitud_total_red,
                area_dominio_hull, n_segmentos_red, n_ciclos_cerrados,
                indice_anastomosis, grado_medio_nodos, sinuosidad_media,
                azimut_dominante_deg, anisotropia_direccional, entropia_orientacion,
                metricas_especificas,
                payload_morfometria, payload_diagnostico, payload_multimodal,
                thumbnail_b64
            ) VALUES (
                :territorio, :nivel_escala, :zona_vida, :nombre_muestra,
                :especie_o_etiqueta, :observador, :notas_campo,
                :latitud, :longitud, :altitud_msnm, :origen_coordenadas,
                {schema_fn}.ST_SetSRID({schema_fn}.ST_MakePoint(:longitud, :latitud), 4326),
                :modo_segmentacion, :dimension_fractal_2d, :r2_ajuste,
                :lacunaridad_media, :porosidad_optica_pct, :rugosidad_borde,
                :asimetria_copa, :orden_strahler_max, :relacion_bifurcacion_rb,
                :angulo_mediano_deg, :razon_davinci_mediana, :nodos_bifurcacion,
                :calidad_global, :densidad_dosel_pct, :lai_proxy_estimado,
                :iteraciones_ramas_sugeridas, :angulo_ramas_label,
                :estructura_visual, :arquitectura_copa, :grupo_funcional,
                :taxonomia_tentativa, :origen_lectura_ia,
                :tipologia, :subtipo, :sesion_coleccion, :region_subregion, :cuenca,
                :fuente_captura, :escala_calibrada, :escala_fisica_m, :unidad_escala,
                :ancho_escena_u, :densidad_red, :unidad_densidad, :longitud_total_red,
                :area_dominio_hull, :n_segmentos_red, :n_ciclos_cerrados,
                :indice_anastomosis, :grado_medio_nodos, :sinuosidad_media,
                :azimut_dominante_deg, :anisotropia_direccional, :entropia_orientacion,
                CAST(:metricas_especificas AS JSONB),
                CAST(:payload_morfometria AS JSONB),
                CAST(:payload_diagnostico AS JSONB),
                CAST(:payload_multimodal AS JSONB),
                :thumbnail_b64
            )
            RETURNING id
        """)

        engine = get_engine()
        with engine.begin() as conn:
            new_id = conn.execute(sql_insert, params).scalar()

        return (
            True,
            f"Ficha geolocalizada guardada en la Fractaloteca PostGIS (ID #{new_id} · tipología '{tip_eff}').",
            int(new_id),
        )
    except Exception as exc:
        return False, f"Error guardando en Supabase PostGIS: {exc}", None


def _construir_consulta_filtros(
    cols_existentes: set,
    territorio: Optional[str] = None,
    tipologia: Optional[Union[str, Sequence[str]]] = None,
    subtipo: Optional[str] = None,
    sesion_coleccion: Optional[str] = None,
    region_subregion: Optional[str] = None,
    cuenca: Optional[str] = None,
    fuente_captura: Optional[str] = None,
    solo_con_escala: bool = False,
) -> Tuple[str, Dict[str, Any]]:
    """Construye la cláusula WHERE parametrizada de forma segura según columnas existentes."""
    where_parts: List[str] = []
    params: Dict[str, Any] = {}

    if territorio and str(territorio).strip():
        where_parts.append("UPPER(territorio) = UPPER(:terr)")
        params["terr"] = str(territorio).strip()

    tiene_tip = "tipologia" in cols_existentes
    if tipologia is not None:
        if isinstance(tipologia, str):
            t_low = tipologia.strip().lower()
            if t_low and t_low not in ("todas", "todos", "all"):
                if tiene_tip:
                    if t_low == "vegetacion":
                        where_parts.append("COALESCE(NULLIF(BTRIM(tipologia), ''), 'vegetacion') = 'vegetacion'")
                    else:
                        where_parts.append("LOWER(tipologia) = :tip_0")
                        params["tip_0"] = t_low
                elif t_low != "vegetacion":
                    # Tabla antigua sin columna tipologia: no contiene otros grupos aún
                    where_parts.append("1 = 0")
        elif isinstance(tipologia, (list, tuple, set)):
            t_list = [str(t).strip().lower() for t in tipologia if str(t).strip()]
            if t_list and "todas" not in t_list and "todos" not in t_list:
                if tiene_tip:
                    placeholders = []
                    for i, tv in enumerate(t_list):
                        k = f"tip_{i}"
                        placeholders.append(f":{k}")
                        params[k] = tv
                    where_parts.append(
                        f"COALESCE(NULLIF(BTRIM(tipologia), ''), 'vegetacion') IN ({', '.join(placeholders)})"
                    )
                elif "vegetacion" not in t_list:
                    where_parts.append("1 = 0")

    for col_name, val, pkey in [
        ("subtipo", subtipo, "subtipo_f"),
        ("sesion_coleccion", sesion_coleccion, "sesion_f"),
        ("region_subregion", region_subregion, "region_f"),
        ("cuenca", cuenca, "cuenca_f"),
        ("fuente_captura", fuente_captura, "fuente_f"),
    ]:
        if val and str(val).strip() and col_name in cols_existentes:
            where_parts.append(f"UPPER({col_name}) = UPPER(:{pkey})")
            params[pkey] = str(val).strip()

    if solo_con_escala and "escala_calibrada" in cols_existentes:
        where_parts.append("COALESCE(escala_calibrada, FALSE) = TRUE")

    where_sql = ("WHERE " + " AND ".join(where_parts)) if where_parts else ""
    return where_sql, params


def listar_fichas_fractales_postgis(
    territorio: Optional[str] = None,
    limite: int = 200,
    tipologia: Optional[Union[str, Sequence[str]]] = None,
    subtipo: Optional[str] = None,
    sesion_coleccion: Optional[str] = None,
    region_subregion: Optional[str] = None,
    cuenca: Optional[str] = None,
    fuente_captura: Optional[str] = None,
    solo_con_escala: bool = False,
    incluir_miniatura: bool = False,
    incluir_metricas_json: bool = False,
) -> Tuple[pd.DataFrame, Optional[str]]:
    """
    Consulta las fichas fractales almacenadas en PostGIS con filtros multidimensionales
    de la Fractaloteca. Totalmente compatible con esquemas previos a la migración.
    """
    try:
        from sqlalchemy import text
        from modules.db_manager import get_engine

        engine = get_engine()
        with engine.connect() as conn:
            existe = conn.execute(
                text("SELECT to_regclass(:tname) IS NOT NULL"),
                {"tname": f"public.{TABLA_FICHAS_FRACTALES}"},
            ).scalar()
            if not existe:
                return pd.DataFrame(), None
            cols_exist = _obtener_columnas_existentes(conn)

        base_select = [
            "id", "creado_en", "territorio", "nivel_escala", "zona_vida", "nombre_muestra",
            "especie_o_etiqueta", "observador", "latitud", "longitud", "altitud_msnm",
            "origen_coordenadas", "modo_segmentacion", "dimension_fractal_2d", "r2_ajuste",
            "lacunaridad_media", "porosidad_optica_pct", "rugosidad_borde", "asimetria_copa",
            "orden_strahler_max", "relacion_bifurcacion_rb", "angulo_mediano_deg",
            "razon_davinci_mediana", "nodos_bifurcacion", "densidad_dosel_pct",
            "lai_proxy_estimado", "estructura_visual", "taxonomia_tentativa",
            "calidad_global", "notas_campo",
        ]
        sel_exprs = [c for c in base_select if c in cols_exist]

        # Columnas Fractaloteca (alias seguro si la tabla aún no fue migrada)
        if "tipologia" in cols_exist:
            sel_exprs.append("COALESCE(NULLIF(BTRIM(tipologia), ''), 'vegetacion') AS tipologia")
        else:
            sel_exprs.append("'vegetacion'::TEXT AS tipologia")

        for c in [
            "subtipo", "sesion_coleccion", "region_subregion", "cuenca", "fuente_captura",
            "escala_calibrada", "escala_fisica_m", "unidad_escala", "ancho_escena_u",
            "densidad_red", "unidad_densidad", "longitud_total_red", "area_dominio_hull",
            "n_segmentos_red", "n_ciclos_cerrados", "indice_anastomosis", "grado_medio_nodos",
            "sinuosidad_media", "azimut_dominante_deg", "anisotropia_direccional",
            "entropia_orientacion",
        ]:
            if c in cols_exist:
                sel_exprs.append(c)

        if incluir_miniatura and "thumbnail_b64" in cols_exist:
            sel_exprs.append("thumbnail_b64")
        if incluir_metricas_json and "metricas_especificas" in cols_exist:
            sel_exprs.append("metricas_especificas")

        where_sql, params = _construir_consulta_filtros(
            cols_existentes=cols_exist,
            territorio=territorio,
            tipologia=tipologia,
            subtipo=subtipo,
            sesion_coleccion=sesion_coleccion,
            region_subregion=region_subregion,
            cuenca=cuenca,
            fuente_captura=fuente_captura,
            solo_con_escala=solo_con_escala,
        )
        params["lim"] = int(limite)

        sql_q = text(
            f"SELECT {', '.join(sel_exprs)} "
            f"FROM public.{TABLA_FICHAS_FRACTALES} "
            f"{where_sql} "
            "ORDER BY creado_en DESC LIMIT :lim"
        )
        df = pd.read_sql(sql_q, engine, params=params)
        return df, None
    except Exception as exc:
        return pd.DataFrame(), str(exc)


def obtener_ficha_fractal_por_id(ficha_id: int) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Recupera una ficha completa (incluyendo JSONB y miniatura) para inspección o re-exportación."""
    try:
        from sqlalchemy import text
        from modules.db_manager import get_engine

        engine = get_engine()
        with engine.connect() as conn:
            row = conn.execute(
                text(f"SELECT * FROM public.{TABLA_FICHAS_FRACTALES} WHERE id = :fid LIMIT 1"),
                {"fid": int(ficha_id)},
            ).mappings().first()
            if not row:
                return None, f"No existe la ficha ID #{ficha_id}."
            data = dict(row)
            if not data.get("tipologia"):
                data["tipologia"] = "vegetacion"
            return data, None
    except Exception as exc:
        return None, str(exc)


def listar_facetas_fractaloteca() -> Dict[str, List[str]]:
    """Retorna listas ordenadas de valores únicos para poblar los filtros de la Fractaloteca."""
    vacio: Dict[str, List[str]] = {
        "tipologias": [],
        "subtipos": [],
        "territorios": [],
        "sesiones": [],
        "regiones": [],
        "cuencas": [],
        "fuentes": [],
    }
    try:
        from sqlalchemy import text
        from modules.db_manager import get_engine

        engine = get_engine()
        with engine.connect() as conn:
            existe = conn.execute(
                text("SELECT to_regclass(:tname) IS NOT NULL"),
                {"tname": f"public.{TABLA_FICHAS_FRACTALES}"},
            ).scalar()
            if not existe:
                return vacio
            cols = _obtener_columnas_existentes(conn)

            mapeo = [
                ("tipologias", "tipologia"),
                ("subtipos", "subtipo"),
                ("territorios", "territorio"),
                ("sesiones", "sesion_coleccion"),
                ("regiones", "region_subregion"),
                ("cuencas", "cuenca"),
                ("fuentes", "fuente_captura"),
            ]
            for clave_out, col in mapeo:
                if col not in cols:
                    if clave_out == "tipologias":
                        vacio[clave_out] = ["vegetacion"]
                    continue
                res = conn.execute(
                    text(
                        f"SELECT DISTINCT BTRIM({col}) AS val "
                        f"FROM public.{TABLA_FICHAS_FRACTALES} "
                        f"WHERE {col} IS NOT NULL AND BTRIM({col}) <> '' "
                        "ORDER BY 1"
                    )
                ).fetchall()
                vacio[clave_out] = [str(r[0]) for r in res]
        return vacio
    except Exception:
        return vacio


def actualizar_metadatos_ficha_postgis(
    ficha_id: int,
    tipologia: Optional[str] = None,
    subtipo: Optional[str] = None,
    sesion_coleccion: Optional[str] = None,
    region_subregion: Optional[str] = None,
    cuenca: Optional[str] = None,
    especie_o_etiqueta: Optional[str] = None,
    notas_campo: Optional[str] = None,
) -> Tuple[bool, str]:
    """Permite reclasificar o asignar una ficha existente a una sesión/colección sin borrarla."""
    ok_tbl, msg_tbl, _ = asegurar_tabla_fichas_fractales(migrar_columnas=True)
    if not ok_tbl:
        return False, msg_tbl

    updates: List[str] = []
    params: Dict[str, Any] = {"fid": int(ficha_id)}
    campos = [
        ("tipologia", tipologia),
        ("subtipo", subtipo),
        ("sesion_coleccion", sesion_coleccion),
        ("region_subregion", region_subregion),
        ("cuenca", cuenca),
        ("especie_o_etiqueta", especie_o_etiqueta),
        ("notas_campo", notas_campo),
    ]
    for col, val in campos:
        if val is not None:
            updates.append(f"{col} = :{col}")
            params[col] = _limpiar_texto_opcional(val)

    if not updates:
        return False, "No se especificaron campos para actualizar."

    try:
        from sqlalchemy import text
        from modules.db_manager import get_engine

        engine = get_engine()
        with engine.begin() as conn:
            res = conn.execute(
                text(
                    f"UPDATE public.{TABLA_FICHAS_FRACTALES} "
                    f"SET {', '.join(updates)} WHERE id = :fid"
                ),
                params,
            )
            if res.rowcount == 0:
                return False, f"No se encontró la ficha ID #{ficha_id}."
        return True, f"Metadatos de la ficha ID #{ficha_id} actualizados."
    except Exception as exc:
        return False, f"Error actualizando ficha #{ficha_id}: {exc}"


def eliminar_ficha_fractal_postgis(ficha_id: int) -> Tuple[bool, str]:
    """Elimina un registro por ID (útil para limpiar pruebas)."""
    try:
        from sqlalchemy import text
        from modules.db_manager import get_engine

        engine = get_engine()
        with engine.begin() as conn:
            res = conn.execute(
                text(f"DELETE FROM public.{TABLA_FICHAS_FRACTALES} WHERE id = :fid"),
                {"fid": int(ficha_id)},
            )
            if res.rowcount == 0:
                return False, f"No se encontró la ficha ID #{ficha_id}."
        return True, f"Ficha ID #{ficha_id} eliminada."
    except Exception as exc:
        return False, f"Error eliminando ficha #{ficha_id}: {exc}"


if __name__ == "__main__":
    print("Verificando migración y esquema Fractaloteca en Supabase PostGIS...")
    ok, msg, _ = asegurar_tabla_fichas_fractales(migrar_columnas=True)
    print(f"  Estado tabla: {'OK' if ok else 'ERROR'} -> {msg}")
    if ok:
        df_veg, err_v = listar_fichas_fractales_postgis(tipologia="vegetacion", limite=10)
        df_all, err_a = listar_fichas_fractales_postgis(limite=10)
        facetas = listar_facetas_fractaloteca()
        if err_v or err_a:
            print(f"  Error consulta: {err_v or err_a}")
        else:
            print(f"  Fichas totales (muestra<=10): {len(df_all)} | Solo vegetación: {len(df_veg)}")
            print(f"  Facetas detectadas: {facetas}")