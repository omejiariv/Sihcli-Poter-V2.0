# frontend/modules/fractal_sbn_bridge.py
"""
Puente Hidro-Geológico Fases 7C/7D -> Portafolio Arcoíris (6E) y Toma de Decisiones (09).
(v2 — DFI: Mapa base OpenStreetMap sin API Key, decodificación real de `predios_catastro`
(`mz_igac`, `predios`, `municipio` -> nombre DANE) y Score dinámico normalizado para modo 7C-only).

Conecta automáticamente los hallazgos biofísicos generados en `04_🍃_Biodiversidad.py`
(Fase 7C: k_sn, knickpoints y discordancias morfo-litológicas; Fase 7D: humedales HAND+TWI,
recarga prioritaria GWP >= 65 y manantiales) con:
  1. **Portafolio Arcoíris (6E)** (`fractal_rainbow_portfolio.py`): enriquece la
     Síntesis Ejecutiva y la ficha HTML->PDF con evidencia subterránea y tectónica.
  2. **Toma de Decisiones (09)** (`09_🧠_Toma_de_Decisiones.py`): cruza espacialmente
     en EPSG:3116 (MAGNA-SIRGAS Colombia) las zonas de recarga GWP, humedales HAND+TWI
     y alertas 7C contra `public.predios_catastro` (elegibles nuevos) y `public.predios`
     (ya intervenidos por CuencaVerde), generando un ranking compuesto SbN/PSA (0–100),
     mapa interactivo con leyenda Leaflet nativa, Excel (.xlsx), GeoJSON y Reporte
     Ejecutivo autocontenido HTML -> PDF (CSS inline, SVG nativo, @media print A4).

Persistencia dual: `st.session_state["sihcli_puente_7cd"]` + archivo atómico en disco
`.cache_aleph_poligonos/_puente_7cd_activo.json` para sobrevivir cambios de página y reinicios.
"""

from __future__ import annotations

import html
import io
import json
import math
import os
import re
import unicodedata
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import geopandas as gpd
import numpy as np
import pandas as pd
from shapely.geometry import Point, box

CACHE_DIR_DEFAULT = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    ".cache_aleph_poligonos",
)
BRIDGE_DISK_FILENAME = "_puente_7cd_activo.json"
SESSION_KEY = "sihcli_puente_7cd"


def _esc(val: Any) -> str:
    return html.escape(str("" if val is None else val))


def _norm_txt(val: Any) -> str:
    s = str(val or "").strip().lower()
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("utf-8")
    return re.sub(r"\s+", " ", s).strip()


def _safe_float(val: Any, default: float = 0.0) -> float:
    try:
        fv = float(val)
        return default if (math.isnan(fv) or math.isinf(fv)) else fv
    except Exception:
        return default


def _bridge_disk_path(cache_dir: str = CACHE_DIR_DEFAULT) -> str:
    os.makedirs(cache_dir, exist_ok=True)
    return os.path.join(cache_dir, BRIDGE_DISK_FILENAME)


def _leer_puente_disco(cache_dir: str = CACHE_DIR_DEFAULT) -> Dict[str, Any]:
    path = _bridge_disk_path(cache_dir=cache_dir)
    try:
        if os.path.isfile(path) and os.path.getsize(path) > 20:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


def _guardar_puente_disco(payload: Dict[str, Any], cache_dir: str = CACHE_DIR_DEFAULT) -> None:
    path = _bridge_disk_path(cache_dir=cache_dir)
    try:
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False)
        os.replace(tmp, path)
    except Exception:
        try:
            if os.path.isfile(path + ".tmp"):
                os.remove(path + ".tmp")
        except Exception:
            pass


def _normalizar_geojson_dict(gj: Any) -> Optional[Dict[str, Any]]:
    if gj is None:
        return None
    if isinstance(gj, str):
        try:
            gj = json.loads(gj)
        except Exception:
            return None
    if isinstance(gj, dict) and gj.get("type") == "FeatureCollection":
        feats = gj.get("features") or []
        return {"type": "FeatureCollection", "features": feats} if feats else None
    return None


def _geojson_a_gdf(gj: Any) -> gpd.GeoDataFrame:
    fc = _normalizar_geojson_dict(gj)
    if not fc or not fc.get("features"):
        return gpd.GeoDataFrame(geometry=[], crs="EPSG:4326")
    try:
        gdf = gpd.GeoDataFrame.from_features(fc["features"], crs="EPSG:4326")
        if gdf is not None and not gdf.empty:
            gdf = gdf[gdf.geometry.notna() & (~gdf.geometry.is_empty)].copy()
            return gdf
    except Exception:
        pass
    return gpd.GeoDataFrame(geometry=[], crs="EPSG:4326")


def _cargar_mapa_codigos_mpio(cache_dir: str = CACHE_DIR_DEFAULT) -> Dict[str, str]:
    """
    Construye un diccionario rápido {codigo_3_o_5_digitos -> Nombre Municipio}
    desde el caché local SSD de `municipios` (0 bytes de red).
    """
    mapa: Dict[str, str] = {}
    try:
        from modules.aleph_fast_loader import leer_cache_sql_disco
        g_mp = leer_cache_sql_disco("SELECT * FROM municipios", geom_col="geometry", cache_dir=cache_dir, permitir_expirado=True)
        if g_mp is not None and not g_mp.empty:
            cols_l = [c for c in g_mp.columns if c.lower() != "geometry"]
            c_nom = next((c for c in cols_l if c.lower() in ("mpio_cnmbr", "municipio", "nomb_mpio", "nom_mpio", "nombre", "nom_muni")), None)
            c_cod = next((c for c in cols_l if c != c_nom and c.lower() in ("mpio_cdpmp", "codigo_dane", "cod_dane", "cod_mpio", "mpio_ccdgo", "codigo")), None)
            if c_nom and c_cod:
                for cod, nom in zip(g_mp[c_cod], g_mp[c_nom]):
                    cs = re.sub(r"\D", "", str(cod or ""))
                    ns = str(nom or "").strip()
                    if cs and ns:
                        mapa[cs] = ns
                        if len(cs) == 5 and cs.startswith("05"):
                            mapa[cs[2:]] = ns
                            mapa[str(int(cs[2:]))] = ns
                        elif len(cs) == 3:
                            mapa["05" + cs] = ns
                            mapa[str(int(cs))] = ns
    except Exception:
        pass
    return mapa


