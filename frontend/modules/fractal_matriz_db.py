# frontend/modules/fractal_matriz_db.py
"""
Fase 6C — Persistencia Incremental en Supabase PostGIS (`public.matriz_maestra_fractal`)
y Consulta Dinámica de Catálogos de Cuencas (`public.cuencas` y `public.territorio_unidades`).

Permite:
  1. Crear/verificar automáticamente la tabla `public.matriz_maestra_fractal` en la raíz
     de Supabase (`public`), homóloga a `matriz_maestra_demografica` y `matriz_maestra_pecuaria`.
  2. Insertar/actualizar por lotes (`UPSERT` por `(nivel_analisis, unidad_analisis)`) para
     construir progresivamente la matriz completa de todas las cuencas/unidades sin agotar
     la memoria ni los tiempos de espera de Streamlit Cloud.
  3. Detectar qué unidades ya están guardadas en Supabase para procesar únicamente las
     **pendientes** en cada corrida.
  4. Consultar la tabla SQL acumulada (por nivel o completa) y descubrir/cargar directamente
     las cuencas desde `public.cuencas` en Supabase PostGIS.
"""

from __future__ import annotations

import json
import math
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

import geopandas as gpd
import pandas as pd
from shapely.geometry import shape

TABLA_MATRIZ_MAESTRA = "matriz_maestra_fractal"
VISTA_MATRIZ_MAESTRA_GEOM = "vw_matriz_maestra_fractal_geom"

# Mapeo oficial DataFrame (evaluar_unidad_para_matriz_maestra) -> columnas SQL snake_case
MAPA_DF_A_SQL: List[Tuple[str, str, str]] = [
    ("Unidad_Analisis", "unidad_analisis", "TEXT NOT NULL"),
    ("Area_km2", "area_km2", "DOUBLE PRECISION"),
    ("Z_min_m", "z_min_m", "DOUBLE PRECISION"),
    ("Z_max_m", "z_max_m", "DOUBLE PRECISION"),
    ("Relieve_m", "relieve_m", "DOUBLE PRECISION"),
    ("Pendiente_Media_pct", "pendiente_media_pct", "DOUBLE PRECISION"),
    ("Numero_Melton", "numero_melton", "DOUBLE PRECISION"),
    ("D2D_Fractal", "d2d_fractal", "DOUBLE PRECISION"),
    ("R2_Fractal", "r2_fractal", "DOUBLE PRECISION"),
    ("Lacunaridad", "lacunaridad", "DOUBLE PRECISION"),
    ("Orden_Strahler", "orden_strahler", "INTEGER"),
    ("Rb_Horton", "rb_horton", "DOUBLE PRECISION"),
    ("N1_Orden1", "n1_orden1", "INTEGER"),
    ("D1_Cauces_km2", "d1_cauces_km2", "DOUBLE PRECISION"),
    ("Longitud_Red_km", "longitud_red_km", "DOUBLE PRECISION"),
    ("Dd_km_km2", "dd_km_km2", "DOUBLE PRECISION"),
    ("Sinuosidad", "sinuosidad", "DOUBLE PRECISION"),
    ("Angulo_Confluencia_deg", "angulo_confluencia_deg", "DOUBLE PRECISION"),
    ("Azimut_deg", "azimut_deg", "DOUBLE PRECISION"),
    ("Eje_Cardinal", "eje_cardinal", "TEXT"),
    ("Anisotropia_R", "anisotropia_r", "DOUBLE PRECISION"),
    ("Entropia_H", "entropia_h", "DOUBLE PRECISION"),
    ("Bosque_Natural_pct", "bosque_natural_pct", "DOUBLE PRECISION"),
    ("Urbano_Impermeable_pct", "urbano_impermeable_pct", "DOUBLE PRECISION"),
    ("Coef_Torrencialidad_Ct", "coef_torrencialidad_ct", "DOUBLE PRECISION"),
    ("Indice_Torrencialidad_ITMF", "indice_torrencialidad_itmf", "DOUBLE PRECISION"),
    ("Categoria_Torrencialidad", "categoria_torrencialidad", "TEXT"),
    ("Amenaza_Dominante", "amenaza_dominante", "TEXT"),
    ("Area_Critica_Inundacion_TWI_pct", "area_critica_inundacion_twi_pct", "DOUBLE PRECISION"),
    ("Area_Critica_Torrencial_SPI_pct", "area_critica_torrencial_spi_pct", "DOUBLE PRECISION"),
    ("Lat_Centroide", "lat_centroide", "DOUBLE PRECISION"),
    ("Lon_Centroide", "lon_centroide", "DOUBLE PRECISION"),
]

MAPA_SQL_A_DF: Dict[str, str] = {sql_c: df_c for df_c, sql_c, _ in MAPA_DF_A_SQL}


# ==============================================================================
# 1. SQL DDL IDEMPOTENTE PARA SUPABASE RAÍZ (`public.matriz_maestra_fractal`)
# ==============================================================================
def obtener_ddl_matriz_maestra_sql(postgis_schema: str = "extensions") -> str:
    """Genera el script SQL DDL completo (ejecutable directamente en Supabase SQL Editor)."""
    geom_type = f"{postgis_schema}.geometry(Point, 4326)" if postgis_schema else "geometry(Point, 4326)"
    cols_metricas = ",\n    ".join(
        f"{sql_c} {sql_t}" for _, sql_c, sql_t in MAPA_DF_A_SQL if sql_c != "unidad_analisis"
    )
    return f"""-- Tabla Maestra de Morfometría Fractal, Hidromorfología y Torrencialidad (SIHCLI-POTER)
CREATE TABLE IF NOT EXISTS public.{TABLA_MATRIZ_MAESTRA} (
    nivel_analisis TEXT NOT NULL,
    unidad_analisis TEXT NOT NULL,
    catalogo_origen TEXT NOT NULL DEFAULT '',
    {cols_metricas},
    resolucion_px INTEGER DEFAULT 256,
    umbral_d8_pct DOUBLE PRECISION DEFAULT 94.5,
    fecha_actualizacion TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    geom_centroide {geom_type},
    CONSTRAINT {TABLA_MATRIZ_MAESTRA}_pkey PRIMARY KEY (nivel_analisis, unidad_analisis)
);

CREATE INDEX IF NOT EXISTS idx_{TABLA_MATRIZ_MAESTRA}_nivel_itmf
    ON public.{TABLA_MATRIZ_MAESTRA} (nivel_analisis, indice_torrencialidad_itmf DESC);

CREATE INDEX IF NOT EXISTS idx_{TABLA_MATRIZ_MAESTRA}_categoria
    ON public.{TABLA_MATRIZ_MAESTRA} (categoria_torrencialidad);

CREATE INDEX IF NOT EXISTS idx_{TABLA_MATRIZ_MAESTRA}_geom
    ON public.{TABLA_MATRIZ_MAESTRA} USING GIST (geom_centroide);
"""


