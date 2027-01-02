import {
  Search,
  ArrowRight,
  ArrowUpRight,
  ArrowLeft,
  Users,
  Grid2X2,
  Globe,
  Crosshair,
  X,
  ChevronDown,
  ChevronRight,
  ChevronLeft,
  RotateCcw,
  CalendarDays,
  Trophy,
  Activity,
  CircleDot,
  SlidersHorizontal,
  Check,
  Eye,
  CircleHelp,
  Bookmark,
  GitCompareArrows,
  Save,
  Crown,
  Archive,
  FileText,
  PanelRightOpen,
  PanelRightClose,
  MessageCircle,
} from "lucide-react";
const icons = {
  search: Search,
  arrow: ArrowRight,
  external: ArrowUpRight,
  back: ArrowLeft,
  players: Users,
  pitch: Grid2X2,
  globe: Globe,
  target: Crosshair,
  close: X,
  chevron: ChevronDown,
  right: ChevronRight,
  left: ChevronLeft,
  reset: RotateCcw,
  calendar: CalendarDays,
  trophy: Trophy,
  activity: Activity,
  filters: SlidersHorizontal,
  check: Check,
  eye: Eye,
  info: CircleHelp,
  bookmark: Bookmark,
  compare: GitCompareArrows,
  save: Save,
  crown: Crown,
  archive: Archive,
  report: FileText,
  panelOpen: PanelRightOpen,
  panelClose: PanelRightClose,
  ask: MessageCircle,
};
export default function Icon({ name, className = "" }) {
  const Component = icons[name] || CircleDot;
  return (
    <Component
      className={`icon ${className}`}
      strokeWidth={1.7}
      aria-hidden="true"
    />
  );
}
