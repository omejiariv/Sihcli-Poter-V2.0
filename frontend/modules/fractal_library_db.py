# frontend/modules/fractal_library_db.py
"""
Fase 7A — Motor Bibliotecológico de la Fractaloteca ("Biblioteca de Alejandría")
con Clasificación Decimal de Doble Eje (Salas Tipológicas 100–900 × Árbol Territorial
Político-Administrativo e Hidrográfico IDEAM) y Autoclasificación Espacial PostGIS.

Capacidades principales:
  1. Taxonomía bibliotecológica oficial en 9 Salas (`100 · HID` hasta `900 · RIE`),
     incluyendo la Sala dedicada a Riesgos y Amenazas Naturales (`900 · RIE`:
     Inundación TWI, Avenidas Torrenciales / Melton-SPI y Movimientos en Masa).
  2. Tabla dedicada `public.fractaloteca_biblioteca` en Supabase PostGIS con
     signatura topográfica única (`FRAC·...`), genealogía administrativa completa
     (`subregion`, `car`, `municipio`, `comuna_correg`, `barrio_vereda`),
     genealogía IDEAM completa (`ah`, `zh`, `szh`, `nss1`, `nss2`, `nss3`, `cod_nss3`),
     métricas fractales/hidromorfológicas y miniatura PNG base64 para galería rápida.
  3. Autoclasificador espacial PostGIS (`autoclasificar_coordenada_postgis(lat, lon)`):
     cruza cualquier coordenada contra `public.territorio_unidades` y `public.cuencas`
     mediante `ST_Intersects` en milisegundos.
  4. Archivado en 1 clic desde el Panel Comparativo 2×2 (archiva Calles en `200 · URB`,
     Geología en `400 · GEO`, Drenaje D8 en `100 · HID` y Red Integrada en `900 · RIE`).
  5. Catálogo Unificado Inteligente que integra `public.fractaloteca_biblioteca`,
     `public.matriz_maestra_fractal` (las 2,664+ unidades ya calculadas) y
     `public.fichas_fractales_vegetales` (fichas previas del Laboratorio) en una sola
     biblioteca navegable por Salas, Árbol Político-Administrativo o Árbol IDEAM.

Sin dependencias de Streamlit para pruebas CLI y reutilización.
"""

from __future__ import annotations

import base64
import hashlib
import html
import io
import math
import re
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional, Tuple

import numpy as np
import pandas as pd
from PIL import Image

TABLA_BIBLIOTECA = "fractaloteca_biblioteca"
TABLA_MATRIZ_MAESTRA = "matriz_maestra_fractal"
TABLA_FICHAS_LAB = "fichas_fractales_vegetales"


# ==============================================================================
# 1. CLASIFICACIÓN DECIMAL DE DOBLE EJE — SALAS TIPOLÓGICAS (SERIES 100–900)
# ==============================================================================
SALAS_BIBLIOTECA: Dict[str, Dict[str, Any]] = {
    "100 · HID": {
        "codigo_num": 100,
        "sigla": "HID",
        "tipologia": "hidrologia",
        "nombre": "Cuencas y Redes Hídricas",
        "emoji": "🌊",
        "color": "#0284c7",
        "bg": "#f0f9ff",
        "descripcion": "Redes de drenaje D8, jerarquías Horton–Strahler, confluencias, meandros y cuencas IDEAM (AH → NSS3).",
        "subtipos": {
            "red_d8": ("D8", "Red de Drenaje D8"),
            "cuenca_dendritica": ("CUE", "Cuenca Dendrítica"),
            "cauce_principal": ("CAU", "Cauce Principal / Meandros"),
            "abanico_aluvial": ("ABA", "Abanico Aluvial"),
            "confluencia": ("CON", "Confluencia / Nodo Fluvial"),
        },
    },
    "200 · URB": {
        "codigo_num": 200,
        "sigla": "URB",
        "tipologia": "urbano",
        "nombre": "Infraestructura Urbana",
        "emoji": "🏙️",
        "color": "#6366f1",
        "bg": "#eef2ff",
        "descripcion": "Barrios, trama vial y calles con sentido de escorrentía, manzanas y huella impermeable urbana.",
        "subtipos": {
            "trama_vial": ("VIA", "Red Vial / Calles con Pendiente"),
            "manzana_barrio": ("BAR", "Manzana / Morfología de Barrio"),
            "huella_urbana": ("HUE", "Huella Urbana Impermeable"),
            "drenaje_urbano": ("SUD", "Drenaje Urbano / SUDS"),
        },
    },
    "300 · VEG": {
        "codigo_num": 300,
        "sigla": "VEG",
        "tipologia": "vegetacion",
        "nombre": "Vegetación y Botánica",
        "emoji": "🌿",
        "color": "#15803d",
        "bg": "#f0fdf4",
        "descripcion": "Bosques y dosel, arquitectura arbórea, copas, ramificaciones, hojas, nervaduras y sistemas radiculares.",
        "subtipos": {
            "bosque_dosel": ("BOS", "Bosque y Dosel"),
            "arbol_completo": ("ARB", "Árbol Completo"),
            "copa_ramas": ("RAM", "Copa y Ramificación"),
            "hoja_nervadura": ("HOJ", "Hoja y Nervadura"),
            "raiz": ("RAI", "Sistema Radicular"),
        },
    },
    "400 · GEO": {
        "codigo_num": 400,
        "sigla": "GEO",
        "tipologia": "relieve",
        "nombre": "Geomorfología y Geología Estructural",
        "emoji": "🏔️",
        "color": "#b45309",
        "bg": "#fffbeb",
        "descripcion": "Crestas topográficas, lineamientos estructurales, escarpes, fallas, diaclasas y afloramientos rocosos.",
        "subtipos": {
            "lineamientos_crestas": ("LIN", "Crestas y Lineamientos DEM"),
            "escarpes_fallas": ("FAL", "Escarpes y Fallas"),
            "geoforma_relieve": ("REL", "Geoforma / Relieve LiDAR"),
            "diaclasas_afloramiento": ("DIA", "Diaclasas y Afloramiento"),
        },
    },
    "500 · PAI": {
        "codigo_num": 500,
        "sigla": "PAI",
        "tipologia": "paisaje",
        "nombre": "Paisaje y Coberturas del Suelo",
        "emoji": "🗺️",
        "color": "#0f766e",
        "bg": "#f0fdfa",
        "descripcion": "Mosaicos de bosque–pasto, fragmentación, corredores ribereños y firmas fractales de coberturas (`Cob2026`).",
        "subtipos": {
            "mosaico_bosque_pasto": ("MOS", "Mosaico Bosque–Pasto"),
            "corredor_ripario": ("RIP", "Corredor Ribereño"),
            "fragmentacion": ("FRG", "Fragmentación / Parches"),
            "cobertura_cob2026": ("COB", "Cobertura Satelital Cob2026"),
        },
    },
    "600 · SUE": {
        "codigo_num": 600,
        "sigla": "SUE",
        "tipologia": "suelos",
        "nombre": "Suelos y Microrrelieve",
        "emoji": "🪨",
        "color": "#78350f",
        "bg": "#fef3c7",
        "descripcion": "Grietas de desecación, cárcavas de erosión, porosidad edáfica y estructura de suelos esponja.",
        "subtipos": {
            "grietas_suelo": ("GRI", "Grietas de Desecación"),
            "erosion_carcavas": ("ERO", "Erosión y Cárcavas"),
            "porosidad_suelo": ("POR", "Porosidad y Estructura Edáfica"),
        },
    },
    "700 · ATM": {
        "codigo_num": 700,
        "sigla": "ATM",
        "tipologia": "atmosfera",
        "nombre": "Atmósfera, Nubes y Lluvia",
        "emoji": "☁️",
        "color": "#0369a1",
        "bg": "#e0f2fe",
        "descripcion": "Sistemas convectivos, nubosidad orográfica y patrones espaciales de tormentas intensas.",
        "subtipos": {
            "nubes_convectivas": ("NUB", "Nubes Convectivas"),
            "campo_lluvia": ("LLU", "Campo Espacial de Lluvia"),
        },
    },
    "800 · BIO": {
        "codigo_num": 800,
        "sigla": "BIO",
        "tipologia": "biologia",
        "nombre": "Biología y Biomímesis",
        "emoji": "🧬",
        "color": "#7c3aed",
        "bg": "#faf5ff",
        "descripcion": "Redes vasculares, micelios, corales, colonias y patrones biomiméticos de referencia.",
        "subtipos": {
            "vasculatura": ("VAS", "Red Vascular / Ramificada"),
            "micelio_colonia": ("MIC", "Micelio / Colonia Biológica"),
            "patron_biomimetico": ("BIM", "Patrón Biomimético"),
        },
    },
    "900 · RIE": {
        "codigo_num": 900,
        "sigla": "RIE",
        "tipologia": "riesgos",
        "nombre": "Riesgos y Amenazas Naturales",
        "emoji": "⚠️",
        "color": "#dc2626",
        "bg": "#fef2f2",
        "descripcion": "Sala especializada en Inundación (TWI), Avenidas Torrenciales (Melton / SPI / I_TMF) y Movimientos en Masa.",
        "subtipos": {
            "avenida_torrencial": ("TOR", "Avenida Torrencial / Creciente Súbita"),
            "inundacion_twi": ("INU", "Inundación / Anegamiento TWI"),
            "movimiento_masa": ("MVM", "Movimiento en Masa / Escarpe Crítico"),
            "red_integrada_riesgo": ("INT", "Red Real Integrada (TWI + SPI + Vías)"),
        },
    },
}

