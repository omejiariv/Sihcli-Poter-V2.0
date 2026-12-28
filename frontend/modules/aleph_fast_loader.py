# frontend/modules/aleph_fast_loader.py
"""
Cargador Ultrarrápido de Polígonos para El Aleph (SIHCLI-POTER).

Resuelve el cuello de botella del "Paracaídas Cartográfico" cuando la señal de
internet es lenta o inestable:
  - En lugar de descargar `TerritorioMaestro.geojson` completo (~138 MB) o
    ejecutar `load_and_process_all_data()` entero solo para obtener 1 polígono,
    consulta ÚNICAMENTE la geometría de la unidad seleccionada directo en
    Supabase PostGIS (`public.cuencas` / `public.territorio_unidades`, ~15 KB,
    < 0.6 s) y la guarda en caché local en disco (`.cache_aleph_poligonos/`)
    para cargas instantáneas (< 0.01 s) incluso sin señal.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import unicodedata
from typing import Any, Dict, List, Optional, Tuple

import geopandas as gpd
from shapely.geometry import shape

CACHE_DIR_DEFAULT = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    ".cache_aleph_poligonos",
)

ALIASES_MUNICIPIOS: Dict[str, str] = {
    "el carmen de viboral": "EL CARMEN DE VIBORAL",
    "carmen de viboral": "EL CARMEN DE VIBORAL",
    "el penol": "PEÑOL",
    "penol": "PEÑOL",
    "el retiro": "RETIRO",
    "retiro": "RETIRO",
    "carolina del principe": "CAROLINA",
    "carolina": "CAROLINA",
    "santa fe de antioquia": "SANTA FE DE ANTIOQUIA",
    "santafe de antioquia": "SANTA FE DE ANTIOQUIA",
    "pueblo rico": "PUEBLORRICO",
    "pueblorrico": "PUEBLORRICO",
    "san jose de la montana": "SAN JOSE DE LA MONTAÑA",
    "san andres de cuerquia": "SAN ANDRES DE CUERQUIA",
    "san vicente": "SAN VICENTE FERRER",
    "san vicente ferrer": "SAN VICENTE FERRER",
    "ciudad bolivar": "CIUDAD BOLIVAR",
    "bolivar": "CIUDAD BOLIVAR",
    "san pedro": "SAN PEDRO DE LOS MILAGROS",
    "don matias": "DONMATIAS",
    "entre rios": "ENTRERRIOS",
}


def _norm_txt(t: Any) -> str:
    if t is None:
        return ""
    s = str(t).strip().lower()
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("utf-8")
    return re.sub(r"\s+", " ", s).strip()


def _extraer_codigo_parentesis(texto: str) -> str:
    m = re.search(r"\(([^()]+)\)", str(texto or ""))
    return m.group(1).strip() if m else ""


def _sin_parentesis(texto: str) -> str:
    return re.sub(r"\s*[-–]?\s*\([^()]+\)\s*$", "", str(texto or "")).strip()


def _ruta_cache_disco(nivel: str, nombre: str, cache_dir: str = CACHE_DIR_DEFAULT) -> str:
    os.makedirs(cache_dir, exist_ok=True)
    key = f"{_norm_txt(nivel)}|{_norm_txt(nombre)}"
    h = hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]
    slug = re.sub(r"[^a-zA-Z0-9_-]", "_", _norm_txt(nombre))[:32].strip("_") or "poly"
    return os.path.join(cache_dir, f"{slug}_{h}.geojson")


def _leer_cache_disco(nivel: str, nombre: str, cache_dir: str = CACHE_DIR_DEFAULT) -> Optional[gpd.GeoDataFrame]:
    try:
        path = _ruta_cache_disco(nivel, nombre, cache_dir=cache_dir)
        if os.path.isfile(path) and os.path.getsize(path) > 40:
            with open(path, "r", encoding="utf-8") as f:
                fc = json.load(f)
            feats = fc.get("features") if isinstance(fc, dict) else None
            if feats:
                gdf = gpd.GeoDataFrame.from_features(feats, crs="EPSG:4326")
                if gdf is not None and not gdf.empty:
                    return gdf
    except Exception:
        pass
    return None


def _guardar_cache_disco(gdf: gpd.GeoDataFrame, nivel: str, nombre: str, cache_dir: str = CACHE_DIR_DEFAULT) -> None:
    try:
        if gdf is None or gdf.empty:
            return
        path = _ruta_cache_disco(nivel, nombre, cache_dir=cache_dir)
        z = gdf.copy()
        if z.crs is None:
            z = z.set_crs(epsg=4326)
        elif z.crs.to_epsg() != 4326:
            z = z.to_crs("+proj=longlat +datum=WGS84 +no_defs")
        with open(path, "w", encoding="utf-8") as f:
            f.write(z.to_json())
    except Exception:
        pass


def _detectar_prefijo_st(conn: Any) -> str:
    from sqlalchemy import text
    for sch in ("public", "extensions"):
        try:
            ok = conn.execute(
                text(
                    "SELECT 1 FROM pg_proc p JOIN pg_namespace n ON p.pronamespace = n.oid "
                    "WHERE n.nspname = :sch AND p.proname = 'st_asgeojson' LIMIT 1"
                ),
                {"sch": sch},
            ).scalar()
            if ok:
                return f"{sch}."
        except Exception:
            continue
    return ""


def _consultar_cuenca_postgis(
    conn: Any,
    p: str,
    nombre_seleccion: str,
    codigo_cuenca: str = "",
) -> Optional[gpd.GeoDataFrame]:
    from sqlalchemy import text

    if not bool(conn.execute(text("SELECT to_regclass('public.cuencas') IS NOT NULL")).scalar()):
        return None

    cols_info = conn.execute(
        text(
            "SELECT column_name, data_type, udt_name "
            "FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = 'cuencas'"
        )
    ).fetchall()

    gcol = None
    cmap: Dict[str, str] = {}
    for cname, dt, udt in cols_info:
        cn = str(cname)
        if str(udt).lower() == "geometry" or str(dt).lower() == "user-defined":
            if gcol is None or "geom" in cn.lower():
                gcol = cn
        else:
            cmap[cn.lower()] = cn

    if not gcol or not gcol.replace("_", "").isalnum():
        return None

    g_id = f'"{gcol}"'
    g_4326 = (
        f"CASE WHEN {p}ST_SRID({g_id}) IN (0, 4326) "
        f"THEN {p}ST_SetSRID({g_id}, 4326) "
        f"ELSE {p}ST_Transform({g_id}, 4326) END"
    )
    g_union_json = f"{p}ST_AsGeoJSON({p}ST_SimplifyPreserveTopology({p}ST_Union({g_4326}), 0.00008), 5)"

    cod = str(codigo_cuenca or "").strip()
    if not cod or cod.upper() == "N/A":
        cod = _extraer_codigo_parentesis(nombre_seleccion)
    nom_base = _sin_parentesis(nombre_seleccion).replace("CAR: ", "").strip()

    # 1) Búsqueda exacta por código IDEAM (instantánea: NSS3 -> NSS2 -> NSS1 -> SZH -> ZH -> AH)
    if cod:
        cod_cols = [cmap[k] for k in ("nss3", "nss2", "nss1", "id_cuenca", "szh", "cod_szh", "zh", "ah") if k in cmap]
        for cc in cod_cols:
            row = conn.execute(
                text(
                    f'SELECT {g_union_json} FROM public.cuencas '
                    f'WHERE {g_id} IS NOT NULL AND TRIM(CAST("{cc}" AS TEXT)) = :cod'
                ),
                {"cod": cod},
            ).fetchone()
            if row and row[0]:
                gm = shape(json.loads(row[0]))
                if not gm.is_empty:
                    return gpd.GeoDataFrame(
                        [{"nombre_homologado": nombre_seleccion, "codigo_ideam": cod, "origen_aleph": f"public.cuencas.{cc}"}],
                        geometry=[gm],
                        crs="EPSG:4326",
                    )

    # 2) Búsqueda por nombre exacto / ILIKE si no tenía código
    if nom_base:
        nom_cols = [cmap[k] for k in ("nom_nss3", "nombre_cuenca", "nom_nss2", "nom_nss1", "nom_szh", "nomzh", "nomah") if k in cmap]
        for nc in nom_cols:
            row = conn.execute(
                text(
                    f'SELECT {g_union_json} FROM public.cuencas '
                    f'WHERE {g_id} IS NOT NULL AND LOWER(TRIM(CAST("{nc}" AS TEXT))) = :nom'
                ),
                {"nom": nom_base.lower()},
            ).fetchone()
            if row and row[0]:
                gm = shape(json.loads(row[0]))
                if not gm.is_empty:
                    return gpd.GeoDataFrame(
                        [{"nombre_homologado": nombre_seleccion, "origen_aleph": f"public.cuencas.{nc}"}],
                        geometry=[gm],
                        crs="EPSG:4326",
                    )

    return None


def _consultar_territorio_unidades_postgis(
    conn: Any,
    p: str,
    nombre_seleccion: str,
    nivel_jerarquico: str,
) -> Optional[gpd.GeoDataFrame]:
    from sqlalchemy import text

    if not bool(conn.execute(text("SELECT to_regclass('public.territorio_unidades') IS NOT NULL")).scalar()):
        return None

    niv_u = _norm_txt(nivel_jerarquico)
    lugar_raw = str(nombre_seleccion).replace("CAR: ", "").strip()
    cod_par = _extraer_codigo_parentesis(lugar_raw)
    nom_sin = _sin_parentesis(lugar_raw)
    nom_n = _norm_txt(nom_sin)
    if nom_n in ALIASES_MUNICIPIOS:
        nom_sin = ALIASES_MUNICIPIOS[nom_n]
        nom_n = _norm_txt(nom_sin)

    if "departament" in niv_u or nom_n in ("antioquia", "departamento de antioquia"):
        niveles_cand = ["depto"]
    elif "barrio" in niv_u:
        niveles_cand = ["barrio_med", "vereda_med"]
    elif "comuna" in niv_u or "corregimiento" in niv_u:
        niveles_cand = ["comuna_med", "correg_med"]
    elif "vereda" in niv_u:
        niveles_cand = ["vereda_med", "vereda"]
    elif "municip" in niv_u:
        niveles_cand = ["mpio", "municipio"]
    elif "subregion" in niv_u or "region" in niv_u:
        niveles_cand = ["subregion", "region"]
    elif "car" in niv_u or "autoridad" in niv_u:
        niveles_cand = ["car"]
    else:
        niveles_cand = ["mpio", "barrio_med", "vereda_med", "comuna_med", "correg_med", "subregion", "car", "depto"]

    g_4326 = (
        f"CASE WHEN {p}ST_SRID(geom_web) IN (0, 4326) "
        f"THEN {p}ST_SetSRID(geom_web, 4326) "
        f"ELSE {p}ST_Transform(geom_web, 4326) END"
    )
    g_json = f"{p}ST_AsGeoJSON({g_4326}, 5)"

    # Traer candidatos ligeros (solo atributos, ~50 filas máx) para emparejar sin problemas de tildes
    rows_meta = conn.execute(
        text(
            "SELECT nivel, codigo, nombre FROM public.territorio_unidades "
            "WHERE geom_web IS NOT NULL AND nivel = ANY(:nivs)"
        ),
        {"nivs": niveles_cand},
    ).fetchall()

    hit_key: Optional[Tuple[str, str, str]] = None
    for nv, cd, nm in rows_meta:
        cd_s = str(cd or "").strip()
        nm_s = str(nm or "").strip()
        if cod_par and cd_s and cd_s.lower() == cod_par.lower():
            hit_key = (str(nv), cd_s, nm_s)
            break
        if _norm_txt(nm_s) == nom_n:
            hit_key = (str(nv), cd_s, nm_s)
            break

    if hit_key is None:
        # Segundo intento por contención parcial segura (ej. "Valle de Aburra" vs "VALLE DE ABURRÁ")
        for nv, cd, nm in rows_meta:
            nm_n = _norm_txt(nm)
            if nm_n and nom_n and (nom_n == nm_n or (len(nom_n) >= 5 and (nom_n in nm_n or nm_n in nom_n))):
                hit_key = (str(nv), str(cd or "").strip(), str(nm or "").strip())
                break

    if hit_key is None:
        return None

    nv_h, cd_h, nm_h = hit_key
    row_g = conn.execute(
        text(
            f"SELECT {g_json} FROM public.territorio_unidades "
            f"WHERE nivel = :nv AND COALESCE(codigo, '') = :cd AND COALESCE(nombre, '') = :nm "
            f"AND geom_web IS NOT NULL LIMIT 1"
        ),
        {"nv": nv_h, "cd": cd_h, "nm": nm_h},
    ).fetchone()

    if row_g and row_g[0]:
        gm = shape(json.loads(row_g[0]))
        if not gm.is_empty:
            return gpd.GeoDataFrame(
                [{"nombre_homologado": nm_h or nombre_seleccion, "codigo": cd_h, "nivel": nv_h, "origen_aleph": "public.territorio_unidades"}],
                geometry=[gm],
                crs="EPSG:4326",
            )
    return None


def resolver_poligono_rapido_aleph(
    nombre_seleccion: str,
    nivel_jerarquico: str,
    codigo_cuenca: str = "",
    cache_dir: str = CACHE_DIR_DEFAULT,
    timeout_s: int = 10,
) -> Optional[gpd.GeoDataFrame]:
    """
    Resuelve el polígono exacto de la unidad seleccionada en El Aleph en <0.5 s:
      1. Caché local en disco (`.cache_aleph_poligonos/`, 0 bytes red).
      2. Consulta quirúrgica de 1 polígono en Supabase PostGIS (`public.cuencas` o `public.territorio_unidades`).
    Retorna `GeoDataFrame` EPSG:4326 o `None` si no se encontró (para que actúe el respaldo clásico).
    """
    if not nombre_seleccion or str(nombre_seleccion).strip() in ("", "None"):
        return None

    # 1) Caché local en disco (instantáneo y funciona offline)
    gdf_disk = _leer_cache_disco(nivel_jerarquico, nombre_seleccion, cache_dir=cache_dir)
    if gdf_disk is not None and not gdf_disk.empty:
        return gdf_disk

    # 2) Consulta PostGIS de 1 solo polígono (10–40 KB en lugar de 138 MB)
    try:
        from sqlalchemy import text
        from modules.db_manager import get_engine

        engine = get_engine()
        niv_u = _norm_txt(nivel_jerarquico)
        es_cuenca = any(k in niv_u for k in ("cuenca", "nss", "szh", "hidro", "quebrada"))

        gdf_res = None
        with engine.begin() as conn:
            conn.execute(text(f"SET LOCAL statement_timeout = '{int(max(4, timeout_s))}s'"))
            p = _detectar_prefijo_st(conn)
            if es_cuenca:
                gdf_res = _consultar_cuenca_postgis(conn, p, nombre_seleccion, codigo_cuenca=codigo_cuenca)
            if gdf_res is None or gdf_res.empty:
                gdf_res = _consultar_territorio_unidades_postgis(conn, p, nombre_seleccion, nivel_jerarquico)
            if (gdf_res is None or gdf_res.empty) and (not es_cuenca) and _extraer_codigo_parentesis(nombre_seleccion):
                gdf_res = _consultar_cuenca_postgis(conn, p, nombre_seleccion, codigo_cuenca=codigo_cuenca)

        if gdf_res is not None and not gdf_res.empty:
            _guardar_cache_disco(gdf_res, nivel_jerarquico, nombre_seleccion, cache_dir=cache_dir)
            return gdf_res
    except Exception:
        pass
    return None
