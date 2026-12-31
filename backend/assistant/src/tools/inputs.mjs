/** The inputs several tools share. Their descriptions are what the model reads. */
import { z } from "zod";
import { ROWS_MAX } from "./shape.mjs";

const idOf = (letter) => new RegExp(`^${letter}_(?:[A-Za-z0-9]{6}|v\\d{7})$`);
export const PLAYER_ID = idOf("p");
export const CLUB_ID = idOf("t");
const name = z.string().trim().min(2).max(80);
/** A name, or the identifier another tool gave: search.mjs, playerOf and clubOf. */
export const player = name.describe("Prénom et nom, par exemple « Kylian Mbappé », ou identifiant (p_…)");
export const club = name.describe("Nom du club, par exemple « Marseille », ou identifiant (t_…)");
export const matchId = z.string().regex(idOf("m")).describe("Identifiant du match (m_…), donné par calendrier, fiche_club ou fiche_selection");
export const season = z.string().regex(/^\d{4}(?:[/-](?:\d{2}|\d{4}))?$/).optional().describe("Saison, par exemple 2026/2027 ; sans elle, la saison en cours");
// Standings can also use an edition's exact name from the competition catalogue.
export const edition = z.string().trim().min(4).max(72).optional().describe("Saison ou libellé exact de l’édition dans le catalogue");
export const competition = z.string().trim().min(2).max(60).describe("Nom ou identifiant (l_…) de la compétition, par exemple « Ligue 1 »");
export const day = z.iso.date();
export const round = z.enum(["seiziemes", "huitiemes", "quarts", "demies", "finale"]);
export const limit = z.int().min(1).max(ROWS_MAX).optional().describe(`Nombre de lignes, ${ROWS_MAX} au plus`);
export const page = z.int().min(1).max(50).optional().describe("Page suivante de la même liste, à partir de 1");
