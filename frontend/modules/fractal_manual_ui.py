# frontend/modules/fractal_manual_ui.py
"""
Fase 5B — Manual de Uso, Taller Guiado de Aprendizaje (8 Pasos) y Referencia
Científica de la Fractaloteca Territorial y Natural (SIHCLI-POTER).

Incluye:
  - Taller Guiado Interactivo de 8 Pasos con barra de progreso, acciones de
    carga en 1 clic hacia el Laboratorio, preguntas de autoevaluación y criterios
    de verificación (inspirado en el formato de taller guiado de 8 pasos).
  - Manual Técnico de Uso completo (9 tipologías, 4 modos de extracción,
    calibración física en 3 modos, ingesta directa Aleph, exportación QGIS/GraphML
    y conexión con Supabase PostGIS y el Pilar 5 SEEA-EA).
  - Exportación autocontenida HTML -> PDF (@media print, sin CDN externos) tanto
    del Manual de Uso como de la Guía del Taller de 8 Pasos.
"""

from __future__ import annotations

import html
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional

try:
    from modules import fractal_taxonomy as ft
except ImportError:
    import fractal_taxonomy as ft


def _esc(texto: Any) -> str:
    return html.escape(str("" if texto is None else texto))


# ==============================================================================
# 1. DEFINICIÓN ESTRUCTURADA DEL TALLER GUIADO DE 8 PASOS
# ==============================================================================
TALLER_8_PASOS: List[Dict[str, Any]] = [
    {
        "paso": 1,
        "titulo": "Calibración del Instrumento: El Árbol de Leonardo da Vinci",
        "duracion": "5 min",
        "nivel": "Básico",
        "color": "#15803d",
        "icono": "🌳",
        "objetivo": (
            "Verificar la exactitud matemática del motor morfométrico usando un árbol fractal "
            "exacto que cumple r₁² + r₂² = r₀² (Regla de Da Vinci) con ángulo teórico de 56°."
        ),
        "pasos_accion": [
            "Ve a la vista **🔬 Laboratorio de Análisis**.",
            "En *Patrón de calibración rápida*, elige **🌳 Árbol de Da Vinci (ρ=1.00)** y pulsa **📐 Cargar patrón**.",
            "Observa la silueta, el eje medial (cian), los nodos de bifurcación (ámbar) y la fila de KPIs.",
            "Revisa la curva Log-Log de Box-Counting y el histograma de ángulos.",
        ],
        "que_observar": (
            "D₂D ≈ 1.547 con bondad de ajuste R² ≥ 0.999, Orden Horton–Strahler = 5 (Rb ≈ 2.37), "
            "Regla de Da Vinci ρ ≈ 1.00–1.06 y ángulo mediano cercano a 56°–58°."
        ),
        "pregunta": (
            "¿Por qué la Dimensión Fractal 2D de un árbol siempre está entre 1.0 y 2.0, y qué "
            "indica una razón de Da Vinci ρ cercana a 1.0 en términos hidráulicos?"
        ),
        "respuesta": (
            "Una imagen proyecta un volumen 3D sobre un plano 2D, por lo que D₂D = 1.0 corresponde "
            "a una línea pura y D₂D = 2.0 a una superficie completamente llena. Una razón ρ ≈ 1.0 "
            "indica conservación del área transversal del xilema en cada bifurcación, minimizando "
            "la resistencia hidráulica y el esfuerzo mecánico frente al viento."
        ),
        "criterio": "R² ≥ 0.995 y ρ_DV entre 0.90 y 1.15.",
        "accion_tipo": "patron",
        "accion_valor": "arbol_davinci",
        "accion_label": "🌳 Cargar Árbol de Da Vinci en el Laboratorio",
    },
    {
        "paso": 2,
        "titulo": "Hidrología y Leyes de Horton–Strahler: Red Fluvial (OCN)",
        "duracion": "8 min",
        "nivel": "Básico",
        "color": "#0284c7",
        "icono": "🌊",
        "objetivo": (
            "Comprender la diferencia entre métricas adimensionales de forma (D₂D, Rb, sinuosidad) "
            "y métricas dimensionales que dependen de la escala física (Densidad de Drenaje Dd en km/km²)."
        ),
        "pasos_accion": [
            "Carga el patrón **🌊 Cuenca / Red Fluvial (OCN)** (se configura en tipología Hidrología, modo `red_lineal` y ancho `12 km`).",
            "Despliega **📏 Calibración de Escala Física Real** y cambia el ancho de `12 km` a `24 km`.",
            "Compara qué indicadores permanecen idénticos y cuáles cambian exactamente a la mitad o al doble.",
        ],
        "que_observar": (
            "Al duplicar el ancho físico (12 → 24 km), D₂D, Λ, Rb y la sinuosidad NO cambian "
            "(son invariantes de escala), mientras la longitud total de red se duplica, el área "
            "envolvente se cuadruplica y la Densidad de Drenaje (Dd en km/km²) se reduce a la mitad."
        ),
        "pregunta": (
            "Si subes una foto propia de una cuenca o delta sin ajustar la escala que quedó de un "
            "ejercicio anterior (ej. 15 m), ¿qué ocurre con Dd y cómo evitar ese error?"
        ),
        "respuesta": (
            "El motor reportará una densidad ficticia en m/m² en vez de km/km². Siempre verifica "
            "el bloque 📏 Calibración de Escala Física Real (o selecciona 'Sin escala' si no conoces "
            "el ancho real de la escena) antes de interpretar densidades o ejecutar Gemini Vision."
        ),
        "criterio": "Verificar invarianza de D₂D y cambio proporcional de Dd (km/km²).",
        "accion_tipo": "patron",
        "accion_valor": "red_drenaje_sintetica",
        "accion_label": "🌊 Cargar Cuenca Fluvial (OCN) en el Laboratorio",
    },
    {
        "paso": 3,
        "titulo": "Morfología Urbana y Entropía de Boeing: Manzanas y Calles",
        "duracion": "8 min",
        "nivel": "Intermedio",
        "color": "#7c3aed",
        "icono": "🏙️",
        "objetivo": (
            "Evaluar una trama urbana usando teoría de grafos: ciclos cerrados (manzanas), grado medio "
            "de intersecciones (k), densidad vial (km/km²) y entropía direccional de Boeing (H)."
        ),
        "pasos_accion": [
            "Carga el patrón **🏙️ Trama Urbana + Parque** (escala `2 km`).",
            "Revisa el 5° KPI (**Entropía vial H**), el contador de **Ciclos / Manzanas** y la **Rosa de Orientaciones**.",
            "Lee la Matriz Determinística: observa cómo la terminología cambia automáticamente a Ciudad Esponja, ortogonalidad y permeabilidad.",
        ],
        "que_observar": (
            "Entropía H baja (~0.46, trama ordenada con ejes dominantes N-S, E-O y una avenida diagonal), "
            "decenas de ciclos cerrados (manzanas), grado medio k > 2.5 y densidad vial ~9.5 km/km²."
        ),
        "pregunta": (
            "¿En qué se diferencia la Rosa de Orientaciones de un barrio planificado en damero (como "
            "Laureles o el Centro) frente a un asentamiento de ladera orgánica?"
        ),
        "respuesta": (
            "Una trama en damero concentra la longitud vial en dos ejes perpendiculares (4 pétalos en "
            "la rosa axial y entropía H < 0.60), mientras una ladera orgánica reparte las calles en todas "
            "las direcciones siguiendo las curvas de nivel (rosa circular y entropía H > 0.85)."
        ),
        "criterio": "Identificar entropía H < 0.65, ciclos cerrados y 4+ pétalos claros en la rosa.",
        "accion_tipo": "patron",
        "accion_valor": "malla_urbana_sintetica",
        "accion_label": "🏙️ Cargar Trama Urbana en el Laboratorio",
    },
    {
        "paso": 4,
        "titulo": "Geología Estructural: Diaclasas, Anisotropía y P21",
        "duracion": "8 min",
        "nivel": "Intermedio",
        "color": "#b45309",
        "icono": "🏔️",
        "objetivo": (
            "Cuantificar familias conjugadas de fracturas/diaclasas mediante la Rosa de Orientaciones, "
            "el azimut dominante, la anisotropía estructural (R) y la intensidad de fracturamiento P21 (m/m²)."
        ),
        "pasos_accion": [
            "Carga el patrón **🏔️ Sistema Conjugado Diaclasas** (ancho `6 m`).",
            "Inspecciona en la Rosa de Orientaciones los dos pares de lóbulos correspondientes a las familias conjugadas.",
            "Cambia el modo de segmentación a `Bordes / Lineamientos (Canny)` y compara el resultado con `Contraluz`.",
        ],
        "que_observar": (
            "P21 ≈ 3.1 m/m², entropía direccional muy baja (H ≈ 0.37), dos familias dominantes "
            "nítidas en la rosa polar y bloques percolantes (ciclos cerrados > 40)."
        ),
        "pregunta": (
            "¿Por qué la intensidad P21 y el número de intersecciones/ciclos cerrados son críticos "
            "en hidrogeología de macizos fracturados y estabilidad de taludes?"
        ),
        "respuesta": (
            "En roca cristalina o metamórfica (como el Batolito Antioqueño), el agua subterránea fluye "
            "casi exclusivamente por fracturas conectadas. Mayor P21 y mayor grado de intersección "
            "(percolación) aumentan la permeabilidad secundaria y definen bloques potencialmente inestables."
        ),
        "criterio": "Identificar las familias en la Rosa de Orientaciones y P21 en m/m².",
        "accion_tipo": "patron",
        "accion_valor": "red_fracturas_sintetica",
        "accion_label": "🏔️ Cargar Sistema de Diaclasas en el Laboratorio",
    },
    {
        "paso": 5,
        "titulo": "Ingesta Directa en 1 Clic desde el Polígono Activo de Aleph",
        "duracion": "10 min",
        "nivel": "Intermedio",
        "color": "#0f766e",
        "icono": "🛰️",
        "objetivo": (
            "Extraer automáticamente una capa real (Red Hídrica D8, Relieve, Mosaico de Bosque o "
            "Huella Urbana) del municipio, cuenca, vereda o barrio activo en Aleph con BBox WGS84 exacto."
        ),
        "pasos_accion": [
            "Selecciona cualquier territorio en la barra lateral de **El Aleph** (ej. *MEDELLIN*, *GUARNE* o una subcuenca).",
            "En el Laboratorio, abre el panel **🛰️ Ingesta Directa desde Aleph (1 Clic)**.",
            "Elige **🌊 Red Hídrica D8 (DEM)** o **🗺️ Mosaico Bosque (Cob2026)** y haz clic en **🚀 Extraer y analizar**.",
            "Verifica que la escala física se calibró automáticamente en **km** usando el BBox WGS84 exacto del polígono.",
        ],
        "que_observar": (
            "Sin subir ninguna fotografía externa, el sistema recorta el raster real de Antioquia, "
            "genera el esqueleto topológico y habilita exportación directa en EPSG:4326."
        ),
        "pregunta": (
            "¿Qué ventaja tiene extraer una red de drenaje o mosaico boscoso mediante BBox WGS84 "
            "frente a analizar una captura de pantalla sin georreferenciar?"
        ),
        "respuesta": (
            "El BBox WGS84 proyecta cada vértice de los segmentos y nodos a coordenadas reales "
            "(longitud, latitud), de modo que el GeoJSON exportado encaja directamente sobre tus capas "
            "oficiales en QGIS, ArcGIS o Supabase PostGIS sin georreferenciación manual."
        ),
        "criterio": "Extraer 1 capa real de Aleph con CRS = EPSG:4326 activo.",
        "accion_tipo": "vista",
        "accion_valor": "🔬 Laboratorio de Análisis",
        "accion_label": "🛰️ Ir al Laboratorio para Ingesta Aleph",
    },
    {
        "paso": 6,
        "titulo": "Lectura Híbrida Multimodal (Gemini Vision) y Paquete SIG (.ZIP)",
        "duracion": "8 min",
        "nivel": "Intermedio",
        "color": "#2563eb",
        "icono": "✨",
        "objetivo": (
            "Combinar el motor determinístico con visión multimodal adaptada al dominio y descargar "
            "el paquete geoespacial/analítico completo (.ZIP con GeoJSON, GraphML y CSV)."
        ),
        "pasos_accion": [
            "Con cualquier muestra cargada y su escala bien calibrada, pulsa **✨ Ejecutar lectura multimodal**.",
            "Verifica que Gemini cite exactamente tus métricas medidas (D₂D, Rb, densidad real) sin inventar cifras.",
            "Pulsa **📦 Paquete SIG + GraphML + CSV (.ZIP)** y abre el desplegable **🌐 Descargas individuales** para inspeccionar la tabla de segmentos (orden Strahler, longitud, azimut y sinuosidad).",
        ],
        "que_observar": (
            "La capa multimodal adapta su rol científico al dominio (hidrólogo, urbanista, geólogo o botánico) "
            "y el archivo .ZIP contiene `*_segmentos.geojson`, `*_nodos.geojson`, `*_grafo.graphml` y 3 tablas CSV."
        ),
        "pregunta": (
            "¿Qué programa externo te conviene usar para abrir cada archivo del paquete .ZIP?"
        ),
        "respuesta": (
            "Los `.geojson` se abren en QGIS, ArcGIS o GeoPandas; el `.graphml` en NetworkX (Python), "
            "Gephi o R-igraph para análisis de centralidad y redes; y los `.csv` (incluyendo la curva "
            "Box-Counting) en Excel, Power BI o pandas."
        ),
        "criterio": "Ejecutar lectura multimodal y descargar el paquete .ZIP o Ficha HTML.",
        "accion_tipo": "vista",
        "accion_valor": "🔬 Laboratorio de Análisis",
        "accion_label": "✨ Ir al Laboratorio (Multimodal + Export)",
    },
    {
        "paso": 7,
        "titulo": "Persistencia PostGIS, Explorador Visual y Atlas Comparativo",
        "duracion": "8 min",
        "nivel": "Avanzado",
        "color": "#db2777",
        "icono": "📊",
        "objetivo": (
            "Registrar muestras geolocalizadas en Supabase PostGIS dentro de una sesión temática y "
            "contrastar leyes universales entre tipologías distintas en el Atlas Comparativo."
        ),
        "pasos_accion": [
            "En la sección 5 del Laboratorio, asigna una **Sesión / Colección** (ej. `Taller Fractaloteca 2026`) y guarda al menos 2 muestras de tipologías distintas.",
            "Abre **🗂️ Explorador Fractaloteca**, filtra por tu sesión y revisa el mapa coloreado por tipología y las miniaturas.",
            "Abre **📊 Atlas Comparativo**: observa el plano **D₂D vs. Λ**, el gráfico logarítmico de escala física y selecciona 2 a 4 fichas en el **Comparador Lado a Lado**.",
        ],
        "que_observar": (
            "En el plano D₂D vs. Λ y en la escala logarítmica se evidencia cómo estructuras que difieren "
            "en 5 órdenes de magnitud (una hoja de 10 cm vs. una cuenca de 12 km) comparten leyes de "
            "ramificación y ocupación del espacio."
        ),
        "pregunta": (
            "¿Qué ocurre si guardas una cuenca o un barrio en PostGIS: se distorsiona el Índice de "
            "Salud SEEA-EA del Pilar 5?"
        ),
        "respuesta": (
            "No. El motor del Pilar 5 (`seea_condition_engine.py`) filtra estrictamente "
            "`tipologia = 'vegetacion'`, protegiendo la calibración biofísica (LAI/D₂D) de tus cuentas "
            "de Capital Natural mientras la Fractaloteca almacena libremente los 9 dominios."
        ),
        "criterio": "Guardar 2 fichas en una sesión y compararlas en el Atlas.",
        "accion_tipo": "vista",
        "accion_valor": "📊 Atlas Comparativo",
        "accion_label": "📊 Abrir Atlas Comparativo",
    },
    {
        "paso": 8,
        "titulo": "Del Laboratorio al Capital Natural: Puente SEEA-EA y Cuaderno PDF",
        "duracion": "6 min",
        "nivel": "Avanzado",
        "color": "#0f766e",
        "icono": "📓",
        "objetivo": (
            "Cerrar el ciclo completo: transferir una arquitectura vegetal hacia los simuladores "
            "ecohidrológicos y generar un Cuaderno de Sesión autocontenido imprimible en PDF."
        ),
        "pasos_accion": [
            "Con una muestra de **🌳 Vegetación**, pulsa **🔌 Enviar arquitectura a Retención del Dosel y Bosque a PTAP**.",
            "Abre **📓 Cuadernos de Sesión**, selecciona tu colección (o el Atlas General) y escribe una nota de portada.",
            "Descarga el **🖨️ Cuaderno Completo (HTML → PDF)**, ábrelo en el navegador y presiona `Imprimir / Guardar como PDF`.",
        ],
        "que_observar": (
            "El archivo HTML es 100% autocontenido (funciona sin internet, embebe miniaturas Base64 y "
            "el diagrama de dispersión D₂D vs. Λ en SVG puro) listo para actas, aulas o juntas directivas."
        ),
        "pregunta": (
            "¿Cómo se articulan la Fractaloteca (Pilar 4) y las Cuentas de Capital Natural SEEA-EA (Pilar 5)?"
        ),
        "respuesta": (
            "La Fractaloteca mide la geometría real en campo (D₂D, porosidad, LAI proxy y regla de "
            "Da Vinci), inyecta esa arquitectura en los modelos de intercepción de dosel/PTAP y alimenta "
            "el subíndice de Arquitectura Biofísica del Índice de Salud SEEA-EA (0–100) en el Pilar 5."
        ),
        "criterio": "Descargar un Cuaderno de Sesión HTML → PDF y verificar su vista de impresión.",
        "accion_tipo": "vista",
        "accion_valor": "📓 Cuadernos de Sesión",
        "accion_label": "📓 Abrir Cuadernos de Sesión",
    },
]


