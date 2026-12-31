// Server-only texts of /plugins (how to add Agonetic Sport to Claude, ChatGPT, Gemini) and of /autoriser (the page on which
// an account lets one of them in), in 8 languages, as assistant-server.js: the browser receives its language alone.
import { DEFAULT_LANGUAGE, normalizeLanguage } from "./config.js";

const COPY = {
  fr: {
    plugins: {
      title: "Agonetic dans votre IA",
      metaDescription:
        "Ajoutez Agonetic Sport à Claude, ChatGPT ou Gemini : votre IA répond à vos questions de football avec nos données. Gratuit avec un compte.",
      lead: "Posez vos questions à l’IA que vous utilisez déjà : elle répond avec les données d’Agonetic Sport. C’est gratuit avec un compte, et elle lit tout ce que comprend votre offre.",
      copy: "Copier l’adresse",
      copied: "Copié",
      listed: [
        "Ouvrez la page d’Agonetic Sport et ajoutez le plugin.",
        "Connectez-vous avec votre compte Agonetic Sport.",
      ],
      openListing: "Ouvrir la page",
      apps: {
        claude: {
          steps: [
            "Cliquez sur « Ajouter à Claude » et confirmez.",
            "Connectez-vous avec votre compte Agonetic Sport.",
          ],
          action: "Ajouter à Claude",
          note: "Toutes les offres de Claude, la gratuite comprise",
        },
        chatgpt: {
          steps: [
            "Dans ChatGPT, ouvrez Plugins, puis « + » et « Add custom MCP server ».",
            "Collez l’adresse du serveur et créez le plugin.",
            "Connectez-vous avec votre compte Agonetic Sport.",
          ],
          action: "Ouvrir ChatGPT",
          note: "Sur ordinateur, selon votre offre ChatGPT",
        },
        gemini: {
          steps: [
            "Dans Gemini, ouvrez les paramètres, puis « Connected Apps » et « Add a custom app ».",
            "Collez l’adresse du serveur.",
            "Connectez-vous avec votre compte Agonetic Sport.",
          ],
          action: "Ouvrir Gemini",
          note: "Aux États-Unis et en anglais pour l’instant, avec un compte Google personnel",
        },
        other: {
          name: "Antigravity, Claude Code et les autres",
          steps: [
            "Ajoutez l’adresse du serveur dans les réglages MCP de l’application.",
            "Connectez-vous avec votre compte Agonetic Sport.",
          ],
        },
      },
      askTitle: "Des questions pour commencer",
      examples: [
        "Prépare-moi le match de ce soir",
        "Qui marque le plus en Ligue 1 cette saison ?",
        "Quelles chances Arsenal a-t-il d’être champion ?",
        "Compare Ousmane Dembélé et Bukayo Saka",
      ],
      dataTitle: "Ce que votre IA peut lire",
      data: [
        "Les données de football comprises dans votre offre, et rien d’autre : ni votre mot de passe, ni vos paiements, ni vos favoris.",
        "Vos conversations restent dans votre application. Agonetic Sport reçoit seulement ce qu’elle cherche : un joueur, un club, un match.",
        "Pour arrêter, déconnectez votre IA dans « Mon compte ».",
      ],
      plans: "Voir les offres",
      privacy: "Confidentialité",
    },
    authorize: {
      title: "Connecter {app}",
      app: "cette application",
      loading: "Chargement",
      account: "Avec le compte {email}",
      can: "L’application pourra",
      data: "Lire les données de football comprises dans votre offre",
      name: "Voir votre nom",
      email: "Voir votre adresse e-mail",
      stay: "Rester connectée, jusqu’à ce que vous la déconnectiez dans « Mon compte »",
      never:
        "Elle ne verra ni votre mot de passe, ni vos paiements, et ne pourra rien modifier.",
      host: "Vous retournerez ensuite vers {host}.",
      local: "Vous retournerez ensuite vers une application de cet appareil.",
      sure: "Acceptez seulement si vous venez de lancer cette connexion.",
      allow: "Autoriser",
      deny: "Refuser",
      done: "Vous pouvez revenir à votre application.",
      expired:
        "Cette demande n’est plus valable. Relancez la connexion depuis votre application.",
      failed:
        "La connexion n’a pas abouti. Relancez-la depuis votre application.",
      limit:
        "Trop d’applications sont connectées à votre compte. Déconnectez-en une dans « Mon compte », puis recommencez.",
    },
  },
  en: {
    plugins: {
      title: "Agonetic in your AI",
      metaDescription:
        "Add Agonetic Sport to Claude, ChatGPT or Gemini: your football questions are answered from our data. Free with an account.",
      lead: "Ask the AI you already use: it answers with Agonetic Sport’s data. It is free with an account, and you get what your plan opens.",
      copy: "Copy the address",
      copied: "Copied",
      listed: [
        "Open the Agonetic Sport listing and add it.",
        "Sign in with your Agonetic Sport account.",
      ],
      openListing: "Open the listing",
      apps: {
        claude: {
          steps: [
            "Click “Add to Claude” and confirm.",
            "Sign in with your Agonetic Sport account.",
          ],
          action: "Add to Claude",
          note: "Every Claude plan, the free one included",
        },
        chatgpt: {
          steps: [
            "In ChatGPT, open Plugins, then “+” and “Add custom MCP server”.",
            "Paste the server address and create the plugin.",
            "Sign in with your Agonetic Sport account.",
          ],
          action: "Open ChatGPT",
          note: "On a computer, depending on your ChatGPT plan",
        },
        gemini: {
          steps: [
            "In Gemini, open Settings, then “Connected Apps” and “Add a custom app”.",
            "Paste the server address.",
            "Sign in with your Agonetic Sport account.",
          ],
          action: "Open Gemini",
          note: "In the United States and in English for now, with a personal Google account",
        },
        other: {
          name: "Antigravity, Claude Code and others",
          steps: [
            "Add the server address in the app’s MCP settings.",
            "Sign in with your Agonetic Sport account.",
          ],
        },
      },
      askTitle: "Questions to start with",
      examples: [
        "Get me ready for tonight’s match",
        "Who has scored the most in Ligue 1 this season?",
        "What are Arsenal’s chances of winning the title?",
        "Compare Ousmane Dembélé and Bukayo Saka",
      ],
      dataTitle: "What your AI can read",
      data: [
        "The football data your plan opens, and nothing else: not your password, your payments or your favourites.",
        "Your conversations stay in your app. Agonetic Sport only receives what it looks up: a player, a club, a match.",
        "To stop, disconnect your AI in “My account”.",
      ],
      plans: "See the plans",
      privacy: "Privacy",
    },
    authorize: {
      title: "Connect {app}",
      app: "this app",
      loading: "Loading",
      account: "With the account {email}",
      can: "The app will be able to",
      data: "Read the football data your plan opens",
      name: "See your name",
      email: "See your e-mail address",
      stay: "Stay connected, until you disconnect it in “My account”",
      never:
        "It will not see your password or your payments, and cannot change anything.",
      host: "You will then go back to {host}.",
      local: "You will then go back to an app on this device.",
      sure: "Accept only if you have just started this connection.",
      allow: "Allow",
      deny: "Decline",
      done: "You can go back to your app.",
      expired:
        "This request is no longer valid. Start the connection again from your app.",
      failed:
        "The connection did not go through. Start it again from your app.",
      limit:
        "Too many apps are connected to your account. Disconnect one in “My account”, then try again.",
    },
  },
  es: {
    plugins: {
      title: "Agonetic en tu IA",
      metaDescription:
        "Añade Agonetic Sport a Claude, ChatGPT o Gemini: tus preguntas de fútbol se responden con nuestros datos. Gratis con una cuenta.",
      lead: "Pregunta a la IA que ya usas: responde con los datos de Agonetic Sport. Es gratis con una cuenta, y tienes lo que abre tu plan.",
      copy: "Copiar la dirección",
      copied: "Copiado",
      listed: [
        "Abre la ficha de Agonetic Sport y añádela.",
        "Inicia sesión con tu cuenta de Agonetic Sport.",
      ],
      openListing: "Abrir la ficha",
      apps: {
        claude: {
          steps: [
            "Haz clic en «Añadir a Claude» y confirma.",
            "Inicia sesión con tu cuenta de Agonetic Sport.",
          ],
          action: "Añadir a Claude",
          note: "Todos los planes de Claude, incluido el gratuito",
        },
        chatgpt: {
          steps: [
            "En ChatGPT, abre Plugins, luego «+» y «Add custom MCP server».",
            "Pega la dirección del servidor y crea el plugin.",
            "Inicia sesión con tu cuenta de Agonetic Sport.",
          ],
          action: "Abrir ChatGPT",
          note: "En ordenador, según tu plan de ChatGPT",
        },
        gemini: {
          steps: [
            "En Gemini, abre los ajustes, luego «Connected Apps» y «Add a custom app».",
            "Pega la dirección del servidor.",
            "Inicia sesión con tu cuenta de Agonetic Sport.",
          ],
          action: "Abrir Gemini",
          note: "Por ahora en Estados Unidos y en inglés, con una cuenta personal de Google",
        },
        other: {
          name: "Antigravity, Claude Code y las demás",
          steps: [
            "Añade la dirección del servidor en los ajustes MCP de la aplicación.",
            "Inicia sesión con tu cuenta de Agonetic Sport.",
          ],
        },
      },
      askTitle: "Preguntas para empezar",
      examples: [
        "Prepárame el partido de esta noche",
        "¿Quién marca más en la Ligue 1 esta temporada?",
        "¿Qué opciones tiene el Arsenal de ser campeón?",
        "Compara a Ousmane Dembélé y Bukayo Saka",
      ],
      dataTitle: "Lo que tu IA puede leer",
      data: [
        "Los datos de fútbol que abre tu plan, y nada más: ni tu contraseña, ni tus pagos, ni tus favoritos.",
        "Tus conversaciones se quedan en tu aplicación. Agonetic Sport solo recibe lo que busca: un jugador, un club, un partido.",
        "Para dejarlo, desconecta tu IA en «Mi cuenta».",
      ],
      plans: "Ver los planes",
      privacy: "Privacidad",
    },
    authorize: {
      title: "Conectar {app}",
      app: "esta aplicación",
      loading: "Cargando",
      account: "Con la cuenta {email}",
      can: "La aplicación podrá",
      data: "Leer los datos de fútbol que abre tu plan",
      name: "Ver tu nombre",
      email: "Ver tu dirección de correo",
      stay: "Seguir conectada, hasta que la desconectes en «Mi cuenta»",
      never: "No verá tu contraseña ni tus pagos, y no podrá cambiar nada.",
      host: "Después volverás a {host}.",
      local: "Después volverás a una aplicación de este dispositivo.",
      sure: "Acepta solo si acabas de iniciar esta conexión.",
      allow: "Autorizar",
      deny: "Rechazar",
      done: "Puedes volver a tu aplicación.",
      expired:
        "Esta solicitud ya no es válida. Vuelve a iniciar la conexión desde tu aplicación.",
      failed:
        "La conexión no se ha completado. Vuelve a iniciarla desde tu aplicación.",
      limit:
        "Hay demasiadas aplicaciones conectadas a tu cuenta. Desconecta una en «Mi cuenta» y vuelve a intentarlo.",
    },
  },
  de: {
    plugins: {
      title: "Agonetic in Ihrer KI",
      metaDescription:
        "Fügen Sie Agonetic Sport zu Claude, ChatGPT oder Gemini hinzu: Ihre Fußballfragen werden mit unseren Daten beantwortet. Kostenlos mit einem Konto.",
      lead: "Fragen Sie die KI, die Sie schon nutzen: Sie antwortet mit den Daten von Agonetic Sport. Das ist mit einem Konto kostenlos, und Sie erhalten, was Ihr Tarif öffnet.",
      copy: "Adresse kopieren",
      copied: "Kopiert",
      listed: [
        "Öffnen Sie den Eintrag von Agonetic Sport und fügen Sie ihn hinzu.",
        "Melden Sie sich mit Ihrem Konto von Agonetic Sport an.",
      ],
      openListing: "Eintrag öffnen",
      apps: {
        claude: {
          steps: [
            "Klicken Sie auf „Zu Claude hinzufügen“ und bestätigen Sie.",
            "Melden Sie sich mit Ihrem Konto von Agonetic Sport an.",
          ],
          action: "Zu Claude hinzufügen",
          note: "Alle Tarife von Claude, auch der kostenlose",
        },
        chatgpt: {
          steps: [
            "Öffnen Sie in ChatGPT Plugins, dann „+“ und „Add custom MCP server“.",
            "Fügen Sie die Serveradresse ein und erstellen Sie das Plugin.",
            "Melden Sie sich mit Ihrem Konto von Agonetic Sport an.",
          ],
          action: "ChatGPT öffnen",
          note: "Am Computer, je nach Ihrem ChatGPT-Tarif",
        },
        gemini: {
          steps: [
            "Öffnen Sie in Gemini die Einstellungen, dann „Connected Apps“ und „Add a custom app“.",
            "Fügen Sie die Serveradresse ein.",
            "Melden Sie sich mit Ihrem Konto von Agonetic Sport an.",
          ],
          action: "Gemini öffnen",
          note: "Vorerst in den USA und auf Englisch, mit einem privaten Google-Konto",
        },
        other: {
          name: "Antigravity, Claude Code und andere",
          steps: [
            "Tragen Sie die Serveradresse in den MCP-Einstellungen der App ein.",
            "Melden Sie sich mit Ihrem Konto von Agonetic Sport an.",
          ],
        },
      },
      askTitle: "Fragen für den Anfang",
      examples: [
        "Bereite mich auf das Spiel heute Abend vor",
        "Wer trifft diese Saison in der Ligue 1 am häufigsten?",
        "Welche Titelchancen hat Arsenal?",
        "Vergleiche Ousmane Dembélé und Bukayo Saka",
      ],
      dataTitle: "Was Ihre KI lesen kann",
      data: [
        "Die Fußballdaten, die Ihr Tarif öffnet, und sonst nichts: weder Ihr Passwort noch Ihre Zahlungen oder Favoriten.",
        "Ihre Gespräche bleiben in Ihrer App. Agonetic Sport erhält nur, was sie nachschlägt: einen Spieler, einen Verein, ein Spiel.",
        "Zum Beenden trennen Sie Ihre KI in „Mein Konto“.",
      ],
      plans: "Tarife ansehen",
      privacy: "Datenschutz",
    },
    authorize: {
      title: "{app} verbinden",
      app: "Diese App",
      loading: "Wird geladen",
      account: "Mit dem Konto {email}",
      can: "Die App kann dann",
      data: "Die Fußballdaten lesen, die Ihr Tarif öffnet",
      name: "Ihren Namen sehen",
      email: "Ihre E-Mail-Adresse sehen",
      stay: "Verbunden bleiben, bis Sie sie in „Mein Konto“ trennen",
      never:
        "Sie sieht weder Ihr Passwort noch Ihre Zahlungen und kann nichts ändern.",
      host: "Danach kehren Sie zu {host} zurück.",
      local: "Danach kehren Sie zu einer App auf diesem Gerät zurück.",
      sure: "Stimmen Sie nur zu, wenn Sie diese Verbindung gerade selbst gestartet haben.",
      allow: "Erlauben",
      deny: "Ablehnen",
      done: "Sie können zu Ihrer App zurückkehren.",
      expired:
        "Diese Anfrage ist nicht mehr gültig. Starten Sie die Verbindung in Ihrer App neu.",
      failed:
        "Die Verbindung kam nicht zustande. Starten Sie sie in Ihrer App neu.",
      limit:
        "Mit Ihrem Konto sind zu viele Apps verbunden. Trennen Sie eine in „Mein Konto“ und versuchen Sie es erneut.",
    },
  },
  it: {
    plugins: {
      title: "Agonetic nella tua IA",
      metaDescription:
        "Aggiungi Agonetic Sport a Claude, ChatGPT o Gemini: le tue domande di calcio trovano risposta nei nostri dati. Gratis con un account.",
      lead: "Chiedi all’IA che usi già: risponde con i dati di Agonetic Sport. È gratis con un account, e trovi ciò che apre il tuo piano.",
      copy: "Copia l’indirizzo",
      copied: "Copiato",
      listed: [
        "Apri la scheda di Agonetic Sport e aggiungila.",
        "Accedi con il tuo account Agonetic Sport.",
      ],
      openListing: "Apri la scheda",
      apps: {
        claude: {
          steps: [
            "Fai clic su «Aggiungi a Claude» e conferma.",
            "Accedi con il tuo account Agonetic Sport.",
          ],
          action: "Aggiungi a Claude",
          note: "Tutti i piani di Claude, compreso quello gratuito",
        },
        chatgpt: {
          steps: [
            "In ChatGPT, apri Plugins, poi «+» e «Add custom MCP server».",
            "Incolla l’indirizzo del server e crea il plugin.",
            "Accedi con il tuo account Agonetic Sport.",
          ],
          action: "Apri ChatGPT",
          note: "Da computer, secondo il tuo piano ChatGPT",
        },
        gemini: {
          steps: [
            "In Gemini, apri le impostazioni, poi «Connected Apps» e «Add a custom app».",
            "Incolla l’indirizzo del server.",
            "Accedi con il tuo account Agonetic Sport.",
          ],
          action: "Apri Gemini",
          note: "Per ora negli Stati Uniti e in inglese, con un account Google personale",
        },
        other: {
          name: "Antigravity, Claude Code e le altre",
          steps: [
            "Aggiungi l’indirizzo del server nelle impostazioni MCP dell’app.",
            "Accedi con il tuo account Agonetic Sport.",
          ],
        },
      },
      askTitle: "Domande per cominciare",
      examples: [
        "Preparami alla partita di stasera",
        "Chi segna di più in Ligue 1 in questa stagione?",
        "Che probabilità ha l’Arsenal di vincere il titolo?",
        "Confronta Ousmane Dembélé e Bukayo Saka",
      ],
      dataTitle: "Cosa può leggere la tua IA",
      data: [
        "I dati di calcio che apre il tuo piano, e nient’altro: né la password, né i pagamenti, né i preferiti.",
        "Le tue conversazioni restano nella tua app. Agonetic Sport riceve solo ciò che cerca: un giocatore, un club, una partita.",
        "Per smettere, scollega la tua IA in «Il mio account».",
      ],
      plans: "Vedi i piani",
      privacy: "Privacy",
    },
    authorize: {
      title: "Collega {app}",
      app: "questa app",
      loading: "Caricamento",
      account: "Con l’account {email}",
      can: "L’app potrà",
      data: "Leggere i dati di calcio che apre il tuo piano",
      name: "Vedere il tuo nome",
      email: "Vedere il tuo indirizzo e-mail",
      stay: "Restare collegata, finché non la scolleghi in «Il mio account»",
      never:
        "Non vedrà la password né i pagamenti, e non potrà modificare nulla.",
      host: "Poi tornerai a {host}.",
      local: "Poi tornerai a un’app di questo dispositivo.",
      sure: "Accetta solo se hai appena avviato questo collegamento.",
      allow: "Autorizza",
      deny: "Rifiuta",
      done: "Puoi tornare alla tua app.",
      expired:
        "Questa richiesta non è più valida. Riavvia il collegamento dalla tua app.",
      failed: "Il collegamento non è riuscito. Riavvialo dalla tua app.",
      limit:
        "Troppe app sono collegate al tuo account. Scollegane una in «Il mio account», poi riprova.",
    },
  },
  nl: {
    plugins: {
      title: "Agonetic in je AI",
      metaDescription:
        "Voeg Agonetic Sport toe aan Claude, ChatGPT of Gemini: je voetbalvragen worden beantwoord met onze gegevens. Gratis met een account.",
      lead: "Vraag het aan de AI die je al gebruikt: die antwoordt met de gegevens van Agonetic Sport. Het is gratis met een account, en je krijgt wat je abonnement opent.",
      copy: "Adres kopiëren",
      copied: "Gekopieerd",
      listed: [
        "Open de pagina van Agonetic Sport en voeg het toe.",
        "Log in met je account van Agonetic Sport.",
      ],
      openListing: "Pagina openen",
      apps: {
        claude: {
          steps: [
            "Klik op ‘Aan Claude toevoegen’ en bevestig.",
            "Log in met je account van Agonetic Sport.",
          ],
          action: "Aan Claude toevoegen",
          note: "Alle abonnementen van Claude, ook het gratis",
        },
        chatgpt: {
          steps: [
            "Open in ChatGPT Plugins, dan ‘+’ en ‘Add custom MCP server’.",
            "Plak het serveradres en maak de plugin aan.",
            "Log in met je account van Agonetic Sport.",
          ],
          action: "ChatGPT openen",
          note: "Op een computer, afhankelijk van je ChatGPT-abonnement",
        },
        gemini: {
          steps: [
            "Open in Gemini de instellingen, dan ‘Connected Apps’ en ‘Add a custom app’.",
            "Plak het serveradres.",
            "Log in met je account van Agonetic Sport.",
          ],
          action: "Gemini openen",
          note: "Voorlopig in de Verenigde Staten en in het Engels, met een persoonlijk Google-account",
        },
        other: {
          name: "Antigravity, Claude Code en andere",
          steps: [
            "Voeg het serveradres toe in de MCP-instellingen van de app.",
            "Log in met je account van Agonetic Sport.",
          ],
        },
      },
      askTitle: "Vragen om mee te beginnen",
      examples: [
        "Bereid me voor op de wedstrijd van vanavond",
        "Wie scoort dit seizoen het meest in de Ligue 1?",
        "Hoe groot is de kans dat Arsenal kampioen wordt?",
        "Vergelijk Ousmane Dembélé en Bukayo Saka",
      ],
      dataTitle: "Wat je AI kan lezen",
      data: [
        "De voetbalgegevens die je abonnement opent, en verder niets: niet je wachtwoord, je betalingen of je favorieten.",
        "Je gesprekken blijven in je app. Agonetic Sport krijgt alleen wat die opzoekt: een speler, een club, een wedstrijd.",
        "Stoppen? Ontkoppel je AI in ‘Mijn account’.",
      ],
      plans: "Abonnementen bekijken",
      privacy: "Privacy",
    },
    authorize: {
      title: "{app} koppelen",
      app: "Deze app",
      loading: "Laden",
      account: "Met het account {email}",
      can: "De app kan dan",
      data: "De voetbalgegevens lezen die je abonnement opent",
      name: "Je naam zien",
      email: "Je e-mailadres zien",
      stay: "Gekoppeld blijven, tot je haar ontkoppelt in ‘Mijn account’",
      never:
        "De app ziet je wachtwoord en je betalingen niet en kan niets wijzigen.",
      host: "Daarna ga je terug naar {host}.",
      local: "Daarna ga je terug naar een app op dit apparaat.",
      sure: "Ga alleen akkoord als je deze koppeling net zelf hebt gestart.",
      allow: "Toestaan",
      deny: "Weigeren",
      done: "Je kunt teruggaan naar je app.",
      expired:
        "Dit verzoek is niet meer geldig. Start de koppeling opnieuw vanuit je app.",
      failed: "De koppeling is niet gelukt. Start ze opnieuw vanuit je app.",
      limit:
        "Er zijn te veel apps aan je account gekoppeld. Ontkoppel er een in ‘Mijn account’ en probeer het opnieuw.",
    },
  },
  pt: {
    plugins: {
      title: "Agonetic na sua IA",
      metaDescription:
        "Adicione o Agonetic Sport ao Claude, ao ChatGPT ou ao Gemini: suas perguntas de futebol são respondidas com os nossos dados. Grátis com uma conta.",
      lead: "Pergunte à IA que você já usa: ela responde com os dados do Agonetic Sport. É grátis com uma conta, e você tem o que o seu plano abre.",
      copy: "Copiar o endereço",
      copied: "Copiado",
      listed: [
        "Abra a página do Agonetic Sport e adicione.",
        "Entre com a sua conta do Agonetic Sport.",
      ],
      openListing: "Abrir a página",
      apps: {
        claude: {
          steps: [
            "Clique em “Adicionar ao Claude” e confirme.",
            "Entre com a sua conta do Agonetic Sport.",
          ],
          action: "Adicionar ao Claude",
          note: "Todos os planos do Claude, inclusive o gratuito",
        },
        chatgpt: {
          steps: [
            "No ChatGPT, abra Plugins, depois “+” e “Add custom MCP server”.",
            "Cole o endereço do servidor e crie o plugin.",
            "Entre com a sua conta do Agonetic Sport.",
          ],
          action: "Abrir o ChatGPT",
          note: "No computador, conforme o seu plano do ChatGPT",
        },
        gemini: {
          steps: [
            "No Gemini, abra as configurações, depois “Connected Apps” e “Add a custom app”.",
            "Cole o endereço do servidor.",
            "Entre com a sua conta do Agonetic Sport.",
          ],
          action: "Abrir o Gemini",
          note: "Por enquanto nos Estados Unidos e em inglês, com uma conta pessoal do Google",
        },
        other: {
          name: "Antigravity, Claude Code e outros",
          steps: [
            "Adicione o endereço do servidor nas configurações MCP do aplicativo.",
            "Entre com a sua conta do Agonetic Sport.",
          ],
        },
      },
      askTitle: "Perguntas para começar",
      examples: [
        "Prepare-me para o jogo de hoje à noite",
        "Quem mais marca na Ligue 1 nesta temporada?",
        "Quais as chances de o Arsenal ser campeão?",
        "Compare Ousmane Dembélé e Bukayo Saka",
      ],
      dataTitle: "O que a sua IA pode ler",
      data: [
        "Os dados de futebol que o seu plano abre, e mais nada: nem a sua senha, nem os seus pagamentos, nem os seus favoritos.",
        "Suas conversas ficam no seu aplicativo. O Agonetic Sport recebe apenas o que ele procura: um jogador, um clube, uma partida.",
        "Para parar, desconecte a sua IA em “Minha conta”.",
      ],
      plans: "Ver os planos",
      privacy: "Privacidade",
    },
    authorize: {
      title: "Conectar {app}",
      app: "este aplicativo",
      loading: "Carregando",
      account: "Com a conta {email}",
      can: "O aplicativo poderá",
      data: "Ler os dados de futebol que o seu plano abre",
      name: "Ver o seu nome",
      email: "Ver o seu e-mail",
      stay: "Continuar conectado, até você o desconectar em “Minha conta”",
      never:
        "Ele não verá a sua senha nem os seus pagamentos, e não poderá alterar nada.",
      host: "Depois você voltará para {host}.",
      local: "Depois você voltará para um aplicativo deste aparelho.",
      sure: "Aceite apenas se você acabou de iniciar esta conexão.",
      allow: "Autorizar",
      deny: "Recusar",
      done: "Você pode voltar para o seu aplicativo.",
      expired:
        "Este pedido não é mais válido. Inicie a conexão de novo no seu aplicativo.",
      failed: "A conexão não foi concluída. Inicie de novo no seu aplicativo.",
      limit:
        "Há aplicativos demais conectados à sua conta. Desconecte um em “Minha conta” e tente de novo.",
    },
  },
  ru: {
    plugins: {
      title: "Agonetic в вашем ИИ",
      metaDescription:
        "Добавьте Agonetic Sport в Claude, ChatGPT или Gemini: на вопросы о футболе ответят наши данные. Бесплатно с аккаунтом.",
      lead: "Спросите ИИ, которым вы уже пользуетесь: он ответит по данным Agonetic Sport. С аккаунтом это бесплатно, и доступно всё, что открывает ваш тариф.",
      copy: "Скопировать адрес",
      copied: "Скопировано",
      listed: [
        "Откройте страницу Agonetic Sport и добавьте его.",
        "Войдите в свой аккаунт Agonetic Sport.",
      ],
      openListing: "Открыть страницу",
      apps: {
        claude: {
          steps: [
            "Нажмите «Добавить в Claude» и подтвердите.",
            "Войдите в свой аккаунт Agonetic Sport.",
          ],
          action: "Добавить в Claude",
          note: "Все тарифы Claude, включая бесплатный",
        },
        chatgpt: {
          steps: [
            "В ChatGPT откройте Plugins, затем «+» и «Add custom MCP server».",
            "Вставьте адрес сервера и создайте плагин.",
            "Войдите в свой аккаунт Agonetic Sport.",
          ],
          action: "Открыть ChatGPT",
          note: "На компьютере, в зависимости от тарифа ChatGPT",
        },
        gemini: {
          steps: [
            "В Gemini откройте настройки, затем «Connected Apps» и «Add a custom app».",
            "Вставьте адрес сервера.",
            "Войдите в свой аккаунт Agonetic Sport.",
          ],
          action: "Открыть Gemini",
          note: "Пока в США и на английском, с личным аккаунтом Google",
        },
        other: {
          name: "Antigravity, Claude Code и другие",
          steps: [
            "Добавьте адрес сервера в настройках MCP приложения.",
            "Войдите в свой аккаунт Agonetic Sport.",
          ],
        },
      },
      askTitle: "Вопросы для начала",
      examples: [
        "Подготовь меня к сегодняшнему матчу",
        "Кто забивает больше всех в Лиге 1 в этом сезоне?",
        "Каковы шансы «Арсенала» стать чемпионом?",
        "Сравни Усмана Дембеле и Букайо Сака",
      ],
      dataTitle: "Что может читать ваш ИИ",
      data: [
        "Футбольные данные, которые открывает ваш тариф, и ничего больше: ни пароль, ни платежи, ни избранное.",
        "Ваши разговоры остаются в приложении. Agonetic Sport получает только то, что оно ищет: игрока, клуб, матч.",
        "Чтобы прекратить, отключите свой ИИ в разделе «Мой аккаунт».",
      ],
      plans: "Смотреть тарифы",
      privacy: "Конфиденциальность",
    },
    authorize: {
      title: "Подключить {app}",
      app: "это приложение",
      loading: "Загрузка",
      account: "С аккаунтом {email}",
      can: "Приложение сможет",
      data: "Читать футбольные данные, которые открывает ваш тариф",
      name: "Видеть ваше имя",
      email: "Видеть ваш адрес e-mail",
      stay: "Оставаться подключённым, пока вы не отключите его в разделе «Мой аккаунт»",
      never: "Оно не увидит ваш пароль и платежи и не сможет ничего изменить.",
      host: "Затем вы вернётесь на {host}.",
      local: "Затем вы вернётесь в приложение на этом устройстве.",
      sure: "Соглашайтесь, только если вы сами только что начали это подключение.",
      allow: "Разрешить",
      deny: "Отклонить",
      done: "Можно вернуться в приложение.",
      expired:
        "Этот запрос больше не действует. Начните подключение заново в своём приложении.",
      failed: "Подключение не удалось. Начните его заново в своём приложении.",
      limit:
        "К вашему аккаунту подключено слишком много приложений. Отключите одно в разделе «Мой аккаунт» и попробуйте снова.",
    },
  },
};

const copyOf = (lang) =>
  COPY[normalizeLanguage(lang)] ?? COPY[DEFAULT_LANGUAGE];
export const pluginsCopy = (lang) => copyOf(lang).plugins;
export const authorizeCopy = (lang) => copyOf(lang).authorize;
