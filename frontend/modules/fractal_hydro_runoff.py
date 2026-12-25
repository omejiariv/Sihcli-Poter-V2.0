# frontend/modules/fractal_hydro_runoff.py
"""
Fase 6D — Modelación Hidrológica en Redes Antropizadas (Caudales Máximos Q_max,
Tiempos de Concentración Tc Natural vs. Urbano, Sensibilidad AMC I/II/III,
Conexión a Estación IDEAM Más Cercana e Hidrogramas de Diseño Q(t)).

Integra la morfometría real extraída del DEM + Red D8 (Horton-Strahler) + Red Vial OSM +
Coberturas Cob2026 para simular:
  1. Conexión automática a la estación IDEAM más cercana desde la base regional
     (Supabase PostgreSQL / archivos locales SIHCLI-POTER / catálogo de referencia Antioquia).
  2. Tiempo de Concentración Natural (Kirpich, Témez, Giandotti y SCS Lag) y su
     acortamiento físico en ambientes antropizados (impermeabilización + densidad/pendiente vial).
  3. Caudales Máximos Q_max (m³/s) para Tr = 2, 5, 10, 25, 50 y 100 años mediante ensamble:
       - SCS–Número de Curva (CN espacial con ajuste por humedad AMC I/II/III y pendiente).
       - Método Racional Modificado (óptimo para microcuencas y barrios urbanos <= 25 km²).
       - GIUH Fractal (Rodríguez-Iturbe & Valdés, 1979) alimentado con Rb y L_Ω reales de D8.
       - Factor de Abultamiento Torrencial (Bulking Factor) cuando Melton >= 0.22–0.30.
  4. Análisis automático de sensibilidad AMC I / II / III y Caja de Diagnóstico Ejecutivo
     comparando el escenario actual vs. Portafolio Arcoíris (SUDS + SbN).

El núcleo matemático NO importa Streamlit para facilitar pruebas CLI y reutilización.
"""

from __future__ import annotations

import glob
import html
import io
import math
import os
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd


# ==============================================================================
# 1. CURVAS IDF REGIONALES DE ANTIOQUIA / TRÓPICO ANDINO (MODELO BERNARD-IDEAM)
#    I(Tr, d_min) = a * (Tr ** m) / ((d_min + b) ** c)  [mm/h]
# ==============================================================================
OPCION_IDF_ESTACION_AUTO = "📡 Estación más cercana (Red Regional: IDEAM · SIATA · EPM · ISAGEN · PIRAGUA)"
OPCION_IDF_IDEAM_AUTO = OPCION_IDF_ESTACION_AUTO  # Alias retrocompatible

PERFILES_IDF_ANTIOQUIA: Dict[str, Dict[str, Any]] = {
    OPCION_IDF_ESTACION_AUTO: {
        "a": 940.0,
        "m": 0.19,
        "b": 11.0,
        "c": 0.73,
        "p24_tr10_ref_mm": 98.0,
        "descripcion": "Calibra automáticamente la curva IDF con la estación hidrometeorológica más cercana de tu base de datos regional (IDEAM, SIATA, EPM, ISAGEN, PIRAGUA, Cornare, Cenicafé, etc.).",
    },
    "Valle de Aburrá / Medellín (Andino Urbano)": {
        "a": 940.0,
        "m": 0.19,
        "b": 11.0,
        "c": 0.73,
        "p24_tr10_ref_mm": 98.0,
        "descripcion": "Gradiente convectivo típico de Medellín y laderas del Valle de Aburrá (estaciones Olaya Herrera / SIATA).",
    },
    "Oriente Antioqueño / Altiplano (Rionegro–Guarne)": {
        "a": 820.0,
        "m": 0.18,
        "b": 10.5,
        "c": 0.72,
        "p24_tr10_ref_mm": 88.0,
        "descripcion": "Altiplano de San Nicolás (>2,100 m s.n.m.): aguaceros frecuentes de intensidad moderada-alta.",
    },
    "Vertiente Cafetera / Suroeste y Occidente": {
        "a": 1060.0,
        "m": 0.20,
        "b": 11.5,
        "c": 0.74,
        "p24_tr10_ref_mm": 112.0,
        "descripcion": "Vertientes andinas húmedas con fuerte efecto orográfico y tormentas de alta intensidad.",
    },
    "Bajo Cauca / Urabá / Magdalena Medio (Tierras Bajas)": {
        "a": 1290.0,
        "m": 0.21,
        "b": 12.0,
        "c": 0.71,
        "p24_tr10_ref_mm": 148.0,
        "descripcion": "Lluvias convectivas tropicales muy intensas típicas de zonas bajas y húmedas de Antioquia.",
    },
    "Personalizado por P₂₄h (Desagregación IDEAM)": {
        "a": 940.0,
        "m": 0.19,
        "b": 11.0,
        "c": 0.73,
        "p24_tr10_ref_mm": 100.0,
        "descripcion": "Escala la curva IDF automáticamente a partir de la precipitación máxima diaria P₂₄h (Tr=10 años) que ingreses.",
    },
}

PERIODOS_RETORNO_DEF: List[int] = [2, 5, 10, 25, 50, 100]

ESCENARIOS_CLIMA: Dict[str, float] = {
    "Histórico Base (0%)": 0.0,
    "La Niña Moderada (+15%)": 15.0,
    "Cambio Climático SSP2-4.5 (+20%)": 20.0,
    "Extremo La Niña + SSP5-8.5 (+35%)": 35.0,
}

