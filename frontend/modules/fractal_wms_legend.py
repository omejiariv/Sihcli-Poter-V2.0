# frontend/modules/fractal_wms_legend.py
"""
Utilidades Cartográficas Compartidas (SIHCLI-POTER v4):
  1. Resolución dinámica y jerárquica de nombres de capa WMS vía `GetCapabilities`
     (recorre recursivamente el árbol `<Layer>` heredando títulos de grupos padre,
     p. ej. `Antioquia` en `Geologia_Por_Departamentos`, y resuelve índices válidos
     para `Mapa_Geologico_Colombia_V2023` y `Amenaza_Movimientos_Masa_100K`).
  2. Control Nativo Leaflet `L.Control({position: 'bottomleft'})` de Leyenda
     Cartográfica Dinámica y Plegable (`Convenciones por Capa`) implementado como
     `branca.element.MacroElement` (`m.add_child(...)`):
       - Visible dentro de `st_folium`, Pantalla Completa `[ ⛶ ]` y `.HTML`.
       - Sincronizado en vivo con `overlayadd` / `overlayremove`.
       - Carga perezosa (`lazy-load`) de la simbología oficial **`GetLegendGraphic`**
         del SGC únicamente al activar una capa WMS (0 bytes de red mientras esté
         apagada; degradación silenciosa si no hay señal).
"""

from __future__ import annotations

import functools
import json
import xml.etree.ElementTree as ET
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlencode

SGC_WMS_MGC_2023 = (
    "https://srvags.sgc.gov.co/arcgis/services/Mapa_Geologico_Colombia/"
    "Mapa_Geologico_Colombia_V2023/MapServer/WMSServer"
)
SGC_WMS_MOV_MASA_100K = (
    "https://srvags.sgc.gov.co/arcgis/services/Mapa_Nacional_Amenaza_Mov_Masa_100K/"
    "Mapa_Nacional_Amenaza_Movimientos_Masa_100K/MapServer/WMSServer"
)
SGC_WMS_ANTIOQUIA_DEPTO = (
    "https://srvags.sgc.gov.co/arcgis/services/Geologia/"
    "Geologia_Por_Departamentos/MapServer/WMSServer"
)


def _extraer_hojas_wms_recursivo(xml_bytes: bytes) -> Tuple[List[Tuple[str, str, str]], str]:
    """
    Parsea un XML WMS `GetCapabilities` de forma recursiva y retorna:
      `(lista_de_(name, title, ruta_ancestros_completa), version_wms)`.
    """
    root = ET.fromstring(xml_bytes)
    ver = str(root.attrib.get("version") or "1.1.1").strip()
    if ver not in ("1.1.1", "1.3.0"):
        ver = "1.1.1"

    def _tag(el: Any) -> str:
        return el.tag.split("}", 1)[-1] if "}" in el.tag else el.tag

    hojas: List[Tuple[str, str, str]] = []

    def _walk_layer(layer_el: Any, ancestors: List[str]) -> None:
        name_v, title_v = "", ""
        child_layers = []
        for sub in layer_el:
            tg = _tag(sub)
            if tg == "Name" and sub.text and not name_v:
                name_v = sub.text.strip()
            elif tg == "Title" and sub.text and not title_v:
                title_v = sub.text.strip()
            elif tg == "Layer":
                child_layers.append(sub)

        new_anc = ancestors + ([title_v] if title_v else [])
        if child_layers:
            for cl in child_layers:
                _walk_layer(cl, new_anc)
        elif name_v and name_v.lower() != "default":
            hojas.append((name_v, title_v, " / ".join(new_anc)))

    def _walk(node: Any, ancestors: List[str]) -> None:
        for ch in node:
            if _tag(ch) == "Layer":
                _walk_layer(ch, ancestors)
            else:
                _walk(ch, ancestors)

    _walk(root, [])
    return hojas, ver


