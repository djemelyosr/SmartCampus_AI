"""Construit app/data/catalogue_officiel.json à partir des exports des sites iit.tn et isb.tn.

Usage (depuis backend/) :
    python scripts/build_catalogue_officiel.py chemin/iit_data.json chemin/isb_data.json

Les listes de matières sont découpées directement dans le texte des pages (entre deux lignes repères), pour ne rien
retaper à la main. Ce qui n'est pas publié sur les sites (crédits, coefficients, volumes horaires, frais ISB) reste vide.
Relancer le script après une mise à jour des exports, puis redémarrer le backend : le seed est idempotent.
"""

import json
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "app" / "data" / "catalogue_officiel.json"

YEAR = "2026-2027"
IIT_NOTE = (
    "Montant indicatif publié sur iit.tn pour la 1re année ; majoration annuelle de 5 % à partir de la 2e année. "
    "Le site affiche « {monthly} {cur}/9 mois » : enregistré ici comme 9 mensualités de {monthly} {cur}."
)


def load(path: str) -> dict[int, dict]:
    return {p["id"]: p for p in json.load(open(path, encoding="utf-8"))["contenu"]}


def lines(text: str) -> list[str]:
    return [ln.strip() for ln in text.split("\n")]


def seg(text: str, first: str, last: str, after: str | None = None) -> list[str]:
    """Lines from the line `first` to the line `last` (inclusive), searching after the line `after` when given."""
    ls = lines(text)
    start = ls.index(after) + 1 if after else 0
    i = ls.index(first, start)
    j = ls.index(last, i)
    return [ln for ln in ls[i : j + 1] if ln]


def semesters(items: list[str], starts: list[str], first_semester: int = 1) -> list[list]:
    """Split a flat subject list into semesters: `starts` are the first subjects of the 2nd, 3rd... semester."""
    out, sem = [], first_semester
    for name in items:
        if name in starts:
            sem += 1
        out.append([name, sem])
    return out


def flat(items: list[str]) -> list[list]:
    return [[name, None] for name in items]


def themed(items: list[str], themes: list[str]) -> list[list]:
    """Module lists grouped under theme headers: keep the modules, the theme goes in the description."""
    out, theme = [], ""
    for name in items:
        if name in themes:
            theme = name
        else:
            out.append([name, None, theme])
    return out


def cond(kind, title, description, required=True, threshold=None, specialty=None):
    return dict(kind=kind, title=title, description=description, required=required, threshold=threshold, specialty=specialty)


def iit_fees(monthly_tnd: int, monthly_eur: int) -> list[dict]:
    return [
        dict(label="Frais de scolarité (étudiants tunisiens)", amount=monthly_tnd * 9, currency="TND", period="annual",
             description=IIT_NOTE.format(monthly=monthly_tnd, cur="DT")),
        dict(label="Frais de scolarité (étudiants internationaux)", amount=monthly_eur * 9, currency="EUR", period="annual",
             description=IIT_NOTE.format(monthly=monthly_eur, cur="€") + " Taux de change du 01/10 de l'année en cours."),
        dict(label="Droit d'inscription (étudiants tunisiens)", amount=800, currency="TND", period="one_time",
             description="Exigé en supplément des frais de scolarité (iit.tn)."),
        dict(label="Droit d'inscription (étudiants internationaux)", amount=800, currency="EUR", period="one_time",
             description="Exigé en supplément des frais de scolarité (iit.tn)."),
    ]


IIT_PAYMENTS = [
    dict(method="bank_transfer", title="Paiement intégral à l'inscription (réduction de 5 %)", installments=1, down_payment_percent=100.0,
         description="Réduction de 5 % accordée aux étudiants qui paient la totalité des frais de scolarité dès l'inscription. "
                     "Virement bancaire au compte de l'IIT (Banque Zitouna, agence Majida Boulila, Sfax)."),
    dict(method="bank_transfer", title="Paiement en 9 mensualités", installments=9, down_payment_percent=None,
         description="Frais de scolarité affichés sur 9 mois, réglés par virement bancaire au compte de l'IIT (Banque Zitouna). "
                     "Toute inscription est ferme et définitive : aucun remboursement en cas d'abandon, la totalité de l'année reste due."),
]

IIT_ENGINEERING_ADMISSION = (
    "Admission par concours sur dossier (préinscription en ligne), suivie d'un entretien de validation et d'un test d'admission. "
    "Une commission d'au moins trois enseignants permanents effectue le tri ; les candidats sont déclarés acceptés, refusés ou "
    "placés sur liste d'attente."
)
IIT_INTERVIEW_DOCS = (
    "Pour l'entretien : copies certifiées conformes des diplômes (bac, diplômes obtenus), des relevés de notes de chaque année "
    "d'études et des attestations de réussite."
)


