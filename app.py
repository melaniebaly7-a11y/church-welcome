import os
import uuid
from datetime import date, datetime, timedelta, time
from functools import wraps
from flask import Flask, render_template, request, redirect, url_for, session, flash, jsonify
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename
import qrcode
from models import db, Utilisateur, Membre, Presence, Culte, PlanningAccueil, Suivi, assurer_pasteur_par_defaut

basedir = os.path.abspath(os.path.dirname(__file__))

app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "church-welcome-secret-2026")
app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///" + os.path.join(basedir, "church.db")
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
app.config["UPLOAD_FOLDER"] = os.path.join(basedir, "static", "uploads")
app.config["QR_FOLDER"] = os.path.join(basedir, "static", "qrcodes")

db.init_app(app)

with app.app_context():
    assurer_pasteur_par_defaut()

HORAIRES_EGLISE = {
    "reception_pasteur": "Mercredi : 10h00 - 14h00",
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
    if wd == 2 and time(10, 0) <= t <= time(14, 0):
        return "Reception du Pasteur en cours (Mercredi 10h - 14h)"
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

def assurer_qr_code(code_membre):
    os.makedirs(app.config["QR_FOLDER"], exist_ok=True)
    chemin = os.path.join(app.config["QR_FOLDER"], f"{code_membre}.png")
    if not os.path.exists(chemin):
        img = qrcode.make(code_membre)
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
    d0 = dernier_dimanche(ref_date)
    dimanches = [d0, d0 - timedelta(days=7), d0 - timedelta(days=14)]
    presents_ids = {
        p.membre_id for p in Presence.query.filter(Presence.date_culte.in_(dimanches)).all()
    }
    membres_actifs = Membre.query.filter(Membre.type_membre != "Visiteur").all()
    return [m for m in membres_actifs if m.id not in presents_ids]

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

    absents = absents_trois_dimanches()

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
        "absents_3_dim": len(absents),
        "membres_total": Membre.query.count(),
    }
    return render_template(
        "dashboard.html",
        stats=stats,
        absents=absents,
        labels_graph=labels_graph,
        valeurs_graph=valeurs_graph,
        d0=d0,
        d_prec=d_prec,
    )

@app.route("/admin", methods=["GET", "POST"])
@roles_required("Pasteur")
def admin():
    admin_actuel = db.session.get(Utilisateur, session.get("user_id"))

    if request.method == "POST":
        action = request.form.get("action")

        if action == "update_self":
            if admin_actuel:
                nouveau_nom = request.form.get("nom_complet", "").strip()
                nouvel_id = request.form.get("identifiant", "").strip().lower()
                nouvel_email = request.form.get("email", "").strip().lower()
                nouveau_mdp = request.form.get("nouveau_mdp", "")

                if not nouveau_nom or not nouvel_id:
                    flash("Le nom complet et l'identifiant sont obligatoires.", "danger")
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
                            admin_actuel.mot_de_passe = generate_password_hash(nouveau_mdp)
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
                cible.mot_de_passe = generate_password_hash(nouveau_mdp)
                db.session.commit()
                flash(f"Mot de passe mis a jour pour {cible.identifiant}.", "success")

        elif action == "toggle":
            user_id = request.form.get("user_id", type=int)
            cible = db.session.get(Utilisateur, user_id)
            if cible:
                if cible.id == session.get("user_id") and cible.actif:
                    flash("Vous ne pouvez pas desactiver votre propre compte actif.", "warning")
                else:
                    cible.actif = not cible.actif
                    db.session.commit()
                    flash("Statut du compte mis a jour.", "success")

        elif action == "role":
            user_id = request.form.get("user_id", type=int)
            nouveau_role = request.form.get("role")
            cible = db.session.get(Utilisateur, user_id)
            if cible and nouveau_role in ("Pasteur", "Responsable Accueil", "Accueillant"):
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
    carte_url = url_for("carte_membre", membre_id=cible.id, _external=True)
    return render_template("carte_membre.html", membre=cible, qr_rel=qr_rel, carte_url=carte_url, demande_enfant=(m.id != cible.id))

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
            membre = Membre.query.filter(db.func.upper(Membre.code_membre) == code_or_id.upper()).first()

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
    code = (data.get("code") or "").strip().upper()
    if not code:
        return jsonify({"ok": False, "message": "Code QR vide."}), 400
    membre = Membre.query.filter(db.func.upper(Membre.code_membre) == code).first()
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
            carte_url = url_for("carte_membre", membre_id=v.id, _external=True)
            nouveau_visiteur = v
            flash(f"Nouveau visiteur enregistre ({v.code_membre}) et ajoute au suivi.", "success")

    liste_visiteurs = Membre.query.filter_by(type_membre="Visiteur").order_by(Membre.id.desc()).limit(25).all()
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
    if request.method == "POST":
        action = request.form.get("action", "add")
        if action == "delete":
            pid = request.form.get("planning_id", type=int)
            p = db.session.get(PlanningAccueil, pid)
            if p:
                db.session.delete(p)
                db.session.commit()
                flash("Affectation supprimee.", "info")
        else:
            utilisateur_id = request.form.get("utilisateur_id", type=int)
            date_str = request.form.get("date_service", "")
            poste = request.form.get("poste_accueil", "").strip()
            try:
                d_serv = date.fromisoformat(date_str)
            except ValueError:
                d_serv = None
            if not utilisateur_id or not d_serv or not poste:
                flash("Veuillez renseigner l'accueillant, la date et le poste.", "danger")
            else:
                db.session.add(PlanningAccueil(
                    utilisateur_id=utilisateur_id,
                    date_service=d_serv,
                    poste_accueil=poste,
                ))
                db.session.commit()
                flash("Planning d'accueil enregistre.", "success")
        return redirect(url_for("planning"))

    accueillants = Utilisateur.query.filter_by(actif=True).order_by(Utilisateur.nom_complet.asc()).all()
    plannings = PlanningAccueil.query.order_by(PlanningAccueil.date_service.desc(), PlanningAccueil.id.desc()).all()
    return render_template("planning.html", accueillants=accueillants, plannings=plannings, today_str=date.today().isoformat())

