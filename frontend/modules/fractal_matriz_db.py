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


def _es_error_conexion_transitorio(exc: Exception) -> bool:
    """Detecta caídas transitorias de socket/SSL en Supabase PgBouncer/PostgreSQL."""
    msg = str(exc).lower()
    return any(
        tok in msg
        for tok in (
            "ssl connection has been closed",
            "server closed the connection",
            "connection already closed",
            "terminating connection",
            "eof detected",
            "broken pipe",
            "connection reset by peer",
            "bad record mac",
            "decryption failed",
            "ssl syscall error",
        )
    )


def cargar_atributos_tabla_postgis(
    tabla: str,
    attr_cols: List[str],
    col_filtro: Optional[str] = None,
    valor_filtro: Optional[str] = None,
    limit: int = 5000,
) -> Tuple[pd.DataFrame, Optional[str]]:
    """
    Carga ÚNICAMENTE las columnas de atributos (sin geometrías) de una tabla en `public`
    con reintento automático ante cierre SSL. Ideal para poblar selectores y barras de
    progreso en <150 ms antes de descargar las geometrías del lote activo.
    """
    cols_safe = [c for c in attr_cols if c.replace("_", "").isalnum()][:24]
    if not cols_safe:
        return pd.DataFrame(), "No hay columnas de atributos válidas."
    if not tabla or not tabla.replace("_", "").isalnum():
        return pd.DataFrame(), "Nombre de tabla no válido."

    from sqlalchemy import text
    from modules.db_manager import get_engine

    sel_cols = ", ".join(f'"{c}"' for c in cols_safe)
    where_sql = "WHERE TRUE"
    params: Dict[str, Any] = {"lim": int(limit)}
    if col_filtro and valor_filtro and valor_filtro != "(Todas)" and col_filtro in cols_safe:
        where_sql += f' AND CAST("{col_filtro}" AS TEXT) = :fval'
        params["fval"] = str(valor_filtro)

    q = text(f'SELECT {sel_cols} FROM public."{tabla}" {where_sql} LIMIT :lim')

    last_err: Optional[Exception] = None
    for intento in range(2):
        try:
            engine = get_engine()
            with engine.begin() as conn:
                conn.execute(text("SET LOCAL statement_timeout = '20s'"))
                rows = conn.execute(q, params).fetchall()
            if not rows:
                return pd.DataFrame(columns=cols_safe), None
            return pd.DataFrame(rows, columns=cols_safe), None
        except Exception as exc:
            last_err = exc
            if intento == 0 and _es_error_conexion_transitorio(exc):
                try:
                    get_engine().dispose()
                except Exception:
                    pass
                continue
            break
    return pd.DataFrame(), str(last_err)


