import os
import re
import uuid
from datetime import date, datetime, timedelta, time
from functools import wraps
from flask import Flask, render_template, request, redirect, url_for, session, flash, jsonify, send_from_directory
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename
import qrcode
from models import db, Utilisateur, Membre, Presence, Culte, PlanningAccueil, Suivi, assurer_pasteur_par_defaut
from analytics_prediction import analyser_absences_et_prediction

basedir = os.path.abspath(os.path.dirname(__file__))

app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "church-welcome-secret-2026")
app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///" + os.path.join(basedir, "church.db")
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
app.config["UPLOAD_FOLDER"] = os.path.join(basedir, "static", "uploads")
app.config["QR_FOLDER"] = os.path.join(basedir, "static", "qrcodes")
app.config["MAX_CONTENT_LENGTH"] = 5 * 1024 * 1024
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
if os.environ.get("RENDER") or os.environ.get("FLASK_ENV") == "production":
    app.config["SESSION_COOKIE_SECURE"] = True

db.init_app(app)

with app.app_context():
    assurer_pasteur_par_defaut()

HORAIRES_EGLISE = {
    "reception_pasteur": "Sur rendez-vous avec le Pasteur (tous les jours)",
    "cultes": [
        {"jour": "Jeudi", "weekday": 3, "horaire": "16h00 - 17h45", "libelle": "Culte du Jeudi (16h00 - 17h45)"},
        {"jour": "Vendredi", "weekday": 4, "horaire": "16h00 - 17h45", "libelle": "Culte du Vendredi (16h00 - 17h45)"},
        {"jour": "Dimanche", "weekday": 6, "horaire": "09h00 - 12h00", "libelle": "Culte du Dimanche (09h00 - 12h00)"},
    ],
}


def libelle_culte_par_date(date_c):
    wd = date_c.weekday()
    if wd == 3:
        return "Culte du Jeudi (16h00 - 17h45)"
    if wd == 4:
        return "Culte du Vendredi (16h00 - 17h45)"
    if wd == 6:
        return "Culte du Dimanche (09h00 - 12h00)"
    return f"Culte ({date_c.strftime('%A')})"


def statut_programme_actuel(maintenant=None):
    if maintenant is None:
        maintenant = datetime.now()
    wd = maintenant.weekday()
    t = maintenant.time()
    if wd == 3 and time(16, 0) <= t <= time(17, 45):
        return "Culte du Jeudi en cours (16h00 - 17h45)"
    if wd == 4 and time(16, 0) <= t <= time(17, 45):
        return "Culte du Vendredi en cours (16h00 - 17h45)"
    if wd == 6 and time(9, 0) <= t <= time(12, 0):
        return "Culte du Dimanche en cours (09h00 - 12h00)"
    return None


def generer_code_membre():
    dernier = Membre.query.order_by(Membre.id.desc()).first()
    prochain = (dernier.id + 1) if dernier else 1
    code = f"EGL-{prochain:05d}"
    while Membre.query.filter_by(code_membre=code).first():
        prochain += 1
        code = f"EGL-{prochain:05d}"
    return code


def extraire_code_membre(texte):
    if not texte:
        return ""
    val = texte.strip().upper()
    match = re.search(r"EGL-\d{3,8}", val)
    if match:
        return match.group(0)
    return val


def chercher_membre_par_code(code_brut):
    code = extraire_code_membre(code_brut)
    if not code:
        return None
    m = Membre.query.filter(db.func.upper(Membre.code_membre) == code).first()
    if m:
        return m
    digits = re.sub(r"\D", "", code)
    if digits:
        candidat = f"EGL-{int(digits):05d}"
        return Membre.query.filter(db.func.upper(Membre.code_membre) == candidat).first()
    return None


def assurer_qr_code(code_membre):
    os.makedirs(app.config["QR_FOLDER"], exist_ok=True)
    chemin = os.path.join(app.config["QR_FOLDER"], f"{code_membre}.png")
    contenu_qr = url_for("carte_publique", code_membre=code_membre, _external=True)
    img = qrcode.make(contenu_qr)
    img.save(chemin)
    return f"qrcodes/{code_membre}.png"


def sauver_photo(fichier):
    if not fichier or not fichier.filename:
        return None
    ext = os.path.splitext(secure_filename(fichier.filename))[1].lower()
    if ext not in (".jpg", ".jpeg", ".png", ".webp"):
        return None
    os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)
    nom = f"{uuid.uuid4().hex}{ext}"
    fichier.save(os.path.join(app.config["UPLOAD_FOLDER"], nom))
    return f"uploads/{nom}"


