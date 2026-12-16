from datetime import date, timedelta
from models import Membre, Presence, Suivi


def dernier_dimanche(ref_date=None):
    d = ref_date or date.today()
    offset = (d.weekday() + 1) % 7
    return d - timedelta(days=offset)


def _dimanches_passes(ref_date, nb=12):
    d0 = dernier_dimanche(ref_date)
    return [d0 - timedelta(days=7 * i) for i in range(nb)]


def _dates_jeudi_vendredi_passes(ref_date, nb_seances=6):
    """Retourne les nb_seances dernieres dates de Jeudi (3) et Vendredi (4) <= ref_date."""
    d = ref_date or date.today()
    dates = []
    cur = d
    garde = 0
    while len(dates) < nb_seances and garde < 120:
        if cur.weekday() in (3, 4):
            dates.append(cur)
        cur -= timedelta(days=1)
        garde += 1
    return dates


def analyser_absences_et_prediction(ref_date=None, nb_seances_semaine=6):
    """
    Analyse automatique basee sur Membre, Presence et Suivi :
    - Filtre strictement les membres ayant 2 ou 3 dimanches d'absence consecutifs.
    - Separe les absences des dimanches (weekday 6) et de la semaine (Jeudi 3, Vendredi 4).
    - Calcule le nombre de personnes sur suivi, les presents recents et la prediction de risque.
    """
    d_ref = ref_date or date.today()
    d0 = dernier_dimanche(d_ref)
    dimanches_recent = _dimanches_passes(d_ref, nb=12)
    seances_semaine = _dates_jeudi_vendredi_passes(d_ref, nb_seances=nb_seances_semaine)
    derniere_seance_semaine = seances_semaine[0] if seances_semaine else None

    membres = Membre.query.filter(Membre.type_membre != "Visiteur").all()
    presences = Presence.query.all()

    presences_par_membre = {}
    for p in presences:
        presences_par_membre.setdefault(p.membre_id, set()).add(p.date_culte)

    membres_en_suivi_ids = {s.membre_id for s in Suivi.query.all() if s.membre_id is not None}

    cibles_2_3_dimanches = []
    nb_2_dimanches = 0
    nb_3_dimanches = 0
    presents_dim_actuel = 0
    presents_derniere_semaine = 0

    for m in membres:
        dates_m = presences_par_membre.get(m.id, set())

        if d0 in dates_m:
            presents_dim_actuel += 1

        if derniere_seance_semaine and derniere_seance_semaine in dates_m:
            presents_derniere_semaine += 1

        # 1) Absences consecutives des dimanches jusqu'au dernier dimanche
        abs_dim = 0
        for d_dim in dimanches_recent:
            if d_dim in dates_m:
                break
            abs_dim += 1

        # 2) Absences separees sur les Jeudis et Vendredis (fenetre recente)
        abs_semaine = sum(1 for d_sem in seances_semaine if d_sem not in dates_m)
        pres_sem = len(seances_semaine) - abs_semaine

        # 3) Regularite sur les 8 derniers dimanches + seances semaine
        d8 = dimanches_recent[:8]
        pres_8_dim = sum(1 for d_dim in d8 if d_dim in dates_m)
        taux_dim = pres_8_dim / len(d8) if d8 else 0.0
        taux_sem = pres_sem / len(seances_semaine) if seances_semaine else 0.0

        # Score predictif (0 a 99 %)
        score = 15.0
        if abs_dim == 2:
            score += 35.0
        elif abs_dim == 3:
            score += 48.0

        if seances_semaine:
            score += (abs_semaine / len(seances_semaine)) * 22.0

        if taux_dim >= 0.5 and abs_dim >= 2:
            score += 10.0

        deja_suivi = m.id in membres_en_suivi_ids
        if deja_suivi:
            score -= 8.0

        proba = max(5, min(99, round(score)))
        if proba >= 70:
            niveau = "Eleve"
        elif proba >= 45:
            niveau = "Modere"
        else:
            niveau = "Faible"

        motifs = []
        if abs_dim in (2, 3):
            motifs.append(f"{abs_dim} dimanches d'absence")
        if abs_semaine > 0 and seances_semaine:
            motifs.append(f"{abs_semaine}/{len(seances_semaine)} abs. Jeu/Ven")
        if taux_dim >= 0.5:
            motifs.append("historique regulier")
        if not motifs:
            motifs.append("suivi des scans en cours")

        if abs_dim in (2, 3):
            if abs_dim == 2:
                nb_2_dimanches += 1
            elif abs_dim == 3:
                nb_3_dimanches += 1

            cibles_2_3_dimanches.append({
                "membre": m,
                "absences_dimanche": abs_dim,
                "absences_semaine": abs_semaine,
                "presences_semaine": pres_sem,
                "nb_seances_semaine": len(seances_semaine),
                "taux_dimanche_pct": round(taux_dim * 100),
                "taux_semaine_pct": round(taux_sem * 100),
                "probabilite_decrochage_pct": proba,
                "niveau_risque": niveau,
                "motif_prediction": " + ".join(motifs),
                "en_suivi": deja_suivi,
            })

    cibles_2_3_dimanches.sort(
        key=lambda item: (-item["probabilite_decrochage_pct"], -item["absences_dimanche"], -item["absences_semaine"])
    )

    return {
        "date_reference": d_ref,
        "dernier_dimanche": d0,
        "derniere_seance_semaine": derniere_seance_semaine,
        "dates_semaine_analysees": seances_semaine,
        "nb_sur_suivi": len(membres_en_suivi_ids),
        "nb_absents_2_dimanches": nb_2_dimanches,
        "nb_absents_3_dimanches": nb_3_dimanches,
        "nb_cibles_2_ou_3_dimanches": len(cibles_2_3_dimanches),
        "presents_dim_actuel": presents_dim_actuel,
        "presents_derniere_semaine": presents_derniere_semaine,
        "membres_cibles": cibles_2_3_dimanches,
    }