def iit_engineering(name, text, monthly_tnd, licences, description, contact, specialties=(), prepa="Diplôme du cycle préparatoire"):
    conditions = [
        cond("diploma", "Cycle préparatoire ou licence", f"{prepa}, ou licence dans l'une des spécialités suivantes : {licences}."),
        cond("exam", "Concours sur dossier, entretien et test d'admission", IIT_ENGINEERING_ADMISSION),
        cond("document", "Dossier pour l'entretien", IIT_INTERVIEW_DOCS),
    ]
    return dict(
        institution="IIT", level="ingenierie", name=name, duration=3, source=text["url"],
        description=f"{description} Contact : {contact}.",
        admission="Cycle préparatoire ou licence compatible ; concours sur dossier, entretien de validation et test d'admission.",
        specialties=list(specialties), curricula=[], conditions=conditions,
        fees=iit_fees(monthly_tnd, 234), payments=IIT_PAYMENTS,
    )


def build(iit: dict[int, dict], isb: dict[int, dict]) -> list[dict]:
    cat: list[dict] = []
    T = lambda pages, pid: pages[pid]["texte"]  # noqa: E731

    # ------------------------------------------------------------------ IIT
    prepa = T(iit, 3633)
    mp1 = [ln.split(":", 1)[1].strip() for ln in seg(prepa, "♦GM 2 : Physique 2", "♦GM 9: Francais", after="MP1")]
    cat.append(dict(
        institution="IIT", level="prepa", name="Cycle Préparatoire", duration=2, source=iit[3633]["url"],
        description="Cycle préparatoire aux grandes écoles d'ingénieurs : formation scientifique solide et encadrement rigoureux. "
                    "Contact : ameni.trigui@iit.ens.tn.",
        admission="Baccalauréat scientifique : mathématiques, sciences expérimentales, informatique ou technique.",
        outcomes=["Accès au cycle ingénieur"],
        specialties=[],
        curricula=[
            dict(name="MP1 – 1re année", specialty=None, description="Matières publiées sur iit.tn pour la 1re année (MP1).", subjects=flat(mp1)),
            dict(name="MP2 – 2e année", specialty=None, description="Matières publiées sur iit.tn pour la 2e année (MP2).", subjects=flat(mp1)),
        ],
        conditions=[cond("diploma", "Baccalauréat scientifique", "Baccalauréat mathématiques, sciences expérimentales, informatique ou technique.")],
        fees=iit_fees(556, 234), payments=IIT_PAYMENTS,
    ))

    info_pages = [
        (5472, "Big Data et Analyse de données", "Algorithmique & Programmation", "Architectures modernes de l’IA"),
        (5464, "Génie Logiciel & Systèmes Intelligents", "Programmation Orientée Objet", "Développement d’applications intelligentes"),
        (5450, "Systèmes Embarqués & Internet des Objets (IoT)", "Électronique numérique", "Architectures modernes de l’IA"),
        (5429, "Réseaux et Cybersécurité", "Réseaux informatiques", "Architectures modernes de l’IA"),
    ]
    specs, curricula, outcomes = [], [], []
    for pid, spec, first, last in info_pages:
        t = T(iit, pid)
        objective = seg(t, "Objectif de la formation", "Plans d'études")[1:-1]
        jobs = seg(t, "Débouchés professionnels", "Pour informations:")[1:-1]
        specs.append(dict(name=spec, description=" ".join(objective)))
        curricula.append(dict(name=f"Parcours {spec}", specialty=spec, description="Principaux modules publiés sur iit.tn.",
                              subjects=flat(seg(t, first, last, after="Principaux modules :"))))
        outcomes += [j for j in jobs if j not in outcomes]
    cat.append(dict(
        institution="IIT", level="licence", name="Licence en Informatique", duration=3, source="https://iit.tn/licences/",
        description="Licence intégrant l'intelligence artificielle et l'apprentissage par projets, en quatre parcours de spécialisation "
                    "dispensés en français ou en anglais ; passerelle vers le cycle ingénieur de l'IIT (accrédité EURO-INF Master). "
                    "Contact : Omar.Khrouf@iit.ens.tn.",
        admission="Baccalauréat scientifique : mathématiques, sciences expérimentales, économie & gestion, informatique ou technique.",
        outcomes=outcomes, specialties=specs, curricula=curricula,
        conditions=[
            cond("diploma", "Baccalauréat", "Baccalauréat mathématiques, sciences expérimentales, économie & gestion, informatique ou technique."),
            cond("language", "Langue d'enseignement", "Parcours dispensés en français ou en anglais.", required=False),
        ],
        fees=iit_fees(667, 189), payments=IIT_PAYMENTS,
    ))

    for pid, name, first, last, themes, contact in [
        (5489, "Licence en Mécatronique & Systèmes Intelligents", "Fondamentaux scientifiques", "Projet de Fin d’Études (PFE)",
         ["Fondamentaux scientifiques", "Informatique & Intelligence Artificielle", "Mécatronique & Robotique",
          "Automatisation & Systèmes embarqués", "Industrie 4.0", "Professionnalisation"], "amira.bouaziz@iit.ens.tn"),
        (5483, "Licence en Systèmes Électriques Intelligents & Énergies Renouvelables", "Sciences fondamentales", "Projet de fin d’études (PFE)",
         ["Sciences fondamentales", "Énergie et réseaux électriques", "Énergies renouvelables", "Automatisation et numérique",
          "Professionnalisation"], "amira.bouaziz@iit.ens.tn"),
    ]:
        t = T(iit, pid)
        objective = seg(t, "Objectif de la formation", "Plans d'études")[1:-1]
        jobs = seg(t, "Débouchés professionnels", "Les principaux secteurs d’activité sont : l’automobile, l’aéronautique, l’industrie manufacturière, les Smart Factories, l’énergie, les équipements industriels, les entreprises de robotique, les bureaux d’études et les sociétés de conseil."
                   if pid == 5489 else "Les secteurs d’activité comprennent notamment :")[1:-1]
        jobs = [j for j in jobs if not j.endswith(":")]
        cat.append(dict(
            institution="IIT", level="licence", name=name, duration=3, source=iit[pid]["url"],
            description=" ".join(objective) + f" Enseignement en français et en anglais. Contact : {contact}.",
            admission="Baccalauréat scientifique : mathématiques, sciences expérimentales, informatique ou technique.",
            outcomes=jobs, specialties=[],
            curricula=[dict(name="Plan d'études – principaux modules", specialty=None, description="Principaux modules publiés sur iit.tn, par thème.",
                            subjects=themed(seg(t, first, last, after="Principaux modules :"), themes))],
            conditions=[cond("diploma", "Baccalauréat", "Baccalauréat mathématiques, sciences, informatique ou technique.")],
            fees=iit_fees(567, 167), payments=IIT_PAYMENTS,
        ))

    def after_line(text, marker):
        ls = [ln for ln in lines(text) if ln]
        return ls[ls.index(marker) + 1]

    gi = T(iit, 4000)
    gi_specs = [
        ("GLID – Génie Logiciel et Informatique Décisionnelle", "Conception et développement de logiciels, architecture logicielle, gestion des données, informatique décisionnelle et systèmes d'aide à la décision."),
        ("ARSI – Administration Réseau et Sécurité Informatique", "Réseaux informatiques, administration des systèmes, infrastructures Cloud, cybersécurité et protection des systèmes d'information."),
        ("SDIA – Science des Données et Intelligence Artificielle", "Analyse des données, apprentissage automatique (Machine Learning), apprentissage profond (Deep Learning) et développement de solutions intelligentes."),
    ]
    licences_gi = after_line(gi, "– Avoir une licence dans les spécialités :")
    p = iit_engineering("Génie Informatique", iit[4000], 778, licences_gi,
                        "Diplôme d'ingénieur habilité depuis 2012, accrédité depuis 2020 par l'ASIIN (label Euro-Inf, niveau Master). "
                        "Formation dispensée en français et en anglais.", "dep.tic@iit.ens.tn",
                        specialties=[dict(name=n, description=d) for n, d in gi_specs], prepa="Diplôme du cycle préparatoire")
    p["outcomes"] = ["Développeur logiciel", "Architecte logiciel", "Ingénieur DevOps", "Administrateur systèmes et réseaux",
                     "Ingénieur en cybersécurité", "Ingénieur Cloud", "Scientifique des données", "Ingénieur en apprentissage automatique",
                     "Ingénieur MLOps"]
    cat.append(p)

    gc = T(iit, 3913)
    p = iit_engineering("Génie Civil", iit[3913], 556, after_line(gc, "– Avoir une licence dans les spécialités :"),
                        "Conception, construction, gestion, entretien et réparation des ouvrages de bâtiments et travaux publics (BTP). "
                        "Langue de formation : français. Taux d'embauche annoncé : 100 %.", "dept.genie-civil@iit.ens.tn",
                        prepa="Diplôme du cycle préparatoire (MP/PC/PT)")
    p["outcomes"] = ["Gestion de la construction et de projets", "Génie des structures", "Génie de l'environnement", "Urbanisme et infrastructures",
                     "Génie des transports", "Hydraulique et ressources en eau", "Génie géotechnique", "Bureaux d'études et de conseil"]
    cat.append(p)

    gm = T(iit, 3844)
    gm_lic = after_line(gm, "– Avoir une licence dans les spécialités :").split(":", 1)[1].strip()
    p = iit_engineering("Génie Mécanique", iit[3844], 611, gm_lic,
                        "Étude des systèmes mécaniques (mouvement, déformation, équilibre, métallurgie) pour concevoir, dimensionner, "
                        "modéliser, optimiser et entretenir produits et systèmes mécaniques.", "Dep.mecanique@iit.ens.tn",
                        prepa="Diplôme du cycle préparatoire (MP/PC/PT)")
    p["outcomes"] = ["Ingénieur en maintenance", "Ingénieur de production", "Ingénieur bureau d'études ou contrôle", "Ingénieur des matériaux",
                     "Ingénieur en mécatronique", "Ingénieur R&D", "Ingénieur en construction métallique", "Ingénieur énergie"]
    cat.append(p)

    gp = T(iit, 3813)
    gp_lic = gp.split("Avoir une licence dans les spécialités :", 1)[1].strip().split("\n")[0]
    p = iit_engineering("Génie des Procédés", iit[3813], 611, gp_lic,
                        "Transformation industrielle des matières premières en produits par des opérations unitaires, gestion de l'énergie "
                        "et limitation des risques environnementaux et de sécurité.", "dep.procedes@iit.ens.tn",
                        prepa="Diplôme du cycle préparatoire (MP/PC/PT)")
    p["outcomes"] = ["Chimie et pharmaceutique", "Industrie électrique", "Industrie alimentaire", "Plastiques", "Industrie pétrolière",
                     "Eau et assainissement", "Énergie", "Textiles", "Valorisation des déchets"]
    cat.append(p)

    p = iit_engineering("Génie Industriel", iit[3926], 611, "compatible avec le génie industriel (pré-requis affichés : Prépa | Licence | Mastère)",
                        "Optimisation des processus et des systèmes industriels : production, chaîne d'approvisionnement, qualité, gestion de projet. "
                        "Programme labellisé EUR-ACE®.", "Dep.industriel@iit.ens.tn")
    p["outcomes"] = ["Ingénieur méthodes et procédés", "Ingénieur qualité", "Ingénieur production", "Ingénieur logistique",
                     "Responsable supply chain", "Consultant en organisation industrielle", "Ingénieur optimisation énergétique"]
    cat.append(p)

    cat.append(dict(
        institution="IIT", level="other", name="Architecture", duration=6, source=iit[4196]["url"],
        description="Formation de l'International School of Architecture (ISA), département de l'IIT, agréée par le ministère : six années "
                    "en deux cycles (2 + 4 ans) menant au Diplôme National d'Architecte. Contact : hager.bejaoui@iit.ens.tn.",
        admission="Baccalauréat obligatoire ; préinscription, entretien avec un responsable du département, puis dépôt du dossier.",
        outcomes=[], specialties=[], curricula=[],
        conditions=[
            cond("diploma", "Baccalauréat", "Être titulaire du baccalauréat (obligatoire pour la 1re année)."),
            cond("exam", "Entretien", "Entretien avec un responsable du département après la préinscription."),
            cond("document", "Dossier de candidature", "Copie de la CIN ou du passeport, copie du diplôme et du relevé de notes du baccalauréat, "
                                                     "3 enveloppes, 3 photos et le règlement intérieur signé (à demander au service scolarité)."),
        ],
        fees=iit_fees(776, 278) , payments=IIT_PAYMENTS,
    ))
    cat[-1]["fees"][0]["description"] += " Tarifs stables de la 4e à la 6e année (exception à la majoration de 5 %)."

    m = T(iit, 3830)
    cat.append(dict(
        institution="IIT", level="other", name="Mastère Industrie 4.0", duration=None, source=iit[3830]["url"],
        description="Former des experts en informatique et nouvelles technologies pour l'usine du futur : IoT, systèmes cyber-physiques, "
                    "réalité virtuelle et augmentée, cloud, Big Data. Programme construit avec des industriels partenaires, FabLab équipé. "
                    "Contact : wafa.benmesmia@iit.ens.tn.",
        admission="Licence.",
        outcomes=seg(m, "Responsable de la transformation digitale", "Développeur de logiciel de simulation optique et réalité virtuelle"),
        specialties=[], curricula=[],
        conditions=[cond("diploma", "Licence", "Être titulaire d'une licence.")],
        fees=iit_fees(556, 234), payments=IIT_PAYMENTS,
    ))

    # ------------------------------------------------------------------ ISB
    def isb_bac_conditions(deadline="15 septembre", extra=None):
        out = [cond("diploma", "Baccalauréat", extra or "Être titulaire du baccalauréat."),
               cond("other", "Date limite d'inscription", f"Inscriptions jusqu'au {deadline} (rentrée en septembre).", required=False)]
        return out

    def isb_master_conditions(diploma, deadline, docs=True):
        out = [cond("diploma", "Diplôme d'accès", diploma),
               cond("exam", "Étude du dossier et entretien de sélection", "La commission examine le dossier puis convoque le candidat à un entretien de sélection.")]
        if docs:
            out.append(cond("document", "Dossier de candidature", "Curriculum vitae détaillé, relevés de notes, diplômes obtenus, expériences, références et stages."))
        out.append(cond("other", "Date limite d'inscription", f"Inscriptions jusqu'au {deadline} (rentrée en octobre).", required=False))
        return out

    t = T(isb, 8776)
    cat.append(dict(
        institution="ISB", level="licence", name="Licence in Business Administration", duration=3, source=isb[8776]["url"],
        description="Licence en administration des affaires entièrement enseignée en anglais (180 crédits) : comptabilité, finance, marketing, "
                    "systèmes d'information, ingénierie des affaires, gestion des risques, entrepreneuriat et e-business. Unité accréditée IACBE.",
        admission="Baccalauréat avec de bons résultats en anglais et en mathématiques ; approbation de la commission d'admission.",
        outcomes=seg(t, "Chef d’entreprise (niveau local ou international)", "Opérateur indépendant d’entreprise"), specialties=[],
        curricula=[dict(name="Plan d'études (3 ans, 6 semestres)", specialty=None,
                        description="51 cours, 180 crédits. Diplôme : GPA minimum de 2/4 par an. Répartition par semestre non détaillée dans l'export du site.",
                        subjects=flat(seg(t, "Principles of Management I", "Business Strategy Games")))],
        conditions=isb_bac_conditions(extra="Baccalauréat avec de bons résultats en anglais et en mathématiques (cours entièrement en anglais).")
        + [cond("language", "Anglais", "Bon niveau d'anglais : tous les cours sont enseignés en anglais.")],
        fees=[], payments=[],
    ))

    t = T(isb, 9004)
    cat.append(dict(
        institution="ISB", level="licence", name="Licence en Business Intelligence", duration=3, source=isb[9004]["url"],
        description="Licence bilingue (180 crédits) associant data, intelligence artificielle et gestion ; préparation aux certifications "
                    "PCEP Python, NVIDIA Generative AI et Microsoft PL-300 (Power BI).",
        admission="Baccalauréat avec un bon niveau en mathématiques et en anglais ; approbation de la commission d'admission.",
        outcomes=["Business Intelligence Analyst", "Data Analyst", "BI Consultant", "AI & BI Specialist", "Développeur", "Administrateur de base de données"],
        specialties=[],
        curricula=[dict(name="Plan d'études (3 ans, 6 semestres)", specialty=None,
                        description="Répartition par semestre non détaillée dans l'export du site.",
                        subjects=flat(seg(t, "Algorithmes et Structures de Données 1", "Séminaires de Méthodologie")))],
        conditions=isb_bac_conditions(extra="Baccalauréat avec de bons résultats en mathématiques et en anglais."),
        fees=[], payments=[],
    ))

    t = T(isb, 9264)
    y1 = seg(t, "Principes de Gestion 1", "Apprendre à apprendre")
    y2 = seg(t, "Fondamentaux du Management", "Économie des Affaires")
    y2c = seg(t, "Comptabilité intermédiaire 1", "Droit des instruments de paiement et de crédit")
    y3 = {
        "Comptabilité": seg(t, "Comptabilité avancée", "Comptabilité de groupe"),
        "Finance": seg(t, "Gestion Financière Internationale", "Business Game"),
        "Management": seg(t, "Théorie des Organisations", "Jeux Interactifs pour Management d’Entreprises"),
        "Gestion des Ressources Humaines": seg(t, "Théorie des Organisations", "Stratégie Jeux d’Entreprises", after="3ème année en Gestion des Ressources Humaines"),
        "Marketing": seg(t, "Fondamentaux de la GRH", "Thèmes Spéciaux en Marketing", after="3ème année en Marketing"),
        "Supply Chain Management": seg(t, "Supply Chain Management", "Business Game", after="3ème année en Supply Chain Management"),
    }
    lng_specs = {
        "Comptabilité": "Parcours comptabilité dès la 2e année.",
        "Finance": "Spécialisation en 3e année après un tronc commun de deux ans.",
        "Management": "Spécialisation en 3e année après un tronc commun de deux ans.",
        "Gestion des Ressources Humaines": "Spécialisation en 3e année après un tronc commun de deux ans.",
        "Marketing": "Spécialisation en 3e année après un tronc commun de deux ans.",
        "Supply Chain Management": "Spécialisation en 3e année après un tronc commun de deux ans.",
    }
    curr = [
        dict(name="1re année – tronc commun", specialty=None, description="Semestres 1 et 2, communs à tous les parcours.",
             subjects=semesters(y1, ["Principe de Gestion 2"])),
        dict(name="2e année – tronc commun", specialty=None, description="Semestres 3 et 4 (parcours Finance, Management, GRH, Marketing, Supply Chain).",
             subjects=semesters(y2, ["Fiscalité"], first_semester=3)),
        dict(name="2e année – Comptabilité", specialty="Comptabilité", description="Semestres 3 et 4 du parcours Comptabilité.",
             subjects=semesters(y2c, ["Comptabilité intermédiaire 2"], first_semester=3)),
    ] + [dict(name=f"3e année – {s}", specialty=s, description="Semestres 5 et 6 ; répartition par semestre non détaillée dans l'export du site.",
              subjects=flat(items)) for s, items in y3.items()]
    cat.append(dict(
        institution="ISB", level="licence", name="Licence Nationale en Gestion", duration=3, source=isb[9264]["url"],
        description="Licence enseignée en français (180 crédits) : 1re année commune, puis parcours Comptabilité dès la 2e année ou "
                    "tronc commun en 2e année et spécialisation en 3e année. Compétences numériques : analyse de données, Power BI, Excel avancé, IA.",
        admission="Baccalauréat.",
        outcomes=["Assistant(e) comptable", "Contrôleur(se) de gestion junior", "Analyste financier(ère) junior", "Chargé(e) de clientèle bancaire",
                  "Chargé(e) de projet", "Assistant(e) marketing", "Community Manager", "Assistant(e) RH", "Chargé(e) de recrutement"],
        specialties=[dict(name=n, description=d) for n, d in lng_specs.items()], curricula=curr,
        conditions=isb_bac_conditions(), fees=[], payments=[],
    ))

    t = T(isb, 10125)
    be = seg(t, "Principes d’économie", "Veille commerciale et technologique")
    cat.append(dict(
        institution="ISB", level="licence", name="Licence en Sciences Économiques : Business Economics", duration=3, source=isb[10125]["url"],
        description="Licence en français (180 crédits) associant analyse économique, stratégie d'entreprise et ouverture internationale : "
                    "mondialisation, innovation, transitions écologiques et numériques, statistique et économétrie.",
        admission="Baccalauréat économie & gestion, mathématiques ou sciences expérimentales.",
        outcomes=["Chargé d'études économiques", "Analyste en intelligence économique", "Responsable développement", "Responsable RSE",
                  "Business Analyst", "Consultant en stratégie & organisation", "Développeur commercial"],
        specialties=[],
        curricula=[dict(name="Plan d'études (6 semestres)", specialty=None, description="Plan d'études publié sur isb.tn.",
                        subjects=semesters(be, ["Microéconomie 1", "Microéconomie 2", "Economie internationale", "Initiation à l’économétrie", "Enquête et sondage"]))],
        conditions=isb_bac_conditions(extra="Baccalauréat économie & gestion, mathématiques ou sciences expérimentales."),
        fees=[], payments=[],
    ))

    da, dp = T(isb, 10108), T(isb, 10074)
    law_common_starts = ["Droit constitutionnel : systèmes politiques", "Finances publiques", "Contentieux administratif", "Droit commercial"]
    da_list = seg(da, "Droit constitutionnel : Théorie générale", "Fiscalité de l’entreprise")
    dp_list = seg(dp, "Droit constitutionnel : Théorie générale", "Droit du transport et assurances")

    def law_semesters(items, s6_first):
        """Semester columns of the law plans: S2..S4 start on fixed subjects, S5 on the 2nd 'Droit commercial'."""
        out, sem, commercial = [], 1, 0
        for s in items:
            if s == "Droit commercial":
                commercial += 1
            if s in ("Droit constitutionnel : systèmes politiques", "Finances publiques", "Contentieux administratif", s6_first) or (
                    s == "Droit commercial" and commercial == 2):
                sem += 1
            out.append([s, sem])
        return out

    cat.append(dict(
        institution="ISB", level="licence", name="Licence Nationale en Droit", duration=3, source="https://isb.tn/licences-program/",
        description="Licence en français (180 crédits), parcours Droit des affaires ou Droit privé : cas pratiques, ateliers animés par des "
                    "professionnels, stages ; anglais juridique et préparation possible au TOLES.",
        admission="Baccalauréat (sciences expérimentales, mathématiques, techniques, économie-gestion, lettres ou informatique).",
        outcomes=["Avocat, huissier ou notaire (selon conditions d'accès)", "Juriste d'entreprise", "Fiscaliste", "Conseiller juridique",
                  "Cadre juridique en banque ou assurance", "Magistrat (sur concours)", "Assistant juridique"],
        specialties=[
            dict(name="Droit des affaires", description="Droit commercial, fiscal, bancaire et droit des sociétés ; rédaction juridique et conseil aux entreprises."),
            dict(name="Droit privé", description="Droit civil, pénal et du travail ; procédures judiciaires et initiation au droit comparé."),
        ],
        curricula=[
            dict(name="Parcours Droit des affaires", specialty="Droit des affaires", description="Plan d'études publié sur isb.tn (6 semestres).",
                 subjects=law_semesters(da_list, "Droit des sociétés")),
            dict(name="Parcours Droit privé", specialty="Droit privé", description="Plan d'études publié sur isb.tn (6 semestres).",
                 subjects=law_semesters(dp_list, "Droit des suretés")),
        ],
        conditions=isb_bac_conditions(extra="Baccalauréat sciences expérimentales, mathématiques, techniques, économie-gestion, lettres ou informatique."),
        fees=[], payments=[],
    ))

    t = T(isb, 9217)
    mpc = seg(t, "Normes internationales d’information financière -1-", "Soutenance de mémoire de stage, PFE, Rapport de stage")
    cat.append(dict(
        institution="ISB", level="other", name="Mastère Professionnel en Comptabilité", duration=2, source=isb[9217]["url"],
        description="Mastère en français (120 crédits) : comptabilité approfondie et internationale, audit, fiscalité, finance et contrôle de gestion ; "
                    "prépare au CES de révision comptable et à l'examen national d'expertise comptable.",
        admission="Licence en comptabilité ; étude du dossier puis entretien de sélection.",
        outcomes=["Auditeur interne", "Contrôleur de gestion", "Conseiller fiscal", "Consultant en comptabilité, audit ou fiscalité"],
        specialties=[],
        curricula=[dict(name="Plan d'études (4 semestres)", specialty=None,
                        description="Le 4e semestre est approfondi par des études de cas (comptabilité, audit, commissariat aux comptes, SI, droit, fiscalité, finance).",
                        subjects=semesters(mpc, ["Normes internationales d’information financière -2-", "Consolidation des états financiers",
                                                 "Soutenance de mémoire de stage, PFE, Rapport de stage"]))],
        conditions=isb_master_conditions("Licence en comptabilité.", "16 septembre", docs=False),
        fees=[], payments=[],
    ))

    t = T(isb, 9107)
    cat.append(dict(
        institution="ISB", level="other", name="Master of Business Administration (MBA)", duration=2, source=isb[9107]["url"],
        description="MBA en anglais (120 crédits), programme exécutif interactif intégrant l'intelligence artificielle dans les grandes fonctions de "
                    "l'entreprise ; tutorat personnalisé et mentorat de projet.",
        admission="Licence ou maîtrise en gestion ou en ingénierie (ou équivalent) ; français et anglais ; entretien de sélection.",
        outcomes=["Directeur général", "Directeur administratif et financier", "Cadre supérieur bancaire", "Directeur des systèmes d'information",
                  "Contrôleur de gestion en chef", "Directeur des ressources humaines"],
        specialties=[],
        curricula=[dict(name="Plan d'études (4 semestres)", specialty=None, description="Répartition par semestre non détaillée dans l'export du site.",
                        subjects=flat(seg(t, "Business Foundations", "Internship")))],
        conditions=isb_master_conditions("Licence ou maîtrise en gestion ou en ingénierie, ou diplôme équivalent.", "1er octobre")
        + [cond("language", "Français et anglais", "Maîtrise du français et de l'anglais requise.")],
        fees=[], payments=[],
    ))

    for pid, name, lang in [(9188, "Mastère en Marketing Digital", "français"), (9207, "Master of Science in Digital Marketing", "anglais")]:
        t = T(isb, pid)
        cat.append(dict(
            institution="ISB", level="other", name=name, duration=2, source=isb[pid]["url"],
            description=f"Master en {lang} (120 crédits) orienté IA : création, data et marketing digital ; 70 % des enseignants sont des experts du digital.",
            admission="Licence ou maîtrise en gestion ou en ingénierie (ou équivalent) ; français et anglais ; entretien de sélection.",
            outcomes=["Responsable marketing relationnel / CRM", "Chef de projet e-commerce", "Brand manager", "Web traffic manager",
                      "SEO & SEA specialist", "Marketing automation specialist", "Social media manager"],
            specialties=[],
            curricula=[dict(name="Plan d'études (4 semestres)", specialty=None, description="Répartition par semestre non détaillée dans l'export du site.",
                            subjects=flat(seg(t, "Introduction au Marketing Digital", "Mémoire et soutenance de stage")))],
            conditions=isb_master_conditions("Licence ou maîtrise en gestion ou en ingénierie, ou diplôme équivalent.", "1er octobre")
            + [cond("language", "Français et anglais", "Maîtrise du français et de l'anglais requise.")],
            fees=[], payments=[],
        ))

    for pid, name, lang, first, last, deadline in [
        (2045, "Mastère Professionnel en Finance d'Entreprise et Ingénierie Financière", "français", "Économie contemporaine*",
         "M. Professionnel : Mémoire de Stage de fin d’études (ou projet professionnel tutoré, étude de cas et sa simulation ou plan d’affaires)", "16 septembre"),
        (9154, "Master of Science in Finance", "anglais", "Contemporary Economy", "End-of-study internship dissertation", "1er octobre"),
    ]:
        t = T(isb, pid)
        cat.append(dict(
            institution="ISB", level="other", name=name, duration=2, source=isb[pid]["url"],
            description=f"Master en {lang} (120 crédits), option finance digitale : finance d'entreprise et de marché, ingénierie financière, "
                        "modélisation (VBA, Python) et FinTech. Mobilité possible vers des écoles partenaires en France.",
            admission="Licence ou maîtrise en gestion, finance ou comptabilité (ou équivalent) ; étude du dossier et entretien de sélection.",
            outcomes=["Ingénieur financier", "Auditeur financier", "Risk manager", "Analyste financier ou crédit", "Gestionnaire de portefeuille",
                      "Inspecteur bancaire", "Chargé de fusions-acquisitions"],
            specialties=[],
            curricula=[dict(name="Plan d'études (4 semestres)", specialty=None, description="Répartition par semestre non détaillée dans l'export du site.",
                            subjects=flat([s.rstrip("*").strip() for s in seg(t, first, last)]))],
            conditions=isb_master_conditions("Licence ou maîtrise en gestion, finance ou comptabilité, ou diplôme jugé équivalent.", deadline, docs=False),
            fees=[], payments=[],
        ))

    t = T(isb, 10561)
    s1 = seg(t, "Droit commercial I : Les règles communes des sociétés", "Anglais des affaires I")
    s2 = seg(t, "Droit fiscal des sociétés", "Communication Interculturelle (C2I)")
    s3 = seg(t, "Incitations fiscales à l’investissement", "Projet tutoré")
    s4 = seg(t, "Stage professionnel", "Soutenance devant un jury composé d’universitaires et de professionnels")
    cat.append(dict(
        institution="ISB", level="other", name="Master Professionnel Co-construit en Droit des Affaires", duration=2, source=isb[10561]["url"],
        description="Mastère de l'International School of Law (section droit de l'ISB), co-construit avec avocats, juristes, experts-comptables et "
                    "magistrats. Enseignement en français, avec arabe et anglais juridiques ; certifications possibles (compliance, DPO, LegalTech...).",
        admission="Licence fondamentale ou appliquée (gestion, économie, droit privé ou public) ; critères pédagogiques et entretien de sélection.",
        outcomes=["Juriste d'entreprise", "Conseiller juridique", "Consultant en droit des affaires", "Juriste bancaire ou fiscaliste",
                  "Compliance officer", "Contract manager", "Délégué à la protection des données (DPO)"],
        specialties=[],
        curricula=[dict(name="Plan d'études (4 semestres)", specialty=None, description="Le 4e semestre est entièrement consacré à la professionnalisation.",
                        subjects=[[s, 1] for s in s1] + [[s, 2] for s in s2] + [[s, 3] for s in s3] + [[s, 4] for s in s4])],
        conditions=isb_master_conditions("Licence fondamentale ou appliquée, notamment en gestion, économie, droit privé ou droit public. "
                                         "Accès en 2e année possible après validation de la 1re année d'un mastère équivalent.", "1er octobre", docs=False),
        fees=[], payments=[],
    ))
    return cat


