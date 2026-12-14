'use client';

import { createContext, useContext } from 'react';
import { fillOf, strokeOf } from './kit';

/**
 * The colour each place in a chart's legend takes. The Chart widget sets it from the names in the legend and the
 * screen's colour key, so the same name keeps the same colour in every chart. Without a key, a place is its own colour.
 */
const ColourOfPlace = createContext<(place: number) => number>((place) => place);
export const ColourOfPlaceProvider = ColourOfPlace.Provider;
/** The fill and line colour for a place in this chart's legend. Used by every drawing that colours by series. */
export function useSeries() {
  const of = useContext(ColourOfPlace);
  return { fill: (place: number) => fillOf(of(place)), stroke: (place: number) => strokeOf(of(place)) };
}
