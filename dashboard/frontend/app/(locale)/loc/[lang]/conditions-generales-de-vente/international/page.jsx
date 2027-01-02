// /conditions-generales-de-vente/international: one regional version of the terms of sale (src/content/legal-regions.js),
// binding in English. Static, outside the data providers (route-data.js STATIC_PAGES). Text: src/content/legal-sale-intl.jsx.
import { legalRoute } from "../../../../../../src/server/legal-route.jsx";
import { saleIntl } from "../../../../../../src/content/legal-sale-intl.jsx";

export const revalidate = 3600;

const route = legalRoute(saleIntl);
export const generateMetadata = route.generateMetadata;
export default route.Page;
