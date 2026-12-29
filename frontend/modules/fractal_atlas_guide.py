# frontend/modules/fractal_atlas_guide.py
"""
Guía de Interpretación Científica y Síntesis Dinámica del Atlas Comparativo
y Leyes de Escala Universales (SIHCLI-POTER — Fractaloteca).

Provee dos componentes modulares para `frontend/modules/fractaloteca_ui.py`:
  1. `render_guia_interpretacion_atlas(df_all)`:
       - Panel desplegable estructurado en 4 pestañas pedagógicas:
         (a) Espacio Morfométrico Universal (D_2D vs. Lacunaridad Λ)
         (b) Invarianza Multiescala (Escala física logarítmica vs. D_2D)
         (c) Distribuciones, Horton-Strahler, Regla de Da Vinci y Direccionalidad
         (d) Lectura Automática de tu Colección Actual (diagnóstico dinámico en vivo)
  2. `render_sintesis_comparador_atlas(df_cmp)`:
       - Tarjeta ejecutiva dinámica que traduce en prosa técnica el contraste
         entre las 2 a 4 fichas elegidas en el Comparador Lado a Lado.
"""

from __future__ import annotations

import html
import math
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd


def _esc(val: Any) -> str:
    return html.escape(str("" if val is None else val))


def _num(val: Any) -> Optional[float]:
    if val is None:
        return None
    try:
        fv = float(val)
        return None if (math.isnan(fv) or math.isinf(fv)) else fv
    except Exception:
        return None


def _nombre_ficha(r: Any) -> str:
    etq = str(r.get("especie_o_etiqueta") or r.get("nombre_muestra") or "").strip()
    ter = str(r.get("territorio") or "").strip()
    fid = r.get("id")
    base = etq or ter or f"Ficha #{fid}"
    return f"#{fid} · {base}" if fid is not None else base


