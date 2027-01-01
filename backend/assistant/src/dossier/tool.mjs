/**
 * « Prépare-moi Brest – Marseille »: a match to come made into a page of the site that can be shared. The figures are
 * read (facts.mjs), a second call to the model writes from them alone (write.mjs), and the whole is kept under a link
 * drawn at random (backend/account/src/dossier-store.mjs). The same match on the same figures is read, not written
 * again. One of Agon's own tools: it asks the model for more, at the cost of the question that asked. Failure modes:
 * FAILURE_MODES.md, section 10.
 */
import { createHash, randomUUID } from "node:crypto";
import { z } from "zod";
import { StoreUnavailable } from "../../../account/src/store-client.mjs";
import { dossierPath } from "../../../../dashboard/shared/dossiers.js";
import { clubLabel } from "../../../../dashboard/frontend/src/services/club-names.js";
import { matchOf, whichMatch } from "../tools/matches.mjs";
import { doubtOf } from "../tools/search.mjs";
import { ToolRefusal } from "../tools/scope.mjs";
import { clean } from "../tools/shape.mjs";
import { factsOf } from "./facts.mjs";
import { NotWritten, WORDS_VERSION, wordsOf } from "./write.mjs";

/** Dossiers one question may have written: each costs as much as three questions. Those already there are free. */
export const DOSSIERS_WRITTEN = 1;
const { match, club, adversaire, date } = whichMatch;
const NOT_NOW = "Le dossier n'a pas pu être préparé. Le dire, et proposer de réessayer dans un instant.";

/** Sent twice at most: a dossier is known by its own identifier, and kept once. */
async function kept(store, command, fields) {
  for (let turn = 0; ; turn += 1) {
    try {
      return await store.call(command, fields);
    } catch (error) {
      if (!(error instanceof StoreUnavailable)) throw error;
      if (turn) throw new ToolRefusal(NOT_NOW);
    }
  }
}

export const dossier_match = {
  title: "Dossier de match",
  description:
    "Prépare le dossier d'un match à venir : une page du site à ouvrir et à partager (prévision, forme, tirs sur le terrain, joueurs clés, absents, confrontations). Pour « prépare-moi Brest – Marseille », « présente-moi le match de samedi », ou une page à envoyer. Sans date, le prochain match du club, ou des deux clubs. Un seul par question. Rend son lien, son titre et ce qu'il retient.",
  input: z.strictObject({ match, club, adversaire, date }),
  /** `context.writer`: { client, model, effort, store, lang, signal, left }, `left` counting down what this question may still have written. */
  async run(input, context) {
    const { writer, spend } = context;
    const { client, model, effort, store, lang, signal } = writer;
    const { id: matchId, meant } = await matchOf(input, context, "prochain");
    const { content, told } = await factsOf(matchId, context);
    const madeFrom = createHash("sha256").update(JSON.stringify([WORDS_VERSION, model, content, told])).digest("hex");
    const found = await kept(store, "findDossier", { matchId, lang, madeFrom });
    let { id } = found;
    let words = found.content?.words;
    if (!id) {
      if (writer.left < 1) throw new ToolRefusal("Un seul dossier par question : donner celui qui est prêt, et proposer les autres ensuite.");
      writer.left -= 1;
      try {
        words = await wordsOf(told, { client, model, effort, lang, spend, signal });
      } catch (error) {
        if (error instanceof NotWritten) throw new ToolRefusal(NOT_NOW);
        throw error;
      }
      id = randomUUID();
      await kept(store, "keepDossier", { dossierId: id, matchId, lang, madeFrom, content: { ...content, words } });
    }
    const { home, away, competition, kickoff } = content.match;
    return clean({
      page: dossierPath(id),
      ...(meant && doubtOf(meant)),
      titre: words.title,
      retient: words.lead,
      rencontre: `${clubLabel(home.name)} – ${clubLabel(away.name)}`,
      competition: competition.name,
      date: content.match.date,
      heure_utc: kickoff?.slice(11, 16),
    });
  },
};
