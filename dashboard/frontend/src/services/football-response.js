/** Decode a football API reply without converting an interrupted body read into a service error. */
export async function readFootballResponse(response, signal) {
  let body;
  try {
    body = await response.json();
  } catch (error) {
    signal?.throwIfAborted();
    if (error?.name === "AbortError") throw error;
    const unavailable = new Error(
      "La connexion aux données est momentanément indisponible.",
    );
    unavailable.status = response.status;
    throw unavailable;
  }
  if (!response.ok || body.error) {
    const error = new Error(
      body.error?.message || "Les données ne sont pas disponibles.",
    );
    error.code = body.error?.code;
    error.status = response.status;
    throw error;
  }
  return body;
}