# Catálogo de respaldo con estaciones IDEAM emblemáticas de Antioquia (solo si no responde Supabase/local)
_ESTACIONES_IDEAM_REF_ANTIOQUIA: List[Dict[str, Any]] = [
    {"codigo": "27015070", "entidad": "IDEAM", "nombre": "Olaya Herrera", "municipio": "Medellín", "lat": 6.2200, "lon": -75.5906, "elev_m": 1490, "p_anual_mm": 1685.0, "p24_tr10_mm": 98.0, "perfil_base": "Valle de Aburrá / Medellín (Andino Urbano)"},
    {"codigo": "27015090", "entidad": "IDEAM", "nombre": "Tulio Ospina", "municipio": "Bello", "lat": 6.3208, "lon": -75.5494, "elev_m": 1438, "p_anual_mm": 1590.0, "p24_tr10_mm": 94.0, "perfil_base": "Valle de Aburrá / Medellín (Andino Urbano)"},
    {"codigo": "27010810", "entidad": "EPM", "nombre": "Miguel de Aguinaga", "municipio": "Medellín", "lat": 6.2518, "lon": -75.5636, "elev_m": 1510, "p_anual_mm": 1750.0, "p24_tr10_mm": 101.0, "perfil_base": "Valle de Aburrá / Medellín (Andino Urbano)"},
    {"codigo": "27015290", "entidad": "IDEAM", "nombre": "La Aldea (Caldas)", "municipio": "Caldas", "lat": 6.0869, "lon": -75.6356, "elev_m": 1820, "p_anual_mm": 2240.0, "p24_tr10_mm": 108.0, "perfil_base": "Valle de Aburrá / Medellín (Andino Urbano)"},
    {"codigo": "23085270", "entidad": "IDEAM", "nombre": "Aeropuerto J.M. Córdova", "municipio": "Rionegro", "lat": 6.1645, "lon": -75.4231, "elev_m": 2142, "p_anual_mm": 2120.0, "p24_tr10_mm": 91.0, "perfil_base": "Oriente Antioqueño / Altiplano (Rionegro–Guarne)"},
    {"codigo": "23080720", "entidad": "IDEAM", "nombre": "Guarne (Cabecera)", "municipio": "Guarne", "lat": 6.2802, "lon": -75.4426, "elev_m": 2150, "p_anual_mm": 2040.0, "p24_tr10_mm": 89.0, "perfil_base": "Oriente Antioqueño / Altiplano (Rionegro–Guarne)"},
    {"codigo": "23080640", "entidad": "EPM", "nombre": "Santa Elena", "municipio": "Medellín", "lat": 6.2108, "lon": -75.4981, "elev_m": 2550, "p_anual_mm": 2290.0, "p24_tr10_mm": 93.0, "perfil_base": "Oriente Antioqueño / Altiplano (Rionegro–Guarne)"},
    {"codigo": "23080510", "entidad": "IDEAM", "nombre": "Marinilla", "municipio": "Marinilla", "lat": 6.1736, "lon": -75.3375, "elev_m": 2120, "p_anual_mm": 2180.0, "p24_tr10_mm": 92.0, "perfil_base": "Oriente Antioqueño / Altiplano (Rionegro–Guarne)"},
    {"codigo": "27010950", "entidad": "EPM", "nombre": "San Pedro de los Milagros", "municipio": "San Pedro", "lat": 6.4633, "lon": -75.5567, "elev_m": 2475, "p_anual_mm": 1820.0, "p24_tr10_mm": 86.0, "perfil_base": "Oriente Antioqueño / Altiplano (Rionegro–Guarne)"},
    {"codigo": "27011120", "entidad": "SIATA", "nombre": "Barbosa", "municipio": "Barbosa", "lat": 6.4381, "lon": -75.3319, "elev_m": 1300, "p_anual_mm": 2380.0, "p24_tr10_mm": 110.0, "perfil_base": "Vertiente Cafetera / Suroeste y Occidente"},
    {"codigo": "26215010", "entidad": "PIRAGUA", "nombre": "Santa Fe de Antioquia", "municipio": "Santa Fe de Antioquia", "lat": 6.5569, "lon": -75.8281, "elev_m": 550, "p_anual_mm": 1140.0, "p24_tr10_mm": 92.0, "perfil_base": "Vertiente Cafetera / Suroeste y Occidente"},
    {"codigo": "26205040", "entidad": "IDEAM", "nombre": "Andes (Suroeste)", "municipio": "Andes", "lat": 5.6561, "lon": -75.8789, "elev_m": 1360, "p_anual_mm": 2450.0, "p24_tr10_mm": 116.0, "perfil_base": "Vertiente Cafetera / Suroeste y Occidente"},
    {"codigo": "23080420", "entidad": "ISAGEN", "nombre": "Sonsón", "municipio": "Sonsón", "lat": 5.7100, "lon": -75.3106, "elev_m": 2475, "p_anual_mm": 2350.0, "p24_tr10_mm": 102.0, "perfil_base": "Oriente Antioqueño / Altiplano (Rionegro–Guarne)"},
    {"codigo": "27025010", "entidad": "IDEAM", "nombre": "Yarumal", "municipio": "Yarumal", "lat": 6.9631, "lon": -75.4172, "elev_m": 2265, "p_anual_mm": 2420.0, "p24_tr10_mm": 105.0, "perfil_base": "Vertiente Cafetera / Suroeste y Occidente"},
    {"codigo": "23095020", "entidad": "IDEAM", "nombre": "Puerto Berrío", "municipio": "Puerto Berrío", "lat": 6.4903, "lon": -74.4036, "elev_m": 125, "p_anual_mm": 2650.0, "p24_tr10_mm": 144.0, "perfil_base": "Bajo Cauca / Urabá / Magdalena Medio (Tierras Bajas)"},
    {"codigo": "12015070", "entidad": "IDEAM", "nombre": "Apartadó (Uniban)", "municipio": "Apartadó", "lat": 7.8831, "lon": -76.6258, "elev_m": 30, "p_anual_mm": 2880.0, "p24_tr10_mm": 156.0, "perfil_base": "Bajo Cauca / Urabá / Magdalena Medio (Tierras Bajas)"},
    {"codigo": "25025270", "entidad": "IDEAM", "nombre": "Caucasia (Aeropuerto)", "municipio": "Caucasia", "lat": 7.9686, "lon": -75.1981, "elev_m": 50, "p_anual_mm": 2580.0, "p24_tr10_mm": 148.0, "perfil_base": "Bajo Cauca / Urabá / Magdalena Medio (Tierras Bajas)"},
]


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Distancia geodésica en kilómetros entre dos puntos WGS84."""
    r_km = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2.0) ** 2 + math.cos(p1) * math.cos(p2) * (math.sin(dl / 2.0) ** 2)
    return 2.0 * r_km * math.asin(min(1.0, math.sqrt(max(0.0, a))))


def _estimar_p24_tr10_desde_mensual(p_anual_mm: float, p_mes_max_mm: Optional[float] = None, elev_m: Optional[float] = None) -> float:
    """
    Estima P24h (Tr=10 años) en mm a partir de precipitación media anual y máxima mensual
    de la serie IDEAM usando escalamiento hidroclimático regional para Antioquia.
    """
    pa = float(np.clip(p_anual_mm, 650.0, 5200.0))
    pm = float(p_mes_max_mm) if (p_mes_max_mm is not None and float(p_mes_max_mm) > 40.0) else (pa * 0.145)
    # Ajuste orográfico suave: zonas bajas tropicales (<900 m) tienen eventos convectivos diarios más intensos
    bono_baja = 14.0 if (elev_m is not None and float(elev_m) < 900.0) else (0.0 if (elev_m is None or float(elev_m) < 2000.0) else -6.0)
    p24 = 42.0 + 0.022 * pa + 0.085 * min(900.0, pm) + bono_baja
    return round(float(np.clip(p24, 65.0, 195.0)), 1)


def _inferir_perfil_idf_por_zona(elev_m: Optional[float], p_anual_mm: float) -> str:
    if elev_m is not None and float(elev_m) < 900.0 and p_anual_mm >= 2000.0:
        return "Bajo Cauca / Urabá / Magdalena Medio (Tierras Bajas)"
    if elev_m is not None and float(elev_m) >= 2050.0:
        return "Oriente Antioqueño / Altiplano (Rionegro–Guarne)"
    if p_anual_mm >= 2250.0:
        return "Vertiente Cafetera / Suroeste y Occidente"
    return "Valle de Aburrá / Medellín (Andino Urbano)"


def _normalizar_entidad_red(ent_raw: Any, tabla_origen: str = "") -> str:
    """Normaliza la red/entidad operadora (IDEAM, SIATA, EPM, ISAGEN, PIRAGUA, Cornare, Cenicafé, etc.)."""
    txt = str(ent_raw or "").strip()
    up = txt.upper()
    tl = str(tabla_origen or "").lower()
    if txt:
        for clave, canon in (
            ("SIATA", "SIATA"),
            ("PIRAGUA", "PIRAGUA"),
            ("CORANTIOQUIA", "PIRAGUA / Corantioquia"),
            ("ISAGEN", "ISAGEN"),
            ("EPM", "EPM"),
            ("EMPRESAS PUBLICAS", "EPM"),
            ("IDEAM", "IDEAM"),
            ("CORNARE", "Cornare"),
            ("CENICAFE", "Cenicafé"),
            ("CORPOURABA", "Corpourabá"),
            ("UNAL", "UNAL"),
            ("EAFIT", "EAFIT"),
        ):
            if clave in up:
                return canon
        return txt[:36]

    for clave, canon in (
        ("siata", "SIATA"),
        ("piragua", "PIRAGUA"),
        ("isagen", "ISAGEN"),
        ("epm", "EPM"),
        ("ideam", "IDEAM"),
        ("cornare", "Cornare"),
        ("cenicafe", "Cenicafé"),
    ):
        if clave in tl:
            return canon
    return "Red Regional"


def _consultar_estaciones_ideam_supabase(lat: float, lon: float, top_k: int = 10) -> List[Dict[str, Any]]:
    """
    Autodescubre en Supabase (`public`) las tablas de estaciones de TODAS las redes
    disponibles en el modelo (IDEAM, SIATA, EPM, ISAGEN, PIRAGUA, Cornare, Cenicafé, etc.)
    junto con sus series de precipitación, identifica la entidad real de cada estación,
    calcula distancia Haversine al centroide y deriva P24h (Tr=10 años).
    """
    try:
        from sqlalchemy import text
        from modules.db_manager import get_engine

        engine = get_engine()
        with engine.begin() as conn:
            conn.execute(text("SET LOCAL statement_timeout = '10s'"))
            rows_tb = conn.execute(
                text(
                    "SELECT c.table_name, c.column_name "
                    "FROM information_schema.columns c "
                    "JOIN information_schema.tables t "
                    "  ON t.table_schema = c.table_schema AND t.table_name = c.table_name "
                    "WHERE c.table_schema = 'public' AND t.table_type IN ('BASE TABLE', 'VIEW') "
                    "ORDER BY c.table_name, c.ordinal_position"
                )
            ).fetchall()
            por_tabla: Dict[str, List[str]] = {}
            for tb, col in rows_tb:
                por_tabla.setdefault(str(tb), []).append(str(col))

            def _pick(cols: List[str], cands: Tuple[str, ...]) -> Optional[str]:
                cmap = {c.lower(): c for c in cols}
                for cand in cands:
                    if cand in cmap:
                        return cmap[cand]
                for cand in cands:
                    for cl, cr in cmap.items():
                        if cand in cl:
                            return cr
                return None

            candidatas_est = []
            for tb, cols in por_tabla.items():
                tl = tb.lower()
                if tl.startswith("vw_matriz_maestra") or "matriz_maestra" in tl or "territorio_unidades" in tl:
                    continue
                if not any(kw in tl for kw in ("estacion", "ideam", "siata", "epm", "isagen", "piragua", "meteo", "clima", "pluvio", "precipit")):
                    continue
                c_lat = _pick(cols, ("latitud", "lat", "y_wgs84", "coord_y"))
                c_lon = _pick(cols, ("longitud", "lon", "lng", "x_wgs84", "coord_x"))
                c_cod = _pick(cols, ("codigo", "codigo_estacion", "id_estacion", "estacion_id", "cod_estacion", "id"))
                c_nom = _pick(cols, ("nombre", "nombre_estacion", "estacion", "nom_estacion"))
                if c_lat and c_lon and (c_cod or c_nom):
                    prio = 0 if ("estacion" in tl and "serie" not in tl and "mens" not in tl and "diar" not in tl) else (1 if "estacion" in tl else 2)
                    candidatas_est.append((prio, tb, cols, c_lat, c_lon, c_cod, c_nom))

            if not candidatas_est:
                return []

            candidatas_est.sort(key=lambda x: (x[0], x[1]))

            cercanas: List[Dict[str, Any]] = []
            vistos = set()
            tablas_leidas = set()

            for _, tb_est, cols_est, c_lat, c_lon, c_cod, c_nom in candidatas_est[:4]:
                tablas_leidas.add(tb_est)
                c_ent = _pick(cols_est, ("entidad", "red", "operador", "fuente", "institucion", "origen", "propietario", "empresa", "agencia", "subred", "autoridad"))
                c_mun = _pick(cols_est, ("municipio", "nom_mpio", "mpio"))
                c_elev = _pick(cols_est, ("altitud", "elevacion", "elev_m", "altura", "z"))
                c_pan = _pick(cols_est, ("p_anual", "ppt_anual", "precipitacion_anual", "media_anual"))
                c_p24 = _pick(cols_est, ("p24_tr10", "p_max_24h", "p24h"))

                sel = [
                    f'CAST("{c_cod}" AS TEXT) AS cod' if c_cod else "''::text AS cod",
                    f'CAST("{c_nom}" AS TEXT) AS nom' if c_nom else "''::text AS nom",
                    f'CAST("{c_ent}" AS TEXT) AS ent' if c_ent else "''::text AS ent",
                    f'CAST("{c_mun}" AS TEXT) AS mun' if c_mun else "''::text AS mun",
                    f'CAST("{c_lat}" AS DOUBLE PRECISION) AS lat',
                    f'CAST("{c_lon}" AS DOUBLE PRECISION) AS lon',
                    f'CAST("{c_elev}" AS DOUBLE PRECISION) AS elev' if c_elev else "NULL::double precision AS elev",
                    f'CAST("{c_pan}" AS DOUBLE PRECISION) AS pan' if c_pan else "NULL::double precision AS pan",
                    f'CAST("{c_p24}" AS DOUBLE PRECISION) AS p24' if c_p24 else "NULL::double precision AS p24",
                ]
                try:
                    rows_e = conn.execute(
                        text(
                            f'SELECT DISTINCT {", ".join(sel)} FROM public."{tb_est}" '
                            f'WHERE "{c_lat}" IS NOT NULL AND "{c_lon}" IS NOT NULL LIMIT 3500'
                        )
                    ).fetchall()
                except Exception:
                    continue

                for cod, nom, ent, mun, la, lo, elev, pan, p24 in rows_e:
                    try:
                        la_f, lo_f = float(la), float(lo)
                        if not (-5.0 <= la_f <= 14.0 and -82.0 <= lo_f <= -66.0):
                            continue
                    except Exception:
                        continue
                    cod_s = str(cod or "").strip() or "S/C"
                    nom_s = str(nom or cod_s or "Estación").strip()
                    ent_s = _normalizar_entidad_red(ent, tb_est)
                    clave = (cod_s.lower(), nom_s.lower())
                    if clave in vistos:
                        continue
                    vistos.add(clave)
                    dist = _haversine_km(lat, lon, la_f, lo_f)
                    cercanas.append({
                        "codigo": cod_s,
                        "entidad": ent_s,
                        "nombre": nom_s,
                        "municipio": str(mun or "").strip(),
                        "lat": round(la_f, 5),
                        "lon": round(lo_f, 5),
                        "elev_m": round(float(elev), 0) if elev is not None else None,
                        "distancia_km": round(dist, 2),
                        "p_anual_mm": float(pan) if (pan is not None and float(pan) > 100.0) else None,
                        "p24_tr10_mm": float(p24) if (p24 is not None and float(p24) > 25.0) else None,
                        "p_mes_max_mm": None,
                        "n_registros": None,
                        "fuente": f"Supabase (`public.{tb_est}`)",
                    })

            if not cercanas:
                return []

            cercanas.sort(key=lambda d: d["distancia_km"])
            top_list = cercanas[: max(1, int(top_k))]

            necesita_serie = any(st_i["p24_tr10_mm"] is None for st_i in top_list)
            if necesita_serie:
                series_cands = []
                for tb, cols in por_tabla.items():
                    tl = tb.lower()
                    if tb in tablas_leidas:
                        continue
                    if any(kw in tl for kw in ("precipit", "lluvia", "clima_mens", "ideam_mens", "series", "medicion", "datos_hidro")):
                        cs_cod = _pick(cols, ("codigo", "codigo_estacion", "id_estacion", "estacion_id", "cod_estacion", "id"))
                        cs_val = _pick(cols, ("precipitacion", "valor", "ppt", "lluvia", "mm"))
                        if cs_cod and cs_val:
                            series_cands.append((tb, cs_cod, cs_val))
                for tb_s, cs_cod, cs_val in series_cands[:3]:
                    for st_i in top_list:
                        if st_i["p24_tr10_mm"] is not None or st_i["p_anual_mm"] is not None or st_i["codigo"] == "S/C":
                            continue
                        try:
                            r_s = conn.execute(
                                text(
                                    f'SELECT COUNT(*), AVG(CAST("{cs_val}" AS DOUBLE PRECISION)), '
                                    f'MAX(CAST("{cs_val}" AS DOUBLE PRECISION)) '
                                    f'FROM public."{tb_s}" '
                                    f'WHERE CAST("{cs_cod}" AS TEXT) = :cod AND "{cs_val}" IS NOT NULL'
                                ),
                                {"cod": st_i["codigo"]},
                            ).fetchone()
                            if r_s and int(r_s[0] or 0) >= 12 and r_s[1] is not None:
                                st_i["n_registros"] = int(r_s[0])
                                avg_v = float(r_s[1])
                                max_v = float(r_s[2] or 0.0)
                                if avg_v >= 25.0:
                                    st_i["p_anual_mm"] = round(avg_v * 12.0, 1)
                                    st_i["p_mes_max_mm"] = round(max_v, 1)
                                    st_i["fuente"] = f"Supabase (`public.{tb_s}` · {st_i['n_registros']} reg. mensuales)"
                                else:
                                    st_i["p_anual_mm"] = round(avg_v * 365.25, 1)
                                    st_i["p24_tr10_mm"] = round(float(np.clip(max_v * 0.88, 65.0, 210.0)), 1)
                                    st_i["fuente"] = f"Supabase (`public.{tb_s}` · {st_i['n_registros']} reg. diarios)"
                        except Exception:
                            continue

            for st_i in top_list:
                pa = st_i["p_anual_mm"] or 1950.0
                st_i["p_anual_mm"] = round(float(pa), 1)
                if st_i["p24_tr10_mm"] is None:
                    st_i["p24_tr10_mm"] = _estimar_p24_tr10_desde_mensual(pa, st_i.get("p_mes_max_mm"), st_i.get("elev_m"))
                    st_i["metodo_p24"] = f"Escalamiento regional desde serie mensual ({st_i['entidad']})"
                else:
                    st_i["metodo_p24"] = f"Registro directo / serie diaria ({st_i['entidad']})"
                st_i["perfil_base"] = _inferir_perfil_idf_por_zona(st_i.get("elev_m"), pa)

            return top_list
    except Exception:
        return []


def buscar_estaciones_red_cercanas(
    lat: float,
    lon: float,
    top_k: int = 10,
    permitir_supabase: bool = True,
) -> List[Dict[str, Any]]:
    """
    Retorna las `top_k` estaciones hidrometeorológicas más cercanas al centroide `(lat, lon)`
    entre TODAS las redes disponibles en tu base de datos (IDEAM, SIATA, EPM, ISAGEN,
    PIRAGUA, Cornare, Cenicafé, etc.):
      1. Primero consulta en vivo la base regional en Supabase (`public`).
      2. Si no encuentra tablas o no hay conexión, usa el catálogo de referencia multi-red
         de Antioquia para garantizar operación 100% continua.
    """
    if permitir_supabase:
        res_sql = _consultar_estaciones_ideam_supabase(lat, lon, top_k=top_k)
        if res_sql:
            return res_sql

    res_ref: List[Dict[str, Any]] = []
    for st_r in _ESTACIONES_IDEAM_REF_ANTIOQUIA:
        d_km = _haversine_km(lat, lon, st_r["lat"], st_r["lon"])
        item = dict(st_r)
        item["distancia_km"] = round(d_km, 2)
        item["entidad"] = item.get("entidad") or "IDEAM"
        item["fuente"] = f"Red de Referencia Antioquia ({item['entidad']})"
        item["metodo_p24"] = f"Referencia climática regional ({item['entidad']}, Tr=10 años)"
        res_ref.append(item)
    res_ref.sort(key=lambda d: d["distancia_km"])
    return res_ref[: max(1, int(top_k))]


# Alias retrocompatible
buscar_estaciones_ideam_cercanas = buscar_estaciones_red_cercanas


def calcular_intensidad_idf_mm_h(
    tr_anos: float,
    duracion_min: float,
    perfil_idf: str = "Valle de Aburrá / Medellín (Andino Urbano)",
    factor_clima_pct: float = 0.0,
    p24_tr10_custom_mm: Optional[float] = None,
) -> float:
    """Calcula la intensidad de lluvia I(Tr, d) en mm/h según perfil IDF regional."""
    cfg = PERFILES_IDF_ANTIOQUIA.get(perfil_idf) or PERFILES_IDF_ANTIOQUIA["Valle de Aburrá / Medellín (Andino Urbano)"]
    tr = max(1.01, float(tr_anos))
    d = max(5.0, float(duracion_min))
    i_base = cfg["a"] * (tr ** cfg["m"]) / ((d + cfg["b"]) ** cfg["c"])

    escala_p24 = 1.0
    if p24_tr10_custom_mm is not None and float(p24_tr10_custom_mm) > 10.0:
        escala_p24 = float(p24_tr10_custom_mm) / max(10.0, float(cfg["p24_tr10_ref_mm"]))

    f_clima = 1.0 + max(-30.0, min(100.0, float(factor_clima_pct))) / 100.0
    return round(float(i_base * escala_p24 * f_clima), 2)


# ==============================================================================
# 2. EXTRACCIÓN DE PARÁMETROS FÍSICOS DESDE `res_hr` Y CÁLCULO DE Tc DUAL
# ==============================================================================
def extraer_parametros_fisicos_cuenca(res_hr: Dict[str, Any]) -> Dict[str, Any]:
    """Consolida todos los parámetros geomorfológicos, viales y de cobertura desde `res_hr`."""
    sd = (res_hr.get("hidro") or {}).get("stats_dem") or {}
    sc = (res_hr.get("calles") or {}).get("stats_calles") or {}
    frac = res_hr.get("fractal") or {}
    torr = res_hr.get("torrencialidad") or {}
    bbox = res_hr.get("bbox_wgs84") or (-75.56, 6.20, -75.50, 6.26)
    lat_c = round(0.5 * (float(bbox[1]) + float(bbox[3])), 5)
    lon_c = round(0.5 * (float(bbox[0]) + float(bbox[2])), 5)

    area_km2 = max(0.05, float(sd.get("area_km2") or 1.0))
    relieve_m = max(1.0, float(sd.get("relieve_m") or 50.0))
    pend_media_pct = max(0.3, float(sd.get("pendiente_media_pct") or 5.0))
    pend_p90_pct = max(pend_media_pct, float(sd.get("pendiente_p90_pct") or pend_media_pct))

    ancho_km = float(res_hr.get("ancho_km") or math.sqrt(area_km2))
    alto_km = float(res_hr.get("alto_km") or math.sqrt(area_km2))
    sinu = float(frac.get("sinuosidad_media") or 1.15)
    sinu = float(np.clip(sinu, 1.02, 1.85))

    # Longitud del cauce principal Lc (km): Ley de Hack (1.4 * A^0.6) calibrada con eje del polígono
    lc_hack = 1.40 * (area_km2 ** 0.60)
    lc_geom = max(ancho_km, alto_km) * 0.88 * sinu
    lc_km = max(0.25, 0.55 * lc_hack + 0.45 * lc_geom)

    # Pendiente del cauce principal Sc (m/m)
    sc_rel = (relieve_m * 0.72) / (lc_km * 1000.0)
    sc_dem = (pend_media_pct / 100.0) * 0.45
    pend_cauce_m_m = float(np.clip(0.65 * sc_rel + 0.35 * sc_dem, 0.0015, 0.45))

    pct_bosque = res_hr.get("pct_bosque")
    pct_urbano = res_hr.get("pct_urbano")
    bosque_eff = float(np.clip(pct_bosque, 0.0, 100.0)) if pct_bosque is not None else 40.0
    urbano_eff = float(np.clip(pct_urbano, 0.0, 100.0)) if pct_urbano is not None else 10.0
    if bosque_eff + urbano_eff > 100.0:
        tot_bu = bosque_eff + urbano_eff
        bosque_eff = bosque_eff / tot_bu * 100.0
        urbano_eff = urbano_eff / tot_bu * 100.0
    mixto_eff = max(0.0, 100.0 - bosque_eff - urbano_eff)

    long_vial_km = max(0.0, float(sc.get("longitud_vial_km") or 0.0))
    dens_vial_km_km2 = long_vial_km / area_km2
    pend_vial_pct = float(sc.get("pendiente_vial_media_pct") or (pend_media_pct * 0.55))
    n_vias_torr = int(sc.get("n_tramos_torrenciales") or 0)

    orden_s = max(1, int(frac.get("orden_strahler_max") or sd.get("orden_strahler_d8") or 3))
    rb = float(frac.get("relacion_bifurcacion_rb") or sd.get("rb_horton_d8") or 3.8)
    rb = float(np.clip(rb, 2.0, 6.5))
    d2d = float(frac.get("dimension_fractal_2d") or 1.35)
    long_red_km = max(lc_km, float(sd.get("longitud_red_d8_km") or lc_km * 2.5))
    dd = long_red_km / area_km2
    melton = float(torr.get("numero_melton") or ((relieve_m / 1000.0) / math.sqrt(area_km2)))
    itmf = float(torr.get("indice_torrencialidad_tmf") or 35.0)

    return {
        "nombre_territorio": str(res_hr.get("nombre_territorio") or "Cuenca"),
        "lat_centroide": lat_c,
        "lon_centroide": lon_c,
        "area_km2": round(area_km2, 3),
        "relieve_m": round(relieve_m, 1),
        "pendiente_media_pct": round(pend_media_pct, 2),
        "pendiente_p90_pct": round(pend_p90_pct, 2),
        "lc_km": round(lc_km, 3),
        "pendiente_cauce_m_m": round(pend_cauce_m_m, 5),
        "sinuosidad": round(sinu, 3),
        "pct_bosque": round(bosque_eff, 2),
        "pct_urbano": round(urbano_eff, 2),
        "pct_mixto_agro": round(mixto_eff, 2),
        "cobertura_medida": (pct_bosque is not None and pct_urbano is not None),
        "longitud_vial_km": round(long_vial_km, 2),
        "densidad_vial_km_km2": round(dens_vial_km_km2, 2),
        "pendiente_vial_pct": round(pend_vial_pct, 2),
        "n_vias_torrenciales": n_vias_torr,
        "orden_strahler": orden_s,
        "rb_horton": round(rb, 3),
        "d2d_fractal": round(d2d, 3),
        "longitud_red_km": round(long_red_km, 2),
        "dd_km_km2": round(dd, 3),
        "numero_melton": round(melton, 3),
        "itmf": round(itmf, 1),
        "twi_pct": float(sd.get("pct_area_inundacion_twi") or 0.0),
        "spi_pct": float(sd.get("pct_area_torrencial_spi") or 0.0),
    }


def _ajustar_cn_amc(cn_ii: float, amc: str = "AMC II (Normal)") -> float:
    """Convierte CN(II) a condición seca AMC I o húmeda/saturada AMC III (Chow et al. 1988)."""
    cn = float(np.clip(cn_ii, 30.0, 98.0))
    amc_u = str(amc or "II").upper()
    if "III" in amc_u or "HUMED" in amc_u or "SATUR" in amc_u:
        cn_out = (23.0 * cn) / (10.0 + 0.13 * cn)
    elif " I " in f" {amc_u} " or amc_u.endswith(" I") or "SEC" in amc_u:
        cn_out = (4.2 * cn) / (10.0 - 0.058 * cn)
    else:
        cn_out = cn
    return round(float(np.clip(cn_out, 30.0, 98.5)), 2)


def calcular_cn_compuesto(
    pct_bosque: float,
    pct_urbano: float,
    pct_mixto: float,
    pendiente_media_pct: float,
    grupo_suelo: str = "B (Franco-arcilloso andino)",
    amc: str = "AMC II (Normal)",
    pct_suds_urbano: float = 0.0,
    pct_restauracion_bosque: float = 0.0,
) -> Dict[str, Any]:
    """
    Estima el Número de Curva (CN) compuesto NRCS TR-55 ajustado por grupo hidrológico
    de suelo (A/B/C/D), pendiente (Huang et al. 2006), humedad antecedente (AMC) y
    posibles intervenciones Arcoíris (SUDS urbano + Restauración SbN).
    """
    tabla_cn = {
        "A": {"bosque": 36.0, "mixto": 58.0, "urbano": 89.0, "suds": 70.0},
        "B": {"bosque": 58.0, "mixto": 74.0, "urbano": 92.0, "suds": 75.0},
        "C": {"bosque": 72.0, "mixto": 82.0, "urbano": 94.0, "suds": 80.0},
        "D": {"bosque": 79.0, "mixto": 86.0, "urbano": 95.0, "suds": 84.0},
    }
    letra = str(grupo_suelo or "B").strip()[:1].upper()
    cns = tabla_cn.get(letra, tabla_cn["B"])

    f_rest = float(np.clip(pct_restauracion_bosque, 0.0, 100.0)) / 100.0
    delta_bosq = pct_mixto * f_rest
    bosq_fin = pct_bosque + delta_bosq
    mix_fin = max(0.0, pct_mixto - delta_bosq)

    f_suds = float(np.clip(pct_suds_urbano, 0.0, 100.0)) / 100.0
    urb_suds = pct_urbano * f_suds
    urb_conv = max(0.0, pct_urbano - urb_suds)

    tot = max(1e-6, bosq_fin + mix_fin + urb_conv + urb_suds)
    cn_ii_base = (
        bosq_fin * cns["bosque"]
        + mix_fin * cns["mixto"]
        + urb_conv * cns["urbano"]
        + urb_suds * cns["suds"]
    ) / tot

    s_dec = float(np.clip(pendiente_media_pct / 100.0, 0.005, 0.80))
    cn_ii_pend = cn_ii_base * (322.79 + 15.63 * s_dec) / (s_dec + 323.52)
    cn_ii_pend = float(np.clip(cn_ii_pend, 32.0, 98.0))

    cn_eff = _ajustar_cn_amc(cn_ii_pend, amc)
    s_mm = (25400.0 / cn_eff) - 254.0
    ia_mm = 0.2 * s_mm

    f_pend_c = float(np.clip((pendiente_media_pct - 5.0) / 80.0, 0.0, 0.14))
    c_comp = (
        bosq_fin * (0.18 + 0.5 * f_pend_c)
        + mix_fin * (0.38 + 0.7 * f_pend_c)
        + urb_conv * (0.82 + 0.3 * f_pend_c)
        + urb_suds * (0.48 + 0.4 * f_pend_c)
    ) / tot
    if "III" in str(amc).upper():
        c_comp = min(0.95, c_comp * 1.12)
    elif " I " in f" {str(amc).upper()} " or str(amc).upper().endswith(" I"):
        c_comp = max(0.10, c_comp * 0.86)

    return {
        "cn_ii_base": round(cn_ii_base, 2),
        "cn_ii_pend": round(cn_ii_pend, 2),
        "cn_efectivo": round(cn_eff, 2),
        "s_retencion_mm": round(s_mm, 2),
        "ia_abstraccion_mm": round(ia_mm, 2),
        "c_racional": round(float(np.clip(c_comp, 0.10, 0.95)), 3),
        "pct_bosque_esc": round(bosq_fin, 2),
        "pct_urbano_suds_esc": round(urb_suds, 2),
    }


def calcular_tiempos_concentracion(
    params: Dict[str, Any],
    cn_info: Dict[str, Any],
    pct_suds_urbano: float = 0.0,
    pct_restauracion_bosque: float = 0.0,
) -> Dict[str, Any]:
    """
    Calcula el Tiempo de Concentración Natural (4 fórmulas clásicas + mediana robusta) y
    el Tiempo de Concentración Antropizado (integrando impermeabilización + red vial OSM).
    """
    area_km2 = params["area_km2"]
    lc_km = params["lc_km"]
    lc_m = lc_km * 1000.0
    sc = params["pendiente_cauce_m_m"]
    relieve_m = params["relieve_m"]
    pend_pct = params["pendiente_media_pct"]

    tc_kirpich = 0.0195 * (lc_m ** 0.77) * (sc ** -0.385)
    tc_temez = 18.0 * ((lc_km / (sc ** 0.25)) ** 0.76)
    h_med = max(5.0, relieve_m * 0.48)
    tc_giandotti = 60.0 * (4.0 * math.sqrt(area_km2) + 1.5 * lc_km) / (0.8 * math.sqrt(h_med))
    lc_ft = lc_m * 3.28084
    s_in = max(0.15, cn_info["s_retencion_mm"] / 25.4)
    tc_scs = (1.0 / 0.6) * ((lc_ft ** 0.8) * ((s_in + 1.0) ** 0.7) / (1900.0 * (max(0.5, pend_pct) ** 0.5))) * 60.0

    vals_nat = [max(5.0, float(v)) for v in (tc_kirpich, tc_temez, tc_giandotti, tc_scs)]
    tc_natural_min = float(np.median(vals_nat))

    f_imp_efectivo = max(0.0, (params["pct_urbano"] / 100.0) * (1.0 - 0.55 * float(np.clip(pct_suds_urbano, 0.0, 100.0)) / 100.0))
    dens_vial = params["densidad_vial_km_km2"]
    pend_vial = params["pendiente_vial_pct"]

    red_imp = 0.48 * (f_imp_efectivo ** 0.75)
    red_vial = 0.16 * min(1.0, dens_vial / 12.0) * min(1.25, max(0.35, pend_vial / 9.0)) * (1.0 - 0.45 * float(np.clip(pct_suds_urbano, 0.0, 100.0)) / 100.0)
    k_urb = float(np.clip(1.0 - red_imp - red_vial, 0.32, 1.0))

    f_rest_retardo = 1.0 + 0.14 * (float(np.clip(pct_restauracion_bosque, 0.0, 100.0)) / 100.0) * (params["pct_mixto_agro"] / 100.0)

    tc_antrop_min = max(5.0, tc_natural_min * k_urb * f_rest_retardo)
    delta_tc_pct = ((tc_antrop_min - tc_natural_min) / max(1e-6, tc_natural_min)) * 100.0

    return {
        "tc_kirpich_min": round(tc_kirpich, 1),
        "tc_temez_min": round(tc_temez, 1),
        "tc_giandotti_min": round(tc_giandotti, 1),
        "tc_scs_lag_min": round(tc_scs, 1),
        "tc_natural_min": round(tc_natural_min, 1),
        "tc_antropizado_min": round(tc_antrop_min, 1),
        "factor_aceleracion_k_urb": round(k_urb, 3),
        "delta_tc_pct": round(delta_tc_pct, 1),
    }


# ==============================================================================
# 3. ENSAYO MULTI-MÉTODO DE CAUDALES MÁXIMOS (SCS + RACIONAL + GIUH FRACTAL)
#    + SENSIBILIDAD AMC I / II / III + CAJA DE DIAGNÓSTICO EJECUTIVO
# ==============================================================================
def _evaluar_tormenta_un_tr(
    params: Dict[str, Any],
    cn_info: Dict[str, Any],
    tc_info: Dict[str, Any],
    tr_anos: int,
    perfil_idf: str,
    factor_clima_pct: float,
    p24_tr10_custom_mm: Optional[float],
    usar_tc_antropizado: bool = True,
) -> Dict[str, Any]:
    """Evalúa un periodo de retorno Tr entregando SCS-CN, Racional, GIUH Fractal, Bulking y Q(t)."""
    area_km2 = params["area_km2"]
    tc_min = tc_info["tc_antropizado_min"] if usar_tc_antropizado else tc_info["tc_natural_min"]

    dur_min = max(15.0, tc_min * 1.15)
    dur_h = dur_min / 60.0
    tc_h = tc_min / 60.0

    intens_mm_h = calcular_intensidad_idf_mm_h(
        tr_anos=tr_anos,
        duracion_min=dur_min,
        perfil_idf=perfil_idf,
        factor_clima_pct=factor_clima_pct,
        p24_tr10_custom_mm=p24_tr10_custom_mm,
    )
    arf = 1.0 / (1.0 + 0.012 * math.sqrt(max(0.0, area_km2 - 10.0))) if area_km2 > 10.0 else 1.0
    p_bruta_mm = intens_mm_h * dur_h * arf

    s_mm = cn_info["s_retencion_mm"]
    ia_mm = cn_info["ia_abstraccion_mm"]
    if p_bruta_mm > ia_mm:
        pe_mm = ((p_bruta_mm - ia_mm) ** 2) / (p_bruta_mm - ia_mm + s_mm)
    else:
        pe_mm = p_bruta_mm * (params["pct_urbano"] / 100.0) * 0.65

    tp_h = max(0.08, 0.5 * dur_h + 0.6 * tc_h)
    qp_scs = (0.208 * area_km2 * pe_mm) / tp_h

    i_tc = calcular_intensidad_idf_mm_h(
        tr_anos=tr_anos,
        duracion_min=tc_min,
        perfil_idf=perfil_idf,
        factor_clima_pct=factor_clima_pct,
        p24_tr10_custom_mm=p24_tr10_custom_mm,
    )
    qp_racional = (cn_info["c_racional"] * i_tc * arf * area_km2) / 3.6

    v_m_s = float(np.clip((params["lc_km"] * 1000.0) / max(180.0, tc_min * 60.0), 0.35, 4.8))
    rl = 2.15
    l_omega_km = max(0.15, params["lc_km"] / (1.0 + 0.35 * max(0, params["orden_strahler"] - 1)))
    v_km_h = v_m_s * 3.6
    u_p_h = min(4.5, 1.31 * (rl ** 0.43) * (v_km_h / max(0.15, l_omega_km)) * 0.28)
    qp_giuh = (area_km2 * pe_mm / 3.6) * u_p_h

    if area_km2 <= 25.0:
        qp_ensamble = 0.45 * qp_scs + 0.35 * qp_racional + 0.20 * qp_giuh
    else:
        qp_ensamble = 0.65 * qp_scs + 0.35 * qp_giuh

    melton = params["numero_melton"]
    if melton >= 0.30:
        f_bulking = float(np.clip(1.20 + 1.15 * (melton - 0.30), 1.20, 1.60))
    elif melton >= 0.22:
        f_bulking = float(np.clip(1.05 + 1.8 * (melton - 0.22), 1.05, 1.20))
    else:
        f_bulking = 1.0
    qp_torrencial = qp_ensamble * f_bulking

    vol_esc_m3 = pe_mm * area_km2 * 1000.0
    q_esp = qp_ensamble / area_km2

    t_max_min = max(90.0, tp_h * 60.0 * 4.5)
    t_grid_min = np.linspace(0.0, t_max_min, 90)
    tp_min = tp_h * 60.0
    ratio = t_grid_min / max(1.0, tp_min)
    m_gamma = 3.77
    q_norm = np.where(ratio > 0, (ratio ** m_gamma) * np.exp(m_gamma * (1.0 - ratio)), 0.0)
    q_hydro = qp_ensamble * q_norm
    q_hydro_torr = qp_torrencial * q_norm

    return {
        "Tr_anos": int(tr_anos),
        "Duracion_critica_min": round(dur_min, 1),
        "Intensidad_mm_h": round(intens_mm_h, 1),
        "P_bruta_mm": round(p_bruta_mm, 1),
        "Pe_efectiva_mm": round(pe_mm, 1),
        "Q_SCS_m3s": round(qp_scs, 2),
        "Q_Racional_m3s": round(qp_racional, 2),
        "Q_GIUH_Fractal_m3s": round(qp_giuh, 2),
        "Q_Diseno_Liquido_m3s": round(qp_ensamble, 2),
        "Factor_Bulking": round(f_bulking, 2),
        "Q_Torrencial_Detritos_m3s": round(qp_torrencial, 2),
        "Caudal_Especifico_m3s_km2": round(q_esp, 2),
        "Volumen_Escorrentia_m3": round(vol_esc_m3, 0),
        "Tp_min": round(tp_min, 1),
        "t_min": t_grid_min.tolist(),
        "q_m3s": [round(float(v), 3) for v in q_hydro],
        "q_torr_m3s": [round(float(v), 3) for v in q_hydro_torr],
    }


def _calcular_sensibilidad_amc(
    params: Dict[str, Any],
    grupo_suelo: str,
    perfil_idf_eff: str,
    factor_clima_pct: float,
    p24_tr10_eff: Optional[float],
    pct_suds_urbano: float,
    pct_restauracion_bosque: float,
    tr_enfoque: int,
) -> Dict[str, Dict[str, Any]]:
    """
    Evalúa en paralelo AMC I (Seco), AMC II (Normal) y AMC III (Saturado) para el Tr de enfoque,
    permitiendo mostrar automáticamente el envolvente físico de sensibilidad hidrológica.
    """
    out: Dict[str, Dict[str, Any]] = {}
    tiene_interv = (float(pct_suds_urbano) > 0.0) or (float(pct_restauracion_bosque) > 0.0)
    for clave, amc_lbl in (
        ("AMC_I", "AMC I (Seco)"),
        ("AMC_II", "AMC II (Normal)"),
        ("AMC_III", "AMC III (Saturado / La Niña)"),
    ):
        cn_a = calcular_cn_compuesto(
            params["pct_bosque"], params["pct_urbano"], params["pct_mixto_agro"],
            params["pendiente_media_pct"], grupo_suelo=grupo_suelo, amc=amc_lbl,
            pct_suds_urbano=0.0, pct_restauracion_bosque=0.0,
        )
        tc_a = calcular_tiempos_concentracion(params, cn_a, 0.0, 0.0)
        ev_a = _evaluar_tormenta_un_tr(
            params, cn_a, tc_a, tr_enfoque, perfil_idf_eff, factor_clima_pct, p24_tr10_eff, True
        )
        if tiene_interv:
            cn_i = calcular_cn_compuesto(
                params["pct_bosque"], params["pct_urbano"], params["pct_mixto_agro"],
                params["pendiente_media_pct"], grupo_suelo=grupo_suelo, amc=amc_lbl,
                pct_suds_urbano=pct_suds_urbano, pct_restauracion_bosque=pct_restauracion_bosque,
            )
            tc_i = calcular_tiempos_concentracion(params, cn_i, pct_suds_urbano, pct_restauracion_bosque)
            ev_i = _evaluar_tormenta_un_tr(
                params, cn_i, tc_i, tr_enfoque, perfil_idf_eff, factor_clima_pct, p24_tr10_eff, True
            )
            red_pct = round(
                ((ev_a["Q_Diseno_Liquido_m3s"] - ev_i["Q_Diseno_Liquido_m3s"]) / max(1e-6, ev_a["Q_Diseno_Liquido_m3s"])) * 100.0,
                1,
            )
        else:
            ev_i = ev_a
            red_pct = 0.0

        out[clave] = {
            "amc_label": amc_lbl,
            "cn": cn_a["cn_efectivo"],
            "tc_antrop_min": tc_a["tc_antropizado_min"],
            "q_liquido_m3s": ev_a["Q_Diseno_Liquido_m3s"],
            "q_torr_m3s": ev_a["Q_Torrencial_Detritos_m3s"],
            "q_arcoiris_m3s": ev_i["Q_Diseno_Liquido_m3s"],
            "reduccion_arcoiris_pct": red_pct,
        }
    return out


def simular_escenarios_hidrologicos(
    res_hr: Dict[str, Any],
    perfil_idf: str = "Valle de Aburrá / Medellín (Andino Urbano)",
    grupo_suelo: str = "B (Franco-arcilloso andino)",
    amc: str = "AMC II (Normal)",
    factor_clima_pct: float = 0.0,
    p24_tr10_custom_mm: Optional[float] = None,
    pct_suds_urbano: float = 0.0,
    pct_restauracion_bosque: float = 0.0,
    tr_enfoque: int = 25,
    estacion_ideam: Optional[Dict[str, Any]] = None,
    clima_etiqueta: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Ejecuta la simulación completa de Fase 6D sobre un territorio analizado (`res_hr`):
      - Calibración IDF por perfil regional o por Estación IDEAM más cercana.
      - Escenario Base Actual (red antropizada) vs. Referencia Natural vs. Con Arcoíris.
      - Envolvente de sensibilidad AMC I (Seco) / AMC II (Normal) / AMC III (Saturado).
    """
    params = extraer_parametros_fisicos_cuenca(res_hr)

    # Resolver perfil IDF y P24h efectivo si se usa Estación IDEAM
    perfil_idf_eff = perfil_idf
    p24_eff = p24_tr10_custom_mm
    est_usada = estacion_ideam
    if perfil_idf == OPCION_IDF_IDEAM_AUTO:
        if est_usada is None:
            cands = buscar_estaciones_ideam_cercanas(params["lat_centroide"], params["lon_centroide"], top_k=1)
            est_usada = cands[0] if cands else None
        if est_usada is not None:
            perfil_idf_eff = est_usada.get("perfil_base") or "Valle de Aburrá / Medellín (Andino Urbano)"
            p24_eff = float(est_usada["p24_tr10_mm"])

    cn_actual = calcular_cn_compuesto(
        params["pct_bosque"], params["pct_urbano"], params["pct_mixto_agro"],
        params["pendiente_media_pct"], grupo_suelo=grupo_suelo, amc=amc,
        pct_suds_urbano=0.0, pct_restauracion_bosque=0.0,
    )
    tc_actual = calcular_tiempos_concentracion(params, cn_actual, 0.0, 0.0)

    tiene_interv = (float(pct_suds_urbano) > 0.0) or (float(pct_restauracion_bosque) > 0.0)
    cn_interv = calcular_cn_compuesto(
        params["pct_bosque"], params["pct_urbano"], params["pct_mixto_agro"],
        params["pendiente_media_pct"], grupo_suelo=grupo_suelo, amc=amc,
        pct_suds_urbano=pct_suds_urbano, pct_restauracion_bosque=pct_restauracion_bosque,
    )
    tc_interv = calcular_tiempos_concentracion(params, cn_interv, pct_suds_urbano, pct_restauracion_bosque)

    filas_actual: List[Dict[str, Any]] = []
    filas_interv: List[Dict[str, Any]] = []
    hidros_actual: Dict[int, Dict[str, Any]] = {}
    hidros_interv: Dict[int, Dict[str, Any]] = {}
    hidro_natural_enfoque: Optional[Dict[str, Any]] = None

    for tr in PERIODOS_RETORNO_DEF:
        ev_a = _evaluar_tormenta_un_tr(
            params, cn_actual, tc_actual, tr, perfil_idf_eff, factor_clima_pct, p24_eff,
            usar_tc_antropizado=True,
        )
        hidros_actual[tr] = ev_a
        filas_actual.append({k: v for k, v in ev_a.items() if k not in ("t_min", "q_m3s", "q_torr_m3s")})

        ev_i = _evaluar_tormenta_un_tr(
            params, cn_interv, tc_interv, tr, perfil_idf_eff, factor_clima_pct, p24_eff,
            usar_tc_antropizado=True,
        )
        hidros_interv[tr] = ev_i
        filas_interv.append({k: v for k, v in ev_i.items() if k not in ("t_min", "q_m3s", "q_torr_m3s")})

        if tr == int(tr_enfoque):
            hidro_natural_enfoque = _evaluar_tormenta_un_tr(
                params, cn_actual, tc_actual, tr, perfil_idf_eff, factor_clima_pct, p24_eff,
                usar_tc_antropizado=False,
            )

    df_actual = pd.DataFrame(filas_actual)
    df_interv = pd.DataFrame(filas_interv)

    tr_key = int(tr_enfoque) if int(tr_enfoque) in hidros_actual else 25
    ev_enf_a = hidros_actual[tr_key]
    ev_enf_i = hidros_interv[tr_key]

    red_q_pct = (
        ((ev_enf_a["Q_Diseno_Liquido_m3s"] - ev_enf_i["Q_Diseno_Liquido_m3s"]) / max(1e-6, ev_enf_a["Q_Diseno_Liquido_m3s"])) * 100.0
        if tiene_interv
        else 0.0
    )
    vol_ret_m3 = max(0.0, ev_enf_a["Volumen_Escorrentia_m3"] - ev_enf_i["Volumen_Escorrentia_m3"]) if tiene_interv else 0.0
    gan_tc_min = max(0.0, tc_interv["tc_antropizado_min"] - tc_actual["tc_antropizado_min"]) if tiene_interv else 0.0

    # Sensibilidad automática AMC I / II / III
    sens_amc = _calcular_sensibilidad_amc(
        params=params,
        grupo_suelo=grupo_suelo,
        perfil_idf_eff=perfil_idf_eff,
        factor_clima_pct=float(factor_clima_pct),
        p24_tr10_eff=p24_eff,
        pct_suds_urbano=float(pct_suds_urbano),
        pct_restauracion_bosque=float(pct_restauracion_bosque),
        tr_enfoque=tr_key,
    )

    return {
        "params": params,
        "estacion_ideam": est_usada,
        "config": {
            "perfil_idf": perfil_idf,
            "perfil_idf_efectivo": perfil_idf_eff,
            "grupo_suelo": grupo_suelo,
            "amc": amc,
            "factor_clima_pct": float(factor_clima_pct),
            "clima_etiqueta": clima_etiqueta or (f"Ajuste climático ({factor_clima_pct:+.0f}%)" if factor_clima_pct else "Histórico Base (0%)"),
            "p24_tr10_custom_mm": p24_eff,
            "pct_suds_urbano": float(pct_suds_urbano),
            "pct_restauracion_bosque": float(pct_restauracion_bosque),
            "tr_enfoque": tr_key,
            "tiene_intervencion": tiene_interv,
        },
        "cn_actual": cn_actual,
        "cn_interv": cn_interv,
        "tc_actual": tc_actual,
        "tc_interv": tc_interv,
        "sensibilidad_amc": sens_amc,
        "df_escenarios_actual": df_actual,
        "df_escenarios_interv": df_interv,
        "hidros_actual": hidros_actual,
        "hidros_interv": hidros_interv,
        "hidro_natural_enfoque": hidro_natural_enfoque,
        "resumen_enfoque": {
            "tr_anos": tr_key,
            "q_actual_m3s": ev_enf_a["Q_Diseno_Liquido_m3s"],
            "q_torr_actual_m3s": ev_enf_a["Q_Torrencial_Detritos_m3s"],
            "factor_bulking": ev_enf_a["Factor_Bulking"],
            "q_interv_m3s": ev_enf_i["Q_Diseno_Liquido_m3s"],
            "reduccion_q_pct": round(red_q_pct, 1),
            "volumen_retenido_m3": round(vol_ret_m3, 0),
            "ganancia_tc_min": round(gan_tc_min, 1),
        },
    }


