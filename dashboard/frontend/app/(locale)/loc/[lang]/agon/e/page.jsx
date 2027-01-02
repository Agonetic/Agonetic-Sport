import "../../assistant-styles.js";
// /agon/<a past conversation>
import {
  metadataOf,
  pageOf,
} from "../../../../../../src/server/assistant-route.jsx";

export const generateMetadata = metadataOf;
export default function Page(props) {
  return pageOf(props, true);
}
