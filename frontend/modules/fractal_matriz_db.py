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


def asegurar_tabla_matriz_maestra() -> Tuple[bool, str]:
    """Crea o verifica de forma idempotente `public.matriz_maestra_fractal` en Supabase."""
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
        return True, f"Tabla `public.{TABLA_MATRIZ_MAESTRA}` lista en Supabase PostGIS (esquema PostGIS: `{pgis_sch}`)."
    except Exception as exc:
        return False, f"No se pudo crear/verificar `public.{TABLA_MATRIZ_MAESTRA}`: {exc}"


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
    print("Autodiagnóstico Fase 6C completado con éxito.")