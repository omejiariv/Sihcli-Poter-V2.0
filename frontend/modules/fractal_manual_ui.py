# frontend/modules/fractal_manual_ui.py
"""
Manual Interactivo y Taller Guiado (8 Pasos) del Ecosistema Fractal SIHCLI-POTER
("La Biblioteca de Alejandría" — Fases 1 a 7D Completas).

Documenta de forma ejecutiva, didáctica y operativa los 7 módulos y todas las fases:
  - Fases 1–5 : Laboratorio Multitipología, Calibración Física, Explorador PostGIS,
                Atlas Comparativo y Cuadernos de Sesión.
  - Fases 6A–6C: Hidromorfología Integrada 2×2 (Calles OSM · Geología · Drenaje D8
                 Horton–Strahler exacto · Red Real TWI/SPI), Visor Folium 4 Capas y
                 Matriz Maestra Multi-Cuenca (`public.matriz_maestra_fractal` + Vista GIS).
  - Fase 6D   : Modelación Hidrológica en Redes Antropizadas (Tc natural vs. urbano,
                curvas IDF multi-red IDEAM/SIATA/EPM/ISAGEN/PIRAGUA, Q_max Tr=2–100,
                GIUH Fractal, Bulking Factor y sensibilidad AMC I/II/III).
  - Fase 6E   : Portafolio Prescriptivo de Infraestructura Arcoíris (Verde SbN, Azul
                SUDS, Híbrida SbE, Gris Estratégica y Amarilla Gobernanza/SATC).
  - Fase 7A   : Biblioteca de Alejandría — Clasificación Decimal de Doble Eje
                (9 Salas `100 · HID` a `900 · RIE` × Árbol Administrativo e IDEAM)
                con autoclasificación espacial PostGIS y signaturas `FRAC·...`.
  - Fase 7B   : Enrutador Automático Multi-Fuente (GeoMedellín LiDAR / AMVA / DEM Local /
                FABDEM / MERIT), Publicador Masivo de Láminas HD (.zip + Storage) y
                Correspondencia Fractal de Coberturas del Suelo (`Cob2026` → Sala `500 · PAI`).
  - Fase 7C   : Módulo Geo-Fractal y Eventos Extremos (Empinamiento $k_{sn}$, Knickpoints,
                Espectro Multifractal Cóncavo $f(\alpha)$ en cajas ≥50%, Ley de Malamud $\beta$
                y Correlación/Discordancias con Geología SGC parcial o total).
  - Fase 7D   : Módulo Hidro-Subterráneo (Humedales y Criptohumedales `HAND + TWI`,
                Potencial de Acuíferos `GWP` con lineamientos estructurales, Manantiales
                Candidatos y Receta Google Earth Engine MNDWI/NDMI/Sentinel-1).

Expone `render_manual_y_taller(on_cargar_patron_fn=None, on_cambiar_vista_fn=None)`
retrocompatible con `frontend/modules/fractal_ui.py` y un generador de Manual
Imprimible autocontenido HTML → PDF (`construir_manual_ecosistema_html`).
"""

from __future__ import annotations

import html
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional

import pandas as pd

try:
    from modules import fractal_library_db as flib
except ImportError:
    try:
        import fractal_library_db as flib
    except ImportError:
        flib = None


# ==============================================================================
# 1. CATÁLOGO ESTRUCTURADO DE FASES Y PASOS DEL TALLER
# ==============================================================================
RESUMEN_FASES_ECOSISTEMA: List[Dict[str, str]] = [
    {
        "Fase": "Fases 1–5",
        "Nombre": "Laboratorio Fractal Multitipología y Fractaloteca Base",
        "Vista": "🔬 Laboratorio de Análisis · 🗂️ Explorador · 📊 Atlas · 📓 Cuadernos",
        "Modulos": "fractal_engine.py · fractal_taxonomy.py · fractal_db.py · fractal_exporter.py",
        "Entregables": "D₂D, R², Lacunaridad Λ, Horton–Strahler, Rosa de orientaciones, GeoJSON/GraphML/ZIP y Cuadernos.",
    },
    {
        "Fase": "Fases 6A–6C",
        "Nombre": "Hidromorfología Integrada 2×2, Torrencialidad y Matriz Maestra",
        "Vista": "⚡ Redes, Torrencialidad y Matriz Maestra",
        "Modulos": "fractal_hydro_risk.py · fractal_matriz_db.py · fractal_aleph_ingest.py",
        "Entregables": "Panel 2×2 (320 px + HD), Visor Folium con 4 capas activables, Ct/Melton/I_TMF, 2,667+ unidades en Supabase y Vista Poligonal GIS para QGIS.",
    },
    {
        "Fase": "Fase 6D",
        "Nombre": "Modelación Hidrológica en Redes Antropizadas (Q_max y Tc)",
        "Vista": "⚡ Redes → 🌧️ Modelación Q_max y Tc",
        "Modulos": "fractal_hydro_runoff.py",
        "Entregables": "Tc natural vs. antropizado, conexión multi-red (IDEAM/SIATA/EPM/ISAGEN/PIRAGUA), SCS-CN + Racional + GIUH Fractal, Bulking Factor, AMC I/II/III e hidrogramas Q(t).",
    },
    {
        "Fase": "Fase 6E",
        "Nombre": "Portafolio Prescriptivo de Infraestructura Arcoíris",
        "Vista": "⚡ Redes → 🌈 Portafolio Arcoíris",
        "Modulos": "fractal_rainbow_portfolio.py",
        "Entregables": "Diagnóstico multi-amenaza (Torrencialidad, Inundación, Sequía), 15 soluciones en 5 familias (Verde/Azul/Híbrida/Gris/Amarilla), metas físicas y Ficha HTML→PDF.",
    },
    {
        "Fase": "Fase 7A",
        "Nombre": "Biblioteca de Alejandría (Clasificación Decimal Doble Eje)",
        "Vista": "🏛️ Biblioteca de Alejandría (Salas · Árbol · Sala 900 · Archivar)",
        "Modulos": "fractal_library_db.py · fractal_library_ui.py",
        "Entregables": "9 Salas (100·HID a 900·RIE), Signaturas FRAC·..., autoclasificador PostGIS (Admin + IDEAM AH→NSS3), archivado 1-clic y Expedientes Territoriales.",
    },
    {
        "Fase": "Fase 7B",
        "Nombre": "Publicador Masivo de Redes HD, Enrutador Multi-Fuente y Fractales Cob2026",
        "Vista": "🏛️ Biblioteca → 🏭 Generador de Redes · 🗺️ Fractales Cob2026",
        "Modulos": "fractal_batch_publisher.py",
        "Entregables": "Cascada de fuentes (GeoMedellín/AMVA/DEM Local/FABDEM/MERIT), lotes de láminas PNG HD (.zip + Storage) y firmas D₂D/D_borde/Λ de coberturas Cob2026 (Sala 500·PAI).",
    },
    {
        "Fase": "Fase 7C",
        "Nombre": "Geo-Fractal, Discordancias SGC y Firmas de Eventos Extremos",
        "Vista": "🏛️ Biblioteca → 🪨 Geo-Fractal y Extremos (7C)",
        "Modulos": "fractal_geo_extremes.py",
        "Entregables": "Empinamiento k_sn, perfil longitudinal, knickpoints, espectro multifractal cóncavo f(α) (cajas ≥50%, q∈[-2,4]), ley Malamud β, I_EXT y discordancias morfo-litológicas.",
    },
    {
        "Fase": "Fase 7D",
        "Nombre": "Humedales (HAND + TWI) y Potencial de Acuíferos (GWP)",
        "Vista": "🏛️ Biblioteca → 💧 Humedales y Acuíferos (7D)",
        "Modulos": "fractal_hydro_groundwater.py",
        "Entregables": "HAND exacto O(N), humedales y criptohumedales riparios, Índice AHP GWP (lineamientos + 1/Dd + pendiente + TWI + Cob2026), manantiales candidatos y receta GEE.",
    },
]

