import { Link } from "react-router-dom";
import ContactLink from "../components/ContactLink";
import { useI18n } from "../lib/i18n";
import heroArt from "../assets/hero-guide.svg";
import "../styles/home.css";

const STEPS = [
  ["01", "Échanger", "Chatbot libre, texte ou audio."],
  ["02", "S’orienter", "Comparer les pistes et les formations."],
  ["03", "Se préinscrire", "Créer un compte et transmettre le dossier."],
  ["04", "Passer le QCM", "Préparer l’entretien avec un bilan ciblé."],
  ["05", "Rencontrer et suivre", "Réserver, échanger et suivre la décision."],
];

export default function Home() {
  const { t } = useI18n();
  return (
    <div className="container home">
      <section className="home-hero">
        <div className="home-hero-text">
          <p className="home-eyebrow">{t("ORIENTATION IIT & ISB · ACCÈS LIBRE")}</p>
          <h1 className="home-title">{t("Votre avenir commence")}<br />{t("par une conversation.")}</h1>
          <p className="home-lead">
            {t("Un doute entre Licence, Prépa, Ingénierie ou les formations ISB ? Échangez avec SmartCampus et explorez des pistes adaptées à votre projet.")}
          </p>
          <div className="home-ctas">
            <Link className="home-btn pri" to="/formations">{t("Découvrir les formations")}</Link>
            <Link className="home-btn" to="/connexion">{t("J’ai déjà un compte")}</Link>
          </div>
          <p className="home-note">
            {t("Aucune inscription pour discuter ou comparer les formations.")}<br />
            {t("Français, dialecte tunisien ou Arabizi · Texte et audio.")}
          </p>
        </div>

        <div className="home-hero-art">
          <img src={heroArt} alt="" />
          <aside className="home-guide">
            <h2>{t("Un guide à vos côtés")}</h2>
            <p className="home-langs">{t("FRANÇAIS · TOUNSI · ARABIZI")}</p>
            <p className="home-guide-q"><b>{t("Une question sur votre orientation ?")}</b>
              {t("Cliquez sur l’icône de conversation en bas à droite. Le guide s’ouvre ici, sans quitter l’accueil.")}</p>
            <p className="home-guide-foot">{t("Accès libre, sans compte · Échangez par texte ou audio à votre rythme.")}</p>
          </aside>
        </div>
      </section>

      <section className="home-journey">
        <h2>{t("Un parcours simple, dans le bon ordre")}</h2>
        <ol className="home-steps">
          {STEPS.map(([n, tt, d]) => (
            <li key={n}>
              <span className="home-step-num" aria-hidden="true">{Number(n)}</span>
              <b>{t(tt)}</b>
              <span>{t(d)}</span>
            </li>
          ))}
        </ol>
      </section>

      <section className="home-split">
        <div className="home-panel gold">
          <h2>{t("Un compte seulement pour aller plus loin")}</h2>
          <p>{t("Sauvegardez vos échanges, retrouvez vos choix et suivez votre candidature. La création du compte ne vaut pas préinscription.")}</p>
          <div><Link className="home-btn pri" to="/inscription">{t("Créer mon compte candidat")}</Link></div>
        </div>
        <div className="home-panel blue">
          <h2>{t("L’IA vous guide. Vous gardez le choix.")}</h2>
          <p>{t("Un conseiller peut prendre le relais. L’orientation et le QCM sont des aides : seule l’équipe habilitée de l’établissement décide de l’admission.")}</p>
          <div><ContactLink className="home-btn">{t("Contacter les admissions")}</ContactLink></div>
        </div>
      </section>

      <p className="home-foot">
        {t("Informations publiées par les responsables IIT / ISB · Frais et conditions officiels affichés avec leur période de validité. Accès équipe réservé aux comptes habilités.")}
      </p>
    </div>
  );
}