# ==============================================================================
# 1. PUBLICACIÓN Y LECTURA DEL ESTADO COMPARTIDO (RAM + DISCO)
# ==============================================================================
def publicar_en_puente_7c(
    session_state: Any,
    res_7c: Dict[str, Any],
    nombre_territorio: str,
    cache_dir: str = CACHE_DIR_DEFAULT,
) -> Dict[str, Any]:
    """Extrae el resumen ligero y georreferenciado de Fase 7C y lo publica en RAM + SSD."""
    if not isinstance(res_7c, dict):
        return {}

    ksn_blk = res_7c.get("ksn") or {}
    sk = ksn_blk.get("stats_ksn") or {}
    kps_raw = ksn_blk.get("knickpoints") or []
    kps_clean: List[Dict[str, Any]] = []
    for kp in kps_raw[:80]:
        if isinstance(kp, dict):
            lat = _safe_float(kp.get("lat"), float("nan"))
            lon = _safe_float(kp.get("lon"), float("nan"))
            if not (math.isnan(lat) or math.isnan(lon)):
                kps_clean.append({
                    "lat": round(lat, 6),
                    "lon": round(lon, 6),
                    "ksn": round(_safe_float(kp.get("ksn")), 1),
                    "elev_m": round(_safe_float(kp.get("elev_m") or kp.get("z_m")), 1),
                })

    mf = res_7c.get("multifractal") or {}
    cc = res_7c.get("cicatrices") or {}
    gg = res_7c.get("geologia") or {}

    n_disc = int(_safe_float(gg.get("n_discordancias") or gg.get("n_anomalias"), 0))
    if n_disc == 0 and isinstance(gg.get("discordancias"), list):
        n_disc = len(gg.get("discordancias"))
    if n_disc == 0 and isinstance(gg.get("df_unidades"), pd.DataFrame) and not gg["df_unidades"].empty:
        df_u = gg["df_unidades"]
        col_al = next((c for c in df_u.columns if "discord" in c.lower() or "anomal" in c.lower()), None)
        if col_al:
            n_disc = int(df_u[col_al].astype(str).str.contains("sí|si|alta|discord|anomal", case=False, na=False).sum())

    paquete_7c = {
        "territorio": str(nombre_territorio or "").strip(),
        "territorio_norm": _norm_txt(nombre_territorio),
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "ksn_mediano": round(_safe_float(sk.get("ksn_mediano")), 1),
        "ksn_p90": round(_safe_float(sk.get("ksn_p90")), 1),
        "ksn_max": round(_safe_float(sk.get("ksn_max")), 1),
        "n_knickpoints": int(_safe_float(sk.get("n_knickpoints"), len(kps_clean))),
        "knickpoints": kps_clean,
        "delta_alpha": round(_safe_float(mf.get("delta_alpha") or mf.get("ancho_espectro")), 3),
        "n_cicatrices": int(_safe_float(cc.get("n_cicatrices") or cc.get("n_eventos"), 0)),
        "area_cicatrices_ha": round(_safe_float(cc.get("area_cicatrices_ha") or cc.get("area_extrema_ha")), 2),
        "n_discordancias": n_disc,
        "resumen_geologia": str(gg.get("resumen") or gg.get("diagnostico") or "")[:320],
        "bbox_wgs84": list(res_7c.get("bbox_wgs84") or []),
    }

    estado = cargar_estado_puente_7cd(session_state, cache_dir=cache_dir)
    if estado.get("territorio_norm") and estado.get("territorio_norm") != paquete_7c["territorio_norm"]:
        estado = {}
    estado["territorio"] = paquete_7c["territorio"]
    estado["territorio_norm"] = paquete_7c["territorio_norm"]
    estado["actualizado_en"] = paquete_7c["timestamp"]
    estado["fase_7c"] = paquete_7c

    if session_state is not None:
        session_state[SESSION_KEY] = estado
    _guardar_puente_disco(estado, cache_dir=cache_dir)
    return estado


def publicar_en_puente_7d(
    session_state: Any,
    res_gw: Dict[str, Any],
    nombre_territorio: str,
    cache_dir: str = CACHE_DIR_DEFAULT,
) -> Dict[str, Any]:
    """Extrae polígonos GeoJSON (GWP recarga, Humedales HAND+TWI) y manantiales de Fase 7D a RAM + SSD."""
    if not isinstance(res_gw, dict):
        return {}

    sh = res_gw.get("stats_hand_humedales") or {}
    sg = res_gw.get("stats_acuiferos_gwp") or {}
    mans_raw = res_gw.get("manantiales") or []
    mans_clean: List[Dict[str, Any]] = []
    for mn in mans_raw[:120]:
        if isinstance(mn, dict):
            lat = _safe_float(mn.get("lat"), float("nan"))
            lon = _safe_float(mn.get("lon"), float("nan"))
            if not (math.isnan(lat) or math.isnan(lon)):
                mans_clean.append({
                    "lat": round(lat, 6),
                    "lon": round(lon, 6),
                    "gwp": round(_safe_float(mn.get("gwp_score") or mn.get("gwp")), 1),
                    "hand_m": round(_safe_float(mn.get("hand_m")), 1),
                    "twi": round(_safe_float(mn.get("twi")), 2),
                })

    zh = res_gw.get("zonas_hidrogeologicas") or {}
    zh_cobertura_pct = round(_safe_float(zh.get("cobertura_pct")), 1) if isinstance(zh, dict) else 0.0

    paquete_7d = {
        "territorio": str(nombre_territorio or "").strip(),
        "territorio_norm": _norm_txt(nombre_territorio),
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "umbral_gwp_alto": round(_safe_float(sg.get("umbral_gwp_alto"), 65.0), 1),
        "gwp_medio": round(_safe_float(sg.get("gwp_medio")), 1),
        "gwp_p90": round(_safe_float(sg.get("gwp_p90")), 1),
        "area_recarga_prioritaria_ha": round(_safe_float(sg.get("area_recarga_prioritaria_ha")), 2),
        "pct_recarga_prioritaria": round(_safe_float(sg.get("pct_recarga_prioritaria")), 2),
        "area_humedal_alta_ha": round(_safe_float(sh.get("area_humedal_alta_ha")), 2),
        "area_criptohumedal_ha": round(_safe_float(sh.get("area_criptohumedal_ha")), 2),
        "area_humedal_total_ha": round(_safe_float(sh.get("area_humedal_total_ha")), 2),
        "pct_humedal_total": round(_safe_float(sh.get("pct_humedal_total")), 2),
        "n_parches_humedal": int(_safe_float(sh.get("n_parches_humedal"), 0)),
        "n_manantiales": int(_safe_float(sg.get("n_manantiales_candidatos"), len(mans_clean))),
        "manantiales": mans_clean,
        "cobertura_hidrogeo_pct": zh_cobertura_pct,
        "geojson_humedales": _normalizar_geojson_dict(res_gw.get("geojson_humedales")),
        "geojson_recarga_acuiferos": _normalizar_geojson_dict(res_gw.get("geojson_recarga_acuiferos")),
        "bbox_wgs84": list(res_gw.get("bbox_wgs84") or []),
    }

    estado = cargar_estado_puente_7cd(session_state, cache_dir=cache_dir)
    if estado.get("territorio_norm") and estado.get("territorio_norm") != paquete_7d["territorio_norm"]:
        estado = {}
    estado["territorio"] = paquete_7d["territorio"]
    estado["territorio_norm"] = paquete_7d["territorio_norm"]
    estado["actualizado_en"] = paquete_7d["timestamp"]
    estado["fase_7d"] = paquete_7d

    if session_state is not None:
        session_state[SESSION_KEY] = estado
    _guardar_puente_disco(estado, cache_dir=cache_dir)
    return estado


def cargar_estado_puente_7cd(
    session_state: Any = None,
    nombre_territorio_actual: str = "",
    cache_dir: str = CACHE_DIR_DEFAULT,
) -> Dict[str, Any]:
    """Recupera el puente 7C/7D desde RAM o desde disco SSD, verificando coincidencia territorial."""
    estado = None
    if session_state is not None and isinstance(session_state.get(SESSION_KEY), dict) and session_state.get(SESSION_KEY):
        estado = dict(session_state[SESSION_KEY])
    else:
        estado = _leer_puente_disco(cache_dir=cache_dir)
        if estado and session_state is not None:
            session_state[SESSION_KEY] = estado

    if not estado:
        return {}

    if nombre_territorio_actual:
        n_act = _norm_txt(nombre_territorio_actual)
        n_p = str(estado.get("territorio_norm") or _norm_txt(estado.get("territorio")))
        estado["coincide_territorio"] = bool(n_act and n_p and (n_act == n_p or n_act in n_p or n_p in n_act))
    else:
        estado["coincide_territorio"] = True
    return estado


