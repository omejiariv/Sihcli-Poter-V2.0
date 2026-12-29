# frontend/modules/aleph_fast_loader.py
"""
Cargador Ultrarrápido Universal de Polígonos para El Aleph (SIHCLI-POTER v2).

Resuelve el cuello de botella del "Paracaídas Cartográfico" en TODAS las páginas
cuando la señal de internet es lenta o inestable:
  1. Caché local en disco (`.cache_aleph_poligonos/`, 0 bytes red, < 0.01 s).
  2. Consulta quirúrgica de 1 solo polígono en Supabase PostGIS (~15 KB, < 0.6 s)
     con `statement_timeout` estricto para no congelar nunca el navegador:
       - Cuencas IDEAM (`AH`, `ZH`, `SZH`, `NSS1`, `NSS2`, `NSS3`) -> `public.cuencas`
       - Unidades político-administrativas (`depto`, `subregion`, `car`, `mpio`,
         `comuna_med`, `correg_med`, `barrio_med`, `vereda_med`) -> `public.territorio_unidades`
       - Veredas departamentales de Antioquia -> `public.veredas_geometria` (respaldo)
  3. Evita descargar `TerritorioMaestro.geojson` (138 MB) o `load_and_process_all_data()`.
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
    "el santuario": "EL SANTUARIO",
    "santuario": "EL SANTUARIO",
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

    # 2) Búsqueda por nombre exacto si no tenía código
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
    """Respaldo ultrarrápido contra `public.veredas_geometria` para Veredas de Antioquia."""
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
    # Formatos comunes: "Vereda (Municipio)" o "Vereda - Municipio" o "Vereda (codigo)"
    nom_ver_cand = _sin_parentesis(raw_s).split(" - ")[0].strip()

    # 1) Si el paréntesis parece un código numérico, buscar por código exacto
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

    # 2) Buscar por nombre de vereda (+ municipio si venía en paréntesis o tras guion)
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
    """
    Resuelve el polígono exacto de la unidad seleccionada en El Aleph en <0.5 s:
      1. Caché local en disco (`.cache_aleph_poligonos/`, 0 bytes red).
      2. Consulta quirúrgica de 1 polígono en Supabase PostGIS
         (`public.cuencas`, `public.territorio_unidades` o `public.veredas_geometria`).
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
    """
    Helper de 1 línea para cualquier página de SIHCLI-POTER:
      - Invalida `gdf_actual` si el usuario cambió de territorio en El Aleph.
      - Si está vacío, lo resuelve en <0.5 s desde caché en disco o PostGIS
        y actualiza `session_state['aleph_poligono']` + firma `_aleph_fast_sig`.
    """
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
) -> Tuple[Dict[str, Dict[str, str]], Dict[str, List[Dict[str, str]]]]:
    """
    Obtiene los catálogos de Barrios y Comunas/Corregimientos de Medellín en <0.2 s (~8 KB)
    sin descargar `TerritorioMaestro.geojson` (138 MB):
      1. Caché local en disco (`.cache_aleph_poligonos/_catalogo_medellin.json`, 0 bytes red).
      2. Consulta ligera solo de atributos (`nombre`, `codigo`, `nivel`) en `public.territorio_unidades`.
    Retorna `(dict_barrios, dict_comunas)` ordenados alfabéticamente, compatibles con `selectors.py`.
    """
    os.makedirs(cache_dir, exist_ok=True)
    cache_path = os.path.join(cache_dir, "_catalogo_medellin.json")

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
                with open(cache_path, "w", encoding="utf-8") as f:
                    json.dump({"barrios": barrios, "comunas": comunas}, f, ensure_ascii=False)
            except Exception:
                pass
            return barrios, comunas
    except Exception:
        pass

    return {}, {}


_MEM_CACHE_CATALOGOS: Dict[str, Any] = {}


def listar_indice_veredas_rapido(
    cache_dir: str = CACHE_DIR_DEFAULT,
    timeout_s: int = 12,
) -> Any:
    """
    Carga el índice de Veredas de Antioquia (`nomb_mpio`, `nombre_ver`) en 1 sola consulta
    y lo persiste en disco (`.cache_aleph_poligonos/_indice_veredas.json`) para cargas
    instantáneas (<0.01 s) incluso sin internet. NUNCA cachea resultados vacíos.
    """
    import pandas as pd

    mem_hit = _MEM_CACHE_CATALOGOS.get("veredas")
    if isinstance(mem_hit, pd.DataFrame) and not mem_hit.empty:
        return mem_hit

    os.makedirs(cache_dir, exist_ok=True)
    cache_path = os.path.join(cache_dir, "_indice_veredas.json")

    # 1) Caché local en disco (0 bytes de red)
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

    # 2) Consulta directa en 1 solo viaje SQL a Supabase PostGIS (`veredas_geometria` -> fallback `veredas_poblacion`)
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
                        f'AND TRIM(CAST("{c_m}" AS TEXT)) <> \'\' AND TRIM(CAST("{c_v}" AS TEXT)) <> \'\' '
                        f'ORDER BY 1, 2'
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
            with open(cache_path, "w", encoding="utf-8") as f:
                json.dump(filas_ok, f, ensure_ascii=False)
        except Exception:
            pass
        return df_out

    return pd.DataFrame()