def construir_lectura_dinamica_coleccion(df_all: pd.DataFrame) -> Dict[str, Any]:
    """
    Calcula un diagnóstico cuantitativo y textual sobre todas las fichas cargadas
    en el Atlas Comparativo (`df_all`), sin acoplamiento a Streamlit (testable en CLI).
    """
    if df_all is None or df_all.empty:
        return {"disponible": False, "bullets": [], "resumen_tipologias": pd.DataFrame()}

    bullets: List[str] = []
    n_tot = len(df_all)
    n_tips = int(df_all["tipologia"].nunique()) if "tipologia" in df_all.columns else 1
    bullets.append(
        f"<b>Cobertura del Atlas:</b> actualmente integras <b>{n_tot} fichas</b> distribuidas en "
        f"<b>{n_tips} tipología(s)</b> morfométricas."
    )

    df_d = df_all.dropna(subset=["dimension_fractal_2d"]).copy() if "dimension_fractal_2d" in df_all.columns else pd.DataFrame()
    if not df_d.empty:
        d_min = float(df_d["dimension_fractal_2d"].min())
        d_max = float(df_d["dimension_fractal_2d"].max())
        d_med = float(df_d["dimension_fractal_2d"].median())
        r_max = df_d.loc[df_d["dimension_fractal_2d"].idxmax()]
        r_min = df_d.loc[df_d["dimension_fractal_2d"].idxmin()]

        n_lin = int((df_d["dimension_fractal_2d"] < 1.35).sum())
        n_ram = int(((df_d["dimension_fractal_2d"] >= 1.35) & (df_d["dimension_fractal_2d"] < 1.70)).sum())
        n_com = int((df_d["dimension_fractal_2d"] >= 1.70).sum())

        bullets.append(
            f"<b>Espectro de ocupación espacial (D<sub>2D</sub>):</b> rango <b>{d_min:.3f} – {d_max:.3f}</b> "
            f"(mediana <b>{d_med:.3f}</b>) · Distribución por régimen: <b>{n_lin}</b> Lineal, "
            f"<b>{n_ram}</b> Ramificado y <b>{n_com}</b> Compacto. "
            f"Mayor llenado espacial: <i>{_esc(_nombre_ficha(r_max))}</i> (<b>{d_max:.3f}</b>); "
            f"menor: <i>{_esc(_nombre_ficha(r_min))}</i> (<b>{d_min:.3f}</b>)."
        )

    df_l = df_all.dropna(subset=["lacunaridad_media"]).copy() if "lacunaridad_media" in df_all.columns else pd.DataFrame()
    if not df_l.empty:
        l_max_r = df_l.loc[df_l["lacunaridad_media"].idxmax()]
        l_min_r = df_l.loc[df_l["lacunaridad_media"].idxmin()]
        bullets.append(
            f"<b>Textura y heterogeneidad de vacíos (Λ):</b> la estructura más heterogénea / con mayores vacíos es "
            f"<i>{_esc(_nombre_ficha(l_max_r))}</i> (<b>Λ = {float(l_max_r['lacunaridad_media']):.2f}</b>), "
            f"mientras la más uniforme y compacta es <i>{_esc(_nombre_ficha(l_min_r))}</i> "
            f"(<b>Λ = {float(l_min_r['lacunaridad_media']):.2f}</b>)."
        )

    if "escala_fisica_m" in df_all.columns and "dimension_fractal_2d" in df_all.columns:
        df_e = df_all.dropna(subset=["escala_fisica_m", "dimension_fractal_2d"]).copy()
        df_e = df_e[df_e["escala_fisica_m"] > 0]
        if len(df_e) >= 2:
            e_min = float(df_e["escala_fisica_m"].min())
            e_max = float(df_e["escala_fisica_m"].max())
            ordenes = math.log10(max(1.0, e_max / max(1e-6, e_min)))
            # Evaluar estabilidad de D_2D en la tipología más representada (usualmente hidrología)
            top_tip = str(df_e["tipologia"].value_counts().index[0])
            sub_t = df_e[df_e["tipologia"] == top_tip]
            iqr_d = float(sub_t["dimension_fractal_2d"].quantile(0.75) - sub_t["dimension_fractal_2d"].quantile(0.25)) if len(sub_t) >= 3 else float(sub_t["dimension_fractal_2d"].std() or 0.0)
            nota_inv = (
                "señal sólida de <b>invarianza de escala</b> (banda estrecha de D<sub>2D</sub>)"
                if iqr_d <= 0.14
                else "variación marcada de D<sub>2D</sub> entre escalas (indica cambios de régimen físico o intervención)"
            )
            bullets.append(
                f"<b>Invarianza Multiescala:</b> las fichas calibradas abarcan <b>{ordenes:.2f} órdenes de magnitud</b> "
                f"(de <b>{e_min:,.1f} m</b> a <b>{e_max:,.0f} m</b>). En la tipología dominante (<code>{_esc(top_tip)}</code>, "
                f"n={len(sub_t)}), la dispersión intercuartílica es <b>IQR(D<sub>2D</sub>) = {iqr_d:.3f}</b> → {nota_inv}."
            )

    # Tabla resumen por tipología
    filas_tip: List[Dict[str, Any]] = []
    if "tipologia" in df_all.columns:
        for tip_id, grp in df_all.groupby("tipologia"):
            d_v = grp["dimension_fractal_2d"].dropna() if "dimension_fractal_2d" in grp.columns else pd.Series(dtype=float)
            l_v = grp["lacunaridad_media"].dropna() if "lacunaridad_media" in grp.columns else pd.Series(dtype=float)
            p_v = grp["porosidad_optica_pct"].dropna() if "porosidad_optica_pct" in grp.columns else pd.Series(dtype=float)
            filas_tip.append({
                "Tipología": str(tip_id),
                "N_Fichas": int(len(grp)),
                "D2D_Mediana": round(float(d_v.median()), 3) if not d_v.empty else None,
                "D2D_Rango": f"{d_v.min():.2f}–{d_v.max():.2f}" if len(d_v) >= 2 else (f"{d_v.iloc[0]:.2f}" if len(d_v) == 1 else "—"),
                "Lacunaridad_Mediana": round(float(l_v.median()), 2) if not l_v.empty else None,
                "Porosidad_Mediana_pct": round(float(p_v.median()), 1) if not p_v.empty else None,
            })

    return {
        "disponible": True,
        "bullets": bullets,
        "resumen_tipologias": pd.DataFrame(filas_tip),
    }


