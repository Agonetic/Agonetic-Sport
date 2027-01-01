/**
 * A club's name as the site writes it in a table, a card or a list: the one people say and search engines show
 * (« Troyes », « Auxerre »), not the registered one of the source. The club's own page keeps the full name.
 *
 * Every page downloads this file: a line here is for a name the site's naming rules leave wrong. Its key is the source's
 * name, or what the rules make of it (« Stade Rennais » for « Stade Rennais FC »). Alone on its line, a name
 * is kept whole.
 */
export const clubNames = Object.fromEntries(
  `Paris FC
Athletic Club
AFC Wimbledon
TSV 1860 München
FC Schalke 04=Schalke 04
FK CSKA 1948 Sofia=CSKA 1948
CSKA 1948 Sofia=CSKA 1948
Banaki Kentronakan Marzakan Akumb=BKMA
Los Angeles FC=LAFC
CA Mineiro=Atlético Mineiro
SK Rapid=Rapid Wien
FC Metalist 1925 Kharkiv=Metalist 1925
Espanyol de Barcelona=Espanyol
Celta de Vigo=Celta Vigo
Espérance Sportive Troyes Aube Champagne=Troyes
Association Jeunesse Auxerroise=Auxerre
Angers Sporting Club de l'Ouest=Angers
OGC Nice Côte d'Azur=Nice
Stade Brestois 29=Brest
Stade Rennais=Rennes
Strasbourg Alsace=Strasbourg
Racing Club de Lens=Lens
Olympique Lyonnais=Lyon
Stade Lavallois Mayenne=Laval
Rodez Aveyron Football=Rodez
En Avant Guingamp=Guingamp
Sochaux Montbéliard=Sochaux
Nancy-Lorraine=Nancy
US du Littoral de Dunkerque=Dunkerque
Manchester United=Man United
Manchester City=Man City
Newcastle United=Newcastle
Tottenham Hotspur=Tottenham
Brighton & Hove Albion=Brighton
Wolverhampton Wanderers=Wolves
West Ham United=West Ham
Heart of Midlothian=Hearts
Bayern München=Bayern Munich
Bayer Leverkusen=Leverkusen
Borussia Dortmund=Dortmund
Borussia VfL Mönchengladbach=Mönchengladbach
RasenBallsport Leipzig=RB Leipzig
Hamburger SV=Hamburg
Braunschweiger TSV Eintracht=Braunschweig
Hannoverscher Sportverein=Hannover 96
Karlsruher=Karlsruhe
Kieler SV Holstein=Holstein Kiel
Düsseldorfer TuS Fortuna=Düsseldorf
Atlético de Madrid=Atlético Madrid
Real Sociedad de Fútbol=Real Sociedad
Real Racing=Racing
Rayo Vallecano de Madrid=Rayo Vallecano
Deportivo de A Coruña=Deportivo
Atalanta Bergamasca=Atalanta
Internazionale Milano=Inter Milan
Sporting Clube de Portugal=Sporting CP
Sporting Braga=Braga
Vitória SC Guimarães=Vitória SC
Foot Estrela=Estrela Amadora
Alkmaar Zaanstreek=AZ Alkmaar
Nijmegen Eendracht Combinatie=NEC
Cambuur Leeuwarden=Cambuur
Feyenoord Rotterdam=Feyenoord
Royale Union Saint-Gilloise=Union SG
KRC Genk=Genk
Çaykur Rizespor=Rizespor
Beşiktaş Jimnastik=Beşiktaş
Linzer Athletik Sport Klub=LASK
Aarhus Gymnastikforening=AGF
Kuopion Palloseura=KuPS
Crvena zvezda Beograd=Crvena zvezda
Fotbal Club FCSB=FCSB
Universitatea Craiova Club Sportiv=Univ. Craiova
Hapoel Be'er Sheva=H. Be’er Sheva
Grêmio FB Porto Alegrense=Grêmio
Corinthians Paulista=Corinthians
SC do Recife=Sport Recife
Santos FC Sao Paulo=Santos`
    .split("\n")
    .map((line) => line.split("="))
    .map(([name, short = name]) => [name, short]),
);