# ==============================================================================
# 2. EXTRACCIÓN ESPACIAL RÁPIDA DE PREDIOS (POSTGIS BBOX + CACHÉ DISCO)
# ==============================================================================
def _extraer_predios_bbox_postgis(
    tabla: str,
    bbox_4326: Tuple[float, float, float, float],
    timeout_s: int = 25,
) -> gpd.GeoDataFrame:
    """Consulta únicamente los predios que intersectan el bbox de la unidad (evita bajar toda la tabla)."""
    try:
        from sqlalchemy import text
        from modules.db_manager import get_engine

        engine = get_engine()
        if engine is None:
            return gpd.GeoDataFrame(geometry=[], crs="EPSG:4326")

        lon_min, lat_min, lon_max, lat_max = [float(x) for x in bbox_4326]
        with engine.begin() as conn:
            conn.execute(text(f"SET LOCAL statement_timeout = '{int(max(8, timeout_s))}s'"))
            if not bool(conn.execute(text(f"SELECT to_regclass('public.{tabla}') IS NOT NULL")).scalar()):
                return gpd.GeoDataFrame(geometry=[], crs="EPSG:4326")

            cols_info = conn.execute(
                text(
                    "SELECT column_name, data_type, udt_name "
                    "FROM information_schema.columns "
                    "WHERE table_schema = 'public' AND table_name = :tb"
                ),
                {"tb": tabla},
            ).fetchall()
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
                return gpd.GeoDataFrame(geometry=[], crs="EPSG:4326")

            pref = ""
            for sch in ("public", "extensions"):
                ok = conn.execute(
                    text(
                        "SELECT 1 FROM pg_proc p JOIN pg_namespace n ON p.pronamespace = n.oid "
                        "WHERE n.nspname = :sch AND p.proname = 'st_intersects' LIMIT 1"
                    ),
                    {"sch": sch},
                ).scalar()
                if ok:
                    pref = f"{sch}."
                    break

            g_id = f'"{gcol}"'
            g_4326 = (
                f"CASE WHEN {pref}ST_SRID({g_id}) IN (0, 4326) "
                f"THEN {pref}ST_SetSRID({g_id}, 4326) "
                f"ELSE {pref}ST_Transform({g_id}, 4326) END"
            )
            env = f"{pref}ST_MakeEnvelope(:xmin, :ymin, :xmax, :ymax, 4326)"
            sel_attrs = ", ".join(f'"{c}"' for c in attrs if c.lower() != "geometry")
            sel_all = f'{sel_attrs}, {g_4326} AS "geometry"' if sel_attrs else f'{g_4326} AS "geometry"'

            q = text(
                f'SELECT {sel_all} FROM public."{tabla}" '
                f'WHERE {g_id} IS NOT NULL AND {pref}ST_Intersects({g_4326}, {env}) '
                f'LIMIT 3500'
            )
            gdf = gpd.read_postgis(
                q,
                conn,
                geom_col="geometry",
                params={"xmin": lon_min, "ymin": lat_min, "xmax": lon_max, "ymax": lat_max},
            )
            if gdf is not None and not gdf.empty:
                if gdf.crs is None:
                    gdf = gdf.set_crs(epsg=4326)
                return gdf
    except Exception:
        pass
    return gpd.GeoDataFrame(geometry=[], crs="EPSG:4326")


def _detectar_columna(df: pd.DataFrame, candidatas: Tuple[str, ...]) -> Optional[str]:
    cmap = {str(c).lower(): str(c) for c in df.columns}
    for k in candidatas:
        if k in cmap:
            return cmap[k]
    for k in candidatas:
        for cl, orig in cmap.items():
            if k in cl:
                return orig
    return None