def construir_sintesis_comparador_html(df_cmp: pd.DataFrame) -> str:
    """
    Genera una tarjeta HTML con lectura científica automática contrastando
    las 2 a 4 fichas elegidas en el Comparador Lado a Lado del Atlas.
    """
    if df_cmp is None or len(df_cmp) < 2:
        return ""

    bullets: List[str] = []

    # 1) Dimensión Fractal D_2D y R²
    d_rows = [( _nombre_ficha(r), _num(r.get("dimension_fractal_2d")), _num(r.get("r2_ajuste")) ) for _, r in df_cmp.iterrows()]
    d_valid = [x for x in d_rows if x[1] is not None]
    if len(d_valid) >= 2:
        d_valid.sort(key=lambda x: x[1], reverse=True)
        top_n, top_d, top_r2 = d_valid[0]
        low_n, low_d, low_r2 = d_valid[-1]
        diff_d = top_d - low_d
        if diff_d < 0.04:
            lec_d = (
                f"Ambas estructuras muestran una <b>complejidad fractal casi equivalente</b> "
                f"(<b>ΔD<sub>2D</sub> = {diff_d:.3f}</b>: <i>{_esc(top_n)}</i> = <b>{top_d:.4f}</b> vs. "
                f"<i>{_esc(low_n)}</i> = <b>{low_d:.4f}</b>), señal de organización espacial comparable."
            )
        else:
            lec_d = (
                f"<i>{_esc(top_n)}</i> exhibe mayor densidad de llenado y ramificación en el plano "
                f"(<b>D<sub>2D</sub> = {top_d:.4f}</b> frente a <b>{low_d:.4f}</b> en <i>{_esc(low_n)}</i>; "
                f"<b>ΔD<sub>2D</sub> = +{diff_d:.4f}</b>)."
            )
        r2_vals = [x[2] for x in d_valid if x[2] is not None]
        if r2_vals:
            min_r2 = min(r2_vals)
            cal_r2 = "ajuste fractal sobresaliente (ley de potencia muy limpia)" if min_r2 >= 0.985 else "ajuste fractal moderado"
            lec_d += f" La bondad de ajuste mínima es <b>R² = {min_r2:.4f}</b> ({cal_r2})."
        bullets.append(f"<li><b>🧬 Complejidad Espacial (D<sub>2D</sub> y R²):</b> {lec_d}</li>")

    # 2) Lacunaridad Λ y Porosidad Óptica
    l_rows = [( _nombre_ficha(r), _num(r.get("lacunaridad_media")), _num(r.get("porosidad_optica_pct")) ) for _, r in df_cmp.iterrows()]
    l_valid = [x for x in l_rows if x[1] is not None]
    if len(l_valid) >= 2:
        l_valid.sort(key=lambda x: x[1], reverse=True)
        hi_n, hi_l, hi_p = l_valid[0]
        lo_n, lo_l, lo_p = l_valid[-1]
        por_txt = ""
        if hi_p is not None and lo_p is not None:
            por_txt = f" (porosidad óptica: <b>{hi_p:.1f}%</b> vs. <b>{lo_p:.1f}%</b>)"
        if abs(hi_l - lo_l) < 0.25:
            lec_l = (
                f"Textura de vacíos muy similar entre fichas (<b>Λ = {hi_l:.2f}</b> vs. <b>{lo_l:.2f}</b>){por_txt}: "
                "el espaciamiento entre ramas/cauces responde a un patrón homogéneo."
            )
        else:
            lec_l = (
                f"<i>{_esc(hi_n)}</i> presenta <b>mayor lacunaridad (Λ = {hi_l:.3f} vs. {lo_l:.3f}</b> en <i>{_esc(lo_n)}</i>){por_txt}, "
                "indicando vacíos internos más amplios, mayor separación entre tributarios/parches o mayor heterogeneidad espacial."
            )
        bullets.append(f"<li><b>🕳️ Lacunaridad (Λ) y Porosidad:</b> {lec_l}</li>")

    # 3) Jerarquía Horton-Strahler (Orden y Rb) + Sinuosidad / Da Vinci
    ord_rows = [( _nombre_ficha(r), _num(r.get("orden_strahler_max")), _num(r.get("relacion_bifurcacion_rb")) ) for _, r in df_cmp.iterrows()]
    ord_valid = [x for x in ord_rows if x[1] is not None and x[1] > 0]
    if len(ord_valid) >= 2:
        ords = [int(round(x[1])) for x in ord_valid]
        if len(set(ords)) == 1:
            txt_o = f"Todas comparten el mismo <b>Orden de Horton–Strahler ({ords[0]})</b>, lo que permite una comparación topológica directa sin sesgo de orden."
        else:
            ord_valid.sort(key=lambda x: x[1], reverse=True)
            txt_o = f"<i>{_esc(ord_valid[0][0])}</i> alcanza mayor jerarquía (<b>Orden {int(round(ord_valid[0][1]))}</b> vs. <b>Orden {int(round(ord_valid[-1][1]))}</b> en <i>{_esc(ord_valid[-1][0])}</i>)."
        rbs = [(x[0], x[2]) for x in ord_valid if x[2] is not None and x[2] > 0]
        if rbs:
            rb_str = " · ".join(f"<i>{_esc(n)}</i>: R<sub>b</sub>=<b>{v:.2f}</b>" for n, v in rbs)
            alerta_rb = " (R<sub>b</sub> > 5 sugiere fuerte control estructural/tectónico)" if any(v > 5.0 for _, v in rbs) else " (en rango fluvial natural 3.0–5.0)"
            txt_o += f" Bifurcación: {rb_str}{alerta_rb}."
        bullets.append(f"<li><b>🌿 Jerarquía Topológica (Horton–Strahler):</b> {txt_o}</li>")

    # 4) Relación de Escalas Físicas (si están calibradas)
    esc_rows = [( _nombre_ficha(r), _num(r.get("escala_fisica_m")) ) for _, r in df_cmp.iterrows()]
    esc_valid = [x for x in esc_rows if x[1] is not None and x[1] > 0]
    if len(esc_valid) >= 2:
        esc_valid.sort(key=lambda x: x[1], reverse=True)
        ratio_e = esc_valid[0][1] / max(1e-6, esc_valid[-1][1])
        if ratio_e >= 2.0:
            bullets.append(
                f"<li><b>📏 Salto de Escala Física:</b> estás contrastando dominios con una razón de escala de "
                f"<b>{ratio_e:,.1f}×</b> (<b>{esc_valid[0][1]:,.0f} m</b> en <i>{_esc(esc_valid[0][0])}</i> vs. "
                f"<b>{esc_valid[-1][1]:,.1f} m</b> en <i>{_esc(esc_valid[-1][0])}</i>). "
                "Si D<sub>2D</sub> y R<sub>b</sub> se mantienen cercanos pese a este salto de tamaño, estás observando "
                "<b>invarianza de escala real</b> en el territorio.</li>"
            )
        else:
            bullets.append(
                f"<li><b>📏 Escala Física Comparable:</b> las escenas tienen anchos físicos del mismo orden "
                f"(<b>{esc_valid[-1][1]:,.0f} – {esc_valid[0][1]:,.0f} m</b>), por lo que las diferencias observadas "
                "obedecen a geomorfología, litología o intervención antrópica y no al tamaño de la ventana.</li>"
            )

    if not bullets:
        return ""

    return (
        '<div style="border:1px solid #cbd5e1;border-left:5px solid #0f766e;border-radius:10px;'
        'padding:11px 15px;background:#f8fafc;margin:10px 0 14px 0;">'
        '<div style="font-weight:700;font-size:0.90rem;color:#0f172a;margin-bottom:5px;">'
        '🧠 Síntesis Interpretativa Automática del Comparador Lado a Lado</div>'
        '<ul style="margin:0;padding-left:18px;font-size:0.82rem;color:#334155;line-height:1.54;">'
        + "".join(bullets)
        + "</ul></div>"
    )


