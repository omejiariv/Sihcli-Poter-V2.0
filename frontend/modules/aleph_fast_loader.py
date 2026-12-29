# frontend/modules/aleph_fast_loader.py
"""
Cargador Ultrarrápido Universal de Polígonos y Capas Base para El Aleph (SIHCLI-POTER v3).

Resuelve los cuellos de botella de arranque y navegación con señal de internet débil:
  1. Polígono único bajo demanda (`resolver_poligono_rapido_aleph`):
       - Caché local en disco (`.cache_aleph_poligonos/`, 0 bytes red, < 0.01 s).
       - Consulta quirúrgica de 1 polígono en PostGIS (~15 KB, < 0.6 s) en
         `public.cuencas`, `public.territorio_unidades` y `public.veredas_geometria`.
  2. Catálogos ligeros en disco (0 bytes en recargas):
       - Medellín (`barrio_med`, `comuna_med`, `correg_med`),
       - Veredas de Antioquia (`4,627` filas, `veredas_geometria` / `veredas_poblacion`),
       - Cuencas IDEAM (`1,816` filas, solo atributos).
  3. Caché persistente en disco (GeoParquet Snappy / GeoJSON.gz) para las capas
     base de `load_and_process_all_data()` (`estaciones`, `municipios`, `cuencas`, `predios`):
       - Para tablas pesadas (`SELECT * FROM cuencas`), auto-detecta el nombre real de
         la columna geométrica (`geom` o `geometry`) y aplica simplificación topológica
         en el servidor PostGIS (`ST_SimplifyPreserveTopology(..., 0.0005)` ≈ 55 m),
         reduciendo la descarga ~20× (de ~50 MB / timeout a ~2 MB / <10 s) y luego
         leyendo desde disco en <0.1 s con respaldo offline automático.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import re
import time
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
    "el santuario": "EL SANTUARIO",
    "santuario": "EL SANTUARIO",
}

_MEM_CACHE_CATALOGOS: Dict[str, Any] = {}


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


def _consultar_vereda_postgis(
    conn: Any,
    p: str,
    nombre_seleccion: str,
) -> Optional[gpd.GeoDataFrame]:
    from sqlalchemy import text

    if not bool(conn.execute(text("SELECT to_regclass('public.veredas_geometria') IS NOT NULL")).scalar()):
        return None

    cols_info = conn.execute(
        text(
            "SELECT column_name, data_type, udt_name "
            "FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = 'veredas_geometria'"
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

    col_ver = next((cmap[k] for k in ("nombre_ver", "vereda", "nom_vereda", "nombre", "name") if k in cmap), None)
    col_mpio = next((cmap[k] for k in ("nomb_mpio", "nom_mpio", "municipio", "mpio_cnmbr", "mpio") if k in cmap), None)
    col_cod = next((cmap[k] for k in ("codigo_ver", "cod_vereda", "codigo", "id_vereda") if k in cmap), None)
    if not col_ver and not col_cod:
        return None

    g_id = f'"{gcol}"'
    g_4326 = (
        f"CASE WHEN {p}ST_SRID({g_id}) IN (0, 4326) "
        f"THEN {p}ST_SetSRID({g_id}, 4326) "
        f"ELSE {p}ST_Transform({g_id}, 4326) END"
    )
    g_json = f"{p}ST_AsGeoJSON({p}ST_SimplifyPreserveTopology({g_4326}, 0.00006), 5)"

    raw_s = str(nombre_seleccion).strip()
    cod_par = _extraer_codigo_parentesis(raw_s)
    nom_ver_cand = _sin_parentesis(raw_s).split(" - ")[0].strip()

    if cod_par and cod_par.replace("-", "").isdigit() and col_cod:
        row = conn.execute(
            text(
                f'SELECT {g_json} FROM public.veredas_geometria '
                f'WHERE {g_id} IS NOT NULL AND TRIM(CAST("{col_cod}" AS TEXT)) = :cod LIMIT 1'
            ),
            {"cod": cod_par},
        ).fetchone()
        if row and row[0]:
            gm = shape(json.loads(row[0]))
            if not gm.is_empty:
                return gpd.GeoDataFrame(
                    [{"nombre_homologado": raw_s, "origen_aleph": "public.veredas_geometria"}],
                    geometry=[gm],
                    crs="EPSG:4326",
                )

    if col_ver and nom_ver_cand:
        mpio_cand = ""
        if cod_par and not cod_par.replace("-", "").isdigit():
            mpio_cand = cod_par
        elif " - " in raw_s:
            mpio_cand = raw_s.split(" - ", 1)[1].strip()

        if mpio_cand and col_mpio:
            row = conn.execute(
                text(
                    f'SELECT {g_json} FROM public.veredas_geometria '
                    f'WHERE {g_id} IS NOT NULL '
                    f'AND LOWER(TRIM(CAST("{col_ver}" AS TEXT))) = :nv '
                    f'AND LOWER(TRIM(CAST("{col_mpio}" AS TEXT))) ILIKE :nm LIMIT 1'
                ),
                {"nv": nom_ver_cand.lower(), "nm": f"%{mpio_cand.lower()}%"},
            ).fetchone()
            if row and row[0]:
                gm = shape(json.loads(row[0]))
                if not gm.is_empty:
                    return gpd.GeoDataFrame(
                        [{"nombre_homologado": raw_s, "origen_aleph": "public.veredas_geometria"}],
                        geometry=[gm],
                        crs="EPSG:4326",
                    )

        row2 = conn.execute(
            text(
                f'SELECT {g_json} FROM public.veredas_geometria '
                f'WHERE {g_id} IS NOT NULL AND LOWER(TRIM(CAST("{col_ver}" AS TEXT))) = :nv LIMIT 1'
            ),
            {"nv": nom_ver_cand.lower()},
        ).fetchone()
        if row2 and row2[0]:
            gm = shape(json.loads(row2[0]))
            if not gm.is_empty:
                return gpd.GeoDataFrame(
                    [{"nombre_homologado": raw_s, "origen_aleph": "public.veredas_geometria"}],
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
    if not nombre_seleccion or str(nombre_seleccion).strip() in ("", "None"):
        return None

    gdf_disk = _leer_cache_disco(nivel_jerarquico, nombre_seleccion, cache_dir=cache_dir)
    if gdf_disk is not None and not gdf_disk.empty:
        return gdf_disk

    try:
        from sqlalchemy import text
        from modules.db_manager import get_engine

        engine = get_engine()
        niv_u = _norm_txt(nivel_jerarquico)
        es_cuenca = any(k in niv_u for k in ("cuenca", "nss", "szh", "hidro", "quebrada"))
        es_vereda = "vereda" in niv_u

        gdf_res = None
        with engine.begin() as conn:
            conn.execute(text(f"SET LOCAL statement_timeout = '{int(max(4, timeout_s))}s'"))
            p = _detectar_prefijo_st(conn)
            if es_cuenca:
                gdf_res = _consultar_cuenca_postgis(conn, p, nombre_seleccion, codigo_cuenca=codigo_cuenca)
            if gdf_res is None or gdf_res.empty:
                gdf_res = _consultar_territorio_unidades_postgis(conn, p, nombre_seleccion, nivel_jerarquico)
            if (gdf_res is None or gdf_res.empty) and es_vereda:
                gdf_res = _consultar_vereda_postgis(conn, p, nombre_seleccion)
            if (gdf_res is None or gdf_res.empty) and (not es_cuenca) and _extraer_codigo_parentesis(nombre_seleccion):
                gdf_res = _consultar_cuenca_postgis(conn, p, nombre_seleccion, codigo_cuenca=codigo_cuenca)

        if gdf_res is not None and not gdf_res.empty:
            _guardar_cache_disco(gdf_res, nivel_jerarquico, nombre_seleccion, cache_dir=cache_dir)
            return gdf_res
    except Exception:
        pass
    return None


def sincronizar_poligono_rapido_en_sesion(
    session_state: Any,
    gdf_actual: Any = None,
    nombre_fallback: str = "",
    nivel_fallback: str = "",
) -> Optional[gpd.GeoDataFrame]:
    nom = str(session_state.get("aleph_lugar") or nombre_fallback or "").strip()
    niv = str(session_state.get("aleph_escala") or nivel_fallback or "").strip()
    if not nom or nom == "None":
        return gdf_actual

    sig_act = (niv, nom)
    gdf_out = gdf_actual
    if (
        gdf_out is not None
        and session_state.get("_aleph_fast_sig") is not None
        and session_state.get("_aleph_fast_sig") != sig_act
    ):
        gdf_out = None

    if gdf_out is None or getattr(gdf_out, "empty", True):
        gdf_fast = resolver_poligono_rapido_aleph(
            nombre_seleccion=nom,
            nivel_jerarquico=niv,
            codigo_cuenca=str(session_state.get("aleph_codigo_cuenca", "") or ""),
        )
        if gdf_fast is not None and not gdf_fast.empty:
            gdf_out = gdf_fast
            session_state["aleph_poligono"] = gdf_out
            session_state["_aleph_fast_sig"] = sig_act
    return gdf_out


def listar_catalogo_medellin_rapido(
    cache_dir: str = CACHE_DIR_DEFAULT,
    timeout_s: int = 8,
    forzar_refresco: bool = False,
) -> Tuple[Dict[str, Dict[str, str]], Dict[str, List[Dict[str, str]]]]:
    os.makedirs(cache_dir, exist_ok=True)
    cache_path = os.path.join(cache_dir, "_catalogo_medellin.json")

    def _leer_med_disco() -> Tuple[Dict[str, Dict[str, str]], Dict[str, List[Dict[str, str]]]]:
        try:
            if os.path.isfile(cache_path) and os.path.getsize(cache_path) > 40:
                with open(cache_path, "r", encoding="utf-8") as f:
                    cached = json.load(f)
                b_c = cached.get("barrios") or {}
                c_c = cached.get("comunas") or {}
                if b_c and c_c:
                    return b_c, c_c
        except Exception:
            pass
        return {}, {}

    if not forzar_refresco:
        b_d, c_d = _leer_med_disco()
        if b_d and c_d:
            return b_d, c_d


    try:
        from sqlalchemy import text
        from modules.db_manager import get_engine

        engine = get_engine()
        with engine.begin() as conn:
            conn.execute(text(f"SET LOCAL statement_timeout = '{int(max(4, timeout_s))}s'"))
            if not bool(conn.execute(text("SELECT to_regclass('public.territorio_unidades') IS NOT NULL")).scalar()):
                return {}, {}
            rows = conn.execute(
                text(
                    "SELECT nivel, COALESCE(codigo, ''), COALESCE(nombre, '') "
                    "FROM public.territorio_unidades "
                    "WHERE nivel IN ('barrio_med', 'comuna_med', 'correg_med') "
                    "AND geom_web IS NOT NULL AND TRIM(COALESCE(nombre, '')) <> '' "
                    "ORDER BY nombre"
                )
            ).fetchall()

        barrios: Dict[str, Dict[str, str]] = {}
        comunas: Dict[str, List[Dict[str, str]]] = {}
        for niv, cod, nom in rows:
            n_s = str(niv or "").strip()
            c_s = str(cod or "").strip()
            nm_s = str(nom or "").strip()
            if not nm_s:
                continue
            meta = {"nombre": nm_s, "codigo": c_s, "nivel": n_s, "__postgis_fast__": "1"}
            if n_s == "barrio_med":
                barrios[nm_s] = meta
            elif n_s in ("comuna_med", "correg_med"):
                comunas.setdefault(nm_s, []).append(meta)

        barrios = dict(sorted(barrios.items()))
        comunas = dict(sorted(comunas.items()))
        if barrios or comunas:
            try:
                tmp_p = cache_path + ".tmp"
                with open(tmp_p, "w", encoding="utf-8") as f:
                    json.dump({"barrios": barrios, "comunas": comunas}, f, ensure_ascii=False)
                os.replace(tmp_p, cache_path)
            except Exception:
                pass
            return barrios, comunas
    except Exception:
        pass

    # Si forzar_refresco falló por señal débil, conserva y sirve el archivo intacto del disco
    return _leer_med_disco() if forzar_refresco else ({}, {})


def listar_indice_veredas_rapido(
    cache_dir: str = CACHE_DIR_DEFAULT,
    timeout_s: int = 12,
    forzar_refresco: bool = False,
) -> Any:
    import pandas as pd

    if not forzar_refresco:
        mem_hit = _MEM_CACHE_CATALOGOS.get("veredas")
        if isinstance(mem_hit, pd.DataFrame) and not mem_hit.empty:
            return mem_hit

    os.makedirs(cache_dir, exist_ok=True)
    cache_path = os.path.join(cache_dir, "_indice_veredas.json")

    def _leer_ver_disco() -> Any:
        try:
            if os.path.isfile(cache_path) and os.path.getsize(cache_path) > 20:
                with open(cache_path, "r", encoding="utf-8") as f:
                    data_d = json.load(f)
                if isinstance(data_d, list) and data_d:
                    df_d = pd.DataFrame(data_d)
                    if {"nomb_mpio", "nombre_ver"}.issubset(df_d.columns) and not df_d.empty:
                        _MEM_CACHE_CATALOGOS["veredas"] = df_d
                        return df_d
        except Exception:
            pass
        return pd.DataFrame()

    if not forzar_refresco:
        df_d = _leer_ver_disco()
        if not df_d.empty:
            return df_d

    filas_ok: List[Dict[str, str]] = []
    try:
        from sqlalchemy import text
        from modules.db_manager import get_engine

        engine = get_engine()
        with engine.begin() as conn:
            conn.execute(text(f"SET LOCAL statement_timeout = '{int(max(6, timeout_s))}s'"))
            for tb_name in ("veredas_geometria", "veredas_poblacion"):
                if not bool(conn.execute(text(f"SELECT to_regclass('public.{tb_name}') IS NOT NULL")).scalar()):
                    continue
                cols_r = conn.execute(
                    text(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_schema = 'public' AND table_name = :tb"
                    ),
                    {"tb": tb_name},
                ).fetchall()
                cmap = {str(r[0]).lower(): str(r[0]) for r in cols_r}
                c_m = next((cmap[k] for k in ("nomb_mpio", "nom_mpio", "municipio", "mpio_cnmbr", "mpio") if k in cmap), None)
                c_v = next((cmap[k] for k in ("nombre_ver", "vereda", "nom_vereda", "nombre") if k in cmap), None)
                if not (c_m and c_v):
                    continue
                rows = conn.execute(
                    text(
                        f'SELECT DISTINCT TRIM(CAST("{c_m}" AS TEXT)), TRIM(CAST("{c_v}" AS TEXT)) '
                        f'FROM public."{tb_name}" '
                        f'WHERE "{c_m}" IS NOT NULL AND "{c_v}" IS NOT NULL '
                        f"AND TRIM(CAST(\"{c_m}\" AS TEXT)) <> '' AND TRIM(CAST(\"{c_v}\" AS TEXT)) <> '' "
                        f"ORDER BY 1, 2"
                    )
                ).fetchall()
                if rows:
                    filas_ok = [{"nomb_mpio": str(r[0]), "nombre_ver": str(r[1])} for r in rows]
                    break
    except Exception:
        filas_ok = []

    if filas_ok:
        df_out = pd.DataFrame(filas_ok)
        _MEM_CACHE_CATALOGOS["veredas"] = df_out
        try:
            tmp_p = cache_path + ".tmp"
            with open(tmp_p, "w", encoding="utf-8") as f:
                json.dump(filas_ok, f, ensure_ascii=False)
            os.replace(tmp_p, cache_path)
        except Exception:
            pass
        return df_out

    return _leer_ver_disco() if forzar_refresco else pd.DataFrame()


def listar_catalogo_cuencas_rapido(
    cache_dir: str = CACHE_DIR_DEFAULT,
    timeout_s: int = 12,
    forzar_refresco: bool = False,
) -> Any:
    import pandas as pd

    if not forzar_refresco:
        mem_hit = _MEM_CACHE_CATALOGOS.get("cuencas")
        if isinstance(mem_hit, pd.DataFrame) and not mem_hit.empty:
            return mem_hit

    os.makedirs(cache_dir, exist_ok=True)
    cache_path = os.path.join(cache_dir, "_catalogo_cuencas.json")

    def _leer_cue_disco() -> Any:
        try:
            if os.path.isfile(cache_path) and os.path.getsize(cache_path) > 20:
                with open(cache_path, "r", encoding="utf-8") as f:
                    data_c = json.load(f)
                if isinstance(data_c, list) and data_c:
                    df_c = pd.DataFrame(data_c)
                    if not df_c.empty:
                        _MEM_CACHE_CATALOGOS["cuencas"] = df_c
                        return df_c
        except Exception:
            pass
        return pd.DataFrame()

    if not forzar_refresco:
        df_c = _leer_cue_disco()
        if not df_c.empty:
            return df_c

    try:
        from sqlalchemy import text
        from modules.db_manager import get_engine

        engine = get_engine()
        with engine.begin() as conn:
            conn.execute(text(f"SET LOCAL statement_timeout = '{int(max(6, timeout_s))}s'"))
            if not bool(conn.execute(text("SELECT to_regclass('public.cuencas') IS NOT NULL")).scalar()):
                return pd.DataFrame()
            cols_r = conn.execute(
                text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = 'public' AND table_name = 'cuencas'"
                )
            ).fetchall()
            cmap = {str(r[0]).lower(): str(r[0]) for r in cols_r}
            deseadas = ["nomah", "nomzh", "nom_szh", "nom_nss1", "nss1", "nom_nss2", "nss2", "nom_nss3", "nss3"]
            cols_ok = [cmap[k] for k in deseadas if k in cmap]
            if not cols_ok:
                return pd.DataFrame()
            sel_sql = ", ".join(f'"{c}"' for c in cols_ok)
            rows = conn.execute(text(f"SELECT DISTINCT {sel_sql} FROM public.cuencas")).fetchall()
            if rows:
                recs = [{cols_ok[i].lower(): ("" if r[i] is None else str(r[i])) for i in range(len(cols_ok))} for r in rows]
                df_out = pd.DataFrame(recs)
                _MEM_CACHE_CATALOGOS["cuencas"] = df_out
                try:
                    tmp_p = cache_path + ".tmp"
                    with open(tmp_p, "w", encoding="utf-8") as f:
                        json.dump(recs, f, ensure_ascii=False)
                    os.replace(tmp_p, cache_path)
                except Exception:
                    pass
                return df_out
    except Exception:
        pass

    return _leer_cue_disco() if forzar_refresco else pd.DataFrame()


# ==============================================================================
# CACHÉ PERSISTENTE EN DISCO PARA CAPAS BASE POSTGIS (GeoParquet / GeoJSON.gz)
# ==============================================================================
def _ruta_cache_sql_base(clave_sql: str, geom_col: str = "geometry", cache_dir: str = CACHE_DIR_DEFAULT) -> Tuple[str, str]:
    os.makedirs(cache_dir, exist_ok=True)
    norm_q = re.sub(r"\s+", " ", str(clave_sql or "").strip()).lower()
    h = hashlib.sha1(f"{norm_q}|{str(geom_col).lower()}".encode("utf-8")).hexdigest()[:14]
    m_tb = re.search(r"from\s+(?:public\.)?([a-zA-Z0-9_]+)", norm_q)
    slug = m_tb.group(1)[:24] if m_tb else re.sub(r"[^a-zA-Z0-9_]", "_", norm_q)[:24].strip("_") or "sql"
    base = os.path.join(cache_dir, f"sql_{slug}_{h}")
    return base + ".parquet", base + ".geojson.gz"


def leer_cache_sql_disco(
    clave_sql: str,
    geom_col: str = "geometry",
    cache_dir: str = CACHE_DIR_DEFAULT,
    ttl_dias: float = 7.0,
    permitir_expirado: bool = False,
) -> Optional[gpd.GeoDataFrame]:
    p_pq, p_gz = _ruta_cache_sql_base(clave_sql, geom_col=geom_col, cache_dir=cache_dir)
    max_age_s = float(max(0.01, ttl_dias)) * 86400.0
    ahora = time.time()

    if os.path.isfile(p_pq) and os.path.getsize(p_pq) > 64:
        age = ahora - os.path.getmtime(p_pq)
        if permitir_expirado or age <= max_age_s:
            try:
                gdf = gpd.read_parquet(p_pq)
                if gdf is not None and not gdf.empty:
                    if gdf.crs is None:
                        gdf = gdf.set_crs(epsg=4326)
                    return gdf
            except Exception:
                pass

    if os.path.isfile(p_gz) and os.path.getsize(p_gz) > 40:
        age = ahora - os.path.getmtime(p_gz)
        if permitir_expirado or age <= max_age_s:
            try:
                with gzip.open(p_gz, "rt", encoding="utf-8") as f:
                    fc = json.load(f)
                feats = fc.get("features") if isinstance(fc, dict) else None
                if feats:
                    gdf = gpd.GeoDataFrame.from_features(feats, crs="EPSG:4326")
                    if gdf is not None and not gdf.empty:
                        return gdf
            except Exception:
                pass

    return None


def guardar_cache_sql_disco(
    gdf: gpd.GeoDataFrame,
    clave_sql: str,
    geom_col: str = "geometry",
    cache_dir: str = CACHE_DIR_DEFAULT,
) -> Optional[str]:
    if gdf is None or getattr(gdf, "empty", True):
        return None

    p_pq, p_gz = _ruta_cache_sql_base(clave_sql, geom_col=geom_col, cache_dir=cache_dir)
    g_save = gdf.copy()
    if g_save.crs is None:
        g_save = g_save.set_crs(epsg=4326)

    gcol_name = g_save.geometry.name
    for c in list(g_save.columns):
        if c == gcol_name:
            continue
        if g_save[c].dtype == object:
            try:
                if g_save[c].apply(lambda x: isinstance(x, (dict, list, tuple, set))).any():
                    g_save[c] = g_save[c].apply(lambda x: json.dumps(x, ensure_ascii=False) if isinstance(x, (dict, list, tuple, set)) else x)
            except Exception:
                g_save[c] = g_save[c].astype(str)

    try:
        tmp_pq = p_pq + ".tmp"
        g_save.to_parquet(tmp_pq, compression="snappy")
        os.replace(tmp_pq, p_pq)
        return p_pq
    except Exception:
        try:
            if os.path.isfile(p_pq + ".tmp"):
                os.remove(p_pq + ".tmp")
        except Exception:
            pass

    try:
        g_ll = g_save.to_crs("+proj=longlat +datum=WGS84 +no_defs") if g_save.crs.to_epsg() != 4326 else g_save
        for c in list(g_ll.columns):
            if c != g_ll.geometry.name and str(g_ll[c].dtype).startswith(("datetime", "datetimetz")):
                g_ll[c] = g_ll[c].astype(str)
        tmp_gz = p_gz + ".tmp"
        with gzip.open(tmp_gz, "wt", encoding="utf-8", compresslevel=5) as f:
            f.write(g_ll.to_json())
        os.replace(tmp_gz, p_gz)
        return p_gz
    except Exception:
        try:
            if os.path.isfile(p_gz + ".tmp"):
                os.remove(p_gz + ".tmp")
        except Exception:
            pass
    return None


def _optimizar_select_estrella_postgis(
    conn: Any,
    query_sql: str,
    geom_col_alias: str = "geometry",
    simplify_tol_cuencas: float = 0.0005,
) -> Tuple[str, str]:
    """
    Si `query_sql` es un `SELECT * FROM [public.]<tabla>` simple (como `SELECT * FROM cuencas`),
    inspecciona `information_schema.columns` para:
      1. Detectar el nombre real de la columna geométrica (`geom` vs `geometry`) y evitar
         el error `Query missing geometry column 'geometry'` tras descargar todo.
      2. Aplicar `ST_SimplifyPreserveTopology(..., tol)` en el servidor PostGIS para tablas
         poligonales pesadas (`cuencas`, `veredas_geometria`, `municipios`), reduciendo el
         volumen de red ~15-25× (de >50 MB a ~2 MB) y conservando el alias esperado.
    Retorna `(sql_optimizado, geom_col_final)`.
    """
    from sqlalchemy import text

    m = re.match(r"^\s*SELECT\s+\*\s+FROM\s+(?:public\.)?([a-zA-Z0-9_]+)\s*;?\s*$", str(query_sql), re.IGNORECASE)
    if not m:
        return str(query_sql), geom_col_alias

    tb = m.group(1)
    try:
        cols_info = conn.execute(
            text(
                "SELECT column_name, data_type, udt_name "
                "FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name = :tb "
                "ORDER BY ordinal_position"
            ),
            {"tb": tb},
        ).fetchall()
    except Exception:
        return str(query_sql), geom_col_alias

    if not cols_info:
        return str(query_sql), geom_col_alias

    gcol_real = None
    attr_cols: List[str] = []
    for cname, dt, udt in cols_info:
        cn = str(cname)
        if str(udt).lower() == "geometry" or str(dt).lower() == "user-defined":
            if gcol_real is None or cn.lower() in ("geom", "geometry"):
                gcol_real = cn
        else:
            attr_cols.append(cn)

    if not gcol_real:
        return str(query_sql), geom_col_alias

    p = _detectar_prefijo_st(conn)
    g_id = f'"{gcol_real}"'
    g_4326 = (
        f"CASE WHEN {p}ST_SRID({g_id}) IN (0, 4326) "
        f"THEN {p}ST_SetSRID({g_id}, 4326) "
        f"ELSE {p}ST_Transform({g_id}, 4326) END"
    )

    tb_low = tb.lower()
    if tb_low in ("cuencas", "veredas_geometria"):
        g_expr = f"{p}ST_SimplifyPreserveTopology({g_4326}, {float(simplify_tol_cuencas)})"
    elif tb_low in ("municipios", "predios"):
        g_expr = f"{p}ST_SimplifyPreserveTopology({g_4326}, 0.00025)"
    else:
        g_expr = g_4326

    alias_ok = geom_col_alias if geom_col_alias.replace("_", "").isalnum() else "geometry"
    sel_attrs = ", ".join(f'"{c}"' for c in attr_cols if c.lower() != alias_ok.lower())
    sel_all = f'{sel_attrs}, {g_expr} AS "{alias_ok}"' if sel_attrs else f'{g_expr} AS "{alias_ok}"'
    return f'SELECT {sel_all} FROM public."{tb}" WHERE {g_id} IS NOT NULL', alias_ok


def cargar_sql_postgis_con_cache_disco(
    query_sql: str,
    geom_col: str = "geometry",
    cache_dir: str = CACHE_DIR_DEFAULT,
    ttl_dias: float = 7.0,
    timeout_s: int = 55,
    forzar_refresco: bool = False,
) -> Optional[gpd.GeoDataFrame]:
    """
    Ejecuta una consulta espacial `SELECT ...` en PostGIS con caché persistente en disco:
      1. Si existe caché local vigente (`<= ttl_dias`), lo lee en <0.1 s (0 bytes de red).
      2. Si no existe, optimiza `SELECT * FROM <tabla>` (auto-detecta `geom`/`geometry` y
         simplifica en el servidor PostGIS para reducir ~20× el tráfico de red), ejecuta
         `gpd.read_postgis` con `statement_timeout` y persiste en `.cache_aleph_poligonos/`.
      3. Si la red falla, sirve automáticamente el caché expirado local (modo offline).
    """
    if not forzar_refresco:
        gdf_hit = leer_cache_sql_disco(query_sql, geom_col=geom_col, cache_dir=cache_dir, ttl_dias=ttl_dias, permitir_expirado=False)
        if gdf_hit is not None and not gdf_hit.empty:
            return gdf_hit

    try:
        from sqlalchemy import text
        from modules.db_manager import get_engine

        engine = get_engine()
        if engine is not None:
            with engine.begin() as conn:
                conn.execute(text(f"SET LOCAL statement_timeout = '{int(max(12, timeout_s))}s'"))
                sql_opt, gcol_eff = _optimizar_select_estrella_postgis(conn, str(query_sql), geom_col_alias=geom_col)
                gdf_res = gpd.read_postgis(text(sql_opt), conn, geom_col=gcol_eff)
            if gdf_res is not None and not gdf_res.empty:
                if gdf_res.crs is None:
                    gdf_res = gdf_res.set_crs(epsg=4326)
                guardar_cache_sql_disco(gdf_res, query_sql, geom_col=geom_col, cache_dir=cache_dir)
                return gdf_res
    except Exception as exc:
        print(f"[aleph_fast_loader] Aviso cargando SQL ({str(query_sql)[:60]}): {exc}")

    return leer_cache_sql_disco(query_sql, geom_col=geom_col, cache_dir=cache_dir, ttl_dias=ttl_dias, permitir_expirado=True)


# ==============================================================================
# INDICADOR DISCRETO MODO OFFLINE-FIRST Y REFRESCO CONTROLADO (SIDEBAR EL ALEPH)
# ==============================================================================
CAPAS_BASE_SQL_OFICIALES: List[Tuple[str, str, str]] = [
    (
        "Estaciones",
        "SELECT id_estacion, nombre AS nom_est, altitud AS alt_est, municipio, departamento AS depto_region, geom as geometry FROM estaciones",
        "geometry",
    ),
    ("Municipios", "SELECT * FROM municipios", "geometry"),
    ("Cuencas", "SELECT * FROM cuencas", "geometry"),
    ("Predios", "SELECT * FROM predios", "geometry"),
]


def obtener_resumen_cache_disco(cache_dir: str = CACHE_DIR_DEFAULT) -> Dict[str, Any]:
    """
    Inspecciona `.cache_aleph_poligonos/` en <0.002 s (0 red) y devuelve el estado
    del Modo Offline-First: capas base SQL, catálogos, demografía DANE y polígonos.
    """
    res: Dict[str, Any] = {
        "activo": False,
        "cache_dir": cache_dir,
        "n_capas_base": 0,
        "n_catalogos": 0,
        "tiene_dane": False,
        "tiene_proporciones": False,
        "n_poligonos": 0,
        "total_archivos": 0,
        "tamano_mb": 0.0,
        "ultimo_refresco_str": "Sin datos locales",
    }
    if not os.path.isdir(cache_dir):
        return res

    total_bytes = 0
    max_mtime = 0.0
    catalogos_set = {"_catalogo_medellin.json", "_indice_veredas.json", "_catalogo_cuencas.json"}
    sql_stems = set()

    try:
        for fn in os.listdir(cache_dir):
            if fn.endswith(".tmp"):
                continue
            fp = os.path.join(cache_dir, fn)
            if not os.path.isfile(fp):
                continue
            sz = os.path.getsize(fp)
            if sz <= 20:
                continue
            total_bytes += sz
            res["total_archivos"] += 1
            mt = os.path.getmtime(fp)
            if mt > max_mtime:
                max_mtime = mt

            low = fn.lower()
            if low in catalogos_set:
                res["n_catalogos"] += 1
            elif low.startswith("sql_") and (low.endswith(".parquet") or low.endswith(".geojson.gz")):
                stem = low.replace(".geojson.gz", "").replace(".parquet", "")
                sql_stems.add(stem)
            elif low == "dane_poblacion_1985_2042_norm.parquet":
                res["tiene_dane"] = True
            elif low == "cuencas_mpios_proporcion.csv":
                res["tiene_proporciones"] = True
            elif low.endswith(".geojson"):
                res["n_poligonos"] += 1

        res["n_capas_base"] = len(sql_stems)
        res["tamano_mb"] = round(total_bytes / (1024.0 * 1024.0), 2)
        res["activo"] = (res["n_capas_base"] > 0 or res["n_catalogos"] > 0 or res["tiene_dane"] or res["n_poligonos"] > 0)
        if max_mtime > 0:
            from datetime import datetime
            res["ultimo_refresco_str"] = datetime.fromtimestamp(max_mtime).strftime("%Y-%m-%d %H:%M")
    except Exception:
        pass

    return res


def refrescar_caches_locales_controlado(
    cache_dir: str = CACHE_DIR_DEFAULT,
    incluir_capas_base: bool = False,
    incluir_demografia: bool = False,
    timeout_s: int = 45,
) -> Dict[str, Any]:
    """
    Actualiza de forma segura los cachés locales en disco SIN borrar archivos previos:
    cada recurso se escribe en `.tmp` y solo reemplaza al archivo existente si la
    descarga desde Supabase/PostGIS tiene éxito y retorna datos no vacíos.
    """
    ok_items: List[str] = []
    fail_items: List[str] = []
    t0 = time.time()

    def _mt(path_f: str) -> float:
        return os.path.getmtime(path_f) if os.path.isfile(path_f) else 0.0

    # 1) Catálogos ligeros (~150 KB en total) — verifica mtime real para distinguir descarga nueva vs. respaldo intacto
    p_med = os.path.join(cache_dir, "_catalogo_medellin.json")
    mt_med0 = _mt(p_med)
    try:
        b, c = listar_catalogo_medellin_rapido(cache_dir=cache_dir, timeout_s=10, forzar_refresco=True)
        if (b or c) and (_mt(p_med) > mt_med0):
            ok_items.append(f"Medellín ({len(b)}b/{len(c)}c)")
        else:
            fail_items.append("Medellín")
    except Exception:
        fail_items.append("Medellín")

    p_ver = os.path.join(cache_dir, "_indice_veredas.json")
    mt_ver0 = _mt(p_ver)
    try:
        dv = listar_indice_veredas_rapido(cache_dir=cache_dir, timeout_s=15, forzar_refresco=True)
        if dv is not None and not dv.empty and (_mt(p_ver) > mt_ver0):
            ok_items.append(f"Veredas ({len(dv):,})")
        else:
            fail_items.append("Veredas")
    except Exception:
        fail_items.append("Veredas")

    p_cue = os.path.join(cache_dir, "_catalogo_cuencas.json")
    mt_cue0 = _mt(p_cue)
    try:
        dc = listar_catalogo_cuencas_rapido(cache_dir=cache_dir, timeout_s=15, forzar_refresco=True)
        if dc is not None and not dc.empty and (_mt(p_cue) > mt_cue0):
            ok_items.append(f"Cuencas cat. ({len(dc):,})")
        else:
            fail_items.append("Cuencas cat.")
    except Exception:
        fail_items.append("Cuencas cat.")

    # 2) Capas Base PostGIS (opcional)
    if incluir_capas_base:
        for nom, q, gc in CAPAS_BASE_SQL_OFICIALES:
            p_pq, p_gz = _ruta_cache_sql_base(q, geom_col=gc, cache_dir=cache_dir)
            mt_s0 = max(_mt(p_pq), _mt(p_gz))
            try:
                g = cargar_sql_postgis_con_cache_disco(
                    q, geom_col=gc, cache_dir=cache_dir, timeout_s=timeout_s, forzar_refresco=True
                )
                if g is not None and not g.empty and (max(_mt(p_pq), _mt(p_gz)) > mt_s0):
                    ok_items.append(f"{nom} ({len(g):,})")
                else:
                    fail_items.append(nom)
            except Exception:
                fail_items.append(nom)

    # 3) Demografía DANE + Proporciones (opcional — se fuerza moviendo mtime solo si descarga OK)
    if incluir_demografia:
        try:
            import requests
            from io import BytesIO
            import pandas as pd

            url_pq = "https://ldunpssoxvifemoyeuac.supabase.co/storage/v1/object/public/sihcli_maestros/Poblacion_Colombia_1985_2042_Optimizado.parquet"
            r_pq = requests.get(url_pq, timeout=30)
            if r_pq.status_code == 200 and len(r_pq.content) > 1024:
                p_norm = os.path.join(cache_dir, "dane_poblacion_1985_2042_norm.parquet")
                # Re-usar normalización de demografia_tools si está disponible
                try:
                    from modules.utils import normalizar_texto as _nt
                except Exception:
                    _nt = lambda x: str(x).lower().strip()
                df = pd.read_parquet(BytesIO(r_pq.content))
                cols_b = {"DPNOM": "depto_nom", "DPMP": "municipio", "AÑO": "año", "AREA_GEOGRAFICA": "area_geografica"}
                for co in list(df.columns):
                    cu = str(co).strip().upper()
                    if cu in cols_b:
                        df = df.rename(columns={co: cols_b[cu]})
                df.columns = df.columns.str.lower()
                if "depto_nom" in df.columns:
                    df["dpto_norm"] = df["depto_nom"].map({v: _nt(v) for v in df["depto_nom"].dropna().unique()}).fillna("")
                if "municipio" in df.columns:
                    df["mun_norm"] = df["municipio"].map({v: _nt(v) for v in df["municipio"].dropna().unique()}).fillna("")
                if "area_geografica" in df.columns:
                    def _cl(x: Any) -> str:
                        s = str(x).lower()
                        if "cabecera" in s or "urban" in s: return "urbana"
                        if "rural" in s or "centros" in s or "resto" in s: return "rural"
                        return "total"
                    df["area_geografica"] = df["area_geografica"].map({v: _cl(v) for v in df["area_geografica"].dropna().unique()}).fillna("total")
                tmp_p = p_norm + ".tmp"
                df.to_parquet(tmp_p, compression="snappy", index=False)
                os.replace(tmp_p, p_norm)
                ok_items.append(f"DANE ({len(df):,})")
            else:
                fail_items.append("DANE")
        except Exception:
            fail_items.append("DANE")

    return {
        "ok": ok_items,
        "fail": fail_items,
        "duracion_s": round(time.time() - t0, 1),
    }


def renderizar_indicador_offline_sidebar() -> None:
    """
    Renderiza en `st.sidebar` un indicador discreto del Modo Offline-First y controles
    separados para:
      1) Refrescar cachés locales de forma controlada (sin borrar el disco).
      2) Limpiar solo la sesión RAM de Streamlit (conservando `.cache_aleph_poligonos/`).
    """
    import streamlit as st

    info = obtener_resumen_cache_disco()
    if info["activo"]:
        partes_lbl = []
        if info["n_capas_base"]:
            partes_lbl.append(f"{info['n_capas_base']} base")
        if info["n_catalogos"]:
            partes_lbl.append(f"{info['n_catalogos']} cat.")
        if info["tiene_dane"]:
            partes_lbl.append("DANE")
        resumen_corto = " + ".join(partes_lbl) if partes_lbl else f"{info['n_poligonos']} polígonos"
        titulo_exp = f"🟢 Offline-First · {resumen_corto} ({info['tamano_mb']:.1f} MB)"
    else:
        titulo_exp = "🟡 Modo En Línea · Sin caché local"

    with st.sidebar.expander(titulo_exp, expanded=False):
        st.caption(
            f"Caché SSD persistente (`.cache_aleph_poligonos/`) · Última act.: **{info['ultimo_refresco_str']}**"
        )
        c_m1, c_m2 = st.columns(2)
        c_m1.markdown(
            f"<div style='font-size:0.76rem;line-height:1.45;'>"
            f"• Capas base SQL: <b>{info['n_capas_base']}/4</b><br>"
            f"• Catálogos Aleph: <b>{info['n_catalogos']}/3</b></div>",
            unsafe_allow_html=True,
        )
        c_m2.markdown(
            f"<div style='font-size:0.76rem;line-height:1.45;'>"
            f"• Demografía DANE: <b>{'✅' if info['tiene_dane'] else '⏳'}</b><br>"
            f"• Polígonos SSD: <b>{info['n_poligonos']}</b></div>",
            unsafe_allow_html=True,
        )

        inc_base = st.checkbox(
            "Incluir capas base SQL (estaciones, mpios, cuencas, predios) y DANE",
            value=False,
            key="aleph_chk_refresh_base",
            help="Solo márcalo si tienes buena señal: vuelve a sincronizar desde PostGIS/Storage y reemplaza cada archivo únicamente si la descarga termina bien.",
        )

        if st.button(
            "🔄 Refrescar Cachés Locales",
            width="stretch",
            key="btn_refresh_caches_locales_aleph",
            help="Sincroniza catálogos (y opcionalmente capas base) desde Supabase sin borrar tus archivos del disco si falla la conexión.",
        ):
            with st.spinner("Sincronizando cachés locales (sin borrar respaldo en disco)..."):
                rep = refrescar_caches_locales_controlado(
                    incluir_capas_base=bool(inc_base),
                    incluir_demografia=bool(inc_base),
                )
            if rep["ok"]:
                st.cache_data.clear()
                st.success(f"✅ Actualizado ({rep['duracion_s']}s): {', '.join(rep['ok'])}")
            if rep["fail"]:
                st.warning(f"⚠️ Conservados desde disco (sin red): {', '.join(rep['fail'])}")
            if rep["ok"]:
                st.rerun()

        if st.button(
            "🧹 Purgar Sesión RAM (conserva disco)",
            width="stretch",
            key="btn_purga_global_aleph",
            help="Reinicia las variables en RAM y caché volátil de Streamlit manteniendo intactos los archivos .parquet/.json del disco.",
        ):
            st.session_state.clear()
            st.cache_data.clear()
            st.rerun()