def _detectar_info_cuencas_en_conn(conn: Any) -> Dict[str, Any]:
    """Inspecciona `public.cuencas` dentro de una conexión abierta para detectar su columna geometry y atributos."""
    from sqlalchemy import text

    res = {"existe": False, "geom_col": None, "cols": set()}
    try:
        existe = conn.execute(text("SELECT to_regclass('public.cuencas') IS NOT NULL")).scalar()
        if not existe:
            return res
        rows = conn.execute(
            text(
                "SELECT column_name, data_type, udt_name "
                "FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name = 'cuencas' "
                "ORDER BY ordinal_position"
            )
        ).fetchall()
        geom_col = None
        cols_set = set()
        for cname, dtype, udt in rows:
            cn = str(cname)
            if str(udt).lower() == "geometry" or str(dtype).lower() == "user-defined":
                if geom_col is None or "geom" in cn.lower():
                    geom_col = cn
            else:
                cols_set.add(cn.lower())
        res["existe"] = bool(geom_col)
        res["geom_col"] = geom_col
        res["cols"] = cols_set
        return res
    except Exception:
        return res


def obtener_ddl_vista_gis_sql(
    st_prefix: str = "",
    incluir_cuencas: bool = True,
    cuencas_geom_col: str = "geom",
    cuencas_cols: Optional[Iterable[str]] = None,
) -> str:
    """
    Genera el DDL `CREATE OR REPLACE VIEW public.vw_matriz_maestra_fractal_geom`
    OPTIMIZADO PARA ALTO RENDIMIENTO (cero `LATERAL`, cero `ROW_NUMBER()`):
      - Usa `fid` determinístico por hash (`md5` -> `BIGINT` positivo), permitiendo
        **predicate pushdown** inmediato cuando se filtra por `nivel_analisis`.
      - Sustituye los `LEFT JOIN LATERAL` (nested loops) por **Hash Joins** O(1)
        contra `public.cuencas` (NSS3, NSS2, NSS1, SZH) y `public.territorio_unidades`.
      - Aplica `ST_Transform` / `ST_CollectionExtract` / `ST_Multi` UNA SOLA VEZ
        en la proyección final sobre la geometría ganadora.
    """
    p = st_prefix or ""
    cols_c = {str(c).lower() for c in (cuencas_cols or ())}
    gcol_safe = cuencas_geom_col if (cuencas_geom_col and cuencas_geom_col.replace("_", "").isalnum()) else "geom"

    tiene_nss3 = (not cols_c) or ("nss3" in cols_c and "nom_nss3" in cols_c)
    tiene_nss2 = (not cols_c) or ("nss2" in cols_c and "nom_nss2" in cols_c)
    tiene_nss1 = (not cols_c) or ("nss1" in cols_c and "nom_nss1" in cols_c)
    tiene_szh = (not cols_c) or ("nom_szh" in cols_c)

    fid_expr = "('x' || substr(md5(m.nivel_analisis || '|' || m.unidad_analisis), 1, 15))::bit(60)::bigint"

    if incluir_cuencas and tiene_nss3:
        padre_nss3_expr = "MAX(NULLIF(TRIM(c.nom_szh::text), ''))" if tiene_szh else (
            "MAX(NULLIF(TRIM(c.nom_nss1::text), ''))" if tiene_nss1 else "''::text"
        )
        cte_nss2 = ""
        join_nss2 = ""
        geom_nss2_ref = "NULL::geometry"
        if tiene_nss2:
            cte_nss2 = f""",
cuencas_nss2 AS (
    SELECT
        LOWER(TRIM(c.nss2::text)) AS key_cod,
        TRIM(c.nss2::text) AS cod_c,
        MAX(NULLIF(TRIM(c.nom_nss2::text), '')) AS nom_c,
        {p}ST_Collect(c."{gcol_safe}") AS geom_raw
    FROM public.cuencas c
    WHERE c."{gcol_safe}" IS NOT NULL
      AND c.nss2 IS NOT NULL
      AND TRIM(c.nss2::text) <> ''
    GROUP BY LOWER(TRIM(c.nss2::text)), TRIM(c.nss2::text)
)"""
            join_nss2 = """LEFT JOIN cuencas_nss2 cn2
    ON cn3.geom_raw IS NULL
   AND m.nivel_analisis IN ('cuenca_nss2_unica', 'nss2', 'nom_nss2')
   AND cn2.key_cod = m.key_cod"""
            geom_nss2_ref = "cn2.geom_raw"

        cte_nss1 = ""
        join_nss1 = ""
        geom_nss1_ref = "NULL::geometry"
        if tiene_nss1:
            cte_nss1 = f""",
cuencas_nss1 AS (
    SELECT
        LOWER(TRIM(c.nss1::text)) AS key_cod,
        TRIM(c.nss1::text) AS cod_c,
        MAX(NULLIF(TRIM(c.nom_nss1::text), '')) AS nom_c,
        {p}ST_Collect(c."{gcol_safe}") AS geom_raw
    FROM public.cuencas c
    WHERE c."{gcol_safe}" IS NOT NULL
      AND c.nss1 IS NOT NULL
      AND TRIM(c.nss1::text) <> ''
    GROUP BY LOWER(TRIM(c.nss1::text)), TRIM(c.nss1::text)
)"""
            join_nss1 = """LEFT JOIN cuencas_nss1 cn1
    ON cn3.geom_raw IS NULL
   AND m.nivel_analisis IN ('cuenca_nss1_unica', 'nss1', 'nom_nss1')
   AND cn1.key_cod = m.key_cod"""
            geom_nss1_ref = "cn1.geom_raw"

        return f"""-- Vista GIS Poligonal Dual Optimizada (Hash Joins + Pushdown) para QGIS y Streamlit
CREATE OR REPLACE VIEW public.{VISTA_MATRIZ_MAESTRA_GEOM} AS
WITH base_m AS (
    SELECT
        m.*,
        TRIM(m.unidad_analisis) AS u_clean,
        LOWER(TRIM(m.unidad_analisis)) AS u_low,
        LOWER(
            COALESCE(
                NULLIF(TRIM((REGEXP_MATCH(m.unidad_analisis, '\\(([^()]+)\\)\\s*$'))[1]), ''),
                TRIM(m.unidad_analisis)
            )
        ) AS key_cod
    FROM public.{TABLA_MATRIZ_MAESTRA} m
),
cuencas_nss3 AS (
    SELECT
        LOWER(TRIM(c.nss3::text)) AS key_cod,
        TRIM(c.nss3::text) AS cod_nss3,
        MAX(NULLIF(TRIM(c.nom_nss3::text), '')) AS nom_nss3,
        COALESCE({padre_nss3_expr}, '') AS padre_c,
        {p}ST_Collect(c."{gcol_safe}") AS geom_raw
    FROM public.cuencas c
    WHERE c."{gcol_safe}" IS NOT NULL
      AND c.nss3 IS NOT NULL
      AND TRIM(c.nss3::text) <> ''
    GROUP BY LOWER(TRIM(c.nss3::text)), TRIM(c.nss3::text)
){cte_nss2}{cte_nss1},
tu_etq AS (
    SELECT DISTINCT ON (LOWER(TRIM(t.nivel)), LOWER(TRIM(t.nombre || ' (' || t.codigo || ')')))
        LOWER(TRIM(t.nivel)) AS key_niv,
        LOWER(TRIM(t.nombre || ' (' || t.codigo || ')')) AS key_etq,
        t.nivel, t.codigo, t.nombre, t.padre, t.area_km2, t.geom_web
    FROM public.territorio_unidades t
    WHERE t.geom_web IS NOT NULL
    ORDER BY LOWER(TRIM(t.nivel)), LOWER(TRIM(t.nombre || ' (' || t.codigo || ')')), t.area_km2 DESC
),
tu_cod AS (
    SELECT DISTINCT ON (LOWER(TRIM(t.codigo)))
        LOWER(TRIM(t.codigo)) AS key_cod,
        t.nivel, t.codigo, t.nombre, t.padre, t.area_km2, t.geom_web
    FROM public.territorio_unidades t
    WHERE t.geom_web IS NOT NULL AND TRIM(t.codigo) <> ''
    ORDER BY LOWER(TRIM(t.codigo)), t.area_km2 DESC
),
tu_nom AS (
    SELECT DISTINCT ON (LOWER(TRIM(t.nombre)))
        LOWER(TRIM(t.nombre)) AS key_nom,
        t.nivel, t.codigo, t.nombre, t.padre, t.area_km2, t.geom_web
    FROM public.territorio_unidades t
    WHERE t.geom_web IS NOT NULL AND TRIM(t.nombre) <> ''
    ORDER BY LOWER(TRIM(t.nombre)), t.area_km2 DESC
),
joined AS (
    SELECT
        m.*,
        CASE
            WHEN cn3.geom_raw IS NOT NULL THEN 'public.cuencas (NSS3)'
            WHEN {geom_nss2_ref} IS NOT NULL THEN 'public.cuencas (NSS2)'
            WHEN {geom_nss1_ref} IS NOT NULL THEN 'public.cuencas (NSS1)'
            WHEN COALESCE(te.geom_web, tc.geom_web, tn.geom_web) IS NOT NULL THEN 'public.territorio_unidades'
            ELSE NULL
        END AS fuente_geometria,
        COALESCE(
            CASE WHEN cn3.geom_raw IS NOT NULL THEN 'NSS3' END,
            CASE WHEN {geom_nss2_ref} IS NOT NULL THEN 'NSS2' END,
            CASE WHEN {geom_nss1_ref} IS NOT NULL THEN 'NSS1' END,
            te.nivel, tc.nivel, tn.nivel
        ) AS nivel_territorio,
        COALESCE(
            cn3.cod_nss3,
            te.codigo, tc.codigo, tn.codigo,
            m.key_cod
        ) AS codigo_territorio,
        COALESCE(
            cn3.nom_nss3,
            te.nombre, tc.nombre, tn.nombre,
            m.u_clean
        ) AS nombre_territorio,
        COALESCE(
            cn3.padre_c,
            te.padre, tc.padre, tn.padre,
            ''
        ) AS padre_territorio,
        COALESCE(te.area_km2, tc.area_km2, tn.area_km2) AS area_catalogo_km2,
        COALESCE(cn3.geom_raw, {geom_nss2_ref}, {geom_nss1_ref}, te.geom_web, tc.geom_web, tn.geom_web) AS geom_win
    FROM base_m m
    LEFT JOIN cuencas_nss3 cn3
        ON m.nivel_analisis IN ('cuenca_nss3_unica', 'nss3', 'nom_nss3')
       AND cn3.key_cod = m.key_cod
    {join_nss2}
    {join_nss1}
    LEFT JOIN tu_etq te
        ON cn3.geom_raw IS NULL
       AND te.key_niv = LOWER(TRIM(m.nivel_analisis))
       AND te.key_etq = m.u_low
    LEFT JOIN tu_cod tc
        ON cn3.geom_raw IS NULL
       AND te.geom_web IS NULL
       AND tc.key_cod = m.key_cod
    LEFT JOIN tu_nom tn
        ON cn3.geom_raw IS NULL
       AND te.geom_web IS NULL
       AND tc.geom_web IS NULL
       AND tn.key_nom = m.u_low
)
SELECT
    {fid_expr} AS fid,
    m.nivel_analisis,
    m.unidad_analisis,
    m.catalogo_origen,
    m.fuente_geometria,
    m.nivel_territorio,
    m.codigo_territorio,
    m.nombre_territorio,
    m.padre_territorio,
    m.area_catalogo_km2,
    m.area_km2,
    m.z_min_m,
    m.z_max_m,
    m.relieve_m,
    m.pendiente_media_pct,
    m.numero_melton,
    m.d2d_fractal,
    m.r2_fractal,
    m.lacunaridad,
    m.orden_strahler,
    m.rb_horton,
    m.n1_orden1,
    m.d1_cauces_km2,
    m.longitud_red_km,
    m.dd_km_km2,
    m.sinuosidad,
    m.angulo_confluencia_deg,
    m.azimut_deg,
    m.eje_cardinal,
    m.anisotropia_r,
    m.entropia_h,
    m.bosque_natural_pct,
    m.urbano_impermeable_pct,
    m.coef_torrencialidad_ct,
    m.indice_torrencialidad_itmf,
    m.categoria_torrencialidad,
    m.amenaza_dominante,
    m.area_critica_inundacion_twi_pct,
    m.area_critica_torrencial_spi_pct,
    m.lat_centroide,
    m.lon_centroide,
    m.resolucion_px,
    m.umbral_d8_pct,
    m.fecha_actualizacion,
    {p}ST_Multi(
        {p}ST_CollectionExtract(
            CASE
                WHEN {p}ST_SRID(m.geom_win) IN (0, 4326)
                    THEN {p}ST_SetSRID(m.geom_win, 4326)
                ELSE {p}ST_Transform(m.geom_win, 4326)
            END,
            3
        )
    ) AS geom
FROM joined m
WHERE m.geom_win IS NOT NULL;
"""

    # Respaldo solo con `public.territorio_unidades` (Hash Joins sin LATERAL)
    return f"""-- Vista GIS Poligonal Optimizada (`public.territorio_unidades`)
CREATE OR REPLACE VIEW public.{VISTA_MATRIZ_MAESTRA_GEOM} AS
WITH base_m AS (
    SELECT
        m.*,
        TRIM(m.unidad_analisis) AS u_clean,
        LOWER(TRIM(m.unidad_analisis)) AS u_low,
        LOWER(
            COALESCE(
                NULLIF(TRIM((REGEXP_MATCH(m.unidad_analisis, '\\(([^()]+)\\)\\s*$'))[1]), ''),
                TRIM(m.unidad_analisis)
            )
        ) AS key_cod
    FROM public.{TABLA_MATRIZ_MAESTRA} m
),
tu_etq AS (
    SELECT DISTINCT ON (LOWER(TRIM(t.nivel)), LOWER(TRIM(t.nombre || ' (' || t.codigo || ')')))
        LOWER(TRIM(t.nivel)) AS key_niv,
        LOWER(TRIM(t.nombre || ' (' || t.codigo || ')')) AS key_etq,
        t.nivel, t.codigo, t.nombre, t.padre, t.area_km2, t.geom_web
    FROM public.territorio_unidades t
    WHERE t.geom_web IS NOT NULL
    ORDER BY LOWER(TRIM(t.nivel)), LOWER(TRIM(t.nombre || ' (' || t.codigo || ')')), t.area_km2 DESC
),
tu_cod AS (
    SELECT DISTINCT ON (LOWER(TRIM(t.codigo)))
        LOWER(TRIM(t.codigo)) AS key_cod,
        t.nivel, t.codigo, t.nombre, t.padre, t.area_km2, t.geom_web
    FROM public.territorio_unidades t
    WHERE t.geom_web IS NOT NULL AND TRIM(t.codigo) <> ''
    ORDER BY LOWER(TRIM(t.codigo)), t.area_km2 DESC
),
tu_nom AS (
    SELECT DISTINCT ON (LOWER(TRIM(t.nombre)))
        LOWER(TRIM(t.nombre)) AS key_nom,
        t.nivel, t.codigo, t.nombre, t.padre, t.area_km2, t.geom_web
    FROM public.territorio_unidades t
    WHERE t.geom_web IS NOT NULL AND TRIM(t.nombre) <> ''
    ORDER BY LOWER(TRIM(t.nombre)), t.area_km2 DESC
),
joined AS (
    SELECT
        m.*,
        'public.territorio_unidades'::text AS fuente_geometria,
        COALESCE(te.nivel, tc.nivel, tn.nivel) AS nivel_territorio,
        COALESCE(te.codigo, tc.codigo, tn.codigo, m.key_cod) AS codigo_territorio,
        COALESCE(te.nombre, tc.nombre, tn.nombre, m.u_clean) AS nombre_territorio,
        COALESCE(te.padre, tc.padre, tn.padre, '') AS padre_territorio,
        COALESCE(te.area_km2, tc.area_km2, tn.area_km2) AS area_catalogo_km2,
        COALESCE(te.geom_web, tc.geom_web, tn.geom_web) AS geom_win
    FROM base_m m
    LEFT JOIN tu_etq te
        ON te.key_niv = LOWER(TRIM(m.nivel_analisis))
       AND te.key_etq = m.u_low
    LEFT JOIN tu_cod tc
        ON te.geom_web IS NULL
       AND tc.key_cod = m.key_cod
    LEFT JOIN tu_nom tn
        ON te.geom_web IS NULL
       AND tc.geom_web IS NULL
       AND tn.key_nom = m.u_low
)
SELECT
    {fid_expr} AS fid,
    m.nivel_analisis,
    m.unidad_analisis,
    m.catalogo_origen,
    m.fuente_geometria,
    m.nivel_territorio,
    m.codigo_territorio,
    m.nombre_territorio,
    m.padre_territorio,
    m.area_catalogo_km2,
    m.area_km2,
    m.z_min_m,
    m.z_max_m,
    m.relieve_m,
    m.pendiente_media_pct,
    m.numero_melton,
    m.d2d_fractal,
    m.r2_fractal,
    m.lacunaridad,
    m.orden_strahler,
    m.rb_horton,
    m.n1_orden1,
    m.d1_cauces_km2,
    m.longitud_red_km,
    m.dd_km_km2,
    m.sinuosidad,
    m.angulo_confluencia_deg,
    m.azimut_deg,
    m.eje_cardinal,
    m.anisotropia_r,
    m.entropia_h,
    m.bosque_natural_pct,
    m.urbano_impermeable_pct,
    m.coef_torrencialidad_ct,
    m.indice_torrencialidad_itmf,
    m.categoria_torrencialidad,
    m.amenaza_dominante,
    m.area_critica_inundacion_twi_pct,
    m.area_critica_torrencial_spi_pct,
    m.lat_centroide,
    m.lon_centroide,
    m.resolucion_px,
    m.umbral_d8_pct,
    m.fecha_actualizacion,
    {p}ST_Multi(
        {p}ST_CollectionExtract(
            CASE
                WHEN {p}ST_SRID(m.geom_win) IN (0, 4326)
                    THEN {p}ST_SetSRID(m.geom_win, 4326)
                ELSE {p}ST_Transform(m.geom_win, 4326)
            END,
            3
        )
    ) AS geom
FROM joined m
WHERE m.geom_win IS NOT NULL;
"""