# ==============================================================================
# 3. MOTOR DE CRUCE ESPACIAL 7C/7D -> PREDIOS ELEGIBLES SbN / PSA (EPSG:3116)
# ==============================================================================
def cruzar_puente_7cd_con_predios(
    puente: Dict[str, Any],
    gdf_poligono: Optional[gpd.GeoDataFrame] = None,
    gdf_catastro: Optional[gpd.GeoDataFrame] = None,
    gdf_ejecutados: Optional[gpd.GeoDataFrame] = None,
    radio_manantial_m: float = 200.0,
    radio_kp_m: float = 250.0,
    mapa_mpios: Optional[Dict[str, str]] = None,
) -> Tuple[pd.DataFrame, gpd.GeoDataFrame, Dict[str, Any]]:
    """
    Cruza las zonas prioritarias de Fase 7D (recarga GWP >= umbral, humedales HAND+TWI,
    manantiales) y Fase 7C (knickpoints k_sn) contra predios catastrales y ejecutados.

    Retorna:
      `(df_ranking, gdf_prioritarios_4326, resumen_dict)`
    """
    f7c = puente.get("fase_7c") or {}
    f7d = puente.get("fase_7d") or {}

    gdf_rec = _geojson_a_gdf(f7d.get("geojson_recarga_acuiferos"))
    gdf_hum = _geojson_a_gdf(f7d.get("geojson_humedales"))

    bbox_ref: Optional[Tuple[float, float, float, float]] = None
    if gdf_poligono is not None and not gdf_poligono.empty:
        zp = gdf_poligono.to_crs(epsg=4326) if (gdf_poligono.crs and gdf_poligono.crs.to_epsg() != 4326) else gdf_poligono
        bbox_ref = tuple(float(v) for v in zp.total_bounds)
    elif f7d.get("bbox_wgs84") and len(f7d["bbox_wgs84"]) == 4:
        bbox_ref = tuple(float(v) for v in f7d["bbox_wgs84"])
    elif f7c.get("bbox_wgs84") and len(f7c["bbox_wgs84"]) == 4:
        bbox_ref = tuple(float(v) for v in f7c["bbox_wgs84"])

    if gdf_catastro is None and bbox_ref is not None:
        gdf_catastro = _extraer_predios_bbox_postgis("predios_catastro", bbox_ref, timeout_s=25)
    if gdf_ejecutados is None and bbox_ref is not None:
        try:
            from modules.aleph_fast_loader import leer_cache_sql_disco
            g_pr_disk = leer_cache_sql_disco("SELECT * FROM predios", geom_col="geometry", permitir_expirado=True)
            if g_pr_disk is not None and not g_pr_disk.empty:
                g_box = gpd.GeoDataFrame(geometry=[box(*bbox_ref)], crs="EPSG:4326")
                gdf_ejecutados = gpd.clip(g_pr_disk.to_crs(epsg=4326), g_box)
            else:
                gdf_ejecutados = _extraer_predios_bbox_postgis("predios", bbox_ref, timeout_s=20)
        except Exception:
            gdf_ejecutados = _extraer_predios_bbox_postgis("predios", bbox_ref, timeout_s=20)

    gdf_cat = gdf_catastro.copy() if (gdf_catastro is not None and not gdf_catastro.empty) else gpd.GeoDataFrame(geometry=[], crs="EPSG:4326")
    gdf_eje = gdf_ejecutados.copy() if (gdf_ejecutados is not None and not gdf_ejecutados.empty) else gpd.GeoDataFrame(geometry=[], crs="EPSG:4326")

    if gdf_poligono is not None and not gdf_poligono.empty:
        zp4326 = gdf_poligono.to_crs(epsg=4326) if (gdf_poligono.crs and gdf_poligono.crs.to_epsg() != 4326) else gdf_poligono
        if not gdf_cat.empty:
            gdf_cat = gdf_cat.set_crs(epsg=4326, allow_override=True) if gdf_cat.crs is None else gdf_cat.to_crs(epsg=4326)
            try:
                gdf_cat = gdf_cat[gdf_cat.intersects(zp4326.unary_union)].copy()
            except Exception:
                pass
        if not gdf_eje.empty:
            gdf_eje = gdf_eje.set_crs(epsg=4326, allow_override=True) if gdf_eje.crs is None else gdf_eje.to_crs(epsg=4326)
            try:
                gdf_eje = gdf_eje[gdf_eje.intersects(zp4326.unary_union)].copy()
            except Exception:
                pass

    frames_u: List[gpd.GeoDataFrame] = []
    if not gdf_cat.empty:
        g1 = gdf_cat.copy()
        g1["_origen_predio"] = "Catastro"
        frames_u.append(g1)
    if not gdf_eje.empty and gdf_cat.empty:
        g2 = gdf_eje.copy()
        g2["_origen_predio"] = "Ejecutado"
        frames_u.append(g2)

    if not frames_u:
        return (
            pd.DataFrame(),
            gpd.GeoDataFrame(geometry=[], crs="EPSG:4326"),
            {
                "n_predios_evaluados": 0,
                "n_elegibles_nuevos": 0,
                "n_ya_intervenidos": 0,
                "ha_recarga_en_predios": 0.0,
                "ha_humedal_en_predios": 0.0,
                "n_predios_alerta_7c": 0,
                "modo_score": "Sin datos",
                "nota": "No se encontraron predios en `predios_catastro` ni `predios` dentro de esta unidad territorial.",
            },
        )

    gdf_eval = pd.concat(frames_u, ignore_index=True)
    gdf_eval = gpd.GeoDataFrame(gdf_eval, geometry="geometry", crs="EPSG:4326")
    gdf_eval = gdf_eval[gdf_eval.geometry.notna() & (~gdf_eval.geometry.is_empty)].reset_index(drop=True)

    g_eval_m = gdf_eval.to_crs(epsg=3116)
    g_eval_m["geometry"] = g_eval_m.geometry.buffer(0)

    union_rec = None
    if not gdf_rec.empty:
        try:
            union_rec = gdf_rec.to_crs(epsg=3116).geometry.buffer(0).unary_union
        except Exception:
            union_rec = None

    union_hum = None
    if not gdf_hum.empty:
        try:
            union_hum = gdf_hum.to_crs(epsg=3116).geometry.buffer(0).unary_union
        except Exception:
            union_hum = None

    union_eje = None
    if not gdf_eje.empty:
        try:
            union_eje = gdf_eje.to_crs(epsg=3116).geometry.buffer(0).unary_union
        except Exception:
            union_eje = None

    pts_man: List[Any] = []
    if f7d.get("manantiales"):
        g_m = gpd.GeoDataFrame(
            geometry=[Point(float(m["lon"]), float(m["lat"])) for m in f7d["manantiales"]],
            crs="EPSG:4326",
        ).to_crs(epsg=3116)
        pts_man = list(g_m.geometry)

    pts_kp_meta: List[Tuple[Any, float]] = []
    if f7c.get("knickpoints"):
        g_k = gpd.GeoDataFrame(
            geometry=[Point(float(k["lon"]), float(k["lat"])) for k in f7c["knickpoints"]],
            crs="EPSG:4326",
        ).to_crs(epsg=3116)
        for gm_k, k_dict in zip(g_k.geometry, f7c["knickpoints"]):
            pts_kp_meta.append((gm_k, _safe_float(k_dict.get("ksn"), 0.0)))

    ksn_ref_max = max([_safe_float(f7c.get("ksn_max"), 0.0)] + [kv for _, kv in pts_kp_meta] + [1.0])
    tiene_7d_geo = (union_rec is not None) or (union_hum is not None) or bool(pts_man)
    modo_score = "Integral 7C + 7D" if (tiene_7d_geo and pts_kp_meta) else ("Fase 7D (GWP + Humedales)" if tiene_7d_geo else "Solo Fase 7C (Normalizado 0–100)")

    # Columnas reales confirmadas en `public.predios_catastro`:
    # ['objectid_1', 'predios', 'municipio', 'shape_leng', 'shape_area', 'mz_igac']
    col_id = _detectar_columna(gdf_eval, ("mz_igac", "pk_predio", "codigo_predial", "numero_predial", "matricula", "ced_cat", "codigo", "objectid_1", "id"))
    col_nom = _detectar_columna(gdf_eval, ("nombre_predio", "finca", "propietario", "direccion", "nombre", "predios", "predio"))
    col_ver = _detectar_columna(gdf_eval, ("vereda", "nombre_ver", "nomb_mpio", "municipio"))
    mpio_lookup = mapa_mpios if isinstance(mapa_mpios, dict) else _cargar_mapa_codigos_mpio()

    filas: List[Dict[str, Any]] = []
    geoms_4326_out: List[Any] = []

    for i, row_m in g_eval_m.iterrows():
        gm = row_m.geometry
        if gm is None or gm.is_empty:
            continue
        area_ha = float(gm.area) / 10000.0
        if area_ha <= 0.01:
            continue

        ha_rec = 0.0
        if union_rec is not None and gm.intersects(union_rec):
            try:
                ha_rec = float(gm.intersection(union_rec).area) / 10000.0
            except Exception:
                ha_rec = 0.0
        pct_rec = min(100.0, (ha_rec / area_ha) * 100.0)

        ha_hum = 0.0
        if union_hum is not None and gm.intersects(union_hum):
            try:
                ha_hum = float(gm.intersection(union_hum).area) / 10000.0
            except Exception:
                ha_hum = 0.0
        pct_hum = min(100.0, (ha_hum / area_ha) * 100.0)

        n_man = sum(1 for pt in pts_man if gm.distance(pt) <= float(radio_manantial_m))

        kp_hits: List[Tuple[float, float]] = []
        for pt_k, ksn_v in pts_kp_meta:
            dist_k = float(gm.distance(pt_k))
            if dist_k <= float(radio_kp_m):
                kp_hits.append((dist_k, ksn_v))
        n_kp = len(kp_hits)

        if ha_rec <= 0.005 and ha_hum <= 0.005 and n_man == 0 and n_kp == 0:
            continue

        ya_interv = (str(gdf_eval.loc[i, "_origen_predio"]) == "Ejecutado")
        if (not ya_interv) and union_eje is not None and gm.intersects(union_eje):
            try:
                ov_ha = float(gm.intersection(union_eje).area) / 10000.0
                if (ov_ha / area_ha) >= 0.10:
                    ya_interv = True
            except Exception:
                pass
        estado_gest = "✅ Ya Intervenido" if ya_interv else "🎯 Elegible Nuevo (SbN/PSA)"

        # Índice Compuesto de Prioridad SbN / PSA (0–100)
        if tiene_7d_geo:
            sc_rec = 40.0 * min(1.0, 0.55 * (pct_rec / 60.0) + 0.45 * min(1.0, ha_rec / 8.0))
            sc_hum = 35.0 * min(1.0, 0.55 * (pct_hum / 30.0) + 0.45 * min(1.0, ha_hum / 3.0))
            sc_man = 15.0 * min(1.0, n_man / 2.0)
            sc_7c = 10.0 * min(1.0, n_kp / 2.0)
            score_tot = round(min(100.0, sc_rec + sc_hum + sc_man + sc_7c), 1)
        else:
            # Modo Solo Fase 7C: normalización 0–100 por cercanía, severidad k_sn y densidad de knickpoints
            dist_min_kp = min(d for d, _ in kp_hits) if kp_hits else float(radio_kp_m)
            ksn_max_hit = max(kv for _, kv in kp_hits) if kp_hits else 0.0
            prox_f = max(0.0, min(1.0, 1.0 - (dist_min_kp / max(1.0, float(radio_kp_m)))))
            sev_f = max(0.0, min(1.0, ksn_max_hit / max(1.0, ksn_ref_max)))
            cnt_f = min(1.0, n_kp / 2.0)
            score_tot = round(min(100.0, 40.0 * prox_f + 35.0 * sev_f + 25.0 * cnt_f), 1)

        if score_tot >= 65.0:
            cat_prio = "🔴 Muy Alta"
        elif score_tot >= 42.0:
            cat_prio = "🟠 Alta"
        elif score_tot >= 22.0:
            cat_prio = "🟡 Media"
        else:
            cat_prio = "🟢 Complementaria"

        if ha_rec >= 0.5 and ha_hum >= 0.2:
            accion = "💧 PSA Recarga Acuífera + Protección de Humedal"
        elif n_kp >= 1 and (ha_rec >= 0.2 or ha_hum >= 0.1):
            accion = "🛡️ Bioingeniería 7C + Conservación Hídrica"
        elif ha_hum >= 0.2 or n_man >= 1:
            accion = "🌿 Aislamiento de Humedal / Nacimiento (PSA)"
        elif ha_rec >= 0.2:
            accion = "💧 Restauración de Zona de Recarga (GWP)"
        else:
            accion = "⛰️ Control de Erosión / Bioingeniería 7C"

        # Decodificación limpia de Código Predial IGAC, Nombre Predio y Municipio
        id_val = str(gdf_eval.loc[i, col_id]).strip() if col_id and pd.notna(gdf_eval.loc[i, col_id]) else f"PR-{i+1:04d}"
        raw_nom = str(gdf_eval.loc[i, col_nom]).strip() if col_nom and pd.notna(gdf_eval.loc[i, col_nom]) else ""
        if not raw_nom:
            nom_val = f"Predio IGAC #{id_val[-6:]}"
        elif raw_nom.replace("-", "").isdigit():
            nom_val = f"Predio IGAC #{raw_nom}"
        else:
            nom_val = raw_nom

        raw_ver = str(gdf_eval.loc[i, col_ver]).strip() if col_ver and pd.notna(gdf_eval.loc[i, col_ver]) else ""
        if raw_ver and raw_ver.isdigit():
            k_dig = raw_ver.zfill(3) if len(raw_ver) <= 3 else raw_ver
            ver_val = mpio_lookup.get(k_dig) or mpio_lookup.get(raw_ver) or str(puente.get("territorio") or f"DANE {k_dig}")
        elif raw_ver:
            ver_val = raw_ver
        else:
            ver_val = str(puente.get("territorio") or "")

        filas.append({
            "Codigo_Predio": id_val,
            "Nombre_Predio": nom_val,
            "Ubicacion": ver_val,
            "Estado_Gestion": estado_gest,
            "Prioridad": cat_prio,
            "Score_SbN_PSA": score_tot,
            "Area_Predio_ha": round(area_ha, 2),
            "Recarga_GWP_ha": round(ha_rec, 2),
            "Recarga_GWP_pct": round(pct_rec, 1),
            "Humedal_HAND_ha": round(ha_hum, 2),
            "Humedal_HAND_pct": round(pct_hum, 1),
            "Manantiales_Prox": int(n_man),
            "Knickpoints_7C": int(n_kp),
            "Accion_Recomendada": accion,
        })
        geoms_4326_out.append(gdf_eval.loc[i, "geometry"])

    if not filas:
        return (
            pd.DataFrame(),
            gpd.GeoDataFrame(geometry=[], crs="EPSG:4326"),
            {
                "n_predios_evaluados": int(len(g_eval_m)),
                "n_elegibles_nuevos": 0,
                "n_ya_intervenidos": 0,
                "ha_recarga_en_predios": 0.0,
                "ha_humedal_en_predios": 0.0,
                "n_predios_alerta_7c": 0,
                "modo_score": modo_score,
                "nota": f"Se evaluaron {len(g_eval_m)} predios, pero ninguno intersecta polígonos de Recarga GWP, Humedales HAND+TWI ni alertas 7C.",
            },
        )

    df_rank = pd.DataFrame(filas)
    gdf_out = gpd.GeoDataFrame(df_rank.copy(), geometry=geoms_4326_out, crs="EPSG:4326")
    df_rank["_ord_est"] = (df_rank["Estado_Gestion"] == "✅ Ya Intervenido").astype(int)
    ord_idx = df_rank.sort_values(by=["_ord_est", "Score_SbN_PSA", "Recarga_GWP_ha", "Area_Predio_ha"], ascending=[True, False, False, False]).index
    df_rank = df_rank.loc[ord_idx].drop(columns=["_ord_est"]).reset_index(drop=True)
    gdf_out = gdf_out.loc[ord_idx].reset_index(drop=True)

    resumen = {
        "n_predios_evaluados": int(len(g_eval_m)),
        "n_prioritarios_total": int(len(df_rank)),
        "n_elegibles_nuevos": int((df_rank["Estado_Gestion"] != "✅ Ya Intervenido").sum()),
        "n_ya_intervenidos": int((df_rank["Estado_Gestion"] == "✅ Ya Intervenido").sum()),
        "ha_recarga_en_predios": round(float(df_rank["Recarga_GWP_ha"].sum()), 2),
        "ha_humedal_en_predios": round(float(df_rank["Humedal_HAND_ha"].sum()), 2),
        "n_predios_alerta_7c": int((df_rank["Knickpoints_7C"] > 0).sum()),
        "score_medio": round(float(df_rank["Score_SbN_PSA"].mean()), 1),
        "modo_score": modo_score,
        "nota": "",
    }
    return df_rank, gdf_out, resumen


