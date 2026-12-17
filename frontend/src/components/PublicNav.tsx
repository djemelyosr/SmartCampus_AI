import { Link, useNavigate } from "react-router-dom";
import ContactLink from "./ContactLink";
import brandIcon from "../assets/brand-icon.svg";
import { useAuth } from "../lib/auth";
import { useI18n } from "../lib/i18n";
import LangSwitcher from "./LangSwitcher";

export default function PublicNav() {
  const { user, logout } = useAuth();
  const { t } = useI18n();
  const navigate = useNavigate();
  return (
    <header className="nav">
      <Link to="/" className="brand">
        <div className="brand-symbol"><img src={brandIcon} alt="" /></div>
        <div>
          <div className="brand-name">SmartCampus</div>
          <div className="brand-sub">IIT &amp; ISB</div>
        </div>
      </Link>
      <nav className="nav-links">
        <Link to="/formations">{t("Découvrir les formations")}</Link>
        <ContactLink className="dim" style={{ background: "none", border: 0, padding: 0, font: "inherit", color: "inherit" }}>{t("Besoin d’aide ?")}</ContactLink>
        {user ? (
          <button className="pill" onClick={() => { logout(); navigate("/"); }}>{user.full_name || user.email} · {t("Déconnexion")}</button>
        ) : (
          <Link className="pill" to="/connexion">{t("Se connecter")}</Link>
        )}
        <LangSwitcher />
      </nav>
    </header>
  );
}