@functools.lru_cache(maxsize=32)
def resolver_capas_wms_capabilities(
    wms_url: str,
    palabras_clave: Tuple[str, ...] = (),
    fallback: str = "0",
    max_capas: int = 12,
    timeout: int = 5,
    palabras_ancestro: Tuple[str, ...] = (),
) -> Tuple[str, str]:
    """
    Consulta `GetCapabilities` del servicio WMS y devuelve `(layers_csv, version_sugerida)`.
    """
    try:
        import requests

        r = requests.get(
            wms_url,
            params={"SERVICE": "WMS", "REQUEST": "GetCapabilities"},
            headers={"User-Agent": "SIHCLI-POTER-GIS/2.7"},
            timeout=timeout,
        )
        if r.status_code != 200 or not r.text or "<" not in r.text:
            return fallback, "1.1.1"

        hojas, ver = _extraer_hojas_wms_recursivo(r.content)
        if not hojas:
            return fallback, ver

        candidatas = hojas
        if palabras_ancestro:
            kws_a = [k.lower() for k in palabras_ancestro if k]
            hits_a = [h for h in hojas if any(k in h[2].lower() or k in h[1].lower() for k in kws_a)]
            if hits_a:
                candidatas = hits_a

        no_anot = [
            h for h in candidatas
            if not any(a in h[1].lower() for a in ("anot", "label", "etiquet", "annotation"))
        ]
        pool = no_anot if no_anot else candidatas

        if palabras_clave:
            kws = [k.lower() for k in palabras_clave if k]
            hits = [
                nm for nm, ti, path_f in pool
                if any(k in ti.lower() or k in nm.lower() or k in path_f.lower() for k in kws)
            ]
            if hits:
                return ",".join(hits[:max_capas]), ver

        return ",".join([nm for nm, _, _ in pool[:max_capas]]), ver
    except Exception:
        return fallback, "1.1.1"


def construir_urls_getlegendgraphic(
    wms_url: str,
    layers_csv: str,
    max_imgs: int = 3,
    version: str = "1.1.1",
) -> List[str]:
    """
    Construye URLs WMS `GetLegendGraphic` (1 por cada capa hoja hasta `max_imgs`)
    compatibles con ArcGIS Server WMSServer del SGC.
    """
    ids = [x.strip() for x in str(layers_csv or "").split(",") if x.strip()]
    urls: List[str] = []
    for lid in ids[: max(1, int(max_imgs))]:
        qs = urlencode({
            "SERVICE": "WMS",
            "VERSION": version,
            "REQUEST": "GetLegendGraphic",
            "FORMAT": "image/png",
            "LAYER": lid,
            "SLD_VERSION": "1.1.0",
        })
        sep = "&" if "?" in wms_url else "?"
        urls.append(f"{wms_url}{sep}{qs}")
    return urls


