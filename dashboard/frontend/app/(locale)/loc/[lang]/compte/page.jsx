// /compte (VI-38). Accounts off (account-switch.js): the 404 page, as before. Static: the session is read in the
// browser (services/account-state.js).
import AccountPage from "../../../../../src/views/AccountPage.jsx";
import {
  accountMetadata,
  renderAccountPage,
} from "../../../../../src/server/account-route.jsx";

export async function generateMetadata({ params }) {
  return accountMetadata(params, "account.title", "/compte", "Mon compte");
}

export default async function Page({ params }) {
  return renderAccountPage(AccountPage, params);
}
