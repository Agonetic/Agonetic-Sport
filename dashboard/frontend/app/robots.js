import { SITE_URL } from "../src/server/seo.js";

export default function robots() {
  return {
    rules: [
      {
        userAgent: "*",
        // The share images are the one address under /api/ that a social network has to read.
        allow: ["/", "/api/og"],
        disallow: [
          "/api/",
          "/compte",
          "/connexion",
          "/autoriser",
          "/rapport",
          "/data/",
        ],
      },
    ],
    sitemap: `${SITE_URL}/sitemap.xml`,
  };
}
