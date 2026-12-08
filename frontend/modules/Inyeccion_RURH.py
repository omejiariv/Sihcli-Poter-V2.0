import streamlit as st
import pandas as pd
from sqlalchemy import text
from modules.db_manager import get_engine


def renderizar_inyeccion_rurh():
    st.markdown("### 🏭 Centro de Control y Consolidación RURH / SIRH (PostGIS)")
    st.info(
        "Las tablas maestras **rurh_concesiones_maestra** y **rurh_vertimientos_maestra** se "
        "sincronizan automáticamente cada 6 meses (1 ene / 1 jul) desde las APIs oficiales de "
        "Corantioquia y SIRH-IDEAM (Corantioquia, Cornare, Corpourabá, AMVA y ANLA). "
        "Usa este panel para auditar el último lote y recalcular el cruce espacial con cuencas "
        "(**nss3 / Territorio**) y la tabla consolidada **matriz_presiones_rurh** en PostGIS."
    )

    engine = get_engine()
    if engine is None:
        st.error("❌ No hay conexión activa con PostgreSQL / Supabase.")
        return

    try:
        with engine.connect() as conn:
            df_log = pd.read_sql(
                text(
                    "SELECT id, lote_sync, ejecutado_en, estado, detalle "
                    "FROM public.rurh_sync_log ORDER BY id DESC LIMIT 5"
                ),
                conn,
            )
            df_conc_res = pd.read_sql(
                text(
                    "SELECT autoridad, qa_clase, COUNT(*) AS registros, "
                    "ROUND(SUM(q_m3s)::numeric, 3) AS q_bruto_m3s, "
                    "ROUND(SUM(q_m3s * f_cons)::numeric, 3) AS q_consuntivo_m3s, "
                    "COUNT(nss3) AS con_cuenca_nss3 "
                    "FROM public.rurh_concesiones_maestra "
                    "GROUP BY 1, 2 ORDER BY 1, 4 DESC"
                ),
                conn,
            )
            df_vert_res = pd.read_sql(
                text(
                    "SELECT autoridad, qa_clase, COUNT(*) AS registros, "
                    "ROUND(SUM(q_vert_m3s)::numeric, 3) AS q_vert_m3s, "
                    "COUNT(nss3) AS con_cuenca_nss3 "
                    "FROM public.rurh_vertimientos_maestra "
                    "GROUP BY 1, 2 ORDER BY 1, 4 DESC"
                ),
                conn,
            )
    except Exception as e:
        st.error(f"🚨 Error consultando matrices maestras RURH: {e}")
        return

    if not df_log.empty:
        ult = df_log.iloc[0]
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Último Lote Sync", str(ult["lote_sync"]))
        c2.metric("Estado", str(ult["estado"]))
        c3.metric("Concesiones Maestras", f"{int(df_conc_res['registros'].sum()):,}")
        c4.metric("Vertimientos Maestros", f"{int(df_vert_res['registros'].sum()):,}")
    else:
        st.warning("⚠️ Aún no hay registros en rurh_sync_log.")

    col_a, col_b = st.columns(2)
    with col_a:
        st.markdown("#### 💧 Resumen Concesiones (rurh_concesiones_maestra)")
        st.dataframe(df_conc_res, width="stretch", hide_index=True)
    with col_b:
        st.markdown("#### 🚱 Resumen Vertimientos (rurh_vertimientos_maestra)")
        st.dataframe(df_vert_res, width="stretch", hide_index=True)

    st.divider()
    st.markdown("#### 🗺️ Consolidación Espacial PostGIS → Cuencas (NSS3) y matriz_presiones_rurh")
    st.caption(
        "Cruza espacialmente en PostgreSQL los puntos de concesiones y vertimientos contra "
        "`public.cuencas`, asigna `nss3` y `Territorio`, y regenera `public.matriz_presiones_rurh` "
        "únicamente con demanda consuntiva vigente depurada."
    )

    if st.button(
        "🚀 Ejecutar Cruce Espacial PostGIS y Actualizar matriz_presiones_rurh",
        type="primary",
        width="stretch",
    ):
        try:
            with st.spinner("Ejecutando cruce espacial PostGIS y recalculando presiones por cuenca..."):
                with engine.begin() as conn:
                    res = conn.execute(text("SELECT public.sync_rurh_cuencas_y_presiones()")).scalar()
                st.cache_data.clear()
            st.balloons()
            st.success(f"✅ Consolidación PostGIS completada: {res}")

            with engine.connect() as conn:
                df_top = pd.read_sql(
                    text(
                        'SELECT * FROM public.matriz_presiones_rurh '
                        'ORDER BY "Presion_Total_RURH_m3s" DESC NULLS LAST LIMIT 25'
                    ),
                    conn,
                )
            with st.expander("👁️ Top 25 Cuencas en matriz_presiones_rurh (Consuntivo Depurado)", expanded=True):
                st.dataframe(df_top, width="stretch", hide_index=True)
        except Exception as e:
            st.error(f"🚨 Error ejecutando public.sync_rurh_cuencas_y_presiones(): {e}")

    with st.expander("📜 Historial de Sincronizaciones Semestrales (rurh_sync_log)"):
        st.dataframe(df_log, width="stretch", hide_index=True)