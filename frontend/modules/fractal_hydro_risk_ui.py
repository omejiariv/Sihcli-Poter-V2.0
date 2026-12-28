# frontend/modules/fractal_hydro_risk_ui.py
"""
Fase 6C — Interfaz Streamlit para:
  1. Panel Comparativo 2×2 (Calles · Estructuras Geológicas · Red de Drenaje · Red Real Integrada)
     con flechas de sentido del agua / pendiente, zonas críticas de inundación (TWI) y
     corredores de torrencialidad (SPI), Índice de Torrencialidad (Ct, Melton M, I_TMF) y
     Visor Interactivo en Pantalla Completa.
  2. Matriz Maestra Multi-Cuenca con:
       - Precarga en 1 clic de Cuencas (`public.cuencas`, `public.territorio_unidades`,
         `TerritorioMaestro.geojson`, `PoblacionBarriosVeredasMedellin.geojson`, `Antioquia.geojson`).
       - Priorización inteligente e insensible a mayúsculas de columnas hidrográficas
         (`NSS3`, `NSS2`, `NSS1`, `SZH`, `ZH`, `AH`, `cuenca`, `subcuenca`), evitando `fid`.
       - Persistencia incremental con UPSERT en Supabase raíz (`public.matriz_maestra_fractal`):
         progreso acumulado, modo "Solo pendientes (próximo lote)", guardado automático cada
         10 unidades y consulta/exportación de la tabla SQL completa acumulada.
"""

from __future__ import annotations

import base64
import io
import json
import os
from typing import Any, Dict, List, Optional, Tuple

import geopandas as gpd
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from shapely.geometry import Point, shape

try:
    from modules import fractal_aleph_ingest as fai
    from modules import fractal_hydro_risk as fhr
    from modules import fractal_hydro_runoff as fhr_runoff
    from modules import fractal_matriz_db as fmdb
    from modules import fractal_rainbow_portfolio as fhr_rainbow
except ImportError:
    import fractal_aleph_ingest as fai
    import fractal_hydro_risk as fhr
    import fractal_hydro_runoff as fhr_runoff
    import fractal_matriz_db as fmdb
    import fractal_rainbow_portfolio as fhr_rainbow


# ==============================================================================
# 1. CATÁLOGOS OFICIALES PRECARGADOS EN 1 CLIC (SUPABASE POSTGIS + STORAGE)
# ==============================================================================
URL_TERRITORIO_MAESTRO = (
    "https://ldunpssoxvifemoyeuac.supabase.co/storage/v1/object/public/geojson/"
    "TerritorioMaestro.geojson"
)
URL_BARRIOS_VEREDAS_MEDELLIN = (
    "https://ldunpssoxvifemoyeuac.supabase.co/storage/v1/object/public/geojson/"
    "PoblacionBarriosVeredasMedellin.geojson"
)
URL_ANTIOQUIA_GEOJSON = (
    "https://ldunpssoxvifemoyeuac.supabase.co/storage/v1/object/public/geojson/"
    "Antioquia.geojson"
)

OPCION_POSTGIS_CUENCAS = "🌊 Cuencas Hidrográficas — Supabase PostGIS (public.cuencas · 1 Clic)"
OPCION_POSTGIS_UNIDADES = "🏛️ Unidades Pre-Disueltas — Supabase PostGIS (public.territorio_unidades)"
OPCION_TERRITORIO_MAESTRO = "🗺️ Territorio Maestro — Storage (AH, ZH, SZH, NSS1-3, CARs, Subregiones)"
OPCION_BARRIOS_MEDELLIN = "🏙️ Barrios y Veredas de Medellín (Nombres Oficiales · 1 Clic)"
OPCION_ANTIOQUIA = "🌄 Antioquia — Storage (Antioquia.geojson)"


def _b64_png(png_bytes: bytes) -> str:
    return base64.b64encode(png_bytes).decode("ascii")


def _resolver_rasters_cloud_o_local(
    path_dem: Optional[str],
    path_cov: Optional[str],
    url_dem: Optional[str],
    url_cov: Optional[str],
    necesita_cov: bool = True,
) -> Tuple[Optional[str], Optional[str]]:
    """Obtiene rutas locales de DEM y Cob2026 usando caché local o Smart Cache Cloud Native."""
    rasters = fai.localizar_rasters_sihcli(
        path_cov_hint=path_cov or st.session_state.get("path_cov_fractal_cache"),
        path_dem_hint=path_dem or st.session_state.get("path_dem_fractal_cache"),
        session_state=dict(st.session_state),
    )
    p_dem = rasters.get("path_dem")
    p_cov = rasters.get("path_cov")

    url_dem_eff = url_dem
    if not url_dem_eff:
        try:
            from modules.config import Config
            url_dem_eff = getattr(Config, "DEM_FILE_PATH", None)
        except Exception:
            url_dem_eff = None

    try:
        from modules.hydro_physics import download_raster_secure
    except Exception:
        download_raster_secure = None

    if not p_dem and download_raster_secure is not None and url_dem_eff:
        p_dem = download_raster_secure(url_dem_eff)
        if p_dem:
            st.session_state["path_dem_fractal_cache"] = p_dem

    if necesita_cov and not p_cov and download_raster_secure is not None and url_cov:
        p_cov = download_raster_secure(url_cov)
        if p_cov:
            st.session_state["path_cov_fractal_cache"] = p_cov

    return p_dem, p_cov


# ==============================================================================
# 2. CARGADORES CACHEADOS (SUPABASE POSTGIS + STORAGE) Y ORDENACIÓN INTELIGENTE
# ==============================================================================
def _detectar_prefijo_postgis_en_conn(conn: Any) -> str:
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


@st.cache_data(show_spinner=False, ttl=1800)
def _listar_niveles_territorio_unidades_postgis() -> Tuple[pd.DataFrame, Optional[str]]:
    try:
        from sqlalchemy import text
        from modules.db_manager import get_engine

        engine = get_engine()
        with engine.connect() as conn:
            existe = conn.execute(
                text("SELECT to_regclass('public.territorio_unidades') IS NOT NULL")
            ).scalar()
            if not existe:
                return pd.DataFrame(), "La tabla `public.territorio_unidades` no existe en la base conectada."

            rows = conn.execute(
                text(
                    "SELECT nivel, COUNT(*) AS n_unidades, "
                    "ROUND(COALESCE(SUM(area_km2), 0)::numeric, 1) AS area_total_km2 "
                    "FROM public.territorio_unidades "
                    "GROUP BY nivel "
                    "ORDER BY nivel"
                )
            ).fetchall()
            df = pd.DataFrame(rows, columns=["nivel", "n_unidades", "area_total_km2"])
            return df, None
    except Exception as exc:
        return pd.DataFrame(), str(exc)


@st.cache_data(show_spinner=False, ttl=1800)
def _listar_padres_por_nivel_postgis(nivel: str) -> List[str]:
    try:
        from sqlalchemy import text
        from modules.db_manager import get_engine

        engine = get_engine()
        with engine.connect() as conn:
            rows = conn.execute(
                text(
                    "SELECT DISTINCT padre FROM public.territorio_unidades "
                    "WHERE nivel = :niv AND padre IS NOT NULL AND TRIM(padre) <> '' "
                    "ORDER BY padre"
                ),
                {"niv": str(nivel)},
            ).fetchall()
            return [str(r[0]) for r in rows]
    except Exception:
        return []


@st.cache_data(show_spinner=False, ttl=1800)
def _cargar_territorio_unidades_postgis(
    nivel: str,
    padre: Optional[str] = None,
) -> Tuple[gpd.GeoDataFrame, Optional[str]]:
    try:
        from sqlalchemy import text
        from modules.db_manager import get_engine

        engine = get_engine()
        with engine.connect() as conn:
            p = _detectar_prefijo_postgis_en_conn(conn)
            geom_expr = (
                f"CASE WHEN {p}ST_SRID(geom_web) IN (0, 4326) "
                f"THEN {p}ST_AsGeoJSON(geom_web) "
                f"ELSE {p}ST_AsGeoJSON({p}ST_Transform(geom_web, 4326)) END"
            )
            where_sql = "WHERE nivel = :niv AND geom_web IS NOT NULL"
            params: Dict[str, Any] = {"niv": str(nivel)}
            if padre and padre != "(Todos)":
                where_sql += " AND padre = :pad"
                params["pad"] = str(padre)

            sql = text(
                f"SELECT nivel, codigo, nombre, padre, n_poligonos, area_km2, "
                f"centro_lon, centro_lat, {geom_expr} AS geom_json "
                f"FROM public.territorio_unidades {where_sql} "
                f"ORDER BY nombre, codigo"
            )
            rows = conn.execute(sql, params).fetchall()

        if not rows:
            return gpd.GeoDataFrame(), None

        registros: List[Dict[str, Any]] = []
        geoms: List[Any] = []
        for r in rows:
            g_txt = r[8]
            if not g_txt:
                continue
            try:
                geom = shape(json.loads(g_txt))
                if geom.is_empty:
                    continue
            except Exception:
                continue
            cod = str(r[1] or "").strip()
            nom = str(r[2] or "").strip()
            if nom and cod and nom.upper() != cod.upper() and cod not in nom:
                etq = f"{nom} ({cod})"
            else:
                etq = nom or cod or "Sin nombre"
            registros.append({
                "etiqueta_unidad": etq,
                "nombre": nom or cod,
                "codigo": cod,
                "nivel": str(r[0] or ""),
                "padre": str(r[3] or ""),
                "n_poligonos": int(r[4] or 1),
                "area_km2_cat": float(r[5]) if r[5] is not None else None,
            })
            geoms.append(geom)

        if not geoms:
            return gpd.GeoDataFrame(), "No se encontraron geometrías válidas para este nivel."

        return gpd.GeoDataFrame(registros, geometry=geoms, crs="EPSG:4326"), None
    except Exception as exc:
        return gpd.GeoDataFrame(), str(exc)


@st.cache_data(show_spinner=False, ttl=1800)
def _inspeccionar_cuencas_postgis_cache() -> Tuple[Dict[str, Any], Optional[str]]:
    return fmdb.inspeccionar_tabla_postgis_generica("cuencas")


@st.cache_data(show_spinner=False, ttl=1800)
def _cargar_cuencas_postgis_cache(
    geom_col: str,
    attr_cols: Tuple[str, ...],
    col_filtro: Optional[str] = None,
    valor_filtro: Optional[str] = None,
) -> Tuple[gpd.GeoDataFrame, Optional[str]]:
    return fmdb.cargar_tabla_postgis_como_gdf(
        tabla="cuencas",
        geom_col=geom_col,
        attr_cols=list(attr_cols),
        col_filtro=col_filtro,
        valor_filtro=valor_filtro,
        limit=4000,
    )


def _descubrir_catalogos_unidades_sihcli() -> Dict[str, Any]:
    encontrados: Dict[str, Any] = {}
    for k, val in list(st.session_state.items()):
        if isinstance(val, gpd.GeoDataFrame) and len(val) >= 2 and "geometry" in val.columns:
            encontrados[f"Sesión activa: {k} ({len(val)} unidades)"] = ("gdf", val)

    try:
        from modules.config import Config
        for attr in sorted(dir(Config)):
            if attr.startswith("_"):
                continue
            val = getattr(Config, attr, None)
            if isinstance(val, str) and any(
                val.lower().endswith(ext) for ext in (".geojson", ".json", ".gpkg", ".parquet", ".shp")
            ):
                if any(
                    kw in attr.lower()
                    for kw in ("cuenca", "subcuenca", "nss", "muni", "vereda", "barrio", "comuna", "subreg", "car")
                ):
                    encontrados[f"Catálogo Config: {attr}"] = ("url_or_path", val)
    except Exception:
        pass
    return encontrados


@st.cache_data(show_spinner=False, ttl=3600)
def _cargar_gdf_desde_fuente(fuente: str) -> gpd.GeoDataFrame:
    import requests

    if fuente.lower().startswith(("http://", "https://")):
        r = requests.get(fuente, timeout=45)
        r.raise_for_status()
        if fuente.lower().endswith(".parquet"):
            gdf = gpd.read_parquet(io.BytesIO(r.content))
        else:
            gdf = gpd.read_file(io.BytesIO(r.content))
    elif fuente.lower().endswith(".parquet"):
        gdf = gpd.read_parquet(fuente)
    else:
        gdf = gpd.read_file(fuente)

    if gdf is not None and not gdf.empty:
        gdf = gdf[gdf.geometry.notna() & (~gdf.geometry.is_empty)].copy()
        if gdf.crs is None:
            gdf = gdf.set_crs(epsg=4326)
    return gdf


_TOKENS_HIDRO = ("nss3", "nss2", "nss1", "subc", "cuenca", "quebrad", "szh", "zh", "ah", "microcuenca", "hidrog")
_TOKENS_TERR = ("etiqueta_unidad", "barrio", "vereda", "comuna", "corregim", "mpio_cnmbr", "municipio", "nom_mpio", "subregion", "car", "territoria", "nombre", "name")
_TOKENS_TECNICOS = ("fid", "id", "ogc_fid", "objectid", "gid", "shape_area", "shape_leng", "area_ha", "area_km2", "cod_subreg", "dpto_ccdgo", "mpio_ccdgo")


