import type { ReactNode } from 'react';
import { WORLD, WORLD_SIZE, type MapRegion } from '../maps/world';
import { HEAT, isList, isNum, isText, show, type KindDef, type TableData, useSeries } from '../kit';

/**
 * Batch 6 of the catalogue: maps. The outlines are the world's countries from Natural Earth (public domain), held
 * in this package; nothing is fetched when a map is drawn. The map is flat, longitude across and latitude down.
 */

/** Where a longitude and latitude fall on the map. */
export const onMap = (lon: number, lat: number): [number, number] => [Math.round((lon + 180) * 20) / 10, Math.round((90 - lat) * 20) / 10];
const byKey = new Map<string, MapRegion>(WORLD.flatMap((r) => [[r.id, r], [r.name.toLowerCase(), r]] as Array<[string, MapRegion]>).filter(([k]) => k !== ''));
/** Finds a country by its name as the map has it, or by its ISO 3166-1 numeric code. */
export const regionFor = (key: string): MapRegion | undefined => byKey.get(String(key).trim().toLowerCase());

const badPlace = (p: { name?: string; lon: number; lat: number }, what: string): string | null =>
  !p || !isNum(p.lon) || !isNum(p.lat) ? `Every ${what} needs its longitude and latitude as numbers.`
    : p.lon < -180 || p.lon > 180 || p.lat < -90 || p.lat > 90 ? `${p.name ? `"${p.name}"` : `A ${what}`} is not on the map: longitude runs from -180 to 180 and latitude from -90 to 90.` : null;
const where = (lon: number, lat: number) => `${Math.abs(lat).toFixed(1)}° ${lat >= 0 ? 'N' : 'S'}, ${Math.abs(lon).toFixed(1)}° ${lon >= 0 ? 'E' : 'W'}`;

function World({ children, fills, tips }: { children?: ReactNode; fills?: Map<string, string>; tips?: Map<string, string> }) {
  return (
    <svg viewBox={`0 0 ${WORLD_SIZE.width} ${WORLD_SIZE.height}`} role="img" className="block h-auto w-full">
      {WORLD.map((r) => <path key={r.name} data-region={r.name} d={r.d} tabIndex={tips?.get(r.name) ? 0 : undefined} data-value={tips?.get(r.name)} aria-label={tips?.get(r.name)} className={`${fills?.get(r.name) ?? 'fill-heat-0'} stroke-line`}>{tips?.get(r.name) ? <title>{tips.get(r.name)}</title> : null}</path>)}
      {children}
    </svg>
  );
}

/** A value for each of some countries. */
export interface RegionsData { regions: Array<{ region: string; value: number }>; unit?: string; from?: number; to?: number }
function Choropleth({ data }: { data: RegionsData }) {
  const values = data.regions.map((r) => r.value);
  const [lo, hi] = [data.from ?? Math.min(...values), data.to ?? Math.max(...values)];
  const step = (v: number) => (hi === lo ? 5 : Math.min(5, Math.max(1, Math.floor(((v - lo) / (hi - lo)) * 5) + 1)));
  const found = data.regions.map((r) => ({ ...r, at: regionFor(r.region)! }));
  return <World fills={new Map(found.map((r) => [r.at.name, HEAT[step(r.value)]!]))} tips={new Map(found.map((r) => [r.at.name, `${r.at.name} · ${show(r.value, data.unit)}`]))} />;
}

/** Places, each with where it is. A bubble map also gives each a value; a dot map does not. */
export interface PlacesData { points: Array<{ name?: string; lon: number; lat: number; value?: number }>; unit?: string }
function Points({ data, sized }: { data: PlacesData; sized: boolean }) {
  const { fill: fillOf, stroke: strokeOf } = useSeries();
  const top = Math.max(...data.points.map((p) => p.value ?? 1));
  return (
    <World>
      {[...data.points].sort((a, b) => (b.value ?? 0) - (a.value ?? 0)).map((p, i) => {
        const [x, y] = onMap(p.lon, p.lat);
        return <circle key={`${i}-${p.name ?? ''}`} cx={x} cy={y} r={sized ? Math.max(22 * Math.sqrt((p.value ?? 0) / top), 2) : 3} className={`${fillOf(0)} stroke-panel ${sized ? 'opacity-75' : ''}`} tabIndex={0} data-value={`${p.name ?? where(p.lon, p.lat)}${sized ? ` · ${show(p.value, data.unit)}` : ''}`} aria-label={`${p.name ?? where(p.lon, p.lat)}${sized ? ` · ${show(p.value, data.unit)}` : ''}`}><title>{`${p.name ?? where(p.lon, p.lat)}${sized ? ` · ${show(p.value, data.unit)}` : ''}`}</title></circle>;
      })}
    </World>
  );
}