MAPA_TIPOLOGIA_A_SALA: Dict[str, str] = {
    info["tipologia"]: sala_cod for sala_cod, info in SALAS_BIBLIOTECA.items()
}
MAPA_TIPOLOGIA_A_SALA.update({
    "drenaje": "100 · HID",
    "cuenca": "100 · HID",
    "hidrico": "100 · HID",
    "calles": "200 · URB",
    "ciudad": "200 · URB",
    "botanica": "300 · VEG",
    "arbol": "300 · VEG",
    "hoja": "300 · VEG",
    "geologia": "400 · GEO",
    "geomorfologia": "400 · GEO",
    "coberturas": "500 · PAI",
    "riesgo": "900 · RIE",
    "amenaza": "900 · RIE",
})


def resolver_sala_por_tipologia(tipologia: str) -> str:
    tl = str(tipologia or "").strip().lower()
    if tl in MAPA_TIPOLOGIA_A_SALA:
        return MAPA_TIPOLOGIA_A_SALA[tl]
    for sala_cod in SALAS_BIBLIOTECA:
        if tl == sala_cod.lower() or tl in sala_cod.lower():
            return sala_cod
    return "100 · HID"


def _slug_corto(texto: Any, n: int = 3) -> str:
    clean = re.sub(r"[^A-Za-z0-9]", "", str(texto or "").upper())
    return clean[:n] if clean else "ANT"


def generar_signatura_bibliotecologica(
    sala_codigo: str,
    subtipo: str = "",
    subregion: str = "",
    municipio: str = "",
    cod_nss3: str = "",
    d2d: Optional[float] = None,
    sufijo_unico: Optional[str] = None,
) -> str:
    """
    Genera una signatura topográfica bibliotecológica única y ordenable (CDU–Fractaloteca):
      `FRAC · 100.D8 · ORI-GUA · 2308-01-04-24 · D1.22`
    """
    sala = SALAS_BIBLIOTECA.get(sala_codigo) or SALAS_BIBLIOTECA["100 · HID"]
    num_s = sala["codigo_num"]
    sub_code = "GEN"
    if subtipo in sala["subtipos"]:
        sub_code = sala["subtipos"][subtipo][0]
    elif subtipo:
        sub_code = _slug_corto(subtipo, 3)

    geo_adm = f"{_slug_corto(subregion, 3)}-{_slug_corto(municipio, 3)}" if (subregion or municipio) else "ANT-GEN"
    ideam_part = str(cod_nss3 or "").strip()[:16] or "S/C"
    d_part = f"D{float(d2d):.2f}" if (d2d is not None and not pd.isna(d2d)) else "D--"

    partes = ["FRAC", f"{num_s}.{sub_code}", geo_adm, ideam_part, d_part]
    if sufijo_unico:
        partes.append(str(sufijo_unico).strip().upper()[:8])
    return "·".join(partes)


def comprimir_miniatura_b64(img_bytes: Optional[bytes], max_px: int = 340) -> Optional[str]:
    """Genera una miniatura web ligera (PNG/JPEG base64 ~10–30 KB) para galería de biblioteca."""
    if not img_bytes:
        return None
    try:
        im = Image.open(io.BytesIO(img_bytes))
        if im.mode not in ("RGB", "RGBA"):
            im = im.convert("RGB")
        im.thumbnail((max_px, max_px), Image.Resampling.LANCZOS)
        if im.mode == "RGBA":
            bg = Image.new("RGB", im.size, (248, 250, 252))
            bg.paste(im, mask=im.split()[3])
            im = bg
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=82, optimize=True)
        return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
    except Exception:
        return None


def _normalizar_data_uri_imagen(raw_val: Any) -> str:
    """Normaliza una cadena base64 o data-URI de miniatura para renderizar en HTML <img>."""
    if not raw_val:
        return ""
    s = str(raw_val).strip()
    if not s or len(s) < 32:
        return ""
    if s.startswith("data:image/"):
        return s
    if s.startswith(("http://", "https://")):
        return s
    # Detectar firma PNG (iVBOR) vs JPEG (/9j/)
    mime = "image/png" if s.startswith("iVBOR") else "image/jpeg"
    return f"data:{mime};base64,{s}"


def _obtener_credenciales_supabase_storage() -> Tuple[Optional[str], Optional[str]]:
    """Resuelve `(SUPABASE_URL, SUPABASE_KEY)` desde entorno, Streamlit secrets o Config."""
    import os as _os

    url = _os.environ.get("SUPABASE_URL") or _os.environ.get("NEXT_PUBLIC_SUPABASE_URL")
    key = (
        _os.environ.get("SUPABASE_SERVICE_ROLE_KEY")
        or _os.environ.get("SUPABASE_SERVICE_KEY")
        or _os.environ.get("SUPABASE_KEY")
        or _os.environ.get("SUPABASE_ANON_KEY")
    )

    if not url or not key:
        try:
            import streamlit as _st
            sec = getattr(_st, "secrets", None)
            if sec is not None:
                url = url or sec.get("SUPABASE_URL") or (sec.get("supabase", {}).get("url") if isinstance(sec.get("supabase"), dict) else None)
                key = (
                    key
                    or sec.get("SUPABASE_SERVICE_ROLE_KEY")
                    or sec.get("SUPABASE_KEY")
                    or (sec.get("supabase", {}).get("service_role_key") if isinstance(sec.get("supabase"), dict) else None)
                    or (sec.get("supabase", {}).get("key") if isinstance(sec.get("supabase"), dict) else None)
                )
        except Exception:
            pass

    if not url:
        try:
            from modules.config import Config
            url = getattr(Config, "SUPABASE_URL", None) or url
            key = key or getattr(Config, "SUPABASE_KEY", None)
        except Exception:
            pass

    if not url:
        url = "https://ldunpssoxvifemoyeuac.supabase.co"

    return (str(url).rstrip("/") if url else None), (str(key).strip() if key else None)


def subir_imagen_supabase_storage(
    img_bytes: bytes,
    ruta_objeto: str,
    bucket: str = "fractaloteca",
    content_type: str = "image/png",
) -> Tuple[bool, str, str]:
    """
    Sube una imagen PNG/JPEG a Supabase Storage vía REST API (`x-upsert: true`).
    Retorna `(ok, url_publica, mensaje)`. Si no hay clave de escritura o el bucket
    no tiene permisos públicos de subida, falla silenciosamente y permite respaldo
    en `miniatura_b64` + paquete ZIP local sin interrumpir el lote.
    """
    if not img_bytes:
        return False, "", "Imagen vacía."
    sb_url, sb_key = _obtener_credenciales_supabase_storage()
    if not sb_url or not sb_key:
        return False, "", "Sin `SUPABASE_KEY` / `SUPABASE_SERVICE_ROLE_KEY` configurada (se guarda miniatura en PostGIS + ZIP descargable)."

    ruta_limpia = "/".join(seg.strip("/") for seg in str(ruta_objeto).split("/") if seg.strip("/"))
    url_put = f"{sb_url}/storage/v1/object/{bucket}/{ruta_limpia}"
    url_pub = f"{sb_url}/storage/v1/object/public/{bucket}/{ruta_limpia}"

    try:
        import requests

        headers = {
            "Authorization": f"Bearer {sb_key}",
            "apikey": sb_key,
            "Content-Type": content_type,
            "x-upsert": "true",
        }
        r = requests.post(url_put, headers=headers, data=img_bytes, timeout=25)
        if r.status_code in (200, 201):
            return True, url_pub, f"Subida OK a `storage/{bucket}/{ruta_limpia}`."
        return False, "", f"Storage HTTP {r.status_code}: {r.text[:160]}"
    except Exception as exc:
        return False, "", f"Storage no disponible: {exc}"


def listar_unidades_con_lamina_biblioteca(
    sala_codigo: str = "100 · HID",
    nivel_unidad: Optional[str] = None,
) -> set:
    """Retorna el conjunto de títulos/unidades que ya tienen lámina archivada en `public.fractaloteca_biblioteca`."""
    try:
        from sqlalchemy import text
        from modules.db_manager import get_engine

        engine = get_engine()
        with engine.connect() as conn:
            if not bool(conn.execute(text("SELECT to_regclass(:t) IS NOT NULL"), {"t": f"public.{TABLA_BIBLIOTECA}"}).scalar()):
                return set()
            if nivel_unidad and nivel_unidad != "(Todos)":
                rows = conn.execute(
                    text(
                        f"SELECT titulo, cod_nss3, nss3 FROM public.{TABLA_BIBLIOTECA} "
                        f"WHERE sala_codigo = :sala AND nivel_unidad = :niv "
                        f"AND (COALESCE(miniatura_b64, '') <> '' OR COALESCE(url_imagen, '') <> '')"
                    ),
                    {"sala": sala_codigo, "niv": str(nivel_unidad)},
                ).fetchall()
            else:
                rows = conn.execute(
                    text(
                        f"SELECT titulo, cod_nss3, nss3 FROM public.{TABLA_BIBLIOTECA} "
                        f"WHERE sala_codigo = :sala "
                        f"AND (COALESCE(miniatura_b64, '') <> '' OR COALESCE(url_imagen, '') <> '')"
                    ),
                    {"sala": sala_codigo},
                ).fetchall()
            out = set()
            for tit, cod, n3 in rows:
                for v in (tit, cod, n3):
                    if v:
                        s = str(v).strip()
                        out.add(s)
                        out.add(s.lower())
                        # También extraer nombre tras " — " (ej. "Red de Drenaje D8 — Q. La Honda (2308...)")
                        if " — " in s:
                            tail = s.split(" — ", 1)[1].strip()
                            out.add(tail)
                            out.add(tail.lower())
            return out
    except Exception:
        return set()


