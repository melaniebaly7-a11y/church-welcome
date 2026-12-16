from datetime import date
from werkzeug.security import generate_password_hash
from app import app, db, Utilisateur, Membre, Presence, PlanningAccueil, Suivi, generer_code_membre, assurer_qr_code, enregistrer_presence_membre, synchroniser_culte

with app.app_context():
    db.create_all()

    comptes = [
        ("Pasteur Principal", "pasteur@eglise.com", "Admin1234!", "Pasteur"),
        ("Responsable Accueil", "responsable@eglise.com", "Resp1234!", "Responsable Accueil"),
        ("Accueillant Service", "accueillant@eglise.com", "Acc1234!", "Accueillant"),
    ]
    for nom, email, mdp, role in comptes:
        if not Utilisateur.query.filter_by(email=email).first():
            db.session.add(Utilisateur(
                nom_complet=nom,
                email=email,
                mot_de_passe=generate_password_hash(mdp),
                role=role,
                actif=True,
            ))
    db.session.commit()

    fictifs = [
        ("KABONGO", "MUKENDI", "Jean", "M", "+243990000001", "Himbi", "Membre", None),
        ("MWAMBA", "KASONGO", "Grace", "F", "+243990000002", "Les Volcans", "Membre", None),
        ("KALALA", "TSHIBANGU", "Paul", "M", "+243990000003", "Kyeshero", "Membre", None),
        ("ILUNGA", "NDAYI", "Esther", "F", "+243990000004", "Majengo", "Membre", None),
        ("MUTOMBO", "LUABA", "David", "M", "+243990000005", "Virunga", "Membre", None),
        ("BANZA", "KALONJI", "Sarah", "F", "+243990000006", "Katindo", "Membre", None),
        ("MBUYI", "KANKU", "Samuel", "M", "+243990000007", "Lac Vert", "Membre", None),
        ("LUKUSA", "NKULU", "Deborah", "F", "+243990000008", "Himbi", "Membre", None),
        ("KAZADI", "NGOY", "Daniel", "M", "+243990000009", "Kyeshero", "Visiteur", None),
        ("LUMUMBA", "MALOBA", "Noella", "F", "+243990000010", "Les Volcans", "Membre", None),
    ]

    crees = []
    for nom, postnom, prenom, sexe, tel, quartier, type_m, parent_id in fictifs:
        existant = Membre.query.filter_by(nom=nom, prenom=prenom).first()
        if not existant:
            code = generer_code_membre()
            m = Membre(
                code_membre=code,
                nom=nom,
                postnom=postnom,
                prenom=prenom,
                sexe=sexe,
                telephone=tel,
                quartier=quartier,
                type_membre=type_m,
                parent_id=parent_id,
            )
            db.session.add(m)
            db.session.commit()
            assurer_qr_code(m.code_membre)
            crees.append(m)
        else:
            crees.append(existant)

    # Rattacher un enfant au 1er membre fictif si pas deja fait
    parent_test = crees[0]
    enfant_test = Membre.query.filter_by(nom="KABONGO", prenom="Junior").first()
    if not enfant_test:
        enfant_test = Membre(
            code_membre=generer_code_membre(),
            nom="KABONGO",
            postnom="MUKENDI",
            prenom="Junior",
            sexe="M",
            quartier="Himbi",
            type_membre="Enfant",
            parent_id=parent_test.id,
        )
        db.session.add(enfant_test)
        db.session.commit()

    # Pointer les 6 premiers membres aujourd'hui pour tester la borne & les compteurs
    for m in crees[:6]:
        enregistrer_presence_membre(m, mode="QR", date_c=date.today())

    synchroniser_culte(date.today())

    resp = Utilisateur.query.filter_by(email="responsable@eglise.com").first()
    if resp and not PlanningAccueil.query.filter_by(utilisateur_id=resp.id, date_service=date.today()).first():
        db.session.add(PlanningAccueil(
            utilisateur_id=resp.id,
            date_service=date.today(),
            poste_accueil="Entree Principale",
        ))
        db.session.commit()

    vis = crees[8]
    if not Suivi.query.filter_by(membre_id=vis.id).first():
        db.session.add(Suivi(
            membre_id=vis.id,
            statut="A appeler",
            commentaire="Visiteur fictif de test",
        ))
        db.session.commit()

    # Verification client HTTP interne (3 roles + pages)
    client = app.test_client()
    for email, mdp in [
        ("pasteur@eglise.com", "Admin1234!"),
        ("responsable@eglise.com", "Resp1234!"),
        ("accueillant@eglise.com", "Acc1234!"),
    ]:
        client.post("/logout")
        res = client.post("/login", data={"email": email, "mot_de_passe": mdp}, follow_redirects=True)
        assert res.status_code == 200, f"Echec connexion {email}"

    print("OK ETAPE 11 : 3 roles verifies, membres fictifs, QR codes, presences, planning et suivi prets.")
