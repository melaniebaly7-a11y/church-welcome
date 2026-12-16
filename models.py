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

# TABLE 1 : Utilisateurs
class Utilisateur(db.Model):
    __tablename__ = "utilisateurs"
    id = db.Column(db.Integer, primary_key=True)
    nom_complet = db.Column(db.String(150), nullable=False)
    email = db.Column(db.String(150), unique=True, nullable=False)
    mot_de_passe = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(50), nullable=False)  # Pasteur, Responsable Accueil, Accueillant
    actif = db.Column(db.Boolean, default=True, nullable=False)

# TABLE 2 : Membres
class Membre(db.Model):
    __tablename__ = "membres"
    id = db.Column(db.Integer, primary_key=True)
    code_membre = db.Column(db.String(30), unique=True, nullable=False)
    nom = db.Column(db.String(100), nullable=False)
    postnom = db.Column(db.String(100), nullable=True)
    prenom = db.Column(db.String(100), nullable=False)
    sexe = db.Column(db.String(10), nullable=False)  # M ou F
    telephone = db.Column(db.String(30), nullable=True)
    quartier = db.Column(db.String(120), nullable=True)
    type_membre = db.Column(db.String(30), nullable=False)  # Membre, Enfant, Visiteur
    parent_id = db.Column(db.Integer, db.ForeignKey("membres.id"), nullable=True)
    date_inscription = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    photo = db.Column(db.String(255), nullable=True)

    enfants = db.relationship("Membre", backref=db.backref("parent", remote_side=[id]), lazy=True)

# TABLE 3 : Présences
class Presence(db.Model):
    __tablename__ = "presences"
    id = db.Column(db.Integer, primary_key=True)
    membre_id = db.Column(db.Integer, db.ForeignKey("membres.id"), nullable=False)
    date_culte = db.Column(db.Date, default=date.today, nullable=False)
    heure_arrivee = db.Column(db.Time, default=lambda: datetime.now().time(), nullable=False)
    mode_enregistrement = db.Column(db.String(30), nullable=False)  # QR, Manuel, Parent

    membre = db.relationship("Membre", backref="presences", lazy=True)

# TABLE 4 : Cultes
class Culte(db.Model):
    __tablename__ = "cultes"
    id = db.Column(db.Integer, primary_key=True)
    date = db.Column(db.Date, unique=True, nullable=False)
    type_culte = db.Column(db.String(80), nullable=False)  # Dimanche Matin, Culte Soir, etc.
    total_hommes = db.Column(db.Integer, default=0)
    total_femmes = db.Column(db.Integer, default=0)
    total_enfants = db.Column(db.Integer, default=0)
    total_visiteurs = db.Column(db.Integer, default=0)
    total_general = db.Column(db.Integer, default=0)

# TABLE 5 : Planning Accueil
class PlanningAccueil(db.Model):
    __tablename__ = "planning_accueil"
    id = db.Column(db.Integer, primary_key=True)
    utilisateur_id = db.Column(db.Integer, db.ForeignKey("utilisateurs.id"), nullable=False)
    date_service = db.Column(db.Date, nullable=False)
    poste_accueil = db.Column(db.String(100), nullable=False)  # Entrée Principale, Enfants, VIP, etc.

    accueillant = db.relationship("Utilisateur", backref="plannings", lazy=True)

# TABLE 6 : Suivi
class Suivi(db.Model):
    __tablename__ = "suivis"
    id = db.Column(db.Integer, primary_key=True)
    membre_id = db.Column(db.Integer, db.ForeignKey("membres.id"), nullable=False)
    statut = db.Column(db.String(30), default="A appeler", nullable=False)  # A appeler, Appele, Revenu, Integre
    commentaire = db.Column(db.Text, nullable=True)
    date_suivi = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    membre = db.relationship("Membre", backref="suivis", lazy=True)

def init_db():
    with app.app_context():
        db.create_all()
        if not Utilisateur.query.filter_by(email="pasteur@eglise.com").first():
            pasteur = Utilisateur(
                nom_complet="Pasteur Principal",
                email="pasteur@eglise.com",
                mot_de_passe=generate_password_hash("Admin1234!"),
                role="Pasteur",
                actif=True,
            )
            db.session.add(pasteur)
            db.session.commit()
        print("OK : Base church.db et les 6 tables creees avec succes.")

if __name__ == "__main__":
    init_db()
