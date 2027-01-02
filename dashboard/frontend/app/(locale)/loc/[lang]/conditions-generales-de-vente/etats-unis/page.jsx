// /conditions-generales-de-vente/etats-unis: one regional version of the terms of sale (src/content/legal-regions.js),
// binding in English. Static, outside the data providers (route-data.js STATIC_PAGES). Text: src/content/legal-sale-us.jsx.
import { legalRoute } from "../../../../../../src/server/legal-route.jsx";
import { saleUs } from "../../../../../../src/content/legal-sale-us.jsx";

export const revalidate = 3600;

const route = legalRoute(saleUs);
export const generateMetadata = route.generateMetadata;
export default route.Page;