# ==============================================================================
# 4. TARJETA EJECUTIVA PARA PORTAFOLIO ARCOÍRIS (6E) Y REPORTE HTML -> PDF
# ==============================================================================
def construir_tarjeta_puente_arcoiris_html(
    puente: Dict[str, Any],
    nombre_territorio: str = "",
) -> str:
    if not puente or (not puente.get("fase_7c") and not puente.get("fase_7d")):
        return ""

    f7c = puente.get("fase_7c") or {}
    f7d = puente.get("fase_7d") or {}
    terr_p = str(puente.get("territorio") or nombre_territorio or "Territorio")
    coincide = puente.get("coincide_territorio", True)
    aviso_t = "" if coincide else f" <span style='color:#b45309;'>(último cálculo 7C/7D: {_esc(terr_p)})</span>"

    bullets: List[str] = []
    if f7d:
        u_gwp = f7d.get("umbral_gwp_alto", 65.0)
        bullets.append(
            f"<li><b>💧 Acuíferos y Recarga Prioritaria (Fase 7D · GWP ≥ {u_gwp:.0f}):</b> "
            f"<b>{f7d.get('area_recarga_prioritaria_ha', 0):,.1f} ha</b> ({f7d.get('pct_recarga_prioritaria', 0):.1f}% del área; "
            f"GWP medio <b>{f7d.get('gwp_medio', 0):.1f}/100</b>, P90 <b>{f7d.get('gwp_p90', 0):.1f}</b>) · "
            f"<b>{f7d.get('n_manantiales', 0)} manantiales candidatos</b> -> priorizar <b>🟢 SbN / PSA de Recarga</b>.</li>"
        )
        bullets.append(
            f"<li><b>🌿 Humedales y Criptohumedales (HAND+TWI):</b> "
            f"<b>{f7d.get('area_humedal_total_ha', 0):,.1f} ha</b> ({f7d.get('pct_humedal_total', 0):.1f}%, "
            f"{f7d.get('n_parches_humedal', 0)} parches) -> blindar como <b>🔵 Infraestructura Azul y amortiguamiento de crecientes</b>.</li>"
        )
    if f7c:
        bullets.append(
            f"<li><b>⛰️ Dinámica Geo-Fractal y Estabilidad (Fase 7C):</b> "
            f"<b>{f7c.get('n_knickpoints', 0)} knickpoints</b> (k<sub>sn</sub> P90 = <b>{f7c.get('ksn_p90', 0):.1f}</b>, "
            f"Δα = <b>{f7c.get('delta_alpha', 0):.3f}</b>, discordancias litológicas = <b>{f7c.get('n_discordancias', 0)}</b>) "
            "-> articular con <b>🟣 Bioingeniería (SbE) y SATC</b> en laderas críticas.</li>"
        )

    return (
        '<div style="border:1px solid #99f6e4;border-left:5px solid #0d9488;border-radius:10px;'
        'padding:10px 14px;background:#f0fdfa;margin:10px 0 12px 0;">'
        f'<div style="font-weight:700;font-size:0.88rem;color:#115e59;margin-bottom:4px;">'
        f'🔗 Puente Biofísico Fases 7C/7D integrado al Portafolio Arcoíris{aviso_t}</div>'
        '<ul style="margin:0;padding-left:18px;font-size:0.81rem;color:#134e4a;line-height:1.5;">'
        + "".join(bullets)
        + "</ul></div>"
    )