/** Places, and the links or flows between them. */
export interface RoutesData { places: Array<{ id: string; name: string; lon: number; lat: number }>; links: Array<{ from: string; to: string; value?: number }>; unit?: string }
function checkRoutes(d: RoutesData, values: boolean): string | null {
  if (!d || !isList(d.places) || !isList(d.links)) return 'This map needs a list of places and a list of the links between them.';
  if (d.places.length < 2 || d.links.length === 0) return 'This map needs at least two places and one link between them.';
  if (d.places.length > 60) return `This map shows at most 60 places; it was given ${d.places.length}.`;
  const ids = new Set<string>();
  for (const p of d.places) { if (!p || !isText(p.id) || !isText(p.name)) return 'Every place needs an id and a name.'; if (ids.has(p.id)) return `The id "${p.id}" is used for more than one place.`; ids.add(p.id); const why = badPlace(p, 'place'); if (why) return why; }
  for (const l of d.links) { if (!l || !ids.has(l.from) || !ids.has(l.to)) return `A link names "${String(l?.from)}" and "${String(l?.to)}", and one of them is not in the list of places.`; if (l.from === l.to) return `"${l.from}" is linked to itself.`; if (values && (!isNum(l.value) || l.value <= 0)) return `The flow from "${l.from}" to "${l.to}" needs a value above zero.`; }
  return null;
}
function Routes({ data, flows }: { data: RoutesData; flows: boolean }) {
  const { fill: fillOf, stroke: strokeOf } = useSeries();
  const at = new Map(data.places.map((p) => [p.id, onMap(p.lon, p.lat)]));
  const name = (id: string) => data.places.find((p) => p.id === id)!.name;
  const top = Math.max(...data.links.map((l) => l.value ?? 1));
  return (
    <World>
      {flows ? <defs><marker id="map-arrow" viewBox="0 0 10 10" refX={8} refY={5} markerWidth={4} markerHeight={4} orient="auto"><path d="M0,0 L10,5 L0,10 z" className={fillOf(0)} /></marker></defs> : null}
      {data.links.map((l, i) => {
        const [a, b] = [at.get(l.from)!, at.get(l.to)!];
        const lift = Math.min(Math.hypot(b[0] - a[0], b[1] - a[1]) * 0.2, 40);
        return <path key={i} d={`M${a[0]},${a[1]} Q${(a[0] + b[0]) / 2},${(a[1] + b[1]) / 2 - lift} ${b[0]},${b[1]}`} strokeWidth={flows ? 1 + (5 * (l.value ?? 1)) / top : 1.2} markerEnd={flows ? 'url(#map-arrow)' : undefined} className={`fill-none ${strokeOf(0)} opacity-75`} tabIndex={0} data-value={`${name(l.from)} to ${name(l.to)}${flows ? ` · ${show(l.value, data.unit)}` : ''}`} aria-label={`${name(l.from)} to ${name(l.to)}${flows ? ` · ${show(l.value, data.unit)}` : ''}`}><title>{`${name(l.from)} to ${name(l.to)}${flows ? ` · ${show(l.value, data.unit)}` : ''}`}</title></path>;
      })}
      {data.places.map((p) => { const [x, y] = at.get(p.id)!; return <g key={p.id}><circle cx={x} cy={y} r={3.5} className="fill-ink stroke-panel" tabIndex={0} data-value={`${p.name}`} aria-label={`${p.name}`}><title>{`${p.name}`}</title></circle><text x={x + 6} y={y + 4} className="fill-ink font-sans text-xs">{p.name}</text></g>; })}
    </World>
  );
}
/** One row for each place: where it is and what it is linked to (with how much, on a flow map). A place with no link is still listed. */
const routesTable = (d: RoutesData, flows: boolean): TableData => ({
  head: ['Place', 'Where', flows ? 'Sends to' : 'Linked to', ...(flows ? ['Receives from'] : [])],
  rows: d.places.map((p) => {
    const name = (id: string) => d.places.find((x) => x.id === id)!.name;
    const out = d.links.filter((l) => l.from === p.id).map((l) => (flows ? `${name(l.to)} (${show(l.value, d.unit)})` : name(l.to)));
    const back = d.links.filter((l) => l.to === p.id).map((l) => (flows ? `${name(l.from)} (${show(l.value, d.unit)})` : name(l.from)));
    return flows ? [p.name, where(p.lon, p.lat), out.join('; ') || 'Nothing', back.join('; ') || 'Nothing'] : [p.name, where(p.lon, p.lat), [...out, ...back].join('; ') || 'No link'];
  }),
});

