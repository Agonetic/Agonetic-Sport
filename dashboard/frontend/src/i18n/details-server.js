import detailsFr from "./details-fr.js";
import { serverDictionary } from "./server-dictionary.js";

export { readTextsJson } from "./server-dictionary.js";
export const loadServerDetails = serverDictionary("details", detailsFr);
