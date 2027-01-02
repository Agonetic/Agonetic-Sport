"use client";
import dynamic from "next/dynamic";

// Every page's payload carries the 404 tree: the game's code and styles are
// fetched only where that tree is displayed.
export default dynamic(() => import("./NotFoundGame.jsx"));
