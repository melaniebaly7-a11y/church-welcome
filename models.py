import os
from datetime import datetime, date
from flask import Flask
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import generate_password_hash

basedir = os.path.abspath(os.path.dirname(__file__))

app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "church-welcome-secret-2026")
app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///" + os.path.join(basedir, "church.db")
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

db = SQLAlchemy(app)


class Utilisateur(db.Model):
    __tablename__ = "utilisateurs"
    id = db.Column(db.Integer, primary_key=True)
    nom_complet = db.Column(db.String(150), nullable=False)
    identifiant = db.Column(db.String(80), unique=True, nullable=False)
    email = db.Column(db.String(150), nullable=True)
    mot_de_passe = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(50), nullable=False)
    actif = db.Column(db.Boolean, default=True, nullable=False)


class Membre(db.Model):
    __tablename__ = "membres"
    id = db.Column(db.Integer, primary_key=True)
    code_membre = db.Column(db.String(30), unique=True, nullable=False)
    nom = db.Column(db.String(100), nullable=False)
    postnom = db.Column(db.String(100), nullable=True)
    prenom = db.Column(db.String(100), nullable=False)
    sexe = db.Column(db.String(10), nullable=False)
    telephone = db.Column(db.String(30), nullable=True)
    quartier = db.Column(db.String(120), nullable=True)
    type_membre = db.Column(db.String(30), nullable=False)
    parent_id = db.Column(db.Integer, db.ForeignKey("membres.id"), nullable=True)
    date_inscription = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    photo = db.Column(db.String(255), nullable=True)

    enfants = db.relationship("Membre", backref=db.backref("parent", remote_side=[id]), lazy=True)


class Presence(db.Model):
    __tablename__ = "presences"
    id = db.Column(db.Integer, primary_key=True)
    membre_id = db.Column(db.Integer, db.ForeignKey("membres.id"), nullable=False)
    date_culte = db.Column(db.Date, default=date.today, nullable=False)
    heure_arrivee = db.Column(db.Time, default=lambda: datetime.now().time(), nullable=False)
    mode_enregistrement = db.Column(db.String(30), nullable=False)

    membre = db.relationship("Membre", backref="presences", lazy=True)


class Culte(db.Model):
    __tablename__ = "cultes"
    id = db.Column(db.Integer, primary_key=True)
    date = db.Column(db.Date, unique=True, nullable=False)
    type_culte = db.Column(db.String(80), nullable=False)
    total_hommes = db.Column(db.Integer, default=0)
    total_femmes = db.Column(db.Integer, default=0)
    total_enfants = db.Column(db.Integer, default=0)
    total_visiteurs = db.Column(db.Integer, default=0)
    total_general = db.Column(db.Integer, default=0)


class PlanningAccueil(db.Model):
    __tablename__ = "planning_accueil"
    id = db.Column(db.Integer, primary_key=True)
    utilisateur_id = db.Column(db.Integer, db.ForeignKey("utilisateurs.id"), nullable=True)
    membre_id = db.Column(db.Integer, db.ForeignKey("membres.id"), nullable=True)
    nom_fidele = db.Column(db.String(150), nullable=True)
    telephone = db.Column(db.String(40), nullable=True)
    date_service = db.Column(db.Date, nullable=False)
    poste_accueil = db.Column(db.String(120), nullable=False)
    statut = db.Column(db.String(30), default="En attente", nullable=False)
    notes = db.Column(db.Text, nullable=True)
    date_creation = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    accueillant = db.relationship("Utilisateur", backref="plannings", lazy=True)
    membre = db.relationship("Membre", backref="rendez_vous_pasteur", lazy=True)


class Suivi(db.Model):
    __tablename__ = "suivis"
    id = db.Column(db.Integer, primary_key=True)
    membre_id = db.Column(db.Integer, db.ForeignKey("membres.id"), nullable=False)
    statut = db.Column(db.String(30), default="A appeler", nullable=False)
    commentaire = db.Column(db.Text, nullable=True)
    date_suivi = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    membre = db.relationship("Membre", backref="suivis", lazy=True)


def assurer_colonnes_compatibles():
    if db.engine.dialect.name != "sqlite":
        return
    table_cols = {
        "planning_accueil": {
            "membre_id": "INTEGER",
            "nom_fidele": "VARCHAR(150)",
            "telephone": "VARCHAR(40)",
            "statut": "VARCHAR(30) DEFAULT 'En attente'",
            "notes": "TEXT",
            "date_creation": "DATETIME",
        }
    }
    for table, cols in table_cols.items():
        rows = db.session.execute(db.text(f"PRAGMA table_info({table})")).fetchall()
        if not rows:
            continue
        existantes = {r[1] for r in rows}
        for col_name, col_def in cols.items():
            if col_name not in existantes:
                db.session.execute(db.text(f"ALTER TABLE {table} ADD COLUMN {col_name} {col_def}"))
    db.session.commit()


def assurer_pasteur_par_defaut():
    db.create_all()
    assurer_colonnes_compatibles()
    if not Utilisateur.query.filter_by(identifiant="pasteur").first():
        pasteur = Utilisateur(
            nom_complet="Pasteur Principal",
            identifiant="pasteur",
            email=None,
            mot_de_passe=generate_password_hash("admin1234!"),
            role="Pasteur",
            actif=True,
        )
        db.session.add(pasteur)
        db.session.commit()


def init_db():
    with app.app_context():
        assurer_pasteur_par_defaut()
        print("OK : Base church.db et les 6 tables synchronisees.")


if __name__ == "__main__":
    init_db()