def cargar_geometrias_lote_postgis(
    tabla: str,
    geom_col: str,
    attr_cols: List[str],
    col_clave_sql: str,
    valores_clave: List[str],
    col_filtro: Optional[str] = None,
    valor_filtro: Optional[str] = None,
    simplify_tol: float = 0.0,
) -> Tuple[gpd.GeoDataFrame, Optional[str]]:
    """
    Carga únicamente las geometrías EPSG:4326 correspondientes al subconjunto `valores_clave`
    (p. ej. las 10–40 cuencas del lote activo), evitando transferir toda la tabla por SSL.
    Incluye reintento automático con `engine.dispose()` ante caídas SSL.
    """
    if not valores_clave:
        return gpd.GeoDataFrame(), None
    cols_safe = [c for c in attr_cols if c.replace("_", "").isalnum()][:18]
    if not geom_col or not geom_col.replace("_", "").isalnum():
        return gpd.GeoDataFrame(), "Columna de geometría no válida."
    if not col_clave_sql or not col_clave_sql.replace("_", "").isalnum():
        return gpd.GeoDataFrame(), "Columna clave de filtrado no válida."

    from sqlalchemy import bindparam, text
    from modules.db_manager import get_engine

    vals_clean = sorted({str(v).strip() for v in valores_clave if str(v).strip()})
    if not vals_clean:
        return gpd.GeoDataFrame(), None

    last_err: Optional[Exception] = None
    for intento in range(2):
        try:
            engine = get_engine()
            with engine.begin() as conn:
                conn.execute(text("SET LOCAL statement_timeout = '40s'"))
                p = _detectar_prefijo_st(conn)
                g_id = f'"{geom_col}"'
                geom_4326 = (
                    f"CASE WHEN {p}ST_SRID({g_id}) IN (0, 4326) "
                    f"THEN {p}ST_SetSRID({g_id}, 4326) "
                    f"ELSE {p}ST_Transform({g_id}, 4326) END"
                )
                if float(simplify_tol) > 0.0:
                    geom_expr = f"{p}ST_AsGeoJSON({p}ST_SimplifyPreserveTopology({geom_4326}, :stol), 6)"
                else:
                    geom_expr = f"{p}ST_AsGeoJSON({geom_4326}, 6)"

                sel_cols = ", ".join(f'"{c}"' for c in cols_safe)
                sel_expr = f"{sel_cols}, {geom_expr} AS __geom_json" if sel_cols else f"{geom_expr} AS __geom_json"

                where_parts = [f"{g_id} IS NOT NULL", f'TRIM(CAST("{col_clave_sql}" AS TEXT)) IN :vals']
                params: Dict[str, Any] = {"vals": vals_clean}
                if float(simplify_tol) > 0.0:
                    params["stol"] = float(simplify_tol)
                if col_filtro and valor_filtro and valor_filtro != "(Todas)" and col_filtro in cols_safe:
                    where_parts.append(f'CAST("{col_filtro}" AS TEXT) = :fval')
                    params["fval"] = str(valor_filtro)

                q = text(
                    f'SELECT {sel_expr} FROM public."{tabla}" WHERE ' + " AND ".join(where_parts)
                ).bindparams(bindparam("vals", expanding=True))
                rows = conn.execute(q, params).fetchall()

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
                return gpd.GeoDataFrame(), None
            return gpd.GeoDataFrame(recs, geometry=geoms, crs="EPSG:4326"), None
        except Exception as exc:
            last_err = exc
            if intento == 0 and _es_error_conexion_transitorio(exc):
                try:
                    get_engine().dispose()
                except Exception:
                    pass
                continue
            break
    return gpd.GeoDataFrame(), str(last_err)


def cargar_tabla_postgis_como_gdf(
    tabla: str,
    geom_col: str,
    attr_cols: List[str],
    col_filtro: Optional[str] = None,
    valor_filtro: Optional[str] = None,
    limit: int = 3500,
    chunk_size: int = 350,
    simplify_tol: float = 0.00008,
) -> Tuple[gpd.GeoDataFrame, Optional[str]]:
    """
    Carga una tabla PostGIS de `public` en EPSG:4326 con:
      - Paginación segura por bloques (`chunk_size=350`) para evitar saturar el socket SSL de Supabase.
      - Precisión GeoJSON de 6 decimales (~11 cm) y simplificación topológica imperceptible
        (`0.00008° ≈ 9 m` para evitar payloads de >50 MB sobre SSL).
      - Reintento automático (`engine.dispose()`) ante caídas transitorias SSL/PgBouncer.
    """
    try:
        from sqlalchemy import text
        from modules.db_manager import get_engine

        cols_safe = [c for c in attr_cols if c.replace("_", "").isalnum()][:18]
        if not geom_col or not geom_col.replace("_", "").isalnum():
            return gpd.GeoDataFrame(), "Columna de geometría no válida."
        if not tabla or not tabla.replace("_", "").isalnum():
            return gpd.GeoDataFrame(), "Nombre de tabla no válido."

        recs: List[Dict[str, Any]] = []
        geoms: List[Any] = []
        lim_tot = max(1, int(limit))
        step = max(50, min(int(chunk_size), lim_tot))
        offset = 0

        # Determinar columna de orden determinista para paginación consistente
        order_col = next(
            (c for c in cols_safe if c.lower() in ("objectid_1", "objectid", "fid", "gid", "id", "nss3")),
            cols_safe[0] if cols_safe else None,
        )
        order_sql = f'ORDER BY "{order_col}"' if order_col else ""

        while offset < lim_tot:
            take = min(step, lim_tot - offset)
            rows_chunk = None
            last_err: Optional[Exception] = None

            for intento in range(2):
                try:
                    engine = get_engine()
                    with engine.begin() as conn:
                        conn.execute(text("SET LOCAL statement_timeout = '35s'"))
                        p = _detectar_prefijo_st(conn)
                        g_id = f'"{geom_col}"'
                        geom_4326 = (
                            f"CASE WHEN {p}ST_SRID({g_id}) IN (0, 4326) "
                            f"THEN {p}ST_SetSRID({g_id}, 4326) "
                            f"ELSE {p}ST_Transform({g_id}, 4326) END"
                        )
                        if float(simplify_tol) > 0.0:
                            geom_expr = f"{p}ST_AsGeoJSON({p}ST_SimplifyPreserveTopology({geom_4326}, :stol), 6)"
                        else:
                            geom_expr = f"{p}ST_AsGeoJSON({geom_4326}, 6)"

                        sel_cols = ", ".join(f'"{c}"' for c in cols_safe)
                        sel_expr = f"{sel_cols}, {geom_expr} AS __geom_json" if sel_cols else f"{geom_expr} AS __geom_json"

                        where_sql = f"WHERE {g_id} IS NOT NULL"
                        params: Dict[str, Any] = {"lim": take, "off": offset}
                        if float(simplify_tol) > 0.0:
                            params["stol"] = float(simplify_tol)
                        if col_filtro and valor_filtro and valor_filtro != "(Todas)" and col_filtro in cols_safe:
                            where_sql += f' AND CAST("{col_filtro}" AS TEXT) = :fval'
                            params["fval"] = str(valor_filtro)

                        q = text(
                            f'SELECT {sel_expr} FROM public."{tabla}" {where_sql} {order_sql} LIMIT :lim OFFSET :off'
                        )
                        rows_chunk = conn.execute(q, params).fetchall()
                    break
                except Exception as exc:
                    last_err = exc
                    if intento == 0 and _es_error_conexion_transitorio(exc):
                        try:
                            get_engine().dispose()
                        except Exception:
                            pass
                        continue
                    raise

            if rows_chunk is None:
                return gpd.GeoDataFrame(), str(last_err)
            if not rows_chunk:
                break

            for r in rows_chunk:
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

            if len(rows_chunk) < take:
                break
            offset += take

        if not geoms:
            return gpd.GeoDataFrame(), None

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