def construir_reporte_ejecutivo_sbn_html(
    puente: Dict[str, Any],
    df_ranking: pd.DataFrame,
    resumen: Dict[str, Any],
    nombre_territorio: str,
) -> str:
    fecha_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    modo_sc = str(resumen.get("modo_score") or "Integral 7C + 7D")

    top_svg_rows = []
    if df_ranking is not None and not df_ranking.empty:
        df_top8 = df_ranking.head(8)
        y_pos = 18
        for _, r in df_top8.iterrows():
            sc = _safe_float(r.get("Score_SbN_PSA"))
            bw = max(6.0, (sc / 100.0) * 320.0)
            col_b = "#dc2626" if sc >= 65 else ("#ea580c" if sc >= 42 else "#0d9488")
            lbl = _esc(f"{r.get('Nombre_Predio', '')} · {r.get('Ubicacion', '')}")[:38]
            top_svg_rows.append(
                f'<text x="4" y="{y_pos+11}" font-size="10.5" fill="#1e293b">{lbl}</text>'
                f'<rect x="235" y="{y_pos}" width="{bw:.1f}" height="14" rx="3" fill="{col_b}"/>'
                f'<text x="{242+bw:.1f}" y="{y_pos+11}" font-size="10.5" font-weight="700" fill="#0f172a">{sc:.1f}</text>'
            )
            y_pos += 22
    svg_h = max(60, 24 + len(top_svg_rows) * 22)
    svg_chart = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="100%" viewBox="0 0 610 {svg_h}" '
        f'style="background:#ffffff;border:1px solid #e2e8f0;border-radius:8px;padding:6px;">'
        + "".join(top_svg_rows)
        + "</svg>"
    ) if top_svg_rows else ""

    tr_html: List[str] = []
    if df_ranking is not None and not df_ranking.empty:
        for idx, (_, r) in enumerate(df_ranking.head(25).iterrows(), 1):
            tr_html.append(
                "<tr>"
                f"<td>{idx}</td>"
                f"<td><b>{_esc(r.get('Codigo_Predio'))}</b></td>"
                f"<td>{_esc(r.get('Nombre_Predio'))}</td>"
                f"<td>{_esc(r.get('Ubicacion'))}</td>"
                f"<td>{_esc(r.get('Estado_Gestion'))}</td>"
                f"<td><b>{_safe_float(r.get('Score_SbN_PSA')):.1f}</b></td>"
                f"<td>{_safe_float(r.get('Area_Predio_ha')):.2f}</td>"
                f"<td>{_safe_float(r.get('Recarga_GWP_ha')):.2f} ({_safe_float(r.get('Recarga_GWP_pct')):.0f}%)</td>"
                f"<td>{_safe_float(r.get('Humedal_HAND_ha')):.2f}</td>"
                f"<td>{int(_safe_float(r.get('Manantiales_Prox')))} / {int(_safe_float(r.get('Knickpoints_7C')))}</td>"
                f"<td>{_esc(r.get('Accion_Recomendada'))}</td>"
                "</tr>"
            )

    bloque_7cd = construir_tarjeta_puente_arcoiris_html(puente, nombre_territorio=nombre_territorio)

    return f"""<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="utf-8"/>
<title>Reporte Ejecutivo SbN / PSA — {_esc(nombre_territorio)}</title>
<style>
  @page {{ size: A4 landscape; margin: 12mm; }}
  * {{ box-sizing: border-box; }}
  body {{ font-family: "Segoe UI", Arial, sans-serif; color: #0f172a; background: #ffffff; margin: 0; padding: 18px; line-height: 1.42; }}
  .hdr {{ border-bottom: 3px solid #0f766e; padding-bottom: 10px; margin-bottom: 14px; display: flex; justify-content: space-between; align-items: flex-end; }}
  .hdr h1 {{ margin: 0; font-size: 1.35rem; color: #0f172a; }}
  .hdr .sub {{ font-size: 0.84rem; color: #475569; margin-top: 3px; }}
  .kpis {{ display: grid; grid-template-columns: repeat(5, 1fr); gap: 10px; margin: 12px 0; }}
  .kpi {{ border: 1px solid #cbd5e1; border-top: 3px solid #0284c7; border-radius: 8px; padding: 8px 10px; background: #f8fafc; }}
  .kpi .lbl {{ font-size: 0.72rem; color: #475569; text-transform: uppercase; letter-spacing: 0.03em; }}
  .kpi .val {{ font-size: 1.18rem; font-weight: 700; color: #0f172a; margin-top: 2px; }}
  h2 {{ font-size: 1.02rem; color: #0f766e; margin: 14px 0 6px 0; border-bottom: 1px solid #e2e8f0; padding-bottom: 3px; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 0.74rem; margin-top: 6px; }}
  th {{ background: #0f172a; color: #ffffff; text-align: left; padding: 6px 7px; font-weight: 600; }}
  td {{ border-bottom: 1px solid #e2e8f0; padding: 5px 7px; vertical-align: top; }}
  tr:nth-child(even) {{ background: #f8fafc; }}
  .foot {{ margin-top: 14px; font-size: 0.72rem; color: #64748b; border-top: 1px solid #e2e8f0; padding-top: 6px; display: flex; justify-content: space-between; }}
  @media print {{
    body {{ padding: 0; }}
    .no-print {{ display: none !important; }}
    tr {{ page-break-inside: avoid; }}
  }}
</style>
</head>
<body>
  <div class="hdr">
    <div>
      <h1>🌿 Reporte Ejecutivo de Priorización Predial SbN / PSA — {_esc(nombre_territorio)}</h1>
      <div class="sub">Integración Biofísica SIHCLI-POTER · Fases 7C (Geo-Fractal) + 7D (Humedales HAND+TWI &amp; Recarga GWP) → Catastro Predial</div>
    </div>
    <div style="text-align:right;font-size:0.78rem;color:#475569;">
      <b>Generado:</b> {_esc(fecha_str)}<br/>
      <b>Modo Score:</b> {_esc(modo_sc)} · EPSG:3116
    </div>
  </div>

  <div class="kpis">
    <div class="kpi"><div class="lbl">Predios Elegibles Nuevos</div><div class="val">{int(resumen.get('n_elegibles_nuevos', 0)):,}</div></div>
    <div class="kpi"><div class="lbl">Predios Ya Intervenidos</div><div class="val">{int(resumen.get('n_ya_intervenidos', 0)):,}</div></div>
    <div class="kpi"><div class="lbl">Recarga GWP en Predios</div><div class="val">{_safe_float(resumen.get('ha_recarga_en_predios')):,.1f} ha</div></div>
    <div class="kpi"><div class="lbl">Humedal HAND+TWI en Predios</div><div class="val">{_safe_float(resumen.get('ha_humedal_en_predios')):,.1f} ha</div></div>
    <div class="kpi"><div class="lbl">Predios con Alerta 7C</div><div class="val">{int(resumen.get('n_predios_alerta_7c', 0)):,}</div></div>
  </div>

  {bloque_7cd}

  <h2>1. Ranking Gráfico — Top Predios Prioritarios (Índice Compuesto SbN / PSA 0–100)</h2>
  {svg_chart}

  <h2>2. Matriz Táctica de Negociación Predial (Top 25 de {int(resumen.get('n_prioritarios_total', 0))} priorizados)</h2>
  <table>
    <thead>
      <tr>
        <th>#</th><th>Código IGAC</th><th>Predio</th><th>Municipio</th><th>Estado</th><th>Score</th>
        <th>Área (ha)</th><th>Recarga GWP</th><th>Humedal (ha)</th><th>Manant. / 7C</th><th>Acción Recomendada SbN / PSA</th>
      </tr>
    </thead>
    <tbody>
      {"".join(tr_html)}
    </tbody>
  </table>

  <div class="foot">
    <span>SIHCLI-POTER v2 · Puente Hidro-Geológico 7C/7D → Portafolio Arcoíris &amp; Toma de Decisiones</span>
    <span>Modo Score: {_esc(modo_sc)}</span>
  </div>
</body>
</html>"""