# ==============================================================================
# 2. GENERADORES HTML -> PDF AUTOCONTENIDOS (MANUAL Y GUÍA DEL TALLER)
# ==============================================================================
def construir_manual_html_imprimible() -> str:
    """Genera el Manual Técnico de Uso de la Fractaloteca en HTML autocontenido -> PDF."""
    fecha = datetime.now().strftime("%Y-%m-%d %H:%M")
    filas_tip = ""
    for tip_id, info in ft.FRACTAL_TAXONOMY.items():
        subs_txt = ", ".join(s["nombre"] for s in info["subtipos"][:4])
        u_def = info["subtipos"][0]["unidad_default"]
        filas_tip += (
            f"<tr>"
            f"<td style='border-left:4px solid {info['color_hex']};font-weight:700;'>{_esc(info['icono'])} {_esc(info['nombre'])}</td>"
            f"<td>{_esc(subs_txt)}</td>"
            f"<td><b>{_esc(info['metrica_densidad_nombre'])}</b> ({_esc(u_def)}/{_esc(u_def)}²)</td>"
            f"<td>{_esc(info['referentes'])}</td>"
            f"</tr>"
        )

    return f"""<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="utf-8" />
<title>Manual de Uso — Fractaloteca Territorial y Natural (SIHCLI-POTER)</title>
<style>
  @page {{ size: A4; margin: 14mm; }}
  * {{ box-sizing: border-box; }}
  body {{ font-family: 'Segoe UI', Roboto, Arial, sans-serif; color: #0f172a; margin: 0; padding: 20px; background: #f8fafc; line-height: 1.48; }}
  .sheet {{ max-width: 980px; margin: 0 auto; background: #fff; padding: 28px 32px; border-radius: 10px; box-shadow: 0 2px 12px rgba(15,23,42,0.08); }}
  header {{ display: flex; justify-content: space-between; align-items: flex-start; border-bottom: 3px solid #0f766e; padding-bottom: 12px; margin-bottom: 18px; }}
  h1 {{ margin: 0; font-size: 1.48rem; }}
  .sub {{ color: #475569; font-size: 0.88rem; margin-top: 4px; }}
  .badge {{ background: #ecfdf5; color: #065f46; border: 1px solid #a7f3d0; padding: 5px 10px; border-radius: 6px; font-size: 0.78rem; font-weight: 700; text-align: right; }}
  h2 {{ font-size: 1.08rem; color: #0f766e; border-bottom: 1px solid #e2e8f0; padding-bottom: 4px; margin: 20px 0 10px 0; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 0.81rem; margin-bottom: 14px; }}
  th, td {{ border: 1px solid #e2e8f0; padding: 6px 8px; text-align: left; vertical-align: top; }}
  th {{ background: #f1f5f9; font-weight: 700; }}
  .box {{ background: #f8fafc; border: 1px solid #e2e8f0; border-left: 4px solid #0f766e; border-radius: 6px; padding: 10px 14px; font-size: 0.85rem; margin: 10px 0; }}
  .warn {{ background: #fffbeb; border-color: #fde68a; border-left-color: #d97706; }}
  ul, ol {{ padding-left: 20px; font-size: 0.86rem; }}
  li {{ margin-bottom: 4px; }}
  .btn-print {{ background: #0f766e; color: #fff; border: none; padding: 8px 16px; border-radius: 6px; cursor: pointer; font-weight: 600; margin-bottom: 12px; }}
  footer {{ margin-top: 22px; border-top: 1px solid #e2e8f0; padding-top: 8px; font-size: 0.75rem; color: #64748b; display: flex; justify-content: space-between; }}
  @media print {{ body {{ background: #fff; padding: 0; }} .sheet {{ box-shadow: none; padding: 0; }} .btn-print {{ display: none; }} }}
</style>
</head>
<body>
<div class="sheet">
  <button class="btn-print" onclick="window.print()">🖨️ Imprimir / Guardar como PDF</button>
  <header>
    <div>
      <h1>Manual de Uso — Fractaloteca Territorial y Natural</h1>
      <div class="sub">SIHCLI-POTER · Pilar 4: Laboratorio Ecohidrológico, Morfometría Fractal y Biomímesis</div>
    </div>
    <div class="badge">SIHCLI-POTER · CuencaVerde<br/>Versión Fase 5 · {_esc(fecha)}</div>
  </header>

  <div class="box">
    <b>Propósito:</b> Medir de forma determinística, reproducible y escalada la geometría fractal,
    la topología de redes y la direccionalidad de estructuras naturales y territoriales en <b>9 dominios</b>,
    exportarlas a formatos SIG/Grafos (GeoJSON, GraphML, CSV) y catalogarlas en Supabase PostGIS.
  </div>

  <h2>1. Las 9 Tipologías de la Fractaloteca</h2>
  <table>
    <thead><tr><th>Tipología</th><th>Sub-escalas principales</th><th>Métrica dimensional</th><th>Referentes científicos</th></tr></thead>
    <tbody>{filas_tip}</tbody>
  </table>

  <h2>2. Los 4 Modos de Extracción de Máscara</h2>
  <ul>
    <li><b>Contraluz / Fondo uniforme (Otsu):</b> Óptimo para árboles contra el cielo, mapas de alto contraste, patrones sintéticos y capas extraídas desde Aleph.</li>
    <li><b>Campo / Bosque (ExG + HSV):</b> Aísla vegetación viva frente a suelos, cielo o edificaciones usando índice Excess Green + corteza oscura.</li>
    <li><b>Red lineal / Filamentos (Sato–Ridge):</b> Filtro multiescala diseñado para venación foliar, redes de drenaje finas, tramas viales, diaclasas, grietas y micelio.</li>
    <li><b>Bordes / Lineamientos (Canny):</b> Detecta trazas tectónicas, fallas, curvas de nivel, cicatrices de deslizamiento e interfases urbano-rurales.</li>
  </ul>

  <h2>3. Calibración de Escala Física Real e Ingesta Directa Aleph</h2>
  <ul>
    <li><b>Ancho real de la escena:</b> Indica cuánto mide el ancho completo de la imagen en mm, cm, m o km (Δs = Ancho / W_px).</li>
    <li><b>Barra de referencia:</b> Indica la longitud real de una regla u objeto visible y el % del ancho que ocupa.</li>
    <li><b>BBox WGS84 (automático en Ingesta Aleph):</b> Al usar <i>Ingesta Directa desde Aleph (1 Clic)</i> sobre el DEM o <code>Cob2026_Actualizada.tif</code>, el sistema asigna el Bounding Box exacto en EPSG:4326 y calibra todas las métricas en km y km².</li>
  </ul>
  <div class="box warn">
    <b>Buena práctica de escala:</b> Antes de analizar una fotografía nueva o ejecutar Gemini Vision, verifica que el
    panel <i>Calibración de Escala Física</i> no conserve una unidad de un ejercicio anterior (ej. 15 m de un árbol aplicado
    a una cuenca fluvial). Si desconoces la dimensión real, elige <i>Sin escala (solo píxeles)</i>.
  </div>

  <h2>4. Diccionario Rápido de Indicadores</h2>
  <table>
    <thead><tr><th>Indicador</th><th>Rango típico</th><th>Significado físico / estructural</th></tr></thead>
    <tbody>
      <tr><td><b>Dimensión Fractal (D₂D)</b></td><td>1.00 – 2.00 (R² ≥ 0.96)</td><td>Grado de ocupación y complejidad multiescala del plano proyectado.</td></tr>
      <tr><td><b>Lacunaridad (Λ)</b></td><td>≥ 1.00</td><td>Heterogeneidad de vacíos: cercana a 1 = homogénea; alta = grandes claros/vacíos.</td></tr>
      <tr><td><b>Horton–Strahler (Orden, Rb)</b></td><td>Rb ≈ 2.2–5.0</td><td>Jerarquía de ramificación; cuencas en equilibrio (OCN) exhiben Rb entre 3.0 y 5.0.</td></tr>
      <tr><td><b>Regla de Da Vinci (ρ)</b></td><td>0.85 – 1.15</td><td>Conservación de área transversal (r₁² + r₂² ≈ r₀²): mínima resistencia hidráulica en xilema.</td></tr>
      <tr><td><b>Entropía direccional (H)</b></td><td>0.00 – 1.00</td><td>Ordenamiento angular (Boeing 2019): 0 = retícula/falla paralela; 1 = isotrópica.</td></tr>
      <tr><td><b>Anisotropía (R) y Azimut</b></td><td>R ∈ [0, 1] · 0°–180°</td><td>Fuerza y dirección axial dominante respecto al Norte (clave en geología y drenaje).</td></tr>
      <tr><td><b>Sinuosidad media</b></td><td>≥ 1.00</td><td>Razón longitud curva / línea recta (1.0 = cauce recto; &gt;1.35 = meándrico).</td></tr>
      <tr><td><b>Ciclos cerrados (μ)</b></td><td>≥ 0</td><td>Número de bucles cerrados (manzanas urbanas, venación anastomosada, bloques de fractura).</td></tr>
      <tr><td><b>Densidad escalada (Dd, P21)</b></td><td>km/km², m/m², cm/cm²</td><td>Longitud total de red dividida por el área de la envolvente convexa del objeto.</td></tr>
    </tbody>
  </table>

  <h2>5. Exportación a QGIS, Gephi / NetworkX y Conexión SEEA-EA</h2>
  <ul>
    <li><b>Paquete .ZIP (1 clic):</b> Incluye <code>*_segmentos.geojson</code> (LineString), <code>*_nodos.geojson</code> (Point), <code>*_grafo.graphml</code>, tablas CSV (segmentos, nodos, espectro Box-Counting), perfil JSON y PNGs.</li>
    <li><b>QGIS / ArcGIS:</b> Arrastra los GeoJSON directamente al lienzo (en EPSG:4326 cuando hay GPS/BBox o en plano cartesiano local).</li>
    <li><b>NetworkX / Gephi:</b> Importa el archivo <code>.graphml</code> para calcular centralidad, caminos mínimos o comunidades.</li>
    <li><b>Blindaje SEEA-EA:</b> Todas las 9 tipologías se guardan en Supabase PostGIS, pero el Pilar 5 (Capital Natural) filtra exclusivamente <code>tipologia = 'vegetacion'</code> para calibrar LAI y D₂D sin interferencias.</li>
  </ul>

  <footer>
    <span>SIHCLI-POTER · Corporación CuencaVerde</span>
    <span>Manual Técnico Autocontenido — Fractaloteca Territorial</span>
  </footer>
</div>
</body>
</html>"""