def calcul_compteurs_date(date_c):
    presences = Presence.query.filter_by(date_culte=date_c).all()
    hommes = femmes = enfants = visiteurs = 0
    for p in presences:
        m = p.membre
        if not m:
            continue
        if m.type_membre == "Enfant":
            enfants += 1
        elif m.type_membre == "Visiteur":
            visiteurs += 1
        elif m.sexe == "F":
            femmes += 1
        else:
            hommes += 1
    return {
        "hommes": hommes,
        "femmes": femmes,
        "enfants": enfants,
        "visiteurs": visiteurs,
        "total": len(presences),
    }


def synchroniser_culte(date_c, type_culte=None):
    c = calcul_compteurs_date(date_c)
    culte = Culte.query.filter_by(date=date_c).first()
    if not culte:
        culte = Culte(date=date_c, type_culte=type_culte or libelle_culte_par_date(date_c))
        db.session.add(culte)
    elif type_culte:
        culte.type_culte = type_culte
    culte.total_hommes = c["hommes"]
    culte.total_femmes = c["femmes"]
    culte.total_enfants = c["enfants"]
    culte.total_visiteurs = c["visiteurs"]
    culte.total_general = c["total"]
    db.session.commit()
    return culte


def enregistrer_presence_membre(membre, mode="Manuel", date_c=None):
    if date_c is None:
        date_c = date.today()
    cible = membre.parent if (membre.type_membre == "Enfant" and membre.parent) else membre
    enregistres = []

    def _point(personne, mode_point):
        deja = Presence.query.filter_by(membre_id=personne.id, date_culte=date_c).first()
        if not deja:
            p = Presence(
                membre_id=personne.id,
                date_culte=date_c,
                heure_arrivee=datetime.now().time(),
                mode_enregistrement=mode_point,
            )
            db.session.add(p)
            enregistres.append(personne)

    _point(cible, mode)
    for enfant in cible.enfants:
        _point(enfant, "Parent")

    db.session.commit()
    synchroniser_culte(date_c)
    return cible, enregistres


def dernier_dimanche(ref_date=None):
    if ref_date is None:
        ref_date = date.today()
    offset = (ref_date.weekday() + 1) % 7
    return ref_date - timedelta(days=offset)


def absents_trois_dimanches(ref_date=None):
    analyse = analyser_absences_et_prediction(ref_date=ref_date)
    return [item["membre"] for item in analyse["membres_cibles"]]


def calculer_borne_periode(periode, date_ref):
    if periode == "hebdomadaire":
        debut = date_ref - timedelta(days=date_ref.weekday())
        fin = debut + timedelta(days=6)
        libelle = f"Hebdomadaire ({debut.strftime('%d/%m/%Y')} - {fin.strftime('%d/%m/%Y')})"
    elif periode == "trimestriel":
        trimestre_idx = (date_ref.month - 1) // 3
        mois_debut = trimestre_idx * 3 + 1
        debut = date(date_ref.year, mois_debut, 1)
        mois_fin = mois_debut + 2
        if mois_fin == 12:
            fin = date(date_ref.year, 12, 31)
        else:
            fin = date(date_ref.year, mois_fin + 1, 1) - timedelta(days=1)
        libelle = f"Trimestriel T{trimestre_idx + 1} {date_ref.year} ({debut.strftime('%d/%m/%Y')} - {fin.strftime('%d/%m/%Y')})"
    elif periode == "semestriel":
        if date_ref.month <= 6:
            debut = date(date_ref.year, 1, 1)
            fin = date(date_ref.year, 6, 30)
            sem = 1
        else:
            debut = date(date_ref.year, 7, 1)
            fin = date(date_ref.year, 12, 31)
            sem = 2
        libelle = f"Semestriel S{sem} {date_ref.year} ({debut.strftime('%d/%m/%Y')} - {fin.strftime('%d/%m/%Y')})"
    elif periode == "annuel":
        debut = date(date_ref.year, 1, 1)
        fin = date(date_ref.year, 12, 31)
        libelle = f"Annuel {date_ref.year}"
    elif periode == "date":
        debut = date_ref
        fin = date_ref
        libelle = f"Date precise ({date_ref.strftime('%d/%m/%Y')})"
    else:
        periode = "mensuel"
        debut = date(date_ref.year, date_ref.month, 1)
        if date_ref.month == 12:
            fin = date(date_ref.year, 12, 31)
        else:
            fin = date(date_ref.year, date_ref.month + 1, 1) - timedelta(days=1)
        libelle = f"Mensuel ({debut.strftime('%m/%Y')})"
    return periode, debut, fin, libelle


def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if "user_id" not in session:
            flash("Veuillez vous connecter.", "warning")
            return redirect(url_for("login"))
        user = db.session.get(Utilisateur, session["user_id"])
        if not user or not user.actif:
            session.clear()
            flash("Compte inactif ou introuvable.", "danger")
            return redirect(url_for("login"))
        return f(*args, **kwargs)
    return decorated