def render_guia_interpretacion_atlas(df_all: pd.DataFrame) -> None:
    """
    Renderiza en Streamlit la Guía Pedagógica y Científica del Atlas Comparativo
    (desplegable en 4 pestañas + diagnóstico dinámico de la colección activa).
    """
    import streamlit as st

    with st.expander("📖 Guía de Interpretación Científica del Atlas Comparativo y Leyes de Escala", expanded=False):
        st.caption(
            "Manual operativo para leer las leyes universales que emergen al comparar redes hídricas, relieve, "
            "coberturas vegetales y tramas urbanas sobre un mismo plano morfométrico."
        )
        t_esp, t_inv, t_box, t_col = st.tabs([
            "1️⃣ Espacio D₂D vs. Λ",
            "2️⃣ Invarianza Multiescala",
            "3️⃣ Boxplots, Horton y Da Vinci",
            "4️⃣ Lectura de tu Colección Actual",
        ])

        with t_esp:
            st.markdown(
                "El **Espacio Morfométrico Universal** ubica cualquier objeto natural o territorial mediante dos coordenadas ortogonales:\n"
                "* **Eje X — Dimensión Fractal Proyectada ($D_{2D} \\in [1.0, 2.0]$):** cuantifica qué tan eficientemente "
                "la estructura llena el plano 2D (método *Box-Counting*). A mayor $D_{2D}$, mayor ramificación, densidad o compacidad.\n"
                "* **Eje Y — Lacunaridad ($\\Lambda \\ge 1.0$):** mide el **tamaño y heterogeneidad de los vacíos (huecos)** entre ramas o parches. "
                "Dos cuencas pueden tener la misma $D_{2D}$, pero la que tenga mayor $\\Lambda$ presenta vacíos más grandes, asimetría o fragmentación."
            )
            df_reg = pd.DataFrame([
                {
                    "Región del Plano": "🟦 Lineal (D₂D: 1.00 – 1.35)",
                    "Significado Físico": "Trazos simples, baja ramificación o canales encajonados",
                    "Ejemplos Territoriales": "Quebrada recta en cañón tectónico, falla aislada, corredor vial lineal",
                    "Lectura de Gestión": "Alta velocidad de flujo si es cauce; baja conectividad lateral",
                },
                {
                    "Región del Plano": "🟩 Ramificado (D₂D: 1.35 – 1.70)",
                    "Significado Físico": "Redes jerárquicas óptimas de transporte de agua, savia o energía",
                    "Ejemplos Territoriales": "Cuencas hidrográficas andinas (AMVA, R. Tonusco), copas de árboles, redes dendríticas",
                    "Lectura de Gestión": "Zona óptima natural; comparar Λ y porosidad revela presión de encajonamiento o fragmentación",
                },
                {
                    "Región del Plano": "🟢 Compacto (D₂D: 1.70 – 2.00)",
                    "Significado Físico": "Estructuras muy densas que saturan casi todo el plano (baja Λ)",
                    "Ejemplos Territoriales": "Dosel de bosque continuo, macizo rocoso denso, trama urbana consolidada",
                    "Lectura de Gestión": "En bosques indica matriz conservada; en zonas urbanas indica alta impermeabilización (priorizar SUDS)",
                },
            ])
            st.dataframe(df_reg, width="stretch", hide_index=True)
            st.info(
                "💡 **Regla rápida de lectura diagonal:** al moverte de **arriba-izquierda** ($D_{2D}$ bajo, $\\Lambda$ alta = disperso/fragmentado) "
                "hacia **abajo-derecha** ($D_{2D}$ alto, $\\Lambda$ baja = denso/uniforme), aumenta la ocupación continua del espacio y se reducen los vacíos."
            )

        with t_inv:
            st.markdown(
                "El gráfico de **Invarianza Multiescala** enfrenta el **ancho real de la escena en metros (escala logarítmica)** contra **$D_{2D}$**, "
                "permitiendo ver en un solo lienzo desde un objeto de `10 m` (una copa o microtramo) hasta una cuenca de `50,000 m`:\n"
                "* **Banda horizontal estable (invarianza de escala):** cuando fichas de la misma tipología mantienen $D_{2D}$ dentro de una franja "
                "estrecha a lo largo de varios órdenes de magnitud, confirma que el sistema obedece una **ley de escala autosimilar** "
                "(los pequeños tributarios replican estadísticamente la arquitectura de la cuenca mayor).\n"
                "* **Saltos o rupturas de tendencia:** una ficha que cae o sube bruscamente respecto a la banda de su tipología suele señalar:\n"
                "  1. **Cambio de régimen geomorfológico** (p. ej. paso de vertiente empinada a llanura aluvial).\n"
                "  2. **Control tectónico / litológico fuerte** (fallas que fuerzan redes paralelas o enrejadas).\n"
                "  3. **Intervención antrópica** (canalizaciones, embalses o urbanización que rompen la geometría natural)."
            )

        with t_box:
            st.markdown("Cómo interpretar los **Boxplots por Tipología**, la **Tabla Comparativa** y el **Radar + Rosa Direccional**:")
            df_ind = pd.DataFrame([
                {"Indicador": "Bondad de ajuste (R²)", "Rango típico": "0.97 – 0.999", "Cómo interpretarlo": "R² ≥ 0.99 confirma comportamiento fractal genuino en todas las escalas de caja evaluadas."},
                {"Indicador": "Porosidad óptica (%)", "Rango típico": "10% – 90%", "Cómo interpretarlo": "Fracción de fondo abierto sin trazo. En redes hídricas suele ser alta (80–90%); en bosques densos es baja (<35%)."},
                {"Indicador": "Orden Horton–Strahler", "Rango típico": "1 a 7", "Cómo interpretarlo": "Jerarquía de la red. Comparar dos cuencas del mismo orden (p. ej. Orden 5) permite aislar diferencias puras de forma y litología."},
                {"Indicador": "Bifurcación (Rb)", "Rango típico": "3.0 – 5.0", "Cómo interpretarlo": "Ley de Horton. Valores 3–5 = drenaje natural equilibrado; Rb > 5 sugiere fuerte control geológico/estructural y picos de caudal agudos."},
                {"Indicador": "Ángulo mediano (°)", "Rango típico": "45° – 78°", "Cómo interpretarlo": "Ángulos agudos (<50°) reflejan laderas empinadas o drenaje paralelo; ángulos abiertos (~70–90°) sugieren control por diaclasas o baja pendiente."},
                {"Indicador": "Regla de Da Vinci (ρ)", "Rango típico": "≈ 1.0", "Cómo interpretarlo": "Conservación del área transversal en bifurcaciones (d₀² ≈ d₁² + d₂²). Cercanía a 1.0 refleja eficiencia hidráulica/biológica."},
                {"Indicador": "Entropía (H) y Anisotropía (R)", "Rango típico": "H: 0–1 · R: 0–1", "Cómo interpretarlo": "H alta / R baja = patrón dendrítico isótropo (roca homogénea). H baja / R alta = dirección preferencial impuesta por fallas o pendiente regional."},
                {"Indicador": "Sinuosidad y Anastomosis", "Rango típico": "Sin ≥ 1.0", "Cómo interpretarlo": "Sinuosidad ≈ 1.0–1.15 = cauces rectos/torrenciales; >1.3 = meándricos. Ciclos cerrados altos indican trenzamiento, humedales o malla vial urbana."},
            ])
            st.dataframe(df_ind, width="stretch", hide_index=True)

        with t_col:
            lec = construir_lectura_dinamica_coleccion(df_all)
            if not lec["disponible"]:
                st.info("Guarda al menos 2 fichas en el Laboratorio para activar el diagnóstico automático de tu colección.")
            else:
                st.markdown(
                    '<div style="border:1px solid #cbd5e1;border-left:5px solid #0284c7;border-radius:10px;'
                    'padding:10px 14px;background:#f8fafc;margin-bottom:10px;">'
                    '<div style="font-weight:700;font-size:0.88rem;color:#0f172a;margin-bottom:4px;">'
                    '📡 Lectura Automática de tus Fichas Activas en el Atlas</div>'
                    '<ul style="margin:0;padding-left:18px;font-size:0.81rem;color:#334155;line-height:1.52;">'
                    + "".join(f"<li>{b}</li>" for b in lec["bullets"])
                    + "</ul></div>",
                    unsafe_allow_html=True,
                )
                df_rt = lec["resumen_tipologias"]
                if df_rt is not None and not df_rt.empty:
                    st.markdown("**Resumen estadístico por tipología en el Atlas:**")
                    st.dataframe(df_rt, width="stretch", hide_index=True)


def render_sintesis_comparador_atlas(df_cmp: pd.DataFrame) -> None:
    """Muestra la tarjeta de síntesis científica automática debajo de la tabla del Comparador."""
    import streamlit as st

    box_html = construir_sintesis_comparador_html(df_cmp)
    if box_html:
        st.markdown(box_html, unsafe_allow_html=True)