def construir_taller_html_imprimible() -> str:
    """Genera la Guía del Taller de Aprendizaje (8 Pasos) en HTML autocontenido -> PDF."""
    fecha = datetime.now().strftime("%Y-%m-%d %H:%M")
    bloques = ""
    for p in TALLER_8_PASOS:
        acciones_li = "".join(f"<li>{_esc(a.replace('**', '').replace('`', ''))}</li>" for a in p["pasos_accion"])
        bloques += f"""
        <div class="step" style="border-left-color:{p['color']};">
          <div class="step-hdr">
            <div class="step-title">{_esc(p['icono'])} Paso {p['paso']}: {_esc(p['titulo'])}</div>
            <div class="step-meta">{_esc(p['nivel'])} · {_esc(p['duracion'])} · ☐ Completado</div>
          </div>
          <p><b>Objetivo:</b> {_esc(p['objetivo'])}</p>
          <ol>{acciones_li}</ol>
          <p><b>Qué observar:</b> {_esc(p['que_observar'])}</p>
          <div class="qa">
            <div><b>Pregunta de verificación:</b> {_esc(p['pregunta'])}</div>
            <div class="ans"><b>Clave de interpretación:</b> {_esc(p['respuesta'])}</div>
          </div>
          <div class="crit"><b>Criterio de éxito:</b> {_esc(p['criterio'])}</div>
        </div>
        """

    return f"""<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="utf-8" />
<title>Taller Guiado (8 Pasos) — Fractaloteca SIHCLI-POTER</title>
<style>
  @page {{ size: A4; margin: 13mm; }}
  * {{ box-sizing: border-box; }}
  body {{ font-family: 'Segoe UI', Roboto, Arial, sans-serif; color: #0f172a; margin: 0; padding: 20px; background: #f8fafc; line-height: 1.44; }}
  .sheet {{ max-width: 980px; margin: 0 auto; background: #fff; padding: 26px 30px; border-radius: 10px; box-shadow: 0 2px 12px rgba(15,23,42,0.08); }}
  header {{ display: flex; justify-content: space-between; align-items: flex-start; border-bottom: 3px solid #0f766e; padding-bottom: 12px; margin-bottom: 16px; }}
  h1 {{ margin: 0; font-size: 1.42rem; }}
  .sub {{ color: #475569; font-size: 0.87rem; margin-top: 4px; }}
  .badge {{ background: #ecfdf5; color: #065f46; border: 1px solid #a7f3d0; padding: 5px 10px; border-radius: 6px; font-size: 0.76rem; font-weight: 700; text-align: right; }}
  .step {{ border: 1px solid #e2e8f0; border-left: 5px solid #0f766e; border-radius: 8px; padding: 12px 14px; margin-bottom: 13px; break-inside: avoid; background: #ffffff; }}
  .step-hdr {{ display: flex; justify-content: space-between; align-items: center; gap: 10px; margin-bottom: 6px; }}
  .step-title {{ font-size: 0.98rem; font-weight: 700; color: #0f172a; }}
  .step-meta {{ font-size: 0.74rem; font-weight: 700; color: #475569; background: #f1f5f9; padding: 3px 8px; border-radius: 999px; white-space: nowrap; }}
  .step p {{ margin: 4px 0 6px 0; font-size: 0.84rem; color: #334155; }}
  .step ol {{ margin: 4px 0 8px 0; padding-left: 20px; font-size: 0.83rem; color: #1e293b; }}
  .qa {{ background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 6px; padding: 8px 10px; font-size: 0.81rem; margin-top: 6px; }}
  .ans {{ color: #065f46; margin-top: 4px; }}
  .crit {{ font-size: 0.78rem; color: #0f766e; margin-top: 6px; }}
  .btn-print {{ background: #0f766e; color: #fff; border: none; padding: 8px 16px; border-radius: 6px; cursor: pointer; font-weight: 600; margin-bottom: 12px; }}
  footer {{ margin-top: 18px; border-top: 1px solid #e2e8f0; padding-top: 8px; font-size: 0.74rem; color: #64748b; display: flex; justify-content: space-between; }}
  @media print {{ body {{ background: #fff; padding: 0; }} .sheet {{ box-shadow: none; padding: 0; }} .btn-print {{ display: none; }} }}
</style>
</head>
<body>
<div class="sheet">
  <button class="btn-print" onclick="window.print()">🖨️ Imprimir / Guardar como PDF</button>
  <header>
    <div>
      <h1>🎓 Taller Guiado de Aprendizaje (8 Pasos) — Fractaloteca</h1>
      <div class="sub">Recorrido práctico desde la calibración de Leonardo da Vinci hasta la ingesta Aleph, exportación SIG y Capital Natural SEEA-EA (Duración estimada: 60 min).</div>
    </div>
    <div class="badge">SIHCLI-POTER · Escuela del Agua<br/>Generado: {_esc(fecha)}</div>
  </header>

  {bloques}

  <footer>
    <span>SIHCLI-POTER · Fractaloteca Territorial y Natural</span>
    <span>Guía práctica autocontenida (8 pasos)</span>
  </footer>
</div>
</body>
</html>"""