def agregar_capas_sgc_wms_a_mapa(
    m: Any,
    incluir_mov_masa: bool = True,
    opacidad_geo: float = 0.65,
    opacidad_mm: float = 0.58,
) -> None:
    """
    Agrega al mapa Folium las capas WMS oficiales del Servicio Geológico Colombiano (SGC)
    y registra en `m._sihcli_sgc_legends` las URLs `GetLegendGraphic` para que
    `agregar_leyenda_dinamica_folium()` las cargue de forma perezosa solo al activar cada capa.
    """
    import folium

    sgc_legends: List[Dict[str, Any]] = []

    # 1) Mapa Geológico de Colombia V2023 (Unidades Cronoestratigráficas + Fallas)
    l_mgc, _ = resolver_capas_wms_capabilities(
        SGC_WMS_MGC_2023,
        palabras_clave=("cronoestrat", "unidad", "geolog", "falla"),
        fallback="0,1,2,3,5,6,7,8,9,10",
        max_capas=12,
    )
    name_mgc = "🪨 Mapa Geológico Oficial SGC V2023 (WMS)"
    folium.WmsTileLayer(
        url=SGC_WMS_MGC_2023,
        name=name_mgc,
        layers=l_mgc,
        fmt="image/png",
        transparent=True,
        version="1.1.1",
        attr="Servicio Geológico Colombiano (SGC)",
        overlay=True,
        control=True,
        show=False,
        opacity=opacidad_geo,
    ).add_to(m)
    sgc_legends.append({
        "titulo": "🪨 Simbología Oficial SGC V2023",
        "match": "SGC V2023",
        "urls": construir_urls_getlegendgraphic(SGC_WMS_MGC_2023, l_mgc, max_imgs=3),
        "fallback_items": [
            {"color": "#eab308", "label": "Depósitos Cuaternarios (Aluvial/Coluvial)"},
            {"color": "#dc2626", "label": "Rocas Ígneas Plutónicas (Batolitos/Stocks)"},
            {"color": "#9333ea", "label": "Ígneas Volcánicas / Ultramáficas"},
            {"color": "#0d9488", "label": "Rocas Metamórficas (Esquistos/Anfibolitas)"},
            {"color": "#2563eb", "label": "Rocas Sedimentarias"},
        ],
    })

    # 2) Geología por Departamentos SGC — filtrado al grupo padre "Antioquia"
    l_ant, _ = resolver_capas_wms_capabilities(
        SGC_WMS_ANTIOQUIA_DEPTO,
        palabras_ancestro=("antioquia",),
        palabras_clave=(),
        fallback="2,3,4",
        max_capas=10,
    )
    name_ant = "🗺️ Geología Antioquia SGC Departamental (WMS)"
    folium.WmsTileLayer(
        url=SGC_WMS_ANTIOQUIA_DEPTO,
        name=name_ant,
        layers=l_ant,
        fmt="image/png",
        transparent=True,
        version="1.1.1",
        attr="Servicio Geológico Colombiano (SGC)",
        overlay=True,
        control=True,
        show=False,
        opacity=opacidad_geo,
    ).add_to(m)
    sgc_legends.append({
        "titulo": "🗺️ Simbología Geología Antioquia (SGC)",
        "match": "SGC Departamental",
        "urls": construir_urls_getlegendgraphic(SGC_WMS_ANTIOQUIA_DEPTO, l_ant, max_imgs=3),
        "fallback_items": [
            {"color": "#eab308", "label": "Depósitos Cuaternarios (Aluvial/Coluvial)"},
            {"color": "#dc2626", "label": "Rocas Ígneas Plutónicas (Batolitos/Stocks)"},
            {"color": "#9333ea", "label": "Ígneas Volcánicas / Ultramáficas"},
            {"color": "#0d9488", "label": "Rocas Metamórficas (Esquistos/Anfibolitas)"},
            {"color": "#2563eb", "label": "Rocas Sedimentarias"},
        ],
    })

    # 3) Mapa Nacional de Amenaza por Movimientos en Masa 100K
    #    Confirmado vía REST MapServer: Layer 3 = `Amenaza_Departamento_Municipios`
    #    (Layers 0=Pais, 1=Municipios_100K, 2=Departamentos_100K, 4=Grilla son solo contornos).
    if incluir_mov_masa:
        l_mm, _ = resolver_capas_wms_capabilities(
            SGC_WMS_MOV_MASA_100K,
            palabras_clave=("amenaza", "mov", "masa"),
            fallback="3",
            max_capas=2,
            timeout=5,
        )
        name_mm = "⚠️ Amenaza Mov. en Masa 100K SGC (WMS)"
        folium.WmsTileLayer(
            url=SGC_WMS_MOV_MASA_100K,
            name=name_mm,
            layers=l_mm,
            fmt="image/png",
            transparent=True,
            version="1.1.1",
            attr="Servicio Geológico Colombiano (SGC)",
            overlay=True,
            control=True,
            show=False,
            opacity=opacidad_mm,
        ).add_to(m)
        sgc_legends.append({
            "titulo": "⚠️ Simbología Amenaza Mov. en Masa 100K (SGC)",
            "match": "Amenaza Mov. en Masa",
            "urls": construir_urls_getlegendgraphic(SGC_WMS_MOV_MASA_100K, l_mm, max_imgs=2),
            "fallback_items": [
                {"color": "#dc2626", "label": "Muy Alta (SGC 100K)"},
                {"color": "#f97316", "label": "Alta (SGC 100K)"},
                {"color": "#facc15", "label": "Media (SGC 100K)"},
                {"color": "#86efac", "label": "Baja / Muy Baja (SGC 100K)"},
            ],
        })

    try:
        setattr(m, "_sihcli_sgc_legends", sgc_legends)
    except Exception:
        pass