def roles_required(*roles):
    def decorator(f):
        @wraps(f)
        def decorated(*args, **kwargs):
            if "user_id" not in session:
                return redirect(url_for("login"))
            user = db.session.get(Utilisateur, session["user_id"])
            if not user or not user.actif:
                session.clear()
                return redirect(url_for("login"))
            if user.role not in roles:
                flash("Acces refuse pour votre role.", "danger")
                return redirect(url_for("dashboard"))
            return f(*args, **kwargs)
        return decorated
    return decorator


@app.context_processor
def inject_user():
    current_user = None
    if "user_id" in session:
        current_user = db.session.get(Utilisateur, session["user_id"])
    return {
        "current_user": current_user,
        "horaires_eglise": HORAIRES_EGLISE,
        "statut_actuel": statut_programme_actuel(),
    }


@app.route("/manifest.json")
def manifest_file():
    return send_from_directory(basedir, "manifest.json", mimetype="application/json")


@app.route("/sw.js")
def sw_file():
    return send_from_directory(basedir, "sw.js", mimetype="application/javascript")


@app.route("/login", methods=["GET", "POST"])
def login():
    if "user_id" in session:
        return redirect(url_for("dashboard"))
    if request.method == "POST":
        identifiant = request.form.get("identifiant", "").strip().lower()
        mot_de_passe = request.form.get("mot_de_passe", "")
        user = Utilisateur.query.filter_by(identifiant=identifiant).first()
        if user and check_password_hash(user.mot_de_passe, mot_de_passe):
            if not user.actif:
                flash("Votre compte est desactive. Contactez le Pasteur.", "danger")
                return render_template("login.html")
            session.clear()
            session["user_id"] = user.id
            session["user_nom"] = user.nom_complet
            session["user_role"] = user.role
            flash(f"Bienvenue, {user.nom_complet} ({user.role}).", "success")
            return redirect(url_for("dashboard"))
        flash("Identifiant ou mot de passe incorrect.", "danger")
    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    flash("Vous etes deconnecte.", "info")
    return redirect(url_for("login"))


@app.route("/")
@login_required
def dashboard():
    d0 = dernier_dimanche()
    d_prec = d0 - timedelta(days=7)

    c_dim_actuel = calcul_compteurs_date(d0)["total"]
    c_dim_prec = calcul_compteurs_date(d_prec)["total"]

    debut_mois = date.today().replace(day=1)
    nouveaux_mois = Membre.query.filter(
        Membre.type_membre == "Visiteur",
        Membre.date_inscription >= datetime.combine(debut_mois, datetime.min.time()),
    ).count()

    analyse_pred = analyser_absences_et_prediction()
    predictions = analyse_pred["membres_cibles"]
    absents = [item["membre"] for item in predictions]

    labels_graph = []
    valeurs_graph = []
    for i in range(5, -1, -1):
        d_item = d0 - timedelta(days=7 * i)
        labels_graph.append(d_item.strftime("%d/%m"))
        valeurs_graph.append(calcul_compteurs_date(d_item)["total"])

    stats = {
        "dimanche_actuel": c_dim_actuel,
        "dimanche_dernier": c_dim_prec,
        "nouveaux_mois": nouveaux_mois,
        "absents_2_dim": analyse_pred["nb_absents_2_dimanches"],
        "absents_3_dim": analyse_pred["nb_absents_3_dimanches"],
        "absents_2_ou_3_dim": analyse_pred["nb_cibles_2_ou_3_dimanches"],
        "nb_sur_suivi": analyse_pred["nb_sur_suivi"],
        "presents_dim_actuel": analyse_pred["presents_dim_actuel"],
        "presents_derniere_semaine": analyse_pred["presents_derniere_semaine"],
        "membres_total": Membre.query.count(),
    }
    return render_template(
        "dashboard.html",
        stats=stats,
        absents=absents,
        predictions=predictions,
        analyse_pred=analyse_pred,
        labels_graph=labels_graph,
        valeurs_graph=valeurs_graph,
        d0=d0,
        d_prec=d_prec,
        horaires_eglise=HORAIRES_EGLISE,
        statut_actuel=statut_programme_actuel(),
    )