# ==============================================================================
# 3. RENDERIZADOR STREAMLIT (MANUAL + TALLER INTERACTIVO + FÓRMULAS)
# ==============================================================================
def render_manual_y_taller(
    on_cargar_patron_fn: Optional[Callable[[str], None]] = None,
    on_cambiar_vista_fn: Optional[Callable[[str], None]] = None,
) -> None:
    """Renderiza la 5ª vista de la Fractaloteca: Manual de Uso y Taller Guiado (8 Pasos)."""
    import pandas as pd
    import streamlit as st

    st.subheader("📚 Manual de Uso y Taller Guiado de Aprendizaje (8 Pasos)")
    st.caption(
        "Guía interactiva para dominar la Fractaloteca Territorial y Natural, la calibración de escala física, "
        "la ingesta directa desde Aleph y la exportación hacia QGIS, GraphML y el Pilar 5 SEEA-EA."
    )

    tab_taller, tab_manual, tab_form = st.tabs([
        "🎓 Taller Guiado (8 Pasos)",
        "📖 Manual Técnico de Uso",
        "📐 Fórmulas Científicas y Referencias",
    ])

    # ------------------------------------------------------------------
    # TAB 1: TALLER GUIADO INTERACTIVO (8 PASOS)
    # ------------------------------------------------------------------
    with tab_taller:
        completados = sum(
            1 for p in TALLER_8_PASOS if st.session_state.get(f"ft_taller_done_{p['paso']}", False)
        )
        pct_prog = completados / float(len(TALLER_8_PASOS))

        cp1, cp2 = st.columns([2.2, 1.0], vertical_alignment="center")
        with cp1:
            st.progress(pct_prog, text=f"Progreso del Taller Guiado: **{completados} / {len(TALLER_8_PASOS)} pasos completados** ({pct_prog*100:.0f}%)")
        with cp2:
            html_taller = construir_taller_html_imprimible()
            st.download_button(
                "🖨️ Descargar Guía Taller (HTML → PDF)",
                data=html_taller.encode("utf-8"),
                file_name="Taller_Guiado_8Pasos_Fractaloteca.html",
                mime="text/html",
                key="ft_dl_taller_html",
                type="primary",
                width="stretch",
            )

        if completados == len(TALLER_8_PASOS):
            st.success("🎉 ¡Taller completado (8/8)! Ya dominas el ciclo completo de la Fractaloteca, desde el laboratorio hasta PostGIS, QGIS y SEEA-EA.")

        for p in TALLER_8_PASOS:
            p_num = p["paso"]
            hecho = bool(st.session_state.get(f"ft_taller_done_{p_num}", False))
            marca = "✅" if hecho else p["icono"]
            titulo_exp = f"{marca} Paso {p_num}/8 — {p['titulo']}  ({p['nivel']} · {p['duracion']})"

            with st.expander(titulo_exp, expanded=(p_num == 1 and completados == 0)):
                st.markdown(
                    f'<div style="border-left:4px solid {p["color"]};background:#f8fafc;padding:10px 14px;'
                    f'border-radius:6px;margin-bottom:10px;font-size:0.90rem;">'
                    f'<b>🎯 Objetivo:</b> {_esc(p["objetivo"])}</div>',
                    unsafe_allow_html=True,
                )

                c_acc, c_obs = st.columns([1.35, 1.0])
                with c_acc:
                    st.markdown("**Qué hacer en la plataforma:**")
                    for idx_a, txt_a in enumerate(p["pasos_accion"], 1):
                        st.markdown(f"{idx_a}. {txt_a}")
                with c_obs:
                    st.markdown("**Qué observar:**")
                    st.info(p["que_observar"])
                    st.caption(f"**Criterio de éxito:** {p['criterio']}")

                with st.expander("❓ Pregunta de comprobación y clave científica", expanded=False):
                    st.markdown(f"**Pregunta:** {p['pregunta']}")
                    st.success(f"**Clave:** {p['respuesta']}")

                b1, b2 = st.columns([1.4, 1.0], vertical_alignment="center")
                with b1:
                    if p["accion_tipo"] == "patron" and on_cargar_patron_fn is not None:
                        st.button(
                            p["accion_label"],
                            key=f"ft_taller_go_{p_num}",
                            on_click=on_cargar_patron_fn,
                            args=(p["accion_valor"],),
                            width="stretch",
                        )
                    elif p["accion_tipo"] == "vista" and on_cambiar_vista_fn is not None:
                        st.button(
                            p["accion_label"],
                            key=f"ft_taller_go_{p_num}",
                            on_click=on_cambiar_vista_fn,
                            args=(p["accion_valor"],),
                            width="stretch",
                        )
                with b2:
                    st.checkbox(
                        f"Marcar Paso {p_num} como completado",
                        key=f"ft_taller_done_{p_num}",
                    )

    # ------------------------------------------------------------------
    # TAB 2: MANUAL TÉCNICO DE USO
    # ------------------------------------------------------------------
    with tab_manual:
        cm1, cm2 = st.columns([2.2, 1.0], vertical_alignment="center")
        with cm1:
            st.markdown(
                "La **Fractaloteca Territorial y Natural** permite medir la complejidad multiescala, "
                "la topología de ramificación y la orientación direccional de 9 familias de estructuras, "
                "tanto desde fotografías/mapas externos como por **ingesta directa en 1 clic desde El Aleph**."
            )
        with cm2:
            html_man = construir_manual_html_imprimible()
            st.download_button(
                "🖨️ Descargar Manual (HTML → PDF)",
                data=html_man.encode("utf-8"),
                file_name="Manual_Uso_Fractaloteca_SIHCLI_POTER.html",
                mime="text/html",
                key="ft_dl_manual_html",
                type="primary",
                width="stretch",
            )

        st.markdown("#### 1. Mapa de las 9 Tipologías y Modos Recomendados")
        filas_m = []
        for tid, tinfo in ft.FRACTAL_TAXONOMY.items():
            sub0 = tinfo["subtipos"][0]
            filas_m.append({
                "Tipología": f"{tinfo['icono']} {tinfo['nombre']}",
                "Sub-escalas": f"{len(tinfo['subtipos'])} (ej. {sub0['nombre']})",
                "Modo sugerido": sub0["segmentacion_sugerida"],
                "Escala base": f"{sub0['ancho_tipico']} {sub0['unidad_default']}",
                "Métrica dimensional": tinfo["metrica_densidad_nombre"],
                "SEEA-EA": "Sí" if tinfo.get("alimenta_seea_ea") else "Solo Fractaloteca",
            })
        st.dataframe(pd.DataFrame(filas_m), width="stretch", hide_index=True)

        st.markdown("#### 2. Flujo de Trabajo Recomendado (5 Pasos Operativos)")
        st.markdown(
            "1. **Elige la fuente:** sube una fotografía/mapa, carga un patrón de calibración o usa **🛰️ Ingesta Directa desde Aleph (1 Clic)** sobre el territorio activo.\n"
            "2. **Selecciona Tipología y Sub-escala:** esto ajusta el 5° KPI, la matriz de lectura determinística y el rol experto de Gemini Vision.\n"
            "3. **Ajusta segmentación y escala física:** comprueba que la silueta y el esqueleto cian representen fielmente la red; calibra la escala en `mm`, `cm`, `m` o `km` (o deja el BBox WGS84 automático en ingesta Aleph).\n"
            "4. **Interpreta y exporta:** ejecuta la lectura multimodal si deseas visión + métricas, descarga la **Ficha HTML → PDF** o el **Paquete .ZIP (GeoJSON + GraphML + CSV)**.\n"
            "5. **Cataloga en PostGIS:** guarda la ficha con su **Sesión / Colección** para compararla luego en el **Atlas** y compilar el **Cuaderno de Sesión**."
        )

        st.markdown("#### 3. Guía Rápida de Resolución de Problemas")
        st.warning(
            "- **Densidad en unidades equivocadas (ej. m/m² en una cuenca):** Abre `📏 Calibración de Escala Física Real` y cambia la unidad a `km` (o desactiva escala si desconoces el ancho).\n"
            "- **R² inferior a 0.96 o máscara invertida:** Activa o desactiva `Trazos oscuros / fondo claro`, prueba el modo `Red lineal (Sato-Ridge)` para filamentos finos, o aplica un recorte ROI.\n"
            "- **GeoJSON en plano cartesiano local en vez de WGS84:** Para fotos de campo o mapas con escala en `m` o `km`, marca la casilla `Proyectar GeoJSON en WGS84` (o usa Ingesta Directa desde Aleph)."
        )

    # ------------------------------------------------------------------
    # TAB 3: FÓRMULAS CIENTÍFICAS Y BIBLIOGRAFÍA
    # ------------------------------------------------------------------
    with tab_form:
        st.markdown("#### 📐 Fundamento Matemático del Motor Determinístico")
        f1, f2 = st.columns(2)
        with f1:
            st.markdown("**1. Dimensión Fractal Proyectada (Box-Counting)**")
            st.latex(r"D_{2D} = \lim_{\varepsilon \to 0} \frac{\ln N(\varepsilon)}{\ln(1/\varepsilon)}, \quad D_{2D} \in [1.0, 2.0]")
            st.markdown("**2. Lacunaridad Multiescala (Homogeneidad de Vacíos)**")
            st.latex(r"\Lambda(\varepsilon) = \frac{\mathrm{Var}[M(\varepsilon)]}{(\mathbb{E}[M(\varepsilon)])^2} + 1")
            st.markdown("**3. Ley de Bifurcación de Horton–Strahler**")
            st.latex(r"R_b = \frac{1}{\Omega - 1} \sum_{\omega=1}^{\Omega - 1} \frac{N_\omega}{N_{\omega+1}}")
            st.markdown("**4. Regla de Conservación de Leonardo da Vinci**")
            st.latex(r"\rho_{DV} = \frac{\sum_{i} r_i^2}{r_0^2} \approx 1.0")
        with f2:
            st.markdown("**5. Densidad Física Escalada ($D_d$, $P_{21}$, Vial, Foliar)**")
            st.latex(r"\Delta s = \frac{\text{Ancho}_{\text{real}}}{W_{\text{px}}}, \quad D_{\text{red}} = \frac{L_{\text{px}} \cdot \Delta s}{A_{\text{hull,px}} \cdot \Delta s^2}")
            st.markdown("**6. Anisotropía Direccional Axial ($R$) y Entropía de Boeing ($H$)**")
            st.latex(r"R = \frac{\sqrt{\left(\sum w_i \cos 2\theta_i\right)^2 + \left(\sum w_i \sin 2\theta_i\right)^2}}{\sum w_i}, \quad H = -\frac{\sum p_k \ln p_k}{\ln(12)}")
            st.markdown("**7. Sinuosidad y Ciclos Cerrados (Anastomosis)**")
            st.latex(r"S = \frac{L_{\text{curva}}}{L_{\text{recta}}} \ge 1.0, \quad \mu = E - V + C")

        st.markdown("#### 📖 Referentes Científicos Principales")
        st.markdown(
            "- **Geometría Fractal:** Mandelbrot, B. (1982) *The Fractal Geometry of Nature*; Falconer, K. (2003) *Fractal Geometry*.\n"
            "- **Botánica y Biomímesis:** Leonardo da Vinci (*Códice Madrid / Leicester*); West, Brown & Enquist (1999); Murray, C. D. (1926); Aston (1979) & Gash (1979).\n"
            "- **Hidrología y Redes Fluviales:** Horton, R. E. (1945); Strahler, A. N. (1957); Hack, J. T. (1957); Rodríguez-Iturbe & Rinaldo (1997) *Fractal River Basins*.\n"
            "- **Morfología Urbana:** Batty, M. & Longley, P. (1994) *Fractal Cities*; Frankhauser, P. (1998); Boeing, G. (2019) *Urban Spatial Order: Street Network Orientation, Configuration, and Entropy*.\n"
            "- **Geología, Suelos y Fluidos:** Turcotte, D. L. (1997) *Fractals and Chaos in Geology and Geophysics*; Dershowitz ($P_{21}$); Perrier, Bird & Rieutord (1999); Lovejoy & Schertzer (1987).\n"
            "- **Paisaje y Micología:** McGarigal et al. (2012, *FRAGSTATS*); Boddy et al. (2009); UN SEEA-EA (2021)."
        )


if __name__ == "__main__":
    print("Ejecutando autodiagnóstico de fractal_manual_ui.py (Fase 5B)...")
    assert len(TALLER_8_PASOS) == 8
    h_man = construir_manual_html_imprimible()
    h_tal = construir_taller_html_imprimible()
    assert "<!DOCTYPE html>" in h_man and "@media print" in h_man and "Las 9 Tipologías" in h_man
    assert "<!DOCTYPE html>" in h_tal and "@media print" in h_tal and "Paso 8:" in h_tal
    print(f"  [Manual HTML -> PDF] OK ({len(h_man):,} chars)")
    print(f"  [Taller 8 Pasos PDF] OK ({len(h_tal):,} chars)")
    print("Autodiagnóstico Fase 5B completado con éxito.")