def _detectar_esquema_postgis(conn: Any) -> str:
    from sqlalchemy import text
    for sch in ("extensions", "public"):
        try:
            ok = conn.execute(
                text(
                    "SELECT 1 FROM pg_type t JOIN pg_namespace n ON t.typnamespace = n.oid "
                    "WHERE n.nspname = :sch AND t.typname = 'geometry' LIMIT 1"
                ),
                {"sch": sch},
            ).scalar()
            if ok:
                return sch
        except Exception:
            continue
    return "public"


def _detectar_prefijo_st(conn: Any) -> str:
    from sqlalchemy import text
    for sch in ("public", "extensions"):
        try:
            ok = conn.execute(
                text(
                    "SELECT 1 FROM pg_proc p JOIN pg_namespace n ON p.pronamespace = n.oid "
                    "WHERE n.nspname = :sch AND p.proname = 'st_setsrid' LIMIT 1"
                ),
                {"sch": sch},
            ).scalar()
            if ok:
                return f"{sch}."
        except Exception:
            continue
    return ""


def _crear_vista_gis_en_conn(conn: Any) -> Tuple[bool, str]:
    """Crea o reemplaza la vista GIS rápida (Hash Joins) detectando `public.cuencas` y `public.territorio_unidades`."""
    from sqlalchemy import text

    tu_ok = bool(conn.execute(text("SELECT to_regclass('public.territorio_unidades') IS NOT NULL")).scalar())
    info_c = _detectar_info_cuencas_en_conn(conn)
    if not tu_ok and not info_c["existe"]:
        return False, "No se encontraron `public.territorio_unidades` ni `public.cuencas`."

    st_pref = _detectar_prefijo_st(conn)
    ddl_v = obtener_ddl_vista_gis_sql(
        st_prefix=st_pref,
        incluir_cuencas=bool(info_c["existe"]),
        cuencas_geom_col=info_c["geom_col"] or "geom",
        cuencas_cols=info_c["cols"],
    )
    conn.execute(text(f"DROP VIEW IF EXISTS public.{VISTA_MATRIZ_MAESTRA_GEOM}"))
    conn.execute(text(ddl_v))
    fuentes = []
    if info_c["existe"]:
        fuentes.append(f"public.cuencas ({info_c['geom_col']})")
    if tu_ok:
        fuentes.append("public.territorio_unidades")
    return True, " + ".join(fuentes)


