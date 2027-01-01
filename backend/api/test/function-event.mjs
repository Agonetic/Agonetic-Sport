export const event = (path = "/api/x", headers = {}, method = "GET") => ({
  version: "2.0",
  rawPath: path,
  rawQueryString: "",
  headers,
  requestContext: { http: { method } },
});
