#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
╔══════════════════════════════════════════════════════════════════╗
║           YOUTUBE ANALYTICS TOOL - v1.1                          ║
║   Scraping, Filtrage et Analyse de niches YouTube                ║
║   Auteur : Généré par Claude (Anthropic)                         ║
╚══════════════════════════════════════════════════════════════════╝

UTILISATION :
    python youtube_analytics.py

DÉPENDANCES (installe avec : pip install -r requirements.txt) :
    customtkinter, google-api-python-client, pandas, openpyxl
"""

# ============================================================
# SECTION 1 : IMPORTS ET DÉPENDANCES
# ============================================================
import io
from html import unescape
import json
import os
import queue
import sqlite3
from weakref import WeakSet
from contextlib import closing
from statistics import median
import time
from pathlib import Path

import httplib2
import math
import re
import threading
import urllib.request
import webbrowser
from datetime import datetime, timedelta, timezone
from tkinter import Canvas, Toplevel, filedialog, messagebox
from urllib.parse import urlencode

import customtkinter as ctk
import pandas as pd
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

# Pillow pour le chargement des miniatures (optionnel mais recommandé)
try:
    from PIL import Image, ImageTk
    PIL_DISPONIBLE = True
except ImportError:
    PIL_DISPONIBLE = False


# ============================================================
# SECTION 2 : GESTIONNAIRE DE L'API YOUTUBE
# ============================================================
class AnalyseAnnulee(Exception):
    pass


class ErreurYouTube(Exception):
    pass


class YouTubeIndisponible(ErreurYouTube):
    pass


class YouTubeAPI:
    """
    Classe responsable de tous les appels à l'API YouTube Data v3.
    Encapsule la logique d'authentification et les requêtes réseau.
    """

    def __init__(self, api_key: str, arret=None):
        """
        Initialise le client API avec la clé fournie.

        Args:
            api_key: Votre clé YouTube Data API v3
        """
        self.api_key = api_key
        self.arret = arret or threading.Event()
        self.youtube = None
        self._construire_client()

    def _construire_client(self):
        """Construit l'objet client authentifié de l'API YouTube."""
        try:
            self.youtube = build('youtube', 'v3', developerKey=self.api_key,
                                 http=httplib2.Http(timeout=15))
        except Exception:
            raise ConnectionError("Impossible d’initialiser le client YouTube.") from None

    def verifier_arret(self):
        if self.arret.is_set():
            raise AnalyseAnnulee()

    def executer(self, requete, ignorer=()):
        for tentative in range(3):
            try:
                return self._executer_une_fois(requete, ignorer)
            except YouTubeIndisponible:
                if tentative == 2:
                    raise
                self.arret.wait(2 ** tentative)
                self.verifier_arret()

    def _executer_une_fois(self, requete, ignorer):
        self.verifier_arret()
        try:
            resultat = requete.execute()
        except HttpError as erreur:
            self.verifier_arret()
            statut = erreur.resp.status
            if statut in (500, 502, 503, 504):
                raise YouTubeIndisponible(
                    f"API YouTube temporairement indisponible (HTTP {statut})."
                ) from None
            try:
                details = json.loads(erreur.content).get("error", {})
                motifs = {d.get("reason") for d in
                          details.get("errors", []) + details.get("details", [])}
            except (ValueError, TypeError, AttributeError):
                motifs = set()
            if motifs & {"keyInvalid", "keyExpired", "API_KEY_INVALID", "API_KEY_EXPIRED"}:
                message = "Clé API YouTube invalide ou expirée."
            elif motifs & {"quotaExceeded", "dailyLimitExceeded", "QUOTA_EXCEEDED"}:
                message = "Quota YouTube dépassé. Vérifiez les quotas du projet Google Cloud."
            elif motifs & set(ignorer):
                return {}
            elif statut == 403:
                message = "Accès YouTube refusé. Vérifiez les restrictions de la clé et l’activation de l’API."
            else:
                message = f"Requête YouTube refusée (HTTP {statut})."
            raise ErreurYouTube(message) from None
        except (OSError, httplib2.HttpLib2Error):
            self.verifier_arret()
            raise ConnectionError("La requête YouTube a échoué ou a expiré.") from None
        self.verifier_arret()
        return resultat

    def parcourir_recherche(self, params, maximum):
        resultats = {}
        jetons_vus = set()
        params = dict(params)
        for _ in range(math.ceil(maximum / 50)):
            self.verifier_arret()
            params["maxResults"] = min(50, maximum - len(resultats))
            page = self.executer(self.youtube.search().list(**params))
            for item in page.get("items", []):
                identifiant = item.get("id", {}).get("videoId")
                if identifiant:
                    resultats.setdefault(identifiant, item)
            jeton = page.get("nextPageToken")
            if len(resultats) >= maximum or not jeton or jeton in jetons_vus:
                break
            jetons_vus.add(jeton)
            params["pageToken"] = jeton
        return list(resultats.values())[:maximum]

    def avec_cache(self, type_stats, ids, charger):
        self.verifier_arret()
        ids = list(dict.fromkeys(ids))
        if not ids:
            return {}
        dossier = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "YouTubeAnalytics"
        cache = None
        resultats = {}
        try:
            try:
                dossier.mkdir(parents=True, exist_ok=True)
                cache = sqlite3.connect(dossier / "statistiques.sqlite3", timeout=1)
                with cache:
                    cache.execute("""CREATE TABLE IF NOT EXISTS statistiques (
                        type TEXT, id TEXT, expire REAL, valeur TEXT,
                        PRIMARY KEY (type, id))""")
                    cache.execute("DELETE FROM statistiques WHERE expire <= ?", (time.time(),))
                for i in range(0, len(ids), 50):
                    lot = ids[i:i + 50]
                    marqueurs = ",".join("?" for _ in lot)
                    for identifiant, valeur in cache.execute(
                        f"SELECT id, valeur FROM statistiques WHERE type = ? AND id IN ({marqueurs})",
                        (type_stats, *lot),
                    ):
                        resultats[identifiant] = json.loads(valeur)
            except (OSError, sqlite3.Error, ValueError):
                resultats.clear()

            manquants = [identifiant for identifiant in ids if identifiant not in resultats]
            if manquants:
                nouvelles = charger(manquants)
                resultats.update(nouvelles)
                if cache is not None:
                    try:
                        expire = time.time() + 3600
                        with cache:
                            cache.executemany(
                                "INSERT OR REPLACE INTO statistiques VALUES (?, ?, ?, ?)",
                                [(type_stats, identifiant, expire, json.dumps(valeur))
                                 for identifiant, valeur in nouvelles.items()],
                            )
                    except sqlite3.Error:
                        pass
            self.verifier_arret()
            return resultats
        finally:
            if cache is not None:
                cache.close()

    def rechercher_videos(
        self,
        mots_cles: str,
        langue: str,
        region: str,
        date_apres: str,
        max_resultats: int = 50
    ) -> list:
        """
        Recherche des vidéos YouTube selon les critères donnés.

        Args:
            mots_cles   : Termes de recherche (ex: "recette pizza maison")
            langue      : Code ISO de langue (ex: "fr", "en")
            region      : Code pays ISO (ex: "FR", "US")
            date_apres  : Date RFC 3339 – seules les vidéos publiées après cette
                          date sont retournées (ex: "2024-01-01T00:00:00Z")
            max_resultats: Nombre max de résultats à récupérer sur plusieurs pages

        Returns:
            Liste brute des items vidéo renvoyés par l'API YouTube
        """
        params = {
            'part': 'snippet',
            'q': mots_cles,
            'type': 'video',
            'publishedAfter': date_apres,
            'maxResults': min(max_resultats, 50),
            'order': 'relevance',
        }
        # N'ajouter langue/région que si renseignés (évite les erreurs API)
        if langue:
            params['relevanceLanguage'] = langue
        if region:
            params['regionCode'] = region

        return self.parcourir_recherche(params, max_resultats)

    def obtenir_statistiques_videos(self, ids_videos: list) -> dict:
        return self.avec_cache("videos_v2", ids_videos, self._charger_videos)

    def relever_vues(self, ids):
        releves = {}
        for debut in range(0, len(ids), 50):
            reponse = self.executer(self.youtube.videos().list(
                part="statistics", id=",".join(ids[debut:debut + 50])
            ))
            for item in reponse.get("items", []):
                vues = item.get("statistics", {}).get("viewCount")
                if vues is not None:
                    releves[item["id"]] = {"vues": int(vues), "vues_connues": True}
        return releves

    def _charger_videos(self, ids_videos: list) -> dict:
        """
        Récupère les statistiques détaillées pour une liste d'IDs vidéo.
        L'API accepte 50 IDs maximum par appel → on envoie par lots.

        Args:
            ids_videos: Liste d'identifiants de vidéos YouTube

        Returns:
            Dictionnaire { video_id: {vues, likes, commentaires, tags, ...} }
        """
        if not ids_videos:
            return {}

        resultats = {}

        # Traitement par lots de 50 (limite de l'API)
        for i in range(0, len(ids_videos), 50):
            lot = ids_videos[i:i + 50]
            reponse = self.executer(self.youtube.videos().list(
                part='statistics,snippet,contentDetails',
                id=','.join(lot)
            ))

            for item in reponse.get('items', []):
                stats = item.get('statistics', {})
                snippet = item.get('snippet', {})

                # Récupère la miniature de la meilleure qualité disponible
                miniatures = snippet.get('thumbnails', {})
                url_miniature = (
                    miniatures.get('maxres', {}).get('url') or
                    miniatures.get('high', {}).get('url') or
                    miniatures.get('medium', {}).get('url', '')
                )

                resultats[item['id']] = {
                    'vues': int(stats.get('viewCount', 0)),
                    'vues_connues': 'viewCount' in stats,
                    'duree': item.get('contentDetails', {}).get('duration', ''),
                    'likes': int(stats.get('likeCount', 0)),
                    'commentaires': int(stats.get('commentCount', 0)),
                    'tags': snippet.get('tags', []),
                    'description': snippet.get('description', ''),
                    'date_publication': snippet.get('publishedAt', ''),
                    'id_chaine': snippet.get('channelId', ''),
                    'miniature': url_miniature,
                }


        return resultats

    def obtenir_statistiques_chaines(self, ids_chaines: list) -> dict:
        return self.avec_cache("chaines_v2", ids_chaines, self._charger_chaines)

    def _charger_chaines(self, ids_chaines: list) -> dict:
        """
        Récupère les statistiques des chaînes YouTube (abonnés, nom, etc.).

        Args:
            ids_chaines: Liste d'IDs de chaînes

        Returns:
            Dictionnaire { channel_id: {abonnes, nom_chaine, total_vues} }
        """
        if not ids_chaines:
            return {}

        resultats = {}
        ids_uniques = list(set(ids_chaines))  # Dédoublonner pour économiser le quota

        for i in range(0, len(ids_uniques), 50):
            lot = ids_uniques[i:i + 50]
            reponse = self.executer(self.youtube.channels().list(
                part='statistics,snippet,contentDetails',
                id=','.join(lot)
            ))

            for item in reponse.get('items', []):
                stats = item.get('statistics', {})
                snippet = item.get('snippet', {})

                # Certaines chaînes masquent leur nombre d'abonnés
                if stats.get('hiddenSubscriberCount', False):
                    abonnes = -1  # -1 = valeur inconnue (abonnés masqués)
                else:
                    abonnes = int(stats.get('subscriberCount', -1))

                resultats[item['id']] = {
                    'abonnes': abonnes,
                    'nom_chaine': snippet.get('title', 'Inconnu'),
                    'uploads': item.get('contentDetails', {}).get('relatedPlaylists', {}).get('uploads'),
                    'total_vues': int(stats.get('viewCount', 0)),
                }


        return resultats

    def historique_chaine(self, playlist):
        if not playlist:
            return {}
        reponse = self.executer(self.youtube.playlistItems().list(
            part="contentDetails", playlistId=playlist, maxResults=50
        ), ignorer=("playlistNotFound", "playlistItemsNotAccessible"))
        ids = [item.get("contentDetails", {}).get("videoId") for item in reponse.get("items", [])]
        return self.obtenir_statistiques_videos([identifiant for identifiant in ids if identifiant])

    # ── Mots-clés qui indiquent du contenu musical à exclure ────────
    BLACKLIST_MUSIQUE = {
        'lyrics', 'lyric', 'official video', 'official audio', 'music video',
        ' mv', 'feat.', ' ft.', '(prod.', 'instrumental', 'karaoke',
        'remix', 'clip officiel', 'paroles', 'letra', 'official song',
        'audio oficial', 'visualizer', 'topic', '(live)', 'live performance',
        'music:', 'records', 'vevo',
    }

    # ── Requêtes larges par thématique pour scanner les niches ───────
    # Chaque requête cible une niche différente, sans être trop précise
    # → Permet de trouver des vidéos qui "buzzent" organiquement
    SEED_QUERIES_NICHES = [
        # DIY & création
        "how to make", "diy project", "tutorial beginner",
        # Cuisine & nutrition
        "recipe easy", "cooking at home", "meal prep",
        # Santé & bien-être
        "workout routine", "health tips", "meditation guide",
        # Finance personnelle
        "money saving", "investing beginners", "side hustle",
        # Technologie & informatique
        "tech tips", "software tutorial", "coding for beginners",
        # Nature & animaux
        "wildlife caught", "animals reaction", "nature timelapse",
        # Sport & fitness
        "fitness challenge", "sport training", "home workout",
        # Éducation & développement personnel
        "life skill", "productivity tips", "study technique",
        # Voyage & aventure
        "travel vlog", "hidden place", "solo adventure",
        # Humour & divertissement (non-musical)
        "funny compilation", "comedy sketch", "fails moments",
        # Science & curiosités
        "science experiment", "mind blowing fact", "how does it work",
        # Animaux domestiques
        "cute dog", "cute cat", "pet funny",
        # Business & entrepreneuriat
        "entrepreneur story", "small business", "passive income",
        # Art & artisanat
        "art tutorial", "drawing beginner", "craft project",
        # Enfants & famille
        "kids activity", "parenting tip", "family challenge",
    ]

    def scanner_niches_organiques(
        self,
        langue: str,
        region: str,
        date_apres: str,
        categorie_id: str = '',
        callback_progression=None,
        callback_avertissement=None
    ) -> list:
        """
        Moteur de découverte de niches organiques — nouvelle stratégie v1.2.

        STRATÉGIE :
          Au lieu de `mostPopular` (qui donne les vidéos déjà ultra-virales
          de grosses chaînes), on utilise `search.list` avec des requêtes
          thématiques larges, triées par nombre de vues.

          Résultat : on trouve des vidéos qui ont buzzé MALGRÉ une petite
          chaîne — c'est exactement l'indicateur d'une niche sous-exploitée.

          Plan de requête :
            • Catégorie spécifique : 1 requête × 50 résultats = 50 candidats
            • Toutes catégories   : N requêtes larges (SEED_QUERIES_NICHES)
                                    × 50 résultats ≈ 750 candidats
            • Coût API total : environ 1500–2000 unités (quota 10 000/jour)

        Args:
            langue             : Code ISO de langue (ex: "en")
            region             : Code pays ISO (ex: "US")
            date_apres         : Date RFC 3339 (ne cherche que les vidéos récentes)
            categorie_id       : ID catégorie YouTube ('' = toutes niches)
            callback_progression: Fonction(message, ratio) pour mise à jour UI

        Returns:
            Liste de dict {'id': {'videoId': ...}, 'snippet': {...}}
            SANS les contenus musicaux (filtrés par blacklist de titres)
        """
        ids_vus = set()
        resultats = []
        echecs_consecutifs = 0
        derniere_indisponibilite = None

        def _est_contenu_musical(titre: str) -> bool:
            """Retourne True si le titre ressemble à du contenu musical."""
            titre_lower = titre.lower()
            return any(mot in titre_lower for mot in self.BLACKLIST_MUSIQUE)

        def _search_et_collecter(query: str, cat_id: str = ''):
            nonlocal echecs_consecutifs, derniere_indisponibilite
            """Lance une recherche et ajoute les résultats non-musicaux."""
            params = {
                'part': 'snippet',
                'q': query,
                'type': 'video',
                'order': 'viewCount',       # Trier par vues = on trouve les buzz
                'publishedAfter': date_apres,
                'maxResults': 50,
            }
            if langue:
                params['relevanceLanguage'] = langue
            if region:
                params['regionCode'] = region
            if cat_id:
                params['videoCategoryId'] = cat_id

            try:
                items = self.parcourir_recherche(params, 50)
            except YouTubeIndisponible as erreur:
                echecs_consecutifs += 1
                derniere_indisponibilite = erreur
                if callback_avertissement:
                    callback_avertissement(f"⚠️ Requête « {query or 'catégorie'} » ignorée : {erreur}")
                return
            echecs_consecutifs = 0
            for item in items:
                vid_id = item.get('id', {}).get('videoId')
                if not vid_id or vid_id in ids_vus:
                    continue
                titre = item.get('snippet', {}).get('title', '')
                if _est_contenu_musical(titre):
                    continue  # Exclure clips/chansons
                ids_vus.add(vid_id)
                resultats.append({
                    'id': {'videoId': vid_id},
                    'snippet': item['snippet'],
                })

        if categorie_id:
            # ── MODE CATÉGORIE SPÉCIFIQUE ─────────────────────────────
            # 3 requêtes différentes pour couvrir la catégorie
            queries_cat = ["", "trending", "viral"]
            total = len(queries_cat)
            for idx, q in enumerate(queries_cat):
                if callback_progression:
                    callback_progression(
                        f"🔭  Scan catégorie — requête {idx+1}/{total}...",
                        0.08 + (idx / total) * 0.22
                    )
                _search_et_collecter(q, cat_id=categorie_id)
                if echecs_consecutifs >= 3:
                    break
        else:
            # ── MODE TOUTES NICHES ────────────────────────────────────
            # On balaie toutes les SEED_QUERIES pour couvrir un max de niches
            queries = self.SEED_QUERIES_NICHES
            total = len(queries)
            for idx, query in enumerate(queries):
                if callback_progression:
                    callback_progression(
                        f"🔭  Niche {idx+1}/{total} : « {query} »...",
                        0.05 + (idx / total) * 0.30
                    )
                _search_et_collecter(query)
                if echecs_consecutifs >= 3:
                    break

        if derniere_indisponibilite:
            if not resultats:
                raise derniere_indisponibilite
            if callback_avertissement:
                callback_avertissement("⚠️ Scan partiel : les vidéos déjà collectées seront analysées.")
        return resultats

    def obtenir_questions_sans_reponse(
        self,
        video_id: str,
        id_auteur_chaine: str,
        max_commentaires: int = 100
    ) -> list:
        """
        Extrait les 5 questions des spectateurs sans réponse de l'auteur.

        Méthode :
            1. Récupère les fils de commentaires (thread parent + réponses)
            2. Filtre les commentaires contenant "?"
            3. Vérifie si l'auteur de la chaîne a répondu dans le fil
            4. Retourne les 5 questions non répondues les plus likées

        Args:
            video_id          : ID de la vidéo à analyser
            id_auteur_chaine  : Channel ID de l'auteur (pour détecter ses réponses)
            max_commentaires  : Nombre maximum de commentaires à analyser

        Returns:
            Liste de strings (questions sans réponse), au maximum 5
        """
        questions_sans_reponse = []

        reponse = self.executer(self.youtube.commentThreads().list(
            part='snippet,replies',
            videoId=video_id,
            maxResults=min(max_commentaires, 100),
            order='relevance'
        ), ignorer=("commentsDisabled", "videoNotFound"))

        for item in reponse.get('items', []):
            commentaire_top = item['snippet']['topLevelComment']['snippet']
            texte = commentaire_top.get('textDisplay', '')
            likes = commentaire_top.get('likeCount', 0)

            # On ne garde que les commentaires avec un "?" (probable question)
            if '?' not in texte:
                continue

            # Vérifie si l'auteur de la vidéo a répondu dans ce fil
            auteur_a_repondu = False
            replies = item.get('replies', {}).get('comments', [])
            for reponse_item in replies:
                auteur_reply = reponse_item['snippet'].get(
                    'authorChannelId', {}
                ).get('value', '')
                if auteur_reply == id_auteur_chaine:
                    auteur_a_repondu = True
                    break

            if not auteur_a_repondu:
                # Nettoyer les balises HTML basiques
                texte_propre = re.sub(r'<[^>]+>', '', texte)
                texte_propre = texte_propre.replace('&amp;', '&').replace('&#39;', "'")
                questions_sans_reponse.append({
                    'question': texte_propre[:250],
                    'likes': likes
                })


        # Trier par popularité (likes) et retourner les 5 meilleures
        questions_triees = sorted(
            questions_sans_reponse, key=lambda x: x['likes'], reverse=True
        )
        return [q['question'] for q in questions_triees[:5]]


# ============================================================
# SECTION 3 : MOTEUR D'ANALYSE ET DE CALCUL
# ============================================================
class AnalyseurDonnees:
    """
    Classe responsable du traitement, des calculs et de l'analyse des données.
    Contient les formules de scoring, de concurrence et de filtrage.
    """

    # Correspondance entre les libellés UI et les durées
    PERIODES = {
        "Aujourd'hui":       timedelta(days=1),
        "7 derniers jours":  timedelta(days=7),
        "30 derniers jours": timedelta(days=30),
        "60 derniers jours": timedelta(days=60),
        "90 derniers jours": timedelta(days=90),
    }

    @classmethod
    def calculer_date_apres(cls, periode: str) -> str:
        """
        Convertit un libellé de période en date RFC 3339 pour l'API YouTube.

        Args:
            periode: Ex "30 derniers jours"

        Returns:
            Date au format "2024-01-01T00:00:00Z"
        """
        maintenant = datetime.now(timezone.utc)
        delta = cls.PERIODES.get(periode, timedelta(days=30))
        date_apres = maintenant - delta
        return date_apres.strftime('%Y-%m-%dT%H:%M:%SZ')

    @staticmethod
    def calculer_score_potentiel(vues: int, abonnes: int, date_publication: str) -> float:
        """
        Calcule un score de potentiel pour une vidéo (0 à 100).

        Formule :
            ratio_base = vues / abonnés
            facteur_récence = 1 + (1 - jours_écoulés/90), clamped à [0,1]
            score_brut = ratio_base × (1 + facteur_récence)
            score_final = log(1 + score_brut) × 20, clamped à 100

        Interprétation :
            - Score élevé = la vidéo surperforme vs. la taille de la chaîne
            - Les vidéos récentes sont bonifiées (contenu "chaud")

        Args:
            vues              : Nombre de vues de la vidéo
            abonnes           : Nombre d'abonnés de la chaîne
            date_publication  : Date ISO 8601 de publication

        Returns:
            Score entre 0.0 et 100.0
        """
        if abonnes <= 0 or vues <= 0:
            return 0.0

        # Ratio vues / abonnés (ex: 2.5 = la vidéo a 2.5× plus de vues que d'abonnés)
        ratio = vues / abonnes

        # Calcul du facteur de récence (0 = 90+ jours, 1 = aujourd'hui)
        try:
            date_pub = datetime.fromisoformat(date_publication.replace('Z', '+00:00'))
            jours_ecoules = (datetime.now(timezone.utc) - date_pub).days
            facteur_recence = max(0.0, 1.0 - (jours_ecoules / 90.0))
        except (ValueError, AttributeError):
            facteur_recence = 0.5  # Valeur neutre si la date est invalide

        # Score brut avec bonus de récence
        score_brut = ratio * (1.0 + facteur_recence)

        # Normalisation logarithmique (évite les valeurs extrêmes)
        score_final = min(100.0, math.log1p(score_brut) * 20.0)

        return round(score_final, 2)

    @staticmethod
    def analyser_concurrence(liste_abonnes: list) -> str:
        """
        Évalue la compétitivité d'une niche selon la taille des chaînes trouvées.

        Logique :
            - 🔴 Forte   : ≥ 50% des chaînes ont > 50 000 abonnés
            - 🟡 Moyenne : entre les deux
            - 🟢 Faible  : ≥ 50% des chaînes ont < 10 000 abonnés

        Args:
            liste_abonnes: Liste du nombre d'abonnés de chaque chaîne trouvée

        Returns:
            '🔴 Forte', '🟡 Moyenne', ou '🟢 Faible'
        """
        # Ignorer les valeurs inconnues (-1 = abonnés masqués) et les zéros
        valides = [a for a in liste_abonnes if a > 0]

        if not valides:
            return "⚪ Inconnue"

        total = len(valides)
        pct_grosses = sum(1 for a in valides if a > 50_000) / total
        pct_petites = sum(1 for a in valides if a < 10_000) / total

        if pct_grosses >= 0.5:
            return "🔴 Forte"
        if pct_petites >= 0.5:
            return "🟢 Faible"
        return "🟡 Moyenne"

    @staticmethod
    def correspond_bornes(valeur, minimum, maximum, combinaison):
        if minimum is None and maximum is None:
            return True
        if valeur < 0:
            return False
        conditions = []
        if minimum is not None:
            conditions.append(valeur >= minimum)
        if maximum is not None:
            conditions.append(valeur < maximum)
        return all(conditions) if combinaison == "ET" else any(conditions)


# ============================================================
# SECTION 4 : GESTIONNAIRE D'EXPORTATION
# ============================================================
class GestionnaireExport:
    """
    Classe responsable de l'exportation des données en CSV ou XLSX.
    """

    @staticmethod
    def exporter_csv(df: pd.DataFrame, chemin: str) -> None:
        """
        Exporte le DataFrame en CSV compatible Excel et Google Sheets.
        L'encodage utf-8-sig inclut le BOM (Byte Order Mark) pour qu'Excel
        affiche correctement les caractères spéciaux (accents, émojis, etc.)

        Args:
            df    : DataFrame à exporter
            chemin: Chemin complet du fichier de destination
        """
        try:
            df.to_csv(chemin, index=False, encoding='utf-8-sig')
        except Exception as e:
            raise IOError(f"Erreur lors de l'exportation CSV : {e}")

    @staticmethod
    def exporter_xlsx(df: pd.DataFrame, chemin: str) -> None:
        """
        Exporte le DataFrame en fichier Excel (.xlsx) avec mise en forme
        automatique de la largeur des colonnes.

        Args:
            df    : DataFrame à exporter
            chemin: Chemin complet du fichier de destination
        """
        try:
            with pd.ExcelWriter(chemin, engine='openpyxl') as writer:
                df.to_excel(writer, index=False, sheet_name='Analyse YouTube')

                # Ajustement automatique de la largeur des colonnes
                feuille = writer.sheets['Analyse YouTube']
                for colonne in feuille.columns:
                    entete = str(colonne[0].value) if colonne[0].value else ''
                    max_largeur = len(entete)
                    for cellule in colonne[1:]:
                        if cellule.value:
                            max_largeur = max(max_largeur, len(str(cellule.value)))
                    # Limiter à 60 caractères pour éviter des colonnes trop larges
                    feuille.column_dimensions[
                        colonne[0].column_letter
                    ].width = min(max_largeur + 2, 60)

        except Exception as e:
            raise IOError(f"Erreur lors de l'exportation XLSX : {e}")


# ============================================================
# SECTION 5 : INTERFACE GRAPHIQUE (GUI)
# ============================================================
def age_video(publication, instant=None):
    try:
        date = datetime.fromisoformat(publication.replace("Z", "+00:00"))
        return max(0, ((instant or datetime.now(timezone.utc)) - date).total_seconds() / 86400)
    except (ValueError, TypeError, AttributeError):
        return None


def format_video(duree):
    resultat = re.fullmatch(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", duree)
    if not resultat:
        return "Inconnu"
    heures, minutes, secondes = (int(g or 0) for g in resultat.groups())
    total = heures * 3600 + minutes * 60 + secondes
    return "Court (≤ 3 min)" if 0 < total <= 180 else "Long (> 3 min)" if total > 180 else "Inconnu"


def note_outlier(ratio):
    if pd.isna(ratio):
        return None
    if ratio >= 10:
        return 10.0
    return min(9.9, round(10 * math.log10(max(1, ratio)), 1))


def mesurer_outlier(identifiant, stats, historique):
    format_cible = format_video(stats.get("duree", ""))
    reference = [
        video["vues"] for autre_id, video in sorted(
            historique.items(), key=lambda item: item[1].get("date_publication", ""), reverse=True)
        if autre_id != identifiant and format_cible != "Inconnu"
        and video.get("vues_connues") and format_video(video.get("duree", "")) == format_cible
    ][:20]
    base = median(reference) if reference else 0
    ratio = round(stats["vues"] / base, 2) if len(reference) >= 10 and base and stats.get("vues_connues") else None
    return ratio, base, len(reference)


class SuiviLocal:
    def __init__(self):
        self.dossier = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "YouTubeAnalytics"
        self.dossier.mkdir(parents=True, exist_ok=True)
        with closing(self.ouvrir()) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS analyses (
                    id INTEGER PRIMARY KEY, date TEXT, titre TEXT, donnees TEXT);
                CREATE TABLE IF NOT EXISTS suivies (id TEXT PRIMARY KEY, donnees TEXT);
                CREATE TABLE IF NOT EXISTS releves (
                    id TEXT, instant REAL, vues INTEGER, PRIMARY KEY(id, instant));
                CREATE TABLE IF NOT EXISTS favoris (
                    type TEXT, id TEXT, donnees TEXT, ajoute REAL, PRIMARY KEY(type, id));
            """)

    def enregistrer_favori(self, type_favori, identifiant, donnees):
        with closing(self.ouvrir()) as db, db:
            db.execute("""INSERT INTO favoris VALUES (?, ?, ?, ?)
                          ON CONFLICT(type, id) DO UPDATE SET donnees=excluded.donnees""",
                       (type_favori, identifiant, json.dumps(donnees, ensure_ascii=False), time.time()))

    def favoris(self, type_favori):
        with closing(self.ouvrir()) as db:
            return [(i, json.loads(donnees)) for i, donnees in db.execute(
                "SELECT id, donnees FROM favoris WHERE type=? ORDER BY ajoute DESC", (type_favori,)
            )]

    def retirer_favori(self, type_favori, identifiant):
        with closing(self.ouvrir()) as db, db:
            db.execute("DELETE FROM favoris WHERE type=? AND id=?", (type_favori, identifiant))

    def est_favori(self, type_favori, identifiant):
        with closing(self.ouvrir()) as db:
            return db.execute("SELECT 1 FROM favoris WHERE type=? AND id=?",
                              (type_favori, identifiant)).fetchone() is not None

    def ouvrir(self):
        return sqlite3.connect(self.dossier / "suivi.sqlite3", timeout=5)

    def enregistrer_analyse(self, titre, lignes):
        date = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with closing(self.ouvrir()) as db, db:
            db.execute("INSERT INTO analyses(date,titre,donnees) VALUES (?,?,?)",
                       (date, titre, json.dumps(lignes, ensure_ascii=False)))

    def analyses(self):
        with closing(self.ouvrir()) as db:
            return db.execute("SELECT id,date,titre FROM analyses ORDER BY id DESC").fetchall()

    def charger(self, identifiant):
        with closing(self.ouvrir()) as db:
            return json.loads(db.execute("SELECT donnees FROM analyses WHERE id=?",
                                         (identifiant,)).fetchone()[0])

    def suivre(self, identifiant, ligne):
        with closing(self.ouvrir()) as db, db:
            ajout = db.execute("INSERT OR IGNORE INTO suivies VALUES (?,?)",
                               (identifiant, json.dumps(ligne, ensure_ascii=False)))
            if ajout.rowcount and ligne.get("Vues") is not None:
                db.execute(
                    "INSERT INTO releves SELECT ?,?,? WHERE NOT EXISTS (SELECT 1 FROM releves WHERE id=?)",
                    (identifiant, time.time(), int(ligne["Vues"]), identifiant),
                )

    def suivies(self):
        with closing(self.ouvrir()) as db:
            return [(i, json.loads(ligne)) for i, ligne in db.execute("SELECT * FROM suivies")]

    def enregistrer_releves(self, stats, instant):
        with closing(self.ouvrir()) as db, db:
            db.executemany("INSERT INTO releves VALUES (?,?,?)",
                           [(i, instant, v["vues"]) for i, v in stats.items() if v.get("vues_connues")])

    def releves(self, identifiant):
        with closing(self.ouvrir()) as db:
            return db.execute("SELECT instant,vues FROM releves WHERE id=? ORDER BY instant",
                              (identifiant,)).fetchall()

    def retirer(self, identifiant):
        with closing(self.ouvrir()) as db, db:
            db.execute("DELETE FROM suivies WHERE id=?", (identifiant,))