PASOS_TALLER_8: List[Dict[str, Any]] = [
    {
        "num": 1,
        "titulo": "Paso 1 · Seleccionar Territorio en El Aleph y Calibrar en el Laboratorio",
        "vista_destino": "🔬 Laboratorio de Análisis",
        "badge": "Fases 1–5",
        "color": "#0f766e",
        "objetivo": "Elegir cualquier unidad territorial (Cuenca NSS3, Municipio, Subregión, CAR, Vereda o Barrio) y analizar una muestra fotográfica, satelital o patrón de calibración.",
        "acciones": [
            "En la barra lateral izquierda (**El Aleph**), selecciona la escala y la unidad de interés (p. ej. `Cuencas Hidrográficas → NSS3 → Q. La Honda` o `Municipal → MEDELLIN`).",
            "En **🔬 Laboratorio de Análisis**, carga una fotografía de campo (con o sin EXIF GPS), un recorte satelital o uno de los **patrones de calibración** rápidos.",
            "Selecciona la tipología adecuada (Vegetación, Hidrología, Urbano, Relieve, Paisaje, etc.), calibra su escala física real (`mm`, `cm`, `m` o `km`) y guarda la ficha en PostGIS (su miniatura aparecerá automáticamente en la Biblioteca).",
        ],
        "tip": "Usa los botones de patrones rápidos abajo para probar el motor fractal en menos de 10 segundos sin necesidad de subir archivos.",
    },
    {
        "num": 2,
        "titulo": "Paso 2 · Descomponer la Red Real 2×2 y Evaluar Torrencialidad (I_TMF)",
        "vista_destino": "⚡ Redes, Torrencialidad y Matriz Maestra",
        "badge": "Fases 6A–6B",
        "color": "#0284c7",
        "objetivo": "Separar Calles OSM, Geología, Drenaje D8 (Horton–Strahler exacto) y Red Real Integrada (TWI/SPI) con sentido exacto del agua.",
        "acciones": [
            "Abre **⚡ Redes, Torrencialidad y Matriz Maestra → 🗺️ Mapas 2×2 y Torrencialidad** y pulsa **🚀 Generar 4 Mapas y Riesgo**.",
            "Revisa la caja de interpretación automática de **$I_{TMF}$**, **Coeficiente $C_t$** y **Número de Melton ($M$)** (`≥ 0.30` = susceptibilidad a flujos de detritos).",
            "Inspecciona las 4 tarjetas compactas (`320 px`), ábrelas con **🔍 Pantalla Completa** o activa/desactiva las 4 capas directamente en el **Visor Folium** inferior.",
            "Despliega **🏛️ Archivar estas 4 capas en la Biblioteca** para guardar con 1 clic las láminas en las Salas `100 · HID`, `200 · URB`, `400 · GEO` y `900 · RIE`.",
        ],
        "tip": "Para escala local usa resolución `384–512 px`; para escala departamental (Antioquia hasta Orden 6 de Horton) usa `1024 px` + `Umbral cabecera 2.0–3.5 km²`.",
    },
    {
        "num": 3,
        "titulo": "Paso 3 · Modelar Caudales Máximos (Q_max) y Tc en Redes Antropizadas",
        "vista_destino": "⚡ Redes, Torrencialidad y Matriz Maestra",
        "badge": "Fase 6D",
        "color": "#ea580c",
        "objetivo": "Cuantificar el acortamiento de $T_c$ por calles/impermeabilización y simular tormentas ($T_r = 2\\text{–}100$ años) calibradas a la estación más cercana de tu red regional.",
        "acciones": [
            "Pasa a la pestaña **🌧️ Modelación Q_max y Tc (Fase 6D)**.",
            "Deja activo **📡 Estación más cercana (Red Regional: IDEAM · SIATA · EPM · ISAGEN · PIRAGUA)** para vincular en vivo tu base de estaciones en Supabase (puedes filtrar por entidad).",
            "Prueba el escenario climático (`SSP2-4.5 +20%`, `La Niña +15%`) y ajusta los sliders **🔵 SUDS (%)** y **🟢 Restauración SbN (%)** para ver en vivo la amortiguación sobre el hidrograma $Q(t)$.",
            "Lee la **Caja de Diagnóstico y Sensibilidad AMC I / II / III**, que compara automáticamente suelo seco, normal y saturado (y activa *Bulking Factor* si $M \\ge 0.22$).",
        ],
        "tip": "En microcuencas urbanas empinadas (`≤ 25 km²`), el ensamble integra SCS–CN + Racional Modificado + GIUH Fractal alimentado con $R_b$ real de D8.",
    },
    {
        "num": 4,
        "titulo": "Paso 4 · Prescribir el Portafolio de Infraestructura Arcoíris",
        "vista_destino": "⚡ Redes, Torrencialidad y Matriz Maestra",
        "badge": "Fase 6E",
        "color": "#15803d",
        "objetivo": "Traducir todos los diagnósticos físicos e hidrológicos en un portafolio priorizado de 15 soluciones (Verde, Azul, Híbrida, Gris y Amarilla) con metas físicas.",
        "acciones": [
            "Abre **🌈 Portafolio Arcoíris (Fase 6E)** para revisar el perfil multi-amenaza (**Torrencialidad**, **Inundación** y **Sequía**) y la **Síntesis Ejecutiva Integrada**.",
            "Analiza el **Mix Arcoíris Recomendado**: en cuencas rurales domina **🟢 Verde (SbN)** + **🟡 Amarilla (SATC/PSA)**; en microcuencas urbanas asciende **🔵 Azul (SUDS)** + **🟣 Híbrida** + **⚫ Gris**.",
            "Filtra por amenaza o color y descarga el **Excel (.xlsx)** o la **Ficha Ejecutiva Arcoíris (HTML → PDF)** lista para comités técnicos y juntas directivas.",
        ],
        "tip": "La Síntesis Ejecutiva queda incrustada automáticamente dentro del reporte HTML → PDF.",
    },
    {
        "num": 5,
        "titulo": "Paso 5 · Construir la Matriz Maestra Multi-Cuenca y Conectar QGIS",
        "vista_destino": "⚡ Redes, Torrencialidad y Matriz Maestra",
        "badge": "Fase 6C",
        "color": "#0f766e",
        "objetivo": "Escalar el análisis a cientos o miles de unidades (NSS3, Municipios, Barrios, Veredas) acumulando resultados en Supabase PostGIS.",
        "acciones": [
            "En **📊 Matriz Maestra Multi-Cuenca**, elige el catálogo (`public.cuencas` o `public.territorio_unidades`), selecciona **⏭️ Solo pendientes** y ejecuta lotes incrementales con guardado automático cada 10 unidades.",
            "En **🗄️ Tabla SQL Acumulada**, audita la completitud del selector, visualiza el **Mapa Poligonal Temático Departamental** y descarga GeoJSON Full-Res o conecta **QGIS** en vivo a `public.vw_matriz_maestra_fractal_geom`.",
        ],
        "tip": "Las claves compuestas `cuenca_nss3_unica` (`Nombre (Código IDEAM)`) evitan colisiones entre quebradas homónimas como *Q. La Esperanza* o *SN*.",
    },
    {
        "num": 6,
        "titulo": "Paso 6 · Navegar la Biblioteca de Alejandría, Publicar Láminas HD y Cob2026",
        "vista_destino": "🏛️ Biblioteca de Alejandría",
        "badge": "Fases 7A–7B",
        "color": "#6366f1",
        "objetivo": "Explorar el catálogo clasificado en 9 Salas (`100–900`) y doble rama (Administrativa + IDEAM), generar lotes de imágenes HD de redes y calcular firmas fractales de `Cob2026`.",
        "acciones": [
            "Entra a **🏛️ Biblioteca de Alejandría**: recorre las **9 Salas** (incluida la **⚠️ Sala `900 · RIE`**), o navega en cascada por **🌳 Árbol Territorial e IDEAM** para emitir un **Cuaderno de Expediente Territorial**.",
            "En **🏭 Generador de Redes (7B)**, revisa el **Enrutador Multi-Fuente** (GeoMedellín/AMVA/DEM Local/FABDEM/MERIT) y publica lotes de láminas PNG HD (carga resiliente SSL en 2 etapas + descarga `.zip`).",
            "En **🗺️ Fractales Cob2026 (7B)**, calcula $D_{2D}$, $D_{\\text{borde}}$ y Lacunaridad $\\Lambda$ para Bosques, Pastos, Cultivos, Minería, Urbano y Agua, y archiva en 1 clic en la **Sala `500 · PAI`**.",
        ],
        "tip": "En **📥 Archivar y Autoclasificar**, introduce cualquier coordenada y pulsa `🧭 Autoclasificar Coordenada en PostGIS` para obtener toda su ruta Administrativa e IDEAM.",
    },
    {
        "num": 7,
        "titulo": "Paso 7 · Detectar Eventos Extremos (k_sn, Δα, β) y Discordancias Geológicas",
        "vista_destino": "🏛️ Biblioteca de Alejandría",
        "badge": "Fase 7C",
        "color": "#b45309",
        "objetivo": "Identificar rupturas tectónicas/erosivas en el cauce, evaluar multifractalidad energética y detectar zonas donde la red contradice la geología SGC.",
        "acciones": [
            "Abre **🪨 Geo-Fractal y Extremos (7C)** dentro de la Biblioteca de Alejandría.",
            "Ejecuta en modo **🏔️ Solo DEM** (o sube tu capa geológica SGC, aunque cubra parcialmente la cuenca).",
            "Analiza los **knickpoints** en el perfil longitudinal $Z$ vs. $k_{sn}$, verifica la campana cóncava del **Espectro Multifractal $f(\\alpha)$** (cajas interiores $\\ge 50\\%$, $q \\in [-2, 4]$) y revisa la tabla de **Discordancias Morfo-Litológicas**.",
        ],
        "tip": "Un knickpoint alejado >150 m de un contacto litológico o alta densidad de lineamientos en roca plutónica masiva señala posibles fallas ocultas o fracturamiento local.",
    },
    {
        "num": 8,
        "titulo": "Paso 8 · Cartografiar Humedales (HAND + TWI) y Potencial de Acuíferos (GWP)",
        "vista_destino": "🏛️ Biblioteca de Alejandría",
        "badge": "Fase 7D",
        "color": "#1d4ed8",
        "objetivo": "Delimitar humedales, criptohumedales riparios, zonas prioritarias de recarga acuífera y manantiales candidatos para orientar PSA y conservación.",
        "acciones": [
            "Abre **💧 Humedales y Acuíferos (7D)** y pulsa **🚀 Analizar Humedales y Acuíferos**.",
            "Inspecciona el **Mapa HAND + Humedales/Criptohumedales** y el **Mapa GWP + Lineamientos + Manantiales** (y combínalos en el visor interactivo Folium).",
            "Copia la **Receta Google Earth Engine** (`MNDWI + NDMI en Estiaje/El Niño + Sentinel-1`) para contrastar la persistencia de humedad satelital y archiva en 1 clic en `100 · HID` y `400 · GEO`.",
        ],
        "tip": "Las zonas con `GWP ≥ 65` sobre intersecciones de lineamientos y bosque natural son prioridad máxima para esquemas PSA y Fondos de Agua.",
    },
]