# ==============================================================================
# 2. LEYENDA CARTOGRÁFICA NATIVA LEAFLET (`L.Control`) + LAZY `GetLegendGraphic`
# ==============================================================================
_LEAFLET_LEGEND_SCRIPT_TMPL = r"""
{% macro script(this, kwargs) %}
(function() {
  var mapObj = {{ this._parent.get_name() }};
  var cfg = {{ this.cfg_json }};
  if (!mapObj || typeof L === 'undefined') { return; }

  var DynamicLegend = L.Control.extend({
    options: { position: 'bottomleft' },
    onAdd: function(map) {
      var div = L.DomUtil.create('div', 'sihcli-dynamic-legend leaflet-bar');
      div.style.cssText = [
        'background:rgba(255,255,255,0.95)',
        'border:1px solid #94a3b8',
        'border-radius:9px',
        'padding:8px 11px',
        'font-family:"Segoe UI",Arial,sans-serif',
        'font-size:11px',
        'color:#1e293b',
        'box-shadow:0 3px 10px rgba(15,23,42,0.24)',
        'max-width:320px',
        'max-height:48vh',
        'overflow-y:auto',
        'line-height:1.38',
        'pointer-events:auto'
      ].join(';');

      var hdr = document.createElement('div');
      hdr.style.cssText = 'display:flex;justify-content:space-between;align-items:center;gap:10px;';

      var titWrap = document.createElement('div');
      var titEl = document.createElement('div');
      titEl.style.cssText = 'font-weight:700;font-size:11.5px;color:#0f172a;';
      titEl.textContent = '📖 ' + (cfg.titulo || 'Convenciones');
      titWrap.appendChild(titEl);

      if (cfg.subtitulo) {
        var subEl = document.createElement('div');
        subEl.style.cssText = 'font-size:9.8px;color:#475569;margin-top:1px;';
        subEl.textContent = cfg.subtitulo;
        titWrap.appendChild(subEl);
      }
      hdr.appendChild(titWrap);

      var btn = document.createElement('button');
      btn.type = 'button';
      btn.title = 'Plegar / desplegar convenciones';
      btn.textContent = cfg.plegada ? '+' : '−';
      btn.style.cssText = [
        'border:1px solid #cbd5e1',
        'background:#f8fafc',
        'color:#0f172a',
        'border-radius:5px',
        'width:22px',
        'height:20px',
        'cursor:pointer',
        'font-weight:700',
        'line-height:1',
        'padding:0',
        'flex-shrink:0'
      ].join(';');
      hdr.appendChild(btn);
      div.appendChild(hdr);

      var body = document.createElement('div');
      body.style.display = cfg.plegada ? 'none' : 'block';
      div.appendChild(body);

      btn.addEventListener('click', function(ev) {
        ev.preventDefault();
        ev.stopPropagation();
        if (body.style.display === 'none') {
          body.style.display = 'block';
          btn.textContent = '−';
        } else {
          body.style.display = 'none';
          btn.textContent = '+';
        }
      });

      var rules = [];

      // 1) Secciones vectoriales / raster locales
      (cfg.secciones || []).forEach(function(sec) {
        var secDiv = document.createElement('div');
        secDiv.style.cssText = 'margin-top:6px;padding-top:5px;border-top:1px solid #e2e8f0;';
        secDiv.style.display = sec.visible_inicial ? 'block' : 'none';

        var secTit = document.createElement('div');
        secTit.style.cssText = 'font-weight:700;font-size:10.5px;color:#0f172a;margin-bottom:2px;';
        secTit.textContent = sec.titulo || '';
        secDiv.appendChild(secTit);

        (sec.items || []).forEach(function(it) {
          var row = document.createElement('div');
          row.style.cssText = 'margin:2px 0;display:flex;align-items:center;gap:6px;';

          var sw = document.createElement('span');
          var col = it.color || '#64748b';
          var brd = it.borde || '#334155';
          var forma = it.forma || 'box';
          if (forma === 'line') {
            sw.style.cssText = 'display:inline-block;flex-shrink:0;width:16px;height:3px;background:' + col + ';border-radius:2px;';
          } else if (forma === 'dashed') {
            sw.style.cssText = 'display:inline-block;flex-shrink:0;width:16px;height:0;border-top:2.5px dashed ' + col + ';';
          } else if (forma === 'circle') {
            sw.style.cssText = 'display:inline-block;flex-shrink:0;width:10px;height:10px;border-radius:50%;background:' + col + ';border:1.5px solid ' + brd + ';';
          } else if (forma === 'triangle') {
            sw.style.cssText = 'display:inline-block;flex-shrink:0;width:0;height:0;border-left:5.5px solid transparent;border-right:5.5px solid transparent;border-bottom:10px solid ' + col + ';';
          } else {
            sw.style.cssText = 'display:inline-block;flex-shrink:0;width:12px;height:11px;background:' + col + ';border:1px solid ' + brd + ';border-radius:2px;';
          }
          row.appendChild(sw);

          var lbl = document.createElement('span');
          lbl.style.cssText = 'font-size:10.3px;color:#1e293b;';
          lbl.textContent = it.label || '';
          row.appendChild(lbl);
          secDiv.appendChild(row);
        });

        body.appendChild(secDiv);
        if (sec.match) {
          rules.push({ el: secDiv, match: String(sec.match), lazyImgs: [] });
        }
      });

      // 2) Secciones WMS oficiales SGC (GetLegendGraphic con carga perezosa en overlayadd)
      (cfg.wms_legends || []).forEach(function(wleg) {
        if (!wleg || !wleg.match || !wleg.urls || !wleg.urls.length) { return; }
        var wDiv = document.createElement('div');
        wDiv.style.cssText = 'margin-top:6px;padding-top:5px;border-top:1px dashed #cbd5e1;display:none;';

        var wTit = document.createElement('div');
        wTit.style.cssText = 'font-weight:700;font-size:10.3px;color:#0f172a;margin-bottom:3px;';
        wTit.textContent = wleg.titulo || 'Simbología Oficial WMS';
        wDiv.appendChild(wTit);

        var imgWrap = document.createElement('div');
        imgWrap.style.cssText = 'max-height:175px;overflow-y:auto;background:#ffffff;border:1px solid #e2e8f0;border-radius:5px;padding:4px;';
        var fbDiv = null;
        if (wleg.fallback_items && wleg.fallback_items.length) {
          fbDiv = document.createElement('div');
          fbDiv.style.display = 'none';
          wleg.fallback_items.forEach(function(it) {
            var rfb = document.createElement('div');
            rfb.style.cssText = 'margin:2px 0;display:flex;align-items:center;gap:6px;';
            var swf = document.createElement('span');
            swf.style.cssText = 'display:inline-block;flex-shrink:0;width:12px;height:11px;background:' + (it.color || '#64748b') + ';border:1px solid #334155;border-radius:2px;';
            var lbf = document.createElement('span');
            lbf.style.cssText = 'font-size:10px;color:#1e293b;';
            lbf.textContent = it.label || '';
            rfb.appendChild(swf);
            rfb.appendChild(lbf);
            fbDiv.appendChild(rfb);
          });
        }
        var lazyList = [];
        wleg.urls.forEach(function(u) {
          var im = document.createElement('img');
          im.setAttribute('data-src', String(u));
          im.alt = wleg.titulo || 'Leyenda WMS SGC';
          im.style.cssText = 'display:block;max-width:100%;height:auto;margin:2px 0;';
          /* 🛡️ DFI LEYENDA SGC V5.2 */
          im.onload = function() {
            if ((this.naturalWidth || 0) <= 26 && (this.naturalHeight || 0) <= 26) {
              this.style.display = 'none';
              if (fbDiv) { fbDiv.style.display = 'block'; }
            }
          };
          im.onerror = function() {
            this.style.display = 'none';
            if (fbDiv) { fbDiv.style.display = 'block'; }
          };
          imgWrap.appendChild(im);
          lazyList.push(im);
        });
        if (fbDiv) { imgWrap.appendChild(fbDiv); }
        wDiv.appendChild(imgWrap);
        body.appendChild(wDiv);
        rules.push({ el: wDiv, match: String(wleg.match), lazyImgs: lazyList });
      });

      L.DomEvent.disableClickPropagation(div);
      L.DomEvent.disableScrollPropagation(div);

      setTimeout(function() {
        try {
          var cbs = document.querySelectorAll('.leaflet-control-layers-overlays label');
          cbs.forEach(function(lbl) {
            var inp = lbl.querySelector('input[type=checkbox]');
            var txt = (lbl.textContent || '').trim();
            if (inp && inp.checked) {
              rules.forEach(function(r) {
                if (txt.indexOf(r.match) !== -1) {
                  r.el.style.display = 'block';
                  (r.lazyImgs || []).forEach(function(im) {
                    if (!im.getAttribute('src') && im.getAttribute('data-src')) {
                      im.setAttribute('src', im.getAttribute('data-src'));
                    }
                  });
                }
              });
            }
          });
        } catch(e) {}
      }, 260);

      map.on('overlayadd', function(e) {
        var nm = (e && e.name) ? String(e.name) : '';
        rules.forEach(function(r) {
          if (nm.indexOf(r.match) !== -1) {
            r.el.style.display = 'block';
            (r.lazyImgs || []).forEach(function(im) {
              if (!im.getAttribute('src') && im.getAttribute('data-src')) {
                im.setAttribute('src', im.getAttribute('data-src'));
              }
            });
          }
        });
      });
      map.on('overlayremove', function(e) {
        var nm = (e && e.name) ? String(e.name) : '';
        rules.forEach(function(r) {
          if (nm.indexOf(r.match) !== -1) {
            r.el.style.display = 'none';
          }
        });
      });

      return div;
    }
  });

  (new DynamicLegend()).addTo(mapObj);
})();
{% endmacro %}
"""