def asegurar_tabla_matriz_maestra() -> Tuple[bool, str]:
    """Crea o verifica de forma idempotente `public.matriz_maestra_fractal` y su vista GIS."""
    try:
        from sqlalchemy import text
        from modules.db_manager import get_engine

        engine = get_engine()
        with engine.begin() as conn:
            pgis_sch = _detectar_esquema_postgis(conn)
            ddl = obtener_ddl_matriz_maestra_sql(pgis_sch)
            for stmt in [s.strip() for s in ddl.split(";") if s.strip()]:
                if stmt.startswith("--") and "\n" not in stmt:
                    continue
                conn.execute(text(stmt))
            ok_v, fnt_v = _crear_vista_gis_en_conn(conn)
            vista_msg = f" y vista GIS `public.{VISTA_MATRIZ_MAESTRA_GEOM}` ({fnt_v})" if ok_v else ""
        return True, f"Tabla `public.{TABLA_MATRIZ_MAESTRA}` lista en Supabase PostGIS (esquema `{pgis_sch}`){vista_msg}."
    except Exception as exc:
        return False, f"No se pudo crear/verificar `public.{TABLA_MATRIZ_MAESTRA}`: {exc}"


def asegurar_vista_gis_matriz_maestra() -> Tuple[bool, str]:
    """Crea o reemplaza `public.vw_matriz_maestra_fractal_geom` (Hash Joins ultrarrápidos)."""
    try:
        from sqlalchemy import text
        from modules.db_manager import get_engine

        engine = get_engine()
        with engine.begin() as conn:
            conn.execute(text("SET LOCAL statement_timeout = '30s'"))
            t_m = conn.execute(text("SELECT to_regclass(:t) IS NOT NULL"), {"t": f"public.{TABLA_MATRIZ_MAESTRA}"}).scalar()
            if not t_m:
                return False, f"Primero crea `public.{TABLA_MATRIZ_MAESTRA}`."
            ok_v, fnt_v = _crear_vista_gis_en_conn(conn)
            if not ok_v:
                return False, fnt_v
        return (
            True,
            f"Vista GIS `public.{VISTA_MATRIZ_MAESTRA_GEOM}` actualizada (Hash Joins · fuentes: `{fnt_v}`).",
        )
    except Exception as exc:
        return False, f"No se pudo crear la vista GIS `public.{VISTA_MATRIZ_MAESTRA_GEOM}`: {exc}"


