import { COMPARE } from './compare';
import { DISTRIBUTION } from './distribution';
import { LINKS } from './links';
import { MAPS } from './maps';
import { PARTS } from './parts';
import { TIME } from './time';

/** Every chart kind beyond the first five, by its id. */
export const KINDS = { ...COMPARE, ...PARTS, ...DISTRIBUTION, ...TIME, ...LINKS, ...MAPS };
export type KindId = keyof typeof KINDS;
type DataOf<K extends KindId> = (typeof KINDS)[K] extends { Draw: (props: { data: infer D }) => unknown } ? D : never;
/** A chart of one of these kinds: its kind, its title and the data that kind needs. */
export type CatalogueSpec = { [K in KindId]: { kind: K; title: string; data: DataOf<K> } }[KindId];

/**
 * The sixty kinds of the Data Visualisation Catalogue, each with the kind (or kinds) of the Chart widget that
 * draws it. Four were already among the first five; the horizontal "bars" and the upright "column" are both the
 * catalogue's Bar Chart.
 */
export const CATALOGUE: Array<{ name: string; kinds: string[] }> = [
  { name: 'Arc Diagram', kinds: ['arc'] }, { name: 'Area Graph', kinds: ['area'] }, { name: 'Bar Chart', kinds: ['column', 'bars'] }, { name: 'Box and Whisker Plot', kinds: ['box_whisker'] },
  { name: 'Brainstorm', kinds: ['brainstorm'] }, { name: 'Bubble Chart', kinds: ['bubble'] }, { name: 'Bubble Map', kinds: ['bubble_map'] }, { name: 'Bullet Graph', kinds: ['bullet'] },
  { name: 'Calendar', kinds: ['calendar'] }, { name: 'Candlestick Chart', kinds: ['candlestick'] }, { name: 'Chord Diagram', kinds: ['chord'] }, { name: 'Choropleth Map', kinds: ['choropleth'] },
  { name: 'Circle Packing', kinds: ['circle_packing'] }, { name: 'Connection Map', kinds: ['connection_map'] }, { name: 'Density Plot', kinds: ['density'] }, { name: 'Donut Chart', kinds: ['donut'] },
  { name: 'Dot Map', kinds: ['dot_map'] }, { name: 'Dot Matrix Chart', kinds: ['dot_matrix'] }, { name: 'Error Bars', kinds: ['error_bars'] }, { name: 'Flow Chart', kinds: ['flow_chart'] },
  { name: 'Flow Map', kinds: ['flow_map'] }, { name: 'Gantt Chart', kinds: ['gantt'] }, { name: 'Heatmap', kinds: ['heat_map'] }, { name: 'Histogram', kinds: ['histogram'] },
  { name: 'Illustration Diagram', kinds: ['illustration'] }, { name: 'Kagi Chart', kinds: ['kagi'] }, { name: 'Line Graph', kinds: ['line'] }, { name: 'Marimekko Chart', kinds: ['marimekko'] },
  { name: 'Multi-set Bar Chart', kinds: ['multi_set_bar'] }, { name: 'Network Diagram', kinds: ['network'] }, { name: 'Nightingale Rose Chart', kinds: ['nightingale_rose'] }, { name: 'Non-ribbon Chord Diagram', kinds: ['non_ribbon_chord'] },
  { name: 'Open-high-low-close Chart', kinds: ['ohlc'] }, { name: 'Parallel Coordinates Plot', kinds: ['parallel_coordinates'] }, { name: 'Parallel Sets', kinds: ['parallel_sets'] }, { name: 'Pictogram Chart', kinds: ['pictogram'] },
  { name: 'Pie Chart', kinds: ['pie'] }, { name: 'Point and Figure Chart', kinds: ['point_and_figure'] }, { name: 'Population Pyramid', kinds: ['population_pyramid'] }, { name: 'Proportional Area Chart', kinds: ['proportional_area'] },
  { name: 'Radar Chart', kinds: ['radar'] }, { name: 'Radial Bar Chart', kinds: ['radial_bar'] }, { name: 'Radial Column Chart', kinds: ['radial_column'] }, { name: 'Sankey Diagram', kinds: ['sankey'] },
  { name: 'Scatterplot', kinds: ['scatter'] }, { name: 'Span Chart', kinds: ['span'] }, { name: 'Spiral Plot', kinds: ['spiral'] }, { name: 'Stacked Area Graph', kinds: ['stacked_area'] },
  { name: 'Stacked Bar Graph', kinds: ['stacked_bar'] }, { name: 'Stem and Leaf Plot', kinds: ['stem_and_leaf'] }, { name: 'Stream Graph', kinds: ['stream'] }, { name: 'Sunburst Diagram', kinds: ['sunburst'] },
  { name: 'Tally Chart', kinds: ['tally'] }, { name: 'Timeline', kinds: ['timeline'] }, { name: 'Timetable', kinds: ['timetable'] }, { name: 'Tree Diagram', kinds: ['tree'] },
  { name: 'Treemap', kinds: ['treemap'] }, { name: 'Venn Diagram', kinds: ['venn'] }, { name: 'Violin Plot', kinds: ['violin'] }, { name: 'Word Cloud', kinds: ['word_cloud'] },
];