# ==============================================================================
# 2. SQL DDL IDEMPOTENTE (`public.fractaloteca_biblioteca`)
# ==============================================================================
def obtener_ddl_biblioteca_sql(postgis_schema: str = "extensions") -> str:
    geom_t = f"{postgis_schema}.geometry(Point, 4326)" if postgis_schema else "geometry(Point, 4326)"
    return f"""-- Biblioteca de Alejandría — Catálogo Clasificado de Doble Eje (SIHCLI-POTER Fase 7A)
CREATE TABLE IF NOT EXISTS public.{TABLA_BIBLIOTECA} (
    id BIGSERIAL PRIMARY KEY,
    signatura TEXT NOT NULL UNIQUE,
    sala_codigo TEXT NOT NULL,
    tipologia TEXT NOT NULL,
    subtipo TEXT NOT NULL DEFAULT '',
    titulo TEXT NOT NULL,
    sesion_coleccion TEXT NOT NULL DEFAULT 'Colección General',
    nivel_unidad TEXT NOT NULL DEFAULT '',
    departamento TEXT NOT NULL DEFAULT 'Antioquia',
    subregion TEXT NOT NULL DEFAULT '',
    car TEXT NOT NULL DEFAULT '',
    municipio TEXT NOT NULL DEFAULT '',
    comuna_correg TEXT NOT NULL DEFAULT '',
    barrio_vereda TEXT NOT NULL DEFAULT '',
    ah TEXT NOT NULL DEFAULT '',
    zh TEXT NOT NULL DEFAULT '',
    szh TEXT NOT NULL DEFAULT '',
    nss1 TEXT NOT NULL DEFAULT '',
    nss2 TEXT NOT NULL DEFAULT '',
    nss3 TEXT NOT NULL DEFAULT '',
    cod_nss3 TEXT NOT NULL DEFAULT '',
    area_km2 DOUBLE PRECISION,
    d2d_fractal DOUBLE PRECISION,
    r2_fractal DOUBLE PRECISION,
    lacunaridad DOUBLE PRECISION,
    orden_strahler INTEGER,
    rb_horton DOUBLE PRECISION,
    dd_km_km2 DOUBLE PRECISION,
    sinuosidad DOUBLE PRECISION,
    azimut_deg DOUBLE PRECISION,
    anisotropia_r DOUBLE PRECISION,
    itmf DOUBLE PRECISION,
    numero_melton DOUBLE PRECISION,
    twi_pct DOUBLE PRECISION,
    spi_pct DOUBLE PRECISION,
    bosque_pct DOUBLE PRECISION,
    urbano_pct DOUBLE PRECISION,
    fuente_datos TEXT NOT NULL DEFAULT '',
    resolucion_m DOUBLE PRECISION,
    url_imagen TEXT NOT NULL DEFAULT '',
    miniatura_b64 TEXT,
    lat DOUBLE PRECISION,
    lon DOUBLE PRECISION,
    observador TEXT NOT NULL DEFAULT '',
    notas TEXT NOT NULL DEFAULT '',
    fecha_registro TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    geom {geom_t}
);

CREATE INDEX IF NOT EXISTS idx_{TABLA_BIBLIOTECA}_sala
    ON public.{TABLA_BIBLIOTECA} (sala_codigo, tipologia, subtipo);

CREATE INDEX IF NOT EXISTS idx_{TABLA_BIBLIOTECA}_adm
    ON public.{TABLA_BIBLIOTECA} (subregion, municipio, barrio_vereda);

CREATE INDEX IF NOT EXISTS idx_{TABLA_BIBLIOTECA}_ideam
    ON public.{TABLA_BIBLIOTECA} (szh, cod_nss3);

CREATE INDEX IF NOT EXISTS idx_{TABLA_BIBLIOTECA}_geom
    ON public.{TABLA_BIBLIOTECA} USING GIST (geom);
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


def asegurar_tabla_biblioteca() -> Tuple[bool, str]:
    """Crea o verifica de forma idempotente `public.fractaloteca_biblioteca` en Supabase."""
    try:
        from sqlalchemy import text
        from modules.db_manager import get_engine

        engine = get_engine()
        with engine.begin() as conn:
            sch = _detectar_esquema_postgis(conn)
            ddl = obtener_ddl_biblioteca_sql(sch)
            for stmt in [s.strip() for s in ddl.split(";") if s.strip()]:
                if stmt.startswith("--") and "\n" not in stmt:
                    continue
                conn.execute(text(stmt))
        return True, f"Tabla `public.{TABLA_BIBLIOTECA}` lista en Supabase PostGIS (esquema `{sch}`)."
    except Exception as exc:
        return False, f"No se pudo crear/verificar `public.{TABLA_BIBLIOTECA}`: {exc}"


# ==============================================================================
# 3. AUTOCLASIFICADOR ESPACIAL POSTGIS (RAMAS ADMINISTRATIVA + IDEAM)
# ==============================================================================
def autoclasificar_coordenada_postgis(lat: float, lon: float) -> Dict[str, str]:
    """
    Cruza un punto `(lat, lon)` WGS84 contra `public.territorio_unidades` y `public.cuencas`
    mediante `ST_Intersects` y retorna su genealogía completa en ambos ejes:
      - Político-Administrativo: `departamento`, `subregion`, `car`, `municipio`, `comuna_correg`, `barrio_vereda`
      - Hidrográfico IDEAM: `ah`, `zh`, `szh`, `nss1`, `nss2`, `nss3`, `cod_nss3`
    """
    res = {
        "departamento": "Antioquia",
        "subregion": "",
        "car": "",
        "municipio": "",
        "comuna_correg": "",
        "barrio_vereda": "",
        "ah": "",
        "zh": "",
        "szh": "",
        "nss1": "",
        "nss2": "",
        "nss3": "",
        "cod_nss3": "",
    }
    try:
        la = float(lat)
        lo = float(lon)
        if not (-5.0 <= la <= 15.0 and -82.0 <= lo <= -66.0):
            return res
    except Exception:
        return res

    try:
        from sqlalchemy import text
        from modules.db_manager import get_engine

        engine = get_engine()
        with engine.begin() as conn:
            conn.execute(text("SET LOCAL statement_timeout = '8s'"))
            p = _detectar_prefijo_st(conn)
            pt_sql = f"{p}ST_SetSRID({p}ST_MakePoint(:lo, :la), 4326)"

            # 1) Rama Político-Administrativa desde `public.territorio_unidades`
            tu_ok = bool(conn.execute(text("SELECT to_regclass('public.territorio_unidades') IS NOT NULL")).scalar())
            if tu_ok:
                geom_tu = (
                    f"CASE WHEN {p}ST_SRID(geom_web) IN (0, 4326) "
                    f"THEN {p}ST_SetSRID(geom_web, 4326) "
                    f"ELSE {p}ST_Transform(geom_web, 4326) END"
                )
                rows_tu = conn.execute(
                    text(
                        f"SELECT nivel, codigo, nombre FROM public.territorio_unidades "
                        f"WHERE geom_web IS NOT NULL AND {p}ST_Intersects({geom_tu}, {pt_sql}) "
                        f"ORDER BY area_km2 ASC LIMIT 20"
                    ),
                    {"lo": lo, "la": la},
                ).fetchall()
                for niv, cod, nom in rows_tu:
                    nl = str(niv or "").strip().lower()
                    nm = str(nom or cod or "").strip()
                    if not nm:
                        continue
                    if nl == "depto":
                        res["departamento"] = nm
                    elif nl in ("subregion", "region") and not res["subregion"]:
                        res["subregion"] = nm
                    elif nl == "car" and not res["car"]:
                        res["car"] = nm
                    elif nl in ("mpio", "municipio") and not res["municipio"]:
                        res["municipio"] = nm
                    elif nl in ("comuna_med", "correg_med", "comuna", "corregimiento") and not res["comuna_correg"]:
                        res["comuna_correg"] = nm
                    elif nl in ("barrio_med", "vereda_med", "barrio", "vereda") and not res["barrio_vereda"]:
                        res["barrio_vereda"] = nm

            # 2) Rama Hidrográfica IDEAM desde `public.cuencas`
            cu_ok = bool(conn.execute(text("SELECT to_regclass('public.cuencas') IS NOT NULL")).scalar())
            if cu_ok:
                cols_info = conn.execute(
                    text(
                        "SELECT column_name, data_type, udt_name "
                        "FROM information_schema.columns "
                        "WHERE table_schema = 'public' AND table_name = 'cuencas'"
                    )
                ).fetchall()
                gcol = None
                cmap: Dict[str, str] = {}
                for cname, dtype, udt in cols_info:
                    cn = str(cname)
                    if str(udt).lower() == "geometry" or str(dtype).lower() == "user-defined":
                        if gcol is None or "geom" in cn.lower():
                            gcol = cn
                    else:
                        cmap[cn.lower()] = cn

                if gcol and gcol.replace("_", "").isalnum():
                    def _c(cands: Tuple[str, ...]) -> str:
                        for c_i in cands:
                            if c_i in cmap:
                                return f'CAST("{cmap[c_i]}" AS TEXT)'
                        return "''::text"

                    geom_cu = (
                        f'CASE WHEN {p}ST_SRID("{gcol}") IN (0, 4326) '
                        f'THEN {p}ST_SetSRID("{gcol}", 4326) '
                        f'ELSE {p}ST_Transform("{gcol}", 4326) END'
                    )
                    row_c = conn.execute(
                        text(
                            f"SELECT {_c(('nomah', 'ah'))}, {_c(('nomzh', 'zh'))}, "
                            f"{_c(('nom_szh', 'szh'))}, {_c(('nom_nss1', 'nss1'))}, "
                            f"{_c(('nom_nss2', 'nss2'))}, {_c(('nom_nss3', 'nombre_cuenca'))}, "
                            f"{_c(('nss3', 'id_cuenca'))} "
                            f'FROM public.cuencas WHERE "{gcol}" IS NOT NULL '
                            f"AND {p}ST_Intersects({geom_cu}, {pt_sql}) LIMIT 1"
                        ),
                        {"lo": lo, "la": la},
                    ).fetchone()
                    if row_c:
                        res["ah"] = str(row_c[0] or "").strip()
                        res["zh"] = str(row_c[1] or "").strip()
                        res["szh"] = str(row_c[2] or "").strip()
                        res["nss1"] = str(row_c[3] or "").strip()
                        res["nss2"] = str(row_c[4] or "").strip()
                        res["nss3"] = str(row_c[5] or "").strip()
                        res["cod_nss3"] = str(row_c[6] or "").strip()
    except Exception:
        pass
    return res


# ==============================================================================
# 4. ARCHIVADO EN BIBLIOTECA (INDIVIDUAL Y 1-CLIC DESDE PANEL 2×2)
# ==============================================================================
def _clean_f(val: Any) -> Optional[float]:
    if val is None:
        return None
    try:
        if pd.isna(val):
            return None
        f = float(val)
        return None if (math.isnan(f) or math.isinf(f)) else f
    except Exception:
        return None


def _clean_i(val: Any) -> Optional[int]:
    f = _clean_f(val)
    return int(round(f)) if f is not None else None


def archivar_ejemplar_biblioteca(
    titulo: str,
    sala_codigo: str,
    subtipo: str = "",
    sesion_coleccion: str = "Colección General",
    nivel_unidad: str = "",
    lat: Optional[float] = None,
    lon: Optional[float] = None,
    genealogia: Optional[Dict[str, str]] = None,
    metricas: Optional[Dict[str, Any]] = None,
    fuente_datos: str = "",
    resolucion_m: Optional[float] = None,
    url_imagen: str = "",
    png_bytes_miniatura: Optional[bytes] = None,
    observador: str = "",
    notas: str = "",
    signatura_forzada: Optional[str] = None,
    autoclasificar_si_falta: bool = True,
) -> Tuple[bool, str, str]:
    """
    Inserta o actualiza (`UPSERT` por `signatura`) un ejemplar en `public.fractaloteca_biblioteca`.
    Si se entregan `(lat, lon)` y faltan campos en `genealogia`, autoclasifica contra PostGIS.
    """
    ok_t, msg_t = asegurar_tabla_biblioteca()
    if not ok_t:
        return False, msg_t, ""

    sala_eff = sala_codigo if sala_codigo in SALAS_BIBLIOTECA else resolver_sala_por_tipologia(sala_codigo)
    tip_eff = SALAS_BIBLIOTECA[sala_eff]["tipologia"]
    gen = dict(genealogia or {})
    if autoclasificar_si_falta and lat is not None and lon is not None and not (gen.get("municipio") and gen.get("cod_nss3")):
        auto_g = autoclasificar_coordenada_postgis(lat, lon)
        for k, v in auto_g.items():
            if not gen.get(k) and v:
                gen[k] = v

    m = metricas or {}
    d2d_v = _clean_f(m.get("d2d_fractal") if "d2d_fractal" in m else m.get("dimension_fractal_2d"))

    if signatura_forzada:
        sig = str(signatura_forzada).strip()
    else:
        h_short = hashlib.md5(f"{sala_eff}|{subtipo}|{titulo}|{sesion_coleccion}".encode("utf-8")).hexdigest()[:4].upper()
        sig = generar_signatura_bibliotecologica(
            sala_codigo=sala_eff,
            subtipo=subtipo,
            subregion=gen.get("subregion", ""),
            municipio=gen.get("municipio", ""),
            cod_nss3=gen.get("cod_nss3", ""),
            d2d=d2d_v,
            sufijo_unico=h_short,
        )

    mini_b64 = comprimir_miniatura_b64(png_bytes_miniatura) if png_bytes_miniatura else None

    payload = {
        "signatura": sig,
        "sala_codigo": sala_eff,
        "tipologia": tip_eff,
        "subtipo": str(subtipo or "").strip(),
        "titulo": str(titulo or "Sin título").strip()[:220],
        "sesion_coleccion": str(sesion_coleccion or "Colección General").strip()[:140],
        "nivel_unidad": str(nivel_unidad or "").strip()[:60],
        "departamento": str(gen.get("departamento") or "Antioquia").strip(),
        "subregion": str(gen.get("subregion") or "").strip(),
        "car": str(gen.get("car") or "").strip(),
        "municipio": str(gen.get("municipio") or "").strip(),
        "comuna_correg": str(gen.get("comuna_correg") or "").strip(),
        "barrio_vereda": str(gen.get("barrio_vereda") or "").strip(),
        "ah": str(gen.get("ah") or "").strip(),
        "zh": str(gen.get("zh") or "").strip(),
        "szh": str(gen.get("szh") or "").strip(),
        "nss1": str(gen.get("nss1") or "").strip(),
        "nss2": str(gen.get("nss2") or "").strip(),
        "nss3": str(gen.get("nss3") or "").strip(),
        "cod_nss3": str(gen.get("cod_nss3") or "").strip(),
        "area_km2": _clean_f(m.get("area_km2")),
        "d2d_fractal": d2d_v,
        "r2_fractal": _clean_f(m.get("r2_fractal") if "r2_fractal" in m else m.get("r2_ajuste")),
        "lacunaridad": _clean_f(m.get("lacunaridad") if "lacunaridad" in m else m.get("lacunaridad_media")),
        "orden_strahler": _clean_i(m.get("orden_strahler") if "orden_strahler" in m else m.get("orden_strahler_max")),
        "rb_horton": _clean_f(m.get("rb_horton") if "rb_horton" in m else m.get("relacion_bifurcacion_rb")),
        "dd_km_km2": _clean_f(m.get("dd_km_km2") if "dd_km_km2" in m else m.get("densidad_drenaje_dd")),
        "sinuosidad": _clean_f(m.get("sinuosidad") if "sinuosidad" in m else m.get("sinuosidad_media")),
        "azimut_deg": _clean_f(m.get("azimut_deg") if "azimut_deg" in m else m.get("azimut_dominante_deg")),
        "anisotropia_r": _clean_f(m.get("anisotropia_r") if "anisotropia_r" in m else m.get("anisotropia_direccional")),
        "itmf": _clean_f(m.get("itmf") if "itmf" in m else m.get("indice_torrencialidad_tmf")),
        "numero_melton": _clean_f(m.get("numero_melton")),
        "twi_pct": _clean_f(m.get("twi_pct") if "twi_pct" in m else m.get("pct_area_inundacion_twi")),
        "spi_pct": _clean_f(m.get("spi_pct") if "spi_pct" in m else m.get("pct_area_torrencial_spi")),
        "bosque_pct": _clean_f(m.get("bosque_pct")),
        "urbano_pct": _clean_f(m.get("urbano_pct")),
        "fuente_datos": str(fuente_datos or "").strip()[:120],
        "resolucion_m": _clean_f(resolucion_m),
        "url_imagen": str(url_imagen or "").strip(),
        "miniatura_b64": mini_b64,
        "lat": _clean_f(lat),
        "lon": _clean_f(lon),
        "observador": str(observador or "").strip()[:100],
        "notas": str(notas or "").strip()[:500],
    }

    try:
        from sqlalchemy import text
        from modules.db_manager import get_engine

        engine = get_engine()
        cols = list(payload.keys())
        upd_cols = [c for c in cols if c != "signatura"]
        with engine.begin() as conn:
            p = _detectar_prefijo_st(conn)
            sql = text(
                f"INSERT INTO public.{TABLA_BIBLIOTECA} ({', '.join(cols)}, fecha_registro, geom) "
                f"VALUES ({', '.join(':' + c for c in cols)}, NOW(), "
                f"CASE WHEN :lon IS NOT NULL AND :lat IS NOT NULL "
                f"THEN {p}ST_SetSRID({p}ST_MakePoint(:lon, :lat), 4326) ELSE NULL END) "
                f"ON CONFLICT (signatura) DO UPDATE SET "
                + ", ".join(f"{c} = COALESCE(EXCLUDED.{c}, public.{TABLA_BIBLIOTECA}.{c})" if c == "miniatura_b64" else f"{c} = EXCLUDED.{c}" for c in upd_cols)
                + ", fecha_registro = NOW(), geom = EXCLUDED.geom"
            )
            conn.execute(sql, payload)
        return True, f"Ejemplar archivado en **{sala_eff}** con signatura `{sig}`.", sig
    except Exception as exc:
        return False, f"Error archivando ejemplar en `public.{TABLA_BIBLIOTECA}`: {exc}", sig


def archivar_panel_2x2_en_biblioteca(
    res_hr: Dict[str, Any],
    sesion_coleccion: str = "Panel Hidromorfológico 2×2",
    observador: str = "SIHCLI-POTER",
    capas: Optional[List[str]] = None,
) -> Tuple[int, List[str], List[str]]:
    """
    Archiva en 1 clic las 4 capas del Panel Comparativo 2×2 en sus respectivas Salas:
      - `mapa_drenaje`   -> `100 · HID` (Red D8)
      - `mapa_calles`    -> `200 · URB` (Red Vial OSM + DEM)
      - `mapa_geologia`  -> `400 · GEO` (Estructuras Geológicas y Lineamientos)
      - `mapa_integrado` -> `900 · RIE` (Amenazas Naturales TWI / SPI / Torrencialidad)
    """
    nom = str(res_hr.get("nombre_territorio") or "Territorio")
    bbox = res_hr.get("bbox_wgs84") or (-75.56, 6.20, -75.50, 6.26)
    lat_c = 0.5 * (float(bbox[1]) + float(bbox[3]))
    lon_c = 0.5 * (float(bbox[0]) + float(bbox[2]))
    gen = autoclasificar_coordenada_postgis(lat_c, lon_c)

    sd = (res_hr.get("hidro") or {}).get("stats_dem") or {}
    sc = (res_hr.get("calles") or {}).get("stats_calles") or {}
    frac = res_hr.get("fractal") or {}
    torr = res_hr.get("torrencialidad") or {}
    mp = res_hr.get("mapas_png") or {}
    px_m = res_hr.get("pixel_size_m")

    metricas_base = {
        "area_km2": sd.get("area_km2"),
        "d2d_fractal": frac.get("dimension_fractal_2d"),
        "r2_fractal": frac.get("r2_ajuste"),
        "lacunaridad": frac.get("lacunaridad_media"),
        "orden_strahler": frac.get("orden_strahler_max") or sd.get("orden_strahler_d8"),
        "rb_horton": frac.get("relacion_bifurcacion_rb") or sd.get("rb_horton_d8"),
        "dd_km_km2": torr.get("densidad_drenaje_dd"),
        "sinuosidad": frac.get("sinuosidad_media"),
        "azimut_deg": frac.get("azimut_dominante_deg"),
        "anisotropia_r": frac.get("anisotropia_direccional"),
        "itmf": torr.get("indice_torrencialidad_tmf"),
        "numero_melton": torr.get("numero_melton"),
        "twi_pct": sd.get("pct_area_inundacion_twi"),
        "spi_pct": sd.get("pct_area_torrencial_spi"),
        "bosque_pct": res_hr.get("pct_bosque"),
        "urbano_pct": res_hr.get("pct_urbano"),
    }

    melton = float(torr.get("numero_melton") or 0.0)
    itmf = float(torr.get("indice_torrencialidad_tmf") or 0.0)
    twi_p = float(sd.get("pct_area_inundacion_twi") or 0.0)
    sub_rie = "avenida_torrencial" if (melton >= 0.30 or itmf >= 55.0) else ("inundacion_twi" if twi_p >= 5.0 else "red_integrada_riesgo")

    defs_capas = [
        ("mapa_drenaje", "100 · HID", "red_d8", f"Red de Drenaje D8 — {nom}", "DEM SIHCLI + Priority-Flood D8", f"Orden {metricas_base['orden_strahler']} · L={sd.get('longitud_red_d8_km', 0):,.1f} km · D₂D={metricas_base['d2d_fractal']}"),
        ("mapa_calles", "200 · URB", "trama_vial", f"Red Vial con Sentido del Agua — {nom}", "OSM Overpass + DEM SIHCLI", f"{sc.get('n_tramos', 0)} tramos ({sc.get('longitud_vial_km', 0)} km) · {sc.get('n_tramos_torrenciales', 0)} torrenciales (>15%)"),
        ("mapa_geologia", "400 · GEO", "lineamientos_crestas", f"Estructuras Geológicas y Lineamientos — {nom}", "DEM SIHCLI (Laplaciano + Escarpes)", f"Relieve {sd.get('relieve_m', 0):.0f} m · Pendiente media {sd.get('pendiente_media_pct', 0):.1f}% (P90 {sd.get('pendiente_p90_pct', 0):.1f}%)"),
        ("mapa_integrado", "900 · RIE", sub_rie, f"Mapa Integrado de Amenazas (TWI/SPI) — {nom}", "DEM + D8 + OSM + Cob2026", f"I_TMF={itmf:.1f}/100 ({torr.get('categoria_torrencialidad')}) · Melton={melton:.3f} · TWI={twi_p:.1f}% · SPI={sd.get('pct_area_torrencial_spi', 0):.1f}%"),
    ]

    elegidas = set(capas) if capas else {"mapa_drenaje", "mapa_calles", "mapa_geologia", "mapa_integrado"}
    sigs_ok: List[str] = []
    errs: List[str] = []

    for k_png, sala_c, sub_c, tit_c, fnt_c, not_c in defs_capas:
        if k_png not in elegidas:
            continue
        ok, msg, sig = archivar_ejemplar_biblioteca(
            titulo=tit_c,
            sala_codigo=sala_c,
            subtipo=sub_c,
            sesion_coleccion=sesion_coleccion,
            lat=lat_c,
            lon=lon_c,
            genealogia=gen,
            metricas=metricas_base,
            fuente_datos=fnt_c,
            resolucion_m=px_m,
            png_bytes_miniatura=mp.get(k_png),
            observador=observador,
            notas=not_c,
            autoclasificar_si_falta=False,
        )
        if ok:
            sigs_ok.append(f"{sala_c} → `{sig}`")
        else:
            errs.append(msg)

    return len(sigs_ok), sigs_ok, errs


# ==============================================================================
# 5. CATÁLOGO UNIFICADO DE LA BIBLIOTECA + ÁRBOLES ADMINISTRATIVO E IDEAM
# ==============================================================================
def _extraer_codigo_parentesis(texto: str) -> str:
    m = re.search(r"\(([^()]+)\)\s*$", str(texto or "").strip())
    return m.group(1).strip() if m else ""


def cargar_catalogo_unificado_biblioteca(
    incluir_matriz_maestra: bool = True,
    incluir_fichas_lab: bool = True,
    limit_por_fuente: int = 4000,
) -> Tuple[pd.DataFrame, Dict[str, int], Optional[str]]:
    """
    Construye el Catálogo Unificado de la Biblioteca de Alejandría integrando 3 fuentes:
      1. `public.fractaloteca_biblioteca` (ejemplares archivados en las 9 Salas `100–900` con miniaturas/URLs HD).
      2. `public.matriz_maestra_fractal` (2,664+ unidades departamentales -> Sala `100 · HID` / `200 · URB`,
         enriquecidas con cascada completa IDEAM AH→ZH→SZH→NSS1→NSS2→NSS3 y proyección a Sala `900 · RIE`).
      3. `public.fichas_fractales_vegetales` (fichas previas del Laboratorio heredando sus miniaturas reales).
    """
    registros: List[Dict[str, Any]] = []
    conteo_fuentes = {
        "biblioteca_sql": 0,
        "matriz_maestra": 0,
        "riesgos_derivados": 0,
        "fichas_lab": 0,
        "ejemplares_unicos": 0,
        "con_imagen": 0,
    }

    try:
        from sqlalchemy import text
        from modules.db_manager import get_engine

        engine = get_engine()
        with engine.begin() as conn:
            conn.execute(text("SET LOCAL statement_timeout = '20s'"))

            # Mapas de cascada IDEAM completos desde `public.cuencas` (nss3, nss2, nss1, szh, zh)
            mapa_ideam_nss3: Dict[str, Tuple[str, str, str, str, str]] = {}
            mapa_ideam_nss2: Dict[str, Tuple[str, str, str, str]] = {}
            mapa_ideam_nss1: Dict[str, Tuple[str, str, str]] = {}
            mapa_ideam_szh: Dict[str, Tuple[str, str]] = {}
            mapa_ideam_zh: Dict[str, str] = {}

            if bool(conn.execute(text("SELECT to_regclass('public.cuencas') IS NOT NULL")).scalar()):
                cols_c = {
                    str(r[0]).lower(): str(r[0])
                    for r in conn.execute(
                        text("SELECT column_name FROM information_schema.columns WHERE table_schema='public' AND table_name='cuencas'")
                    ).fetchall()
                }
                if cols_c:
                    def _cc(cand: Tuple[str, ...]) -> str:
                        for c_k in cand:
                            if c_k in cols_c:
                                return f'TRIM(COALESCE(CAST("{cols_c[c_k]}" AS TEXT), \'\'))'
                        return "''::text"

                    rows_ic = conn.execute(
                        text(
                            f"SELECT DISTINCT {_cc(('nomah', 'ah'))}, {_cc(('nomzh', 'zh'))}, "
                            f"{_cc(('nom_szh', 'szh'))}, {_cc(('nom_nss1', 'nss1'))}, {_cc(('nss1',))}, "
                            f"{_cc(('nom_nss2', 'nss2'))}, {_cc(('nss2',))}, {_cc(('nss3', 'id_cuenca'))} "
                            f"FROM public.cuencas LIMIT 5000"
                        )
                    ).fetchall()
                    for ah_v, zh_v, szh_v, nom_n1, cod_n1, nom_n2, cod_n2, cod_n3 in rows_ic:
                        ah_s, zh_s, szh_s = str(ah_v or ""), str(zh_v or ""), str(szh_v or "")
                        n1_s, n2_s = str(nom_n1 or cod_n1 or ""), str(nom_n2 or cod_n2 or "")
                        if zh_s and ah_s and zh_s.lower() not in mapa_ideam_zh:
                            mapa_ideam_zh[zh_s.lower()] = ah_s
                        if szh_s and szh_s.lower() not in mapa_ideam_szh:
                            mapa_ideam_szh[szh_s.lower()] = (ah_s, zh_s)
                        for k1 in (str(cod_n1 or "").lower(), n1_s.lower()):
                            if k1 and k1 not in mapa_ideam_nss1:
                                mapa_ideam_nss1[k1] = (ah_s, zh_s, szh_s)
                        for k2 in (str(cod_n2 or "").lower(), n2_s.lower()):
                            if k2 and k2 not in mapa_ideam_nss2:
                                mapa_ideam_nss2[k2] = (ah_s, zh_s, szh_s, n1_s)
                        k3 = str(cod_n3 or "").strip().lower()
                        if k3 and k3 not in mapa_ideam_nss3:
                            mapa_ideam_nss3[k3] = (ah_s, zh_s, szh_s, n1_s, n2_s)

            # Mapa rápido de padres desde `public.territorio_unidades`
            mapa_tu_padre: Dict[Tuple[str, str], str] = {}
            if bool(conn.execute(text("SELECT to_regclass('public.territorio_unidades') IS NOT NULL")).scalar()):
                rows_tp = conn.execute(
                    text("SELECT LOWER(TRIM(nivel)), LOWER(TRIM(nombre)), LOWER(TRIM(codigo)), TRIM(COALESCE(padre, '')) FROM public.territorio_unidades")
                ).fetchall()
                for nv, nm, cd, pd_v in rows_tp:
                    if pd_v:
                        if nm:
                            mapa_tu_padre[(nv, nm)] = pd_v
                        if cd:
                            mapa_tu_padre[(nv, cd)] = pd_v
                            if nm:
                                mapa_tu_padre[(nv, f"{nm} ({cd})")] = pd_v

            # --- FUENTE 1: `public.fractaloteca_biblioteca` ---
            if bool(conn.execute(text("SELECT to_regclass(:t) IS NOT NULL"), {"t": f"public.{TABLA_BIBLIOTECA}"}).scalar()):
                rows_b = conn.execute(
                    text(
                        f"SELECT signatura, sala_codigo, tipologia, subtipo, titulo, sesion_coleccion, "
                        f"nivel_unidad, subregion, car, municipio, comuna_correg, barrio_vereda, "
                        f"ah, zh, szh, nss1, nss2, nss3, cod_nss3, "
                        f"area_km2, d2d_fractal, r2_fractal, lacunaridad, orden_strahler, rb_horton, "
                        f"dd_km_km2, sinuosidad, azimut_deg, anisotropia_r, itmf, numero_melton, "
                        f"twi_pct, spi_pct, bosque_pct, urbano_pct, fuente_datos, url_imagen, "
                        f"miniatura_b64, lat, lon, observador, notas, fecha_registro, resolucion_m "
                        f"FROM public.{TABLA_BIBLIOTECA} ORDER BY fecha_registro DESC LIMIT :lim"
                    ),
                    {"lim": int(limit_por_fuente)},
                ).fetchall()
                for r in rows_b:
                    conteo_fuentes["biblioteca_sql"] += 1
                    mini_n = _normalizar_data_uri_imagen(r[37])
                    url_im = str(r[36] or "").strip()
                    if mini_n or url_im:
                        conteo_fuentes["con_imagen"] += 1
                    registros.append({
                        "Origen_Catalogo": "Biblioteca Archivada",
                        "Signatura": r[0],
                        "Sala": r[1],
                        "Tipologia": r[2],
                        "Subtipo": r[3],
                        "Titulo": r[4],
                        "Sesion": r[5],
                        "Nivel_Unidad": r[6],
                        "Subregion": r[7],
                        "CAR": r[8],
                        "Municipio": r[9],
                        "Comuna_Correg": r[10],
                        "Barrio_Vereda": r[11],
                        "AH": r[12],
                        "ZH": r[13],
                        "SZH": r[14],
                        "NSS1": r[15],
                        "NSS2": r[16],
                        "NSS3": r[17],
                        "Cod_NSS3": r[18],
                        "Area_km2": _clean_f(r[19]),
                        "D2D": _clean_f(r[20]),
                        "R2": _clean_f(r[21]),
                        "Lacunaridad": _clean_f(r[22]),
                        "Orden_Strahler": _clean_i(r[23]),
                        "Rb_Horton": _clean_f(r[24]),
                        "Dd_km_km2": _clean_f(r[25]),
                        "Sinuosidad": _clean_f(r[26]),
                        "Azimut_deg": _clean_f(r[27]),
                        "Anisotropia_R": _clean_f(r[28]),
                        "I_TMF": _clean_f(r[29]),
                        "Melton": _clean_f(r[30]),
                        "TWI_pct": _clean_f(r[31]),
                        "SPI_pct": _clean_f(r[32]),
                        "Bosque_pct": _clean_f(r[33]),
                        "Urbano_pct": _clean_f(r[34]),
                        "Fuente": r[35] or "",
                        "Resolucion_m": _clean_f(r[43]),
                        "URL_Imagen": url_im,
                        "Miniatura_B64": mini_n,
                        "Lat": _clean_f(r[38]),
                        "Lon": _clean_f(r[39]),
                        "Observador": r[40] or "",
                        "Notas": r[41] or "",
                        "Fecha": str(r[42])[:19] if r[42] else "",
                        "Tiene_Alerta_Riesgo": (r[1] == "900 · RIE"),
                        "Multi_Amenaza": str(r[3] or "") if r[1] == "900 · RIE" else "",
                    })

            # --- FUENTE 2: `public.matriz_maestra_fractal` (2,664+ unidades) ---
            if incluir_matriz_maestra and bool(conn.execute(text("SELECT to_regclass(:t) IS NOT NULL"), {"t": f"public.{TABLA_MATRIZ_MAESTRA}"}).scalar()):
                rows_m = conn.execute(
                    text(
                        f"SELECT nivel_analisis, unidad_analisis, catalogo_origen, area_km2, "
                        f"pendiente_media_pct, numero_melton, d2d_fractal, r2_fractal, lacunaridad, "
                        f"orden_strahler, rb_horton, dd_km_km2, sinuosidad, azimut_deg, anisotropia_r, "
                        f"bosque_natural_pct, urbano_impermeable_pct, indice_torrencialidad_itmf, "
                        f"categoria_torrencialidad, amenaza_dominante, area_critica_inundacion_twi_pct, "
                        f"area_critica_torrencial_spi_pct, lat_centroide, lon_centroide, fecha_actualizacion "
                        f"FROM public.{TABLA_MATRIZ_MAESTRA} "
                        f"ORDER BY indice_torrencialidad_itmf DESC NULLS LAST LIMIT :lim"
                    ),
                    {"lim": int(limit_por_fuente)},
                ).fetchall()

                for r in rows_m:
                    niv = str(r[0] or "").strip()
                    niv_l = niv.lower()
                    uni = str(r[1] or "").strip()
                    cod_par = _extraer_codigo_parentesis(uni)
                    nom_sin_par = re.sub(r"\s*\([^()]+\)\s*$", "", uni).strip() or uni

                    subreg, car_v, mpio_v, com_v, bar_v = "", "", "", "", ""
                    ah_v, zh_v, szh_v, n1_v, n2_v, n3_v, cod_n3 = "", "", "", "", "", "", ""

                    pad_tu = mapa_tu_padre.get((niv_l, uni.lower())) or mapa_tu_padre.get((niv_l, nom_sin_par.lower())) or ""
                    if niv_l in ("cuenca_nss3_unica", "nss3"):
                        n3_v = nom_sin_par
                        cod_n3 = cod_par or uni
                        if cod_n3.lower() in mapa_ideam_nss3:
                            ah_v, zh_v, szh_v, n1_v, n2_v = mapa_ideam_nss3[cod_n3.lower()]
                    elif niv_l in ("cuenca_nss2_unica", "nss2"):
                        n2_v = nom_sin_par
                        cod_n3 = cod_par
                        hit2 = mapa_ideam_nss2.get(cod_par.lower()) or mapa_ideam_nss2.get(nom_sin_par.lower())
                        if hit2:
                            ah_v, zh_v, szh_v, n1_v = hit2
                    elif niv_l in ("cuenca_nss1_unica", "nss1"):
                        n1_v = nom_sin_par
                        cod_n3 = cod_par
                        hit1 = mapa_ideam_nss1.get(cod_par.lower()) or mapa_ideam_nss1.get(nom_sin_par.lower())
                        if hit1:
                            ah_v, zh_v, szh_v = hit1
                    elif niv_l in ("nom_szh", "szh"):
                        szh_v = nom_sin_par
                        hit_s = mapa_ideam_szh.get(nom_sin_par.lower())
                        if hit_s:
                            ah_v, zh_v = hit_s
                    elif niv_l in ("nomzh", "zh"):
                        zh_v = nom_sin_par
                        ah_v = mapa_ideam_zh.get(nom_sin_par.lower(), "")
                    elif niv_l in ("nomah", "ah"):
                        ah_v = nom_sin_par
                    elif niv_l in ("mpio", "municipio"):
                        mpio_v = nom_sin_par
                        subreg = pad_tu
                    elif niv_l in ("subregion", "region"):
                        subreg = nom_sin_par
                    elif niv_l == "car":
                        car_v = nom_sin_par
                    elif niv_l in ("comuna_med", "correg_med"):
                        mpio_v = "Medellín"
                        subreg = "Valle de Aburrá"
                        com_v = nom_sin_par
                    elif niv_l in ("barrio_med", "vereda_med"):
                        mpio_v = "Medellín"
                        subreg = "Valle de Aburrá"
                        com_v = pad_tu
                        bar_v = nom_sin_par

                    es_urb_cat = niv_l in ("barrio_med", "comuna_med")
                    sala_p = "200 · URB" if es_urb_cat else "100 · HID"
                    tip_p = "urbano" if es_urb_cat else "hidrologia"
                    sub_p = "manzana_barrio" if es_urb_cat else "red_d8"

                    d2d_v = _clean_f(r[6])
                    itmf_v = _clean_f(r[17])
                    mel_v = _clean_f(r[5])
                    twi_v = _clean_f(r[20])
                    spi_v = _clean_f(r[21])
                    pend_v = _clean_f(r[4])

                    # Evaluación MULTI-AMENAZA independiente (una misma cuenca o barrio puede
                    # presentar a la vez riesgo torrencial, anegamiento/inundación TWI y mov. en masa).
                    # En escala micro-urbana (`barrio_med`/`comuna_med`) el recorte del DEM sin cuenca aferente
                    # subestima el TWI externo, por lo que `TWI >= 5.0%` (o `>= 6.5%` en planicies pend <= 15%)
                    # ya constituye alerta real de encharcamiento / inundación urbana.
                    subtipos_rie_auto: List[str] = []
                    if (mel_v is not None and mel_v >= 0.30) or (itmf_v is not None and itmf_v >= 55.0):
                        subtipos_rie_auto.append("avenida_torrencial")
                    if twi_v is not None and (
                        twi_v >= 10.0
                        or (es_urb_cat and twi_v >= 5.0)
                        or (twi_v >= 6.5 and pend_v is not None and pend_v <= 15.0)
                    ):
                        subtipos_rie_auto.append("inundacion_twi")
                    if pend_v is not None and (
                        (pend_v >= 38.0 and spi_v is not None and spi_v >= 2.5)
                        or (pend_v >= 42.0)
                    ):
                        subtipos_rie_auto.append("movimiento_masa")

                    _etiq_am = {
                        "avenida_torrencial": "Torrencial",
                        "inundacion_twi": "Inundación TWI",
                        "movimiento_masa": "Mov. en Masa",
                    }
                    multi_am_txt = " + ".join(_etiq_am[s] for s in subtipos_rie_auto) if subtipos_rie_auto else ""

                    sig_p = generar_signatura_bibliotecologica(
                        sala_codigo=sala_p,
                        subtipo=sub_p,
                        subregion=subreg or niv,
                        municipio=mpio_v or nom_sin_par,
                        cod_nss3=cod_n3 or cod_par or niv.upper(),
                        d2d=d2d_v,
                    )

                    base_rec = {
                        "Origen_Catalogo": "Matriz Maestra SQL",
                        "Signatura": sig_p,
                        "Sala": sala_p,
                        "Tipologia": tip_p,
                        "Subtipo": sub_p,
                        "Titulo": uni,
                        "Sesion": f"Nivel {niv}",
                        "Nivel_Unidad": niv,
                        "Subregion": subreg,
                        "CAR": car_v,
                        "Municipio": mpio_v,
                        "Comuna_Correg": com_v,
                        "Barrio_Vereda": bar_v,
                        "AH": ah_v,
                        "ZH": zh_v,
                        "SZH": szh_v,
                        "NSS1": n1_v,
                        "NSS2": n2_v,
                        "NSS3": n3_v,
                        "Cod_NSS3": cod_n3,
                        "Area_km2": _clean_f(r[3]),
                        "D2D": d2d_v,
                        "R2": _clean_f(r[7]),
                        "Lacunaridad": _clean_f(r[8]),
                        "Orden_Strahler": _clean_i(r[9]),
                        "Rb_Horton": _clean_f(r[10]),
                        "Dd_km_km2": _clean_f(r[11]),
                        "Sinuosidad": _clean_f(r[12]),
                        "Azimut_deg": _clean_f(r[13]),
                        "Anisotropia_R": _clean_f(r[14]),
                        "I_TMF": itmf_v,
                        "Melton": mel_v,
                        "TWI_pct": twi_v,
                        "SPI_pct": spi_v,
                        "Bosque_pct": _clean_f(r[15]),
                        "Urbano_pct": _clean_f(r[16]),
                        "Fuente": str(r[2] or "Matriz Maestra"),
                        "Resolucion_m": None,
                        "URL_Imagen": "",
                        "Miniatura_B64": "",
                        "Lat": _clean_f(r[22]),
                        "Lon": _clean_f(r[23]),
                        "Observador": "Motor Batch SIHCLI",
                        "Notas": f"{r[18] or ''} · {r[19] or ''}".strip(" ·"),
                        "Fecha": str(r[24])[:19] if r[24] else "",
                        "Tiene_Alerta_Riesgo": bool(subtipos_rie_auto),
                        "Multi_Amenaza": multi_am_txt,
                    }
                    registros.append(base_rec)
                    conteo_fuentes["matriz_maestra"] += 1

                    for sub_rie_i in subtipos_rie_auto:
                        rec_r = dict(base_rec)
                        rec_r["Origen_Catalogo"] = "Alerta Riesgos (Matriz SQL)"
                        rec_r["Sala"] = "900 · RIE"
                        rec_r["Tipologia"] = "riesgos"
                        rec_r["Subtipo"] = sub_rie_i
                        rec_r["Signatura"] = generar_signatura_bibliotecologica(
                            sala_codigo="900 · RIE",
                            subtipo=sub_rie_i,
                            subregion=subreg or niv,
                            municipio=mpio_v or nom_sin_par,
                            cod_nss3=cod_n3 or cod_par or niv.upper(),
                            d2d=d2d_v,
                        )
                        if sub_rie_i == "inundacion_twi":
                            rec_r["Notas"] = f"Inundación / Anegamiento TWI={twi_v:.1f}% · {multi_am_txt}"
                        elif sub_rie_i == "movimiento_masa":
                            rec_r["Notas"] = f"Mov. en Masa (Pend={pend_v:.1f}%, SPI={spi_v or 0:.1f}%) · {multi_am_txt}"
                        registros.append(rec_r)
                        conteo_fuentes["riesgos_derivados"] += 1

            # --- FUENTE 3: `public.fichas_fractales_vegetales` (Laboratorio previo + MINIATURAS REALES) ---
            if incluir_fichas_lab and bool(conn.execute(text("SELECT to_regclass(:t) IS NOT NULL"), {"t": f"public.{TABLA_FICHAS_LAB}"}).scalar()):
                cols_fl = {
                    str(r[0]).lower(): str(r[0])
                    for r in conn.execute(
                        text(
                            "SELECT column_name FROM information_schema.columns "
                            "WHERE table_schema = 'public' AND table_name = :tb"
                        ),
                        {"tb": TABLA_FICHAS_LAB},
                    ).fetchall()
                }

                def _sel_fl(cands: Tuple[str, ...], cast_sql: str = "TEXT") -> str:
                    for ck in cands:
                        if ck in cols_fl:
                            return f'CAST("{cols_fl[ck]}" AS {cast_sql})'
                    return "NULL"

                q_fl = text(
                    f"SELECT {_sel_fl(('tipologia',))}, {_sel_fl(('subtipo',))}, "
                    f"{_sel_fl(('especie_o_etiqueta', 'nombre_muestra', 'etiqueta'))}, "
                    f"{_sel_fl(('sesion_coleccion', 'sesion'))}, {_sel_fl(('territorio',))}, "
                    f"{_sel_fl(('region_subregion', 'subregion'))}, {_sel_fl(('cuenca',))}, "
                    f"{_sel_fl(('dimension_fractal_2d', 'd2d_fractal'), 'DOUBLE PRECISION')}, "
                    f"{_sel_fl(('r2_ajuste', 'r2_fractal'), 'DOUBLE PRECISION')}, "
                    f"{_sel_fl(('lacunaridad_media', 'lacunaridad'), 'DOUBLE PRECISION')}, "
                    f"{_sel_fl(('orden_strahler_max', 'orden_strahler'), 'INTEGER')}, "
                    f"{_sel_fl(('relacion_bifurcacion_rb', 'rb_horton'), 'DOUBLE PRECISION')}, "
                    f"{_sel_fl(('latitud', 'lat'), 'DOUBLE PRECISION')}, "
                    f"{_sel_fl(('longitud', 'lon'), 'DOUBLE PRECISION')}, "
                    f"{_sel_fl(('fuente_captura', 'origen_coordenadas'))}, "
                    f"{_sel_fl(('observador',))}, {_sel_fl(('notas_campo', 'notas'))}, "
                    f"{_sel_fl(('fecha_creacion', 'fecha_registro', 'created_at'))}, "
                    f"{_sel_fl(('miniatura_b64', 'miniatura_base64', 'imagen_miniatura', 'thumb_b64', 'thumbnail_b64', 'imagen_b64', 'preview_b64', 'miniatura'))} "
                    f"FROM public.{TABLA_FICHAS_LAB} LIMIT :lim"
                )
                rows_fl = conn.execute(q_fl, {"lim": min(1500, int(limit_por_fuente))}).fetchall()
                for r in rows_fl:
                    tip_f = str(r[0] or "vegetacion").strip()
                    sub_f = str(r[1] or "arbol_completo").strip()
                    sala_f = resolver_sala_por_tipologia(tip_f)
                    tit_f = str(r[2] or "Muestra Laboratorio").strip()
                    d2_f = _clean_f(r[7])
                    mini_f = _normalizar_data_uri_imagen(r[18])
                    if mini_f:
                        conteo_fuentes["con_imagen"] += 1
                    sig_f = generar_signatura_bibliotecologica(
                        sala_codigo=sala_f,
                        subtipo=sub_f,
                        subregion=str(r[5] or ""),
                        municipio=str(r[4] or ""),
                        cod_nss3=_slug_corto(r[6] or tit_f, 6),
                        d2d=d2_f,
                    )
                    conteo_fuentes["fichas_lab"] += 1
                    registros.append({
                        "Origen_Catalogo": "Fichas Laboratorio",
                        "Signatura": sig_f,
                        "Sala": sala_f,
                        "Tipologia": SALAS_BIBLIOTECA[sala_f]["tipologia"],
                        "Subtipo": sub_f,
                        "Titulo": tit_f,
                        "Sesion": str(r[3] or "Laboratorio Fractal").strip(),
                        "Nivel_Unidad": "Muestra Campo/Lab",
                        "Subregion": str(r[5] or "").strip(),
                        "CAR": "",
                        "Municipio": str(r[4] or "").strip(),
                        "Comuna_Correg": "",
                        "Barrio_Vereda": "",
                        "AH": "",
                        "ZH": "",
                        "SZH": "",
                        "NSS1": "",
                        "NSS2": "",
                        "NSS3": str(r[6] or "").strip(),
                        "Cod_NSS3": _extraer_codigo_parentesis(str(r[6] or "")),
                        "Area_km2": None,
                        "D2D": d2_f,
                        "R2": _clean_f(r[8]),
                        "Lacunaridad": _clean_f(r[9]),
                        "Orden_Strahler": _clean_i(r[10]),
                        "Rb_Horton": _clean_f(r[11]),
                        "Dd_km_km2": None,
                        "Sinuosidad": None,
                        "Azimut_deg": None,
                        "Anisotropia_R": None,
                        "I_TMF": None,
                        "Melton": None,
                        "TWI_pct": None,
                        "SPI_pct": None,
                        "Bosque_pct": None,
                        "Urbano_pct": None,
                        "Fuente": str(r[14] or "Laboratorio").strip(),
                        "Resolucion_m": None,
                        "URL_Imagen": "",
                        "Miniatura_B64": mini_f,
                        "Lat": _clean_f(r[12]),
                        "Lon": _clean_f(r[13]),
                        "Observador": str(r[15] or "").strip(),
                        "Notas": str(r[16] or "").strip(),
                        "Fecha": str(r[17] or "")[:19],
                        "Tiene_Alerta_Riesgo": False,
                        "Multi_Amenaza": "",
                    })

        conteo_fuentes["ejemplares_unicos"] = (
            conteo_fuentes["biblioteca_sql"]
            + conteo_fuentes["matriz_maestra"]
            + conteo_fuentes["fichas_lab"]
        )
        df_cat = pd.DataFrame(registros)
        return df_cat, conteo_fuentes, None
    except Exception as exc:
        return pd.DataFrame(), conteo_fuentes, str(exc)


# ==============================================================================
# 6. EXPORTADORES DEL EXPEDIENTE TERRITORIAL Y CATÁLOGO (EXCEL + HTML -> PDF)
# ==============================================================================
def exportar_catalogo_biblioteca_excel_bytes(df_cat: pd.DataFrame, titulo_hoja: str = "Catalogo_Biblioteca") -> bytes:
    """Exporta un catálogo o expediente territorial filtrado de la Biblioteca a Excel (.xlsx)."""
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = titulo_hoja[:31]

    cols_ex = [c for c in df_cat.columns if c != "Miniatura_B64"]
    ws.append(cols_ex)
    fill_hdr = PatternFill(start_color="0F766E", end_color="0F766E", fill_type="solid")
    font_hdr = Font(color="FFFFFF", bold=True, size=10)
    for i in range(1, len(cols_ex) + 1):
        c = ws.cell(row=1, column=i)
        c.fill, c.font = fill_hdr, font_hdr
        c.alignment = Alignment(horizontal="center", wrap_text=True)

    for _, r in df_cat[cols_ex].iterrows():
        ws.append([None if pd.isna(v) else (float(v) if isinstance(v, (np.floating,)) else (int(v) if isinstance(v, (np.integer,)) else v)) for v in r.tolist()])

    ws.freeze_panes = "C2"
    for i, cname in enumerate(cols_ex, 1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(i)].width = 30 if cname in ("Signatura", "Titulo", "Notas") else 16

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def construir_cuaderno_expediente_html(
    df_exp: pd.DataFrame,
    titulo_expediente: str,
    subtitulo: str = "Expediente Territorial Multi-Tipología — Biblioteca de Alejandría SIHCLI-POTER",
) -> str:
    """Genera un Cuaderno de Expediente Territorial autocontenido HTML -> PDF con miniaturas."""
    fecha = datetime.now().strftime("%Y-%m-%d %H:%M")
    salas_presentes = df_exp["Sala"].value_counts().to_dict() if not df_exp.empty else {}
    chips = "".join(
        f"<span style='display:inline-block;margin:2px 6px 2px 0;padding:3px 9px;border-radius:999px;"
        f"background:{SALAS_BIBLIOTECA.get(s, {}).get('bg', '#f1f5f9')};"
        f"color:{SALAS_BIBLIOTECA.get(s, {}).get('color', '#0f172a')};border:1px solid #cbd5e1;"
        f"font-size:0.76rem;font-weight:700;'>{SALAS_BIBLIOTECA.get(s, {}).get('emoji', '📚')} {html.escape(str(s))}: {cnt:,}</span>"
        for s, cnt in salas_presentes.items()
    )

    trs = ""
    for _, r in df_exp.head(200).iterrows():
        s_inf = SALAS_BIBLIOTECA.get(str(r.get("Sala")), {})
        col_s = s_inf.get("color", "#0f766e")
        mini = str(r.get("Miniatura_B64") or "")
        img_td = (
            f"<img src='{mini}' style='width:68px;height:52px;object-fit:contain;border-radius:4px;border:1px solid #cbd5e1;background:#f8fafc;' />"
            if mini.startswith("data:image/")
            else "<span style='color:#94a3b8;font-size:0.70rem;'>Registro SQL</span>"
        )
        d2_s = f"{float(r['D2D']):.3f}" if pd.notna(r.get("D2D")) else "—"
        itmf_s = f"{float(r['I_TMF']):.1f}" if pd.notna(r.get("I_TMF")) else "—"
        mel_s = f"{float(r['Melton']):.3f}" if pd.notna(r.get("Melton")) else "—"
        trs += (
            f"<tr>"
            f"<td>{img_td}</td>"
            f"<td style='font-family:monospace;font-size:0.69rem;font-weight:700;color:{col_s};'>{html.escape(str(r.get('Signatura', '')))}</td>"
            f"<td><b>{html.escape(str(r.get('Titulo', '')))}</b><br><span style='color:#475569;font-size:0.70rem;'>{html.escape(str(r.get('Sala', '')))} · {html.escape(str(r.get('Subtipo', '')))} · {html.escape(str(r.get('Sesion', '')))}</span></td>"
            f"<td>{html.escape(str(r.get('Municipio') or r.get('Subregion') or r.get('Nivel_Unidad') or ''))}<br><span style='color:#64748b;font-size:0.69rem;'>{html.escape(str(r.get('SZH') or r.get('Cod_NSS3') or ''))}</span></td>"
            f"<td><b>{d2_s}</b></td>"
            f"<td>{itmf_s}</td>"
            f"<td>{mel_s}</td>"
            f"<td style='font-size:0.71rem;'>{html.escape(str(r.get('Notas', ''))[:140])}</td>"
            f"</tr>"
        )

    return f"""<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="utf-8" />