def diagnosticar_cobertura_vista_gis(
    nivel_analisis: Optional[str] = None,
) -> Tuple[Dict[str, Any], Optional[str]]:
    """
    Audita cuántos registros de `public.matriz_maestra_fractal` enlazan con polígono en
    `public.vw_matriz_maestra_fractal_geom` en consultas acotadas con timeout de 20s.
    """
    try:
        from sqlalchemy import text
        from modules.db_manager import get_engine

        engine = get_engine()
        with engine.begin() as conn:
            conn.execute(text("SET LOCAL statement_timeout = '20s'"))
            ex_v = conn.execute(
                text("SELECT to_regclass(:v) IS NOT NULL"),
                {"v": f"public.{VISTA_MATRIZ_MAESTRA_GEOM}"},
            ).scalar()
            if not ex_v:
                return {"vista_existe": False}, None

            where_m = ""
            params: Dict[str, Any] = {}
            if nivel_analisis and nivel_analisis != "(Todos los niveles)":
                where_m = "WHERE nivel_analisis = :niv"
                params["niv"] = str(nivel_analisis).strip()

            tot_m = int(
                conn.execute(text(f"SELECT COUNT(*) FROM public.{TABLA_MATRIZ_MAESTRA} {where_m}"), params).scalar() or 0
            )

            # Desglose y conteo en UNA sola pasada sobre la vista
            por_fuente: Dict[str, int] = {}
            try:
                rows_f = conn.execute(
                    text(
                        f"SELECT fuente_geometria, COUNT(*) FROM public.{VISTA_MATRIZ_MAESTRA_GEOM} "
                        f"{where_m} GROUP BY fuente_geometria ORDER BY COUNT(*) DESC"
                    ),
                    params,
                ).fetchall()
                por_fuente = {str(r[0]): int(r[1]) for r in rows_f}
                tot_v = sum(por_fuente.values())
            except Exception:
                tot_v = int(
                    conn.execute(text(f"SELECT COUNT(*) FROM public.{VISTA_MATRIZ_MAESTRA_GEOM} {where_m}"), params).scalar() or 0
                )
                por_fuente = {"Vista anterior (pulsa Actualizar Vista GIS SQL)": tot_v}

            faltantes: List[str] = []
            if tot_v < tot_m:
                where_miss = "AND m.nivel_analisis = :niv" if params else ""
                rows_miss = conn.execute(
                    text(
                        f"SELECT m.nivel_analisis, m.unidad_analisis "
                        f"FROM public.{TABLA_MATRIZ_MAESTRA} m "
                        f"LEFT JOIN public.{VISTA_MATRIZ_MAESTRA_GEOM} v "
                        f"  ON v.nivel_analisis = m.nivel_analisis AND v.unidad_analisis = m.unidad_analisis "
                        f"WHERE v.unidad_analisis IS NULL {where_miss} "
                        f"ORDER BY m.nivel_analisis, m.unidad_analisis LIMIT 25"
                    ),
                    params,
                ).fetchall()
                faltantes = [f"[{r[0]}] {r[1]}" for r in rows_miss]

        pct = round((tot_v / float(max(1, tot_m))) * 100.0, 2) if tot_m > 0 else 0.0
        return {
            "vista_existe": True,
            "total_matriz": tot_m,
            "total_enlazadas": tot_v,
            "pct_cobertura": pct,
            "por_fuente": por_fuente,
            "sin_geometria": faltantes,
        }, None
    except Exception as exc:
        return {"vista_existe": False}, str(exc)


def eliminar_niveles_matriz_supabase(
    niveles: List[str],
    eliminar_sin_nombre: bool = False,
) -> Tuple[bool, str, int]:
    """
    Elimina de forma controlada niveles redundantes (ej. `nom_nss3`, `nom_nss2`, `nom_nss1`
    anteriores al código IDEAM) y/o filas `Sin nombre` de `public.matriz_maestra_fractal`.
    """
    if not niveles and not eliminar_sin_nombre:
        return False, "No seleccionaste ningún nivel para eliminar.", 0
    try:
        from sqlalchemy import text
        from modules.db_manager import get_engine

        engine = get_engine()
        total_del = 0
        with engine.begin() as conn:
            for niv in niveles:
                res = conn.execute(
                    text(f"DELETE FROM public.{TABLA_MATRIZ_MAESTRA} WHERE nivel_analisis = :niv"),
                    {"niv": str(niv).strip()},
                )
                total_del += int(res.rowcount or 0)
            if eliminar_sin_nombre:
                res_sn = conn.execute(
                    text(
                        f"DELETE FROM public.{TABLA_MATRIZ_MAESTRA} "
                        "WHERE LOWER(TRIM(unidad_analisis)) IN ('sin nombre', 'none', 'null', '')"
                    )
                )
                total_del += int(res_sn.rowcount or 0)
        return True, f"Eliminados **{total_del:,} registros** de `public.{TABLA_MATRIZ_MAESTRA}`.", total_del
    except Exception as exc:
        return False, f"Error eliminando registros: {exc}", 0


