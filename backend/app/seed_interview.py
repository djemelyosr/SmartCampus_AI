"""Starting interview bank (SA-78): common questions and criteria, plus examples for a few official formations.

Inserted once, only while the tables are empty, so the changes made by the team are never overwritten. A formation is
found by its official name; a missing formation is simply skipped.
"""

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.models import EvaluationCriterion, InterviewQuestion, Program

COMMON = None

# (formation, category, difficulty, points, question, reference answer)
QUESTIONS = [
    (COMMON, "communication", "facile", 5, "Présentez-vous en quelques phrases : votre parcours, vos points forts et un point à améliorer.",
     "Présentation claire et ordonnée ; un point fort illustré par un exemple concret ; un point à améliorer assumé, avec un moyen de progresser."),
    (COMMON, "motivation", "facile", 5, "Pourquoi avez-vous choisi cette formation ?",
     "Raisons personnelles et concrètes ; lien avec ses centres d'intérêt ; connaissance du contenu de la formation ; choix cohérent avec son parcours."),
    (COMMON, "projet", "moyen", 5, "Quel métier ou quel domaine visez-vous après la formation, et pourquoi ?",
     "Objectif réaliste, même provisoire ; lien entre le métier visé et la formation ; idée des étapes pour y arriver."),
    (COMMON, "mise_en_situation", "moyen", 5, "Racontez une difficulté rencontrée pendant vos études et la façon dont vous l'avez surmontée.",
     "Situation précise ; actions menées par le candidat lui-même ; résultat obtenu ; ce qu'il en a retenu."),
    ("Licence en Informatique", "connaissances", "facile", 5, "Qu'est-ce qu'un algorithme ? Donnez un exemple tiré de la vie courante.",
     "Suite finie d'étapes ordonnées qui résout un problème ; exemple concret (recette, itinéraire…) avec des étapes dans le bon ordre."),
    ("Licence en Informatique", "connaissances", "moyen", 5, "Quelle différence faites-vous entre une variable et une constante dans un programme ?",
     "Une variable peut changer de valeur pendant l'exécution, une constante garde la même valeur ; un exemple de chaque."),
    ("Licence en Informatique", "mise_en_situation", "difficile", 10, "Comment trouveriez-vous le plus grand nombre d'une liste de 1 000 nombres ? Expliquez votre démarche.",
     "Garder le premier élément comme maximum provisoire, parcourir la liste une seule fois et le remplacer quand un élément est plus grand ; une seule boucle suffit."),
    ("Cycle Préparatoire", "connaissances", "moyen", 5, "Quelles matières scientifiques préférez-vous, et comment travaillez-vous un exercice difficile ?",
     "Matières citées avec un exemple ; méthode de travail (relire le cours, chercher, demander de l'aide) ; capacité à persévérer."),
    ("Cycle Préparatoire", "motivation", "moyen", 5, "Le cycle préparatoire demande un rythme de travail soutenu. Comment comptez-vous vous organiser ?",
     "Conscience de la charge de travail ; organisation concrète (planning, révisions régulières) ; équilibre et gestion du stress."),
    ("Cycle Préparatoire", "connaissances", "difficile", 10, "Comment expliqueriez-vous à un camarade ce qu'est une dérivée ?",
     "Taux de variation instantané, pente de la tangente ; exemple simple comme la vitesse ; explication juste et accessible."),
    ("Licence en Mécatronique & Systèmes Intelligents", "connaissances", "moyen", 5,
     "Citez un objet du quotidien qui réunit mécanique, électronique et informatique, et expliquez son fonctionnement.",
     "Exemple pertinent (robot aspirateur, voiture, imprimante 3D…) ; rôle des capteurs, des actionneurs et du programme qui les relie."),
    ("Licence en Mécatronique & Systèmes Intelligents", "mise_en_situation", "difficile", 10,
     "Un robot ne s'arrête pas devant un obstacle. Quelles causes vérifieriez-vous, et dans quel ordre ?",
     "Démarche méthodique : capteur (branchement, propreté), programme (seuil, condition), alimentation, moteurs ; une cause testée à la fois."),
    ("Licence en Business Intelligence", "connaissances", "facile", 5, "À quoi servent les données pour une entreprise ?",
     "Mieux décider ; suivre les ventes, les clients et les coûts ; un exemple concret comme un tableau de bord."),
    ("Licence en Business Intelligence", "mise_en_situation", "moyen", 5,
     "Les ventes d'un magasin baissent depuis trois mois. Quelles données regarderiez-vous en premier ?",
     "Ventes par produit, par période et par client ; prix et concurrence ; comparaison avec l'année précédente ; démarche structurée."),
    ("Licence Nationale en Gestion", "connaissances", "facile", 5, "Quelle différence faites-vous entre le chiffre d'affaires et le bénéfice ?",
     "Le chiffre d'affaires est le total des ventes, le bénéfice ce qui reste une fois les charges payées ; un exemple chiffré."),
]