def construir_caja_diagnostico_runoff_html(sim: Dict[str, Any]) -> str:
    """
    Construye la caja de síntesis ejecutiva de Sensibilidad Hidrológica (Fase 6D):
    compara AMC II (Normal) vs. AMC I (Seco) y AMC III (Saturado), cuantifica la
    aceleración urbana de Tc, el rango de amortiguación del escenario Arcoíris en toda
    la curva Tr = 2–100 años, la calibración IDEAM y el Bulking Factor si Melton >= 0.22.
    """
    p = sim["params"]
    cfg = sim["config"]
    tc_a = sim["tc_actual"]
    res_e = sim["resumen_enfoque"]
    s_amc = sim.get("sensibilidad_amc") or {}
    est = sim.get("estacion_ideam")

    nom = html.escape(str(p["nombre_territorio"]))
    clim_txt = html.escape(str(cfg.get("clima_etiqueta") or f"{cfg['factor_clima_pct']:+.0f}%"))
    tr_n = res_e["tr_anos"]

    s1 = s_amc.get("AMC_I") or {}
    s2 = s_amc.get("AMC_II") or {}
    s3 = s_amc.get("AMC_III") or {}

    linea_sens = ""
    if s1 and s2 and s3:
        reds = [v for v in (s1.get("reduccion_arcoiris_pct", 0.0), s2.get("reduccion_arcoiris_pct", 0.0), s3.get("reduccion_arcoiris_pct", 0.0)) if v > 0]
        if reds:
            r_min, r_max = min(reds), max(reds)
            txt_arc = (
                f"mientras el escenario Arcoíris (<b>{cfg['pct_suds_urbano']:.0f}% SUDS + {cfg['pct_restauracion_bosque']:.0f}% SbN</b>) "
                f"amortigua entre <b>-{r_min:.1f}%</b> y <b>-{r_max:.1f}%</b> de Q<sub>max</sub> "
                f"(reteniendo <b>{res_e['volumen_retenido_m3']:,.0f} m³</b> en el estado actual) con una separación nítida en el hidrograma Q(t) y en toda la curva Tr = 2–100 años"
            )
        else:
            txt_arc = "activa los sliders de <b>SUDS (%)</b> o <b>Restauración SbN (%)</b> para cuantificar el margen de atenuación del Portafolio Arcoíris"

        linea_sens = (
            f"Bajo escenario <b>{clim_txt}</b> y <b>Tr = {tr_n} años</b>, el paso de <b>AMC II (Normal)</b> a <b>AMC I (Seco)</b> "
            f"reduce la Curva Número de <b>{s2['cn']:.1f}</b> a <b>{s1['cn']:.1f}</b>, desplaza T<sub>c</sub> antropizado de "
            f"<b>{s2['tc_antrop_min']:.1f} min</b> a <b>{s1['tc_antrop_min']:.1f} min</b> y ajusta el caudal pico líquido de "
            f"<b>{s2['q_liquido_m3s']:,.1f} m³/s</b> a <b>{s1['q_liquido_m3s']:,.1f} m³/s</b>; en condición saturada "
            f"<b>AMC III (La Niña)</b>, CN sube a <b>{s3['cn']:.1f}</b> y el pico escala hasta <b>{s3['q_liquido_m3s']:,.1f} m³/s</b> "
            f"(T<sub>c</sub> = <b>{s3['tc_antrop_min']:.1f} min</b>), {txt_arc}."
        )

    linea_urb = (
        f"La red antropizada (<b>{p['pct_urbano']:.1f}%</b> impermeable · densidad vial <b>{p['densidad_vial_km_km2']:.1f} km/km²</b>) "
        f"acorta el tiempo de concentración en <b>{abs(tc_a['delta_tc_pct']):.1f}%</b> "
        f"(de <b>{tc_a['tc_natural_min']:.1f} min</b> natural a <b>{tc_a['tc_antropizado_min']:.1f} min</b> real)."
    )

    linea_bulk = ""
    if float(res_e.get("factor_bulking") or 1.0) > 1.01:
        linea_bulk = (
            f"<li><b>🪨 Alerta de flujo hiperconcentrado / detritos (Bulking ×{res_e['factor_bulking']:.2f}):</b> "
            f"con Número de Melton <b>M = {p['numero_melton']:.3f}</b>, la carga sólida eleva el caudal líquido de "
            f"<b>{res_e['q_actual_m3s']:,.1f} m³/s</b> a un caudal torrencial de diseño de <b>{res_e['q_torr_actual_m3s']:,.1f} m³/s</b>.</li>"
        )

    linea_ideam = ""
    if est and cfg["perfil_idf"] == OPCION_IDF_ESTACION_AUTO:
        ent_lbl = html.escape(str(est.get("entidad") or "Red Regional"))
        mun_t = f" ({html.escape(est['municipio'])})" if est.get("municipio") else ""
        linea_ideam = (
            f"<li><b>📡 Calibración IDF con estación real ({ent_lbl}):</b> vinculada a <b>[{ent_lbl}] {html.escape(est['nombre'])}{mun_t}</b> "
            f"[Cód. {html.escape(str(est['codigo']))}] a <b>{est['distancia_km']:.1f} km</b> del centroide "
            f"(P<sub>anual</sub> = {est['p_anual_mm']:,.0f} mm · P<sub>24h,Tr10</sub> = <b>{est['p24_tr10_mm']:.1f} mm</b> · {html.escape(est.get('fuente', 'Red Regional'))}).</li>"
        )

    nota_ensamble = (
        "Ensamble SCS–CN (65%) + GIUH Fractal (35%) por área > 25 km²."
        if p["area_km2"] > 25.0
        else "Ensamble SCS–CN (45%) + Racional Modificado (35%) + GIUH Fractal (20%) para microcuenca ≤ 25 km²."
    )

    return (
        f'<div style="border:1px solid #cbd5e1;border-left:5px solid #0284c7;border-radius:10px;'
        f'padding:11px 15px;background:#f8fafc;margin:8px 0 14px 0;">'
        f'<div style="font-weight:700;font-size:0.90rem;color:#0f172a;margin-bottom:5px;">'
        f'🧠 Caja de Diagnóstico y Sensibilidad Hidrológica (Fase 6D) — {nom}</div>'
        f'<ul style="margin:0;padding-left:18px;font-size:0.82rem;color:#334155;line-height:1.54;">'
        f'<li><b>Sensibilidad AMC I / II / III y efecto Arcoíris:</b> {linea_sens}</li>'
        f'<li><b>Efecto de la red antropizada (calles + impermeabilización):</b> {linea_urb} '
        f'<span style="color:#64748b;">({nota_ensamble})</span></li>'
        f'{linea_bulk}{linea_ideam}'
        f'</ul></div>'
    )