<title>{html.escape(titulo_expediente)} — Biblioteca de Alejandría</title>
<style>
  @page {{ size: A4 landscape; margin: 12mm; }}
  body {{ font-family: 'Segoe UI', Arial, sans-serif; color: #0f172a; margin: 0; padding: 18px; background: #f8fafc; }}
  .sheet {{ background: #fff; padding: 20px 24px; border-radius: 10px; box-shadow: 0 2px 10px rgba(15,23,42,0.08); }}
  h1 {{ margin: 0; font-size: 1.32rem; color: #0f172a; }}
  .sub {{ font-size: 0.84rem; color: #475569; margin: 4px 0 10px 0; }}
  .chips {{ margin-bottom: 12px; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 0.74rem; }}
  th, td {{ border: 1px solid #cbd5e1; padding: 5px 6px; text-align: left; vertical-align: middle; }}
  th {{ background: #0f766e; color: #fff; font-weight: 700; }}
  tr:nth-child(even) {{ background: #f8fafc; }}
  .btn {{ background: #0f766e; color: #fff; border: none; padding: 7px 14px; border-radius: 6px; cursor: pointer; font-weight: 600; margin-bottom: 10px; }}
  @media print {{ body {{ background: #fff; padding: 0; }} .sheet {{ box-shadow: none; padding: 0; }} .btn {{ display: none; }} }}
</style>
</head>
<body>
<div class="sheet">
  <button class="btn" onclick="window.print()">🖨️ Imprimir / Guardar PDF</button>
  <h1>🏛️ {html.escape(titulo_expediente)}</h1>
  <div class="sub">{html.escape(subtitulo)} · {len(df_exp):,} ejemplares catalogados · {html.escape(fecha)}</div>
  <div class="chips">{chips}</div>
  <table>
    <thead><tr><th>Vista</th><th>Signatura Topográfica</th><th>Ejemplar / Sala / Colección</th><th>Unidad / IDEAM</th><th>D₂D</th><th>I_TMF</th><th>Melton</th><th>Notas / Diagnóstico</th></tr></thead>
    <tbody>{trs}</tbody>
  </table>
</div>
</body>
</html>"""


if __name__ == "__main__":
    print("Ejecutando autodiagnóstico de fractal_library_db.py (Fase 7A — Biblioteca de Alejandría)...")
    ddl = obtener_ddl_biblioteca_sql("extensions")
    assert "CREATE TABLE IF NOT EXISTS public.fractaloteca_biblioteca" in ddl
    assert len(SALAS_BIBLIOTECA) == 9 and "900 · RIE" in SALAS_BIBLIOTECA

    sig1 = generar_signatura_bibliotecologica("100 · HID", "red_d8", "Oriente", "Guarne", "2308-01-04-24", 1.224)
    sig2 = generar_signatura_bibliotecologica("900 · RIE", "avenida_torrencial", "Valle de Aburra", "Medellin", "2701-01-29", 1.48, "A1B2")
    print(f"  [Signaturas] {sig1} | {sig2}")
    assert sig1 == "FRAC·100.D8·ORI-GUA·2308-01-04-24·D1.22"
    assert sig2.startswith("FRAC·900.TOR·VAL-MED·2701-01-29·D1.48·A1B2")

    # Probar compresor de miniaturas
    im_test = Image.fromarray(np.full((480, 640, 3), 120, dtype=np.uint8))
    b_im = io.BytesIO()
    im_test.save(b_im, format="PNG")
    mini = comprimir_miniatura_b64(b_im.getvalue())
    assert mini is not None and mini.startswith("data:image/jpeg;base64,") and len(mini) < 15000
    print(f"  [Miniatura] OK ({len(mini):,} chars base64)")

    # Probar exportadores Excel + Cuaderno HTML
    df_demo = pd.DataFrame([{
        "Origen_Catalogo": "Biblioteca Archivada", "Signatura": sig1, "Sala": "100 · HID",
        "Tipologia": "hidrologia", "Subtipo": "red_d8", "Titulo": "Red D8 — Q. La Honda",
        "Sesion": "Oriente 2026", "Nivel_Unidad": "cuenca_nss3_unica", "Subregion": "Oriente",
        "CAR": "Cornare", "Municipio": "Guarne", "Comuna_Correg": "", "Barrio_Vereda": "",
        "AH": "Magdalena-Cauca", "ZH": "Nechí", "SZH": "Río Negro", "NSS1": "R. Negro",
        "NSS2": "Q. La Mosca", "NSS3": "Q. La Honda", "Cod_NSS3": "2308-01-04-24",
        "Area_km2": 23.86, "D2D": 1.224, "I_TMF": 52.1, "Melton": 0.129,
        "Miniatura_B64": mini, "Notas": "Moderada",
    }])
    xl = exportar_catalogo_biblioteca_excel_bytes(df_demo)
    ht = construir_cuaderno_expediente_html(df_demo, "Expediente Guarne / Q. La Honda")
    assert len(xl) > 3500 and "FRAC·100.D8" in ht
    print(f"  [Exports] Excel={len(xl):,} bytes | Cuaderno HTML={len(ht):,} chars OK")
    print("Autodiagnóstico Fase 7A (DB) completado con éxito.")
