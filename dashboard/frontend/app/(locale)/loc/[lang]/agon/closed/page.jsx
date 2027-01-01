import "../../assistant-styles.js";
// /agon seen from a country where the assistant is closed (proxy.js, services/assistant-country.js)
import {
  closedPageOf,
  metadataOf,
} from "../../../../../../src/server/assistant-route.jsx";

export const generateMetadata = metadataOf;
export default closedPageOf;
