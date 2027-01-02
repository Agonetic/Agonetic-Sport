import { GRADE_HIGH } from "../services/grades.js";
import s from "./MatchTabs.module.css";

export const matchGradeClass = (grade) =>
  grade == null
    ? ""
    : grade >= GRADE_HIGH
      ? s.gradeHigh
      : grade < 45
        ? s.gradeLow
        : "";