def exportar_geojson_vista_gis(
    nivel_analisis: Optional[str] = None,
    limit: int = 2500,
    simplify_tol: float = 0.0,
    categoria: Optional[str] = None,
) -> Tuple[Optional[str], int, Optional[str]]:
    """
    Exporta un GeoJSON FeatureCollection poligonal directamente desde la vista SQL
    `public.vw_matriz_maestra_fractal_geom` con timeout de seguridad (45s).
    """
    try:
        from sqlalchemy import text
        from modules.db_manager import get_engine

        engine = get_engine()
        with engine.begin() as conn:
            conn.execute(text("SET LOCAL statement_timeout = '45s'"))
            existe = conn.execute(
                text("SELECT to_regclass(:v) IS NOT NULL"),
                {"v": f"public.{VISTA_MATRIZ_MAESTRA_GEOM}"},
            ).scalar()
            if not existe:
                return None, 0, f"La vista `public.{VISTA_MATRIZ_MAESTRA_GEOM}` aún no existe. Pulsa 'Actualizar / Verificar Tabla y Vista GIS SQL'."

            cols_view = {
                str(r[0]).lower()
                for r in conn.execute(
                    text(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_schema = 'public' AND table_name = :v"
                    ),
                    {"v": VISTA_MATRIZ_MAESTRA_GEOM},
                ).fetchall()
            }

            p = _detectar_prefijo_st(conn)
            conds = []
            params: Dict[str, Any] = {"lim": int(limit)}
            if nivel_analisis and nivel_analisis != "(Todos los niveles)":
                conds.append("nivel_analisis = :niv")
                params["niv"] = str(nivel_analisis).strip()
            if categoria and categoria != "(Todas)":
                conds.append("categoria_torrencialidad = :cat")
                params["cat"] = str(categoria).strip()
            where_sql = ("WHERE " + " AND ".join(conds)) if conds else ""

            cols_deseadas = [
                "fid", "nivel_analisis", "unidad_analisis", "fuente_geometria",
                "codigo_territorio", "padre_territorio",
                "area_km2", "relieve_m", "pendiente_media_pct", "numero_melton",
                "d2d_fractal", "r2_fractal", "lacunaridad", "orden_strahler", "rb_horton",
                "dd_km_km2", "sinuosidad", "angulo_confluencia_deg", "azimut_deg", "eje_cardinal",
                "anisotropia_r", "entropia_h", "bosque_natural_pct", "urbano_impermeable_pct",
                "coef_torrencialidad_ct", "indice_torrencialidad_itmf", "categoria_torrencialidad",
                "amenaza_dominante", "area_critica_inundacion_twi_pct", "area_critica_torrencial_spi_pct",
            ]
            cols_props = [c for c in cols_deseadas if c in cols_view]

            if float(simplify_tol) > 0.0:
                params["stol"] = float(simplify_tol)
                geom_sql = f"{p}ST_AsGeoJSON({p}ST_SimplifyPreserveTopology(geom, :stol), 5)"
            else:
                geom_sql = f"{p}ST_AsGeoJSON(geom, 6)"

            q = text(
                f"SELECT {', '.join(cols_props)}, {geom_sql} AS __gjson "
                f"FROM public.{VISTA_MATRIZ_MAESTRA_GEOM} {where_sql} "
                "ORDER BY indice_torrencialidad_itmf DESC NULLS LAST LIMIT :lim"
            )
            rows = conn.execute(q, params).fetchall()

        if not rows:
            return None, 0, None

        feats: List[Dict[str, Any]] = []
        for r in rows:
            g_txt = r[-1]
            if not g_txt:
                continue
            try:
                geom_obj = json.loads(g_txt)
            except Exception:
                continue
            props = {}
            for idx_c, cname in enumerate(cols_props):
                v = r[idx_c]
                if isinstance(v, (int, float, str, bool)) or v is None:
                    props[cname] = v
                else:
                    try:
                        props[cname] = float(v)
                    except Exception:
                        props[cname] = str(v)
            feats.append({"type": "Feature", "geometry": geom_obj, "properties": props})

        fc = {
            "type": "FeatureCollection",
            "name": VISTA_MATRIZ_MAESTRA_GEOM,
            "metadata": {
                "crs": "EPSG:4326",
                "source_view": f"public.{VISTA_MATRIZ_MAESTRA_GEOM}",
                "n_features": len(feats),
                "simplified_tol_deg": float(simplify_tol),
            },
            "features": feats,
        }
        return json.dumps(fc, ensure_ascii=False), len(feats), None
    except Exception as exc:
        return None, 0, str(exc)


# ==============================================================================
# 2. UPSERT INCREMENTAL Y CONSULTAS DE PROGRESO EN SUPABASE
# ==============================================================================
def _clean_num(val: Any, as_int: bool = False) -> Any:
    if val is None:
        return None
    try:
        if pd.isna(val):
            return None
    except Exception:
        pass
    try:
        f = float(val)
        if math.isnan(f) or math.isinf(f):
            return None
        return int(round(f)) if as_int else f
    except Exception:
        return None


def _clean_str(val: Any) -> Optional[str]:
    if val is None:
        return None
    try:
        if pd.isna(val):
            return None
    except Exception:
        pass
    s = str(val).strip()
    return s if s else None


def guardar_lote_matriz_maestra_supabase(
    df_lote: pd.DataFrame,
    nivel_analisis: str,
    catalogo_origen: str = "",
    resolucion_px: int = 256,
    umbral_d8_pct: float = 94.5,
) -> Tuple[bool, str, int]:
    """
    Inserta o actualiza (`ON CONFLICT (nivel_analisis, unidad_analisis) DO UPDATE`)
    las filas de `df_lote` dentro de `public.matriz_maestra_fractal`.
    """
    if df_lote is None or df_lote.empty:
        return True, "No había filas nuevas para guardar.", 0

    ok_tab, msg_tab = asegurar_tabla_matriz_maestra()
    if not ok_tab:
        return False, msg_tab, 0

    try:
        from sqlalchemy import text
        from modules.db_manager import get_engine

        engine = get_engine()
        nivel_clean = str(nivel_analisis or "General").strip() or "General"
        cat_clean = str(catalogo_origen or "").strip()[:140]

        sql_cols_metricas = [sql_c for _, sql_c, _ in MAPA_DF_A_SQL if sql_c != "unidad_analisis"]
        all_insert_cols = (
            ["nivel_analisis", "unidad_analisis", "catalogo_origen"]
            + sql_cols_metricas
            + ["resolucion_px", "umbral_d8_pct", "fecha_actualizacion", "geom_centroide"]
        )

        with engine.begin() as conn:
            p = _detectar_prefijo_st(conn)
            placeholders = [
                f":{c}" for c in (["nivel_analisis", "unidad_analisis", "catalogo_origen"] + sql_cols_metricas + ["resolucion_px", "umbral_d8_pct"])
            ] + [
                "NOW()",
                f"CASE WHEN :lon_centroide IS NOT NULL AND :lat_centroide IS NOT NULL "
                f"THEN {p}ST_SetSRID({p}ST_MakePoint(:lon_centroide, :lat_centroide), 4326) ELSE NULL END",
            ]

            update_cols = ["catalogo_origen"] + sql_cols_metricas + ["resolucion_px", "umbral_d8_pct", "fecha_actualizacion", "geom_centroide"]
            set_clause = ", ".join(f"{c} = EXCLUDED.{c}" for c in update_cols)

            sql_upsert = text(
                f"INSERT INTO public.{TABLA_MATRIZ_MAESTRA} ({', '.join(all_insert_cols)}) "
                f"VALUES ({', '.join(placeholders)}) "
                f"ON CONFLICT (nivel_analisis, unidad_analisis) DO UPDATE SET {set_clause}"
            )

            int_cols = {"orden_strahler", "n1_orden1"}
            str_cols = {"eje_cardinal", "categoria_torrencialidad", "amenaza_dominante"}

            payload_rows: List[Dict[str, Any]] = []
            for _, row in df_lote.iterrows():
                u_nom = _clean_str(row.get("Unidad_Analisis"))
                if not u_nom:
                    continue
                rec: Dict[str, Any] = {
                    "nivel_analisis": nivel_clean,
                    "unidad_analisis": u_nom,
                    "catalogo_origen": cat_clean,
                    "resolucion_px": int(resolucion_px),
                    "umbral_d8_pct": float(umbral_d8_pct),
                }
                for df_c, sql_c, _ in MAPA_DF_A_SQL:
                    if sql_c == "unidad_analisis":
                        continue
                    v_raw = row.get(df_c)
                    if sql_c in str_cols:
                        rec[sql_c] = _clean_str(v_raw)
                    elif sql_c in int_cols:
                        rec[sql_c] = _clean_num(v_raw, as_int=True)
                    else:
                        rec[sql_c] = _clean_num(v_raw, as_int=False)
                payload_rows.append(rec)

            if payload_rows:
                conn.execute(sql_upsert, payload_rows)

        return (
            True,
            f"Guardadas/actualizadas **{len(payload_rows)} unidades** en `public.{TABLA_MATRIZ_MAESTRA}` (nivel `{nivel_clean}`).",
            len(payload_rows),
        )
    except Exception as exc:
        return False, f"Error guardando lote en `public.{TABLA_MATRIZ_MAESTRA}`: {exc}", 0