# ==============================================================================
# 4. AUDITORÍA DE COMPLETITUD DEL SELECTOR (¿QUÉ UNIDADES FALTAN POR CARGAR?)
# ==============================================================================
def obtener_sql_auditoria_completitud() -> str:
    """
    Devuelve una consulta SQL lista para ejecutar en Supabase SQL Editor que compara
    todos los niveles de `public.territorio_unidades` contra `public.matriz_maestra_fractal`
    y muestra exactamente cuántas unidades faltan en cada nivel.
    """
    return f"""-- Auditoría de completitud: Selector Aleph (`territorio_unidades`) vs `matriz_maestra_fractal`
WITH cat_tu AS (
    SELECT
        t.nivel,
        t.codigo,
        t.nombre,
        t.padre,
        t.area_km2,
        CASE
            WHEN TRIM(COALESCE(t.nombre, '')) <> ''
             AND TRIM(COALESCE(t.codigo, '')) <> ''
             AND UPPER(TRIM(t.nombre)) <> UPPER(TRIM(t.codigo))
             AND POSITION(TRIM(t.codigo) IN TRIM(t.nombre)) = 0
                THEN TRIM(t.nombre) || ' (' || TRIM(t.codigo) || ')'
            ELSE COALESCE(NULLIF(TRIM(t.nombre), ''), NULLIF(TRIM(t.codigo), ''), 'Sin nombre')
        END AS etiqueta
    FROM public.territorio_unidades t
    WHERE t.geom_web IS NOT NULL
),
mat AS (
    SELECT
        LOWER(TRIM(nivel_analisis)) AS niv_low,
        LOWER(TRIM(unidad_analisis)) AS u_low,
        LOWER(
            COALESCE(
                NULLIF(TRIM((REGEXP_MATCH(unidad_analisis, '\\(([^()]+)\\)\\s*$'))[1]), ''),
                TRIM(unidad_analisis)
            )
        ) AS cod_low
    FROM public.{TABLA_MATRIZ_MAESTRA}
),
eval_tu AS (
    SELECT
        c.nivel,
        c.etiqueta,
        c.codigo,
        c.padre,
        c.area_km2,
        EXISTS (
            SELECT 1
            FROM mat m
            WHERE (
                m.niv_low = LOWER(TRIM(c.nivel))
                OR (LOWER(TRIM(c.nivel)) = 'nss3' AND m.niv_low = 'cuenca_nss3_unica')
                OR (LOWER(TRIM(c.nivel)) = 'nss2' AND m.niv_low = 'cuenca_nss2_unica')
                OR (LOWER(TRIM(c.nivel)) = 'nss1' AND m.niv_low = 'cuenca_nss1_unica')
                OR (LOWER(TRIM(c.nivel)) = 'szh' AND m.niv_low = 'nom_szh')
                OR (LOWER(TRIM(c.nivel)) = 'zh' AND m.niv_low = 'nomzh')
                OR (LOWER(TRIM(c.nivel)) = 'ah' AND m.niv_low = 'nomah')
            )
            AND (
                m.u_low = LOWER(c.etiqueta)
                OR m.u_low = LOWER(TRIM(c.nombre))
                OR m.u_low = LOWER(TRIM(c.codigo))
                OR (TRIM(COALESCE(c.codigo, '')) <> '' AND m.cod_low = LOWER(TRIM(c.codigo)))
            )
        ) AS esta_cargada
    FROM cat_tu c
)
SELECT
    nivel,
    COUNT(*) AS total_selector,
    COUNT(*) FILTER (WHERE esta_cargada) AS cargadas_matriz,
    COUNT(*) FILTER (WHERE NOT esta_cargada) AS faltantes,
    ROUND(100.0 * COUNT(*) FILTER (WHERE esta_cargada) / NULLIF(COUNT(*), 0), 1) AS avance_pct
FROM eval_tu
GROUP BY nivel
ORDER BY faltantes DESC, nivel;
"""


