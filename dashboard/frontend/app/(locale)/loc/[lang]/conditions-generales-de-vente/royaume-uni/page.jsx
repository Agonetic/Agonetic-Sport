// /conditions-generales-de-vente/royaume-uni: one regional version of the terms of sale (src/content/legal-regions.js),
// binding in English. Static, outside the data providers (route-data.js STATIC_PAGES). Text: src/content/legal-sale-uk.jsx.
import { legalRoute } from "../../../../../../src/server/legal-route.jsx";
import { saleUk } from "../../../../../../src/content/legal-sale-uk.jsx";

export const revalidate = 3600;

const route = legalRoute(saleUk);
export const generateMetadata = route.generateMetadata;
export default route.Page;