@app.route("/admin", methods=["GET", "POST"])
@roles_required("Pasteur")
def admin():
    admin_actuel = db.session.get(Utilisateur, session.get("user_id"))

    if request.method == "POST":
        action = request.form.get("action")
        pasteurs_actifs = Utilisateur.query.filter_by(role="Pasteur", actif=True).count()

        if action == "update_self":
            if admin_actuel:
                nouveau_nom = request.form.get("nom_complet", "").strip()
                nouvel_id = request.form.get("identifiant", "").strip().lower()
                nouvel_email = request.form.get("email", "").strip().lower()
                nouveau_mdp = request.form.get("nouveau_mdp", "")

                if not nouveau_nom or not nouvel_id:
                    flash("Le nom complet et l'identifiant sont obligatoires.", "danger")
                elif nouveau_mdp.strip() and len(nouveau_mdp.strip()) < 8:
                    flash("Le nouveau mot de passe doit contenir au moins 8 caracteres.", "danger")
                else:
                    doublon = Utilisateur.query.filter(
                        Utilisateur.identifiant == nouvel_id,
                        Utilisateur.id != admin_actuel.id,
                    ).first()
                    if doublon:
                        flash("Cet identifiant est deja utilise par un autre compte.", "danger")
                    else:
                        admin_actuel.nom_complet = nouveau_nom
                        admin_actuel.identifiant = nouvel_id
                        admin_actuel.email = nouvel_email or None
                        if nouveau_mdp.strip():
                            admin_actuel.mot_de_passe = generate_password_hash(nouveau_mdp.strip())
                        db.session.commit()
                        session["user_nom"] = admin_actuel.nom_complet
                        flash("Vos identifiants administrateur ont ete mis a jour.", "success")

        elif action == "create":
            nom_complet = request.form.get("nom_complet", "").strip()
            identifiant = request.form.get("identifiant", "").strip().lower()
            email = request.form.get("email", "").strip().lower()
            mot_de_passe = request.form.get("mot_de_passe", "")
            role = request.form.get("role", "Accueillant")
            if role not in ("Pasteur", "Responsable Accueil", "Accueillant"):
                role = "Accueillant"
            if not nom_complet or not identifiant or not mot_de_passe:
                flash("Nom, identifiant et mot de passe sont obligatoires.", "danger")
            elif len(mot_de_passe) < 8:
                flash("Le mot de passe doit contenir au moins 8 caracteres.", "danger")
            elif Utilisateur.query.filter_by(identifiant=identifiant).first():
                flash("Cet identifiant existe deja.", "danger")
            else:
                nouveau = Utilisateur(
                    nom_complet=nom_complet,
                    identifiant=identifiant,
                    email=email or None,
                    mot_de_passe=generate_password_hash(mot_de_passe),
                    role=role,
                    actif=True,
                )
                db.session.add(nouveau)
                db.session.commit()
                flash("Compte utilisateur cree.", "success")

        elif action == "edit_identifiant":
            user_id = request.form.get("user_id", type=int)
            nouvel_id = request.form.get("identifiant", "").strip().lower()
            cible = db.session.get(Utilisateur, user_id)
            if cible and nouvel_id:
                existant = Utilisateur.query.filter(Utilisateur.identifiant == nouvel_id, Utilisateur.id != cible.id).first()
                if existant:
                    flash("Cet identifiant est deja utilise.", "danger")
                else:
                    cible.identifiant = nouvel_id
                    db.session.commit()
                    flash("Identifiant mis a jour.", "success")

        elif action == "edit_email":
            user_id = request.form.get("user_id", type=int)
            nouvel_email = request.form.get("email", "").strip().lower()
            cible = db.session.get(Utilisateur, user_id)
            if cible:
                cible.email = nouvel_email or None
                db.session.commit()
                flash("E-mail mis a jour.", "success")

        elif action == "reset_password":
            user_id = request.form.get("user_id", type=int)
            nouveau_mdp = request.form.get("nouveau_mdp", "")
            cible = db.session.get(Utilisateur, user_id)
            if cible and nouveau_mdp:
                if len(nouveau_mdp) < 8:
                    flash("Le mot de passe doit contenir au moins 8 caracteres.", "danger")
                else:
                    cible.mot_de_passe = generate_password_hash(nouveau_mdp)
                    db.session.commit()
                    flash(f"Mot de passe mis a jour pour {cible.identifiant}.", "success")

        elif action == "toggle":
            user_id = request.form.get("user_id", type=int)
            cible = db.session.get(Utilisateur, user_id)
            if cible:
                if cible.id == session.get("user_id") and cible.actif:
                    flash("Vous ne pouvez pas desactiver votre propre compte actif.", "warning")
                elif cible.role == "Pasteur" and cible.actif and pasteurs_actifs <= 1:
                    flash("Impossible de desactiver le dernier compte Pasteur actif.", "danger")
                else:
                    cible.actif = not cible.actif
                    db.session.commit()
                    flash("Statut du compte mis a jour.", "success")

        elif action == "role":
            user_id = request.form.get("user_id", type=int)
            nouveau_role = request.form.get("role")
            cible = db.session.get(Utilisateur, user_id)
            if cible and nouveau_role in ("Pasteur", "Responsable Accueil", "Accueillant"):
                if cible.role == "Pasteur" and nouveau_role != "Pasteur" and cible.actif and pasteurs_actifs <= 1:
                    flash("Impossible de retirer le role Pasteur au dernier Pasteur actif.", "danger")
                else:
                    cible.role = nouveau_role
                    db.session.commit()
                    flash("Role mis a jour.", "success")

        return redirect(url_for("admin"))

    utilisateurs = Utilisateur.query.order_by(Utilisateur.id.asc()).all()
    return render_template("admin.html", utilisateurs=utilisateurs, admin_actuel=admin_actuel)