_ALIAS_NIVEL_TU: Dict[str, Tuple[str, ...]] = {
    "nss3": ("nss3", "cuenca_nss3_unica"),
    "nss2": ("nss2", "cuenca_nss2_unica"),
    "nss1": ("nss1", "cuenca_nss1_unica"),
    "szh": ("szh", "nom_szh"),
    "zh": ("zh", "nomzh"),
    "ah": ("ah", "nomah"),
}


def _cargar_indice_matriz_por_nivel(conn: Any) -> Dict[str, Tuple[Set[str], Set[str]]]:
    """
    Lee en una sola pasada ligera `(nivel_analisis, unidad_analisis)` de `public.matriz_maestra_fractal`
    y construye un diccionario `niv_low -> (set_u_low, set_cod_low)` para cruce en memoria O(1).
    """
    import re
    from sqlalchemy import text

    ex = conn.execute(
        text("SELECT to_regclass(:t) IS NOT NULL"),
        {"t": f"public.{TABLA_MATRIZ_MAESTRA}"},
    ).scalar()
    if not ex:
        return {}

    rows = conn.execute(
        text(f"SELECT nivel_analisis, unidad_analisis FROM public.{TABLA_MATRIZ_MAESTRA}")
    ).fetchall()

    pat_par = re.compile(r"\(([^()]+)\)\s*$")
    idx: Dict[str, Tuple[Set[str], Set[str]]] = {}
    for niv, uni in rows:
        nl = str(niv or "").strip().lower()
        ul = str(uni or "").strip().lower()
        if not nl or not ul:
            continue
        m = pat_par.search(ul)
        cl = m.group(1).strip().lower() if m else ul
        if nl not in idx:
            idx[nl] = (set(), set())
        idx[nl][0].add(ul)
        idx[nl][1].add(cl)
    return idx


def _unidad_esta_en_matriz(
    idx_mat: Dict[str, Tuple[Set[str], Set[str]]],
    niveles_equiv: Iterable[str],
    etiqueta: str,
    nombre: str = "",
    codigo: str = "",
) -> bool:
    etq_l = str(etiqueta or "").strip().lower()
    nom_l = str(nombre or "").strip().lower()
    cod_l = str(codigo or "").strip().lower()
    for nv in niveles_equiv:
        par = idx_mat.get(str(nv).strip().lower())
        if not par:
            continue
        u_set, c_set = par
        if etq_l and etq_l in u_set:
            return True
        if nom_l and nom_l in u_set:
            return True
        if cod_l and (cod_l in u_set or cod_l in c_set):
            return True
    return False