class YouTubeAnalyzerApp(ctk.CTk):
    """
    Application principale avec interface graphique CustomTkinter.
    Design sombre, moderne et intuitif.

    Architecture :
        - Colonne gauche  : Panneau de paramètres (clé API, recherche, filtres)
        - Colonne droite  : Zone d'affichage des résultats (texte formaté)
        - Barre du bas    : Statut et barre de progression
    """

    def __init__(self):
        super().__init__()

        # ── Configuration de la fenêtre principale ─────────────────────
        self.title("🎬 YouTube Analytics Tool v1.2")
        self.geometry("1280x820")
        self.minsize(1000, 650)

        # Thème global : sombre avec accent bleu
        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")

        # ── État interne de l'application ──────────────────────────────
        self.df_resultats = None        # DataFrame des derniers résultats
        self.suivi = SuiviLocal()
        self.cartes_suivi_ouvertes = set()
        self.etoiles_favoris = WeakSet()
        self.plus_favoris = WeakSet()
        self.operation_suivi = False
        self.analyse_en_cours = False
        self.arret_analyse = threading.Event()
        self.messages_interface = queue.Queue()
        self.after(40, self._traiter_messages_interface)

        # ── Construction de l'interface ────────────────────────────────
        self._creer_interface()
        analyses = self.suivi.analyses()
        if analyses:
            self._restaurer_analyse(analyses[0][0])

    # ─────────────────────────────────────────────────────────────────
    # CONSTRUCTION DE L'INTERFACE
    # ─────────────────────────────────────────────────────────────────

    def _creer_interface(self):
        """Point d'entrée pour la construction de tous les widgets."""

        # Grille principale : 2 colonnes (gauche fixe, droite extensible)
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)

        # Panneau gauche (paramètres) — scrollable si contenu dépasse la fenêtre
        self.frame_params = ctk.CTkScrollableFrame(
            self, width=355, corner_radius=0,
            scrollbar_button_color="#333", scrollbar_button_hover_color="#555"
        )
        self.frame_params.grid(row=0, column=0, sticky="nsew")
        self.frame_params._scrollbar.configure(width=8)

        # Panneau droit (résultats)
        onglets = self.onglets_principaux = ctk.CTkTabview(self, anchor="nw")
        onglets.grid(row=0, column=1, sticky="nsew", padx=12, pady=12)
        self.frame_resultats = onglets.add("Résultats")
        self.frame_suivi = onglets.add("Suivi")
        self.frame_favoris = onglets.add("Favoris")
        self.frame_resultats.grid_columnconfigure(0, weight=1)
        self.frame_resultats.grid_rowconfigure(2, weight=1)

        self._creer_panneau_params()
        self._creer_panneau_resultats()
        self._creer_panneau_suivi()
        self._creer_panneau_favoris()

    def _creer_panneau_favoris(self):
        onglets = ctk.CTkTabview(self.frame_favoris, anchor="nw")
        onglets.pack(fill="both", expand=True)
        self.listes_favoris = {}
        for type_favori, nom in (("video", "Vidéos favorites"), ("chaine", "Chaînes favorites")):
            panneau = onglets.add(nom)
            liste = ctk.CTkScrollableFrame(panneau)
            liste.pack(fill="both", expand=True)
            self.listes_favoris[type_favori] = liste
            self._afficher_favoris(type_favori)

    def _afficher_favoris(self, type_favori):
        liste = self.listes_favoris[type_favori]
        for enfant in liste.winfo_children():
            enfant.destroy()
        favoris = self.suivi.favoris(type_favori)
        liste.grid_columnconfigure(0, weight=1)
        if not favoris:
            ctk.CTkLabel(liste, text="Aucun favori enregistré.").grid(row=0, column=0, pady=18)
        archives = None
        for index, (identifiant, donnees) in enumerate(favoris):
            retirer = lambda i=identifiant: self._retirer_favori(type_favori, i)
            if type_favori == "video":
                self._creer_carte_video(liste, pd.Series(donnees), index, retirer=retirer)
                continue

            video = donnees.get("Vidéo associée")
            if not video:
                if archives is None:
                    archives = []
                    for analyse, _, _ in self.suivi.analyses():
                        archives.extend(self.suivi.charger(analyse))
                video = next((ligne for ligne in archives
                              if ligne.get("ID chaîne") == identifiant), None)
                if not video:
                    video = next((ligne for ligne in archives
                                  if ligne.get("Chaîne") == donnees["Titre"]
                                  and (identifiant.startswith("nom:") or not ligne.get("ID chaîne"))), None)
            if video:
                self._creer_carte_video(liste, pd.Series(video), index, retirer=retirer,
                                        chaine_favorite=donnees)
            else:
                bloc = ctk.CTkFrame(liste, corner_radius=12, fg_color="#0f0f18")
                bloc.grid(row=index, column=0, sticky="ew", padx=8, pady=6)
                abonnes = donnees.get("Abonnés")
                detail = f"{abonnes:,} abonnés".replace(",", " ") if isinstance(abonnes, int) and abonnes >= 0 else "Abonnés inconnus"
                entete = ctk.CTkFrame(bloc, fg_color="transparent")
                entete.pack(fill="x", padx=10, pady=5)
                self._creer_croix_retrait(entete, retirer, "Retirer des favoris").pack(side="right", anchor="n")
                ctk.CTkLabel(entete, text=f"{donnees['Titre']} · {detail}",
                             font=ctk.CTkFont(size=15, weight="bold")).pack(side="left", padx=4)
                actions = ctk.CTkFrame(bloc, fg_color="transparent")
                actions.pack(anchor="w", padx=10, pady=(0, 8))
                ctk.CTkButton(actions, text="Ouvrir la chaîne",
                              command=lambda url=donnees["URL"]: webbrowser.open(url)).pack(side="left", padx=4)

    def _creer_croix_retrait(self, parent, action, aide):
        croix = ctk.CTkButton(
            parent, text="×", command=action, width=29, height=29,
            fg_color="transparent", hover_color="#563139", text_color="#FF626D",
            font=ctk.CTkFont(size=22, weight="bold")
        )
        self._info_bulle(croix, aide)
        return croix

    def _retirer_favori(self, type_favori, identifiant):
        self.suivi.retirer_favori(type_favori, identifiant)
        self._actualiser_boutons_favoris(type_favori, identifiant, False)
        self._afficher_favoris(type_favori)

    def _actualiser_boutons_favoris(self, type_favori, identifiant, favorite):
        boutons = self.etoiles_favoris if type_favori == "video" else self.plus_favoris
        for bouton in boutons:
            if bouton.id_favori == identifiant and bouton.winfo_exists():
                if type_favori == "video":
                    bouton.configure(text="★" if favorite else "☆")
                else:
                    bouton.configure(fg_color="#235F32" if favorite else "transparent")

    @staticmethod
    def _identifiant_chaine(ligne):
        return ligne.get("ID chaîne") or f"nom:{(ligne.get('Chaîne') or 'Chaîne YouTube').casefold()}"

    def _ajouter_favori(self, type_favori, ligne):
        if type_favori == "video":
            identifiant = ligne["URL"].split("v=", 1)[-1]
            donnees = ligne
        else:
            nom = ligne.get("Chaîne") or "Chaîne YouTube"
            id_chaine = ligne.get("ID chaîne")
            identifiant = self._identifiant_chaine(ligne)
            url = f"https://www.youtube.com/channel/{id_chaine}" if id_chaine else (
                "https://www.youtube.com/results?" + urlencode({"search_query": nom, "sp": "EgIQAg=="})
            )
            donnees = {"Titre": nom, "URL": url, "Abonnés": ligne.get("Abonnés", -1),
                       "Vidéo associée": ligne}
        self.suivi.enregistrer_favori(type_favori, identifiant, donnees)
        self._actualiser_boutons_favoris(type_favori, identifiant, True)
        self._afficher_favoris(type_favori)
        self.label_statut.configure(text="Vidéo ajoutée aux favoris." if type_favori == "video"
                                    else "Chaîne ajoutée aux favoris.")

    def _info_bulle(self, widget, texte):
        fenetre = None

        def fermer(event=None):
            nonlocal fenetre
            if fenetre is not None:
                fenetre.destroy()
                fenetre = None

        def ouvrir(event):
            nonlocal fenetre
            if fenetre is not None:
                return
            fenetre = Toplevel(widget)
            fenetre.overrideredirect(True)
            fenetre.geometry(f"+{widget.winfo_rootx()}+{widget.winfo_rooty() + widget.winfo_height() + 4}")
            ctk.CTkLabel(fenetre, text=texte, fg_color="#341919", text_color="#FFF2F2",
                         wraplength=320, justify="left", padx=10, pady=7).pack()

        widget.bind("<Enter>", ouvrir, add="+")
        widget.bind("<Leave>", fermer, add="+")
        widget.bind("<Destroy>", fermer, add="+")

    def _creer_panneau_suivi(self):
        parent = self.frame_suivi
        parent.grid_columnconfigure(0, weight=1)
        parent.grid_rowconfigure(3, weight=1)
        archives = ctk.CTkFrame(parent, fg_color="transparent")
        archives.grid(row=0, column=0, sticky="w", padx=12, pady=8)
        ctk.CTkLabel(archives, text="Analyses enregistrées").pack(side="left", padx=(0, 8))
        self.menu_analyses = ctk.CTkOptionMenu(archives, values=["Aucune analyse"],
            command=lambda choix: self._restaurer_analyse(self.choix_analyses[choix], basculer=True)
            if choix in self.choix_analyses else None, width=360)
        self.menu_analyses.pack(side="left")
        self.btn_relever = ctk.CTkButton(parent, text="Actualiser toutes les vues",
                                        command=self._relever_vues)
        self.btn_relever.grid(row=1, column=0, sticky="w", padx=12)
        self.label_suivi = ctk.CTkLabel(parent, text="Ajoutez des vidéos depuis les résultats.")
        self.label_suivi.grid(row=2, column=0, sticky="w", padx=12, pady=8)
        self.liste_suivi = ctk.CTkScrollableFrame(parent)
        self.liste_suivi.grid(row=3, column=0, sticky="nsew")
        self._actualiser_archives()
        self._afficher_suivi()

    def _actualiser_archives(self):
        self.choix_analyses = {
            f"#{i} · {date} · {titre[:35]}": i for i, date, titre in self.suivi.analyses()
        }
        choix = list(self.choix_analyses) or ["Aucune analyse"]
        self.menu_analyses.configure(values=choix)
        self.menu_analyses.set(choix[0])

    def _restaurer_analyse(self, identifiant, *, basculer=False):
        if self.analyse_en_cours:
            self.label_suivi.configure(text="Une analyse est en cours.")
            return
        df = pd.DataFrame(self.suivi.charger(identifiant))
        if not df.empty:
            self._afficher_resultats_cartes(df, df.iloc[0].get("Concurrence", ""))
            self.df_resultats = df
            self.label_statut.configure(text="Analyse restaurée depuis l’historique.")
            self.label_suivi.configure(text="Analyse restaurée dans l’onglet Résultats.")
            if basculer:
                self.onglets_principaux.set("Résultats")

    def _suivre_video(self, ligne):
        identifiant = ligne["URL"].split("v=", 1)[-1]
        self.suivi.suivre(identifiant, ligne)
        self.label_suivi.configure(text="Vidéo suivie. Actualisez pour ajouter un relevé.")
        self._afficher_suivi()

    def _retirer_video(self, identifiant):
        self.suivi.retirer(identifiant)
        self.cartes_suivi_ouvertes.discard(identifiant)
        self._afficher_suivi()

    def _afficher_suivi(self):
        for enfant in self.liste_suivi.winfo_children():
            enfant.destroy()
        self.liste_suivi.grid_columnconfigure(0, weight=1)
        suivies = self.suivi.suivies()
        self.btn_relever.configure(state="normal" if suivies else "disabled")
        if not suivies:
            ctk.CTkLabel(self.liste_suivi, text="Aucune vidéo suivie.").grid(row=0, column=0, pady=18)
        for index, (identifiant, ligne) in enumerate(suivies):
            self._creer_ligne_suivi(identifiant, ligne, index)

    def _creer_ligne_suivi(self, identifiant, ligne, index):
        conteneur = ctk.CTkFrame(self.liste_suivi, fg_color="#0f0f18", corner_radius=9)
        conteneur.grid(row=index, column=0, sticky="ew", padx=8, pady=4)
        entete = ctk.CTkFrame(conteneur, fg_color="transparent")
        entete.pack(fill="x", padx=8, pady=5)
        miniature = ctk.CTkLabel(entete, text="▶", width=80, height=45, fg_color="#222537")
        miniature.pack(side="left")
        url_image = ligne.get("Miniature URL")
        if url_image and PIL_DISPONIBLE:
            threading.Thread(target=self._charger_miniature_async,
                             args=(miniature, url_image, 80, 45), daemon=True).start()
        miniature.bind("<Button-1>", lambda event: webbrowser.open(ligne["URL"]))
        self._creer_etoile_video(entete, identifiant, ligne).pack(side="left", padx=6)
        self._creer_croix_retrait(
            entete, lambda: self._retirer_video(identifiant), "Retirer du suivi"
        ).pack(side="right", anchor="n", padx=(5, 0))
        bouton = ctk.CTkButton(entete, text="+", width=30, height=30)
        bouton.pack(side="right")
        titre = ctk.CTkLabel(entete, text=ligne["Titre"], anchor="w", justify="left",
                             wraplength=360, font=ctk.CTkFont(size=13, weight="bold"))
        titre.pack(side="left", fill="x", expand=True, padx=(0, 6))
        details = None

        def ouvrir():
            nonlocal details
            if details is None:
                details = ctk.CTkFrame(conteneur, fg_color="transparent")
                details.grid_columnconfigure(0, weight=1)
                self._creer_details_suivi(details, identifiant, ligne)
            details.pack(fill="x")
            bouton.configure(text="−")

        def basculer():
            if identifiant in self.cartes_suivi_ouvertes:
                self.cartes_suivi_ouvertes.remove(identifiant)
                details.pack_forget()
                bouton.configure(text="+")
            else:
                self.cartes_suivi_ouvertes.add(identifiant)
                ouvrir()

        bouton.configure(command=basculer)
        if identifiant in self.cartes_suivi_ouvertes:
            ouvrir()

    def _creer_details_suivi(self, parent, identifiant, ligne):
        card = self._creer_carte_video(
            parent, pd.Series(ligne), 0, dans_suivi=True
        )
        panneau = ctk.CTkFrame(card, fg_color="#171925", corner_radius=7)
        panneau.grid(row=11, column=0, columnspan=2, sticky="ew", padx=10, pady=(4, 10))
        entete = ctk.CTkFrame(panneau, fg_color="transparent")
        entete.pack(fill="x", padx=10)
        ctk.CTkLabel(entete, text="Historique des vues",
                     font=ctk.CTkFont(size=13, weight="bold")).pack(side="left")
        releves = self.suivi.releves(identifiant)
        if not releves:
            ctk.CTkLabel(panneau, text="Aucun relevé. Cliquez sur Actualiser toutes les vues.").pack(anchor="w", padx=10)
        for instant, vues in releves:
            date = datetime.fromtimestamp(instant).strftime("%d/%m/%Y à %H:%M:%S")
            nombre = f"{vues:,}".replace(",", " ")
            ctk.CTkLabel(panneau, text=f"{date}  ·  {nombre} vues").pack(anchor="w", padx=10)
        if len(releves) >= 2:
            instant, vues = releves[-1]
            precedent, avant = releves[-2]
            jours = (instant - precedent) / 86400
            ctk.CTkLabel(entete, text="— Depuis l’actualisation précédente :").pack(side="left", padx=(8, 4))
            evolution = f"{vues - avant:+,} vues".replace(",", " ")
            ctk.CTkLabel(entete, text=evolution, text_color="#43D17A",
                         font=ctk.CTkFont(size=13, weight="bold")).pack(side="left")
            if jours >= 1 / 24:
                rythme = f"{(vues - avant) / jours:+,.0f} vues/jour".replace(",", " ")
                ctk.CTkLabel(panneau, text=rythme).pack(anchor="w", padx=10)
        points_j7 = []
        for instant, vues in releves:
            age = age_video(ligne.get("Publication UTC", ""), datetime.fromtimestamp(instant, timezone.utc))
            if age is not None and 6 <= age <= 8:
                points_j7.append((abs(age - 7), age, vues))
        if points_j7:
            _, age, vues = min(points_j7)
            ctk.CTkLabel(panneau, text=f"Repère J+7 · {vues:,} vues à J+{age:.1f}").pack(anchor="w", padx=10)

    def _tache_annexe(self, travail, afficher, *, feedback=None):
        if self.operation_suivi or self.analyse_en_cours:
            messagebox.showinfo("Analyse YouTube", "Attendez la fin de l’opération en cours.")
            return
        cle = self.champ_api.get().strip()
        if not cle:
            messagebox.showwarning("Analyse YouTube", "Renseignez la clé API YouTube.")
            return
        self.operation_suivi = True
        if feedback:
            feedback("Actualisation des vues en cours…", True)
        def terminer(resultat, erreur):
            self.operation_suivi = False
            if feedback:
                feedback(erreur or "", False)
            if erreur:
                messagebox.showerror("Analyse YouTube", erreur)
            else:
                afficher(resultat)
        def executer():
            try:
                resultat = travail(YouTubeAPI(cle))
                self.messages_interface.put(lambda: terminer(resultat, None))
            except (ErreurYouTube, ConnectionError, sqlite3.Error) as erreur:
                message = str(erreur)
                self.messages_interface.put(lambda: terminer(None, message))
            except Exception:
                self.messages_interface.put(lambda: terminer(None, "L’opération a échoué."))
        threading.Thread(target=executer, daemon=True).start()

    def _relever_vues(self):
        ids = [identifiant for identifiant, _ in self.suivi.suivies()]
        if not ids:
            return
        def travail(api):
            stats = api.relever_vues(ids)
            self.suivi.enregistrer_releves(stats, time.time())
            return len(stats)
        def afficher(nombre):
            message = f"{nombre}/{len(ids)} vidéo(s) actualisée(s)."
            if nombre < len(ids):
                message += " Certaines vidéos n’ont pas de compteur accessible."
            self.label_suivi.configure(text=message)
            self._afficher_suivi()
        def feedback(message, en_cours):
            self.label_suivi.configure(text=message)
            self.btn_relever.configure(state="disabled" if en_cours else "normal")
        self._tache_annexe(travail, afficher, feedback=feedback)

    def _verifier_sujet(self, titre):
        if self.analyse_en_cours or self.operation_suivi:
            return
        sujet = ctk.CTkInputDialog(title="Vérifier un sujet", text=(
            f"Vidéo : {titre[:105]}\nSaisissez un sujet plus large (par ex. mégaprojets abandonnés)."
        )).get_input()
        if not sujet or not sujet.strip():
            return
        sujet = sujet.strip()
        langue, region = self.menu_langue.get(), self.menu_region.get()
        def travail(api):
            candidats = api.rechercher_videos(sujet, langue, region,
                AnalyseurDonnees.calculer_date_apres("90 derniers jours"), 50)
            stats = api.obtenir_statistiques_videos([v["id"]["videoId"] for v in candidats])
            chaines = api.obtenir_statistiques_chaines([v["id_chaine"] for v in stats.values() if v["id_chaine"]])
            historiques = {}
            preuves = {}
            for identifiant, video in stats.items():
                chaine = video["id_chaine"]
                donnees = chaines.get(chaine, {})
                if not donnees:
                    continue
                if chaine not in historiques:
                    historiques[chaine] = api.historique_chaine(donnees.get("uploads"))
                ratio, _, _ = mesurer_outlier(identifiant, video, historiques[chaine])
                if ratio is not None and ratio >= 5 and ratio > preuves.get(chaine, (0,))[0]:
                    preuves[chaine] = (ratio, donnees.get("nom_chaine", chaine), identifiant)
            return sorted(preuves.values(), reverse=True)
        def afficher(preuves):
            verdict = "Signal multi-chaînes à examiner" if len(preuves) >= 3 else "Signal insuffisant"
            details = "\n".join(f"{note_outlier(ratio):g}/10 · {chaine} · youtube.com/watch?v={i}"
                                for ratio, chaine, i in preuves[:10])
            messagebox.showinfo(verdict, f"{sujet}\n{len(preuves)} chaîne(s) distincte(s) à {note_outlier(5):g}/10 ou plus, sur 90 jours.\n\n{details}")
        self._tache_annexe(travail, afficher)

    def _explorer_angles(self, titre):
        ressort = ctk.CTkInputDialog(title="Explorer des angles", text=(
            f"Vidéo : {titre[:105]}\nQuel ressort de curiosité veux-tu réutiliser ?"
        )).get_input()
        if ressort and ressort.strip():
            messagebox.showinfo("Pistes d’angles", f"Ressort : {ressort.strip()}\n\n"
                "• Cherche un exemple du même phénomène dans un autre secteur ou pays.\n"
                "• Compare deux cas proches qui ont connu des issues opposées.\n"
                "• Reviens sur un projet promis au succès et identifie le moment où tout a basculé.")

    def _creer_panneau_params(self):
        """Crée le panneau de gauche avec tous les contrôles de paramétrage."""

        p = self.frame_params  # Alias pour raccourcir le code

        # En-tête avec logo texte
        ctk.CTkLabel(
            p, text="🎬 YouTube Analytics",
            font=ctk.CTkFont(size=20, weight="bold"),
            text_color="#FF4444"
        ).grid(row=0, column=0, padx=22, pady=(22, 2), sticky="w")

        ctk.CTkLabel(
            p, text="Scraping & Analyse de niches",
            font=ctk.CTkFont(size=11),
            text_color="gray60"
        ).grid(row=1, column=0, padx=22, pady=(0, 14), sticky="w")

        self._separateur(p, 2)

        # ── CLÉ API ─────────────────────────────────────────────────
        self._titre_section(p, 3, "🔑  Clé API YouTube v3")

        self.champ_api = ctk.CTkEntry(
            p, placeholder_text="AIzaSy...",
            show="•", width=316, height=36
        )
        self.champ_api.grid(row=4, column=0, padx=22, pady=(0, 6), sticky="w")

        self.btn_toggle_api = ctk.CTkButton(
            p, text="👁  Afficher la clé",
            width=150, height=28,
            command=self._toggle_api_key,
            fg_color="#2a2a2a", hover_color="#3a3a3a",
            border_width=1, border_color="#444"
        )
        self.btn_toggle_api.grid(row=5, column=0, padx=22, pady=(0, 10), sticky="w")

        self._separateur(p, 6, pady_top=4)

        # ── MODE DÉCOUVERTE DE NICHE ─────────────────────────────────
        self._titre_section(p, 7, "🔭  Mode Découverte de Niche")

        frame_mode = ctk.CTkFrame(p, fg_color="#1a1a2e", corner_radius=8)
        frame_mode.grid(row=8, column=0, padx=16, pady=(0, 6), sticky="ew")

        self.var_mode_decouverte = ctk.BooleanVar(value=False)
        self.switch_decouverte = ctk.CTkSwitch(
            frame_mode,
            text="Activer (pas besoin de mots-clés)",
            variable=self.var_mode_decouverte,
            command=self._toggle_mode_decouverte,
            font=ctk.CTkFont(size=11),
        )
        self.switch_decouverte.grid(row=0, column=0, padx=10, pady=8, sticky="w")

        ctk.CTkLabel(
            frame_mode,
            text="🎯 Scanne des dizaines de niches et trouve\n"
                 "    les vidéos qui buzzent sur de petites chaînes",
            font=ctk.CTkFont(size=10),
            text_color="#FF8C00",
            justify="left"
        ).grid(row=1, column=0, padx=10, pady=(0, 6), sticky="w")

        # ── Seuils configurables (visibles uniquement en mode découverte) ──
        self.frame_seuils = ctk.CTkFrame(frame_mode, fg_color="transparent")
        self.frame_seuils.grid(row=2, column=0, padx=10, pady=(0, 8), sticky="w")

        ctk.CTkLabel(
            self.frame_seuils, text="Vues minimum :",
            text_color="gray70", font=ctk.CTkFont(size=11)
        ).grid(row=0, column=0, sticky="w")
        self.menu_vues_min = ctk.CTkOptionMenu(
            self.frame_seuils,
            values=["10 000", "50 000", "100 000", "500 000", "1 000 000"],
            width=150, height=28
        )
        self.menu_vues_min.grid(row=1, column=0, pady=(2, 6))
        self.menu_vues_min.set("50 000")

        self.frame_seuils.grid_remove()  # Caché par défaut

        # Catégorie (visible uniquement en mode découverte)
        self.frame_categorie = ctk.CTkFrame(frame_mode, fg_color="transparent")
        self.frame_categorie.grid(row=3, column=0, padx=10, pady=(0, 8), sticky="w")
        ctk.CTkLabel(
            self.frame_categorie, text="Catégorie YouTube :",
            text_color="gray70", font=ctk.CTkFont(size=11)
        ).grid(row=0, column=0, sticky="w")

        self.CATEGORIES_YT = {
            "🌐 Toutes les niches (recommandé)": "",
            "🎬 Film & Animation": "1",
            "🚗 Autos & Véhicules": "2",
            "🐾 Animaux": "15",
            "⚽ Sport": "17",
            "✈️ Voyage & Événements": "19",
            "🎮 Gaming": "20",
            "👤 People & Blogs": "22",
            "😂 Comédie": "23",
            "🎭 Divertissement": "24",
            "📰 Actualités & Politique": "25",
            "💄 Mode & Beauté (Howto)": "26",
            "📚 Éducation": "27",
            "🔬 Science & Technologie": "28",
        }
        self.menu_categorie = ctk.CTkOptionMenu(
            self.frame_categorie,
            values=list(self.CATEGORIES_YT.keys()),
            width=310
        )
        self.menu_categorie.grid(row=1, column=0, pady=(4, 0))
        self.menu_categorie.set("🌐 Toutes les niches (recommandé)")
        self.frame_categorie.grid_remove()  # Caché par défaut

        self._separateur(p, 9, pady_top=6)

        # ── RECHERCHE ────────────────────────────────────────────────
        self._titre_section(p, 10, "🔍  Recherche par mots-clés")

        self.champ_mots_cles = ctk.CTkEntry(
            p, placeholder_text="Ex : recette pizza maison",
            width=316, height=36
        )
        self.champ_mots_cles.grid(row=11, column=0, padx=22, pady=(0, 8), sticky="w")

        # Langue et Région : listes déroulantes côte à côte
        frame_lr = ctk.CTkFrame(p, fg_color="transparent")
        frame_lr.grid(row=12, column=0, padx=22, pady=(0, 10), sticky="w")

        # ── Listes de valeurs pour les menus déroulants ──────────────
        LANGUES = [
            "en", "fr", "es", "de", "pt", "it", "nl", "ru",
            "ja", "ko", "ar", "zh", "hi", "tr", "pl", "id",
            "sv", "da", "fi", "no", "cs", "ro", "hu", "uk",
            "vi", "th", "he", "el", "ca", "hr",
        ]
        REGIONS = [
            "US", "FR", "GB", "DE", "CA", "AU", "BE", "CH",
            "ES", "IT", "BR", "MX", "JP", "KR", "IN", "NL",
            "PT", "RU", "AR", "PL", "SE", "DK", "FI", "NO",
            "CZ", "RO", "HU", "UA", "ZA", "NG", "EG", "TR",
            "VN", "TH", "ID", "PH", "SG", "TW", "HK", "MA",
        ]

        ctk.CTkLabel(frame_lr, text="Langue", text_color="gray70",
                     font=ctk.CTkFont(size=11)).grid(row=0, column=0, sticky="w")
        self.menu_langue = ctk.CTkOptionMenu(frame_lr, values=LANGUES, width=120, height=32)
        self.menu_langue.grid(row=1, column=0, padx=(0, 12))
        self.menu_langue.set("en")

        ctk.CTkLabel(frame_lr, text="Région (pays)", text_color="gray70",
                     font=ctk.CTkFont(size=11)).grid(row=0, column=1, sticky="w")
        self.menu_region = ctk.CTkOptionMenu(frame_lr, values=REGIONS, width=120, height=32)
        self.menu_region.grid(row=1, column=1)
        self.menu_region.set("US")

        self._separateur(p, 13, pady_top=4)

        # ── PÉRIODE ──────────────────────────────────────────────────
        self._titre_section(p, 14, "📅  Période")

        self.menu_periode = ctk.CTkOptionMenu(
            p,
            values=[
                "Aujourd'hui",
                "7 derniers jours",
                "30 derniers jours",
                "60 derniers jours",
                "90 derniers jours"
            ],
            width=316
        )
        self.menu_periode.grid(row=15, column=0, padx=22, pady=(0, 10), sticky="w")
        self.menu_periode.set("30 derniers jours")

        self._separateur(p, 16, pady_top=4)

        # ── FILTRES AUDIENCE ──────────────────────────────────────────
        self._titre_section(p, 17, "👥  Filtres Audience")

        filtres = ctk.CTkFrame(p, fg_color="transparent")
        filtres.grid(row=18, column=0, padx=22, sticky="w")
        ctk.CTkLabel(filtres, text="Filtrer par").grid(row=0, column=0, sticky="w")
        self.menu_metrique = ctk.CTkOptionMenu(
            filtres, values=["Abonnés de la chaîne", "Vues de la vidéo"], width=180,
            command=self._changer_metrique
        )
        self.menu_metrique.grid(row=0, column=1, padx=8, pady=5)
        self.frame_abonnes = ctk.CTkFrame(filtres, fg_color="transparent")
        self.frame_abonnes.grid(row=1, column=0, columnspan=2, sticky="ew")
        self.bornes_abonnes = [0, 100_000]
        self.poignee_abonnes = 0
        self.label_bornes = ctk.CTkLabel(self.frame_abonnes, text="")
        self.label_bornes.pack()
        self.jauge_abonnes = Canvas(
            self.frame_abonnes, height=32, width=280, bg="#292929",
            highlightthickness=0, cursor="hand2", takefocus=True
        )
        self.jauge_abonnes.pack(fill="x")
        self.jauge_abonnes.bind("<Configure>", lambda event: self._dessiner_jauge())
        self.jauge_abonnes.bind("<Button-1>", self._choisir_poignee)
        self.jauge_abonnes.bind("<B1-Motion>", self._glisser_poignee)
        self.jauge_abonnes.bind("<space>", self._changer_poignee)
        self.jauge_abonnes.bind("<Left>", lambda event: self._regler_poignee(-100))
        self.jauge_abonnes.bind("<Right>", lambda event: self._regler_poignee(100))
        self._dessiner_jauge()

        self.frame_vues = ctk.CTkFrame(filtres, fg_color="transparent")
        self.frame_vues.grid(row=1, column=0, columnspan=2, sticky="w")
        ctk.CTkLabel(self.frame_vues, text="Minimum inclus").grid(row=0, column=0)
        ctk.CTkLabel(self.frame_vues, text="Maximum exclu").grid(row=0, column=1, padx=8)
        self.champ_vues_min = ctk.CTkEntry(self.frame_vues, width=120, placeholder_text="Facultatif")
        self.champ_vues_max = ctk.CTkEntry(self.frame_vues, width=120, placeholder_text="Facultatif")
        self.champ_vues_min.grid(row=1, column=0)
        self.champ_vues_max.grid(row=1, column=1, padx=8)
        ctk.CTkLabel(self.frame_vues, text="Combiner les bornes").grid(row=2, column=0)
        self.menu_combinaison = ctk.CTkOptionMenu(self.frame_vues, values=["ET", "OU"], width=120)
        self.menu_combinaison.grid(row=2, column=1, padx=8, pady=5)
        self.frame_vues.grid_remove()

        self._separateur(p, 21, pady_top=8)

        # ── NOMBRE DE RÉSULTATS ──────────────────────────────────────
        self._titre_section(p, 22, "📊  Nombre de résultats")

        frame_slider = ctk.CTkFrame(p, fg_color="transparent")
        frame_slider.grid(row=23, column=0, padx=22, pady=(0, 10), sticky="w")

        self.slider = ctk.CTkSlider(
            frame_slider, from_=5, to=200,
            number_of_steps=39, width=220,
            command=self._maj_label_slider
        )
        self.slider.grid(row=0, column=0)
        self.slider.set(25)

        self.label_slider = ctk.CTkLabel(
            frame_slider, text="25 vidéos",
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color="#4FC3F7", width=80
        )
        self.label_slider.grid(row=0, column=1, padx=(10, 0))

        self._separateur(p, 24, pady_top=8)

        # ── BOUTONS ACTION ────────────────────────────────────────────
        self.btn_lancer = ctk.CTkButton(
            p,
            text="🚀  Lancer l'analyse",
            command=self._lancer_analyse,
            fg_color="#CC0000", hover_color="#990000",
            height=48, width=316,
            font=ctk.CTkFont(size=15, weight="bold")
        )
        self.btn_lancer.grid(row=25, column=0, padx=22, pady=(4, 8), sticky="w")

        self.btn_annuler = ctk.CTkButton(
            p, text="Annuler l’analyse", command=self._annuler_analyse,
            state="disabled", width=316
        )
        self.btn_annuler.grid(row=26, column=0, padx=22, pady=(0, 8), sticky="w")

        self.btn_exporter = ctk.CTkButton(
            p,
            text="📤  Exporter CSV / XLSX",
            command=self._exporter_resultats,
            fg_color="#1565C0", hover_color="#0D47A1",
            height=40, width=316,
            font=ctk.CTkFont(size=13),
            state="disabled"
        )
        self.btn_exporter.grid(row=27, column=0, padx=22, pady=(0, 22), sticky="w")

    def _creer_panneau_resultats(self):
        """
        Crée le panneau droit :
          - En-tête avec compteur et badge de concurrence
          - Barre de statut + progression
          - Grid de cartes vidéo scrollable (zone principale)
          - Journal compact en bas (logs de progression)
        """
        r = self.frame_resultats

        # ── En-tête ───────────────────────────────────────────────────
        frame_header = ctk.CTkFrame(r, fg_color="transparent")
        frame_header.grid(row=0, column=0, sticky="ew", pady=(0, 4))
        frame_header.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            frame_header, text="📊  Résultats",
            font=ctk.CTkFont(size=16, weight="bold")
        ).grid(row=0, column=0, sticky="w")

        self.label_concurrence_badge = ctk.CTkLabel(
            frame_header, text="",
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color="#aaa"
        )
        self.label_concurrence_badge.grid(row=0, column=2, sticky="e")

        self.label_compteur = ctk.CTkLabel(
            frame_header, text="",
            font=ctk.CTkFont(size=11),
            text_color="gray50"
        )
        self.label_compteur.grid(row=0, column=1, sticky="w", padx=12)

        # ── Statut + progression ──────────────────────────────────────
        frame_statut = ctk.CTkFrame(r, fg_color="transparent")
        frame_statut.grid(row=1, column=0, sticky="ew", pady=(0, 6))
        frame_statut.grid_columnconfigure(0, weight=1)

        self.label_statut = ctk.CTkLabel(
            frame_statut,
            text="⏸  En attente d'une analyse...",
            text_color="gray60",
            font=ctk.CTkFont(size=11)
        )
        self.label_statut.grid(row=0, column=0, sticky="w")

        self.barre_progression = ctk.CTkProgressBar(frame_statut)
        self.barre_progression.grid(row=1, column=0, sticky="ew", pady=(3, 0))
        self.barre_progression.set(0)

        # ── Zone principale : grille de cartes scrollable ─────────────
        self.frame_cartes = ctk.CTkScrollableFrame(
            r, corner_radius=8,
            scrollbar_button_color="#333",
            scrollbar_button_hover_color="#555"
        )
        self.frame_cartes.grid(row=2, column=0, sticky="nsew")
        # 1 seule colonne pleine largeur, style YouTube
        self.frame_cartes.grid_columnconfigure(0, weight=1)

        # ── Journal compact en bas ────────────────────────────────────
        self.zone_log = ctk.CTkTextbox(
            r, height=82,
            font=ctk.CTkFont(family="Arial", size=11),
            wrap="word", corner_radius=6,
            text_color="gray60"
        )
        self.zone_log.grid(row=3, column=0, sticky="ew", pady=(6, 0))
        r.grid_rowconfigure(3, weight=0)

        # Ajuster les poids de ligne
        r.grid_rowconfigure(2, weight=1)
        r.grid_rowconfigure(0, weight=0)
        r.grid_rowconfigure(1, weight=0)

        # Message de bienvenue dans les cartes
        self._afficher_accueil_cartes()

    def _afficher_accueil_cartes(self):
        """Affiche un message de bienvenue dans la zone de cartes."""
        for w in self.frame_cartes.winfo_children():
            w.destroy()

        frame_welcome = ctk.CTkFrame(
            self.frame_cartes, fg_color="#0d1117",
            corner_radius=12, border_width=1, border_color="#2d2d2d"
        )
        frame_welcome.grid(row=0, column=0, columnspan=2,
                           padx=20, pady=40, sticky="ew")

        lignes_accueil = [
            ("🎬  YouTube Analytics Tool v1.2", 18, "bold", "#FF4444"),
            ("", 6, "normal", "gray"),
            ("Bienvenue ! Remplissez les paramètres à gauche\n"
             "et lancez une analyse pour voir vos résultats ici.", 13, "normal", "#ccc"),
            ("", 6, "normal", "gray"),
            ("🔭  Mode Découverte : trouve des niches qui buzzent\n"
             "    sur de petites chaînes, sans mots-clés.", 12, "normal", "#FF8C00"),
            ("", 6, "normal", "gray"),
            ("🔑  Obtenez votre clé API gratuite :\n"
             "    console.cloud.google.com → YouTube Data API v3", 11, "normal", "gray60"),
        ]
        for texte, taille, poids, couleur in lignes_accueil:
            ctk.CTkLabel(
                frame_welcome, text=texte,
                font=ctk.CTkFont(size=taille, weight=poids),
                text_color=couleur, justify="center"
            ).pack(pady=2, padx=30)

    def _afficher_resultats_cartes(self, df: pd.DataFrame, concurrence: str):
        """
        Remplace le contenu de frame_cartes par les cartes vidéo.
        Appelé depuis le thread principal via la file de messages.

        Args:
            df          : DataFrame trié par score
            concurrence : '🔴 Forte' / '🟡 Moyenne' / '🟢 Faible'
        """
        # Vider les cartes existantes
        for w in self.frame_cartes.winfo_children():
            w.destroy()

        # Mettre à jour badge concurrence et compteur
        self.label_concurrence_badge.configure(text=f"Concurrence : {concurrence}")
        # Créer une carte par vidéo — 1 seule colonne style YouTube
        self.frame_cartes.grid_columnconfigure(0, weight=1)
        self.frame_cartes.grid_columnconfigure(1, weight=0)  # désactiver col 1
        for idx, (_, ligne) in enumerate(df.iterrows()):
            self._creer_carte_video(self.frame_cartes, ligne, idx)

        # Activer export
        self.label_compteur.configure(text=f"{len(df)} résultat(s) affiché(s)")
        self.btn_exporter.configure(state="normal")

    def _creer_etoile_video(self, parent, id_video, donnees):
        etoile = ctk.CTkButton(
            parent, text="★" if self.suivi.est_favori("video", id_video) else "☆",
            width=26, height=26, fg_color="transparent",
            hover_color="#403719", text_color="#FFD343", font=ctk.CTkFont(size=18),
            command=lambda: self._ajouter_favori("video", donnees)
        )
        etoile.id_favori = id_video
        self.etoiles_favoris.add(etoile)
        self._info_bulle(etoile, "Ajouter aux vidéos favorites")
        return etoile

    def _creer_carte_video(self, parent, ligne, index: int, *, retirer=None,
                          chaine_favorite=None, dans_suivi=False):
        """
        Crée une carte style YouTube — 1 colonne pleine largeur.

        Layout :
          ┌────────────────────────────────────────────────────────────┐
          │  [miniature 320×180]  Titre (cliquable → navigateur)      │
          │                       📺 Chaîne  ·  👥 Abonnés            │
          │                       👁 Vues  ·  👍 Likes  ·  📅 Date    │
          │                       ⭐ Score  ·  Concurrence             │
          │                       🏷 Tags                              │
          │  [ ❓ Voir les questions sans réponse ▾ ]  (accordion)    │
          └────────────────────────────────────────────────────────────┘
        """
        # ── Score → couleur badge ─────────────────────────────────────
        score = float(ligne.get('Score Potentiel', 0))
        if score >= 70:
            couleur_score, label_score = "#00C853", "🔥 Excellent"
        elif score >= 40:
            couleur_score, label_score = "#FFD600", "⚡ Bon"
        else:
            couleur_score, label_score = "#FF7043", "📈 Faible"

        url    = str(ligne.get('URL', ''))
        titre  = str(ligne.get('Titre', ''))
        chaine = str(ligne.get('Chaîne', ''))

        abonnes = int(ligne.get('Abonnés', 0))
        vues    = int(ligne.get('Vues', 0))
        likes   = int(ligne.get('Likes', 0))
        audience = f"{abonnes:,} abonnés".replace(",", "\u202f") if abonnes >= 0 else "Abonnés inconnus"

        def _fmt(n):
            if n >= 1_000_000: return f"{n/1_000_000:.1f}M"
            if n >= 1_000:     return f"{n/1_000:.0f}k"
            return str(n)

        questions = [
            str(ligne.get(f'Question {j}', ''))
            for j in range(1, 6)
            if ligne.get(f'Question {j}')
        ]

        # ── Carte conteneur ───────────────────────────────────────────
        card = ctk.CTkFrame(
            parent, corner_radius=10,
            border_width=1, border_color="#222",
            fg_color="#0f0f18"
        )
        card.grid(row=index, column=0, padx=8, pady=7, sticky="ew")
        card.grid_columnconfigure(1, weight=1)

        largeur_image, hauteur_image = 256, 144
        miniature = ligne.get("Miniature URL")
        url_img = miniature if isinstance(miniature, str) else ""
        frame_img = ctk.CTkFrame(
            card, width=largeur_image, height=hauteur_image,
            fg_color="#111", corner_radius=8,
            cursor="hand2"
        )
        frame_img.grid(row=0, column=0, rowspan=6, padx=(10, 12), pady=10, sticky="nw")
        frame_img.grid_propagate(False)

        label_img = ctk.CTkLabel(
            frame_img, text="⏳" if url_img and PIL_DISPONIBLE else "Miniature indisponible",
            width=largeur_image, height=hauteur_image,
            fg_color="transparent",
            font=ctk.CTkFont(size=13), text_color="#A5A9B6"
        )
        label_img.place(relx=0.5, rely=0.5, anchor="center")

        # Clic sur la miniature → ouvre YouTube
        frame_img.bind("<Button-1>", lambda e, u=url: webbrowser.open(u))
        label_img.bind("<Button-1>", lambda e, u=url: webbrowser.open(u))

        # Badge score en overlay (coin supérieur droit de la miniature)
        badge = ctk.CTkLabel(
            frame_img,
            text=f"⭐ {score:.0f}",
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color="white",
            fg_color="#1a1a1a",
            corner_radius=5,
            width=60, height=24
        )
        badge.place(relx=1.0, rely=0.0, anchor="ne", x=-6, y=6)

        # Chargement asynchrone de la miniature
        if url_img and PIL_DISPONIBLE:
            threading.Thread(
                target=self._charger_miniature_async,
                args=(label_img, url_img, largeur_image, hauteur_image),
                daemon=True
            ).start()

        # ── Colonne droite ────────────────────────────────────────────
        donnees = ligne.astype(object).where(pd.notna(ligne), None).to_dict()
        ligne_titre = ctk.CTkFrame(card, fg_color="transparent")
        ligne_titre.grid(row=0, column=1, sticky="ew", padx=(0, 10), pady=(10, 2))
        if retirer:
            self._creer_croix_retrait(ligne_titre, retirer, "Retirer des favoris").pack(side="right", anchor="n")
        if not dans_suivi:
            self._creer_etoile_video(ligne_titre, url.split("v=", 1)[-1], donnees).pack(
                side="left", padx=(0, 5))

        # CTkLabel prend en charge le retour à la ligne.
        btn_titre = ctk.CTkLabel(
            ligne_titre,
            text=titre,
            anchor="w",
            fg_color="transparent",
            text_color="#F1F1F1",
            font=ctk.CTkFont(size=14, weight="bold"),
            justify="left",
            height=44,
            wraplength=320
        )
        btn_titre.bind("<Button-1>", lambda event, u=url: webbrowser.open(u))
        btn_titre.pack(side="left", fill="x", expand=True)

        # Chaîne + abonnés
        ligne_chaine = ctk.CTkFrame(card, fg_color="transparent")
        ligne_chaine.grid(row=1, column=1, sticky="w", padx=(0, 10))
        ctk.CTkLabel(
            ligne_chaine, text=f"📺  {chaine}", wraplength=165, justify="left",
            font=ctk.CTkFont(size=12),
            text_color="#AAAAAA", anchor="w"
        ).pack(side="left")
        id_favori_chaine = self._identifiant_chaine(donnees)
        plus = ctk.CTkButton(
            ligne_chaine, text="+", width=22, height=22, corner_radius=3,
            fg_color="#235F32" if self.suivi.est_favori("chaine", id_favori_chaine) else "transparent",
            border_width=1, border_color="#49A45E", hover_color="#294634", text_color="#92E6A2",
            command=lambda: self._ajouter_favori("chaine", donnees)
        )
        plus.id_favori = id_favori_chaine
        self.plus_favoris.add(plus)
        plus.pack(side="left", padx=6)
        self._info_bulle(plus, "Ajouter aux chaînes favorites")
        ctk.CTkLabel(ligne_chaine, text=f"·  👥 {audience}", text_color="#AAAAAA").pack(side="left")
        if chaine_favorite:
            self._info_bulle(btn_titre, "Vidéo associée à cette chaîne favorite")

        # Vues · likes · date
        ctk.CTkLabel(
            card,
            text=f"👁 {_fmt(vues)} vues   ·   👍 {_fmt(likes)} likes"
                 f"   ·   📅 {ligne.get('Date Publication', '')}",
            font=ctk.CTkFont(size=12),
            text_color="#888", anchor="w"
        ).grid(row=2, column=1, sticky="w", padx=(0, 10))

        # Score badge + concurrence
        ctk.CTkLabel(
            card,
            text=f"{label_score}  {score:.0f}/100",
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color=couleur_score, anchor="w"
        ).grid(row=3, column=1, sticky="w", padx=(0, 10), pady=(4, 0))

        # Tags
        tags = str(ligne.get('Tags', ''))
        if tags and tags != 'Aucun':
            ctk.CTkLabel(
                card,
                text=f"🏷  {tags[:90]}",
                font=ctk.CTkFont(size=10),
                text_color="#555", anchor="w"
            ).grid(row=4, column=1, sticky="w", padx=(0, 10), pady=(2, 6))

        note = note_outlier(ligne.get("Multiplicateur"))
        taille = ligne.get("Vidéos de référence", 0)
        age = ligne.get("Âge (jours)")
        signal = f"Note outlier : {note:g}/10".replace(".", ",") if note is not None else "Note outlier indisponible"
        info = f"{taille} vidéo(s) de référence"
        if pd.notna(age):
            info += f" · J+{age:g}"
        if ligne.get("Format estimé"):
            info += f" · {ligne['Format estimé']}"
        ligne_outlier = ctk.CTkFrame(card, fg_color="transparent")
        ligne_outlier.grid(row=5, column=1, sticky="w", padx=4)
        ctk.CTkLabel(ligne_outlier, text=signal).pack(side="left")
        icone_info = Canvas(ligne_outlier, width=17, height=17, bg="#101019",
                           highlightthickness=0)
        icone_info.create_oval(1, 1, 16, 16, outline="#9C3636", width=2)
        icone_info.create_text(8.5, 8.5, text="i", fill="#9C3636", font=("Segoe UI", 9, "bold"))
        icone_info.pack(side="left", padx=5)
        self._info_bulle(icone_info, (
            "0/10 : vues au niveau de la médiane ou en dessous. "
            "×2 vaut 3/10, ×5 vaut 7/10 et ×10 ou plus vaut 10/10. "
            "Référence : médiane des vues de 10 à 20 autres vidéos récentes de la même chaîne, "
            "dans la même catégorie de durée. Le format est estimé : "
            "court jusqu’à 3 min, long au-delà. Le calcul exige au moins 10 vidéos "
            "comparables et une médiane supérieure à zéro."
        ))
        ctk.CTkLabel(ligne_outlier, text=info, wraplength=200,
                     justify="left").pack(side="left")
        actions = ctk.CTkFrame(card, fg_color="#171925", corner_radius=7)
        actions.grid(row=6, column=0, columnspan=2, sticky="ew", padx=10, pady=(5, 8))
        commandes = [
            ("Vérifier ce sujet", lambda: self._verifier_sujet(titre)),
            ("Explorer des angles", lambda: self._explorer_angles(titre)),
        ]
        if not dans_suivi:
            commandes.insert(0, ("Suivre", lambda: self._suivre_video(donnees)))
        if chaine_favorite:
            commandes.insert(0, ("Ouvrir la chaîne", lambda: webbrowser.open(chaine_favorite["URL"])))
        for index_action, (libelle, action) in enumerate(commandes):
            ctk.CTkButton(
                actions, text=libelle, command=action, width=105, height=29,
                fg_color="#293752", hover_color="#3A527A"
            ).grid(row=index_action // 3, column=index_action % 3, sticky="ew", padx=5, pady=5)
        indices = ligne.get("Indices commerciaux", "")
        if isinstance(indices, str) and indices:
            ctk.CTkLabel(card, text=indices, wraplength=720, justify="left").grid(
                row=10, column=0, columnspan=2, sticky="w", padx=10, pady=(4, 8))

        # ── Accordion Questions ───────────────────────────────────────
        if questions:
            # Séparateur
            ctk.CTkFrame(card, height=1, fg_color="#222").grid(
                row=7, column=0, columnspan=2, sticky="ew", padx=10
            )

            # Panneau de questions (caché par défaut)
            frame_questions = ctk.CTkFrame(
                card, fg_color="#0a0a16", corner_radius=0
            )
            # NE PAS le placer dans la grille ici — il s'affichera au clic

            # État de l'accordion
            ouvert = {"val": False}

            def _toggle_questions(fq=frame_questions, o=ouvert, nq=len(questions)):
                if o["val"]:
                    fq.grid_remove()
                    btn_q.configure(text=f"  ❓  {nq} question(s) sans réponse   ▾")
                    o["val"] = False
                else:
                    fq.grid(row=9, column=0, columnspan=2,
                            padx=0, pady=0, sticky="ew")
                    btn_q.configure(text=f"  ❓  {nq} question(s) sans réponse   ▴")
                    o["val"] = True

            btn_q = ctk.CTkButton(
                card,
                text=f"  ❓  {len(questions)} question(s) sans réponse   ▾",
                anchor="w",
                command=_toggle_questions,
                fg_color="transparent",
                hover_color="#15152a",
                text_color="#FF8C00",
                font=ctk.CTkFont(size=12),
                height=34,
                cursor="hand2"
            )
            btn_q.grid(row=8, column=0, columnspan=2,
                       sticky="ew", padx=0, pady=0)

            # Remplir le panneau questions
            for i, q in enumerate(questions, 1):
                ctk.CTkLabel(
                    frame_questions,
                    text=f"  {i}.  {q}",
                    font=ctk.CTkFont(size=12),
                    text_color="#CCC",
                    anchor="w", justify="left",
                    wraplength=820
                ).pack(anchor="w", padx=16, pady=(5 if i == 1 else 2, 2))
            ctk.CTkFrame(frame_questions, height=8,
                         fg_color="transparent").pack()
        else:
            # Petite marge basse si pas de questions
            ctk.CTkFrame(card, height=6, fg_color="transparent").grid(
                row=7, column=0, columnspan=2
            )
        return card

    def _charger_miniature_async(self, label_widget, url: str,
                                  largeur: int = 320, hauteur: int = 180):
        """
        Télécharge et affiche une miniature YouTube en arrière-plan.

        Args:
            label_widget : CTkLabel cible
            url          : URL de la miniature
            largeur      : Largeur souhaitée en pixels
            hauteur      : Hauteur souhaitée en pixels
        """
        try:
            req = urllib.request.Request(
                url, headers={'User-Agent': 'Mozilla/5.0'}
            )
            with urllib.request.urlopen(req, timeout=6) as response:
                data = response.read()

            img = Image.open(io.BytesIO(data)).convert("RGB")
            img = img.resize((largeur, hauteur), Image.LANCZOS)

            ctk_img = ctk.CTkImage(
                light_image=img, dark_image=img,
                size=(largeur, hauteur)
            )

            def _appliquer():
                try:
                    label_widget.configure(image=ctk_img, text="")
                    label_widget._miniature_ref = ctk_img
                except Exception:
                    pass
            self.messages_interface.put(_appliquer)

        except Exception:
            def _placeholder():
                try:
                    label_widget.configure(text="🖼", font=ctk.CTkFont(size=28))
                except Exception:
                    pass
            self.messages_interface.put(_placeholder)

    # ─────────────────────────────────────────────────────────────────
    # WIDGETS UTILITAIRES
    # ─────────────────────────────────────────────────────────────────

    def _separateur(self, parent, row: int, pady_top: int = 0):
        """Crée une ligne de séparation horizontale."""
        ctk.CTkFrame(parent, height=1, fg_color="#2d2d2d").grid(
            row=row, column=0, sticky="ew", padx=10, pady=(pady_top, 0)
        )

    def _titre_section(self, parent, row: int, texte: str):
        """Crée un titre de section dans le panneau de paramètres."""
        ctk.CTkLabel(
            parent, text=texte,
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color="#E0E0E0"
        ).grid(row=row, column=0, padx=22, pady=(10, 4), sticky="w")

    # ─────────────────────────────────────────────────────────────────
    # MÉTHODES DE MISE À JOUR DE L'INTERFACE (thread-safe)
    # ─────────────────────────────────────────────────────────────────

    def _log(self, texte: str, effacer: bool = False):
        """
        Écrit dans le journal compact (bas du panneau droit).
        Thread-safe via la file de messages.
        """
        def _maj():
            if effacer:
                self.zone_log.delete("1.0", "end")
            self.zone_log.insert("end", texte + "\n")
            self.zone_log.see("end")
        self.messages_interface.put(_maj)

    # Alias rétro-compatible (utilisé dans les blocs d'erreur)
    def _ecrire_dans_zone(self, texte: str, effacer: bool = False):
        self._log(texte, effacer)

    def _maj_statut(self, message: str, progression: float = None):
        """Met à jour le label de statut et la barre de progression (thread-safe)."""
        def _maj():
            self.label_statut.configure(text=message)
            if progression is not None:
                self.barre_progression.set(progression)
        self.messages_interface.put(_maj)

    def _toggle_api_key(self):
        """Bascule entre l'affichage et le masquage de la clé API."""
        if self.champ_api.cget("show") == "•":
            self.champ_api.configure(show="")
            self.btn_toggle_api.configure(text="🙈  Masquer la clé")
        else:
            self.champ_api.configure(show="•")
            self.btn_toggle_api.configure(text="👁  Afficher la clé")

    def _maj_label_slider(self, valeur):
        """Callback du slider : met à jour le label avec la valeur actuelle."""
        self.label_slider.configure(text=f"{int(valeur)} vidéos")

    def _toggle_mode_decouverte(self):
        """Active/désactive le mode Découverte de Niche."""
        if self.var_mode_decouverte.get():
            self.champ_mots_cles.configure(
                state="disabled",
                placeholder_text="🔭 Mode découverte actif — pas de mots-clés"
            )
            self.frame_seuils.grid()        # Afficher les seuils configurables
            self.frame_categorie.grid()     # Afficher le sélecteur de catégorie
            self.btn_lancer.configure(
                text="🔭  Découvrir des niches",
                fg_color="#FF6600", hover_color="#CC5500"
            )
        else:
            self.champ_mots_cles.configure(
                state="normal",
                placeholder_text="Ex : recette pizza maison"
            )
            self.frame_seuils.grid_remove()
            self.frame_categorie.grid_remove()
            self.btn_lancer.configure(
                text="🚀  Lancer l'analyse",
                fg_color="#CC0000", hover_color="#990000"
            )

    # ─────────────────────────────────────────────────────────────────
    # LOGIQUE PRINCIPALE : LANCEMENT ET EXÉCUTION DE L'ANALYSE
    # ─────────────────────────────────────────────────────────────────

    def _traiter_messages_interface(self):
        try:
            for _ in range(40):
                try:
                    action = self.messages_interface.get_nowait()
                except queue.Empty:
                    break
                try:
                    action()
                except Exception as erreur:
                    self.report_callback_exception(type(erreur), erreur, erreur.__traceback__)
                    self.label_statut.configure(text="Erreur de mise à jour de l’interface")
        finally:
            self.after(40, self._traiter_messages_interface)

    def _annuler_analyse(self):
        self.arret_analyse.set()
        self.btn_annuler.configure(state="disabled")
        self.label_statut.configure(text="Annulation demandée…")

    def _terminer_analyse(self):
        if self.arret_analyse.is_set():
            self.label_statut.configure(text="Analyse annulée")
            self.barre_progression.set(0)
        self.analyse_en_cours = False
        self.btn_annuler.configure(state="disabled")
        self.btn_lancer.configure(state="normal")
        self._toggle_mode_decouverte()

    def _changer_metrique(self, metrique):
        if metrique == "Abonnés de la chaîne":
            self.frame_vues.grid_remove()
            self.frame_abonnes.grid()
        else:
            self.frame_abonnes.grid_remove()
            self.frame_vues.grid()

    def _largeur_jauge(self):
        return max(self.jauge_abonnes.winfo_width(), 280) - 24

    def _dessiner_jauge(self):
        jauge = self.jauge_abonnes
        largeur = self._largeur_jauge()
        minimum, maximum = self.bornes_abonnes
        positions = [12 + largeur * borne / 100_000 for borne in (minimum, maximum)]
        self.label_bornes.configure(
            text=f"{minimum:,} à {maximum:,} abonnés".replace(",", "\u202f")
        )
        jauge.delete("all")
        jauge.create_line(12, 16, 12 + largeur, 16, width=5, fill="#535353")
        jauge.create_line(positions[0], 16, positions[1], 16, width=5, fill="#4FC3F7")
        for index, x in enumerate(positions):
            couleur = "#4FC3F7" if index == self.poignee_abonnes else "#EEEEEE"
            jauge.create_oval(x - 8, 8, x + 8, 24, fill=couleur, outline="#263546", width=2)

    def _valeur_jauge(self, x):
        return round((x - 12) / self._largeur_jauge() * 1000) * 100

    def _choisir_poignee(self, event):
        self.jauge_abonnes.focus_set()
        valeur = self._valeur_jauge(event.x)
        minimum, maximum = self.bornes_abonnes
        self.poignee_abonnes = int(abs(valeur - maximum) <= abs(valeur - minimum))
        self._glisser_poignee(event)

    def _changer_poignee(self, event):
        self.poignee_abonnes = 1 - self.poignee_abonnes
        self._dessiner_jauge()

    def _regler_poignee(self, delta):
        index = self.poignee_abonnes
        limite_basse = 0 if index == 0 else self.bornes_abonnes[0] + 100
        limite_haute = self.bornes_abonnes[1] - 100 if index == 0 else 100_000
        self.bornes_abonnes[index] = max(limite_basse, min(limite_haute, self.bornes_abonnes[index] + delta))
        self._dessiner_jauge()

    def _glisser_poignee(self, event):
        self._regler_poignee(self._valeur_jauge(event.x) - self.bornes_abonnes[self.poignee_abonnes])

    def _lancer_analyse(self):
        """
        Valide les champs de saisie puis lance l'analyse dans un thread
        secondaire pour ne pas bloquer l'interface graphique.
        """
        # Récupération et validation des inputs
        cle_api = self.champ_api.get().strip()
        mots_cles = self.champ_mots_cles.get().strip()
        mode_decouverte = self.var_mode_decouverte.get()

        if not cle_api:
            messagebox.showerror(
                "Clé API manquante",
                "Veuillez entrer votre clé YouTube Data API v3."
            )
            return

        # En mode normal, les mots-clés sont obligatoires
        if not mode_decouverte and not mots_cles:
            messagebox.showerror(
                "Mots-clés manquants",
                "Veuillez entrer au moins un mot-clé de recherche.\n\n"
                "💡 Astuce : activez le mode 🔭 Découverte de Niche\n"
                "pour trouver des niches sans mots-clés."
            )
            return

        if self.analyse_en_cours or self.operation_suivi:
            messagebox.showwarning(
                "Analyse en cours",
                "Une analyse est déjà en cours. Veuillez patienter."
            )
            return

        def lire_borne(champ):
            valeur = "".join(champ.get().split())
            if not valeur:
                return None
            if not valeur.isdecimal():
                raise ValueError("Entrez un nombre entier positif ou zéro.")
            return int(valeur)

        metrique = self.menu_metrique.get()
        try:
            if metrique == "Abonnés de la chaîne":
                minimum, maximum_inclus = self.bornes_abonnes
                maximum = maximum_inclus + 1
                combinaison = "ET"
            else:
                minimum = lire_borne(self.champ_vues_min)
                maximum = lire_borne(self.champ_vues_max)
                combinaison = self.menu_combinaison.get()
                if combinaison == "ET" and minimum is not None and maximum is not None and minimum >= maximum:
                    raise ValueError("Avec ET, le minimum inclus doit être inférieur au maximum exclu.")
        except ValueError as erreur:
            messagebox.showerror("Bornes du filtre", str(erreur))
            return

        options = (
            cle_api, mots_cles, self.menu_langue.get(), self.menu_region.get(),
            self.menu_periode.get(), int(self.slider.get()), mode_decouverte,
            self.menu_categorie.get(), int(self.menu_vues_min.get().replace(" ", "")),
            minimum, maximum, combinaison, metrique,
        )
        self.arret_analyse.clear()
        self.btn_annuler.configure(state="normal")

        # Verrouiller l'interface pendant l'analyse
        self.analyse_en_cours = True
        self.df_resultats = None
        self.btn_lancer.configure(
            state="disabled",
            text="⏳  Analyse en cours..." if not mode_decouverte else "⏳  Découverte en cours..."
        )
        self.btn_exporter.configure(state="disabled")

        # Vider les cartes et le log pour la nouvelle analyse
        self._afficher_accueil_cartes()
        self._log("", effacer=True)
        self.label_compteur.configure(text="")
        self.label_concurrence_badge.configure(text="")

        # Lancer le traitement dans un thread daemon (s'arrête avec l'app)
        thread = threading.Thread(target=self._executer_analyse, args=options, daemon=True)
        thread.start()

    def _executer_analyse(self, cle_api, mots_cles, langue, region, periode,
                          nb_resultats, mode_decouverte, label_categorie,
                          seuil_vues_min, minimum, maximum, combinaison, metrique):
        """
        Cœur de l'application : orchestration de toutes les étapes d'analyse.
        Cette méthode s'exécute dans un thread secondaire.
        """
        try:
            categorie_id = self.CATEGORIES_YT.get(label_categorie, "")

            # ── Effacement et en-tête ────────────────────────────────────
            self._ecrire_dans_zone("", effacer=True)
            self._ecrire_dans_zone("═" * 62)

            if mode_decouverte:
                self._ecrire_dans_zone(f"  🔭  DÉCOUVERTE DE NICHE — {label_categorie}")
                self._ecrire_dans_zone(
                    f"  🌍 Région : {region}  |  🗣 Langue : {langue}"
                )
                self._ecrire_dans_zone(
                    f"  🎯 Filtre : vues ≥ {seuil_vues_min:,}"
                    f"  (clips musicaux exclus)"
                )
            else:
                self._ecrire_dans_zone(f"  🚀  ANALYSE : « {mots_cles} »")
                self._ecrire_dans_zone(
                    f"  📅 {periode}  |  🌍 {region}  |  🗣 {langue}"
                    f"  |  📊 {nb_resultats} vidéos max"
                )
            self._ecrire_dans_zone("═" * 62)

            # ── ÉTAPE 1 : Connexion à l'API ──────────────────────────────
            self._maj_statut("🔌  Connexion à l'API YouTube...", 0.05)
            api = YouTubeAPI(cle_api, self.arret_analyse)
            analyseur = AnalyseurDonnees()

            # ── ÉTAPE 2 : Calcul de la date de filtre (mode normal uniquement) ──
            date_apres = analyseur.calculer_date_apres(periode) if not mode_decouverte else None

            # ── ÉTAPE 3 : Recherche / Découverte des vidéos ──────────────
            if mode_decouverte:
                nb_queries = len(YouTubeAPI.SEED_QUERIES_NICHES) if not categorie_id else 3
                self._ecrire_dans_zone(
                    f"\n  🔭  Lancement du scan de niches organiques..."
                    f"\n  📡  {nb_queries} requêtes thématiques × 50 résultats"
                    f" ≈ {nb_queries * 50} vidéos candidates à filtrer"
                    f"\n  🚫  Contenu musical automatiquement exclu"
                )

                videos_brutes = api.scanner_niches_organiques(
                    langue=langue,
                    region=region,
                    date_apres=analyseur.calculer_date_apres(periode),
                    categorie_id=categorie_id,
                    callback_progression=self._maj_statut,
                    callback_avertissement=self._log
                )

                self._ecrire_dans_zone(
                    f"\n  📦  {len(videos_brutes)} vidéos candidates collectées"
                    f" (hors musique)."
                    f"\n  🔎  Application du filtre pépites..."
                )
                self._maj_statut("🔎  Récupération des statistiques...", 0.38)
            else:
                self._maj_statut("🔍  Recherche des vidéos...", 0.10)
                self._ecrire_dans_zone("\n  🔍  Recherche des vidéos en cours...")
                videos_brutes = api.rechercher_videos(
                    mots_cles, langue, region, date_apres, max(50, nb_resultats)
                )

            if not videos_brutes:
                self._ecrire_dans_zone(
                    "\n  ⚠️  Aucune vidéo trouvée pour ces critères.\n"
                    "  → Essayez des mots-clés différents ou une période plus longue."
                )
                self._maj_statut("Aucune vidéo trouvée", 1.0)
                return

            self._ecrire_dans_zone(
                f"  ✅  {len(videos_brutes)} vidéo(s) trouvée(s)."
            )

            # ── ÉTAPE 4 : Statistiques des vidéos ───────────────────────
            self._maj_statut("📹  Récupération des statistiques vidéos...", 0.20)
            self._ecrire_dans_zone("  📹  Récupération des statistiques vidéos...")

            ids_videos = [
                v['id']['videoId']
                for v in videos_brutes
                if v.get('id', {}).get('videoId')
            ]
            stats_videos = api.obtenir_statistiques_videos(ids_videos)

            # ── ÉTAPE 5 : Statistiques des chaînes ──────────────────────
            self._maj_statut("📺  Récupération des données chaînes...", 0.35)
            self._ecrire_dans_zone("  📺  Récupération des données des chaînes...")

            ids_chaines = [v['snippet']['channelId'] for v in videos_brutes]
            stats_chaines = api.obtenir_statistiques_chaines(ids_chaines)

            # ── ÉTAPE 6 : Assemblage et calcul des scores ────────────────
            self._maj_statut("⭐  Calcul des scores de potentiel...", 0.50)
            self._ecrire_dans_zone("  ⭐  Calcul des scores de potentiel...")

            lignes = []
            nb_candidats = 0
            nb_minimum = nb_maximum = 0

            for video in videos_brutes:
                video_id = video.get('id', {}).get('videoId')
                if not video_id or video_id not in stats_videos:
                    continue

                snippet  = video['snippet']
                stats_v  = stats_videos[video_id]
                id_chaine = snippet.get('channelId', '')
                stats_c  = stats_chaines.get(id_chaine, {
                    'abonnes': -1, 'nom_chaine': 'Inconnu'
                })

                abonnes = stats_c.get('abonnes', -1)
                vues    = stats_v.get('vues', 0)
                date_pub = stats_v.get('date_publication', '')

                api.verifier_arret()
                if mode_decouverte and vues < seuil_vues_min:
                    continue
                valeur = vues if metrique == "Vues de la vidéo" else abonnes
                nb_candidats += 1
                if minimum is not None and valeur >= minimum:
                    nb_minimum += 1
                if maximum is not None and 0 <= valeur < maximum:
                    nb_maximum += 1
                if not analyseur.correspond_bornes(valeur, minimum, maximum, combinaison):
                    continue

                score = analyseur.calculer_score_potentiel(vues, abonnes, date_pub)

                tags_str = ', '.join(stats_v.get('tags', [])[:10]) or 'Aucun'

                lignes.append({
                    'Titre':            unescape(snippet.get('title') or ''),
                    'URL':              f"https://youtube.com/watch?v={video_id}",
                    'Chaîne':           stats_c.get('nom_chaine', ''),
                    'Abonnés':          abonnes,
                    'Vues':             vues,
                    'Likes':            stats_v.get('likes', 0),
                    'Score Potentiel':  score,
                    'Date Publication': date_pub[:10] if date_pub else '',
                    'Miniature URL':    stats_v.get('miniature', ''),
                    'Tags':             tags_str,
                    'Description':      stats_v.get('description', '')[:300],
                    'Publication UTC':  date_pub,
                    'ID chaîne':        id_chaine,
                    'Âge (jours)': round(age, 1) if (age := age_video(date_pub)) is not None else None,
                    'Format estimé': format_video(stats_v.get('duree', '')),
                    'Indices commerciaux': " · ".join(
                        ligne_desc.strip()[:170] for ligne_desc in stats_v.get('description', '').splitlines()
                        if re.search(r"sponsor|affiliat|partenariat|code promo|discount code|paid promotion",
                                     ligne_desc, re.I)
                    )[:400],
                    'Concurrence':      '',      # Calculé globalement juste après
                    'Question 1': '', 'Question 2': '', 'Question 3': '',
                    'Question 4': '', 'Question 5': '',
                    # Colonnes internes (supprimées avant export)
                    '_video_id':        video_id,
                    '_id_chaine':       id_chaine,
                })

            if minimum is not None:
                self._log(f"  {metrique} ≥ {minimum} : {nb_minimum} vidéo(s).")
            if maximum is not None:
                limite = f"≤ {maximum - 1}" if metrique == "Abonnés de la chaîne" else f"< {maximum}"
                self._log(f"  {metrique} {limite} : {nb_maximum} vidéo(s).")
            nb_admissibles = len(lignes)
            self._ecrire_dans_zone(
                f"  👥 Audience : {nb_admissibles} vidéo(s) admissible(s) sur {nb_candidats}."
            )
            self.messages_interface.put(lambda: self.label_compteur.configure(
                text=f"{nb_admissibles} vidéo(s) admissible(s)"
            ))
            if not lignes:
                self._maj_statut("Aucune vidéo admissible avec ces critères", 1.0)
                return

            concurrence = analyseur.analyser_concurrence([ligne['Abonnés'] for ligne in lignes])
            for ligne in lignes:
                ligne['Concurrence'] = concurrence

            # Limiter les appels d'historique lorsque le scan trouve beaucoup de candidats.
            lignes = sorted(lignes, key=lambda x: x['Score Potentiel'], reverse=True)[:max(50, nb_resultats)]
            self._log(f"Comparaison avec l’historique de chaîne pour {len(lignes)} vidéo(s).")
            historiques = {}
            for index, ligne in enumerate(lignes, 1):
                api.verifier_arret()
                self._maj_statut(f"Historique des chaînes · {index}/{len(lignes)}", 0.52 + 0.12 * index / len(lignes))
                chaine = ligne['_id_chaine']
                if chaine not in historiques:
                    try:
                        historiques[chaine] = api.historique_chaine(stats_chaines.get(chaine, {}).get("uploads"))
                    except YouTubeIndisponible as erreur:
                        self._log(f"Historique interrompu : {erreur}")
                        break
                identifiant = ligne['_video_id']
                ratio, base, taille = mesurer_outlier(identifiant, stats_videos[identifiant], historiques[chaine])
                ligne.update({"Multiplicateur": ratio, "Médiane chaîne": base if taille else None,
                              "Vidéos de référence": taille})

            # ── ÉTAPE 8 : Analyse des commentaires (top 3 vidéos) ────────
            self._maj_statut(
                "💬  Analyse des commentaires (top 3 vidéos)...", 0.65
            )
            self._ecrire_dans_zone(
                "  💬  Identification des questions sans réponse..."
            )

            # Trier par score pour analyser les meilleures vidéos en priorité
            lignes_triees_score = sorted(
                lignes, key=lambda x: (x.get('Multiplicateur') is not None, x.get('Multiplicateur') or 0,
                                       x['Score Potentiel']), reverse=True
            )

            lignes = lignes_triees_score[:nb_resultats]
            top_commentaires = lignes[:3]
            for idx, ligne in enumerate(top_commentaires):
                self._maj_statut(
                    f"💬  Commentaires vidéo {idx+1}/{len(top_commentaires)}...",
                    0.65 + idx * 0.08
                )
                try:
                    questions = api.obtenir_questions_sans_reponse(
                        ligne['_video_id'], ligne['_id_chaine']
                    )
                except YouTubeIndisponible as erreur:
                    self._log(f"⚠️ Analyse des commentaires interrompue : {erreur}")
                    break
                for j, question in enumerate(questions[:5], start=1):
                    ligne[f'Question {j}'] = question
                    if re.search(r"quel outil|où (acheter|trouver)|comment (faire|utiliser)|which tool|where (can i|to) (buy|find)|how (do i|can i|to)", question, re.I):
                        ligne['Indices commerciaux'] = " · ".join(filter(None, (
                            ligne['Indices commerciaux'], f"Question : {question}"
                        )))[:650]

                nb_q = len(questions)
                self._ecrire_dans_zone(
                    f"      Vidéo {idx+1} : {nb_q} question(s) identifiée(s)"
                )

            api.verifier_arret()
            lignes_archive = [{k: v for k, v in ligne.items() if not k.startswith("_")} for ligne in lignes]
            self.suivi.enregistrer_analyse(label_categorie if mode_decouverte else mots_cles, lignes_archive)
            df_final = pd.DataFrame(lignes).drop(columns=["_video_id", "_id_chaine"])

            # ── ÉTAPE 10 : Affichage en cartes visuelles ──────────────────
            def publier():
                if not self.arret_analyse.is_set():
                    self._afficher_resultats_cartes(df_final, concurrence)
                    self.df_resultats = df_final
                    self._actualiser_archives()
                    self.label_statut.configure(text=f"✅  {len(df_final)} résultat(s) — analyse terminée !")
                    self.barre_progression.set(1)
                    self._log(f"\n  ✅  {len(df_final)} vidéo(s) affichée(s) (limite : {nb_resultats})"
                              f"  |  Concurrence : {concurrence}")

            self.messages_interface.put(publier)

        except AnalyseAnnulee:
            self._log("Analyse annulée.")
        except (ErreurYouTube, ValueError) as e:
            message = str(e)
            self._ecrire_dans_zone(f"\n  ❌  {message}")
            self._maj_statut(message, 0)
            self.messages_interface.put(lambda: messagebox.showerror("Analyse YouTube", message))

        except ConnectionError as e:
            self._ecrire_dans_zone(f"\n  ❌  ERREUR DE CONNEXION : {e}")
            self._maj_statut("❌  Erreur de connexion à l'API", 0)

        except Exception as e:
            import traceback
            self._ecrire_dans_zone(
                f"\n  ❌  ERREUR INATTENDUE : {type(e).__name__}: {e}"
                f"\n\n{traceback.format_exc()}"
            )
            self._maj_statut("❌  Erreur inattendue", 0)

        finally:
            self.messages_interface.put(self._terminer_analyse)

    # ─────────────────────────────────────────────────────────────────
    # EXPORTATION
    # ─────────────────────────────────────────────────────────────────

    def _exporter_resultats(self):
        """
        Ouvre un dialogue de sauvegarde de fichier, puis exporte le DataFrame
        dans le format choisi par l'utilisateur (CSV ou XLSX).
        """
        if self.df_resultats is None or self.df_resultats.empty:
            messagebox.showwarning(
                "Rien à exporter",
                "Aucune donnée disponible. Lancez d'abord une analyse."
            )
            return

        # Nom de fichier suggéré avec horodatage
        nom_fichier = f"youtube_analyse_{datetime.now().strftime('%Y%m%d_%H%M%S')}"

        chemin = filedialog.asksaveasfilename(
            title="Sauvegarder les résultats",
            defaultextension=".csv",
            initialfile=nom_fichier,
            filetypes=[
                ("CSV — Compatible Google Sheets & Excel", "*.csv"),
                ("Excel XLSX — Avec mise en forme",        "*.xlsx"),
            ]
        )

        if not chemin:
            return  # L'utilisateur a annulé

        try:
            exporteur = GestionnaireExport()
            df_export = self.df_resultats.copy()
            if "Multiplicateur" in df_export:
                df_export["Multiplicateur"] = df_export["Multiplicateur"].map(note_outlier)
                df_export = df_export.rename(columns={"Multiplicateur": "Note outlier (/10)"})

            if chemin.lower().endswith('.xlsx'):
                exporteur.exporter_xlsx(df_export, chemin)
                format_str = "Excel (.xlsx)"
            else:
                exporteur.exporter_csv(df_export, chemin)
                format_str = "CSV (.csv)"

            messagebox.showinfo(
                "Export réussi ✅",
                f"Fichier {format_str} sauvegardé :\n\n{chemin}"
            )
            self._log(f"\n  📤  Export {format_str} réussi → {chemin}")

        except IOError as e:
            messagebox.showerror("Erreur d'export", str(e))


# ============================================================
# SECTION 6 : POINT D'ENTRÉE DE L'APPLICATION
# ============================================================
if __name__ == "__main__":
    app = YouTubeAnalyzerApp()
    app.mainloop()
