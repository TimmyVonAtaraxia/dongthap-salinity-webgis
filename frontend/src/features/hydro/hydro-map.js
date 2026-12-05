import Map from 'ol/Map.js';
import View from 'ol/View.js';
import Feature from 'ol/Feature.js';
import GeoJSON from 'ol/format/GeoJSON.js';
import TileLayer from 'ol/layer/Tile.js';
import VectorLayer from 'ol/layer/Vector.js';
import OSM from 'ol/source/OSM.js';
import VectorSource from 'ol/source/Vector.js';
import Point from 'ol/geom/Point.js';
import { Circle as CircleStyle, Fill, Stroke, Style, Text } from 'ol/style.js';
import { defaults as defaultControls, ScaleLine } from 'ol/control.js';
import { fromLonLat } from 'ol/proj.js';
import { barClass } from './riverbed-chart.js';

const COLORS = { ok: '#1f6f8b', ambiguous: '#c2410c', sparse: '#8a6d00', nodata: '#7b8794' };
const geojson = new GeoJSON();

/** Small OpenLayers map for the hydrology workspace. It draws only what a panel hands it. */
export function createHydroMap(target, { onPick } = {}) {
  const routes = new VectorSource(), segment = new VectorSource(), bins = new VectorSource(), marker = new VectorSource(), extra = new VectorSource();
  const layers = [
    new TileLayer({ source: new OSM({ maxZoom: 19 }) }),
    new VectorLayer({ source: routes, style: new Style({ stroke: new Stroke({ color: '#9fb3bd', width: 2 }) }) }),
    new VectorLayer({ source: segment, style: new Style({ stroke: new Stroke({ color: '#0b4f6c', width: 5 }) }) }),
    new VectorLayer({
      source: bins, style: f => new Style({ image: new CircleStyle({ radius: 4.5, fill: new Fill({ color: COLORS[f.get('cls')] || COLORS.ok }), stroke: new Stroke({ color: '#fff', width: 1.2 }) }) }),
    }),
    new VectorLayer({
      source: extra, style: f => new Style({
        image: new CircleStyle({ radius: 6, fill: new Fill({ color: f.get('fill') || '#ffffff' }), stroke: new Stroke({ color: f.get('stroke') || '#0b4f6c', width: 2, lineDash: f.get('dashed') ? [3, 2] : undefined }) }),
        text: f.get('label') ? new Text({ text: f.get('label'), offsetY: -16, font: '600 12px "Be Vietnam Pro", sans-serif', fill: new Fill({ color: '#14333d' }), stroke: new Stroke({ color: '#fff', width: 3 }) }) : undefined,
      }),
    }),
    new VectorLayer({
      source: marker, style: new Style({ image: new CircleStyle({ radius: 9, fill: new Fill({ color: 'rgba(255,255,255,0.9)' }), stroke: new Stroke({ color: '#b91c1c', width: 3 }) }) }),
    }),
  ];
  const map = new Map({
    target, layers,
    view: new View({ center: fromLonLat([106.2, 10.3]), zoom: 9, minZoom: 6, maxZoom: 17, enableRotation: false }),
    controls: defaultControls({ attributionOptions: { collapsible: false }, rotate: false }).extend([new ScaleLine({ units: 'metric' })]),
  });
  const projected = feature => geojson.readFeature(feature, { dataProjection: 'EPSG:4326', featureProjection: 'EPSG:3857' });
  map.on('singleclick', event => {
    if (!onPick) return;
    const hit = map.forEachFeatureAtPixel(event.pixel, f => f, { hitTolerance: 8, layerFilter: l => l.getSource() === bins });
    if (hit) onPick(hit.get('chainage_km'));
  });
  return {
    map,
    setRouteContext(featureCollectionOrFeatures) {
      routes.clear();
      for (const f of featureCollectionOrFeatures) routes.addFeature(projected(f));
    },
    setSegment(feature, { fit = true } = {}) {
      segment.clear();
      if (!feature) return;
      const f = projected(feature);
      segment.addFeature(f);
      if (fit) map.getView().fit(f.getGeometry().getExtent(), { padding: [40, 40, 40, 40], maxZoom: 13, duration: 250 });
    },
    setBins(binList, { fit = false } = {}) {
      bins.clear();
      for (const b of binList) {
        if (!b.lon_lat || !Number.isFinite(b.lon_lat[0])) continue;
        const f = new Feature({ geometry: new Point(fromLonLat(b.lon_lat)), cls: barClass(b.flags), chainage_km: b.chainage_mid_km });
        bins.addFeature(f);
      }
      if (fit && bins.getFeatures().length) map.getView().fit(bins.getExtent(), { padding: [40, 40, 40, 40], maxZoom: 13, duration: 250 });
    },
    setMarker(lonLat) {
      marker.clear();
      if (lonLat) marker.addFeature(new Feature({ geometry: new Point(fromLonLat(lonLat)) }));
    },
    setExtra(items) {
      extra.clear();
      for (const it of items) if (Number.isFinite(it.lon)) extra.addFeature(new Feature({ geometry: new Point(fromLonLat([it.lon, it.lat])), ...it }));
    },
    resize() { map.updateSize(); },
    destroy() { map.setTarget(undefined); },
  };
}