def auditar_completitud_selector_supabase() -> Tuple[pd.DataFrame, Optional[str]]:
    """
    Compara TODOS los niveles disponibles en el selector (`public.territorio_unidades` y
    `public.cuencas`) contra `public.matriz_maestra_fractal` y devuelve un tablero consolidado
    con Total, Cargadas, Faltantes, Avance (%) y Estado.
    """
    try:
        from sqlalchemy import text
        from modules.db_manager import get_engine

        engine = get_engine()
        filas: List[Dict[str, Any]] = []

        with engine.begin() as conn:
            conn.execute(text("SET LOCAL statement_timeout = '25s'"))
            idx_mat = _cargar_indice_matriz_por_nivel(conn)

            # 1. Todos los niveles de `public.territorio_unidades`
            tu_ok = bool(conn.execute(text("SELECT to_regclass('public.territorio_unidades') IS NOT NULL")).scalar())
            if tu_ok:
                rows_tu = conn.execute(
                    text(
                        "SELECT nivel, codigo, nombre "
                        "FROM public.territorio_unidades "
                        "WHERE geom_web IS NOT NULL"
                    )
                ).fetchall()
                por_niv: Dict[str, List[Tuple[str, str, str]]] = {}
                for niv, cod, nom in rows_tu:
                    nv = str(niv or "").strip()
                    cd = str(cod or "").strip()
                    nm = str(nom or "").strip()
                    if nm and cd and nm.upper() != cd.upper() and cd not in nm:
                        etq = f"{nm} ({cd})"
                    else:
                        etq = nm or cd or "Sin nombre"
                    por_niv.setdefault(nv, []).append((etq, nm, cd))

                for nv, items in sorted(por_niv.items()):
                    niv_eq = _ALIAS_NIVEL_TU.get(nv.lower(), (nv.lower(),))
                    tot = len(items)
                    ok_cnt = sum(
                        1 for etq, nm, cd in items
                        if _unidad_esta_en_matriz(idx_mat, niv_eq, etq, nm, cd)
                    )
                    falt = max(0, tot - ok_cnt)
                    pct = round(100.0 * ok_cnt / float(max(1, tot)), 1)
                    est = "✅ Completo" if falt == 0 else ("⚪ Sin cargar" if ok_cnt == 0 else "🟡 Parcial")
                    filas.append({
                        "Origen": "public.territorio_unidades",
                        "Nivel": nv,
                        "Total_Catalogo": tot,
                        "Cargadas_Matriz": ok_cnt,
                        "Faltantes": falt,
                        "Avance_pct": pct,
                        "Estado": est,
                    })

            # 2. Niveles hidrográficos canónicos de `public.cuencas`
            info_c = _detectar_info_cuencas_en_conn(conn)
            if info_c["existe"]:
                cols_c = info_c["cols"]
                gcol = info_c["geom_col"]
                defs_cuencas = [
                    ("cuenca_nss3_unica", "nom_nss3", "nss3", ("cuenca_nss3_unica", "nss3")),
                    ("cuenca_nss2_unica", "nom_nss2", "nss2", ("cuenca_nss2_unica", "nss2")),
                    ("cuenca_nss1_unica", "nom_nss1", "nss1", ("cuenca_nss1_unica", "nss1")),
                    ("nom_szh", "nom_szh", None, ("nom_szh", "szh")),
                    ("nomzh", "nomzh", None, ("nomzh", "zh")),
                    ("nomah", "nomah", None, ("nomah", "ah")),
                ]
                for niv_lbl, c_nom, c_cod, niv_eq in defs_cuencas:
                    if c_nom not in cols_c:
                        continue
                    if c_cod and c_cod in cols_c:
                        rows_c = conn.execute(
                            text(
                                f'SELECT DISTINCT TRIM(COALESCE("{c_nom}"::text, \'\')), '
                                f'TRIM(COALESCE("{c_cod}"::text, \'\')) '
                                f'FROM public.cuencas WHERE "{gcol}" IS NOT NULL '
                                f'AND TRIM(COALESCE("{c_cod}"::text, \'\')) <> \'\''
                            )
                        ).fetchall()
                        # Agrupar por código único (misma clave que `_enriquecer_claves_unicas_cuencas`)
                        unicos_c: Dict[str, Tuple[str, str, str]] = {}
                        for nm, cd in rows_c:
                            if not cd:
                                continue
                            etq = f"{nm} ({cd})" if (nm and cd not in nm) else (nm or cd)
                            if cd not in unicos_c:
                                unicos_c[cd] = (etq, nm, cd)
                        items_c = list(unicos_c.values())
                    else:
                        rows_c = conn.execute(
                            text(
                                f'SELECT DISTINCT TRIM(COALESCE("{c_nom}"::text, \'\')) '
                                f'FROM public.cuencas WHERE "{gcol}" IS NOT NULL '
                                f'AND TRIM(COALESCE("{c_nom}"::text, \'\')) <> \'\''
                            )
                        ).fetchall()
                        items_c = [(str(r[0]), str(r[0]), "") for r in rows_c if r[0]]

                    tot = len(items_c)
                    if tot == 0:
                        continue
                    ok_cnt = sum(
                        1 for etq, nm, cd in items_c
                        if _unidad_esta_en_matriz(idx_mat, niv_eq, etq, nm, cd)
                    )
                    falt = max(0, tot - ok_cnt)
                    pct = round(100.0 * ok_cnt / float(max(1, tot)), 1)
                    est = "✅ Completo" if falt == 0 else ("⚪ Sin cargar" if ok_cnt == 0 else "🟡 Parcial")
                    filas.append({
                        "Origen": "public.cuencas",
                        "Nivel": niv_lbl,
                        "Total_Catalogo": tot,
                        "Cargadas_Matriz": ok_cnt,
                        "Faltantes": falt,
                        "Avance_pct": pct,
                        "Estado": est,
                    })

        if not filas:
            return pd.DataFrame(), None

        df_out = pd.DataFrame(filas).sort_values(
            by=["Faltantes", "Origen", "Nivel"],
            ascending=[False, True, True],
        ).reset_index(drop=True)
        return df_out, None
    except Exception as exc:
        return pd.DataFrame(), str(exc)