@app.route("/membres", methods=["GET", "POST"])
@login_required
def membres():
    if request.method == "POST":
        nom = request.form.get("nom", "").strip().upper()
        postnom = request.form.get("postnom", "").strip().upper()
        prenom = request.form.get("prenom", "").strip().capitalize()
        sexe = request.form.get("sexe", "M")
        telephone = request.form.get("telephone", "").strip()
        quartier = request.form.get("quartier", "").strip()
        type_membre = request.form.get("type_membre", "Membre")
        parent_id = request.form.get("parent_id", type=int)

        if not nom or not prenom:
            flash("Le nom et le prenom sont obligatoires.", "danger")
            return redirect(url_for("membres"))

        if type_membre == "Enfant" and not parent_id:
            flash("Un enfant doit etre lie a un parent.", "danger")
            return redirect(url_for("membres"))

        code = generer_code_membre()
        photo_path = sauver_photo(request.files.get("photo"))

        m = Membre(
            code_membre=code,
            nom=nom,
            postnom=postnom or None,
            prenom=prenom,
            sexe=sexe if sexe in ("M", "F") else "M",
            telephone=telephone or None,
            quartier=quartier or None,
            type_membre=type_membre if type_membre in ("Membre", "Enfant", "Visiteur") else "Membre",
            parent_id=parent_id if type_membre == "Enfant" else None,
            photo=photo_path,
        )
        db.session.add(m)
        db.session.commit()

        if m.type_membre != "Enfant":
            assurer_qr_code(m.code_membre)

        flash(f"Membre ajoute avec succes ({m.code_membre}).", "success")
        return redirect(url_for("membres"))

    q = request.args.get("q", "").strip()
    query = Membre.query
    if q:
        motif = f"%{q}%"
        query = query.filter(
            db.or_(
                Membre.nom.ilike(motif),
                Membre.postnom.ilike(motif),
                Membre.prenom.ilike(motif),
                Membre.code_membre.ilike(motif),
                Membre.telephone.ilike(motif),
            )
        )
    liste_membres = query.order_by(Membre.id.desc()).all()
    parents = Membre.query.filter(Membre.type_membre != "Enfant").order_by(Membre.nom.asc()).all()
    return render_template("membres.html", membres=liste_membres, parents=parents, q=q)


@app.route("/membres/<int:membre_id>/supprimer", methods=["POST"])
@login_required
def supprimer_membre(membre_id):
    m = db.session.get(Membre, membre_id)
    if not m:
        flash("Membre introuvable.", "danger")
        return redirect(url_for("membres"))

    dates_impactees = {p.date_culte for p in m.presences}
    for enfant in list(m.enfants):
        enfant.parent_id = None

    PlanningAccueil.query.filter_by(membre_id=m.id).update({"membre_id": None})
    Suivi.query.filter_by(membre_id=m.id).delete()
    Presence.query.filter_by(membre_id=m.id).delete()

    nom_complet = f"{m.prenom} {m.nom} ({m.code_membre})"
    db.session.delete(m)
    db.session.commit()

    for d_c in dates_impactees:
        synchroniser_culte(d_c)

    flash(f"Membre supprime : {nom_complet}.", "success")
    return redirect(url_for("membres"))


@app.route("/membres/<int:membre_id>/modifier", methods=["GET", "POST"])
@login_required
def modifier_membre(membre_id):
    m = db.session.get(Membre, membre_id)
    if not m:
        flash("Membre introuvable.", "danger")
        return redirect(url_for("membres"))

    if request.method == "POST":
        m.nom = request.form.get("nom", m.nom).strip().upper()
        m.postnom = request.form.get("postnom", "").strip().upper() or None
        m.prenom = request.form.get("prenom", m.prenom).strip().capitalize()
        m.sexe = request.form.get("sexe", m.sexe)
        m.telephone = request.form.get("telephone", "").strip() or None
        m.quartier = request.form.get("quartier", "").strip() or None
        type_membre = request.form.get("type_membre", m.type_membre)
        parent_id = request.form.get("parent_id", type=int)

        if type_membre == "Enfant" and not parent_id:
            flash("Un enfant doit etre lie a un parent.", "danger")
            return redirect(url_for("modifier_membre", membre_id=m.id))

        m.type_membre = type_membre
        m.parent_id = parent_id if type_membre == "Enfant" else None

        nouvelle_photo = sauver_photo(request.files.get("photo"))
        if nouvelle_photo:
            m.photo = nouvelle_photo

        db.session.commit()
        if m.type_membre != "Enfant":
            assurer_qr_code(m.code_membre)
        flash("Informations mises a jour (code membre conserve).", "success")
        return redirect(url_for("membres"))

    parents = Membre.query.filter(Membre.type_membre != "Enfant", Membre.id != m.id).order_by(Membre.nom.asc()).all()
    return render_template("membre_edit.html", m=m, parents=parents)


