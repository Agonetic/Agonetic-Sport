import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { clubLabel } from "../dashboard/frontend/src/services/club-names.js";

// The source's names of the 2026/2027 table, and what a search engine's own table writes for each.
const LIGUE_1 = {
  "Paris Saint-Germain FC": "Paris Saint-Germain", "Olympique de Marseille": "Marseille", "Paris FC": "Paris FC", "Olympique Lyonnais": "Lyon",
  "AS Monaco FC": "Monaco", "Stade Rennais FC": "Rennes", "Lille OSC": "Lille", "FC Lorient": "Lorient", "Stade Brestois 29": "Brest",
  "Racing Club de Lens": "Lens", "OGC Nice Côte d'Azur": "Nice", "Toulouse FC": "Toulouse", "Le Mans FC": "Le Mans",
  "Espérance Sportive Troyes Aube Champagne": "Troyes", "RC Strasbourg Alsace": "Strasbourg", "Association Jeunesse Auxerroise": "Auxerre",
  "Angers Sporting Club de l'Ouest": "Angers", "Le Havre AC": "Le Havre",
};

test("Ligue 1 is written with the names people use", () => {
  for (const [source, label] of Object.entries(LIGUE_1)) assert.equal(clubLabel(source), label);
});

test("legal forms and foundation years go, the name stays", () => {
  assert.equal(clubLabel("FC Basel 1893"), "Basel");
  assert.equal(clubLabel("Bologna FC 1909"), "Bologna");
  assert.equal(clubLabel("1. FC Köln"), "Köln");
  assert.equal(clubLabel("Konyaspor Kulübü"), "Konyaspor");
  assert.equal(clubLabel("Athletic Club"), "Athletic Club");
  assert.equal(clubLabel("Galatasaray Spor Kulübü"), "Galatasaray");
  assert.equal(clubLabel("Djurgårdens IF"), "Djurgården");
  assert.equal(clubLabel("Club Brugge KV"), "Club Brugge");
  assert.equal(clubLabel("FC de Lunel"), "FC de Lunel");
  assert.equal(clubLabel("Kayseri Spor Kulübü"), "Kayserispor");
  assert.equal(clubLabel("SC Fotbal Club FCSB SA"), "FCSB");
  assert.equal(clubLabel("Middelfart G & BK"), "Middelfart G & BK");
  for (const kept of ["Canada", "US Virgin Islands", "Winner Match 3", "Club 1"]) assert.equal(clubLabel(kept), kept);
  assert.equal(clubLabel(null), "");
});

test("two clubs of one table keep two names", () => {
  for (const [a, b] of [
    ["KRC Genk", "KAA Gent"], ["Paris FC", "Paris Saint-Germain FC"], ["Los Angeles FC", "Los Angeles Galaxy"],
    ["PFK CSKA Sofia", "FK CSKA 1948 Sofia"], ["AC Ajaccio", "Gazélec FC Ajaccio"], ["Universitatea Craiova 1948 Club Sportiv", "FC U Craiova 1948 SA"],
    ["Club Estudiantes de La Plata", "AA Estudiantes de Río Cuarto"], ["FC Viktoria Köln 1904", "Fortuna Köln"], ["AFC Wimbledon", "Milton Keynes Dons FC"],
   
  ]) assert.notEqual(clubLabel(a), clubLabel(b));
});

test("CSKA 1948 keeps its year with and without the legal prefix", () => {
  for (const name of ["FK CSKA 1948 Sofia", "CSKA 1948 Sofia", "CSKA 1948"])
    assert.equal(clubLabel(name), "CSKA 1948");
  assert.equal(clubLabel("PFK CSKA Sofia"), "CSKA Sofia");
});

test("a name already short is not cut again", () => {
  for (const source of [...Object.keys(LIGUE_1), "Vitória SC Guimarães", "Ascoli Calcio 1898 FC", "AS FC Buzău"])
    assert.equal(clubLabel(clubLabel(source)), clubLabel(source));
});

test("the tables print the short name and keep the full one within reach", () => {
  const read = (file) => readFileSync(new URL(`../dashboard/frontend/src/components/${file}.jsx`, import.meta.url), "utf8");
  for (const file of ["CompetitionStandings", "SeasonProjection"]) {
    assert.doesNotMatch(read(file), /<span[^>]*>\s*\{row\.name\}/);
    assert.equal(read(file).match(/<span title=\{row\.name\}>\s*\{clubLabel\(row\.name\)\}/g).length, 2);
  }
});
