/**
 * The access tokens of an OAuth client (claude.ai connects this way: it has no field for a personal key). The issuer
 * signs them with EdDSA for this server alone: `aud` is the server's public address, so the site's own session, whose
 * audience is the issuer's origin, is refused here, and a token made for another server too. It names the application
 * it was made for, which the account must have let in (backend/account/src/apps.mjs). Off until an issuer is set
 * (server.mjs, VEGA_MCP_ISSUER). Failure modes: FAILURE_MODES.md, M9 to M12 and M24.
 */
import { createRemoteJWKSet, customFetch, errors, jwtVerify } from "jose";
import { isClientId } from "../../../account/src/apps.mjs";
import { CLOCK_SKEW, MAX_TOKEN_LENGTH } from "../../../account/src/session.mjs";

const JWS = /^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$/;
const ACCOUNT_ID = /^[A-Za-z0-9_-]{1,64}$/;
/** The faults of the token itself. Any other one is the key set's: the issuer cannot be read now. */
const TOKEN_FAULTS = [errors.JWSSignatureVerificationFailed, errors.JWTClaimValidationFailed, errors.JWTExpired, errors.JWTInvalid, errors.JWSInvalid, errors.JOSEAlgNotAllowed, errors.JOSENotSupported, errors.JWKSNoMatchingKey, errors.JWKSMultipleMatchingKeys];

/** Whether a bearer has the form of an access token, before any key is asked for. */
export const isToken = (text) => text.length <= MAX_TOKEN_LENGTH && JWS.test(text);

/**
 * `issuer`: the `iss` of the tokens, whose keys are at `<issuer>/.well-known/jwks.json`; `address`: this server's.
 * `verify(token)` gives `{ accountId, clientId }` or `{ reason }`: `token` or `unavailable`.
 */
export function createTokenVerifier({ issuer, address, fetch: ask, clock = () => Math.floor(Date.now() / 1000) }) {
  const keys = createRemoteJWKSet(new URL(`${issuer.replace(/\/+$/, "")}/.well-known/jwks.json`), { timeoutDuration: 3000, cooldownDuration: 30_000, cacheMaxAge: 600_000, ...(ask && { [customFetch]: ask }) });
  return {
    issuer,
    async verify(token) {
      try {
        const { payload } = await jwtVerify(token, keys, { algorithms: ["EdDSA"], issuer, audience: address, currentDate: new Date(clock() * 1000), clockTolerance: CLOCK_SKEW, requiredClaims: ["sub", "exp"] });
        const clientId = payload.client_id ?? payload.azp;
        return ACCOUNT_ID.test(payload.sub) && isClientId(clientId) ? { accountId: payload.sub, clientId } : { reason: "token" };
      } catch (error) {
        return { reason: TOKEN_FAULTS.some((kind) => error instanceof kind) ? "token" : "unavailable" };
      }
    },
  };
}