@app.route("/membres/<int:membre_id>/carte")
@login_required
def carte_membre(membre_id):
    m = db.session.get(Membre, membre_id)
    if not m:
        flash("Membre introuvable.", "danger")
        return redirect(url_for("membres"))

    cible = m.parent if (m.type_membre == "Enfant" and m.parent) else m
    qr_rel = assurer_qr_code(cible.code_membre)
    carte_url = url_for("carte_publique", code_membre=cible.code_membre, _external=True)
    return render_template("carte_membre.html", membre=cible, qr_rel=qr_rel, carte_url=carte_url, demande_enfant=(m.id != cible.id))


@app.route("/carte/<code_membre>")
def carte_publique(code_membre):
    m = chercher_membre_par_code(code_membre)
    if not m:
        return render_template("carte_publique.html", membre=None, qr_rel=None, code_demande=code_membre), 404
    cible = m.parent if (m.type_membre == "Enfant" and m.parent) else m
    qr_rel = assurer_qr_code(cible.code_membre)
    return render_template("carte_publique.html", membre=cible, qr_rel=qr_rel, code_demande=code_membre)


@app.route("/borne", methods=["GET", "POST"])
@login_required
def borne():
    if request.method == "POST":
        code_or_id = request.form.get("code_membre", "").strip()
        membre_id = request.form.get("membre_id", type=int)
        mode = request.form.get("mode", "Manuel")

        membre = None
        if membre_id:
            membre = db.session.get(Membre, membre_id)
        elif code_or_id:
            membre = chercher_membre_par_code(code_or_id)

        if not membre:
            flash("Code membre introuvable.", "danger")
        else:
            cible, enregistres = enregistrer_presence_membre(membre, mode=mode)
            if enregistres:
                noms = ", ".join([f"{x.prenom} {x.nom}" for x in enregistres])
                flash(f"Presence enregistree : {noms} ({cible.code_membre}).", "success")
            else:
                flash(f"{cible.prenom} {cible.nom} ({cible.code_membre}) est deja pointe aujourd'hui.", "warning")
        return redirect(url_for("borne"))

    q = request.args.get("q", "").strip()
    resultats = []
    if q:
        motif = f"%{q}%"
        resultats = Membre.query.filter(
            db.or_(
                Membre.nom.ilike(motif),
                Membre.postnom.ilike(motif),
                Membre.prenom.ilike(motif),
                Membre.code_membre.ilike(motif),
            )
        ).limit(15).all()

    compteurs = calcul_compteurs_date(date.today())
    derniers = Presence.query.filter_by(date_culte=date.today()).order_by(Presence.id.desc()).limit(15).all()
    return render_template("borne.html", q=q, resultats=resultats, compteurs=compteurs, derniers=derniers)


@app.route("/api/pointage-qr", methods=["POST"])
@login_required
def api_pointage_qr():
    data = request.get_json(silent=True) or {}
    code_brut = (data.get("code") or "").strip()
    code = extraire_code_membre(code_brut)
    if not code:
        return jsonify({"ok": False, "message": "Code QR vide."}), 400
    membre = chercher_membre_par_code(code)
    if not membre:
        return jsonify({"ok": False, "message": f"Code {code} introuvable."}), 404

    cible, enregistres = enregistrer_presence_membre(membre, mode="QR")
    compteurs = calcul_compteurs_date(date.today())
    if enregistres:
        noms = ", ".join([f"{x.prenom} {x.nom}" for x in enregistres])
        msg = f"Pointe : {noms} ({cible.code_membre})"
    else:
        msg = f"Deja pointe : {cible.prenom} {cible.nom} ({cible.code_membre})"
    return jsonify({"ok": True, "message": msg, "compteurs": compteurs})