LEVELS = {
    "Motivation": ["Motivation absente ou très vague", "Motivation générale, peu argumentée",
                   "Motivation claire, avec des raisons personnelles", "Motivation forte, précise et cohérente avec le parcours"],
    "Connaissances": ["Notions de base non maîtrisées", "Notions partielles, avec des erreurs importantes",
                      "Notions de base correctes", "Notions solides, expliquées avec des exemples"],
    "Logique & algorithmique": ["Ne parvient pas à décrire les étapes", "Étapes partielles ou dans le désordre",
                                "Démarche correcte, avec de l'aide", "Démarche claire, juste et autonome"],
    "Communication": ["Réponses confuses ou très courtes", "Réponses compréhensibles mais peu structurées",
                      "Réponses claires et structurées", "Réponses claires, précises et bien argumentées"],
    "Projet professionnel": ["Aucun projet exprimé", "Projet flou ou sans lien avec la formation",
                             "Projet réaliste, en lien avec la formation", "Projet précis, réaliste, avec les étapes pour y arriver"],
}

DESCRIPTIONS = {
    "Motivation": "Raisons du choix de la formation : sincérité, précision et cohérence avec le parcours.",
    "Connaissances": "Maîtrise des notions de base utiles pour suivre la formation.",
    "Logique & algorithmique": "Capacité à découper un problème en étapes et à raisonner sur un algorithme simple.",
    "Communication": "Clarté, structure et écoute pendant l'échange.",
    "Projet professionnel": "Réalisme et cohérence du projet après la formation.",
}

# (formation, criterion, weight %) — each set adds up to 100 %
CRITERIA = [
    (COMMON, "Motivation", 25), (COMMON, "Connaissances", 30), (COMMON, "Communication", 20), (COMMON, "Projet professionnel", 25),
    ("Licence en Informatique", "Motivation", 20), ("Licence en Informatique", "Logique & algorithmique", 35),
    ("Licence en Informatique", "Communication", 15), ("Licence en Informatique", "Projet professionnel", 30),
]


def seed_interview_bank(db: Session) -> dict[str, int]:
    """Insert the starting bank while the tables are empty (idempotent). Returns how many rows were added."""
    added = {"questions": 0, "criteria": 0}
    ids = {name: pid for pid, name in db.execute(select(Program.id, Program.name)).all()}

    def program_id(name):
        return None if name is COMMON else ids.get(name, -1)  # -1 = formation not in this catalogue: skipped

    if not db.scalar(select(func.count()).select_from(InterviewQuestion)):
        for name, category, difficulty, points, text, ref in QUESTIONS:
            pid = program_id(name)
            if pid != -1:
                db.add(InterviewQuestion(program_id=pid, category=category, difficulty=difficulty, max_points=points,
                                         text=text, reference_answer=ref))
                added["questions"] += 1
    if not db.scalar(select(func.count()).select_from(EvaluationCriterion)):
        for name, criterion, weight in CRITERIA:
            pid = program_id(name)
            if pid != -1:
                db.add(EvaluationCriterion(program_id=pid, name=criterion, weight=weight,
                                           description=DESCRIPTIONS[criterion], levels=LEVELS[criterion]))
                added["criteria"] += 1
    db.commit()
    return added