CODES = {
    "Cycle Préparatoire": "PREPA", "Licence en Informatique": "LINFO", "Licence en Mécatronique & Systèmes Intelligents": "LMSI",
    "Licence en Systèmes Électriques Intelligents & Énergies Renouvelables": "LSEIER", "Génie Informatique": "GINFO",
    "Génie Civil": "GCIV", "Génie Mécanique": "GMEC", "Génie des Procédés": "GPROC", "Génie Industriel": "GIND",
    "Architecture": "ARCHI", "Mastère Industrie 4.0": "MI40", "Licence in Business Administration": "LBA",
    "Licence en Business Intelligence": "LBI", "Licence Nationale en Gestion": "LNG",
    "Licence en Sciences Économiques : Business Economics": "LBE", "Licence Nationale en Droit": "LND",
    "Mastère Professionnel en Comptabilité": "MPC", "Master of Business Administration (MBA)": "MBA",
    "Mastère en Marketing Digital": "MMD", "Master of Science in Digital Marketing": "MSDM",
    "Mastère Professionnel en Finance d'Entreprise et Ingénierie Financière": "MFEIF", "Master of Science in Finance": "MSF",
    "Master Professionnel Co-construit en Droit des Affaires": "MPDA",
}


def program_code(p: dict) -> str:
    return f"{p['institution']}-{CODES[p['name']]}"


