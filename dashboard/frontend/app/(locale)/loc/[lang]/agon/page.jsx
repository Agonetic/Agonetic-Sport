import "../assistant-styles.js";
import {
  metadataOf,
  pageOf,
} from "../../../../../src/server/assistant-route.jsx";

export const generateMetadata = metadataOf;
export default function Page(props) {
  return pageOf(props);
}