def listar_unidades_guardadas_por_nivel(nivel_analisis: str) -> Set[str]:
    """Devuelve el conjunto de `unidad_analisis` ya presentes en Supabase para ese nivel."""
    try:
        from sqlalchemy import text
        from modules.db_manager import get_engine

        engine = get_engine()
        with engine.connect() as conn:
            existe = conn.execute(
                text("SELECT to_regclass(:t) IS NOT NULL"),
                {"t": f"public.{TABLA_MATRIZ_MAESTRA}"},
            ).scalar()
            if not existe:
                return set()
            rows = conn.execute(
                text(
                    f"SELECT unidad_analisis FROM public.{TABLA_MATRIZ_MAESTRA} "
                    "WHERE nivel_analisis = :niv"
                ),
                {"niv": str(nivel_analisis).strip()},
            ).fetchall()
            return {str(r[0]).strip() for r in rows if r[0] is not None}
    except Exception:
        return set()


def listar_resumen_niveles_matriz_supabase() -> Tuple[pd.DataFrame, Optional[str]]:
    """Resumen por `nivel_analisis` de los registros ya acumulados en `public.matriz_maestra_fractal`."""
    try:
        from sqlalchemy import text
        from modules.db_manager import get_engine

        engine = get_engine()
        with engine.connect() as conn:
            existe = conn.execute(
                text("SELECT to_regclass(:t) IS NOT NULL"),
                {"t": f"public.{TABLA_MATRIZ_MAESTRA}"},
            ).scalar()
            if not existe:
                return pd.DataFrame(), None
            rows = conn.execute(
                text(
                    f"SELECT nivel_analisis, COUNT(*) AS n_unidades, "
                    "ROUND(AVG(indice_torrencialidad_itmf)::numeric, 1) AS itmf_medio, "
                    "ROUND(MAX(indice_torrencialidad_itmf)::numeric, 1) AS itmf_max, "
                    "MAX(fecha_actualizacion) AS ultima_actualizacion "
                    f"FROM public.{TABLA_MATRIZ_MAESTRA} "
                    "GROUP BY nivel_analisis "
                    "ORDER BY n_unidades DESC, nivel_analisis"
                )
            ).fetchall()
            df = pd.DataFrame(
                rows,
                columns=["nivel_analisis", "n_unidades", "itmf_medio", "itmf_max", "ultima_actualizacion"],
            )
            return df, None
    except Exception as exc:
        return pd.DataFrame(), str(exc)


def cargar_matriz_maestra_desde_supabase(
    nivel_analisis: Optional[str] = None,
    limit: int = 5000,
) -> Tuple[pd.DataFrame, Optional[str]]:
    """Consulta la Matriz Maestra acumulada en `public.matriz_maestra_fractal`."""
    try:
        from sqlalchemy import text
        from modules.db_manager import get_engine

        engine = get_engine()
        sql_cols = ["nivel_analisis", "catalogo_origen"] + [sql_c for _, sql_c, _ in MAPA_DF_A_SQL] + ["resolucion_px", "umbral_d8_pct", "fecha_actualizacion"]
        with engine.connect() as conn:
            existe = conn.execute(
                text("SELECT to_regclass(:t) IS NOT NULL"),
                {"t": f"public.{TABLA_MATRIZ_MAESTRA}"},
            ).scalar()
            if not existe:
                return pd.DataFrame(), None

            where_sql = ""
            params: Dict[str, Any] = {"lim": int(limit)}
            if nivel_analisis and nivel_analisis != "(Todos los niveles)":
                where_sql = "WHERE nivel_analisis = :niv"
                params["niv"] = str(nivel_analisis).strip()

            q = text(
                f"SELECT {', '.join(sql_cols)} FROM public.{TABLA_MATRIZ_MAESTRA} "
                f"{where_sql} "
                "ORDER BY indice_torrencialidad_itmf DESC NULLS LAST, unidad_analisis "
                "LIMIT :lim"
            )
            rows = conn.execute(q, params).fetchall()

        if not rows:
            return pd.DataFrame(), None

        df = pd.DataFrame(rows, columns=sql_cols)
        rename_map = {
            "nivel_analisis": "Nivel_Analisis",
            "catalogo_origen": "Catalogo_Origen",
            "resolucion_px": "Resolucion_px",
            "umbral_d8_pct": "Umbral_D8_pct",
            "fecha_actualizacion": "Fecha_Actualizacion",
            **MAPA_SQL_A_DF,
        }
        df = df.rename(columns=rename_map)
        if "Fecha_Actualizacion" in df.columns:
            try:
                ts = pd.to_datetime(df["Fecha_Actualizacion"], utc=True, errors="coerce")
                df["Fecha_Actualizacion"] = ts.dt.tz_convert("America/Bogota").dt.strftime("%Y-%m-%d %H:%M:%S")
            except Exception:
                df["Fecha_Actualizacion"] = df["Fecha_Actualizacion"].astype(str)
        return df, None
    except Exception as exc:
        return pd.DataFrame(), str(exc)