@app.route("/visiteurs", methods=["GET", "POST"])
@login_required
def visiteurs():
    nouveau_visiteur = None
    qr_rel = None
    carte_url = None

    if request.method == "POST":
        nom = request.form.get("nom", "").strip().upper()
        postnom = request.form.get("postnom", "").strip().upper()
        prenom = request.form.get("prenom", "").strip().capitalize()
        sexe = request.form.get("sexe", "M")
        telephone = request.form.get("telephone", "").strip()
        quartier = request.form.get("quartier", "").strip()
        commentaire = request.form.get("commentaire", "").strip()
        photo_path = sauver_photo(request.files.get("photo"))

        if not nom or not prenom:
            flash("Le nom et le prenom du visiteur sont obligatoires.", "danger")
        else:
            code = generer_code_membre()
            v = Membre(
                code_membre=code,
                nom=nom,
                postnom=postnom or None,
                prenom=prenom,
                sexe=sexe if sexe in ("M", "F") else "M",
                telephone=telephone or None,
                quartier=quartier or None,
                type_membre="Visiteur",
                photo=photo_path,
            )
            db.session.add(v)
            db.session.flush()

            db.session.add(Presence(
                membre_id=v.id,
                date_culte=date.today(),
                heure_arrivee=datetime.now().time(),
                mode_enregistrement="Manuel",
            ))
            db.session.add(Suivi(
                membre_id=v.id,
                statut="A appeler",
                commentaire=commentaire or "Nouveau visiteur enregistre a l'accueil.",
            ))
            db.session.commit()
            synchroniser_culte(date.today())

            qr_rel = assurer_qr_code(v.code_membre)
            carte_url = url_for("carte_publique", code_membre=v.code_membre, _external=True)
            nouveau_visiteur = v
            flash(f"Nouveau visiteur enregistre ({v.code_membre}) et ajoute au suivi.", "success")

    liste_visiteurs = Membre.query.filter_by(type_membre="Visiteur").order_by(Membre.id.desc()).limit(30).all()
    return render_template(
        "visiteurs.html",
        visiteurs=liste_visiteurs,
        nouveau_visiteur=nouveau_visiteur,
        qr_rel=qr_rel,
        carte_url=carte_url,
    )


@app.route("/planning", methods=["GET", "POST"])
@login_required
def planning():
    user_actuel = db.session.get(Utilisateur, session.get("user_id"))
    est_pasteur = bool(user_actuel and user_actuel.role == "Pasteur")

    if request.method == "POST":
        action = request.form.get("action", "add")

        if action == "delete":
            pid = request.form.get("planning_id", type=int)
            p = db.session.get(PlanningAccueil, pid)
            if p:
                db.session.delete(p)
                db.session.commit()
                flash("Demande de rendez-vous supprimee.", "success")
            return redirect(url_for("planning"))

        if action == "decision":
            if not est_pasteur:
                flash("Seul le Pasteur peut accepter ou refuser une demande de rendez-vous.", "warning")
                return redirect(url_for("planning"))
            pid = request.form.get("planning_id", type=int)
            statut_cible = request.form.get("statut", "En attente")
            p = db.session.get(PlanningAccueil, pid)
            if p and statut_cible in ("En attente", "Accepte", "Refuse"):
                p.statut = statut_cible
                db.session.commit()
                flash(f"Statut mis a jour : {statut_cible}.", "success")
            return redirect(url_for("planning"))

        if action == "edit":
            pid = request.form.get("planning_id", type=int)
            p = db.session.get(PlanningAccueil, pid)
            if p:
                date_str = request.form.get("date_service", "").strip()
                motif = request.form.get("poste_accueil", "").strip()
                nom_fidele = request.form.get("nom_fidele", "").strip()
                telephone = request.form.get("telephone", "").strip()
                notes = request.form.get("notes", "").strip()
                try:
                    p.date_service = date.fromisoformat(date_str)
                except ValueError:
                    flash("Date de rendez-vous invalide.", "danger")
                    return redirect(url_for("planning"))
                if motif:
                    p.poste_accueil = motif
                if nom_fidele:
                    p.nom_fidele = nom_fidele
                p.telephone = telephone or None
                p.notes = notes or None
                if est_pasteur and request.form.get("statut") in ("En attente", "Accepte", "Refuse"):
                    p.statut = request.form.get("statut")
                db.session.commit()
                flash("Rendez-vous modifie.", "success")
            return redirect(url_for("planning"))

        membre_id = request.form.get("membre_id", type=int)
        nom_fidele = request.form.get("nom_fidele", "").strip()
        telephone = request.form.get("telephone", "").strip()
        date_str = request.form.get("date_service", "").strip()
        motif = request.form.get("poste_accueil", "").strip() or "Entretien pastoral"
        notes = request.form.get("notes", "").strip()

        membre = db.session.get(Membre, membre_id) if membre_id else None
        if membre and not nom_fidele:
            nom_fidele = f"{membre.prenom} {membre.nom}".strip()
        if membre and not telephone:
            telephone = membre.telephone or ""

        try:
            date_rdv = date.fromisoformat(date_str) if date_str else date.today()
        except ValueError:
            flash("Date invalide.", "danger")
            return redirect(url_for("planning"))

        if not nom_fidele:
            flash("Selectionnez un membre ou saisissez le nom du fidele.", "danger")
            return redirect(url_for("planning"))

        rdv = PlanningAccueil(
            utilisateur_id=user_actuel.id if user_actuel else None,
            membre_id=membre.id if membre else None,
            nom_fidele=nom_fidele,
            telephone=telephone or None,
            date_service=date_rdv,
            poste_accueil=motif,
            statut="En attente",
            notes=notes or None,
        )
        db.session.add(rdv)
        db.session.commit()
        flash("Demande de rendez-vous avec le Pasteur enregistree.", "success")
        return redirect(url_for("planning"))

    membres_liste = Membre.query.order_by(Membre.nom.asc(), Membre.prenom.asc()).all()
    rendez_vous = PlanningAccueil.query.order_by(PlanningAccueil.date_service.asc(), PlanningAccueil.id.desc()).all()
    return render_template(
        "planning.html",
        rendez_vous=rendez_vous,
        membres_liste=membres_liste,
        today_str=date.today().isoformat(),
        est_pasteur=est_pasteur,
    )