function checkPoints(d: PlacesData, sized: boolean, most: number): string | null {
  if (!d || !isList(d.points) || d.points.length === 0) return `This map needs a list of places, each with its longitude and latitude${sized ? ', a name and a value' : ''}.`;
  if (d.points.length > most) return `This map shows at most ${most} places; it was given ${d.points.length}.`;
  for (const p of d.points) {
    const why = badPlace(p, 'place');
    if (why) return why;
    if (sized && !isText(p.name)) return 'Every bubble needs a name.';
    if (sized && (!isNum(p.value) || p.value <= 0)) return `"${p.name}" needs a value above zero, shown by the area of its bubble.`;
  }
  return null;
}

export const MAPS = {
  choropleth: {
    id: 'choropleth', name: 'Choropleth Map', scale: true, needs: 'A value for each of some countries, each country named as the map has it or by its ISO 3166-1 numeric code, and each given once. A stronger shade means a higher value.',
    check: (d) => {
      if (!d || !isList(d.regions) || d.regions.length === 0) return 'This map needs a list of countries, each with a value.';
      const seen = new Set<string>();
      for (const r of d.regions) {
        if (!r || !isText(r.region)) return 'Every value needs the country it is for.';
        const at = regionFor(r.region);
        if (!at) return `"${r.region}" is not a country on this map. Use the name as the map has it, or the ISO 3166-1 numeric code.`;
        if (seen.has(at.name)) return `${at.name} is given more than once.`;
        seen.add(at.name);
        if (!isNum(r.value)) return `The value for ${at.name} must be a number.`;
      }
      return null;
    },
    table: (d) => ({ head: ['Country', 'Value'], rows: d.regions.map((r) => [regionFor(r.region)!.name, show(r.value, d.unit)]) }), Draw: Choropleth,
  } satisfies KindDef<RegionsData>,
  bubble_map: { id: 'bubble_map', name: 'Bubble Map', needs: 'Up to sixty places, each with a name, its longitude and latitude, and a value above zero. The area of a bubble carries its value.', check: (d) => checkPoints(d, true, 60), table: (d) => ({ head: ['Place', 'Where', 'Value'], rows: d.points.map((p) => [p.name ?? '', where(p.lon, p.lat), show(p.value, d.unit)]) }), Draw: ({ data }) => <Points data={data} sized /> } satisfies KindDef<PlacesData>,
  dot_map: { id: 'dot_map', name: 'Dot Map', needs: 'Up to two thousand places, each with its longitude and latitude; a name if it has one. Every dot is the same size: one dot, one place.', check: (d) => checkPoints(d, false, 2000), table: (d) => ({ head: ['Place', 'Where'], rows: d.points.map((p, i) => [p.name ?? `Place ${i + 1}`, where(p.lon, p.lat)]) }), Draw: ({ data }) => <Points data={data} sized={false} /> } satisfies KindDef<PlacesData>,
  connection_map: { id: 'connection_map', name: 'Connection Map', needs: 'Two to sixty places, each with an id, a name and its longitude and latitude; and which of them are linked. It shows that a link exists, not how big it is.', check: (d) => checkRoutes(d, false), table: (d) => routesTable(d, false), Draw: ({ data }) => <Routes data={data} flows={false} /> } satisfies KindDef<RoutesData>,
  flow_map: { id: 'flow_map', name: 'Flow Map', needs: 'Two to sixty places, each with an id, a name and its longitude and latitude; and the flows between them, each with a value above zero. The arrow shows the direction and its thickness the value.', check: (d) => checkRoutes(d, true), table: (d) => routesTable(d, true), Draw: ({ data }) => <Routes data={data} flows /> } satisfies KindDef<RoutesData>,
};