def listar_catalogo_cuencas_rapido(
    cache_dir: str = CACHE_DIR_DEFAULT,
    timeout_s: int = 12,
) -> Any:
    """
    Carga el catálogo de atributos de `public.cuencas` (`nomah..nss3`, sin geometrías)
    en 1 sola consulta SQL y lo guarda en disco (`.cache_aleph_poligonos/_catalogo_cuencas.json`)
    para que el selector de cuencas abra al instante incluso sin internet.
    """
    import pandas as pd

    mem_hit = _MEM_CACHE_CATALOGOS.get("cuencas")
    if isinstance(mem_hit, pd.DataFrame) and not mem_hit.empty:
        return mem_hit

    os.makedirs(cache_dir, exist_ok=True)
    cache_path = os.path.join(cache_dir, "_catalogo_cuencas.json")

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
                    with open(cache_path, "w", encoding="utf-8") as f:
                        json.dump(recs, f, ensure_ascii=False)
                except Exception:
                    pass
                return df_out
    except Exception:
        pass

    return pd.DataFrame()


def _ruta_cache_sql_base(clave_sql: str, geom_col: str = "geometry", cache_dir: str = CACHE_DIR_DEFAULT) -> Tuple[str, str]:
    """Devuelve `(ruta_parquet, ruta_geojson_gz)` deterministas dentro de `.cache_aleph_poligonos/`."""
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
    """
    Lee una capa espacial SQL desde el caché local en disco (`.parquet` Snappy o `.geojson.gz`).
    Retorna `None` si no existe o expiró (salvo `permitir_expirado=True` como paracaídas offline).
    """
    import gzip
    import time

    p_pq, p_gz = _ruta_cache_sql_base(clave_sql, geom_col=geom_col, cache_dir=cache_dir)
    max_age_s = float(max(0.01, ttl_dias)) * 86400.0
    ahora = time.time()

    # 1) Preferir GeoParquet (Snappy — ultra rápido ~0.05 s)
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

    # 2) Respaldo GeoJSON comprimido (`.geojson.gz`, 0 dependencias externas)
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
    """
    Guarda un GeoDataFrame no vacío en disco (`.parquet` Snappy con respaldo automático
    `.geojson.gz`) usando escritura atómica (`.tmp` -> `os.replace`) para no corromper
    archivos si se interrumpe Streamlit.
    """
    import gzip

    if gdf is None or getattr(gdf, "empty", True):
        return None

    p_pq, p_gz = _ruta_cache_sql_base(clave_sql, geom_col=geom_col, cache_dir=cache_dir)
    g_save = gdf.copy()
    if g_save.crs is None:
        g_save = g_save.set_crs(epsg=4326)

    # Sanitizar columnas de objetos complejos (dict/list/Decimal) para compatibilidad Arrow/JSON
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

    # 1) Intentar GeoParquet Snappy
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

    # 2) Respaldo seguro GeoJSON.gz (sin depender de pyarrow ni fiona)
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


def cargar_sql_postgis_con_cache_disco(
    query_sql: str,
    geom_col: str = "geometry",
    cache_dir: str = CACHE_DIR_DEFAULT,
    ttl_dias: float = 7.0,
    timeout_s: int = 45,
) -> Optional[gpd.GeoDataFrame]:
    """
    Ejecuta una consulta espacial `SELECT ...` en PostGIS con caché persistente en disco:
      1. Si existe caché local vigente (`<= ttl_dias`), lo lee en <0.1 s (0 bytes de red).
      2. Si no existe, ejecuta `gpd.read_postgis` con `statement_timeout` estricto y lo guarda
         en `.cache_aleph_poligonos/sql_*.parquet` (o `.geojson.gz`).
      3. Si la red falla o agota tiempo, intenta servir caché expirado local (modo offline).
    """
    gdf_hit = leer_cache_sql_disco(query_sql, geom_col=geom_col, cache_dir=cache_dir, ttl_dias=ttl_dias, permitir_expirado=False)
    if gdf_hit is not None and not gdf_hit.empty:
        return gdf_hit

    try:
        from sqlalchemy import text
        from modules.db_manager import get_engine

        engine = get_engine()
        if engine is not None:
            with engine.begin() as conn:
                conn.execute(text(f"SET LOCAL statement_timeout = '{int(max(10, timeout_s))}s'"))
                gdf_res = gpd.read_postgis(text(str(query_sql)), conn, geom_col=geom_col)
            if gdf_res is not None and not gdf_res.empty:
                if gdf_res.crs is None:
                    gdf_res = gdf_res.set_crs(epsg=4326)
                guardar_cache_sql_disco(gdf_res, query_sql, geom_col=geom_col, cache_dir=cache_dir)
                return gdf_res
    except Exception:
        pass

    # Respaldo offline si había una copia local anterior expirada
    return leer_cache_sql_disco(query_sql, geom_col=geom_col, cache_dir=cache_dir, ttl_dias=ttl_dias, permitir_expirado=True)