def _obtener_patrones_demo_seguro() -> Dict[str, Dict[str, Any]]:
    """Lee `PATRONES_DEMO` dinámicamente desde `modules.fractal_ui` sin acoplamiento duro."""
    try:
        from modules.fractal_ui import PATRONES_DEMO
        if isinstance(PATRONES_DEMO, dict) and PATRONES_DEMO:
            return PATRONES_DEMO
    except Exception:
        pass
    return {}


# ==============================================================================
# 2. MANUAL IMPRIMIBLE AUTOCONTENIDO (HTML → PDF CON @MEDIA PRINT)
# ==============================================================================
def construir_manual_ecosistema_html() -> str:
    """Genera el Manual Técnico y Guía Operativa completa (Fases 1–7D) en HTML imprimible a PDF."""
    fecha = datetime.now().strftime("%Y-%m-%d %H:%M")

    filas_fases = "".join(
        f"<tr><td><b>{html.escape(f['Fase'])}</b></td>"
        f"<td><b>{html.escape(f['Nombre'])}</b><br><span style='color:#475569;font-size:0.72rem;'>{html.escape(f['Vista'])}</span></td>"
        f"<td style='font-family:monospace;font-size:0.71rem;'>{html.escape(f['Modulos'])}</td>"
        f"<td>{html.escape(f['Entregables'])}</td></tr>"
        for f in RESUMEN_FASES_ECOSISTEMA
    )

    filas_salas = ""
    if flib is not None and hasattr(flib, "SALAS_BIBLIOTECA"):
        for s_cod, info in flib.SALAS_BIBLIOTECA.items():
            subs = ", ".join(f"{v[0]} ({v[1]})" for v in info["subtipos"].values())
            filas_salas += (
                f"<tr><td style='font-weight:700;color:{info['color']};'>{info['emoji']} {html.escape(s_cod)}</td>"
                f"<td><b>{html.escape(info['nombre'])}</b></td>"
                f"<td>{html.escape(info['descripcion'])}</td>"
                f"<td style='font-size:0.72rem;'>{html.escape(subs)}</td></tr>"
            )

    bloques_pasos = ""
    for p in PASOS_TALLER_8:
        lis = "".join(f"<li>{html.escape(a.replace('**', ''))}</li>" for a in p["acciones"])
        bloques_pasos += (
            f"<div style='border:1px solid #cbd5e1;border-left:4px solid {p['color']};border-radius:8px;"
            f"padding:9px 13px;margin-bottom:9px;page-break-inside:avoid;'>"
            f"<div style='font-weight:700;color:#0f172a;font-size:0.86rem;'>{html.escape(p['titulo'])} "
            f"<span style='font-size:0.72rem;color:{p['color']};'>[{html.escape(p['badge'])}]</span></div>"
            f"<div style='font-size:0.78rem;color:#475569;margin:3px 0 4px 0;'>{html.escape(p['objetivo'])}</div>"
            f"<ul style='margin:0;padding-left:18px;font-size:0.76rem;color:#1e293b;line-height:1.45;'>{lis}</ul>"
            f"</div>"
        )

    return f"""<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="utf-8" />
<title>Manual Técnico y Taller — Ecosistema Fractal SIHCLI-POTER (Fases 1–7D)</title>
<style>
  @page {{ size: A4 portrait; margin: 14mm; }}
  body {{ font-family: 'Segoe UI', Arial, sans-serif; color: #0f172a; margin: 0; padding: 18px; background: #f8fafc; }}
  .doc {{ max-width: 960px; margin: 0 auto; background: #fff; padding: 24px 28px; border-radius: 10px; box-shadow: 0 2px 10px rgba(15,23,42,0.08); }}
  h1 {{ margin: 0; font-size: 1.45rem; color: #0f172a; }}
  h2 {{ margin: 20px 0 8px 0; font-size: 1.08rem; color: #0f766e; border-bottom: 2px solid #ccfbf1; padding-bottom: 3px; }}
  .sub {{ font-size: 0.84rem; color: #475569; margin: 4px 0 14px 0; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 0.75rem; margin-bottom: 12px; }}
  th, td {{ border: 1px solid #cbd5e1; padding: 6px 7px; text-align: left; vertical-align: top; }}
  th {{ background: #0f766e; color: #fff; font-weight: 700; }}
  tr:nth-child(even) {{ background: #f8fafc; }}
  .formula-box {{ background: #f8fafc; border: 1px solid #cbd5e1; border-left: 4px solid #0284c7; border-radius: 8px; padding: 10px 14px; font-size: 0.78rem; line-height: 1.55; margin-bottom: 10px; }}
  .btn {{ background: #0f766e; color: #fff; border: none; padding: 8px 16px; border-radius: 6px; cursor: pointer; font-weight: 600; margin-bottom: 12px; }}
  @media print {{ body {{ background: #fff; padding: 0; }} .doc {{ box-shadow: none; padding: 0; max-width: none; }} .btn {{ display: none; }} }}
</style>
</head>
<body>
<div class="doc">
  <button class="btn" onclick="window.print()">🖨️ Imprimir / Guardar PDF</button>
  <h1>🏛️ Manual Técnico y Taller Guiado — Ecosistema Fractal SIHCLI-POTER</h1>
  <div class="sub">La Biblioteca de Alejandría · Morfometría Fractal, Hidromorfología Antropizada, Portafolio Arcoíris, Geo-Fractal y Acuíferos (Fases 1–7D) · Generado {html.escape(fecha)}</div>

  <h2>1. Arquitectura Completa del Ecosistema (Fases 1 a 7D)</h2>
  <table>
    <thead><tr><th>Fase</th><th>Alcance y Vista en la App</th><th>Módulos Python</th><th>Entregables Principales</th></tr></thead>
    <tbody>{filas_fases}</tbody>
  </table>

  <h2>2. Taller Operativo en 8 Pasos</h2>
  {bloques_pasos}

  <h2>3. Síntesis de Formulación Científica y Umbrales Clave</h2>
  <div class="formula-box">
    <b>• Dimensión Fractal y Lacunaridad:</b> D₂D = lim [-ln N(ε) / ln ε] (Box-Counting log-log) · Λ(ε) = 1 + Var(M)/E[M]².<br>
    <b>• Torrencialidad y Morfometría D8:</b> Ct = D₁ · Dd = (N₁/A)·(L_tot/A) · Melton M = (Z_max - Z_min)_km / √A_km² (M ≥ 0.30 = flujos de detritos) · TWI = ln(a / (tan β + 0.005)) · SPI = ln(a · tan β + 1) · I_TMF ∈ [0, 100].<br>
    <b>• Hidrología Antropizada (Fase 6D):</b> Tc_antrop = Tc_nat · k_urb (impermeabilización + densidad/pendiente vial OSM) · Pe = (P - 0.2S)² / (P + 0.8S) con S = 25400/CN - 254 (AMC I/II/III) · Ensamble Q_max (SCS-CN + Racional + GIUH Fractal) · Bulking Q_torr = f_b · Q_liq.<br>
    <b>• Geo-Fractal y Eventos Extremos (Fase 7C):</b> k_sn = S · A^(θ_ref) (θ_ref = 0.45) · Espectro Multifractal Chhabra–Jensen f(α) en cajas interiores anidadas (ocupación ≥ 50%, q ∈ [-2, 4], D₀ ≥ D₁ ≥ D₂) · Ley Malamud p(A) ∝ A^(-β) (extremos ≈ 2.3–2.5).<br>
    <b>• Humedales y Acuíferos (Fase 7D):</b> HAND = Z_celda - Z_drenaje_D8 (Humedales: HAND ≤ 2.5 m + TWI alto + Pend ≤ 6%) · GWP AHP = 30% Lineamientos + 25% (1/Dd) + 20% Pendiente inversa + 15% Suelo Esponja Cob2026 + 10% TWI.
  </div>

  <h2>4. Sistema de Clasificación Decimal de Doble Eje (Salas 100–900)</h2>
  <div class="sub">Signatura topográfica oficial: <code>FRAC · SALA.SUB · SUBREG-MPIO · COD_IDEAM · D2D</code> — Autoclasificación espacial PostGIS (ST_Intersects contra <code>public.territorio_unidades</code> y <code>public.cuencas</code>).</div>
  <table>
    <thead><tr><th>Código Sala</th><th>Nombre</th><th>Descripción</th><th>Sub-colecciones</th></tr></thead>
    <tbody>{filas_salas}</tbody>
  </table>
</div>
</body>
</html>"""