@app.route("/suivi", methods=["GET", "POST"])
@login_required
def suivi():
    if request.method == "POST":
        action = request.form.get("action", "add")
        if action == "delete":
            sid = request.form.get("suivi_id", type=int)
            s = db.session.get(Suivi, sid)
            if s:
                db.session.delete(s)
                db.session.commit()
                flash("Entree de suivi supprimee.", "success")
            return redirect(url_for("suivi"))

        membre_id = request.form.get("membre_id", type=int)
        statut = request.form.get("statut", "A appeler")
        commentaire = request.form.get("commentaire", "").strip()
        if not membre_id or not db.session.get(Membre, membre_id):
            flash("Veuillez selectionner un membre ou visiteur valide.", "danger")
        else:
            nouveau_suivi = Suivi(
                membre_id=membre_id,
                statut=statut,
                commentaire=commentaire or None,
                date_suivi=datetime.now(),
            )
            db.session.add(nouveau_suivi)
            db.session.commit()
            flash("Nouveau suivi ajoute a l'historique du membre.", "success")
        return redirect(url_for("suivi"))

    membres_all = Membre.query.order_by(Membre.nom.asc(), Membre.prenom.asc()).all()
    absents = absents_trois_dimanches()
    suivis = Suivi.query.order_by(Suivi.date_suivi.desc(), Suivi.id.desc()).all()
    analyse_pred = analyser_absences_et_prediction()
    predictions = analyse_pred["membres_cibles"]
    return render_template("suivi.html", membres_all=membres_all, absents=absents, predictions=predictions, analyse_pred=analyse_pred, suivis=suivis)


@app.route("/rapports")
@login_required
def rapports():
    periode = request.args.get("periode", "mensuel").strip().lower()
    date_str = request.args.get("date", "").strip()
    try:
        date_ref = date.fromisoformat(date_str) if date_str else date.today()
    except ValueError:
        date_ref = date.today()

    periode, date_debut, date_fin, libelle_periode = calculer_borne_periode(periode, date_ref)

    presences = Presence.query.filter(
        Presence.date_culte >= date_debut,
        Presence.date_culte <= date_fin,
    ).order_by(Presence.date_culte.desc(), Presence.heure_arrivee.desc()).all()

    totaux = {"hommes": 0, "femmes": 0, "enfants": 0, "visiteurs": 0, "total": 0}
    par_date = {}

    for p in presences:
        m = p.membre
        if not m:
            continue
        d_key = p.date_culte
        if d_key not in par_date:
            culte_obj = Culte.query.filter_by(date=d_key).first()
            par_date[d_key] = {
                "date": d_key,
                "type_culte": culte_obj.type_culte if culte_obj else libelle_culte_par_date(d_key),
                "hommes": 0,
                "femmes": 0,
                "enfants": 0,
                "visiteurs": 0,
                "total": 0,
            }
        if m.type_membre == "Enfant":
            totaux["enfants"] += 1
            par_date[d_key]["enfants"] += 1
        elif m.type_membre == "Visiteur":
            totaux["visiteurs"] += 1
            par_date[d_key]["visiteurs"] += 1
        elif m.sexe == "F":
            totaux["femmes"] += 1
            par_date[d_key]["femmes"] += 1
        else:
            totaux["hommes"] += 1
            par_date[d_key]["hommes"] += 1
        totaux["total"] += 1
        par_date[d_key]["total"] += 1

    cultes = sorted(par_date.values(), key=lambda item: item["date"], reverse=True)
    return render_template(
        "rapports.html",
        periode=periode,
        date_ref=date_ref.isoformat(),
        date_debut=date_debut,
        date_fin=date_fin,
        libelle_periode=libelle_periode,
        totaux=totaux,
        cultes=cultes,
        presences=presences,
    )


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=True)
