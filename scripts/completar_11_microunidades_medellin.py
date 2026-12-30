#!/usr/bin/env python3
# scripts/completar_11_microunidades_medellin.py
"""
Completa al 100% las 11 micro-unidades de Medellín (`barrio_med` y `vereda_med`)
con `d2d_fractal IS NULL` en `public.matriz_maestra_fractal`.

Diseño v2:
  - Consulta las geometrías directamente en `public.territorio_unidades` (detectando
    automáticamente columna geométrica, SRID y columnas de código/nombre) en una
    consulta ligera acotada únicamente a los 11 polígonos faltantes.
  - Descarga 1 sola vez el cuadrante SRTM Skadi 30m (`N06W076.hgt.gz`) vía
    `recuperar_20_cuencas_bordes_gee.obtener_dem_para_cuenca()` y lo cachea en SSD
    (0 permisos GEE IAM, 0 cortes `/vsicurl/`).
  - Escala progresivamente `max_dim` (384 -> 512 -> 768 px) manteniendo primero el
    umbral estándar D8 = 94.5%, y solo flexibiliza el percentil (92 -> 90 -> 85 -> 80)
    si una micro-unidad (< 0.10 km²) requiere más píxeles de drenaje.
  - Preserva exactamente `catalogo_origen = 'public.territorio_unidades'` en el UPSERT.

Uso desde la raíz del repo:
  PYTHONPATH=frontend python3 scripts/completar_11_microunidades_medellin.py --dry-run
  PYTHONPATH=frontend python3 scripts/completar_11_microunidades_medellin.py
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import time
import unicodedata
from typing import Any, Dict, List, Optional, Tuple

import geopandas as gpd
import pandas as pd

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FRONTEND_DIR = os.path.join(ROOT_DIR, "frontend")
SCRIPTS_DIR = os.path.join(ROOT_DIR, "scripts")
for p in (FRONTEND_DIR, SCRIPTS_DIR):
    if p not in sys.path:
        sys.path.insert(0, p)


def _norm_txt(val: Any) -> str:
    s = str(val or "").strip().lower()
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("utf-8")
    return re.sub(r"\s+", " ", s).strip()


def _extraer_codigo_y_nombre(unidad: str) -> Tuple[str, str]:
    s = str(unidad or "").strip()
    m = re.search(r"\(([^()]+)\)\s*$", s)
    cod = m.group(1).strip() if m else ""
    base = re.sub(r"\s*\([^()]+\)\s*$", "", s).strip()
    return cod, base


def _cargar_territorio_unidades_medellin(engine: Any) -> gpd.GeoDataFrame:
    """
    Lee únicamente las filas de barrios/veredas de Medellín desde `public.territorio_unidades`
    (tablas pequeñas, < 400 polígonos) detectando columnas reales dinámicamente.
    """
    from sqlalchemy import text

    with engine.begin() as conn:
        cols_info = conn.execute(text(
            "SELECT column_name, data_type, udt_name "
            "FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = 'territorio_unidades' "
            "ORDER BY ordinal_position"
        )).fetchall()
        gcol = None
        attrs: List[str] = []
        for cname, dt, udt in cols_info:
            cn = str(cname)
            if str(udt).lower() == "geometry" or str(dt).lower() == "user-defined":
                if gcol is None or cn.lower() in ("geom", "geometry"):
                    gcol = cn
            else:
                attrs.append(cn)
        if not gcol:
            raise RuntimeError("No se encontró columna geométrica en `public.territorio_unidades`.")

        pref = ""
        for sch in ("public", "extensions"):
            if conn.execute(text(
                "SELECT 1 FROM pg_proc p JOIN pg_namespace n ON p.pronamespace = n.oid "
                "WHERE n.nspname = :s AND p.proname = 'st_srid' LIMIT 1"
            ), {"s": sch}).scalar():
                pref = f"{sch}."
                break

        g_id = f'"{gcol}"'
        g_4326 = (
            f"CASE WHEN {pref}ST_SRID({g_id}) IN (0, 4326) "
            f"THEN {pref}ST_SetSRID({g_id}, 4326) "
            f"ELSE {pref}ST_Transform({g_id}, 4326) END"
        )
        sel_attrs = ", ".join(f'"{c}"' for c in attrs if c.lower() != "geometry")
        sel_all = f'{sel_attrs}, {g_4326} AS "geometry"' if sel_attrs else f'{g_4326} AS "geometry"'

        # Filtrar por nivel si existe columna de nivel/tipo para evitar bajar todo el departamento
        col_niv = next(
            (c for c in attrs if c.lower() in ("nivel", "nivel_analisis", "tipo", "escala", "capa", "categoria")),
            None,
        )
        if col_niv:
            q = text(
                f'SELECT {sel_all} FROM public.territorio_unidades '
                f'WHERE {g_id} IS NOT NULL AND ('
                f'LOWER(CAST("{col_niv}" AS TEXT)) LIKE \'%barrio%\' '
                f'OR LOWER(CAST("{col_niv}" AS TEXT)) LIKE \'%vereda%\' '
                f'OR LOWER(CAST("{col_niv}" AS TEXT)) LIKE \'%med%\')'
            )
            gdf = gpd.read_postgis(q, conn, geom_col="geometry")
            if gdf is not None and not gdf.empty:
                return gdf.set_crs(epsg=4326, allow_override=True)

        # Fallback: leer tabla completa si no hubo filtro por columna nivel
        q_all = text(f'SELECT {sel_all} FROM public.territorio_unidades WHERE {g_id} IS NOT NULL')
        gdf_all = gpd.read_postgis(q_all, conn, geom_col="geometry")
        return gdf_all.set_crs(epsg=4326, allow_override=True)


def _buscar_poligono_en_gdf(
    gdf: gpd.GeoDataFrame,
    unidad: str,
    nivel_sql: str,
) -> Optional[Any]:
    if gdf is None or gdf.empty:
        return None
    cod, base_nom = _extraer_codigo_y_nombre(unidad)
    u_norm = _norm_txt(unidad)
    cod_norm = _norm_txt(cod)
    base_norm = _norm_txt(base_nom)

    cols_txt = [c for c in gdf.columns if c.lower() != "geometry"]
    # Filtrar por nivel si existe una columna que coincida exactamente con nivel_sql
    sub_gdf = gdf
    for c in cols_txt:
        if any(k in c.lower() for k in ("nivel", "tipo", "escala", "capa")):
            m_niv = gdf[gdf[c].astype(str).str.strip().str.lower() == nivel_sql.lower()]
            if not m_niv.empty:
                sub_gdf = m_niv
                break

    def _union_geom(df_m: gpd.GeoDataFrame) -> Any:
        return df_m.geometry.union_all() if hasattr(df_m.geometry, "union_all") else df_m.geometry.unary_union

    # 1) Coincidencia exacta con unidad completa (ej. "El Corazon (1313)")
    for c in cols_txt:
        s = sub_gdf[c].map(_norm_txt)
        m = sub_gdf[s == u_norm]
        if not m.empty:
            return _union_geom(m)

    # 2) Coincidencia exacta por código entre paréntesis (ej. "1313", "inst_6", "7006")
    if cod_norm:
        for c in cols_txt:
            if any(k in c.lower() for k in ("cod", "id", "clave", "unidad", "nom")):
                s = sub_gdf[c].map(_norm_txt)
                m = sub_gdf[s == cod_norm]
                if not m.empty:
                    return _union_geom(m)
                m2 = sub_gdf[s.str.contains(re.escape(f"({cod_norm})"), na=False)]
                if not m2.empty:
                    return _union_geom(m2)

    # 3) Coincidencia por nombre base (sin paréntesis)
    if base_norm:
        for c in cols_txt:
            if any(k in c.lower() for k in ("nom", "unidad", "barrio", "vereda", "desc")):
                s = sub_gdf[c].map(_norm_txt)
                m = sub_gdf[s == base_norm]
                if not m.empty:
                    return _union_geom(m)
                m2 = sub_gdf[s.str.contains(re.escape(base_norm), na=False)]
                if not m2.empty:
                    return _union_geom(m2)

    return None


def main() -> int:
    parser = argparse.ArgumentParser(description="Completa las micro-unidades de Medellín sin d2d_fractal.")
    parser.add_argument("--dry-run", action="store_true", help="Verifica geometrías y lista pendientes sin escribir en Supabase.")
    parser.add_argument("--fuente", choices=["auto", "skadi", "terrarium"], default="auto")
    args = parser.parse_args()

    from sqlalchemy import text
    from modules.db_manager import get_engine
    from modules.fractal_hydro_risk import evaluar_unidad_para_matriz_maestra
    from modules.fractal_matriz_db import guardar_lote_matriz_maestra_supabase
    from recuperar_20_cuencas_bordes_gee import obtener_dem_para_cuenca

    engine = get_engine()
    with engine.begin() as conn:
        df_null = pd.read_sql(
            text(
                "SELECT nivel_analisis, unidad_analisis, catalogo_origen, area_km2, "
                "relieve_m, longitud_red_km, indice_torrencialidad_itmf "
                "FROM public.matriz_maestra_fractal "
                "WHERE d2d_fractal IS NULL "
                "ORDER BY nivel_analisis, area_km2 DESC NULLS LAST"
            ),
            conn,
        )

    print(f"1) Unidades globales con d2d_fractal IS NULL: {len(df_null)}")
    if df_null.empty:
        print("✅ ¡100.00% de completitud global! No quedan unidades sin d2d_fractal.")
        return 0
    print(df_null.to_string(index=False))

    print("\n2) Cargando polígonos de Medellín desde `public.territorio_unidades`...")
    gdf_tu = _cargar_territorio_unidades_medellin(engine)
    print(f"   → Polígonos cargados: {len(gdf_tu):,} | columnas: {[c for c in gdf_tu.columns if c != 'geometry']}")

    resueltas: List[Dict[str, Any]] = []
    for _, row in df_null.iterrows():
        niv = str(row["nivel_analisis"]).strip()
        unidad = str(row["unidad_analisis"]).strip()
        cat = str(row.get("catalogo_origen") or "public.territorio_unidades").strip()
        geom = _buscar_poligono_en_gdf(gdf_tu, unidad, niv)
        if geom is None or geom.is_empty:
            print(f"  ⚠️ [{niv}] {unidad}: no se encontró geometría en `territorio_unidades`.")
            continue
        resueltas.append({"nivel": niv, "unidad": unidad, "catalogo": cat, "geometry": geom})

    print(f"   → Geometrías emparejadas: {len(resueltas)}/{len(df_null)}")
    if args.dry_run:
        for i, item in enumerate(resueltas, 1):
            b = [round(x, 4) for x in item["geometry"].bounds]
            print(f"  {i:2d}. [{item['nivel']}] {item['unidad']} (cat={item['catalogo']}) bbox={b}")
        return 0

    print("\n3) Recalculando y publicando con escalado progresivo de resolución (384 -> 512 -> 768 px)...")
    n_ok = 0
    t_all = time.time()
    for i, item in enumerate(resueltas, 1):
        t0 = time.time()
        niv = item["nivel"]
        unidad = item["unidad"]
        cat = item["catalogo"]
        cod, _ = _extraer_codigo_y_nombre(unidad)
        slug_c = re.sub(r"[^A-Za-z0-9_-]", "_", f"med_{cod or i}")

        tif_path, msg_dem = obtener_dem_para_cuenca(item["geometry"], slug_c, fuente=args.fuente)
        if not tif_path:
            print(f"  ❌ [{i:2d}/{len(resueltas)}] {unidad} -> fallo DEM: {msg_dem}")
            continue

        gdf_u = gpd.GeoDataFrame([{"unidad_analisis": unidad, "codigo": cod}], geometry=[item["geometry"]], crs="EPSG:4326")
        fila_ok, cfg_ok = None, None
        grid_pruebas = (
            (384, 94.5),
            (512, 94.5),
            (768, 94.5),
            (512, 92.0),
            (512, 90.0),
            (512, 85.0),
            (512, 80.0),
        )
        for dim_try, pct_try in grid_pruebas:
            try:
                fila = evaluar_unidad_para_matriz_maestra(
                    gdf_unidad=gdf_u,
                    nombre_unidad=unidad,
                    path_dem=tif_path,
                    path_cov=None,
                    percentil_drenaje=pct_try,
                    max_dim=dim_try,
                )
                d2d = next((fila.get(k) for k in ("D2D_Fractal", "d2d_fractal") if pd.notna(fila.get(k))), None)
                if d2d is not None:
                    fila_ok, cfg_ok = fila, (dim_try, pct_try)
                    break
            except Exception:
                continue

        if fila_ok is None:
            print(f"  ⚠️ [{i:2d}/{len(resueltas)}] {unidad} -> no convergió D2D hasta (512, 80.0%).")
            continue

        ok_db, msg_db, n_ins = guardar_lote_matriz_maestra_supabase(
            df_lote=pd.DataFrame([fila_ok]),
            nivel_analisis=niv,
            catalogo_origen=cat,
            resolucion_px=cfg_ok[0],
            umbral_d8_pct=cfg_ok[1],
        )
        d2d_v = fila_ok.get("D2D_Fractal") or fila_ok.get("d2d_fractal")
        r2_v = fila_ok.get("R2_Fractal") or fila_ok.get("r2_fractal")
        print(
            f"  ✅ [{i:2d}/{len(resueltas)}] [{niv}] {unidad} | {msg_dem} | "
            f"{cfg_ok} -> D2D={d2d_v}, R2={r2_v} | UPSERT={ok_db} ({time.time()-t0:.1f}s)"
        )
        if ok_db and n_ins >= 1:
            n_ok += 1

    print(f"\n=== RESUMEN ({time.time()-t_all:.1f}s): {n_ok}/{len(df_null)} completadas ===")
    with engine.begin() as conn:
        df_tot = pd.read_sql(text(
            "SELECT COUNT(*) AS total, COUNT(d2d_fractal) AS con_d2d, "
            "COUNT(*) - COUNT(d2d_fractal) AS sin_d2d, "
            "ROUND(100.0 * COUNT(d2d_fractal) / NULLIF(COUNT(*), 0), 2) AS pct_ok "
            "FROM public.matriz_maestra_fractal"
        ), conn)
    print(df_tot.to_string(index=False))
    return 0 if n_ok == len(df_null) else 1


if __name__ == "__main__":
    sys.exit(main())
