// Terms of sale use the same related notices in every region. Only the English
// contracts share the price table and online withdrawal link.
import Link from "next/link";
import {
  LegalField,
  LegalPublisher,
  LegalTable,
} from "../components/Legal.jsx";

export const saleSiblings = Object.freeze([
  { path: "/conditions-utilisation/", title: "Conditions d'utilisation" },
  { path: "/confidentialite/", title: "Confidentialité" },
]);

export const EnglishPublisher = () => <LegalPublisher lang="en" />;
export const Address = () => <LegalField name="publisherAddress" before=", " />;
export const Email = () => <LegalField name="supportEmail" />;
export const Withdraw = () => (
  <Link prefetch={false} href="/retractation">
    Withdraw from contract here
  </Link>
);

export function PlanPrices() {
  return (
    <LegalTable
      caption="Plans and prices"
      columns={["Plan", "What it includes", "Monthly", "Yearly"]}
      nowrap={[2, 3]}
      rows={[
        [
          "Free",
          "The statistics, ratings and forecasts open to all, with or without an account.",
          "€0",
          "€0",
        ],
        [
          "Plus",
          "Everything in Free, and the features reserved for Plus.",
          <LegalField key="pm" name="pricePlusMonthly" lang="en" />,
          <LegalField key="py" name="pricePlusYearly" lang="en" />,
        ],
        [
          "Pro",
          "Everything in Plus, and the features reserved for Pro.",
          <LegalField key="rm" name="priceProMonthly" lang="en" />,
          <LegalField key="ry" name="priceProYearly" lang="en" />,
        ],
      ]}
    />
  );
}