def add_codes(catalogue: list[dict]) -> None:
    """Stable subject codes <institution>-<initials>-<curriculum n°>-<subject n°> (the seed is idempotent on them)."""
    seen = set()
    for p in catalogue:
        code = program_code(p)
        assert code not in seen, code
        seen.add(code)
        p["code"] = code
        for ci, c in enumerate(p["curricula"], 1):
            c["subjects"] = [
                dict(code=f"{code}-{ci}-{si:02d}", name=s[0], semester=s[1], description=s[2] if len(s) > 2 else "")
                for si, s in enumerate(c["subjects"], 1)
            ]


def main() -> None:
    iit, isb = load(sys.argv[1]), load(sys.argv[2])
    catalogue = build(iit, isb)
    add_codes(catalogue)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "academic_year": YEAR,
        "source": "Exports des sites officiels iit.tn et isb.tn (contenu des pages, novembre-décembre 2026).",
        "programs": catalogue,
    }
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    n = lambda k: sum(len(p[k]) for p in catalogue)  # noqa: E731
    subj = sum(len(c["subjects"]) for p in catalogue for c in p["curricula"])
    print(f"{OUT}: {len(catalogue)} formations, {n('specialties')} spécialités, {n('curricula')} programmes, {subj} matières, "
          f"{n('conditions')} conditions, {n('fees')} tarifs, {n('payments')} modalités")


if __name__ == "__main__":
    main()
