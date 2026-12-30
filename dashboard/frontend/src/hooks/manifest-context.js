"use client";
import { createContext, useContext } from "react";

/** The publication's manifest, for the hooks that FootballContext.jsx itself is built on; null outside of the provider. */
export const ManifestContext = createContext(null);
export const useManifest = () => useContext(ManifestContext);
