// /connexion (VI-38). Accounts off (account-switch.js): the 404 page, as before. Static: no session read here.
import SignInPage from "../../../../../src/views/SignInPage.jsx";
import {
  accountMetadata,
  renderAccountPage,
} from "../../../../../src/server/account-route.jsx";

export async function generateMetadata({ params }) {
  return accountMetadata(params, "account.signIn", "/connexion", "Connexion");
}

export default async function Page({ params }) {
  return renderAccountPage(SignInPage, params);
}
