"use client";
// Apart from PlanGate.jsx: every page carries this link, for a favourite the plan refuses (hooks/ResearchContext.jsx).
import Link from "next/link";
import { keepLockedPage, PLANS_PATH } from "../services/plan-access.js";

/** To the plans, the one that opens this block first; the page is kept, to come back to once it is open. */
export default function PlansLink({ plan, ...rest }) {
  return (
    <Link
      prefetch={false}
      href={`${PLANS_PATH}?offre=${plan}`}
      onClick={keepLockedPage}
      {...rest}
    />
  );
}