def agregar_leyenda_dinamica_folium(
    m: Any,
    titulo: str,
    secciones: List[Dict[str, Any]],
    subtitulo: str = "",
    plegada_inicial: bool = False,
) -> None:
    """
    Agrega una **Leyenda Cartográfica Nativa de Leaflet (`L.Control` en `bottomleft`)**
    al mapa Folium mediante `branca.element.MacroElement` + `m.add_child(...)`.
    Si el mapa registró capas WMS del SGC vía `agregar_capas_sgc_wms_a_mapa(m)`,
    añade automáticamente sus bloques `GetLegendGraphic` con carga perezosa.
    """
    wms_legends = getattr(m, "_sihcli_sgc_legends", None) or []
    cfg_payload = {
        "titulo": str(titulo or "Convenciones"),
        "subtitulo": str(subtitulo or ""),
        "plegada": bool(plegada_inicial),
        "secciones": secciones or [],
        "wms_legends": wms_legends,
    }
    cfg_json = json.dumps(cfg_payload, ensure_ascii=False).replace("</", "<\\/")

    try:
        from branca.element import MacroElement, Template

        class _DynamicLegendControl(MacroElement):
            _template = Template(_LEAFLET_LEGEND_SCRIPT_TMPL)

            def __init__(self, payload_json: str) -> None:
                super().__init__()
                self._name = "DynamicLegendControl"
                self.cfg_json = payload_json

        m.add_child(_DynamicLegendControl(cfg_json))
    except Exception:
        import folium

        m.get_root().html.add_child(folium.Element(f"<!-- LegendFallback:{titulo} -->"))
