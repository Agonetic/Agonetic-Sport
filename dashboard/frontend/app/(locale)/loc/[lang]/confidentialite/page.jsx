import { legalRoute } from "../../../../../src/server/legal-route.jsx";
import { privacy } from "../../../../../src/content/legal-privacy.jsx";

export const revalidate = 3600;

const route = legalRoute(privacy);
export const generateMetadata = route.generateMetadata;
export default route.Page;
