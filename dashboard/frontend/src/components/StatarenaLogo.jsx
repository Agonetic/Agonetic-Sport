import logoDark from "../../public/branding/agonetic/logo-dark.svg";
import logoLight from "../../public/branding/agonetic/logo-light.svg";
import symbolDark from "../../public/branding/agonetic/symbol-dark.svg";
import symbolLight from "../../public/branding/agonetic/symbol-light.svg";

// The site theme can differ from the system setting. theme.css selects the matching master.
export default function AgoneticLogo({
  layout = "horizontal",
  alt = "Agonetic",
  className = "",
  ...props
}) {
  const symbol = layout === "symbol";
  return (
    <span className={`statarena-logo ${className}`}>
      <img
        className="logo-dark"
        src={symbol ? symbolDark.src : logoDark.src}
        alt={alt}
        {...props}
      />
      <img
        className="logo-light"
        src={symbol ? symbolLight.src : logoLight.src}
        alt={alt}
        {...props}
      />
    </span>
  );
}