def _enriquecer_claves_unicas_cuencas(gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """
    Si el catálogo tiene columnas de nombre de cuenca y código único (p. ej. `nom_nss3` + `nss3`,
    `nom_nss2` + `nss2`, `nom_nss1` + `nss1` o `nombre_cuenca` + `id_cuenca`), crea columnas
    compuestas únicas (`Nombre (Código)`) para evitar disolver homónimos (como varias
    'Q. La Esperanza' o 'SN' dispersas por todo Antioquia) en un solo multipolígono vacío.
    """
    if gdf is None or gdf.empty:
        return gdf
    col_map = {c.lower(): c for c in gdf.columns if c != "geometry"}
    pares = [
        ("nom_nss3", "nss3", "cuenca_nss3_unica"),
        ("nombre_cuenca", "id_cuenca", "cuenca_unica"),
        ("nom_nss2", "nss2", "cuenca_nss2_unica"),
        ("nom_nss1", "nss1", "cuenca_nss1_unica"),
    ]
    g_out = None
    for c_nom_l, c_cod_l, c_dest in pares:
        if c_nom_l in col_map and c_cod_l in col_map and c_dest not in gdf.columns:
            if g_out is None:
                g_out = gdf.copy()
            s_nom = g_out[col_map[c_nom_l]].fillna("").astype(str).str.strip()
            s_cod = g_out[col_map[c_cod_l]].fillna("").astype(str).str.strip()
            g_out[c_dest] = [
                f"{n} ({k})" if (n and k and k not in n) else (n or k or "Sin nombre")
                for n, k in zip(s_nom.tolist(), s_cod.tolist())
            ]
    return g_out if g_out is not None else gdf


def _enriquecer_nombres_si_solo_id(gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """
    Si un GeoJSON cargado (p. ej. Storage o archivo externo) solo posee columnas técnicas
    como `id`/`fid` sin nombres legibles, cruza sus centroides contra `public.territorio_unidades`
    en Supabase PostGIS para asignar el nombre real (`Barrio / Vereda (Código)` y `padre`).
    """
    if gdf is None or gdf.empty:
        return gdf
    non_geom = [c for c in gdf.columns if c != "geometry"]
    if any(c.lower() not in _TOKENS_TECNICOS for c in non_geom):
        return gdf

    try:
        from sqlalchemy import text
        from modules.db_manager import get_engine

        z = gdf.copy()
        if z.crs is None:
            z = z.set_crs(epsg=4326)
        elif z.crs.to_epsg() != 4326:
            z = z.to_crs("+proj=longlat +datum=WGS84 +no_defs")

        engine = get_engine()
        etiquetas: List[str] = []
        padres: List[str] = []
        with engine.begin() as conn:
            conn.execute(text("SET LOCAL statement_timeout = '15s'"))
            if not bool(conn.execute(text("SELECT to_regclass('public.territorio_unidades') IS NOT NULL")).scalar()):
                return gdf
            p = _detectar_prefijo_postgis_en_conn(conn)
            g_tu = (
                f"CASE WHEN {p}ST_SRID(geom_web) IN (0, 4326) "
                f"THEN {p}ST_SetSRID(geom_web, 4326) "
                f"ELSE {p}ST_Transform(geom_web, 4326) END"
            )
            q_hit = text(
                f"SELECT nombre, codigo, padre FROM public.territorio_unidades "
                f"WHERE nivel IN ('barrio_med', 'vereda_med', 'comuna_med', 'mpio') "
                f"AND geom_web IS NOT NULL "
                f"AND {p}ST_Intersects({g_tu}, {p}ST_SetSRID({p}ST_MakePoint(:lo, :la), 4326)) "
                f"ORDER BY area_km2 ASC LIMIT 1"
            )
            for idx_i, (_, row) in enumerate(z.iterrows()):
                pt = row.geometry.representative_point()
                hit = conn.execute(q_hit, {"lo": float(pt.x), "la": float(pt.y)}).fetchone()
                id_raw = str(row.get("id", idx_i))
                if hit and hit[0]:
                    nm = str(hit[0]).strip()
                    cd = str(hit[1] or "").strip()
                    etq = f"{nm} ({cd})" if (cd and cd not in nm) else nm
                    etiquetas.append(etq)
                    padres.append(str(hit[2] or "").strip())
                else:
                    etiquetas.append(f"Unidad #{id_raw}")
                    padres.append("")

        out = gdf.copy()
        out["etiqueta_unidad"] = etiquetas
        out["padre"] = padres
        return out
    except Exception:
        return gdf


def _ordenar_columnas_semanticas(cols: List[str]) -> Tuple[List[str], List[str]]:
    """
    Ordena las columnas poniendo PRIMERO las de Cuencas/Hidrología (NSS3, NSS2, NSS1, SZH, ZH, AH,
    Subcuenca, Cuenca), luego Territorio (Barrio, Vereda, Municipio, Subregión, CAR) y al FINAL
    los identificadores técnicos (`fid`, `id`, `objectid`, `area_ha`).
    Retorna: (lista_ordenada, columnas_hidrograficas_detectadas).
    """
    hidro_cols: List[str] = []
    terr_cols: List[str] = []
    otras_cols: List[str] = []
    tecnicas_cols: List[str] = []

    for c in cols:
        cl = c.lower().strip()
        if cl in _TOKENS_TECNICOS or cl.startswith("cod_") or cl.endswith("_id"):
            tecnicas_cols.append(c)
        elif any(tk in cl for tk in _TOKENS_HIDRO) or cl in ("ah", "zh", "szh"):
            hidro_cols.append(c)
        elif any(tk in cl for tk in _TOKENS_TERR):
            terr_cols.append(c)
        else:
            otras_cols.append(c)

    # Ordenar hidrográficas de lo más fino (NSS3/cuenca) a lo más macro (AH)
    def _rank_hidro(name: str) -> int:
        nl = name.lower()
        for idx, k in enumerate(("cuenca_nss3_unica", "cuenca_unica", "cuenca_nss2_unica", "cuenca_nss1_unica", "nom_nss3", "nss3", "subc", "cuenca", "quebrad", "nom_nss2", "nss2", "nom_nss1", "nss1", "nom_szh", "szh", "zh", "ah")):
            if k in nl:
                return idx
        return 50

    hidro_cols.sort(key=_rank_hidro)
    ordenadas = hidro_cols + terr_cols + otras_cols + tecnicas_cols
    return ordenadas, hidro_cols


def _elegir_columna_nombre(gdf: gpd.GeoDataFrame) -> str:
    cols = [c for c in gdf.columns if c != "geometry"]
    if not cols:
        return "index"
    ordenadas, _ = _ordenar_columnas_semanticas(cols)
    return ordenadas[0] if ordenadas else cols[0]


def _detectar_columna_filtro_padre(gdf: gpd.GeoDataFrame, col_nom: str) -> Optional[str]:
    candidatas = [
        "padre", "subregion", "car", "territoria", "territorio",
        "comuna", "nombre_comuna", "corregimiento", "mpio_cnmbr", "municipio",
        "nom_mpio", "nom_szh", "szh", "zh", "ah", "nss1", "nss2", "tipo",
    ]
    col_map = {c.lower(): c for c in gdf.columns if c != "geometry"}
    for cand in candidatas:
        real_c = col_map.get(cand)
        if real_c and real_c != col_nom:
            n_u = int(gdf[real_c].dropna().astype(str).nunique())
            if 2 <= n_u <= 150:
                return real_c
    return None


def _disolver_unidades_por_columna(
    gdf: gpd.GeoDataFrame,
    col_nom: str,
) -> Tuple[gpd.GeoDataFrame, bool]:
    g = gdf.copy()
    g[col_nom] = g[col_nom].fillna("Sin nombre").astype(str).str.strip()
    n_rows = len(g)
    n_uniq = int(g[col_nom].nunique())
    if n_rows <= n_uniq:
        return g, False

    g["geometry"] = g.geometry.buffer(0)
    g = g[g.geometry.notna() & (~g.geometry.is_empty)].copy()
    g_dis = g[[col_nom, "geometry"]].dissolve(by=col_nom, as_index=False)
    return g_dis, True


def _render_graficos_y_descargas_matriz(
    df_m: pd.DataFrame,
    gdf_m: Optional[gpd.GeoDataFrame],
    key_prefix: str,
    titulo_reporte: str,
) -> None:
    """Renderiza tabla, Ranking Top 20 categórico, Plano Melton vs D2D y descargas."""
    st.dataframe(df_m, width="stretch", hide_index=True)

    if "Indice_Torrencialidad_ITMF" in df_m.columns and "Unidad_Analisis" in df_m.columns:
        ch1, ch2 = st.columns(2)
        with ch1:
            top_df = df_m.head(20).copy()
            top_df["Unidad_Label"] = top_df["Unidad_Analisis"].astype(str)
            colores_bar = [
                "#dc2626" if (pd.notna(v) and float(v) >= 75)
                else ("#ea580c" if (pd.notna(v) and float(v) >= 55) else ("#d97706" if (pd.notna(v) and float(v) >= 30) else "#15803d"))
                for v in top_df["Indice_Torrencialidad_ITMF"]
            ]
            fig_rk = go.Figure(data=[go.Bar(
                x=top_df["Indice_Torrencialidad_ITMF"],
                y=top_df["Unidad_Label"],
                orientation="h",
                marker_color=colores_bar,
                text=[f"{float(v):.1f}" if pd.notna(v) else "" for v in top_df["Indice_Torrencialidad_ITMF"]],
                textposition="auto",
            )])
            fig_rk.update_layout(
                title="Ranking de Torrencialidad I_TMF (Top 20 unidades)",
                xaxis=dict(title="I_TMF (0–100)", range=[0, 105]),
                yaxis=dict(type="category", autorange="reversed"),
                height=max(380, min(620, 26 * len(top_df) + 80)),
                margin=dict(l=10, r=20, t=40, b=20),
            )
            st.plotly_chart(fig_rk, width="stretch")

        with ch2:
            if "Numero_Melton" in df_m.columns and "D2D_Fractal" in df_m.columns:
                fig_sc = go.Figure(data=[go.Scatter(
                    x=df_m["Numero_Melton"],
                    y=df_m["D2D_Fractal"],
                    mode="markers+text" if len(df_m) <= 15 else "markers",
                    text=df_m["Unidad_Analisis"].astype(str) if len(df_m) <= 15 else None,
                    textposition="top center",
                    hovertext=[
                        f"{r['Unidad_Analisis']}<br>I_TMF={r.get('Indice_Torrencialidad_ITMF')} ({r.get('Categoria_Torrencialidad')})<br>"
                        f"Ct={r.get('Coef_Torrencialidad_Ct')} | Melton={r.get('Numero_Melton')}<br>"
                        f"TWI={r.get('Area_Critica_Inundacion_TWI_pct')}% | SPI={r.get('Area_Critica_Torrencial_SPI_pct')}%"
                        for _, r in df_m.iterrows()
                    ],
                    marker=dict(
                        size=11,
                        color=df_m["Indice_Torrencialidad_ITMF"],
                        colorscale="YlOrRd",
                        cmin=0, cmax=100,
                        showscale=True,
                        colorbar=dict(title="I_TMF"),
                        line=dict(width=1, color="#0f172a"),
                    ),
                )])
                fig_sc.add_vline(x=0.30, line_dash="dash", line_color="#dc2626", annotation_text="Melton = 0.30 (Detritos)")
                fig_sc.update_layout(
                    title="Plano Torrencialidad: Número de Melton (M) vs. Dimensión Fractal (D₂D)",
                    xaxis_title="Número de Melton (M)",
                    yaxis_title="Dimensión Fractal de Red (D₂D)",
                    height=420,
                    margin=dict(l=20, r=20, t=40, b=20),
                )
                st.plotly_chart(fig_sc, width="stretch")

    ex1, ex2, ex3, ex4 = st.columns(4)
    ex1.download_button(
        "📊 Excel Matriz Maestra (.xlsx)",
        data=fhr.exportar_matriz_maestra_excel_bytes(df_m),
        file_name=f"{key_prefix}.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        type="primary",
        key=f"{key_prefix}_dl_xlsx",
        width="stretch",
        help="Descarga la Matriz Maestra formateada en Excel (.xlsx) con encabezados ejecutivos y hoja anexa de Diccionario de Fórmulas.",
    )
    ex2.download_button(
        "📄 CSV Matriz Maestra (.csv)",
        data=df_m.to_csv(index=False).encode("utf-8"),
        file_name=f"{key_prefix}.csv",
        mime="text/csv",
        key=f"{key_prefix}_dl_csv",
        width="stretch",
        help="Descarga la tabla completa en texto plano UTF-8 (.csv) lista para importar en Python, R, Power BI o QGIS.",
    )
    if gdf_m is not None and not gdf_m.empty:
        ex3.download_button(
            "🌐 GeoJSON Temático (QGIS)",
            data=gdf_m.to_json().encode("utf-8"),
            file_name=f"{key_prefix}.geojson",
            mime="application/geo+json",
            key=f"{key_prefix}_dl_gj",
            width="stretch",
            help="Descarga los polígonos del lote actual en EPSG:4326 con todas las métricas morfométricas y de torrencialidad para abrir en QGIS.",
        )
    elif {"Lat_Centroide", "Lon_Centroide"}.issubset(df_m.columns):
        df_pt = df_m.dropna(subset=["Lat_Centroide", "Lon_Centroide"]).copy()
        if not df_pt.empty:
            gdf_pts = gpd.GeoDataFrame(
                df_pt,
                geometry=[Point(float(lon), float(lat)) for lon, lat in zip(df_pt["Lon_Centroide"], df_pt["Lat_Centroide"])],
                crs="EPSG:4326",
            )
            for col in list(gdf_pts.columns):
                if col != "geometry" and str(gdf_pts[col].dtype).startswith(("datetime", "datetimetz")):
                    gdf_pts[col] = gdf_pts[col].astype(str)
            ex3.download_button(
                "🌐 GeoJSON Centroides (QGIS)",
                data=gdf_pts.to_json().encode("utf-8"),
                file_name=f"{key_prefix}_centroides.geojson",
                mime="application/geo+json",
                key=f"{key_prefix}_dl_gj_pts",
                width="stretch",
                help="Descarga una capa puntual ligera con el centroide de cada unidad y todos sus atributos. Para polígonos completos usa el botón GeoJSON Full-Res arriba.",
            )
    ex4.download_button(
        "🖨️ Reporte Ejecutivo (HTML → PDF)",
        data=fhr.construir_reporte_html_matriz_maestra(df_m, titulo=titulo_reporte).encode("utf-8"),
        file_name=f"{key_prefix}.html",
        mime="text/html",
        key=f"{key_prefix}_dl_html",
        width="stretch",
        help="Descarga un reporte ejecutivo autocontenido en HTML con botón de impresión directa a PDF horizontal (A4 landscape).",
    )


# ==============================================================================
# 2B. MAPA POLIGONAL TEMÁTICO INTERACTIVO DESDE VISTA SQL (1,597+ CUENCAS NSS3)
# ==============================================================================
_TEMATICAS_VISTA_SQL: Dict[str, Dict[str, Any]] = {
    "indice_torrencialidad_itmf": {
        "label": "⚡ Índice de Torrencialidad I_TMF (0–100)",
        "unidad": "/ 100",
        "cortes": [30.0, 55.0, 75.0],
        "colores": ["#15803d", "#d97706", "#ea580c", "#dc2626"],
        "etiquetas": ["Baja (<30)", "Moderada (30–55)", "Alta (55–75)", "Muy Alta / Crítica (≥75)"],
    },
    "numero_melton": {
        "label": "🏔️ Número de Melton (M — Flujos de detritos ≥0.30)",
        "unidad": "",
        "cortes": [0.10, 0.20, 0.30],
        "colores": ["#0d9488", "#eab308", "#f97316", "#b91c1c"],
        "etiquetas": ["Fluvial suave (<0.10)", "Moderado (0.10–0.20)", "Creciente rápida (0.20–0.30)", "Detritos / Torrencial (≥0.30)"],
    },
    "d2d_fractal": {
        "label": "🌊 Dimensión Fractal de Red (D₂D)",
        "unidad": "",
        "cortes": [1.20, 1.32, 1.45],
        "colores": ["#bae6fd", "#38bdf8", "#0284c7", "#1e3a8a"],
        "etiquetas": ["Simple (<1.20)", "Media (1.20–1.32)", "Ramificada (1.32–1.45)", "Muy densa (≥1.45)"],
    },
    "area_critica_inundacion_twi_pct": {
        "label": "💧 Zonas Críticas de Acumulación / Inundación TWI (%)",
        "unidad": "%",
        "cortes": [5.0, 8.5, 11.5],
        "colores": ["#e0f2fe", "#38bdf8", "#0284c7", "#1d4ed8"],
        "etiquetas": ["Baja (<5%)", "Moderada (5–8.5%)", "Alta (8.5–11.5%)", "Muy Alta (≥11.5%)"],
    },
    "area_critica_torrencial_spi_pct": {
        "label": "🔥 Corredores Críticos de Torrencialidad SPI (%)",
        "unidad": "%",
        "cortes": [1.5, 3.5, 6.0],
        "colores": ["#fef3c7", "#f59e0b", "#ea580c", "#b91c1c"],
        "etiquetas": ["Bajo (<1.5%)", "Moderado (1.5–3.5%)", "Alto (3.5–6%)", "Crítico (≥6%)"],
    },
    "bosque_natural_pct": {
        "label": "🌳 Cobertura de Bosque / Vegetación Natural (%)",
        "unidad": "%",
        "cortes": [25.0, 50.0, 75.0],
        "colores": ["#fef08a", "#86efac", "#16a34a", "#14532d"],
        "etiquetas": ["Muy baja (<25%)", "Media-baja (25–50%)", "Alta (50–75%)", "Muy alta (≥75%)"],
    },
    "urbano_impermeable_pct": {
        "label": "🏙️ Huella Urbana / Impermeable (%)",
        "unidad": "%",
        "cortes": [5.0, 20.0, 50.0],
        "colores": ["#e2e8f0", "#c084fc", "#9333ea", "#581c87"],
        "etiquetas": ["Rural (<5%)", "Periurbana (5–20%)", "Urbana (20–50%)", "Altamente impermeable (≥50%)"],
    },
}


def _color_valor_tematico(val: Any, cfg_tema: Dict[str, Any]) -> str:
    if val is None:
        return "#cbd5e1"
    try:
        fv = float(val)
        if pd.isna(fv):
            return "#cbd5e1"
    except Exception:
        return "#cbd5e1"
    cortes = cfg_tema["cortes"]
    colores = cfg_tema["colores"]
    for idx_c, lim in enumerate(cortes):
        if fv < lim:
            return colores[idx_c]
    return colores[-1]


_NIVEL_CORO_META: Dict[str, Tuple[int, str, bool]] = {
    # nivel_analisis: (orden_jerarquico, etiqueta_bonita, es_macro_contorno)
    "cuenca_nss3_unica": (1, "🌊 Cuencas NSS3 (Microcuencas)", False),
    "cuenca_nss2_unica": (2, "🌊 Cuencas NSS2", False),
    "cuenca_nss1_unica": (3, "🌊 Cuencas NSS1", False),
    "nom_szh": (4, "🌊 Subzonas Hidrográficas (SZH)", True),
    "nomzh": (5, "🌊 Zonas Hidrográficas (ZH)", True),
    "nomah": (6, "🌊 Áreas Hidrográficas (AH)", True),
    "barrio_med": (7, "🏙️ Barrios de Medellín", False),
    "vereda_med": (8, "🌿 Veredas de Medellín", False),
    "comuna_med": (9, "🏛️ Comunas de Medellín", True),
    "correg_med": (10, "🌾 Corregimientos de Medellín", True),
    "mpio": (11, "🏛️ Municipios de Antioquia", False),
    "subregion": (12, "🌄 Subregiones de Antioquia", True),
    "car": (13, "🛡️ Autoridades Ambientales (CAR)", True),
    "depto": (14, "🗺️ Departamento (Antioquia)", True),
}

SGC_WMS_MGC_2023 = (
    "https://srvags.sgc.gov.co/arcgis/services/Mapa_Geologico_Colombia/"
    "Mapa_Geologico_Colombia_V2023/MapServer/WMSServer"
)
SGC_WMS_MOV_MASA_100K = (
    "https://srvags.sgc.gov.co/arcgis/services/Mapa_Nacional_Amenaza_Mov_Masa_100K/"
    "Mapa_Nacional_Amenaza_Movimientos_Masa_100K/MapServer/WMSServer"
)


def _construir_mapa_coropletico_vista_sql(
    geojson_dict: Dict[str, Any],
    campo_tematico: str,
    titulo_capa: str,
    fondo_inicial: str = "Mapa Claro (Esri)",
    opacidad_relleno: float = 0.70,
    nivel_visible_defecto: Optional[str] = None,
    incluir_sgc_wms: bool = True,
) -> Any:
    """
    Construye un mapa Folium coroplético interactivo MULTI-CAPA desde la Vista SQL:
      - Separa automáticamente los polígonos por `nivel_analisis` en capas independientes
        activables/desactivables desde el selector de capas (`LayerControl(collapsed=False)`).
      - Cuando hay múltiples niveles (`(Todos los niveles)`), enciende por defecto UNA sola
        capa principal (`cuenca_nss3_unica` o la elegida) para evitar que polígonos macro
        (`depto`, `nomah`, `subregion`) tapen el mapa; las capas macro usan relleno translúcido
        y borde discontinuo para permitir superposición legible.
      - Incluye capas WMS oficiales del Servicio Geológico Colombiano (SGC) opcionales.
    """
    import html as _html
    import folium
    from folium import plugins

    cfg = _TEMATICAS_VISTA_SQL.get(campo_tematico, _TEMATICAS_VISTA_SQL["indice_torrencialidad_itmf"])
    feats = geojson_dict.get("features") or []

    # Agrupar features por `nivel_analisis`
    grupos_por_nivel: Dict[str, List[Dict[str, Any]]] = {}
    for ft in feats:
        nv = str((ft.get("properties") or {}).get("nivel_analisis") or titulo_capa or "Unidades").strip()
        grupos_por_nivel.setdefault(nv, []).append(ft)

    niveles_ordenados = sorted(
        grupos_por_nivel.keys(),
        key=lambda k: (_NIVEL_CORO_META.get(k, (50, k, False))[0], k),
    )

    # Elegir capa visible por defecto (evita superponer Antioquia entera sobre las 1,596 cuencas)
    if len(niveles_ordenados) == 1:
        niv_activo_def = niveles_ordenados[0]
    elif nivel_visible_defecto and nivel_visible_defecto in grupos_por_nivel:
        niv_activo_def = nivel_visible_defecto
    elif "cuenca_nss3_unica" in grupos_por_nivel:
        niv_activo_def = "cuenca_nss3_unica"
    elif "mpio" in grupos_por_nivel:
        niv_activo_def = "mpio"
    else:
        niv_activo_def = niveles_ordenados[0] if niveles_ordenados else ""

    # Calcular bounds usando la capa visible por defecto (o todas si está vacía)
    feats_fit = grupos_por_nivel.get(niv_activo_def) or feats
    lons: List[float] = []
    lats: List[float] = []
    for feat in feats_fit:
        geom = feat.get("geometry") or {}
        coords = geom.get("coordinates") or []
        gtype = geom.get("type", "")
        if gtype == "Polygon" and coords and coords[0]:
            for pt in coords[0][:: max(1, len(coords[0]) // 8)]:
                lons.append(float(pt[0]))
                lats.append(float(pt[1]))
        elif gtype == "MultiPolygon":
            for poly in coords:
                if poly and poly[0]:
                    for pt in poly[0][:: max(1, len(poly[0]) // 6)]:
                        lons.append(float(pt[0]))
                        lats.append(float(pt[1]))

    if lons and lats:
        lat_c = 0.5 * (min(lats) + max(lats))
        lon_c = 0.5 * (min(lons) + max(lons))
        bounds_fit = [[min(lats), min(lons)], [max(lats), max(lons)]]
    else:
        lat_c, lon_c = 6.55, -75.55
        bounds_fit = None

    m = folium.Map(location=[lat_c, lon_c], zoom_start=8, tiles=None, control_scale=True, prefer_canvas=True)

    folium.TileLayer(
        tiles="https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Light_Gray_Base/MapServer/tile/{z}/{y}/{x}",
        attr="Esri World Gray Canvas",
        name="⬜ Mapa Claro (Esri)",
        overlay=False, control=True, show=(fondo_inicial == "Mapa Claro (Esri)"), max_zoom=16,
    ).add_to(m)
    folium.TileLayer(
        tiles="https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
        attr="Esri World Imagery",
        name="🛰️ Satelital (Esri)",
        overlay=False, control=True, show=(fondo_inicial == "Satelital (Esri)"), max_zoom=19,
    ).add_to(m)
    folium.TileLayer(
        tiles="OpenStreetMap",
        name="🗺️ OpenStreetMap",
        overlay=False, control=True, show=(fondo_inicial == "OpenStreetMap"),
    ).add_to(m)
    folium.TileLayer(
        tiles="https://tile.opentopomap.org/{z}/{x}/{y}.png",
        attr="© OpenTopoMap",
        name="⛰️ Topográfico (OpenTopoMap)",
        overlay=False, control=True, show=(fondo_inicial == "Topográfico (OpenTopoMap)"), max_zoom=17,
    ).add_to(m)

    props_ej = (feats[0].get("properties") or {}) if feats else {}
    campos_tt_cand = [
        ("nivel_analisis", "Nivel:"),
        ("unidad_analisis", "Unidad / Cuenca:"),
        ("padre_territorio", "Subzona / Padre:"),
        ("area_km2", "Área (km²):"),
        ("indice_torrencialidad_itmf", "I_TMF (0–100):"),
        ("categoria_torrencialidad", "Categoría:"),
        ("numero_melton", "Melton (M):"),
        ("d2d_fractal", "D₂D Fractal:"),
        ("area_critica_inundacion_twi_pct", "Inundación TWI (%):"),
        ("area_critica_torrencial_spi_pct", "Torrencialidad SPI (%):"),
        ("bosque_natural_pct", "Bosque (%):"),
        ("fuente_geometria", "Fuente geom:"),
    ]
    tt_fields = [c for c, _ in campos_tt_cand if c in props_ej]
    tt_aliases = [al for c, al in campos_tt_cand if c in props_ej]
    op_eff = float(max(0.15, min(0.95, opacidad_relleno)))

    # Crear un FeatureGroup independiente por cada nivel de unidad de análisis
    for niv_k in niveles_ordenados:
        f_list = grupos_por_nivel[niv_k]
        _, lbl_niv, es_macro = _NIVEL_CORO_META.get(niv_k, (50, f"🗺️ {niv_k}", False))
        mostrar_ahora = (niv_k == niv_activo_def)
        # Si hay varios niveles, las capas macro se renderizan con contorno más claro y relleno más suave
        es_overlay_macro = es_macro and len(niveles_ordenados) > 1

        def _make_style(is_macro_ov: bool, op_base: float):
            def _style_fn(feat: Dict[str, Any]) -> Dict[str, Any]:
                props = feat.get("properties") or {}
                fill_c = _color_valor_tematico(props.get(campo_tematico), cfg)
                if is_macro_ov:
                    return {
                        "fillColor": fill_c,
                        "color": "#0f172a",
                        "weight": 1.8,
                        "dashArray": "5,4",
                        "fillOpacity": round(op_base * 0.35, 2),
                    }
                return {
                    "fillColor": fill_c,
                    "color": "#334155",
                    "weight": 0.6,
                    "fillOpacity": op_base,
                }
            return _style_fn

        def _highlight_fn(_: Dict[str, Any]) -> Dict[str, Any]:
            return {
                "color": "#0f172a",
                "weight": 2.4,
                "fillOpacity": min(0.92, op_eff + 0.16),
            }

        fg_niv = folium.FeatureGroup(name=f"{lbl_niv} ({len(f_list):,})", show=mostrar_ahora)
        folium.GeoJson(
            data={"type": "FeatureCollection", "features": f_list},
            style_function=_make_style(es_overlay_macro, op_eff),
            highlight_function=_highlight_fn,
            tooltip=folium.GeoJsonTooltip(
                fields=tt_fields,
                aliases=tt_aliases,
                sticky=True,
                style="font-family:Segoe UI,Arial,sans-serif;font-size:11.5px;",
            ) if tt_fields else None,
        ).add_to(fg_niv)
        fg_niv.add_to(m)

    # Capas oficiales del Servicio Geológico Colombiano (SGC) vía WMS (desactivadas por defecto)
    if incluir_sgc_wms:
        folium.WmsTileLayer(
            url=SGC_WMS_MGC_2023,
            name="🪨 Geología Oficial SGC V2023 (WMS)",
            layers="733",
            fmt="image/png",
            transparent=True,
            version="1.3.0",
            attr="Servicio Geológico Colombiano (SGC)",
            overlay=True,
            control=True,
            show=False,
            opacity=0.68,
        ).add_to(m)
        folium.WmsTileLayer(
            url=SGC_WMS_MOV_MASA_100K,
            name="⚠️ Amenaza Mov. Masa 100K SGC (WMS)",
            layers="0",
            fmt="image/png",
            transparent=True,
            version="1.3.0",
            attr="Servicio Geológico Colombiano (SGC)",
            overlay=True,
            control=True,
            show=False,
            opacity=0.60,
        ).add_to(m)

    plugins.Fullscreen(position="topleft", title="Pantalla Completa", title_cancel="Salir", force_separate_button=True).add_to(m)
    plugins.MeasureControl(position="topleft", primary_length_unit="kilometers", primary_area_unit="hectares").add_to(m)
    plugins.MousePosition(position="bottomright", separator=" , ", prefix="WGS84:", num_digits=5).add_to(m)
    folium.LayerControl(collapsed=False, position="topright").add_to(m)

    if bounds_fit is not None:
        m.fit_bounds(bounds_fit, padding=(14, 14))

    filas_ley = [
        f"<div style='font-weight:700;margin-bottom:4px;color:#0f172a;'>{_html.escape(cfg['label'])}</div>",
        f"<div style='font-size:10px;color:#475569;margin-bottom:5px;'>{_html.escape(titulo_capa)} · {len(niveles_ordenados)} capa(s) · {len(feats):,} polígonos</div>",
    ]
    for col_hex, etq in zip(cfg["colores"], cfg["etiquetas"]):
        filas_ley.append(
            f"<div><span style='display:inline-block;width:11px;height:11px;background:{col_hex};"
            f"border:1px solid #334155;vertical-align:middle;margin-right:6px;'></span>{_html.escape(etq)}</div>"
        )
    leyenda_html = (
        '<div style="position:fixed;bottom:22px;left:14px;z-index:999;background:rgba(255,255,255,0.95);'
        'border:1px solid #cbd5e1;border-radius:8px;padding:9px 12px;font-family:Segoe UI,Arial,sans-serif;'
        'font-size:11px;color:#0f172a;box-shadow:0 2px 8px rgba(15,23,42,0.18);line-height:1.5;">'
        + "".join(filas_ley)
        + "</div>"
    )
    m.get_root().html.add_child(folium.Element(leyenda_html))
    return m


# ==============================================================================
# 2C. CAJAS DE INTERPRETACIÓN AUTOMÁTICA (I_TMF Y DESGLOSE DE COMPONENTES)
# ==============================================================================
def _construir_interpretacion_itmf_html(res_hr: Dict[str, Any]) -> str:
    """
    Genera una caja ejecutiva de interpretación hidromorfológica automática para los
    resultados del Índice de Torrencialidad Morfométrica–Fractal (I_TMF) y sus KPIs.
    """
    import html as _html

    torr = res_hr.get("torrencialidad") or {}
    sd = (res_hr.get("hidro") or {}).get("stats_dem") or {}
    frac = res_hr.get("fractal") or {}

    nom = _html.escape(str(res_hr.get("nombre_territorio") or "Territorio"))
    itmf = float(torr.get("indice_torrencialidad_tmf") or 0.0)
    col_t = str(torr.get("color_hex") or "#0f766e")
    ct = float(torr.get("coef_torrencialidad_ct") or 0.0)
    melton = float(torr.get("numero_melton") or 0.0)
    dd = float(torr.get("densidad_drenaje_dd") or 0.0)
    n1 = int(torr.get("n_cauces_orden1") or 0)

    area_km2 = float(sd.get("area_km2") or 0.0)
    pend_m = float(sd.get("pendiente_media_pct") or 0.0)
    pend_p90 = float(sd.get("pendiente_p90_pct") or 0.0)
    twi_pct = float(sd.get("pct_area_inundacion_twi") or 0.0)
    twi_ha = float(sd.get("area_inundacion_ha") or 0.0)
    spi_pct = float(sd.get("pct_area_torrencial_spi") or 0.0)
    spi_ha = float(sd.get("area_torrencial_ha") or 0.0)
    orden_s = int(frac.get("orden_strahler_max") or sd.get("orden_strahler_d8") or 0)
    d2d = frac.get("dimension_fractal_2d")
    rb = frac.get("relacion_bifurcacion_rb")
    long_km = float(sd.get("longitud_red_d8_km") or 0.0)
    pct_bosq = res_hr.get("pct_bosque")
    pct_urb = res_hr.get("pct_urbano")

    # 1) Síntesis de severidad global
    if itmf >= 75.0:
        sintesis_cat = (
            f"<b>{nom}</b> registra una torrencialidad <b>Muy Alta / Crítica ({itmf:.1f}/100)</b>: "
            "su geometría, relieve y densidad de drenaje favorecen tiempos de concentración muy cortos y "
            "respuestas hidrológicas súbitas frente a aguaceros intensos."
        )
    elif itmf >= 55.0:
        sintesis_cat = (
            f"<b>{nom}</b> presenta una torrencialidad <b>Alta ({itmf:.1f}/100)</b>: "
            "existe una alta eficiencia de evacuación hacia el cauce principal, con potencial de crecientes "
            "rápidas y arrastre de sedimentos durante lluvias convectivas."
        )
    elif itmf >= 30.0:
        sintesis_cat = (
            f"<b>{nom}</b> exhibe una torrencialidad <b>Moderada ({itmf:.1f}/100)</b>: "
            "combina sectores de ladera con escorrentía ágil y tramos intermedios capaces de amortiguar "
            "parcialmente los picos de caudal."
        )
    else:
        sintesis_cat = (
            f"<b>{nom}</b> muestra una torrencialidad global <b>Baja ({itmf:.1f}/100)</b>: "
            "a la escala espacial analizada predomina una respuesta fluvial gradual y una mayor capacidad "
            "de almacenamiento en valles y planicies."
        )

    # 2) Mecanismo físico (Melton + Ct + efecto de escala macro)
    if melton >= 0.30:
        txt_melton = (
            f"El <b>Número de Melton (M = {melton:.3f} ≥ 0.30)</b> supera el umbral clásico de "
            "susceptibilidad a <b>avenidas torrenciales y flujos de detritos</b>, reforzado por una "
            f"pendiente media de <b>{pend_m:.1f}%</b> (P90: {pend_p90:.1f}%) y C<sub>t</sub> = <b>{ct:.3f}</b>."
        )
    elif melton >= 0.15:
        txt_melton = (
            f"El <b>Número de Melton (M = {melton:.3f})</b> se ubica en rango transicional (0.15–0.30): "
            f"aunque predomina transporte fluvial rápido (pendiente media <b>{pend_m:.1f}%</b>, P90: {pend_p90:.1f}%), "
            "pueden activarse crecientes súbitas en cabeceras empinadas."
        )
    else:
        txt_melton = (
            f"El <b>Número de Melton (M = {melton:.3f} &lt; 0.30)</b> y C<sub>t</sub> = <b>{ct:.3f}</b> "
            f"indican régimen predominantemente <b>fluvial / de amortiguamiento</b> a escala integrada "
            f"(pendiente media <b>{pend_m:.1f}%</b>, P90: {pend_p90:.1f}%)."
        )

    nota_escala = ""
    if area_km2 >= 500.0:
        nota_escala = (
            f"<div style='margin-top:6px;padding:7px 10px;background:#fefce8;border-left:3px solid #ca8a04;"
            f"border-radius:6px;font-size:0.80rem;color:#713f12;'>"
            f"<b>🔎 Efecto de escala macro ({area_km2:,.0f} km²):</b> En territorios extensos (departamentos, CARs o subregiones), "
            f"los indicadores dependientes del área (M ∝ 1/√A y C<sub>t</sub>) se promedian entre vertientes escarpadas y planicies "
            f"aluviales, reduciendo el I<sub>TMF</sub> agregado. Para alertas locales de crecientes torrenciales, cruza este resultado "
            f"con la escala <b>NSS3 (1,596 microcuencas)</b> en la pestaña <i>Tabla SQL Acumulada</i>.</div>"
        )

    # 3) Balance Inundación (TWI) vs. Torrencialidad (SPI) y red Horton-Strahler
    if twi_pct >= spi_pct * 2.0 and twi_pct >= 5.0:
        bal_twi_spi = (
            f"Predomina la huella de <b>acumulación / inundación lenta (TWI: {twi_pct:.1f}% · {twi_ha:,.1f} ha)</b> "
            f"sobre los corredores erosivos de alta energía (<b>SPI: {spi_pct:.1f}% · {spi_ha:,.1f} ha</b>)."
        )
    elif spi_pct >= 3.5:
        bal_twi_spi = (
            f"Destacan los <b>corredores críticos de potencia torrencial (SPI: {spi_pct:.1f}% · {spi_ha:,.1f} ha)</b>, "
            f"junto a <b>{twi_pct:.1f}% ({twi_ha:,.1f} ha)</b> de zonas bajas de convergencia TWI."
        )
    else:
        bal_twi_spi = (
            f"Se delimitan <b>{twi_pct:.1f}% ({twi_ha:,.1f} ha)</b> en zonas de convergencia/anegamiento (TWI) "
            f"y <b>{spi_pct:.1f}% ({spi_ha:,.1f} ha)</b> en corredores de alta potencia de corriente (SPI)."
        )

    det_red = []
    if orden_s > 0:
        det_red.append(f"Orden Strahler <b>{orden_s}</b>")
    if d2d is not None:
        det_red.append(f"D<sub>2D</sub> = <b>{float(d2d):.3f}</b>")
    if rb is not None:
        det_red.append(f"R<sub>b</sub> = <b>{float(rb):.2f}</b>")
    if long_km > 0:
        det_red.append(f"L<sub>red</sub> = <b>{long_km:,.1f} km</b> (D<sub>d</sub> = {dd:.2f} km/km², N₁ = {n1:,})")
    txt_red = " · ".join(det_red)

    txt_cov = ""
    if pct_bosq is not None and pct_urb is not None:
        if pct_urb >= 25.0:
            txt_cov = f" La impermeabilización urbana (<b>{pct_urb:.1f}%</b>) frente a <b>{pct_bosq:.1f}%</b> de cobertura natural acelera la escorrentía directa."
        elif pct_bosq >= 55.0:
            txt_cov = f" La cobertura boscosa/natural (<b>{pct_bosq:.1f}%</b>; urbano: {pct_urb:.1f}%) aporta regulación hídrica e interceptación de lluvia."
        else:
            txt_cov = f" Cobertura actual: <b>{pct_bosq:.1f}%</b> natural y <b>{pct_urb:.1f}%</b> urbana/impermeable."

    return (
        f'<div style="border:1px solid #cbd5e1;border-left:5px solid {col_t};border-radius:10px;'
        f'padding:11px 15px;background:#f8fafc;margin:8px 0 14px 0;">'
        f'<div style="font-weight:700;font-size:0.90rem;color:#0f172a;margin-bottom:5px;">'
        f'🧠 Interpretación Hidromorfológica de Resultados — {nom}</div>'
        f'<ul style="margin:0;padding-left:18px;font-size:0.82rem;color:#334155;line-height:1.52;">'
        f'<li><b>Diagnóstico global:</b> {sintesis_cat}</li>'
        f'<li><b>Régimen físico (Melton y C<sub>t</sub>):</b> {txt_melton}</li>'
        f'<li><b>Zonas críticas (TWI vs. SPI) y cobertura:</b> {bal_twi_spi}{txt_cov}</li>'
        + (f'<li><b>Arquitectura de la red D8:</b> {txt_red}.</li>' if txt_red else '')
        + f'</ul>{nota_escala}</div>'
    )


def _construir_interpretacion_desglose_html(res_hr: Dict[str, Any]) -> str:
    """
    Genera una caja de lectura explicativa del gráfico de barras del Desglose de I_TMF:
    identifica el componente impulsor dominante, el factor amortiguador, la escala de color
    y las prioridades de gestión del riesgo y restauración hídrica.
    """
    import html as _html

    torr = res_hr.get("torrencialidad") or {}
    comp_d = torr.get("componentes_0_100") or {}
    if not comp_d:
        return ""

    ordenados = sorted(comp_d.items(), key=lambda kv: float(kv[1]), reverse=True)
    top_k, top_v = ordenados[0]
    low_k, low_v = ordenados[-1]
    seg_txt = ""
    if len(ordenados) >= 2:
        sec_k, sec_v = ordenados[1]
        seg_txt = f", seguido por <b>{_html.escape(sec_k)}</b> (<b>{float(sec_v):.1f}/100</b>)"

    top_low = top_k.lower()
    if "impermeabil" in top_low or "cobertura" in top_low:
        accion = (
            "Priorizar <b>drenaje urbano sostenible (SUDS)</b>, desacople de techos/vías impermeables, "
            "restauración de retiros de quebrada y cobertura vegetal en zonas de recarga para abatir picos de escorrentía."
        )
    elif "relieve" in top_low or "melton" in top_low:
        accion = (
            "Priorizar <b>alertas tempranas comunitarias en cabeceras</b>, control geotécnico/bioingeniería en laderas "
            "críticas (SPI) y restricción estricta de ocupación sobre abanicos y cauces torrenciales."
        )
    elif "estructural" in top_low or "encajonamiento" in top_low:
        accion = (
            "El drenaje muestra <b>fuerte control estructural y baja sinuosidad</b> (flujo rápido y confinado): "
            "proteger rondas hídricas en cañones encajonados, evitar estrangulamientos en puentes/box-culverts y "
            "estabilizar taludes laterales con franjas ribereñas."
        )
    elif "fractal" in top_low:
        accion = (
            "La alta <b>complejidad fractal y ramificación de la red</b> integra rápidamente aportes desde múltiples "
            "tributarios: proteger nacimientos de Orden 1 y mantener corredores boscosos riparios que retarden el tránsito."
        )
    else:
        accion = (
            "La alta <b>densidad de cabeceras (C<sub>t</sub> = D₁·D<sub>d</sub>)</b> exige restaurar microcuencas "
            "de Orden 1, ampliar capacidad de infiltración del suelo y monitorear lluvias intensas en partes altas."
        )

    return (
        f'<div style="border:1px solid #cbd5e1;border-left:5px solid #0f766e;border-radius:10px;'
        f'padding:11px 15px;background:#f8fafc;margin:6px 0 12px 0;">'
        f'<div style="font-weight:700;font-size:0.89rem;color:#0f172a;margin-bottom:5px;">'
        f'🧭 Lectura del Desglose de Componentes (I<sub>TMF</sub> = {float(torr.get("indice_torrencialidad_tmf") or 0.0):.1f} / 100)</div>'
        f'<ul style="margin:0;padding-left:18px;font-size:0.81rem;color:#334155;line-height:1.52;">'
        f'<li><b>Motor principal del índice:</b> El mayor aporte proviene de <b>{_html.escape(top_k)}</b> '
        f'(<b>{float(top_v):.1f}/100</b>){seg_txt}.</li>'
        f'<li><b>Factor de menor presión / amortiguador:</b> <b>{_html.escape(low_k)}</b> registra el valor más bajo '
        f'(<b>{float(low_v):.1f}/100</b>), conteniendo el puntaje total ponderado.</li>'
        f'<li><b>Semáforo de barras:</b> <b style="color:#0f766e;">Verde (&lt;40)</b> = condición amortiguada · '
        f'<b style="color:#d97706;">Ámbar (40–65)</b> = presión moderada en vigilancia · '
        f'<b style="color:#dc2626;">Naranja/Rojo (≥65)</b> = factor detonante prioritario.</li>'
        f'<li><b>Acción territorial sugerida:</b> {accion}</li>'
        f'</ul></div>'
    )


# ==============================================================================
# 3. VISTA PRINCIPAL (6ª VISTA DE LA FRACTALOTECA)
# ==============================================================================
def render_hidrorriesgo_y_matriz_maestra(
    nombre_territorio: str = "Territorio Activo",
    gdf_aleph: Any = None,
    path_cov: Optional[str] = None,
    path_dem: Optional[str] = None,
    url_cov: Optional[str] = None,
    url_dem: Optional[str] = None,
) -> None:
    """Renderiza la 6ª vista: Redes 2×2 con Sentido del Agua, Torrencialidad y Matriz Maestra."""
    st.subheader("⚡ Hidromorfología Integrada, Sentido del Agua, Torrencialidad y Matriz Maestra")
    hc1, hc2 = st.columns([3.4, 0.9], vertical_alignment="center")
    hc1.caption(
        "Separa visualmente **Calles**, **Estructuras Geológicas**, **Red de Drenaje D8** y **Red Real Integrada** "
        "con flechas de sentido de la pendiente, identifica **zonas críticas de inundación (TWI)** y "
        "**corredores de creciente/torrencialidad (SPI)**, calcula el **Índice de Torrencialidad ($C_t$, Melton $M$, $I_{TMF}$)** "
        "y construye progresivamente la tabla SQL **`public.matriz_maestra_fractal`** en Supabase."
    )
    with hc2:
        with st.popover("❓ Guía de uso", width="stretch"):
            st.markdown(
                "**Cómo usar este laboratorio en 3 pasos:**\n"
                "1. **🗺️ Mapas 2×2 y Torrencialidad:** analiza el territorio activo de *El Aleph*. Para escala local usa `384–512 px`; para escala departamental (Orden 6 de Horton) usa `1024 px` + `Umbral cabecera 2.0–3.5 km²`.\n"
                "2. **📊 Matriz Maestra Multi-Cuenca:** procesa lotes incrementales (`⏭️ Solo pendientes`) con guardado automático en `public.matriz_maestra_fractal`.\n"
                "3. **🗄️ Tabla SQL Acumulada:** audita qué unidades faltan del selector, verifica la vista poligonal `public.vw_matriz_maestra_fractal_geom`, renderiza el mapa temático departamental y descarga Excel/QGIS.\n\n"
                "💡 *Pasa el cursor sobre el ícono **`?`** de cada botón, selector o indicador para ver su ayuda detallada.*"
            )

    tab_mapas, tab_runoff, tab_rainbow, tab_matriz, tab_sql = st.tabs([
        "🗺️ Mapas 2×2 y Torrencialidad",
        "🌧️ Modelación Q_max y Tc (Fase 6D)",
        "🌈 Portafolio Arcoíris (Fase 6E)",
        "📊 Matriz Maestra Multi-Cuenca",
        "🗄️ Tabla SQL Acumulada",
    ])

    # ==========================================================================
    # TAB A: PANEL 2×2 + SENTIDO DEL AGUA + ZONAS TWI/SPI + TORRENCIALIDAD
    # ==========================================================================
    with tab_mapas:
        gdf_act = (
            gdf_aleph
            if (gdf_aleph is not None and not getattr(gdf_aleph, "empty", True))
            else st.session_state.get("aleph_poligono")
        )
        tiene_poly = gdf_act is not None and not getattr(gdf_act, "empty", True)

        if not tiene_poly:
            st.info(
                "Selecciona una cuenca, microcuenca, barrio, vereda o municipio en la barra lateral de "
                "**El Aleph** para ejecutar el análisis hidromorfológico integrado."
            )
        else:
            en_med = fai.poligono_en_cobertura_medellin(gdf_act)
            c1, c2, c3, c4, c5 = st.columns([1.15, 0.90, 0.78, 0.92, 1.05], vertical_alignment="bottom")
            pct_d8 = c1.slider(
                "Sensibilidad red D8 (percentil):",
                min_value=78.0,
                max_value=98.0,
                value=94.5,
                step=0.5,
                key="fhr_pct_d8",
                help="Menor percentil = más tributarios de Orden 1. Para escala departamental (Orden 6) usa 80–85% o fija un umbral en km².",
            )
            _UMBRAL_KM2_OPC = {
                "Auto (percentil)": None,
                "1.0 km² (muy denso)": 1.0,
                "2.0 km² (Orden 6–7)": 2.0,
                "3.5 km² (Depto Orden 6)": 3.5,
                "5.0 km² (Regional)": 5.0,
                "10.0 km² (Macro)": 10.0,
            }
            umb_km2_lbl = c2.selectbox(
                "Umbral cabecera (km²):",
                options=list(_UMBRAL_KM2_OPC.keys()),
                index=0,
                key="fhr_umb_km2",
                help="Si eliges un área en km² (p. ej. 2.0–3.5 km² con 1024 px), controla directamente el nacimiento de cauces Orden 1 y permite alcanzar Orden 6 de Horton-Strahler.",
            )
            umb_km2_val = _UMBRAL_KM2_OPC[umb_km2_lbl]
            res_px = c3.selectbox(
                "Resolución DEM:",
                options=[256, 384, 512, 768, 1024, 1280],
                index=1,
                key="fhr_max_dim",
                help="384–512 px para cuencas locales; 768–1280 px para escala departamental (Antioquia) con detalle hasta Orden 6 de Horton-Strahler.",
            )
            inc_osm = c4.checkbox(
                "🛣️ Calles OSM + DEM",
                value=True,
                key="fhr_inc_osm",
                help="Para departamentos grandes (>350 km²) descarga solo vías primarias/secundarias o desactívalo para acelerar.",
            )
            inc_manz = c4.checkbox(
                "🏘️ Manzanas y Edif. OSM",
                value=True,
                key="fhr_inc_manz",
                help="Descarga huellas de edificaciones y delimita manzanas urbanas desde OpenStreetMap (activo en barrios, comunas y microcuencas <= 28 km²).",
            )
            lanzar = c5.button(
                "🚀 Generar 4 Mapas y Riesgo",
                type="primary",
                key="fhr_btn_run",
                width="stretch",
                help="Recorta el DEM y Cob2026 al polígono activo de El Aleph, calcula red D8 con Horton-Strahler exacto, TWI/SPI, I_TMF, los 4 mapas sincronizados y el visor Folium.",
            )

            cache_key = f"fhr_last_res_{nombre_territorio}"
            if lanzar:
                with st.spinner(f"☁️ Procesando DEM, D8, TWI/SPI, calles OSM y torrencialidad para {nombre_territorio}..."):
                    try:
                        p_dem, p_cov = _resolver_rasters_cloud_o_local(path_dem, path_cov, url_dem, url_cov, necesita_cov=True)
                        if not p_dem or not os.path.isfile(p_dem):
                            st.error("No se encontró el DEM local ni en Smart Cache para ejecutar el análisis.")
                        else:
                            res_hr = fhr.ejecutar_analisis_hidrorriesgo_poligono(
                                gdf_poligono=gdf_act,
                                nombre_territorio=nombre_territorio,
                                path_dem=p_dem,
                                path_cov=p_cov,
                                percentil_drenaje=float(pct_d8),
                                incluir_calles_osm=bool(inc_osm),
                                max_dim=int(res_px),
                                umbral_area_km2=umb_km2_val,
                                incluir_manzanas_osm=bool(inc_manz),
                            )
                            st.session_state[cache_key] = res_hr
                            st.success(
                                f"✅ Análisis completado para **{nombre_territorio}** "
                                f"({res_hr['ancho_km']:.2f} × {res_hr['alto_km']:.2f} km · "
                                f"{res_hr['hidro']['stats_dem']['n_flechas_drenaje']} flechas D8 · "
                                f"{res_hr['calles']['stats_calles']['n_tramos']} tramos viales orientados)."
                            )
                    except Exception as exc:
                        st.error(f"Error durante el análisis hidromorfológico: {exc}")

            res_hr = st.session_state.get(cache_key)
            if not res_hr:
                st.info(
                    f"Territorio listo: **{nombre_territorio}**. Pulsa **🚀 Generar 4 Mapas y Riesgo** "
                    "para construir las 2 columnas de mapas (Calles, Geología, Drenaje D8 y Red Real Integrada) "
                    "con sentido del agua, zonas críticas de inundación/creciente y el Índice de Torrencialidad."
                )
            else:
                torr = res_hr["torrencialidad"]
                sd = res_hr["hidro"]["stats_dem"]
                sc = res_hr["calles"]["stats_calles"]
                col_t = torr["color_hex"]

                st.markdown(
                    f'<div style="border:1px solid #e2e8f0;border-left:6px solid {col_t};border-radius:10px;'
                    f'padding:12px 16px;background:#ffffff;margin:6px 0 12px 0;box-shadow:0 2px 6px rgba(15,23,42,0.05);">'
                    f'<div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;">'
                    f'<div style="font-size:1.05rem;font-weight:700;color:#0f172a;">⚡ Índice de Torrencialidad Morfométrica–Fractal (I_TMF): '
                    f'<span style="color:{col_t};">{torr["indice_torrencialidad_tmf"]:.1f} / 100 — {torr["categoria_torrencialidad"]}</span></div>'
                    f'<div style="font-size:0.78rem;font-weight:700;color:{col_t};background:{col_t}18;padding:3px 10px;border-radius:999px;">'
                    f'{torr["tipo_amenaza_dominante"]}</div>'
                    f'</div>'
                    f'<div style="font-size:0.83rem;color:#475569;margin-top:4px;">'
                    f'Territorio: <b>{res_hr["nombre_territorio"]}</b> · Área DEM: <b>{sd["area_km2"]:.2f} km²</b>' + (f' · <span style="color:#0f766e;">🔬 Rescate bilineal ×{sd.get("factor_remuestreo", 1)} ({sd.get("n_valid_nativos", 0)} px nativos)</span>' if sd.get('remuestreado_bilineal') else '') + ' · '
                    f'Relieve: <b>{sd["relieve_m"]:.0f} m</b> ({sd["z_min_m"]:.0f}–{sd["z_max_m"]:.0f} m s.n.m.) · '
                    f'Bosque natural: <b>{res_hr["pct_bosque"] if res_hr["pct_bosque"] is not None else "N/D"}%</b> · '
                    f'Urbano/impermeable: <b>{res_hr["pct_urbano"] if res_hr["pct_urbano"] is not None else "N/D"}%</b>'
                    f'</div></div>',
                    unsafe_allow_html=True,
                )

                # Alerta DFI de micro-escala (polígonos < 0.25 km² sobre DEM ~30 m)
                if sd.get("es_micro_poligono") or float(sd.get("area_km2") or 1.0) < 0.25:
                    st.warning(
                        f"🔬 **Nota DFI de Micro-Escala (`{sd['area_km2']:.2f} km²` sobre DEM nativo ~{sd.get('pixel_size_nativo_m', 25.0):.0f} m):** "
                        f"Un barrio de menos de 25 ha amplifica aritméticamente $C_t$ y Melton ($\\div A$) y no captura caudales aferentes de quebradas externas. "
                        f"Usa las capas vectoriales de **Calles, Manzanas y Edificaciones OSM** + **Ortofoto Medellín 2024 (10 cm)** en el visor inferior para detalle micro-urbano, "
                        f"y evalúa la **cuenca `NSS3` o corregimiento completo** para inundación de quebradas."
                    )

                su = (res_hr.get("urbano_osm") or {}).get("stats_urbano") or {}
                if (res_hr.get("urbano_osm") or {}).get("disponible"):
                    u1, u2, u3, u4 = st.columns(4)
                    u1.metric("🏢 Edificaciones OSM", f"{int(su.get('n_edificaciones', 0)):,}", f"{su.get('area_construida_ha', 0.0):.2f} ha construidas", help="Huellas de edificaciones vectoriales recortadas al polígono desde OpenStreetMap.")
                    u2.metric("🏘️ Manzanas Delimitadas", f"{int(su.get('n_manzanas', 0)):,}", "OSM Edif. + Vías", help="Manzanas urbanas delimitadas agrupando edificaciones separadas por los ejes viales OSM.")
                    u3.metric("📐 Huella Construida", f"{su.get('pct_huella_construida', 0.0):.1f}%", "Cobertura edificada real", help="Porcentaje real del polígono ocupado por huellas de techo/edificación OSM.")
                    u4.metric("🧬 D₂D Trama Edificada", f"{su['d2d_edificaciones']:.3f}" if su.get("d2d_edificaciones") else "N/D", f"Λ={su['lacunaridad_edificaciones']:.2f}" if su.get("lacunaridad_edificaciones") else "Fractal urbano", help="Dimensión fractal y lacunaridad de las edificaciones dentro del barrio/polígono.")


                k1, k2, k3, k4, k5, k6 = st.columns(6)
                k1.metric(
                    "I_TMF (0–100)",
                    f"{torr['indice_torrencialidad_tmf']:.1f}",
                    torr["categoria_torrencialidad"],
                    help="Índice Compuesto de Torrencialidad Morfométrica–Fractal (0–100): Baja (<30), Moderada (30–55), Alta (55–75), Muy Alta/Crítica (≥75).",
                )
                k2.metric(
                    "Coef. Ct (Gravelius)",
                    f"{torr['coef_torrencialidad_ct']:.3f}",
                    f"D₁={torr['densidad_orden1_d1']:.2f} · Dd={torr['densidad_drenaje_dd']:.2f}",
                    help="Coeficiente clásico de torrencialidad (Gravelius/IDEAM): Ct = D₁ × Dd. Combina frecuencia de cabeceras Orden 1 con densidad total de drenaje.",
                )
                k3.metric(
                    "Número de Melton",
                    f"{torr['numero_melton']:.3f}",
                    "≥0.30 = Detritos" if torr["numero_melton"] >= 0.30 else "<0.30 = Fluvial",
                    help="Rugosidad relativa de Melton (1965): M = Relieve(km) / √Área(km²). Valores ≥0.30 indican susceptibilidad a avenidas torrenciales y flujos de detritos.",
                )
                k4.metric(
                    "Pendiente Media",
                    f"{sd['pendiente_media_pct']:.1f}%",
                    f"P90: {sd['pendiente_p90_pct']:.1f}%",
                    help="Pendiente topográfica media (%) derivada del DEM recortado y percentil 90 (P90) representativo de las vertientes más empinadas.",
                )
                k5.metric(
                    "💧 Zona Inundación (TWI)",
                    f"{sd['pct_area_inundacion_twi']:.1f}%",
                    f"{sd['area_inundacion_ha']:.1f} ha ({sd['n_zonas_inundacion']} zonas)",
                    help="Porcentaje del territorio en zonas llanas de alta convergencia de humedad (TWI ≥ P90 y pendiente baja), propensas a encharcamiento o inundación lenta.",
                )
                k6.metric(
                    "⚡ Corredor Creciente (SPI)",
                    f"{sd['pct_area_torrencial_spi']:.1f}%",
                    f"{sd['area_torrencial_ha']:.1f} ha ({sd['n_zonas_torrencialidad']} corr.)",
                    help="Porcentaje del territorio en corredores de alta potencia erosiva y energía de flujo (SPI ≥ P93 y pendiente alta), asociados a crecientes súbitas.",
                )

                # Caja de interpretación ejecutiva automática de I_TMF
                st.markdown(_construir_interpretacion_itmf_html(res_hr), unsafe_allow_html=True)

                st.markdown("#### 🗺️ Panel Comparativo (2 Columnas): Calles · Geología · Drenaje · Red Real Integrada")
                st.caption(
                    "💡 **Vista compacta simétrica (320 px):** pulsa **`🔍 Pantalla Completa`** en cualquier tarjeta para abrirla en HD "
                    "(con botón `⤢` de pantalla completa nativa), **`📥 PNG HD`** para descargarla, o activa las 4 capas en el **Visor Interactivo** inferior."
                )
                mp = res_hr["mapas_png"]
                slug_p = "".join(ch if ch.isalnum() else "_" for ch in str(nombre_territorio)).strip("_")[:28] or "Cuenca"

                def _abrir_modal_mapa_hd(titulo_m: str, png_bytes: bytes, leyenda_html: str) -> None:
                    if hasattr(st, "dialog"):
                        @st.dialog(titulo_m, width="large")
                        def _dlg_mapa() -> None:
                            st.image(png_bytes, width="stretch")
                            st.markdown(leyenda_html, unsafe_allow_html=True)
                        _dlg_mapa()
                    else:
                        st.session_state["fhr_mapa_zoom_fallback"] = (titulo_m, png_bytes, leyenda_html)

                def _render_tarjeta_mapa_2x2(
                    titulo_card: str,
                    png_key: str,
                    leyenda_html: str,
                    slug_capa: str,
                    help_zoom: str,
                ) -> None:
                    png_data = mp.get(png_key)
                    if not png_data:
                        return
                    with st.container(border=True):
                        st.markdown(f"**{titulo_card}**")
                        st.markdown(
                            f'<div style="width:100%;height:320px;display:flex;align-items:center;'
                            f'justify-content:center;background:#f8fafc;border-radius:6px;overflow:hidden;margin-bottom:6px;">'
                            f'<img src="data:image/png;base64,{_b64_png(png_data)}" '
                            f'style="max-width:100%;max-height:320px;width:auto;height:auto;object-fit:contain;display:block;" />'
                            f'</div>',
                            unsafe_allow_html=True,
                        )
                        st.markdown(
                            f'<div style="font-size:0.77rem;color:#475569;margin:2px 0 8px 0;">{leyenda_html}</div>',
                            unsafe_allow_html=True,
                        )
                        b_z, b_d = st.columns([1.05, 0.95])
                        if b_z.button(
                            "🔍 Pantalla Completa",
                            key=f"fhr_zoom_{slug_capa}_{slug_p}",
                            width="stretch",
                            help=help_zoom,
                        ):
                            _abrir_modal_mapa_hd(f"{titulo_card} — {nombre_territorio}", png_data, leyenda_html)
                        b_d.download_button(
                            "📥 PNG HD",
                            data=png_data,
                            file_name=f"{slug_capa}_{slug_p}.png",
                            mime="image/png",
                            key=f"fhr_png_{slug_capa}_{slug_p}",
                            width="stretch",
                            help=f"Descarga la imagen en alta definición (.PNG) de {titulo_card} para informes o presentaciones.",
                        )

                ley_1 = (
                    'Flechas indican descenso de cota (z alta → z baja). Color por pendiente: '
                    '<b style="color:#0284c7;">&lt;3% suave</b> · <b style="color:#d97706;">3–8% mod.</b> · '
                    '<b style="color:#ea580c;">8–15% alta</b> · <b style="color:#b91c1c;">&gt;15% torrencial</b>. '
                    f'Tramos: <b>{sc["n_tramos"]}</b> ({sc["longitud_vial_km"]} km) · Torrenciales: <b>{sc["n_tramos_torrenciales"]}</b>.'
                )
                ley_2 = (
                    'Sobre sombreado topográfico (hillshade): <b style="color:#4e2a12;">crestas / lineamientos estructurales</b> '
                    '(curvatura Laplaciana) y <b style="color:#b45309;">escarpes / quiebres fuertes de pendiente</b> '
                    'que controlan la dirección del drenaje.'
                )
                jer_txt = (
                    " · Jerarquía: <b>"
                    + " · ".join(f"O{k}:{v:,}" for k, v in sorted((sd.get("conteo_ordenes_d8") or {}).items()))
                    + "</b>"
                    if sd.get("conteo_ordenes_d8")
                    else ""
                )
                ley_3 = (
                    f'Flujo continuo Priority-Flood D8 coloreado por <b>Orden Horton-Strahler exacto</b> ({sd["n_flechas_drenaje"]} flechas · '
                    f'L = <b>{sd.get("longitud_red_d8_km", 0):,.1f} km</b>). '
                    f'D₂D = <b>{res_hr["fractal"].get("dimension_fractal_2d")}</b> · Orden <b>{res_hr["fractal"].get("orden_strahler_max")}</b> · '
                    f'Rb = <b>{res_hr["fractal"].get("relacion_bifurcacion_rb")}</b> · Ángulo = <b>{res_hr["fractal"].get("angulo_mediano_deg")}°</b>'
                    f'{jer_txt}.'
                )
                ley_4 = (
                    'Integra <b>Drenaje D8 + Calles orientadas + Geología</b> + '
                    f'<b style="color:#0891b2;">Zonas de Acumulación/Inundación TWI ({sd["area_inundacion_ha"]} ha)</b> + '
                    f'<b style="color:#dc2626;">Corredores de Creciente/Torrencialidad SPI ({sd["area_torrencial_ha"]} ha)</b>.'
                )

                col_l1, col_r1 = st.columns(2)
                with col_l1:
                    _render_tarjeta_mapa_2x2(
                        "🛣️ 1. Red Vial, Manzanas y Edificaciones (Sentido del Agua)",
                        "mapa_calles",
                        ley_1,
                        "Panel1_Calles",
                        "Abre el mapa de Red Vial / Calles en vista ampliada de pantalla completa (también puedes usar ⤢ sobre la imagen).",
                    )
                with col_r1:
                    _render_tarjeta_mapa_2x2(
                        "🏔️ 2. Estructuras Geológicas y Lineamientos",
                        "mapa_geologia",
                        ley_2,
                        "Panel2_Geologia",
                        "Abre el mapa de Estructuras Geológicas y Lineamientos en vista ampliada de pantalla completa.",
                    )

                col_l2, col_r2 = st.columns(2)
                with col_l2:
                    _render_tarjeta_mapa_2x2(
                        "🌊 3. Red de Drenaje Natural (D8) con Sentido del Agua",
                        "mapa_drenaje",
                        ley_3,
                        "Panel3_DrenajeD8",
                        "Abre el mapa de Red de Drenaje Natural D8 en vista ampliada de pantalla completa.",
                    )
                with col_r2:
                    _render_tarjeta_mapa_2x2(
                        "⚡ 4. Red Real Integrada y Zonas Críticas (TWI / SPI)",
                        "mapa_integrado",
                        ley_4,
                        "Panel4_RedIntegrada",
                        "Abre el mapa de Red Real Integrada y Zonas Críticas TWI/SPI en vista ampliada de pantalla completa.",
                    )

                zoom_fb = st.session_state.get("fhr_mapa_zoom_fallback")
                if zoom_fb and not hasattr(st, "dialog"):
                    with st.expander(f"🔍 Vista ampliada: {zoom_fb[0]}", expanded=True):
                        st.image(zoom_fb[1], width="stretch")
                        st.markdown(zoom_fb[2], unsafe_allow_html=True)

                st.divider()
                st.markdown("#### 📈 Desglose del Índice de Torrencialidad Morfométrica–Fractal ($I_{TMF}$)")
                g_c1, g_c2 = st.columns([1.4, 1.0])
                with g_c1:
                    comp_d = torr["componentes_0_100"]
                    fig_t = go.Figure(data=[go.Bar(
                        x=list(comp_d.values()),
                        y=list(comp_d.keys()),
                        orientation="h",
                        marker_color=[col_t if v >= 65 else ("#d97706" if v >= 40 else "#0f766e") for v in comp_d.values()],
                        text=[f"{v:.1f}" for v in comp_d.values()],
                        textposition="auto",
                    )])
                    fig_t.update_layout(
                        title=f"Aporte de cada componente a I_TMF = {torr['indice_torrencialidad_tmf']:.1f} / 100",
                        xaxis=dict(title="Sub-índice normalizado (0–100)", range=[0, 105]),
                        yaxis=dict(type="category"),
                        height=280,
                        margin=dict(l=10, r=20, t=38, b=20),
                    )
                    st.plotly_chart(fig_t, width="stretch")
                with g_c2:
                    st.markdown("**Formulación Hidromorfológica Aplicada:**")
                    st.latex(r"C_t = D_1 \cdot D_d = \frac{N_1}{A} \cdot \frac{L_{\text{tot}}}{A}")
                    st.latex(r"M = \frac{(Z_{\max} - Z_{\min})_{\text{km}}}{\sqrt{A_{\text{km}^2}}}")
                    st.latex(r"\text{TWI} = \ln\!\left(\frac{a}{\tan\beta + 0.005}\right), \quad \text{SPI} = \ln(a\cdot\tan\beta + 1)")
                st.markdown(_construir_interpretacion_desglose_html(res_hr), unsafe_allow_html=True)

                st.divider()
                st.markdown("#### 🛰️ Visor Interactivo de Escorrentía Real (Flechas de Sentido del Agua + Zonas TWI/SPI)")
                st.caption(
                    "🎛️ Usa el **selector de capas (arriba a la derecha del mapa)** para activar o desactivar individualmente "
                    "las **4 capas del Panel Comparativo** (`🏔️ Panel 2: Geología`, `🛣️ Panel 1: Calles`, `🌊 Panel 3: Drenaje D8`, "
                    "`⚡ Panel 4: Red Integrada`), además de las capas vectoriales interactivas con tooltips y flechas SVG. "
                    "Pulsa **`[ ⛶ ]`** (arriba a la izquierda) para explorar cualquier combinación en **pantalla completa**."
                )
                from streamlit_folium import st_folium

                m_hr = fhr.construir_mapa_hidrorriesgo_folium(res_hr, gdf_poligono=gdf_act, en_medellin=en_med)
                html_hr = m_hr.get_root().render()
                slug_t = "".join(ch if ch.isalnum() else "_" for ch in str(nombre_territorio)).strip("_")[:32] or "Cuenca"

                d1, d2, d3, d4 = st.columns(4)
                d1.download_button(
                    "🖥️ Mapa Pantalla Completa (.HTML)",
                    data=html_hr.encode("utf-8"),
                    file_name=f"Hidrorriesgo_{slug_t}.html",
                    mime="text/html",
                    key="fhr_dl_html",
                    type="primary",
                    width="stretch",
                    help="Descarga el visor interactivo Folium autocontenido (con flechas de flujo, calles, TWI y SPI) para abrirlo a pantalla completa en cualquier navegador.",
                )
                d2.download_button(
                    "🛣️ Calles con Pendiente (GeoJSON)",
                    data=json.dumps(res_hr["calles"]["geojson_calles"], ensure_ascii=False).encode("utf-8"),
                    file_name=f"Calles_Pendiente_{slug_t}.geojson",
                    mime="application/geo+json",
                    key="fhr_dl_calles_gj",
                    width="stretch",
                    help="Exporta los tramos viales de OpenStreetMap orientados aguas abajo (z alta → z baja) con su pendiente longitudinal (%) y riesgo vial para QGIS.",
                )
                d3.download_button(
                    "💧 Zonas Inundación TWI (GeoJSON)",
                    data=json.dumps(res_hr["hidro"]["geojson_inundacion_twi"], ensure_ascii=False).encode("utf-8"),
                    file_name=f"Zonas_Inundacion_TWI_{slug_t}.geojson",
                    mime="application/geo+json",
                    key="fhr_dl_twi_gj",
                    width="stretch",
                    help="Exporta los polígonos críticos de acumulación/anegamiento (TWI ≥ P90 en zonas planas) con área en hectáreas para QGIS.",
                )
                d4.download_button(
                    "⚡ Corredores SPI (GeoJSON)",
                    data=json.dumps(res_hr["hidro"]["geojson_torrencialidad_spi"], ensure_ascii=False).encode("utf-8"),
                    file_name=f"Corredores_Torrencialidad_SPI_{slug_t}.geojson",
                    mime="application/geo+json",
                    key="fhr_dl_spi_gj",
                    width="stretch",
                    help="Exporta los polígonos de corredores de alta potencia erosiva y crecientes súbitas (SPI ≥ P93 en laderas empinadas) para QGIS.",
                )
                urb_dl = res_hr.get("urbano_osm") or {}
                if urb_dl.get("disponible"):
                    du1, du2 = st.columns(2)
                    du1.download_button(
                        f"🏘️ Manzanas Urbanas ({len((urb_dl.get('geojson_manzanas') or {}).get('features', []))} · GeoJSON QGIS)",
                        data=json.dumps(urb_dl["geojson_manzanas"], ensure_ascii=False).encode("utf-8"),
                        file_name=f"Manzanas_OSM_{slug_t}.geojson",
                        mime="application/geo+json",
                        key="fhr_dl_manz_gj",
                        width="stretch",
                        help="Exporta los polígonos de manzanas urbanas delimitadas desde OpenStreetMap para QGIS.",
                    )
                    du2.download_button(
                        f"🏢 Edificaciones / Huellas ({len((urb_dl.get('geojson_edificaciones') or {}).get('features', []))} · GeoJSON QGIS)",
                        data=json.dumps(urb_dl["geojson_edificaciones"], ensure_ascii=False).encode("utf-8"),
                        file_name=f"Edificaciones_OSM_{slug_t}.geojson",
                        mime="application/geo+json",
                        key="fhr_dl_edif_gj",
                        width="stretch",
                        help="Exporta las huellas vectoriales de edificaciones OSM (con área en m² y tipo) para QGIS.",
                    )

                st_folium(m_hr, width=None, height=620, returned_objects=[], key=f"fhr_folium_{slug_t}")

    # ==========================================================================
    # TAB D (FASE 6D): MODELACIÓN DE CAUDALES MÁXIMOS (Q_max) Y Tc ANTROPIZADO
    # ==========================================================================
    with tab_runoff:
        cache_key_6d = f"fhr_last_res_{nombre_territorio}"
        res_hr_6d = st.session_state.get(cache_key_6d)
        if not res_hr_6d:
            st.info(
                f"Primero ejecuta **🚀 Generar 4 Mapas y Riesgo** en la pestaña **🗺️ Mapas 2×2 y Torrencialidad** "
                f"para **{nombre_territorio}**, de modo que el simulador hidrológico tome su DEM, red D8, calles OSM y coberturas reales."
            )
        else:
            sim_res = fhr_runoff.render_simulador_caudales_ui(res_hr_6d)
            if sim_res is not None:
                st.session_state[f"fhr_last_sim_{nombre_territorio}"] = sim_res

    # ==========================================================================
    # TAB E (FASE 6E): PORTAFOLIO DE INFRAESTRUCTURA ARCOÍRIS
    # ==========================================================================
    with tab_rainbow:
        cache_key_6e = f"fhr_last_res_{nombre_territorio}"
        res_hr_6e = st.session_state.get(cache_key_6e)
        if not res_hr_6e:
            st.info(
                f"Primero ejecuta **🚀 Generar 4 Mapas y Riesgo** en la pestaña **🗺️ Mapas 2×2 y Torrencialidad** "
                f"para **{nombre_territorio}** y así prescribir automáticamente su Portafolio Arcoíris."
            )
        else:
            sim_prev = st.session_state.get(f"fhr_last_sim_{nombre_territorio}")
            if sim_prev is None:
                # Cálculo base silencioso para alimentar Tc y Q_max en el portafolio si el usuario entra directo a Tab E
                try:
                    sim_prev = fhr_runoff.simular_escenarios_hidrologicos(res_hr_6e)
                except Exception:
                    sim_prev = None
            fhr_rainbow.render_portafolio_arcoiris_ui(res_hr_6e, sim_runoff=sim_prev)

    # ==========================================================================
    # TAB B: MATRIZ MAESTRA MULTI-CUENCA (LOTES INCREMENTALES -> SUPABASE SQL)
    # ==========================================================================
    with tab_matriz:
        st.markdown("#### 📊 Generador Incremental de Matriz Maestra (Cuencas y Unidades de Análisis → Supabase SQL)")
        st.caption(
            "Carga tus **Cuencas Hidrográficas** (`public.cuencas`, `public.territorio_unidades` o `TerritorioMaestro.geojson`) "
            "o **Barrios/Veredas de Medellín** en 1 clic, procesa en lotes seguros sin repetir unidades ya calculadas "
            "y acumula todo en la tabla raíz **`public.matriz_maestra_fractal`** de Supabase."
        )

        catalogos_extra = _descubrir_catalogos_unidades_sihcli()
        fuentes_opc = [
            OPCION_POSTGIS_CUENCAS,
            OPCION_POSTGIS_UNIDADES,
            OPCION_TERRITORIO_MAESTRO,
            OPCION_BARRIOS_MEDELLIN,
            OPCION_ANTIOQUIA,
        ] + list(catalogos_extra.keys()) + [
            "📂 Subir GeoJSON / GPKG de unidades de análisis",
            "🔗 Cargar catálogo desde URL (Supabase Storage / GeoJSON)",
        ]

        f_sel = st.selectbox(
            "Catálogo de cuencas / unidades (precarga en 1 clic):",
            options=fuentes_opc,
            key="fhr_mm_fuente",
            help="Elige la fuente geográfica de tus unidades de análisis: tablas PostGIS en vivo (`public.cuencas`, `public.territorio_unidades`), GeoJSON de Storage o archivo propio.",
        )

        gdf_lote: Optional[gpd.GeoDataFrame] = None
        es_pre_disuelto = False
        nivel_etiqueta_sql = "General"
        catalogo_etiqueta_sql = f_sel

        if f_sel == OPCION_POSTGIS_CUENCAS:
            catalogo_etiqueta_sql = "public.cuencas"
            info_c, err_c = _inspeccionar_cuencas_postgis_cache()
            if err_c or not info_c.get("geom_col"):
                st.warning(
                    f"No se pudo abrir `public.cuencas` ({err_c or 'sin columna geometry'}). "
                    "Prueba **`🏛️ Unidades Pre-Disueltas (public.territorio_unidades)`** o **`🗺️ Territorio Maestro`**."
                )
            else:
                cols_ord_c, cols_hidro_c = _ordenar_columnas_semanticas(info_c["attr_cols"])
                if cols_hidro_c:
                    st.caption(f"🌊 Columnas de cuencas detectadas en `public.cuencas` ({info_c['n_rows']:,} registros): `{'`, `'.join(cols_hidro_c)}`")
                fc1, fc2 = st.columns([1.2, 1.4])
                col_f_c = fc1.selectbox(
                    "Filtrar `public.cuencas` por columna (opcional):",
                    options=["(Sin filtro)"] + cols_ord_c,
                    key="fhr_pg_c_colf",
                    help="Permite acotar la descarga desde PostGIS a una subzona (SZH), zona hidrográfica (ZH) o cuenca padre específica.",
                )
                val_f_c = "(Todas)"
                if col_f_c != "(Sin filtro)":
                    vals_c = ["(Todas)"] + fmdb.listar_valores_distintos_columna_postgis("cuencas", col_f_c)
                    val_f_c = fc2.selectbox(
                        f"Valor de `{col_f_c}`:",
                        options=vals_c,
                        key=f"fhr_pg_c_valf_{col_f_c}",
                        help="Selecciona el valor exacto del filtro espacial sobre `public.cuencas`.",
                    )
                else:
                    fc2.caption("Cargará las cuencas con su jerarquía completa (NSS3, NSS2, NSS1, SZH, ZH, AH).")

                with st.spinner("Cargando cuencas desde `public.cuencas` (Supabase PostGIS)..."):
                    gdf_lote, err_load_c = _cargar_cuencas_postgis_cache(
                        info_c["geom_col"],
                        tuple(info_c["attr_cols"]),
                        col_filtro=None if col_f_c == "(Sin filtro)" else col_f_c,
                        valor_filtro=val_f_c,
                    )
                if err_load_c:
                    st.error(f"Error consultando `public.cuencas`: {err_load_c}")

        elif f_sel == OPCION_POSTGIS_UNIDADES:
            catalogo_etiqueta_sql = "public.territorio_unidades"
            df_niv, err_niv = _listar_niveles_territorio_unidades_postgis()
            if err_niv or df_niv.empty:
                st.warning(
                    f"No se pudo consultar `public.territorio_unidades` ({err_niv or 'tabla vacía'}). "
                    "Puedes elegir **`🌊 Cuencas Hidrográficas (public.cuencas)`** o **`🗺️ Territorio Maestro`**."
                )
            else:
                niveles_list = df_niv["nivel"].astype(str).tolist()
                # Priorizar niveles de cuencas (NSS3 / NSS2 / NSS1 / SZH / cuenca) por defecto
                idx_def_niv = 0
                for kw_n in ("nss3", "nss2", "nss1", "cuenca", "szh"):
                    hit = next((i for i, n in enumerate(niveles_list) if kw_n in n.lower()), None)
                    if hit is not None:
                        idx_def_niv = hit
                        break
                niv_labels = {
                    str(r["nivel"]): f"{r['nivel']} ({int(r['n_unidades'])} unidades · {float(r['area_total_km2']):,.0f} km²)"
                    for _, r in df_niv.iterrows()
                }
                p1, p2 = st.columns([1.3, 1.3])
                niv_sel = p1.selectbox(
                    "Nivel jerárquico en `territorio_unidades`:",
                    options=niveles_list,
                    index=idx_def_niv,
                    format_func=lambda k: niv_labels.get(k, k),
                    key="fhr_pg_tu_nivel",
                    help="Escoge el nivel territorial pre-disuelto en Supabase (`depto`, `subregion`, `mpio`, `car`, `comuna_med`, `barrio_med`, `vereda_med`, etc.).",
                )
                nivel_etiqueta_sql = str(niv_sel)
                padres_disp = _listar_padres_por_nivel_postgis(niv_sel)
                pad_sel = p2.selectbox(
                    "Filtrar por unidad padre (opcional):",
                    options=["(Todos)"] + padres_disp,
                    key=f"fhr_pg_tu_padre_{niv_sel}",
                    help="Filtra las unidades cargadas por su jurisdicción superior (p. ej. subregión, municipio o comuna).",
                )
                with st.spinner(f"Cargando polígonos pre-disueltos de nivel `{niv_sel}` desde Supabase PostGIS..."):
                    gdf_lote, err_g = _cargar_territorio_unidades_postgis(niv_sel, pad_sel)
                if err_g:
                    st.error(f"Error cargando `territorio_unidades`: {err_g}")
                else:
                    es_pre_disuelto = True

        elif f_sel == OPCION_TERRITORIO_MAESTRO:
            catalogo_etiqueta_sql = "TerritorioMaestro.geojson"
            with st.spinner("☁️ Cargando `TerritorioMaestro.geojson` desde Supabase Storage..."):
                try:
                    gdf_lote = _cargar_gdf_desde_fuente(URL_TERRITORIO_MAESTRO)
                except Exception as exc:
                    st.error(f"No se pudo descargar `TerritorioMaestro.geojson`: {exc}")

        elif f_sel == OPCION_BARRIOS_MEDELLIN:
            catalogo_etiqueta_sql = "public.territorio_unidades (Medellín)"
            bm1, bm2 = st.columns([1.2, 1.4])
            sub_med = bm1.selectbox(
                "Escala urbana / rural de Medellín:",
                options=["barrio_med", "vereda_med", "comuna_med", "barrio_y_vereda_med"],
                format_func=lambda k: {
                    "barrio_med": "🏙️ Barrios Urbanos de Medellín (barrio_med · con nombre)",
                    "vereda_med": "🌿 Veredas de Medellín (vereda_med · con nombre)",
                    "comuna_med": "🏛️ Comunas y Corregimientos (comuna_med · con nombre)",
                    "barrio_y_vereda_med": "🗺️ Todos: Barrios + Veredas de Medellín (con nombre)",
                }.get(k, k),
                key="fhr_bmed_subnivel",
                help="Usa los nombres oficiales de `public.territorio_unidades` (`Nombre (Código)`) en lugar de `id` numéricos.",
            )
            padres_bm = _listar_padres_por_nivel_postgis("barrio_med" if sub_med == "barrio_y_vereda_med" else sub_med)
            pad_bm = bm2.selectbox(
                "Filtrar por Comuna / Corregimiento (opcional):",
                options=["(Todos)"] + padres_bm,
                key=f"fhr_bmed_pad_{sub_med}",
                help="Acota el lote a una comuna o corregimiento específico de Medellín.",
            )
            with st.spinner("Cargando Barrios / Veredas de Medellín con nombres oficiales desde PostGIS..."):
                if sub_med == "barrio_y_vereda_med":
                    g_b, e_b = _cargar_territorio_unidades_postgis("barrio_med", pad_bm)
                    g_v, e_v = _cargar_territorio_unidades_postgis("vereda_med", pad_bm)
                    partes_mv = [g for g in (g_b, g_v) if g is not None and not g.empty]
                    if partes_mv:
                        gdf_lote = gpd.GeoDataFrame(pd.concat(partes_mv, ignore_index=True), crs="EPSG:4326")
                        es_pre_disuelto = True
                        nivel_etiqueta_sql = "barrio_med"
                    else:
                        gdf_lote = None
                else:
                    gdf_lote, err_bm = _cargar_territorio_unidades_postgis(sub_med, pad_bm)
                    if not err_bm and gdf_lote is not None and not gdf_lote.empty:
                        es_pre_disuelto = True
                        nivel_etiqueta_sql = sub_med

            # Respaldo automático a Storage + enriquecimiento espacial de nombres si PostGIS no devolvió filas
            if gdf_lote is None or gdf_lote.empty:
                catalogo_etiqueta_sql = "PoblacionBarriosVeredasMedellin.geojson"
                with st.spinner("☁️ Respaldo: cargando `PoblacionBarriosVeredasMedellin.geojson` y resolviendo nombres..."):
                    try:
                        gdf_tmp = _cargar_gdf_desde_fuente(URL_BARRIOS_VEREDAS_MEDELLIN)
                        gdf_lote = _enriquecer_nombres_si_solo_id(gdf_tmp)
                        nivel_etiqueta_sql = "barrio_med"
                    except Exception as exc:
                        st.error(f"No se pudo cargar Barrios y Veredas de Medellín: {exc}")

        elif f_sel == OPCION_ANTIOQUIA:
            catalogo_etiqueta_sql = "Antioquia.geojson"
            with st.spinner("☁️ Cargando `Antioquia.geojson` desde Supabase Storage..."):
                try:
                    gdf_lote = _cargar_gdf_desde_fuente(URL_ANTIOQUIA_GEOJSON)
                except Exception as exc:
                    st.error(f"No se pudo descargar `Antioquia.geojson`: {exc}")

        elif f_sel in catalogos_extra:
            tipo_c, val_c = catalogos_extra[f_sel]
            if tipo_c == "gdf":
                gdf_lote = val_c
            else:
                try:
                    gdf_lote = _cargar_gdf_desde_fuente(str(val_c))
                except Exception as exc:
                    st.error(f"No se pudo cargar el catálogo `{val_c}`: {exc}")

        elif f_sel.startswith("📂"):
            catalogo_etiqueta_sql = "Archivo_Local"
            up_u = st.file_uploader(
                "Sube un archivo `.geojson`, `.json` o `.gpkg` con los polígonos de tus cuencas/unidades:",
                type=["geojson", "json", "gpkg"],
                key="fhr_mm_upload",
                help="Carga una capa vectorial propia con polígonos para evaluar su morfometría fractal y torrencialidad en lote.",
            )
            if up_u is not None:
                catalogo_etiqueta_sql = up_u.name
                try:
                    gdf_lote = gpd.read_file(io.BytesIO(up_u.getvalue()))
                except Exception as exc:
                    st.error(f"Error leyendo archivo espacial: {exc}")

        elif f_sel.startswith("🔗"):
            url_u = st.text_input(
                "URL pública del GeoJSON / Parquet de cuencas o unidades (Supabase Storage):",
                value="",
                placeholder="https://ldunpssoxvifemoyeuac.supabase.co/storage/v1/object/public/geojson/...",
                key="fhr_mm_url",
                help="Pega una URL pública directa a un archivo `.geojson` o `.parquet` geoespacial para procesarlo sin subirlo manualmente.",
            )
            if url_u.strip():
                catalogo_etiqueta_sql = os.path.basename(url_u.strip())
                try:
                    gdf_lote = _cargar_gdf_desde_fuente(url_u.strip())
                except Exception as exc:
                    st.error(f"No se pudo leer la URL: {exc}")

        # --- CONFIGURACIÓN Y EJECUCIÓN INCREMENTAL HACIA SUPABASE ---
        if gdf_lote is not None and not gdf_lote.empty:
            if not es_pre_disuelto:
                gdf_lote = _enriquecer_nombres_si_solo_id(gdf_lote)
                gdf_lote = _enriquecer_claves_unicas_cuencas(gdf_lote)
            cols_raw = [c for c in gdf_lote.columns if c != "geometry"]
            cols_ordenadas, cols_hidro_det = _ordenar_columnas_semanticas(cols_raw)
            col_def = cols_ordenadas[0] if cols_ordenadas else "index"
            src_sig = f"{f_sel}_{len(gdf_lote)}_{','.join(cols_ordenadas[:3])}"

            if cols_hidro_det and f_sel != OPCION_POSTGIS_CUENCAS:
                st.caption(f"🌊 Columnas de cuencas detectadas automáticamente (al inicio de la lista): `{'`, `'.join(cols_hidro_det)}`")

            b1, b2, b3, b4 = st.columns([1.25, 1.45, 0.75, 0.80])
            col_nom = b1.selectbox(
                "Columna de unidad / nivel (Cuencas primero):",
                options=cols_ordenadas if cols_ordenadas else ["index"],
                index=0,
                key=f"fhr_mm_col_nom_v3_{hash(src_sig) & 0xFFFF}",
                help="Define cómo se nombran y agrupan las unidades. Las claves compuestas `cuenca_nss*_unica` combinan Nombre + Código IDEAM para evitar fusionar quebradas homónimas.",
            )

            # Nombre de nivel SQL (para `public.matriz_maestra_fractal`)
            if not es_pre_disuelto:
                nivel_etiqueta_sql = f"{col_nom}" if col_nom != "index" else "General"

            gdf_work = gdf_lote
            if not es_pre_disuelto:
                col_pad_sug = _detectar_columna_filtro_padre(gdf_lote, col_nom)
                if col_pad_sug:
                    vals_pad = ["(Todas)"] + sorted(gdf_lote[col_pad_sug].dropna().astype(str).unique().tolist())
                    val_pad_sel = st.selectbox(
                        f"Filtro rápido por `{col_pad_sug}` (opcional):",
                        options=vals_pad,
                        key=f"fhr_mm_fpad_v3_{hash(src_sig) & 0xFFFF}_{col_pad_sug}",
                        help="Acota el universo de unidades a una subregión, municipio o subzona hidrográfica antes de armar el lote.",
                    )
                    if val_pad_sel != "(Todas)":
                        gdf_work = gdf_lote[gdf_lote[col_pad_sug].astype(str) == val_pad_sel].copy()

            if col_nom == "index":
                nombres_unicos = [f"Unidad_{i+1}" for i in range(len(gdf_work))]
                tiene_dups = False
            else:
                serie_nom = gdf_work[col_nom].fillna("Sin nombre").astype(str).str.strip()
                nombres_unicos = sorted(serie_nom.unique().tolist())
                tiene_dups = len(gdf_work) > len(nombres_unicos)

            # --- VERIFICAR PROGRESO ACUMULADO EN SUPABASE (`public.matriz_maestra_fractal`) ---
            guardadas_sql = fmdb.listar_unidades_guardadas_por_nivel(nivel_etiqueta_sql)
            ya_guardadas = [u for u in nombres_unicos if u in guardadas_sql]
            pendientes_sql = [u for u in nombres_unicos if u not in guardadas_sql]

            n_tot_u = len(nombres_unicos)
            n_ok_sql = len(ya_guardadas)
            n_pend_sql = len(pendientes_sql)
            pct_done = n_ok_sql / float(max(1, n_tot_u))

            st.progress(
                pct_done,
                text=(
                    f"🗄️ Progreso en `public.matriz_maestra_fractal` (nivel **`{nivel_etiqueta_sql}`**): "
                    f"**{n_ok_sql} / {n_tot_u} unidades guardadas** ({pct_done*100:.1f}%) · **{n_pend_sql} pendientes**"
                    + (f" · Disolución automática desde {len(gdf_work):,} polígonos" if tiene_dups else "")
                ),
            )

            modo_sel_u = b2.radio(
                "Alcance del lote:",
                ["⏭️ Solo pendientes (próximo lote)", "Seleccionar unidades", "Todas las filtradas"],
                horizontal=True,
                key="fhr_mm_alcance_v3",
                help="Solo pendientes: omite lo ya guardado en Supabase. Seleccionar unidades: ideal para recalcular 1 o varias unidades puntuales (p. ej. Antioquia en 1024 px).",
            )
            res_batch = b3.selectbox(
                "Resolución:",
                options=[192, 256, 320, 512, 768, 1024, 1280],
                index=1,
                key="fhr_mm_res",
                help="256–320 px para lotes grandes; 768–1280 px para departamento/CAR/subregión con Orden 6 de Horton.",
            )
            pct_batch = b4.slider(
                "Umbral D8 (%):",
                78.0,
                97.5,
                94.5,
                0.5,
                key="fhr_mm_pct",
                help="Percentil de acumulación D8 para trazar cauces (solo aplica cuando Umbral cabecera está en Auto). Menor % = red más densa.",
            )

            gdf_sel = gdf_work.iloc[0:0].copy()
            col_nom_run = col_nom if col_nom != "index" else "Unidad_Nombre"

            if modo_sel_u.startswith("⏭️"):
                if n_pend_sql == 0:
                    st.success(f"🎉 ¡Nivel `{nivel_etiqueta_sql}` 100% completado en Supabase ({n_tot_u}/{n_tot_u})! Puedes consultar la tabla completa en la pestaña **🗄️ Tabla SQL Acumulada**.")
                else:
                    if n_pend_sql == 1:
                        n_lote_p = 1
                        st.info(f"Queda **1 sola unidad pendiente** en `{nivel_etiqueta_sql}`: **`{pendientes_sql[0]}`** (lista para completar el 100%).")
                    else:
                        n_lote_p = st.slider(
                            "Tamaño del próximo lote de unidades pendientes a procesar y guardar en Supabase:",
                            min_value=1,
                            max_value=min(100, n_pend_sql),
                            value=min(25, n_pend_sql),
                            key=f"fhr_mm_npend_{nivel_etiqueta_sql}_{n_pend_sql}",
                            help="Cantidad de unidades pendientes que se procesarán en esta corrida. El guardado en Supabase ocurre cada 10 unidades para proteger tu progreso.",
                        )
                    lote_noms = set(pendientes_sql[:n_lote_p])
                    if col_nom == "index":
                        idxs = [int(e.split("_")[-1]) - 1 for e in pendientes_sql[:n_lote_p]]
                        gdf_sel = gdf_work.iloc[idxs].copy()
                        gdf_sel["Unidad_Nombre"] = pendientes_sql[:n_lote_p]
                        col_nom_run = "Unidad_Nombre"
                    else:
                        gdf_sel = gdf_work[gdf_work[col_nom].fillna("Sin nombre").astype(str).str.strip().isin(lote_noms)].copy()
                        col_nom_run = col_nom
            elif modo_sel_u == "Seleccionar unidades":
                elegidas = st.multiselect(
                    "Elige las cuencas / unidades a procesar:",
                    options=nombres_unicos,
                    default=pendientes_sql[: min(10, len(pendientes_sql))] if pendientes_sql else nombres_unicos[: min(10, len(nombres_unicos))],
                    key=f"fhr_mm_multi_v3_{hash(src_sig) & 0xFFFF}_{col_nom}_{len(nombres_unicos)}",
                    help="Selecciona manualmente las unidades específicas a calcular o recalcular (sobrescribe en Supabase vía UPSERT sin duplicar filas).",
                )
                if col_nom == "index":
                    gdf_sel = gdf_work.iloc[[int(e.split("_")[-1]) - 1 for e in elegidas]].copy()
                    gdf_sel["Unidad_Nombre"] = elegidas
                    col_nom_run = "Unidad_Nombre"
                else:
                    gdf_sel = gdf_work[gdf_work[col_nom].fillna("Sin nombre").astype(str).str.strip().isin(elegidas)].copy()
                    col_nom_run = col_nom
            else:
                if len(nombres_unicos) > 120:
                    st.warning(
                        f"El nivel `{nivel_etiqueta_sql}` tiene **{len(nombres_unicos)} unidades**. "
                        "Te recomendamos usar **⏭️ Solo pendientes (próximo lote)** en bloques de 25–80 para guardar "
                        "progresivamente en Supabase sin riesgo de timeout."
                    )
                    top_cap = set(nombres_unicos[:120])
                    gdf_sel = gdf_work[gdf_work[col_nom].fillna("Sin nombre").astype(str).str.strip().isin(top_cap)].copy() if col_nom != "index" else gdf_work.head(120).copy()
                else:
                    gdf_sel = gdf_work.copy()
                if col_nom == "index":
                    gdf_sel["Unidad_Nombre"] = [f"Unidad_{i+1}" for i in range(len(gdf_sel))]
                    col_nom_run = "Unidad_Nombre"
                else:
                    col_nom_run = col_nom

            n_unidades_ejec = (
                int(gdf_sel[col_nom_run].fillna("Sin nombre").astype(str).str.strip().nunique())
                if not gdf_sel.empty
                else 0
            )

            o1, o2, o3, o4 = st.columns([1.15, 1.25, 0.95, 0.90])
            inc_cov_lote = o1.checkbox(
                "Incluir % Bosque y % Urbano (Cob2026)",
                value=True,
                key="fhr_mm_inc_cov",
                help="Cruza cada unidad con el raster de coberturas Cob2026 para incorporar el componente de impermeabilización (20%) dentro del índice I_TMF.",
            )
            auto_save_sql = o2.checkbox(
                "💾 Guardar en Supabase (`matriz_maestra_fractal`)",
                value=True,
                key="fhr_mm_auto_sql",
                help="Hace UPSERT automático en la raíz de Supabase cada 10 unidades y al finalizar el lote.",
            )
            _UMBRAL_BATCH_OPC = {
                "Auto (percentil)": None,
                "1.0 km² (muy denso)": 1.0,
                "2.0 km² (Orden 6–7)": 2.0,
                "3.5 km² (Depto Orden 6)": 3.5,
                "5.0 km² (Regional)": 5.0,
                "10.0 km² (Macro)": 10.0,
            }
            umb_batch_lbl = o3.selectbox(
                "Umbral cabecera (km²):",
                options=list(_UMBRAL_BATCH_OPC.keys()),
                index=0,
                key="fhr_mm_umb_km2",
                help="Para recalcular Antioquia (05) hasta Orden 6 de Horton: Resolución = 1024 y Umbral = 2.0–3.5 km².",
            )
            umb_batch_km2 = _UMBRAL_BATCH_OPC[umb_batch_lbl]
            nivel_sql_custom = o4.text_input(
                "Etiqueta `nivel_analisis` SQL:",
                value=nivel_etiqueta_sql,
                key=f"fhr_mm_niv_sql_{hash(src_sig) & 0xFFFF}_{nivel_etiqueta_sql}",
                help="Clave de agrupación (`nivel_analisis`) con la que se almacenarán y filtrarán estos registros en `public.matriz_maestra_fractal`.",
            )
            if int(res_batch) >= 768 and n_unidades_ejec > 5:
                st.info(
                    f"⚡ Resolución alta (`{res_batch} px`) recomendada para **1 a 5 unidades macro** "
                    "(Departamento, CARs o Subregiones). Para lotes grandes (>5 unidades), usa `256–320 px`."
                )

            if st.button(
                f"🚀 Ejecutar Lote ({n_unidades_ejec} unidades)" + (" y Guardar en Supabase" if auto_save_sql else ""),
                type="primary",
                disabled=n_unidades_ejec == 0,
                key="fhr_mm_run_btn",
                width="stretch",
                help="Ejecuta el cálculo morfométrico-fractal D8, TWI/SPI e I_TMF sobre el lote seleccionado y realiza UPSERT incremental en Supabase.",
            ):
                p_dem, p_cov = _resolver_rasters_cloud_o_local(path_dem, path_cov, url_dem, url_cov, necesita_cov=inc_cov_lote)
                if not p_dem or not os.path.isfile(p_dem):
                    st.error("No se pudo localizar el raster DEM para procesar el lote.")
                else:
                    with st.spinner("Consolidando y disolviendo geometrías por unidad..."):
                        gdf_run, se_disolvio = _disolver_unidades_por_columna(gdf_sel, col_nom_run)
                    if se_disolvio:
                        st.caption(f"Geometrías disueltas: {len(gdf_sel):,} polígonos → **{len(gdf_run)} unidades completas**.")

                    prog = st.progress(0.0, text="Iniciando cálculo morfométrico en lote...")
                    filas_acum: List[Dict[str, Any]] = []
                    geoms_acum: List[Any] = []
                    errs_acum: List[str] = []
                    total_r = len(gdf_run)
                    n_saved_sql = 0
                    niv_sql_eff = str(nivel_sql_custom or nivel_etiqueta_sql).strip() or "General"

                    buffer_sql: List[Dict[str, Any]] = []
                    for idx_i, (_, row) in enumerate(gdf_run.iterrows(), 1):
                        nom_u = str(row.get(col_nom_run) or f"Unidad_{idx_i}").strip()
                        prog.progress(
                            idx_i / float(max(1, total_r)),
                            text=f"Procesando ({idx_i}/{total_r}): **{nom_u}**" + (f" · Guardadas SQL: {n_saved_sql}" if auto_save_sql else ""),
                        )
                        try:
                            g_one = gpd.GeoDataFrame([row], crs=gdf_run.crs)
                            fila = fhr.evaluar_unidad_para_matriz_maestra(
                                gdf_unidad=g_one,
                                nombre_unidad=nom_u,
                                path_dem=p_dem,
                                path_cov=p_cov if inc_cov_lote else None,
                                percentil_drenaje=float(pct_batch),
                                max_dim=int(res_batch),
                                umbral_area_km2=umb_batch_km2,
                            )
                            filas_acum.append(fila)
                            geoms_acum.append(row.geometry)
                            buffer_sql.append(fila)
                        except Exception as exc:
                            errs_acum.append(f"{nom_u}: {exc}")

                        # Guardado incremental por bloques de 10 unidades para máxima seguridad
                        if auto_save_sql and len(buffer_sql) >= 10:
                            ok_s, _, n_s = fmdb.guardar_lote_matriz_maestra_supabase(
                                pd.DataFrame(buffer_sql),
                                nivel_analisis=niv_sql_eff,
                                catalogo_origen=catalogo_etiqueta_sql,
                                resolucion_px=int(res_batch),
                                umbral_d8_pct=float(pct_batch),
                            )
                            if ok_s:
                                n_saved_sql += n_s
                            buffer_sql = []

                    # Guardar remanente final del lote
                    msg_sql_final = ""
                    if auto_save_sql and buffer_sql:
                        ok_s, msg_s, n_s = fmdb.guardar_lote_matriz_maestra_supabase(
                            pd.DataFrame(buffer_sql),
                            nivel_analisis=niv_sql_eff,
                            catalogo_origen=catalogo_etiqueta_sql,
                            resolucion_px=int(res_batch),
                            umbral_d8_pct=float(pct_batch),
                        )
                        if ok_s:
                            n_saved_sql += n_s
                            msg_sql_final = f" · 🗄️ **{n_saved_sql} registros guardados en `public.matriz_maestra_fractal`** (nivel `{niv_sql_eff}`)."
                        else:
                            st.warning(msg_s)
                    elif auto_save_sql and n_saved_sql > 0:
                        msg_sql_final = f" · 🗄️ **{n_saved_sql} registros guardados en `public.matriz_maestra_fractal`** (nivel `{niv_sql_eff}`)."

                    prog.empty()
                    df_m = pd.DataFrame(filas_acum)
                    if not df_m.empty:
                        df_m = df_m.sort_values("Indice_Torrencialidad_ITMF", ascending=False).reset_index(drop=True)
                        geom_map = {f["Unidad_Analisis"]: g for f, g in zip(filas_acum, geoms_acum)}
                        gdf_m = gpd.GeoDataFrame(
                            df_m.copy(),
                            geometry=[geom_map[u] for u in df_m["Unidad_Analisis"]],
                            crs=gdf_run.crs,
                        )
                        try:
                            if gdf_m.crs is not None and gdf_m.crs.to_epsg() != 4326:
                                gdf_m = gdf_m.to_crs("+proj=longlat +datum=WGS84 +no_defs")
                        except Exception:
                            pass
                    else:
                        gdf_m = gpd.GeoDataFrame()

                    st.session_state["fhr_matriz_maestra_df"] = df_m
                    st.session_state["fhr_matriz_maestra_gdf"] = gdf_m
                    st.session_state["fhr_matriz_maestra_errs"] = errs_acum
                    st.session_state["fhr_matriz_maestra_meta"] = {
                        "nivel": niv_sql_eff,
                        "catalogo": catalogo_etiqueta_sql,
                        "res": int(res_batch),
                        "pct": float(pct_batch),
                        "msg_sql": msg_sql_final,
                    }

            df_m_res = st.session_state.get("fhr_matriz_maestra_df")
            gdf_m_res = st.session_state.get("fhr_matriz_maestra_gdf")
            errs_res = st.session_state.get("fhr_matriz_maestra_errs") or []
            meta_res = st.session_state.get("fhr_matriz_maestra_meta") or {}

            if df_m_res is not None and not df_m_res.empty:
                st.success(
                    f"✅ Lote actual completado con **{len(df_m_res)} unidades** (ordenadas por $I_{{TMF}}$)"
                    + str(meta_res.get("msg_sql") or ".")
                )
                if errs_res:
                    with st.expander(f"⚠️ {len(errs_res)} unidades omitidas (fuera del DEM o polígono muy pequeño)"):
                        for e in errs_res[:25]:
                            st.markdown(f"- {e}")

                # Botón manual de respaldo para guardar/actualizar en Supabase
                if st.button(
                    "💾 Guardar / Actualizar este lote en Supabase (`public.matriz_maestra_fractal`)",
                    key="fhr_btn_save_manual_sql",
                    help="Guarda o sobrescribe manualmente las filas del lote actual en `public.matriz_maestra_fractal` (útil si corriste sin auto-guardado).",
                ):
                    ok_m, msg_m, _ = fmdb.guardar_lote_matriz_maestra_supabase(
                        df_m_res,
                        nivel_analisis=meta_res.get("nivel") or nivel_etiqueta_sql,
                        catalogo_origen=meta_res.get("catalogo") or catalogo_etiqueta_sql,
                        resolucion_px=int(meta_res.get("res") or 256),
                        umbral_d8_pct=float(meta_res.get("pct") or 94.5),
                    )
                    if ok_m:
                        st.success(f"✅ {msg_m}")
                    else:
                        st.error(msg_m)

                _render_graficos_y_descargas_matriz(
                    df_m=df_m_res,
                    gdf_m=gdf_m_res,
                    key_prefix=f"Matriz_Maestra_Lote_{str(meta_res.get('nivel') or 'Cuencas').replace(' ', '_')}",
                    titulo_reporte=f"Matriz Maestra Morfométrica y de Torrencialidad — {meta_res.get('nivel') or 'Lote'}",
                )

    # ==========================================================================
    # TAB C: TABLA SQL ACUMULADA EN SUPABASE RAÍZ (`public.matriz_maestra_fractal`)
    # ==========================================================================
    with tab_sql:
        st.markdown("#### 🗄️ Tabla SQL Maestra y Vista Poligonal GIS (`public.vw_matriz_maestra_fractal_geom`)")
        st.caption(
            "Consulta, audita la cobertura poligonal y visualiza en mapa temático interactivo la **Matriz Maestra completa** "
            "acumulada en Supabase (`public.matriz_maestra_fractal`), cruzada automáticamente con `public.cuencas` "
            "(las 1,597+ cuencas NSS3) y `public.territorio_unidades` para abrir en vivo desde **QGIS**."
        )

        cs1, cs2 = st.columns([1.45, 1.95], vertical_alignment="center")
        with cs1:
            if st.button(
                "🔧 Actualizar / Verificar Tabla y Vista GIS SQL (Dual)",
                key="fhr_btn_ensure_sql",
                type="primary",
                width="stretch",
                help="Verifica la tabla `public.matriz_maestra_fractal` y crea/actualiza la vista rápida `public.vw_matriz_maestra_fractal_geom` (Hash Joins con `public.cuencas` + `public.territorio_unidades`) lista para QGIS.",
            ):
                ok_t, msg_t = fmdb.asegurar_tabla_matriz_maestra()
                if ok_t:
                    st.success(f"✅ {msg_t}")
                    ok_v, msg_v = fmdb.asegurar_vista_gis_matriz_maestra()
                    if ok_v:
                        st.info(f"🗺️ {msg_v}")
                        # Limpiar cachés de vista en sesión para reflejar la vista recién actualizada
                        st.session_state.pop("fhr_vista_gj_cache", None)
                        st.session_state.pop("fhr_vista_map_cache", None)
                        st.session_state.pop("fhr_vista_diag_cache", None)
                    else:
                        st.warning(msg_v)
                else:
                    st.error(msg_t)
        with cs2:
            with st.expander("📋 Ver / Copiar SQL DDL completo (Tabla + Vista GIS Dual `vw_matriz_maestra_fractal_geom`)"):
                ddl_completo = (
                    fmdb.obtener_ddl_matriz_maestra_sql("extensions")
                    + "\n\n"
                    + fmdb.obtener_ddl_vista_gis_sql("", incluir_cuencas=True, cuencas_geom_col="geom")
                )
                st.code(ddl_completo, language="sql")

        df_resumen_sql, err_res_sql = fmdb.listar_resumen_niveles_matriz_supabase()
        if err_res_sql:
            st.error(f"Error consultando `public.matriz_maestra_fractal`: {err_res_sql}")
        elif df_resumen_sql.empty:
            st.info(
                "La tabla `public.matriz_maestra_fractal` aún no tiene registros. "
                "Ve a la pestaña **📊 Matriz Maestra Multi-Cuenca**, elige tus cuencas (p. ej. `public.cuencas` o "
                "`public.territorio_unidades`) y ejecuta tu primer lote con **💾 Guardar automáticamente en Supabase** activado."
            )
        else:
            tot_reg = int(df_resumen_sql["n_unidades"].sum())
            st.success(f"📊 Total acumulado en `public.matriz_maestra_fractal`: **{tot_reg:,} unidades** distribuidas en **{len(df_resumen_sql)} niveles**.")
            st.dataframe(df_resumen_sql, width="stretch", hide_index=True)

            nivs_list_sql = df_resumen_sql["nivel_analisis"].astype(str).tolist()
            nivs_sql = ["(Todos los niveles)"] + nivs_list_sql
            # Preseleccionar `cuenca_nss3_unica` si ya existe para revisión inmediata de las 1,597 cuencas
            idx_def_sql = nivs_sql.index("cuenca_nss3_unica") if "cuenca_nss3_unica" in nivs_sql else 0
            niv_q = st.selectbox(
                "Filtrar consulta SQL y Vista Poligonal por `nivel_analisis`:",
                options=nivs_sql,
                index=idx_def_sql,
                key="fhr_sql_filt_niv",
                help="Filtra la auditoría poligonal, el mapa coroplético interactivo, los gráficos y las descargas por una escala territorial específica o todas a la vez.",
            )

            # --- DEPURACIÓN OPCIONAL DE NIVELES REDUNDANTES (SIN CÓDIGO IDEAM) ---
            redundantes_sug = [n for n in ("id", "nom_nss3", "nom_nss2", "nom_nss1") if n in nivs_list_sql]
            with st.expander("🧹 Gestionar / Depurar niveles redundantes en `public.matriz_maestra_fractal` (opcional)"):
                st.caption(
                    "Los niveles `nom_nss3`, `nom_nss2` y `nom_nss1` corresponden a corridas previas sin código IDEAM "
                    "(donde homónimos como *Q. La Esperanza* o *SN* colisionaban). Los niveles definitivos con código IDEAM "
                    "son `cuenca_nss3_unica`, `cuenca_nss2_unica` y `cuenca_nss1_unica`."
                )
                nivs_del = st.multiselect(
                    "Selecciona niveles a eliminar de `public.matriz_maestra_fractal`:",
                    options=nivs_list_sql,
                    default=redundantes_sug,
                    key="fhr_sql_del_nivs",
                    help="Elige niveles antiguos o duplicados que desees retirar de la tabla SQL (acción permanente en Supabase).",
                )
                del_sn = st.checkbox(
                    "Eliminar también filas residuales `Sin nombre` (polígonos sin código/nombre en el catálogo)",
                    value=True,
                    key="fhr_sql_del_sn",
                    help="Limpia registros huérfanos etiquetados como 'Sin nombre' generados por polígonos sin código en el catálogo original.",
                )
                if st.button(
                    "🗑️ Eliminar seleccionados de Supabase",
                    key="fhr_btn_del_nivs",
                    disabled=(not nivs_del and not del_sn),
                    help="Ejecuta DELETE en `public.matriz_maestra_fractal` únicamente para los niveles seleccionados y/o filas 'Sin nombre'.",
                ):
                    ok_d, msg_d, _ = fmdb.eliminar_niveles_matriz_supabase(nivs_del, eliminar_sin_nombre=del_sn)
                    if ok_d:
                        st.success(f"✅ {msg_d}")
                        st.session_state.pop("fhr_vista_diag_cache", None)
                        st.session_state.pop("fhr_vista_map_cache", None)
                        st.session_state.pop("fhr_vista_gj_cache", None)
                        st.rerun()
                    else:
                        st.error(msg_d)

            # --- TABLERO DE COMPLETITUD DEL SELECTOR (¿QUÉ UNIDADES FALTAN POR CARGAR?) ---
            with st.expander("🧭 Auditoría de Completitud del Selector: ¿Qué unidades faltan por cargar en `matriz_maestra_fractal`?", expanded=False):
                st.caption(
                    "Compara automáticamente TODOS los niveles de `public.territorio_unidades` y `public.cuencas` "
                    "contra `public.matriz_maestra_fractal` para detectar qué escalas están completas, cuáles son parciales "
                    "y exactamente qué unidades específicas faltan por procesar."
                )
                cc1, cc2 = st.columns([1.4, 2.0], vertical_alignment="center")
                with cc1:
                    if st.button(
                        "🧭 Auditar Faltantes en Todo el Selector",
                        key="fhr_btn_audit_selector_all",
                        type="primary",
                        width="stretch",
                        help="Cruza todos los niveles de `public.territorio_unidades` y `public.cuencas` contra `public.matriz_maestra_fractal` para calcular el % de avance real y detectar faltantes.",
                    ):
                        with st.spinner("Comparando `public.territorio_unidades` y `public.cuencas` vs `public.matriz_maestra_fractal`..."):
                            df_comp, err_comp = fmdb.auditar_completitud_selector_supabase()
                        st.session_state["fhr_selector_comp_cache"] = {"df": df_comp, "err": err_comp}
                        st.session_state.pop("fhr_selector_missing_cache", None)
                with cc2:
                    st.caption("También puedes copiar la consulta SQL directa de auditoría abajo si deseas correrla en Supabase SQL Editor.")

                comp_c = st.session_state.get("fhr_selector_comp_cache")
                if comp_c:
                    if comp_c.get("err"):
                        st.error(f"Error auditando completitud: {comp_c['err']}")
                    else:
                        df_comp = comp_c.get("df")
                        if df_comp is not None and not df_comp.empty:
                            n_niv_tot = len(df_comp)
                            n_niv_ok = int((df_comp["Faltantes"] == 0).sum())
                            n_niv_falt = n_niv_tot - n_niv_ok
                            tot_falt_u = int(df_comp["Faltantes"].sum())

                            mk1, mk2, mk3, mk4 = st.columns(4)
                            mk1.metric("Niveles en Selector", f"{n_niv_tot}", help="Total de niveles espaciales evaluados entre `territorio_unidades` y `cuencas`.")
                            mk2.metric("Niveles 100% Completos", f"{n_niv_ok}", "✅", help="Niveles donde el 100% de las unidades del catálogo ya existen en la matriz SQL.")
                            mk3.metric("Niveles con Faltantes", f"{n_niv_falt}", "🟡" if n_niv_falt else "✅", help="Niveles con al menos 1 unidad ausente (incluyendo bordes fuera del DEM).")
                            mk4.metric("Unidades Pendientes", f"{tot_falt_u:,}", help="Suma total de unidades sin registro en `matriz_maestra_fractal` en todo el selector.")

                            st.dataframe(df_comp, width="stretch", hide_index=True)

                            df_con_falt = df_comp[df_comp["Faltantes"] > 0]
                            if not df_con_falt.empty:
                                opc_falt = [
                                    f"{r['Origen']} | {r['Nivel']} ({int(r['Faltantes']):,} faltantes de {int(r['Total_Catalogo']):,})"
                                    for _, r in df_con_falt.iterrows()
                                ]
                                mapa_opc = {
                                    opc_falt[i]: (str(df_con_falt.iloc[i]["Origen"]), str(df_con_falt.iloc[i]["Nivel"]))
                                    for i in range(len(opc_falt))
                                }
                                mf1, mf2 = st.columns([2.2, 1.1], vertical_alignment="bottom")
                                sel_falt_lbl = mf1.selectbox(
                                    "Inspeccionar lista exacta de unidades faltantes en:",
                                    options=opc_falt,
                                    key="fhr_sel_falt_nivel",
                                    help="Selecciona un nivel parcial para ver el listado detallado de las unidades que aún no aparecen en Supabase.",
                                )
                                if mf2.button(
                                    "📋 Ver Unidades Faltantes",
                                    key="fhr_btn_ver_falt",
                                    width="stretch",
                                    help="Consulta en Supabase el nombre, código y padre de cada unidad faltante en el nivel elegido.",
                                ):
                                    orig_f, niv_f = mapa_opc[sel_falt_lbl]
                                    with st.spinner(f"Consultando unidades faltantes en `{orig_f} -> {niv_f}`..."):
                                        df_miss, err_miss = fmdb.listar_unidades_faltantes_selector_supabase(orig_f, niv_f)
                                    st.session_state["fhr_selector_missing_cache"] = {
                                        "lbl": sel_falt_lbl,
                                        "orig": orig_f,
                                        "niv": niv_f,
                                        "df": df_miss,
                                        "err": err_miss,
                                    }

                                miss_c = st.session_state.get("fhr_selector_missing_cache")
                                if miss_c and miss_c.get("lbl") == sel_falt_lbl:
                                    if miss_c.get("err"):
                                        st.error(miss_c["err"])
                                    else:
                                        df_miss = miss_c.get("df")
                                        if df_miss is not None and not df_miss.empty:
                                            st.info(
                                                f"**{len(df_miss):,} unidades faltantes** en `{miss_c['orig']}` → nivel **`{miss_c['niv']}`**. "
                                                "Para cargarlas, ve a **📊 Matriz Maestra Multi-Cuenca**, elige este catálogo/nivel y usa **⏭️ Solo pendientes**."
                                            )
                                            st.dataframe(df_miss, width="stretch", hide_index=True, height=min(360, 42 + 35 * len(df_miss)))
                                            st.download_button(
                                                f"📄 Descargar Faltantes `{miss_c['niv']}` (.csv)",
                                                data=df_miss.to_csv(index=False).encode("utf-8"),
                                                file_name=f"Faltantes_Matriz_Fractal_{miss_c['niv']}.csv",
                                                mime="text/csv",
                                                key=f"fhr_dl_miss_{miss_c['niv']}",
                                                help="Exporta a CSV el inventario de unidades faltantes para auditoría o control de calidad del DEM.",
                                            )
                                        else:
                                            st.success("¡0 unidades faltantes en este nivel!")

                with st.popover("📋 Ver SQL directo de auditoría (Supabase SQL Editor)"):
                    st.code(fmdb.obtener_sql_auditoria_completitud(), language="sql")

            # --- AUDITORÍA DE COBERTURA POLIGONAL BAJO DEMANDA (SIN BLOQUEAR LA CARGA) ---
            au1, au2 = st.columns([1.3, 2.1], vertical_alignment="center")
            with au1:
                if st.button(
                    f"🔍 Auditar Cobertura Poligonal (`{niv_q}`)",
                    key=f"fhr_btn_audit_{niv_q}",
                    width="stretch",
                    help="Verifica cuántos registros del nivel filtrado enlazan con su polígono exacto en `public.vw_matriz_maestra_fractal_geom`.",
                ):
                    with st.spinner(f"Auditando cruce poligonal en `public.vw_matriz_maestra_fractal_geom` para `{niv_q}`..."):
                        diag_v, err_dv = fmdb.diagnosticar_cobertura_vista_gis(nivel_analisis=niv_q)
                    st.session_state["fhr_vista_diag_cache"] = {"niv": niv_q, "diag": diag_v, "err": err_dv}
            with au2:
                st.caption("Primero pulsa **🔧 Actualizar / Verificar Tabla y Vista GIS SQL (Dual)** arriba para activar la vista rápida (Hash Joins).")

            d_cache = st.session_state.get("fhr_vista_diag_cache")
            if d_cache and d_cache.get("niv") == niv_q:
                diag_v = d_cache.get("diag") or {}
                err_dv = d_cache.get("err")
                if err_dv:
                    st.warning(f"No se pudo auditar la vista GIS (`{err_dv}`). Pulsa **🔧 Actualizar / Verificar Tabla y Vista GIS SQL (Dual)** arriba.")
                elif not diag_v.get("vista_existe"):
                    st.info("La vista aún no existe. Pulsa **🔧 Actualizar / Verificar Tabla y Vista GIS SQL (Dual)** arriba.")
                else:
                    n_mat = int(diag_v.get("total_matriz", 0))
                    n_enl = int(diag_v.get("total_enlazadas", 0))
                    pct_cob = float(diag_v.get("pct_cobertura", 0.0))
                    por_fnt = diag_v.get("por_fuente") or {}
                    fnt_txt = " · ".join(f"**{k}**: `{v:,}`" for k, v in por_fnt.items()) if por_fnt else "Sin fuentes"

                    ca1, ca2, ca3 = st.columns([1.0, 1.0, 2.0])
                    ca1.metric("Polígonos enlazados", f"{n_enl:,} / {n_mat:,}", f"{pct_cob:.1f}% cobertura", help="Unidades de la matriz SQL que ya tienen geometría poligonal válida en la vista PostGIS para QGIS.")
                    ca2.metric("Sin polígono", f"{max(0, n_mat - n_enl):,}", "Listo QGIS" if n_enl == n_mat else "Revisar", help="Unidades sin coincidencia geométrica en la vista. Si es >0, actualiza la vista GIS SQL arriba.")
                    with ca3:
                        st.markdown(f"**Origen geométrico en `public.vw_matriz_maestra_fractal_geom`:**  \n{fnt_txt}")

                    if diag_v.get("sin_geometria"):
                        with st.expander(f"🔍 Ver unidades sin cruce poligonal ({len(diag_v['sin_geometria'])} mostradas)"):
                            for nm_miss in diag_v["sin_geometria"]:
                                st.markdown(f"- `{nm_miss}`")

            # --- MAPA POLIGONAL TEMÁTICO INTERACTIVO EN VIVO + GEOJSON FULL-RES QGIS ---
            st.divider()
            st.markdown("##### 🗺️ Mapa Poligonal Temático Departamental y Exportación QGIS (`public.vw_matriz_maestra_fractal_geom`)")
            mc1, mc2, mc3, mc4 = st.columns([1.45, 1.0, 1.0, 1.05], vertical_alignment="bottom")
            tema_sel = mc1.selectbox(
                "Variable temática a cartografiar:",
                options=list(_TEMATICAS_VISTA_SQL.keys()),
                format_func=lambda k: _TEMATICAS_VISTA_SQL[k]["label"],
                key="fhr_sql_map_tema",
                help="Cambia la variable simbolizada en el mapa coroplético sin volver a consultar Supabase.",
            )
            cat_map_sel = mc2.selectbox(
                "Filtrar categoría I_TMF:",
                options=["(Todas)", "Muy Alta / Crítica", "Alta", "Moderada", "Baja"],
                key="fhr_sql_map_cat",
                help="Restringe el mapa y la exportación GeoJSON únicamente a las cuencas de una categoría de torrencialidad.",
            )
            fondo_map_sel = mc3.selectbox(
                "Fondo del mapa:",
                options=["Mapa Claro (Esri)", "Satelital (Esri)", "OpenStreetMap", "Topográfico (OpenTopoMap)"],
                key="fhr_sql_map_fondo",
                help="Define el mapa base inicial del visor coroplético (también intercambiable dentro del visor).",
            )
            lanzar_mapa_sql = mc4.button(
                "🗺️ Renderizar Mapa Poligonal",
                type="primary",
                key=f"fhr_btn_map_view_{niv_q}",
                width="stretch",
                help="Consulta los polígonos desde `public.vw_matriz_maestra_fractal_geom` con simplificación web (~55 m) y pinta el mapa temático interactivo.",
            )

            map_sig = (niv_q, cat_map_sel)
            if lanzar_mapa_sql:
                lim_map = 4500 if niv_q == "(Todos los niveles)" else 2500
                with st.spinner(f"Consultando polígonos de `{niv_q}` desde `public.vw_matriz_maestra_fractal_geom` (capas separadas por unidad de análisis)..."):
                    gj_web_txt, n_poly_web, err_web = fmdb.exportar_geojson_vista_gis(
                        nivel_analisis=niv_q,
                        limit=lim_map,
                        simplify_tol=0.0005,
                        categoria=cat_map_sel,
                    )
                if err_web:
                    st.warning(err_web)
                elif gj_web_txt and n_poly_web > 0:
                    gj_obj = json.loads(gj_web_txt)
                    nivs_en_gj = sorted({str((f.get("properties") or {}).get("nivel_analisis") or niv_q) for f in (gj_obj.get("features") or [])})
                    st.session_state["fhr_vista_map_cache"] = {
                        "sig": map_sig,
                        "n_poly": n_poly_web,
                        "niveles": nivs_en_gj,
                        "geojson": gj_obj,
                    }
                    st.success(
                        f"✅ Mapa poligonal cargado con **{n_poly_web:,} polígonos** organizados en **{len(nivs_en_gj)} capa(s) "
                        "activables/desactivables** desde el panel superior derecho del mapa."
                    )
                else:
                    st.info("No se encontraron polígonos en la vista SQL para ese filtro. Verifica haber pulsado **🔧 Actualizar / Verificar Tabla y Vista GIS SQL (Dual)**.")

            m_cache = st.session_state.get("fhr_vista_map_cache")
            if m_cache and m_cache.get("sig") == map_sig:
                from streamlit_folium import st_folium

                nivs_en_m = m_cache.get("niveles") or []
                op_col1, op_col2 = st.columns([1.15, 1.35], vertical_alignment="bottom")
                op_map = op_col1.slider(
                    "Opacidad de relleno temático:",
                    min_value=0.25,
                    max_value=0.90,
                    value=0.70,
                    step=0.05,
                    key=f"fhr_sql_map_op_{niv_q}",
                    help="Reduce la opacidad para ver el relieve/ciudades debajo o superponer varias unidades de análisis con nitidez.",
                )
                niv_def_vis = None
                if len(nivs_en_m) > 1:
                    idx_nv = nivs_en_m.index("cuenca_nss3_unica") if "cuenca_nss3_unica" in nivs_en_m else 0
                    niv_def_vis = op_col2.selectbox(
                        "Capa encendida al abrir (las demás quedan activables en el menú derecho del mapa):",
                        options=nivs_en_m,
                        index=idx_nv,
                        format_func=lambda k: _NIVEL_CORO_META.get(k, (50, k, False))[1],
                        key=f"fhr_sql_map_def_layer_{niv_q}",
                        help="Evita que polígonos macro (`depto`, `nomah`, `subregion`) tapen el resto; puedes activar/desactivar cualquiera desde el control de capas del mapa.",
                    )
                else:
                    op_col2.caption("🎛️ En la esquina superior derecha del mapa también puedes encender **`🪨 Geología Oficial SGC V2023 (WMS)`** y **`⚠️ Amenaza Mov. Masa 100K SGC`**.")

                titulo_m = f"{niv_q}" + (f" · {cat_map_sel}" if cat_map_sel != "(Todas)" else "")
                m_coro = _construir_mapa_coropletico_vista_sql(
                    geojson_dict=m_cache["geojson"],
                    campo_tematico=tema_sel,
                    titulo_capa=titulo_m,
                    fondo_inicial=fondo_map_sel,
                    opacidad_relleno=float(op_map),
                    nivel_visible_defecto=niv_def_vis,
                    incluir_sgc_wms=True,
                )
                html_coro = m_coro.get_root().render()
                slug_m = f"{niv_q}_{tema_sel}".replace(" ", "_").replace("(", "").replace(")", "")

                dm1, dm2 = st.columns([1.2, 2.2], vertical_alignment="center")
                dm1.download_button(
                    f"🖥️ Mapa Pantalla Completa (.HTML · {m_cache['n_poly']:,} polígonos)",
                    data=html_coro.encode("utf-8"),
                    file_name=f"Mapa_Tematico_{slug_m}.html",
                    mime="text/html",
                    type="primary",
                    key=f"fhr_dl_coro_html_{slug_m}",
                    width="stretch",
                    help="Descarga el mapa temático interactivo multi-capa en HTML independiente para explorarlo a pantalla completa.",
                )
                dm2.caption(
                    "🎛️ Activa/desactiva cada unidad de análisis (`Cuencas NSS3`, `Municipios`, `Barrios`, `Subregiones`, `CAR`, `SGC Geología WMS`) "
                    "en el panel derecho del mapa, y usa **`[ ⛶ ]`** (arriba izquierda) para Pantalla Completa."
                )
                st_folium(
                    m_coro,
                    width=None,
                    height=650,
                    returned_objects=[],
                    key=f"fhr_folium_coro_{slug_m}_{fondo_map_sel}_{niv_def_vis}_{int(op_map*100)}",
                )

            # Descarga de GeoJSON Full-Resolution para QGIS
            vq1, vq2 = st.columns([1.3, 2.0], vertical_alignment="center")
            with vq1:
                if st.button(
                    "📦 Preparar GeoJSON Full-Res para QGIS",
                    key=f"fhr_btn_gj_view_{niv_q}",
                    width="stretch",
                    help="Consulta la vista SQL sin simplificación topológica (geometría original 100%) para generar un archivo GeoJSON listo para cartografía oficial en QGIS.",
                ):
                    with st.spinner("Exportando geometrías completas (sin simplificar) desde `public.vw_matriz_maestra_fractal_geom`..."):
                        gj_txt, n_poly, err_v = fmdb.exportar_geojson_vista_gis(
                            nivel_analisis=niv_q,
                            limit=4500 if niv_q == "(Todos los niveles)" else 2500,
                            simplify_tol=0.0,
                            categoria=cat_map_sel,
                        )
                    if err_v:
                        st.warning(err_v)
                    elif gj_txt and n_poly > 0:
                        st.session_state["fhr_vista_gj_cache"] = (map_sig, n_poly, gj_txt)
                        st.success(f"✅ {n_poly:,} polígonos Full-Res listos para QGIS.")
                    else:
                        st.info("No se encontraron polígonos para exportar con ese filtro.")
            with vq2:
                v_cache = st.session_state.get("fhr_vista_gj_cache")
                if v_cache and v_cache[0] == map_sig:
                    slug_v = niv_q.replace(" ", "_").replace("(", "").replace(")", "")
                    st.download_button(
                        f"⬇️ Descargar GeoJSON Poligonal Full-Res ({v_cache[1]:,} polígonos)",
                        data=v_cache[2].encode("utf-8"),
                        file_name=f"vw_matriz_maestra_fractal_{slug_v}.geojson",
                        mime="application/geo+json",
                        type="primary",
                        key=f"fhr_dl_gj_view_{slug_v}",
                        width="stretch",
                        help="Guarda el GeoJSON poligonal Full-Res en EPSG:4326 con todas las métricas morfométricas y de torrencialidad para abrir directamente en QGIS.",
                    )
                else:
                    st.caption(
                        "En **QGIS → Capa → Añadir capa PostGIS**, conecta directamente a "
                        "`public.vw_matriz_maestra_fractal_geom` (geometría: `geom`, llave primaria: `fid`, EPSG:4326) "
                        "para simbolizar las 1,597+ cuencas en vivo sin descargar archivos."
                    )

            # --- TABLA COMPLETA, GRÁFICOS Y EXPORTACIONES TABULARES ---
            st.divider()
            df_sql_full, err_full = fmdb.cargar_matriz_maestra_desde_supabase(nivel_analisis=niv_q, limit=5000)
            if err_full:
                st.error(f"Error leyendo registros: {err_full}")
            elif not df_sql_full.empty:
                _render_graficos_y_descargas_matriz(
                    df_m=df_sql_full,
                    gdf_m=None,
                    key_prefix=f"Supabase_Matriz_Maestra_{niv_q.replace(' ', '_').replace('(', '').replace(')', '')}",
                    titulo_reporte=f"Matriz Maestra Acumulada Supabase — {niv_q}",
                )