def exportar_runoff_excel_bytes(sim: Dict[str, Any]) -> bytes:
    """Exporta caudales máximos Tr=2..100 años, sensibilidad AMC I/II/III y parámetros a Excel (.xlsx)."""
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill

    wb = openpyxl.Workbook()
    fill_hdr = PatternFill(start_color="0F766E", end_color="0F766E", fill_type="solid")
    font_hdr = Font(color="FFFFFF", bold=True, size=10)

    ws1 = wb.active
    ws1.title = "Caudales_Actual_Tr"
    df_a = sim["df_escenarios_actual"]
    ws1.append(list(df_a.columns))
    for i in range(1, len(df_a.columns) + 1):
        c = ws1.cell(row=1, column=i)
        c.fill, c.font = fill_hdr, font_hdr
        c.alignment = Alignment(horizontal="center", wrap_text=True)
    for _, r in df_a.iterrows():
        ws1.append(r.tolist())
    ws1.freeze_panes = "B2"

    if sim["config"]["tiene_intervencion"]:
        ws2 = wb.create_sheet("Caudales_Con_Arcoiris")
        df_i = sim["df_escenarios_interv"]
        ws2.append(list(df_i.columns))
        for i in range(1, len(df_i.columns) + 1):
            c = ws2.cell(row=1, column=i)
            c.fill, c.font = fill_hdr, font_hdr
            c.alignment = Alignment(horizontal="center", wrap_text=True)
        for _, r in df_i.iterrows():
            ws2.append(r.tolist())
        ws2.freeze_panes = "B2"

    ws_amc = wb.create_sheet("Sensibilidad_AMC")
    ws_amc.append(["Condición AMC", "CN Efectivo", "Tc Antropizado (min)", "Q_max Líquido (m³/s)", "Q_max Torrencial (m³/s)", "Q_max Con Arcoíris (m³/s)", "Atenuación Arcoíris (%)"])
    for i in range(1, 8):
        ws_amc.cell(row=1, column=i).fill = fill_hdr
        ws_amc.cell(row=1, column=i).font = font_hdr
    for k_amc in ("AMC_I", "AMC_II", "AMC_III"):
        d = (sim.get("sensibilidad_amc") or {}).get(k_amc)
        if d:
            ws_amc.append([d["amc_label"], d["cn"], d["tc_antrop_min"], d["q_liquido_m3s"], d["q_torr_m3s"], d["q_arcoiris_m3s"], d["reduccion_arcoiris_pct"]])

    ws3 = wb.create_sheet("Parametros_Tc_CN")
    ws3.append(["Parámetro", "Valor"])
    for i in (1, 2):
        ws3.cell(row=1, column=i).fill = fill_hdr
        ws3.cell(row=1, column=i).font = font_hdr
    p = sim["params"]
    tc = sim["tc_actual"]
    cn = sim["cn_actual"]
    est = sim.get("estacion_ideam")
    rows_meta = [
        ("Territorio", p["nombre_territorio"]),
        ("Área DEM (km²)", p["area_km2"]),
        ("Longitud cauce principal Lc (km)", p["lc_km"]),
        ("Pendiente cauce Sc (m/m)", p["pendiente_cauce_m_m"]),
        ("Bosque natural (%)", p["pct_bosque"]),
        ("Urbano impermeable (%)", p["pct_urbano"]),
        ("Densidad vial OSM (km/km²)", p["densidad_vial_km_km2"]),
        ("CN efectivo actual", cn["cn_efectivo"]),
        ("Coeficiente Racional C", cn["c_racional"]),
        ("Tc Natural Mediano (min)", tc["tc_natural_min"]),
        ("Tc Antropizado Real (min)", tc["tc_antropizado_min"]),
        ("Acortamiento urbano ΔTc (%)", tc["delta_tc_pct"]),
        ("Perfil IDF", sim["config"]["perfil_idf"]),
        ("Escenario climático (%)", sim["config"]["factor_clima_pct"]),
    ]
    if est:
        ent_xl = est.get("entidad") or "Red Regional"
        rows_meta.append(("Estación meteorológica vinculada", f"[{ent_xl}] {est['nombre']} ({est['codigo']}) · {est['distancia_km']} km · P24h={est['p24_tr10_mm']} mm"))
    for k, v in rows_meta:
        ws3.append([k, v])
    ws3.column_dimensions["A"].width = 36
    ws3.column_dimensions["B"].width = 42

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ==============================================================================
# 4. INTERFAZ STREAMLIT INTEGRADA (FASE 6D — LAZY IMPORT PARA CERO ACOPLAMIENTO)
# ==============================================================================
def render_simulador_caudales_ui(res_hr: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """
    Renderiza el Simulador Hidrológico Antropizado (Fase 6D) con calibración directa a
    la estación IDEAM más cercana y caja de sensibilidad hidrológica AMC I/II/III.
    """
    import plotly.graph_objects as go
    import streamlit as st

    nom_t = str(res_hr.get("nombre_territorio") or "Territorio")
    slug = "".join(ch if ch.isalnum() else "_" for ch in nom_t).strip("_")[:28] or "Cuenca"
    p_pre = extraer_parametros_fisicos_cuenca(res_hr)

    st.markdown("#### 🌧️ Modelación Hidrológica en Red Antropizada: Caudales Máximos ($Q_{\\max}$) y Tiempos de Concentración ($T_c$)")
    st.caption(
        "Combina la **red natural D8** (Horton–Strahler, $L_c$, $R_b$), la **red vial OSM** (aceleración por calles y pendientes), "
        "las **coberturas `Cob2026`** (Curva Número $CN$) y la **estación más cercana de tu base regional** (IDEAM, SIATA, EPM, ISAGEN, PIRAGUA) para estimar $T_c$ natural vs. antropizado, "
        "caudales pico $Q_{\\max}$ ($T_r = 2\\text{–}100$ años), sensibilidad AMC I/II/III e hidrogramas $Q(t)$."
    )

    c1, c2, c3, c4 = st.columns([1.55, 1.05, 0.95, 0.90])
    perfil_idf = c1.selectbox(
        "Perfil de curvas IDF regionales:",
        options=list(PERFILES_IDF_ANTIOQUIA.keys()),
        index=0,
        key=f"fhr6d_idf_{slug}",
        help="Elige 'Estación IDEAM más cercana' para calibrar automáticamente con la base regional SIHCLI, un perfil regional de Antioquia o Personalizado por P₂₄h.",
    )
    grupo_suelo = c2.selectbox(
        "Grupo hidrológico de suelo (NRCS):",
        options=[
            "A (Arenoso / muy permeable)",
            "B (Franco-arcilloso andino)",
            "C (Arcilloso / baja infiltración)",
            "D (Muy arcilloso / saturable)",
        ],
        index=1,
        key=f"fhr6d_suelo_{slug}",
        help="Controla el Número de Curva (CN) base: Grupo B representa suelos volcánicos/andinos de Antioquia; Grupo C/D suelos más compactados o húmedos.",
    )
    amc = c3.selectbox(
        "Humedad antecedente (AMC):",
        options=["AMC I (Seco)", "AMC II (Normal)", "AMC III (Saturado / La Niña)"],
        index=1,
        key=f"fhr6d_amc_{slug}",
        help="Condición previa del suelo antes del aguacero. La caja diagnóstica evalúa simultáneamente AMC I, II y III para mostrar la sensibilidad completa.",
    )
    tr_enf = c4.selectbox(
        "Periodo de retorno ($T_r$):",
        options=PERIODOS_RETORNO_DEF,
        index=3,
        format_func=lambda x: f"Tr = {x} años",
        key=f"fhr6d_tr_{slug}",
        help="Periodo de retorno principal para graficar el hidrograma comparativo Q(t), la sensibilidad AMC y los volúmenes retenidos.",
    )

    # Si está activo el modo Estación más cercana, resolver Top 10 estaciones multi-red cacheadas en sesión
    est_sel: Optional[Dict[str, Any]] = None
    if perfil_idf == OPCION_IDF_ESTACION_AUTO:
        ck_est = f"fhr6d_red_cands_{p_pre['lat_centroide']}_{p_pre['lon_centroide']}"
        if ck_est not in st.session_state:
            st.session_state[ck_est] = buscar_estaciones_red_cercanas(
                p_pre["lat_centroide"], p_pre["lon_centroide"], top_k=10, permitir_supabase=True
            )
        cands_all = st.session_state.get(ck_est) or []
        if cands_all:
            redes_disp = sorted({str(e.get("entidad") or "Red Regional") for e in cands_all})
            if len(redes_disp) > 1:
                ic0, ic1, ic2 = st.columns([0.85, 1.55, 1.80], vertical_alignment="center")
                red_f = ic0.selectbox(
                    "Red / Entidad:",
                    options=["(Todas las redes)"] + redes_disp,
                    key=f"fhr6d_red_filt_{slug}",
                    help="Filtra las estaciones cercanas por entidad operadora (IDEAM, SIATA, EPM, ISAGEN, PIRAGUA, etc.) o déjalo en Todas para elegir la más cercana.",
                )
                cands_est = [e for e in cands_all if str(e.get("entidad") or "Red Regional") == red_f] if red_f != "(Todas las redes)" else cands_all
            else:
                ic1, ic2 = st.columns([1.6, 2.0], vertical_alignment="center")
                cands_est = cands_all

            opc_est = [
                f"[{e.get('entidad') or 'Red'}] {e['nombre']} ({e['codigo']}) · {e['distancia_km']:.1f} km"
                + (f" · {e['municipio']}" if e.get("municipio") else "")
                + f" · P₂₄h={e['p24_tr10_mm']:.1f} mm"
                for e in cands_est
            ]
            idx_e = ic1.selectbox(
                f"📡 Estación de referencia (Top {len(cands_est)} más cercanas en la BD):",
                options=list(range(len(cands_est))),
                format_func=lambda i: opc_est[i],
                key=f"fhr6d_est_pick_{slug}_{len(cands_est)}",
                help="Selecciona la estación más cercana (de IDEAM, SIATA, EPM, ISAGEN, PIRAGUA u otra red en tu BD) o elige una alternativa cercana en la misma franja altitudinal.",
            )
            est_sel = cands_est[idx_e]
            ent_u = est_sel.get("entidad") or "Red Regional"
            elev_t = f" · {est_sel['elev_m']:.0f} m s.n.m." if est_sel.get("elev_m") is not None else ""
            ic2.info(
                f"📡 **Estación activa [{ent_u}]:** **{est_sel['nombre']}** (`{est_sel['codigo']}`, {est_sel['distancia_km']:.1f} km{elev_t}) · "
                f"$P_{{\\text{{anual}}}} = {est_sel['p_anual_mm']:,.0f}\\text{{ mm}}$ · $P_{{24\\text{{h}}, T_r=10}} = {est_sel['p24_tr10_mm']:.1f}\\text{{ mm}}$ "
                f"({est_sel.get('fuente', ent_u)})."
            )

    s1, s2, s3, s4 = st.columns([1.2, 1.0, 1.0, 1.0])
    clima_lbl = s1.selectbox(
        "Escenario climático / ENSO:",
        options=list(ESCENARIOS_CLIMA.keys()) + ["Ajuste manual (%)"],
        index=0,
        key=f"fhr6d_clima_{slug}",
        help="Aplica un factor de intensificación a las curvas IDF por fenómenos La Niña o proyecciones de cambio climático.",
    )
    if clima_lbl == "Ajuste manual (%)":
        f_clima = s2.slider(
            "Intensificación lluvia (%):",
            min_value=-15,
            max_value=50,
            value=15,
            step=5,
            key=f"fhr6d_fclim_{slug}",
            help="Incremento porcentual aplicado sobre la intensidad IDF base.",
        )
        clima_etq_eff = f"Ajuste manual ({f_clima:+d}%)"
        p24_val = 105.0 if perfil_idf.startswith("Personalizado") else None
    else:
        f_clima = ESCENARIOS_CLIMA[clima_lbl]
        clima_etq_eff = clima_lbl
        if perfil_idf.startswith("Personalizado"):
            p24_val = s2.number_input(
                "Lluvia diaria P₂₄h Tr=10 (mm):",
                min_value=30.0,
                max_value=350.0,
                value=105.0,
                step=5.0,
                key=f"fhr6d_p24_{slug}",
                help="Precipitación máxima en 24 horas para Tr = 10 años (desde estación IDEAM / SIATA más cercana).",
            )
        else:
            p24_val = None
            s2.caption(f"ℹ️ {PERFILES_IDF_ANTIOQUIA[perfil_idf]['descripcion']}")

    pct_suds = s3.slider(
        "🔵 Escenario SUDS en área urbana (%):",
        min_value=0,
        max_value=80,
        value=25,
        step=5,
        key=f"fhr6d_suds_{slug}",
        help="Simula reconvertir este porcentaje de la huella urbana con infraestructura Azul/SUDS (jardines de lluvia, pavimentos permeables, parques inundables).",
    )
    pct_rest = s4.slider(
        "🟢 Restauración SbN en área agro/pasto (%):",
        min_value=0,
        max_value=80,
        value=20,
        step=5,
        key=f"fhr6d_rest_{slug}",
        help="Simula restaurar este porcentaje de áreas no boscosas con corredores ribereños, bosque protector y sistemas silvopastoriles (Ley del Árbol).",
    )

    sim = simular_escenarios_hidrologicos(
        res_hr=res_hr,
        perfil_idf=perfil_idf,
        grupo_suelo=grupo_suelo,
        amc=amc,
        factor_clima_pct=float(f_clima),
        p24_tr10_custom_mm=p24_val,
        pct_suds_urbano=float(pct_suds),
        pct_restauracion_bosque=float(pct_rest),
        tr_enfoque=int(tr_enf),
        estacion_ideam=est_sel,
        clima_etiqueta=clima_etq_eff,
    )

    p = sim["params"]
    tc_a = sim["tc_actual"]
    cn_a = sim["cn_actual"]
    res_e = sim["resumen_enfoque"]

    # KPIs principales
    k1, k2, k3, k4, k5, k6 = st.columns(6)
    k1.metric(
        "⏱️ Tc Natural (Mediana)",
        f"{tc_a['tc_natural_min']:.1f} min",
        f"Lc={p['lc_km']:.2f} km",
        help=f"Mediana de 4 fórmulas: Kirpich ({tc_a['tc_kirpich_min']} min), Témez ({tc_a['tc_temez_min']} min), Giandotti ({tc_a['tc_giandotti_min']} min) y SCS Lag ({tc_a['tc_scs_lag_min']} min).",
    )
    k2.metric(
        "🏙️ Tc Antropizado Real",
        f"{tc_a['tc_antropizado_min']:.1f} min",
        f"{tc_a['delta_tc_pct']:+.1f}% vs natural",
        delta_color="inverse",
        help="Tiempo de concentración efectivo incorporando la aceleración por impermeabilización urbana y conectividad/pendiente de la red vial OSM.",
    )
    k3.metric(
        "🧱 Curva Número (CN)",
        f"{cn_a['cn_efectivo']:.1f}",
        f"C={cn_a['c_racional']:.2f} · S={cn_a['s_retencion_mm']:.0f} mm",
        help="Número de Curva NRCS compuesto según Cob2026, ajustado por pendiente (Huang) y condición de humedad antecedente (AMC).",
    )
    k4.metric(
        f"🌊 Q_max Líquido (Tr={res_e['tr_anos']})",
        f"{res_e['q_actual_m3s']:,.1f} m³/s",
        f"{sim['hidros_actual'][res_e['tr_anos']]['Caudal_Especifico_m3s_km2']:.2f} m³/s·km²",
        help="Caudal máximo líquido de diseño (ensamble SCS-CN + Racional + GIUH Fractal) bajo la condición antropizada actual.",
    )
    k5.metric(
        f"🪨 Q_max Torrencial (Tr={res_e['tr_anos']})",
        f"{res_e['q_torr_actual_m3s']:,.1f} m³/s",
        f"Bulking ×{sim['hidros_actual'][res_e['tr_anos']]['Factor_Bulking']:.2f}",
        help="Caudal pico abultado por carga sólida/detritos cuando el Número de Melton supera 0.22–0.30.",
    )
    k6.metric(
        "🌈 Atenuación Arcoíris",
        f"-{res_e['reduccion_q_pct']:.1f}% Q_max",
        f"+{res_e['ganancia_tc_min']:.1f} min Tc · {res_e['volumen_retenido_m3']:,.0f} m³",
        help="Reducción estimada del caudal pico, ganancia en tiempo de concentración y volumen de escorrentía retenido aplicando el escenario SUDS + SbN configurado.",
    )

    # Caja de Diagnóstico y Sensibilidad Hidrológica AMC I/II/III ("cereza del pastel" Fase 6D)
    st.markdown(construir_caja_diagnostico_runoff_html(sim), unsafe_allow_html=True)

    # Gráficos lado a lado: 1) Hidrograma Q(t) comparativo | 2) Curva Q_max vs Tr
    g1, g2 = st.columns(2)
    with g1:
        ha = sim["hidros_actual"][res_e["tr_anos"]]
        hi = sim["hidros_interv"][res_e["tr_anos"]]
        hn = sim["hidro_natural_enfoque"]

        fig_h = go.Figure()
        if ha["Factor_Bulking"] > 1.01:
            fig_h.add_trace(go.Scatter(
                x=ha["t_min"], y=ha["q_torr_m3s"], name=f"Torrencial/Detritos Actual (×{ha['Factor_Bulking']:.2f})",
                line=dict(color="#dc2626", width=2.2, dash="dot"),
            ))
        fig_h.add_trace(go.Scatter(
            x=ha["t_min"], y=ha["q_m3s"], name="Actual Antropizado (Líquido)",
            line=dict(color="#ea580c", width=3.0), fill="tozeroy", fillcolor="rgba(234,88,12,0.12)",
        ))
        if sim["config"]["tiene_intervencion"]:
            fig_h.add_trace(go.Scatter(
                x=hi["t_min"], y=hi["q_m3s"], name=f"Con Arcoíris ({pct_suds}% SUDS + {pct_rest}% SbN)",
                line=dict(color="#0f766e", width=2.8), fill="tozeroy", fillcolor="rgba(15,118,110,0.14)",
            ))
        if hn is not None:
            fig_h.add_trace(go.Scatter(
                x=hn["t_min"], y=hn["q_m3s"], name="Referencia sin aceleración vial",
                line=dict(color="#64748b", width=1.8, dash="dash"),
            ))
        fig_h.update_layout(
            title=f"Hidrograma Sintético Q(t) — Tr = {res_e['tr_anos']} años (P = {ha['P_bruta_mm']} mm · Pe = {ha['Pe_efectiva_mm']} mm)",
            xaxis_title="Tiempo desde inicio de tormenta (min)",
            yaxis_title="Caudal Q (m³/s)",
            height=360,
            legend=dict(orientation="h", yanchor="bottom", y=-0.32, xanchor="center", x=0.5),
            margin=dict(l=15, r=15, t=42, b=55),
        )
        st.plotly_chart(fig_h, width="stretch")

    with g2:
        df_a = sim["df_escenarios_actual"]
        df_i = sim["df_escenarios_interv"]
        fig_tr = go.Figure()
        fig_tr.add_trace(go.Bar(
            x=[f"Tr {t}" for t in df_a["Tr_anos"]],
            y=df_a["Q_Diseno_Liquido_m3s"],
            name="Q_max Actual Antropizado",
            marker_color="#ea580c",
            text=[f"{v:,.1f}" for v in df_a["Q_Diseno_Liquido_m3s"]],
            textposition="outside",
        ))
        if sim["config"]["tiene_intervencion"]:
            fig_tr.add_trace(go.Bar(
                x=[f"Tr {t}" for t in df_i["Tr_anos"]],
                y=df_i["Q_Diseno_Liquido_m3s"],
                name="Q_max Con Portafolio Arcoíris",
                marker_color="#0f766e",
                text=[f"{v:,.1f}" for v in df_i["Q_Diseno_Liquido_m3s"]],
                textposition="outside",
            ))
        if float(df_a["Factor_Bulking"].max()) > 1.01:
            fig_tr.add_trace(go.Scatter(
                x=[f"Tr {t}" for t in df_a["Tr_anos"]],
                y=df_a["Q_Torrencial_Detritos_m3s"],
                name="Q_max Torrencial (Detritos)",
                mode="lines+markers",
                line=dict(color="#b91c1c", width=2.2, dash="dot"),
            ))
        fig_tr.update_layout(
            title="Caudales Máximos por Periodo de Retorno (Tr = 2 a 100 años)",
            xaxis_title="Periodo de Retorno",
            yaxis_title="Caudal Pico Q_max (m³/s)",
            barmode="group",
            height=360,
            legend=dict(orientation="h", yanchor="bottom", y=-0.30, xanchor="center", x=0.5),
            margin=dict(l=15, r=15, t=42, b=55),
        )
        st.plotly_chart(fig_tr, width="stretch")

    with st.expander("📋 Ver tabla completa de escenarios (SCS-CN · Racional · GIUH Fractal · Sensibilidad AMC) y exportar Excel", expanded=False):
        st.dataframe(sim["df_escenarios_actual"], width="stretch", hide_index=True)
        e1, e2 = st.columns(2)
        e1.download_button(
            "📊 Descargar Modelación Q_max, Tc y AMC (.xlsx)",
            data=exportar_runoff_excel_bytes(sim),
            file_name=f"Modelacion_Qmax_Tc_{slug}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            type="primary",
            key=f"fhr6d_dl_xlsx_{slug}",
            width="stretch",
            help="Exporta a Excel los escenarios Tr=2..100 años (actual y con Arcoíris), la sensibilidad AMC I/II/III y la estación IDEAM vinculada.",
        )
        e2.download_button(
            "📄 Descargar Tabla Escenarios (.csv)",
            data=sim["df_escenarios_actual"].to_csv(index=False).encode("utf-8"),
            file_name=f"Modelacion_Qmax_Tc_{slug}.csv",
            mime="text/csv",
            key=f"fhr6d_dl_csv_{slug}",
            width="stretch",
            help="Exporta la tabla de caudales máximos y volúmenes de escorrentía en formato CSV UTF-8.",
        )

    return sim


if __name__ == "__main__":
    print("Ejecutando autodiagnóstico de fractal_hydro_runoff.py (Fase 6D v2 — IDEAM + AMC + Bulking)...")
    res_honda = {
        "nombre_territorio": "Q. La Honda (2308-01-04-24)",
        "bbox_wgs84": (-75.46, 6.25, -75.41, 6.31),
        "ancho_km": 4.8,
        "alto_km": 7.6,
        "pct_bosque": 41.1,
        "pct_urbano": 4.9,
        "fractal": {"dimension_fractal_2d": 1.224, "orden_strahler_max": 4, "relacion_bifurcacion_rb": 4.30, "sinuosidad_media": 1.18},
        "torrencialidad": {"indice_torrencialidad_tmf": 52.1, "numero_melton": 0.129},
        "hidro": {"stats_dem": {
            "area_km2": 23.86, "relieve_m": 625.0, "pendiente_media_pct": 42.7, "pendiente_p90_pct": 62.2,
            "pct_area_inundacion_twi": 6.8, "pct_area_torrencial_spi": 1.5,
            "orden_strahler_d8": 4, "rb_horton_d8": 4.30, "longitud_red_d8_km": 61.0,
        }},
        "calles": {"stats_calles": {"n_tramos": 42, "longitud_vial_km": 18.5, "pendiente_vial_media_pct": 11.4, "n_tramos_torrenciales": 8}},
    }
    sim1 = simular_escenarios_hidrologicos(
        res_honda,
        perfil_idf=OPCION_IDF_IDEAM_AUTO,
        factor_clima_pct=20.0,
        clima_etiqueta="Cambio Climático SSP2-4.5 (+20%)",
        pct_suds_urbano=25.0,
        pct_restauracion_bosque=20.0,
        tr_enfoque=50,
    )
    est1 = sim1["estacion_ideam"]
    s_amc1 = sim1["sensibilidad_amc"]
    box1 = construir_caja_diagnostico_runoff_html(sim1)
    print(f"  [Caso 1 — Rural Q. La Honda] Estación=[{est1.get('entidad')}] {est1['nombre']} ({est1['distancia_km']} km, P24={est1['p24_tr10_mm']} mm · {est1.get('fuente')})")
    print(f"    AMC II -> AMC I -> AMC III: CN {s_amc1['AMC_II']['cn']} -> {s_amc1['AMC_I']['cn']} -> {s_amc1['AMC_III']['cn']} | Q {s_amc1['AMC_II']['q_liquido_m3s']} -> {s_amc1['AMC_I']['q_liquido_m3s']} -> {s_amc1['AMC_III']['q_liquido_m3s']} m³/s")
    assert est1 is not None and est1["distancia_km"] < 50.0 and est1["p24_tr10_mm"] > 50.0 and len(box1) > 400

    res_urb_med = {
        "nombre_territorio": "Q. La Presidenta / El Poblado (Urbana Empinada)",
        "bbox_wgs84": (-75.58, 6.19, -75.53, 6.22),
        "ancho_km": 3.4, "alto_km": 2.6, "pct_bosque": 20.0, "pct_urbano": 58.0,
        "fractal": {"dimension_fractal_2d": 1.48, "orden_strahler_max": 4, "relacion_bifurcacion_rb": 4.2, "sinuosidad_media": 1.11},
        "torrencialidad": {"indice_torrencialidad_tmf": 79.4, "numero_melton": 0.36},
        "hidro": {"stats_dem": {
            "area_km2": 6.8, "relieve_m": 940.0, "pendiente_media_pct": 31.5, "pendiente_p90_pct": 54.0,
            "pct_area_inundacion_twi": 9.8, "pct_area_torrencial_spi": 6.2, "orden_strahler_d8": 4, "longitud_red_d8_km": 21.4,
        }},
        "calles": {"stats_calles": {"n_tramos": 310, "longitud_vial_km": 74.0, "pendiente_vial_media_pct": 14.2, "n_tramos_torrenciales": 52, "n_tramos_anegamiento": 14}},
    }
    sim2 = simular_escenarios_hidrologicos(
        res_urb_med,
        perfil_idf=OPCION_IDF_IDEAM_AUTO,
        factor_clima_pct=20.0,
        clima_etiqueta="Cambio Climático SSP2-4.5 (+20%)",
        pct_suds_urbano=40.0,
        pct_restauracion_bosque=25.0,
        tr_enfoque=50,
    )
    est2 = sim2["estacion_ideam"]
    box2 = construir_caja_diagnostico_runoff_html(sim2)
    print(f"  [Caso 2 — Urbana Empinada]   Estación=[{est2.get('entidad')}] {est2['nombre']} ({est2['distancia_km']} km, P24={est2['p24_tr10_mm']} mm · {est2.get('fuente')})")
    print(f"    Tc={sim2['tc_actual']['tc_natural_min']}->{sim2['tc_actual']['tc_antropizado_min']} min ({sim2['tc_actual']['delta_tc_pct']}%) | Q_liq={sim2['resumen_enfoque']['q_actual_m3s']} -> Q_torr={sim2['resumen_enfoque']['q_torr_actual_m3s']} (Bulking ×{sim2['resumen_enfoque']['factor_bulking']}) | Red Arcoíris=-{sim2['resumen_enfoque']['reduccion_q_pct']}%")
    assert est2 is not None and est2["distancia_km"] < 50.0 and sim2["resumen_enfoque"]["factor_bulking"] >= 1.25 and "Bulking" in box2
    xlsx_b = exportar_runoff_excel_bytes(sim2)
    assert len(xlsx_b) > 5000
    print(f"  [Export Excel con hoja Sensibilidad_AMC] OK ({len(xlsx_b):,} bytes)")
    print("Autodiagnóstico Fase 6D v2 completado con éxito.")