# ==============================================================================
# 3. INTERFAZ STREAMLIT — 📚 MANUAL Y TALLER (8 PASOS)
# ==============================================================================
def render_manual_y_taller(
    on_cargar_patron_fn: Optional[Callable[[str], None]] = None,
    on_cambiar_vista_fn: Optional[Callable[[str], None]] = None,
) -> None:
    """Renderiza el Manual Técnico Interactivo y Taller Guiado de las Fases 1–7D."""
    import streamlit as st

    st.subheader("📚 Manual Técnico y Taller Guiado (8 Pasos) — Ecosistema Fractal Fases 1–7D")
    st.caption(
        "Guía completa de **SIHCLI-POTER · La Biblioteca de Alejandría**: cubre desde el análisis fractal de una hoja "
        "o cuenca hasta la modelación hidrológica antropizada (**Fase 6D**), el Portafolio Arcoíris (**Fase 6E**), "
        "la Clasificación Bibliotecológica de Doble Eje (**Fases 7A–7B**), el módulo Geo-Fractal y Eventos Extremos "
        "(**Fase 7C**) y la cartografía de Humedales y Acuíferos (**Fase 7D**)."
    )

    # Barra de accesos rápidos directos a las vistas del ecosistema
    if on_cambiar_vista_fn is not None:
        q1, q2, q3, q4, q5 = st.columns(5)
        q1.button(
            "🔬 Ir al Laboratorio",
            key="fman_go_lab",
            on_click=on_cambiar_vista_fn,
            args=("🔬 Laboratorio de Análisis",),
            width="stretch",
        )
        q2.button(
            "⚡ Hidrorriesgo 6A–6E",
            key="fman_go_hr",
            on_click=on_cambiar_vista_fn,
            args=("⚡ Redes, Torrencialidad y Matriz Maestra",),
            width="stretch",
        )
        q3.button(
            "🏛️ Biblioteca 7A–7D",
            key="fman_go_bib",
            on_click=on_cambiar_vista_fn,
            args=("🏛️ Biblioteca de Alejandría",),
            type="primary",
            width="stretch",
        )
        q4.button(
            "🗂️ Explorador PostGIS",
            key="fman_go_exp",
            on_click=on_cambiar_vista_fn,
            args=("🗂️ Explorador Fractaloteca",),
            width="stretch",
        )
        q5.button(
            "📊 Atlas Comparativo",
            key="fman_go_atlas",
            on_click=on_cambiar_vista_fn,
            args=("📊 Atlas Comparativo",),
            width="stretch",
        )

    t_eco, t_taller, t_form, t_bib, t_pdf = st.tabs([
        "🗺️ Mapa del Ecosistema (Fases 1–7D)",
        "🧭 Taller Guiado (8 Pasos)",
        "📐 Formulario Científico e Índices",
        "🏛️ Biblioteca, Signaturas y QGIS",
        "🖨️ Manual Imprimible (PDF)",
    ])

    # ==========================================================================
    # TAB 1: MAPA DEL ECOSISTEMA COMPLETO (FASES 1–7D)
    # ==========================================================================
    with t_eco:
        st.markdown("#### 🗺️ Arquitectura Integral de 7 Fases Operativas")
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("🏛️ Salas Tipológicas", "9 Salas", "100·HID → 900·RIE")
        c2.metric("⚙️ Fases Integradas", "Fases 1 – 7D", "100% operativas")
        c3.metric("🌈 Familias Arcoíris", "5 Colores", "15 soluciones priorizadas")
        c4.metric("📡 Redes Climáticas", "Multi-Red SQL", "IDEAM·SIATA·EPM·ISAGEN·PIRAGUA")

        st.dataframe(pd.DataFrame(RESUMEN_FASES_ECOSISTEMA), width="stretch", hide_index=True)

        st.markdown(
            """
            <div style="border:1px solid #cbd5e1;border-left:5px solid #0f766e;border-radius:10px;
            padding:12px 16px;background:#f0fdfa;font-size:0.84rem;color:#0f172a;line-height:1.55;">
            <b>💡 Flujo Maestro Recomendado para un Estudio Territorial Completo:</b><br>
            1) Fija tu cuenca o municipio en <b>El Aleph</b> (barra izquierda) →
            2) Ejecuta <b>⚡ Mapas 2×2 y Torrencialidad</b> + <b>🌧️ Modelación Q_max/Tc</b> + <b>🌈 Portafolio Arcoíris</b> →
            3) Archiva las 4 láminas en 1 clic a la <b>🏛️ Biblioteca de Alejandría</b> →
            4) Completa el expediente con <b>🗺️ Fractales Cob2026 (7B)</b>, <b>🪨 Geo-Fractal y Extremos (7C)</b> y <b>💧 Humedales y Acuíferos (7D)</b> →
            5) Descarga el <b>Cuaderno de Expediente Territorial (HTML → PDF)</b> y conecta <b>QGIS</b> en vivo a Supabase PostGIS.
            </div>
            """,
            unsafe_allow_html=True,
        )

    # ==========================================================================
    # TAB 2: TALLER GUIADO EN 8 PASOS
    # ==========================================================================
    with t_taller:
        st.markdown("#### 🧭 Recorrido Práctico en 8 Pasos (de la Muestra Individual al Expediente Territorial)")

        # Acceso rápido a patrones de calibración del Laboratorio si están disponibles
        patrones = _obtener_patrones_demo_seguro()
        if patrones and on_cargar_patron_fn is not None:
            with st.container(border=True):
                st.markdown("**🧪 Práctica Rápida (Paso 1) — Cargar un patrón de calibración directo al Laboratorio:**")
                p_keys = list(patrones.keys())[:4]
                p_cols = st.columns(len(p_keys))
                for col_p, pk in zip(p_cols, p_keys):
                    lbl_p = str((patrones[pk] or {}).get("label") or pk)
                    col_p.button(
                        f"📐 {lbl_p[:28]}",
                        key=f"fman_pat_{pk}",
                        on_click=on_cargar_patron_fn,
                        args=(pk,),
                        width="stretch",
                        help=f"Carga el patrón sintético '{lbl_p}' y abre el Laboratorio para probar D₂D, Lacunaridad y Horton–Strahler.",
                    )

        for paso in PASOS_TALLER_8:
            with st.expander(f"**{paso['titulo']}**  ·  `{paso['badge']}`", expanded=(paso["num"] <= 2)):
                st.markdown(f"**Objetivo:** {paso['objetivo']}")
                for idx_a, acc in enumerate(paso["acciones"], 1):
                    st.markdown(f"{idx_a}. {acc}")
                st.info(f"💡 **Recomendación técnica:** {paso['tip']}")
                if on_cambiar_vista_fn is not None:
                    st.button(
                        f"➡️ Abrir vista: {paso['vista_destino']}",
                        key=f"fman_step_go_{paso['num']}",
                        on_click=on_cambiar_vista_fn,
                        args=(paso["vista_destino"],),
                    )

    # ==========================================================================
    # TAB 3: FORMULARIO CIENTÍFICO E ÍNDICES
    # ==========================================================================
    with t_form:
        st.markdown("#### 📐 Referencia Matemática, Índices Físicos y Umbrales de Decisión")

        with st.expander("1. Morfometría Fractal y Topología de Redes (Fases 1–5 y 7B)", expanded=True):
            f1, f2 = st.columns(2)
            with f1:
                st.markdown("**Dimensión Fractal Box-Counting ($D_{2D}$ y $D_{\\text{borde}}$):**")
                st.latex(r"D_{2D} = \lim_{\varepsilon \to 0} \frac{-\ln N(\varepsilon)}{\ln \varepsilon}")
                st.markdown("**Lacunaridad Multi-Escala ($\\Lambda$):**")
                st.latex(r"\Lambda(\varepsilon) = 1 + \frac{\mathrm{Var}[M(\varepsilon)]}{\left(\mathbb{E}[M(\varepsilon)]\right)^2}")
            with f2:
                st.markdown("**Leyes de Horton–Strahler (calculadas sobre árbol D8 exacto):**")
                st.latex(r"R_b = \frac{N_\omega}{N_{\omega+1}} \in [3.0, 5.0] \quad (\text{cuencas naturales})")
                st.markdown(
                    "- **$D_{2D}$ en bosques `Cob2026`:** `> 1.65` y $\\Lambda$ baja = matriz continua; caída de $D_{2D}$ + disparo de $\\Lambda$ = fragmentación.\n"
                    "- **$D_{\\text{borde}}$:** `1.05–1.22` = bordes rectilíneos antrópicos (parcelación/urbano); `1.35–1.60` = bordes orgánicos naturales."
                )

        with st.expander("2. Hidromorfología y Torrencialidad (Fases 6A–6C)", expanded=True):
            h1, h2 = st.columns(2)
            with h1:
                st.latex(r"C_t = D_1 \cdot D_d = \frac{N_1}{A} \cdot \frac{L_{\text{tot}}}{A}, \qquad M = \frac{(Z_{\max} - Z_{\min})_{\text{km}}}{\sqrt{A_{\text{km}^2}}}")
                st.latex(r"\text{TWI} = \ln\!\left(\frac{a}{\tan\beta + 0.005}\right), \qquad \text{SPI} = \ln(a \cdot \tan\beta + 1)")
            with h2:
                st.markdown(
                    "- **Número de Melton ($M$):** $M \\ge 0.30$ señala susceptibilidad a **avenidas torrenciales y flujos de detritos**.\n"
                    "- **Índice $I_{TMF}$ (`0–100`):** Baja (`<30`), Moderada (`30–55`), Alta (`55–75`), Muy Alta/Crítica (`≥75`).\n"
                    "- **TWI vs. SPI:** `TWI ≥ P90` en pendiente suave delimita anegamiento/inundación lenta; `SPI ≥ P93` en pendiente alta delimita corredores erosivos súbitos."
                )

        with st.expander("3. Modelación Hidrológica Antropizada y Portafolio Arcoíris (Fases 6D–6E)", expanded=False):
            r1, r2 = st.columns(2)
            with r1:
                st.latex(r"P_e = \frac{(P - 0.2 S)^2}{P + 0.8 S}, \qquad S = \frac{25400}{CN} - 254")
                st.latex(r"Q_{\text{torr}} = f_b \cdot Q_{\text{líq}}, \qquad T_c^{\text{antrop}} = T_c^{\text{nat}} \cdot k_{\text{urb}}")
            with r2:
                st.markdown(
                    "- **Sensibilidad AMC:** evalúa en paralelo **AMC I (Seco)**, **AMC II (Normal)** y **AMC III (Saturado / La Niña)**.\n"
                    "- **Ensamble $Q_{\\max}$:** en cuencas $\\le 25\\text{ km}^2$ integra `SCS-CN (45%) + Racional (35%) + GIUH Fractal (20%)`; en $>25\\text{ km}^2$ usa `SCS-CN (65%) + GIUH Fractal (35%)`.\n"
                    "- **Estaciones Multi-Red:** enlaza automáticamente la estación más cercana en tu BD (`IDEAM`, `SIATA`, `EPM`, `ISAGEN`, `PIRAGUA`)."
                )

        with st.expander("4. Geo-Fractal, Eventos Extremos y Multifractalidad (Fase 7C)", expanded=False):
            g1, g2 = st.columns(2)
            with g1:
                st.latex(r"k_{sn} = S \cdot A^{\theta_{\text{ref}}} \quad (\theta_{\text{ref}} = 0.45)")
                st.latex(r"\alpha(q) = \lim_{\varepsilon \to 0} \frac{\sum_i \mu_i(q,\varepsilon)\ln P_i(\varepsilon)}{\ln \varepsilon}, \quad f(\alpha) = \lim_{\varepsilon \to 0} \frac{\sum_i \mu_i(q,\varepsilon)\ln \mu_i(q,\varepsilon)}{\ln \varepsilon}")
                st.latex(r"p(A) \propto A^{-\beta} \quad (\text{Ley de Malamud, } \beta \approx 2.3\text{–}2.5)")
            with g2:
                st.markdown(
                    "- **Campana $f(\\alpha)$ (cajas interiores $\\ge 50\\%$, $q \\in [-2, 4]$):** soporte diádico anidado que garantiza concavidad estricta y $D_0 \\ge D_1 \\ge D_2$.\n"
                    "- **Ancho $\\Delta\\alpha = \\alpha_{\\max} - \\alpha_{\\min}$ y Asimetría $A_s$:** mayor $\\Delta\\alpha$ y $A_s > 1.15$ reflejan concentración de energía en eventos extremos localizados.\n"
                    "- **Discordancias Geo-Fractales:** detecta *knickpoints* alejados $>150\\text{ m}$ de contactos litológicos y anomalías de fracturamiento/$D_d$ sobre la capa SGC."
                )

        with st.expander("5. Humedales (HAND + TWI) y Potencial de Acuíferos GWP (Fase 7D)", expanded=False):
            w1, w2 = st.columns(2)
            with w1:
                st.latex(r"\text{HAND}(x,y) = Z(x,y) - Z_{\text{cauce D8}}(x,y)")
                st.latex(r"\text{GWP} = 0.30\,S_{\text{lin}} + 0.25\,S_{1/D_d} + 0.20\,S_{\text{pend}} + 0.15\,S_{\text{Cob2026}} + 0.10\,S_{\text{TWI}}")
            with w2:
                st.markdown(
                    "- **Humedales Alta Prob.:** $\\text{HAND} \\le 2.5\\text{ m}$ + `TWI ≥ P85` + pendiente $\\le 6\\%$ (+ agua `Cob2026`).\n"
                    "- **Criptohumedales:** suelos saturados y terrazas riparias hasta $2\\times$ el umbral HAND.\n"
                    "- **Recarga Acuífera y Manantiales:** `GWP ≥ 65` delimita zonas prioritarias para PSA; la convergencia de lineamientos + TWI alto en pie de ladera ubica manantiales candidatos."
                )

    # ==========================================================================
    # TAB 4: BIBLIOTECA, SIGNATURAS Y CONEXIÓN QGIS / SUPABASE
    # ==========================================================================
    with t_bib:
        st.markdown("#### 🏛️ Sistema de Clasificación Decimal de Doble Eje (Salas `100–900`)")
        st.markdown(
            "Cada ejemplar archivado recibe una **Signatura Topográfica** única y ordenable:\n\n"
            "> **`FRAC · 100.D8 · ORI-GUA · 2308-01-04-24 · D1.22`**\n\n"
            "* `FRAC`: prefijo institucional de la Fractaloteca SIHCLI-POTER.\n"
            "* `100.D8`: **Sala (`100` = Hidrología)** + **Sub-colección (`D8` = Red de Drenaje D8)**.\n"
            "* `ORI-GUA`: **Rama Político–Administrativa** (`Subregión–Municipio`) autoclasificada por PostGIS.\n"
            "* `2308-01-04-24`: **Rama Hidrográfica IDEAM** (`Código NSS3`) autoclasificada por PostGIS.\n"
            "* `D1.22`: firma fractal resumida ($D_{2D} = 1.22$)."
        )

        if flib is not None and hasattr(flib, "SALAS_BIBLIOTECA"):
            rows_s = [
                {
                    "Sala": f"{inf['emoji']} {cod}",
                    "Nombre": inf["nombre"],
                    "Tipología": inf["tipologia"],
                    "Sub-colecciones": " · ".join(f"{v[0]}:{v[1]}" for v in inf["subtipos"].values()),
                }
                for cod, inf in flib.SALAS_BIBLIOTECA.items()
            ]
            st.dataframe(pd.DataFrame(rows_s), width="stretch", hide_index=True)

        st.divider()
        st.markdown("#### 🌐 Conexión en Vivo desde QGIS a Supabase PostGIS")
        st.markdown(
            "1. En **QGIS**, abre **Capa → Añadir capa → Añadir capa PostGIS…** y crea una conexión con las credenciales de tu proyecto Supabase (`sslmode=require`).\n"
            "2. En el esquema **`public`**, tienes listas tres capas clave:\n"
            "   * **`public.vw_matriz_maestra_fractal_geom`** *(Polígonos EPSG:4326, PK: `fid`)* — Todas tus cuencas NSS3 y unidades territoriales con $I_{TMF}$, Melton, $D_{2D}$, TWI, SPI y % Bosque en vivo.\n"
            "   * **`public.fractaloteca_biblioteca`** *(Puntos EPSG:4326, PK: `id`)* — Ejemplares clasificados de las 9 Salas con signatura y ruta administrativa/IDEAM.\n"
            "   * **`public.matriz_maestra_fractal`** *(Tabla + `geom_centroide`)* — Base maestra consolidada.\n"
            "3. Además, cada pestaña permite descargar **GeoJSON EPSG:4326** (Calles con pendiente, Humedales HAND+TWI, Recarga GWP, Zonas Extremas SPI y Discordancias) y paquetes **`.zip`** de láminas PNG HD."
        )

    # ==========================================================================
    # TAB 5: MANUAL IMPRIMIBLE AUTOCONTENIDO (HTML → PDF)
    # ==========================================================================
    with t_pdf:
        st.markdown("#### 🖨️ Descargar Guía Metodológica y Manual Completo (HTML → PDF)")
        st.caption(
            "Genera un documento técnico autocontenido con las 7 fases del ecosistema, el taller de 8 pasos, "
            "las ecuaciones de referencia y la clasificación decimal de las 9 Salas, formateado para impresión A4 o guardado directo a PDF."
        )
        html_doc = construir_manual_ecosistema_html()
        st.download_button(
            "🖨️ Descargar Manual Completo SIHCLI-POTER Fractal (HTML → PDF)",
            data=html_doc.encode("utf-8"),
            file_name="Manual_Ecosistema_Fractal_SIHCLI_POTER_Fases_1_a_7D.html",
            mime="text/html",
            type="primary",
            key="fman_dl_html_pdf",
            width="stretch",
        )
        st.success(f"✅ Manual técnico listo ({len(html_doc):,} caracteres · Fases 1–7D + 8 Pasos + 9 Salas).")


if __name__ == "__main__":
    print("Ejecutando autodiagnóstico de fractal_manual_ui.py (Fases 1–7D)...")
    doc = construir_manual_ecosistema_html()
    assert "Manual Técnico y Taller Guiado" in doc
    assert "Fase 7C" in doc and "Fase 7D" in doc and "Portafolio Prescriptivo" in doc
    assert len(PASOS_TALLER_8) == 8 and len(RESUMEN_FASES_ECOSISTEMA) == 8
    print(f"  [Manual HTML->PDF] OK ({len(doc):,} chars | {len(RESUMEN_FASES_ECOSISTEMA)} bloques de fases | {len(PASOS_TALLER_8)} pasos)")
    print("Autodiagnóstico fractal_manual_ui.py completado con éxito.")