def exportar_ranking_predios_excel_bytes(
    df_ranking: pd.DataFrame,
    resumen: Dict[str, Any],
    puente: Dict[str, Any],
) -> bytes:
    buf = io.BytesIO()
    f7c = puente.get("fase_7c") or {}
    f7d = puente.get("fase_7d") or {}
    df_res = pd.DataFrame([
        {"Indicador": "Territorio", "Valor": puente.get("territorio", "")},
        {"Indicador": "Modo Score aplicado", "Valor": resumen.get("modo_score", "")},
        {"Indicador": "Predios evaluados en unidad", "Valor": resumen.get("n_predios_evaluados", 0)},
        {"Indicador": "Predios elegibles nuevos (SbN/PSA)", "Valor": resumen.get("n_elegibles_nuevos", 0)},
        {"Indicador": "Predios ya intervenidos", "Valor": resumen.get("n_ya_intervenidos", 0)},
        {"Indicador": "Área Recarga GWP en predios (ha)", "Valor": resumen.get("ha_recarga_en_predios", 0.0)},
        {"Indicador": "Área Humedal HAND+TWI en predios (ha)", "Valor": resumen.get("ha_humedal_en_predios", 0.0)},
        {"Indicador": "Predios con alerta 7C (knickpoints)", "Valor": resumen.get("n_predios_alerta_7c", 0)},
        {"Indicador": "Fase 7D · GWP medio / P90", "Valor": f"{f7d.get('gwp_medio', 0)} / {f7d.get('gwp_p90', 0)}"},
        {"Indicador": "Fase 7C · Knickpoints / k_sn P90", "Valor": f"{f7c.get('n_knickpoints', 0)} / {f7c.get('ksn_p90', 0)}"},
    ])
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        df_res.to_excel(writer, sheet_name="Resumen_7CD_SbN", index=False)
        if df_ranking is not None and not df_ranking.empty:
            df_ranking.to_excel(writer, sheet_name="Ranking_Predios_SbN", index=False)
    return buf.getvalue()


