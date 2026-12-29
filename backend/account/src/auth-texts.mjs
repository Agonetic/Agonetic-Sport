/**
 * The e-mails that carry a code or a link of Neon Auth, in the site's 8 languages (auth-mails.mjs). `code` and `link` hold,
 * for each kind (confirm: the address; reset: the password; other: signing in, or anything new), the title of a code's
 * e-mail, and for a link its first sentence, its subject, which is its title too, and the words on it. `{name}` is a value
 * put in by the code.
 */
export const AUTH_MAILS = {
  fr: {
    subject: "{code} : votre code Agonetic Sport",
    code: {
      confirm: "Confirmez votre adresse e-mail",
      reset: "Choisissez un nouveau mot de passe",
      other: "Votre code Agonetic Sport",
    },
    enter: "Saisissez ce code sur Agonetic Sport :",
    link: {
      confirm: ["Ouvrez ce lien pour confirmer votre adresse e-mail :", "Confirmez votre adresse e-mail", "Confirmer mon adresse"],
      reset: ["Ouvrez ce lien pour choisir un nouveau mot de passe :", "Votre nouveau mot de passe Agonetic Sport", "Choisir un mot de passe"],
      other: ["Ouvrez ce lien pour continuer sur Agonetic Sport :", "Votre lien Agonetic Sport", "Continuer"],
    },
    lasts: "Il est valable {time}.",
    keepCode: "Ne le donnez à personne : nous ne vous le demanderons jamais.",
    keepLink: "Ne transférez pas cet e-mail : ce lien donne accès à votre compte.",
    ignore: "Vous n'avez rien demandé ? Ignorez cet e-mail, rien ne changera.",
  },
  en: {
    subject: "{code} is your Agonetic Sport code",
    code: {
      confirm: "Confirm your email address",
      reset: "Choose a new password",
      other: "Your Agonetic Sport code",
    },
    enter: "Enter this code on Agonetic Sport:",
    link: {
      confirm: ["Open this link to confirm your email address:", "Confirm your email address", "Confirm my address"],
      reset: ["Open this link to choose a new password:", "Your new Agonetic Sport password", "Choose a password"],
      other: ["Open this link to continue on Agonetic Sport:", "Your Agonetic Sport link", "Continue"],
    },
    lasts: "It is valid for {time}.",
    keepCode: "Do not give it to anyone: we will never ask you for it.",
    keepLink: "Do not forward this email: the link gives access to your account.",
    ignore: "You did not ask for this? Ignore this email, nothing will change.",
  },
  es: {
    subject: "{code} es tu código de Agonetic Sport",
    code: {
      confirm: "Confirma tu correo electrónico",
      reset: "Elige una contraseña nueva",
      other: "Tu código de Agonetic Sport",
    },
    enter: "Introduce este código en Agonetic Sport:",
    link: {
      confirm: ["Abre este enlace para confirmar tu correo electrónico:", "Confirma tu correo electrónico", "Confirmar mi correo"],
      reset: ["Abre este enlace para elegir una contraseña nueva:", "Tu nueva contraseña de Agonetic Sport", "Elegir una contraseña"],
      other: ["Abre este enlace para continuar en Agonetic Sport:", "Tu enlace de Agonetic Sport", "Continuar"],
    },
    lasts: "Es válido durante {time}.",
    keepCode: "No se lo des a nadie: nunca te lo pediremos.",
    keepLink: "No reenvíes este correo: el enlace da acceso a tu cuenta.",
    ignore: "¿No has pedido nada? Ignora este correo, no cambiará nada.",
  },
  pt: {
    subject: "{code} é o seu código do Agonetic Sport",
    code: {
      confirm: "Confirme seu e-mail",
      reset: "Escolha uma nova senha",
      other: "Seu código do Agonetic Sport",
    },
    enter: "Digite este código no Agonetic Sport:",
    link: {
      confirm: ["Abra este link para confirmar seu e-mail:", "Confirme seu e-mail", "Confirmar meu e-mail"],
      reset: ["Abra este link para escolher uma nova senha:", "Sua nova senha do Agonetic Sport", "Escolher uma senha"],
      other: ["Abra este link para continuar no Agonetic Sport:", "Seu link do Agonetic Sport", "Continuar"],
    },
    lasts: "Ele é válido por {time}.",
    keepCode: "Não o informe a ninguém: nunca vamos pedi-lo a você.",
    keepLink: "Não encaminhe este e-mail: o link dá acesso à sua conta.",
    ignore: "Não pediu nada? Ignore este e-mail, nada vai mudar.",
  },
  de: {
    subject: "{code} ist dein Code für Agonetic Sport",
    code: {
      confirm: "Bestätige deine E-Mail-Adresse",
      reset: "Wähle ein neues Passwort",
      other: "Dein Code für Agonetic Sport",
    },
    enter: "Gib diesen Code bei Agonetic Sport ein:",
    link: {
      confirm: ["Öffne diesen Link, um deine E-Mail-Adresse zu bestätigen:", "Bestätige deine E-Mail-Adresse", "Adresse bestätigen"],
      reset: ["Öffne diesen Link, um ein neues Passwort zu wählen:", "Dein neues Passwort für Agonetic Sport", "Passwort wählen"],
      other: ["Öffne diesen Link, um bei Agonetic Sport fortzufahren:", "Dein Link für Agonetic Sport", "Weiter"],
    },
    lasts: "Er gilt {time}.",
    keepCode: "Gib ihn niemandem: Wir werden dich nie danach fragen.",
    keepLink: "Leite diese E-Mail nicht weiter: Der Link öffnet dein Konto.",
    ignore: "Du hast nichts angefordert? Ignoriere diese E-Mail, es ändert sich nichts.",
  },
  nl: {
    subject: "{code} is je code voor Agonetic Sport",
    code: {
      confirm: "Bevestig je e-mailadres",
      reset: "Kies een nieuw wachtwoord",
      other: "Je code voor Agonetic Sport",
    },
    enter: "Vul deze code in op Agonetic Sport:",
    link: {
      confirm: ["Open deze link om je e-mailadres te bevestigen:", "Bevestig je e-mailadres", "Mijn adres bevestigen"],
      reset: ["Open deze link om een nieuw wachtwoord te kiezen:", "Je nieuwe wachtwoord voor Agonetic Sport", "Een wachtwoord kiezen"],
      other: ["Open deze link om verder te gaan op Agonetic Sport:", "Je link voor Agonetic Sport", "Doorgaan"],
    },
    lasts: "Hij is {time} geldig.",
    keepCode: "Geef hem aan niemand: wij zullen er nooit om vragen.",
    keepLink: "Stuur deze e-mail niet door: de link geeft toegang tot je account.",
    ignore: "Niets aangevraagd? Negeer deze e-mail, er verandert niets.",
  },
  it: {
    subject: "{code} è il tuo codice Agonetic Sport",
    code: {
      confirm: "Conferma il tuo indirizzo email",
      reset: "Scegli una nuova password",
      other: "Il tuo codice Agonetic Sport",
    },
    enter: "Inserisci questo codice su Agonetic Sport:",
    link: {
      confirm: ["Apri questo link per confermare il tuo indirizzo email:", "Conferma il tuo indirizzo email", "Conferma il mio indirizzo"],
      reset: ["Apri questo link per scegliere una nuova password:", "La tua nuova password Agonetic Sport", "Scegli una password"],
      other: ["Apri questo link per continuare su Agonetic Sport:", "Il tuo link Agonetic Sport", "Continua"],
    },
    lasts: "È valido per {time}.",
    keepCode: "Non darlo a nessuno: non te lo chiederemo mai.",
    keepLink: "Non inoltrare questa email: il link dà accesso al tuo account.",
    ignore: "Non hai chiesto nulla? Ignora questa email, non cambierà niente.",
  },
  ru: {
    subject: "{code} — ваш код Agonetic Sport",
    code: {
      confirm: "Подтвердите адрес электронной почты",
      reset: "Выберите новый пароль",
      other: "Ваш код Agonetic Sport",
    },
    enter: "Введите этот код на Agonetic Sport:",
    link: {
      confirm: ["Откройте эту ссылку, чтобы подтвердить адрес электронной почты:", "Подтвердите адрес электронной почты", "Подтвердить адрес"],
      reset: ["Откройте эту ссылку, чтобы выбрать новый пароль:", "Новый пароль Agonetic Sport", "Выбрать пароль"],
      other: ["Откройте эту ссылку, чтобы продолжить на Agonetic Sport:", "Ваша ссылка Agonetic Sport", "Продолжить"],
    },
    lasts: "Срок действия: {time}.",
    keepCode: "Никому его не сообщайте: мы никогда его не спросим.",
    keepLink: "Не пересылайте это письмо: ссылка открывает доступ к вашему аккаунту.",
    ignore: "Вы ничего не запрашивали? Не обращайте внимания на это письмо, ничего не изменится.",
  },
};
