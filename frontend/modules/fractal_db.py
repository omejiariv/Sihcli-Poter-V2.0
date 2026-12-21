# frontend/modules/fractal_db.py
"""
Persistencia geoespacial en Supabase (PostgreSQL + PostGIS) para el
Laboratorio de Morfometría Fractal y Biomímesis Vegetal de SIHCLI-POTER.

Características:
- Detecta automáticamente el esquema donde vive PostGIS (`extensions` en Supabase o `public`).
- Extrae coordenadas GPS y altitud automáticamente desde metadatos EXIF de fotografías reales.
- Usa el centroide del polígono Aleph activo como respaldo cuando la foto no trae EXIF GPS.
- Crea de forma idempotente la tabla `public.fichas_fractales_vegetales` e índice espacial GIST.
- Reutiliza `modules.db_manager.get_engine()` (sin crear nuevas conexiones ni secretos).
"""

from __future__ import annotations

import base64
import io
import json
from typing import Any, Dict, Optional, Tuple

import numpy as np
import pandas as pd
from PIL import ExifTags, Image

TABLA_FICHAS_FRACTALES = "fichas_fractales_vegetales"


def obtener_ddl_sql_postgis(postgis_schema: str = "extensions") -> str:
    """Genera el script SQL DDL completo (útil también para el SQL Editor de Supabase)."""
    geom_type = f"{postgis_schema}.geometry(Point, 4326)" if postgis_schema else "geometry(Point, 4326)"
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
""".strip()


# ==============================================================================
# 1. EXTRACCIÓN DE GPS DESDE EXIF Y CENTROIDE DE RESPALDO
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
    """
    Lee latitud, longitud y altitud desde el bloque EXIF de una fotografía
    tomada en campo. Retorna encontrado=False si la imagen no incluye GPS.
    """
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
    """Genera una miniatura JPEG compacta (~5-10 KB) en Base64 para vista previa."""
    img = Image.fromarray(arr_rgb.astype(np.uint8)).convert("RGB")
    img.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality, optimize=True)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def _to_float_or_none(val: Any) -> Optional[float]:
    if val is None or (isinstance(val, float) and np.isnan(val)):
        return None
    try:
        return float(val)
    except Exception:
        return None


def _to_int_or_none(val: Any) -> Optional[int]:
    if val is None or (isinstance(val, float) and np.isnan(val)):
        return None
    try:
        return int(val)
    except Exception:
        return None


# ==============================================================================
# 2. OPERACIONES POSTGIS EN SUPABASE (VÍA modules.db_manager.get_engine)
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


def asegurar_tabla_fichas_fractales() -> Tuple[bool, str, Optional[str]]:
    """
    Verifica si la tabla PostGIS existe; si no existe, la crea automáticamente.
    Retorna (ok, mensaje, esquema_postgis).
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
                return True, f"Tabla public.{TABLA_FICHAS_FRACTALES} lista (PostGIS en '{pgis_schema}').", pgis_schema

            ddl = obtener_ddl_sql_postgis(pgis_schema)
            for stmt in [s.strip() for s in ddl.split(";") if s.strip()]:
                if stmt.upper().startswith("CREATE EXTENSION"):
                    continue
                conn.execute(text(stmt))

        return True, f"Tabla PostGIS public.{TABLA_FICHAS_FRACTALES} creada (esquema '{pgis_schema}').", pgis_schema
    except Exception as exc:
        return False, f"No se pudo inicializar la tabla automáticamente: {exc}", None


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
) -> Tuple[bool, str, Optional[int]]:
    """
    Inserta una ficha fractal geolocalizada en public.fichas_fractales_vegetales
    con geometría PostGIS Point(lon, lat) SRID 4326 y payloads JSONB.
    """
    ok_tbl, msg_tbl, pgis_schema = asegurar_tabla_fichas_fractales()
    if not ok_tbl:
        return False, msg_tbl, None

    try:
        from sqlalchemy import text
        from modules.db_manager import get_engine

        schema_fn = pgis_schema or "public"
        m = resultado.get("metricas_compactas", {})
        diag = resultado.get("diagnostico", {})
        puente = resultado.get("puente_ecohidrologico", {})
        ident = (lectura_ia or {}).get("identificacion_visual", {})

        thumb_b64 = ""
        if resultado.get("overlay") is not None:
            thumb_b64 = generar_miniatura_b64(resultado["overlay"])

        params = {
            "territorio": str(territorio or "No especificado").strip(),
            "nivel_escala": str(nivel_escala or "").strip() or None,
            "zona_vida": str(zona_vida or "").strip() or None,
            "nombre_muestra": str(nombre_muestra or "muestra.jpg").strip(),
            "especie_o_etiqueta": str(especie_o_etiqueta or "").strip() or None,
            "observador": str(observador or "").strip() or None,
            "notas_campo": str(notas_campo or "").strip() or None,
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
            "payload_morfometria": json.dumps(m, ensure_ascii=False),
            "payload_diagnostico": json.dumps(diag, ensure_ascii=False),
            "payload_multimodal": json.dumps(lectura_ia, ensure_ascii=False) if lectura_ia else None,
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

        return True, f"Ficha geolocalizada guardada en Supabase PostGIS (ID #{new_id}).", int(new_id)
    except Exception as exc:
        return False, f"Error guardando en Supabase PostGIS: {exc}", None


def listar_fichas_fractales_postgis(
    territorio: Optional[str] = None,
    limite: int = 200,
) -> Tuple[pd.DataFrame, Optional[str]]:
    """Consulta las fichas fractales almacenadas en PostGIS."""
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

        base_cols = """
            id, creado_en, territorio, zona_vida, nombre_muestra,
            especie_o_etiqueta, observador, latitud, longitud, altitud_msnm,
            origen_coordenadas, dimension_fractal_2d, r2_ajuste,
            lacunaridad_media, porosidad_optica_pct, orden_strahler_max,
            relacion_bifurcacion_rb, angulo_mediano_deg, razon_davinci_mediana,
            densidad_dosel_pct, lai_proxy_estimado, taxonomia_tentativa,
            calidad_global, notas_campo
        """
        if territorio and territorio.strip():
            q = text(
                f"SELECT {base_cols} FROM public.{TABLA_FICHAS_FRACTALES} "
                "WHERE UPPER(territorio) = UPPER(:terr) "
                "ORDER BY creado_en DESC LIMIT :lim"
            )
            df = pd.read_sql(q, engine, params={"terr": territorio.strip(), "lim": int(limite)})
        else:
            q = text(
                f"SELECT {base_cols} FROM public.{TABLA_FICHAS_FRACTALES} "
                "ORDER BY creado_en DESC LIMIT :lim"
            )
            df = pd.read_sql(q, engine, params={"lim": int(limite)})
        return df, None
    except Exception as exc:
        return pd.DataFrame(), str(exc)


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
    print("Verificando conexión y tabla PostGIS en Supabase...")
    ok, msg, _ = asegurar_tabla_fichas_fractales()
    print(f"  Estado tabla: {'OK' if ok else 'ERROR'} -> {msg}")
    if ok:
        df_rec, err = listar_fichas_fractales_postgis(limite=5)
        if err:
            print(f"  Error consulta: {err}")
        else:
            print(f"  Registros actuales: {len(df_rec)}")