# ==============================================================================
# 5. INTERFAZ STREAMLIT PARA `09_🧠_Toma_de_Decisiones.py`
# ==============================================================================
def render_puente_7cd_en_toma_decisiones(
    gdf_zona: Optional[gpd.GeoDataFrame],
    nombre_zona: str,
) -> None:
    import streamlit as st

    puente = cargar_estado_puente_7cd(st.session_state, nombre_territorio_actual=nombre_zona)
    tiene_7c = bool(puente.get("fase_7c"))
    tiene_7d = bool(puente.get("fase_7d"))

    titulo_exp = (
        f"🌿 Puente Fases 7C/7D → Predios Elegibles SbN / PSA "
        f"({'7C ✅' if tiene_7c else '7C ⏳'} · {'7D ✅' if tiene_7d else '7D ⏳'})"
    )
    with st.expander(titulo_exp, expanded=(tiene_7c or tiene_7d)):
        if not (tiene_7c or tiene_7d):
            st.info(
                "Aún no hay resultados activos de **Fase 7C (Geo-Fractal)** ni **Fase 7D (Humedales HAND+TWI y Acuíferos GWP)**. "
                "Ejecuta cualquiera de las dos pestañas en **🍃 Biodiversidad** y sus polígonos críticos aparecerán aquí "
                "automáticamente (incluso tras reiniciar Streamlit) para cruzarlos contra `predios_catastro` y `predios`."
            )
            return

        if not puente.get("coincide_territorio", True):
            st.warning(
                f"⚠️ Los polígonos 7C/7D almacenados corresponden a **{puente.get('territorio')}**, "
                f"mientras El Aleph está en **{nombre_zona}**. Puedes cruzarlos igualmente o recalcular 7C/7D sobre **{nombre_zona}**."
            )

        st.markdown(construir_tarjeta_puente_arcoiris_html(puente, nombre_territorio=nombre_zona), unsafe_allow_html=True)

        c_p1, c_p2, c_p3 = st.columns([1.1, 1.1, 1.8])
        rad_man = c_p1.slider("Radio influencia manantiales (m):", 50, 500, 200, 25, key="sbn_br_rad_man")
        rad_kp = c_p2.slider("Radio influencia knickpoints 7C (m):", 50, 600, 250, 25, key="sbn_br_rad_kp")
        slug = re.sub(r"[^A-Za-z0-9_]", "_", str(nombre_zona or "Unidad")).strip("_")[:28] or "Unidad"
        ck_res = f"sbn_bridge_v2_{slug}_{puente.get('actualizado_en', '')}_{rad_man}_{rad_kp}"

        if c_p3.button(
            "🚀 Cruzar Zonas Críticas 7C/7D con Predios (Catastro + Ejecutados)",
            type="primary",
            width="stretch",
            key=f"btn_run_sbn_bridge_{slug}",
        ):
            with st.spinner("Cruzando Recarga GWP, Humedales HAND+TWI y Alertas 7C contra predios en EPSG:3116..."):
                df_rk, gdf_pr, res_b = cruzar_puente_7cd_con_predios(
                    puente=puente,
                    gdf_poligono=gdf_zona,
                    radio_manantial_m=float(rad_man),
                    radio_kp_m=float(rad_kp),
                )
                st.session_state[ck_res] = (df_rk, gdf_pr, res_b)

        pack = st.session_state.get(ck_res)
        if not pack:
            st.caption("Pulsa el botón para identificar los predios catastrales con mayor retorno hídrico y estabilidad SbN/PSA.")
            return

        df_rk, gdf_pr, res_b = pack
        if df_rk is None or df_rk.empty:
            st.warning(res_b.get("nota") or "No se encontraron intersecciones prediales.")
            return

        if res_b.get("modo_score", "").startswith("Solo Fase 7C"):
            st.info(
                "ℹ️ **Modo Solo Fase 7C activo:** el índice `Score_SbN_PSA (0–100)` está normalizado por cercanía, "
                "severidad $k_{sn}$ y densidad de *knickpoints*. Ejecuta también **Fase 7D (Humedales y Acuíferos)** en "
                "`🍃 Biodiversidad` sobre esta unidad para sumar Recarga GWP y Humedales HAND+TWI al ranking."
            )

        k1, k2, k3, k4, k5 = st.columns(5)
        k1.metric("🎯 Elegibles Nuevos", f"{res_b['n_elegibles_nuevos']:,}", f"de {res_b['n_predios_evaluados']:,} eval.")
        k2.metric("✅ Ya Intervenidos", f"{res_b['n_ya_intervenidos']:,}")
        k3.metric("💧 Recarga GWP", f"{res_b['ha_recarga_en_predios']:,.1f} ha")
        k4.metric("🌿 Humedal HAND+TWI", f"{res_b['ha_humedal_en_predios']:,.1f} ha")
        k5.metric("⛰️ Con Alerta 7C", f"{res_b['n_predios_alerta_7c']:,}")

        solo_nuevos = st.checkbox("Mostrar solo predios elegibles nuevos (excluir ya intervenidos)", value=True, key=f"chk_sbn_new_{slug}")
        df_show = df_rk[df_rk["Estado_Gestion"] != "✅ Ya Intervenido"].copy() if solo_nuevos else df_rk.copy()
        st.dataframe(df_show, width="stretch", hide_index=True)

        # Visor Folium con mapas base 100% libres de API Key (OSM + OpenTopoMap + Satélite Esri)
        try:
            import folium
            from streamlit_folium import st_folium
            from modules.fractal_wms_legend import agregar_leyenda_dinamica_folium

            bounds = gdf_pr.total_bounds
            lat_c = 0.5 * (bounds[1] + bounds[3])
            lon_c = 0.5 * (bounds[0] + bounds[2])
            m_b = folium.Map(location=[lat_c, lon_c], zoom_start=13, tiles=None, control_scale=True)
            folium.TileLayer(
                tiles="OpenStreetMap",
                name="🗺️ Callejero (OpenStreetMap)",
                overlay=False,
                control=True,
                show=True,
            ).add_to(m_b)
            folium.TileLayer(
                tiles="https://tile.opentopomap.org/{z}/{x}/{y}.png",
                attr="© OpenTopoMap",
                name="⛰️ Topográfico (OpenTopoMap)",
                overlay=False,
                control=True,
                show=False,
                max_zoom=17,
            ).add_to(m_b)
            folium.TileLayer(
                tiles="https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
                attr="Esri",
                name="🛰️ Satélite (Esri)",
                overlay=False,
                control=True,
                show=False,
            ).add_to(m_b)

            f7d = puente.get("fase_7d") or {}
            if f7d.get("geojson_recarga_acuiferos"):
                folium.GeoJson(
                    f7d["geojson_recarga_acuiferos"],
                    name="💧 Zonas Recarga Prioritaria GWP (7D)",
                    style_function=lambda _: {"fillColor": "#0284c7", "color": "#0369a1", "weight": 1.0, "fillOpacity": 0.28},
                ).add_to(m_b)
            if f7d.get("geojson_humedales"):
                folium.GeoJson(
                    f7d["geojson_humedales"],
                    name="🌿 Humedales HAND+TWI (7D)",
                    style_function=lambda _: {"fillColor": "#0d9488", "color": "#115e59", "weight": 1.0, "fillOpacity": 0.35},
                ).add_to(m_b)

            gdf_m_vis = gdf_pr.head(150).copy()
            for c_dt in gdf_m_vis.select_dtypes(include=["datetime64", "datetimetz"]).columns:
                gdf_m_vis[c_dt] = gdf_m_vis[c_dt].astype(str)

            def _st_pred(feat: Dict[str, Any]) -> Dict[str, Any]:
                props = feat.get("properties") or {}
                if props.get("Estado_Gestion") == "✅ Ya Intervenido":
                    return {"fillColor": "#16a34a", "color": "#14532d", "weight": 1.6, "fillOpacity": 0.35}
                sc = _safe_float(props.get("Score_SbN_PSA"))
                col = "#dc2626" if sc >= 65 else ("#ea580c" if sc >= 42 else "#eab308")
                return {"fillColor": col, "color": "#0f172a", "weight": 1.4, "fillOpacity": 0.45}

            folium.GeoJson(
                gdf_m_vis.__geo_interface__,
                name="🎯 Predios Prioritarios SbN / PSA",
                style_function=_st_pred,
                tooltip=folium.GeoJsonTooltip(
                    fields=["Codigo_Predio", "Nombre_Predio", "Ubicacion", "Estado_Gestion", "Score_SbN_PSA", "Recarga_GWP_ha", "Humedal_HAND_ha", "Accion_Recomendada"],
                    aliases=["Código IGAC:", "Predio:", "Municipio:", "Estado:", "Score SbN/PSA:", "Recarga GWP (ha):", "Humedal (ha):", "Acción:"],
                ),
            ).add_to(m_b)

            agregar_leyenda_dinamica_folium(
                m_b,
                titulo="Priorización Predial SbN / PSA",
                subtitulo=f"{nombre_zona} · {res_b.get('modo_score', '')}",
                secciones=[{
                    "titulo": "Predios y Zonas Biofísicas",
                    "match": "Predios Prioritarios",
                    "visible_inicial": True,
                    "items": [
                        {"color": "#dc2626", "label": "Elegible Muy Alta (Score ≥ 65)"},
                        {"color": "#ea580c", "label": "Elegible Alta (42 – 65)"},
                        {"color": "#eab308", "label": "Elegible Media / Compl."},
                        {"color": "#16a34a", "label": "Ya Intervenido (CuencaVerde)"},
                        {"color": "#0284c7", "label": "Recarga Prioritaria GWP (7D)"},
                        {"color": "#0d9488", "label": "Humedales HAND+TWI (7D)"},
                    ],
                }],
            )
            folium.LayerControl(collapsed=True).add_to(m_b)
            st_folium(m_b, height=430, width=None, returned_objects=[], key=f"map_sbn_br_{slug}")
        except Exception as exc_m:
            st.caption(f"Visor cartográfico no disponible en esta vista ({exc_m}).")

        e1, e2, e3 = st.columns(3)
        e1.download_button(
            "🖨️ Reporte Ejecutivo SbN/PSA (HTML → PDF)",
            data=construir_reporte_ejecutivo_sbn_html(puente, df_rk, res_b, nombre_zona).encode("utf-8"),
            file_name=f"Reporte_Ejecutivo_SbN_PSA_{slug}.html",
            mime="text/html",
            type="primary",
            width="stretch",
            key=f"dl_sbn_html_{slug}",
        )
        e2.download_button(
            "📊 Ranking Predial SbN/PSA (.xlsx)",
            data=exportar_ranking_predios_excel_bytes(df_rk, res_b, puente),
            file_name=f"Ranking_Predios_SbN_PSA_{slug}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            width="stretch",
            key=f"dl_sbn_xlsx_{slug}",
        )
        e3.download_button(
            "🗺️ Predios Prioritarios (.geojson)",
            data=gdf_pr.to_json().encode("utf-8"),
            file_name=f"Predios_Prioritarios_SbN_{slug}.geojson",
            mime="application/geo+json",
            width="stretch",
            key=f"dl_sbn_gj_{slug}",
        )
