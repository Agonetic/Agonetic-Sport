import { legalRoute } from "../../../../../src/server/legal-route.jsx";
import { sale } from "../../../../../src/content/legal-sale.jsx";

export const revalidate = 3600;

const route = legalRoute(sale);
export const generateMetadata = route.generateMetadata;
export default route.Page;
