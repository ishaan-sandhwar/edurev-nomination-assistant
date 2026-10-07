/* Grade Upgradation helpers shared by the portal and its choice fields. */

import type { GradeUpRoute } from "../api/types";

/* The route for an achievement that is none of the nine the table grades
   (matrices.OTHER_ROUTE on the server). */
export const OTHER_ROUTE = "other";

/* The route as a student reads it. */
export function routeLabel(routes: GradeUpRoute[], value: string): string {
  if (value === OTHER_ROUTE) return "Something else";
  return routes.find((route) => route.value === value)?.label ?? value;
}