@app.route("/suivi", methods=["GET", "POST"])
@login_required
def suivi():
    if request.method == "POST":
        membre_id = request.form.get("membre_id", type=int)
        suivi_id = request.form.get("suivi_id", type=int)
        statut = request.form.get("statut", "A appeler")
        commentaire = request.form.get("commentaire", "").strip()

        if statut not in ("A appeler", "Appele", "Revenu", "Integre"):
            statut = "A appeler"

        if suivi_id:
            s = db.session.get(Suivi, suivi_id)
            if s:
                s.statut = statut
                s.commentaire = commentaire or s.commentaire
                s.date_suivi = datetime.utcnow()
                db.session.commit()
                flash("Suivi mis a jour.", "success")
        elif membre_id:
            db.session.add(Suivi(
                membre_id=membre_id,
                statut=statut,
                commentaire=commentaire or None,
            ))
            db.session.commit()
            flash("Nouvelle fiche de suivi ajoutee.", "success")
        return redirect(url_for("suivi"))

    suivis = Suivi.query.order_by(Suivi.date_suivi.desc(), Suivi.id.desc()).all()
    absents = absents_trois_dimanches()
    tous_membres = Membre.query.order_by(Membre.nom.asc()).all()
    return render_template("suivi.html", suivis=suivis, absents=absents, tous_membres=tous_membres)

@app.route("/rapports", methods=["GET", "POST"])
@login_required
def rapports():
    date_str = request.values.get("date", date.today().isoformat())
    try:
        date_sel = date.fromisoformat(date_str)
    except ValueError:
        date_sel = date.today()

    if request.method == "POST":
        type_culte = request.form.get("type_culte") or libelle_culte_par_date(date_sel)
        synchroniser_culte(date_sel, type_culte.strip())
        flash(f"Rapport du {date_sel.strftime('%d/%m/%Y')} enregistre / synchronise.", "success")
        return redirect(url_for("rapports", date=date_sel.isoformat()))

    culte = Culte.query.filter_by(date=date_sel).first()
    type_suggere = culte.type_culte if culte else libelle_culte_par_date(date_sel)
    compteurs = calcul_compteurs_date(date_sel)
    presences = Presence.query.filter_by(date_culte=date_sel).order_by(Presence.heure_arrivee.asc()).all()
    historique = Culte.query.order_by(Culte.date.desc()).limit(20).all()
    return render_template(
        "rapports.html",
        date_sel=date_sel,
        date_str=date_sel.isoformat(),
        culte=culte,
        type_suggere=type_suggere,
        compteurs=compteurs,
        presences=presences,
        historique=historique,
    )

@app.route("/manifest.json")
def manifest():
    return app.send_static_file("manifest.json")

@app.route("/sw.js")
def service_worker():
    resp = app.make_response(app.send_static_file("sw.js"))
    resp.headers["Content-Type"] = "application/javascript"
    resp.headers["Service-Worker-Allowed"] = "/"
    return resp

if __name__ == "__main__":
    with app.app_context():
        assurer_pasteur_par_defaut()
    app.run(debug=True, host="0.0.0.0", port=5000)