# ==============================================================================
# 3. CARGA DINÁMICA DE CUENCAS DESDE `public.cuencas` (SUPABASE POSTGIS)
# ==============================================================================
def inspeccionar_tabla_postgis_generica(tabla: str = "cuencas") -> Tuple[Dict[str, Any], Optional[str]]:
    """
    Inspecciona columnas de texto/código y la columna de geometría de cualquier tabla
    espacial en Supabase `public` (p. ej. `public.cuencas`, `public.municipios`, `public.veredas_geometria`).
    """
    try:
        from sqlalchemy import text
        from modules.db_manager import get_engine

        engine = get_engine()
        with engine.connect() as conn:
            existe = conn.execute(
                text("SELECT to_regclass(:t) IS NOT NULL"),
                {"t": f"public.{tabla}"},
            ).scalar()
            if not existe:
                return {}, f"La tabla `public.{tabla}` no existe."

            cols_info = conn.execute(
                text(
                    "SELECT column_name, data_type, udt_name "
                    "FROM information_schema.columns "
                    "WHERE table_schema = 'public' AND table_name = :tb "
                    "ORDER BY ordinal_position"
                ),
                {"tb": tabla},
            ).fetchall()

            geom_col = None
            attr_cols: List[str] = []
            for cname, dtype, udt in cols_info:
                if str(udt).lower() == "geometry" or str(dtype).lower() == "user-defined":
                    if geom_col is None or "geom" in str(cname).lower():
                        geom_col = str(cname)
                else:
                    attr_cols.append(str(cname))

            n_rows = int(conn.execute(text(f'SELECT COUNT(*) FROM public."{tabla}"')).scalar() or 0)
            return {
                "tabla": tabla,
                "geom_col": geom_col,
                "attr_cols": attr_cols,
                "n_rows": n_rows,
            }, None
    except Exception as exc:
        return {}, str(exc)


def cargar_tabla_postgis_como_gdf(
    tabla: str,
    geom_col: str,
    attr_cols: List[str],
    col_filtro: Optional[str] = None,
    valor_filtro: Optional[str] = None,
    limit: int = 3500,
) -> Tuple[gpd.GeoDataFrame, Optional[str]]:
    """Carga una tabla PostGIS de `public` en EPSG:4326 con filtro opcional."""
    try:
        from sqlalchemy import text
        from modules.db_manager import get_engine

        # Validar nombres de columna contra caracteres inválidos
        cols_safe = [c for c in attr_cols if c.replace("_", "").isalnum()][:18]
        if not geom_col or not geom_col.replace("_", "").isalnum():
            return gpd.GeoDataFrame(), "Columna de geometría no válida."

        engine = get_engine()
        with engine.connect() as conn:
            p = _detectar_prefijo_st(conn)
            g_id = f'"{geom_col}"'
            geom_expr = (
                f"CASE WHEN {p}ST_SRID({g_id}) IN (0, 4326) "
                f"THEN {p}ST_AsGeoJSON({g_id}) "
                f"ELSE {p}ST_AsGeoJSON({p}ST_Transform({g_id}, 4326)) END"
            )
            sel_cols = ", ".join(f'"{c}"' for c in cols_safe)
            sel_expr = f"{sel_cols}, {geom_expr} AS __geom_json" if sel_cols else f"{geom_expr} AS __geom_json"

            where_sql = f"WHERE {g_id} IS NOT NULL"
            params: Dict[str, Any] = {"lim": int(limit)}
            if col_filtro and valor_filtro and valor_filtro != "(Todas)" and col_filtro in cols_safe:
                where_sql += f' AND CAST("{col_filtro}" AS TEXT) = :fval'
                params["fval"] = str(valor_filtro)

            q = text(f'SELECT {sel_expr} FROM public."{tabla}" {where_sql} LIMIT :lim')
            rows = conn.execute(q, params).fetchall()

        if not rows:
            return gpd.GeoDataFrame(), None

        recs: List[Dict[str, Any]] = []
        geoms: List[Any] = []
        for r in rows:
            g_txt = r[-1]
            if not g_txt:
                continue
            try:
                gm = shape(json.loads(g_txt))
                if gm.is_empty:
                    continue
            except Exception:
                continue
            recs.append({cols_safe[i]: r[i] for i in range(len(cols_safe))})
            geoms.append(gm)

        if not geoms:
            return gpd.GeoDataFrame(), "No se encontraron geometrías válidas."

        return gpd.GeoDataFrame(recs, geometry=geoms, crs="EPSG:4326"), None
    except Exception as exc:
        return gpd.GeoDataFrame(), str(exc)


def listar_valores_distintos_columna_postgis(tabla: str, col: str, limit: int = 200) -> List[str]:
    """Lista los valores distintos de una columna en una tabla de `public` para filtros rápidos."""
    if not col or not col.replace("_", "").isalnum():
        return []
    try:
        from sqlalchemy import text
        from modules.db_manager import get_engine

        engine = get_engine()
        with engine.connect() as conn:
            rows = conn.execute(
                text(
                    f'SELECT DISTINCT CAST("{col}" AS TEXT) AS v '
                    f'FROM public."{tabla}" '
                    f'WHERE "{col}" IS NOT NULL AND TRIM(CAST("{col}" AS TEXT)) <> \'\' '
                    "ORDER BY v LIMIT :lim"
                ),
                {"lim": int(limit)},
            ).fetchall()
            return [str(r[0]) for r in rows]
    except Exception:
        return []


if __name__ == "__main__":
    print("Ejecutando autodiagnóstico de fractal_matriz_db.py (Fase 6C)...")
    ddl = obtener_ddl_matriz_maestra_sql("extensions")
    assert "CREATE TABLE IF NOT EXISTS public.matriz_maestra_fractal" in ddl
    assert "PRIMARY KEY (nivel_analisis, unidad_analisis)" in ddl
    assert "indice_torrencialidad_itmf DOUBLE PRECISION" in ddl
    assert "geom_centroide extensions.geometry(Point, 4326)" in ddl
    assert len(MAPA_DF_A_SQL) == 32
    print(f"  [DDL SQL] OK ({len(ddl):,} chars, {len(MAPA_DF_A_SQL)} columnas métricas)")
    ddl_v_dual = obtener_ddl_vista_gis_sql("extensions.", incluir_cuencas=True, cuencas_geom_col="geom")
    assert "CREATE OR REPLACE VIEW public.vw_matriz_maestra_fractal_geom" in ddl_v_dual
    assert "cuencas_nss3 AS" in ddl_v_dual and "public.cuencas" in ddl_v_dual and "public.territorio_unidades" in ddl_v_dual
    assert "LATERAL" not in ddl_v_dual and "ROW_NUMBER()" not in ddl_v_dual
    ddl_v_tu = obtener_ddl_vista_gis_sql("extensions.", incluir_cuencas=False)
    assert "LATERAL" not in ddl_v_tu and "ROW_NUMBER()" not in ddl_v_tu and "public.territorio_unidades" in ddl_v_tu
    ddl_v = ddl_v_dual
    print(f"  [DDL Vista GIS] OK ({len(ddl_v):,} chars)")
    print("Autodiagnóstico Fase 6C completado con éxito.")