import { legalRoute } from "../../../../../src/server/legal-route.jsx";
import { terms } from "../../../../../src/content/legal-terms.jsx";

export const revalidate = 3600;

const route = legalRoute(terms);
export const generateMetadata = route.generateMetadata;
export default route.Page;