def listar_unidades_faltantes_selector_supabase(
    origen: str,
    nivel: str,
    limit: int = 2000,
) -> Tuple[pd.DataFrame, Optional[str]]:
    """
    Devuelve la lista exacta de unidades que aún faltan por cargar en `public.matriz_maestra_fractal`
    para el `(origen, nivel)` seleccionado (`public.territorio_unidades` o `public.cuencas`).
    """
    try:
        from sqlalchemy import text
        from modules.db_manager import get_engine

        engine = get_engine()
        faltantes: List[Dict[str, Any]] = []

        with engine.begin() as conn:
            conn.execute(text("SET LOCAL statement_timeout = '25s'"))
            idx_mat = _cargar_indice_matriz_por_nivel(conn)

            if origen == "public.territorio_unidades":
                niv_eq = _ALIAS_NIVEL_TU.get(nivel.lower(), (nivel.lower(),))
                rows = conn.execute(
                    text(
                        "SELECT codigo, nombre, padre, area_km2 "
                        "FROM public.territorio_unidades "
                        "WHERE nivel = :niv AND geom_web IS NOT NULL "
                        "ORDER BY nombre, codigo"
                    ),
                    {"niv": str(nivel)},
                ).fetchall()
                for cod, nom, pad, area in rows:
                    cd = str(cod or "").strip()
                    nm = str(nom or "").strip()
                    etq = f"{nm} ({cd})" if (nm and cd and nm.upper() != cd.upper() and cd not in nm) else (nm or cd or "Sin nombre")
                    if not _unidad_esta_en_matriz(idx_mat, niv_eq, etq, nm, cd):
                        faltantes.append({
                            "Unidad_Faltante": etq,
                            "Codigo": cd,
                            "Padre": str(pad or ""),
                            "Area_km2": round(float(area), 2) if area is not None else None,
                        })
                        if len(faltantes) >= int(limit):
                            break

            elif origen == "public.cuencas":
                info_c = _detectar_info_cuencas_en_conn(conn)
                if not info_c["existe"]:
                    return pd.DataFrame(), "No se encontró `public.cuencas`."
                cols_c = info_c["cols"]
                gcol = info_c["geom_col"]
                mapa_c = {
                    "cuenca_nss3_unica": ("nom_nss3", "nss3", "nom_szh", ("cuenca_nss3_unica", "nss3")),
                    "cuenca_nss2_unica": ("nom_nss2", "nss2", "nom_szh", ("cuenca_nss2_unica", "nss2")),
                    "cuenca_nss1_unica": ("nom_nss1", "nss1", "nom_szh", ("cuenca_nss1_unica", "nss1")),
                    "nom_szh": ("nom_szh", None, "nomzh", ("nom_szh", "szh")),
                    "nomzh": ("nomzh", None, "nomah", ("nomzh", "zh")),
                    "nomah": ("nomah", None, None, ("nomah", "ah")),
                }
                spec_c = mapa_c.get(nivel)
                if not spec_c or spec_c[0] not in cols_c:
                    return pd.DataFrame(), f"Nivel `{nivel}` no disponible en `public.cuencas`."
                c_nom, c_cod, c_pad, niv_eq = spec_c
                pad_sel = f'MAX(TRIM(COALESCE("{c_pad}"::text, \'\')))' if (c_pad and c_pad in cols_c) else "''::text"

                if c_cod and c_cod in cols_c:
                    rows = conn.execute(
                        text(
                            f'SELECT TRIM(COALESCE("{c_cod}"::text, \'\')) AS cd, '
                            f'MAX(TRIM(COALESCE("{c_nom}"::text, \'\'))) AS nm, '
                            f'{pad_sel} AS pad '
                            f'FROM public.cuencas WHERE "{gcol}" IS NOT NULL '
                            f'AND TRIM(COALESCE("{c_cod}"::text, \'\')) <> \'\' '
                            f'GROUP BY TRIM(COALESCE("{c_cod}"::text, \'\')) '
                            f'ORDER BY nm, cd'
                        )
                    ).fetchall()
                    for cd, nm, pad in rows:
                        etq = f"{nm} ({cd})" if (nm and cd not in nm) else (nm or cd)
                        if not _unidad_esta_en_matriz(idx_mat, niv_eq, etq, nm, cd):
                            faltantes.append({
                                "Unidad_Faltante": etq,
                                "Codigo": cd,
                                "Padre": str(pad or ""),
                                "Area_km2": None,
                            })
                            if len(faltantes) >= int(limit):
                                break
                else:
                    rows = conn.execute(
                        text(
                            f'SELECT TRIM(COALESCE("{c_nom}"::text, \'\')) AS nm, '
                            f'{pad_sel} AS pad '
                            f'FROM public.cuencas WHERE "{gcol}" IS NOT NULL '
                            f'AND TRIM(COALESCE("{c_nom}"::text, \'\')) <> \'\' '
                            f'GROUP BY TRIM(COALESCE("{c_nom}"::text, \'\')) '
                            f'ORDER BY nm'
                        )
                    ).fetchall()
                    for nm, pad in rows:
                        if not _unidad_esta_en_matriz(idx_mat, niv_eq, nm, nm, ""):
                            faltantes.append({
                                "Unidad_Faltante": nm,
                                "Codigo": "",
                                "Padre": str(pad or ""),
                                "Area_km2": None,
                            })
                            if len(faltantes) >= int(limit):
                                break

        return pd.DataFrame(faltantes), None
    except Exception as exc:
        return pd.DataFrame(), str(exc)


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
    sql_comp = obtener_sql_auditoria_completitud()
    assert "FROM public.territorio_unidades t" in sql_comp and "esta_cargada" in sql_comp
    idx_test = {"depto": ({"antioquia (05)"}, {"05"}), "cuenca_nss3_unica": ({"q. la presidenta (2701-01-08-00)"}, {"2701-01-08-00"})}
    assert _unidad_esta_en_matriz(idx_test, ("depto",), "Antioquia (05)", "Antioquia", "05") is True
    assert _unidad_esta_en_matriz(idx_test, _ALIAS_NIVEL_TU["nss3"], "Q. La Presidenta (2701-01-08-00)", "Q. La Presidenta", "2701-01-08-00") is True
    assert _unidad_esta_en_matriz(idx_test, ("mpio",), "Guarne (05318)", "Guarne", "05318") is False
    print(f"  [Auditoría Completitud] OK (SQL={len(sql_comp):,} chars, matcher unit tests OK)")
    print("Autodiagnóstico Fase 6C completado con éxito.")