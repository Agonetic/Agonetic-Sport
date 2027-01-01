import { clubNames } from "../../../shared/club-aliases.js";

/** What this file writes is never shortened again. */
const written = new Set(Object.values(clubNames));
/** A legal form, a section or a sponsor before the name a club goes by, and after it. */
const before =
  /^(1\. FC|1\. FSV|Real Club Deportivo|Real Club|Reial Club Deportiu|Calcio|Royal|Koninklijke|K\.|FCV|RAAL|PGE|FKS|GKS|Stade de|Olympique de|FC|CF|AFC|ACF|AC|ACS|ACSM|AS|AA|AD|AFK|APS|BK|BSC|BV|CA|CD|CE|CR|CS|CSD|Club|DSC|EC|FBC|FK|GD|GNK|HNK|HŠK|IF|IFK|IK|KAA|KAS|KF|KFC|KGHM|KKS|KP|KS|KSC|KV|KVC|MFK|MKS|MSV|MZKS|MŠK|NK|NŠ|PAE|PFK|POFK|PS|RC|RFC|RKS|RSC|RTS|SBV|SC|SCS|SD|SE|SG|SK|SL|SS|SSA|SSC|SSV|SV|SpVgg|TS|TSG|TSV|UC|UD|US|VfB|VfL|WKS|ZKS|ŠK|PFC) (?!\d|d[eou]s? |del |Virgin |Brugge|Africain)/;
const after =
  /([^&]) (Sporting Club|Football Club|Sports? Club|Boldklub|Balompié|Fotball|Fotboll|Fodbold|Kulübü|Calcio|Club|AFC|CFC|AIF|FBC|FCO|FCS|HSC|OSC|SFK|UBK|KSV|Spa|EH|VA|FC|CF|SC|SK|FK|IK|BK|IF|IS|IL|ÍF|FF|AC|EC|AF|FR|CO|KV|UD|SA|AŞ)$/;
/** The year of foundation, in full or its last two figures: « Basel 1893 », « Paderborn 07 ». */
const founded = / (18|19|20|0)\d\d?(?= |$)/;
/** Turkish clubs whose name does not end in « spor », unlike « Kayserispor », and Nordic ones written in the genitive. */
const sections =
  /^(.* )?(Fenerbahçe|Galatasaray|Göztepe|Kasımpaşa|Altay|Sarıyer|Karşıyaka|Iğdır|Ankaragücü|Karagümrük) Spor Kulübü( AŞ)?$/;
const genitive =
  /^(Djurgården|Halmstad|Helsingborg|Öster|Varberg|Aalesund|Odd)s( BoIS)?$/;

const strip = (name) =>
  name
    .replace(sections, "$2")
    .replace(/(spor)? Spor Kulübü$/, "spor")
    .replace(genitive, "$1")
    .replace(/ Foot \d\d$/, "")
    .replace(/ Futbol Kulübü$/, "")
    .replace(founded, "")
    .replace(before, "")
    .replace(after, "$1");

export function clubLabel(name) {
  if (!name) return "";
  if (written.has(name)) return name;
  let short = name;
  for (let last; !clubNames[short] && short !== last;) {
    last = short;
    short = strip(short);
  }
  return clubNames[short] || short;
}
