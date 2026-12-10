import os
import rasterio
from rasterio.mask import mask
import numpy as np

# FIX FORENSE: sin @st.cache_data (evita fugas de memoria), con guarda CRS,
# all_touched=True (clave para embalses/microcuencas <16 km² como Piedras Blancas)
# y respaldo por muestreo de centroide antes del fallback final.
def extraer_etp_mensual(gdf_poligono):
    '''
    Recorta los 12 mapas de ETP (TerraClimate) usando el polígono exacto
    y calcula el promedio mensual multianual puro en vivo y en directo.
    '''
    etp_mensual = []

    if gdf_poligono is None or gdf_poligono.empty:
        return [100.0] * 12

    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    dir_rasters = os.path.join(base_dir, "data", "rasters", "etp")

    gdf_work = gdf_poligono.copy()
    if gdf_work.crs is None:
        gdf_work = gdf_work.set_crs(epsg=4326)
    elif gdf_work.crs.to_epsg() != 4326:
        gdf_work = gdf_work.to_crs(epsg=4326)

    geometrias = [geom for geom in gdf_work.geometry if geom is not None and not geom.is_empty]
    if not geometrias:
        return [100.0] * 12

    try:
        centroide = gdf_work.unary_union.centroid
        coord_centroide = (float(centroide.x), float(centroide.y))
    except Exception:
        coord_centroide = None

    meses_nombres = [
        '01_Ene', '02_Feb', '03_Mar', '04_Abr', '05_May', '06_Jun',
        '07_Jul', '08_Ago', '09_Sep', '10_Oct', '11_Nov', '12_Dic'
    ]

    for mes in meses_nombres:
        ruta_raster = os.path.join(dir_rasters, f"ETP_TerraClimate_{mes}.tif")

        if not os.path.exists(ruta_raster):
            etp_mensual.append(100.0)
            continue

        try:
            with rasterio.open(ruta_raster) as src:
                nodata_val = src.nodata if src.nodata is not None else 0.0
                promedio_mes = np.nan

                try:
                    # all_touched=True garantiza lectura en cuencas o espejos pequeños (<1 píxel TerraClimate ~4 km)
                    out_image, _ = mask(src, geometrias, crop=True, all_touched=True)
                    out_image = out_image.astype(float)
                    out_image[(out_image == nodata_val) | (out_image <= 0.0) | (~np.isfinite(out_image))] = np.nan
                    if np.any(np.isfinite(out_image)):
                        promedio_mes = float(np.nanmean(out_image))
                except Exception:
                    promedio_mes = np.nan

                if np.isnan(promedio_mes) and coord_centroide is not None:
                    try:
                        val_c = float(next(src.sample([coord_centroide]))[0])
                        if np.isfinite(val_c) and val_c != nodata_val and val_c > 0.0:
                            promedio_mes = val_c
                    except Exception:
                        pass

                if np.isnan(promedio_mes):
                    etp_mensual.append(100.0)
                else:
                    etp_mensual.append(round(float(promedio_mes), 1))

        except Exception as e:
            print(f"Error procesando el mes {mes}: {e}")
            etp_mensual.append(100.0)

    return etp_mensual
